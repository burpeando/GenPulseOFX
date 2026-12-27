# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import json
import os
import runpy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SNIPPET = Path(__file__).resolve().parents[1] / "resources" / "natron_initgui_snippet.py"


class _Signal:
    def connect(self, callback) -> None:
        self.callback = callback


class _Timer:
    def __init__(self) -> None:
        self.timeout = _Signal()

    def start(self, _interval: int) -> None:
        pass


class _ViewerNode:
    def getPluginID(self) -> str:
        return "net.sf.openfx.Viewer"

    def getScriptName(self) -> str:
        return "Viewer1"

    def getChildren(self) -> list:
        return []


class _Viewer:
    def __init__(self) -> None:
        self.render_count = 0
        self.proxy = False

    def getCurrentFrame(self) -> int:
        return 1001

    def renderCurrentFrame(self, _blocking: bool) -> None:
        self.render_count += 1

    def isProxyModeEnabled(self) -> bool:
        return self.proxy

    def setProxyModeEnabled(self, enabled: bool) -> None:
        self.proxy = enabled

    def seek(self, _frame: int) -> None:
        pass


class _GuiApp:
    def __init__(self, viewer: _Viewer, reader=None) -> None:
        self.viewer = viewer
        self.viewer_node = _ViewerNode()
        self.reader = reader

    def getActiveViewer(self) -> _Viewer:
        return self.viewer

    def getViewer(self, _name: str) -> _Viewer:
        return self.viewer

    def getChildren(self) -> list:
        return [self.viewer_node]

    def createReader(self, _path: str):
        return self.reader

    def getProjectPath(self) -> str:
        return ""

    def getProjectParam(self, _name: str):
        return None


class _Natron:
    def __init__(self, app: _GuiApp) -> None:
        self.app = app

    def getGuiInstance(self, _index: int) -> _GuiApp:
        return self.app


class _ChoiceParam:
    def __init__(self, options=None) -> None:
        self.value = 0
        self.options = options or ["sRGB", "Linear Rec.709 (sRGB)", "ACEScg"]

    def getOptions(self) -> list[str]:
        return self.options

    def set(self, value: str) -> None:
        self.value = value


class _ReadNode:
    def __init__(self, options=None) -> None:
        self.param = _ChoiceParam(options)

    def getParam(self, _name: str) -> _ChoiceParam:
        return self.param


