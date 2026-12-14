#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/studio_agenda/importers.py
--------------------------------
Parser tollerante e data-driven per importare dati da portali sanitari / MioDottore
(CSV, XLSX, ICS, JSON, ZIP con allegati) in bundle canonici pronti per `db.upsert_sync_bundle`.

Supporta override utente in `<USER_ROOT>/config/studio_agenda_adapters/<adapter>.json`
(`csv_column_aliases`, `json_capture_rules`, `default_duration_min`) senza mai modificare `<ENGINE_ROOT>`.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import mimetypes
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


ATTACHMENT_EXTENSIONS = {".pdf", ".docx", ".doc", ".jpg", ".jpeg", ".png", ".tiff", ".tif"}

# Alias predefiniti (italiano + inglese, inclusi header tipici MioDottore/Docplanner)
DEFAULT_COLUMN_ALIASES: Dict[str, Dict[str, List[str]]] = {
    "patients": {
        "external_id": ["id", "patient_id", "id_paziente", "codice_paziente", "md_id"],
        "first_name": ["nome", "first_name", "name", "firstname"],
        "last_name": ["cognome", "last_name", "surname", "lastname"],
        "full_name": ["paziente", "nome_completo", "nominativo", "full_name", "patient_name", "patient"],
        "fiscal_code": ["codice_fiscale", "cf", "fiscal_code", "tax_code", "cod_fiscale"],
        "birth_date": ["data_di_nascita", "data_nascita", "birth_date", "dob", "nato_il"],
        "phone": ["telefono", "cellulare", "mobile", "phone", "tel", "numero_telefono", "recapito"],
        "phone_alt": ["telefono_2", "telefono_secondario", "phone_alt", "altro_telefono"],
        "email": ["email", "e_mail", "mail", "posta_elettronica"],
        "address": ["indirizzo", "address", "residenza", "via"],
        "notes": ["note", "note_paziente", "notes", "annotazioni"],
        "consent_privacy": ["consenso_privacy", "privacy", "gdpr", "consent_privacy"],
    },
    "appointments": {
        "external_id": ["id", "appointment_id", "booking_id", "visit_id", "id_appuntamento", "uid"],
        "patient_external_id": ["patient_id", "id_paziente"],
        "patient_name": ["paziente", "nome_paziente", "patient_name", "patient", "nominativo"],
        "patient_phone": ["telefono", "cellulare", "phone", "patient_phone", "telefono_paziente"],
        "patient_email": ["email", "patient_email", "email_paziente"],
        "patient_fiscal_code": ["codice_fiscale", "cf", "fiscal_code"],
        "start_at": ["start_at", "data_ora", "data_ora_inizio", "inizio", "start", "start_time", "datetime"],
        "date_only": ["data", "data_visita", "data_appuntamento", "date", "giorno"],
        "time_only": ["ora", "ora_inizio", "orario", "time", "start_hour"],
        "end_at": ["end_at", "data_ora_fine", "fine", "end", "end_time"],
        "end_time_only": ["ora_fine", "end_hour"],
        "duration_min": ["durata", "durata_min", "duration", "duration_min", "minuti"],
        "service_type": ["prestazione", "servizio", "tipo_visita", "visita", "service", "service_type", "motivo"],
        "location": ["sede", "ambulatorio", "studio", "location", "indirizzo_studio"],
        "status": ["stato", "status", "esito"],
        "logistics_notes": ["note", "note_appuntamento", "note_logistiche", "logistics_notes", "commento"],
    },
    "clinical_records": {
        "external_id": ["id", "episode_id", "record_id", "id_episodio"],
        "patient_external_id": ["patient_id", "id_paziente"],
        "patient_name": ["paziente", "patient_name", "nominativo"],
        "patient_fiscal_code": ["codice_fiscale", "cf", "fiscal_code"],
        "record_date": ["data", "data_episodio", "record_date", "date", "created_at"],
        "category": ["categoria", "tipo", "category", "type"],
        "title": ["titolo", "oggetto", "title", "subject"],
        "content": ["contenuto", "testo", "diario", "anamnesi", "diagnosi", "prescrizione", "content", "text", "body"],
    },
    "billing_records": {
        "external_id": ["id", "invoice_id", "billing_id", "id_fattura"],
        "patient_external_id": ["patient_id", "id_paziente"],
        "patient_name": ["paziente", "cliente", "patient_name", "nominativo"],
        "patient_fiscal_code": ["codice_fiscale", "cf", "fiscal_code"],
        "doc_number": ["numero", "numero_fattura", "n_fattura", "doc_number", "invoice_number"],
        "doc_date": ["data", "data_fattura", "doc_date", "invoice_date"],
        "description": ["descrizione", "prestazione", "causale", "description"],
        "amount": ["importo", "totale", "amount", "total"],
        "paid_amount": ["pagato", "incassato", "paid_amount", "paid"],
        "status": ["stato", "stato_pagamento", "status"],
    },
}


