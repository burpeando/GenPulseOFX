# Copyright (c) 2026 Mildred
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


HOOK_PATH = Path(__file__).resolve().parents[1] / "resources" / "genpulse_fusion.py"
SPEC = importlib.util.spec_from_file_location("genpulse_fusion_test", HOOK_PATH)
HOOK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HOOK)


class _Input:
    def __init__(self, value=""):
        self.value = value

    def GetValue(self):
        return self.value

    def SetValue(self, value):
        self.value = value


class _MediaIn:
    def __init__(self):
        self.values = {}

    def SetInput(self, name, value):
        self.values[name] = value
    def GetInput(self, name):
        return self.values.get(name)


class _Tool:
    def __init__(self, request):
        self.inputs = {
            HOOK._REQUEST_INPUT: _Input(json.dumps(request)),
            HOOK._ACK_INPUT: _Input(),
        }

    def GetInput(self, name):
        value = self.inputs.get(name)
        return value.GetValue() if value is not None else None

    def SetInput(self, name, value):
        self.inputs[name].SetValue(value)


class FusionHookTests(unittest.TestCase):
    def setUp(self):
        HOOK._active_capture = None

    def test_start_uses_resolve_injected_by_script_menu(self):
        resolve = type("Resolve", (), {"GetVersionString": lambda _self: "test"})()
        fusion = object()
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict(HOOK.__dict__, {"resolve": resolve, "fusion": fusion}), \
                    patch.object(HOOK.tempfile, "gettempdir", return_value=temp_dir), \
                    patch.object(HOOK, "_poll") as poll, \
                    patch.object(HOOK.time, "sleep", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    HOOK.start()
        poll.assert_called_once_with(resolve, fusion)

    def test_second_start_does_not_run_another_poll_loop(self):
        with tempfile.TemporaryDirectory() as temp_dir, \
                patch.object(HOOK.tempfile, "gettempdir", return_value=temp_dir):
            with HOOK._single_instance() as first:
                with HOOK._single_instance() as second:
                    self.assertTrue(first)
                    self.assertFalse(second)
            with HOOK._single_instance() as third:
                self.assertTrue(third)

    def test_start_stops_when_resolve_disconnects(self):
        resolve = type("Resolve", (), {})()
        fusion = object()
        with tempfile.TemporaryDirectory() as temp_dir, \
                patch.dict(HOOK.__dict__, {"resolve": resolve, "fusion": fusion}), \
                patch.object(HOOK.tempfile, "gettempdir", return_value=temp_dir), \
                patch.object(HOOK, "_poll") as poll, \
                patch.object(HOOK.time, "sleep"), \
                patch.object(resolve, "GetVersionString", side_effect=["test", None], create=True):
            HOOK.start()
        poll.assert_called_once_with(resolve, fusion)

    def test_poll_syncs_genpulse_node_name_and_renames(self):
        tool = _Tool({})
        tool.inputs[HOOK._REQUEST_INPUT].SetValue("")
        tool.inputs["nodeScriptName"] = _Input()
        tool.inputs[HOOK._CHECK_INPUT] = _Input()
        tool.GetAttrs = Mock(return_value={"TOOLS_Name": "GenPulse1"})
        tool.SetInput = Mock(wraps=tool.SetInput)
        other = _Tool({})
        other.inputs[HOOK._REQUEST_INPUT].SetValue("")
        other.inputs["nodeScriptName"] = _Input("other")
        other.GetAttrs = Mock()
        comp = Mock()
        comp.GetToolList.return_value = {1: tool, 2: other}
        fusion = Mock()
        fusion.GetCurrentComp.return_value = comp

        HOOK._poll(None, fusion)
        HOOK._poll(None, fusion)
        tool.GetAttrs.return_value = {"TOOLS_Name": "Shot_A"}
        HOOK._poll(None, fusion)

        self.assertEqual(tool.GetInput("nodeScriptName"), "Shot_A")
        self.assertEqual(tool.SetInput.call_args_list, [
            unittest.mock.call("nodeScriptName", "GenPulse1"),
            unittest.mock.call("nodeScriptName", "Shot_A"),
        ])
        other.GetAttrs.assert_not_called()

    def test_node_name_error_does_not_block_hook_check(self):
        tool = _Tool({})
        tool.inputs[HOOK._REQUEST_INPUT].SetValue("")
        tool.inputs[HOOK._CHECK_INPUT] = _Input("ping:check-1")
        tool.inputs["nodeScriptName"] = _Input()
        tool.GetAttrs = Mock(return_value={})
        comp = Mock()
        comp.GetToolList.return_value = {1: tool}
        fusion = Mock()
        fusion.GetCurrentComp.return_value = comp

        with patch.object(HOOK.traceback, "print_exc") as report:
            HOOK._poll(None, fusion)

        report.assert_called_once()
        self.assertEqual(tool.GetInput(HOOK._CHECK_INPUT), "pong:check-1")

    def test_imports_saved_file_and_sets_media_pool_id_on_mediain(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "result.exr"
            path.write_bytes(b"exr")
            media_in = _MediaIn()
            comp = type("Comp", (), {"MediaIn": lambda _self: media_in})()
            fusion = type("Fusion", (), {"GetCurrentComp": lambda _self: comp})()

            class MediaPool:
                def ImportMedia(self, paths):
                    self.paths = paths
                    return [type("MediaItem", (), {"GetMediaId": lambda _self: "pool-id"})()]

            media_pool = MediaPool()
            project = type("Project", (), {"GetMediaPool": lambda _self: media_pool})()
            project_manager = type(
                "ProjectManager", (), {"GetCurrentProject": lambda _self: project}
            )()
            resolve = type("Resolve", (), {"GetProjectManager": lambda _self: project_manager})()

            message = HOOK._insert_media_in(resolve, fusion, str(path))

            self.assertEqual(media_pool.paths, [str(path)])
            self.assertEqual(media_in.values, {
                "MediaSource": "MediaPool", "MediaID": "pool-id", "Layer": "",
            })
            self.assertEqual(message, "DaVinci Resolve Fusion MediaIn inserted.")

    def test_sequence_pattern_imports_the_complete_frame_range(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            (Path(temp_dir) / "plate.1002.exr").touch()
            first = Path(temp_dir) / "plate.1001.exr"
            first.touch()

            pattern = str(Path(temp_dir) / "plate.%04d.exr")
            self.assertEqual(HOOK._media_import_spec(pattern), {
                "FilePath": pattern, "StartIndex": 1001, "EndIndex": 1002,
            })

    def test_sequence_with_missing_frame_reports_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            (Path(temp_dir) / "plate.1001.exr").touch()
            (Path(temp_dir) / "plate.1003.exr").touch()
            with self.assertRaisesRegex(ValueError, "missing or duplicate"):
                HOOK._media_import_spec(str(Path(temp_dir) / "plate.%04d.exr"))

    def test_insertion_imports_a_sequence_as_one_clip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            for frame in (1001, 1002):
                (Path(temp_dir) / f"plate.{frame}.exr").touch()
            pattern = str(Path(temp_dir) / "plate.%04d.exr")
            item = Mock()
            item.GetClipProperty.return_value = "2"
            item.GetMediaId.return_value = "pool-id"
            pool = Mock()
            pool.ImportMedia.return_value = [item]
            resolve = Mock()
            resolve.GetProjectManager.return_value.GetCurrentProject.return_value.GetMediaPool.return_value = pool
            fusion = Mock()
            fusion.GetCurrentComp.return_value.MediaIn.return_value = _MediaIn()

            HOOK._insert_media_in(resolve, fusion, pattern)

            pool.ImportMedia.assert_called_once_with([{
                "FilePath": pattern, "StartIndex": 1001, "EndIndex": 1002,
            }])
            item.GetClipProperty.assert_called_once_with("Frames")

    def test_insertion_rejects_individual_sequence_frames(self):
        spec = {"FilePath": "plate.%04d.exr", "StartIndex": 1, "EndIndex": 2}
        resolve = Mock()
        pool = resolve.GetProjectManager.return_value.GetCurrentProject.return_value.GetMediaPool.return_value
        pool.ImportMedia.return_value = [Mock(), Mock()]
        fusion = Mock()
        with patch.object(HOOK, "_media_import_spec", return_value=spec):
            with self.assertRaisesRegex(RuntimeError, "Show Individual Frames"):
                HOOK._insert_media_in(resolve, fusion, "plate.%04d.exr")
        fusion.GetCurrentComp.return_value.MediaIn.assert_not_called()

    def test_layer_selection_failure_is_reported(self):
        tool = _Tool({"id": "request-layer", "path": "result.exr"})
        media = _MediaIn()
        media.SetInput = lambda name, value: (
            media.values.update({name: value}) if name != "Layer" else None
        )
        comp = type("Comp", (), {"MediaIn": lambda _self: media})()
        fusion = type("Fusion", (), {"GetCurrentComp": lambda _self: comp})()
        item = type("Item", (), {"GetMediaId": lambda _self: "pool-id"})()
        pool = type("Pool", (), {"ImportMedia": lambda _self, _paths: [item]})()
        project = type("Project", (), {"GetMediaPool": lambda _self: pool})()
        manager = type("Manager", (), {"GetCurrentProject": lambda _self: project})()
        resolve = type("Resolve", (), {"GetProjectManager": lambda _self: manager})()
        with patch.object(HOOK, "_media_import_spec", return_value="result.exr"), \
                patch.object(HOOK.traceback, "print_exc"):
            HOOK._process_tool(tool, resolve, fusion)
        ack = json.loads(tool.GetInput(HOOK._ACK_INPUT))
        self.assertEqual(ack["status"], "error")
        self.assertIn("default layer", ack["message"])

    def test_request_is_acknowledged_and_not_replayed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "result.exr"
            path.touch()
            media_in = _MediaIn()
            comp = type("Comp", (), {"MediaIn": lambda _self: media_in})()
            fusion = type("Fusion", (), {"GetCurrentComp": lambda _self: comp})()
            imports = []

            class MediaPool:
                def ImportMedia(self, paths):
                    imports.append(paths)
                    return [type("MediaItem", (), {"GetMediaId": lambda _self: "pool-id"})()]

            media_pool = MediaPool()
            project = type("Project", (), {"GetMediaPool": lambda _self: media_pool})()
            project_manager = type(
                "ProjectManager", (), {"GetCurrentProject": lambda _self: project}
            )()
            resolve = type("Resolve", (), {"GetProjectManager": lambda _self: project_manager})()
            tool = _Tool({"id": "request-1", "path": str(path)})

            HOOK._process_tool(tool, resolve, fusion)
            HOOK._process_tool(tool, resolve, fusion)

            ack = json.loads(tool.inputs[HOOK._ACK_INPUT].GetValue())
            self.assertEqual((ack["id"], ack["status"]), ("request-1", "ok"))
            self.assertEqual(len(imports), 1)

    def test_import_failure_is_reported_in_acknowledgement(self):
        media_pool = type("MediaPool", (), {"ImportMedia": lambda _self, _paths: []})()
        project = type("Project", (), {"GetMediaPool": lambda _self: media_pool})()
        project_manager = type(
            "ProjectManager", (), {"GetCurrentProject": lambda _self: project}
        )()
        resolve = type("Resolve", (), {"GetProjectManager": lambda _self: project_manager})()
        fusion = type("Fusion", (), {"GetCurrentComp": lambda _self: None})()
        tool = _Tool({"id": "request-2", "path": "result.exr"})

        with patch.object(HOOK.traceback, "print_exc"):
            HOOK._process_tool(tool, resolve, fusion)

        ack = json.loads(tool.inputs[HOOK._ACK_INPUT].GetValue())
        self.assertEqual((ack["id"], ack["status"]), ("request-2", "error"))
        self.assertIn("No active Fusion composition", ack["message"])

    def test_hook_check_replies_without_a_media_request(self):
        tool = _Tool({})
        tool.inputs[HOOK._REQUEST_INPUT].SetValue("")
        tool.inputs[HOOK._CHECK_INPUT] = _Input("ping:check-1")

        with patch.object(HOOK, "_insert_media_in") as insert:
            HOOK._process_tool(tool, None, None)

        self.assertEqual(tool.inputs[HOOK._CHECK_INPUT].GetValue(), "pong:check-1")
        insert.assert_not_called()

    def test_hook_check_preserves_pending_media_request(self):
        tool = _Tool({"id": "request-3", "path": "result.exr"})
        tool.inputs[HOOK._CHECK_INPUT] = _Input("ping:check-2")

        with patch.object(HOOK, "_insert_media_in", return_value="inserted") as insert:
            HOOK._process_tool(tool, None, None)

        self.assertEqual(tool.inputs[HOOK._CHECK_INPUT].GetValue(), "pong:check-2")
        self.assertEqual(json.loads(tool.inputs[HOOK._ACK_INPUT].GetValue())["id"], "request-3")
        insert.assert_called_once_with(None, None, "result.exr")

    def test_view_request_displays_node_once(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "view-1", "path": ""}))
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        comp = Mock()

        HOOK._process_capture(tool, comp)
        HOOK._process_capture(tool, comp)

        comp.CurrentFrame.ViewOn.assert_called_once_with(tool, 1)
        self.assertEqual(json.loads(tool.GetInput(HOOK._CAPTURE_ACK))["status"], "ok")

    def test_targeted_capture_advances_without_viewer_or_timeline_changes(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 12, "last": 15, "cursor": 12}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "seq-1", "path": str(path)}))
            comp = Mock()
            comp.CurrentTime = 5

            def render(settings):
                self.assertEqual(settings, {
                    "Tool": tool, "FrameRange": "12..15",
                    "RenderAll": True, "SizeType": 1, "Wait": True,
                })
                path.write_text(json.dumps({"active": 1, "first": 12, "last": 15, "cursor": 13}), encoding="utf-8")
                return True

            comp.Render.side_effect = render
            HOOK._process_capture(tool, comp)
            self.assertEqual(comp.CurrentTime, 5)
            comp.CurrentFrame.ViewOn.assert_not_called()
            self.assertEqual(json.loads(tool.GetInput(HOOK._CAPTURE_ACK))["status"], "ok")
            comp.Render.side_effect = lambda _settings: path.unlink() or True
            HOOK._process_capture(tool, comp)
            self.assertEqual(comp.Render.call_count, 2)
            self.assertEqual(comp.Render.call_args.args[0]["FrameRange"], "13..15")
            comp.CurrentFrame.ViewOn.assert_not_called()
            self.assertIsNone(HOOK._active_capture)

    def test_batch_starts_at_capture_frame_then_includes_earlier_frames(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 10, "last": 15, "cursor": 12}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "seq-middle", "path": str(path)}))
            comp = Mock()
            comp.Render.side_effect = lambda _settings: path.unlink() or True
            HOOK._process_capture(tool, comp)
            self.assertEqual(comp.Render.call_args.args[0]["FrameRange"], "12..15,10..11")
            comp.CurrentFrame.ViewOn.assert_not_called()

    def test_batch_includes_capture_frame_outside_sequence(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 10, "last": 15, "cursor": 20}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "seq-outside", "path": str(path)}))
            comp = Mock()
            comp.Render.side_effect = lambda _settings: path.unlink() or True
            HOOK._process_capture(tool, comp)
            self.assertEqual(comp.Render.call_args.args[0]["FrameRange"], "20,10..15")
            comp.CurrentFrame.ViewOn.assert_not_called()

    def test_completed_single_frame_render_does_not_open_viewer(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 42, "last": 42, "cursor": 42}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "still", "path": str(path)}))
            comp = Mock()
            comp.Render.side_effect = lambda _settings: path.unlink() or True

            HOOK._process_capture(tool, comp)
            comp.CurrentFrame.ViewOn.assert_not_called()
            self.assertEqual(json.loads(tool.GetInput(HOOK._CAPTURE_ACK))["status"], "ok")
            self.assertIsNone(HOOK._active_capture)

    def test_targeted_capture_without_progress_falls_back_to_viewer(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 12, "last": 13, "cursor": 12}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "seq-2", "path": str(path)}))
            comp = Mock()
            comp.CurrentTime = 5
            comp.Render.return_value = True

            HOOK._process_capture(tool, comp)
            comp.CurrentFrame.ViewOn.assert_called_once_with(tool, 1)
            self.assertEqual(comp.CurrentTime, 12)
            self.assertEqual(json.loads(tool.GetInput(HOOK._CAPTURE_ACK))["status"], "fallback")

    def test_targeted_render_failure_uses_viewer_fallback(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 4, "last": 5, "cursor": 4}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "seq-3", "path": str(path)}))
            comp = Mock()
            comp.CurrentTime = 1
            comp.Render.side_effect = RuntimeError("render unavailable")
            with patch.object(HOOK.traceback, "print_exc"):
                HOOK._process_capture(tool, comp)
            comp.CurrentFrame.ViewOn.assert_called_once_with(tool, 1)
            self.assertEqual(comp.CurrentTime, 4)
            self.assertEqual(json.loads(tool.GetInput(HOOK._CAPTURE_ACK))["status"], "fallback")

    def test_sequence_follows_capture_cursor_and_stops_when_request_removed(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "request.json"
            path.write_text(json.dumps({"active": 1, "first": 12, "last": 13, "cursor": 12}), encoding="utf-8")
            tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "seq-1", "path": str(path)}))
            comp = Mock()
            comp.CurrentTime = 5

            HOOK._process_capture(tool, comp)
            self.assertEqual(comp.CurrentTime, 12)
            path.write_text(json.dumps({"active": 1, "first": 12, "last": 13, "cursor": 13}), encoding="utf-8")
            HOOK._process_capture(tool, comp)
            self.assertEqual(comp.CurrentTime, 13)
            path.unlink()
            HOOK._process_capture(tool, comp)

        self.assertIsNone(HOOK._active_capture)
        self.assertEqual(json.loads(tool.GetInput(HOOK._CAPTURE_ACK))["status"], "fallback")

    def test_viewer_error_is_reported_to_node(self):
        tool = _Tool({})
        tool.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "view-2", "path": ""}))
        tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        comp = Mock()
        comp.CurrentFrame.ViewOn.side_effect = RuntimeError("viewer unavailable")
        with patch.object(HOOK.traceback, "print_exc"):
            HOOK._process_capture(tool, comp)
        ack = json.loads(tool.GetInput(HOOK._CAPTURE_ACK))
        self.assertEqual(ack["status"], "error")
        self.assertIn("viewer unavailable", ack["message"])

    def test_second_sequence_waits_for_active_capture(self):
        first = _Tool({})
        second = _Tool({})
        for tool in (first, second):
            tool.inputs[HOOK._CAPTURE_ACK] = _Input()
        with tempfile.TemporaryDirectory() as temp_dir:
            path1 = Path(temp_dir) / "first.json"
            path2 = Path(temp_dir) / "second.json"
            for path in (path1, path2):
                path.write_text(json.dumps({"active": 1, "first": 2, "last": 3, "cursor": 2}), encoding="utf-8")
            first.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "one", "path": str(path1)}))
            second.inputs[HOOK._CAPTURE_REQUEST] = _Input(json.dumps({"id": "two", "path": str(path2)}))
            comp = Mock()
            comp.CurrentTime = 0
            HOOK._process_capture(first, comp)
            HOOK._process_capture(second, comp)
            self.assertEqual(second.GetInput(HOOK._CAPTURE_ACK), "")
            path1.unlink()
            HOOK._process_capture(first, comp)
            HOOK._process_capture(second, comp)
            self.assertEqual(json.loads(second.GetInput(HOOK._CAPTURE_ACK))["status"], "fallback")


if __name__ == "__main__":
    unittest.main()
