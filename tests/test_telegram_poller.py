#!/usr/bin/env python3
"""Isolated unit tests for tools/telegram_poller.py (stdlib unittest + mock only)."""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import telegram_bridge as tb  # noqa: E402
import telegram_poller as tp  # noqa: E402
import telegram_users_manager as tum  # noqa: E402


def _close_poller_logger(state_dir: Path) -> None:
    logger = logging.getLogger(f"telegram_poller.{state_dir}")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass


def _make_update(
    update_id: int,
    user_id: int,
    text: str = "ciao",
    *,
    chat_id: int | None = None,
    username: str = "tester",
    extra_msg: dict | None = None,
) -> dict:
    msg: dict = {
        "message_id": update_id * 10,
        "chat": {"id": chat_id if chat_id is not None else user_id},
        "from": {"id": user_id, "username": username, "first_name": "Test", "last_name": "User"},
        "text": text,
    }
    if extra_msg:
        msg.update(extra_msg)
    return {"update_id": update_id, "message": msg}


def _make_poller_args(state_dir: Path, data_dir: Path, **overrides) -> argparse.Namespace:
    base = {
        "state_dir": str(state_dir),
        "data_dir": str(data_dir),
        "poll_timeout": 1,
        "health_interval": 5.0,
        "users_file": None,
        "allowed_senders": "12345",
        "allow_all": False,
        "strict": False,
        "diagnostic": False,
        "no_git_pull": True,
        "force_git_pull": False,
        "force_unlock": False,
        "asset_ttl_hours": 24.0,
        "once": True,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


class TestPollerLockIsolation(unittest.TestCase):
    """Test anti-409 poller.lock isolation from wait.lock and second poller rejection."""

    def test_poller_lock_separate_from_wait_lock_and_rejects_second_poller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)

            # 1. Holding wait.lock must NOT prevent acquiring poller.lock
            wait_lock = tb.SingleInstanceLock(state_dir, lock_filename="wait.lock")
            poller_lock = tb.SingleInstanceLock(
                state_dir,
                lock_filename="poller.lock",
                mutex_prefix="AntigravityTelegramPoller",
            )
            wait_lock.acquire()
            try:
                poller_lock.acquire()
                try:
                    self.assertTrue((state_dir / "wait.lock").is_file())
                    self.assertTrue((state_dir / "poller.lock").is_file())

                    # 2. A second poller run_poller() must fail with exit code 2
                    args = _make_poller_args(state_dir, data_dir)
                    err_buf = io.StringIO()
                    with (
                        mock.patch.object(tp, "resolve_bot_token", return_value="123456:SECRET_TOKEN_XYZ"),
                        redirect_stderr(err_buf),
                    ):
                        rc = tp.run_poller(args)

                    self.assertEqual(rc, 2)
                    payload = json.loads(err_buf.getvalue().strip())
                    self.assertFalse(payload["ok"])
                    self.assertEqual(payload["code"], 2)
                finally:
                    _close_poller_logger(state_dir)
                    poller_lock.release()
            finally:
                wait_lock.release()


class TestAtomicOffsetOrder(unittest.TestCase):
    """Verify .offset.json is committed strictly AFTER atomic write in events_pending/."""

    def test_offset_committed_only_after_event_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)

            offset_path = data_dir / ".offset.json"
            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="111:AAA")
            users_mgr = tp.DynamicUsersConfig(None, allowed_senders={"12345"})

            write_order: list[str] = []
            orig_atomic = tp.atomic_write_json

            def spy_atomic(path: Path, data: object) -> None:
                if path.parent.name == "events_pending":
                    write_order.append("event")
                elif path.name == ".offset.json":
                    write_order.append("offset")
                orig_atomic(path, data)

            updates = [_make_update(501, 12345, "primo messaggio")]
            with mock.patch.object(tp, "atomic_write_json", side_effect=spy_atomic):
                latest_offset, written = tp.process_updates_batch(
                    updates,
                    token="111:AAA",
                    data_dir=data_dir,
                    offset_path=offset_path,
                    users_mgr=users_mgr,
                    health=health,
                )

            self.assertEqual(latest_offset, 502)
            self.assertEqual(written, 1)
            self.assertEqual(write_order, ["event", "offset"])
            self.assertEqual(tb._read_json(offset_path)["offset"], 502)

    def test_offset_not_committed_if_event_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)

            offset_path = data_dir / ".offset.json"
            tb.atomic_write_json(offset_path, {"offset": 500, "ts": 1.0})
            health = tp.PollerHealthTracker(state_dir, initial_offset=500, token="111:AAA")
            users_mgr = tp.DynamicUsersConfig(None, allowed_senders={"12345"})

            orig_atomic = tp.atomic_write_json

            def failing_event_write(path: Path, data: object) -> None:
                if path.parent.name == "events_pending":
                    raise OSError("Simulated disk full")
                orig_atomic(path, data)

            updates = [_make_update(501, 12345, "fallira")]
            with mock.patch.object(tp, "atomic_write_json", side_effect=failing_event_write):
                with self.assertRaises(OSError):
                    tp.process_updates_batch(
                        updates,
                        token="111:AAA",
                        data_dir=data_dir,
                        offset_path=offset_path,
                        users_mgr=users_mgr,
                        health=health,
                    )

            # Offset must remain untouched at 500
            self.assertEqual(tb._read_json(offset_path)["offset"], 500)


