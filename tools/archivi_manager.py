#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/archivi_manager.py
------------------------
Motore CLI e libreria Python (100% stdlib, Windows-safe) per la gestione
degli archivi strutturati utente (<USER_ROOT>/archivi/), del loro manifest
(`manifest.json`), della validazione data-driven (`config/archivi_templates/schemas.json`),
della rubrica contatti (`rubrica_contatti.json` + import/export `.vcf`/`.csv`)
e del CRUD generico sui micro-archivi universali JSON.
"""

from __future__ import annotations

import argparse
import copy
import csv
import datetime
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


# Console UTF-8 sicura su Windows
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


TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import workspace_paths  # noqa: E402

try:
    import sepa_validators  # noqa: E402
except Exception:
    sepa_validators = None

try:
    import m365_contacts_connector  # noqa: E402
except Exception:
    m365_contacts_connector = None


# ==============================================================================
# COSTANTI & VALIDATORI ITALIANI DETERMINISTICI (STDLIB + RIUSO SEPA_VALIDATORS)
# ==============================================================================

_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$"
)
_DATE_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_ABI_CIN_ODD: Dict[str, int] = {
    "0": 1, "1": 0, "2": 5, "3": 7, "4": 9, "5": 13, "6": 15, "7": 17, "8": 19, "9": 21,
    "A": 1, "B": 0, "C": 5, "D": 7, "E": 9, "F": 13, "G": 15, "H": 17, "I": 19, "J": 21,
    "K": 2, "L": 4, "M": 18, "N": 20, "O": 11, "P": 3, "Q": 6, "R": 8, "S": 12, "T": 14,
    "U": 16, "V": 10, "W": 22, "X": 25, "Y": 24, "Z": 23,
}
_ABI_CIN_EVEN: Dict[str, int] = {
    "0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9,
    "A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5, "G": 6, "H": 7, "I": 8, "J": 9,
    "K": 10, "L": 11, "M": 12, "N": 13, "O": 14, "P": 15, "Q": 16, "R": 17, "S": 18, "T": 19,
    "U": 20, "V": 21, "W": 22, "X": 23, "Y": 24, "Z": 25,
}
_IBAN_LENGTHS: Dict[str, int] = {
    "AL": 28, "AD": 24, "AT": 20, "AZ": 28, "BE": 16, "BA": 20, "BG": 22, "HR": 21,
    "CY": 28, "CZ": 24, "DK": 18, "EE": 20, "FO": 18, "FI": 18, "FR": 27, "GE": 22,
    "DE": 22, "GI": 23, "GR": 27, "GL": 18, "HU": 28, "IS": 26, "IE": 22, "IL": 23,
    "IT": 27, "JO": 30, "KZ": 20, "KW": 30, "LV": 21, "LB": 28, "LI": 21, "LT": 20,
    "LU": 20, "MK": 19, "MT": 31, "MR": 27, "MU": 30, "MC": 27, "MD": 24, "ME": 22,
    "NL": 18, "NO": 15, "PK": 24, "PS": 29, "PL": 28, "PT": 25, "RO": 24, "SM": 27,
    "SA": 24, "RS": 22, "SK": 24, "SI": 19, "ES": 24, "SE": 24, "CH": 21, "TN": 24,
    "TR": 26, "AE": 23, "GB": 22, "VA": 22, "VG": 24,
}
_CF_ODD_WEIGHTS: Dict[str, int] = dict(_ABI_CIN_ODD)
_CF_MONTH_MAP: Dict[str, str] = {
    "A": "01", "B": "02", "C": "03", "D": "04", "E": "05", "H": "06",
    "L": "07", "M": "08", "P": "09", "R": "10", "S": "11", "T": "12",
}
_OMOCODIA_CHAR_TO_NUM: Dict[str, str] = {
    "L": "0", "M": "1", "N": "2", "P": "3", "Q": "4",
    "R": "5", "S": "6", "T": "7", "U": "8", "V": "9",
}
_CF_NUMERIC_INDICES = {6, 7, 9, 10, 12, 13, 14}
_SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"


def now_iso() -> str:
    """Restituisce il timestamp corrente in formato ISO-8601 `YYYY-MM-DDTHH:MM:SS`."""
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def validate_email_address(value: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(value, str):
        return False, "Email deve essere una stringa"
    clean = value.strip()
    if not clean:
        return True, None
    if not _EMAIL_RE.match(clean):
        return False, f"Indirizzo email non valido: {value!r}"
    return True, None


def validate_date_iso(value: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(value, str):
        return False, "Data ISO deve essere una stringa"
    clean = value.strip()
    if not clean:
        return True, None
    if not _DATE_ISO_RE.match(clean):
        return False, f"Formato data non valido (atteso YYYY-MM-DD): {value!r}"
    try:
        datetime.date.fromisoformat(clean)
    except ValueError:
        return False, f"Data inesistente nel calendario: {value!r}"
    return True, None


def _fallback_validate_partita_iva(piva: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(piva, str):
        return False, "Partita IVA deve essere una stringa"
    clean = re.sub(r"[\s\-]", "", piva).upper()
    if clean.startswith("IT"):
        clean = clean[2:]
    if len(clean) != 11 or not clean.isdigit():
        return False, f"Partita IVA non valida (attese 11 cifre): {piva!r}"
    if clean[:7] == "0000000":
        return False, "Partita IVA non valida (matricola 0000000)"
    s_odd = sum(int(clean[i]) for i in range(0, 10, 2))
    s_even = sum(
        (int(clean[i]) * 2) if (int(clean[i]) * 2) < 10 else (int(clean[i]) * 2 - 9)
        for i in range(1, 10, 2)
    )
    expected = (10 - ((s_odd + s_even) % 10)) % 10
    if expected != int(clean[10]):
        return (
            False,
            f"Check digit Partita IVA errato: atteso {expected}, trovato {clean[10]}",
        )
    return True, None


def validate_partita_iva_value(piva: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(piva, str):
        return False, "Partita IVA deve essere una stringa"
    if not piva.strip():
        return True, None
    if sepa_validators is not None and hasattr(sepa_validators, "validate_partita_iva"):
        try:
            res = sepa_validators.validate_partita_iva(piva)
            if res.get("valid"):
                return True, None
            return False, str(res.get("error") or f"Partita IVA non valida: {piva!r}")
        except Exception:
            pass
    return _fallback_validate_partita_iva(piva)


def _fallback_validate_codice_fiscale(cf: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(cf, str):
        return False, "Codice Fiscale deve essere una stringa"
    clean = re.sub(r"[\s\-]", "", cf).upper()
    if clean.isdigit():
        if len(clean) != 11:
            return False, f"Codice Fiscale numerico deve avere 11 cifre: {cf!r}"
        return _fallback_validate_partita_iva(clean)
    if len(clean) != 16 or not re.match(r"^[A-Z0-9]{16}$", clean):
        return False, f"Codice Fiscale non valido (attesi 16 caratteri alfanumerici o 11 cifre): {cf!r}"
    total = 0
    for i in range(15):
        ch = clean[i]
        if i % 2 == 0:
            if ch not in _CF_ODD_WEIGHTS:
                return False, f"Carattere non valido nel Codice Fiscale: {ch!r}"
            total += _CF_ODD_WEIGHTS[ch]
        else:
            total += int(ch) if ch.isdigit() else (ord(ch) - ord("A"))
    expected = chr(ord("A") + (total % 26))
    if clean[15] != expected:
        return (
            False,
            f"CIN Codice Fiscale errato: atteso '{expected}', trovato '{clean[15]}'",
        )
    decoded = list(clean)
    for idx in _CF_NUMERIC_INDICES:
        ch = clean[idx]
        if ch in _OMOCODIA_CHAR_TO_NUM:
            decoded[idx] = _OMOCODIA_CHAR_TO_NUM[ch]
        elif not ch.isdigit():
            return False, f"Carattere non numerico/omocodico in posizione {idx + 1}: {ch!r}"
    dec_str = "".join(decoded)
    if dec_str[8] not in _CF_MONTH_MAP:
        return False, f"Codice mese Codice Fiscale non valido: {dec_str[8]!r}"
    day = int(dec_str[9:11])
    if not ((1 <= day <= 31) or (41 <= day <= 71)):
        return False, f"Giorno di nascita Codice Fiscale non valido: {day}"
    return True, None


def validate_codice_fiscale_value(cf: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(cf, str):
        return False, "Codice Fiscale deve essere una stringa"
    if not cf.strip():
        return True, None
    if sepa_validators is not None and hasattr(sepa_validators, "validate_codice_fiscale"):
        try:
            res = sepa_validators.validate_codice_fiscale(cf)
            if res.get("valid"):
                return True, None
            return False, str(res.get("error") or f"Codice Fiscale non valido: {cf!r}")
        except Exception:
            pass
    return _fallback_validate_codice_fiscale(cf)


def _fallback_validate_iban(iban: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(iban, str):
        return False, "IBAN deve essere una stringa"
    clean = re.sub(r"[\s\-]", "", iban).upper()
    if len(clean) < 15 or len(clean) > 34:
        return False, f"Lunghezza IBAN non valida ({len(clean)} caratteri): {iban!r}"
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$", clean):
        return False, f"Formato sintattico IBAN non valido: {iban!r}"
    country = clean[:2]
    expected_len = _IBAN_LENGTHS.get(country)
    if expected_len and len(clean) != expected_len:
        return (
            False,
            f"Lunghezza IBAN per paese {country} errata: attesi {expected_len}, trovati {len(clean)}",
        )
    rearranged = clean[4:] + clean[:4]
    numeric_str = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    if int(numeric_str) % 97 != 1:
        return False, f"Check MOD-97 IBAN fallito: {iban!r}"
    if country == "IT":
        cin = clean[4]
        bban = clean[5:]
        if not bban[:5].isdigit() or not bban[5:10].isdigit():
            return False, "Codici ABI/CAB non numerici nell'IBAN italiano"
        total_cin = 0
        for i, ch in enumerate(bban):
            table = _ABI_CIN_ODD if (i % 2 == 0) else _ABI_CIN_EVEN
            if ch not in table:
                return False, f"Carattere non valido nel BBAN italiano: {ch!r}"
            total_cin += table[ch]
        calc_cin = chr(65 + (total_cin % 26))
        if calc_cin != cin:
            return False, f"CIN ABI italiano errato: atteso '{calc_cin}', trovato '{cin}'"
    return True, None


def validate_iban_value(iban: str) -> Tuple[bool, Optional[str]]:
    if not isinstance(iban, str):
        return False, "IBAN deve essere una stringa"
    if not iban.strip():
        return True, None
    if sepa_validators is not None and hasattr(sepa_validators, "validate_iban"):
        try:
            res = sepa_validators.validate_iban(iban)
            if res.get("valid"):
                return True, None
            return False, str(res.get("error") or f"IBAN non valido: {iban!r}")
        except Exception:
            pass
    return _fallback_validate_iban(iban)


def validate_user_uri_value(uri: str, user_root: Optional[Path] = None) -> Tuple[bool, Optional[str]]:
    if not isinstance(uri, str):
        return False, "URI deve essere una stringa"
    clean = uri.strip()
    if not clean:
        return False, "URI user:// non può essere vuoto"
    if not clean.startswith("user://"):
        return False, f"URI deve iniziare con 'user://': {uri!r}"
    rel = clean[len("user://"):].strip()
    if not rel:
        return False, f"URI user:// privo di percorso relativo: {uri!r}"
    try:
        workspace_paths.resolve_user_uri(clean, user_root=user_root)
    except ValueError as exc:
        return False, str(exc)
    return True, None


# ==============================================================================
# I/O ATOMICO, SCHEMA LOADER & HELPER DI PATH
# ==============================================================================

def get_user_root_resolved(user_root: Optional[str | Path] = None) -> Path:
    if user_root is not None:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def get_templates_dir() -> Path:
    return workspace_paths.get_engine_archivi_templates_dir()


def load_schemas() -> Dict[str, Any]:
    schemas_path = get_templates_dir() / "schemas.json"
    if not schemas_path.is_file():
        raise FileNotFoundError(f"File schemas.json non trovato: {schemas_path}")
    return json.loads(schemas_path.read_text(encoding="utf-8"))


def read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_json(path: Path, data: Any, update_timestamp: bool = True) -> None:
    """
    Scrive atomicamente un file JSON UTF-8:
    - crea `<file>.bak` se il file esiste già;
    - aggiorna `updated_at` ISO-8601 se presente nel dizionario radice;
    - scrive su `<file>.tmp` (`indent=2`, `ensure_ascii=False`) e applica `os.replace`.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data
    if update_timestamp and isinstance(data, dict) and "updated_at" in data:
        payload = dict(data)
        payload["updated_at"] = now_iso()

    if path.exists():
        bak_path = Path(f"{path}.bak")
        shutil.copy2(path, bak_path)

    tmp_path = Path(f"{path}.tmp")
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(serialized)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, Path(f"{path}.bak"))
    tmp_path = Path(f"{path}.tmp")
    with open(tmp_path, "w", encoding=encoding, newline="") as fh:
        fh.write(content)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def slugify(text: str, max_len: int = 32) -> str:
    raw = (text or "").strip().lower()
    # Semplice normalizzazione caratteri accentati comuni IT
    repl = {
        "à": "a", "á": "a", "è": "e", "é": "e", "ì": "i", "í": "i",
        "ò": "o", "ó": "o", "ù": "u", "ú": "u", "ç": "c", "ñ": "n",
    }
    for src, dst in repl.items():
        raw = raw.replace(src, dst)
    slug = re.sub(r"[^a-z0-9]+", "_", raw).strip("_")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("_")
    return slug


