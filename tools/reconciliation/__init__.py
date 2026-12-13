#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/reconciliation — Motore Universale di Riconciliazione, Scadenziario & Solleciti Multi-Sorgente."""

from .models import (
    CashflowSummary,
    CommLog,
    CompanyInfo,
    Counterparty,
    Invoice,
    InvoiceReconciliation,
    Order,
    Payment,
    ReconciliationDataset,
    ReconciliationReport,
    RecurringDue,
    TriggerItem,
    normalize_name,
    parse_date,
    parse_decimal,
)
from .adapters.loader import (
    apply_status_update,
    load_dataset_from_config,
    validate_sources_config,
)
from .matcher import DEFAULT_RULES, load_rules, reconcile_dataset
from .outputs import generate_outputs, render_markdown_report

__all__ = [
    "CashflowSummary",
    "CommLog",
    "CompanyInfo",
    "Counterparty",
    "DEFAULT_RULES",
    "Invoice",
    "InvoiceReconciliation",
    "Order",
    "Payment",
    "ReconciliationDataset",
    "ReconciliationReport",
    "RecurringDue",
    "TriggerItem",
    "apply_status_update",
    "generate_outputs",
    "load_dataset_from_config",
    "load_rules",
    "normalize_name",
    "parse_date",
    "parse_decimal",
    "reconcile_dataset",
    "render_markdown_report",
    "validate_sources_config",
]
