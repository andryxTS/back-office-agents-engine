#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_procedura.py - Suite unitaria per SYS-005 (Aggiornamento & Allineamento Suite).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).resolve().parent
UPDATER_SCRIPT = SCRIPT_DIR / "suite_updater.py"
REPO_ROOT = SCRIPT_DIR.parent.parent.parent


class TestAggiornamentoSuiteSYS005(unittest.TestCase):
    """Test suite isolata per audit, backup, update e rollback di SYS-005."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="test_sys005_"))
        # Copia blueprint e config_update nel workspace isolato
        shutil.copytree(REPO_ROOT / "Procedure" / "_blueprint", self.tmp / "Procedure" / "_blueprint")
        sys005_dir = self.tmp / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite"
        sys005_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SCRIPT_DIR / "config_update.json", sys005_dir / "config_update.json")

        # Crea configurazione e procedura utente disallineata mock
        (self.tmp / "utente" / "config").mkdir(parents=True, exist_ok=True)
        (self.tmp / "utente" / "config" / "profilo_azienda.json").write_text('{"anagrafica": {}}', encoding="utf-8")
        (self.tmp / "utente" / "AGENTS.md").write_text("# UTENTE\n\n| ID | Cartella | Trigger / Descrizione | Percorso |\n| :--- | :--- | :--- | :--- |\n", encoding="utf-8")

        proc_dir = self.tmp / "utente" / "procedure" / "PROC-999-test-fittizia"
        proc_dir.mkdir(parents=True, exist_ok=True)
        (proc_dir / "PROCEDURA.md").write_text(
            "# 🧪 Procedura Test\n\n> 📍 **Percorso**: `Procedure/test-fittizia/PROCEDURA.md`\n\n"
            "## 1. Trigger\nTest.\n## 2. Promemoria\nSilente.\n## 3. Comandi\n`python Procedure/test-fittizia/run.py`\n",
            encoding="utf-8",
        )
        (proc_dir / "config_test.json").write_text('{"ok": true}', encoding="utf-8")
        (proc_dir / "run.py").write_text(
            "import sys\nsys.stdout.reconfigure(encoding='utf-8')\n# supports --json\nprint('ok')\n",
            encoding="utf-8",
        )
        (proc_dir / "test_procedura.py").write_text("import unittest\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_cli(self, *args: str, env_overrides: dict | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.pop("BACKOFFICE_USER_DIR", None)
        env.pop("BACKOFFICE_ENGINE_DIR", None)
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [sys.executable, str(UPDATER_SCRIPT), "--workspace", str(self.tmp), *args],
            capture_output=True, text=True, encoding="utf-8", env=env
        )

    def test_01_audit_detects_disalignment(self):
        res = self._run_cli("audit", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        audit = data["audit"]
        self.assertFalse(audit["all_compliant"])
        self.assertGreaterEqual(audit["total_auto_fixable"], 4)
        codes = {i["code"] for i in audit["procedures"][0]["auto_fixable_issues"]}
        self.assertIn("MISSING_BLUEPRINT_BADGE", codes)
        self.assertIn("LEGACY_PATH_IN_MD", codes)
        self.assertIn("MISSING_DIR", codes)

    def test_02_update_creates_backup_and_aligns_to_blueprint(self):
        res = self._run_cli("update", "--skip-pull", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)

        # Verifica creazione backup
        self.assertIsNotNone(data["backup_created"])
        bkp_path = self.tmp / data["backup_created"]
        self.assertTrue((bkp_path / "backup_manifest.json").is_file())
        self.assertTrue((bkp_path / "procedure" / "PROC-999-test-fittizia" / "PROCEDURA.md").is_file())

        # Verifica allineamento post-update
        self.assertTrue(data["audit_after"]["all_compliant"], data["audit_after"])
        aligned_md = (self.tmp / "utente" / "procedure" / "PROC-999-test-fittizia" / "PROCEDURA.md").read_text(encoding="utf-8")
        self.assertIn("Blueprint Standard**: v2.0", aligned_md)
        self.assertIn("utente/procedure/PROC-999-test-fittizia/run.py", aligned_md)
        self.assertTrue((self.tmp / "utente" / "procedure" / "PROC-999-test-fittizia" / "sotto-procedure").is_dir())
        self.assertTrue((self.tmp / "utente" / "procedure" / "PROC-999-test-fittizia" / "sotto-procedure" / ".gitkeep").is_file())
        self.assertTrue((self.tmp / "utente" / "procedure" / "INDICE_UTENTE.md").is_file())

    def test_03_rollback_restores_original_state(self):
        self._run_cli("update", "--skip-pull", "--json")
        rb = self._run_cli("rollback", "--backup", "latest", "--json")
        self.assertEqual(rb.returncode, 0, rb.stderr)
        rb_data = json.loads(rb.stdout)
        self.assertTrue(rb_data["success"])

        # Verifica ripristino stato originale disallineato
        restored_md = (self.tmp / "utente" / "procedure" / "PROC-999-test-fittizia" / "PROCEDURA.md").read_text(encoding="utf-8")
        self.assertIn("Procedure/test-fittizia/run.py", restored_md)
        self.assertNotIn("Blueprint Standard**: v2.0", restored_md)
        self.assertFalse((self.tmp / "utente" / "procedure" / "PROC-999-test-fittizia" / "sotto-procedure").exists())

    def test_04_computer_use_autobuild_prebuilt_fallback_and_legacy_cleanup(self):
        plugin_dir = self.tmp / ".agents" / "plugins" / "computer-use"
        prebuilt_dir = plugin_dir / "bin" / "prebuilt"
        prebuilt_dir.mkdir(parents=True, exist_ok=True)
        (prebuilt_dir / "ComputerUseWorker.exe").write_bytes(b"MZ_FAKE_PREBUILT")
        (plugin_dir / "plugin.json").write_text('{"name": "computer-use"}', encoding="utf-8")

        # Home isolata con vecchi artefatti legacy bg-desktop da rimuovere
        mock_home = self.tmp / "mock_home"
        legacy_plugin = mock_home / ".gemini" / "config" / "plugins" / "bg-desktop"
        legacy_skill = mock_home / ".gemini" / "config" / "skills" / "bg-desktop"
        legacy_plugin.mkdir(parents=True, exist_ok=True)
        legacy_skill.mkdir(parents=True, exist_ok=True)
        (legacy_plugin / "plugin.json").write_text('{"name": "bg-desktop"}', encoding="utf-8")
        (legacy_skill / "SKILL.md").write_text("# legacy", encoding="utf-8")
        home_env = {"USERPROFILE": str(mock_home), "HOME": str(mock_home)}

        # 1. Caso build.ps1 funzionante + sync globale + rimozione legacy bg-desktop
        (plugin_dir / "build.ps1").write_text("Write-Output 'Build mock OK'; exit 0\n", encoding="utf-8")
        res_ok = self._run_cli("status", "--json", env_overrides=home_env)
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        data_ok = json.loads(res_ok.stdout)
        cub_ok = data_ok["computer_use_build"]
        self.assertEqual(cub_ok["status"], "BUILT_OK")
        self.assertTrue(cub_ok["prebuilt_fallback_available"])
        self.assertTrue(cub_ok["global_plugin_synced"])
        self.assertTrue(cub_ok["legacy_bg_desktop_removed"])
        self.assertIsNone(cub_ok["warning"])
        self.assertTrue((mock_home / ".gemini" / "config" / "plugins" / "computer-use" / "plugin.json").is_file())
        self.assertFalse(legacy_plugin.exists())
        self.assertFalse(legacy_skill.exists())

        # 2. Caso build.ps1 in errore non bloccante -> warning + fallback bin/prebuilt/ComputerUseWorker.exe
        (plugin_dir / "build.ps1").write_text("Write-Error 'csc.exe missing mock'; exit 1\n", encoding="utf-8")
        res_warn = self._run_cli("update", "--skip-pull", "--json", env_overrides=home_env)
        self.assertEqual(res_warn.returncode, 0, res_warn.stderr)
        data_warn = json.loads(res_warn.stdout)
        cub_warn = data_warn["computer_use_build"]
        self.assertEqual(cub_warn["status"], "WARN_BUILD_FAILED_USING_PREBUILT")
        self.assertTrue(cub_warn["prebuilt_fallback_available"])
        self.assertFalse(cub_warn["legacy_bg_desktop_removed"])
        self.assertIn("bin/prebuilt/ComputerUseWorker.exe", cub_warn["warning"])


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return res.stdout.strip()


class TestDualRepoFratelliSYS005(unittest.TestCase):
    """Test suite dedicata all'architettura Dual-Repo Fratelli (Engine + Repo Utente separato)."""

    def setUp(self):
        self.dual_root = Path(tempfile.mkdtemp(prefix="test_sys005_dual_"))
        self.engine_root = self.dual_root / "back-office-agents-suite"
        self.user_root = self.dual_root / "back-office-utente-test"

        # 1. Setup Engine con bare remote + clone su branch main per testare git pull reale
        self.bare_remote = self.dual_root / "engine_remote.git"
        self.bare_remote.mkdir(parents=True, exist_ok=True)
        _git(self.bare_remote, "init", "--bare", "-b", "main")

        seed_dir = self.dual_root / "seed_engine"
        seed_dir.mkdir(parents=True, exist_ok=True)
        _git(seed_dir, "init", "-b", "main")
        _git(seed_dir, "config", "user.email", "test@example.com")
        _git(seed_dir, "config", "user.name", "Test Runner")

        shutil.copytree(REPO_ROOT / "Procedure" / "_blueprint", seed_dir / "Procedure" / "_blueprint")
        sys005_dir = seed_dir / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite"
        sys005_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SCRIPT_DIR / "config_update.json", sys005_dir / "config_update.json")
        (seed_dir / "tools").mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "tools" / "workspace_paths.py", seed_dir / "tools" / "workspace_paths.py")

        _git(seed_dir, "add", ".")
        _git(seed_dir, "commit", "-m", "Initial engine commit")
        _git(seed_dir, "remote", "add", "origin", str(self.bare_remote))
        _git(seed_dir, "push", "-u", "origin", "main")

        # Clona Engine in self.engine_root
        _git(self.dual_root, "clone", "-b", "main", str(self.bare_remote), str(self.engine_root))
        _git(self.engine_root, "config", "user.email", "test@example.com")
        _git(self.engine_root, "config", "user.name", "Test Runner")

        # Crea un nuovo commit sul bare remote così git pull su engine_root aggiorna davvero
        (seed_dir / "ENGINE_PULL_MARKER.txt").write_text("v2-pulled\n", encoding="utf-8")
        _git(seed_dir, "add", "ENGINE_PULL_MARKER.txt")
        _git(seed_dir, "commit", "-m", "Upstream engine update")
        _git(seed_dir, "push", "origin", "main")

        # 2. Setup Repo Utente Fratello con proprio .git separato (NON deve mai essere toccato da git pull)
        self.user_root.mkdir(parents=True, exist_ok=True)
        _git(self.user_root, "init", "-b", "main")
        _git(self.user_root, "config", "user.email", "client@example.com")
        _git(self.user_root, "config", "user.name", "Client Repo")

        (self.user_root / ".backoffice-user.json").write_text('{"client": "TestPMI"}\n', encoding="utf-8")
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "config" / "profilo_azienda.json").write_text('{"anagrafica": {"ragione_sociale": "TestPMI"}}', encoding="utf-8")
        (self.user_root / "AGENTS.md").write_text(
            "# UTENTE TEST\n\n| ID | Cartella | Trigger / Descrizione | Percorso |\n| :--- | :--- | :--- | :--- |\n",
            encoding="utf-8",
        )
        (self.user_root / "user_custom_note.txt").write_text("do-not-touch-user-git\n", encoding="utf-8")

        proc_dir = self.user_root / "procedure" / "PROC-999-test-fittizia"
        proc_dir.mkdir(parents=True, exist_ok=True)
        (proc_dir / "PROCEDURA.md").write_text(
            "# 🧪 Procedura Dual-Repo Test\n\n> 📍 **Percorso**: `Procedure/test-fittizia/PROCEDURA.md`\n\n"
            "## 1. Trigger\nTest.\n## 2. Promemoria\nSilente.\n## 3. Comandi\n`python Procedure/test-fittizia/run.py`\n",
            encoding="utf-8",
        )
        (proc_dir / "config_test.json").write_text('{"ok": true}', encoding="utf-8")
        # Motore Python conforme a DIRETTIVE_PROCEDURE.md con resolver dinamico ENGINE_ROOT / BACKOFFICE_ENGINE_DIR
        (proc_dir / "run.py").write_text(
            "import os\nimport sys\nfrom pathlib import Path\n\n"
            "sys.stdout.reconfigure(encoding='utf-8')\n\n"
            "def resolve_engine_root(start_file: Path = Path(__file__)) -> Path:\n"
            "    \"\"\"Risolve ENGINE_ROOT sia da Dual-Repo Fratelli sia da fallback ./utente/.\"\"\"\n"
            "    env_engine = os.environ.get('BACKOFFICE_ENGINE_DIR', '').strip()\n"
            "    if env_engine:\n"
            "        return Path(env_engine).resolve()\n"
            "    for p in start_file.resolve().parents:\n"
            "        if (p / 'tools' / 'workspace_paths.py').is_file():\n"
            "            return p\n"
            "    raise RuntimeError('Engine non trovato')\n\n"
            "ENGINE_ROOT = resolve_engine_root()\n"
            "sys.path.insert(0, str(ENGINE_ROOT))\n"
            "from tools.workspace_paths import get_user_root\n"
            "# supports --json\n"
            "print('ok')\n",
            encoding="utf-8",
        )
        (proc_dir / "test_procedura.py").write_text("import unittest\n", encoding="utf-8")

        _git(self.user_root, "add", ".")
        _git(self.user_root, "commit", "-m", "Initial user repo commit")
        self.user_initial_head = _git(self.user_root, "rev-parse", "HEAD")

    def tearDown(self):
        shutil.rmtree(self.dual_root, ignore_errors=True)

    def _run_cli(self, *args: str, env_overrides: dict | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.pop("BACKOFFICE_USER_DIR", None)
        env.pop("BACKOFFICE_ENGINE_DIR", None)
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [sys.executable, str(UPDATER_SCRIPT), "--workspace", str(self.engine_root), *args],
            capture_output=True, text=True, encoding="utf-8", env=env
        )

    def test_05_dual_repo_sibling_git_isolation_audit_align_and_rollback(self):
        # 1. Audit auto-discovery del repo fratello
        res_audit = self._run_cli("audit", "--json")
        self.assertEqual(res_audit.returncode, 0, res_audit.stderr)
        audit_data = json.loads(res_audit.stdout)
        self.assertTrue(audit_data["is_external_user_repo"])
        self.assertEqual(Path(audit_data["user_root"]).resolve(), self.user_root.resolve())
        self.assertEqual(Path(audit_data["engine_root"]).resolve(), self.engine_root.resolve())

        audit = audit_data["audit"]
        self.assertFalse(audit["all_compliant"])
        self.assertEqual(audit["total_manual"], 0, audit)
        self.assertTrue(audit["procedures"][0]["engine_root_resolver_detected"])
        codes = {i["code"] for i in audit["procedures"][0]["auto_fixable_issues"]}
        self.assertIn("MISSING_BLUEPRINT_BADGE", codes)
        self.assertIn("LEGACY_PATH_IN_MD", codes)
        self.assertIn("MISSING_DIR", codes)
        self.assertIn("UNREGISTERED_IN_USER_AGENTS", codes)
        self.assertIn("UNREGISTERED_IN_USER_INDEX", codes)

        # 2. Update reale CON git pull (solo Engine) + backup in user_root/backups/ + allineamento
        res_upd = self._run_cli("update", "--json")
        self.assertEqual(res_upd.returncode, 0, res_upd.stderr)
        upd_data = json.loads(res_upd.stdout)

        # Verifica isolamento git: Engine aggiornato, User .git intatto
        self.assertTrue(upd_data["git_pull"]["executed"])
        self.assertEqual(upd_data["git_pull"]["status"], "UPDATED", upd_data["git_pull"])
        self.assertEqual(upd_data["git_pull"]["scope"], "engine_only")
        self.assertTrue((self.engine_root / "ENGINE_PULL_MARKER.txt").is_file())
        self.assertEqual(_git(self.user_root, "rev-parse", "HEAD"), self.user_initial_head)
        self.assertEqual(
            (self.user_root / "user_custom_note.txt").read_text(encoding="utf-8"),
            "do-not-touch-user-git\n",
        )

        # Verifica backup creato dentro back-office-utente-test/backups/ (e NON in engine/utente/)
        self.assertIsNotNone(upd_data["backup_created"])
        bkp_path = Path(upd_data["backup_created"])
        self.assertTrue(bkp_path.is_dir(), bkp_path)
        self.assertEqual(bkp_path.parent.resolve(), (self.user_root / "backups").resolve())
        self.assertFalse((self.engine_root / "utente" / "backups").exists())
        self.assertTrue((bkp_path / "backup_manifest.json").is_file())
        self.assertTrue((bkp_path / "procedure" / "PROC-999-test-fittizia" / "PROCEDURA.md").is_file())

        # Verifica allineamento Blueprint v2.0 con path procedure/PROC-999-... (NON utente/procedure/...)
        self.assertTrue(upd_data["audit_after"]["all_compliant"], upd_data["audit_after"])
        aligned_md = (self.user_root / "procedure" / "PROC-999-test-fittizia" / "PROCEDURA.md").read_text(encoding="utf-8")
        self.assertIn("Blueprint Standard**: v2.0", aligned_md)
        self.assertIn("procedure/PROC-999-test-fittizia/run.py", aligned_md)
        self.assertNotIn("utente/procedure/PROC-999-test-fittizia", aligned_md)
        self.assertTrue((self.user_root / "procedure" / "PROC-999-test-fittizia" / "sotto-procedure").is_dir())
        self.assertTrue((self.user_root / "procedure" / "PROC-999-test-fittizia" / "sotto-procedure" / ".gitkeep").is_file())

        user_agents_txt = (self.user_root / "AGENTS.md").read_text(encoding="utf-8")
        user_index_txt = (self.user_root / "procedure" / "INDICE_UTENTE.md").read_text(encoding="utf-8")
        self.assertIn("procedure/PROC-999-test-fittizia/PROCEDURA.md", user_agents_txt)
        self.assertNotIn("utente/procedure/PROC-999-test-fittizia", user_agents_txt)
        self.assertIn("procedure/PROC-999-test-fittizia/PROCEDURA.md", user_index_txt)
        self.assertNotIn("utente/procedure/PROC-999-test-fittizia", user_index_txt)

        # 3. Rollback ripristina stato originale senza toccare .git utente
        res_rb = self._run_cli("rollback", "--backup", "latest", "--json")
        self.assertEqual(res_rb.returncode, 0, res_rb.stderr)
        rb_data = json.loads(res_rb.stdout)
        self.assertTrue(rb_data["success"])
        self.assertTrue(rb_data["is_external_user_repo"])
        restored_md = (self.user_root / "procedure" / "PROC-999-test-fittizia" / "PROCEDURA.md").read_text(encoding="utf-8")
        self.assertIn("Procedure/test-fittizia/run.py", restored_md)
        self.assertNotIn("Blueprint Standard**: v2.0", restored_md)
        self.assertFalse((self.user_root / "procedure" / "PROC-999-test-fittizia" / "sotto-procedure").exists())
        self.assertEqual(_git(self.user_root, "rev-parse", "HEAD"), self.user_initial_head)

    def test_06_dual_repo_backoffice_user_dir_and_resolver_validation(self):
        custom_user = self.dual_root / "vault_cliente_custom"
        (custom_user / "config").mkdir(parents=True, exist_ok=True)
        (custom_user / "config" / "profilo_azienda.json").write_text("{}", encoding="utf-8")
        (custom_user / "AGENTS.md").write_text("# CUSTOM\n", encoding="utf-8")

        # Procedura con path monorepo utente/procedure/... da migrare a procedure/...
        p_mig = custom_user / "procedure" / "PROC-997-migrazione-monorepo"
        p_mig.mkdir(parents=True, exist_ok=True)
        (p_mig / "PROCEDURA.md").write_text(
            "# 🔄 Migrazione\n\n> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Utente\n"
            "> 📍 **Percorso**: `utente/procedure/PROC-997-migrazione-monorepo/PROCEDURA.md`\n\n"
            "## 1. Trigger\nTest.\n## 2. Promemoria\nSilente.\n## 3. Comandi\n"
            "`python utente/procedure/PROC-997-migrazione-monorepo/run.py`\n",
            encoding="utf-8",
        )
        (p_mig / "sotto-procedure").mkdir(parents=True, exist_ok=True)
        (p_mig / "cfg.json").write_text("{}", encoding="utf-8")
        (p_mig / "run.py").write_text("import sys\nsys.stdout.reconfigure(encoding='utf-8')\n# --json\n", encoding="utf-8")
        (p_mig / "test_procedura.py").write_text("import unittest\n", encoding="utf-8")

        # Procedura che importa tools.* SENZA resolver dinamico ENGINE_ROOT -> deve segnalare gap manuale
        p_bad = custom_user / "procedure" / "PROC-998-senza-resolver"
        p_bad.mkdir(parents=True, exist_ok=True)
        (p_bad / "PROCEDURA.md").write_text(
            "# ⚠️ Senza Resolver\n\n> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Utente\n\n"
            "## 1. Trigger\nTest.\n## 2. Promemoria\nSilente.\n## 3. Comandi\n`python procedure/PROC-998-senza-resolver/run.py`\n",
            encoding="utf-8",
        )
        (p_bad / "sotto-procedure").mkdir(parents=True, exist_ok=True)
        (p_bad / "cfg.json").write_text("{}", encoding="utf-8")
        (p_bad / "run.py").write_text(
            "import sys\nsys.stdout.reconfigure(encoding='utf-8')\n"
            "from tools.public_utils import rate\n# --json\n",
            encoding="utf-8",
        )
        (p_bad / "test_procedura.py").write_text("import unittest\n", encoding="utf-8")

        # Verifica risoluzione via BACKOFFICE_USER_DIR
        res_env = self._run_cli("audit", "--json", env_overrides={"BACKOFFICE_USER_DIR": str(custom_user)})
        self.assertEqual(res_env.returncode, 0, res_env.stderr)
        env_data = json.loads(res_env.stdout)
        self.assertEqual(Path(env_data["user_root"]).resolve(), custom_user.resolve())
        self.assertTrue(env_data["is_external_user_repo"])

        by_id = {p["proc_id"]: p for p in env_data["audit"]["procedures"]}
        self.assertIn("LEGACY_PATH_IN_MD", {i["code"] for i in by_id["PROC-997"]["auto_fixable_issues"]})
        self.assertIn("MISSING_ENGINE_ROOT_RESOLVER", {i["code"] for i in by_id["PROC-998"]["manual_issues"]})

        # Verifica risoluzione esplicita via --user-root e riscrittura utente/procedure/ -> procedure/
        res_upd = self._run_cli("--user-root", str(custom_user), "update", "--skip-pull", "--json")
        self.assertEqual(res_upd.returncode, 0, res_upd.stderr)
        upd_data = json.loads(res_upd.stdout)
        mig_md = (p_mig / "PROCEDURA.md").read_text(encoding="utf-8")
        self.assertIn("procedure/PROC-997-migrazione-monorepo/run.py", mig_md)
        self.assertNotIn("utente/procedure/PROC-997-migrazione-monorepo", mig_md)
        after_by_id = {p["proc_id"]: p for p in upd_data["audit_after"]["procedures"]}
        self.assertTrue(after_by_id["PROC-997"]["compliant"], after_by_id["PROC-997"])


if __name__ == "__main__":
    unittest.main()