def generate_unique_id(prefix: str, seed_text: str, existing_ids: set[str]) -> str:
    slug = slugify(seed_text)
    if not slug:
        slug = uuid.uuid4().hex[:8]
    base = f"{prefix}_{slug}" if prefix else slug
    if base not in existing_ids:
        return base
    counter = 2
    while f"{base}_{counter}" in existing_ids:
        counter += 1
    return f"{base}_{counter}"


def _split_multi_values(raw_values: Optional[Sequence[str]]) -> List[str]:
    result: List[str] = []
    if not raw_values:
        return result
    seen: set[str] = set()
    for entry in raw_values:
        if entry is None:
            continue
        for piece in str(entry).split(","):
            val = piece.strip()
            if val and val not in seen:
                seen.add(val)
                result.append(val)
    return result


# ==============================================================================
# MOTORE DI VALIDAZIONE DATA-DRIVEN (SU schemas.json)
# ==============================================================================

def _check_type(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def _run_named_validator(
    validator_name: str,
    value: Any,
    user_root: Optional[Path] = None,
) -> Tuple[bool, Optional[str]]:
    if value is None or value == "" or value == []:
        return True, None
    if validator_name == "user_uri":
        return validate_user_uri_value(value, user_root=user_root)
    if validator_name == "email":
        if isinstance(value, list):
            for idx, item in enumerate(value):
                ok, err = validate_email_address(item)
                if not ok:
                    return False, f"elemento[{idx}]: {err}"
            return True, None
        return validate_email_address(value)
    if validator_name == "partita_iva":
        return validate_partita_iva_value(value)
    if validator_name == "codice_fiscale":
        return validate_codice_fiscale_value(value)
    if validator_name == "iban":
        return validate_iban_value(value)
    if validator_name == "date_iso":
        return validate_date_iso(value)
    return True, None


def validate_field_value(
    field_name: str,
    value: Any,
    spec: Dict[str, Any],
    context_label: str,
    user_root: Optional[Path] = None,
) -> List[str]:
    errors: List[str] = []
    nullable = bool(spec.get("nullable", False))
    expected_type = spec.get("type", "")

    if value is None:
        if not nullable:
            errors.append(f"{context_label}.{field_name}: valore null non consentito")
        return errors

    if expected_type and not _check_type(value, expected_type):
        errors.append(
            f"{context_label}.{field_name}: tipo non valido (atteso '{expected_type}', trovato '{type(value).__name__}')"
        )
        return errors

    # Enum su scalare
    if "enum" in spec and value != "":
        if value not in spec["enum"]:
            errors.append(
                f"{context_label}.{field_name}: valore {value!r} non ammesso (consentiti: {spec['enum']})"
            )

    # Array item_type & item_enum
    if expected_type == "array" and isinstance(value, list):
        item_type = spec.get("item_type")
        item_enum = spec.get("item_enum")
        for idx, elem in enumerate(value):
            if item_type and not _check_type(elem, item_type):
                errors.append(
                    f"{context_label}.{field_name}[{idx}]: tipo elemento non valido (atteso '{item_type}', trovato '{type(elem).__name__}')"
                )
            elif item_enum and elem != "" and elem not in item_enum:
                errors.append(
                    f"{context_label}.{field_name}[{idx}]: valore {elem!r} non ammesso (consentiti: {item_enum})"
                )

    # Validatore specifico
    validator_name = spec.get("validator")
    if validator_name:
        ok, err = _run_named_validator(validator_name, value, user_root=user_root)
        if not ok:
            errors.append(f"{context_label}.{field_name}: {err}")

    return errors


def validate_record_against_schema(
    record: Any,
    required_fields: Sequence[str],
    fields_spec: Dict[str, Dict[str, Any]],
    context_label: str,
    user_root: Optional[Path] = None,
    allow_empty_required: Sequence[str] = (),
) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []

    if not isinstance(record, dict):
        return [f"{context_label}: atteso oggetto JSON (dict), trovato {type(record).__name__}"], warnings

    for req in required_fields:
        if req not in record:
            errors.append(f"{context_label}: campo obbligatorio mancante '{req}'")
            continue
        val = record[req]
        if req not in allow_empty_required:
            if val is None or (isinstance(val, str) and not val.strip()):
                errors.append(f"{context_label}: campo obbligatorio '{req}' non può essere vuoto")

    for fname, val in record.items():
        if fname not in fields_spec:
            warnings.append(f"{context_label}: campo extra non dichiarato in schema '{fname}'")
            continue
        errors.extend(
            validate_field_value(fname, val, fields_spec[fname], context_label, user_root=user_root)
        )

    return errors, warnings


def apply_schema_defaults(
    record: Dict[str, Any],
    archive_schema: Dict[str, Any],
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    fields_spec = archive_schema.get("fields", {})
    for fname, spec in fields_spec.items():
        if fname in record:
            out[fname] = copy.deepcopy(record[fname])
        else:
            out[fname] = copy.deepcopy(spec.get("default"))
    # Mantieni eventuali campi extra se forniti esplicitamente
    for k, v in record.items():
        if k not in out:
            out[k] = copy.deepcopy(v)
    return out


# ==============================================================================
# NORMALIZZAZIONE RECORD CONTATTI & COERCIZIONE TIPI GENERICI
# ==============================================================================

def normalize_contact_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    rec = dict(record)
    for str_key in (
        "id", "tipo", "nome_display", "ragione_sociale", "nome", "cognome",
        "pec", "indirizzo", "partita_iva", "codice_fiscale", "codice_sdi", "iban", "note",
    ):
        if isinstance(rec.get(str_key), str):
            rec[str_key] = rec[str_key].strip()

    if isinstance(rec.get("tipo"), str) and rec["tipo"]:
        rec["tipo"] = rec["tipo"].lower()

    if isinstance(rec.get("partita_iva"), str) and rec["partita_iva"]:
        clean_piva = re.sub(r"[\s\-]", "", rec["partita_iva"]).upper()
        if clean_piva.startswith("IT") and len(clean_piva) == 13 and clean_piva[2:].isdigit():
            clean_piva = clean_piva[2:]
        rec["partita_iva"] = clean_piva

    if isinstance(rec.get("codice_fiscale"), str) and rec["codice_fiscale"]:
        rec["codice_fiscale"] = re.sub(r"[\s\-]", "", rec["codice_fiscale"]).upper()

    if isinstance(rec.get("codice_sdi"), str) and rec["codice_sdi"]:
        rec["codice_sdi"] = re.sub(r"\s+", "", rec["codice_sdi"]).upper()

    if isinstance(rec.get("iban"), str) and rec["iban"]:
        rec["iban"] = re.sub(r"[\s\-]", "", rec["iban"]).upper()

    if isinstance(rec.get("pec"), str) and rec["pec"]:
        rec["pec"] = rec["pec"].lower()

    if isinstance(rec.get("ruoli"), list):
        rec["ruoli"] = _dedupe_str_list([str(x).strip().lower() for x in rec["ruoli"] if str(x).strip()])
    if isinstance(rec.get("email"), list):
        rec["email"] = _dedupe_str_list([str(x).strip().lower() for x in rec["email"] if str(x).strip()])
    if isinstance(rec.get("telefoni"), list):
        rec["telefoni"] = _dedupe_str_list([str(x).strip() for x in rec["telefoni"] if str(x).strip()])
    if isinstance(rec.get("tag"), list):
        rec["tag"] = _dedupe_str_list([str(x).strip() for x in rec["tag"] if str(x).strip()])

    if not rec.get("nome_display"):
        derived = rec.get("ragione_sociale") or f"{rec.get('nome', '')} {rec.get('cognome', '')}".strip()
        if derived:
            rec["nome_display"] = derived

    return rec


def _dedupe_str_list(values: Sequence[str], case_insensitive: bool = False) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for v in values:
        key = v.lower() if case_insensitive else v
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


def coerce_field_value(raw_val: str, spec: Optional[Dict[str, Any]]) -> Any:
    """Converte una stringa `k=v` da CLI nel tipo previsto dallo schema."""
    if spec is None:
        # Prova JSON se strutturato, altrimenti stringa
        low = raw_val.strip().lower()
        if low in ("true", "false"):
            return low == "true"
        if low in ("null", "none"):
            return None
        return raw_val

    ftype = spec.get("type", "string")
    nullable = bool(spec.get("nullable", False))
    stripped = raw_val.strip()

    if nullable and stripped.lower() in ("null", "none", ""):
        return None

    if ftype == "boolean":
        low = stripped.lower()
        if low in ("true", "1", "yes", "si", "sì", "y"):
            return True
        if low in ("false", "0", "no", "n"):
            return False
        raise ValueError(f"Valore booleano non valido: {raw_val!r}")

    if ftype == "integer":
        return int(stripped)

    if ftype == "number":
        num_str = stripped.replace(",", ".")
        fval = float(num_str)
        return int(fval) if fval.is_integer() and "." not in num_str else fval

    if ftype == "array":
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            if not isinstance(parsed, list):
                raise ValueError(f"Atteso array JSON: {raw_val!r}")
            return parsed
        if not stripped:
            return []
        return [x.strip() for x in stripped.split(",") if x.strip()]

    if ftype == "object":
        parsed = json.loads(stripped)
        if not isinstance(parsed, dict):
            raise ValueError(f"Atteso oggetto JSON: {raw_val!r}")
        return parsed

    return raw_val


# ==============================================================================
# OPERAZIONI MANIFEST & INIT
# ==============================================================================

def _build_manifest_entry_from_schema(archive_id: str, schema_def: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": archive_id,
        "scope": "universal",
        "format": "json",
        "path": schema_def["default_path"],
        "description": schema_def.get("description", ""),
        "primary_keys": list(schema_def.get("primary_keys", ["id"])),
        "owner_proc": None,
    }


def _empty_manifest() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "archive_type": "manifest",
        "updated_at": now_iso(),
        "archives": {},
    }


def _load_or_init_manifest_dict(manifest_path: Path) -> Tuple[Dict[str, Any], bool]:
    if manifest_path.is_file():
        return read_json_file(manifest_path), False
    return _empty_manifest(), True


def cmd_templates(schemas: Dict[str, Any]) -> Dict[str, Any]:
    templates_list: List[Dict[str, Any]] = []
    for archive_id, spec in schemas.get("archives", {}).items():
        templates_list.append({
            "id": archive_id,
            "required_core": bool(spec.get("required_core", False)),
            "default_path": spec.get("default_path", f"user://archivi/{archive_id}.json"),
            "template_file": spec.get("template_file", f"{archive_id}.template.json"),
            "description": spec.get("description", ""),
            "id_prefix": spec.get("id_prefix", ""),
            "primary_keys": list(spec.get("primary_keys", ["id"])),
            "required_fields": list(spec.get("required_fields", [])),
        })
    return {
        "ok": True,
        "schema_version": schemas.get("schema_version", "1.0"),
        "templates": templates_list,
    }


def cmd_init(user_root: Path, schemas: Dict[str, Any]) -> Dict[str, Any]:
    archivi_dir = workspace_paths.get_user_archivi_dir(user_root=user_root)
    archivi_dir.mkdir(parents=True, exist_ok=True)
    templates_dir = get_templates_dir()

    manifest_path = workspace_paths.get_archivi_manifest_path(user_root=user_root)
    rubrica_path = workspace_paths.get_rubrica_path(user_root=user_root)

    actions: Dict[str, str] = {}

    # 1. rubrica_contatti.json (solo se mancante)
    if not rubrica_path.exists():
        tpl_rubrica = templates_dir / schemas["archives"]["rubrica_contatti"]["template_file"]
        if tpl_rubrica.is_file():
            rubrica_data = read_json_file(tpl_rubrica)
        else:
            rubrica_data = {
                "schema_version": "1.0",
                "archive_type": "rubrica_contatti",
                "updated_at": now_iso(),
                "items": [],
            }
        atomic_write_json(rubrica_path, rubrica_data, update_timestamp=True)
        actions["rubrica_contatti"] = "created"
    else:
        actions["rubrica_contatti"] = "already_exists"

    # 2. manifest.json (crea da template se mancante; se esiste assicura registrazione rubrica_contatti)
    rubrica_entry = _build_manifest_entry_from_schema(
        "rubrica_contatti", schemas["archives"]["rubrica_contatti"]
    )
    if not manifest_path.exists():
        tpl_manifest = templates_dir / "manifest.template.json"
        if tpl_manifest.is_file():
            manifest_data = read_json_file(tpl_manifest)
        else:
            manifest_data = _empty_manifest()
        if not isinstance(manifest_data.get("archives"), dict):
            manifest_data["archives"] = {}
        manifest_data["archives"].setdefault("rubrica_contatti", rubrica_entry)
        atomic_write_json(manifest_path, manifest_data, update_timestamp=True)
        actions["manifest"] = "created"
    else:
        manifest_data = read_json_file(manifest_path)
        if not isinstance(manifest_data.get("archives"), dict):
            manifest_data["archives"] = {}
        if "rubrica_contatti" not in manifest_data["archives"]:
            manifest_data["archives"]["rubrica_contatti"] = rubrica_entry
            atomic_write_json(manifest_path, manifest_data, update_timestamp=True)
            actions["manifest"] = "updated_registered_rubrica"
        else:
            actions["manifest"] = "already_exists"

    return {
        "ok": True,
        "user_root": str(user_root),
        "archivi_dir": str(archivi_dir),
        "manifest_path": str(manifest_path),
        "rubrica_path": str(rubrica_path),
        "actions": actions,
    }


def cmd_init_archive(
    archive_type: str,
    user_root: Path,
    schemas: Dict[str, Any],
    force: bool = False,
) -> Dict[str, Any]:
    archives_schemas = schemas.get("archives", {})
    if archive_type not in archives_schemas:
        valid = ", ".join(sorted(archives_schemas.keys()))
        raise ValueError(
            f"Tipo archivio sconosciuto: {archive_type!r}. Tipi validi: {valid}"
        )

    spec = archives_schemas[archive_type]
    archivi_dir = workspace_paths.get_user_archivi_dir(user_root=user_root)
    archivi_dir.mkdir(parents=True, exist_ok=True)

    target_uri = spec["default_path"]
    target_path = workspace_paths.resolve_user_uri(target_uri, user_root=user_root)
    tpl_path = get_templates_dir() / spec["template_file"]

    if target_path.exists() and not force:
        file_status = "already_exists"
    else:
        if tpl_path.is_file():
            tpl_data = read_json_file(tpl_path)
        else:
            tpl_data = {
                "schema_version": schemas.get("schema_version", "1.0"),
                "archive_type": archive_type,
                "updated_at": now_iso(),
                "items": [],
            }
        file_status = "overwritten" if target_path.exists() else "created"
        atomic_write_json(target_path, tpl_data, update_timestamp=True)

    # Registra nel manifest.json
    manifest_path = workspace_paths.get_archivi_manifest_path(user_root=user_root)
    manifest_data, manifest_created = _load_or_init_manifest_dict(manifest_path)
    if not isinstance(manifest_data.get("archives"), dict):
        manifest_data["archives"] = {}

    entry = _build_manifest_entry_from_schema(archive_type, spec)
    already_registered = archive_type in manifest_data["archives"]
    manifest_data["archives"][archive_type] = entry
    atomic_write_json(manifest_path, manifest_data, update_timestamp=True)

    return {
        "ok": True,
        "archive_type": archive_type,
        "path": target_uri,
        "resolved_path": str(target_path),
        "file_status": file_status,
        "manifest_status": (
            "created" if manifest_created else ("updated" if already_registered else "registered")
        ),
    }


def _count_sqlite_tables(db_path: Path) -> Optional[int]:
    try:
        with open(db_path, "rb") as fh:
            header = fh.read(16)
        if header != _SQLITE_MAGIC_HEADER:
            return None
        uri = f"file:{db_path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            cur = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
    except Exception:
        return None


def cmd_list(user_root: Path) -> Dict[str, Any]:
    manifest_path = workspace_paths.get_archivi_manifest_path(user_root=user_root)
    if not manifest_path.is_file():
        return {
            "ok": True,
            "user_root": str(user_root),
            "manifest_exists": False,
            "manifest_path": str(manifest_path),
            "archives": [],
        }

    manifest_data = read_json_file(manifest_path)
    archives_map = manifest_data.get("archives", {})
    if not isinstance(archives_map, dict):
        raise ValueError("manifest.json malformato: 'archives' deve essere un oggetto JSON")

    out: List[Dict[str, Any]] = []
    for key, entry in archives_map.items():
        if not isinstance(entry, dict):
            continue
        uri = entry.get("path", "")
        fmt = entry.get("format", "json")
        resolved_str: Optional[str] = None
        exists = False
        records_count: Optional[int] = None

        if isinstance(uri, str) and uri:
            try:
                resolved = workspace_paths.resolve_user_uri(uri, user_root=user_root)
                resolved_str = str(resolved)
                exists = resolved.is_file()
                if exists:
                    if fmt == "json":
                        try:
                            data = read_json_file(resolved)
                            if isinstance(data, dict) and isinstance(data.get("items"), list):
                                records_count = len(data["items"])
                            elif isinstance(data, list):
                                records_count = len(data)
                            elif isinstance(data, dict):
                                records_count = len(data)
                        except Exception:
                            records_count = None
                    elif fmt == "sqlite":
                        records_count = _count_sqlite_tables(resolved)
            except ValueError:
                resolved_str = None
                exists = False

        out.append({
            "id": entry.get("id", key),
            "scope": entry.get("scope", ""),
            "format": fmt,
            "path": uri,
            "resolved_path": resolved_str,
            "exists": exists,
            "records_count": records_count,
            "owner_proc": entry.get("owner_proc"),
            "description": entry.get("description", ""),
            "primary_keys": entry.get("primary_keys", []),
        })

    return {
        "ok": True,
        "user_root": str(user_root),
        "manifest_exists": True,
        "manifest_path": str(manifest_path),
        "count": len(out),
        "archives": out,
    }


def cmd_register_custom(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    uri_path: str,
    fmt: str,
    description: str,
    scope: str = "vertical",
    owner_proc: Optional[str] = None,
    keys_raw: str = "id",
) -> Dict[str, Any]:
    archive_id = archive_id.strip()
    if not archive_id:
        raise ValueError("--id non può essere vuoto")

    ok_uri, err_uri = validate_user_uri_value(uri_path, user_root=user_root)
    if not ok_uri:
        raise ValueError(f"--path non valido: {err_uri}")

    keys = [k.strip() for k in (keys_raw or "id").split(",") if k.strip()] or ["id"]
    entry: Dict[str, Any] = {
        "id": archive_id,
        "scope": scope,
        "format": fmt,
        "path": uri_path.strip(),
        "description": description.strip(),
        "primary_keys": keys,
        "owner_proc": owner_proc.strip() if isinstance(owner_proc, str) and owner_proc.strip() else None,
    }

    manifest_schema = schemas.get("manifest", {})
    errs, _ = validate_record_against_schema(
        entry,
        manifest_schema.get("entry_required_fields", []),
        manifest_schema.get("entry_fields", {}),
        f"manifest.archives.{archive_id}",
        user_root=user_root,
    )
    if errs:
        raise ValueError("; ".join(errs))

    manifest_path = workspace_paths.get_archivi_manifest_path(user_root=user_root)
    manifest_data, manifest_created = _load_or_init_manifest_dict(manifest_path)
    if not isinstance(manifest_data.get("archives"), dict):
        manifest_data["archives"] = {}

    existed = archive_id in manifest_data["archives"]
    manifest_data["archives"][archive_id] = entry
    atomic_write_json(manifest_path, manifest_data, update_timestamp=True)

    resolved = workspace_paths.resolve_user_uri(entry["path"], user_root=user_root)
    return {
        "ok": True,
        "action": "updated" if existed else "registered",
        "manifest_created": manifest_created,
        "entry": entry,
        "resolved_path": str(resolved),
        "file_exists": resolved.is_file(),
    }


# ==============================================================================
# VALIDAZIONE COMPLETA (`validate`)
# ==============================================================================

def cmd_validate(user_root: Path, schemas: Dict[str, Any]) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    archives_checked: List[Dict[str, Any]] = []

    manifest_path = workspace_paths.get_archivi_manifest_path(user_root=user_root)
    if not manifest_path.is_file():
        errors.append(f"manifest.json mancante: {manifest_path}")
        return {
            "ok": False,
            "valid": False,
            "user_root": str(user_root),
            "manifest_path": str(manifest_path),
            "errors_count": len(errors),
            "warnings_count": len(warnings),
            "errors": errors,
            "warnings": warnings,
            "archives_checked": archives_checked,
        }

    try:
        manifest_data = read_json_file(manifest_path)
    except Exception as exc:
        errors.append(f"manifest.json JSON non valido: {exc}")
        return {
            "ok": False,
            "valid": False,
            "user_root": str(user_root),
            "manifest_path": str(manifest_path),
            "errors_count": len(errors),
            "warnings_count": len(warnings),
            "errors": errors,
            "warnings": warnings,
            "archives_checked": archives_checked,
        }

    manifest_schema = schemas.get("manifest", {})
    m_errs, m_warns = validate_record_against_schema(
        manifest_data,
        manifest_schema.get("required_fields", []),
        manifest_schema.get("fields", {}),
        "manifest",
        user_root=user_root,
        allow_empty_required=("updated_at",),
    )
    errors.extend(m_errs)
    warnings.extend(m_warns)

    archives_map = manifest_data.get("archives") if isinstance(manifest_data, dict) else None
    if not isinstance(archives_map, dict):
        return {
            "ok": False,
            "valid": False,
            "user_root": str(user_root),
            "manifest_path": str(manifest_path),
            "errors_count": len(errors),
            "warnings_count": len(warnings),
            "errors": errors,
            "warnings": warnings,
            "archives_checked": archives_checked,
        }

    envelope_schema = schemas.get("archive_envelope", {})
    known_archives = schemas.get("archives", {})

    for key, entry in archives_map.items():
        arc_errors: List[str] = []
        arc_warnings: List[str] = []

        e_errs, e_warns = validate_record_against_schema(
            entry,
            manifest_schema.get("entry_required_fields", []),
            manifest_schema.get("entry_fields", {}),
            f"manifest.archives.{key}",
            user_root=user_root,
        )
        arc_errors.extend(e_errs)
        arc_warnings.extend(e_warns)

        if isinstance(entry, dict) and entry.get("id") and entry.get("id") != key:
            arc_errors.append(
                f"manifest.archives.{key}: id '{entry.get('id')}' diverso dalla chiave '{key}'"
            )

        uri = entry.get("path", "") if isinstance(entry, dict) else ""
        fmt = entry.get("format", "") if isinstance(entry, dict) else ""
        scope = entry.get("scope", "") if isinstance(entry, dict) else ""
        resolved: Optional[Path] = None

        if isinstance(uri, str) and uri.startswith("user://"):
            try:
                resolved = workspace_paths.resolve_user_uri(uri, user_root=user_root)
            except ValueError as exc:
                arc_errors.append(f"archive[{key}]: percorso non risolvibile: {exc}")

        if resolved is not None:
            if not resolved.is_file():
                arc_errors.append(f"archive[{key}]: file inesistente: {resolved}")
            elif fmt == "sqlite":
                try:
                    with open(resolved, "rb") as fh:
                        header = fh.read(16)
                    if header != _SQLITE_MAGIC_HEADER:
                        arc_errors.append(
                            f"archive[{key}]: header SQLite non valido ({resolved})"
                        )
                except OSError as exc:
                    arc_errors.append(f"archive[{key}]: impossibile leggere SQLite: {exc}")
            elif fmt == "json":
                try:
                    arc_data = read_json_file(resolved)
                except Exception as exc:
                    arc_errors.append(f"archive[{key}]: JSON malformato ({exc})")
                    arc_data = None

                if arc_data is not None:
                    # Determina eventuale schema universale
                    schema_id: Optional[str] = None
                    if key in known_archives:
                        schema_id = key
                    elif (
                        isinstance(arc_data, dict)
                        and isinstance(arc_data.get("archive_type"), str)
                        and arc_data["archive_type"] in known_archives
                    ):
                        schema_id = arc_data["archive_type"]

                    if schema_id is not None:
                        env_errs, env_warns = validate_record_against_schema(
                            arc_data,
                            envelope_schema.get("required_fields", []),
                            envelope_schema.get("fields", {}),
                            f"archive[{key}]",
                            user_root=user_root,
                            allow_empty_required=("updated_at",),
                        )
                        arc_errors.extend(env_errs)
                        arc_warnings.extend(env_warns)

                        if (
                            isinstance(arc_data, dict)
                            and arc_data.get("archive_type")
                            and arc_data.get("archive_type") != schema_id
                        ):
                            arc_errors.append(
                                f"archive[{key}]: archive_type '{arc_data.get('archive_type')}' non corrisponde allo schema '{schema_id}'"
                            )

                        items = arc_data.get("items") if isinstance(arc_data, dict) else None
                        if isinstance(items, list):
                            item_schema = known_archives[schema_id]
                            seen_ids: set[str] = set()
                            for idx, item in enumerate(items):
                                item_label = f"archive[{key}].items[{idx}]"
                                i_errs, i_warns = validate_record_against_schema(
                                    item,
                                    item_schema.get("required_fields", []),
                                    item_schema.get("fields", {}),
                                    item_label,
                                    user_root=user_root,
                                )
                                arc_errors.extend(i_errs)
                                arc_warnings.extend(i_warns)
                                if isinstance(item, dict):
                                    item_id = item.get("id")
                                    if isinstance(item_id, str) and item_id.strip():
                                        if item_id in seen_ids:
                                            arc_errors.append(
                                                f"{item_label}: id duplicato '{item_id}'"
                                            )
                                        seen_ids.add(item_id)
                    elif scope == "universal":
                        arc_warnings.append(
                            f"archive[{key}]: scope 'universal' senza definizione in schemas.json"
                        )

        errors.extend(arc_errors)
        warnings.extend(arc_warnings)
        archives_checked.append({
            "id": key,
            "scope": scope,
            "format": fmt,
            "path": uri,
            "resolved_path": str(resolved) if resolved else None,
            "valid": len(arc_errors) == 0,
            "errors_count": len(arc_errors),
            "warnings_count": len(arc_warnings),
        })

    is_valid = len(errors) == 0
    return {
        "ok": is_valid,
        "valid": is_valid,
        "user_root": str(user_root),
        "manifest_path": str(manifest_path),
        "errors_count": len(errors),
        "warnings_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "archives_checked": archives_checked,
    }


# ==============================================================================
# CRUD CONTATTI (`rubrica_contatti.json`) + IMPORT/EXPORT VCF & CSV
# ==============================================================================

def _load_rubrica_for_read(user_root: Path) -> Tuple[Path, Dict[str, Any], bool]:
    path = workspace_paths.get_rubrica_path(user_root=user_root)
    if not path.is_file():
        return (
            path,
            {
                "schema_version": "1.0",
                "archive_type": "rubrica_contatti",
                "updated_at": "",
                "items": [],
            },
            False,
        )
    return path, read_json_file(path), True


def _load_rubrica_for_write(user_root: Path, schemas: Dict[str, Any]) -> Tuple[Path, Dict[str, Any]]:
    path = workspace_paths.get_rubrica_path(user_root=user_root)
    if not path.is_file():
        cmd_init(user_root=user_root, schemas=schemas)
    return path, read_json_file(path)


def _filter_contacts(
    items: List[Dict[str, Any]],
    roles: Optional[List[str]] = None,
    tags: Optional[List[str]] = None,
    include_inactive: bool = False,
) -> List[Dict[str, Any]]:
    req_roles = {r.lower() for r in (roles or []) if r}
    req_tags = {t.lower() for t in (tags or []) if t}
    out: List[Dict[str, Any]] = []
    for c in items:
        if not isinstance(c, dict):
            continue
        if not include_inactive and c.get("attivo", True) is False:
            continue
        if req_roles:
            c_roles = {str(x).lower() for x in (c.get("ruoli") or [])}
            if not req_roles.issubset(c_roles):
                continue
        if req_tags:
            c_tags = {str(x).lower() for x in (c.get("tag") or [])}
            if not req_tags.issubset(c_tags):
                continue
        out.append(c)
    return out


def cmd_contacts_list(
    user_root: Path,
    roles: Optional[List[str]] = None,
    tags: Optional[List[str]] = None,
    include_inactive: bool = False,
) -> Dict[str, Any]:
    path, data, exists = _load_rubrica_for_read(user_root)
    items = _filter_contacts(data.get("items", []), roles=roles, tags=tags, include_inactive=include_inactive)
    return {
        "ok": True,
        "exists": exists,
        "path": str(path),
        "count": len(items),
        "items": items,
    }


def cmd_contacts_search(
    user_root: Path,
    query: str,
    roles: Optional[List[str]] = None,
    tags: Optional[List[str]] = None,
    include_inactive: bool = False,
) -> Dict[str, Any]:
    path, data, exists = _load_rubrica_for_read(user_root)
    candidates = _filter_contacts(
        data.get("items", []), roles=roles, tags=tags, include_inactive=include_inactive
    )
    q = (query or "").strip().lower()
    if not q:
        return {"ok": True, "exists": exists, "query": query, "count": len(candidates), "items": candidates}

    tokens = [t for t in q.split() if t]
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for c in candidates:
        parts = [
            str(c.get("id", "")),
            str(c.get("nome_display", "")),
            str(c.get("ragione_sociale", "")),
            str(c.get("nome", "")),
            str(c.get("cognome", "")),
            str(c.get("pec", "")),
            str(c.get("partita_iva", "")),
            str(c.get("codice_fiscale", "")),
            str(c.get("note", "")),
            " ".join(str(x) for x in (c.get("email") or [])),
            " ".join(str(x) for x in (c.get("telefoni") or [])),
            " ".join(str(x) for x in (c.get("tag") or [])),
        ]
        haystack = " ".join(parts).lower()
        if all(tok in haystack for tok in tokens):
            score = 2 if q in haystack else 1
            scored.append((score, c))

    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("nome_display", "")).lower()))
    matches = [pair[1] for pair in scored]
    return {
        "ok": True,
        "exists": exists,
        "query": query,
        "count": len(matches),
        "items": matches,
    }


