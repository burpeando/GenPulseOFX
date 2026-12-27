# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
# GenPulse: loaded from Natron initGui.py.
# Polls process-specific Read requests and publishes the open project path.

import glob
import hashlib
import json
import math
import os
import re
import sys
import time
import traceback
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

# Natron hook status text. Values without translations retain their existing
# English wording in both languages; the identifiers are internal.
_STATUS_MESSAGES = {
    "unknown_hook_error": "unknown hook error",
    "project_param": "Project path parameter: ",
    "project_path": "Project path: ",
    "project_file": "Project file: ",
    "zoom_prompt": "Set viewer zoom to 100% to continue",
    "zoom_warning": "Zoom warning failed: ",
    "colorspace_inspect": "Could not inspect Natron Read colorspace: ",
    "colorspace_set": "Could not set Natron Read colorspace: ",
    "colorspace_unknown": "Unknown GenPulse output colorspace: ",
    "colorspace_config": " (color-space alias config: ",
    "colorspace_fallback": "; keeping Natron's default",
    "proxy_enabled": "Full-res: viewer proxy is still on",
    "viewer_connect": "Full-res viewer connection failed: ",
    "capture_requests": "Could not list capture requests: ",
    "fullres_gui": "Full-res GUI unavailable: ",
    "fullres_node_missing": "fullres node not found: ",
    "fullres_discard": "Could not discard unmatched full-res request: ",
    "fullres_no_viewer": "No viewer to render ",
    "fullres_render": "Full-res render failed: ",
    "slice_node_missing": "Slice node or captureSlice not found: ",
    "slice_trigger": "Slice export failed: ",
    "gui_instance": "Natron GUI unavailable: ",
    "read_uncertain": "Read insertion uncertain; request not replayed",
    "read_path_empty": "Empty Read path",
    "read_failed": "Natron did not create the Read node",
    "create_reader": "Read creation failed: ",
    "timer_unavailable": "Qt timer unavailable (PySide/PySide2/PySide6)",
}

try:
    from NatronGui import natron
except ImportError:
    natron = None

_CONFIG_OVERRIDE = os.environ.get("GENPULSE_CONFIG", "").strip()
_ROOT = (
    Path(_CONFIG_OVERRIDE).parent
    if _CONFIG_OVERRIDE
    else Path(os.environ.get("LOCALAPPDATA", "")) / "GenPulse"
)
_CONFIG_FILE = Path(_CONFIG_OVERRIDE) if _CONFIG_OVERRIDE else _ROOT / "config.json"


