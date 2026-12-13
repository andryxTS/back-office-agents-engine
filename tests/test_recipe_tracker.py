#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari per tools/recipe_tracker.py in directory temporanea isolata."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
TRACKER_PATH = TOOLS_DIR / "recipe_tracker.py"


class RecipeTrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, dict]:
        cmd = [sys.executable, str(TRACKER_PATH), *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=15)
        data = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {}
        return proc.returncode, data

    def test_full_draft_upgrade_and_reset_lifecycle(self) -> None:
        chat1 = "11111111-1111-1111-1111-111111111111"
        chat2 = "22222222-2222-2222-2222-222222222222"
        chat3 = "33333333-3333-3333-3333-333333333333"
        recipe_name = "test_gestionale_xyz"

        # 1. new-draft in Tier 3 isolato
        code, res = self.run_cli(
            "new-draft", recipe_name,
            "--interface", "NO-COM (UIA)",
            "--processes", "easyfatt,danea",
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["tier"], "tier3")
        tier3_file = Path(res["path"])
        self.assertTrue(tier3_file.is_file())

        # 2. mark-used su chat1
        code, res = self.run_cli(
            "mark-used", recipe_name,
            "--chat-id", chat1,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["action"], "marked_used")
        self.assertEqual(res["chat_id"], chat1)

        # 3. mark-used su chat2 non sovrascrive CHAT_ID precedente
        code, res = self.run_cli(
            "mark-used", recipe_name,
            "--chat-id", chat2,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["action"], "already_marked_other_chat")
        self.assertEqual(res["existing_chat_id"], chat1)

        # 4. start-upgrade nella stessa chat1 -> SAME_CHAT
        code, res = self.run_cli(
            "start-upgrade", recipe_name,
            "--current-chat-id", chat1,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertFalse(res["should_upgrade"])
        self.assertEqual(res["reason"], "SAME_CHAT")

        # 5. start-upgrade in chat2 -> should_upgrade=True e IN_AGGIORNAMENTO
        code, res = self.run_cli(
            "start-upgrade", recipe_name,
            "--current-chat-id", chat2,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertTrue(res["should_upgrade"])
        self.assertEqual(res["status"], "IN_AGGIORNAMENTO")
        self.assertEqual(res["source_chat_id"], chat1)

        # 6. Secondo start-upgrade concorrente -> UPGRADE_IN_PROGRESS
        code, res = self.run_cli(
            "start-upgrade", recipe_name,
            "--current-chat-id", chat3,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertFalse(res["should_upgrade"])
        self.assertEqual(res["reason"], "UPGRADE_IN_PROGRESS")

        # 7. complete-upgrade --reset-draft -> torna BOZZA con chat2
        code, res = self.run_cli(
            "complete-upgrade", recipe_name,
            "--reset-draft",
            "--chat-id", chat2,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "BOZZA")
        self.assertEqual(res["chat_id"], chat2)

        # 8. Nuovo start-upgrade da chat3 -> OK, poi complete-upgrade --content-file -> VERIFICATA
        code, res = self.run_cli(
            "start-upgrade", recipe_name,
            "--current-chat-id", chat3,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertTrue(res["should_upgrade"])

        verified_md = self.user_root / "verified_input.md"
        verified_md.write_text("# Ricetta Test Verificata\n\n- UIA ok, niente COM.\n", encoding="utf-8")
        code, res = self.run_cli(
            "complete-upgrade", recipe_name,
            "--content-file", str(verified_md),
            "--chat-id", chat2,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["status"], "VERIFICATA")

        # 9. start-upgrade e mark-used dopo VERIFICATA non modificano stato
        code, res = self.run_cli(
            "start-upgrade", recipe_name,
            "--current-chat-id", chat3,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertFalse(res["should_upgrade"])
        self.assertEqual(res["reason"], "ALREADY_VERIFIED")

        code, res = self.run_cli(
            "mark-used", recipe_name,
            "--chat-id", chat3,
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["action"], "noop_already_verified")

        # 10. status --json rileva override Tier 3
        code, res = self.run_cli("status", recipe_name, "--user-root", str(self.user_root), "--json")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["recipe"]["tier"], "tier3")
        self.assertTrue(res["recipe"]["has_tier3_override"])
        self.assertEqual(res["recipe"]["status"], "VERIFICATA")

    def test_mark_used_copies_engine_recipe_to_tier3_without_modifying_engine(self) -> None:
        # Crea copia temporanea simulando comportamento su ricetta Engine esistente (sap_gui)
        engine_sap = TOOLS_DIR.parent / ".agents" / "plugins" / "computer-use" / "recipes" / "sap_gui.md"
        before_bytes = engine_sap.read_bytes()

        code, res = self.run_cli(
            "mark-used", "sap_gui",
            "--chat-id", "44444444-4444-4444-4444-444444444444",
            "--user-root", str(self.user_root),
            "--json",
        )
        self.assertEqual(code, 0, res)
        self.assertEqual(res["action"], "marked_used")
        self.assertEqual(res["copied_from"], "tier2")
        self.assertTrue((self.user_root / "config" / "computer_use_recipes" / "sap_gui.md").is_file())
        self.assertEqual(engine_sap.read_bytes(), before_bytes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
