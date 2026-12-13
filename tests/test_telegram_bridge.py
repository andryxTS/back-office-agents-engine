#!/usr/bin/env python3
"""Unit and smoke tests for tools/telegram_bridge.py (disk-based waiter architecture, stdlib unittest only)."""

from __future__ import annotations

import argparse
import http.server
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import telegram_bridge as tb  # noqa: E402


def _write_fresh_poller_health(state_dir: Path, *, age_seconds: float = 0.0, pid: int | None = None, status: str = "running") -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    now = time.time() - age_seconds
    tb._atomic_write_json(
        state_dir / "poller_health.json",
        {
            "status": status,
            "pid": os.getpid() if pid is None else pid,
            "boot_id": tb._get_boot_id(),
            "hostname": "test-host",
            "started_at": now - 10.0,
            "last_poll_ok_ts": now,
            "last_heartbeat_ts": now,
            "last_error": None,
            "last_error_ts": None,
            "consecutive_errors": 0,
            "conflict_409_count": 0,
            "timeout_error_since_ts": None,
            "updates_processed": 1,
            "offset": 100,
        },
    )


def _run_wait(argv: list[str]) -> dict:
    buf = io.StringIO()
    with (
        mock.patch("os._exit", side_effect=SystemExit(0)),
        redirect_stdout(buf),
    ):
        try:
            tb.main(argv)
        except SystemExit as exc:
            if exc.code != 0:
                raise
    return json.loads(buf.getvalue().strip())


class TestSmartContextRouting(unittest.TestCase):
    """Test Smart Context Routing (route_message)."""

    def test_within_20_min_routes_to_active_worker(self) -> None:
        now = 10_000.0
        state = {
            "active_worker_id": "worker-abc",
            "last_worker_id": "worker-old",
            "last_activity_ts": now - 600.0,  # 10 min ago
            "turn_count": 2,
        }
        decision, new_state = tb.route_message("ciao, come va?", now, state)
        self.assertEqual(decision["action"], "send_message")
        self.assertEqual(decision["target_worker_id"], "worker-abc")
        self.assertEqual(new_state["active_worker_id"], "worker-abc")
        self.assertEqual(new_state["turn_count"], 3)

    def test_at_or_over_20_min_routes_to_new_worker_and_archives(self) -> None:
        now = 10_000.0
        state = {
            "active_worker_id": "worker-abc",
            "last_worker_id": "worker-old",
            "last_activity_ts": now - 1200.0,  # exactly 20 min
            "turn_count": 4,
        }
        decision, new_state = tb.route_message("nuovo task", now, state)
        self.assertEqual(decision["action"], "new_worker")
        self.assertIsNone(decision["target_worker_id"])
        self.assertIsNone(new_state["active_worker_id"])
        self.assertEqual(new_state["last_worker_id"], "worker-abc")
        self.assertEqual(new_state["turn_count"], 1)

    def test_explicit_new_triggers_force_new_worker(self) -> None:
        now = 10_000.0
        for trigger in ("/nuova", "/new", "nuova chat"):
            with self.subTest(trigger=trigger):
                state = {
                    "active_worker_id": "worker-abc",
                    "last_worker_id": None,
                    "last_activity_ts": now - 30.0,  # 30s ago
                    "turn_count": 5,
                }
                decision, new_state = tb.route_message(trigger, now, state)
                self.assertEqual(decision["action"], "new_worker")
                self.assertEqual(decision["reason"], "explicit_new_trigger")
                self.assertIsNone(new_state["active_worker_id"])
                self.assertEqual(new_state["last_worker_id"], "worker-abc")

    def test_explicit_continue_triggers_force_continue_last_over_20_min(self) -> None:
        now = 10_000.0
        for trigger in ("/continua", "/continue", "riprendi"):
            with self.subTest(trigger=trigger):
                state = {
                    "active_worker_id": None,
                    "last_worker_id": "worker-archived",
                    "last_activity_ts": now - 3600.0,  # 60 min ago
                    "turn_count": 1,
                }
                decision, new_state = tb.route_message(trigger, now, state)
                self.assertEqual(decision["action"], "continue_last")
                self.assertEqual(decision["reason"], "explicit_continue_trigger")
                self.assertEqual(decision["target_worker_id"], "worker-archived")
                self.assertEqual(new_state["active_worker_id"], "worker-archived")