def cmd_contacts_get(user_root: Path, contact_id: str) -> Dict[str, Any]:
    _, data, exists = _load_rubrica_for_read(user_root)
    if not exists:
        raise KeyError(f"Rubrica non inizializzata; contatto '{contact_id}' non trovato")
    for item in data.get("items", []):
        if isinstance(item, dict) and item.get("id") == contact_id:
            return {"ok": True, "item": item}
    raise KeyError(f"Contatto non trovato: {contact_id!r}")


def _extract_contact_patch_from_args(args: argparse.Namespace) -> Dict[str, Any]:
    patch: Dict[str, Any] = {}
    if getattr(args, "file", None):
        file_data = read_json_file(Path(args.file))
        if not isinstance(file_data, dict):
            raise ValueError("--file deve contenere un oggetto JSON")
        patch.update(file_data)
    if getattr(args, "data", None):
        raw_data = json.loads(args.data)
        if not isinstance(raw_data, dict):
            raise ValueError("--data deve contenere un oggetto JSON")
        patch.update(raw_data)

    scalar_map = [
        ("id", "id"),
        ("tipo", "tipo"),
        ("nome_display", "nome_display"),
        ("ragione_sociale", "ragione_sociale"),
        ("nome", "nome"),
        ("cognome", "cognome"),
        ("pec", "pec"),
        ("indirizzo", "indirizzo"),
        ("piva", "partita_iva"),
        ("cf", "codice_fiscale"),
        ("sdi", "codice_sdi"),
        ("iban", "iban"),
        ("pag_gg", "condizioni_pagamento_gg"),
        ("note", "note"),
    ]
    for arg_name, field_name in scalar_map:
        val = getattr(args, arg_name, None)
        if val is not None:
            patch[field_name] = val

    list_map = [
        ("role", "ruoli"),
        ("email", "email"),
        ("telefono", "telefoni"),
        ("tag", "tag"),
    ]
    for arg_name, field_name in list_map:
        vals = getattr(args, arg_name, None)
        if vals is not None:
            patch[field_name] = _split_multi_values(vals)

    attivo_raw = getattr(args, "attivo", None)
    if attivo_raw is not None:
        patch["attivo"] = coerce_field_value(attivo_raw, {"type": "boolean"})

    return patch


