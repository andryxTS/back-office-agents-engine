#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adapter Google Sheets LIVE via CLI ufficiale `gsheets` + hot-reload SSE `:3016`."""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, List, Optional

from ..models import (
    Order,
    RecurringDue,
    normalize_order_status,
    normalize_status,
    parse_date,
    parse_decimal,
)
from .base import extract_mapped_row, rows_from_matrix, run_gsheets_cmd


def _col_index_to_letter(idx_1based: int) -> str:
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _extract_matrix_from_gsheets_json(payload: Any) -> List[List[Any]]:
    if isinstance(payload, list):
        if payload and isinstance(payload[0], list):
            return payload
        return []
    if isinstance(payload, dict):
        for key in ("values", "rows", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                if not val or isinstance(val[0], list):
                    return val
        # Nested valueRanges (es. batch/read-all)
        vr = payload.get("valueRanges")
        if isinstance(vr, list) and vr:
            first = vr[0]
            if isinstance(first, dict) and isinstance(first.get("values"), list):
                return first["values"]
    return []


def read_gsheet_rows(spreadsheet_id: str, sheet_range: str) -> List[Dict[str, Any]]:
    payload = run_gsheets_cmd(["readonly", "read", spreadsheet_id, sheet_range, "--json"])
    matrix = _extract_matrix_from_gsheets_json(payload)
    return rows_from_matrix(matrix)


def load_orders_from_gsheet(
    spreadsheet_id: str,
    sheet_range: str,
    columns: Optional[Dict[str, str]] = None,
    default_direction: str = "attivo",
) -> List[Order]:
    rows = read_gsheet_rows(spreadsheet_id, sheet_range)
    orders: List[Order] = []
    for raw in rows:
        m = extract_mapped_row(raw, columns)
        order_id = str(m.get("order_id") or "").strip()
        if not order_id:
            continue
        direction = str(m.get("direction") or default_direction).strip().lower()
        direction = "passivo" if direction in ("passiva", "passivo", "fornitore", "acquisto") else "attivo"
        orders.append(
            Order(
                order_id=order_id,
                direction=direction,
                counterparty_name=str(m.get("counterparty_name") or "").strip(),
                order_date=parse_date(m.get("order_date")),
                delivery_date=parse_date(m.get("delivery_date")),
                amount_net=parse_decimal(m.get("amount_net")),
                amount_gross=parse_decimal(m.get("amount_gross")),
                status=normalize_order_status(str(m.get("status") or "aperto")),
                deposit_pct=parse_decimal(m.get("deposit_pct")),
                invoice_ref=str(m.get("invoice_ref") or "").strip(),
                notes=str(m.get("notes") or "").strip(),
                source_ref=f"gsheet:{spreadsheet_id}:{sheet_range}#R{raw['_row_index']}",
            )
        )
    return orders


def load_recurring_dues_from_gsheet(
    spreadsheet_id: str,
    sheet_range: str,
    columns: Optional[Dict[str, str]] = None,
) -> List[RecurringDue]:
    rows = read_gsheet_rows(spreadsheet_id, sheet_range)
    dues: List[RecurringDue] = []
    for raw in rows:
        m = extract_mapped_row(raw, columns)
        title = str(m.get("title") or "").strip()
        if not title:
            continue
        dues.append(
            RecurringDue(
                due_id=str(m.get("due_id") or f"DUE-{raw['_row_index']}").strip(),
                title=title,
                due_date=parse_date(m.get("due_date")),
                amount=parse_decimal(m.get("amount")),
                category=str(m.get("category") or "fiscale").strip().lower(),
                status=normalize_status(str(m.get("status") or "da_pagare")),
                source_ref=f"gsheet:{spreadsheet_id}:{sheet_range}#R{raw['_row_index']}",
            )
        )
    return dues


def load_status_overlay_from_gsheet(
    spreadsheet_id: str,
    sheet_range: str,
    doc_col: str = "Numero Fattura",
    status_col: str = "Stato",
) -> Dict[str, str]:
    """Legge una mappa {doc_id: declared_status} dal tab Stato_Fatture su Google Sheets."""
    rows = read_gsheet_rows(spreadsheet_id, sheet_range)
    overlay: Dict[str, str] = {}
    for raw in rows:
        m = extract_mapped_row(raw, {"doc_id": doc_col, "status": status_col})
        doc_id = str(m.get("doc_id") or "").strip()
        if doc_id:
            overlay[doc_id] = normalize_status(str(m.get("status") or "non_pagata"))
    return overlay


def notify_sidecar_3016_gsheet_change(spreadsheet_id: str) -> bool:
    """Notifica best-effort al sidecar :3016 per hot-reload SSE della griglia Google Sheets."""
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:3016/api/notify-change",
            data=json.dumps({"id": spreadsheet_id, "type": "gsheet"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def update_gsheet_status(
    spreadsheet_id: str,
    sheet_name: str,
    match_col_header: str,
    match_value: str,
    target_col_header: str,
    new_value: str,
    notify_3016: bool = True,
) -> Dict[str, Any]:
    """Aggiorna la cella stato sul Google Sheet LIVE e notifica :3016 SSE."""
    payload = run_gsheets_cmd(["readonly", "read", spreadsheet_id, f"{sheet_name}!A1:Z200", "--json"])
    matrix = _extract_matrix_from_gsheets_json(payload)
    if not matrix or len(matrix) < 2:
        raise ValueError(f"Foglio Google '{sheet_name}' vuoto o illeggibile ({spreadsheet_id})")

    headers = [str(h).strip() if h is not None else "" for h in matrix[0]]
    headers_low = [h.lower() for h in headers]
    try:
        match_col_i = headers_low.index(match_col_header.strip().lower())
        target_col_i = headers_low.index(target_col_header.strip().lower())
    except ValueError as e:
        raise ValueError(f"Colonna non trovata in '{sheet_name}': {e} (headers={headers})")

    target_row_1based = None
    old_value = None
    for row_1based, row in enumerate(matrix[1:], start=2):
        cell_val = row[match_col_i] if match_col_i < len(row) else ""
        if str(cell_val).strip().lower() == match_value.strip().lower():
            target_row_1based = row_1based
            old_value = row[target_col_i] if target_col_i < len(row) else ""
            break

    if target_row_1based is None:
        raise ValueError(f"Valore '{match_value}' non trovato in '{sheet_name}' colonna '{match_col_header}'")

    col_letter = _col_index_to_letter(target_col_i + 1)
    cell_a1 = f"{sheet_name}!{col_letter}{target_row_1based}"
    safe_val = str(new_value).replace(",", r"\,")
    run_gsheets_cmd(["mutate", "write", spreadsheet_id, cell_a1, safe_val])
    notified = notify_sidecar_3016_gsheet_change(spreadsheet_id) if notify_3016 else False

    return {
        "ok": True,
        "backend": "google_sheets",
        "spreadsheet_id": spreadsheet_id,
        "cell": cell_a1,
        "doc_id": match_value,
        "old_value": old_value,
        "new_value": new_value,
        "notified_3016": notified,
    }
