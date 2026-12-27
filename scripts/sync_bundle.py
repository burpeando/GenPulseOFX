#!/usr/bin/env python3
# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Mirror 01_src core/daemon/GenPulse into the Release OFX bundle (no compile)."""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "build" / "GenPulseOFX.ofx.bundle" / "Contents" / "Resources" / "bridge"


def _mirror(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for child in src.rglob("*"):
        if "__pycache__" in child.parts or child.suffix == ".pyc":
            continue
        if child.is_dir():
            continue
        rel = child.relative_to(src)
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(child, out)


def main() -> None:
    if not BUNDLE.is_dir():
        raise SystemExit(f"Bundle bridge folder missing — run scripts\\rebuild-and-sync.ps1 first.\n{BUNDLE}")
    for name in ("core", "daemon", "GenPulse"):
        _mirror(ROOT / name, BUNDLE / name)
    req = ROOT / "requirements.txt"
    if req.is_file():
        shutil.copy2(req, BUNDLE / "requirements.txt")
    shutil.copy2(ROOT / "LICENSE", BUNDLE / "LICENSE")
    shutil.copy2(ROOT / "openfx" / "LICENSE.md", BUNDLE / "OPENFX-LICENSE.md")
    shutil.copy2(ROOT / "openfx" / "Support" / "LICENSE", BUNDLE / "OPENFX-SUPPORT-LICENSE")
    print(f"Synced bridge into:\n  {BUNDLE}")


if __name__ == "__main__":
    main()