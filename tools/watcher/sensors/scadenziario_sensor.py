#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/sensors/scadenziario_sensor.py
--------------------------------------------
Sensore deterministico (0 token a riposo) per il controllo scadenziario,
ordini, pagamenti e riconciliazione multi-sorgente dentro backoffice_watcher.py.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .base import BaseSensor, RawSignal

WATCHER_DIR = Path(__file__).resolve().parents[1]
TOOLS_DIR = WATCHER_DIR.parent
ENGINE_ROOT = TOOLS_DIR.parent
for _p in (str(WATCHER_DIR), str(ENGINE_ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _compute_sources_fingerprint(sources_path: Path, ref_date: datetime.date) -> str:
    """Calcola un fingerprint leggero (mtime+size dei file locali + data odierna)."""
    h = hashlib.sha256()
    h.update(ref_date.isoformat().encode("utf-8"))
    h.update(str(sources_path.resolve()).encode("utf-8"))
    try:
        st = sources_path.stat()
        h.update(f"{st.st_mtime_ns}:{st.st_size}".encode("utf-8"))
        cfg = json.loads(sources_path.read_text(encoding="utf-8"))
    except Exception:
        return h.hexdigest()[:16]

    from tools.reconciliation.adapters.base import resolve_path

    base_dir = sources_path.parent
    srcs = cfg.get("sources") or {}

    def _hash_entry(entry: Dict[str, Any]) -> None:
        raw_p = entry.get("path")
        if not raw_p:
            return
        p = resolve_path(str(raw_p), base_dir)
        if p.is_file():
            try:
                pst = p.stat()
                h.update(f"{p.name}:{pst.st_mtime_ns}:{pst.st_size}".encode("utf-8"))
            except OSError:
                pass
        elif p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and not child.name.endswith(".bak"):
                    try:
                        cst = child.stat()
                        h.update(f"{child.name}:{cst.st_mtime_ns}:{cst.st_size}".encode("utf-8"))
                    except OSError:
                        pass

    for v in srcs.values():
        if isinstance(v, list):
            for it in v:
                if isinstance(it, dict):
                    _hash_entry(it)
        elif isinstance(v, dict):
            _hash_entry(v)

    return h.hexdigest()[:16]


_SEVERITY_MAP = {
    "CRITICO": "critical",
    "CRITICAL": "critical",
    "BLOCCANTE": "critical",
    "ALTO": "high",
    "HIGH": "high",
    "MEDIO": "medium",
    "MEDIUM": "medium",
    "INFO": "info",
    "BASSO": "info",
    "LOW": "info",
}

_DRAFT_TYPE_LABELS = {
    "email_residuo_acconto": "Sollecito saldo residuo",
    "pec_diffida_blocco": "PEC diffida e blocco ordini",
    "pec_contestazione_fornitore": "PEC contestazione fattura",
}


def _map_severity(raw: Any) -> str:
    return _SEVERITY_MAP.get(str(raw or "").strip().upper(), "info")


def _clean_scadenziario_text(text: Any) -> str:
    """Rimuove codici trigger, flag CLI e gergo tecnico mantenendo testo chiaro per utenti PMI."""
    txt = str(text or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"\[?\bTRIG-[A-Z0-9-]+\b\]?\s*[:—–-]*\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(
        r"\(es\.\s*tramite\s+comando\s+apply-match\s+o\s+modifica\s+diretta\s+in\s*:3016\)",
        "(aggiornabile direttamente dal Registro Excel)",
        txt,
        flags=re.IGNORECASE,
    )
    txt = re.sub(r"\bin\s+Split-View\s*:3016\b", "nel confronto Banca vs Registro", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bSplit-View\s*:3016\b", "confronto Banca vs Registro", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*:3016\b", "", txt)
    txt = re.sub(r"\bpain\.001(?:\.\d+\.\d+)?\b", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\b(?:locale_excel|apply-match)\b", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", r"\3/\2/\1", txt)
    txt = re.sub(r"\bnon_pagata\b", "non pagata", txt, flags=re.IGNORECASE)
    txt = txt.replace("`", "")
    txt = re.sub(r"\s+([.,;:])", r"\1", txt)
    txt = re.sub(r"\s{2,}", " ", txt)
    return txt.strip(" -—–")


def _build_draft_label(draft: Dict[str, Any]) -> str:
    d_type = str(draft.get("type") or "").strip().lower()
    cp = str(draft.get("counterparty") or "").strip()
    doc_ref = str(draft.get("doc_ref") or "").strip()
    base = _DRAFT_TYPE_LABELS.get(d_type)
    if not base:
        stem = Path(str(draft.get("file") or "")).stem
        base = re.sub(r"^Bozza_", "", stem, flags=re.IGNORECASE).replace("_", " ").strip() or "Bozza email"
    parts = [base]
    if cp:
        parts.append(cp)
    label = " — ".join(parts)
    if doc_ref:
        label = f"{label} ({doc_ref})"
    return label


class ScadenziarioSensor(BaseSensor):
    sensor_name = "scadenziario"

    def __init__(
        self,
        user_root: Path,
        store: Any,
        cfg: Optional[Dict[str, Any]] = None,
        sources_override: Optional[Path] = None,
        rules_override: Optional[Path] = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> None:
        self.user_root = Path(user_root).resolve()
        self.store = store
        self.cfg = cfg or {}
        self.sources_override = Path(sources_override).resolve() if sources_override else None
        self.rules_override = Path(rules_override).resolve() if rules_override else None
        self.force = bool(force)
        self.dry_run = bool(dry_run)

    def poll(self) -> Dict[str, Any]:
        enabled = bool(self.cfg.get("enabled", False)) or (self.sources_override is not None)
        if not enabled:
            return {"signals": [], "diagnostics": {"enabled": False, "skipped": True}}

        raw_sources = str(self.sources_override or self.cfg.get("sources_path") or "").strip()
        if not raw_sources:
            return {"signals": [], "diagnostics": {"enabled": True, "error": "sources_path non configurato"}}

        sources_path = Path(raw_sources).expanduser()
        if not sources_path.is_absolute():
            cand_engine = (ENGINE_ROOT / sources_path).resolve()
            sources_path = cand_engine if cand_engine.exists() else (self.user_root / sources_path).resolve()
        if not sources_path.is_file():
            return {
                "signals": [],
                "diagnostics": {"enabled": True, "error": f"File sorgenti non trovato: {sources_path}"},
            }

        raw_rules = str(self.rules_override or self.cfg.get("rules_path") or "").strip()
        rules_path: Optional[Path] = None
        if raw_rules:
            rp = Path(raw_rules).expanduser()
            rules_path = rp.resolve() if rp.is_absolute() else (ENGINE_ROOT / rp).resolve()
        elif (sources_path.parent / "rules.json").is_file():
            rules_path = sources_path.parent / "rules.json"

        ref_date = datetime.date.today()
        fingerprint = _compute_sources_fingerprint(sources_path, ref_date)

        try:
            src_cfg = json.loads(sources_path.read_text(encoding="utf-8"))
            profile_name = str(src_cfg.get("profile_name") or sources_path.stem)
        except Exception:
            profile_name = sources_path.stem

        cursor = self.store.get_cursor("scadenziario", profile_name)
        if not self.force and cursor is not None and str(cursor[0]) == fingerprint:
            return {
                "signals": [],
                "diagnostics": {
                    "enabled": True,
                    "profile": profile_name,
                    "unchanged": True,
                    "fingerprint": fingerprint,
                },
            }

        from tools.reconciliation.adapters.loader import load_dataset_from_config
        from tools.reconciliation.matcher import load_rules, reconcile_dataset
        from tools.reconciliation.outputs import generate_outputs

        dataset = load_dataset_from_config(sources_path)
        rules = load_rules(rules_path)
        report = reconcile_dataset(dataset, rules=rules, reference_date=ref_date)

        out_dir_raw = str(self.cfg.get("out_dir") or "").strip()
        out_dir = Path(out_dir_raw).resolve() if out_dir_raw else (sources_path.parent / f"Output_{dataset.profile_name}")
        outputs = generate_outputs(report, dataset, out_dir=out_dir, sync_todo=bool(self.cfg.get("sync_todo", False)))

        if not self.dry_run:
            self.store.set_cursor("scadenziario", profile_name, fingerprint, int(time.time()))

        signals: List[RawSignal] = []
        if report.triggers:
            crit_count = sum(1 for t in report.triggers if t.severity in ("CRITICO", "ALTO"))
            anomalies: List[Dict[str, Any]] = []
            raw_triggers_list: List[Dict[str, Any]] = []
            for t in report.triggers:
                amt_val: Optional[float] = None
                if t.amount is not None:
                    try:
                        amt_val = float(t.amount)
                    except (TypeError, ValueError):
                        amt_val = None
                anomalies.append(
                    {
                        "trigger_id": str(t.trigger_id or "").strip().upper(),
                        "severity": _map_severity(t.severity),
                        "counterparty": str(t.counterparty or "").strip(),
                        "title": _clean_scadenziario_text(t.title),
                        "detail": _clean_scadenziario_text(t.summary),
                        "amount": amt_val,
                        "reference": str(t.doc_ref or "").strip(),
                        "recommended_action": _clean_scadenziario_text(t.action_required),
                    }
                )
                raw_triggers_list.append(
                    {
                        "trigger_id": str(t.trigger_id or "").strip().upper(),
                        "counterparty": str(t.counterparty or "").strip(),
                        "doc_ref": str(t.doc_ref or "").strip(),
                        "details": t.details if isinstance(t.details, dict) else {},
                    }
                )

            drafts_clean: List[Dict[str, str]] = []
            for d in outputs.get("drafts") or []:
                if not isinstance(d, dict):
                    continue
                fpath = str(d.get("file") or "").strip()
                drafts_clean.append(
                    {
                        "type": str(d.get("type") or "").strip().lower(),
                        "counterparty": str(d.get("counterparty") or "").strip(),
                        "doc_ref": str(d.get("doc_ref") or "").strip(),
                        "label": _build_draft_label(d),
                        "filename": Path(fpath).name if fpath else "",
                        "path": fpath,
                        "url_3016": str(d.get("url_3016") or "").strip(),
                    }
                )

            import live_bridge  # type: ignore

            report_md_str = str(outputs.get("report_md") or "").strip()
            anomalies = live_bridge.enrich_scadenziario_anomalies(
                anomalies,
                drafts=drafts_clean,
                links_3016=outputs.get("links_3016") or {},
                sepa=outputs.get("sepa"),
                source_metadata=report.source_metadata if isinstance(report.source_metadata, dict) else {},
                report_md_path=Path(report_md_str) if report_md_str else None,
                raw_triggers=raw_triggers_list,
                archive_base_url="http://127.0.0.1:3016/",
            )

            bullet_lines = [
                f"• {a['counterparty']} — {a['title']}" if a["counterparty"] else f"• {a['title']}"
                for a in anomalies
            ]
            clean_snippet = "\n".join(bullet_lines)

            title = (
                f"Scadenziario {report.company.name}: {len(report.triggers)} anomalie "
                f"({crit_count} prioritarie)"
            )
            primary_source_path = (
                report.source_metadata.get("primary_excel")
                or outputs.get("report_md")
                or str(sources_path)
            )
            ext_id = (
                f"scadenziario:{profile_name}:{fingerprint}:{int(time.time())}"
                if self.force
                else f"scadenziario:{profile_name}:{fingerprint}"
            )
            signals.append(
                RawSignal(
                    source="scadenziario",
                    account=profile_name,
                    external_id=ext_id,
                    title=title,
                    sender=report.company.name,
                    sender_name=report.company.name,
                    subject=title,
                    body_snippet=clean_snippet,
                    source_path=str(primary_source_path),
                    metadata={
                        "profile_name": profile_name,
                        "fingerprint": fingerprint,
                        "stats": report.stats,
                        "trigger_ids": [t.trigger_id for t in report.triggers],
                        "anomalies": anomalies,
                        "drafts": drafts_clean,
                        "links_3016": outputs.get("links_3016") or {},
                        "sepa": outputs.get("sepa"),
                        "report_md": outputs.get("report_md"),
                        "source_metadata": report.source_metadata if isinstance(report.source_metadata, dict) else {},
                        "drafts_count": len(drafts_clean),
                    },
                )
            )

        return {
            "signals": signals,
            "diagnostics": {
                "enabled": True,
                "profile": profile_name,
                "fingerprint": fingerprint,
                "triggers_found": len(report.triggers),
                "signals_emitted": len(signals),
                "out_dir": str(out_dir),
            },
        }