class TestPollerHealthJson(unittest.TestCase):
    """Test PollerHealthTracker schema and state transitions."""

    def test_health_json_fields_and_transitions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            token = "987654321:ABCdef_SecretToken999"
            tracker = tp.PollerHealthTracker(state_dir, initial_offset=42, token=token)

            health_path = state_dir / "poller_health.json"
            data = tb._read_json(health_path)
            for key in (
                "status",
                "pid",
                "boot_id",
                "last_poll_ok_ts",
                "last_heartbeat_ts",
                "updates_processed",
                "offset",
                "consecutive_errors",
                "conflict_409_count",
                "timeout_error_since_ts",
            ):
                self.assertIn(key, data)
            self.assertEqual(data["status"], "running")
            self.assertEqual(data["pid"], os.getpid())
            self.assertEqual(data["offset"], 42)
            self.assertEqual(data["updates_processed"], 0)
            self.assertEqual(data["consecutive_errors"], 0)
            self.assertEqual(data["conflict_409_count"], 0)
            self.assertIsNone(data["timeout_error_since_ts"])

            # Record timeout error with embedded token -> masked + timeout_error_since_ts set
            tracker.record_error(
                f"TimeoutError on https://api.telegram.org/bot{token}/getUpdates",
                is_timeout=True,
            )
            data = tb._read_json(health_path)
            self.assertEqual(data["consecutive_errors"], 1)
            self.assertIsNotNone(data["timeout_error_since_ts"])
            self.assertNotIn(token, data["last_error"])
            self.assertIn("REDACTED", data["last_error"])

            # Successful poll resets consecutive_errors and timeout_error_since_ts
            tracker.record_poll_ok(updates_count=3, offset=45)
            data = tb._read_json(health_path)
            self.assertEqual(data["consecutive_errors"], 0)
            self.assertIsNone(data["timeout_error_since_ts"])
            self.assertEqual(data["updates_processed"], 3)
            self.assertEqual(data["offset"], 45)
            self.assertIsNotNone(data["last_poll_ok_ts"])

            tracker.mark_stopped()
            self.assertEqual(tb._read_json(health_path)["status"], "stopped")


