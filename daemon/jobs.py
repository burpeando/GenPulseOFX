# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Background work: send host inputs to ComfyUI and save completed outputs."""

from __future__ import annotations

import threading
import time
import traceback
import math
import logging
import os
import re
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from core.browser_window import browser_is_open, open_comfy_window, session_window_id
from core.cbf import frame_to_upload_bytes, read_frame
from core.comfy_launch import comfy_reachable, ensure_comfy, stop_comfy
from core.compiler import first_history_image
from core.comfy_client import ComfyClient, ComfyError
from core.config import ConfigError, load_config
from core.hygiene import (
    comfy_input_root,
    comfy_output_root,
    prune_genpulse_inputs,
    prune_genpulse_output_dirs,
    remove_input_file,
    write_comfy_input_file,
)
from core.output_ledger import (
    comfy_output_path, output_retention_guard, protected_output_paths,
    protect_output_paths, record_output_paths,
    prune_comfy_outputs,
)
from core.paths import comfy_url
from core.input_cache import cached_inputs, input_identities, remember_inputs
from core.registry import Catalog, load_catalog, normalize_object_info, save_catalog, stamp
from core.session_records import active_record, read_record, update_record
from core.sequence_io import (
    ACES_SAVER,
    HQ_SAVER,
    prepare_arm_files,
    prepare_sequence_slot,
    resolve_io_pack,
    sequence_output_files,
)
from core.ui_bridge import UiBridge, apply_bridge_inputs
from daemon import status_messages as messages


class JobCancelled(ComfyError):
    pass


class JobStatusError(ComfyError):
    def __init__(self, message: messages.JobMessage) -> None:
        self.code = message.code
        super().__init__(message.english)


class DynamicJobError(ComfyError):
    def __init__(self, message: messages.DynamicErrorMessage, **values: object) -> None:
        self.code = message.code
        self.values = values
        super().__init__(message.english.format(**values))


def _localized_job_message(
    message: str | messages.DynamicStatus | messages.DynamicErrorStatus | messages.JobErrorStatus,
) -> str:
    try:
        language = getattr(load_config(), "language", "en")
    except (ConfigError, OSError):
        language = "en"
    return messages.localize_job_message(message, language)


def _is_api_prompt(value: Any) -> bool:
    if not isinstance(value, dict) or not value:
        return False
    return any(
        isinstance(node, dict) and "class_type" in node and "inputs" in node
        for node in value.values()
    )


