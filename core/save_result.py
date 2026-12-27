# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Copy completed ComfyUI outputs into GenPulse_Results with their workflow."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from core.comfy_client import ComfyError
from core import status_messages as status


def _report_at(report: Callable[[str], None] | None, message: str) -> None:
    if report:
        report(message)


def sanitize_plate_name(name: str, fallback: str) -> str:
    text = str(name or "").strip()
    if not text:
        text = str(fallback or "").strip() or "plate"
    cleaned = []
    for ch in text:
        if ch in "\\/:*?\"<>|" or ord(ch) < 32:
            cleaned.append("_")
        else:
            cleaned.append(ch)
    text = "".join(cleaned).strip(" .")
    return text or "plate"


def _sequence_pattern(first_frame: Path, padding: int) -> Path:
    match = re.search(r"\d+(?=\.exr$)", first_frame.name, re.I)
    if match is None:
        raise ComfyError(f"saved sequence frame has no frame number: {first_frame.name}")
    name = first_frame.name[:match.start()] + f"%0{padding}d" + first_frame.name[match.end():]
    return first_frame.with_name(name)


def _create_export_dir(dest_root: Path, stem: str) -> tuple[Path, str]:
    results_root = dest_root / "GenPulse_Results"
    results_root.mkdir(parents=True, exist_ok=True)
    suffix = 0
    while True:
        candidate_stem = stem if suffix == 0 else f"{stem}_{suffix}"
        export_dir = results_root / candidate_stem
        try:
            export_dir.mkdir()
        except FileExistsError:
            suffix += 1
            continue
        return export_dir, candidate_stem


def _copy_plan(
    export_dir: Path,
    stem: str,
    output_kind: str,
    sources: list[Path],
    numbered: list[tuple[int, Path]],
    padding: int,
    preview_file: Path | None,
) -> list[tuple[Path, Path]]:
    if output_kind == "image":
        return [
            (
                source,
                export_dir
                / (
                    f"{stem}{source.suffix}"
                    if index == 0
                    else f"{stem}_{index:04d}{source.suffix}"
                ),
            )
            for index, source in enumerate(sources)
        ]
    copies = [
        (source, export_dir / f"{stem}.{number:0{padding}d}.exr")
        for number, source in numbered
    ]
    if preview_file is not None:
        preview = Path(preview_file)
        copies.append((preview, export_dir / f"{stem}_metadata{preview.suffix}"))
    return copies


def _read_path(
    export_dir: Path,
    stem: str,
    output_kind: str,
    sources: list[Path],
    numbered: list[tuple[int, Path]],
    padding: int,
) -> Path:
    if output_kind == "image":
        return export_dir / f"{stem}{sources[0].suffix}"
    first_frame = export_dir / f"{stem}.{numbered[0][0]:0{padding}d}.exr"
    return _sequence_pattern(first_frame, padding)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ComfyError(f"could not compare saved output {path}: {exc}") from exc
    return digest.hexdigest()


def _find_identical_result(
    results_root: Path,
    output_kind: str,
    sources: list[Path],
    numbered: list[tuple[int, Path]],
    workflow_json: dict[str, Any],
    padding: int,
    preview_file: Path | None,
) -> tuple[Path, Path] | None:
    source_hashes = [_sha256(source) for source, _ in _copy_plan(
        Path(), "", output_kind, sources, numbered, padding, preview_file
    )]
    try:
        candidates = sorted(results_root.iterdir(), key=lambda path: path.name.casefold())
    except OSError as exc:
        raise ComfyError(f"could not inspect saved results in {results_root}: {exc}") from exc

    for candidate in candidates:
        if not candidate.is_dir():
            continue
        workflow_path = candidate / "workflow.json"
        try:
            existing_workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except json.JSONDecodeError:
            continue
        except OSError as exc:
            raise ComfyError(f"could not compare saved workflow {workflow_path}: {exc}") from exc
        if existing_workflow != workflow_json:
            continue

        copy_plan = _copy_plan(
            candidate,
            candidate.name,
            output_kind,
            sources,
            numbered,
            padding,
            preview_file,
        )
        if len(copy_plan) != len(source_hashes):
            continue
        if not all(
            destination.is_file() and _sha256(destination) == source_hash
            for (_, destination), source_hash in zip(copy_plan, source_hashes)
        ):
            continue
        return candidate, _read_path(
            candidate, candidate.name, output_kind, sources, numbered, padding
        )
    return None


