# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""DaVinci Resolve/Fusion support for GenPulse."""

import errno
import json
import os
import re
import tempfile
import time
import traceback
from contextlib import contextmanager
from pathlib import Path


_REQUEST_INPUT = "genPulseFusionReadRequest"
_ACK_INPUT = "genPulseFusionReadAck"
_CHECK_INPUT = "genPulseFusionHookCheck"
_CAPTURE_REQUEST = "genPulseFusionCaptureRequest"
_CAPTURE_ACK = "genPulseFusionCaptureAck"
_NODE_NAME_INPUT = "nodeScriptName"
_POLL_SECONDS = 0.25
_CAPTURE_RETRY_SECONDS = 2.0
_active_capture = None


def _capture_request(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if data.get("active") != 1:
        raise ValueError("Fusion sequence request is not active")
    first = int(round(float(data["first"])))
    last = int(round(float(data["last"])))
    cursor = int(round(float(data["cursor"])))
    if last < first:
        raise ValueError("Fusion sequence range is invalid")
    return first, last, cursor


def _capture_range(first, last, cursor, initial):
    def span(start, end):
        return str(start) if start == end else f"{start}..{end}"

    if cursor < first or cursor > last:
        return span(cursor, cursor) + "," + span(first, last)
    result = span(cursor, last)
    if initial and cursor > first:
        result += "," + span(first, cursor - 1)
    return result


def _process_capture(tool, comp):
    global _active_capture
    payload = tool.GetInput(_CAPTURE_REQUEST)
    if not payload:
        return
    request = json.loads(payload)
    request_id = request["id"]
    path_text = request["path"]
    if not isinstance(request_id, str) or not request_id or not isinstance(path_text, str):
        raise ValueError("Invalid Fusion viewer request")
    previous_ack = tool.GetInput(_CAPTURE_ACK)
    previous = json.loads(previous_ack) if previous_ack else {}
    if previous.get("id") == request_id and previous.get("status") == "error":
        return
    if _active_capture and _active_capture["id"] != request_id:
        return
    if not path_text and previous.get("id") == request_id:
        return
    try:
        if path_text:
            path = Path(path_text)
            capture = _capture_request(path)
            if capture is None:
                _active_capture = None
                return
            first, last, cursor = capture
        else:
            path = None
            cursor = None
        if _active_capture is None:
            if path is None:
                comp.CurrentFrame.ViewOn(tool, 1)
                tool.SetInput(_CAPTURE_ACK, json.dumps({"id": request_id, "status": "ok"}))
                return
            _active_capture = {
                "id": request_id, "path": path, "cursor": None, "retry": 0.0,
                "viewer": False,
            }
        if not _active_capture["viewer"] and _active_capture["cursor"] != cursor:
            reason = ""
            try:
                rendered = comp.Render({
                    "Tool": tool,
                    "FrameRange": _capture_range(first, last, cursor, _active_capture["cursor"] is None),
                    "RenderAll": True, "SizeType": 1, "Wait": True,
                })
                if not rendered:
                    reason = "Fusion could not render the requested frame"
            except Exception as exc:
                traceback.print_exc()
                reason = str(exc) or exc.__class__.__name__
            next_capture = _capture_request(path)
            if next_capture is None:
                _active_capture = None
                tool.SetInput(_CAPTURE_ACK, json.dumps({"id": request_id, "status": "ok"}))
                return
            next_cursor = next_capture[2]
            if not reason and next_cursor == cursor:
                reason = "the targeted render did not capture the requested frame"
            if reason:
                print("GenPulse targeted render failed; using viewer: " + reason)
                comp.CurrentFrame.ViewOn(tool, 1)
                _active_capture["viewer"] = True
                tool.SetInput(_CAPTURE_ACK, json.dumps({
                    "id": request_id, "status": "fallback", "message": reason,
                }))
            else:
                _active_capture["cursor"] = cursor
                tool.SetInput(_CAPTURE_ACK, json.dumps({"id": request_id, "status": "ok"}))
                return
        if _active_capture["viewer"]:
            now = time.monotonic()
            if _active_capture["cursor"] != cursor or now >= _active_capture["retry"]:
                if int(comp.CurrentTime) != cursor:
                    comp.CurrentTime = cursor
                elif _active_capture["cursor"] is not None:
                    comp.CurrentFrame.ViewOn(tool, 1)
                _active_capture["cursor"] = cursor
                _active_capture["retry"] = now + _CAPTURE_RETRY_SECONDS
    except Exception as exc:
        traceback.print_exc()
        if _active_capture and _active_capture["id"] == request_id:
            _active_capture = None
        tool.SetInput(_CAPTURE_ACK, json.dumps({
            "id": request_id, "status": "error",
            "message": str(exc) or exc.__class__.__name__,
        }))


def _media_import_spec(path_text):
    path = Path(path_text)
    match = re.search(r"%0([1-9]\d*)d", path.name)
    if match is None:
        if not path.is_file():
            raise FileNotFoundError("Saved result not found: " + str(path))
        return str(path)

    pattern = re.compile(
        re.escape(path.name[:match.start()]) +
        r"(\d{" + match.group(1) + r",})" +
        re.escape(path.name[match.end():]) + r"\Z"
    )
    frames = []
    for candidate in path.parent.iterdir():
        found = pattern.fullmatch(candidate.name)
        if found and candidate.is_file():
            frames.append(int(found.group(1)))
    if not frames:
        raise FileNotFoundError("No saved sequence frames found for " + str(path))
    frames.sort()
    if any(right != left + 1 for left, right in zip(frames, frames[1:])):
        raise ValueError("Saved sequence has missing or duplicate frame numbers: " + str(path))
    return {"FilePath": str(path), "StartIndex": frames[0], "EndIndex": frames[-1]}


def _insert_media_in(resolve, fusion, path_text):
    comp = fusion.GetCurrentComp()
    if comp is None:
        raise RuntimeError("No active Fusion composition")

    project_manager = resolve.GetProjectManager()
    project = project_manager.GetCurrentProject() if project_manager else None
    if project is None:
        raise RuntimeError("No active DaVinci Resolve project")
    media_pool = project.GetMediaPool()
    if media_pool is None:
        raise RuntimeError("DaVinci Resolve media pool is unavailable")

    import_spec = _media_import_spec(path_text)
    imported = media_pool.ImportMedia([import_spec])
    if not imported:
        raise RuntimeError("DaVinci Resolve could not import the saved result")
    if isinstance(import_spec, dict):
        expected_frames = import_spec["EndIndex"] - import_spec["StartIndex"] + 1
        if len(imported) != 1 or str(imported[0].GetClipProperty("Frames")) != str(expected_frames):
            raise RuntimeError(
                "DaVinci Resolve did not import the complete sequence as one clip. "
                "Disable Show Individual Frames in the Media Pool."
            )
    media_id = imported[0].GetMediaId()
    if not media_id:
        raise RuntimeError("Imported result has no MediaPool ID")

    media_in = comp.MediaIn()
    if media_in is None:
        raise RuntimeError("Fusion did not create a MediaIn node")
    media_in.SetInput("MediaSource", "MediaPool")
    media_in.SetInput("MediaID", media_id)
    assigned_id = media_in.GetInput("MediaID")
    if assigned_id != media_id:
        raise RuntimeError("Fusion MediaIn did not accept the imported media")
    media_in.SetInput("Layer", "")
    if media_in.GetInput("Layer") != "":
        raise RuntimeError("Fusion MediaIn could not select the default layer")
    return "DaVinci Resolve Fusion MediaIn inserted."


def _process_tool(tool, resolve, fusion):
    check = tool.GetInput(_CHECK_INPUT)
    if isinstance(check, str) and check.startswith("ping:") and len(check) > 5:
        tool.SetInput(_CHECK_INPUT, "pong:" + check[5:])

    payload = tool.GetInput(_REQUEST_INPUT)
    previous_ack = tool.GetInput(_ACK_INPUT)
    if payload is None or previous_ack is None:
        return

    if not payload:
        return
    request = json.loads(payload)
    if not isinstance(request, dict):
        raise ValueError("Fusion MediaIn request must be an object")
    request_id = request.get("id")
    path_text = request.get("path")
    if not isinstance(request_id, str) or not request_id:
        raise ValueError("Fusion MediaIn request has no id")
    if not isinstance(path_text, str) or not path_text:
        raise ValueError("Fusion MediaIn request has no path")

    if previous_ack:
        try:
            if json.loads(previous_ack).get("id") == request_id:
                return
        except (json.JSONDecodeError, AttributeError):
            pass

    try:
        message = _insert_media_in(resolve, fusion, path_text)
        status = "ok"
    except Exception as exc:
        traceback.print_exc()
        message = str(exc) or exc.__class__.__name__
        status = "error"
    tool.SetInput(_ACK_INPUT, json.dumps({
        "id": request_id,
        "status": status,
        "message": message,
    }))


def _poll(resolve, fusion):
    global _active_capture
    if _active_capture and not _active_capture["path"].is_file():
        _active_capture = None
    comp = fusion.GetCurrentComp()
    if comp is None:
        return
    tools = comp.GetToolList(False) or {}
    values = tools.values() if isinstance(tools, dict) else tools
    for tool in values:
        try:
            if tool.GetInput(_CHECK_INPUT) is not None:
                current_name = tool.GetInput(_NODE_NAME_INPUT)
                name = tool.GetAttrs().get("TOOLS_Name")
                if not isinstance(name, str) or not name:
                    raise ValueError("Fusion did not provide the GenPulse node name")
                if current_name is None:
                    raise ValueError("GenPulse node name input is unavailable")
                if name != current_name:
                    tool.SetInput(_NODE_NAME_INPUT, name)
        except Exception:
            traceback.print_exc()
        try:
            _process_capture(tool, comp)
            _process_tool(tool, resolve, fusion)
        except Exception:
            traceback.print_exc()


@contextmanager
def _single_instance():
    lock_path = Path(tempfile.gettempdir()) / "genpulse_fusion_hook.lock"
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EDEADLK):
                    raise
                yield False
                return
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
        yield True


def start():
    resolve = globals().get("resolve")
    if resolve is None:
        raise RuntimeError("Run this hook from DaVinci Resolve's Scripts menu")
    fusion = globals().get("fusion")
    if fusion is None:
        fusion = resolve.Fusion()
    if fusion is None:
        raise RuntimeError("DaVinci Resolve Fusion scripting is unavailable")

    with _single_instance() as acquired:
        if not acquired:
            print("GenPulse Fusion hook is already running.")
            return
        print("GenPulse Fusion hook is running.")
        while resolve.GetVersionString():
            _poll(resolve, fusion)
            time.sleep(_POLL_SECONDS)
        print("GenPulse Fusion hook stopped: DaVinci Resolve disconnected.")


if __name__ == "__main__":
    start()
