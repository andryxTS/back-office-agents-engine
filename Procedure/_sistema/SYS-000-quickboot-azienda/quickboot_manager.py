#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
quickboot_manager.py - Motore CLI e API per SYS-000 (Onboarding & Quickboot Azienda)
Gestisce lo stato del profilo aziendale (<USER_ROOT>/config/profilo_azienda.json, schema v2.0
con tolleranza in lettura per fixture v1.0), la validazione matematica dei dati fiscali/bancari,
la diagnostica Lazy-Discovery, la migrazione idempotente v1 -> v2 (`migrate-v2`), il comando `show`
e la sincronizzazione 1:1 di <USER_ROOT>/config/PROFILO_AZIENDA.md tramite tools/workspace_paths.py.
"""

import sys
import os
import json
import re
import copy
import shutil
import socket
import platform
import argparse
from datetime import datetime
from pathlib import Path

# Configurazione encoding console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Percorsi di riferimento risolti tramite tools/workspace_paths.py
SCRIPT_DIR = Path(__file__).resolve().parent
_LOCAL_ENGINE_ROOT = SCRIPT_DIR.parent.parent.parent
if str(_LOCAL_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_LOCAL_ENGINE_ROOT))

from tools.workspace_paths import (
    get_engine_root,
    get_user_root,
    is_external_user_repo,
    get_user_config_dir,
    get_profilo_azienda_json,
    get_profilo_azienda_md,
    get_engine_profile_template,
    get_local_machine_config_path,
    load_local_machine_config,
    save_local_machine_config,
    get_work_dir,
    get_video_dir,
    get_nas_dir,
    get_scansioni_dir,
    get_runtime_dir,
    get_bozze_dir,
    get_inbox_telegram_dir,
    get_indices_dir,
    resolve_uri,
)

ENGINE_ROOT = get_engine_root()
PROJECT_ROOT = ENGINE_ROOT
USER_ROOT = get_user_root(ENGINE_ROOT)
DEFAULT_PROFILE_PATH = get_profilo_azienda_json(user_root=USER_ROOT, engine_root=ENGINE_ROOT)
DEFAULT_TEMPLATE_PATH = get_engine_profile_template(ENGINE_ROOT)
DEFAULT_MD_PATH = get_profilo_azienda_md(user_root=USER_ROOT, engine_root=ENGINE_ROOT)
DEFAULT_SCHEMA_PATH = SCRIPT_DIR / "config_schema.json"

SCHEMA_VERSION_CURRENT = "2.0"
PLACEHOLDER = "[NON CONFIGURATO]"
OPTIONAL_DOMAINS = ("nas", "scansioni", "smartphone_android")
ALLOWED_ANDROID_KEYS = {
    "stato",
    "brand",
    "model",
    "android_version",
    "usb_serial",
    "transport",
    "connection_mode",
    "tcpip_port",
    "last_endpoint",
    "is_samsung",
    "initialized_at",
    "last_connected_at",
    "tool_hint",
    "skill_ref",
    "notes",
}
ALLOWED_ANDROID_TRANSPORTS = {"wireless", "usb"}
ALLOWED_ANDROID_MODES = {"hotspot_tcpip", "wifi_tcpip", "mdns", "usb"}
ALLOWED_ANDROID_STATES = {"CONFIGURATO", "DISABILITATO"}
DEFAULT_ANDROID_TOOL_HINT = "python tools/android_bridge.py status --json"
DEFAULT_ANDROID_SKILL_REF = "Skills/SKILL_ANDROID_COWORKING.md"
_WINDOWS_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\]")
_WINDOWS_ABS_PATH_IGNORE_FILE_URI_RE = re.compile(r"(?<!file:///)(?<![A-Za-z0-9_])[A-Za-z]:[/\\]")
FASE2_LOCAL_PATHS_NOTE = (
    "I percorsi assoluti specifici della macchina locale verranno migrati in "
    "config/local_machine.json (gitignored) nella Fase 2."
)
DEFAULT_FORMATI_PREFERITI = [
    "FatturaPA_XML_1.2.2",
    "SEPA_pain.001.001.03",
    "XLSX",
    "CSV",
]


# ============================================================================
# VALIDATORI FISCALI E BANCARI (CON FALLBACK INTERNO DETERMINISTICO)
# ============================================================================

try:
    if str(ENGINE_ROOT) not in sys.path:
        sys.path.insert(0, str(ENGINE_ROOT))
    from tools.sepa_validators import (
        validate_iban as _tools_validate_iban,
        validate_partita_iva as _tools_validate_piva,
        validate_codice_fiscale as _tools_validate_cf,
    )
    HAS_TOOLS_VALIDATORS = True
except Exception:
    HAS_TOOLS_VALIDATORS = False


def validate_iban(iban: str) -> dict:
    """Valida un IBAN (con focus su IBAN italiano: 27 caratteri, CIN, Modulo 97)."""
    if not iban:
        return {"valid": False, "error": "IBAN vuoto o nullo"}

    clean = re.sub(r"\s+", "", str(iban)).upper()
    if clean in [PLACEHOLDER, "NON CONFIGURATO", ""]:
        return {"valid": True, "iban_normalized": clean, "is_placeholder": True}

    if HAS_TOOLS_VALIDATORS:
        try:
            return _tools_validate_iban(clean)
        except Exception:
            pass

    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$", clean):
        return {"valid": False, "error": f"Formato IBAN non conforme: {clean}"}

    country = clean[:2]
    if country == "IT":
        if len(clean) != 27:
            return {"valid": False, "error": f"IBAN italiano deve contenere esattamente 27 caratteri (trovati {len(clean)})"}

        cin_declared = clean[4]
        bban_22 = clean[5:]
        if len(bban_22) != 22:
            return {"valid": False, "error": "BBAN italiano non conforme"}

        odd_table = {
            "0": 1, "1": 0, "2": 5, "3": 7, "4": 9, "5": 13, "6": 15, "7": 17, "8": 19, "9": 21,
            "A": 1, "B": 0, "C": 5, "D": 7, "E": 9, "F": 13, "G": 15, "H": 17, "I": 19, "J": 21,
            "K": 2, "L": 4, "M": 18, "N": 20, "O": 11, "P": 3, "Q": 6, "R": 8, "S": 12, "T": 14,
            "U": 16, "V": 10, "W": 22, "X": 25, "Y": 24, "Z": 23,
        }
        even_table = {str(i): i for i in range(10)}
        even_table.update({chr(ord("A") + i): i for i in range(26)})

        tot = 0
        for i, ch in enumerate(bban_22):
            if i % 2 == 0:
                tot += odd_table.get(ch, 0)
            else:
                tot += even_table.get(ch, 0)

        calculated_cin = chr(ord("A") + (tot % 26))
        if calculated_cin != cin_declared:
            return {
                "valid": False,
                "error": f"Carattere di controllo CIN italiano errato: atteso '{calculated_cin}', trovato '{cin_declared}'",
            }

    rearranged = clean[4:] + clean[:4]
    numeric_str = ""
    for ch in rearranged:
        if ch.isdigit():
            numeric_str += ch
        else:
            numeric_str += str(ord(ch) - ord("A") + 10)

    if int(numeric_str) % 97 != 1:
        return {"valid": False, "error": "Verifica Modulo 97 (ISO 7064) fallita"}

    return {
        "valid": True,
        "iban_normalized": clean,
        "country": country,
        "abi": clean[5:10] if country == "IT" else None,
        "cab": clean[10:15] if country == "IT" else None,
        "account": clean[15:] if country == "IT" else None,
        "error": None,
    }


def validate_partita_iva(piva: str) -> dict:
    """Valida la Partita IVA italiana (11 cifre, algoritmo Ministero Finanze)."""
    if not piva:
        return {"valid": False, "error": "Partita IVA vuota o nulla"}

    clean = re.sub(r"\s+", "", str(piva)).upper()
    if clean.startswith("IT"):
        clean = clean[2:]

    if clean in [PLACEHOLDER, "NON CONFIGURATO", ""]:
        return {"valid": True, "piva_normalized": clean, "is_placeholder": True}

    if HAS_TOOLS_VALIDATORS:
        try:
            return _tools_validate_piva(clean)
        except Exception:
            pass

    if len(clean) != 11 or not clean.isdigit():
        return {"valid": False, "error": f"Partita IVA deve contenere esattamente 11 cifre numeriche (ricevuto: {piva})"}

    s_odd = sum(int(clean[i]) for i in (0, 2, 4, 6, 8))
    s_even = 0
    for i in (1, 3, 5, 7, 9):
        d = int(clean[i]) * 2
        s_even += (d - 9 if d > 9 else d)

    check = (10 - ((s_odd + s_even) % 10)) % 10
    if check != int(clean[10]):
        return {
            "valid": False,
            "error": f"Check digit Partita IVA non valido: atteso '{check}', trovato '{clean[10]}'",
        }

    return {"valid": True, "piva_normalized": clean, "error": None}


def validate_codice_fiscale(cf: str) -> dict:
    """Valida il Codice Fiscale italiano (16 caratteri o 11 cifre numeriche)."""
    if not cf:
        return {"valid": False, "error": "Codice Fiscale vuoto o nullo"}

    clean = re.sub(r"\s+", "", str(cf)).upper()
    if clean in [PLACEHOLDER, "NON CONFIGURATO", ""]:
        return {"valid": True, "cf_normalized": clean, "is_placeholder": True}

    if HAS_TOOLS_VALIDATORS:
        try:
            return _tools_validate_cf(clean)
        except Exception:
            pass

    if len(clean) == 11 and clean.isdigit():
        res = validate_partita_iva(clean)
        return {"valid": res["valid"], "cf_normalized": clean, "tipo": "ente_giuridico", "error": res.get("error")}

    if len(clean) != 16:
        return {"valid": False, "error": f"Codice Fiscale deve contenere 16 caratteri alfanumerici (ricevuto: {cf})"}

    odd_table = {
        "0": 1, "1": 0, "2": 5, "3": 7, "4": 9, "5": 13, "6": 15, "7": 17, "8": 19, "9": 21,
        "A": 1, "B": 0, "C": 5, "D": 7, "E": 9, "F": 13, "G": 15, "H": 17, "I": 19, "J": 21,
        "K": 2, "L": 4, "M": 18, "N": 20, "O": 11, "P": 3, "Q": 6, "R": 8, "S": 12, "T": 14,
        "U": 16, "V": 10, "W": 22, "X": 25, "Y": 24, "Z": 23,
    }
    even_table = {str(i): i for i in range(10)}
    even_table.update({chr(ord("A") + i): i for i in range(26)})

    tot = 0
    for i in range(15):
        ch = clean[i]
        if i % 2 == 0:
            tot += odd_table.get(ch, 0)
        else:
            tot += even_table.get(ch, 0)

    expected_cin = chr(ord("A") + (tot % 26))
    if expected_cin != clean[15]:
        return {
            "valid": False,
            "error": f"Carattere di controllo Codice Fiscale errato: atteso '{expected_cin}', trovato '{clean[15]}'",
        }

    return {"valid": True, "cf_normalized": clean, "tipo": "persona_fisica", "error": None}


EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
ALIAS_SLUG_REGEX = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
ALLOWED_IMAP_PORTS = {993, 143}
ALLOWED_SMTP_PORTS = {465, 587}
FORBIDDEN_EMAIL_SECRET_KEYS = {
    "password",
    "imap_password",
    "smtp_password",
    "bridge_token",
    "secret",
    "api_key",
    "token",
}
ALLOWED_EMAIL_ACCOUNT_KEYS = {
    "alias",
    "email",
    "display_name",
    "tipo",
    "provider",
    "imap_host",
    "imap_port",
    "imap_ssl",
    "smtp_host",
    "smtp_port",
    "smtp_ssl",
    "drafts_folder",
    "sent_folder",
    "is_default",
    "is_default_pec",
    "monitor_in_watcher",
    "transport",
    "stato",
}


def _is_placeholder(val) -> bool:
    if val is None:
        return True
    s = str(val).strip()
    return s in ("", PLACEHOLDER, "NON CONFIGURATO")


def _clean_str_or_placeholder(val, default: str = PLACEHOLDER) -> str:
    if _is_placeholder(val):
        return default
    return str(val).strip()


def validate_email(addr: str) -> dict:
    """Valida in modo semplice e affidabile il formato di un indirizzo email/PEC."""
    if not addr or not isinstance(addr, str):
        return {"valid": False, "error": "Indirizzo email vuoto o nullo"}
    clean = addr.strip()
    if not EMAIL_REGEX.match(clean):
        return {"valid": False, "error": f"Formato indirizzo email non valido: '{clean}'"}
    return {"valid": True, "email_normalized": clean.lower(), "error": None}


def _parse_optional_bool(value, default: bool, flag_name: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("true", "1", "yes", "si", "s", "on"):
        return True
    if s in ("false", "0", "no", "n", "off"):
        return False
    raise ValueError(f"Valore booleano non valido per {flag_name}: '{value}' (atteso true|false)")


def _assert_no_secrets_in_email_accounts(profile: dict) -> None:
    """Impedisce la persistenza di chiavi sensibili in canali_comunicazione.email_accounts."""
    canali = profile.get("canali_comunicazione")
    if not isinstance(canali, dict):
        return
    accounts = canali.get("email_accounts")
    if not isinstance(accounts, list):
        return
    for idx, acc in enumerate(accounts):
        if not isinstance(acc, dict):
            raise ValueError(f"email_accounts[{idx}] deve essere un oggetto JSON.")
        bad_secrets = sorted(k for k in acc.keys() if k.lower() in FORBIDDEN_EMAIL_SECRET_KEYS)
        if bad_secrets:
            raise ValueError(
                f"BLOCCO SICUREZZA: chiavi sensibili vietate in email_accounts[{idx}]: {', '.join(bad_secrets)}. "
                "Salvare password e token esclusivamente nel Vault!"
            )
        unknown_keys = sorted(k for k in acc.keys() if k not in ALLOWED_EMAIL_ACCOUNT_KEYS)
        if unknown_keys:
            raise ValueError(
                f"Chiavi non consentite nello schema email_accounts[{idx}]: {', '.join(unknown_keys)}"
            )


# ============================================================================
# HELPER SCHEMA v2.0 / COMPATIBILITÀ LETTURA v1.0
# ============================================================================

def _default_v2_template() -> dict:
    """Restituisce lo scheletro canonico v2.0 (caricato da template se disponibile)."""
    if DEFAULT_TEMPLATE_PATH.exists():
        try:
            with open(DEFAULT_TEMPLATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("meta"), dict):
                return data
        except Exception:
            pass
    return {
        "meta": {
            "schema_version": SCHEMA_VERSION_CURRENT,
            "updated_at": "",
            "profile_slug": "",
            "onboarding_status": "NON CONFIGURATO",
        },
        "anagrafica": {
            "ragione_sociale": PLACEHOLDER,
            "forma_giuridica": PLACEHOLDER,
            "partita_iva": PLACEHOLDER,
            "codice_fiscale": PLACEHOLDER,
            "codice_sdi": PLACEHOLDER,
            "regime_fiscale": PLACEHOLDER,
            "sede_legale": PLACEHOLDER,
            "rappresentante_legale": PLACEHOLDER,
            "codici_ateco": [],
        },
        "coordinate_bancarie": {
            "iban_principali": [],
            "altri_rapporti": [],
        },
        "canali_comunicazione": {
            "email_ordinaria": {
                "tipo": PLACEHOLDER,
                "indirizzo_primario": PLACEHOLDER,
                "indirizzo_secondario": PLACEHOLDER,
                "stato": PLACEHOLDER,
            },
            "pec": {
                "indirizzo": PLACEHOLDER,
                "provider": PLACEHOLDER,
                "account_key": PLACEHOLDER,
                "cartella_locale_eml": PLACEHOLDER,
                "stato": PLACEHOLDER,
            },
            "calendario_primario": {
                "tipo": PLACEHOLDER,
                "account": PLACEHOLDER,
                "stato": PLACEHOLDER,
            },
            "email_accounts": [],
            "telegram": {
                "bot_username": PLACEHOLDER,
                "bot_token_env": "TELEGRAM_BOT_TOKEN",
                "users_file": "user://config/telegram_users.json",
                "percorso_inbox": "runtime://inbox_telegram",
                "finestra_raggruppamento_sec": 180,
                "strict_mode": False,
                "stato": PLACEHOLDER,
            },
        },
        "ecosistema_software": {
            "gestionale": PLACEHOLDER,
            "crm": PLACEHOLDER,
            "home_banking": PLACEHOLDER,
            "formati_preferiti": list(DEFAULT_FORMATI_PREFERITI),
        },
        "archivi_e_integrazioni": {
            "manifest_archivi": "user://archivi/manifest.json",
            "rubrica_contatti": "user://archivi/rubrica_contatti.json",
            "database_sqlite_primario": "user://data/archivio_backoffice.sqlite",
            "bacheca_agenti": {
                "backend": "gdrive",
                "drive_folder_name": "BackOffice_Bacheca",
                "drive_folder_id": "",
                "local_folder_path": "",
                "stato": PLACEHOLDER,
            },
            "work_sources": [],
        },
    }


def _is_v2_profile(profile: dict) -> bool:
    if not isinstance(profile, dict):
        return False
    meta = profile.get("meta")
    if isinstance(meta, dict) and str(meta.get("schema_version", "")).startswith("2."):
        return True
    if any(k in profile for k in ("coordinate_bancarie", "archivi_e_integrazioni", "percorsi_locali")):
        return True
    return False


def _get_schema_version(profile: dict) -> str:
    meta = profile.get("meta")
    if isinstance(meta, dict) and meta.get("schema_version"):
        return str(meta["schema_version"])
    return str(profile.get("schema_version") or "1.0")


def _get_updated_at(profile: dict) -> str:
    meta = profile.get("meta")
    if isinstance(meta, dict) and "updated_at" in meta:
        return str(meta.get("updated_at") or "")
    return str(profile.get("last_updated") or "")


def _get_onboarding_status(profile: dict) -> str:
    meta = profile.get("meta")
    if isinstance(meta, dict) and meta.get("onboarding_status"):
        return str(meta["onboarding_status"])
    return str(profile.get("onboarding_status") or "NON CONFIGURATO")


def _set_profile_meta_timestamps(profile: dict, overall_status: str) -> str:
    now_str = datetime.now().isoformat()[:19]
    if _is_v2_profile(profile):
        meta = profile.setdefault("meta", {})
        meta.setdefault("schema_version", SCHEMA_VERSION_CURRENT)
        meta.setdefault("profile_slug", "")
        meta["updated_at"] = now_str
        meta["onboarding_status"] = overall_status
    else:
        profile["last_updated"] = now_str
        profile["onboarding_status"] = overall_status
    return now_str


def _extract_codice_sdi(profile: dict) -> str:
    anag = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}
    val = anag.get("codice_sdi")
    if not _is_placeholder(val):
        return str(val).strip()
    val_v1 = anag.get("codice_destinatario_sdi")
    if not _is_placeholder(val_v1):
        return str(val_v1).strip()
    return PLACEHOLDER


def _extract_ateco_list(profile: dict) -> list:
    """Restituisce una lista normalizzata di {codice, descrizione, ruolo} da profili v2 o v1."""
    anag = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}
    items = []
    seen_codes = set()

    def _add(codice: str, descrizione: str, ruolo: str) -> None:
        c = str(codice or "").strip()
        if _is_placeholder(c):
            return
        if c in seen_codes:
            return
        seen_codes.add(c)
        r = "primario" if str(ruolo or "").strip().lower() == "primario" else "secondario"
        items.append({
            "codice": c,
            "descrizione": "" if _is_placeholder(descrizione) else str(descrizione).strip(),
            "ruolo": r,
        })

    raw_ateco = anag.get("codici_ateco")
    if isinstance(raw_ateco, list):
        for entry in raw_ateco:
            if isinstance(entry, dict):
                _add(entry.get("codice", ""), entry.get("descrizione", ""), entry.get("ruolo", "secondario"))
    elif isinstance(raw_ateco, dict):
        for ruolo in ("primario", "secondario"):
            sub = raw_ateco.get(ruolo)
            if isinstance(sub, dict):
                _add(sub.get("codice", ""), sub.get("descrizione", ""), ruolo)

    for legacy_key, ruolo in (("ateco_primario", "primario"), ("ateco_secondario", "secondario")):
        raw_str = anag.get(legacy_key)
        if not _is_placeholder(raw_str):
            s = str(raw_str).strip()
            if " - " in s:
                code_part, desc_part = s.split(" - ", 1)
            else:
                code_part, desc_part = s, ""
            _add(code_part, desc_part, ruolo)

    return items


def _extract_iban_list(profile: dict) -> list:
    """Restituisce la lista unificata di conti IBAN da coordinate_bancarie (v2) o anagrafica (v1)."""
    coord = profile.get("coordinate_bancarie") if isinstance(profile.get("coordinate_bancarie"), dict) else {}
    anag = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}

    ordered = []
    by_iban = {}

    def _norm_entry(raw: dict, default_principale: bool = False) -> dict | None:
        if not isinstance(raw, dict):
            return None
        iban_raw = raw.get("iban")
        if _is_placeholder(iban_raw):
            return None
        iban_norm = re.sub(r"\s+", "", str(iban_raw)).upper()
        return {
            "etichetta": "" if _is_placeholder(raw.get("etichetta")) else str(raw.get("etichetta")).strip(),
            "banca": "" if _is_placeholder(raw.get("banca")) else str(raw.get("banca")).strip(),
            "iban": iban_norm,
            "bic": "" if _is_placeholder(raw.get("bic")) else str(raw.get("bic")).strip(),
            "abi": "" if _is_placeholder(raw.get("abi")) else str(raw.get("abi")).strip(),
            "cab": "" if _is_placeholder(raw.get("cab")) else str(raw.get("cab")).strip(),
            "cin": "" if _is_placeholder(raw.get("cin")) else str(raw.get("cin")).strip(),
            "numero_conto": "" if _is_placeholder(raw.get("numero_conto")) else str(raw.get("numero_conto")).strip(),
            "principale": bool(raw.get("principale", default_principale)),
        }

    def _merge_entry(entry: dict) -> None:
        key = entry["iban"]
        if key not in by_iban:
            by_iban[key] = entry
            ordered.append(entry)
        else:
            existing = by_iban[key]
            for fld in ("etichetta", "banca", "bic", "abi", "cab", "cin", "numero_conto"):
                if not existing.get(fld) and entry.get(fld):
                    existing[fld] = entry[fld]
            if entry.get("principale"):
                existing["principale"] = True

    v2_list = coord.get("iban_principali")
    if isinstance(v2_list, list):
        for idx, item in enumerate(v2_list):
            e = _norm_entry(item, default_principale=(idx == 0))
            if e:
                _merge_entry(e)

    v1_list = anag.get("iban_principali")
    if isinstance(v1_list, list):
        for idx, item in enumerate(v1_list):
            e = _norm_entry(item, default_principale=(idx == 0 and not ordered))
            if e:
                _merge_entry(e)

    v1_iban = anag.get("iban_principale")
    if not _is_placeholder(v1_iban):
        v1_entry = _norm_entry(
            {
                "etichetta": "Conto Principale",
                "banca": anag.get("banca_appoggio", ""),
                "iban": v1_iban,
                "bic": anag.get("bic_swift", ""),
                "abi": anag.get("abi", ""),
                "cab": anag.get("cab", ""),
                "cin": anag.get("cin", ""),
                "numero_conto": anag.get("numero_conto", ""),
                "principale": True,
            },
            default_principale=True,
        )
        if v1_entry:
            _merge_entry(v1_entry)

    if ordered and not any(e.get("principale") for e in ordered):
        ordered[0]["principale"] = True

    return ordered


def _extract_altri_rapporti(profile: dict) -> list:
    """Restituisce altri rapporti bancari/postali (v2 + fallback v1 libretto_postale)."""
    coord = profile.get("coordinate_bancarie") if isinstance(profile.get("coordinate_bancarie"), dict) else {}
    anag = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}

    out = []
    seen = set()

    raw_altri = coord.get("altri_rapporti")
    if isinstance(raw_altri, list):
        for item in raw_altri:
            if not isinstance(item, dict):
                continue
            num = str(item.get("numero") or "").strip()
            tipo = str(item.get("tipo") or "").strip()
            if _is_placeholder(num) or _is_placeholder(tipo):
                continue
            key = (tipo.lower(), num)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "tipo": tipo,
                "etichetta": str(item.get("etichetta") or tipo).strip(),
                "numero": num,
                "istituto": str(item.get("istituto") or "").strip(),
                "note": str(item.get("note") or "").strip(),
            })

    libretto = anag.get("libretto_postale")
    if not _is_placeholder(libretto):
        num = str(libretto).strip()
        key = ("libretto_postale", num)
        if key not in seen:
            seen.add(key)
            out.append({
                "tipo": "libretto_postale",
                "etichetta": "Libretto Postale",
                "numero": num,
                "istituto": "Poste Italiane",
                "note": "",
            })

    return out


def _extract_telegram_cfg(profile: dict) -> dict:
    canali = profile.get("canali_comunicazione") if isinstance(profile.get("canali_comunicazione"), dict) else {}
    if isinstance(canali.get("telegram"), dict):
        return canali["telegram"]
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    for k in ("telegram_cassetto", "cassetto_telegram"):
        if isinstance(fonti.get(k), dict):
            return fonti[k]
    return {}


def _extract_bacheca_cfg(profile: dict) -> dict:
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}
    if isinstance(archivi.get("bacheca_agenti"), dict):
        return archivi["bacheca_agenti"]
    storage = profile.get("storage_e_percorsi") if isinstance(profile.get("storage_e_percorsi"), dict) else {}
    if isinstance(storage.get("bacheca_agenti"), dict):
        return storage["bacheca_agenti"]
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    if isinstance(fonti.get("bacheca_agenti"), dict):
        return fonti["bacheca_agenti"]
    return {}


def _extract_nas_cfg(profile: dict) -> dict:
    percorsi = profile.get("percorsi_locali") if isinstance(profile.get("percorsi_locali"), dict) else {}
    if isinstance(percorsi.get("archivio_nas"), dict):
        return percorsi["archivio_nas"]
    storage = profile.get("storage_e_percorsi") if isinstance(profile.get("storage_e_percorsi"), dict) else {}
    if isinstance(storage.get("archivio_nas"), dict):
        return storage["archivio_nas"]
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    for k in ("archivio_nas", "nas_archivio", "archivio_nas_aziendale"):
        if isinstance(fonti.get(k), dict):
            return fonti[k]
    return {}


def _extract_scansioni_cfg(profile: dict) -> dict:
    percorsi = profile.get("percorsi_locali") if isinstance(profile.get("percorsi_locali"), dict) else {}
    if isinstance(percorsi.get("scansioni_inbox"), dict):
        return percorsi["scansioni_inbox"]
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    for k in ("scansioni_inbox", "cartella_scansioni_multifunzione"):
        if isinstance(fonti.get(k), dict):
            return fonti[k]
    return {}


def _extract_cartella_lavoro(profile: dict) -> str:
    percorsi = profile.get("percorsi_locali") if isinstance(profile.get("percorsi_locali"), dict) else {}
    if not _is_placeholder(percorsi.get("cartella_documenti_lavoro")):
        return str(percorsi["cartella_documenti_lavoro"]).strip()
    storage = profile.get("storage_e_percorsi") if isinstance(profile.get("storage_e_percorsi"), dict) else {}
    if not _is_placeholder(storage.get("cartella_documenti_lavoro")):
        return str(storage["cartella_documenti_lavoro"]).strip()
    return PLACEHOLDER


def _extract_rubrica_info(profile: dict) -> tuple[str, bool]:
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}
    if "rubrica_contatti" in archivi:
        val = archivi.get("rubrica_contatti")
        if not _is_placeholder(val):
            return str(val).strip(), True
        return PLACEHOLDER, False
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    rub = fonti.get("rubrica") or fonti.get("rubrica_contatti") or {}
    if isinstance(rub, dict):
        p = rub.get("percorso_file_vcf_o_csv")
        ok = rub.get("stato") == "CONFIGURATO" and not _is_placeholder(p)
        return _clean_str_or_placeholder(p), ok
    return PLACEHOLDER, False


def _extract_sqlite_info(profile: dict) -> tuple[str, bool]:
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}
    if "database_sqlite_primario" in archivi:
        val = archivi.get("database_sqlite_primario")
        if not _is_placeholder(val):
            return str(val).strip(), True
        return PLACEHOLDER, False
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    sq = fonti.get("sqlite_db") or fonti.get("database_sqlite_primario") or {}
    if isinstance(sq, dict):
        p = sq.get("percorso")
        ok = sq.get("stato") == "CONFIGURATO"
        return _clean_str_or_placeholder(p, default="user://data/archivio_backoffice.sqlite"), ok
    return PLACEHOLDER, False


def _extract_android_cfg(profile: dict) -> dict | None:
    """Restituisce la configurazione smartphone Android se presente e valida, altrimenti None."""
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}
    cfg = archivi.get("smartphone_android")
    if isinstance(cfg, dict) and cfg:
        return cfg
    return None


# ============================================================================
# GESTIONE CARICAMENTO, SALVATAGGIO ATOMICO E MARSHALLING PROFILO
# ============================================================================

def _resolve_effective_user_root(
    user_root: Path | str | None = None,
    profile_path: Path | str | None = None,
) -> Path:
    """
    Risolve in modo isolato la root utente effettiva:
    1. `user_root` esplicito se fornito;
    2. Inferenza da `profile_path` (`<root>/config/profilo_azienda.json` -> `<root>`,
       altrimenti `profile_path.parent` così test temporanei non toccano mai il profilo live);
    3. Fallback `USER_ROOT`.
    """
    if user_root is not None:
        return Path(user_root).expanduser().resolve()
    if profile_path is not None:
        p = Path(profile_path).expanduser().resolve()
        if p == DEFAULT_PROFILE_PATH.resolve():
            return USER_ROOT
        if p.parent.name == "config":
            return p.parent.parent
        return p.parent
    return USER_ROOT


def _is_windows_abs_path(val) -> bool:
    if not isinstance(val, str):
        return False
    s = val.strip()
    return bool(_WINDOWS_ABS_PATH_RE.search(s)) or s.startswith("\\\\")


def _is_absolute_os_path(val) -> bool:
    if not isinstance(val, str):
        return False
    s = val.strip()
    if not s:
        return False
    return _is_windows_abs_path(s) or s.startswith("/")


def _find_windows_abs_paths(text: str, ignore_file_uri: bool = False) -> list[str]:
    if not text:
        return []
    pattern = _WINDOWS_ABS_PATH_IGNORE_FILE_URI_RE if ignore_file_uri else _WINDOWS_ABS_PATH_RE
    return pattern.findall(text)


def _sanitize_md_portable_value(val: str, fallback: str) -> str:
    """Impedisce che percorsi assoluti Windows vengano scritti dentro PROFILO_AZIENDA.md."""
    if _is_placeholder(val):
        return fallback
    s = str(val).strip()
    if _is_windows_abs_path(s):
        return fallback
    return s


def _display_profile_relpath(
    target_path: Path,
    user_root: Path = USER_ROOT,
    engine_root: Path = ENGINE_ROOT,
) -> str:
    """Restituisce un percorso leggibile per il Markdown generato."""
    resolved = Path(target_path).resolve()
    eng = Path(engine_root).resolve()
    usr = Path(user_root).resolve()
    try:
        return resolved.relative_to(eng).as_posix()
    except ValueError:
        pass
    try:
        return f"{usr.name}/{resolved.relative_to(usr).as_posix()}"
    except ValueError:
        pass
    return resolved.as_posix()


def _compute_procedura_link(output_md_path: Path, engine_root: Path = ENGINE_ROOT) -> str:
    """
    Calcola il link portabile verso Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md
    a partire dalla directory di PROFILO_AZIENDA.md (os.path.relpath o file:/// cross-drive).
    """
    procedura_md = Path(engine_root) / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda" / "PROCEDURA.md"
    if not procedura_md.exists():
        procedura_md = SCRIPT_DIR / "PROCEDURA.md"
    procedura_resolved = procedura_md.resolve()
    start_dir = Path(output_md_path).resolve().parent
    try:
        return Path(os.path.relpath(procedura_resolved, start=start_dir)).as_posix()
    except ValueError:
        return procedura_resolved.as_uri()


def load_profile(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    md_path: Path | None = None,
    auto_init: bool = False,
) -> dict:
    """Carica il file JSON del profilo aziendale (auto-inizializza da template v2.0 se assente)."""
    profile_path = Path(profile_path)
    template_path = Path(template_path)
    just_initialized = False

    if not profile_path.exists():
        is_default_target = profile_path.resolve() == DEFAULT_PROFILE_PATH.resolve()
        if (auto_init or is_default_target) and template_path.exists():
            profile_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(template_path, profile_path)
            just_initialized = True
        else:
            raise FileNotFoundError(f"Profilo aziendale non trovato: {profile_path}")

    with open(profile_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if just_initialized:
        effective_md = md_path
        if effective_md is None and profile_path.resolve() == DEFAULT_PROFILE_PATH.resolve():
            effective_md = DEFAULT_MD_PATH
        if effective_md is not None and not Path(effective_md).exists():
            generate_markdown(data, Path(effective_md), profile_path=profile_path)

    return data


def save_profile(data: dict, profile_path: Path = DEFAULT_PROFILE_PATH) -> None:
    """Salva atomicamente il profilo aziendale con backup .bak, blocco salvavita e aggiornamento meta v2."""
    profile_path = Path(profile_path)

    # Blocco Salvavita Anti-Svuotamento
    if not data or not isinstance(data, dict):
        raise ValueError("BLOCCO SALVAVITA: Tentativo di salvare un profilo vuoto o non valido.")
    if "anagrafica" not in data or "canali_comunicazione" not in data:
        raise ValueError("BLOCCO SALVAVITA: Mancano sezioni obbligatorie nel profilo aziendale.")

    # Blocco Sicurezza: zero segreti in chiaro in email_accounts
    _assert_no_secrets_in_email_accounts(data)

    # Aggiorna automaticamente meta.updated_at e meta.onboarding_status sui profili v2.0
    if _is_v2_profile(data):
        analysis = analyze_profile_status(data, profile_path=profile_path)
        _set_profile_meta_timestamps(data, analysis["overall_status"])

    profile_path.parent.mkdir(parents=True, exist_ok=True)

    # Crea backup .bak se il file originale esiste
    if profile_path.exists():
        backup_path = profile_path.with_suffix(".json.bak")
        shutil.copy2(profile_path, backup_path)

    # Scrittura atomica su file temporaneo
    temp_path = profile_path.with_suffix(".json.tmp")
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")

    os.replace(temp_path, profile_path)


# ============================================================================
# RIGENERAZIONE AUTOMATICA 1:1 DI PROFILO_AZIENDA.MD
# ============================================================================

def generate_markdown(
    profile: dict,
    output_md_path: Path = DEFAULT_MD_PATH,
    profile_path: Path | None = None,
    user_root: Path | None = None,
) -> str:
    """Genera e salva la rappresentazione Markdown 1:1 del profilo aziendale (v2.0 portabile, zero path assoluti Windows)."""
    output_md_path = Path(output_md_path)
    effective_profile_path = Path(profile_path) if profile_path else (output_md_path.parent / "profilo_azienda.json")
    effective_user_root = _resolve_effective_user_root(
        user_root=user_root,
        profile_path=effective_profile_path,
    )
    display_profile = _display_profile_relpath(effective_profile_path, user_root=effective_user_root, engine_root=ENGINE_ROOT)
    display_md = _display_profile_relpath(output_md_path, user_root=effective_user_root, engine_root=ENGINE_ROOT)
    procedura_link = _compute_procedura_link(output_md_path, engine_root=ENGINE_ROOT)

    meta = profile.get("meta") if isinstance(profile.get("meta"), dict) else {}
    anagrafica = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}
    canali = profile.get("canali_comunicazione") if isinstance(profile.get("canali_comunicazione"), dict) else {}
    software = profile.get("ecosistema_software") if isinstance(profile.get("ecosistema_software"), dict) else {}
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}

    schema_version = _get_schema_version(profile)
    profile_slug = str(meta.get("profile_slug") or "").strip()
    status = _get_onboarding_status(profile)
    updated_at = _get_updated_at(profile) or datetime.now().isoformat()[:19]

    if status == "COMPLETO":
        status_badge = "🟢 **`COMPLETO`**"
    elif status == "CONFIGURATO":
        status_badge = "🟢 **`CONFIGURATO`**"
    elif status == "NON CONFIGURATO":
        status_badge = "⚪ **`NON CONFIGURATO`**"
    else:
        status_badge = "🟡 **`PARTIAL`** *(Configurazione parziale - Alcuni canali da definire)*"

    def val_format(val, default="Da Configurare"):
        if _is_placeholder(val):
            return f"`{PLACEHOLDER}`", "⚪ " + default
        return f"`{val}`", "🟢 Definito"

    # 1. Anagrafica & Codici ATECO
    rs_val, rs_st = val_format(anagrafica.get("ragione_sociale"))
    fg_val, fg_st = val_format(anagrafica.get("forma_giuridica"))
    piva_val, piva_st = val_format(anagrafica.get("partita_iva"))
    cf_val, cf_st = val_format(anagrafica.get("codice_fiscale"))
    sdi_val, sdi_st = val_format(_extract_codice_sdi(profile))
    regime_raw = anagrafica.get("regime_fiscale")
    regime_val, regime_st = val_format(regime_raw)
    sede_val, sede_st = val_format(anagrafica.get("sede_legale"))
    rappr_val, rappr_st = val_format(anagrafica.get("rappresentante_legale"))

    ateco_items = _extract_ateco_list(profile)
    if ateco_items:
        ateco_rows = [
            "",
            "### Codici ATECO",
            "",
            "| Codice | Descrizione | Ruolo |",
            "| :--- | :--- | :--- |",
        ]
        for a in ateco_items:
            ateco_rows.append(f"| `{a['codice']}` | {a['descrizione'] or '—'} | `{a['ruolo']}` |")
        ateco_md = "\n".join(ateco_rows) + "\n"
    else:
        ateco_md = f"\n> **Codici ATECO**: `{PLACEHOLDER}`\n"

    # 2. Coordinate Bancarie & Altri Rapporti
    iban_items = _extract_iban_list(profile)
    if iban_items:
        iban_rows = [
            "| Etichetta | Banca | IBAN | BIC/SWIFT | ABI | CAB | CIN | N. Conto | Principale |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- | :---: |",
        ]
        for b in iban_items:
            iban_rows.append(
                f"| {b['etichetta'] or '—'} | {b['banca'] or '—'} | `{b['iban']}` | "
                f"{'`' + b['bic'] + '`' if b['bic'] else '—'} | "
                f"{'`' + b['abi'] + '`' if b['abi'] else '—'} | "
                f"{'`' + b['cab'] + '`' if b['cab'] else '—'} | "
                f"{'`' + b['cin'] + '`' if b['cin'] else '—'} | "
                f"{'`' + b['numero_conto'] + '`' if b['numero_conto'] else '—'} | "
                f"{'✅' if b.get('principale') else '—'} |"
            )
        iban_md = "\n".join(iban_rows)
    else:
        iban_md = f"> **Conti IBAN Principali**: `{PLACEHOLDER}`"

    altri_rapporti = _extract_altri_rapporti(profile)
    if altri_rapporti:
        altri_rows = [
            "",
            "### Altri Rapporti Finanziari / Postali",
            "",
            "| Tipo | Etichetta | Numero | Istituto | Note |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for r in altri_rapporti:
            altri_rows.append(
                f"| `{r['tipo']}` | {r['etichetta'] or '—'} | `{r['numero']}` | "
                f"{r['istituto'] or '—'} | {r['note'] or '—'} |"
            )
        altri_md = "\n".join(altri_rows) + "\n"
    else:
        altri_md = ""

    # 3. Canali di Comunicazione
    email_ord = canali.get("email_ordinaria") if isinstance(canali.get("email_ordinaria"), dict) else {}
    email_addr = _clean_str_or_placeholder(email_ord.get("indirizzo_primario"))
    if not _is_placeholder(email_ord.get("indirizzo_secondario")):
        email_addr += f" *(sec: {email_ord.get('indirizzo_secondario')})*"
    email_st = "🟢 **CONFIGURATO**" if email_ord.get("stato") == "CONFIGURATO" else f"⚪ **`{PLACEHOLDER}`**"

    pec = canali.get("pec") if isinstance(canali.get("pec"), dict) else {}
    pec_addr = _clean_str_or_placeholder(pec.get("indirizzo"))
    pec_st = "🟢 **CONFIGURATO**" if pec.get("stato") == "CONFIGURATO" and pec_addr != PLACEHOLDER else f"⚪ **`{PLACEHOLDER}`**"

    cal = canali.get("calendario_primario") if isinstance(canali.get("calendario_primario"), dict) else {}
    cal_acc = _clean_str_or_placeholder(cal.get("account"))
    cal_st = "🟢 **CONFIGURATO**" if cal.get("stato") == "CONFIGURATO" and cal_acc != PLACEHOLDER else f"⚪ **`{PLACEHOLDER}`**"

    tg = _extract_telegram_cfg(profile)
    tg_bot = _clean_str_or_placeholder(tg.get("bot_username"))
    tg_inbox = _sanitize_md_portable_value(tg.get("percorso_inbox"), fallback="runtime://inbox_telegram")
    tg_win = tg.get("finestra_raggruppamento_sec", 180)
    tg_users = _sanitize_md_portable_value(tg.get("users_file"), fallback="user://config/telegram_users.json")
    tg_strict = "ON" if tg.get("strict_mode") else "OFF"
    tg_st = "🟢 **CONFIGURATO**" if tg.get("stato") == "CONFIGURATO" else f"⚪ **`{PLACEHOLDER}`**"
    tg_details = f"Bot `{tg_bot}` · Inbox `{tg_inbox}` · Grouping `{tg_win}s` · Users `{tg_users}` · Strict `{tg_strict}`"

    raw_email_accounts = canali.get("email_accounts")
    email_accounts = raw_email_accounts if isinstance(raw_email_accounts, list) else []
    email_accounts_md = ""
    if email_accounts:
        rows = [
            "",
            "### Caselle Email & PEC Configurate (Metadati — Password nel Vault)",
            "",
            "| Alias | Indirizzo | Tipo | IMAP | SMTP | Default | Transport |",
            "| :--- | :--- | :--- | :--- | :--- | :---: | :--- |",
        ]
        for acc in email_accounts:
            if not isinstance(acc, dict):
                continue
            acc_alias = acc.get("alias", "")
            acc_email = acc.get("email", "")
            acc_tipo = acc.get("tipo", "standard")
            if acc.get("stato") == "DISABILITATO":
                acc_tipo = f"{acc_tipo} *(disabilitato)*"
            imap_host = acc.get("imap_host", "")
            imap_port = acc.get("imap_port", 993)
            imap_ssl = acc.get("imap_ssl", imap_port == 993)
            imap_str = f"`{imap_host}:{imap_port} ({'SSL' if imap_ssl else 'STARTTLS'})`" if imap_host else "—"
            smtp_host = acc.get("smtp_host") or imap_host
            smtp_port = acc.get("smtp_port", 465)
            smtp_ssl = acc.get("smtp_ssl", smtp_port == 465)
            smtp_str = f"`{smtp_host}:{smtp_port} ({'SSL' if smtp_ssl else 'STARTTLS'})`" if smtp_host else "—"
            default_str = "✅" if acc.get("is_default") else "—"
            transport_str = f"`{acc.get('transport', 'auto')}`"
            rows.append(
                f"| `{acc_alias}` | `{acc_email}` | `{acc_tipo}` | {imap_str} | {smtp_str} | {default_str} | {transport_str} |"
            )
        email_accounts_md = "\n".join(rows) + "\n"

    # 4. Ecosistema Software
    gestionale = _clean_str_or_placeholder(
        software.get("gestionale") if not _is_placeholder(software.get("gestionale")) else software.get("software_fatturazione_gestionale")
    )
    crm = _clean_str_or_placeholder(software.get("crm"))
    home_banking = _clean_str_or_placeholder(software.get("home_banking"))
    formati = (
        software.get("formati_preferiti")
        or software.get("formato_fatture")
        or software.get("tracciati_preferiti")
        or list(DEFAULT_FORMATI_PREFERITI)
    )
    formati_str = ", ".join(f"`{t}`" for t in formati) if isinstance(formati, list) else f"`{formati}`"

    # 5. Archivi & Integrazioni
    manifest_archivi = _sanitize_md_portable_value(archivi.get("manifest_archivi"), fallback="user://archivi/manifest.json")
    rubrica_raw_path, rubrica_ok = _extract_rubrica_info(profile)
    rubrica_path = _sanitize_md_portable_value(rubrica_raw_path, fallback="user://archivi/rubrica_contatti.json" if rubrica_ok else PLACEHOLDER)
    rubrica_st = "🟢 **CONFIGURATO**" if rubrica_ok else f"⚪ **`{PLACEHOLDER}`**"
    sql_raw_path, sql_ok = _extract_sqlite_info(profile)
    sql_path = _sanitize_md_portable_value(sql_raw_path, fallback="user://data/archivio_backoffice.sqlite" if sql_ok else PLACEHOLDER)
    sql_st = "🟢 **CONFIGURATO**" if sql_ok else f"⚪ **`{PLACEHOLDER}`**"

    bacheca = _extract_bacheca_cfg(profile)
    bacheca_backend = bacheca.get("backend", "gdrive")
    if bacheca_backend == "local":
        bacheca_target = _sanitize_md_portable_value(
            bacheca.get("local_folder_path"),
            fallback="config/local_machine.json (backend locale)",
        )
    else:
        bacheca_target = bacheca.get("drive_folder_id") or bacheca.get("drive_folder_name") or "BackOffice_Bacheca"
    bacheca_st = "🟢 **CONFIGURATO**" if bacheca.get("stato") == "CONFIGURATO" else f"⚪ **`{PLACEHOLDER}`**"

    raw_work_sources = archivi.get("work_sources")
    work_sources = [ws for ws in raw_work_sources if isinstance(ws, dict)] if isinstance(raw_work_sources, list) else []
    if work_sources:
        ws_rows = [
            "",
            "### Sorgenti Documentali Cloud (`work_sources`)",
            "",
            "| ID | Etichetta | Cartella Drive | Max MB | Profilo Estensioni | Stato Remoto |",
            "| :--- | :--- | :--- | :---: | :--- | :--- |",
        ]
        for ws in work_sources:
            ws_id = _sanitize_md_portable_value(ws.get("id"), fallback="—")
            ws_label = _sanitize_md_portable_value(ws.get("label"), fallback="—")
            remote_name = _sanitize_md_portable_value(ws.get("remote_folder_name"), fallback="")
            remote_id = _sanitize_md_portable_value(ws.get("remote_folder_id"), fallback="")
            if remote_name and remote_id:
                drive_col = f"`{remote_name}` (`{remote_id}`)"
            elif remote_name:
                drive_col = f"`{remote_name}`"
            elif remote_id:
                drive_col = f"`{remote_id}`"
            else:
                drive_col = "—"
            max_mb_raw = ws.get("max_file_mb")
            if isinstance(max_mb_raw, (int, float)) and not isinstance(max_mb_raw, bool):
                max_mb_val = int(max_mb_raw) if float(max_mb_raw).is_integer() else max_mb_raw
                max_mb_str = f"`{max_mb_val} MB`"
            else:
                max_mb_str = "—"
            ext_prof_raw = _sanitize_md_portable_value(ws.get("extensions_profile"), fallback="")
            ext_prof_str = f"`{ext_prof_raw}`" if ext_prof_raw else "—"
            stato_remoto = "🟢 **CONFIGURATO**" if remote_id else "🟡 **PENDENTE**"
            ws_rows.append(
                f"| `{ws_id}` | {ws_label} | {drive_col} | {max_mb_str} | {ext_prof_str} | {stato_remoto} |"
            )
        work_sources_md = "\n".join(ws_rows) + "\n"
    else:
        work_sources_md = (
            "\n> **Sorgenti Documentali Cloud**: Nessuna sorgente documentale cloud configurata "
            "(usa SYS-007 / drive_mirror_setup.py)\n"
        )

    android_cfg = _extract_android_cfg(profile)
    android_md = ""
    if android_cfg:
        a_brand = _sanitize_md_portable_value(android_cfg.get("brand"), fallback="")
        a_model = _sanitize_md_portable_value(android_cfg.get("model"), fallback="")
        a_ver = _sanitize_md_portable_value(android_cfg.get("android_version"), fallback="")
        a_disp = " ".join(p for p in (a_brand, a_model) if p).strip() or "Smartphone Android"
        if a_ver:
            a_disp += f" *(Android `{a_ver}`)*"
        a_stato_raw = str(android_cfg.get("stato") or "CONFIGURATO").upper()
        a_stato_badge = "🟢 **CONFIGURATO**" if a_stato_raw == "CONFIGURATO" else "⚪ **DISABILITATO**"
        a_mode = _sanitize_md_portable_value(android_cfg.get("connection_mode"), fallback="—")
        a_trans = _sanitize_md_portable_value(android_cfg.get("transport"), fallback="—")
        a_port = android_cfg.get("tcpip_port", 5555)
        a_ep = _sanitize_md_portable_value(android_cfg.get("last_endpoint"), fallback="—")
        a_usb = _sanitize_md_portable_value(android_cfg.get("usb_serial"), fallback="")
        a_notes = _sanitize_md_portable_value(android_cfg.get("notes"), fallback="")
        a_hint = _sanitize_md_portable_value(android_cfg.get("tool_hint"), fallback=DEFAULT_ANDROID_TOOL_HINT)
        a_skill = _sanitize_md_portable_value(android_cfg.get("skill_ref"), fallback=DEFAULT_ANDROID_SKILL_REF)
        a_rows = [
            "",
            "### 📱 Smartphone Android Collegato",
            "",
            "| Campo | Valore |",
            "| :--- | :--- |",
            f"| **Dispositivo** | {a_disp} |",
            f"| **Stato** | {a_stato_badge} |",
            f"| **Modalità / Trasporto** | `{a_mode}` · `{a_trans}` *(porta `{a_port}`)* |",
            f"| **Ultimo Endpoint** | `{a_ep}` |",
        ]
        if a_usb:
            a_rows.append(f"| **Seriale USB** | `{a_usb}` |")
        if android_cfg.get("is_samsung"):
            a_rows.append(
                "| **Nota Samsung** | One UI: se la porta wireless rifiuta la connessione, verifica **Blocco automatico** disattivato e collega USB 5–10s (`enable-tcpip`) |"
            )
        if a_notes:
            a_rows.append(f"| **Note** | {a_notes} |")
        a_rows.append(f"| **Come utilizzarlo** | `{a_hint}` *(Skill: `{a_skill}`)* |")
        android_md = "\n".join(a_rows) + "\n"

    # 6. Mount & Storage Portabili (mai scrivere path assoluti Windows nel Markdown)
    work_dir_resolved = get_work_dir(user_root=effective_user_root, engine_root=ENGINE_ROOT)
    work_configured = (work_dir_resolved is not None) or (_extract_cartella_lavoro(profile) != PLACEHOLDER)
    work_st = "🟢 **CONFIGURATO** *(locale)*" if work_configured else "⚪ **Non configurato** *(`local-paths set`)*"

    video_dir_resolved = get_video_dir(user_root=effective_user_root, engine_root=ENGINE_ROOT)
    video_st = "🟢 **CONFIGURATO** *(locale, no cloud)*" if video_dir_resolved is not None else "⚪ **Non configurato** *(chiesto al 1° video)*"

    nas_dir_resolved = get_nas_dir(user_root=effective_user_root, engine_root=ENGINE_ROOT)
    nas_legacy = _extract_nas_cfg(profile)
    nas_legacy_path = _clean_str_or_placeholder(nas_legacy.get("percorso") or nas_legacy.get("percorso_radice"))
    nas_configured = (nas_dir_resolved is not None) or (nas_legacy.get("stato") == "CONFIGURATO" and nas_legacy_path != PLACEHOLDER)
    nas_st = "🟢 **CONFIGURATO** *(opzionale)*" if nas_configured else "⚪ **Opzionale** *(non attivo)*"

    slug_line = f"\n> 🪪 **Profile Slug**: `{profile_slug}`  " if profile_slug else ""

    # Eventuale sezione legacy consulenti solo se presente in profili v1 non ancora migrati
    legacy_consulenti_md = ""
    if not _is_v2_profile(profile):
        consulenti = profile.get("consulenti_e_partner")
        if isinstance(consulenti, dict) and consulenti:
            comm = consulenti.get("commercialista", {})
            if isinstance(comm, dict) and not _is_placeholder(comm.get("email")):
                comm_val = str(comm.get("studio", PLACEHOLDER)).strip()
                ref = str(comm.get("referente", "")).strip()
                ref_part = f"{ref} - " if ref else ""
                comm_val += f" ({ref_part}`{comm.get('email')}`)"
                legacy_consulenti_md = (
                    "\n---\n\n"
                    "## 👥 Consulenti & Partner (Legacy v1 — migrare in `archivi/rubrica_contatti.json`)\n\n"
                    "| Ruolo | Studio / Referente | Contatto |\n"
                    "| :--- | :--- | :--- |\n"
                    f"| **Commercialista** | {comm_val} | `{comm.get('email')}` |\n"
                )

    content = f"""# 🏢 PROFILO AZIENDALE & CONFIGURAZIONE HARNESS (ANTIGRAVITY 2.0)

> 📍 **File Sorgente Dati**: `{display_profile}`  
> 📐 **Schema Version**: `{schema_version}`{slug_line}
> 🏷️ **Procedura di Riferimento**: [`Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md`]({procedura_link}) (`SYS-000`)  
> 🕒 **Ultimo Aggiornamento**: `{updated_at}`  
> 📊 **Stato Onboarding**: {status_badge}

---

## 1. 🏛️ Anagrafica & Dati Fiscali

| Campo | Valore Registrato | Stato / Validazione |
| :--- | :--- | :--- |
| **Ragione Sociale** | {rs_val} | {rs_st} |
| **Forma Giuridica** | {fg_val} | {fg_st} |
| **Partita IVA** | {piva_val} | {piva_st} |
| **Codice Fiscale** | {cf_val} | {cf_st} |
| **Codice SDI** | {sdi_val} | {sdi_st} |
| **Regime Fiscale** | {regime_val} | {regime_st} |
| **Sede Legale** | {sede_val} | {sede_st} |
| **Rappresentante Legale** | {rappr_val} | {rappr_st} |
{ateco_md}
---

## 2. 🏦 Coordinate Bancarie & Rapporti Finanziari

{iban_md}
{altri_md}
---

## 3. 📡 Canali di Comunicazione

| Canale | Tipologia / Dettagli | Indirizzo / Riferimento | Stato Operativo |
| :--- | :--- | :--- | :--- |
| **Email Ordinaria** | `{_clean_str_or_placeholder(email_ord.get('tipo'))}` | `{email_addr}` | {email_st} |
| **PEC (Posta Certificata)** | `{_clean_str_or_placeholder(pec.get('provider'))}` | `{pec_addr}` | {pec_st} |
| **Calendario Primario** | `{_clean_str_or_placeholder(cal.get('tipo'))}` | `{cal_acc}` | {cal_st} |
| **Telegram** | `{tg_details}` | `{tg_bot}` | {tg_st} |
{email_accounts_md}
---

## 4. 💻 Ecosistema Software & Formati Preferiti

| Componente | Valore Attuale | Note |
| :--- | :--- | :--- |
| **Gestionale** | `{gestionale}` | Fatturazione / contabilità |
| **CRM** | `{crm}` | Gestione clienti e trattative |
| **Home Banking / CBI** | `{home_banking}` | Flussi `SEPA_pain.001.001.03` |
| **Formati Preferiti** | {formati_str} | Standard AgID / ISO 20022 |

---

## 5. 🗄️ Archivi & Integrazioni

| Risorsa | Riferimento / Target | Modalità / Note | Stato Operativo |
| :--- | :--- | :--- | :--- |
| **Manifest Archivi** | `{manifest_archivi}` | Indice canonico archivi utente | 🟢 **CONFIGURATO** |
| **Rubrica Contatti** | `{rubrica_path}` | Rubrica strutturata contatti | {rubrica_st} |
| **Database SQLite Primario** | `{sql_path}` | Registro SQLite live | {sql_st} |
| **Bacheca Agenti** | `{bacheca_backend}: {bacheca_target}` | Scambio messaggi/asset Locale ↔ Remoto | {bacheca_st} |
{work_sources_md}{android_md}
---

## 6. 📁 Mount & Storage Portabili (Zero Path Assoluti di Macchina)

> 🔒 I percorsi assoluti di macchina non sono mai memorizzati nel profilo tracciato su Git: vivono esclusivamente in `config/local_machine.json` (`gitignored`) o tramite variabili d'ambiente `BACKOFFICE_WORK_DIR` / `BACKOFFICE_VIDEO_DIR` / `BACKOFFICE_NAS_DIR` / `BACKOFFICE_SCANSIONI_DIR`.

| Mount Logico | Gestione / Risoluzione | Note | Stato Operativo |
| :--- | :--- | :--- | :--- |
| **`work://`** | `config/local_machine.json` (`paths.cartella_documenti_lavoro`) | Gestito localmente (gitignored, portabile via `BACKOFFICE_WORK_DIR` / Drive Mirror) | {work_st} |
| **`video://`** | `config/local_machine.json` (`paths.cartella_video`) | Cartella locale dedicata ai video (intermedi e definitivi), mai sincronizzata su Drive/cloud | {video_st} |
| **`nas://`** | `config/local_machine.json` (`paths.archivio_nas`) | Opzionale, gestito in `config/local_machine.json` (non obbligatorio) | {nas_st} |
| **`runtime://`** | `<USER_ROOT>/runtime/` (`bozze_email/`, `inbox_telegram/`) | Cartella runtime locale gitignored | 🟢 **ATTIVO** |
{legacy_consulenti_md}
---

## 7. 🛠️ Come Aggiornare Questo Profilo (`SYS-000`)

Il profilo aziendale (`schema_version: 2.0`) è la fonte di verità unica utilizzata da tutti gli agenti di back-office per compilare preventivi, verificare fatture, gestire bonifici e indirizzare le comunicazioni.

```powershell
# Aggiornamento IBAN principale con validazione automatica (CIN + Modulo 97)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field coordinate_bancarie.iban_principali[0].iban --value "IT60X0542811101000000123456"

# Aggiornamento Partita IVA con validazione ministeriale
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field anagrafica.partita_iva --value "02468135799"

# Configurazione PEC
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field canali_comunicazione.pec.indirizzo --value "amm@pec.azienda.it"

# Configurazione mount locali di macchina (gitignored in config/local_machine.json)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py local-paths show
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py local-paths set --field cartella_documenti_lavoro --value "<PERCORSO_LAVORO>"

# Ispezione profilo corrente e diagnostica canali
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py show
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py status
```
> 🔄 **Sincronizzazione Automatica**: Ogni comando `set` valida matematicamente i dati critici, aggiorna `{display_profile}` e rigenera istantaneamente questo file `{display_md}`.
"""
    output_md_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_md_path, "w", encoding="utf-8") as f:
        f.write(content)
    return content


render_profilo_md = generate_markdown


# ============================================================================
# DIAGNOSTICA STATUS & PERCENTUALE ONBOARDING
# ============================================================================

def analyze_profile_status(
    profile: dict,
    user_root: Path | None = None,
    profile_path: Path | None = None,
) -> dict:
    """Analizza dettagliatamente la completezza del profilo aziendale (v2.0 + tolleranza v1.0 + local_machine.json)."""
    anagrafica = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}
    canali = profile.get("canali_comunicazione") if isinstance(profile.get("canali_comunicazione"), dict) else {}
    fonti = profile.get("fonti_dati_percorsi") if isinstance(profile.get("fonti_dati_percorsi"), dict) else {}
    storage = profile.get("storage_e_percorsi") if isinstance(profile.get("storage_e_percorsi"), dict) else {}
    software = profile.get("ecosistema_software") if isinstance(profile.get("ecosistema_software"), dict) else {}
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}
    percorsi = profile.get("percorsi_locali") if isinstance(profile.get("percorsi_locali"), dict) else {}

    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)

    def is_set(val):
        return not _is_placeholder(val)

    # Bacheca (v2-first + fallback v1)
    bacheca_candidates = [
        archivi.get("bacheca_agenti") if isinstance(archivi.get("bacheca_agenti"), dict) else {},
        storage.get("bacheca_agenti") if isinstance(storage.get("bacheca_agenti"), dict) else {},
        fonti.get("bacheca_agenti") if isinstance(fonti.get("bacheca_agenti"), dict) else {},
    ]
    bacheca_ok = any(
        bc.get("stato") == "CONFIGURATO"
        and (
            is_set(bc.get("drive_folder_id"))
            or is_set(bc.get("drive_folder_name"))
            or is_set(bc.get("local_folder_path"))
            or is_set(bc.get("backend"))
        )
        for bc in bacheca_candidates
    )

    email_accounts_raw = canali.get("email_accounts")
    email_accounts = email_accounts_raw if isinstance(email_accounts_raw, list) else []
    has_configured_standard_email = any(
        isinstance(acc, dict)
        and acc.get("stato", "CONFIGURATO") == "CONFIGURATO"
        and acc.get("tipo", "standard") == "standard"
        and is_set(acc.get("email"))
        and is_set(acc.get("imap_host"))
        for acc in email_accounts
    )
    has_configured_pec_email = any(
        isinstance(acc, dict)
        and acc.get("stato", "CONFIGURATO") == "CONFIGURATO"
        and acc.get("tipo") == "pec"
        and is_set(acc.get("email"))
        and is_set(acc.get("imap_host"))
        for acc in email_accounts
    )

    iban_items = _extract_iban_list(profile)
    sdi_val = _extract_codice_sdi(profile)
    _, rubrica_ok = _extract_rubrica_info(profile)
    _, sqlite_ok = _extract_sqlite_info(profile)

    # Mount locali via workspace_paths (config/local_machine.json + env + fallback profilo)
    work_dir_path = get_work_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    nas_dir_path = get_nas_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    scansioni_dir_path = get_scansioni_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)

    work_dir_ok = (work_dir_path is not None) or (_extract_cartella_lavoro(profile) != PLACEHOLDER)

    nas_cfg = _extract_nas_cfg(profile)
    nas_ok = (nas_dir_path is not None) or (
        nas_cfg.get("stato") == "CONFIGURATO"
        and (is_set(nas_cfg.get("percorso")) or is_set(nas_cfg.get("percorso_radice")))
    )

    scans_cfg = _extract_scansioni_cfg(profile)
    scans_ok = (scansioni_dir_path is not None) or (
        scans_cfg.get("stato") == "CONFIGURATO" and is_set(scans_cfg.get("percorso"))
    )

    tg_cfg = _extract_telegram_cfg(profile)
    tg_ok = tg_cfg.get("stato") == "CONFIGURATO"

    android_cfg = _extract_android_cfg(profile)
    android_ok = bool(android_cfg and str(android_cfg.get("stato") or "").upper() == "CONFIGURATO")

    domain_checks = {
        "ragione_sociale": is_set(anagrafica.get("ragione_sociale")),
        "partita_iva": is_set(anagrafica.get("partita_iva")),
        "codice_fiscale": is_set(anagrafica.get("codice_fiscale")),
        "sede_legale": is_set(anagrafica.get("sede_legale")),
        "sdi": is_set(sdi_val),
        "iban": len(iban_items) > 0,
        "email_ordinaria": (
            canali.get("email_ordinaria", {}).get("stato") == "CONFIGURATO"
            and is_set(canali.get("email_ordinaria", {}).get("indirizzo_primario"))
        ) or has_configured_standard_email,
        "pec": (
            canali.get("pec", {}).get("stato") == "CONFIGURATO"
            and is_set(canali.get("pec", {}).get("indirizzo"))
        ) or has_configured_pec_email,
        "calendario": (
            canali.get("calendario_primario", {}).get("stato") == "CONFIGURATO"
            and is_set(canali.get("calendario_primario", {}).get("account"))
        ),
        "rubrica": rubrica_ok,
        "work_dir": work_dir_ok,
        "nas": nas_ok,
        "scansioni": scans_ok,
        "telegram": tg_ok,
        "sqlite_db": sqlite_ok,
        "bacheca_agenti": bacheca_ok,
        "gestionale": is_set(software.get("gestionale")) or is_set(software.get("software_fatturazione_gestionale")),
        "smartphone_android": android_ok,
    }

    critical_keys = ["ragione_sociale", "partita_iva", "iban", "email_ordinaria"]
    critical_ok = all(domain_checks[k] for k in critical_keys)

    # `nas` e `scansioni` sono opzionali (`null` non è mai errore né warning critico)
    core_keys = [k for k in domain_checks if k not in OPTIONAL_DOMAINS]
    total_keys = len(core_keys)
    configured_count = sum(1 for k in core_keys if domain_checks[k])
    percentage = round((configured_count / total_keys) * 100, 1)

    if percentage == 100:
        overall_status = "COMPLETO"
    elif percentage >= 80 and critical_ok:
        overall_status = "CONFIGURATO"
    elif configured_count == 0:
        overall_status = "NON CONFIGURATO"
    else:
        overall_status = "PARTIAL"

    missing_domains = [k for k in core_keys if not domain_checks[k]]
    optional_unconfigured = [k for k in OPTIONAL_DOMAINS if not domain_checks[k]]

    return {
        "schema_version": _get_schema_version(profile),
        "overall_status": overall_status,
        "completion_percentage": percentage,
        "configured_count": configured_count,
        "total_domains": total_keys,
        "critical_configured": critical_ok,
        "domain_checks": domain_checks,
        "missing_domains": missing_domains,
        "optional_domains": list(OPTIONAL_DOMAINS),
        "optional_unconfigured": optional_unconfigured,
        "local_mounts": {
            "work_dir": str(work_dir_path) if work_dir_path is not None else None,
            "nas_dir": str(nas_dir_path) if nas_dir_path is not None else None,
            "scansioni_dir": str(scansioni_dir_path) if scansioni_dir_path is not None else None,
        },
        "anagrafica": anagrafica,
        "coordinate_bancarie": {
            "iban_principali": iban_items,
            "altri_rapporti": _extract_altri_rapporti(profile),
        },
        "canali": canali,
        "archivi": archivi,
        "percorsi_locali": percorsi,
        "fonti": fonti,
        "software": software,
        "consulenti": profile.get("consulenti_e_partner", {}),
        "_profile": profile,
    }


def format_status_report(analysis: dict) -> str:
    """Formatta il report di stato a 2 sezioni (Utente / Installatore + Diagnostica Tecnica)."""
    p = analysis
    anagrafica = p["anagrafica"]
    canali = p["canali"]
    checks = p["domain_checks"]
    profile_ref = p.get("_profile") or {
        "anagrafica": anagrafica,
        "coordinate_bancarie": p.get("coordinate_bancarie", {}),
        "canali_comunicazione": canali,
        "archivi_e_integrazioni": p.get("archivi", {}),
        "percorsi_locali": p.get("percorsi_locali", {}),
        "fonti_dati_percorsi": p.get("fonti", {}),
    }

    if p["overall_status"] == "COMPLETO":
        badge = "🟢 COMPLETO"
    elif p["overall_status"] == "CONFIGURATO":
        badge = "🟢 CONFIGURATO"
    elif p["overall_status"] == "NON CONFIGURATO":
        badge = "⚪ NON CONFIGURATO"
    else:
        badge = "🟡 PARTIAL"

    sdi_val = _extract_codice_sdi(profile_ref)
    ateco_list = _extract_ateco_list(profile_ref)
    iban_list = _extract_iban_list(profile_ref)
    altri_list = _extract_altri_rapporti(profile_ref)

    sec1 = []
    sec1.append("================================================================================")
    sec1.append(" 🏛️ SEZIONE 1: RIEPILOGO PROFILO AZIENDALE (UTENTE & INSTALLATORE)")
    sec1.append("================================================================================")
    sec1.append(f"Schema Version   : {p.get('schema_version', SCHEMA_VERSION_CURRENT)}")
    sec1.append(f"Stato Onboarding : {badge} ({p['completion_percentage']}% - {p['configured_count']}/{p['total_domains']} domini attivi)")
    sec1.append(f"Ragione Sociale  : {_clean_str_or_placeholder(anagrafica.get('ragione_sociale'))}")
    sec1.append(f"Partita IVA      : {_clean_str_or_placeholder(anagrafica.get('partita_iva'))}")
    sec1.append(f"Codice Fiscale   : {_clean_str_or_placeholder(anagrafica.get('codice_fiscale'))}")
    sec1.append(f"Codice SDI       : {sdi_val}")
    for a in ateco_list:
        label = "ATECO Primario  " if a["ruolo"] == "primario" else "ATECO Secondario"
        desc = f" - {a['descrizione']}" if a["descrizione"] else ""
        sec1.append(f"{label} : {a['codice']}{desc}")

    if iban_list:
        primary_bank = next((b for b in iban_list if b.get("principale")), iban_list[0])
        sec1.append(f"IBAN Principale  : {primary_bank['iban']}")
        if primary_bank.get("banca"):
            abi_cab = f" (ABI {primary_bank.get('abi', '')} CAB {primary_bank.get('cab', '')})" if primary_bank.get("abi") else ""
            sec1.append(f"Banca d'Appoggio : {primary_bank['banca']}{abi_cab}")
    else:
        sec1.append(f"IBAN Principale  : {PLACEHOLDER}")

    for rap in altri_list:
        sec1.append(f"{rap['etichetta']:<16} : {rap['numero']}")

    sec1.append("--------------------------------------------------------------------------------")
    sec1.append("Canali e Fonti:")
    sec1.append(f"  • Email Ordinaria : {'🟢 ATTIVA' if checks['email_ordinaria'] else '⚪ NON CONFIGURATA'} ({canali.get('email_ordinaria', {}).get('indirizzo_primario', '')})")
    sec1.append(f"  • PEC Aziendale   : {'🟢 ATTIVA' if checks['pec'] else '⚪ NON CONFIGURATA'} ({canali.get('pec', {}).get('indirizzo', '')})")
    email_accounts = canali.get("email_accounts") if isinstance(canali.get("email_accounts"), list) else []
    if email_accounts:
        acc_labels = [
            f"{a.get('alias', '?')}{'*' if a.get('is_default') else ''}"
            for a in email_accounts
            if isinstance(a, dict)
        ]
        sec1.append(f"  • Account IMAP/SMTP: 🟢 {len(acc_labels)} registrati ({', '.join(acc_labels)})")
    sec1.append(f"  • Calendario      : {'🟢 ATTIVO' if checks['calendario'] else '⚪ NON CONFIGURATO'} ({canali.get('calendario_primario', {}).get('account', '')})")
    sec1.append(f"  • Rubrica Contatti: {'🟢 ATTIVA' if checks['rubrica'] else '⚪ NON CONFIGURATA'}")
    sec1.append(f"  • Cartella Lavoro : {'🟢 CONFIGURATA' if checks.get('work_dir') else '⚪ NON CONFIGURATA'}")
    sec1.append(f"  • Archivio NAS    : {'🟢 COLLEGATO' if checks['nas'] else '⚪ OPZIONALE (non configurato)'}")
    sec1.append(f"  • Inbox Scansioni : {'🟢 ATTIVA' if checks['scansioni'] else '⚪ OPZIONALE (non configurata)'}")
    sec1.append(f"  • Cassetto Telegram: {'🟢 ATTIVO' if checks['telegram'] else '⚪ NON CONFIGURATO'}")
    sec1.append(f"  • Database SQLite : {'🟢 ATTIVO' if checks['sqlite_db'] else '⚪ NON CONFIGURATO'}")
    sec1.append(f"  • Bacheca Agenti  : {'🟢 ATTIVA' if checks['bacheca_agenti'] else '⚪ NON CONFIGURATA'}")
    android_cfg = _extract_android_cfg(profile_ref)
    if android_cfg:
        a_label = " ".join(p for p in (android_cfg.get("brand"), android_cfg.get("model")) if p).strip() or "Android"
        a_mode = android_cfg.get("connection_mode") or android_cfg.get("transport") or "—"
        a_ep = f" ({android_cfg.get('last_endpoint')})" if android_cfg.get("last_endpoint") else ""
        a_st_txt = "🟢 ATTIVO" if checks.get("smartphone_android") else "⚪ DISABILITATO"
        sec1.append(f"  • Smartphone Android: {a_st_txt} ({a_label}, {a_mode}{a_ep})")

    consulenti = p.get("consulenti", {})
    comm = consulenti.get("commercialista", {}) if isinstance(consulenti, dict) else {}
    if isinstance(comm, dict) and not _is_placeholder(comm.get("email")):
        sec1.append(f"  • Commercialista  : 🟢 ATTIVO ({comm.get('studio', '')} - {comm.get('email')})")

    sec2 = []
    sec2.append("\n================================================================================")
    sec2.append(" 🔍 SEZIONE 2: DIAGNOSTICA TECNICA & DISCOVERY LAZY-ONBOARDING")
    sec2.append("================================================================================")
    if not p["missing_domains"]:
        sec2.append("Tutti i canali e le fonti dati aziendali sono configurati al 100%.")
    else:
        sec2.append(f"Rilevati {len(p['missing_domains'])} canali o risorse non ancora collegati:")
        for dom in p["missing_domains"]:
            sec2.append(f"  [!] Dominio '{dom}': mancante. Trigger Lazy-Discovery pronto.")

        sec2.append("\nSuggerimenti rapidi per completare il setup via CLI:")
        if not checks["iban"]:
            sec2.append('  python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field coordinate_bancarie.iban_principali[0].iban --value "<IBAN_AZIENDA>"')
        if not checks["partita_iva"]:
            sec2.append('  python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field anagrafica.partita_iva --value "<PARTITA_IVA>"')
        if not checks["pec"]:
            sec2.append('  python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field canali_comunicazione.pec.indirizzo --value "<INDIRIZZO_PEC>"')
        if not checks["rubrica"]:
            sec2.append('  python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field archivi_e_integrazioni.rubrica_contatti --value "user://archivi/rubrica_contatti.json"')
        if not checks.get("work_dir"):
            sec2.append('  python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py local-paths set --field cartella_documenti_lavoro --value "<PERCORSO_DOCUMENTI>"')
        if not checks["bacheca_agenti"]:
            sec2.append('  python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field archivi_e_integrazioni.bacheca_agenti.drive_folder_name --value "BackOffice_Bacheca"')

    sec2.append("================================================================================")
    return "\n".join(sec1 + sec2)


def format_profile_show(
    profile: dict,
    user_root: Path | None = None,
    profile_path: Path | None = None,
) -> str:
    """Formatta la vista leggibile del comando `show` per tutte le sezioni del profilo."""
    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    meta = profile.get("meta") if isinstance(profile.get("meta"), dict) else {}
    anag = profile.get("anagrafica") if isinstance(profile.get("anagrafica"), dict) else {}
    canali = profile.get("canali_comunicazione") if isinstance(profile.get("canali_comunicazione"), dict) else {}
    sw = profile.get("ecosistema_software") if isinstance(profile.get("ecosistema_software"), dict) else {}
    archivi = profile.get("archivi_e_integrazioni") if isinstance(profile.get("archivi_e_integrazioni"), dict) else {}

    lines = [
        "================================================================================",
        f" 📋 PROFILO AZIENDALE (schema v{_get_schema_version(profile)})",
        "================================================================================",
        f"Slug             : {meta.get('profile_slug') or '—'}",
        f"Onboarding       : {_get_onboarding_status(profile)}",
        f"Aggiornato       : {_get_updated_at(profile) or '—'}",
        "",
        "[ANAGRAFICA]",
        f"  Ragione Sociale: {_clean_str_or_placeholder(anag.get('ragione_sociale'))}",
        f"  Forma Giuridica: {_clean_str_or_placeholder(anag.get('forma_giuridica'))}",
        f"  Partita IVA    : {_clean_str_or_placeholder(anag.get('partita_iva'))}",
        f"  Codice Fiscale : {_clean_str_or_placeholder(anag.get('codice_fiscale'))}",
        f"  Codice SDI     : {_extract_codice_sdi(profile)}",
        f"  Regime Fiscale : {_clean_str_or_placeholder(anag.get('regime_fiscale'))}",
        f"  Sede Legale    : {_clean_str_or_placeholder(anag.get('sede_legale'))}",
        f"  Rappresentante : {_clean_str_or_placeholder(anag.get('rappresentante_legale'))}",
    ]
    ateco_items = _extract_ateco_list(profile)
    if ateco_items:
        for a in ateco_items:
            lines.append(f"  ATECO ({a['ruolo']}): {a['codice']} - {a['descrizione']}")
    else:
        lines.append(f"  Codici ATECO   : {PLACEHOLDER}")

    lines.append("")
    lines.append("[COORDINATE BANCARIE]")
    iban_items = _extract_iban_list(profile)
    if iban_items:
        for b in iban_items:
            star = "*" if b.get("principale") else " "
            lines.append(f"  {star} {b['iban']} | {b['banca'] or '—'} | BIC: {b['bic'] or '—'} | {b['etichetta'] or '—'}")
    else:
        lines.append(f"  IBAN Principali: {PLACEHOLDER}")
    for r in _extract_altri_rapporti(profile):
        lines.append(f"  - {r['etichetta']} ({r['tipo']}): {r['numero']} [{r['istituto'] or '—'}]")

    lines.append("")
    lines.append("[CANALI DI COMUNICAZIONE]")
    eo = canali.get("email_ordinaria", {}) if isinstance(canali.get("email_ordinaria"), dict) else {}
    pec = canali.get("pec", {}) if isinstance(canali.get("pec"), dict) else {}
    cal = canali.get("calendario_primario", {}) if isinstance(canali.get("calendario_primario"), dict) else {}
    tg = _extract_telegram_cfg(profile)
    lines.append(f"  Email Ordinaria: {_clean_str_or_placeholder(eo.get('indirizzo_primario'))} [{eo.get('stato', PLACEHOLDER)}]")
    lines.append(f"  PEC            : {_clean_str_or_placeholder(pec.get('indirizzo'))} [{pec.get('stato', PLACEHOLDER)}]")
    lines.append(f"  Calendario     : {_clean_str_or_placeholder(cal.get('account'))} [{cal.get('stato', PLACEHOLDER)}]")
    lines.append(f"  Telegram       : {_clean_str_or_placeholder(tg.get('bot_username'))} [{tg.get('stato', PLACEHOLDER)}]")
    accs = canali.get("email_accounts") if isinstance(canali.get("email_accounts"), list) else []
    if accs:
        lines.append(f"  Email Accounts : {len(accs)} ({', '.join(str(a.get('alias', '?')) for a in accs if isinstance(a, dict))})")

    lines.append("")
    lines.append("[ECOSISTEMA SOFTWARE]")
    lines.append(f"  Gestionale     : {_clean_str_or_placeholder(sw.get('gestionale') or sw.get('software_fatturazione_gestionale'))}")
    lines.append(f"  CRM            : {_clean_str_or_placeholder(sw.get('crm'))}")
    lines.append(f"  Home Banking   : {_clean_str_or_placeholder(sw.get('home_banking'))}")
    formati = sw.get("formati_preferiti") or sw.get("formato_fatture") or sw.get("tracciati_preferiti") or []
    lines.append(f"  Formati        : {', '.join(formati) if formati else PLACEHOLDER}")

    lines.append("")
    lines.append("[ARCHIVI E INTEGRAZIONI]")
    rub_path, _ = _extract_rubrica_info(profile)
    sql_path, _ = _extract_sqlite_info(profile)
    bch = _extract_bacheca_cfg(profile)
    lines.append(f"  Manifest       : {_clean_str_or_placeholder(archivi.get('manifest_archivi'), default='user://archivi/manifest.json')}")
    lines.append(f"  Rubrica        : {rub_path}")
    lines.append(f"  SQLite DB      : {sql_path}")
    lines.append(f"  Bacheca Agenti : {bch.get('backend', 'gdrive')} / {bch.get('drive_folder_id') or bch.get('drive_folder_name') or bch.get('local_folder_path') or PLACEHOLDER} [{bch.get('stato', PLACEHOLDER)}]")
    android_cfg = _extract_android_cfg(profile)
    if android_cfg:
        a_label = " ".join(p for p in (android_cfg.get("brand"), android_cfg.get("model")) if p).strip() or "Android"
        a_mode = android_cfg.get("connection_mode") or android_cfg.get("transport") or "—"
        a_ep = android_cfg.get("last_endpoint") or "—"
        lines.append(f"  Smartphone Android: {a_label} | {a_mode} | {a_ep} [{android_cfg.get('stato', 'CONFIGURATO')}]")

    lines.append("")
    lines.append("[PERCORSI LOCALI]")
    work_dir_p = get_work_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    nas_dir_p = get_nas_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    scans_dir_p = get_scansioni_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    local_cfg_p = get_local_machine_config_path(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    local_cfg = load_local_machine_config(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    legacy_work = _extract_cartella_lavoro(profile)
    work_display = str(work_dir_p) if work_dir_p is not None else legacy_work
    nas_display = str(nas_dir_p) if nas_dir_p is not None else "null (opzionale)"
    scans_display = str(scans_dir_p) if scans_dir_p is not None else "null (opzionale)"
    lines.append(f"  Config Locale  : {local_cfg_p} ({'presente' if local_cfg_p.is_file() else 'non inizializzato'})")
    lines.append(f"  Documenti Lav. : {work_display}")
    lines.append(f"  Archivio NAS   : {nas_display}")
    lines.append(f"  Scansioni Inbox: {scans_display}")
    dm = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}
    lines.append(f"  Drive Mirror   : enabled={bool(dm.get('enabled'))}, mode={dm.get('mode', 'none')}")
    lines.append("================================================================================")
    return "\n".join(lines)


# ============================================================================
# AGGIORNAMENTO ATOMICO CAMPI (DOT.PATH) CON REMAP CANONICO v1 -> v2
# ============================================================================

# Mappa esatta di remap v1 -> v2 (scrivere su un alias v1 aggiorna SOLO la chiave canonica v2)
V1_EXACT_FIELD_REMAP = {
    "schema_version": "meta.schema_version",
    "last_updated": "meta.updated_at",
    "onboarding_status": "meta.onboarding_status",
    "anagrafica.codice_destinatario_sdi": "anagrafica.codice_sdi",
    "anagrafica.iban_principale": "coordinate_bancarie.iban_principali[0].iban",
    "anagrafica.bic_swift": "coordinate_bancarie.iban_principali[0].bic",
    "anagrafica.banca_appoggio": "coordinate_bancarie.iban_principali[0].banca",
    "anagrafica.abi": "coordinate_bancarie.iban_principali[0].abi",
    "anagrafica.cab": "coordinate_bancarie.iban_principali[0].cab",
    "anagrafica.cin": "coordinate_bancarie.iban_principali[0].cin",
    "anagrafica.numero_conto": "coordinate_bancarie.iban_principali[0].numero_conto",
    "storage_e_percorsi.cartella_documenti_lavoro": "percorsi_locali.cartella_documenti_lavoro",
    "fonti_dati_percorsi.rubrica.percorso_file_vcf_o_csv": "archivi_e_integrazioni.rubrica_contatti",
    "fonti_dati_percorsi.rubrica_contatti.percorso_file_vcf_o_csv": "archivi_e_integrazioni.rubrica_contatti",
    "fonti_dati_percorsi.sqlite_db.percorso": "archivi_e_integrazioni.database_sqlite_primario",
    "fonti_dati_percorsi.database_sqlite_primario.percorso": "archivi_e_integrazioni.database_sqlite_primario",
    "ecosistema_software.software_fatturazione_gestionale": "ecosistema_software.gestionale",
    "ecosistema_software.formato_fatture": "ecosistema_software.formati_preferiti",
    "ecosistema_software.tracciati_preferiti": "ecosistema_software.formati_preferiti",
}

V1_PREFIX_FIELD_REMAP = [
    ("storage_e_percorsi.bacheca_agenti.", "archivi_e_integrazioni.bacheca_agenti."),
    ("fonti_dati_percorsi.bacheca_agenti.", "archivi_e_integrazioni.bacheca_agenti."),
    ("fonti_dati_percorsi.telegram_cassetto.", "canali_comunicazione.telegram."),
    ("fonti_dati_percorsi.cassetto_telegram.", "canali_comunicazione.telegram."),
    ("storage_e_percorsi.archivio_nas.", "percorsi_locali.archivio_nas."),
    ("fonti_dati_percorsi.nas_archivio.", "percorsi_locali.archivio_nas."),
    ("fonti_dati_percorsi.archivio_nas_aziendale.", "percorsi_locali.archivio_nas."),
    ("fonti_dati_percorsi.archivio_nas.", "percorsi_locali.archivio_nas."),
    ("fonti_dati_percorsi.scansioni_inbox.", "percorsi_locali.scansioni_inbox."),
    ("fonti_dati_percorsi.cartella_scansioni_multifunzione.", "percorsi_locali.scansioni_inbox."),
]

_LIST_INDEX_RE = re.compile(r"^([A-Za-z0-9_]+)\[(\d+)\]$")


def resolve_canonical_field_path(dot_path: str) -> str:
    """Risolve eventuali alias v1.0 nel corrispondente percorso canonico v2.0."""
    raw = (dot_path or "").strip()
    if raw in V1_EXACT_FIELD_REMAP:
        return V1_EXACT_FIELD_REMAP[raw]
    for old_prefix, new_prefix in V1_PREFIX_FIELD_REMAP:
        if raw.startswith(old_prefix):
            rest = raw[len(old_prefix):]
            if new_prefix == "percorsi_locali.archivio_nas." and rest == "percorso_radice":
                rest = "percorso"
            return new_prefix + rest
    return raw


def _default_list_item_for_key(list_key: str, index: int) -> dict:
    if list_key == "iban_principali":
        return {
            "etichetta": "Conto Principale" if index == 0 else f"Conto {index + 1}",
            "banca": "",
            "iban": "",
            "bic": "",
            "abi": "",
            "cab": "",
            "cin": "",
            "numero_conto": "",
            "principale": index == 0,
        }
    if list_key == "altri_rapporti":
        return {
            "tipo": "",
            "etichetta": "",
            "numero": "",
            "istituto": "",
            "note": "",
        }
    if list_key == "codici_ateco":
        return {
            "codice": "",
            "descrizione": "",
            "ruolo": "primario" if index == 0 else "secondario",
        }
    return {}


def _coerce_typed_field_value(canonical_path: str, leaf_key: str, raw_val: str):
    if leaf_key in ("strict_mode", "indice_fts_attivo", "principale"):
        return _parse_optional_bool(raw_val, default=False, flag_name=canonical_path)
    if leaf_key == "finestra_raggruppamento_sec":
        try:
            return int(str(raw_val).strip())
        except ValueError:
            raise ValueError(f"Valore intero non valido per {canonical_path}: '{raw_val}'")
    if leaf_key == "formati_preferiti":
        s = str(raw_val).strip()
        if s.startswith("["):
            parsed = json.loads(s)
            if not isinstance(parsed, list):
                raise ValueError(f"{canonical_path} deve essere una lista di stringhe.")
            return [str(x).strip() for x in parsed if str(x).strip()]
        return [part.strip() for part in s.split(",") if part.strip()]
    return raw_val


LOCAL_PATH_FIELD_REDIRECTS = {
    "percorsi_locali.cartella_documenti_lavoro": "cartella_documenti_lavoro",
    "storage_e_percorsi.cartella_documenti_lavoro": "cartella_documenti_lavoro",
    "percorsi_locali.archivio_nas": "archivio_nas",
    "percorsi_locali.archivio_nas.percorso": "archivio_nas",
    "percorsi_locali.archivio_nas.percorso_radice": "archivio_nas",
    "storage_e_percorsi.archivio_nas": "archivio_nas",
    "storage_e_percorsi.archivio_nas.percorso": "archivio_nas",
    "storage_e_percorsi.archivio_nas.percorso_radice": "archivio_nas",
    "percorsi_locali.scansioni_inbox": "scansioni_inbox",
    "percorsi_locali.scansioni_inbox.percorso": "scansioni_inbox",
}


def set_field(
    dot_path: str,
    value: str,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    auto_init: bool = False,
    user_root: Path | None = None,
) -> dict:
    """
    Imposta un campo tramite notazione a punti (es. coordinate_bancarie.iban_principali[0].iban
    o alias v1 anagrafica.iban_principale -> remappato automaticamente su chiave canonica v2 senza duplicati),
    redirige automaticamente eventuali campi `percorsi_locali.*`/`storage_e_percorsi.*` su
    `config/local_machine.json`, applica validazione matematica automatica, salva il profilo e
    rigenera PROFILO_AZIENDA.md.
    """
    profile_path = Path(profile_path)
    md_path = Path(md_path)
    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )

    canonical_path = resolve_canonical_field_path(dot_path)
    raw_trimmed = (dot_path or "").strip()

    # Fase 2: redirezione automatica dei percorsi locali in config/local_machine.json (zero path Windows nel profilo)
    local_target = LOCAL_PATH_FIELD_REDIRECTS.get(canonical_path) or LOCAL_PATH_FIELD_REDIRECTS.get(raw_trimmed)
    if local_target:
        local_res = set_local_path_field(
            field=local_target,
            value=value,
            user_root=eff_user_root,
            profile_path=profile_path,
        )
        analysis = analyze_profile_status(profile, user_root=eff_user_root, profile_path=profile_path)
        generate_markdown(profile, md_path, profile_path=profile_path, user_root=eff_user_root)
        updated_at = _get_updated_at(profile) or datetime.now().isoformat()[:19]
        return {
            "success": True,
            "field": f"local_machine.paths.{local_target}",
            "requested_field": dot_path,
            "redirected_to": "config/local_machine.json",
            "local_machine_path": local_res["local_machine_path"],
            "value": local_res["value"],
            "onboarding_status": analysis["overall_status"],
            "completion_percentage": analysis["completion_percentage"],
            "updated_at": updated_at,
            "last_updated": updated_at,
        }

    clean_val = str(value).strip() if value is not None else ""
    parts = canonical_path.split(".")
    leaf_key = parts[-1].lower()

    iban_validation_meta = None
    if leaf_key in ("iban", "iban_principale"):
        res = validate_iban(clean_val)
        if not res["valid"]:
            raise ValueError(f"Validazione IBAN fallita per '{clean_val}': {res.get('error')}")
        if res.get("iban_normalized") and not res.get("is_placeholder"):
            clean_val = res["iban_normalized"]
            iban_validation_meta = res

    elif leaf_key in ("partita_iva", "piva"):
        res = validate_partita_iva(clean_val)
        if not res["valid"]:
            raise ValueError(f"Validazione Partita IVA fallita per '{clean_val}': {res.get('error')}")
        if res.get("piva_normalized") and not res.get("is_placeholder"):
            clean_val = res["piva_normalized"]

    elif leaf_key in ("codice_fiscale", "cf"):
        res = validate_codice_fiscale(clean_val)
        if not res["valid"]:
            raise ValueError(f"Validazione Codice Fiscale fallita per '{clean_val}': {res.get('error')}")
        if res.get("cf_normalized") and not res.get("is_placeholder"):
            clean_val = res["cf_normalized"]

    typed_val = _coerce_typed_field_value(canonical_path, parts[-1], clean_val)

    # Navigazione gerarchica (supporta dict e liste indicizzate es. iban_principali[0])
    curr = profile
    for seg in parts[:-1]:
        m = _LIST_INDEX_RE.match(seg)
        if m:
            list_key = m.group(1)
            idx = int(m.group(2))
            if list_key not in curr or not isinstance(curr[list_key], list):
                curr[list_key] = []
            lst = curr[list_key]
            while len(lst) <= idx:
                lst.append(_default_list_item_for_key(list_key, len(lst)))
            if not isinstance(lst[idx], dict):
                lst[idx] = _default_list_item_for_key(list_key, idx)
            curr = lst[idx]
        else:
            if seg not in curr or not isinstance(curr[seg], dict):
                curr[seg] = {}
            curr = curr[seg]

    target_key = parts[-1]
    curr[target_key] = typed_val

    # Arricchimento automatico coordinate IBAN italiane (abi/cab/cin/numero_conto) se vuoti
    if iban_validation_meta and isinstance(curr, dict) and target_key == "iban":
        if iban_validation_meta.get("country") == "IT" and len(clean_val) == 27:
            if not curr.get("cin"):
                curr["cin"] = clean_val[4]
            if not curr.get("abi") and iban_validation_meta.get("abi"):
                curr["abi"] = iban_validation_meta["abi"]
            if not curr.get("cab") and iban_validation_meta.get("cab"):
                curr["cab"] = iban_validation_meta["cab"]
            if not curr.get("numero_conto") and iban_validation_meta.get("account"):
                curr["numero_conto"] = iban_validation_meta["account"]

    # Se stiamo configurando un canale o risorsa con campo 'stato', aggiorniamo stato -> CONFIGURATO
    if not _is_placeholder(clean_val):
        if isinstance(curr, dict) and "stato" in curr and target_key != "stato":
            curr["stato"] = "CONFIGURATO"

    analysis = analyze_profile_status(profile, user_root=eff_user_root, profile_path=profile_path)
    updated_at = _set_profile_meta_timestamps(profile, analysis["overall_status"])

    # Salva profilo su disco
    save_profile(profile, profile_path)

    # Rigenera PROFILO_AZIENDA.md
    generate_markdown(profile, md_path, profile_path=profile_path, user_root=eff_user_root)

    return {
        "success": True,
        "field": canonical_path,
        "requested_field": dot_path,
        "value": typed_val,
        "onboarding_status": _get_onboarding_status(profile),
        "completion_percentage": analysis["completion_percentage"],
        "updated_at": updated_at,
        "last_updated": updated_at,
    }


# ============================================================================
# MIGRAZIONE IDEMPOTENTE v1.0 -> v2.0 (`migrate-v2`)
# ============================================================================

def _has_non_placeholder_leaf(obj) -> bool:
    if isinstance(obj, dict):
        return any(_has_non_placeholder_leaf(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_non_placeholder_leaf(v) for v in obj)
    return not _is_placeholder(obj)


def _deep_fill_missing(target: dict, template: dict) -> dict:
    """Completa eventuali chiavi mancanti dal template v2 senza sovrascrivere i dati esistenti."""
    for key, tpl_val in template.items():
        if key not in target:
            target[key] = copy.deepcopy(tpl_val)
        elif isinstance(target[key], dict) and isinstance(tpl_val, dict):
            _deep_fill_missing(target[key], tpl_val)
    return target


def _infer_profile_slug(profile_path: Path, user_root: Path | None = None) -> str:
    candidate_root = Path(user_root).resolve() if user_root else (
        profile_path.resolve().parent.parent if profile_path.resolve().parent.name == "config" else USER_ROOT
    )
    marker = candidate_root / ".backoffice-user.json"
    if marker.is_file():
        try:
            marker_data = json.loads(marker.read_text(encoding="utf-8"))
            if isinstance(marker_data, dict) and str(marker_data.get("profile") or "").strip():
                return str(marker_data["profile"]).strip()
        except Exception:
            pass
    name = candidate_root.name
    if name.startswith("back-office-utente-"):
        return name[len("back-office-utente-"):].strip()
    return ""


def _is_demo_sandbox_path(val) -> bool:
    if _is_placeholder(val):
        return False
    return "demo_sandbox_ab" in str(val).replace("\\", "/").lower()


def _normalize_sqlite_v2_path(raw_path) -> str:
    if _is_placeholder(raw_path):
        return "user://data/archivio_backoffice.sqlite"
    norm = str(raw_path).strip().replace("\\", "/")
    if norm in (
        "data/archivio_backoffice.sqlite",
        "utente/data/archivio_backoffice.sqlite",
        "./utente/data/archivio_backoffice.sqlite",
        "archivio_backoffice.sqlite",
        "user://data/archivio_backoffice.sqlite",
    ):
        return "user://data/archivio_backoffice.sqlite"
    return norm


def _normalize_telegram_users_file(raw_path) -> str:
    if _is_placeholder(raw_path):
        return "user://config/telegram_users.json"
    norm = str(raw_path).strip().replace("\\", "/")
    if norm in (
        "config/telegram_users.json",
        "utente/config/telegram_users.json",
        "./utente/config/telegram_users.json",
        "user://config/telegram_users.json",
    ):
        return "user://config/telegram_users.json"
    return norm


def migrate_profile_to_v2(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    clean_demo: bool = True,
    profile_slug: str | None = None,
    dry_run: bool = False,
    user_root: Path | None = None,
) -> dict:
    """
    Migra in modo idempotente un profilo v1.0 (o normalizza un profilo v2.0) allo schema canonico v2.0.
    Crea backup .bak di JSON e MD prima di scrivere (salvo --dry-run), preserva tutti i dati reali,
    ripulisce eventuali residui Demo_Sandbox_AB se `clean_demo=True`, estrae in report eventuali sezioni
    fuori-perimetro (`consulenti_e_partner`, `veicoli_e_mobilita`) e rigenera PROFILO_AZIENDA.md 1:1.
    """
    profile_path = Path(profile_path)
    md_path = Path(md_path)
    if not profile_path.exists():
        raise FileNotFoundError(f"Profilo aziendale non trovato: {profile_path}")

    with open(profile_path, "r", encoding="utf-8") as f:
        raw_profile = json.load(f)

    if not isinstance(raw_profile, dict):
        raise ValueError("Il profilo aziendale non è un oggetto JSON valido.")

    if Path(template_path).exists():
        with open(template_path, "r", encoding="utf-8") as tf:
            tpl = json.load(tf)
    else:
        tpl = _default_v2_template()

    already_v2 = _is_v2_profile(raw_profile)
    cleaned_demo_paths = []
    extracted_for_archivi = {}
    resolved_slug = (profile_slug or "").strip()

    if already_v2:
        migrated = copy.deepcopy(raw_profile)
        _deep_fill_missing(migrated, tpl)
        migrated["meta"]["schema_version"] = SCHEMA_VERSION_CURRENT
        if resolved_slug:
            migrated["meta"]["profile_slug"] = resolved_slug
        elif not migrated["meta"].get("profile_slug"):
            migrated["meta"]["profile_slug"] = _infer_profile_slug(profile_path, user_root=user_root)

        if clean_demo:
            nas_node = migrated.get("percorsi_locali", {}).get("archivio_nas", {})
            if isinstance(nas_node, dict) and _is_demo_sandbox_path(nas_node.get("percorso")):
                cleaned_demo_paths.append(f"percorsi_locali.archivio_nas.percorso={nas_node['percorso']}")
                nas_node["percorso"] = PLACEHOLDER
                nas_node["indice_fts_attivo"] = False
                nas_node["stato"] = PLACEHOLDER
            rub_val = migrated.get("archivi_e_integrazioni", {}).get("rubrica_contatti")
            if _is_demo_sandbox_path(rub_val):
                cleaned_demo_paths.append(f"archivi_e_integrazioni.rubrica_contatti={rub_val}")
                migrated["archivi_e_integrazioni"]["rubrica_contatti"] = "user://archivi/rubrica_contatti.json"
    else:
        anag_raw = raw_profile.get("anagrafica") if isinstance(raw_profile.get("anagrafica"), dict) else {}
        canali_raw = raw_profile.get("canali_comunicazione") if isinstance(raw_profile.get("canali_comunicazione"), dict) else {}
        fonti_raw = raw_profile.get("fonti_dati_percorsi") if isinstance(raw_profile.get("fonti_dati_percorsi"), dict) else {}
        storage_raw = raw_profile.get("storage_e_percorsi") if isinstance(raw_profile.get("storage_e_percorsi"), dict) else {}
        sw_raw = raw_profile.get("ecosistema_software") if isinstance(raw_profile.get("ecosistema_software"), dict) else {}

        # 1. Meta
        slug_final = resolved_slug or _infer_profile_slug(profile_path, user_root=user_root)

        # 2. Anagrafica + codici_ateco[]
        anag_v2 = {
            "ragione_sociale": _clean_str_or_placeholder(anag_raw.get("ragione_sociale")),
            "forma_giuridica": _clean_str_or_placeholder(anag_raw.get("forma_giuridica")),
            "partita_iva": _clean_str_or_placeholder(anag_raw.get("partita_iva")),
            "codice_fiscale": _clean_str_or_placeholder(anag_raw.get("codice_fiscale")),
            "codice_sdi": _extract_codice_sdi(raw_profile),
            "regime_fiscale": _clean_str_or_placeholder(anag_raw.get("regime_fiscale")),
            "sede_legale": _clean_str_or_placeholder(anag_raw.get("sede_legale")),
            "rappresentante_legale": _clean_str_or_placeholder(anag_raw.get("rappresentante_legale")),
            "codici_ateco": _extract_ateco_list(raw_profile),
        }

        # 3. Coordinate bancarie
        coord_v2 = {
            "iban_principali": _extract_iban_list(raw_profile),
            "altri_rapporti": _extract_altri_rapporti(raw_profile),
        }

        # 4. Canali comunicazione (incluso email_accounts + telegram)
        eo_raw = canali_raw.get("email_ordinaria") if isinstance(canali_raw.get("email_ordinaria"), dict) else {}
        pec_raw = canali_raw.get("pec") if isinstance(canali_raw.get("pec"), dict) else {}
        cal_raw = canali_raw.get("calendario_primario") if isinstance(canali_raw.get("calendario_primario"), dict) else {}
        tg_raw = _extract_telegram_cfg(raw_profile)

        tg_win_raw = tg_raw.get("finestra_raggruppamento_sec")
        try:
            tg_win = int(tg_win_raw) if tg_win_raw and int(tg_win_raw) > 0 else 180
        except (TypeError, ValueError):
            tg_win = 180

        tg_v2 = {
            "bot_username": _clean_str_or_placeholder(tg_raw.get("bot_username")),
            "bot_token_env": _clean_str_or_placeholder(tg_raw.get("bot_token_env"), default="TELEGRAM_BOT_TOKEN"),
            "users_file": _normalize_telegram_users_file(tg_raw.get("users_file")),
            "percorso_inbox": _clean_str_or_placeholder(tg_raw.get("percorso_inbox"), default="Inbox_Telegram"),
            "finestra_raggruppamento_sec": tg_win,
            "strict_mode": bool(tg_raw.get("strict_mode", False)),
            "stato": _clean_str_or_placeholder(tg_raw.get("stato")),
        }
        if isinstance(tg_raw.get("allowed_senders"), list) and tg_raw["allowed_senders"]:
            tg_v2["allowed_senders"] = [str(x).strip() for x in tg_raw["allowed_senders"] if str(x).strip()]

        email_accounts_v2 = copy.deepcopy(canali_raw.get("email_accounts", []))
        if not isinstance(email_accounts_v2, list):
            email_accounts_v2 = []

        canali_v2 = {
            "email_ordinaria": {
                "tipo": _clean_str_or_placeholder(eo_raw.get("tipo")),
                "indirizzo_primario": _clean_str_or_placeholder(eo_raw.get("indirizzo_primario")),
                "indirizzo_secondario": _clean_str_or_placeholder(eo_raw.get("indirizzo_secondario")),
                "stato": _clean_str_or_placeholder(eo_raw.get("stato")),
            },
            "pec": {
                "indirizzo": _clean_str_or_placeholder(pec_raw.get("indirizzo")),
                "provider": _clean_str_or_placeholder(pec_raw.get("provider")),
                "account_key": _clean_str_or_placeholder(pec_raw.get("account_key")),
                "cartella_locale_eml": _clean_str_or_placeholder(pec_raw.get("cartella_locale_eml")),
                "stato": _clean_str_or_placeholder(pec_raw.get("stato")),
            },
            "calendario_primario": {
                "tipo": _clean_str_or_placeholder(cal_raw.get("tipo")),
                "account": _clean_str_or_placeholder(cal_raw.get("account")),
                "stato": _clean_str_or_placeholder(cal_raw.get("stato")),
            },
            "email_accounts": email_accounts_v2,
            "telegram": tg_v2,
        }

        # 5. Ecosistema software
        formati_merged = []
        for k in ("formati_preferiti", "formato_fatture", "tracciati_preferiti"):
            vals = sw_raw.get(k)
            if isinstance(vals, list):
                for item in vals:
                    s = str(item).strip()
                    if s and s not in formati_merged:
                        formati_merged.append(s)
        if not formati_merged:
            formati_merged = list(DEFAULT_FORMATI_PREFERITI)

        sw_v2 = {
            "gestionale": _clean_str_or_placeholder(
                sw_raw.get("gestionale") if not _is_placeholder(sw_raw.get("gestionale")) else sw_raw.get("software_fatturazione_gestionale")
            ),
            "crm": _clean_str_or_placeholder(sw_raw.get("crm")),
            "home_banking": _clean_str_or_placeholder(sw_raw.get("home_banking")),
            "formati_preferiti": formati_merged,
        }

        # 6. Archivi e integrazioni
        rub_raw_node = fonti_raw.get("rubrica") or fonti_raw.get("rubrica_contatti") or {}
        rub_old_path = rub_raw_node.get("percorso_file_vcf_o_csv") if isinstance(rub_raw_node, dict) else ""
        if _is_placeholder(rub_old_path):
            rub_v2_path = "user://archivi/rubrica_contatti.json"
        elif clean_demo and _is_demo_sandbox_path(rub_old_path):
            cleaned_demo_paths.append(f"rubrica_contatti={rub_old_path}")
            rub_v2_path = "user://archivi/rubrica_contatti.json"
        else:
            rub_v2_path = str(rub_old_path).strip()

        sql_raw_node = fonti_raw.get("sqlite_db") or fonti_raw.get("database_sqlite_primario") or {}
        sql_old_path = sql_raw_node.get("percorso") if isinstance(sql_raw_node, dict) else ""
        sql_v2_path = _normalize_sqlite_v2_path(sql_old_path)

        bch_raw = _extract_bacheca_cfg(raw_profile)
        bch_backend = str(bch_raw.get("backend") or "gdrive").strip().lower()
        if bch_backend not in ("gdrive", "local"):
            bch_backend = "gdrive"
        bch_v2 = {
            "backend": bch_backend,
            "drive_folder_name": str(bch_raw.get("drive_folder_name") or "BackOffice_Bacheca").strip(),
            "drive_folder_id": str(bch_raw.get("drive_folder_id") or "").strip(),
            "local_folder_path": str(bch_raw.get("local_folder_path") or "").strip(),
            "stato": _clean_str_or_placeholder(bch_raw.get("stato")),
        }

        raw_archivi_sec = raw_profile.get("archivi_e_integrazioni") if isinstance(raw_profile.get("archivi_e_integrazioni"), dict) else {}
        existing_work_sources = raw_archivi_sec.get("work_sources")
        work_sources_v2 = copy.deepcopy(existing_work_sources) if isinstance(existing_work_sources, list) else []

        archivi_v2 = {
            "manifest_archivi": "user://archivi/manifest.json",
            "rubrica_contatti": rub_v2_path,
            "database_sqlite_primario": sql_v2_path,
            "bacheca_agenti": bch_v2,
            "work_sources": work_sources_v2,
        }
        if isinstance(raw_archivi_sec.get("smartphone_android"), dict):
            archivi_v2["smartphone_android"] = copy.deepcopy(raw_archivi_sec["smartphone_android"])

        # 7. Percorsi locali
        cartella_lavoro = _clean_str_or_placeholder(storage_raw.get("cartella_documenti_lavoro"))

        nas_raw = _extract_nas_cfg(raw_profile)
        nas_old_path = nas_raw.get("percorso") or nas_raw.get("percorso_radice") or ""
        if clean_demo and _is_demo_sandbox_path(nas_old_path):
            cleaned_demo_paths.append(f"archivio_nas={nas_old_path}")
            nas_v2 = {
                "percorso": PLACEHOLDER,
                "indice_fts_attivo": False,
                "stato": PLACEHOLDER,
            }
        else:
            nas_clean = _clean_str_or_placeholder(nas_old_path)
            nas_v2 = {
                "percorso": nas_clean,
                "indice_fts_attivo": bool(nas_raw.get("indice_fts_attivo", False)) if nas_clean != PLACEHOLDER else False,
                "stato": _clean_str_or_placeholder(nas_raw.get("stato")) if nas_clean != PLACEHOLDER else PLACEHOLDER,
            }

        scans_raw = _extract_scansioni_cfg(raw_profile)
        scans_clean = _clean_str_or_placeholder(scans_raw.get("percorso"))
        scans_v2 = {
            "percorso": scans_clean,
            "stato": _clean_str_or_placeholder(scans_raw.get("stato")) if scans_clean != PLACEHOLDER else PLACEHOLDER,
        }

        percorsi_v2 = {
            "_fase2_note": FASE2_LOCAL_PATHS_NOTE,
            "cartella_documenti_lavoro": cartella_lavoro,
            "archivio_nas": nas_v2,
            "scansioni_inbox": scans_v2,
        }

        # Estrazione dati fuori-perimetro per migrazione manuale/assistita in archivi/ o MEMO.md
        for ext_key in ("consulenti_e_partner", "veicoli_e_mobilita"):
            ext_val = raw_profile.get(ext_key)
            if isinstance(ext_val, dict) and _has_non_placeholder_leaf(ext_val):
                extracted_for_archivi[ext_key] = copy.deepcopy(ext_val)

        migrated = {
            "meta": {
                "schema_version": SCHEMA_VERSION_CURRENT,
                "updated_at": datetime.now().isoformat()[:19],
                "profile_slug": slug_final,
                "onboarding_status": "PARTIAL",
            },
            "anagrafica": anag_v2,
            "coordinate_bancarie": coord_v2,
            "canali_comunicazione": canali_v2,
            "ecosistema_software": sw_v2,
            "archivi_e_integrazioni": archivi_v2,
            "percorsi_locali": percorsi_v2,
        }

    # Verifica assenza segreti e ricalcolo stato onboarding
    _assert_no_secrets_in_email_accounts(migrated)
    analysis = analyze_profile_status(migrated, user_root=user_root, profile_path=profile_path)
    updated_at = _set_profile_meta_timestamps(migrated, analysis["overall_status"])

    backups = {}
    if not dry_run:
        if md_path.exists():
            md_bak = md_path.with_name(md_path.name + ".bak")
            shutil.copy2(md_path, md_bak)
            backups["md_bak"] = str(md_bak)
        save_profile(migrated, profile_path)
        json_bak = profile_path.with_suffix(".json.bak")
        if json_bak.exists():
            backups["json_bak"] = str(json_bak)
        generate_markdown(migrated, md_path, profile_path=profile_path, user_root=user_root)

    result = {
        "success": True,
        "dry_run": dry_run,
        "already_v2": already_v2,
        "schema_version": SCHEMA_VERSION_CURRENT,
        "profile_slug": migrated["meta"].get("profile_slug", ""),
        "onboarding_status": migrated["meta"]["onboarding_status"],
        "completion_percentage": analysis["completion_percentage"],
        "updated_at": updated_at,
        "profile_path": str(profile_path),
        "md_path": str(md_path),
        "backups": backups,
        "cleaned_demo_paths": cleaned_demo_paths,
        "extracted_for_archivi": extracted_for_archivi,
    }
    if dry_run:
        result["migrated_profile"] = migrated
    return result


# ============================================================================
# GESTIONE MOUNT LOCALI (`local-paths`) & MIGRAZIONE (`migrate-local-paths`)
# ============================================================================

_LOCAL_PATH_FIELDS_PATH = {
    "cartella_documenti_lavoro": "cartella_documenti_lavoro",
    "paths.cartella_documenti_lavoro": "cartella_documenti_lavoro",
    "cartella_video": "cartella_video",
    "paths.cartella_video": "cartella_video",
    "archivio_nas": "archivio_nas",
    "paths.archivio_nas": "archivio_nas",
    "scansioni_inbox": "scansioni_inbox",
    "paths.scansioni_inbox": "scansioni_inbox",
}
_LOCAL_PATH_FIELDS_TOP = {"machine_name", "os"}
_LOCAL_PATH_FIELDS_DRIVE_MIRROR_BOOL = {"drive_mirror.enabled", "drive_mirror.sync_sqlite"}
_LOCAL_PATH_FIELDS_DRIVE_MIRROR_STR = {
    "drive_mirror.mode",
    "drive_mirror.remote_folder_name",
    "drive_mirror.remote_folder_id",
}


def _parse_nullable_str(value) -> str | None:
    """Converte `"null"` / `"none"` / `None` / placeholder in `None`, altrimenti restituisce stringa pulita."""
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("null", "none") or _is_placeholder(s):
        return None
    return s


def _extract_raw_path_candidate(val) -> str | None:
    """Estrae una stringa di percorso da stringa o dict (`percorso`/`percorso_radice`/`path`/`dir`)."""
    if val is None:
        return None
    if isinstance(val, dict):
        for k in ("percorso", "percorso_radice", "path", "dir"):
            cand = _extract_raw_path_candidate(val.get(k))
            if cand is not None:
                return cand
        return None
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s or _is_placeholder(s) or s.lower() in ("null", "none"):
        return None
    return s


def get_local_paths_status(
    user_root: Path | None = None,
    profile_path: Path | None = None,
) -> dict:
    """Restituisce i mount effettivi risolti per la macchina corrente (`local-paths show`)."""
    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    cfg_path = get_local_machine_config_path(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    cfg = load_local_machine_config(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    work_dir = get_work_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    video_dir = get_video_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    nas_dir = get_nas_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    scansioni_dir = get_scansioni_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    return {
        "local_machine_path": str(cfg_path),
        "exists": cfg_path.is_file(),
        "machine_name": cfg.get("machine_name", ""),
        "os": cfg.get("os", ""),
        "work_dir": str(work_dir) if work_dir is not None else None,
        "video_dir": str(video_dir) if video_dir is not None else None,
        "nas_dir": str(nas_dir) if nas_dir is not None else None,
        "scansioni_dir": str(scansioni_dir) if scansioni_dir is not None else None,
        "paths": cfg.get("paths", {}),
        "drive_mirror": cfg.get("drive_mirror", {}),
        "runtime_dir": str(get_runtime_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)),
        "bozze_dir": str(get_bozze_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)),
        "inbox_telegram_dir": str(get_inbox_telegram_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)),
        "indices_dir": str(get_indices_dir(user_root=eff_user_root, engine_root=ENGINE_ROOT)),
    }


def format_local_paths_show(status: dict) -> str:
    """Formatta la vista leggibile di `local-paths show`."""
    dm = status.get("drive_mirror") if isinstance(status.get("drive_mirror"), dict) else {}
    lines = [
        "================================================================================",
        " 💻 MOUNT & PERCORSI LOCALI (config/local_machine.json — gitignored)",
        "================================================================================",
        f"File Config     : {status['local_machine_path']} ({'esistente' if status['exists'] else 'non creato'})",
        f"Machine / OS    : {status.get('machine_name') or '—'} / {status.get('os') or '—'}",
        f"work://         : {status.get('work_dir') or '[NON CONFIGURATO]'}",
        f"video://        : {status.get('video_dir') or '[NON CONFIGURATO] (locale, no cloud)'}",
        f"nas://          : {status.get('nas_dir') or 'null (opzionale)'}",
        f"scansioni       : {status.get('scansioni_dir') or 'null (opzionale)'}",
        f"runtime://      : {status.get('runtime_dir')}",
        f"Drive Mirror    : enabled={bool(dm.get('enabled'))}, mode={dm.get('mode', 'none')}, "
        f"folder={dm.get('remote_folder_name') or '—'} ({dm.get('remote_folder_id') or '—'}), "
        f"sync_sqlite={bool(dm.get('sync_sqlite'))}",
        "================================================================================",
    ]
    return "\n".join(lines)


def set_local_path_field(
    field: str,
    value,
    user_root: Path | None = None,
    profile_path: Path | None = None,
) -> dict:
    """Imposta un campo in `config/local_machine.json` con validazione tipizzata."""
    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    cfg = load_local_machine_config(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    paths_sec = cfg.setdefault("paths", {})
    dm_sec = cfg.setdefault("drive_mirror", {})

    fld = (field or "").strip()
    if fld in _LOCAL_PATH_FIELDS_PATH:
        key = _LOCAL_PATH_FIELDS_PATH[fld]
        parsed_val = _parse_nullable_str(value)
        if key == "cartella_video" and parsed_val is not None:
            from tools import storage_guard

            cloud_check = storage_guard.is_cloud_synced_path(
                parsed_val,
                user_root=eff_user_root,
                engine_root=ENGINE_ROOT,
            )
            if cloud_check["is_cloud_synced"]:
                raise ValueError(
                    f"Impossibile impostare una cartella sincronizzata su cloud come cartella Video predefinita: "
                    f"'{parsed_val}' ({cloud_check['provider']}: '{cloud_check['matched_root']}'). "
                    f"Scegli una cartella locale fuori da Drive/OneDrive/Dropbox/iCloud."
                )
        paths_sec[key] = parsed_val
        canonical_field = f"paths.{key}"
    elif fld in _LOCAL_PATH_FIELDS_TOP:
        parsed_val = "" if _parse_nullable_str(value) is None else str(value).strip()
        cfg[fld] = parsed_val
        canonical_field = fld
    elif fld in _LOCAL_PATH_FIELDS_DRIVE_MIRROR_BOOL:
        sub_key = fld.split(".", 1)[1]
        parsed_val = _parse_optional_bool(value, default=False, flag_name=fld)
        dm_sec[sub_key] = parsed_val
        canonical_field = fld
    elif fld in _LOCAL_PATH_FIELDS_DRIVE_MIRROR_STR:
        sub_key = fld.split(".", 1)[1]
        parsed_val = "" if _parse_nullable_str(value) is None else str(value).strip()
        dm_sec[sub_key] = parsed_val
        canonical_field = fld
    else:
        supported = sorted(
            [
                "cartella_documenti_lavoro",
                "cartella_video",
                "archivio_nas",
                "scansioni_inbox",
                "machine_name",
                "os",
                "drive_mirror.enabled",
                "drive_mirror.mode",
                "drive_mirror.remote_folder_name",
                "drive_mirror.remote_folder_id",
                "drive_mirror.sync_sqlite",
            ]
        )
        raise ValueError(
            f"Campo local-paths non supportato: '{field}'. Campi consentiti: {', '.join(supported)}"
        )

    if not str(cfg.get("machine_name") or "").strip():
        cfg["machine_name"] = socket.gethostname()
    if not str(cfg.get("os") or "").strip():
        cfg["os"] = platform.system().lower()

    saved_path = save_local_machine_config(cfg, user_root=eff_user_root, engine_root=ENGINE_ROOT)
    return {
        "success": True,
        "field": canonical_field,
        "requested_field": field,
        "value": parsed_val,
        "local_machine_path": str(saved_path),
        "local_machine_config": cfg,
    }


def migrate_local_paths(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    dry_run: bool = False,
    user_root: Path | None = None,
) -> dict:
    """
    Migra in modo idempotente i percorsi specifici della macchina locale da `profilo_azienda.json`
    a `config/local_machine.json` (gitignored), aggiorna `telegram.percorso_inbox` a
    `runtime://inbox_telegram`, rimuove definitivamente `percorsi_locali` (e sezioni v1 residue
    `storage_e_percorsi`/`fonti_dati_percorsi`), crea backup `.bak` di JSON e MD, e verifica che né
    JSON né MD contengano path assoluti Windows (`C:\\` / `D:\\` / `D:/`).
    """
    profile_path = Path(profile_path)
    md_path = Path(md_path)
    if not profile_path.exists():
        raise FileNotFoundError(f"Profilo aziendale non trovato: {profile_path}")

    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    with open(profile_path, "r", encoding="utf-8") as f:
        raw_profile = json.load(f)

    if not isinstance(raw_profile, dict):
        raise ValueError("Il profilo aziendale non è un oggetto JSON valido.")

    migrated = copy.deepcopy(raw_profile)
    local_cfg_path = get_local_machine_config_path(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    local_cfg_existed = local_cfg_path.is_file()
    local_cfg = load_local_machine_config(user_root=eff_user_root, engine_root=ENGINE_ROOT)
    paths_sec = local_cfg.setdefault("paths", {})

    if not str(local_cfg.get("machine_name") or "").strip():
        local_cfg["machine_name"] = socket.gethostname()
    if not str(local_cfg.get("os") or "").strip():
        local_cfg["os"] = platform.system().lower()

    # 1. Estrazione percorsi da `percorsi_locali` e fallback legacy (`storage_e_percorsi`, `fonti_dati_percorsi`)
    percorsi_sec = migrated.get("percorsi_locali") if isinstance(migrated.get("percorsi_locali"), dict) else {}
    storage_sec = migrated.get("storage_e_percorsi") if isinstance(migrated.get("storage_e_percorsi"), dict) else {}
    fonti_sec = migrated.get("fonti_dati_percorsi") if isinstance(migrated.get("fonti_dati_percorsi"), dict) else {}

    work_cand = _extract_raw_path_candidate(percorsi_sec.get("cartella_documenti_lavoro"))
    if work_cand is None:
        work_cand = _extract_raw_path_candidate(storage_sec.get("cartella_documenti_lavoro"))

    nas_cand = _extract_raw_path_candidate(percorsi_sec.get("archivio_nas"))
    if nas_cand is None:
        nas_cand = _extract_raw_path_candidate(storage_sec.get("archivio_nas"))
    if nas_cand is None:
        for fk in ("archivio_nas", "nas_archivio", "archivio_nas_aziendale"):
            nas_cand = _extract_raw_path_candidate(fonti_sec.get(fk))
            if nas_cand is not None:
                break

    scans_cand = _extract_raw_path_candidate(percorsi_sec.get("scansioni_inbox"))
    if scans_cand is None:
        for fk in ("scansioni_inbox", "cartella_scansioni_multifunzione"):
            scans_cand = _extract_raw_path_candidate(fonti_sec.get(fk))
            if scans_cand is not None:
                break

    migrated_paths = {}
    cleaned_demo_paths = []

    # cartella_documenti_lavoro
    if work_cand is not None:
        if _is_demo_sandbox_path(work_cand):
            cleaned_demo_paths.append(f"cartella_documenti_lavoro={work_cand}")
        else:
            paths_sec["cartella_documenti_lavoro"] = work_cand
            migrated_paths["cartella_documenti_lavoro"] = work_cand
    else:
        existing_work = _extract_raw_path_candidate(paths_sec.get("cartella_documenti_lavoro"))
        if existing_work is None or _is_demo_sandbox_path(existing_work):
            paths_sec["cartella_documenti_lavoro"] = ""

    # archivio_nas (null se [NON CONFIGURATO] / vuoto / Demo_Sandbox_AB)
    if nas_cand is not None:
        if _is_demo_sandbox_path(nas_cand):
            cleaned_demo_paths.append(f"archivio_nas={nas_cand}")
            paths_sec["archivio_nas"] = None
            migrated_paths["archivio_nas"] = None
        else:
            paths_sec["archivio_nas"] = nas_cand
            migrated_paths["archivio_nas"] = nas_cand
    else:
        existing_nas = _extract_raw_path_candidate(paths_sec.get("archivio_nas"))
        if existing_nas is None or _is_demo_sandbox_path(existing_nas):
            paths_sec["archivio_nas"] = None
        if "archivio_nas" in percorsi_sec or "archivio_nas" in storage_sec:
            migrated_paths["archivio_nas"] = paths_sec["archivio_nas"]

    # scansioni_inbox (null se [NON CONFIGURATO] / vuoto / Demo_Sandbox_AB)
    if scans_cand is not None:
        if _is_demo_sandbox_path(scans_cand):
            cleaned_demo_paths.append(f"scansioni_inbox={scans_cand}")
            paths_sec["scansioni_inbox"] = None
            migrated_paths["scansioni_inbox"] = None
        else:
            paths_sec["scansioni_inbox"] = scans_cand
            migrated_paths["scansioni_inbox"] = scans_cand
    else:
        existing_scans = _extract_raw_path_candidate(paths_sec.get("scansioni_inbox"))
        if existing_scans is None or _is_demo_sandbox_path(existing_scans):
            paths_sec["scansioni_inbox"] = None
        if "scansioni_inbox" in percorsi_sec:
            migrated_paths["scansioni_inbox"] = paths_sec["scansioni_inbox"]

    # 2. Aggiornamento canali_comunicazione.telegram.percorso_inbox -> runtime://inbox_telegram
    telegram_inbox_updated = False
    canali = migrated.get("canali_comunicazione")
    if isinstance(canali, dict) and isinstance(canali.get("telegram"), dict):
        tg = canali["telegram"]
        old_inbox = tg.get("percorso_inbox")
        old_inbox_str = str(old_inbox or "").strip()
        if (
            old_inbox_str != "runtime://inbox_telegram"
            and (
                old_inbox_str.lower() == "inbox_telegram"
                or _is_placeholder(old_inbox_str)
                or _is_absolute_os_path(old_inbox_str)
            )
        ):
            tg["percorso_inbox"] = "runtime://inbox_telegram"
            telegram_inbox_updated = True

    # 3. Rimozione definitiva delle sezioni di percorsi locali dal profilo tracciato su Git
    removed_sections = []
    for legacy_sec in ("percorsi_locali", "storage_e_percorsi", "fonti_dati_percorsi"):
        if legacy_sec in migrated:
            del migrated[legacy_sec]
            removed_sections.append(legacy_sec)

    already_migrated = (
        not removed_sections
        and not telegram_inbox_updated
        and local_cfg_existed
    )

    _assert_no_secrets_in_email_accounts(migrated)

    backups = {}
    if not dry_run:
        save_local_machine_config(local_cfg, user_root=eff_user_root, engine_root=ENGINE_ROOT)
        if md_path.exists():
            md_bak = md_path.with_name(md_path.name + ".bak")
            shutil.copy2(md_path, md_bak)
            backups["md_bak"] = str(md_bak)
        analysis = analyze_profile_status(migrated, user_root=eff_user_root, profile_path=profile_path)
        updated_at = _set_profile_meta_timestamps(migrated, analysis["overall_status"])
        save_profile(migrated, profile_path)
        json_bak = profile_path.with_suffix(".json.bak")
        if json_bak.exists():
            backups["json_bak"] = str(json_bak)
        md_content = generate_markdown(migrated, md_path, profile_path=profile_path, user_root=eff_user_root)
    else:
        analysis = analyze_profile_status(migrated, user_root=eff_user_root, profile_path=profile_path)
        updated_at = _get_updated_at(migrated) or datetime.now().isoformat()[:19]
        md_content = ""

    serialized_json = json.dumps(migrated, indent=2, ensure_ascii=False)
    windows_paths_in_json = _find_windows_abs_paths(serialized_json, ignore_file_uri=False)
    windows_paths_in_md = _find_windows_abs_paths(md_content, ignore_file_uri=True) if md_content else []

    result = {
        "success": True,
        "dry_run": dry_run,
        "already_migrated": already_migrated,
        "profile_path": str(profile_path),
        "md_path": str(md_path),
        "local_machine_path": str(local_cfg_path),
        "migrated_paths": migrated_paths,
        "removed_sections": removed_sections,
        "cleaned_demo_paths": cleaned_demo_paths,
        "telegram_inbox_updated": telegram_inbox_updated,
        "windows_paths_in_json": windows_paths_in_json,
        "windows_paths_in_md": windows_paths_in_md,
        "onboarding_status": analysis["overall_status"],
        "completion_percentage": analysis["completion_percentage"],
        "updated_at": updated_at,
        "backups": backups,
        "local_machine_config": local_cfg,
    }
    if dry_run:
        result["migrated_profile"] = migrated
    return result


# ============================================================================
# CHECK-DOMAIN PER PROTOCOLLO LAZY-DISCOVERY DISCRETO
# ============================================================================

DOMAIN_MAP = {
    "rubrica": ("rubrica", "la Rubrica Contatti aziendale (archivio contatti)"),
    "rubrica_contatti": ("rubrica", "la Rubrica Contatti aziendale (archivio contatti)"),
    "contatti": ("rubrica", "la Rubrica Contatti aziendale (archivio contatti)"),
    "pec": ("pec", "la casella PEC aziendale"),
    "posta_certificata": ("pec", "la casella PEC aziendale"),
    "nas": ("nas", "l'archivio condiviso NAS aziendale"),
    "nas_archivio": ("nas", "l'archivio condiviso NAS aziendale"),
    "rete": ("nas", "l'archivio condiviso NAS aziendale"),
    "scansioni": ("scansioni", "la cartella Scansioni della multifunzione"),
    "scansioni_inbox": ("scansioni", "la cartella Scansioni della multifunzione"),
    "iban": ("iban", "l'IBAN aziendale per i pagamenti"),
    "banca": ("iban", "l'IBAN aziendale per i pagamenti"),
    "conto": ("iban", "l'IBAN aziendale per i pagamenti"),
    "fisco": ("partita_iva", "i dati fiscali e la Partita IVA"),
    "partita_iva": ("partita_iva", "la Partita IVA aziendale"),
    "piva": ("partita_iva", "la Partita IVA aziendale"),
    "codice_fiscale": ("codice_fiscale", "il Codice Fiscale aziendale"),
    "cf": ("codice_fiscale", "il Codice Fiscale aziendale"),
    "sdi": ("sdi", "il Codice Destinatario SDI"),
    "telegram": ("telegram", "il Cassetto d'Ingresso Telegram"),
    "cassetto_telegram": ("telegram", "il Cassetto d'Ingresso Telegram"),
    "email": ("email_ordinaria", "la casella di posta elettronica ordinaria"),
    "email_ordinaria": ("email_ordinaria", "la casella di posta elettronica ordinaria"),
    "calendario": ("calendario", "il Calendario primario delle lezioni e appuntamenti"),
    "sqlite_db": ("sqlite_db", "il Database SQLite primario di back-office"),
    "bacheca": ("bacheca_agenti", "la Bacheca Agenti condivisa (Google Drive / Locale)"),
    "bacheca_agenti": ("bacheca_agenti", "la Bacheca Agenti condivisa (Google Drive / Locale)"),
    "gestionale": ("gestionale", "il software gestionale di fatturazione"),
    "work_dir": ("work_dir", "la Cartella Documenti di Lavoro locale (`work://`)"),
    "cartella_lavoro": ("work_dir", "la Cartella Documenti di Lavoro locale (`work://`)"),
    "cartella_documenti_lavoro": ("work_dir", "la Cartella Documenti di Lavoro locale (`work://`)"),
    "android": ("smartphone_android", "lo smartphone Android (bridge USB/Wi-Fi)"),
    "smartphone": ("smartphone_android", "lo smartphone Android (bridge USB/Wi-Fi)"),
    "telefono": ("smartphone_android", "lo smartphone Android (bridge USB/Wi-Fi)"),
    "cellulare": ("smartphone_android", "lo smartphone Android (bridge USB/Wi-Fi)"),
    "smartphone_android": ("smartphone_android", "lo smartphone Android (bridge USB/Wi-Fi)"),
}


def check_domain(
    domain_query: str,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    md_path: Path | None = None,
    auto_init: bool = False,
    user_root: Path | None = None,
) -> dict:
    """
    Verifica se un dominio o canale è configurato.
    Se non configurato, genera la nota discreta Just-in-Time per l'agente.
    """
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )
    analysis = analyze_profile_status(profile, user_root=user_root, profile_path=profile_path)
    checks = analysis["domain_checks"]

    q = domain_query.strip().lower()
    if q not in DOMAIN_MAP:
        key = q
        res_name = f"la risorsa '{domain_query}'"
    else:
        key, res_name = DOMAIN_MAP[q]

    is_configured = checks.get(key, False)

    if not is_configured:
        footer_note = f"Nota: se vuoi, possiamo collegare {res_name} (tramite la procedura di configurazione SYS-000) così in futuro troverò i dati in automatico."
        return {
            "configured": False,
            "domain": q,
            "domain_key": key,
            "resource_name": res_name,
            "lazy_footer_note": footer_note,
            "quickboot_hint": "python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field ... --value ...",
        }
    out = {
        "configured": True,
        "domain": q,
        "domain_key": key,
        "resource_name": res_name,
        "lazy_footer_note": None,
    }
    if key == "smartphone_android":
        android_cfg = _extract_android_cfg(profile) or {}
        out["smartphone_android"] = android_cfg
        out["usage_hint"] = android_cfg.get("tool_hint", DEFAULT_ANDROID_TOOL_HINT)
    return out


# ============================================================================
# GESTIONE CASELLE EMAIL & PEC (canali_comunicazione.email_accounts)
# ============================================================================

def list_email_accounts(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    md_path: Path | None = None,
    auto_init: bool = False,
) -> list:
    """Restituisce l'elenco degli account registrati in canali_comunicazione.email_accounts."""
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )
    canali = profile.get("canali_comunicazione", {})
    accounts = canali.get("email_accounts", [])
    return accounts if isinstance(accounts, list) else []


