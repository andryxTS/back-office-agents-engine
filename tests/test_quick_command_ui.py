#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test HTTP e UI per il sistema unificato 'Comando rapido' (Fire-and-Forget) in notifications_ui.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(WATCHER_DIR), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import notifications_ui  # noqa: E402
import todo_manager  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402


def _http_get_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _http_post_json(url: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(body) if body else {}


class TestQuickCommandUI(unittest.TestCase):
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

    def test_html_contains_unified_quick_command_and_no_jargon(self) -> None:
        html = _http_get_text(f"{self.base_url}/")
        for expected in (
            "Comando rapido",
            "Invia all'agente",
            "toggleQuickCmd",
            "submitQuickCmd",
            "quick-cmd-drawer",
            "quick-cmd-receipt",
            "api/scheduled/command",
            "In esecuzione in background",
            "Apri Antigravity ↗",
        ):
            self.assertIn(expected, html, f"Elemento atteso mancante nell'HTML: {expected}")
        for forbidden in (
            ":3016",
            "SQLite",
            "FTS5",
            "auto_chat_loop",
            "memory_manager.py",
            "timeline.json",
            "knowledge.json",
            "ONNX",
            "Copia prompt",
            "Trigger attivi",
            "Visualizza Bozza Email",
        ):
            self.assertNotIn(forbidden, html, f"Termine tecnico vietato trovato nell'HTML: {forbidden}")

    def test_scheduled_command_endpoint_validation_and_background_dispatch(self) -> None:
        provider = todo_manager.get_provider(user_root=self.user_root, provider_override="markdown_sync")
        added = provider.add(
            title="Chiamare fornitore idraulica",
            trigger_at="2026-12-22T21:00:00",
            action_mode="remind_only",
            notes="Chiedere conferma consegna materiale",
            origin="user_explicit",
            sync_to_keep=False,
        )
        task_id = added["item"]["id"]

        # Validazione comando vuoto -> 400
        code_err, body_err = _http_post_json(
            f"{self.base_url}/api/scheduled/command",
            {"id": task_id, "mode": "instruction", "prompt": "   "},
        )
        self.assertEqual(code_err, 400)
        self.assertFalse(body_err.get("ok"))
        self.assertEqual(body_err.get("error"), "comando_vuoto")

        captured = {}

        def _fake_create(**kwargs):
            captured.update(kwargs)
            return {
                "ok": True,
                "backend": "conversation_service",
                "conversation_id": "conv-sched-cmd-1",
                "title": kwargs.get("title"),
                "project_id": kwargs.get("project_id"),
            }

        with mock.patch.object(
            notifications_ui.wakeup_adapter,
            "create_antigravity_conversation",
            side_effect=_fake_create,
        ), mock.patch.object(
            notifications_ui.wakeup_adapter,
            "resolve_watcher_notification_project",
            return_value=("watcher-notif-proj-id", "Centro Notifiche Back-Office"),
        ), mock.patch.object(
            notifications_ui.wakeup_adapter,
            "resolve_primary_backoffice_project",
            return_value=("bdefd519-a715-4af8-a4dd-80dd5ecb0750", "Back-Office"),
        ), mock.patch.object(
            notifications_ui.win_notify,
            "launch_or_focus_antigravity",
        ) as m_focus, mock.patch.object(
            notifications_ui.win_notify,
            "ensure_antigravity_running_background",
            return_value={"ok": True},
        ) as m_bg:
            code, res = _http_post_json(
                f"{self.base_url}/api/scheduled/command",
                {
                    "id": task_id,
                    "mode": "instruction",
                    "prompt": "Ripeti questo promemoria domani alle 21:00",
                },
            )
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(res["conversation_id"], "conv-sched-cmd-1")
            self.assertEqual(captured["project_id"], "watcher-notif-proj-id")
            self.assertEqual(res["project_name"], "Centro Notifiche Back-Office")
            self.assertIn(task_id, captured["prompt"])
            self.assertIn("2026-12-22T21:00:00", captured["prompt"])
            self.assertIn("Ripeti questo promemoria domani alle 21:00", captured["prompt"])
            self.assertIn("COMANDO RAPIDO DALL'UTENTE", captured["prompt"])
            self.assertIn("tools/todo_manager.py", captured["prompt"])
            self.assertEqual(captured["tags"], ["watcher", "scheduled_command"])
            self.assertTrue(captured["title"].startswith("Comando · "))
            m_focus.assert_not_called()
            m_bg.assert_called_once()

    def test_memory_resume_chat_instruction_mode_fire_and_forget(self) -> None:
        captured = {}

        def _fake_create(**kwargs):
            captured.update(kwargs)
            return {
                "ok": True,
                "backend": "conversation_service",
                "conversation_id": "conv-mem-cmd-1",
                "title": kwargs.get("title"),
                "project_id": kwargs.get("project_id"),
                "project_name": "Back-Office",
            }

        with mock.patch.object(
            notifications_ui.wakeup_adapter,
            "create_antigravity_conversation",
            side_effect=_fake_create,
        ), mock.patch.object(
            notifications_ui.wakeup_adapter,
            "resolve_watcher_notification_project",
            return_value=("watcher-notif-proj-id", "Centro Notifiche Back-Office"),
        ), mock.patch.object(
            notifications_ui.win_notify,
            "launch_or_focus_antigravity",
        ) as m_focus, mock.patch.object(
            notifications_ui.win_notify,
            "ensure_antigravity_running_background",
            return_value={"ok": True},
        ) as m_bg:
            code, res = _http_post_json(
                f"{self.base_url}/api/memory/resume-chat",
                {
                    "title": "Preventivo Bianchi",
                    "summary": "Rimasto in attesa risposta.",
                    "mode": "instruction",
                    "prompt": "Imposta un promemoria per domani mattina",
                    "focus": True,  # deve essere forzato False in mode=instruction
                },
            )
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertEqual(captured["project_id"], "watcher-notif-proj-id")
            self.assertEqual(captured["title"], "Comando · Preventivo Bianchi")
            self.assertEqual(captured["tags"], ["memory_command"])
            self.assertIn("COMANDO RAPIDO DALL'UTENTE", captured["prompt"])
            self.assertIn("Imposta un promemoria per domani mattina", captured["prompt"])
            m_focus.assert_not_called()
            m_bg.assert_called_once()

            # mode=standby deve continuare a puntare al progetto principale
            code_sb, res_sb = _http_post_json(
                f"{self.base_url}/api/memory/resume-chat",
                {
                    "title": "Preventivo Bianchi",
                    "summary": "Ripresa normale.",
                    "mode": "standby",
                },
            )
            self.assertEqual(code_sb, 200)
            self.assertTrue(res_sb["ok"])
            self.assertEqual(captured["project_id"], "bdefd519-a715-4af8-a4dd-80dd5ecb0750")
            self.assertEqual(captured["tags"], ["memory_resume"])

    def test_backoffice_watcher_proactive_context_enrichment_present(self) -> None:
        src = (WATCHER_DIR / "backoffice_watcher.py").read_text(encoding="utf-8")
        self.assertIn("Task ID (todo_manager):", src)
        self.assertIn("Orario pianificato:", src)
        self.assertIn("Modalità:", src)
        self.assertIn("COMANDO RAPIDO DALL'UTENTE", src)
        self.assertIn('Comando inviato all\\\'agente ("{conv_title}")', src)
        self.assertIn("resolve_watcher_notification_project()", src)

    def test_resolve_watcher_notification_project_helper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            (pdir / "watcher-uuid.json").write_text(
                json.dumps({"id": "watcher-uuid", "name": "Centro Notifiche Back-Office"}),
                encoding="utf-8",
            )
            (pdir / "main-uuid.json").write_text(
                json.dumps({"id": "main-uuid", "name": "Back-Office"}),
                encoding="utf-8",
            )
            pid, pname = notifications_ui.wakeup_adapter.resolve_watcher_notification_project(projects_dir=pdir)
            self.assertEqual(pid, "watcher-uuid")
            self.assertEqual(pname, "Centro Notifiche Back-Office")


if __name__ == "__main__":
    unittest.main()
