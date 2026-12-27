# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from daemon.jobs import Job, JobStore
from daemon.pipe_server import handle_request


class DummyStore:
    def __init__(self) -> None:
        self.queued = None

    def send(self, request):
        self.queued = request
        return Job(key=str(request.get("key") or ""), status="queued", message="uploading the frame to ComfyUI")

    def open(self, request):
        self.queued = request
        return Job(key=str(request.get("key") or ""), status="queued", message="Opening ComfyUI...")

    def update(self, request):
        self.queued = request
        return Job(key=str(request.get("key") or ""), status="queued", message="Updating inputs...")

    def stop(self):
        return "Stopped active and queued ComfyUI jobs. ComfyUI remains open."

    def get(self, key):
        if key == "abc":
            return Job(key=key, status="running", message="talking to ComfyUI")
        return Job(key=key, status="unknown", message="nothing queued for this key")


class ProtocolTests(unittest.TestCase):
    def test_rejects_bad_version(self) -> None:
        reply = handle_request(DummyStore(), {"v": 99, "cmd": "status", "key": "x"})
        self.assertEqual(reply["status"], "error")

    def test_unknown_cmd(self) -> None:
        reply = handle_request(DummyStore(), {"v": 1, "cmd": "explode"})
        self.assertEqual(reply["status"], "error")

    def test_close_replies_without_a_job(self) -> None:
        class Store(DummyStore):
            def close_comfy(self, session_id=None) -> str:
                return "Closed ComfyUI"

        from unittest.mock import patch

        with patch("daemon.pipe_server._refresh_workflow_sessions") as refresh:
            reply = handle_request(Store(), {"v": 1, "cmd": "close", "session_id": "default"})

        self.assertEqual(reply["status"], "done")
        self.assertEqual(reply["message"], "Closed ComfyUI")
        refresh.assert_called_once_with(force=True)

    def test_keyed_close_is_queued_without_waiting_for_a_native_confirmation(self) -> None:
        from unittest.mock import patch

        store = JobStore()
        with patch("daemon.jobs.threading.Thread.start"), patch("daemon.jobs.stop_comfy") as stop:
            response = handle_request(store, {
                "v": 2, "cmd": "close", "key": "close-key", "session_id": "node-a",
            })
        self.assertEqual(response["status"], "queued")
        self.assertEqual(store.get("close-key").status, "queued")
        stop.assert_not_called()

    def test_deleted_node_release_waits_for_its_open_job(self) -> None:
        import threading
        from unittest.mock import patch

        store = JobStore()
        started = threading.Event()
        finish_open = threading.Event()
        closed = threading.Event()

        def open_job(_key, _request):
            started.set()
            self.assertTrue(finish_open.wait(3))
            return "opened"

        with patch("daemon.pipe_server._refresh_workflow_sessions"), \
                patch("daemon.jobs.browser_is_open", return_value=True), \
                patch.object(store, "close_comfy", side_effect=lambda _sid: closed.set() or "closed"):
            store._start({"key": "open", "session_id": "node-a"}, open_job, "opening")
            self.assertTrue(started.wait(2))
            store.close({"key": "release", "session_id": "node-a", "release": True})
            try:
                self.assertFalse(closed.wait(0.1))
            finally:
                finish_open.set()
            self.assertTrue(closed.wait(2))
            self.assertTrue(store._jobs["release"].finished.wait(2))

    def test_deleted_node_without_open_session_does_not_stop_server(self) -> None:
        from unittest.mock import patch

        store = JobStore()
        with patch("daemon.pipe_server._refresh_workflow_sessions"), \
                patch("daemon.jobs.browser_is_open", return_value=False), \
                patch.object(store, "close_comfy") as close:
            store.close({"key": "release", "session_id": "node-a", "release": True})
            self.assertTrue(store._jobs["release"].finished.wait(2))
        close.assert_not_called()
        self.assertEqual(store.get("release").status, "done")

    def test_close_waits_for_prior_deleted_node_release(self) -> None:
        import threading
        from unittest.mock import patch

        store = JobStore()
        releasing = threading.Event()
        finish_release = threading.Event()
        next_close = threading.Event()

        def close(sid):
            if sid == "deleted":
                releasing.set()
                self.assertTrue(finish_release.wait(3))
            else:
                next_close.set()
            return "closed"

        with patch("daemon.pipe_server._refresh_workflow_sessions"), \
                patch("daemon.jobs.browser_is_open", return_value=True), \
                patch.object(store, "close_comfy", side_effect=close):
            store.close({"key": "release", "session_id": "deleted", "release": True})
            self.assertTrue(releasing.wait(2))
            store.close({"key": "close", "session_id": "new"})
            try:
                self.assertFalse(next_close.wait(0.1))
            finally:
                finish_release.set()
            self.assertTrue(next_close.wait(2))
            self.assertTrue(store._jobs["close"].finished.wait(2))

    def test_stop_replies_without_closing_comfyui(self) -> None:
        reply = handle_request(DummyStore(), {"v": 2, "cmd": "stop"})
        self.assertEqual(reply["status"], "done")
        self.assertIn("ComfyUI remains open", reply["message"])

    def test_stop_reply_preserves_status_code(self) -> None:
        from unittest.mock import patch
        from daemon import status_messages as messages

        with patch.object(DummyStore, "stop", return_value=messages.StatusText(messages.STOPPED_JOBS)):
            reply = handle_request(DummyStore(), {"v": 2, "cmd": "stop"})
        self.assertEqual(reply["message_code"], "job.stopped_jobs")
        self.assertEqual(reply["message"], "Jobs stopped; ComfyUI stays open.")

    def test_job_store_stop_cancels_active_jobs_and_interrupts_comfy(self) -> None:
        from unittest.mock import call, patch

        store = JobStore()
        job = store._set("active", "running", "working")
        with (
            patch("daemon.jobs.ComfyClient.post") as post,
            patch("daemon.jobs.comfy_url", return_value="http://127.0.0.1:8188"),
        ):
            message = store.stop()

        self.assertTrue(job.cancel_event.is_set())
        self.assertIn("ComfyUI stays open", message)
        self.assertEqual(
            post.call_args_list,
            [
                call("/interrupt", {}),
                call("/queue", {"clear": True}),
            ],
        )

    def test_close_refreshes_node_status_before_closing(self) -> None:
        from unittest.mock import patch

        events = []

        class Store(DummyStore):
            def close_comfy(self, session_id=None) -> str:
                events.append("close")
                return "Closed ComfyUI"

        def refresh(**_kwargs):
            events.append("refresh")

        with patch("daemon.pipe_server._refresh_workflow_sessions", side_effect=refresh):
            reply = handle_request(Store(), {"v": 1, "cmd": "close", "session_id": "default"})

        self.assertEqual(reply["status"], "done")
        self.assertEqual(events, ["refresh", "close"])

    def test_session_refresh_flag_forces_registry_refresh(self) -> None:
        from unittest.mock import patch

        with patch("daemon.pipe_server._refresh_workflow_sessions") as refresh, \
                patch("core.browser_window.browser_is_open", return_value=False):
            reply = handle_request(
                DummyStore(), {"v": 1, "cmd": "session", "session_id": "n1", "refresh": True}
            )
            handle_request(DummyStore(), {"v": 1, "cmd": "session", "session_id": "n1"})

        self.assertEqual(reply["message"], "closed")
        self.assertEqual(
            [call.kwargs for call in refresh.call_args_list],
            [{"force": True, "strict": True}, {"force": False, "strict": False}],
        )

    def test_health_distinguishes_connection_loss_from_timeout(self) -> None:
        from unittest.mock import patch
        import requests

        with patch("core.paths.comfy_url", return_value="http://127.0.0.1:8188"), \
                patch("daemon.pipe_server.requests.get") as get:
            get.return_value.status_code = 200
            self.assertEqual(handle_request(DummyStore(), {"v": 2, "cmd": "health"})["message"],
                             "reachable")
            get.return_value.status_code = 503
            self.assertEqual(handle_request(DummyStore(), {"v": 2, "cmd": "health"})["status"],
                             "error")
            get.side_effect = requests.ConnectionError("connection refused")
            self.assertEqual(handle_request(DummyStore(), {"v": 2, "cmd": "health"})["message"],
                             "unreachable")
            get.side_effect = requests.ConnectTimeout("timeout")
            self.assertEqual(handle_request(DummyStore(), {"v": 2, "cmd": "health"})["status"],
                             "error")

    def test_status_unknown_key(self) -> None:
        reply = handle_request(DummyStore(), {"v": 1, "cmd": "status", "key": "missing"})
        self.assertEqual(reply["status"], "unknown")

    def test_status_known_key(self) -> None:
        reply = handle_request(DummyStore(), {"v": 1, "cmd": "status", "key": "abc"})
        self.assertEqual(reply["status"], "running")

    def test_status_reports_message_code_without_losing_text(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from daemon import status_messages

        store = JobStore()
        with patch("daemon.jobs.load_config", return_value=SimpleNamespace(language="en")):
            store._set("coded", "running", status_messages.CHECK_SESSION.code)
        reply = handle_request(store, {"v": 1, "cmd": "status", "key": "coded"})
        self.assertEqual(reply["message"], "Checking ComfyUI session...")
        self.assertEqual(reply["message_code"], status_messages.CHECK_SESSION.code)
        store._set("coded", "error", "External error")
        reply = handle_request(store, {"v": 1, "cmd": "status", "key": "coded"})
        self.assertEqual(reply["message"], "External error")
        self.assertEqual(reply["message_code"], "")

    def test_send_replies_immediately(self) -> None:
        store = DummyStore()
        reply = handle_request(
            store,
            {"v": 1, "cmd": "send", "key": "k1", "inputs": {"Image1": "frame.cbf"}},
        )
        self.assertEqual(reply["status"], "queued")
        self.assertEqual(store.queued["key"], "k1")

    def test_save_result_replies_immediately(self) -> None:
        from unittest.mock import patch

        store = JobStore()
        with patch("daemon.jobs.threading.Thread.start"):
            reply = handle_request(
                store,
                {"v": 2, "cmd": "save_result", "key": "save1", "dest_root": "D:/out"},
            )
        self.assertEqual(reply["status"], "queued")
        self.assertEqual(reply["message"], "Finding ComfyUI result...")

    def test_removed_get_result_command_is_rejected(self) -> None:
        store = DummyStore()
        reply = handle_request(store, {"v": 1, "cmd": "fetch", "key": "k2"})
        self.assertEqual(reply["status"], "error")
        self.assertIsNone(store.queued)

    def test_warm_replies_immediately(self) -> None:
        class Store(DummyStore):
            def warm(self, request):
                self.queued = request
                return Job(key="", status="queued", message="Starting ComfyUI...")

        store = Store()
        reply = handle_request(store, {"v": 2, "cmd": "warm", "session_id": "node-a"})
        self.assertEqual(reply["status"], "queued")
        self.assertEqual(reply["message"], "Starting ComfyUI...")
        self.assertEqual(store.queued["session_id"], "node-a")

    def test_warm_returns_while_comfy_is_still_starting(self) -> None:
        import threading
        from unittest.mock import patch

        started = threading.Event()
        release = threading.Event()
        calls: list[int] = []

        def boot() -> None:
            calls.append(1)
            started.set()
            self.assertTrue(release.wait(2))

        store = JobStore()
        with patch("daemon.jobs.ensure_comfy", side_effect=boot):
            job = store.warm({})
            self.assertEqual(job.status, "queued")
            self.assertEqual(job.message, "Starting ComfyUI...")
            self.assertTrue(started.wait(2))
            again = store.warm({})
            self.assertEqual(again.message, "ComfyUI is already starting")
            release.set()
            assert store._warm_thread is not None
            store._warm_thread.join(2)

        self.assertEqual(calls, [1])
        self.assertFalse(store.jobs_running())

    def test_open_and_update_reply_immediately(self) -> None:
        store = DummyStore()
        opened = handle_request(store, {"v": 1, "cmd": "open", "key": "k3", "inputs": {}})
        self.assertEqual(opened["status"], "queued")
        self.assertEqual(store.queued["cmd"], "open")
        updated = handle_request(
            store,
            {"v": 1, "cmd": "update", "key": "k4", "inputs": {"Image1": "a.cbf", "Image2": "b.cbf"}},
        )
        self.assertEqual(updated["status"], "queued")
        self.assertEqual(store.queued["inputs"]["Image2"], "b.cbf")

    def test_session_reports_the_window(self) -> None:
        reply = handle_request(DummyStore(), {"v": 1, "cmd": "session"})
        self.assertEqual(reply["status"], "done")
        self.assertEqual(reply["message"], "closed")
        self.assertFalse(reply["open"])

    def test_forced_session_check_reports_reconciliation_failure(self) -> None:
        from unittest.mock import patch
        from core.comfy_client import ComfyError

        with patch("daemon.pipe_server._refresh_workflow_sessions", side_effect=ComfyError("ComfyUI unavailable")):
            reply = handle_request(DummyStore(), {"v": 2, "cmd": "session", "refresh": True})
        self.assertEqual(reply["status"], "error")
        self.assertIn("ComfyUI unavailable", reply["message"])

    def test_forced_refresh_does_not_report_cached_open_when_comfy_is_down(self) -> None:
        from unittest.mock import patch
        from core.comfy_client import ComfyError

        with (
            patch("core.browser_window.session_windows", return_value={"window": {"node"}}),
            patch("core.browser_window.browser_is_open", return_value=True),
            patch("core.comfy_client.ComfyClient.get_json", side_effect=ComfyError("ComfyUI unavailable")),
        ):
            reply = handle_request(DummyStore(), {"v": 2, "cmd": "session", "session_id": "node", "refresh": True})
        self.assertEqual(reply["status"], "error")
        self.assertIn("ComfyUI unavailable", reply["message"])

    def test_session_status_reconciles_every_tracked_window(self) -> None:
        from unittest.mock import patch

        with patch(
                "core.browser_window.session_windows",
                return_value={"window-1": {"node-1"}, "window-2": {"node-2"}},
        ), \
                patch("core.browser_window.reconcile_workflow_sessions") as reconcile, \
                patch("core.browser_window.browser_is_open", return_value=False), \
                patch("core.paths.comfy_url", return_value="http://127.0.0.1:8188"), \
                patch(
                    "core.comfy_client.ComfyClient.get_json",
                    side_effect=[
                        {"window_id": "window-1", "session_ids": []},
                        {"window_id": "window-2", "session_ids": ["node-2"]},
                    ],
                ):
            reply = handle_request(
                DummyStore(),
                {"v": 1, "cmd": "session", "session_id": "node-1"},
            )

        self.assertEqual(reply["message"], "closed")
        reconcile.assert_called_once_with({
            "window-1": set(),
            "window-2": {"node-2"},
        })

    def test_job_store_releases_reservation_when_worker_cannot_start(self) -> None:
        from unittest.mock import patch

        store = JobStore()
        with patch(
            "daemon.jobs.threading.Thread.start",
            side_effect=RuntimeError("thread unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "thread unavailable"):
                store._start({"key": "failed"}, lambda key, request: "done", "queued")

        self.assertFalse(store.jobs_running())
        self.assertEqual(store.get("failed").status, "error")

    def test_pipe_frame_roundtrip_uses_a_private_handle(self) -> None:
        import msvcrt
        import os
        import struct
        import threading
        from ctypes import wintypes

        from daemon.pipe_server import _read_message, _write_exact, _write_message

        # FlushFileBuffers waits until the other end reads, so the writer
        # cannot run on this same thread.
        read_fd, write_fd = os.pipe()
        try:
            read = wintypes.HANDLE(msvcrt.get_osfhandle(read_fd))
            write = wintypes.HANDLE(msvcrt.get_osfhandle(write_fd))
            message = {"v": 1, "cmd": "status", "key": "abc"}
            writer = threading.Thread(target=_write_message, args=(write, message))
            writer.start()
            self.assertEqual(_read_message(read), message)
            writer.join(2)
            self.assertFalse(writer.is_alive())
            oversized = threading.Thread(
                target=_write_exact, args=(write, struct.pack("<I", (1 << 20) + 1))
            )
            oversized.start()
            with self.assertRaises(ValueError):
                _read_message(read)
            oversized.join(2)
            self.assertFalse(oversized.is_alive())
        finally:
            os.close(read_fd)
            os.close(write_fd)
