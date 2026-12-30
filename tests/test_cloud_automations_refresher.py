#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit test per tools/cloud_automations_refresher.py (state machine 0-token)."""

from __future__ import annotations

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

SUITE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = SUITE_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import cloud_automations_refresher as car  # noqa: E402


def _make_user_root(tmp: str, with_telegram: bool = True) -> Path:
    root = Path(tmp) / "user_root"
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "runtime").mkdir(parents=True, exist_ok=True)
    profile = {"canali_comunicazione": {}}
    if with_telegram:
        profile["canali_comunicazione"]["telegram"] = {
            "enabled": True,
            "mode": "single_bot",
            "bot_username": "test_bo_bot",
        }
    (root / "config" / "profilo_azienda.json").write_text(
        json.dumps(profile, ensure_ascii=False), encoding="utf-8"
    )
    return root


class TestCloudAutomationsRefresher(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = _make_user_root(self._tmp.name, with_telegram=True)
        self.base_now = datetime.datetime(2026, 12, 23, 21, 0, 0, tzinfo=datetime.timezone.utc)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_telegram_not_configured_skips_without_browser(self) -> None:
        no_tg = _make_user_root(self._tmp.name + "_notg", with_telegram=False)
        called = False

        def runner(**_kw):
            nonlocal called
            called = True
            return {"ok": True, "status": "refreshed_ok"}

        res = car.evaluate_for_watcher(user_root=no_tg, now_dt=self.base_now, browser_runner=runner)
        self.assertTrue(res["skipped"])
        self.assertEqual(res["reason"], "telegram_not_configured")
        self.assertFalse(called)

    def test_refreshed_ok_and_not_due_and_reset_notification(self) -> None:
        sp = car.get_state_path(self.user_root)
        st = car.default_state()
        st["last_notify_event_id"] = 42
        st["consecutive_failures"] = 2
        car.save_state_atomic(sp, st)

        res1 = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now,
            browser_runner=lambda **_kw: {
                "ok": True,
                "status": "refreshed_ok",
                "toast_text": "Refreshed credentials for all automations.",
                "account_email": "test@example.com",
            },
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["status"], "refreshed_ok")
        self.assertEqual(res1["reset_notification_event_id"], 42)
        self.assertFalse(res1["should_notify"])

        # Entro 6 giorni -> not_due (zero chiamate browser)
        called = False

        def should_not_run(**_kw):
            nonlocal called
            called = True
            return {"ok": True, "status": "refreshed_ok"}

        res2 = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now + datetime.timedelta(days=5, hours=23),
            browser_runner=should_not_run,
        )
        self.assertTrue(res2["skipped"])
        self.assertEqual(res2["reason"], "not_due")
        self.assertFalse(called)

        # Dopo 6 giorni -> dovuto di nuovo
        res3 = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now + datetime.timedelta(days=6),
            browser_runner=lambda **_kw: {"ok": True, "status": "refreshed_ok_http"},
        )
        self.assertTrue(res3["ok"])
        self.assertFalse(res3["skipped"])
        self.assertEqual(res3["status"], "refreshed_ok_http")

    def test_all_paused_suspends_and_auto_resumes_via_kv(self) -> None:
        res1 = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now,
            browser_runner=lambda **_kw: {"ok": True, "status": "all_paused", "total_automations": 4, "remote_active": 0},
        )
        self.assertTrue(res1["ok"])
        self.assertTrue(res1["paused_by_user"])
        self.assertFalse(res1["should_notify"])

        # 13h dopo, KV offline -> resta sospeso senza aprire browser
        res2 = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now + datetime.timedelta(hours=13),
            kv_checker=lambda: {"ok": True, "active": False},
            browser_runner=lambda **_kw: self.fail("Il browser non deve aprirsi mentre paused_by_user e KV inattivo"),
        )
        self.assertTrue(res2["skipped"])
        self.assertEqual(res2["reason"], "paused_by_user")

        # 26h dopo, KV attivo -> auto-resume ed esegue refresh!
        res3 = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now + datetime.timedelta(hours=26),
            kv_checker=lambda: {"ok": True, "active": True},
            browser_runner=lambda **_kw: {"ok": True, "status": "refreshed_ok", "toast_text": "Refreshed credentials for all automations."},
        )
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["status"], "refreshed_ok")
        self.assertFalse(car.load_state(car.get_state_path(self.user_root))["paused_by_user"])

    def test_no_automations_found_kv_offline_vs_online(self) -> None:
        # KV offline -> paused_by_user silenzioso
        res_off = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now,
            kv_checker=lambda: {"ok": True, "active": False},
            browser_runner=lambda **_kw: {"ok": False, "status": "no_automations_found", "total_automations": 0},
        )
        self.assertTrue(res_off["ok"])
        self.assertTrue(res_off["paused_by_user"])
        self.assertFalse(res_off["should_notify"])

        # Nuovo user_root con KV attivo -> trattato come anomalia wrong_account
        other_root = _make_user_root(self._tmp.name + "_kvon", with_telegram=True)
        res_on = car.evaluate_for_watcher(
            user_root=other_root,
            now_dt=self.base_now,
            kv_checker=lambda: {"ok": True, "active": True},
            browser_runner=lambda **_kw: {"ok": False, "status": "no_automations_found", "total_automations": 0},
        )
        self.assertFalse(res_on["ok"])
        self.assertEqual(res_on["status"], "wrong_account")
        self.assertEqual(res_on["consecutive_failures"], 1)

    def test_retry_backoff_notify_and_cooldown(self) -> None:
        fail_runner = lambda **_kw: {"ok": False, "status": "toast_not_confirmed"}

        r1 = car.evaluate_for_watcher(user_root=self.user_root, now_dt=self.base_now, browser_runner=fail_runner)
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["consecutive_failures"], 1)
        self.assertFalse(r1["should_notify"])

        # Prima dei 30 min -> retry_backoff
        r_wait = car.evaluate_for_watcher(
            user_root=self.user_root,
            now_dt=self.base_now + datetime.timedelta(minutes=10),
            browser_runner=fail_runner,
        )
        self.assertTrue(r_wait["skipped"])
        self.assertEqual(r_wait["reason"], "retry_backoff")

        # 2° fallimento a +35 min
        t2 = self.base_now + datetime.timedelta(minutes=35)
        r2 = car.evaluate_for_watcher(user_root=self.user_root, now_dt=t2, browser_runner=fail_runner)
        self.assertEqual(r2["consecutive_failures"], 2)
        self.assertFalse(r2["should_notify"])

        # 3° fallimento a +160 min -> notifica Zero-Tech con URL esatto
        t3 = t2 + datetime.timedelta(minutes=125)
        r3 = car.evaluate_for_watcher(user_root=self.user_root, now_dt=t3, browser_runner=fail_runner)
        self.assertEqual(r3["consecutive_failures"], 3)
        self.assertTrue(r3["should_notify"])
        self.assertEqual(r3["action_url"], car.AUTOMATIONS_URL)
        self.assertIn("Refresh all credentials", r3["notification_body"])
        car.mark_watcher_notified(Path(r3["state_path"]), 99, now_dt=t3)

        # 4° fallimento entro cooldown 24h -> NO doppia notifica
        t4 = t3 + datetime.timedelta(hours=5)
        r4 = car.evaluate_for_watcher(user_root=self.user_root, now_dt=t4, browser_runner=fail_runner)
        self.assertFalse(r4["should_notify"])

        # 5° fallimento dopo 25h -> notifica nuovamente
        t5 = t3 + datetime.timedelta(hours=25)
        r5 = car.evaluate_for_watcher(user_root=self.user_root, now_dt=t5, browser_runner=fail_runner)
        self.assertTrue(r5["should_notify"])

    def test_watcher_integration_records_and_resets_notification(self) -> None:
        import logging
        from unittest import mock

        if str(SUITE_ROOT) not in sys.path:
            sys.path.insert(0, str(SUITE_ROOT))
        from tools.watcher import backoffice_watcher as bw
        from tools.watcher.state_store import WatcherStateStore

        db_path = self.user_root / "runtime" / "watcher_test.sqlite"
        store = WatcherStateStore(db_path)
        logger = logging.getLogger("test_cloud_auto_refresh")
        logger.addHandler(logging.NullHandler())

        fail_runner = lambda **_kw: {"ok": False, "status": "login_required"}
        with mock.patch.object(bw, "_send_or_defer_toast") as mock_toast:
            # 1° tentativo: backoff, nessuna notifica
            r1 = bw.run_cloud_automations_refresh_check(
                self.user_root,
                store,
                {"cloud_automations_refresh": {"enabled": True, "max_retries": 2}, "quiet_hours": {"enabled": False}},
                logger,
                force=True,
                browser_runner=fail_runner,
            )
            self.assertFalse(r1["should_notify"])
            mock_toast.assert_not_called()

            # 2° tentativo: raggiunge soglia -> crea evento notify_only nel store
            r2 = bw.run_cloud_automations_refresh_check(
                self.user_root,
                store,
                {"cloud_automations_refresh": {"enabled": True, "max_retries": 2}, "quiet_hours": {"enabled": False}},
                logger,
                force=True,
                browser_runner=fail_runner,
            )
            self.assertTrue(r2["should_notify"])
            mock_toast.assert_called_once()
            ev_id = int(r2["event_id"])
            ev = store.get_event(ev_id)
            self.assertIsNotNone(ev)
            self.assertEqual(ev["source"], "cloud_automations_refresh")
            self.assertEqual(ev["action"], "notify_only")
            self.assertEqual(ev["status"], "unread")
            self.assertEqual(ev["payload"]["cloud_automations_refresh"]["action_url"], car.AUTOMATIONS_URL)

            # Successo successivo -> archivia automaticamente la vecchia notifica
            ok_runner = lambda **_kw: {
                "ok": True,
                "status": "refreshed_ok",
                "toast_text": "Refreshed credentials for all automations.",
            }
            r3 = bw.run_cloud_automations_refresh_check(
                self.user_root,
                store,
                {"cloud_automations_refresh": {"enabled": True, "max_retries": 2}},
                logger,
                force=True,
                browser_runner=ok_runner,
            )
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["reset_notification_event_id"], ev_id)
            ev_after = store.get_event(ev_id)
            self.assertEqual(ev_after["status"], "read")

    def test_default_browser_runner_uses_resolved_node_exe_and_python_env(self) -> None:
        from unittest import mock

        fake_node = r"C:\Users\Test\AppData\Roaming\fnm\aliases\default\node.exe"
        fake_proc = mock.Mock(
            stdout=json.dumps({"ok": True, "status": "dry_run_ready"}),
            stderr="",
            returncode=0,
        )
        with mock.patch.object(car.workspace_paths, "resolve_node_exe", return_value=fake_node) as mock_res, \
             mock.patch.object(car.subprocess, "run", return_value=fake_proc) as mock_run:
            res = car._default_browser_runner(url=car.AUTOMATIONS_URL, dry_run=True)

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "dry_run_ready")
        mock_res.assert_called_once_with("node")
        mock_run.assert_called_once()
        cmd = mock_run.call_args.args[0]
        kwargs = mock_run.call_args.kwargs
        self.assertEqual(cmd[0], fake_node)
        self.assertIn("--dry-run", cmd)
        self.assertIn("env", kwargs)
        self.assertTrue(kwargs["env"].get("BACKOFFICE_PYTHON"))

    def test_default_browser_runner_returns_node_missing_when_unresolved(self) -> None:
        from unittest import mock

        with mock.patch.object(car.workspace_paths, "resolve_node_exe", return_value=None) as mock_res, \
             mock.patch.object(car.subprocess, "run") as mock_run:
            res = car._default_browser_runner(url=car.AUTOMATIONS_URL, dry_run=False)

        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "node_missing")
        mock_res.assert_called_once_with("node")
        mock_run.assert_not_called()

    def test_notification_ui_single_chrome_backoffice_button(self) -> None:
        ui_path = SUITE_ROOT / "tools" / "watcher" / "notifications_ui.py"
        src = ui_path.read_text(encoding="utf-8")

        start = src.index("function renderCloudAutomationsRefreshDetail(ev) {")
        end = src.index("function renderDetail(ev, baseArchiveUrl) {", start)
        fn_block = src[start:end]

        self.assertEqual(fn_block.count("openInChromeBackOffice("), 1)
        self.assertNotIn('target="_blank"', fn_block)
        self.assertIn('class="btn-primary"', fn_block)
        self.assertIn("data-cb-url=", fn_block)
        self.assertNotIn("Apri nel browser dedicato", fn_block)
        self.assertEqual(fn_block.count("copyActionLink("), 1)
        self.assertIn("data-copy-url=", fn_block)
        self.assertIn("svgIcon('copy')", fn_block)
        self.assertIn("Copia link", fn_block)

        hosts_start = src.index('"chrome_backoffice_hosts": sorted({')
        hosts_end = src.index("})", hosts_start)
        hosts_block = src[hosts_start:hosts_end]
        self.assertIn('"antigravity.google.com"', hosts_block)

    def test_resolve_node_exe_ignores_antigravity_electron_and_finds_portable(self) -> None:
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            fake_engine = Path(td) / "engine"
            portable_dir = fake_engine / "installer" / "packages" / "node_portable"
            portable_dir.mkdir(parents=True, exist_ok=True)
            portable_node = portable_dir / "node.exe"
            portable_node.write_text("", encoding="utf-8")

            fake_electron = Path(td) / "Antigravity.exe"
            fake_electron.write_text("", encoding="utf-8")

            clean_env = {
                "PATH": "",
                "BACKOFFICE_NODE_EXE": str(fake_electron),
                "APPDATA": str(Path(td) / "empty_appdata"),
                "LOCALAPPDATA": str(Path(td) / "empty_localappdata"),
                "ProgramFiles": str(Path(td) / "empty_pf"),
                "ProgramFiles(x86)": str(Path(td) / "empty_pfx86"),
                "ProgramData": str(Path(td) / "empty_pd"),
                "USERPROFILE": str(Path(td) / "empty_home"),
            }
            with mock.patch.dict(os.environ, clean_env, clear=True), \
                 mock.patch.object(car.workspace_paths.shutil, "which", return_value=None), \
                 mock.patch.object(car.workspace_paths, "get_engine_root", return_value=fake_engine):
                resolved = car.workspace_paths.resolve_node_exe("node")

        self.assertIsNotNone(resolved)
        self.assertNotEqual(Path(resolved or "").name.lower(), "antigravity.exe")
        if sys.platform == "win32":
            self.assertEqual(Path(resolved or ""), portable_node)

    def test_watcher_launch_mjs_guards_process_execpath(self) -> None:
        launch_path = (
            SUITE_ROOT
            / ".agents"
            / "plugins"
            / "backoffice-suite"
            / "sidecars"
            / "backoffice_watcher"
            / "launch.mjs"
        )
        src = launch_path.read_text(encoding="utf-8")
        self.assertIn("isRealNodeExec", src)
        self.assertIn("execBase === 'node' || execBase === 'node.exe'", src)
        self.assertNotIn("BACKOFFICE_NODE_EXE: (process.env.BACKOFFICE_NODE_EXE || '').trim() || process.execPath", src)


if __name__ == "__main__":
    unittest.main()
