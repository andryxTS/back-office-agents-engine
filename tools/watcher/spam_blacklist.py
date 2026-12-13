#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/spam_blacklist.py
-------------------------------
Gestione Blacklist & Whitelist anti-spam strutturata (`<USER_ROOT>/config/email_blacklist.json`)
con scudo di protezione anti-falso-positivo (Rubrica, PEC, Banche/SDI/FatturaPA, domini propri,
Whitelist) e granularita' intelligente:
- domini aziendali dedicati -> blocco su `@dominio` registrabile (es. `@pagheonline.info`)
- provider consumer/condivisi/PEC -> blocco solo sull'indirizzo email esatto.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import os
import re
import shutil
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:
    import spam_filters
except ImportError:
    from . import spam_filters


EMAIL_BLACKLIST_FILENAME = "email_blacklist.json"

DEFAULT_BLACKLIST_SETTINGS: Dict[str, Any] = {
    "enabled": True,
    "auto_move_blacklisted_to_spam": True,
    "auto_move_ai_spam_to_spam": True,
    "auto_move_deterministic_spam_to_spam": True,
    "block_domain_for_corporate": True,
}

CONSUMER_AND_SHARED_DOMAINS = frozenset(
    set(spam_filters.CONSUMER_AND_PEC_DOMAINS)
    | {
        "proton.me",
        "protonmail.com",
        "gmx.com",
        "gmx.de",
        "gmx.net",
        "aol.com",
        "zoho.com",
        "yandex.com",
        "yandex.ru",
        "mail.com",
        "web.de",
        "tutanota.com",
        "tuta.io",
        "mail.ru",
        "qq.com",
        "163.com",
        "yahoo.co.uk",
        "yahoo.fr",
        "yahoo.de",
        "yahoo.es",
        "outlook.it",
        "infocert.it",
        "namirial.it",
        "cert.legalmail.it",
    }
)

_PEC_DOMAINS = frozenset(
    {
        "pec.it",
        "legalmail.it",
        "arubapec.it",
        "postecert.it",
        "telecompost.it",
        "sicurezzapostale.it",
        "pec.aruba.it",
        "cert.legalmail.it",
        "infocert.it",
        "namirial.it",
    }
)

_PROTECTED_INSTITUTIONAL_DOMAINS = frozenset(
    {
        "agenziaentrate.it",
        "agenziaentrateriscossione.gov.it",
        "inps.it",
        "inail.it",
        "poste.it",
        "intesasanpaolo.com",
        "unicredit.eu",
        "unicredit.it",
        "fineco.it",
        "finecobank.com",
        "bper.it",
        "mediolanum.it",
        "bancamediolanum.it",
        "ing.it",
        "paypal.it",
        "paypal.com",
        "stripe.com",
    }
)

_PROTECTED_DOMAIN_KEYWORDS_RE = re.compile(
    r"(?:^|\.)(?:gov\.it|pec\.|arubapec|legalmail|postecert|fatturapa|sdi\.)",
    re.IGNORECASE,
)

_PROTECTED_CONTENT_RE = re.compile(
    r"\b(?:fattura\s+elettronica|sistema\s+di\s+interscambio|codice\s+sdi|agenzia\s+delle\s+entrate|modello\s+f24)\b",
    re.IGNORECASE,
)

_DETERMINISTIC_SPAM_EXACT = frozenset(
    {
        "server-spam-flag",
        "server-spam-status",
        "server-spam-level",
        "cold_outreach_spam",
        "italian_cold_outreach_spam",
        "own_domain_cold_pitch",
    }
)

_DETERMINISTIC_SPAM_PREFIXES = (
    "blacklist:",
    "server-spam-score:",
    "spamhaus-dbl:",
    "postmark-spamcheck:",
    "suspicious-cold-tld:",
)


def _now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            shutil.copy2(path, Path(f"{path}.bak"))
        except OSError:
            pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def resolve_blacklist_path(path_or_user_root: Path | str) -> Path:
    p = Path(path_or_user_root)
    if p.suffix.lower() == ".json":
        return p
    if (p / "config").is_dir() or not p.name.lower().endswith(".json"):
        if p.name.lower() == "config":
            return p / EMAIL_BLACKLIST_FILENAME
        return p / "config" / EMAIL_BLACKLIST_FILENAME
    return p