def cmd_contacts_add(
    user_root: Path,
    schemas: Dict[str, Any],
    patch: Dict[str, Any],
) -> Dict[str, Any]:
    path, data = _load_rubrica_for_write(user_root, schemas)
    items: List[Dict[str, Any]] = data.setdefault("items", [])
    schema_def = schemas["archives"]["rubrica_contatti"]

    # Inferenza tipo se omesso
    working = dict(patch)
    if "tipo" not in working:
        if (working.get("nome") or working.get("cognome")) and not working.get("ragione_sociale"):
            working["tipo"] = "persona"

    record = apply_schema_defaults(working, schema_def)
    record = normalize_contact_fields(record)

    existing_ids = {str(c.get("id")) for c in items if isinstance(c, dict) and c.get("id")}
    if not record.get("id"):
        seed = (
            record.get("nome_display")
            or record.get("ragione_sociale")
            or f"{record.get('nome', '')} {record.get('cognome', '')}".strip()
        )
        record["id"] = generate_unique_id(schema_def.get("id_prefix", "cnt"), seed, existing_ids)
    elif record["id"] in existing_ids:
        raise ValueError(f"Contatto con id '{record['id']}' già esistente")

    errs, _ = validate_record_against_schema(
        record,
        schema_def["required_fields"],
        schema_def["fields"],
        f"rubrica_contatti[{record['id']}]",
        user_root=user_root,
    )
    if errs:
        raise ValueError("; ".join(errs))

    items.append(record)
    atomic_write_json(path, data, update_timestamp=True)
    return {"ok": True, "action": "added", "item": record, "path": str(path)}


def cmd_contacts_update(
    user_root: Path,
    schemas: Dict[str, Any],
    contact_id: str,
    patch: Dict[str, Any],
) -> Dict[str, Any]:
    path, data, exists = _load_rubrica_for_read(user_root)
    if not exists:
        raise KeyError(f"Rubrica non inizializzata; contatto '{contact_id}' non trovato")

    items: List[Dict[str, Any]] = data.get("items", [])
    idx = next((i for i, c in enumerate(items) if isinstance(c, dict) and c.get("id") == contact_id), None)
    if idx is None:
        raise KeyError(f"Contatto non trovato: {contact_id!r}")

    if "id" in patch and patch["id"] != contact_id:
        existing_ids = {str(c.get("id")) for c in items if isinstance(c, dict)}
        if patch["id"] in existing_ids:
            raise ValueError(f"Impossibile rinominare id in '{patch['id']}': già esistente")

    merged = copy.deepcopy(items[idx])
    merged.update(patch)
    merged = normalize_contact_fields(merged)

    schema_def = schemas["archives"]["rubrica_contatti"]
    errs, _ = validate_record_against_schema(
        merged,
        schema_def["required_fields"],
        schema_def["fields"],
        f"rubrica_contatti[{merged.get('id', contact_id)}]",
        user_root=user_root,
    )
    if errs:
        raise ValueError("; ".join(errs))

    items[idx] = merged
    atomic_write_json(path, data, update_timestamp=True)
    return {"ok": True, "action": "updated", "item": merged, "path": str(path)}


def cmd_contacts_delete(
    user_root: Path,
    contact_id: str,
    hard: bool = False,
) -> Dict[str, Any]:
    path, data, exists = _load_rubrica_for_read(user_root)
    if not exists:
        raise KeyError(f"Rubrica non inizializzata; contatto '{contact_id}' non trovato")

    items: List[Dict[str, Any]] = data.get("items", [])
    idx = next((i for i, c in enumerate(items) if isinstance(c, dict) and c.get("id") == contact_id), None)
    if idx is None:
        raise KeyError(f"Contatto non trovato: {contact_id!r}")

    if hard:
        removed = items.pop(idx)
        action = "hard_deleted"
        target_item = removed
    else:
        items[idx]["attivo"] = False
        action = "soft_deleted"
        target_item = items[idx]

    atomic_write_json(path, data, update_timestamp=True)
    return {"ok": True, "action": action, "id": contact_id, "item": target_item, "path": str(path)}


