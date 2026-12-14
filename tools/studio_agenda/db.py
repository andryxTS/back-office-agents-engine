#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/studio_agenda/db.py
-------------------------
Motore SQLite + FTS5 locale per l'archivio agnostico Studio/Pazienti & Agenda
(`<USER_ROOT>/data/studio_agenda.sqlite`).

Garanzie architetturali:
- Tutte le query di consultazione operano in sola lettura (`mode=ro` + `PRAGMA query_only = ON`)
  e non espongono mai `raw_json`.
- `clinical_records` è separato a livello di schema da `appointments.logistics_notes` e non viene
  mai letto o scritto verso Google Calendar.
- Upsert idempotenti con preservazione dei link `gcal_event_id` / `gcal_calendar_id` / `gcal_sync_hash`.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dict_factory(cursor: sqlite3.Cursor, row: tuple) -> Dict[str, Any]:
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def _json_text(val: Any) -> str:
    if isinstance(val, str):
        return val
    return json.dumps(val if val is not None else {}, ensure_ascii=False, default=str)


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace(",", ".").replace("€", "").strip())
    except (ValueError, TypeError):
        return default


def _to_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(str(val).replace(",", ".").strip()))
    except (ValueError, TypeError):
        return default


def _norm_str(val: Any) -> str:
    return str(val or "").strip()


