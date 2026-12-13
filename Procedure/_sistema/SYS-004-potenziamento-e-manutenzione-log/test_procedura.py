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


if __name__ == "__main__":
    unittest.main()
