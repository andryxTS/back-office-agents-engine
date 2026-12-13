#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reconciliation_bridge.py
------------------------
Bridge Python deterministico per "Scadenze & Ordini"
(`ui://scadenze-ordini/reconciliation.html`) nel plugin opzionale `scadenze-ordini`.

Riusa al 100% il motore reale in `tools/reconciliation/` (ZERO logica duplicata).
Tutti i risultati sono serializzati in JSON UTF-8 su stdout; eventuali errori
diagnostici vanno solo su stderr.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ------------------------------------------------------------------------------
# UTF-8 su stdin / stdout / stderr
# ------------------------------------------------------------------------------
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


# ------------------------------------------------------------------------------
# Risoluzione portabile <ENGINE_ROOT>
# ------------------------------------------------------------------------------
def resolve_engine_root() -> Path:
    """
    Risolve `<ENGINE_ROOT>` in modo portabile sia da
    `<ENGINE_ROOT>/.agents/plugins/backoffice-suite/bin/` sia da
    `%USERPROFILE%\\.gemini\\config\\plugins\\backoffice-suite\\bin/`.
    """
    env_dir = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        if (cand / "tools" / "workspace_paths.py").is_file():
            return cand.resolve()

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "tools" / "workspace_paths.py").is_file():
            return parent.resolve()

    home_default = Path.home() / "BackOffice" / "back-office-agents-suite"
    if (home_default / "tools" / "workspace_paths.py").is_file():
        return home_default.resolve()

    cwd = Path.cwd()
    if (cwd / "tools" / "workspace_paths.py").is_file():
        return cwd.resolve()

    if env_dir and Path(env_dir).expanduser().is_dir():
        return Path(env_dir).expanduser().resolve()
    return home_default if home_default.is_dir() else cwd


ENGINE_ROOT = resolve_engine_root()
for _p in (str(ENGINE_ROOT), str(ENGINE_ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import workspace_paths  # noqa: E402
from tools import sepa_validators  # noqa: E402
from tools.reconciliation.adapters.loader import (  # noqa: E402
    _resolve_phase_sources_path,
    load_dataset_from_config,
)
from tools.reconciliation.matcher import load_rules, reconcile_dataset  # noqa: E402
from tools.reconciliation.models import (  # noqa: E402
    Counterparty,
    ReconciliationDataset,
    ReconciliationReport,
    ZERO,
    date_to_iso,
    dec_to_float,
    fmt_eur,
    normalize_name,
    parse_date,
    parse_decimal,
    q2,
)
from tools.reconciliation.outputs import generate_outputs  # noqa: E402


# ------------------------------------------------------------------------------
# Costanti, traduzioni Zero-Tech e sanitizzazione
# ------------------------------------------------------------------------------
TIMEOUT_WRITEBACK_SEC = 30
TIMEOUT_RESET_DEMO_SEC = 45

TRIGGER_ZERO_TECH_TITLES: Dict[str, str] = {
    "TRIG-REC-01": "Falso insoluto: già pagata in banca",
    "TRIG-REC-02": "Ordine completato ma non ancora fatturato",
    "TRIG-REC-03": "Acconto ricevuto, saldo ancora scaduto",
    "TRIG-REC-04": "Bonifico cumulativo da abbinare a più fatture",
    "TRIG-REC-05": "Sollecito sospeso (promessa o invio recente)",
    "TRIG-REC-06": "Nuovo ordine bloccato per insoluto grave",
    "TRIG-REC-07": "Fattura fornitore bloccata per importo difforme",
}

SEVERITY_MAP: Dict[str, Tuple[str, str, int]] = {
    "CRITICO": ("critico", "Critico", 0),
    "ALTO": ("alto", "Alto", 1),
    "MEDIO": ("medio", "Medio", 2),
    "INFO": ("info", "Informativo", 3),
}

CASHFLOW_STATUS_LABELS: Dict[str, str] = {
    "positivo": "Positivo",
    "attenzione": "Attenzione",
    "critico": "Critico",
}

COMPUTED_STATUS_LABELS: Dict[str, str] = {
    "PAGATA": "Pagata",
    "PAGATA_IN_BANCA_DA_AGGIORNARE": "Già pagata in banca",
    "MATCH_CUMULATIVO_PROPOSTO": "Abbinamento cumulativo proposto",
    "IN_SCADENZA": "In scadenza",
    "SOSPESA_PROMESSA_PAGAMENTO": "Sospesa (promessa di pagamento)",
    "SOSPESA_COOLDOWN": "Sospesa (sollecito recente)",
    "PARZIALE_SCADUTA": "Acconto versato, saldo scaduto",
    "INSOLUTO_GRAVE": "Insoluto grave",
    "SCADUTA_VIP_FRANCHIGIA": "Scaduta (cliente prioritario)",
    "SCADUTA_STANDARD": "Scaduta",
    "APPROVATA_SEPA": "Approvata per distinta bonifici",
    "BLOCCATA_CONTESTAZIONE": "Bloccata per importo difforme",
    "ORDINE_NON_FATTURATO": "Consegnato ma non fatturato",
    "ORDINE_BLOCCATO": "Bloccato per insoluto cliente",
}

DECLARED_STATUS_LABELS: Dict[str, str] = {
    "pagata": "Pagata",
    "parziale": "Parziale",
    "non_pagata": "Da incassare",
    "da_pagare": "Da pagare",
    "contestata": "Contestata",
    "completato": "Consegnato",
    "aperto": "Aperto",
    "in_lavorazione": "In lavorazione",
    "annullato": "Annullato",
}

ESCALATION_ACTION_LABELS: Dict[str, str] = {
    "NESSUNA": "Nessuna azione richiesta",
    "BLOCCA_SOLLECITO_AGGIORNA_STATO": "Aggiorna stato a Pagata",
    "CONFERMA_MATCH_CUMULATIVO": "Conferma abbinamento cumulativo",
    "PROMEMORIA_KEEP_VERIFICA": "Verifica accredito alla scadenza promessa",
    "ATTENDI_COOLDOWN": "Attendi prima di un nuovo sollecito",
    "SOLLECITO_RESIDUO_ACCONTO": "Prepara email per il solo saldo residuo",
    "PEC_DIFFIDA": "Prepara bozza PEC di diffida",
    "WHATSAPP_CORTESE": "Promemoria cortese pronto",
    "EMAIL_FORMALE": "Prepara sollecito formale",
    "PEC_CONTESTAZIONE_FORNITORE": "Prepara PEC di contestazione fornitore",
    "INCLUDI_IN_SEPA": "Includi nella distinta SEPA",
}

DRAFT_TYPE_LABELS: Dict[str, str] = {
    "email_residuo_acconto": "Email saldo residuo",
    "pec_diffida_blocco": "PEC diffida e sospensione",
    "pec_contestazione_fornitore": "PEC contestazione fornitore",
}

_ZERO_TECH_REPLACEMENTS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\(\s*es\.?\s*tramite\s+comando\s+apply-match[^)]*\)", re.IGNORECASE), ""),
    (re.compile(r"\(\s*promemoria\s+urgente\s+predisposto\s+per\s+Google\s+Keep\s*\)", re.IGNORECASE), "(promemoria urgente in agenda)"),
    (re.compile(r"\bGoogle\s+Keep\b", re.IGNORECASE), "in agenda"),
    (re.compile(r"\bKeep\b", re.IGNORECASE), "agenda"),
    (re.compile(r"\bin\s+Split-View\s*:3016\b", re.IGNORECASE), "nel confronto affiancato"),
    (re.compile(r"\bSplit-View\s*:3016\b", re.IGNORECASE), "confronto affiancato"),
    (re.compile(r"\bSEPA\s+pain\.001(?:\.001\.03)?\b", re.IGNORECASE), "SEPA"),
    (re.compile(r"\bpain\.001(?:\.001\.03)?\b", re.IGNORECASE), "SEPA"),
    (re.compile(r"\bperiodo\s+di\s+cooldown\b", re.IGNORECASE), "periodo di attesa"),
    (re.compile(r"\bsoglia\s+cooldown\b", re.IGNORECASE), "soglia di attesa"),
    (re.compile(r"\bcooldown\b", re.IGNORECASE), "attesa"),
    (re.compile(r"'non_pagata'", re.IGNORECASE), "'Da incassare'"),
    (re.compile(r"'da_pagare'", re.IGNORECASE), "'Da pagare'"),
    (re.compile(r"\bapply-match\b", re.IGNORECASE), "aggiornamento stato"),
    (re.compile(r":3016|:3055|:9223"), ""),
    (re.compile(r"\b(?:TRIG-REC-\d+|TRIG-PREV-\d+|TRIG-RT-\d+|SYS-\d+|PROC-\d+|APROC-\d+)\b", re.IGNORECASE), ""),
    (re.compile(r"\b(?:CLI|JSON|SQLite|sidecar|Minibrowser|CDP|IMAP|SMTP)\b", re.IGNORECASE), ""),
    (re.compile(r"\s*\(?--[a-z0-9][a-z0-9-]*\)?", re.IGNORECASE), ""),
]