def _norm_header(name: str) -> str:
    s = str(name or "").strip().lower()
    s = re.sub(r"[\s\-/.]+", "_", s)
    s = re.sub(r"[^a-z0-9_àèéìòù]", "", s)
    return s.strip("_")


def _merge_aliases(user_aliases: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, List[str]]]:
    merged: Dict[str, Dict[str, List[str]]] = {
        ent: {field: list(vals) for field, vals in fdict.items()}
        for ent, fdict in DEFAULT_COLUMN_ALIASES.items()
    }
    if not isinstance(user_aliases, dict):
        return merged
    for ent, fdict in user_aliases.items():
        if not isinstance(fdict, dict):
            continue
        ent_bucket = merged.setdefault(ent, {})
        for field, vals in fdict.items():
            extra = [vals] if isinstance(vals, str) else (list(vals) if isinstance(vals, list) else [])
            existing = ent_bucket.setdefault(field, [])
            # User aliases have priority at the front
            ent_bucket[field] = [_norm_header(v) for v in extra if str(v).strip()] + existing
    return merged


def _build_field_lookup(field_aliases: Dict[str, List[str]]) -> Dict[str, str]:
    lookup: Dict[str, str] = {}
    for canonical, aliases in field_aliases.items():
        lookup[_norm_header(canonical)] = canonical
        for a in aliases:
            na = _norm_header(a)
            if na and na not in lookup:
                lookup[na] = canonical
    return lookup


def _parse_date_or_datetime(raw: Any, time_raw: Any = "") -> str:
    s = str(raw or "").strip()
    t = str(time_raw or "").strip()
    if not s:
        return ""
    if t and "T" not in s and " " not in s:
        s = f"{s} {t}"
    s_clean = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s_clean)
        return dt.strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
        pass

    fmts = (
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
        "%Y%m%dT%H%M%S",
        "%Y%m%d",
    )
    for fmt in fmts:
        try:
            dt = datetime.strptime(s, fmt)
            if "%H" in fmt:
                return dt.strftime("%Y-%m-%dT%H:%M:%S")
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def _normalize_status(val: Any) -> str:
    s = str(val or "").strip().lower()
    if not s:
        return "booked"
    if any(k in s for k in ("cancel", "annull", "disdett", "eliminat")):
        return "cancelled"
    if any(k in s for k in ("no_show", "noshow", "assent", "non presentat")):
        return "no_show"
    if any(k in s for k in ("complet", "eseguit", "svolt", "chius", "done")):
        return "completed"
    if any(k in s for k in ("conferm", "confirm")):
        return "confirmed"
    return "booked"