def add_email_account(
    alias: str,
    email: str,
    imap_host: str,
    imap_port: int = 993,
    imap_ssl=None,
    smtp_host: str | None = None,
    smtp_port: int = 465,
    smtp_ssl=None,
    tipo: str = "standard",
    provider: str = "",
    display_name: str = "",
    drafts_folder: str = "",
    sent_folder: str = "",
    is_default: bool = False,
    is_default_pec: bool = False,
    monitor_in_watcher: bool = True,
    transport: str = "auto",
    stato: str = "CONFIGURATO",
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    auto_init: bool = False,
    user_root: Path | None = None,
) -> dict:
    """Valida e upserta un account email/PEC non sensibile in canali_comunicazione.email_accounts."""
    alias_norm = (alias or "").strip().lower()
    if not ALIAS_SLUG_REGEX.match(alias_norm):
        raise ValueError(
            f"Alias non valido: '{alias}'. Usare uno slug lowercase conforme a ^[a-z0-9][a-z0-9_-]*$."
        )

    email_res = validate_email(email)
    if not email_res["valid"]:
        raise ValueError(email_res["error"])
    email_norm = email_res["email_normalized"]

    imap_host_clean = (imap_host or "").strip()
    if not imap_host_clean:
        raise ValueError("imap_host non può essere vuoto.")

    if imap_port not in ALLOWED_IMAP_PORTS:
        raise ValueError(f"Porta IMAP non supportata: {imap_port} (consentite: 993, 143).")
    if smtp_port not in ALLOWED_SMTP_PORTS:
        raise ValueError(f"Porta SMTP non supportata: {smtp_port} (consentite: 465, 587).")

    imap_ssl_val = _parse_optional_bool(imap_ssl, default=(imap_port == 993), flag_name="--imap-ssl")
    smtp_ssl_val = _parse_optional_bool(smtp_ssl, default=(smtp_port == 465), flag_name="--smtp-ssl")
    smtp_host_clean = (smtp_host or "").strip() or imap_host_clean

    tipo_norm = (tipo or "standard").strip().lower()
    if tipo_norm not in ("standard", "pec"):
        raise ValueError(f"Tipo account non valido: '{tipo}' (atteso standard|pec).")

    transport_norm = (transport or "auto").strip().lower()
    if transport_norm not in ("auto", "direct", "worker"):
        raise ValueError(f"Transport non valido: '{transport}' (atteso auto|direct|worker).")

    stato_norm = (stato or "CONFIGURATO").strip().upper()
    if stato_norm not in ("CONFIGURATO", "DISABILITATO"):
        raise ValueError(f"Stato account non valido: '{stato}' (atteso CONFIGURATO|DISABILITATO).")

    profile_path = Path(profile_path)
    md_path = Path(md_path)
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )

    canali = profile.setdefault("canali_comunicazione", {})
    accounts = canali.get("email_accounts")
    if not isinstance(accounts, list):
        accounts = []
        canali["email_accounts"] = accounts

    existing_idx = next(
        (i for i, a in enumerate(accounts) if isinstance(a, dict) and str(a.get("alias", "")).lower() == alias_norm),
        None,
    )
    existing_entry = accounts[existing_idx] if existing_idx is not None else None

    make_default = bool(is_default) or (len(accounts) == 0) or (
        existing_entry is not None and bool(existing_entry.get("is_default")) and not any(
            isinstance(a, dict) and i != existing_idx and a.get("is_default") for i, a in enumerate(accounts)
        )
    )

    if tipo_norm == "pec":
        other_default_pec = any(
            isinstance(a, dict)
            and i != existing_idx
            and str(a.get("tipo", "")).strip().lower() == "pec"
            and str(a.get("stato", "CONFIGURATO")).strip().upper() != "DISABILITATO"
            and bool(a.get("is_default_pec"))
            for i, a in enumerate(accounts)
        )
        make_default_pec = bool(is_default_pec) or (
            existing_entry is not None and bool(existing_entry.get("is_default_pec")) and not other_default_pec
        ) or (not other_default_pec and stato_norm != "DISABILITATO")
    else:
        make_default_pec = False

    entry = {
        "alias": alias_norm,
        "email": email_norm,
        "display_name": (display_name or "").strip(),
        "tipo": tipo_norm,
        "provider": (provider or "").strip(),
        "imap_host": imap_host_clean,
        "imap_port": int(imap_port),
        "imap_ssl": imap_ssl_val,
        "smtp_host": smtp_host_clean,
        "smtp_port": int(smtp_port),
        "smtp_ssl": smtp_ssl_val,
    }
    drafts_clean = (drafts_folder or "").strip()
    if drafts_clean:
        entry["drafts_folder"] = drafts_clean
    sent_clean = (sent_folder or "").strip()
    if sent_clean:
        entry["sent_folder"] = sent_clean
    entry["is_default"] = make_default
    entry["is_default_pec"] = make_default_pec
    entry["monitor_in_watcher"] = bool(monitor_in_watcher)
    entry["transport"] = transport_norm
    entry["stato"] = stato_norm

    if make_default:
        for acc in accounts:
            if isinstance(acc, dict):
                acc["is_default"] = False

    if make_default_pec and tipo_norm == "pec":
        for acc in accounts:
            if isinstance(acc, dict) and str(acc.get("tipo", "")).strip().lower() == "pec":
                acc["is_default_pec"] = False

    if existing_idx is not None:
        accounts[existing_idx] = entry
        action = "updated"
    else:
        accounts.append(entry)
        action = "added"

    # Sincronizzazione retrocompatibile con campi email_ordinaria / pec
    if tipo_norm == "standard":
        email_ord = canali.setdefault("email_ordinaria", {})
        prev_primary = email_ord.get("indirizzo_primario")
        if _is_placeholder(prev_primary) or bool(is_default):
            if (
                not _is_placeholder(prev_primary)
                and str(prev_primary).strip().lower() != email_norm.lower()
                and _is_placeholder(email_ord.get("indirizzo_secondario"))
            ):
                email_ord["indirizzo_secondario"] = str(prev_primary).strip()
            email_ord["indirizzo_primario"] = email_norm
            if _is_placeholder(email_ord.get("tipo")):
                email_ord["tipo"] = "imap"
            email_ord["stato"] = "CONFIGURATO"
    elif tipo_norm == "pec":
        pec_cfg = canali.setdefault("pec", {})
        if _is_placeholder(pec_cfg.get("indirizzo")) or bool(is_default_pec):
            pec_cfg["indirizzo"] = email_norm
            if entry["provider"]:
                pec_cfg["provider"] = entry["provider"]
            pec_cfg["account_key"] = alias_norm
            pec_cfg["stato"] = "CONFIGURATO"

    analysis = analyze_profile_status(profile, user_root=user_root, profile_path=profile_path)
    updated_at = _set_profile_meta_timestamps(profile, analysis["overall_status"])

    save_profile(profile, profile_path)
    generate_markdown(profile, md_path, profile_path=profile_path, user_root=user_root)

    return {
        "success": True,
        "action": action,
        "account": entry,
        "total_accounts": len(accounts),
        "onboarding_status": _get_onboarding_status(profile),
        "updated_at": updated_at,
        "last_updated": updated_at,
    }


