#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test suite autonoma (stdlib unittest) per:
- requirements.txt & setup_backoffice_env.py install-deps/status
- workspace_paths helper procedure/auto + runtime/auto_proc_staging
- auto_procedure_manager.py: filtro chat banali, 3-peat trigger, snapshot integrali
  sanitizzati in cartella isolata, validazione PROCEDURA.md, registrazione in
  INDICE_AUTO.md + sezione separata di <USER_ROOT>/AGENTS.md, archiviazione staging
- Integrazione end-to-end con memory_manager (zero contaminazione indice dallo staging
  + indicizzazione [AUTO_PROC] finale) e backoffice_watcher auto-procedures-build --dry-run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import workspace_paths  # noqa: E402
import memory_manager  # noqa: E402
import auto_procedure_manager as apm  # noqa: E402
import backoffice_watcher  # noqa: E402
import rule_engine  # noqa: E402


def _make_transcript(brain_dir: Path, conv_id: str, records: list) -> Path:
    log_p = brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    log_p.parent.mkdir(parents=True, exist_ok=True)
    with open(log_p, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return log_p


def _rich_records(user_text: str, secret_in_err: str = "") -> list:
    recs = [
        {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T10:00:00Z", "content": user_text},
        {
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-03T10:01:00Z",
            "content": "Provo a esportare il CSV col separatore virgola.",
            "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python export_csv.py --sep ,"}}],
        },
        {
            "type": "GENERIC",
            "status": "ERROR",
            "created_at": "2026-12-03T10:01:05Z",
            "content": f"Command exited with code 1: formato non accettato dal portale {secret_in_err}",
        },
        {
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-03T10:02:00Z",
            "content": "Riprovo con separatore punto e virgola e UTF-8 BOM.",
            "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python export_csv.py --sep ; --bom"}}],
        },
    ]
    return recs