def _norm_cf(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").upper())


def _norm_phone(val: Any) -> str:
    digits = re.sub(r"[^\d+]", "", str(val or ""))
    return digits


def _norm_name(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip().lower())


def _build_full_name(first_name: str, last_name: str, full_name: str) -> str:
    fn = full_name.strip()
    if fn:
        return fn
    return " ".join(p for p in (first_name.strip(), last_name.strip()) if p).strip()


def _split_name(full_name: str, first_name: str = "", last_name: str = "") -> Tuple[str, str, str]:
    f = first_name.strip()
    l = last_name.strip()
    full = _build_full_name(f, l, full_name)
    if full and not f and not l:
        parts = full.split()
        if len(parts) == 1:
            f = parts[0]
        else:
            f = parts[0]
            l = " ".join(parts[1:])
    return f, l, full


def _compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _connect_ro(db_path: Path | str) -> Optional[sqlite3.Connection]:
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = _dict_factory
    conn.execute("PRAGMA query_only = ON;")
    return conn


def init_db(db_path: Path | str) -> Path:
    """Inizializza il database SQLite locale con schema, indici e tabella FTS5."""
    path = Path(db_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS patients (
                id_patient TEXT PRIMARY KEY,
                source_adapter TEXT NOT NULL DEFAULT 'local_only',
                external_id TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                last_name TEXT DEFAULT '',
                full_name TEXT NOT NULL DEFAULT '',
                fiscal_code TEXT DEFAULT '',
                birth_date TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                phone_alt TEXT DEFAULT '',
                email TEXT DEFAULT '',
                address TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                tags_json TEXT DEFAULT '[]',
                consent_privacy INTEGER DEFAULT 0,
                active INTEGER DEFAULT 1,
                raw_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_pat_source_ext ON patients(source_adapter, external_id);
            CREATE INDEX IF NOT EXISTS idx_pat_cf ON patients(fiscal_code);
            CREATE INDEX IF NOT EXISTS idx_pat_phone ON patients(phone);
            CREATE INDEX IF NOT EXISTS idx_pat_name ON patients(full_name);

            CREATE TABLE IF NOT EXISTS appointments (
                id_appointment TEXT PRIMARY KEY,
                id_patient TEXT REFERENCES patients(id_patient),
                source_adapter TEXT NOT NULL DEFAULT 'local_only',
                external_id TEXT DEFAULT '',
                patient_name TEXT DEFAULT '',
                patient_phone TEXT DEFAULT '',
                patient_email TEXT DEFAULT '',
                start_at TEXT NOT NULL,
                end_at TEXT DEFAULT '',
                duration_min INTEGER DEFAULT 30,
                service_type TEXT DEFAULT '',
                location TEXT DEFAULT '',
                status TEXT DEFAULT 'booked',
                logistics_notes TEXT DEFAULT '',
                gcal_event_id TEXT DEFAULT '',
                gcal_calendar_id TEXT DEFAULT '',
                gcal_sync_hash TEXT DEFAULT '',
                raw_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_appt_source_ext ON appointments(source_adapter, external_id);
            CREATE INDEX IF NOT EXISTS idx_appt_start ON appointments(start_at);
            CREATE INDEX IF NOT EXISTS idx_appt_status ON appointments(status);
            CREATE INDEX IF NOT EXISTS idx_appt_patient ON appointments(id_patient);
            CREATE INDEX IF NOT EXISTS idx_appt_gcal ON appointments(gcal_event_id);

            CREATE TABLE IF NOT EXISTS clinical_records (
                id_record TEXT PRIMARY KEY,
                id_patient TEXT REFERENCES patients(id_patient),
                id_appointment TEXT DEFAULT '',
                source_adapter TEXT NOT NULL DEFAULT 'local_only',
                external_id TEXT DEFAULT '',
                record_date TEXT DEFAULT '',
                category TEXT DEFAULT 'episode',
                title TEXT DEFAULT '',
                content TEXT DEFAULT '',
                raw_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL,
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_clin_patient ON clinical_records(id_patient);
            CREATE INDEX IF NOT EXISTS idx_clin_date ON clinical_records(record_date);
            CREATE INDEX IF NOT EXISTS idx_clin_source_ext ON clinical_records(source_adapter, external_id);

            CREATE TABLE IF NOT EXISTS attachments (
                id_attachment TEXT PRIMARY KEY,
                id_patient TEXT REFERENCES patients(id_patient),
                id_record TEXT DEFAULT '',
                source_adapter TEXT NOT NULL DEFAULT 'local_only',
                external_id TEXT DEFAULT '',
                file_name TEXT NOT NULL,
                local_path TEXT NOT NULL,
                mime_type TEXT DEFAULT '',
                size_bytes INTEGER DEFAULT 0,
                sha256 TEXT DEFAULT '',
                captured_at TEXT NOT NULL,
                raw_json TEXT DEFAULT '{}'
            );

            CREATE INDEX IF NOT EXISTS idx_att_patient ON attachments(id_patient);
            CREATE INDEX IF NOT EXISTS idx_att_sha ON attachments(sha256);

            CREATE TABLE IF NOT EXISTS billing_records (
                id_billing TEXT PRIMARY KEY,
                id_patient TEXT REFERENCES patients(id_patient),
                id_appointment TEXT DEFAULT '',
                source_adapter TEXT NOT NULL DEFAULT 'local_only',
                external_id TEXT DEFAULT '',
                doc_number TEXT DEFAULT '',
                doc_date TEXT DEFAULT '',
                description TEXT DEFAULT '',
                amount REAL DEFAULT 0,
                paid_amount REAL DEFAULT 0,
                currency TEXT DEFAULT 'EUR',
                status TEXT DEFAULT 'unpaid',
                raw_json TEXT DEFAULT '{}',
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_bill_patient ON billing_records(id_patient);
            CREATE INDEX IF NOT EXISTS idx_bill_status ON billing_records(status);
            CREATE INDEX IF NOT EXISTS idx_bill_date ON billing_records(doc_date);

            CREATE TABLE IF NOT EXISTS sync_runs (
                id_run INTEGER PRIMARY KEY AUTOINCREMENT,
                adapter TEXT NOT NULL,
                mode TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                status TEXT NOT NULL,
                counts_json TEXT DEFAULT '{}',
                error_message TEXT DEFAULT ''
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS studio_agenda_fts USING fts5(
                entity_type,
                entity_id,
                title,
                body,
                meta
            );
            """
        )
        conn.commit()
    finally:
        conn.close()
    return path


def _rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM studio_agenda_fts;")
    conn.execute(
        """
        INSERT INTO studio_agenda_fts (entity_type, entity_id, title, body, meta)
        SELECT
            'patient',
            id_patient,
            COALESCE(full_name, ''),
            TRIM(COALESCE(fiscal_code, '') || ' ' || COALESCE(phone, '') || ' ' || COALESCE(email, '') || ' ' || COALESCE(address, '') || ' ' || COALESCE(notes, '')),
            COALESCE(source_adapter, '')
        FROM patients
        """
    )
    conn.execute(
        """
        INSERT INTO studio_agenda_fts (entity_type, entity_id, title, body, meta)
        SELECT
            'appointment',
            id_appointment,
            TRIM(COALESCE(patient_name, '') || ' ' || COALESCE(service_type, '')),
            TRIM(COALESCE(start_at, '') || ' ' || COALESCE(location, '') || ' ' || COALESCE(status, '') || ' ' || COALESCE(logistics_notes, '')),
            COALESCE(source_adapter, '')
        FROM appointments
        """
    )
    conn.execute(
        """
        INSERT INTO studio_agenda_fts (entity_type, entity_id, title, body, meta)
        SELECT
            'clinical_record',
            id_record,
            COALESCE(title, ''),
            TRIM(COALESCE(record_date, '') || ' ' || COALESCE(category, '') || ' ' || COALESCE(content, '')),
            COALESCE(id_patient, '')
        FROM clinical_records
        """
    )
    conn.execute(
        """
        INSERT INTO studio_agenda_fts (entity_type, entity_id, title, body, meta)
        SELECT
            'billing',
            id_billing,
            TRIM(COALESCE(doc_number, '') || ' ' || COALESCE(description, '')),
            TRIM(COALESCE(doc_date, '') || ' ' || COALESCE(status, '') || ' ' || CAST(COALESCE(amount, 0) AS TEXT)),
            COALESCE(id_patient, '')
        FROM billing_records
        """
    )


def _find_existing_patient(
    conn: sqlite3.Connection,
    source_adapter: str,
    external_id: str,
    fiscal_code: str,
    full_name: str,
    phone: str,
) -> Optional[str]:
    if external_id:
        row = conn.execute(
            "SELECT id_patient FROM patients WHERE source_adapter = ? AND external_id = ? LIMIT 1",
            (source_adapter, external_id),
        ).fetchone()
        if row:
            return str(row[0])
    cf = _norm_cf(fiscal_code)
    if cf:
        row = conn.execute(
            "SELECT id_patient FROM patients WHERE UPPER(REPLACE(fiscal_code, ' ', '')) = ? LIMIT 1",
            (cf,),
        ).fetchone()
        if row:
            return str(row[0])
    n_name = _norm_name(full_name)
    n_phone = _norm_phone(phone)
    if n_name and n_phone:
        rows = conn.execute(
            "SELECT id_patient, full_name, phone FROM patients WHERE LOWER(TRIM(full_name)) = ?",
            (n_name,),
        ).fetchall()
        for r in rows:
            if _norm_phone(r[2]) == n_phone:
                return str(r[0])
    return None


def _upsert_patient_tx(
    conn: sqlite3.Connection,
    item: Dict[str, Any],
    source_adapter: str,
    now_ts: str,
) -> str:
    ext_id = _norm_str(item.get("external_id"))
    first_name, last_name, full_name = _split_name(
        _norm_str(item.get("full_name")),
        _norm_str(item.get("first_name")),
        _norm_str(item.get("last_name")),
    )
    cf = _norm_cf(item.get("fiscal_code"))
    phone = _norm_str(item.get("phone"))

    existing_id = _norm_str(item.get("id_patient"))
    if existing_id:
        row = conn.execute("SELECT id_patient FROM patients WHERE id_patient = ?", (existing_id,)).fetchone()
        if not row:
            existing_id = ""
    if not existing_id:
        existing_id = _find_existing_patient(conn, source_adapter, ext_id, cf, full_name, phone) or ""

    pid = existing_id or _norm_str(item.get("id_patient")) or f"pat_{uuid.uuid4().hex[:12]}"
    tags = item.get("tags")
    tags_json = _json_text(tags if isinstance(tags, list) else []) if tags is not None else _norm_str(item.get("tags_json")) or "[]"
    consent = 1 if item.get("consent_privacy") in (True, 1, "1", "true", "si", "sì", "yes") else 0
    active = 0 if item.get("active") in (False, 0, "0", "false") else 1

    if existing_id:
        conn.execute(
            """
            UPDATE patients SET
                source_adapter = COALESCE(NULLIF(?, ''), source_adapter),
                external_id = COALESCE(NULLIF(?, ''), external_id),
                first_name = COALESCE(NULLIF(?, ''), first_name),
                last_name = COALESCE(NULLIF(?, ''), last_name),
                full_name = COALESCE(NULLIF(?, ''), full_name),
                fiscal_code = COALESCE(NULLIF(?, ''), fiscal_code),
                birth_date = COALESCE(NULLIF(?, ''), birth_date),
                phone = COALESCE(NULLIF(?, ''), phone),
                phone_alt = COALESCE(NULLIF(?, ''), phone_alt),
                email = COALESCE(NULLIF(?, ''), email),
                address = COALESCE(NULLIF(?, ''), address),
                notes = COALESCE(NULLIF(?, ''), notes),
                tags_json = COALESCE(NULLIF(?, '[]'), tags_json),
                consent_privacy = MAX(consent_privacy, ?),
                active = ?,
                raw_json = ?,
                updated_at = ?,
                synced_at = ?
            WHERE id_patient = ?
            """,
            (
                source_adapter,
                ext_id,
                first_name,
                last_name,
                full_name,
                cf,
                _norm_str(item.get("birth_date")),
                phone,
                _norm_str(item.get("phone_alt")),
                _norm_str(item.get("email")),
                _norm_str(item.get("address")),
                _norm_str(item.get("notes")),
                tags_json,
                consent,
                active,
                _json_text(item.get("raw_json", item)),
                now_ts,
                now_ts,
                pid,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO patients (
                id_patient, source_adapter, external_id, first_name, last_name, full_name,
                fiscal_code, birth_date, phone, phone_alt, email, address, notes,
                tags_json, consent_privacy, active, raw_json, created_at, updated_at, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                source_adapter,
                ext_id,
                first_name,
                last_name,
                full_name or "Paziente senza nome",
                cf,
                _norm_str(item.get("birth_date")),
                phone,
                _norm_str(item.get("phone_alt")),
                _norm_str(item.get("email")),
                _norm_str(item.get("address")),
                _norm_str(item.get("notes")),
                tags_json,
                consent,
                active,
                _json_text(item.get("raw_json", item)),
                now_ts,
                now_ts,
                now_ts,
            ),
        )
    return pid


def _resolve_patient_ref_tx(
    conn: sqlite3.Connection,
    item: Dict[str, Any],
    ext_patient_map: Dict[str, str],
    source_adapter: str,
    now_ts: str,
) -> Optional[str]:
    pid = _norm_str(item.get("id_patient"))
    if pid:
        row = conn.execute("SELECT id_patient FROM patients WHERE id_patient = ?", (pid,)).fetchone()
        if row:
            return pid
    ext_pid = _norm_str(item.get("patient_external_id"))
    if ext_pid and ext_pid in ext_patient_map:
        return ext_patient_map[ext_pid]
    if ext_pid:
        row = conn.execute(
            "SELECT id_patient FROM patients WHERE source_adapter = ? AND external_id = ? LIMIT 1",
            (source_adapter, ext_pid),
        ).fetchone()
        if row:
            return str(row[0])
    pname = _norm_str(item.get("patient_name"))
    pphone = _norm_str(item.get("patient_phone"))
    pcf = _norm_cf(item.get("patient_fiscal_code"))
    if pcf or (pname and pphone):
        found = _find_existing_patient(conn, source_adapter, ext_pid, pcf, pname, pphone)
        if found:
            return found
    if pname:
        row = conn.execute(
            "SELECT id_patient FROM patients WHERE LOWER(TRIM(full_name)) = ? LIMIT 1",
            (_norm_name(pname),),
        ).fetchone()
        if row:
            return str(row[0])
    return None


def _upsert_appointment_tx(
    conn: sqlite3.Connection,
    item: Dict[str, Any],
    ext_patient_map: Dict[str, str],
    source_adapter: str,
    now_ts: str,
) -> str:
    ext_id = _norm_str(item.get("external_id"))
    start_at = _norm_str(item.get("start_at"))
    if not start_at:
        raise ValueError("Appuntamento privo di start_at")
    service_type = _norm_str(item.get("service_type"))
    pid = _resolve_patient_ref_tx(conn, item, ext_patient_map, source_adapter, now_ts)

    existing_id = _norm_str(item.get("id_appointment"))
    if existing_id:
        row = conn.execute("SELECT id_appointment FROM appointments WHERE id_appointment = ?", (existing_id,)).fetchone()
        if not row:
            existing_id = ""
    if not existing_id and ext_id:
        row = conn.execute(
            "SELECT id_appointment FROM appointments WHERE source_adapter = ? AND external_id = ? LIMIT 1",
            (source_adapter, ext_id),
        ).fetchone()
        if row:
            existing_id = str(row[0])
    if not existing_id and pid:
        row = conn.execute(
            "SELECT id_appointment FROM appointments WHERE id_patient = ? AND start_at = ? AND COALESCE(service_type, '') = ? LIMIT 1",
            (pid, start_at, service_type),
        ).fetchone()
        if row:
            existing_id = str(row[0])
    if not existing_id and not pid:
        pname = _norm_str(item.get("patient_name"))
        if pname:
            row = conn.execute(
                "SELECT id_appointment FROM appointments WHERE LOWER(TRIM(patient_name)) = ? AND start_at = ? LIMIT 1",
                (_norm_name(pname), start_at),
            ).fetchone()
            if row:
                existing_id = str(row[0])

    aid = existing_id or _norm_str(item.get("id_appointment")) or f"apt_{uuid.uuid4().hex[:12]}"
    duration = _to_int(item.get("duration_min"), 30) or 30
    status = _norm_str(item.get("status")).lower() or "booked"
    if status not in ("booked", "confirmed", "completed", "cancelled", "no_show"):
        status = "booked"

    patient_name = _norm_str(item.get("patient_name"))
    patient_phone = _norm_str(item.get("patient_phone"))
    patient_email = _norm_str(item.get("patient_email"))
    if pid and (not patient_name or not patient_phone or not patient_email):
        prow = conn.execute(
            "SELECT full_name, phone, email FROM patients WHERE id_patient = ?",
            (pid,),
        ).fetchone()
        if prow:
            patient_name = patient_name or _norm_str(prow[0])
            patient_phone = patient_phone or _norm_str(prow[1])
            patient_email = patient_email or _norm_str(prow[2])

    if existing_id:
        # Preserva SEMPRE gcal_event_id, gcal_calendar_id, gcal_sync_hash esistenti!
        conn.execute(
            """
            UPDATE appointments SET
                id_patient = COALESCE(?, id_patient),
                source_adapter = COALESCE(NULLIF(?, ''), source_adapter),
                external_id = COALESCE(NULLIF(?, ''), external_id),
                patient_name = COALESCE(NULLIF(?, ''), patient_name),
                patient_phone = COALESCE(NULLIF(?, ''), patient_phone),
                patient_email = COALESCE(NULLIF(?, ''), patient_email),
                start_at = ?,
                end_at = COALESCE(NULLIF(?, ''), end_at),
                duration_min = ?,
                service_type = COALESCE(NULLIF(?, ''), service_type),
                location = COALESCE(NULLIF(?, ''), location),
                status = ?,
                logistics_notes = COALESCE(NULLIF(?, ''), logistics_notes),
                raw_json = ?,
                updated_at = ?,
                synced_at = ?
            WHERE id_appointment = ?
            """,
            (
                pid,
                source_adapter,
                ext_id,
                patient_name,
                patient_phone,
                patient_email,
                start_at,
                _norm_str(item.get("end_at")),
                duration,
                service_type,
                _norm_str(item.get("location")),
                status,
                _norm_str(item.get("logistics_notes")),
                _json_text(item.get("raw_json", item)),
                now_ts,
                now_ts,
                aid,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO appointments (
                id_appointment, id_patient, source_adapter, external_id,
                patient_name, patient_phone, patient_email,
                start_at, end_at, duration_min, service_type, location,
                status, logistics_notes, gcal_event_id, gcal_calendar_id, gcal_sync_hash,
                raw_json, created_at, updated_at, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                aid,
                pid,
                source_adapter,
                ext_id,
                patient_name,
                patient_phone,
                patient_email,
                start_at,
                _norm_str(item.get("end_at")),
                duration,
                service_type,
                _norm_str(item.get("location")),
                status,
                _norm_str(item.get("logistics_notes")),
                _norm_str(item.get("gcal_event_id")),
                _norm_str(item.get("gcal_calendar_id")),
                _norm_str(item.get("gcal_sync_hash")),
                _json_text(item.get("raw_json", item)),
                now_ts,
                now_ts,
                now_ts,
            ),
        )
    return aid


def _upsert_clinical_tx(
    conn: sqlite3.Connection,
    item: Dict[str, Any],
    ext_patient_map: Dict[str, str],
    source_adapter: str,
    now_ts: str,
) -> str:
    ext_id = _norm_str(item.get("external_id"))
    pid = _resolve_patient_ref_tx(conn, item, ext_patient_map, source_adapter, now_ts)
    existing_id = _norm_str(item.get("id_record"))
    if existing_id:
        row = conn.execute("SELECT id_record FROM clinical_records WHERE id_record = ?", (existing_id,)).fetchone()
        if not row:
            existing_id = ""
    if not existing_id and ext_id:
        row = conn.execute(
            "SELECT id_record FROM clinical_records WHERE source_adapter = ? AND external_id = ? LIMIT 1",
            (source_adapter, ext_id),
        ).fetchone()
        if row:
            existing_id = str(row[0])

    rid = existing_id or _norm_str(item.get("id_record")) or f"clin_{uuid.uuid4().hex[:12]}"
    if existing_id:
        conn.execute(
            """
            UPDATE clinical_records SET
                id_patient = COALESCE(?, id_patient),
                id_appointment = COALESCE(NULLIF(?, ''), id_appointment),
                record_date = COALESCE(NULLIF(?, ''), record_date),
                category = COALESCE(NULLIF(?, ''), category),
                title = COALESCE(NULLIF(?, ''), title),
                content = COALESCE(NULLIF(?, ''), content),
                raw_json = ?,
                synced_at = ?
            WHERE id_record = ?
            """,
            (
                pid,
                _norm_str(item.get("id_appointment")),
                _norm_str(item.get("record_date")),
                _norm_str(item.get("category")) or "episode",
                _norm_str(item.get("title")),
                _norm_str(item.get("content")),
                _json_text(item.get("raw_json", item)),
                now_ts,
                rid,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO clinical_records (
                id_record, id_patient, id_appointment, source_adapter, external_id,
                record_date, category, title, content, raw_json, created_at, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rid,
                pid,
                _norm_str(item.get("id_appointment")),
                source_adapter,
                ext_id,
                _norm_str(item.get("record_date")) or date.today().isoformat(),
                _norm_str(item.get("category")) or "episode",
                _norm_str(item.get("title")),
                _norm_str(item.get("content")),
                _json_text(item.get("raw_json", item)),
                now_ts,
                now_ts,
            ),
        )
    return rid


def _upsert_attachment_tx(
    conn: sqlite3.Connection,
    item: Dict[str, Any],
    ext_patient_map: Dict[str, str],
    source_adapter: str,
    now_ts: str,
) -> str:
    ext_id = _norm_str(item.get("external_id"))
    pid = _resolve_patient_ref_tx(conn, item, ext_patient_map, source_adapter, now_ts)
    local_path = _norm_str(item.get("local_path"))
    file_name = _norm_str(item.get("file_name")) or (Path(local_path).name if local_path else "allegato")
    sha = _norm_str(item.get("sha256"))
    size_bytes = _to_int(item.get("size_bytes"), 0)

    if local_path:
        lp = Path(local_path)
        if lp.is_file():
            if not sha:
                sha = _compute_file_sha256(lp)
            if not size_bytes:
                size_bytes = lp.stat().st_size

    existing_id = _norm_str(item.get("id_attachment"))
    if existing_id:
        row = conn.execute("SELECT id_attachment FROM attachments WHERE id_attachment = ?", (existing_id,)).fetchone()
        if not row:
            existing_id = ""
    if not existing_id and ext_id:
        row = conn.execute(
            "SELECT id_attachment FROM attachments WHERE source_adapter = ? AND external_id = ? LIMIT 1",
            (source_adapter, ext_id),
        ).fetchone()
        if row:
            existing_id = str(row[0])
    if not existing_id and sha:
        row = conn.execute(
            "SELECT id_attachment FROM attachments WHERE sha256 = ? AND file_name = ? LIMIT 1",
            (sha, file_name),
        ).fetchone()
        if row:
            existing_id = str(row[0])

    att_id = existing_id or _norm_str(item.get("id_attachment")) or f"att_{uuid.uuid4().hex[:12]}"
    if existing_id:
        conn.execute(
            """
            UPDATE attachments SET
                id_patient = COALESCE(?, id_patient),
                id_record = COALESCE(NULLIF(?, ''), id_record),
                file_name = ?,
                local_path = COALESCE(NULLIF(?, ''), local_path),
                mime_type = COALESCE(NULLIF(?, ''), mime_type),
                size_bytes = ?,
                sha256 = COALESCE(NULLIF(?, ''), sha256),
                raw_json = ?
            WHERE id_attachment = ?
            """,
            (
                pid,
                _norm_str(item.get("id_record")),
                file_name,
                local_path,
                _norm_str(item.get("mime_type")),
                size_bytes,
                sha,
                _json_text(item.get("raw_json", item)),
                att_id,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO attachments (
                id_attachment, id_patient, id_record, source_adapter, external_id,
                file_name, local_path, mime_type, size_bytes, sha256, captured_at, raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                att_id,
                pid,
                _norm_str(item.get("id_record")),
                source_adapter,
                ext_id,
                file_name,
                local_path,
                _norm_str(item.get("mime_type")),
                size_bytes,
                sha,
                _norm_str(item.get("captured_at")) or now_ts,
                _json_text(item.get("raw_json", item)),
            ),
        )
    return att_id


def _upsert_billing_tx(
    conn: sqlite3.Connection,
    item: Dict[str, Any],
    ext_patient_map: Dict[str, str],
    source_adapter: str,
    now_ts: str,
) -> str:
    ext_id = _norm_str(item.get("external_id"))
    pid = _resolve_patient_ref_tx(conn, item, ext_patient_map, source_adapter, now_ts)
    doc_number = _norm_str(item.get("doc_number"))
    existing_id = _norm_str(item.get("id_billing"))
    if existing_id:
        row = conn.execute("SELECT id_billing FROM billing_records WHERE id_billing = ?", (existing_id,)).fetchone()
        if not row:
            existing_id = ""
    if not existing_id and ext_id:
        row = conn.execute(
            "SELECT id_billing FROM billing_records WHERE source_adapter = ? AND external_id = ? LIMIT 1",
            (source_adapter, ext_id),
        ).fetchone()
        if row:
            existing_id = str(row[0])
    if not existing_id and doc_number:
        row = conn.execute(
            "SELECT id_billing FROM billing_records WHERE doc_number = ? LIMIT 1",
            (doc_number,),
        ).fetchone()
        if row:
            existing_id = str(row[0])

    bid = existing_id or _norm_str(item.get("id_billing")) or f"bill_{uuid.uuid4().hex[:12]}"
    amount = _to_float(item.get("amount"), 0.0)
    paid_amount = _to_float(item.get("paid_amount"), 0.0)
    status = _norm_str(item.get("status")).lower()
    if not status:
        if amount > 0 and paid_amount >= amount:
            status = "paid"
        elif paid_amount > 0:
            status = "partial"
        else:
            status = "unpaid"

    if existing_id:
        conn.execute(
            """
            UPDATE billing_records SET
                id_patient = COALESCE(?, id_patient),
                id_appointment = COALESCE(NULLIF(?, ''), id_appointment),
                doc_number = COALESCE(NULLIF(?, ''), doc_number),
                doc_date = COALESCE(NULLIF(?, ''), doc_date),
                description = COALESCE(NULLIF(?, ''), description),
                amount = ?,
                paid_amount = ?,
                currency = COALESCE(NULLIF(?, ''), currency),
                status = ?,
                raw_json = ?,
                synced_at = ?
            WHERE id_billing = ?
            """,
            (
                pid,
                _norm_str(item.get("id_appointment")),
                doc_number,
                _norm_str(item.get("doc_date")),
                _norm_str(item.get("description")),
                amount,
                paid_amount,
                _norm_str(item.get("currency")) or "EUR",
                status,
                _json_text(item.get("raw_json", item)),
                now_ts,
                bid,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO billing_records (
                id_billing, id_patient, id_appointment, source_adapter, external_id,
                doc_number, doc_date, description, amount, paid_amount, currency, status,
                raw_json, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bid,
                pid,
                _norm_str(item.get("id_appointment")),
                source_adapter,
                ext_id,
                doc_number,
                _norm_str(item.get("doc_date")),
                _norm_str(item.get("description")),
                amount,
                paid_amount,
                _norm_str(item.get("currency")) or "EUR",
                status,
                _json_text(item.get("raw_json", item)),
                now_ts,
            ),
        )
    return bid


def upsert_sync_bundle(
    db_path: Path | str,
    bundle: Dict[str, Any],
    adapter: str,
    mode: str = "incremental",
) -> Dict[str, Any]:
    """Esegue upsert idempotente di un bundle normalizzato e aggiorna FTS5 + sync_runs."""
    path = init_db(db_path)
    started_at = _now_iso()
    conn = sqlite3.connect(str(path))
    counts = {
        "patients": 0,
        "appointments": 0,
        "clinical_records": 0,
        "attachments": 0,
        "billing_records": 0,
    }
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        ext_patient_map: Dict[str, str] = {}

        for p in bundle.get("patients") or []:
            if not isinstance(p, dict):
                continue
            pid = _upsert_patient_tx(conn, p, adapter, started_at)
            ext_id = _norm_str(p.get("external_id"))
            if ext_id:
                ext_patient_map[ext_id] = pid
            counts["patients"] += 1

        for a in bundle.get("appointments") or []:
            if not isinstance(a, dict) or not _norm_str(a.get("start_at")):
                continue
            _upsert_appointment_tx(conn, a, ext_patient_map, adapter, started_at)
            counts["appointments"] += 1

        for c in bundle.get("clinical_records") or []:
            if not isinstance(c, dict):
                continue
            _upsert_clinical_tx(conn, c, ext_patient_map, adapter, started_at)
            counts["clinical_records"] += 1

        for att in bundle.get("attachments") or []:
            if not isinstance(att, dict):
                continue
            _upsert_attachment_tx(conn, att, ext_patient_map, adapter, started_at)
            counts["attachments"] += 1

        for b in bundle.get("billing_records") or []:
            if not isinstance(b, dict):
                continue
            _upsert_billing_tx(conn, b, ext_patient_map, adapter, started_at)
            counts["billing_records"] += 1

        _rebuild_fts(conn)
        finished_at = _now_iso()
        conn.execute(
            """
            INSERT INTO sync_runs (adapter, mode, started_at, finished_at, status, counts_json, error_message)
            VALUES (?, ?, ?, ?, 'ok', ?, '')
            """,
            (adapter, mode, started_at, finished_at, _json_text(counts)),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return counts


def record_sync_error(db_path: Path | str, adapter: str, mode: str, error_message: str) -> None:
    path = init_db(db_path)
    now_ts = _now_iso()
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            INSERT INTO sync_runs (adapter, mode, started_at, finished_at, status, counts_json, error_message)
            VALUES (?, ?, ?, ?, 'error', '{}', ?)
            """,
            (adapter, mode, now_ts, now_ts, str(error_message)[:1000]),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Local CRUD (modalità `local_only` post-migrazione)
# ---------------------------------------------------------------------------

def create_or_update_patient(db_path: Path | str, data: Dict[str, Any]) -> Dict[str, Any]:
    path = init_db(db_path)
    now_ts = _now_iso()
    adapter = _norm_str(data.get("source_adapter")) or "local_only"
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        pid = _upsert_patient_tx(conn, data, adapter, now_ts)
        _rebuild_fts(conn)
        conn.commit()
    finally:
        conn.close()
    rows = query_patients(path, limit=1, id_patient=pid)
    return rows[0] if rows else {"id_patient": pid}


def create_or_update_appointment(db_path: Path | str, data: Dict[str, Any]) -> Dict[str, Any]:
    path = init_db(db_path)
    now_ts = _now_iso()
    adapter = _norm_str(data.get("source_adapter")) or "local_only"
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        aid = _upsert_appointment_tx(conn, data, {}, adapter, now_ts)
        _rebuild_fts(conn)
        conn.commit()
    finally:
        conn.close()
    conn_ro = _connect_ro(path)
    if not conn_ro:
        return {"id_appointment": aid}
    try:
        row = conn_ro.execute(
            """
            SELECT id_appointment, id_patient, source_adapter, external_id,
                   patient_name, patient_phone, patient_email,
                   start_at, end_at, duration_min, service_type, location,
                   status, logistics_notes, gcal_event_id, gcal_calendar_id,
                   created_at, updated_at, synced_at
            FROM appointments WHERE id_appointment = ?
            """,
            (aid,),
        ).fetchone()
        return row or {"id_appointment": aid}
    finally:
        conn_ro.close()


def add_clinical_record(db_path: Path | str, data: Dict[str, Any]) -> Dict[str, Any]:
    path = init_db(db_path)
    now_ts = _now_iso()
    adapter = _norm_str(data.get("source_adapter")) or "local_only"
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        rid = _upsert_clinical_tx(conn, data, {}, adapter, now_ts)
        _rebuild_fts(conn)
        conn.commit()
    finally:
        conn.close()
    return {"id_record": rid, "ok": True}


def register_attachment(
    db_path: Path | str,
    data: Dict[str, Any],
    attachments_dir: Optional[Path | str] = None,
    copy_file: bool = False,
) -> Dict[str, Any]:
    path = init_db(db_path)
    now_ts = _now_iso()
    adapter = _norm_str(data.get("source_adapter")) or "local_only"
    item = dict(data)
    src = Path(_norm_str(item.get("local_path")))
    if copy_file and attachments_dir and src.is_file():
        dest_dir = Path(attachments_dir).expanduser().resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        sha = _compute_file_sha256(src)
        safe_name = re.sub(r"[^\w.\-]", "_", src.name)
        dest = dest_dir / f"{sha[:10]}_{safe_name}"
        if not dest.exists():
            shutil.copy2(src, dest)
        item["local_path"] = str(dest)
        item["file_name"] = item.get("file_name") or src.name
        item["sha256"] = sha
        item["size_bytes"] = dest.stat().st_size

    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        att_id = _upsert_attachment_tx(conn, item, {}, adapter, now_ts)
        conn.commit()
    finally:
        conn.close()
    return {"id_attachment": att_id, "local_path": item.get("local_path"), "sha256": item.get("sha256")}


def update_appointment_gcal_link(
    db_path: Path | str,
    id_appointment: str,
    gcal_event_id: str,
    gcal_calendar_id: str,
    gcal_sync_hash: str,
) -> None:
    path = init_db(db_path)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            UPDATE appointments
            SET gcal_event_id = ?, gcal_calendar_id = ?, gcal_sync_hash = ?, updated_at = ?
            WHERE id_appointment = ?
            """,
            (gcal_event_id, gcal_calendar_id, gcal_sync_hash, _now_iso(), id_appointment),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Query READ-ONLY (mai esporre `raw_json`)
# ---------------------------------------------------------------------------

def query_db_stats(db_path: Path | str) -> Dict[str, Any]:
    path = Path(db_path).expanduser().resolve()
    conn = _connect_ro(path)
    if not conn:
        return {
            "exists": False,
            "path": str(path),
            "counts": {
                "patients": 0,
                "appointments": 0,
                "appointments_future": 0,
                "appointments_gcal_linked": 0,
                "clinical_records": 0,
                "attachments": 0,
                "billing_records": 0,
            },
            "last_sync": None,
        }
    try:
        today_iso = date.today().isoformat()
        counts = {
            "patients": conn.execute("SELECT COUNT(*) AS c FROM patients").fetchone()["c"],
            "appointments": conn.execute("SELECT COUNT(*) AS c FROM appointments").fetchone()["c"],
            "appointments_future": conn.execute(
                "SELECT COUNT(*) AS c FROM appointments WHERE substr(start_at, 1, 10) >= ? AND status NOT IN ('cancelled', 'no_show')",
                (today_iso,),
            ).fetchone()["c"],
            "appointments_gcal_linked": conn.execute(
                "SELECT COUNT(*) AS c FROM appointments WHERE COALESCE(gcal_event_id, '') != ''"
            ).fetchone()["c"],
            "clinical_records": conn.execute("SELECT COUNT(*) AS c FROM clinical_records").fetchone()["c"],
            "attachments": conn.execute("SELECT COUNT(*) AS c FROM attachments").fetchone()["c"],
            "billing_records": conn.execute("SELECT COUNT(*) AS c FROM billing_records").fetchone()["c"],
        }
        last_sync = conn.execute(
            "SELECT id_run, adapter, mode, started_at, finished_at, status, counts_json, error_message FROM sync_runs ORDER BY id_run DESC LIMIT 1"
        ).fetchone()
        return {
            "exists": True,
            "path": str(path),
            "counts": counts,
            "last_sync": last_sync,
        }
    finally:
        conn.close()


def query_patients(
    db_path: Path | str,
    query: Optional[str] = None,
    fiscal_code: Optional[str] = None,
    id_patient: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    conn = _connect_ro(db_path)
    if not conn:
        return []
    try:
        clauses: List[str] = []
        params: List[Any] = []
        if id_patient:
            clauses.append("id_patient = ?")
            params.append(id_patient.strip())
        if fiscal_code:
            clauses.append("UPPER(REPLACE(fiscal_code, ' ', '')) = ?")
            params.append(_norm_cf(fiscal_code))
        if query:
            like = f"%{query.strip()}%"
            clauses.append("(full_name LIKE ? OR fiscal_code LIKE ? OR phone LIKE ? OR email LIKE ?)")
            params.extend([like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id_patient, source_adapter, external_id, first_name, last_name, full_name,
                   fiscal_code, birth_date, phone, phone_alt, email, address, notes,
                   tags_json, consent_privacy, active, created_at, updated_at, synced_at
            FROM patients
            {where}
            ORDER BY full_name ASC
            LIMIT ?
        """
        params.append(max(1, int(limit)))
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_appointments(
    db_path: Path | str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    status: Optional[str] = None,
    patient_query: Optional[str] = None,
    future_only: bool = False,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    conn = _connect_ro(db_path)
    if not conn:
        return []
    try:
        clauses: List[str] = []
        params: List[Any] = []
        if future_only:
            clauses.append("substr(start_at, 1, 10) >= ?")
            params.append(date.today().isoformat())
        if date_from:
            clauses.append("substr(start_at, 1, 10) >= ?")
            params.append(date_from[:10])
        if date_to:
            clauses.append("substr(start_at, 1, 10) <= ?")
            params.append(date_to[:10])
        if status:
            clauses.append("LOWER(status) = ?")
            params.append(status.strip().lower())
        if patient_query:
            like = f"%{patient_query.strip()}%"
            clauses.append("(patient_name LIKE ? OR patient_phone LIKE ? OR patient_email LIKE ? OR id_patient = ?)")
            params.extend([like, like, like, patient_query.strip()])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id_appointment, id_patient, source_adapter, external_id,
                   patient_name, patient_phone, patient_email,
                   start_at, end_at, duration_min, service_type, location,
                   status, logistics_notes, gcal_event_id, gcal_calendar_id, gcal_sync_hash,
                   created_at, updated_at, synced_at
            FROM appointments
            {where}
            ORDER BY start_at ASC
            LIMIT ?
        """
        params.append(max(1, int(limit)))
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_clinical_records(
    db_path: Path | str,
    id_patient: Optional[str] = None,
    patient_query: Optional[str] = None,
    limit: int = 200,
) -> Dict[str, Any]:
    conn = _connect_ro(db_path)
    if not conn:
        return {"records": [], "attachments": []}
    try:
        clauses: List[str] = []
        params: List[Any] = []
        att_clauses: List[str] = []
        att_params: List[Any] = []

        if id_patient:
            clauses.append("c.id_patient = ?")
            params.append(id_patient.strip())
            att_clauses.append("a.id_patient = ?")
            att_params.append(id_patient.strip())
        elif patient_query:
            like = f"%{patient_query.strip()}%"
            clauses.append("(p.full_name LIKE ? OR p.fiscal_code LIKE ? OR c.id_patient = ?)")
            params.extend([like, like, patient_query.strip()])
            att_clauses.append("(p.full_name LIKE ? OR p.fiscal_code LIKE ? OR a.id_patient = ?)")
            att_params.extend([like, like, patient_query.strip()])

        where_c = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        where_a = f"WHERE {' AND '.join(att_clauses)}" if att_clauses else ""

        records = conn.execute(
            f"""
            SELECT c.id_record, c.id_patient, p.full_name AS patient_name, c.id_appointment,
                   c.source_adapter, c.record_date, c.category, c.title, c.content, c.created_at
            FROM clinical_records c
            LEFT JOIN patients p ON p.id_patient = c.id_patient
            {where_c}
            ORDER BY c.record_date DESC, c.created_at DESC
            LIMIT ?
            """,
            [*params, max(1, int(limit))],
        ).fetchall()

        attachments = conn.execute(
            f"""
            SELECT a.id_attachment, a.id_patient, p.full_name AS patient_name, a.id_record,
                   a.file_name, a.local_path, a.mime_type, a.size_bytes, a.sha256, a.captured_at
            FROM attachments a
            LEFT JOIN patients p ON p.id_patient = a.id_patient
            {where_a}
            ORDER BY a.captured_at DESC
            LIMIT ?
            """,
            [*att_params, max(1, int(limit))],
        ).fetchall()
        return {"records": records, "attachments": attachments}
    finally:
        conn.close()


def query_billing(
    db_path: Path | str,
    id_patient: Optional[str] = None,
    unpaid_only: bool = False,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    conn = _connect_ro(db_path)
    if not conn:
        return []
    try:
        clauses: List[str] = []
        params: List[Any] = []
        if id_patient:
            clauses.append("b.id_patient = ?")
            params.append(id_patient.strip())
        if unpaid_only:
            clauses.append("LOWER(b.status) IN ('unpaid', 'partial')")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return conn.execute(
            f"""
            SELECT b.id_billing, b.id_patient, p.full_name AS patient_name, b.id_appointment,
                   b.source_adapter, b.doc_number, b.doc_date, b.description,
                   b.amount, b.paid_amount, b.currency, b.status, b.synced_at
            FROM billing_records b
            LEFT JOIN patients p ON p.id_patient = b.id_patient
            {where}
            ORDER BY b.doc_date DESC
            LIMIT ?
            """,
            [*params, max(1, int(limit))],
        ).fetchall()
    finally:
        conn.close()


def query_search(
    db_path: Path | str,
    query: str,
    entity_type: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    conn = _connect_ro(db_path)
    if not conn:
        return []
    q = (query or "").strip()
    if not q:
        conn.close()
        return []
    try:
        safe_q = re.sub(r'["\'*():^]', " ", q).strip()
        tokens = [t for t in safe_q.split() if t]
        fts_expr = " AND ".join(f'"{t}"*' for t in tokens) if tokens else f'"{q}"'
        clauses = ["studio_agenda_fts MATCH ?"]
        params: List[Any] = [fts_expr]
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type.strip().lower())
        sql = f"""
            SELECT entity_type, entity_id, title, body, meta
            FROM studio_agenda_fts
            WHERE {' AND '.join(clauses)}
            LIMIT ?
        """
        params.append(max(1, int(limit)))
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            like = f"%{q}%"
            fb_clauses = ["(title LIKE ? OR body LIKE ?)"]
            fb_params: List[Any] = [like, like]
            if entity_type:
                fb_clauses.append("entity_type = ?")
                fb_params.append(entity_type.strip().lower())
            fb_params.append(max(1, int(limit)))
            return conn.execute(
                f"SELECT entity_type, entity_id, title, body, meta FROM studio_agenda_fts WHERE {' AND '.join(fb_clauses)} LIMIT ?",
                fb_params,
            ).fetchall()
    finally:
        conn.close()


def verify_backup_integrity(db_path: Path | str) -> Dict[str, Any]:
    """Verifica integrità SQLite, checksum SHA-256 degli allegati su disco e copertura agenda futura."""
    path = Path(db_path).expanduser().resolve()
    conn = _connect_ro(path)
    if not conn:
        return {
            "ok": False,
            "db_exists": False,
            "integrity_check": "missing",
            "counts": {},
            "attachments_checked": 0,
            "attachments_ok": 0,
            "attachments_missing": [],
            "attachments_corrupted": [],
            "future_appointments_total": 0,
            "future_appointments_gcal_linked": 0,
        }
    try:
        ic_row = conn.execute("PRAGMA integrity_check;").fetchone()
        ic_val = next(iter(ic_row.values())) if ic_row else "unknown"

        stats = query_db_stats(path)
        today_iso = date.today().isoformat()
        future_total = conn.execute(
            "SELECT COUNT(*) AS c FROM appointments WHERE substr(start_at, 1, 10) >= ? AND status NOT IN ('cancelled', 'no_show')",
            (today_iso,),
        ).fetchone()["c"]
        future_gcal = conn.execute(
            "SELECT COUNT(*) AS c FROM appointments WHERE substr(start_at, 1, 10) >= ? AND status NOT IN ('cancelled', 'no_show') AND COALESCE(gcal_event_id, '') != ''",
            (today_iso,),
        ).fetchone()["c"]

        atts = conn.execute(
            "SELECT id_attachment, file_name, local_path, sha256 FROM attachments"
        ).fetchall()
        missing: List[Dict[str, str]] = []
        corrupted: List[Dict[str, str]] = []
        ok_count = 0
        for a in atts:
            lp = Path(a["local_path"]) if a["local_path"] else None
            if not lp or not lp.is_file():
                missing.append({"id_attachment": a["id_attachment"], "file_name": a["file_name"], "local_path": a["local_path"]})
                continue
            expected_sha = (a["sha256"] or "").strip().lower()
            if expected_sha:
                actual_sha = _compute_file_sha256(lp).lower()
                if actual_sha != expected_sha:
                    corrupted.append(
                        {
                            "id_attachment": a["id_attachment"],
                            "file_name": a["file_name"],
                            "expected_sha256": expected_sha,
                            "actual_sha256": actual_sha,
                        }
                    )
                    continue
            ok_count += 1

        is_ok = (ic_val == "ok") and not missing and not corrupted
        return {
            "ok": is_ok,
            "db_exists": True,
            "db_path": str(path),
            "integrity_check": ic_val,
            "counts": stats.get("counts") or {},
            "attachments_checked": len(atts),
            "attachments_ok": ok_count,
            "attachments_missing": missing,
            "attachments_corrupted": corrupted,
            "future_appointments_total": future_total,
            "future_appointments_gcal_linked": future_gcal,
        }
    finally:
        conn.close()
