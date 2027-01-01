#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test suite autonoma (stdlib unittest) per Step 1:
- workspace_paths memory helpers
- todo_manager auto_chat_loop (sync_to_keep=False + promote-keep)
- memory_manager: sanitizzazione anti-PII, knowledge explicit/inferred/pinned/supersede,
  piramide 7g/4s/M, scanner 0-token, recall FTS5 + Alias + MEMO + ToDo,
  Hybrid Vector Search reale (fastembed intfloat/multilingual-e5-small),
  backoffice_watcher memory-digest --dry-run.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import workspace_paths  # noqa: E402
import todo_manager  # noqa: E402
import memory_manager  # noqa: E402
import backoffice_watcher  # noqa: E402
import rule_engine  # noqa: E402


def _make_fake_transcript(brain_dir: Path, conv_id: str, records: list, mtime: float | None = None) -> Path:
    log_path = brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if mtime is not None:
        os.utime(log_path, (mtime, mtime))
    return log_path


def _iso_utc(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_recent_ts(now_ts: float, offset_seconds: int = 60) -> float:
    """Restituisce un timestamp recente sicuramente nella stessa data locale di now_ts."""
    now_local = datetime.datetime.fromtimestamp(now_ts).astimezone()
    midnight_ts = now_local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return min(now_ts, max(midnight_ts + 1.0, now_ts - float(offset_seconds)))


class TestMemoryManagerStep1(unittest.TestCase):
    def test_workspace_paths_memory_helpers(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            self.assertEqual(workspace_paths.get_user_memory_dir(user_root=u_root), u_root / "memory")
            self.assertEqual(workspace_paths.get_memory_timeline_path(user_root=u_root), u_root / "memory" / "timeline.json")
            self.assertEqual(workspace_paths.get_memory_knowledge_path(user_root=u_root), u_root / "memory" / "knowledge.json")
            self.assertEqual(workspace_paths.get_memory_episodes_archive_path(user_root=u_root), u_root / "memory" / "episodes_archive.jsonl")
            self.assertEqual(workspace_paths.get_memory_index_db(user_root=u_root), u_root / "data" / "indices" / "memory_index.sqlite")

    def test_todo_manager_auto_chat_loop_does_not_pollute_keep(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            u_root.mkdir(parents=True)
            prov = todo_manager.LocalJsonTodoProvider(user_root=u_root, config=dict(todo_manager.DEFAULT_CONFIG))

            res_loop = prov.add(
                title="Completare bozza offerta Rossi Srl",
                category="preventivi",
                origin="auto_chat_loop",
                conv_id="conv_rossi_1",
                entity="Rossi Srl",
                files=["work://Preventivi/Rossi.pdf"],
            )
            self.assertTrue(res_loop["ok"])
            self.assertEqual(res_loop["item"]["origin"], "auto_chat_loop")
            self.assertFalse(res_loop["item"]["sync_to_keep"])
            self.assertEqual(res_loop["item"]["sync_status"], "local_only")

            st = todo_manager.get_remote_bridge_status(user_root=u_root)
            self.assertEqual(st["unsynced_keep_count"], 0)
            sync_res = prov.sync_all_to_keep(only_pending=True)
            self.assertTrue(sync_res.get("skipped"))

            loops = prov.list_items(status_filter="open", origin="auto_chat_loop")
            self.assertEqual(len(loops), 1)
            self.assertEqual(loops[0]["entity"], "Rossi Srl")
            self.assertEqual(prov.list_items(status_filter="open", origin="user_explicit"), [])

            prom = prov.promote_to_keep(res_loop["item"]["id"])
            self.assertTrue(prom["ok"])
            self.assertEqual(prom["item"]["origin"], "user_explicit")
            self.assertEqual(prom["item"]["sync_status"], "active_local")

    def test_sanitize_text_for_memory(self):
        raw = "Usa password=SuperSecret123 e Bearer abcdef1234567890 e sk-1234567890abcdefghij con IBAN IT23G0760102200000067386565"
        red_all = memory_manager.sanitize_text_for_memory(raw, redact_financial_ids=True)
        self.assertNotIn("SuperSecret123", red_all)
        self.assertNotIn("abcdef1234567890", red_all)
        self.assertNotIn("sk-1234567890abcdefghij", red_all)
        self.assertNotIn("IT23G0760102200000067386565", red_all)
        self.assertIn("[REDACTED_IBAN]", red_all)

        red_exp = memory_manager.sanitize_text_for_memory("Targa scooter DP62839, api_key=segreto999", redact_financial_ids=False)
        self.assertIn("DP62839", red_exp)
        self.assertNotIn("segreto999", red_exp)

    def test_knowledge_lifecycle_pinned_promotion_supersede_and_memo(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            (u_root / "config").mkdir(parents=True)

            r1 = memory_manager.remember_item(
                u_root,
                value="Fattura sempre entro il 25 del mese",
                kind="preference",
                source="explicit",
                scope="entity",
                entity="Rossi Srl",
                key="scadenza_fattura",
                sync_memo=True,
            )
            self.assertEqual(r1["action"], "added")
            self.assertEqual(r1["item"]["confidence"], "pinned")
            self.assertTrue(r1["memo_synced"])
            memo_txt = workspace_paths.get_memo_md(user_root=u_root).read_text(encoding="utf-8")
            self.assertIn("Fattura sempre entro il 25 del mese", memo_txt)

            r_skip = memory_manager.remember_item(
                u_root,
                value="Fattura a fine trimestre",
                kind="preference",
                source="inferred",
                scope="entity",
                entity="Rossi Srl",
                key="scadenza_fattura",
                sync_memo=False,
            )
            self.assertTrue(r_skip["skipped_pinned"])

            r_inf1 = memory_manager.remember_item(
                u_root,
                value="Separa sempre manodopera e materiali",
                kind="preference",
                source="inferred",
                scope="domain",
                domain="preventivi",
                key="struttura_righe",
                conv_id="c1",
            )
            self.assertEqual(r_inf1["item"]["confidence"], "tentative")
            self.assertEqual(r_inf1["item"]["occurrences"], 1)

            r_inf2 = memory_manager.remember_item(
                u_root,
                value="Separa sempre manodopera e materiali",
                kind="preference",
                source="inferred",
                scope="domain",
                domain="preventivi",
                key="struttura_righe",
                conv_id="c2",
            )
            self.assertEqual(r_inf2["action"], "confirmed")
            self.assertEqual(r_inf2["item"]["confidence"], "confirmed")
            self.assertEqual(r_inf2["item"]["occurrences"], 2)

            r_sup = memory_manager.remember_item(
                u_root,
                value="Raggruppa materiali e manodopera a corpo",
                kind="preference",
                source="inferred",
                scope="domain",
                domain="preventivi",
                key="struttura_righe",
                conv_id="c3",
            )
            self.assertEqual(r_sup["action"], "superseded_and_added")
            kn = memory_manager.load_knowledge(u_root)
            old_item = next(x for x in kn["items"] if x["id"] == r_inf1["item"]["id"])
            self.assertEqual(old_item["status"], "superseded")
            self.assertEqual(old_item["superseded_by"], r_sup["item"]["id"])

            fg = memory_manager.forget_items(u_root, item_id=r_sup["item"]["id"])
            self.assertEqual(fg["deleted_count"], 1)

    def test_pyramid_compaction_and_archive_preservation(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            ref_date = datetime.date(2026, 12, 3)

            payload = {
                "episodes": [
                    {"conv_id": "c_recent", "date": "2026-12-01", "status": "DONE", "entities": ["Rossi Srl"], "summary": "Preventivo POSA €1200"},
                    {"conv_id": "c_week", "date": "2026-11-20", "status": "DONE", "entities": ["Bianchi"], "summary": "Fattura consulenza novembre"},
                    {"conv_id": "c_old", "date": "2026-10-12", "status": "DONE", "entities": ["Studio Trea"], "summary": "Invio F24 ottobre"},
                ],
                "knowledge_ops": [
                    {"kind": "alias", "scope": "global", "key": "il commercialista", "value": "Studio Trea (e.predonzani@studiotrea.net)", "aliases": ["commercialista"]},
                ],
                "todo_ops": [
                    {"action": "open_loop", "title": "Inviare bozza Rossi Srl", "entity": "Rossi Srl", "conv_id": "c_recent"},
                ],
            }

            res = memory_manager.apply_digest(payload, user_root=u_root, use_vectors=False, reference_date=ref_date)
            self.assertTrue(res["ok"])
            self.assertEqual(res["episodes_added"], 3)
            self.assertEqual(res["todo_opened"], 1)

            tl = memory_manager.load_timeline(u_root)
            self.assertEqual([e["conv_id"] for e in tl["daily"]], ["c_recent"])
            self.assertEqual(len(tl["weekly"]), 1)
            self.assertIn("Bianchi", tl["weekly"][0]["entities"])
            self.assertEqual(len(tl["monthly"]), 1)
            self.assertEqual(tl["monthly"][0]["month"], "2026-10")

            arch = memory_manager.load_episodes_archive(u_root)
            self.assertEqual(len(arch), 3)

            rec = memory_manager.build_recall_packet(u_root, prompt="manda il solito al commercialista", use_vectors=False)
            self.assertFalse(rec["empty"])
            self.assertIn("Studio Trea", rec["text"])
            self.assertIn("[ALIAS]", rec["text"])

            rec_t = memory_manager.build_recall_packet(u_root, prompt="cosa abbiamo lasciato in sospeso ieri?", use_vectors=False)
            self.assertIn("[OPEN_TODO]", rec_t["text"])
            self.assertIn("Inviare bozza Rossi Srl", rec_t["text"])

            rec_empty = memory_manager.build_recall_packet(u_root, prompt="ricetta carbonara guanciale pecorino", use_vectors=False)
            self.assertEqual(rec_empty["text"], "EMPTY")

    def test_transcript_scanner_filters_and_today_activity(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            now_ts = time.time()
            old_idle = now_ts - 3600
            old_start_iso = _iso_utc(old_idle - 60)
            old_end_iso = _iso_utc(old_idle)
            active_ts = _today_recent_ts(now_ts, offset_seconds=60)
            active_start_iso = _iso_utc(_today_recent_ts(now_ts, offset_seconds=120))
            active_end_iso = _iso_utc(active_ts)

            _make_fake_transcript(
                brain_dir,
                "conv_good_1",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": old_start_iso, "content": "<USER_REQUEST>Prepara il preventivo per Bianchi Srl per installazione caldaia</USER_REQUEST>"},
                    {"type": "PLANNER_RESPONSE", "created_at": old_end_iso, "content": "Preventivo PREV-2026-0099 pronto in bozza.", "tool_calls": [{"name": "write_file", "args": {"Path": "work://Preventivi/Bianchi.pdf"}}]},
                ],
                mtime=old_idle,
            )
            _make_fake_transcript(
                brain_dir,
                "conv_digest_self",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": old_start_iso, "content": "[MEMORY_DIGEST] Distillazione silenziosa"},
                    {"type": "PLANNER_RESPONSE", "created_at": old_end_iso, "content": "{}"},
                ],
                mtime=old_idle,
            )
            _make_fake_transcript(
                brain_dir,
                "conv_maint",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": old_start_iso, "content": "Sono il manutentore, facciamo refactor di AGENTS.md"},
                    {"type": "PLANNER_RESPONSE", "created_at": old_end_iso, "content": "Fatto."},
                ],
                mtime=old_idle,
            )
            _make_fake_transcript(
                brain_dir,
                "conv_active_now",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": active_start_iso, "content": "Controlla le fatture ricevute oggi da Studio Trea"},
                    {"type": "PLANNER_RESPONSE", "created_at": active_end_iso, "content": "Trovate 2 fatture."},
                ],
                mtime=active_ts,
            )

            prep = memory_manager.prepare_digest(user_root=u_root, brain_dir=brain_dir, min_idle_minutes=20, now_ts=now_ts)
            self.assertEqual(prep["pending_count"], 1)
            self.assertEqual(prep["pending_sessions"][0]["conv_id"], "conv_good_1")
            self.assertEqual(prep["skipped_count"], 2)

            today_act = memory_manager.scan_today_activity(brain_dir=brain_dir, exclude_conv_id="conv_good_1")
            cids_today = [x["conv_id"] for x in today_act]
            self.assertIn("conv_active_now", cids_today)
            self.assertNotIn("conv_good_1", cids_today)
            self.assertNotIn("conv_digest_self", cids_today)
            self.assertNotIn("conv_maint", cids_today)

            w_res = backoffice_watcher.run_memory_digest_batch(user_root=u_root, dry_run=True, brain_dir=brain_dir)
            self.assertTrue(w_res["ok"])
            self.assertTrue(w_res["dry_run"])
            self.assertEqual(w_res["pending_count"], 1)

    def test_watcher_rule_engine_merges_memory_digest(self):
        with tempfile.TemporaryDirectory() as td:
            rules_path = Path(td) / "watcher_rules.json"
            rules_path.write_text(json.dumps({"memory_digest": {"interval_minutes": 45}}), encoding="utf-8")
            cfg = rule_engine.load_watcher_rules(rules_path)
            self.assertEqual(cfg["memory_digest"]["interval_minutes"], 45)
            self.assertTrue(cfg["memory_digest"]["enabled"])
            self.assertEqual(cfg["memory_digest"]["model"], "flash")
            self.assertEqual(cfg["memory_digest"]["lookback_days"], 7)

    def test_project_isolation_discover_and_cross_project_exclusion(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            u_root = root / "back-office-utente-test"
            e_root = root / "back-office-agents-suite"
            proj_dir = root / "projects"
            brain_dir = root / "brain"
            for d in (u_root, e_root, proj_dir, brain_dir):
                d.mkdir(parents=True)

            # 1. Progetto Back-Office principale (isWorkspaceOnly=True, monta u_root)
            (proj_dir / "proj-bo-main.json").write_text(
                json.dumps({
                    "id": "proj-bo-main",
                    "name": "Back-Office Suite",
                    "isWorkspaceOnly": True,
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": u_root.as_uri()}}]},
                }),
                encoding="utf-8",
            )
            # 2. Progetto Sidecar Watcher (deve essere escluso di default)
            (proj_dir / "proj-watcher-sc.json").write_text(
                json.dumps({
                    "id": "proj-watcher-sc",
                    "name": "Centro Notifiche Back-Office",
                    "sidecar": {"sidecarId": "backoffice_watcher"},
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": u_root.as_uri()}}]},
                }),
                encoding="utf-8",
            )
            # 3. Progetto estraneo (team-performance-hub)
            (proj_dir / "proj-foreign.json").write_text(
                json.dumps({
                    "id": "proj-foreign",
                    "name": "team-performance-hub",
                    "isWorkspaceOnly": True,
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": "file:///d:/Documenti/Sviluppo/Cuzzolin/team-performance-hub"}}]},
                }),
                encoding="utf-8",
            )

            pids = memory_manager.discover_backoffice_project_ids(
                user_root=u_root, engine_root=e_root, projects_dir=proj_dir
            )
            self.assertEqual(pids, ["proj-bo-main"])

            # Caso reale: progetto principale con isWorkspaceOnly=False + vecchio sidecar allegato
            # + ANTIGRAVITY_PROJECT_ID puntato al watcher sidecar -> DEVE comunque scegliere proj-bo-main!
            (proj_dir / "proj-bo-main.json").write_text(
                json.dumps({
                    "id": "proj-bo-main",
                    "name": "Back-Office agents suite",
                    "isWorkspaceOnly": False,
                    "sidecar": {"sidecarId": "test_event_trigger"},
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": f"file:///{str(u_root).replace(chr(92), '/')}"}}]},
                }),
                encoding="utf-8",
            )
            (proj_dir / "proj-watcher.json").write_text(
                json.dumps({
                    "id": "proj-watcher",
                    "name": "Centro Notifiche Back-Office",
                    "isWorkspaceOnly": False,
                    "sidecar": {"sidecarId": "backoffice_watcher"},
                    "projectResources": {"resources": [{"gitFolder": {"folderUri": f"file:///{str(u_root).replace(chr(92), '/')}"}}]},
                }),
                encoding="utf-8",
            )
            prev_env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID")
            try:
                os.environ["ANTIGRAVITY_PROJECT_ID"] = "proj-watcher"
                pids_from_sidecar = memory_manager.discover_backoffice_project_ids(
                    user_root=u_root, engine_root=e_root, projects_dir=proj_dir
                )
                self.assertEqual(pids_from_sidecar, ["proj-bo-main"])
            finally:
                if prev_env_pid is None:
                    os.environ.pop("ANTIGRAVITY_PROJECT_ID", None)
                else:
                    os.environ["ANTIGRAVITY_PROJECT_ID"] = prev_env_pid

            # Defense-in-depth: sessione [Richiesta #12] del watcher sempre esclusa
            ex_w, ex_reason = memory_manager.is_excluded_session(
                ["[Richiesta #12] Elabora preventivo rilevata dal watcher"],
                "[Richiesta #12] Elabora preventivo rilevata dal watcher",
                turns_count=2,
                files_touched=[],
            )
            self.assertTrue(ex_w)
            self.assertEqual(ex_reason, "watcher_auto_request")

            now_ts = time.time()
            old_ts = now_ts - 3600
            old_start_iso = _iso_utc(old_ts - 60)
            old_end_iso = _iso_utc(old_ts)
            salsa_ts = _today_recent_ts(now_ts, offset_seconds=120)
            salsa_start_iso = _iso_utc(_today_recent_ts(now_ts, offset_seconds=180))
            salsa_end_iso = _iso_utc(salsa_ts)
            # Chat Back-Office valida
            _make_fake_transcript(
                brain_dir,
                "conv_bo_valid",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": old_start_iso, "content": "Prepara preventivo per Rossi Srl"},
                    {"type": "PLANNER_RESPONSE", "created_at": old_end_iso, "content": "Preventivo pronto.", "tool_calls": [{"name": "write_file", "args": {"Path": str(u_root / "runtime" / "prev.pdf")}}]},
                ],
                mtime=old_ts,
            )
            # Chat di progetto estraneo (Cuzzolin/team-performance-hub)
            _make_fake_transcript(
                brain_dir,
                "conv_foreign_cuzzolin",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": old_start_iso, "content": "Sistema keep-alive Supabase in D:\\Documenti\\Sviluppo\\Cuzzolin\\team-performance-hub"},
                    {"type": "PLANNER_RESPONSE", "created_at": old_end_iso, "content": "Fatto.", "tool_calls": [{"name": "read_file", "args": {"Path": "d:/Documenti/Sviluppo/Cuzzolin/team-performance-hub/app.py"}}]},
                ],
                mtime=old_ts,
            )
            # Chat personale estranea senza path (es. brani salsa)
            _make_fake_transcript(
                brain_dir,
                "conv_foreign_salsa",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": salsa_start_iso, "content": "Scarica e cataloga brani salsa per stasera"},
                    {"type": "PLANNER_RESPONSE", "created_at": salsa_end_iso, "content": "Catalogati 12 brani."},
                ],
                mtime=salsa_ts,
            )

            # A) Fallback fail-closed senza cache API: solo conv_bo_valid passa!
            prep_strict = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                strict_project_isolation=True,
                use_conversation_service=False,
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep_strict["pending_sessions"]], ["conv_bo_valid"])

            # B) scan_today_activity con strict=True esclude conv_foreign_salsa (che invece è odierna se strict=False)!
            today_non_strict = memory_manager.scan_today_activity(
                brain_dir=brain_dir, user_root=u_root, strict_project_isolation=False
            )
            self.assertIn("conv_foreign_salsa", [x["conv_id"] for x in today_non_strict])
            today_strict = memory_manager.scan_today_activity(
                brain_dir=brain_dir, user_root=u_root, strict_project_isolation=True
            )
            self.assertNotIn("conv_foreign_salsa", [x["conv_id"] for x in today_strict])

            # C) Con cache progetto popolata (conv_bo_valid + subagente con parent_id)
            memory_manager.atomic_write_json(
                memory_manager.get_conv_project_cache_path(u_root),
                {
                    "updated_at": memory_manager.now_iso(),
                    "allowed_project_ids": ["proj-bo-main"],
                    "conversations": {
                        "conv_bo_valid": {"project_id": "proj-bo-main", "parent_id": "", "tags": []},
                    },
                },
            )
            prep_cached = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                allowed_project_ids=["proj-bo-main"],
                strict_project_isolation=True,
                use_conversation_service=False,
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep_cached["pending_sessions"]], ["conv_bo_valid"])

    def test_strict_dev_maintainer_and_subagent_exclusions(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            now_ts = time.time()
            old_ts = now_ts - 3600

            # 1. Subagente: step 0 SYSTEM_MESSAGE + follow-up umano "ti sei bloccato?"
            _make_fake_transcript(
                brain_dir,
                "conv_subagent_followup",
                [
                    {"source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": "2026-12-03T09:00:00Z", "content": "Task di ricerca"},
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:05:00Z", "content": "ti sei bloccato?"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:06:00Z", "content": "Completato e riportato al parent via send_message."},
                ],
                mtime=old_ts,
            )
            # 2. Sessione dev che modifica .cs / Engine
            _make_fake_transcript(
                brain_dir,
                "conv_dev_csharp",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:00:00Z", "content": "Sistema il click overlay"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:01:00Z", "content": "Modificato.", "tool_calls": [{"name": "edit_file", "args": {"Path": "c:/Users/info/BackOffice/back-office-agents-suite/.agents/plugins/computer-use/src/Action.cs"}}]},
                ],
                mtime=old_ts,
            )
            # 3. Sessione Regista multi-agente (invoke_subagent + send_message)
            _make_fake_transcript(
                brain_dir,
                "conv_regista",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:00:00Z", "content": "Avvia i cantieri paralleli sul sistema"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:01:00Z", "content": "Avviato.", "tool_calls": [{"name": "invoke_subagent", "args": {}}, {"name": "send_message", "args": {}}]},
                ],
                mtime=old_ts,
            )
            # 3b. Sessione manutentore con articolo indeterminativo ("Sono un manutentore...")
            _make_fake_transcript(
                brain_dir,
                "conv_un_manutentore",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:00:00Z", "content": "Sono un manutentore e devo verificare il comportamento della suite"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:01:00Z", "content": "Verifica completata."},
                ],
                mtime=old_ts,
            )
            # 4. Chat Back-Office reale (DEVE PASSARE!)
            _make_fake_transcript(
                brain_dir,
                "conv_office_real",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:00:00Z", "content": "Controlla la fattura di Rossi Srl e prepara una bozza email di risposta"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:01:00Z", "content": "Bozza salvata in IMAP Drafts.", "tool_calls": [{"name": "read_file", "args": {"Path": str(u_root / "archivi" / "rubrica_contatti.json")}}]},
                ],
                mtime=old_ts,
            )

            prep = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                strict_project_isolation=False,
                use_conversation_service=False,
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep["pending_sessions"]], ["conv_office_real"])
            reasons = prep["skipped_reasons"]
            self.assertEqual(reasons.get("subagent_system_start"), 1)
            self.assertTrue(reasons.get("engine_code_modified") or reasons.get("dev_source_files"))
            self.assertEqual(reasons.get("multi_agent_orchestration"), 1)
            self.assertEqual(reasons.get("maintainer_session"), 1)

    def test_apply_digest_rejects_input_file_and_empty_noop(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            u_root.mkdir(parents=True)

            # 1. Payload con chiave 'pending_sessions' (file di input!) -> RIFIUTATO
            r_in = memory_manager.apply_digest(
                {"pending_sessions": [{"conv_id": "c1"}], "episodes": []},
                user_root=u_root,
                use_vectors=False,
            )
            self.assertFalse(r_in["ok"])
            self.assertEqual(r_in["error"], "invalid_payload_input_file_passed")
            self.assertIsNone(memory_manager.load_timeline(u_root)["meta"]["last_digest_at"])

            # 2. Payload vuoto / no-op -> RIFIUTATO e last_digest_at NON aggiornato
            r_noop = memory_manager.apply_digest(
                {"episodes": [], "processed_convs": [], "knowledge_ops": []},
                user_root=u_root,
                use_vectors=False,
            )
            self.assertFalse(r_noop["ok"])
            self.assertEqual(r_noop["error"], "empty_digest_noop")
            self.assertIsNone(memory_manager.load_timeline(u_root)["meta"]["last_digest_at"])

            # 3. expected_conv_ids non gestiti -> RIFIUTATO
            r_exp = memory_manager.apply_digest(
                {"episodes": [{"conv_id": "other_c", "date": "2026-12-03", "summary": "Altro"}]},
                user_root=u_root,
                use_vectors=False,
                expected_conv_ids=["expected_c1"],
            )
            self.assertFalse(r_exp["ok"])
            self.assertEqual(r_exp["error"], "expected_convs_not_handled")

            # 4. CLI rifiuta esplicitamente memory_digest_input.json con exit code 1
            fake_in = u_root / "memory_digest_input.json"
            fake_in.write_text(json.dumps({"episodes": [{"conv_id": "c1", "summary": "x"}]}), encoding="utf-8")
            rc = memory_manager.main(["--user-root", str(u_root), "--no-vectors", "apply-digest", "--input", str(fake_in), "--json"])
            self.assertEqual(rc, 1)

    def test_newest_first_order_enabled_since_and_watcher_circuit_breaker(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            now_ts = time.time()

            _make_fake_transcript(
                brain_dir,
                "conv_older",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-01T09:00:00Z", "content": "Prepara il preventivo dettagliato per il cliente Alfa Srl con sconto 5%"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-01T09:01:00Z", "content": "Preventivo pronto in bozza."},
                ],
                mtime=now_ts - 86400 * 3,
            )
            _make_fake_transcript(
                brain_dir,
                "conv_newer",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T09:00:00Z", "content": "Prepara il preventivo dettagliato per il cliente Beta Srl e salva bozza email"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T09:01:00Z", "content": "Preventivo pronto in bozza."},
                ],
                mtime=now_ts - 3600,
            )

            # 1. Ordine più recente prima
            prep = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                strict_project_isolation=False,
                use_conversation_service=False,
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep["pending_sessions"]], ["conv_newer", "conv_older"])

            # 2. enabled_since filtra conv_older
            since_iso = datetime.datetime.fromtimestamp(now_ts - 86400).strftime("%Y-%m-%dT%H:%M:%S")
            prep_since = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                strict_project_isolation=False,
                use_conversation_service=False,
                enabled_since=since_iso,
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep_since["pending_sessions"]], ["conv_newer"])

            # 3. Circuit breaker del Watcher: se agentapi non disponibile / fallisce 2 volte -> 3a volta skipped failure_cooldown!
            rules = {
                "memory_digest": {
                    "enabled": True,
                    "min_idle_minutes": 20,
                    "max_consecutive_failures": 2,
                    "failure_cooldown_minutes": 360,
                }
            }
            with mock.patch.object(backoffice_watcher.wakeup_adapter, "has_agentapi_runtime", return_value=False), mock.patch.object(
                backoffice_watcher.wakeup_adapter, "_has_ls_env", return_value=False
            ):
                f1 = backoffice_watcher.run_memory_digest_batch(u_root, rules_cfg=rules, dry_run=False, brain_dir=brain_dir)
                self.assertFalse(f1["ok"])
                self.assertEqual(f1["consecutive_failures"], 1)

                f2 = backoffice_watcher.run_memory_digest_batch(u_root, rules_cfg=rules, dry_run=False, brain_dir=brain_dir)
                self.assertFalse(f2["ok"])
                self.assertEqual(f2["consecutive_failures"], 2)
                self.assertTrue(f2["cooldown_armed"])

                f3 = backoffice_watcher.run_memory_digest_batch(u_root, rules_cfg=rules, dry_run=False, brain_dir=brain_dir)
                self.assertTrue(f3["ok"])
                self.assertTrue(f3["skipped"])
                self.assertEqual(f3["reason"], "failure_cooldown")

    def test_real_hybrid_vector_search_italian_paraphrase(self):
        vec_ok, info = memory_manager.is_vector_engine_available()
        if not vec_ok:
            self.skipTest(f"Vector engine non disponibile: {info}")

        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo_vec"
            payload = {
                "episodes": [
                    {
                        "conv_id": "conv_caldaia",
                        "date": "2026-12-01",
                        "status": "DONE",
                        "domain": "manutenzione",
                        "entities": ["Termoidraulica Verdi"],
                        "summary": "Prenotata revisione caldaia annuale e certificazione impianto termico",
                        "notes": "Tecnico passa mercoledì mattina",
                    },
                    {
                        "conv_id": "conv_chitarra",
                        "date": "2026-12-02",
                        "status": "DONE",
                        "domain": "chitarra",
                        "entities": ["Marco"],
                        "summary": "Spostata lezione di chitarra classica a giovedì alle 18:00",
                    },
                ]
            }
            res = memory_manager.apply_digest(payload, user_root=u_root, use_vectors=True)
            self.assertTrue(res["index"]["vectors_enabled"])
            self.assertGreaterEqual(res["index"]["vector_total"], 2)

            srch = memory_manager.hybrid_search(u_root, prompt="quella pratica sul riscaldamento di casa", use_vectors=True)
            self.assertTrue(srch["vectors_used"])
            self.assertGreaterEqual(len(srch["results"]), 1)
            self.assertEqual(srch["results"][0]["doc_id"], "ep:conv_caldaia")

            rec_off = memory_manager.build_recall_packet(u_root, prompt="ricetta della carbonara con guanciale e pecorino", use_vectors=True)
            self.assertEqual(rec_off["text"], "EMPTY")

    def test_started_date_cursor_stat_schedule_and_cleanup_digest_chats(self):
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            now_ts = time.time()
            old_ts = now_ts - 3600

            # 1. Chat iniziata ieri (2026-12-02) con breve follow-up oggi (2026-12-03) -> date resta 2026-12-02!
            _make_fake_transcript(
                brain_dir,
                "conv_yesterday_followup",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-02T19:50:00Z", "content": "Trascrivi le chat WhatsApp di Marina e Anna"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-02T19:51:00Z", "content": "Fatto."},
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-12-03T10:40:00Z", "content": "Sono rimaste finestre aperte?"},
                    {"type": "PLANNER_RESPONSE", "created_at": "2026-12-03T10:41:00Z", "content": "No, tutto chiuso."},
                ],
                mtime=old_ts,
            )
            skel = memory_manager.parse_transcript_skeleton(brain_dir / "conv_yesterday_followup")
            self.assertEqual(skel["date"], "2026-12-02")
            self.assertEqual(skel["last_activity_date"], "2026-12-03")

            # 2. apply_digest popola i veri mtime e size da disco (non size=0) così non ri-distilla all'infinito
            ap = memory_manager.apply_digest(
                {
                    "episodes": [{
                        "conv_id": "conv_yesterday_followup",
                        "date": "2026-12-02",
                        "title": "Trascrizione WhatsApp Marina e Anna",
                        "status": "DONE",
                        "summary": "Trascritte le chat WhatsApp con Marina e Anna.",
                    }]
                },
                user_root=u_root,
                use_vectors=False,
                brain_dir=brain_dir,
            )
            self.assertTrue(ap["ok"])
            tl = memory_manager.load_timeline(u_root)
            pc = tl["meta"]["processed_convs"]["conv_yesterday_followup"]
            self.assertGreater(pc["size"], 100)
            self.assertAlmostEqual(pc["mtime"], old_ts, delta=2.0)

            # 3. Schedulazione giornaliera: scatta 1 volta a 13:15 e NON fuori finestra
            md_cfg = {"enabled": True, "daily_times": ["13:15"], "interval_minutes": 0}
            ok_now_default, _ = backoffice_watcher.should_run_scheduled_memory_digest(md_cfg, {})
            self.assertIsInstance(ok_now_default, bool)
            ok_10, _ = backoffice_watcher.should_run_scheduled_memory_digest(md_cfg, {}, datetime.datetime(2026, 12, 3, 10, 30))
            self.assertFalse(ok_10)
            ok_1320, slot = backoffice_watcher.should_run_scheduled_memory_digest(md_cfg, {}, datetime.datetime(2026, 12, 3, 13, 20))
            self.assertTrue(ok_1320)
            self.assertEqual(slot, "2026-12-03@13:15")
            ok_dup, _ = backoffice_watcher.should_run_scheduled_memory_digest(
                md_cfg, {"last_scheduled_slot": slot}, datetime.datetime(2026, 12, 3, 13, 25)
            )
            self.assertFalse(ok_dup)

            # 4. cleanup_memory_digest_conversations elimina tutte le vecchie chat digest tranne keep_id
            import wakeup_adapter  # type: ignore

            deleted_calls = []

            class _FakeResp:
                def __init__(self, body_dict):
                    self._raw = json.dumps(body_dict).encode("utf-8")

                def read(self):
                    return self._raw

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            def _fake_urlopen(req, timeout=10):
                url = req.full_url
                if url.endswith("/ListConversations"):
                    return _FakeResp({
                        "conversations": [
                            {"id": "digest-old-1", "annotations": {"title": "Aggiornamento memoria operativa (1 chat)"}, "metadata": {"tags": ["memory_digest"]}},
                            {"id": "digest-keep", "annotations": {"title": "Aggiornamento memoria operativa (2 chat)"}, "metadata": {"tags": ["memory_digest"]}},
                            {"id": "user-chat-1", "annotations": {"title": "Preventivo Rossi"}, "metadata": {"tags": []}},
                        ]
                    })
                if url.endswith("/DeleteConversation"):
                    payload_d = json.loads(req.data.decode("utf-8"))
                    deleted_calls.append(payload_d["conversationId"])
                    return _FakeResp({})
                return _FakeResp({})

            with mock.patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999", "ANTIGRAVITY_CSRF_TOKEN": "tok"}), \
                 mock.patch.object(wakeup_adapter.urllib.request, "urlopen", side_effect=_fake_urlopen):
                cl = wakeup_adapter.cleanup_memory_digest_conversations(keep_id="digest-keep")
                self.assertTrue(cl["ok"])
                self.assertEqual(cl["deleted_ids"], ["digest-old-1"])
                self.assertEqual(deleted_calls, ["digest-old-1"])

    def test_memory_digest_prompt_guard_and_delayed_delete(self) -> None:
        import logging
        import threading
        import backoffice_watcher  # type: ignore
        import wakeup_adapter  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            u_root = Path(tmp) / "user"
            brain_dir = Path(tmp) / "brain"
            u_root.mkdir(parents=True)
            brain_dir.mkdir(parents=True)
            old_ts = time.time() - 3600.0
            _make_fake_transcript(
                brain_dir,
                "conv-del-1",
                [
                    {"type": "USER_INPUT", "created_at": _iso_utc(old_ts), "content": "<USER_REQUEST>\nPreventivo Rossi da preparare\n</USER_REQUEST>"},
                    {"type": "PLANNER_RESPONSE", "created_at": _iso_utc(old_ts + 5), "content": "Ho preparato la bozza."},
                ],
                mtime=old_ts + 5,
            )

            captured_prompts = []
            delete_calls = []
            delete_done = threading.Event()
            log_warnings = []

            class _ListHandler(logging.Handler):
                def emit(self, record):
                    if record.levelno >= logging.WARNING:
                        log_warnings.append(self.format(record))

            test_logger = logging.getLogger("test_memory_digest_delayed_delete")
            test_logger.setLevel(logging.INFO)
            test_logger.addHandler(_ListHandler())

            def _fake_create(prompt, title, model, tags, timeout):
                captured_prompts.append(prompt)
                out_path = u_root / "runtime" / "memory_digest_output.json"
                out_path.write_text(
                    json.dumps({
                        "episodes": [],
                        "knowledge_ops": [],
                        "todo_ops": [],
                        "rollup_ops": {"weekly_summaries": [], "monthly_summaries": []},
                        "procedure_candidates": [],
                        "repetitive_task_signals": [],
                        "processed_convs": [{"conv_id": "conv-del-1", "skipped": True, "reason": "test"}],
                    }),
                    encoding="utf-8",
                )
                return {"ok": True, "conversation_id": "digest-new-1234"}

            def _fake_delete(cid):
                delete_calls.append(cid)
                if len(delete_calls) == 1:
                    return {"ok": False, "conversation_id": cid, "error": "temporary_timeout"}
                delete_done.set()
                return {"ok": True, "conversation_id": cid}

            rules = {"memory_digest": {"enabled": True, "min_idle_minutes": 10, "lookback_days": 7}}
            fake_prep = {
                "pending_sessions": [{"conv_id": "conv-del-1", "date": "2026-12-12", "user_messages": ["Preventivo Rossi"]}],
                "pending_count": 1,
                "needs_rollup": False,
                "skipped_count": 0,
                "skipped_reasons": {},
                "allowed_project_ids": [],
            }
            with mock.patch.object(memory_manager, "prepare_digest", return_value=fake_prep), \
                 mock.patch.object(wakeup_adapter, "has_agentapi_runtime", return_value=True), \
                 mock.patch.object(wakeup_adapter, "create_antigravity_conversation", side_effect=_fake_create), \
                 mock.patch.object(
                     wakeup_adapter,
                     "cleanup_memory_digest_conversations",
                     return_value={"ok": True, "deleted_ids": [], "deleted_count": 0, "errors": ["old-1: timeout"]},
                 ), \
                 mock.patch.object(wakeup_adapter, "delete_antigravity_conversation", side_effect=_fake_delete), \
                 mock.patch.object(backoffice_watcher.time, "sleep", return_value=None), \
                 mock.patch.object(
                     backoffice_watcher.live_bridge,
                     "parse_transcript_live",
                     return_value={"phase": "waiting_user", "last_reply": "ok"},
                 ):
                # Force loop exit via deadline=0 after 1 check by patching time.time slightly or letting fallback apply
                orig_time = backoffice_watcher.time.time
                t_calls = {"n": 0}

                def _fast_time():
                    t_calls["n"] += 1
                    return orig_time() + (200.0 if t_calls["n"] >= 3 else 0.0)

                with mock.patch.object(backoffice_watcher.time, "time", side_effect=_fast_time):
                    res = backoffice_watcher.run_memory_digest_batch(
                        user_root=u_root,
                        rules_cfg=rules,
                        dry_run=False,
                        logger=test_logger,
                        brain_dir=brain_dir,
                    )

            self.assertTrue(res.get("ok"), res)
            self.assertEqual(len(captured_prompts), 1)
            self.assertIn("schedule(DurationSeconds=259200, Prompt='idle_cleanup')", captured_prompts[0])
            self.assertIn("<SYSTEM_MESSAGE>", captured_prompts[0])
            self.assertIn("NON richiamare mai `schedule`", captured_prompts[0])
            self.assertTrue(any("old-1: timeout" in w for w in log_warnings), log_warnings)
            self.assertTrue(delete_done.wait(timeout=3.0), "delayed delete thread did not complete")
            self.assertEqual(delete_calls, ["digest-new-1234", "digest-new-1234"])

    def test_full_untruncated_user_messages_in_skeleton(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            now_ts = time.time()
            old_ts = now_ts - 3600

            long_text = ("Dettatura vocale iniziale: " + ("preferisco sempre impaginazione compatta e tabella chiara " * 50)).strip()
            self.assertGreater(len(long_text), 2500)

            records = []
            for i in range(12):
                msg = long_text if i == 0 else f"Messaggio utente numero {i + 1}: modifica paragrafo {i + 1} nel preventivo Rossi"
                records.append({
                    "source": "USER_EXPLICIT",
                    "type": "USER_INPUT",
                    "created_at": _iso_utc(old_ts - 600 + i * 20),
                    "content": f"<USER_REQUEST>{msg}</USER_REQUEST>",
                })
                records.append({
                    "type": "PLANNER_RESPONSE",
                    "created_at": _iso_utc(old_ts - 595 + i * 20),
                    "content": f"Fatto passo {i + 1}.",
                })
            _make_fake_transcript(brain_dir, "conv_long_12", records, mtime=old_ts)

            skel = memory_manager.parse_transcript_skeleton(brain_dir / "conv_long_12")
            self.assertIsNotNone(skel)
            self.assertEqual(len(skel["user_messages"]), 12)
            self.assertEqual(len(skel["user_messages"][0]), len(long_text))
            self.assertIn("Messaggio utente numero 12", skel["user_messages"][11])

            prep = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                strict_project_isolation=False,
                use_conversation_service=False,
                persist_skipped=False,
            )
            self.assertEqual(prep["pending_count"], 1)
            msgs = prep["pending_sessions"][0]["user_messages"]
            self.assertEqual(len(msgs), 12)
            self.assertEqual(len(msgs[0]), len(long_text))

    def test_preferences_only_mode_and_hard_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            brain_dir = Path(td) / "brain"
            now_ts = time.time()
            old_ts = now_ts - 3600

            # Chat ibrida: "Sono il manutentore", modifica docs/Scheda.md (doc utente) e tools/pdf_generator.py (codice engine)
            _make_fake_transcript(
                brain_dir,
                "conv_hybrid_docs",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso_utc(old_ts - 60), "content": "Sono il manutentore. Prepara la scheda PDF per i clienti; preferisco font leggibili e poche righe."},
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso_utc(old_ts),
                        "content": "Scheda pronta.",
                        "tool_calls": [
                            {"name": "write_file", "args": {"Path": "c:/Users/info/BackOffice/back-office-agents-suite/docs/Scheda.md"}},
                            {"name": "edit_file", "args": {"Path": "c:/Users/info/BackOffice/back-office-agents-suite/tools/pdf_generator.py"}},
                        ],
                    },
                ],
                mtime=old_ts,
            )
            # Chat puramente tecnica senza documenti utente -> resta exclude!
            _make_fake_transcript(
                brain_dir,
                "conv_pure_maint",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso_utc(old_ts - 60), "content": "Sono il manutentore. Fixa il parser JSON in tools/memory_manager.py"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso_utc(old_ts),
                        "content": "Fixato.",
                        "tool_calls": [
                            {"name": "edit_file", "args": {"Path": "c:/Users/info/BackOffice/back-office-agents-suite/tools/memory_manager.py"}},
                        ],
                    },
                ],
                mtime=old_ts,
            )

            # 1. prepare_digest classifica conv_hybrid_docs come preferences_only ed esclude conv_pure_maint
            prep = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=20,
                now_ts=now_ts,
                strict_project_isolation=False,
                use_conversation_service=False,
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep["pending_sessions"]], ["conv_hybrid_docs"])
            self.assertEqual(prep["pending_sessions"][0]["extract_mode"], "preferences_only")
            self.assertEqual(prep["skipped_count"], 1)

            # 2. only_conv_ids punta esclusivamente alla chat richiesta
            prep_one = memory_manager.prepare_digest(
                user_root=u_root,
                brain_dir=brain_dir,
                min_idle_minutes=999,
                now_ts=now_ts,
                only_conv_ids=["conv_hybrid_docs"],
                persist_skipped=False,
            )
            self.assertEqual([s["conv_id"] for s in prep_one["pending_sessions"]], ["conv_hybrid_docs"])
            self.assertEqual(prep_one["pending_sessions"][0]["extract_mode"], "preferences_only")
            self.assertFalse(prep_one["needs_rollup"])
            self.assertEqual(prep_one["rollup_candidates"], {"weeks_to_rollup": [], "months_to_rollup": []})

            # 3. scan_today_activity continua ad escludere conv_hybrid_docs (is_excluded_session -> True)
            excl_hybrid, _ = memory_manager.is_excluded_session(
                ["Sono il manutentore. Prepara la scheda PDF per i clienti"],
                "Sono il manutentore.",
                turns_count=2,
                files_touched=[],
                files_modified=[
                    "c:/Users/info/BackOffice/back-office-agents-suite/docs/Scheda.md",
                    "c:/Users/info/BackOffice/back-office-agents-suite/tools/pdf_generator.py",
                ],
            )
            self.assertTrue(excl_hybrid)

            # 4. apply_digest con prefs_only_conv_ids blocca episodes/lesson/fact/todo/procedure_candidates e salva solo preference
            res = memory_manager.apply_digest(
                {
                    "episodes": [
                        {"conv_id": "conv_hybrid_docs", "date": "2026-12-30", "summary": "Non deve entrare in timeline"}
                    ],
                    "knowledge_ops": [
                        {"conv_id": "conv_hybrid_docs", "kind": "preference", "scope": "global", "key": "stile_pdf", "value": "Font leggibili e poche righe"},
                        {"conv_id": "conv_hybrid_docs", "kind": "lesson", "scope": "domain", "key": "lezione_dev", "value": "Fix interni pdf_generator"},
                        {"conv_id": "conv_hybrid_docs", "kind": "fact", "scope": "global", "key": "fatto_dev", "value": "Esiste tools/pdf_generator.py"},
                    ],
                    "todo_ops": [
                        {"action": "open_loop", "conv_id": "conv_hybrid_docs", "title": "ToDo non voluto"}
                    ],
                    "procedure_candidates": [
                        {"conv_id": "conv_hybrid_docs", "title": "Procedura non voluta"}
                    ],
                    "processed_convs": [],
                },
                user_root=u_root,
                use_vectors=False,
                brain_dir=brain_dir,
                expected_conv_ids=["conv_hybrid_docs"],
                prefs_only_conv_ids=["conv_hybrid_docs"],
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["episodes_added"], 0)
            self.assertEqual(res["episodes_blocked_prefs_only"], 1)
            self.assertEqual(res["knowledge_applied"], 1)
            self.assertEqual(res["knowledge_blocked_prefs_only"], 2)
            self.assertEqual(res["todo_opened"], 0)
            self.assertEqual(res["procedure_candidates_recorded"], 0)

            tl = memory_manager.load_timeline(u_root)
            self.assertEqual(tl["daily"], [])
            pc = tl["meta"]["processed_convs"]["conv_hybrid_docs"]
            self.assertEqual(pc["mode"], "preferences_only")
            self.assertGreater(pc["size"], 100)

            kn = memory_manager.load_knowledge(u_root)
            active = [it for it in kn["items"] if it.get("status") == "active"]
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["kind"], "preference")
            self.assertEqual(active[0]["value"], "Font leggibili e poche righe")

    def test_optimizer_engine_docs_vs_engine_code(self) -> None:
        sys004_dir = str(ENGINE_ROOT / "Procedure" / "_sistema" / "SYS-004-potenziamento-e-manutenzione-log")
        if sys004_dir not in sys.path:
            sys.path.insert(0, sys004_dir)
        import optimizer_engine as oe  # type: ignore

        with tempfile.TemporaryDirectory() as td:
            u_root = Path(td) / "user_repo"
            u_root.mkdir(parents=True)
            brain_dir = Path(td) / "brain"
            now_ts = time.time()

            # 1. Solo lavoro documentale in docs/ (anche con "Sono il manutentore") -> is_dev_task = False
            _make_fake_transcript(
                brain_dir,
                "conv_docs_only",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso_utc(now_ts - 60), "content": "Sono il manutentore. Prepara la scheda PDF commerciale in docs/Scheda.md"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso_utc(now_ts - 40),
                        "content": "Fatto passo 1.",
                        "tool_calls": [{"name": "write_file", "args": {"Path": str(ENGINE_ROOT / "docs" / "Scheda.md")}}],
                    },
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso_utc(now_ts - 20),
                        "content": "Fatto passo 2.",
                        "tool_calls": [{"name": "read_file", "args": {"Path": str(ENGINE_ROOT / "Skills" / "documenti" / "01_PDF_STUDIO_E_GENERAZIONE.md")}}],
                    },
                ],
                mtime=now_ts - 20,
            )

            # 2. Lavoro documentale + modifica codice Engine (tools/pdf_generator.py) -> is_dev_task = True
            _make_fake_transcript(
                brain_dir,
                "conv_docs_and_code",
                [
                    {"source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso_utc(now_ts - 60), "content": "Sono il manutentore. Prepara docs/Scheda.md e patcha pdf_generator.py"},
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso_utc(now_ts - 40),
                        "content": "Fatto passo 1.",
                        "tool_calls": [
                            {"name": "write_file", "args": {"Path": str(ENGINE_ROOT / "docs" / "Scheda.md")}},
                            {"name": "edit_file", "args": {"Path": str(ENGINE_ROOT / "tools" / "pdf_generator.py")}},
                        ],
                    },
                ],
                mtime=now_ts - 40,
            )

            cfg = oe.load_config()
            eco = oe.discover_ecosystem(ENGINE_ROOT, u_root)
            anon = oe.PseudoAnonymizer(u_root)

            r_docs = oe.analyze_single_session(brain_dir / "conv_docs_only", eco, anon, cfg, ENGINE_ROOT)
            self.assertIsNotNone(r_docs)
            self.assertFalse(r_docs["is_dev_task"])

            r_code = oe.analyze_single_session(brain_dir / "conv_docs_and_code", eco, anon, cfg, ENGINE_ROOT)
            self.assertIsNotNone(r_code)
            self.assertTrue(r_code["is_dev_task"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
