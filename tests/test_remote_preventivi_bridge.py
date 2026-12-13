#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite per preventivi remoti su Telegram, lazy pymupdf e coda Keep zero-conflitti."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import urllib.request
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import email_tool  # noqa: E402
import preventivi_engine  # noqa: E402
import telegram_bridge  # noqa: E402
import todo_manager  # noqa: E402
import user_git_autosync  # noqa: E402
import backoffice_watcher  # noqa: E402
from notifications_ui import NotificationsUIServer  # noqa: E402
from sensors.email_sensor import EmailSensor  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402


class _FakeWorkerTransport:
    mode = "worker"

    def __init__(self, messages_by_folder=None, raw_by_uid=None, uidvalidity="170001") -> None:
        self.messages_by_folder = messages_by_folder or {}
        self.raw_by_uid = raw_by_uid or {}
        self.uidvalidity = uidvalidity
        self.last_search_uidvalidity = ""
        self.search_calls = []
        self.fetch_calls = []

    def search(self, folder: str = "INBOX", query: str = "ALL", limit: int = 10):
        self.search_calls.append((folder, query, limit))
        self.last_search_uidvalidity = self.uidvalidity
        msgs = list(self.messages_by_folder.get(folder, []))
        if query.startswith("UID "):
            min_uid = int(query.split(" ", 1)[1].split(":", 1)[0])
            msgs = [m for m in msgs if int(m["uid"]) >= min_uid]
        return folder, msgs

    def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False):
        self.fetch_calls.append((uid, folder, mark_seen))
        return folder, self.raw_by_uid[str(uid)], {"uid": str(uid)}


class TestRemotePreventiviBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._prev_disable_online = os.environ.get("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK")
        self._prev_disable_bridge_state = os.environ.get("BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE")
        os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = "1"
        os.environ["BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.user_root = self.root / "user_repo"
        (self.user_root / "config").mkdir(parents=True)
        (self.user_root / "archivi").mkdir(parents=True)
        (self.user_root / "data").mkdir(parents=True)
        (self.user_root / "notifiche").mkdir(parents=True)
        (self.user_root / "runtime").mkdir(parents=True)

        fixtures_root = Path(__file__).resolve().parent / "fixtures" / "demo_preventivi"
        for rel in ("config/watcher_rules.json", "archivi/rubrica_contatti.json", "config/todo_config.json"):
            src = fixtures_root / rel
            if src.is_file():
                shutil.copy2(src, self.user_root / rel)
        self.emails_dir = fixtures_root / "emails"

    def tearDown(self) -> None:
        if self._prev_disable_online is None:
            os.environ.pop("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK", None)
        else:
            os.environ["BACKOFFICE_DISABLE_ONLINE_SPAMCHECK"] = self._prev_disable_online
        if self._prev_disable_bridge_state is None:
            os.environ.pop("BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE", None)
        else:
            os.environ["BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE"] = self._prev_disable_bridge_state
        self.tmp.cleanup()

    def test_email_sensor_worker_transport_baseline_incremental_uidvalidity_and_in_reply_to(self) -> None:
        store = WatcherStateStore(self.user_root / "runtime" / "w.sqlite")
        raw_101 = (
            b"From: Mario Rossi <mario@falegnameria-demo.it>\r\n"
            b"To: info@andreasergon.com\r\n"
            b"Subject: Richiesta preventivo ufficio\r\n"
            b"Message-ID: <msg-101@demo.it>\r\n\r\n"
            b"Buongiorno, vorrei un preventivo.\r\n"
        )
        raw_102 = (
            b"From: Giulia Verdi <giulia@studio-demo.it>\r\n"
            b"To: info@andreasergon.com\r\n"
            b"Subject: Preventivo gestionale\r\n"
            b"Message-ID: <msg-102@demo.it>\r\n\r\n"
            b"Salve, ci serve un preventivo.\r\n"
        )
        fake_tr = _FakeWorkerTransport(
            messages_by_folder={
                "INBOX": [{"uid": "100", "in_reply_to": ""}],
                "Drafts": [{"uid": "10", "in_reply_to": "<msg-101@demo.it>"}],
            },
            raw_by_uid={"101": raw_101, "102": raw_102},
            uidvalidity="555",
        )
        sensor = EmailSensor(user_root=self.user_root, store=store, email_cfg={"folder": "INBOX", "max_fetch_per_poll": 25}, account="netsons_andrea")

        with mock.patch.object(email_tool, "get_transport", return_value=("netsons_andrea", {"drafts_folder": "Drafts"}, fake_tr)):
            # 1. Baseline seeding -> 0 signals
            res1 = sensor.poll()
            self.assertEqual(res1["diagnostics"]["mode"], "imap_worker")
            self.assertTrue(res1["diagnostics"]["baseline_seeded"])
            self.assertEqual(res1["diagnostics"]["last_uid"], 100)
            self.assertEqual(res1["signals"], [])

            # 2. Arrivano UID 101 (gia' in Drafts In-Reply-To) e 102 (nuova)
            fake_tr.messages_by_folder["INBOX"].extend([
                {"uid": "101", "in_reply_to": ""},
                {"uid": "102", "in_reply_to": ""},
            ])
            res2 = sensor.poll()
            self.assertEqual(len(res2["signals"]), 2)
            self.assertTrue(all(c[2] is False for c in fake_tr.fetch_calls))  # mark_seen=False
            by_uid = {s.uid: s for s in res2["signals"]}
            self.assertTrue(by_uid["101"].already_handled_imap)
            self.assertFalse(by_uid["102"].already_handled_imap)

            # Simula la registrazione su store come fa backoffice_watcher.poll_once
            for s in res2["signals"]:
                store.record_event(
                    source=s.source,
                    account=s.account,
                    external_id=s.external_id,
                    title=s.title,
                    action="notify_and_wakeup",
                    message_id=s.message_id,
                    uid=s.uid,
                    sender=s.sender,
                )

            # 3. UIDVALIDITY cambiato -> reset e re-fetch con dedup Message-ID
            fake_tr.uidvalidity = "999"
            fake_tr.messages_by_folder["INBOX"] = [
                {"uid": "1", "in_reply_to": ""},
                {"uid": "2", "in_reply_to": ""},
            ]
            fake_tr.raw_by_uid["1"] = raw_102  # stesso Message-ID <msg-102@demo.it> -> deduplicata!
            fake_tr.raw_by_uid["2"] = (
                b"From: Nuovo <nuovo@demo.it>\r\n"
                b"To: info@andreasergon.com\r\n"
                b"Subject: Preventivo nuovo\r\n"
                b"Message-ID: <msg-200@demo.it>\r\n\r\n"
                b"Preventivo urgente.\r\n"
            )
            res3 = sensor.poll()
            self.assertEqual([s.message_id for s in res3["signals"]], ["<msg-200@demo.it>"])

    def test_remote_telegram_watcher_enqueues_and_bridge_consumes(self) -> None:
        bridge_state = self.root / "tg_state"
        db_path = self.user_root / "runtime" / "watcher.sqlite"
        res = backoffice_watcher.poll_once(
            user_root=self.user_root,
            mock_eml_dir=self.emails_dir,
            state_db=db_path,
            dry_run=False,
            remote_telegram=True,
            bridge_state_dir=bridge_state,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["discarded"], 1)
        self.assertEqual(res["matched_or_notified"], 3)
        self.assertEqual(len(res["wakeups"]), 3)

        data_dir = telegram_bridge.get_data_dir(bridge_state)
        pending_files = sorted((data_dir / "events_pending").glob("proactive_email_*.json"))
        self.assertEqual(len(pending_files), 3)

        consumed = telegram_bridge._consume_pending_events(data_dir)
        self.assertIsNotNone(consumed)
        self.assertEqual(consumed["event"], "pending_events")
        self.assertEqual(len(consumed["events"]), 3)
        self.assertTrue(all(ev["event"] == "proactive_email" for ev in consumed["events"]))
        self.assertTrue(all(ev.get("bot_role") == "manager" for ev in consumed["events"]))
        self.assertTrue(all(ev.get("reply_bot_flag") == "--bot manager" for ev in consumed["events"]))

    def test_lazy_pymupdf_background_and_start_poller_prefetch(self) -> None:
        # 1. Gia' installato -> fast-path already_installed
        with mock.patch.object(preventivi_engine, "_try_import_pymupdf", return_value=object()):
            st = preventivi_engine.start_pymupdf_background_install()
            self.assertTrue(st["ok"])
            self.assertEqual(st["status"], "already_installed")

        # 2. Lock attivo -> ritorna already_installing senza spawnare nuovo pip
        orig_lock = preventivi_engine._PYMUPDF_LOCK_PATH
        try:
            preventivi_engine._PYMUPDF_LOCK_PATH = self.root / "pymupdf_test.lock"
            preventivi_engine._PYMUPDF_LOCK_PATH.write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}), encoding="utf-8")
            with mock.patch.object(preventivi_engine, "_try_import_pymupdf", return_value=None), \
                 mock.patch.object(preventivi_engine.importlib.util, "find_spec", return_value=None):
                st_lock = preventivi_engine.start_pymupdf_background_install()
                self.assertEqual(st_lock["status"], "already_installing")
        finally:
            preventivi_engine._PYMUPDF_LOCK_PATH = orig_lock

        # 3. ensure_pymupdf attende e fallisce cleanly se allow_install=False
        with mock.patch.object(preventivi_engine, "_try_import_pymupdf", return_value=None), \
             mock.patch.object(preventivi_engine, "_has_active_pymupdf_lock", return_value=(False, None)):
            with self.assertRaises(RuntimeError):
                preventivi_engine.ensure_pymupdf(allow_install=False, wait_timeout=0.0)

        # 4. start-poller in remoto attiva prefetch in background senza bloccare
        with mock.patch("runtime_env.is_remote_linux_vm", return_value=True), \
             mock.patch.object(preventivi_engine, "start_pymupdf_background_install", return_value={"ok": True, "status": "started", "pid": 1234}) as m_pref:
            pf = telegram_bridge._maybe_prefetch_pymupdf_remote()
            self.assertTrue(m_pref.called)
            self.assertEqual(pf["status"], "started")

    def test_remote_todo_queue_and_consume_local_keep_retention_and_autosync(self) -> None:
        # 1. Lato Remoto: scrive file append-only in notifiche/todo_queue senza toccare Chrome
        prev_env = os.environ.get("BACKOFFICE_TODO_REMOTE_QUEUE")
        prev_keep_dis = os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP")
        try:
            os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = "1"
            prov_remote = todo_manager.get_provider(user_root=self.user_root)
            with mock.patch("todo_manager._sync_google_keep_cdp") as m_cdp, \
                 mock.patch("user_repo_git.commit_and_push_paths", return_value={"ok": True}) as m_git:
                add_res = prov_remote.add(
                    title="Follow-up PREV-2026-0010",
                    category="followup",
                    ref="PREV-2026-0010",
                    due="2026-12-05",
                )
                self.assertEqual(add_res["sync_status"], "queued_remote_for_keep")
                self.assertFalse(m_cdp.called)
                self.assertTrue(m_git.called)

                q_files = list((self.user_root / "notifiche" / "todo_queue").glob("*.json"))
                self.assertEqual(len(q_files), 1)
                done_res = prov_remote.mark_done(add_res["item"]["id"])
                self.assertEqual(done_res["keep_sync"]["status"], "queued_remote_for_keep")
                self.assertEqual(len(list((self.user_root / "notifiche" / "todo_queue").glob("*.json"))), 2)

            # 2. Lato Locale: svuota backlog locale per simulare PC locale separato
            os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = "0"
            os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = "0"
            (self.user_root / "data" / "todo_backlog.json").unlink(missing_ok=True)

            # 2a. Keep restituisce login_required -> coda PRESERVATA (non cancellata!)
            with mock.patch("todo_manager._sync_google_keep_cdp", return_value={"ok": False, "status": "login_required"}):
                fail_res = todo_manager.consume_remote_queue(user_root=self.user_root, sync_keep=True, git_commit=False)
                self.assertFalse(fail_res["ok"])
                self.assertTrue(fail_res["queue_retained"])
                self.assertEqual(fail_res["imported"], 1)
                self.assertEqual(fail_res["done_updated"], 1)
                self.assertEqual(len(list((self.user_root / "notifiche" / "todo_queue").glob("*.json"))), 2)

            # 2b. Keep riesce -> coda svuotata, item sincronizzati (incluso done=True!)
            with mock.patch("todo_manager._sync_google_keep_cdp", return_value={"ok": True, "status": "synced_keep_cdp"}) as m_cdp_ok:
                ok_res = todo_manager.consume_remote_queue(user_root=self.user_root, sync_keep=True, git_commit=False)
                self.assertTrue(ok_res["ok"])
                self.assertEqual(ok_res["synced"], 1)
                self.assertEqual(m_cdp_ok.call_args.kwargs["items"][0]["done"], True)
                self.assertEqual(list((self.user_root / "notifiche" / "todo_queue").glob("*.json")), [])

            # 2c. Fast-path: nulla pendente -> NON chiama Chrome!
            with mock.patch("todo_manager._sync_google_keep_cdp") as m_cdp_skip:
                prov_local = todo_manager.get_provider(user_root=self.user_root)
                fast = prov_local.sync_all_to_keep(only_pending=True)
                self.assertTrue(fast["skipped"])
                self.assertFalse(m_cdp_skip.called)
        finally:
            if prev_env is None:
                os.environ.pop("BACKOFFICE_TODO_REMOTE_QUEUE", None)
            else:
                os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = prev_env
            if prev_keep_dis is None:
                os.environ.pop("BACKOFFICE_DISABLE_LIVE_KEEP", None)
            else:
                os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = prev_keep_dis

    def test_user_git_autosync_triggers_consume_remote_queue_when_queue_nonempty(self) -> None:
        # Crea repo Git reale locale + clone remoto + remote bare per verificare il flusso remoto -> locale
        bare = self.root / "remote.git"
        work_local = self.root / "work_local"
        work_remote = self.root / "work_remote"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "clone", str(bare), str(work_local)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(work_local), "config", "user.email", "test@demo.it"], check=True)
        subprocess.run(["git", "-C", str(work_local), "config", "user.name", "Test"], check=True)
        (work_local / "config").mkdir()
        (work_local / "data").mkdir()
        shutil.copy2(self.user_root / "config" / "todo_config.json", work_local / "config" / "todo_config.json")
        fixture_gitignore = Path(__file__).resolve().parent / "fixtures" / "demo_preventivi" / "user_repo.gitignore"
        if fixture_gitignore.is_file():
            shutil.copy2(fixture_gitignore, work_local / ".gitignore")
        (work_local / "README.md").write_text("init\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(work_local), "add", "."], check=True)
        subprocess.run(["git", "-C", str(work_local), "commit", "-m", "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(work_local), "push"], check=True, capture_output=True)

        subprocess.run(["git", "clone", str(bare), str(work_remote)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(work_remote), "config", "user.email", "remote@demo.it"], check=True)
        subprocess.run(["git", "-C", str(work_remote), "config", "user.name", "Remote"], check=True)

        prev_env = os.environ.get("BACKOFFICE_TODO_REMOTE_QUEUE")
        prev_keep_dis = os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP")
        try:
            # 1. Lato Remoto accoda il promemoria e pusha solo notifiche/todo_queue/*.json
            os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = "1"
            prov = todo_manager.get_provider(user_root=work_remote)
            prov.add(title="Promemoria remoto git", category="preventivo", ref="PREV-2026-0099")

            # 2. Lato Locale fa autosync -> pulla la coda, la consuma su Keep mockato, elimina i file coda e pusha
            os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = "0"
            os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = "0"

            import tools.runtime_env  # noqa: F401
            import tools.todo_manager  # noqa: F401
            with mock.patch("runtime_env.is_remote_linux_vm", return_value=False), \
                 mock.patch("tools.runtime_env.is_remote_linux_vm", return_value=False), \
                 mock.patch("todo_manager._sync_google_keep_cdp", return_value={"ok": True, "status": "synced_keep_cdp"}), \
                 mock.patch("tools.todo_manager._sync_google_keep_cdp", return_value={"ok": True, "status": "synced_keep_cdp"}):
                sync_res = user_git_autosync.run_autosync(user_root=work_local, sync_remote_todos=True)
                self.assertTrue(sync_res["ok"])
                self.assertIn("todo_sync", sync_res)
                self.assertTrue(sync_res["todo_sync"]["ok"])
                self.assertEqual(sync_res["todo_sync"]["imported"], 1)
                self.assertEqual(sync_res["todo_sync"]["synced"], 1)
                self.assertEqual(list((work_local / "notifiche" / "todo_queue").glob("*.json")), [])
                st = subprocess.run(["git", "-C", str(work_local), "status", "--porcelain"], capture_output=True, text=True, check=True)
                self.assertEqual(st.stdout.strip(), "")
        finally:
            if prev_env is None:
                os.environ.pop("BACKOFFICE_TODO_REMOTE_QUEUE", None)
            else:
                os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = prev_env
            if prev_keep_dis is None:
                os.environ.pop("BACKOFFICE_DISABLE_LIVE_KEEP", None)
            else:
                os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = prev_keep_dis

    def test_notifications_ui_remote_bridge_endpoints_and_zerotech(self) -> None:
        (self.user_root / "notifiche" / "notifica_bacheca_agente_locale.md").write_text(
            "- **[2026-11-29 18:00 UTC]** Nuova bozza pronta su Telegram\n",
            encoding="utf-8",
        )
        store = WatcherStateStore(self.user_root / "runtime" / "ui_rb.sqlite")
        sync_calls = []
        clear_calls = []
        srv = NotificationsUIServer(
            store=store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
            on_sync_remote=lambda show_login: (sync_calls.append(show_login), {"ok": True, "message": "Sincronizzato"})[1],
            on_clear_remote_notifications=lambda: (clear_calls.append(True), {"ok": True, "message": "Pulito"})[1],
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(base_url, timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
                html_lower = html_txt.lower()
                self.assertIn("remoteBridgeBanner", html_txt)
                self.assertIn("Sincronizzazione promemoria", html_txt)
                self.assertIn("Promemoria dal telefono (Google Keep)", html_txt)
                self.assertIn("api/sync-remote", html_txt)
                self.assertIn("api/clear-remote-notifications", html_txt)
                self.assertNotIn(":3016", html_txt)
                self.assertNotIn("Copia prompt", html_txt)
                self.assertNotIn("Trigger attivi", html_txt)
                self.assertNotIn("Visualizza Bozza Email", html_txt)
                for forbidden in (":3055", ":9223", "sidecar", "sqlite", "minibrowser", "floating composer", "subagent"):
                    self.assertNotIn(forbidden, html_lower)

            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st["remote_bridge"]["has_notifications"])

            req_sync = urllib.request.Request(
                f"{base_url}api/sync-remote",
                data=json.dumps({"show_login": False}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_sync, timeout=5) as resp:
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
            self.assertEqual(sync_calls, [False])

            req_clr = urllib.request.Request(
                f"{base_url}api/clear-remote-notifications",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_clr, timeout=5) as resp:
                self.assertTrue(json.loads(resp.read().decode("utf-8"))["ok"])
            self.assertEqual(clear_calls, [True])
        finally:
            srv.stop()

    def test_save_later_uploads_imap_draft_and_surfaces_warnings(self) -> None:
        import user_repo_git  # noqa: E402

        real_user = Path(r"c:\Users\info\BackOffice\back-office-utente-sergon")
        for rel in (
            "config/profilo_azienda.json",
            "config/preventivi_config.json",
            "archivi/catalogo_prestazioni.json",
            "archivi/modelli_testi.json",
        ):
            src = real_user / rel
            if src.is_file():
                (self.user_root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, self.user_root / rel)

        eml_01 = self.emails_dir / "01_richiesta_completa_falegnameria_nordest.eml"
        prev_keep = os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP")
        prev_imap = os.environ.get("BACKOFFICE_DISABLE_LIVE_IMAP")
        prev_remote_q = os.environ.get("BACKOFFICE_TODO_REMOTE_QUEUE")
        try:
            os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = "1"
            os.environ.pop("BACKOFFICE_DISABLE_LIVE_IMAP", None)
            os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = "0"

            res_q = preventivi_engine._save_or_update_quote(
                user_root=self.user_root,
                spec={
                    "cliente_azienda": "Falegnameria Nordest S.r.l.",
                    "cliente_email": "paolo.deluca@falegnamerianordest-demo.it",
                    "righe": [{"codice": "AI-SETUP", "quantita": 1}],
                },
                save_eml=True,
                imap_draft=False,
                source_eml=str(eml_01),
            )
            numero = res_q["numero"]

            captured_calls = []

            def _fake_create_draft(**kwargs):
                captured_calls.append(kwargs)
                return {"ok": True, "folder": "INBOX.Drafts", "uid": "555"}

            with mock.patch.object(preventivi_engine.email_tool, "create_draft", side_effect=_fake_create_draft):
                sl_ok = preventivi_engine.cmd_save_later(self.user_root, numero)

            self.assertTrue(sl_ok["ok"])
            self.assertEqual(sl_ok["stato"], "IN_ATTESA")
            self.assertTrue(sl_ok["imap_draft"]["ok"])
            self.assertEqual(sl_ok["warnings"], [])
            self.assertEqual(len(captured_calls), 1)
            call0 = captured_calls[0]
            self.assertEqual(call0["to"], "paolo.deluca@falegnamerianordest-demo.it")
            self.assertTrue(bool(call0["body_text"]))
            self.assertIn("<html", str(call0["body_html"]).lower())
            self.assertEqual(call0["in_reply_to"], "<demo-prev-01@falegnamerianordest-demo.it>")
            self.assertTrue(call0["attachments"] and Path(call0["attachments"][0]).is_file())

            with mock.patch.object(
                preventivi_engine.email_tool,
                "create_draft",
                return_value={"ok": False, "error": "boom"},
            ):
                sl_fail = preventivi_engine.cmd_save_later(self.user_root, numero)
            self.assertFalse(sl_fail["imap_draft"]["ok"])
            self.assertTrue(any("IMAP Drafts" in w and "boom" in w for w in sl_fail["warnings"]))
        finally:
            if prev_keep is None:
                os.environ.pop("BACKOFFICE_DISABLE_LIVE_KEEP", None)
            else:
                os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = prev_keep
            if prev_imap is None:
                os.environ.pop("BACKOFFICE_DISABLE_LIVE_IMAP", None)
            else:
                os.environ["BACKOFFICE_DISABLE_LIVE_IMAP"] = prev_imap
            if prev_remote_q is None:
                os.environ.pop("BACKOFFICE_TODO_REMOTE_QUEUE", None)
            else:
                os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = prev_remote_q

    def test_user_repo_git_commit_identity_fallback_and_rebase_retry(self) -> None:
        import user_repo_git  # noqa: E402

        bare = self.root / "bare_git_fix.git"
        clone_a = self.root / "clone_a"
        clone_b = self.root / "clone_b"
        empty_global_cfg = self.root / "empty_gitconfig"
        empty_global_cfg.write_text("", encoding="utf-8")

        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "clone", str(bare), str(clone_a)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(clone_a), "config", "user.name", "Alice"], check=True)
        subprocess.run(["git", "-C", str(clone_a), "config", "user.email", "alice@demo.it"], check=True)
        (clone_a / "README.md").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(clone_a), "add", "."], check=True)
        subprocess.run(["git", "-C", str(clone_a), "commit", "-m", "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(clone_a), "push"], check=True, capture_output=True)

        subprocess.run(["git", "clone", str(bare), str(clone_b)], check=True, capture_output=True)
        for key in ("user.name", "user.email"):
            subprocess.run(["git", "-C", str(clone_b), "config", "--unset-all", key], capture_output=True)

        # Clone A avanza su origin/main così clone B è indietro (non-fast-forward)
        (clone_a / "ahead.txt").write_text("from A\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(clone_a), "add", "ahead.txt"], check=True)
        subprocess.run(["git", "-C", str(clone_a), "commit", "-m", "ahead"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(clone_a), "push"], check=True, capture_output=True)

        file_b = clone_b / "notifiche" / "todo_queue" / "tq_test.json"
        file_b.parent.mkdir(parents=True, exist_ok=True)
        file_b.write_text('{"ok": true}\n', encoding="utf-8")

        prev_global = os.environ.get("GIT_CONFIG_GLOBAL")
        prev_sys = os.environ.get("GIT_CONFIG_NOSYSTEM")
        try:
            os.environ["GIT_CONFIG_GLOBAL"] = str(empty_global_cfg)
            os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
            res = user_repo_git.commit_and_push_paths(
                clone_b,
                [file_b],
                "todo-queue: test",
                push=True,
            )
            self.assertTrue(res["ok"], msg=f"commit_and_push_paths failed: {res}")
            self.assertTrue(res["committed"])
            self.assertTrue(res["pushed"])
            log_out = subprocess.run(
                ["git", "--git-dir", str(bare), "log", "--oneline", "-n", "5"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertIn("ahead", log_out)
            self.assertIn("todo-queue: test", log_out)
        finally:
            if prev_global is None:
                os.environ.pop("GIT_CONFIG_GLOBAL", None)
            else:
                os.environ["GIT_CONFIG_GLOBAL"] = prev_global
            if prev_sys is None:
                os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
            else:
                os.environ["GIT_CONFIG_NOSYSTEM"] = prev_sys

    def test_enqueue_remote_todo_event_surfaces_git_push_failure(self) -> None:
        import user_repo_git  # noqa: E402

        prev_remote_q = os.environ.get("BACKOFFICE_TODO_REMOTE_QUEUE")
        try:
            os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = "1"
            fail_git = {
                "ok": False,
                "committed": True,
                "pushed": False,
                "reason": "git_push_failed",
                "stderr": "403 forbidden",
            }
            with mock.patch.object(user_repo_git, "commit_and_push_paths", return_value=fail_git):
                ev_res = todo_manager.enqueue_remote_todo_event(
                    self.user_root,
                    action="add",
                    item={"id": "t1", "ref": "PREV-2026-0003", "title": "Test"},
                    git_commit=True,
                    push=True,
                )
                self.assertFalse(ev_res["ok"])
                self.assertTrue(ev_res["queued_locally"])
                self.assertFalse(ev_res["git_pushed"])
                self.assertIn("403 forbidden", ev_res["git_error"])

                prov = todo_manager.get_provider(user_root=self.user_root)
                add_res = prov.add(title="Test push fallito", category="preventivo", ref="PREV-2026-0003")
                self.assertEqual(add_res["sync_status"], "queued_remote_push_failed")
                self.assertFalse(add_res["keep_sync"]["ok"])
        finally:
            if prev_remote_q is None:
                os.environ.pop("BACKOFFICE_TODO_REMOTE_QUEUE", None)
            else:
                os.environ["BACKOFFICE_TODO_REMOTE_QUEUE"] = prev_remote_q

    def test_presence_client_heartbeat_status_release_seq_and_fail_open(self) -> None:
        os.environ.pop("BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE", None)
        client = email_tool.CloudflareWorkerTransport(
            "__presence__",
            {"bridge_url": "https://example.workers.dev", "bridge_token": "super-secret-token-123456"},
        )
        calls = []

        def _fake_post(action, payload=None, timeout=5):
            calls.append((action, payload, timeout))
            if action == "presence_heartbeat":
                return {"ok": True, "kv_configured": True, "local_pc_active": True, "ttl_sec": payload["ttl_sec"]}
            if action == "presence_status":
                return {"ok": True, "kv_configured": True, "active": True, "local_pc_active": True}
            if action == "presence_release":
                return {"ok": True, "kv_configured": True, "released": True, "local_pc_active": False}
            if action == "seq_next":
                return {"ok": True, "kv_configured": True, "namespace": payload["namespace"], "value": 42}
            raise AssertionError(f"Unexpected action: {action}")

        with mock.patch.object(client, "_post", side_effect=_fake_post), \
             mock.patch.object(email_tool, "get_presence_client", return_value=client):
            hb = email_tool.bridge_presence_heartbeat(ttl_sec=15, meta={"host": "pc"})
            self.assertTrue(hb["ok"])
            self.assertEqual(hb["ttl_sec"], 60)  # clamped >= 60

            st = email_tool.bridge_presence_status()
            self.assertTrue(st["local_pc_active"])

            rel = email_tool.bridge_presence_release()
            self.assertTrue(rel["released"])

            sq = email_tool.bridge_seq_next("preventivi_2026", min_floor=10)
            self.assertEqual(sq["value"], 42)
            self.assertTrue(all(t == 5 for _, _, t in calls))

        # Fail-open se Worker va in timeout/errore: non blocca mai il remoto e redige token
        with mock.patch.object(client, "_post", side_effect=ConnectionError("timeout con super-secret-token-123456")), \
             mock.patch.object(email_tool, "get_presence_client", return_value=client):
            st_err = email_tool.bridge_presence_status()
            self.assertFalse(st_err["ok"])
            self.assertFalse(st_err["local_pc_active"])
            self.assertNotIn("super-secret-token-123456", st_err["error"])

    def test_remote_watcher_skips_imap_when_local_pc_active_and_resumes_on_release_or_ignore(self) -> None:
        bridge_state = self.root / "tg_presence_state"
        db_path = self.user_root / "runtime" / "w_presence.sqlite"
        fake_tr = _FakeWorkerTransport(
            messages_by_folder={
                "INBOX": [{"uid": "201", "in_reply_to": ""}],
            },
            raw_by_uid={
                "201": (
                    b"From: Mario Rossi <mario@falegnameria-demo.it>\r\n"
                    b"To: info@andreasergon.com\r\n"
                    b"Subject: Richiesta preventivo ufficio\r\n"
                    b"Message-ID: <msg-201@demo.it>\r\n\r\n"
                    b"Vorrei un preventivo.\r\n"
                )
            },
        )

        # 1. PC locale attivo -> poll_once remoto salta completamente IMAP
        with mock.patch.object(
            email_tool,
            "bridge_presence_status",
            return_value={"ok": True, "kv_configured": True, "local_pc_active": True, "expires_at": "2026-11-29T21:00:00Z"},
        ), mock.patch.object(email_tool, "get_transport") as m_get_tr:
            res_skip = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=db_path,
                remote_telegram=True,
                bridge_state_dir=bridge_state,
            )
            self.assertTrue(res_skip["ok"])
            self.assertTrue(res_skip.get("skipped_presence"))
            self.assertEqual(res_skip["total_scanned"], 0)
            self.assertFalse(m_get_tr.called)

        # 2. PC locale inattivo -> poll_once remoto esegue il poll IMAP
        with mock.patch.object(
            email_tool,
            "bridge_presence_status",
            return_value={"ok": True, "kv_configured": True, "local_pc_active": False},
        ), mock.patch.object(email_tool, "get_transport", return_value=("netsons_andrea", {"drafts_folder": "Drafts"}, fake_tr)):
            res_run = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=db_path,
                remote_telegram=True,
                bridge_state_dir=bridge_state,
            )
            self.assertTrue(res_run["ok"])
            self.assertFalse(res_run.get("skipped_presence", False))
            self.assertGreaterEqual(len(fake_tr.search_calls), 1)

        # 3. Con ignore_presence=True esegue comunque IMAP anche se PC attivo
        with mock.patch.object(
            email_tool,
            "bridge_presence_status",
            return_value={"ok": True, "kv_configured": True, "local_pc_active": True},
        ) as m_ps, mock.patch.object(email_tool, "get_transport", return_value=("netsons_andrea", {"drafts_folder": "Drafts"}, fake_tr)):
            res_ign = backoffice_watcher.poll_once(
                user_root=self.user_root,
                state_db=db_path,
                remote_telegram=True,
                bridge_state_dir=bridge_state,
                ignore_presence=True,
            )
            self.assertTrue(res_ign["ok"])
            self.assertFalse(m_ps.called)

    def test_notifications_ui_presence_handoff_and_zerotech_html(self) -> None:
        store = WatcherStateStore(self.user_root / "runtime" / "ui_presence.sqlite")
        rules_path = self.user_root / "config" / "watcher_rules.json"
        handoff_calls = []
        state_ref = {"local_email_paused": False, "handoff_active": False, "kv_configured": True}

        def _on_toggle(paused: bool):
            handoff_calls.append(paused)
            state_ref["local_email_paused"] = bool(paused)
            state_ref["handoff_active"] = bool(paused)
            return {"ok": True, "local_email_paused": bool(paused), "handoff_active": bool(paused)}

        srv = NotificationsUIServer(
            store=store,
            rules_path=rules_path,
            user_root=self.user_root,
            on_toggle_presence=_on_toggle,
            get_presence_state=lambda: dict(state_ref),
        )
        base_url = srv.start()
        try:
            with urllib.request.urlopen(base_url, timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
                html_lower = html_txt.lower()
                self.assertIn("presenceHandoffBtn", html_txt)
                self.assertIn("Monitoraggio attivo", html_txt)
                self.assertIn("Telegram (fuori ufficio)", html_txt)
                self.assertIn("Passa le notifiche email a Telegram", html_txt)
                self.assertIn("api/presence/handoff", html_txt)
                self.assertNotIn(":3016", html_txt)
                self.assertNotIn("Copia prompt", html_txt)
                self.assertNotIn("Trigger attivi", html_txt)
                self.assertNotIn("Visualizza Bozza Email", html_txt)
                for forbidden in (":3055", ":9223", "sidecar", "sqlite", "minibrowser", "floating composer", "subagent"):
                    self.assertNotIn(forbidden, html_lower)

            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st0 = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(st0["presence"]["local_email_paused"])
                self.assertTrue(st0["presence"]["kv_configured"])

            req = urllib.request.Request(
                f"{base_url}api/presence/handoff",
                data=json.dumps({"paused": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                res_h = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(res_h["ok"])
                self.assertTrue(res_h["handoff_active"])

            with urllib.request.urlopen(f"{base_url}api/state", timeout=5) as resp:
                st1 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(st1["presence"]["local_email_paused"])
                self.assertTrue(st1["presence"]["handoff_active"])

            req_resume = urllib.request.Request(
                f"{base_url}api/presence/handoff",
                data=json.dumps({"paused": False}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_resume, timeout=5) as resp:
                res_r = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(res_r["ok"])
                self.assertFalse(res_r["handoff_active"])
            self.assertEqual(handoff_calls, [True, False])
        finally:
            srv.stop()

    def test_next_preventivo_number_kv_and_remote_fallback(self) -> None:
        import sqlite3
        import tools.runtime_env  # noqa: F401

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE preventivi (id INTEGER PRIMARY KEY, numero TEXT)")
        conn.execute("INSERT INTO preventivi (numero) VALUES ('PREV-2026-0005')")

        # 1. Con KV mockato attivo -> chiama seq_next con min_floor=5
        os.environ.pop("BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE", None)
        os.environ.pop("BACKOFFICE_DISABLE_LIVE_IMAP", None)
        with mock.patch.object(
            email_tool,
            "bridge_seq_next",
            return_value={"ok": True, "kv_configured": True, "namespace": "preventivi_2026", "value": 6},
        ) as m_seq:
            n_kv = preventivi_engine.next_preventivo_number(conn, prefix="PREV", year=2026)
            self.assertEqual(n_kv, "PREV-2026-0006")
            m_seq.assert_called_once_with("preventivi_2026", min_floor=5)

        # 2. Senza KV in VM remota -> suffisso dedicato PREV-2026-M0001 (evita collisione con PREV-2026-0006 locale)
        with mock.patch.object(email_tool, "bridge_seq_next", return_value={"ok": True, "kv_configured": False, "value": None}), \
             mock.patch("runtime_env.is_remote_linux_vm", return_value=True), \
             mock.patch("tools.runtime_env.is_remote_linux_vm", return_value=True):
            n_rem = preventivi_engine.next_preventivo_number(conn, prefix="PREV", year=2026)
            self.assertEqual(n_rem, "PREV-2026-M0001")

            # Con prefisso_numero_remoto esplicito in config
            n_rem_pref = preventivi_engine.next_preventivo_number(
                conn,
                prefix="PREV",
                year=2026,
                config={"prefisso_numero_remoto": "PREV-M"},
            )
            self.assertEqual(n_rem_pref, "PREV-M-2026-0001")

        # 3. Senza KV in locale -> seq locale standard PREV-2026-0006
        with mock.patch.object(email_tool, "bridge_seq_next", return_value={"ok": False, "kv_configured": False, "value": None}), \
             mock.patch("runtime_env.is_remote_linux_vm", return_value=False), \
             mock.patch("tools.runtime_env.is_remote_linux_vm", return_value=False):
            n_loc = preventivi_engine.next_preventivo_number(conn, prefix="PREV", year=2026)
            self.assertEqual(n_loc, "PREV-2026-0006")
        conn.close()

    def test_provision_worker_renders_kv_namespace_binding(self) -> None:
        from infra.cloudflare_mail_bridge import provision_worker

        toml_no_kv = provision_worker.render_wrangler_toml("mail-bridge-demo", "mail.demo.it", True)
        self.assertNotIn("BRIDGE_STATE_KV", toml_no_kv)

        toml_with_kv = provision_worker.render_wrangler_toml(
            "mail-bridge-demo",
            "mail.demo.it",
            True,
            kv_namespace_id="kv_1234567890abcdef",
        )
        self.assertIn("[[kv_namespaces]]", toml_with_kv)
        self.assertIn('binding = "BRIDGE_STATE_KV"', toml_with_kv)
        self.assertIn('id = "kv_1234567890abcdef"', toml_with_kv)

        with self.assertRaises(ValueError):
            provision_worker.validate_kv_namespace_id('bad"\n[vars]')


if __name__ == "__main__":
    unittest.main()
