#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari per:
1. Timezone Europe/Rome in ScheduledTaskSensor (anti-shift UTC su uVM Linux).
2. Prompt Zero-Loss (_build_agent_task_prompt: action_prompt + notes + user_request + Zero Pop-up + R14).
3. Deduplica cross-host KV (fired_scheduled_tasks) + callback remoto in poll_proactive_once.
4. State machine offline-resilient (check_agent_runtime_ready, pending_retry_events).
5. todo_manager --user-request (add / update / consume_remote_queue).
6. telegram_shift_relay acquire/release/status gestione automatica remote_watcher.
7. notifications_ui _handle_open_chrome_backoffice (validazione URL + routing WhatsApp vs ChromeBackOffice).
8. whatsapp_tool draft CLI (default hidden, --show visibile, sent=False).
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import backoffice_watcher as bw  # noqa: E402
import notifications_ui as nui  # noqa: E402
import telegram_shift_relay as tsr  # noqa: E402
import todo_manager as tm  # noqa: E402
import whatsapp_tool as wt  # noqa: E402
from sensors import scheduled_task_sensor as sts  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402


class TestProactiveResilienceAndWhatsApp(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["BACKOFFICE_DISABLE_AUTO_GIT_PUSH"] = "1"
        os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self.tmp.name) / "user_root"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "data").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        (self.user_root / "notifiche").mkdir(parents=True, exist_ok=True)
        self.store = WatcherStateStore(self.user_root / "runtime" / "watcher_state.sqlite")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_timezone_rome_from_utc_clock(self) -> None:
        # 2026-12-10 08:05 UTC == 09:05 Europe/Rome (CET, +1)
        utc_winter = datetime.datetime(2026, 12, 10, 8, 5, 0, tzinfo=datetime.timezone.utc)
        rome_winter = sts._resolve_proactive_now("Europe/Rome", utc_now=utc_winter)
        self.assertEqual(rome_winter, datetime.datetime(2026, 12, 10, 9, 5, 0))
        self.assertIsNone(rome_winter.tzinfo)

        # 2026-07-10 07:05 UTC == 09:05 Europe/Rome (CEST, +2)
        utc_summer = datetime.datetime(2026, 7, 10, 7, 5, 0, tzinfo=datetime.timezone.utc)
        rome_summer = sts._resolve_proactive_now("Europe/Rome", utc_now=utc_summer)
        self.assertEqual(rome_summer, datetime.datetime(2026, 7, 10, 9, 5, 0))

    def test_europe_rome_fallback_tz_no_recursion_and_dst_transitions(self) -> None:
        tz = sts._EuropeRomeFallbackTZ()
        # Winter CET (+1): 2026-12-13 18:05 UTC -> 19:05 CET
        dt_w = datetime.datetime(2026, 12, 13, 18, 5, 0, tzinfo=datetime.timezone.utc).astimezone(tz)
        self.assertEqual((dt_w.hour, dt_w.minute, dt_w.tzname()), (19, 5, "CET"))
        self.assertEqual(dt_w.utcoffset(), datetime.timedelta(hours=1))
        self.assertEqual(dt_w.dst(), datetime.timedelta(hours=0))
        self.assertAlmostEqual(
            datetime.datetime(2026, 12, 13, 19, 5, 0, tzinfo=tz).timestamp(),
            datetime.datetime(2026, 12, 13, 18, 5, 0, tzinfo=datetime.timezone.utc).timestamp(),
            places=2,
        )

        # Summer CEST (+2): 2026-07-10 07:05 UTC -> 09:05 CEST
        dt_s = datetime.datetime(2026, 7, 10, 7, 5, 0, tzinfo=datetime.timezone.utc).astimezone(tz)
        self.assertEqual((dt_s.hour, dt_s.minute, dt_s.tzname()), (9, 5, "CEST"))
        self.assertEqual(dt_s.utcoffset(), datetime.timedelta(hours=2))
        self.assertEqual(dt_s.dst(), datetime.timedelta(hours=1))

        # Spring forward 2026-03-29: 00:59 UTC -> 01:59 CET; 01:00 UTC -> 03:00 CEST
        dt_pre_dst = datetime.datetime(2026, 3, 29, 0, 59, 0, tzinfo=datetime.timezone.utc).astimezone(tz)
        dt_post_dst = datetime.datetime(2026, 3, 29, 1, 0, 0, tzinfo=datetime.timezone.utc).astimezone(tz)
        self.assertEqual((dt_pre_dst.hour, dt_pre_dst.minute, dt_pre_dst.tzname()), (1, 59, "CET"))
        self.assertEqual((dt_post_dst.hour, dt_post_dst.minute, dt_post_dst.tzname()), (3, 0, "CEST"))

        # Fall back 2026-10-25: 00:30 UTC -> 02:30 CEST (fold=0); 01:30 UTC -> 02:30 CET (fold=1)
        dt_fb0 = datetime.datetime(2026, 10, 25, 0, 30, 0, tzinfo=datetime.timezone.utc).astimezone(tz)
        dt_fb1 = datetime.datetime(2026, 10, 25, 1, 30, 0, tzinfo=datetime.timezone.utc).astimezone(tz)
        self.assertEqual((dt_fb0.hour, dt_fb0.minute, dt_fb0.fold, dt_fb0.tzname()), (2, 30, 0, "CEST"))
        self.assertEqual((dt_fb1.hour, dt_fb1.minute, dt_fb1.fold, dt_fb1.tzname()), (2, 30, 1, "CET"))

    def test_zero_loss_prompt_includes_action_prompt_notes_and_user_request(self) -> None:
        item = {
            "id": "todo_test_eva",
            "title": "Invia messaggio a Eva Moschion",
            "action_prompt": "Prepara il messaggio WhatsApp per Eva Moschion.",
            "notes": "Ciao Eva, ieri ho fatto l'operazione al ginocchio. Saltiamo questa settimana?",
            "user_request": "Non inviare, prepara solo la bozza e lascia a me l'invio.",
            "expected_output": "reminder",
        }
        prompt = sts._build_agent_task_prompt(item, "2026-12-10T09:00:00")
        self.assertIn("Prepara il messaggio WhatsApp per Eva Moschion.", prompt)
        self.assertIn("Ciao Eva, ieri ho fatto l'operazione al ginocchio.", prompt)
        self.assertIn("Non inviare, prepara solo la bozza e lascia a me l'invio.", prompt)
        self.assertIn("POLICY ZERO POP-UP", prompt)
        self.assertIn("REGOLA 14 WEB APP AUTENTICATE", prompt)

    def test_todo_manager_user_request_and_pending_state(self) -> None:
        prov = tm.get_provider(provider_override="local_json", user_root=self.user_root)
        res = prov.add(
            title="Scrivi a Eva",
            trigger_at="2026-12-10T09:00:00",
            action_mode="agent_task",
            action_prompt="Prepara messaggio WhatsApp",
            notes="Testo completo esatto",
            user_request="Non inviare mai in automatico",
        )
        tid = res["item"]["id"]
        self.assertEqual(res["item"]["user_request"], "Non inviare mai in automatico")

        # Sensor emette segnale e imposta execution_state="pending" (non "running")
        sensor = sts.ScheduledTaskSensor(
            user_root=self.user_root,
            store=self.store,
            now_dt=datetime.datetime(2026, 12, 10, 9, 5, 0),
        )
        out = sensor.poll()
        self.assertEqual(len(out["signals"]), 1)
        items_after = prov.list_items(status_filter="open")
        target = next(it for it in items_after if it["id"] == tid)
        self.assertEqual(target["execution_state"], "pending")

        # Anche deferred_offline e retry_pending restano visibili in list_scheduled()
        prov.update_item(tid, {"execution_state": "deferred_offline"}, sync_remote_snapshot=False)
        sched = prov.list_scheduled()
        self.assertTrue(any(it["id"] == tid for it in sched))

    def test_kv_dedup_skips_already_fired_remote_task(self) -> None:
        prov = tm.get_provider(provider_override="local_json", user_root=self.user_root)
        res = prov.add(
            title="Terapia mattina",
            trigger_at="2026-12-10T07:30:00",
            action_mode="remind_only",
        )
        ext_id = f"sched:{res['item']['id']}:2026-12-10T07:30:00"
        with mock.patch.object(bw, "_load_remote_fired_scheduled_ids", return_value={ext_id: 1700000000.0}):
            out = bw.poll_proactive_once(
                user_root=self.user_root,
                store=self.store,
                rules_cfg={"proactive": {"scheduled_tasks": {"enabled": True}}},
                dry_run=False,
                no_notify=True,
                now_dt=datetime.datetime(2026, 12, 10, 8, 5, 0),
            )
        self.assertEqual(out["matched_or_notified"], 0)
        evs = self.store.recent_events(limit=5)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["wakeup_status"], "handled_remote")
        # Non deve aver mutato todo_backlog.json per un evento gia gestito da remoto su KV
        reloaded = next(it for it in prov.list_items(status_filter="all") if it["id"] == res["item"]["id"])
        self.assertEqual(reloaded["execution_state"], "scheduled")
        self.assertIsNone(reloaded["last_triggered_at"])

    def test_todo_manager_load_backlog_falls_back_to_bak_on_corrupt_json(self) -> None:
        prov = tm.get_provider(provider_override="local_json", user_root=self.user_root)
        prov.add(title="Task valido 1", trigger_at="2026-12-12T10:00:00", action_mode="remind_only")
        prov.add(title="Task valido 2", trigger_at="2026-12-12T12:00:00", action_mode="remind_only")
        self.assertTrue(Path(f"{prov.backlog_path}.bak").is_file())
        prov.backlog_path.write_text('{\n<<<<<<< HEAD\n"items": []\n=======\n}\n', encoding="utf-8")
        items = prov.list_items(status_filter="open")
        self.assertGreaterEqual(len(items), 1)
        self.assertTrue(any(it["title"] == "Task valido 1" for it in items))

    def test_user_repo_git_aborts_conflicted_rebase_and_guards_git_in_progress(self) -> None:
        import subprocess
        import user_repo_git as urg  # type: ignore

        base = Path(self.tmp.name) / "git_conflict_test"
        bare = base / "remote.git"
        repo_a = base / "repo_a"
        repo_b = base / "repo_b"
        base.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
        subprocess.run(["git", "clone", str(bare), str(repo_a)], check=True, capture_output=True)
        for k, v in (("user.name", "Test"), ("user.email", "test@local")):
            subprocess.run(["git", "-C", str(repo_a), "config", k, v], check=True, capture_output=True)
        (repo_a / "todo.json").write_text('{"v": 1}\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_a), "add", "todo.json"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_a), "commit", "-m", "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_a), "push", "-u", "origin", "HEAD"], check=True, capture_output=True)

        subprocess.run(["git", "clone", str(bare), str(repo_b)], check=True, capture_output=True)
        for k, v in (("user.name", "Test"), ("user.email", "test@local")):
            subprocess.run(["git", "-C", str(repo_b), "config", k, v], check=True, capture_output=True)

        # Remote (repo_a) pushes v=2
        (repo_a / "todo.json").write_text('{"v": 2}\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(repo_a), "commit", "-am", "remote v2"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_a), "push"], check=True, capture_output=True)

        # Local (repo_b) writes conflicting v=3 and calls commit_and_push_paths
        (repo_b / "todo.json").write_text('{"v": 3}\n', encoding="utf-8")
        res = urg.commit_and_push_paths(repo_b, ["todo.json"], message="local v3", push=True, timeout=15)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("rebase_aborted"))
        self.assertFalse(urg._is_git_in_progress(repo_b))
        self.assertNotIn("<<<<<<<", (repo_b / "todo.json").read_text(encoding="utf-8"))

        # Simulate git_in_progress marker -> commit_and_push_paths must skip safely
        gdir = urg._resolve_git_dir(repo_b)
        assert gdir is not None
        (gdir / "rebase-merge").mkdir(exist_ok=True)
        try:
            res_skip = urg.commit_and_push_paths(repo_b, ["todo.json"], message="should skip", push=False)
            self.assertFalse(res_skip["ok"])
            self.assertTrue(res_skip["skipped"])
            self.assertEqual(res_skip["reason"], "git_in_progress")
        finally:
            (gdir / "rebase-merge").rmdir()

    def test_state_store_pending_retry_events(self) -> None:
        ev1, _ = self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id="sched:t1:2026-12-10T09:00:00",
            title="Task offline",
            action="notify_and_wakeup",
            wakeup_status="deferred_offline",
        )
        ev2, _ = self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id="sched:t2:2026-12-10T09:00:00",
            title="Task retry",
            action="notify_and_wakeup",
            wakeup_status="retry_pending",
        )
        self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id="sched:t3:2026-12-10T09:00:00",
            title="Task done",
            action="notify_and_wakeup",
            wakeup_status="triggered",
        )
        pending = self.store.pending_retry_events(limit=10)
        self.assertEqual([e["id"] for e in pending], [ev1, ev2])

    def test_telegram_shift_relay_manages_remote_watcher(self) -> None:
        st_dir = Path(self.tmp.name) / "tg_state"
        dt_dir = Path(self.tmp.name) / "tg_data"
        st_dir.mkdir(parents=True, exist_ok=True)
        dt_dir.mkdir(parents=True, exist_ok=True)
        with (
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True, "returncode": 0}),
            mock.patch.object(tsr, "_start_remote_watcher", return_value={"ok": True, "started": True, "pid": 4242}) as m_start,
            mock.patch.object(tsr, "_stop_remote_watcher", return_value={"ok": True, "stopped": True, "pid": 4242}) as m_stop,
        ):
            rc, acq = tsr.run_acquire(
                state_dir=st_dir,
                data_dir=dt_dir,
                duration_minutes=30,
                no_cf=True,
                no_start_poller=False,
            )
            self.assertEqual(rc, 0)
            self.assertTrue(acq["ok"])
            self.assertEqual(acq["remote_watcher"]["pid"], 4242)
            m_start.assert_called_once()

            rc_r, rel = tsr.run_release(
                state_dir=st_dir,
                data_dir=dt_dir,
                no_cf=True,
                skip_telegram_ack=True,
            )
            self.assertEqual(rc_r, 0)
            self.assertTrue(rel["remote_watcher_stop"]["stopped"])
            m_stop.assert_called_once()

    def test_notifications_ui_open_chrome_backoffice_validation_and_routing(self) -> None:
        srv = nui.NotificationsUIServer(
            store=self.store,
            rules_path=self.user_root / "config" / "watcher_rules.json",
            user_root=self.user_root,
            dry_run=True,
        )
        bad = srv._handle_open_chrome_backoffice({"url": "javascript:alert(1)"})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["http_status"], 400)

        wa = srv._handle_open_chrome_backoffice({
            "url": "https://web.whatsapp.com/send?phone=39335287087&text=Ciao%20Eva"
        })
        self.assertTrue(wa["ok"])
        self.assertEqual(wa["mode"], "whatsapp_draft")
        self.assertEqual(wa["phone"], "39335287087")

        keep = srv._handle_open_chrome_backoffice({"url": "https://keep.google.com/"})
        self.assertTrue(keep["ok"])
        self.assertEqual(keep["mode"], "chrome_backoffice")

    def test_whatsapp_tool_draft_cli_hidden_vs_show(self) -> None:
        parser = wt.build_parser()
        args_bg = parser.parse_args(["draft", "--chat", "Eva", "--text", "Ciao Eva"])
        self.assertFalse(args_bg.show)

        with (
            mock.patch.object(wt, "is_cdp_running", return_value=True),
            mock.patch.object(wt, "ensure_chrome_hidden", return_value=None),
            mock.patch.object(wt, "cancel_chrome_idle_stop", return_value=None),
            mock.patch.object(wt, "enforce_chrome_hidden") as m_hide,
            mock.patch.object(wt, "run_chrome_tool", return_value=(0, {"ok": True})) as m_chrome,
            mock.patch.object(
                wt,
                "run_node_cdp",
                return_value=(0, {"ok": True, "logged_in": True, "draft_prepared": True, "sent": False}),
            ),
        ):
            rc_bg = wt.cmd_draft(args_bg)
            self.assertEqual(rc_bg, 0)
            m_chrome.assert_not_called()
            m_hide.assert_called_once()

            m_chrome.reset_mock()
            m_hide.reset_mock()
            args_show = parser.parse_args(["draft", "--phone", "39335287087", "--text", "Ciao Eva", "--show"])
            rc_show = wt.cmd_draft(args_show)
            self.assertEqual(rc_show, 0)
            m_chrome.assert_called_once()
            self.assertEqual(m_chrome.call_args[0][0][0], "show")
            m_hide.assert_not_called()

    def test_whatsapp_tool_dispatch_policy_ambiguity_and_auto_record(self) -> None:
        import io
        from contextlib import redirect_stdout

        parser = wt.build_parser()

        # 1. require_confirmation=True senza --confirm-send -> esegue draft con needs_confirmation=True
        args_req = parser.parse_args(["dispatch", "--chat", "Eli", "--text", "Ciao"])
        buf = io.StringIO()
        with (
            mock.patch.object(wt, "is_cdp_running", return_value=True),
            mock.patch.object(wt, "ensure_chrome_hidden", return_value=None),
            mock.patch.object(wt, "cancel_chrome_idle_stop", return_value=None),
            mock.patch.object(wt, "enforce_chrome_hidden"),
            mock.patch.object(
                wt,
                "_check_whatsapp_send_policy",
                return_value={
                    "channel": "whatsapp",
                    "require_confirmation": True,
                    "should_offer_auto_send": True,
                    "prompt_count": 0,
                    "max_prompts": 5,
                    "suggested_hint": "Hint test",
                },
            ),
            mock.patch.object(
                wt,
                "run_node_cdp",
                return_value=(0, {"ok": True, "logged_in": True, "action": "draft", "draft_prepared": True, "sent": False}),
            ) as m_cdp,
            redirect_stdout(buf),
        ):
            rc = wt.cmd_dispatch(args_req)
        self.assertEqual(rc, 0)
        self.assertEqual(m_cdp.call_args[0][0]["action"], "draft")
        out1 = json.loads(buf.getvalue())
        self.assertFalse(out1["sent"])
        self.assertTrue(out1["needs_confirmation"])
        self.assertEqual(out1["confirmation_reason"], "require_confirmation")

        # 2. require_confirmation=False -> esegue send con guardAmbiguousRecipient=True; se CDP degrada per ambiguità -> needs_confirmation=True
        args_auto = parser.parse_args(["dispatch", "--chat", "Marco", "--text", "Ciao"])
        buf2 = io.StringIO()
        with (
            mock.patch.object(wt, "is_cdp_running", return_value=True),
            mock.patch.object(wt, "ensure_chrome_hidden", return_value=None),
            mock.patch.object(wt, "cancel_chrome_idle_stop", return_value=None),
            mock.patch.object(wt, "enforce_chrome_hidden"),
            mock.patch.object(
                wt,
                "_check_whatsapp_send_policy",
                return_value={
                    "channel": "whatsapp",
                    "require_confirmation": False,
                    "should_offer_auto_send": False,
                    "prompt_count": 1,
                    "max_prompts": 5,
                    "suggested_hint": None,
                },
            ),
            mock.patch.object(
                wt,
                "run_node_cdp",
                return_value=(
                    0,
                    {
                        "ok": True,
                        "logged_in": True,
                        "action": "draft",
                        "requested_action": "send",
                        "draft_prepared": True,
                        "sent": False,
                        "blocked_reason": "ambiguous_recipient",
                        "ambiguity_reason": "partial_name_match",
                        "chat": {"id": "123@c.us", "title": "Marco Rossi"},
                    },
                ),
            ) as m_cdp2,
            redirect_stdout(buf2),
        ):
            rc2 = wt.cmd_dispatch(args_auto)
        self.assertEqual(rc2, 0)
        self.assertEqual(m_cdp2.call_args[0][0]["action"], "send")
        self.assertTrue(m_cdp2.call_args[0][0]["guardAmbiguousRecipient"])
        out2 = json.loads(buf2.getvalue())
        self.assertFalse(out2["sent"])
        self.assertTrue(out2["needs_confirmation"])
        self.assertEqual(out2["confirmation_reason"], "ambiguous_recipient")

        # 3. --confirm-send con should_offer_auto_send=True -> invia senza guard e auto-registra prompt
        args_conf = parser.parse_args(["dispatch", "--chat-id", "123@c.us", "--text", "Ciao", "--confirm-send"])
        buf3 = io.StringIO()
        with (
            mock.patch.object(wt, "is_cdp_running", return_value=True),
            mock.patch.object(wt, "ensure_chrome_hidden", return_value=None),
            mock.patch.object(wt, "cancel_chrome_idle_stop", return_value=None),
            mock.patch.object(wt, "enforce_chrome_hidden"),
            mock.patch.object(
                wt,
                "_check_whatsapp_send_policy",
                return_value={
                    "channel": "whatsapp",
                    "require_confirmation": True,
                    "should_offer_auto_send": True,
                    "prompt_count": 0,
                    "max_prompts": 5,
                    "suggested_hint": "Hint test",
                },
            ),
            mock.patch("send_policy_manager.record_auto_send_prompt", return_value={"prompt_count": 1}) as m_rec,
            mock.patch.object(
                wt,
                "run_node_cdp",
                return_value=(0, {"ok": True, "logged_in": True, "action": "send", "sent": True}),
            ) as m_cdp3,
            redirect_stdout(buf3),
        ):
            rc3 = wt.cmd_dispatch(args_conf)
        self.assertEqual(rc3, 0)
        self.assertEqual(m_cdp3.call_args[0][0]["action"], "send")
        self.assertFalse(m_cdp3.call_args[0][0]["guardAmbiguousRecipient"])
        m_rec.assert_called_once_with("whatsapp")
        out3 = json.loads(buf3.getvalue())
        self.assertTrue(out3["sent"])
        self.assertTrue(out3["send_policy"]["prompt_recorded"])
        self.assertEqual(out3["send_policy"]["suggested_hint"], "Hint test")


if __name__ == "__main__":
    unittest.main()
