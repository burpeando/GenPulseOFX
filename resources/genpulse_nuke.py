# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Nuke main-thread support for GenPulse."""

import html
import json
import os
import re
import time
import traceback
from pathlib import Path

import nuke

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:
    from PySide2 import QtCore, QtWidgets


_TIMER_ATTRIBUTE = "_genpulse_ecg_timer"
_SLICE_TIMER_ATTRIBUTE = "_genpulse_slice_timer"
_CALLBACK_ATTRIBUTE = "_genpulse_path_callback"
_DESTROY_CALLBACK_ATTRIBUTE = "_genpulse_ecg_destroy_callback"
_CREATE_CALLBACK_ATTRIBUTE = "_genpulse_create_callback"
_NODE_CLASS = "OFXstudio.burp.genpulse.GenPulseNode_v"
_TICK_RUNNING = False
_ANIMATIONS = {}
_BUSY_NODES = set()
_SLICES = {}
_FAILED_SLICES = {}
_SLICE_RUNNING = False
_INITIALIZING = set()
_WATCHED_NODES = set()


def _read_sequence_range(path):
    match = re.search(r"%0([1-9]\d*)d", path.name)
    if match is None:
        return None
    pattern = re.compile(
        re.escape(path.name[:match.start()]) + r"(\d{" + match.group(1) + r",})" +
        re.escape(path.name[match.end():]) + r"\Z"
    )
    frames = []
    for item in path.parent.iterdir():
        found = pattern.fullmatch(item.name)
        if found and item.is_file():
            frames.append(int(found.group(1)))
    if not frames:
        raise ValueError("No saved sequence frames found for " + str(path))
    return min(frames), max(frames)


