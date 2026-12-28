#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test HTTP end-to-end per la vista Zero-Tech 'Memoria & Pratiche Aperte' in notifications_ui.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(WATCHER_DIR), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import memory_manager  # noqa: E402
import notifications_ui  # noqa: E402
import todo_manager  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402


def _http_get_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _http_get_json(url: str) -> dict:
    return json.loads(_http_get_text(url))


def _http_post_json(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


class TestMemoryUI(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.user_root = Path(self._td.name) / "user_repo"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "data").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)

        self.rules_path = self.user_root / "config" / "watcher_rules.json"
        (self.user_root / "config" / "todo_config.json").write_text(
            json.dumps({"provider": "markdown_sync"}),
            encoding="utf-8",
        )
        self.rules_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "wakeup": {
                        "preferred_backend": "agentapi",
                        "model": "flash",
                        "project": "bdefd519-a715-4af8-a4dd-80dd5ecb0750",
                    },
                    "rules": [],
                }
            ),
            encoding="utf-8",
        )
        self.store = WatcherStateStore(self.user_root / "runtime" / "watcher_state.sqlite")
        self.server = notifications_ui.NotificationsUIServer(
            store=self.store,
            rules_path=self.rules_path,
            user_root=self.user_root,
            dry_run=False,
            port=0,
        )
        self.base_url = self.server.start().rstrip("/")

    def tearDown(self) -> None:
        self.server.stop()
        try:
            self._td.cleanup()
        except Exception:
            pass

    def test_html_zero_jargon_and_memory_nav(self) -> None:
        html = _http_get_text(f"{self.base_url}/")
        self.assertIn("Memoria &amp; Sospesi", html)
        self.assertIn("navTabMemory", html)
        self.assertIn("memoryRoot", html)
        self.assertIn("Riprendi in nuova chat", html)
        self.assertIn("mem-file-link", html)
        self.assertIn("Preferenze, Scorciatoie &amp; Appunti ricordati", html)
        self.assertIn('id="navTabScheduled"', html)
        self.assertNotIn('id="scheduledNavBadge"', html)
        for forbidden in ("SQLite", "FTS5", "auto_chat_loop", "memory_manager.py", "timeline.json", "knowledge.json", "ONNX"):
            self.assertNotIn(forbidden, html, f"Termine tecnico vietato trovato nell'HTML: {forbidden}")

    def test_api_state_and_memory_endpoints(self) -> None:
        # Popola timeline, knowledge, open loop + todo esplicito e auto-procedura
        memory_manager.save_timeline(
            {
                "schema_version": "1.0",
                "meta": {"last_digest_at": "2026-12-03T10:00:00+01:00", "processed_convs": {}},
                "daily": [
                    {
                        "date": "2026-12-03",
                        "episodes": [
                            {
                                "conv_id": "c-100",
                                "topic": "Preventivo Rossi Srl",
                                "summary": "Preparato preventivo 2026-014 con sconto 10%.",
                                "entities": ["Rossi Srl"],
                                "files": ["Preventivo_Rossi.pdf"],
                                "status": "DONE",
                            }
                        ],
                    }
                ],
                "weekly": [{"week": "2026-W48", "summary": "Riconciliazione fatture novembre."}],
                "monthly": [{"month": "2026-10", "summary": "Chiusura trimestrale."}],
            },
            user_root=self.user_root,
        )
        memory_manager.remember_item(
            self.user_root,
            value="Usa sempre saluto formale con i clienti nuovi",
            kind="preference",
            source="explicit",
        )
        provider = todo_manager.get_provider(user_root=self.user_root, provider_override="markdown_sync")
        provider.add(
            title="Inviare sollecito Bianchi Srl",
            notes="Rimasto in bozza dalla chat di ieri",
            origin="auto_chat_loop",
            sync_to_keep=False,
            entity="Bianchi Srl",
            files=["Bozza_Sollecito_Bianchi.eml"],
        )
        provider.add(
            title="Chiamare commercialista venerdì",
            origin="user_explicit",
            sync_to_keep=True,
        )
        ap_dir = self.user_root / "procedure" / "auto" / "APROC-001-sollecito-fatture"
        ap_dir.mkdir(parents=True, exist_ok=True)
        (ap_dir / "PROCEDURA.md").write_text("# Sollecito Fatture Scadute\n", encoding="utf-8")
        (ap_dir / "origin_meta.json").write_text(
            json.dumps({"id": "APROC-001", "title": "Sollecito Fatture Scadute", "triggers": ["sollecito fatture"], "created_at": "2026-12-03"}),
            encoding="utf-8",
        )

        st = _http_get_json(f"{self.base_url}/api/state")
        self.assertTrue(st["ok"])
        self.assertEqual(st["memory_summary"]["open_loops"], 1)
        self.assertEqual(st["memory_summary"]["open_todos"], 1)
        self.assertEqual(st["memory_summary"]["open_total"], 2)
        self.assertEqual(st["memory_summary"]["knowledge_count"], 1)

        mem = _http_get_json(f"{self.base_url}/api/memory")
        self.assertTrue(mem["ok"])
        self.assertEqual(len(mem["daily"]), 1)
        self.assertEqual(len(mem["weekly"]), 1)
        self.assertEqual(len(mem["monthly"]), 1)
        self.assertEqual(len(mem["open_loops"]), 1)
        self.assertEqual(len(mem["open_todos"]), 1)
        self.assertEqual(len(mem["knowledge"]), 1)
        self.assertEqual(mem["knowledge"][0]["value"], "Usa sempre saluto formale con i clienti nuovi")
        self.assertEqual(len(mem["auto_procedures"]), 1)

    def test_remember_and_forget_endpoints(self) -> None:
        r_add = _http_post_json(
            f"{self.base_url}/api/memory/remember",
            {"text": "Per Studio Verdi allega sempre il riepilogo Excel", "kind": "preference"},
        )
        self.assertTrue(r_add["ok"])
        item_id = r_add["item"]["id"]
        self.assertEqual(len(r_add["memory"]["knowledge"]), 1)

        r_del = _http_post_json(f"{self.base_url}/api/memory/forget", {"id": item_id})
        self.assertTrue(r_del["ok"])
        self.assertEqual(r_del["removed"], 1)
        self.assertEqual(len(r_del["memory"]["knowledge"]), 0)

    def test_flat_daily_titles_jargon_cleanup_and_confirm_endpoint(self) -> None:
        bozza_dir = self.user_root / "runtime" / "bozze_email"
        bozza_dir.mkdir(parents=True, exist_ok=True)
        (bozza_dir / "Bozza_Studio_Bianchi.eml").write_text("Subject: Chiarimenti\n\nCiao", encoding="utf-8")

        memory_manager.save_timeline(
            {
                "schema_version": "1.0",
                "meta": {"last_digest_at": "2026-12-03T10:00:00+01:00", "processed_convs": {}},
                "daily": [
                    {
                        "conv_id": "c-flat-1",
                        "date": "2026-11-28",
                        "status": "DRAFT",
                        "domain": "preventivi",
                        "entities": ["Studio Bianchi"],
                        "files": [
                            "Skills/SKILL_PREVENTIVI_COWORKING.md",
                            "tools/preventivi_engine.py",
                            "runtime/bozze_email/Bozza_Studio_Bianchi.eml",
                            "runtime/bozze_email/File_Inesistente.pdf",
                        ],
                        "summary": "Elaborata richiesta per Studio Bianchi (UID 21886, netsons_andrea): salvata bozza richiesta chiarimenti in INBOX.Drafts su netsons_andrea e file .eml locale (X-Unsent: 1).",
                    }
                ],
                "weekly": [{"iso_week": "2026-W48", "summary": "Riepilogo settimana 48."}],
                "monthly": [],
            },
            user_root=self.user_root,
        )
        inf = memory_manager.remember_item(
            self.user_root,
            value="Contatto prospect su netsons_andrea (non ancora in rubrica_contatti.json)",
            kind="fact",
            source="inferred",
        )
        inf_id = inf["item"]["id"]

        mem = _http_get_json(f"{self.base_url}/api/memory")
        self.assertEqual(len(mem["daily"]), 1)
        ep = mem["daily"][0]
        self.assertEqual(ep["title"], "Preventivo · Studio Bianchi")
        self.assertNotIn("Riepilogo del", ep["title"])
        # Solo il file realmente esistente su disco è esposto come link cliccabile :3016 (quello inesistente è omesso)
        self.assertEqual(len(ep["file_links"]), 1)
        self.assertEqual(ep["file_links"][0]["label"], "Bozza_Studio_Bianchi.eml")
        self.assertIn("http://127.0.0.1:3016/?file=", ep["file_links"][0]["url"])
        self.assertNotIn("UID 21886", ep["display_summary"])
        self.assertNotIn("INBOX.Drafts", ep["display_summary"])
        self.assertNotIn("X-Unsent", ep["display_summary"])
        self.assertNotIn("tra le Bozze email e bozza email", ep["display_summary"])
        self.assertEqual(mem["weekly"][0]["iso_week"], "2026-W48")
        self.assertNotIn("rubrica_contatti.json", mem["knowledge"][0]["value"])
        self.assertNotIn("netsons_andrea", mem["knowledge"][0]["value"])

        # Conferma voce inferred -> explicit/pinned
        r_conf = _http_post_json(f"{self.base_url}/api/memory/confirm", {"id": inf_id})
        self.assertTrue(r_conf["ok"])
        self.assertEqual(r_conf["memory"]["knowledge"][0]["source"], "explicit")

    def test_today_dedupes_distilled_and_never_emits_empty_card(self) -> None:
        memory_manager.save_timeline(
            {
                "schema_version": "1.0",
                "meta": {"last_digest_at": "2026-12-03T10:00:00+01:00", "processed_convs": {}},
                "daily": [
                    {
                        "conv_id": "c-already-distilled",
                        "date": "2026-12-03",
                        "title": "Preventivo Rossi",
                        "status": "DONE",
                        "summary": "Preparato preventivo Rossi.",
                    }
                ],
                "weekly": [],
                "monthly": [],
            },
            user_root=self.user_root,
        )
        fake_today = [
            {"conv_id": "c-already-distilled", "title": "Duplicato", "prompt": "Duplicato", "files": []},
            {"conv_id": "c-empty-noise", "title": "", "prompt": "", "files": []},
            {"conv_id": "c-live-today", "title": "Controllo fatture dicembre", "prompt": "Controlla le fatture di dicembre", "files": []},
        ]
        with mock.patch.object(memory_manager, "scan_today_activity", return_value=fake_today):
            mem = _http_get_json(f"{self.base_url}/api/memory")
        self.assertEqual(len(mem["daily"]), 1)
        self.assertEqual(len(mem["today"]), 1)
        self.assertEqual(mem["today"][0]["conv_id"], "c-live-today")
        self.assertEqual(mem["today"][0]["title"], "Controllo fatture dicembre")
        self.assertEqual(mem["today"][0]["display_summary"], "Controlla le fatture di dicembre")
        self.assertEqual(mem["today"][0]["status"], "IN_PROGRESS")

    def test_imap_email_open_and_attachment_endpoints(self) -> None:
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["From"] = "info@farmaciaallasalutetrieste.it"
        msg["To"] = "andrea@andreasergon.com"
        msg["Subject"] = "referto ecg"
        msg.set_content("Buongiorno, in allegato il referto dell'ecg.")
        pdf_payload = b"%PDF-1.4\n%fake-ecg-report\n%%EOF"
        msg.add_attachment(pdf_payload, maintype="application", subtype="pdf", filename="ecgsergon.pdf")
        raw_eml = msg.as_bytes()

        ev_id, _ = self.store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="imap:1393154630:21929",
            message_id="<ecg-test@farmaciaallasalutetrieste.it>",
            uid="21929",
            sender="info@farmaciaallasalutetrieste.it",
            title="info@farmaciaallasalutetrieste.it: referto ecg",
            rule_id="esame_ecg",
            action="notify_only",
            wakeup_status="none",
            payload={
                "signal": {
                    "source": "email",
                    "account": "netsons_andrea",
                    "uid": "21929",
                    "sender": "info@farmaciaallasalutetrieste.it",
                    "subject": "referto ecg",
                    "body_snippet": "Buongiorno, in allegato il referto dell'ecg.",
                    "source_path": "",
                    "attachments": [{"filename": "ecgsergon.pdf", "content_type": "application/pdf"}],
                },
                "rule_name": "Risultati Esame ECG",
                "rule_origin": "custom",
            },
        )

        # Verifica HTML contiene link apertura email nel client nativo + chat inline + countdown popup + allegati
        html = _http_get_text(f"{self.base_url}/")
        self.assertIn("Apri nel programma di posta", html)
        self.assertIn("Invia in nuova chat", html)
        self.assertIn("agGuideCountdownBox", html)
        self.assertIn("openEmailNative", html)
        self.assertIn("sendEmailInstructionToAntigravity", html)
        self.assertIn("gemini-4-neon-low", html)
        self.assertIn("chat-model-sel", html)
        self.assertIn("api/event-email-open", html)
        self.assertIn("api/event-attachment", html)
        self.assertIn("Anteprima qui", html)

        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import email_tool  # type: ignore

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(_NoRedirect)
        with mock.patch.object(
            email_tool,
            "fetch_raw_email",
            return_value=("21929", raw_eml, {"uid": "21929"}),
        ) as m_fetch:
            # 1a. GET /api/event-email-open con :3016 raggiungibile -> 302 redirect verso :3016/?file=...eml
            with mock.patch.object(self.server, "_is_archive_server_reachable", return_value=True):
                try:
                    opener.open(f"{self.base_url}/api/event-email-open?id={ev_id}", timeout=5)
                    self.fail("Atteso redirect 302")
                except urllib.error.HTTPError as exc:
                    self.assertEqual(exc.code, 302)
                    loc = exc.headers.get("Location") or ""
                    self.assertIn("http://127.0.0.1:3016/?file=", loc)
                    self.assertIn(f"ev_{ev_id}_uid_21929.eml", loc)
            m_fetch.assert_called_once()
            self.assertFalse(m_fetch.call_args.kwargs.get("mark_seen", True))

            # 1b. GET /api/event-email-open con :3016 offline -> 200 HTML anteprima autonoma
            with mock.patch.object(self.server, "_is_archive_server_reachable", return_value=False):
                with opener.open(f"{self.base_url}/api/event-email-open?id={ev_id}", timeout=5) as resp_eml:
                    self.assertEqual(resp_eml.status, 200)
                    self.assertIn("text/html", resp_eml.headers.get("Content-Type", ""))

            # 2. GET /api/event-attachment -> 200 inline PDF servito dalla cache (nessun secondo fetch IMAP!)
            with urllib.request.urlopen(f"{self.base_url}/api/event-attachment?id={ev_id}&idx=0", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), "application/pdf")
                self.assertIn('inline; filename="ecgsergon.pdf"', resp.headers.get("Content-Disposition") or "")
                self.assertEqual(resp.read(), pdf_payload)
            m_fetch.assert_called_once()

            # 3. POST /api/event-email-open-native -> apre il file .eml col client di posta predefinito di sistema
            with mock.patch.object(notifications_ui.os, "startfile", create=True) as m_startfile:
                res_nat = _http_post_json(f"{self.base_url}/api/event-email-open-native", {"id": ev_id})
                self.assertTrue(res_nat["ok"])
                self.assertIn(f"ev_{ev_id}_uid_21929.eml", res_nat["path"])
                if sys.platform == "win32":
                    m_startfile.assert_called_once_with(res_nat["path"])

    def test_todo_action_promote_keep_and_done(self) -> None:
        provider = todo_manager.get_provider(user_root=self.user_root, provider_override="markdown_sync")
        added = provider.add(
            title="Controllare bonifico Nordica",
            origin="auto_chat_loop",
            sync_to_keep=False,
        )
        tid = added["item"]["id"]

        r_prom = _http_post_json(
            f"{self.base_url}/api/memory/todo-action",
            {"id": tid, "action": "promote_keep"},
        )
        self.assertTrue(r_prom["ok"])
        all_after = (r_prom["memory"].get("open_loops") or []) + (r_prom["memory"].get("open_todos") or [])
        loop_after = [x for x in all_after if x["id"] == tid]
        self.assertEqual(len(loop_after), 1)
        self.assertEqual(loop_after[0]["origin"], "user_explicit")

        r_done = _http_post_json(
            f"{self.base_url}/api/memory/todo-action",
            {"id": tid, "action": "done"},
        )
        self.assertTrue(r_done["ok"])
        self.assertEqual(r_done["memory"]["counts"]["open_total"], 0)

    def test_resume_chat_targets_main_backoffice_project(self) -> None:
        captured = {}

        def _fake_create(**kwargs):
            captured.update(kwargs)
            return {
                "ok": True,
                "backend": "conversation_service",
                "conversation_id": "conv-resumed-123",
                "title": kwargs.get("title"),
                "project_id": kwargs.get("project_id"),
                "project_name": "Back-Office agents suite",
            }

        with mock.patch.object(notifications_ui.wakeup_adapter, "create_antigravity_conversation", side_effect=_fake_create), \
             mock.patch.object(notifications_ui.win_notify, "focus_antigravity_window", return_value={"ok": True}) as m_focus, \
             mock.patch.object(notifications_ui.win_notify, "ensure_antigravity_running_background", return_value={"ok": True}) as m_bg:
            res = _http_post_json(
                f"{self.base_url}/api/memory/resume-chat",
                {
                    "title": "Preventivo Rossi Srl",
                    "summary": "Rimasto da confermare lo sconto del 10%.",
                    "entity": "Rossi Srl",
                    "files": ["Preventivo_Rossi.pdf"],
                },
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["conversation_id"], "conv-resumed-123")
            self.assertEqual(captured["project_id"], "bdefd519-a715-4af8-a4dd-80dd5ecb0750")
            self.assertIn("Preventivo Rossi Srl", captured["prompt"])
            self.assertIn("Preventivo_Rossi.pdf", captured["prompt"])
            self.assertEqual(captured["tags"], ["memory_resume"])
            self.assertEqual(captured["model"], "gemini-4-neon-low")
            # Default UI: focus resta sul Centro Notifiche e Antigravity viene assicurato in secondo piano
            m_focus.assert_not_called()
            m_bg.assert_called_once()

            # Override esplicito modello (es. gemini-pro-orchestrator-neon)
            res2 = _http_post_json(
                f"{self.base_url}/api/memory/resume-chat",
                {"title": "Test Orch", "summary": "Test", "model": "gemini-pro-orchestrator-neon"},
            )
            self.assertTrue(res2["ok"])
            self.assertEqual(captured["model"], "gemini-pro-orchestrator-neon")

        # Verifica POST /api/memory/run-digest feedback esplicito skipped vs started
        self.server.on_run_memory_digest = lambda: {
            "ok": True,
            "skipped": True,
            "pending_count": 0,
            "message": "Tutto già aggiornato: nessuna nuova attività da elaborare.",
        }
        r_skip = _http_post_json(f"{self.base_url}/api/memory/run-digest", {})
        self.assertTrue(r_skip["ok"])
        self.assertTrue(r_skip["skipped"])
        self.assertIn("nessuna nuova attività", r_skip["message"])

        self.server.on_run_memory_digest = lambda: {
            "ok": True,
            "started": True,
            "pending_count": 2,
            "message": "Aggiornamento avviato per 2 nuove attività...",
        }
        r_go = _http_post_json(f"{self.base_url}/api/memory/run-digest", {})
        self.assertTrue(r_go["ok"])
        self.assertTrue(r_go["started"])
        self.assertEqual(r_go["pending_count"], 2)

    def test_memory_badge_excludes_overdue_and_partitions_stale_and_completed(self) -> None:
        import datetime as _dt

        today = _dt.date.today()
        d_future = (today + _dt.timedelta(days=5)).isoformat()
        d_recent_ov = (today - _dt.timedelta(days=2)).isoformat()
        d_stale_ov = (today - _dt.timedelta(days=10)).isoformat()

        provider = todo_manager.get_provider(user_root=self.user_root, provider_override="markdown_sync")
        provider.add(title="Promemoria attivo futuro", due=d_future, origin="user_explicit")
        provider.add(title="Promemoria scaduto recente", due=d_recent_ov, origin="user_explicit")
        stale_res = provider.add(title="Promemoria scaduto vecchio", due=d_stale_ov, origin="user_explicit")
        done_res = provider.add(title="Promemoria completato", due=d_future, origin="user_explicit")
        provider.mark_done(done_res["item"]["id"])

        st = _http_get_json(f"{self.base_url}/api/state")
        ms = st["memory_summary"]
        self.assertEqual(ms["active_open_total"], 1)
        self.assertEqual(ms["open_total"], 1)
        self.assertEqual(ms["overdue_recent_count"], 1)
        self.assertEqual(ms["stale_overdue_count"], 1)

        mem = _http_get_json(f"{self.base_url}/api/memory")
        self.assertEqual(mem["counts"]["active_open_total"], 1)
        self.assertEqual(mem["counts"]["open_total"], 1)
        self.assertEqual(mem["counts"]["visible_open_total"], 2)
        visible_titles = {x["title"] for x in mem["open_todos"]}
        self.assertEqual(visible_titles, {"Promemoria attivo futuro", "Promemoria scaduto recente"})
        recent_ov_row = next(x for x in mem["open_todos"] if x["title"] == "Promemoria scaduto recente")
        self.assertTrue(recent_ov_row["is_overdue"])
        self.assertFalse(recent_ov_row["is_stale_overdue"])

        self.assertEqual(len(mem["stale_overdue_todos"]), 1)
        self.assertEqual(mem["stale_overdue_todos"][0]["id"], stale_res["item"]["id"])
        self.assertTrue(mem["stale_overdue_todos"][0]["is_stale_overdue"])

        self.assertEqual(len(mem["completed_todos"]), 1)
        self.assertEqual(mem["completed_todos"][0]["id"], done_res["item"]["id"])

        # Riapertura del completato
        r_reopen = _http_post_json(
            f"{self.base_url}/api/memory/todo-action",
            {"id": done_res["item"]["id"], "action": "reopen"},
        )
        self.assertTrue(r_reopen["ok"])
        self.assertEqual(r_reopen["memory"]["counts"]["active_open_total"], 2)
        self.assertEqual(len(r_reopen["memory"]["completed_todos"]), 0)

        # Archiviazione bulk degli scaduti da oltre 5 giorni
        r_arch = _http_post_json(
            f"{self.base_url}/api/memory/todo-action",
            {"action": "archive_stale"},
        )
        self.assertTrue(r_arch["ok"])
        self.assertEqual(r_arch["archived_count"], 1)
        self.assertEqual(len(r_arch["memory"]["stale_overdue_todos"]), 0)
        self.assertEqual(len(r_arch["memory"]["completed_todos"]), 1)

    def test_resolve_episode_endpoint_for_daily_and_today(self) -> None:
        html = _http_get_text(f"{self.base_url}/")
        self.assertIn("Risolvi e archivia", html)
        self.assertIn("resolveMemoryEpisode", html)

        # 1. Episodio PENDING in daily (flat) -> risolto in DONE su disco
        memory_manager.save_timeline(
            {
                "schema_version": "1.0",
                "meta": {"last_digest_at": "2026-12-28T10:00:00", "processed_convs": {}},
                "daily": [
                    {
                        "conv_id": "c-pending-1",
                        "date": "2026-12-24",
                        "title": "Sostituzione Alfa Impianti (incompleta)",
                        "status": "PENDING",
                        "summary": "Rimasta senza risposta finale.",
                    }
                ],
                "weekly": [],
                "monthly": [],
            },
            user_root=self.user_root,
        )
        r_res = _http_post_json(
            f"{self.base_url}/api/memory/episode-action",
            {"conv_id": "c-pending-1", "date": "2026-12-24", "title": "Sostituzione Alfa Impianti (incompleta)", "action": "resolve"},
        )
        self.assertTrue(r_res["ok"])
        self.assertEqual(r_res["mode"], "daily")
        self.assertEqual(r_res["memory"]["daily"][0]["status"], "DONE")
        tl_disk = memory_manager.load_timeline(self.user_root)
        self.assertEqual(tl_disk["daily"][0]["status"], "DONE")

        # 2. Attività live di oggi -> esclusa via dismissed_today_convs
        fake_today = [
            {"conv_id": "c-today-live", "title": "Verifica fatture oggi", "prompt": "Verifica fatture", "files": []},
        ]
        with mock.patch.object(memory_manager, "scan_today_activity", return_value=fake_today):
            mem_before = _http_get_json(f"{self.base_url}/api/memory")
            self.assertEqual(len(mem_before["today"]), 1)
            r_td = _http_post_json(
                f"{self.base_url}/api/memory/episode-action",
                {"conv_id": "c-today-live", "title": "Verifica fatture oggi", "action": "resolve"},
            )
            self.assertTrue(r_td["ok"])
            self.assertEqual(r_td["mode"], "today_dismissed")
            mem_after = _http_get_json(f"{self.base_url}/api/memory")
            self.assertEqual(len(mem_after["today"]), 0)


if __name__ == "__main__":
    unittest.main()