class TestMediaPreDownloadAndAssetCleanup(unittest.TestCase):
    """Test pre-downloading voice/photo/document into assets/<event_id>/ and TTL cleanup."""

    def test_extract_media_to_assets_downloads_voice_photo_document(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            event_id = "tg_700_123456789"
            msg = {
                "message_id": 77,
                "voice": {"file_id": "voice_fid_1"},
                "photo": [
                    {"file_id": "photo_small"},
                    {"file_id": "photo_large"},
                ],
                "document": {"file_id": "doc_fid_1", "file_name": "fattura 2026.pdf"},
            }

            def fake_download(token: str, file_id: str, dest: Path) -> Path:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(f"bytes:{file_id}".encode("utf-8"))
                return dest

            with mock.patch.object(tb, "download_telegram_file", side_effect=fake_download) as dl_mock:
                media = tp.extract_media_to_assets("111:AAA", msg, data_dir, event_id)

            self.assertEqual(len(media), 3)
            by_type = {item["type"]: Path(item["path"]) for item in media}
            expected_dir = data_dir / "events_pending" / "assets" / event_id

            self.assertEqual(by_type["voice"].parent, expected_dir)
            self.assertTrue(by_type["voice"].name.endswith(".ogg"))
            self.assertTrue(by_type["voice"].is_file())

            self.assertEqual(by_type["photo"].parent, expected_dir)
            self.assertEqual(by_type["photo"].read_bytes(), b"bytes:photo_large")

            self.assertEqual(by_type["document"].parent, expected_dir)
            self.assertIn("fattura 2026.pdf", by_type["document"].name)
            self.assertEqual(dl_mock.call_count, 3)

    def test_cleanup_expired_assets_removes_only_older_than_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            assets_root = data_dir / "events_pending" / "assets"
            old_dir = assets_root / "tg_old_1"
            recent_dir = assets_root / "tg_recent_2"
            old_dir.mkdir(parents=True, exist_ok=True)
            recent_dir.mkdir(parents=True, exist_ok=True)
            (old_dir / "voice_1.ogg").write_bytes(b"old")
            (recent_dir / "photo_2.jpg").write_bytes(b"new")

            now = time.time()
            old_mtime = now - (26 * 3600)  # 26 hours ago (> 24h)
            recent_mtime = now - (2 * 3600)  # 2 hours ago (< 24h)
            os.utime(old_dir, (old_mtime, old_mtime))
            os.utime(recent_dir, (recent_mtime, recent_mtime))

            removed = tb.cleanup_expired_assets(data_dir, ttl_hours=24.0)
            self.assertEqual(removed, 1)
            self.assertFalse(old_dir.exists())
            self.assertTrue(recent_dir.is_dir())
            self.assertTrue((recent_dir / "photo_2.jpg").is_file())


class TestPollerApiErrorHandling(unittest.TestCase):
    """Test 409 Conflict, 429 Too Many Requests (retry_after), and TimeoutError handling."""

    def test_http_409_increments_conflict_count_and_masks_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            token = "555555:SUPER_SECRET_409_TOKEN"
            body = json.dumps(
                {"ok": False, "description": f"Conflict on bot{token}: terminated by other getUpdates"}
            ).encode("utf-8")
            err_409 = urllib.error.HTTPError(
                f"https://api.telegram.org/bot{token}/getUpdates",
                409,
                "Conflict",
                {},
                io.BytesIO(body),
            )
            args = _make_poller_args(state_dir, data_dir, once=True)

            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=err_409),
                ):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)
                health = tb._read_json(state_dir / "poller_health.json")
                self.assertEqual(health["conflict_409_count"], 1)
                self.assertEqual(health["consecutive_errors"], 1)
                self.assertNotIn(token, health["last_error"])
                self.assertIn("REDACTED", health["last_error"])

                log_text = (state_dir / "logs" / "telegram_poller.log").read_text(encoding="utf-8")
                self.assertNotIn(token, log_text)
            finally:
                _close_poller_logger(state_dir)

    def test_http_429_respects_parameters_retry_after(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            token = "555555:TOKEN_429_TEST"
            body = json.dumps(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests: retry after 17",
                    "parameters": {"retry_after": 17},
                }
            ).encode("utf-8")
            err_429 = urllib.error.HTTPError(
                f"https://api.telegram.org/bot{token}/getUpdates",
                429,
                "Too Many Requests",
                {},
                io.BytesIO(body),
            )

            args = _make_poller_args(state_dir, data_dir, once=False)
            sleep_calls: list[float] = []

            def fake_sleep(seconds: float, stop_event, _health, _interval) -> None:
                sleep_calls.append(seconds)
                stop_event.set()

            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=err_429),
                    mock.patch.object(tp, "_interruptible_sleep", side_effect=fake_sleep),
                ):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)
                # delay = max(retry_after=17, 1.0) + 1.0 = 18.0
                self.assertEqual(sleep_calls, [18.0])
                health = tb._read_json(state_dir / "poller_health.json")
                self.assertIn("retry_after=17.0s", health["last_error"])
            finally:
                _close_poller_logger(state_dir)

    def test_timeout_error_sets_and_clears_timeout_error_since_ts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            token = "555555:TOKEN_TIMEOUT_TEST"
            args = _make_poller_args(state_dir, data_dir, once=False)

            call_count = 0
            saw_timeout_ts: float | None = None

            def fake_api(_tok, _method, _params, timeout=35):
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    raise TimeoutError("timed out waiting for Telegram shard")
                return {"ok": True, "result": []}

            def fake_sleep(_seconds: float, stop_event, _health, _interval) -> None:
                nonlocal saw_timeout_ts
                h = tb._read_json(state_dir / "poller_health.json")
                saw_timeout_ts = h.get("timeout_error_since_ts")

            orig_record_ok = tp.PollerHealthTracker.record_poll_ok
            stop_holder: list = []

            def spy_record_ok(self_tracker, updates_count: int = 0, offset=None) -> None:
                orig_record_ok(self_tracker, updates_count=updates_count, offset=offset)
                # Terminate loop right after the first successful poll
                raise KeyboardInterrupt()

            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=fake_api),
                    mock.patch.object(tp, "_interruptible_sleep", side_effect=fake_sleep),
                    mock.patch.object(tp.PollerHealthTracker, "record_poll_ok", spy_record_ok),
                ):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)

                self.assertIsNotNone(saw_timeout_ts)
                final_health = tb._read_json(state_dir / "poller_health.json")
                self.assertIsNone(final_health["timeout_error_since_ts"])
                self.assertEqual(final_health["consecutive_errors"], 0)
                self.assertIsNotNone(final_health["last_poll_ok_ts"])
            finally:
                _close_poller_logger(state_dir)