class TestAutoProceduresAndSetup(unittest.TestCase):
    def test_requirements_txt_and_setup_install_deps_dry_run(self):
        req_file = ENGINE_ROOT / "requirements.txt"
        self.assertTrue(req_file.is_file())
        req_txt = req_file.read_text(encoding="utf-8").lower()
        for pkg in ("fastembed", "onnxruntime", "numpy", "pymupdf", "python-docx", "openpyxl"):
            self.assertIn(pkg, req_txt)

        proc = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "setup_backoffice_env.py"), "install-deps", "--dry-run", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertTrue(data["requirements_exists"])
        self.assertTrue(data["warmup_memory_model"])

    def test_workspace_paths_auto_proc_helpers(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            self.assertEqual(workspace_paths.get_user_auto_procedures_dir(user_root=u_root), u_root / "procedure" / "auto")
            self.assertEqual(workspace_paths.get_indice_auto_md(user_root=u_root), u_root / "procedure" / "auto" / "INDICE_AUTO.md")
            self.assertEqual(workspace_paths.get_auto_proc_staging_dir(user_root=u_root), u_root / "runtime" / "auto_proc_staging")

    def test_three_peat_trigger_staging_isolation_and_finalize_build(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            u_root.mkdir(parents=True)
            (u_root / "AGENTS.md").write_text(
                "# Contesto Utente\n\n## 📋 Procedure Aziendali Personalizzate\n- PROC-001 manuale\n",
                encoding="utf-8",
            )

            # 0. Chat banale (1 turno, 0 tool, 0 errori) -> scartata
            _make_transcript(
                brain_dir,
                "conv_trivial",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:00:00Z", "content": "Ciao come va?"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:00:05Z", "content": "Tutto bene!"},
                ],
            )
            r_triv = apm.record_candidate(
                u_root,
                conv_id="conv_trivial",
                cluster_id="pat_saluti",
                title="Saluti",
                keywords=["saluti"],
                brain_dir=brain_dir,
            )
            self.assertEqual(r_triv["action"], "skipped_trivial")

            # 1a, 2a, 3a chat distinte dello stesso lavoro (con segreto dentro errore da redattare!)
            _make_transcript(brain_dir, "conv_csv_1", _rich_records("Esporta CSV fatture per portale dogana mese ottobre", "password=Segreto123!"))
            _make_transcript(brain_dir, "conv_csv_2", _rich_records("Prepara CSV fatture portale dogana novembre", "sk-1234567890abcdefghij"))
            _make_transcript(brain_dir, "conv_csv_3", _rich_records("Genera export CSV fatture dogana dicembre", "IBAN IT23G0760102200000067386565"))

            # 1a occorrenza -> tracking (count=1)
            r1 = apm.record_candidate(
                u_root,
                conv_id="conv_csv_1",
                cluster_id="export_csv_dogana",
                title="Export CSV Fatture Dogana",
                keywords=["csv", "fatture", "dogana", "export"],
                friction_notes="Serve sep=';' e UTF-8 BOM",
                brain_dir=brain_dir,
                threshold=3,
            )
            self.assertEqual(r1["action"], "recorded")
            self.assertEqual(r1["count"], 1)
            self.assertEqual(r1["status"], "tracking")
            self.assertFalse(r1["triggered"])

            # Verifica sanitizzazione nello snapshot integrale salvato in staging
            snap1_txt = Path(r1["snapshot_file"]).read_text(encoding="utf-8")
            self.assertNotIn("Segreto123!", snap1_txt)
            self.assertIn("export_csv.py --sep ; --bom", snap1_txt)

            # Dedup stesso conv_id non incrementa
            r1_dup = apm.record_candidate(
                u_root,
                conv_id="conv_csv_1",
                cluster_id="export_csv_dogana",
                title="Export CSV Fatture Dogana",
                keywords=["csv", "fatture", "dogana"],
                brain_dir=brain_dir,
                threshold=3,
            )
            self.assertEqual(r1_dup["action"], "duplicate_conv")
            self.assertEqual(r1_dup["count"], 1)

            # 2a occorrenza con cluster_id leggermente diverso ma keyword simili -> accorpata via Jaccard!
            r2 = apm.record_candidate(
                u_root,
                conv_id="conv_csv_2",
                cluster_id="csv_portale_dogana",
                title="CSV Fatture Portale Dogana",
                keywords=["csv", "fatture", "dogana", "export"],
                brain_dir=brain_dir,
                threshold=3,
            )
            self.assertEqual(r2["cluster_id"], r1["cluster_id"])
            self.assertEqual(r2["count"], 2)
            self.assertEqual(r2["status"], "tracking")

            # Verifica isolamento: staging NON finisce in memory_index.sqlite!
            memory_manager.rebuild_index(u_root, use_vectors=False)
            rec_before = memory_manager.build_recall_packet(u_root, prompt="export_csv.py --sep ; --bom", use_vectors=False)
            self.assertEqual(rec_before["text"], "EMPTY")

            # 3a occorrenza via memory_manager.apply_digest -> scatta ready_to_build!
            dig_res = memory_manager.apply_digest(
                {
                    "episodes": [
                        {"conv_id": "conv_csv_3", "date": "2026-12-03", "status": "DONE", "summary": "Export CSV dogana dicembre"},
                    ],
                    "procedure_candidates": [
                        {
                            "conv_id": "conv_csv_3",
                            "cluster_id": r1["cluster_id"],
                            "title": "Export CSV Fatture Dogana",
                            "keywords": ["csv", "fatture", "dogana", "export"],
                            "friction_notes": "Evitare virgola, usare subito --sep ; --bom",
                        }
                    ],
                },
                user_root=u_root,
                use_vectors=False,
                brain_dir=brain_dir,
                auto_proc_threshold=3,
            )
            self.assertEqual(dig_res["procedure_candidates_recorded"], 1)
            self.assertIn(r1["cluster_id"], dig_res["ready_to_build_clusters"])

            # Verifica Watcher auto-procedures-build --dry-run
            w_dry = backoffice_watcher.run_auto_procedure_builder_batch(user_root=u_root, dry_run=True)
            self.assertTrue(w_dry["ok"])
            self.assertTrue(w_dry["dry_run"])
            self.assertEqual(w_dry["next_proc_id"], "APROC-001")
            self.assertEqual(len(w_dry["snapshot_files"]), 3)

            # Validazione negativa: PROCEDURA.md con segreto viene rifiutata
            proc_dir = workspace_paths.get_user_auto_procedures_dir(user_root=u_root) / "APROC-001-export-csv-dogana"
            proc_dir.mkdir(parents=True, exist_ok=True)
            (proc_dir / "PROCEDURA.md").write_text(
                "# Export CSV\n## Trigger\ncsv dogana\n## Flusso\nUsa password=LeakedPassword999\n" + ("x" * 100),
                encoding="utf-8",
            )
            bad_fin = apm.finalize_build(
                u_root,
                cluster_id=r1["cluster_id"],
                proc_id="APROC-001",
                proc_dir=proc_dir,
                title="Export CSV Fatture Dogana",
                triggers="export csv dogana, fatture dogana",
                use_vectors=False,
            )
            self.assertFalse(bad_fin["ok"])

            # Validazione positiva: PROCEDURA.md pulita -> registrata in INDICE_AUTO + AGENTS.md + archivio + recall [AUTO_PROC]
            (proc_dir / "PROCEDURA.md").write_text(
                "# APROC-001: Export CSV Fatture Dogana\n\n"
                "> 🤖 **Procedura Auto-Appresa**: v1.0 | Origine: 3 sessioni | Categoria: Auto-Appresa\n\n"
                "## Trigger & Quando usarla\n"
                "- Esporta CSV fatture per portale dogana, prepara CSV dogana.\n\n"
                "## Flusso Ottimale Consolidato\n"
                "1. Esegui `python export_csv.py --sep ; --bom`.\n\n"
                "## Trappole & Errori da Evitare\n"
                "- NON usare `--sep ,`: il portale dogana rifiuta il formato senza punto e virgola e BOM.\n",
                encoding="utf-8",
            )
            ok_fin = apm.finalize_build(
                u_root,
                cluster_id=r1["cluster_id"],
                proc_id="APROC-001",
                proc_dir=proc_dir,
                title="Export CSV Fatture Dogana",
                triggers="export csv dogana, fatture dogana",
                summary="Export CSV con separatore ';' e BOM UTF-8",
                use_vectors=False,
            )
            self.assertTrue(ok_fin["ok"])
            self.assertTrue(ok_fin["agents_md_updated"])
            self.assertTrue(ok_fin["archived_snapshots"])
            self.assertTrue((proc_dir / "origin_meta.json").is_file())

            # Controlla sezione separata in <USER_ROOT>/AGENTS.md senza intaccare PROC-001 manuale
            agents_txt = (u_root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("PROC-001 manuale", agents_txt)
            self.assertIn(apm.AUTO_SECTION_HEADER, agents_txt)
            self.assertIn("APROC-001", agents_txt)

            # Controlla INDICE_AUTO.md
            idx_txt = workspace_paths.get_indice_auto_md(user_root=u_root).read_text(encoding="utf-8")
            self.assertIn("APROC-001", idx_txt)

            # Controlla archiviazione snapshot fuori da clusters/
            staging = workspace_paths.get_auto_proc_staging_dir(user_root=u_root)
            self.assertFalse((staging / "clusters" / r1["cluster_id"]).exists())
            self.assertTrue((staging / "archive" / r1["cluster_id"]).is_dir())

            # Controlla recall memoria trova [AUTO_PROC] APROC-001!
            rec_after = memory_manager.build_recall_packet(u_root, prompt="devo esportare il csv per la dogana", use_vectors=False)
            self.assertIn("[AUTO_PROC]", rec_after["text"])
            self.assertIn("APROC-001", rec_after["text"])

    def test_watcher_rule_engine_merges_auto_procedures(self):
        with tempfile.TemporaryDirectory() as td:
            rp = Path(td) / "watcher_rules.json"
            rp.write_text(json.dumps({"auto_procedures": {"trigger_threshold": 4}}), encoding="utf-8")
            cfg = rule_engine.load_watcher_rules(rp)
            self.assertEqual(cfg["auto_procedures"]["trigger_threshold"], 4)
            self.assertTrue(cfg["auto_procedures"]["enabled"])
            self.assertEqual(cfg["auto_procedures"]["builder_model"], "pro")

            # Default threshold is now 2
            cfg_def = rule_engine.load_watcher_rules(Path(td) / "missing_rules.json")
            self.assertEqual(cfg_def["auto_procedures"]["trigger_threshold"], 2)

    def test_default_threshold_two_triggers_on_second_occurrence_and_dismiss(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            u_root.mkdir(parents=True)
            _make_transcript(brain_dir, "conv_a1", _rich_records("Controlla listino fornitore Alfa gennaio"))
            _make_transcript(brain_dir, "conv_a2", _rich_records("Controlla listino fornitore Alfa febbraio"))

            r1 = apm.record_candidate(
                u_root,
                conv_id="conv_a1",
                cluster_id="listino_alfa",
                title="Controllo Listino Alfa",
                keywords=["listino", "fornitore", "alfa"],
                brain_dir=brain_dir,
            )
            self.assertEqual(r1["threshold"], 2)
            self.assertEqual(r1["status"], "tracking")

            r2 = apm.record_candidate(
                u_root,
                conv_id="conv_a2",
                cluster_id="listino_alfa",
                title="Controllo Listino Alfa",
                keywords=["listino", "fornitore", "alfa"],
                brain_dir=brain_dir,
            )
            self.assertEqual(r2["action"], "triggered_ready_to_build")
            self.assertEqual(r2["status"], "ready_to_build")
            self.assertTrue(r2["triggered"])

            dis = apm.dismiss_cluster(u_root, r2["cluster_id"], reason="promoted_to_engine")
            self.assertTrue(dis["ok"])
            self.assertEqual(dis["status"], "dismissed")
            self.assertEqual(apm.get_ready_clusters(u_root), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
