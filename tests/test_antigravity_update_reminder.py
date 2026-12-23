#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test suite per tools/antigravity_update_reminder.py e .agents/hooks/antigravity_update_hook.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parents[1]
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import antigravity_update_reminder as ag_upd  # noqa: E402
from tools.watcher import backoffice_watcher as bw  # noqa: E402
from tools.watcher.state_store import WatcherStateStore  # noqa: E402


def _make_fake_engine(base: Path, *, branch: str = "release", min_ver: str = "", urgent_reason: str = "") -> Path:
    eng = base / "engine"
    (eng / "config").mkdir(parents=True, exist_ok=True)
    (eng / ".git").mkdir(parents=True, exist_ok=True)
    (eng / ".git" / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")
    compat = {
        "schema_version": "1.0",
        "min_antigravity_version": min_ver,
        "urgent_reason": urgent_reason,
        "cooldown_days": 10,
        "burst_max_reminders": 3,
        "burst_gap_days": 2,
        "remote_stale_fallback_days": 20,
    }
    (eng / "config" / "antigravity_compat.json").write_text(json.dumps(compat), encoding="utf-8")
    return eng


def _make_fake_user(base: Path) -> Path:
    usr = base / "user"
    (usr / "runtime").mkdir(parents=True, exist_ok=True)
    return usr


def _snap(installed: str, pending: str = "", mtime: datetime | None = None) -> dict:
    has_ready = bool(installed and pending and ag_upd.compare_versions(pending, installed) > 0)
    return {
        "installed_exe": "C:\\fake\\Antigravity.exe",
        "installed_version": installed,
        "installed_mtime_iso": (mtime or datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)).isoformat(),
        "pending_exe": "C:\\fake\\pending\\Antigravity-x64.exe",
        "pending_version": pending,
        "has_ready_update": has_ready,
    }


