#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/m365_contacts_connector.py
--------------------------------
Connettore per Microsoft 365, Rubrica Contatti standard (vCard .vcf, CSV, XLSX),
Calendario iCalendar (.ics, RFC 5545) e Bozze Sicure M365 Graph / Fallback EML.

Funzionalità:
1. Parser e Generatore vCard (.vcf 2.1, 3.0, 4.0), CSV ed Excel (.xlsx).
2. Ricerca fuzzy contatti per nome, azienda, email, telefono, P.IVA, note.
3. Parser e Generatore eventi di calendario iCalendar (.ics RFC 5545).
4. Connettore Bozze Sicure M365 Graph (POST /me/messages con isDraft: true)
   con Fallback Universale Offline su file .eml (header X-Unsent: 1 per Outlook).
"""

import os
import sys
import re
import csv
import json
import uuid
import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple, Union

# Moduli standard per email e HTTP
from email.message import EmailMessage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
import urllib.request
import urllib.error

# Libreria openpyxl opzionale per XLSX
try:
    import openpyxl
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

# Console UTF-8 su Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from tools import workspace_paths as _workspace_paths
except ImportError:
    try:
        import workspace_paths as _workspace_paths  # type: ignore
    except ImportError:
        _workspace_paths = None  # type: ignore


# ============================================================================
# 1. PARSER & GENERATORE VCARD (.vcf), CSV & XLSX
# ============================================================================

def unfold_vcard_lines(content: str) -> List[str]:
    """Rimuove il line-folding (righe che iniziano con spazio o tab)."""
    lines = content.splitlines()
    unfolded = []
    for line in lines:
        if line.startswith(" ") or line.startswith("\t"):
            if unfolded:
                unfolded[-1] += line[1:]
        else:
            if line.strip():
                unfolded.append(line.strip())
    return unfolded


def parse_vcf_content(vcf_text: str) -> List[Dict[str, Any]]:
    """
    Esegue il parsing di testo in formato vCard (.vcf) supportando
    versioni 2.1, 3.0 e 4.0 e contatti multipli.
    """
    raw_lines = unfold_vcard_lines(vcf_text)
    contacts: List[Dict[str, Any]] = []
    current_card: Optional[Dict[str, Any]] = None

    for line in raw_lines:
        if line.upper() == "BEGIN:VCARD":
            current_card = {
                "fn": "",
                "family_name": "",
                "given_name": "",
                "org": "",
                "title": "",
                "emails": [],
                "primary_email": "",
                "pec": "",
                "telephones": [],
                "primary_phone": "",
                "address": "",
                "piva": "",
                "cf": "",
                "note": "",
                "photo": "",
                "version": "3.0"
            }
            continue
        elif line.upper() == "END:VCARD":
            if current_card is not None:
                # Post-processing di normalizzazione
                if not current_card["fn"]:
                    full_name = f"{current_card['given_name']} {current_card['family_name']}".strip()
                    current_card["fn"] = full_name or current_card["org"] or "Senza Nome"
                if not current_card["primary_email"] and current_card["emails"]:
                    current_card["primary_email"] = current_card["emails"][0]["address"]
                if not current_card["primary_phone"] and current_card["telephones"]:
                    current_card["primary_phone"] = current_card["telephones"][0]["number"]
                
                # Check PEC
                for em in current_card["emails"]:
                    addr = em.get("address", "")
                    t_str = em.get("type", "").lower()
                    if "pec" in t_str or "legalmail" in addr.lower() or ".pec." in addr.lower():
                        current_card["pec"] = addr
                        break

                contacts.append(current_card)
                current_card = None
            continue

        if current_card is None:
            continue

        # Parsing proprietà: NOME[;PARAMS]:VALORE
        if ":" not in line:
            continue
        prop_part, val_part = line.split(":", 1)
        prop_parts = prop_part.split(";")
        prop_name = prop_parts[0].upper().strip()
        params = [p.strip() for p in prop_parts[1:]]

        val = val_part.replace(r"\n", "\n").replace(r"\,", ",").replace(r"\;", ";").strip()

        if prop_name == "VERSION":
            current_card["version"] = val
        elif prop_name == "FN":
            current_card["fn"] = val
        elif prop_name == "N":
            parts = [p.strip() for p in val.split(";")]
            current_card["family_name"] = parts[0] if len(parts) > 0 else ""
            current_card["given_name"] = parts[1] if len(parts) > 1 else ""
        elif prop_name == "ORG":
            current_card["org"] = val.split(";")[0].strip()
        elif prop_name == "TITLE":
            current_card["title"] = val
        elif prop_name == "EMAIL":
            em_type = "INTERNET"
            for p in params:
                if p.upper().startswith("TYPE="):
                    em_type = p[5:]
                elif p.upper() in ("WORK", "HOME", "PREF", "PEC"):
                    em_type = p
            current_card["emails"].append({"address": val, "type": em_type})
        elif prop_name in ("TEL", "PHONE"):
            tel_type = "VOICE"
            for p in params:
                if p.upper().startswith("TYPE="):
                    tel_type = p[5:]
                elif p.upper() in ("WORK", "HOME", "CELL", "MOBILE", "FAX", "PREF"):
                    tel_type = p
            current_card["telephones"].append({"number": val, "type": tel_type})
        elif prop_name in ("ADR", "LABEL"):
            current_card["address"] = " ".join(filter(None, val.split(";")))
        elif prop_name in ("NOTE", "COMMENT"):
            current_card["note"] = f"{current_card['note']}\n{val}".strip()
            # Cerca eventuale P.IVA o CF dentro le note
            piva_match = re.search(r"(?:P\.?IVA|PARTITA\s+IVA)[:\s]+([0-9]{11})", val, re.IGNORECASE)
            if piva_match and not current_card["piva"]:
                current_card["piva"] = piva_match.group(1)
            cf_match = re.search(r"(?:C\.?F\.?|CODICE\s+FISCALE)[:\s]+([A-Z0-9]{16})", val, re.IGNORECASE)
            if cf_match and not current_card["cf"]:
                current_card["cf"] = cf_match.group(1)
        elif prop_name in ("X-PIVA", "X-VAT"):
            current_card["piva"] = val
        elif prop_name in ("X-CF", "X-FISCALCODE"):
            current_card["cf"] = val
        elif prop_name == "PHOTO":
            if val.startswith("data:image/") or val.startswith("http://") or val.startswith("https://"):
                current_card["photo"] = val
            else:
                img_mime = "image/jpeg"
                for p in params:
                    pu = p.upper()
                    if "PNG" in pu:
                        img_mime = "image/png"
                        break
                    elif "GIF" in pu:
                        img_mime = "image/gif"
                        break
                    elif "WEBP" in pu:
                        img_mime = "image/webp"
                        break
                    elif "JPEG" in pu or "JPG" in pu:
                        img_mime = "image/jpeg"
                        break
                clean_b64 = re.sub(r"\s+", "", val)
                if clean_b64:
                    current_card["photo"] = f"data:{img_mime};base64,{clean_b64}"

    return contacts


def parse_vcf_file(vcf_path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Legge un file .vcf da disco ed esegue il parsing."""
    p = Path(vcf_path)
    if not p.exists():
        raise FileNotFoundError(f"File vCard non trovato: {vcf_path}")
    # Prova prima UTF-8, poi fallback su latin-1
    try:
        content = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        content = p.read_text(encoding="latin-1")
    return parse_vcf_content(content)