def _clean_zero_tech(text: Any) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = raw
    for pat, repl in _ZERO_TECH_REPLACEMENTS:
        cleaned = pat.sub(repl, cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return cleaned.strip(" -:")


def _slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:48] or "item"


def _subprocess_creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _run_python_subprocess(args: List[str], timeout: int) -> Tuple[int, Any, str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("BACKOFFICE_ENGINE_DIR", str(ENGINE_ROOT))
    cmd = [sys.executable, "-u", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ENGINE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_subprocess_creationflags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, {"ok": False, "error": "Operazione interrotta per superamento del tempo limite."}, "timeout"
    except Exception as exc:
        return 1, {"ok": False, "error": _clean_zero_tech(str(exc))}, str(exc)

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    parsed: Any = None
    if stdout:
        try:
            parsed = json.loads(stdout)
        except Exception:
            m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])\s*$", stdout)
            if m:
                try:
                    parsed = json.loads(m.group(1))
                except Exception:
                    parsed = None
    if parsed is None:
        parsed = {
            "ok": proc.returncode == 0,
            "stdout": stdout[:1000],
            "error": _clean_zero_tech(stderr[:500]) if proc.returncode != 0 else None,
        }
    return proc.returncode, parsed, stderr


# ------------------------------------------------------------------------------
# Scoperta Scenari (Demo Sandbox + eventuali config utente)
# ------------------------------------------------------------------------------
def discover_scenarios(user_root: Path) -> List[Dict[str, Any]]:
    scenarios: List[Dict[str, Any]] = []
    seen_ids: set = set()

    demo_dir = ENGINE_ROOT / "Demo_Sandbox_Riconciliazione"
    demo_entries = [
        ("locale_excel", "sources_excel.json", "Excel Locale + Banca", "excel"),
        ("cloud_gsheets_xml", "sources_cloud.json", "Google Sheets + Fatture Elettroniche", "cloud"),
    ]
    for sid, fname, label, kind in demo_entries:
        p = demo_dir / fname
        if p.is_file():
            scenarios.append({
                "id": sid,
                "label": label,
                "kind": kind,
                "path": str(p.resolve()),
                "isDemoSandbox": (p.parent / "reset_demo.py").is_file(),
            })
            seen_ids.add(sid)

    user_cfg_dir = user_root / "config"
    if user_cfg_dir.is_dir():
        for p in sorted(user_cfg_dir.glob("sources*.json")):
            if re.search(r"_fase[123]$", p.stem, re.IGNORECASE):
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("sources"), dict):
                    continue
            except Exception:
                continue
            prof = str(raw.get("profile_name") or p.stem).strip()
            sid = prof if prof not in seen_ids else f"utente_{prof}"
            srcs = raw.get("sources") or {}
            srcs_str = json.dumps(srcs).lower()
            kind = "cloud" if ("google_sheets" in srcs_str or "fatturapa_folder" in srcs_str) else "excel"
            comp_name = str((raw.get("company") or {}).get("name") or "").strip()
            label = str(raw.get("label") or "").strip() or (
                f"{comp_name} ({'Cloud' if kind == 'cloud' else 'Excel Locale'})"
                if comp_name
                else prof.replace("_", " ").title()
            )
            scenarios.append({
                "id": sid,
                "label": _clean_zero_tech(label) or "Archivio Aziendale",
                "kind": kind,
                "path": str(p.resolve()),
                "isDemoSandbox": (p.parent / "reset_demo.py").is_file(),
            })
            seen_ids.add(sid)

    return scenarios


def _parse_phase(raw_phase: Any) -> Optional[int]:
    if raw_phase is None or raw_phase == "" or str(raw_phase).strip().lower() in ("null", "none", "all", "0"):
        return None
    try:
        val = int(raw_phase)
        if val in (1, 2, 3):
            return val
    except (TypeError, ValueError):
        pass
    raise ValueError("La fase selezionata deve essere 1, 2 oppure 3.")


def resolve_scenario(
    source_param: Any,
    phase_param: Any,
    user_root: Path,
) -> Tuple[Dict[str, Any], Path, Optional[int], List[Dict[str, Any]]]:
    scenarios = discover_scenarios(user_root)
    phase = _parse_phase(phase_param)
    req = str(source_param or "").strip()

    chosen: Optional[Dict[str, Any]] = None
    if not req or req.lower() == "auto":
        chosen = next((s for s in scenarios if s["id"] == "locale_excel"), scenarios[0] if scenarios else None)
    else:
        chosen = next((s for s in scenarios if s["id"].lower() == req.lower()), None)
        if chosen is None:
            # Supporto eventuale percorso diretto sicuro dentro Demo_Sandbox o USER_ROOT
            cand = Path(req).expanduser()
            if cand.is_file():
                resolved_cand = cand.resolve()
                allowed_roots = [
                    (ENGINE_ROOT / "Demo_Sandbox_Riconciliazione").resolve(),
                    user_root.resolve(),
                ]
                if any(
                    resolved_cand == root or root in resolved_cand.parents
                    for root in allowed_roots
                ):
                    chosen = {
                        "id": resolved_cand.stem,
                        "label": resolved_cand.stem.replace("_", " ").title(),
                        "kind": "cloud" if "cloud" in resolved_cand.stem.lower() else "excel",
                        "path": str(resolved_cand),
                        "isDemoSandbox": (resolved_cand.parent / "reset_demo.py").is_file(),
                    }

    if chosen is None:
        raise FileNotFoundError("Nessun archivio di riconciliazione configurato o trovato.")

    base_sources_path = Path(chosen["path"]).resolve()
    resolved_sources_path = _resolve_phase_sources_path(base_sources_path, phase)
    return chosen, resolved_sources_path, phase, scenarios


def _detect_writeback_backend(sources_path: Path) -> str:
    try:
        cfg = json.loads(sources_path.read_text(encoding="utf-8"))
        wb_type = str((cfg.get("writeback") or {}).get("type") or "").strip().lower()
        if wb_type in ("excel", "google_sheets"):
            return wb_type
    except Exception:
        pass
    return "none"


