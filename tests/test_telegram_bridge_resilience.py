#!/usr/bin/env python3
"""Isolated unit tests for Telegram Bridge & Credentials Manager resilience."""

from __future__ import annotations

import argparse
import io
import json
import os
import queue
import sys
import tempfile
import threading
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import credentials_manager as cm  # noqa: E402
import telegram_bridge as tb  # noqa: E402
import telegram_poller as tp  # noqa: E402


class TestBootIdLockResilience(unittest.TestCase):
    """Test boot_id & hostname persistence and stale lock cleanup on reboot."""

    def test_cleanup_stale_lock_removes_lock_on_boot_id_mismatch_even_with_live_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "wait.lock"
            # PID is our own live PID, but boot_id is from a previous VM boot
            tb._atomic_write_json(
                lock_path,
                {
                    "pid": os.getpid(),
                    "ts": 1000.0,
                    "platform": "linux",
                    "boot_id": "old-boot-uuid-1111",
                    "hostname": "vm-prev",
                },
            )
            with mock.patch.object(tb, "_get_boot_id", return_value="new-boot-uuid-2222"):
                res = tb.cleanup_stale_lock(lock_path, force=False)

            self.assertEqual(res["status"], "stale_cleaned")
            self.assertTrue(res["cleaned"])
            self.assertTrue(res["boot_id_mismatch"])
            self.assertEqual(res["reason"], "boot_id_mismatch")
            self.assertFalse(lock_path.exists())

    def test_single_instance_lock_writes_boot_id_and_hostname(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            lock = tb.SingleInstanceLock(state_dir)
            with mock.patch.object(tb, "_get_boot_id", return_value="boot-abc-123"):
                lock.acquire()
            try:
                data = tb._read_json(state_dir / "wait.lock", default={})
                self.assertEqual(data.get("pid"), os.getpid())
                self.assertEqual(data.get("boot_id"), "boot-abc-123")
                self.assertTrue(data.get("hostname"))
            finally:
                lock.release()


class TestGeminiTokenFallbacks(unittest.TestCase):
    """Test resolve_bot_token() fallbacks to ~/.gemini/.env.secrets and bot_token.txt."""

    def test_resolve_bot_token_from_gemini_env_secrets_and_bot_token_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            gemini_dir = fake_home / ".gemini"
            (gemini_dir / "telegram_bridge").mkdir(parents=True, exist_ok=True)
            (gemini_dir / ".env.secrets").write_text('TELEGRAM_BOT_TOKEN="env-sec-tok-1"\n', encoding="utf-8")
            (gemini_dir / "telegram_bridge" / "bot_token.txt").write_text("txt-tok-2\n", encoding="utf-8")

            with (
                mock.patch.dict(
                    "os.environ",
                    {"TELEGRAM_BOT_TOKEN": "", "XDG_CONFIG_HOME": tmp, "BACKOFFICE_SECRETS_CACHE_FILE": ""},
                    clear=False,
                ),
                mock.patch.object(Path, "home", return_value=fake_home),
                mock.patch.object(tb, "_find_repo_root", return_value=fake_home / "no-repo"),
                mock.patch.object(tb, "_read_token_from_winreg", return_value=None),
                mock.patch.object(tb, "_read_token_from_profilo", return_value=None),
            ):
                self.assertEqual(tb.resolve_bot_token(), "env-sec-tok-1")
                (gemini_dir / ".env.secrets").unlink()
                self.assertEqual(tb.resolve_bot_token(), "txt-tok-2")


class TestSetRoutingAndDaemons(unittest.TestCase):
    """Test set-routing and daemons.json subcommands."""

    def test_set_routing_and_daemons_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"

            with redirect_stdout(io.StringIO()):
                rc = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "set-routing",
                    "--last-chat-id", "445566",
                    "--active-worker-id", "worker-xyz",
                ])
            self.assertEqual(rc, 0)
            routing = tb._read_json(data_dir / "routing_state.json", default={})
            self.assertEqual(routing["last_chat_id"], "445566")
            self.assertEqual(routing["445566"]["active_worker_id"], "worker-xyz")

            with redirect_stdout(io.StringIO()):
                rc_reg = tb.main([
                    "--state-dir", str(state_dir),
                    "--data-dir", str(data_dir),
                    "register-daemon",
                    "--name", "sidecar3016",
                    "--command", "node server.mjs",
                    "--cwd", tmp,
                ])
            self.assertEqual(rc_reg, 0)

            buf_ls = io.StringIO()
            with redirect_stdout(buf_ls):
                rc_ls = tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "list-daemons"])
            self.assertEqual(rc_ls, 0)
            ls_json = json.loads(buf_ls.getvalue())
            self.assertEqual(ls_json["count"], 1)
            self.assertIn("sidecar3016", ls_json["daemons"])

            buf_hb = io.StringIO()
            with redirect_stdout(buf_hb):
                rc_hb = tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "heartbeat-report"])
            self.assertEqual(rc_hb, 0)
            hb_json = json.loads(buf_hb.getvalue())
            self.assertIn("sidecar3016", hb_json["daemons"])

            with redirect_stdout(io.StringIO()):
                rc_un = tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "unregister-daemon", "--name", "sidecar3016"])
            self.assertEqual(rc_un, 0)
            self.assertEqual(tb._load_daemons(state_dir), {})


