# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Windows named-pipe server matching src/PROTOCOL.md."""

from __future__ import annotations

import ctypes
import json
import struct
import threading
import time
from ctypes import wintypes
from urllib.parse import urlencode

import requests

from core.comfy_client import ComfyError

from .jobs import JobStore
from . import status_messages

PIPE_NAME = r"\\.\pipe\genpulse-daemon"
PROTOCOL_VERSION = 2
SUPPORTED_PROTOCOL_VERSIONS = {1, 2}
MAX_MESSAGE = 1 << 20

PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_PIPE_CONNECTED = 535
ERROR_ALREADY_EXISTS = 183
# Held until this process exits. The plugin uses it to avoid starting a second daemon.
# Must match kDaemonMutexName in src/Constants.h.
DAEMON_MUTEX_NAME = "Local\\GenPulseDaemonAlive"

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.ConnectNamedPipe.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
kernel32.FlushFileBuffers.restype = wintypes.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.SetLastError.argtypes = [wintypes.DWORD]
kernel32.SetLastError.restype = None


def _read_exact(handle, n: int) -> bytes:
    buf = ctypes.create_string_buffer(n)
    got = 0
    while got < n:
        read = wintypes.DWORD(0)
        ok = kernel32.ReadFile(handle, ctypes.byref(buf, got), n - got, ctypes.byref(read), None)
        if not ok or read.value == 0:
            raise OSError("short read from plugin")
        got += read.value
    return buf.raw[:n]


def _write_exact(handle, data: bytes) -> None:
    buf = ctypes.create_string_buffer(data, len(data))
    sent = 0
    while sent < len(data):
        written = wintypes.DWORD(0)
        ok = kernel32.WriteFile(
            handle, ctypes.byref(buf, sent), len(data) - sent, ctypes.byref(written), None
        )
        if not ok or written.value == 0:
            raise OSError("short write to plugin")
        sent += written.value
    kernel32.FlushFileBuffers(handle)


def _read_message(handle) -> dict:
    header = _read_exact(handle, 4)
    (length,) = struct.unpack("<I", header)
    if length > MAX_MESSAGE:
        raise ValueError("plugin message too large")
    payload = _read_exact(handle, length).decode("utf-8")
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("plugin message must be a JSON object")
    return data


def _write_message(handle, obj: dict) -> None:
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_MESSAGE:
        payload = json.dumps(
            {"status": "error", "message": "reply too large"}, ensure_ascii=False
        ).encode("utf-8")
    _write_exact(handle, struct.pack("<I", len(payload)) + payload)


_SESSION_REFRESH_LOCK = threading.Lock()
_SESSION_REFRESH_AT = 0.0
_SESSION_REFRESH_TTL_S = 3.0
_SESSION_WARNINGS: dict[str, str] = {}


def _refresh_workflow_sessions_work(*, strict: bool = False) -> bool:
    from core.browser_window import reconcile_workflow_sessions, session_windows
    from core.comfy_client import ComfyClient, ComfyError
    from core.paths import comfy_url

    windows = session_windows()
    if not windows:
        return False
    client = ComfyClient(comfy_url(), timeout=0.75)
    registered: dict[str, set[str]] = {}
    for window_id in windows:
        query = urlencode({"window_id": window_id})
        try:
            data = client.get_json(f"/genpulse/sessions?{query}")
        except ComfyError:
            if strict:
                raise
            continue
        session_ids = data.get("session_ids") if isinstance(data, dict) else None
        if (
            isinstance(data, dict)
            and data.get("window_id") == window_id
            and isinstance(session_ids, list)
            and all(isinstance(sid, str) for sid in session_ids)
        ):
            registered[window_id] = set(session_ids)
            warnings = data.get("warnings")
            if isinstance(warnings, dict):
                _SESSION_WARNINGS.update({sid: text for sid, text in warnings.items()
                                          if isinstance(sid, str) and isinstance(text, str)})
        elif strict:
            raise ComfyError("ComfyUI returned an invalid workflow-session response")
    reconcile_workflow_sessions(registered)
    return True


