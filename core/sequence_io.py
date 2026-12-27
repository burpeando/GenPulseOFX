# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""ComfyUI sequence input/output paths and node-pack detection."""

from __future__ import annotations

import re
import math
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from core.comfy_client import ComfyClient, ComfyError
from core.config import load_config
from core.hygiene import comfy_input_root, comfy_output_root, retry_on_lock
from core import status_messages as status


ACES_LOADER = "ACESIOEXRLoader"
ACES_SAVER = "ACESIOEXRSaver"
HQ_LOADER = "LoadEXRFrames"
HQ_SAVER = "SaveEXRFrames"

PACK_ACES = {"id": "aces", "loader": ACES_LOADER, "saver": ACES_SAVER}
PACK_HQ = {"id": "hq", "loader": HQ_LOADER, "saver": HQ_SAVER}

_INSTALL_MSG = (
    "Install ComfyUI-ACES-IO (recommended) or ComfyUI-HQ-Image-Save in ComfyUI custom_nodes, then restart ComfyUI."
)


def _object_info_types(client: ComfyClient) -> set[str]:
    try:
        info = client.object_info()
    except Exception as exc:
        raise ComfyError(f"could not read ComfyUI node list: {exc}") from exc
    if not isinstance(info, dict):
        return set()
    return set(info.keys())


def resolve_io_pack(
    client: ComfyClient, *, require_aces: bool = False, request: dict[str, Any] | None = None,
) -> dict[str, str]:
    cfg = load_config()
    override = str(getattr(cfg, "sequence_io_pack", "") or "").strip().lower()
    if require_aces:
        try:
            info = client.object_info()
        except Exception as exc:
            raise ComfyError(f"could not read ComfyUI node list: {exc}") from exc
        if not isinstance(info, dict) or ACES_LOADER not in info or ACES_SAVER not in info:
            raise ComfyError("Install ComfyUI-ACES-IO and restart ComfyUI; both EXR loader and saver are required.")
        _validate_aces_schema(info, request or {})
        return PACK_ACES
    types = _object_info_types(client)
    if override == "aces":
        if ACES_LOADER in types and ACES_SAVER in types:
            return PACK_ACES
        raise ComfyError(f"sequence_io_pack is aces but {ACES_LOADER}/{ACES_SAVER} not found — {_INSTALL_MSG}")
    if override == "hq":
        if HQ_LOADER in types and HQ_SAVER in types:
            return PACK_HQ
        raise ComfyError(f"sequence_io_pack is hq but {HQ_LOADER}/{HQ_SAVER} not found — {_INSTALL_MSG}")
    if ACES_LOADER in types and ACES_SAVER in types:
        return PACK_ACES
    if HQ_LOADER in types and HQ_SAVER in types:
        return PACK_HQ
    raise ComfyError(_INSTALL_MSG)

def _validate_aces_schema(info: dict[str, Any], request: dict[str, Any]) -> None:
    def inputs_for(node_type: str, required: set[str]) -> dict[str, Any]:
        node = info.get(node_type)
        groups = node.get("input") if isinstance(node, dict) else None
        if not isinstance(groups, dict):
            raise ComfyError(f"{node_type} has an incompatible input schema")
        inputs = {}
        for group in ("required", "optional"):
            values = groups.get(group)
            if isinstance(values, dict):
                inputs.update(values)
        missing = required - inputs.keys()
        if missing:
            raise ComfyError(f"{node_type} is missing controls: {', '.join(sorted(missing))}")
        return inputs

    loader = inputs_for(ACES_LOADER, {
        "file_path", "frame_mode", "first_frame", "last_frame", "preview_fps",
        "colorspace", "output_transform",
    })
    saver = inputs_for(ACES_SAVER, {
        "image", "output_dir", "filename", "start_frame", "colorspace", "input_transform",
    })
    names = info[ACES_LOADER].get("output_name")
    if not isinstance(names, list) or len(names) <= 2 or names[2] != "first_frame":
        raise ComfyError(f"{ACES_LOADER} does not expose the expected first_frame output")
    mode = loader["frame_mode"]
    if not isinstance(mode, (list, tuple)) or not mode or not isinstance(mode[0], list) or not {"single", "range"} <= set(mode[0]):
        raise ComfyError(f"{ACES_LOADER} does not support single and range frame modes")

    def check_value(schema: dict[str, Any], field: str, value: Any) -> None:
        definition = schema[field]
        if (not isinstance(definition, (list, tuple)) or not definition or
                not isinstance(definition[0], str) or definition[0] not in {"INT", "FLOAT"}):
            raise ComfyError(f"Invalid ACES IO schema for {field}")
        options = definition[1] if len(definition) > 1 and isinstance(definition[1], dict) else {}
        if (not isinstance(value, (int, float)) or isinstance(value, bool) or
                not math.isfinite(value) or
                (definition[0] == "INT" and value != int(value)) or
                value < options.get("min", float("-inf")) or value > options.get("max", float("inf"))):
            raise ComfyError(f"Invalid {field} value {value!r} for ACES IO")

    specs = request.get("input_spec")
    specs = specs if isinstance(specs, dict) else {}
    source_inputs = request.get("inputs")
    source_inputs = source_inputs if isinstance(source_inputs, dict) else {}
    for slot in source_inputs:
        spec = specs.get(slot)
        if not isinstance(spec, dict):
            raise ComfyError(f"Missing frame metadata for {slot}")
        if spec.get("kind") == "sequence":
            first, last = spec.get("first"), spec.get("last")
            check_value(loader, "preview_fps", request.get("fps"))
        else:
            first = last = spec.get("frame")
        check_value(loader, "first_frame", first)
        check_value(loader, "last_frame", last)
        check_value(saver, "start_frame", first)
    output = request.get("output_spec")
    if isinstance(output, dict) and output.get("kind") == "sequence":
        check_value(loader, "first_frame", output.get("first"))
        check_value(loader, "last_frame", output.get("last"))
        if not source_inputs:
            check_value(saver, "start_frame", output.get("first"))