def _host_identity():
    pid = str(os.getpid())
    if os.name != "nt":
        return pid
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel.GetProcessTimes.restype = wintypes.BOOL
    created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
    if not kernel.GetProcessTimes(
        kernel.GetCurrentProcess(), ctypes.byref(created), ctypes.byref(exited),
        ctypes.byref(kernel_time), ctypes.byref(user_time),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    started = (created.dwHighDateTime << 32) | created.dwLowDateTime
    return pid + "_" + str(started)


_HOST_ID = _host_identity()


def _host_file(name):
    return _ROOT / (name + "_" + _HOST_ID + ".json")


_QUEUE = _host_file("pending_read")
_FULLRES = _host_file("pending_fullres")
_SLICE = _host_file("pending_slice")
_FULLRES_BASE = _FULLRES
_SLICE_BASE = _SLICE
_SLICE_BUSY = False
_POLL_MS = 300
_SLICE_MS = 25
_TIMER_INTERVAL = _POLL_MS
_RENDER_REQUEST = None
_RENDER_RETRY_AT = 0.0
_PUMPING = False
_RENDER_TOKEN = None
_PROXY_TABS = []
_VIEWER_REWIRE = None
_NOTED = set()
_AUTO_PROXY_PARAM = None
_AUTO_PROXY_WAS = None
_PROJECT = _host_file("host_project")
_PROJECT_REQUEST = _host_file("pending_project")
_INPUT_STATE_REQUEST = _host_file("pending_input_state")
_MARKER = _ROOT / "natron_hook_installed.marker"
_LOG = _ROOT / "hook_log.txt"
_ERROR = _host_file("hook_error")
_TIMER = None
_LAST_PROJECT = 0.0
_STARTED = time.time()
_PLUGIN_ID = "studio.burp.genpulse.GenPulseNode"
_ERROR_CONTEXT = None

def _atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(str(temporary), str(path))
    finally:
        temporary.unlink(missing_ok=True)


def _valid_id(value):
    return isinstance(value, str) and bool(value) and all(
        character in "0123456789abcdefABCDEF-" for character in value
    )


def _owned_request(path, base, data):
    # Legacy test fixtures have no ownership fields; partially populated envelopes
    # are never accepted as legacy requests.
    if not isinstance(data, dict):
        return None
    keys = ("host_id", "owner", "request_id")
    if not any(key in data for key in keys):
        return "legacy"
    host, owner, request_id = (data.get(key) for key in keys)
    if (host != _HOST_ID or not _valid_id(owner) or not _valid_id(request_id)
            or path.name != base.stem + "_" + owner + "_" + request_id + ".json"):
        return None
    return "owned"


def _ack_path(kind, data):
    return _ROOT / ("ack_" + kind + "_" + _HOST_ID + "_" +
                    data["owner"] + "_" + data["request_id"] + ".json")


def _ack(kind, data, status, message="", message_code=""):
    payload = {
        "host_id": _HOST_ID, "owner": data["owner"],
        "request_id": data["request_id"], "status": status, "message": message,
    }
    if message_code:
        payload["message_code"] = message_code
    _atomic_json(_ack_path(kind, data), payload)


def _ack_status(kind, data):
    try:
        ack = json.loads(_ack_path(kind, data).read_text(encoding="utf-8"))
        if (ack.get("host_id") == _HOST_ID and ack.get("owner") == data["owner"]
                and ack.get("request_id") == data["request_id"]):
            return str(ack.get("status") or "")
    except (OSError, ValueError, AttributeError):
        pass
    return ""


def _acknowledged(kind, data):
    return bool(_ack_status(kind, data))


def _request_error(kind, data, ownership, message, message_code=""):
    if ownership == "owned":
        _log("error: " + message)
        _ack(kind, data, "error", message, message_code)
    else:
        _note_error(message)


def _log(message):
    try:
        _ROOT.mkdir(parents=True, exist_ok=True)
        with _LOG.open("a", encoding="utf-8") as handle:
            handle.write(message.rstrip() + "\n")
    except Exception:
        pass


def _note_error(message, message_code=""):
    text = str(message).strip() or _STATUS_MESSAGES["unknown_hook_error"]
    _log("error: " + text)
    try:
        if _ERROR_CONTEXT is not None:
            kind, data = _ERROR_CONTEXT
            _ack(kind, data, "error", text, message_code)
            return
        _atomic_json(_ERROR, {"message_code": message_code, "message": text})
    except Exception:
        pass


def _clear_error():
    try:
        _ERROR.unlink(missing_ok=True)
    except Exception:
        pass


def _project_path(app):
    try:
        param = app.getProjectParam("projectPath")
        if param is not None:
            path = str(param.getValue() or "")
            if path:
                project_name = app.getProjectParam("projectName")
                name = str(project_name.getValue() or "") if project_name is not None else ""
                if name and Path(path).suffix.lower() != ".ntp":
                    return str(Path(path) / name)
                return path
    except Exception as exc:
        _note_error(_STATUS_MESSAGES["project_param"] + str(exc))
    try:
        get_project_path = getattr(app, "getProjectPath", None)
        if callable(get_project_path):
            return str(get_project_path() or "")
    except Exception as exc:
        _note_error(_STATUS_MESSAGES["project_path"] + str(exc))
    return ""


def _write_project(app, force=False):
    global _LAST_PROJECT
    now = time.time()
    if not force and now - _LAST_PROJECT < 1.0:
        return
    _LAST_PROJECT = now
    path = _project_path(app)
    try:
        _PROJECT.parent.mkdir(parents=True, exist_ok=True)
        _atomic_json(_PROJECT, {"path": path, "slice": 1, "node_requests": 2,
                                "host_id": _HOST_ID})
    except Exception as exc:
        _note_error(_STATUS_MESSAGES["project_file"] + str(exc))


def _pump_project_requests(app):
    for path in sorted(_ROOT.glob(_PROJECT_REQUEST.stem + "_*.json")):
        try:
            if not _queue_is_from_this_session(path):
                path.unlink(missing_ok=True)
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if _owned_request(path, _PROJECT_REQUEST, data) != "owned":
                path.unlink(missing_ok=True)
                continue
            if not _acknowledged("project", data):
                _ack("project", data, "ok", _project_path(app))
            path.unlink(missing_ok=True)
        except (OSError, ValueError, TypeError) as exc:
            _log("project request: " + str(exc))


def _remember_script_names(node):
    try:
        children = node.getChildren()
    except Exception:
        return
    for child in children or []:
        try:
            plugin_id = str(child.getPluginID() or "")
            if plugin_id == _PLUGIN_ID or plugin_id.endswith("ComfyNode"):
                name = str(child.getScriptName() or "")
                param = child.getParam("nodeScriptName")
                if param is not None and name and str(param.getValue() or "") != name:
                    param.setValue(name)
        except Exception:
            pass
        _remember_script_names(child)


def _queue_is_from_this_session(path):
    try:
        return path.stat().st_mtime >= _STARTED - 1.0
    except Exception:
        return False


def _note_once(message):
    text = str(message).strip() or _STATUS_MESSAGES["unknown_hook_error"]
    if text in _NOTED:
        return
    _NOTED.add(text)
    _note_error(text)


def _configured_color_space_aliases():
    path = _CONFIG_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("could not read " + str(path) + ": " + str(exc)) from exc
    if not isinstance(data, dict):
        raise ValueError(str(path) + " must contain a JSON object")
    aliases = data.get("color_space_aliases", {})
    if not isinstance(aliases, dict):
        raise ValueError("color_space_aliases must be an object")
    result = {}
    for canonical, names in aliases.items():
        if not isinstance(canonical, str) or not canonical.strip():
            raise ValueError("color_space_aliases keys must be non-empty strings")
        if not isinstance(names, list) or not all(
            isinstance(name, str) and name.strip() for name in names
        ):
            raise ValueError(
                "color_space_aliases values must be lists of non-empty strings"
            )
        result[canonical] = names
    return result


def _set_read_colorspace(reader, color_space):
    if reader is None:
        return ""
    if not str(color_space or "").strip():
        return "GenPulse output color space could not be identified; keeping Natron's default"
    built_in_aliases = {
        "linear": {"linear", "linearrec709", "linearrec709srgb", "linearsrgb"},
        "linearrec2020": {
            "linearrec2020",
            "linearrec2020bt2020",
            "linearrec2020bt2100",
            "linearrec2020rec2100",
        },
        "acescg": {"acescg", "acesacescg"},
        "aces20651": {"aces20651", "acesaces20651"},
        "srgb": {"srgb"},
    }

    def normalize(value):
        return "".join(character.lower() for character in str(value) if character.isalnum())

    requested = normalize(color_space)
    candidates = [requested]
    config_error = ""
    try:
        configured = _configured_color_space_aliases()
        for canonical, names in configured.items():
            if normalize(canonical) == requested:
                candidates.extend(normalize(name) for name in names)
    except ValueError as exc:
        config_error = str(exc)
    candidates.extend(
        sorted(normalize(name) for name in built_in_aliases.get(requested, set()))
    )
    try:
        param = reader.getParam("ocioInputSpaceIndex")
        options = list(param.getOptions()) if param is not None else []
    except Exception as exc:
        return (
            _STATUS_MESSAGES["colorspace_inspect"]
            + str(exc)
            + _STATUS_MESSAGES["colorspace_fallback"]
        )
    for candidate in candidates:
        matches = [option for option in options if normalize(option) == candidate]
        if len(matches) > 1:
            break
        if len(matches) == 1:
            try:
                param.set(matches[0])
                return ""
            except Exception as exc:
                return (
                    _STATUS_MESSAGES["colorspace_set"]
                    + str(exc)
                    + _STATUS_MESSAGES["colorspace_fallback"]
                )
    message = (
        _STATUS_MESSAGES["colorspace_unknown"]
        + str(color_space)
    )
    if config_error:
        message += _STATUS_MESSAGES["colorspace_config"] + config_error + ")"
    return message + _STATUS_MESSAGES["colorspace_fallback"]


_ZOOM_PROMPT = _STATUS_MESSAGES["zoom_prompt"]
_ZOOM_WARNING = None


def _show_zoom_warning(node):
    """Put a red bold prompt in the node's text area and turn the node red."""
    global _ZOOM_WARNING
    if node is None:
        return
    if _ZOOM_WARNING is not None:
        if _same_node(_ZOOM_WARNING[0], node):
            return
        _clear_zoom_warning()
    try:
        param = node.getParam("userTextArea")
        if param is None:
            return
        original_text = str(param.getValue() or "")
        original_color = tuple(node.getColor())
        param.setValue(
            '<font color="#ff0000" size="+2"><b>' + _ZOOM_PROMPT + "</b></font>"
        )
        node.setColor(1.0, 0.0, 0.0)
    except Exception as exc:
        _note_once(_STATUS_MESSAGES["zoom_warning"] + str(exc))
        return
    _ZOOM_WARNING = (node, original_text, original_color)


def _clear_zoom_warning():
    global _ZOOM_WARNING
    saved = _ZOOM_WARNING
    _ZOOM_WARNING = None
    if saved is None:
        return
    node, original_text, original_color = saved
    try:
        param = node.getParam("userTextArea")
        if param is not None and _ZOOM_PROMPT in str(param.getValue() or ""):
            param.setValue(original_text)
        if len(original_color) >= 3:
            node.setColor(original_color[0], original_color[1], original_color[2])
    except Exception as exc:
        _log("zoom warning restore: " + str(exc))


def _find_by_script_name(node, script_name):
    try:
        if str(node.getScriptName() or "") == script_name:
            return node
    except Exception:
        pass
    try:
        children = node.getChildren()
    except Exception:
        return None
    for child in children or []:
        found = _find_by_script_name(child, script_name)
        if found is not None:
            return found
    return None


def _resolve_node(app, script_name):
    try:
        getter = getattr(app, "getNode", None)
        if callable(getter):
            found = getter(script_name)
            if found is not None:
                return found
    except Exception:
        pass
    try:
        found = getattr(app, script_name, None)
        if found is not None and hasattr(found, "getPluginID"):
            return found
    except Exception:
        pass
    return _find_by_script_name(app, script_name)


def _input_state(app, node, first, last):
    # Unknown, expression-driven, and stateful plugins must use the export path.
    deterministic = {
        "net.sf.openfx.ConstantPlugin", "net.sf.openfx.Reformat",
        "net.sf.openfx.TransformPlugin", "net.sf.openfx.GradePlugin",
        "net.sf.openfx.BlurPlugin", "net.sf.openfx.MergePlugin",
    }
    aliases = {}
    project_paths = app.getProjectParam("projectPaths")
    if project_paths is not None:
        elements = list(ET.fromstring("<paths>" + project_paths.getValue() + "</paths>"))
        for index in range(0, len(elements), 2):
            aliases[elements[index].text or ""] = elements[index + 1].text or ""

    def file_state(raw):
        path = os.path.expandvars(str(raw))
        for _ in range(16):
            if not re.search(r"\[[^\]]+\]", path):
                break
            path = re.sub(r"\[([^\]]+)\]", lambda match: aliases[match[1]], path)
        if re.search(r"\[[^\]]+\]", path):
            raise ValueError("Unresolved source-path alias")
        pattern = re.sub(r"%0?\d*d|#+", "*", path)
        paths = sorted(glob.glob(pattern)) if pattern != path else [path]
        if not paths:
            raise ValueError("Source file is unavailable")
        if Path(path).suffix.lower() == ".ocio":
            paths = sorted({path} | {str(item) for item in Path(path).parent.rglob("*") if item.is_file()})
        result = []
        for item in paths:
            stat = os.stat(item)
            if not os.path.isfile(item):
                raise ValueError("Source path is not a regular file")
            result.append((os.path.normcase(os.path.abspath(item)), stat.st_size,
                           stat.st_mtime_ns, stat.st_ctime_ns))
        return result

    def values(param):
        kind = str(param.getTypeName())
        if kind in ("Button", "Page", "Group", "Separator"):
            return None
        if not param.getIsPersistent():
            return None
        dimensions = param.getNumDimensions()
        result = []
        for dimension in range(dimensions):
            if param.getExpression(dimension)[0] or param.getNumKeys(dimension):
                raise ValueError("Animated/expression parameters need source verification")
            value = param.getValue(dimension) if dimensions > 1 else param.getValue()
            result.append(value)
        if ("File" in kind or kind == "Path") and result[0]:
            result.append(file_state(result[0]))
        return result

    def source_state(source, seen):
        name = str(source.getScriptName())
        if name in seen:
            raise ValueError("Cyclic upstream graph")
        plugin = str(source.getPluginID())
        decoder = source.getParam("decodingPluginID") if plugin == "fr.inria.built-in.Read" else None
        readers = {"fr.inria.openfx.ReadOIIO", "fr.inria.openfx.ReadPNG"}
        is_file_reader = plugin in readers or (
            decoder is not None and decoder.getValue() in readers
        )
        if plugin not in deterministic and not is_file_reader:
            raise ValueError("Upstream plugin has no verified metadata identity")
        params = {}
        for param in source.getParams():
            value = values(param)
            if value is not None:
                params[str(param.getScriptName())] = value
        upstream = []
        for index in range(source.getMaxInputCount()):
            connected = source.getInput(index)
            upstream.append(source_state(connected, seen | {name}) if connected else None)
        fmt = source.getOutputFormat()
        return [name, plugin, params, upstream,
                [fmt.x1, fmt.y1, fmt.x2, fmt.y2, source.getPixelAspectRatio()]]

    result = {}
    settings = {}
    for name in ("sequenceFirst", "sequenceLast", "sequenceStartNumber", "sequencePadding"):
        param = node.getParam(name)
        if param is not None:
            settings[name] = param.getValue()
    project = {}
    for name in ("outputFormat", "frameRate", "defaultColorSpace8u", "defaultColorSpace16u", "defaultColorSpace32f"):
        param = app.getProjectParam(name)
        if param is not None:
            project[name] = param.getValue()
    for index in range(node.getMaxInputCount()):
        source = node.getInput(index)
        if source is None:
            continue
        slot = "Source" + str(index + 1)
        try:
            mode = node.getParam("inputMode" + str(index + 1))
            mode = mode.getValue() if mode is not None else 0
            ocio = os.environ.get("OCIO")
            state = [
                [first, last] if mode == 0 else None, settings if mode == 1 else {},
                project, source_state(source, set()), mode, file_state(ocio) if ocio else None, _HOST_ID,
            ]
            result[slot] = hashlib.sha256(json.dumps(state, sort_keys=True, allow_nan=False).encode()).hexdigest()
        except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError) as exc:
            _log("Input cache verification for " + slot + ": " + str(exc))
            result[slot] = ""
    return result


