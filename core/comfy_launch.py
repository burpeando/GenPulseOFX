# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Start the user's ComfyUI when a job needs it and nothing is listening."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from subprocess import list2cmdline
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime
from typing import Callable, Generator
from urllib.parse import urlparse

import requests

from core.config import BridgeConfig, ConfigError, build_comfy_command, comfy_config_error, load_config
from core.comfy_client import ComfyError
from core.paths import logs_dir
from core import status_messages as status

# Serializes launches inside this process. The named mutex covers a second daemon.
_LOCK_NAME = "Local\\GenPulseComfyLaunch"

# The process we started. A later job waits on it instead of launching a second ComfyUI.
_child: subprocess.Popen | None = None


def _running_child() -> subprocess.Popen | None:
    global _child
    if _child is None:
        return None
    if _child.poll() is not None:
        _child = None
        return None
    return _child


def comfy_reachable(url: str, timeout: float = 0.8) -> bool:
    try:
        response = requests.get(url.rstrip("/") + "/queue", timeout=timeout)
    except requests.RequestException:
        return False
    return response.status_code < 500


def _log_tail(limit: int = 600) -> str:
    path = logs_dir() / "comfyui.log"
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    text = data[-limit:].decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def _comfy_env() -> dict[str, str]:
    # Natron's PYTHONHOME/PYTHONPATH must not leak into ComfyUI.
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP"):
        env.pop(key, None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8:replace"
    return env


def _note_launch(command: list[str]) -> None:
    log_path = logs_dir() / "comfyui.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    shown = " ".join(command)
    with open(log_path, "ab", buffering=0) as log:
        log.write(f"\n--- {stamp} {shown}\n".encode("utf-8", "replace"))


class _VisibleProcess:
    """Process handle from CreateProcess. poll() matches subprocess.Popen."""

    def __init__(self, handle: int, pid: int) -> None:
        self._handle = handle
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is not None or not self._handle:
            return self.returncode
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(self._handle, ctypes.byref(code)):
            return None
        if code.value == 259:  # STILL_ACTIVE
            return None
        self.returncode = int(code.value)
        kernel32.CloseHandle(self._handle)
        self._handle = 0
        return self.returncode

    def terminate(self) -> None:
        if not self._handle:
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.TerminateProcess(self._handle, 1)
        kernel32.CloseHandle(self._handle)
        self._handle = 0
        self.returncode = 1


def _windows_env_block(env: dict[str, str]) -> ctypes.Array:
    # CreateProcessW wants UTF-16 name=value pairs, each ending in NUL, plus a final NUL.
    text = "".join(f"{key}={value}\0" for key, value in env.items()) + "\0"
    return ctypes.create_unicode_buffer(text)


def _spawn_visible_console(command: list[str], cwd: str, env: dict[str, str]) -> _VisibleProcess:
    """New console window. Do not inherit the bridge log handles."""

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
    ]
    kernel32.CreateProcessW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    startup = STARTUPINFOW()
    startup.cb = ctypes.sizeof(STARTUPINFOW)
    startup.lpTitle = "ComfyUI"
    startup.dwFlags = 0x00000001  # STARTF_USESHOWWINDOW, not STARTF_USESTDHANDLES
    startup.wShowWindow = 1  # SW_SHOWNORMAL
    environment = _windows_env_block(env)
    # CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP | CREATE_UNICODE_ENVIRONMENT.
    # The last attempt also breaks away from Natron's job, which can hide a window.
    process = PROCESS_INFORMATION()
    ok = False
    for flags in (0x00000010 | 0x00000200 | 0x00000400 | 0x01000000,
                  0x00000010 | 0x00000200 | 0x00000400):
        command_line = ctypes.create_unicode_buffer(list2cmdline(command))
        process = PROCESS_INFORMATION()
        ok = bool(kernel32.CreateProcessW(
            command[0], command_line, None, None, False, flags,
            ctypes.cast(environment, ctypes.c_void_p), cwd,
            ctypes.byref(startup), ctypes.byref(process),
        ))
        if ok:
            break
    if not ok:
        raise ComfyError(f"could not open the ComfyUI window ({ctypes.get_last_error()})")
    kernel32.CloseHandle(process.hThread)
    return _VisibleProcess(int(process.hProcess), int(process.dwProcessId))


