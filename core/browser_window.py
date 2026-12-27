# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Track GenPulse sessions in a shared ComfyUI window with isolated fallbacks."""

from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_lock = threading.RLock()
_icon_lock = threading.Lock()
_icon_handles: dict[int, int] = {}


@dataclass(frozen=True)
class BrowserWindow:
    window_id: str
    hwnd: int
    fallback: bool = False


_sessions: dict[str, BrowserWindow] = {}
_windows: dict[str, BrowserWindow] = {}
_shared_window: BrowserWindow | None = None


def _chromium_user_data_dir() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    profile = root / "GenPulse" / "chromium_app"
    profile.mkdir(parents=True, exist_ok=True)
    return profile


def build_session_url(
    base_url: str,
    session_id: str,
    instance_label: str,
    *,
    window_id: str = "",
    fallback: bool = False,
) -> str:
    session_id = (session_id or "default").strip() or "default"
    label = (instance_label or "GenPulse").strip() or "GenPulse"
    parsed = urlparse(base_url.rstrip("/"))
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["genpulse_session"] = session_id
    query["genpulse_label"] = label
    if window_id:
        query["genpulse_window"] = window_id
    else:
        query.pop("genpulse_window", None)
    if fallback:
        query["genpulse_fallback"] = "1"
    else:
        query.pop("genpulse_fallback", None)
    return urlunparse(parsed._replace(query=urlencode(query)))


def browser_launch_args(exe: str, url: str) -> list[str]:
    name = Path(exe).name.lower()
    if "firefox" in name:
        return [exe, "-new-window", url]
    profile = _chromium_user_data_dir()
    return [
        exe,
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        f"--app={url}",
    ]


def _purge_dead_sessions() -> None:
    global _shared_window
    dead_windows = {
        window_id
        for window_id, window in _windows.items()
        if not _window_is_open(window)
    }
    for window_id in dead_windows:
        _windows.pop(window_id, None)
    dead = [sid for sid, window in _sessions.items() if not _window_is_open(window)]
    for sid in dead:
        _sessions.pop(sid, None)
    if _shared_window and (
        _shared_window.window_id in dead_windows or not _window_is_open(_shared_window)
    ):
        _shared_window = None


def _window_is_open(window: BrowserWindow) -> bool:
    if not window.hwnd:
        return False
    return sys.platform != "win32" or bool(_user32().IsWindow(window.hwnd))


def window_icon_png() -> Path | None:
    here = Path(__file__).resolve()
    name = "studio.burp.genpulse.GenPulseNode.png"
    candidates = (
        here.parent.parent.parent / name,
        here.parent.parent / "resources" / name,
        here.parent.parent / "GenPulse" / "js" / name,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _png_as_ico_bytes(png: bytes) -> bytes:
    # Vista+ ICO files may store a PNG image directly.
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png), 22)
    return header + entry + png


def _window_icon_handle(size: int) -> int:
    cached = _icon_handles.get(size)
    if cached:
        return cached
    png_path = window_icon_png()
    if png_path is None:
        return 0
    import ctypes
    from ctypes import wintypes

    ico_path = Path(tempfile.gettempdir()) / "genpulse-window.ico"
    try:
        ico_path.write_bytes(_png_as_ico_bytes(png_path.read_bytes()))
    except OSError:
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HANDLE
    handle = user32.LoadImageW(None, str(ico_path), 1, size, size, 0x0010)
    if handle:
        _icon_handles[size] = int(handle)
        return int(handle)
    return 0


