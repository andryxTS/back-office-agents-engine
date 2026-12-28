#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/test_procedura.py
Suite di test automatizzati per SYS-004 (Potenziamento e Manutenzione Log).

Verifica:
1. Parsing di sessioni simulate con mock sintetici di transcript.jsonl.
2. Identificazione corretta di procedure note (PROC-001) e calcolo token/durate/turni.
3. Rilevamento anomalie di file riletti ripetutamente (>= max_file_reads_threshold).
4. Rilevamento comandi shell falliti (exit code != 0, traceback).
5. Clustering di compiti ripetitivi senza procedura e calcolo stima ore/token risparmiabili.
6. Rilevamento deriva lessicale dei trigger utente.
7. Gestione ciclo note silenti (aggiunta, lettura, esportazione payload per create-case).
8. Funzionamento della CLI (--scan, --report, --json, --pending, --add-pending, --export-case).
9. Supporto Dual-Repo Fratelli (`back-office-utente*`, `BACKOFFICE_USER_DIR`) e fallback `./utente/`.
"""

import os
import sys
import json
import shutil
import tempfile
import unittest
import subprocess
from pathlib import Path
from datetime import datetime, timezone

# Workspace e percorsi di import
PROC_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = PROC_DIR.parent.parent.parent
sys.path.insert(0, str(WORKSPACE_DIR))
sys.path.insert(0, str(PROC_DIR))

from log_analyzer import (
    load_config,
    parse_session,
    scan_sessions,
    analyze_existing_procedures,
    cluster_repetitive_tasks,
    detect_trigger_lexical_drift,
    resolve_pending_signals_path,
    resolve_workspace_layout,
    get_pending_signals,
    add_pending_signal,
    export_signal_to_case_payload,
    generate_report,
    run_audit
)
from tools.manutentore_telemetry import create_case as telemetry_create_case


class TestPotenziamentoManutenzioneLog(unittest.TestCase):
    """Test suite unitaria per PROC-004."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_proc004_")
        self.ws_path = Path(self.temp_dir)
        self.brain_path = self.ws_path / "brain"
        self.brain_path.mkdir(parents=True, exist_ok=True)
        self.manutentore_dir = self.ws_path / "Manutentore"
        self.manutentore_dir.mkdir(parents=True, exist_ok=True)

        # File segnalazioni temporaneo
        self.pending_file = self.manutentore_dir / "SEGNALAZIONI_PENDENTI.json"
        self.pending_file.write_text("[]", encoding="utf-8")

        self.config = {
            "brain_directory": str(self.brain_path),
            "max_file_reads_threshold": 2,
            "max_turns_threshold": 4,
            "command_failure_alert": True,
            "repetition_cluster_threshold": 2,
            "pending_notes_file": str(self.pending_file)
        }

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_mock_session(self, session_id: str, records: list) -> Path:
        """Crea una cartella di sessione con il relativo transcript.jsonl."""
        sdir = self.brain_path / session_id
        logs_dir = sdir / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        tfile = logs_dir / "transcript.jsonl"
        with open(tfile, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return sdir

    def test_mock_session_proc001_metrics(self):
        """Verifica rilevamento PROC-001, calcolo turni, durate e token."""
        records = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T10:00:00Z",
                "content": "Controlla le lezioni di chitarra per la prossima settimana"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T10:00:05Z",
                "input_tokens": 1500,
                "cache_read_tokens": 8000,
                "output_tokens": 200,
                "tool_calls": [
                    {
                        "name": "run_command",
                        "args": {"CommandLine": "python Procedure/calendario-lezioni-chitarra/calcola_disponibilita.py --date 2026-11-16"}
                    }
                ]
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-11-12T10:00:08Z",
                "content": "Command exited with code 0.\nDisponibilità calcolata."
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T10:00:10Z",
                "input_tokens": 1800,
                "cache_read_tokens": 8500,
                "output_tokens": 150,
                "content": "Ecco gli orari disponibili per le lezioni di chitarra..."
            }
        ]

        sdir = self._create_mock_session("session_proc001", records)
        parsed = parse_session(sdir, self.config)

        self.assertIsNotNone(parsed)
        self.assertIn("PROC-001", parsed["detected_procedures"])
        self.assertEqual(parsed["turns_count"], 2)
        self.assertEqual(parsed["duration_seconds"], 10.0)
        self.assertEqual(parsed["tokens"]["input_tokens"], 3300)
        self.assertEqual(parsed["tokens"]["cache_read_tokens"], 16500)
        self.assertEqual(parsed["tokens"]["output_tokens"], 350)
        self.assertEqual(len(parsed["command_failures"]), 0)

    def test_mock_session_anomalous_file_reads(self):
        """Verifica rilevamento di file riletto >= 3 volte (soglia 2)."""
        repeated_path = "D:/Documenti/Fatture/dati_fiscali.xlsx"
        records = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T11:00:00Z",
                "content": "Estrai dati dal foglio"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T11:00:05Z",
                "input_tokens": 1000,
                "cache_read_tokens": 5000,
                "output_tokens": 100,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": repeated_path}},
                    {"name": "read_file", "args": {"Path": repeated_path}},
                    {"name": "read_file", "args": {"Path": repeated_path}},
                    {"name": "read_file", "args": {"Path": repeated_path}}
                ]
            }
        ]

        sdir = self._create_mock_session("session_file_reads", records)
        parsed = parse_session(sdir, self.config)

        self.assertIsNotNone(parsed)
        norm_path = repeated_path.replace("\\", "/")
        self.assertIn(norm_path, parsed["anomalous_file_reads"])
        self.assertEqual(parsed["anomalous_file_reads"][norm_path], 4)

    def test_mock_session_command_failures(self):
        """Verifica rilevamento fallimenti comando (exit code 1)."""
        records = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T12:00:00Z",
                "content": "Avvia script sconosciuto"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T12:00:02Z",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python non_esisto.py"}}
                ]
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": "2026-11-12T12:00:05Z",
                "content": "Command exited with code 1.\nFileNotFoundError: [Errno 2] No such file or directory: 'non_esisto.py'"
            }
        ]

        sdir = self._create_mock_session("session_failures", records)
        parsed = parse_session(sdir, self.config)

        self.assertIsNotNone(parsed)
        self.assertEqual(len(parsed["command_failures"]), 1)
        self.assertEqual(parsed["command_failures"][0]["exit_code"], 1)

    def test_repetitive_tasks_clustering(self):
        """Verifica clustering compiti ripetuti senza procedura."""
        # Creiamo 2 sessioni con compiti analoghi su 'bolle di carico magazzino'
        rec1 = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T08:00:00Z",
                "content": "Estrai le bolle di carico del fornitore Idrotermica e aggiorna il magazzino"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T08:05:00Z",
                "input_tokens": 5000,
                "cache_read_tokens": 10000,
                "output_tokens": 1000
            }
        ]

        rec2 = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T09:00:00Z",
                "content": "Aggiorna il magazzino registrando le bolle di carico appena arrivate"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T09:04:00Z",
                "input_tokens": 4800,
                "cache_read_tokens": 9500,
                "output_tokens": 900
            }
        ]

        self._create_mock_session("session_cluster_1", rec1)
        self._create_mock_session("session_cluster_2", rec2)

        sessions = scan_sessions(brain_dir=str(self.brain_path), config=self.config)
        self.assertEqual(len(sessions), 2)

        clusters = cluster_repetitive_tasks(sessions, self.config)
        self.assertGreaterEqual(len(clusters), 1)
        c0 = clusters[0]
        self.assertGreaterEqual(c0["occurrences"], 2)
        self.assertGreaterEqual(c0["estimated_hours_saved"], 5.0)
        self.assertGreater(c0["estimated_tokens_saved"], 0)

    def test_trigger_lexical_drift(self):
        """Verifica rilevamento di parole non censite nei trigger ufficiali."""
        rec = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T14:00:00Z",
                "content": "Verifica gli incastri orari per le lezioni di chitarra"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T14:00:05Z",
                "input_tokens": 1000,
                "output_tokens": 100,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python Procedure/calendario-lezioni-chitarra/calcola_disponibilita.py"}}
                ]
            }
        ]

        sdir = self._create_mock_session("session_drift", rec)
        parsed = parse_session(sdir, self.config)
        drift = detect_trigger_lexical_drift([parsed], workspace_dir=self.ws_path)

        self.assertGreaterEqual(len(drift), 1)
        triggers = [d["suggested_trigger"] for d in drift]
        self.assertIn("incastri", triggers)

    def test_pending_signals_management(self):
        """Verifica aggiunta, lettura ed esportazione a create-case delle segnalazioni pendenti."""
        sig_data = {
            "title": "Verifica bolle di trasporto PDF",
            "desc": "Estrazione dati bolle cartacee scannerizzate",
            "category": "Nuova Procedura",
            "prompt": "Estrai le bolle di trasporto",
            "hours_saved": 14.5,
            "tokens_saved": 38000
        }

        # Aggiunta
        added = add_pending_signal(sig_data, filepath=self.pending_file, workspace_dir=self.ws_path)
        self.assertIn("SIG-", added["id"])
        self.assertEqual(added["status"], "pending")

        # Lettura
        signals = get_pending_signals(filepath=self.pending_file, workspace_dir=self.ws_path)
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["id"], added["id"])

        # Esportazione verso create-case payload
        payload = export_signal_to_case_payload(added["id"], filepath=self.pending_file, workspace_dir=self.ws_path)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["title"], "Verifica bolle di trasporto PDF")
        self.assertEqual(payload["hours_saved"], 14.5)
        self.assertEqual(payload["tokens_saved"], 38000)

    def test_full_audit_and_report_generation(self):
        """Verifica generazione completa del report a due sezioni."""
        # Inserisci una sessione valida
        rec = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-12T15:00:00Z",
                "content": "Controlla insoluti clienti"
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-12T15:00:05Z",
                "input_tokens": 2000,
                "cache_read_tokens": 10000,
                "output_tokens": 300,
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python Procedure/gestione-insoluti-e-fornitori/esegui_controllo_pmi.py"}}
                ]
            }
        ]
        self._create_mock_session("session_audit_test", rec)

        # Inserisci anche una segnalazione pendente
        add_pending_signal({"title": "Test segnalazione"}, filepath=self.pending_file, workspace_dir=self.ws_path)

        res = run_audit(limit=10, brain_dir=str(self.brain_path), workspace_dir=self.ws_path)
        self.assertEqual(res["sessions_analyzed"], 1)
        self.assertIn("markdown_report", res)
        report = res["markdown_report"]

        # Verifica presenza delle due sezioni canoniche
        self.assertIn("SEZIONE 1: SINTESI ESECUTIVA MANUTENTORE", report)
        self.assertIn("SEZIONE 2: DIAGNOSTICA BOTTLENECK PROCEDURE ATTIVE", report)
        self.assertIn("PROC-003", report)

    def test_dual_repo_fratelli_sibling_detection_and_export(self):
        """Verifica risoluzione Dual-Repo Fratelli (back-office-agents-suite + back-office-utente-demo)."""
        old_env = os.environ.pop("BACKOFFICE_USER_DIR", None)
        try:
            self._run_dual_repo_fratelli_sibling_test()
        finally:
            if old_env is not None:
                os.environ["BACKOFFICE_USER_DIR"] = old_env

    def _run_dual_repo_fratelli_sibling_test(self):
        dual_root = self.ws_path / "dual_repo"
        engine_dir = dual_root / "back-office-agents-suite"
        user_dir = dual_root / "back-office-utente-demo"
        (engine_dir / "Procedure" / "_sistema").mkdir(parents=True, exist_ok=True)
        (user_dir / "manutentore").mkdir(parents=True, exist_ok=True)
        (user_dir / "procedure").mkdir(parents=True, exist_ok=True)
        (user_dir / ".backoffice-user.json").write_text('{"client": "demo"}\n', encoding="utf-8")
        (user_dir / "procedure" / "INDICE_UTENTE.md").write_text("# INDICE UTENTE\n", encoding="utf-8")
        (user_dir / "manutentore" / "INDICE.md").write_text(
            "# INDICE\n| ID | Data | Titolo | Tipo | Stato | Note |\n| :--- | :--- | :--- | :--- | :--- | :--- |\n",
            encoding="utf-8",
        )

        # Verifica risoluzione path su repo fratello
        expected_pending = (user_dir / "manutentore" / "SEGNALAZIONI_PENDENTI.json").resolve()
        self.assertEqual(resolve_pending_signals_path(engine_dir, for_write=True), expected_pending)

        # Aggiunge segnalazione silente sul repo fratello e la esporta per create-case
        added = add_pending_signal(
            {
                "title": "Controllo bolle fornitore",
                "desc": "Automazione controllo DDT",
                "prompt": "Controlla bolle DDT",
            },
            workspace_dir=engine_dir,
        )
        self.assertTrue(expected_pending.is_file())
        self.assertFalse((engine_dir / "utente" / "manutentore" / "SEGNALAZIONI_PENDENTI.json").exists())

        payload = export_signal_to_case_payload(added["id"], workspace_dir=engine_dir)
        self.assertIsNotNone(payload)
        case_res = telemetry_create_case(workspace_dir=engine_dir, **payload)
        self.assertTrue(case_res["success"])
        self.assertTrue(Path(case_res["caso_md"]).resolve().is_relative_to(user_dir.resolve()))

        # Verifica deriva lessicale su INDICE_UTENTE.md del repo fratello vs Procedure/INDICE.md per SYS-*
        rec_proc = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-16T10:00:00Z",
                "content": "Verifica gli incastri orari per le lezioni di chitarra",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-16T10:00:05Z",
                "input_tokens": 500,
                "output_tokens": 50,
            },
        ]
        rec_sys = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-16T10:05:00Z",
                "content": "Aggiorna coordinate bancarie nel quickboot aziendale",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-16T10:05:05Z",
                "input_tokens": 500,
                "output_tokens": 50,
            },
        ]
        self._create_mock_session("session_dual_proc", rec_proc)
        self._create_mock_session("session_dual_sys", rec_sys)

        audit_res = run_audit(limit=10, brain_dir=str(self.brain_path), workspace_dir=engine_dir)
        self.assertEqual(audit_res["pending_signals_path"], str(expected_pending))
        self.assertEqual(
            audit_res["indice_utente_path"],
            str((user_dir / "procedure" / "INDICE_UTENTE.md").resolve()),
        )

        proc_drifts = [d for d in audit_res["trigger_drift"] if d["proc_id"] == "PROC-001"]
        sys_drifts = [d for d in audit_res["trigger_drift"] if d["proc_id"] == "SYS-000"]
        self.assertTrue(any(d["target_indice"] == "back-office-utente-demo/procedure/INDICE_UTENTE.md" for d in proc_drifts))
        self.assertTrue(any(d["target_indice"] == "Procedure/INDICE.md" for d in sys_drifts))
        self.assertIn("back-office-utente-demo/procedure/INDICE_UTENTE.md", audit_res["markdown_report"])
        self.assertIn("back-office-utente-demo/manutentore/", audit_res["markdown_report"])

    def test_dual_repo_backoffice_user_dir_env_and_cli(self):
        """Verifica override esplicito tramite variabile d'ambiente BACKOFFICE_USER_DIR e CLI."""
        engine_dir = self.ws_path / "env_engine"
        custom_user_dir = self.ws_path / "external_clients" / "utente_acme"
        (engine_dir / "Procedure").mkdir(parents=True, exist_ok=True)
        (custom_user_dir / "manutentore").mkdir(parents=True, exist_ok=True)
        (custom_user_dir / "procedure").mkdir(parents=True, exist_ok=True)
        (custom_user_dir / "procedure" / "INDICE_UTENTE.md").write_text("# INDICE ACME\n", encoding="utf-8")

        rec = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": "2026-11-16T11:00:00Z",
                "content": "Controlla gli incastri orari delle lezioni di chitarra",
            },
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-11-16T11:00:04Z",
                "input_tokens": 400,
                "output_tokens": 40,
            },
        ]
        self._create_mock_session("session_env_cli", rec)

        env = os.environ.copy()
        env["BACKOFFICE_USER_DIR"] = str(custom_user_dir)
        script_path = str(PROC_DIR / "log_analyzer.py")

        # 1. --add-pending via CLI con BACKOFFICE_USER_DIR
        add_proc = subprocess.run(
            [
                sys.executable,
                script_path,
                "--workspace",
                str(engine_dir),
                "--add-pending",
                "--title",
                "Fatture elettroniche XML estero",
                "--desc",
                "Controllo autofatture TD17",
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(add_proc.returncode, 0, add_proc.stderr)
        added_json = json.loads(add_proc.stdout)
        expected_pending = (custom_user_dir / "manutentore" / "SEGNALAZIONI_PENDENTI.json").resolve()
        self.assertTrue(expected_pending.is_file())

        # 2. --export-case via CLI
        exp_proc = subprocess.run(
            [
                sys.executable,
                script_path,
                "--workspace",
                str(engine_dir),
                "--export-case",
                added_json["id"],
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(exp_proc.returncode, 0, exp_proc.stderr)
        exp_payload = json.loads(exp_proc.stdout)
        self.assertEqual(exp_payload["title"], "Fatture elettroniche XML estero")

        # 3. --scan --json via CLI
        scan_proc = subprocess.run(
            [
                sys.executable,
                script_path,
                "--workspace",
                str(engine_dir),
                "--brain-dir",
                str(self.brain_path),
                "--scan",
                "5",
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(scan_proc.returncode, 0, scan_proc.stderr)
        scan_data = json.loads(scan_proc.stdout)
        self.assertEqual(scan_data["pending_signals_path"], str(expected_pending))
        self.assertEqual(
            scan_data["indice_utente_path"],
            str((custom_user_dir / "procedure" / "INDICE_UTENTE.md").resolve()),
        )
        self.assertEqual(len(scan_data["pending_signals"]), 1)
        self.assertIn("INDICE_UTENTE.md", scan_data["markdown_report"])

    def test_monorepo_utente_fallback_layout(self):
        """Verifica fallback ./utente/ quando non esistono repo fratelli né BACKOFFICE_USER_DIR."""
        mono_ws = self.ws_path / "monorepo_ws"
        (mono_ws / "utente" / "manutentore").mkdir(parents=True, exist_ok=True)
        (mono_ws / "utente" / "procedure").mkdir(parents=True, exist_ok=True)

        old_env = os.environ.pop("BACKOFFICE_USER_DIR", None)
        try:
            layout = resolve_workspace_layout(mono_ws)
            self.assertFalse(layout["is_external"])
            self.assertEqual(
                layout["pending_signals_file"],
                (mono_ws / "utente" / "manutentore" / "SEGNALAZIONI_PENDENTI.json").resolve(),
            )
            self.assertEqual(layout["indice_utente_display"], "utente/procedure/INDICE_UTENTE.md")
        finally:
            if old_env is not None:
                os.environ["BACKOFFICE_USER_DIR"] = old_env


class TestSys004V2OptimizerAndDropBox(unittest.TestCase):
    """Test suite v2.0: cursore incrementale, pseudoanonimizzazione, privacy gate, Drop-Box mock e inbox."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_sys004_v2_")
        self.root = Path(self.temp_dir)
        self.engine_dir = self.root / "back-office-agents-suite"
        self.user_dir = self.root / "back-office-utente-acme"
        self.brain_dir = self.root / "brain"

        (self.engine_dir / "Skills").mkdir(parents=True)
        (self.engine_dir / "Skills" / "SKILL_EMAIL_COWORKING.md").write_text("# Email Skill\n", encoding="utf-8")
        (self.engine_dir / "tools").mkdir(parents=True)
        (self.engine_dir / "tools" / "email_tool.py").write_text("# email tool\n", encoding="utf-8")
        (self.engine_dir / "Procedure" / "_sistema").mkdir(parents=True)

        (self.user_dir / "config").mkdir(parents=True)
        (self.user_dir / "archivi").mkdir(parents=True)
        (self.user_dir / "manutentore").mkdir(parents=True)
        (self.user_dir / "procedure").mkdir(parents=True)
        (self.user_dir / "runtime").mkdir(parents=True)
        (self.user_dir / ".backoffice-user.json").write_text('{"profile":"acme"}\n', encoding="utf-8")

        (self.user_dir / "config" / "profilo_azienda.json").write_text(
            json.dumps({
                "anagrafica": {
                    "ragione_sociale": "Officine Meccaniche Rossi Srl",
                    "titolare": "Gianluca Ferretti",
                    "partita_iva": "01234567890",
                    "iban_principale": "IT60X0542811101000000123456",
                }
            }),
            encoding="utf-8",
        )
        (self.user_dir / "archivi" / "rubrica_contatti.json").write_text(
            json.dumps([{"nome": "Matteo", "cognome": "Bianchi", "azienda": "IdroTermica Nord Srl"}]),
            encoding="utf-8",
        )
        self.brain_dir.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _write_conv(self, conv_id: str, records: list):
        p = self.brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")

    def test_incremental_cursor_discovery_and_pseudo_anonymization(self):
        import optimizer_engine as oe

        self._write_conv("conv_email_err", [
            {
                "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-10T09:00:00Z",
                "content": "Invia bozza a Matteo Bianchi di IdroTermica Nord Srl (matteo@idrotermica.it) con IBAN IT60X0542811101000000123456 per Officine Meccaniche Rossi Srl"
            },
            {
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-10T09:00:05Z",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": str(self.engine_dir / "Skills" / "SKILL_EMAIL_COWORKING.md")}},
                    {"name": "run_command", "args": {"CommandLine": "python tools/email_tool.py draft --to matteo@idrotermica.it --bad-flag"}},
                ],
            },
            {
                "type": "GENERIC", "status": "ERROR", "created_at": "2026-12-10T09:00:08Z",
                "content": "Command exited with code 2.\nemail_tool.py: error: unrecognized arguments: --bad-flag (password=SuperSecret99!)"
            },
            {
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-10T09:00:12Z",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python tools/email_tool.py draft --to matteo@idrotermica.it --subject Test"}},
                ],
            },
        ])

        prep1 = oe.prepare_optimization_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
        )
        self.assertTrue(prep1["ok"])
        self.assertEqual(prep1["counts"]["existing_skill_or_proc"], 1)
        wp = json.loads(Path(prep1["workpack_path"]).read_text(encoding="utf-8"))
        sess = wp["buckets"]["existing_skill_or_proc"][0]
        self.assertIn("Skills/SKILL_EMAIL_COWORKING.md", sess["detected_skills"])
        self.assertIn("tools/email_tool.py", sess["detected_tools"])
        self.assertGreaterEqual(sess["friction_score"], 5)

        # Verifica pseudoanonimizzazione negli stralci: rimuove PII/nomi/segreti ma preserva sintassi CLI/errore!
        excerpt_blob = json.dumps(sess["pseudo_excerpt"], ensure_ascii=False)
        self.assertNotIn("Officine Meccaniche Rossi Srl", excerpt_blob)
        self.assertNotIn("IdroTermica Nord Srl", excerpt_blob)
        self.assertNotIn("matteo@idrotermica.it", excerpt_blob)
        self.assertNotIn("IT60X0542811101000000123456", excerpt_blob)
        self.assertNotIn("SuperSecret99!", excerpt_blob)
        self.assertIn("tools/email_tool.py", excerpt_blob)
        self.assertIn("--bad-flag", excerpt_blob)
        self.assertIn("unrecognized arguments", excerpt_blob)

        # Aggiorna cursore -> al giro successivo 0 nuove chat!
        mk = oe.mark_analyzed(prep1["conv_ids"], engine_root=self.engine_dir, user_root=self.user_dir, brain_dir=self.brain_dir)
        self.assertEqual(mk["marked_count"], 1)
        prep2 = oe.prepare_optimization_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
        )
        self.assertEqual(prep2["counts"]["new_sessions_found"], 0)

    def test_pack_privacy_gate_upload_and_inbox_roundtrip(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import optimizer_engine as oe
        from tools import engine_proposals_inbox as inbox

        # 1. Init bundle + proposta con leak intenzionale
        ib = oe.init_bundle(engine_root=self.engine_dir, user_root=self.user_dir, client_alias="cli-test01")
        bdir = Path(ib["bundle_dir"])
        p1 = bdir / "proposals" / "PROP-01-fix-email-flag"
        (p1 / "excerpts").mkdir(parents=True)
        (p1 / "PROPOSAL.md").write_text(
            "# Fix flag email_tool\n"
            "- kind: skill_patch\n"
            "- target_path: Skills/SKILL_EMAIL_COWORKING.md\n"
            "- severity: high\n"
            "- occurrences: 2\n\n"
            "Cliente Officine Meccaniche Rossi Srl ha usato matteo@idrotermica.it.\n",
            encoding="utf-8",
        )
        (p1 / "excerpts" / "excerpt_01.md").write_text(
            "Errore: `python tools/email_tool.py --bad-flag` per Gianluca Ferretti.\n",
            encoding="utf-8",
        )

        # Pack SENZA sanitize -> privacy_audit fallisce!
        pk_fail = oe.pack_bundle(bdir, engine_root=self.engine_dir, user_root=self.user_dir, sanitize=False)
        self.assertFalse(pk_fail["privacy_audit"]["passed"])
        up_blocked = oe.upload_bundle(bdir, engine_root=self.engine_dir, user_root=self.user_dir, dry_run=True)
        self.assertFalse(up_blocked["ok"])
        self.assertEqual(up_blocked["error"], "privacy_audit_failed")

        # Pack CON sanitize -> passa!
        pk_ok = oe.pack_bundle(bdir, engine_root=self.engine_dir, user_root=self.user_dir, sanitize=True, client_alias="cli-test01")
        self.assertTrue(pk_ok["privacy_audit"]["passed"], pk_ok["privacy_audit"])

        # 2. Mock HTTP Drop-Box server
        store = {}
        drop_secret = "drop-secret-xyz"
        maint_secret = "maint-secret-xyz"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send(self, code, obj):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, {"ok": True, "version": "1.1.0"})
                if self.headers.get("X-Maintainer-Key") != maint_secret:
                    return self._send(401, {"ok": False, "error": "unauthorized"})
                if self.path.startswith("/api/proposals/list"):
                    items = [
                        {
                            "bundle_id": bid,
                            "client_alias": rec["manifest"]["client_alias"],
                            "status": rec["status"],
                            "proposals_count": rec["manifest"]["proposals_count"],
                        }
                        for bid, rec in store.items()
                    ]
                    return self._send(200, {"ok": True, "count": len(items), "items": items})
                if self.path.startswith("/api/proposals/"):
                    bid = self.path.split("/")[-1]
                    rec = store.get(bid)
                    if not rec:
                        return self._send(404, {"ok": False, "error": "not_found"})
                    return self._send(200, {"ok": True, "bundle_id": bid, "status": rec["status"], "received_at": "2026-12-14T12:00:00Z", "bundle": rec["payload"]})
                return self._send(404, {"ok": False})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if self.path == "/api/proposals/upload":
                    if self.headers.get("X-Proposal-Key") != drop_secret:
                        return self._send(401, {"ok": False, "error": "unauthorized_drop_key"})
                    bid = body["manifest"]["bundle_id"]
                    store[bid] = {"manifest": body["manifest"], "payload": body, "status": "pending"}
                    return self._send(200, {"ok": True, "bundle_id": bid})
                if self.path.endswith("/ack"):
                    if self.headers.get("X-Maintainer-Key") != maint_secret:
                        return self._send(401, {"ok": False, "error": "unauthorized"})
                    bid = self.path.split("/")[-2]
                    store[bid]["status"] = body.get("status", "processed")
                    return self._send(200, {"ok": True, "bundle_id": bid, "status": store[bid]["status"]})
                return self._send(404, {"ok": False})

            def do_DELETE(self):
                if self.headers.get("X-Maintainer-Key") != maint_secret:
                    return self._send(401, {"ok": False, "error": "unauthorized"})
                bid = self.path.split("/")[-1]
                store.pop(bid, None)
                return self._send(200, {"ok": True, "deleted": True, "bundle_id": bid})

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            relay_url = f"http://127.0.0.1:{port}"
            up = oe.upload_bundle(bdir, engine_root=self.engine_dir, user_root=self.user_dir, relay_url=relay_url, drop_key=drop_secret)
            self.assertTrue(up["ok"], up)

            tc = inbox.test_connection(relay_url, maint_secret)
            self.assertTrue(tc["ok"])

            inbox_out = self.root / "maint_inbox"
            ft = inbox.fetch_proposals(relay_url, maint_secret, all_pending=True, out_dir=inbox_out)
            self.assertTrue(ft["ok"])
            self.assertEqual(ft["fetched_count"], 1)
            self.assertEqual(ft["summary"]["unique_proposals"], 1)
            self.assertTrue((inbox_out / ib["bundle_id"] / "proposals" / "PROP-01-fix-email-flag" / "PROPOSAL.md").is_file())

            ak = inbox.ack_proposal(relay_url, maint_secret, ib["bundle_id"], status="processed", notes="OK", out_dir=inbox_out)
            self.assertTrue(ak["ok"])
            self.assertEqual(store[ib["bundle_id"]]["status"], "processed")

            dl = inbox.delete_proposal(relay_url, maint_secret, ib["bundle_id"], remove_local=True, out_dir=inbox_out)
            self.assertTrue(dl["ok"])
            self.assertFalse((inbox_out / ib["bundle_id"]).exists())
        finally:
            srv.shutdown()
            srv.server_close()

    def test_parser_fixes_skill_md_paths_dev_task_system_msg_fingerprint_and_inspect(self):
        import optimizer_engine as oe

        # Crea due skill .agents/skills/*/SKILL.md per verificare assenza falsi positivi
        (self.engine_dir / ".agents" / "skills" / "apri").mkdir(parents=True)
        (self.engine_dir / ".agents" / "skills" / "apri" / "SKILL.md").write_text("# Apri\n", encoding="utf-8")
        (self.engine_dir / ".agents" / "skills" / "computer-use").mkdir(parents=True)
        (self.engine_dir / ".agents" / "skills" / "computer-use" / "SKILL.md").write_text("# CU\n", encoding="utf-8")

        cu_skill_escaped = json.dumps(str(self.engine_dir / ".agents" / "skills" / "computer-use" / "SKILL.md"))
        email_tool_escaped = json.dumps(str(self.engine_dir / "tools" / "email_tool.py"))

        # Sessione 1: legge solo computer-use/SKILL.md + modifica file Engine con path JSON-quoted
        self._write_conv("conv_skill_and_paths", [
            {
                "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-12T10:00:00Z",
                "content": (
                    "<USER_REQUEST>\n"
                    "Aggiorna la gestione finestre\n"
                    "</USER_REQUEST>\n"
                    "<ADDITIONAL_METADATA>\nThe current local time is: 2026-12-12\n</ADDITIONAL_METADATA>\n"
                    "<USER_SETTINGS_CHANGE>\nModel Selection changed\n</USER_SETTINGS_CHANGE>"
                ),
            },
            {
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-12T10:00:05Z",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": cu_skill_escaped}},
                    {"name": "edit_file", "args": {"Path": email_tool_escaped}},
                ],
            },
        ])

        # Sessione 2: manutentore senza keyword git + SYSTEM_MESSAGE con testo "Command exited with code 1"
        self._write_conv("conv_maint_sysmsg", [
            {
                "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-12T11:00:00Z",
                "content": (
                    "<USER_REQUEST>\n"
                    "sono il manutentore, miglioriamo il remote support\n"
                    "</USER_REQUEST>\n"
                    "<ADDITIONAL_METADATA>\nTime\n</ADDITIONAL_METADATA>"
                ),
            },
            {
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-12T11:00:05Z",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python tools/email_tool.py status"}},
                    {"name": "run_command", "args": {"CommandLine": "python tools/email_tool.py list"}},
                ],
            },
            {
                "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "status": "DONE", "created_at": "2026-12-12T11:00:06Z",
                "content": "Background task finished: Command exited with code 1.",
            },
        ])

        # 1. Senza --include-dev entrambe devono essere saltate come dev task
        prep_nodev = oe.prepare_optimization_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
            include_dev=False,
        )
        self.assertEqual(prep_nodev["counts"]["skipped_dev"], 2)
        self.assertEqual(prep_nodev["counts"]["new_sessions_found"], 0)

        # 2. Con --include-dev verifica parser fixes
        prep_dev = oe.prepare_optimization_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
            include_dev=True,
        )
        self.assertEqual(prep_dev["counts"]["new_sessions_found"], 2)
        wp = json.loads(Path(prep_dev["workpack_path"]).read_text(encoding="utf-8"))
        all_s = {s["conv_id"]: s for b in wp["buckets"].values() for s in b}

        s1 = all_s["conv_skill_and_paths"]
        self.assertEqual(s1["detected_skills"], [".agents/skills/computer-use/SKILL.md"])
        self.assertEqual(s1["detected_tools"], ["tools/email_tool.py"])
        self.assertTrue(all("//" not in t for t in s1["detected_tools"]))
        self.assertTrue(s1["is_dev_task"])
        self.assertNotIn("<ADDITIONAL_METADATA>", s1["first_prompt_sanitized"])
        self.assertNotIn("<USER_SETTINGS_CHANGE>", s1["first_prompt_sanitized"])
        self.assertNotIn("<USER_REQUEST>", s1["first_prompt_sanitized"])

        s2 = all_s["conv_maint_sysmsg"]
        self.assertTrue(s2["is_dev_task"])
        self.assertEqual(s2["errors_count"], 0)
        self.assertNotIn("<ADDITIONAL_METADATA>", s2["first_prompt_sanitized"])

        # 3. Fingerprint distinti per due proposte sullo stesso target_path
        ib = oe.init_bundle(engine_root=self.engine_dir, user_root=self.user_dir, client_alias="cli-fp")
        bdir = Path(ib["bundle_dir"])
        for slug, title in (("PROP-01-fix-alpha", "Fix Alpha"), ("PROP-02-fix-beta", "Fix Beta")):
            pdir = bdir / "proposals" / slug
            pdir.mkdir(parents=True)
            (pdir / "PROPOSAL.md").write_text(
                f"# {title}\n- kind: tool_patch\n- target_path: tools/email_tool.py\n- severity: medium\n- occurrences: 1\n",
                encoding="utf-8",
            )
        pk = oe.pack_bundle(bdir, engine_root=self.engine_dir, user_root=self.user_dir, sanitize=True)
        self.assertTrue(pk["ok"])
        manifest = json.loads(Path(pk["manifest_path"]).read_text(encoding="utf-8"))
        fps = [p["fingerprint"] for p in manifest["proposals"]]
        self.assertEqual(len(fps), 2)
        self.assertNotEqual(fps[0], fps[1])

        # 4. inspect_workpack (top + single + formatter)
        insp_top = oe.inspect_workpack(engine_root=self.engine_dir, user_root=self.user_dir, top=5)
        self.assertTrue(insp_top["ok"])
        self.assertEqual(insp_top["mode"], "top")
        self.assertIn("WORKPACK:", oe.format_inspect_text(insp_top))

        insp_one = oe.inspect_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            conv_id="conv_maint_sysmsg",
            include_excerpt=True,
        )
        self.assertTrue(insp_one["ok"])
        self.assertEqual(insp_one["mode"], "single")
        self.assertIn("conv_maint_sysmsg", oe.format_inspect_text(insp_one))

    def test_set_drop_key_direct_and_from_seed(self):
        import optimizer_engine as oe

        # Chiave troppo corta -> errore
        bad = oe.set_drop_key(engine_root=self.engine_dir, user_root=self.user_dir, drop_key="short")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], "invalid_drop_key")

        # Impostazione diretta
        key1 = "a1b2c3d4e5f6g7h8i9j0k1l2"
        ok1 = oe.set_drop_key(engine_root=self.engine_dir, user_root=self.user_dir, drop_key=key1)
        self.assertTrue(ok1["ok"])
        self.assertNotIn(key1, json.dumps(ok1))
        cfg1 = json.loads((self.user_dir / "config" / "local_machine.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg1["optimizer"]["drop_key"], key1)

        # Impostazione da file seed (flusso Installer)
        seed_path = self.root / "optimizer_seed.json"
        key2 = "z9y8x7w6v5u4t3s2r1q0p9o8"
        seed_path.write_text(
            json.dumps({"relay_url": "https://example.workers.dev/", "drop_key": key2}),
            encoding="utf-8",
        )
        ok2 = oe.set_drop_key(engine_root=self.engine_dir, user_root=self.user_dir, from_seed=seed_path)
        self.assertTrue(ok2["ok"])
        cfg2 = json.loads((self.user_dir / "config" / "local_machine.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg2["optimizer"]["drop_key"], key2)
        self.assertEqual(cfg2["optimizer"]["relay_url"], "https://example.workers.dev")

    def test_subagent_with_empty_prompt_and_late_send_message_is_excluded(self):
        import optimizer_engine as oe

        # Subagente da 10 step senza USER_EXPLICIT e con send_message allo step finale
        sub_records = [
            {
                "type": "PLANNER_RESPONSE", "created_at": f"2026-12-12T10:00:0{i}Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python tools/email_tool.py status"}}],
            }
            for i in range(9)
        ]
        sub_records.append({
            "type": "PLANNER_RESPONSE", "created_at": "2026-12-12T10:00:20Z",
            "tool_calls": [{"name": "send_message", "args": {"Recipient": "parent", "Message": "Done"}}],
        })
        self._write_conv("conv_late_subagent", sub_records)

        prep1 = oe.prepare_optimization_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
            include_dev=True,
        )
        self.assertEqual(prep1["counts"]["new_sessions_found"], 0)

        # Chat utente reale con USER_EXPLICIT che chiama send_message verso un subagente NON va esclusa
        self._write_conv("conv_real_user_with_subagent", [
            {
                "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-12T11:00:00Z",
                "content": "Controlla lo stato delle email in arrivo",
            },
            {
                "type": "PLANNER_RESPONSE", "created_at": "2026-12-12T11:00:05Z",
                "tool_calls": [
                    {"name": "run_command", "args": {"CommandLine": "python tools/email_tool.py status"}},
                    {"name": "send_message", "args": {"Recipient": "browser-1", "Message": "Continue"}},
                ],
            },
        ])
        prep2 = oe.prepare_optimization_workpack(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
            include_dev=False,
        )
        self.assertEqual(prep2["counts"]["new_sessions_found"], 1)
        self.assertEqual(prep2["conv_ids"], ["conv_real_user_with_subagent"])

    def test_v21_role_detection_risk_classifier_and_auto_marker(self):
        import optimizer_engine as oe

        # 1. Mock engine senza marker manutentore -> client
        env_client = oe.detect_environment_role(self.engine_dir, self.user_dir)
        self.assertEqual(env_client["role"], "client")
        self.assertFalse(env_client["is_maintainer"])

        # 2. Classificatore 2 Corsie
        green = oe.classify_target_paths(["Skills/SKILL_WHATSAPP_COWORKING.md", "tools/whatsapp_cdp.cjs"])
        self.assertEqual(green["lane"], "green")
        self.assertEqual(len(green["yellow_paths"]), 0)

        yellow = oe.classify_target_paths(["Skills/SKILL_WHATSAPP_COWORKING.md", "tools/engine_auto_update.py", "installer/setup_wizard.ps1"])
        self.assertEqual(yellow["lane"], "yellow")
        self.assertIn("tools/engine_auto_update.py", yellow["yellow_paths"])
        self.assertIn("installer/setup_wizard.ps1", yellow["yellow_paths"])

        # 3. Marker [AUTO_OPTIMIZER] filtrato come chat di servizio
        self.assertTrue(oe._is_service_or_subagent([
            {"source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "[AUTO_OPTIMIZER] Ciclo automatico"}
        ]))

    def test_v21_log_run_probe_and_notify_blocked(self):
        import optimizer_engine as oe

        # 1. append_optimization_log crea e appende
        log_p = self.engine_dir / "Manutentore" / "OTTIMIZZAZIONI_APPLICATE.md"
        r1 = oe.append_optimization_log(
            self.engine_dir,
            trigger="watcher_auto",
            summary="Prima ottimizzazione",
            applied=["Fix whatsapp_cdp.cjs"],
            skipped=["PROP-02 già risolta"],
            bundles=["OPT-123"],
            local_convs=3,
            tests="15/15 OK",
            commit_sha="abc123456789",
            published=True,
            log_path=log_p,
        )
        self.assertTrue(r1["ok"])
        self.assertTrue(log_p.is_file())
        txt = log_p.read_text(encoding="utf-8")
        self.assertIn("Prima ottimizzazione", txt)
        self.assertIn("Fix whatsapp_cdp.cjs", txt)
        self.assertIn("Release pubblicata: Sì", txt)

        # 2. probe_pending_work a 0 token (non crea optimizer_workpack.json)
        pr_empty = oe.probe_pending_work(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
            check_inbox=False,
        )
        self.assertTrue(pr_empty["ok"])
        self.assertFalse(pr_empty["should_run"])
        self.assertFalse((self.user_dir / "runtime" / "optimizer_workpack.json").is_file())

        # 3. notify_maintainer_blocked registra su SQLite temporaneo + bacheca locale (senza Toast)
        db_p = self.user_dir / "runtime" / "test_watcher.sqlite"
        nb = oe.notify_maintainer_blocked(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            title="Test blocco Corsia Gialla",
            body="Proposta su engine_auto_update.py in attesa",
            details="Vedi OTTIMIZZAZIONI_APPLICATE.md",
            send_toast=False,
            state_db=db_p,
        )
        self.assertTrue(nb["ok"])
        self.assertIsNotNone(nb["event_id"])
        self.assertTrue(nb["bacheca_written"])
        bacheca_file = self.user_dir / "notifiche" / "notifica_bacheca_agente_locale.md"
        self.assertTrue(bacheca_file.is_file())
        self.assertIn("Test blocco Corsia Gialla", bacheca_file.read_text(encoding="utf-8"))

    def test_v21_watcher_auto_optimizer_schedule_and_dry_run(self):
        watcher_dir = WORKSPACE_DIR / "tools" / "watcher"
        if str(watcher_dir) not in sys.path:
            sys.path.insert(0, str(watcher_dir))
        import backoffice_watcher as bw
        from datetime import datetime, timezone

        cfg = {
            "enabled": True,
            "interval_hours": 72,
            "preferred_hour_start": 9,
            "preferred_hour_end": 20,
            "model": "pro",
        }
        now_ok = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
        now_night = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)

        # Prima esecuzione senza baseline -> init_first_seen
        due0, r0 = bw.should_run_scheduled_auto_optimizer(cfg, {}, now_dt=now_ok)
        self.assertFalse(due0)
        self.assertEqual(r0, "init_first_seen")

        # Fuori fascia oraria -> False
        due_n, r_n = bw.should_run_scheduled_auto_optimizer(cfg, {"last_success_at": "2026-12-01T10:00:00Z"}, now_dt=now_night)
        self.assertFalse(due_n)
        self.assertEqual(r_n, "outside_preferred_hours")

        # Meno di 72h -> waiting_interval
        due_w, r_w = bw.should_run_scheduled_auto_optimizer(cfg, {"last_success_at": "2026-12-13T10:00:00Z"}, now_dt=now_ok)
        self.assertFalse(due_w)
        self.assertTrue(r_w.startswith("waiting_interval"))

        # Oltre 72h -> due
        due_y, r_y = bw.should_run_scheduled_auto_optimizer(cfg, {"last_success_at": "2026-12-10T10:00:00Z"}, now_dt=now_ok)
        self.assertTrue(due_y)
        self.assertEqual(r_y, "due")

        # Dry run su brain vuoto -> skipped nothing_pending
        dr = bw.run_auto_optimizer_batch(
            user_root=self.user_dir,
            dry_run=True,
            force=True,
            brain_dir=self.brain_dir,
            check_inbox=False,
        )
        self.assertTrue(dr["ok"])
        self.assertTrue(dr.get("skipped"))
        self.assertEqual(dr.get("reason"), "nothing_pending")

    def test_v22_agents_md_always_yellow_diff_sanitize_release_meta_and_analyze_bundle(self):
        import optimizer_engine as oe

        # 1. AGENTS.md sempre in Corsia Gialla anche se piccolo (< 22000 B)
        (self.engine_dir / "AGENTS.md").write_text("# Small Hub\n", encoding="utf-8")
        ag_risk = oe.classify_target_paths(["AGENTS.md"], engine_root=self.engine_dir)
        self.assertEqual(ag_risk["lane"], "yellow")
        self.assertIn("AGENTS.md", ag_risk["yellow_paths"])

        # 2. get_git_info legge .engine_release_meta.json (source_main_commit)
        (self.engine_dir / ".engine_release_meta.json").write_text(
            json.dumps({"schema_version": "1.0", "source_main_commit": "deadbeef1234567890", "published_at": "2026-12-17T10:00:00Z"}),
            encoding="utf-8",
        )
        ginfo = oe.get_git_info(self.engine_dir)
        self.assertEqual(ginfo.get("source_main_commit"), "deadbeef1234567890")

        # 3. sanitize_diff_text preserva contesto/rimozioni (-) e sanitizza solo (+)
        #    audit_bundle_dir non fallisce sui (-) con percorsi hardcoded
        b_res = oe.init_bundle(engine_root=self.engine_dir, user_root=self.user_dir)
        bdir = Path(b_res["bundle_dir"])
        p1 = bdir / "proposals" / "PROP-01-demo-tool"
        p1.mkdir(parents=True, exist_ok=True)
        (p1 / "PROPOSAL.md").write_text(
            "# PROP-01: Demo tool\n- **kind**: `tool_patch`\n- **target_path**: `tools/demo_tool.py`\n- **severity**: `medium`\n- **occurrences**: `1`\n",
            encoding="utf-8",
        )
        raw_diff = (
            "--- a/tools/demo_tool.py\n"
            "+++ b/tools/demo_tool.py\n"
            "@@ -1,3 +1,4 @@\n"
            " def run():\n"
            "-    old_path = 'C:\\\\Users\\\\info\\\\test'\n"
            "+    new_flag = '--my-new-flag'\n"
            "+    contact = 'mario.rossi@example.com'\n"
            "     return True\n"
        )
        (p1 / "patch.diff").write_text(raw_diff, encoding="utf-8")

        # Micro-fix su docs_sidecar.py ora è Corsia Verde (bugfix / prevenzione errori)
        ds_risk = oe.classify_target_paths(["docs_sidecar.py", "calendar_tool.py"], engine_root=self.engine_dir)
        self.assertEqual(ds_risk["lane"], "green")

        p2 = bdir / "proposals" / "PROP-02-mixed-yellow"
        p2.mkdir(parents=True, exist_ok=True)
        (p2 / "PROPOSAL.md").write_text(
            "# PROP-02: Mixed\n- **kind**: `tool_patch`\n- **target_path**: `calendar_tool.py`\n- **severity**: `medium`\n- **occurrences**: `1`\n",
            encoding="utf-8",
        )
        (p2 / "patch.diff").write_text(
            "--- a/calendar_tool.py\n+++ b/calendar_tool.py\n@@ -1,1 +1,2 @@\n+# ok\n"
            "--- a/tools/credentials_manager.py\n+++ b/tools/credentials_manager.py\n@@ -1,1 +1,2 @@\n+# yellow\n",
            encoding="utf-8",
        )

        pk = oe.pack_bundle(bdir, engine_root=self.engine_dir, user_root=self.user_dir, sanitize=True)
        self.assertTrue(pk["ok"])
        self.assertTrue(pk["privacy_audit"]["passed"], pk["privacy_audit"])
        packed_diff = (p1 / "patch.diff").read_text(encoding="utf-8")
        self.assertIn("-    old_path = 'C:\\\\Users\\\\info\\\\test'", packed_diff)
        self.assertNotIn("mario.rossi@example.com", packed_diff)

        mf = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf.get("source_main_commit"), "deadbeef1234567890")

        # 4. analyze_bundle rileva blocco atomico Giallo su PROP-02 e simboli/anchor su PROP-01
        (self.engine_dir / "tools").mkdir(parents=True, exist_ok=True)
        (self.engine_dir / "tools" / "demo_tool.py").write_text(
            "def run():\n    # refactored line\n    return True\n",
            encoding="utf-8",
        )
        ab = oe.analyze_bundle(bdir, engine_root=self.engine_dir)
        self.assertTrue(ab["ok"])
        self.assertEqual(ab["proposals_count"], 2)
        by_id = {x["id"]: x for x in ab["proposals"]}
        self.assertEqual(by_id["PROP-01"]["lane"], "green")
        self.assertEqual(by_id["PROP-01"]["recommended_action"], "GREEN_SEMANTIC_PORT")
        f_demo = by_id["PROP-01"]["files"][0]
        self.assertIn("--my-new-flag", f_demo["missing_symbols"])
        self.assertEqual(by_id["PROP-02"]["lane"], "yellow")
        self.assertTrue(by_id["PROP-02"]["is_mixed_proposal"])
        self.assertEqual(by_id["PROP-02"]["recommended_action"], "YELLOW_ATOMIC_BLOCK")
        self.assertIn("tools/credentials_manager.py", by_id["PROP-02"]["yellow_paths"])

    def test_v23_large_patch_promoted_to_yellow_and_min_friction_probe(self) -> None:
        import optimizer_engine as oe  # type: ignore

        # 1. Una patch > 150 righe su file altrimenti Verde viene promossa in Corsia Gialla
        bdir = self.user_dir / "manutentore" / "engine_proposals" / "OPT-LARGE-TEST"
        p_large = bdir / "proposals" / "PROP-01-big-feature"
        p_large.mkdir(parents=True, exist_ok=True)
        (bdir / "manifest.json").write_text(
            json.dumps({"bundle_id": "OPT-LARGE-TEST", "client_alias": "cli-test"}),
            encoding="utf-8",
        )
        (p_large / "PROPOSAL.md").write_text(
            "# Big Feature\n- kind: tool_patch\n- target_path: tools/demo_big.py\n- severity: medium\n",
            encoding="utf-8",
        )
        big_lines = "\n".join(f"+    x_{i} = {i}" for i in range(160))
        (p_large / "patch.diff").write_text(
            "--- a/tools/demo_big.py\n+++ b/tools/demo_big.py\n@@ -1,1 +1,161 @@\n def f():\n"
            + big_lines
            + "\n",
            encoding="utf-8",
        )
        (self.engine_dir / "tools").mkdir(parents=True, exist_ok=True)
        (self.engine_dir / "tools" / "demo_big.py").write_text("def f():\n    pass\n", encoding="utf-8")

        ab = oe.analyze_bundle(bdir, engine_root=self.engine_dir)
        self.assertTrue(ab["ok"])
        prop = ab["proposals"][0]
        self.assertTrue(prop["is_large_patch"])
        self.assertEqual(prop["lane"], "yellow")
        self.assertEqual(prop["recommended_action"], "YELLOW_LARGE_PATCH")

        # 1b. Una patch distruttiva (eliminazione file +++ /dev/null) su file altrimenti Verde va in Corsia Gialla
        bdir_del = self.user_dir / "manutentore" / "engine_proposals" / "OPT-DESTR-TEST"
        p_del = bdir_del / "proposals" / "PROP-01-delete-tool"
        p_del.mkdir(parents=True, exist_ok=True)
        (bdir_del / "manifest.json").write_text(
            json.dumps({"bundle_id": "OPT-DESTR-TEST", "client_alias": "cli-test"}),
            encoding="utf-8",
        )
        (p_del / "PROPOSAL.md").write_text(
            "# Delete Tool\n- kind: tool_patch\n- target_path: tools/demo_big.py\n- severity: medium\n",
            encoding="utf-8",
        )
        (p_del / "patch.diff").write_text(
            "--- a/tools/demo_big.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-def f():\n-    pass\n",
            encoding="utf-8",
        )
        ab_del = oe.analyze_bundle(bdir_del, engine_root=self.engine_dir)
        self.assertTrue(ab_del["ok"])
        prop_del = ab_del["proposals"][0]
        self.assertTrue(prop_del["is_destructive_patch"])
        self.assertEqual(prop_del["lane"], "yellow")
        self.assertEqual(prop_del["recommended_action"], "YELLOW_DESTRUCTIVE_PATCH")

        # 2. probe_pending_work(..., min_friction=5) ignora chat pulite / a basso attrito
        low_conv = self.brain_dir / "conv-low-friction-1" / ".system_generated" / "logs"
        low_conv.mkdir(parents=True, exist_ok=True)
        (low_conv / "transcript.jsonl").write_text(
            json.dumps({"type": "USER_INPUT", "content": "Ciao, apri il documento."}) + "\n"
            + json.dumps({"type": "PLANNER_RESPONSE", "content": "Fatto."}) + "\n",
            encoding="utf-8",
        )
        pr = oe.probe_pending_work(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            brain_dir=self.brain_dir,
            check_inbox=False,
            min_friction=5,
        )
        self.assertTrue(pr["ok"])
        self.assertEqual(pr["actionable_local_count"], 0)

    def test_yellow_lane_review_context_decision_and_bacheca_cleanup(self) -> None:
        import optimizer_engine as oe  # type: ignore

        inbox_dir = self.engine_dir / "Manutentore" / "engine_proposals_inbox"
        bdir = inbox_dir / "OPT-20261217-101010-abcd"
        pdir = bdir / "proposals" / "PROP-03-calendar-fallback"
        pdir.mkdir(parents=True, exist_ok=True)
        (bdir / "manifest.json").write_text(
            json.dumps({
                "bundle_id": "OPT-20261217-101010-abcd",
                "client_alias": "cli-test01",
                "maintainer_status": "pending",
                "proposals": [{
                    "id": "PROP-03",
                    "folder": "PROP-03-calendar-fallback",
                    "title": "PROP-03: Fallback token Calendar",
                    "kind": "tool_patch",
                    "target_path": "calendar_tool.py",
                    "severity": "medium",
                    "occurrences": 2,
                }],
            }),
            encoding="utf-8",
        )
        (pdir / "PROPOSAL.md").write_text(
            "# PROP-03: Sintesi AGENTS.md\n\n## Diagnosi\nIl file AGENTS.md si avvicina al limite di dimensione.\n\n"
            "## Modifica Proposta\nSintetizza la sezione regole mantenendo i trigger.\n\n## Verifica Consigliata\nControlla i byte.\n",
            encoding="utf-8",
        )
        (pdir / "patch.diff").write_text(
            "--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -1,1 +1,2 @@\n+# sintesi\n"
            "--- a/calendar_tool.py\n+++ b/calendar_tool.py\n@@ -1,1 +1,2 @@\n+# ok\n",
            encoding="utf-8",
        )

        # 1. Estrazione legacy da summary/details senza bundle_id/proposal_id espliciti
        ctx = oe.resolve_proposal_review_context(
            self.engine_dir,
            title="Ottimizzazione: azione richiesta (PROP-03 Corsia Gialla)",
            summary="Nel bundle OPT-20261217-101010-abcd PROP-03 bloccata in Corsia Gialla.",
            details="Target PROP-03-calendar-fallback: AGENTS.md + calendar_tool.py.",
        )
        self.assertEqual(ctx["kind"], "yellow_proposal")
        self.assertEqual(ctx["bundle_id"], "OPT-20261217-101010-abcd")
        self.assertEqual(ctx["proposal_id"], "PROP-03")
        self.assertTrue(ctx["can_approve"])
        self.assertIn("AGENTS.md", ctx["yellow_paths"])
        self.assertIn("calendar_tool.py", ctx["green_paths"])
        self.assertIn("limite di dimensione", ctx["problem_summary"])
        self.assertIn("Sintetizza la sezione regole", ctx["fix_summary"])
        self.assertNotIn("Verifica Consigliata", ctx["fix_summary"])
        self.assertIn("AGENTS.md", ctx["block_reason"])

        # 2. notify_maintainer_blocked salva optimizer_review nel payload SQLite e bacheca
        db_path = self.user_dir / "runtime" / "test_watcher_state.sqlite"
        bacheca_file = self.user_dir / "notifiche" / "notifica_bacheca_agente_locale.md"
        bacheca_file.parent.mkdir(parents=True, exist_ok=True)
        bacheca_file.write_text("- **[2026-12-17 10:00 UTC]** Altra notifica importante da conservare\n", encoding="utf-8")

        nb = oe.notify_maintainer_blocked(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            title="Ottimizzazione: azione richiesta (PROP-03 Corsia Gialla)",
            body="Bloccata PROP-03 nel bundle OPT-20261217-101010-abcd.",
            bundle_id="OPT-20261217-101010-abcd",
            proposal_id="PROP-03",
            send_toast=False,
            state_db=db_path,
        )
        self.assertTrue(nb["ok"])
        ev_id = int(nb["event_id"])

        # 3. record_decision_result aggiorna opt_decision, manifest.json e pulisce SOLO la riga SYS-004
        rd = oe.record_decision_result(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            event_id=ev_id,
            status="rejected",
            message="Scartata dal Manutentore.",
            note="Non serve piu",
            bundle_id="OPT-20261217-101010-abcd",
            proposal_id="PROP-03",
            state_db=db_path,
        )
        self.assertTrue(rd["ok"])
        self.assertEqual(rd["opt_decision"]["status"], "rejected")
        bacheca_after = bacheca_file.read_text(encoding="utf-8")
        self.assertIn("Altra notifica importante da conservare", bacheca_after)
        self.assertNotIn("[SYS-004 Ottimizzazione]", bacheca_after)

        # 4. analyze_bundle marca la proposta decisa come SKIP_ALREADY_DECIDED
        ab = oe.analyze_bundle(bdir, engine_root=self.engine_dir)
        self.assertEqual(ab["proposals"][0]["recommended_action"], "SKIP_ALREADY_DECIDED")
        self.assertEqual(ab["proposals"][0]["maintainer_decision"]["status"], "rejected")

    def test_notify_maintainer_blocked_and_decision_without_state_db(self) -> None:
        """Regressione: state_store.get_default_state_db deve esistere quando state_db=None."""
        import optimizer_engine as oe  # type: ignore

        nb = oe.notify_maintainer_blocked(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            title="Ottimizzazione automatica rimandata (repo non pulito)",
            body="Branch 'main', 2 file modificati.",
            send_toast=False,
            write_bacheca=False,
        )
        self.assertTrue(nb["ok"])
        self.assertEqual(nb["event_error"], "")
        self.assertIsNotNone(nb["event_id"])
        default_db = self.user_dir / "runtime" / "watcher_state.sqlite"
        self.assertTrue(default_db.is_file())

        rd = oe.record_decision_result(
            engine_root=self.engine_dir,
            user_root=self.user_dir,
            event_id=int(nb["event_id"]),
            status="approved",
            message="Approvata.",
        )
        self.assertTrue(rd["ok"])
        self.assertEqual(rd["opt_decision"]["status"], "approved")


if __name__ == "__main__":
    unittest.main()
