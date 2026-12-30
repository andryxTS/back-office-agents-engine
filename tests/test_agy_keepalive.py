#!/usr/bin/env python3
"""Isolated unit tests for tools/keepalive_client/agy_keepalive.py (stdlib unittest + mock)."""

from __future__ import annotations

import io
import json
import logging
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
KEEPALIVE_DIR = REPO_ROOT / "tools" / "keepalive_client"
if str(KEEPALIVE_DIR) not in sys.path:
    sys.path.insert(0, str(KEEPALIVE_DIR))

import agy_keepalive as ka  # noqa: E402


def _close_keepalive_logger() -> None:
    logger = logging.getLogger("agy_keepalive")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass


class TestPromptPoolsAndSelection(unittest.TestCase):
    """Test natural Italian prompt pools and non-repeating pick_prompt()."""

    def test_prompt_pools_sizes(self) -> None:
        self.assertGreaterEqual(len(ka.PING_PROMPTS), 12)
        self.assertGreaterEqual(len(ka.START_DAY_PROMPTS), 4)
        self.assertGreaterEqual(len(ka.EOD_PROMPTS), 4)
        self.assertEqual(len(set(ka.PING_PROMPTS)), len(ka.PING_PROMPTS))

    def test_pick_prompt_never_repeats_consecutively(self) -> None:
        for mode in ("ping", "start_day", "eod"):
            last: str | None = None
            seen: set[str] = set()
            for _ in range(100):
                chosen = ka.pick_prompt(mode, last)
                self.assertNotEqual(chosen, last, f"Consecutive duplicate in mode={mode}")
                self.assertIn(chosen, ka.PROMPTS_BY_MODE[mode])
                seen.add(chosen)
                last = chosen
            self.assertGreater(len(seen), 1)


class TestAnsiAndConversationIdExtraction(unittest.TestCase):
    """Test strip_ansi() and extract_conversation_id() on noisy PTY output."""

    def test_strip_ansi_csi_osc_and_control_chars(self) -> None:
        raw = (
            "\x1b]0;Antigravity CLI\x07"
            "\x1b[32mConnessione ok\x1b[0m\r\n"
            "\x1b[1;34mSessione:\x1b[0m attiva\x08\r\n"
        )
        cleaned = ka.strip_ansi(raw)
        self.assertNotIn("\x1b", cleaned)
        self.assertIn("Connessione ok", cleaned)
        self.assertIn("Sessione: attiva", cleaned)

    def test_extract_conversation_id_flag_and_fallback(self) -> None:
        uuid1 = "12345678-1234-5678-9abc-def012345678"
        uuid2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

        noisy_flag = (
            f"\x1b]0;agy\x07\x1b[36mResume with:\x1b[0m "
            f"agy --remote-agent --conversation={uuid1}\x1b[0m\r\n"
        )
        self.assertEqual(ka.extract_conversation_id(noisy_flag), uuid1)

        noisy_fallback = (
            f"\x1b[33mAttached to conversation: {uuid2}\x1b[0m\r\n"
        )
        self.assertEqual(ka.extract_conversation_id(noisy_fallback), uuid2)

        self.assertIsNone(ka.extract_conversation_id("Nessun identificativo presente"))


