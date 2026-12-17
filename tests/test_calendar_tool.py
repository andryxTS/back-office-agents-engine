#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari per calendar_tool.py (portabilita' %USERPROFILE% e CLI parser hints)."""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import calendar_tool  # noqa: E402


class TestCalendarToolCLI(unittest.TestCase):
    def test_portability_no_hardcoded_userprofile(self) -> None:
        source = (REPO_ROOT / "calendar_tool.py").read_text(encoding="utf-8")
        self.assertNotIn(r"Users\info", source)
        self.assertNotIn(r"Users\\info", source)
        self.assertNotIn("Users/info", source)
        self.assertIsNotNone(calendar_tool.__doc__)
        self.assertIn("%USERPROFILE%", calendar_tool.__doc__)

    def test_search_like_subcommands_emit_hint_and_exit_2(self) -> None:
        parser = calendar_tool.build_parser()
        for argv in (
            ["search", "Riunione"],
            ["search"],
            ["find", "appuntamento"],
            ["cerca", "rossi"],
        ):
            with self.subTest(argv=argv):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    with self.assertRaises(SystemExit) as ctx:
                        parser.parse_args(argv)
                self.assertEqual(ctx.exception.code, 2)
                err_text = err_buf.getvalue()
                self.assertIn("invalid choice", err_text)
                self.assertIn("Suggerimento:", err_text)
                self.assertIn("'list'", err_text)
                self.assertIn("gcalendar readonly search", err_text)

    def test_unrelated_invalid_subcommand_keeps_standard_error(self) -> None:
        parser = calendar_tool.build_parser()
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["nonexistent"])
        self.assertEqual(ctx.exception.code, 2)
        err_text = err_buf.getvalue()
        self.assertIn("invalid choice: 'nonexistent'", err_text)
        self.assertNotIn("Suggerimento:", err_text)

    def test_existing_subcommands_and_help_intact(self) -> None:
        parser = calendar_tool.build_parser()

        args_list = parser.parse_args(
            ["list", "--start", "2026-11-01T00:00:00Z", "--end", "2026-11-30T23:59:59Z", "--max", "15", "--json"]
        )
        self.assertEqual(args_list.command, "list")
        self.assertEqual(args_list.max, 15)
        self.assertTrue(args_list.json)

        args_today = parser.parse_args(["today", "--date", "2026-11-04", "--json"])
        self.assertEqual(args_today.command, "today")
        self.assertEqual(args_today.date, "2026-11-04")
        self.assertTrue(args_today.json)

        args_create = parser.parse_args(
            [
                "create",
                "--summary",
                "Riunione",
                "--start",
                "2026-11-04T15:00:00+01:00",
                "--end",
                "2026-11-04T16:00:00+01:00",
            ]
        )
        self.assertEqual(args_create.command, "create")
        self.assertEqual(args_create.summary, "Riunione")

        args_delete = parser.parse_args(["delete", "evt-123"])
        self.assertEqual(args_delete.command, "delete")
        self.assertEqual(args_delete.event_id, "evt-123")

        args_status = parser.parse_args(["status"])
        self.assertEqual(args_status.command, "status")

        for help_argv in (["--help"], ["list", "--help"]):
            with self.subTest(help_argv=help_argv):
                out_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf):
                    with self.assertRaises(SystemExit) as ctx:
                        parser.parse_args(help_argv)
                self.assertEqual(ctx.exception.code, 0)
                self.assertIn("usage:", out_buf.getvalue().lower())

    def test_cli_subprocess_search_returns_nonzero_and_hint(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "calendar_tool.py"), "search", "test"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid choice: 'search'", proc.stderr)
        self.assertIn("Suggerimento:", proc.stderr)
        self.assertIn("'list'", proc.stderr)


if __name__ == "__main__":
    unittest.main()