def default_blacklist_data() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "settings": copy.deepcopy(DEFAULT_BLACKLIST_SETTINGS),
        "entries": [],
        "whitelist": [],
    }


def load_blacklist_data(path_or_user_root: Path | str) -> Dict[str, Any]:
    path = resolve_blacklist_path(path_or_user_root)
    data = default_blacklist_data()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("settings"), dict):
                    for k, v in raw["settings"].items():
                        if k in data["settings"] and v is not None:
                            data["settings"][k] = bool(v)
                if isinstance(raw.get("entries"), list):
                    data["entries"] = [e for e in raw["entries"] if isinstance(e, dict) and str(e.get("pattern") or "").strip()]
                if isinstance(raw.get("whitelist"), list):
                    data["whitelist"] = [w for w in raw["whitelist"] if isinstance(w, dict) and str(w.get("pattern") or "").strip()]
        except Exception:
            pass
    return data


def save_blacklist_data(path_or_user_root: Path | str, data: Dict[str, Any]) -> Path:
    path = resolve_blacklist_path(path_or_user_root)
    clean = default_blacklist_data()
    if isinstance(data, dict):
        if isinstance(data.get("settings"), dict):
            for k in clean["settings"]:
                if k in data["settings"] and data["settings"][k] is not None:
                    clean["settings"][k] = bool(data["settings"][k])
        if isinstance(data.get("entries"), list):
            clean["entries"] = [e for e in data["entries"] if isinstance(e, dict) and str(e.get("pattern") or "").strip()]
        if isinstance(data.get("whitelist"), list):
            clean["whitelist"] = [w for w in data["whitelist"] if isinstance(w, dict) and str(w.get("pattern") or "").strip()]
    _atomic_write_json(path, clean)
    return path


def extract_email_address(sender: str) -> str:
    _, addr = parseaddr(str(sender or ""))
    cand = (addr or str(sender or "")).strip().strip("<>").lower()
    if "@" in cand and " " not in cand:
        return cand
    m = re.search(r"([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})", str(sender or "").lower())
    return m.group(1) if m else ""


def normalize_pattern(raw: str) -> Tuple[str, str]:
    """Normalizza un pattern in (`@dominio`, 'domain') oppure (`user@dominio`, 'email')."""
    txt = str(raw or "").strip().lower()
    if not txt:
        return "", ""
    if txt.startswith("@"):
        dom = txt.lstrip("@").strip(".")
        if "." in dom and " " not in dom:
            return f"@{dom}", "domain"
        return "", ""
    if "@" in txt:
        em = extract_email_address(txt)
        if em:
            return em, "email"
        return "", ""
    # Dominio nudo senza @
    dom = txt.strip(".")
    if "." in dom and " " not in dom and "/" not in dom:
        return f"@{dom}", "domain"
    return "", ""


def compute_blacklist_pattern(
    sender: str,
    *,
    block_domain_for_corporate: bool = True,
    force_scope: Optional[str] = None,
) -> Tuple[str, str]:
    """Determina il pattern ottimale per un mittente rispettando la regola A1."""
    raw = str(sender or "").strip()
    if raw.startswith("@"):
        pat, sc = normalize_pattern(raw)
        return pat, sc

    em = extract_email_address(raw)
    if not em:
        return normalize_pattern(raw)

    dom = spam_filters.extract_sender_domain(em)
    reg = spam_filters.to_registrable_domain(dom) if dom else ""
    req_scope = str(force_scope or "").strip().lower()

    is_consumer_or_pec = (
        not dom
        or dom in CONSUMER_AND_SHARED_DOMAINS
        or reg in CONSUMER_AND_SHARED_DOMAINS
        or dom in _PEC_DOMAINS
        or reg in _PEC_DOMAINS
        or ".pec." in dom
        or dom.startswith("pec.")
    )

    if req_scope == "email" or not block_domain_for_corporate or is_consumer_or_pec:
        return em, "email"
    return f"@{reg or dom}", "domain"


def _pattern_matches_sender(pattern: str, sender_email: str, sender_domain: str) -> bool:
    pat = str(pattern or "").strip().lower()
    if not pat:
        return False
    if pat.startswith("@"):
        dom = pat.lstrip("@")
        return bool(sender_domain) and (sender_domain == dom or sender_domain.endswith("." + dom))
    if "@" in pat:
        return bool(sender_email) and sender_email == pat
    return bool(sender_email) and pat in sender_email