class TestDailyStateLifecycle(unittest.TestCase):
    """Test keepalive_state.json persistence, same-day reuse, and next-day reset."""

    def test_state_reuse_same_day_and_reset_on_date_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "keepalive_state.json"
            log_path = Path(tmp) / "keepalive.log"
            cfg_path = Path(tmp) / "keepalive_config.json"
            cfg_path.write_text(json.dumps({"log_file": str(log_path)}), encoding="utf-8")

            conv_uuid = "11111111-2222-3333-4444-555555555555"
            pty_output = f"\x1b[32mok\x1b[0m\nResume: --conversation={conv_uuid}\n"

            try:
                # 1. start_day creates state with conversation_id
                buf1 = io.StringIO()
                with (
                    mock.patch.object(ka, "today_str", return_value="2026-11-19"),
                    mock.patch.object(ka, "run_pty_command", return_value=(pty_output, 0, False)) as pty1,
                    redirect_stdout(buf1),
                ):
                    rc1 = ka.main(["start_day", "--config", str(cfg_path), "--state-file", str(state_path)])
                self.assertEqual(rc1, ka.EXIT_OK)
                out1 = json.loads(buf1.getvalue())
                self.assertEqual(out1["conversation_id"], conv_uuid)
                self.assertNotIn(f"--conversation={conv_uuid}", pty1.call_args.kwargs["cmd"])

                saved1 = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(saved1["date"], "2026-11-19")
                self.assertEqual(saved1["conversation_id"], conv_uuid)
                self.assertEqual(saved1["runs_today"], 1)

                # 2. ping on same day reuses conversation_id
                buf2 = io.StringIO()
                with (
                    mock.patch.object(ka, "today_str", return_value="2026-11-19"),
                    mock.patch.object(ka, "run_pty_command", return_value=("ok\n", 0, False)) as pty2,
                    redirect_stdout(buf2),
                ):
                    rc2 = ka.main(["ping", "--config", str(cfg_path), "--state-file", str(state_path)])
                self.assertEqual(rc2, ka.EXIT_OK)
                self.assertIn(f"--conversation={conv_uuid}", pty2.call_args.kwargs["cmd"])
                saved2 = json.loads(state_path.read_text(encoding="utf-8"))
                self.assertEqual(saved2["runs_today"], 2)
                self.assertEqual(saved2["conversation_id"], conv_uuid)

                # 3. eod on same day still reuses conversation_id
                buf3 = io.StringIO()
                with (
                    mock.patch.object(ka, "today_str", return_value="2026-11-19"),
                    mock.patch.object(ka, "run_pty_command", return_value=("ok\n", 0, False)) as pty3,
                    redirect_stdout(buf3),
                ):
                    rc3 = ka.main(["eod", "--config", str(cfg_path), "--state-file", str(state_path)])
                self.assertEqual(rc3, ka.EXIT_OK)
                self.assertIn(f"--conversation={conv_uuid}", pty3.call_args.kwargs["cmd"])

                # 4. Next day automatically resets conversation_id and runs_today
                with mock.patch.object(ka, "today_str", return_value="2026-11-20"):
                    next_day_state = ka.load_state(state_path)
                self.assertEqual(next_day_state["date"], "2026-11-20")
                self.assertIsNone(next_day_state["conversation_id"])
                self.assertEqual(next_day_state["runs_today"], 0)
                self.assertIsNotNone(next_day_state["last_prompt"])
            finally:
                _close_keepalive_logger()


class TestAuthErrorDetection(unittest.TestCase):
    """Test detect_auth_error() and CLI exit code 10 on expired session."""

    def test_detect_auth_error_patterns(self) -> None:
        positive_samples = [
            "Error: not logged in. Please run `agy login`.",
            "\x1b[31mAuthentication failed: token expired\x1b[0m",
            "HTTP 401 Unauthorized - session expired",
            "OAuth token invalid, please re-authenticate",
        ]
        for sample in positive_samples:
            with self.subTest(sample=sample):
                self.assertTrue(ka.detect_auth_error(sample))

        self.assertFalse(ka.detect_auth_error("ok\nTutto operativo."))
        self.assertFalse(ka.detect_auth_error(""))

    def test_cli_returns_exit_10_and_auth_error_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "keepalive_state.json"
            log_path = Path(tmp) / "keepalive.log"
            cfg_path = Path(tmp) / "keepalive_config.json"
            cfg_path.write_text(json.dumps({"log_file": str(log_path)}), encoding="utf-8")

            try:
                buf = io.StringIO()
                with (
                    mock.patch.object(
                        ka,
                        "run_pty_command",
                        return_value=("\x1b[31mError: not logged in. Run agy login\x1b[0m", 1, True),
                    ),
                    redirect_stdout(buf),
                    redirect_stderr(io.StringIO()),
                ):
                    rc = ka.main(["ping", "--config", str(cfg_path), "--state-file", str(state_path)])

                self.assertEqual(rc, ka.EXIT_AUTH_ERROR)
                self.assertEqual(rc, 10)
                payload = json.loads(buf.getvalue())
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["status"], "auth_error")
                self.assertEqual(payload["exit_code"], 10)
            finally:
                _close_keepalive_logger()


