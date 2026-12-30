#!/usr/bin/env python3
"""Unit tests for `tools/agy_login_gate.py` and `.agents/hooks/agy_login_gate_hook.py`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parent.parent
_TOOLS_DIR = _REPO_ROOT / "tools"
for _p in (str(_TOOLS_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_login_gate as alg  # noqa: E402


class TestAgyLoginGate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user"
        self.user_root.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_gate_not_required_when_no_telegram(self) -> None:
        with (
            mock.patch.object(alg, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(alg, "_is_telegram_configured", return_value=False),
        ):
            res = alg.is_gate_required(self.user_root, engine_root=_REPO_ROOT, force_refresh=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["required"])
        self.assertEqual(res["reason"], "no_telegram")

    def test_gate_not_required_when_authenticated(self) -> None:
        with (
            mock.patch.object(alg, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(alg, "_is_telegram_configured", return_value=True),
            mock.patch.object(
                alg.agy_cli_setup,
                "get_agy_status",
                return_value={"ok": True, "installed": True, "authenticated": True, "path": r"C:\a\agy.exe", "version": "1.6.6"},
            ),
        ):
            res = alg.is_gate_required(self.user_root, engine_root=_REPO_ROOT, force_refresh=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["required"])
        self.assertTrue(res["authenticated"])

    def test_gate_required_when_telegram_and_unauthenticated(self) -> None:
        with (
            mock.patch.object(alg, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(alg, "_is_telegram_configured", return_value=True),
            mock.patch.object(
                alg.agy_cli_setup,
                "get_agy_status",
                return_value={"ok": True, "installed": True, "authenticated": False, "path": r"C:\a\agy.exe", "version": "1.6.6"},
            ),
        ):
            res = alg.is_gate_required(self.user_root, engine_root=_REPO_ROOT, force_refresh=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["required"])
        self.assertFalse(res["authenticated"])

    def test_blocking_message_mentions_andrea_and_one_time_login(self) -> None:
        msg = alg.build_blocking_hook_message({"required": True})
        self.assertIn("Andrea", msg)
        self.assertIn("login Google una-tantum", msg)
        self.assertIn("sistema Telegram", msg)
        self.assertIn("BLOCCO TASSATIVO", msg)
        self.assertIn("verify --json", msg)
        self.assertIn("launch-login --json", msg)

    def test_evaluate_for_watcher_toast_cadence_and_auto_clear(self) -> None:
        t0 = 1_798_600_000.0
        with (
            mock.patch.object(alg, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(alg, "_is_telegram_configured", return_value=True),
            mock.patch.object(
                alg.agy_cli_setup,
                "get_agy_status",
                return_value={"ok": True, "installed": True, "authenticated": False, "path": r"C:\a\agy.exe", "version": "1.6.6"},
            ),
        ):
            r1 = alg.evaluate_for_watcher(self.user_root, engine_root=_REPO_ROOT, now_ts=t0)
            self.assertTrue(r1["should_notify"])
            self.assertTrue(r1["should_toast"])
            alg.mark_watcher_notified(Path(r1["state_path"]), 42, toasted=True, now_ts=t0)

            # 5 minutes later -> still notify card, do NOT toast again yet
            r2 = alg.evaluate_for_watcher(self.user_root, engine_root=_REPO_ROOT, now_ts=t0 + 300.0)
            self.assertTrue(r2["should_notify"])
            self.assertFalse(r2["should_toast"])

            # 25 minutes later -> toast again!
            r3 = alg.evaluate_for_watcher(self.user_root, engine_root=_REPO_ROOT, now_ts=t0 + 1500.0)
            self.assertTrue(r3["should_notify"])
            self.assertTrue(r3["should_toast"])

        # Once authenticated -> emit should_clear_event_id=42
        with (
            mock.patch.object(alg, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(alg, "_is_telegram_configured", return_value=True),
            mock.patch.object(
                alg.agy_cli_setup,
                "get_agy_status",
                return_value={"ok": True, "installed": True, "authenticated": True, "path": r"C:\a\agy.exe", "version": "1.6.6"},
            ),
        ):
            r4 = alg.evaluate_for_watcher(self.user_root, engine_root=_REPO_ROOT, now_ts=t0 + 1600.0)
        self.assertFalse(r4["should_notify"])
        self.assertEqual(r4["should_clear_event_id"], 42)

    def test_hook_subprocess_normal_and_forced(self) -> None:
        hook_script = _REPO_ROOT / ".agents" / "hooks" / "agy_login_gate_hook.py"
        payload = json.dumps({"invocationNum": 0, "conversationId": "", "transcriptPath": ""})

        env_norm = dict(os.environ)
        env_norm.pop("BACKOFFICE_FORCE_AGY_LOGIN_GATE", None)
        p_norm = subprocess.run(
            [sys.executable, str(hook_script)],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env_norm,
            timeout=10,
            check=False,
        )
        self.assertEqual(p_norm.returncode, 0)
        self.assertEqual(json.loads(p_norm.stdout), {})

        env_force = dict(os.environ)
        env_force["BACKOFFICE_FORCE_AGY_LOGIN_GATE"] = "1"
        p_force = subprocess.run(
            [sys.executable, str(hook_script)],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env_force,
            timeout=10,
            check=False,
        )
        self.assertEqual(p_force.returncode, 0)
        data = json.loads(p_force.stdout)
        sys_msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Andrea", sys_msg)
        self.assertIn("login Google una-tantum", sys_msg)


if __name__ == "__main__":
    unittest.main()
