# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Metadata-only validation of previously prepared bridge inputs."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from core.comfy_client import ComfyError
from core.config import load_config
from core.hygiene import comfy_input_root
from core.session_records import read_record, update_record


_SLOT = re.compile(r"Source(?:[1-9]|[1-5]\d|6[0-4])")


def input_identities(request: dict[str, Any]) -> dict[str, str]:
    identities = request.get("input_identity")
    if not isinstance(identities, dict):
        return {}
    only = request.get("only_slot", 0)
    return {
        slot: identity for slot, identity in identities.items()
        if isinstance(slot, str) and _SLOT.fullmatch(slot)
        and (not only or slot == f"Source{only}")
        and isinstance(identity, str)
    }


def _settings(request: dict[str, Any]) -> list[str]:
    return [str(request.get("io_format") or "aces_exr"), load_config().upload_format]


def _files(item: dict[str, Any]) -> list[Path]:
    root = comfy_input_root()
    key, slot = item.get("cache_key"), item.get("slot")
    if root is None or not isinstance(key, str) or not re.fullmatch(r"[a-fA-F0-9]{16}", key):
        raise ValueError("Invalid prepared input cache key")
    if not isinstance(slot, str) or not _SLOT.fullmatch(slot):
        raise ValueError("Invalid prepared input slot")
    prefix = f"genpulse_{key}_{slot}"
    if item.get("kind") not in ("image", "sequence"):
        raise ValueError("Invalid prepared input kind")
    if item.get("kind") == "sequence":
        directory = root / prefix
        first, last = int(item["first_frame"]), int(item["last_frame"])
        if last < first:
            raise ValueError("Invalid prepared sequence range")
        padding = int(item["padding"])
        paths = [directory / f"plate.{number:0{padding}d}.exr" for number in range(first, last + 1)]
        if Path(item["path"]).resolve() != paths[0].resolve():
            raise ValueError("Unexpected prepared sequence path")
        if Path(item["pattern"]).resolve() != (directory / f"plate.%0{padding}d.exr").resolve():
            raise ValueError("Unexpected prepared sequence pattern")
    else:
        filename = str(item.get("filename") or "")
        if not re.fullmatch(re.escape(prefix) + r"(?:_-?\d+)?\.(?:exr|png)", filename):
            raise ValueError("Unexpected prepared image filename")
        paths = [root / filename]
        if item.get("path") and Path(item["path"]).resolve() != paths[0].resolve():
            raise ValueError("Unexpected prepared image path")
    for path in paths:
        path.resolve().relative_to(root.resolve())
    return paths


def _stamps(item: dict[str, Any]) -> list[list[Any]]:
    stamps = []
    for path in _files(item):
        stat = path.stat()
        if not path.is_file() or stat.st_size <= 0:
            raise ValueError("Prepared input file is empty or unavailable")
        stamps.append([str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])
    return stamps


def cached_inputs(request: dict[str, Any]) -> dict[str, dict[str, Any]]:
    project, node = str(request.get("project_path") or ""), str(request.get("node_id") or "")
    if not project or not node:
        return {}
    try:
        record = read_record(project, node) or {}
    except ComfyError as exc:
        logging.warning("Input cache cannot be read; inputs must be exported: %s", exc)
        return {}
    manifest = record.get("prepared_inputs")
    if not isinstance(manifest, dict):
        return {}
    cached = {}
    for slot, identity in input_identities(request).items():
        entry = manifest.get(slot)
        if not identity or not isinstance(entry, dict) or entry.get("identity") != identity:
            continue
        try:
            item = entry["item"]
            if (isinstance(item, dict) and item.get("slot") == slot
                    and entry.get("settings") == _settings(request) and entry["files"] == _stamps(item)):
                cached[slot] = dict(item)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            logging.warning("Cached %s is unavailable; it must be exported: %s", slot, exc)
    return cached


def remember_inputs(request: dict[str, Any], items: list[dict[str, Any]]) -> None:
    identities = input_identities(request)
    project, node = str(request.get("project_path") or ""), str(request.get("node_id") or "")
    if not identities or not project or not node:
        return
    entries = {}
    for item in items:
        slot = item["slot"]
        identity = identities.get(slot)
        if identity:
            entries[slot] = {
                "identity": identity, "settings": _settings(request), "item": item, "files": _stamps(item),
            }

    def finish(record: dict[str, Any]) -> None:
        manifest = record.get("prepared_inputs")
        if not isinstance(manifest, dict):
            manifest = {}
            record["prepared_inputs"] = manifest
        for slot in identities:
            manifest.pop(slot, None)
        manifest.update(entries)

    update_record(project, node, load_config().session_keep, finish)
