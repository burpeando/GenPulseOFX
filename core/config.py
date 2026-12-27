# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Machine config: which ComfyUI to launch, and which Python runs the daemon.

Lives in %LOCALAPPDATA%\\GenPulse\\config.json (override the file location
with GENPULSE_CONFIG). Per-field environment variables win over the file:

    GENPULSE_COMFY_DIR
    GENPULSE_COMFY_PYTHON
    GENPULSE_COMFY_URL
    GENPULSE_EXTRA_ARGS
    GENPULSE_DAEMON_PYTHON
    GENPULSE_DAEMON_SRC
    GENPULSE_UPLOAD_FORMAT
    GENPULSE_RESULTS_EXPORT_DIR
    GENPULSE_COMFY_INPUT_KEEP
    GENPULSE_COMFY_OUTPUT_KEEP
    GENPULSE_SESSION_KEEP
    GENPULSE_LANGUAGE
"""

from __future__ import annotations

import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from core.paths import config_path


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class BridgeConfig:
    comfy_dir: str
    comfy_python: str
    comfy_url: str
    extra_args: list[str]
    daemon_python: str
    daemon_src: str
    upload_format: str
    results_export_dir: str
    comfy_input_keep: int
    comfy_output_keep: int
    session_keep: int
    language: str
    sequence_chunk_frames: int
    sequence_io_pack: str


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _read_file() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"could not read {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must be a JSON object")
    return data


def _text_field(data: dict, key: str) -> str:
    value = data.get(key, "")
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise ConfigError(f"{key} in {config_path()} must be a string")
    return value.strip()


def _int_field(data: dict, key: str, default: int, env_name: str) -> int:
    raw = _env(env_name)
    if raw:
        try:
            return int(raw)
        except ValueError as exc:
            raise ConfigError(f"{env_name} must be an integer") from exc
    value = data.get(key, default)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ConfigError(f"{key} in {config_path()} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{key} in {config_path()} must be an integer") from exc


def parse_extra_args(value: object) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return shlex.split(value, posix=False)
    if isinstance(value, list):
        args: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ConfigError(f"extra_args in {config_path()} must be a list of strings")
            args.append(item)
        return args
    raise ConfigError(f"extra_args in {config_path()} must be a list of strings")


def load_config() -> BridgeConfig:
    data = _read_file()
    extra_env = _env("GENPULSE_EXTRA_ARGS")
    url = _env("GENPULSE_COMFY_URL") or _text_field(data, "comfy_url") or "http://127.0.0.1:8188"
    upload = _env("GENPULSE_UPLOAD_FORMAT") or _text_field(data, "upload_format") or "exr"
    upload = upload.lower()
    if upload not in ("exr", "png8"):
        raise ConfigError(f"upload_format must be exr or png8 ({config_path()})")
    output_keep = _int_field(data, "comfy_output_keep", 25, "GENPULSE_COMFY_OUTPUT_KEEP")
    language = _env("GENPULSE_LANGUAGE") or _text_field(data, "language") or "en"
    return BridgeConfig(
        comfy_dir=_env("GENPULSE_COMFY_DIR") or _text_field(data, "comfy_dir"),
        comfy_python=_env("GENPULSE_COMFY_PYTHON") or _text_field(data, "comfy_python"),
        comfy_url=url.rstrip("/"),
        extra_args=parse_extra_args(extra_env if extra_env else data.get("extra_args")),
        daemon_python=_env("GENPULSE_DAEMON_PYTHON") or _text_field(data, "daemon_python"),
        daemon_src=_env("GENPULSE_DAEMON_SRC") or _text_field(data, "daemon_src"),
        upload_format=upload,
        results_export_dir=_env("GENPULSE_RESULTS_EXPORT_DIR")
        or _text_field(data, "results_export_dir"),
        comfy_input_keep=_int_field(data, "comfy_input_keep", output_keep, "GENPULSE_COMFY_INPUT_KEEP"),
        comfy_output_keep=output_keep,
        session_keep=_int_field(data, "session_keep", 50, "GENPULSE_SESSION_KEEP"),
        language="es" if language.strip().lower() == "es" else "en",
        sequence_chunk_frames=_int_field(data, "sequence_chunk_frames", 32, "GENPULSE_SEQUENCE_CHUNK_FRAMES"),
        sequence_io_pack=_env("GENPULSE_SEQUENCE_IO_PACK") or _text_field(data, "sequence_io_pack"),
    )


def comfy_config_error(cfg: BridgeConfig) -> str | None:
    """Why this config cannot launch ComfyUI, or None when it can."""
    where = str(config_path())
    if not cfg.comfy_url.startswith(("http://", "https://")):
        return f"comfy_url must start with http:// or https:// ({where})"
    if not cfg.comfy_dir or not cfg.comfy_python:
        return (
            f"ComfyUI is not running at {cfg.comfy_url}. "
            f"Set comfy_dir and comfy_python in {where}. "
            "Copy 01_src/config.example.json to that path."
        )
    root = Path(cfg.comfy_dir)
    if not (root / "main.py").is_file():
        return f"comfy_dir has no main.py: {root} ({where})"
    if not Path(cfg.comfy_python).is_file():
        return f"comfy_python not found: {cfg.comfy_python} ({where})"
    return None


def _has_option(args: list[str], name: str) -> bool:
    prefix = name + "="
    return any(arg == name or arg.startswith(prefix) for arg in args)


# ComfyUI's logger copies stdout's encoding. A hidden process has no console, so
# Windows uses cp1252 and an emoji from a custom node kills the process. -X utf8
# plus this prelude runs before main.py and makes that copy UTF-8.
# Nuke's DLL search directory is inherited by child processes; clear it before
# ComfyUI imports native extensions, without changing the host or bridge.
_UTF8_BOOT = (
    "import sys,runpy\n"
    "if sys.platform == 'win32':\n"
    " import ctypes\n"
    " kernel32=ctypes.WinDLL('kernel32', use_last_error=True)\n"
    " kernel32.SetDllDirectoryW.argtypes=[ctypes.c_wchar_p]\n"
    " kernel32.SetDllDirectoryW.restype=ctypes.c_int\n"
    " if not kernel32.SetDllDirectoryW(None):\n"
    "  raise ctypes.WinError(ctypes.get_last_error())\n"
    "p=getattr(sys.stdout,'reconfigure',None)\n"
    "q=getattr(sys.stderr,'reconfigure',None)\n"
    "p and p(encoding='utf-8', errors='replace')\n"
    "q and q(encoding='utf-8', errors='replace')\n"
    "m=sys.argv[1]; sys.argv=[m,*sys.argv[2:]]\n"
    "runpy.run_path(m, run_name='__main__')"
)

# The plugin opens one app window. --disable-auto-launch keeps ComfyUI from
# also dropping a tab into the user's normal browser. Skipped when extra_args
# already contains the flag.
_DEFAULT_COMFY_FLAGS = ("--enable-manager", "--disable-auto-launch")


def build_comfy_command(cfg: BridgeConfig) -> list[str]:
    """python main.py, plus extra_args, plus --port/--listen implied by comfy_url."""
    command = [cfg.comfy_python, "-X", "utf8", "-c", _UTF8_BOOT, str(Path(cfg.comfy_dir) / "main.py")]
    command.extend(cfg.extra_args)
    for flag in _DEFAULT_COMFY_FLAGS:
        if not _has_option(cfg.extra_args, flag):
            command.append(flag)
    parsed = urlparse(cfg.comfy_url)
    if parsed.port and parsed.port != 8188 and not _has_option(cfg.extra_args, "--port"):
        command.extend(["--port", str(parsed.port)])
    host = parsed.hostname or ""
    if host not in ("", "127.0.0.1", "localhost") and not _has_option(cfg.extra_args, "--listen"):
        command.extend(["--listen", host])
    return command