def apply_window_icon(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    from ctypes import wintypes

    with _icon_lock:
        big = _window_icon_handle(32)
        small = _window_icon_handle(16)
    if not big and not small:
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    if big:
        user32.SendMessageW(hwnd, 0x0080, 1, big)  # WM_SETICON, ICON_BIG
    if small:
        user32.SendMessageW(hwnd, 0x0080, 0, small)  # WM_SETICON, ICON_SMALL


def _apply_window_icon_soon(hwnd: int) -> None:
    apply_window_icon(hwnd)

    def retry() -> None:
        for delay in (0.4, 1.2):
            time.sleep(delay)
            apply_window_icon(hwnd)

    threading.Thread(target=retry, daemon=True).start()


def _focus_window(window: BrowserWindow) -> None:
    if sys.platform != "win32":
        return
    from ctypes import wintypes

    apply_window_icon(window.hwnd)
    user32 = _user32()
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow(window.hwnd)


def session_window_id(session_id: str) -> str | None:
    with _lock:
        _purge_dead_sessions()
        window = _sessions.get(session_id)
        return window.window_id if window else None


def session_has_other_users(session_id: str) -> bool:
    with _lock:
        window = _sessions.get(session_id)
        return bool(
            window
            and any(
                other_id != session_id and other == window
                for other_id, other in _sessions.items()
            )
        )


def session_windows() -> dict[str, set[str]]:
    with _lock:
        _purge_dead_sessions()
        result = {window_id: set() for window_id in _windows}
        for session_id, window in _sessions.items():
            result.setdefault(window.window_id, set()).add(session_id)
        return result


def reconcile_workflow_sessions(registered: dict[str, set[str]]) -> list[str]:
    global _shared_window
    closed: list[str] = []
    with _lock:
        _purge_dead_sessions()
        for session_id, window in list(_sessions.items()):
            active_sessions = registered.get(window.window_id)
            if active_sessions is not None and session_id not in active_sessions:
                _sessions.pop(session_id, None)

        for window_id, active_sessions in registered.items():
            window = _windows.get(window_id)
            if not window:
                continue
            for session_id in active_sessions:
                current = _sessions.get(session_id)
                if current and current.window_id != window_id:
                    _sessions.pop(session_id, None)
                _sessions[session_id] = window

        for window_id, window in list(_windows.items()):
            if window_id not in registered:
                continue
            if any(other == window for other in _sessions.values()):
                continue
            if not _close_browser_window(window):
                continue
            _windows.pop(window_id, None)
            closed.append(window_id)
            if _shared_window == window:
                _shared_window = None
    return closed


def release_comfy_session(session_id: str, window_id: str | None = None) -> bool:
    global _shared_window
    with _lock:
        window = _sessions.get(session_id)
        if not window or (window_id and window.window_id != window_id):
            return False
        _sessions.pop(session_id, None)
        if _shared_window == window and not any(
            other == window for other in _sessions.values()
        ):
            _shared_window = None
        return True


def close_session_tab(session_id: str, timeout_s: float = 60.0) -> bool:
    """Close the workflow tab a node uses in a shared window and release its session."""
    from urllib.parse import urlencode

    from core.comfy_client import ComfyClient, ComfyError
    from core.paths import comfy_url

    with _lock:
        _purge_dead_sessions()
        window = _sessions.get(session_id)
    if not window:
        return False
    if sys.platform != "win32":
        return release_comfy_session(session_id, window.window_id)

    client = ComfyClient(comfy_url(), timeout=0.5)
    query = urlencode({"session_id": session_id, "window_id": window.window_id})
    try:
        reply = client.post_json(
            "/genpulse/close-session",
            {"session_id": session_id, "window_id": window.window_id},
        )
        if not isinstance(reply, dict) or not reply.get("ok"):
            return False
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            reply = client.get_json(f"/genpulse/session?{query}")
            if isinstance(reply, dict) and reply.get("close_error"):
                return False
            if isinstance(reply, dict) and reply.get("open") is False:
                return release_comfy_session(session_id, window.window_id)
            time.sleep(0.1)
    except ComfyError:
        return False
    return False


def browser_is_open(session_id: str | None = None) -> bool:
    with _lock:
        _purge_dead_sessions()
        if session_id:
            return session_id in _sessions
        return bool(_sessions)


def open_comfy_window(
    url: str,
    session_id: str = "default",
    instance_label: str = "",
    *,
    force_new: bool = False,
) -> str:
    global _shared_window
    session_id = (session_id or "default").strip() or "default"
    label = instance_label or "GenPulse"
    with _lock:
        _purge_dead_sessions()
        if not force_new:
            existing = _sessions.get(session_id)
            if existing:
                _windows[existing.window_id] = existing
                _focus_window(existing)
                return existing.window_id
            if _shared_window:
                _sessions[session_id] = _shared_window
                _windows[_shared_window.window_id] = _shared_window
                _focus_window(_shared_window)
                return _shared_window.window_id

        window_id = uuid.uuid4().hex
        target = build_session_url(
            url,
            session_id,
            label,
            window_id=window_id,
            fallback=force_new,
        )
        if sys.platform != "win32":
            import webbrowser
            webbrowser.open(target, new=1)
            window = BrowserWindow(window_id, 1, force_new)
        else:
            before = _window_handles()
            exe = _default_browser_exe()
            if not exe:
                raise RuntimeError("could not find the default browser")
            subprocess.Popen(
                browser_launch_args(exe, target),
                close_fds=True,
                creationflags=0x08000000,
            )
            found = _wait_for_new_window(before, label)
            if not found:
                raise RuntimeError("could not track the new ComfyUI browser window")
            window = BrowserWindow(window_id, found, force_new)
            _apply_window_icon_soon(found)
        _sessions[session_id] = window
        _windows[window.window_id] = window
        if not force_new:
            _shared_window = window
        return window_id


def close_comfy_window(session_id: str | None = None) -> bool:
    global _shared_window
    with _lock:
        _purge_dead_sessions()
        if session_id:
            window = _sessions.get(session_id)
            if not window:
                return False
            still_used = any(
                sid != session_id and other == window
                for sid, other in _sessions.items()
            )
            if still_used:
                return False
            targets = [window]
        else:
            targets = list({window.window_id: window for window in _sessions.values()}.values())
        closed_ids: set[str] = set()
        for window in targets:
            if _close_browser_window(window):
                closed_ids.add(window.window_id)
        for sid, window in list(_sessions.items()):
            if window.window_id in closed_ids and (session_id is None or sid == session_id):
                _sessions.pop(sid, None)
        for window_id in closed_ids:
            _windows.pop(window_id, None)
        if _shared_window and not any(
            other == _shared_window for other in _sessions.values()
        ):
            _shared_window = None
    return bool(closed_ids)


def _close_browser_window(window: BrowserWindow) -> bool:
    if sys.platform != "win32":
        return True
    return (
        _prepare_window_close(window.window_id)
        and _window_is_open(window)
        and _request_window_close(window.hwnd)
    )


def _prepare_window_close(window_id: str, timeout_s: float = 2.0) -> bool:
    from core.comfy_client import ComfyClient, ComfyError
    from core.paths import comfy_url

    client = ComfyClient(comfy_url(), timeout=0.5)
    request_id = uuid.uuid4().hex
    try:
        reply = client.post_json(
            "/genpulse/prepare-close",
            {"window_id": window_id, "request_id": request_id},
        )
        if not isinstance(reply, dict) or not reply.get("ok"):
            return False
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            reply = client.get_json(
                f"/genpulse/close-ready?window_id={window_id}&request_id={request_id}"
            )
            if isinstance(reply, dict) and reply.get("ready") is True:
                return True
            time.sleep(0.05)
    except ComfyError:
        return False
    return False


def _request_window_close(hwnd: int) -> bool:
    user32 = _user32()
    return bool(user32.PostMessageW(hwnd, 0x0010, 0, 0))


def _local_appdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))