def _run_engine_in_memory(
    sources_path: Path,
    phase: Optional[int],
    ref_date_str: Optional[str],
) -> Tuple[ReconciliationDataset, ReconciliationReport]:
    rules_path = sources_path.parent / "rules.json"
    dataset = load_dataset_from_config(sources_path, phase=phase)
    rules = load_rules(rules_path if rules_path.is_file() else None)
    ref_date = parse_date(ref_date_str) if ref_date_str else None
    report = reconcile_dataset(dataset, rules=rules, reference_date=ref_date)
    return dataset, report


# ------------------------------------------------------------------------------
# Helper lettura read-only output esistenti + costruzione contratto UI
# ------------------------------------------------------------------------------
def _find_cp(name: str, cps: List[Counterparty]) -> Optional[Counterparty]:
    n = normalize_name(name)
    for cp in cps:
        cn = normalize_name(cp.name)
        if cn == n or cn in n or n in cn:
            return cp
    return None


def _build_whatsapp_boxes(report: ReconciliationReport, dataset: ReconciliationDataset) -> List[Dict[str, str]]:
    comp = report.company
    boxes: List[Dict[str, str]] = []
    for rec in report.active_invoices:
        if rec.escalation_action == "WHATSAPP_CORTESE":
            cp = _find_cp(rec.invoice.counterparty_name, dataset.counterparties)
            contact = cp.contact_name if (cp and cp.contact_name) else rec.invoice.counterparty_name
            boxes.append({
                "counterparty": rec.invoice.counterparty_name,
                "docRef": rec.invoice.doc_id,
                "text": (
                    f"Buongiorno {contact}, un veloce promemoria di cortesia per la fattura "
                    f"{rec.invoice.doc_id} di {fmt_eur(rec.residual_amount)}. "
                    f"Ci faccia sapere se serve copia del documento. Grazie mille! — {comp.name}"
                ),
            })
    return boxes


def _format_draft_item(raw_draft: Dict[str, Any]) -> Dict[str, str]:
    dtype = str(raw_draft.get("type") or "email").strip()
    type_label = DRAFT_TYPE_LABELS.get(dtype, "Bozza email")
    file_path = str(raw_draft.get("file") or "").strip()
    kind = "pec" if "pec" in dtype.lower() else "email"
    return {
        "type": dtype,
        "typeLabel": type_label,
        "label": type_label,
        "kind": kind,
        "counterparty": str(raw_draft.get("counterparty") or "").strip(),
        "docRef": str(raw_draft.get("doc_ref") or raw_draft.get("docRef") or "").strip(),
        "file": file_path,
        "path": file_path,
    }


def _format_sepa_item(raw_sepa: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw_sepa, dict) or not raw_sepa.get("file"):
        return None
    f_path = Path(str(raw_sepa["file"]))
    if not f_path.is_file():
        return None
    nb_txs = raw_sepa.get("nbTxs")
    if nb_txs is None:
        nb_txs = raw_sepa.get("nb_txs") or 0
    ctrl_sum = raw_sepa.get("ctrlSum")
    if ctrl_sum is None:
        ctrl_sum = raw_sepa.get("ctrl_sum") or 0.0
    resolved = str(f_path.resolve())
    return {
        "file": resolved,
        "path": resolved,
        "label": "Verifica distinta bonifici",
        "nbTxs": int(nb_txs),
        "count": int(nb_txs),
        "ctrlSum": float(ctrl_sum),
        "total": float(ctrl_sum),
        "valid": bool(raw_sepa.get("valid", False)),
    }


def _infer_draft_meta_from_filename(eml_path: Path) -> Dict[str, str]:
    stem = eml_path.stem
    dtype = "email"
    if stem.startswith("Bozza_Sollecito_Residuo_"):
        dtype = "email_residuo_acconto"
    elif stem.startswith("Bozza_PEC_Diffida_"):
        dtype = "pec_diffida_blocco"
    elif stem.startswith("Bozza_PEC_Contestazione_"):
        dtype = "pec_contestazione_fornitore"
    clean_name = re.sub(
        r"^Bozza_(?:Sollecito_Residuo|PEC_Diffida|PEC_Contestazione)_",
        "",
        stem,
    ).replace("_", " ").strip()
    type_label = DRAFT_TYPE_LABELS.get(dtype, "Bozza email")
    resolved = str(eml_path.resolve())
    return {
        "type": dtype,
        "typeLabel": type_label,
        "label": type_label,
        "kind": "pec" if "pec" in dtype else "email",
        "counterparty": clean_name or eml_path.stem,
        "docRef": "",
        "file": resolved,
        "path": resolved,
    }


def _inspect_ready_outputs_readonly(sources_dir: Path, profile_name: str) -> Dict[str, Any]:
    """Ispeziona in SOLA LETTURA eventuali bozze/SEPA/report già presenti in `Output_<profile_name>`."""
    out_dir = (sources_dir / f"Output_{profile_name}").resolve()
    drafts: List[Dict[str, str]] = []
    seen_files: set = set()
    sepa_obj: Optional[Dict[str, Any]] = None
    report_md_path: Optional[str] = None

    if not out_dir.is_dir():
        return {
            "outDir": str(out_dir),
            "drafts": [],
            "sepa": None,
            "reportMd": None,
            "report": None,
        }

    md_cand = out_dir / f"Report_Riconciliazione_{profile_name}.md"
    if md_cand.is_file():
        report_md_path = str(md_cand.resolve())

    json_cand = out_dir / f"Report_Riconciliazione_{profile_name}.json"
    if json_cand.is_file():
        try:
            saved = json.loads(json_cand.read_text(encoding="utf-8"))
            saved_out = saved.get("outputs") if isinstance(saved, dict) else None
            if isinstance(saved_out, dict):
                for d in saved_out.get("drafts") or []:
                    if not isinstance(d, dict) or not d.get("file"):
                        continue
                    fp = Path(str(d["file"]))
                    if fp.is_file():
                        resolved_str = str(fp.resolve())
                        item = _format_draft_item({**d, "file": resolved_str})
                        drafts.append(item)
                        seen_files.add(resolved_str.lower())
                sepa_obj = _format_sepa_item(saved_out.get("sepa"))
        except Exception:
            pass

    drafts_dir = out_dir / "Bozze_Email"
    if drafts_dir.is_dir():
        for eml_p in sorted(drafts_dir.glob("*.eml")):
            resolved_str = str(eml_p.resolve())
            if resolved_str.lower() not in seen_files:
                drafts.append(_infer_draft_meta_from_filename(eml_p))
                seen_files.add(resolved_str.lower())

    sepa_cand = out_dir / "Distinta_SEPA_Fornitori_Approvati.xml"
    if sepa_obj is None and sepa_cand.is_file():
        resolved_sepa = str(sepa_cand.resolve())
        try:
            insp = sepa_validators.inspect_sepa_pain001(str(sepa_cand))
            quad = insp.get("quadratura") or {}
            nb = int(quad.get("calculated_nb_of_txs") or insp.get("transactions_count") or 0)
            cs = float(quad.get("calculated_ctrl_sum") or 0.0)
            sepa_obj = {
                "file": resolved_sepa,
                "path": resolved_sepa,
                "label": "Verifica distinta bonifici",
                "nbTxs": nb,
                "count": nb,
                "ctrlSum": cs,
                "total": cs,
                "valid": bool(quad.get("all_checks_passed", False)),
            }
        except Exception:
            sepa_obj = {
                "file": resolved_sepa,
                "path": resolved_sepa,
                "label": "Verifica distinta bonifici",
                "nbTxs": 0,
                "count": 0,
                "ctrlSum": 0.0,
                "total": 0.0,
                "valid": False,
            }

    return {
        "outDir": str(out_dir),
        "drafts": drafts,
        "sepa": sepa_obj,
        "reportMd": report_md_path,
        "report": report_md_path,
    }


