# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""ComfyUI extension: show the host frame and hand the current workflow back."""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import struct
import threading
import time
import uuid

from aiohttp import web

try:
    from server import PromptServer
except ImportError:  # imported outside ComfyUI (packaging checks)
    PromptServer = None  # type: ignore

WEB_DIRECTORY = "./js"
NODE_CLASS_MAPPINGS: dict = {}
NODE_DISPLAY_NAME_MAPPINGS: dict = {}

DEFAULT_SESSION = "default"
_arms: dict[str, dict] = {}
_captures: dict[str, dict] = {}
_updates: dict[str, dict] = {}
_session_ready: dict[tuple[str, str], float] = {}
_session_errors: dict[tuple[str, str], str] = {}
_session_warnings: dict[tuple[str, str], str] = {}
_record_errors: dict[str, str] = {}
_snapshot_errors: dict[str, str] = {}
_close_errors: dict[str, str] = {}
_need_window: dict[tuple[str, str], bool] = {}
_registered: dict[str, dict[str, str]] = {}
_close_requests: dict[str, dict[str, object]] = {}

_PIPE = r"\\.\pipe\genpulse-daemon"
_COMFY_INSTANCE_ID = uuid.uuid4().hex


def _session_warning(sid: str) -> str:
    return "\n".join(message for message in (
        _record_errors.get(sid), _snapshot_errors.get(sid), _close_errors.get(sid)
    ) if message)