def _request(hook, base, owner, request_id, **fields):
    data = {"host_id": hook["_HOST_ID"], "owner": owner, "request_id": request_id, **fields}
    path = base.with_name(base.stem + "_" + owner + "_" + request_id + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path, data


class NatronHookTests(unittest.TestCase):
    def test_interleaved_read_acknowledgements_are_owned_and_deduplicated(self) -> None:
        class App(_GuiApp):
            def __init__(self):
                super().__init__(_Viewer(), _ReadNode(["ACEScg"]))
                self.paths = []

            def createReader(self, path):
                self.paths.append(path)
                if path == "bad.exr":
                    raise RuntimeError("reader failed")
                return self.reader

        with tempfile.TemporaryDirectory() as temp_dir:
            app = App()
            gui = types.ModuleType("NatronGui")
            gui.natron = _Natron(app)
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}), \
                    patch.dict(sys.modules, {"NatronGui": gui}):
                hook = runpy.run_path(str(SNIPPET))
                first, first_data = _request(hook, hook["_QUEUE"], "a", "1",
                                             path="good.exr", read_color_space="ACEScg")
                second, second_data = _request(hook, hook["_QUEUE"], "b", "2",
                                               path="bad.exr", read_color_space="ACEScg")
                hook["_genpulse_poll_pending_read"]()
                hook["_genpulse_poll_pending_read"]()
                ack1 = json.loads(hook["_ack_path"]("read", first_data).read_text())
                ack2 = json.loads(hook["_ack_path"]("read", second_data).read_text())
                self.assertEqual((ack1["owner"], ack1["request_id"], ack1["status"]), ("a", "1", "ok"))
                self.assertEqual((ack2["owner"], ack2["request_id"], ack2["status"]), ("b", "2", "error"))
                self.assertIn("reader failed", ack2["message"])
                self.assertFalse(hook["_ERROR"].exists())
                first.write_text(json.dumps(first_data), encoding="utf-8")
                second.write_text(json.dumps(second_data), encoding="utf-8")
                hook["_genpulse_poll_pending_read"]()
                hook["_genpulse_poll_pending_read"]()
                self.assertEqual(app.paths, ["good.exr", "bad.exr"])
                self.assertFalse(first.exists())
                self.assertFalse(second.exists())

    def test_read_rejects_stale_mismatched_and_cross_host_envelopes(self) -> None:
        class App(_GuiApp):
            def __init__(self):
                super().__init__(_Viewer(), _ReadNode(["ACEScg"]))
                self.paths = []

            def createReader(self, path):
                self.paths.append(path)
                return self.reader

        with tempfile.TemporaryDirectory() as temp_dir:
            app = App()
            gui = types.ModuleType("NatronGui")
            gui.natron = _Natron(app)
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}), \
                    patch.dict(sys.modules, {"NatronGui": gui}):
                hook = runpy.run_path(str(SNIPPET))
                stale, stale_data = _request(hook, hook["_QUEUE"], "a", "1", path="stale.exr")
                os.utime(stale, (hook["_STARTED"] - 30, hook["_STARTED"] - 30))
                wrong, wrong_data = _request(hook, hook["_QUEUE"], "b", "2", path="wrong.exr")
                wrong_data["host_id"] = "another-host"
                wrong.write_text(json.dumps(wrong_data), encoding="utf-8")
                mismatch, mismatch_data = _request(hook, hook["_QUEUE"], "c", "3", path="mismatch.exr")
                mismatch_data["owner"] = "d"
                mismatch.write_text(json.dumps(mismatch_data), encoding="utf-8")
                for _ in range(3):
                    hook["_genpulse_poll_pending_read"]()
                self.assertEqual(app.paths, [])
                for path in (stale, wrong, mismatch):
                    self.assertFalse(path.exists())
                self.assertFalse(hook["_ack_path"]("read", stale_data).exists())
                self.assertFalse(hook["_ack_path"]("read", mismatch_data).exists())

    def test_interrupted_read_request_is_not_replayed(self) -> None:
        class App(_GuiApp):
            def __init__(self):
                super().__init__(_Viewer(), _ReadNode(["ACEScg"]))
                self.paths = []

            def createReader(self, path):
                self.paths.append(path)
                return self.reader

        with tempfile.TemporaryDirectory() as temp_dir:
            app = App()
            gui = types.ModuleType("NatronGui")
            gui.natron = _Natron(app)
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}), \
                    patch.dict(sys.modules, {"NatronGui": gui}):
                hook = runpy.run_path(str(SNIPPET))
                request, data = _request(hook, hook["_QUEUE"], "a", "1",
                                         path="result.exr", read_color_space="ACEScg")
                hook["_ack"]("read", data, "processing")
                hook["_STATUS_MESSAGES"]["read_uncertain"] = "Customized Read warning"
                hook["_genpulse_poll_pending_read"]()
                ack = json.loads(hook["_ack_path"]("read", data).read_text())

            self.assertEqual(app.paths, [])
            self.assertFalse(request.exists())
            self.assertEqual(ack["status"], "error")
            self.assertEqual(ack["message"], "Customized Read warning")
            self.assertEqual(ack["message_code"], "natron.read_uncertain")

    def test_project_requests_acknowledge_owner_and_do_not_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            app = _GuiApp(_Viewer())
            app.getProjectPath = lambda: "shot.ntp"
            gui = types.ModuleType("NatronGui")
            gui.natron = _Natron(app)
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}), \
                    patch.dict(sys.modules, {"NatronGui": gui}):
                hook = runpy.run_path(str(SNIPPET))
                one, data1 = _request(hook, hook["_PROJECT_REQUEST"], "a", "1")
                two, data2 = _request(hook, hook["_PROJECT_REQUEST"], "b", "2")
                foreign, foreign_data = _request(hook, hook["_PROJECT_REQUEST"], "c", "3")
                foreign_data["host_id"] = "another-host"
                foreign.write_text(json.dumps(foreign_data), encoding="utf-8")
                hook["_genpulse_poll_pending_read"]()
                self.assertFalse(one.exists())
                self.assertFalse(two.exists())
                self.assertFalse(foreign.exists())
                self.assertFalse(hook["_ack_path"]("project", foreign_data).exists())
                for data in (data1, data2):
                    ack = json.loads(hook["_ack_path"]("project", data).read_text())
                    self.assertEqual((ack["owner"], ack["request_id"], ack["message"]),
                                     (data["owner"], data["request_id"], "shot.ntp"))
                project = json.loads(hook["_PROJECT"].read_text())
                self.assertEqual((project["host_id"], project["path"]), (hook["_HOST_ID"], "shot.ntp"))
                one.write_text(json.dumps(data1), encoding="utf-8")
                app.getProjectPath = lambda: "new.ntp"
                hook["_genpulse_poll_pending_read"]()
                ack = json.loads(hook["_ack_path"]("project", data1).read_text())
                self.assertEqual(ack["message"], "shot.ntp")

    def test_capture_requests_validate_ownership_and_report_scoped_errors(self) -> None:
        class Button:
            def __init__(self):
                self.count = 0

            def trigger(self):
                self.count += 1

        class Node:
            def __init__(self):
                self.button = Button()

            def getParam(self, name):
                return self.button if name == "captureSlice" else None

        with tempfile.TemporaryDirectory() as temp_dir:
            app = _GuiApp(_Viewer())
            node = Node()
            app.getNode = lambda name: node if name == "wanted" else None
            gui = types.ModuleType("NatronGui")
            gui.natron = _Natron(app)
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}), \
                    patch.dict(sys.modules, {"NatronGui": gui}):
                hook = runpy.run_path(str(SNIPPET))
                token = (hook["_STARTED"] + 1) * 1000
                wrong, data = _request(hook, hook["_SLICE_BASE"], "a", "1",
                                       active=1, script_name="wanted", token=token)
                data["host_id"] = "wrong-host"
                wrong.write_text(json.dumps(data), encoding="utf-8")
                hook["_pump_slices"](app)
                self.assertEqual(node.button.count, 0)
                self.assertFalse(wrong.exists())
                good, data = _request(hook, hook["_SLICE_BASE"], "b", "2",
                                      active=1, script_name="wanted", token=token)
                hook["_pump_slices"](app)
                self.assertEqual(node.button.count, 1)
                self.assertEqual(json.loads(hook["_ack_path"]("slice", data).read_text())["status"],
                                 "triggered")
                good.unlink()
                hook["_pump_slices"](app)
                good.write_text(json.dumps(data), encoding="utf-8")
                hook["_pump_slices"](app)
                self.assertEqual(node.button.count, 1)
                self.assertFalse(good.exists())
                bad, data = _request(hook, hook["_FULLRES_BASE"], "c", "3",
                                     active=1, script_name="missing", token=token,
                                     first=1, last=1, cursor=1)
                hook["_pump_fullres"]()
                ack = json.loads(hook["_ack_path"]("fullres", data).read_text())
                self.assertEqual((ack["owner"], ack["request_id"], ack["status"]), ("c", "3", "error"))
                self.assertIn("node not found", ack["message"])
                self.assertFalse(bad.exists())
                self.assertFalse(hook["_ERROR"].exists())
                bad.write_text(json.dumps(data), encoding="utf-8")
                hook["_pump_fullres"]()
                self.assertFalse(bad.exists())
                self.assertEqual(json.loads(hook["_ack_path"]("fullres", data).read_text())["status"],
                                 "error")

    def test_stale_capture_and_malformed_requests_do_not_block_later_requests(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            app = _GuiApp(_Viewer())
            gui = types.ModuleType("NatronGui")
            gui.natron = _Natron(app)
            with patch.dict(os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}), \
                    patch.dict(sys.modules, {"NatronGui": gui}):
                hook = runpy.run_path(str(SNIPPET))
                stale, data = _request(hook, hook["_FULLRES_BASE"], "a", "1",
                                       active=1, script_name="missing", token=1,
                                       first=1, last=1, cursor=1)
                bad, _ = _request(hook, hook["_FULLRES_BASE"], "b", "2")
                bad.write_text("{", encoding="utf-8")
                hook["_pump_fullres"]()
                hook["_pump_fullres"]()
                self.assertFalse(stale.exists())
                self.assertFalse(bad.exists())
                self.assertFalse(hook["_ack_path"]("fullres", data).exists())
                self.assertFalse(hook["_ERROR"].exists())

    def test_host_files_include_process_creation_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
        ):
            hook = runpy.run_path(str(SNIPPET))
            identity = hook["_HOST_ID"]
            self.assertTrue(identity.startswith(str(os.getpid())))
            if os.name == "nt":
                self.assertRegex(identity, r"^\d+_\d+$")
                self.assertGreater(int(identity.split("_")[1]), 0)
            self.assertEqual(hook["_PROJECT"].name, "host_project_" + identity + ".json")

    def test_project_identity_includes_project_name(self) -> None:
        class Param:
            def __init__(self, value):
                self.value = value

            def getValue(self):
                return self.value

        class App:
            def getProjectParam(self, name):
                return {"projectPath": Param("D:\\shots"), "projectName": Param("shot.ntp")}.get(name)

        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
        ):
            hook = runpy.run_path(str(SNIPPET))
            self.assertEqual(hook["_project_path"](App()), str(Path("D:\\shots") / "shot.ntp"))

    def test_pre_gui_timer_failure_is_quiet_and_stale_error_clears(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "GenPulse"
            root.mkdir()
            natron_gui = types.ModuleType("NatronGui")
            natron_gui.natron = _Natron(_GuiApp(_Viewer()))
            missing_qt = {
                name: None
                for name in (
                    "PySide", "PySide.QtCore", "PySide2", "PySide2.QtCore",
                    "PySide6", "PySide6.QtCore",
                )
            }
            pyside = types.ModuleType("PySide2")
            pyside.__path__ = []
            qt_core = types.ModuleType("PySide2.QtCore")
            qt_core.QTimer = _Timer
            env = {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
            with patch.dict(os.environ, env), patch.dict(
                sys.modules, {"NatronGui": natron_gui, **missing_qt}
            ):
                hook = runpy.run_path(str(SNIPPET))
                error_file = hook["_ERROR"]
                self.assertFalse(error_file.exists())
                hook["_note_error"]("Qt timer unavailable", hook["_QT_TIMER_ERROR_CODE"])
                with patch.dict(
                    sys.modules, {"PySide2": pyside, "PySide2.QtCore": qt_core}
                ):
                    hook["createInstance"](natron_gui.natron.getGuiInstance(0), None)

            self.assertFalse(error_file.exists())

    def test_timer_error_cleanup_uses_code_not_message(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
        ):
            hook = runpy.run_path(str(SNIPPET))
            error_file = hook["_ERROR"]
            error_file.parent.mkdir(parents=True, exist_ok=True)
            hook["_note_error"]("Customized timer error", hook["_QT_TIMER_ERROR_CODE"])
            hook["_clear_timer_error"]()
            self.assertFalse(error_file.exists())
            hook["_note_error"]("Customized timer error", "natron.other_error")
            hook["_clear_timer_error"]()
            self.assertTrue(error_file.exists())

    def test_configured_color_space_alias_selects_exact_host_option(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "GenPulse"
            root.mkdir()
            (root / "config.json").write_text(
                json.dumps({
                    "color_space_aliases": {
                        "sRGB": ["sRGB", "Output - sRGB", "Output/Output - sRGB"]
                    }
                }),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
            ):
                hook = runpy.run_path(str(SNIPPET))
                reader = _ReadNode(["Output/Output - sRGB", "ACEScg"])
                status = hook["_set_read_colorspace"](reader, "sRGB")

            self.assertEqual(reader.param.value, "Output/Output - sRGB")
            self.assertEqual(status, "")

    def test_unknown_color_space_reports_default_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
        ):
            hook = runpy.run_path(str(SNIPPET))
        reader = _ReadNode(["ACEScg"])

        status = hook["_set_read_colorspace"](reader, "Comfy Display XYZ")

        self.assertEqual(reader.param.value, 0)
        self.assertIn("Comfy Display XYZ", status)
        self.assertIn("keeping Natron's default", status)

    def test_missing_color_space_reports_default_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
        ):
            hook = runpy.run_path(str(SNIPPET))
        reader = _ReadNode()

        status = hook["_set_read_colorspace"](reader, "")

        self.assertEqual(reader.param.value, 0)
        self.assertIn("could not be identified", status)
        self.assertIn("keeping Natron's default", status)

    def test_pending_read_preserves_color_fallback_for_node_status(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            app = _GuiApp(_Viewer(), _ReadNode(["ACEScg"]))
            root = Path(temp_dir) / "GenPulse"
            root.mkdir()
            natron_gui = types.ModuleType("NatronGui")
            natron_gui.natron = _Natron(app)
            pyside = types.ModuleType("PySide2")
            pyside.__path__ = []
            qt_core = types.ModuleType("PySide2.QtCore")
            qt_core.QTimer = _Timer
            modules = {
                "NatronGui": natron_gui,
                "PySide2": pyside,
                "PySide2.QtCore": qt_core,
            }
            with patch.dict(
                os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
            ), patch.dict(sys.modules, modules):
                hook = runpy.run_path(str(SNIPPET))
                queue = hook["_QUEUE"].with_name(hook["_QUEUE"].stem + "_test.json")
                queue.write_text(
                    json.dumps({"path": "result.exr", "read_color_space": "Comfy Display XYZ"}),
                    encoding="utf-8",
                )
                hook["_genpulse_poll_pending_read"]()

            error_file = hook["_ERROR"]
            self.assertIn("Comfy Display XYZ", error_file.read_text(encoding="utf-8"))
            self.assertIn("keeping Natron's default", error_file.read_text(encoding="utf-8"))

    def test_slice_request_triggers_only_the_named_node(self) -> None:
        class _Button:
            def __init__(self) -> None:
                self.triggers = 0

            def trigger(self) -> None:
                self.triggers += 1

        class _SliceNode:
            def __init__(self, name: str) -> None:
                self.name = name
                self.button = _Button()

            def getScriptName(self) -> str:
                return self.name

            def getPluginID(self) -> str:
                return "studio.burp.genpulse.GenPulseNode"

            def getChildren(self) -> list:
                return []

            def getParam(self, name: str):
                return self.button if name == "captureSlice" else None

        class _SliceApp(_GuiApp):
            def __init__(self, nodes) -> None:
                super().__init__(_Viewer())
                self.nodes = {node.name: node for node in nodes}

            def getNode(self, name: str):
                return self.nodes.get(name)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "GenPulse"
            root.mkdir()
            wanted, other = _SliceNode("GenPulse2"), _SliceNode("GenPulse1")
            app = _SliceApp([other, wanted])
            natron_gui = types.ModuleType("NatronGui")
            natron_gui.natron = _Natron(app)
            with patch.dict(
                os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
            ), patch.dict(sys.modules, {"NatronGui": natron_gui}):
                hook = runpy.run_path(str(SNIPPET))
                base = hook["_SLICE"]
                slice_file = base.with_name(base.stem + "_a.json")
                other_file = base.with_name(base.stem + "_b.json")
                token = (hook["_STARTED"] + 1.0) * 1000.0
                slice_file.write_text(
                    json.dumps({"active": 1, "script_name": "GenPulse2", "token": token}),
                    encoding="utf-8",
                )
                other_file.write_text(
                    json.dumps({"active": 1, "script_name": "GenPulse1", "token": token}),
                    encoding="utf-8",
                )
                hook["_pump_slices"](app)
                hook["_pump_slices"](app)
                self.assertEqual((wanted.button.triggers, other.button.triggers), (2, 0))
                slice_file.unlink()
                hook["_pump_slices"](app)
                self.assertEqual((wanted.button.triggers, other.button.triggers), (2, 1))
                other_file.write_text(
                    json.dumps({"active": 1, "script_name": "GenPulse1", "token": 1}),
                    encoding="utf-8",
                )
                hook["_pump_slices"](app)

            self.assertEqual(wanted.button.triggers, 2)
            self.assertFalse(other_file.exists())

    def test_missing_node_lookup_does_not_render_another_viewer(self) -> None:
        class OtherNode(_ViewerNode):
            def getPluginID(self) -> str:
                return "studio.burp.genpulse.GenPulseNode"

            def getScriptName(self) -> str:
                return "GenPulse2"

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "GenPulse"
            root.mkdir()
            viewer = _Viewer()
            app = _GuiApp(viewer)
            app.getChildren = lambda: [app.viewer_node, OtherNode()]

            natron_gui = types.ModuleType("NatronGui")
            natron_gui.natron = _Natron(app)
            pyside = types.ModuleType("PySide2")
            pyside.__path__ = []
            qt_core = types.ModuleType("PySide2.QtCore")
            qt_core.QTimer = _Timer
            modules = {
                "NatronGui": natron_gui,
                "PySide2": pyside,
                "PySide2.QtCore": qt_core,
            }
            with patch.dict(
                os.environ, {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
            ), patch.dict(sys.modules, modules):
                hook = runpy.run_path(str(SNIPPET))
                hook["_FULLRES"].write_text(
                    json.dumps({
                        "active": 1, "script_name": "GenPulse1",
                        "first": 1001, "last": 1001, "cursor": 1001, "token": 42,
                    }),
                    encoding="utf-8",
                )
                error_file = hook["_ERROR"]
                error_file.write_text("stale node lookup error", encoding="utf-8")
                hook["_pump_fullres"]()
                read_node = _ReadNode()
                hook["_set_read_colorspace"](read_node, "ACEScg")

            self.assertEqual(viewer.render_count, 0)
            self.assertEqual(read_node.param.value, "ACEScg")
            self.assertFalse((root / "pending_fullres_zoom.json").exists())
            self.assertIn("fullres node not found: GenPulse1", error_file.read_text(encoding="utf-8"))

    def test_running_hosts_only_consume_their_own_read_requests(self) -> None:
        class RecordingApp(_GuiApp):
            def __init__(self) -> None:
                super().__init__(_Viewer(), _ReadNode(["ACEScg"]))
                self.paths = []

            def createReader(self, path: str):
                self.paths.append(path)
                return self.reader

        with tempfile.TemporaryDirectory() as temp_dir:
            apps = [RecordingApp(), RecordingApp()]
            hooks = []
            env = {"LOCALAPPDATA": temp_dir, "GENPULSE_CONFIG": ""}
            for pid, app in zip((101, 202), apps):
                natron_gui = types.ModuleType("NatronGui")
                natron_gui.natron = _Natron(app)
                with patch.dict(os.environ, env), patch.dict(
                    sys.modules, {"NatronGui": natron_gui}
                ), patch("os.getpid", return_value=pid):
                    hooks.append(runpy.run_path(str(SNIPPET)))

            queue = hooks[1]["_QUEUE"].with_name(hooks[1]["_QUEUE"].stem + "_test.json")
            queue.parent.mkdir(parents=True, exist_ok=True)
            queue.write_text(
                json.dumps({"path": "second.exr", "read_color_space": "ACEScg"}),
                encoding="utf-8",
            )
            hooks[0]["_genpulse_poll_pending_read"]()
            self.assertTrue(queue.exists())
            self.assertEqual(apps[0].paths, [])
            hooks[1]["_genpulse_poll_pending_read"]()
            self.assertEqual(apps[1].paths, ["second.exr"])
            self.assertFalse(queue.exists())

            first = hooks[1]["_QUEUE"].with_name(hooks[1]["_QUEUE"].stem + "_a.json")
            second = hooks[1]["_QUEUE"].with_name(hooks[1]["_QUEUE"].stem + "_b.json")
            for path, name in ((first, "one.exr"), (second, "two.exr")):
                path.write_text(
                    json.dumps({"path": name, "read_color_space": "ACEScg"}),
                    encoding="utf-8",
                )
            hooks[1]["_genpulse_poll_pending_read"]()
            hooks[1]["_genpulse_poll_pending_read"]()
            self.assertEqual(apps[1].paths, ["second.exr", "one.exr", "two.exr"])


if __name__ == "__main__":
    unittest.main()
