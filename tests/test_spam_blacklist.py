#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite per Anti-Spam, Blacklist, Scarto Silenzioso AI e Ripristino da Spam."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
WATCHER_DIR = ENGINE_ROOT / "tools" / "watcher"
SETTINGS_BRIDGE_DIR = ENGINE_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin"
for _p in (str(ENGINE_ROOT), str(ENGINE_ROOT / "tools"), str(WATCHER_DIR), str(SETTINGS_BRIDGE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import email_tool
import spam_blacklist
import rule_engine
from sensors.base import RawSignal
from state_store import WatcherStateStore
import backoffice_watcher
import settings_bridge


class TestSpamBlacklistAndSilentDiscard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name)
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        (self.user_root / "archivi").mkdir(parents=True, exist_ok=True)
        self.db_path = self.user_root / "runtime" / "watcher_state.sqlite"
        self.store = WatcherStateStore(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pattern_granularity_corporate_vs_consumer(self) -> None:
        pat_corp, scope_corp = spam_blacklist.compute_blacklist_pattern(
            "Paghe365 <richiesta_autorizzazione@mail.pagheonline.info>"
        )
        self.assertEqual(pat_corp, "@pagheonline.info")
        self.assertEqual(scope_corp, "domain")

        pat_gmail, scope_gmail = spam_blacklist.compute_blacklist_pattern("spammer@gmail.com")
        self.assertEqual(pat_gmail, "spammer@gmail.com")
        self.assertEqual(scope_gmail, "email")

        pat_libero, scope_libero = spam_blacklist.compute_blacklist_pattern("mario@libero.it")
        self.assertEqual(pat_libero, "mario@libero.it")
        self.assertEqual(scope_libero, "email")

        pat_pec, scope_pec = spam_blacklist.compute_blacklist_pattern("azienda@pec.it")
        self.assertEqual(pat_pec, "azienda@pec.it")
        self.assertEqual(scope_pec, "email")

    def test_safety_shield_protects_rubrica_pec_banks_and_whitelist(self) -> None:
        # Rubrica
        res_rub = spam_blacklist.add_blacklist_entry(
            self.user_root,
            "cliente@azienda.it",
            source="ai_auto",
            in_rubrica=True,
        )
        self.assertFalse(res_rub["ok"])
        self.assertTrue(res_rub.get("protected"))

        # PEC
        res_pec = spam_blacklist.add_blacklist_entry(
            self.user_root,
            "studio@legalmail.it",
            source="ai_auto",
        )
        self.assertFalse(res_pec["ok"])
        self.assertEqual(res_pec.get("protection_reason"), "pec_sender")

        # Bank / Institutional
        res_bank = spam_blacklist.add_blacklist_entry(
            self.user_root,
            "avvisi@intesasanpaolo.com",
            source="ai_auto",
        )
        self.assertFalse(res_bank["ok"])

        # Own domain (blocked even for manual)
        res_own = spam_blacklist.add_blacklist_entry(
            self.user_root,
            "info@andreasergon.com",
            source="manual",
            own_domains=["andreasergon.com"],
        )
        self.assertFalse(res_own["ok"])
        self.assertEqual(res_own.get("protection_reason"), "own_domain")

        # Whitelist overrides blacklist
        spam_blacklist.add_blacklist_entry(self.user_root, "offerta@pagheonline.info", source="ai_auto")
        spam_blacklist.add_whitelist_entry(self.user_root, "@pagheonline.info", note="Test")
        blk_data = spam_blacklist.load_blacklist_data(self.user_root)
        self.assertIsNone(spam_blacklist.match_blacklist("anna@pagheonline.info", blk_data))

    def test_italian_cold_outreach_paghe365_blocked_before_preventivo_rule(self) -> None:
        rules_cfg = json.loads(json.dumps(rule_engine.DEFAULT_WATCHER_RULES))
        for r in rules_cfg["rules"]:
            if r["id"] == "richiesta_preventivo":
                r["enabled"] = True

        sig = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="imap:1393154630:21992",
            title="Paghe365: Chiedo rispettosamente autorizzazione",
            sender="richiesta_autorizzazione@pagheonline.info",
            sender_name="Paghe365",
            subject="Chiedo rispettosamente autorizzazione",
            body_snippet=(
                'Spett.Le Sergon\nBuongiorno, sono Anna di "Paghe365".\n'
                "Chiedo rispettosamente autorizzazione per poterle inviare un preventivo, "
                "in quanto ci occupiamo di servizio di elaborazione buste paga a 15 euro a cedolino.\n"
                'Se ho il permesso di inviarlo mi risponda " SI " a questo messaggio.'
            ),
            uid="21992",
            in_rubrica=False,
        )
        ev = rule_engine.evaluate_signal(sig, rules_cfg)
        self.assertEqual(ev["decision"], "discard")
        self.assertIn("italian_cold_outreach_spam", ev["reasons"])
        self.assertTrue(spam_blacklist.is_deterministic_spam_reason(ev["reasons"]))

    def test_deterministic_spam_reason_excludes_benign_automated(self) -> None:
        self.assertTrue(spam_blacklist.is_deterministic_spam_reason(["blacklist:@pagheonline.info"]))
        self.assertTrue(spam_blacklist.is_deterministic_spam_reason(["cold_outreach_spam"]))
        self.assertTrue(spam_blacklist.is_deterministic_spam_reason(["spamhaus-dbl:127.0.1.2"]))
        self.assertTrue(spam_blacklist.is_deterministic_spam_reason(["server-spam-flag"]))
        self.assertFalse(spam_blacklist.is_deterministic_spam_reason(["noreply-sender"]))
        self.assertFalse(spam_blacklist.is_deterministic_spam_reason(["list-unsubscribe"]))
        self.assertFalse(spam_blacklist.is_deterministic_spam_reason(["auto-submitted:auto-generated"]))
        self.assertFalse(spam_blacklist.is_deterministic_spam_reason(["rdap-young-domain:10d<45d"]))

    def test_dismiss_event_cli_false_positive_vs_commercial_spam(self) -> None:
        ev1_id, _ = self.store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="imap:1:1001",
            message_id="<fp@cliente.it>",
            uid="1001",
            sender="info@fornitore-reale.it",
            title="Aggiornamento ordine",
            action="notify_and_wakeup",
            rule_id="richiesta_preventivo",
            status="unread",
            wakeup_status="running",
            payload={"signal": {"sender": "info@fornitore-reale.it", "subject": "Aggiornamento ordine", "uid": "1001"}},
        )
        ev2_id, _ = self.store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="imap:1:1002",
            message_id="<spam@pagheonline.info>",
            uid="1002",
            sender="richiesta_autorizzazione@pagheonline.info",
            title="Chiedo rispettosamente autorizzazione",
            action="notify_and_wakeup",
            rule_id="richiesta_preventivo",
            status="unread",
            wakeup_status="running",
            payload={
                "signal": {
                    "sender": "richiesta_autorizzazione@pagheonline.info",
                    "sender_name": "Paghe365",
                    "subject": "Chiedo rispettosamente autorizzazione",
                    "uid": "1002",
                    "message_id": "<spam@pagheonline.info>",
                }
            },
        )
        self.assertEqual(self.store.unread_count(), 2)

        # 1. False positive -> no blacklist, no IMAP move, 0 unread for ev1
        with mock.patch.object(email_tool, "move_messages_to_folder") as mv_mock:
            rc = backoffice_watcher.main(
                [
                    "--user-root",
                    str(self.user_root),
                    "dismiss-event",
                    "--event-id",
                    str(ev1_id),
                    "--kind",
                    "false_positive",
                    "--reason",
                    "Aggiornamento ordine non preventivo",
                    "--state-db",
                    str(self.db_path),
                    "--json",
                ]
            )
            self.assertEqual(rc, 0)
            mv_mock.assert_not_called()

        ev1 = self.store.get_event(ev1_id)
        self.assertEqual(ev1["action"], "discard")
        self.assertEqual(ev1["status"], "read")
        self.assertEqual(ev1["wakeup_status"], "ai_discarded")

        # 2. Commercial spam -> blacklisted as @pagheonline.info, moved to Spam, quarantine row logged
        with mock.patch.object(
            email_tool,
            "move_messages_to_folder",
            return_value={"ok": True, "moved": 1, "target_folder": "INBOX.Spam", "method": "uid_move"},
        ) as mv_mock:
            rc2 = backoffice_watcher.main(
                [
                    "--user-root",
                    str(self.user_root),
                    "dismiss-event",
                    "--event-id",
                    str(ev2_id),
                    "--kind",
                    "commercial_spam",
                    "--reason",
                    "Proposta commerciale buste paga",
                    "--state-db",
                    str(self.db_path),
                    "--json",
                ]
            )
            self.assertEqual(rc2, 0)
            mv_mock.assert_called_once()

        self.assertEqual(self.store.unread_count(), 0)
        ev2 = self.store.get_event(ev2_id)
        self.assertEqual(ev2["action"], "discard")
        self.assertEqual(ev2["wakeup_status"], "ai_spam_blocked")

        blk = spam_blacklist.load_blacklist_data(self.user_root)
        self.assertEqual(len(blk["entries"]), 1)
        self.assertEqual(blk["entries"][0]["pattern"], "@pagheonline.info")

        q_rows = self.store.list_spam_quarantine(limit=10)
        self.assertEqual(len(q_rows), 1)
        self.assertEqual(q_rows[0]["message_id"], "<spam@pagheonline.info>")
        self.assertTrue(q_rows[0]["moved_ok"])

    def test_apply_triage_spam_flag(self) -> None:
        ev_id, _ = self.store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="imap:1:2001",
            message_id="<cold@seoagency.biz>",
            uid="2001",
            sender="sales@seoagency.biz",
            title="Boost your rankings",
            action="triage_queue",
            rule_id="doubtful_triage",
            status="triage",
            wakeup_status="triage_running",
            payload={"signal": {"sender": "sales@seoagency.biz", "subject": "Boost your rankings", "uid": "2001", "message_id": "<cold@seoagency.biz>"}},
        )
        with mock.patch.object(
            email_tool,
            "move_messages_to_folder",
            return_value={"ok": True, "moved": 1, "target_folder": "INBOX.Spam", "method": "uid_move"},
        ) as mv_mock:
            rc = backoffice_watcher.main(
                [
                    "--user-root",
                    str(self.user_root),
                    "apply-triage",
                    "--spam",
                    str(ev_id),
                    "--state-db",
                    str(self.db_path),
                    "--json",
                ]
            )
            self.assertEqual(rc, 0)
            mv_mock.assert_called_once()

        ev = self.store.get_event(ev_id)
        self.assertEqual(ev["wakeup_status"], "triage_spam_blocked")
        blk = spam_blacklist.load_blacklist_data(self.user_root)
        self.assertEqual(blk["entries"][0]["pattern"], "@seoagency.biz")

    def test_restore_message_from_spam_imap(self) -> None:
        fake_imap = mock.MagicMock()
        fake_imap.capabilities = ("IMAP4REV1", "MOVE", "UIDPLUS")
        fake_imap.select.return_value = ("OK", [b"1"])
        fake_imap.uid.side_effect = [
            ("OK", [b"555"]),  # SEARCH HEADER Message-ID
            ("OK", [b""]),     # MOVE 555 "INBOX"
        ]
        with mock.patch.object(email_tool, "connect_imap", return_value=(fake_imap, {})), mock.patch.object(
            email_tool, "resolve_imap_special_folder", return_value="INBOX.Spam"
        ):
            res = email_tool.restore_message_from_spam(
                message_id="<spam@pagheonline.info>",
                account="netsons_andrea",
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["restored"], 1)
        self.assertEqual(res["method"], "uid_move")

    def test_settings_bridge_antispam_actions(self) -> None:
        r_add = settings_bridge.action_manage_antispam(
            {"user_root": str(self.user_root), "op": "add_blacklist", "pattern": "promo@spamcorp.it"}
        )
        self.assertTrue(r_add["ok"])
        self.assertEqual(len(r_add["antispam"]["entries"]), 1)
        entry_id = r_add["antispam"]["entries"][0]["id"]

        r_save = settings_bridge.action_manage_antispam(
            {"user_root": str(self.user_root), "op": "save_settings", "auto_move_deterministic_spam_to_spam": False}
        )
        self.assertTrue(r_save["ok"])
        self.assertFalse(r_save["antispam"]["settings"]["auto_move_deterministic_spam_to_spam"])

        r_rm = settings_bridge.action_manage_antispam(
            {"user_root": str(self.user_root), "op": "remove_blacklist", "id": entry_id, "also_whitelist": True}
        )
        self.assertTrue(r_rm["ok"])
        self.assertEqual(len(r_rm["antispam"]["entries"]), 0)
        self.assertEqual(len(r_rm["antispam"]["whitelist"]), 1)


if __name__ == "__main__":
    unittest.main()