def _detect_entity_from_headers(headers: Sequence[str], aliases: Dict[str, Dict[str, List[str]]]) -> str:
    norm_h = {_norm_header(h) for h in headers if str(h or "").strip()}
    appt_markers = {"start_at", "data_ora", "data_visita", "data_appuntamento", "ora_inizio", "prestazione", "tipo_visita", "durata"}
    clin_markers = {"anamnesi", "diagnosi", "diario", "prescrizione", "id_episodio", "episode_id", "content", "contenuto"}
    bill_markers = {"numero_fattura", "n_fattura", "doc_number", "invoice_number", "importo", "amount", "paid_amount", "incassato"}
    if norm_h & clin_markers:
        return "clinical_records"
    if norm_h & bill_markers:
        return "billing_records"
    if norm_h & appt_markers:
        return "appointments"
    # Score by alias matches
    scores = {}
    for ent, fdict in aliases.items():
        lk = _build_field_lookup(fdict)
        scores[ent] = sum(1 for h in norm_h if h in lk)
    best = max(scores, key=lambda k: scores[k]) if scores else "patients"
    return best if scores.get(best, 0) > 0 else "patients"


def _map_row(
    row: Dict[str, Any],
    entity: str,
    aliases: Dict[str, Dict[str, List[str]]],
    default_duration_min: int = 30,
) -> Optional[Dict[str, Any]]:
    lookup = _build_field_lookup(aliases.get(entity, {}))
    mapped: Dict[str, Any] = {}
    for k, v in row.items():
        if v is None:
            continue
        nk = _norm_header(k)
        canonical = lookup.get(nk)
        if canonical and canonical not in mapped and str(v).strip() != "":
            mapped[canonical] = str(v).strip() if not isinstance(v, (int, float, bool)) else v

    if not mapped:
        return None
    mapped["raw_json"] = row

    if entity == "appointments":
        start_at = _parse_date_or_datetime(mapped.get("start_at") or mapped.get("date_only"), mapped.get("time_only", ""))
        if not start_at:
            return None
        mapped["start_at"] = start_at
        end_at = _parse_date_or_datetime(mapped.get("end_at") or (mapped.get("date_only") if mapped.get("end_time_only") else ""), mapped.get("end_time_only", ""))
        dur = int(float(str(mapped.get("duration_min") or default_duration_min).replace(",", "."))) if str(mapped.get("duration_min") or "").strip() else default_duration_min
        if not end_at and "T" in start_at:
            try:
                dt_s = datetime.fromisoformat(start_at)
                end_at = (dt_s + timedelta(minutes=dur)).strftime("%Y-%m-%dT%H:%M:%S")
            except ValueError:
                pass
        mapped["end_at"] = end_at
        mapped["duration_min"] = dur
        mapped["status"] = _normalize_status(mapped.get("status"))
        mapped.pop("date_only", None)
        mapped.pop("time_only", None)
        mapped.pop("end_time_only", None)
    elif entity == "patients":
        if not any(mapped.get(k) for k in ("full_name", "first_name", "last_name", "fiscal_code", "email", "phone")):
            return None
        if mapped.get("birth_date"):
            mapped["birth_date"] = _parse_date_or_datetime(mapped["birth_date"])[:10]
    elif entity == "clinical_records":
        if not any(mapped.get(k) for k in ("title", "content")):
            return None
        if mapped.get("record_date"):
            mapped["record_date"] = _parse_date_or_datetime(mapped["record_date"])[:10]
    elif entity == "billing_records":
        if not any(mapped.get(k) for k in ("doc_number", "description", "amount")):
            return None
        if mapped.get("doc_date"):
            mapped["doc_date"] = _parse_date_or_datetime(mapped["doc_date"])[:10]
    return mapped


def _read_csv_rows(file_path: Path) -> Tuple[List[str], List[Dict[str, Any]]]:
    raw_bytes = file_path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")

    sample = text[:4096]
    delimiter = ";"
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
        delimiter = dialect.delimiter
    except csv.Error:
        if sample.count(",") > sample.count(";"):
            delimiter = ","
        elif sample.count("\t") > sample.count(";"):
            delimiter = "\t"

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = list(reader.fieldnames or [])
    rows = [dict(r) for r in reader if any(str(v or "").strip() for v in r.values())]
    return headers, rows


