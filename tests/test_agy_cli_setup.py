#!/usr/bin/env python3
"""Unit tests for `tools/agy_cli_setup.py` and `config/migrations/2026-12-30-01-install-agy-cli.json`."""

from __future__ import annotations

import json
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

import agy_cli_setup as acs  # noqa: E402


class TestAgyCliSetup(unittest.TestCase):
    def test_find_agy_binary_checks_standard_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "agy.exe"
            fake_exe.write_bytes(b"MZ")
            with (
                mock.patch.object(acs.shutil, "which", return_value=None),
                mock.patch.object(acs, "_candidate_paths", return_value=[fake_exe]),
            ):
                found = acs.find_agy_binary()
            self.assertEqual(found, str(fake_exe.resolve()))

    def test_get_agy_status_not_installed(self) -> None:
        with mock.patch.object(acs, "find_agy_binary", return_value=None):
            st = acs.get_agy_status()
        self.assertTrue(st["ok"])
        self.assertFalse(st["installed"])
        self.assertFalse(st["authenticated"])
        self.assertEqual(st["status"], "not_installed")

    def test_get_agy_status_authenticated_and_unauthenticated(self) -> None:
        p_ver = mock.Mock(returncode=0, stdout="1.6.6\n", stderr="")
        p_ok = mock.Mock(returncode=0, stdout="Signed in\n", stderr="")
        p_no = mock.Mock(returncode=1, stdout="You are currently not signed in.\n", stderr="")

        with (
            mock.patch.object(acs, "find_agy_binary", return_value=r"C:\fake\agy.exe"),
            mock.patch.object(acs.subprocess, "run", side_effect=[p_ver, p_ok]),
        ):
            st1 = acs.get_agy_status()
        self.assertTrue(st1["installed"])
        self.assertTrue(st1["authenticated"])
        self.assertEqual(st1["version"], "1.6.6")
        self.assertEqual(st1["status"], "authenticated")

        with (
            mock.patch.object(acs, "find_agy_binary", return_value=r"C:\fake\agy.exe"),
            mock.patch.object(acs.subprocess, "run", side_effect=[p_ver, p_no]),
        ):
            st2 = acs.get_agy_status()
        self.assertTrue(st2["installed"])
        self.assertFalse(st2["authenticated"])
        self.assertEqual(st2["status"], "not_authenticated")

    def test_install_agy_cli_already_installed_and_dry_run(self) -> None:
        with (
            mock.patch.object(acs, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(
                acs,
                "get_agy_status",
                return_value={
                    "ok": True,
                    "installed": True,
                    "authenticated": False,
                    "path": r"C:\fake\agy.exe",
                    "version": "1.6.6",
                    "status": "not_authenticated",
                },
            ),
        ):
            r_exist = acs.install_agy_cli()
        self.assertTrue(r_exist["ok"])
        self.assertEqual(r_exist["status"], "already_installed")

        with (
            mock.patch.object(acs, "_is_remote_linux_vm", return_value=False),
            mock.patch.object(
                acs,
                "get_agy_status",
                return_value={
                    "ok": True,
                    "installed": False,
                    "authenticated": False,
                    "path": None,
                    "version": "",
                    "status": "not_installed",
                },
            ),
        ):
            r_dry = acs.install_agy_cli(dry_run=True)
        self.assertTrue(r_dry["ok"])
        self.assertEqual(r_dry["status"], "dry_run")

    def test_migration_spec_valid_and_ordered_before_2h(self) -> None:
        mig_dir = _REPO_ROOT / "config" / "migrations"
        agy_mig = mig_dir / "2026-12-30-01-install-agy-cli.json"
        t2h_mig = mig_dir / "2026-12-30-migrate-telegram-2h-automations.json"
        self.assertTrue(agy_mig.is_file())
        self.assertTrue(t2h_mig.is_file())
        self.assertLess(agy_mig.name, t2h_mig.name)

        spec = json.loads(agy_mig.read_text(encoding="utf-8"))
        self.assertEqual(spec["kind"], "deterministic_script")
        self.assertEqual(spec["script"], "tools/agy_cli_setup.py")
        self.assertTrue((_REPO_ROOT / spec["script"]).is_file())


if __name__ == "__main__":
    unittest.main()