def _existing_file_or_none(path_val: Any) -> Optional[str]:
    if not path_val:
        return None
    try:
        p = Path(str(path_val))
        if p.is_file():
            return str(p.resolve())
    except Exception:
        pass
    return None


def _build_quick_links(report: ReconciliationReport) -> Dict[str, Optional[str]]:
    meta = report.source_metadata or {}
    primary_excel = _existing_file_or_none(meta.get("primary_excel"))
    bank_csv = _existing_file_or_none(meta.get("bank_csv"))
    gsheet_id = str(meta.get("gsheet_id") or "").strip() or None

    fattura_sample: Optional[str] = None
    fdir_raw = meta.get("fatturapa_folder")
    if fdir_raw:
        fdir = Path(str(fdir_raw))
        if fdir.is_dir():
            p7m_files = sorted(fdir.glob("*.xml.p7m"))
            if p7m_files:
                fattura_sample = str(p7m_files[0].resolve())
            else:
                xml_files = sorted(fdir.glob("*.xml"))
                if xml_files:
                    fattura_sample = str(xml_files[0].resolve())

    split_left = bank_csv
    split_right: Optional[str] = None
    split_label = "Confronto affiancato"
    if bank_csv and primary_excel:
        split_right = primary_excel
        split_label = "Estratto conto vs Registro"
    elif bank_csv and fattura_sample:
        split_right = fattura_sample
        split_label = "Estratto conto vs Fattura elettronica"

    return {
        "primaryDocPath": primary_excel,
        "gsheetId": gsheet_id,
        "splitLeft": split_left if (split_left and split_right) else None,
        "splitRight": split_right if (split_left and split_right) else None,
        "splitLabel": split_label,
        "fatturaSamplePath": fattura_sample,
    }