def _set_read_colorspace(reader, color_space):
    if not color_space:
        return "GenPulse output color space could not be identified; keeping Nuke's default"

    def normalize(value):
        return "".join(char.lower() for char in str(value) if char.isalnum())

    aliases = {
        "linear": ["linear rec709", "linear rec709 srgb", "linear srgb"],
        "linearrec2020": ["linear rec2020 bt2020", "linear rec2020 bt2100", "linear rec2020 rec2100"],
        "acescg": ["aces acescg"],
        "aces20651": ["aces aces20651"],
    }
    requested = normalize(color_space)
    candidates = [requested]
    override = os.environ.get("GENPULSE_CONFIG", "").strip()
    config = (Path(override) if override else
              Path(os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP", ".")) / "GenPulse" / "config.json")
    config_error = ""
    try:
        if config.is_file():
            with config.open(encoding="utf-8-sig") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("config must be an object")
            configured = data.get("color_space_aliases", {})
            if not isinstance(configured, dict):
                raise ValueError("color_space_aliases must be an object")
            for canonical, names in configured.items():
                if not isinstance(canonical, str) or not canonical.strip() or not isinstance(names, list) or not all(
                    isinstance(name, str) and name.strip() for name in names
                ):
                    raise ValueError("invalid color_space_aliases entry")
                if normalize(canonical) == requested:
                    candidates.extend(normalize(name) for name in names)
    except (OSError, ValueError) as exc:
        config_error = "Could not read color space aliases: " + str(exc)
    candidates.extend(normalize(name) for name in aliases.get(requested, []))
    knob = reader["colorspace"]
    options = list(knob.values())
    for candidate in candidates:
        matches = [option for option in options if normalize(option) == candidate]
        if len(matches) > 1:
            break
        if len(matches) == 1:
            knob.setValue(matches[0])
            return config_error
    warning = "Could not match GenPulse output color space " + color_space + "; keeping Nuke's default"
    return warning + (". " + config_error if config_error else "")


def _insert_read(node, node_name, payload):
    request_id = ""
    try:
        if nuke.toNode(node_name) is not node:
            return
        if (_BUSY_NODES or _SLICE_RUNNING or nuke.executing() or
                (nuke.GUI and QtWidgets.QApplication.activeModalWidget() is not None)):
            QtCore.QTimer.singleShot(50, lambda: _insert_read(node, node_name, payload))
            return
        data = json.loads(payload)
        request_id = str(data.get("id") or "")
        path = Path(data["path"])
        frame_range = _read_sequence_range(path)
        if frame_range is None and not path.is_file():
            raise ValueError("Saved image not found: " + str(path))
        reader = nuke.nodes.Read()
        file_text = str(path).replace("\\", "/")
        if frame_range is not None:
            first, last = frame_range
            file_text += " {}-{}".format(first, last)
        reader["file"].fromUserText(file_text)
        if frame_range is not None:
            for name in ("first", "origfirst"):
                reader[name].setValue(first)
            for name in ("last", "origlast"):
                reader[name].setValue(last)
        warning = _set_read_colorspace(reader, str(data.get("read_color_space") or ""))
        message = warning or "Nuke Read inserted"
        node["status"].setValue(message)
        ack = node.knobs().get("genPulseNukeReadAck")
        if request_id and ack is not None:
            ack.setValue(json.dumps({"id": request_id, "status": "ok", "message": message}))
    except Exception as exc:
        traceback.print_exc()
        if nuke.toNode(node_name) is node:
            message = "Error inserting or configuring Nuke Read: " + str(exc)
            node["status"].setValue(message)
            ack = node.knobs().get("genPulseNukeReadAck")
            if request_id and ack is not None:
                ack.setValue(json.dumps({"id": request_id, "status": "error", "message": message}))


def _pulse_label(frame):
    rows = " " * 32 + "\n" + frame
    return ('<span style="font-family:Consolas;font-size:6px">' +
            html.escape(rows, quote=False).replace(" ", "&nbsp;").replace("\n", "<br>") +
            "</span>")


def _normalize_save_path(node):
    if os.name != "nt" or not node.Class().startswith(_NODE_CLASS):
        return
    knob = node.knobs().get("savedTo")
    if knob is None:
        return
    path = knob.value()
    if "\\" in path:
        knob.setValue(path.replace("\\", "/"))


def _apply_project_range(node, node_name):
    try:
        if nuke.toNode(node_name) is not node:
            return
        root = nuke.root()
        node["sequenceFirst"].setValue(int(root["first_frame"].value()))
        node["sequenceLast"].setValue(int(root["last_frame"].value()))
        node["status"].setValue("Project range applied.")
    except Exception as exc:
        traceback.print_exc()
        if nuke.toNode(node_name) is node:
            node["status"].setValue("Could not apply project range: " + str(exc))


def _timer():
    return getattr(QtCore.QCoreApplication.instance(), _TIMER_ATTRIBUTE)


def _stop_if_idle():
    if not _ANIMATIONS:
        _timer().stop()


def _queue_animation(node):
    knobs = node.knobs()
    if not {"genPulseEcgFrame", "genPulseEcgBusy", "pulse"}.issubset(knobs):
        return
    payload = knobs["genPulseEcgFrame"].value()
    cached = _ANIMATIONS.get(node)
    if cached is not None and cached[0] == payload:
        return
    frames = json.loads(payload)["frames"]
    if (not isinstance(frames, list) or not frames or
            not all(isinstance(frame, str) for frame in frames)):
        raise ValueError("GenPulse ECG requires a nonempty list of text frames")
    frames = [_pulse_label(frame) for frame in frames]
    if len(frames) == 1 and frames[0] == knobs["pulse"].value():
        _ANIMATIONS.pop(node, None)
        _stop_if_idle()
        return
    _ANIMATIONS[node] = (payload, time.monotonic(), frames)
    timer = _timer()
    if not timer.isActive():
        timer.start()


def _playback_error():
    _ANIMATIONS.clear()
    _timer().stop()
    traceback.print_exc()


def _slice_error(node, request, exc):
    traceback.print_exc()
    if _SLICES.get(node) != request:
        return
    _SLICES.pop(node, None)
    _FAILED_SLICES[node] = request
    if nuke.toNode(node.fullName()) is node:
        node["genPulseNukeSliceAck"].setValue(json.dumps({
            "id": request, "status": "error", "message": str(exc),
        }))


def _schedule_slice(node, request):
    try:
        QtCore.QTimer.singleShot(25, lambda: _run_slice(node, request))
    except Exception as exc:
        _slice_error(node, request, exc)


def _slice_state(node, request, state):
    knob = node["genPulseNukeSliceAck"]
    value = json.dumps({"id": request, "status": state})
    if knob.value() != value:
        knob.setValue(value)


def _announce_slice_support(node):
    ready = node.knobs().get("genPulseNukeSliceReady")
    if ready is not None:
        _WATCHED_NODES.add(node)
        timer = getattr(QtCore.QCoreApplication.instance(), _SLICE_TIMER_ATTRIBUTE)
        if not timer.isActive():
            timer.start()
        if not ready.value():
            ready.setValue(True)


def _initialize_created_node(node):
    if node not in _INITIALIZING:
        return
    _INITIALIZING.discard(node)
    try:
        if nuke.toNode(node.fullName()) is node:
            _announce_slice_support(node)
    except Exception:
        traceback.print_exc()


def _node_created():
    node = nuke.thisNode()
    if not node.Class().startswith(_NODE_CLASS):
        return
    _INITIALIZING.add(node)
    try:
        QtCore.QTimer.singleShot(0, lambda: _initialize_created_node(node))
    except Exception:
        _INITIALIZING.discard(node)
        traceback.print_exc()


def _run_slice(node, request):
    global _SLICE_RUNNING
    if _SLICES.get(node) != request:
        return
    try:
        if nuke.toNode(node.fullName()) is not node:
            _SLICES.pop(node, None)
            return
        if node["genPulseNukeSliceRequest"].value() != request:
            _SLICES.pop(node, None)
            return
        if (_SLICE_RUNNING or _BUSY_NODES or nuke.executing() or
                (nuke.GUI and QtWidgets.QApplication.activeModalWidget() is not None) or
                any(item["genPulseEcgBusy"].value() for item in _WATCHED_NODES)):
            _slice_state(node, request, "paused")
            _schedule_slice(node, request)
            return
        _SLICE_RUNNING = True
        try:
            node["captureSlice"].execute()
        finally:
            _SLICE_RUNNING = False
        if _SLICES.get(node) == request:
            _slice_state(node, request, "running")
            _schedule_slice(node, request)
    except Exception as exc:
        _slice_error(node, request, exc)


def _watch_slices():
    if _SLICE_RUNNING or nuke.executing():
        return
    for node in tuple(_WATCHED_NODES):
        try:
            if node["genPulseEcgBusy"].value():
                _BUSY_NODES.add(node)
            else:
                _BUSY_NODES.discard(node)
            request = node["genPulseNukeSliceRequest"].value()
            if _FAILED_SLICES.get(node) == request:
                continue
            _FAILED_SLICES.pop(node, None)
            previous = _SLICES.get(node)
            if request == previous:
                continue
            if request:
                _SLICES[node] = request
                _schedule_slice(node, request)
            else:
                _SLICES.pop(node, None)
        except Exception:
            traceback.print_exc()
            _WATCHED_NODES.discard(node)
    if not _WATCHED_NODES:
        getattr(QtCore.QCoreApplication.instance(), _SLICE_TIMER_ATTRIBUTE).stop()


def _knob_changed():
    knob = nuke.thisKnob()
    name = knob.name()
    if name not in ("savedTo", "useProjectSequenceRange", "genPulseEcgFrame", "genPulseEcgBusy",
                    "genPulseNukeReadRequest", "genPulseNukeReadAck",
                    "genPulseNukeSliceRequest"):
        return
    node = nuke.thisNode()
    if not node.Class().startswith(_NODE_CLASS):
        return
    if name == "genPulseNukeReadAck":
        return
    if name == "useProjectSequenceRange":
        node_name = node.fullName()
        QtCore.QTimer.singleShot(0, lambda: _apply_project_range(node, node_name))
    elif name == "genPulseNukeReadRequest":
        payload = knob.value()
        node_name = node.fullName()
        QtCore.QTimer.singleShot(0, lambda: _insert_read(node, node_name, payload))
    elif name == "savedTo":
        _normalize_save_path(node)
    elif name == "genPulseEcgBusy":
        if knob.value():
            _BUSY_NODES.add(node)
            _announce_slice_support(node)
        else:
            _BUSY_NODES.discard(node)
    elif name == "genPulseNukeSliceRequest":
        request = knob.value()
        if request and _FAILED_SLICES.get(node) != request and _SLICES.get(node) != request:
            _FAILED_SLICES.pop(node, None)
            _SLICES[node] = request
            _schedule_slice(node, request)
        elif not request:
            _SLICES.pop(node, None)
            _FAILED_SLICES.pop(node, None)
    else:
        try:
            _queue_animation(node)
        except Exception:
            _playback_error()


def _node_destroyed():
    node = nuke.thisNode()
    _ANIMATIONS.pop(node, None)
    _BUSY_NODES.discard(node)
    _SLICES.pop(node, None)
    _FAILED_SLICES.pop(node, None)
    _INITIALIZING.discard(node)
    _WATCHED_NODES.discard(node)
    if not _WATCHED_NODES:
        getattr(QtCore.QCoreApplication.instance(), _SLICE_TIMER_ATTRIBUTE).stop()
    _stop_if_idle()


def _tick():
    global _TICK_RUNNING
    if not _ANIMATIONS:
        _stop_if_idle()
        return
    # Native tools may run nested event loops. Animation must never execute a
    # Nuke command, and display updates can wait while the host is busy.
    if (_TICK_RUNNING or _SLICE_RUNNING or _BUSY_NODES or nuke.executing() or
            (nuke.GUI and QtWidgets.QApplication.activeModalWidget() is not None)):
        return
    _TICK_RUNNING = True
    try:
        now = time.monotonic()
        for node, cached in tuple(_ANIMATIONS.items()):
            if _ANIMATIONS.get(node) is not cached:
                continue
            knobs = node.knobs()
            _, started, frames = cached
            index = min(int((now - started) / 0.05), len(frames) - 1)
            frame = frames[index]
            if frame != knobs["pulse"].value():
                knobs["pulse"].setValue(frame)
            if index == len(frames) - 1 and _ANIMATIONS.get(node) is cached:
                del _ANIMATIONS[node]
        _stop_if_idle()
    finally:
        _TICK_RUNNING = False


def _on_timeout():
    try:
        _tick()
    except Exception:
        _playback_error()


def start():
    app = QtCore.QCoreApplication.instance()
    if app is None:
        raise RuntimeError("GenPulse ECG requires Nuke's Qt application")
    previous = getattr(app, _TIMER_ATTRIBUTE, None)
    if previous is not None:
        previous.stop()
        previous.deleteLater()
    previous_slice_timer = getattr(app, _SLICE_TIMER_ATTRIBUTE, None)
    if previous_slice_timer is not None:
        previous_slice_timer.stop()
        previous_slice_timer.deleteLater()
    previous_callback = getattr(app, _CALLBACK_ATTRIBUTE, None)
    if previous_callback is not None:
        nuke.removeKnobChanged(previous_callback)
    previous_destroy_callback = getattr(app, _DESTROY_CALLBACK_ATTRIBUTE, None)
    if previous_destroy_callback is not None:
        nuke.removeOnDestroy(previous_destroy_callback)
    previous_create_callback = getattr(app, _CREATE_CALLBACK_ATTRIBUTE, None)
    if previous_create_callback is not None:
        nuke.removeOnCreate(previous_create_callback)
    _ANIMATIONS.clear()
    _BUSY_NODES.clear()
    _SLICES.clear()
    _FAILED_SLICES.clear()
    _INITIALIZING.clear()
    _WATCHED_NODES.clear()
    timer = QtCore.QTimer(app)
    timer.setInterval(50)
    timer.timeout.connect(_on_timeout)
    setattr(app, _TIMER_ATTRIBUTE, timer)
    slice_timer = QtCore.QTimer(app)
    slice_timer.setInterval(50)
    slice_timer.timeout.connect(_watch_slices)
    setattr(app, _SLICE_TIMER_ATTRIBUTE, slice_timer)
    nuke.addKnobChanged(_knob_changed)
    setattr(app, _CALLBACK_ATTRIBUTE, _knob_changed)
    nuke.addOnDestroy(_node_destroyed)
    setattr(app, _DESTROY_CALLBACK_ATTRIBUTE, _node_destroyed)
    nuke.addOnCreate(_node_created)
    setattr(app, _CREATE_CALLBACK_ATTRIBUTE, _node_created)
    for node in nuke.allNodes(recurseGroups=True):
        if not node.Class().startswith(_NODE_CLASS):
            continue
        _announce_slice_support(node)
        _normalize_save_path(node)
        busy = node.knobs().get("genPulseEcgBusy")
        if busy is not None and busy.value():
            _BUSY_NODES.add(node)
        request = node.knobs().get("genPulseNukeSliceRequest")
        if request is not None and request.value():
            node["genPulseNukeSliceAck"].setValue(json.dumps({
                "id": request.value(), "status": "error",
                "message": "Nuke hook restarted during sequence export",
            }))
        _queue_animation(node)


if nuke.GUI:
    start()