class TestDryRunModes(unittest.TestCase):
    """Test --dry-run for start_day, ping, and eod."""

    def test_dry_run_all_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "keepalive_state.json"
            log_path = Path(tmp) / "keepalive.log"
            cfg_path = Path(tmp) / "keepalive_config.json"
            cfg_path.write_text(json.dumps({"log_file": str(log_path)}), encoding="utf-8")

            fixed_now = datetime(2026, 11, 19, 9, 30, 0)
            expected_coverage = (fixed_now + timedelta(hours=6)).strftime("%H:%M")  # "15:30"

            try:
                for mode in ("start_day", "ping", "eod"):
                    with self.subTest(mode=mode):
                        buf = io.StringIO()
                        with (
                            mock.patch.object(ka, "datetime") as dt_mock,
                            redirect_stdout(buf),
                        ):
                            dt_mock.now.return_value = fixed_now
                            rc = ka.main(
                                [
                                    mode,
                                    "--dry-run",
                                    "--config",
                                    str(cfg_path),
                                    "--state-file",
                                    str(state_path),
                                ]
                            )

                        self.assertEqual(rc, 0)
                        payload = json.loads(buf.getvalue())
                        self.assertTrue(payload["ok"])
                        self.assertEqual(payload["status"], "dry_run")
                        self.assertTrue(payload["dry_run"])
                        self.assertEqual(payload["mode"], mode)
                        self.assertEqual(payload["project"], "Back-Office Remoto")
                        cmd = payload["command"]
                        self.assertIn("--remote-agent", cmd)
                        self.assertIn("--project", cmd)
                        proj_idx = cmd.index("--project")
                        self.assertEqual(cmd[proj_idx + 1], "Back-Office Remoto")
                        self.assertRegex(payload["coverage_until"], r"^\d{2}:\d{2}$")
                        self.assertEqual(payload["coverage_until"], expected_coverage)
            finally:
                _close_keepalive_logger()


