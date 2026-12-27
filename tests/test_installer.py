# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Windows installer helper tests. These do not copy files into Program Files."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "installer" / "test-installer.ps1"


@unittest.skipUnless(sys.platform == "win32", "The GenPulse installer is Windows-only")
class InstallerTests(unittest.TestCase):
    def test_installer_helpers(self) -> None:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(SCRIPT),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            self.fail(completed.stdout + "\n" + completed.stderr)
        self.assertIn("All installer tests passed", completed.stdout)


if __name__ == "__main__":
    unittest.main()