class TestDynamicUsersReload(unittest.TestCase):
    """Test dynamic reload of telegram_users.json without restarting poller."""

    def test_unknown_then_allowed_then_banned_reloaded_automatically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)
            users_file = Path(tmp) / "telegram_users.json"
            offset_path = data_dir / ".offset.json"

            # Step 1: user 7777 is unknown (non-strict)
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [{"nome": "Mario", "cognome": "Rossi", "numero": "333", "id": ""}],
                    "banned": [],
                },
            )
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set())
            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="111:AAA")

            _, w1 = tp.process_updates_batch(
                [_make_update(10, 7777, "chi sono?")],
                token="111:AAA",
                data_dir=data_dir,
                offset_path=offset_path,
                users_mgr=users_mgr,
                health=health,
            )
            self.assertEqual(w1, 1)
            ev1 = tb.drain_pending_events(data_dir)[0]
            self.assertEqual(ev1["auth"]["status"], "unknown_unverified")

            # Step 2: modify telegram_users.json to add 7777 into allowed
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [{"nome": "Mario", "cognome": "Rossi", "numero": "333", "id": "7777"}],
                    "banned": [],
                },
            )
            # Bump mtime explicitly to guarantee stat signature change on fast filesystems
            st = users_file.stat()
            os.utime(users_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))

            _, w2 = tp.process_updates_batch(
                [_make_update(11, 7777, "ora sono autorizzato")],
                token="111:AAA",
                data_dir=data_dir,
                offset_path=offset_path,
                users_mgr=users_mgr,
                health=health,
            )
            self.assertEqual(w2, 1)
            ev2 = tb.drain_pending_events(data_dir)[0]
            self.assertEqual(ev2["auth"]["status"], "authorized")
            self.assertEqual(ev2["auth"]["user"]["nome"], "Mario")

            # Step 3: modify telegram_users.json to ban 7777 -> dropped silently
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [],
                    "banned": [{"id": "7777", "username": "tester", "reason": "test ban"}],
                },
            )
            st2 = users_file.stat()
            os.utime(users_file, ns=(st2.st_atime_ns, st2.st_mtime_ns + 10_000_000_000))

            latest_offset, w3 = tp.process_updates_batch(
                [_make_update(12, 7777, "messaggio bannato")],
                token="111:AAA",
                data_dir=data_dir,
                offset_path=offset_path,
                users_mgr=users_mgr,
                health=health,
            )
            self.assertEqual(w3, 0)
            self.assertEqual(latest_offset, 13)
            self.assertEqual(tb.drain_pending_events(data_dir), [])


class TestTokenMasking(unittest.TestCase):
    """Test TokenMaskingFormatter and mask_token_text."""

    def test_mask_token_text_and_formatter(self) -> None:
        token = "123456789:AAH_verySecretToken-42"
        raw = f"Request failed for https://api.telegram.org/bot{token}/getUpdates (raw={token})"
        masked = tp.mask_token_text(raw, token=token)
        self.assertNotIn(token, masked)
        self.assertIn("bot***REDACTED***", masked)
        self.assertIn("***REDACTED***", masked)

        formatter = tp.TokenMaskingFormatter("%(levelname)s %(message)s", token=token)
        record = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Error calling https://api.telegram.org/bot%s/getUpdates",
            args=(token,),
            exc_info=None,
        )
        rendered = formatter.format(record)
        self.assertNotIn(token, rendered)
        self.assertIn("bot***REDACTED***", rendered)


class TestPollerFastShutdown(unittest.TestCase):
    """Test < 1s clean shutdown on _PollerShutdown during blocked getUpdates."""

    def test_fast_shutdown_on_poller_shutdown_during_blocked_get_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            token = "555555:TOKEN_SHUTDOWN_TEST"
            args = _make_poller_args(state_dir, data_dir, poll_timeout=30, once=False)

            def fake_blocked_get_updates(_tok, _method, _params, timeout=45):
                # Simulate signal handler interrupting a long-blocking getUpdates call
                raise tp._PollerShutdown("signal 15")

            t0 = time.monotonic()
            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=fake_blocked_get_updates),
                ):
                    rc = tp.run_poller(args)
                elapsed = time.monotonic() - t0

                self.assertEqual(rc, 0)
                self.assertLess(elapsed, 1.0)

                health = tb._read_json(state_dir / "poller_health.json")
                self.assertIsInstance(health, dict)
                self.assertEqual(health["status"], "stopped")

                # poller.lock must be released and immediately acquirable by a second instance
                second_lock = tb.SingleInstanceLock(
                    state_dir,
                    lock_filename="poller.lock",
                    mutex_prefix="AntigravityTelegramPoller",
                )
                second_lock.acquire()
                second_lock.release()
            finally:
                _close_poller_logger(state_dir)