def _read_xlsx_rows(file_path: Path) -> List[Tuple[str, List[str], List[Dict[str, Any]]]]:
    try:
        import openpyxl  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Per importare file .xlsx serve `openpyxl` (non installato). Converti il file in .csv oppure installa openpyxl."
        ) from exc

    wb = openpyxl.load_workbook(str(file_path), read_only=True, data_only=True)
    sheets: List[Tuple[str, List[str], List[Dict[str, Any]]]] = []
    try:
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            header_row = next(it, None)
            if not header_row:
                continue
            headers = [str(c).strip() if c is not None else "" for c in header_row]
            rows: List[Dict[str, Any]] = []
            for vals in it:
                if not any(v is not None and str(v).strip() != "" for v in vals):
                    continue
                row_dict = {headers[i]: vals[i] for i in range(min(len(headers), len(vals))) if headers[i]}
                rows.append(row_dict)
            sheets.append((ws.title, headers, rows))
    finally:
        wb.close()
    return sheets


def _parse_ics_file(file_path: Path, default_duration_min: int = 30) -> List[Dict[str, Any]]:
    raw = file_path.read_text(encoding="utf-8-sig", errors="replace")
    # Unfold folded iCalendar lines (CRLF/LF followed by space or tab)
    unfolded = re.sub(r"\r?\n[ \t]", "", raw)
    lines = unfolded.splitlines()
    events: List[Dict[str, Any]] = []
    in_event = False
    cur: Dict[str, str] = {}

    for line in lines:
        s = line.strip()
        if s == "BEGIN:VEVENT":
            in_event = True
            cur = {}
            continue
        if s == "END:VEVENT":
            in_event = False
            start_at = _parse_date_or_datetime(cur.get("DTSTART", ""))
            if start_at:
                end_at = _parse_date_or_datetime(cur.get("DTEND", ""))
                summary = cur.get("SUMMARY", "").replace("\\,", ",").replace("\\n", " ").strip()
                patient_name = summary
                service_type = ""
                for sep in (" — ", " - ", " | "):
                    if sep in summary:
                        parts = summary.split(sep, 1)
                        patient_name, service_type = parts[0].strip(), parts[1].strip()
                        break
                events.append(
                    {
                        "external_id": cur.get("UID", ""),
                        "patient_name": patient_name,
                        "service_type": service_type or "Visita",
                        "start_at": start_at,
                        "end_at": end_at,
                        "duration_min": default_duration_min,
                        "location": cur.get("LOCATION", "").replace("\\,", ",").strip(),
                        "logistics_notes": cur.get("DESCRIPTION", "").replace("\\n", "\n").strip(),
                        "status": _normalize_status(cur.get("STATUS", "booked")),
                        "raw_json": dict(cur),
                    }
                )
            continue
        if in_event and ":" in line:
            k_part, val = line.split(":", 1)
            key = k_part.split(";", 1)[0].strip().upper()
            cur[key] = val.strip()
    return events


