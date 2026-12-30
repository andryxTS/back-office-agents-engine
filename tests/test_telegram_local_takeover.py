#!/usr/bin/env python3
"""Unit tests for `tools/telegram_local_takeover.py` and `device_activity.get_power_status_snapshot()`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = _REPO_ROOT / "tools"
_WATCHER_DIR = _TOOLS_DIR / "watcher"
for _p in (str(_TOOLS_DIR), str(_WATCHER_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import device_activity  # noqa: E402
import telegram_bridge as tb  # noqa: E402
import telegram_local_takeover as tlt  # noqa: E402
import telegram_shift_relay as tsr  # noqa: E402


class TestTelegramLocalTakeover(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user"
        self.user_root.mkdir(parents=True, exist_ok=True)
        self.state_dir = Path(self._tmp.name) / "state"
        self.data_dir = tb.get_data_dir(self.state_dir)
        self.ctrl = tlt.TelegramLocalTakeoverController(
            user_root=self.user_root,
            engine_root=_REPO_ROOT,
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            config={"enabled": True},
        )
        self.cet = tsr._resolve_timezone("Europe/Rome")
        self.midday = datetime(2026, 12, 30, 12, 30, 0, tzinfo=self.cet).timestamp()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_power_status_snapshot_shape(self) -> None:
        snap = device_activity.get_power_status_snapshot()
        self.assertIn("ac_online", snap)
        self.assertIn("has_battery", snap)
        self.assertIn("battery_percent", snap)
        self.assertIn("supported", snap)

    def test_evaluate_takeover_eligibility_guards(self) -> None:
        active_act = {"idle_sec": 10, "session_locked": False}
        ac_pwr = {"ac_online": True, "has_battery": True, "battery_percent": 50}
        cf_remote = {
            "ok": True,
            "kv_configured": True,
            "active": True,
            "meta": {"host": "remote_uvm", "ends_at": self.midday + 3600.0},
        }

        # Reject: uptime < 15m
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=True, now_ts=self.midday, uptime_sec=300.0,
            activity=active_act, power=ac_pwr, cf_primary=cf_remote, agy_auth_ok=True,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "uptime_below_threshold")

        # Reject: locked
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=True, now_ts=self.midday, uptime_sec=1200.0,
            activity={"idle_sec": 5, "session_locked": True}, power=ac_pwr, cf_primary=cf_remote, agy_auth_ok=True,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "session_locked")

        # Reject: idle > 5m
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=True, now_ts=self.midday, uptime_sec=1200.0,
            activity={"idle_sec": 400, "session_locked": False}, power=ac_pwr, cf_primary=cf_remote, agy_auth_ok=True,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "user_idle")

        # Reject: battery low on DC
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=True, now_ts=self.midday, uptime_sec=1200.0,
            activity=active_act, power={"ac_online": False, "has_battery": True, "battery_percent": 20},
            cf_primary=cf_remote, agy_auth_ok=True,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "battery_low")

        # Reject: agy not authenticated
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=True, now_ts=self.midday, uptime_sec=1200.0,
            activity=active_act, power=ac_pwr, cf_primary=cf_remote, agy_auth_ok=False,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "agy_not_authenticated")

        # Reject: not leader
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=False, now_ts=self.midday, uptime_sec=1200.0,
            activity=active_act, power=ac_pwr, cf_primary=cf_remote, agy_auth_ok=True,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "not_local_leader")

        # Accept: all conditions satisfied
        ok, reason = self.ctrl.evaluate_takeover_eligibility(
            is_local_leader=True, now_ts=self.midday, uptime_sec=1200.0,
            activity=active_act, power=ac_pwr, cf_primary=cf_remote, agy_auth_ok=True,
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "eligible")

    def test_acquire_local_shift_negotiates_and_starts_poller(self) -> None:
        status_seq = [
            {"ok": True, "kv_configured": True, "active": True, "meta": {"host": "remote_uvm", "shift_id": "rem_1"}},
            {"ok": True, "kv_configured": True, "active": False, "last_meta": {"offset": 9001}},
        ]
        with (
            mock.patch.object(tsr, "_cf_presence_status", side_effect=status_seq),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb,
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False}),
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True}) as mock_sub,
            mock.patch.object(tlt.time, "sleep", return_value=None),
        ):
            res = self.ctrl.acquire_local_shift(now_ts=self.midday)
        self.assertTrue(res["ok"])
        self.assertTrue(self.ctrl.local_active)
        self.assertEqual(res["local_offset"], 9001)
        mock_sub.assert_called_once_with("start-poller", state_dir=self.state_dir, data_dir=self.data_dir)
        # Second heartbeat acquires tg_shift_relay with host=local_pc
        acq_meta = mock_hb.call_args_list[1].kwargs["meta"]
        self.assertEqual(acq_meta["host"], "local_pc")
        self.assertEqual(acq_meta["state"], "active")

    def test_dispatch_local_event_reuses_session_and_acks(self) -> None:
        ev1 = {"event": "telegram_message", "event_id": "ev_1", "chat_id": "743500749", "text": "ciao"}
        ev2 = {"event": "telegram_message", "event_id": "ev_2", "chat_id": "743500749", "text": "ancora"}

        fake_proc_1 = mock.Mock(
            returncode=0,
            stdout=json.dumps({"event": "result", "result": {"conversation_id": "sess-abcd-1234", "status": "SUCCESS", "response": "ok"}}) + "\n",
            stderr="",
        )
        fake_proc_2 = mock.Mock(
            returncode=0,
            stdout=json.dumps({"type": "result", "status": "SUCCESS"}) + "\n",
            stderr="",
        )
        with (
            mock.patch.object(tlt.subprocess, "run", side_effect=[fake_proc_1, fake_proc_2]) as mock_run,
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True}) as mock_ack,
        ):
            r1 = self.ctrl.dispatch_local_event(ev1)
            r2 = self.ctrl.dispatch_local_event(ev2)

        self.assertTrue(r1["ok"])
        self.assertEqual(r1["conversation_id"], "sess-abcd-1234")
        self.assertIn("--dangerously-skip-permissions", mock_run.call_args_list[0].args[0])
        self.assertTrue(r2["ok"])
        self.assertIn("--conversation=sess-abcd-1234", mock_run.call_args_list[1].args[0])
        self.assertEqual(mock_ack.call_count, 2)

    def test_handback_to_remote_accepts_and_records_saved_quota(self) -> None:
        self.ctrl.local_active = True
        self.ctrl.shift_id = "local_test_99"
        self.ctrl.shift_started_at = self.midday - 1800.0

        with (
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb,
            mock.patch.object(tlt.ka, "trigger_remote_handback", return_value={"ok": True, "status": "ok"}) as mock_wake,
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": True}),
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True}) as mock_sub,
            mock.patch.object(tsr, "_ack_telegram_offsets_server_side", return_value=[]),
            mock.patch.object(tsr, "_sync_handover_to_cf", return_value={"ok": True}),
            mock.patch.object(tsr, "record_local_pc_saved_to_cf", return_value={"ok": True}) as mock_saved,
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True}) as mock_rel,
            mock.patch.object(self.ctrl, "drain_pending_events_once", return_value=0),
        ):
            res = self.ctrl.handback_to_remote("user_idle_timeout", wake_remote=True)

        self.assertTrue(res["ok"])
        self.assertTrue(res["handed_back"])
        self.assertTrue(res["remote_accepted"])
        self.assertFalse(self.ctrl.local_active)
        self.assertEqual(mock_hb.call_args_list[0].kwargs["meta"]["state"], "handback_requested")
        mock_wake.assert_called_once()
        mock_sub.assert_called_once_with("stop-poller", state_dir=self.state_dir, data_dir=self.data_dir)
        mock_saved.assert_called_once()
        mock_rel.assert_called_once()

    def test_handback_keeps_local_when_remote_wake_fails_and_not_stopping(self) -> None:
        self.ctrl.local_active = True
        self.ctrl.shift_id = "local_keep_1"
        self.ctrl.shift_started_at = self.midday - 600.0

        with (
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb,
            mock.patch.object(tlt.ka, "trigger_remote_handback", return_value={"ok": False, "status": "error"}),
            mock.patch.object(tsr, "_cf_presence_release") as mock_rel,
        ):
            res = self.ctrl.handback_to_remote("user_idle_timeout", wake_remote=True)

        self.assertFalse(res["ok"])
        self.assertTrue(res["kept_local"])
        self.assertTrue(self.ctrl.local_active)
        mock_rel.assert_not_called()
        # Reverted state back to active
        self.assertEqual(mock_hb.call_args_list[-1].kwargs["meta"]["state"], "active")

    def test_handback_evening_cap_no_wake(self) -> None:
        self.ctrl.local_active = True
        self.ctrl.shift_id = "local_eve_1"
        self.ctrl.shift_started_at = self.midday

        with (
            mock.patch.object(tlt.ka, "trigger_remote_handback") as mock_wake,
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True}),
            mock.patch.object(tsr, "_ack_telegram_offsets_server_side", return_value=[]),
            mock.patch.object(tsr, "_sync_handover_to_cf", return_value={"ok": True}),
            mock.patch.object(tsr, "record_local_pc_saved_to_cf", return_value={"ok": True}),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True}),
        ):
            res = self.ctrl.handback_to_remote("evening_cap_reached", wake_remote=False)

        self.assertTrue(res["ok"])
        self.assertTrue(res["handed_back"])
        mock_wake.assert_not_called()
        self.assertFalse(self.ctrl.local_active)

    def test_collect_workspace_dirs_includes_work_and_nas_mounts(self) -> None:
        work_dir = Path(self._tmp.name) / "work_docs"
        nas_dir = Path(self._tmp.name) / "nas_archive"
        work_dir.mkdir(parents=True, exist_ok=True)
        nas_dir.mkdir(parents=True, exist_ok=True)
        missing_dir = Path(self._tmp.name) / "does_not_exist"

        cfg_path = self.user_root / "config" / "local_machine.json"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            json.dumps({
                "paths": {
                    "cartella_documenti_lavoro": str(work_dir),
                    "archivio_nas": str(nas_dir),
                },
                "drive_mirror": {
                    "sources": {
                        "offline_src": {"local_dir": str(missing_dir)},
                    }
                },
            }),
            encoding="utf-8",
        )

        ev = {"event": "telegram_message", "event_id": "ev_ws_1", "chat_id": "743500749", "text": "test"}
        fake_proc = mock.Mock(
            returncode=0,
            stdout=json.dumps({"event": "result", "result": {"conversation_id": "sess-ws-1234", "status": "SUCCESS"}}) + "\n",
            stderr="",
        )
        with (
            mock.patch.object(tlt.subprocess, "run", return_value=fake_proc) as mock_run,
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True}),
        ):
            res = self.ctrl.dispatch_local_event(ev)

        self.assertTrue(res["ok"])
        cmd = mock_run.call_args.args[0]
        add_dirs = [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "--add-dir"]
        self.assertIn(str(_REPO_ROOT.resolve()), add_dirs)
        self.assertIn(str(self.user_root.resolve()), add_dirs)
        self.assertIn(str(work_dir.resolve()), add_dirs)
        self.assertIn(str(nas_dir.resolve()), add_dirs)
        self.assertNotIn(str(missing_dir), add_dirs)


if __name__ == "__main__":
    unittest.main()
