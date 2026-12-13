#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adapter Excel (.xlsx) e CSV con mappatura flessibile colonne e write-back sicuro (.bak)."""

from __future__ import annotations

import csv
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl

from ..models import (
    Invoice,
    Order,
    RecurringDue,
    normalize_order_status,
    normalize_status,
    parse_date,
    parse_decimal,
)
from .base import extract_mapped_row, rows_from_matrix


def read_tabular_rows(file_path: Path, sheet_name: Optional[str] = None, delimiter: Optional[str] = None) -> List[Dict[str, Any]]:
    ext = file_path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(file_path, data_only=True)
        try:
            ws = wb[sheet_name] if (sheet_name and sheet_name in wb.sheetnames) else wb.active
            matrix = [list(row) for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
        return rows_from_matrix(matrix)
    if ext == ".csv":
        raw_text = file_path.read_text(encoding="utf-8-sig")
        delim = delimiter or (";" if raw_text.splitlines()[0].count(";") >= raw_text.splitlines()[0].count(",") else ",")
        reader = csv.reader(raw_text.splitlines(), delimiter=delim)
        matrix = [row for row in reader]
        return rows_from_matrix(matrix)
    raise ValueError(f"Formato tabellare non supportato: {file_path}")


def load_orders_from_excel_csv(
    file_path: Path,
    sheet_name: Optional[str] = None,
    columns: Optional[Dict[str, str]] = None,
    default_direction: str = "attivo",
) -> List[Order]:
    rows = read_tabular_rows(file_path, sheet_name=sheet_name)
    orders: List[Order] = []
    for raw in rows:
        m = extract_mapped_row(raw, columns)
        order_id = str(m.get("order_id") or "").strip()
        if not order_id:
            continue
        direction = str(m.get("direction") or default_direction).strip().lower()
        if direction in ("passiva", "passivo", "fornitore", "acquisto"):
            direction = "passivo"
        else:
            direction = "attivo"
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
                source_ref=f"{file_path.name}:{sheet_name or 'CSV'}#R{raw['_row_index']}",
            )
        )
    return orders


def load_invoices_from_excel_csv(
    file_path: Path,
    sheet_name: Optional[str] = None,
    columns: Optional[Dict[str, str]] = None,
    default_direction: str = "attiva",
) -> List[Invoice]:
    rows = read_tabular_rows(file_path, sheet_name=sheet_name)
    invoices: List[Invoice] = []
    for raw in rows:
        m = extract_mapped_row(raw, columns)
        doc_id = str(m.get("doc_id") or "").strip()
        if not doc_id:
            continue
        direction = str(m.get("direction") or default_direction).strip().lower()
        direction = "passiva" if direction in ("passiva", "passivo", "fornitore") else "attiva"
        amount_net = parse_decimal(m.get("amount_net"))
        vat_amount = parse_decimal(m.get("vat_amount"))
        amount_gross = parse_decimal(m.get("amount_gross"))
        if amount_gross == 0 and (amount_net > 0 or vat_amount > 0):
            amount_gross = amount_net + vat_amount
        invoices.append(
            Invoice(
                doc_id=doc_id,
                direction=direction,
                doc_type=str(m.get("doc_type") or "fattura").strip().lower(),
                counterparty_name=str(m.get("counterparty_name") or "").strip(),
                counterparty_vat=str(m.get("counterparty_vat") or "").strip(),
                issue_date=parse_date(m.get("issue_date")),
                due_date=parse_date(m.get("due_date")),
                amount_net=amount_net,
                vat_amount=vat_amount,
                amount_gross=amount_gross,
                order_ref=str(m.get("order_ref") or "").strip(),
                declared_status=normalize_status(str(m.get("declared_status") or "non_pagata")),
                iban=str(m.get("iban") or "").strip(),
                bic=str(m.get("bic") or "").strip(),
                source_ref=str(file_path),
                row_ref=f"{sheet_name or 'CSV'}!R{raw['_row_index']}",
            )
        )
    return invoices


def load_recurring_dues_from_excel_csv(
    file_path: Path,
    sheet_name: Optional[str] = None,
    columns: Optional[Dict[str, str]] = None,
) -> List[RecurringDue]:
    rows = read_tabular_rows(file_path, sheet_name=sheet_name)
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
                source_ref=f"{file_path.name}:{sheet_name or 'CSV'}#R{raw['_row_index']}",
            )
        )
    return dues


def update_excel_cell(
    file_path: Path,
    sheet_name: str,
    match_col_header: str,
    match_value: str,
    target_col_header: str,
    new_value: str,
) -> Dict[str, Any]:
    """Aggiorna una singola cella in un file .xlsx creando prima backup .bak."""
    if not file_path.is_file():
        raise FileNotFoundError(f"File Excel non trovato: {file_path}")
    bak_path = Path(f"{file_path}.bak")
    shutil.copy2(file_path, bak_path)

    wb = openpyxl.load_workbook(file_path)
    try:
        if sheet_name not in wb.sheetnames:
            raise ValueError(f"Foglio '{sheet_name}' non trovato in {file_path.name}")
        ws = wb[sheet_name]
        headers = [str(cell.value).strip() if cell.value is not None else "" for cell in ws[1]]
        headers_low = [h.lower() for h in headers]

        try:
            match_idx = headers_low.index(match_col_header.strip().lower()) + 1
            target_idx = headers_low.index(target_col_header.strip().lower()) + 1
        except ValueError as e:
            raise ValueError(f"Colonna non trovata in '{sheet_name}': {e} (headers={headers})")

        target_row = None
        old_value = None
        for r in range(2, ws.max_row + 1):
            val = ws.cell(row=r, column=match_idx).value
            if val is not None and str(val).strip().lower() == match_value.strip().lower():
                target_row = r
                old_value = ws.cell(row=r, column=target_idx).value
                ws.cell(row=r, column=target_idx).value = new_value
                break

        if target_row is None:
            raise ValueError(f"Valore '{match_value}' non trovato in colonna '{match_col_header}' ({sheet_name})")

        wb.save(file_path)
    finally:
        wb.close()

    return {
        "ok": True,
        "backend": "excel",
        "file": str(file_path),
        "backup": str(bak_path),
        "sheet": sheet_name,
        "row": target_row,
        "doc_id": match_value,
        "old_value": old_value,
        "new_value": new_value,
    }