# ------------------------------------------------------------------------------
# Import / Export vCard (.vcf) e CSV (.csv) + Deduplica Intelligente
# ------------------------------------------------------------------------------

def _escape_vcard_text(text: str) -> str:
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", r"\n")
        .replace(",", r"\,")
        .replace(";", r"\;")
    )


def _unescape_vcard_text(text: str) -> str:
    return (
        str(text)
        .replace(r"\n", "\n")
        .replace(r"\N", "\n")
        .replace(r"\,", ",")
        .replace(r"\;", ";")
        .replace(r"\\", "\\")
    )


def _extract_vcard_extras(vcf_text: str) -> List[Dict[str, Any]]:
    """Estrae campi estesi (X-SDI, X-IBAN, X-PIVA, X-CF, CATEGORIES) per ogni VCARD."""
    raw_lines: List[str] = []
    for line in vcf_text.splitlines():
        if line.startswith((" ", "\t")) and raw_lines:
            raw_lines[-1] += line[1:]
        elif line.strip():
            raw_lines.append(line.strip())

    extras: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in raw_lines:
        upper = line.upper()
        if upper == "BEGIN:VCARD":
            cur = {"sdi": "", "iban": "", "piva": "", "cf": "", "categories": []}
            continue
        if upper == "END:VCARD":
            if cur is not None:
                extras.append(cur)
                cur = None
            continue
        if cur is None or ":" not in line:
            continue
        prop_part, val_part = line.split(":", 1)
        prop_name = prop_part.split(";", 1)[0].strip().upper()
        val = _unescape_vcard_text(val_part).strip()
        if prop_name == "X-SDI":
            cur["sdi"] = val
        elif prop_name == "X-IBAN":
            cur["iban"] = val
        elif prop_name in ("X-PIVA", "X-VAT"):
            cur["piva"] = val
        elif prop_name in ("X-CF", "X-FISCALCODE"):
            cur["cf"] = val
        elif prop_name == "CATEGORIES":
            # Split su virgole non escapate
            cats = [c.strip() for c in re.split(r"(?<!\\),", val_part) if c.strip()]
            cur["categories"].extend(_unescape_vcard_text(c) for c in cats)
    return extras


def _fallback_parse_vcf_content(vcf_text: str) -> List[Dict[str, Any]]:
    raw_lines: List[str] = []
    for line in vcf_text.splitlines():
        if line.startswith((" ", "\t")) and raw_lines:
            raw_lines[-1] += line[1:]
        elif line.strip():
            raw_lines.append(line.strip())

    cards: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in raw_lines:
        upper = line.upper()
        if upper == "BEGIN:VCARD":
            cur = {
                "fn": "", "family_name": "", "given_name": "", "org": "",
                "emails": [], "pec": "", "telephones": [], "address": "",
                "piva": "", "cf": "", "note": "",
            }
            continue
        if upper == "END:VCARD":
            if cur is not None:
                if not cur["fn"]:
                    cur["fn"] = f"{cur['given_name']} {cur['family_name']}".strip() or cur["org"]
                for em in cur["emails"]:
                    addr = em.get("address", "")
                    etype = em.get("type", "").lower()
                    if "pec" in etype or "legalmail" in addr.lower() or ".pec." in addr.lower():
                        cur["pec"] = addr
                        break
                cards.append(cur)
                cur = None
            continue
        if cur is None or ":" not in line:
            continue
        prop_part, val_part = line.split(":", 1)
        parts = prop_part.split(";")
        prop_name = parts[0].strip().upper()
        params = [p.strip() for p in parts[1:]]
        val = _unescape_vcard_text(val_part).strip()

        if prop_name == "FN":
            cur["fn"] = val
        elif prop_name == "N":
            n_parts = [p.strip() for p in val_part.split(";")]
            cur["family_name"] = _unescape_vcard_text(n_parts[0]) if len(n_parts) > 0 else ""
            cur["given_name"] = _unescape_vcard_text(n_parts[1]) if len(n_parts) > 1 else ""
        elif prop_name == "ORG":
            cur["org"] = _unescape_vcard_text(val_part.split(";")[0]).strip()
        elif prop_name == "EMAIL":
            em_type = "INTERNET"
            for p in params:
                if p.upper().startswith("TYPE="):
                    em_type = p[5:]
                elif p.upper() in ("WORK", "HOME", "PREF", "PEC"):
                    em_type = p
            cur["emails"].append({"address": val, "type": em_type})
        elif prop_name in ("TEL", "PHONE"):
            cur["telephones"].append({"number": val, "type": "WORK"})
        elif prop_name in ("ADR", "LABEL"):
            cur["address"] = " ".join(filter(None, [_unescape_vcard_text(x).strip() for x in val_part.split(";")]))
        elif prop_name in ("X-PIVA", "X-VAT"):
            cur["piva"] = val
        elif prop_name in ("X-CF", "X-FISCALCODE"):
            cur["cf"] = val
        elif prop_name in ("NOTE", "COMMENT"):
            cur["note"] = f"{cur['note']}\n{val}".strip() if cur["note"] else val
    return cards


def _find_matching_contact_index(
    incoming: Dict[str, Any],
    existing_items: List[Dict[str, Any]],
) -> Optional[int]:
    inc_piva = (incoming.get("partita_iva") or "").strip().upper()
    inc_cf = (incoming.get("codice_fiscale") or "").strip().upper()
    inc_emails = {
        e.strip().lower()
        for e in list(incoming.get("email") or []) + ([incoming.get("pec")] if incoming.get("pec") else [])
        if isinstance(e, str) and e.strip()
    }
    inc_name = (incoming.get("nome_display") or "").strip().lower()

    # 1. Partita IVA
    if inc_piva:
        for idx, ex in enumerate(existing_items):
            if (ex.get("partita_iva") or "").strip().upper() == inc_piva:
                return idx
    # 2. Codice Fiscale
    if inc_cf:
        for idx, ex in enumerate(existing_items):
            if (ex.get("codice_fiscale") or "").strip().upper() == inc_cf:
                return idx
    # 3. Email / PEC
    if inc_emails:
        for idx, ex in enumerate(existing_items):
            ex_emails = {
                e.strip().lower()
                for e in list(ex.get("email") or []) + ([ex.get("pec")] if ex.get("pec") else [])
                if isinstance(e, str) and e.strip()
            }
            if inc_emails & ex_emails:
                return idx
    # 4. Nome display
    if inc_name:
        for idx, ex in enumerate(existing_items):
            if (ex.get("nome_display") or "").strip().lower() == inc_name:
                return idx

    return None


def _merge_contact_non_destructive(
    existing: Dict[str, Any],
    incoming: Dict[str, Any],
) -> Tuple[Dict[str, Any], bool]:
    """Arricchisce `existing` con eventuali dati nuovi da `incoming` senza sovrascrivere campi già valorizzati."""
    merged = copy.deepcopy(existing)
    changed = False

    scalar_fields = (
        "ragione_sociale", "nome", "cognome", "pec", "indirizzo",
        "partita_iva", "codice_fiscale", "codice_sdi", "iban", "note",
    )
    for field in scalar_fields:
        ex_val = (merged.get(field) or "").strip() if isinstance(merged.get(field), str) else merged.get(field)
        in_val = (incoming.get(field) or "").strip() if isinstance(incoming.get(field), str) else incoming.get(field)
        if not ex_val and in_val:
            merged[field] = in_val
            changed = True

    if merged.get("condizioni_pagamento_gg") is None and incoming.get("condizioni_pagamento_gg") is not None:
        merged["condizioni_pagamento_gg"] = incoming["condizioni_pagamento_gg"]
        changed = True

    for list_field, ci in (("ruoli", True), ("email", True), ("telefoni", False), ("tag", True)):
        ex_list = list(merged.get(list_field) or [])
        in_list = list(incoming.get(list_field) or [])
        combined = _dedupe_str_list(ex_list + in_list, case_insensitive=ci)
        if len(combined) != len(ex_list):
            merged[list_field] = combined
            changed = True

    return normalize_contact_fields(merged), changed


def _upsert_imported_contacts(
    user_root: Path,
    schemas: Dict[str, Any],
    incoming_records: List[Dict[str, Any]],
    default_role: Optional[str] = None,
) -> Dict[str, Any]:
    path, data = _load_rubrica_for_write(user_root, schemas)
    items: List[Dict[str, Any]] = data.setdefault("items", [])
    schema_def = schemas["archives"]["rubrica_contatti"]
    valid_roles = set(schema_def["fields"]["ruoli"].get("item_enum", []))

    if default_role:
        default_role = default_role.strip().lower()
        if default_role not in valid_roles:
            raise ValueError(
                f"--default-role non valido: {default_role!r} (ammessi: {sorted(valid_roles)})"
            )

    imported = 0
    updated = 0
    skipped = 0
    import_errors: List[str] = []
    existing_ids = {str(c.get("id")) for c in items if isinstance(c, dict) and c.get("id")}

    for pos, raw_rec in enumerate(incoming_records, start=1):
        rec_in = dict(raw_rec)
        if default_role:
            cur_roles = list(rec_in.get("ruoli") or [])
            if default_role not in [r.lower() for r in cur_roles]:
                cur_roles.append(default_role)
            rec_in["ruoli"] = cur_roles

        candidate = apply_schema_defaults(rec_in, schema_def)
        candidate = normalize_contact_fields(candidate)
        if not candidate.get("nome_display"):
            skipped += 1
            continue

        match_idx = _find_matching_contact_index(candidate, items)
        if match_idx is not None:
            merged, changed = _merge_contact_non_destructive(items[match_idx], candidate)
            if not changed:
                skipped += 1
                continue
            errs, _ = validate_record_against_schema(
                merged,
                schema_def["required_fields"],
                schema_def["fields"],
                f"import[{pos}]",
                user_root=user_root,
            )
            if errs:
                import_errors.append(f"riga {pos} ({candidate.get('nome_display')}): {'; '.join(errs)}")
                skipped += 1
                continue
            items[match_idx] = merged
            updated += 1
        else:
            if not candidate.get("id") or candidate["id"] in existing_ids:
                candidate["id"] = generate_unique_id(
                    schema_def.get("id_prefix", "cnt"),
                    candidate["nome_display"],
                    existing_ids,
                )
            errs, _ = validate_record_against_schema(
                candidate,
                schema_def["required_fields"],
                schema_def["fields"],
                f"import[{pos}]",
                user_root=user_root,
            )
            if errs:
                import_errors.append(f"riga {pos} ({candidate.get('nome_display')}): {'; '.join(errs)}")
                skipped += 1
                continue
            items.append(candidate)
            existing_ids.add(candidate["id"])
            imported += 1

    if imported > 0 or updated > 0:
        atomic_write_json(path, data, update_timestamp=True)

    return {
        "ok": True,
        "path": str(path),
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "errors": import_errors,
    }


def cmd_contacts_import_vcf(
    user_root: Path,
    schemas: Dict[str, Any],
    vcf_file: str,
    default_role: Optional[str] = None,
) -> Dict[str, Any]:
    p = Path(vcf_file)
    if not p.is_file():
        raise FileNotFoundError(f"File vCard non trovato: {vcf_file}")

    try:
        raw_text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raw_text = p.read_text(encoding="latin-1")

    if m365_contacts_connector is not None and hasattr(m365_contacts_connector, "parse_vcf_file"):
        cards = m365_contacts_connector.parse_vcf_file(p)
    else:
        cards = _fallback_parse_vcf_content(raw_text)

    extras_list = _extract_vcard_extras(raw_text)
    valid_roles = set(schemas["archives"]["rubrica_contatti"]["fields"]["ruoli"].get("item_enum", []))

    records: List[Dict[str, Any]] = []
    for idx, card in enumerate(cards):
        ext = extras_list[idx] if idx < len(extras_list) else {}
        pec = (card.get("pec") or "").strip().lower()
        emails: List[str] = []
        for em in card.get("emails") or []:
            addr = (em.get("address") or "").strip().lower()
            etype = (em.get("type") or "").strip().lower()
            if not addr:
                continue
            if "pec" in etype and not pec:
                pec = addr
                continue
            if addr != pec:
                emails.append(addr)

        tels = [
            (t.get("number") or "").strip()
            for t in (card.get("telephones") or [])
            if (t.get("number") or "").strip()
        ]

        ruoli: List[str] = []
        tags: List[str] = []
        for cat in ext.get("categories") or []:
            c_low = cat.strip().lower()
            if not c_low:
                continue
            if c_low in valid_roles:
                ruoli.append(c_low)
            else:
                tags.append(cat.strip())

        org = (card.get("org") or "").strip()
        given = (card.get("given_name") or "").strip()
        family = (card.get("family_name") or "").strip()
        fn = (card.get("fn") or "").strip()
        if fn == "Senza Nome":
            fn = ""
        tipo = "azienda" if org else ("persona" if (given or family) else "azienda")

        records.append({
            "tipo": tipo,
            "nome_display": fn or org or f"{given} {family}".strip(),
            "ragione_sociale": org,
            "nome": given,
            "cognome": family,
            "ruoli": ruoli,
            "email": emails,
            "pec": pec,
            "telefoni": tels,
            "indirizzo": (card.get("address") or "").strip(),
            "partita_iva": (card.get("piva") or ext.get("piva") or "").strip(),
            "codice_fiscale": (card.get("cf") or ext.get("cf") or "").strip(),
            "codice_sdi": (ext.get("sdi") or "").strip(),
            "iban": (ext.get("iban") or "").strip(),
            "tag": tags,
            "note": (card.get("note") or "").strip(),
            "attivo": True,
        })

    res = _upsert_imported_contacts(user_root, schemas, records, default_role=default_role)
    res["source"] = str(p.resolve())
    res["parsed_cards"] = len(cards)
    return res


