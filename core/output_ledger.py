# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Track Comfy output files used by saved results for retention."""

from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from core.config import load_config
from core.paths import cache_root

_lock = threading.RLock()
_protected: dict[Path, int] = {}


@contextmanager
def output_retention_guard() -> Iterator[None]:
    with _lock:
        yield


def protected_output_paths() -> set[Path]:
    with _lock:
        return set(_protected)


@contextmanager
def protect_output_paths(paths: list[Path]) -> Iterator[None]:
    resolved = {Path(path).resolve() for path in paths}
    with _lock:
        for path in resolved:
            _protected[path] = _protected.get(path, 0) + 1
    try:
        yield
    finally:
        with _lock:
            for path in resolved:
                count = _protected[path] - 1
                if count:
                    _protected[path] = count
                else:
                    del _protected[path]


def _ledger_path() -> Path:
    return cache_root() / "output_ledger.json"


def _load() -> list[dict]:
    path = _ledger_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OSError(f"could not read ComfyUI output ledger {path}: {exc}") from exc
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise OSError(f"invalid ComfyUI output ledger: {path}")
    return data


def _save(entries: list[dict]) -> None:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(entries, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def record_output(image_info: dict, key: str) -> None:
    record_output_files([image_info], key, uuid4().hex)


def record_output_files(
    file_records: list[dict],
    key: str,
    result_id: str,
) -> None:
    with _lock:
        _record_output_files(file_records, key, result_id)


def _record_output_files(file_records: list[dict], key: str, result_id: str) -> None:
    records = []
    for info in file_records:
        filename = str(info.get("filename") or "").strip()
        if not filename:
            continue
        records.append({
            "filename": filename,
            "subfolder": str(info.get("subfolder") or ""),
            "file_type": str(info.get("file_type") or info.get("type") or "output"),
            "key": key,
            "result_id": result_id,
        })
    if not records:
        return

    entries = _load()
    positions = [i for i, entry in enumerate(entries) if entry.get("result_id") == result_id]
    if positions:
        insert_at = positions[0]
        entries = [entry for entry in entries if entry.get("result_id") != result_id]
        entries[insert_at:insert_at] = records
    else:
        entries.extend(records)
    _save(entries)
    prune_comfy_outputs(load_config().comfy_output_keep)


def output_record_for_path(path: Path) -> dict | None:
    cfg = load_config()
    if not cfg.comfy_dir:
        return None
    comfy_root = Path(cfg.comfy_dir)
    try:
        resolved = Path(path).resolve()
        for file_type in ("output", "temp"):
            base = (comfy_root / file_type).resolve()
            relative = resolved.relative_to(base)
            return {
                "filename": relative.name,
                "subfolder": "" if relative.parent == Path(".") else relative.parent.as_posix(),
                "file_type": file_type,
            }
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def record_output_paths(paths: list[Path], key: str, result_id: str) -> None:
    records = [
        record
        for path in paths
        if (record := output_record_for_path(path)) is not None
    ]
    record_output_files(records, key, result_id)


def comfy_output_path(record: dict) -> Path | None:
    comfy_dir = load_config().comfy_dir
    root = Path(comfy_dir) if comfy_dir else None
    if root is None or not root.is_dir():
        return None
    folder = str(record.get("file_type") or record.get("type") or "output")
    if folder not in {"output", "temp"}:
        return None
    base = root / str(folder)
    sub = str(record.get("subfolder") or "").strip().replace("\\", "/").strip("/")
    if sub:
        base = base / sub
    name = str(record.get("filename") or "")
    if not name:
        return None
    try:
        resolved_base = base.resolve()
        resolved = (base / name).resolve()
        resolved.relative_to(resolved_base)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved


def prune_comfy_outputs(keep: int) -> int:
    with _lock:
        return _prune_comfy_outputs(keep)


def _prune_comfy_outputs(keep: int) -> int:
    keep = max(0, int(keep))
    entries = _load()
    groups: list[tuple[str, list[dict]]] = []
    group_indices: dict[str, int] = {}
    for index, record in enumerate(entries):
        result_id = str(record.get("result_id") or f"legacy:{index}")
        group_index = group_indices.get(result_id)
        if group_index is None:
            group_indices[result_id] = len(groups)
            groups.append((result_id, [record]))
        else:
            groups[group_index][1].append(record)
    if len(groups) <= keep:
        return 0
    retained_groups = groups[-keep:] if keep else []
    kept_result_ids = {result_id for result_id, _ in retained_groups}
    for result_id, records in groups:
        if any((path := comfy_output_path(record)) is not None and path in _protected for record in records):
            kept_result_ids.add(result_id)
    dropped_groups = [(result_id, records) for result_id, records in groups if result_id not in kept_result_ids]
    retained_paths = {
        path for result_id, records in groups if result_id in kept_result_ids
        for record in records if (path := comfy_output_path(record)) is not None
    }
    failed_result_ids: set[str] = set()
    failures: list[str] = []
    removed = 0
    for result_id, records in dropped_groups:
        group_failed = False
        for record in records:
            path = comfy_output_path(record)
            if path is None:
                failures.append(f"could not resolve ComfyUI output path for {record.get('filename', '')}")
                group_failed = True
            elif path in retained_paths:
                continue
            elif path.is_file():
                try:
                    path.unlink()
                    removed += 1
                except OSError as exc:
                    failures.append(f"{path}: {exc}")
                    group_failed = True
        if group_failed:
            failed_result_ids.add(result_id)
    retained_result_ids = kept_result_ids | failed_result_ids
    _save([
        record for index, record in enumerate(entries)
        if str(record.get("result_id") or f"legacy:{index}") in retained_result_ids
    ])
    if failures:
        raise OSError("could not prune tracked ComfyUI outputs: " + "; ".join(failures))
    return removed


def last_record_for_key(key: str) -> dict | None:
    key = key.strip()
    if not key:
        return None
    with _lock:
        for record in reversed(_load()):
            if str(record.get("key") or "") == key:
                return record
    return None