def _plate_name(file_num: int, padding: int) -> str:
    return f"plate.{format(file_num, f'0{padding}d')}.exr"


def host_to_file_number(host_frame: float, spec: dict[str, Any]) -> int:
    first = float(spec.get("first") or 0)
    start = int(spec.get("start_number") if spec.get("start_number") is not None else 1001)
    return start + int(round(host_frame - first))


def _host_frames_in_dir(directory: Path, suffix: str) -> list[tuple[float, Path]]:
    out: list[tuple[float, Path]] = []
    if not directory.is_dir():
        return out
    for path in directory.glob("*" + suffix):
        stem = path.stem
        try:
            host = float(stem)
        except ValueError:
            continue
        out.append((host, path))
    out.sort(key=lambda item: item[0])
    return out


def _exr_frames_in_dir(directory: Path) -> list[tuple[float, Path]]:
    return _host_frames_in_dir(directory, ".exr")


def prepare_sequence_slot(
    key: str,
    slot: str,
    raw: str,
    spec: dict[str, Any],
    report: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Prepare captured EXRs in place inside ComfyUI's input folder."""
    root = comfy_input_root()
    if root is None:
        raise ComfyError("comfy_dir is not set — cannot prepare ComfyUI inputs")
    directory = Path(str(raw))
    expected = root / f"genpulse_{key}_{slot}"
    try:
        directory.resolve().relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError) as exc:
        raise ComfyError(f"sequence input is outside ComfyUI's input folder: {directory}") from exc
    if directory.resolve() != expected.resolve():
        raise ComfyError(f"unexpected sequence input folder: {directory}")
    exr_frames = _exr_frames_in_dir(directory)
    if not exr_frames:
        raise ComfyError(f"no sequence frames in {directory}")

    padding = int(spec.get("padding") or 4)
    pattern = directory / f"plate.%0{padding}d.exr"
    numbered_frames = [
        (host_to_file_number(host_t, spec), src, host_t)
        for host_t, src in exr_frames
    ]
    numbers = [file_num for file_num, _, _ in numbered_frames]
    if len(numbers) != len(set(numbers)):
        raise ComfyError(f"sequence input contains duplicate frame numbers: {directory}")
    first_file = min(numbers)
    last_file = max(numbers)
    for index, (file_num, src, _) in enumerate(numbered_frames):
        if report and index % 5 == 0:
            report(status.StatusText(status.PREPARING_FRAME, slot=slot, current=index + 1, total=len(exr_frames)))
        dest = directory / _plate_name(file_num, padding)
        if dest != src:
            try:
                retry_on_lock(lambda src=src, dest=dest: src.replace(dest))
            except OSError as exc:
                raise ComfyError(f"could not rename sequence input {src}: {exc}") from exc
    sample = directory / _plate_name(first_file, padding)
    return {
        "slot": slot,
        "kind": "sequence",
        "path": str(sample),
        "pattern": str(pattern),
        "first": float(spec.get("first") if spec.get("first") is not None else exr_frames[0][0]),
        "last": float(spec.get("last") if spec.get("last") is not None else exr_frames[-1][0]),
        "first_frame": first_file,
        "last_frame": last_file,
        "start_number": int(spec.get("start_number") if spec.get("start_number") is not None else 1001),
        "padding": padding,
    }