def _daemon_request_once(payload: dict) -> dict:
    if os.name != "nt":
        raise OSError("The GenPulse daemon pipe is only available on Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitNamedPipeW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong]
    kernel.WaitNamedPipeW.restype = ctypes.c_int
    if not kernel.WaitNamedPipeW(_PIPE, 5000):
        raise OSError(ctypes.get_last_error(), "GenPulse daemon pipe is unavailable")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    with open(_PIPE, "r+b", buffering=0) as pipe:
        message = struct.pack("<I", len(body)) + body
        while message:
            written = pipe.write(message)
            if not written:
                raise OSError("Could not write to the GenPulse daemon")
            message = message[written:]

        def read_exact(count):
            result = bytearray()
            while len(result) < count:
                chunk = pipe.read(count - len(result))
                if not chunk:
                    raise OSError("GenPulse daemon disconnected")
                result.extend(chunk)
            return bytes(result)

        size = struct.unpack("<I", read_exact(4))[0]
        if size > 1 << 20:
            raise OSError("GenPulse daemon reply is too large")
        response = json.loads(read_exact(size).decode("utf-8"))
    if not isinstance(response, dict):
        raise OSError("GenPulse daemon returned an invalid reply")
    return response


def _daemon_request(payload: dict) -> dict:
    deadline = time.monotonic() + 10
    while True:
        try:
            return _daemon_request_once(payload)
        except OSError as exc:
            code = getattr(exc, "winerror", None) or exc.errno
            if code not in (2, 109, 121, 231, 232, 233) or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def _watch_completed_run(sid: str, prompt_id: str, metadata: dict) -> None:
    try:
        deadline = time.monotonic() + 86400
        queue = PromptServer.instance.prompt_queue
        last_seen = time.monotonic()
        get_queue = getattr(queue, "get_current_queue_volatile", None) or queue.get_current_queue
        while time.monotonic() < deadline:
            history = queue.get_history(prompt_id=prompt_id)
            entry = history.get(prompt_id) if isinstance(history, dict) else None
            if isinstance(entry, dict):
                status = entry.get("status")
                if (not isinstance(status, dict) or status.get("completed") is not True
                        or status.get("status_str") not in (None, "success")):
                    return
                break
            running, pending = get_queue()
            if any(len(item) > 1 and item[1] == prompt_id for item in (*running, *pending)):
                last_seen = time.monotonic()
            elif time.monotonic() - last_seen > 30:
                return
            time.sleep(0.25)
        else:
            raise TimeoutError("ComfyUI did not publish the completed run")

        key = uuid.uuid4().hex
        payload = {
            "v": 2, "cmd": "record_run", "key": key, "session_id": sid,
            "result_id": prompt_id, "comfy_instance_id": _COMFY_INSTANCE_ID, **metadata,
        }
        response = _daemon_request(payload)
        if response.get("status") != "queued":
            raise OSError(str(response.get("message") or "Could not queue the session record"))
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            response = _daemon_request({"v": 2, "cmd": "status", "key": key})
            state = response.get("status")
            if state == "done":
                _record_errors.pop(sid, None)
                return
            if state in ("error", "unknown"):
                raise OSError(str(response.get("message") or "Could not record the completed run"))
            time.sleep(0.25)
        raise TimeoutError("The bridge did not finish recording the completed run")
    except Exception as exc:
        message = ("ComfyUI output was generated, but its recovery metadata could not be saved. "
                   "The previous saved workflow was kept. Save Result can still use the live ComfyUI run. "
                   + str(exc))
        _record_errors[sid] = message
        logging.exception(message)
        PromptServer.instance.send_sync(
            "genpulse.record_error",
            {"session_id": sid, "window_id": metadata.get("window_id", ""), "message": message},
        )


def _remember_queued_run(data: dict) -> dict:
    extra_data = data.get("extra_data")
    pnginfo = extra_data.get("extra_pnginfo") if isinstance(extra_data, dict) else None
    workflow = pnginfo.get("workflow") if isinstance(pnginfo, dict) else None
    extra = workflow.get("extra") if isinstance(workflow, dict) else None
    sid = str(extra.get("genpulse_session_id") or "") if isinstance(extra, dict) else ""
    arm = _arms.get(sid)
    if not isinstance(arm, dict) or not arm.get("project_path") or not arm.get("node_id"):
        return data
    prompt_id = str(data.get("prompt_id") or uuid.uuid4())
    data["prompt_id"] = prompt_id
    metadata = {name: arm.get(name) for name in ("project_path", "node_id", "output_spec", "window_id")}
    metadata["queued_at"] = time.time()
    threading.Thread(target=_watch_completed_run, args=(sid, prompt_id, metadata), daemon=True).start()
    return data


def _client_count() -> int:
    if PromptServer is None:
        return 0
    sockets = getattr(PromptServer.instance, "sockets", None)
    if isinstance(sockets, dict):
        return len(sockets)
    return 0


def _session_id(data: dict) -> str:
    sid = str(data.get("session_id") or "").strip()
    return sid or DEFAULT_SESSION


def _window_id(data: dict) -> str:
    return str(data.get("window_id") or "").strip()


def _sync_registered_sessions(
    window_id: str,
    session_ids: list[str],
    tracked_session_ids: list[str],
) -> None:
    active = {sid.strip() for sid in session_ids if sid.strip()}
    tracked = {sid.strip() for sid in tracked_session_ids if sid.strip()}
    for sid, registration in list(_registered.items()):
        if (
            registration.get("window_id") == window_id
            and sid in tracked
            and sid not in active
        ):
            _registered.pop(sid, None)
            _close_errors.pop(sid, None)
    for sid in active:
        registration = _registered.get(sid)
        if registration is None or registration.get("window_id") == window_id:
            _registered[sid] = {
                "window_id": window_id,
                "label": (registration or {}).get("label", ""),
            }


def _prune_close_requests() -> None:
    now = time.time()
    expired = [
        request_id
        for request_id, request in _close_requests.items()
        if now - float(request["created"]) > 15.0
    ]
    for request_id in expired:
        _close_requests.pop(request_id, None)


def _file_usable(item: dict) -> bool:
    slot = str(item.get("slot") or "").strip()
    if not slot:
        return False
    kind = str(item.get("kind") or "")
    if kind == "sequence" or slot == "__output__" or kind == "sequence_output":
        return bool(
            str(item.get("path") or "").strip()
            or str(item.get("pattern") or "").strip()
            or str(item.get("output_dir") or "").strip()
        )
    return bool(str(item.get("filename") or "").strip())


def _files_from(data: dict) -> list[dict] | None:
    files = data.get("files")
    if isinstance(files, list):
        cleaned = []
        for item in files:
            if isinstance(item, dict) and _file_usable(item):
                cleaned.append(dict(item))
        return cleaned
    filename = str(data.get("filename") or "")
    if filename:
        return [{"slot": "Image1", "kind": "image", "filename": filename}]
    return None


def _routes() -> None:
    if PromptServer is None:
        return
    routes = PromptServer.instance.routes

    @routes.post("/genpulse/register")
    async def register(request):
        data = await request.json()
        sid = _session_id(data)
        wid = _window_id(data)
        if not wid:
            return web.json_response({"ok": False, "message": "window_id is required"}, status=400)
        _registered[sid] = {
            "window_id": wid,
            "label": str(data.get("label") or ""),
        }
        return web.json_response({"ok": True, "session_id": sid, "window_id": wid})

    @routes.post("/genpulse/sync")
    async def sync(request):
        data = await request.json()
        wid = _window_id(data)
        session_ids = data.get("session_ids")
        tracked_session_ids = data.get("tracked_session_ids")
        if not wid or not isinstance(session_ids, list) or not all(
            isinstance(sid, str) for sid in session_ids
        ) or not isinstance(tracked_session_ids, list) or not all(
            isinstance(sid, str) for sid in tracked_session_ids
        ):
            return web.json_response(
                {
                    "ok": False,
                    "message": "window_id, session_ids, and tracked_session_ids are required",
                },
                status=400,
            )
        _sync_registered_sessions(wid, session_ids, tracked_session_ids)
        return web.json_response({"ok": True})

    @routes.get("/genpulse/session")
    async def session(request):
        sid = str(request.rel_url.query.get("session_id") or "").strip() or DEFAULT_SESSION
        wid = str(request.rel_url.query.get("window_id") or "").strip()
        registration = _registered.get(sid)
        registered_window_id = str((registration or {}).get("window_id") or "")
        is_open = bool(registration and (not wid or registered_window_id == wid))
        return web.json_response({
            "session_id": sid,
            "window_id": wid or registered_window_id,
            "open": is_open,
            "warning": _session_warning(sid),
            "close_error": _close_errors.get(sid, "") if (registration or _arms.get(sid) or {}).get("window_id") == wid else "",
        })

    @routes.get("/genpulse/sessions")
    async def sessions(request):
        wid = str(request.rel_url.query.get("window_id") or "").strip()
        session_ids = sorted(
            sid
            for sid, registration in _registered.items()
            if registration.get("window_id") == wid
        )
        warnings = {
            sid: _session_warning(sid) for sid, arm in _arms.items() if arm.get("window_id") == wid
        }
        return web.json_response({"window_id": wid, "session_ids": session_ids, "warnings": warnings})

    @routes.post("/genpulse/close-session")
    async def close_session(request):
        data = await request.json()
        sid = _session_id(data)
        wid = _window_id(data)
        if not wid:
            return web.json_response({"ok": False, "message": "window_id is required"}, status=400)
        owner = _arms.get(sid) or _registered.get(sid)
        if not owner or owner.get("window_id") != wid:
            return web.json_response({"ok": False, "message": "workflow window does not match"}, status=409)
        if "result" in data:
            if data["result"] == "error":
                _close_errors[sid] = str(data.get("message") or "Could not close this node's workflow")
            elif data["result"] == "closed":
                _close_errors.pop(sid, None)
            else:
                return web.json_response({"ok": False}, status=400)
            return web.json_response({"ok": True})
        _close_errors.pop(sid, None)
        if not _client_count():
            return web.json_response(
                {"ok": False, "message": "no ComfyUI client is available"},
                status=409,
            )
        PromptServer.instance.send_sync(
            "genpulse.close_session",
            {"window_id": wid, "session_id": sid},
        )
        return web.json_response({"ok": True})

    @routes.post("/genpulse/prepare-close")
    async def prepare_close(request):
        data = await request.json()
        wid = _window_id(data)
        request_id = str(data.get("request_id") or "").strip()
        if not wid or not request_id:
            return web.json_response(
                {"ok": False, "message": "window_id and request_id are required"},
                status=400,
            )
        _prune_close_requests()
        if not _client_count():
            return web.json_response(
                {"ok": False, "message": "no ComfyUI client is available"},
                status=409,
            )
        _close_requests[request_id] = {
            "window_id": wid,
            "ready": False,
            "created": time.time(),
        }
        PromptServer.instance.send_sync(
            "genpulse.prepare_close",
            {"window_id": wid, "request_id": request_id},
        )
        return web.json_response({"ok": True})

    @routes.post("/genpulse/close-ready")
    async def close_ready(request):
        data = await request.json()
        wid = _window_id(data)
        request_id = str(data.get("request_id") or "").strip()
        pending = _close_requests.get(request_id)
        if not pending or pending.get("window_id") != wid:
            return web.json_response({"ok": False}, status=404)
        pending["ready"] = True
        return web.json_response({"ok": True})

    @routes.get("/genpulse/close-ready")
    async def close_ready_get(request):
        _prune_close_requests()
        wid = str(request.rel_url.query.get("window_id") or "").strip()
        request_id = str(request.rel_url.query.get("request_id") or "").strip()
        pending = _close_requests.get(request_id)
        ready = bool(pending and pending.get("window_id") == wid and pending.get("ready"))
        if ready:
            _close_requests.pop(request_id, None)
        return web.json_response({"ready": ready})

    @routes.post("/genpulse/arm")
    async def arm(request):
        data = await request.json()
        files = _files_from(data)
        sid = _session_id(data)
        wid = _window_id(data)
        replace_workflow = bool(data.get("replace_workflow"))
        update_id = str(data.get("update_id") or "")
        if not wid:
            return web.json_response({"ok": False, "message": "window_id is required"}, status=400)
        if files is None:
            files = []
        if not files and not replace_workflow:
            return web.json_response({"ok": False, "message": "files are required"}, status=400)
        if update_id:
            if replace_workflow:
                return web.json_response({"ok": False, "message": "update id cannot replace workflow"}, status=400)
            now = time.time()
            for old_id, update in list(_updates.items()):
                if now - update["created"] > 120:
                    _updates.pop(old_id, None)
            if update_id in _updates:
                return web.json_response({"ok": False, "message": "duplicate update id"}, status=409)
            _updates[update_id] = {
                "status": "waiting", "session_id": sid, "window_id": wid, "created": now,
            }
        payload = {
            "files": files,
            "seq": time.time(),
            "replace_workflow": replace_workflow,
            "session_id": sid,
            "window_id": wid,
            "instance_label": str(data.get("instance_label") or ""),
            "io_pack": str(data.get("io_pack") or "aces"),
            "update_id": update_id,
            "project_path": str(data.get("project_path") or ""),
            "node_id": str(data.get("node_id") or ""),
            "output_spec": data.get("output_spec") if isinstance(data.get("output_spec"), dict) else {},
            "restore_workflow": data.get("restore_workflow") if isinstance(data.get("restore_workflow"), dict) else {},
            "recovery_warning": str(data.get("recovery_warning") or ""),
        }
        previous = _arms.get(sid)
        if update_id and previous:
            for name in ("project_path", "node_id", "output_spec"):
                if not payload[name]:
                    payload[name] = previous.get(name, payload[name])
        _arms[sid] = payload
        _session_ready.pop((sid, wid), None)
        _session_errors.pop((sid, wid), None)
        _session_warnings.pop((sid, wid), None)
        _need_window.pop((sid, wid), None)
        if _client_count():
            PromptServer.instance.send_sync("genpulse.arm", payload)
        return web.json_response(
            {"ok": True, "clients": _client_count(), "session_id": sid, "window_id": wid}
        )

    @routes.get("/genpulse/arm")
    async def arm_get(request):
        sid = str(request.rel_url.query.get("session_id") or "").strip() or DEFAULT_SESSION
        wid = str(request.rel_url.query.get("window_id") or "").strip()
        payload = _arms.get(sid) or {}
        return web.json_response(payload if payload.get("window_id") == wid else {})

    @routes.get("/genpulse/update/{update_id}")
    async def update_get(request):
        update = _updates.get(request.match_info["update_id"])
        sid = _session_id(request.rel_url.query)
        wid = _window_id(request.rel_url.query)
        if not update or update["session_id"] != sid or update["window_id"] != wid:
            return web.json_response({"status": "missing"}, status=404)
        return web.json_response(update)

    @routes.post("/genpulse/update/{update_id}")
    async def update_result(request):
        data = await request.json()
        update = _updates.get(request.match_info["update_id"])
        if not update or update["session_id"] != _session_id(data) or update["window_id"] != _window_id(data):
            return web.json_response({"ok": False, "message": "unknown update"}, status=404)
        if update["status"] != "waiting":
            return web.json_response({"ok": False, "message": "update already completed"}, status=409)
        status = str(data.get("status") or "")
        if status not in {"ok", "error"}:
            return web.json_response({"ok": False, "message": "invalid update status"}, status=400)
        update["status"] = status
        update["message"] = str(data.get("message") or "")
        return web.json_response({"ok": True})

    @routes.delete("/genpulse/update/{update_id}")
    async def update_delete(request):
        update_id = request.match_info["update_id"]
        update = _updates.get(update_id)
        sid = _session_id(request.rel_url.query)
        wid = _window_id(request.rel_url.query)
        if not update or update["session_id"] != sid or update["window_id"] != wid:
            return web.json_response({"ok": False, "message": "unknown update"}, status=404)
        _updates.pop(update_id)
        return web.json_response({"ok": True})

    @routes.post("/genpulse/ready")
    async def ready(request):
        data = await request.json()
        sid = _session_id(data)
        wid = _window_id(data)
        if not wid:
            return web.json_response({"ok": False, "message": "window_id is required"}, status=400)
        key = (sid, wid)
        _session_ready[key] = time.time()
        _session_errors[key] = str(data.get("error") or "")
        _session_warnings[key] = str(data.get("warning") or "")
        _need_window[key] = bool(data.get("need_window"))
        return web.json_response({"ok": True, "session_id": sid, "window_id": wid})

    @routes.get("/genpulse/ready")
    async def ready_get(request):
        sid = str(request.rel_url.query.get("session_id") or "").strip() or DEFAULT_SESSION
        wid = str(request.rel_url.query.get("window_id") or "").strip()
        key = (sid, wid)
        stamp = _session_ready.get(key)
        ok = bool(stamp and time.time() - stamp < 120.0)
        return web.json_response({
            "ready": ok and not _need_window.get(key) and not _session_errors.get(key),
            "need_window": bool(_need_window.get(key)),
            "error": _session_errors.get(key, "") if ok else "",
            "warning": _session_warnings.get(key, "") if ok else "",
            "session_id": sid,
            "window_id": wid,
        })

    @routes.post("/genpulse/snapshot")
    async def snapshot(request):
        data = await request.json()
        sid, wid = _session_id(data), _window_id(data)
        arm = _arms.get(sid)
        if not arm or arm.get("window_id") != wid or not arm.get("project_path") or not arm.get("node_id"):
            return web.json_response({"message": "No saved project/node owns this workflow"}, status=409)
        payload = {
            "v": 2, "cmd": "workflow_snapshot", "session_id": sid,
            "project_path": arm["project_path"], "node_id": arm["node_id"],
            "workflow": data.get("workflow"),
        }
        error = data.get("error")
        if isinstance(error, str) and error:
            _snapshot_errors[sid] = error
            logging.warning("GenPulse workflow warning for %s: %s", sid, error)
            return web.json_response({"ok": True})
        try:
            response = await asyncio.to_thread(_daemon_request, payload)
            if response.get("status") != "done":
                raise OSError(str(response.get("message") or "Workflow snapshot was not saved"))
        except (OSError, ValueError) as exc:
            message = "Could not save workflow edits; the previous saved workflow was kept. " + str(exc)
            _snapshot_errors[sid] = message
            logging.exception(message)
            return web.json_response({"message": message}, status=503)
        _snapshot_errors.pop(sid, None)
        return web.json_response({"ok": True})

    @routes.post("/genpulse/capture")
    async def capture(request):
        data = await request.json()
        request_id = str(data.get("id") or "")
        files = _files_from(data)
        sid = _session_id(data)
        wid = _window_id(data)
        if not request_id or files is None or not wid:
            return web.json_response(
                {"ok": False, "message": "id, files, and window_id are required"}, status=400
            )
        if _client_count() == 0:
            return web.json_response({"ok": False, "message": "no ComfyUI client"}, status=409)
        _captures[request_id] = {"status": "waiting", "window_id": wid}
        PromptServer.instance.send_sync(
            "genpulse.capture",
            {
                "id": request_id,
                "files": files,
                "session_id": sid,
                "window_id": wid,
                "instance_label": str(data.get("instance_label") or ""),
                "io_pack": str(data.get("io_pack") or "aces"),
            },
        )
        return web.json_response({"ok": True})

    @routes.post("/genpulse/capture-result")
    async def capture_result(request):
        data = await request.json()
        request_id = str(data.get("id") or "")
        if not request_id:
            return web.json_response({"ok": False}, status=400)
        expected = _captures.get(request_id)
        if expected is None:
            return web.json_response({"ok": False, "message": "unknown capture id"}, status=404)
        if _window_id(data) != expected.get("window_id"):
            return web.json_response({"ok": False, "message": "capture window mismatch"}, status=409)
        _captures[request_id] = {
            "status": str(data.get("status") or "error"),
            "message": str(data.get("message") or ""),
            "window_id": expected["window_id"],
            "prompt": data.get("prompt") or {},
            "workflow_json": data.get("workflow_json") if isinstance(data.get("workflow_json"), dict) else {},
            "input_node_id": str(data.get("input_node_id") or ""),
            "input_nodes": data.get("input_nodes") if isinstance(data.get("input_nodes"), dict) else {},
            "output_node": str(data.get("output_node") or ""),
        }
        return web.json_response({"ok": True})

    @routes.get("/genpulse/capture/{request_id}")
    async def capture_get(request):
        request_id = request.match_info["request_id"]
        found = _captures.get(request_id)
        if found is None:
            return web.json_response({"status": "missing"})
        return web.json_response(found)


_routes()
if PromptServer is not None:
    PromptServer.instance.add_on_prompt_handler(_remember_queued_run)