class TestAdaptiveScheduleEnabledAndFastMode(unittest.TestCase):
    """Test compute_interval_minutes(), enabled=false gating, --force, and --fast."""

    def test_compute_interval_minutes_adaptive_and_static(self) -> None:
        cfg = {
            "adaptive_schedule": True,
            "morning_interval_minutes": 180,
            "afternoon_interval_minutes": 90,
            "evening_interval_minutes": 60,
        }
        self.assertEqual(ka.compute_interval_minutes(8, cfg), 180)
        self.assertEqual(ka.compute_interval_minutes(13, cfg), 180)
        self.assertEqual(ka.compute_interval_minutes(14, cfg), 90)
        self.assertEqual(ka.compute_interval_minutes(16, cfg), 90)
        self.assertEqual(ka.compute_interval_minutes(17, cfg), 60)
        self.assertEqual(ka.compute_interval_minutes(22, cfg), 60)

        static_cfg = dict(cfg, adaptive_schedule=False)
        self.assertEqual(ka.compute_interval_minutes(18, static_cfg), 180)

    def test_disabled_config_skips_execution_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "keepalive_state.json"
            log_path = Path(tmp) / "keepalive.log"
            cfg_path = Path(tmp) / "keepalive_config.json"
            cfg_path.write_text(
                json.dumps({"enabled": False, "log_file": str(log_path)}),
                encoding="utf-8",
            )
            try:
                buf = io.StringIO()
                with (
                    mock.patch.object(ka, "run_pty_command") as pty_mock,
                    redirect_stdout(buf),
                ):
                    rc = ka.main(["ping", "--config", str(cfg_path), "--state-file", str(state_path)])
                self.assertEqual(rc, ka.EXIT_OK)
                pty_mock.assert_not_called()
                payload = json.loads(buf.getvalue())
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["status"], "disabled")
                self.assertFalse(payload["enabled"])

                # --force bypassa enabled=false
                buf2 = io.StringIO()
                with (
                    mock.patch.object(ka, "run_pty_command", return_value=("ok\n", 0, False)) as pty_mock2,
                    redirect_stdout(buf2),
                ):
                    rc2 = ka.main(["ping", "--force", "--config", str(cfg_path), "--state-file", str(state_path)])
                self.assertEqual(rc2, ka.EXIT_OK)
                pty_mock2.assert_called_once()
            finally:
                _close_keepalive_logger()

    def test_fast_flag_reduces_pty_waits_for_shutdown_eod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "keepalive_state.json"
            log_path = Path(tmp) / "keepalive.log"
            cfg_path = Path(tmp) / "keepalive_config.json"
            cfg_path.write_text(json.dumps({"log_file": str(log_path)}), encoding="utf-8")

            try:
                buf = io.StringIO()
                with (
                    mock.patch.object(ka, "run_pty_command", return_value=("ok\n", 0, False)) as pty_mock,
                    redirect_stdout(buf),
                ):
                    rc = ka.main(["eod", "--fast", "--config", str(cfg_path), "--state-file", str(state_path)])
                self.assertEqual(rc, ka.EXIT_OK)
                self.assertEqual(pty_mock.call_args.kwargs["wait_seconds"], 12.0)
                self.assertEqual(pty_mock.call_args.kwargs["exit_wait_seconds"], 2.0)

                buf_dry = io.StringIO()
                with redirect_stdout(buf_dry):
                    rc_dry = ka.main(
                        ["eod", "--fast", "--dry-run", "--config", str(cfg_path), "--state-file", str(state_path)]
                    )
                self.assertEqual(rc_dry, ka.EXIT_OK)
                dry_payload = json.loads(buf_dry.getvalue())
                self.assertTrue(dry_payload["fast"])
                self.assertEqual(dry_payload["wait_seconds"], 12.0)
                self.assertEqual(dry_payload["exit_wait_seconds"], 2.0)
            finally:
                _close_keepalive_logger()


    def test_detect_project_not_found(self) -> None:
        self.assertTrue(
            ka.detect_project_not_found(
                "⚠ Project Not Found\nRemote project Back-Office Remote not found, using this machine's default"
            )
        )
        self.assertFalse(ka.detect_project_not_found("remote · Back-Office Remoto · ok"))

    def test_start_day_prompts_and_model_flag(self) -> None:
        for p in ka.START_DAY_PROMPTS:
            self.assertIn("SKILL_TELEGRAM_BRIDGE.md", p)
            self.assertIn("--remote-telegram", p)
        cmd = ka.build_command("agy", "Back-Office Remoto", "test", None, model="gemini-helium-low")
        self.assertIn("--model", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-helium-low")
        self.assertIn("-i", cmd)
        cmd_resumed = ka.build_command("agy", "Back-Office Remoto", "test", "abc-123", model="gemini-helium-low")
        self.assertIn("--conversation=abc-123", cmd_resumed)
        self.assertNotIn("-i", cmd_resumed)
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            cfg_path = Path(tmp) / "missing.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = ka.main(["start_day", "--dry-run", "--config", str(cfg_path), "--state-file", str(state_path)])
            self.assertEqual(rc, ka.EXIT_OK)
            payload = json.loads(buf.getvalue().strip())
            self.assertEqual(payload["model"], "gemini-helium-low")
            self.assertEqual(payload["wait_seconds"], 45.0)
            self.assertIn("--model", payload["command"])

            buf_stop = io.StringIO()
            with redirect_stdout(buf_stop):
                rc_stop = ka.main(["stop_listener", "--dry-run", "--config", str(cfg_path), "--state-file", str(state_path)])
            self.assertEqual(rc_stop, ka.EXIT_OK)
            stop_payload = json.loads(buf_stop.getvalue().strip())
            self.assertEqual(stop_payload["mode"], "stop_listener")
            self.assertEqual(stop_payload["wait_seconds"], 35.0)
            self.assertIn("Sezione 5.1", stop_payload["prompt"])


class TestPtyNeverSendsEscapeOrCtrlC(unittest.TestCase):
    """Regression test: PTY handlers must never send ESC (\\x1b) or Ctrl+C (\\x03) to agy."""

    def _make_fake_winpty(self, writes: list[str]) -> object:
        class FakePtyProcess:
            def __init__(self) -> None:
                self._alive = True
                self._reads = 0
                self.exitstatus = 0

            @classmethod
            def spawn(cls, cmd: list[str]) -> "FakePtyProcess":
                return cls()

            def read(self, size: int = 4096) -> str:
                self._reads += 1
                if self._reads == 1:
                    return "ok\nResume: --conversation=11111111-2222-3333-4444-555555555555\n"
                raise EOFError()

            def write(self, data: str) -> int:
                writes.append(data)
                return len(data)

            def isalive(self) -> bool:
                return self._alive

            def terminate(self, force: bool = False) -> None:
                self._alive = False

            def close(self) -> None:
                self._alive = False

        fake_mod = type("winpty", (), {"PtyProcess": FakePtyProcess})
        return fake_mod

    def test_windows_pty_new_conversation_sends_only_ctrl_d_on_exit(self) -> None:
        writes: list[str] = []
        fake_winpty = self._make_fake_winpty(writes)
        logger = logging.getLogger("agy_keepalive_test")
        with (
            mock.patch.object(ka, "_spawn_windows_pty", side_effect=lambda cmd, _log: fake_winpty.PtyProcess.spawn(cmd)),
            mock.patch.object(ka.time, "sleep", return_value=None),
        ):
            raw_out, rc, auth = ka._run_pty_windows(
                cmd=["agy", "--remote-agent", "-i", "hello"],
                wait_seconds=0.05,
                exit_wait_seconds=0.05,
                logger=logger,
                stdin_prompt=None,
            )
        self.assertEqual(rc, 0)
        self.assertFalse(auth)
        self.assertIn("ok", raw_out)
        for chunk in writes:
            self.assertNotIn("\x1b", chunk, "ESC (\\x1b) must never be sent to agy PTY")
            self.assertNotIn("\x03", chunk, "Ctrl+C (\\x03) must never be sent to agy PTY")
        self.assertEqual(writes, ["\x04", "\x04"])

    def test_windows_pty_resumed_conversation_sends_prompt_and_ctrl_d_without_esc(self) -> None:
        writes: list[str] = []
        fake_winpty = self._make_fake_winpty(writes)
        logger = logging.getLogger("agy_keepalive_test")
        with (
            mock.patch.object(ka, "_spawn_windows_pty", side_effect=lambda cmd, _log: fake_winpty.PtyProcess.spawn(cmd)),
            mock.patch.object(ka.time, "sleep", return_value=None),
        ):
            _, rc, auth = ka._run_pty_windows(
                cmd=["agy", "--remote-agent", "--conversation=11111111-2222-3333-4444-555555555555"],
                wait_seconds=0.05,
                exit_wait_seconds=0.05,
                logger=logger,
                stdin_prompt="ping",
                load_wait_seconds=0.05,
            )
        self.assertEqual(rc, 0)
        self.assertFalse(auth)
        for chunk in writes:
            self.assertNotIn("\x1b", chunk, "ESC (\\x1b) must never be sent to agy PTY")
            self.assertNotIn("\x03", chunk, "Ctrl+C (\\x03) must never be sent to agy PTY")
        self.assertEqual(writes, ["ping", "\r", "\x04", "\x04"])

    @unittest.skipUnless(sys.platform == "win32", "Native Windows ConPTY test")
    def test_native_windows_conpty_smoke_without_openconsole(self) -> None:
        import time as _time

        proc = ka._NativeConPtyProcess.spawn(["cmd.exe", "/c", "echo CONPTY_OK"])
        chunks: list[str] = []
        try:
            deadline = _time.monotonic() + 5.0
            while _time.monotonic() < deadline:
                if not proc.isalive():
                    break
                _time.sleep(0.05)
            # Chiude il pseudoconsole per drenare eventuali byte residui senza bloccare
            try:
                chunks.append(proc.read(4096))
            except EOFError:
                pass
        finally:
            proc.close()
        cleaned = ka.strip_ansi("".join(chunks))
        self.assertIn("CONPTY_OK", cleaned)
        self.assertEqual(proc.exitstatus, 0)


class TestHandbackBomAndAuthPhrasing(unittest.TestCase):
    """Tests for v1.6.x auth phrasing, UTF-8 BOM config loading, and trigger_remote_handback()."""

    def test_detect_auth_error_v16_phrasing(self) -> None:
        self.assertTrue(ka.detect_auth_error("Welcome to the Antigravity CLI. You are currently not signed in."))
        self.assertTrue(ka.detect_auth_error("Error: Please sign in to view available models."))

    def test_load_config_accepts_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "keepalive_config.json"
            cfg_path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"project": "TestBOM", "enabled": False}).encode("utf-8"))
            loaded = ka.load_config(str(cfg_path))
            self.assertEqual(loaded["project"], "TestBOM")
            self.assertFalse(loaded["enabled"])
            self.assertNotIn("_config_warning", loaded)

    def test_trigger_remote_handback_success_and_auth_error(self) -> None:
        with mock.patch.object(
            ka,
            "run_pty_command",
            return_value=("ok --conversation=11111111-2222-3333-4444-555555555555", 0, False),
        ) as pty_mock:
            res = ka.trigger_remote_handback("Avvia turno", project="Back-Office Remoto", model="flash")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["conversation_id"], "11111111-2222-3333-4444-555555555555")
        self.assertIn("--remote-agent", pty_mock.call_args.kwargs["cmd"])
        self.assertIn("flash", pty_mock.call_args.kwargs["cmd"])

        with mock.patch.object(
            ka,
            "run_pty_command",
            return_value=("Welcome to the Antigravity CLI. You are currently not signed in.", 1, False),
        ):
            res_auth = ka.trigger_remote_handback("Avvia turno")
        self.assertFalse(res_auth["ok"])
        self.assertEqual(res_auth["status"], "auth_error")
        self.assertEqual(res_auth["returncode"], ka.EXIT_AUTH_ERROR)


if __name__ == "__main__":
    unittest.main()
