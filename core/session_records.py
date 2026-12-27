# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Bounded local workflow records, scoped to a Natron project and node."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator
from uuid import uuid4

from core.comfy_client import ComfyError
from core.paths import cache_root

_lock = threading.RLock()
_active: dict[str, int] = {}


def _identity(project_path: str, node_id: str) -> tuple[str, str, str]:
    if not project_path or not node_id:
        raise ComfyError("A saved Natron project and node identity are required for session recovery")
    project = os.path.normcase(os.path.abspath(os.path.normpath(project_path)))
    key = hashlib.sha256((project + "\0" + node_id).encode("utf-8")).hexdigest()
    return key, project, node_id


def _root() -> Path:
    return cache_root() / "sessions"


@contextmanager
def active_record(project_path: str, node_id: str) -> Iterator[None]:
    key, _, _ = _identity(project_path, node_id)
    with _lock:
        _active[key] = _active.get(key, 0) + 1
    try:
        yield
    finally:
        with _lock:
            count = _active[key] - 1
            if count:
                _active[key] = count
            else:
                del _active[key]


def read_record(project_path: str, node_id: str) -> dict[str, Any] | None:
    key, project, node = _identity(project_path, node_id)
    path = _root() / (key + ".json")
    with _lock:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as exc:
            raise ComfyError(f"Could not read GenPulse session record {path}: {exc}") from exc
        if (
            not isinstance(data, dict)
            or data.get("version") != 1
            or data.get("project_path") != project
            or data.get("node_id") != node
        ):
            raise ComfyError(f"Invalid GenPulse session record: {path}")
        return data


def write_record(project_path: str, node_id: str, record: dict[str, Any], keep: int) -> None:
    key, project, node = _identity(project_path, node_id)
    data = {**record, "version": 1, "project_path": project, "node_id": node}
    root = _root()
    path = root / (key + ".json")
    temporary = root / (key + "." + uuid4().hex + ".tmp")
    with _lock:
        try:
            root.mkdir(parents=True, exist_ok=True)
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            if json.loads(temporary.read_text(encoding="utf-8")) != data:
                raise ValueError("Session record verification failed; previous record was kept")
            records = sorted(root.glob("*.json"), key=lambda item: item.stat().st_mtime_ns, reverse=True)
            other_records = [item for item in records if item.stem != key]
            retained = {item.stem for item in other_records[:max(0, keep - 1)]} | set(_active) | {key}
            for old in records:
                if old.stem not in retained:
                    old.unlink()
            temporary.replace(path)
        except (OSError, TypeError, ValueError) as exc:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanup:
                raise ComfyError(f"Could not save session record: {exc}; cleanup failed: {cleanup}") from exc
            raise ComfyError(f"Could not save session record: {exc}") from exc


def update_record(
    project_path: str, node_id: str, keep: int,
    update: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    with _lock:
        record = read_record(project_path, node_id) or {}
        update(record)
        write_record(project_path, node_id, record, keep)
        return record


def save_workflow_snapshot(project: str, node: str, sid: str, workflow: Any, keep: int) -> None:
    if not isinstance(workflow, dict) or not isinstance(workflow.get("nodes"), list) or not workflow["nodes"]:
        raise ComfyError("The workflow snapshot has no nodes")
    extra = workflow.get("extra")
    if not isinstance(extra, dict) or extra.get("genpulse_session_id") != sid:
        raise ComfyError("The workflow snapshot belongs to another session")
    nodes = workflow["nodes"]
    if any(not isinstance(item, dict) or not isinstance(item.get("id"), (int, str))
           or not isinstance(item.get("type"), str) or not item["type"] for item in nodes):
        raise ComfyError("The workflow snapshot contains an invalid node")
    ids = {str(item["id"]) for item in nodes}
    if len(ids) != len(nodes):
        raise ComfyError("The workflow snapshot contains duplicate node IDs")
    links = workflow.get("links", [])
    if not isinstance(links, list) or any(
        not isinstance(link, list) or len(link) != 6
        or str(link[1]) not in ids or str(link[3]) not in ids for link in links
    ):
        raise ComfyError("The workflow snapshot contains invalid links")
    candidate = json.loads(json.dumps(workflow, allow_nan=False))
    update_record(project, node, keep, lambda record: record.update(
        recovery_workflow=candidate, recovery_saved_at=time.time(),
    ))
