#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari per tools/send_policy_manager.py e integrazione settings_bridge.py."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import send_policy_manager as spm  # noqa: E402


def _load_settings_bridge():
    bridge_path = REPO_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin" / "settings_bridge.py"
    spec = importlib.util.spec_from_file_location("_test_settings_bridge", str(bridge_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestSendPolicyManager(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_defaults_all_channels_require_confirmation(self) -> None:
        summary = spm.build_settings_summary(user_root=self.user_root)
        self.assertFalse(summary["any_auto_send"])
        self.assertEqual(summary["cooldown_days"], 7)
        self.assertEqual(summary["max_prompts"], 5)
        ch_ids = [c["channel"] for c in summary["channels"]]
        self.assertEqual(ch_ids, ["whatsapp", "telegram", "email", "pec"])
        for c in summary["channels"]:
            self.assertTrue(c["require_confirmation"])
            self.assertFalse(c["auto_send_allowed"])
            self.assertEqual(c["prompt_count"], 0)
            self.assertTrue(c["should_offer_auto_send"])
            self.assertIsNotNone(c["suggested_hint"])

    def test_channel_alias_normalization(self) -> None:
        self.assertEqual(spm.normalize_channel("wa"), "whatsapp")
        self.assertEqual(spm.normalize_channel("TG"), "telegram")
        self.assertEqual(spm.normalize_channel("gmail"), "email")
        self.assertEqual(spm.normalize_channel("PEC"), "pec")
        with self.assertRaises(ValueError):
            spm.normalize_channel("fax")

    def test_toggle_single_channel_independently(self) -> None:
        res = spm.set_channel_confirmation("whatsapp", False, user_root=self.user_root)
        self.assertFalse(res["require_confirmation"])
        self.assertTrue(res["auto_send_allowed"])
        self.assertFalse(res["should_offer_auto_send"])
        self.assertIsNone(res["suggested_hint"])

        # Gli altri canali restano protetti
        self.assertTrue(spm.is_confirmation_required("telegram", user_root=self.user_root))
        self.assertTrue(spm.is_confirmation_required("email", user_root=self.user_root))
        self.assertTrue(spm.is_confirmation_required("pec", user_root=self.user_root))
        self.assertFalse(spm.is_confirmation_required("whatsapp", user_root=self.user_root))

        # Reset globale riporta tutto a True
        reset_summary = spm.reset_all_confirmations(user_root=self.user_root)
        self.assertFalse(reset_summary["any_auto_send"])
        self.assertTrue(spm.is_confirmation_required("whatsapp", user_root=self.user_root))

    def test_prompt_cooldown_7_days_and_max_5_cap(self) -> None:
        t0 = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)

        # Prima offerta consentita
        p0 = spm.get_channel_policy("whatsapp", user_root=self.user_root, now=t0)
        self.assertTrue(p0["should_offer_auto_send"])
        self.assertEqual(p0["prompt_count"], 0)

        # Registra 1° promemoria
        p1 = spm.record_auto_send_prompt("whatsapp", user_root=self.user_root, now=t0)
        self.assertEqual(p1["prompt_count"], 1)
        self.assertFalse(p1["should_offer_auto_send"])
        self.assertTrue(p1["cooldown_active"])

        # Dopo 6 giorni e 23 ore: ancora bloccato
        p1_early = spm.get_channel_policy(
            "whatsapp",
            user_root=self.user_root,
            now=t0 + timedelta(days=6, hours=23),
        )
        self.assertFalse(p1_early["should_offer_auto_send"])
        self.assertTrue(p1_early["cooldown_active"])

        # Dopo 7 giorni esatti: consentito di nuovo (2° promemoria)
        p1_ready = spm.get_channel_policy(
            "whatsapp",
            user_root=self.user_root,
            now=t0 + timedelta(days=7),
        )
        self.assertTrue(p1_ready["should_offer_auto_send"])
        self.assertFalse(p1_ready["cooldown_active"])

        # Registra promemoria 2, 3, 4, 5 a distanza di 7 giorni
        cur = t0
        for expected_count in (2, 3, 4, 5):
            cur = cur + timedelta(days=7)
            rec = spm.record_auto_send_prompt("whatsapp", user_root=self.user_root, now=cur)
            self.assertEqual(rec["prompt_count"], expected_count)

        # Dopo il 5° promemoria: NON deve mai più proporlo, nemmeno dopo 30 giorni
        p_after_cap = spm.get_channel_policy(
            "whatsapp",
            user_root=self.user_root,
            now=cur + timedelta(days=30),
        )
        self.assertEqual(p_after_cap["prompt_count"], 5)
        self.assertEqual(p_after_cap["prompts_remaining"], 0)
        self.assertFalse(p_after_cap["should_offer_auto_send"])
        self.assertIsNone(p_after_cap["suggested_hint"])

        # Intanto un altro canale (es. email) è ancora indipendente e idoneo
        p_email = spm.get_channel_policy("email", user_root=self.user_root, now=cur)
        self.assertTrue(p_email["should_offer_auto_send"])

    def test_settings_bridge_integration(self) -> None:
        sb = _load_settings_bridge()
        loaded = sb.action_load_all(
            {
                "user_root": str(self.user_root),
                "_skip_process_check": True,
                "_skip_cf_check": True,
            }
        )
        self.assertTrue(loaded["ok"])
        self.assertIn("send_policy", loaded)
        self.assertEqual(len(loaded["send_policy"]["channels"]), 4)
        self.assertFalse(loaded["send_policy"]["any_auto_send"])

        saved = sb.action_save_send_policy(
            {
                "user_root": str(self.user_root),
                "op": "set_channel",
                "channel": "whatsapp",
                "require_confirmation": False,
            }
        )
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["send_policy"]["any_auto_send"])
        wa_row = next(c for c in saved["send_policy"]["channels"] if c["channel"] == "whatsapp")
        self.assertFalse(wa_row["require_confirmation"])

        reset_res = sb.action_save_send_policy(
            {
                "user_root": str(self.user_root),
                "op": "reset_defaults",
            }
        )
        self.assertTrue(reset_res["ok"])
        self.assertFalse(reset_res["send_policy"]["any_auto_send"])

    def test_mcp_server_tool_names_within_64_chars_and_send_policy_roundtrip(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node non disponibile su PATH")

        server_path = REPO_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin" / "mcp-server.mjs"
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "bo_app_cfg_send_policy",
                    "arguments": {
                        "op": "set_channel",
                        "channel": "email",
                        "require_confirmation": False,
                        "user_root": str(self.user_root),
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "bo_app_cfg_send_policy",
                    "arguments": {
                        "op": "reset_defaults",
                        "user_root": str(self.user_root),
                    },
                },
            },
        ]
        stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
        proc = subprocess.run(
            [node_bin, str(server_path)],
            input=stdin_payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

        responses = {}
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line)
            if "id" in msg:
                responses[msg["id"]] = msg

        self.assertIn(2, responses)
        tools = responses[2]["result"]["tools"]
        tool_names = [t["name"] for t in tools]
        prefix = "mcp_backoffice-suite_backoffice-suite_"
        pattern = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
        for name in tool_names:
            full = prefix + name
            self.assertRegex(full, pattern, msg=f"Tool name too long or invalid: {full} (len={len(full)})")

        self.assertIn("bo_app_cfg_send_policy", tool_names)
        old_names = [
            "bo_app_explorer_inject_chat",
            "bo_app_cfg_manage_telegram_user",
            "bo_app_cfg_manage_email_account",
            "bo_app_cfg_manage_mailing_lists",
            "bo_app_cfg_save_computer_use",
            "bo_app_cfg_save_send_policy",
        ]
        for old in old_names:
            self.assertNotIn(old, tool_names)

        self.assertIn(3, responses)
        res3 = responses[3]["result"]
        self.assertFalse(res3["isError"])
        sc3 = res3["structuredContent"]
        self.assertTrue(sc3["ok"])
        email_row = next(c for c in sc3["send_policy"]["channels"] if c["channel"] == "email")
        self.assertFalse(email_row["require_confirmation"])

        self.assertIn(4, responses)
        res4 = responses[4]["result"]
        self.assertFalse(res4["isError"])
        sc4 = res4["structuredContent"]
        self.assertTrue(sc4["ok"])
        self.assertTrue(spm.is_confirmation_required("email", user_root=self.user_root))


if __name__ == "__main__":
    unittest.main()