class TestDiskWaiterFifoIdleAndPollerDown(unittest.TestCase):
    """Test disk-only wait: FIFO consumption, routing, idle timeout, poller_down, requeue."""

    def test_wait_fifo_moves_pending_to_processing_and_updates_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            pending_dir = data_dir / "events_pending"
            pending_dir.mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)

            ev1_path = pending_dir / "tg_101_1000.json"
            tb._atomic_write_json(
                ev1_path,
                {
                    "event_id": "tg_101_1000",
                    "event": "telegram_message",
                    "update_id": 101,
                    "chat_id": "12345",
                    "user_id": "12345",
                    "text": "primo messaggio",
                    "media": [],
                    "auth": {"status": "authorized", "strict_mode": False, "user": {"nome": "Andrea"}},
                    "ts": 1000.0,
                },
            )

            out1 = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--poll-interval", "0.05", "--coalesce-ms", "0",
            ])
            self.assertEqual(out1["event"], "telegram_message")
            self.assertEqual(out1["event_id"], "tg_101_1000")
            self.assertEqual(out1["event_ids"], ["tg_101_1000"])
            self.assertEqual(out1["text"], "primo messaggio")
            self.assertIn("routing", out1)
            self.assertEqual(out1["routing"]["action"], "new_worker")
            self.assertFalse(ev1_path.exists())
            self.assertTrue((data_dir / "events_processing" / "tg_101_1000.json").is_file())

            routing = tb._read_json(data_dir / "routing_state.json")
            self.assertEqual(routing["last_chat_id"], "12345")

            # Second message arrives later and is consumed cleanly
            ev2_path = pending_dir / "tg_102_2000.json"
            tb._atomic_write_json(
                ev2_path,
                {
                    "event_id": "tg_102_2000",
                    "event": "telegram_message",
                    "update_id": 102,
                    "chat_id": "12345",
                    "user_id": "12345",
                    "text": "secondo messaggio",
                    "media": [],
                    "auth": {"status": "authorized", "strict_mode": False, "user": {"nome": "Andrea"}},
                    "ts": 1010.0,
                },
            )
            out2 = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--poll-interval", "0.05", "--coalesce-ms", "0",
            ])
            self.assertEqual(out2["event"], "telegram_message")
            self.assertEqual(out2["event_id"], "tg_102_2000")
            self.assertEqual(out2["event_ids"], ["tg_102_2000"])
            self.assertTrue((data_dir / "events_processing" / "tg_102_2000.json").is_file())

    def test_wait_idle_on_max_wait_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            _write_fresh_poller_health(state_dir)

            out = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "0", "--poll-interval", "0.05",
            ])
            self.assertEqual(out["event"], "idle")
            self.assertEqual(out["max_wait"], 0)
            self.assertIn("ts", out)

    def test_wait_poller_down_when_missing_dead_or_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Missing poller_health.json
            state_missing = Path(tmp) / "state_missing"
            data_missing = Path(tmp) / "data_missing"
            out_missing = _run_wait([
                "--state-dir", str(state_missing),
                "--data-dir", str(data_missing),
                "wait", "--max-wait", "5",
            ])
            self.assertEqual(out_missing["event"], "poller_down")
            self.assertEqual(out_missing["reason"], "health_file_missing")

            # 2. Stale poller_health.json (> 90s)
            state_stale = Path(tmp) / "state_stale"
            data_stale = Path(tmp) / "data_stale"
            _write_fresh_poller_health(state_stale, age_seconds=120.0)
            out_stale = _run_wait([
                "--state-dir", str(state_stale),
                "--data-dir", str(data_stale),
                "wait", "--max-wait", "5", "--health-stale-seconds", "90",
            ])
            self.assertEqual(out_stale["event"], "poller_down")
            self.assertIn("health_stale", out_stale["reason"])

            # 3. Dead PID
            state_dead = Path(tmp) / "state_dead"
            data_dead = Path(tmp) / "data_dead"
            _write_fresh_poller_health(state_dead, pid=999999)
            with mock.patch.object(tb, "_is_pid_alive", return_value=False):
                out_dead = _run_wait([
                    "--state-dir", str(state_dead),
                    "--data-dir", str(data_dead),
                    "wait", "--max-wait", "5",
                ])
            self.assertEqual(out_dead["event"], "poller_down")
            self.assertEqual(out_dead["reason"], "pid_not_running")

    def test_wait_requeues_stale_processing_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            processing_dir = data_dir / "events_processing"
            processing_dir.mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)

            stale_file = processing_dir / "tg_999_old.json"
            tb._atomic_write_json(
                stale_file,
                {
                    "event_id": "tg_999_old",
                    "event": "telegram_message",
                    "update_id": 999,
                    "chat_id": "12345",
                    "user_id": "12345",
                    "text": "evento recuperato",
                    "media": [],
                    "ts": 100.0,
                },
            )
            old_ts = time.time() - 700.0
            os.utime(stale_file, (old_ts, old_ts))

            out = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--requeue-stale-seconds", "600", "--coalesce-ms", "0",
            ])
            self.assertEqual(out["event"], "telegram_message")
            self.assertEqual(out["event_id"], "tg_999_old")
            self.assertEqual(out["text"], "evento recuperato")


class TestAckStatusAndHeartbeat(unittest.TestCase):
    """Test ack (preserving recent assets + cleaning >24h), status, and heartbeat-report."""

    def test_ack_removes_processing_json_preserves_assets_and_cleans_expired(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            processing_dir = data_dir / "events_processing"
            assets_root = data_dir / "events_pending" / "assets"
            processing_dir.mkdir(parents=True, exist_ok=True)

            ev_id = "tg_300_abc"
            ev_json = processing_dir / f"{ev_id}.json"
            tb._atomic_write_json(ev_json, {"event_id": ev_id, "event": "telegram_message"})

            recent_asset_dir = assets_root / ev_id
            recent_asset_dir.mkdir(parents=True, exist_ok=True)
            recent_asset_file = recent_asset_dir / "voice_1.ogg"
            recent_asset_file.write_bytes(b"audio-data")

            expired_asset_dir = assets_root / "tg_old_expired"
            expired_asset_dir.mkdir(parents=True, exist_ok=True)
            (expired_asset_dir / "doc.pdf").write_bytes(b"old-pdf")
            old_ts = time.time() - (30 * 3600)
            os.utime(expired_asset_dir, (old_ts, old_ts))

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "ack", ev_id,
                ])
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertEqual(res["acked"], [ev_id])
            self.assertEqual(res["expired_assets_cleaned"], 1)

            # Processing JSON removed, recent assets preserved, expired assets cleaned
            self.assertFalse(ev_json.exists())
            self.assertTrue(recent_asset_file.is_file())
            self.assertFalse(expired_asset_dir.exists())

    def test_status_and_heartbeat_report_consolidated_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            (data_dir / "events_pending" / "assets" / "tg_1").mkdir(parents=True, exist_ok=True)
            (data_dir / "events_processing").mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)
            tb._atomic_write_json(data_dir / ".offset.json", {"offset": 77, "ts": time.time()})
            tb._atomic_write_json(data_dir / "events_pending" / "tg_1.json", {"event_id": "tg_1"})
            tb._atomic_write_json(data_dir / "events_processing" / "tg_0.json", {"event_id": "tg_0"})

            buf_status = io.StringIO()
            with redirect_stdout(buf_status):
                rc_s = tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "status"])
            self.assertEqual(rc_s, 0)
            st = json.loads(buf_status.getvalue())
            self.assertTrue(st["ok"])
            self.assertTrue(st["poller"]["alive"])
            self.assertEqual(st["pending_count"], 1)
            self.assertEqual(st["processing_count"], 1)
            self.assertEqual(st["assets_dirs_count"], 1)
            self.assertEqual(st["offset"]["offset"], 77)
            self.assertIn("wait_lock", st)
            self.assertIn("poller_lock", st)
            self.assertIn("daemons", st)

            buf_hb = io.StringIO()
            with redirect_stdout(buf_hb):
                rc_hb = tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "heartbeat-report"])
            self.assertEqual(rc_hb, 0)
            hb = json.loads(buf_hb.getvalue())
            self.assertTrue(hb["ok"])
            self.assertTrue(hb["poller_alive"])
            self.assertEqual(hb["pending_events_count"], 1)
            self.assertEqual(hb["processing_events_count"], 1)


