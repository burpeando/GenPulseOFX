# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1]
HOOK_PATH = SRC / "resources" / "natron_initgui_snippet.py"


class _Timeout:
    def connect(self, _callback) -> None:
        pass


class _Timer:
    def __init__(self) -> None:
        self.timeout = _Timeout()

    def start(self, _interval: int) -> None:
        pass


def _load_hook():
    natron_gui = types.ModuleType("NatronGui")
    natron_gui.natron = None
    pyside = types.ModuleType("PySide")
    qt_core = types.ModuleType("PySide.QtCore")
    qt_core.QTimer = _Timer
    modules = {
        "NatronGui": natron_gui,
        "PySide": pyside,
        "PySide.QtCore": qt_core,
    }
    spec = importlib.util.spec_from_file_location("natron_initgui_snippet", HOOK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
        os.environ, {"LOCALAPPDATA": temp_dir}
    ), patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class _StatusParam:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def getValue(self) -> str:
        return self.value

    def setValue(self, value: str) -> None:
        self.value = value


class InputIdentityTests(unittest.TestCase):
    def test_metadata_identity_invalidates_edits_and_files_without_rendering(self) -> None:
        hook = _load_hook()

        class Param:
            value = 1.0
            expression = ""
            kind = "Double"
            def getTypeName(self): return self.kind
            def getIsPersistent(self): return True
            def getEvaluateOnChange(self): return True
            def getNumDimensions(self): return 1
            def getExpression(self, _dimension): return (self.expression, False)
            def getNumKeys(self, _dimension): return 0
            def getValue(self): return self.value
            def getScriptName(self): return "value"

        value = Param()
        source = types.SimpleNamespace(
            getScriptName=lambda: "SourceNode",
            getPluginID=lambda: "net.sf.openfx.ConstantPlugin",
            getParams=lambda: [value], getMaxInputCount=lambda: 0,
            getOutputFormat=lambda: types.SimpleNamespace(x1=0, y1=0, x2=100, y2=100),
            getPixelAspectRatio=lambda: 1,
        )
        bridge = types.SimpleNamespace(
            getMaxInputCount=lambda: 64, getInput=lambda index: source if index == 63 else None,
            getParam=lambda _name: None,
        )
        app = types.SimpleNamespace(getProjectParam=lambda _name: None)
        first = hook._input_state(app, bridge, 1, 1)
        self.assertTrue(first["Source64"])
        self.assertEqual(hook._input_state(app, bridge, 1, 1), first)
        value.value = 2.0
        self.assertNotEqual(hook._input_state(app, bridge, 1, 1), first)
        value.expression = "random()"
        self.assertEqual(hook._input_state(app, bridge, 1, 1)["Source64"], "")
        value.expression = ""
        value.kind = "InputFile"
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "plate.exr"
            path.write_bytes(b"first source")
            value.value = str(path)
            before = hook._input_state(app, bridge, 1, 1)
            path.write_bytes(b"modified source")
            self.assertNotEqual(hook._input_state(app, bridge, 1, 1), before)
            path.unlink()
            self.assertEqual(hook._input_state(app, bridge, 1, 1)["Source64"], "")
            config = Path(temp_dir) / "config.ocio"
            lut = Path(temp_dir) / "test.spi1d"
            config.write_text("config")
            lut.write_text("first LUT")
            app.getProjectParam = lambda name: _StatusParam(
                f"<Name>OCIO</Name><Value>{temp_dir}</Value>"
            ) if name == "projectPaths" else None
            source.getPluginID = lambda: "fr.inria.built-in.Read"
            source.getParam = lambda name: _StatusParam("fr.inria.openfx.ReadPNG")
            value.value = "[OCIO]/config.ocio"
            before = hook._input_state(app, bridge, 1, 1)
            self.assertTrue(before["Source64"])
            lut.write_text("modified LUT")
            self.assertNotEqual(hook._input_state(app, bridge, 1, 1), before)
            config.unlink()
            self.assertEqual(hook._input_state(app, bridge, 1, 1)["Source64"], "")
            value.value = "[UNKNOWN]/config.ocio"
            self.assertEqual(hook._input_state(app, bridge, 1, 1)["Source64"], "")
        source.getPluginID = lambda: "unknown.dynamic.plugin"
        self.assertEqual(hook._input_state(app, bridge, 1, 1)["Source64"], "")