def _pump_input_state_requests(app):
    for path in _INPUT_STATE_REQUEST.parent.glob(_INPUT_STATE_REQUEST.stem + "_*.json"):
        data = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if _owned_request(path, _INPUT_STATE_REQUEST, data) != "owned":
                path.unlink(missing_ok=True)
                continue
            node = _resolve_node(app, str(data.get("script_name") or ""))
            if node is None:
                raise ValueError("Could not locate GenPulse node")
            state = _input_state(app, node, data["first"], data["last"])
            _ack("input_state", data, "ok", json.dumps(state, sort_keys=True))
        except (AttributeError, KeyError, IndexError, ET.ParseError, OSError, TypeError, ValueError, RuntimeError) as exc:
            _log("input state request: " + str(exc))
            if isinstance(data, dict) and _owned_request(path, _INPUT_STATE_REQUEST, data) == "owned":
                _ack("input_state", data, "error", str(exc))
        finally:
            path.unlink(missing_ok=True)


def _same_node(left, right):
    if left is None or right is None:
        return False
    if left is right:
        return True
    try:
        left_name = str(left.getScriptName() or "")
        right_name = str(right.getScriptName() or "")
    except Exception:
        return False
    return bool(left_name) and left_name == right_name


def _feeds(node, target, seen):
    if node is None:
        return False
    marker = id(node)
    if marker in seen:
        return False
    seen.add(marker)
    if _same_node(node, target):
        return True
    for index in range(8):
        try:
            upstream = node.getInput(index)
        except Exception:
            break
        if _feeds(upstream, target, seen):
            return True
    return False


