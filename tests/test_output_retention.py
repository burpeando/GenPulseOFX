# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core.output_ledger import protect_output_paths, prune_comfy_outputs, record_output_paths
from core.hygiene import prune_genpulse_inputs, prune_genpulse_output_dirs
from daemon.jobs import Job, JobStore


class OutputRetentionTests(unittest.TestCase):
    def test_queued_and_running_input_paths_are_protected_by_their_own_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            comfy_dir = root / "ComfyUI"
            input_root = comfy_dir / "input"
            input_root.mkdir(parents=True)
            queued_path = input_root / f"genpulse_{'1' * 16}_Image1.exr"
            running_path = input_root / f"genpulse_{'2' * 16}_Image1.exr"
            stale_path = input_root / f"genpulse_{'3' * 16}_Image1.exr"
            for path in (queued_path, running_path, stale_path):
                path.write_bytes(path.name.encode())

            store = JobStore()
            store._jobs = {
                "node-job-queued": Job(
                    key="node-job-queued",
                    status="queued",
                    input_paths={str(queued_path)},
                ),
                "node-job-running": Job(
                    key="node-job-running",
                    status="running",
                    input_paths={str(running_path)},
                ),
            }
            with patch("core.hygiene.load_config", return_value=SimpleNamespace(comfy_dir=str(comfy_dir))):
                protected = store._active_job_keys()
                self.assertEqual(
                    prune_genpulse_inputs(0, protected),
                    1,
                )

            self.assertTrue(queued_path.exists())
            self.assertTrue(running_path.exists())
            self.assertFalse(stale_path.exists())

    def test_input_and_output_retention_prune_only_their_own_categories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            comfy_dir = root / "ComfyUI"
            input_root = comfy_dir / "input"
            output_root = comfy_dir / "output"
            input_root.mkdir(parents=True)
            output_root.mkdir()

            old_input = input_root / f"genpulse_{'1' * 16}_Source1.exr"
            new_input = input_root / f"genpulse_{'2' * 16}_Source1.exr"
            old_output = output_root / "old.png"
            new_output = output_root / "new.png"
            for path in (old_input, new_input, old_output, new_output):
                path.write_bytes(path.name.encode())
            os.utime(old_input, (1, 1))
            os.utime(new_input, (2, 2))
            config = SimpleNamespace(
                comfy_dir=str(comfy_dir),
                comfy_input_keep=1,
                comfy_output_keep=2,
                session_keep=0,
            )

            with (
                patch("core.hygiene.load_config", return_value=config),
                patch("core.output_ledger.cache_root", return_value=root / "cache"),
                patch("core.output_ledger.load_config", return_value=config),
            ):
                record_output_paths([old_output], "old", "old-run")
                record_output_paths([new_output], "new", "new-run")

                self.assertEqual(prune_genpulse_inputs(config.comfy_input_keep), 1)
                self.assertFalse(old_input.exists())
                self.assertTrue(new_input.exists())
                self.assertTrue(old_output.exists())
                self.assertTrue(new_output.exists())

                config.comfy_output_keep = 1
                self.assertEqual(prune_comfy_outputs(config.comfy_output_keep), 1)

            self.assertTrue(new_input.exists())
            self.assertFalse(old_output.exists())
            self.assertTrue(new_output.exists())

    def test_open_session_and_active_copy_protect_output_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "ComfyUI" / "output"
            output.mkdir(parents=True)
            active = output / ("genpulse_" + "1" * 16 + "_" + "a" * 32)
            copying = output / ("genpulse_" + "2" * 16 + "_" + "b" * 32)
            newest = output / ("genpulse_" + "3" * 16 + "_" + "c" * 32)
            for path in (active, copying, newest):
                path.mkdir()
            source = copying / "result.exr"
            source.write_bytes(b"output")
            config = SimpleNamespace(comfy_dir=str(root / "ComfyUI"))
            store = JobStore()
            store._session_output_dirs["live-a"] = {active.name}
            with patch("core.hygiene.load_config", return_value=config), patch(
                "daemon.jobs.browser_is_open", return_value=True
            ), protect_output_paths([source]):
                protected = store._active_output_dir_names()
                self.assertIn(active.name, protected)
                self.assertIn(copying.name, protected)
                prune_genpulse_output_dirs(0, protected)
            self.assertTrue(active.is_dir())
            self.assertTrue(source.is_file())
            self.assertFalse(newest.exists())

    def test_active_and_shared_output_files_are_not_pruned(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "ComfyUI" / "output"
            output.mkdir(parents=True)
            old, new, third = (output / name for name in ("old.png", "new.png", "third.png"))
            for path in (old, new, third):
                path.write_bytes(path.name.encode())
            config = SimpleNamespace(comfy_dir=str(root / "ComfyUI"), comfy_output_keep=1)
            with patch("core.output_ledger.cache_root", return_value=root / "cache"), patch(
                "core.output_ledger.load_config", return_value=config
            ):
                record_output_paths([old], "a", "run-a")
                with protect_output_paths([old]):
                    record_output_paths([new], "b", "run-b")
                    self.assertTrue(old.is_file())
                    self.assertTrue(new.is_file())
                record_output_paths([new], "c", "run-c")
                self.assertFalse(old.exists())
                self.assertTrue(new.exists())
                record_output_paths([third], "d", "run-d")
                self.assertFalse(new.exists())
                self.assertTrue(third.exists())

    def test_prune_failure_is_reported_and_failed_group_stays_tracked(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache = root / "cache"
            comfy_dir = root / "ComfyUI"
            output = comfy_dir / "output"
            output.mkdir(parents=True)
            old_path = output / "old.png"
            new_path = output / "new.png"
            old_path.write_bytes(b"old")
            new_path.write_bytes(b"new")
            config = SimpleNamespace(comfy_dir=str(comfy_dir), comfy_output_keep=1)

            with (
                patch("core.output_ledger.cache_root", return_value=cache),
                patch("core.output_ledger.load_config", return_value=config),
            ):
                record_output_paths([old_path], "old", "old-run")
                original_unlink = Path.unlink

                def unlink(path: Path, *args, **kwargs):
                    if path == old_path:
                        raise PermissionError("locked")
                    return original_unlink(path, *args, **kwargs)

                with patch.object(Path, "unlink", unlink):
                    with self.assertRaisesRegex(OSError, "could not prune tracked ComfyUI outputs"):
                        record_output_paths([new_path], "new", "new-run")

                ledger = json.loads((cache / "output_ledger.json").read_text(encoding="utf-8"))

            self.assertTrue(old_path.is_file())
            self.assertTrue(new_path.is_file())
            self.assertEqual({record["result_id"] for record in ledger}, {"old-run", "new-run"})

    def test_sequence_frames_are_pruned_as_one_source_result(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cache = root / "cache"
            comfy_dir = root / "ComfyUI"
            output = comfy_dir / "output"
            output.mkdir(parents=True)
            saved_copy = root / "saved" / "ShotA.1001.exr"
            saved_copy.parent.mkdir()
            saved_copy.write_bytes(b"saved copy")

            config = SimpleNamespace(comfy_dir=str(comfy_dir), comfy_output_keep=50)
            with (
                patch("core.output_ledger.cache_root", return_value=cache),
                patch("core.output_ledger.load_config", return_value=config),
            ):
                grouped_files = []
                for result_index in range(51):
                    files = [
                        output / f"plate_{result_index}.1001.exr",
                        output / f"plate_{result_index}.1002.exr",
                    ]
                    for frame_index, path in enumerate(files):
                        path.write_bytes(f"{result_index}-{frame_index}".encode())
                    grouped_files.append(files)
                    record_output_paths(files, f"save-{result_index}", f"run-{result_index}")

                ledger = json.loads((cache / "output_ledger.json").read_text(encoding="utf-8"))

            self.assertFalse(grouped_files[0][0].exists())
            self.assertFalse(grouped_files[0][1].exists())
            self.assertTrue(grouped_files[1][0].exists())
            self.assertTrue(grouped_files[1][1].exists())
            self.assertTrue(grouped_files[-1][0].exists())
            self.assertTrue(grouped_files[-1][1].exists())
            self.assertTrue(saved_copy.is_file())
            self.assertEqual(len({record["result_id"] for record in ledger}), 50)
            self.assertTrue(all(
                sum(record["result_id"] == f"run-{index}" for record in ledger) == 2
                for index in range(1, 51)
            ))


if __name__ == "__main__":
    unittest.main()
