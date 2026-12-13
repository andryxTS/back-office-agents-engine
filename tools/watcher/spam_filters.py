"""Filtri anti-spam online zero-account / zero-API-key per il Watcher Email.

Ordine a costo crescente (tutti fail-open con timeout max 5s):
1. Spamhaus DBL (DNS lookup gratuito su <domain>.dbl.spamhaus.org)
2. RDAP Domain Age (https://rdap.org/domain/<domain>, cache in-memory per dominio)
3. Postmark Spamcheck API (https://spamcheck.postmarkapp.com/filter, motore SpamAssassin)

Interfaccia pluggabile: ogni filtro restituisce
``(is_spam: bool, reason: Optional[str], meta: Dict[str, Any])``.
Disattivabile nei test via env ``BACKOFFICE_DISABLE_ONLINE_SPAMCHECK=1`` oppure in
config via ``email.online_spam_filters.enabled = false``.
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

POSTMARK_SPAMCHECK_URL = "https://spamcheck.postmarkapp.com/filter"
RDAP_DOMAIN_URL = "https://rdap.org/domain/{domain}"
SPAMHAUS_DBL_SUFFIX = "dbl.spamhaus.org"

_RDAP_CACHE_TTL_SEC = 6 * 3600
_RDAP_CACHE_LOCK = threading.Lock()
_RDAP_AGE_CACHE: Dict[str, Tuple[float, Optional[int]]] = {}

_EMAIL_DOMAIN_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")

# Provider consumer / PEC / test da escludere dai check di eta' dominio RDAP
CONSUMER_AND_PEC_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "hotmail.it",
        "live.com",
        "live.it",
        "msn.com",
        "yahoo.com",
        "yahoo.it",
        "icloud.com",
        "me.com",
        "mac.com",
        "libero.it",
        "virgilio.it",
        "tiscali.it",
        "tin.it",
        "alice.it",
        "fastwebnet.it",
        "tim.it",
        "pec.it",
        "legalmail.it",
        "arubapec.it",
        "postecert.it",
        "telecompost.it",
        "sicurezzapostale.it",
        "pec.aruba.it",
        "aruba.it",
        "example.com",
        "example.org",
        "example.net",
    }
)

_SECOND_LEVEL_PREFIXES = frozenset({"co", "com", "org", "net", "edu", "gov", "ac"})


def extract_sender_domain(sender: str) -> str:
    """Estrae il dominio lowercase dal campo mittente (es. 'Nome <a@b.it>' -> 'b.it')."""
    _, addr = parseaddr(str(sender or ""))
    candidate = addr or str(sender or "").strip()
    if "@" not in candidate:
        return ""
    domain = candidate.rsplit("@", 1)[1].strip().strip(">").lower()
    if not domain or not _EMAIL_DOMAIN_RE.match(domain):
        return ""
    return domain


def to_registrable_domain(domain: str) -> str:
    """Riduce eventuali sottodomini al dominio registrabile base per query RDAP/DBL."""
    parts = [p for p in str(domain or "").lower().strip(".").split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    if len(parts) >= 3 and parts[-2] in _SECOND_LEVEL_PREFIXES and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _resolve_ipv4_with_timeout(hostname: str, timeout: float = 3.0) -> Tuple[list[str], Optional[str]]:
    """Risolve record A senza modificare il timeout globale dei socket."""
    result: Dict[str, Any] = {"ips": [], "err": None}

    def _worker() -> None:
        try:
            _, _, ips = socket.gethostbyname_ex(hostname)
            result["ips"] = ips
        except socket.gaierror as exc:
            result["err"] = f"gaierror:{exc.errno}"
        except Exception as exc:
            result["err"] = str(exc)

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    th.join(max(0.2, float(timeout)))
    if th.is_alive():
        return [], "timeout"
    return list(result["ips"]), result["err"]


def check_spamhaus_dbl(domain: str, timeout: float = 3.0) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    """Verifica se il dominio e' listato su Spamhaus DBL (127.0.1.*).

    Ignora le risposte 127.255.* (rate-limit / query error dei resolver pubblici) e
    fallisce sempre aperto (fail-open) in caso di timeout o assenza di connettivita'.
    """
    registrable = to_registrable_domain(domain)
    if not registrable or "." not in registrable or registrable in CONSUMER_AND_PEC_DOMAINS:
        return False, None, {"skipped": True, "domain": registrable}

    query_host = f"{registrable}.{SPAMHAUS_DBL_SUFFIX}"
    ips, err = _resolve_ipv4_with_timeout(query_host, timeout=timeout)
    for ip in ips:
        if ip.startswith("127.0.1."):
            return True, f"spamhaus-dbl:{ip}", {"domain": registrable, "ip": ip}
        if ip.startswith("127.255."):
            return False, None, {"domain": registrable, "rate_limited": ip}
    return False, None, {"domain": registrable, "err": err}


def _parse_iso_utc(date_str: str) -> Optional[datetime]:
    val = str(date_str or "").strip()
    if not val:
        return None
    try:
        if val.endswith("Z"):
            val = val[:-1] + "+00:00"
        dt = datetime.fromisoformat(val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _extract_rdap_age_days(payload: Dict[str, Any]) -> Optional[int]:
    events = payload.get("events") or []
    reg_dt: Optional[datetime] = None
    for ev in events:
        if not isinstance(ev, dict):
            continue
        action = str(ev.get("eventAction") or "").strip().lower()
        if action in ("registration", "created"):
            dt = _parse_iso_utc(str(ev.get("eventDate") or ""))
            if dt is not None:
                reg_dt = dt
                break
    if reg_dt is None:
        return None
    delta = datetime.now(timezone.utc) - reg_dt
    return max(0, int(delta.days))


def check_rdap_domain_age(
    domain: str,
    min_age_days: int = 45,
    timeout: float = 5.0,
) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    """Controlla l'eta' di registrazione del dominio mittente tramite RDAP pubblico."""
    registrable = to_registrable_domain(domain)
    if not registrable or "." not in registrable or registrable in CONSUMER_AND_PEC_DOMAINS:
        return False, None, {"skipped": True, "domain": registrable}

    now_ts = time.time()
    with _RDAP_CACHE_LOCK:
        cached = _RDAP_AGE_CACHE.get(registrable)
        if cached and (now_ts - cached[0]) < _RDAP_CACHE_TTL_SEC:
            age_days = cached[1]
            if age_days is not None and age_days < int(min_age_days):
                return (
                    True,
                    f"rdap-young-domain:{age_days}d<{int(min_age_days)}d",
                    {"domain": registrable, "age_days": age_days, "cached": True},
                )
            return False, None, {"domain": registrable, "age_days": age_days, "cached": True}

    url = RDAP_DOMAIN_URL.format(domain=registrable)
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/rdap+json, application/json",
            "User-Agent": "BackOfficeWatcher/1.0",
        },
        method="GET",
    )
    age_days: Optional[int] = None
    try:
        with urllib.request.urlopen(req, timeout=min(5.0, max(1.0, float(timeout)))) as resp:
            raw = resp.read(262144).decode("utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, dict):
            age_days = _extract_rdap_age_days(data)
    except Exception as exc:
        return False, None, {"domain": registrable, "error": str(exc)}

    with _RDAP_CACHE_LOCK:
        _RDAP_AGE_CACHE[registrable] = (now_ts, age_days)

    if age_days is not None and age_days < int(min_age_days):
        return (
            True,
            f"rdap-young-domain:{age_days}d<{int(min_age_days)}d",
            {"domain": registrable, "age_days": age_days},
        )
    return False, None, {"domain": registrable, "age_days": age_days}


def _build_rfc822_for_spamcheck(signal: Any) -> str:
    """Costruisce o legge il messaggio RFC822 da inviare a Postmark Spamcheck."""
    source_path = str(getattr(signal, "source_path", "") or "").strip()
    if source_path:
        p = Path(source_path)
        if p.is_file() and p.suffix.lower() == ".eml":
            try:
                raw_bytes = p.read_bytes()[:200_000]
                text = raw_bytes.decode("utf-8", errors="replace")
                if text.strip():
                    return text
            except Exception:
                pass

    lines: list[str] = []
    headers = getattr(signal, "headers", None) or {}
    seen_lower = set()
    if isinstance(headers, dict):
        for k, v in headers.items():
            kl = str(k).strip().lower()
            if not kl or kl in ("", "received-spf"):
                continue
            val = str(v or "").replace("\r", " ").replace("\n", " ").strip()
            if val:
                lines.append(f"{k}: {val}")
                seen_lower.add(kl)

    sender = str(getattr(signal, "sender", "") or "").strip()
    subject = str(getattr(signal, "subject", "") or getattr(signal, "title", "") or "").strip()
    if "from" not in seen_lower and sender:
        lines.append(f"From: {sender}")
    if "subject" not in seen_lower and subject:
        lines.append(f"Subject: {subject}")
    if "to" not in seen_lower:
        account = str(getattr(signal, "account", "") or "").strip()
        if "@" in account:
            lines.append(f"To: {account}")
    if "content-type" not in seen_lower:
        lines.append("Content-Type: text/plain; charset=utf-8")

    body = str(getattr(signal, "body_snippet", "") or "").strip()
    return "\r\n".join(lines) + "\r\n\r\n" + body


def check_postmark_spamcheck(
    signal: Any,
    threshold: float = 4.5,
    timeout: float = 5.0,
) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    """Valuta l'email tramite Postmark Spamcheck API (SpamAssassin JSON gratuito)."""
    raw_email = _build_rfc822_for_spamcheck(signal)
    if not raw_email.strip():
        return False, None, {"skipped": True}

    payload = json.dumps({"email": raw_email, "options": "short"}).encode("utf-8")
    req = urllib.request.Request(
        POSTMARK_SPAMCHECK_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "BackOfficeWatcher/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=min(5.0, max(1.0, float(timeout)))) as resp:
            body = resp.read(65536).decode("utf-8", errors="replace")
        data = json.loads(body)
        if not isinstance(data, dict) or not data.get("success"):
            return False, None, {"error": "postmark-unsuccessful", "response": data}
        score = float(data.get("score"))
    except Exception as exc:
        return False, None, {"error": str(exc)}

    if score >= float(threshold):
        return (
            True,
            f"postmark-spamcheck:{score:.1f}>={float(threshold):.1f}",
            {"score": score, "threshold": float(threshold)},
        )
    return False, None, {"score": score, "threshold": float(threshold)}


def evaluate_online_spam_filters(
    signal: Any,
    email_cfg: Dict[str, Any],
) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    """Esegue la cascata online zero-account per filtrare spam prima della coda AI.

    Ordine: Spamhaus DBL -> RDAP Domain Age -> Postmark Spamcheck API.
    """
    env_flag = os.environ.get("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK", "").strip().lower()
    if env_flag in ("1", "true", "yes", "on"):
        return False, None, {"disabled_by_env": True}

    online_cfg = (email_cfg or {}).get("online_spam_filters") or {}
    if not isinstance(online_cfg, dict) or not online_cfg.get("enabled", True):
        return False, None, {"disabled": True}

    if bool(getattr(signal, "in_rubrica", False)):
        return False, None, {"skipped_rubrica": True}

    timeout = min(5.0, max(1.0, float(online_cfg.get("timeout_seconds", 5.0))))
    domain = extract_sender_domain(str(getattr(signal, "sender", "") or ""))
    meta: Dict[str, Any] = {"domain": domain}

    if domain and online_cfg.get("spamhaus_dbl_enabled", True):
        is_spam, reason, dbl_meta = check_spamhaus_dbl(domain, timeout=min(3.0, timeout))
        meta["spamhaus_dbl"] = dbl_meta
        if is_spam:
            return True, reason, meta

    if domain and online_cfg.get("rdap_domain_age_enabled", True):
        min_days = int(online_cfg.get("rdap_min_age_days", 45))
        is_spam, reason, rdap_meta = check_rdap_domain_age(domain, min_age_days=min_days, timeout=timeout)
        meta["rdap_domain_age"] = rdap_meta
        if is_spam:
            return True, reason, meta

    if online_cfg.get("postmark_spamcheck_enabled", True):
        threshold = float(online_cfg.get("postmark_score_threshold", 4.5))
        is_spam, reason, pm_meta = check_postmark_spamcheck(signal, threshold=threshold, timeout=timeout)
        meta["postmark_spamcheck"] = pm_meta
        if is_spam:
            return True, reason, meta

    return False, None, meta
