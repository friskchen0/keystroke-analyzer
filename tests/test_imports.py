"""Platform-isolation checks for the core import boundary."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ImportIsolationTests(unittest.TestCase):
    def test_importing_core_does_not_load_windows_or_tkinter_modules(self):
        probe = """
import json
import sys

import keystroke_analyzer.core

payload = {
    "ctypes_loaded": "ctypes" in sys.modules,
    "tkinter_loaded": "tkinter" in sys.modules,
    "windows_modules": sorted(
        name for name in sys.modules
        if "user32" in name.lower() or "win32" in name.lower()
    ),
}
print(json.dumps(payload))
"""
        result = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ctypes_loaded"])
        self.assertFalse(payload["tkinter_loaded"])
        self.assertEqual(payload["windows_modules"], [])


if __name__ == "__main__":
    unittest.main()