def cmd_contacts_export_vcf(
    user_root: Path,
    out_file: Optional[str] = None,
    roles: Optional[List[str]] = None,
    include_inactive: bool = False,
) -> Dict[str, Any]:
    _, data, _ = _load_rubrica_for_read(user_root)
    contacts = _filter_contacts(data.get("items", []), roles=roles, include_inactive=include_inactive)

    out_path = (
        Path(out_file).expanduser().resolve()
        if out_file
        else workspace_paths.get_user_archivi_dir(user_root=user_root) / "rubrica_contatti.vcf"
    )

    cards_out: List[str] = []
    for c in contacts:
        lines = ["BEGIN:VCARD", "VERSION:3.0"]
        fn = c.get("nome_display") or c.get("ragione_sociale") or f"{c.get('nome', '')} {c.get('cognome', '')}".strip() or "Contatto"
        lines.append(f"FN:{_escape_vcard_text(fn)}")
        lines.append(
            f"N:{_escape_vcard_text(c.get('cognome', ''))};{_escape_vcard_text(c.get('nome', ''))};;;"
        )
        if c.get("ragione_sociale"):
            lines.append(f"ORG:{_escape_vcard_text(c['ragione_sociale'])}")
        for em in c.get("email") or []:
            if str(em).strip():
                lines.append(f"EMAIL;TYPE=WORK:{str(em).strip()}")
        if c.get("pec"):
            lines.append(f"EMAIL;TYPE=PEC:{str(c['pec']).strip()}")
        for tel in c.get("telefoni") or []:
            if str(tel).strip():
                lines.append(f"TEL;TYPE=WORK:{str(tel).strip()}")
        if c.get("indirizzo"):
            lines.append(f"ADR;TYPE=WORK:;;{_escape_vcard_text(c['indirizzo'])};;;;")
        if c.get("partita_iva"):
            lines.append(f"X-PIVA:{c['partita_iva']}")
        if c.get("codice_fiscale"):
            lines.append(f"X-CF:{c['codice_fiscale']}")
        if c.get("codice_sdi"):
            lines.append(f"X-SDI:{c['codice_sdi']}")
        if c.get("iban"):
            lines.append(f"X-IBAN:{c['iban']}")

        cats = _dedupe_str_list(list(c.get("ruoli") or []) + list(c.get("tag") or []), case_insensitive=True)
        if cats:
            lines.append("CATEGORIES:" + ",".join(_escape_vcard_text(x) for x in cats))
        if c.get("note"):
            lines.append(f"NOTE:{_escape_vcard_text(c['note'])}")

        lines.append("END:VCARD")
        cards_out.append("\r\n".join(lines))

    content = ("\r\n".join(cards_out) + "\r\n") if cards_out else ""
    atomic_write_text(out_path, content, encoding="utf-8")
    return {
        "ok": True,
        "out_file": str(out_path),
        "exported_count": len(contacts),
    }


def _normalize_header_key(name: str) -> str:
    s = (name or "").strip().lower()
    s = s.replace("à", "a").replace("è", "e").replace("é", "e").replace("ì", "i").replace("ò", "o").replace("ù", "u")
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def cmd_contacts_import_csv(
    user_root: Path,
    schemas: Dict[str, Any],
    csv_file: str,
    default_role: Optional[str] = None,
) -> Dict[str, Any]:
    p = Path(csv_file)
    if not p.is_file():
        raise FileNotFoundError(f"File CSV non trovato: {csv_file}")

    try:
        raw_text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raw_text = p.read_text(encoding="latin-1")

    first_line = next((ln for ln in raw_text.splitlines() if ln.strip()), "")
    delimiter = ";" if first_line.count(";") >= first_line.count(",") and ";" in first_line else ","

    valid_roles = set(schemas["archives"]["rubrica_contatti"]["fields"]["ruoli"].get("item_enum", []))
    valid_types = set(schemas["archives"]["rubrica_contatti"]["fields"]["tipo"].get("enum", []))

    reader = csv.DictReader(io.StringIO(raw_text), delimiter=delimiter)
    records: List[Dict[str, Any]] = []

    for row in reader:
        norm_row: Dict[str, str] = {}
        for k, v in row.items():
            if k is None:
                continue
            nk = _normalize_header_key(k)
            if nk and nk not in norm_row:
                norm_row[nk] = (v or "").strip()

        def pick(*keys: str) -> str:
            for k in keys:
                if norm_row.get(k):
                    return norm_row[k]
            return ""

        nome_display = pick("nome_display", "nome_completo", "display_name", "full_name", "fn", "name", "contatto")
        ragione = pick("ragione_sociale", "azienda", "societa", "company", "org", "organizzazione")
        nome = pick("nome", "first_name", "given_name")
        cognome = pick("cognome", "last_name", "family_name", "surname")
        tipo_raw = pick("tipo", "type").lower()
        ruoli_raw = pick("ruoli", "ruolo", "roles", "role")
        email_raw = pick("email", "email_principale", "emails", "e_mail", "mail")
        pec = pick("pec")
        tel_raw = pick("telefoni", "telefono", "telefono_principale", "tel", "phone", "cellulare", "mobile")
        indirizzo = pick("indirizzo", "address")
        piva = pick("partita_iva", "p_iva", "piva", "vat")
        cf = pick("codice_fiscale", "cf", "c_f", "fiscal_code")
        sdi = pick("codice_sdi", "sdi", "codice_destinatario")
        iban = pick("iban")
        pag_raw = pick("condizioni_pagamento_gg", "pag_gg", "pagamento_gg", "giorni_pagamento")
        tag_raw = pick("tag", "tags", "etichette", "categories")
        note = pick("note", "notes")
        attivo_raw = pick("attivo", "active")

        if not nome_display and not ragione and not nome and not cognome and not email_raw and not pec:
            continue

        def split_cell(val: str) -> List[str]:
            if not val:
                return []
            return [x.strip() for x in re.split(r"[,|]", val) if x.strip()]

        ruoli: List[str] = []
        extra_tags: List[str] = split_cell(tag_raw)
        for token in split_cell(ruoli_raw):
            t_low = token.lower()
            if t_low in valid_roles:
                ruoli.append(t_low)
            else:
                extra_tags.append(token)

        tipo = tipo_raw if tipo_raw in valid_types else ("azienda" if ragione else ("persona" if (nome or cognome) else "azienda"))

        pag_gg: Optional[int] = None
        if pag_raw:
            try:
                pag_gg = int(pag_raw)
            except ValueError:
                pag_gg = None

        attivo = True
        if attivo_raw:
            try:
                attivo = coerce_field_value(attivo_raw, {"type": "boolean"})
            except ValueError:
                attivo = True

        records.append({
            "tipo": tipo,
            "nome_display": nome_display or ragione or f"{nome} {cognome}".strip(),
            "ragione_sociale": ragione,
            "nome": nome,
            "cognome": cognome,
            "ruoli": ruoli,
            "email": split_cell(email_raw),
            "pec": pec,
            "telefoni": split_cell(tel_raw),
            "indirizzo": indirizzo,
            "partita_iva": piva,
            "codice_fiscale": cf,
            "codice_sdi": sdi,
            "iban": iban,
            "condizioni_pagamento_gg": pag_gg,
            "tag": extra_tags,
            "note": note,
            "attivo": attivo,
        })

    res = _upsert_imported_contacts(user_root, schemas, records, default_role=default_role)
    res["source"] = str(p.resolve())
    res["delimiter"] = delimiter
    res["parsed_rows"] = len(records)
    return res


def cmd_contacts_export_csv(
    user_root: Path,
    out_file: Optional[str] = None,
    roles: Optional[List[str]] = None,
    include_inactive: bool = False,
) -> Dict[str, Any]:
    _, data, _ = _load_rubrica_for_read(user_root)
    contacts = _filter_contacts(data.get("items", []), roles=roles, include_inactive=include_inactive)

    out_path = (
        Path(out_file).expanduser().resolve()
        if out_file
        else workspace_paths.get_user_archivi_dir(user_root=user_root) / "rubrica_contatti.csv"
    )

    fieldnames = [
        "id", "tipo", "nome_display", "ragione_sociale", "nome", "cognome",
        "ruoli", "email", "pec", "telefoni", "indirizzo", "partita_iva",
        "codice_fiscale", "codice_sdi", "iban", "condizioni_pagamento_gg",
        "tag", "note", "attivo",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, delimiter=";", lineterminator="\r\n")
    writer.writeheader()
    for c in contacts:
        writer.writerow({
            "id": c.get("id", ""),
            "tipo": c.get("tipo", ""),
            "nome_display": c.get("nome_display", ""),
            "ragione_sociale": c.get("ragione_sociale", ""),
            "nome": c.get("nome", ""),
            "cognome": c.get("cognome", ""),
            "ruoli": ", ".join(str(x) for x in (c.get("ruoli") or [])),
            "email": ", ".join(str(x) for x in (c.get("email") or [])),
            "pec": c.get("pec", ""),
            "telefoni": ", ".join(str(x) for x in (c.get("telefoni") or [])),
            "indirizzo": c.get("indirizzo", ""),
            "partita_iva": c.get("partita_iva", ""),
            "codice_fiscale": c.get("codice_fiscale", ""),
            "codice_sdi": c.get("codice_sdi", ""),
            "iban": c.get("iban", ""),
            "condizioni_pagamento_gg": "" if c.get("condizioni_pagamento_gg") is None else str(c["condizioni_pagamento_gg"]),
            "tag": ", ".join(str(x) for x in (c.get("tag") or [])),
            "note": str(c.get("note", "")).replace("\r", " ").replace("\n", " "),
            "attivo": "true" if c.get("attivo", True) else "false",
        })

    atomic_write_text(out_path, buf.getvalue(), encoding="utf-8-sig")
    return {
        "ok": True,
        "out_file": str(out_path),
        "exported_count": len(contacts),
    }


# ==============================================================================
# CRUD GENERICO MICRO-ARCHIVI (`items`)
# ==============================================================================

def _resolve_generic_archive(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
) -> Tuple[Path, Optional[Dict[str, Any]]]:
    manifest_path = workspace_paths.get_archivi_manifest_path(user_root=user_root)
    uri: Optional[str] = None
    if manifest_path.is_file():
        manifest_data = read_json_file(manifest_path)
        entry = (manifest_data.get("archives") or {}).get(archive_id)
        if isinstance(entry, dict):
            if entry.get("format") and entry.get("format") != "json":
                raise ValueError(f"Archivio '{archive_id}' non è in formato JSON (format={entry.get('format')})")
            uri = entry.get("path")

    schema_def = schemas.get("archives", {}).get(archive_id)
    if uri is None and schema_def is not None:
        uri = schema_def.get("default_path")

    if uri is None:
        raise FileNotFoundError(
            f"Archivio '{archive_id}' non trovato in manifest.json né tra i template in schemas.json"
        )

    resolved = workspace_paths.resolve_user_uri(uri, user_root=user_root)
    return resolved, schema_def