class TestNotifySendAndTokenResolution(unittest.TestCase):
    """Test cmd_notify (events_pending + proxy bypass), cmd_send fallbacks, and token/sender resolution."""

    def test_cmd_notify_writes_events_pending_and_wait_consumes_without_advancing_offset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            offset_path = data_dir / ".offset.json"
            tb._atomic_write_json(offset_path, {"offset": 100, "ts": 1.0})

            args = argparse.Namespace(
                state_dir=str(state_dir),
                data_dir=str(data_dir),
                source="ci",
                summary="build done",
                payload_json='{"ok": true}',
                port=0,
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = tb.cmd_notify(args)
            self.assertEqual(rc, 0)
            out_json = json.loads(buf.getvalue())
            self.assertTrue(out_json["ok"])

            # Waiter consumes notify event as pending_events and leaves .offset.json untouched
            evt = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--skip-poller-check", "--coalesce-ms", "0",
            ])
            self.assertEqual(evt["event"], "pending_events")
            self.assertEqual(len(evt["events"]), 1)
            self.assertEqual(evt["events"][0]["source"], "ci")
            self.assertEqual(evt["events"][0]["summary"], "build done")
            self.assertEqual(tb._read_json(offset_path)["offset"], 100)

    def test_cmd_notify_bypasses_http_proxy(self) -> None:
        received: list[bytes] = []

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                received.append(self.rfile.read(length))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_address[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                args = argparse.Namespace(
                    state_dir=str(Path(tmp) / "state"),
                    data_dir=str(Path(tmp) / "data"),
                    source="proxy-test",
                    summary="bypass check",
                    payload_json=None,
                    port=port,
                )
                with mock.patch.dict(
                    "os.environ",
                    {"HTTP_PROXY": "http://127.0.0.1:41667", "HTTPS_PROXY": "http://127.0.0.1:41667"},
                ):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = tb.cmd_notify(args)
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(buf.getvalue())["http_notified"])
                self.assertEqual(len(received), 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_cmd_send_chat_id_fallback_routing_state_and_allowed_senders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            tb._atomic_write_json(data_dir / "routing_state.json", {"last_chat_id": "998877"})

            args = argparse.Namespace(
                state_dir=str(state_dir),
                data_dir=str(data_dir),
                chat_id=None,
                text="hello fallback",
                reply_to=None,
            )
            with (
                mock.patch.object(tb, "resolve_bot_token", return_value="fake-tok"),
                mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {}}) as api_mock,
                redirect_stdout(io.StringIO()),
            ):
                rc = tb.cmd_send(args)
            self.assertEqual(rc, 0)
            self.assertEqual(api_mock.call_args[0][2]["chat_id"], "998877")

            # Remove routing_state.json and fall back to allowed_senders
            (data_dir / "routing_state.json").unlink()
            with (
                mock.patch.object(tb, "resolve_bot_token", return_value="fake-tok"),
                mock.patch.object(tb, "resolve_allowed_senders", return_value={"554433"}),
                mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {}}) as api_mock2,
                redirect_stdout(io.StringIO()),
            ):
                rc2 = tb.cmd_send(args)
            self.assertEqual(rc2, 0)
            self.assertEqual(api_mock2.call_args[0][2]["chat_id"], "554433")

    def test_resolve_from_sibling_profilo_azienda(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "back-office-agents-suite"
            sibling_utente = Path(tmp) / "back-office-utente-sergon" / "utente"
            root.mkdir(parents=True, exist_ok=True)
            sibling_utente.mkdir(parents=True, exist_ok=True)
            tb._atomic_write_json(
                sibling_utente / "profilo_azienda.json",
                {"telegram": {"bot_token": "sib-tok-123", "allowed_senders": [112233]}},
            )
            with (
                mock.patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_ALLOWED_SENDERS": ""}, clear=False),
                mock.patch.object(tb, "_find_repo_root", return_value=root),
                mock.patch.object(tb, "_read_token_from_winreg", return_value=None),
                mock.patch.object(tb, "_read_token_from_secrets_cache", return_value=None),
            ):
                self.assertEqual(tb.resolve_bot_token(), "sib-tok-123")
                self.assertEqual(tb.resolve_allowed_senders(warn_empty=False), {"112233"})

    def test_resolve_bot_token_from_secrets_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "backoffice"
            cache_dir.mkdir(parents=True, exist_ok=True)
            tb._atomic_write_json(
                cache_dir / "secrets_cache.json",
                {"env": {"TELEGRAM_BOT_TOKEN": "cache-tok-999", "TELEGRAM_ALLOWED_SENDERS": "777,888"}},
            )
            with (
                mock.patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_ALLOWED_SENDERS": "", "XDG_CONFIG_HOME": tmp}, clear=False),
                mock.patch.object(tb, "_find_repo_root", return_value=Path(tmp) / "no-repo"),
                mock.patch.object(tb, "_read_token_from_winreg", return_value=None),
            ):
                self.assertEqual(tb.resolve_bot_token(), "cache-tok-999")
                self.assertEqual(tb.resolve_allowed_senders(warn_empty=False), {"777", "888"})


class TestDrainCoalescingAndMultiAck(unittest.TestCase):
    """Test full queue drain, coalescing window, user grouping (telegram_batch), and multi-event ack."""

    def test_multi_message_same_user_drains_into_single_group_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            pending_dir = data_dir / "events_pending"
            pending_dir.mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)

            base_ts = time.time() - 30.0
            ev1 = pending_dir / "tg_1.json"
            ev2 = pending_dir / "tg_2.json"
            ev3 = pending_dir / "tg_3.json"

            tb._atomic_write_json(
                ev1,
                {
                    "event_id": "tg_1",
                    "event": "telegram_message",
                    "update_id": 201,
                    "message_id": 601,
                    "chat_id": "743500749",
                    "user_id": "743500749",
                    "username": "andrea",
                    "first_name": "Andrea",
                    "text": "Ciao",
                    "media": [],
                    "auth": {"status": "authorized", "strict_mode": False},
                    "ts": base_ts,
                },
            )
            tb._atomic_write_json(
                ev2,
                {
                    "event_id": "tg_2",
                    "event": "telegram_message",
                    "update_id": 202,
                    "message_id": 602,
                    "chat_id": "743500749",
                    "user_id": "743500749",
                    "username": "andrea",
                    "first_name": "Andrea",
                    "text": "Ecco la fattura",
                    "media": [],
                    "auth": {"status": "authorized", "strict_mode": False},
                    "ts": base_ts + 1.0,
                },
            )
            tb._atomic_write_json(
                ev3,
                {
                    "event_id": "tg_3",
                    "event": "telegram_message",
                    "update_id": 203,
                    "message_id": 603,
                    "chat_id": "743500749",
                    "user_id": "743500749",
                    "username": "andrea",
                    "first_name": "Andrea",
                    "text": "",
                    "media": [{"type": "photo", "path": "/tmp/fattura.jpg"}],
                    "auth": {"status": "authorized", "strict_mode": False},
                    "ts": base_ts + 2.0,
                },
            )
            os.utime(ev1, (base_ts, base_ts))
            os.utime(ev2, (base_ts + 1.0, base_ts + 1.0))
            os.utime(ev3, (base_ts + 2.0, base_ts + 2.0))

            out = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--poll-interval", "0.05", "--coalesce-ms", "0",
            ])

            self.assertEqual(out["event"], "telegram_batch")
            self.assertEqual(out["total_events"], 3)
            self.assertEqual(out["event_ids"], ["tg_1", "tg_2", "tg_3"])
            self.assertEqual(out["other_events"], [])
            self.assertEqual(len(out["user_groups"]), 1)

            grp = out["user_groups"][0]
            self.assertEqual(grp["chat_id"], "743500749")
            self.assertEqual(grp["user_id"], "743500749")
            self.assertEqual(grp["username"], "andrea")
            self.assertEqual(grp["first_name"], "Andrea")
            self.assertEqual(grp["auth_status"], "authorized")
            self.assertIsNone(grp["pending_empty_id_hint"])
            self.assertEqual(grp["event_ids"], ["tg_1", "tg_2", "tg_3"])
            self.assertEqual([m["event_id"] for m in grp["messages"]], ["tg_1", "tg_2", "tg_3"])
            self.assertEqual(grp["combined_text"], "Ciao\nEcco la fattura")
            self.assertEqual(grp["media"], [{"type": "photo", "path": "/tmp/fattura.jpg"}])
            self.assertIn("routing", grp)
            self.assertEqual(grp["routing"]["action"], "new_worker")

            # All 3 files moved atomically from events_pending/ to events_processing/
            self.assertEqual(list(pending_dir.glob("*.json")), [])
            for eid in ("tg_1", "tg_2", "tg_3"):
                self.assertTrue((data_dir / "events_processing" / f"{eid}.json").is_file())

    def test_wait_coalesce_ms_collects_consecutive_bubble(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            pending_dir = data_dir / "events_pending"
            pending_dir.mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)

            now = time.time()
            tb._atomic_write_json(
                pending_dir / "tg_c1.json",
                {
                    "event_id": "tg_c1",
                    "event": "telegram_message",
                    "update_id": 301,
                    "message_id": 701,
                    "chat_id": "555",
                    "user_id": "555",
                    "text": "Prima bolla",
                    "media": [],
                    "ts": now,
                },
            )

            def _delayed_second_bubble() -> None:
                time.sleep(0.015)
                tb._atomic_write_json(
                    pending_dir / "tg_c2.json",
                    {
                        "event_id": "tg_c2",
                        "event": "telegram_message",
                        "update_id": 302,
                        "message_id": 702,
                        "chat_id": "555",
                        "user_id": "555",
                        "text": "Seconda bolla",
                        "media": [],
                        "ts": time.time(),
                    },
                )

            writer = threading.Thread(target=_delayed_second_bubble, daemon=True)
            writer.start()

            out = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--poll-interval", "0.05", "--coalesce-ms", "80",
            ])
            writer.join(timeout=1.0)

            self.assertEqual(out["event"], "telegram_batch")
            self.assertEqual(out["total_events"], 2)
            self.assertEqual(out["event_ids"], ["tg_c1", "tg_c2"])
            self.assertEqual(out["user_groups"][0]["combined_text"], "Prima bolla\nSeconda bolla")

    def test_mixed_queue_multiple_users_unknown_unverified_and_notify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            pending_dir = data_dir / "events_pending"
            pending_dir.mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)

            base_ts = time.time() - 40.0
            f1 = pending_dir / "tg_a1.json"
            f2 = pending_dir / "tg_b1.json"
            f3 = pending_dir / "tg_a2.json"
            f4 = pending_dir / "evt_notify_1.json"

            tb._atomic_write_json(
                f1,
                {
                    "event_id": "tg_a1",
                    "event": "telegram_message",
                    "update_id": 401,
                    "message_id": 801,
                    "chat_id": "1001",
                    "user_id": "1001",
                    "username": "andrea",
                    "first_name": "Andrea",
                    "text": "Ciao agente",
                    "media": [],
                    "auth": {"status": "authorized", "strict_mode": False},
                    "ts": base_ts,
                },
            )
            tb._atomic_write_json(
                f2,
                {
                    "event_id": "tg_b1",
                    "event": "telegram_message",
                    "update_id": 402,
                    "message_id": 802,
                    "chat_id": "2002",
                    "user_id": "2002",
                    "username": "mario",
                    "first_name": "Mario",
                    "text": "Sono Mario Rossi",
                    "media": [],
                    "auth": {
                        "status": "unknown_unverified",
                        "strict_mode": False,
                        "pending_empty_id_hint": [{"nome": "Mario Rossi", "ruolo": "collaboratore"}],
                    },
                    "ts": base_ts + 1.0,
                },
            )
            tb._atomic_write_json(
                f3,
                {
                    "event_id": "tg_a2",
                    "event": "telegram_message",
                    "update_id": 403,
                    "message_id": 803,
                    "chat_id": "1001",
                    "user_id": "1001",
                    "username": "andrea",
                    "first_name": "Andrea",
                    "text": "Controlla le fatture",
                    "media": [],
                    "auth": {"status": "authorized", "strict_mode": False},
                    "ts": base_ts + 2.0,
                },
            )
            tb._atomic_write_json(
                f4,
                {
                    "event_id": "evt_notify_1",
                    "source": "local_notify",
                    "summary": "Backup completato",
                    "payload": {"ok": True},
                    "ts": base_ts + 3.0,
                },
            )
            os.utime(f1, (base_ts, base_ts))
            os.utime(f2, (base_ts + 1.0, base_ts + 1.0))
            os.utime(f3, (base_ts + 2.0, base_ts + 2.0))
            os.utime(f4, (base_ts + 3.0, base_ts + 3.0))

            out = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--poll-interval", "0.05", "--coalesce-ms", "0",
            ])

            self.assertEqual(out["event"], "telegram_batch")
            self.assertEqual(out["total_events"], 4)
            self.assertEqual(out["event_ids"], ["tg_a1", "tg_b1", "tg_a2", "evt_notify_1"])
            self.assertEqual(len(out["user_groups"]), 2)

            # Group 0: User A (first message arrived earliest)
            grp_a = out["user_groups"][0]
            self.assertEqual(grp_a["chat_id"], "1001")
            self.assertEqual(grp_a["auth_status"], "authorized")
            self.assertEqual(grp_a["event_ids"], ["tg_a1", "tg_a2"])
            self.assertEqual(grp_a["combined_text"], "Ciao agente\nControlla le fatture")

            # Group 1: User B (unknown_unverified with pending_empty_id_hint)
            grp_b = out["user_groups"][1]
            self.assertEqual(grp_b["chat_id"], "2002")
            self.assertEqual(grp_b["auth_status"], "unknown_unverified")
            self.assertEqual(
                grp_b["pending_empty_id_hint"],
                [{"nome": "Mario Rossi", "ruolo": "collaboratore"}],
            )
            self.assertEqual(grp_b["event_ids"], ["tg_b1"])
            self.assertEqual(grp_b["combined_text"], "Sono Mario Rossi")

            # Other events preserved intact with event_id and processing_file
            self.assertEqual(len(out["other_events"]), 1)
            self.assertEqual(out["other_events"][0]["event_id"], "evt_notify_1")
            self.assertEqual(out["other_events"][0]["source"], "local_notify")
            self.assertEqual(out["other_events"][0]["summary"], "Backup completato")
            self.assertIn("processing_file", out["other_events"][0])

            # last_chat_id stays on authorized user A
            routing = tb._read_json(data_dir / "routing_state.json")
            self.assertEqual(routing["last_chat_id"], "1001")

    def test_single_telegram_message_retrocompatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            pending_dir = data_dir / "events_pending"
            pending_dir.mkdir(parents=True, exist_ok=True)
            _write_fresh_poller_health(state_dir)

            tb._atomic_write_json(
                pending_dir / "tg_single.json",
                {
                    "event_id": "tg_single",
                    "event": "telegram_message",
                    "update_id": 501,
                    "chat_id": "777",
                    "user_id": "777",
                    "text": "Messaggio singolo",
                    "media": [],
                    "ts": time.time(),
                },
            )

            out = _run_wait([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "wait", "--max-wait", "5", "--poll-interval", "0.05", "--coalesce-ms", "0",
            ])
            self.assertEqual(out["event"], "telegram_message")
            self.assertEqual(out["event_id"], "tg_single")
            self.assertEqual(out["event_ids"], ["tg_single"])
            self.assertEqual(out["text"], "Messaggio singolo")
            self.assertIn("routing", out)

    def test_ack_multiple_events_not_found_and_preserves_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            processing_dir = data_dir / "events_processing"
            assets_root = data_dir / "events_pending" / "assets"
            processing_dir.mkdir(parents=True, exist_ok=True)

            tb._atomic_write_json(processing_dir / "id1.json", {"event_id": "id1", "event": "telegram_message"})
            tb._atomic_write_json(processing_dir / "id2.json", {"event_id": "id2", "event": "telegram_message"})
            tb._atomic_write_json(processing_dir / "id_keep.json", {"event_id": "id_keep", "event": "telegram_message"})

            asset_dir = assets_root / "id1"
            asset_dir.mkdir(parents=True, exist_ok=True)
            asset_file = asset_dir / "photo_1.jpg"
            asset_file.write_bytes(b"jpeg-bytes")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "ack", "id1", "id2", "id_inesistente",
                ])
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertEqual(res["acked"], ["id1", "id2"])
            self.assertEqual(res["not_found"], ["id_inesistente"])
            self.assertEqual(res["removed_count"], 2)
            self.assertEqual(res["assets_cleaned"], 0)
            self.assertEqual(res["expired_assets_cleaned"], 0)

            self.assertFalse((processing_dir / "id1.json").exists())
            self.assertFalse((processing_dir / "id2.json").exists())
            self.assertTrue((processing_dir / "id_keep.json").is_file())
            self.assertTrue(asset_file.is_file())

            # Repeatable --event-id also works
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "ack", "--event-id", "id_keep", "--event-id", "missing_2",
                ])
            self.assertEqual(rc2, 0)
            res2 = json.loads(buf2.getvalue())
            self.assertEqual(res2["acked"], ["id_keep"])
            self.assertEqual(res2["not_found"], ["missing_2"])
            self.assertEqual(res2["removed_count"], 1)