def start_comfy_process(cfg: BridgeConfig) -> subprocess.Popen:
    command = build_comfy_command(cfg)
    _note_launch(command)
    env = _comfy_env()
    if sys.platform != "win32":
        return subprocess.Popen(command, cwd=cfg.comfy_dir, start_new_session=True, env=env)
    # The bridge has no console and its stdout is a log file. Popen would hand
    # those handles to ComfyUI, so no window appears and cp1252 crashes on an emoji.
    return _spawn_visible_console(command, cfg.comfy_dir, env)


@contextmanager
def _launch_lock(timeout_ms: int):
    if sys.platform != "win32":
        yield
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel32.ReleaseMutex.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateMutexW(None, False, _LOCK_NAME)
    if not handle:
        raise ComfyError(f"could not lock ComfyUI launch ({ctypes.get_last_error()})")
    wait = kernel32.WaitForSingleObject(handle, max(0, timeout_ms))
    if wait not in (0, 0x80):  # WAIT_OBJECT_0, WAIT_ABANDONED
        kernel32.CloseHandle(handle)
        raise ComfyError("timed out waiting for another ComfyUI launch to finish")
    try:
        yield
    finally:
        kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)


def ensure_comfy(
    timeout_s: float | None = None,
    *,
    probe: Callable[[str], bool] | None = None,
    spawn: Callable[[BridgeConfig], subprocess.Popen] | None = None,
    pause: Callable[[], None] | None = None,
    report: Callable[[str], None] | None = None,
) -> None:
    """Return when ComfyUI answers. Start it from config when it does not.

    `probe`, `spawn`, and `pause` exist so tests can run without a real ComfyUI.
    `report` receives a new sentence whenever the step changes, and once a
    second while ComfyUI is still booting, so a hang is visible as a rising count.
    """
    def say(message: str) -> None:
        if report is not None:
            report(message)

    try:
        cfg = load_config()
    except ConfigError as exc:
        raise ComfyError(str(exc)) from exc

    probe_fn = probe or comfy_reachable
    say(status.StatusText(status.CHECK_RUNNING))
    if probe_fn(cfg.comfy_url):
        say(status.StatusText(status.COMFY_RUNNING))
        return

    problem = comfy_config_error(cfg)
    if problem:
        raise ComfyError(problem)

    if timeout_s is None:
        timeout_s = float(os.environ.get("GENPULSE_COMFY_START_TIMEOUT", "180"))
    spawn_fn = spawn or start_comfy_process
    pause_fn = pause or (lambda: time.sleep(0.4))
    log_path = logs_dir() / "comfyui.log"

    with _launch_lock(int(timeout_s * 1000) + 5000):
        if probe_fn(cfg.comfy_url):
            say(status.StatusText(status.COMFY_RUNNING))
            return
        child = _running_child() if spawn is None else None
        if child is None:
            say(status.StatusText(status.STARTING_COMFY))
            child = spawn_fn(cfg)
            if spawn is None:
                global _child
                _child = child
        else:
            say(status.StatusText(status.COMFY_STARTING))
        started = time.monotonic()
        deadline = started + timeout_s
        last_reported = -1
        while True:
            if probe_fn(cfg.comfy_url):
                say(status.StatusText(status.COMFY_RUNNING))
                return
            code = child.poll()
            if code is not None:
                tail = _log_tail()
                detail = f" {tail}" if tail else ""
                raise ComfyError(f"ComfyUI exited with code {code}.{detail} Log: {log_path}")
            now = time.monotonic()
            if now >= deadline:
                raise ComfyError(
                    f"ComfyUI did not answer at {cfg.comfy_url} within {int(timeout_s)}s. Log: {log_path}"
                )
            elapsed = int(now - started)
            if elapsed != last_reported:
                last_reported = elapsed
                say(status.StatusText(status.WAITING_COMFY, elapsed=elapsed))
            pause_fn()