def _refresh_workflow_sessions(*, force: bool = False, strict: bool = False) -> None:
    global _SESSION_REFRESH_AT
    now = time.monotonic()
    with _SESSION_REFRESH_LOCK:
        if not force and now - _SESSION_REFRESH_AT < _SESSION_REFRESH_TTL_S:
            return
        if _refresh_workflow_sessions_work(strict=strict):
            _SESSION_REFRESH_AT = now


def handle_request(store, request: dict) -> dict:
    version = int(request.get("v") or 0)
    if version not in SUPPORTED_PROTOCOL_VERSIONS:
        return {"status": "error", "message": f"unsupported protocol v={version}"}
    cmd = str(request.get("cmd") or "")
    if cmd in {"send", "open", "update", "restore"}:
        method = getattr(store, cmd)
        job = method(request)
        # Reply immediately; the run continues in a background thread.
        if job.status == "error":
            return {"status": "error", "message": job.message}
        return {"status": "queued", "message": job.message}
    if cmd == "input_cache":
        from core.input_cache import cached_inputs, input_identities

        hits = cached_inputs(request)
        missing = "".join(f"|{slot}|" for slot in input_identities(request) if slot not in hits)
        return {"status": "done", "missing_slots": missing}
    if cmd == "session_record":
        from core.session_records import read_record

        try:
            record = read_record(str(request.get("project_path") or ""), str(request.get("node_id") or ""))
            workflow = (record.get("recovery_workflow") or record.get("workflow")) if record else None
            if not workflow and record and isinstance(record.get("latest_run"), dict):
                workflow = record["latest_run"].get("workflow")
            return {"status": "done", "message": "available" if isinstance(workflow, dict) and workflow else "none"}
        except ComfyError as exc:
            return {"status": "done", "message": "unreadable", "warning": str(exc)}
    if cmd == "workflow_snapshot":
        from core.config import load_config
        from core.session_records import save_workflow_snapshot

        identity = store._claim_owner(request)
        try:
            save_workflow_snapshot(
                str(request.get("project_path") or ""), str(request.get("node_id") or ""),
                str(request.get("session_id") or ""), request.get("workflow"), load_config().session_keep,
            )
            return {"status": "done", "message": "Workflow edits saved"}
        finally:
            store._release_owner(identity)
    if cmd == "stop":
        try:
            message = store.stop()
        except Exception as exc:  # noqa: BLE001 — report it on the node
            return {"status": "error", "message": str(exc) or exc.__class__.__name__}
        reply = {"status": "done", "message": message}
        code = status_messages.status_code(message)
        if code:
            reply["message_code"] = code
        return reply
    if cmd == "warm":
        job = store.warm(request)
        if job.status == "error":
            return {"status": "error", "message": job.message}
        return {"status": "queued", "message": job.message}
    if cmd == "health":
        from core.paths import comfy_url

        try:
            response = requests.get(comfy_url().rstrip("/") + "/queue", timeout=0.8)
        except requests.Timeout as exc:
            return {"status": "error", "message": f"ComfyUI health check timed out: {exc}"}
        except requests.ConnectionError:
            return {"status": "done", "message": "unreachable"}
        except (requests.RequestException, ValueError, OSError) as exc:
            return {"status": "error", "message": f"ComfyUI health check failed: {exc}"}
        if response.status_code >= 500:
            return {"status": "error", "message": f"ComfyUI health check returned HTTP {response.status_code}"}
        return {"status": "done", "message": "reachable"}
    if cmd == "session":
        from core.browser_window import browser_is_open

        sid = str(request.get("session_id") or "").strip() or "default"
        try:
            refresh = bool(request.get("refresh"))
            _refresh_workflow_sessions(force=refresh, strict=refresh)
        except ComfyError as exc:
            return {"status": "error", "message": str(exc)}
        is_open = browser_is_open(sid)
        return {"status": "done", "message": "open" if is_open else "closed", "open": is_open,
                "warning": _SESSION_WARNINGS.get(sid, "")}
    if cmd == "status":
        key = str(request.get("key") or "")
        job = store.get(key)
        return {
            "status": job.status,
            "message": job.message,
            "message_code": getattr(job, "message_code", "") or "",
            "saved_dir": getattr(job, "saved_dir", "") or "",
            "plate_path": getattr(job, "plate_path", "") or "",
            "read_color_space": getattr(job, "read_color_space", "") or "",
        }
    if cmd == "close":
        if request.get("key"):
            job = store.close(request)
            return {"status": "error" if job.status == "error" else "queued", "message": job.message}
        session_id = str(request.get("session_id") or "").strip() or None
        closer = getattr(store, "close_comfy", None)
        try:
            _refresh_workflow_sessions(force=True)
            if closer is not None:
                message = closer(session_id)
            else:
                from core.comfy_launch import stop_comfy

                message = stop_comfy()
        except Exception as exc:  # noqa: BLE001 — report it on the node
            return {"status": "error", "message": str(exc) or exc.__class__.__name__}
        return {"status": "done", "message": message}
    if cmd == "save_result":
        saver = getattr(store, "save", None)
        if saver is None:
            return {"status": "error", "message": "save_result is not available"}
        job = saver(request)
        if job.status == "error":
            return {"status": "error", "message": job.message}
        return {"status": "queued", "message": job.message}
    if cmd == "record_run":
        previous = store.get(str(request.get("key") or ""))
        if previous.status in {"queued", "running", "done"}:
            return {"status": "queued", "message": previous.message}
        job = store.record_run(request)
        if job.status == "error":
            return {"status": "error", "message": job.message}
        return {"status": "queued", "message": job.message}
    return {"status": "error", "message": f"unknown cmd {cmd!r}"}