def _build_load_response(
    chosen_scenario: Dict[str, Any],
    sources_path: Path,
    phase: Optional[int],
    scenarios: List[Dict[str, Any]],
    dataset: ReconciliationDataset,
    report: ReconciliationReport,
    mode: str = "full",
    tab: Optional[str] = None,
    filter_val: Optional[str] = None,
    selected_id: Optional[str] = None,
) -> Dict[str, Any]:
    wb_backend = _detect_writeback_backend(sources_path)
    can_wb_globally = wb_backend in ("excel", "google_sheets")
    wb_target_label = (
        "Registro Excel Locale"
        if wb_backend == "excel"
        else ("Foglio Google Sheets Online" if wb_backend == "google_sheets" else "Prospetto contabile")
    )
    meta = report.source_metadata or {}
    primary_excel = _existing_file_or_none(meta.get("primary_excel"))
    bank_csv = _existing_file_or_none(meta.get("bank_csv"))
    gsheet_id = str(meta.get("gsheet_id") or "").strip() or None
    quick_links = _build_quick_links(report)

    # Mappa rapida doc_id -> file sorgente (es. XML/p7m o Excel)
    inv_source_by_doc: Dict[str, Optional[str]] = {}
    for rec in (*report.active_invoices, *report.passive_invoices):
        inv_source_by_doc[rec.invoice.doc_id] = _existing_file_or_none(rec.invoice.source_ref) or primary_excel

    # Mappa proposte cumulative per doc_id
    cum_docs_by_doc: Dict[str, List[str]] = {}
    cum_payment_by_doc: Dict[str, Dict[str, Any]] = {}
    for prop in report.cumulative_proposals:
        matched_ids = [str(m.get("doc_id") or "") for m in (prop.get("matched_invoices") or []) if m.get("doc_id")]
        pay_dict = prop.get("payment") or {}
        for did in matched_ids:
            cum_docs_by_doc[did] = matched_ids
            cum_payment_by_doc[did] = pay_dict

    # 1. Cashflow
    cashflow_out: Dict[str, Dict[str, Any]] = {}
    for key in ("7gg", "15gg", "30gg"):
        cf = report.cashflow.get(key)
        if not cf:
            cashflow_out[key] = {
                "horizonDays": int(key.replace("gg", "")),
                "inflows": 0.0,
                "expectedInflows": 0.0,
                "outflowsSuppliers": 0.0,
                "expectedOutflowsSuppliers": 0.0,
                "outflowsFixed": 0.0,
                "expectedOutflowsFixed": 0.0,
                "net": 0.0,
                "netCashflow": 0.0,
                "status": "positivo",
                "statusLabel": "Positivo",
                "items": {"inflows": [], "suppliers": [], "fixedDues": []},
            }
            continue
        st_low = str(cf.status or "POSITIVO").strip().lower()
        raw_items = cf.items or {}
        inflows_list = [
            {
                "docId": str(it.get("doc_id") or ""),
                "counterparty": str(it.get("counterparty") or ""),
                "dueDate": it.get("due_date"),
                "amount": float(it.get("amount") or 0.0),
                "statusLabel": COMPUTED_STATUS_LABELS.get(str(it.get("status") or ""), "In attesa"),
            }
            for it in (raw_items.get("inflows") or [])
        ]
        suppliers_list = [
            {
                "docId": str(it.get("doc_id") or ""),
                "supplier": str(it.get("supplier") or ""),
                "counterparty": str(it.get("supplier") or ""),
                "dueDate": it.get("due_date"),
                "amount": float(it.get("amount") or 0.0),
                "ibanValid": bool(it.get("iban_valid", False)),
            }
            for it in (raw_items.get("suppliers") or [])
        ]
        fixed_list = [
            {
                "dueId": str(it.get("due_id") or ""),
                "title": str(it.get("title") or ""),
                "dueDate": it.get("due_date"),
                "amount": float(it.get("amount") or 0.0),
                "category": str(it.get("category") or "fiscale"),
            }
            for it in (raw_items.get("fixed_dues") or [])
        ]
        inflows_val = dec_to_float(cf.expected_inflows)
        supp_val = dec_to_float(cf.expected_outflows_suppliers)
        fixed_val = dec_to_float(cf.expected_outflows_fixed)
        net_val = dec_to_float(cf.net_cashflow)
        cashflow_out[key] = {
            "horizonDays": int(cf.horizon_days),
            "inflows": inflows_val,
            "expectedInflows": inflows_val,
            "outflowsSuppliers": supp_val,
            "expectedOutflowsSuppliers": supp_val,
            "outflowsFixed": fixed_val,
            "expectedOutflowsFixed": fixed_val,
            "net": net_val,
            "netCashflow": net_val,
            "status": st_low,
            "statusLabel": CASHFLOW_STATUS_LABELS.get(st_low, st_low.capitalize()),
            "items": {
                "inflows": inflows_list,
                "suppliers": suppliers_list,
                "fixedDues": fixed_list,
            },
        }

    # 2. KPI
    total_receivables = ZERO
    real_overdue_total = ZERO
    real_overdue_count = 0
    false_overdue_count = 0
    false_overdue_total = ZERO
    partial_count = 0

    real_overdue_statuses = {
        "INSOLUTO_GRAVE",
        "SCADUTA_STANDARD",
        "SCADUTA_VIP_FRANCHIGIA",
        "PARZIALE_SCADUTA",
        "SOSPESA_PROMESSA_PAGAMENTO",
        "SOSPESA_COOLDOWN",
    }

    partial_amount = ZERO
    for rec in report.active_invoices:
        if rec.computed_status not in ("PAGATA", "PAGATA_IN_BANCA_DA_AGGIORNARE"):
            total_receivables = q2(total_receivables + rec.residual_amount)
        if rec.computed_status == "PAGATA_IN_BANCA_DA_AGGIORNARE":
            false_overdue_count += 1
            false_overdue_total = q2(false_overdue_total + rec.invoice.amount_gross)
        elif rec.computed_status in real_overdue_statuses:
            real_overdue_count += 1
            real_overdue_total = q2(real_overdue_total + rec.residual_amount)
            if rec.computed_status == "PARZIALE_SCADUTA":
                partial_count += 1
                partial_amount = q2(partial_amount + rec.residual_amount)

    cum_amount = q2(sum((parse_decimal(p.get("total_matched") or 0) for p in report.cumulative_proposals), ZERO))
    partials_and_cum_count = partial_count + len(report.cumulative_proposals)
    partials_and_cum_amount = dec_to_float(q2(partial_amount + cum_amount))
    sepa_approved_count = int(report.stats.get("sepa_approved_count", len(report.sepa_approved)))
    sepa_approved_total = float(report.stats.get("sepa_approved_total", 0.0))

    kpis = {
        "totalReceivables": dec_to_float(total_receivables),
        "openCredits": dec_to_float(total_receivables),
        "realOverdueTotal": dec_to_float(real_overdue_total),
        "realOverdue": dec_to_float(real_overdue_total),
        "realOverdueCount": real_overdue_count,
        "falseOverdueCount": false_overdue_count,
        "falseInsolventsCount": false_overdue_count,
        "falseOverdueTotal": dec_to_float(false_overdue_total),
        "falseInsolventsAmount": dec_to_float(false_overdue_total),
        "partialAndCumulativeCount": partials_and_cum_count,
        "partialsAndCumulativeCount": partials_and_cum_count,
        "partialsAndCumulativeAmount": partials_and_cum_amount,
        "sepaApprovedCount": sepa_approved_count,
        "suppliersReadyCount": sepa_approved_count,
        "sepaApprovedTotal": sepa_approved_total,
        "suppliersReadyAmount": sepa_approved_total,
        "sepaBlockedCount": int(report.stats.get("sepa_blocked_count", len(report.sepa_blocked))),
        "sepaBlockedTotal": float(report.stats.get("sepa_blocked_total", 0.0)),
        "unbilledOrdersCount": int(report.stats.get("unbilled_orders_count", len(report.unbilled_orders))),
        "unbilledOrdersTotal": float(report.stats.get("unbilled_orders_total", 0.0)),
        "blockedOrdersCount": int(report.stats.get("blocked_new_orders_count", len(report.blocked_new_orders))),
        "cashflow7Net": cashflow_out["7gg"]["net"],
        "cashflow15Net": cashflow_out["15gg"]["net"],
        "cashflow30Net": cashflow_out["30gg"]["net"],
        "netCashflow30": cashflow_out["30gg"]["net"],
        "cashflow30Status": cashflow_out["30gg"]["status"],
    }

    # 3. Anomalies (Zero-Tech, ordinate per severità decrescente)
    anomalies_sortable: List[Tuple[int, str, Dict[str, Any]]] = []
    for idx, t in enumerate(report.triggers, start=1):
        sev_key, sev_label, sev_rank = SEVERITY_MAP.get(t.severity.upper(), ("info", "Informativo", 3))
        tid = t.trigger_id.upper()
        title = TRIGGER_ZERO_TECH_TITLES.get(tid) or _clean_zero_tech(t.title) or "Segnalazione da verificare"

        doc_ids: List[str] = []
        if tid == "TRIG-REC-04":
            matched = (t.details or {}).get("matched_invoices") or []
            doc_ids = [str(m.get("doc_id") or "").strip() for m in matched if m.get("doc_id")]
        elif tid == "TRIG-REC-06":
            doc_ids = [str(d).strip() for d in ((t.details or {}).get("overdue_docs") or []) if d]
        else:
            det_doc = str((t.details or {}).get("doc_id") or "").strip()
            if det_doc:
                doc_ids = [det_doc]
            elif t.doc_ref:
                doc_ids = [t.doc_ref]

        can_writeback = can_wb_globally and tid in ("TRIG-REC-01", "TRIG-REC-04") and bool(doc_ids)
        can_generate_draft = tid in ("TRIG-REC-03", "TRIG-REC-06", "TRIG-REC-07")

        source_path: Optional[str] = None
        if tid == "TRIG-REC-07":
            source_path = _existing_file_or_none((t.details or {}).get("source_ref")) or primary_excel
        elif doc_ids:
            source_path = inv_source_by_doc.get(doc_ids[0]) or primary_excel
        else:
            source_path = primary_excel

        split_left = bank_csv if (bank_csv and source_path) else None
        split_right = source_path if split_left else None

        action_clean = _clean_zero_tech(t.action_required)
        anom_obj = {
            "id": f"case-{idx:02d}-{_slug(t.doc_ref)}",
            "severity": sev_key,
            "severityLabel": sev_label,
            "title": title,
            "counterparty": t.counterparty,
            "docRef": t.doc_ref,
            "docIds": doc_ids,
            "amount": dec_to_float(t.amount),
            "summary": _clean_zero_tech(t.summary),
            "actionSuggested": action_clean,
            "actionRequired": action_clean,
            "canWriteback": can_writeback,
            "writebackTargetStatus": "Pagata" if can_writeback else None,
            "writebackStatus": "Pagata" if can_writeback else None,
            "writebackTarget": wb_target_label if can_writeback else "",
            "canGenerateDraft": can_generate_draft,
            "canOpenSplit": bool(split_left and split_right),
            "sourcePath": source_path,
            "gsheetId": gsheet_id,
            "splitLeft": split_left,
            "splitRight": split_right,
        }
        anomalies_sortable.append((sev_rank, t.doc_ref, anom_obj))

    anomalies_sortable.sort(key=lambda x: (x[0], x[1]))
    anomalies = [x[2] for x in anomalies_sortable]

    # 4. Entries (fatture attive, passive, ordini non fatturati, ordini bloccati)
    entries: List[Dict[str, Any]] = []
    sepa_approved_by_doc = {str(s["doc_id"]): s for s in report.sepa_approved}
    sepa_blocked_by_doc = {str(b["doc_id"]): b for b in report.sepa_blocked}

    for rec in report.active_invoices:
        inv = rec.invoice
        st = rec.computed_status
        if st == "PAGATA_IN_BANCA_DA_AGGIORNARE":
            category = "false_overdue"
        elif st in ("INSOLUTO_GRAVE", "SCADUTA_STANDARD", "SCADUTA_VIP_FRANCHIGIA", "SOSPESA_PROMESSA_PAGAMENTO", "SOSPESA_COOLDOWN"):
            category = "overdue"
        elif st in ("PARZIALE_SCADUTA", "MATCH_CUMULATIVO_PROPOSTO"):
            category = "verify"
        else:
            category = "reconciled"

        matched_pays = [
            {
                "paymentId": p.payment_id,
                "valueDate": date_to_iso(p.value_date),
                "amount": dec_to_float(p.amount),
                "description": p.description,
            }
            for p in rec.matched_payments
        ]
        if st == "MATCH_CUMULATIVO_PROPOSTO" and not matched_pays and inv.doc_id in cum_payment_by_doc:
            cpay = cum_payment_by_doc[inv.doc_id]
            matched_pays.append({
                "paymentId": str(cpay.get("payment_id") or ""),
                "valueDate": cpay.get("value_date"),
                "amount": float(cpay.get("amount") or 0.0),
                "description": str(cpay.get("description") or ""),
            })

        wb_ids: List[str] = []
        if can_wb_globally and st == "PAGATA_IN_BANCA_DA_AGGIORNARE":
            wb_ids = [inv.doc_id]
        elif can_wb_globally and st == "MATCH_CUMULATIVO_PROPOSTO":
            wb_ids = cum_docs_by_doc.get(inv.doc_id, [inv.doc_id])

        src_path = _existing_file_or_none(inv.source_ref) or primary_excel
        sp_left = bank_csv if (bank_csv and src_path) else None
        sp_right = src_path if sp_left else None

        cat_to_tags = {
            "false_overdue": ["falsi_insoluti", "da_verificare"],
            "overdue": ["scadute", "da_verificare"],
            "verify": ["da_verificare"],
            "reconciled": ["riconciliate"],
        }
        act_lbl = ESCALATION_ACTION_LABELS.get(rec.escalation_action, "Nessuna azione richiesta")

        entries.append({
            "id": f"attiva:{inv.doc_id}",
            "docId": inv.doc_id,
            "kind": "attiva",
            "direction": "attiva",
            "kindLabel": "Fattura Cliente",
            "counterparty": inv.counterparty_name,
            "docType": (inv.doc_type or "fattura").replace("_", " ").capitalize(),
            "issueDate": date_to_iso(inv.issue_date),
            "dueDate": date_to_iso(inv.due_date),
            "amountGross": dec_to_float(inv.amount_gross),
            "paidAmount": dec_to_float(rec.paid_amount),
            "residualAmount": dec_to_float(rec.residual_amount),
            "moraAmount": dec_to_float(rec.mora_amount),
            "totalDue": dec_to_float(rec.total_due),
            "daysOverdue": int(rec.days_overdue),
            "declaredStatus": DECLARED_STATUS_LABELS.get(inv.declared_status, inv.declared_status),
            "statusKey": st,
            "computedStatus": st,
            "statusLabel": COMPUTED_STATUS_LABELS.get(st, st.replace("_", " ").capitalize()),
            "category": category,
            "filterTags": cat_to_tags.get(category, []),
            "actionLabel": act_lbl,
            "escalationAction": act_lbl,
            "reason": _clean_zero_tech(rec.reason),
            "orderRef": inv.order_ref or "",
            "matchedPayments": matched_pays,
            "canWriteback": bool(wb_ids),
            "writebackTargetStatus": "Pagata" if wb_ids else None,
            "writebackStatus": "Pagata" if wb_ids else None,
            "writebackDocIds": wb_ids,
            "sourcePath": src_path,
            "gsheetId": gsheet_id,
            "splitLeft": sp_left,
            "splitRight": sp_right,
            "sepaApproved": False,
            "sepaBlocked": False,
            "iban": inv.iban or "",
            "ibanValid": None,
        })

    for rec in report.passive_invoices:
        inv = rec.invoice
        st = rec.computed_status
        category = "reconciled" if st == "PAGATA" else "suppliers"
        sa = sepa_approved_by_doc.get(inv.doc_id)
        sb = sepa_blocked_by_doc.get(inv.doc_id)
        src_path = _existing_file_or_none(inv.source_ref) or primary_excel
        sp_left = bank_csv if (bank_csv and src_path) else None
        sp_right = src_path if sp_left else None
        act_lbl = ESCALATION_ACTION_LABELS.get(rec.escalation_action, "Nessuna azione richiesta")
        pass_tags = ["riconciliate", "fornitori"] if category == "reconciled" else (
            ["fornitori", "da_verificare"] if sb is not None else ["fornitori"]
        )

        entries.append({
            "id": f"passiva:{inv.doc_id}",
            "docId": inv.doc_id,
            "kind": "passiva",
            "direction": "passiva",
            "kindLabel": "Fattura Fornitore",
            "counterparty": inv.counterparty_name,
            "docType": (inv.doc_type or "fattura").replace("_", " ").capitalize(),
            "issueDate": date_to_iso(inv.issue_date),
            "dueDate": date_to_iso(inv.due_date),
            "amountGross": dec_to_float(inv.amount_gross),
            "paidAmount": dec_to_float(rec.paid_amount),
            "residualAmount": dec_to_float(rec.residual_amount),
            "moraAmount": 0.0,
            "totalDue": dec_to_float(rec.total_due),
            "daysOverdue": int(rec.days_overdue),
            "declaredStatus": DECLARED_STATUS_LABELS.get(inv.declared_status, inv.declared_status),
            "statusKey": st,
            "computedStatus": st,
            "statusLabel": COMPUTED_STATUS_LABELS.get(st, st.replace("_", " ").capitalize()),
            "category": category,
            "filterTags": pass_tags,
            "actionLabel": act_lbl,
            "escalationAction": act_lbl,
            "reason": _clean_zero_tech(rec.reason),
            "orderRef": inv.order_ref or "",
            "matchedPayments": [],
            "canWriteback": False,
            "writebackTargetStatus": None,
            "writebackStatus": None,
            "writebackDocIds": [],
            "sourcePath": src_path,
            "gsheetId": gsheet_id,
            "splitLeft": sp_left,
            "splitRight": sp_right,
            "sepaApproved": sa is not None,
            "sepaBlocked": sb is not None,
            "iban": str((sa or {}).get("iban") or inv.iban or ""),
            "ibanValid": bool(sa.get("iban_valid")) if sa is not None else None,
        })

    for u in report.unbilled_orders:
        ord_d = u.get("order") or {}
        ord_id = str(ord_d.get("order_id") or "")
        days_unb = int(u.get("days_since_delivery") or 0)
        amt = float(ord_d.get("amount_gross") or 0.0)
        entries.append({
            "id": f"ordine_non_fatturato:{ord_id}",
            "docId": ord_id,
            "kind": "ordine_non_fatturato",
            "direction": "attiva",
            "kindLabel": "Ordine da Fatturare",
            "counterparty": str(ord_d.get("counterparty_name") or ""),
            "docType": "Ordine",
            "issueDate": ord_d.get("order_date"),
            "dueDate": ord_d.get("delivery_date"),
            "amountGross": amt,
            "paidAmount": 0.0,
            "residualAmount": amt,
            "moraAmount": 0.0,
            "totalDue": amt,
            "daysOverdue": days_unb,
            "declaredStatus": DECLARED_STATUS_LABELS.get(str(ord_d.get("status") or ""), "Consegnato"),
            "statusKey": "ORDINE_NON_FATTURATO",
            "computedStatus": "ORDINE_NON_FATTURATO",
            "statusLabel": COMPUTED_STATUS_LABELS["ORDINE_NON_FATTURATO"],
            "category": "verify",
            "filterTags": ["da_verificare"],
            "actionLabel": "Emettere fattura subito",
            "escalationAction": "Emettere fattura subito",
            "reason": f"Consegnato da {days_unb} giorni senza alcuna fattura collegata.",
            "orderRef": ord_id,
            "matchedPayments": [],
            "canWriteback": False,
            "writebackTargetStatus": None,
            "writebackStatus": None,
            "writebackDocIds": [],
            "sourcePath": primary_excel,
            "gsheetId": gsheet_id,
            "splitLeft": None,
            "splitRight": None,
            "sepaApproved": False,
            "sepaBlocked": False,
            "iban": "",
            "ibanValid": None,
        })

    for blk in report.blocked_new_orders:
        ord_d = blk.get("order") or {}
        ord_id = str(ord_d.get("order_id") or "")
        amt = float(ord_d.get("amount_gross") or 0.0)
        ov_docs = ", ".join(blk.get("overdue_docs") or [])
        max_days = int(blk.get("max_days_overdue") or 0)
        entries.append({
            "id": f"ordine_bloccato:{ord_id}",
            "docId": ord_id,
            "kind": "ordine_bloccato",
            "direction": "attiva",
            "kindLabel": "Ordine Bloccato",
            "counterparty": str(ord_d.get("counterparty_name") or ""),
            "docType": "Ordine",
            "issueDate": ord_d.get("order_date"),
            "dueDate": ord_d.get("delivery_date"),
            "amountGross": amt,
            "paidAmount": 0.0,
            "residualAmount": amt,
            "moraAmount": 0.0,
            "totalDue": amt,
            "daysOverdue": max_days,
            "declaredStatus": DECLARED_STATUS_LABELS.get(str(ord_d.get("status") or ""), "Aperto"),
            "statusKey": "ORDINE_BLOCCATO",
            "computedStatus": "ORDINE_BLOCCATO",
            "statusLabel": COMPUTED_STATUS_LABELS["ORDINE_BLOCCATO"],
            "category": "verify",
            "filterTags": ["da_verificare"],
            "actionLabel": "Sospendi evasione e richiedi saldo",
            "escalationAction": "Sospendi evasione e richiedi saldo",
            "reason": f"Cliente con insoluto grave scaduto da {max_days} giorni ({ov_docs}).",
            "orderRef": ord_id,
            "matchedPayments": [],
            "canWriteback": False,
            "writebackTargetStatus": None,
            "writebackStatus": None,
            "writebackDocIds": [],
            "sourcePath": primary_excel,
            "gsheetId": gsheet_id,
            "splitLeft": None,
            "splitRight": None,
            "sepaApproved": False,
            "sepaBlocked": False,
            "iban": "",
            "ibanValid": None,
        })

    # 5. SEPA Approved & Blocked
    sepa_approved_out = [
        {
            "docId": str(s.get("doc_id") or ""),
            "supplier": str(s.get("supplier") or ""),
            "counterparty": str(s.get("supplier") or ""),
            "dueDate": s.get("due_date"),
            "amount": float(s.get("amount") or 0.0),
            "iban": str(s.get("iban") or ""),
            "ibanValid": bool(s.get("iban_valid", False)),
            "ibanError": _clean_zero_tech(s.get("iban_error")) if s.get("iban_error") else None,
        }
        for s in report.sepa_approved
    ]

    sepa_blocked_out = [
        {
            "docId": str(b.get("doc_id") or ""),
            "supplier": str(b.get("supplier") or ""),
            "counterparty": str(b.get("supplier") or ""),
            "orderRef": str(b.get("order_ref") or ""),
            "invoicedAmount": float(b.get("invoiced_amount") or 0.0),
            "amount": float(b.get("invoiced_amount") or 0.0),
            "orderedAmount": float(b["ordered_amount"]) if b.get("ordered_amount") is not None else None,
            "discrepancy": float(b.get("discrepancy") or 0.0),
            "reason": _clean_zero_tech(b.get("reason")),
            "sourcePath": _existing_file_or_none(b.get("source_ref")) or primary_excel,
        }
        for b in report.sepa_blocked
    ]

    whatsapp_boxes = _build_whatsapp_boxes(report, dataset)
    ready_outputs = _inspect_ready_outputs_readonly(sources_path.parent, report.profile_name)

    counts = {
        "anomalies": len(anomalies),
        "entries": len(entries),
        "falseOverdue": sum(1 for e in entries if e["category"] == "false_overdue"),
        "overdue": sum(1 for e in entries if e["category"] == "overdue"),
        "suppliers": sum(1 for e in entries if e["category"] == "suppliers"),
        "reconciled": sum(1 for e in entries if e["category"] == "reconciled"),
        "verify": sum(1 for e in entries if e["category"] == "verify"),
    }

    scenario_obj = {
        "id": chosen_scenario["id"],
        "source": chosen_scenario["id"],
        "label": chosen_scenario["label"],
        "phase": phase,
        "isDemoSandbox": bool(chosen_scenario["isDemoSandbox"]),
        "profileName": report.profile_name,
        "referenceDate": report.reference_date.isoformat(),
        "companyName": report.company.name,
        "writebackBackend": wb_backend,
        "writebackTarget": wb_target_label,
    }

    if mode == "inline_card":
        return {
            "ok": True,
            "viewMode": "inline_card",
            "scenario": scenario_obj,
            "kpis": kpis,
            "topAnomalies": anomalies[:5],
            "readyOutputs": ready_outputs,
            "quickLinks": quick_links,
            "counts": counts,
        }

    available_scenarios = [
        {"id": s["id"], "label": s["label"], "kind": s["kind"]}
        for s in scenarios
    ]
    out: Dict[str, Any] = {
        "ok": True,
        "viewMode": "reconciliation",
        "tab": tab or "anomalies",
        "filter": filter_val or "all",
        "selected_id": selected_id or None,
        "scenario": scenario_obj,
        "availableScenarios": available_scenarios,
        "kpis": kpis,
        "cashflow": cashflow_out,
        "anomalies": anomalies,
        "entries": entries,
        "sepaApproved": sepa_approved_out,
        "sepaBlocked": sepa_blocked_out,
        "whatsappBoxes": whatsapp_boxes,
        "readyOutputs": ready_outputs,
        "quickLinks": quick_links,
        "counts": counts,
    }
    return out