class TestAntigravityUpdateReminder(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "BACKOFFICE_UPDATE_REMINDER_DISABLE": "",
                "BACKOFFICE_UPDATE_REMINDER_FORCE": "",
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()

    def test_version_parsing_and_comparison(self) -> None:
        self.assertEqual(ag_upd.parse_version("2.43.0.0"), (2, 43, 0))
        self.assertEqual(ag_upd.compare_versions("2.43.0.0", "2.43.0"), 0)
        self.assertEqual(ag_upd.compare_versions("2.44.0", "2.43.0"), 1)
        self.assertEqual(ag_upd.compare_versions("2.42.9", "2.43.0"), -1)
        self.assertEqual(ag_upd.compare_versions("2.43.1.2", "2.43.1.0"), 1)

    def test_pending_equal_installed_no_false_positive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = _make_fake_engine(Path(td))
            usr = _make_fake_user(Path(td))
            now = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
            snap = _snap("2.43.0", "2.43.0", mtime=now - timedelta(days=30))

            w_res = ag_upd.evaluate_for_watcher(
                eng, usr, now_utc=now, snapshot_override=snap, remote_fetcher=lambda: None
            )
            h_res = ag_upd.evaluate_for_hook(eng, usr, now_utc=now, snapshot_override=snap)
            self.assertFalse(w_res["should_notify"])
            self.assertEqual(w_res["reason"], "up_to_date")
            self.assertFalse(h_res["should_inject"])

    def test_full_cycle_10_day_wait_burst_gap_2_and_new_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = _make_fake_engine(Path(td))
            usr = _make_fake_user(Path(td))
            install_dt = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
            snap = _snap("2.42.0", "2.43.0", mtime=install_dt)

            # Day 5: silent, postponed until Day 10
            d5 = install_dt + timedelta(days=5)
            w5 = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d5, snapshot_override=snap)
            h5 = ag_upd.evaluate_for_hook(eng, usr, now_utc=d5, local_today=date(2026, 12, 6), snapshot_override=snap)
            self.assertFalse(w5["should_notify"])
            self.assertEqual(w5["reason"], "waiting_cooldown")
            self.assertFalse(h5["should_inject"])
            self.assertEqual(h5["reason"], "waiting_cooldown")

            # Day 10: Watcher notifies once + Hook Step 1
            d10 = install_dt + timedelta(days=10)
            w10 = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d10, snapshot_override=snap)
            self.assertTrue(w10["should_notify"])
            self.assertEqual(w10["cta_mode"], "button")
            ag_upd.mark_watcher_notified(Path(w10["state_path"]), int(w10["cycle_index"]), 101)

            w10_dup = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d10 + timedelta(hours=2), snapshot_override=snap)
            self.assertFalse(w10_dup["should_notify"])

            h10 = ag_upd.evaluate_for_hook(eng, usr, now_utc=d10, local_today=date(2026, 12, 11), snapshot_override=snap)
            self.assertTrue(h10["should_inject"])
            self.assertEqual(h10["step"], 1)
            self.assertIn("in alto a destra", h10["system_message"])

            # Day 10 later and Day 11: silent (gap < 2 days)
            h10_again = ag_upd.evaluate_for_hook(
                eng, usr, now_utc=d10 + timedelta(hours=3), local_today=date(2026, 12, 11), snapshot_override=snap
            )
            h11 = ag_upd.evaluate_for_hook(
                eng, usr, now_utc=install_dt + timedelta(days=11), local_today=date(2026, 12, 12), snapshot_override=snap
            )
            self.assertFalse(h10_again["should_inject"])
            self.assertFalse(h11["should_inject"])
            self.assertEqual(h11["reason"], "waiting_burst_gap")

            # Day 12: Hook Step 2
            h12 = ag_upd.evaluate_for_hook(
                eng, usr, now_utc=install_dt + timedelta(days=12), local_today=date(2026, 12, 13), snapshot_override=snap
            )
            self.assertTrue(h12["should_inject"])
            self.assertEqual(h12["step"], 2)

            # PC skipped until Day 17 (5 days later > 2): Hook Step 3 + arms 10-day post-burst cooldown
            d17 = install_dt + timedelta(days=17)
            h17 = ag_upd.evaluate_for_hook(eng, usr, now_utc=d17, local_today=date(2026, 12, 18), snapshot_override=snap)
            self.assertTrue(h17["should_inject"])
            self.assertEqual(h17["step"], 3)

            # During 10-day post-burst cooldown (Day 22): both silent
            d22 = d17 + timedelta(days=5)
            w22 = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d22, snapshot_override=snap)
            h22 = ag_upd.evaluate_for_hook(eng, usr, now_utc=d22, local_today=date(2026, 12, 23), snapshot_override=snap)
            self.assertFalse(w22["should_notify"])
            self.assertEqual(w22["reason"], "waiting_cooldown")
            self.assertFalse(h22["should_inject"])

            # After 10-day post-burst cooldown (Day 27): new cycle starts
            d27 = d17 + timedelta(days=10)
            w27 = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d27, snapshot_override=snap)
            self.assertTrue(w27["should_notify"])
            self.assertEqual(w27["cycle_index"], 1)
            h27 = ag_upd.evaluate_for_hook(eng, usr, now_utc=d27, local_today=date(2026, 12, 28), snapshot_override=snap)
            self.assertTrue(h27["should_inject"])
            self.assertEqual(h27["step"], 1)
            self.assertEqual(h27["cycle_index"], 1)

    def test_upgrade_mid_burst_resets_state_and_marks_event_read(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = _make_fake_engine(Path(td))
            usr = _make_fake_user(Path(td))
            store = WatcherStateStore(usr / "runtime" / "watcher_state.sqlite")
            install_dt = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
            d10 = install_dt + timedelta(days=10)
            snap_old = _snap("2.42.0", "2.43.0", mtime=install_dt)

            with mock.patch.object(bw, "ENGINE_ROOT", eng):
                with mock.patch.object(ag_upd, "evaluate_for_watcher", wraps=ag_upd.evaluate_for_watcher):
                    # Seed notification manually via WatcherStateStore
                    w10 = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d10, snapshot_override=snap_old)
                    ev_id, created = store.record_event(
                        source="antigravity_update",
                        account="system",
                        external_id=w10["external_id"],
                        title=w10["notification_title"],
                        action="notify_only",
                        rule_id="antigravity_update_reminder",
                        status="unread",
                    )
                    self.assertTrue(created)
                    ag_upd.mark_watcher_notified(Path(w10["state_path"]), int(w10["cycle_index"]), ev_id)
                    ag_upd.evaluate_for_hook(eng, usr, now_utc=d10, local_today=date(2026, 12, 11), snapshot_override=snap_old)

                    # User updates Antigravity to 2.43.0
                    snap_new = _snap("2.43.0", "2.44.0", mtime=d10 + timedelta(days=1))
                    res = bw.run_antigravity_update_check(
                        usr,
                        store,
                        {},
                        bw.logging.getLogger("test_ag_upd"),
                        snapshot_override=snap_new,
                        remote_fetcher=lambda: None,
                    )
                    self.assertFalse(res.get("should_notify"))
                    self.assertEqual(res.get("reset_notification_event_id"), ev_id)
                    ev_after = store.get_event(ev_id)
                    self.assertIsNotNone(ev_after)
                    self.assertEqual(ev_after["status"], "read")

                    state = ag_upd.load_state(Path(w10["state_path"]))
                    self.assertEqual(state["burst_count"], 0)
                    self.assertEqual(state["last_seen_installed_version"], "2.43.0")
                    self.assertTrue(bool(state["cooldown_until"]))

    def test_urgent_bypass_min_antigravity_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = _make_fake_engine(Path(td), min_ver="2.43.0", urgent_reason="nuova funzione sicurezza")
            usr = _make_fake_user(Path(td))
            install_dt = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
            snap = _snap("2.42.0", "2.43.0", mtime=install_dt)

            # Only 2 days after install, urgent bypass fires immediately
            d2 = install_dt + timedelta(days=2)
            w = ag_upd.evaluate_for_watcher(eng, usr, now_utc=d2, snapshot_override=snap)
            self.assertTrue(w["should_notify"])
            self.assertTrue(w["urgent_bypass"])
            h1 = ag_upd.evaluate_for_hook(eng, usr, now_utc=d2, local_today=date(2026, 12, 22), snapshot_override=snap)
            self.assertTrue(h1["should_inject"])
            self.assertEqual(h1["step"], 1)

            # Burst gap of 2 days is still respected
            h_next = ag_upd.evaluate_for_hook(
                eng, usr, now_utc=d2 + timedelta(days=1), local_today=date(2026, 12, 23), snapshot_override=snap
            )
            self.assertFalse(h_next["should_inject"])
            self.assertEqual(h_next["reason"], "waiting_burst_gap")

    def test_remote_stale_fallback_restart_cta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = _make_fake_engine(Path(td))
            usr = _make_fake_user(Path(td))
            install_dt = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
            now = install_dt + timedelta(days=25)
            snap = _snap("2.40.0", "", mtime=install_dt)

            w = ag_upd.evaluate_for_watcher(
                eng,
                usr,
                now_utc=now,
                snapshot_override=snap,
                remote_fetcher=lambda: {"product": "hub", "version": "2.43.0"},
            )
            self.assertTrue(w["should_notify"])
            self.assertEqual(w["cta_mode"], "restart")
            self.assertNotIn("pulsante di aggiornamento in alto a destra nella finestra:", w["notification_body"])
            self.assertIn("chiudi e riapri", w["notification_body"].lower())

    def test_maintainer_exclusion_and_force_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            eng_main = _make_fake_engine(base, branch="main")
            usr = _make_fake_user(base)
            self.assertTrue(ag_upd.is_maintainer_machine(eng_main))
            enabled, reason = ag_upd.is_reminder_enabled(eng_main)
            self.assertFalse(enabled)
            self.assertEqual(reason, "maintainer_machine")

            with mock.patch.dict(os.environ, {"BACKOFFICE_UPDATE_REMINDER_FORCE": "1"}, clear=False):
                enabled_f, reason_f = ag_upd.is_reminder_enabled(eng_main)
                self.assertTrue(enabled_f)
                self.assertEqual(reason_f, "forced_by_env")

            eng_rel = _make_fake_engine(base / "rel", branch="release")
            (eng_rel / ".no-auto-update").write_text("", encoding="utf-8")
            self.assertTrue(ag_upd.is_maintainer_machine(eng_rel))
            _ = usr

    def test_hook_subprocess_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            usr = _make_fake_user(base)
            install_dt = datetime.now(timezone.utc) - timedelta(days=15)
            state_path = usr / "runtime" / "antigravity_update_state.json"
            state_path.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "last_seen_installed_version": "2.42.0",
                        "last_installed_at": install_dt.isoformat(),
                        "remote_latest_hub_version": "",
                        "burst_count": 0,
                        "cycle_index": 0,
                    }
                ),
                encoding="utf-8",
            )
            fake_exe_dir = base / "fake_bins"
            fake_exe_dir.mkdir(parents=True, exist_ok=True)
            hook_script = ENGINE_ROOT / ".agents" / "hooks" / "antigravity_update_hook.py"

            env = os.environ.copy()
            env["BACKOFFICE_USER_DIR"] = str(usr)
            env["BACKOFFICE_UPDATE_REMINDER_FORCE"] = "1"
            env["BACKOFFICE_UPDATE_REMINDER_DISABLE"] = ""

            # 1) invocationNum != 0 must return {}
            p1 = subprocess.run(
                [sys.executable, str(hook_script)],
                input=json.dumps({"invocationNum": 1, "conversationId": "c1", "transcriptPath": ""}),
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
                check=False,
            )
            self.assertEqual(p1.returncode, 0)
            self.assertEqual(json.loads(p1.stdout), {})

            # 2) Use compat min_antigravity_version via subprocess wrapper to avoid real exe mismatch
            #    while verifying exact hook JSON contract and service-chat filtering.
            wrapper_code = (
                "import sys, json; "
                f"sys.path.insert(0, {str(ENGINE_ROOT)!r}); "
                "from unittest import mock; "
                "import tools.antigravity_update_reminder as m; "
                f"snap = {_snap('2.42.0', '2.43.0', mtime=install_dt)!r}; "
                "m.inspect_local_binaries = lambda: snap; "
                "import runpy; "
                f"runpy.run_path({str(hook_script)!r}, run_name='__main__')"
            )

            # 2a) Service chat header must NOT consume the reminder
            service_tr = base / "service_transcript.jsonl"
            service_tr.write_text("BACKOFFICE_WATCHER_SERVICE\n", encoding="utf-8")
            p_svc = subprocess.run(
                [sys.executable, "-c", wrapper_code],
                input=json.dumps({"invocationNum": 0, "conversationId": "svc1", "transcriptPath": str(service_tr)}),
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
                check=False,
            )
            self.assertEqual(p_svc.returncode, 0)
            self.assertEqual(json.loads(p_svc.stdout), {})
            self.assertEqual(ag_upd.load_state(state_path)["burst_count"], 0)

            # 2b) Normal user chat injects step 1 and consumes it
            user_tr = base / "user_transcript.jsonl"
            user_tr.write_text("{\"type\":\"user\",\"text\":\"ciao\"}\n", encoding="utf-8")
            p_ok = subprocess.run(
                [sys.executable, "-c", wrapper_code],
                input=json.dumps({"invocationNum": 0, "conversationId": "u1", "transcriptPath": str(user_tr)}),
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
                check=False,
            )
            self.assertEqual(p_ok.returncode, 0)
            out_ok = json.loads(p_ok.stdout)
            msg = out_ok["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[BACKOFFICE_ANTIGRAVITY_UPDATE]", msg)
            self.assertIn("in alto a destra", msg)
            self.assertEqual(ag_upd.load_state(state_path)["burst_count"], 1)

            # 2c) Immediate second normal chat returns {}
            p_dup = subprocess.run(
                [sys.executable, "-c", wrapper_code],
                input=json.dumps({"invocationNum": 0, "conversationId": "u2", "transcriptPath": str(user_tr)}),
                text=True,
                capture_output=True,
                env=env,
                timeout=10,
                check=False,
            )
            self.assertEqual(p_dup.returncode, 0)
            self.assertEqual(json.loads(p_dup.stdout), {})


if __name__ == "__main__":
    unittest.main()