def comfy_sequence_output_dir(key: str) -> Path:
    root = comfy_output_root()
    if root is None:
        raise ComfyError("comfy_dir is not set — cannot configure ComfyUI output")
    safe_key = re.sub(r"[^a-zA-Z0-9-]", "", key)
    if not safe_key:
        raise ComfyError("invalid result key for ComfyUI output path")
    return root / f"genpulse_{safe_key}_{uuid4().hex}"


def sequence_output_files(
    node: dict[str, Any],
    output_spec: dict[str, Any],
    comfy_dir: Path | None = None,
    prompt: dict[str, Any] | None = None,
) -> tuple[Path, list[Path]] | None:
    """Resolve the complete EXR range configured on a Comfy sequence saver."""
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return None

    raw_pattern = str(inputs.get("filepath") or "").strip()
    if raw_pattern:
        pattern_path = Path(raw_pattern)
    else:
        output_dir = str(inputs.get("output_dir") or inputs.get("output_directory") or "").strip()
        filename = str(inputs.get("filename") or inputs.get("file_name") or "").strip()
        if not filename:
            return None
        pattern_path = Path(output_dir) / filename if output_dir else Path("output") / filename

    if not pattern_path.is_absolute() and comfy_dir is not None:
        pattern_path = comfy_dir / pattern_path

    placeholder = re.search(r"%0?(\d*)d|#+", pattern_path.name)
    if placeholder is None:
        return None

    first = int(round(float(output_spec.get("first") or 0)))
    last = int(round(float(output_spec.get("last") if output_spec.get("last") is not None else first)))
    frame_count = last - first + 1
    if frame_count <= 0:
        return None

    start = inputs.get("start_frame")
    if isinstance(start, (list, tuple)):
        if len(start) != 2 or start[1] != 2 or not prompt:
            raise ComfyError("Cannot determine the EXR saver's linked start frame")
        loader = prompt.get(str(start[0]))
        if not isinstance(loader, dict) or loader.get("class_type") != ACES_LOADER:
            raise ComfyError("Cannot determine the EXR saver's linked start frame")
        loader_inputs = loader.get("inputs")
        if not isinstance(loader_inputs, dict) or loader_inputs.get("frame_mode") not in {"single", "range"}:
            raise ComfyError("Cannot determine the EXR loader's first frame")
        start = loader_inputs.get("first_frame")
        if not isinstance(start, int):
            raise ComfyError("Cannot determine the EXR loader's first frame")
    if start is None:
        start = output_spec.get("start_number")
    start_number = int(start if start is not None else 1001)
    width = len(placeholder.group(0)) if placeholder.group(0).startswith("#") else int(
        placeholder.group(1) or output_spec.get("padding") or 4
    )
    prefix = pattern_path.name[:placeholder.start()]
    suffix = pattern_path.name[placeholder.end():]
    paths = [
        pattern_path.with_name(f"{prefix}{start_number + offset:0{width}d}{suffix}")
        for offset in range(frame_count)
    ]
    if not paths or not all(path.is_file() for path in paths):
        return None
    return pattern_path.parent, paths


def prepare_arm_files(
    key: str,
    request: dict[str, Any],
    staged: list[dict[str, Any]],
    io_pack: dict[str, str],
    output_spec: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Attach io_pack and optional saver hints for the ComfyUI extension."""
    out: list[dict[str, Any]] = []
    for item in staged:
        entry = dict(item)
        entry["io_pack"] = io_pack["id"]
        out.append(entry)
    if output_spec and (str(output_spec.get("kind") or "") == "sequence" or request.get("io_format") == "aces_exr"):
        out_dir = comfy_sequence_output_dir(key)
        try:
            out_dir.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            raise ComfyError(f"could not create ComfyUI sequence output folder {out_dir}: {exc}") from exc
        padding = int(output_spec.get("padding") or 4)
        start = int(output_spec.get("start_number") if output_spec.get("start_number") is not None else 1001)
        out.append(
            {
                "slot": "__output__",
                "kind": "sequence_output" if output_spec.get("kind") == "sequence" else "image_output",
                "io_pack": io_pack["id"],
                "output_dir": str(out_dir),
                "pattern": str(out_dir / f"plate.%0{padding}d.exr"),
                "start_number": start,
                "padding": padding,
                "first_frame": start,
                "aces_exr": request.get("io_format") == "aces_exr",
            }
        )
    return out