class TestStopPollerStartPollerAndWaitSignal(unittest.TestCase):
    """Test stop-poller, idempotent start-poller, and wait signal cleanup."""

    def test_stop_poller_when_not_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "stop-poller"])
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertFalse(res["was_running"])
            self.assertIsNone(res["stopped_pid"])
            self.assertFalse(res["forced_kill"])
            self.assertIn("ts", res)

    def test_stop_poller_terminates_running_mock_and_updates_health_and_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)

            fake_pid = 424242
            _write_fresh_poller_health(state_dir, pid=fake_pid, status="running")
            tb._atomic_write_json(
                state_dir / "poller.lock",
                {
                    "pid": fake_pid,
                    "ts": time.time(),
                    "platform": sys.platform,
                    "boot_id": tb._get_boot_id(),
                    "hostname": "test-host",
                },
            )

            buf = io.StringIO()
            with (
                mock.patch.object(tb, "_is_pid_alive", return_value=True),
                mock.patch.object(tb, "_terminate_pid", return_value=(True, False)) as term_mock,
                redirect_stdout(buf),
            ):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "stop-poller", "--timeout", "2.0",
                ])

            self.assertEqual(rc, 0)
            term_mock.assert_called_once_with(fake_pid, timeout=2.0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertTrue(res["was_running"])
            self.assertEqual(res["stopped_pid"], fake_pid)
            self.assertFalse(res["forced_kill"])

            health = tb._read_json(state_dir / "poller_health.json")
            self.assertEqual(health["status"], "stopped")
            self.assertFalse((state_dir / "poller.lock").exists())

    def test_start_poller_idempotent_when_already_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            _write_fresh_poller_health(state_dir)

            buf = io.StringIO()
            with (
                mock.patch.object(tb.subprocess, "Popen") as popen_mock,
                redirect_stdout(buf),
            ):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "start-poller",
                ])

            self.assertEqual(rc, 0)
            popen_mock.assert_not_called()
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertTrue(res["already_running"])
            self.assertEqual(res["pid"], os.getpid())
            self.assertIsInstance(res["health"], dict)

    def test_start_poller_launches_detached_and_waits_for_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"

            fake_proc = mock.MagicMock()
            fake_proc.pid = os.getpid()
            fake_proc.poll.return_value = None

            def fake_popen(cmd, **kwargs):
                # Simulate child poller writing fresh poller_health.json shortly after launch
                _write_fresh_poller_health(state_dir, pid=os.getpid(), status="running")
                return fake_proc

            buf = io.StringIO()
            with (
                mock.patch.object(tb.subprocess, "Popen", side_effect=fake_popen) as popen_mock,
                redirect_stdout(buf),
            ):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "start-poller",
                    "--wait-ready", "2.0",
                    "--poll-timeout", "20",
                    "--health-interval", "15",
                    "--allow-all",
                    "--no-git-pull",
                ])

            self.assertEqual(rc, 0)
            self.assertEqual(popen_mock.call_count, 1)
            called_cmd = popen_mock.call_args[0][0]
            called_kwargs = popen_mock.call_args[1]

            self.assertIn("--allow-all", called_cmd)
            self.assertIn("--no-git-pull", called_cmd)
            self.assertIn("--poll-timeout", called_cmd)
            self.assertEqual(called_kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(called_kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(called_kwargs["stderr"], subprocess.DEVNULL)
            self.assertTrue(called_kwargs["close_fds"])
            if sys.platform == "win32":
                self.assertIn("creationflags", called_kwargs)
                expected_flags = (
                    subprocess.DETACHED_PROCESS
                    | subprocess.CREATE_NEW_PROCESS_GROUP
                    | subprocess.CREATE_NO_WINDOW
                )
                self.assertEqual(called_kwargs["creationflags"], expected_flags)
            else:
                self.assertTrue(called_kwargs.get("start_new_session"))

            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertFalse(res["already_running"])
            self.assertEqual(res["pid"], os.getpid())
            self.assertIsInstance(res["health"], dict)

    def test_start_poller_returns_error_on_premature_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"

            fake_proc = mock.MagicMock()
            fake_proc.pid = 99991
            fake_proc.poll.return_value = 2

            buf = io.StringIO()
            with (
                mock.patch.object(tb.subprocess, "Popen", return_value=fake_proc),
                redirect_stdout(buf),
            ):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "start-poller", "--wait-ready", "1.0",
                ])

            self.assertEqual(rc, 1)
            res = json.loads(buf.getvalue())
            self.assertFalse(res["ok"])
            self.assertEqual(res["returncode"], 2)

    def test_wait_releases_lock_and_restores_handlers_on_signal_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            _write_fresh_poller_health(state_dir)

            orig_sigint = signal.getsignal(signal.SIGINT)
            orig_sigterm = signal.getsignal(signal.SIGTERM) if hasattr(signal, "SIGTERM") else None

            def fake_sleep(_sec: float) -> None:
                # Invoke the active SIGTERM (or SIGINT) handler registered by cmd_wait
                sig_to_fire = signal.SIGTERM if hasattr(signal, "SIGTERM") else signal.SIGINT
                handler = signal.getsignal(sig_to_fire)
                self.assertTrue(callable(handler))
                handler(sig_to_fire, None)

            with mock.patch.object(tb.time, "sleep", side_effect=fake_sleep):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "wait", "--max-wait", "10", "--poll-interval", "0.05",
                ])

            self.assertEqual(rc, 130)
            # Signal handlers must be restored cleanly
            self.assertEqual(signal.getsignal(signal.SIGINT), orig_sigint)
            if hasattr(signal, "SIGTERM"):
                self.assertEqual(signal.getsignal(signal.SIGTERM), orig_sigterm)

            # wait.lock must be released and immediately acquirable
            check_lock = tb.SingleInstanceLock(state_dir)
            check_lock.acquire()
            check_lock.release()