def is_whitelisted(sender: str, blacklist_data: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(blacklist_data, dict):
        return False
    wl = blacklist_data.get("whitelist") or []
    if not wl:
        return False
    em = extract_email_address(sender)
    dom = spam_filters.extract_sender_domain(em or sender)
    for item in wl:
        pat = str(item.get("pattern") or "").strip().lower() if isinstance(item, dict) else str(item or "").strip().lower()
        if pat and _pattern_matches_sender(pat, em, dom):
            return True
    return False


def _sender_in_rubrica_file(user_root: Path, sender_email: str) -> bool:
    if not sender_email:
        return False
    rub_path = Path(user_root) / "archivi" / "rubrica_contatti.json"
    if not rub_path.is_file():
        return False
    try:
        raw = json.loads(rub_path.read_text(encoding="utf-8"))
        contacts = raw.get("contatti") if isinstance(raw, dict) else raw
        if not isinstance(contacts, list):
            return False
        em_low = sender_email.lower()
        for c in contacts:
            if not isinstance(c, dict):
                continue
            for field in ("email", "pec", "email_secondaria"):
                val = str(c.get(field) or "").strip().lower()
                if val and val == em_low:
                    return True
            emails_list = c.get("emails")
            if isinstance(emails_list, list):
                if any(str(x or "").strip().lower() == em_low for x in emails_list):
                    return True
    except Exception:
        return False
    return False


def is_protected_sender(
    sender: str,
    *,
    in_rubrica: bool = False,
    subject: str = "",
    body: str = "",
    own_domains: Optional[Iterable[str]] = None,
    blacklist_data: Optional[Dict[str, Any]] = None,
    user_root: Optional[Path | str] = None,
) -> Optional[str]:
    """Scudo anti-falso-positivo: restituisce il motivo di protezione se il mittente NON va mai bloccato/spostato."""
    em = extract_email_address(sender)
    dom = spam_filters.extract_sender_domain(em or sender)
    reg = spam_filters.to_registrable_domain(dom) if dom else ""

    if in_rubrica:
        return "in_rubrica"
    if user_root and em and _sender_in_rubrica_file(Path(user_root), em):
        return "in_rubrica"

    if is_whitelisted(sender, blacklist_data):
        return "whitelisted"

    for od in own_domains or []:
        od_clean = str(od or "").strip().lower().lstrip("@")
        if od_clean and dom and (dom == od_clean or dom.endswith("." + od_clean)):
            return "own_domain"

    if dom:
        if dom in _PEC_DOMAINS or reg in _PEC_DOMAINS or ".pec." in dom or dom.startswith("pec."):
            return "pec_sender"
        if dom in _PROTECTED_INSTITUTIONAL_DOMAINS or reg in _PROTECTED_INSTITUTIONAL_DOMAINS:
            return "protected_institutional_domain"
        if _PROTECTED_DOMAIN_KEYWORDS_RE.search(dom):
            return "protected_institutional_domain"

    combined = f"{subject or ''}\n{body or ''}"
    if combined.strip() and _PROTECTED_CONTENT_RE.search(combined):
        return "protected_fiscal_content"

    return None


def match_blacklist(
    sender: str,
    blacklist_data: Optional[Dict[str, Any]],
    legacy_blacklist_senders: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Verifica se il mittente e' in blacklist (rispettando sempre la whitelist)."""
    em = extract_email_address(sender)
    dom = spam_filters.extract_sender_domain(em or sender)
    sender_low = str(sender or "").strip().lower()

    if is_whitelisted(sender, blacklist_data):
        return None

    if isinstance(blacklist_data, dict):
        settings = blacklist_data.get("settings") or {}
        if settings.get("enabled", True):
            for entry in blacklist_data.get("entries") or []:
                if not isinstance(entry, dict):
                    continue
                pat = str(entry.get("pattern") or "").strip().lower()
                if pat and _pattern_matches_sender(pat, em, dom):
                    return entry

    for blk in legacy_blacklist_senders or []:
        b = str(blk or "").strip().lower()
        if b and (b in sender_low or _pattern_matches_sender(b, em, dom)):
            return {"id": f"legacy:{b}", "pattern": b, "scope": "legacy", "source": "legacy"}

    return None


def _make_entry_id(pattern: str) -> str:
    digest = hashlib.sha1(pattern.encode("utf-8")).hexdigest()[:10]
    return f"blk_{digest}"


def add_blacklist_entry(
    path_or_user_root: Path | str,
    sender_or_pattern: str,
    *,
    source: str = "manual",
    reason: str = "",
    sample_sender: str = "",
    sample_subject: str = "",
    scope: Optional[str] = None,
    in_rubrica: bool = False,
    own_domains: Optional[Iterable[str]] = None,
    subject: str = "",
    body: str = "",
) -> Dict[str, Any]:
    data = load_blacklist_data(path_or_user_root)
    settings = data.get("settings") or DEFAULT_BLACKLIST_SETTINGS
    user_root = Path(path_or_user_root) if Path(path_or_user_root).suffix.lower() != ".json" else Path(path_or_user_root).parent.parent

    if source != "manual":
        prot = is_protected_sender(
            sender_or_pattern,
            in_rubrica=in_rubrica,
            subject=subject or sample_subject,
            body=body,
            own_domains=own_domains,
            blacklist_data=data,
            user_root=user_root,
        )
        if prot:
            return {"ok": False, "protected": True, "protection_reason": prot, "error": f"Mittente protetto ({prot})."}
    else:
        # Anche in manuale impedisce di bloccare i propri domini aziendali
        em_chk = extract_email_address(sender_or_pattern)
        dom_chk = spam_filters.extract_sender_domain(em_chk or sender_or_pattern)
        if not dom_chk and str(sender_or_pattern).strip().startswith("@"):
            dom_chk = str(sender_or_pattern).strip().lstrip("@").lower()
        for od in own_domains or []:
            od_clean = str(od or "").strip().lower().lstrip("@")
            if od_clean and dom_chk and (dom_chk == od_clean or dom_chk.endswith("." + od_clean)):
                return {"ok": False, "protected": True, "protection_reason": "own_domain", "error": "Impossibile bloccare il proprio dominio."}

    pat, resolved_scope = compute_blacklist_pattern(
        sender_or_pattern,
        block_domain_for_corporate=bool(settings.get("block_domain_for_corporate", True)),
        force_scope=scope,
    )
    if not pat:
        return {"ok": False, "error": "Indirizzo email o dominio non valido."}

    # Se l'utente blocca manualmente un pattern presente in whitelist, lo rimuove dalla whitelist
    if source == "manual":
        data["whitelist"] = [
            w for w in (data.get("whitelist") or [])
            if str(w.get("pattern") or "").strip().lower() != pat
        ]

    now = _now_iso()
    entries = list(data.get("entries") or [])
    for entry in entries:
        if str(entry.get("pattern") or "").strip().lower() == pat:
            entry["last_seen_at"] = now
            entry["blocked_count"] = int(entry.get("blocked_count") or 0) + 1
            if reason and not entry.get("reason"):
                entry["reason"] = str(reason).strip()[:240]
            if sample_subject and not entry.get("sample_subject"):
                entry["sample_subject"] = str(sample_subject).strip()[:200]
            data["entries"] = entries
            save_blacklist_data(path_or_user_root, data)
            return {"ok": True, "updated": True, "entry": entry, "pattern": pat, "scope": entry.get("scope") or resolved_scope}

    new_entry = {
        "id": _make_entry_id(pat),
        "pattern": pat,
        "scope": resolved_scope,
        "source": str(source or "manual").strip().lower(),
        "reason": str(reason or "").strip()[:240],
        "sample_sender": str(sample_sender or sender_or_pattern or "").strip()[:180],
        "sample_subject": str(sample_subject or "").strip()[:200],
        "added_at": now,
        "last_seen_at": now,
        "blocked_count": 1,
    }
    entries.insert(0, new_entry)
    data["entries"] = entries
    save_blacklist_data(path_or_user_root, data)
    return {"ok": True, "updated": False, "entry": new_entry, "pattern": pat, "scope": resolved_scope}


def record_blacklist_hit(path_or_user_root: Path | str, pattern: str) -> bool:
    pat_low = str(pattern or "").strip().lower()
    if not pat_low:
        return False
    data = load_blacklist_data(path_or_user_root)
    changed = False
    now = _now_iso()
    for entry in data.get("entries") or []:
        if str(entry.get("pattern") or "").strip().lower() == pat_low:
            entry["blocked_count"] = int(entry.get("blocked_count") or 0) + 1
            entry["last_seen_at"] = now
            changed = True
            break
    if changed:
        save_blacklist_data(path_or_user_root, data)
    return changed


def remove_blacklist_entry(
    path_or_user_root: Path | str,
    id_or_pattern: str,
    *,
    also_whitelist: bool = False,
    whitelist_note: str = "",
) -> Dict[str, Any]:
    key = str(id_or_pattern or "").strip().lower()
    if not key:
        return {"ok": False, "error": "Identificativo o pattern mancante."}
    data = load_blacklist_data(path_or_user_root)
    removed_entry = None
    kept: List[Dict[str, Any]] = []
    for entry in data.get("entries") or []:
        eid = str(entry.get("id") or "").strip().lower()
        epat = str(entry.get("pattern") or "").strip().lower()
        if removed_entry is None and (eid == key or epat == key):
            removed_entry = entry
            continue
        kept.append(entry)
    if removed_entry is None:
        return {"ok": False, "error": "Voce non trovata in blacklist."}
    data["entries"] = kept
    wl_added = False
    if also_whitelist:
        pat = str(removed_entry.get("pattern") or "").strip().lower()
        if pat and not any(str(w.get("pattern") or "").strip().lower() == pat for w in (data.get("whitelist") or [])):
            data["whitelist"].insert(
                0,
                {
                    "pattern": pat,
                    "note": str(whitelist_note or "Sbloccato dall'utente").strip()[:180],
                    "added_at": _now_iso(),
                },
            )
            wl_added = True
    save_blacklist_data(path_or_user_root, data)
    return {"ok": True, "removed": removed_entry, "whitelisted": wl_added}


def add_whitelist_entry(path_or_user_root: Path | str, raw_pattern: str, note: str = "") -> Dict[str, Any]:
    pat, _ = normalize_pattern(raw_pattern)
    if not pat:
        return {"ok": False, "error": "Indirizzo email o dominio non valido."}
    data = load_blacklist_data(path_or_user_root)
    # Rimuove eventuali voci conflittuali dalla blacklist
    data["entries"] = [
        e for e in (data.get("entries") or [])
        if str(e.get("pattern") or "").strip().lower() != pat
    ]
    wl = list(data.get("whitelist") or [])
    for item in wl:
        if str(item.get("pattern") or "").strip().lower() == pat:
            if note:
                item["note"] = str(note).strip()[:180]
            data["whitelist"] = wl
            save_blacklist_data(path_or_user_root, data)
            return {"ok": True, "updated": True, "pattern": pat}
    wl.insert(0, {"pattern": pat, "note": str(note or "").strip()[:180], "added_at": _now_iso()})
    data["whitelist"] = wl
    save_blacklist_data(path_or_user_root, data)
    return {"ok": True, "updated": False, "pattern": pat}


def remove_whitelist_entry(path_or_user_root: Path | str, raw_pattern: str) -> Dict[str, Any]:
    key = str(raw_pattern or "").strip().lower()
    data = load_blacklist_data(path_or_user_root)
    before = len(data.get("whitelist") or [])
    data["whitelist"] = [
        w for w in (data.get("whitelist") or [])
        if str(w.get("pattern") or "").strip().lower() != key
    ]
    if len(data["whitelist"]) == before:
        return {"ok": False, "error": "Voce non trovata in whitelist."}
    save_blacklist_data(path_or_user_root, data)
    return {"ok": True, "removed": key}


def save_blacklist_settings(path_or_user_root: Path | str, patch: Dict[str, Any]) -> Dict[str, Any]:
    data = load_blacklist_data(path_or_user_root)
    settings = dict(data.get("settings") or DEFAULT_BLACKLIST_SETTINGS)
    for k in DEFAULT_BLACKLIST_SETTINGS:
        if k in (patch or {}) and patch[k] is not None:
            settings[k] = bool(patch[k])
    data["settings"] = settings
    save_blacklist_data(path_or_user_root, data)
    return {"ok": True, "settings": settings}


def is_deterministic_spam_reason(reasons: Iterable[str]) -> bool:
    """Restituisce True solo per motivi di spam reale (MAI per noreply/list-unsubscribe/transazionali)."""
    for raw_r in reasons or []:
        r = str(raw_r or "").strip().lower()
        if not r:
            continue
        if r in _DETERMINISTIC_SPAM_EXACT:
            return True
        if any(r.startswith(pref) for pref in _DETERMINISTIC_SPAM_PREFIXES):
            return True
    return False
