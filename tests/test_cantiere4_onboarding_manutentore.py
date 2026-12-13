#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_cantiere4_onboarding_manutentore.py
Test suite per la certificazione del Cantiere L2-4 (Onboarding & Telemetria Manutentore).

Verifica:
1. tools/manutentore_telemetry.py:
   - create-case: creazione dossier, formattazione 4 sezioni standard, registrazione in Manutentore/INDICE.md
   - promote-to-proc: generazione scheletro in Procedure/<slug>/ (PROCEDURA.md, config.json, engine.py, test_procedura.py)
   - roi-report: report analitico periodico per titolare (ore risparmiate, ROI in €, abbattimento token -88%)
   - Inviolabilità di Procedure/INDICE.md, AGENTS.md e server.mjs
2. Procedure/quickboot-azienda/quickboot_manager.py:
   - status (analisi profilo e diagnostica)
   - check-domain (Lazy-Discovery per l'agente)
"""

import os
import sys
import json
import shutil
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch

# Percorsi di lavoro
WORKSPACE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_DIR))

from tools.manutentore_telemetry import (
    create_case,
    promote_to_proc,
    generate_roi_report,
    slugify,
    get_default_workspace,
    resolve_user_manutentore_dir,
    resolve_user_procedures_dir,
)
from tools.workspace_paths import get_indice_utente_md


class TestManutentoreTelemetryIsolated(unittest.TestCase):
    """Test unitari di telemetria su ambiente isolato temporaneo."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere4_")
        self.ws_path = Path(self.temp_dir)
        self.manutentore_dir = self.ws_path / "Manutentore"
        self.manutentore_dir.mkdir(parents=True, exist_ok=True)
        self.procedure_dir = self.ws_path / "Procedure"
        self.procedure_dir.mkdir(parents=True, exist_ok=True)

        # Inizializza Manutentore/INDICE.md fittizio
        self.indice_md = self.manutentore_dir / "INDICE.md"
        self.indice_content = """# REGISTRO DEI CASI & ANNOTAZIONI

## 📊 TABELLA CRONOLOGICA DEI CASI

| ID Caso | Data | Titolo / Procedura Richiesta | Tipo | Stato | Note & Riferimenti |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `PROC-001` | 2026-11-04 | Gestione Calendario Chitarra | Nuova Procedura | `Implementato` | Procedura consolidata |
"""
        self.indice_md.write_text(self.indice_content, encoding="utf-8")

        # Inizializza Procedure/INDICE.md fittizio per verificare l'inviolabilità
        self.proc_indice_md = self.procedure_dir / "INDICE.md"
        self.proc_indice_md.write_text("# INDICE PROCEDURE\n| ID | Procedura |\n", encoding="utf-8")
        self.proc_indice_checksum = self.proc_indice_md.read_text(encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_slugify(self):
        self.assertEqual(slugify("Controllo Fattura Elettronica XML!"), "controllo-fattura-elettronica-xml")
        self.assertEqual(slugify("attività già svolta"), "attivita-gia-svolta")

    def test_create_case_isolated(self):
        res = create_case(
            title="Estrazione Automatica DDT da Scansioni PDF",
            desc="L'impiegato riceve DDT via PDF scannerizzati e deve inserire i dati nel gestionale.",
            category="Nuova Procedura",
            prompt="Estrai le righe del DDT n. 450 dal PDF scannerizzato e compila il foglio magazzino.",
            slow_steps="Scansione manuale, parsing OCR lento.",
            empty_calls="Chiamate a tool generici di lettura testo grezzo.",
            edge_cases="Timbri che coprono i totali imponibile.",
            hours_saved=18.5,
            tokens_saved=42000,
            context="Termoidraulica Rossi Srl",
            workspace_dir=self.ws_path
        )

        self.assertTrue(res["success"])
        self.assertEqual(res["status"], "Proposto")
        case_id = res["case_id"]
        self.assertTrue(case_id.startswith("CASO-"))
        self.assertIn("estrazione-automatica-ddt", case_id)

        # Verifica esistenza cartella e CASO.md
        case_file = Path(res["caso_md"])
        self.assertTrue(case_file.is_file())
        content = case_file.read_text(encoding="utf-8")

        # Verifica 4 sezioni standard obbligatorie
        self.assertIn("## 1. 🎯 SINTESI, CONTESTO & TRIGGER OPERATIVO", content)
        self.assertIn("## 2. 🔄 FLUSSO OPERATIVO ATTUALE VS PROPOSTO & VALORE", content)
        self.assertIn("## 3. ⚙️ DEBRIEFING TECNICO BOTTLENECK & SALVAGUARDIA QUOTE AI", content)
        self.assertIn("## 4. 🗂️ PIANO D'AZIONE & SPECIFICHE IMPLEMENTATIVE", content)

        # Verifica metadati e metriche inserite
        self.assertIn("`Proposto`", content)
        self.assertIn("18.5 ore/mese", content)
        self.assertIn("42,000", content)
        self.assertIn("Termoidraulica Rossi Srl", content)

        # Verifica aggiornamento Manutentore/INDICE.md
        indice_text = self.indice_md.read_text(encoding="utf-8")
        self.assertIn(case_id, indice_text)
        self.assertIn("`Proposto`", indice_text)

        # Verifica inviolabilità Procedure/INDICE.md
        current_proc_indice = self.proc_indice_md.read_text(encoding="utf-8")
        self.assertEqual(current_proc_indice, self.proc_indice_checksum)

    def test_promote_to_proc_isolated(self):
        # 1. Crea il caso prima
        res_create = create_case(
            title="Gestione Scadenziario e Solleciti Fornitori",
            desc="Controllo scadenze e generazione solleciti.",
            category="Nuova Procedura",
            workspace_dir=self.ws_path
        )
        case_id = res_create["case_id"]

        # 2. Promuovi il caso a procedura
        res_promote = promote_to_proc(
            case_id=case_id,
            proc_name="gestione-scadenziario-fornitori",
            proc_id="PROC-005",
            workspace_dir=self.ws_path
        )

        self.assertTrue(res_promote["success"])
        self.assertEqual(res_promote["proc_id"], "PROC-005")
        self.assertEqual(res_promote["proc_slug"], "gestione-scadenziario-fornitori")

        # Verifica file generati nella cartella Procedure/
        proc_dir = Path(res_promote["procedure_dir"])
        self.assertTrue((proc_dir / "PROCEDURA.md").is_file())
        self.assertTrue((proc_dir / "config.json").is_file())
        self.assertTrue((proc_dir / "engine.py").is_file())
        self.assertTrue((proc_dir / "test_procedura.py").is_file())

        # Verifica che PROCEDURA.md contenga i trigger e le sezioni standard
        proc_md_content = (proc_dir / "PROCEDURA.md").read_text(encoding="utf-8")
        self.assertIn("PROC-005", proc_md_content)
        self.assertIn("TRIGGER DI ATTIVAZIONE", proc_md_content)
        self.assertIn("Safe Drafts by Default", proc_md_content)

        # Verifica aggiornamento CASO.md a 'Implementato'
        caso_md_file = Path(res_create["caso_md"])
        caso_text = caso_md_file.read_text(encoding="utf-8")
        self.assertIn("`Implementato`", caso_text)
        self.assertIn("Procedure/gestione-scadenziario-fornitori/PROCEDURA.md", caso_text)

        # Verifica aggiornamento Manutentore/INDICE.md a 'Implementato'
        indice_text = self.indice_md.read_text(encoding="utf-8")
        self.assertIn("`Implementato`", indice_text)
        self.assertIn("PROC-005", indice_text)

        # Verifica inviolabilità Procedure/INDICE.md
        current_proc_indice = self.proc_indice_md.read_text(encoding="utf-8")
        self.assertEqual(current_proc_indice, self.proc_indice_checksum)

    def test_roi_report_isolated(self):
        # Popola con 1 caso implementato e 1 procedura
        res_create = create_case(
            title="Procedura Test ROI",
            category="Nuova Procedura",
            workspace_dir=self.ws_path
        )
        promote_to_proc(
            case_id=res_create["case_id"],
            proc_name="procedura-test-roi",
            proc_id="PROC-010",
            workspace_dir=self.ws_path
        )

        rep = generate_roi_report(
            hourly_rate=32.0,
            as_json=True,
            workspace_dir=self.ws_path
        )

        self.assertEqual(rep["hourly_rate_eur"], 32.0)
        self.assertEqual(rep["active_procedures_count"], 1)
        savings = rep["savings"]
        self.assertGreater(savings["hours_monthly"], 0)
        self.assertGreater(savings["economic_roi_monthly_eur"], 0)
        self.assertEqual(savings["economic_roi_monthly_eur"], round(savings["hours_monthly"] * 32.0, 2))
        self.assertAlmostEqual(savings["token_reduction_pct"], 87.8, places=1)
        self.assertIn("markdown", rep)
        self.assertIn("# 📊 REPORT TELEMETRIA & ROI BACK-OFFICE AGENTS", rep["markdown"])


class TestManutentoreTelemetryLiveWorkspace(unittest.TestCase):
    """Verifica dell'integrazione di manutentore_telemetry.py sul workspace reale."""

    def test_cli_roi_report_json(self):
        script_path = WORKSPACE_DIR / "tools" / "manutentore_telemetry.py"
        self.assertTrue(script_path.is_file(), "tools/manutentore_telemetry.py deve esistere")

        cmd = [sys.executable, str(script_path), "roi-report", "--json"]
        res = subprocess.run(cmd, capture_output=True, text=True, cwd=str(WORKSPACE_DIR), encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"roi-report fallito: {res.stderr}")

        data = json.loads(res.stdout)
        self.assertIn("active_procedures_count", data)
        self.assertGreaterEqual(data["active_procedures_count"], 2)
        self.assertIn("savings", data)
        self.assertGreater(data["savings"]["hours_monthly"], 0)
        self.assertGreater(data["savings"]["economic_roi_monthly_eur"], 0)

    def test_forbidden_files_integrity(self):
        """Verifica che i file vietati non siano stati corrotti o alterati impropriamente."""
        agents_path = WORKSPACE_DIR / "AGENTS.md"
        self.assertTrue(agents_path.is_file())
        agents_txt = agents_path.read_text(encoding="utf-8")
        self.assertIn("PROGETTO: BACK-OFFICE AGENTS", agents_txt)

        proc_indice = WORKSPACE_DIR / "Procedure" / "INDICE.md"
        self.assertTrue(proc_indice.is_file())
        proc_indice_txt = proc_indice.read_text(encoding="utf-8")
        self.assertIn("SYS-000", proc_indice_txt)
        user_indice = get_indice_utente_md(engine_root=WORKSPACE_DIR)
        self.assertTrue(user_indice.is_file())
        self.assertIn("PROC-001", user_indice.read_text(encoding="utf-8"))

        dimensionamento = WORKSPACE_DIR / "Dimensionamento_Quote_e_Costi_PMI.md"
        self.assertTrue(dimensionamento.is_file(), "Dimensionamento_Quote_e_Costi_PMI.md deve esistere")
        dim_txt = dimensionamento.read_text(encoding="utf-8")
        self.assertIn("Fascia Micro", dim_txt)
        self.assertIn("Mattone 1", dim_txt)
        self.assertIn("Mattone 2", dim_txt)
        self.assertIn("Mattone 3", dim_txt)


class TestQuickbootManagerIntegration(unittest.TestCase):
    """Verifica dell'integrazione di Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py."""

    def test_quickboot_status_and_validation(self):
        quickboot_script = WORKSPACE_DIR / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda" / "quickboot_manager.py"
        if not quickboot_script.is_file():
            self.skipTest("quickboot_manager.py non ancora disponibile nel workspace")

        # Test comando status --json
        cmd = [sys.executable, str(quickboot_script), "status", "--json"]
        res = subprocess.run(cmd, capture_output=True, text=True, cwd=str(WORKSPACE_DIR), encoding="utf-8")
        self.assertEqual(res.returncode, 0, f"quickboot status fallito: {res.stderr}")

        data = json.loads(res.stdout)
        self.assertIn("overall_status", data)
        self.assertIn("completion_percentage", data)
        self.assertIn("domain_checks", data)
        self.assertIn("telegram", data["domain_checks"])
        self.assertIn("email_ordinaria", data["domain_checks"])

        # Test comando check-domain telegram
        cmd_chk = [sys.executable, str(quickboot_script), "check-domain", "telegram"]
        res_chk = subprocess.run(cmd_chk, capture_output=True, text=True, cwd=str(WORKSPACE_DIR), encoding="utf-8")
        self.assertEqual(res_chk.returncode, 0, f"quickboot check-domain fallito: {res_chk.stderr}")
        chk_data = json.loads(res_chk.stdout)
        self.assertTrue(chk_data.get("configured", False))

        # Test comando check-domain pec (non configurato -> genera lazy_footer_note)
        cmd_pec = [sys.executable, str(quickboot_script), "check-domain", "pec"]
        res_pec = subprocess.run(cmd_pec, capture_output=True, text=True, cwd=str(WORKSPACE_DIR), encoding="utf-8")
        self.assertEqual(res_pec.returncode, 0, f"quickboot check-domain pec fallito: {res_pec.stderr}")
        pec_data = json.loads(res_pec.stdout)
        self.assertFalse(pec_data.get("configured", True))
        self.assertIn("lazy_footer_note", pec_data)


class TestManutentoreTelemetryDualRepo(unittest.TestCase):
    """Test di manutentore_telemetry in configurazione Dual-Repo Fratelli (sorella + BACKOFFICE_USER_DIR)."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere4_dualrepo_")
        self.temp_path = Path(self.temp_dir)
        self._clean_env = {
            k: v for k, v in os.environ.items()
            if k not in ("BACKOFFICE_USER_DIR", "BACKOFFICE_ENGINE_DIR", "BACKOFFICE_WORKSPACE")
        }

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _init_user_repo(self, user_root: Path) -> tuple[Path, Path, str]:
        man_dir = user_root / "manutentore"
        proc_dir = user_root / "procedure"
        man_dir.mkdir(parents=True, exist_ok=True)
        proc_dir.mkdir(parents=True, exist_ok=True)
        (user_root / ".backoffice-user.json").write_text('{"type": "user"}', encoding="utf-8")

        man_indice = man_dir / "INDICE.md"
        man_indice.write_text(
            "# REGISTRO DEI CASI & ANNOTAZIONI\n\n"
            "| ID Caso | Data | Titolo / Procedura Richiesta | Tipo | Stato | Note & Riferimenti |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- |\n",
            encoding="utf-8",
        )
        proc_indice = proc_dir / "INDICE_UTENTE.md"
        proc_indice_txt = "# INDICE PROCEDURE UTENTE\n| ID | Procedura |\n"
        proc_indice.write_text(proc_indice_txt, encoding="utf-8")
        return man_indice, proc_indice, proc_indice_txt

    def test_sibling_repo_discovery_create_case_and_promote(self):
        """Verifica resolve_user_*, create_case e promote_to_proc su directory sorella back-office-utente-*."""
        group_dir = self.temp_path / "dual_group"
        engine_dir = group_dir / "back-office-agents-suite"
        (engine_dir / "Procedure" / "_sistema").mkdir(parents=True, exist_ok=True)
        engine_proc_indice = engine_dir / "Procedure" / "INDICE.md"
        engine_proc_indice_txt = "# INDICE SISTEMA\n"
        engine_proc_indice.write_text(engine_proc_indice_txt, encoding="utf-8")

        sibling_dir = group_dir / "back-office-utente-sergon"
        man_indice, user_proc_indice, user_proc_indice_txt = self._init_user_repo(sibling_dir)

        with patch.dict(os.environ, self._clean_env, clear=True):
            self.assertEqual(resolve_user_manutentore_dir(ws=engine_dir), (sibling_dir / "manutentore").resolve())
            self.assertEqual(resolve_user_procedures_dir(ws=engine_dir), (sibling_dir / "procedure").resolve())

            res_case = create_case(
                title="Riconciliazione DDT Fornitori",
                desc="Verifica automatica bolle di consegna vs fatture.",
                category="Nuova Procedura",
                workspace_dir=engine_dir,
            )
            self.assertTrue(res_case["success"])
            case_id = res_case["case_id"]
            caso_path = Path(res_case["caso_md"]).resolve()
            self.assertEqual(caso_path.parent.parent, (sibling_dir / "manutentore").resolve())
            self.assertIn(f"manutentore/{case_id}/CASO.md", caso_path.read_text(encoding="utf-8"))
            self.assertIn(case_id, man_indice.read_text(encoding="utf-8"))
            self.assertFalse((engine_dir / "utente").exists())

            res_prom = promote_to_proc(
                case_id=case_id,
                proc_name="riconciliazione-ddt",
                proc_id="PROC-007",
                workspace_dir=engine_dir,
            )
            self.assertTrue(res_prom["success"])
            proc_folder = Path(res_prom["procedure_dir"]).resolve()
            self.assertEqual(proc_folder, (sibling_dir / "procedure" / "PROC-007-riconciliazione-ddt").resolve())
            self.assertTrue((proc_folder / "sotto-procedure").is_dir())
            self.assertTrue((proc_folder / "PROCEDURA.md").is_file())
            self.assertTrue((proc_folder / "config.json").is_file())
            self.assertTrue((proc_folder / "engine.py").is_file())
            self.assertTrue((proc_folder / "test_procedura.py").is_file())

            caso_txt = caso_path.read_text(encoding="utf-8")
            self.assertIn("`Implementato`", caso_txt)
            self.assertIn("procedure/PROC-007-riconciliazione-ddt/PROCEDURA.md", caso_txt)
            self.assertIn("PROC-007", man_indice.read_text(encoding="utf-8"))

            # Inviolabilità indici procedure
            self.assertEqual(user_proc_indice.read_text(encoding="utf-8"), user_proc_indice_txt)
            self.assertEqual(engine_proc_indice.read_text(encoding="utf-8"), engine_proc_indice_txt)

    def test_backoffice_user_dir_override_telemetry(self):
        """Verifica precedenza di BACKOFFICE_USER_DIR rispetto a directory sorelle."""
        group_dir = self.temp_path / "override_group"
        engine_dir = group_dir / "back-office-agents-suite"
        (engine_dir / "Procedure" / "_sistema").mkdir(parents=True, exist_ok=True)

        sibling_dir = group_dir / "back-office-utente-default"
        sib_man_indice, _, _ = self._init_user_repo(sibling_dir)
        sib_before = sib_man_indice.read_text(encoding="utf-8")

        override_dir = self.temp_path / "custom_user_override"
        ovr_man_indice, _, _ = self._init_user_repo(override_dir)

        env_ovr = dict(self._clean_env)
        env_ovr["BACKOFFICE_ENGINE_DIR"] = str(engine_dir)
        env_ovr["BACKOFFICE_USER_DIR"] = str(override_dir)

        with patch.dict(os.environ, env_ovr, clear=True):
            self.assertEqual(resolve_user_manutentore_dir(), (override_dir / "manutentore").resolve())
            self.assertEqual(resolve_user_procedures_dir(), (override_dir / "procedure").resolve())
            self.assertEqual(resolve_user_manutentore_dir(ws=engine_dir), (override_dir / "manutentore").resolve())
            self.assertEqual(resolve_user_procedures_dir(ws=engine_dir), (override_dir / "procedure").resolve())

            res_case = create_case(
                title="Controllo Fatture Override",
                desc="Test override BACKOFFICE_USER_DIR.",
                category="Nuova Procedura",
                workspace_dir=None,
            )
            self.assertTrue(res_case["success"])
            case_id = res_case["case_id"]
            self.assertEqual(
                Path(res_case["caso_md"]).resolve().parent.parent,
                (override_dir / "manutentore").resolve(),
            )
            self.assertIn(case_id, ovr_man_indice.read_text(encoding="utf-8"))
            self.assertEqual(sib_man_indice.read_text(encoding="utf-8"), sib_before)

            res_prom = promote_to_proc(
                case_id=case_id,
                proc_name="controllo-fatture-override",
                proc_id="PROC-009",
                workspace_dir=None,
            )
            self.assertTrue(res_prom["success"])
            self.assertEqual(
                Path(res_prom["procedure_dir"]).resolve(),
                (override_dir / "procedure" / "PROC-009-controllo-fatture-override").resolve(),
            )
            self.assertIn("PROC-009", ovr_man_indice.read_text(encoding="utf-8"))


def run_tests():
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TestManutentoreTelemetryIsolated))
    suite.addTests(loader.loadTestsFromTestCase(TestManutentoreTelemetryLiveWorkspace))
    suite.addTests(loader.loadTestsFromTestCase(TestQuickbootManagerIntegration))
    suite.addTests(loader.loadTestsFromTestCase(TestManutentoreTelemetryDualRepo))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    success = run_tests()
    sys.exit(0 if success else 1)