def _dig_path(obj: Any, dot_path: str) -> Any:
    if not dot_path:
        return obj
    cur = obj
    for part in dot_path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def extract_from_json_payloads(
    payloads: Sequence[Dict[str, Any]],
    capture_rules: Optional[List[Dict[str, Any]]] = None,
    aliases: Optional[Dict[str, Dict[str, List[str]]]] = None,
    default_duration_min: int = 30,
) -> Dict[str, List[Dict[str, Any]]]:
    """Estrae entità canoniche da payload JSON catturati via CDP o esportati, usando regole configurabili + euristiche."""
    merged_aliases = _merge_aliases(aliases)
    bundle: Dict[str, List[Dict[str, Any]]] = {
        "patients": [],
        "appointments": [],
        "clinical_records": [],
        "attachments": [],
        "billing_records": [],
    }
    rules = capture_rules or []

    for entry in payloads:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "")
        body = entry.get("data") if "data" in entry and "url" in entry else entry

        # 1. Regole esplicite configurate in `<USER_ROOT>/config/studio_agenda_adapters/<adapter>.json`
        matched_rule = False
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            url_pat = str(rule.get("url_contains") or "")
            if url_pat and url_pat.lower() not in url.lower():
                continue
            entity = str(rule.get("entity") or "").strip()
            if entity not in bundle:
                continue
            items_path = str(rule.get("items_path") or "")
            raw_items = _dig_path(body, items_path)
            if isinstance(raw_items, dict):
                raw_items = [raw_items]
            if not isinstance(raw_items, list):
                continue
            field_map = rule.get("field_map") if isinstance(rule.get("field_map"), dict) else {}
            for raw_item in raw_items:
                if not isinstance(raw_item, dict):
                    continue
                if field_map:
                    projected: Dict[str, Any] = {}
                    for canonical, src_path in field_map.items():
                        val = _dig_path(raw_item, str(src_path))
                        if val is not None and str(val).strip() != "":
                            projected[canonical] = val
                    mapped = _map_row(projected, entity, merged_aliases, default_duration_min)
                    if mapped:
                        mapped["raw_json"] = raw_item
                        bundle[entity].append(mapped)
                else:
                    mapped = _map_row(raw_item, entity, merged_aliases, default_duration_min)
                    if mapped:
                        bundle[entity].append(mapped)
            matched_rule = True

        if matched_rule:
            continue

        # 2. Fallback euristico per bundle canonici o JSON Docplanner/MioDottore
        if isinstance(body, dict):
            for ent in ("patients", "appointments", "clinical_records", "attachments", "billing_records"):
                if isinstance(body.get(ent), list):
                    for raw_item in body[ent]:
                        if isinstance(raw_item, dict):
                            if ent == "attachments":
                                bundle["attachments"].append(raw_item)
                            else:
                                mapped = _map_row(raw_item, ent, merged_aliases, default_duration_min)
                                if mapped:
                                    bundle[ent].append(mapped)
            # Chiavi alternative comuni nei gestionali web
            alt_map = {
                "bookings": "appointments",
                "visits": "appointments",
                "events": "appointments",
                "episodes": "clinical_records",
                "invoices": "billing_records",
            }
            for alt_key, ent in alt_map.items():
                if isinstance(body.get(alt_key), list):
                    for raw_item in body[alt_key]:
                        if isinstance(raw_item, dict):
                            mapped = _map_row(raw_item, ent, merged_aliases, default_duration_min)
                            if mapped:
                                bundle[ent].append(mapped)
    return bundle


def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _index_attachment_file(
    file_path: Path,
    attachments_dir: Optional[Path] = None,
    copy_attachments: bool = False,
) -> Dict[str, Any]:
    sha = _compute_sha256(file_path)
    target_path = file_path
    if copy_attachments and attachments_dir is not None:
        attachments_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^\w.\-]", "_", file_path.name)
        dest = attachments_dir / f"{sha[:10]}_{safe_name}"
        if not dest.exists():
            shutil.copy2(file_path, dest)
        target_path = dest
    mime, _ = mimetypes.guess_type(str(file_path))
    return {
        "file_name": file_path.name,
        "local_path": str(target_path.resolve()),
        "mime_type": mime or "application/octet-stream",
        "size_bytes": target_path.stat().st_size,
        "sha256": sha,
    }


def _merge_bundles(dst: Dict[str, List[Dict[str, Any]]], src: Dict[str, List[Dict[str, Any]]]) -> None:
    for key in ("patients", "appointments", "clinical_records", "attachments", "billing_records"):
        dst[key].extend(src.get(key) or [])


