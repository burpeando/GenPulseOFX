# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Talk to the GenPulse extension that runs inside ComfyUI."""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

from .comfy_client import ComfyError


def apply_input_image(prompt: dict[str, Any], node_id: str, filename: str) -> None:
    """Point the bridge LoadImage at the frame we just uploaded."""
    node = prompt.get(str(node_id))
    if not isinstance(node, dict):
        raise ComfyError(f"workflow has no bridge input node {node_id}")
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        node["inputs"] = {"image": filename}
        return
    inputs["image"] = filename


def apply_input_images(prompt: dict[str, Any], input_nodes: dict[str, Any], files: list[dict[str, Any]]) -> None:
    """Point each bridge LoadImage at the uploaded frame for that slot."""
    if not files:
        return
    if not isinstance(input_nodes, dict):
        raise ComfyError("workflow did not name its input nodes")
    for item in files:
        if str(item.get("kind") or "image") != "image":
            continue
        slot = str(item.get("slot") or "")
        filename = str(item.get("filename") or "")
        node_id = str(input_nodes.get(slot) or "")
        if not slot or not filename or not node_id:
            raise ComfyError(f"workflow has no bridge input node for {slot or 'an image'}")
        apply_input_image(prompt, node_id, filename)


def _patch_inputs(node: dict[str, Any], updates: dict[str, Any]) -> None:
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        node["inputs"] = dict(updates)
        return
    inputs.update(updates)


def apply_sequence_inputs(
    prompt: dict[str, Any],
    input_nodes: dict[str, Any],
    files: list[dict[str, Any]],
    io_pack: str,
) -> None:
    if not isinstance(input_nodes, dict):
        raise ComfyError("workflow did not name its input nodes")
    pack = (io_pack or "aces").lower()
    for item in files:
        if str(item.get("kind") or "") != "sequence":
            continue
        slot = str(item.get("slot") or "")
        node_id = str(input_nodes.get(slot) or "")
        path = str(item.get("path") or "")
        if not slot or not node_id or not path:
            raise ComfyError(f"workflow has no bridge sequence input for {slot or 'a clip'}")
        node = prompt.get(node_id)
        if not isinstance(node, dict):
            raise ComfyError(f"workflow has no node {node_id}")
        first_frame = int(item.get("first_frame") or item.get("start_number") or 1001)
        last_frame = int(item.get("last_frame") or first_frame)
        if pack == "hq":
            padding = int(item.get("padding") or 4)
            pattern = str(item.get("pattern") or path)
            if "%" not in pattern:
                pattern = str(Path(path).with_name(f"plate.%0{padding}d.exr"))
            _patch_inputs(
                node,
                {
                    "filepath": pattern,
                    "start_frame": first_frame,
                    "end_frame": last_frame,
                },
            )
        else:
            _patch_inputs(
                node,
                {
                    "file_path": path,
                    "frame_mode": "range",
                    "first_frame": first_frame,
                    "last_frame": last_frame,
                },
            )


def apply_sequence_output(
    prompt: dict[str, Any],
    output_node_id: str,
    output_spec: dict[str, Any],
    io_pack: str,
) -> None:
    if not output_node_id:
        return
    node = prompt.get(str(output_node_id))
    if not isinstance(node, dict):
        return
    pack = (io_pack or "aces").lower()
    out_dir = str(output_spec.get("output_dir") or "")
    pattern = str(output_spec.get("pattern") or "")
    start = int(output_spec.get("start_number") or 1001)
    padding = int(output_spec.get("padding") or 4)
    if not out_dir and not pattern:
        return
    if pack == "hq":
        filepath = pattern or str(Path(out_dir) / f"plate.%0{padding}d.exr")
        _patch_inputs(
            node,
            {
                "filepath": filepath,
                "start_frame": start,
            },
        )
    else:
        filename = f"plate.%0{padding}d.exr"
        updates: dict[str, Any] = {"filename": filename, "start_frame": start}
        if out_dir:
            updates["output_dir"] = out_dir
        _patch_inputs(node, updates)


