# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
import sys

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core.cbf import Frame, read_frame, write_frame_atomic
from core.config import (
    ConfigError,
    build_comfy_command,
    comfy_config_error,
    load_config,
)
from core.comfy_client import ComfyError
from core.comfy_launch import ensure_comfy
from core.paths import comfy_url
from core.ui_bridge import UiBridge, apply_bridge_inputs, apply_input_image, apply_input_images
from core.compiler import compile_single_node, first_history_image
from core.mapping import map_image_slots, map_widgets
from core.nodespec import normalize_node
from core.registry import Catalog, diff_catalogs, normalize_object_info


FIXTURE = Path(__file__).parent / "fixtures" / "object_info_snippet.json"


class CbfTests(unittest.TestCase):
    def test_exr_roundtrip(self) -> None:
        try:
            from core.cbf import frame_to_exr_bytes, frame_to_exr_file, read_frame, Frame
            import OpenEXR  # noqa: F401
        except ImportError:
            self.skipTest("OpenEXR not installed")
        frame = Frame(width=2, height=1, rgba=[1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0])
        _ = frame_to_exr_bytes(frame)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.exr"
            self.assertTrue(frame_to_exr_file(path, frame))
            try:
                import Imath
                import numpy as np
            except ImportError:
                self.skipTest("OpenEXR Imath missing")
            exr = OpenEXR.InputFile(str(path))
            header = exr.header()
            dw = header["dataWindow"]
            w = dw.max.x - dw.min.x + 1
            h = dw.max.y - dw.min.y + 1
            pt = Imath.PixelType(Imath.PixelType.FLOAT)
            raw = exr.channel("R", pt)
            red = np.frombuffer(raw, dtype=np.float32)[0]
            self.assertAlmostEqual(float(red), 1.0)

    def test_roundtrip(self) -> None:
        frame = Frame(width=2, height=1, rgba=[1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 1.0])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.cbf"
            self.assertTrue(write_frame_atomic(path, frame))
            back = read_frame(path)
            self.assertIsNotNone(back)
            assert back is not None
            self.assertEqual(back.width, 2)
            self.assertEqual(back.height, 1)
            self.assertEqual(len(back.rgba), 8)
            self.assertAlmostEqual(back.rgba[0], 1.0)
            self.assertAlmostEqual(back.rgba[5], 1.0)


class HygieneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_cache = os.environ.get("GENPULSE_CACHE")
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GENPULSE_CACHE"] = self.tmp.name

    def tearDown(self) -> None:
        self.tmp.cleanup()
        if self.previous_cache is None:
            os.environ.pop("GENPULSE_CACHE", None)
        else:
            os.environ["GENPULSE_CACHE"] = self.previous_cache

    def test_comfy_input_root_is_unavailable_without_configured_comfy_dir(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.hygiene import comfy_input_root

        with patch("core.hygiene.load_config", return_value=SimpleNamespace(comfy_dir="")):
            self.assertIsNone(comfy_input_root())

    def test_lock_retry_reports_once_and_gives_up_with_permission_error(self) -> None:
        from core.hygiene import retry_on_lock

        waits: list[int] = []

        def locked() -> None:
            raise PermissionError(32, "in use")

        with self.assertRaises(PermissionError):
            retry_on_lock(locked, attempts=3, delay=0, on_wait=lambda: waits.append(1))
        self.assertEqual(waits, [1])

        calls: list[int] = []

        def frees_up() -> None:
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(32, "in use")

        retry_on_lock(frees_up, attempts=5, delay=0)
        self.assertEqual(len(calls), 3)

    def test_job_error_names_what_the_bridge_was_doing(self) -> None:
        from daemon.jobs import JobStore

        store = JobStore()

        def target(key: str, _request: dict) -> str:
            store._set(key, "running", "Saving Source2 (2 of 2) into ComfyUI's input folder...")
            raise OSError("could not replace destination")

        store._enter_job()
        store._set("phase", "queued", "queued")
        store._run("phase", {}, target)

        job = store.get("phase")
        self.assertEqual(job.status, "error")
        self.assertIn("could not replace destination", job.message)
        self.assertIn("while: Saving Source2 (2 of 2) into ComfyUI's input folder", job.message)

    def test_job_cancellation_does_not_depend_on_message_wording(self) -> None:
        from unittest.mock import patch
        from daemon.jobs import JobCancelled, JobStore

        store = JobStore()

        def target(key: str, _request: dict) -> str:
            store._set(key, "running", "Previous phase")
            raise JobCancelled("Custom cancellation wording")

        store._enter_job()
        store._set("cancel", "queued", "queued")
        with patch("daemon.jobs.traceback.print_exc"):
            store._run("cancel", {}, target)
        job = store.get("cancel")
        self.assertEqual(job.status, "error")
        self.assertEqual(job.message, "Custom cancellation wording")
        self.assertEqual(job.message_code, "job.cancelled")

    def test_coded_job_error_keeps_phase_and_customized_text(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from daemon import status_messages as messages
        from daemon.jobs import JobStatusError, JobStore

        entry = messages.ERROR_COMPLETED_RUN_ID_IS_MISSING
        custom = entry._replace(english="Custom failure", spanish_with_phase="Fallo personalizado")
        store = JobStore()

        def target(key: str, _request: dict) -> str:
            store._set(key, "running", "Previous phase")
            raise JobStatusError(entry)

        store._enter_job()
        store._set("error-code", "queued", "queued")
        with patch.dict(messages._BY_CODE, {entry.code: custom}), \
             patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="es")), \
             patch("daemon.jobs.traceback.print_exc"):
            store._run("error-code", {}, target)
        job = store.get("error-code")
        self.assertEqual(job.message, "Fallo personalizado (while: Previous phase)")
        self.assertEqual(job.message_code, entry.code)

    def test_job_result_keeps_code_when_display_text_changes(self) -> None:
        from unittest.mock import patch
        from daemon import status_messages as messages

        entry = messages.RESULT_EXISTS._replace(english="Already saved", spanish="Ya guardado")
        status = messages.StatusText(entry)
        with patch.dict(messages._BY_CODE, {entry.code: entry}):
            self.assertEqual(str(status), "Already saved")
            self.assertEqual(messages.status_code(status), entry.code)
            self.assertEqual(messages.localize_job_message(status, "es"), "Ya guardado")

    def test_saved_result_code_preserves_path_in_both_languages(self) -> None:
        from daemon import status_messages as messages

        status = messages.StatusText(messages.SAVED_SEQUENCE, folder="C:\\results")
        self.assertEqual(messages.status_code(status), "job.saved_sequence")
        self.assertEqual(messages.localize_job_message(status, "en"), "Saved sequence to C:\\results")
        self.assertEqual(messages.localize_job_message(status, "es"), "Secuencia guardada en C:\\results")

    def test_dynamic_job_error_keeps_value_and_code(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from daemon import status_messages as messages
        from daemon.jobs import DynamicJobError, JobStore

        entry = messages.DYNAMIC_ERROR_INVALID_SAVED_SEQUENCE_PATTERN
        custom = entry._replace(english="Bad sequence: {plate}")
        store = JobStore()

        def target(key: str, _request: dict) -> str:
            store._set(key, "running", "Previous phase")
            raise DynamicJobError(entry, plate=Path("example.exr"))

        store._enter_job()
        store._set("dynamic-error", "queued", "queued")
        with patch.dict(messages._DYNAMIC_ERROR_BY_CODE, {entry.code: custom}), \
             patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="en")), \
             patch("daemon.jobs.traceback.print_exc"):
            store._run("dynamic-error", {}, target)
        job = store.get("dynamic-error")
        self.assertEqual(job.message, "Bad sequence: example.exr (while: Previous phase)")
        self.assertEqual(job.message_code, entry.code)

    def test_write_comfy_input_file_writes_under_configured_input(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.hygiene import write_comfy_input_file

        comfy_dir = Path(self.tmp.name) / "ComfyUI"
        with patch(
            "core.hygiene.load_config",
            return_value=SimpleNamespace(comfy_dir=str(comfy_dir)),
        ):
            result = write_comfy_input_file("genpulse_0123456789abcdef_Image1.exr", b"frame")
        self.assertEqual(result, comfy_dir / "input" / result.name)
        self.assertEqual(result.read_bytes(), b"frame")

    def test_input_retention_preserves_active_and_only_removes_bridge_owned_groups(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.hygiene import prune_genpulse_inputs

        comfy_input = Path(self.tmp.name) / "ComfyUI" / "input"
        comfy_input.mkdir(parents=True)
        old = comfy_input / "genpulse_0000000000000001_Image1.exr"
        active = comfy_input / "genpulse_0000000000000002_Image1.exr"
        unrelated = comfy_input / "user_image.exr"
        for path in (old, active, unrelated):
            path.write_bytes(b"frame")
        os.utime(old, (1, 1))
        config = SimpleNamespace(comfy_dir=str(comfy_input.parent))

        with patch("core.hygiene.load_config", return_value=config):
            removed = prune_genpulse_inputs(keep=1, protected_keys={"0000000000000002"})

        self.assertEqual(removed, 1)
        self.assertFalse(old.exists())
        self.assertTrue(active.exists())
        self.assertTrue(unrelated.exists())

    def test_output_retention_only_removes_bridge_owned_sequence_folders(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.hygiene import prune_genpulse_output_dirs

        comfy_output = Path(self.tmp.name) / "ComfyUI" / "output"
        comfy_output.mkdir(parents=True)
        old = comfy_output / ("genpulse_0000000000000001_" + "1" * 32)
        active = comfy_output / ("genpulse_0000000000000002_" + "2" * 32)
        unrelated = comfy_output / "user_output"
        for folder in (old, active, unrelated):
            folder.mkdir()
            (folder / "frame.exr").write_bytes(b"frame")
        os.utime(old, (1, 1))
        config = SimpleNamespace(comfy_dir=str(comfy_output.parent))

        with patch("core.hygiene.load_config", return_value=config):
            removed = prune_genpulse_output_dirs(keep=1, protected_names={active.name})

        self.assertEqual(removed, 1)
        self.assertFalse(old.exists())
        self.assertTrue(active.exists())
        self.assertTrue(unrelated.exists())


class RegistryTests(unittest.TestCase):
    def test_normalize_and_widget_vs_link(self) -> None:
        info = json.loads(FIXTURE.read_text(encoding="utf-8"))
        spec = normalize_node("ImageScaleBy", info["ImageScaleBy"])
        kinds = {i.name: (i.type, i.kind) for i in spec.inputs}
        self.assertEqual(kinds["image"], ("IMAGE", "link"))
        self.assertEqual(kinds["scale_by"], ("FLOAT", "widget"))
        self.assertEqual(kinds["upscale_method"], ("COMBO", "widget"))
        self.assertFalse(spec.is_output_node)
        self.assertEqual(spec.image_outputs()[0][1].type, "IMAGE")

    def test_hidden_inputs_dropped(self) -> None:
        info = json.loads(FIXTURE.read_text(encoding="utf-8"))
        spec = normalize_node("SaveImage", info["SaveImage"])
        names = [i.name for i in spec.inputs]
        self.assertEqual(names, ["images", "filename_prefix"])
        self.assertTrue(spec.is_output_node)

    def test_diff_detects_new_node(self) -> None:
        info = json.loads(FIXTURE.read_text(encoding="utf-8"))
        full = normalize_object_info(info)
        old = Catalog(nodes={"SaveImage": full.nodes["SaveImage"]})
        diff = diff_catalogs(old, full)
        self.assertEqual(diff.added, ["ImageScaleBy"])
        self.assertEqual(diff.removed, [])


class MappingAndCompilerTests(unittest.TestCase):
    def setUp(self) -> None:
        info = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.spec = normalize_node("ImageScaleBy", info["ImageScaleBy"])

    def test_slots_map_in_type_order_and_extra_overrides(self) -> None:
        values = map_widgets(
            self.spec,
            floats=[2.5, 9.0],
            ints=[],
            bools=[],
            strings=[],
            extra='{"upscale_method": "lanczos"}',
        )
        self.assertEqual(values["scale_by"], 2.5)
        self.assertEqual(values["upscale_method"], "lanczos")

    def test_image_slots_follow_ImageN_order(self) -> None:
        mapped = map_image_slots(self.spec, {"Image2": "b.cbf", "Image1": "a.cbf"})
        self.assertEqual(mapped, {"image": "a.cbf"})

    def test_compile_inserts_load_and_save(self) -> None:
        widgets = map_widgets(self.spec, [1.5], [], [], [], '{"upscale_method": "bilinear"}')
        prompt = compile_single_node(self.spec, widgets, {"image": "frame.png"})
        self.assertEqual(prompt["1"]["class_type"], "ImageScaleBy")
        self.assertEqual(prompt["1"]["inputs"]["scale_by"], 1.5)
        self.assertEqual(prompt["1"]["inputs"]["image"], ["cb_in_image", 0])
        self.assertEqual(prompt["cb_in_image"]["class_type"], "LoadImage")
        self.assertEqual(prompt["cb_out_IMAGE"]["inputs"]["images"], ["1", 0])

    def test_first_history_image_prefers_helper(self) -> None:
        history = {
            "outputs": {
                "1": {"images": [{"filename": "inner.png"}]},
                "cb_out_IMAGE": {"images": [{"filename": "out.png"}]},
            }
        }
        self.assertEqual(first_history_image(history)["filename"], "out.png")


class BridgePromptTests(unittest.TestCase):
    def test_apply_input_image_replaces_load_filename(self) -> None:
        prompt = {"7": {"class_type": "LoadImage", "inputs": {"image": "old.png"}}}
        apply_input_image(prompt, "7", "genpulse_abc.png")
        self.assertEqual(prompt["7"]["inputs"]["image"], "genpulse_abc.png")

    def test_apply_input_image_missing_node(self) -> None:
        with self.assertRaises(ComfyError):
            apply_input_image({}, "7", "a.png")

    def test_apply_input_images_maps_each_slot(self) -> None:
        prompt = {
            "7": {"class_type": "LoadImage", "inputs": {"image": "old.png"}},
            "8": {"class_type": "LoadImage", "inputs": {"image": "old2.png"}},
        }
        apply_input_images(
            prompt,
            {"Image1": "7", "Image2": "8"},
            [
                {"slot": "Image1", "filename": "a.png"},
                {"slot": "Image2", "filename": "b.png"},
            ],
        )
        self.assertEqual(prompt["7"]["inputs"]["image"], "a.png")
        self.assertEqual(prompt["8"]["inputs"]["image"], "b.png")

    def test_apply_input_images_empty_does_not_require_a_node(self) -> None:
        prompt = {"1": {"class_type": "EmptyLatentImage", "inputs": {}}}
        apply_input_images(prompt, {}, [])
        self.assertEqual(prompt["1"]["class_type"], "EmptyLatentImage")

    def test_partial_input_update_preserves_other_sources_and_output(self) -> None:
        prompt = {
            "7": {"class_type": "LoadImage", "inputs": {"image": "old1.png"}},
            "8": {"class_type": "LoadImage", "inputs": {"image": "old2.png"}},
            "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "keep"}},
        }

        apply_bridge_inputs(
            prompt,
            {"Source1": "7", "Source2": "8"},
            "9",
            [{"slot": "Source2", "kind": "image", "filename": "new2.png"}],
            "aces",
            None,
        )

        self.assertEqual(prompt["7"]["inputs"]["image"], "old1.png")
        self.assertEqual(prompt["8"]["inputs"]["image"], "new2.png")
        self.assertEqual(prompt["9"]["inputs"]["filename_prefix"], "keep")


class UiBridgeRoutingTests(unittest.TestCase):
    class Response:
        status_code = 200
        text = ""

        def __init__(self, data: dict) -> None:
            self.data = data

        def json(self) -> dict:
            return self.data

    class Session:
        def __init__(self, window_id: str) -> None:
            self.window_id = window_id
            self.posts: list[tuple[str, dict]] = []
            self.gets: list[str] = []

        def post(self, url: str, *, json: dict, timeout: float):
            self.posts.append((url, json))
            if url.endswith("/arm"):
                return UiBridgeRoutingTests.Response({"clients": 1})
            return UiBridgeRoutingTests.Response({"ok": True})

        def get(self, url: str, *, timeout: float):
            self.gets.append(url)
            if "/ready?" in url:
                return UiBridgeRoutingTests.Response(
                    {"ready": True, "window_id": self.window_id}
                )
            return UiBridgeRoutingTests.Response(
                {"status": "ok", "window_id": self.window_id, "prompt": {"1": {}}}
            )

    def test_arm_ready_and_capture_are_bound_to_the_window(self) -> None:
        bridge = UiBridge("http://127.0.0.1:8188")
        session = self.Session("window-a")
        bridge.session = session

        bridge.arm([], session_id="node-a", window_id="window-a")
        self.assertEqual(session.posts[-1][1]["window_id"], "window-a")
        self.assertEqual(bridge.wait_session_ready("node-a", "window-a", timeout_s=1), "ready")
        self.assertIn("window_id=window-a", session.gets[-1])

        captured = bridge.capture([], session_id="node-a", window_id="window-a", timeout_s=1)
        self.assertEqual(session.posts[-1][1]["window_id"], "window-a")
        self.assertEqual(captured["prompt"], {"1": {}})

    def test_capture_rejects_a_response_from_another_window(self) -> None:
        bridge = UiBridge("http://127.0.0.1:8188")
        bridge.session = self.Session("window-b")
        with self.assertRaises(ComfyError):
            bridge.capture([], session_id="node-a", window_id="window-a", timeout_s=1)

    def test_ready_reports_frontend_workflow_errors(self) -> None:
        class ErrorSession(self.Session):
            def get(self, url: str, *, timeout: float):
                return UiBridgeRoutingTests.Response({"window_id": "window-a", "error": "missing start_frame"})

        bridge = UiBridge("http://127.0.0.1:8188")
        bridge.session = ErrorSession("window-a")
        with self.assertRaisesRegex(ComfyError, "missing start_frame"):
            bridge.wait_session_ready("node-a", "window-a", timeout_s=1)

    def test_update_waits_for_matching_result_and_cleans_up(self) -> None:
        class UpdateSession(self.Session):
            def __init__(self, result: dict) -> None:
                super().__init__("window-a")
                self.result = result
                self.deleted = []

            def get(self, url: str, *, timeout: float):
                self.gets.append(url)
                return UiBridgeRoutingTests.Response(self.result)

            def delete(self, url: str, *, timeout: float):
                self.deleted.append(url)
                return UiBridgeRoutingTests.Response({"ok": True})

        for result, error in (
            ({"status": "ok", "session_id": "node-a", "window_id": "window-a"}, None),
            ({"status": "error", "session_id": "node-a", "window_id": "window-a",
              "message": "Put the new source on a new input"}, "new input"),
            ({"status": "ok", "session_id": "node-a", "window_id": "window-b"}, "different session or window"),
        ):
            with self.subTest(result=result):
                bridge = UiBridge("http://127.0.0.1:8188")
                session = UpdateSession(result)
                bridge.session = session
                args = dict(
                    files=[{"slot": "Source1", "filename": "new.png"}],
                    session_id="node-a", instance_label="Node", window_id="window-a",
                    io_pack="aces", check_cancelled=lambda: None, timeout_s=1,
                )
                if error:
                    with self.assertRaisesRegex(ComfyError, error):
                        bridge.update_inputs(**args)
                else:
                    bridge.update_inputs(**args)
                self.assertTrue(session.posts[0][1]["update_id"])
                self.assertIn(session.posts[0][1]["update_id"], session.gets[0])
                self.assertEqual(len(session.deleted), 1)

    def test_update_timeout_and_cancellation_are_not_success(self) -> None:
        class WaitingSession(self.Session):
            def get(self, url: str, *, timeout: float):
                return UiBridgeRoutingTests.Response(
                    {"status": "waiting", "session_id": "node-a", "window_id": "window-a"}
                )

            def delete(self, url: str, *, timeout: float):
                return UiBridgeRoutingTests.Response({"ok": True})

        bridge = UiBridge("http://127.0.0.1:8188")
        bridge.session = WaitingSession("window-a")
        args = dict(
            files=[{"slot": "Source1", "filename": "new.png"}],
            session_id="node-a", instance_label="Node", window_id="window-a", io_pack="aces",
        )
        with self.assertRaisesRegex(ComfyError, "did not confirm"):
            bridge.update_inputs(**args, check_cancelled=lambda: None, timeout_s=0)

        def cancel():
            raise ComfyError("Stopped by user.")

        with self.assertRaisesRegex(ComfyError, "Stopped by user"):
            bridge.update_inputs(**args, check_cancelled=cancel, timeout_s=1)


class UpdateConfirmationRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_frontend_warnings_and_close_results_are_owned_and_reach_session_status(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock, patch
        import GenPulse as extension

        handlers = {}

        def route(method, path):
            def register(handler):
                handlers[(method, path)] = handler
                return handler
            return register

        routes = SimpleNamespace(
            get=lambda path: route("GET", path), post=lambda path: route("POST", path),
            delete=lambda path: route("DELETE", path),
        )
        server = SimpleNamespace(instance=SimpleNamespace(routes=routes, sockets={}, send_sync=Mock()))
        owner = {"window_id": "window", "project_path": "shot.ntp", "node_id": "node"}
        request = lambda data: SimpleNamespace(json=AsyncMock(return_value=data))
        with patch.object(extension, "PromptServer", server), patch.dict(
            extension._arms, {"first": owner, "second": owner}, clear=True
        ), patch.dict(extension._registered, {
            "first": {"window_id": "window"}, "second": {"window_id": "window"},
        }, clear=True), patch.dict(extension._snapshot_errors, {}, clear=True), patch.dict(
            extension._close_errors, {}, clear=True
        ), patch.object(extension, "_daemon_request", return_value={"status": "done"}) as daemon:
            extension._routes()
            snapshot = handlers[("POST", "/genpulse/snapshot")]
            payload = {"session_id": "first", "window_id": "window", "error": "Invalid editable graph"}
            self.assertEqual((await snapshot(request({**payload, "window_id": "other"}))).status, 409)
            with self.assertLogs(level="WARNING"):
                self.assertEqual((await snapshot(request(payload))).status, 200)
            daemon.assert_not_called()
            self.assertIn("Invalid editable graph", extension._session_warning("first"))
            self.assertEqual(extension._session_warning("second"), "")
            self.assertEqual((await snapshot(request({
                "session_id": "first", "window_id": "window", "workflow": {"nodes": []},
            }))).status, 200)
            self.assertEqual(extension._session_warning("first"), "")
            close = handlers[("POST", "/genpulse/close-session")]
            result = {"session_id": "first", "window_id": "window", "result": "error", "message": "Closing cancelled"}
            self.assertEqual((await close(request({**result, "window_id": "other"}))).status, 409)
            self.assertEqual((await close(request(result))).status, 200)
            query = SimpleNamespace(rel_url=SimpleNamespace(query={"session_id": "first", "window_id": "window"}))
            status = json.loads((await handlers[("GET", "/genpulse/session")](query)).body)
            self.assertTrue(status["open"])
            self.assertEqual(status["close_error"], "Closing cancelled")
            self.assertIn("Closing cancelled", status["warning"])
            self.assertEqual(extension._session_warning("second"), "")
            self.assertEqual((await close(request({
                "session_id": "first", "window_id": "other",
            }))).status, 409)
            self.assertEqual(extension._close_errors["first"], "Closing cancelled")
            self.assertEqual((await close(request({**result, "result": "closed"}))).status, 200)
            self.assertEqual(extension._session_warning("first"), "")

    async def test_result_is_scoped_deduplicated_and_removed(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        import GenPulse as extension

        class Routes:
            def __init__(self):
                self.handlers = {}

            def route(self, method, path):
                def register(handler):
                    self.handlers[(method, path)] = handler
                    return handler
                return register

            def get(self, path):
                return self.route("GET", path)

            def post(self, path):
                return self.route("POST", path)

            def delete(self, path):
                return self.route("DELETE", path)

        class Request:
            def __init__(self, data=None, query=None, update_id="id-1"):
                self.data = data or {}
                self.rel_url = SimpleNamespace(query=query or {})
                self.match_info = {"update_id": update_id}

            async def json(self):
                return self.data

        routes = Routes()
        server = SimpleNamespace(instance=SimpleNamespace(routes=routes, sockets={}))
        with patch.object(extension, "PromptServer", server), patch.dict(extension._updates, {}, clear=True):
            extension._routes()
            arm = routes.handlers[("POST", "/genpulse/arm")]
            get = routes.handlers[("GET", "/genpulse/update/{update_id}")]
            post = routes.handlers[("POST", "/genpulse/update/{update_id}")]
            delete = routes.handlers[("DELETE", "/genpulse/update/{update_id}")]
            request = Request(data={
                "files": [{"slot": "Source1", "filename": "new.png"}],
                "session_id": "node-a", "window_id": "window-a", "update_id": "id-1",
            })
            self.assertEqual((await arm(request)).status, 200)
            self.assertEqual((await arm(request)).status, 409)
            self.assertEqual((await post(Request(data={
                "session_id": "node-a", "window_id": "other", "status": "ok",
            }))).status, 404)
            query = {"session_id": "node-a", "window_id": "window-a"}
            self.assertEqual(json.loads((await get(Request(query=query))).body)["status"], "waiting")
            result = Request(data={
                "session_id": "node-a", "window_id": "window-a",
                "status": "error", "message": "use a new input",
            })
            self.assertEqual((await post(result)).status, 200)
            self.assertEqual((await post(result)).status, 409)
            self.assertEqual(json.loads((await get(Request(query=query))).body)["message"], "use a new input")
            self.assertEqual((await delete(Request(query=query))).status, 200)
            self.assertEqual((await get(Request(query=query))).status, 404)


class _ConfigEnv(unittest.TestCase):
    _KEYS = (
        "GENPULSE_CONFIG",
        "GENPULSE_COMFY_DIR",
        "GENPULSE_COMFY_PYTHON",
        "GENPULSE_COMFY_URL",
        "GENPULSE_EXTRA_ARGS",
        "GENPULSE_DAEMON_PYTHON",
        "GENPULSE_DAEMON_SRC",
        "GENPULSE_COMFY_START_TIMEOUT",
        "GENPULSE_COMFY_INPUT_KEEP",
        "GENPULSE_COMFY_OUTPUT_KEEP",
        "GENPULSE_SESSION_KEEP",
        "GENPULSE_LANGUAGE",
    )

    def setUp(self) -> None:
        self._saved = {key: os.environ.get(key) for key in self._KEYS}
        for key in self._KEYS:
            os.environ.pop(key, None)
        self._tmp = tempfile.TemporaryDirectory()
        self.config_path = Path(self._tmp.name) / "config.json"
        os.environ["GENPULSE_CONFIG"] = str(self.config_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def write_config(self, data: dict) -> None:
        self.config_path.write_text(json.dumps(data), encoding="utf-8")


class ConfigTests(_ConfigEnv):
    def test_missing_file_uses_default_url(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg.comfy_url, "http://127.0.0.1:8188")
        self.assertEqual(cfg.comfy_dir, "")
        self.assertEqual(cfg.extra_args, [])
        self.assertEqual(cfg.upload_format, "exr")
        self.assertEqual(cfg.comfy_input_keep, 25)
        self.assertEqual(cfg.comfy_output_keep, 25)
        self.assertEqual(cfg.session_keep, 50)
        self.assertEqual(cfg.language, "en")
        self.assertEqual(comfy_url(), "http://127.0.0.1:8188")

    def test_retention_limits_migrate_and_can_be_set_independently(self) -> None:
        self.write_config({"comfy_output_keep": 7})
        cfg = load_config()
        self.assertEqual((cfg.comfy_input_keep, cfg.comfy_output_keep), (7, 7))
        self.write_config({"comfy_input_keep": 3, "comfy_output_keep": 7, "session_keep": 11})
        cfg = load_config()
        self.assertEqual((cfg.comfy_input_keep, cfg.comfy_output_keep), (3, 7))
        self.assertEqual(cfg.session_keep, 11)
        os.environ["GENPULSE_COMFY_INPUT_KEEP"] = "2"
        cfg = load_config()
        self.assertEqual((cfg.comfy_input_keep, cfg.comfy_output_keep), (2, 7))
        self.assertEqual(cfg.session_keep, 11)

    def test_language_is_loaded_from_machine_config_and_environment(self) -> None:
        self.write_config({"language": "ES"})
        self.assertEqual(load_config().language, "es")
        os.environ["GENPULSE_LANGUAGE"] = "en"
        self.assertEqual(load_config().language, "en")

    def test_job_status_uses_configured_language(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from daemon.jobs import JobStore
        from daemon.status_messages import CHECK_SESSION

        with patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="es")):
            job = JobStore()._set("language-test", "running", CHECK_SESSION.code)
        self.assertEqual(job.message, "Comprobando sesión de ComfyUI...")

    def test_job_status_defaults_to_english_for_legacy_config(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from daemon.jobs import JobStore
        from daemon.status_messages import CHECK_SESSION

        with patch("daemon.jobs.load_config", return_value=SimpleNamespace()):
            job = JobStore()._set("language-test", "running", CHECK_SESSION.code)
        self.assertEqual(job.message, "Checking ComfyUI session...")

    def test_job_status_localizes_dynamic_text_and_preserves_unknown_details(self) -> None:
        from daemon import status_messages as m

        self.assertEqual(m.localize_job_message(m.dynamic_status(m.PREPARING_SEQUENCE, sequence="Source1"), "es"),
                         "Preparando secuencia Source1...")
        self.assertEqual(m.localize_job_message(m.dynamic_status(m.SENDING_SINGLE, number=1), "es"),
                         "Enviando 1 entrada a ComfyUI...")
        self.assertEqual(m.localize_job_message(m.dynamic_status(m.SENDING_MULTIPLE, number=2), "es"),
                         "Enviando 2 entradas a ComfyUI...")
        self.assertEqual(m.localize_job_message(m.dynamic_status(m.CONVERTING, source="Source1", target="EXR"), "es"),
                         "Convirtiendo Source1 a EXR...")
        self.assertEqual(m.localize_job_message(m.dynamic_status(m.READING_NATRON, source="Source1"), "es"),
                         "Leyendo Source1 desde Natron...")
        self.assertEqual(
            m.localize_job_message(m.dynamic_status(m.WAITING_FOR_FILE, filename="image.exr"), "es"),
            "Esperando a que Windows libere image.exr (otro programa lo está usando)...",
        )
        self.assertEqual(m.localize_job_message("External error: details", "es"), "External error: details")
        self.assertEqual(m.status_code("Checking the ComfyUI session..."), "")
        self.assertEqual(m.localize_job_message("Checking the ComfyUI session...", "es"),
                         "Checking the ComfyUI session...")
        self.assertEqual(m.localize_job_message(m.dynamic_status(m.PREPARING_SEQUENCE, sequence="Source1"), "en"),
                         "Preparing Source1 sequence...")

    def test_job_status_allows_customized_dynamic_translation(self) -> None:
        from unittest.mock import patch
        from daemon import status_messages as m

        entry = m.PREPARING_SEQUENCE._replace(spanish="Procesando {sequence}")
        with patch.dict(m._DYNAMIC_BY_CODE, {entry.code: entry}):
            message = m.dynamic_status(entry, sequence="Source1")
            self.assertEqual(m.localize_job_message(message, "es"),
                             "Procesando Source1")
            self.assertEqual(m.localize_job_message(message, "en"),
                             "Preparing Source1 sequence...")

    def test_job_status_codes_render_custom_text(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from daemon import status_messages
        from daemon.jobs import JobStore

        entry = status_messages.CHECK_SESSION
        custom = entry._replace(english="Custom English", spanish="Texto personalizado")
        with patch.dict(status_messages._BY_CODE, {entry.code: custom}):
            with patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="en")):
                job = JobStore()._set("en", "running", entry.code)
                self.assertEqual(job.message, "Custom English")
                self.assertEqual(job.message_code, entry.code)
            with patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="es")):
                self.assertEqual(JobStore()._set("es", "running", entry.code).message, "Texto personalizado")

    def test_core_callback_preserves_code_and_custom_translation(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from core import status_messages as core_status
        from daemon.jobs import JobStore

        entry = core_status.SAVING_FRAME._replace(spanish="Fotograma {current}/{total}")
        status = core_status.StatusText(entry, current=2, total=9)
        job_store = JobStore()
        with patch.dict(core_status._BY_CODE, {entry.code: entry}), \
             patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="es")):
            job_store._report("core-status")(status)
        job = job_store.get("core-status")
        self.assertEqual(job.message, "Fotograma 2/9")
        self.assertEqual(job.message_code, entry.code)

    def test_dynamic_job_status_codes_preserve_values(self) -> None:
        from daemon import status_messages as messages

        status = messages.dynamic_status(messages.PREPARING_SEQUENCE, sequence="Source1 (1 of 2)")
        self.assertEqual(messages.localize_job_message(status, "en"),
                         "Preparing Source1 (1 of 2) sequence...")
        self.assertEqual(messages.localize_job_message(status, "es"),
                         "Preparando secuencia Source1 (1 of 2)...")
        status = messages.dynamic_status(messages.SENDING_MULTIPLE, number=2)
        self.assertEqual(messages.localize_job_message(status, "es"),
                         "Enviando 2 entradas a ComfyUI...")

    def test_file_and_env_override(self) -> None:
        self.write_config(
            {
                "comfy_dir": "D:/from-file",
                "comfy_python": "D:/from-file/python.exe",
                "comfy_url": "http://127.0.0.1:9000",
                "extra_args": ["--preview-method", "auto"],
                "daemon_python": "D:/bridge/python.exe",
                "daemon_src": "D:/bridge/src",
            }
        )
        cfg = load_config()
        self.assertEqual(cfg.comfy_url, "http://127.0.0.1:9000")
        self.assertEqual(cfg.extra_args, ["--preview-method", "auto"])
        self.assertEqual(cfg.daemon_src, "D:/bridge/src")

        os.environ["GENPULSE_COMFY_URL"] = "http://10.0.0.8:8188/"
        os.environ["GENPULSE_COMFY_DIR"] = "E:/Comfy"
        os.environ["GENPULSE_EXTRA_ARGS"] = "--lowvram"
        cfg = load_config()
        self.assertEqual(cfg.comfy_url, "http://10.0.0.8:8188")
        self.assertEqual(cfg.comfy_dir, "E:/Comfy")
        self.assertEqual(cfg.comfy_python, "D:/from-file/python.exe")
        self.assertEqual(cfg.extra_args, ["--lowvram"])

    def test_invalid_json(self) -> None:
        self.config_path.write_text("{", encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config()

    def test_command_adds_port_and_listen_unless_already_set(self) -> None:
        cfg = load_config()
        root = Path(self._tmp.name) / "comfy"
        root.mkdir()
        python = root / "python.exe"
        python.write_text("", encoding="utf-8")
        (root / "main.py").write_text("print('comfy')\n", encoding="utf-8")
        os.environ["GENPULSE_COMFY_DIR"] = str(root)
        os.environ["GENPULSE_COMFY_PYTHON"] = str(python)
        os.environ["GENPULSE_COMFY_URL"] = "http://192.168.1.20:8190"
        command = build_comfy_command(load_config())
        self.assertEqual(command[:3], [str(python), "-X", "utf8"])
        self.assertEqual(command[5], str(root / "main.py"))
        self.assertIn("--disable-auto-launch", command)
        self.assertIn("--enable-manager", command)
        self.assertEqual(command[-4:], ["--port", "8190", "--listen", "192.168.1.20"])

        os.environ["GENPULSE_EXTRA_ARGS"] = "--port 8188 --listen 0.0.0.0"
        command = build_comfy_command(load_config())
        self.assertNotIn("8190", command)
        self.assertEqual(command.count("--listen"), 1)
        self.assertEqual(command.count("--port"), 1)

    @unittest.skipUnless(sys.platform == "win32", "Windows DLL search behavior")
    def test_comfy_launch_clears_inherited_dll_directory(self) -> None:
        root = Path(self._tmp.name) / "comfy"
        root.mkdir()
        (root / "main.py").write_text(
            "import ctypes, json, sys\n"
            "directory = ctypes.create_unicode_buffer(32768)\n"
            "ctypes.windll.kernel32.GetDllDirectoryW(len(directory), directory)\n"
            "print(json.dumps([directory.value, __name__, sys.argv[1:]]))\n",
            encoding="utf-8",
        )
        os.environ["GENPULSE_COMFY_DIR"] = str(root)
        os.environ["GENPULSE_COMFY_PYTHON"] = sys.executable
        os.environ["GENPULSE_EXTRA_ARGS"] = "--test-option"
        command = build_comfy_command(load_config())
        parent = (
            "import ctypes, subprocess, sys; "
            "assert ctypes.windll.kernel32.SetDllDirectoryW(sys.argv[1]); "
            "sys.exit(subprocess.call(sys.argv[2:]))"
        )
        result = subprocess.run(
            [sys.executable, "-c", parent, str(root), *command],
            cwd=root, capture_output=True, text=True, timeout=30, check=True,
        )
        self.assertEqual(json.loads(result.stdout),
                         ["", "__main__", ["--test-option", "--enable-manager", "--disable-auto-launch"]])

    def test_config_error_names_the_missing_piece(self) -> None:
        cfg = load_config()
        self.assertIn("comfy_dir", comfy_config_error(cfg) or "")
        root = Path(self._tmp.name) / "empty"
        root.mkdir()
        os.environ["GENPULSE_COMFY_DIR"] = str(root)
        os.environ["GENPULSE_COMFY_PYTHON"] = str(root / "missing.exe")
        message = comfy_config_error(load_config()) or ""
        self.assertIn("main.py", message)


class EnsureComfyTests(_ConfigEnv):
    def _install_fake_comfy(self) -> None:
        root = Path(self._tmp.name) / "comfy"
        root.mkdir()
        python = root / "python.exe"
        python.write_text("", encoding="utf-8")
        (root / "main.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        os.environ["GENPULSE_COMFY_DIR"] = str(root)
        os.environ["GENPULSE_COMFY_PYTHON"] = str(python)

    def test_skips_spawn_when_already_up(self) -> None:
        self._install_fake_comfy()

        def explode(_cfg):
            raise AssertionError("should not spawn")

        ensure_comfy(probe=lambda _url: True, spawn=explode, pause=lambda: None)

    def test_reports_a_process_that_exits(self) -> None:
        self._install_fake_comfy()

        class Dead:
            def poll(self):
                return 3

        with self.assertRaises(ComfyError) as caught:
            ensure_comfy(timeout_s=5, probe=lambda _url: False, spawn=lambda _cfg: Dead(), pause=lambda: None)
        self.assertIn("exited with code 3", str(caught.exception))

    def test_waits_until_the_port_answers(self) -> None:
        self._install_fake_comfy()
        calls = {"n": 0}

        def probe(_url: str) -> bool:
            calls["n"] += 1
            return calls["n"] >= 3

        class Alive:
            def poll(self):
                return None

        ensure_comfy(timeout_s=5, probe=probe, spawn=lambda _cfg: Alive(), pause=lambda: None)
        self.assertGreaterEqual(calls["n"], 3)

    def test_reports_wait_seconds_until_comfy_answers(self) -> None:
        self._install_fake_comfy()
        notes: list[str] = []
        calls = {"n": 0}

        def probe(_url: str) -> bool:
            calls["n"] += 1
            return calls["n"] >= 5

        class Alive:
            def poll(self):
                return None

        ensure_comfy(
            timeout_s=5,
            probe=probe,
            spawn=lambda _cfg: Alive(),
            pause=lambda: None,
            report=notes.append,
        )
        self.assertIn("Checking ComfyUI...", notes)
        self.assertIn("Starting ComfyUI...", notes)
        self.assertTrue(any(note.startswith("Waiting for ComfyUI (") for note in notes))
        self.assertEqual(notes[-1], "ComfyUI is running")


class PulseStatusTests(unittest.TestCase):
    def test_pulse_ready_text_and_translation(self) -> None:
        from daemon import status_messages as messages

        for message in (messages.PULSE_READY, messages.PULSE_READY_NO_INPUTS):
            self.assertEqual(message.english, "Connection alive and beeping.")
            self.assertEqual(message.spanish, "Tenemos pulso, conexión viva y latiendo.")

    def test_open_button_uses_pulse_only_after_workflow_ready(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from core import status_messages as core_status
        from daemon import status_messages as messages
        from daemon.jobs import JobStore

        for action, files, expected in (
            ("open", [{"slot": "__output__"}], messages.PULSE_READY_NO_INPUTS),
            ("send", [{"slot": "Source1"}], messages.PULSE_READY),
        ):
            with self.subTest(action=action):
                store = JobStore()
                store._set("pulse", "queued", messages.CHECK_PULSE.code)
                seen = []

                def ensure(*, report):
                    report(core_status.StatusText(core_status.CHECK_RUNNING))
                    seen.append(store.get("pulse").message)
                    report(core_status.StatusText(core_status.COMFY_RUNNING))
                    seen.append(store.get("pulse").message)

                def ready(*_args, **_kwargs):
                    seen.append(store.get("pulse").message)

                with patch("daemon.jobs.ensure_comfy", side_effect=ensure), \
                        patch("daemon.jobs.browser_is_open", return_value=False), \
                        patch("daemon.jobs.open_comfy_window", return_value="window"), \
                        patch("daemon.jobs.UiBridge", return_value=SimpleNamespace(ready_warning="")), \
                        patch.object(store, "_prepare_inputs", return_value=(files, "aces")), \
                        patch.object(store, "_wait_bridge_ready", side_effect=ready), \
                        patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="en")):
                    result = getattr(store, "_execute_" + action)("pulse", {"session_id": "node"})
                self.assertEqual(seen[0], "Checking for pulse...")
                self.assertEqual(seen[1], "ComfyUI is running")
                self.assertNotIn("alive", seen[-1])
                self.assertEqual(messages.status_code(result), expected.code)
                self.assertEqual(messages.localize_job_message(result, "en"), expected.english)
                self.assertEqual(messages.localize_job_message(result, "es"), expected.spanish)

    def test_open_initial_status_does_not_change_update(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from daemon.jobs import JobStore

        with patch("daemon.jobs.threading.Thread.start"), \
                patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="en")):
            store = JobStore()
            self.assertEqual(store.open({"key": "open"}).message, "Checking for pulse...")
            self.assertEqual(store.send({"key": "send"}).message, "Checking for pulse...")
            self.assertEqual(store.update({"key": "update"}).message, "Checking ComfyUI...")

    def test_close_only_reports_time_of_death_after_confirmed_shutdown(self) -> None:
        from contextlib import contextmanager
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import patch
        from core import comfy_launch, status_messages as messages
        from daemon.status_messages import localize_job_message

        for confirmed, terminated in ((True, True), (False, True), (True, False)):
            with self.subTest(confirmed=confirmed, terminated=terminated):
                @contextmanager
                def witness(_url, _pid):
                    yield lambda: confirmed

                with patch("core.browser_window.session_has_other_users", return_value=False), \
                        patch("core.browser_window.close_comfy_window", return_value=True), \
                        patch("core.browser_window.browser_is_open", return_value=False), \
                        patch.object(comfy_launch, "load_config", return_value=SimpleNamespace(
                            comfy_url="http://127.0.0.1:8188")), \
                        patch.object(comfy_launch, "_listening_pid", return_value=100), \
                        patch.object(comfy_launch, "_terminate_child", return_value=terminated), \
                        patch.object(comfy_launch, "_terminate_pid", return_value=False), \
                        patch.object(comfy_launch, "datetime") as clock, \
                        patch.object(comfy_launch, "_watch_local_server", side_effect=witness):
                    clock.now.return_value = datetime(2026, 12, 17, 20, 38, 47)
                    result = comfy_launch.stop_comfy("node")
                expected = messages.COMFY_STOPPED if confirmed and terminated else messages.COMFY_STOP_UNCONFIRMED
                self.assertEqual(result.code, expected.code)
                values = result.values
                self.assertEqual(localize_job_message(result, "en"), expected.english.format(**values))
                self.assertEqual(localize_job_message(result, "es"), expected.spanish.format(**values))
                if confirmed and terminated:
                    self.assertEqual(str(result), "Checking for pulse... Time of death: 20:38:47.")

    def test_remote_server_and_unreachable_local_server_cannot_be_confirmed(self) -> None:
        from unittest.mock import patch
        from core.comfy_launch import _watch_local_server

        with patch("core.comfy_launch.sys.platform", "win32"), \
                patch("core.comfy_launch.comfy_reachable", return_value=False):
            with _watch_local_server("http://127.0.0.1:8188", 100) as stopped:
                self.assertFalse(stopped())
        with _watch_local_server("http://192.0.2.1:8188", 100) as stopped:
            self.assertFalse(stopped())

    def test_local_shutdown_witness_requires_process_exit_and_closed_endpoint(self) -> None:
        from unittest.mock import MagicMock, patch
        from core import comfy_launch

        kernel = MagicMock()
        kernel.OpenProcess.return_value = 123
        with patch.object(comfy_launch.sys, "platform", "win32"), \
                patch.object(comfy_launch.ctypes, "WinDLL", return_value=kernel, create=True), \
                patch.object(comfy_launch, "comfy_reachable", return_value=True), \
                patch.object(comfy_launch, "_listening_pids") as listeners:
            with comfy_launch._watch_local_server("http://127.0.0.1:8188", 100) as stopped:
                kernel.WaitForSingleObject.return_value = 258
                self.assertFalse(stopped())
                listeners.assert_not_called()
                kernel.WaitForSingleObject.return_value = 0
                listeners.return_value = [456]
                self.assertFalse(stopped())
                listeners.return_value = None
                self.assertFalse(stopped())
                listeners.return_value = []
                self.assertTrue(stopped())
            kernel.CloseHandle.assert_called_once_with(123)

    def test_listener_check_includes_all_local_addresses_and_requires_valid_output(self) -> None:
        from unittest.mock import patch
        from core.comfy_launch import _listening_pids

        other = "TCP 0.0.0.0:135 0.0.0.0:0 LISTENING 4"
        with patch("core.comfy_launch.subprocess.check_output") as netstat:
            netstat.return_value = other
            self.assertEqual(_listening_pids(8188), [])
            netstat.return_value = other + "\nTCP [::]:8188 [::]:0 LISTENING 4"
            self.assertEqual(_listening_pids(8188), [4])
            netstat.return_value = other + "\nTCP 127.0.0.1:8188 0.0.0.0:0 LISTENING ?"
            self.assertIsNone(_listening_pids(8188))
            netstat.return_value = ""
            self.assertIsNone(_listening_pids(8188))
            netstat.side_effect = OSError("netstat unavailable")
            self.assertIsNone(_listening_pids(8188))

    def test_workflow_failure_does_not_report_pulse_ready(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from daemon.jobs import JobStore

        store = JobStore()
        store._set("pulse-fail", "queued", "job.check_pulse")
        with patch("daemon.jobs.ensure_comfy"), \
                patch("daemon.jobs.browser_is_open", return_value=False), \
                patch("daemon.jobs.open_comfy_window", return_value="window"), \
                patch("daemon.jobs.UiBridge", return_value=SimpleNamespace()), \
                patch.object(store, "_prepare_inputs", return_value=([{"slot": "Source1"}], "aces")), \
                patch.object(store, "_wait_bridge_ready", side_effect=ComfyError("workflow failed")):
            with self.assertRaisesRegex(ComfyError, "workflow failed"):
                store._execute_send("pulse-fail", {"session_id": "node"})
        self.assertNotIn("alive", store.get("pulse-fail").message)


class BrowserWindowTests(unittest.TestCase):
    def test_chromium_opens_an_app_window(self) -> None:
        from core.browser_window import browser_launch_args

        args = browser_launch_args(r"C:\Chrome\chrome.exe", "http://127.0.0.1:8188")
        self.assertEqual(args[0], r"C:\Chrome\chrome.exe")
        self.assertTrue(any(str(item).startswith("--user-data-dir=") for item in args))
        self.assertIn("--app=http://127.0.0.1:8188", args)

    def test_session_url_adds_query_params(self) -> None:
        from core.browser_window import build_session_url

        url = build_session_url(
            "http://127.0.0.1:8188",
            "abc-123",
            "Node One",
            window_id="window-1",
        )
        self.assertIn("genpulse_session=abc-123", url)
        self.assertIn("genpulse_label=Node+One", url)
        self.assertIn("genpulse_window=window-1", url)

    def test_firefox_opens_a_new_window(self) -> None:
        from core.browser_window import browser_launch_args

        args = browser_launch_args(r"C:\Mozilla Firefox\firefox.exe", "http://127.0.0.1:8188")
        self.assertEqual(args, [r"C:\Mozilla Firefox\firefox.exe", "-new-window", "http://127.0.0.1:8188"])

    def test_window_icon_png_is_available(self) -> None:
        from core.browser_window import window_icon_png

        icon = window_icon_png()
        self.assertIsNotNone(icon)
        self.assertEqual(icon.name, "studio.burp.genpulse.GenPulseNode.png")
        self.assertGreater(icon.stat().st_size, 0)

    def test_browser_is_closed_until_a_window_is_remembered(self) -> None:
        import core.browser_window as browser_window

        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
        self.assertFalse(browser_window.browser_is_open())

    def test_browser_session_does_not_fall_back_to_another_session(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        class User32:
            @staticmethod
            def IsWindow(hwnd):
                return hwnd == 123

        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._shared_window = None
            browser_window._sessions["other-node"] = browser_window.BrowserWindow("other-window", 123)
        try:
            with patch.object(browser_window, "_user32", return_value=User32()):
                self.assertFalse(browser_window.browser_is_open("this-node"))
                self.assertTrue(browser_window.browser_is_open("other-node"))
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_nodes_share_the_primary_window_and_fallback_stays_separate(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._shared_window = None
        try:
            with patch.object(browser_window.sys, "platform", "linux"), \
                    patch("webbrowser.open") as open_browser:
                first = browser_window.open_comfy_window("http://127.0.0.1:8188", "node-1")
                second = browser_window.open_comfy_window("http://127.0.0.1:8188", "node-2")
                fallback = browser_window.open_comfy_window(
                    "http://127.0.0.1:8188",
                    "legacy-node",
                    force_new=True,
                )
                third = browser_window.open_comfy_window("http://127.0.0.1:8188", "node-3")

                self.assertEqual(first, second)
                self.assertEqual(first, third)
                self.assertNotEqual(first, fallback)
                self.assertEqual(open_browser.call_count, 2)
                self.assertEqual(browser_window.session_window_id("node-2"), first)
                self.assertEqual(browser_window.session_window_id("legacy-node"), fallback)
                self.assertIn("genpulse_fallback=1", open_browser.call_args_list[1].args[0])
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_closing_fallback_does_not_close_shared_window(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        class User32:
            def __init__(self) -> None:
                self.closed: list[int] = []

            @staticmethod
            def IsWindow(hwnd):
                return hwnd in (10, 20)

            def PostMessageW(self, hwnd, _message, _wparam, _lparam):
                self.closed.append(hwnd)
                return True

        primary = browser_window.BrowserWindow("primary", 10)
        fallback = browser_window.BrowserWindow("fallback", 20, True)
        fake_user32 = User32()
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions.update(
                {"node-1": primary, "node-2": primary, "legacy-node": fallback}
            )
            browser_window._windows.update(
                {"primary": primary, "fallback": fallback}
            )
            browser_window._shared_window = primary
        try:
            with patch.object(browser_window.sys, "platform", "win32"), \
                    patch.object(browser_window, "_prepare_window_close", return_value=True), \
                    patch.object(browser_window, "_user32", return_value=fake_user32):
                self.assertFalse(browser_window.close_comfy_window("node-1"))
                self.assertTrue(browser_window.browser_is_open("node-1"))
                self.assertTrue(browser_window.close_comfy_window("legacy-node"))
                self.assertTrue(browser_window.browser_is_open("node-2"))
            self.assertEqual(fake_user32.closed, [20])
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_close_confirmation_must_be_suppressed_before_closing(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        class User32:
            closed: list[int] = []

            @staticmethod
            def IsWindow(hwnd):
                return hwnd == 10

            def PostMessageW(self, hwnd, _message, _wparam, _lparam):
                self.closed.append(hwnd)
                return True

        window = browser_window.BrowserWindow("window-1", 10)
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions["node-1"] = window
            browser_window._windows[window.window_id] = window
            browser_window._shared_window = window
        try:
            with patch.object(browser_window.sys, "platform", "win32"), \
                    patch.object(browser_window, "_prepare_window_close", return_value=False), \
                    patch.object(browser_window, "_user32", return_value=User32()):
                self.assertFalse(browser_window.close_comfy_window("node-1"))
                self.assertTrue(browser_window.browser_is_open("node-1"))
            self.assertEqual(User32.closed, [])
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_prepare_close_waits_for_frontend_acknowledgment(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        class Client:
            def __init__(self) -> None:
                self.ready = iter((False, True))
                self.prepared: list[tuple[str, dict]] = []

            def post_json(self, path, payload):
                self.prepared.append((path, payload))
                return {"ok": True}

            def get_json(self, _path):
                return {"ready": next(self.ready)}

        client = Client()
        with patch("core.paths.comfy_url", return_value="http://127.0.0.1:8188"), \
                patch("core.comfy_client.ComfyClient", return_value=client), \
                patch.object(browser_window.time, "sleep"):
            self.assertTrue(browser_window._prepare_window_close("window-1", timeout_s=1))

        self.assertEqual(len(client.prepared), 1)
        self.assertEqual(client.prepared[0][0], "/genpulse/prepare-close")
        self.assertEqual(client.prepared[0][1]["window_id"], "window-1")

    def test_reconcile_closes_only_windows_with_no_registered_workflows(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        shared = browser_window.BrowserWindow("shared", 10)
        idle = browser_window.BrowserWindow("idle", 20, True)
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions.update({
                "node-1": shared,
                "node-2": shared,
                "legacy-node": idle,
            })
            browser_window._windows.update({"shared": shared, "idle": idle})
            browser_window._shared_window = shared
        try:
            with patch.object(browser_window.sys, "platform", "linux"):
                self.assertEqual(
                    browser_window.reconcile_workflow_sessions(
                        {"shared": {"node-2", "node-3"}, "idle": set()}
                    ),
                    ["idle"],
                )
                self.assertFalse(browser_window.browser_is_open("node-1"))
                self.assertTrue(browser_window.browser_is_open("node-2"))
                self.assertTrue(browser_window.browser_is_open("node-3"))
                self.assertNotIn("idle", browser_window._windows)
                self.assertEqual(
                    browser_window.reconcile_workflow_sessions({"shared": set()}),
                    ["shared"],
                )
                self.assertFalse(browser_window.browser_is_open("node-2"))
                self.assertIsNone(browser_window._shared_window)
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_close_in_shared_window_closes_only_that_nodes_tab(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window
        import core.comfy_launch as comfy_launch

        window = browser_window.BrowserWindow("shared", 10)
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions.update({"node-1": window, "node-2": window})
            browser_window._windows[window.window_id] = window
            browser_window._shared_window = window
        try:
            with patch.object(browser_window.sys, "platform", "linux"), \
                    patch.object(browser_window, "_window_is_open", return_value=True), \
                    patch.object(browser_window, "close_comfy_window") as close_window:
                message = comfy_launch.stop_comfy("node-1")
                self.assertIn("remains open for other nodes", message)
                self.assertIn("Closed this node's", message)
                close_window.assert_not_called()
                self.assertFalse(browser_window.browser_is_open("node-1"))
                self.assertTrue(browser_window.browser_is_open("node-2"))
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_close_session_tab_waits_for_frontend_to_unregister(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        class Client:
            def __init__(self) -> None:
                self.posts: list[tuple[str, dict]] = []
                self.open = iter((True, False))

            def post_json(self, path, payload):
                self.posts.append((path, payload))
                return {"ok": True}

            def get_json(self, _path):
                return {"open": next(self.open)}

        window = browser_window.BrowserWindow("shared", 10)
        client = Client()
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions.update({"node-1": window, "node-2": window})
            browser_window._windows[window.window_id] = window
        try:
            with patch.object(browser_window.sys, "platform", "win32"), \
                    patch.object(browser_window, "_window_is_open", return_value=True), \
                    patch("core.paths.comfy_url", return_value="http://127.0.0.1:8188"), \
                    patch("core.comfy_client.ComfyClient", return_value=client), \
                    patch.object(browser_window.time, "sleep"):
                self.assertTrue(browser_window.close_session_tab("node-1"))
                self.assertFalse(browser_window.browser_is_open("node-1"))
                self.assertTrue(browser_window.browser_is_open("node-2"))
            self.assertEqual(client.posts[0][0], "/genpulse/close-session")
            self.assertEqual(client.posts[0][1], {"session_id": "node-1", "window_id": "shared"})
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_cancelled_tab_close_stops_polling_without_releasing_either_node(self) -> None:
        from unittest.mock import Mock, patch
        import core.browser_window as browser_window

        window = browser_window.BrowserWindow("shared", 10)
        client = Mock()
        client.post_json.return_value = {"ok": True}
        client.get_json.return_value = {"open": True, "close_error": "Closing cancelled"}
        with patch.dict(browser_window._sessions, {"node-1": window, "node-2": window}, clear=True), \
                patch.object(browser_window.sys, "platform", "win32"), \
                patch.object(browser_window, "_window_is_open", return_value=True), \
                patch("core.paths.comfy_url", return_value="http://127.0.0.1:8188"), \
                patch("core.comfy_client.ComfyClient", return_value=client), \
                patch.object(browser_window.time, "sleep") as sleep:
            self.assertFalse(browser_window.close_session_tab("node-1"))
            self.assertTrue(browser_window.browser_is_open("node-1"))
            self.assertTrue(browser_window.browser_is_open("node-2"))
            self.assertEqual(client.get_json.call_count, 1)
            sleep.assert_not_called()

    def test_releasing_last_session_drops_the_unused_shared_window(self) -> None:
        import core.browser_window as browser_window

        window = browser_window.BrowserWindow("shared", 10)
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions["node-1"] = window
            browser_window._windows[window.window_id] = window
            browser_window._shared_window = window
        try:
            self.assertTrue(browser_window.release_comfy_session("node-1", "shared"))
            self.assertIsNone(browser_window.session_window_id("node-1"))
            self.assertIsNone(browser_window._shared_window)
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None

    def test_releasing_session_keeps_window_used_by_another_node(self) -> None:
        from unittest.mock import patch
        import core.browser_window as browser_window

        window = browser_window.BrowserWindow("shared", 10)
        with browser_window._lock:
            browser_window._sessions.clear()
            browser_window._windows.clear()
            browser_window._sessions.update({"node-1": window, "node-2": window})
            browser_window._windows[window.window_id] = window
            browser_window._shared_window = window
        try:
            with patch.object(browser_window.sys, "platform", "linux"):
                self.assertTrue(browser_window.release_comfy_session("node-1", "shared"))
                self.assertEqual(browser_window.session_window_id("node-2"), "shared")
                self.assertEqual(browser_window._shared_window, window)
        finally:
            with browser_window._lock:
                browser_window._sessions.clear()
                browser_window._windows.clear()
                browser_window._shared_window = None


class InputOrderTests(unittest.TestCase):
    def test_slots_sort_by_number(self) -> None:
        from daemon.jobs import ordered_input_slots

        ordered = ordered_input_slots({"Image10": "c", "Image2": "b", "Image1": "a", "Empty": ""})
        self.assertEqual(ordered, ["Image1", "Image2", "Image10"])


class WorkflowTabFallbackTests(unittest.TestCase):
    def test_need_window_fallback_retargets_bridge_operations(self) -> None:
        from unittest.mock import patch
        from daemon.jobs import JobStore

        class Bridge:
            def __init__(self) -> None:
                self.armed_windows: list[str] = []
                self.states = iter(["need_window", "ready"])

            def arm(self, _files, **kwargs) -> int:
                self.armed_windows.append(kwargs["window_id"])
                return 1

            def wait_session_ready(self, _session_id, _window_id, timeout_s) -> str:
                return next(self.states)

        bridge = Bridge()
        store = JobStore()
        with patch("daemon.jobs.open_comfy_window", return_value="fallback-window") as open_window, \
                patch("daemon.jobs.comfy_url", return_value="http://127.0.0.1:8188"), \
                patch("daemon.jobs.time.sleep"):
            store._wait_bridge_ready(
                bridge,
                [],
                "node-session",
                "shared-window",
                "job-key",
            )

        self.assertEqual(bridge.armed_windows, ["shared-window", "fallback-window"])
        self.assertEqual(store.get("job-key").message_code, "job.waiting_workflow")
        open_window.assert_called_once_with(
            "http://127.0.0.1:8188",
            session_id="node-session",
            instance_label="GenPulse",
            force_new=True,
        )


class WorkflowRegistryTests(unittest.TestCase):
    def test_sync_removes_only_closed_sessions_for_its_window(self) -> None:
        from GenPulse import _registered, _sync_registered_sessions

        previous = dict(_registered)
        try:
            _registered.clear()
            _registered.update({
                "open-node": {"window_id": "window-a", "label": "Open"},
                "closed-node": {"window_id": "window-a", "label": "Closed"},
                "untracked-node": {"window_id": "window-a", "label": "Untracked"},
                "other-window": {"window_id": "window-b", "label": "Other"},
            })

            _sync_registered_sessions(
                "window-a",
                ["open-node"],
                ["open-node", "closed-node"],
            )

            self.assertIn("open-node", _registered)
            self.assertNotIn("closed-node", _registered)
            self.assertIn("untracked-node", _registered)
            self.assertIn("other-window", _registered)
        finally:
            _registered.clear()
            _registered.update(previous)

class ArmFileTests(unittest.TestCase):
    def test_sequence_descriptors_survive_arm_cleaning(self) -> None:
        from GenPulse import _files_from

        files = _files_from({
            "files": [
                {
                    "slot": "Image1",
                    "kind": "sequence",
                    "path": "C:/in/plate.1001.exr",
                    "pattern": "C:/in/plate.%04d.exr",
                    "first_frame": 1001,
                    "last_frame": 1010,
                    "padding": 4,
                    "io_pack": "aces",
                },
                {
                    "slot": "__output__",
                    "kind": "sequence_output",
                    "output_dir": "C:/out",
                    "pattern": "C:/out/plate.%04d.exr",
                    "start_number": 1001,
                },
                {"slot": "Image2", "kind": "image", "filename": "b.png", "io_pack": "aces"},
                {"slot": "Nope"},
            ]
        })

        self.assertEqual(len(files), 3)
        self.assertEqual(files[0]["kind"], "sequence")
        self.assertEqual(files[0]["path"], "C:/in/plate.1001.exr")
        self.assertEqual(files[0]["first_frame"], 1001)
        self.assertEqual(files[1]["slot"], "__output__")
        self.assertEqual(files[1]["output_dir"], "C:/out")
        self.assertEqual(files[2]["filename"], "b.png")
        self.assertTrue(files)


class SequencePlateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_cache = os.environ.get("GENPULSE_CACHE")
        self.previous_comfy = os.environ.get("GENPULSE_COMFY_DIR")
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GENPULSE_CACHE"] = self.tmp.name
        os.environ["GENPULSE_COMFY_DIR"] = str(Path(self.tmp.name) / "comfy")

    def tearDown(self) -> None:
        if self.previous_cache is None:
            os.environ.pop("GENPULSE_CACHE", None)
        else:
            os.environ["GENPULSE_CACHE"] = self.previous_cache
        if self.previous_comfy is None:
            os.environ.pop("GENPULSE_COMFY_DIR", None)
        else:
            os.environ["GENPULSE_COMFY_DIR"] = self.previous_comfy
        self.tmp.cleanup()

    def test_cbf_exr_roundtrip_keeps_size_and_pixels(self) -> None:
        try:
            from core.cbf import read_cbf_rgba, read_exr_rgba, write_rgba_exr
            import numpy as np
            import OpenEXR  # noqa: F401
        except ImportError:
            self.skipTest("OpenEXR not installed")
        frame = Frame(width=3, height=2, rgba=[0.25, 0.5, 0.75, 1.0] * 6)
        cbf = Path(self.tmp.name) / "plate.cbf"
        self.assertTrue(write_frame_atomic(cbf, frame))
        rgba = read_cbf_rgba(cbf)
        self.assertIsNotNone(rgba)
        assert rgba is not None
        self.assertEqual(rgba.shape, (2, 3, 4))
        exr = Path(self.tmp.name) / "plate.exr"
        self.assertTrue(write_rgba_exr(exr, rgba))
        back = read_exr_rgba(exr)
        self.assertIsNotNone(back)
        assert back is not None
        self.assertEqual(back.shape, (2, 3, 4))
        self.assertTrue(np.allclose(back, rgba))

    def test_prepare_sequence_slot_renames_exr_in_comfy_input_in_place(self) -> None:
        try:
            from core.cbf import write_rgba_exr
            from core.sequence_io import prepare_sequence_slot
            import numpy as np
            import OpenEXR  # noqa: F401
        except ImportError:
            self.skipTest("OpenEXR not installed")
        comfy_input = Path(self.tmp.name) / "ComfyUI" / "input"
        inbox = comfy_input / "genpulse_0000000000000001_Image1"
        inbox.mkdir(parents=True)
        rgba = np.zeros((2, 2, 4), dtype=np.float32)
        src = inbox / "12.exr"
        self.assertTrue(write_rgba_exr(src, rgba, uncompressed=True))
        from unittest.mock import patch

        with patch("core.sequence_io.comfy_input_root", return_value=comfy_input):
            described = prepare_sequence_slot(
                "0000000000000001",
                "Image1",
                str(inbox),
                {"first": 12, "last": 12, "start_number": 1001, "padding": 4},
            )
        dest = Path(described["path"])
        self.assertTrue(dest.is_file())
        self.assertFalse(src.exists())


class ExecutionErrorTests(unittest.TestCase):
    def test_names_the_node_and_its_message(self) -> None:
        from core.comfy_client import execution_error_message

        messages = [
            ["execution_start", {"prompt_id": "abc"}],
            ["execution_error", {
                "node_id": "10",
                "node_type": "GrokVideoNode",
                "exception_message": "Unauthorized: Please login first to use this node.\n",
            }],
        ]
        self.assertEqual(
            execution_error_message(messages),
            "GrokVideoNode: Unauthorized: Please login first to use this node.",
        )


if __name__ == "__main__":
    unittest.main()
