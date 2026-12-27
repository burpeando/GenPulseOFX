# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import os
import json
import tempfile
import threading
import time
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import GenPulse as extension
from core.comfy_client import ComfyError
from core.session_records import active_record, read_record, write_record, save_workflow_snapshot
from core.input_cache import cached_inputs, remember_inputs
from daemon.jobs import JobStore
from daemon.pipe_server import handle_request
from daemon.status_messages import status_code


class SessionRecordTests(unittest.TestCase):
    def test_completed_unsaved_outputs_follow_output_retention(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir, "GENPULSE_CONFIG": str(Path(temp_dir) / "config.json")}
        ), patch("daemon.jobs.comfy_reachable", return_value=False):
            root = Path(temp_dir)
            output = root / "comfy" / "output"
            output.mkdir(parents=True)
            (root / "config.json").write_text(json.dumps({
                "comfy_dir": str(root / "comfy"), "comfy_output_keep": 1,
            }), encoding="utf-8")
            workflow = {
                "extra": {"genpulse_session_id": "live-a"},
                "nodes": [{"id": 7, "properties": {"genpulse_role": "genpulse_save"}}],
            }
            prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
            store = JobStore()
            request = {
                "key": "save", "session_id": "live-a", "project_path": str(root / "shot.ntp"),
                "node_id": "node-a", "dest_root": str(root / "exports"),
                "plate_name": "Plate", "output_spec": {"kind": "image"}, "comfy_instance_id": "boot",
            }
            for number in (1, 2):
                result_id = f"run-{number}"
                (output / f"{result_id}.png").write_bytes(result_id.encode())
                history = {
                    "prompt": [number, result_id, prompt, {"extra_pnginfo": {"workflow": workflow}}, ["7"]],
                    "status": {"completed": True},
                    "outputs": {"7": {"images": [{"filename": f"{result_id}.png", "type": "output"}]}},
                }
                completed = {**request, "result_id": result_id, "history": history}
                if number == 2:
                    with patch("daemon.jobs.record_output_paths", side_effect=OSError("ledger failure")):
                        with self.assertRaisesRegex(OSError, "ledger failure"):
                            store.record_completed(completed)
                    self.assertEqual(read_record(request["project_path"], "node-a")["latest_run"]["id"], "run-1")
                    with patch("daemon.jobs.record_output_paths"), patch(
                        "core.session_records.os.fsync", side_effect=OSError("disk failure")
                    ):
                        with self.assertRaisesRegex(ComfyError, "disk failure"):
                            store.record_completed(completed)
                    self.assertEqual(read_record(request["project_path"], "node-a")["latest_run"]["id"], "run-1")
                    self.assertTrue((output / "run-1.png").is_file())
                store.record_completed(completed)
            self.assertFalse((output / "run-1.png").exists())
            self.assertTrue((output / "run-2.png").is_file())
            store._set("save", "running", "saving")
            store._execute_save("save", request)
            self.assertEqual(Path(store.get("save").plate_path).read_bytes(), b"run-2")

    def test_same_project_node_cannot_be_claimed_by_two_live_sessions(self) -> None:
        store = JobStore()
        first = {"project_path": "shot.ntp", "node_id": "node-a", "session_id": "live-a"}
        second = {**first, "session_id": "live-b"}
        identity = store._claim_owner(first)
        with self.assertRaisesRegex(ComfyError, "another Natron instance"):
            store._claim_owner(second)
        store._release_owner(identity)
        with patch("daemon.jobs.browser_is_open", return_value=True):
            with self.assertRaisesRegex(ComfyError, "another Natron instance"):
                store._claim_owner(second)
        with patch("daemon.jobs.browser_is_open", return_value=False):
            new_identity = store._claim_owner(second)
        store._release_owner(new_identity)
        with self.assertRaisesRegex(ComfyError, "superseded"):
            store._claim_owner(first)

    def test_restore_queries_and_applies_only_the_recorded_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir}
        ), patch("daemon.jobs.ensure_comfy"), patch(
            "daemon.jobs.browser_is_open", return_value=False
        ), patch("daemon.jobs.open_comfy_window", return_value="window-a"):
            project = str(Path(temp_dir) / "shot.ntp")
            workflow = {"nodes": [{"id": 42}]}
            write_record(project, "node-a", {"workflow": workflow}, 50)
            store = JobStore()
            query = {"v": 2, "cmd": "session_record", "project_path": project, "node_id": "node-a"}
            self.assertEqual(handle_request(store, query)["message"], "available")
            self.assertEqual(handle_request(store, {**query, "node_id": "node-b"})["message"], "none")
            request = {**query, "cmd": "restore", "key": "restore", "session_id": "live-a"}
            with patch.object(store, "_prepare_inputs", return_value=([], "aces")), patch.object(
                store, "_wait_bridge_ready"
            ) as ready:
                self.assertEqual(status_code(store._open_starter("restore", request)), "job.workflow_restored")
            self.assertEqual(ready.call_args.args[-1], workflow)
            with patch.object(store, "_prepare_inputs", return_value=([], "aces")), patch.object(
                store, "_wait_bridge_ready"
            ) as ready:
                message = store._open_starter("restore", {**request, "node_id": "node-b"})
            self.assertIn("could not recover workflow", message)
            self.assertIsNone(ready.call_args.args[-1])
            self.assertIn("unavailable", ready.call_args.kwargs["recovery_warning"])

    def test_pipe_retries_a_real_missing_listener_without_starting_a_daemon(self) -> None:
        from daemon import pipe_server

        name = r"\\.\pipe\genpulse-test-" + uuid.uuid4().hex
        failures = []

        def listen():
            try:
                time.sleep(0.15)
                handle = pipe_server.kernel32.CreateNamedPipeW(name, 3, 0, 1, 65536, 65536, 1000, None)
                store = types.SimpleNamespace(get=lambda _: types.SimpleNamespace(status="done", message="recorded"))
                pipe_server._serve_client(store, handle)
            except Exception as exc:
                failures.append(exc)

        thread = threading.Thread(target=listen, daemon=True)
        thread.start()
        with patch.object(extension, "_PIPE", name):
            reply = extension._daemon_request({"v": 2, "cmd": "status", "key": "isolated"})
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(reply["status"], "done")

    def test_permanent_recording_failure_keeps_previous_workflow_and_notifies(self) -> None:
        queue = types.SimpleNamespace(
            get_history=lambda **_: {"run": {"status": {"completed": True}}},
            get_current_queue=lambda: ([], []),
        )
        from unittest.mock import Mock
        server = types.SimpleNamespace(instance=types.SimpleNamespace(prompt_queue=queue, send_sync=Mock()))
        with patch.object(extension, "PromptServer", server), patch.object(
            extension, "_daemon_request", side_effect=OSError(2, "missing")
        ), self.assertLogs(level="ERROR"), patch.dict(extension._record_errors, {}, clear=True):
            extension._watch_completed_run("sid", "run", {"window_id": "window"})
            self.assertIn("output was generated", extension._record_errors["sid"])
            self.assertIn("previous saved workflow was kept", server.instance.send_sync.call_args.args[1]["message"])

    def test_invalid_or_unwritten_snapshot_does_not_replace_previous_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(os.environ, {"GENPULSE_CACHE": temp_dir}):
            project = str(Path(temp_dir) / "shot.ntp")
            previous = {"workflow": {"nodes": [{"id": 9}]}, "latest_run": {"id": "completed"}}
            write_record(project, "node", previous, 50)
            candidate = {"nodes": [{"id": 1, "type": "LoadImage"}],
                         "links": [], "extra": {"genpulse_session_id": "sid"}}
            with self.assertRaisesRegex(ComfyError, "invalid links"):
                save_workflow_snapshot(project, "node", "sid", {**candidate, "links": [[1, 1, 0, 99, 0, "IMAGE"]]}, 50)
            with patch("core.session_records.os.fsync", side_effect=OSError("disk failure")):
                with self.assertRaisesRegex(ComfyError, "disk failure"):
                    save_workflow_snapshot(project, "node", "sid", candidate, 50)
            self.assertNotIn("recovery_workflow", read_record(project, "node"))
            save_workflow_snapshot(project, "node", "sid", candidate, 50)
            record = read_record(project, "node")
            self.assertEqual(record["recovery_workflow"], candidate)
            self.assertEqual(record["workflow"], previous["workflow"])
            self.assertEqual(record["latest_run"]["id"], "completed")

    def test_prepared_cache_reuses_sparse_images_and_sequences_without_conversion(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = root / "config.json"
            config.write_text(json.dumps({"comfy_dir": str(root), "comfy_input_keep": 0}))
            request = {
                "project_path": str(root / "shot.ntp"), "node_id": "node",
                "input_identity": {"Source3": "still", "Source64": "sequence"}, "inputs": {},
                "io_format": "aces_exr", "fps": 24,
            }
            input_dir = root / "input"
            input_dir.mkdir()
            still = input_dir / "genpulse_1111111111111111_Source3_1.exr"
            still.write_bytes(b"prepared still")
            sequence = input_dir / "genpulse_2222222222222222_Source64"
            sequence.mkdir()
            frames = [sequence / f"plate.{number:04d}.exr" for number in (1, 2)]
            for frame in frames:
                frame.write_bytes(b"prepared sequence")
            items = [
                {"slot": "Source3", "kind": "image", "path": str(still), "filename": still.name,
                 "cache_key": "1111111111111111", "io_pack": "aces", "aces_exr": True},
                {"slot": "Source64", "kind": "sequence", "path": str(frames[0]),
                 "pattern": str(sequence / "plate.%04d.exr"), "first_frame": 1, "last_frame": 2,
                 "padding": 4, "cache_key": "2222222222222222", "io_pack": "aces"},
            ]
            with patch.dict(os.environ, {"GENPULSE_CACHE": str(root / "cache"), "GENPULSE_CONFIG": str(config)}):
                remember_inputs(request, items)
                self.assertEqual(set(cached_inputs(request)), {"Source3", "Source64"})
                with patch("daemon.jobs.resolve_io_pack", return_value={"id": "aces"}), patch(
                    "daemon.jobs.prepare_arm_files", side_effect=lambda key, req, staged, *args: staged
                ), patch("daemon.jobs.read_frame") as read, patch(
                    "daemon.jobs.frame_to_upload_bytes"
                ) as convert, patch("daemon.jobs.prepare_sequence_slot") as prepare, patch(
                    "daemon.jobs.write_comfy_input_file"
                ) as write:
                    reopened, _ = JobStore()._prepare_inputs("3333333333333333", request)
                self.assertEqual([item["slot"] for item in reopened], ["Source3", "Source64"])
                for operation in (read, convert, prepare, write):
                    operation.assert_not_called()
                query = {**request, "v": 2, "cmd": "input_cache"}
                self.assertEqual(handle_request(JobStore(), query)["missing_slots"], "")
                mixed = {
                    **request, "inputs": {"Source64": str(sequence)},
                    "input_identity": {"Source3": "still", "Source64": "changed sequence"},
                    "input_spec": {"Source64": {"kind": "sequence", "first": 1, "last": 2,
                                               "cache_key": "2222222222222222"}},
                }
                self.assertEqual(handle_request(JobStore(), {**mixed, "v": 2, "cmd": "input_cache"})["missing_slots"],
                                 "|Source64|")
                self.assertEqual(handle_request(JobStore(), {**mixed, "v": 2, "cmd": "input_cache",
                                                              "only_slot": 3})["missing_slots"], "")
                with patch("daemon.jobs.resolve_io_pack", return_value={"id": "aces"}), patch(
                    "daemon.jobs.prepare_arm_files", side_effect=lambda key, req, staged, *args: staged
                ), patch("daemon.jobs.read_frame") as read, patch(
                    "daemon.jobs.frame_to_upload_bytes"
                ) as convert, patch("daemon.jobs.prepare_sequence_slot", return_value=dict(items[1])) as prepare, patch(
                    "daemon.jobs.write_comfy_input_file"
                ) as write:
                    reopened, _ = JobStore()._prepare_inputs("3333333333333333", mixed)
                self.assertEqual([item["slot"] for item in reopened], ["Source3", "Source64"])
                self.assertEqual(prepare.call_args.args[1], "Source64")
                prepare.assert_called_once()
                for operation in (read, convert, write):
                    operation.assert_not_called()
                frames[1].unlink()
                self.assertEqual(set(cached_inputs(request)), {"Source3"})
                changed = {**request, "input_identity": {"Source3": "changed", "Source64": "sequence"}}
                self.assertEqual(cached_inputs(changed), {})
                still.write_bytes(b"changed cached file")
                self.assertEqual(cached_inputs(request), {})

    def test_unreadable_session_query_reports_recovery_instead_of_hiding_corruption(self) -> None:
        with patch("core.session_records.read_record", side_effect=ComfyError("corrupt record")):
            response = handle_request(JobStore(), {
                "v": 2, "cmd": "session_record", "project_path": "shot.ntp", "node_id": "node",
            })
        self.assertEqual(response["message"], "unreadable")
        self.assertIn("corrupt record", response["warning"])

    def test_records_are_scoped_and_eviction_does_not_remove_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir}
        ):
            root = Path(temp_dir)
            input_file = root / "input.exr"
            input_file.write_bytes(b"keep")
            project = str(root / "one.ntp")
            copy = str(root / "copy.ntp")
            write_record(project, "node-a", {"workflow": {"a": 1}}, 2)
            write_record(copy, "node-a", {"workflow": {"copy": 1}}, 2)
            self.assertEqual(read_record(project, "node-a")["workflow"], {"a": 1})
            self.assertEqual(read_record(copy, "node-a")["workflow"], {"copy": 1})
            self.assertIsNone(read_record(project, "node-b"))
            first = next((root / "sessions").glob("*.json"))
            os.utime(first, (1, 1))
            write_record(project, "node-b", {"workflow": {"b": 1}}, 2)
            self.assertEqual(len(list((root / "sessions").glob("*.json"))), 2)
            self.assertTrue(input_file.is_file())

    def test_active_records_are_protected_and_corruption_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir}
        ):
            project = str(Path(temp_dir) / "one.ntp")
            with active_record(project, "node-a"):
                write_record(project, "node-a", {"workflow": {}}, 1)
                write_record(project, "node-b", {"workflow": {}}, 1)
                self.assertIsNotNone(read_record(project, "node-a"))
            write_record(project, "node-c", {"workflow": {}}, 1)
            self.assertIsNone(read_record(project, "node-a"))
            record = next((Path(temp_dir) / "sessions").glob("*.json"))
            record.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(ComfyError, "Could not read"):
                read_record(project, "node-c")

    def test_closed_comfy_saves_latest_unsaved_run_and_reuses_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir, "GENPULSE_CONFIG": str(Path(temp_dir) / "config.json")}
        ), patch("daemon.jobs.comfy_reachable", return_value=False), patch(
            "daemon.jobs.ensure_comfy"
        ) as launch, patch(
            "daemon.jobs.ComfyClient"
        ) as client:
            root = Path(temp_dir)
            source = root / "latest.png"
            source.write_bytes(b"latest")
            project = str(root / "shot.ntp")
            request = {
                "key": "save", "session_id": "live-a", "project_path": project, "node_id": "node-a",
                "dest_root": str(root / "exports"), "plate_name": "Plate", "output_spec": {"kind": "image"},
            }
            write_record(project, "node-a", {
                "latest_run": {
                    "id": "new-run", "workflow": {"nodes": []}, "output_spec": {"kind": "image"},
                    "source_files": [str(source)], "read_color_space": "sRGB",
                },
                "saved_result": {"run_id": "old-run", "files": ["missing"]},
            }, 50)
            store = JobStore()
            store._set("save", "running", "saving")
            message = store._execute_save("save", request)
            saved = Path(store.get("save").plate_path)
            self.assertIn("Saved image to", message)
            self.assertEqual(saved.read_bytes(), b"latest")
            source.unlink()
            self.assertEqual(store._execute_save("save", request), "Result already exists")
            self.assertEqual(Path(store.get("save").plate_path), saved)
            client.assert_not_called()
            with self.assertRaisesRegex(ComfyError, "No saved session"):
                store._execute_save("save", {**request, "project_path": str(root / "copy.ntp")})
            saved.unlink()
            with self.assertRaisesRegex(ComfyError, "missing"):
                store._execute_save("save", request)
            launch.assert_not_called()

    def test_offline_sequence_can_be_saved_to_a_new_destination_after_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir, "GENPULSE_CONFIG": str(Path(temp_dir) / "config.json")}
        ), patch("daemon.jobs.comfy_reachable", return_value=False), patch(
            "daemon.jobs.ensure_comfy"
        ) as launch, patch("daemon.jobs.ComfyClient") as client:
            root = Path(temp_dir)
            sources = [root / "frame.1001.exr", root / "frame.1002.exr"]
            for index, source in enumerate(sources):
                source.write_bytes(bytes([index]))
            project = str(root / "shot.ntp")
            workflow = {"nodes": []}
            write_record(project, "node-a", {
                "latest_run": {
                    "id": "latest", "workflow": workflow, "source_files": [str(p) for p in sources],
                    "output_spec": {"kind": "sequence", "padding": 4}, "read_color_space": "ACEScg",
                },
            }, 50)
            request = {
                "key": "save", "session_id": "live-a", "project_path": project, "node_id": "node-a",
                "dest_root": str(root / "first"), "plate_name": "Plate",
            }
            store = JobStore()
            store._set("save", "running", "saving")
            store._execute_save("save", request)
            for source in sources:
                source.unlink()
            second = {**request, "dest_root": str(root / "second")}
            store._execute_save("save", second)
            folder = root / "second" / "GenPulse_Results" / "Plate"
            self.assertEqual(Path(store.get("save").saved_dir), folder)
            self.assertEqual(Path(store.get("save").plate_path), folder / "Plate.%04d.exr")
            self.assertEqual(store.get("save").read_color_space, "ACEScg")
            for index, number in enumerate((1001, 1002)):
                self.assertEqual((folder / f"Plate.{number}.exr").read_bytes(), bytes([index]))
            self.assertEqual(json.loads((folder / "workflow.json").read_text()), workflow)
            self.assertEqual(store._execute_save("save", second), "Result already exists")
            launch.assert_not_called()
            client.assert_not_called()

    def test_offline_save_errors_for_missing_latest_metadata_or_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir, "GENPULSE_CONFIG": str(Path(temp_dir) / "config.json")}
        ), patch("daemon.jobs.comfy_reachable", return_value=False), patch(
            "daemon.jobs.ensure_comfy"
        ) as launch, patch("daemon.jobs.ComfyClient") as client:
            root = Path(temp_dir)
            project = str(root / "shot.ntp")
            request = {
                "session_id": "live-a", "project_path": project, "node_id": "node-a",
                "dest_root": str(root / "exports"),
            }
            for record, message in (
                ({"workflow": {"nodes": []}}, "No completed result"),
                ({"latest_run": {"id": "latest", "workflow": {"nodes": []},
                                 "source_files": [str(root / "missing.exr")]}}, "output files are unavailable"),
            ):
                with self.subTest(record=record):
                    write_record(project, "node-a", record, 50)
                    with self.assertRaisesRegex(ComfyError, message):
                        JobStore()._execute_save("save", request)
            launch.assert_not_called()
            client.assert_not_called()

    def test_save_without_project_never_starts_closed_comfy(self) -> None:
        with (
            patch("daemon.jobs.comfy_reachable", return_value=False),
            patch("daemon.jobs.ensure_comfy") as launch,
            patch("daemon.jobs.ComfyClient") as client,
        ):
            with self.assertRaisesRegex(ComfyError, "ComfyUI is closed"):
                JobStore()._execute_save("save", {
                    "session_id": "unsaved", "dest_root": "unused", "output_spec": {"kind": "image"},
                })
            launch.assert_not_called()
            client.assert_not_called()

    def test_completed_history_records_only_its_matching_node(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ, {"GENPULSE_CACHE": temp_dir, "GENPULSE_CONFIG": str(Path(temp_dir) / "config.json")}
        ), patch("daemon.jobs.comfy_reachable", return_value=False):
            root = Path(temp_dir)
            output = root / "comfy" / "output"
            output.mkdir(parents=True)
            (root / "config.json").write_text(json.dumps({"comfy_dir": str(root / "comfy")}), encoding="utf-8")
            source = output / "result.png"
            source.write_bytes(b"completed")
            workflow = {
                "extra": {"genpulse_session_id": "live-a"},
                "nodes": [{"id": 7, "properties": {"genpulse_role": "genpulse_save"}}],
            }
            prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
            history = {
                "prompt": [5, "run-5", prompt, {"extra_pnginfo": {"workflow": workflow}}, ["7"]],
                "status": {"completed": True},
                "outputs": {"7": {"images": [{"filename": source.name, "type": "output"}]}},
            }
            request = {
                "key": "save", "session_id": "live-a", "project_path": str(root / "shot.ntp"),
                "node_id": "node-a", "result_id": "run-5", "history": history,
                "dest_root": str(root / "exports"), "plate_name": "Plate", "output_spec": {"kind": "image"},
            }
            store = JobStore()
            store._set("save", "running", "saving")
            self.assertEqual(store.record_completed(request), "Completed run recorded")
            self.assertEqual(read_record(request["project_path"], "node-a")["latest_run"]["id"], "run-5")
            with self.assertRaisesRegex(ComfyError, "does not match"):
                store.record_completed({**request, "session_id": "live-b"})
            old_history = {**history, "prompt": [1, "run-1", prompt, {"extra_pnginfo": {"workflow": workflow}}, ["7"]]}
            store.record_completed({**request, "result_id": "run-1", "history": old_history})
            self.assertEqual(read_record(request["project_path"], "node-a")["latest_run"]["id"], "run-5")
            with self.assertRaisesRegex(ComfyError, "ID does not match"):
                store.record_completed({**request, "result_id": "wrong-id"})
            store.record_completed({**request, "result_id": "run-1", "history": old_history, "comfy_instance_id": "new-boot"})
            self.assertEqual(read_record(request["project_path"], "node-a")["latest_run"]["id"], "run-1")
            store.record_completed({**request, "comfy_instance_id": "new-boot"})
            store._execute_save("save", request)
            self.assertEqual(Path(store.get("save").plate_path).read_bytes(), b"completed")

    def test_completed_run_watcher_routes_to_its_registered_node(self) -> None:
        arm = {"project_path": "shot.ntp", "node_id": "node-a", "window_id": "window-a", "output_spec": {"kind": "image"}}
        payload = {"extra_data": {"extra_pnginfo": {"workflow": {"extra": {"genpulse_session_id": "live-a"}}}}}
        with patch.dict(extension._arms, {"live-a": arm}, clear=True), patch.object(extension.threading, "Thread") as thread:
            extension._remember_queued_run(payload)
        sid, run_id, metadata = thread.call_args.kwargs["args"]
        self.assertEqual((sid, metadata["node_id"]), ("live-a", "node-a"))
        self.assertEqual(payload["prompt_id"], run_id)
        thread.return_value.start.assert_called_once()

        queue = types.SimpleNamespace(
            get_history=lambda **_: {run_id: {"status": {"completed": True}}},
            get_current_queue=lambda: ([], []),
        )
        server = types.SimpleNamespace(instance=types.SimpleNamespace(prompt_queue=queue))
        with patch.object(extension, "PromptServer", server), patch.object(
            extension, "_daemon_request", side_effect=[{"status": "queued"}, {"status": "done"}]
        ) as daemon:
            extension._watch_completed_run(sid, run_id, metadata)
        self.assertEqual(daemon.call_args_list[0].args[0]["node_id"], "node-a")
        self.assertEqual(daemon.call_args_list[0].args[0]["result_id"], run_id)


if __name__ == "__main__":
    unittest.main()