def remove_email_account(
    alias: str,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    auto_init: bool = False,
    user_root: Path | None = None,
) -> dict:
    """Rimuove un account email/PEC da canali_comunicazione.email_accounts per alias."""
    alias_norm = (alias or "").strip().lower()
    if not alias_norm:
        raise ValueError("Alias non può essere vuoto.")

    profile_path = Path(profile_path)
    md_path = Path(md_path)
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )

    canali = profile.setdefault("canali_comunicazione", {})
    accounts = canali.get("email_accounts")
    if not isinstance(accounts, list):
        raise ValueError(f"Account email '{alias_norm}' non trovato (nessun account configurato).")

    target_idx = next(
        (i for i, a in enumerate(accounts) if isinstance(a, dict) and str(a.get("alias", "")).lower() == alias_norm),
        None,
    )
    if target_idx is None:
        raise ValueError(f"Account email '{alias_norm}' non trovato.")

    removed = accounts.pop(target_idx)
    if removed.get("is_default") and accounts:
        for acc in accounts:
            if isinstance(acc, dict) and acc.get("stato", "CONFIGURATO") == "CONFIGURATO":
                acc["is_default"] = True
                break

    if removed.get("is_default_pec"):
        next_pec = next(
            (
                acc for acc in accounts
                if isinstance(acc, dict)
                and str(acc.get("tipo", "")).strip().lower() == "pec"
                and str(acc.get("stato", "CONFIGURATO")).strip().upper() == "CONFIGURATO"
            ),
            None,
        )
        pec_cfg = canali.setdefault("pec", {})
        if next_pec is not None:
            next_pec["is_default_pec"] = True
            pec_cfg["indirizzo"] = str(next_pec.get("email") or PLACEHOLDER)
            pec_cfg["provider"] = str(next_pec.get("provider") or PLACEHOLDER)
            pec_cfg["account_key"] = str(next_pec.get("alias") or PLACEHOLDER)
            pec_cfg["stato"] = "CONFIGURATO"
        elif str(pec_cfg.get("account_key") or "").strip().lower() == alias_norm:
            pec_cfg["indirizzo"] = PLACEHOLDER
            pec_cfg["provider"] = PLACEHOLDER
            pec_cfg["account_key"] = PLACEHOLDER
            pec_cfg["stato"] = PLACEHOLDER

    analysis = analyze_profile_status(profile, user_root=user_root, profile_path=profile_path)
    updated_at = _set_profile_meta_timestamps(profile, analysis["overall_status"])

    save_profile(profile, profile_path)
    generate_markdown(profile, md_path, profile_path=profile_path, user_root=user_root)

    return {
        "success": True,
        "action": "removed",
        "alias": alias_norm,
        "remaining_accounts": len(accounts),
        "onboarding_status": _get_onboarding_status(profile),
        "updated_at": updated_at,
        "last_updated": updated_at,
    }