def save_completed_output(
    dest_root: Path,
    plate_name: str,
    output_kind: str,
    source_files: list[Path],
    workflow_json: dict[str, Any],
    *,
    padding: int = 4,
    preview_file: Path | None = None,
    report: Callable[[str], None] | None = None,
) -> tuple[Path, Path, bool]:
    if output_kind not in {"image", "sequence"}:
        raise ComfyError(f"unsupported output kind: {output_kind}")
    if not source_files:
        raise ComfyError("the completed ComfyUI workflow has no output files")
    if not workflow_json:
        raise ComfyError("ComfyUI did not return the editable workflow")

    sources = [Path(path) for path in source_files]
    for source in sources:
        if not source.is_file():
            raise ComfyError(f"ComfyUI output file is unavailable: {source}")
    if preview_file is not None and not Path(preview_file).is_file():
        preview_file = None

    numbered: list[tuple[int, Path]] = []
    if output_kind == "image":
        if not sources[0].suffix:
            raise ComfyError(f"ComfyUI image output has no file extension: {sources[0]}")
    else:
        if padding < 1:
            raise ComfyError("sequence padding must be positive")
        for source in sources:
            match = re.search(r"(\d+)(?=\.exr$)", source.name, re.I)
            if match is None:
                raise ComfyError(f"sequence frame has no frame number: {source.name}")
            numbered.append((int(match.group(1)), source))
        numbered.sort(key=lambda item: item[0])
        names = [f"frame.{number:0{padding}d}.exr" for number, _ in numbered]
        if len(names) != len(set(names)):
            raise ComfyError("sequence output contains duplicate frame numbers")

    serialized_workflow = json.dumps(workflow_json, ensure_ascii=False, indent=2)
    dest_root = Path(dest_root)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = sanitize_plate_name(plate_name, f"genpulse_{stamp}")
    results_root = dest_root / "GenPulse_Results"
    try:
        results_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ComfyError(f"could not create results folder {results_root}: {exc}") from exc
    identical = _find_identical_result(
        results_root,
        output_kind,
        sources,
        numbered,
        workflow_json,
        padding,
        preview_file,
    )
    if identical is not None:
        _report_at(report, status.StatusText(status.RESULT_EXISTS))
        return identical[0], identical[1], True

    export_dir, stem = _create_export_dir(dest_root, stem)

    try:
        copy_plan = _copy_plan(
            export_dir, stem, output_kind, sources, numbered, padding, preview_file
        )
        for index, (source, dest) in enumerate(copy_plan):
            if output_kind == "image":
                _report_at(report, status.StatusText(status.SAVING_IMAGE, current=index + 1, total=len(sources)))
            elif index < len(numbered):
                _report_at(report, status.StatusText(status.SAVING_FRAME, current=index + 1, total=len(numbered)))
            shutil.copy2(source, dest)

        workflow_path = export_dir / "workflow.json"
        temporary_workflow = export_dir / "workflow.json.tmp"
        temporary_workflow.write_text(
            serialized_workflow,
            encoding="utf-8",
        )
        temporary_workflow.replace(workflow_path)
    except OSError as exc:
        try:
            shutil.rmtree(export_dir)
        except OSError as cleanup_exc:
            raise ComfyError(
                f"could not save completed output to {export_dir}: {exc}; "
                f"partial folder cleanup also failed: {cleanup_exc}"
            ) from exc
        raise ComfyError(f"could not save completed output to {export_dir}: {exc}") from exc

    return export_dir, _read_path(
        export_dir, stem, output_kind, sources, numbered, padding
    ), False