# ------------------------------------------------------------------------------
# Azioni Bridge
# ------------------------------------------------------------------------------
def action_load(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    chosen, sources_path, phase, scenarios = resolve_scenario(
        args.get("source"), args.get("phase"), user_root
    )
    dataset, report = _run_engine_in_memory(sources_path, phase, args.get("date"))
    mode = str(args.get("mode") or "full").strip().lower()
    return _build_load_response(
        chosen_scenario=chosen,
        sources_path=sources_path,
        phase=phase,
        scenarios=scenarios,
        dataset=dataset,
        report=report,
        mode=mode,
        tab=str(args.get("tab") or "").strip() or None,
        filter_val=str(args.get("filter") or "").strip() or None,
        selected_id=str(args.get("selected_id") or "").strip() or None,
    )


def action_generate_drafts(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    _, sources_path, phase, _ = resolve_scenario(
        args.get("source"), args.get("phase"), user_root
    )
    dataset, report = _run_engine_in_memory(sources_path, phase, args.get("date"))
    out_dir = (sources_path.parent / f"Output_{dataset.profile_name}").resolve()
    outputs = generate_outputs(report, dataset, out_dir=out_dir, sync_todo=False)

    drafts = [_format_draft_item(d) for d in (outputs.get("drafts") or [])]
    whatsapp_boxes = outputs.get("whatsapp_boxes") or []
    msg = (
        f"Predisposte {len(drafts)} bozze email e PEC pronte per la revisione (nessun invio effettuato)."
        if drafts
        else "Nessuna bozza di sollecito o contestazione necessaria per questo scenario."
    )
    return {
        "ok": True,
        "message": msg,
        "drafts": drafts,
        "whatsappBoxes": whatsapp_boxes,
        "outDir": str(out_dir),
    }


def action_generate_sepa(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    _, sources_path, phase, _ = resolve_scenario(
        args.get("source"), args.get("phase"), user_root
    )
    dataset, report = _run_engine_in_memory(sources_path, phase, args.get("date"))
    out_dir = (sources_path.parent / f"Output_{dataset.profile_name}").resolve()
    outputs = generate_outputs(report, dataset, out_dir=out_dir, sync_todo=False)

    sepa_obj = _format_sepa_item(outputs.get("sepa"))
    if sepa_obj:
        msg = (
            f"Distinta bonifici SEPA generata con {sepa_obj['nbTxs']} pagamenti approvati "
            f"per un totale di {fmt_eur(parse_decimal(sepa_obj['ctrlSum']))}."
        )
    else:
        msg = "Nessun pagamento fornitore idoneo per generare la distinta SEPA."
    return {
        "ok": True,
        "message": msg,
        "sepa": sepa_obj,
        "outDir": str(out_dir),
    }


def _collect_doc_ids(args: Dict[str, Any]) -> List[str]:
    collected: List[str] = []
    seen: set = set()
    raw_list = args.get("doc_ids")
    if isinstance(raw_list, list):
        for item in raw_list:
            s = str(item or "").strip()
            if s and s.lower() not in seen:
                collected.append(s)
                seen.add(s.lower())
    single = str(args.get("doc_id") or "").strip()
    if single and single.lower() not in seen:
        collected.append(single)
        seen.add(single.lower())
    return collected


def action_writeback(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    # GUARDRAIL BLOCCANTE PYTHON
    if args.get("confirmed") is not True or args.get("user_confirmed_dialog") is not True:
        return {
            "ok": False,
            "blocked": True,
            "error": "Aggiornamento bloccato: è richiesta la conferma esplicita dell'utente nella finestra di dialogo.",
        }

    doc_ids = _collect_doc_ids(args)
    if not doc_ids:
        return {
            "ok": False,
            "blocked": True,
            "error": "Aggiornamento bloccato: nessun documento selezionato.",
        }

    confirm_target = str(args.get("confirm_target") or "").strip()
    if len(confirm_target) < 2:
        return {
            "ok": False,
            "blocked": True,
            "error": "Aggiornamento bloccato: indicazione del target di conferma mancante.",
        }

    _, sources_path, phase, _ = resolve_scenario(
        args.get("source"), args.get("phase"), user_root
    )
    wb_backend = _detect_writeback_backend(sources_path)
    valid_target_labels = {
        "prospetto contabile",
        "registro excel locale",
        "registro excel",
        "foglio google sheets online",
        "google sheets",
        "excel",
        wb_backend.lower(),
    }
    confirm_low = confirm_target.lower()
    matches_docs = all(did.lower() in confirm_low for did in doc_ids)
    matches_backend_label = confirm_low in valid_target_labels or any(
        lbl in confirm_low for lbl in ("registro", "prospetto", "excel", "foglio", "sheets")
    )
    if not (matches_docs or matches_backend_label):
        return {
            "ok": False,
            "blocked": True,
            "error": "Aggiornamento bloccato: la conferma indicata non corrisponde ai documenti o al prospetto selezionato.",
        }
    new_status = str(args.get("new_status") or "Pagata").strip() or "Pagata"
    cli_path = ENGINE_ROOT / "tools" / "reconciliation" / "reconcile_cli.py"

    updated: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    for did in doc_ids:
        cmd = [
            str(cli_path),
            "apply-match",
            "--sources",
            str(sources_path),
            "--doc-id",
            did,
            "--new-status",
            new_status,
            "--json",
        ]
        if phase is not None:
            cmd.extend(["--phase", str(phase)])

        code, res, stderr = _run_python_subprocess(cmd, timeout=TIMEOUT_WRITEBACK_SEC)
        if code == 0 and isinstance(res, dict) and res.get("ok"):
            updated.append({
                "docId": str(res.get("doc_id") or did),
                "oldValue": str(res.get("old_value") or ""),
                "newValue": str(res.get("new_value") or new_status),
                "backend": str(res.get("backend") or ""),
            })
        else:
            raw_err = (res.get("error") if isinstance(res, dict) else None) or stderr or "Impossibile aggiornare il documento."
            errors.append({
                "docId": did,
                "error": _clean_zero_tech(raw_err) or "Errore durante l'aggiornamento del registro.",
            })

    if errors and not updated:
        return {
            "ok": False,
            "updated": [],
            "errors": errors,
            "error": errors[0]["error"],
        }

    docs_str = ", ".join(u["docId"] for u in updated)
    msg = f"Registro aggiornato: {docs_str} segnata come '{new_status}'." if len(updated) == 1 else (
        f"Registro aggiornato: {len(updated)} documenti ({docs_str}) segnati come '{new_status}'."
    )
    if errors:
        msg += f" ({len(errors)} documenti non aggiornati.)"

    return {
        "ok": len(errors) == 0,
        "updated": updated,
        "errors": errors,
        "newStatus": new_status,
        "message": msg,
    }


def action_reset_demo(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    # GUARDRAIL BLOCCANTE PYTHON
    if args.get("confirmed") is not True or args.get("user_confirmed_dialog") is not True:
        return {
            "ok": False,
            "blocked": True,
            "error": "Ripristino bloccato: è richiesta la conferma esplicita dell'utente nella finestra di dialogo.",
        }

    phrase = str(args.get("confirm_phrase") or "").strip().upper()
    if phrase != "RIPRISTINA DEMO":
        return {
            "ok": False,
            "blocked": True,
            "error": "Ripristino bloccato: la frase di conferma richiesta non corrisponde.",
        }

    chosen, sources_path, _, _ = resolve_scenario(args.get("source"), None, user_root)
    reset_script = sources_path.parent / "reset_demo.py"
    if not chosen.get("isDemoSandbox") or not reset_script.is_file():
        return {
            "ok": False,
            "blocked": True,
            "error": "Ripristino non consentito: lo scenario selezionato non è un ambiente dimostrativo ripristinabile.",
        }

    cmd = [str(reset_script), "--json"]
    if args.get("skip_gsheet") is True:
        cmd.append("--skip-gsheet")

    code, res, stderr = _run_python_subprocess(cmd, timeout=TIMEOUT_RESET_DEMO_SEC)
    if code != 0 or not isinstance(res, dict) or not res.get("ok"):
        raw_err = (res.get("error") if isinstance(res, dict) else None) or stderr or "Impossibile ripristinare i dati dimostrativi."
        return {
            "ok": False,
            "error": _clean_zero_tech(raw_err) or "Errore durante il ripristino dell'ambiente dimostrativo.",
        }

    return {
        "ok": True,
        "message": "Ambiente dimostrativo ripristinato allo stato iniziale.",
        "referenceDate": res.get("reference_date"),
    }


# ------------------------------------------------------------------------------
# Entrypoint CLI
# ------------------------------------------------------------------------------
ACTIONS = {
    "load": action_load,
    "generate_drafts": action_generate_drafts,
    "generate_sepa": action_generate_sepa,
    "writeback": action_writeback,
    "reset_demo": action_reset_demo,
}


def main(argv: Optional[List[str]] = None) -> int:
    cli_args = list(sys.argv[1:] if argv is None else argv)
    if not cli_args:
        print(json.dumps({"ok": False, "error": "Azione mancante."}, ensure_ascii=False))
        return 1

    action_name = cli_args[0].strip()
    if action_name not in ACTIONS:
        print(json.dumps({"ok": False, "error": f"Azione non supportata: {action_name}"}, ensure_ascii=False))
        return 1

    raw_payload = ""
    use_stdin = False
    rest = cli_args[1:]
    idx = 0
    while idx < len(rest):
        tok = rest[idx]
        if tok == "--stdin":
            use_stdin = True
        elif tok == "--args-json" and idx + 1 < len(rest):
            raw_payload = rest[idx + 1].strip()
            idx += 1
        elif tok.startswith("--args-json="):
            raw_payload = tok.split("=", 1)[1].strip()
        elif not raw_payload and tok.strip().startswith("{"):
            raw_payload = tok.strip()
        idx += 1

    if use_stdin and not raw_payload:
        try:
            raw_payload = sys.stdin.read().strip()
        except Exception:
            raw_payload = ""

    payload: Dict[str, Any] = {}
    if raw_payload:
        try:
            parsed = json.loads(raw_payload)
            if isinstance(parsed, dict):
                payload = parsed
        except Exception:
            print(json.dumps({"ok": False, "error": "Parametri di ingresso non validi."}, ensure_ascii=False))
            return 1

    try:
        user_root = workspace_paths.get_user_root(engine_root=ENGINE_ROOT)
        result = ACTIONS[action_name](payload, user_root)
    except Exception as exc:
        print(f"[reconciliation_bridge] Errore in {action_name}: {exc}", file=sys.stderr)
        result = {"ok": False, "error": _clean_zero_tech(str(exc)) or "Errore interno durante l'operazione."}

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
