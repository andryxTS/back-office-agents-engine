#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit test per SYS-008 (verify_and_complete_setup.py)."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

PROC_DIR = Path(__file__).resolve().parent
SCRIPT = PROC_DIR / "verify_and_complete_setup.py"


class TestSys008VerifyAndCompleteSetup(unittest.TestCase):
    def test_audit_json_structure(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "audit", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertIn("ready_for_onboarding", data)
        self.assertIn("missing_steps", data)
        self.assertIn("checks", data)
        self.assertTrue(data["checks"]["prereqs"]["python"])

    def test_repair_dry_run_json(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "repair", "--dry-run", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        self.assertIn(proc.returncode, (0, 1))
        data = json.loads(proc.stdout)
        self.assertTrue(data["dry_run"])
        self.assertIn("actions_executed", data)
        self.assertIn("missing_before", data)
        self.assertIn("missing_after", data)


if __name__ == "__main__":
    unittest.main()