def generate_vcf(contacts: List[Dict[str, Any]], version: str = "3.0") -> str:
    """Genera una stringa vCard conforme standard da una lista di contatti."""
    cards_out = []
    ver = "3.0" if version not in ("2.1", "3.0", "4.0") else version

    for c in contacts:
        lines = [
            "BEGIN:VCARD",
            f"VERSION:{ver}"
        ]
        fn = c.get("fn") or f"{c.get('given_name', '')} {c.get('family_name', '')}".strip() or c.get("org") or "Contatto"
        lines.append(f"FN:{fn}")
        lines.append(f"N:{c.get('family_name', '')};{c.get('given_name', '')};;;")

        if c.get("org"):
            lines.append(f"ORG:{c.get('org')}")
        if c.get("title"):
            lines.append(f"TITLE:{c.get('title')}")

        # Email
        emails = c.get("emails", [])
        if not emails and c.get("primary_email"):
            emails = [{"address": c["primary_email"], "type": "WORK"}]
        for em in emails:
            addr = em.get("address", "").strip()
            etype = em.get("type", "WORK")
            if addr:
                lines.append(f"EMAIL;TYPE={etype}:{addr}")

        # Se c'è PEC separata e non presente
        if c.get("pec") and not any(em.get("address") == c["pec"] for em in emails):
            lines.append(f"EMAIL;TYPE=PEC:{c['pec']}")

        # Telefoni
        tels = c.get("telephones", [])
        if not tels and c.get("primary_phone"):
            tels = [{"number": c["primary_phone"], "type": "WORK"}]
        for tel in tels:
            num = tel.get("number", "").strip()
            ttype = tel.get("type", "WORK")
            if num:
                lines.append(f"TEL;TYPE={ttype}:{num}")

        # Indirizzo
        if c.get("address"):
            lines.append(f"ADR;TYPE=WORK:;;{c.get('address')};;;;")

        # PIVA / CF
        if c.get("piva"):
            lines.append(f"X-PIVA:{c.get('piva')}")
        if c.get("cf"):
            lines.append(f"X-CF:{c.get('cf')}")

        # Note
        notes = []
        if c.get("note"):
            notes.append(c["note"])
        if c.get("piva") and f"P.IVA: {c['piva']}" not in c.get("note", ""):
            notes.append(f"P.IVA: {c['piva']}")
        if notes:
            safe_note = r"\n".join("\n".join(notes).splitlines())
            lines.append(f"NOTE:{safe_note}")

        lines.append("END:VCARD")
        cards_out.append("\r\n".join(lines))

    return "\r\n".join(cards_out) + "\r\n"