class TestMultiBotPollerAndAcl(unittest.TestCase):
    """Test multi-bot poller threads, offset migration, token masking, and manager hard ACL."""

    def test_mask_token_text_multiple_tokens_and_offset_migration(self) -> None:
        raw = "Errore 111:AAA_TOK e 222:BBB_TOK nella chiamata"
        masked = tp.mask_token_text(raw, ["111:AAA_TOK", "222:BBB_TOK"])
        self.assertNotIn("111:AAA_TOK", masked)
        self.assertNotIn("222:BBB_TOK", masked)

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True)
            tb._atomic_write_json(data_dir / ".offset.json", {"offset": 88, "ts": 1.0})

            p_ast = tp.resolve_bot_offset_path(data_dir, "assistant", single_bot=False)
            p_mgr = tp.resolve_bot_offset_path(data_dir, "manager", single_bot=False)
            self.assertEqual(p_ast.name, ".offset_assistant.json")
            self.assertEqual(p_mgr.name, ".offset_manager.json")
            self.assertEqual(tb._read_json(p_ast)["offset"], 88)

    def test_manager_bot_blocks_tecnico_and_unknown_without_writing_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            users_file = Path(tmp) / "telegram_users.json"
            offset_path = data_dir / ".offset_manager.json"

            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [
                        {"nome": "Andrea", "cognome": "Sergon", "numero": "340111", "id": "100", "role": "titolare"},
                        {"nome": "Luca", "cognome": "Tecnico", "numero": "340222", "id": "200", "role": "tecnico"},
                    ],
                    "banned": [],
                },
            )
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set())
            health = tp.PollerHealthTracker(state_dir, token=["111:AST", "222:MGR"])

            updates = [
                _make_update(10, 200, "Dammi il preventivo"),
                _make_update(11, 999, "Ciao sconosciuto"),
                _make_update(12, 100, "Prepara preventivo Rossi"),
            ]
            sent_replies = []

            def fake_api(tok, method, payload=None, timeout=35):
                sent_replies.append((tok, method, payload))
                return {"ok": True, "result": {}}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                latest_off, written = tp.process_updates_batch(
                    updates,
                    token="222:MGR",
                    data_dir=data_dir,
                    offset_path=offset_path,
                    users_mgr=users_mgr,
                    health=health,
                    bot_role="manager",
                    bot_display_name="BackOffice Manager",
                    single_bot=False,
                )

            self.assertEqual(latest_off, 13)
            self.assertEqual(written, 1)  # Solo il titolare (100) entra in coda!
            pending = tb.drain_pending_events(data_dir)
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["user_id"], "100")
            self.assertEqual(pending[0]["bot_role"], "manager")

            denials = [p for _t, m, p in sent_replies if m == "sendMessage"]
            self.assertEqual(len(denials), 2)
            self.assertTrue(all("amministrazione" in d["text"].lower() for d in denials))

    def test_run_poller_dual_bot_two_threads_and_separate_offsets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            users_file = Path(tmp) / "config" / "telegram_users.json"
            users_file.parent.mkdir(parents=True, exist_ok=True)
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [
                        {"nome": "Andrea", "cognome": "Sergon", "numero": "340111", "id": "100"},
                        {"nome": "Marco", "cognome": "Tec", "numero": "340222", "id": "200", "role": "tecnico"},
                    ],
                    "banned": [],
                },
            )

            args = tp.build_parser().parse_args([
                "--state-dir", str(state_dir),
                "--data-dir", str(data_dir),
                "--users-file", str(users_file),
                "--no-git-pull",
                "--once",
            ])

            def fake_api(tok, method, payload=None, timeout=35):
                if method == "getUpdates":
                    if tok == "111:AST_TOK":
                        return {"ok": True, "result": [_make_update(50, 200, "Errore registratore RT")]}
                    if tok == "222:MGR_TOK":
                        return {"ok": True, "result": [_make_update(60, 100, "Invia preventivo")]}
                return {"ok": True, "result": {}}

            dual_cfgs = [
                {"bot_role": "assistant", "bot_roles": ["assistant"], "token": "111:AST_TOK", "display_name": "Assistente", "single_bot": False, "telegram_cfg": {}},
                {"bot_role": "manager", "bot_roles": ["manager"], "token": "222:MGR_TOK", "display_name": "Manager", "single_bot": False, "telegram_cfg": {}},
            ]
            try:
                with mock.patch.object(tb, "resolve_active_bot_configs", return_value=dual_cfgs), \
                     mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)
                self.assertEqual(tb._read_json(data_dir / ".offset_assistant.json")["offset"], 51)
                self.assertEqual(tb._read_json(data_dir / ".offset_manager.json")["offset"], 61)

                drained = tb.drain_pending_events(data_dir)
                by_role = {ev["bot_role"]: ev for ev in drained}
                self.assertEqual(set(by_role.keys()), {"assistant", "manager"})
                self.assertEqual(by_role["assistant"]["user_id"], "200")
                self.assertEqual(by_role["manager"]["user_id"], "100")

                health = tb._read_json(state_dir / "poller_health.json")
                self.assertIn("assistant", health["bots"])
                self.assertIn("manager", health["bots"])
            finally:
                _close_poller_logger(state_dir)


