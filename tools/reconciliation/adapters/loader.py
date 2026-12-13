#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Orchestratore caricamento dataset multi-sorgente da sources.json + write-back unificato."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..models import CompanyInfo, Counterparty, ReconciliationDataset
from .bank_csv import load_payments_from_bank_csv
from .base import resolve_path
from .eml_history import load_comm_history_from_eml_folder
from .excel_csv import (
    load_invoices_from_excel_csv,
    load_orders_from_excel_csv,
    load_recurring_dues_from_excel_csv,
    read_tabular_rows,
    update_excel_cell,
)
from .fatturapa_folder import load_invoices_from_fatturapa_folder
from .google_sheets import (
    load_orders_from_gsheet,
    load_recurring_dues_from_gsheet,
    load_status_overlay_from_gsheet,
    read_gsheet_rows,
    update_gsheet_status,
)


def _load_counterparties(cfg_entry: Dict[str, Any], base_dir: Path) -> List[Counterparty]:
    if not cfg_entry:
        return []
    ctype = str(cfg_entry.get("type") or "json").lower()
    if ctype == "json":
        p = resolve_path(cfg_entry["path"], base_dir)
        if not p.is_file():
            return []
        raw = json.loads(p.read_text(encoding="utf-8"))
        items = raw.get("counterparties") if isinstance(raw, dict) else raw
        out: List[Counterparty] = []
        for idx, it in enumerate(items or [], start=1):
            out.append(
                Counterparty(
                    id=str(it.get("id") or f"CP-{idx:03d}"),
                    name=str(it.get("name") or "").strip(),
                    vat=str(it.get("vat") or "").strip(),
                    class_tier=str(it.get("class_tier") or "STANDARD").upper(),
                    email=str(it.get("email") or "").strip(),
                    pec=str(it.get("pec") or "").strip(),
                    whatsapp=str(it.get("whatsapp") or "").strip(),
                    contact_name=str(it.get("contact_name") or "").strip(),
                    iban=str(it.get("iban") or "").strip(),
                    bic=str(it.get("bic") or "").strip(),
                )
            )
        return out
    return []


def _load_status_overlay(overlay_cfg: Dict[str, Any], base_dir: Path) -> Dict[str, str]:
    if not overlay_cfg:
        return {}
    otype = str(overlay_cfg.get("type") or "").lower()
    doc_col = str(overlay_cfg.get("doc_col") or "Numero Fattura")
    status_col = str(overlay_cfg.get("status_col") or "Stato")
    if otype == "google_sheets":
        return load_status_overlay_from_gsheet(
            spreadsheet_id=overlay_cfg["spreadsheet_id"],
            sheet_range=overlay_cfg["range"],
            doc_col=doc_col,
            status_col=status_col,
        )
    if otype in ("excel", "csv", "excel_csv"):
        p = resolve_path(overlay_cfg["path"], base_dir)
        rows = read_tabular_rows(p, sheet_name=overlay_cfg.get("sheet"))
        from ..models import normalize_status
        from .base import extract_mapped_row

        out: Dict[str, str] = {}
        for r in rows:
            m = extract_mapped_row(r, {"doc_id": doc_col, "status": status_col})
            did = str(m.get("doc_id") or "").strip()
            if did:
                out[did] = normalize_status(str(m.get("status") or "non_pagata"))
        return out
    if otype == "json":
        p = resolve_path(overlay_cfg["path"], base_dir)
        if not p.is_file():
            return {}
        raw = json.loads(p.read_text(encoding="utf-8"))
        from ..models import normalize_status

        return {str(k): normalize_status(str(v)) for k, v in (raw or {}).items()}
    return {}


def _resolve_phase_sources_path(sources_path: Path, phase: Optional[int]) -> Path:
    resolved = Path(sources_path).resolve()
    if phase is None:
        return resolved
    phase_tag = f"_fase{phase}"
    if resolved.stem.endswith(phase_tag):
        candidate = resolved
    else:
        candidate = resolved.with_name(f"{resolved.stem}{phase_tag}{resolved.suffix}")
    if candidate.is_file():
        return candidate
    raise FileNotFoundError(
        f"File di configurazione sorgenti per fase {phase} non trovato: '{candidate}'. "
        "Eseguire reset_demo.py per generare i file di fase."
    )


