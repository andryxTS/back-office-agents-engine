#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit & integration tests for:
- tools/workspace_paths.py (telegram_users + notifiche getters & collect_resolved_paths)
- tools/user_repo_git.py (ensure_git_pull_once, reset_git_pull_session, selective commit_and_push_paths)
- tools/telegram_users_manager.py (init, add-user, match, bind-id, ban, unban, set-strict, git sync)
- tools/telegram_bridge.py (auth integration, strict_mode, banned drop, diagnostic, send fallback, wait pull-once)

100% isolated (temp dirs, local bare git repos, mocked Telegram HTTP). Zero network calls.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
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
import user_repo_git as urg  # noqa: E402
import workspace_paths as wp  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _init_bare_and_two_clones(base_dir: Path) -> tuple[Path, Path, Path]:
    """Create a bare git remote + local clone + peer clone with an initial commit on main/master."""
    bare = base_dir / "remote.git"
    bare.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--bare", str(bare)], capture_output=True, check=True)

    local_repo = base_dir / "user_local"
    subprocess.run(["git", "clone", str(bare), str(local_repo)], capture_output=True, check=True)
    _git(local_repo, "config", "user.name", "QA Tester")
    _git(local_repo, "config", "user.email", "qa@example.com")

    (local_repo / "config").mkdir(parents=True, exist_ok=True)
    (local_repo / "notifiche").mkdir(parents=True, exist_ok=True)
    (local_repo / "README.md").write_text("init\n", encoding="utf-8")
    (local_repo / "other_tracked.txt").write_text("base\n", encoding="utf-8")
    _git(local_repo, "add", ".")
    _git(local_repo, "commit", "-m", "initial commit")
    _git(local_repo, "push", "-u", "origin", "HEAD")

    # Configure bare HEAD to point to the pushed branch so subsequent clones work cleanly
    branch = _git(local_repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    _git(bare, "symbolic-ref", "HEAD", f"refs/heads/{branch}")

    peer_repo = base_dir / "user_peer"
    subprocess.run(["git", "clone", str(bare), str(peer_repo)], capture_output=True, check=True)
    _git(peer_repo, "config", "user.name", "Peer Agent")
    _git(peer_repo, "config", "user.email", "peer@example.com")
    return bare, local_repo, peer_repo


class TestWorkspacePathsNotificationsAndTelegram(unittest.TestCase):
    def test_getters_and_collect_resolved_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            engine = base / "back-office-agents-suite"
            user = base / "back-office-utente-qa"
            (engine / "Procedure" / "_sistema").mkdir(parents=True)
            (engine / "tools").mkdir(parents=True)
            (user / "config").mkdir(parents=True)
            (user / ".backoffice-user.json").write_text('{"profile":"qa"}', encoding="utf-8")

            self.assertEqual(
                wp.get_notifiche_dir(user_root=user, engine_root=engine),
                user.resolve() / "notifiche",
            )
            self.assertEqual(
                wp.get_telegram_users_json(user_root=user, engine_root=engine),
                user.resolve() / "config" / "telegram_users.json",
            )
            self.assertEqual(
                wp.get_notifica_locale_md(user_root=user, engine_root=engine),
                user.resolve() / "notifiche" / "notifica_bacheca_agente_locale.md",
            )
            self.assertEqual(
                wp.get_notifica_remoto_md(user_root=user, engine_root=engine),
                user.resolve() / "notifiche" / "notifica_bacheca_agente_remoto.md",
            )

            collected = wp.collect_resolved_paths(user_root=user, engine_root=engine)
            self.assertTrue(collected["is_external_user_repo"])
            self.assertEqual(collected["user_dirs"]["notifiche"], str(user.resolve() / "notifiche"))
            self.assertEqual(
                collected["user_files"]["telegram_users_json"],
                str(user.resolve() / "config" / "telegram_users.json"),
            )
            self.assertEqual(
                collected["user_files"]["notifica_locale_md"],
                str(user.resolve() / "notifiche" / "notifica_bacheca_agente_locale.md"),
            )
            self.assertEqual(
                collected["user_files"]["notifica_remoto_md"],
                str(user.resolve() / "notifiche" / "notifica_bacheca_agente_remoto.md"),
            )


class TestUserRepoGit(unittest.TestCase):
    def test_ensure_git_pull_once_session_force_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, local_repo, peer_repo = _init_bare_and_two_clones(base)
            state_dir = base / "state"
            sess = "qa-session-001"

            # Peer pushes a new commit
            (peer_repo / "from_peer.txt").write_text("v1\n", encoding="utf-8")
            _git(peer_repo, "add", "from_peer.txt")
            _git(peer_repo, "commit", "-m", "peer commit 1")
            _git(peer_repo, "push")

            # 1st pull executes and brings in from_peer.txt
            res1 = urg.ensure_git_pull_once(local_repo, state_dir=state_dir, session_id=sess)
            self.assertTrue(res1["ok"])
            self.assertTrue(res1["pulled"])
            self.assertFalse(res1["skipped"])
            self.assertEqual((local_repo / "from_peer.txt").read_text(encoding="utf-8"), "v1\n")

            # Peer pushes a 2nd commit
            (peer_repo / "from_peer.txt").write_text("v2\n", encoding="utf-8")
            _git(peer_repo, "add", "from_peer.txt")
            _git(peer_repo, "commit", "-m", "peer commit 2")
            _git(peer_repo, "push")

            # 2nd pull in the same session is skipped (in-process cache)
            res2 = urg.ensure_git_pull_once(local_repo, state_dir=state_dir, session_id=sess)
            self.assertTrue(res2["ok"])
            self.assertFalse(res2["pulled"])
            self.assertTrue(res2["skipped"])
            self.assertEqual(res2["reason"], "already_pulled_in_process")
            self.assertEqual((local_repo / "from_peer.txt").read_text(encoding="utf-8"), "v1\n")

            # Even if in-process memory is cleared, disk marker skips the pull
            with urg._LOCK:
                urg._PULLED_KEYS.clear()
            res2b = urg.ensure_git_pull_once(local_repo, state_dir=state_dir, session_id=sess)
            self.assertTrue(res2b["ok"])
            self.assertFalse(res2b["pulled"])
            self.assertTrue(res2b["skipped"])
            self.assertEqual(res2b["reason"], "already_pulled_in_session")

            # force=True re-executes pull and fetches v2
            res3 = urg.ensure_git_pull_once(local_repo, state_dir=state_dir, session_id=sess, force=True)
            self.assertTrue(res3["ok"])
            self.assertTrue(res3["pulled"])
            self.assertFalse(res3["skipped"])
            self.assertEqual((local_repo / "from_peer.txt").read_text(encoding="utf-8"), "v2\n")

            # Peer pushes a 3rd commit; reset_git_pull_session allows pulling again
            (peer_repo / "from_peer.txt").write_text("v3\n", encoding="utf-8")
            _git(peer_repo, "add", "from_peer.txt")
            _git(peer_repo, "commit", "-m", "peer commit 3")
            _git(peer_repo, "push")

            reset_res = urg.reset_git_pull_session(local_repo, state_dir=state_dir, session_id=sess)
            self.assertTrue(reset_res["ok"])
            self.assertTrue(reset_res["reset"])

            res4 = urg.ensure_git_pull_once(local_repo, state_dir=state_dir, session_id=sess)
            self.assertTrue(res4["ok"])
            self.assertTrue(res4["pulled"])
            self.assertEqual((local_repo / "from_peer.txt").read_text(encoding="utf-8"), "v3\n")

    def test_graceful_skip_no_git_repo_and_no_remote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state_dir = base / "state"

            plain_dir = base / "plain"
            plain_dir.mkdir(parents=True)
            res_plain = urg.ensure_git_pull_once(plain_dir, state_dir=state_dir, session_id="s1")
            self.assertTrue(res_plain["ok"])
            self.assertFalse(res_plain["pulled"])
            self.assertTrue(res_plain["skipped"])
            self.assertEqual(res_plain["reason"], "no_git_repo")

            no_remote_dir = base / "no_remote"
            no_remote_dir.mkdir(parents=True)
            subprocess.run(["git", "init", str(no_remote_dir)], capture_output=True, check=True)
            res_no_remote = urg.ensure_git_pull_once(no_remote_dir, state_dir=state_dir, session_id="s2")
            self.assertTrue(res_no_remote["ok"])
            self.assertFalse(res_no_remote["pulled"])
            self.assertTrue(res_no_remote["skipped"])
            self.assertEqual(res_no_remote["reason"], "no_remote")

    def test_commit_and_push_paths_selective_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, local_repo, peer_repo = _init_bare_and_two_clones(base)

            target = local_repo / "config" / "telegram_users.json"
            target.write_text('{"allowed": []}\n', encoding="utf-8")

            # Unrelated modified tracked file + untracked file must NOT be committed or pushed
            (local_repo / "other_tracked.txt").write_text("dirty local change\n", encoding="utf-8")
            (local_repo / "untracked_notes.txt").write_text("do not push me\n", encoding="utf-8")

            res = urg.commit_and_push_paths(
                local_repo,
                ["config/telegram_users.json"],
                "chore: update telegram_users.json",
                push=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["committed"])
            self.assertTrue(res["pushed"])

            # Working tree must still have the other files dirty/untracked
            status_out = _git(local_repo, "status", "--short").stdout
            self.assertIn("other_tracked.txt", status_out)
            self.assertIn("untracked_notes.txt", status_out)

            # Peer pull should receive ONLY config/telegram_users.json
            _git(peer_repo, "pull")
            self.assertTrue((peer_repo / "config" / "telegram_users.json").is_file())
            self.assertEqual((peer_repo / "other_tracked.txt").read_text(encoding="utf-8"), "base\n")
            self.assertFalse((peer_repo / "untracked_notes.txt").exists())

            # Calling again without changes returns no_changes
            res_noop = urg.commit_and_push_paths(
                local_repo,
                ["config/telegram_users.json"],
                "noop",
                push=True,
            )
            self.assertTrue(res_noop["ok"])
            self.assertFalse(res_noop["committed"])
            self.assertTrue(res_noop["skipped"])
            self.assertEqual(res_noop["reason"], "no_changes")


class TestTelegramUsersManager(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = tum.main([*argv, "--json"])
        return rc, json.loads(buf.getvalue())

    def test_normalization_match_bind_ban_unban_strict_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, local_repo, peer_repo = _init_bare_and_two_clones(base)
            state_dir = base / "state"
            users_file = local_repo / "config" / "telegram_users.json"

            # Add unrelated dirty file to verify selective git sync
            (local_repo / "other_tracked.txt").write_text("dirty\n", encoding="utf-8")
            (local_repo / "scratch_local.txt").write_text("temp\n", encoding="utf-8")

            # 1. init
            rc, out = self._run_cli([
                "init",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--strict", "false",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out["ok"])
            self.assertFalse(out["strict_mode"])
            self.assertTrue(users_file.is_file())
            self.assertTrue(out["git_commit"]["committed"])
            self.assertTrue(out["git_commit"]["pushed"])

            # 2. add-user (pending without ID, and one with ID)
            rc, out = self._run_cli([
                "add-user",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--nome", "Mario",
                "--cognome", "De  Rossi",
                "--numero", "+39 333-123 4567",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out["added"])
            self.assertEqual(out["pending_empty_id_count"], 1)

            rc, out = self._run_cli([
                "add-user",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--nome", "Andrea",
                "--cognome", "Sergon",
                "--numero", "0039 340 9988776",
                "--id", "111222333",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out["added"])

            # 3. match with messy casing/spaces and phone variants (+39 / 0039 / dashes / no prefix)
            for num_variant in ("3331234567", "0039 333.123.4567", "+39 (333) 123-4567"):
                rc, m_out = self._run_cli([
                    "match",
                    "--user-root", str(local_repo),
                    "--state-dir", str(state_dir),
                    "--nome", "  mArIo ",
                    "--cognome", " de   rossi ",
                    "--numero", num_variant,
                    "--only-empty-id",
                ])
                self.assertEqual(rc, 0)
                self.assertTrue(m_out["matched"], msg=f"Failed variant {num_variant}")
                self.assertEqual(m_out["count"], 1)

            # 4. bind-id error: missing user
            rc, err_out = self._run_cli([
                "bind-id",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--nome", "Nessuno",
                "--cognome", "Ignoto",
                "--numero", "3330000000",
                "--id", "555666",
            ])
            self.assertEqual(rc, 1)
            self.assertEqual(err_out["error"], "no_matching_pending_user")

            # 5. bind-id success with normalized name & phone
            rc, bind_out = self._run_cli([
                "bind-id",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--nome", "MARIO",
                "--cognome", "de rossi",
                "--numero", "333 1234567",
                "--id", "444555666",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(bind_out["bound"])
            self.assertEqual(bind_out["pending_empty_id_count"], 0)
            self.assertIn("444555666", bind_out["allowed_ids"])

            # 6. bind-id error: ambiguous matches (manually inject 2 pending duplicates)
            cfg = tum.load_users_config(users_file)
            cfg["allowed"].append({"nome": "Luca", "cognome": "Bianchi", "numero": "3471112233", "id": ""})
            cfg["allowed"].append({"nome": "luca", "cognome": "BIANCHI", "numero": "+39 347-1112233", "id": ""})
            tum.save_users_config(users_file, cfg)

            rc, amb_out = self._run_cli([
                "bind-id",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--no-git-pull",
                "--nome", "Luca",
                "--cognome", "Bianchi",
                "--numero", "00393471112233",
                "--id", "777888",
            ])
            self.assertEqual(rc, 1)
            self.assertEqual(amb_out["error"], "ambiguous_matches")
            self.assertEqual(amb_out["match_count"], 2)

            # 7. ban & unban
            rc, ban_out = self._run_cli([
                "ban",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--id", "444555666",
                "--username", "mrossi",
                "--reason", "spam",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(ban_out["unbound_from_allowed"], 1)
            self.assertIn("444555666", ban_out["banned_ids"])
            self.assertNotIn("444555666", ban_out["allowed_ids"])

            rc, unban_out = self._run_cli([
                "unban",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--id", "444555666",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(unban_out["removed"])
            self.assertNotIn("444555666", unban_out["banned_ids"])

            # 8. set-strict true -> false
            rc, strict_out = self._run_cli([
                "set-strict",
                "--user-root", str(local_repo),
                "--state-dir", str(state_dir),
                "--enabled", "true",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(strict_out["strict_mode"])

            # Verify selective git sync on bare remote left other files untouched
            _git(peer_repo, "pull")
            peer_cfg = tum.load_users_config(peer_repo / "config" / "telegram_users.json")
            self.assertIsNotNone(peer_cfg)
            self.assertTrue(peer_cfg["strict_mode"])
            self.assertEqual((peer_repo / "other_tracked.txt").read_text(encoding="utf-8"), "base\n")
            self.assertFalse((peer_repo / "scratch_local.txt").exists())


class TestTelegramBridgeAuthIntegration(unittest.TestCase):
    def _make_update(
        self,
        update_id: int,
        user_id: int,
        text: str,
        username: str = "user",
        first_name: str = "Nome",
        last_name: str = "Cognome",
        chat_id: int | None = None,
    ) -> dict:
        return {
            "update_id": update_id,
            "message": {
                "message_id": update_id * 10,
                "chat": {"id": chat_id if chat_id is not None else user_id},
                "from": {
                    "id": user_id,
                    "username": username,
                    "first_name": first_name,
                    "last_name": last_name,
                },
                "text": text,
            },
        }

    def _close_poller_logger(self, state_dir: Path) -> None:
        logger = logging.getLogger(f"telegram_poller.{state_dir}")
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass

    def test_1_authorized_user_passes_with_auth_authorized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)
            users_file = Path(tmp) / "telegram_users.json"
            cfg = {
                "schema_version": "1.0",
                "strict_mode": False,
                "allowed": [{"nome": "Andrea", "cognome": "Sergon", "numero": "3401234567", "id": "1001"}],
                "banned": [],
            }
            tum.save_users_config(users_file, cfg)

            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set())
            with mock.patch.object(tp, "extract_media_to_assets", return_value=[]):
                _, written = tp.process_updates_batch(
                    [self._make_update(10, 1001, "ciao bot", username="asergon")],
                    token="tok",
                    data_dir=data_dir,
                    offset_path=data_dir / ".offset.json",
                    users_mgr=users_mgr,
                    health=health,
                )

            self.assertEqual(written, 1)
            self.assertEqual(tb._read_json(data_dir / ".offset.json")["offset"], 11)

            # Verify disk waiter consumes it with auth + routing
            buf = io.StringIO()
            with (
                mock.patch("os._exit", side_effect=SystemExit(0)),
                redirect_stdout(buf),
            ):
                with self.assertRaises(SystemExit) as cm:
                    tb.main(["--state-dir", str(state_dir), "--data-dir", str(data_dir), "wait", "--max-wait", "5"])
                self.assertEqual(cm.exception.code, 0)

            evt = json.loads(buf.getvalue().strip())
            self.assertEqual(evt["event"], "telegram_message")
            self.assertEqual(evt["auth"]["status"], "authorized")
            self.assertEqual(evt["auth"]["user"]["nome"], "Andrea")

    def test_2_banned_user_dropped_silently_even_non_strict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)
            users_file = Path(tmp) / "telegram_users.json"
            cfg = {
                "schema_version": "1.0",
                "strict_mode": False,
                "allowed": [],
                "banned": [{"id": "666", "username": "spammer", "reason": "abuse"}],
            }
            tum.save_users_config(users_file, cfg)

            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set(), strict_cli=False)
            _, written = tp.process_updates_batch(
                [self._make_update(20, 666, "spam msg", username="spammer")],
                token="tok",
                data_dir=data_dir,
                offset_path=data_dir / ".offset.json",
                users_mgr=users_mgr,
                health=health,
            )

            self.assertEqual(written, 0)
            self.assertEqual(tb.drain_pending_events(data_dir), [])
            self.assertEqual(tb._read_json(data_dir / ".offset.json")["offset"], 21)

    def test_3_unknown_non_strict_with_pending_empty_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)
            users_file = Path(tmp) / "telegram_users.json"
            cfg = {
                "schema_version": "1.0",
                "strict_mode": False,
                "allowed": [
                    {"nome": "Mario", "cognome": "Rossi", "numero": "3331112233", "id": ""},
                    {"nome": "Luigi", "cognome": "Verdi", "numero": "3334445566", "id": ""},
                ],
                "banned": [],
            }
            tum.save_users_config(users_file, cfg)

            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set(), strict_cli=False)
            with mock.patch.object(tp, "extract_media_to_assets", return_value=[]):
                _, written = tp.process_updates_batch(
                    [self._make_update(30, 8888, "salve, sono Mario")],
                    token="tok",
                    data_dir=data_dir,
                    offset_path=data_dir / ".offset.json",
                    users_mgr=users_mgr,
                    health=health,
                )

            self.assertEqual(written, 1)
            evt = tb.drain_pending_events(data_dir)[0]
            self.assertEqual(evt["event"], "telegram_message")
            auth = evt["auth"]
            self.assertEqual(auth["status"], "unknown_unverified")
            self.assertFalse(auth["strict_mode"])
            self.assertEqual(auth["pending_empty_id_count"], 2)
            self.assertIn("ATTENZIONE", auth["warning"])
            self.assertIn("2 record con id vuoto", auth["pending_empty_id_hint"])
            self.assertIn("nome, cognome e numero", auth["pending_empty_id_hint"])

    def test_4_unknown_non_strict_with_zero_pending_empty_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            state_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)
            users_file = Path(tmp) / "telegram_users.json"
            cfg = {
                "schema_version": "1.0",
                "strict_mode": False,
                "allowed": [
                    {"nome": "Andrea", "cognome": "Sergon", "numero": "3401234567", "id": "1001"},
                ],
                "banned": [],
            }
            tum.save_users_config(users_file, cfg)

            health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
            users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set(), strict_cli=False)
            with mock.patch.object(tp, "extract_media_to_assets", return_value=[]):
                _, written = tp.process_updates_batch(
                    [self._make_update(40, 9999, "chi sei?")],
                    token="tok",
                    data_dir=data_dir,
                    offset_path=data_dir / ".offset.json",
                    users_mgr=users_mgr,
                    health=health,
                )

            self.assertEqual(written, 1)
            evt = tb.drain_pending_events(data_dir)[0]
            auth = evt["auth"]
            self.assertEqual(auth["status"], "unknown_unverified")
            self.assertEqual(auth["pending_empty_id_count"], 0)
            self.assertIn("Nessun record con id vuoto", auth["pending_empty_id_hint"])

    def test_5_unknown_strict_mode_json_and_cli_flag_dropped_silently(self) -> None:
        for case_name, json_strict, arg_strict in (
            ("json_strict", True, False),
            ("cli_strict_flag", False, True),
        ):
            with self.subTest(case=case_name), tempfile.TemporaryDirectory() as tmp:
                state_dir = Path(tmp) / "state"
                data_dir = Path(tmp) / "data"
                state_dir.mkdir(parents=True)
                data_dir.mkdir(parents=True)
                users_file = Path(tmp) / "telegram_users.json"
                cfg = {
                    "schema_version": "1.0",
                    "strict_mode": json_strict,
                    "allowed": [{"nome": "Mario", "cognome": "Rossi", "numero": "3331112233", "id": ""}],
                    "banned": [],
                }
                tum.save_users_config(users_file, cfg)

                health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
                users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set(), strict_cli=arg_strict)
                _, written = tp.process_updates_batch(
                    [self._make_update(50, 7777, "hello strict")],
                    token="tok",
                    data_dir=data_dir,
                    offset_path=data_dir / ".offset.json",
                    users_mgr=users_mgr,
                    health=health,
                )

                self.assertEqual(written, 0)
                self.assertEqual(tb.drain_pending_events(data_dir), [])
                self.assertEqual(tb._read_json(data_dir / ".offset.json")["offset"], 51)

    def test_6_diagnostic_mode_emits_telegram_diagnostic_for_all_statuses(self) -> None:
        cases = [
            (1001, "authorized", False),
            (666, "banned", False),
            (8888, "unknown_unverified", False),
            (8888, "unknown_strict_blocked", True),
        ]
        for uid, expected_status, strict_flag in cases:
            with self.subTest(uid=uid, expected_status=expected_status), tempfile.TemporaryDirectory() as tmp:
                state_dir = Path(tmp) / "state"
                data_dir = Path(tmp) / "data"
                state_dir.mkdir(parents=True)
                data_dir.mkdir(parents=True)
                users_file = Path(tmp) / "telegram_users.json"
                cfg = {
                    "schema_version": "1.0",
                    "strict_mode": strict_flag,
                    "allowed": [{"nome": "Andrea", "cognome": "Sergon", "numero": "340", "id": "1001"}],
                    "banned": [{"id": "666", "username": "bad", "reason": "test"}],
                }
                tum.save_users_config(users_file, cfg)

                health = tp.PollerHealthTracker(state_dir, initial_offset=None, token="tok")
                users_mgr = tp.DynamicUsersConfig(users_file, allowed_senders=set())
                _, written = tp.process_updates_batch(
                    [
                        self._make_update(
                            60,
                            uid,
                            "diag ping",
                            username="u_diag",
                            first_name="Pinco",
                            last_name="Pallino",
                        )
                    ],
                    token="tok",
                    data_dir=data_dir,
                    offset_path=data_dir / ".offset.json",
                    users_mgr=users_mgr,
                    health=health,
                    diagnostic=True,
                )

                self.assertEqual(written, 1)
                evt = tb.drain_pending_events(data_dir)[0]
                self.assertEqual(evt["event"], "telegram_diagnostic")
                self.assertEqual(evt["user_id"], str(uid))
                self.assertEqual(evt["chat_id"], str(uid))
                self.assertEqual(evt["username"], "u_diag")
                self.assertEqual(evt["first_name"], "Pinco")
                self.assertEqual(evt["last_name"], "Pallino")
                self.assertEqual(evt["text"], "diag ping")
                self.assertEqual(evt["auth_status"], expected_status)
                self.assertEqual(tb._read_json(data_dir / ".offset.json")["offset"], 61)

    def test_7_cmd_send_fallback_chat_id_from_telegram_users_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            data_dir = Path(tmp) / "data"
            users_file = Path(tmp) / "config" / "telegram_users.json"
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [
                        {"nome": "Pending", "cognome": "User", "numero": "333", "id": ""},
                        {"nome": "Andrea", "cognome": "Sergon", "numero": "340", "id": "321654987"},
                    ],
                    "banned": [],
                },
            )
            args = argparse.Namespace(
                state_dir=str(state_dir),
                data_dir=str(data_dir),
                chat_id=None,
                text="Messaggio test fallback",
                reply_to=None,
                users_file=str(users_file),
            )
            with (
                mock.patch.object(tb, "resolve_bot_token", return_value="fake-token"),
                mock.patch.object(tb, "resolve_allowed_senders", return_value=set()),
                mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {}}) as api_mock,
                redirect_stdout(io.StringIO()),
            ):
                rc = tb.cmd_send(args)

            self.assertEqual(rc, 0)
            self.assertEqual(api_mock.call_args[0][2]["chat_id"], "321654987")

    def test_8_poller_calls_ensure_git_pull_once_per_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _, local_repo, peer_repo = _init_bare_and_two_clones(base)
            state_dir = base / "state"
            data_dir = base / "data"
            users_file = local_repo / "config" / "telegram_users.json"
            tum.save_users_config(
                users_file,
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [{"nome": "Owner", "cognome": "Test", "numero": "340", "id": "1001"}],
                    "banned": [],
                },
            )
            _git(local_repo, "add", "config/telegram_users.json")
            _git(local_repo, "commit", "-m", "add initial users")
            _git(local_repo, "push")

            # Peer pushes an update to telegram_users.json
            _git(peer_repo, "pull")
            tum.save_users_config(
                peer_repo / "config" / "telegram_users.json",
                {
                    "schema_version": "1.0",
                    "strict_mode": False,
                    "allowed": [{"nome": "Owner", "cognome": "Test", "numero": "340", "id": "2002"}],
                    "banned": [],
                },
            )
            _git(peer_repo, "add", "config/telegram_users.json")
            _git(peer_repo, "commit", "-m", "peer updates allowed id to 2002")
            _git(peer_repo, "push")

            urg.reset_git_pull_session(local_repo, state_dir=state_dir)

            pull_results: list[dict] = []
            orig_pull = urg.ensure_git_pull_once

            def spy_pull(*args, **kwargs):
                res = orig_pull(*args, **kwargs)
                pull_results.append(res)
                return res

            resp1 = {"ok": True, "result": [self._make_update(101, 2002, "first msg")]}
            resp2 = {"ok": True, "result": [self._make_update(102, 2002, "second msg")]}

            try:
                for resp in (resp1, resp2):
                    args = argparse.Namespace(
                        state_dir=str(state_dir),
                        data_dir=str(data_dir),
                        poll_timeout=1,
                        health_interval=5.0,
                        users_file=str(users_file),
                        allowed_senders=None,
                        allow_all=False,
                        strict=False,
                        diagnostic=False,
                        no_git_pull=False,
                        force_git_pull=False,
                        force_unlock=True,
                        asset_ttl_hours=24.0,
                        once=True,
                    )
                    with (
                        mock.patch.object(tp, "resolve_bot_token", return_value="fake-token"),
                        mock.patch.object(tb, "telegram_api_call", return_value=resp),
                        mock.patch.object(tp, "extract_media_to_assets", return_value=[]),
                        mock.patch.object(urg, "ensure_git_pull_once", side_effect=spy_pull),
                    ):
                        rc = tp.run_poller(args)
                    self.assertEqual(rc, 0)

                    evts = tb.drain_pending_events(data_dir)
                    self.assertEqual(len(evts), 1)
                    self.assertEqual(evts[0]["event"], "telegram_message")
                    self.assertEqual(evts[0]["auth"]["status"], "authorized")
                    self.assertEqual(evts[0]["user_id"], "2002")

                self.assertEqual(len(pull_results), 2)
                self.assertTrue(pull_results[0]["pulled"])
                self.assertFalse(pull_results[0]["skipped"])
                self.assertFalse(pull_results[1]["pulled"])
                self.assertTrue(pull_results[1]["skipped"])
            finally:
                self._close_poller_logger(state_dir)


if __name__ == "__main__":
    unittest.main()