def _default_browser_exe() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice",
        ) as key:
            prog_id, _ = winreg.QueryValueEx(key, "ProgId")
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, str(prog_id) + r"\shell\open\command") as key:
            command, _ = winreg.QueryValueEx(key, "")
    except OSError:
        command = ""
    exe = _exe_from_command(str(command))
    if exe and Path(exe).is_file():
        return exe
    local = _local_appdata()
    candidates = [
        local / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _exe_from_command(command: str) -> str:
    command = command.strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 1 else ""
    return command.split(" ", 1)[0] if command else ""


def _user32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.EnumWindows.restype = wintypes.BOOL
    return user32


def _window_handles() -> set[int]:
    import ctypes
    from ctypes import wintypes

    user32 = _user32()
    found: set[int] = set()

    def visit(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            found.add(int(hwnd))
        return True

    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows.argtypes = [type(enum_proc), wintypes.LPARAM]
    user32.EnumWindows(enum_proc, 0)
    return found


def _window_title(hwnd: int) -> str:
    import ctypes

    user32 = _user32()
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _window_class(hwnd: int) -> str:
    import ctypes

    user32 = _user32()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _wait_for_new_window(before: set[int], label_hint: str = "") -> int:
    deadline = time.monotonic() + 8
    browser_classes = {"Chrome_WidgetWin_1", "MozillaWindowClass"}
    fallback = 0
    hint = label_hint.split("·", 1)[0].strip()
    while time.monotonic() < deadline:
        fresh = [hwnd for hwnd in _window_handles() - before]
        if hint:
            labeled = [hwnd for hwnd in fresh if hint in _window_title(hwnd)]
            if labeled:
                return labeled[0]
        titled = [hwnd for hwnd in fresh if "ComfyUI" in _window_title(hwnd)]
        if titled:
            return titled[0]
        if not fallback:
            browsers = [hwnd for hwnd in fresh if _window_class(hwnd) in browser_classes]
            if browsers:
                fallback = browsers[0]
        time.sleep(0.2)
    return fallback