class TestTransientNetworkBackoffAndRecovery(unittest.TestCase):
    """Test fast 15s backoff cap on DNS/network errors and explicit recovery tracking."""

    def test_dns_network_error_uses_fast_backoff_cap_15s_and_tracks_recovery(self) -> None:
        import socket

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            token = "555555:TOKEN_DNS_TEST"
            args = _make_poller_args(state_dir, data_dir, once=False)

            call_count = 0
            sleep_calls: list[float] = []
            degraded_snapshot: dict | None = None

            def fake_api(_tok, _method, _params, timeout=35):
                nonlocal call_count
                call_count += 1
                if call_count <= 6:
                    raise urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))
                return {"ok": True, "result": []}

            def fake_sleep(seconds: float, _stop_event, _health, _interval) -> None:
                nonlocal degraded_snapshot
                sleep_calls.append(seconds)
                if len(sleep_calls) == 6:
                    degraded_snapshot = tb._read_json(state_dir / "poller_health.json")

            orig_record_ok = tp.PollerHealthTracker.record_poll_ok

            def spy_record_ok(self_tracker, updates_count: int = 0, offset=None):
                rec = orig_record_ok(self_tracker, updates_count=updates_count, offset=offset)
                # Terminate loop right after logging recovery
                raise KeyboardInterrupt()

            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=fake_api),
                    mock.patch.object(tp, "_interruptible_sleep", side_effect=fake_sleep),
                    mock.patch.object(tp.PollerHealthTracker, "record_poll_ok", spy_record_ok),
                ):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)

                self.assertEqual(sleep_calls, [2.0, 4.0, 8.0, 12.0, 15.0, 15.0])
                self.assertIsNotNone(degraded_snapshot)
                self.assertEqual(degraded_snapshot["status"], "running")
                self.assertEqual(degraded_snapshot["network_status"], "degraded")
                self.assertIsNotNone(degraded_snapshot["network_down_since_ts"])
                self.assertEqual(degraded_snapshot["consecutive_errors"], 6)

                final_health = tb._read_json(state_dir / "poller_health.json")
                self.assertEqual(final_health["network_status"], "online")
                self.assertIsNone(final_health["network_down_since_ts"])
                self.assertIsNotNone(final_health["network_recovered_ts"])
                self.assertEqual(final_health["last_recovery_error_count"], 6)
                self.assertIsNone(final_health["last_error"])
                self.assertIn("Temporary failure in name resolution", final_health["last_recovered_error"])
            finally:
                _close_poller_logger(state_dir)

    def test_http_500_keeps_conservative_60s_backoff_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            token = "555555:TOKEN_500_TEST"
            args = _make_poller_args(state_dir, data_dir, once=False)

            sleep_calls: list[float] = []

            def fake_api(_tok, _method, _params, timeout=35):
                raise urllib.error.HTTPError(
                    f"https://api.telegram.org/bot{token}/getUpdates",
                    500,
                    "Internal Server Error",
                    {},
                    io.BytesIO(b'{"ok": false, "description": "Internal error"}'),
                )

            def fake_sleep(seconds: float, stop_event, _health, _interval) -> None:
                sleep_calls.append(seconds)
                if len(sleep_calls) >= 6:
                    stop_event.set()

            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=fake_api),
                    mock.patch.object(tp, "_interruptible_sleep", side_effect=fake_sleep),
                ):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)
                self.assertEqual(sleep_calls, [2.0, 4.0, 8.0, 16.0, 30.0, 60.0])
            finally:
                _close_poller_logger(state_dir)


class TestPollerLateOffsetReload(unittest.TestCase):
    """Test that telegram_poller reloads a late-seeded .offset.json when started with offset=None."""

    def test_reloads_late_seeded_offset_when_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            token = "555555:TOKEN_LATE_OFFSET"
            args = _make_poller_args(state_dir, data_dir, once=False)

            seen_offsets: list[int | None] = []

            def fake_api(_tok, _method, params, timeout=35):
                seen_offsets.append(params.get("offset"))
                if len(seen_offsets) == 1:
                    tb._atomic_write_json(
                        data_dir / ".offset.json",
                        {"offset": 985655136, "ts": time.time(), "seeded_by": "telegram_shift_relay"},
                    )
                    return {"ok": True, "result": []}
                raise tp._PollerShutdown("done")

            try:
                with (
                    mock.patch.object(tp, "resolve_bot_token", return_value=token),
                    mock.patch.object(tb, "telegram_api_call", side_effect=fake_api),
                ):
                    rc = tp.run_poller(args)
                self.assertEqual(rc, 0)
                self.assertEqual(seen_offsets, [None, 985655136])
                health = tb._read_json(state_dir / "poller_health.json")
                self.assertEqual(health.get("offset"), 985655136)
            finally:
                _close_poller_logger(state_dir)