class TestCmdSendRetryAndEmptyWhitelist(unittest.TestCase):
    """Test cmd_send exponential backoff retry on HTTP 503 and fail-closed empty allowed_senders."""

    def test_cmd_send_retries_on_http_503_then_succeeds(self) -> None:
        err_503 = urllib.error.HTTPError("https://api.telegram.org", 503, "Service Unavailable", {}, None)
        args = argparse.Namespace(
            state_dir=None,
            data_dir=None,
            chat_id="12345",
            text="retry test",
            reply_to=None,
        )
        buf = io.StringIO()
        with (
            mock.patch.object(tb, "resolve_bot_token", return_value="fake-tok"),
            mock.patch.object(tb, "telegram_api_call", side_effect=[err_503, err_503, {"ok": True, "result": {"message_id": 9}}]) as api_mock,
            mock.patch.object(tb.time, "sleep") as sleep_mock,
            redirect_stdout(buf),
        ):
            rc = tb.cmd_send(args)

        self.assertEqual(rc, 0)
        self.assertEqual(api_mock.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep_mock.call_args_list], [1.0, 2.0])
        self.assertTrue(json.loads(buf.getvalue())["ok"])

    def test_empty_allowed_senders_ignores_unless_allow_all(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)
            offset_path = data_dir / ".offset.json"
            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
            updates = [
                {
                    "update_id": 500,
                    "message": {"chat": {"id": 111}, "from": {"id": 111}, "text": "hi"},
                }
            ]

            users_closed = tp.DynamicUsersConfig(None, allowed_senders=set(), allow_all=False)
            _, written_closed = tp.process_updates_batch(
                updates,
                token="tok",
                data_dir=data_dir,
                offset_path=offset_path,
                users_mgr=users_closed,
                health=health,
            )
            self.assertEqual(written_closed, 0)
            self.assertEqual(tb.drain_pending_events(data_dir), [])

            users_open = tp.DynamicUsersConfig(None, allowed_senders=set(), allow_all=True)
            _, written_open = tp.process_updates_batch(
                updates,
                token="tok",
                data_dir=data_dir,
                offset_path=offset_path,
                users_mgr=users_open,
                health=health,
            )
            self.assertEqual(written_open, 1)
            evts = tb.drain_pending_events(data_dir)
            self.assertEqual(len(evts), 1)
            self.assertEqual(evts[0]["text"], "hi")


class TestCredentialsManagerMirror(unittest.TestCase):
    """Test credentials_manager sync-down mirroring to ~/.gemini/backoffice/secrets_cache.json."""

    def test_sync_down_mirrors_to_gemini_backoffice_and_list_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            vault_path = fake_home / "secrets.enc"
            cm.save_vault(vault_path, {"version": 1, "env": {"TELEGRAM_BOT_TOKEN": "vault-tok"}, "email_accounts": {}}, "test-key")

            with (
                mock.patch.dict("os.environ", {"BACKOFFICE_SECRETS_CACHE_FILE": ""}, clear=False),
                mock.patch.object(Path, "home", return_value=fake_home),
            ):
                args_dn = argparse.Namespace(key="test-key", key_file=None, out_cache=None, in_file=str(vault_path), folder=cm.DEFAULT_DRIVE_FOLDER)
                with redirect_stdout(io.StringIO()):
                    rc = cm.cmd_sync_down(args_dn)
                self.assertEqual(rc, 0)

                primary = cm.get_default_cache_path()
                mirror = cm.get_gemini_mirror_cache_path()
                self.assertTrue(primary.is_file())
                self.assertTrue(mirror.is_file())

                # Remove primary and verify cmd_list --cache falls back to mirror
                primary.unlink()
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc_ls = cm.cmd_list(argparse.Namespace(cache="__DEFAULT__", key=None, key_file=None, file=None))
                self.assertEqual(rc_ls, 0)
                listed = json.loads(buf.getvalue())
                self.assertIn("TELEGRAM_BOT_TOKEN", listed["env"])


if __name__ == "__main__":
    unittest.main()
