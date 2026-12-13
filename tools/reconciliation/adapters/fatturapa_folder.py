#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adapter cartella Fatture Elettroniche FatturaPA (.xml e .xml.p7m) via tools/fatturapa_engine.py."""

from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

from ..models import Invoice, ZERO, parse_date, parse_decimal

TOOLS_DIR = Path(__file__).resolve().parents[2]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import fatturapa_engine  # noqa: E402


def _clean_vat(vat: str) -> str:
    s = re.sub(r"[^A-Z0-9]", "", (vat or "").upper())
    if s.startswith("IT"):
        s = s[2:]
    return s


def load_invoices_from_fatturapa_folder(
    folder_path: Path,
    my_vat: str,
    status_overlay: Optional[Dict[str, str]] = None,
) -> List[Invoice]:
    """Legge tutti gli .xml e .xml.p7m nella cartella e li converte nel Modello Canonico Invoice."""
    if not folder_path.is_dir():
        raise FileNotFoundError(f"Cartella FatturaPA non trovata: {folder_path}")

    my_vat_clean = _clean_vat(my_vat)
    overlay = status_overlay or {}
    invoices: List[Invoice] = []

    files = sorted(
        p for p in folder_path.iterdir()
        if p.is_file()
        and (p.name.lower().endswith(".xml") or p.name.lower().endswith(".xml.p7m"))
        and not p.name.lower().endswith(".bak")
    )

    for fpath in files:
        insp = fatturapa_engine.inspect_invoice(str(fpath))
        header = insp.get("header") or {}
        cedente = header.get("cedente") or {}
        cessionario = header.get("cessionario") or {}
        doc = insp.get("documento") or {}
        riepilogo = insp.get("riepilogo_iva") or []
        pagamenti = insp.get("pagamenti") or []

        ced_vat = _clean_vat(str(cedente.get("piva") or cedente.get("cf") or ""))
        ces_vat = _clean_vat(str(cessionario.get("piva") or cessionario.get("cf") or ""))

        if my_vat_clean and ced_vat == my_vat_clean:
            direction = "attiva"
            counterparty_name = str(cessionario.get("denominazione") or "").strip()
            counterparty_vat = str(cessionario.get("piva") or cessionario.get("cf") or "").strip()
        elif my_vat_clean and ces_vat == my_vat_clean:
            direction = "passiva"
            counterparty_name = str(cedente.get("denominazione") or "").strip()
            counterparty_vat = str(cedente.get("piva") or cedente.get("cf") or "").strip()
        else:
            direction = "passiva"
            counterparty_name = str(cedente.get("denominazione") or "").strip()
            counterparty_vat = str(cedente.get("piva") or "").strip()

        doc_id = str(doc.get("numero") or fpath.stem).strip()
        tipo_doc = str(doc.get("tipo_documento") or "TD01").upper()
        doc_type = "nota_credito" if tipo_doc == "TD04" else "fattura"
        issue_date = parse_date(doc.get("data"))

        due_date = None
        iban = ""
        if pagamenti:
            first_p = pagamenti[0]
            due_date = parse_date(first_p.get("scadenza"))
            iban = str(first_p.get("iban") or "").strip()
        if due_date is None and issue_date is not None:
            due_date = issue_date + datetime.timedelta(days=30)

        amount_net = sum((parse_decimal(r.get("imponibile_importo")) for r in riepilogo), ZERO)
        vat_amount = sum((parse_decimal(r.get("imposta")) for r in riepilogo), ZERO)
        amount_gross = parse_decimal(
            doc.get("importo_totale_documento") if doc.get("importo_totale_documento") is not None else doc.get("importo_totale")
        )
        if amount_gross == ZERO and (amount_net > ZERO or vat_amount > ZERO):
            amount_gross = amount_net + vat_amount

        order_ref = ""
        ordini_acq = doc.get("ordini_acquisto") or []
        if ordini_acq and isinstance(ordini_acq[0], dict):
            order_ref = str(ordini_acq[0].get("id_documento") or "").strip()
        if not order_ref:
            causale = str(doc.get("causale") or "")
            m_ord = re.search(r"\bORD[P]?-\d{4}-\d+\b", causale, flags=re.IGNORECASE)
            if m_ord:
                order_ref = m_ord.group(0).upper()

        declared_status = overlay.get(doc_id, "non_pagata")

        invoices.append(
            Invoice(
                doc_id=doc_id,
                direction=direction,
                doc_type=doc_type,
                counterparty_name=counterparty_name,
                counterparty_vat=counterparty_vat,
                issue_date=issue_date,
                due_date=due_date,
                amount_net=amount_net,
                vat_amount=vat_amount,
                amount_gross=amount_gross,
                order_ref=order_ref,
                declared_status=declared_status,
                iban=iban,
                bic="",
                source_ref=str(fpath),
                row_ref=fpath.name,
            )
        )
    return invoices
