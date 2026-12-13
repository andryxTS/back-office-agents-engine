#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Modello canonico e utility deterministiche (Decimal + date) per tools/reconciliation."""

from __future__ import annotations

import datetime
import re
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0.00")

_LEGAL_SUFFIXES = {
    "srl",
    "srls",
    "spa",
    "snc",
    "sas",
    "ss",
    "sapa",
    "scrl",
    "scarl",
    "onlus",
    "studio",
    "arch",
    "ing",
    "dott",
    "avv",
    "geom",
    "rag",
    "gruppo",
    "societa",
}


def q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def parse_decimal(val: Any, default: Decimal = ZERO) -> Decimal:
    """Converte numeri/stringhe (anche formato italiano '1.250,50 €') in Decimal(0.01)."""
    if val is None or val == "":
        return default
    if isinstance(val, Decimal):
        return q2(val)
    if isinstance(val, (int, float)):
        return q2(Decimal(str(val)))

    s = str(val).strip()
    if not s:
        return default
    # Rimuovi simboli valuta e spazi
    s = s.replace("€", "").replace("EUR", "").replace("eur", "").replace(" ", "").strip()
    s = s.replace("\u00a0", "")
    if not s or s in ("-", "--", "N/A", "n/a", "None"):
        return default

    # Gestione separatori migliaia/decimali (IT vs EN)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # Formato IT: 1.250,50
            s = s.replace(".", "").replace(",", ".")
        else:
            # Formato EN: 1,250.50
            s = s.replace(",", "")
    elif "," in s:
        # Formato IT senza migliaia: 1250,50
        s = s.replace(",", ".")

    # Rimuovi eventuali caratteri residui non numerici eccetto + - .
    s = re.sub(r"[^0-9\.\-\+]", "", s)
    if not s or s in ("-", "+"):
        return default
    try:
        return q2(Decimal(s))
    except InvalidOperation:
        return default


def parse_date(val: Any) -> Optional[datetime.date]:
    """Converte date/datetime/stringhe (ISO, DD/MM/YYYY, DD-MM-YYYY) in datetime.date."""
    if val is None or val == "":
        return None
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val

    s = str(val).strip()
    if not s or s.lower() in ("none", "null", "n/a", "-"):
        return None

    # Rimuovi parte oraria eventuale (es. 2026-11-20T10:30:00)
    if "T" in s and len(s) >= 10:
        s_head = s[:10]
        try:
            return datetime.date.fromisoformat(s_head)
        except ValueError:
            pass

    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def normalize_name(name: str) -> str:
    """Normalizza ragione sociale / nome per matching robusto tra sorgenti diverse."""
    if not name:
        return ""
    s = name.lower().strip()
    # Gestisci forme puntate comuni s.r.l., s.p.a., s.n.c., arch., ecc.
    s = re.sub(r"\bs\.?\s*r\.?\s*l\.?s?\.?\b", " ", s)
    s = re.sub(r"\bs\.?\s*p\.?\s*a\.?\b", " ", s)
    s = re.sub(r"\bs\.?\s*n\.?\s*c\.?\b", " ", s)
    s = re.sub(r"\bs\.?\s*a\.?\s*s\.?\b", " ", s)
    s = re.sub(r"[^a-z0-9àèéìòù]+", " ", s)
    tokens = [t for t in s.split() if t and t not in _LEGAL_SUFFIXES]
    return " ".join(tokens)


def normalize_status(raw: str) -> str:
    s = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "pagata": "pagata",
        "pagato": "pagata",
        "saldata": "pagata",
        "saldato": "pagata",
        "paid": "pagata",
        "parziale": "parziale",
        "acconto": "parziale",
        "partial": "parziale",
        "non_pagata": "non_pagata",
        "non_pagato": "non_pagata",
        "da_pagare": "non_pagata",
        "aperta": "non_pagata",
        "aperto": "non_pagata",
        "scaduta": "non_pagata",
        "insoluta": "non_pagata",
        "unpaid": "non_pagata",
        "contestata": "contestata",
        "bloccata": "contestata",
        "disputed": "contestata",
    }
    return mapping.get(s, s or "non_pagata")


def normalize_order_status(raw: str) -> str:
    s = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if any(k in s for k in ("consegnat", "completat", "evas", "chius")):
        return "completato"
    if any(k in s for k in ("annullat", "cancellat")):
        return "annullato"
    if any(k in s for k in ("lavorazione", "corso")):
        return "in_lavorazione"
    return "aperto"


def fmt_eur(val: Decimal) -> str:
    """Formatta Decimal in stile italiano es. '1.250,50 €'."""
    d = q2(val)
    sign = "-" if d < 0 else ""
    abs_d = abs(d)
    whole, frac = f"{abs_d:.2f}".split(".")
    parts = []
    while len(whole) > 3:
        parts.append(whole[-3:])
        whole = whole[:-3]
    parts.append(whole)
    whole_it = ".".join(reversed(parts))
    return f"{sign}{whole_it},{frac} €"