def _format_email_accounts_table(accounts: list) -> str:
    if not accounts:
        return "Nessun account email configurato in canali_comunicazione.email_accounts."
    lines = [
        f"Caselle email/PEC configurate ({len(accounts)}):",
        f"{'ALIAS':<20} {'EMAIL':<30} {'TIPO':<10} {'IMAP':<28} {'SMTP':<28} {'DEF':<4} {'TRANSPORT'}",
        "-" * 130,
    ]
    for acc in accounts:
        if not isinstance(acc, dict):
            continue
        imap_str = f"{acc.get('imap_host', '')}:{acc.get('imap_port', 993)}({'SSL' if acc.get('imap_ssl', True) else 'STARTTLS'})"
        smtp_str = f"{acc.get('smtp_host', '')}:{acc.get('smtp_port', 465)}({'SSL' if acc.get('smtp_ssl', True) else 'STARTTLS'})"
        def_str = "*" if acc.get("is_default") else ""
        lines.append(
            f"{str(acc.get('alias', '')):<20} {str(acc.get('email', '')):<30} {str(acc.get('tipo', 'standard')):<10} "
            f"{imap_str:<28} {smtp_str:<28} {def_str:<4} {acc.get('transport', 'auto')}"
        )
    return "\n".join(lines)


# ============================================================================
# GESTIONE SMARTPHONE ANDROID OPZIONALE (archivi_e_integrazioni.smartphone_android)
# ============================================================================