def _load_generic_archive_data(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
) -> Tuple[Path, Dict[str, Any], Optional[Dict[str, Any]]]:
    path, schema_def = _resolve_generic_archive(user_root, schemas, archive_id)
    if not path.is_file():
        raise FileNotFoundError(
            f"File archivio '{archive_id}' non trovato ({path}). Esegui prima: init-archive {archive_id}"
        )
    data = read_json_file(path)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError(f"Archivio '{archive_id}' non conforme all'envelope JSON con array 'items'")
    if schema_def is None:
        atype = data.get("archive_type")
        if isinstance(atype, str) and atype in schemas.get("archives", {}):
            schema_def = schemas["archives"][atype]
    return path, data, schema_def


def _parse_item_payload(
    args: argparse.Namespace,
    schema_def: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if getattr(args, "file", None):
        file_obj = read_json_file(Path(args.file))
        if not isinstance(file_obj, dict):
            raise ValueError("--file deve contenere un oggetto JSON")
        payload.update(file_obj)
    if getattr(args, "data", None):
        data_obj = json.loads(args.data)
        if not isinstance(data_obj, dict):
            raise ValueError("--data deve contenere un oggetto JSON")
        payload.update(data_obj)

    fields_spec = (schema_def or {}).get("fields", {})
    for kv in getattr(args, "field", None) or []:
        if "=" not in kv:
            raise ValueError(f"--field deve avere formato chiave=valore: {kv!r}")
        k, v = kv.split("=", 1)
        k = k.strip()
        if not k:
            raise ValueError(f"Chiave vuota in --field: {kv!r}")
        payload[k] = coerce_field_value(v, fields_spec.get(k))

    return payload


def cmd_items_list(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    include_inactive: bool = False,
) -> Dict[str, Any]:
    path, data, _ = _load_generic_archive_data(user_root, schemas, archive_id)
    items = [
        it for it in data.get("items", [])
        if isinstance(it, dict) and (include_inactive or it.get("attivo", True) is not False)
    ]
    return {
        "ok": True,
        "archive": archive_id,
        "path": str(path),
        "count": len(items),
        "items": items,
    }


def _flatten_item_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return " ".join(_flatten_item_text(v) for v in value)
    if isinstance(value, dict):
        return " ".join(_flatten_item_text(v) for v in value.values())
    return str(value)


def cmd_items_search(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    query: str,
    include_inactive: bool = False,
) -> Dict[str, Any]:
    path, data, _ = _load_generic_archive_data(user_root, schemas, archive_id)
    q = (query or "").strip().lower()
    tokens = [t for t in q.split() if t]
    matches: List[Dict[str, Any]] = []
    for it in data.get("items", []):
        if not isinstance(it, dict):
            continue
        if not include_inactive and it.get("attivo", True) is False:
            continue
        if not tokens:
            matches.append(it)
            continue
        haystack = _flatten_item_text(it).lower()
        if all(tok in haystack for tok in tokens):
            matches.append(it)
    return {
        "ok": True,
        "archive": archive_id,
        "query": query,
        "path": str(path),
        "count": len(matches),
        "items": matches,
    }


def cmd_items_get(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    item_id: str,
) -> Dict[str, Any]:
    _, data, _ = _load_generic_archive_data(user_root, schemas, archive_id)
    for it in data.get("items", []):
        if isinstance(it, dict) and it.get("id") == item_id:
            return {"ok": True, "archive": archive_id, "item": it}
    raise KeyError(f"Elemento '{item_id}' non trovato in '{archive_id}'")


def cmd_items_add(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    path, data, schema_def = _load_generic_archive_data(user_root, schemas, archive_id)
    items: List[Dict[str, Any]] = data["items"]

    record = apply_schema_defaults(payload, schema_def) if schema_def else dict(payload)
    if archive_id == "rubrica_contatti":
        record = normalize_contact_fields(record)

    existing_ids = {str(it.get("id")) for it in items if isinstance(it, dict) and it.get("id")}
    if not record.get("id"):
        prefix = (schema_def or {}).get("id_prefix", "itm")
        seed = (
            record.get("nome_display")
            or record.get("nome")
            or record.get("titolo")
            or record.get("chiave")
            or record.get("codice")
            or ""
        )
        record["id"] = generate_unique_id(prefix, str(seed), existing_ids)
    elif record["id"] in existing_ids:
        raise ValueError(f"Elemento con id '{record['id']}' già esistente in '{archive_id}'")

    if schema_def is not None:
        errs, _ = validate_record_against_schema(
            record,
            schema_def["required_fields"],
            schema_def["fields"],
            f"{archive_id}[{record['id']}]",
            user_root=user_root,
        )
        if errs:
            raise ValueError("; ".join(errs))

    items.append(record)
    atomic_write_json(path, data, update_timestamp=True)
    return {"ok": True, "action": "added", "archive": archive_id, "item": record, "path": str(path)}


def cmd_items_update(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    item_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    path, data, schema_def = _load_generic_archive_data(user_root, schemas, archive_id)
    items: List[Dict[str, Any]] = data["items"]
    idx = next((i for i, it in enumerate(items) if isinstance(it, dict) and it.get("id") == item_id), None)
    if idx is None:
        raise KeyError(f"Elemento '{item_id}' non trovato in '{archive_id}'")

    if "id" in payload and payload["id"] != item_id:
        existing_ids = {str(it.get("id")) for it in items if isinstance(it, dict)}
        if payload["id"] in existing_ids:
            raise ValueError(f"Impossibile rinominare id in '{payload['id']}': già esistente")

    merged = copy.deepcopy(items[idx])
    merged.update(payload)
    if archive_id == "rubrica_contatti":
        merged = normalize_contact_fields(merged)

    if schema_def is not None:
        errs, _ = validate_record_against_schema(
            merged,
            schema_def["required_fields"],
            schema_def["fields"],
            f"{archive_id}[{merged.get('id', item_id)}]",
            user_root=user_root,
        )
        if errs:
            raise ValueError("; ".join(errs))

    items[idx] = merged
    atomic_write_json(path, data, update_timestamp=True)
    return {"ok": True, "action": "updated", "archive": archive_id, "item": merged, "path": str(path)}


def cmd_items_delete(
    user_root: Path,
    schemas: Dict[str, Any],
    archive_id: str,
    item_id: str,
    hard: bool = False,
) -> Dict[str, Any]:
    path, data, schema_def = _load_generic_archive_data(user_root, schemas, archive_id)
    items: List[Dict[str, Any]] = data["items"]
    idx = next((i for i, it in enumerate(items) if isinstance(it, dict) and it.get("id") == item_id), None)
    if idx is None:
        raise KeyError(f"Elemento '{item_id}' non trovato in '{archive_id}'")

    has_attivo = (
        (schema_def is not None and "attivo" in schema_def.get("fields", {}))
        or ("attivo" in items[idx])
    )
    if hard or not has_attivo:
        removed = items.pop(idx)
        action = "hard_deleted"
        target = removed
    else:
        items[idx]["attivo"] = False
        action = "soft_deleted"
        target = items[idx]

    atomic_write_json(path, data, update_timestamp=True)
    return {"ok": True, "action": action, "archive": archive_id, "id": item_id, "item": target, "path": str(path)}


# ==============================================================================
# FORMATTATORE OUTPUT UMANO
# ==============================================================================

def print_human(command: str, result: Dict[str, Any]) -> None:
    if command == "templates":
        print(f"Template archivi universali (schema v{result.get('schema_version')}):")
        for t in result.get("templates", []):
            core = "CORE" if t["required_core"] else "OPZ "
            print(f"  [{core}] {t['id']} -> {t['default_path']}")
            print(f"         {t['description']} | req: {', '.join(t['required_fields'])}")
        return

    if command == "init":
        print(f"Archivi inizializzati in: {result['archivi_dir']}")
        for k, v in result.get("actions", {}).items():
            print(f"  - {k}: {v}")
        return

    if command == "init-archive":
        print(
            f"Archivio '{result['archive_type']}': file={result['file_status']}, "
            f"manifest={result['manifest_status']} -> {result['resolved_path']}"
        )
        return

    if command == "list":
        if not result.get("manifest_exists"):
            print(f"Nessun manifest trovato in {result['manifest_path']}. Esegui 'init'.")
            return
        print(f"Archivi registrati ({result.get('count', 0)}) in {result['user_root']}:")
        for a in result.get("archives", []):
            status = "OK" if a["exists"] else "MANCANTE"
            cnt = "-" if a["records_count"] is None else str(a["records_count"])
            owner = f" [proc:{a['owner_proc']}]" if a.get("owner_proc") else ""
            print(f"  - {a['id']} ({a['scope']}/{a['format']}) [{status}, records={cnt}]{owner} -> {a['path']}")
            if a.get("description"):
                print(f"      {a['description']}")
        return

    if command == "register-custom":
        e = result["entry"]
        print(
            f"Archivio '{e['id']}' ({result['action']}) -> {e['path']} "
            f"[{e['scope']}/{e['format']}] (esiste={result['file_exists']})"
        )
        return

    if command == "validate":
        verdict = "VALIDO" if result["valid"] else "ERRORI RILEVATI"
        print(
            f"Validazione archivi [{verdict}] — errori: {result['errors_count']}, "
            f"warning: {result['warnings_count']}"
        )
        for err in result.get("errors", []):
            print(f"  [ERR] {err}")
        for warn in result.get("warnings", []):
            print(f"  [WRN] {warn}")
        return

    if command in ("contacts-list", "contacts-search"):
        items = result.get("items", [])
        print(f"Contatti trovati: {len(items)}")
        for c in items:
            roles = ",".join(c.get("ruoli") or [])
            email = c.get("pec") or ((c.get("email") or [""])[0])
            inactive = " [INATTIVO]" if c.get("attivo", True) is False else ""
            print(f"  - {c['id']} | {c.get('nome_display', '')} ({c.get('tipo', '')}) [{roles}] {email}{inactive}")
        return

    if command in ("contacts-get", "contacts-add", "contacts-update", "contacts-delete"):
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    if command in ("contacts-import-vcf", "contacts-import-csv"):
        print(
            f"Import completato da {result.get('source')}: "
            f"imported={result['imported']}, updated={result['updated']}, skipped={result['skipped']}"
        )
        for err in result.get("errors", []):
            print(f"  [ERR] {err}")
        return

    if command in ("contacts-export-vcf", "contacts-export-csv"):
        print(f"Export completato ({result['exported_count']} contatti) -> {result['out_file']}")
        return

    if command in ("items-list", "items-search"):
        items = result.get("items", [])
        print(f"Archivio '{result['archive']}' — elementi trovati: {len(items)}")
        for it in items:
            label = it.get("nome_display") or it.get("nome") or it.get("titolo") or it.get("chiave") or ""
            inactive = " [INATTIVO]" if it.get("attivo", True) is False else ""
            print(f"  - {it.get('id', '?')} | {label}{inactive}")
        return

    print(json.dumps(result, indent=2, ensure_ascii=False))


# ==============================================================================
# COSTRUZIONE PARSER CLI (CON SUPPORTO --user-root E --json IN OGNI POSIZIONE)
# ==============================================================================

def _make_global_parent() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument(
        "--user-root",
        default=argparse.SUPPRESS,
        help="Override della directory utente (<USER_ROOT>)",
    )
    p.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Stampa output JSON pulito",
    )
    return p


def _add_contact_mutation_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data", help="Payload JSON inline del contatto")
    parser.add_argument("--file", help="Percorso file JSON con i dati del contatto")
    parser.add_argument("--id", help="ID univoco del contatto")
    parser.add_argument("--tipo", choices=["persona", "azienda", "ente"], help="Tipo anagrafica")
    parser.add_argument("--nome-display", dest="nome_display", help="Nome visualizzato")
    parser.add_argument("--ragione-sociale", dest="ragione_sociale", help="Ragione sociale")
    parser.add_argument("--nome", help="Nome proprio")
    parser.add_argument("--cognome", help="Cognome")
    parser.add_argument("--role", action="append", help="Ruolo (ripetibile o separato da virgola)")
    parser.add_argument("--email", action="append", help="Email (ripetibile o separato da virgola)")
    parser.add_argument("--pec", help="Indirizzo PEC")
    parser.add_argument("--telefono", "--tel", dest="telefono", action="append", help="Telefono (ripetibile o virgola)")
    parser.add_argument("--indirizzo", help="Indirizzo completo")
    parser.add_argument("--piva", help="Partita IVA italiana")
    parser.add_argument("--cf", help="Codice Fiscale")
    parser.add_argument("--sdi", help="Codice destinatario SDI")
    parser.add_argument("--iban", help="Codice IBAN")
    parser.add_argument("--pag-gg", dest="pag_gg", type=int, help="Condizioni pagamento (giorni)")
    parser.add_argument("--tag", action="append", help="Tag (ripetibile o separato da virgola)")
    parser.add_argument("--note", help="Note libere")
    parser.add_argument("--attivo", help="Stato attivo (true/false)")


def build_parser() -> argparse.ArgumentParser:
    gp = _make_global_parent()

    parser = argparse.ArgumentParser(
        prog="archivi_manager.py",
        description="Gestore archivi strutturati utente, rubrica contatti e validazione schema.",
    )
    parser.add_argument("--user-root", default=None, help="Override della directory utente (<USER_ROOT>)")
    parser.add_argument("--json", action="store_true", default=False, help="Stampa output JSON pulito")

    sub = parser.add_subparsers(dest="command", required=True)

    # 1. templates
    sub.add_parser("templates", parents=[gp], help="Elenca i template universali disponibili")

    # 2. init
    sub.add_parser("init", parents=[gp], help="Inizializza <USER_ROOT>/archivi/ (manifest + rubrica_contatti)")

    # 3. init-archive
    p_init_arc = sub.add_parser("init-archive", parents=[gp], help="Istanzia un archivio da template e lo registra")
    p_init_arc.add_argument("tipo", help="Tipo archivio (es. catalogo_prestazioni, scadenze_ricorrenti, ...)")
    p_init_arc.add_argument("--force", action="store_true", help="Sovrascrive il file se già esistente (crea .bak)")

    # 4. list
    sub.add_parser("list", parents=[gp], help="Mostra tutti gli archivi registrati in manifest.json")

    # 5. register-custom
    p_reg = sub.add_parser("register-custom", parents=[gp], help="Registra/aggiorna un archivio custom nel manifest")
    p_reg.add_argument("--id", required=True, help="ID univoco archivio")
    p_reg.add_argument("--path", required=True, help="Percorso canonico user://...")
    p_reg.add_argument("--format", required=True, choices=["json", "sqlite"], help="Formato archivio")
    p_reg.add_argument("--description", required=True, help="Descrizione archivio")
    p_reg.add_argument("--scope", default="vertical", choices=["vertical", "universal"], help="Scope archivio")
    p_reg.add_argument("--owner-proc", dest="owner_proc", default=None, help="Procedura proprietaria (es. PROC-003)")
    p_reg.add_argument("--keys", default="id", help="Chiavi primarie separate da virgola (default: id)")

    # 6. validate
    sub.add_parser("validate", parents=[gp], help="Valida manifest.json e tutti gli archivi dichiarati")

    # 7. contacts
    p_cnt = sub.add_parser("contacts", parents=[gp], help="CRUD e import/export su rubrica_contatti.json")
    cnt_sub = p_cnt.add_subparsers(dest="contacts_cmd", required=True)

    p_cnt_list = cnt_sub.add_parser("list", parents=[gp], help="Elenca contatti")
    p_cnt_list.add_argument("--role", action="append", help="Filtra per ruolo")
    p_cnt_list.add_argument("--tag", action="append", help="Filtra per tag")
    p_cnt_list.add_argument("--include-inactive", action="store_true", help="Include contatti disattivati")

    p_cnt_search = cnt_sub.add_parser("search", parents=[gp], help="Cerca contatti")
    p_cnt_search.add_argument("query", help="Testo da cercare")
    p_cnt_search.add_argument("--role", action="append", help="Filtra per ruolo")
    p_cnt_search.add_argument("--tag", action="append", help="Filtra per tag")
    p_cnt_search.add_argument("--include-inactive", action="store_true", help="Include contatti disattivati")

    p_cnt_get = cnt_sub.add_parser("get", parents=[gp], help="Mostra un contatto per ID")
    p_cnt_get.add_argument("id", help="ID contatto")

    p_cnt_add = cnt_sub.add_parser("add", parents=[gp], help="Aggiunge un contatto validato")
    _add_contact_mutation_flags(p_cnt_add)

    p_cnt_upd = cnt_sub.add_parser("update", parents=[gp], help="Aggiorna parzialmente un contatto")
    p_cnt_upd.add_argument("contact_id", help="ID contatto da aggiornare")
    _add_contact_mutation_flags(p_cnt_upd)

    p_cnt_del = cnt_sub.add_parser("delete", parents=[gp], help="Elimina un contatto (default soft-delete)")
    p_cnt_del.add_argument("contact_id", help="ID contatto")
    p_cnt_del.add_argument("--hard", action="store_true", help="Rimozione fisica definitiva")

    p_cnt_ivcf = cnt_sub.add_parser("import-vcf", parents=[gp], help="Importa contatti da file .vcf con deduplica")
    p_cnt_ivcf.add_argument("file", help="Percorso file .vcf")
    p_cnt_ivcf.add_argument("--default-role", dest="default_role", default=None, help="Ruolo default da assegnare")

    p_cnt_evcf = cnt_sub.add_parser("export-vcf", parents=[gp], help="Esporta rubrica in formato vCard 3.0")
    p_cnt_evcf.add_argument("out_file", nargs="?", default=None, help="Percorso output .vcf")
    p_cnt_evcf.add_argument("--role", action="append", help="Filtra per ruolo")
    p_cnt_evcf.add_argument("--include-inactive", action="store_true", help="Include contatti disattivati")

    p_cnt_icsv = cnt_sub.add_parser("import-csv", parents=[gp], help="Importa contatti da file .csv con deduplica")
    p_cnt_icsv.add_argument("file", help="Percorso file .csv")
    p_cnt_icsv.add_argument("--default-role", dest="default_role", default=None, help="Ruolo default da assegnare")

    p_cnt_ecsv = cnt_sub.add_parser("export-csv", parents=[gp], help="Esporta rubrica in formato CSV (UTF-8 BOM, ';')")
    p_cnt_ecsv.add_argument("out_file", nargs="?", default=None, help="Percorso output .csv")
    p_cnt_ecsv.add_argument("--role", action="append", help="Filtra per ruolo")
    p_cnt_ecsv.add_argument("--include-inactive", action="store_true", help="Include contatti disattivati")

    # 8. items
    arc_parent = argparse.ArgumentParser(add_help=False)
    arc_parent.add_argument("--archive", default=argparse.SUPPRESS, help="ID archivio JSON target")

    p_items = sub.add_parser("items", parents=[gp, arc_parent], help="CRUD generico su micro-archivi universali JSON")
    items_sub = p_items.add_subparsers(dest="items_cmd", required=True)

    p_it_list = items_sub.add_parser("list", parents=[gp, arc_parent], help="Elenca elementi dell'archivio")
    p_it_list.add_argument("--include-inactive", action="store_true", help="Include elementi disattivati")

    p_it_search = items_sub.add_parser("search", parents=[gp, arc_parent], help="Cerca elementi nell'archivio")
    p_it_search.add_argument("query", help="Testo da cercare")
    p_it_search.add_argument("--include-inactive", action="store_true", help="Include elementi disattivati")

    p_it_get = items_sub.add_parser("get", parents=[gp, arc_parent], help="Recupera un elemento per ID")
    p_it_get.add_argument("item_id", help="ID elemento")

    p_it_add = items_sub.add_parser("add", parents=[gp, arc_parent], help="Aggiunge un elemento validato")
    p_it_add.add_argument("--data", help="Payload JSON inline")
    p_it_add.add_argument("--file", help="File JSON con payload")
    p_it_add.add_argument("--field", action="append", help="Coppia chiave=valore (ripetibile)")

    p_it_upd = items_sub.add_parser("update", parents=[gp, arc_parent], help="Aggiorna parzialmente un elemento")
    p_it_upd.add_argument("item_id", help="ID elemento")
    p_it_upd.add_argument("--data", help="Payload JSON inline")
    p_it_upd.add_argument("--file", help="File JSON con payload")
    p_it_upd.add_argument("--field", action="append", help="Coppia chiave=valore (ripetibile)")

    p_it_del = items_sub.add_parser("delete", parents=[gp, arc_parent], help="Elimina un elemento")
    p_it_del.add_argument("item_id", help="ID elemento")
    p_it_del.add_argument("--hard", action="store_true", help="Rimozione fisica definitiva")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))

    try:
        user_root = get_user_root_resolved(getattr(args, "user_root", None))
        schemas = load_schemas()
        cmd = args.command
        fmt_key = cmd
        exit_code = 0

        if cmd == "templates":
            result = cmd_templates(schemas)
        elif cmd == "init":
            result = cmd_init(user_root, schemas)
        elif cmd == "init-archive":
            result = cmd_init_archive(args.tipo, user_root, schemas, force=bool(args.force))
        elif cmd == "list":
            result = cmd_list(user_root)
        elif cmd == "register-custom":
            result = cmd_register_custom(
                user_root=user_root,
                schemas=schemas,
                archive_id=args.id,
                uri_path=args.path,
                fmt=args.format,
                description=args.description,
                scope=args.scope,
                owner_proc=args.owner_proc,
                keys_raw=args.keys,
            )
        elif cmd == "validate":
            result = cmd_validate(user_root, schemas)
            exit_code = 0 if result["valid"] else 1
        elif cmd == "contacts":
            subcmd = args.contacts_cmd
            fmt_key = f"contacts-{subcmd}"
            if subcmd == "list":
                result = cmd_contacts_list(
                    user_root,
                    roles=_split_multi_values(args.role),
                    tags=_split_multi_values(args.tag),
                    include_inactive=bool(args.include_inactive),
                )
            elif subcmd == "search":
                result = cmd_contacts_search(
                    user_root,
                    query=args.query,
                    roles=_split_multi_values(args.role),
                    tags=_split_multi_values(args.tag),
                    include_inactive=bool(args.include_inactive),
                )
            elif subcmd == "get":
                result = cmd_contacts_get(user_root, args.id)
            elif subcmd == "add":
                patch = _extract_contact_patch_from_args(args)
                result = cmd_contacts_add(user_root, schemas, patch)
            elif subcmd == "update":
                patch = _extract_contact_patch_from_args(args)
                result = cmd_contacts_update(user_root, schemas, args.contact_id, patch)
            elif subcmd == "delete":
                result = cmd_contacts_delete(user_root, args.contact_id, hard=bool(args.hard))
            elif subcmd == "import-vcf":
                result = cmd_contacts_import_vcf(
                    user_root, schemas, args.file, default_role=args.default_role
                )
            elif subcmd == "export-vcf":
                result = cmd_contacts_export_vcf(
                    user_root,
                    out_file=args.out_file,
                    roles=_split_multi_values(args.role),
                    include_inactive=bool(args.include_inactive),
                )
            elif subcmd == "import-csv":
                result = cmd_contacts_import_csv(
                    user_root, schemas, args.file, default_role=args.default_role
                )
            elif subcmd == "export-csv":
                result = cmd_contacts_export_csv(
                    user_root,
                    out_file=args.out_file,
                    roles=_split_multi_values(args.role),
                    include_inactive=bool(args.include_inactive),
                )
            else:
                raise ValueError(f"Sottocomando contacts sconosciuto: {subcmd}")
        elif cmd == "items":
            subcmd = args.items_cmd
            fmt_key = f"items-{subcmd}"
            archive_id = getattr(args, "archive", None)
            if not archive_id:
                raise ValueError("Parametro obbligatorio mancante: --archive <id>")
            if subcmd == "list":
                result = cmd_items_list(
                    user_root, schemas, archive_id, include_inactive=bool(args.include_inactive)
                )
            elif subcmd == "search":
                result = cmd_items_search(
                    user_root, schemas, archive_id, args.query, include_inactive=bool(args.include_inactive)
                )
            elif subcmd == "get":
                result = cmd_items_get(user_root, schemas, archive_id, args.item_id)
            elif subcmd == "add":
                _, schema_def = _resolve_generic_archive(user_root, schemas, archive_id)
                payload = _parse_item_payload(args, schema_def)
                result = cmd_items_add(user_root, schemas, archive_id, payload)
            elif subcmd == "update":
                _, schema_def = _resolve_generic_archive(user_root, schemas, archive_id)
                payload = _parse_item_payload(args, schema_def)
                result = cmd_items_update(user_root, schemas, archive_id, args.item_id, payload)
            elif subcmd == "delete":
                result = cmd_items_delete(
                    user_root, schemas, archive_id, args.item_id, hard=bool(args.hard)
                )
            else:
                raise ValueError(f"Sottocomando items sconosciuto: {subcmd}")
        else:
            raise ValueError(f"Comando sconosciuto: {cmd}")

        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print_human(fmt_key, result)
        return exit_code

    except Exception as exc:
        err_payload = {"ok": False, "error": str(exc)}
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