class TestMultiBotRolesRoutingAndCli(unittest.TestCase):
    """Test multi-bot ACL roles, token deduplication, isolated routing, and --bot CLI."""

    def test_user_roles_acl_retrocompat_and_cli_set_role(self) -> None:
        import telegram_users_manager as tum

        with tempfile.TemporaryDirectory() as tmp:
            u_root = Path(tmp) / "user_repo"
            users_file = u_root / "config" / "telegram_users.json"
            users_file.parent.mkdir(parents=True, exist_ok=True)
            # Record legacy senza "role" -> default retrocompatibile "titolare"
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [
                        {"nome": "Andrea", "cognome": "Sergon", "numero": "3401112233", "id": "100"},
                    ],
                    "banned": [],
                },
            )
            loaded = tum.load_users_config(users_file)
            self.assertNotIn("role", loaded["allowed"][0])
            self.assertEqual(tum.get_user_role(loaded["allowed"][0]), "titolare")
            self.assertTrue(tum.is_user_allowed_for_bot(loaded["allowed"][0], "assistant"))
            self.assertTrue(tum.is_user_allowed_for_bot(loaded["allowed"][0], "manager"))

            with redirect_stdout(io.StringIO()):
                rc_add = tum.main([
                    "--users-file", str(users_file),
                    "--user-root", str(u_root),
                    "--no-git-pull", "--no-push", "--json",
                    "add-user", "--nome", "Marco", " --cognome".strip(), "Tecnico",
                    "--numero", "3409998877", "--id", "200", "--role", "tecnico",
                ])
            self.assertEqual(rc_add, 0)

            with redirect_stdout(io.StringIO()):
                rc_add_adm = tum.main([
                    "--users-file", str(users_file),
                    "--user-root", str(u_root),
                    "--no-git-pull", "--no-push", "--json",
                    "add-user", "--nome", "Laura", "--cognome", "Admin",
                    "--numero", "3405554433", "--id", "300", "--role", "operatore",
                ])
            self.assertEqual(rc_add_adm, 0)

            self.assertEqual(tum.get_authorized_chat_ids(user_root=u_root, bot_role="manager"), ["100"])
            self.assertEqual(tum.get_authorized_chat_ids(user_root=u_root, bot_role="assistant"), ["100", "200", "300"])

            # Promuove Laura da operatore -> amministrazione
            with redirect_stdout(io.StringIO()):
                rc_role = tum.main([
                    "--users-file", str(users_file),
                    "--user-root", str(u_root),
                    "--no-git-pull", "--no-push", "--json",
                    "set-role", "--id", "300", "--role", "amministrazione",
                ])
            self.assertEqual(rc_role, 0)
            self.assertEqual(tum.get_authorized_chat_ids(user_root=u_root, bot_role="manager"), ["100", "300"])

    def test_resolve_active_bot_configs_single_vs_dual_bot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            u_root = Path(tmp) / "user_repo"
            (u_root / "config").mkdir(parents=True)
            tb._atomic_write_json(
                u_root / "config" / "profilo_azienda.json",
                {
                    "canali_comunicazione": {
                        "telegram": {
                            "mode": "single_bot",
                            "bot_token_env": "TELEGRAM_BOT_TOKEN",
                            "bots": {
                                "assistant": {"display_name": "Assistente", "bot_token_env": "TELEGRAM_BOT_TOKEN"},
                                "manager": {"display_name": "Manager", "bot_token_env": "TELEGRAM_BOT_TOKEN_MANAGER", "fallback_to_assistant": True},
                            },
                        }
                    }
                },
            )
            with mock.patch.dict(
                "os.environ",
                {"TELEGRAM_BOT_TOKEN": "111:AST", "TELEGRAM_BOT_TOKEN_MANAGER": ""},
                clear=False,
            ), mock.patch.object(tb, "_find_repo_root", return_value=Path(tmp) / "empty"), \
               mock.patch.object(tb, "_read_token_from_winreg", return_value=None), \
               mock.patch.object(tb, "_read_token_from_secrets_cache", return_value=None):
                # single_bot deduplicato: 1 sola config
                cfgs_single = tb.resolve_active_bot_configs(user_root=u_root, bot_profile="all")
                self.assertEqual(len(cfgs_single), 1)
                self.assertTrue(cfgs_single[0]["single_bot"])
                self.assertEqual(cfgs_single[0]["bot_roles"], ["assistant", "manager"])
                self.assertEqual(tb.resolve_bot_token(bot_role="manager", user_root=u_root), "111:AST")

            with mock.patch.dict(
                "os.environ",
                {"TELEGRAM_BOT_TOKEN": "111:AST", "TELEGRAM_BOT_TOKEN_MANAGER": "222:MGR"},
                clear=False,
            ), mock.patch.object(tb, "_find_repo_root", return_value=Path(tmp) / "empty"), \
               mock.patch.object(tb, "_read_token_from_winreg", return_value=None), \
               mock.patch.object(tb, "_read_token_from_secrets_cache", return_value=None):
                cfgs_dual = tb.resolve_active_bot_configs(user_root=u_root, bot_profile="all")
                self.assertEqual(len(cfgs_dual), 2)
                self.assertEqual([c["bot_role"] for c in cfgs_dual], ["assistant", "manager"])
                self.assertFalse(cfgs_dual[0]["single_bot"])
                self.assertEqual(cfgs_dual[1]["token"], "222:MGR")

    def test_isolated_routing_per_bot_role_and_cmd_send_bot_manager(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            pending = data_dir / "events_pending"
            pending.mkdir(parents=True)

            # Stesso chat_id "743500749" sui due bot mantiene sessioni worker isolate
            tb._atomic_write_json(
                pending / "tg_ast_1.json",
                {
                    "event_id": "tg_ast_1",
                    "event": "telegram_message",
                    "bot_role": "assistant",
                    "chat_id": "743500749",
                    "user_id": "743500749",
                    "text": "Problema cassa",
                    "media": [],
                    "auth": {"status": "authorized"},
                    "ts": 1000.0,
                },
            )
            tb._atomic_write_json(
                pending / "tg_mgr_1.json",
                {
                    "event_id": "tg_mgr_1",
                    "event": "telegram_message",
                    "bot_role": "manager",
                    "chat_id": "743500749",
                    "user_id": "743500749",
                    "text": "Fammi il preventivo",
                    "media": [],
                    "auth": {"status": "authorized"},
                    "ts": 1001.0,
                },
            )

            # Filtro bot_profile="manager" consuma solo tg_mgr_1 e lascia tg_ast_1 in pending
            mgr_ev = tb._consume_pending_events(data_dir, bot_profile="manager")
            self.assertEqual(mgr_ev["event_id"], "tg_mgr_1")
            self.assertTrue((pending / "tg_ast_1.json").is_file())

            ast_ev = tb._consume_pending_events(data_dir, bot_profile="assistant")
            self.assertEqual(ast_ev["event_id"], "tg_ast_1")

            # Aggiorna active_worker_id separati per assistant e manager
            with redirect_stdout(io.StringIO()):
                tb.cmd_set_routing(argparse.Namespace(
                    state_dir=str(state_dir), data_dir=str(data_dir),
                    chat_id="743500749", last_chat_id="743500749",
                    active_worker_id="conv-ast", bot="assistant",
                ))
                tb.cmd_set_routing(argparse.Namespace(
                    state_dir=str(state_dir), data_dir=str(data_dir),
                    chat_id="743500749", last_chat_id="743500749",
                    active_worker_id="conv-mgr", bot="manager",
                ))

            routing = tb._read_json(data_dir / "routing_state.json")
            self.assertEqual(routing["743500749"]["active_worker_id"], "conv-ast")
            self.assertEqual(routing["manager:743500749"]["active_worker_id"], "conv-mgr")

            # cmd_send --bot manager usa il token manager
            with mock.patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "111:AST", "TELEGRAM_BOT_TOKEN_MANAGER": "222:MGR"}, clear=False), \
                 mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {}}) as m_api, \
                 redirect_stdout(io.StringIO()):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "send", "--bot", "manager", "--text", "Preventivo pronto",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(m_api.call_args.args[0], "222:MGR")
            self.assertEqual(m_api.call_args.args[2]["chat_id"], "743500749")


if __name__ == "__main__":
    unittest.main()
