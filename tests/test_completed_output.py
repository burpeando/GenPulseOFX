# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core.comfy_client import ComfyError
from core.sequence_io import PACK_HQ, _validate_aces_schema, prepare_arm_files, resolve_io_pack, sequence_output_files
from daemon.jobs import JobStore, _completed_runs, _history_images, _latest_completed_run, _output_file_colorspace


class SequenceOutputFileTests(unittest.TestCase):
    def test_aces_schema_checks_installed_limits_and_frame_output(self) -> None:
        integer = ["INT", {"min": 0, "max": 99999}]
        loader_inputs = {
            "file_path": ["ACES_PATH"], "frame_mode": [["single", "range"]],
            "first_frame": integer, "last_frame": integer, "preview_fps": ["FLOAT", {"min": 1, "max": 30}],
            "colorspace": ["ACES_COLORSPACE"], "output_transform": ["ACES_COLORSPACE"],
        }
        saver_inputs = {
            "image": ["IMAGE"], "output_dir": ["ACES_PATH"], "filename": ["STRING"],
            "start_frame": integer, "colorspace": ["ACES_COLORSPACE"], "input_transform": ["ACES_COLORSPACE"],
        }
        info = {
            "ACESIOEXRLoader": {"input": {"required": loader_inputs}, "output_name": ["image", "frame_count", "first_frame"]},
            "ACESIOEXRSaver": {"input": {"required": saver_inputs}},
        }
        request = {
            "inputs": {"Source1": "path"},
            "input_spec": {"Source1": {"kind": "sequence", "first": 1, "last": 2}},
            "output_spec": {"kind": "sequence", "first": 1, "last": 2},
            "fps": 23.976,
        }
        _validate_aces_schema(info, request)
        with self.assertRaisesRegex(ComfyError, "preview_fps"):
            _validate_aces_schema(info, {**request, "fps": 60})

    def test_resolves_start_frame_link_from_aces_loader(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            expected = [output / "plate.1075.exr", output / "plate.1076.exr"]
            for path in expected:
                path.touch()
            loader = {"class_type": "ACESIOEXRLoader", "inputs": {"frame_mode": "range", "first_frame": 1075}}
            saver = {"class_type": "ACESIOEXRSaver", "inputs": {
                "output_dir": str(output), "filename": "plate.%04d.exr", "start_frame": ["1", 2],
            }}
            self.assertEqual(
                sequence_output_files(saver, {"first": 1075, "last": 1076}, prompt={"1": loader}),
                (output, expected),
            )

    def test_rejects_unresolvable_start_frame_link(self) -> None:
        saver = {"inputs": {"filename": "plate.%04d.exr", "start_frame": ["1", 1]}}
        with self.assertRaisesRegex(ComfyError, "linked start frame"):
            sequence_output_files(saver, {"first": 1, "last": 1}, prompt={})

    def test_no_input_sequence_prepares_selected_pack_and_output(self) -> None:
        for pack in ("aces", "hq"):
            with self.subTest(pack=pack), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                config = SimpleNamespace(comfy_input_keep=3, comfy_output_keep=7)
                with (
                    patch("daemon.jobs.load_config", return_value=config),
                    patch("daemon.jobs.comfy_url", return_value="http://127.0.0.1:8188"),
                    patch("daemon.jobs.resolve_io_pack", return_value={"id": pack}),
                    patch("core.sequence_io.comfy_output_root", return_value=root),
                    patch("daemon.jobs.prune_genpulse_inputs") as prune_inputs,
                    patch("daemon.jobs.prune_genpulse_output_dirs") as prune_outputs,
                ):
                    files, selected = JobStore()._prepare_inputs(
                        "key123", {"inputs": {}, "output_spec": {
                            "kind": "sequence", "start_number": 42, "padding": 5,
                        }},
                    )
                self.assertEqual(selected, pack)
                self.assertEqual(prune_inputs.call_args.args[0], 3)
                self.assertEqual(prune_outputs.call_args.args[0], 7)
                self.assertEqual(len(files), 1)
                self.assertEqual(files[0]["kind"], "sequence_output")
                self.assertEqual(files[0]["start_number"], 42)
                self.assertTrue(Path(files[0]["output_dir"]).is_dir())
                self.assertEqual(Path(files[0]["pattern"]).name, "plate.%05d.exr")

    def test_no_input_image_does_not_resolve_sequence_pack(self) -> None:
        with patch("daemon.jobs.resolve_io_pack") as resolve:
            files, pack = JobStore()._prepare_inputs(
                "key123", {"inputs": {}, "output_spec": {"kind": "image"}},
            )
        self.assertEqual((files, pack), ([], "aces"))
        resolve.assert_not_called()

    def test_no_input_sequence_reports_missing_pack(self) -> None:
        with (
            patch("daemon.jobs.load_config", return_value=SimpleNamespace(comfy_output_keep=25)),
            patch("daemon.jobs.comfy_url", return_value="http://127.0.0.1:8188"),
            patch("daemon.jobs.resolve_io_pack", side_effect=ComfyError("Install sequence pack")),
        ):
            with self.assertRaisesRegex(ComfyError, "Install sequence pack"):
                JobStore()._prepare_inputs("key123", {"inputs": {}, "output_spec": {"kind": "sequence"}})

    def test_resolves_configured_sequence_io_pack(self) -> None:
        with (
            patch(
                "core.sequence_io.load_config",
                return_value=SimpleNamespace(sequence_io_pack="hq"),
            ),
            patch(
                "core.sequence_io._object_info_types",
                return_value={"LoadEXRFrames", "SaveEXRFrames"},
            ),
        ):
            self.assertEqual(resolve_io_pack(object()), PACK_HQ)

    def test_comfyui_exr_saver_settings_infer_file_colorspace(self) -> None:
        prompt = {
            "7": {
                "class_type": "SaveImageAdvanced",
                "inputs": {
                    "format": {
                        "format": "exr",
                        "input_color_space": "linear ACEScg",
                    },
                },
            }
        }

        self.assertEqual(
            _output_file_colorspace(prompt, "image", "7", Path("result.exr")),
            "ACEScg",
        )

    def test_aces_sequence_without_color_transform_keeps_natron_default(self) -> None:
        prompt = {
            "7": {
                "class_type": "ACESIOEXRSaver",
                "inputs": {"colorspace": "ACEScg"},
            }
        }

        self.assertEqual(
            _output_file_colorspace(prompt, "sequence", "7", Path("frame.1001.exr")),
            "",
        )

    def test_aces_sequence_color_space_is_used_when_transform_is_connected(self) -> None:
        prompt = {
            "7": {
                "class_type": "ACESIOEXRSaver",
                "inputs": {"colorspace": "ACEScg", "ocio_config": ["3", 0]},
            }
        }

        self.assertEqual(
            _output_file_colorspace(prompt, "sequence", "7", Path("frame.1001.exr")),
            "ACEScg",
        )

    def test_sequence_output_is_created_under_configured_comfy_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "ComfyUI" / "output"
            output.mkdir(parents=True)
            with (
                patch("core.sequence_io.comfy_output_root", return_value=output),
                patch("core.hygiene.comfy_output_root", return_value=output),
            ):
                armed = prepare_arm_files(
                    "0123456789abcdef",
                    {},
                    [],
                    {"id": "aces"},
                    {"kind": "sequence", "first": 1, "last": 2, "start_number": 1001, "padding": 4},
                )
                output_dir = Path(armed[0]["output_dir"])
                self.assertEqual(output_dir.parent, output)
                self.assertTrue(output_dir.is_dir())
                self.assertEqual(armed[0]["pattern"], str(output_dir / "plate.%04d.exr"))

    def test_resolves_only_the_configured_completed_range(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            expected = [output / "plate.1001.exr", output / "plate.1002.exr"]
            for path in expected:
                path.touch()
            (output / "unrelated.exr").touch()

            resolved = sequence_output_files(
                {
                    "class_type": "ACESIOEXRSaver",
                    "inputs": {
                        "output_dir": str(output),
                        "filename": "plate.%04d.exr",
                        "start_frame": 1001,
                    },
                },
                {"kind": "sequence", "first": 10, "last": 11, "padding": 4},
            )

        self.assertIsNotNone(resolved)
        assert resolved is not None
        directory, files = resolved
        self.assertEqual(directory, output)
        self.assertEqual(files, expected)

    def test_resolves_relative_hq_pattern_from_comfy_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            comfy_dir = Path(temp_dir)
            output = comfy_dir / "output"
            output.mkdir()
            expected = [output / "plate.1001.exr"]
            expected[0].touch()

            resolved = sequence_output_files(
                {
                    "class_type": "SaveEXRFrames",
                    "inputs": {
                        "filepath": "output/plate.%04d.exr",
                        "start_frame": 1001,
                    },
                },
                {"kind": "sequence", "first": 10, "last": 10, "padding": 4},
                comfy_dir,
            )

        self.assertEqual(resolved, (output, expected))

    def test_returns_none_when_any_expected_frame_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            (output / "plate.1001.exr").touch()
            resolved = sequence_output_files(
                {
                    "class_type": "ACESIOEXRSaver",
                    "inputs": {
                        "output_dir": str(output),
                        "filename": "plate.%04d.exr",
                        "start_frame": 1001,
                    },
                },
                {"kind": "sequence", "first": 1, "last": 2, "padding": 4},
            )
        self.assertIsNone(resolved)


class DirectInputTests(unittest.TestCase):
    def test_cache_key_does_not_allow_invalid_keys_or_unexpected_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_dir = root / "input"
            input_dir.mkdir()
            key = "1111111111111111"
            expected = input_dir / f"genpulse_{key}_Source3.cbf"
            cases = [
                (value, expected, "Invalid input cache key")
                for value in ("", None, "../escape", "a" * 17, 1)
            ] + [
                (key, root / expected.name, "outside the expected"),
                (key, input_dir / f"genpulse_{key}_Source1.cbf", "outside the expected"),
                (key, input_dir / "genpulse_2222222222222222_Source3.cbf", "outside the expected"),
            ]
            for value, capture, message in cases:
                with (
                    self.subTest(value=value, capture=capture),
                    patch("daemon.jobs.load_config"),
                    patch("daemon.jobs.comfy_input_root", return_value=input_dir),
                    patch("daemon.jobs.read_frame") as read,
                ):
                    with self.assertRaisesRegex(ComfyError, message):
                        JobStore()._prepare_inputs("0123456789abcdef", {
                            "inputs": {"Source3": str(capture)},
                            "input_spec": {"Source3": {"kind": "image", "cache_key": value}},
                            "output_spec": {"kind": "image"},
                        })
                    read.assert_not_called()

    def test_sparse_stills_use_their_own_cache_keys(self) -> None:
        for slots in (("Source1",), ("Source3",), ("Source1", "Source3")):
            with self.subTest(slots=slots), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                input_dir = root / "input"
                input_dir.mkdir()
                keys = {slot: f"{index:016x}" for index, slot in enumerate(slots, 1)}
                captures = {
                    slot: input_dir / f"genpulse_{keys[slot]}_{slot}.cbf"
                    for slot in slots
                }
                for path in captures.values():
                    path.write_bytes(b"capture")
                config = SimpleNamespace(
                    comfy_dir=str(root), comfy_input_keep=0, comfy_output_keep=25,
                    upload_format="exr",
                )
                store = JobStore()
                store._set("0123456789abcdef", "running", "preparing",
                           input_paths={str(path) for path in captures.values()})
                with (
                    patch("daemon.jobs.load_config", return_value=config),
                    patch("core.hygiene.load_config", return_value=config),
                    patch("daemon.jobs.read_frame", return_value=object()),
                    patch("daemon.jobs.frame_to_upload_bytes", return_value=(b"exr", "exr", "image/exr")),
                ):
                    files, _ = store._prepare_inputs("0123456789abcdef", {
                        "inputs": {slot: str(captures[slot]) for slot in reversed(slots)},
                        "input_spec": {
                            slot: {"kind": "image", "cache_key": keys[slot]} for slot in slots
                        },
                        "output_spec": {"kind": "image"},
                    })
                self.assertEqual([item["slot"] for item in files], list(slots))
                for item in files:
                    slot = item["slot"]
                    self.assertEqual(item["filename"], f"genpulse_{keys[slot]}_{slot}.exr")
                    self.assertEqual((input_dir / item["filename"]).read_bytes(), b"exr")

    def test_mixed_sparse_inputs_use_their_own_cache_keys(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_dir = root / "input"
            input_dir.mkdir()
            capture = input_dir / "genpulse_1111111111111111_Source2.cbf"
            capture.write_bytes(b"capture")
            sequence = input_dir / "genpulse_3333333333333333_Source3"
            sequence.mkdir()
            (sequence / "1.exr").write_bytes(b"frame")
            config = SimpleNamespace(
                comfy_dir=str(root), comfy_input_keep=25, comfy_output_keep=25, upload_format="exr",
            )
            with (
                patch("daemon.jobs.load_config", return_value=config),
                patch("core.hygiene.load_config", return_value=config),
                patch("daemon.jobs.resolve_io_pack", return_value={"id": "aces"}),
                patch("daemon.jobs.read_frame", return_value=object()),
                patch("daemon.jobs.frame_to_upload_bytes", return_value=(b"exr", "exr", "image/exr")),
            ):
                files, _ = JobStore()._prepare_inputs("0123456789abcdef", {
                    "inputs": {"Source3": str(sequence), "Source2": str(capture)},
                    "input_spec": {
                        "Source2": {"kind": "image", "cache_key": "1111111111111111"},
                        "Source3": {"kind": "sequence", "first": 1, "last": 1,
                                    "start_number": 1, "padding": 4, "cache_key": "3333333333333333"},
                    },
                    "output_spec": {"kind": "image"},
                })
            self.assertEqual([item["slot"] for item in files], ["Source2", "Source3"])
            self.assertEqual(Path(files[1]["path"]), sequence / "plate.0001.exr")
            self.assertTrue(Path(files[1]["path"]).is_file())

    def test_aces_sequence_uses_timeline_numbers_and_project_fps(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            comfy_dir = Path(temp_dir)
            input_dir = comfy_dir / "input"
            input_dir.mkdir()
            key = "0123456789abcdef"
            source = input_dir / f"genpulse_{key}_Source1"
            source.mkdir()
            (source / "0.exr").write_bytes(b"frame zero")
            (source / "1.exr").write_bytes(b"frame one")
            config = SimpleNamespace(comfy_dir=str(comfy_dir), comfy_input_keep=25, comfy_output_keep=25, upload_format="exr")
            with (
                patch("daemon.jobs.load_config", return_value=config),
                patch("core.hygiene.load_config", return_value=config),
                patch("daemon.jobs.resolve_io_pack", return_value={"id": "aces"}),
            ):
                files, _ = JobStore()._prepare_inputs(key, {
                    "io_format": "aces_exr", "inputs": {"Source1": str(source)},
                    "input_spec": {"Source1": {"kind": "sequence", "first": 0, "last": 1, "start_number": 0, "padding": 4}},
                    "output_spec": {"kind": "sequence", "first": 0, "last": 1, "start_number": 0, "padding": 4},
                    "fps": 23.976,
                })
            self.assertEqual((files[0]["first_frame"], files[0]["last_frame"]), (0, 1))
            self.assertEqual(files[0]["preview_fps"], 23.976)
            self.assertTrue((source / "plate.0000.exr").is_file())
            self.assertTrue((source / "plate.0001.exr").is_file())
            self.assertEqual(files[1]["start_number"], 0)

    def test_aces_still_uses_timeline_frame_and_exr_despite_png_setting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            comfy_dir = Path(temp_dir)
            input_dir = comfy_dir / "input"
            input_dir.mkdir()
            key = "0123456789abcdef"
            capture = input_dir / f"genpulse_{key}_Image1.cbf"
            capture.write_bytes(b"capture")
            config = SimpleNamespace(comfy_dir=str(comfy_dir), comfy_input_keep=25, comfy_output_keep=25, upload_format="png8")
            with (
                patch("daemon.jobs.load_config", return_value=config),
                patch("core.hygiene.load_config", return_value=config),
                patch("daemon.jobs.resolve_io_pack", return_value={"id": "aces"}),
                patch("daemon.jobs.read_frame", return_value=object()),
                patch("daemon.jobs.frame_to_upload_bytes", return_value=(b"exr", "exr", "image/exr")) as convert,
            ):
                files, _ = JobStore()._prepare_inputs(key, {
                    "io_format": "aces_exr", "inputs": {"Image1": str(capture)},
                    "input_spec": {"Image1": {"kind": "image", "frame": 1075}},
                    "output_spec": {"kind": "image"}, "fps": 24,
                })
            self.assertEqual(convert.call_args.args[1], "exr")
            self.assertEqual(files[0]["filename"], f"genpulse_{key}_Image1_1075.exr")
            self.assertEqual(files[0]["first_frame"], 1075)
            self.assertEqual(files[1]["kind"], "image_output")
            self.assertTrue(files[1]["aces_exr"])

    def test_still_is_converted_directly_in_comfy_input_and_capture_is_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            comfy_dir = Path(temp_dir) / "ComfyUI"
            input_dir = comfy_dir / "input"
            input_dir.mkdir(parents=True)
            key = "0123456789abcdef"
            capture = input_dir / f"genpulse_{key}_Image1.cbf"
            capture.write_bytes(b"capture")
            config = SimpleNamespace(
                comfy_dir=str(comfy_dir),
                comfy_input_keep=25,
                comfy_output_keep=25,
                upload_format="exr",
            )
            store = JobStore()

            with (
                patch("daemon.jobs.load_config", return_value=config),
                patch("core.hygiene.load_config", return_value=config),
                patch("daemon.jobs.comfy_url", return_value="http://127.0.0.1:8188"),
                patch("daemon.jobs.read_frame", return_value=object()),
                patch(
                    "daemon.jobs.frame_to_upload_bytes",
                    return_value=(b"converted", "exr", "image/exr"),
                ),
            ):
                files, _ = store._prepare_inputs(
                    key,
                    {
                        "inputs": {"Image1": str(capture)},
                        "input_spec": {"Image1": {"kind": "image"}},
                        "output_spec": {"kind": "image"},
                    },
                )

            self.assertFalse(capture.exists())
            self.assertEqual(
                (input_dir / f"genpulse_{key}_Image1.exr").read_bytes(),
                b"converted",
            )
            self.assertEqual(files[0]["filename"], f"genpulse_{key}_Image1.exr")

    def test_two_stills_are_both_converted_and_capture_files_are_removed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            comfy_dir = Path(temp_dir) / "ComfyUI"
            input_dir = comfy_dir / "input"
            input_dir.mkdir(parents=True)
            key = "0123456789abcdef"
            captures = {
                slot: input_dir / f"genpulse_{key}_{slot}.cbf"
                for slot in ("Source1", "Source2")
            }
            for path in captures.values():
                path.write_bytes(b"capture")
            config = SimpleNamespace(
                comfy_dir=str(comfy_dir),
                comfy_input_keep=25,
                comfy_output_keep=25,
                upload_format="exr",
            )
            store = JobStore()

            with (
                patch("daemon.jobs.load_config", return_value=config),
                patch("core.hygiene.load_config", return_value=config),
                patch("daemon.jobs.comfy_url", return_value="http://127.0.0.1:8188"),
                patch("daemon.jobs.read_frame", side_effect=[object(), object()]),
                patch(
                    "daemon.jobs.frame_to_upload_bytes",
                    side_effect=[
                        (b"source1", "exr", "image/exr"),
                        (b"source2", "exr", "image/exr"),
                    ],
                ),
            ):
                files, _ = store._prepare_inputs(
                    key,
                    {
                        "inputs": {slot: str(path) for slot, path in captures.items()},
                        "input_spec": {
                            slot: {"kind": "image"}
                            for slot in captures
                        },
                        "output_spec": {"kind": "image"},
                    },
                )

            self.assertEqual([item["slot"] for item in files], ["Source1", "Source2"])
            self.assertEqual(
                (input_dir / f"genpulse_{key}_Source1.exr").read_bytes(),
                b"source1",
            )
            self.assertEqual(
                (input_dir / f"genpulse_{key}_Source2.exr").read_bytes(),
                b"source2",
            )
            self.assertFalse(any(path.exists() for path in captures.values()))


class CompletedRunTests(unittest.TestCase):
    def test_session_tagged_runs_win_over_later_runs_of_other_nodes(self) -> None:
        def entry(number, session, prompt):
            extra = {"extra_pnginfo": {"workflow": {"extra": {"genpulse_session_id": session}}}}
            return {
                "prompt": [number, f"id{number}", prompt, extra, ["7"]],
                "status": {"completed": True},
                "outputs": {},
            }

        mine = {"7": {"class_type": "SaveImage", "inputs": {"a": 1}}}
        other = {"7": {"class_type": "SaveImage", "inputs": {"a": 2}}}
        histories = {
            "id1": entry(1, "node-a", mine),
            "id2": entry(2, "node-b", other),
            "id3": entry(3, "node-b", other),
        }
        runs = _completed_runs(histories, mine, "node-a")
        self.assertEqual([run_id for run_id, _ in runs], ["id1"])
        runs_b = _completed_runs(histories, other, "node-b")
        self.assertEqual([run_id for run_id, _ in runs_b], ["id3", "id2"])

    def test_identical_or_untagged_runs_are_not_taken_from_another_node(self) -> None:
        prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
        other = {"extra_pnginfo": {"workflow": {"extra": {"genpulse_session_id": "node-b"}}}}
        histories = {
            "other": {"prompt": [2, "other", prompt, other, ["7"]], "status": {"completed": True}},
            "untagged": {"prompt": [1, prompt, {}, ["7"]], "status": {"completed": True}},
        }
        self.assertEqual(_completed_runs(histories, prompt, "node-a"), [])

    def test_history_images_lists_preferred_node_first(self) -> None:
        history = {"outputs": {
            "3": {"images": [{"filename": "x.png"}]},
            "7": {"images": [{"filename": "y.png"}]},
        }}
        names = [i["filename"] for i in _history_images(history, "7")]
        self.assertEqual(names, ["y.png", "x.png"])

    def test_reads_the_prompt_from_current_comfyui_history(self) -> None:
        prompt = {"7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "ComfyUI"}}}
        entry = {
            "prompt": [4, "6f0c2a1e-1b2c-4d5e-8f90-aabbccddeeff", prompt, {"client_id": "abc"}, ["7"]],
            "status": {"status_str": "success", "completed": True},
            "outputs": {"7": {"images": [{"filename": "a.png"}]}},
        }

        self.assertEqual(_latest_completed_run({"run": entry}, prompt), ("run", entry))

    def test_selects_latest_completed_exact_workflow(self) -> None:
        prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
        histories = {
            "older": {
                "prompt": [1, prompt, {}, ["7"]],
                "status": {"completed": True},
                "outputs": {},
            },
            "newer": {
                "prompt": [3, prompt, {}, ["7"]],
                "status": {"completed": True},
                "outputs": {},
            },
            "failed": {
                "prompt": [4, prompt, {}, ["7"]],
                "status": {"status_str": "error"},
                "outputs": {},
            },
            "different": {
                "prompt": [5, {"8": prompt["7"]}, {}, ["8"]],
                "status": {"completed": True},
                "outputs": {},
            },
        }

        self.assertEqual(
            _latest_completed_run(histories, prompt),
            ("newer", histories["newer"]),
        )

    def test_does_not_reuse_incomplete_workflow(self) -> None:
        prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
        histories = {
            "running": {
                "prompt": [1, prompt, {}, ["7"]],
                "status": {"status_str": "running", "completed": False},
                "outputs": {},
            }
        }
        self.assertIsNone(_latest_completed_run(histories, prompt))

    def test_matches_completed_run_after_sampler_advances_random_seed(self) -> None:
        completed_prompt = {
            "4": {
                "class_type": "KSampler",
                "inputs": {"seed": 1234, "steps": 20},
                "_meta": {"title": "Sampler"},
            },
            "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "ComfyUI"}},
        }
        current_prompt = {
            "4": {
                "class_type": "KSampler",
                "inputs": {"seed": 5678, "steps": 20},
                "_meta": {"title": "Sampler"},
            },
            "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "ComfyUI"}},
        }
        completed = {
            "prompt": [5, completed_prompt, {}, ["7"]],
            "status": {"completed": True},
            "outputs": {"7": {"images": [{"filename": "result.png"}]}},
        }

        self.assertEqual(
            _latest_completed_run({"run": completed}, current_prompt),
            ("run", completed),
        )

    def test_seed_advance_match_does_not_ignore_other_sampler_inputs(self) -> None:
        completed_prompt = {
            "4": {"class_type": "KSampler", "inputs": {"seed": 1234, "steps": 20}}
        }
        current_prompt = {
            "4": {"class_type": "KSampler", "inputs": {"seed": 5678, "steps": 30}}
        }
        history = {
            "run": {
                "prompt": [5, completed_prompt, {}, ["4"]],
                "status": {"completed": True},
                "outputs": {"4": {}},
            }
        }

        self.assertIsNone(_latest_completed_run(history, current_prompt))

    def test_exact_prompt_is_preferred_over_newer_seed_advanced_candidate(self) -> None:
        current_prompt = {
            "4": {"class_type": "KSampler", "inputs": {"seed": 5678, "steps": 20}}
        }
        exact = {
            "prompt": [5, current_prompt, {}, ["4"]],
            "status": {"completed": True},
            "outputs": {"4": {}},
        }
        seed_advanced = {
            "prompt": [
                9,
                {"4": {"class_type": "KSampler", "inputs": {"seed": 1234, "steps": 20}}},
                {},
                ["4"],
            ],
            "status": {"completed": True},
            "outputs": {"4": {}},
        }

        self.assertEqual(
            _latest_completed_run(
                {"exact": exact, "seed-advanced": seed_advanced},
                current_prompt,
            ),
            ("exact", exact),
        )


class SaveCompletedOutputTests(unittest.TestCase):
    def test_missing_latest_result_does_not_fall_back_to_an_older_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "ComfyUI" / "output"
            output.mkdir(parents=True)
            (output / "old.png").write_bytes(b"old")
            prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
            history = {
                "old": {"prompt": [1, prompt, {}, ["7"]], "status": {"completed": True},
                        "outputs": {"7": {"images": [{"filename": "old.png", "type": "output"}]}}},
                "new": {"prompt": [2, prompt, {}, ["7"]], "status": {"completed": True},
                        "outputs": {"7": {"images": [{"filename": "missing.png", "type": "output"}]}}},
            }
            request = {
                "key": "save", "session_id": "node-a", "output_spec": {"kind": "image"},
                "dest_root": str(root / "exports"), "plate_name": "Plate",
            }
            with self.assertRaisesRegex(ComfyError, "image file is unavailable"):
                self._run_save(request, prompt, history, {"nodes": []}, root / "ComfyUI")

    def _run_save(self, request: dict, prompt: dict, history: dict, workflow: dict, comfy_dir: Path):
        config = SimpleNamespace(comfy_dir=str(comfy_dir), comfy_output_keep=50)
        sid = request["session_id"]
        for entry in history.values():
            raw = entry.get("prompt")
            if isinstance(raw, list):
                raw.insert(-1, {"extra_pnginfo": {"workflow": {"extra": {"genpulse_session_id": sid}}}})
        store = JobStore()
        store._set(str(request["key"]), "running", "saving")

        with (
            patch("daemon.jobs.ensure_comfy") as launch,
            patch("daemon.jobs.comfy_reachable", return_value=True),
            patch("daemon.jobs.comfy_url", return_value="http://comfy"),
            patch("daemon.jobs.load_config", return_value=config),
            patch("core.output_ledger.load_config", return_value=config),
            patch("daemon.jobs.ComfyClient") as comfy_client,
            patch("daemon.jobs.UiBridge") as ui_bridge,
            patch("daemon.jobs.record_output_paths") as record_paths,
        ):
            comfy_client.return_value.get_json.return_value = {
                "open": True,
                "window_id": "window",
            }
            comfy_client.return_value.histories.return_value = history
            ui_bridge.return_value.capture.return_value = {
                "prompt": prompt,
                "workflow_json": workflow,
                "output_node": "7",
            }
            message = store._execute_save(str(request["key"]), request)
            launch.assert_not_called()

        return store, ui_bridge, comfy_client, record_paths, message

    def test_aces_image_save_uses_exr_not_loader_preview(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            comfy_dir = root / "ComfyUI"
            output = comfy_dir / "output"
            output.mkdir(parents=True)
            image = output / "plate.1075.exr"
            image.write_bytes(b"actual-exr")
            prompt = {
                "1": {"class_type": "ACESIOEXRLoader", "inputs": {"frame_mode": "single", "first_frame": 1075}},
                "7": {"class_type": "ACESIOEXRSaver", "inputs": {
                    "output_dir": str(output), "filename": "plate.%04d.exr", "start_frame": ["1", 2],
                }},
            }
            history = {"run": {"prompt": [1, prompt, {}, ["7"]], "status": {"completed": True}, "outputs": {
                "1": {"images": [{"filename": "preview.png", "type": "temp"}]},
                "7": {"text": [str(image)]},
            }}}
            request = {
                "key": "save-image", "session_id": "node-image", "output_spec": {"kind": "image"},
                "dest_root": str(root / "exports"), "plate_name": "Still",
            }
            store, _, _, _, _ = self._run_save(request, prompt, history, {"nodes": []}, comfy_dir)
            self.assertEqual(Path(store.get("save-image").plate_path).read_bytes(), b"actual-exr")

    def test_sequence_save_copies_frames_and_matching_editable_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            comfy_dir = root / "ComfyUI"
            output = comfy_dir / "output"
            output.mkdir(parents=True)
            sources = [output / "plate.1001.exr", output / "plate.1002.exr"]
            for index, source in enumerate(sources):
                source.write_bytes(f"frame-{index}".encode())
            preview = output / "preview.png"
            preview.write_bytes(b"preview-png")

            prompt = {
                "7": {
                    "class_type": "ACESIOEXRSaver",
                    "inputs": {
                        "output_dir": str(output),
                        "filename": "plate.%04d.exr",
                        "start_frame": 1001,
                    },
                }
            }
            history = {
                "run-2": {
                    "prompt": [2, prompt, {}, ["7"]],
                    "status": {"completed": True},
                    "outputs": {
                        "7": {},
                        "8": {"images": [{"filename": preview.name, "type": "output"}]},
                    },
                }
            }
            workflow = {"nodes": [{"id": 7, "type": "ACESIOEXRSaver"}], "links": []}
            request = {
                "key": "save-job",
                "session_id": "node-session",
                "instance_label": "ShotA",
                "output_spec": {
                    "kind": "sequence",
                    "first": 10,
                    "last": 11,
                    "start_number": 1001,
                    "padding": 4,
                },
                "dest_root": str(root / "exports"),
                "plate_name": "ShotA",
            }

            store, ui_bridge, comfy_client, record_paths, _ = self._run_save(
                request, prompt, history, workflow, comfy_dir
            )

            saved_dir = Path(store.get("save-job").saved_dir)
            self.assertEqual(Path(store.get("save-job").plate_path), saved_dir / "ShotA.%04d.exr")
            self.assertEqual((saved_dir / "ShotA.1001.exr").read_bytes(), b"frame-0")
            self.assertEqual((saved_dir / "ShotA.1002.exr").read_bytes(), b"frame-1")
            self.assertEqual((saved_dir / "ShotA_metadata.png").read_bytes(), b"preview-png")
            self.assertEqual(
                json.loads((saved_dir / "workflow.json").read_text(encoding="utf-8")),
                workflow,
            )
            ui_bridge.return_value.capture.assert_called_once_with(
                [],
                session_id="node-session",
                instance_label="ShotA",
                window_id="window",
            )
            comfy_client.return_value.submit_prompt.assert_not_called()
            record_paths.assert_called_once_with(
                [*sources, preview],
                "save-job",
                "run-2",
            )

    def test_image_save_copies_original_file_and_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            comfy_dir = root / "ComfyUI"
            output = comfy_dir / "output"
            output.mkdir(parents=True)
            image = output / "result.png"
            image.write_bytes(b"original-png")
            prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
            image_info = {"filename": image.name, "type": "output"}
            history = {
                "run-image": {
                    "prompt": [1, prompt, {}, ["7"]],
                    "status": {"completed": True},
                    "outputs": {"7": {"images": [image_info]}},
                }
            }
            workflow = {"nodes": [{"id": 7, "type": "SaveImage"}], "links": []}
            request = {
                "key": "image-job",
                "session_id": "node-image",
                "instance_label": "Still",
                "output_spec": {"kind": "image"},
                "dest_root": str(root / "exports"),
                "plate_name": "Still",
            }

            store, _, comfy_client, record_paths, _ = self._run_save(
                request, prompt, history, workflow, comfy_dir
            )

            saved_dir = Path(store.get("image-job").saved_dir)
            read_path = Path(store.get("image-job").plate_path)
            self.assertEqual(read_path, saved_dir / "Still.png")
            self.assertEqual(read_path.read_bytes(), b"original-png")
            self.assertEqual(store.get("image-job").read_color_space, "sRGB")
            self.assertEqual(
                json.loads((saved_dir / "workflow.json").read_text(encoding="utf-8")),
                workflow,
            )
            comfy_client.return_value.submit_prompt.assert_not_called()
            record_paths.assert_called_once_with([image], "image-job", "run-image")

            second_request = {**request, "key": "image-job-2"}
            second_store, _, _, _, second_message = self._run_save(
                second_request, prompt, history, workflow, comfy_dir
            )
            second_dir = Path(second_store.get("image-job-2").saved_dir)
            self.assertEqual(second_dir, saved_dir)
            self.assertEqual(second_message, "Result already exists")

    def test_missing_completed_run_errors_without_submitting_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            comfy_dir = root / "ComfyUI"
            comfy_dir.mkdir()
            prompt = {"7": {"class_type": "SaveImage", "inputs": {}}}
            store = JobStore()
            store._set("missing", "running", "saving")

            with (
                patch("daemon.jobs.ensure_comfy"),
                patch("daemon.jobs.comfy_reachable", return_value=True),
                patch("daemon.jobs.comfy_url", return_value="http://comfy"),
                patch("daemon.jobs.load_config", return_value=SimpleNamespace(
                    comfy_dir=str(comfy_dir), comfy_output_keep=50
                )),
                patch("daemon.jobs.ComfyClient") as comfy_client,
                patch("daemon.jobs.UiBridge") as ui_bridge,
            ):
                comfy_client.return_value.get_json.return_value = {
                    "open": True,
                    "window_id": "window",
                }
                comfy_client.return_value.histories.return_value = {}
                ui_bridge.return_value.capture.return_value = {
                    "prompt": prompt,
                    "workflow_json": {"nodes": [], "links": []},
                }
                with self.assertRaisesRegex(ComfyError, "No completed run matches"):
                    store._execute_save(
                        "missing",
                        {
                            "key": "missing",
                            "session_id": "node-session",
                            "output_spec": {"kind": "image"},
                            "dest_root": str(root / "exports"),
                            "plate_name": "missing",
                        },
                    )

            comfy_client.return_value.submit_prompt.assert_not_called()
            self.assertFalse((root / "exports" / "GenPulse_Results").exists())


if __name__ == "__main__":
    unittest.main()
