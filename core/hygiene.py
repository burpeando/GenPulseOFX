# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""ComfyUI input retention and daemon log maintenance."""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from typing import Callable
from uuid import uuid4

from core.config import load_config


_INPUT_GROUP = re.compile(r"^genpulse_([a-fA-F0-9]{16})_")
_OUTPUT_GROUP = re.compile(r"^genpulse_([a-fA-F0-9]{16})_[a-fA-F0-9]{32}$")


def comfy_input_root() -> Path | None:
    cfg = load_config()
    if not cfg.comfy_dir:
        return None
    return Path(cfg.comfy_dir) / "input"


def comfy_output_root() -> Path | None:
    cfg = load_config()
    if not cfg.comfy_dir:
        return None
    return Path(cfg.comfy_dir) / "output"


def retry_on_lock(
    action,
    attempts: int = 60,
    delay: float = 0.25,
    on_wait: Callable[[], None] | None = None,
) -> None:
    """Run action, retrying while another process (often a virus scanner) holds the file."""
    for attempt in range(attempts):
        try:
            action()
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            if attempt == 0 and on_wait is not None:
                on_wait()
            time.sleep(delay)


def remove_input_file(path: Path, on_wait: Callable[[], None] | None = None) -> bool:
    """Delete a temporary bridge input. False if it stayed locked; the sweeps remove it later."""
    try:
        retry_on_lock(lambda: path.unlink(missing_ok=True), on_wait=on_wait)
    except OSError:
        return False
    return True


def write_comfy_input_file(
    filename: str, data: bytes, on_wait: Callable[[], None] | None = None
) -> Path:
    root = comfy_input_root()
    if root is None:
        raise OSError("comfy_dir is not set — cannot write ComfyUI input")
    if Path(filename).name != filename or not filename.startswith("genpulse_"):
        raise ValueError("GenPulse input filename must be a simple bridge-owned name")
    root.mkdir(parents=True, exist_ok=True)
    dest = root / filename
    temporary = root / f".{filename}.{uuid4().hex}.tmp"
    try:
        temporary.write_bytes(data)
        retry_on_lock(lambda: temporary.replace(dest), on_wait=on_wait)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_exc:
            raise OSError(
                f"could not write ComfyUI input {dest}: {exc}; "
                f"temporary file cleanup also failed: {cleanup_exc}"
            ) from exc
        raise OSError(f"could not write ComfyUI input {dest}: {exc}") from exc
    return dest


def prune_genpulse_inputs(keep: int, protected_keys: set[str] | None = None) -> int:
    root = comfy_input_root()
    if root is None or not root.is_dir():
        return 0
    keep = max(0, int(keep))
    protected = {key.strip().lower() for key in (protected_keys or set()) if key.strip()}
    groups: dict[str, list[Path]] = {}
    for path in root.iterdir():
        match = _INPUT_GROUP.match(path.name)
        if match:
            groups.setdefault(match.group(1).lower(), []).append(path)
    if len(groups) <= keep:
        return 0

    def modified(key: str) -> float:
        timestamps = []
        for path in groups[key]:
            try:
                timestamps.append(path.stat().st_mtime)
            except OSError:
                continue
        return max(timestamps, default=0.0)

    ordered = sorted(groups, key=modified, reverse=True)
    retained = set(ordered[:keep]) | protected
    failures: list[str] = []
    removed = 0
    for key, paths in groups.items():
        if key in retained:
            continue
        for path in paths:
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink()
                elif path.is_dir():
                    shutil.rmtree(path)
                removed += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                failures.append(f"{path}: {exc}")
    if failures:
        raise OSError("could not prune GenPulse input files: " + "; ".join(failures))
    return removed


def prune_genpulse_output_dirs(keep: int, protected_names: set[str] | None = None) -> int:
    root = comfy_output_root()
    if root is None or not root.is_dir():
        return 0
    keep = max(0, int(keep))
    protected = {name.strip().lower() for name in (protected_names or set()) if name.strip()}
    groups: dict[str, Path] = {}
    for path in root.iterdir():
        match = _OUTPUT_GROUP.match(path.name)
        if match and (path.is_dir() or path.is_symlink()):
            groups[path.name] = path
    if len(groups) <= keep:
        return 0

    def modified(name: str) -> float:
        try:
            return groups[name].stat().st_mtime
        except OSError:
            return 0.0

    ordered = sorted(groups, key=modified, reverse=True)
    retained = {name.lower() for name in ordered[:keep]} | protected
    failures: list[str] = []
    removed = 0
    for name, path in groups.items():
        if name.lower() in retained:
            continue
        try:
            if path.is_symlink():
                path.unlink()
            else:
                shutil.rmtree(path)
            removed += 1
        except FileNotFoundError:
            continue
        except OSError as exc:
            failures.append(f"{path}: {exc}")
    if failures:
        raise OSError("could not prune GenPulse output folders: " + "; ".join(failures))
    return removed


def startup_sweep(max_temp_age_s: float = 86400.0) -> None:
    root = comfy_input_root()
    if root is None or not root.is_dir():
        return
    now = time.time()
    for path in root.glob("genpulse_*.cbf*"):
        try:
            if now - path.stat().st_mtime > max_temp_age_s:
                path.unlink()
        except FileNotFoundError:
            continue


def rotate_log_file(log_path: Path, max_bytes: int = 5 * 1024 * 1024, backups: int = 3) -> None:
    if not log_path.is_file():
        return
    try:
        if log_path.stat().st_size <= max_bytes:
            return
    except OSError:
        return
    for idx in range(backups, 0, -1):
        src = log_path.with_name(f"{log_path.name}.{idx}")
        dst = log_path.with_name(f"{log_path.name}.{idx + 1}")
        if idx == backups and dst.is_file():
            dst.unlink(missing_ok=True)
        if src.is_file():
            if idx == backups:
                src.unlink(missing_ok=True)
            else:
                src.replace(dst)
    rotated = log_path.with_suffix(log_path.suffix + ".1")
    try:
        log_path.replace(rotated)
    except OSError:
        pass