def get_android_device(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    md_path: Path | None = None,
    auto_init: bool = False,
) -> dict | None:
    """Restituisce la configurazione smartphone Android se presente nel profilo, altrimenti None."""
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )
    return _extract_android_cfg(profile)


def set_android_device(
    *,
    brand: str | None = None,
    model: str | None = None,
    android_version: str | None = None,
    usb_serial: str | None = None,
    transport: str | None = None,
    connection_mode: str | None = None,
    tcpip_port: int | None = None,
    last_endpoint: str | None = None,
    is_samsung: bool | None = None,
    stato: str = "CONFIGURATO",
    notes: str | None = None,
    tool_hint: str | None = None,
    skill_ref: str | None = None,
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    auto_init: bool = False,
    user_root: Path | None = None,
) -> dict:
    """Registra o aggiorna (merge non distruttivo) archivi_e_integrazioni.smartphone_android."""
    stato_norm = (stato or "CONFIGURATO").strip().upper()
    if stato_norm not in ALLOWED_ANDROID_STATES:
        raise ValueError(f"Stato smartphone_android non valido: '{stato}' (atteso CONFIGURATO|DISABILITATO).")

    if transport is not None:
        transport_norm = str(transport).strip().lower()
        if transport_norm not in ALLOWED_ANDROID_TRANSPORTS:
            raise ValueError(f"Trasporto non valido: '{transport}' (atteso wireless|usb).")
    else:
        transport_norm = None

    if connection_mode is not None:
        mode_norm = str(connection_mode).strip().lower()
        if mode_norm not in ALLOWED_ANDROID_MODES:
            raise ValueError(
                f"connection_mode non valido: '{connection_mode}' (atteso hotspot_tcpip|wifi_tcpip|mdns|usb)."
            )
    else:
        mode_norm = None

    port_val: int | None = None
    if tcpip_port is not None:
        port_val = int(tcpip_port)
        if port_val < 1 or port_val > 65535:
            raise ValueError(f"Porta tcpip fuori range (1-65535): {port_val}")

    # Guardia portabilità: nessun path assoluto Windows nel profilo tracciato su Git
    for field_name, field_val in (
        ("brand", brand),
        ("model", model),
        ("android_version", android_version),
        ("usb_serial", usb_serial),
        ("last_endpoint", last_endpoint),
        ("notes", notes),
        ("tool_hint", tool_hint),
        ("skill_ref", skill_ref),
    ):
        if field_val is not None and _is_windows_abs_path(str(field_val)):
            raise ValueError(
                f"BLOCCO PORTABILITÀ: percorso assoluto Windows non consentito in smartphone_android.{field_name}."
            )

    profile_path = Path(profile_path)
    md_path = Path(md_path)
    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )

    archivi = profile.setdefault("archivi_e_integrazioni", {})
    existing = archivi.get("smartphone_android") if isinstance(archivi.get("smartphone_android"), dict) else None
    action = "updated" if existing is not None else "added"
    entry: dict = copy.deepcopy(existing) if existing is not None else {}

    now_iso = datetime.now().isoformat()[:19]
    entry["stato"] = stato_norm
    entry.setdefault("initialized_at", now_iso)
    entry["last_connected_at"] = now_iso

    updates = {
        "brand": brand.strip() if isinstance(brand, str) else None,
        "model": model.strip() if isinstance(model, str) else None,
        "android_version": android_version.strip() if isinstance(android_version, str) else None,
        "usb_serial": usb_serial.strip() if isinstance(usb_serial, str) else None,
        "transport": transport_norm,
        "connection_mode": mode_norm,
        "tcpip_port": port_val,
        "last_endpoint": last_endpoint.strip() if isinstance(last_endpoint, str) else None,
        "notes": notes.strip() if isinstance(notes, str) else None,
        "tool_hint": tool_hint.strip() if isinstance(tool_hint, str) else None,
        "skill_ref": skill_ref.strip() if isinstance(skill_ref, str) else None,
    }
    for k, v in updates.items():
        if v is not None and v != "":
            entry[k] = v

    if is_samsung is not None:
        entry["is_samsung"] = bool(is_samsung)
    elif entry.get("brand"):
        entry["is_samsung"] = str(entry["brand"]).strip().lower() == "samsung"

    entry.setdefault("tcpip_port", 5555)
    entry.setdefault("tool_hint", DEFAULT_ANDROID_TOOL_HINT)
    entry.setdefault("skill_ref", DEFAULT_ANDROID_SKILL_REF)

    # Pulizia di eventuali chiavi nulle o fuori schema
    entry = {k: v for k, v in entry.items() if k in ALLOWED_ANDROID_KEYS and v is not None}

    archivi["smartphone_android"] = entry

    analysis = analyze_profile_status(profile, user_root=eff_user_root, profile_path=profile_path)
    updated_at = _set_profile_meta_timestamps(profile, analysis["overall_status"])

    save_profile(profile, profile_path)
    generate_markdown(profile, md_path, profile_path=profile_path, user_root=eff_user_root)

    return {
        "success": True,
        "action": action,
        "smartphone_android": entry,
        "onboarding_status": _get_onboarding_status(profile),
        "updated_at": updated_at,
    }


