#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari isolati per tools/user_git_autosync.py e tools/setup_backoffice_env.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
AUTOSYNC_PY = TOOLS_DIR / "user_git_autosync.py"
SETUP_PY = TOOLS_DIR / "setup_backoffice_env.py"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=True,
    )


class UserGitAutosyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bare_repo = self.root / "remote.git"
        self.user_repo = self.root / "back-office-utente-test"
        self.remote_clone = self.root / "remote_agent_clone"
        self.ssh_dir = self.root / "ssh_test"

        subprocess.run(["git", "init", "--bare", str(self.bare_repo)], capture_output=True, check=True)
        subprocess.run(["git", "clone", str(self.bare_repo), str(self.user_repo)], capture_output=True, check=True)
        _git(self.user_repo, "config", "user.name", "Test User")
        _git(self.user_repo, "config", "user.email", "test@example.com")

        # Commit iniziale per creare il branch remoto e tracking upstream
        (self.user_repo / "README.md").write_text("# User Repo\n", encoding="utf-8")
        _git(self.user_repo, "add", "README.md")
        _git(self.user_repo, "commit", "-m", "init")
        _git(self.user_repo, "push", "-u", "origin", "HEAD")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_py(self, script: Path, *args: str) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
        )
        data = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {}
        return proc.returncode, data

    def test_clean_dry_run_blocked_secrets_and_bidirectional_sync(self) -> None:
        # 1. Fast-path su repo pulito
        rc, res = self.run_py(AUTOSYNC_PY, "--user-root", str(self.user_repo), "--json")
        self.assertEqual(rc, 0, res)
        self.assertFalse(res["committed"])
        self.assertFalse(res["pushed"])

        # 2. File lecito + file proibiti + file > 1 MB
        (self.user_repo / "config").mkdir(parents=True, exist_ok=True)
        (self.user_repo / "config" / "profilo_azienda.json").write_text('{"nome":"Test"}\n', encoding="utf-8")
        (self.user_repo / "config" / "secrets.key").write_text("SECRET_KEY_VALUE\n", encoding="utf-8")
        (self.user_repo / ".env").write_text("TOKEN=abc\n", encoding="utf-8")
        (self.user_repo / "huge_dump.bin").write_bytes(b"A" * (1024 * 1024 + 1024))

        # Dry-run rileva i file bloccati senza committare
        rc, dry = self.run_py(
            AUTOSYNC_PY, "--user-root", str(self.user_repo), "--max-file-mb", "1", "--dry-run", "--json"
        )
        self.assertEqual(rc, 0, dry)
        self.assertEqual(dry["status"], "dry_run")
        self.assertFalse(dry["committed"])
        blocked_paths = {b["path"] for b in dry["blocked_files"]}
        self.assertIn("config/secrets.key", blocked_paths)
        self.assertIn(".env", blocked_paths)
        self.assertIn("huge_dump.bin", blocked_paths)

        # Sync reale: committa e pusha SOLO config/profilo_azienda.json
        rc, sync1 = self.run_py(
            AUTOSYNC_PY, "--user-root", str(self.user_repo), "--max-file-mb", "1", "--json"
        )
        self.assertEqual(rc, 0, sync1)
        self.assertTrue(sync1["committed"])
        self.assertTrue(sync1["pushed"])

        # Verifica su bare repo remoto che i file proibiti non siano mai arrivati
        subprocess.run(["git", "clone", str(self.bare_repo), str(self.remote_clone)], capture_output=True, check=True)
        _git(self.remote_clone, "config", "user.name", "Remote Agent")
        _git(self.remote_clone, "config", "user.email", "remote@example.com")
        self.assertTrue((self.remote_clone / "config" / "profilo_azienda.json").is_file())
        self.assertFalse((self.remote_clone / "config" / "secrets.key").exists())
        self.assertFalse((self.remote_clone / ".env").exists())
        self.assertFalse((self.remote_clone / "huge_dump.bin").exists())

        # 3. Modifica concorrente dall'agente remoto + modifica locale sul PC
        (self.remote_clone / "manutentore").mkdir(parents=True, exist_ok=True)
        (self.remote_clone / "manutentore" / "remoto.md").write_text("nota remota\n", encoding="utf-8")
        _git(self.remote_clone, "add", "manutentore/remoto.md")
        _git(self.remote_clone, "commit", "-m", "remote update")
        _git(self.remote_clone, "push")

        (self.user_repo / "config" / "locale.json").write_text('{"ok":true}\n', encoding="utf-8")
        rc, sync2 = self.run_py(
            AUTOSYNC_PY, "--user-root", str(self.user_repo), "--max-file-mb", "1", "--json"
        )
        self.assertEqual(rc, 0, sync2)
        self.assertTrue(sync2["committed"])
        self.assertTrue(sync2["pulled"])
        self.assertTrue(sync2["pushed"])
        self.assertTrue((self.user_repo / "manutentore" / "remoto.md").is_file())

        _git(self.remote_clone, "pull")
        self.assertTrue((self.remote_clone / "config" / "locale.json").is_file())

        # 4. Lock file attivo -> skipped_locked
        lock_file = self.user_repo / "runtime" / "user_git_autosync.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        lock_file.write_text("99999 locked\n", encoding="utf-8")
        rc, locked_res = self.run_py(AUTOSYNC_PY, "--user-root", str(self.user_repo), "--json")
        self.assertEqual(rc, 0, locked_res)
        self.assertEqual(locked_res["status"], "skipped_locked")
        lock_file.unlink(missing_ok=True)

    def test_setup_backoffice_env_commands(self) -> None:
        # 1. setup-ssh-key idempotente su --ssh-dir temporanea
        rc, ssh1 = self.run_py(
            SETUP_PY,
            "setup-ssh-key",
            "--slug", "mario_rossi",
            "--repo-ssh", "mariorossi/back-office-utente-mario",
            "--user-dir", str(self.user_repo),
            "--ssh-dir", str(self.ssh_dir),
            "--json",
        )
        self.assertEqual(rc, 0, ssh1)
        self.assertTrue(ssh1["generated"])
        self.assertTrue(ssh1["public_key"].startswith("ssh-ed25519 "))
        self.assertTrue(ssh1["remote_updated"])
        self.assertEqual(ssh1["remote_url"], "git@github-backoffice-mario_rossi:mariorossi/back-office-utente-mario.git")

        # Seconda chiamata senza --force riusa la chiave e mantiene blocco SSH unico
        rc, ssh2 = self.run_py(
            SETUP_PY,
            "setup-ssh-key",
            "--slug", "mario_rossi",
            "--repo-ssh", "mariorossi/back-office-utente-mario",
            "--user-dir", str(self.user_repo),
            "--ssh-dir", str(self.ssh_dir),
            "--json",
        )
        self.assertEqual(rc, 0, ssh2)
        self.assertFalse(ssh2["generated"])
        cfg_txt = (self.ssh_dir / "config").read_text(encoding="utf-8")
        self.assertEqual(cfg_txt.count("# BEGIN BACKOFFICE-AUTOSYNC mario_rossi"), 1)

        # 2. configure-paths --dry-run
        rc, cfg = self.run_py(SETUP_PY, "configure-paths", "--slug", "mario", "--dry-run", "--json")
        self.assertEqual(rc, 0, cfg)
        self.assertTrue(cfg["dry_run"])
        self.assertTrue(cfg["chrome_profile_dir"].endswith("ChromeBackOffice"))

        # 3. install-autosync --dry-run
        rc, ins = self.run_py(
            SETUP_PY, "install-autosync", "--user-dir", str(self.user_repo), "--interval-hours", "3", "--dry-run", "--json"
        )
        self.assertEqual(rc, 0, ins)
        self.assertTrue(ins["dry_run"])
        self.assertIn("New-TimeSpan -Hours 3", ins["powershell_script"])
        self.assertIn("-AtLogOn", ins["powershell_script"])

        # 4. status --json
        rc, st = self.run_py(SETUP_PY, "status", "--user-dir", str(self.user_repo), "--json")
        self.assertEqual(rc, 0, st)
        self.assertTrue(st["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
