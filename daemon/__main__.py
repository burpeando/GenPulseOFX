# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Run the local bridge-daemon.

The OFX plugin starts this itself when the named pipe is down. Paths come from
%LOCALAPPDATA%\\GenPulse\\config.json (see config.example.json).

Usage (from 01_src):
    pip install -r requirements.txt
    python -m daemon --install-ext D:\\path\\to\\ComfyUI
    python -m daemon
    python -m daemon --refresh
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

# Allow `python daemon/__main__.py` as well as `python -m daemon`.
_SRC = Path(__file__).resolve().parent.parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from core.comfy_client import ComfyClient, ComfyError  # noqa: E402
from core.paths import catalog_path, comfy_url  # noqa: E402
from core.registry import diff_catalogs, load_catalog  # noqa: E402
from core.hygiene import rotate_log_file, startup_sweep  # noqa: E402
from core.paths import app_data_dir, logs_dir  # noqa: E402
from daemon.jobs import JobStore  # noqa: E402
from daemon.pipe_server import serve_forever  # noqa: E402


def cmd_refresh(url: str) -> int:
    store = JobStore()
    previous = store.catalog()
    try:
        catalog = store.refresh_catalog(ComfyClient(url))
    except ComfyError as exc:
        print(f"refresh failed: {exc}", file=sys.stderr)
        return 1
    diff = diff_catalogs(previous, catalog)
    print(f"catalog hash {catalog.catalog_hash}  ({len(catalog.nodes)} nodes)")
    print(f"saved {catalog_path()}")
    print(f"added={len(diff.added)} removed={len(diff.removed)} modified={len(diff.modified)}")
    if not diff.empty():
        print(json.dumps({"added": diff.added[:40], "removed": diff.removed[:40], "modified": diff.modified[:40]}, indent=2))
    return 0


def cmd_install_ext(comfy_dir: str) -> int:
    root = Path(comfy_dir)
    custom = root / "custom_nodes"
    if not custom.is_dir():
        print(f"not a ComfyUI folder (missing custom_nodes): {root}", file=sys.stderr)
        return 1
    src = Path(__file__).resolve().parent.parent / "GenPulse"
    dest = custom / "GenPulse"
    shutil.copytree(src, dest, dirs_exist_ok=True)
    print(f"installed {dest}")
    print("restart ComfyUI so it loads the extension")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GenPulse local daemon")
    parser.add_argument("--url", default=comfy_url(), help="ComfyUI base URL (default %(default)s)")
    parser.add_argument("--refresh", action="store_true", help="fetch object_info, save catalog, exit")
    parser.add_argument(
        "--install-ext",
        metavar="COMFYUI_DIR",
        help="copy the ComfyUI extension into custom_nodes and exit",
    )
    args = parser.parse_args(argv)

    if args.install_ext:
        return cmd_install_ext(args.install_ext)

    os.environ["GENPULSE_COMFY_URL"] = args.url
    if args.refresh:
        return cmd_refresh(args.url)
    if sys.platform != "win32":
        print("named pipe transport is only implemented on Windows", file=sys.stderr)
        return 2
    app_data_dir().mkdir(parents=True, exist_ok=True)
    rotate_log_file(logs_dir() / "daemon.log")
    startup_sweep()
    serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