def _add_viewer_tab(tabs, seen, tab):
    if tab is None:
        return
    marker = id(tab)
    if marker in seen:
        return
    seen.add(marker)
    tabs.append(tab)


def _viewer_tabs(app):
    tabs = []
    seen = set()
    getter = getattr(app, "getActiveViewer", None)
    if callable(getter):
        try:
            _add_viewer_tab(tabs, seen, getter())
        except Exception:
            pass
    get_viewer = getattr(app, "getViewer", None)
    names = [name for _node, name in _viewer_nodes(app)]
    for extra in ("Viewer1", "Viewer2", "Viewer3", "Viewer4"):
        if extra not in names:
            names.append(extra)
    if callable(get_viewer):
        for name in names:
            try:
                _add_viewer_tab(tabs, seen, get_viewer(name))
            except Exception:
                pass
            for pane in ("pane1", "pane2", "pane3", "Pane1", "Pane2", "Pane3"):
                try:
                    _add_viewer_tab(tabs, seen, get_viewer(pane + "." + name))
                except Exception:
                    pass
    return tabs


def _remember_proxy(tab):
    if tab is None:
        return
    for existing, _was in _PROXY_TABS:
        if existing is tab:
            return
    was = False
    try:
        was = bool(tab.isProxyModeEnabled())
    except Exception:
        was = False
    _PROXY_TABS.append((tab, was))


