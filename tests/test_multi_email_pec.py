#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test suite per il supporto nativo multi-Email & multi-PEC (zero attrito su singola casella).
Copre:
1. Schema & quickboot_manager (`is_default`, `is_default_pec`, `monitor_in_watcher`, promozione su delete)
2. email_tool (`resolve_pec_account_name`, `get_monitored_accounts`, `X-BackOffice-Account` solo su .eml)
3. pec_engine (`_resolve_profile_pec_account`, `create_pec_draft` con `is_default_pec` e `--account`)
4. Watcher (`EmailSensor`, `rule_engine`, `poll_once` multi-casella con fault isolation e cursore KV)
5. backoffice_bridge (`availableAccounts`, `action_save_draft`, `action_send_confirmed --account`)
6. settings_bridge (`upsert` multi-PEC senza sovrascrivere default standard, `toggle_watcher`, `delete`)
"""

from __future__ import annotations

import email
import email.policy
import json
import os
import sys
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
SYS000_DIR = ENGINE_ROOT / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda"
PLUGIN_BIN_DIR = ENGINE_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin"

for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR), str(SYS000_DIR), str(PLUGIN_BIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import quickboot_manager  # noqa: E402
import email_tool  # noqa: E402
import pec_engine  # noqa: E402
import backoffice_watcher  # noqa: E402
import rule_engine  # noqa: E402
from sensors import email_sensor  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402
import backoffice_bridge as bb  # noqa: E402
import settings_bridge as sb  # noqa: E402


def _make_pec_transport_eml(
    inner_from: str = "Mario Rossi <mario@cliente.it>",
    inner_to: str = "amm@pec.azienda.it",
    inner_subject: str = "Contestazione fattura 123",
    inner_body: str = "Si trasmette comunicazione formale.",
) -> EmailMessage:
    inner = EmailMessage()
    inner["From"] = inner_from
    inner["To"] = inner_to
    inner["Subject"] = inner_subject
    inner["Message-ID"] = "<inner-pec-001@cliente.it>"
    inner.set_content(inner_body)
    inner.add_attachment(b"%PDF-1.4 dummy", maintype="application", subtype="pdf", filename="atto.pdf")

    outer = EmailMessage()
    outer["From"] = "posta-certificata@pec.aruba.it"
    outer["To"] = inner_to
    outer["Subject"] = f"POSTA CERTIFICATA: {inner_subject}"
    outer["Message-ID"] = "<outer-pec-001@pec.aruba.it>"
    outer["X-Trasporto"] = "posta-certificata"
    outer.set_content("Messaggio di posta certificata.")

    daticert = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<postacert tipo="posta-certificata">'
        '<intestazione><mittente>mario@cliente.it</mittente>'
        f'<destinatari tipo="certificato">{inner_to}</destinatari>'
        f'<oggetto>{inner_subject}</oggetto></intestazione>'
        '<dati><gestore-emittente>Aruba PEC S.p.A.</gestore-emittente>'
        '<identificativo>opec2026.001</identificativo>'
        '<msgid>inner-pec-001@cliente.it</msgid></dati>'
        '</postacert>'
    ).encode("utf-8")
    outer.add_attachment(daticert, maintype="application", subtype="xml", filename="daticert.xml")
    outer.add_attachment(inner.as_bytes(), maintype="message", subtype="rfc822", filename="postacert.eml")
    return email.message_from_bytes(outer.as_bytes(), policy=email.policy.default)


def _make_pec_receipt_eml(receipt_type: str = "avvenuta-consegna", error: str = "") -> EmailMessage:
    outer = EmailMessage()
    outer["From"] = "posta-certificata@pec.aruba.it"
    outer["To"] = "amm@pec.azienda.it"
    outer["Subject"] = f"{receipt_type.upper()}: Invio contratto"
    outer["Message-ID"] = f"<rcpt-{receipt_type}@pec.aruba.it>"
    outer["X-Ricevuta"] = receipt_type
    outer["X-Riferimento-Message-ID"] = "<orig-001@pec.azienda.it>"
    outer.set_content("Ricevuta PEC.")
    err_attr = f' errore="{error}"' if error else ""
    daticert = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<postacert tipo="{receipt_type}"{err_attr}>'
        '<intestazione><mittente>amm@pec.azienda.it</mittente>'
        '<oggetto>Invio contratto</oggetto></intestazione>'
        '<dati><gestore-emittente>Aruba PEC S.p.A.</gestore-emittente>'
        '<identificativo>rcpt-001</identificativo>'
        '<msgid>orig-001@pec.azienda.it</msgid></dati>'
        '</postacert>'
    ).encode("utf-8")
    outer.add_attachment(daticert, maintype="application", subtype="xml", filename="daticert.xml")
    return email.message_from_bytes(outer.as_bytes(), policy=email.policy.default)


class TestMultiEmailPec(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime" / "bozze_email").mkdir(parents=True, exist_ok=True)
        self.profile_path = self.user_root / "config" / "profilo_azienda.json"
        self.md_path = self.user_root / "config" / "PROFILO_AZIENDA.md"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed_multi_accounts(self) -> None:
        quickboot_manager.add_email_account(
            alias="info_std",
            email="info@azienda.it",
            imap_host="mail.azienda.it",
            tipo="standard",
            provider="netsons",
            is_default=True,
            profile_path=self.profile_path,
            md_path=self.md_path,
            auto_init=True,
            user_root=self.user_root,
        )
        quickboot_manager.add_email_account(
            alias="vendite_std",
            email="vendite@azienda.it",
            imap_host="mail.azienda.it",
            tipo="standard",
            provider="netsons",
            monitor_in_watcher=False,
            profile_path=self.profile_path,
            md_path=self.md_path,
            user_root=self.user_root,
        )
        quickboot_manager.add_email_account(
            alias="pec_amm",
            email="amm@pec.azienda.it",
            imap_host="imaps.pec.aruba.it",
            smtp_host="smtps.pec.aruba.it",
            tipo="pec",
            provider="aruba_pec",
            is_default_pec=True,
            profile_path=self.profile_path,
            md_path=self.md_path,
            user_root=self.user_root,
        )
        quickboot_manager.add_email_account(
            alias="pec_gare",
            email="gare@pec.azienda.it",
            imap_host="mbox.cert.legalmail.it",
            smtp_host="sendm.cert.legalmail.it",
            tipo="pec",
            provider="legalmail",
            profile_path=self.profile_path,
            md_path=self.md_path,
            user_root=self.user_root,
        )

    def test_quickboot_multi_accounts_independent_defaults_and_promotion(self) -> None:
        self._seed_multi_accounts()
        accs = quickboot_manager.list_email_accounts(profile_path=self.profile_path, md_path=self.md_path)
        by_alias = {a["alias"]: a for a in accs}
        self.assertTrue(by_alias["info_std"]["is_default"])
        self.assertFalse(by_alias["info_std"]["is_default_pec"])
        self.assertFalse(by_alias["vendite_std"]["monitor_in_watcher"])
        self.assertTrue(by_alias["pec_amm"]["is_default_pec"])
        self.assertFalse(by_alias["pec_amm"]["is_default"])
        self.assertFalse(by_alias["pec_gare"]["is_default_pec"])

        # Cambio default PEC non deve toccare default email ordinaria
        quickboot_manager.add_email_account(
            alias="pec_gare",
            email="gare@pec.azienda.it",
            imap_host="mbox.cert.legalmail.it",
            smtp_host="sendm.cert.legalmail.it",
            tipo="pec",
            provider="legalmail",
            is_default_pec=True,
            profile_path=self.profile_path,
            md_path=self.md_path,
            user_root=self.user_root,
        )
        prof = json.loads(self.profile_path.read_text(encoding="utf-8"))
        self.assertEqual(prof["canali_comunicazione"]["pec"]["indirizzo"], "gare@pec.azienda.it")
        by_alias2 = {a["alias"]: a for a in prof["canali_comunicazione"]["email_accounts"]}
        self.assertTrue(by_alias2["info_std"]["is_default"])
        self.assertTrue(by_alias2["pec_gare"]["is_default_pec"])
        self.assertFalse(by_alias2["pec_amm"]["is_default_pec"])

        # Rimozione PEC predefinita promuove la residua
        quickboot_manager.remove_email_account(
            alias="pec_gare",
            profile_path=self.profile_path,
            md_path=self.md_path,
            user_root=self.user_root,
        )
        prof3 = json.loads(self.profile_path.read_text(encoding="utf-8"))
        self.assertEqual(prof3["canali_comunicazione"]["pec"]["indirizzo"], "amm@pec.azienda.it")
        by_alias3 = {a["alias"]: a for a in prof3["canali_comunicazione"]["email_accounts"]}
        self.assertTrue(by_alias3["pec_amm"]["is_default_pec"])

    def test_email_tool_helpers_and_bo_account_header_only_on_draft(self) -> None:
        self._seed_multi_accounts()
        with mock.patch("tools.workspace_paths.get_profilo_azienda_json", return_value=self.profile_path), \
             mock.patch("tools.workspace_paths.get_user_config_dir", return_value=self.user_root / "config"), \
             mock.patch.object(email_tool, "_load_secrets_cache", return_value={"env": {}, "email_accounts": {}}):
            self.assertEqual(email_tool.resolve_pec_account_name(None), "pec_amm")
            self.assertEqual(email_tool.resolve_pec_account_name("pec_gare"), "pec_gare")
            monitored = email_tool.get_monitored_accounts()
            self.assertEqual([a["alias"] for a in monitored], ["info_std", "pec_amm", "pec_gare"])

        draft_msg, _ = email_tool._build_email_message(
            from_addr="amm@pec.azienda.it",
            to="dest@pec.it",
            subject="Test draft",
            body_text="Ciao",
            x_unsent=True,
            bo_account="pec_amm",
            bo_account_type="pec",
        )
        self.assertEqual(draft_msg["X-BackOffice-Account"], "pec_amm")
        self.assertEqual(draft_msg["X-BackOffice-Account-Type"], "pec")

        smtp_msg, _ = email_tool._build_email_message(
            from_addr="amm@pec.azienda.it",
            to="dest@pec.it",
            subject="Test smtp",
            body_text="Ciao",
            x_unsent=False,
            bo_account="pec_amm",
            bo_account_type="pec",
        )
        self.assertIsNone(smtp_msg.get("X-BackOffice-Account"))
        self.assertIsNone(smtp_msg.get("X-BackOffice-Account-Type"))

    def test_pec_engine_default_pec_and_header(self) -> None:
        self._seed_multi_accounts()
        out_eml = self.user_root / "runtime" / "bozze_email" / "test_pec.eml"
        with mock.patch("tools.workspace_paths.get_profilo_azienda_json", return_value=self.profile_path):
            res = pec_engine.create_pec_draft(
                to="protocollo@pec.comune.it",
                subject="Offerta gara",
                body_text="In allegato.",
                out_eml_path=str(out_eml),
            )
        self.assertEqual(res["account"], "pec_amm")
        self.assertEqual(res["from"], "amm@pec.azienda.it")
        msg = email.message_from_bytes(out_eml.read_bytes(), policy=email.policy.default)
        self.assertEqual(msg["X-BackOffice-Account"], "pec_amm")
        self.assertEqual(msg["X-BackOffice-Account-Type"], "pec")

    def test_watcher_pec_parsing_rules_and_receipts(self) -> None:
        # Busta trasporto PEC -> estrae mittente/oggetto/allegati reali
        pec_msg = _make_pec_transport_eml()
        sig = email_sensor._parse_message_to_signal(
            msg=pec_msg,
            account="pec_amm",
            external_id="imap:10:1",
            uid="1",
            uidvalidity="10",
            source_path="",
            rubrica=[],
            replied_ids=set(),
            is_pec_account=True,
            account_email="amm@pec.azienda.it",
            account_display="PEC Amministrazione",
        )
        self.assertEqual(sig.source, "pec")
        self.assertEqual(sig.sender, "mario@cliente.it")
        self.assertEqual(sig.subject, "Contestazione fattura 123")
        self.assertEqual([a["filename"] for a in sig.attachments], ["atto.pdf"])

        rules_cfg = rule_engine.load_watcher_rules(self.user_root / "config" / "watcher_rules.json")
        ev = rule_engine.evaluate_signal(sig, rules_cfg)
        self.assertEqual(ev["decision"], "matched")
        self.assertEqual(ev["category"], "pec")
        self.assertEqual(ev["priority"], "alta")

        # Ricevuta positiva -> scarto silenzioso
        rcpt_ok = _make_pec_receipt_eml("avvenuta-consegna")
        sig_ok = email_sensor._parse_message_to_signal(
            msg=rcpt_ok, account="pec_amm", external_id="imap:10:2", uid="2", uidvalidity="10",
            source_path="", rubrica=[], replied_ids=set(), is_pec_account=True, account_email="amm@pec.azienda.it",
        )
        ev_ok = rule_engine.evaluate_signal(sig_ok, rules_cfg)
        self.assertEqual(ev_ok["decision"], "discard")
        self.assertEqual(ev_ok["rule_id"], "pec_receipt_ok")

        # Errore consegna -> notifica prioritaria
        rcpt_err = _make_pec_receipt_eml("errore-consegna", error="casella piena")
        sig_err = email_sensor._parse_message_to_signal(
            msg=rcpt_err, account="pec_amm", external_id="imap:10:3", uid="3", uidvalidity="10",
            source_path="", rubrica=[], replied_ids=set(), is_pec_account=True, account_email="amm@pec.azienda.it",
        )
        ev_err = rule_engine.evaluate_signal(sig_err, rules_cfg)
        self.assertEqual(ev_err["decision"], "matched")
        self.assertEqual(ev_err["rule_id"], "pec_errore_consegna")
        self.assertEqual(ev_err["priority"], "alta")

    def test_watcher_poll_once_multi_account_isolation_and_kv_cursors(self) -> None:
        self._seed_multi_accounts()
        db_path = self.user_root / "runtime" / "watcher_state.sqlite"
        store = WatcherStateStore(db_path)

        def _fake_poll(sensor_self):
            if sensor_self.account == "pec_amm":
                raise RuntimeError("IMAP timeout simulato")
            is_pec = sensor_self.account == "pec_gare"
            return {
                "signals": [],
                "diagnostics": {
                    "mode": "imap_live",
                    "account": sensor_self.account,
                    "is_pec": is_pec,
                    "last_uid": 5,
                    "new_signals": 0,
                },
            }

        with mock.patch("tools.workspace_paths.get_profilo_azienda_json", return_value=self.profile_path), \
             mock.patch.object(email_tool, "_load_secrets_cache", return_value={"env": {}, "email_accounts": {}}), \
             mock.patch.object(email_sensor.EmailSensor, "poll", _fake_poll):
            res = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=db_path,
                dry_run=True,
                no_notify=True,
            )

        self.assertEqual(res["sensors"]["email"]["mode"], "multi_account")
        self.assertIn("error", res["sensors"]["email"]["accounts"]["pec_amm"])
        self.assertTrue(res["sensors"]["pec"]["enabled"])
        self.assertIn("pec_gare", res["sensors"]["pec"]["accounts"])

        # Cursori multipli KV
        store.set_cursor("info_std", "INBOX", "100", 12)
        store.set_cursor("pec_amm", "INBOX", "200", 34)
        with mock.patch("tools.workspace_paths.get_profilo_azienda_json", return_value=self.profile_path), \
             mock.patch.object(email_tool, "_load_secrets_cache", return_value={"env": {}, "email_accounts": {}}):
            meta = backoffice_watcher._collect_local_cursor_meta(store, {"email": {"folder": "INBOX"}})
        self.assertEqual(meta["email_account"], "info_std")
        self.assertEqual(len(meta["email_cursors"]), 2)

        store2 = WatcherStateStore(self.user_root / "runtime" / "watcher_state2.sqlite")
        changed = backoffice_watcher._sync_cursor_from_presence_payload(store2, {"active": True, "meta": meta})
        self.assertTrue(changed)
        self.assertEqual(store2.get_cursor("info_std", "INBOX"), ("100", 12))
        self.assertEqual(store2.get_cursor("pec_amm", "INBOX"), ("200", 34))

    def test_backoffice_bridge_multi_account_save_and_send(self) -> None:
        self._seed_multi_accounts()
        eml_path = self.user_root / "runtime" / "bozze_email" / "bozza_test.eml"
        msg = EmailMessage()
        msg["X-Unsent"] = "1"
        msg["From"] = "info@azienda.it"
        msg["To"] = "protocollo@pec.comune.it"
        msg["Subject"] = "Invio pratica"
        msg.set_content("Testo di prova.")
        eml_path.write_bytes(msg.as_bytes())

        card = bb.action_draft_card({"path": str(eml_path)}, self.user_root)
        self.assertTrue(card["ok"])
        self.assertEqual(len(card["availableAccounts"]), 4)

        # Cambio casella mittente -> salva header X-BackOffice-Account
        saved = bb.action_save_draft(
            {"id": f"eml:{eml_path.name}", "kind": "email", "eml_path": str(eml_path), "account": "pec_gare"},
            self.user_root,
        )
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["detail"]["account"], "pec_gare")
        self.assertTrue(saved["detail"]["isPec"])

        # Invio confermato inoltra --account pec_gare
        captured_cmds = []

        def _fake_run(cmd, timeout=30):
            captured_cmds.append(list(cmd))
            return 0, {"ok": True, "success": True, "sent_saved": True}, ""

        with mock.patch.object(bb, "_run_python_tool", side_effect=_fake_run):
            sent = bb.action_send_confirmed(
                {
                    "id": f"eml:{eml_path.name}",
                    "kind": "email",
                    "eml_path": str(eml_path),
                    "confirmed": True,
                    "user_confirmed_dialog": True,
                    "confirm_recipient": "protocollo@pec.comune.it",
                    "confirm_subject": "Invio pratica",
                },
                self.user_root,
            )
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["account"], "pec_gare")
        self.assertTrue(captured_cmds)
        cmd0 = captured_cmds[0]
        self.assertIn("--account", cmd0)
        self.assertEqual(cmd0[cmd0.index("--account") + 1], "pec_gare")

    def test_settings_bridge_multi_pec_and_toggle_watcher(self) -> None:
        base = {"user_root": str(self.user_root)}
        sb.action_manage_email_account({
            **base, "op": "upsert", "alias": "info_std", "email": "info@azienda.it",
            "tipo": "standard", "provider": "netsons", "imap_host": "mail.azienda.it", "is_default": True,
        })
        sb.action_manage_email_account({
            **base, "op": "upsert", "alias": "pec_1", "email": "pec1@pec.it",
            "tipo": "pec", "provider": "aruba_pec", "imap_host": "imaps.pec.aruba.it", "is_default_pec": True,
        })
        sb.action_manage_email_account({
            **base, "op": "upsert", "alias": "pec_2", "email": "pec2@legalmail.it",
            "tipo": "pec", "provider": "legalmail", "imap_host": "mbox.cert.legalmail.it", "is_default_pec": False,
        })
        tog = sb.action_manage_email_account({**base, "op": "toggle_watcher", "alias": "pec_2", "monitor_in_watcher": False})
        self.assertTrue(tog["ok"])

        prof_txt = self.profile_path.read_text(encoding="utf-8")
        self.assertNotIn("password", prof_txt.lower())
        loaded = json.loads(prof_txt)
        by_alias = {a["alias"]: a for a in loaded["canali_comunicazione"]["email_accounts"]}
        self.assertTrue(by_alias["info_std"]["is_default"])
        self.assertTrue(by_alias["pec_1"]["is_default_pec"])
        self.assertFalse(by_alias["pec_2"]["monitor_in_watcher"])

        sb.action_manage_email_account({**base, "op": "delete", "alias": "pec_1"})
        loaded2 = json.loads(self.profile_path.read_text(encoding="utf-8"))
        by_alias2 = {a["alias"]: a for a in loaded2["canali_comunicazione"]["email_accounts"]}
        self.assertTrue(by_alias2["pec_2"]["is_default_pec"])


if __name__ == "__main__":
    unittest.main()
