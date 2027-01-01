#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/mailing_list_manager.py
-----------------------------
Motore deterministico (0 token a riposo) per la disiscrizione proattiva dalle
mailing list nella Back-Office Suite:
- Configurazione utente: <USER_ROOT>/config/mailing_list_config.json (attiva di default)
- Database persistente:  <USER_ROOT>/data/mailing_lists.sqlite (SQLite WAL)
- Rilevamento 0-token da header RFC (List-Unsubscribe, List-Unsubscribe-Post, List-ID,
  Delivered-To, X-Original-To, X-Forwarded-To, Received) + footer HTML/plain
- Protezione anti-phishing (SPF/DKIM/DMARC, Spamhaus DBL, RDAP, SSRF/URL shortener/IP)
- Auto-whitelist transazionali (Rubrica, PEC, banche, OTP, FatturaPA/SDI, ordini)
- Cascata di disiscrizione a 3 livelli:
    Tier 1: RFC 8058 One-Click POST (0 token, 0 browser)
    Tier 2: mailto: allineato al dominio mittente
    Tier 3: Browser isolato incognito su ChromeBackOffice :9223 (Zero Pop-up)
            + supporto email principale e email alternative inoltranti associate
- Finestra di grazia sui 3 tentativi + lista "Irriducibili / Ignorate" (+ opz. move Spam/Trash)
- Scansione retroattiva ultimi 30 giorni (read-only IMAP)
- Bozza opzionale diffida GDPR Art. 21 (disattiva di default, Safe Draft .eml X-Unsent: 1)
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import email
import email.policy
import email.utils
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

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
ENGINE_ROOT = TOOLS_DIR.parent
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(TOOLS_DIR), str(WATCHER_DIR), str(ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

logger = logging.getLogger(__name__)
_NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_SUBPROCESS_KWARGS: Dict[str, Any] = {"creationflags": _NO_WINDOW_FLAGS} if _NO_WINDOW_FLAGS else {}

import workspace_paths  # noqa: E402
import spam_filters  # noqa: E402

try:
    import email_tool  # noqa: E402
except ImportError:
    email_tool = None


DEFAULT_CONFIG: Dict[str, Any] = {
    "schema_version": "1.0",
    "enabled": True,
    "notify_on_telegram": False,
    "daily_digest_time": "18:00",
    "grace_period_days": 4,
    "max_attempts": 3,
    "persistent_action": "ignore",  # "ignore" | "move_spam" | "move_trash"
    "cleanup_old_emails_default": False,
    "gdpr_notice_enabled": False,
    "allow_mailto_unsubscribe": True,
    "use_browser_fallback": True,
    "whitelist": [],
    "alternative_emails": [],
    "ignored_alternative_emails": [],
}

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_AUTH_FAIL_RE = re.compile(r"\b(?:spf|dkim|dmarc)\s*=\s*fail\b", re.IGNORECASE)
_SPAM_SCORE_RE = re.compile(r"\b(?:score|hits)\s*=\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_SPAM_STARS_RE = re.compile(r"\*{5,}")

_PEC_DOMAINS = frozenset({
    "pec.it", "legalmail.it", "arubapec.it", "postecert.it",
    "telecompost.it", "sicurezzapostale.it", "pec.aruba.it",
    "cert.legalmail.it", "infocert.it", "namirial.it",
})

_PROTECTED_ACCOUNT_SECURITY_SENDER_RE = re.compile(
    r"^(?:"
    r"no[-_.]?reply[-_.]?(?:accounts?|security|auth|billing)@"
    r"|account[-_.]?security(?:[-_.]?no[-_.]?reply)?@"
    r"|security[-_.]?(?:alerts?|noreply|no[-_.]?reply)@"
    r"|accounts?[-_.]?(?:noreply|no[-_.]?reply|alert|alerts|update|notify)@"
    r"|(?:billing|invoices?|fatturazione|amministrazione|auth|verify)(?:[-_.]?no[-_.]?reply)?@"
    r"|no[-_.]?reply@(?:accounts?|accountprotection|security|auth|id|login|billing)\."
    r")",
    re.IGNORECASE,
)

_HARD_SECURITY_TRANSACTIONAL_RE = re.compile(
    r"(?:"
    r"\b(?:otp|one[- ]time\s+pass(?:word|code)?|codice\s+di\s+(?:verifica|sicurezza|accesso)|"
    r"verification\s+code|security\s+code|2fa|autenticazione\s+a\s+due\s+fattori)\b|"
    r"\b(?:fattura\s+elettronica|fatturapa|sistema\s+di\s+interscambio|notifica\s+sdi|"
    r"estratto\s+conto|disposizione\s+di\s+bonifico|bonifico\s+eseguito|carta\s+di\s+credito|"
    r"reset\s+(?:della\s+)?password|reimposta\s+password|recupero\s+password)\b|"
    r"\b(?:dati\s+dell['’]?account|condiviso\s+.*?\bdati\b|shared\s+.*?\baccount\s+data\b|"
    r"accesso\s+al\s+tuo\s+account|nuovo\s+accesso|nuovo\s+dispositivo|new\s+device|"
    r"avviso\s+di\s+sicurezza|allerta\s+di\s+sicurezza|security\s+alert|critical\s+security|"
    r"new\s+sign[- ]?in|new\s+login|unusual\s+(?:activity|sign[- ]?in)|"
    r"third[- ]?party\s+access|access\s+to\s+your\s+account|autorizzazione\s+(?:app|accesso)|"
    r"conferma\s+(?:il\s+tuo\s+)?indirizzo\s+email|verify\s+your\s+(?:email|account)|"
    r"confirm\s+your\s+(?:email|account)|sospensione\s+(?:dell['’]?)?account|account\s+suspended)\b"
    r")",
    re.IGNORECASE,
)

_SOFT_TRANSACTIONAL_RE = re.compile(
    r"(?:"
    r"\b(?:conferma\s+(?:d['’]?ordine|prenotazione)|ricevuta\s+di\s+pagamento|ordine\s+n\.?|"
    r"spedizione\s+in\s+consegna|tracking\s+spedizione|documento\s+di\s+trasporto|\bddt\b)"
    r")",
    re.IGNORECASE,
)

_PROTECTED_TRANSACTIONAL_RE = _HARD_SECURITY_TRANSACTIONAL_RE

_DKIM_DOMAIN_RE = re.compile(r"\bd=([a-z0-9.-]+)", re.IGNORECASE)
_SPF_FAIL_ONLY_RE = re.compile(r"\bspf\s*=\s*fail\b", re.IGNORECASE)
_DKIM_PASS_RE = re.compile(r"\bdkim\s*=\s*pass\b", re.IGNORECASE)
_DMARC_FAIL_RE = re.compile(r"\bdmarc\s*=\s*fail\b", re.IGNORECASE)
_DKIM_FAIL_RE = re.compile(r"\bdkim\s*=\s*fail\b", re.IGNORECASE)
_RECEIVED_SPF_FAIL_RE = re.compile(r"^\s*fail\b|\bspf\s*=\s*fail\b", re.IGNORECASE)

_MARKETING_OVERRIDE_RE = re.compile(
    r"\b(newsletter|promozion[ei]|offerta\s+speciale|sconto|coupon|black\s+friday|"
    r"saldi|webinar|scopri\s+le\s+novit[àa]|unsubscribe|disiscriviti)\b",
    re.IGNORECASE,
)

_ESP_BULK_HEADERS = frozenset({
    "feedback-id", "x-campaign", "x-campaign-id", "x-campaignid",
    "x-mc-user", "x-mailchimp-id", "x-mailgun-sid", "x-sg-eid",
    "x-sendgrid-id", "x-hubspot-mid", "x-sib-id", "x-brevo-id",
    "x-instantly-id", "x-smartlead-id", "x-lemlist-id", "x-ses-outgoing",
})

_REPUTABLE_ESP_DOMAINS = frozenset({
    "list-manage.com", "mailchimp.com", "sendgrid.net", "brevo.com",
    "sibmail.com", "sendinblue.com", "hubspot.com", "hubspotemail.net",
    "mailgun.org", "mailgun.net", "activehosted.com", "klaviyo.com",
    "mailup.com", "musvc2.net", "magnews.net", "substack.com",
    "constantcontact.com", "amazonses.com", "salesforce.com",
    "exacttarget.com", "campaign-archive.com", "createsend.com",
    "mailerlite.com", "getresponse.com", "klclick.com", "klclick1.com",
    "awstrack.me", "convertkit.com", "beehiiv.com", "buttondown.email",
})

_URL_SHORTENERS = frozenset({
    "bit.ly", "tinyurl.com", "t.co", "rb.gy", "cutt.ly", "is.gd",
    "ow.ly", "shorturl.at", "goo.gl", "buff.ly", "rebrand.ly", "tiny.cc",
})

_DANGEROUS_EXTS = (
    ".exe", ".msi", ".scr", ".bat", ".cmd", ".ps1", ".vbs", ".js",
    ".zip", ".rar", ".7z", ".iso", ".img", ".apk", ".dmg", ".jar",
)

_SYSTEM_LOCAL_PARTS = frozenset({
    "privacy", "dpo", "gdpr", "support", "supporto", "help", "helpdesk",
    "info", "contact", "contatti", "hello", "ciao", "noreply", "no-reply",
    "donotreply", "do-not-reply", "mailer-daemon", "postmaster", "abuse",
    "bounce", "bounces", "unsubscribe", "optout", "newsletter", "news",
    "marketing", "promo", "sales", "vendite", "servizioclienti", "customercare",
    "billing", "amministrazione", "fatturazione", "notifications", "notify",
    "alert", "alerts", "security", "sicurezza", "webmaster", "admin",
})


def _now_dt() -> datetime.datetime:
    return datetime.datetime.now()


def _now_iso() -> str:
    return _now_dt().strftime("%Y-%m-%dT%H:%M:%S")


def _parse_iso(raw: Any) -> Optional[datetime.datetime]:
    txt = str(raw or "").strip()
    if not txt:
        return None
    try:
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(txt)
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo is not None else dt
    except ValueError:
        return None


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            shutil.copy2(path, Path(f"{path}.bak"))
        except OSError:
            pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _normalize_email(raw: Any) -> str:
    txt = str(raw or "").strip().lower()
    if "<" in txt and ">" in txt:
        _, addr = email.utils.parseaddr(txt)
        txt = addr.strip().lower()
    return txt if _EMAIL_RE.match(txt) else ""


def _resolve_user_root(user_root: Optional[Path | str] = None) -> Path:
    if user_root is not None:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def load_config(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    ur = _resolve_user_root(user_root)
    cfg_path = workspace_paths.get_mailing_lists_config_path(user_root=ur)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if v is not None:
                        cfg[k] = v
        except Exception:
            pass
    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["grace_period_days"] = max(1, min(30, int(cfg.get("grace_period_days") or 4)))
    cfg["max_attempts"] = max(1, min(10, int(cfg.get("max_attempts") or 3)))
    if str(cfg.get("persistent_action") or "ignore").lower() not in ("ignore", "move_spam", "move_trash"):
        cfg["persistent_action"] = "ignore"
    else:
        cfg["persistent_action"] = str(cfg.get("persistent_action") or "ignore").lower()
    cfg["cleanup_old_emails_default"] = bool(cfg.get("cleanup_old_emails_default", False))
    cfg["gdpr_notice_enabled"] = bool(cfg.get("gdpr_notice_enabled", False))
    cfg["allow_mailto_unsubscribe"] = bool(cfg.get("allow_mailto_unsubscribe", True))
    cfg["use_browser_fallback"] = bool(cfg.get("use_browser_fallback", True))
    cfg["whitelist"] = [x for x in (cfg.get("whitelist") or []) if isinstance(x, dict)]
    cfg["alternative_emails"] = [x for x in (cfg.get("alternative_emails") or []) if isinstance(x, dict)]
    cfg["ignored_alternative_emails"] = [
        str(x).strip().lower() for x in (cfg.get("ignored_alternative_emails") or []) if str(x).strip()
    ]
    return cfg


def save_config(user_root: Optional[Path | str], cfg: Dict[str, Any]) -> Dict[str, Any]:
    ur = _resolve_user_root(user_root)
    cfg_path = workspace_paths.get_mailing_lists_config_path(user_root=ur)
    merged = copy.deepcopy(DEFAULT_CONFIG)
    merged.update({k: v for k, v in (cfg or {}).items() if v is not None})
    _atomic_write_json(cfg_path, merged)
    return load_config(ur)


def _resolve_primary_emails(user_root: Path, account: Optional[str] = None) -> Set[str]:
    out: Set[str] = set()
    prof_path = workspace_paths.get_profilo_azienda_json(user_root=user_root)
    if prof_path.is_file():
        try:
            prof = json.loads(prof_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(prof, dict):
                canali = prof.get("canali_comunicazione") or {}
                if isinstance(canali, dict):
                    em_sec = canali.get("email") or {}
                    if isinstance(em_sec, dict):
                        for acc_item in em_sec.get("account") or []:
                            if isinstance(acc_item, dict):
                                for fld in ("email", "indirizzo", "username", "from_email"):
                                    addr = _normalize_email(acc_item.get(fld))
                                    if addr:
                                        out.add(addr)
                        for fld in ("indirizzo_principale", "email", "pec"):
                            addr = _normalize_email(em_sec.get(fld))
                            if addr:
                                out.add(addr)
                anag = prof.get("anagrafica") or {}
                if isinstance(anag, dict):
                    for fld in ("email", "pec"):
                        addr = _normalize_email(anag.get(fld))
                        if addr:
                            out.add(addr)
        except Exception:
            pass
    if email_tool is not None and account:
        try:
            acc_cfg = email_tool.get_account_config(account)
            if isinstance(acc_cfg, dict):
                for fld in ("email", "username", "from_email"):
                    addr = _normalize_email(acc_cfg.get(fld))
                    if addr:
                        out.add(addr)
        except Exception:
            pass
    return out


def _pick_primary_email_for_account(user_root: Path, account: Optional[str] = None) -> str:
    if email_tool is not None:
        try:
            acc_name = email_tool.resolve_account_name(account) if not account else account
            acc_cfg = email_tool.get_account_config(acc_name)
            if isinstance(acc_cfg, dict):
                for fld in ("email", "from_email", "username"):
                    addr = _normalize_email(acc_cfg.get(fld))
                    if addr:
                        return addr
        except Exception:
            pass
    primaries = sorted(_resolve_primary_emails(user_root, account=account))
    return primaries[0] if primaries else ""


def _canonical_list_key(sender_email: str, list_id: str = "") -> str:
    lid = str(list_id or "").strip().lower()
    m = re.search(r"<([^>]+)>", lid)
    if m:
        lid = m.group(1).strip().lower()
    lid = re.sub(r"\s+", " ", lid).strip()
    if lid and len(lid) >= 3:
        return f"list_id:{lid[:160]}"
    em = _normalize_email(sender_email)
    if not em:
        return f"sender:{str(sender_email or '').strip().lower()[:160]}"
    local, dom = em.split("@", 1)
    # Normalizza token VERP/bounce tipo bounces+12345-foo=bar.it@esp.com
    if "+" in local:
        local = local.split("+", 1)[0]
    local = re.sub(r"\d{4,}", "", local).strip(".-_") or local
    return f"sender:{local}@{dom}"


def _matches_whitelist(
    list_key: str,
    sender_email: str,
    sender_domain: str,
    whitelist: Sequence[Dict[str, Any]],
) -> bool:
    lk = (list_key or "").strip().lower()
    se = (sender_email or "").strip().lower()
    sd = (sender_domain or "").strip().lower()
    for entry in whitelist or []:
        pat = str(entry.get("pattern") or "").strip().lower()
        if not pat:
            continue
        if pat == lk or pat == se:
            return True
        if pat.startswith("@"):
            dom_p = pat.lstrip("@")
            if sd == dom_p or sd.endswith("." + dom_p):
                return True
        elif "@" not in pat and "." in pat:
            if sd == pat or sd.endswith("." + pat):
                return True
    return False


def is_protected_transactional(signal: Any, config: Dict[str, Any]) -> Optional[str]:
    """Protegge rubrica, PEC, whitelist utente e comunicazioni transazionali critiche."""
    if bool(getattr(signal, "in_rubrica", False)):
        return "in_rubrica"

    sender = _normalize_email(getattr(signal, "sender", ""))
    sender_dom = spam_filters.extract_sender_domain(sender)
    reg_dom = spam_filters.to_registrable_domain(sender_dom) if sender_dom else ""
    if reg_dom in _PEC_DOMAINS or ".pec." in sender_dom or sender_dom.startswith("pec."):
        return "pec_sender"

    acc_low = str(getattr(signal, "account", "") or "").lower()
    if "pec" in acc_low:
        return "pec_account"

    probe = (getattr(signal, "metadata", None) or {}).get("mailing_list_probe") or {}
    list_id = str(probe.get("list_id") or "")
    list_key = _canonical_list_key(sender, list_id)
    if _matches_whitelist(list_key, sender, sender_dom, config.get("whitelist") or []):
        return "whitelisted"

    subj = str(getattr(signal, "subject", "") or "")
    body = str(getattr(signal, "body_snippet", "") or "")
    combined = f"{subj}\n{body}"
    has_mkt_override = bool(_MARKETING_OVERRIDE_RE.search(subj))

    if sender and _PROTECTED_ACCOUNT_SECURITY_SENDER_RE.search(sender) and not has_mkt_override:
        return "account_security_sender"

    if _HARD_SECURITY_TRANSACTIONAL_RE.search(combined) and not has_mkt_override:
        return "transactional_critical"

    if _SOFT_TRANSACTIONAL_RE.search(combined) and not has_mkt_override:
        headers_low = {str(k).lower(): str(v).lower() for k, v in (getattr(signal, "headers", None) or {}).items()}
        prec = headers_low.get("precedence", "")
        if prec not in ("bulk", "list") and not probe.get("one_click_post"):
            return "transactional_critical"

    return None


def _is_safe_public_url(url: str, *, allow_loopback_for_tests: bool = False) -> Tuple[bool, str]:
    """Verifica che l'URL sia HTTP(S) pubblico e non punti a IP privati/loopback/file pericolosi."""
    u = str(url or "").strip()
    if not u:
        return False, "empty_url"
    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception:
        return False, "invalid_url"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        return False, f"invalid_scheme:{scheme}"

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "missing_host"

    path_low = (parsed.path or "").lower()
    if any(path_low.endswith(ext) for ext in _DANGEROUS_EXTS):
        return False, "dangerous_extension"

    reg_host = spam_filters.to_registrable_domain(host)
    if host in _URL_SHORTENERS or reg_host in _URL_SHORTENERS:
        return False, "url_shortener"

    # Controlla se è un IP nudo
    is_bare_ip = False
    try:
        ip_obj = ipaddress.ip_address(host)
        is_bare_ip = True
        if allow_loopback_for_tests and ip_obj.is_loopback:
            return True, "ok_test_loopback"
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved:
            return False, "private_ip"
        return False, "bare_ip_url"
    except ValueError:
        pass

    if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        if allow_loopback_for_tests and host == "localhost":
            return True, "ok_test_loopback"
        return False, "local_host"

    if not allow_loopback_for_tests and not is_bare_ip:
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
            for info in infos:
                ip_str = info[4][0]
                ip_obj = ipaddress.ip_address(ip_str)
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved:
                    return False, f"ssrf_private_resolution:{ip_str}"
        except Exception:
            # Fail-open su DNS offline durante ingest; durante esecuzione HTTP fallirà comunque in connect
            pass

    return True, "ok"


def _evaluate_auth_headers(
    headers_low: Dict[str, str],
    sender_domain: str,
    unsubscribe_url: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Valuta Authentication-Results / Received-SPF per-hop evitando falsi positivi ESP/forwarding."""
    sender_reg = spam_filters.to_registrable_domain(sender_domain) if sender_domain else ""

    dkim_raw = headers_low.get("dkim-signature", "")
    dkim_domains = [m.group(1).strip().lower().rstrip(".") for m in _DKIM_DOMAIN_RE.finditer(dkim_raw)]
    has_aligned_dkim = bool(
        sender_reg and any(spam_filters.to_registrable_domain(d) == sender_reg for d in dkim_domains)
    )
    has_esp_dkim = any(spam_filters.to_registrable_domain(d) in _REPUTABLE_ESP_DOMAINS for d in dkim_domains)

    raw_ar = headers_low.get("authentication-results", "").strip()
    hops = [h.strip() for h in raw_ar.split(" ; ") if h.strip()] if raw_ar else []

    authoritative_hop = ""
    for hop in hops:
        authserv_id = hop.split(";", 1)[0].strip().lower()
        authserv_token = authserv_id.split()[0] if authserv_id else ""
        authserv_reg = spam_filters.to_registrable_domain(authserv_token) if "." in authserv_token else ""
        if authserv_reg in _REPUTABLE_ESP_DOMAINS and (has_aligned_dkim or has_esp_dkim):
            # Hop interno dell'ESP (es. amazonses.com) valutato prima della firma DKIM in uscita
            continue
        authoritative_hop = hop
        break

    raw_rspf = headers_low.get("received-spf", "").strip()
    rspf_hops = [h.strip() for h in raw_rspf.split(" ; ") if h.strip()] if raw_rspf else []
    rspf_fail = bool(rspf_hops and _RECEIVED_SPF_FAIL_RE.search(rspf_hops[0]))

    ar_has_fail = bool(authoritative_hop and _AUTH_FAIL_RE.search(authoritative_hop))
    if not ar_has_fail and not rspf_fail:
        return None, None

    # Forwarding classico (es. Gmail -> server locale): SPF fallisce ma DKIM passa
    if authoritative_hop and _DKIM_PASS_RE.search(authoritative_hop):
        if not _DMARC_FAIL_RE.search(authoritative_hop) and not _DKIM_FAIL_RE.search(authoritative_hop):
            return None, None

    # Se il link di disiscrizione è HTTPS sullo stesso dominio registrabile del mittente o su un ESP affidabile,
    # declassa da 'suspicious' a 'caution' invece di bloccare come phishing (evita falsi positivi da SPF/DMARC mal configurati).
    if unsubscribe_url and unsubscribe_url.lower().startswith("https://"):
        try:
            u_host = (urllib.parse.urlsplit(unsubscribe_url).hostname or "").strip().lower()
            u_reg = spam_filters.to_registrable_domain(u_host) if u_host else ""
            if u_reg and ((sender_reg and u_reg == sender_reg) or u_reg in _REPUTABLE_ESP_DOMAINS):
                return "caution", "auth_fail_aligned"
        except Exception:
            pass

    return "suspicious", "auth_fail"


def evaluate_list_safety(
    signal: Any,
    unsubscribe_url: str,
    email_cfg: Optional[Dict[str, Any]] = None,
    skip_online: bool = False,
) -> Tuple[str, List[str]]:
    """Valuta affidabilità del link di disiscrizione: 'safe' | 'caution' | 'suspicious'."""
    reasons: List[str] = []
    suspicious = False
    caution = False

    headers_low = {str(k).lower(): str(v).strip() for k, v in (getattr(signal, "headers", None) or {}).items()}
    sender = _normalize_email(getattr(signal, "sender", ""))
    sender_dom = spam_filters.extract_sender_domain(sender)

    # 1. Auth headers (per-hop, consapevole di ESP pre-signing e forwarding)
    auth_level, auth_reason = _evaluate_auth_headers(headers_low, sender_dom, unsubscribe_url)
    if auth_level == "suspicious":
        suspicious = True
    elif auth_level == "caution":
        caution = True
    if auth_reason:
        reasons.append(auth_reason)

    # 2. Server spam headers
    if headers_low.get("x-spam-flag", "").lower() in ("yes", "true", "1"):
        suspicious = True
        reasons.append("server_spam_flag")
    spam_status = headers_low.get("x-spam-status", "")
    if spam_status:
        if spam_status.lower().startswith("yes"):
            suspicious = True
            reasons.append("server_spam_status")
        else:
            ms = _SPAM_SCORE_RE.search(spam_status)
            if ms and float(ms.group(1)) >= 4.5:
                suspicious = True
                reasons.append(f"server_spam_score:{ms.group(1)}")
    if _SPAM_STARS_RE.search(headers_low.get("x-spam-level", "")):
        suspicious = True
        reasons.append("server_spam_level")

    # 3. URL safety
    if unsubscribe_url:
        ok_url, url_reason = _is_safe_public_url(unsubscribe_url)
        if not ok_url:
            suspicious = True
            reasons.append(url_reason)
        elif unsubscribe_url.lower().startswith("http://"):
            caution = True
            reasons.append("http_not_https")

    # 4. Online DBL / RDAP (rispettando env BACKOFFICE_DISABLE_ONLINE_SPAMCHECK)
    env_off = os.environ.get("BACKOFFICE_DISABLE_ONLINE_SPAMCHECK", "").strip().lower() in ("1", "true", "yes", "on")
    online_enabled = bool(((email_cfg or {}).get("online_spam_filters") or {}).get("enabled", True))
    if not skip_online and not env_off and online_enabled and sender_dom and not suspicious:
        is_dbl, dbl_reason, _ = spam_filters.check_spamhaus_dbl(sender_dom, timeout=2.5)
        if is_dbl:
            suspicious = True
            reasons.append(dbl_reason or "spamhaus_dbl")
        if not suspicious:
            is_young, rdap_reason, _ = spam_filters.check_rdap_domain_age(sender_dom, min_age_days=45, timeout=3.0)
            if is_young:
                suspicious = True
                reasons.append(rdap_reason or "rdap_young_domain")

    if suspicious:
        return "suspicious", reasons
    if caution:
        return "caution", reasons
    return "safe", reasons


def extract_forwarding_alt_emails(
    signal: Any,
    primary_emails: Set[str],
    sender_domain: str,
    config: Dict[str, Any],
) -> List[Tuple[str, str]]:
    """Estrae eventuali email alternative inoltranti da header RFC e footer, filtrando falsi positivi."""
    probe = (getattr(signal, "metadata", None) or {}).get("mailing_list_probe") or {}
    ignored_set = {str(x).strip().lower() for x in (config.get("ignored_alternative_emails") or [])}
    sender_reg = spam_filters.to_registrable_domain(sender_domain) if sender_domain else ""

    candidates: List[Tuple[str, str]] = []
    for addr in probe.get("routing_emails") or []:
        candidates.append((addr, "header_routing"))
    for addr in probe.get("footer_mentioned_emails") or []:
        candidates.append((addr, "body_footer"))

    found: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    for raw_addr, src in candidates:
        addr = _normalize_email(raw_addr)
        if not addr or addr in seen:
            continue
        if addr in primary_emails or addr in ignored_set:
            continue
        local, dom = addr.split("@", 1)
        dom_reg = spam_filters.to_registrable_domain(dom)
        if sender_reg and dom_reg == sender_reg:
            continue
        if dom_reg in _REPUTABLE_ESP_DOMAINS:
            continue
        local_base = local.split("+", 1)[0]
        if local_base in _SYSTEM_LOCAL_PARTS or "noreply" in local_base or "bounce" in local_base:
            continue
        seen.add(addr)
        found.append((addr, src))
    return found


# ==============================================================================
# SQLite Store (<USER_ROOT>/data/mailing_lists.sqlite)
# ==============================================================================
class MailingListStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS mailing_lists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    list_key TEXT UNIQUE NOT NULL,
                    list_id_header TEXT DEFAULT '',
                    sender_email TEXT NOT NULL,
                    sender_name TEXT DEFAULT '',
                    sender_domain TEXT NOT NULL,
                    account TEXT DEFAULT '',
                    primary_email TEXT DEFAULT '',
                    associated_alt_emails TEXT DEFAULT '[]',
                    unsubscribe_url TEXT DEFAULT '',
                    unsubscribe_mailto TEXT DEFAULT '',
                    one_click_post INTEGER DEFAULT 0,
                    all_unsubscribe_links TEXT DEFAULT '[]',
                    last_subject TEXT DEFAULT '',
                    last_message_id TEXT DEFAULT '',
                    last_uid TEXT DEFAULT '',
                    seen_count INTEGER DEFAULT 1,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    safety_level TEXT DEFAULT 'safe',
                    safety_reasons TEXT DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'pending_review',
                    attempt_count INTEGER DEFAULT 0,
                    last_attempt_at TEXT DEFAULT '',
                    last_attempt_method TEXT DEFAULT '',
                    last_attempt_result TEXT DEFAULT '',
                    last_attempt_emails TEXT DEFAULT '[]',
                    grace_until TEXT DEFAULT '',
                    digest_notified_date TEXT DEFAULT '',
                    auto_spam_move INTEGER DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ml_status ON mailing_lists(status);
                CREATE INDEX IF NOT EXISTS idx_ml_domain ON mailing_lists(sender_domain);

                CREATE TABLE IF NOT EXISTS unsubscribe_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    list_db_id INTEGER NOT NULL REFERENCES mailing_lists(id) ON DELETE CASCADE,
                    attempt_number INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT DEFAULT '',
                    method TEXT NOT NULL,
                    target_url TEXT DEFAULT '',
                    emails_used TEXT DEFAULT '[]',
                    outcome TEXT NOT NULL,
                    detail TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_ua_list ON unsubscribe_attempts(list_db_id);

                CREATE TABLE IF NOT EXISTS digest_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    digest_date TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL,
                    event_id INTEGER DEFAULT 0,
                    list_ids TEXT DEFAULT '[]',
                    status TEXT DEFAULT 'sent',
                    confirmed_at TEXT DEFAULT ''
                );
                """
            )
            conn.execute("UPDATE mailing_lists SET status = 'manual_check' WHERE status = 'in_progress'")

    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        d = dict(row)
        for jk in ("associated_alt_emails", "all_unsubscribe_links", "safety_reasons", "last_attempt_emails"):
            try:
                d[jk] = json.loads(d.get(jk) or "[]")
            except Exception:
                d[jk] = []
        d["one_click_post"] = bool(d.get("one_click_post"))
        d["auto_spam_move"] = bool(d.get("auto_spam_move"))
        return d

    def get_by_key(self, list_key: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM mailing_lists WHERE list_key = ?", (list_key,)).fetchone()
            return self._row_to_dict(row)

    def get_by_id(self, list_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM mailing_lists WHERE id = ?", (int(list_id),)).fetchone()
            return self._row_to_dict(row)

    def list_all(self, status_filter: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if status_filter and status_filter != "all":
                rows = conn.execute(
                    "SELECT * FROM mailing_lists WHERE status = ? ORDER BY last_seen_at DESC LIMIT ?",
                    (status_filter, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM mailing_lists ORDER BY last_seen_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_dict(r) for r in rows if r is not None]

    def get_pending_for_digest(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self.list_all(status_filter="pending_review", limit=limit)

    def get_persistent_lists(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self.list_all(status_filter="abandoned_persistent", limit=limit)

    def upsert_detected(
        self,
        *,
        list_key: str,
        list_id_header: str,
        sender_email: str,
        sender_name: str,
        sender_domain: str,
        account: str,
        primary_email: str,
        alt_emails: Sequence[str],
        unsubscribe_url: str,
        unsubscribe_mailto: str,
        one_click_post: bool,
        all_links: Sequence[str],
        subject: str,
        message_id: str,
        uid: str,
        safety_level: str,
        safety_reasons: Sequence[str],
        max_attempts: int = 3,
        now_dt: Optional[datetime.datetime] = None,
        retroactive_scan: bool = False,
    ) -> Tuple[Dict[str, Any], str]:
        """Inserisce o aggiorna una mailing list applicando periodo di grazia e limite tentativi."""
        now_d = now_dt or _now_dt()
        now_s = now_d.strftime("%Y-%m-%dT%H:%M:%S")
        existing = self.get_by_key(list_key)

        if existing is None:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO mailing_lists (
                        list_key, list_id_header, sender_email, sender_name, sender_domain,
                        account, primary_email, associated_alt_emails, unsubscribe_url,
                        unsubscribe_mailto, one_click_post, all_unsubscribe_links,
                        last_subject, last_message_id, last_uid, seen_count,
                        first_seen_at, last_seen_at, safety_level, safety_reasons,
                        status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'pending_review', ?)
                    """,
                    (
                        list_key,
                        list_id_header[:200],
                        sender_email,
                        sender_name[:160],
                        sender_domain,
                        account,
                        primary_email,
                        json.dumps(sorted(set(alt_emails)), ensure_ascii=False),
                        unsubscribe_url,
                        unsubscribe_mailto,
                        1 if one_click_post else 0,
                        json.dumps(list(all_links)[:10], ensure_ascii=False),
                        subject[:240],
                        message_id[:200],
                        uid[:64],
                        now_s,
                        now_s,
                        safety_level,
                        json.dumps(list(safety_reasons), ensure_ascii=False),
                        now_s,
                    ),
                )
                new_id = int(cur.lastrowid)
            return self.get_by_id(new_id) or {}, "inserted"

        # Aggiornamento record esistente
        merged_alts = sorted(set(existing.get("associated_alt_emails") or []).union(alt_emails))
        merged_links = list(dict.fromkeys([*(all_links or []), *(existing.get("all_unsubscribe_links") or [])]))[:10]
        cur_status = str(existing.get("status") or "pending_review")
        attempt_cnt = int(existing.get("attempt_count") or 0)
        new_status = cur_status
        new_result = str(existing.get("last_attempt_result") or "")
        transition = "updated"

        if cur_status in ("whitelisted", "abandoned_persistent", "ignored_suspicious"):
            transition = f"kept_{cur_status}"
        elif cur_status == "deferred":
            prev_mid = str(existing.get("last_message_id") or "").strip()
            prev_uid = str(existing.get("last_uid") or "").strip()
            cur_mid = str(message_id or "").strip()
            cur_uid = str(uid or "").strip()
            is_same_msg = bool(
                (prev_mid and cur_mid and prev_mid == cur_mid)
                or (prev_uid and cur_uid and prev_uid == cur_uid)
            )
            if is_same_msg or retroactive_scan:
                transition = "kept_deferred"
            else:
                new_status = "pending_review"
                new_result = "Nuova email ricevuta dopo il rinvio: pronta per nuova valutazione."
                transition = "reopened_from_deferred"
        elif cur_status == "unsubscribed_grace":
            grace_dt = _parse_iso(existing.get("grace_until"))
            if grace_dt is not None and now_d <= grace_dt:
                transition = "within_grace_ignored"
            else:
                if attempt_cnt >= max(1, int(max_attempts)):
                    new_status = "abandoned_persistent"
                    new_result = f"Dopo {attempt_cnt} tentativi le email continuano ad arrivare: ignorata automaticamente."
                    transition = "abandoned_after_max_attempts"
                else:
                    new_status = "pending_review"
                    new_result = f"Nuova email ricevuta dopo il tentativo {attempt_cnt}/{max_attempts}: pronta per nuovo tentativo."
                    transition = "reopened_after_grace"
        elif cur_status == "unsubscribed":
            if attempt_cnt >= max(1, int(max_attempts)):
                new_status = "abandoned_persistent"
                new_result = f"Dopo {attempt_cnt} tentativi le email continuano ad arrivare: ignorata automaticamente."
                transition = "abandoned_after_max_attempts"
            else:
                new_status = "pending_review"
                transition = "reopened"

        best_url = unsubscribe_url or str(existing.get("unsubscribe_url") or "")
        best_mailto = unsubscribe_mailto or str(existing.get("unsubscribe_mailto") or "")
        best_one_click = 1 if (one_click_post or existing.get("one_click_post")) else 0

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE mailing_lists SET
                    sender_name = ?,
                    account = COALESCE(NULLIF(?, ''), account),
                    primary_email = COALESCE(NULLIF(?, ''), primary_email),
                    associated_alt_emails = ?,
                    unsubscribe_url = ?,
                    unsubscribe_mailto = ?,
                    one_click_post = ?,
                    all_unsubscribe_links = ?,
                    last_subject = ?,
                    last_message_id = ?,
                    last_uid = ?,
                    seen_count = seen_count + 1,
                    last_seen_at = ?,
                    safety_level = ?,
                    safety_reasons = ?,
                    status = ?,
                    last_attempt_result = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    sender_name[:160] or existing.get("sender_name") or "",
                    account,
                    primary_email,
                    json.dumps(merged_alts, ensure_ascii=False),
                    best_url,
                    best_mailto,
                    best_one_click,
                    json.dumps(merged_links, ensure_ascii=False),
                    subject[:240],
                    message_id[:200],
                    uid[:64],
                    now_s,
                    safety_level,
                    json.dumps(list(safety_reasons), ensure_ascii=False),
                    new_status,
                    new_result,
                    now_s,
                    int(existing["id"]),
                ),
            )
        return self.get_by_id(int(existing["id"])) or {}, transition

    def set_status(
        self,
        list_id: int,
        status: str,
        *,
        auto_spam_move: Optional[bool] = None,
        reset_attempts: bool = False,
        result_note: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now_s = _now_iso()
        sets = ["status = ?", "updated_at = ?"]
        vals: List[Any] = [status, now_s]
        if auto_spam_move is not None:
            sets.append("auto_spam_move = ?")
            vals.append(1 if auto_spam_move else 0)
        if reset_attempts:
            sets.append("attempt_count = 0")
            sets.append("grace_until = ''")
        if result_note is not None:
            sets.append("last_attempt_result = ?")
            vals.append(result_note)
        vals.append(int(list_id))
        with self._connect() as conn:
            conn.execute(f"UPDATE mailing_lists SET {', '.join(sets)} WHERE id = ?", vals)
        return self.get_by_id(list_id)

    def record_attempt(
        self,
        list_id: int,
        *,
        method: str,
        outcome: str,
        emails_used: Sequence[str],
        target_url: str = "",
        detail: str = "",
        grace_period_days: int = 4,
        max_attempts: int = 3,
        now_dt: Optional[datetime.datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        row = self.get_by_id(list_id)
        if row is None:
            return None
        now_d = now_dt or _now_dt()
        now_s = now_d.strftime("%Y-%m-%dT%H:%M:%S")
        next_attempt = int(row.get("attempt_count") or 0) + 1
        grace_until = ""

        if outcome == "success":
            new_status = "unsubscribed_grace"
            grace_until = (now_d + datetime.timedelta(days=max(1, int(grace_period_days)))).strftime("%Y-%m-%dT%H:%M:%S")
        elif outcome == "requires_login":
            new_status = "requires_login"
        elif outcome == "captcha_blocked":
            new_status = "captcha_blocked"
        elif outcome == "suspicious_blocked":
            new_status = "ignored_suspicious"
        elif outcome == "ambiguous_needs_ai":
            new_status = "manual_check"
            next_attempt = int(row.get("attempt_count") or 0)  # non consuma tentativo prima del fallback AI
        elif outcome == "env_error":
            new_status = "pending_review"
            next_attempt = int(row.get("attempt_count") or 0)  # errore tecnico locale: non consuma tentativi verso il mittente
        else:
            if next_attempt >= max(1, int(max_attempts)):
                new_status = "abandoned_persistent"
            else:
                new_status = "pending_review"

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO unsubscribe_attempts (
                    list_db_id, attempt_number, started_at, finished_at,
                    method, target_url, emails_used, outcome, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(list_id),
                    next_attempt,
                    now_s,
                    now_s,
                    method,
                    target_url[:500],
                    json.dumps(list(emails_used), ensure_ascii=False),
                    outcome,
                    detail[:400],
                ),
            )
            conn.execute(
                """
                UPDATE mailing_lists SET
                    status = ?,
                    attempt_count = ?,
                    last_attempt_at = ?,
                    last_attempt_method = ?,
                    last_attempt_result = ?,
                    last_attempt_emails = ?,
                    grace_until = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    new_status,
                    next_attempt,
                    now_s,
                    method,
                    detail[:400],
                    json.dumps(list(emails_used), ensure_ascii=False),
                    grace_until,
                    now_s,
                    int(list_id),
                ),
            )
        return self.get_by_id(list_id)

    def has_digest_run_today(self, date_iso: str) -> bool:
        with self._connect() as conn:
            r = conn.execute("SELECT 1 FROM digest_runs WHERE digest_date = ?", (date_iso,)).fetchone()
            return r is not None

    def record_digest_run(self, date_iso: str, list_ids: Sequence[int], event_id: int = 0) -> None:
        now_s = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO digest_runs (digest_date, created_at, event_id, list_ids, status)
                VALUES (?, ?, ?, ?, 'sent')
                """,
                (date_iso, now_s, int(event_id or 0), json.dumps([int(i) for i in list_ids])),
            )
            if list_ids:
                placeholders = ",".join("?" for _ in list_ids)
                conn.execute(
                    f"UPDATE mailing_lists SET digest_notified_date = ? WHERE id IN ({placeholders})",
                    [date_iso, *[int(i) for i in list_ids]],
                )

    def mark_digest_confirmed(self, date_iso: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE digest_runs SET status = 'confirmed', confirmed_at = ? WHERE digest_date = ?",
                (_now_iso(), date_iso),
            )

    def get_stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM mailing_lists GROUP BY status").fetchall()
            by_status = {str(r["status"]): int(r["cnt"]) for r in rows}
            total = sum(by_status.values())
            att_row = conn.execute("SELECT COUNT(*) AS cnt FROM unsubscribe_attempts").fetchone()
            total_attempts = int(att_row["cnt"]) if att_row else 0
            return {
                "total": total,
                "pending_review": by_status.get("pending_review", 0),
                "deferred": by_status.get("deferred", 0),
                "approved_queued": by_status.get("approved_queued", 0),
                "unsubscribed_grace": by_status.get("unsubscribed_grace", 0),
                "unsubscribed": by_status.get("unsubscribed", 0),
                "whitelisted": by_status.get("whitelisted", 0),
                "abandoned_persistent": by_status.get("abandoned_persistent", 0),
                "ignored_suspicious": by_status.get("ignored_suspicious", 0),
                "requires_login": by_status.get("requires_login", 0),
                "captcha_blocked": by_status.get("captcha_blocked", 0),
                "manual_check": by_status.get("manual_check", 0) + by_status.get("in_progress", 0),
                "total_attempts": total_attempts,
            }


# ==============================================================================
# Ingest & Detection Entrypoint (0 token nel Watcher)
# ==============================================================================
def ingest_signal(
    user_root: Path | str,
    signal: Any,
    *,
    email_cfg: Optional[Dict[str, Any]] = None,
    skip_online: bool = False,
    dry_run: bool = False,
    now_dt: Optional[datetime.datetime] = None,
    retroactive_scan: bool = False,
) -> Optional[Dict[str, Any]]:
    """Analizza un RawSignal email a 0 token; se è una mailing list lo registra nel DB."""
    ur = _resolve_user_root(user_root)
    cfg = load_config(ur)
    if not cfg.get("enabled", True):
        return None

    protected_reason = is_protected_transactional(signal, cfg)
    if protected_reason:
        return None

    headers_low = {str(k).lower(): str(v).strip() for k, v in (getattr(signal, "headers", None) or {}).items()}
    probe = (getattr(signal, "metadata", None) or {}).get("mailing_list_probe") or {}
    header_urls = [str(u).strip() for u in (probe.get("header_unsubscribe_urls") or []) if str(u).strip()]
    header_mailto = [str(m).strip() for m in (probe.get("header_unsubscribe_mailto") or []) if str(m).strip()]
    footer_urls = [str(u).strip() for u in (probe.get("footer_unsubscribe_urls") or []) if str(u).strip()]
    list_id = str(probe.get("list_id") or headers_low.get("list-id") or "").strip()
    one_click_post = bool(probe.get("one_click_post")) or (
        "list-unsubscribe=one-click" in headers_low.get("list-unsubscribe-post", "").lower()
    )

    prec = headers_low.get("precedence", "").lower()
    has_esp = any(h in headers_low and headers_low[h] for h in _ESP_BULK_HEADERS)
    has_list_header = bool(headers_low.get("list-unsubscribe") or list_id or prec in ("bulk", "list"))
    all_links = list(dict.fromkeys([*header_urls, *footer_urls]))
    best_url = all_links[0] if all_links else ""
    best_mailto = header_mailto[0] if header_mailto else ""

    if not (has_list_header or (has_esp and (best_url or best_mailto)) or footer_urls):
        return None
    if not (best_url or best_mailto or has_list_header):
        return None

    sender_email = _normalize_email(getattr(signal, "sender", ""))
    if not sender_email:
        return None
    sender_domain = spam_filters.extract_sender_domain(sender_email)
    list_key = _canonical_list_key(sender_email, list_id)
    account = str(getattr(signal, "account", "") or "")
    primary_emails = _resolve_primary_emails(ur, account=account)
    primary_email = _pick_primary_email_for_account(ur, account=account)
    if primary_email:
        primary_emails.add(primary_email)

    alt_pairs = extract_forwarding_alt_emails(signal, primary_emails, sender_domain, cfg)
    alt_addrs = [a for a, _ in alt_pairs]

    # Auto-registra eventuali nuove email alternative inoltranti in mailing_list_config.json
    if alt_pairs and not dry_run:
        existing_alts = {
            str(it.get("email") or "").strip().lower(): it
            for it in (cfg.get("alternative_emails") or [])
            if isinstance(it, dict) and it.get("email")
        }
        changed_cfg = False
        now_s = (now_dt or _now_dt()).strftime("%Y-%m-%dT%H:%M:%S")
        for addr, src in alt_pairs:
            if addr not in existing_alts:
                cfg.setdefault("alternative_emails", []).append({
                    "email": addr,
                    "status": "auto_detected",
                    "detected_from": src,
                    "added_at": now_s,
                    "last_seen_at": now_s,
                })
                changed_cfg = True
            else:
                existing_alts[addr]["last_seen_at"] = now_s
                changed_cfg = True
        if changed_cfg:
            save_config(ur, cfg)

    safety_level, safety_reasons = evaluate_list_safety(
        signal,
        best_url,
        email_cfg=email_cfg,
        skip_online=skip_online,
    )

    if dry_run:
        return {
            "dry_run": True,
            "list_key": list_key,
            "sender_email": sender_email,
            "unsubscribe_url": best_url,
            "one_click_post": one_click_post,
            "safety_level": safety_level,
            "safety_reasons": safety_reasons,
            "associated_alt_emails": alt_addrs,
        }

    store = MailingListStore(workspace_paths.get_mailing_lists_db(user_root=ur))
    rec, transition = store.upsert_detected(
        list_key=list_key,
        list_id_header=list_id,
        sender_email=sender_email,
        sender_name=str(getattr(signal, "sender_name", "") or sender_email),
        sender_domain=sender_domain,
        account=account,
        primary_email=primary_email,
        alt_emails=alt_addrs,
        unsubscribe_url=best_url,
        unsubscribe_mailto=best_mailto,
        one_click_post=one_click_post,
        all_links=all_links,
        subject=str(getattr(signal, "subject", "") or ""),
        message_id=str(getattr(signal, "message_id", "") or ""),
        uid=str(getattr(signal, "uid", "") or ""),
        safety_level=safety_level,
        safety_reasons=safety_reasons,
        max_attempts=int(cfg.get("max_attempts") or 3),
        now_dt=now_dt,
        retroactive_scan=retroactive_scan,
    )

    should_move_folder: Optional[str] = None
    if rec.get("status") in ("abandoned_persistent", "ignored_suspicious"):
        p_act = str(cfg.get("persistent_action") or "ignore").lower()
        if rec.get("auto_spam_move"):
            should_move_folder = "spam"
        elif p_act == "move_spam":
            should_move_folder = "spam"
        elif p_act == "move_trash":
            should_move_folder = "trash"

    return {
        "record": rec,
        "transition": transition,
        "should_move_folder": should_move_folder,
    }


# ==============================================================================
# Motore Esecuzione Disiscrizione a 3 Livelli
# ==============================================================================
def _execute_tier1_one_click(
    url: str,
    *,
    timeout: float = 10.0,
    allow_loopback_for_tests: bool = False,
) -> Tuple[bool, str]:
    """Tier 1: RFC 8058 One-Click POST con verifica SSRF anche sui redirect."""
    ok_u, reason_u = _is_safe_public_url(url, allow_loopback_for_tests=allow_loopback_for_tests)
    if not ok_u:
        return False, f"url_blocked:{reason_u}"

    cur_url = url
    body = b"List-Unsubscribe=One-Click"
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "BackOfficeUnsubscriber/1.0",
    }

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, hdrs, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    for _hop in range(4):
        req = urllib.request.Request(cur_url, data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=timeout) as resp:
                code = int(getattr(resp, "status", 200))
                if 200 <= code < 300:
                    return True, f"Disiscrizione rapida 1-clic confermata (HTTP {code})."
                return False, f"http_status:{code}"
        except urllib.error.HTTPError as he:
            if he.code in (301, 302, 303, 307, 308):
                loc = he.headers.get("Location") or ""
                if not loc:
                    return False, f"redirect_no_location:{he.code}"
                next_url = urllib.parse.urljoin(cur_url, loc)
                ok_n, reason_n = _is_safe_public_url(next_url, allow_loopback_for_tests=allow_loopback_for_tests)
                if not ok_n:
                    return False, f"redirect_blocked:{reason_n}"
                cur_url = next_url
                continue
            return False, f"http_error:{he.code}"
        except Exception as exc:
            return False, f"network_error:{exc}"
    return False, "too_many_redirects"


def _execute_tier2_mailto(
    mailto_uri: str,
    sender_domain: str,
    account: Optional[str] = None,
) -> Tuple[bool, str]:
    """Tier 2: invia email di disiscrizione mailto: solo se il dominio è allineato al mittente."""
    if email_tool is None:
        return False, "email_tool_unavailable"
    raw = str(mailto_uri or "").strip()
    if not raw.lower().startswith("mailto:"):
        return False, "invalid_mailto"
    parsed = urllib.parse.urlsplit(raw)
    to_addr = _normalize_email(urllib.parse.unquote(parsed.path or ""))
    if not to_addr:
        return False, "invalid_mailto_recipient"
    to_dom = spam_filters.to_registrable_domain(spam_filters.extract_sender_domain(to_addr))
    src_dom = spam_filters.to_registrable_domain(sender_domain)
    if src_dom and to_dom != src_dom and to_dom not in _REPUTABLE_ESP_DOMAINS:
        return False, f"mailto_domain_mismatch:{to_dom}!={src_dom}"

    qs = urllib.parse.parse_qs(parsed.query)
    subj = (qs.get("subject") or ["unsubscribe"])[0]
    body = (qs.get("body") or ["Please unsubscribe this address from your mailing list."])[0]
    try:
        res = email_tool.send_email(
            to=[to_addr],
            subject=subj,
            body=body,
            account=account or None,
            confirm_send=True,
        )
        if isinstance(res, dict) and res.get("ok", True):
            return True, f"Richiesta inviata via email a {to_addr}."
        return False, str((res or {}).get("error") or "mailto_send_failed")
    except Exception as exc:
        return False, f"mailto_error:{exc}"


def _run_tier3_browser_batch(
    targets: List[Dict[str, Any]],
    *,
    cdp_port: int = 9223,
) -> Dict[int, Dict[str, Any]]:
    """Tier 3: visita i link in background tramite ChromeBackOffice :9223 in contesto incognito."""
    if not targets:
        return {}
    browser_script = TOOLS_DIR / "mailing_list_browser.cjs"
    chrome_py = TOOLS_DIR / "chrome_backoffice.py"
    if not browser_script.is_file():
        logger.warning("mailing_list_browser.cjs non trovato in %s", browser_script)
        return {
            int(t["id"]): {
                "outcome": "env_error",
                "detail": "Browser automatico temporaneamente non disponibile. Riprova più tardi.",
            }
            for t in targets
        }

    node_exe = workspace_paths.resolve_node_exe("node")
    if not node_exe:
        logger.warning("Eseguibile Node.js non trovato (PATH/fnm/nvm/ProgramFiles) per Tier 3 mailing_list_browser.cjs")
        return {
            int(t["id"]): {
                "outcome": "env_error",
                "detail": "Browser automatico temporaneamente non disponibile. Riprova più tardi.",
            }
            for t in targets
        }

    # Avvia ChromeBackOffice in modalità invisibile (Zero Pop-up)
    if chrome_py.is_file():
        try:
            subprocess.run(
                [sys.executable, str(chrome_py), "start", "--hidden", "--port", str(cdp_port)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
                **_SUBPROCESS_KWARGS,
            )
        except Exception as exc_c:
            logger.warning("Avvio ChromeBackOffice per disiscrizione fallito: %s", exc_c)

    tmp_in = Path(tempfile.gettempdir()) / f"ml_unsub_batch_{os.getpid()}.json"
    out_map: Dict[int, Dict[str, Any]] = {}
    try:
        tmp_in.write_text(json.dumps({"targets": targets, "port": cdp_port}, ensure_ascii=False), encoding="utf-8")
        timeout_sec = max(35, min(240, 25 * len(targets) + 20))
        proc = subprocess.run(
            [node_exe, str(browser_script), "--input", str(tmp_in), "--port", str(cdp_port)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
            **_SUBPROCESS_KWARGS,
        )
        raw_out = (proc.stdout or "").strip()
        parsed: Optional[Dict[str, Any]] = None
        if raw_out:
            try:
                cand = json.loads(raw_out)
                if isinstance(cand, dict):
                    parsed = cand
            except json.JSONDecodeError:
                for line in reversed(raw_out.splitlines()):
                    sline = line.strip()
                    if not sline or not sline.startswith("{"):
                        continue
                    try:
                        cand = json.loads(sline)
                        if isinstance(cand, dict) and ("results" in cand or "ok" in cand):
                            parsed = cand
                            break
                    except json.JSONDecodeError:
                        continue
        if isinstance(parsed, dict):
            if parsed.get("ok") is False and parsed.get("error"):
                logger.warning("mailing_list_browser.cjs ha segnalato errore: %s", str(parsed.get("error"))[:500])
            for item in parsed.get("results") or []:
                if isinstance(item, dict) and item.get("id") is not None:
                    out_map[int(item["id"])] = item
        else:
            err_snip = (proc.stderr or raw_out or "").strip()[:500]
            logger.warning(
                "mailing_list_browser.cjs output non valido (rc=%s): %s",
                proc.returncode,
                err_snip,
            )
            for t in targets:
                out_map.setdefault(
                    int(t["id"]),
                    {
                        "outcome": "env_error",
                        "detail": "Impossibile aprire la pagina di disiscrizione in questo momento. Riprova più tardi.",
                    },
                )
    except Exception as exc:
        logger.warning("Errore esecuzione Tier 3 mailing_list_browser.cjs: %s", exc)
        for t in targets:
            out_map.setdefault(
                int(t["id"]),
                {
                    "outcome": "env_error",
                    "detail": "Impossibile aprire la pagina di disiscrizione in questo momento. Riprova più tardi.",
                },
            )
    finally:
        try:
            if tmp_in.is_file():
                tmp_in.unlink()
        except OSError:
            pass
        if chrome_py.is_file():
            try:
                subprocess.run(
                    [sys.executable, str(chrome_py), "idle-stop", "10", "--port", str(cdp_port)],
                    capture_output=True,
                    timeout=8,
                    check=False,
                    **_SUBPROCESS_KWARGS,
                )
            except Exception:
                pass
    return out_map


def resolve_safe_unsubscribe_url(
    rec: Optional[Dict[str, Any]],
    *,
    allow_loopback_for_tests: bool = False,
) -> Tuple[bool, str, str]:
    """Restituisce (ok, url, error_message) validando sicurezza e formato del link di disiscrizione."""
    if not rec:
        return False, "", "Newsletter non trovata."
    if str(rec.get("safety_level") or "safe").lower() == "suspicious":
        return False, "", "Link bloccato: mittente contrassegnato come sospetto."
    url = str(rec.get("unsubscribe_url") or "").strip()
    if not url:
        return False, "", "Nessun link di disiscrizione disponibile."
    ok_u, _reason_u = _is_safe_public_url(url, allow_loopback_for_tests=allow_loopback_for_tests)
    if not ok_u:
        return False, "", "Link di disiscrizione non valido o non sicuro."
    return True, url, ""


def execute_unsubscribe_batch(
    user_root: Path | str,
    list_ids: Optional[Sequence[int]] = None,
    *,
    cleanup_old_emails: bool = False,
    allow_loopback_for_tests: bool = False,
    skip_browser_for_tests: bool = False,
) -> Dict[str, Any]:
    """Esegue la cascata di disiscrizione (Tier 1 -> Tier 2 -> Tier 3) sulle liste approvate."""
    ur = _resolve_user_root(user_root)
    cfg = load_config(ur)
    store = MailingListStore(workspace_paths.get_mailing_lists_db(user_root=ur))
    grace_days = int(cfg.get("grace_period_days") or 4)
    max_att = int(cfg.get("max_attempts") or 3)

    if list_ids:
        items = [store.get_by_id(int(i)) for i in list_ids]
        items = [it for it in items if it is not None]
    else:
        items = store.list_all(status_filter="approved_queued", limit=100)

    results: List[Dict[str, Any]] = []
    browser_queue: List[Tuple[Dict[str, Any], List[str]]] = []
    ambiguous_items: List[Dict[str, Any]] = []
    cleanup_senders: List[Tuple[str, str]] = []

    for rec in items:
        lid = int(rec["id"])
        primary_em = str(rec.get("primary_email") or "") or _pick_primary_email_for_account(ur, rec.get("account"))
        alt_ems = [a for a in (rec.get("associated_alt_emails") or []) if _normalize_email(a)]
        emails_to_use = list(dict.fromkeys([e for e in [primary_em, *alt_ems] if e]))

        if str(rec.get("safety_level") or "safe") == "suspicious":
            store.record_attempt(
                lid,
                method="safety_gate",
                outcome="suspicious_blocked",
                emails_used=[],
                target_url=str(rec.get("unsubscribe_url") or ""),
                detail="Bloccata automaticamente: mittente o link sospetto (non cliccato).",
                grace_period_days=grace_days,
                max_attempts=max_att,
            )
            results.append({"id": lid, "sender": rec.get("sender_email"), "outcome": "suspicious_blocked", "url": str(rec.get("unsubscribe_url") or "")})
            continue

        url = str(rec.get("unsubscribe_url") or "").strip()
        mailto_uri = str(rec.get("unsubscribe_mailto") or "").strip()

        # Tier 1: One-Click POST RFC 8058
        if rec.get("one_click_post") and url:
            ok1, msg1 = _execute_tier1_one_click(url, allow_loopback_for_tests=allow_loopback_for_tests)
            if ok1:
                store.record_attempt(
                    lid,
                    method="one_click_post",
                    outcome="success",
                    emails_used=emails_to_use,
                    target_url=url,
                    detail=msg1,
                    grace_period_days=grace_days,
                    max_attempts=max_att,
                )
                results.append({"id": lid, "sender": rec.get("sender_email"), "method": "one_click_post", "outcome": "success", "detail": msg1, "url": str(rec.get("unsubscribe_url") or "")})
                if cleanup_old_emails:
                    cleanup_senders.append((str(rec.get("sender_email") or ""), str(rec.get("account") or "")))
                continue

        # Tier 2: mailto: (solo se non ci sono email inoltranti esterne da disiscrivere via form)
        if cfg.get("allow_mailto_unsubscribe", True) and mailto_uri and not alt_ems and not url:
            ok2, msg2 = _execute_tier2_mailto(mailto_uri, str(rec.get("sender_domain") or ""), account=rec.get("account"))
            if ok2:
                store.record_attempt(
                    lid,
                    method="mailto",
                    outcome="success",
                    emails_used=emails_to_use,
                    target_url=mailto_uri,
                    detail=msg2,
                    grace_period_days=grace_days,
                    max_attempts=max_att,
                )
                results.append({"id": lid, "sender": rec.get("sender_email"), "method": "mailto", "outcome": "success", "detail": msg2, "url": str(rec.get("unsubscribe_url") or "")})
                if cleanup_old_emails:
                    cleanup_senders.append((str(rec.get("sender_email") or ""), str(rec.get("account") or "")))
                continue

        # Tier 3: accoda per browser ChromeBackOffice
        if url and not skip_browser_for_tests:
            browser_queue.append((rec, emails_to_use))
        else:
            store.record_attempt(
                lid,
                method="none",
                outcome="failed",
                emails_used=emails_to_use,
                target_url=url or mailto_uri,
                detail="Nessun link di disiscrizione utilizzabile.",
                grace_period_days=grace_days,
                max_attempts=max_att,
            )
            results.append({"id": lid, "sender": rec.get("sender_email"), "outcome": "failed", "url": str(rec.get("unsubscribe_url") or "")})

    if browser_queue:
        b_targets = [
            {
                "id": int(r["id"]),
                "url": str(r.get("unsubscribe_url") or ""),
                "emails": ems,
                "sender": str(r.get("sender_email") or ""),
            }
            for r, ems in browser_queue
        ]
        b_results = _run_tier3_browser_batch(b_targets)
        for rec, ems in browser_queue:
            lid = int(rec["id"])
            br = b_results.get(lid) or {
                "outcome": "env_error",
                "detail": "Impossibile completare la verifica automatica della pagina. Riprova più tardi.",
            }
            outcome = str(br.get("outcome") or "failed")
            detail = str(br.get("detail") or "")
            emails_done = br.get("emails_submitted") or ems
            store.record_attempt(
                lid,
                method="browser_script",
                outcome=outcome,
                emails_used=emails_done,
                target_url=str(rec.get("unsubscribe_url") or ""),
                detail=detail,
                grace_period_days=grace_days,
                max_attempts=max_att,
            )
            results.append({
                "id": lid,
                "sender": rec.get("sender_email"),
                "method": "browser_script",
                "outcome": outcome,
                "detail": detail,
                "url": str(rec.get("unsubscribe_url") or ""),
                "emails_used": emails_done,
            })
            if outcome == "success" and cleanup_old_emails:
                cleanup_senders.append((str(rec.get("sender_email") or ""), str(rec.get("account") or "")))
            elif outcome == "ambiguous_needs_ai" and cfg.get("use_browser_fallback", True):
                ambiguous_items.append({
                    "id": lid,
                    "sender": rec.get("sender_email"),
                    "url": rec.get("unsubscribe_url"),
                    "emails": ems,
                    "snippet": str(br.get("page_excerpt") or "")[:300],
                })

    cleaned_count = 0
    if cleanup_old_emails and cleanup_senders:
        for s_em, s_acc in cleanup_senders:
            c_res = cleanup_sender_emails(ur, s_em, account=s_acc or None)
            cleaned_count += int(c_res.get("moved") or 0)

    succeeded = sum(1 for r in results if r.get("outcome") == "success")
    return {
        "ok": True,
        "processed": len(results),
        "succeeded": succeeded,
        "cleaned_old_emails": cleaned_count,
        "ambiguous_items": ambiguous_items,
        "results": results,
    }


def cleanup_sender_emails(
    user_root: Path | str,
    sender_email: str,
    *,
    account: Optional[str] = None,
    folder: str = "INBOX",
) -> Dict[str, Any]:
    """Sposta nel Cestino le vecchie email in INBOX provenienti da sender_email."""
    if email_tool is None or not _normalize_email(sender_email):
        return {"ok": False, "moved": 0}
    try:
        acc_name = email_tool.resolve_account_name(account)
        imap_conn, cfg_acc = email_tool.connect_imap(acc_name, timeout=20)
        uids: List[str] = []
        try:
            email_tool.select_folder(imap_conn, folder, readonly=True)
            st, data = imap_conn.uid("SEARCH", None, "FROM", f'"{sender_email}"')
            if st == "OK" and data and data[0]:
                uids = [u.decode("ascii", errors="ignore") for u in data[0].split() if u.isdigit()][-100:]
        finally:
            try:
                imap_conn.logout()
            except Exception:
                pass
        if not uids:
            return {"ok": True, "moved": 0}
        return email_tool.move_messages_to_folder(
            uids, kind="trash", account=acc_name, source_folder=folder, _cfg_override=cfg_acc
        )
    except Exception as exc:
        return {"ok": False, "moved": 0, "error": str(exc)}


def scan_recent_emails(
    user_root: Path | str,
    *,
    days: int = 30,
    max_messages: int = 250,
    account: Optional[str] = None,
    folder: str = "INBOX",
) -> Dict[str, Any]:
    """Scansiona in sola lettura (BODY.PEEK[]) le email degli ultimi N giorni per popolare il DB."""
    if email_tool is None:
        return {"ok": False, "error": "Modulo email non disponibile."}
    ur = _resolve_user_root(user_root)
    from sensors.email_sensor import _load_rubrica_index, _parse_message_to_signal  # noqa: E402

    rubrica = _load_rubrica_index(ur)
    since_dt = _now_dt() - datetime.timedelta(days=max(1, min(90, int(days))))
    since_imap = since_dt.strftime("%d-%b-%Y")

    try:
        acc_name = email_tool.resolve_account_name(account)
        imap_conn, cfg_acc = email_tool.connect_imap(acc_name, timeout=25)
    except Exception as exc:
        return {"ok": False, "error": f"Impossibile collegarsi alla casella email: {exc}"}

    scanned = 0
    detected = 0
    new_lists = 0
    try:
        email_tool.select_folder(imap_conn, folder, readonly=True)
        st, data = imap_conn.uid("SEARCH", None, "SINCE", since_imap)
        if st != "OK" or not data or not data[0]:
            return {"ok": True, "scanned": 0, "detected": 0, "new_lists": 0, "message": "Nessuna email trovata nel periodo."}
        raw_uids = [u for u in data[0].split() if u.isdigit()]
        target_uids = raw_uids[-max(1, min(400, int(max_messages))):]
        for u_b in target_uids:
            u_str = u_b.decode("ascii", errors="ignore")
            st_f, msg_data = imap_conn.uid("FETCH", u_str, "(BODY.PEEK[])")
            if st_f != "OK" or not msg_data:
                continue
            raw_bytes = None
            for part in msg_data:
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                    raw_bytes = bytes(part[1])
                    break
            if not raw_bytes:
                continue
            scanned += 1
            msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
            sig = _parse_message_to_signal(
                msg=msg,
                account=acc_name,
                external_id=f"scan:{u_str}",
                uid=u_str,
                uidvalidity="scan",
                source_path="",
                rubrica=rubrica,
                replied_ids=set(),
            )
            res = ingest_signal(ur, sig, skip_online=False, dry_run=False, retroactive_scan=True)
            if res:
                detected += 1
                if res.get("transition") == "inserted":
                    new_lists += 1
    finally:
        try:
            imap_conn.logout()
        except Exception:
            pass

    return {
        "ok": True,
        "scanned": scanned,
        "detected": detected,
        "new_lists": new_lists,
        "message": f"Scansione completata: analizzate {scanned} email degli ultimi {days} giorni, trovate {new_lists} nuove mailing list.",
    }


def prepare_gdpr_draft(user_root: Path | str, list_id: int) -> Dict[str, Any]:
    """Genera una bozza sicura (.eml X-Unsent: 1) di opposizione GDPR Art. 21 (solo se abilitato)."""
    ur = _resolve_user_root(user_root)
    cfg = load_config(ur)
    if not cfg.get("gdpr_notice_enabled", False):
        return {
            "ok": False,
            "error": "La preparazione bozze diffida GDPR è disattivata nelle impostazioni.",
        }
    store = MailingListStore(workspace_paths.get_mailing_lists_db(user_root=ur))
    rec = store.get_by_id(int(list_id))
    if not rec:
        return {"ok": False, "error": "Lista non trovata."}

    bozze_dir = workspace_paths.get_bozze_dir(user_root=ur)
    bozze_dir.mkdir(parents=True, exist_ok=True)
    sender_em = str(rec.get("sender_email") or "")
    sender_name = str(rec.get("sender_name") or sender_em)
    primary_em = str(rec.get("primary_email") or "") or _pick_primary_email_for_account(ur, rec.get("account"))
    alt_ems = list(rec.get("associated_alt_emails") or [])
    all_user_ems = ", ".join(dict.fromkeys([e for e in [primary_em, *alt_ems] if e])) or "(indirizzo destinatario)"
    attempts = int(rec.get("attempt_count") or 0)

    subj = f"Esercizio del diritto di opposizione al trattamento per marketing diretto (Art. 21 GDPR) - {sender_name}"
    body = (
        f"Spett.le {sender_name},\n\n"
        f"con la presente esercito formalmente il diritto di opposizione al trattamento dei miei dati personali "
        f"per finalità di invio di comunicazioni commerciali, newsletter o marketing diretto, ai sensi dell'Art. 21 "
        f"del Regolamento (UE) 2016/679 (GDPR).\n\n"
        f"Nonostante {attempts} precedenti richieste di disiscrizione, continuo a ricevere comunicazioni promozionali "
        f"sui seguenti indirizzi email: {all_user_ems}.\n\n"
        f"Vi invito pertanto a procedere immediatamente alla cancellazione definitiva dei suddetti indirizzi da tutte "
        f"le vostre liste di distribuzione e a darmi riscontro dell'avvenuta rimozione.\n\n"
        f"Cordiali saluti.\n"
    )

    msg = email.message.EmailMessage()
    msg["From"] = primary_em or "me@localhost"
    msg["To"] = sender_em
    msg["Subject"] = subj
    msg["X-Unsent"] = "1"
    msg.set_content(body, charset="utf-8")

    safe_dom = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(rec.get("sender_domain") or "mittente"))
    ts = _now_dt().strftime("%Y%m%d_%H%M%S")
    eml_path = bozze_dir / f"bozza_gdpr_art21_{safe_dom}_{ts}.eml"
    eml_path.write_bytes(msg.as_bytes())
    return {
        "ok": True,
        "eml_path": str(eml_path),
        "to": sender_em,
        "subject": subj,
        "message": f"Bozza di opposizione GDPR salvata (non inviata): {eml_path.name}",
    }


# ==============================================================================
# CLI
# ==============================================================================
def main(argv: Optional[List[str]] = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--user-root", default=None)
    common.add_argument("--json", action="store_true", dest="as_json")

    parser = argparse.ArgumentParser(description="Gestione proattiva disiscrizione mailing list.", parents=[common])
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", parents=[common])
    p_scan = sub.add_parser("scan-recent", parents=[common])
    p_scan.add_argument("--days", type=int, default=30)
    p_scan.add_argument("--max-messages", type=int, default=250)
    p_scan.add_argument("--account", default=None)

    sub.add_parser("digest-preview", parents=[common])

    p_run = sub.add_parser("run-approved", parents=[common])
    p_run.add_argument("--ids", default="")
    p_run.add_argument("--cleanup-old", action="store_true")

    p_rec = sub.add_parser("record-attempt", parents=[common])
    p_rec.add_argument("--id", type=int, required=True)
    p_rec.add_argument("--method", default="browser_agent")
    p_rec.add_argument("--outcome", required=True)
    p_rec.add_argument("--emails", default="")
    p_rec.add_argument("--detail", default="")

    p_gdpr = sub.add_parser("prepare-gdpr-draft", parents=[common])
    p_gdpr.add_argument("--id", type=int, required=True)

    args = parser.parse_args(argv)
    ur = _resolve_user_root(args.user_root)
    cfg = load_config(ur)
    store = MailingListStore(workspace_paths.get_mailing_lists_db(user_root=ur))

    if args.cmd == "status":
        res = {
            "ok": True,
            "enabled": cfg["enabled"],
            "config": cfg,
            "stats": store.get_stats(),
            "db_path": str(store.db_path),
        }
    elif args.cmd == "scan-recent":
        res = scan_recent_emails(ur, days=args.days, max_messages=args.max_messages, account=args.account)
    elif args.cmd == "digest-preview":
        pending = store.get_pending_for_digest()
        res = {"ok": True, "count": len(pending), "items": pending}
    elif args.cmd == "run-approved":
        ids = [int(x.strip()) for x in str(args.ids or "").split(",") if x.strip().isdigit()]
        res = execute_unsubscribe_batch(ur, list_ids=ids or None, cleanup_old_emails=args.cleanup_old)
    elif args.cmd == "record-attempt":
        ems = [e.strip() for e in str(args.emails or "").split(",") if e.strip()]
        updated = store.record_attempt(
            args.id,
            method=args.method,
            outcome=args.outcome,
            emails_used=ems,
            detail=args.detail,
            grace_period_days=int(cfg.get("grace_period_days") or 4),
            max_attempts=int(cfg.get("max_attempts") or 3),
        )
        res = {"ok": updated is not None, "record": updated}
    elif args.cmd == "prepare-gdpr-draft":
        res = prepare_gdpr_draft(ur, args.id)
    else:
        res = {"ok": False, "error": f"Comando non supportato: {args.cmd}"}

    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
