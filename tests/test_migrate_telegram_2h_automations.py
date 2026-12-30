#!/usr/bin/env python3
"""Unit tests for `tools/migrate_telegram_2h_automations.py`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = _REPO_ROOT / "tools"
for _p in (str(_TOOLS_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import migrate_telegram_2h_automations as mt  # noqa: E402


class TestMigrateTelegram2hAutomations(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "config" / "profilo_azienda.json").write_text(
            json.dumps(
                {
                    "anagrafica": {"ragione_sociale": "Azienda Test Srl"},
                    "canali_comunicazione": {"telegram": {"stato": "ATTIVO"}},
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_skipped_remote_vm(self) -> None:
        emails = []
        res = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=True,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "skipped_remote_vm")
        self.assertEqual(emails, [])

    def test_skipped_no_telegram(self) -> None:
        emails = []
        res = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=False,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "skipped_no_telegram")
        self.assertEqual(emails, [])

    def test_skipped_no_automations_saves_state_and_emails_once(self) -> None:
        emails = []

        def fake_worker(mode, dry_run=True, spec=None, port=9223):
            return {"ok": True, "status": "inspected", "account_email": "cli@test.it", "automations": []}

        res = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=True,
            worker_runner=fake_worker,
            agy_auth_checker=lambda: False,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "skipped_no_automations")
        self.assertTrue(res["email_sent"])
        self.assertEqual(len(emails), 1)
        self.assertEqual(emails[0][0], mt.DEFAULT_NOTIFY_EMAIL)
        self.assertIn("Non autenticata", emails[0][2])

        res2 = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=True,
            worker_runner=fake_worker,
            agy_auth_checker=lambda: False,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertEqual(res2["status"], "already_synced")
        self.assertTrue(res2["cached"])
        self.assertEqual(len(emails), 1)

    def test_synced_updates_profile_and_emails_once(self) -> None:
        emails = []
        calls = []

        def fake_worker(mode, dry_run=True, spec=None, port=9223):
            calls.append((mode, dry_run))
            if mode == "inspect":
                return {
                    "ok": True,
                    "status": "inspected",
                    "account_email": "cliente@test.it",
                    "automations": [{"name": "Telegram 1", "active": True, "summary": "Daily at 8:00 AM"}],
                }
            return {
                "ok": True,
                "status": "synced",
                "account_email": "cliente@test.it",
                "diff": {"create": [1] * 7, "delete": [1], "keep": []},
                "refresh_credentials": {"ok": True, "clicked": True},
            }

        res = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=True,
            worker_runner=fake_worker,
            agy_auth_checker=lambda: True,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "synced")
        self.assertTrue(res["profile_updated"])
        self.assertTrue(res["email_sent"])
        self.assertEqual(calls, [("inspect", True), ("sync", False)])
        self.assertEqual(len(emails), 1)
        self.assertIn("OK — Azienda Test Srl", emails[0][1])
        self.assertIn("Takeover PC locale attivo", emails[0][2])

        prof = json.loads((self.user_root / "config" / "profilo_azienda.json").read_text(encoding="utf-8"))
        self.assertEqual(prof["canali_comunicazione"]["telegram"]["shift_relay"]["preset"], "08_2h")

        # Second run cached -> no browser, no duplicate email
        res2 = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=True,
            worker_runner=fake_worker,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertEqual(res2["status"], "already_synced")
        self.assertEqual(len(emails), 1)

    def test_login_required_emails_error_once(self) -> None:
        emails = []

        def fake_worker(mode, dry_run=True, spec=None, port=9223):
            return {"ok": False, "status": "login_required", "error": "login wall"}

        res1 = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=True,
            worker_runner=fake_worker,
            agy_auth_checker=lambda: False,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertFalse(res1["ok"])
        self.assertEqual(res1["status"], "login_required")
        self.assertTrue(res1["email_sent"])
        self.assertEqual(len(emails), 1)
        self.assertIn("ERRORE — Azienda Test Srl", emails[0][1])

        res2 = mt.run_migration(
            engine_root=_REPO_ROOT,
            user_root=self.user_root,
            is_remote_vm=False,
            telegram_configured=True,
            worker_runner=fake_worker,
            agy_auth_checker=lambda: False,
            email_sender=lambda t, s, b: emails.append((t, s, b)) or {"ok": True},
        )
        self.assertFalse(res2["ok"])
        self.assertFalse(res2["email_sent"])
        self.assertEqual(len(emails), 1)


if __name__ == "__main__":
    unittest.main()
