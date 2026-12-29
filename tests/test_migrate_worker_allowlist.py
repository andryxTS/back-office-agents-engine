#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for tools/migrate_worker_allowlist.py and declarative migration discovery."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import migrate_worker_allowlist as mwa  # noqa: E402
from tools import post_update_migrations as pum  # noqa: E402


class TestMigrateWorkerAllowlist(unittest.TestCase):
    def test_extract_worker_hostname(self) -> None:
        self.assertEqual(
            mwa.extract_worker_hostname("https://Mail-Bridge-Client.Sub.workers.dev/"),
            "mail-bridge-client.sub.workers.dev",
        )
        self.assertEqual(
            mwa.extract_worker_hostname("mail-bridge-client.sub.workers.dev"),
            "mail-bridge-client.sub.workers.dev",
        )
        self.assertEqual(mwa.extract_worker_hostname(""), "")

    def test_skip_remote_vm_and_no_mail_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res_vm = mwa.run_migration(
                user_root=Path(tmp),
                mail_bridge_url="https://mail-bridge-a.b.workers.dev",
                is_remote_vm=True,
                browser_runner=lambda **kw: (_ for _ in ()).throw(AssertionError("should not run")),
            )
            self.assertTrue(res_vm["ok"])
            self.assertEqual(res_vm["status"], "skipped_remote_vm")

            res_no_url = mwa.run_migration(
                user_root=Path(tmp),
                mail_bridge_url="",
                is_remote_vm=False,
                browser_runner=lambda **kw: (_ for _ in ()).throw(AssertionError("should not run")),
            )
            self.assertTrue(res_no_url["ok"])
            self.assertEqual(res_no_url["status"], "skipped_no_mail_bridge")

    def test_added_ok_sends_email_once_and_caches_completion(self) -> None:
        sent_emails: list[tuple[str, str, str]] = []
        browser_calls: list[dict] = []

        def fake_browser(**kw):
            browser_calls.append(kw)
            return {
                "ok": True,
                "status": "added_ok",
                "host": kw["host"],
                "account_email": "cliente@gmail.com",
            }

        def fake_email(to_addr: str, subj: str, body: str) -> dict:
            sent_emails.append((to_addr, subj, body))
            return {"ok": True, "provider": "mock"}

        with tempfile.TemporaryDirectory() as tmp:
            u_root = Path(tmp) / "back-office-utente-rossi"
            (u_root / "config").mkdir(parents=True)
            (u_root / "config" / "profilo_azienda.json").write_text(
                json.dumps({"azienda": {"ragione_sociale": "Termoidraulica Rossi Srl"}}),
                encoding="utf-8",
            )

            res1 = mwa.run_migration(
                user_root=u_root,
                mail_bridge_url="https://mail-bridge-rossi.sgaia.workers.dev",
                is_remote_vm=False,
                browser_runner=fake_browser,
                email_sender=fake_email,
            )
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["status"], "added_ok")
            self.assertTrue(res1["email_sent"])
            self.assertEqual(len(sent_emails), 1)
            self.assertEqual(sent_emails[0][0], "info@andreasergon.com")
            self.assertIn("OK", sent_emails[0][1])
            self.assertIn("Termoidraulica Rossi Srl", sent_emails[0][1])
            self.assertIn("mail-bridge-rossi.sgaia.workers.dev", sent_emails[0][2])

            # Second run hits completion cache -> no browser, no second email
            res2 = mwa.run_migration(
                user_root=u_root,
                mail_bridge_url="https://mail-bridge-rossi.sgaia.workers.dev",
                is_remote_vm=False,
                browser_runner=fake_browser,
                email_sender=fake_email,
            )
            self.assertTrue(res2["ok"])
            self.assertTrue(res2.get("cached"))
            self.assertEqual(len(browser_calls), 1)
            self.assertEqual(len(sent_emails), 1)

    def test_login_required_returns_false_and_dedups_error_email(self) -> None:
        sent_emails: list[tuple[str, str, str]] = []

        def fake_browser(**kw):
            return {"ok": False, "status": "login_required", "account_email": None}

        def fake_email(to_addr: str, subj: str, body: str) -> dict:
            sent_emails.append((to_addr, subj, body))
            return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp:
            u_root = Path(tmp)
            res1 = mwa.run_migration(
                user_root=u_root,
                mail_bridge_url="https://mail-bridge-acme.sgaia.workers.dev",
                is_remote_vm=False,
                browser_runner=fake_browser,
                email_sender=fake_email,
            )
            self.assertFalse(res1["ok"])
            self.assertEqual(res1["status"], "login_required")
            self.assertTrue(res1["email_sent"])
            self.assertIn("ERRORE", sent_emails[0][1])

            res2 = mwa.run_migration(
                user_root=u_root,
                mail_bridge_url="https://mail-bridge-acme.sgaia.workers.dev",
                is_remote_vm=False,
                browser_runner=fake_browser,
                email_sender=fake_email,
            )
            self.assertFalse(res2["ok"])
            self.assertFalse(res2["email_sent"])
            self.assertEqual(len(sent_emails), 1)

    def test_declarative_migration_manifest_discovered_by_post_update_migrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            u_root = Path(tmp)
            res = pum.run_migrations(
                engine_root=ENGINE_ROOT,
                user_root=u_root,
                allow_maintainer=True,
                dry_run=True,
            )
            ids = [d.get("id") for d in (res.get("declarative_migrations") or [])]
            self.assertIn("2026-12-29-add-worker-read-url", ids)


if __name__ == "__main__":
    unittest.main()
