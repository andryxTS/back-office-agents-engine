#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_studio_agenda.py
---------------------------
Suite di test E2E e unitari 100% isolati in directory temporanea per `studio_agenda`
(adapter `mock`, import CSV/ICS/ZIP/JSON con override utente in `<USER_ROOT>`, verifica SHA-256,
ponte Google Calendar mockato senza dati clinici, sync rubrica, switch-local e CRUD locale).
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import workspace_paths  # noqa: E402
from tools.studio_agenda import (  # noqa: E402
    build_gcal_event_payload,
    import_events_from_gcal,
    sync_appointments_to_gcal,
    verify_backup_integrity,
)


class _FakeExecute:
    def __init__(self, result: Any) -> None:
        self._result = result

    def execute(self) -> Any:
        return self._result


class _FakeEventsResource:
    def __init__(self) -> None:
        self.inserted: List[Dict[str, Any]] = []
        self.patched: List[Dict[str, Any]] = []
        self.deleted: List[Dict[str, Any]] = []
        self.listed_items: List[Dict[str, Any]] = []

    def insert(self, calendarId: str, body: Dict[str, Any], sendUpdates: str = "all") -> _FakeExecute:
        eid = f"gcal_evt_{len(self.inserted) + 1}"
        self.inserted.append({"calendarId": calendarId, "body": body, "sendUpdates": sendUpdates, "id": eid})
        return _FakeExecute({"id": eid, **body})

    def patch(self, calendarId: str, eventId: str, body: Dict[str, Any], sendUpdates: str = "all") -> _FakeExecute:
        self.patched.append({"calendarId": calendarId, "eventId": eventId, "body": body, "sendUpdates": sendUpdates})
        return _FakeExecute({"id": eventId, **body})

    def delete(self, calendarId: str, eventId: str, sendUpdates: str = "all") -> _FakeExecute:
        self.deleted.append({"calendarId": calendarId, "eventId": eventId, "sendUpdates": sendUpdates})
        return _FakeExecute({})

    def list(self, **kwargs: Any) -> _FakeExecute:
        return _FakeExecute({"items": list(self.listed_items)})


class _FakeCalendarService:
    def __init__(self) -> None:
        self._events = _FakeEventsResource()

    def events(self) -> _FakeEventsResource:
        return self._events