def dec_to_float(val: Decimal) -> float:
    return float(q2(val))


def date_to_iso(d: Optional[datetime.date]) -> Optional[str]:
    return d.isoformat() if d else None


@dataclass
class CompanyInfo:
    name: str
    vat: str = ""
    iban: str = ""
    bic: str = ""
    email: str = ""
    pec: str = ""
    address: str = ""
    phone: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "vat": self.vat,
            "iban": self.iban,
            "bic": self.bic,
            "email": self.email,
            "pec": self.pec,
            "address": self.address,
            "phone": self.phone,
        }


@dataclass
class Counterparty:
    id: str
    name: str
    vat: str = ""
    class_tier: str = "STANDARD"  # VIP | STANDARD | RISCHIO
    email: str = ""
    pec: str = ""
    whatsapp: str = ""
    contact_name: str = ""
    iban: str = ""
    bic: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "vat": self.vat,
            "class_tier": self.class_tier,
            "email": self.email,
            "pec": self.pec,
            "whatsapp": self.whatsapp,
            "contact_name": self.contact_name,
            "iban": self.iban,
            "bic": self.bic,
        }


@dataclass
class Order:
    order_id: str
    direction: str  # "attivo" | "passivo"
    counterparty_name: str
    order_date: Optional[datetime.date]
    delivery_date: Optional[datetime.date]
    amount_net: Decimal
    amount_gross: Decimal
    status: str  # aperto | in_lavorazione | completato | annullato
    deposit_pct: Decimal = ZERO
    invoice_ref: str = ""
    notes: str = ""
    source_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id,
            "direction": self.direction,
            "counterparty_name": self.counterparty_name,
            "order_date": date_to_iso(self.order_date),
            "delivery_date": date_to_iso(self.delivery_date),
            "amount_net": dec_to_float(self.amount_net),
            "amount_gross": dec_to_float(self.amount_gross),
            "status": self.status,
            "deposit_pct": dec_to_float(self.deposit_pct),
            "invoice_ref": self.invoice_ref,
            "notes": self.notes,
            "source_ref": self.source_ref,
        }


@dataclass
class Invoice:
    doc_id: str
    direction: str  # "attiva" | "passiva"
    doc_type: str  # "fattura" | "proforma" | "nota_credito"
    counterparty_name: str
    counterparty_vat: str
    issue_date: Optional[datetime.date]
    due_date: Optional[datetime.date]
    amount_net: Decimal
    vat_amount: Decimal
    amount_gross: Decimal
    order_ref: str = ""
    declared_status: str = "non_pagata"
    iban: str = ""
    bic: str = ""
    source_ref: str = ""
    row_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "direction": self.direction,
            "doc_type": self.doc_type,
            "counterparty_name": self.counterparty_name,
            "counterparty_vat": self.counterparty_vat,
            "issue_date": date_to_iso(self.issue_date),
            "due_date": date_to_iso(self.due_date),
            "amount_net": dec_to_float(self.amount_net),
            "vat_amount": dec_to_float(self.vat_amount),
            "amount_gross": dec_to_float(self.amount_gross),
            "order_ref": self.order_ref,
            "declared_status": self.declared_status,
            "iban": self.iban,
            "bic": self.bic,
            "source_ref": self.source_ref,
            "row_ref": self.row_ref,
        }


@dataclass
class Payment:
    payment_id: str
    value_date: Optional[datetime.date]
    direction: str  # "entrata" | "uscita"
    amount: Decimal
    counterparty_hint: str
    description: str
    source_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "payment_id": self.payment_id,
            "value_date": date_to_iso(self.value_date),
            "direction": self.direction,
            "amount": dec_to_float(self.amount),
            "counterparty_hint": self.counterparty_hint,
            "description": self.description,
            "source_ref": self.source_ref,
        }


@dataclass
class RecurringDue:
    due_id: str
    title: str
    due_date: Optional[datetime.date]
    amount: Decimal
    category: str = "fiscale"
    status: str = "da_pagare"
    source_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "due_id": self.due_id,
            "title": self.title,
            "due_date": date_to_iso(self.due_date),
            "amount": dec_to_float(self.amount),
            "category": self.category,
            "status": self.status,
            "source_ref": self.source_ref,
        }


