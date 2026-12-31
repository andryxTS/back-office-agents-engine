#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite autonoma per tools/watcher (filtri L0/L1/L2, state_store, custom rules, tray ico)."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
WATCHER_DIR = ENGINE_ROOT / "tools" / "watcher"
for p in (str(ENGINE_ROOT), str(ENGINE_ROOT / "tools"), str(WATCHER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import backoffice_watcher  # noqa: E402
import live_bridge  # noqa: E402
from notifications_ui import NotificationsUIServer  # noqa: E402
import rule_engine  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402
import wakeup_adapter  # noqa: E402
import win_notify  # noqa: E402
import spam_filters  # noqa: E402
from sensors import email_sensor  # noqa: E402
from sensors.base import RawSignal  # noqa: E402


class TestWatcherSuite(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_disable_online = os.environ.get("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK")
        os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = "1"
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.user_root = Path(self.tmp_dir.name) / "user_repo"
        (self.user_root / "config").mkdir(parents=True)
        (self.user_root / "archivi").mkdir(parents=True)
        (self.user_root / "runtime").mkdir(parents=True)

        fixtures_root = Path(__file__).resolve().parent / "fixtures" / "demo_preventivi"
        for rel in (
            "config/watcher_rules.json",
            "archivi/rubrica_contatti.json",
        ):
            src = fixtures_root / rel
            if src.is_file():
                shutil.copy2(src, self.user_root / rel)

        self.emails_dir = fixtures_root / "emails"
        self.state_db = self.user_root / "runtime" / "test_watcher.sqlite"

    def tearDown(self) -> None:
        if self._prev_disable_online is None:
            os.environ.pop("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK", None)
        else:
            os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = self._prev_disable_online
        self.tmp_dir.cleanup()

    def test_poll_once_mock_emails_level0_discard_and_preventivi_match(self) -> None:
        res = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=self.emails_dir,
            state_db=self.state_db,
            dry_run=True,
            no_notify=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["total_scanned"], 4)
        self.assertEqual(res["discarded"], 1)
        self.assertEqual(res["matched_or_notified"], 3)
        self.assertEqual(res["unread_total"], 3)

        by_ext = {r["external_id"]: r for r in res["results"]}
        self.assertEqual(by_ext["mock:04_newsletter_spam_da_scartare.eml"]["decision"], "discard")
        self.assertEqual(by_ext["mock:01_richiesta_completa_falegnameria_nordest.eml"]["rule_id"], "richiesta_preventivo")
        self.assertEqual(by_ext["mock:02_richiesta_vaga_studio_bianchi.eml"]["action"], "notify_and_wakeup")
        self.assertEqual(by_ext["mock:03_cliente_storico_sconto_25_furlan.eml"]["rule_id"], "richiesta_preventivo")

        # Zero wakeup AI automatici durante il polling: solo notifica pronta per clic manuale utente
        self.assertEqual(len(res["wakeups"]), 0)
        store_check = WatcherStateStore(self.state_db)
        recent = store_check.recent_events(unread_only=True, limit=10)
        self.assertEqual(len(recent), 3)
        self.assertTrue(all(ev["wakeup_status"] == "ready_for_user" for ev in recent))

        # Seconda scansione identica: zero duplicati
        res2 = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=self.emails_dir,
            state_db=self.state_db,
            dry_run=True,
            no_notify=True,
        )
        self.assertEqual(res2["total_scanned"], 0)

    def test_custom_user_rule_procura_and_ack(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="procura_caso_xy",
            name="Notifica Procura Caso XY",
            any_keywords=["procura", "caso xy"],
            action="notify_only",
            priority=5,
        )
        custom_dir = self.user_root / "custom_eml"
        custom_dir.mkdir()
        (custom_dir / "procura.eml").write_text(
            "From: cancelleria@tribunale-demo.it\n"
            "To: info@andreasergon.com\n"
            "Subject: Notifica dalla Procura per Caso XY\n"
            "Message-ID: <procura-xy-001@tribunale-demo.it>\n\n"
            "Si trasmette avviso urgente relativo al Caso XY.\n",
            encoding="utf-8",
        )
        res = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=custom_dir,
            state_db=self.state_db,
            dry_run=True,
            no_notify=True,
        )
        self.assertEqual(res["matched_or_notified"], 1)
        self.assertEqual(res["results"][0]["rule_id"], "procura_caso_xy")
        self.assertEqual(res["results"][0]["action"], "notify_only")
        self.assertEqual(len(res["wakeups"]), 0)

        store = WatcherStateStore(self.state_db)
        self.assertEqual(store.unread_count(), 1)
        store.mark_all_read()
        self.assertEqual(store.unread_count(), 0)

    def test_badge_icon_and_wakeup_doctor(self) -> None:
        ico_path = self.user_root / "runtime" / "badge_3.ico"
        win_notify.generate_badge_icon_ico(3, ico_path)
        self.assertTrue(ico_path.is_file() and ico_path.stat().st_size > 100)

        doc = wakeup_adapter.doctor()
        self.assertTrue(doc["ok"])
        self.assertIn("agy_cli", doc["backends"])

    def test_notifications_ui_server_endpoints(self) -> None:
        store = WatcherStateStore(self.state_db)
        store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="ui-test-1",
            title="Richiesta preventivo UI test",
            action="notify_only",
            rule_id="richiesta_preventivo",
            sender="cliente@test.it",
            payload={"signal": {"sender_name": "Cliente Test", "subject": "Preventivo test", "body_snippet": "Salve"}},
        )
        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            dry_run=True,
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(base_url, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                html_txt = resp.read().decode("utf-8")
                self.assertIn("Centro Back-Office", html_txt)
                self.assertIn("prefers-color-scheme", html_txt)
                self.assertIn("<dialog", html_txt)
                self.assertIn("Prepara risposta e preventivo", html_txt)
                self.assertIn("api/quote-pdf", html_txt)
                self.assertIn('<details class="more-panel"', html_txt)
                self.assertNotIn(":3016", html_txt)
                self.assertNotIn("Copia prompt", html_txt)
                self.assertNotIn("Trigger attivi", html_txt)
                self.assertNotIn("Visualizza Bozza Email", html_txt)

            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st["ok"])
                self.assertEqual(st["unread_count"], 1)

            req = urllib.request.Request(
                f"{base_url}api/ack",
                data=json.dumps({"all": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                ack_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ack_res["ok"])
                self.assertEqual(ack_res["unread_count"], 0)
        finally:
            srv.stop()

    def test_poll_once_uses_active_ui_deep_link_on_toast(self) -> None:
        (self.user_root / "runtime" / "watcher.lock").write_text(str(os.getpid()), encoding="utf-8")
        (self.user_root / "runtime" / "watcher_ui.url").write_text("http://127.0.0.1:54321/", encoding="utf-8")

        custom_dir = self.user_root / "deep_eml"
        custom_dir.mkdir()
        (custom_dir / "req.eml").write_text(
            "From: mario@test-demo.it\n"
            "To: info@andreasergon.com\n"
            "Subject: Richiesta preventivo urgente\n"
            "Message-ID: <deep-link-01@test-demo.it>\n\n"
            "Vorrei un preventivo per il nostro ufficio.\n",
            encoding="utf-8",
        )

        with mock.patch.object(win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            res = backoffice_watcher.poll_once(
                user_root=self.user_root,
                mock_eml_dir=custom_dir,
                state_db=self.state_db,
                dry_run=True,
                no_notify=False,
            )
            self.assertEqual(res["matched_or_notified"], 1)
            self.assertTrue(m_toast.called)
            ev_id = res["results"][0]["event_id"]
            kwargs = m_toast.call_args.kwargs
            self.assertEqual(kwargs["launch_url"], f"http://127.0.0.1:54321/?event={ev_id}")
            self.assertEqual(kwargs["buttons"][0]["url"], f"http://127.0.0.1:54321/?event={ev_id}")

    def test_launch_interactive_agy_terminal_visible_console(self) -> None:
        store = WatcherStateStore(self.state_db)
        ev_id, _ = store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="payload-test-1",
            title="Test payload",
            action="notify_only",
            rule_id="richiesta_preventivo",
        )
        store.update_event_payload(ev_id, {"ai_backend": "agy_interactive_terminal", "ai_pid": 4321})
        ev = store.recent_events(limit=1)[0]
        self.assertEqual(ev["payload"]["ai_pid"], 4321)
        self.assertEqual(ev["payload"]["ai_backend"], "agy_interactive_terminal")

        fake_proc = mock.MagicMock(pid=9876)
        with mock.patch("wakeup_adapter._find_agy", return_value="agy.EXE"), \
             mock.patch("subprocess.Popen", return_value=fake_proc) as m_popen:
            res = wakeup_adapter.launch_interactive_agy_terminal(
                prompt="Elabora\ntest\n  multiriga",
                project="bdefd519-a715-4af8-a4dd-80dd5ecb0750",
                model="flash",
                cwd=str(ENGINE_ROOT),
                add_dirs=[str(self.user_root)],
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["opened"])
            self.assertEqual(res["pid"], 9876)
            cmd = m_popen.call_args.args[0]
            kwargs = m_popen.call_args.kwargs
            self.assertIn("--project", cmd)
            self.assertIn("bdefd519-a715-4af8-a4dd-80dd5ecb0750", cmd)
            self.assertIn("--model", cmd)
            self.assertIn("gemini-helium-low", cmd)
            self.assertIn("--mode", cmd)
            self.assertIn("auto", cmd)
            self.assertIn("--dangerously-skip-permissions", cmd)
            self.assertIn("--add-dir", cmd)
            self.assertIn(str(self.user_root), cmd)
            self.assertIn("-i", cmd)
            self.assertIn("Elabora test multiriga", cmd)
            self.assertNotIn("-p", cmd)
            self.assertNotIn("stdin", kwargs)
            if os.name == "nt":
                self.assertEqual(kwargs.get("creationflags"), subprocess.CREATE_NEW_CONSOLE)

    def test_live_bridge_parses_transcript_and_links_preventivi_db(self) -> None:
        brain_dir = self.user_root / "fake_cli_brain"
        conv_dir = brain_dir / "conv-1234" / ".system_generated" / "logs"
        conv_dir.mkdir(parents=True)
        t_path = conv_dir / "transcript.jsonl"

        # Stato 1: working (tool_calls senza risposta finale DONE)
        t_path.write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": "<USER_REQUEST>\n[Richiesta #77] Elabora preventivo per c.bianchi@studiobianchi-demo.it\n</USER_REQUEST>"}) + "\n"
            + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "run_command", "args": {"toolSummary": '"Analisi contesto preventivo"'}}]}) + "\n",
            encoding="utf-8",
        )
        ev = {
            "id": 77,
            "sender": "c.bianchi@studiobianchi-demo.it",
            "message_id": "<msg-77@demo.it>",
            "wakeup_status": "opened_terminal",
            "payload": {"ai_pid": os.getpid(), "signal": {"subject": "Preventivo AI"}},
        }
        cid = live_bridge.find_conversation_for_event(ev, cli_brain_dir=brain_dir)
        self.assertEqual(cid, "conv-1234")
        live_working = live_bridge.build_event_live_state(ev, user_root=self.user_root, cli_brain_dir=brain_dir)
        self.assertEqual(live_working["phase"], "working")
        self.assertEqual(live_working["current_activity"], "Analisi contesto preventivo")

        # Stato 1b: waiting_approval se un tool_call resta fermo >= 25s su console attiva
        old_ts = time.time() - 60.0
        os.utime(t_path, (old_ts, old_ts))
        live_approval = live_bridge.build_event_live_state(ev, user_root=self.user_root, cli_brain_dir=brain_dir)
        self.assertEqual(live_approval["phase"], "waiting_approval")

        # Stato 2: waiting_user + preventivi.sqlite + file esistenti
        pdf_file = self.user_root / "runtime" / "prev_77.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\n")
        eml_file = self.user_root / "runtime" / "bozza_77.eml"
        eml_file.write_text(
            "From: info@andreasergon.com\n"
            "To: c.bianchi@studiobianchi-demo.it\n"
            "Subject: Re: Preventivo AI (PREV-2026-0077)\n\n"
            "Gentile Chiara Bianchi,\n\nin allegato la nostra proposta.",
            encoding="utf-8",
        )
        db_path = self.user_root / "data" / "preventivi.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db_path))
        con.execute(
            "CREATE TABLE preventivi (id INTEGER PRIMARY KEY, numero TEXT, stato TEXT, cliente_nome TEXT, cliente_email TEXT, email_message_id TEXT, oggetto_richiesta TEXT, totale REAL, imponibile REAL, iva_totale REAL, pdf_path TEXT, docx_path TEXT, eml_draft_path TEXT, triggers_json TEXT, updated_at TEXT)"
        )
        con.execute(
            "INSERT INTO preventivi VALUES (1, 'PREV-2026-0077', 'BOZZA', 'Chiara Bianchi', 'c.bianchi@studiobianchi-demo.it', '<msg-77@demo.it>', 'Preventivo AI', 671.0, 550.0, 121.0, ?, ?, ?, ?, '2026-11-28T14:40:00')",
            (str(pdf_file), str(self.user_root / "runtime" / "missing.docx"), str(eml_file), json.dumps([{"id": "TRIG-PREV-02", "title": "Avviso", "detail": "Dettaglio"}])),
        )
        con.commit()
        con.close()

        with t_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "### Specchietto\nTutto pronto."}) + "\n")

        live_done = live_bridge.build_event_live_state(ev, user_root=self.user_root, cli_brain_dir=brain_dir)
        self.assertEqual(live_done["phase"], "waiting_user")
        self.assertIn("Tutto pronto", live_done["last_reply"])
        self.assertEqual(live_done["quote"]["numero"], "PREV-2026-0077")
        self.assertEqual(live_done["quote"]["pdf_name"], "prev_77.pdf")
        self.assertIsNotNone(live_done["quote"]["draft_email"])
        self.assertEqual(live_done["quote"]["draft_email"]["to"], "c.bianchi@studiobianchi-demo.it")
        self.assertIn("Gentile Chiara Bianchi", live_done["quote"]["draft_email"]["body"])
        self.assertIsNotNone(live_done["links"]["pdf_url"])
        self.assertIn(":3016/?file=", live_done["links"]["pdf_url"])
        self.assertIsNotNone(live_done["links"]["eml_draft_url"])
        self.assertIsNone(live_done["links"]["docx_url"])

    def test_notifications_ui_live_panel_and_followup_endpoint(self) -> None:
        brain_dir = self.user_root / "fake_cli_brain_ui"
        conv_dir = brain_dir / "conv-ui-1" / ".system_generated" / "logs"
        conv_dir.mkdir(parents=True)
        store = WatcherStateStore(self.state_db)
        ev_id, _ = store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="ui-live-1",
            title="Preventivo live",
            action="notify_only",
            rule_id="richiesta_preventivo",
            sender="cliente@live.it",
            wakeup_status="opened_terminal",
            payload={"ai_pid": os.getpid(), "signal": {"sender_name": "Cliente Live", "subject": "Preventivo live", "body_snippet": "Dettaglio"}},
        )
        (conv_dir / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": f"[Richiesta #{ev_id}] Analizza"}) + "\n"
            + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "Preventivo pronto"}) + "\n",
            encoding="utf-8",
        )
        received_followups = []
        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
            cli_brain_dir=brain_dir,
            on_followup_event=lambda eid, pr: (received_followups.append((eid, pr)), {"ok": True, "message": "Istruzione inviata al terminale AI."})[1],
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(base_url, timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
                self.assertIn("Centro Back-Office", html_txt)
                self.assertIn("Salva bozza", html_txt)
                self.assertIn("api/followup", html_txt)
                self.assertIn("api/open-app", html_txt)
                self.assertIn("api/quote-pdf", html_txt)
                self.assertNotIn(":3016", html_txt)

            with urllib.request.urlopen(f"{base_url}gateway/v1/sidecars/backoffice_watcher/api/state", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(st["events"][0]["live"]["conv_id"], "conv-ui-1")
                self.assertEqual(st["events"][0]["live"]["phase"], "waiting_user")

            req = urllib.request.Request(
                f"{base_url}api/followup",
                data=json.dumps({"id": ev_id, "prompt": "Applica sconto 10%"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                f_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(f_res["ok"])
            self.assertEqual(received_followups, [(ev_id, "Applica sconto 10%")])

            with mock.patch.object(win_notify, "open_in_app_window", return_value={"ok": True, "mode": "app_window"}) as m_app:
                req_app = urllib.request.Request(
                    f"{base_url}api/open-app",
                    data=json.dumps({"id": ev_id}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_app, timeout=5) as resp:
                    a_res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(a_res["ok"])
                self.assertTrue(m_app.called)
                self.assertIn(f"?event={ev_id}", m_app.call_args.args[0])
        finally:
            srv.stop()

    def test_wakeup_adapter_resume_conv_id(self) -> None:
        fake_proc = mock.MagicMock(pid=7654)
        with mock.patch("wakeup_adapter._find_agy", return_value="agy.EXE"), \
             mock.patch("subprocess.Popen", return_value=fake_proc) as m_popen:
            res = wakeup_adapter.launch_interactive_agy_terminal(
                prompt="Continua",
                project="bdefd519-a715-4af8-a4dd-80dd5ecb0750",
                model="flash",
                resume_conv_id="381a3f46-23fd-4cc6-a456-1643f885d5e5",
            )
            self.assertTrue(res["ok"])
            cmd = m_popen.call_args.args[0]
            self.assertIn("--mode", cmd)
            self.assertIn("auto", cmd)
            self.assertIn("--dangerously-skip-permissions", cmd)
            self.assertIn("--resume", cmd)
            self.assertIn("381a3f46-23fd-4cc6-a456-1643f885d5e5", cmd)
            self.assertIn("-i", cmd)
            if os.name == "nt":
                self.assertEqual(m_popen.call_args.kwargs.get("creationflags"), subprocess.CREATE_NEW_CONSOLE)

    def test_agentapi_start_and_send_message(self) -> None:
        fake_new = mock.MagicMock(
            returncode=0,
            stdout=json.dumps({"response": {"newConversation": {"conversationId": "conv-abc-123"}}}),
            stderr="",
        )
        fake_send = mock.MagicMock(returncode=0, stdout="{}", stderr="")
        with mock.patch("wakeup_adapter._find_agentapi", return_value="agentapi.bat"), \
             mock.patch("subprocess.run", side_effect=[fake_new, fake_send]) as m_run:
            res_new = wakeup_adapter.start_agentapi_conversation("Prepara bozza", title="Prev #1", model="flash")
            self.assertTrue(res_new["ok"])
            self.assertEqual(res_new["conversation_id"], "conv-abc-123")
            self.assertIn("new-conversation", m_run.call_args_list[0].args[0])

            res_send = wakeup_adapter.send_agentapi_message("conv-abc-123", "Applica sconto 10%")
            self.assertTrue(res_send["ok"])
            self.assertIn("send-message", m_run.call_args_list[1].args[0])

    def test_live_bridge_app_brain_dir_and_human_labels(self) -> None:
        app_brain = self.user_root / "fake_app_brain"
        conv_dir = app_brain / "conv-app-99" / ".system_generated" / "logs"
        conv_dir.mkdir(parents=True)
        (conv_dir / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": "<USER_REQUEST>\n[Richiesta #99] Leggi Skills/SKILL_PREVENTIVI_COWORKING.md e elabora account=netsons source_path=x.eml\n</USER_REQUEST>"}) + "\n"
            + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python tools/preventivi_engine.py create"}}]}) + "\n"
            + json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "Proposta completata."}) + "\n",
            encoding="utf-8",
        )
        ev = {
            "id": 99,
            "sender": "cliente@esempio.it",
            "wakeup_status": "triggered",
            "payload": {"ai_backend": "agentapi", "ai_conv_id": "conv-app-99"},
        }
        state = live_bridge.build_event_live_state(ev, user_root=self.user_root, app_brain_dir=app_brain)
        self.assertEqual(state["conv_id"], "conv-app-99")
        self.assertEqual(state["phase"], "waiting_user")
        self.assertEqual(state["steps"][0]["label"], "Calcolo preventivo e Pro-Forma PDF")
        self.assertTrue(state["turns"][0]["is_system"])

    def test_poll_once_on_auto_prepare_queues_without_intermediate_toast(self) -> None:
        queued_ids = []
        custom_dir = self.user_root / "auto_eml"
        custom_dir.mkdir()
        (custom_dir / "prev.eml").write_text(
            "From: luca@azienda-demo.it\n"
            "To: info@andreasergon.com\n"
            "Subject: Richiesta preventivo urgente\n"
            "Message-ID: <auto-q-01@azienda-demo.it>\n\n"
            "Buongiorno, vorremmo un preventivo.\n",
            encoding="utf-8",
        )
        with mock.patch.object(win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            res = backoffice_watcher.poll_once(
                user_root=self.user_root,
                mock_eml_dir=custom_dir,
                state_db=self.state_db,
                dry_run=False,
                no_notify=False,
                on_auto_prepare=queued_ids.append,
            )
            self.assertEqual(len(queued_ids), 1)
            self.assertEqual(len(res["wakeups"]), 1)
            self.assertFalse(m_toast.called)
            ev = WatcherStateStore(self.state_db).recent_events(limit=1)[0]
            self.assertEqual(ev["wakeup_status"], "pending")

    def test_quote_pdf_endpoint_serves_inline_pdf_and_404(self) -> None:
        pdf_file = self.user_root / "runtime" / "prev_endpoint.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\n%test-pdf\n")
        db_path = self.user_root / "data" / "preventivi.sqlite"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db_path))
        con.execute(
            "CREATE TABLE preventivi (id INTEGER PRIMARY KEY, numero TEXT, stato TEXT, cliente_nome TEXT, cliente_email TEXT, email_message_id TEXT, oggetto_richiesta TEXT, totale REAL, imponibile REAL, iva_totale REAL, pdf_path TEXT, docx_path TEXT, eml_draft_path TEXT, triggers_json TEXT, updated_at TEXT)"
        )
        con.execute(
            "INSERT INTO preventivi VALUES (1, 'PREV-2026-0088', 'BOZZA', 'Cliente PDF', 'pdf@demo.it', '<pdf-88@demo.it>', 'Preventivo PDF', 122.0, 100.0, 22.0, ?, NULL, NULL, '[]', '2026-11-28T21:50:00')",
            (str(pdf_file),),
        )
        con.commit()
        con.close()

        store = WatcherStateStore(self.state_db)
        ev_id, _ = store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="pdf-ep-1",
            title="Preventivo PDF",
            action="notify_and_wakeup",
            rule_id="richiesta_preventivo",
            message_id="<pdf-88@demo.it>",
            sender="pdf@demo.it",
        )
        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(f"{base_url}api/quote-pdf?id={ev_id}", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "application/pdf")
                self.assertTrue(resp.read().startswith(b"%PDF-1.4"))

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{base_url}api/quote-pdf?id=999999", timeout=5)
            self.assertEqual(ctx.exception.code, 404)
        finally:
            srv.stop()

    def test_find_conversation_skips_unprocessed_ready_for_user_events(self) -> None:
        brain_dir = self.user_root / "fake_old_cli"
        conv_dir = brain_dir / "old-conv-1" / ".system_generated" / "logs"
        conv_dir.mkdir(parents=True)
        (conv_dir / "transcript.jsonl").write_text(
            json.dumps({"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": "c.bianchi@studiobianchi-demo.it Info e preventivo"}) + "\n",
            encoding="utf-8",
        )
        ev_unprocessed = {
            "id": 2,
            "sender": "c.bianchi@studiobianchi-demo.it",
            "wakeup_status": "ready_for_user",
            "created_at": "2026-11-28T22:00:00",
            "payload": {"ai_conv_id": "old-conv-1", "signal": {"subject": "Info e preventivo"}},
        }
        self.assertIsNone(live_bridge.find_conversation_for_event(ev_unprocessed, cli_brain_dir=brain_dir))

    def test_parse_transcript_live_marks_initial_report_and_followups(self) -> None:
        t_path = self.user_root / "runtime" / "transcript_initial.jsonl"
        t_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            json.dumps({"type": "USER_INPUT", "content": "Analizza l'evento watcher: source_path=x account=y"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "### 1. Specchietto\n`code`", "status": "DONE"}),
            json.dumps({"type": "USER_INPUT", "content": "Abbassa il prezzo di 50 euro"}),
            json.dumps({"type": "PLANNER_RESPONSE", "content": "Prezzo aggiornato in `PREV-2026-0001`.", "status": "DONE"}),
        ]
        t_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        parsed = live_bridge.parse_transcript_live(t_path)
        turns = parsed["turns"]
        self.assertEqual(len(turns), 4)
        self.assertTrue(turns[0]["is_system"])
        self.assertTrue(turns[1]["is_initial_report"])
        self.assertFalse(turns[2]["is_system"])
        self.assertFalse(turns[3]["is_initial_report"])

    def test_build_human_alerts_ignores_info_and_surfaces_real_issues(self) -> None:
        eml = self.user_root / "runtime" / "b.eml"
        eml.write_text("To: a@b.it\nSubject: Ok\n\nCiao\n", encoding="utf-8")
        pdf = self.user_root / "runtime" / "b.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        clean_quote = {
            "draft_email": {"to": "a@b.it", "subject": "Ok", "body": "Ciao"},
            "pdf_path": str(pdf),
            "triggers": [{"id": "TRIG-PREV-05", "severity": "INFO", "title": "Info", "detail": "Tutto ok"}],
        }
        self.assertEqual(live_bridge.build_human_alerts(clean_quote, {"wakeup_status": "triggered", "payload": {}}), [])

        issue_quote = {
            "draft_email": {"to": "a@b.it", "subject": "Ok", "body": "Ciao"},
            "pdf_path": str(pdf),
            "triggers": [
                {"id": "TRIG-PREV-02", "severity": "CRITICO", "title": "Insoluto", "detail": "TRIG-PREV-02: fattura scaduta `FT-1`"}
            ],
        }
        alerts = live_bridge.build_human_alerts(issue_quote, {"wakeup_status": "triggered", "payload": {}})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["severity"], "error")
        self.assertNotIn("TRIG-", alerts[0]["message"])
        self.assertNotIn("`", alerts[0]["message"])

    def test_tray_app_sidecar_options_and_cli_no_tray(self) -> None:
        tray = win_notify.WindowsTrayApp(
            icon_dir=self.user_root / "runtime" / "tray_icons",
            center_url="http://127.0.0.1:45678/",
            allow_exit=False,
        )
        self.assertFalse(tray.allow_exit)
        tray.stop()  # sicuro anche con _hwnd=None

        args = backoffice_watcher.build_parser().parse_args(["run", "--sidecar", "--no-tray", "--port", "45678"])
        self.assertTrue(args.sidecar)
        self.assertTrue(args.no_tray)
        self.assertEqual(args.port, 45678)

    def test_format_tool_label_hides_technical_jargon(self) -> None:
        lbl1 = live_bridge._format_tool_label({
            "name": "run_command",
            "args": {
                "toolSummary": "Pre-flight sidecar 3016",
                "CommandLine": "curl.exe -s http://127.0.0.1:3016/api/list-docs",
            },
        })
        self.assertNotIn("3016", lbl1)
        self.assertNotIn("sidecar", lbl1.lower())
        self.assertEqual(lbl1, "Verifica servizi documenti")

        lbl2 = live_bridge._format_tool_label({
            "name": "run_command",
            "args": {"toolSummary": "Aggiornamento sqlite json watcher.py"},
        })
        self.assertNotIn("sqlite", lbl2.lower())
        self.assertNotIn("json", lbl2.lower())

    def test_notifications_ui_event_action_endpoint(self) -> None:
        store = WatcherStateStore(self.state_db)
        ev_id, _ = store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="act-1",
            title="Preventivo Action Test",
            action="notify_and_wakeup",
            rule_id="richiesta_preventivo",
            sender="cliente@demo.it",
        )
        seen_calls = []

        def _fake_action(eid: int, act: str) -> dict:
            seen_calls.append((eid, act))
            return {"ok": True, "action": act, "message": "Fatto"}

        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
            on_deterministic_action=_fake_action,
        )
        base_url = srv.start()
        try:
            for act in ("save_draft", "send_email", "generate_docx"):
                req = urllib.request.Request(
                    f"{base_url}api/event-action",
                    data=json.dumps({"id": ev_id, "action": act}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(body["ok"])
            self.assertEqual(seen_calls, [(ev_id, "save_draft"), (ev_id, "send_email"), (ev_id, "generate_docx")])
        finally:
            srv.stop()

    def test_email_tool_success_key_compatibility(self) -> None:
        # Regressione: email_tool.create_draft/send_email restituiscono {"success": True}, non {"ok": True}
        src = Path(backoffice_watcher.__file__).read_text(encoding="utf-8")
        self.assertIn('imap_res.get("ok") or imap_res.get("success")', src)
        self.assertIn('send_res.get("ok") or send_res.get("success")', src)

    def test_tray_badge_zero_vs_nonzero_and_universal_ui_features(self) -> None:
        ico0 = win_notify.generate_badge_icon_ico(0, self.user_root / "runtime" / "ico0.ico")
        ico5 = win_notify.generate_badge_icon_ico(5, self.user_root / "runtime" / "ico5.ico")
        self.assertTrue(ico0.is_file() and ico0.stat().st_size > 100)
        self.assertTrue(ico5.is_file() and ico5.stat().st_size > 100)
        self.assertNotEqual(ico0.read_bytes(), ico5.read_bytes())

        browser = win_notify._find_chromium_app_browser()
        self.assertTrue(browser is None or Path(browser).is_file())

        import notifications_ui
        html = notifications_ui._HTML_PAGE
        self.assertIn('<link rel="icon" type="image/svg+xml"', html)
        # Conferma lettura/gestione esplicita (nessun auto-ack silenzioso al render)
        self.assertNotIn("autoMarkReadIfNeeded", html)
        self.assertIn("async function ackOne(", html)
        self.assertIn("source: 'manual'", html)
        self.assertIn("source: 'manual_all'", html)
        self.assertIn("Segna letta", html)
        self.assertIn("Segna gestito", html)
        self.assertIn("Chiarimenti richiesti", html)
        self.assertIn("Analizza con l'assistente", html)

    def test_mark_imap_seen_flags_numeric_uids_and_skips_mock_uids(self) -> None:
        calls = []

        class _FakeTransport:
            def store_flags(self, uid: str, folder: str, op: str, flags: list) -> None:
                calls.append((uid, folder, op, tuple(flags)))

        class _FakeEmailTool:
            def get_transport(self, acc: str):
                return acc, {}, _FakeTransport()

        fake = _FakeEmailTool()
        self.assertFalse(backoffice_watcher._mark_imap_seen(fake, "netsons_andrea", "mock-uid-1"))
        self.assertEqual(calls, [])
        self.assertTrue(backoffice_watcher._mark_imap_seen(fake, "netsons_andrea", "21885", folder="INBOX"))
        self.assertEqual(calls, [("21885", "INBOX", "+FLAGS", ("\\Seen",))])

    def test_three_category_spam_filter_and_triage_queue(self) -> None:
        from sensors.base import RawSignal

        cfg = rule_engine.load_watcher_rules(self.user_root / "config" / "watcher_rules.json")
        cfg["email"]["own_domains"] = ["andreasergon.com"]

        # Categoria 3: email esatta di spam/cold-outreach inglese verso il dominio proprio
        spam_sig = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="spam-izaan",
            title="A marketing question for andreasergon.com",
            sender="vision@nextgencatalyst.online",
            sender_name="Izaan",
            subject="A marketing question for andreasergon.com",
            body_snippet=(
                "Hi Team,\n\nWe work with businesses on Facebook and Instagram ads, Google Ads, and SEO. "
                "I wanted to ask if bringing in more website enquiries is important for andreasergon.com "
                "over the next few months. If so, would you be happy to talk briefly?\n\nBest regards,\nIzaan"
            ),
            in_rubrica=False,
        )
        ev_spam = rule_engine.evaluate_signal(spam_sig, cfg)
        self.assertEqual(ev_spam["category"], "spam_or_ignore")
        self.assertEqual(ev_spam["decision"], "discard")
        self.assertEqual(ev_spam["action"], "discard")

        # Categoria 2: email italiana legittima ma senza keyword esplicita di preventivo -> coda dubbi
        doubt_dir = self.user_root / "doubt_eml"
        doubt_dir.mkdir()
        (doubt_dir / "dubbia.eml").write_text(
            "From: luca@aziendalocale-demo.it\n"
            "To: info@andreasergon.com\n"
            "Subject: Informazioni collaborazione studio\n"
            "Message-ID: <doubt-001@aziendalocale-demo.it>\n\n"
            "Buongiorno, siamo uno studio di Trieste e vorremmo capire come lavorate sui documenti aziendali.\n",
            encoding="utf-8",
        )
        res = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=doubt_dir,
            state_db=self.state_db,
            dry_run=True,
            no_notify=True,
        )
        self.assertEqual(res["unread_total"], 0)
        self.assertEqual(res["results"][0]["category"], "doubtful")
        self.assertEqual(res["results"][0]["action"], "triage_queue")

        store = WatcherStateStore(self.state_db)
        self.assertEqual(store.triage_pending_count(), 1)
        pending = store.pending_triage_events()
        tid = int(pending[0]["id"])
        triage_res = store.apply_triage_decision([tid], [])
        self.assertEqual(triage_res["promoted"], [tid])
        self.assertEqual(store.triage_pending_count(), 0)
        self.assertEqual(store.unread_count(), 1)

        # Categoria 1: richiesta esplicita di preventivo
        prev_sig = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="prev-01",
            title="Preventivo",
            sender="cliente@pmi-demo.it",
            subject="Richiesta preventivo uffici",
            body_snippet="Buongiorno, vorremmo un preventivo per due postazioni.",
        )
        ev_prev = rule_engine.evaluate_signal(prev_sig, cfg)
        self.assertEqual(ev_prev["category"], "likely_request")
        self.assertEqual(ev_prev["action"], "notify_and_wakeup")

    def test_ui_dismiss_manual_reply_and_triage_settings_endpoints(self) -> None:
        store = WatcherStateStore(self.state_db)
        ev_id, _ = store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="ui-ext-1",
            title="Richiesta esterna",
            action="notify_only",
            rule_id="default",
            sender="esterno@demo.it",
        )
        manual_calls = []
        triage_calls = []
        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
            on_deterministic_action=lambda eid, act: {"ok": bool(store.dismiss_event(eid)), "action": act} if act == "dismiss" else {"ok": True},
            on_manual_reply=lambda eid, to, subj, body, mode: manual_calls.append((eid, to, subj, mode)) or {"ok": True, "mode": mode},
            on_run_triage=lambda: triage_calls.append(True) or {"ok": True, "checked": 0},
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(base_url, timeout=5) as r_html:
                html_txt = r_html.read().decode("utf-8")
                self.assertIn("Scarta", html_txt)
                self.assertIn("Rispondi manualmente", html_txt)
                self.assertIn("Impostazioni Back-Office", html_txt)
                self.assertNotIn("triageIntervalSelect", html_txt)
                self.assertNotIn("saveTriageSettings()", html_txt)
                self.assertNotIn("runTriageNow()", html_txt)

            # Retrocompatibilità payload flat + nuovo payload modulare annidato doubtful_triage
            for path, payload, expected_interval in (
                ("api/manual-reply", {"id": ev_id, "to": "esterno@demo.it", "subject": "Re: Ok", "body": "Salve", "mode": "draft"}, None),
                ("api/update-settings", {"enabled": True, "interval_minutes": 180}, 180),
                ("api/update-settings", {"doubtful_triage": {"enabled": True, "interval_minutes": 240}}, 240),
                ("api/run-triage", {}, None),
                ("api/event-action", {"id": ev_id, "action": "dismiss"}, None),
            ):
                req = urllib.request.Request(
                    f"{base_url}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(body["ok"])
                    if expected_interval is not None:
                        self.assertEqual(body["doubtful_triage"]["interval_minutes"], expected_interval)

            self.assertEqual(manual_calls, [(ev_id, "esterno@demo.it", "Re: Ok", "draft")])
            self.assertEqual(triage_calls, [True])
            self.assertEqual(store.unread_count(), 0)
            cfg = rule_engine.load_watcher_rules(self.user_root / "config" / "watcher_rules.json")
            self.assertEqual(cfg["doubtful_triage"]["interval_minutes"], 240)
        finally:
            srv.stop()

    def test_preventative_cascade_headers_tld_fastpath_and_online_filters(self) -> None:
        cfg = rule_engine.load_watcher_rules(self.user_root / "config" / "watcher_rules.json")

        # 1. Header server spam (Step A - Hard discard)
        for hdr_key, hdr_val, expected_reason in (
            ("X-Spam-Flag", "YES", "server-spam-flag"),
            ("X-Spam-Status", "Yes, score=6.2 required=5.0", "server-spam-status"),
            ("X-Spam-Level", "******", "server-spam-level"),
        ):
            sig = RawSignal(
                source="email",
                account="info@example.it",
                external_id=f"hdr:{hdr_key}",
                title="Offerta generica",
                sender="mittente@azienda-demo.it",
                subject="Offerta generica",
                body_snippet="Buongiorno, ecco la nostra proposta commerciale.",
                headers={hdr_key: hdr_val},
                in_rubrica=False,
            )
            ev = rule_engine.evaluate_signal(sig, cfg)
            self.assertEqual(ev["category"], "spam_or_ignore")
            self.assertEqual(ev["decision"], "discard")
            self.assertEqual(ev["reasons"], [expected_reason])

        # 2. Fast Path (Step B): richiesta preventivo con TLD sospetto bypassa Step C e Step D
        fast_sig = RawSignal(
            source="email",
            account="info@example.it",
            external_id="fast:1",
            title="Richiesta preventivo sito",
            sender="luca@bottega.online",
            subject="Richiesta preventivo urgente",
            body_snippet="Buongiorno, vorremmo un preventivo per il servizio.",
            headers={},
            in_rubrica=False,
        )
        with mock.patch("rule_engine.spam_filters.evaluate_online_spam_filters") as mock_online:
            ev_fast = rule_engine.evaluate_signal(fast_sig, cfg)
        self.assertEqual(ev_fast["category"], "likely_request")
        self.assertEqual(ev_fast["rule_id"], "richiesta_preventivo")
        mock_online.assert_not_called()

        # 3. Step C (Soft discard 0ms): ESP bulk header, Auth fail, TLD sospetto senza "preventivo"
        esp_sig = RawSignal(
            source="email",
            account="info@example.it",
            external_id="esp:1",
            title="Collaborazione veloce",
            sender="mario@azienda-demo.it",
            subject="Collaborazione veloce",
            body_snippet="Salve, potremmo sentirci settimana prossima.",
            headers={"Feedback-ID": "12345:campaign:esp"},
            in_rubrica=False,
        )
        ev_esp = rule_engine.evaluate_signal(esp_sig, cfg)
        self.assertEqual(ev_esp["category"], "spam_or_ignore")
        self.assertEqual(ev_esp["reasons"], ["esp-bulk-header:feedback-id"])

        auth_sig = RawSignal(
            source="email",
            account="info@example.it",
            external_id="auth:1",
            title="Aggiornamento conto",
            sender="avviso@finto-fornitore.it",
            subject="Aggiornamento coordinate",
            body_snippet="Gentile cliente, verifichi i dati in allegato.",
            headers={"Authentication-Results": "mx.server.it; spf=fail smtp.mailfrom=bad.it"},
            in_rubrica=False,
        )
        ev_auth = rule_engine.evaluate_signal(auth_sig, cfg)
        self.assertEqual(ev_auth["category"], "spam_or_ignore")
        self.assertEqual(ev_auth["reasons"], ["auth-failed-header"])

        tld_sig = RawSignal(
            source="email",
            account="info@example.it",
            external_id="tld:1",
            title="Proposta commerciale",
            sender="sales@growthlab.online",
            subject="Domanda veloce",
            body_snippet="Salve, vorrei chiederle se avete interesse a nuove collaborazioni.",
            headers={},
            in_rubrica=False,
        )
        ev_tld = rule_engine.evaluate_signal(tld_sig, cfg)
        self.assertEqual(ev_tld["category"], "spam_or_ignore")
        self.assertEqual(ev_tld["reasons"], ["suspicious-cold-tld:.online"])

        # 4. Step D (Online filters) con env disabilitante rimosso e chiamate di rete mockate
        os.environ.pop("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK", None)
        spam_filters._RDAP_AGE_CACHE.clear()
        try:
            doubt_sig = RawSignal(
                source="email",
                account="info@example.it",
                external_id="online:1",
                title="Richiesta informazioni corso",
                sender="paolo@impresa-sconosciuta.it",
                subject="Informazioni disponibilità",
                body_snippet="Buongiorno, desidero sapere gli orari disponibili la prossima settimana.",
                headers={},
                in_rubrica=False,
            )

            # 4a. Postmark score >= 4.5 scarta; score 1.2 passa a doubtful
            with mock.patch("spam_filters.check_spamhaus_dbl", return_value=(False, None, {})), \
                 mock.patch("spam_filters.check_rdap_domain_age", return_value=(False, None, {})), \
                 mock.patch("spam_filters.check_postmark_spamcheck", return_value=(True, "postmark-spamcheck:4.9>=4.5", {"score": 4.9})):
                ev_pm_spam = rule_engine.evaluate_signal(doubt_sig, cfg)
            self.assertEqual(ev_pm_spam["category"], "spam_or_ignore")
            self.assertEqual(ev_pm_spam["reasons"], ["postmark-spamcheck:4.9>=4.5"])

            with mock.patch("spam_filters.check_spamhaus_dbl", return_value=(False, None, {})), \
                 mock.patch("spam_filters.check_rdap_domain_age", return_value=(False, None, {})), \
                 mock.patch("spam_filters.check_postmark_spamcheck", return_value=(False, None, {"score": 1.2})):
                ev_pm_ok = rule_engine.evaluate_signal(doubt_sig, cfg)
            self.assertEqual(ev_pm_ok["category"], "doubtful")

            # 4b. RDAP dominio < 45gg scarta (mockando urlopen di rdap.org)
            recent_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 10 * 86400))
            rdap_resp = mock.MagicMock()
            rdap_resp.read.return_value = json.dumps(
                {"events": [{"eventAction": "registration", "eventDate": recent_iso}]}
            ).encode("utf-8")
            rdap_cm = mock.MagicMock()
            rdap_cm.__enter__.return_value = rdap_resp
            with mock.patch("spam_filters.check_spamhaus_dbl", return_value=(False, None, {})), \
                 mock.patch("spam_filters.urllib.request.urlopen", return_value=rdap_cm):
                ev_rdap = rule_engine.evaluate_signal(doubt_sig, cfg)
            self.assertEqual(ev_rdap["category"], "spam_or_ignore")
            self.assertTrue(ev_rdap["reasons"][0].startswith("rdap-young-domain:"))

            # 4c. Spamhaus DBL 127.0.1.2 scarta vs 127.255.255.254 fail-open
            with mock.patch("spam_filters._resolve_ipv4_with_timeout", return_value=(["127.0.1.2"], None)):
                is_dbl_spam, dbl_reason, _ = spam_filters.check_spamhaus_dbl("bad-domain.it")
            self.assertTrue(is_dbl_spam)
            self.assertEqual(dbl_reason, "spamhaus-dbl:127.0.1.2")

            with mock.patch("spam_filters._resolve_ipv4_with_timeout", return_value=(["127.255.255.254"], None)):
                is_dbl_rl, rl_reason, rl_meta = spam_filters.check_spamhaus_dbl("good-domain.it")
            self.assertFalse(is_dbl_rl)
            self.assertIsNone(rl_reason)
            self.assertEqual(rl_meta.get("rate_limited"), "127.255.255.254")
        finally:
            os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = "1"
            spam_filters._RDAP_AGE_CACHE.clear()

        # 5. Verifica estrazione completa header in email_sensor._parse_message_to_signal
        import email.message
        raw_msg_spam = email.message.EmailMessage()
        raw_msg_spam["From"] = "Mittente <spam@esempio-test.it>"
        raw_msg_spam["To"] = "info@andreasergon.com"
        raw_msg_spam["Subject"] = "Offerta generica"
        raw_msg_spam["X-Spam-Flag"] = "YES"
        raw_msg_spam["Feedback-ID"] = "campagna:999:esp"
        raw_msg_spam.add_header("Authentication-Results", "mx1.demo.it; dkim=pass")
        raw_msg_spam.add_header("Authentication-Results", "mx2.demo.it; spf=fail")
        raw_msg_spam.set_content("Salve, ecco una proposta.")
        parsed_sig = email_sensor._parse_message_to_signal(
            msg=raw_msg_spam,
            account="netsons_andrea",
            external_id="imap:1:99",
            uid="99",
            uidvalidity="1",
            source_path="",
            rubrica=[],
            replied_ids=set(),
        )
        self.assertEqual(parsed_sig.headers.get("X-Spam-Flag"), "YES")
        self.assertEqual(parsed_sig.headers.get("Feedback-ID"), "campagna:999:esp")
        self.assertEqual(parsed_sig.headers.get("To"), "info@andreasergon.com")
        self.assertIn("spf=fail", parsed_sig.headers.get("Authentication-Results", ""))
        self.assertIn("dkim=pass", parsed_sig.headers.get("Authentication-Results", ""))
        ev_parsed = rule_engine.evaluate_signal(parsed_sig, cfg)
        self.assertEqual(ev_parsed["category"], "spam_or_ignore")
        self.assertEqual(ev_parsed["reasons"], ["server-spam-flag"])

    def test_shared_kv_cursor_sync_prevents_baseline_swallow_on_fresh_remote_vm(self) -> None:
        fresh_db = self.user_root / "runtime" / "fresh_remote_watcher.sqlite"
        fresh_store = WatcherStateStore(fresh_db)
        self.assertIsNone(fresh_store.get_cursor("netsons_andrea", "INBOX"))

        eml_21893 = (
            b"From: Meta Caraibica <info@metacaraibica.it>\r\n"
            b"To: info@andreasergon.com\r\n"
            b"Subject: Richiesta preventivo postazione\r\n"
            b"Message-ID: <uid-21893@metacaraibica.it>\r\n\r\n"
            b"Buongiorno, vorremmo un preventivo per 2 postazioni.\r\n"
        )

        class _FakeWorkerTransport:
            mode = "worker"
            last_search_uidvalidity = "1393154630"

            def search(self, folder: str = "INBOX", query: str = "ALL", limit: int = 25):
                if folder == "INBOX" and "21893" in query:
                    return folder, [{"uid": "21893", "in_reply_to": ""}]
                return folder, []

            def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False):
                return folder, eml_21893, {}

        presence_payload = {
            "ok": True,
            "kv_configured": True,
            "active": False,
            "local_pc_active": False,
            "owner": "local_pc",
            "last_meta": {
                "email_account": "netsons_andrea",
                "email_folder": "INBOX",
                "email_uidvalidity": "1393154630",
                "email_last_uid": 21892,
            },
        }
        bridge_dir = self.user_root / "tg_bridge_state"
        with mock.patch("email_tool.bridge_presence_status", return_value=presence_payload), \
             mock.patch("email_tool.get_transport", return_value=("netsons_andrea", {"account": "netsons_andrea"}, _FakeWorkerTransport())), \
             mock.patch("telegram_users_manager.get_authorized_chat_ids", return_value=["743500749"]):
            res = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=fresh_db,
                remote_telegram=True,
                bridge_state_dir=bridge_dir,
                no_notify=True,
            )

        self.assertFalse(res.get("skipped_presence"))
        self.assertEqual(res["total_scanned"], 1)
        self.assertEqual(res["matched_or_notified"], 1)
        self.assertEqual(fresh_store.get_cursor("netsons_andrea", "INBOX"), ("1393154630", 21893))

        cfg = rule_engine.load_watcher_rules(self.user_root / "config" / "watcher_rules.json")
        meta = backoffice_watcher._collect_local_cursor_meta(fresh_store, cfg)
        self.assertEqual(meta["email_uidvalidity"], "1393154630")
        self.assertEqual(meta["email_last_uid"], 21893)

        # Non regredisce su UID inferiore o UIDVALIDITY diversa
        self.assertFalse(
            backoffice_watcher._sync_cursor_from_presence_payload(
                fresh_store,
                {"last_meta": {"email_account": "netsons_andrea", "email_folder": "INBOX", "email_uidvalidity": "1393154630", "email_last_uid": 21890}},
            )
        )
        self.assertFalse(
            backoffice_watcher._sync_cursor_from_presence_payload(
                fresh_store,
                {"last_meta": {"email_account": "netsons_andrea", "email_folder": "INBOX", "email_uidvalidity": "9999", "email_last_uid": 50000}},
            )
        )
        self.assertEqual(fresh_store.get_cursor("netsons_andrea", "INBOX"), ("1393154630", 21893))

    def test_settings_ui_redesign_and_open_settings_seq(self) -> None:
        store = WatcherStateStore(self.state_db)
        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
            dry_run=True,
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(base_url, timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
                # Modal Impostazioni snello con rimando a Impostazioni Back-Office (zero duplicati)
                self.assertIn('id="settingsDialog"', html_txt)
                self.assertIn('id="settingsBody"', html_txt)
                self.assertIn("Impostazioni Back-Office", html_txt)
                self.assertNotIn("SETTINGS_MODULES", html_txt)
                self.assertNotIn("renderSettingsGeneral", html_txt)
                self.assertNotIn("renderSettingsEmail", html_txt)
                self.assertNotIn("renderSettingsScadenziario", html_txt)
                self.assertNotIn("renderSettingsProactive", html_txt)
                # Controllo presenza PC/Telegram in topbar, tema locale, banner Keep e hook apertura impostazioni
                self.assertIn('id="presenceHandoffBtn"', html_txt)
                self.assertIn('data-theme-opt="system"', html_txt)
                self.assertIn("remoteBridgeBanner", html_txt)
                self.assertIn("open_settings_seq", html_txt)
                # Invarianti Zero-Tech
                self.assertNotIn(":3016", html_txt)
                self.assertNotIn("Copia prompt", html_txt)
                self.assertNotIn("Trigger attivi", html_txt)
                self.assertNotIn("Visualizza Bozza Email", html_txt)

            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st1 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(st1["open_settings_seq"], 0)
                self.assertIn("presence", st1)

            # Verifica endpoint handoff presenza usato dai pulsanti Questo PC / Telegram
            for paused_target in (True, False):
                req_handoff = urllib.request.Request(
                    f"{base_url}api/presence/handoff",
                    data=json.dumps({"paused": paused_target}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_handoff, timeout=5) as resp:
                    h_res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(h_res["ok"])
                    self.assertEqual(h_res["local_email_paused"], paused_target)

            seq = srv.request_open_settings()
            self.assertEqual(seq, 1)
            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st2 = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(st2["open_settings_seq"], 1)
                self.assertFalse(st2["presence"]["local_email_paused"])
        finally:
            srv.stop()

    def test_tray_menu_items_settings_and_presence_switch(self) -> None:
        paused_flag = [False]
        tray = win_notify.WindowsTrayApp(
            icon_dir=self.user_root / "runtime" / "tray",
            center_url="http://127.0.0.1:55514/",
            get_unread_count=lambda: 2,
            on_open_settings=lambda: None,
            get_presence_paused=lambda: paused_flag[0],
            on_toggle_presence=lambda p: None,
            allow_exit=False,
        )
        items_pc = tray.build_menu_items()
        ids_pc = [it.get("id") for it in items_pc if it.get("type") == "item"]
        labels_pc = {it["id"]: it["label"] for it in items_pc if it.get("type") == "item"}
        self.assertIn(tray.ID_OPEN_SETTINGS, ids_pc)
        self.assertIn(tray.ID_TOGGLE_PRESENCE, ids_pc)
        self.assertEqual(labels_pc[tray.ID_OPEN_SETTINGS], "Impostazioni...")
        self.assertIn("Passa a Telegram", labels_pc[tray.ID_TOGGLE_PRESENCE])
        self.assertNotIn("Telegram", tray._build_tooltip(2, presence_paused=False))

        paused_flag[0] = True
        items_tg = tray.build_menu_items()
        labels_tg = {it["id"]: it["label"] for it in items_tg if it.get("type") == "item"}
        self.assertIn("Riprendi su PC", labels_tg[tray.ID_TOGGLE_PRESENCE])
        self.assertIn("Telegram", tray._build_tooltip(0, presence_paused=True))

    def test_bidirectional_kv_cursor_sync_remote_to_local_prevents_duplicates_on_resume(self) -> None:
        remote_db = self.user_root / "runtime" / "remote_publish.sqlite"
        remote_store = WatcherStateStore(remote_db)
        remote_store.set_cursor("netsons_andrea", "INBOX", "1393154630", 21893)

        eml_21894 = (
            b"From: Meta Caraibica <info@metacaraibica.it>\r\n"
            b"To: info@andreasergon.com\r\n"
            b"Subject: Preventivo remoto 21894\r\n"
            b"Message-ID: <uid-21894@metacaraibica.it>\r\n\r\n"
            b"Vorremmo preventivo urgente.\r\n"
        )
        eml_21895 = (
            b"From: Meta Caraibica <info@metacaraibica.it>\r\n"
            b"To: info@andreasergon.com\r\n"
            b"Subject: Preventivo locale 21895\r\n"
            b"Message-ID: <uid-21895@metacaraibica.it>\r\n\r\n"
            b"Nuova richiesta dopo ripresa controllo PC.\r\n"
        )

        class _RemoteTransport:
            mode = "worker"
            last_search_uidvalidity = "1393154630"

            def search(self, folder: str = "INBOX", query: str = "ALL", limit: int = 25):
                if folder == "INBOX" and "21894" in query:
                    return folder, [{"uid": "21894", "in_reply_to": ""}]
                return folder, []

            def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False):
                return folder, eml_21894, {}

        rel_calls = []

        def _fake_release(owner: str = "local_pc", meta=None, timeout: int = 5):
            rel_calls.append((owner, dict(meta or {})))
            return {"ok": True, "kv_configured": True, "released": True, "owner": owner}

        with mock.patch("email_tool.bridge_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "local_pc_active": False, "last_meta": {}}), \
             mock.patch("email_tool.bridge_presence_release", side_effect=_fake_release), \
             mock.patch("email_tool.get_transport", return_value=("netsons_andrea", {"account": "netsons_andrea"}, _RemoteTransport())), \
             mock.patch("telegram_users_manager.get_authorized_chat_ids", return_value=["743500749"]):
            res_rem = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=remote_db,
                remote_telegram=True,
                bridge_state_dir=self.user_root / "tg_bridge_rem",
                no_notify=True,
            )

        self.assertEqual(res_rem["total_scanned"], 1)
        self.assertEqual(len(rel_calls), 1)
        self.assertEqual(rel_calls[0][0], "remote_vm")
        self.assertEqual(rel_calls[0][1]["email_last_uid"], 21894)

        # Ora il PC locale riparte da cursore vecchio 21892, ma riceve last_meta.email_last_uid=21894 da remote_vm
        local_db = self.user_root / "runtime" / "local_resume.sqlite"
        local_store = WatcherStateStore(local_db)
        local_store.set_cursor("netsons_andrea", "INBOX", "1393154630", 21892)

        local_queries = []

        class _LocalTransport:
            mode = "worker"
            last_search_uidvalidity = "1393154630"

            def search(self, folder: str = "INBOX", query: str = "ALL", limit: int = 25):
                if folder == "INBOX":
                    local_queries.append(query)
                    return folder, [{"uid": "21895", "in_reply_to": ""}]
                return folder, []

            def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False):
                return folder, eml_21895, {}

        remote_meta_status = {
            "ok": True,
            "kv_configured": True,
            "active": False,
            "local_pc_active": False,
            "owner": "remote_vm",
            "last_meta": rel_calls[0][1],
        }
        with mock.patch("email_tool.bridge_presence_status", return_value=remote_meta_status) as m_st, \
             mock.patch("email_tool.get_transport", return_value=("netsons_andrea", {"account": "netsons_andrea"}, _LocalTransport())):
            res_loc = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=local_db,
                remote_telegram=False,
                no_notify=True,
            )

        m_st.assert_called_once_with(owner="remote_vm")
        self.assertIn("UID 21895:*", local_queries)
        self.assertNotIn("UID 21893:*", local_queries)
        self.assertEqual(res_loc["total_scanned"], 1)
        self.assertEqual(res_loc["results"][0]["external_id"], "imap:1393154630:21895")
        self.assertEqual(local_store.get_cursor("netsons_andrea", "INBOX"), ("1393154630", 21895))

    def test_custom_rules_separate_file_and_settings_isolation(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        custom_path = rule_engine.get_custom_rules_path(rules_path)
        self.assertFalse(custom_path.exists())

        res = rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="esami_sangue",
            name="Risultati Esami del Sangue",
            any_keywords=["referto", "esami del sangue"],
            mode="one_shot",
            action="notify_only",
            user_intent="Avvisami appena arrivano gli esami del sangue",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["storage"], "custom")
        self.assertTrue(custom_path.is_file())

        # watcher_rules.json NON deve contenere la regola custom
        raw_sys = json.loads(rules_path.read_text(encoding="utf-8"))
        sys_ids = [r.get("id") for r in (raw_sys.get("rules") or [])]
        self.assertNotIn("esami_sangue", sys_ids)

        # load_watcher_rules fonde automaticamente system + custom
        merged = rule_engine.load_watcher_rules(rules_path)
        by_id = {r["id"]: r for r in merged["rules"]}
        self.assertIn("esami_sangue", by_id)
        self.assertEqual(by_id["esami_sangue"]["origin"], "custom")
        self.assertEqual(by_id["esami_sangue"]["mode"], "one_shot")
        self.assertTrue(by_id["esami_sangue"]["bypass_automated_filters"])

        # Aggiornare impostazioni sistema NON deve far filtrare le regole custom in watcher_rules.json
        rule_engine.update_watcher_settings(rules_path, {"poll_interval_seconds": 180})
        rule_engine.update_presence_settings(rules_path, local_email_paused=True)
        raw_sys_after = json.loads(rules_path.read_text(encoding="utf-8"))
        self.assertNotIn("esami_sangue", [r.get("id") for r in (raw_sys_after.get("rules") or [])])

    def test_custom_rule_bypass_automated_noreply_and_exclude_keywords(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="esami_sangue",
            name="Risultati Esami del Sangue",
            any_keywords=["referto", "esami del sangue", "synlab"],
            exclude_keywords=["newsletter", "promozione"],
            mode="one_shot",
            action="notify_only",
        )
        cfg = rule_engine.load_watcher_rules(rules_path)

        # 1) Email da noreply@ con Auto-Submitted e List-Unsubscribe -> DEVE matchare la regola custom
        sig_lab = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="lab-1",
            title="Synlab: Il tuo referto è pronto",
            sender="noreply@synlab.it",
            sender_name="Synlab Italia",
            subject="Il tuo referto è pronto per il ritiro",
            body_snippet="Gentile paziente, il referto degli esami del sangue è disponibile.",
            headers={"Auto-Submitted": "auto-generated", "List-Unsubscribe": "<mailto:unsub@synlab.it>"},
        )
        ev_lab = rule_engine.evaluate_signal(sig_lab, cfg)
        self.assertEqual(ev_lab["decision"], "matched")
        self.assertEqual(ev_lab["rule_id"], "esami_sangue")
        self.assertEqual(ev_lab["rule_origin"], "custom")
        self.assertTrue(any(r.startswith("bypass_automated:") for r in ev_lab["reasons"]))

        # 2) Email promozionale da noreply@ con keyword esclusa -> DEVE essere scartata
        sig_promo = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="lab-promo",
            title="Synlab Newsletter: Promozione",
            sender="noreply@synlab.it",
            sender_name="Synlab",
            subject="Promozione checkup e referto veloce",
            body_snippet="Iscriviti alla newsletter per sconti.",
            headers={"Auto-Submitted": "auto-generated"},
        )
        ev_promo = rule_engine.evaluate_signal(sig_promo, cfg)
        self.assertEqual(ev_promo["decision"], "discard")

        # 3) Newsletter generica da noreply@ non correlata -> scartata normalmente a Step A
        sig_news = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="news-1",
            title="Offerte estate",
            sender="noreply@shop.it",
            subject="Super saldi",
            body_snippet="Scopri le offerte",
            headers={"List-Unsubscribe": "<https://shop.it/unsub>"},
        )
        ev_news = rule_engine.evaluate_signal(sig_news, cfg)
        self.assertEqual(ev_news["decision"], "discard")

    def test_custom_rule_all_keywords_groups_attachment_keywords_and_expiry(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="ispezione_sicurezza",
            name="Esito Ispezione Sicurezza",
            all_keywords=["ispezione|verifica", "sicurezza|antincendio"],
            attachment_keywords=["verbale", "rapporto"],
            mode="recurring",
            action="notify_only",
        )
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="regola_scaduta",
            name="Regola Scaduta",
            any_keywords=["scaduta"],
            expires_at="2020-01-01",
            mode="one_shot",
        )
        cfg = rule_engine.load_watcher_rules(rules_path)

        sig_ok = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="isp-1",
            title="Verifica antincendio",
            sender="tecnico@ente.it",
            subject="Esito verifica antincendio sede",
            body_snippet="In allegato il documento.",
            attachments=[{"filename": "Verbale_2026.pdf", "content_type": "application/pdf"}],
        )
        ev_ok = rule_engine.evaluate_signal(sig_ok, cfg)
        self.assertEqual(ev_ok["decision"], "matched")
        self.assertEqual(ev_ok["rule_id"], "ispezione_sicurezza")

        # Manca allegato coerente -> non matcha ispezione_sicurezza
        sig_no_att = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="isp-2",
            title="Verifica antincendio",
            sender="tecnico@ente.it",
            subject="Esito verifica antincendio sede",
            body_snippet="Seguirà allegato.",
            attachments=[],
        )
        ev_no_att = rule_engine.evaluate_signal(sig_no_att, cfg)
        self.assertNotEqual(ev_no_att["rule_id"], "ispezione_sicurezza")

        # Regola scaduta -> non deve matchare
        sig_exp = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="exp-1",
            title="Test scaduta",
            sender="mario@test.it",
            subject="Comunicazione scaduta",
            body_snippet="Test regola scaduta",
        )
        ev_exp = rule_engine.evaluate_signal(sig_exp, cfg)
        self.assertNotEqual(ev_exp["rule_id"], "regola_scaduta")

    def test_custom_rule_one_shot_auto_delete_and_dry_run_safety(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="esami_sangue",
            name="Risultati Esami del Sangue",
            any_keywords=["referto", "esami del sangue"],
            mode="one_shot",
            action="notify_only",
            notification_title="Risultati Esami del Sangue arrivati",
        )

        eml_dir = self.user_root / "lab_eml"
        eml_dir.mkdir()
        (eml_dir / "01_referto.eml").write_text(
            "From: Laboratorio Analisi <noreply@synlab.it>\n"
            "To: info@andreasergon.com\n"
            "Subject: Referto esami del sangue disponibile\n"
            "Auto-Submitted: auto-generated\n"
            "Message-ID: <referto-001@synlab.it>\n\n"
            "Il Suo referto degli esami del sangue è pronto.\n",
            encoding="utf-8",
        )

        # 1) dry_run=True NON deve eliminare la regola one_shot
        db_dry = self.user_root / "runtime" / "dry_oneshot.sqlite"
        res_dry = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=eml_dir,
            state_db=db_dry,
            dry_run=True,
            no_notify=True,
        )
        self.assertEqual(res_dry["results"][0]["rule_id"], "esami_sangue")
        self.assertFalse(res_dry["results"][0]["one_shot_consumed"])
        self.assertEqual(len(rule_engine.list_active_custom_rules(rules_path)), 1)

        # 2) Poll reale (dry_run=False) -> notifica Toast personalizzata e auto-elimina la regola
        db_real = self.user_root / "runtime" / "real_oneshot.sqlite"
        with mock.patch.object(win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            res_real = backoffice_watcher.poll_once(
                user_root=self.user_root,
                mock_eml_dir=eml_dir,
                state_db=db_real,
                dry_run=False,
                no_notify=False,
            )
            self.assertEqual(res_real["results"][0]["rule_id"], "esami_sangue")
            self.assertTrue(res_real["results"][0]["one_shot_consumed"])
            self.assertTrue(m_toast.called)
            tk = m_toast.call_args.kwargs
            self.assertEqual(tk["title"], "Risultati Esami del Sangue arrivati")
            self.assertIn("una tantum", str(tk.get("body2") or "").lower())

        # Regola rimossa da watcher_custom_rules.json
        self.assertEqual(len(rule_engine.list_active_custom_rules(rules_path)), 0)

    def test_ai_triage_match_custom_rule_and_one_shot_consume(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="esami_sangue",
            name="Risultati Esami del Sangue",
            any_keywords=["esami del sangue", "referto"],
            mode="one_shot",
            action="notify_only",
            user_intent="Avvisami quando arrivano i risultati degli esami del sangue",
            notification_title="Esami del Sangue arrivati",
        )
        store = WatcherStateStore(self.state_db)
        ev_id, _ = store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="triage-lab-1",
            title="Centro Medico Verdi: Documento pronto",
            action="triage_queue",
            rule_id="doubtful_triage",
            sender="segreteria@centromedicoverdi.it",
            status="triage",
            wakeup_status="triage_pending",
            payload={"signal": {"sender_name": "Centro Medico Verdi", "subject": "Documento sanitario pronto", "body_snippet": "Accedi al portale."}},
        )

        # Prompt triage include l'avviso custom attivo
        triage_ctx = backoffice_watcher._format_custom_rules_for_triage(self.user_root)
        self.assertIn("esami_sangue", triage_ctx)
        self.assertIn("esami del sangue", triage_ctx)

        # CLI apply-triage --match-rule promuove come notify_only e consuma la one_shot
        rc = backoffice_watcher.main([
            "--user-root", str(self.user_root),
            "apply-triage",
            "--state-db", str(self.state_db),
            "--match-rule", f"{ev_id}:esami_sangue",
            "--json",
        ])
        self.assertEqual(rc, 0)
        ev_after = next(e for e in store.recent_events(limit=10) if int(e["id"]) == ev_id)
        self.assertEqual(ev_after["action"], "notify_only")
        self.assertEqual(ev_after["rule_id"], "esami_sangue")
        self.assertEqual(ev_after["status"], "unread")
        self.assertTrue(ev_after["payload"].get("matched_via_ai_triage"))
        self.assertTrue(ev_after["payload"].get("one_shot_consumed"))
        self.assertEqual(len(rule_engine.list_active_custom_rules(rules_path)), 0)

    def test_remote_telegram_notify_only_custom_rule(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="esami_sangue",
            name="Risultati Esami del Sangue",
            any_keywords=["referto", "esami del sangue"],
            mode="one_shot",
            action="notify_only",
            notification_title="Risultati Esami del Sangue",
        )
        eml_dir = self.user_root / "rem_lab_eml"
        eml_dir.mkdir()
        (eml_dir / "referto.eml").write_text(
            "From: Synlab <noreply@synlab.it>\n"
            "To: info@andreasergon.com\n"
            "Subject: Referto esami del sangue\n"
            "Message-ID: <rem-ref-01@synlab.it>\n\n"
            "Il tuo referto è pronto.\n",
            encoding="utf-8",
        )
        bridge_dir = self.user_root / "tg_bridge_custom"
        with mock.patch("telegram_users_manager.get_authorized_chat_ids", return_value=["743500749"]):
            res = backoffice_watcher.poll_once(
                user_root=self.user_root,
                mock_eml_dir=eml_dir,
                state_db=self.user_root / "runtime" / "rem_custom.sqlite",
                dry_run=False,
                remote_telegram=True,
                bridge_state_dir=bridge_dir,
                ignore_presence=True,
            )
        self.assertEqual(res["matched_or_notified"], 1)
        self.assertEqual(len(res["wakeups"]), 1)
        pending_files = list((bridge_dir / "data" / "events_pending").glob("proactive_email_*.json"))
        self.assertEqual(len(pending_files), 1)
        ev_json = json.loads(pending_files[0].read_text(encoding="utf-8"))
        self.assertEqual(ev_json["action"], "notify_only")
        self.assertEqual(ev_json["rule_id"], "esami_sangue")
        self.assertTrue(ev_json["one_shot_consumed"])
        self.assertIn("NON avviare procedura preventivi", ev_json["prompt"])

    def test_ui_delete_rule_endpoint(self) -> None:
        rules_path = self.user_root / "config" / "watcher_rules.json"
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="temp_alert",
            name="Avviso Temporaneo",
            any_keywords=["pacco", "spedizione"],
            mode="one_shot",
        )
        store = WatcherStateStore(self.state_db)
        srv = NotificationsUIServer(store=store, rules_path=rules_path, user_root=self.user_root, dry_run=True)
        base_url = srv.start()
        try:
            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st1 = json.loads(resp.read().decode("utf-8"))
                self.assertIn("temp_alert", [r["id"] for r in st1["rules"]])

            req = urllib.request.Request(
                f"{base_url}api/delete-rule",
                data=json.dumps({"rule_id": "temp_alert"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                del_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(del_res["ok"])
                self.assertTrue(del_res["removed"])

            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st2 = json.loads(resp.read().decode("utf-8"))
                self.assertNotIn("temp_alert", [r["id"] for r in st2["rules"]])
        finally:
            srv.stop()

    def test_automated_esign_and_multilingual_noreply_discard_with_custom_bypass(self) -> None:
        from sensors.base import RawSignal

        rules_path = self.user_root / "config" / "watcher_rules.json"
        cfg = rule_engine.load_watcher_rules(rules_path)

        betrsign_sig = RawSignal(
            source="email",
            account="netsons_andrea",
            external_id="betrsign-1",
            title="Bisturmed via BetrSign: Vprasalnik",
            sender="service@betrsign.com",
            sender_name="Bisturmed d.o.o. preko BetrSign",
            subject="Sergon ANDREA Vprasalnik",
            body_snippet="To je samodejno sporočilo, zato prosimo, da nanj ne odgovarjate.",
        )
        ev1 = rule_engine.evaluate_signal(betrsign_sig, cfg)
        self.assertEqual(ev1["decision"], "discard")
        self.assertEqual(ev1["action"], "discard")

        # Regola custom con bypass_automated_filters=True continua a intercettarla se richiesta dall'utente
        rule_engine.add_or_update_user_rule(
            rules_path=rules_path,
            rule_id="firma_bisturmed",
            name="Avviso BetrSign",
            any_keywords=["vprasalnik", "bisturmed"],
            mode="one_shot",
            action="notify_only",
        )
        cfg2 = rule_engine.load_watcher_rules(rules_path)
        ev2 = rule_engine.evaluate_signal(betrsign_sig, cfg2)
        self.assertEqual(ev2["decision"], "matched")
        self.assertEqual(ev2["rule_id"], "firma_bisturmed")

    def test_triage_grouping_merges_related_emails_into_single_cumulative_event(self) -> None:
        store = WatcherStateStore(self.state_db)
        e1, _ = store.record_event(
            source="email", account="netsons_andrea", external_id="grp-1",
            title="Studio Rossi: Richiesta sito", action="triage_queue", rule_id="doubtful_triage",
            sender="mario@studiorossi.it", status="triage", wakeup_status="triage_pending",
            payload={"signal": {"sender": "mario@studiorossi.it", "sender_name": "Mario Rossi", "subject": "Richiesta sito web", "body_snippet": "Vorremmo un sito aziendale."}},
        )
        e2, _ = store.record_event(
            source="email", account="netsons_andrea", external_id="grp-2",
            title="Anna Rossi: Allegati sito", action="triage_queue", rule_id="doubtful_triage",
            sender="anna@studiorossi.it", status="triage", wakeup_status="triage_pending",
            payload={"signal": {"sender": "anna@studiorossi.it", "sender_name": "Anna Rossi", "subject": "Specifiche tecniche sito", "body_snippet": "Invio il brief."}},
        )
        e3, _ = store.record_event(
            source="email", account="netsons_andrea", external_id="grp-3",
            title="Clinica: Referto", action="triage_queue", rule_id="doubtful_triage",
            sender="clinica@ospedale.si", status="triage", wakeup_status="triage_pending",
            payload={"signal": {"sender": "clinica@ospedale.si", "sender_name": "Clinica", "subject": "Artroscopia", "body_snippet": "Invio referto."}},
        )
        rc = backoffice_watcher.main([
            "--user-root", str(self.user_root),
            "apply-triage",
            "--state-db", str(self.state_db),
            "--group", f"{e1}+{e2}",
            "--discard", str(e3),
            "--json",
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(store.unread_count(), 1)
        ev1 = store.get_event(e1)
        ev2 = store.get_event(e2)
        ev3 = store.get_event(e3)
        self.assertEqual(ev1["action"], "notify_and_wakeup")
        self.assertEqual(len(ev1["payload"].get("related_events") or []), 1)
        self.assertIn("UNA SOLA bozza di risposta cumulativa", ev1["payload"].get("prompt") or "")
        self.assertEqual(ev2["action"], "merged")
        self.assertEqual(ev2["status"], "read")
        self.assertEqual(ev2["payload"].get("merged_into_event_id"), e1)
        self.assertEqual(ev3["action"], "discard")

    def test_poll_once_fastpath_coalesces_correlated_emails_but_keeps_distinct_clients(self) -> None:
        eml_dir = self.user_root / "coalesce_eml"
        eml_dir.mkdir()
        (eml_dir / "01_a.eml").write_text(
            "From: Cliente Alfa <alfa@alpha-co.it>\nTo: info@andreasergon.com\n"
            "Subject: Richiesta preventivo portale\nMessage-ID: <alfa-1@alpha-co.it>\n\n"
            "Vorremmo un preventivo per il portale.\n",
            encoding="utf-8",
        )
        (eml_dir / "02_a2.eml").write_text(
            "From: Cliente Alfa <alfa@alpha-co.it>\nTo: info@andreasergon.com\n"
            "Subject: Re: Richiesta preventivo portale\nMessage-ID: <alfa-2@alpha-co.it>\n"
            "In-Reply-To: <alfa-1@alpha-co.it>\n\n"
            "Aggiungo anche il modulo preventivi.\n",
            encoding="utf-8",
        )
        (eml_dir / "03_b.eml").write_text(
            "From: Cliente Beta <beta@beta-srl.it>\nTo: info@andreasergon.com\n"
            "Subject: Preventivo corso salsa\nMessage-ID: <beta-1@beta-srl.it>\n\n"
            "Quanto costa un corso privato?\n",
            encoding="utf-8",
        )
        queued: list[int] = []
        res = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=eml_dir,
            state_db=self.state_db,
            dry_run=False,
            no_notify=True,
            on_auto_prepare=lambda eid: queued.append(eid),
        )
        self.assertEqual(len(queued), 2)
        self.assertEqual(res["unread_total"], 2)
        store = WatcherStateStore(self.state_db)
        prim_alfa = store.get_event(queued[0])
        self.assertEqual(len(prim_alfa["payload"].get("related_events") or []), 1)

    def test_live_bridge_final_report_mentioning_subagent_is_not_stuck_working(self) -> None:
        t_path = self.user_root / "runtime" / "transcript_ev87.jsonl"
        t_path.parent.mkdir(parents=True, exist_ok=True)
        records = [
            {"type": "USER_INPUT", "content": "[Richiesta #87] Elabora email"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Executor"}}], "status": "DONE"},
            {"type": "SYSTEM_MESSAGE", "content": "[Message] sender=abc content=Fatto"},
            {
                "type": "PLANNER_RESPONSE",
                "content": (
                    "La **Richiesta #87** (`uid=21953`, account `netsons_andrea`) è stata elaborata dal subagente esecutivo "
                    "senza effettuare alcun invio.\n\n### 1. Classificazione e Skill Applicata\n- Bozza sicura salvata."
                ),
                "status": "DONE",
            },
        ]
        t_path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
        parsed = live_bridge.parse_transcript_live(t_path)
        self.assertEqual(parsed["phase"], "waiting_user")
        self.assertFalse(live_bridge._is_interim_delegation_reply(parsed["last_reply"]))

    def test_ui_consumes_unread_on_read_even_when_working_and_hides_merged(self) -> None:
        from notifications_ui import _HTML_PAGE

        idx_fn = _HTML_PAGE.index("function scheduleAutoAckIfViewed(ev)")
        fn_body = _HTML_PAGE[idx_fn:idx_fn + 900]
        self.assertNotIn("st.working", fn_body)
        self.assertIn("ackEventSilent(selectedId, 'click_view')", _HTML_PAGE)
        self.assertIn("e.action !== 'merged'", _HTML_PAGE)

    def test_triage_criteria_is_general_default_deny_without_incident_overfitting(self) -> None:
        c_on = backoffice_watcher._build_triage_criteria_block(True)
        c_off = backoffice_watcher._build_triage_criteria_block(False)
        for txt in (c_on, c_off):
            low = txt.lower()
            self.assertIn("default-deny", low)
            self.assertIn("--match-rule", txt)
            self.assertIn("--discard", txt)
            self.assertIn("--group", txt)
            for forbidden in ("chirurg", "betrsign", "samodejno", "referti", "artroscopia"):
                self.assertNotIn(forbidden, low)
        self.assertIn("Utente = Fornitore", c_on)
        self.assertIn("VUOTI", c_off)

        # Verifica copertura multilingua deterministica Step A2
        for sample in (
            "Questo è un messaggio automatico, si prega di non rispondere.",
            "This is an automated message, please do not reply.",
            "Dies ist eine automatische Nachricht, bitte antworten Sie nicht.",
            "Ceci est un message automatique, merci de ne pas répondre.",
            "Este es un mensaje automático, no responda a este correo.",
        ):
            self.assertIsNotNone(rule_engine._AUTOMATED_NOREPLY_BODY_RE.search(sample))

    def test_clean_antigravity_gui_env_strips_node_vars(self) -> None:
        raw = {
            "PATH": r"C:\Windows\System32",
            "ELECTRON_RUN_AS_NODE": "1",
            "Electron_Run_As_Node": "1",
            "NODE_OPTIONS": "--import=foo",
            "NODE_CHANNEL_FD": "3",
            "NODE_CHANNEL_SERIALIZATION_MODE": "json",
            "KEEP_ME": "ok",
        }
        cleaned = win_notify._clean_antigravity_gui_env(raw)
        self.assertEqual(cleaned, {"PATH": r"C:\Windows\System32", "KEEP_ME": "ok"})

    def test_launch_or_focus_antigravity_strips_electron_run_as_node_and_restores_tray(self) -> None:
        fake_exe = r"C:\Fake\Antigravity.exe"
        captured_calls = []

        def _fake_popen(cmd, **kwargs):
            captured_calls.append((cmd, kwargs))
            return mock.MagicMock()

        with mock.patch.dict(os.environ, {"ELECTRON_RUN_AS_NODE": "1", "NODE_OPTIONS": "--loader=x"}, clear=False), \
             mock.patch.object(win_notify, "focus_antigravity_window", return_value={"ok": False, "focused": False}), \
             mock.patch.object(win_notify, "find_antigravity_exe", return_value=fake_exe), \
             mock.patch.object(win_notify, "is_antigravity_process_running", return_value=True), \
             mock.patch.object(win_notify.subprocess, "Popen", side_effect=_fake_popen):
            res = win_notify.launch_or_focus_antigravity()

        self.assertTrue(res["ok"])
        self.assertEqual(res["action"], "restored")
        self.assertTrue(res["focused"])
        self.assertEqual(len(captured_calls), 1)
        cmd, kwargs = captured_calls[0]
        self.assertEqual(cmd, [fake_exe])
        self.assertNotIn("ELECTRON_RUN_AS_NODE", kwargs["env"])
        self.assertNotIn("NODE_OPTIONS", kwargs["env"])
        no_win = getattr(win_notify.subprocess, "CREATE_NO_WINDOW", 0x08000000)
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"] & no_win, 0)

        captured_calls.clear()
        with mock.patch.dict(os.environ, {"ELECTRON_RUN_AS_NODE": "1"}, clear=False), \
             mock.patch.object(win_notify, "focus_antigravity_window", return_value={"ok": False, "focused": False}), \
             mock.patch.object(win_notify, "find_antigravity_exe", return_value=fake_exe), \
             mock.patch.object(win_notify, "is_antigravity_process_running", return_value=False), \
             mock.patch.object(win_notify.subprocess, "Popen", side_effect=_fake_popen):
            res2 = win_notify.launch_or_focus_antigravity()

        self.assertTrue(res2["ok"])
        self.assertEqual(res2["action"], "launched")
        self.assertTrue(res2["focused"])
        self.assertEqual(len(captured_calls), 1)

    def test_ensure_antigravity_running_background_respects_tray_process(self) -> None:
        fake_exe = r"C:\Fake\Antigravity.exe"
        with mock.patch.object(win_notify, "find_antigravity_window", return_value=None), \
             mock.patch.object(win_notify, "is_antigravity_process_running", return_value=True), \
             mock.patch.object(win_notify.subprocess, "Popen") as mock_popen:
            res = win_notify.ensure_antigravity_running_background()
        self.assertTrue(res["ok"])
        self.assertEqual(res["action"], "already_running")
        mock_popen.assert_not_called()

        captured = {}

        def _fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return mock.MagicMock()

        with mock.patch.dict(os.environ, {"ELECTRON_RUN_AS_NODE": "1"}, clear=False), \
             mock.patch.object(win_notify, "find_antigravity_window", return_value=None), \
             mock.patch.object(win_notify, "is_antigravity_process_running", return_value=False), \
             mock.patch.object(win_notify, "find_antigravity_exe", return_value=fake_exe), \
             mock.patch.object(win_notify.subprocess, "Popen", side_effect=_fake_popen):
            res2 = win_notify.ensure_antigravity_running_background()
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["action"], "launched_background")
        self.assertEqual(captured["cmd"], [fake_exe])
        self.assertNotIn("ELECTRON_RUN_AS_NODE", captured["kwargs"]["env"])

    def test_resolve_primary_backoffice_project_excludes_watcher(self) -> None:
        base_dir = Path(self.tmp_dir.name)
        eng_dir = base_dir / "engine"
        usr_dir = base_dir / "user"
        pdir = base_dir / "projects"
        eng_dir.mkdir(parents=True, exist_ok=True)
        usr_dir.mkdir(parents=True, exist_ok=True)
        pdir.mkdir(parents=True, exist_ok=True)

        eng_uri = wakeup_adapter._path_to_antigravity_folder_uri(eng_dir)
        usr_uri = wakeup_adapter._path_to_antigravity_folder_uri(usr_dir)

        # Watcher sidecar project
        (pdir / "watcher-id.json").write_text(
            json.dumps({
                "id": "watcher-id",
                "name": "Centro Notifiche Back-Office",
                "sidecar": {"sidecarId": "backoffice-suite/backoffice_watcher"},
                "projectResources": {"resources": [{"folderUri": eng_uri}, {"folderUri": usr_uri}]},
            }),
            encoding="utf-8",
        )
        # Main Back-Office project with a stale non-watcher sidecar field + real resources
        (pdir / "main-id.json").write_text(
            json.dumps({
                "id": "main-id",
                "name": "Back-Office agents suite",
                "sidecar": {"sidecarId": "test_event_trigger"},
                "projectResources": {"resources": [{"gitFolder": {"folderUri": eng_uri}}, {"folderUri": usr_uri}]},
            }),
            encoding="utf-8",
        )
        # Utility sidecar with no resources
        (pdir / "util-id.json").write_text(
            json.dumps({
                "id": "util-id",
                "name": "docx_preview",
                "sidecar": {"sidecarId": "backoffice-suite/docx_preview"},
            }),
            encoding="utf-8",
        )

        # Preferred pointing to watcher is ignored -> auto-discovers main-id
        pid, pname = wakeup_adapter.resolve_primary_backoffice_project(
            user_root=usr_dir,
            engine_root=eng_dir,
            preferred_project="watcher-id",
            projects_dir=pdir,
        )
        self.assertEqual((pid, pname), ("main-id", "Back-Office agents suite"))

        # Preferred pointing to main-id is respected
        pid2, pname2 = wakeup_adapter.resolve_primary_backoffice_project(
            user_root=usr_dir,
            engine_root=eng_dir,
            preferred_project="main-id",
            projects_dir=pdir,
        )
        self.assertEqual((pid2, pname2), ("main-id", "Back-Office agents suite"))

        # Empty preferred auto-discovers main-id
        pid3, pname3 = wakeup_adapter.resolve_primary_backoffice_project(
            user_root=usr_dir,
            engine_root=eng_dir,
            preferred_project="",
            projects_dir=pdir,
        )
        self.assertEqual((pid3, pname3), ("main-id", "Back-Office agents suite"))

    def test_notifications_ui_inline_js_syntax_valid(self) -> None:
        import re as _re
        import notifications_ui as _nui

        html_page = _nui._HTML_PAGE
        scripts = _re.findall(r"<script[^>]*>(.*?)</script>", html_page, _re.S)
        self.assertGreaterEqual(len(scripts), 1)
        if shutil.which("node"):
            for idx, script in enumerate(scripts):
                proc = subprocess.run(
                    ["node", "--check"],
                    input=script,
                    text=True,
                    capture_output=True,
                    encoding="utf-8",
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, f"Script #{idx} JS syntax error: {proc.stderr}")
        self.assertEqual(html_page.count("return renderAgyLoginGateDetail(ev);"), 1)
        self.assertEqual(html_page.count("OBBLIGATORIO · Login richiesto"), 1)


if __name__ == "__main__":
    unittest.main()
