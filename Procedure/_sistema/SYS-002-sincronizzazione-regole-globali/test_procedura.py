#!/usr/bin/env python3
"""
Test Suite per SYS-002 (sincronizzazione-regole-globali)
Verifica deterministica di risoluzione workspace, configurazione, filtri di adattamento
(globali e di progetto, inclusa architettura Dual-Repo Fratelli), generazione System Skills YAML e CLI.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sincronizza_regole import (  # noqa: E402
    DEFAULT_CONFIG_PATH,
    adapt_content,
    adapt_project_agents_for_linux,
    adapt_project_content,
    build_skill_markdown,
    load_config,
    resolve_repo_root,
)


class TestProceduraSincronizzazione(unittest.TestCase):

    def setUp(self):
        self.config = load_config(DEFAULT_CONFIG_PATH)

    def test_config_validity(self):
        """Verifica che config_sync.json contenga tutte le sezioni obbligatorie."""
        self.assertIn("drive_folders", self.config)
        self.assertIn("local_paths", self.config)
        self.assertIn("skill_names", self.config)
        self.assertIn("adaptations", self.config)
        self.assertTrue(self.config["drive_folders"].get("live_config_id"))
        self.assertTrue(self.config["local_paths"].get("target_global_agents"))
        self.assertTrue(self.config["local_paths"].get("target_project_agents"))
        self.assertEqual(self.config["skill_names"].get("global_rules"), "global-agent-rules")
        self.assertEqual(self.config["skill_names"].get("project_rules"), "project-agent-rules")

    def test_path_and_command_adaptations(self):
        """Verifica la conversione corretta di percorsi Windows, comandi PowerShell e rimozione letture disco."""
        sample = (
            "# REGOLE GLOBALI\n---\n"
            "Il file risiede in C:\\Users\\info\\.gemini\\config\\AGENTS.md e i log in C:\\Users\\info\\AppData.\n"
            "Esegui powershell -Command e termina il demone con Stop-Process prima di verificare con Get-CimInstance.\n"
            "Ordine di consultare ed interiorizzare C:\\Users\\info\\.gemini\\config\\AGENTS.md e l'`AGENTS.md` di progetto."
        )
        adapted = adapt_content(sample, self.config)
        self.assertNotIn("C:\\Users\\info\\.gemini\\config\\AGENTS.md", adapted)
        self.assertIn("/home/antigravity/AppData", adapted)
        self.assertNotIn("powershell -Command", adapted)
        self.assertIn("bash -c", adapted)
        self.assertIn("pkill", adapted)
        self.assertIn("ps aux", adapted)
        self.assertIn("global-agent-rules", adapted)
        self.assertIn("senza rileggere file `AGENTS.md` da disco", adapted)

    def test_project_adaptations(self):
        """Verifica l'adattamento del file AGENTS.md di progetto per la Sandbox Linux."""
        sample_project = (
            "# ISTRUZIONI OPERATIVE\n"
            "## 🛑 AVVISO PER AGENTI IN AMBIENTE REMOTO (SANDBOX LINUX VM)\n"
            "Testo avviso...\n"
            "---\n"
            "## 🌐 ARCHITETTURA HUB & SPOKE DELLE SKILL\n"
            "Contenuto Hub & Spoke\n"
            "## 📌 REGOLE OPERATIVE AGENTE PER QUESTO WORKSPACE\n"
            "1. **Divieto Browser GUI**: Non avviare mai sessioni.\n"
            "2. **Priorità Unified Back-Office Suite**: Windows only.\n"
            "8. 📧 **Gestione Sicura Email: Bozze Sicure**: Regola email.\n"
        )
        adapted_proj = adapt_project_content(sample_project, self.config)
        self.assertIn("# REGOLE DI PROGETTO: BACK-OFFICE AGENTS SUITE (AMBIENTE SANDBOX LINUX REMOTO)", adapted_proj)
        self.assertIn("project-agent-rules", adapted_proj)
        self.assertNotIn("AVVISO PER AGENTI IN AMBIENTE REMOTO", adapted_proj)
        self.assertIn("Operatività Headless su Documenti e Cloud", adapted_proj)
        self.assertIn("Gestione Sicura Email: Bozze Sicure", adapted_proj)

    def test_build_skill_markdown_sanitization(self):
        """Verifica che build_skill_markdown sanitizzi '---' e righe vuote nel blocco YAML description."""
        body = "# Titolo\n\nParagrafo 1\n---\nParagrafo 2"
        skill_md = build_skill_markdown("test-skill", body, "Body instruction.")
        self.assertTrue(skill_md.startswith("---\nname: test-skill\ndescription: |\n"))
        desc_part = skill_md.split("\n---\n", 1)[0]
        self.assertIn("  # Titolo\n  .\n  Paragrafo 1\n  ===\n  Paragrafo 2", desc_part)

    def test_cli_help_execution(self):
        """Verifica che lo script CLI risponda correttamente a --help."""
        script_path = os.path.join(os.path.dirname(__file__), "sincronizza_regole.py")
        res = subprocess.run([sys.executable, script_path, "--help"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0)
        self.assertIn("SYS-002", res.stdout)
        self.assertIn("--skills", res.stdout)
        self.assertIn("--json", res.stdout)

    def test_pull_trigger_documented(self):
        """Verifica che la regola del trigger automatico su git pull in remoto sia documentata nei file chiave."""
        repo_root = resolve_repo_root()
        agents_path = os.path.join(repo_root, "AGENTS.md")
        indice_path = os.path.join(repo_root, "Procedure/INDICE.md")
        procedura_path = os.path.join(os.path.dirname(__file__), "PROCEDURA.md")
        remote_proj_path = os.path.join(repo_root, "remote_config/AGENTS_REMOTE_PROJECT.md")

        with open(agents_path, "r", encoding="utf-8") as f:
            self.assertIn("git pull", f.read())
        with open(indice_path, "r", encoding="utf-8") as f:
            self.assertIn("git pull", f.read())
        with open(procedura_path, "r", encoding="utf-8") as f:
            self.assertIn("git pull", f.read())
        with open(remote_proj_path, "r", encoding="utf-8") as f:
            self.assertIn("git pull", f.read())

    def test_workspace_paths_resolution_and_dual_repo_paths(self):
        """Verifica risoluzione canonica ENGINE_ROOT via workspace_paths e conversione path Dual-Repo."""
        expected_root = str(Path(__file__).resolve().parents[3])
        self.assertEqual(os.path.normcase(resolve_repo_root()), os.path.normcase(expected_root))

        sample = (
            "# REGOLE GLOBALI\n---\n"
            "Engine in d:\\Documenti\\Sviluppo\\back-office-agents-suite\\ e parent Dual-Repo in "
            "D:\\Documenti\\Sviluppo\\back-office\\back-office-utente-sergon\\."
        )
        adapted = adapt_content(sample, self.config)
        self.assertIn("/home/antigravity/andryxTS/back-office-agents-suite/", adapted)
        self.assertIn("/home/antigravity/back-office/back-office-utente-sergon/", adapted)
        self.assertNotIn("D:\\Documenti\\Sviluppo\\back-office\\", adapted)

    def test_project_adaptations_dual_repo_and_fallback(self):
        """Verifica adattamento Dual-Repo Fratelli (repo utente fratello) e fallback ./utente/."""
        sample_project = (
            "# ISTRUZIONI OPERATIVE\n"
            "## 🛑 AVVISO PER AGENTI IN AMBIENTE REMOTO (SANDBOX LINUX VM)\n"
            "Testo avviso...\n"
            "---\n"
            "## 🧭 BUSSOLA STRATEGICA E VISIONE DI PROGETTO\n"
            "Cartella padre Dual-Repo: `D:\\Documenti\\Sviluppo\\back-office\\`.\n"
            "@[Profilo e Procedure Utente](utente/AGENTS.md)\n"
            "## 📌 REGOLE OPERATIVE AGENTE PER QUESTO WORKSPACE\n"
            "2. **Priorità Unified Back-Office Suite**: Windows only.\n"
            "7. 📧 **Gestione Sicura Email: Bozze Sicure**: Regola email.\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            parent = Path(tmpdir) / "back-office"
            engine_dir = parent / "back-office-agents-suite"
            user_dir = parent / "back-office-utente-acme"
            (engine_dir / "Procedure" / "_sistema").mkdir(parents=True)
            (engine_dir / "tools").mkdir(parents=True)
            (engine_dir / "tools" / "workspace_paths.py").write_text("", encoding="utf-8")
            user_dir.mkdir(parents=True)
            (user_dir / ".backoffice-user.json").write_text("{}", encoding="utf-8")

            from tools.workspace_paths import get_user_root, is_external_user_repo

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("BACKOFFICE_USER_DIR", None)
                resolved_user = get_user_root(engine_root=engine_dir)
                self.assertEqual(resolved_user.resolve(), user_dir.resolve())
                self.assertTrue(is_external_user_repo(engine_root=engine_dir))

                adapted_dual = adapt_project_agents_for_linux(
                    sample_project,
                    self.config,
                    engine_root=engine_dir,
                    user_root=resolved_user,
                )
            self.assertIn("DUAL-REPO FRATELLI ATTIVO", adapted_dual)
            self.assertIn("back-office-utente-acme/", adapted_dual)
            self.assertIn("caricato automaticamente da Antigravity", adapted_dual)
            self.assertIn("/home/antigravity/back-office/", adapted_dual)
            self.assertNotIn("@[Profilo e Procedure Utente](utente/AGENTS.md)", adapted_dual)

        # Verifica modalità fallback ./utente/ quando non esiste repo fratello
        adapted_fallback = adapt_project_agents_for_linux(
            sample_project,
            self.config,
            engine_root=Path(resolve_repo_root()),
            user_root=Path(resolve_repo_root()) / "utente",
            external_user_repo=False,
        )
        self.assertIn("FALLBACK `./utente/` ATTIVO", adapted_fallback)
        self.assertIn("@[Profilo e Procedure Utente](utente/AGENTS.md)", adapted_fallback)

    def test_real_project_agents_adaptation(self):
        """Verifica l'adattamento Linux sul file AGENTS.md reale di progetto (inclusa regex Regola 2..6)."""
        agents_path = Path(resolve_repo_root()) / "AGENTS.md"
        raw = agents_path.read_text(encoding="utf-8")
        adapted = adapt_project_content(raw, self.config)
        self.assertIn("Operatività Headless su Documenti e Cloud", adapted)
        self.assertNotIn("AntigravityWordServer", adapted)
        self.assertTrue("Gestione Sicura Email" in adapted or "Invii Sicuri" in adapted)
        self.assertTrue("Browser Autenticato" in adapted or "Browser Auth" in adapted)
        self.assertTrue("Workflow Git & Release" in adapted or "Git & Release Manutentore" in adapted)


if __name__ == "__main__":
    unittest.main()