class SequenceViewer:
    def __init__(self, zoom: float, fail_render: bool = False) -> None:
        self.zoom = zoom
        self.fail_render = fail_render
        self.current_frame = 1
        self.zoom_set_calls = 0
        self.render_count = 0
        self.rendered_frames = []
        self.image_reads = 0
        self.proxy = False
        self.render_scale_full = None
        self.on_render = None

    def getZoom(self) -> float:
        return self.zoom

    def setZoom(self, zoom: float) -> None:
        self.zoom_set_calls += 1
        self.zoom = zoom

    def getCurrentFrame(self) -> int:
        return self.current_frame

    def seek(self, frame: int) -> None:
        self.current_frame = frame

    def renderCurrentFrame(self, _use_cache: bool) -> None:
        self.render_count += 1
        self.rendered_frames.append(self.current_frame)
        if self.on_render is not None:
            self.on_render()
        if self.fail_render:
            raise RuntimeError("render failed")

    def getImage(self) -> None:
        self.image_reads += 1

    def isProxyModeEnabled(self) -> bool:
        return self.proxy

    def setProxyModeEnabled(self, enabled: bool) -> None:
        self.proxy = enabled


class SequenceNode:
    def __init__(self) -> None:
        self.label = "GenPulse"
        self.color = (0.2, 0.3, 0.4)
        self.status = _StatusParam()
        self.user_text_area = _StatusParam("Existing node annotation")

    def getScriptName(self) -> str:
        return "comfyBridge1"

    def getLabel(self) -> str:
        return self.label

    def setLabel(self, label: str) -> None:
        self.label = label

    def getColor(self) -> tuple[float, float, float]:
        return self.color

    def setColor(self, red: float, green: float, blue: float) -> None:
        self.color = (red, green, blue)

    def getParam(self, name: str):
        if name == "status":
            return self.status
        if name == "userTextArea":
            return self.user_text_area
        return None


class SequenceApp:
    def __init__(self, node: SequenceNode, viewer: SequenceViewer) -> None:
        self.node = node
        self.viewer = viewer
        viewer.on_render = self._render_action

    def _render_action(self) -> None:
        self.node.status.setValue("Exporting full-res frame...")

    def getNode(self, _script_name: str) -> SequenceNode:
        return self.node

    def getChildren(self) -> list:
        return []

    def getActiveViewer(self) -> SequenceViewer:
        return self.viewer


class LegacySequenceViewer(SequenceViewer):
    def __getattribute__(self, name: str):
        if name == "getZoom":
            raise AttributeError(name)
        return super().__getattribute__(name)


class SequenceCaptureZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hook = _load_hook()

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.hook._FULLRES = root / "pending_fullres.json"
        self.hook._RENDER_TOKEN = None
        self.hook._PUMPING = False
        self.hook._RENDER_REQUEST = None
        self.hook._RENDER_RETRY_AT = 0.0
        self.hook._PROXY_TABS = []
        self.hook._VIEWER_REWIRE = None
        self.hook._AUTO_PROXY_PARAM = None
        self.hook._AUTO_PROXY_WAS = None
        self.hook._ZOOM_WARNING = None
        self.hook._NOTED.clear()
        self.node = SequenceNode()
        self.viewer = SequenceViewer(zoom=0.5)
        self.app = SequenceApp(self.node, self.viewer)
        self.hook.natron = types.SimpleNamespace(getGuiInstance=lambda _index: self.app)
        self._write_pending_request()
        self.addCleanup(self.hook._cleanup_fullres_render)
        self.addCleanup(setattr, self.hook, "natron", None)

    def _write_pending_request(self) -> None:
        self.hook._FULLRES.write_text(
            json.dumps({
                "active": 1,
                "script_name": "comfyBridge1",
                "first": 12,
                "last": 12,
                "cursor": 12,
                "token": 1234,
            }),
            encoding="utf-8",
        )

    def test_renders_below_100_without_changing_viewer_zoom(self) -> None:
        self.hook._pump_fullres()

        self.assertEqual(self.viewer.zoom, 0.5)
        self.assertEqual(self.viewer.zoom_set_calls, 0)
        self.assertEqual(self.viewer.render_count, 1)
        self.assertEqual(self.viewer.current_frame, 12)
        self.assertEqual(self.node.label, "GenPulse")
        self.assertEqual(self.node.color, (0.2, 0.3, 0.4))
        self.assertEqual(self.node.user_text_area.value, "Existing node annotation")
        self.assertEqual(self.node.getScriptName(), "comfyBridge1")
        self.assertEqual(self.node.status.value, "Exporting full-res frame...")
        self.assertEqual(self.viewer.image_reads, 0)

    def test_renders_each_requested_frame_in_range_in_order(self) -> None:
        request = json.loads(self.hook._FULLRES.read_text(encoding="utf-8"))
        request["last"] = 14
        self.hook._FULLRES.write_text(json.dumps(request), encoding="utf-8")

        for frame in (12, 13, 14):
            self.hook._pump_fullres()
            request = json.loads(self.hook._FULLRES.read_text(encoding="utf-8"))
            request["cursor"] = frame + 1
            self.hook._FULLRES.write_text(json.dumps(request), encoding="utf-8")

        self.assertEqual(self.viewer.rendered_frames, [12, 13, 14])
        self.assertEqual(self.viewer.current_frame, 14)

    def test_does_not_change_zoom_when_full_resolution_render_fails(self) -> None:
        self.viewer.zoom = 1.0
        self.viewer.fail_render = True

        self.hook._pump_fullres()

        self.assertEqual(self.viewer.zoom, 1.0)
        self.assertEqual(self.viewer.zoom_set_calls, 0)
        self.assertEqual(self.viewer.render_count, 1)
        self.assertEqual(self.viewer.image_reads, 0)

    def test_does_not_require_zoom_or_render_scale_apis(self) -> None:
        self.viewer = LegacySequenceViewer(zoom=0.5)
        self.viewer.render_scale_full = False
        self.app = SequenceApp(self.node, self.viewer)
        self.hook.natron = types.SimpleNamespace(getGuiInstance=lambda _index: self.app)

        self.hook._pump_fullres()

        self.assertEqual(self.viewer.render_count, 1)
        self.assertEqual(self.viewer.zoom_set_calls, 0)
        self.assertEqual(self.node.label, "GenPulse")
        self.assertEqual(self.node.color, (0.2, 0.3, 0.4))
        self.assertEqual(self.node.user_text_area.value, "Existing node annotation")
        self.assertEqual(self.node.status.value, "Exporting full-res frame...")

    def _set_blocked(self, blocked: bool) -> None:
        request = json.loads(self.hook._FULLRES.read_text(encoding="utf-8"))
        request["blocked"] = 1 if blocked else 0
        self.hook._FULLRES.write_text(json.dumps(request), encoding="utf-8")

    def test_blocked_capture_warns_in_red_then_restores_node(self) -> None:
        self._set_blocked(True)
        self.hook._pump_fullres()

        self.assertIn("Set viewer zoom to 100% to continue", self.node.user_text_area.value)
        self.assertIn("#ff0000", self.node.user_text_area.value)
        self.assertIn("<b>", self.node.user_text_area.value)
        self.assertEqual(self.node.color, (1.0, 0.0, 0.0))

        self._set_blocked(False)
        self.hook._pump_fullres()

        self.assertEqual(self.node.user_text_area.value, "Existing node annotation")
        self.assertEqual(self.node.color, (0.2, 0.3, 0.4))

    def test_blocked_warning_is_removed_when_request_ends(self) -> None:
        self._set_blocked(True)
        self.hook._pump_fullres()
        self.hook._FULLRES.unlink()

        self.hook._pump_fullres()

        self.assertEqual(self.node.user_text_area.value, "Existing node annotation")
        self.assertEqual(self.node.color, (0.2, 0.3, 0.4))

    def test_cleans_up_viewer_state_when_sequence_request_ends(self) -> None:
        self.hook._pump_fullres()
        self.assertEqual(self.node.user_text_area.value, "Existing node annotation")
        self.assertEqual(self.node.color, (0.2, 0.3, 0.4))

        self.hook._FULLRES.unlink()
        self.hook._pump_fullres()

        self.assertEqual(self.node.label, "GenPulse")
        self.assertEqual(self.node.color, (0.2, 0.3, 0.4))
        self.assertEqual(self.node.user_text_area.value, "Existing node annotation")


if __name__ == "__main__":
    unittest.main()