class TestTypingIndicatorManager(unittest.TestCase):
    """Test intermittent native typing indicator rhythm, TTL, short acks, and stop signals."""

    def test_compute_next_typing_delay_ranges(self) -> None:
        import random as _random

        rng = _random.Random(42)
        for _ in range(100):
            delay_burst, rem = tp.compute_next_typing_delay(1, rng=rng)
            self.assertGreaterEqual(delay_burst, 3.8)
            self.assertLessEqual(delay_burst, 4.3)
            self.assertEqual(rem, 0)

            delay_pause, next_burst = tp.compute_next_typing_delay(0, rng=rng)
            self.assertGreaterEqual(delay_pause, 6.0)  # 5.0s Telegram duration + 1.0s min pause
            self.assertLessEqual(delay_pause, 8.0)     # 5.0s Telegram duration + 3.0s max pause
            self.assertIn(next_burst, (0, 1))

    def test_activate_step_once_and_stop_session(self) -> None:
        import random as _random
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            stop_event = _threading.Event()
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=stop_event,
                rng=_random.Random(7),
            )
            calls: list[tuple[str, str, dict]] = []

            def fake_api(tok, method, payload=None, timeout=3):
                calls.append((tok, method, dict(payload or {})))
                return {"ok": True, "result": True}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                now_wall = time.time()
                base_mono = time.monotonic()
                mgr.activate("assistant", "743500749", ttl_seconds=60.0)
                mgr.step_once(now_mono=base_mono + 0.1, now_wall=now_wall)
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0], ("111:AST", "sendChatAction", {"chat_id": "743500749", "action": "typing"}))

                # Before next pulse window -> no extra call
                mgr.step_once(now_mono=base_mono + 2.0, now_wall=now_wall + 2.0)
                self.assertEqual(len(calls), 1)

                # Well past max pause (8s) -> fires next pulse
                mgr.step_once(now_mono=base_mono + 9.0, now_wall=now_wall + 9.0)
                self.assertEqual(len(calls), 2)

                # Stop session -> no further pulses
                self.assertTrue(tb.stop_typing_session(data_dir, bot_role="assistant", chat_id="743500749"))
                mgr.step_once(now_mono=base_mono + 20.0, now_wall=now_wall + 20.0)
                self.assertEqual(len(calls), 2)

    def test_ttl_expiration_clears_marker_and_stops_pulses(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            stop_event = _threading.Event()
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=stop_event,
            )
            calls: list[str] = []

            def fake_api(_tok, method, _payload=None, timeout=3):
                calls.append(method)
                return {"ok": True, "result": True}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                now_wall = time.time()
                base_mono = time.monotonic()
                mgr.activate("assistant", "743500749", ttl_seconds=10.0)
                mgr.step_once(now_mono=base_mono + 0.1, now_wall=now_wall)
                self.assertEqual(len(calls), 1)

                # Past TTL -> marker pruned, no new pulse
                mgr.step_once(now_mono=base_mono + 15.0, now_wall=now_wall + 15.0)
                self.assertEqual(len(calls), 1)
                active, _ = tb.is_typing_session_active(data_dir, bot_role="assistant", chat_id="743500749", now_ts=now_wall + 15.0)
                self.assertFalse(active)

    def test_process_updates_batch_short_ack_media_and_unknown_user(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)
            users_file = Path(tmp) / "telegram_users.json"
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [{"nome": "Andrea", "id": "12345"}],
                    "banned": [],
                },
            )
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set())
            health = tp.PollerHealthTracker(state_dir, token="111:AST")
            offset_path = data_dir / ".offset.json"
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=_threading.Event(),
            )
            api_calls: list[tuple[str, dict]] = []

            def fake_api(_tok, method, payload=None, timeout=3):
                api_calls.append((method, dict(payload or {})))
                return {"ok": True, "result": True}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                # 1. Unknown user -> no typing, no marker
                tp.process_updates_batch(
                    [_make_update(1, 99999, "ciao")],
                    token="111:AST",
                    data_dir=data_dir,
                    offset_path=offset_path,
                    users_mgr=users_mgr,
                    health=health,
                    typing_mgr=mgr,
                )
                self.assertEqual(len(api_calls), 0)
                self.assertEqual(tb.list_active_typing_sessions(data_dir), [])

                # 2. Short ack without media -> one-shot typing, NO persistent marker
                for uid, txt in ((2, "ok"), (3, "Grazie!"), (4, "👍")):
                    tp.process_updates_batch(
                        [_make_update(uid, 12345, txt)],
                        token="111:AST",
                        data_dir=data_dir,
                        offset_path=offset_path,
                        users_mgr=users_mgr,
                        health=health,
                        typing_mgr=mgr,
                    )
                self.assertEqual(len(api_calls), 3)
                self.assertEqual(tb.list_active_typing_sessions(data_dir), [])

                # 3. Real message -> persistent marker activated
                tp.process_updates_batch(
                    [_make_update(5, 12345, "Mi prepari il preventivo Rossi?")],
                    token="111:AST",
                    data_dir=data_dir,
                    offset_path=offset_path,
                    users_mgr=users_mgr,
                    health=health,
                    typing_mgr=mgr,
                )
                active, _ = tb.is_typing_session_active(data_dir, bot_role="assistant", chat_id="12345")
                self.assertTrue(active)

                # Clear and verify short ack WITH media DOES activate marker
                tb.stop_typing_session(data_dir, bot_role="assistant", chat_id="12345")
                with mock.patch.object(
                    tb,
                    "download_telegram_file",
                    side_effect=lambda _t, _f, dest: (dest.parent.mkdir(parents=True, exist_ok=True), dest.write_bytes(b"img"), dest)[2],
                ):
                    tp.process_updates_batch(
                        [_make_update(6, 12345, "ok", extra_msg={"photo": [{"file_id": "p1"}]})],
                        token="111:AST",
                        data_dir=data_dir,
                        offset_path=offset_path,
                        users_mgr=users_mgr,
                        health=health,
                        typing_mgr=mgr,
                    )
                active_media, _ = tb.is_typing_session_active(data_dir, bot_role="assistant", chat_id="12345")
                self.assertTrue(active_media)

    def test_http_403_stops_typing_session_and_external_start_is_discovered(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=_threading.Event(),
            )
            # External start (e.g., send --keep-typing or typing --start)
            tb.start_typing_session(data_dir, bot_role="assistant", chat_id="55501", ttl_seconds=60.0)
            err_403 = urllib.error.HTTPError(
                "https://api.telegram.org/bot111:AST/sendChatAction",
                403,
                "Forbidden",
                {},
                io.BytesIO(b'{"ok": false, "description": "Forbidden: bot was blocked by the user"}'),
            )
            with mock.patch.object(tb, "telegram_api_call", side_effect=err_403) as mock_api:
                mgr.step_once(now_mono=50.0, now_wall=time.time())
                self.assertEqual(mock_api.call_count, 1)

            active, _ = tb.is_typing_session_active(data_dir, bot_role="assistant", chat_id="55501")
            self.assertFalse(active)

    def test_fallback_message_sent_once_after_delay_and_restarts_typing(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=_threading.Event(),
                fallback_delay_seconds=35.0,
            )
            calls: list[tuple[str, dict]] = []

            def fake_api(_tok, method, payload=None, timeout=5):
                calls.append((method, dict(payload or {})))
                return {"ok": True, "result": True}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                now_wall = time.time()
                base_mono = time.monotonic()
                mgr.activate("assistant", "743500749", ttl_seconds=120.0)
                # Ensure marker started_at matches now_wall for deterministic testing
                tb.start_typing_session(
                    data_dir,
                    bot_role="assistant",
                    chat_id="743500749",
                    ttl_seconds=120.0,
                    now_ts=now_wall,
                    announced=False,
                )

                # t+10s -> typing only, NO sendMessage
                mgr.step_once(now_mono=base_mono + 10.0, now_wall=now_wall + 10.0)
                self.assertEqual([m for m, _ in calls if m == "sendMessage"], [])

                # t+36s -> exactly 1 sendMessage + immediate sendChatAction restart
                calls.clear()
                mgr.step_once(now_mono=base_mono + 36.0, now_wall=now_wall + 36.0)
                methods = [m for m, _ in calls]
                self.assertEqual(methods.count("sendMessage"), 1)
                self.assertIn("sendChatAction", methods)
                self.assertLess(methods.index("sendMessage"), methods.index("sendChatAction"))
                active, rec = tb.is_typing_session_active(
                    data_dir,
                    bot_role="assistant",
                    chat_id="743500749",
                    now_ts=now_wall + 36.0,
                )
                self.assertTrue(active)
                self.assertTrue(rec.get("announced"))

                # t+60s -> NO second sendMessage
                calls.clear()
                mgr.step_once(now_mono=base_mono + 60.0, now_wall=now_wall + 60.0)
                self.assertEqual([m for m, _ in calls if m == "sendMessage"], [])

    def test_fallback_suppressed_when_marked_announced_externally(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=_threading.Event(),
                fallback_delay_seconds=35.0,
            )
            calls: list[tuple[str, dict]] = []

            def fake_api(_tok, method, payload=None, timeout=5):
                calls.append((method, dict(payload or {})))
                return {"ok": True, "result": True}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                now_wall = time.time()
                base_mono = time.monotonic()
                # Simulate cmd_send --keep-typing before 35s
                tb.start_typing_session(
                    data_dir,
                    bot_role="assistant",
                    chat_id="743500749",
                    ttl_seconds=tb.KEEP_TYPING_MAX_TTL_SECONDS,
                    now_ts=now_wall,
                    announced=True,
                )
                mgr.step_once(now_mono=base_mono + 45.0, now_wall=now_wall + 45.0)
                methods = [m for m, _ in calls]
                self.assertNotIn("sendMessage", methods)
                self.assertIn("sendChatAction", methods)

    def test_fallback_suppressed_when_stopped_before_delay(self) -> None:
        import threading as _threading

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            mgr = tp.TypingIndicatorManager(
                data_dir=data_dir,
                tokens_by_role={"assistant": "111:AST"},
                stop_event=_threading.Event(),
                fallback_delay_seconds=35.0,
            )
            calls: list[tuple[str, dict]] = []

            def fake_api(_tok, method, payload=None, timeout=5):
                calls.append((method, dict(payload or {})))
                return {"ok": True, "result": True}

            with mock.patch.object(tb, "telegram_api_call", side_effect=fake_api):
                now_wall = time.time()
                base_mono = time.monotonic()
                tb.start_typing_session(
                    data_dir,
                    bot_role="assistant",
                    chat_id="743500749",
                    ttl_seconds=120.0,
                    now_ts=now_wall,
                    announced=False,
                )
                mgr.step_once(now_mono=base_mono + 5.0, now_wall=now_wall + 5.0)
                tb.stop_typing_session(data_dir, bot_role="assistant", chat_id="743500749")
                calls.clear()
                mgr.step_once(now_mono=base_mono + 40.0, now_wall=now_wall + 40.0)
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
