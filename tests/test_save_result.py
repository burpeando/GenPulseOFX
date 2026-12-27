# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from core.save_result import save_completed_output


class SaveResultTests(unittest.TestCase):
    def test_repeated_plate_names_use_separate_non_overwriting_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source"
            source.mkdir()
            (source / "plate.1001.exr").write_bytes(b"first frame")
            workflow = {"nodes": []}
            first_dir, first_pattern, first_duplicate = save_completed_output(
                root / "dest",
                "ShotA",
                "sequence",
                [source / "plate.1001.exr"],
                workflow,
            )
            (source / "plate.1001.exr").write_bytes(b"second frame")
            second_dir, second_pattern, second_duplicate = save_completed_output(
                root / "dest",
                "ShotA",
                "sequence",
                [source / "plate.1001.exr"],
                workflow,
            )

            self.assertEqual(first_dir.name, "ShotA")
            self.assertEqual(second_dir.name, "ShotA_1")
            self.assertFalse(first_duplicate)
            self.assertFalse(second_duplicate)
            self.assertEqual(first_pattern.name, "ShotA.%04d.exr")
            self.assertEqual(second_pattern.name, "ShotA_1.%04d.exr")
            self.assertEqual(
                (first_dir / "ShotA.1001.exr").read_bytes(), b"first frame"
            )
            self.assertEqual(
                (second_dir / "ShotA_1.1001.exr").read_bytes(), b"second frame"
            )

    def test_identical_result_reuses_folder_and_reports_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "plate.png"
            source.write_bytes(b"same image")
            report: list[str] = []
            workflow = {"nodes": [{"type": "SaveImage"}]}
            first = save_completed_output(
                root / "dest", "ShotA", "image", [source], workflow
            )
            duplicate = save_completed_output(
                root / "dest",
                "ShotA",
                "image",
                [source],
                workflow,
                report=report.append,
            )

        self.assertEqual(duplicate[:2], first[:2])
        self.assertFalse(first[2])
        self.assertTrue(duplicate[2])
        self.assertEqual(report, ["Result already exists"])

    def test_different_workflow_is_not_treated_as_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "plate.png"
            source.write_bytes(b"same image")
            first = save_completed_output(
                root / "dest", "ShotA", "image", [source], {"nodes": []}
            )
            second = save_completed_output(
                root / "dest", "ShotA", "image", [source], {"nodes": [{"id": 1}]}
            )

        self.assertNotEqual(first[0], second[0])
        self.assertFalse(second[2])


if __name__ == "__main__":
    unittest.main()
