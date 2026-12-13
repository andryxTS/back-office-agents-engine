#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/kross_booking/db.py
-------------------------
Motore SQLite + FTS5 locale per Kross Booking (`<USER_ROOT>/data/kross_booking.sqlite`).
Tutte le query di consultazione operano in modalità rigorosamente READ-ONLY
(`mode=ro` + `PRAGMA query_only = ON`) e non espongono mai `raw_json`.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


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
        return float(str(val).replace(",", "."))
    except (ValueError, TypeError):
        return default


def _to_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(str(val).replace(",", ".")))
    except (ValueError, TypeError):
        return default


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
            CREATE TABLE IF NOT EXISTS properties (
                id_property INTEGER PRIMARY KEY,
                code TEXT,
                name TEXT NOT NULL,
                unit_type TEXT,
                address TEXT,
                owner_name TEXT,
                active INTEGER DEFAULT 1,
                raw_json TEXT,
                synced_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reservations (
                id_reservation INTEGER PRIMARY KEY,
                id_property INTEGER REFERENCES properties(id_property),
                cod_reservation TEXT,
                ota_id TEXT,
                channel TEXT,
                status TEXT,
                arrival TEXT,
                departure TEXT,
                nights INTEGER DEFAULT 0,
                adults INTEGER DEFAULT 0,
                children INTEGER DEFAULT 0,
                guest_name TEXT,
                guest_email TEXT,
                guest_phone TEXT,
                room_label TEXT,
                total_amount REAL DEFAULT 0,
                paid_amount REAL DEFAULT 0,
                balance_due REAL DEFAULT 0,
                city_tax REAL DEFAULT 0,
                currency TEXT DEFAULT 'EUR',
                notes TEXT,
                updated_at TEXT,
                synced_at TEXT NOT NULL,
                raw_json TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_res_arrival ON reservations(arrival);
            CREATE INDEX IF NOT EXISTS idx_res_departure ON reservations(departure);
            CREATE INDEX IF NOT EXISTS idx_res_status ON reservations(status);
            CREATE INDEX IF NOT EXISTS idx_res_property ON reservations(id_property);

            CREATE TABLE IF NOT EXISTS guests (
                id_guest TEXT PRIMARY KEY,
                id_reservation INTEGER REFERENCES reservations(id_reservation),
                full_name TEXT,
                email TEXT,
                phone TEXT,
                nationality TEXT,
                document_type TEXT,
                document_number TEXT,
                checkin_status TEXT,
                raw_json TEXT,
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_guests_res ON guests(id_reservation);

            CREATE TABLE IF NOT EXISTS charges_payments (
                id_entry TEXT PRIMARY KEY,
                id_reservation INTEGER REFERENCES reservations(id_reservation),
                id_property INTEGER,
                entry_type TEXT,
                category TEXT,
                description TEXT,
                amount REAL DEFAULT 0,
                currency TEXT DEFAULT 'EUR',
                payment_method TEXT,
                entry_date TEXT,
                doc_number TEXT,
                status TEXT,
                raw_json TEXT,
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_cp_res ON charges_payments(id_reservation);
            CREATE INDEX IF NOT EXISTS idx_cp_date ON charges_payments(entry_date);
            CREATE INDEX IF NOT EXISTS idx_cp_type ON charges_payments(entry_type);

            CREATE TABLE IF NOT EXISTS checklists_contracts (
                id_item TEXT PRIMARY KEY,
                id_reservation INTEGER REFERENCES reservations(id_reservation),
                id_property INTEGER,
                item_type TEXT,
                title TEXT,
                status TEXT,
                completed_at TEXT,
                summary_text TEXT,
                raw_json TEXT,
                synced_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_cc_res ON checklists_contracts(id_reservation);

            CREATE TABLE IF NOT EXISTS sync_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                provider TEXT NOT NULL,
                mode TEXT NOT NULL,
                status TEXT NOT NULL,
                records_upserted INTEGER DEFAULT 0,
                error_message TEXT
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS kross_search_fts USING fts5(
                id_reservation UNINDEXED,
                cod_reservation,
                ota_id,
                guest_name,
                guest_email,
                guest_phone,
                property_name,
                room_label,
                channel,
                notes
            );
            """
        )
        conn.commit()
    finally:
        conn.close()
    return path


def _open_ro(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Database Kross Booking non trovato: {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = _dict_factory
    conn.execute("PRAGMA query_only = ON;")
    return conn


def record_sync_error(
    db_path: Path | str,
    provider: str,
    mode: str,
    error_message: str,
    started_at: Optional[str] = None,
) -> None:
    """Registra un errore di sincronizzazione in `sync_log`."""
    path = init_db(db_path)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            INSERT INTO sync_log (started_at, finished_at, provider, mode, status, records_upserted, error_message)
            VALUES (?, ?, ?, ?, 'error', 0, ?)
            """,
            (started_at or _now_iso(), _now_iso(), provider, mode, str(error_message)[:1000]),
        )
        conn.commit()
    finally:
        conn.close()


def upsert_sync_bundle(
    db_path: Path | str,
    bundle: Dict[str, Any],
    provider: str,
    mode: str = "incremental",
    started_at: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Salva in modo atomico e idempotente un bundle sincronizzato in SQLite,
    aggiornando l'indice FTS5 e scrivendo una riga in `sync_log`.
    """
    path = init_db(db_path)
    now = _now_iso()
    start_ts = started_at or now

    properties = list(bundle.get("properties") or [])
    reservations = list(bundle.get("reservations") or [])
    guests = list(bundle.get("guests") or [])
    charges_payments = list(bundle.get("charges_payments") or [])
    checklists_contracts = list(bundle.get("checklists_contracts") or [])

    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("BEGIN IMMEDIATE;")

        prop_names: Dict[int, str] = {}
        for p in properties:
            pid = _to_int(p.get("id_property"))
            if pid <= 0:
                continue
            name = str(p.get("name") or f"Unità {pid}")
            prop_names[pid] = name
            conn.execute(
                """
                INSERT INTO properties (id_property, code, name, unit_type, address, owner_name, active, raw_json, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_property) DO UPDATE SET
                    code = excluded.code,
                    name = excluded.name,
                    unit_type = excluded.unit_type,
                    address = excluded.address,
                    owner_name = excluded.owner_name,
                    active = excluded.active,
                    raw_json = excluded.raw_json,
                    synced_at = excluded.synced_at
                """,
                (
                    pid,
                    str(p.get("code") or ""),
                    name,
                    str(p.get("unit_type") or ""),
                    str(p.get("address") or ""),
                    str(p.get("owner_name") or ""),
                    1 if p.get("active", True) else 0,
                    _json_text(p.get("raw_json", p)),
                    now,
                ),
            )

        # Carica nomi proprietà già in DB per completare FTS5 anche su sync incrementali
        for row in conn.execute("SELECT id_property, name FROM properties"):
            prop_names.setdefault(int(row[0]), str(row[1]))

        touched_res_ids: List[int] = []
        for r in reservations:
            rid = _to_int(r.get("id_reservation"))
            if rid <= 0:
                continue
            pid_raw = r.get("id_property")
            pid = _to_int(pid_raw) if pid_raw is not None else None
            if pid is not None and pid > 0 and pid not in prop_names:
                # Garantisce integrità referenziale se arriva una prenotazione prima della property
                prop_names[pid] = str(r.get("property_name") or f"Unità {pid}")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO properties (id_property, code, name, active, raw_json, synced_at)
                    VALUES (?, ?, ?, 1, '{}', ?)
                    """,
                    (pid, f"PROP-{pid}", prop_names[pid], now),
                )
            total_amt = _to_float(r.get("total_amount"))
            paid_amt = _to_float(r.get("paid_amount"))
            bal_amt = (
                _to_float(r.get("balance_due"))
                if r.get("balance_due") is not None
                else round(max(0.0, total_amt - paid_amt), 2)
            )
            conn.execute(
                """
                INSERT INTO reservations (
                    id_reservation, id_property, cod_reservation, ota_id, channel, status,
                    arrival, departure, nights, adults, children, guest_name, guest_email,
                    guest_phone, room_label, total_amount, paid_amount, balance_due,
                    city_tax, currency, notes, updated_at, synced_at, raw_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_reservation) DO UPDATE SET
                    id_property = excluded.id_property,
                    cod_reservation = excluded.cod_reservation,
                    ota_id = excluded.ota_id,
                    channel = excluded.channel,
                    status = excluded.status,
                    arrival = excluded.arrival,
                    departure = excluded.departure,
                    nights = excluded.nights,
                    adults = excluded.adults,
                    children = excluded.children,
                    guest_name = excluded.guest_name,
                    guest_email = excluded.guest_email,
                    guest_phone = excluded.guest_phone,
                    room_label = excluded.room_label,
                    total_amount = excluded.total_amount,
                    paid_amount = excluded.paid_amount,
                    balance_due = excluded.balance_due,
                    city_tax = excluded.city_tax,
                    currency = excluded.currency,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at,
                    synced_at = excluded.synced_at,
                    raw_json = excluded.raw_json
                """,
                (
                    rid,
                    pid if (pid and pid > 0) else None,
                    str(r.get("cod_reservation") or ""),
                    str(r.get("ota_id") or ""),
                    str(r.get("channel") or ""),
                    str(r.get("status") or ""),
                    str(r.get("arrival") or ""),
                    str(r.get("departure") or ""),
                    _to_int(r.get("nights")),
                    _to_int(r.get("adults")),
                    _to_int(r.get("children")),
                    str(r.get("guest_name") or ""),
                    str(r.get("guest_email") or ""),
                    str(r.get("guest_phone") or ""),
                    str(r.get("room_label") or ""),
                    total_amt,
                    paid_amt,
                    bal_amt,
                    _to_float(r.get("city_tax")),
                    str(r.get("currency") or "EUR"),
                    str(r.get("notes") or ""),
                    str(r.get("updated_at") or now),
                    now,
                    _json_text(r.get("raw_json", r)),
                ),
            )
            touched_res_ids.append(rid)

        for g in guests:
            gid = str(g.get("id_guest") or "").strip()
            rid = _to_int(g.get("id_reservation"))
            if not gid or rid <= 0:
                continue
            conn.execute(
                """
                INSERT INTO guests (
                    id_guest, id_reservation, full_name, email, phone, nationality,
                    document_type, document_number, checkin_status, raw_json, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_guest) DO UPDATE SET
                    id_reservation = excluded.id_reservation,
                    full_name = excluded.full_name,
                    email = excluded.email,
                    phone = excluded.phone,
                    nationality = excluded.nationality,
                    document_type = excluded.document_type,
                    document_number = excluded.document_number,
                    checkin_status = excluded.checkin_status,
                    raw_json = excluded.raw_json,
                    synced_at = excluded.synced_at
                """,
                (
                    gid,
                    rid,
                    str(g.get("full_name") or ""),
                    str(g.get("email") or ""),
                    str(g.get("phone") or ""),
                    str(g.get("nationality") or ""),
                    str(g.get("document_type") or ""),
                    str(g.get("document_number") or ""),
                    str(g.get("checkin_status") or ""),
                    _json_text(g.get("raw_json", g)),
                    now,
                ),
            )

        for cp in charges_payments:
            eid = str(cp.get("id_entry") or "").strip()
            if not eid:
                continue
            rid = _to_int(cp.get("id_reservation"))
            conn.execute(
                """
                INSERT INTO charges_payments (
                    id_entry, id_reservation, id_property, entry_type, category, description,
                    amount, currency, payment_method, entry_date, doc_number, status, raw_json, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_entry) DO UPDATE SET
                    id_reservation = excluded.id_reservation,
                    id_property = excluded.id_property,
                    entry_type = excluded.entry_type,
                    category = excluded.category,
                    description = excluded.description,
                    amount = excluded.amount,
                    currency = excluded.currency,
                    payment_method = excluded.payment_method,
                    entry_date = excluded.entry_date,
                    doc_number = excluded.doc_number,
                    status = excluded.status,
                    raw_json = excluded.raw_json,
                    synced_at = excluded.synced_at
                """,
                (
                    eid,
                    rid if rid > 0 else None,
                    _to_int(cp.get("id_property")) or None,
                    str(cp.get("entry_type") or "charge"),
                    str(cp.get("category") or ""),
                    str(cp.get("description") or ""),
                    _to_float(cp.get("amount")),
                    str(cp.get("currency") or "EUR"),
                    str(cp.get("payment_method") or ""),
                    str(cp.get("entry_date") or ""),
                    str(cp.get("doc_number") or ""),
                    str(cp.get("status") or ""),
                    _json_text(cp.get("raw_json", cp)),
                    now,
                ),
            )

        for cc in checklists_contracts:
            iid = str(cc.get("id_item") or "").strip()
            if not iid:
                continue
            rid = _to_int(cc.get("id_reservation"))
            conn.execute(
                """
                INSERT INTO checklists_contracts (
                    id_item, id_reservation, id_property, item_type, title, status,
                    completed_at, summary_text, raw_json, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_item) DO UPDATE SET
                    id_reservation = excluded.id_reservation,
                    id_property = excluded.id_property,
                    item_type = excluded.item_type,
                    title = excluded.title,
                    status = excluded.status,
                    completed_at = excluded.completed_at,
                    summary_text = excluded.summary_text,
                    raw_json = excluded.raw_json,
                    synced_at = excluded.synced_at
                """,
                (
                    iid,
                    rid if rid > 0 else None,
                    _to_int(cc.get("id_property")) or None,
                    str(cc.get("item_type") or "checklist"),
                    str(cc.get("title") or ""),
                    str(cc.get("status") or ""),
                    str(cc.get("completed_at") or ""),
                    str(cc.get("summary_text") or ""),
                    _json_text(cc.get("raw_json", cc)),
                    now,
                ),
            )

        # Aggiorna indice FTS5 per le prenotazioni toccate
        for rid in set(touched_res_ids):
            conn.execute("DELETE FROM kross_search_fts WHERE id_reservation = ?", (rid,))
            row = conn.execute(
                """
                SELECT r.id_reservation, r.cod_reservation, r.ota_id, r.guest_name,
                       r.guest_email, r.guest_phone, COALESCE(p.name, '') AS property_name,
                       r.room_label, r.channel, r.notes
                FROM reservations r
                LEFT JOIN properties p ON p.id_property = r.id_property
                WHERE r.id_reservation = ?
                """,
                (rid,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    INSERT INTO kross_search_fts (
                        id_reservation, cod_reservation, ota_id, guest_name, guest_email,
                        guest_phone, property_name, room_label, channel, notes
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    row,
                )

        total_upserted = (
            len(properties)
            + len(reservations)
            + len(guests)
            + len(charges_payments)
            + len(checklists_contracts)
        )
        conn.execute(
            """
            INSERT INTO sync_log (started_at, finished_at, provider, mode, status, records_upserted, error_message)
            VALUES (?, ?, ?, ?, 'ok', ?, NULL)
            """,
            (start_ts, _now_iso(), provider, mode, total_upserted),
        )
        conn.commit()

        return {
            "ok": True,
            "database": str(path),
            "provider": provider,
            "mode": mode,
            "counts": {
                "properties": len(properties),
                "reservations": len(reservations),
                "guests": len(guests),
                "charges_payments": len(charges_payments),
                "checklists_contracts": len(checklists_contracts),
                "total_upserted": total_upserted,
            },
            "synced_at": now,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _property_filter_clause(property_filter: Optional[str], params: List[Any]) -> str:
    if not property_filter:
        return ""
    pf = str(property_filter).strip()
    if not pf:
        return ""
    if pf.isdigit():
        params.append(int(pf))
        return " AND r.id_property = ?"
    params.append(f"%{pf.lower()}%")
    params.append(f"%{pf.lower()}%")
    return " AND (LOWER(COALESCE(p.name, '')) LIKE ? OR LOWER(COALESCE(p.code, '')) LIKE ?)"


def query_db_stats(db_path: Path | str) -> Dict[str, Any]:
    """Restituisce conteggi tabelle e ultima sync senza esporre dati sensibili."""
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        return {
            "exists": False,
            "database": str(path),
            "counts": {},
            "last_sync": None,
        }
    conn = _open_ro(path)
    try:
        counts: Dict[str, int] = {}
        for tbl in ("properties", "reservations", "guests", "charges_payments", "checklists_contracts"):
            row = conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
            counts[tbl] = int(row["c"]) if row else 0
        last_sync = conn.execute(
            """
            SELECT id, started_at, finished_at, provider, mode, status, records_upserted, error_message
            FROM sync_log
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        return {
            "exists": True,
            "database": str(path),
            "size_bytes": os.path.getsize(path),
            "counts": counts,
            "last_sync": last_sync,
        }
    finally:
        conn.close()


def query_arrivals(
    db_path: Path | str,
    date_from: str,
    date_to: str,
    property_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    conn = _open_ro(db_path)
    try:
        params: List[Any] = [date_from, date_to]
        prop_clause = _property_filter_clause(property_filter, params)
        sql = f"""
            SELECT
                r.id_reservation, r.cod_reservation, r.ota_id, r.channel, r.status,
                r.arrival, r.departure, r.nights, r.adults, r.children,
                r.guest_name, r.guest_phone, r.guest_email,
                COALESCE(p.name, '') AS property_name, r.room_label,
                r.total_amount, r.paid_amount, r.balance_due, r.city_tax, r.currency, r.notes,
                (SELECT COUNT(*) FROM checklists_contracts cc
                 WHERE cc.id_reservation = r.id_reservation AND LOWER(COALESCE(cc.status, '')) NOT IN ('completed', 'done', 'signed', 'completata', 'firmato')) AS pending_items
            FROM reservations r
            LEFT JOIN properties p ON p.id_property = r.id_property
            WHERE r.arrival >= ? AND r.arrival <= ?
              AND UPPER(COALESCE(r.status, '')) NOT IN ('CANC', 'CANCELLED', 'ANNULLATA')
              {prop_clause}
            ORDER BY r.arrival ASC, property_name ASC
        """
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_departures(
    db_path: Path | str,
    date_from: str,
    date_to: str,
    property_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    conn = _open_ro(db_path)
    try:
        params: List[Any] = [date_from, date_to]
        prop_clause = _property_filter_clause(property_filter, params)
        sql = f"""
            SELECT
                r.id_reservation, r.cod_reservation, r.ota_id, r.channel, r.status,
                r.arrival, r.departure, r.nights, r.adults, r.children,
                r.guest_name, r.guest_phone,
                COALESCE(p.name, '') AS property_name, r.room_label,
                r.total_amount, r.paid_amount, r.balance_due, r.city_tax, r.currency, r.notes,
                (SELECT COUNT(*) FROM checklists_contracts cc
                 WHERE cc.id_reservation = r.id_reservation AND cc.item_type = 'checklist'
                   AND LOWER(COALESCE(cc.status, '')) NOT IN ('completed', 'done', 'completata')) AS open_checklists
            FROM reservations r
            LEFT JOIN properties p ON p.id_property = r.id_property
            WHERE r.departure >= ? AND r.departure <= ?
              AND UPPER(COALESCE(r.status, '')) NOT IN ('CANC', 'CANCELLED', 'ANNULLATA')
              {prop_clause}
            ORDER BY r.departure ASC, property_name ASC
        """
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_reservations(
    db_path: Path | str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    status: Optional[str] = None,
    channel: Optional[str] = None,
    property_filter: Optional[str] = None,
    reservation_id: Optional[int] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    conn = _open_ro(db_path)
    try:
        params: List[Any] = []
        clauses: List[str] = ["1=1"]
        if reservation_id is not None:
            clauses.append("r.id_reservation = ?")
            params.append(int(reservation_id))
        if date_from:
            clauses.append("r.departure >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("r.arrival <= ?")
            params.append(date_to)
        if status:
            clauses.append("UPPER(COALESCE(r.status, '')) = ?")
            params.append(status.strip().upper())
        if channel:
            clauses.append("LOWER(COALESCE(r.channel, '')) LIKE ?")
            params.append(f"%{channel.strip().lower()}%")
        prop_clause = _property_filter_clause(property_filter, params)
        where_sql = " AND ".join(clauses) + prop_clause
        params.append(max(1, min(int(limit), 500)))
        sql = f"""
            SELECT
                r.id_reservation, r.cod_reservation, r.ota_id, r.channel, r.status,
                r.arrival, r.departure, r.nights, r.adults, r.children,
                r.guest_name, r.guest_email, r.guest_phone,
                COALESCE(p.name, '') AS property_name, p.owner_name, r.room_label,
                r.total_amount, r.paid_amount, r.balance_due, r.city_tax, r.currency, r.notes
            FROM reservations r
            LEFT JOIN properties p ON p.id_property = r.id_property
            WHERE {where_sql}
            ORDER BY r.arrival ASC, r.id_reservation ASC
            LIMIT ?
        """
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_property_summary(
    db_path: Path | str,
    date_from: str,
    date_to: str,
    property_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    conn = _open_ro(db_path)
    try:
        params: List[Any] = [date_from, date_to]
        prop_clause = _property_filter_clause(property_filter, params)
        sql = f"""
            SELECT
                p.id_property,
                p.code,
                p.name AS property_name,
                COALESCE(p.owner_name, '') AS owner_name,
                COUNT(r.id_reservation) AS reservations_count,
                COALESCE(SUM(r.nights), 0) AS total_nights,
                ROUND(COALESCE(SUM(r.total_amount), 0), 2) AS gross_total,
                ROUND(COALESCE(SUM(r.paid_amount), 0), 2) AS paid_total,
                ROUND(COALESCE(SUM(r.balance_due), 0), 2) AS balance_total,
                ROUND(COALESCE(SUM(r.city_tax), 0), 2) AS city_tax_total,
                COALESCE(MAX(r.currency), 'EUR') AS currency
            FROM properties p
            LEFT JOIN reservations r
                ON r.id_property = p.id_property
               AND r.arrival <= ?
               AND r.departure >= ?
               AND UPPER(COALESCE(r.status, '')) NOT IN ('CANC', 'CANCELLED', 'ANNULLATA')
            WHERE 1=1 {prop_clause.replace('r.id_property', 'p.id_property')}
            GROUP BY p.id_property, p.code, p.name, p.owner_name
            ORDER BY p.name ASC
        """
        # Nota: invertiamo i 2 parametri per (r.arrival <= date_to AND r.departure >= date_from)
        params[0], params[1] = date_to, date_from
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_charges(
    db_path: Path | str,
    reservation_id: Optional[int] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    unpaid_only: bool = False,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    conn = _open_ro(db_path)
    try:
        params: List[Any] = []
        clauses: List[str] = ["1=1"]
        if reservation_id is not None:
            clauses.append("cp.id_reservation = ?")
            params.append(int(reservation_id))
        if date_from:
            clauses.append("cp.entry_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("cp.entry_date <= ?")
            params.append(date_to)
        if unpaid_only:
            clauses.append("(LOWER(COALESCE(cp.status, '')) IN ('unpaid', 'pending', 'open', 'da_saldare', 'aperto') OR COALESCE(r.balance_due, 0) > 0.01)")
        where_sql = " AND ".join(clauses)
        params.append(max(1, min(int(limit), 500)))
        sql = f"""
            SELECT
                cp.id_entry, cp.id_reservation, r.cod_reservation, r.guest_name,
                COALESCE(p.name, '') AS property_name,
                cp.entry_type, cp.category, cp.description, cp.amount, cp.currency,
                cp.payment_method, cp.entry_date, cp.doc_number, cp.status,
                COALESCE(r.balance_due, 0) AS reservation_balance_due
            FROM charges_payments cp
            LEFT JOIN reservations r ON r.id_reservation = cp.id_reservation
            LEFT JOIN properties p ON p.id_property = COALESCE(cp.id_property, r.id_property)
            WHERE {where_sql}
            ORDER BY cp.entry_date DESC, cp.id_entry ASC
            LIMIT ?
        """
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_search(db_path: Path | str, query_text: str, limit: int = 20) -> List[Dict[str, Any]]:
    q = str(query_text or "").strip()
    if not q:
        return []
    conn = _open_ro(db_path)
    lim = max(1, min(int(limit), 100))
    try:
        tokens = [t for t in re.findall(r"[\w@.\-+]+", q, flags=re.UNICODE) if t]
        fts_query = " AND ".join(f'"{t}"*' for t in tokens) if tokens else ""
        if fts_query:
            try:
                rows = conn.execute(
                    """
                    SELECT
                        r.id_reservation, r.cod_reservation, r.ota_id, r.channel, r.status,
                        r.arrival, r.departure, r.nights, r.guest_name, r.guest_email, r.guest_phone,
                        COALESCE(p.name, '') AS property_name, r.room_label,
                        r.total_amount, r.balance_due, r.currency, r.notes
                    FROM kross_search_fts f
                    JOIN reservations r ON r.id_reservation = f.id_reservation
                    LEFT JOIN properties p ON p.id_property = r.id_property
                    WHERE kross_search_fts MATCH ?
                    ORDER BY bm25(kross_search_fts), r.arrival DESC
                    LIMIT ?
                    """,
                    (fts_query, lim),
                ).fetchall()
                if rows:
                    return rows
            except sqlite3.OperationalError:
                pass

        # Fallback sicuro LIKE
        like = f"%{q.lower()}%"
        return conn.execute(
            """
            SELECT
                r.id_reservation, r.cod_reservation, r.ota_id, r.channel, r.status,
                r.arrival, r.departure, r.nights, r.guest_name, r.guest_email, r.guest_phone,
                COALESCE(p.name, '') AS property_name, r.room_label,
                r.total_amount, r.balance_due, r.currency, r.notes
            FROM reservations r
            LEFT JOIN properties p ON p.id_property = r.id_property
            WHERE LOWER(COALESCE(r.guest_name, '')) LIKE ?
               OR LOWER(COALESCE(r.cod_reservation, '')) LIKE ?
               OR LOWER(COALESCE(r.ota_id, '')) LIKE ?
               OR LOWER(COALESCE(r.guest_email, '')) LIKE ?
               OR LOWER(COALESCE(r.guest_phone, '')) LIKE ?
               OR LOWER(COALESCE(p.name, '')) LIKE ?
               OR LOWER(COALESCE(r.notes, '')) LIKE ?
            ORDER BY r.arrival DESC
            LIMIT ?
            """,
            (like, like, like, like, like, like, like, lim),
        ).fetchall()
    finally:
        conn.close()