def remove_android_device(
    profile_path: Path = DEFAULT_PROFILE_PATH,
    md_path: Path = DEFAULT_MD_PATH,
    template_path: Path = DEFAULT_TEMPLATE_PATH,
    auto_init: bool = False,
    user_root: Path | None = None,
) -> dict:
    """Rimuove archivi_e_integrazioni.smartphone_android dal profilo (idempotente)."""
    profile_path = Path(profile_path)
    md_path = Path(md_path)
    eff_user_root = _resolve_effective_user_root(user_root=user_root, profile_path=profile_path)
    profile = load_profile(
        profile_path,
        template_path=template_path,
        md_path=md_path,
        auto_init=auto_init,
    )

    archivi = profile.setdefault("archivi_e_integrazioni", {})
    removed = "smartphone_android" in archivi
    if removed:
        del archivi["smartphone_android"]
        analysis = analyze_profile_status(profile, user_root=eff_user_root, profile_path=profile_path)
        updated_at = _set_profile_meta_timestamps(profile, analysis["overall_status"])
        save_profile(profile, profile_path)
        generate_markdown(profile, md_path, profile_path=profile_path, user_root=eff_user_root)
    else:
        updated_at = _get_updated_at(profile)

    return {
        "success": True,
        "removed": removed,
        "onboarding_status": _get_onboarding_status(profile),
        "updated_at": updated_at,
    }