@dataclass
class CommLog:
    comm_id: str
    counterparty_name: str
    doc_ref: str
    sent_at: Optional[datetime.date]
    channel: str  # email | pec | whatsapp
    direction: str  # outbound | inbound
    escalation_level: int = 0
    promise_date: Optional[datetime.date] = None
    subject: str = ""
    note: str = ""
    source_ref: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "comm_id": self.comm_id,
            "counterparty_name": self.counterparty_name,
            "doc_ref": self.doc_ref,
            "sent_at": date_to_iso(self.sent_at),
            "channel": self.channel,
            "direction": self.direction,
            "escalation_level": self.escalation_level,
            "promise_date": date_to_iso(self.promise_date),
            "subject": self.subject,
            "note": self.note,
            "source_ref": self.source_ref,
        }


@dataclass
class ReconciliationDataset:
    profile_name: str
    company: CompanyInfo
    counterparties: List[Counterparty] = field(default_factory=list)
    orders: List[Order] = field(default_factory=list)
    invoices: List[Invoice] = field(default_factory=list)
    payments: List[Payment] = field(default_factory=list)
    recurring_dues: List[RecurringDue] = field(default_factory=list)
    comm_logs: List[CommLog] = field(default_factory=list)
    source_metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TriggerItem:
    trigger_id: str
    severity: str  # CRITICO | ALTO | MEDIO | INFO
    title: str
    counterparty: str
    doc_ref: str
    amount: Decimal
    summary: str
    action_required: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "severity": self.severity,
            "title": self.title,
            "counterparty": self.counterparty,
            "doc_ref": self.doc_ref,
            "amount": dec_to_float(self.amount),
            "summary": self.summary,
            "action_required": self.action_required,
            "details": self.details,
        }


@dataclass
class InvoiceReconciliation:
    invoice: Invoice
    paid_amount: Decimal
    residual_amount: Decimal
    matched_payments: List[Payment] = field(default_factory=list)
    computed_status: str = ""
    days_overdue: int = 0
    escalation_action: str = "NESSUNA"
    mora_amount: Decimal = ZERO
    total_due: Decimal = ZERO
    reason: str = ""
    triggers: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "invoice": self.invoice.to_dict(),
            "paid_amount": dec_to_float(self.paid_amount),
            "residual_amount": dec_to_float(self.residual_amount),
            "matched_payments": [p.to_dict() for p in self.matched_payments],
            "computed_status": self.computed_status,
            "days_overdue": self.days_overdue,
            "escalation_action": self.escalation_action,
            "mora_amount": dec_to_float(self.mora_amount),
            "total_due": dec_to_float(self.total_due),
            "reason": self.reason,
            "triggers": self.triggers,
        }


@dataclass
class CashflowSummary:
    horizon_days: int
    expected_inflows: Decimal
    expected_outflows_suppliers: Decimal
    expected_outflows_fixed: Decimal
    net_cashflow: Decimal
    status: str  # POSITIVO | ATTENZIONE | CRITICO
    items: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "horizon_days": self.horizon_days,
            "expected_inflows": dec_to_float(self.expected_inflows),
            "expected_outflows_suppliers": dec_to_float(self.expected_outflows_suppliers),
            "expected_outflows_fixed": dec_to_float(self.expected_outflows_fixed),
            "net_cashflow": dec_to_float(self.net_cashflow),
            "status": self.status,
            "items": self.items,
        }


@dataclass
class ReconciliationReport:
    profile_name: str
    company: CompanyInfo
    reference_date: datetime.date
    triggers: List[TriggerItem] = field(default_factory=list)
    active_invoices: List[InvoiceReconciliation] = field(default_factory=list)
    passive_invoices: List[InvoiceReconciliation] = field(default_factory=list)
    unbilled_orders: List[Dict[str, Any]] = field(default_factory=list)
    blocked_new_orders: List[Dict[str, Any]] = field(default_factory=list)
    cumulative_proposals: List[Dict[str, Any]] = field(default_factory=list)
    orphan_payments: List[Payment] = field(default_factory=list)
    sepa_approved: List[Dict[str, Any]] = field(default_factory=list)
    sepa_blocked: List[Dict[str, Any]] = field(default_factory=list)
    cashflow: Dict[str, CashflowSummary] = field(default_factory=dict)
    stats: Dict[str, Any] = field(default_factory=dict)
    source_metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "company": self.company.to_dict(),
            "reference_date": self.reference_date.isoformat(),
            "triggers": [t.to_dict() for t in self.triggers],
            "active_invoices": [r.to_dict() for r in self.active_invoices],
            "passive_invoices": [r.to_dict() for r in self.passive_invoices],
            "unbilled_orders": self.unbilled_orders,
            "blocked_new_orders": self.blocked_new_orders,
            "cumulative_proposals": self.cumulative_proposals,
            "orphan_payments": [p.to_dict() for p in self.orphan_payments],
            "sepa_approved": self.sepa_approved,
            "sepa_blocked": self.sepa_blocked,
            "cashflow": {k: v.to_dict() for k, v in self.cashflow.items()},
            "stats": self.stats,
            "source_metadata": self.source_metadata,
        }