def contacts_to_csv(contacts: List[Dict[str, Any]], csv_path: Union[str, Path]) -> None:
    """Esporta i contatti in un file CSV formattato per rubrica aziendale."""
    p = Path(csv_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "Nome Completo", "Azienda", "Email Principale", "PEC",
        "Telefono Principale", "P.IVA", "Codice Fiscale", "Ruolo", "Indirizzo", "Note"
    ]
    with open(p, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for c in contacts:
            writer.writerow({
                "Nome Completo": c.get("fn", ""),
                "Azienda": c.get("org", ""),
                "Email Principale": c.get("primary_email", ""),
                "PEC": c.get("pec", ""),
                "Telefono Principale": c.get("primary_phone", ""),
                "P.IVA": c.get("piva", ""),
                "Codice Fiscale": c.get("cf", ""),
                "Ruolo": c.get("title", ""),
                "Indirizzo": c.get("address", ""),
                "Note": c.get("note", "").replace("\n", " ")
            })


def parse_csv_contacts(csv_path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Importa contatti da file CSV."""
    p = Path(csv_path)
    if not p.exists():
        raise FileNotFoundError(f"File CSV non trovato: {csv_path}")

    contacts = []
    # Rileva dialetto o separatore
    sample = p.read_text(encoding="utf-8", errors="ignore")[:4096]
    delimiter = ";" if ";" in sample else ","

    with open(p, "r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for row in reader:
            # Mappa campi con nomi flessibili
            fn = (row.get("Nome Completo") or row.get("Nome") or row.get("Name") or row.get("FN") or "").strip()
            org = (row.get("Azienda") or row.get("Company") or row.get("Società") or row.get("ORG") or "").strip()
            email = (row.get("Email Principale") or row.get("Email") or row.get("E-mail") or "").strip()
            pec = (row.get("PEC") or row.get("Pec") or "").strip()
            phone = (row.get("Telefono Principale") or row.get("Telefono") or row.get("Cellulare") or row.get("Phone") or "").strip()
            piva = (row.get("P.IVA") or row.get("Partita IVA") or row.get("PIVA") or "").strip()
            cf = (row.get("Codice Fiscale") or row.get("CF") or "").strip()
            role = (row.get("Ruolo") or row.get("Titolo") or row.get("Title") or "").strip()
            addr = (row.get("Indirizzo") or row.get("Address") or "").strip()
            note = (row.get("Note") or row.get("Notes") or "").strip()

            if not fn and not org and not email:
                continue

            contacts.append({
                "fn": fn or org or "Senza Nome",
                "org": org,
                "primary_email": email,
                "emails": [{"address": email, "type": "WORK"}] if email else [],
                "pec": pec,
                "primary_phone": phone,
                "telephones": [{"number": phone, "type": "WORK"}] if phone else [],
                "piva": piva,
                "cf": cf,
                "title": role,
                "address": addr,
                "note": note
            })
    return contacts


def contacts_to_xlsx(contacts: List[Dict[str, Any]], xlsx_path: Union[str, Path]) -> None:
    """Esporta i contatti in un file Excel (.xlsx) con formattazione tabellare."""
    if not HAS_OPENPYXL:
        raise ImportError("Libreria openpyxl non installata per esportare in XLSX.")

    p = Path(xlsx_path)
    p.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rubrica Contatti"

    headers = [
        "Nome Completo", "Azienda", "Email Principale", "PEC",
        "Telefono Principale", "P.IVA", "Codice Fiscale", "Ruolo", "Indirizzo", "Note"
    ]
    ws.append(headers)

    for c in contacts:
        ws.append([
            c.get("fn", ""),
            c.get("org", ""),
            c.get("primary_email", ""),
            c.get("pec", ""),
            c.get("primary_phone", ""),
            c.get("piva", ""),
            c.get("cf", ""),
            c.get("title", ""),
            c.get("address", ""),
            c.get("note", "")
        ])

    wb.save(p)


def parse_xlsx_contacts(xlsx_path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Importa contatti da file Excel (.xlsx)."""
    if not HAS_OPENPYXL:
        raise ImportError("Libreria openpyxl non installata per leggere XLSX.")

    p = Path(xlsx_path)
    if not p.exists():
        raise FileNotFoundError(f"File XLSX non trovato: {xlsx_path}")

    wb = openpyxl.load_workbook(p, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []

    header = [str(col).strip() if col is not None else "" for col in rows[0]]
    col_map = {name.lower(): idx for idx, name in enumerate(header)}

    contacts = []
    for row in rows[1:]:
        def get_val(*names: str) -> str:
            for n in names:
                idx = col_map.get(n.lower())
                if idx is not None and idx < len(row) and row[idx] is not None:
                    return str(row[idx]).strip()
            return ""

        fn = get_val("nome completo", "nome", "name", "fn")
        org = get_val("azienda", "società", "company", "org")
        email = get_val("email principale", "email", "e-mail")
        pec = get_val("pec")
        phone = get_val("telefono principale", "telefono", "cellulare", "phone")
        piva = get_val("p.iva", "partita iva", "piva")
        cf = get_val("codice fiscale", "cf")
        role = get_val("ruolo", "titolo", "title")
        addr = get_val("indirizzo", "address")
        note = get_val("note", "notes")

        if not fn and not org and not email:
            continue

        contacts.append({
            "fn": fn or org or "Senza Nome",
            "org": org,
            "primary_email": email,
            "emails": [{"address": email, "type": "WORK"}] if email else [],
            "pec": pec,
            "primary_phone": phone,
            "telephones": [{"number": phone, "type": "WORK"}] if phone else [],
            "piva": piva,
            "cf": cf,
            "title": role,
            "address": addr,
            "note": note
        })
    return contacts


def search_contacts(query: str, contacts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Ricerca fuzzy e match token su una lista di contatti.
    Cerca in: nome, azienda, email, telefono, P.IVA, codice fiscale, note.
    """
    if not query:
        return contacts

    q_tokens = query.lower().split()
    results = []

    for c in contacts:
        haystack = " ".join([
            c.get("fn", ""),
            c.get("family_name", ""),
            c.get("given_name", ""),
            c.get("org", ""),
            c.get("primary_email", ""),
            c.get("pec", ""),
            c.get("primary_phone", ""),
            c.get("piva", ""),
            c.get("cf", ""),
            c.get("title", ""),
            c.get("address", ""),
            c.get("note", ""),
            " ".join(em.get("address", "") for em in c.get("emails", [])),
            " ".join(t.get("number", "") for t in c.get("telephones", []))
        ]).lower()

        # Calcola punteggio di corrispondenza
        matched_tokens = sum(1 for token in q_tokens if token in haystack)
        if matched_tokens > 0:
            score = matched_tokens / len(q_tokens)
            # Bonus se corrispondenza esatta di sottostringa completa
            if query.lower() in haystack:
                score += 0.5
            results.append((score, c))

    results.sort(key=lambda x: x[0], reverse=True)
    return [r[1] for r in results]


# ============================================================================
# 2. PARSER & GENERATORE ICALENDAR (.ics RFC 5545)
# ============================================================================

def parse_ics_date(val: str) -> Dict[str, Any]:
    """Effettua il parsing di date iCalendar (YYYYMMDDTHHMMSSZ, YYYYMMDDTHHMMSS, YYYYMMDD)."""
    clean_val = val.strip()
    is_utc = clean_val.endswith("Z")
    if is_utc:
        clean_val = clean_val[:-1]

    if "T" in clean_val:
        date_str, time_str = clean_val.split("T", 1)
        iso_str = f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}T{time_str[:2]}:{time_str[2:4]}:{time_str[4:6]}"
        if is_utc:
            iso_str += "Z"
        return {"iso": iso_str, "all_day": False, "raw": val}
    else:
        # All day YYYYMMDD
        iso_str = f"{clean_val[:4]}-{clean_val[4:6]}-{clean_val[6:8]}"
        return {"iso": iso_str, "all_day": True, "raw": val}


def parse_ics_content(ics_text: str) -> List[Dict[str, Any]]:
    """Esegue il parsing di testo iCalendar RFC 5545 ed estrae gli eventi VEVENT."""
    lines = unfold_vcard_lines(ics_text)
    events: List[Dict[str, Any]] = []
    curr_event: Optional[Dict[str, Any]] = None

    for line in lines:
        if line.upper() == "BEGIN:VEVENT":
            curr_event = {
                "uid": "",
                "summary": "",
                "dtstart": "",
                "dtend": "",
                "description": "",
                "location": "",
                "status": "CONFIRMED",
                "rrule": "",
                "organizer": "",
                "organizer_info": {"cn": "", "email": ""},
                "attendees": [],
                "attendees_info": [],
                "all_day": False
            }
            continue
        elif line.upper() == "END:VEVENT":
            if curr_event:
                events.append(curr_event)
                curr_event = None
            continue

        if curr_event is None:
            continue

        if ":" not in line:
            continue
        prop_part, val = line.split(":", 1)
        prop_parts = prop_part.split(";")
        prop_name = prop_parts[0].upper().strip()
        prop_params: Dict[str, str] = {}
        for p in prop_parts[1:]:
            if "=" in p:
                pk, pv = p.split("=", 1)
                prop_params[pk.strip().upper()] = pv.strip().strip('"')

        val = val.replace(r"\n", "\n").replace(r"\,", ",").replace(r"\;", ";").strip()

        if prop_name == "UID":
            curr_event["uid"] = val
        elif prop_name == "SUMMARY":
            curr_event["summary"] = val
        elif prop_name == "DESCRIPTION":
            curr_event["description"] = val
        elif prop_name == "LOCATION":
            curr_event["location"] = val
        elif prop_name == "STATUS":
            curr_event["status"] = val
        elif prop_name == "RRULE":
            curr_event["rrule"] = val
        elif prop_name == "DTSTART":
            parsed_dt = parse_ics_date(val)
            curr_event["dtstart"] = parsed_dt["iso"]
            curr_event["all_day"] = parsed_dt.get("all_day", False)
        elif prop_name == "DTEND":
            curr_event["dtend"] = parse_ics_date(val)["iso"]
        elif prop_name == "ORGANIZER":
            email_addr = re.sub(r"^mailto:", "", val, flags=re.IGNORECASE).strip()
            curr_event["organizer"] = email_addr
            curr_event["organizer_info"] = {
                "cn": prop_params.get("CN", ""),
                "email": email_addr
            }
        elif prop_name == "ATTENDEE":
            email_addr = re.sub(r"^mailto:", "", val, flags=re.IGNORECASE).strip()
            curr_event["attendees"].append(email_addr)
            curr_event["attendees_info"].append({
                "cn": prop_params.get("CN", ""),
                "email": email_addr,
                "rsvp": prop_params.get("RSVP", "").upper() == "TRUE",
                "partstat": prop_params.get("PARTSTAT", "").upper(),
                "role": prop_params.get("ROLE", "").upper()
            })

    return events


def parse_ics_file(ics_path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Legge un file .ics da disco ed estrae gli eventi."""
    p = Path(ics_path)
    if not p.exists():
        raise FileNotFoundError(f"File iCalendar non trovato: {ics_path}")
    try:
        content = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        content = p.read_text(encoding="latin-1")
    return parse_ics_content(content)


def format_ics_datetime(dt_input: Union[str, datetime.datetime]) -> str:
    """Formatta una data/ora in formato compatibile iCalendar YYYYMMDDTHHMMSSZ."""
    if isinstance(dt_input, datetime.datetime):
        dt = dt_input
    elif isinstance(dt_input, str):
        clean = dt_input.replace("Z", "+00:00")
        try:
            dt = datetime.datetime.fromisoformat(clean)
        except Exception:
            # Fallback parsing YYYY-MM-DD HH:MM
            dt = datetime.datetime.strptime(dt_input[:16], "%Y-%m-%d %H:%M")
    else:
        dt = datetime.datetime.now()

    # Formatta in UTC o formato locale compatto
    return dt.strftime("%Y%m%dT%H%M%S")


def create_ics(summary: str,
               dtstart: Union[str, datetime.datetime],
               dtend: Union[str, datetime.datetime],
               description: Optional[str] = None,
               location: Optional[str] = None,
               uid: Optional[str] = None,
               rrule: Optional[str] = None,
               organizer: Optional[str] = None,
               attendees: Optional[List[str]] = None,
               output_path: Optional[Union[str, Path]] = None) -> str:
    """
    Genera una stringa iCalendar (.ics) RFC 5545 per un evento VEVENT.
    Salva su output_path se specificato.
    """
    event_uid = uid or f"{uuid.uuid4()}@antigravity.backoffice"
    now_stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    start_str = format_ics_datetime(dtstart)
    end_str = format_ics_datetime(dtend)

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Antigravity BackOffice//M365 Contacts Connector//IT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{event_uid}",
        f"DTSTAMP:{now_stamp}",
        f"DTSTART:{start_str}",
        f"DTEND:{end_str}",
        f"SUMMARY:{summary.replace(chr(10), ' ').replace(chr(13), '')}"
    ]

    if description:
        safe_desc = description.replace("\r", "").replace("\n", r"\n").replace(",", r"\,")
        lines.append(f"DESCRIPTION:{safe_desc}")
    if location:
        lines.append(f"LOCATION:{location.replace(chr(10), ' ')}")
    if rrule:
        lines.append(f"RRULE:{rrule}")
    if organizer:
        lines.append(f"ORGANIZER;CN={organizer}:mailto:{organizer}")
    if attendees:
        for att in attendees:
            lines.append(f"ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION:mailto:{att}")

    lines.append("STATUS:CONFIRMED")
    lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")

    ics_content = "\r\n".join(lines) + "\r\n"

    if output_path:
        p = Path(output_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(ics_content, encoding="utf-8")

    return ics_content


# ============================================================================
# 3. BOZZE SICURE M365 GRAPH API & FALLBACK EML (X-Unsent: 1)
# ============================================================================

def create_m365_draft(subject: str,
                      body: str,
                      to_recipients: List[str],
                      cc_recipients: Optional[List[str]] = None,
                      bcc_recipients: Optional[List[str]] = None,
                      attachments: Optional[List[Union[str, Path, Dict[str, Any]]]] = None,
                      access_token: Optional[str] = None,
                      out_eml_fallback: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """
    Crea una bozza sicura (Safe Drafts by Default).
    - Se access_token (o env M365_ACCESS_TOKEN) è presente, invoca Microsoft Graph API
      POST https://graph.microsoft.com/v1.0/me/messages (isDraft: true).
    - Fallback Universale Offline: genera un file .eml RFC 822 con header 'X-Unsent: 1'
      apribile direttamente con doppio click in Outlook Desktop come bozza.
    """
    token = access_token or os.environ.get("M365_ACCESS_TOKEN")
    is_html = ("<html" in body.lower()) or ("<p>" in body.lower()) or ("<br" in body.lower())

    # 1. Tentativo Microsoft Graph API (se token presente)
    if token:
        try:
            url = "https://graph.microsoft.com/v1.0/me/messages"
            payload = {
                "subject": subject,
                "importance": "Normal",
                "body": {
                    "contentType": "HTML" if is_html else "Text",
                    "content": body
                },
                "toRecipients": [{"emailAddress": {"address": addr.strip()}} for addr in to_recipients if addr.strip()],
                "isDraft": True
            }
            if cc_recipients:
                payload["ccRecipients"] = [{"emailAddress": {"address": a.strip()}} for a in cc_recipients if a.strip()]
            if bcc_recipients:
                payload["bccRecipients"] = [{"emailAddress": {"address": a.strip()}} for a in bcc_recipients if a.strip()]

            req_data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=req_data,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "User-Agent": "AntigravityBackOffice/1.0"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
                return {
                    "mode": "m365_graph_cloud",
                    "status": "draft_created",
                    "id": resp_json.get("id"),
                    "conversation_id": resp_json.get("conversationId"),
                    "web_link": resp_json.get("webLink"),
                    "subject": subject,
                    "to": to_recipients
                }
        except Exception as e:
            # Fallback automatico su EML
            print(f"[INFO] Chiamata Microsoft Graph non disponibile o fallita ({e}). Attivazione Fallback EML locale.", file=sys.stderr)

    # 2. Fallback Universale Offline: File .eml con X-Unsent: 1
    if not out_eml_fallback:
        if _workspace_paths is not None:
            bozze_dir = _workspace_paths.get_bozze_dir()
        else:
            bozze_dir = REPO_ROOT / "Bozze_Email"
        bozze_dir.mkdir(parents=True, exist_ok=True)
        safe_subj = "".join(c if c.isalnum() else "_" for c in subject[:30])
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_eml_path = bozze_dir / f"Bozza_M365_{ts}_{safe_subj}.eml"
    else:
        if (
            _workspace_paths is not None
            and isinstance(out_eml_fallback, str)
            and out_eml_fallback.strip().startswith(("runtime://", "user://", "work://", "nas://"))
        ):
            out_eml_path = _workspace_paths.resolve_uri(out_eml_fallback.strip())
        else:
            out_eml_path = Path(out_eml_fallback)
        out_eml_path.parent.mkdir(parents=True, exist_ok=True)

    msg = MIMEMultipart("mixed")
    msg["Subject"] = subject
    msg["To"] = ", ".join(to_recipients)
    if cc_recipients:
        msg["Cc"] = ", ".join(cc_recipients)
    if bcc_recipients:
        msg["Bcc"] = ", ".join(bcc_recipients)

    msg["Date"] = datetime.datetime.now().strftime("%a, %d %b %Y %H:%M:%S +0100")
    msg["Message-ID"] = f"<{uuid.uuid4()}@antigravity.backoffice>"
    # FONDAMENTALE: Header per Outlook Desktop e client RFC 822 che marca il file come BOZZA NON INVIATA!
    msg["X-Unsent"] = "1"

    body_part = MIMEText(body, "html" if is_html else "plain", "utf-8")
    msg.attach(body_part)

    # Gestione allegati
    if attachments:
        for att in attachments:
            att_path = None
            att_name = None
            if isinstance(att, (str, Path)):
                att_path = Path(att)
                att_name = att_path.name
            elif isinstance(att, dict):
                att_path = Path(att.get("path", "")) if att.get("path") else None
                att_name = att.get("filename", "allegato.bin")

            if att_path and att_path.exists():
                try:
                    with open(att_path, "rb") as f:
                        part = MIMEBase("application", "octet-stream")
                        part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header("Content-Disposition", f'attachment; filename="{att_name}"')
                    msg.attach(part)
                except Exception as ex:
                    print(f"[WARN] Impossibile allegare {att_path}: {ex}", file=sys.stderr)

    with open(out_eml_path, "wb") as f:
        f.write(msg.as_bytes())

    return {
        "mode": "offline_eml_draft",
        "status": "draft_created",
        "eml_path": str(out_eml_path),
        "x_unsent": True,
        "subject": subject,
        "to": to_recipients,
        "note": "File .eml generato con header 'X-Unsent: 1'. Doppio click per aprire e inviare da Outlook Desktop."
    }


# ============================================================================
# 4. CLI INTERFACE
# ============================================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="tools/m365_contacts_connector.py - Connettore M365 Rubrica, Calendario ICS e Bozze EML"
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # search-contacts
    p_sc = subparsers.add_parser("search-contacts", help="Cerca contatti in file .vcf, .csv o .xlsx")
    p_sc.add_argument("--query", required=True, help="Testo da cercare (nome, azienda, email, tel, P.IVA)")
    p_sc.add_argument("--source", required=True, help="Percorso del file .vcf, .csv o .xlsx")
    p_sc.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # vcf-to-csv
    p_v2c = subparsers.add_parser("vcf-to-csv", help="Converte un file vCard (.vcf) in CSV")
    p_v2c.add_argument("vcf_file", help="File .vcf sorgente")
    p_v2c.add_argument("csv_file", help="File .csv destinazione")

    # csv-to-vcf
    p_c2v = subparsers.add_parser("csv-to-vcf", help="Converte un file CSV in vCard (.vcf)")
    p_c2v.add_argument("csv_file", help="File .csv sorgente")
    p_c2v.add_argument("vcf_file", help="File .vcf destinazione")
    p_c2v.add_argument("--version", default="3.0", choices=["2.1", "3.0", "4.0"], help="Versione vCard")

    # vcf-to-xlsx
    p_v2x = subparsers.add_parser("vcf-to-xlsx", help="Converte un file vCard (.vcf) in Excel (.xlsx)")
    p_v2x.add_argument("vcf_file", help="File .vcf sorgente")
    p_v2x.add_argument("xlsx_file", help="File .xlsx destinazione")

    # parse-vcf
    p_p_vcf = subparsers.add_parser("parse-vcf", help="Estrae tutti i contatti da un file vCard (.vcf)")
    p_p_vcf.add_argument("vcf_file", help="Percorso del file .vcf")
    p_p_vcf.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # parse-ics
    p_p_ics = subparsers.add_parser("parse-ics", help="Estrae eventi da un file iCalendar (.ics)")
    p_p_ics.add_argument("ics_file", help="Percorso del file .ics")
    p_p_ics.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # create-ics (alias: create-ics-event)
    p_c_ics = subparsers.add_parser("create-ics", aliases=["create-ics-event"], help="Genera un file evento iCalendar (.ics)")
    p_c_ics.add_argument("--summary", required=True, help="Oggetto o titolo dell'evento")
    p_c_ics.add_argument("--start", required=True, help="Data/ora inizio (ISO o YYYY-MM-DD HH:MM)")
    p_c_ics.add_argument("--end", required=True, help="Data/ora fine (ISO o YYYY-MM-DD HH:MM)")
    p_c_ics.add_argument("--desc", help="Descrizione dell'evento")
    p_c_ics.add_argument("--location", help="Luogo dell'evento")
    p_c_ics.add_argument("--out", help="File di destinazione .ics")
    p_c_ics.add_argument("--json", action="store_true", help="Output formattato in JSON")

    # create-draft
    p_draft = subparsers.add_parser("create-draft", help="Crea una bozza sicura M365 o file .eml (X-Unsent: 1)")
    p_draft.add_argument("--to", required=True, nargs="+", help="Uno o più destinatari email")
    p_draft.add_argument("--subject", required=True, help="Oggetto della bozza")
    p_draft.add_argument("--body", required=True, help="Corpo della mail (testo o HTML)")
    p_draft.add_argument("--cc", nargs="*", default=[], help="Destinatari in copia CC")
    p_draft.add_argument("--bcc", nargs="*", default=[], help="Destinatari in copia nascosta BCC")
    p_draft.add_argument("--token", help="Token M365 Graph (se omesso o offline genera .eml)")
    p_draft.add_argument("--out-eml", help="Percorso personalizzato del file .eml da generare")
    p_draft.add_argument("--json", action="store_true", help="Output formattato in JSON")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    try:
        if args.command == "search-contacts":
            src = Path(args.source)
            if src.suffix.lower() == ".vcf":
                contacts = parse_vcf_file(src)
            elif src.suffix.lower() == ".csv":
                contacts = parse_csv_contacts(src)
            elif src.suffix.lower() in (".xlsx", ".xls"):
                contacts = parse_xlsx_contacts(src)
            else:
                raise ValueError(f"Formato non supportato: {src.suffix}")

            matches = search_contacts(args.query, contacts)
            if args.json:
                print(json.dumps(matches, indent=2, ensure_ascii=False))
            else:
                print(f"=== RISULTATI RICERCA ({len(matches)} CONTATTI TROVATI) ===")
                for c in matches:
                    fn = c.get("fn") or "N/D"
                    org = f" ({c.get('org')})" if c.get("org") else ""
                    em = c.get("primary_email") or "nessuna email"
                    tel = c.get("primary_phone") or "nessun telefono"
                    piva = f" | P.IVA: {c.get('piva')}" if c.get("piva") else ""
                    print(f"• {fn}{org} | {em} | {tel}{piva}")

        elif args.command == "vcf-to-csv":
            contacts = parse_vcf_file(args.vcf_file)
            contacts_to_csv(contacts, args.csv_file)
            print(f"[OK] Esportati {len(contacts)} contatti in CSV: {args.csv_file}")

        elif args.command == "csv-to-vcf":
            contacts = parse_csv_contacts(args.csv_file)
            vcf_str = generate_vcf(contacts, version=args.version)
            Path(args.vcf_file).write_text(vcf_str, encoding="utf-8")
            print(f"[OK] Generato file vCard con {len(contacts)} contatti: {args.vcf_file}")

        elif args.command == "vcf-to-xlsx":
            contacts = parse_vcf_file(args.vcf_file)
            contacts_to_xlsx(contacts, args.xlsx_file)
            print(f"[OK] Esportati {len(contacts)} contatti in Excel: {args.xlsx_file}")

        elif args.command == "parse-vcf":
            contacts = parse_vcf_file(args.vcf_file)
            if args.json:
                print(json.dumps(contacts, indent=2, ensure_ascii=False))
            else:
                print(f"=== CONTATTI VCARD ({len(contacts)} TROVATI) ===")
                for c in contacts:
                    fn = c.get("fn") or "N/D"
                    org = f" ({c.get('org')})" if c.get("org") else ""
                    em = c.get("primary_email") or "nessuna email"
                    tel = c.get("primary_phone") or "nessun telefono"
                    piva = f" | P.IVA: {c.get('piva')}" if c.get("piva") else ""
                    cf = f" | C.F.: {c.get('cf')}" if c.get("cf") else ""
                    print(f"• {fn}{org} | {em} | {tel}{piva}{cf}")

        elif args.command == "parse-ics":
            events = parse_ics_file(args.ics_file)
            if args.json:
                print(json.dumps(events, indent=2, ensure_ascii=False))
            else:
                print(f"=== EVENTI CALENDARIO ({len(events)} TROVATI) ===")
                for ev in events:
                    print(f"• [{ev.get('dtstart')}] {ev.get('summary')} (Luogo: {ev.get('location') or 'N/D'})")

        elif args.command in ("create-ics", "create-ics-event"):
            res = create_ics(
                summary=args.summary,
                dtstart=args.start,
                dtend=args.end,
                description=args.desc,
                location=args.location,
                output_path=args.out
            )
            if args.json:
                print(json.dumps({"status": "created", "out": args.out, "ics_length": len(res)}, indent=2))
            else:
                out_msg = f" in {args.out}" if args.out else ""
                print(f"[OK] Evento iCalendar generato con successo{out_msg}!")

        elif args.command == "create-draft":
            res = create_m365_draft(
                subject=args.subject,
                body=args.body,
                to_recipients=args.to,
                cc_recipients=args.cc,
                bcc_recipients=args.bcc,
                access_token=args.token,
                out_eml_fallback=args.out_eml
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"[OK] Bozza creata! Modalità: {res.get('mode')}")
                if res.get("eml_path"):
                    print(f"     Percorso file .eml: {res.get('eml_path')}")
                    print(f"     Header 'X-Unsent: 1' presente (doppio click per Outlook)")

    except Exception as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        else:
            print(f"[ERRORE] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