def import_paths_to_bundle(
    paths: Sequence[Path | str],
    entity_hint: str = "auto",
    adapter_config: Optional[Dict[str, Any]] = None,
    attachments_dir: Optional[Path | str] = None,
    copy_attachments: bool = False,
) -> Dict[str, Any]:
    """Importa uno o più file/cartelle (CSV, XLSX, ICS, JSON, ZIP) in un bundle canonico."""
    cfg = adapter_config or {}
    aliases = _merge_aliases(cfg.get("csv_column_aliases"))
    capture_rules = cfg.get("json_capture_rules") if isinstance(cfg.get("json_capture_rules"), list) else []
    default_duration_min = int(cfg.get("default_duration_min") or 30)
    att_dir = Path(attachments_dir).expanduser().resolve() if attachments_dir else None

    bundle: Dict[str, List[Dict[str, Any]]] = {
        "patients": [],
        "appointments": [],
        "clinical_records": [],
        "attachments": [],
        "billing_records": [],
    }
    processed_files: List[str] = []
    warnings: List[str] = []

    def _process_file(fp: Path) -> None:
        ext = fp.suffix.lower()
        if ext == ".csv":
            headers, rows = _read_csv_rows(fp)
            ent = _detect_entity_from_headers(headers, aliases) if entity_hint == "auto" else entity_hint
            if ent == "clinical":
                ent = "clinical_records"
            elif ent == "billing":
                ent = "billing_records"
            for r in rows:
                mapped = _map_row(r, ent, aliases, default_duration_min)
                if mapped:
                    bundle[ent].append(mapped)
            processed_files.append(str(fp))
        elif ext == ".xlsx":
            for _sheet, headers, rows in _read_xlsx_rows(fp):
                ent = _detect_entity_from_headers(headers, aliases) if entity_hint == "auto" else entity_hint
                if ent == "clinical":
                    ent = "clinical_records"
                elif ent == "billing":
                    ent = "billing_records"
                for r in rows:
                    mapped = _map_row(r, ent, aliases, default_duration_min)
                    if mapped:
                        bundle[ent].append(mapped)
            processed_files.append(str(fp))
        elif ext == ".ics":
            bundle["appointments"].extend(_parse_ics_file(fp, default_duration_min=default_duration_min))
            processed_files.append(str(fp))
        elif ext == ".json":
            if fp.name == "probe_report.json":
                return
            data = json.loads(fp.read_text(encoding="utf-8-sig"))
            payloads = data if isinstance(data, list) else [data]
            extracted = extract_from_json_payloads(
                payloads,
                capture_rules=capture_rules,
                aliases=cfg.get("csv_column_aliases"),
                default_duration_min=default_duration_min,
            )
            _merge_bundles(bundle, extracted)
            processed_files.append(str(fp))
        elif ext == ".zip":
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_root = Path(tmp_dir).resolve()
                with zipfile.ZipFile(fp, "r") as zf:
                    for member in zf.infolist():
                        if member.is_dir():
                            continue
                        # Protezione ZipSlip
                        dest = (tmp_root / member.filename).resolve()
                        if not str(dest).startswith(str(tmp_root)):
                            warnings.append(f"Percorso ZIP ignorato per sicurezza: {member.filename}")
                            continue
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(member, "r") as src_f, dest.open("wb") as dst_f:
                            shutil.copyfileobj(src_f, dst_f)
                        # Per allegati dentro ZIP, forza copy_attachments=True se attachments_dir è disponibile
                        if dest.suffix.lower() in ATTACHMENT_EXTENSIONS:
                            bundle["attachments"].append(
                                _index_attachment_file(dest, attachments_dir=att_dir, copy_attachments=bool(att_dir))
                            )
                        else:
                            _process_file(dest)
            processed_files.append(str(fp))
        elif ext in ATTACHMENT_EXTENSIONS:
            bundle["attachments"].append(
                _index_attachment_file(fp, attachments_dir=att_dir, copy_attachments=copy_attachments)
            )
            processed_files.append(str(fp))

    for p in paths:
        target = Path(p).expanduser().resolve()
        if not target.exists():
            warnings.append(f"Percorso non trovato: {target}")
            continue
        if target.is_dir():
            for child in sorted(target.rglob("*")):
                if child.is_file():
                    _process_file(child)
        else:
            _process_file(target)

    return {
        "bundle": bundle,
        "processed_files": processed_files,
        "warnings": warnings,
    }