# ============================================================================
# ENTRY POINT CLI
# ============================================================================

def _add_common_path_args(subparser: argparse.ArgumentParser, include_md: bool = True) -> None:
    """Registra i flag comuni (--user-root, --profile, --template, opzionalmente --md)."""
    subparser.add_argument("--user-root", default=argparse.SUPPRESS, help="Override cartella utente (<USER_ROOT>)")
    subparser.add_argument("--profile", default=None, help="Percorso del profilo JSON")
    subparser.add_argument("--template", default=argparse.SUPPRESS, help="Percorso del template JSON di inizializzazione")
    if include_md:
        subparser.add_argument("--md", default=None, help="Percorso di PROFILO_AZIENDA.md")


def main():
    parser = argparse.ArgumentParser(
        description="quickboot_manager.py - Motore Onboarding & Profilo Azienda SYS-000 (v2.0)"
    )
    parser.add_argument("--user-root", default=None, help="Override cartella utente (<USER_ROOT>)")
    parser.add_argument("--template", default=None, help="Percorso del template JSON di inizializzazione")
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # Comando status
    p_status = subparsers.add_parser("status", help="Visualizza lo stato e la diagnostica del profilo aziendale")
    _add_common_path_args(p_status, include_md=True)
    p_status.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")

    # Comando show
    p_show = subparsers.add_parser("show", help="Mostra il profilo aziendale corrente (riepilogo formattato o JSON)")
    _add_common_path_args(p_show, include_md=True)
    p_show.add_argument("--json", action="store_true", help="Restituisce il profilo completo in JSON")

    # Comando migrate-v2
    p_mig = subparsers.add_parser(
        "migrate-v2",
        help="Migra in modo idempotente il profilo aziendale allo schema canonico v2.0 (con backup .bak)",
    )
    p_mig.add_argument(
        "--clean-demo",
        dest="clean_demo",
        action="store_true",
        default=True,
        help="Pulisce i path demo Demo_Sandbox_AB da archivio_nas e rubrica_contatti (default: attivo)",
    )
    p_mig.add_argument(
        "--no-clean-demo",
        dest="clean_demo",
        action="store_false",
        help="Preserva eventuali path personalizzati o Demo_Sandbox_AB senza resettarli",
    )
    p_mig.add_argument("--profile-slug", default=None, help="Imposta meta.profile_slug (es. sergon)")
    p_mig.add_argument("--dry-run", action="store_true", help="Simula la migrazione senza scrivere file su disco")
    p_mig.add_argument("--json", action="store_true", help="Restituisce il report di migrazione in JSON")
    _add_common_path_args(p_mig, include_md=True)

    # Comando migrate-local-paths
    p_mig_lp = subparsers.add_parser(
        "migrate-local-paths",
        help="Migra i percorsi locali dal profilo a config/local_machine.json (gitignored) e aggiorna telegram inbox a runtime://",
    )
    p_mig_lp.add_argument("--dry-run", action="store_true", help="Simula la migrazione senza scrivere file su disco")
    p_mig_lp.add_argument("--json", action="store_true", help="Restituisce il report di migrazione in JSON")
    _add_common_path_args(p_mig_lp, include_md=True)

    # Comando local-paths (show | set)
    p_local_paths = subparsers.add_parser(
        "local-paths",
        help="Visualizza o imposta i mount locali in config/local_machine.json (gitignored)",
    )
    local_paths_sub = p_local_paths.add_subparsers(dest="local_paths_action", help="Sottocomando local-paths")

    p_lp_show = local_paths_sub.add_parser("show", help="Mostra i mount locali effettivi risolti")
    _add_common_path_args(p_lp_show, include_md=False)
    p_lp_show.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")

    p_lp_set = local_paths_sub.add_parser("set", help="Imposta un campo in config/local_machine.json")
    p_lp_set.add_argument(
        "--field",
        required=True,
        help="Campo (cartella_documenti_lavoro, cartella_video, archivio_nas, scansioni_inbox, machine_name, os, drive_mirror.*)",
    )
    p_lp_set.add_argument("--value", required=True, help="Valore (supporta null/none e true/false)")
    _add_common_path_args(p_lp_set, include_md=False)
    p_lp_set.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")

    # Comando set
    p_set = subparsers.add_parser("set", help="Aggiorna un campo del profilo aziendale con validazione automatica")
    p_set.add_argument("--field", required=True, help="Percorso campo a punti (es. coordinate_bancarie.iban_principali[0].iban)")
    p_set.add_argument("--value", required=True, help="Nuovo valore da impostare")
    _add_common_path_args(p_set, include_md=True)

    # Comando check-domain
    p_check = subparsers.add_parser("check-domain", help="Verifica se un canale/dominio è configurato (Lazy-Discovery)")
    p_check.add_argument("domain", help="Nome dominio o risorsa (es. pec, rubrica, nas, iban, fisco)")
    _add_common_path_args(p_check, include_md=True)

    # Comando regenerate-md
    p_regen = subparsers.add_parser("regenerate-md", help="Rigenera forzatamente PROFILO_AZIENDA.md dal JSON")
    _add_common_path_args(p_regen, include_md=True)

    # Comando list-email-accounts
    p_list_email = subparsers.add_parser(
        "list-email-accounts",
        help="Elenca gli account configurati in canali_comunicazione.email_accounts",
    )
    _add_common_path_args(p_list_email, include_md=True)
    p_list_email.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")

    # Comando add-email-account
    p_add_email = subparsers.add_parser(
        "add-email-account",
        help="Aggiunge o aggiorna (upsert per alias) un account email/PEC (solo metadati non sensibili)",
    )
    p_add_email.add_argument("--alias", required=True, help="Slug univoco dell'account (es. netsons_andrea)")
    p_add_email.add_argument("--email", required=True, help="Indirizzo email o PEC")
    p_add_email.add_argument("--imap-host", required=True, help="Host server IMAP")
    p_add_email.add_argument("--imap-port", type=int, default=993, help="Porta IMAP (993 o 143, default 993)")
    p_add_email.add_argument("--imap-ssl", default=None, help="true|false (default: true su 993, false su 143)")
    p_add_email.add_argument("--smtp-host", default=None, help="Host server SMTP (default: imap-host)")
    p_add_email.add_argument("--smtp-port", type=int, default=465, help="Porta SMTP (465 o 587, default 465)")
    p_add_email.add_argument("--smtp-ssl", default=None, help="true|false (default: true su 465, false su 587)")
    p_add_email.add_argument("--tipo", choices=["standard", "pec"], default="standard", help="Tipo casella (default: standard)")
    p_add_email.add_argument("--provider", default="", help="Nome provider (es. netsons, aruba, aruba_pec)")
    p_add_email.add_argument("--display-name", default="", help="Nome visualizzato mittente")
    p_add_email.add_argument("--drafts-folder", default="", help="Cartella IMAP bozze (es. INBOX.Drafts)")
    p_add_email.add_argument("--sent-folder", default="", help="Cartella IMAP inviata (es. INBOX.Sent)")
    p_add_email.add_argument("--default", dest="is_default", action="store_true", help="Imposta come account predefinito")
    p_add_email.add_argument("--default-pec", dest="is_default_pec", action="store_true", help="Imposta come casella PEC predefinita")
    p_add_email.add_argument("--no-watcher", dest="no_watcher", action="store_true", help="Esclude la casella dal monitoraggio automatico del Watcher")
    p_add_email.add_argument("--transport", choices=["auto", "direct", "worker"], default="auto", help="Modalità trasporto")
    p_add_email.add_argument("--stato", choices=["CONFIGURATO", "DISABILITATO"], default="CONFIGURATO", help="Stato operativo")
    p_add_email.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_common_path_args(p_add_email, include_md=True)

    # Comando remove-email-account
    p_rm_email = subparsers.add_parser(
        "remove-email-account",
        help="Rimuove un account email/PEC per alias da canali_comunicazione.email_accounts",
    )
    p_rm_email.add_argument("--alias", required=True, help="Slug dell'account da rimuovere")
    p_rm_email.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_common_path_args(p_rm_email, include_md=True)

    # Comando set-android-device
    p_set_and = subparsers.add_parser(
        "set-android-device",
        help="Registra o aggiorna la configurazione opzionale dello smartphone Android nel profilo",
    )
    p_set_and.add_argument("--brand", default=None)
    p_set_and.add_argument("--model", default=None)
    p_set_and.add_argument("--android-version", default=None)
    p_set_and.add_argument("--usb-serial", default=None)
    p_set_and.add_argument("--transport", choices=["wireless", "usb"], default=None)
    p_set_and.add_argument("--connection-mode", choices=["hotspot_tcpip", "wifi_tcpip", "mdns", "usb"], default=None)
    p_set_and.add_argument("--tcpip-port", type=int, default=None)
    p_set_and.add_argument("--last-endpoint", default=None)
    p_set_and.add_argument("--is-samsung", default=None, help="true|false (auto-rilevato dal brand se omesso)")
    p_set_and.add_argument("--stato", choices=["CONFIGURATO", "DISABILITATO"], default="CONFIGURATO")
    p_set_and.add_argument("--notes", default=None)
    p_set_and.add_argument("--tool-hint", default=None)
    p_set_and.add_argument("--skill-ref", default=None)
    p_set_and.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_common_path_args(p_set_and, include_md=True)

    # Comando remove-android-device
    p_rm_and = subparsers.add_parser(
        "remove-android-device",
        help="Rimuove la configurazione smartphone Android dal profilo (idempotente)",
    )
    p_rm_and.add_argument("--json", action="store_true", help="Restituisce l'output in formato JSON")
    _add_common_path_args(p_rm_and, include_md=True)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    try:
        user_root_arg = getattr(args, "user_root", None)
        profile_arg = getattr(args, "profile", None)
        md_arg = getattr(args, "md", None)
        template_arg = getattr(args, "template", None)

        effective_user_root = _resolve_effective_user_root(
            user_root=user_root_arg,
            profile_path=profile_arg,
        )
        default_profile_for_root = get_profilo_azienda_json(user_root=effective_user_root, engine_root=ENGINE_ROOT)
        default_md_for_root = get_profilo_azienda_md(user_root=effective_user_root, engine_root=ENGINE_ROOT)

        profile_path = Path(profile_arg).expanduser() if profile_arg else default_profile_for_root
        md_path = Path(md_arg).expanduser() if md_arg else default_md_for_root
        template_path = Path(template_arg).expanduser() if template_arg else DEFAULT_TEMPLATE_PATH

        is_canonical_default = (profile_arg is None) or (profile_path.resolve() == default_profile_for_root.resolve())
        auto_init = is_canonical_default or (template_arg is not None)

        if args.command == "status":
            profile = load_profile(
                profile_path,
                template_path=template_path,
                md_path=md_path,
                auto_init=auto_init,
            )
            analysis = analyze_profile_status(profile, user_root=effective_user_root, profile_path=profile_path)
            if args.json:
                json_out = {k: v for k, v in analysis.items() if not k.startswith("_")}
                print(json.dumps(json_out, indent=2, ensure_ascii=False))
            else:
                print(format_status_report(analysis))

        elif args.command == "show":
            profile = load_profile(
                profile_path,
                template_path=template_path,
                md_path=md_path,
                auto_init=auto_init,
            )
            if args.json:
                print(json.dumps(profile, indent=2, ensure_ascii=False))
            else:
                print(format_profile_show(profile, user_root=effective_user_root, profile_path=profile_path))

        elif args.command == "migrate-v2":
            res = migrate_profile_to_v2(
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                clean_demo=args.clean_demo,
                profile_slug=args.profile_slug,
                dry_run=args.dry_run,
                user_root=effective_user_root,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                mode_lbl = "[DRY-RUN] " if res["dry_run"] else ""
                action_lbl = "normalizzato (già v2.0)" if res["already_v2"] else "migrato a schema v2.0"
                print(f"{mode_lbl}Profilo {action_lbl}: {res['profile_path']} (stato={res['onboarding_status']}, {res['completion_percentage']}%)")
                if res["backups"]:
                    print(f"  Backup creati: {res['backups']}")
                if res["cleaned_demo_paths"]:
                    print(f"  Path demo ripuliti: {', '.join(res['cleaned_demo_paths'])}")
                if res["extracted_for_archivi"]:
                    print(
                        "  Dati estratti fuori-profilo (da migrare in archivi/rubrica_contatti.json o MEMO.md): "
                        + ", ".join(res["extracted_for_archivi"].keys())
                    )

        elif args.command == "migrate-local-paths":
            res = migrate_local_paths(
                profile_path=profile_path,
                md_path=md_path,
                dry_run=args.dry_run,
                user_root=effective_user_root,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                mode_lbl = "[DRY-RUN] " if res["dry_run"] else ""
                status_lbl = "già migrato (idempotente)" if res["already_migrated"] else "migrato in config/local_machine.json"
                print(f"{mode_lbl}Percorsi locali {status_lbl}: {res['local_machine_path']}")
                if res["removed_sections"]:
                    print(f"  Sezioni rimosse dal profilo: {', '.join(res['removed_sections'])}")
                if res["telegram_inbox_updated"]:
                    print("  Telegram percorso_inbox aggiornato a: runtime://inbox_telegram")
                if res["backups"]:
                    print(f"  Backup creati: {res['backups']}")
                print(
                    f"  Check path assoluti Windows -> JSON: {len(res['windows_paths_in_json'])}, "
                    f"MD: {len(res['windows_paths_in_md'])}"
                )

        elif args.command == "local-paths":
            action = getattr(args, "local_paths_action", None)
            if action == "show":
                st = get_local_paths_status(user_root=effective_user_root, profile_path=profile_path)
                if args.json:
                    print(json.dumps(st, indent=2, ensure_ascii=False))
                else:
                    print(format_local_paths_show(st))
            elif action == "set":
                res = set_local_path_field(
                    field=args.field,
                    value=args.value,
                    user_root=effective_user_root,
                    profile_path=profile_path,
                )
                if args.json:
                    print(json.dumps(res, indent=2, ensure_ascii=False))
                else:
                    print(f"Campo '{res['field']}' aggiornato a {res['value']!r} in {res['local_machine_path']}")
            else:
                p_local_paths.print_help()
                sys.exit(1)

        elif args.command == "set":
            res = set_field(
                args.field,
                args.value,
                profile_path,
                md_path,
                template_path=template_path,
                auto_init=auto_init,
                user_root=effective_user_root,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))

        elif args.command == "check-domain":
            res = check_domain(
                args.domain,
                profile_path,
                template_path=template_path,
                md_path=md_path,
                auto_init=auto_init,
                user_root=effective_user_root,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))

        elif args.command == "regenerate-md":
            profile = load_profile(
                profile_path,
                template_path=template_path,
                md_path=md_path,
                auto_init=auto_init,
            )
            generate_markdown(profile, md_path, profile_path=profile_path, user_root=effective_user_root)
            print(f"PROFILO_AZIENDA.md rigenerato con successo da {profile_path}")

        elif args.command == "list-email-accounts":
            accounts = list_email_accounts(
                profile_path=profile_path,
                template_path=template_path,
                md_path=md_path,
                auto_init=auto_init,
            )
            if args.json:
                print(json.dumps({"count": len(accounts), "email_accounts": accounts}, indent=2, ensure_ascii=False))
            else:
                print(_format_email_accounts_table(accounts))

        elif args.command == "add-email-account":
            res = add_email_account(
                alias=args.alias,
                email=args.email,
                imap_host=args.imap_host,
                imap_port=args.imap_port,
                imap_ssl=args.imap_ssl,
                smtp_host=args.smtp_host,
                smtp_port=args.smtp_port,
                smtp_ssl=args.smtp_ssl,
                tipo=args.tipo,
                provider=args.provider,
                display_name=args.display_name,
                drafts_folder=args.drafts_folder,
                sent_folder=args.sent_folder,
                is_default=args.is_default,
                is_default_pec=args.is_default_pec,
                monitor_in_watcher=not args.no_watcher,
                transport=args.transport,
                stato=args.stato,
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=auto_init,
                user_root=effective_user_root,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                acc = res["account"]
                print(
                    f"Account '{acc['alias']}' ({acc['email']}) {res['action']} con successo "
                    f"(default={acc['is_default']}, totale={res['total_accounts']}). PROFILO_AZIENDA.md aggiornato."
                )

        elif args.command == "remove-email-account":
            res = remove_email_account(
                alias=args.alias,
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=auto_init,
                user_root=effective_user_root,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(
                    f"Account '{res['alias']}' rimosso con successo "
                    f"(rimanenti={res['remaining_accounts']}). PROFILO_AZIENDA.md aggiornato."
                )

        elif args.command == "set-android-device":
            is_samsung_val = (
                _parse_optional_bool(args.is_samsung, default=False, flag_name="--is-samsung")
                if args.is_samsung is not None
                else None
            )
            res = set_android_device(
                brand=args.brand,
                model=args.model,
                android_version=args.android_version,
                usb_serial=args.usb_serial,
                transport=args.transport,
                connection_mode=args.connection_mode,
                tcpip_port=args.tcpip_port,
                last_endpoint=args.last_endpoint,
                is_samsung=is_samsung_val,
                stato=args.stato,
                notes=args.notes,
                tool_hint=args.tool_hint,
                skill_ref=args.skill_ref,
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=auto_init,
                user_root=effective_user_root,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                dev = res["smartphone_android"]
                label = " ".join(p for p in (dev.get("brand"), dev.get("model")) if p).strip() or "Android"
                print(f"Smartphone Android '{label}' {res['action']} con successo. PROFILO_AZIENDA.md aggiornato.")

        elif args.command == "remove-android-device":
            res = remove_android_device(
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=auto_init,
                user_root=effective_user_root,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                msg = "rimosso dal profilo" if res["removed"] else "non presente nel profilo (nessuna modifica)"
                print(f"Smartphone Android {msg}. PROFILO_AZIENDA.md sincronizzato.")

    except Exception as e:
        print(json.dumps({"success": False, "error": str(e)}, indent=2, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