def claim_daemon_mutex() -> None:
    """Exit if another bridge-daemon is already running. The handle is kept on purpose."""
    kernel32.SetLastError(0)
    handle = kernel32.CreateMutexW(None, False, DAEMON_MUTEX_NAME)
    err = ctypes.get_last_error()
    if not handle:
        raise OSError(f"CreateMutexW failed ({err})")
    if err == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        print("bridge-daemon is already running", flush=True)
        raise SystemExit(0)


def _serve_client(store: JobStore, handle) -> None:
    """Read one request and write one reply. A client that leaves is not fatal."""
    try:
        connected = kernel32.ConnectNamedPipe(handle, None)
        if not connected and ctypes.get_last_error() != ERROR_PIPE_CONNECTED:
            print(f"ConnectNamedPipe failed ({ctypes.get_last_error()})", flush=True)
            return
        try:
            request = _read_message(handle)
            reply = handle_request(store, request)
        except Exception as exc:  # noqa: BLE001 — bad frame or handler bug
            reply = {"status": "error", "message": str(exc) or exc.__class__.__name__}
        try:
            _write_message(handle, reply)
        except OSError as exc:
            # The plugin timed out or closed its handle. Keep listening.
            print(f"bridge client disconnected before the reply: {exc}", flush=True)
    finally:
        kernel32.FlushFileBuffers(handle)
        kernel32.DisconnectNamedPipe(handle)
        kernel32.CloseHandle(handle)


def serve_forever(store: JobStore | None = None) -> None:
    claim_daemon_mutex()
    store = store or JobStore()
    print(f"GenPulse daemon listening on {PIPE_NAME}", flush=True)
    while True:
        handle = kernel32.CreateNamedPipeW(
            PIPE_NAME,
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES,
            65536,
            65536,
            1000,
            None,
        )
        if handle == INVALID_HANDLE_VALUE or not handle:
            err = ctypes.get_last_error()
            print(f"CreateNamedPipeW failed ({err})", flush=True)
            time.sleep(0.2)
            continue
        _serve_client(store, handle)
