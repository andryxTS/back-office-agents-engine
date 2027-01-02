#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test mirati per pulizia ambiente Electron/VS Code in reveal_file.py e mcp-server.mjs."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_REVEAL = REPO_ROOT / "tools" / "reveal_file.py"
PLUGIN_REVEAL = REPO_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin" / "reveal_file.py"
MCP_SERVER = REPO_ROOT / ".agents" / "plugins" / "backoffice-suite" / "bin" / "mcp-server.mjs"
SERVER_MJS = REPO_ROOT / "docx_preview_sidecar" / "server.mjs"


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestRevealFileOpenNative(unittest.TestCase):
    def test_node_syntax_checks(self) -> None:
        for script in (MCP_SERVER, SERVER_MJS):
            proc = subprocess.run(
                ["node", "--check", str(script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"node --check failed for {script}: {proc.stderr}")

    def test_sanitize_native_env_before_startfile_both_copies(self) -> None:
        for label, mod_path in (("tools", TOOLS_REVEAL), ("plugin", PLUGIN_REVEAL)):
            with self.subTest(copy=label):
                mod = load_module(mod_path, f"reveal_file_{label}")
                self.assertTrue(hasattr(mod, "sanitize_native_env"))

                observed: dict[str, str | None] = {}

                def fake_startfile(p: str) -> None:
                    observed["path"] = p
                    for key in (
                        "ELECTRON_RUN_AS_NODE",
                        "NODE_OPTIONS",
                        "VSCODE_IPC_HOOK",
                        "VSCODE_PID",
                        "KEEP_ME_TEST_VAR",
                    ):
                        observed[key] = os.environ.get(key)

                env_patch = {
                    "ELECTRON_RUN_AS_NODE": "1",
                    "NODE_OPTIONS": "--max-old-space-size=4096",
                    "VSCODE_IPC_HOOK": r"\\.\pipe\vscode-test",
                    "VSCODE_PID": "12345",
                    "KEEP_ME_TEST_VAR": "preserved",
                }
                with mock.patch.dict(os.environ, env_patch, clear=False):
                    with mock.patch.object(os, "startfile", side_effect=fake_startfile, create=True):
                        mod.open_native(r"C:\Temp\demo.md")

                self.assertIsNone(observed["ELECTRON_RUN_AS_NODE"])
                self.assertIsNone(observed["NODE_OPTIONS"])
                self.assertIsNone(observed["VSCODE_IPC_HOOK"])
                self.assertIsNone(observed["VSCODE_PID"])
                self.assertEqual(observed["KEEP_ME_TEST_VAR"], "preserved")

    def test_open_native_winerror_1155_returns_json_error(self) -> None:
        mod = load_module(PLUGIN_REVEAL, "reveal_file_err_test")
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "sample.unknownext"
            sample.write_text("data", encoding="utf-8")

            err = OSError("No application is associated")
            err.winerror = 1155  # type: ignore[attr-defined]

            with mock.patch.object(mod, "open_native", side_effect=err):
                with mock.patch("sys.argv", ["reveal_file.py", "open", str(sample)]):
                    from io import StringIO

                    buf = StringIO()
                    with mock.patch("sys.stdout", buf):
                        with self.assertRaises(SystemExit) as cm:
                            mod.main()
                    self.assertNotEqual(cm.exception.code, 0)
                    payload = json.loads(buf.getvalue().strip())
                    self.assertFalse(payload["ok"])
                    self.assertIn("Nessuna applicazione predefinita", payload["error"])

    def test_mcp_server_uses_clean_env_and_resolve_python_command(self) -> None:
        src = MCP_SERVER.read_text(encoding="utf-8")
        self.assertIn("function buildCleanExternalEnv(", src)
        self.assertIn("ELECTRON_RUN_AS_NODE", src)
        self.assertIn("const { bin, prefix } = resolvePythonCommand();", src)
        self.assertNotIn("execFile('python', [REVEAL_PY_PATH", src)
        self.assertIn("parsed.ok === false", src)


if __name__ == "__main__":
    unittest.main()
