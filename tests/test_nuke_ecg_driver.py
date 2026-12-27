# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class Knob:
    def __init__(self, value=None):
        self.current = value

    def value(self):
        return self.current

    def setValue(self, value):
        self.current = value

    def execute(self):
        raise AssertionError("Animation must not execute a Nuke knob")


class Node:
    def __init__(self):
        self.params = {
            "genPulseEcgBusy": Knob(False),
            "genPulseEcgTick": Knob(),
            "genPulseEcgFrame": Knob(json.dumps({"generation": 1, "frames": ["new frame"]})),
            "genPulseNukeReadAck": Knob(""),
            "pulse": Knob("old frame"),
        }

    def Class(self):
        return "OFXstudio.burp.genpulse.GenPulseNode_v0"

    def knobs(self):
        return self.params

    def __getitem__(self, key):
        return self.params[key]


class NukeEcgDriverTests(unittest.TestCase):
    def setUp(self):
        self.nuke = types.ModuleType("nuke")
        self.nuke.GUI = False
        self.nuke.executing = Mock(return_value=False)
        self.nuke.allNodes = Mock(return_value=[])
        for name in ("addKnobChanged", "removeKnobChanged", "addOnDestroy", "removeOnDestroy",
                     "addOnCreate", "removeOnCreate"):
            setattr(self.nuke, name, Mock())
        self.app = types.SimpleNamespace()
        self.timer = Mock()
        self.timer.isActive.return_value = False
        self.timer.start.side_effect = lambda: setattr(self.timer.isActive, "return_value", True)
        self.timer.stop.side_effect = lambda: setattr(self.timer.isActive, "return_value", False)
        self.slice_timer = Mock()
        self.slice_timer.isActive.return_value = False
        self.slice_timer.start.side_effect = lambda: setattr(self.slice_timer.isActive, "return_value", True)
        self.slice_timer.stop.side_effect = lambda: setattr(self.slice_timer.isActive, "return_value", False)
        self.timer_calls = 0

        def create_timer(*_args):
            self.timer_calls += 1
            return self.timer if self.timer_calls % 2 else self.slice_timer

        self.pyside = types.ModuleType("PySide6")
        self.pyside.QtCore = types.SimpleNamespace(
            QCoreApplication=types.SimpleNamespace(instance=lambda: self.app),
            QTimer=Mock(side_effect=create_timer),
        )
        self.pyside.QtWidgets = types.SimpleNamespace(
            QApplication=types.SimpleNamespace(activeModalWidget=Mock(return_value=None)),
        )
        hook = Path(__file__).resolve().parents[1] / "resources" / "genpulse_nuke.py"
        spec = importlib.util.spec_from_file_location("genpulse_nuke_test", hook)
        self.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"nuke": self.nuke, "PySide6": self.pyside}):
            spec.loader.exec_module(self.module)
        self.module.start()
        self.nuke.GUI = True
        self.nuke.allNodes.reset_mock()
        self.timer.reset_mock()

    def change(self, node, name):
        self.nuke.thisNode = lambda: node
        knob = node.params[name]
        self.nuke.thisKnob = lambda: types.SimpleNamespace(name=lambda: name, value=knob.value)
        self.module._knob_changed()

    def queue(self, node, frames=None, generation=1):
        if frames is not None:
            node.params["genPulseEcgFrame"].setValue(json.dumps({
                "generation": generation, "frames": frames,
            }))
        self.change(node, "genPulseEcgFrame")

    def destroy(self, node):
        self.nuke.thisNode = lambda: node
        self.module._node_destroyed()

    def slice_node(self):
        node = Node()
        node.fullName = lambda: "Group.GenPulse1"
        node.params.update({
            "genPulseNukeSliceReady": Knob(False),
            "genPulseNukeSliceRequest": Knob(""),
            "genPulseNukeSliceAck": Knob(""),
            "captureSlice": Mock(),
        })
        self.nuke.toNode = Mock(return_value=node)
        return node

    def test_existing_node_announces_slice_capability_when_hook_starts(self):
        node = self.slice_node()
        self.nuke.allNodes.return_value = [node]
        self.module.start()
        self.assertTrue(node.params["genPulseNukeSliceReady"].value())

    def test_new_node_announces_slice_capability_without_busy_notification(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        self.nuke.thisNode = lambda: node
        self.module._node_created()
        self.assertFalse(node.params["genPulseNukeSliceReady"].value())
        deferred.pop()()
        self.assertTrue(node.params["genPulseNukeSliceReady"].value())

    def test_deleted_node_is_not_initialized(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        self.nuke.thisNode = lambda: node
        self.module._node_created()
        self.destroy(node)
        deferred.pop()()
        self.assertFalse(node.params["genPulseNukeSliceReady"].value())

    def test_slice_capability_is_announced_during_user_callback(self):
        node = self.slice_node()
        node.params["genPulseEcgBusy"].setValue(True)
        self.change(node, "genPulseEcgBusy")
        self.assertTrue(node.params["genPulseNukeSliceReady"].value())
        self.assertIn(node, self.module._BUSY_NODES)

    def test_native_slice_request_is_detected_without_knob_changed(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        self.module._announce_slice_support(node)
        self.assertTrue(self.slice_timer.isActive())
        node.params["genPulseNukeSliceRequest"].setValue("job-1")
        self.module._watch_slices()
        self.module._watch_slices()
        self.assertEqual(len(deferred), 1)
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_called_once()
        node.params["genPulseNukeSliceRequest"].setValue("")
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_called_once()
        self.destroy(node)
        self.assertFalse(self.slice_timer.isActive())

    def test_failed_slice_is_not_retried_until_a_new_request(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        self.module._announce_slice_support(node)
        node.params["captureSlice"].execute.side_effect = RuntimeError("host error")
        node.params["genPulseNukeSliceRequest"].setValue("failed")
        self.module._watch_slices()
        with patch.object(self.module.traceback, "print_exc"):
            deferred.pop(0)()
        self.module._watch_slices()
        self.assertFalse(deferred)
        node.params["genPulseNukeSliceRequest"].setValue("new")
        self.module._watch_slices()
        self.assertEqual(len(deferred), 1)

    def test_native_request_replacement_rejects_stale_scheduled_slice(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        self.module._announce_slice_support(node)
        node.params["genPulseNukeSliceRequest"].setValue("old")
        self.module._watch_slices()
        node.params["genPulseNukeSliceRequest"].setValue("new")
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_not_called()
        self.module._watch_slices()
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_called_once()

    def test_slice_requests_continue_until_native_export_clears_request(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        node.params["genPulseNukeSliceRequest"].setValue("job-1")
        self.change(node, "genPulseNukeSliceRequest")
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_called_once()
        self.assertEqual(json.loads(node.params["genPulseNukeSliceAck"].value())["status"], "running")
        node.params["genPulseNukeSliceRequest"].setValue("")
        self.change(node, "genPulseNukeSliceRequest")
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_called_once()
        self.assertFalse(deferred)

    def test_slice_waits_for_render_dialog_and_genpulse_callback(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        node.params["genPulseNukeSliceRequest"].setValue("job-1")
        self.change(node, "genPulseNukeSliceRequest")
        for executing, modal, busy in ((True, None, False), (False, object(), False),
                                      (False, None, True)):
            self.nuke.executing.return_value = executing
            self.pyside.QtWidgets.QApplication.activeModalWidget.return_value = modal
            if busy:
                self.module._BUSY_NODES.add(node)
            deferred.pop(0)()
            node.params["captureSlice"].execute.assert_not_called()
            self.assertEqual(json.loads(node.params["genPulseNukeSliceAck"].value())["status"], "paused")
        self.module._BUSY_NODES.clear()
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_called_once()

    def test_old_slice_callback_cannot_advance_replacement_or_deleted_node(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        for request in ("old", "new"):
            node.params["genPulseNukeSliceRequest"].setValue(request)
            self.change(node, "genPulseNukeSliceRequest")
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_not_called()
        self.destroy(node)
        deferred.pop(0)()
        node.params["captureSlice"].execute.assert_not_called()

    def test_completion_during_slice_does_not_schedule_another(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)

        def finish():
            node.params["genPulseNukeSliceRequest"].setValue("")
            self.change(node, "genPulseNukeSliceRequest")

        node.params["captureSlice"].execute.side_effect = finish
        node.params["genPulseNukeSliceRequest"].setValue("job-1")
        self.change(node, "genPulseNukeSliceRequest")
        deferred.pop(0)()
        self.assertFalse(deferred)
        self.assertNotIn(node, self.module._SLICES)

    def test_stale_slice_error_does_not_discard_new_request(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)

        def replace_and_fail():
            node.params["genPulseNukeSliceRequest"].setValue("new")
            self.change(node, "genPulseNukeSliceRequest")
            raise RuntimeError("old job failed")

        node.params["captureSlice"].execute.side_effect = replace_and_fail
        node.params["genPulseNukeSliceRequest"].setValue("old")
        self.change(node, "genPulseNukeSliceRequest")
        with patch.object(self.module.traceback, "print_exc"):
            deferred.pop(0)()
        self.assertEqual(self.module._SLICES[node], "new")
        self.assertEqual(node.params["genPulseNukeSliceAck"].value(), "")
        self.assertEqual(len(deferred), 1)

    def test_slice_failure_is_reported_for_the_matching_request(self):
        node = self.slice_node()
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        node.params["captureSlice"].execute.side_effect = RuntimeError("host error")
        node.params["genPulseNukeSliceRequest"].setValue("job-1")
        self.change(node, "genPulseNukeSliceRequest")
        with patch.object(self.module.traceback, "print_exc") as report:
            deferred.pop(0)()
        report.assert_called_once()
        self.assertEqual(json.loads(node.params["genPulseNukeSliceAck"].value()), {
            "id": "job-1", "status": "error", "message": "host error",
        })
        self.assertNotIn(node, self.module._SLICES)
        self.assertFalse(self.module._SLICE_RUNNING)

    def test_idle_startup_has_no_running_animation_timer(self):
        self.assertFalse(self.timer.isActive())
        self.timer.start.assert_not_called()
        self.module._on_timeout()
        self.nuke.allNodes.assert_not_called()
        self.assertEqual(self.module._ANIMATIONS, {})

    def test_snapshot_starts_playback_and_final_frame_stops_it(self):
        node = Node()
        del node.params["genPulseEcgTick"]
        node.params["savedTo"] = Knob(r"C:\test\result")
        with patch.object(self.module.time, "monotonic", side_effect=[10, 10, 10.06, 10.11]):
            self.queue(node, ["first", "middle", "last"])
            self.assertTrue(self.timer.isActive())
            for expected in ("first", "middle", "last"):
                self.module._on_timeout()
                self.assertEqual(node.params["pulse"].value(), self.module._pulse_label(expected))
        self.assertFalse(self.timer.isActive())
        self.assertEqual(self.module._ANIMATIONS, {})
        self.nuke.allNodes.assert_not_called()
        self.assertEqual(node.params["savedTo"].value(), r"C:\test\result")

    def test_new_snapshot_restarts_an_idle_timer(self):
        node = Node()
        self.queue(node)
        self.module._tick()
        self.assertFalse(self.timer.isActive())
        self.queue(node, ["next"], generation=2)
        self.assertTrue(self.timer.isActive())
        self.module._tick()
        self.assertEqual(node.params["pulse"].value(), self.module._pulse_label("next"))
        self.assertFalse(self.timer.isActive())
        self.assertEqual(self.timer.start.call_count, 2)

    def test_timer_runs_until_all_active_nodes_finish(self):
        first, second = Node(), Node()
        with patch.object(self.module.time, "monotonic", return_value=10):
            self.queue(first, ["short"])
            self.queue(second, ["first", "last"])
            self.module._tick()
        self.assertNotIn(first, self.module._ANIMATIONS)
        self.assertIn(second, self.module._ANIMATIONS)
        self.assertTrue(self.timer.isActive())
        with patch.object(self.module.time, "monotonic", return_value=10.06):
            self.module._tick()
        self.assertFalse(self.timer.isActive())
        self.assertEqual(self.timer.start.call_count, 1)

    def test_unchanged_static_snapshot_does_not_start_timer(self):
        node = Node()
        node.params["pulse"].setValue(self.module._pulse_label("new frame"))
        self.queue(node)
        self.timer.start.assert_not_called()
        self.assertEqual(self.module._ANIMATIONS, {})

    def test_busy_node_without_animation_pauses_playback_and_resumes(self):
        first, second = Node(), Node()
        self.queue(first)
        second.params["genPulseEcgBusy"].setValue(True)
        self.change(second, "genPulseEcgBusy")
        self.module._tick()
        self.assertEqual(first.params["pulse"].value(), "old frame")
        second.params["genPulseEcgBusy"].setValue(False)
        self.change(second, "genPulseEcgBusy")
        self.module._tick()
        self.assertEqual(first.params["pulse"].value(), self.module._pulse_label("new frame"))
        self.assertFalse(self.timer.isActive())

    def test_native_operation_and_modal_dialog_pause_without_touching_nodes(self):
        node = Node()
        self.queue(node)
        node.knobs = Mock(side_effect=AssertionError("Host is busy"))
        for executing, modal in ((True, None), (False, object())):
            with self.subTest(executing=executing, modal=modal):
                self.nuke.executing.return_value = executing
                self.pyside.QtWidgets.QApplication.activeModalWidget.return_value = modal
                self.module._tick()
                node.knobs.assert_not_called()
        self.assertTrue(self.timer.isActive())

    def test_terminal_mode_never_calls_gui_only_modal_api(self):
        self.nuke.GUI = False
        self.queue(Node())
        self.module._tick()
        self.pyside.QtWidgets.QApplication.activeModalWidget.assert_not_called()

    def test_nested_event_processing_does_not_reenter_the_driver(self):
        node = Node()
        self.queue(node)
        original_set_value = node.params["pulse"].setValue

        def reenter(value):
            self.module._tick()
            original_set_value(value)

        node.params["pulse"].setValue = reenter
        self.module._tick()
        self.assertEqual(node.params["pulse"].value(), self.module._pulse_label("new frame"))
        self.assertFalse(self.module._TICK_RUNNING)
        self.assertFalse(self.timer.isActive())

    def test_duplicate_notification_does_not_restart_and_new_snapshot_replaces_old(self):
        node = Node()
        with patch.object(self.module.time, "monotonic", return_value=10):
            self.queue(node, ["first", "last"])
        cached = self.module._ANIMATIONS[node]
        self.queue(node)
        self.assertIs(self.module._ANIMATIONS[node], cached)
        with patch.object(self.module.time, "monotonic", return_value=11):
            self.queue(node, ["replacement", "end"], generation=2)
            self.module._tick()
        self.assertEqual(node.params["pulse"].value(), self.module._pulse_label("replacement"))
        self.assertEqual(self.timer.start.call_count, 1)

    def test_snapshot_received_during_final_frame_is_not_discarded(self):
        node = Node()
        self.queue(node)
        original_set_value = node.params["pulse"].setValue

        def replace(value):
            original_set_value(value)
            self.queue(node, ["replacement", "end"], generation=2)

        node.params["pulse"].setValue = replace
        self.module._tick()
        self.assertIn(node, self.module._ANIMATIONS)
        self.assertTrue(self.timer.isActive())

    def test_deleting_nodes_cleans_active_and_busy_references(self):
        first, second = Node(), Node()
        self.queue(first)
        second.params["genPulseEcgBusy"].setValue(True)
        self.change(second, "genPulseEcgBusy")
        self.destroy(second)
        self.assertEqual(self.module._BUSY_NODES, set())
        self.destroy(first)
        self.assertEqual(self.module._ANIMATIONS, {})
        self.assertFalse(self.timer.isActive())

    def test_invalid_animation_stops_playback_and_reports_error(self):
        node = Node()
        for frames in ([], "not a frame list", [False]):
            with self.subTest(frames=frames):
                with patch.object(self.module.traceback, "print_exc") as report:
                    self.queue(node, frames)
                report.assert_called_once()
                self.assertFalse(self.timer.isActive())
                self.assertEqual(self.module._ANIMATIONS, {})

    def test_unrelated_nodes_are_never_inspected_or_changed(self):
        tracker = Node()
        tracker.Class = lambda: "Tracker4"
        tracker.knobs = Mock(side_effect=AssertionError("Unrelated node"))
        self.change(tracker, "genPulseEcgFrame")
        self.module._tick()
        tracker.knobs.assert_not_called()
        self.timer.start.assert_not_called()

    def test_timer_failure_is_reported_and_stopped(self):
        node = Node()
        self.queue(node)
        node.knobs = Mock(side_effect=RuntimeError("host error"))
        with patch.object(self.module.traceback, "print_exc") as report:
            self.module._on_timeout()
        report.assert_called_once()
        self.assertFalse(self.timer.isActive())
        self.assertFalse(self.module._TICK_RUNNING)
        self.assertEqual(self.module._ANIMATIONS, {})

    def test_restart_replaces_callbacks_and_initializes_existing_nodes(self):
        node = Node()
        node.params["pulse"].setValue(self.module._pulse_label("new frame"))
        old_timer, old_callback, old_destroy_callback = Mock(), Mock(), Mock()
        setattr(self.app, self.module._TIMER_ATTRIBUTE, old_timer)
        setattr(self.app, self.module._CALLBACK_ATTRIBUTE, old_callback)
        setattr(self.app, self.module._DESTROY_CALLBACK_ATTRIBUTE, old_destroy_callback)
        self.nuke.allNodes.return_value = [node]
        self.module.start()
        old_timer.stop.assert_called_once()
        old_timer.deleteLater.assert_called_once()
        self.nuke.removeKnobChanged.assert_called_once_with(old_callback)
        self.nuke.removeOnDestroy.assert_called_once_with(old_destroy_callback)
        self.nuke.addKnobChanged.assert_called_with(self.module._knob_changed)
        self.nuke.addOnDestroy.assert_called_with(self.module._node_destroyed)
        self.assertFalse(self.timer.isActive())
        self.timer.start.assert_not_called()
        self.nuke.allNodes.assert_called_once_with(recurseGroups=True)

    def test_windows_save_path_is_normalized_before_nuke_evaluates_it(self):
        node = Node()
        node.params["savedTo"] = Knob(r"\\server\share\test folder\result")
        with patch.object(self.module.os, "name", "nt"):
            self.change(node, "savedTo")
        self.assertEqual(node.params["savedTo"].value(), "//server/share/test folder/result")
        self.timer.start.assert_not_called()

    def test_project_range_button_uses_root_range_after_native_callback(self):
        node = Node()
        node.fullName = lambda: "Group.GenPulse1"
        node.params.update({
            "useProjectSequenceRange": Knob(),
            "sequenceFirst": Knob(0),
            "sequenceLast": Knob(0),
            "status": Knob(""),
        })
        self.nuke.root = lambda: {"first_frame": Knob(1001), "last_frame": Knob(1010)}
        self.nuke.toNode = Mock(return_value=node)
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)
        self.change(node, "useProjectSequenceRange")
        self.assertEqual(node["sequenceFirst"].value(), 0)
        deferred.pop()()
        self.assertEqual((node["sequenceFirst"].value(), node["sequenceLast"].value()), (1001, 1010))

    def test_project_range_does_not_modify_deleted_node(self):
        node = Node()
        self.nuke.toNode = Mock(return_value=None)
        self.module._apply_project_range(node, "deleted")
        self.nuke.toNode.assert_called_once_with("deleted")

    def test_save_request_inserts_read_with_saved_sequence_range_and_colorspace(self):
        node = Node()
        node.fullName = lambda: "Group.GenPulse1"
        node.params["status"] = Knob("")
        node.params["genPulseNukeReadRequest"] = Knob()
        self.nuke.toNode = Mock(return_value=node)
        file_knob = Mock()
        colorspace = Knob()
        colorspace.values = lambda: ["sRGB", "ACES - ACEScg"]
        read = {"file": file_knob, "colorspace": colorspace}
        read.update({name: Knob() for name in ("first", "last", "origfirst", "origlast")})
        self.nuke.nodes = types.SimpleNamespace(Read=Mock(return_value=read))
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append(callback)

        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            for frame in (1002, 1004):
                (path / ("plate.{:04d}.exr".format(frame))).touch()
            (path / "plate_other.9999.exr").touch()
            config = path / "config.json"
            config.write_text(json.dumps({"color_space_aliases": {"ACEScg": ["ACES - ACEScg"]}}))
            node.params["genPulseNukeReadRequest"].setValue(json.dumps({
                "id": "request", "path": str(path / "plate.%04d.exr"), "read_color_space": "ACEScg",
            }))
            with patch.dict(self.module.os.environ, {"GENPULSE_CONFIG": str(config)}):
                self.change(node, "genPulseNukeReadRequest")
                self.nuke.nodes.Read.assert_not_called()
                deferred.pop()()
            file_knob.fromUserText.assert_called_once_with(
                str(path / "plate.%04d.exr").replace("\\", "/") + " 1002-1004"
            )
        self.assertEqual([read[name].value() for name in ("first", "last", "origfirst", "origlast")],
                         [1002, 1004, 1002, 1004])
        self.assertEqual(colorspace.value(), "ACES - ACEScg")
        self.assertEqual(node.params["status"].value(), "Nuke Read inserted")
        self.assertEqual(json.loads(node.params["genPulseNukeReadAck"].value()), {
            "id": "request", "status": "ok", "message": "Nuke Read inserted",
        })

    def test_image_read_and_missing_colorspace_warning(self):
        node = Node()
        node.params["status"] = Knob("")
        self.nuke.toNode = Mock(return_value=node)
        file_knob = Mock()
        self.nuke.nodes = types.SimpleNamespace(Read=Mock(return_value={"file": file_knob}))
        with tempfile.TemporaryDirectory() as root:
            image = Path(root) / "still.png"
            image.touch()
            self.module._insert_read(node, "node", json.dumps({"id": "image-read", "path": str(image)}))
            file_knob.fromUserText.assert_called_once_with(str(image).replace("\\", "/"))
        self.assertIn("could not be identified", node.params["status"].value())
        self.assertEqual(json.loads(node.params["genPulseNukeReadAck"].value())["status"], "ok")

    def test_missing_sequence_reports_failure_without_creating_read(self):
        node = Node()
        node.params["status"] = Knob("")
        self.nuke.toNode = Mock(return_value=node)
        self.nuke.nodes = types.SimpleNamespace(Read=Mock())
        with tempfile.TemporaryDirectory() as root, patch.object(self.module.traceback, "print_exc") as report:
            self.module._insert_read(node, "node", json.dumps({
                "id": "missing-read", "path": str(Path(root) / "missing.%04d.exr"),
            }))
        self.nuke.nodes.Read.assert_not_called()
        report.assert_called_once()
        self.assertIn("No saved sequence frames", node.params["status"].value())
        self.assertEqual(json.loads(node.params["genPulseNukeReadAck"].value())["status"], "error")

    def test_bad_alias_config_reports_warning_without_hiding_color_match(self):
        colorspace = Knob()
        colorspace.values = lambda: ["ACEScg"]
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / "config.json"
            config.write_text("{", encoding="utf-8")
            with patch.dict(self.module.os.environ, {"GENPULSE_CONFIG": str(config)}):
                warning = self.module._set_read_colorspace({"colorspace": colorspace}, "ACEScg")
        self.assertEqual(colorspace.value(), "ACEScg")
        self.assertIn("Could not read color space aliases", warning)

    def test_read_request_waits_until_nuke_is_idle(self):
        node = Node()
        self.nuke.toNode = Mock(return_value=node)
        self.nuke.executing.return_value = True
        deferred = []
        self.pyside.QtCore.QTimer.singleShot = lambda delay, callback: deferred.append((delay, callback))
        self.module._insert_read(node, "node", "{}")
        self.assertEqual(deferred[0][0], 50)


if __name__ == "__main__":
    unittest.main()
