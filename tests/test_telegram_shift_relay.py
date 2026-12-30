#!/usr/bin/env python3
"""Unit tests for standalone `tools/telegram_shift_relay.py`."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = _REPO_ROOT / "tools"
for _p in (str(_TOOLS_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import telegram_bridge as tb  # noqa: E402
import telegram_shift_relay as tsr  # noqa: E402


class TestTelegramShiftRelay(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        self.data_dir = tb.get_data_dir(self.state_dir)
        self._p_start_w = mock.patch.object(
            tsr, "_start_remote_watcher", return_value={"ok": True, "started": True, "pid": 99999}
        )
        self._p_stop_w = mock.patch.object(
            tsr, "_stop_remote_watcher", return_value={"ok": True, "stopped": True, "pid": 99999}
        )
        self._p_preflight = mock.patch.object(
            tsr, "_preflight_telegram_api", return_value={"ok": True, "skipped": False, "attempts": 1}
        )
        self._p_start_w.start()
        self._p_stop_w.start()
        self._p_preflight.start()

    def tearDown(self) -> None:
        self._p_preflight.stop()
        self._p_stop_w.stop()
        self._p_start_w.stop()
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # 1. Slot hours & duration computation
    # ------------------------------------------------------------------
    def test_compute_shift_ends_at_duration_minutes(self) -> None:
        base = 1796713200.0
        ends = tsr.compute_shift_ends_at(now_ts=base, duration_minutes=5.0)
        self.assertAlmostEqual(ends, base + 300.0, places=2)

    def test_compute_shift_ends_at_slot_hours_with_jitter_and_rollover(self) -> None:
        tz = tsr._resolve_timezone("Europe/Rome")
        # 2026-12-08 08:03:00 CET -> next slot 12:00:00 CET - 120s = 11:58:00 CET
        now_morning = datetime(2026, 12, 8, 8, 3, 0, tzinfo=tz).timestamp()
        ends_morning = tsr.compute_shift_ends_at(
            now_ts=now_morning,
            slot_hours="8,12,16,20",
            tz_name="Europe/Rome",
            margin_seconds=120,
        )
        expected_morning = datetime(2026, 12, 8, 11, 58, 0, tzinfo=tz).timestamp()
        self.assertAlmostEqual(ends_morning, expected_morning, places=1)

        # 2026-12-08 20:05:00 CET -> next slot 08:00:00 CET next day - 120s = 07:58:00 CET
        now_evening = datetime(2026, 12, 8, 20, 5, 0, tzinfo=tz).timestamp()
        ends_evening = tsr.compute_shift_ends_at(
            now_ts=now_evening,
            slot_hours="8,12,16,20",
            tz_name="Europe/Rome",
            margin_seconds=120,
        )
        expected_evening = datetime(2026, 12, 9, 7, 58, 0, tzinfo=tz).timestamp()
        self.assertAlmostEqual(ends_evening, expected_evening, places=1)

    # ------------------------------------------------------------------
    # 2. acquire: KV free + offset seeding
    # ------------------------------------------------------------------
    def test_acquire_kv_free_seeds_offset_and_starts_poller(self) -> None:
        with (
            mock.patch.object(
                tsr,
                "_cf_presence_status",
                return_value={
                    "ok": True,
                    "kv_configured": True,
                    "active": False,
                    "last_meta": {"offset": 735994200, "offset_mgr": 99001},
                },
            ),
            mock.patch.object(
                tsr,
                "_cf_presence_release",
                return_value={"ok": True, "kv_configured": True, "released": True},
            ) as mock_rel,
            mock.patch.object(
                tsr,
                "_cf_presence_heartbeat",
                return_value={"ok": True, "kv_configured": True},
            ) as mock_hb,
            mock.patch.object(
                tsr,
                "_run_bridge_subcommand",
                return_value={"ok": True, "returncode": 0, "result": {"ok": True}},
            ) as mock_sub,
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["acquired"])
        self.assertEqual(payload["cf_mode"], "active")
        self.assertFalse(payload["handoff_requested"])
        self.assertEqual(payload["local_offset"], 735994200)
        self.assertTrue(payload["seeded_offset"]["offset_seeded"])
        self.assertTrue(payload["seeded_offset"]["offset_mgr_seeded"])
        mock_rel.assert_called_once_with(owner=tsr.DEFAULT_HANDOFF_OWNER)
        mock_hb.assert_called_once()
        mock_sub.assert_called_once_with("start-poller", state_dir=self.state_dir, data_dir=self.data_dir)

        # Verify local offset respected if already higher
        tb._atomic_write_json(self.data_dir / ".offset.json", {"offset": 735999999, "ts": time.time()})
        seeded = tsr.seed_local_offsets(self.data_dir, remote_offset=735994200)
        self.assertFalse(seeded["offset_seeded"])
        self.assertEqual(tsr.read_local_offsets(self.data_dir)[0], 735999999)

    # ------------------------------------------------------------------
    # 3. acquire: previous shift active -> handoff -> release -> acquire
    # ------------------------------------------------------------------
    def test_acquire_negotiates_handoff_when_previous_active(self) -> None:
        status_seq = [
            {"ok": True, "kv_configured": True, "active": True, "meta": {"shift_id": "shift_old", "offset": 100}},
            {"ok": True, "kv_configured": True, "active": False, "last_meta": {"shift_id": "shift_old", "offset": 155}},
        ]
        with (
            mock.patch.object(tsr, "_cf_presence_status", side_effect=status_seq),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb,
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True, "returncode": 0}),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
                acquire_timeout=5.0,
                poll_interval=0.2,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["handoff_requested"])
        self.assertEqual(payload["local_offset"], 155)
        # First heartbeat: handoff request; second heartbeat: acquire primary lease
        self.assertEqual(mock_hb.call_count, 2)
        self.assertEqual(mock_hb.call_args_list[0].kwargs["owner"], tsr.DEFAULT_HANDOFF_OWNER)
        self.assertEqual(mock_hb.call_args_list[1].kwargs["owner"], tsr.DEFAULT_OWNER)

    def test_acquire_timeout_returns_exit_code_3(self) -> None:
        with (
            mock.patch.object(
                tsr,
                "_cf_presence_status",
                return_value={"ok": True, "kv_configured": True, "active": True, "meta": {"shift_id": "shift_stuck"}},
            ),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
                acquire_timeout=0.3,
                poll_interval=0.2,
                no_start_poller=True,
            )

        self.assertEqual(rc, 3)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["acquired"])
        self.assertEqual(payload["reason"], "previous_shift_still_active")

    # ------------------------------------------------------------------
    # 4. acquire: fallback gracefully when Cloudflare KV is unavailable
    # ------------------------------------------------------------------
    def test_acquire_fallback_when_cf_unavailable(self) -> None:
        with mock.patch.object(
            tsr,
            "_cf_presence_status",
            return_value={"ok": False, "kv_configured": False, "active": False, "error": "bridge_not_configured"},
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
                no_start_poller=True,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["cf_mode"], "fallback_timer_only")
        self.assertIn("bridge_not_configured", payload["cf_warning"])

    # ------------------------------------------------------------------
    # 5. wait: duration_reached, handoff_requested, telegram_message, idle
    # ------------------------------------------------------------------
    def _write_active_shift(self, *, ends_at: float, cf_enabled: bool = True, shift_id: str = "shift_test_1") -> None:
        tb._atomic_write_json(
            tsr._shift_state_path(self.state_dir),
            {
                "shift_id": shift_id,
                "owner": tsr.DEFAULT_OWNER,
                "handoff_owner": tsr.DEFAULT_HANDOFF_OWNER,
                "started_at": time.time() - 60,
                "ends_at": ends_at,
                "ttl_sec": 420,
                "heartbeat_sec": 300.0,
                "cf_enabled": cf_enabled,
                "released": False,
            },
        )

    def test_wait_returns_shift_end_on_duration_reached(self) -> None:
        self._write_active_shift(ends_at=time.time() - 1.0, cf_enabled=False)
        rc, payload = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            skip_poller_check=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(payload["event"], "shift_end")
        self.assertEqual(payload["reason"], "duration_reached")

    def test_wait_returns_shift_end_on_handoff_requested(self) -> None:
        self._write_active_shift(ends_at=time.time() + 3600.0, cf_enabled=True, shift_id="shift_A")
        with mock.patch.object(
            tsr,
            "_cf_presence_status",
            return_value={
                "ok": True,
                "kv_configured": True,
                "active": True,
                "meta": {"requester_shift_id": "shift_B"},
            },
        ):
            rc, payload = tsr.run_wait(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                max_wait=5.0,
                poll_interval=0.1,
                handoff_check_interval=1.0,
                skip_poller_check=True,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(payload["event"], "shift_end")
        self.assertEqual(payload["reason"], "handoff_requested")
        self.assertEqual(payload["requester_shift_id"], "shift_B")

    def test_wait_drains_telegram_message(self) -> None:
        self._write_active_shift(ends_at=time.time() + 3600.0, cf_enabled=False)
        ev = {
            "event_id": "tg_999_1",
            "event": "telegram_message",
            "bot_role": "assistant",
            "update_id": 999,
            "chat_id": "12345",
            "user_id": "12345",
            "text": "ciao test",
            "media": [],
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / "tg_999_1.json", ev)
        rc, payload = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(payload["event"], "telegram_message")
        self.assertEqual(payload["text"], "ciao test")

    def test_wait_returns_idle_with_remaining_shift_seconds(self) -> None:
        self._write_active_shift(ends_at=time.time() + 1800.0, cf_enabled=False)
        rc, payload = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=0.15,
            poll_interval=0.05,
            skip_poller_check=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(payload["event"], "idle")
        self.assertGreater(payload["remaining_shift_seconds"], 1700.0)

    # ------------------------------------------------------------------
    # 6. release: stop poller + Telegram server-side ACK + KV release
    # ------------------------------------------------------------------
    def test_release_stops_poller_acks_telegram_and_releases_kv(self) -> None:
        self._write_active_shift(ends_at=time.time() + 60.0, cf_enabled=True, shift_id="shift_Z")
        tb._atomic_write_json(self.data_dir / ".offset.json", {"offset": 555123, "ts": time.time()})

        with (
            mock.patch.object(
                tsr,
                "_run_bridge_subcommand",
                return_value={"ok": True, "returncode": 0, "result": {"ok": True}},
            ) as mock_stop,
            mock.patch.object(
                tb,
                "resolve_active_bot_configs",
                return_value=[{"bot_role": "assistant", "token": "123:ABC"}],
            ),
            mock.patch.object(
                tb,
                "telegram_api_call",
                return_value={"ok": True, "result": []},
            ) as mock_tg,
            mock.patch.object(
                tsr,
                "_cf_presence_release",
                return_value={"ok": True, "kv_configured": True, "released": True},
            ) as mock_cf_rel,
        ):
            rc, payload = tsr.run_release(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                reason="duration_reached",
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["released"])
        self.assertEqual(payload["local_offset"], 555123)
        mock_stop.assert_called_once_with("stop-poller", state_dir=self.state_dir, data_dir=self.data_dir)
        mock_tg.assert_called_once_with(
            "123:ABC",
            "getUpdates",
            {"offset": 555123, "timeout": 0, "limit": 1},
            timeout=5,
        )
        mock_cf_rel.assert_called_once()
        rel_meta = mock_cf_rel.call_args.kwargs["meta"]
        self.assertEqual(rel_meta["shift_id"], "shift_Z")
        self.assertEqual(rel_meta["offset"], 555123)
        self.assertEqual(rel_meta["state"], "released")

        # Verify local state marked released
        saved = tb._read_json(tsr._shift_state_path(self.state_dir), default={})
        self.assertTrue(saved["released"])

    # ------------------------------------------------------------------
    # 7. CLI arg order for telegram_bridge.py & rollback on poller_start failure
    # ------------------------------------------------------------------
    def test_run_bridge_subcommand_arg_order_valid_for_telegram_bridge_parser(self) -> None:
        captured_cmds: list[list[str]] = []

        def _fake_run(cmd: list[str], **_kwargs: object) -> mock.Mock:
            captured_cmds.append(cmd)
            m = mock.Mock()
            m.returncode = 0
            m.stdout = '{"ok": true}'
            m.stderr = ""
            return m

        with mock.patch("subprocess.run", side_effect=_fake_run):
            for sub in ("start-poller", "stop-poller"):
                res = tsr._run_bridge_subcommand(sub, state_dir=self.state_dir, data_dir=self.data_dir)
                self.assertTrue(res["ok"])

        parser = tb.build_parser()
        self.assertEqual(len(captured_cmds), 2)
        for cmd, expected_sub in zip(captured_cmds, ("start-poller", "stop-poller")):
            cli_args = cmd[2:]  # strip python executable & script path
            parsed = parser.parse_args(cli_args)
            self.assertEqual(parsed.command, expected_sub)
            self.assertEqual(parsed.state_dir, str(self.state_dir))
            self.assertEqual(parsed.data_dir, str(self.data_dir))

    def test_acquire_rolls_back_when_poller_start_fails(self) -> None:
        with (
            mock.patch.object(
                tsr,
                "_cf_presence_status",
                return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}},
            ),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(
                tsr,
                "_cf_presence_release",
                return_value={"ok": True, "kv_configured": True, "released": True},
            ) as mock_rel,
            mock.patch.object(
                tsr,
                "_run_bridge_subcommand",
                return_value={"ok": False, "returncode": 2, "stderr": "unrecognized arguments"},
            ),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=5.0,
            )

        self.assertEqual(rc, 2)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["acquired"])
        self.assertEqual(payload["reason"], "poller_start_failed")
        # Called twice: once to clear handoff_owner, once to rollback primary owner
        self.assertEqual(mock_rel.call_count, 2)
        self.assertEqual(mock_rel.call_args_list[1].kwargs["owner"], tsr.DEFAULT_OWNER)
        saved = tb._read_json(tsr._shift_state_path(self.state_dir), default={})
        self.assertTrue(saved["released"])
        self.assertEqual(saved["release_reason"], "poller_start_failed")

    def test_acquire_computes_shift_duration_after_handoff_wait(self) -> None:
        status_seq = [
            {"ok": True, "kv_configured": True, "active": True, "meta": {"shift_id": "shift_prev"}},
            {"ok": True, "kv_configured": True, "active": False, "last_meta": {}},
        ]
        t_before = time.time()
        with (
            mock.patch.object(tsr, "_cf_presence_status", side_effect=status_seq),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=5.0,
                acquire_timeout=5.0,
                poll_interval=0.25,
                no_start_poller=True,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["handoff_requested"])
        self.assertGreaterEqual(payload["waited_seconds"], 0.2)
        # started_at must be post-wait, so full 300s duration remains
        self.assertGreaterEqual(payload["started_at"] - t_before, 0.2)
        self.assertAlmostEqual(payload["ends_at"] - payload["started_at"], 300.0, places=1)
        self.assertGreaterEqual(payload["remaining_seconds"], 298.0)

    def test_append_session_handover_skips_ack_and_enforces_caps(self) -> None:
        # Ack placeholder must be skipped
        st0 = tb.append_session_handover(
            self.data_dir,
            direction="out",
            chat_id="743500749",
            text="⏳ Ricevuto, ci sto lavorando...",
        )
        self.assertEqual(st0["messages"], [])

        # Append 25 messages with media -> capped to 20 messages, 12 media, <= 16KB
        for idx in range(25):
            tb.append_session_handover(
                self.data_dir,
                direction="in" if idx % 2 == 0 else "out",
                chat_id="743500749",
                sender="Andrea" if idx % 2 == 0 else "",
                text=f"Messaggio numero {idx} " + ("x" * 100),
                media=[{"type": "document", "file_id": f"FID_{idx}", "filename": f"doc_{idx}.pdf"}],
                ts=1700000000.0 + idx,
            )

        loaded = tb.load_session_handover(self.data_dir)
        self.assertLessEqual(len(loaded["messages"]), tb.HANDOVER_MAX_MESSAGES)
        self.assertEqual(len(loaded["recent_media"]), tb.HANDOVER_MAX_MEDIA)
        self.assertEqual(loaded["recent_media"][-1]["file_id"], "FID_24")
        raw_bytes = len(json.dumps(loaded, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(raw_bytes, tb.HANDOVER_MAX_JSON_BYTES)
        self.assertGreater(loaded["updated_at"], loaded["last_synced_at"])

    def test_acquire_loads_recent_context_from_kv_and_marks_clean(self) -> None:
        remote_ctx = {
            "messages": [{"ts": 1700000010.0, "dir": "in", "chat_id": "743500749", "text": "Referto sloveno"}],
            "recent_media": [{"ts": 1700000011.0, "dir": "out", "chat_id": "743500749", "type": "document", "file_id": "BQAC_REF", "filename": "Referto.pdf"}],
            "updated_at": 1700000011.0,
        }
        with (
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": True, "value": remote_ctx}),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
                no_start_poller=True,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["recent_context"]["loaded"])
        self.assertEqual(payload["recent_context"]["source"], "cloudflare_kv")
        self.assertEqual(payload["recent_context"]["recent_media"][0]["file_id"], "BQAC_REF")

        # Sync check should be clean (skipped) right after acquire
        with mock.patch.object(tsr, "_cf_kv_put") as mock_put:
            sync_res = tsr._sync_handover_to_cf(self.data_dir, force=False)
            self.assertTrue(sync_res.get("skipped"))
            mock_put.assert_not_called()

    def test_wait_records_incoming_message_and_release_flushes_kv(self) -> None:
        with (
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
        ):
            rc, _ = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
                no_start_poller=True,
            )
            self.assertEqual(rc, 0)

        # Write a pending telegram_message with media file_id
        pending_evt = {
            "event": "telegram_message",
            "event_id": "evt_101",
            "chat_id": "743500749",
            "sender": "Andrea",
            "text": "Ecco la foto",
            "auth": {"status": "authorized"},
            "media": [{"type": "photo", "path": "/tmp/photo_1.jpg", "file_id": "AgAC_PHOTO_1", "filename": "photo_1.jpg"}],
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / "evt_101.json", pending_evt)

        rc_w, ev = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc_w, 0)
        self.assertEqual(ev["event"], "telegram_message")

        handover = tb.load_session_handover(self.data_dir)
        self.assertEqual(len(handover["messages"]), 1)
        self.assertEqual(handover["recent_media"][0]["file_id"], "AgAC_PHOTO_1")

        # Release must flush dirty handover to KV
        kv_puts: list[dict] = []

        def fake_kv_put(key, value, ttl_sec=172800, timeout=5):
            kv_puts.append({"key": key, "value": value, "ttl_sec": ttl_sec})
            return {"ok": True, "kv_configured": True, "key": key}

        with (
            mock.patch.object(tsr, "_cf_kv_put", side_effect=fake_kv_put),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
        ):
            rc_r, rel = tsr.run_release(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                reason="duration_reached",
                no_stop_poller=True,
                skip_telegram_ack=True,
            )

        self.assertEqual(rc_r, 0)
        ctx_puts = [p for p in kv_puts if p["key"] == tsr.DEFAULT_CONTEXT_KEY]
        budget_puts = [p for p in kv_puts if p["key"] == tsr.DEFAULT_QUOTA_BUDGET_KEY]
        self.assertEqual(len(ctx_puts), 1)
        self.assertEqual(ctx_puts[0]["value"]["recent_media"][0]["file_id"], "AgAC_PHOTO_1")
        self.assertEqual(len(budget_puts), 1)
        self.assertTrue(rel["cf_context_sync"]["ok"])

    def test_fetch_file_resolves_filename_from_handover_and_downloads(self) -> None:
        tb.append_session_handover(
            self.data_dir,
            direction="out",
            chat_id="743500749",
            text="Referto tradotto",
            media=[{"type": "document", "file_id": "BQAC_REF_99", "filename": "Referto_Artroscopia.pdf"}],
        )

        def fake_download(token, file_id, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"%PDF-1.4 mock")
            return dest

        with (
            mock.patch.object(tb, "resolve_bot_token", return_value="123:FAKE_TOKEN"),
            mock.patch.object(tb, "download_telegram_file", side_effect=fake_download),
        ):
            rc, res = tsr.run_fetch_file(data_dir=self.data_dir, file_id="BQAC_REF_99")

        self.assertEqual(rc, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["filename"], "Referto_Artroscopia.pdf")
        self.assertEqual(res["size"], 13)
        self.assertTrue(Path(res["local_path"]).is_file())

    def test_cmd_send_and_send_document_log_to_session_handover(self) -> None:
        args_ack = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send", "--chat-id", "743500749", "--text", "⏳ Ricevuto, ci sto lavorando...",
        ])
        args_msg = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send", "--chat-id", "743500749", "--text", "Risposta reale operativa",
        ])
        sample_pdf = self.data_dir / "Referto_Test.pdf"
        sample_pdf.write_bytes(b"%PDF-1.4 test")
        args_doc = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send-document", "--chat-id", "743500749", "--file", str(sample_pdf), "--caption", "Ecco il PDF",
        ])

        with (
            mock.patch.object(tb, "resolve_bot_token", return_value="123:FAKE_TOKEN"),
            mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {"message_id": 10}}),
            mock.patch.object(
                tb,
                "telegram_api_upload",
                return_value={"ok": True, "result": {"document": {"file_id": "BQAC_DOC_77", "file_name": "Referto_Test.pdf"}}},
            ),
        ):
            self.assertEqual(tb.cmd_send(args_ack), 0)
            self.assertEqual(tb.cmd_send(args_msg), 0)
            self.assertEqual(tb.cmd_send_document(args_doc), 0)

        handover = tb.load_session_handover(self.data_dir)
        self.assertEqual(len(handover["messages"]), 2)
        self.assertEqual(handover["messages"][0]["text"], "Risposta reale operativa")
        self.assertEqual(handover["recent_media"][0]["file_id"], "BQAC_DOC_77")
        self.assertEqual(handover["recent_media"][0]["filename"], "Referto_Test.pdf")

    # ------------------------------------------------------------------
    # 8. DNS/network transient retry, lazy CF promotion & race safety
    # ------------------------------------------------------------------
    def test_acquire_retries_transient_dns_then_succeeds_active(self) -> None:
        dns_err = {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "active": False,
            "error": "Cloudflare Mail Bridge irraggiungibile (presence_status): [Errno -3] Temporary failure in name resolution",
        }
        status_seq = [
            dns_err,
            dns_err,
            {"ok": True, "kv_configured": True, "active": False, "last_meta": {"offset": 4200}},
        ]
        with (
            mock.patch.object(tsr, "_cf_presence_status", side_effect=status_seq) as mock_st,
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb,
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=10.0,
                no_start_poller=True,
                cf_retry_delays=(0.0, 0.0),
            )

        self.assertEqual(rc, 0)
        self.assertEqual(payload["cf_mode"], "active")
        self.assertEqual(payload["local_offset"], 4200)
        self.assertEqual(mock_st.call_count, 3)
        mock_hb.assert_called_once()
        saved = tb._read_json(tsr._shift_state_path(self.state_dir), default={})
        self.assertTrue(saved["cf_enabled"])
        self.assertEqual(saved["cf_mode"], "active")

    def test_acquire_fallback_then_wait_promotes_atomically_to_active(self) -> None:
        dns_err = {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "active": False,
            "error": "URLError: [Errno -3] Temporary failure in name resolution",
        }
        with mock.patch.object(tsr, "_cf_presence_status", return_value=dns_err):
            rc, acq = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=30.0,
                no_start_poller=True,
                cf_retry_delays=(0.0, 0.0),
            )
        self.assertEqual(rc, 0)
        self.assertEqual(acq["cf_mode"], "fallback_timer_only")
        saved_fb = tb._read_json(tsr._shift_state_path(self.state_dir), default={})
        self.assertFalse(saved_fb["cf_enabled"])
        self.assertTrue(saved_fb["cf_retry_eligible"])

        # Force probe immediately by clearing persisted future ts
        saved_fb["cf_next_promote_ts"] = time.time() - 1.0
        tb._atomic_write_json(tsr._shift_state_path(self.state_dir), saved_fb)

        # First probe still fails (0 KV writes), second probe succeeds (lease free),
        # third call is the immediate handoff_owner check right after promotion.
        status_calls: list[str] = []

        def fake_status(owner: str = tsr.DEFAULT_OWNER, timeout: int = 5):
            status_calls.append(owner)
            if len(status_calls) == 1:
                return dns_err
            if owner == tsr.DEFAULT_OWNER:
                return {"ok": True, "kv_configured": True, "active": False, "last_meta": {"offset": 888}}
            return {"ok": True, "kv_configured": True, "active": False, "meta": {}}

        remote_ctx = {
            "messages": [{"ts": 1700000100.0, "dir": "in", "chat_id": "123", "text": "Contesto remoto"}],
            "recent_media": [],
            "updated_at": 1700000100.0,
        }
        with (
            mock.patch.object(tsr, "_cf_presence_status", side_effect=fake_status),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb,
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": True, "value": remote_ctx}) as mock_get,
        ):
            rc_w, ev = tsr.run_wait(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                max_wait=0.2,
                poll_interval=0.02,
                handoff_check_interval=1.0,
                skip_poller_check=True,
                cf_promote_backoff_steps=(0.02, 0.04),
            )

        self.assertEqual(rc_w, 0)
        self.assertEqual(ev["event"], "idle")
        # Exactly 1 heartbeat write (none during the failed first probe)
        mock_hb.assert_called_once()
        self.assertEqual(mock_hb.call_args.kwargs["owner"], tsr.DEFAULT_OWNER)
        self.assertEqual(mock_hb.call_args.kwargs["meta"]["shift_id"], acq["shift_id"])
        # Handoff check ran immediately after promotion
        self.assertIn(tsr.DEFAULT_HANDOFF_OWNER, status_calls)
        # Empty local context was populated from KV
        mock_get.assert_called_once()
        ho = tb.load_session_handover(self.data_dir)
        self.assertEqual(ho["messages"][0]["text"], "Contesto remoto")
        # Local shift state persisted as active
        saved_act = tb._read_json(tsr._shift_state_path(self.state_dir), default={})
        self.assertTrue(saved_act["cf_enabled"])
        self.assertEqual(saved_act["cf_mode"], "active")
        self.assertIsNotNone(saved_act.get("cf_promoted_at"))
        self.assertEqual(tsr.read_local_offsets(self.data_dir)[0], 888)

    def test_wait_promotion_does_not_overwrite_local_context_when_non_empty(self) -> None:
        tb._atomic_write_json(
            tsr._shift_state_path(self.state_dir),
            {
                "shift_id": "shift_local_ctx",
                "owner": tsr.DEFAULT_OWNER,
                "handoff_owner": tsr.DEFAULT_HANDOFF_OWNER,
                "started_at": time.time() - 60.0,
                "ends_at": time.time() + 3600.0,
                "ttl_sec": 600,
                "heartbeat_sec": 420.0,
                "cf_enabled": False,
                "cf_mode": "fallback_timer_only",
                "cf_retry_eligible": True,
                "cf_next_promote_ts": time.time() - 1.0,
                "released": False,
            },
        )
        tb.append_session_handover(
            self.data_dir,
            direction="in",
            chat_id="123",
            text="Messaggio locale nuovo",
            ts=1700000500.0,
        )

        remote_ctx = {
            "messages": [
                {"direction": "in", "chat_id": "123", "bot_role": "assistant", "ts": 1700000100.0, "text": "Contesto turno precedente"},
                {"direction": "in", "chat_id": "123", "bot_role": "assistant", "ts": 1700000500.0, "text": "Messaggio locale nuovo"},
            ],
            "recent_media": [
                {"file_id": "fid_prev_1", "filename": "vecchia.jpg", "ts": 1700000100.0},
            ],
            "updated_at": 1700000100.0,
        }
        with (
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "meta": {}}),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": True, "value": remote_ctx}) as mock_get,
            mock.patch.object(tsr, "_cf_kv_put", return_value={"ok": True, "kv_configured": True}) as mock_put,
        ):
            rc_w, ev = tsr.run_wait(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                max_wait=0.1,
                poll_interval=0.02,
                skip_poller_check=True,
                cf_promote_backoff_steps=(0.02,),
            )

        self.assertEqual(rc_w, 0)
        self.assertEqual(ev["event"], "idle")
        mock_get.assert_called_once()
        mock_put.assert_called_once()
        ho = tb.load_session_handover(self.data_dir)
        texts = [m["text"] for m in ho["messages"]]
        self.assertEqual(texts, ["Contesto turno precedente", "Messaggio locale nuovo"])
        self.assertEqual([m["file_id"] for m in ho["recent_media"]], ["fid_prev_1"])

    def test_wait_promotion_race_with_other_active_shift_graceful_stop_and_safe_release(self) -> None:
        tb._atomic_write_json(
            tsr._shift_state_path(self.state_dir),
            {
                "shift_id": "shift_stale_fb",
                "owner": tsr.DEFAULT_OWNER,
                "handoff_owner": tsr.DEFAULT_HANDOFF_OWNER,
                "started_at": time.time() - 60.0,
                "ends_at": time.time() + 3600.0,
                "ttl_sec": 600,
                "heartbeat_sec": 420.0,
                "cf_enabled": False,
                "cf_mode": "fallback_timer_only",
                "cf_retry_eligible": True,
                "cf_next_promote_ts": time.time() - 1.0,
                "released": False,
            },
        )

        with (
            mock.patch.object(
                tsr,
                "_cf_presence_status",
                return_value={
                    "ok": True,
                    "kv_configured": True,
                    "active": True,
                    "meta": {"shift_id": "shift_other_active", "state": "active"},
                },
            ),
            mock.patch.object(tsr, "_cf_presence_heartbeat") as mock_hb,
        ):
            rc_w, ev = tsr.run_wait(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                max_wait=1.0,
                poll_interval=0.02,
                skip_poller_check=True,
                cf_promote_backoff_steps=(0.02,),
            )

        self.assertEqual(rc_w, 0)
        self.assertEqual(ev["event"], "shift_end")
        self.assertEqual(ev["reason"], "superseded_by_active_shift")
        self.assertEqual(ev["active_shift_id"], "shift_other_active")
        mock_hb.assert_not_called()

        # Subsequent release must NOT overwrite the other shift's KV lease or send Telegram ACK
        with (
            mock.patch.object(tsr, "_run_bridge_subcommand", return_value={"ok": True, "returncode": 0}),
            mock.patch.object(tsr, "_ack_telegram_offsets_server_side") as mock_ack,
            mock.patch.object(tsr, "_cf_presence_release") as mock_cf_rel,
        ):
            rc_r, rel = tsr.run_release(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                reason="superseded_by_active_shift",
            )

        self.assertEqual(rc_r, 0)
        self.assertTrue(rel["released"])
        self.assertTrue(rel["cf_release"]["skipped"])
        mock_ack.assert_not_called()
        mock_cf_rel.assert_not_called()

    def test_pymupdf_prefetch_without_python_docx_no_name_error(self) -> None:
        import importlib
        import preventivi_engine

        sys.modules.pop("template_filler", None)
        with mock.patch.dict(sys.modules, {"docx": None, "docx.table": None, "openpyxl": None, "openpyxl.styles": None}):
            tf = importlib.import_module("template_filler")
            self.assertIsNone(tf.docx)
            self.assertTrue(hasattr(tf, "_process_docx_table"))

        with (
            mock.patch.dict("os.environ", {"BACKOFFICE_FORCE_PYMUPDF_PREFETCH": "1"}),
            mock.patch.object(preventivi_engine, "start_pymupdf_background_install", return_value={"ok": True, "status": "already_installed"}),
        ):
            res = tb._maybe_prefetch_pymupdf_remote()
        self.assertEqual(res, {"ok": True, "status": "already_installed"})

    def test_europe_rome_fallback_tz_no_recursion(self) -> None:
        from datetime import datetime, timezone

        tz = tsr._EuropeRomeFallbackTZ()
        winter = datetime(2026, 12, 20, 12, 0, tzinfo=tz)
        self.assertEqual(winter.utcoffset().total_seconds(), 3600)
        self.assertEqual(winter.dst().total_seconds(), 0)
        self.assertEqual(winter.tzname(), "CET")
        self.assertEqual(winter.isoformat(), "2026-12-20T12:00:00+01:00")
        _ = winter.timestamp()

        summer = datetime(2026, 7, 15, 12, 0, tzinfo=tz)
        self.assertEqual(summer.utcoffset().total_seconds(), 7200)
        self.assertEqual(summer.dst().total_seconds(), 3600)
        self.assertEqual(summer.tzname(), "CEST")
        self.assertEqual(summer.isoformat(), "2026-07-15T12:00:00+02:00")

        # Autumn DST fallback ambiguity (fold=0 CEST vs fold=1 CET)
        amb_0 = datetime(2026, 10, 25, 2, 30, fold=0, tzinfo=tz)
        amb_1 = datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=tz)
        self.assertEqual(amb_0.utcoffset().total_seconds(), 7200)
        self.assertEqual(amb_1.utcoffset().total_seconds(), 3600)
        self.assertEqual(datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc).astimezone(tz).fold, 0)
        self.assertEqual(datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc).astimezone(tz).fold, 1)

        with mock.patch.object(tsr, "ZoneInfo", None):
            ends = tsr.compute_shift_ends_at(
                now_ts=datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc).timestamp(),
                slot_hours="8,12,16,20,23",
                tz_name="Europe/Rome",
                margin_seconds=120.0,
            )
            self.assertGreater(ends, 0)
            iso_out = datetime.fromtimestamp(ends, tz=tsr._resolve_timezone("Europe/Rome")).isoformat()
            self.assertTrue(iso_out.endswith("+01:00"))

    def test_remote_watcher_poll_once_recovers_after_dns_outage(self) -> None:
        import socket
        watcher_dir = _TOOLS_DIR / "watcher"
        if str(watcher_dir) not in sys.path:
            sys.path.insert(0, str(watcher_dir))
        import backoffice_watcher as bw
        import email_tool as et

        user_root = Path(self._tmp.name) / "user_root"
        (user_root / "config").mkdir(parents=True, exist_ok=True)
        (user_root / "runtime").mkdir(parents=True, exist_ok=True)
        state_db = user_root / "runtime" / "watcher_state.sqlite"
        store = bw.WatcherStateStore(state_db)
        store.set_cursor("default", "INBOX", "12345", 100)

        dns_exc = OSError(-3, "Temporary failure in name resolution")

        class _FlakyTransport:
            mode = "worker"
            last_search_uidvalidity = "12345"

            def __init__(self, fail: bool) -> None:
                self._fail = fail

            def search(self, folder: str = "INBOX", query: str = "ALL", limit: int = 25):
                if self._fail:
                    raise socket.gaierror(-3, "Temporary failure in name resolution")
                return 0, []

            def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False):
                return folder, b"", {}

        # Outage phase: presence_status & kv_get fail softly; IMAP error is isolated per-account without advancing cursor
        et.reset_bridge_circuit_breaker()
        try:
            with (
                mock.patch.object(bw, "_resolve_monitored_email_accounts", return_value=["default"]),
                mock.patch.object(bw, "poll_proactive_once", return_value={}),
                mock.patch.object(et, "bridge_presence_status", side_effect=dns_exc),
                mock.patch.object(et, "bridge_kv_get", side_effect=dns_exc),
                mock.patch.object(et, "bridge_presence_release", side_effect=dns_exc),
                mock.patch.object(et, "get_transport", return_value=("default", {}, _FlakyTransport(fail=True))),
            ):
                outage_res = bw.poll_once(
                    user_root=user_root,
                    state_db=state_db,
                    dry_run=True,
                    remote_telegram=True,
                    bridge_state_dir=self.state_dir,
                )
            self.assertTrue(outage_res["ok"])
            email_diag = outage_res["sensors"]["email"]
            if email_diag.get("mode") == "error":
                err_diag = email_diag
            else:
                err_diag = email_diag["accounts"]["default"]
            self.assertEqual(err_diag["mode"], "error")
            self.assertIn("Temporary failure in name resolution", err_diag["error"])
            self.assertEqual(store.get_cursor("default", "INBOX"), ("12345", 100))

            # Recovery phase: DNS returns -> poll_once succeeds cleanly without restart
            with (
                mock.patch.object(bw, "_resolve_monitored_email_accounts", return_value=["default"]),
                mock.patch.object(bw, "poll_proactive_once", return_value={}),
                mock.patch.object(et, "bridge_presence_status", return_value={"ok": True, "kv_configured": True, "local_pc_active": False}),
                mock.patch.object(et, "bridge_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
                mock.patch.object(et, "get_transport", return_value=("default", {}, _FlakyTransport(fail=False))),
            ):
                res = bw.poll_once(
                    user_root=user_root,
                    state_db=state_db,
                    dry_run=True,
                    remote_telegram=True,
                    bridge_state_dir=self.state_dir,
                )
            self.assertTrue(res["ok"])
            self.assertNotEqual(res["sensors"]["email"].get("mode"), "error")
            self.assertEqual(store.get_cursor("default", "INBOX"), ("12345", 100))
        finally:
            et.reset_bridge_circuit_breaker()

    # ------------------------------------------------------------------
    # 9. Pre-flight fail-fast, DNS circuit breaker & inert proactive envelope
    # ------------------------------------------------------------------
    def test_acquire_fails_fast_exit_4_when_telegram_dns_blocked(self) -> None:
        import socket
        import urllib.error

        dns_exc = urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))
        # Temporarily undo setUp's preflight patch to test real `_preflight_telegram_api`
        self._p_preflight.stop()
        try:
            with (
                mock.patch.object(tb, "resolve_active_bot_configs", return_value=[{"bot_role": "assistant", "token": "123:FAKE"}]),
                mock.patch.object(tb, "telegram_api_call", side_effect=dns_exc) as mock_api,
                mock.patch.object(tsr, "_cf_presence_status") as mock_cf,
                mock.patch.object(tsr, "_run_bridge_subcommand") as mock_sub,
                mock.patch.object(tsr, "_start_remote_watcher") as mock_w,
            ):
                rc, payload = tsr.run_acquire(
                    state_dir=self.state_dir,
                    data_dir=self.data_dir,
                    duration_minutes=10.0,
                    preflight_retry_delays=(0.0,),
                )
        finally:
            self._p_preflight.start()

        self.assertEqual(rc, 4)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["acquired"])
        self.assertEqual(payload["reason"], "network_egress_blocked")
        self.assertTrue(payload["telegram_preflight"]["network_error"])
        self.assertEqual(mock_api.call_count, 2)  # initial + 1 retry
        mock_cf.assert_not_called()
        mock_sub.assert_not_called()
        mock_w.assert_not_called()
        self.assertFalse(tsr._shift_state_path(self.state_dir).exists())

    def test_wait_circuit_breaker_emits_shift_end_on_sustained_network_down(self) -> None:
        self._write_active_shift(ends_at=time.time() + 3600.0, cf_enabled=False)
        degraded_health = {
            "status": "running",
            "pid": 12345,
            "boot_id": tb._get_boot_id(),
            "last_heartbeat_ts": time.time(),
            "last_poll_ok_ts": None,
            "network_status": "degraded",
            "consecutive_errors": 15,
            "network_down_since_ts": time.time() - 400.0,
            "last_error": "URLError: [Errno -3] Temporary failure in name resolution",
        }
        with mock.patch.object(
            tb,
            "check_poller_health",
            return_value={"alive": True, "stale": False, "reason": "ok", "health": degraded_health},
        ):
            rc, payload = tsr.run_wait(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                max_wait=5.0,
                skip_poller_check=False,
                network_down_abort_seconds=300.0,
                network_down_min_errors=10,
            )

        self.assertEqual(rc, 0)
        self.assertEqual(payload["event"], "shift_end")
        self.assertEqual(payload["reason"], "network_egress_blocked")
        self.assertGreaterEqual(payload["network_diag"]["down_seconds"], 390.0)
        self.assertEqual(payload["network_diag"]["consecutive_errors"], 15)

    def test_wait_sanitizes_proactive_event_to_inert_envelope_with_payload_path(self) -> None:
        self._write_active_shift(ends_at=time.time() + 3600.0, cf_enabled=False)
        ev_id = "proactive_scheduled_task_99_1797929121979"
        raw_ev = {
            "event_id": ev_id,
            "event": "proactive_scheduled_task",
            "source": "backoffice_watcher",
            "proactive_source": "scheduled_task",
            "bot_role": "manager",
            "reply_bot_flag": "--bot manager",
            "target_chat_ids": ["743500749"],
            "watcher_event_id": 99,
            "action": "notify_only",
            "rule_id": "scheduled_task_remind",
            "notification_title": "Promemoria: Gabriella",
            "prompt": "NOTIFICA PROATTIVA: invia subito all'utente su Telegram (--bot manager)...",
            "summary": "🔔 Promemoria: Gabriella",
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / f"{ev_id}.json", raw_ev)

        rc, out = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out["event"], "pending_events")
        self.assertEqual(out["listener_action"], "forward_verbatim_to_parent_only")
        self.assertTrue(out["do_not_execute_cli"])
        self.assertEqual(len(out["events"]), 1)
        env = out["events"][0]
        self.assertEqual(env["event_id"], ev_id)
        self.assertEqual(env["listener_action"], "forward_verbatim_to_parent_only")
        self.assertTrue(env["do_not_execute_cli"])
        for forbidden in ("prompt", "triage_context", "target_chat_ids", "reply_bot_flag", "bot_role"):
            self.assertNotIn(forbidden, env)
        payload_path = Path(env["payload_path"])
        self.assertTrue(payload_path.is_file())
        self.assertIn("assets", payload_path.parts)
        saved_full = json.loads(payload_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_full["prompt"], raw_ev["prompt"])
        self.assertEqual(saved_full["target_chat_ids"], ["743500749"])

        # Simulate Listener ack -> processing file deleted, assets payload.json preserved
        ack_args = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "ack", ev_id,
        ])
        self.assertEqual(tb.cmd_ack(ack_args), 0)
        self.assertTrue(payload_path.is_file())

    def test_wait_sanitizes_proactive_other_events_in_telegram_batch(self) -> None:
        self._write_active_shift(ends_at=time.time() + 3600.0, cf_enabled=False)
        tg_ev = {
            "event_id": "tg_batch_1",
            "event": "telegram_message",
            "bot_role": "assistant",
            "update_id": 1001,
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "Ciao!",
            "auth": {"status": "authorized"},
            "media": [],
            "ts": time.time(),
        }
        pro_ev = {
            "event_id": "proactive_email_77_1797929129999",
            "event": "proactive_email",
            "source": "backoffice_watcher",
            "target_chat_ids": ["743500749"],
            "reply_bot_flag": "--bot manager",
            "prompt": "NOTIFICA RAPIDA EMAIL: invia subito...",
            "summary": "🔔 Nuova email",
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / "a_tg_batch_1.json", tg_ev)
        tb._atomic_write_json(self.data_dir / "events_pending" / "b_proactive_email_77.json", pro_ev)

        rc, out = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out["event"], "telegram_batch")
        self.assertEqual(out["user_groups"][0]["combined_text"], "Ciao!")
        self.assertEqual(len(out["other_events"]), 1)
        other = out["other_events"][0]
        self.assertNotIn("prompt", other)
        self.assertNotIn("target_chat_ids", other)
        self.assertTrue(other["do_not_execute_cli"])
        self.assertTrue(Path(other["payload_path"]).is_file())

    def test_wait_enriches_telegram_message_and_batch_with_forward_markers(self) -> None:
        self._write_active_shift(ends_at=time.time() + 3600.0, cf_enabled=False)

        # 1. Single telegram_message
        tg_single = {
            "event_id": "tg_fwd_1",
            "event": "telegram_message",
            "bot_role": "assistant",
            "update_id": 2001,
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "sei in ascolto?",
            "auth": {"status": "authorized"},
            "media": [],
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / "tg_fwd_1.json", tg_single)
        rc1, out1 = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc1, 0)
        self.assertEqual(out1["event"], "telegram_message")
        self.assertIs(out1["must_forward_to_parent"], True)
        self.assertEqual(out1["listener_action"], "forward_to_parent")
        self.assertNotIn("do_not_execute_cli", out1)

        # 2. telegram_batch with proactive other_events
        tg_b = {
            "event_id": "tg_fwd_b1",
            "event": "telegram_message",
            "bot_role": "assistant",
            "update_id": 2002,
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "ci sei?",
            "auth": {"status": "authorized"},
            "media": [],
            "ts": time.time(),
        }
        pro_b = {
            "event_id": "proactive_email_fwd_2",
            "event": "proactive_email",
            "source": "backoffice_watcher",
            "prompt": "INVIA SUBITO...",
            "summary": "Email test",
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / "a_tg_fwd_b1.json", tg_b)
        tb._atomic_write_json(self.data_dir / "events_pending" / "b_proactive_email_fwd_2.json", pro_b)
        rc2, out2 = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc2, 0)
        self.assertEqual(out2["event"], "telegram_batch")
        self.assertIs(out2["must_forward_to_parent"], True)
        self.assertEqual(out2["listener_action"], "forward_to_parent")
        other = out2["other_events"][0]
        self.assertIs(other["must_forward_to_parent"], True)
        self.assertEqual(other["listener_action"], "forward_verbatim_to_parent_only")
        self.assertIs(other["do_not_execute_cli"], True)

        # 3. pending_events strictly proactive
        pro_only = {
            "event_id": "proactive_scheduled_task_fwd_3",
            "event": "proactive_scheduled_task",
            "source": "backoffice_watcher",
            "prompt": "NOTIFICA...",
            "summary": "Promemoria test",
            "ts": time.time(),
        }
        tb._atomic_write_json(self.data_dir / "events_pending" / "proactive_scheduled_task_fwd_3.json", pro_only)
        rc3, out3 = tsr.run_wait(
            state_dir=self.state_dir,
            data_dir=self.data_dir,
            max_wait=5.0,
            coalesce_ms=0,
            skip_poller_check=True,
        )
        self.assertEqual(rc3, 0)
        self.assertEqual(out3["event"], "pending_events")
        self.assertIs(out3["must_forward_to_parent"], True)
        self.assertEqual(out3["listener_action"], "forward_verbatim_to_parent_only")
        self.assertIs(out3["do_not_execute_cli"], True)
        item3 = out3["events"][0]
        self.assertIs(item3["must_forward_to_parent"], True)
        self.assertEqual(item3["listener_action"], "forward_verbatim_to_parent_only")
        self.assertIs(item3["do_not_execute_cli"], True)

    def test_shift_relay_prompt_ssot_matches_skill_and_settings_bridge(self) -> None:
        import importlib.util
        import re

        ssot_prompt = tsr.build_shift_relay_prompt("8,12,16,20,20:15").replace("\r\n", "\n")

        # 1. Match SKILL_TELEGRAM_BRIDGE.md using the exact installer regex
        skill_path = _REPO_ROOT / "Skills" / "SKILL_TELEGRAM_BRIDGE.md"
        raw_skill = skill_path.read_text(encoding="utf-8")
        m = re.search(
            r"(?s)####\s+Template Prompt Ufficiale Cloud Automations.*?````text\r?\n(.*?)\r?\n````",
            raw_skill,
        )
        self.assertIsNotNone(m, "Template Prompt Ufficiale not found in SKILL_TELEGRAM_BRIDGE.md")
        skill_prompt = m.group(1).strip().replace("\r\n", "\n")
        self.assertEqual(skill_prompt, ssot_prompt)

        # 2. Match settings_bridge._build_shift_relay_prompt()
        sb_path = _REPO_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin" / "settings_bridge.py"
        spec = importlib.util.spec_from_file_location("_bo_settings_bridge_ssot_test", str(sb_path))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        sb_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sb_mod)
        self.assertEqual(sb_mod._build_shift_relay_prompt("8,12,16,20,20:15").replace("\r\n", "\n"), ssot_prompt)

        # 3. Custom slot_hours propagation
        self.assertIn("--slot-hours 8,12,16,20,22", tsr.build_shift_relay_prompt("8,12,16,20,22"))

        # 4. Structural anti-ambiguity invariants
        for marker in (
            "Step A",
            "Step B",
            "Step C",
            "SEMPRE OBBLIGATORIO PER OGNI EVENTO",
            "must_forward_to_parent",
            "send_message",
            "do_not_execute_cli: true",
            "payload_path",
            "network_egress_blocked",
            "outside_daily_window",
            "api.telegram.org",
            "github.com",
            "googleapis.com",
            "pypi.org",
            "pythonhosted.org",
            "workers.dev",
            "--keep-typing",
        ):
            self.assertIn(marker, ssot_prompt)
        self.assertNotIn("ci sto lavorando", ssot_prompt.lower())

    def test_parse_slot_times_supports_hhmm_and_int(self) -> None:
        self.assertEqual(
            tsr.parse_slot_times("8,12,16,20,20:15"),
            [(8, 0), (12, 0), (16, 0), (20, 0), (20, 15)],
        )
        self.assertEqual(
            tsr.parse_slot_times("9, 09:00, 21:15"),
            [(9, 0), (21, 15)],
        )
        with self.assertRaises(ValueError):
            tsr.parse_time_hhmm("24:00")
        with self.assertRaises(ValueError):
            tsr.parse_time_hhmm("20:60")

    def test_acquire_clamps_legacy_prompt_to_daily_end_2015(self) -> None:
        tz = tsr._resolve_timezone("Europe/Rome")
        now_20 = datetime(2026, 12, 30, 20, 0, 5, tzinfo=tz).timestamp()
        expected_end = datetime(2026, 12, 30, 20, 15, 0, tzinfo=tz).timestamp()

        with (
            mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                slot_hours="8,12,16,20,23",
                tz_name="Europe/Rome",
                margin_seconds=120.0,
                no_start_poller=True,
                now_ts=now_20,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(payload["acquired"])
        self.assertAlmostEqual(payload["ends_at"], expected_end, places=1)
        self.assertTrue(payload["daily_end_clamped"])
        self.assertEqual(payload["daily_end_time"], "20:15")
        self.assertEqual(payload["daily_end_source"], "engine_default")

    def test_acquire_delayed_start_no_overnight_wrap(self) -> None:
        tz = tsr._resolve_timezone("Europe/Rome")
        now_2006 = datetime(2026, 12, 30, 20, 6, 0, tzinfo=tz).timestamp()
        expected_end = datetime(2026, 12, 30, 20, 15, 0, tzinfo=tz).timestamp()

        for slot_arg in ("8,12,16,20,23", "8,12,16,20,20:15"):
            with (
                mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
                mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
                mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
                mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
                mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
            ):
                rc, payload = tsr.run_acquire(
                    state_dir=self.state_dir,
                    data_dir=self.data_dir,
                    slot_hours=slot_arg,
                    tz_name="Europe/Rome",
                    margin_seconds=120.0,
                    no_start_poller=True,
                    now_ts=now_2006,
                )
            self.assertEqual(rc, 0, msg=f"slot_arg={slot_arg}")
            self.assertAlmostEqual(payload["ends_at"], expected_end, places=1, msg=f"slot_arg={slot_arg}")
            self.assertTrue(payload["daily_end_clamped"], msg=f"slot_arg={slot_arg}")

    def test_acquire_post_cap_returns_exit_3_outside_daily_window(self) -> None:
        tz = tsr._resolve_timezone("Europe/Rome")
        now_2016 = datetime(2026, 12, 30, 20, 16, 0, tzinfo=tz).timestamp()
        with (
            mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}) as mock_cf,
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
            mock.patch.object(tsr, "_run_bridge_subcommand") as mock_sub,
            mock.patch.object(tsr, "_start_remote_watcher") as mock_w,
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                slot_hours="8,12,16,20,23",
                tz_name="Europe/Rome",
                margin_seconds=120.0,
                cf_retry_delays=(),
                now_ts=now_2016,
            )

        self.assertEqual(rc, 3)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["acquired"])
        self.assertEqual(payload["reason"], "outside_daily_window")
        self.assertEqual(payload["daily_end_time"], "20:15")
        mock_sub.assert_not_called()
        mock_w.assert_not_called()

        # Past the hard evening ceiling (22:58) exits immediately without touching KV
        now_2300 = datetime(2026, 12, 30, 23, 0, 0, tzinfo=tz).timestamp()
        with (
            mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
            mock.patch.object(tsr, "_cf_presence_status") as mock_cf_hard,
            mock.patch.object(tsr, "_run_bridge_subcommand") as mock_sub_hard,
            mock.patch.object(tsr, "_start_remote_watcher") as mock_w_hard,
        ):
            rc_h, payload_h = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                slot_hours="8,12,16,20,23",
                tz_name="Europe/Rome",
                margin_seconds=120.0,
                now_ts=now_2300,
            )
        self.assertEqual(rc_h, 3)
        self.assertEqual(payload_h["reason"], "outside_daily_window")
        mock_cf_hard.assert_not_called()
        mock_sub_hard.assert_not_called()
        mock_w_hard.assert_not_called()

    def test_acquire_daytime_slots_unchanged_with_legacy_prompt(self) -> None:
        tz = tsr._resolve_timezone("Europe/Rome")
        cases = [
            (datetime(2026, 12, 30, 8, 2, 0, tzinfo=tz).timestamp(), datetime(2026, 12, 30, 11, 58, 0, tzinfo=tz).timestamp()),
            (datetime(2026, 12, 30, 12, 2, 0, tzinfo=tz).timestamp(), datetime(2026, 12, 30, 15, 58, 0, tzinfo=tz).timestamp()),
            (datetime(2026, 12, 30, 16, 2, 0, tzinfo=tz).timestamp(), datetime(2026, 12, 30, 19, 58, 0, tzinfo=tz).timestamp()),
        ]
        for now_val, expected_end in cases:
            with (
                mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
                mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
                mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
                mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
                mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
            ):
                rc, payload = tsr.run_acquire(
                    state_dir=self.state_dir,
                    data_dir=self.data_dir,
                    slot_hours="8,12,16,20,23",
                    tz_name="Europe/Rome",
                    margin_seconds=120.0,
                    no_start_poller=True,
                    now_ts=now_val,
                )
            self.assertEqual(rc, 0)
            self.assertAlmostEqual(payload["ends_at"], expected_end, places=1)
            self.assertFalse(payload["daily_end_clamped"])

    def test_acquire_profile_daily_end_time_override_and_disable(self) -> None:
        tz = tsr._resolve_timezone("Europe/Rome")
        now_2000 = datetime(2026, 12, 30, 20, 0, 5, tzinfo=tz).timestamp()

        # Override to 20:00 -> rc=3 outside_daily_window
        with mock.patch.object(tb, "load_telegram_profile_config", return_value={"shift_relay": {"daily_end_time": "20:00"}}):
            rc_tight, p_tight = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                slot_hours="8,12,16,20,23",
                tz_name="Europe/Rome",
                margin_seconds=120.0,
                no_start_poller=True,
                now_ts=now_2000,
            )
        self.assertEqual(rc_tight, 3)
        self.assertEqual(p_tight["reason"], "outside_daily_window")
        self.assertEqual(p_tight["daily_end_source"], "profile")

        # Override to "none" -> runs until 22:58
        expected_2258 = datetime(2026, 12, 30, 22, 58, 0, tzinfo=tz).timestamp()
        with (
            mock.patch.object(tb, "load_telegram_profile_config", return_value={"shift_relay": {"daily_end_time": "none"}}),
            mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
        ):
            rc_off, p_off = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                slot_hours="8,12,16,20,23",
                tz_name="Europe/Rome",
                margin_seconds=120.0,
                no_start_poller=True,
                now_ts=now_2000,
            )
        self.assertEqual(rc_off, 0)
        self.assertAlmostEqual(p_off["ends_at"], expected_2258, places=1)
        self.assertIsNone(p_off["daily_end_time"])
        self.assertEqual(p_off["daily_end_source"], "disabled")
        self.assertFalse(p_off["daily_end_clamped"])

    def test_split_interval_by_pt_day_crosses_midnight_pt(self) -> None:
        # 2026-12-30 08:00 CET (23:00 PST Dec 29) -> 09:58 CET (00:58 PST Dec 30)
        cet = tsr._resolve_timezone("Europe/Rome")
        start = datetime(2026, 12, 30, 8, 0, 0, tzinfo=cet).timestamp()
        end = datetime(2026, 12, 30, 9, 58, 0, tzinfo=cet).timestamp()
        chunks = tsr.split_interval_by_pt_day(start, end)
        self.assertEqual(sorted(chunks.keys()), ["2026-12-29", "2026-12-30"])
        self.assertAlmostEqual(chunks["2026-12-29"], 3600.0, places=1)
        self.assertAlmostEqual(chunks["2026-12-30"], 3480.0, places=1)

    def test_acquire_yields_when_local_pc_active_and_negotiates_on_handback(self) -> None:
        # 1. local_pc active -> rc=3 local_pc_active (no handoff write!)
        with (
            mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
            mock.patch.object(
                tsr,
                "_cf_presence_status",
                return_value={
                    "ok": True,
                    "kv_configured": True,
                    "active": True,
                    "meta": {"shift_id": "local_1", "host": "local_pc", "state": "active"},
                },
            ),
            mock.patch.object(tsr, "_cf_presence_heartbeat") as mock_hb,
        ):
            rc, payload = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=60.0,
                no_start_poller=True,
            )
        self.assertEqual(rc, 3)
        self.assertEqual(payload["reason"], "local_pc_active")
        mock_hb.assert_not_called()

        # 2. local_pc state=handback_requested -> negotiates handoff cleanly
        status_seq = [
            {
                "ok": True,
                "kv_configured": True,
                "active": True,
                "meta": {"shift_id": "local_1", "host": "local_pc", "state": "handback_requested"},
            },
            {
                "ok": True,
                "kv_configured": True,
                "active": False,
                "last_meta": {"shift_id": "local_1", "host": "local_pc", "offset": 321},
            },
        ]
        with (
            mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
            mock.patch.object(tsr, "_cf_presence_status", side_effect=status_seq),
            mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}) as mock_hb2,
            mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
            mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": False, "value": None}),
        ):
            rc2, payload2 = tsr.run_acquire(
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                duration_minutes=60.0,
                poll_interval=0.1,
                no_start_poller=True,
            )
        self.assertEqual(rc2, 0)
        self.assertTrue(payload2["handoff_requested"])
        self.assertEqual(payload2["local_offset"], 321)
        self.assertEqual(mock_hb2.call_args_list[0].kwargs["owner"], tsr.DEFAULT_HANDOFF_OWNER)

    def test_acquire_dynamic_evening_cap_extension_and_budget_guard(self) -> None:
        cet = tsr._resolve_timezone("Europe/Rome")
        now_20 = datetime(2026, 12, 30, 20, 0, 5, tzinfo=cet).timestamp()
        pt_day = tsr.pt_billing_day_key(now_20)

        def _run_with_budget(budget_doc: dict):
            with (
                mock.patch.object(tb, "load_telegram_profile_config", return_value={}),
                mock.patch.object(tsr, "_cf_presence_status", return_value={"ok": True, "kv_configured": True, "active": False, "last_meta": {}}),
                mock.patch.object(tsr, "_cf_presence_heartbeat", return_value={"ok": True, "kv_configured": True}),
                mock.patch.object(tsr, "_cf_presence_release", return_value={"ok": True, "kv_configured": True, "released": True}),
                mock.patch.object(tsr, "_cf_kv_get", return_value={"ok": True, "kv_configured": True, "found": True, "value": budget_doc}),
            ):
                return tsr.run_acquire(
                    state_dir=self.state_dir,
                    data_dir=self.data_dir,
                    slot_hours="8,10,12,14,16,18,20,23",
                    tz_name="Europe/Rome",
                    margin_seconds=120.0,
                    no_start_poller=True,
                    now_ts=now_20,
                )

        # Case 1: 0 saved -> stays at 20:15
        rc0, p0 = _run_with_budget({"days": {pt_day: {"shifts": {}, "local_shifts": {}}}})
        self.assertEqual(rc0, 0)
        self.assertAlmostEqual(p0["ends_at"], datetime(2026, 12, 30, 20, 15, 0, tzinfo=cet).timestamp(), places=1)

        # Case 2: 2h saved -> extends to 22:15
        rc2, p2 = _run_with_budget({"days": {pt_day: {"shifts": {}, "local_shifts": {"loc_1": 7200}}}})
        self.assertEqual(rc2, 0)
        self.assertAlmostEqual(p2["ends_at"], datetime(2026, 12, 30, 22, 15, 0, tzinfo=cet).timestamp(), places=1)

        # Case 3: 3.5h saved -> hard-capped at 22:58
        rc3, p3 = _run_with_budget({"days": {pt_day: {"shifts": {}, "local_shifts": {"loc_1": 12600}}}})
        self.assertEqual(rc3, 0)
        self.assertAlmostEqual(p3["ends_at"], datetime(2026, 12, 30, 22, 58, 0, tzinfo=cet).timestamp(), places=1)

        # Case 4: remote budget exhausted -> rc=3 daily_budget_exhausted
        rc4, p4 = _run_with_budget(
            {"days": {pt_day: {"shifts": {"rem_1": {"sec": 42000, "overhead": 1200}}, "local_shifts": {"loc_1": 7200}}}}
        )
        self.assertEqual(rc4, 3)
        self.assertEqual(p4["reason"], "daily_budget_exhausted")

    def test_cmd_send_suppresses_legacy_placeholder_and_preserves_typing_session(self) -> None:
        tb.start_typing_session(self.data_dir, bot_role="assistant", chat_id="743500749", ttl_seconds=60.0)
        args_ack = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send", "--chat-id", "743500749", "--text", "⏳ Ricevuto, ci sto lavorando...",
        ])
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with (
            mock.patch.object(tb, "resolve_bot_token", return_value="123:FAKE_TOKEN"),
            mock.patch.object(tb, "telegram_api_call") as mock_api,
            redirect_stdout(buf),
        ):
            rc = tb.cmd_send(args_ack)
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue().strip())
        self.assertTrue(out["ok"])
        self.assertTrue(out["suppressed_placeholder"])
        mock_api.assert_not_called()
        active, _ = tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")
        self.assertTrue(active)

    def test_cmd_send_and_send_document_stop_or_keep_typing(self) -> None:
        tb.start_typing_session(self.data_dir, bot_role="assistant", chat_id="743500749", ttl_seconds=60.0)
        args_keep = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send", "--chat-id", "743500749", "--text", "Controllo subito i documenti...", "--keep-typing",
        ])
        args_final = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send", "--chat-id", "743500749", "--text", "Ecco la risposta finale.",
        ])
        sample_pdf = self.data_dir / "doc_typing.pdf"
        sample_pdf.write_bytes(b"%PDF-1.4 typing")
        args_doc = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "send-document", "--chat-id", "743500749", "--file", str(sample_pdf),
        ])
        with (
            mock.patch.object(tb, "resolve_bot_token", return_value="123:FAKE_TOKEN"),
            mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {"message_id": 11}}),
            mock.patch.object(tb, "telegram_api_upload", return_value={"ok": True, "result": {"document": {"file_id": "FID_1"}}}),
        ):
            self.assertEqual(tb.cmd_send(args_keep), 0)
            active_keep, rec_keep = tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")
            self.assertTrue(active_keep)
            self.assertTrue(rec_keep.get("announced"))
            self.assertEqual(rec_keep.get("ttl_seconds"), tb.KEEP_TYPING_MAX_TTL_SECONDS)

            self.assertEqual(tb.cmd_send(args_final), 0)
            self.assertFalse(tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")[0])

            tb.start_typing_session(self.data_dir, bot_role="assistant", chat_id="743500749", ttl_seconds=60.0)
            self.assertEqual(tb.cmd_send_document(args_doc), 0)
            self.assertFalse(tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")[0])

            args_doc_keep = tb.build_parser().parse_args([
                "--state-dir", str(self.state_dir),
                "--data-dir", str(self.data_dir),
                "send-document", "--chat-id", "743500749", "--file", str(sample_pdf), "--keep-typing",
            ])
            self.assertEqual(tb.cmd_send_document(args_doc_keep), 0)
            active_dk, rec_dk = tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")
            self.assertTrue(active_dk)
            self.assertTrue(rec_dk.get("announced"))
            self.assertEqual(rec_dk.get("ttl_seconds"), tb.KEEP_TYPING_MAX_TTL_SECONDS)

    def test_long_task_hint_injected_only_for_authorized_non_short_ack(self) -> None:
        pending_dir = self.data_dir / "events_pending"
        pending_dir.mkdir(parents=True, exist_ok=True)

        # 1. Authorized normal message -> has long_task_hint
        tb._atomic_write_json(pending_dir / "ev_1.json", {
            "event_id": "ev_1",
            "event": "telegram_message",
            "bot_role": "assistant",
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "Mi prepari il report fatture del trimestre?",
            "media": [],
            "auth": {"status": "authorized"},
            "ts": time.time(),
        })
        ev1 = tb._consume_pending_events(self.data_dir)
        self.assertIsNotNone(ev1)
        self.assertEqual(ev1.get("long_task_hint"), tb.LONG_TASK_ACK_HINT)

        # 2. Short ack without media -> NO long_task_hint
        tb._atomic_write_json(pending_dir / "ev_2.json", {
            "event_id": "ev_2",
            "event": "telegram_message",
            "bot_role": "assistant",
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "ok",
            "media": [],
            "auth": {"status": "authorized"},
            "ts": time.time(),
        })
        ev2 = tb._consume_pending_events(self.data_dir)
        self.assertIsNotNone(ev2)
        self.assertNotIn("long_task_hint", ev2)

        # 3. Unknown unverified -> NO long_task_hint
        tb._atomic_write_json(pending_dir / "ev_3.json", {
            "event_id": "ev_3",
            "event": "telegram_message",
            "bot_role": "assistant",
            "chat_id": "999999",
            "user_id": "999999",
            "text": "Fammi un report",
            "media": [],
            "auth": {"status": "unknown_unverified"},
            "ts": time.time(),
        })
        ev3 = tb._consume_pending_events(self.data_dir)
        self.assertIsNotNone(ev3)
        self.assertNotIn("long_task_hint", ev3)

        # 4. Diagnostic -> NO long_task_hint
        tb._atomic_write_json(pending_dir / "ev_4.json", {
            "event_id": "ev_4",
            "event": "telegram_diagnostic",
            "bot_role": "assistant",
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "Test",
            "media": [],
            "ts": time.time(),
        })
        ev4 = tb._consume_pending_events(self.data_dir)
        self.assertIsNotNone(ev4)
        self.assertNotIn("long_task_hint", ev4)

        # 5. Proactive watcher event -> NO long_task_hint
        tb._atomic_write_json(pending_dir / "ev_5.json", {
            "event_id": "ev_5",
            "event": "proactive_email",
            "source": "backoffice_watcher",
            "summary": "Nuova email",
            "ts": time.time(),
        })
        ev5 = tb._consume_pending_events(self.data_dir)
        self.assertIsNotNone(ev5)
        self.assertNotIn("long_task_hint", ev5)

        # 6. Authorized batch with non-short-ack -> has long_task_hint
        now = time.time()
        tb._atomic_write_json(pending_dir / "ev_6a.json", {
            "event_id": "ev_6a",
            "event": "telegram_message",
            "bot_role": "assistant",
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "Controlla i preventivi",
            "media": [],
            "auth": {"status": "authorized"},
            "ts": now,
        })
        tb._atomic_write_json(pending_dir / "ev_6b.json", {
            "event_id": "ev_6b",
            "event": "telegram_message",
            "bot_role": "assistant",
            "chat_id": "743500749",
            "user_id": "743500749",
            "text": "e mandami il PDF",
            "media": [],
            "auth": {"status": "authorized"},
            "ts": now + 0.1,
        })
        ev6 = tb._consume_pending_events(self.data_dir)
        self.assertIsNotNone(ev6)
        self.assertEqual(ev6["event"], "telegram_batch")
        self.assertEqual(ev6.get("long_task_hint"), tb.LONG_TASK_ACK_HINT)

    def test_cmd_typing_start_and_stop(self) -> None:
        args_start = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "typing", "--chat-id", "743500749",
        ])
        args_stop = tb.build_parser().parse_args([
            "--state-dir", str(self.state_dir),
            "--data-dir", str(self.data_dir),
            "typing", "--chat-id", "743500749", "--stop",
        ])
        with (
            mock.patch.object(tb, "resolve_bot_token", return_value="123:FAKE_TOKEN"),
            mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": True}) as mock_api,
        ):
            self.assertEqual(tb.cmd_typing(args_start), 0)
            mock_api.assert_called_once_with(
                "123:FAKE_TOKEN",
                "sendChatAction",
                {"chat_id": "743500749", "action": "typing"},
                timeout=3,
            )
            self.assertTrue(tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")[0])

            self.assertEqual(tb.cmd_typing(args_stop), 0)
            self.assertFalse(tb.is_typing_session_active(self.data_dir, bot_role="assistant", chat_id="743500749")[0])


if __name__ == "__main__":
    unittest.main()
