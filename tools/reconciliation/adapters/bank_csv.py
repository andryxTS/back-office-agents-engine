#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adapter Estratto Conto Bancario CSV (formato Home Banking italiano)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from ..models import Payment, ZERO, parse_date, parse_decimal
from .base import extract_mapped_row
from .excel_csv import read_tabular_rows


def load_payments_from_bank_csv(
    file_path: Path,
    delimiter: Optional[str] = ";",
    columns: Optional[Dict[str, str]] = None,
) -> List[Payment]:
    rows = read_tabular_rows(file_path, delimiter=delimiter)
    payments: List[Payment] = []
    for raw in rows:
        m = extract_mapped_row(raw, columns)
        val_date = parse_date(m.get("value_date"))
        desc = str(m.get("description") or "").strip()
        counterparty = str(m.get("counterparty_hint") or "").strip()
        pid = str(m.get("payment_id") or f"MOV-{raw['_row_index']:04d}").strip()

        if m.get("amount") is not None and str(m.get("amount")).strip() != "":
            signed_amt = parse_decimal(m.get("amount"))
            if signed_amt == ZERO:
                continue
            direction = "entrata" if signed_amt > ZERO else "uscita"
            amount = abs(signed_amt)
        else:
            credit = parse_decimal(m.get("credit"))
            debit = parse_decimal(m.get("debit"))
            if credit > ZERO:
                direction = "entrata"
                amount = credit
            elif debit > ZERO:
                direction = "uscita"
                amount = abs(debit)
            else:
                continue

        payments.append(
            Payment(
                payment_id=pid,
                value_date=val_date,
                direction=direction,
                amount=amount,
                counterparty_hint=counterparty,
                description=desc,
                source_ref=f"{file_path.name}#R{raw['_row_index']}",
            )
        )
    return payments
