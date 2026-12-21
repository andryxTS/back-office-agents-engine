#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests verifying zero-VBS launchers and migration script."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_ENGINE_ROOT = Path(__file__).resolve().parent.parent


def _load_pyw(module_name: str, path: Path) -> types.ModuleType:
    loader = importlib.machinery.SourceFileLoader(module_name, str(path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestZeroVbsLaunchers(unittest.TestCase):
    def test_no_vbs_files_in_repo(self) -> None:
        excluded = {".git", "node_modules", ".venv", "venv"}
        found = []
        for root, dirs, files in os.walk(_ENGINE_ROOT):
            dirs[:] = [d for d in dirs if d not in excluded]
            for name in files:
                if name.lower().endswith(".vbs"):
                    found.append(str(Path(root) / name))
        self.assertEqual(found, [], f"Unexpected .vbs files found: {found}")

    def test_launch_hidden_pyw(self) -> None:
        path = _ENGINE_ROOT / "docx_preview_sidecar" / "launch_hidden.pyw"
        mod = _load_pyw("launch_hidden_pyw_test", path)
        node_exe = mod.resolve_node_exe()
        self.assertTrue(node_exe)
        with mock.patch.object(mod.subprocess, "Popen") as popen_mock:
            rc = mod.launch(_ENGINE_ROOT / "docx_preview_sidecar")
        self.assertEqual(rc, 0)
        popen_mock.assert_called_once()
        args, kwargs = popen_mock.call_args
        self.assertTrue(str(args[0][1]).endswith("server.mjs"))
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        if sys.platform == "win32":
            self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)

    def test_avvia_assistenza_remota_pyw(self) -> None:
        path = _ENGINE_ROOT / "tools" / "remote_support" / "Avvia_Assistenza_Remota.pyw"
        mod = _load_pyw("avvia_assistenza_remota_pyw_test", path)
        node_exe = mod.resolve_node_exe()
        self.assertTrue(node_exe)
        with mock.patch.object(mod.subprocess, "Popen") as popen_mock:
            rc = mod.launch(_ENGINE_ROOT / "tools" / "remote_support")
        self.assertEqual(rc, 0)
        popen_mock.assert_called_once()
        args, kwargs = popen_mock.call_args
        self.assertTrue(str(args[0][1]).endswith("gui_server.mjs"))
        if sys.platform == "win32":
            self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)

    def test_avvia_assistenza_bootstrap_pyw(self) -> None:
        path = _ENGINE_ROOT / "installer" / "Avvia_Assistenza_Bootstrap.pyw"
        mod = _load_pyw("avvia_assistenza_bootstrap_pyw_test", path)
        node_exe = mod.resolve_node_exe(_ENGINE_ROOT)
        self.assertTrue(node_exe)
        with mock.patch.object(mod.subprocess, "Popen") as popen_mock:
            rc = mod.launch(_ENGINE_ROOT, argv=[])
        self.assertEqual(rc, 0)
        popen_mock.assert_called_once()
        args, kwargs = popen_mock.call_args
        cmd = args[0]
        self.assertTrue(str(cmd[1]).endswith("bootstrap_remote_support.mjs"))
        self.assertIn("--auto-start", cmd)
        self.assertIn("--mode", cmd)
        self.assertIn("full", cmd)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        if sys.platform == "win32":
            self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
            self.assertFalse(kwargs["creationflags"] & subprocess.DETACHED_PROCESS)

    def test_launch_antigravity_tray_hidden_pyw(self) -> None:
        path = _ENGINE_ROOT / "tools" / "watcher" / "launch_antigravity_tray_hidden.pyw"
        mod = _load_pyw("launch_tray_pyw_test", path)
        with mock.patch.object(mod.subprocess, "Popen") as popen_mock:
            rc = mod.launch(["-DryRun"])
        self.assertEqual(rc, 0)
        popen_mock.assert_called_once()
        args, kwargs = popen_mock.call_args
        cmd = args[0]
        self.assertIn("-WindowStyle", cmd)
        self.assertIn("Hidden", cmd)
        self.assertTrue(any(str(a).endswith("start_antigravity_tray.ps1") for a in cmd))
        self.assertIn("-DryRun", cmd)
        if sys.platform == "win32":
            self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
            self.assertFalse(kwargs["creationflags"] & subprocess.DETACHED_PROCESS)

    def test_powershell_executes_with_launcher_creation_flags(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows-only PowerShell ConsoleHost regression test")
        path = _ENGINE_ROOT / "tools" / "watcher" / "launch_antigravity_tray_hidden.pyw"
        mod = _load_pyw("launch_tray_pyw_real_ps_test", path)
        proc = subprocess.Popen(
            [
                mod._resolve_powershell_exe(),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "exit 7",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=mod._creation_flags(),
        )
        self.assertEqual(proc.wait(timeout=15), 7)
    def test_send_to_chat_pyw(self) -> None:
        path = _ENGINE_ROOT / "ahk_suite" / "send_to_chat.pyw"
        mod = _load_pyw("send_to_chat_pyw_test", path)
        fake_inject = mock.Mock(return_value={"ok": True})
        fake_mod = types.ModuleType("tools.inject_chat_path")
        fake_mod.inject_paths = fake_inject
        with mock.patch.dict(sys.modules, {"tools.inject_chat_path": fake_mod}):
            rc0 = mod.run([])
            rc2 = mod.run([r"C:\tmp\a.docx", r"C:\tmp\b.pdf"])
        self.assertEqual(rc0, 0)
        self.assertEqual(rc2, 0)
        self.assertEqual(fake_inject.call_count, 2)
        self.assertEqual(fake_inject.call_args_list[0].kwargs["explorer_selection"], True)
        self.assertEqual(fake_inject.call_args_list[1].args[0], [r"C:\tmp\a.docx", r"C:\tmp\b.pdf"])
        self.assertEqual(fake_inject.call_args_list[1].kwargs["explorer_selection"], False)

    def test_invoke_win10_silent_pyw(self) -> None:
        path = _ENGINE_ROOT / "docx_preview_sidecar" / "win10_context_menu" / "invoke_win10_silent.pyw"
        mod = _load_pyw("invoke_win10_silent_pyw_test", path)
        with mock.patch.object(mod.subprocess, "Popen") as popen_mock:
            self.assertEqual(mod.run([]), 0)
            popen_mock.assert_not_called()
            self.assertEqual(mod.run([r"C:\tmp\test.docx"]), 0)
            popen_mock.assert_called_once()
            args, kwargs = popen_mock.call_args
            cmd = args[0]
            self.assertTrue(any(str(a).endswith("send_to_sidecar.ps1") for a in cmd))
            self.assertIn("-FilePath", cmd)
            self.assertIn(r"C:\tmp\test.docx", cmd)
            if sys.platform == "win32":
                self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
                self.assertFalse(kwargs["creationflags"] & subprocess.DETACHED_PROCESS)

    def test_migrate_vbs_launchers_dry_run(self) -> None:
        script = _ENGINE_ROOT / "tools" / "migrate_vbs_launchers.py"
        proc = subprocess.run(
            [sys.executable, str(script), "--dry-run", "--json"],
            cwd=str(_ENGINE_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])

    def test_migration_manifest_valid(self) -> None:
        manifest = _ENGINE_ROOT / "config" / "migrations" / "2026-12-19-migrate-vbs-launchers.json"
        self.assertTrue(manifest.is_file())
        data = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(data["kind"], "deterministic_script")
        self.assertTrue((_ENGINE_ROOT / data["script"]).is_file())


    def test_no_detached_powershell_spawn_in_mjs_launchers(self) -> None:
        targets = [
            _ENGINE_ROOT / "installer" / "bootstrap_remote_support.mjs",
            _ENGINE_ROOT / ".agents" / "plugins" / "remote-support" / "bin" / "maintainer_chat_window.mjs",
        ]
        for path in targets:
            text = path.read_text(encoding="utf-8")
            marker = "function applyWindowIdentity("
            idx = text.find(marker)
            self.assertNotEqual(idx, -1, f"applyWindowIdentity not found in {path}")
            block = "\n".join(
                line for line in text[idx : idx + 1200].splitlines()
                if not line.lstrip().startswith("//")
            )
            self.assertIn("detached: false", block, f"Expected detached: false in {path}")
            self.assertNotIn("detached: true", block, f"Unexpected detached: true in {path}")


if __name__ == "__main__":
    unittest.main()
