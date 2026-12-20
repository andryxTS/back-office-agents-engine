#!/usr/bin/env python3
"""Risoluzione deterministica dei contatti preferiti attivi da `<USER_ROOT>/memory/knowledge.json`.

Condiviso tra `tools/whatsapp_tool.py` e `tools/telegram_web_tool.py`.
Letture rapide (< 1 ms), match ESATTO (nessun substring match per evitare falsi positivi),
troncamento delle clausole negative ("non usare/chiedere/...") e ordinamento per priorità.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import workspace_paths

_NEGATIVE_CLAUSE_RE = re.compile(
    r"\b(?:"
    r"non\s+(?:usare|chiedere|inviare|scrivere|mandare|utilizzare|contattare)"
    r"|invece\s+di"
    r"|anzich[eé]"
    r"|piuttosto\s+che"
    r"|escludi|escludere"
    r"|evita|evitare"
    r"|ignora|ignorare"
    r"|altro\s+numero|vecchio\s+numero"
    r"|altro\s+contatto|vecchio\s+contatto"
    r"|altra\s+chat|vecchia\s+chat"
    r"|non\s+quello"
    r"|non\s+l['’]altro"
    r")\b",
    re.IGNORECASE,
)

_WA_JID_RE = re.compile(r"\b(\d{5,}@(?:lid|c\.us|g\.us))\b", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{2}[-/]\d{2}[-/]\d{4})\b")
_PHONE_CAND_RE = re.compile(r"(?:\+|00)?\d[\d\s.\-()]{6,22}\d")

_TG_ID_RE = re.compile(
    r"(?i)(?:chat[-_\s]?id|peer[-_\s]?id|id\s*(?:chat|telegram|peer)?)\s*[:=#]?\s*(-?\d{5,15})\b"
)
_TG_USERNAME_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
_WA_JID_SUFFIXES = ("@lid", "@c.us", "@g.us")
_GENERIC_DOMAINS = frozenset({"", "general", "generale", "contatti", "contacts"})
_MESSAGING_DOMAINS = frozenset({"messaggistica", "messaging"})
_VALID_KINDS = frozenset({"preference", "alias", "fact"})


def norm_contact_key(text: Optional[str]) -> str:
    """Normalizza un nome/alias (NFKD senza accenti, punteggiatura -> spazi, lowercase)."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    no_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", " ", no_marks.lower()).strip()
    return cleaned


def _strip_negative_clauses(text: str) -> str:
    m = _NEGATIVE_CLAUSE_RE.search(text or "")
    return (text or "")[: m.start()].strip() if m else (text or "")