def load_dataset_from_config(sources_path: Path, phase: Optional[int] = None) -> ReconciliationDataset:
    sources_path = _resolve_phase_sources_path(sources_path, phase)
    base_dir = sources_path.parent
    cfg = json.loads(sources_path.read_text(encoding="utf-8"))

    profile_name = str(cfg.get("profile_name") or sources_path.stem)
    if phase is not None and not profile_name.endswith(f"_fase{phase}"):
        profile_name = f"{profile_name}_fase{phase}"
    comp_cfg = cfg.get("company") or {}
    company = CompanyInfo(
        name=str(comp_cfg.get("name") or "Azienda Demo S.r.l."),
        vat=str(comp_cfg.get("vat") or ""),
        iban=str(comp_cfg.get("iban") or ""),
        bic=str(comp_cfg.get("bic") or ""),
        email=str(comp_cfg.get("email") or ""),
        pec=str(comp_cfg.get("pec") or ""),
        address=str(comp_cfg.get("address") or ""),
        phone=str(comp_cfg.get("phone") or ""),
    )

    srcs = cfg.get("sources") or {}
    meta: Dict[str, Any] = {
        "sources_config": str(sources_path),
        "profile_name": profile_name,
        "local_files": [],
    }

    counterparties = _load_counterparties(srcs.get("counterparties") or {}, base_dir)

    # 1. Ordini
    orders = []
    ord_cfg = srcs.get("orders") or {}
    ord_type = str(ord_cfg.get("type") or "").lower()
    if ord_type in ("excel", "csv", "excel_csv"):
        p = resolve_path(ord_cfg["path"], base_dir)
        meta["primary_excel"] = str(p)
        meta["local_files"].append(str(p))
        orders = load_orders_from_excel_csv(p, sheet_name=ord_cfg.get("sheet"), columns=ord_cfg.get("columns"))
    elif ord_type == "google_sheets":
        sid = ord_cfg["spreadsheet_id"]
        meta["gsheet_id"] = sid
        orders = load_orders_from_gsheet(sid, ord_cfg["range"], columns=ord_cfg.get("columns"))

    # 2. Fatture (può essere lista di sorgenti o singolo blocco)
    invoices = []
    inv_cfgs = srcs.get("invoices")
    if isinstance(inv_cfgs, dict):
        inv_cfgs = [inv_cfgs]
    for icfg in inv_cfgs or []:
        itype = str(icfg.get("type") or "").lower()
        if itype in ("excel", "csv", "excel_csv"):
            p = resolve_path(icfg["path"], base_dir)
            if "primary_excel" not in meta:
                meta["primary_excel"] = str(p)
            if str(p) not in meta["local_files"]:
                meta["local_files"].append(str(p))
            invoices.extend(
                load_invoices_from_excel_csv(
                    p,
                    sheet_name=icfg.get("sheet"),
                    columns=icfg.get("columns"),
                    default_direction=str(icfg.get("default_direction") or "attiva"),
                )
            )
        elif itype == "fatturapa_folder":
            folder = resolve_path(icfg["path"], base_dir)
            meta["fatturapa_folder"] = str(folder)
            meta["local_files"].append(str(folder))
            overlay = _load_status_overlay(icfg.get("status_overlay") or {}, base_dir)
            if (icfg.get("status_overlay") or {}).get("type") == "google_sheets":
                meta["gsheet_id"] = icfg["status_overlay"]["spreadsheet_id"]
            my_vat = str((icfg.get("direction_rules") or {}).get("my_vat") or company.vat)
            invoices.extend(load_invoices_from_fatturapa_folder(folder, my_vat=my_vat, status_overlay=overlay))

    # 3. Movimenti Bancari
    payments = []
    pay_cfg = srcs.get("payments") or {}
    if str(pay_cfg.get("type") or "").lower() in ("bank_csv", "csv"):
        p = resolve_path(pay_cfg["path"], base_dir)
        meta["bank_csv"] = str(p)
        meta["local_files"].append(str(p))
        payments = load_payments_from_bank_csv(
            p,
            delimiter=pay_cfg.get("delimiter", ";"),
            columns=pay_cfg.get("columns"),
        )

    # 4. Scadenze Fisse
    recurring_dues = []
    due_cfg = srcs.get("recurring_dues") or {}
    dtype = str(due_cfg.get("type") or "").lower()
    if dtype in ("excel", "csv", "excel_csv"):
        p = resolve_path(due_cfg["path"], base_dir)
        if str(p) not in meta["local_files"]:
            meta["local_files"].append(str(p))
        recurring_dues = load_recurring_dues_from_excel_csv(
            p, sheet_name=due_cfg.get("sheet"), columns=due_cfg.get("columns")
        )
    elif dtype == "google_sheets":
        sid = due_cfg["spreadsheet_id"]
        meta["gsheet_id"] = sid
        recurring_dues = load_recurring_dues_from_gsheet(sid, due_cfg["range"], columns=due_cfg.get("columns"))

    # 5. Storico Comunicazioni
    comm_logs = []
    comm_cfg = srcs.get("comm_history") or {}
    if str(comm_cfg.get("type") or "").lower() == "eml_folder":
        folder = resolve_path(comm_cfg["path"], base_dir)
        meta["comm_folder"] = str(folder)
        meta["local_files"].append(str(folder))
        own_hints = [company.email, company.pec]
        comm_logs = load_comm_history_from_eml_folder(folder, own_email_hints=own_hints)

    return ReconciliationDataset(
        profile_name=profile_name,
        company=company,
        counterparties=counterparties,
        orders=orders,
        invoices=invoices,
        payments=payments,
        recurring_dues=recurring_dues,
        comm_logs=comm_logs,
        source_metadata=meta,
    )


