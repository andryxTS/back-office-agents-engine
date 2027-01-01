#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari isolati per tools/engine_auto_update.py e comandi Engine in tools/setup_backoffice_env.py."""

from __future__ import annotations

import json
import os
import shutil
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

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
ENGINE_UPDATE_PY = TOOLS_DIR / "engine_auto_update.py"
SETUP_PY = TOOLS_DIR / "setup_backoffice_env.py"


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        check=True,
    )
    return (proc.stdout or "").strip()


class EngineAutoUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="test_engine_autoupdate_")
        self.root = Path(self.tmp.name)
        self.bare_repo = self.root / "engine_remote.git"
        self.maint_engine = self.root / "maintainer_engine"
        self.client_engine = self.root / "client_engine"
        self.client_user = self.root / "back-office-utente-client"
        self.ssh_dir = self.root / "ssh_isolated"
        self.mock_home = self.root / "mock_home"
        self.mock_home.mkdir(parents=True, exist_ok=True)

        # 1. Bare remote con branch main e release
        subprocess.run(["git", "init", "--bare", "-b", "main", str(self.bare_repo)], capture_output=True, check=True)

        # 2. Clone manutentore su main e seed iniziale con blueprint + SYS-005
        subprocess.run(["git", "clone", str(self.bare_repo), str(self.maint_engine)], capture_output=True, check=True)
        _git(self.maint_engine, "config", "user.name", "Maintainer")
        _git(self.maint_engine, "config", "user.email", "maint@example.com")

        shutil.copytree(REPO_ROOT / "Procedure" / "_blueprint", self.maint_engine / "Procedure" / "_blueprint")
        sys005_src = REPO_ROOT / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite"
        sys005_dst = self.maint_engine / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite"
        sys005_dst.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sys005_src / "config_update.json", sys005_dst / "config_update.json")
        shutil.copy2(sys005_src / "suite_updater.py", sys005_dst / "suite_updater.py")
        (self.maint_engine / "tools").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "tools" / "workspace_paths.py", self.maint_engine / "tools" / "workspace_paths.py")
        (self.maint_engine / "README.md").write_text("# Engine v1\n", encoding="utf-8")

        _git(self.maint_engine, "add", ".")
        _git(self.maint_engine, "commit", "-m", "init engine v1")
        _git(self.maint_engine, "push", "-u", "origin", "main")
        _git(self.maint_engine, "push", "origin", "HEAD:refs/heads/release")

        # 3. Clone cliente sul branch release
        subprocess.run(
            ["git", "clone", "-b", "release", str(self.bare_repo), str(self.client_engine)],
            capture_output=True,
            check=True,
        )
        _git(self.client_engine, "config", "user.name", "Client")
        _git(self.client_engine, "config", "user.email", "client@example.com")

        # 4. Repo utente cliente minimo
        (self.client_user / "config").mkdir(parents=True, exist_ok=True)
        (self.client_user / ".backoffice-user.json").write_text('{"profile": "client"}\n', encoding="utf-8")
        (self.client_user / "config" / "profilo_azienda.json").write_text('{"anagrafica": {}}\n', encoding="utf-8")
        (self.client_user / "AGENTS.md").write_text("# Client\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_local_machine(self, enabled: bool, branch: str = "release") -> None:
        cfg = {
            "schema_version": "1.0",
            "engine_auto_update": {
                "enabled": enabled,
                "branch": branch,
                "remote": "origin",
                "interval_hours": 24,
                "task_name": "AntigravityEngineAutoUpdate",
                "restart_services": False,
                "install_deps_on_change": False,
                "rebuild_computer_use_on_change": True,
                "notify_on_issues": True,
            },
        }
        (self.client_user / "config" / "local_machine.json").write_text(
            json.dumps(cfg, indent=2), encoding="utf-8"
        )

    def _run_py(
        self,
        script: Path,
        *args: str,
        env_overrides: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        env = os.environ.copy()
        env.pop("BACKOFFICE_USER_DIR", None)
        env.pop("BACKOFFICE_ENGINE_DIR", None)
        if env_overrides:
            env.update(env_overrides)
        proc = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=30,
        )
        data = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {}
        return proc.returncode, data

    def test_01_maintainer_triple_protection(self) -> None:
        # 1. Default (senza local_machine.json -> enabled=False) -> skipped_disabled
        rc, r1 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--json",
        )
        self.assertEqual(rc, 0, r1)
        self.assertEqual(r1["status"], "skipped_disabled")

        # 2. Sentinella .no-auto-update presente -> skipped_sentinel
        self._write_local_machine(enabled=True, branch="release")
        sentinel = self.client_engine / ".no-auto-update"
        sentinel.write_text("do not auto update\n", encoding="utf-8")
        rc, r2 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--json",
        )
        self.assertEqual(rc, 0, r2)
        self.assertEqual(r2["status"], "skipped_sentinel")
        sentinel.unlink()

        # 3. enabled=True ma branch attivo = main (atteso release) -> skipped_wrong_branch
        rc, r3 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.maint_engine),
            "--user-root", str(self.client_user),
            "--json",
        )
        self.assertEqual(rc, 0, r3)
        self.assertEqual(r3["status"], "skipped_wrong_branch")
        self.assertEqual(r3["active_branch"], "main")
        self.assertEqual(r3["expected_branch"], "release")

        # 4. enabled=True su release ma file tracciato modificato -> skipped_dirty_tree
        readme = self.client_engine / "README.md"
        orig_readme = readme.read_text(encoding="utf-8")
        readme.write_text("# Dirty local edit\n", encoding="utf-8")
        rc, r4 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--json",
        )
        self.assertEqual(rc, 0, r4)
        self.assertEqual(r4["status"], "skipped_dirty_tree")
        self.assertGreaterEqual(r4["dirty_tracked_count"], 1)
        readme.write_text(orig_readme, encoding="utf-8")

    def test_02_client_pull_throttle_force_and_lock(self) -> None:
        self._write_local_machine(enabled=True, branch="release")

        # Nuovo commit sul remote release
        (self.maint_engine / "NEW_FEATURE.txt").write_text("v2 release\n", encoding="utf-8")
        _git(self.maint_engine, "add", "NEW_FEATURE.txt")
        _git(self.maint_engine, "commit", "-m", "feat: new release feature")
        _git(self.maint_engine, "push", "origin", "HEAD:refs/heads/release")

        # 1. Primo run -> updated
        rc, r1 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--no-restart",
            "--json",
        )
        self.assertEqual(rc, 0, r1)
        self.assertEqual(r1["status"], "updated")
        self.assertNotEqual(r1["old_head"], r1["new_head"])
        self.assertIn("NEW_FEATURE.txt", r1["changed_files"])
        self.assertTrue((self.client_engine / "NEW_FEATURE.txt").is_file())
        self.assertTrue((self.client_user / "runtime" / "engine_auto_update_state.json").is_file())
        self.assertTrue((self.client_user / "runtime" / "engine_auto_update.log").is_file())

        # 2. Secondo run immediato entro 24h -> skipped_recent_check
        rc, r2 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--json",
        )
        self.assertEqual(rc, 0, r2)
        self.assertEqual(r2["status"], "skipped_recent_check")

        # 3. Run con --force quando già aggiornato -> up_to_date
        rc, r3 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--force",
            "--json",
        )
        self.assertEqual(rc, 0, r3)
        self.assertEqual(r3["status"], "up_to_date")

        # 4. Lock attivo -> skipped_locked
        lock_file = self.client_user / "runtime" / "engine_auto_update.lock"
        lock_file.write_text("99999 locked\n", encoding="utf-8")
        rc, r4 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--force",
            "--json",
        )
        self.assertEqual(rc, 0, r4)
        self.assertEqual(r4["status"], "skipped_locked")
        lock_file.unlink(missing_ok=True)

    def test_03_post_pull_computer_use_hook_readonly_audit_and_non_ff(self) -> None:
        self._write_local_machine(enabled=True, branch="release")

        # Prepara procedura utente disallineata (NON deve essere modificata dall'audit read-only!)
        proc_dir = self.client_user / "procedure" / "PROC-901-demo-disallineata"
        proc_dir.mkdir(parents=True, exist_ok=True)
        orig_proc_md = (
            "# Demo Disallineata\n\n> Percorso: `Procedure/demo-disallineata/PROCEDURA.md`\n\n"
            "## 1. Trigger\nTest.\n"
        )
        (proc_dir / "PROCEDURA.md").write_text(orig_proc_md, encoding="utf-8")
        (proc_dir / "cfg.json").write_text("{}", encoding="utf-8")
        (proc_dir / "run.py").write_text("print('hi')\n", encoding="utf-8")

        # Aggiungi plugin computer-use mock sul remote release
        plugin_dir = self.maint_engine / ".agents" / "plugins" / "computer-use"
        (plugin_dir / "bin" / "prebuilt").mkdir(parents=True, exist_ok=True)
        (plugin_dir / "bin" / "prebuilt" / "ComputerUseWorker.exe").write_bytes(b"MZ_MOCK")
        (plugin_dir / "plugin.json").write_text('{"name": "computer-use"}\n', encoding="utf-8")
        (plugin_dir / "build.ps1").write_text("Write-Output 'Mock build OK'; exit 0\n", encoding="utf-8")
        _git(self.maint_engine, "add", ".agents/plugins/computer-use")
        _git(self.maint_engine, "commit", "-m", "feat(computer-use): mock plugin update")
        _git(self.maint_engine, "push", "origin", "HEAD:refs/heads/release")

        # Home isolata per sync ~/.gemini/config/plugins/computer-use
        (self.mock_home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
        home_env = {"USERPROFILE": str(self.mock_home), "HOME": str(self.mock_home)}

        rc, res = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--force",
            "--no-restart",
            "--json",
            env_overrides=home_env,
        )
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["status"], "updated")
        self.assertIsNotNone(res["computer_use_build"])
        self.assertEqual(res["computer_use_build"]["status"], "BUILT_OK")
        self.assertTrue(res["computer_use_build"]["global_plugin_synced"])
        self.assertTrue((self.mock_home / ".gemini" / "config" / "plugins" / "computer-use" / "plugin.json").is_file())

        # Audit read-only: rileva disallineamenti, NON altera PROCEDURA.md, ma scrive notifica in bacheca locale
        self.assertIsNotNone(res["blueprint_audit_readonly"])
        self.assertFalse(res["blueprint_audit_readonly"]["all_compliant"])
        self.assertEqual((proc_dir / "PROCEDURA.md").read_text(encoding="utf-8"), orig_proc_md)
        self.assertTrue(res["notified"])
        notifica_md = self.client_user / "notifiche" / "notifica_bacheca_agente_locale.md"
        self.assertTrue(notifica_md.is_file())
        self.assertIn("Audit Blueprint SYS-005", notifica_md.read_text(encoding="utf-8"))

        # Test divergenza non-fast-forward su release -> pull_failed_not_ff + notifica
        (self.client_engine / "LOCAL_DIVERGE.txt").write_text("local commit\n", encoding="utf-8")
        _git(self.client_engine, "add", "LOCAL_DIVERGE.txt")
        _git(self.client_engine, "commit", "-m", "local divergent commit")

        (self.maint_engine / "UPSTREAM_DIVERGE.txt").write_text("upstream commit\n", encoding="utf-8")
        _git(self.maint_engine, "add", "UPSTREAM_DIVERGE.txt")
        _git(self.maint_engine, "commit", "-m", "upstream divergent commit")
        _git(self.maint_engine, "push", "origin", "HEAD:refs/heads/release")

        rc_nf, res_nf = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--force",
            "--no-restart",
            "--json",
        )
        self.assertEqual(rc_nf, 1, res_nf)
        self.assertEqual(res_nf["status"], "pull_failed_not_ff")
        self.assertTrue(res_nf["notified"])
        self.assertIn("git pull --ff-only", notifica_md.read_text(encoding="utf-8"))

    def test_04_setup_backoffice_env_engine_provisioning(self) -> None:
        # 1. setup-engine-ssh-key idempotente su ssh_dir isolata
        rc1, s1 = self._run_py(
            SETUP_PY,
            "setup-engine-ssh-key",
            "--repo-ssh", "andryxTS/back-office-agents-suite",
            "--engine-dir", str(self.client_engine),
            "--ssh-dir", str(self.ssh_dir),
            "--label", "PC-Cliente-Test",
            "--json",
        )
        self.assertEqual(rc1, 0, s1)
        self.assertTrue(s1["generated"])
        self.assertTrue(s1["read_only"])
        self.assertTrue(s1["public_key"].startswith("ssh-ed25519 "))
        self.assertEqual(s1["ssh_host_alias"], "github-backoffice-engine")
        self.assertEqual(s1["remote_url"], "git@github-backoffice-engine:andryxTS/back-office-agents-suite.git")
        self.assertTrue(s1["remote_updated"])

        # Seconda chiamata riusa chiave e mantiene un solo blocco in ssh config
        rc2, s2 = self._run_py(
            SETUP_PY,
            "setup-engine-ssh-key",
            "--repo-ssh", "andryxTS/back-office-agents-suite",
            "--engine-dir", str(self.client_engine),
            "--ssh-dir", str(self.ssh_dir),
            "--json",
        )
        self.assertEqual(rc2, 0, s2)
        self.assertFalse(s2["generated"])
        cfg_txt = (self.ssh_dir / "config").read_text(encoding="utf-8")
        self.assertEqual(cfg_txt.count("# BEGIN BACKOFFICE-ENGINE-UPDATE"), 1)

        # 2. install-engine-autoupdate --dry-run su main SENZA --switch-to-release -> rifiutato (exit 1)
        rc_bad, bad = self._run_py(
            SETUP_PY,
            "install-engine-autoupdate",
            "--engine-dir", str(self.maint_engine),
            "--user-dir", str(self.client_user),
            "--dry-run",
            "--json",
        )
        self.assertEqual(rc_bad, 1, bad)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["active_branch"], "main")

        # 3. install-engine-autoupdate --dry-run su release -> OK con script PowerShell valido
        rc_ok, ok_res = self._run_py(
            SETUP_PY,
            "install-engine-autoupdate",
            "--engine-dir", str(self.client_engine),
            "--user-dir", str(self.client_user),
            "--dry-run",
            "--json",
        )
        self.assertEqual(rc_ok, 0, ok_res)
        self.assertTrue(ok_res["dry_run"])
        self.assertIn("AntigravityEngineAutoUpdate", ok_res["powershell_script"])
        self.assertIn("New-TimeSpan -Hours 24", ok_res["powershell_script"])
        self.assertIn("-AtLogOn", ok_res["powershell_script"])

    def test_05_maintainer_publish_without_checkout(self) -> None:
        # Commit su main e push su origin/main
        (self.maint_engine / "MAIN_ONLY.txt").write_text("from main\n", encoding="utf-8")
        _git(self.maint_engine, "add", "MAIN_ONLY.txt")
        _git(self.maint_engine, "commit", "-m", "feat: ready for release")
        _git(self.maint_engine, "push", "origin", "main")

        # Sporca il working tree locale (file tracciato modificato)
        readme = self.maint_engine / "README.md"
        readme.write_text("# Uncommitted WIP on main\n", encoding="utf-8")

        # 1. Senza --from-origin-main -> rifiutato (exit 1)
        rc_dirty, dirty_res = self._run_py(
            ENGINE_UPDATE_PY,
            "publish",
            "--engine-root", str(self.maint_engine),
            "--json",
        )
        self.assertEqual(rc_dirty, 1, dirty_res)
        self.assertFalse(dirty_res["ok"])

        # 2. Con --from-origin-main -> pubblica origin/main su origin/release senza toccare branch né file sporco!
        rc_pub1, pub1 = self._run_py(
            ENGINE_UPDATE_PY,
            "publish",
            "--engine-root", str(self.maint_engine),
            "--from-origin-main",
            "--json",
        )
        self.assertEqual(rc_pub1, 0, pub1)
        self.assertTrue(pub1["ok"])
        self.assertEqual(_git(self.maint_engine, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(readme.read_text(encoding="utf-8"), "# Uncommitted WIP on main\n")

        # Verifica che client su release riceva MAIN_ONLY.txt
        _git(self.client_engine, "pull", "--ff-only", "origin", "release")
        self.assertTrue((self.client_engine / "MAIN_ONLY.txt").is_file())

        # 3. Committa README.md (working tree pulito) -> publish con --tag v1.0.0
        _git(self.maint_engine, "add", "README.md")
        _git(self.maint_engine, "commit", "-m", "docs: update readme for v1.0.0")
        _git(self.maint_engine, "push", "origin", "main")

        rc_pub2, pub2 = self._run_py(
            ENGINE_UPDATE_PY,
            "publish",
            "--engine-root", str(self.maint_engine),
            "--tag", "v1.0.0",
            "--json",
        )
        self.assertEqual(rc_pub2, 0, pub2)
        self.assertTrue(pub2["ok"])
        self.assertTrue(pub2["tag_pushed"])
        self.assertEqual(_git(self.maint_engine, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        tags = _git(self.bare_repo, "tag", "-l")
        self.assertIn("v1.0.0", tags)

    def test_06_engine_immutability_external_paths(self) -> None:
        # 1. resolve_oauth_file punta SEMPRE fuori dall'Engine (BACKOFFICE_OAUTH_DIR),
        #    senza alcun fallback su <ENGINE_ROOT> anche se vi esiste un file fittizio.
        oauth_dir = self.root / "oauth_external"
        eng_iso = self.root / "engine_iso"
        usr_iso = self.root / "user_iso"
        (eng_iso / "tools").mkdir(parents=True, exist_ok=True)
        (usr_iso / "config").mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["BACKOFFICE_OAUTH_DIR"] = str(oauth_dir)
        env["BACKOFFICE_USER_DIR"] = str(usr_iso)
        env["BACKOFFICE_ENGINE_DIR"] = str(eng_iso)

        code = (
            "import json, sys; sys.path.insert(0, %r); "
            "from pathlib import Path; "
            "from tools.workspace_paths import resolve_oauth_file; "
            "from tools.telegram_inbox import save_token_to_env, get_telegram_token; "
            "p_new = resolve_oauth_file('gmail_token.json', engine_root=%r, user_root=%r, for_write=True); "
            "leg = Path(%r) / 'token.json'; leg.write_text('{}', encoding='utf-8'); "
            "p_read = resolve_oauth_file('token.json', engine_root=%r, user_root=%r, for_write=False); "
            "p_write = resolve_oauth_file('token.json', engine_root=%r, user_root=%r, for_write=True); "
            "env_saved = save_token_to_env('12345:TEST_TOKEN'); "
            "tok_read = get_telegram_token(); "
            "print(json.dumps({'p_new': str(p_new), 'p_read': str(p_read), 'p_write': str(p_write), 'env_saved': str(env_saved), 'tok_read': tok_read}))"
        ) % (str(REPO_ROOT), str(eng_iso), str(usr_iso), str(eng_iso), str(eng_iso), str(usr_iso), str(eng_iso), str(usr_iso))
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
            check=True,
        )
        out = json.loads(proc.stdout.strip())
        self.assertTrue(Path(out["p_new"]).resolve().is_relative_to(oauth_dir.resolve()), out)
        self.assertTrue(Path(out["p_read"]).resolve().is_relative_to(oauth_dir.resolve()), out)
        self.assertTrue(Path(out["p_write"]).resolve().is_relative_to(oauth_dir.resolve()), out)
        self.assertEqual(Path(out["env_saved"]).resolve(), (usr_iso / "config" / ".env").resolve(), out)
        self.assertFalse((eng_iso / ".env").exists())
        self.assertEqual(out["tok_read"], "12345:TEST_TOKEN")

        # 2. pdf_vision_prep non usa più Path("scratch") / "vision_pages" come default
        pdf_prep_txt = (TOOLS_DIR / "pdf_vision_prep.py").read_text(encoding="utf-8")
        self.assertIn('Path(tempfile.gettempdir()) / "backoffice_vision_pages"', pdf_prep_txt)
        self.assertNotIn('Path("scratch") / "vision_pages"', pdf_prep_txt)

    def test_07_auto_reset_dirty_prebuilt_binary(self) -> None:
        self._write_local_machine(enabled=True, branch="release")

        # Aggiungi binario prebuilt tracciato sul remote release e sincronizza client
        prebuilt = self.maint_engine / ".agents" / "plugins" / "computer-use" / "bin" / "prebuilt" / "ComputerUseWorker.exe"
        prebuilt.parent.mkdir(parents=True, exist_ok=True)
        prebuilt.write_bytes(b"MZ_ORIGINAL")
        _git(self.maint_engine, "add", ".agents/plugins/computer-use/bin/prebuilt/ComputerUseWorker.exe")
        _git(self.maint_engine, "commit", "-m", "chore: add mock prebuilt worker")
        _git(self.maint_engine, "push", "origin", "HEAD:refs/heads/release")
        _git(self.client_engine, "pull", "--ff-only", "origin", "release")

        # 1. Sporca SOLO ComputerUseWorker.exe sul client -> auto-reset e pull regolare (up_to_date)
        client_prebuilt = self.client_engine / ".agents" / "plugins" / "computer-use" / "bin" / "prebuilt" / "ComputerUseWorker.exe"
        client_prebuilt.write_bytes(b"MZ_LOCAL_REBUILD")

        rc1, r1 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--force",
            "--no-restart",
            "--json",
        )
        self.assertEqual(rc1, 0, r1)
        self.assertEqual(r1["status"], "up_to_date")
        self.assertEqual(client_prebuilt.read_bytes(), b"MZ_ORIGINAL")

        # 2. Sporca anche un altro file tracciato (README.md) -> resta protetto da skipped_dirty_tree
        (self.client_engine / "README.md").write_text("# Dirty user edit\n", encoding="utf-8")
        rc2, r2 = self._run_py(
            ENGINE_UPDATE_PY,
            "run",
            "--engine-root", str(self.client_engine),
            "--user-root", str(self.client_user),
            "--force",
            "--no-restart",
            "--json",
        )
        self.assertEqual(rc2, 0, r2)
        self.assertEqual(r2["status"], "skipped_dirty_tree")

    def test_08_public_mirror_filtered_publish(self) -> None:
        bare_mirror = self.root / "public_mirror.git"
        subprocess.run(["git", "init", "--bare", "-b", "release", str(bare_mirror)], capture_output=True, check=True)

        # Aggiungi file esclusi + config_sync.json con Drive IDs su main
        (self.maint_engine / "Business_Plan_Agevolatore.md").write_text("# Secret BP\n", encoding="utf-8")
        (self.maint_engine / "Dimensionamento_Quote_e_Costi_PMI.md").write_text("# Secret Pricing\n", encoding="utf-8")
        (self.maint_engine / "Manutentore").mkdir(parents=True, exist_ok=True)
        (self.maint_engine / "Manutentore" / "INDICE.md").write_text("# Secret Maint\n", encoding="utf-8")
        (self.maint_engine / ".agents" / "plugins" / "remote-support").mkdir(parents=True, exist_ok=True)
        (self.maint_engine / ".agents" / "plugins" / "remote-support" / "plugin.json").write_text("{}", encoding="utf-8")
        (self.maint_engine / "_legacy_archive").mkdir(parents=True, exist_ok=True)
        (self.maint_engine / "_legacy_archive" / "old.txt").write_text("old", encoding="utf-8")
        (self.maint_engine / "remote_config").mkdir(parents=True, exist_ok=True)
        (self.maint_engine / "remote_config" / "AGENTS_REMOTE_GLOBAL.md").write_text("# Secret Global\n", encoding="utf-8")
        sys002 = self.maint_engine / "Procedure" / "_sistema" / "SYS-002-sincronizzazione-regole-globali"
        sys002.mkdir(parents=True, exist_ok=True)
        (sys002 / "config_sync.json").write_text(
            json.dumps({"drive_folders": {"live_config_id": "SECRET_ID_1", "backup_suite_id": "SECRET_ID_2"}}),
            encoding="utf-8",
        )
        _git(self.maint_engine, "add", "-A")
        _git(self.maint_engine, "commit", "-m", "feat: add sensitive files for mirror filter test")
        _git(self.maint_engine, "push", "origin", "main")

        # 1. Dry-run public mirror
        rc_dry, dry_res = self._run_py(
            ENGINE_UPDATE_PY,
            "publish",
            "--engine-root", str(self.maint_engine),
            "--public-mirror-url", str(bare_mirror),
            "--dry-run",
            "--json",
        )
        self.assertEqual(rc_dry, 0, dry_res)
        self.assertTrue(dry_res["ok"])
        self.assertTrue(dry_res["public_mirror"]["dry_run"])
        self.assertEqual(len(dry_res["public_mirror"]["removed_paths"]), 6)

        # 2. Live public mirror publish
        rc_pub, pub_res = self._run_py(
            ENGINE_UPDATE_PY,
            "publish",
            "--engine-root", str(self.maint_engine),
            "--public-mirror-url", str(bare_mirror),
            "--json",
        )
        self.assertEqual(rc_pub, 0, pub_res)
        self.assertTrue(pub_res["ok"])
        self.assertEqual(pub_res["public_mirror"]["status"], "updated")

        # 3. Clone del mirror pubblico e verifica contenuto + storia pulita
        mirror_clone = self.root / "mirror_clone"
        subprocess.run(
            ["git", "clone", "-b", "release", str(bare_mirror), str(mirror_clone)],
            capture_output=True,
            check=True,
        )
        self.assertEqual(_git(mirror_clone, "rev-list", "--count", "HEAD"), "1")
        self.assertTrue((mirror_clone / "LICENSE").is_file())
        self.assertIn("ALL RIGHTS RESERVED", (mirror_clone / "LICENSE").read_text(encoding="utf-8"))
        for excluded in (
            "Business_Plan_Agevolatore.md",
            "Dimensionamento_Quote_e_Costi_PMI.md",
            "Manutentore",
            ".agents/plugins/remote-support",
            "_legacy_archive",
            "remote_config",
        ):
            self.assertFalse((mirror_clone / excluded).exists(), f"Excluded path leaked: {excluded}")
        cfg_out = json.loads(
            (mirror_clone / "Procedure" / "_sistema" / "SYS-002-sincronizzazione-regole-globali" / "config_sync.json").read_text(encoding="utf-8")
        )
        self.assertEqual(cfg_out["drive_folders"]["live_config_id"], "")
        self.assertEqual(cfg_out["drive_folders"]["backup_suite_id"], "")

        # 4. Secondo run identico -> up_to_date
        rc_pub2, pub_res2 = self._run_py(
            ENGINE_UPDATE_PY,
            "publish",
            "--engine-root", str(self.maint_engine),
            "--public-mirror-url", str(bare_mirror),
            "--json",
        )
        self.assertEqual(rc_pub2, 0, pub_res2)
        self.assertEqual(pub_res2["public_mirror"]["status"], "up_to_date")

    def test_09_workspace_paths_cross_owner_cousins(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test_cousins_") as td:
            agy_root = Path(td) / "antigravity"
            eng_dir = agy_root / "andryxTS" / "back-office-agents-engine"
            usr_dir = agy_root / "elisa" / "back-office-utente-elisa"
            (eng_dir / "tools").mkdir(parents=True, exist_ok=True)
            (eng_dir / "Procedure" / "_sistema").mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / "tools" / "workspace_paths.py", eng_dir / "tools" / "workspace_paths.py")
            (usr_dir / "procedure").mkdir(parents=True, exist_ok=True)
            (usr_dir / ".backoffice-user.json").write_text('{"profile": "elisa"}\n', encoding="utf-8")

            env = os.environ.copy()
            env.pop("BACKOFFICE_USER_DIR", None)
            env.pop("BACKOFFICE_ENGINE_DIR", None)
            env["BACKOFFICE_SCAN_COUSINS"] = "1"
            code = (
                "import json, sys; sys.path.insert(0, %r); "
                "from tools.workspace_paths import get_user_root, resolve_engine_root_from_script; "
                "u = get_user_root(engine_root=%r); "
                "e = resolve_engine_root_from_script(%r); "
                "print(json.dumps({'u': str(u), 'e': str(e)}))"
            ) % (str(eng_dir), str(eng_dir), str(usr_dir / "procedure" / "run.py"))
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=20,
                check=True,
            )
            out = json.loads(proc.stdout.strip())
            self.assertEqual(Path(out["u"]).resolve(), usr_dir.resolve())
            self.assertEqual(Path(out["e"]).resolve(), eng_dir.resolve())

    def test_10_public_snapshot_writes_release_meta_with_source_main_commit(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("engine_auto_update_mod", str(ENGINE_UPDATE_PY))
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        head_sha = _git(self.maint_engine, "rev-parse", "HEAD")
        with tempfile.TemporaryDirectory(prefix="test_pub_meta_") as td:
            dest = Path(td) / "snap"
            stats = mod._build_filtered_public_snapshot(self.maint_engine, head_sha, dest)
            self.assertTrue(stats.get("release_meta_written"))
            meta_file = dest / mod.RELEASE_META_FILENAME
            self.assertTrue(meta_file.is_file())
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            self.assertEqual(meta.get("source_main_commit"), head_sha)
            self.assertTrue(bool(meta.get("published_at")))

    def test_11_post_pull_delegation_plugin_error_and_word_server_health(self) -> None:
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("engine_auto_update_mod11", str(ENGINE_UPDATE_PY))
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        # 1. sync_backoffice_suite_plugin failure/warning must be recorded in issue_notes
        fake_su = mock.Mock()
        fake_su.sync_backoffice_suite_plugin.return_value = {
            "status": "WARN_SYNC_FAILED",
            "warning": "permesso negato su settings_bridge.py",
        }
        fake_su.load_updater_config.return_value = {}
        fake_su.load_blueprint_manifest.return_value = {}
        fake_su.run_audit_all.return_value = {
            "all_compliant": True,
            "procedures_count": 0,
            "total_auto_fixable": 0,
            "total_manual": 0,
        }
        with (
            mock.patch.object(mod, "_load_suite_updater_module", return_value=fake_su),
            mock.patch.object(mod, "_run_deps_hooks", return_value={"executed": False, "errors": []}),
            mock.patch.object(mod, "_restart_services_if_needed", return_value={"executed": False, "errors": []}),
            mock.patch("tools.post_update_migrations.run_migrations", return_value={"ok": True, "declarative_migrations": []}),
        ):
            out = mod._run_post_pull_hooks(
                self.client_engine,
                self.client_user,
                "aaa1111",
                "bbb2222",
                ["tools/other.py"],
                restart_services=True,
                install_deps_on_change=True,
                rebuild_cu_on_change=False,
            )
        self.assertTrue(any("backoffice-suite plugin sync" in n for n in out["issue_notes"]), out["issue_notes"])

        # 2. _restart_services_if_needed migrates legacy .vbs task and reports unhealthy :3016
        with (
            mock.patch.object(mod.sys, "platform", "win32"),
            mock.patch.object(mod, "_run_powershell", side_effect=[(0, "EXISTS", ""), (0, "", ""), (0, "", "")]),
            mock.patch.object(mod, "_ensure_word_server_task_zero_vbs", return_value=(True, "migrato")) as mock_mig,
            mock.patch.object(mod, "_check_word_server_health", return_value=False),
        ):
            svc = mod._restart_services_if_needed(self.client_engine, ["docx_preview_sidecar/server.mjs"])
        mock_mig.assert_called_once()
        self.assertFalse(svc["word_server_healthy"])
        self.assertFalse(svc["word_server_restarted"])
        self.assertTrue(any(":3016" in e for e in svc["errors"]), svc["errors"])

    def test_12_post_pull_hooks_call_mail_bridge_upgrade_silently(self) -> None:
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("engine_auto_update_mod12", str(ENGINE_UPDATE_PY))
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)

        fake_su = mock.Mock()
        fake_su.sync_backoffice_suite_plugin.return_value = {"status": "SYNCED"}
        fake_su.load_updater_config.return_value = {}
        fake_su.load_blueprint_manifest.return_value = {}
        fake_su.run_audit_all.return_value = {
            "all_compliant": True,
            "procedures_count": 0,
            "total_auto_fixable": 0,
            "total_manual": 0,
        }
        with (
            mock.patch.object(mod, "_load_suite_updater_module", return_value=fake_su),
            mock.patch.object(mod, "_run_deps_hooks", return_value={"executed": False, "errors": []}),
            mock.patch.object(mod, "_restart_services_if_needed", return_value={"executed": False, "errors": []}),
            mock.patch(
                "tools.post_update_migrations.run_migrations",
                return_value={"ok": True, "declarative_migrations": []},
            ),
            mock.patch.object(
                mod,
                "_upgrade_mail_bridge_if_needed",
                return_value={"ok": True, "status": "skipped_unauthenticated", "upgraded": False},
            ) as mock_mb,
        ):
            out = mod._run_post_pull_hooks(
                self.client_engine,
                self.client_user,
                "aaa1111",
                "bbb2222",
                ["infra/cloudflare_mail_bridge/worker.js"],
                restart_services=True,
                install_deps_on_change=True,
                rebuild_cu_on_change=False,
            )
        mock_mb.assert_called_once_with(self.client_engine, self.client_user, dry_run=False)
        self.assertEqual(out["mail_bridge_upgrade"]["status"], "skipped_unauthenticated")
        self.assertEqual(out["issue_notes"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