def apply_bridge_inputs(
    prompt: dict[str, Any],
    input_nodes: dict[str, Any],
    output_node_id: str,
    files: list[dict[str, Any]],
    io_pack: str,
    output_spec: dict[str, Any] | None,
) -> None:
    apply_input_images(prompt, input_nodes, files)
    apply_sequence_inputs(prompt, input_nodes, files, io_pack)
    if output_spec and str(output_spec.get("kind") or "") == "sequence":
        out_dir = str(output_spec.get("output_dir") or "")
        pattern = str(output_spec.get("pattern") or "")
        spec = {
            "kind": "sequence",
            "output_dir": out_dir,
            "pattern": pattern,
            "start_number": int(output_spec.get("start_number") or 1001),
            "padding": int(output_spec.get("padding") or 4),
        }
        apply_sequence_output(prompt, output_node_id, spec, io_pack)


class UiBridge:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.ready_warning = ""

    def _url(self, path: str) -> str:
        return self.base_url + path

    def arm(
        self,
        files: list[dict[str, Any]],
        *,
        replace_workflow: bool = False,
        session_id: str = "default",
        instance_label: str = "",
        window_id: str,
        io_pack: str = "",
        update_id: str = "",
        project_path: str = "",
        node_id: str = "",
        output_spec: dict[str, Any] | None = None,
        restore_workflow: dict[str, Any] | None = None,
        recovery_warning: str = "",
    ) -> int:
        """Remember these files and notify the matching ComfyUI page."""
        if not window_id:
            raise ComfyError("could not identify the ComfyUI window for this node")
        data = self._post(
            "/genpulse/arm",
            {
                "files": files,
                "replace_workflow": replace_workflow,
                "session_id": session_id or "default",
                "instance_label": instance_label or "GenPulse",
                "window_id": window_id,
                "io_pack": io_pack or payload_io_pack(files),
                "update_id": update_id,
                "project_path": project_path,
                "node_id": node_id,
                "output_spec": output_spec or {},
                "restore_workflow": restore_workflow or {},
                "recovery_warning": recovery_warning,
            },
            allow_no_client=True,
        )
        return int(data.get("clients", 0)) if isinstance(data, dict) else 0

    def update_inputs(
        self,
        files: list[dict[str, Any]],
        *,
        session_id: str,
        instance_label: str,
        window_id: str,
        io_pack: str,
        check_cancelled: Callable[[], None],
        timeout_s: float = 30.0,
    ) -> None:
        update_id = uuid.uuid4().hex
        query = f"session_id={quote(session_id, safe='')}&window_id={quote(window_id, safe='')}"
        url = self._url(f"/genpulse/update/{update_id}?{query}")
        try:
            clients = self.arm(
                files, session_id=session_id, instance_label=instance_label,
                window_id=window_id, io_pack=io_pack, update_id=update_id,
            )
            if not clients:
                raise ComfyError("ComfyUI is not connected. Keep its window open and try updating again.")
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                check_cancelled()
                try:
                    response = self.session.get(url, timeout=min(self.timeout, 5.0))
                except requests.RequestException as exc:
                    raise ComfyError(f"could not check ComfyUI input update: {exc}") from exc
                if response.status_code >= 400:
                    raise ComfyError(f"ComfyUI input update status failed ({response.status_code})")
                data = response.json()
                if data.get("session_id") != session_id or data.get("window_id") != window_id:
                    raise ComfyError("ComfyUI returned an input update for a different session or window")
                status = data.get("status")
                if status == "ok":
                    return
                if status == "error":
                    raise ComfyError(str(data.get("message") or "ComfyUI could not update inputs"))
                if status != "waiting":
                    raise ComfyError(f"unexpected ComfyUI input update status: {status}")
                time.sleep(0.25)
            raise ComfyError("ComfyUI did not confirm the input update. Keep its window open and try again.")
        finally:
            try:
                response = self.session.delete(url, timeout=min(self.timeout, 5.0))
                if response.status_code not in (200, 404):
                    logging.getLogger(__name__).warning("Could not clear input update %s: HTTP %s", update_id, response.status_code)
            except requests.RequestException as exc:
                logging.getLogger(__name__).warning("Could not clear input update %s: %s", update_id, exc)

    def wait_session_ready(
        self,
        session_id: str,
        window_id: str,
        timeout_s: float = 45.0,
    ) -> str:
        sid = (session_id or "default").strip() or "default"
        wid = window_id.strip()
        if not wid:
            raise ComfyError("could not identify the ComfyUI window for this node")
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                response = self.session.get(
                    self._url(
                        f"/genpulse/ready?session_id={quote(sid)}&window_id={quote(wid)}"
                    ),
                    timeout=self.timeout,
                )
            except requests.RequestException:
                time.sleep(0.4)
                continue
            if response.status_code == 404:
                raise ComfyError(_missing_extension())
            if response.status_code >= 400:
                time.sleep(0.4)
                continue
            data = response.json()
            if data.get("window_id") != wid:
                raise ComfyError("ComfyUI returned readiness for a different browser window")
            if data.get("error"):
                raise ComfyError(f"Could not create GenPulse workflow: {data['error']}")
            if data.get("need_window"):
                return "need_window"
            if data.get("ready"):
                self.ready_warning = str(data.get("warning") or "")
                return "ready"
            time.sleep(0.4)
        return "timeout"

    def capture(
        self,
        files: list[dict[str, Any]],
        *,
        session_id: str = "default",
        instance_label: str = "",
        window_id: str,
        timeout_s: float = 30.0,
        io_pack: str = "",
    ) -> dict[str, Any]:
        """Ask the open page for its API prompt and editable workflow. `files` may be empty."""
        if not window_id:
            raise ComfyError("could not identify the ComfyUI window for this node")
        request_id = uuid.uuid4().hex
        self._post(
            "/genpulse/capture",
            {
                "id": request_id,
                "files": files,
                "session_id": session_id or "default",
                "instance_label": instance_label or "",
                "window_id": window_id,
                "io_pack": io_pack or payload_io_pack(files),
            },
            allow_no_client=False,
        )
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                response = self.session.get(self._url(f"/genpulse/capture/{request_id}"), timeout=self.timeout)
            except requests.RequestException as exc:
                raise ComfyError(f"could not reach ComfyUI: {exc}") from exc
            if response.status_code == 404:
                raise ComfyError(_missing_extension())
            if response.status_code >= 400:
                raise ComfyError(f"capture poll failed ({response.status_code}): {response.text[:300]}")
            data = response.json()
            if data.get("window_id") != window_id:
                raise ComfyError("ComfyUI returned a workflow from a different browser window")
            status = data.get("status")
            if status == "ok":
                return data
            if status == "error":
                raise ComfyError(str(data.get("message") or "ComfyUI could not read the workflow"))
            time.sleep(0.25)
        raise ComfyError("ComfyUI did not return the workflow. Keep its window open and try Save result again.")

    def _post(self, path: str, payload: dict[str, Any], allow_no_client: bool) -> dict[str, Any]:
        try:
            response = self.session.post(self._url(path), json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise ComfyError(f"could not reach ComfyUI at {self.base_url}: {exc}") from exc
        if response.status_code == 404:
            raise ComfyError(_missing_extension())
        if response.status_code == 409 and not allow_no_client:
            raise ComfyError("ComfyUI is not open in a browser. Press Open in Comfy first.")
        if response.status_code >= 400:
            raise ComfyError(f"POST {path} failed ({response.status_code}): {response.text[:300]}")
        try:
            data = response.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


def payload_io_pack(files: list[dict[str, Any]]) -> str:
    for item in files:
        pack = str(item.get("io_pack") or "").strip()
        if pack:
            return pack
    return "aces"


def _missing_extension() -> str:
    return (
        "GenPulse extension is not installed. "
        "Run: python -m daemon --install-ext <ComfyUI folder>  then restart ComfyUI."
    )