def apply_status_update(
    sources_path: Path,
    doc_id: str,
    new_status: str = "Pagata",
    notify_3016: bool = True,
    phase: Optional[int] = None,
) -> Dict[str, Any]:
    """Applica il write-back dello stato fattura sulla sorgente configurata (Excel o Google Sheet)."""
    sources_path = _resolve_phase_sources_path(sources_path, phase)
    base_dir = sources_path.parent
    cfg = json.loads(sources_path.read_text(encoding="utf-8"))
    wb_cfg = cfg.get("writeback") or {}
    wb_type = str(wb_cfg.get("type") or "").lower()

    if wb_type == "excel":
        p = resolve_path(wb_cfg["path"], base_dir)
        return update_excel_cell(
            file_path=p,
            sheet_name=wb_cfg.get("sheet", "Fatture_Attive"),
            match_col_header=wb_cfg.get("match_col", "Numero Fattura"),
            match_value=doc_id,
            target_col_header=wb_cfg.get("target_col", "Stato"),
            new_value=new_status,
        )
    if wb_type == "google_sheets":
        return update_gsheet_status(
            spreadsheet_id=wb_cfg["spreadsheet_id"],
            sheet_name=wb_cfg.get("sheet", "Stato_Fatture"),
            match_col_header=wb_cfg.get("match_col", "Numero Fattura"),
            match_value=doc_id,
            target_col_header=wb_cfg.get("target_col", "Stato"),
            new_value=new_status,
            notify_3016=notify_3016,
        )
    raise ValueError(f"Nessuna configurazione 'writeback' supportata trovata in {sources_path}")


def validate_sources_config(sources_path: Path, phase: Optional[int] = None) -> Dict[str, Any]:
    """Verifica la raggiungibilità di tutte le sorgenti dichiarate in sources.json."""
    sources_path = _resolve_phase_sources_path(sources_path, phase)
    base_dir = sources_path.parent
    cfg = json.loads(sources_path.read_text(encoding="utf-8"))
    srcs = cfg.get("sources") or {}
    checks: List[Dict[str, Any]] = []
    all_ok = True

    def _check_entry(name: str, entry: Dict[str, Any]) -> None:
        nonlocal all_ok
        etype = str(entry.get("type") or "").lower()
        if etype in ("excel", "csv", "excel_csv", "bank_csv", "json", "fatturapa_folder", "eml_folder"):
            p = resolve_path(entry["path"], base_dir)
            exists = p.exists()
            if not exists:
                all_ok = False
            checks.append({"source": name, "type": etype, "path": str(p), "ok": exists})
        elif etype == "google_sheets":
            sid = entry.get("spreadsheet_id", "")
            rng = entry.get("range", "A1:B2")
            try:
                rows = read_gsheet_rows(sid, rng)
                checks.append({"source": name, "type": etype, "spreadsheet_id": sid, "rows": len(rows), "ok": True})
            except Exception as exc:
                all_ok = False
                checks.append({"source": name, "type": etype, "spreadsheet_id": sid, "ok": False, "error": str(exc)})

    for k, v in srcs.items():
        if isinstance(v, list):
            for idx, item in enumerate(v):
                _check_entry(f"{k}[{idx}]", item)
        elif isinstance(v, dict):
            _check_entry(k, v)

    return {"ok": all_ok, "profile_name": cfg.get("profile_name"), "checks": checks}
