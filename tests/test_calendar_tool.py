#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari per calendar_tool.py (portabilita' %USERPROFILE% e CLI parser hints)."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import calendar_tool  # noqa: E402


class TestCalendarToolCredentialsFallback(unittest.TestCase):
    def test_fallback_uses_gcli_access_token_when_token_files_absent(self) -> None:
        env = {"GCLI_ACCESS_TOKEN": "  ya29.test-gcli-bearer  ", "GOOGLE_OAUTH_ACCESS_TOKEN": ""}
        with (
            mock.patch.object(calendar_tool, "PLUGIN_TOKEN_FILE", str(REPO_ROOT / "__missing_plugin_token.json")),
            mock.patch.object(calendar_tool, "LOCAL_TOKEN_FILE", str(REPO_ROOT / "__missing_local_token.json")),
            mock.patch.dict(os.environ, env, clear=False),
        ):
            creds = calendar_tool.get_calendar_credentials()
            self.assertEqual(creds.token, "ya29.test-gcli-bearer")
            self.assertEqual(list(creds.scopes or []), calendar_tool.SCOPES)
            self.assertTrue(creds.valid)
            self.assertFalse(creds.expired)

    def test_fallback_uses_google_oauth_access_token_when_gcli_empty(self) -> None:
        env = {"GCLI_ACCESS_TOKEN": "   ", "GOOGLE_OAUTH_ACCESS_TOKEN": "ya29.test-oauth-bearer"}
        with (
            mock.patch.object(calendar_tool, "PLUGIN_TOKEN_FILE", str(REPO_ROOT / "__missing_plugin_token.json")),
            mock.patch.object(calendar_tool, "LOCAL_TOKEN_FILE", str(REPO_ROOT / "__missing_local_token.json")),
            mock.patch.dict(os.environ, env, clear=False),
        ):
            creds = calendar_tool.get_calendar_credentials()
            self.assertEqual(creds.token, "ya29.test-oauth-bearer")

    def test_raises_file_not_found_with_gcli_hint_when_no_files_or_env(self) -> None:
        with (
            mock.patch.object(calendar_tool, "PLUGIN_TOKEN_FILE", str(REPO_ROOT / "__missing_plugin_token.json")),
            mock.patch.object(calendar_tool, "LOCAL_TOKEN_FILE", str(REPO_ROOT / "__missing_local_token.json")),
            mock.patch.dict(os.environ, {"GCLI_ACCESS_TOKEN": "", "GOOGLE_OAUTH_ACCESS_TOKEN": ""}, clear=False),
        ):
            with self.assertRaises(FileNotFoundError) as ctx:
                calendar_tool.get_calendar_credentials()
            msg = str(ctx.exception)
            self.assertIn("GCLI_ACCESS_TOKEN", msg)
            self.assertIn("gcalendar readonly", msg)

    def test_docs_sidecar_health_reflects_gcli_access_token(self) -> None:
        if "docs_sidecar" in sys.modules:
            docs_sidecar = sys.modules["docs_sidecar"]
        else:
            with (
                mock.patch.dict(os.environ, {"BACKOFFICE_DEFAULT_GDOC_ID": ""}, clear=False),
                mock.patch("google.oauth2.credentials.Credentials.from_authorized_user_file", side_effect=OSError("offline test")),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                import docs_sidecar  # noqa: E402

        def _invoke_health(env_overrides: dict[str, str]) -> dict:
            captured: list[tuple[int, dict]] = []
            handler = docs_sidecar.SidecarHandler.__new__(docs_sidecar.SidecarHandler)
            handler.path = "/health"
            handler._send_json = lambda status, payload: captured.append((status, payload))  # type: ignore[method-assign]
            missing_path = REPO_ROOT / "__missing_calendar_token.json"
            with (
                mock.patch("docs_sidecar.os.path.exists", return_value=False),
                mock.patch("tools.workspace_paths.resolve_oauth_file", return_value=missing_path),
                mock.patch.dict(os.environ, env_overrides, clear=False),
            ):
                handler.do_GET()
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0][0], 200)
            return captured[0][1]

        res_with_env = _invoke_health({"GCLI_ACCESS_TOKEN": "ya29.sidecar-token", "GOOGLE_OAUTH_ACCESS_TOKEN": ""})
        self.assertTrue(res_with_env["calendar_enabled"])

        res_with_alt_env = _invoke_health({"GCLI_ACCESS_TOKEN": "  ", "GOOGLE_OAUTH_ACCESS_TOKEN": "ya29.oauth-token"})
        self.assertTrue(res_with_alt_env["calendar_enabled"])

        res_without_env = _invoke_health({"GCLI_ACCESS_TOKEN": "", "GOOGLE_OAUTH_ACCESS_TOKEN": ""})
        self.assertFalse(res_without_env["calendar_enabled"])