def _auto_proxy_param():
    if natron is None:
        return None
    try:
        settings = natron.getSettings()
    except Exception:
        return None
    if settings is None:
        return None
    try:
        params = settings.getParams()
    except Exception:
        return None
    for param in params or []:
        try:
            script = str(param.getScriptName() or "").lower()
            label = str(getattr(param, "getLabel", lambda: "")() or "").lower()
        except Exception:
            continue
        blob = script + " " + label
        if "proxy" in blob and ("scrub" in blob or "timeline" in blob or "auto" in blob):
            return param
    return None


def _disable_auto_proxy():
    global _AUTO_PROXY_PARAM, _AUTO_PROXY_WAS
    if _AUTO_PROXY_PARAM is not None:
        return
    param = _auto_proxy_param()
    if param is None:
        return
    try:
        _AUTO_PROXY_WAS = bool(param.getValue())
        param.setValue(False)
        _AUTO_PROXY_PARAM = param
    except Exception as exc:
        _log("auto-proxy: " + str(exc))


def _restore_auto_proxy():
    global _AUTO_PROXY_PARAM, _AUTO_PROXY_WAS
    param = _AUTO_PROXY_PARAM
    was = _AUTO_PROXY_WAS
    _AUTO_PROXY_PARAM = None
    _AUTO_PROXY_WAS = None
    if param is None or was is None:
        return
    try:
        param.setValue(was)
    except Exception:
        pass


def _force_proxy_off(app, tab=None):
    _disable_auto_proxy()
    tabs = [tab] if tab is not None else []
    tabs.extend(_viewer_tabs(app))
    for item in tabs:
        if item is None:
            continue
        _remember_proxy(item)
        try:
            item.setProxyModeEnabled(False)
        except Exception as exc:
            _log("proxy off: " + str(exc))
        try:
            if item.isProxyModeEnabled():
                _note_once(_STATUS_MESSAGES["proxy_enabled"])
        except Exception:
            pass


def _restore_viewer_proxy():
    global _PROXY_TABS
    for tab, was in _PROXY_TABS:
        if not was:
            continue
        try:
            tab.setProxyModeEnabled(True)
        except Exception:
            pass
    _PROXY_TABS = []


def _viewer_nodes(app):
    found = []

    def walk(node):
        try:
            children = node.getChildren()
        except Exception:
            return
        for child in children or []:
            try:
                plugin_id = str(child.getPluginID() or "")
                name = str(child.getScriptName() or "")
            except Exception:
                plugin_id = ""
                name = ""
            if name and plugin_id.endswith("Viewer"):
                found.append((child, name))
            walk(child)

    walk(app)
    return found


def _restore_viewer_input():
    global _VIEWER_REWIRE
    saved = _VIEWER_REWIRE
    _VIEWER_REWIRE = None
    if saved is None:
        return
    viewer_node, previous = saved
    try:
        if previous is None:
            viewer_node.disconnectInput(0)
        else:
            viewer_node.connectInput(0, previous)
    except Exception as exc:
        _log("fullres restore viewer: " + str(exc))


def _cleanup_fullres_render():
    global _RENDER_TOKEN, _RENDER_REQUEST, _RENDER_RETRY_AT
    _RENDER_TOKEN = None
    _RENDER_REQUEST = None
    _RENDER_RETRY_AT = 0.0
    _clear_zoom_warning()
    _restore_viewer_input()
    _restore_viewer_proxy()
    _restore_auto_proxy()


def _viewer_tab(app, name):
    try:
        return app.getViewer(name)
    except Exception:
        return None