def _history_prompt(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Return the API prompt stored on a /history record.

    Current ComfyUI stores ``[number, prompt_id, prompt, extra_data, outputs]``.
    Older builds, and the unit fixtures, store ``[number, prompt, extra_data, outputs]``.
    """
    raw = entry.get("prompt")
    if _is_api_prompt(raw):
        return raw
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if _is_api_prompt(item):
                return item
    return None


def _history_queue_number(entry: dict[str, Any]) -> int:
    raw = entry.get("prompt")
    if isinstance(raw, (list, tuple)) and raw and isinstance(raw[0], (int, float)):
        return int(raw[0])
    return -1


def _prompt_matches_after_seed_advance(
    history_prompt: dict[str, Any],
    current_prompt: dict[str, Any],
) -> bool:
    seed_fields = {
        "KSampler": {"seed"},
        "KSamplerAdvanced": {"noise_seed"},
        "RandomNoise": {"noise_seed"},
    }

    def comparable(prompt: dict[str, Any]) -> dict[str, Any] | None:
        normalized: dict[str, Any] = {}
        for node_id, node in prompt.items():
            if not isinstance(node, dict):
                return None
            candidate = {key: value for key, value in node.items() if key != "_meta"}
            inputs = node.get("inputs")
            seed_keys = seed_fields.get(str(node.get("class_type")), set())
            if isinstance(inputs, dict) and seed_keys:
                candidate["inputs"] = {
                    key: value for key, value in inputs.items() if key not in seed_keys
                }
            normalized[str(node_id)] = candidate
        return normalized

    history_comparable = comparable(history_prompt)
    return (
        history_comparable is not None
        and history_comparable == comparable(current_prompt)
    )


def _history_session_id(entry: dict[str, Any]) -> str:
    """Return the GenPulse session id stamped on the workflow of a /history record."""
    raw = entry.get("prompt")
    if not isinstance(raw, (list, tuple)):
        return ""
    for item in raw:
        if not isinstance(item, dict):
            continue
        pnginfo = item.get("extra_pnginfo")
        workflow = pnginfo.get("workflow") if isinstance(pnginfo, dict) else None
        extra = workflow.get("extra") if isinstance(workflow, dict) else None
        if isinstance(extra, dict) and extra.get("genpulse_session_id"):
            return str(extra["genpulse_session_id"])
    return ""


def _history_workflow(entry: dict[str, Any]) -> dict[str, Any] | None:
    raw = entry.get("prompt")
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if not isinstance(item, dict):
                continue
            pnginfo = item.get("extra_pnginfo")
            workflow = pnginfo.get("workflow") if isinstance(pnginfo, dict) else None
            if isinstance(workflow, dict) and workflow:
                return workflow
    return None


def _workflow_output_node(workflow: dict[str, Any]) -> str:
    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        return ""
    for role in ("genpulse_save_seq", "genpulse_save"):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            props = node.get("properties")
            if isinstance(props, dict) and props.get("genpulse_role") == role:
                return str(node.get("id") or "")
    return ""


def _completed_runs(
    histories: dict[str, Any],
    current_prompt: dict[str, Any],
    session_id: str = "",
) -> list[tuple[str, dict[str, Any]]]:
    """Completed runs for this node, newest first.

    Identified sessions only use runs stamped with that session. Prompt equality
    alone cannot distinguish identical workflows in different nodes.
    """
    tagged: list[tuple[int, int, str, dict[str, Any]]] = []
    exact: list[tuple[int, int, str, dict[str, Any]]] = []
    advanced: list[tuple[int, int, str, dict[str, Any]]] = []
    for index, (prompt_id, entry) in enumerate(histories.items()):
        if not isinstance(entry, dict):
            continue
        prompt = _history_prompt(entry)
        if not prompt:
            continue
        status = entry.get("status")
        status = status if isinstance(status, dict) else {}
        status_str = str(status.get("status_str") or "").lower()
        if status_str in {"error", "running", "queued"} or status.get("completed") is False:
            continue
        if not status.get("completed") and not status_str and not entry.get("outputs"):
            continue
        raw = entry.get("prompt")
        queue_number = raw[0] if isinstance(raw, list) and raw and isinstance(raw[0], (int, float)) else -1
        candidate = (int(queue_number), index, str(prompt_id), entry)
        history_session = _history_session_id(entry)
        if session_id and session_id != "default":
            if history_session == session_id:
                tagged.append(candidate)
        elif history_session and history_session != session_id:
            continue
        elif prompt == current_prompt:
            exact.append(candidate)
        elif _prompt_matches_after_seed_advance(prompt, current_prompt):
            advanced.append(candidate)
    ordered: list[tuple[str, dict[str, Any]]] = []
    for group in (tagged, exact, advanced):
        group.sort(key=lambda item: (item[0], item[1]), reverse=True)
        ordered.extend((item[2], item[3]) for item in group)
    return ordered


def _latest_completed_run(
    histories: dict[str, Any],
    current_prompt: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    exact_candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    seed_advanced_candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    for index, (prompt_id, entry) in enumerate(histories.items()):
        if not isinstance(entry, dict):
            continue
        prompt = _history_prompt(entry)
        if not prompt:
            continue
        status = entry.get("status")
        status = status if isinstance(status, dict) else {}
        status_str = str(status.get("status_str") or "").lower()
        if status_str in {"error", "running", "queued"} or status.get("completed") is False:
            continue
        if not status.get("completed") and not status_str and not entry.get("outputs"):
            continue
        raw = entry.get("prompt")
        queue_number = raw[0] if isinstance(raw, list) and raw and isinstance(raw[0], (int, float)) else -1
        candidate = (int(queue_number), index, str(prompt_id), entry)
        if prompt == current_prompt:
            exact_candidates.append(candidate)
        elif _prompt_matches_after_seed_advance(prompt, current_prompt):
            seed_advanced_candidates.append(candidate)
    candidates = exact_candidates or seed_advanced_candidates
    if not candidates:
        return None
    latest = max(candidates, key=lambda item: (item[0], item[1]))
    return latest[2], latest[3]


def _sequence_saver(
    prompt: dict[str, Any],
    preferred_node_id: str,
) -> tuple[str, dict[str, Any]] | None:
    preferred = prompt.get(preferred_node_id)
    if isinstance(preferred, dict) and preferred.get("class_type") in {ACES_SAVER, HQ_SAVER}:
        return preferred_node_id, preferred
    for node_id, node in prompt.items():
        if isinstance(node, dict) and node.get("class_type") in {ACES_SAVER, HQ_SAVER}:
            return str(node_id), node
    return None


def _linked_input(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and len(value) >= 2


def _image_saver(
    prompt: dict[str, Any], preferred_node_id: str
) -> dict[str, Any] | None:
    saver_types = {"SaveImage", "SaveImageAdvanced"}
    preferred = prompt.get(preferred_node_id)
    if isinstance(preferred, dict) and preferred.get("class_type") in saver_types:
        return preferred
    candidates = [
        node for node in prompt.values()
        if isinstance(node, dict) and node.get("class_type") in saver_types
    ]
    return candidates[0] if len(candidates) == 1 else None


def _output_file_colorspace(
    prompt: dict[str, Any],
    output_kind: str,
    preferred_node_id: str,
    output_path: Path,
) -> str:
    preferred = prompt.get(preferred_node_id)
    if output_kind == "sequence" or (
        isinstance(preferred, dict) and preferred.get("class_type") == ACES_SAVER
    ):
        matched = _sequence_saver(prompt, preferred_node_id)
        if matched is None:
            return ""
        _, saver = matched
        inputs = saver.get("inputs")
        if not isinstance(inputs, dict):
            return ""
        if saver.get("class_type") == ACES_SAVER:
            colorspace = inputs.get("colorspace")
            return str(colorspace).strip() if _linked_input(inputs.get("ocio_config")) and colorspace else ""
        if saver.get("class_type") == HQ_SAVER:
            tonemap = str(inputs.get("tonemap") or "").strip().lower()
            return "linear" if tonemap in {"srgb", "reinhard"} else ""
        return ""

    saver = _image_saver(prompt, preferred_node_id)
    if saver is None:
        return ""
    inputs = saver.get("inputs")
    if not isinstance(inputs, dict):
        return ""
    if saver.get("class_type") == "SaveImage":
        return "sRGB" if output_path.suffix.lower() == ".png" else ""

    format_settings = inputs.get("format")
    if isinstance(format_settings, dict):
        file_format = str(format_settings.get("format") or "").strip().lower()
        input_colorspace = str(format_settings.get("input_color_space") or "").strip().lower()
    else:
        file_format = str(format_settings or output_path.suffix.lstrip(".")).strip().lower()
        input_colorspace = str(inputs.get("input_color_space") or "").strip().lower()
    if file_format == "png":
        return "sRGB"
    if file_format != "exr":
        return ""
    return {
        "srgb": "linear",
        "hdr": "linear Rec.2020",
        "linear": "linear",
        "linear acescg": "ACEScg",
    }.get(input_colorspace, "")


def _history_images(history: dict[str, Any], preferred_node_id: str) -> list[dict[str, Any]]:
    outputs = history.get("outputs")
    found: list[dict[str, Any]] = []
    if isinstance(outputs, dict):
        ordered = [preferred_node_id] + [k for k in outputs if k != preferred_node_id]
        for node_id in ordered:
            output = outputs.get(node_id)
            images = output.get("images") if isinstance(output, dict) else None
            if isinstance(images, list):
                found.extend(item for item in images if isinstance(item, dict))
    return found


def _history_image(history: dict[str, Any], preferred_node_id: str) -> dict[str, Any] | None:
    outputs = history.get("outputs")
    if isinstance(outputs, dict):
        output = outputs.get(preferred_node_id)
        if isinstance(output, dict):
            images = output.get("images")
            if isinstance(images, list):
                image = next((item for item in images if isinstance(item, dict)), None)
                if image is not None:
                    return image
    return first_history_image(history)


def ordered_input_slots(inputs: dict[str, Any]) -> list[str]:
    def sort_key(name: str) -> tuple[str, int]:
        index = len(name)
        while index > 0 and name[index - 1].isdigit():
            index -= 1
        suffix = name[index:]
        return (name[:index], int(suffix) if suffix else 0)

    return sorted((name for name, raw in inputs.items() if raw), key=sort_key)


def _saved_output_files(plate: Path, kind: str, sources: list[Path]) -> list[Path]:
    if kind == "image":
        files = [plate]
    elif kind == "sequence":
        files = []
        for source in sources:
            match = re.search(r"(\d+)(?=\.exr$)", source.name, re.I)
            if match is None:
                raise DynamicJobError(messages.DYNAMIC_ERROR_SEQUENCE_FRAME_HAS_NO_FRAME_NUMBER, source=source)
            try:
                files.append(plate.parent / (plate.name % int(match.group(1))))
            except (TypeError, ValueError) as exc:
                raise DynamicJobError(messages.DYNAMIC_ERROR_INVALID_SAVED_SEQUENCE_PATTERN, plate=plate) from exc
    else:
        raise DynamicJobError(messages.DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND, kind=kind)
    if not files or any(not path.is_file() for path in files):
        raise JobStatusError(messages.ERROR_THE_SAVED_RESULT_IS_MISSING_ONE_OR)
    return files


def _session_from(request: dict[str, Any]) -> tuple[str, str]:
    sid = str(request.get("session_id") or "").strip() or "default"
    label = str(request.get("instance_label") or "").strip() or "GenPulse"
    return sid, label


def _input_spec(request: dict[str, Any]) -> dict[str, Any]:
    spec = request.get("input_spec")
    return spec if isinstance(spec, dict) else {}


def _output_spec(request: dict[str, Any]) -> dict[str, Any]:
    spec = request.get("output_spec")
    return spec if isinstance(spec, dict) else {"kind": "image"}


def _slot_kind(request: dict[str, Any], slot: str) -> str:
    spec = _input_spec(request).get(slot)
    if isinstance(spec, dict) and str(spec.get("kind") or "") == "sequence":
        return "sequence"
    return "image"


def _slot_cache_key(request: dict[str, Any], slot: str, key: str) -> str:
    spec = _input_spec(request).get(slot)
    if not isinstance(spec, dict) or "cache_key" not in spec:
        return key
    value = spec["cache_key"]
    if not isinstance(value, str) or re.fullmatch(r"[a-fA-F0-9]{16}", value) is None:
        raise DynamicJobError(messages.DYNAMIC_ERROR_INVALID_INPUT_CACHE_KEY_FOR, slot=slot)
    return value


@dataclass
class Job:
    key: str
    status: str = "unknown"
    message: str = ""
    message_code: str = ""
    saved_dir: str = ""
    plate_path: str = ""
    read_color_space: str = ""
    output_dir: str = ""
    input_paths: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)


class JobStore:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._session_jobs: dict[threading.Event, tuple[str, bool]] = {}
        self._catalog: Catalog | None = load_catalog()
        self._catalog_lock = threading.Lock()
        self._active_jobs = 0
        self._active_lock = threading.Lock()
        self._warm_lock = threading.Lock()
        self._warm_thread: threading.Thread | None = None
        self._owner_lock = threading.Lock()
        self._record_owners: dict[tuple[str, str], tuple[str, int]] = {}
        self._retired_owners: set[tuple[tuple[str, str], str]] = set()
        self._session_output_lock = threading.Lock()
        self._session_output_dirs: dict[str, set[str]] = {}

    def _claim_owner(self, request: dict[str, Any]) -> tuple[str, str] | None:
        project = str(request.get("project_path") or "")
        node = str(request.get("node_id") or "")
        if not project and not node:
            return None
        if not project or not node:
            raise JobStatusError(messages.ERROR_INCOMPLETE_NATRON_PROJECT_OR_NODE_IDENTITY)
        sid, _ = _session_from(request)
        identity = (os.path.normcase(os.path.abspath(os.path.normpath(project))), node)
        with self._owner_lock:
            if (identity, sid) in self._retired_owners:
                raise JobStatusError(messages.ERROR_THIS_NODE_SESSION_WAS_SUPERSEDED_BY_ANOTHER)
            owner, active = self._record_owners.get(identity, ("", 0))
            if owner and owner != sid:
                if active or browser_is_open(owner):
                    raise JobStatusError(messages.ERROR_THIS_PROJECT_AND_NODE_ARE_ALREADY_ACTIVE)
                self._retired_owners.add((identity, owner))
                active = 0
            self._record_owners[identity] = (sid, active + 1)
        return identity

    def _release_owner(self, identity: tuple[str, str] | None) -> None:
        if identity is None:
            return
        with self._owner_lock:
            owner, active = self._record_owners[identity]
            self._record_owners[identity] = (owner, active - 1)

    def _enter_job(self) -> None:
        with self._active_lock:
            self._active_jobs += 1

    def _leave_job(self) -> None:
        with self._active_lock:
            self._active_jobs = max(0, self._active_jobs - 1)

    def jobs_running(self) -> bool:
        with self._active_lock:
            return self._active_jobs > 0

    def close_comfy(self, session_id: str | None = None) -> str:
        return stop_comfy(close_session_id=session_id)

    def close(self, request: dict[str, Any]) -> Job:
        sid = _session_from(request)[0]
        with self._lock:
            preceding = [finished for finished, (owner, release) in self._session_jobs.items()
                         if owner == sid or release]

        def run(_key: str, data: dict[str, Any]) -> str:
            from .pipe_server import _refresh_workflow_sessions

            for finished in preceding:
                finished.wait()
            _refresh_workflow_sessions(force=True)
            if data.get("release") and not browser_is_open(sid):
                return "This node's ComfyUI session is already closed"
            result = self.close_comfy(sid)
            if data.get("release") and str(result).startswith("Could not"):
                logging.error("Could not release deleted node's ComfyUI session %s: %s", sid, result)
            return result

        return self._start(request, run, messages.CLOSING.code)

    def stop(self) -> str:
        with self._lock:
            for job in self._jobs.values():
                with job.lock:
                    if job.status in {"queued", "running"}:
                        job.cancel_event.set()

        client = ComfyClient(comfy_url(), timeout=10.0)
        failures: list[str] = []
        for endpoint, payload in (("/interrupt", {}), ("/queue", {"clear": True})):
            try:
                client.post(endpoint, payload)
            except ComfyError as exc:
                failures.append(str(exc))
        if failures:
            raise DynamicJobError(messages.DYNAMIC_ERROR_STOP_JOBS, details="; ".join(failures))
        return messages.StatusText(messages.STOPPED_JOBS)

    def _check_cancelled(self, key: str) -> None:
        with self._lock:
            job = self._jobs.get(key)
            cancelled = bool(job and job.cancel_event.is_set())
        if cancelled:
            raise JobCancelled(messages.CANCELLED.english)

    def get(self, key: str) -> Job:
        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                return Job(key=key, status="unknown", message="nothing queued for this key")
            with job.lock:
                return Job(
                    key=job.key,
                    status=job.status,
                    message=job.message,
                    message_code=job.message_code,
                    saved_dir=job.saved_dir,
                    plate_path=job.plate_path,
                    read_color_space=job.read_color_space,
                )

    def _set(
        self,
        key: str,
        status: str,
        message: str | messages.DynamicStatus | messages.DynamicErrorStatus | messages.JobErrorStatus,
        input_paths: set[str] | None = None,
        message_code: str | None = None,
        session_id: str | None = None,
        release: bool = False,
    ) -> Job:
        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                job = Job(key=key)
                self._jobs[key] = job
            with job.lock:
                if status == "queued":
                    job.cancel_event.clear()
                    job.finished = threading.Event()
                    if session_id is not None:
                        self._session_jobs[job.finished] = (session_id, release)
                if input_paths is not None:
                    job.input_paths = input_paths
                job.status = status
                job.message = _localized_job_message(message)
                job.message_code = message_code if message_code is not None else messages.status_code(message)
            return job

    def catalog(self) -> Catalog | None:
        with self._catalog_lock:
            return self._catalog

    def refresh_catalog(self, client: ComfyClient) -> Catalog:
        info = client.object_info()
        catalog = stamp(normalize_object_info(info), client.base_url)
        save_catalog(catalog)
        with self._catalog_lock:
            self._catalog = catalog
        return catalog

    def send(self, request: dict[str, Any]) -> Job:
        return self._start(request, self._execute_send, messages.CHECK_PULSE.code)

    def save(self, request: dict[str, Any]) -> Job:
        key = str(request.get("key") or "")
        dest = str(request.get("dest_root") or "")
        if not key or not dest:
            return Job(key=key, status="error", message="save_result requires key and dest_root")
        return self._start(request, self._execute_save, messages.FIND_RESULT.code)

    def record_run(self, request: dict[str, Any]) -> Job:
        return self._start(request, self._execute_record_run, messages.RECORDING.code)

    def _execute_record_run(self, key: str, request: dict[str, Any]) -> str:
        result_id = str(request.get("result_id") or "")
        if not result_id:
            raise JobStatusError(messages.ERROR_COMPLETED_RUN_ID_IS_MISSING)
        history = ComfyClient(comfy_url()).history(result_id)
        if not history:
            raise JobStatusError(messages.ERROR_COMFYUI_DID_NOT_PROVIDE_THE_COMPLETED_RUN)
        return self.record_completed({**request, "history": history})

    def open(self, request: dict[str, Any]) -> Job:
        return self._start(request, self._execute_open, messages.CHECK_PULSE.code)

    def update(self, request: dict[str, Any]) -> Job:
        return self._start(request, self._execute_update, messages.CHECK_RUNNING.code)

    def warm(self, request: dict[str, Any]) -> Job:
        """Start ComfyUI without waiting. The later open/update job still calls ensure_comfy."""
        del request
        with self._warm_lock:
            if self._warm_thread is not None and self._warm_thread.is_alive():
                return Job(key="", status="queued", message="ComfyUI is already starting")
            self._enter_job()

            def run() -> None:
                try:
                    ensure_comfy()
                except Exception:  # noqa: BLE001 — the real job reports a failed boot
                    traceback.print_exc()
                finally:
                    self._leave_job()

            self._warm_thread = threading.Thread(target=run, daemon=True)
            self._warm_thread.start()
        return Job(key="", status="queued", message="Starting ComfyUI...")

    def _start(self, request: dict[str, Any], target, queued_message: str) -> Job:
        key = str(request.get("key") or "")
        if not key:
            return Job(key="", status="error", message="request missing key")
        try:
            identity = self._claim_owner(request)
        except ComfyError as exc:
            return Job(key=key, status="error", message=str(exc))
        self._enter_job()
        job: Job | None = None
        try:
            inputs = request.get("inputs")
            input_paths = (
                {str(path) for path in inputs.values() if path}
                if isinstance(inputs, dict)
                else set()
            )
            job = self._set(key, "queued", queued_message, input_paths=input_paths,
                            session_id=_session_from(request)[0], release=bool(request.get("release")))
            thread = threading.Thread(target=self._run, args=(key, request, target, identity, job.finished), daemon=True)
            thread.start()
        except Exception as exc:
            self._release_owner(identity)
            self._leave_job()
            self._set(key, "error", str(exc) or exc.__class__.__name__)
            if job is not None:
                with self._lock:
                    self._session_jobs.pop(job.finished, None)
                job.finished.set()
            raise
        return job

    def _report(self, key: str):
        def report(message: str) -> None:
            self._check_cancelled(key)
            self._set(key, "running", message)
        return report

    def _busy_reporter(self, key: str, filename: str):
        def busy() -> None:
            self._set(
                key,
                "running",
                messages.dynamic_status(messages.WAITING_FOR_FILE, filename=filename),
            )
        return busy

    def _active_job_keys(self) -> set[str]:
        with self._lock:
            active: set[str] = set()
            for key, job in self._jobs.items():
                with job.lock:
                    if job.status in {"queued", "running"}:
                        active.add(key)
                        for raw_path in job.input_paths:
                            match = re.match(r"^genpulse_([a-fA-F0-9]{16})_", Path(raw_path).name)
                            if match:
                                active.add(match.group(1).lower())
            return active

    def _track_input_path(self, key: str, path: Path) -> None:
        with self._lock:
            job = self._jobs.get(key)
            if job is not None:
                with job.lock:
                    if job.status in {"queued", "running"}:
                        job.input_paths.add(str(path))

    def _active_output_dir_names(self) -> set[str]:
        with self._lock:
            active: set[str] = set()
            for job in self._jobs.values():
                with job.lock:
                    if job.status in {"queued", "running"} and job.output_dir:
                        active.add(Path(job.output_dir).name)
        root = comfy_output_root()
        if root is not None:
            root = root.resolve()
            for path in protected_output_paths():
                try:
                    relative = path.relative_to(root)
                except ValueError:
                    continue
                if len(relative.parts) > 1:
                    active.add(relative.parts[0])
        with self._session_output_lock:
            sessions = list(self._session_output_dirs.items())
        for sid, names in sessions:
            if browser_is_open(sid):
                active.update(names)
        return active

    def _set_output_dir(self, key: str, output_dir: str) -> None:
        with self._lock:
            job = self._jobs.get(key)
            if job is not None:
                with job.lock:
                    job.output_dir = output_dir

    def _run(self, key: str, request: dict[str, Any], target, identity: tuple[str, str] | None = None,
             finished: threading.Event | None = None) -> None:
        try:
            project = str(request.get("project_path") or "")
            node = str(request.get("node_id") or "")
            if bool(project) != bool(node):
                raise JobStatusError(messages.ERROR_INCOMPLETE_NATRON_PROJECT_OR_NODE_IDENTITY)
            context = active_record(project, node) if project else nullcontext()
            with context:
                message = target(key, request)
            with self._lock:
                job = self._jobs[key]
                with job.lock:
                    if job.cancel_event.is_set():
                        job.status = "error"
                        job.message = _localized_job_message(messages.CANCELLED.code)
                        job.message_code = messages.CANCELLED.code
                    else:
                        job.status = "done"
                        job.message = _localized_job_message(message)
                        job.message_code = messages.status_code(message)
        except Exception as exc:  # noqa: BLE001
            message = str(exc) or exc.__class__.__name__
            phase = self._phase_of(key)
            include_phase = bool(phase and phase.lower() not in message.lower() and not isinstance(exc, JobCancelled))
            if include_phase:
                message = f"{message} (while: {phase})"
            code = messages.CANCELLED.code if isinstance(exc, JobCancelled) else (
                exc.code if isinstance(exc, (JobStatusError, DynamicJobError)) else None
            )
            if isinstance(exc, DynamicJobError):
                status = messages.DynamicErrorStatus(exc.code, exc.values, phase if include_phase else "")
            elif isinstance(exc, JobStatusError):
                status = messages.JobErrorStatus(exc.code, phase if include_phase else "")
            else:
                status = message
            self._set(key, "error", status, message_code=code)
            traceback.print_exc()
        finally:
            self._release_owner(identity)
            completed = finished or self._jobs[key].finished
            with self._lock:
                self._session_jobs.pop(completed, None)
            completed.set()
            self._leave_job()

    def _phase_of(self, key: str) -> str:
        """What the job was doing when it failed: its last progress line, without the dots."""
        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                return ""
            with job.lock:
                if job.status != "running":
                    return ""
                return job.message.strip().rstrip(".").strip()

    def _wait_bridge_ready(
        self,
        bridge: UiBridge,
        files: list[dict[str, Any]],
        session_id: str,
        window_id: str,
        key: str,
        label: str = "GenPulse",
        io_pack: str = "aces",
        record_info: dict[str, Any] | None = None,
        restore_workflow: dict[str, Any] | None = None,
        recovery_warning: str = "",
    ) -> None:
        started = time.monotonic()
        deadline = started + 45.0
        opened_fallback = False
        armed_window_id = ""
        retry_arm_at = 0.0
        clients = 0
        while time.monotonic() < deadline:
            self._check_cancelled(key)
            now = time.monotonic()
            if window_id != armed_window_id or now >= retry_arm_at:
                clients = bridge.arm(
                    files,
                    replace_workflow=True,
                    session_id=session_id,
                    instance_label=label,
                    window_id=window_id,
                    io_pack=io_pack,
                    **(record_info or {}),
                    **({"restore_workflow": restore_workflow} if restore_workflow else {}),
                    **({"recovery_warning": recovery_warning} if recovery_warning else {}),
                )
                armed_window_id = window_id
                retry_arm_at = time.monotonic() + (1.5 if clients == 0 else 10.0)
            state = bridge.wait_session_ready(session_id, window_id, timeout_s=1.5)
            if state == "ready":
                return
            if state == "need_window" and not opened_fallback:
                self._set(key, "running", messages.OPEN_SEPARATE.code)
                window_id = open_comfy_window(
                    comfy_url(),
                    session_id=session_id,
                    instance_label=label,
                    force_new=True,
                )
                armed_window_id = ""
                opened_fallback = True
            waited = int(time.monotonic() - started)
            step = messages.WAITING_PAGE if clients == 0 else messages.WAITING_WORKFLOW
            self._set(key, "running", messages.dynamic_status(
                step, elapsed=waited, total=int(deadline - started)))
            time.sleep(0.5)
        raise JobStatusError(messages.ERROR_GENPULSE_OPENED_BUT_THE_GENPULSE_EXTENSION_DID)

    def _open_starter(self, key: str, request: dict[str, Any], *, pulse_open: bool = False) -> str:
        sid, label = _session_from(request)
        project = str(request.get("project_path") or "")
        node = str(request.get("node_id") or "")
        restore_workflow = None
        record = None
        recovery_warning = ""
        if request.get("cmd") == "restore":
            try:
                record = read_record(project, node)
                if record is None:
                    raise JobStatusError(messages.ERROR_THE_SAVED_SESSION_HAS_EXPIRED_OR_IS)
                restore_workflow = record.get("recovery_workflow") or record.get("workflow")
                if not isinstance(restore_workflow, dict) or not restore_workflow:
                    latest = record.get("latest_run")
                    restore_workflow = latest.get("workflow") if isinstance(latest, dict) else None
                if not isinstance(restore_workflow, dict) or not restore_workflow:
                    raise JobStatusError(messages.ERROR_THE_SAVED_SESSION_HAS_NO_EDITABLE_WORKFLOW)
            except ComfyError as exc:
                recovery_warning = f"could not recover workflow: {exc}. Opened a fresh bridge workflow."
                restore_workflow = None
        self._check_cancelled(key)
        report = self._report(key)

        def report_open(message: str) -> None:
            if pulse_open and messages.status_code(message) == messages.CHECK_RUNNING.code:
                report(messages.StatusText(messages.CHECK_PULSE))
            else:
                report(message)

        ensure_comfy(report=report_open)
        self._check_cancelled(key)
        files, io_pack = self._prepare_inputs(key, request)
        already = browser_is_open(sid)
        self._set(key, "running", messages.OPENING.code if not already else messages.REPLACING.code)
        bridge = UiBridge(comfy_url())
        window_id = open_comfy_window(comfy_url(), session_id=sid, instance_label=label)
        record_info = {
            "project_path": project, "node_id": node, "output_spec": _output_spec(request)
        } if project and node else None
        self._wait_bridge_ready(
            bridge, files, sid, window_id, key, label, io_pack, record_info, restore_workflow,
            **({"recovery_warning": recovery_warning} if recovery_warning else {}),
        )
        output_dirs = {
            Path(str(item["output_dir"])).name
            for item in files if item.get("output_dir")
        }
        if restore_workflow and record:
            latest = record.get("latest_run")
            sources = latest.get("source_files") if isinstance(latest, dict) else None
            root = comfy_output_root()
            if root is not None and isinstance(sources, list):
                for source in sources:
                    if not isinstance(source, str):
                        continue
                    try:
                        relative = Path(source).resolve().relative_to(root.resolve())
                    except (OSError, ValueError):
                        continue
                    if len(relative.parts) > 1:
                        output_dirs.add(relative.parts[0])
        with self._session_output_lock:
            self._session_output_dirs[sid] = output_dirs
        warning = getattr(bridge, "ready_warning", "") or recovery_warning
        if warning:
            return warning
        if restore_workflow:
            return messages.StatusText(messages.WORKFLOW_RESTORED)
        if any(item.get("slot") != "__output__" for item in files):
            return messages.StatusText(messages.PULSE_READY if pulse_open else messages.WORKFLOW_OPENED)
        return messages.StatusText(
            messages.PULSE_READY_NO_INPUTS if pulse_open else messages.WORKFLOW_OPENED_NO_INPUTS
        )

    def _execute_open(self, key: str, request: dict[str, Any]) -> str:
        return self._open_starter(key, request, pulse_open=True)

    def restore(self, request: dict[str, Any]) -> Job:
        return self._start(request, self._open_starter, messages.RESTORING.code)

    def _execute_update(self, key: str, request: dict[str, Any]) -> str:
        sid, label = _session_from(request)
        if not browser_is_open(sid):
            raise JobStatusError(messages.WINDOW_NOT_OPEN)
        window_id = session_window_id(sid)
        if not window_id:
            raise JobStatusError(messages.ERROR_COULD_NOT_IDENTIFY_THIS_NODE_S_COMFYUI)
        ensure_comfy(report=self._report(key))
        self._check_cancelled(key)
        inputs = request.get("inputs")
        if not isinstance(inputs, dict) or not ordered_input_slots(inputs):
            raise JobStatusError(messages.CONNECT_IMAGE)
        files, io_pack = self._prepare_inputs(key, request)
        input_files = [item for item in files if item.get("slot") != "__output__"]
        if not input_files:
            raise JobStatusError(messages.CONNECT_IMAGE)
        if not browser_is_open(sid):
            raise JobStatusError(messages.WINDOW_NOT_OPEN)
        count = len(input_files)
        sending = messages.SENDING_SINGLE if count == 1 else messages.SENDING_MULTIPLE
        self._set(key, "running", messages.dynamic_status(sending, number=count))
        UiBridge(comfy_url()).update_inputs(
            input_files,
            session_id=sid,
            instance_label=label,
            window_id=window_id,
            io_pack=io_pack,
            check_cancelled=lambda: self._check_cancelled(key),
        )
        return messages.StatusText(messages.INPUTS_UPDATED)

    def _execute_send(self, key: str, request: dict[str, Any]) -> str:
        return self._open_starter(key, request, pulse_open=True)

    def _attach_save_paths(
        self, key: str, saved_dir: str, plate_path: str, read_color_space: str
    ) -> None:
        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                return
            with job.lock:
                job.saved_dir = saved_dir
                job.plate_path = plate_path
                job.read_color_space = read_color_space

    def record_completed(self, request: dict[str, Any]) -> str:
        sid, _ = _session_from(request)
        project = str(request.get("project_path") or "")
        node = str(request.get("node_id") or "")
        result_id = str(request.get("result_id") or "")
        history = request.get("history")
        if not project or not node or not result_id or not isinstance(history, dict):
            raise JobStatusError(messages.ERROR_COMPLETED_RUN_RECORD_IS_MISSING_ITS_PROJECT)
        if _history_session_id(history) != sid:
            raise JobStatusError(messages.ERROR_COMPLETED_RUN_SESSION_DOES_NOT_MATCH_THE)
        raw_prompt = history.get("prompt")
        if isinstance(raw_prompt, (list, tuple)) and len(raw_prompt) > 1 and isinstance(raw_prompt[1], str):
            if raw_prompt[1] != result_id:
                raise JobStatusError(messages.ERROR_COMPLETED_RUN_ID_DOES_NOT_MATCH_THE)
        status = history.get("status")
        if not isinstance(status, dict) or status.get("completed") is not True:
            raise JobStatusError(messages.ERROR_COMFYUI_HAS_NOT_RECORDED_A_SUCCESSFUL_COMPLETED)
        prompt = _history_prompt(history)
        workflow = _history_workflow(history)
        if not prompt or not workflow:
            raise JobStatusError(messages.ERROR_THE_COMPLETED_RUN_HAS_NO_EDITABLE_WORKFLOW)
        output_spec = _output_spec(request)
        kind = str(output_spec.get("kind") or "image")
        preferred = _workflow_output_node(workflow)
        matched_saver = _sequence_saver(prompt, preferred)
        cfg = load_config()
        comfy_dir = Path(cfg.comfy_dir) if cfg.comfy_dir else None
        preview_file: Path | None = None
        if kind == "image" and matched_saver and matched_saver[0] == preferred and matched_saver[1].get("class_type") == ACES_SAVER:
            resolved = sequence_output_files(matched_saver[1], {"first": 0, "last": 0}, comfy_dir, prompt)
            outputs = history.get("outputs")
            saver_output = outputs.get(preferred) if isinstance(outputs, dict) else None
            saved_paths = saver_output.get("text") if isinstance(saver_output, dict) else None
            if not resolved or not isinstance(saved_paths, list) or not saved_paths or (
                Path(str(saved_paths[-1])).resolve() != resolved[1][0].resolve()
            ):
                raise JobStatusError(messages.ERROR_THE_COMPLETED_ACES_EXR_IMAGE_FILE_IS)
            sources = [resolved[1][0]]
        elif kind == "image":
            sources = []
            for info in _history_images(history, preferred):
                candidate = comfy_output_path(info)
                if candidate is not None and candidate.is_file():
                    sources = [candidate]
                    break
            if not sources:
                raise JobStatusError(messages.ERROR_THE_COMPLETED_COMFYUI_IMAGE_FILE_IS_UNAVAILABLE)
        elif kind == "sequence":
            if matched_saver is None:
                raise JobStatusError(messages.ERROR_THE_COMPLETED_WORKFLOW_HAS_NO_SUPPORTED_EXR)
            resolved = sequence_output_files(matched_saver[1], output_spec, comfy_dir, prompt)
            if resolved is None:
                raise JobStatusError(messages.ERROR_THE_COMPLETED_WORKFLOW_S_EXR_SEQUENCE_FILES)
            sources = resolved[1]
            preview_info = first_history_image(history)
            if preview_info is not None:
                candidate = comfy_output_path(preview_info)
                if candidate is not None and candidate.is_file():
                    preview_file = candidate
        else:
            raise DynamicJobError(messages.DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND, kind=kind)
        run = {
            "id": result_id, "workflow": workflow, "prompt": prompt, "history": history,
            "comfy_instance_id": str(request.get("comfy_instance_id") or ""),
            "output_spec": output_spec, "queue_number": _history_queue_number(history),
            "source_files": [str(path) for path in sources],
            "preview_file": str(preview_file) if preview_file else "",
            "read_color_space": _output_file_colorspace(prompt, kind, preferred, sources[0]),
        }

        stored = False

        def finish(record: dict[str, Any]) -> None:
            nonlocal stored
            previous = record.get("latest_run")
            if (isinstance(previous, dict)
                    and previous.get("comfy_instance_id", "") == run["comfy_instance_id"]
                    and previous.get("queue_number", -1) > run["queue_number"]):
                return
            previous_sources = previous.get("source_files", []) if isinstance(previous, dict) else []
            previous_guard.enter_context(protect_output_paths(
                [Path(path) for path in previous_sources if isinstance(path, str)]
            ))
            record_output_paths(retained, str(request.get("key") or ""), result_id)
            record["workflow"] = workflow
            record["latest_run"] = run
            queued_at = request.get("queued_at")
            if isinstance(queued_at, (int, float)) and record.get("recovery_saved_at", 0) <= queued_at:
                record.pop("recovery_workflow", None)
                record.pop("recovery_saved_at", None)
            stored = True

        retained = sources + ([preview_file] if preview_file is not None else [])
        with active_record(project, node), protect_output_paths(retained):
            with ExitStack() as previous_guard:
                update_record(project, node, cfg.session_keep, finish)
            if stored:
                try:
                    prune_comfy_outputs(cfg.comfy_output_keep)
                except OSError as exc:
                    logging.warning("Completed run was recorded, but old output cleanup failed: %s", exc)
        return messages.StatusText(messages.RECORDED)

    def _save_recorded_result(
        self, key: str, request: dict[str, Any], record: dict[str, Any]
    ) -> str:
        latest = record.get("latest_run")
        if not isinstance(latest, dict) or not latest.get("id"):
            raise JobStatusError(messages.ERROR_NO_COMPLETED_RESULT_WAS_RECORDED_FOR_THIS)
        source_paths = latest.get("source_files")
        saved = record.get("saved_result")
        if isinstance(saved, dict) and saved.get("run_id") == latest["id"]:
            files = saved.get("files")
            if not isinstance(files, list) or not files or any(
                not isinstance(path, str) or not Path(path).is_file() for path in files
            ):
                raise JobStatusError(messages.ERROR_THE_LATEST_SAVED_RESULT_IS_MISSING_ONE)
            folder = str(saved.get("saved_dir") or "")
            plate = str(saved.get("plate_path") or "")
            if not folder or not plate or not (Path(folder) / "workflow.json").is_file():
                raise JobStatusError(messages.ERROR_THE_LATEST_SAVED_RESULT_OR_WORKFLOW_IS)
            results_root = Path(str(request.get("dest_root") or "")) / "GenPulse_Results"
            if Path(folder).resolve().parent == results_root.resolve():
                self._attach_save_paths(key, folder, plate, str(saved.get("read_color_space") or ""))
                return messages.StatusText(messages.RESULT_EXISTS)
            source_paths = files

        workflow = latest.get("workflow")
        if not isinstance(source_paths, list) or not source_paths or not all(
            isinstance(path, str) and Path(path).is_file() for path in source_paths
        ):
            raise JobStatusError(messages.ERROR_THE_LATEST_COMPLETED_COMFYUI_OUTPUT_FILES_ARE)
        if not isinstance(workflow, dict) or not workflow:
            raise JobStatusError(messages.ERROR_THE_LATEST_COMPLETED_WORKFLOW_IS_UNAVAILABLE)
        sources = [Path(path) for path in source_paths]
        output_spec = latest.get("output_spec")
        if not isinstance(output_spec, dict):
            raise JobStatusError(messages.ERROR_THE_LATEST_COMPLETED_OUTPUT_SPECIFICATION_IS_UNAVAILABLE)
        output_kind = str(output_spec.get("kind") or "image")
        preview = str(latest.get("preview_file") or "")
        from core.save_result import save_completed_output

        with protect_output_paths(sources + ([Path(preview)] if preview else [])):
            folder, plate, already_exists = save_completed_output(
                Path(str(request.get("dest_root") or "")),
                str(request.get("plate_name") or ""),
                output_kind, sources, workflow,
                padding=int(output_spec.get("padding") or 4),
                preview_file=Path(preview) if preview and Path(preview).is_file() else None,
                report=self._report(key),
            )
        files = _saved_output_files(plate, output_kind, sources)
        read_color_space = str(latest.get("read_color_space") or "")
        saved_result = {
            "run_id": latest["id"], "saved_dir": str(folder), "plate_path": str(plate),
            "files": [str(path) for path in files], "read_color_space": read_color_space,
        }
        def finish(current: dict[str, Any]) -> None:
            current_latest = current.get("latest_run")
            if not isinstance(current_latest, dict) or current_latest.get("id") != latest["id"]:
                raise JobStatusError(messages.ERROR_A_NEWER_RESULT_WAS_RECORDED_WHILE_SAVING)
            current["saved_result"] = saved_result

        update_record(str(request["project_path"]), str(request["node_id"]), load_config().session_keep, finish)
        self._attach_save_paths(key, str(folder), str(plate), read_color_space)
        if already_exists:
            return messages.StatusText(messages.RESULT_EXISTS)
        saved = messages.SAVED_SEQUENCE if output_kind == "sequence" else messages.SAVED_IMAGE
        return messages.StatusText(saved, folder=str(folder))

    def _execute_save(self, key: str, request: dict[str, Any]) -> str:
        sid, label = _session_from(request)
        project = str(request.get("project_path") or "")
        node = str(request.get("node_id") or "")
        if bool(project) != bool(node):
            raise JobStatusError(messages.ERROR_INCOMPLETE_NATRON_PROJECT_OR_NODE_IDENTITY)
        record = read_record(project, node) if project else None
        if not comfy_reachable(comfy_url()):
            if record is None:
                raise JobStatusError(messages.ERROR_NO_SAVED_SESSION_IS_AVAILABLE_FOR_THIS)
            return self._save_recorded_result(key, request, record)
        self._set(key, "running", messages.CHECK_SESSION.code)
        client = ComfyClient(comfy_url())
        session = client.get_json(f"/genpulse/session?{urlencode({'session_id': sid})}")
        window_id = (
            str(session.get("window_id") or "")
            if isinstance(session, dict) and session.get("open")
            else ""
        )
        if not window_id:
            if record is not None:
                return self._save_recorded_result(key, request, record)
            raise JobStatusError(messages.ERROR_THIS_NODE_S_COMFYUI_SESSION_IS_NOT)

        self._set(key, "running", messages.READ_WORKFLOW.code)
        captured_at = time.time()
        captured = UiBridge(comfy_url()).capture(
            [],
            session_id=sid,
            instance_label=label,
            window_id=window_id,
        )
        prompt = captured.get("prompt")
        if not isinstance(prompt, dict) or not prompt:
            raise JobStatusError(messages.ERROR_COMFYUI_RETURNED_AN_EMPTY_WORKFLOW)
        workflow_json = captured.get("workflow_json")
        if not isinstance(workflow_json, dict) or not workflow_json:
            raise JobStatusError(messages.ERROR_GENPULSE_DID_NOT_RETURN_THE_EDITABLE_WORKFLOW)

        output_spec = _output_spec(request)
        output_kind = str(output_spec.get("kind") or "image")
        preferred_node_id = str(captured.get("output_node") or "")
        self._set(key, "running", messages.FIND_COMPLETED_RUN.code)
        completed_runs = _completed_runs(client.histories(), prompt, sid)
        if not completed_runs:
            raise JobStatusError(messages.ERROR_NO_COMPLETED_RUN_MATCHES_THE_CURRENT_COMFYUI)
        result_id, history = completed_runs[0]
        candidates = completed_runs[:1] if sid != "default" else completed_runs
        retained_sources: list[Path] = []
        preview_file: Path | None = None

        matched_saver = _sequence_saver(prompt, preferred_node_id)
        if (output_kind == "image" and matched_saver and
                matched_saver[0] == preferred_node_id and matched_saver[1].get("class_type") == ACES_SAVER):
            saver_id, _ = matched_saver
            image_path = None
            for run_id, run in candidates:
                executed = _history_prompt(run)
                saver = executed.get(saver_id) if executed else None
                if not isinstance(saver, dict) or saver.get("class_type") != ACES_SAVER:
                    continue
                cfg = load_config()
                comfy_dir = Path(cfg.comfy_dir) if cfg.comfy_dir else None
                resolved = sequence_output_files(saver, {"first": 0, "last": 0}, comfy_dir, executed)
                outputs = run.get("outputs")
                saver_output = outputs.get(saver_id) if isinstance(outputs, dict) else None
                saved_paths = saver_output.get("text") if isinstance(saver_output, dict) else None
                if (resolved and isinstance(saved_paths, list) and saved_paths and
                        Path(str(saved_paths[-1])).resolve() == resolved[1][0].resolve()):
                    image_path, result_id, history = resolved[1][0], run_id, run
                    break
            if image_path is None:
                raise JobStatusError(messages.ERROR_THE_COMPLETED_ACES_EXR_IMAGE_FILE_IS_2)
            source_files = [image_path]
            retained_sources.append(image_path)
        elif output_kind == "image":
            image_path = None
            checked: list[str] = []
            for run_id, run in candidates:
                for info in _history_images(run, preferred_node_id):
                    candidate = comfy_output_path(info)
                    if candidate is not None and candidate.is_file():
                        image_path, result_id, history = candidate, run_id, run
                        break
                    checked.append(str(candidate or info.get("filename")))
                if image_path is not None:
                    break
            if image_path is None:
                detail = f" Looked for: {checked[0]}" if checked else ""
                raise DynamicJobError(messages.DYNAMIC_ERROR_THE_COMPLETED_COMFYUI_IMAGE_FILE_IS_UNAVAILABLE, detail=detail)
            source_files = [image_path]
            retained_sources.append(image_path)
        elif output_kind == "sequence":
            saver_match = _sequence_saver(prompt, preferred_node_id)
            if saver_match is None:
                raise JobStatusError(messages.ERROR_THE_CURRENT_WORKFLOW_HAS_NO_SUPPORTED_EXR)
            _, saver = saver_match
            cfg = load_config()
            comfy_dir = Path(cfg.comfy_dir) if cfg.comfy_dir else None
            executed_prompt = _history_prompt(history)
            executed_saver = _sequence_saver(executed_prompt or {}, preferred_node_id)
            if executed_saver is None:
                raise JobStatusError(messages.ERROR_THE_COMPLETED_RUN_HAS_NO_SUPPORTED_EXR)
            resolved = sequence_output_files(executed_saver[1], output_spec, comfy_dir, executed_prompt)
            if resolved is None:
                raise JobStatusError(messages.ERROR_THE_COMPLETED_WORKFLOW_S_EXR_SEQUENCE_FILES_2)
            _, source_files = resolved
            retained_sources.extend(source_files)
            preview_info = first_history_image(history)
            if preview_info is not None:
                preview_path = comfy_output_path(preview_info)
                if preview_path is not None and preview_path.is_file():
                    preview_file = preview_path
                    retained_sources.append(preview_path)
        else:
            raise DynamicJobError(messages.DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND_2, output_kind=output_kind)

        read_color_space = _output_file_colorspace(
            prompt, output_kind, preferred_node_id, source_files[0]
        )
        from core.save_result import save_completed_output

        with protect_output_paths(retained_sources):
            folder, read_path, already_exists = save_completed_output(
                Path(str(request.get("dest_root") or "")),
                str(request.get("plate_name") or ""),
                output_kind,
                source_files,
                workflow_json,
                padding=int(output_spec.get("padding") or 4),
                preview_file=preview_file,
                report=self._report(key),
            )
            record_output_paths(retained_sources, key, result_id)
        if project:
            files = _saved_output_files(read_path, output_kind, source_files)
            run = {
                "id": result_id, "workflow": workflow_json, "prompt": prompt,
                "history": history, "output_spec": output_spec,
                "source_files": [str(path) for path in source_files],
                "preview_file": str(preview_file) if preview_file else "",
                "read_color_space": read_color_space,
                "queue_number": _history_queue_number(history),
            }
            saved_result = {
                "run_id": result_id, "saved_dir": str(folder), "plate_path": str(read_path),
                "files": [str(path) for path in files], "read_color_space": read_color_space,
            }
            def finish(current: dict[str, Any]) -> None:
                previous = current.get("latest_run")
                if isinstance(previous, dict) and previous.get("queue_number", -1) > run["queue_number"]:
                    raise JobStatusError(messages.ERROR_A_NEWER_RESULT_WAS_RECORDED_WHILE_SAVING)
                if isinstance(previous, dict) and previous.get("id") == result_id:
                    run["comfy_instance_id"] = previous.get("comfy_instance_id", "")
                current["latest_run"] = run
                current["workflow"] = workflow_json
                current["saved_result"] = saved_result
                if current.get("recovery_saved_at", 0) <= captured_at:
                    current.pop("recovery_workflow", None)
                    current.pop("recovery_saved_at", None)

            update_record(project, node, load_config().session_keep, finish)
        self._attach_save_paths(key, str(folder), str(read_path), read_color_space)
        if already_exists:
            return messages.StatusText(messages.RESULT_EXISTS)
        saved = messages.SAVED_SEQUENCE if output_kind == "sequence" else messages.SAVED_IMAGE
        return messages.StatusText(saved, folder=str(folder))

    def _prepare_inputs(self, key: str, request: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        inputs = request.get("inputs") or {}
        if not isinstance(inputs, dict):
            return [], "aces"
        identities = input_identities(request)
        hits = cached_inputs(request) if identities else {}
        for slot, item in hits.items():
            if slot not in inputs:
                path = Path(item.get("path") or str(comfy_input_root() / item["filename"]))
                self._track_input_path(key, path.parent if item.get("kind") == "sequence" else path)
        slots = ordered_input_slots({**identities, **inputs})
        output_spec = _output_spec(request)
        aces_exr = request.get("io_format") == "aces_exr"
        if not slots and str(output_spec.get("kind") or "") != "sequence" and not aces_exr:
            return [], "aces"
        cfg = load_config()
        client = ComfyClient(comfy_url(), timeout=120.0)
        needs_sequence = any(
            _slot_kind(request, slot) == "sequence" or hits.get(slot, {}).get("kind") == "sequence"
            for slot in slots
        )
        io_pack = "aces"
        schema_request = request
        if hits:
            schema_request = {
                **request,
                "inputs": {**{slot: item.get("path") or item.get("filename") for slot, item in hits.items()}, **inputs},
                "input_spec": {
                    **{slot: {
                        "kind": item["kind"], "first": item.get("first_frame"), "last": item.get("last_frame"),
                    } for slot, item in hits.items()},
                    **_input_spec(request),
                },
            }
        if aces_exr:
            io_pack = resolve_io_pack(client, require_aces=True, request=schema_request)["id"]
        elif needs_sequence or str(output_spec.get("kind") or "") == "sequence":
            io_pack = resolve_io_pack(client)["id"]

        fps = request.get("fps")
        if aces_exr and needs_sequence:
            if not isinstance(fps, (int, float)) or not math.isfinite(fps) or fps <= 0:
                raise JobStatusError(messages.ERROR_HOST_PROJECT_FPS_MUST_BE_POSITIVE_FOR)
        if aces_exr and output_spec.get("kind") == "sequence":
            first, last = output_spec.get("first"), output_spec.get("last")
            if any(not isinstance(value, (int, float)) or not math.isfinite(value) or
                   value != int(value) for value in (first, last)):
                raise JobStatusError(messages.ERROR_SEQUENCE_FRAME_NUMBERS_MUST_BE_WHOLE_NUMBERS)
            if last < first:
                raise JobStatusError(messages.ERROR_SEQUENCE_LAST_FRAME_MUST_NOT_PRECEDE_FIRST)

        input_spec = _input_spec(request)
        staged: list[dict[str, Any]] = []
        total = len(slots)
        for position, slot in enumerate(slots, start=1):
            self._check_cancelled(key)
            if slot in hits and slot not in inputs:
                item = hits[slot]
                if item.get("io_pack") != io_pack:
                    raise DynamicJobError(messages.DYNAMIC_ERROR_CACHED_USES_A_DIFFERENT_IO_PACK_REOPEN, slot=slot)
                staged.append(item)
                continue
            if slot not in inputs:
                raise DynamicJobError(messages.DYNAMIC_ERROR_CACHED_IS_MISSING_OR_CHANGED_REOPEN_TO, slot=slot)
            raw = inputs.get(slot)
            input_key = _slot_cache_key(request, slot, key)
            kind = _slot_kind(request, slot)
            where = f"{slot} ({position} of {total})"
            if kind == "sequence":
                spec = input_spec.get(slot)
                if not isinstance(spec, dict):
                    raise DynamicJobError(messages.DYNAMIC_ERROR_MISSING_INPUT_SPEC_FOR_SEQUENCE_SLOT, slot=slot)
                self._set(key, "running", messages.dynamic_status(messages.PREPARING_SEQUENCE, sequence=where))
                if aces_exr:
                    first, last = spec.get("first"), spec.get("last")
                    if any(not isinstance(value, (int, float)) or not math.isfinite(value) or
                           value != int(value) for value in (first, last)):
                        raise JobStatusError(messages.ERROR_SEQUENCE_FRAME_NUMBERS_MUST_BE_WHOLE_NUMBERS)
                    if last < first:
                        raise JobStatusError(messages.ERROR_SEQUENCE_LAST_FRAME_MUST_NOT_PRECEDE_FIRST)
                prepared = prepare_sequence_slot(
                        input_key,
                        slot,
                        str(raw),
                        spec,
                        report=self._report(key),
                    )
                if aces_exr:
                    prepared["preview_fps"] = fps
                    prepared["aces_exr"] = True
                prepared["cache_key"] = input_key
                staged.append(prepared)
                continue
            self._set(key, "running", messages.dynamic_status(messages.READING_NATRON, source=where))
            raw_path = Path(str(raw))
            root = comfy_input_root()
            if root is None:
                raise JobStatusError(messages.ERROR_COMFY_DIR_IS_NOT_SET_CANNOT_PREPARE)
            expected_input = root / f"genpulse_{input_key}_{slot}.cbf"
            if raw_path.resolve() != expected_input.resolve():
                raise DynamicJobError(messages.DYNAMIC_ERROR_IMAGE_INPUT_IS_OUTSIDE_THE_EXPECTED_COMFYUI, raw_path=raw_path)
            try:
                raw_path.resolve().relative_to(root.resolve())
            except (OSError, RuntimeError, ValueError) as exc:
                raise DynamicJobError(messages.DYNAMIC_ERROR_IMAGE_INPUT_IS_OUTSIDE_COMFYUI_S_INPUT, raw_path=raw_path) from exc
            frame = read_frame(raw_path)
            if frame is None:
                raise DynamicJobError(messages.DYNAMIC_ERROR_COULD_NOT_READ_TEMPORARY_GENPULSE_INPUT, raw=raw)
            size = (
                f" ({frame.width}x{frame.height})"
                if getattr(frame, "width", 0) and getattr(frame, "height", 0)
                else ""
            )
            image_spec = input_spec.get(slot)
            image_frame = image_spec.get("frame") if isinstance(image_spec, dict) else None
            if aces_exr and (not isinstance(image_frame, (int, float)) or not math.isfinite(image_frame) or
                             image_frame != int(image_frame)):
                raise DynamicJobError(messages.DYNAMIC_ERROR_TIMELINE_FRAME_MUST_BE_A_WHOLE_NUMBER, slot=slot)
            upload_format = "exr" if aces_exr else cfg.upload_format
            self._set(
                key,
                "running",
                messages.dynamic_status(messages.CONVERTING, source=where, target=upload_format.upper() + size),
            )
            body, ext, _mime = frame_to_upload_bytes(frame, upload_format)
            suffix = f"_{int(image_frame)}" if aces_exr else ""
            name = f"genpulse_{input_key}_{slot}{suffix}.{ext}"
            self._set(key, "running", messages.dynamic_status(messages.SAVING_INPUT, source=where))
            busy = self._busy_reporter(key, name)
            saved_path = write_comfy_input_file(name, body, on_wait=busy)
            self._track_input_path(key, saved_path)
            # A scanner may still hold the new file; leftovers are swept later.
            remove_input_file(raw_path, on_wait=self._busy_reporter(key, raw_path.name))
            filename = name
            item = {"slot": slot, "kind": "image", "filename": filename, "io_pack": io_pack,
                    "cache_key": input_key}
            if aces_exr:
                item.update({"path": str(saved_path), "first_frame": int(image_frame),
                             "last_frame": int(image_frame), "aces_exr": True})
            staged.append(item)

        for item in staged:
            item["io_pack"] = io_pack
        try:
            remember_inputs(request, staged)
        except (ComfyError, OSError, TypeError, ValueError) as exc:
            logging.warning("Prepared input metadata could not be saved; previous workflow was kept: %s", exc)
        self._set(key, "running", messages.CLEANING.code)
        protected = {str(item["cache_key"]) for item in staged if item.get("cache_key")}
        prune_genpulse_inputs(cfg.comfy_input_keep, self._active_job_keys() | protected)

        pack = {"id": io_pack, "loader": "", "saver": ""}
        arm_files = prepare_arm_files(
            key,
            request,
            staged,
            pack,
            output_spec,
        )
        output_dir = next(
            (str(item.get("output_dir") or "") for item in arm_files if item.get("kind") in {"sequence_output", "image_output"}),
            "",
        )
        if output_dir:
            self._set_output_dir(key, output_dir)
            with output_retention_guard():
                prune_genpulse_output_dirs(cfg.comfy_output_keep, self._active_output_dir_names())
        return arm_files, io_pack