class TestCalendarToolCLI(unittest.TestCase):
    def test_portability_no_hardcoded_userprofile(self) -> None:
        source = (REPO_ROOT / "calendar_tool.py").read_text(encoding="utf-8")
        self.assertNotIn(r"Users\info", source)
        self.assertNotIn(r"Users\\info", source)
        self.assertNotIn("Users/info", source)
        self.assertIsNotNone(calendar_tool.__doc__)
        self.assertIn("%USERPROFILE%", calendar_tool.__doc__)

    def test_search_subcommand_parses_single_and_multiword_queries(self) -> None:
        parser = calendar_tool.build_parser()

        args_single = parser.parse_args(["search", "Riunione", "--json"])
        self.assertEqual(args_single.command, "search")
        self.assertEqual(args_single.query, ["Riunione"])
        self.assertTrue(args_single.json)
        self.assertEqual(args_single.max, 50)

        args_multi = parser.parse_args(
            ["search", "visita", "ginocchio", "--start", "2026-12-01T00:00:00Z", "--max", "10"]
        )
        self.assertEqual(args_multi.command, "search")
        self.assertEqual(args_multi.query, ["visita", "ginocchio"])
        self.assertEqual(args_multi.start, "2026-12-01T00:00:00Z")
        self.assertEqual(args_multi.max, 10)

    def test_search_events_passes_q_param_to_google_api(self) -> None:
        fake_execute = mock.Mock(
            return_value={
                "items": [
                    {
                        "id": "evt-42",
                        "summary": "Visita controllo ginocchio",
                        "start": {"dateTime": "2027-02-15T09:30:00+01:00"},
                        "end": {"dateTime": "2027-02-15T10:00:00+01:00"},
                        "status": "confirmed",
                    }
                ]
            }
        )
        fake_list = mock.Mock(return_value=mock.Mock(execute=fake_execute))
        fake_service = mock.Mock(events=mock.Mock(return_value=mock.Mock(list=fake_list)))

        with mock.patch.object(calendar_tool, "get_calendar_service", return_value=fake_service):
            results = calendar_tool.search_events("visita ginocchio", max_results=15)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], "evt-42")
        fake_list.assert_called_once_with(
            calendarId="primary",
            maxResults=15,
            singleEvents=True,
            q="visita ginocchio",
            orderBy="startTime",
        )

    def test_main_search_json_joins_multiword_query(self) -> None:
        out_buf = io.StringIO()
        with (
            mock.patch.object(
                calendar_tool,
                "search_events",
                return_value=[{"id": "evt-9", "summary": "Controllo", "start": "2027-02-15T09:30:00+01:00"}],
            ) as mock_search,
            contextlib.redirect_stdout(out_buf),
        ):
            calendar_tool.main(["search", "visita", "ginocchio", "--max", "5", "--json"])

        mock_search.assert_called_once_with(
            query="visita ginocchio",
            time_min=None,
            time_max=None,
            max_results=5,
        )
        self.assertIn('"evt-9"', out_buf.getvalue())

    def test_search_alias_subcommands_emit_hint_and_exit_2(self) -> None:
        parser = calendar_tool.build_parser()
        for argv in (
            ["find", "appuntamento"],
            ["query", "visita"],
            ["cerca", "rossi"],
            ["trova", "fattura"],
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
                self.assertIn("search", err_text)
                self.assertIn("'list'", err_text)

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

        for help_argv in (["--help"], ["list", "--help"], ["search", "--help"]):
            with self.subTest(help_argv=help_argv):
                out_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf):
                    with self.assertRaises(SystemExit) as ctx:
                        parser.parse_args(help_argv)
                self.assertEqual(ctx.exception.code, 0)
                self.assertIn("usage:", out_buf.getvalue().lower())

    def test_cli_subprocess_alias_returns_nonzero_and_hint(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "calendar_tool.py"), "find", "test"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid choice: 'find'", proc.stderr)
        self.assertIn("Suggerimento:", proc.stderr)
        self.assertIn("search", proc.stderr)


if __name__ == "__main__":
    unittest.main()