def _tab_for_viewer(app, viewer_node, name):
    tab = _viewer_tab(app, name)
    if tab is not None:
        return tab
    getter = getattr(app, "getActiveViewer", None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            return None
    del viewer_node
    return None


def _active_viewer(app):
    getter = getattr(app, "getActiveViewer", None)
    if callable(getter):
        try:
            tab = getter()
            if tab is not None:
                return tab
        except Exception:
            pass
    for viewer_node, name in _viewer_nodes(app):
        tab = _tab_for_viewer(app, viewer_node, name)
        if tab is not None:
            return tab
    return None


def _ensure_viewer(app, source):
    global _VIEWER_REWIRE
    if source is None:
        return _active_viewer(app)
    viewers = _viewer_nodes(app)
    if _VIEWER_REWIRE is not None:
        viewer_node, _previous = _VIEWER_REWIRE
        try:
            name = str(viewer_node.getScriptName() or "")
        except Exception:
            name = ""
        return _tab_for_viewer(app, viewer_node, name)
    for viewer_node, name in viewers:
        if _feeds(viewer_node, source, set()):
            return _tab_for_viewer(app, viewer_node, name)
    if not viewers:
        getter = getattr(app, "getActiveViewer", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                return None
        return None
    viewer_node, name = viewers[0]
    try:
        previous = viewer_node.getInput(0)
    except Exception:
        previous = None
    try:
        viewer_node.connectInput(0, source)
    except Exception as exc:
        _note_once(_STATUS_MESSAGES["viewer_connect"] + str(exc))
        return None
    _VIEWER_REWIRE = (viewer_node, previous)
    return _tab_for_viewer(app, viewer_node, name)


def _render_fullres_frame(app, tab, cursor):
    _force_proxy_off(app, tab)
    try:
        current = int(tab.getCurrentFrame())
    except Exception:
        current = None
    if current != cursor:
        tab.seek(cursor)
        _force_proxy_off(app, tab)
    tab.renderCurrentFrame(False)
    wait_for_renders = getattr(app, "waitForRenders", None)
    if callable(wait_for_renders) and not wait_for_renders():
        raise RuntimeError("Natron did not finish the full-resolution viewer render")


def _pending_request(current, base):
    if current.is_file():
        return current
    try:
        return next(iter(sorted(base.parent.glob(base.stem + "_*" + base.suffix))), base)
    except OSError as exc:
        _note_error(_STATUS_MESSAGES["capture_requests"] + str(exc))
        return base


def _pump_fullres():
    global _ERROR_CONTEXT
    previous = _ERROR_CONTEXT
    try:
        _pump_fullres_impl()
    finally:
        _ERROR_CONTEXT = previous


def _pump_fullres_impl():
    """Render one requested sequence frame per tick without a viewer zoom gate."""
    global _PUMPING, _RENDER_TOKEN, _RENDER_REQUEST, _RENDER_RETRY_AT, _FULLRES, _ERROR_CONTEXT
    if _PUMPING or natron is None:
        return
    selected = _pending_request(_FULLRES, _FULLRES_BASE)
    newly_selected = selected != _FULLRES
    if selected != _FULLRES:
        _cleanup_fullres_render()
        _FULLRES = selected
    if not _FULLRES.is_file():
        if _RENDER_TOKEN is not None or _PROXY_TABS or _VIEWER_REWIRE is not None:
            _cleanup_fullres_render()
        return
    try:
        data = json.loads(_FULLRES.read_text(encoding="utf-8"))
    except Exception:
        _cleanup_fullres_render()
        _FULLRES.unlink(missing_ok=True)
        return
    ownership = _owned_request(_FULLRES, _FULLRES_BASE, data)
    if ownership is None or (ownership == "owned" and not _queue_is_from_this_session(_FULLRES)):
        _cleanup_fullres_render()
        _FULLRES.unlink(missing_ok=True)
        return
    if ownership == "owned":
        _ERROR_CONTEXT = ("fullres", data)
        status = _ack_status("fullres", data)
        if status and (newly_selected or status == "error"):
            _cleanup_fullres_render()
            _FULLRES.unlink(missing_ok=True)
            return
    if data.get("active") != 1:
        _cleanup_fullres_render()
        _FULLRES.unlink(missing_ok=True)
        return
    try:
        token = int(round(float(data.get("token"))))
    except (TypeError, ValueError, OverflowError):
        token = None
    if token is None:
        _cleanup_fullres_render()
        _FULLRES.unlink(missing_ok=True)
        return
    if ownership == "owned" and token < (_STARTED - 5.0) * 1000.0:
        _cleanup_fullres_render()
        _FULLRES.unlink(missing_ok=True)
        return
    script_name = str(data.get("script_name") or "")
    if not script_name:
        _FULLRES.unlink(missing_ok=True)
        return
    try:
        cursor = int(round(float(data.get("cursor", data.get("first") or 0))))
        last = int(round(float(data.get("last") or cursor)))
    except (TypeError, ValueError, OverflowError):
        _FULLRES.unlink(missing_ok=True)
        return
    if cursor > last:
        _cleanup_fullres_render()
        return
    if token != _RENDER_TOKEN:
        _restore_viewer_input()
        _restore_viewer_proxy()
        _RENDER_TOKEN = token
        _RENDER_REQUEST = None
        _RENDER_RETRY_AT = 0.0
        _NOTED.clear()
    try:
        app = natron.getGuiInstance(0)
    except Exception as exc:
        _note_once(_STATUS_MESSAGES["fullres_gui"] + str(exc))
        return
    if not app:
        return
    node = _resolve_node(app, script_name)
    if node is None:
        _request_error("fullres", data, ownership, _STATUS_MESSAGES["fullres_node_missing"] + script_name,
                       "natron.fullres_node_missing")
        _cleanup_fullres_render()
        try:
            _FULLRES.unlink(missing_ok=True)
        except OSError as exc:
            _note_error(_STATUS_MESSAGES["fullres_discard"] + str(exc))
        return
    if data.get("blocked") == 1:
        _show_zoom_warning(node)
    else:
        _clear_zoom_warning()
    tab = _ensure_viewer(app, node)
    if tab is None:
        if node is not None:
            _note_once(_STATUS_MESSAGES["fullres_no_viewer"] + script_name)
        return

    if _RENDER_REQUEST is not None:
        request_token, request_cursor = _RENDER_REQUEST
        if request_token == token and request_cursor == cursor:
            if time.monotonic() < _RENDER_RETRY_AT:
                return
        else:
            _RENDER_REQUEST = None
            _RENDER_RETRY_AT = 0.0

    if ownership == "legacy":
        _clear_error()
    _RENDER_REQUEST = (token, cursor)
    _RENDER_RETRY_AT = time.monotonic() + 2.0
    _PUMPING = True
    try:
        _render_fullres_frame(app, tab, cursor)
        if ownership == "owned":
            _ack("fullres", data, "rendered", str(cursor))
    except Exception as exc:
        message = _STATUS_MESSAGES["fullres_render"] + str(exc)
        if message not in _NOTED:
            _log(traceback.format_exc())
        _request_error("fullres", data, ownership, message, "natron.fullres_render")
    finally:
        _PUMPING = False


def _find_slice_node(app, script_name):
    """The exact node only: triggering another GenPulse node would mix up jobs."""
    try:
        getter = getattr(app, "getNode", None)
        if callable(getter):
            found = getter(script_name)
            if found is not None:
                return found
    except Exception:
        pass
    return _find_by_script_name(app, script_name)


def _set_timer_interval(milliseconds):
    global _TIMER_INTERVAL
    if _TIMER is None or _TIMER_INTERVAL == milliseconds:
        return
    try:
        _TIMER.setInterval(milliseconds)
        _TIMER_INTERVAL = milliseconds
    except Exception:
        pass


def _pump_slices(app):
    global _ERROR_CONTEXT
    previous = _ERROR_CONTEXT
    try:
        _pump_slices_impl(app)
    finally:
        _ERROR_CONTEXT = previous


def _pump_slices_impl(app):
    """Click the node's hidden slice button; the plugin exports a few frames per click.

    Each tick returns to the Qt event loop, so Natron repaints between slices.
    """
    global _SLICE_BUSY, _SLICE, _ERROR_CONTEXT
    if _SLICE_BUSY:
        return
    selected = _pending_request(_SLICE, _SLICE_BASE)
    newly_selected = selected != _SLICE
    _SLICE = selected
    if not _SLICE.is_file():
        _set_timer_interval(_POLL_MS)
        return
    try:
        data = json.loads(_SLICE.read_text(encoding="utf-8"))
        token = float(data.get("token") or 0)
    except Exception:
        _SLICE.unlink(missing_ok=True)
        return
    ownership = _owned_request(_SLICE, _SLICE_BASE, data)
    if ownership is None or (ownership == "owned" and not _queue_is_from_this_session(_SLICE)):
        _SLICE.unlink(missing_ok=True)
        return
    if ownership == "owned":
        _ERROR_CONTEXT = ("slice", data)
        status = _ack_status("slice", data)
        if status and (newly_selected or status == "error"):
            _SLICE.unlink(missing_ok=True)
            return
    # A request left behind by an earlier Natron session has no plugin waiting for it.
    if data.get("active") != 1 or not math.isfinite(token) or token < (_STARTED - 5.0) * 1000.0:
        try:
            _SLICE.unlink(missing_ok=True)
        except Exception:
            pass
        _set_timer_interval(_POLL_MS)
        return
    script_name = str(data.get("script_name") or "")
    node = _find_slice_node(app, script_name) if script_name else None
    param = node.getParam("captureSlice") if node is not None else None
    if param is None:
        _request_error("slice", data, ownership, _STATUS_MESSAGES["slice_node_missing"] + script_name,
                       "natron.slice_node_missing")
        try:
            _SLICE.unlink(missing_ok=True)
        except Exception:
            pass
        _set_timer_interval(_POLL_MS)
        return
    _set_timer_interval(_SLICE_MS)
    _SLICE_BUSY = True
    try:
        param.trigger()
        if ownership == "owned":
            _ack("slice", data, "triggered")
    except Exception as exc:
        _request_error("slice", data, ownership, _STATUS_MESSAGES["slice_trigger"] + str(exc),
                       "natron.slice_trigger")
        try:
            _SLICE.unlink(missing_ok=True)
        except Exception:
            pass
        _set_timer_interval(_POLL_MS)
    finally:
        _SLICE_BUSY = False


def _genpulse_poll_pending_read():
    if natron is None:
        return
    try:
        app = natron.getGuiInstance(0)
    except Exception as exc:
        _note_error(_STATUS_MESSAGES["gui_instance"] + str(exc))
        return
    if not app:
        return
    _write_project(app)
    _pump_project_requests(app)
    _pump_input_state_requests(app)
    _remember_script_names(app)
    _pump_slices(app)
    _pump_fullres()
    pending = sorted(_ROOT.glob(_QUEUE.stem + "_*.json"))
    if not pending:
        return
    queue = pending[0]
    if not _queue_is_from_this_session(queue):
        try:
            queue.unlink(missing_ok=True)
        except Exception:
            pass
        return
    try:
        data = json.loads(queue.read_text(encoding="utf-8"))
        ownership = _owned_request(queue, _QUEUE, data)
        if ownership is None:
            queue.unlink(missing_ok=True)
            return
        if ownership == "owned":
            prior_status = _ack_status("read", data)
            if prior_status in ("ok", "error"):
                queue.unlink(missing_ok=True)
                return
            if prior_status == "processing":
                _ack("read", data, "error", _STATUS_MESSAGES["read_uncertain"], "natron.read_uncertain")
                queue.unlink(missing_ok=True)
                return
        path = str(data.get("path") or "")
        if not path:
            if ownership == "owned":
                _ack("read", data, "error", _STATUS_MESSAGES["read_path_empty"], "natron.read_path_empty")
            queue.unlink(missing_ok=True)
            return
        if ownership == "owned":
            _ack("read", data, "processing")
        reader = app.createReader(path.replace("\\", "/"))
        if reader is None:
            raise RuntimeError(_STATUS_MESSAGES["read_failed"])
        color_space_status = _set_read_colorspace(
            reader, str(data.get("read_color_space") or "")
        )
        if ownership == "owned":
            _ack("read", data, "ok", color_space_status)
        queue.unlink(missing_ok=True)
        if ownership == "legacy":
            _clear_error()
            if color_space_status:
                _note_error(color_space_status)
        _MARKER.parent.mkdir(parents=True, exist_ok=True)
        _MARKER.write_text("ok", encoding="utf-8")
    except Exception as exc:
        message = _STATUS_MESSAGES["create_reader"] + str(exc)
        if "ownership" in locals() and ownership == "owned":
            _request_error("read", data, ownership, message, "natron.create_reader")
            queue.unlink(missing_ok=True)
        else:
            _note_error(message)
            queue.unlink(missing_ok=True)
        _log(traceback.format_exc())


def _qtimer_class():
    # Official Natron ships PySide (Qt 4) in <install>/Plugins/PySide, not PySide2/6.
    roots = []
    exe = Path(getattr(sys, "executable", "") or "")
    roots.extend((exe.parent, exe.parent.parent))
    gui_module = sys.modules.get("NatronGui")
    gui_file = getattr(gui_module, "__file__", None)
    if gui_file:
        roots.extend(list(Path(gui_file).parents[:4]))

    for root in roots:
        candidates = [root, root / "Plugins"]
        for candidate in candidates:
            if not candidate.is_dir():
                continue
            if candidate.name.lower() != "plugins" and not any(
                (candidate / name).is_dir() for name in ("PySide", "PySide2", "PySide6")
            ):
                continue
            entry = str(candidate)
            if entry not in sys.path:
                sys.path.insert(0, entry)
    for mod_name in ("PySide.QtCore", "PySide2.QtCore", "PySide6.QtCore"):
        try:
            module = __import__(mod_name, fromlist=["QTimer"])
        except Exception:
            continue
        timer = getattr(module, "QTimer", None)
        if timer is not None:
            return timer
    return None


_QT_TIMER_ERROR_CODE = "natron.timer_unavailable"


def _clear_timer_error():
    try:
        error = json.loads(_ERROR.read_text(encoding="utf-8"))
        if isinstance(error, dict) and error.get("message_code") == _QT_TIMER_ERROR_CODE:
            _ERROR.unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        _log("Could not clear timer error: " + str(exc))


def _start_timer(report=True):
    global _TIMER
    if _TIMER is not None:
        return
    QTimer = _qtimer_class()
    if QTimer is None:
        _genpulse_poll_pending_read()
        # Qt is often not importable yet while initGui runs; createInstance retries.
        if report:
            _note_error(_STATUS_MESSAGES["timer_unavailable"], _QT_TIMER_ERROR_CODE)
        else:
            _log("Qt timer not available yet; retrying when the GUI is ready")
        return
    timer = QTimer()
    timer.timeout.connect(_genpulse_poll_pending_read)
    timer.start(_POLL_MS)
    _TIMER = timer
    _clear_timer_error()
    try:
        app = natron.getGuiInstance(0) if natron is not None else None
        if app is not None:
            _write_project(app, force=True)
            _genpulse_poll_pending_read()
    except Exception:
        pass


def createInstance(app, group):
    del group
    _start_timer()
    try:
        _write_project(app, force=True)
        _genpulse_poll_pending_read()
    except Exception:
        pass


_start_timer(report=False)