def _normalize_phone_digits(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = str(raw).strip()
    digits = re.sub(r"\D+", "", s)
    if s.startswith("00") and not s.startswith("+") and digits.startswith("00"):
        digits = digits[2:]
    if 8 <= len(digits) <= 15:
        return digits
    return None


def extract_whatsapp_target_from_text(text: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Estrae `(chat_id, phone)` dal solo prefisso positivo di `text`."""
    pos = _strip_negative_clauses(str(text or ""))
    if not pos:
        return None, None

    chat_id: Optional[str] = None
    jid_match = _WA_JID_RE.search(pos)
    if jid_match:
        chat_id = jid_match.group(1)
        pos_no_jid = pos[: jid_match.start()] + (" " * (jid_match.end() - jid_match.start())) + pos[jid_match.end() :]
    else:
        pos_no_jid = pos

    pos_no_dates = _DATE_RE.sub(lambda m: " " * len(m.group(0)), pos_no_jid)
    phone: Optional[str] = None
    for cand in _PHONE_CAND_RE.finditer(pos_no_dates):
        norm = _normalize_phone_digits(cand.group(0))
        if norm:
            phone = norm
            break
    return chat_id, phone


def extract_telegram_target_from_text(text: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Estrae `(chat_id, username)` dal solo prefisso positivo di `text`."""
    pos = _strip_negative_clauses(str(text or ""))
    if not pos:
        return None, None

    chat_id: Optional[str] = None
    id_match = _TG_ID_RE.search(pos)
    if id_match:
        chat_id = id_match.group(1)
        pos_no_id = pos[: id_match.start()] + (" " * (id_match.end() - id_match.start())) + pos[id_match.end() :]
    else:
        pos_no_id = pos

    username: Optional[str] = None
    for um in _TG_USERNAME_RE.finditer(pos_no_id):
        uname = um.group(1)
        if uname.lower() in ("lid", "c", "g"):
            continue
        username = uname
        break
    return chat_id, username


def _load_knowledge_items(user_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    try:
        root = Path(user_root) if user_root is not None else workspace_paths.get_user_root()
        kpath = root / "memory" / "knowledge.json"
        if not kpath.is_file():
            return []
        raw = json.loads(kpath.read_text(encoding="utf-8", errors="replace"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return [it for it in raw["items"] if isinstance(it, dict)]
    except Exception:
        return []
    return []


def _extract_structured_tg_chat_id(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s or "@" in s:
        return None
    if re.fullmatch(r"-?\d{5,15}", s):
        return s
    return None


def resolve_preferred_contact(
    chat_query: Optional[str],
    *,
    channel: str,
    user_root: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Risolve una preferenza attiva in `<USER_ROOT>/memory/knowledge.json` con match esatto."""
    if not chat_query:
        return None
    chan = str(channel or "").strip().lower()
    raw_query = str(chat_query).strip()
    if chan == "telegram" and raw_query.startswith("@"):
        raw_query = raw_query[1:]
    q_key = norm_contact_key(raw_query)
    if not q_key:
        return None

    items = _load_knowledge_items(user_root=user_root)
    if not items:
        return None

    matches: List[Tuple[Tuple[int, int, int, str], Dict[str, Any]]] = []
    for it in items:
        status = str(it.get("status") or "active").strip().lower()
        if status != "active":
            continue
        kind = str(it.get("kind") or "").strip().lower()
        if kind not in _VALID_KINDS:
            continue
        confidence = str(it.get("confidence") or "").strip().lower()
        source = str(it.get("source") or "").strip().lower()
        if confidence not in ("pinned", "confirmed") and source != "explicit":
            continue

        entity_raw = str(it.get("entity") or "").strip()
        keys = set()
        if entity_raw:
            ek = norm_contact_key(entity_raw)
            if ek:
                keys.add(ek)
        aliases = it.get("aliases")
        if isinstance(aliases, list):
            for a in aliases:
                if isinstance(a, str):
                    ak = norm_contact_key(a)
                    if ak:
                        keys.add(ak)
        if q_key not in keys:
            continue

        domain = str(it.get("domain") or "").strip().lower()
        val_parts = [str(it.get("value") or "")]
        if isinstance(it.get("notes"), str) and it["notes"].strip():
            val_parts.append(it["notes"].strip())
        val_text = " ".join(p for p in val_parts if p).strip()
        val_low = val_text.lower()

        if chan == "whatsapp":
            if domain in ("telegram", "telegram_web"):
                continue
            struct_cid = str(it.get("chat_id") or "").strip() or None
            if struct_cid and not _WA_JID_RE.fullmatch(struct_cid):
                struct_cid = None
            struct_phone = _normalize_phone_digits(it.get("phone"))
            relevant = (
                domain in ("whatsapp", *_MESSAGING_DOMAINS)
                or (
                    domain in _GENERIC_DOMAINS
                    and (
                        "whatsapp" in val_low
                        or any(sfx in val_low for sfx in _WA_JID_SUFFIXES)
                        or bool(struct_cid)
                    )
                )
            )
            if not relevant:
                continue
            text_cid, text_phone = extract_whatsapp_target_from_text(val_text)
            chat_id = struct_cid or text_cid
            phone = struct_phone or text_phone
            if not chat_id and not phone:
                continue
            entry: Dict[str, Any] = {
                "knowledge_id": it.get("id"),
                "entity": entity_raw,
                "chat_id": chat_id,
                "phone": phone,
                "domain": domain,
                "kind": kind,
                "source": source,
                "confidence": confidence,
            }
        elif chan == "telegram":
            if domain == "whatsapp":
                continue
            if any(sfx in val_low for sfx in _WA_JID_SUFFIXES) and domain not in ("telegram", "telegram_web") and "telegram" not in val_low:
                continue
            struct_cid = _extract_structured_tg_chat_id(it.get("chat_id")) or _extract_structured_tg_chat_id(
                it.get("peer_id")
            )
            raw_uname = str(it.get("username") or "").strip().lstrip("@") or None
            if raw_uname and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", raw_uname):
                raw_uname = None
            relevant = (
                domain in ("telegram", "telegram_web", *_MESSAGING_DOMAINS)
                or (
                    domain in _GENERIC_DOMAINS
                    and (
                        "telegram" in val_low
                        or "peer_id" in val_low
                        or "peerid" in val_low
                        or bool(struct_cid)
                        or bool(raw_uname)
                    )
                )
            )
            if not relevant:
                continue
            text_cid, text_uname = extract_telegram_target_from_text(val_text)
            chat_id = struct_cid or text_cid
            username = raw_uname or text_uname
            if not chat_id and not username:
                continue
            entry = {
                "knowledge_id": it.get("id"),
                "entity": entity_raw,
                "chat_id": chat_id,
                "username": username,
                "domain": domain,
                "kind": kind,
                "source": source,
                "confidence": confidence,
            }
        else:
            return None

        domain_exact = 1 if (
            (chan == "whatsapp" and domain == "whatsapp")
            or (chan == "telegram" and domain in ("telegram", "telegram_web"))
        ) else 0
        priority = (
            1 if (source == "explicit" or confidence == "pinned") else 0,
            domain_exact,
            1 if kind == "preference" else 0,
            str(it.get("updated_at") or ""),
        )
        matches.append((priority, entry))

    if not matches:
        return None
    matches.sort(key=lambda pair: pair[0], reverse=True)
    return matches[0][1]
