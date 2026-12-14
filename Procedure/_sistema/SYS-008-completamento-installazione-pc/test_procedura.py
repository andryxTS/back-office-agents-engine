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

    def test_vault_channels_kv_live_checks(self):
        from unittest import mock

        if str(PROC_DIR) not in sys.path:
            sys.path.insert(0, str(PROC_DIR))
        import verify_and_complete_setup as vcs  # type: ignore

        if str(vcs.ENGINE_ROOT) not in sys.path:
            sys.path.insert(0, str(vcs.ENGINE_ROOT))
        from tools import credentials_manager as real_cm  # type: ignore

        fake_et = mock.MagicMock()

        # Case A: Telegram configured without Mail Bridge -> presence_bridge_missing=True
        with mock.patch.object(real_cm, "load_secrets_cache", return_value={"env": {"TELEGRAM_BOT_TOKEN": "123:abc"}}):
            with mock.patch.dict(sys.modules, {"email_tool": fake_et}):
                res_a = vcs._check_vault_channels()
        self.assertTrue(res_a["telegram_bot_configured"])
        self.assertFalse(res_a["mail_bridge_configured"])
        self.assertTrue(res_a["presence_bridge_missing"])
        self.assertFalse(res_a["presence_kv_missing"])

        # Case B: Bridge configured, worker responds ok=True but kv_configured=False -> presence_kv_missing=True
        bridge_env = {
            "env": {
                "TELEGRAM_BOT_TOKEN": "123:abc",
                "MAIL_BRIDGE_URL": "https://test.workers.dev",
                "MAIL_BRIDGE_TOKEN": "tok",
            }
        }
        fake_et.bridge_presence_status.return_value = {"ok": True, "kv_configured": False}
        with mock.patch.object(real_cm, "load_secrets_cache", return_value=bridge_env):
            with mock.patch.dict(sys.modules, {"email_tool": fake_et}):
                res_b = vcs._check_vault_channels()
        self.assertTrue(res_b["mail_bridge_configured"])
        self.assertTrue(res_b["mail_bridge_live_ok"])
        self.assertFalse(res_b["mail_bridge_kv_configured"])
        self.assertTrue(res_b["presence_kv_missing"])

        # Case C: Bridge configured, worker responds ok=True and kv_configured=True -> all green
        fake_et.bridge_presence_status.return_value = {"ok": True, "kv_configured": True}
        with mock.patch.object(real_cm, "load_secrets_cache", return_value=bridge_env):
            with mock.patch.dict(sys.modules, {"email_tool": fake_et}):
                res_c = vcs._check_vault_channels()
        self.assertTrue(res_c["mail_bridge_live_ok"])
        self.assertTrue(res_c["mail_bridge_kv_configured"])
        self.assertFalse(res_c["presence_kv_missing"])


if __name__ == "__main__":
    unittest.main()