def _terminate_child() -> bool:
    global _child
    child = _child
    _child = None
    if child is None or child.poll() is not None:
        return False
    child.terminate()
    return True


def _listening_pids(port: int) -> list[int] | None:
    flags = 0x08000000 if sys.platform == "win32" else 0
    try:
        output = subprocess.check_output(
            ["netstat", "-ano", "-p", "tcp"],
            text=True,
            errors="replace",
            creationflags=flags,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    suffix = f":{port}"
    listeners: list[int] = []
    found_listener = False
    for line in output.splitlines():
        upper = line.upper()
        if "LISTENING" not in upper and "ESCUCHANDO" not in upper:
            continue
        found_listener = True
        parts = line.split()
        if len(parts) < 2:
            return None
        if not parts[1].endswith(suffix):
            continue
        if not parts[-1].isdigit():
            return None
        listeners.append(int(parts[-1]))
    return listeners if found_listener else None


def _listening_pid(port: int) -> int | None:
    listeners = _listening_pids(port)
    if listeners is None:
        return None
    return next((pid for pid in listeners if pid > 4 and pid != os.getpid()), None)


def _terminate_pid(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 15)
        except OSError:
            return False
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not handle:
        return False
    ok = bool(kernel32.TerminateProcess(handle, 1))
    kernel32.CloseHandle(handle)
    return ok


@contextmanager
def _watch_local_server(url: str, pid: int | None) -> Generator[Callable[[], bool], None, None]:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if (
        sys.platform != "win32" or not pid or
        host.lower() not in {"localhost", "127.0.0.1", "::1"} or
        not comfy_reachable(url)
    ):
        yield lambda: False
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        yield lambda: False
        return
    try:
        yield lambda: (
            kernel32.WaitForSingleObject(handle, 2000) == 0 and
            _listening_pids(port) == []
        )
    finally:
        kernel32.CloseHandle(handle)


def stop_comfy(close_session_id: str | None = None) -> str:
    """Close browser window(s) and ComfyUI when no bridge session needs it."""
    from core.browser_window import (
        browser_is_open,
        close_comfy_window,
        close_session_tab,
        session_has_other_users,
    )

    shared = bool(close_session_id and session_has_other_users(close_session_id))
    if shared:
        if close_session_tab(close_session_id):
            return "Closed this node's ComfyUI tab; ComfyUI remains open for other nodes"
        return "Could not close this node's ComfyUI tab; ComfyUI remains open for other nodes"
    closed_window = close_comfy_window(close_session_id)
    if close_session_id and browser_is_open(close_session_id):
        return "Could not close ComfyUI window; it is still open"
    if close_session_id and browser_is_open():
        return "Closed ComfyUI window" if closed_window else "ComfyUI remains open for other nodes"
    try:
        url = load_config().comfy_url
        parsed = urlparse(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        initial_listener = _listening_pid(port)
    except (ConfigError, OSError, ValueError):
        url = ""
        port = 8188
        initial_listener = None
    with _watch_local_server(url, initial_listener) as server_stopped:
        closed_child = _terminate_child()
        listener = _listening_pid(port)
        closed_listener = bool(listener) and _terminate_pid(listener)
        if not close_session_id:
            closed_window = closed_window or close_comfy_window(None)
        if close_session_id:
            if (closed_child or closed_listener) and server_stopped():
                return status.StatusText(status.COMFY_STOPPED, time=datetime.now().strftime("%H:%M:%S"))
            return status.StatusText(status.COMFY_STOP_UNCONFIRMED)
        if closed_child or closed_listener or closed_window:
            return "Closed ComfyUI"
        return "ComfyUI is not running"