class TestStudioAgendaE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "user_repo"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "data").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        (self.user_root / "archivi").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["BACKOFFICE_USER_DIR"] = str(self.user_root)
        cmd = [sys.executable, str(ENGINE_ROOT / "tools" / "studio_agenda_tool.py"), *args]
        return subprocess.run(
            cmd,
            cwd=str(ENGINE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_full_cli_mock_workflow_and_zero_raw_json_leak(self) -> None:
        # 1. Setup + init adapter override in <USER_ROOT>
        r_setup = self._run_cli("setup", "--adapter", "mock", "--enable", "--init-adapter-override", "--json")
        self.assertEqual(r_setup.returncode, 0, r_setup.stderr)
        setup_data = json.loads(r_setup.stdout)
        self.assertTrue(setup_data["ok"])
        self.assertTrue((self.user_root / "config" / "studio_agenda.json").is_file())
        self.assertTrue((self.user_root / "config" / "studio_agenda_adapters" / "mock.json").is_file())

        # 2. Sync full + re-sync incremental (idempotenza)
        r_sync1 = self._run_cli("sync", "--adapter", "mock", "--mode", "full", "--json")
        self.assertEqual(r_sync1.returncode, 0, r_sync1.stderr)
        s1 = json.loads(r_sync1.stdout)
        self.assertTrue(s1["ok"])
        self.assertEqual(s1["counts"]["patients"], 5)
        self.assertEqual(s1["counts"]["appointments"], 7)
        self.assertEqual(s1["counts"]["clinical_records"], 3)
        self.assertEqual(s1["counts"]["attachments"], 1)
        self.assertEqual(s1["counts"]["billing_records"], 3)
        self.assertTrue(Path(s1["database"]).resolve().is_relative_to(self.user_root.resolve()))

        r_sync2 = self._run_cli("sync", "--adapter", "mock", "--mode", "incremental", "--json")
        self.assertEqual(r_sync2.returncode, 0, r_sync2.stderr)

        # 3. Status conferma nessuna duplicazione
        r_st = self._run_cli("status", "--json")
        self.assertEqual(r_st.returncode, 0, r_st.stderr)
        st = json.loads(r_st.stdout)
        self.assertEqual(st["database"]["counts"]["patients"], 5)
        self.assertEqual(st["database"]["counts"]["appointments"], 7)

        # 4. Query read-only senza raw_json
        for cmd in (
            ("appointments", "--date", "today", "--days", "7", "--json"),
            ("patients", "--query", "Rossi", "--json"),
            ("clinical", "--patient", "Rossi", "--json"),
            ("billing", "--unpaid-only", "--json"),
            ("search", "--query", "Rossi", "--json"),
        ):
            r = self._run_cli(*cmd)
            self.assertEqual(r.returncode, 0, f"{cmd}: {r.stderr}")
            self.assertNotIn("raw_json", r.stdout)

        # 5. Export view CSV & SQLite
        r_ex_csv = self._run_cli("export-view", "--type", "appointments", "--format", "csv", "--json")
        self.assertEqual(r_ex_csv.returncode, 0, r_ex_csv.stderr)
        ex_csv = json.loads(r_ex_csv.stdout)
        self.assertTrue(Path(ex_csv["path"]).is_file())
        self.assertIn("sidecar://backoffice-suite/docx_preview/?file=", ex_csv["sidecar_link"])

        r_ex_sql = self._run_cli("export-view", "--format", "sqlite", "--json")
        self.assertEqual(r_ex_sql.returncode, 0, r_ex_sql.stderr)

    def test_import_csv_override_ics_zip_and_sha256_corruption_detection(self) -> None:
        # Crea override utente in <USER_ROOT>/config/studio_agenda_adapters/miodottore.json (zero modifiche Engine!)
        adapters_dir = self.user_root / "config" / "studio_agenda_adapters"
        adapters_dir.mkdir(parents=True, exist_ok=True)
        override = {
            "adapter": "miodottore",
            "csv_column_aliases": {
                "patients": {
                    "full_name": ["Nominativo Paziente Custom"],
                    "phone": ["Recapito Mobile Custom"],
                }
            },
            "json_capture_rules": [
                {
                    "url_contains": "/api/custom/bookings",
                    "entity": "appointments",
                    "items_path": "payload.visits",
                    "field_map": {
                        "external_id": "visitId",
                        "patient_name": "patient.fullName",
                        "start_at": "slot.start",
                        "service_type": "treatment.label",
                    },
                }
            ],
        }
        (adapters_dir / "miodottore.json").write_text(json.dumps(override, indent=2), encoding="utf-8")

        src_dir = Path(self._tmp.name) / "imports_src"
        src_dir.mkdir(parents=True, exist_ok=True)

        # 1. CSV con intestazioni custom
        csv_file = src_dir / "pazienti_custom.csv"
        csv_file.write_text(
            "Nominativo Paziente Custom;Recapito Mobile Custom;Codice Fiscale\n"
            "Chiara Neri;+393401234567;NRECHR88A41H501Y\n",
            encoding="utf-8",
        )

        # 2. ICS
        ics_file = src_dir / "agenda.ics"
        tomorrow_str = (date.today() + timedelta(days=2)).strftime("%Y%m%d")
        ics_file.write_text(
            "BEGIN:VCALENDAR\n"
            "VERSION:2.0\n"
            "BEGIN:VEVENT\n"
            "UID:ics-evt-001\n"
            f"DTSTART:{tomorrow_str}T100000\n"
            f"DTEND:{tomorrow_str}T103000\n"
            "SUMMARY:Chiara Neri — Prima visita\n"
            "LOCATION:Studio Via Dante\n"
            "END:VEVENT\n"
            "END:VCALENDAR\n",
            encoding="utf-8",
        )

        # 3. JSON CDP raw capture con regola custom
        cdp_json = src_dir / "cdp_raw_payloads.json"
        next_iso = (date.today() + timedelta(days=3)).isoformat() + "T14:30:00"
        cdp_json.write_text(
            json.dumps(
                [
                    {
                        "url": "https://pro.miodottore.it/api/custom/bookings?week=1",
                        "status": 200,
                        "data": {
                            "payload": {
                                "visits": [
                                    {
                                        "visitId": "VIS-900",
                                        "patient": {"fullName": "Chiara Neri"},
                                        "slot": {"start": next_iso},
                                        "treatment": {"label": "Controllo eco"},
                                    }
                                ]
                            }
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )

        # 4. ZIP con allegato PDF
        zip_file = src_dir / "export_dump.zip"
        with zipfile.ZipFile(zip_file, "w") as zf:
            zf.writestr("allegati/referto_neri.pdf", b"%PDF-1.4\n% Referto Chiara Neri\n%%EOF\n")

        r_imp = self._run_cli(
            "import",
            "--adapter",
            "miodottore",
            "--path",
            str(csv_file),
            "--path",
            str(ics_file),
            "--path",
            str(cdp_json),
            "--path",
            str(zip_file),
            "--copy-attachments",
            "--json",
        )
        self.assertEqual(r_imp.returncode, 0, r_imp.stderr)
        imp_res = json.loads(r_imp.stdout)
        self.assertEqual(imp_res["counts"]["patients"], 1)
        self.assertEqual(imp_res["counts"]["appointments"], 2)
        self.assertEqual(imp_res["counts"]["attachments"], 1)

        # Verifica backup OK
        r_vb1 = self._run_cli("verify-backup", "--json")
        self.assertEqual(r_vb1.returncode, 0, r_vb1.stderr)
        vb1 = json.loads(r_vb1.stdout)
        self.assertTrue(vb1["ok"])
        self.assertEqual(vb1["attachments_ok"], 1)

        # Corrompi l'allegato su disco e verifica che verify-backup rilevi il mismatch SHA-256
        att_dir = workspace_paths.get_studio_agenda_attachments_dir(user_root=self.user_root)
        copied_pdfs = list(att_dir.glob("*referto_neri.pdf"))
        self.assertEqual(len(copied_pdfs), 1)
        copied_pdfs[0].write_bytes(b"CORRUPTED_CONTENT")

        r_vb2 = self._run_cli("verify-backup", "--json")
        self.assertNotEqual(r_vb2.returncode, 0)
        vb2 = json.loads(r_vb2.stdout)
        self.assertFalse(vb2["ok"])
        self.assertEqual(len(vb2["attachments_corrupted"]), 1)

    def test_gcal_bridge_no_clinical_data_idempotency_and_import(self) -> None:
        r_sync = self._run_cli("sync", "--adapter", "mock", "--mode", "full", "--json")
        self.assertEqual(r_sync.returncode, 0, r_sync.stderr)
        db_path = workspace_paths.get_studio_agenda_db(user_root=self.user_root)
        fake_svc = _FakeCalendarService()

        # 1. Dry-run: 0 chiamate API
        res_dry = sync_appointments_to_gcal(db_path, future_only=True, dry_run=True, calendar_service=fake_svc)
        self.assertTrue(res_dry["ok"])
        self.assertGreater(res_dry["created"], 0)
        self.assertEqual(len(fake_svc.events().inserted), 0)

        # 2. Apply: crea eventi con sendUpdates='none', titolo standard e ZERO dati clinici
        res_apply = sync_appointments_to_gcal(db_path, future_only=True, dry_run=False, calendar_service=fake_svc)
        self.assertTrue(res_apply["ok"])
        self.assertEqual(res_apply["created"], len(fake_svc.events().inserted))
        self.assertGreater(res_apply["created"], 0)

        for ins in fake_svc.events().inserted:
            self.assertEqual(ins["sendUpdates"], "none")
            serialized = json.dumps(ins["body"], ensure_ascii=False)
            self.assertNotIn("DIAGNOSI_CONFIDENZIALE_NON_IN_GCAL", serialized)
            self.assertNotIn("ANAMNESI_RISERVATA", serialized)
            self.assertIn("—", ins["body"]["summary"])

        # 3. Idempotenza: seconda run non crea né aggiorna nulla
        res_apply2 = sync_appointments_to_gcal(db_path, future_only=True, dry_run=False, calendar_service=fake_svc)
        self.assertEqual(res_apply2["created"], 0)
        self.assertEqual(res_apply2["updated"], 0)
        self.assertGreater(res_apply2["skipped"], 0)

        # 4. Import da Google Calendar
        fake_svc.events().listed_items = [
            {
                "id": "gcal_ext_99",
                "summary": "Marco Polo — Visita controllo",
                "start": {"dateTime": (date.today() + timedelta(days=4)).isoformat() + "T11:00:00+01:00"},
                "end": {"dateTime": (date.today() + timedelta(days=4)).isoformat() + "T11:30:00+01:00"},
                "location": "Studio Centrale",
                "status": "confirmed",
            }
        ]
        res_imp = import_events_from_gcal(db_path, calendar_service=fake_svc)
        self.assertTrue(res_imp["ok"])
        self.assertEqual(res_imp["counts"]["appointments"], 1)

    def test_gcal_bridge_cli_fallback_when_token_missing(self) -> None:
        r_sync = self._run_cli("sync", "--adapter", "mock", "--mode", "full", "--json")
        self.assertEqual(r_sync.returncode, 0, r_sync.stderr)
        db_path = workspace_paths.get_studio_agenda_db(user_root=self.user_root)

        import calendar_tool  # noqa: E402
        from tools.studio_agenda import gcal_bridge  # noqa: E402

        cli_calls: List[List[str]] = []
        created_counter = {"n": 0}
        ext_start = (date.today() + timedelta(days=5)).isoformat() + "T10:00:00+01:00"
        ext_end = (date.today() + timedelta(days=5)).isoformat() + "T10:30:00+01:00"

        def _fake_cli_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
            cli_calls.append(list(cmd))
            if cmd[1:3] == ["mutate", "create"]:
                created_counter["n"] += 1
                eid = f"cli_evt_{created_counter['n']}"
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": eid}), "")
            if cmd[1:3] == ["mutate", "update"]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": cmd[3]}), "")
            if cmd[1:3] == ["mutate", "delete"]:
                return subprocess.CompletedProcess(cmd, 0, "{}", "")
            if cmd[1:3] == ["readonly", "events"]:
                items = [
                    {
                        "id": "cli_ext_77",
                        "summary": "Elena Conti — Prima visita",
                        "start": {"dateTime": ext_start},
                        "end": {"dateTime": ext_end},
                        "location": "Studio Nord",
                        "status": "confirmed",
                    }
                ]
                return subprocess.CompletedProcess(cmd, 0, json.dumps(items), "")
            raise AssertionError(f"Comando gcalendar inatteso: {cmd}")

        with patch.object(calendar_tool, "get_calendar_service", side_effect=FileNotFoundError("Nessun file token")), \
             patch.object(gcal_bridge.shutil, "which", return_value="gcalendar.cmd"), \
             patch.object(gcal_bridge.subprocess, "run", side_effect=_fake_cli_run):
            # 1. Create via CLI fallback
            res1 = sync_appointments_to_gcal(db_path, future_only=True, dry_run=False)
            self.assertTrue(res1["ok"], res1)
            self.assertGreater(res1["created"], 0)
            create_cmds = [c for c in cli_calls if c[1:3] == ["mutate", "create"]]
            self.assertEqual(len(create_cmds), res1["created"])
            for c in create_cmds:
                self.assertIn("--send-updates", c)
                self.assertEqual(c[c.index("--send-updates") + 1], "none")

            # 2. Idempotenza (nessuna nuova chiamata create/update)
            calls_before = len(cli_calls)
            res2 = sync_appointments_to_gcal(db_path, future_only=True, dry_run=False)
            self.assertEqual(res2["created"], 0)
            self.assertEqual(res2["updated"], 0)
            self.assertEqual(len(cli_calls), calls_before)

            # 3. Update & Delete via CLI fallback
            conn = sqlite3.connect(str(db_path))
            row = conn.execute(
                "SELECT id_appointment, gcal_event_id FROM appointments WHERE gcal_event_id != '' LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(row)
            aid, eid = row[0], row[1]
            self.assertTrue(eid.startswith("cli_evt_"))
            conn.execute(
                "UPDATE appointments SET location = 'Studio Nuovo' WHERE id_appointment = ?",
                (aid,),
            )
            conn.commit()
            conn.close()

            res3 = sync_appointments_to_gcal(db_path, future_only=True, dry_run=False)
            self.assertTrue(res3["ok"], res3)
            self.assertEqual(res3["updated"], 1)
            update_cmds = [c for c in cli_calls if c[1:3] == ["mutate", "update"]]
            self.assertEqual(len(update_cmds), 1)
            self.assertEqual(update_cmds[0][3], eid)

            conn = sqlite3.connect(str(db_path))
            conn.execute("UPDATE appointments SET status = 'cancelled' WHERE id_appointment = ?", (aid,))
            conn.commit()
            conn.close()

            res4 = sync_appointments_to_gcal(db_path, future_only=True, dry_run=False, sync_cancellations=True)
            self.assertTrue(res4["ok"], res4)
            self.assertEqual(res4["cancelled"], 1)
            del_cmds = [c for c in cli_calls if c[1:3] == ["mutate", "delete"]]
            self.assertEqual(len(del_cmds), 1)
            self.assertEqual(del_cmds[0][3], eid)

            # 4. Import da Google Calendar via CLI fallback
            res_imp = import_events_from_gcal(db_path)
            self.assertTrue(res_imp["ok"])
            self.assertEqual(res_imp["fetched"], 1)
            self.assertEqual(res_imp["counts"]["appointments"], 1)

    def test_rubrica_sync_switch_local_and_local_crud(self) -> None:
        self._run_cli("sync", "--adapter", "mock", "--mode", "full", "--json")

        # Rubrica dry-run + apply
        r_rub_dry = self._run_cli("sync-rubrica", "--json")
        self.assertEqual(r_rub_dry.returncode, 0, r_rub_dry.stderr)
        self.assertEqual(json.loads(r_rub_dry.stdout)["created"], 5)
        self.assertFalse((self.user_root / "archivi" / "rubrica_contatti.json").is_file())

        r_rub_app = self._run_cli("sync-rubrica", "--apply", "--json")
        self.assertEqual(r_rub_app.returncode, 0, r_rub_app.stderr)
        rub_path = self.user_root / "archivi" / "rubrica_contatti.json"
        self.assertTrue(rub_path.is_file())
        rub_text = rub_path.read_text(encoding="utf-8")
        self.assertNotIn("DIAGNOSI_CONFIDENZIALE", rub_text)

        # Switch to local_only
        r_sw = self._run_cli("switch-local", "--json")
        self.assertEqual(r_sw.returncode, 0, r_sw.stderr)
        self.assertEqual(json.loads(r_sw.stdout)["adapter"], "local_only")

        # Local CRUD
        r_add_p = self._run_cli("add-patient", "--name", "Sara Gallo", "--phone", "+393390001122", "--json")
        self.assertEqual(r_add_p.returncode, 0, r_add_p.stderr)
        pid = json.loads(r_add_p.stdout)["patient"]["id_patient"]

        r_add_a = self._run_cli(
            "add-appointment",
            "--patient-id",
            pid,
            "--start",
            (date.today() + timedelta(days=6)).isoformat() + "T09:00:00",
            "--service",
            "Prima visita",
            "--json",
        )
        self.assertEqual(r_add_a.returncode, 0, r_add_a.stderr)

        r_add_c = self._run_cli(
            "add-clinical",
            "--patient-id",
            pid,
            "--title",
            "Nota iniziale",
            "--content",
            "Contenuto clinico locale.",
            "--json",
        )
        self.assertEqual(r_add_c.returncode, 0, r_add_c.stderr)


if __name__ == "__main__":
    unittest.main()
