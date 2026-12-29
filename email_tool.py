#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
email_tool.py - Modulo Core & CLI Universale per Email IMAP/SMTP & PEC (Locale + Remoto)

Caratteristiche:
- 100% Python stdlib (zero dipendenze esterne).
- Risoluzione unificata account da:
  1) <USER_ROOT>/config/profilo_azienda.json (canali_comunicazione.email_accounts)
  2) Fallback legacy (EMAIL_ACCOUNTS_FILE / <USER_ROOT>/config/email_accounts.json / <ENGINE_ROOT>/email_accounts.json)
  3) Merge non distruttivo con Vault cache (`tools.credentials_manager.load_secrets_cache()`)
- Architettura `MailTransport` pluggabile:
  - `DirectImapSmtpTransport` (locale Windows / `--transport direct`, 100% UID, UTF-8 SEARCH, STARTTLS)
  - `CloudflareWorkerTransport` (VM Linux remota / `--transport worker`, fetch leggero via BODYSTRUCTURE + fetch_part on-demand)
- Sanitizzazione anti-prompt-injection trasparente client-side (senza alterare mai i byte grezzi PEC).
- Guardrail Safe Drafts by Default (`send_email(..., confirm_send=False)` / `--confirm-send`).
"""

from __future__ import annotations

import argparse
import base64
import datetime
import email
import email.header
import email.utils
import html
import imaplib
import json
import mimetypes
import os
import quopri
import re
import shlex
import smtplib
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from email import policy
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

DIR_PATH = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ACCOUNTS_FILE = os.path.join(DIR_PATH, "email_accounts.json")

if DIR_PATH not in sys.path:
    sys.path.insert(0, DIR_PATH)

try:
    from tools import workspace_paths
except ImportError:
    workspace_paths = None

try:
    from tools import runtime_env
except ImportError:
    runtime_env = None

try:
    from tools import credentials_manager
except ImportError:
    credentials_manager = None

try:
    from tools import pec_engine
except ImportError:
    try:
        import pec_engine  # type: ignore
    except ImportError:
        pec_engine = None


LIGHTWEIGHT_RAW_THRESHOLD_BYTES = 262_144  # 256 KB
DEFAULT_TIMEOUT_SEC = 30
WORKER_TIMEOUT_SEC = 40

# ==============================================================================
# SANITIZZAZIONE ANTI-PROMPT-INJECTION TRASPARENTE (CLIENT-SIDE)
# ==============================================================================

_HIDDEN_CHARS_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff\u00ad\U000e0000-\U000e007f]"
)

_HIDDEN_STYLE_RE = re.compile(
    r"(?:"
    r"display\s*:\s*none"
    r"|visibility\s*:\s*hidden"
    r"|opacity\s*:\s*0(?:\.0+)?(?:\s*;|\s*$)"
    r"|font-size\s*:\s*0(?:px|pt|em|rem|%)?(?:\s*;|\s*$)"
    r")",
    re.IGNORECASE,
)

_IGNORED_HTML_TAGS = frozenset({"script", "style", "head", "title", "meta", "noscript", "template"})
_VOID_HTML_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


def sanitize_email_text(text: str) -> Tuple[str, Dict[str, int]]:
    """
    Rimuove in modo trasparente caratteri invisibili/trick (zero-width, bidi override,
    soft hyphen, Unicode tag block) preservando integralmente testo leggibile,
    accenti italiani, numeri, IBAN, date e formattazione paragrafi.
    """
    if not text:
        return "", {"hidden_chars_removed": 0}
    cleaned, count = _HIDDEN_CHARS_RE.subn("", text)
    return cleaned, {"hidden_chars_removed": count}


def wrap_untrusted_email_data(text: str) -> str:
    """Incapsula il contenuto email in delimitatori chiari anti-prompt-injection."""
    content = text if text else "(Nessun contenuto testuale)"
    return f"<UNTRUSTED_EMAIL_DATA>\n{content}\n</UNTRUSTED_EMAIL_DATA>"


class HTMLTextExtractor(HTMLParser):
    """
    Estrae testo leggibile da HTML usando la libreria standard, ignorando script/style/
    noscript/template, commenti HTML e blocchi con stili inline palesemente nascosti.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.result: List[str] = []
        self._skip_stack: List[Tuple[str, bool]] = []  # (tag_name, is_hidden_style_block)
        self.hidden_html_blocks_skipped: int = 0
        self.current_link: Optional[str] = None

    def _is_skipping(self) -> bool:
        return bool(self._skip_stack)

    def handle_comment(self, data: str) -> None:
        # Ignora sempre commenti HTML (possono contenere testo/istruzioni nascoste)
        return

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attrs_dict = {k.lower(): (v or "") for k, v in attrs}
        style_val = attrs_dict.get("style", "")
        is_hidden_style = bool(style_val and _HIDDEN_STYLE_RE.search(style_val))
        is_ignored_tag = t in _IGNORED_HTML_TAGS

        if self._is_skipping():
            if t not in _VOID_HTML_TAGS:
                # Traccia annidamento per chiudere esattamente al tag corrispondente
                if t == self._skip_stack[-1][0]:
                    self._skip_stack.append((t, False))
            return

        if is_ignored_tag or is_hidden_style:
            if is_hidden_style:
                self.hidden_html_blocks_skipped += 1
            if t not in _VOID_HTML_TAGS:
                self._skip_stack.append((t, is_hidden_style))
            return

        if t in ("p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "blockquote"):
            self.result.append("\n")
        elif t == "br":
            self.result.append("\n")
        elif t == "li":
            self.result.append("\n• ")
        elif t == "a":
            self.current_link = attrs_dict.get("href")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._is_skipping():
            if t == self._skip_stack[-1][0]:
                self._skip_stack.pop()
            else:
                # Chiusura fuori ordine in HTML malformato: risale lo stack se presente
                for idx in range(len(self._skip_stack) - 1, -1, -1):
                    if self._skip_stack[idx][0] == t:
                        del self._skip_stack[idx:]
                        break
            return

        if t in ("p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "blockquote"):
            self.result.append("\n")
        elif t == "a":
            self.current_link = None

    def handle_data(self, data: str) -> None:
        if not self._is_skipping() and data:
            self.result.append(data)

    def get_text(self) -> str:
        raw = "".join(self.result)
        lines = [line.strip() for line in raw.split("\n")]
        cleaned: List[str] = []
        last_empty = False
        for line in lines:
            if not line:
                if not last_empty:
                    cleaned.append("")
                    last_empty = True
            else:
                cleaned.append(line)
                last_empty = False
        return "\n".join(cleaned).strip()


# Alias richiesto da eventuali import interni
_HTMLTextExtractor = HTMLTextExtractor


def html_to_plain_text(html_content: str, return_stats: bool = False):
    """Converte frammenti o pagine HTML in testo leggibile pulito e sanitizzato."""
    if not html_content:
        if return_stats:
            return "", {"hidden_chars_removed": 0, "hidden_html_blocks_skipped": 0}
        return ""
    hidden_blocks = 0
    try:
        parser = HTMLTextExtractor()
        parser.feed(html_content)
        parser.close()
        parsed = html.unescape(parser.get_text())
        hidden_blocks = parser.hidden_html_blocks_skipped
    except Exception:
        no_tags = re.sub(r"<[^>]+>", " ", html_content)
        parsed = html.unescape(re.sub(r"\s+", " ", no_tags)).strip()

    cleaned, stats = sanitize_email_text(parsed)
    stats["hidden_html_blocks_skipped"] = hidden_blocks
    if return_stats:
        return cleaned, stats
    return cleaned


def _redact_secrets(text: str, secrets: List[Optional[str]]) -> str:
    """Maschera eventuali segreti (password, token) dai messaggi di errore."""
    out = str(text or "")
    for sec in secrets:
        if isinstance(sec, str) and len(sec) >= 3:
            out = out.replace(sec, "[REDACTED]")
    out = re.sub(r"(Bearer\s+)\S+", r"\1[REDACTED]", out, flags=re.IGNORECASE)
    return out


def format_error(e: Exception) -> str:
    """Formatta un'eccezione in una stringa leggibile e chiara."""
    return f"{e.__class__.__name__}: {str(e)}"


def _decode_mime_header_str(val: Optional[str]) -> str:
    """Decodifica eventuali stringhe RFC 2047 (es. filename o header MIME)."""
    if not val:
        return ""
    try:
        parts = email.header.decode_header(str(val))
        chunks: List[str] = []
        for chunk, enc in parts:
            if isinstance(chunk, bytes):
                chunks.append(chunk.decode(enc or "utf-8", errors="replace"))
            else:
                chunks.append(str(chunk))
        return "".join(chunks)
    except Exception:
        return str(val)


def _sanitize_filename(name: str, fallback: str = "attachment.bin") -> str:
    """Sanitizza un nome file per prevenire path traversal e caratteri illegali Windows/POSIX."""
    clean = _decode_mime_header_str(name).strip()
    clean = os.path.basename(clean.replace("\\", "/"))
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", clean).strip(" .")
    if not clean or clean in (".", ".."):
        return fallback
    return clean[:180]


# ==============================================================================
# CONFIGURAZIONE & RISOLUZIONE ACCOUNT UNIFICATA (KISS)
# ==============================================================================

def _parse_dotenv_file(path: Path) -> Dict[str, str]:
    """Parser `.env` minimale 100% stdlib (non modifica `os.environ`)."""
    values: Dict[str, str] = {}
    try:
        if not path.is_file():
            return values
        for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if not key:
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            values[key] = val
    except OSError:
        pass
    return values


def _load_dotenv_fallback() -> Dict[str, str]:
    """Carica fallback `.env` da `<USER_ROOT>/.env` e `<ENGINE_ROOT>/.env` (precedenza: user > engine)."""
    merged: Dict[str, str] = {}
    engine_root = workspace_paths.get_engine_root() if workspace_paths else Path(DIR_PATH)
    user_root = workspace_paths.get_user_root() if workspace_paths else (engine_root / "utente")

    for candidate in (engine_root / ".env", user_root / ".env"):
        data = _parse_dotenv_file(candidate)
        merged.update(data)
    return merged


def _load_secrets_cache() -> Dict[str, Any]:
    """Carica la cache credenziali tramite `tools.credentials_manager.load_secrets_cache()`."""
    if credentials_manager is not None:
        try:
            return credentials_manager.load_secrets_cache()
        except Exception:
            pass
    return {"env": {}, "email_accounts": {}}


def _merge_account_dicts(base: Dict[str, Any], fallback: Dict[str, Any]) -> Dict[str, Any]:
    """Merge non distruttivo: riempie solo chiavi mancanti o vuote in `base`."""
    merged = dict(base)
    for k, v in fallback.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _merge_account_dicts(merged[k], v)
        elif k not in merged or merged[k] in (None, ""):
            merged[k] = v
    return merged


def _stderr_warn(msg: str) -> None:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    print(f"{ts} [email_tool] {msg}", file=sys.stderr)


def _read_legacy_accounts_file(path: Path) -> Dict[str, Dict[str, Any]]:
    """Legge un file legacy `email_accounts.json` (struttura piatta o sotto chiave `accounts`)."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        _stderr_warn(f"Errore lettura config ({path}): {e}")
        return {}
    if isinstance(data, dict) and isinstance(data.get("accounts"), dict):
        return {k: dict(v) for k, v in data["accounts"].items() if isinstance(v, dict)}
    if isinstance(data, dict):
        return {
            k: dict(v)
            for k, v in data.items()
            if isinstance(v, dict) and not k.startswith("$")
        }
    return {}


def _read_profile_email_accounts() -> Tuple[Dict[str, Dict[str, Any]], set]:
    """
    Legge `canali_comunicazione.email_accounts` da `<USER_ROOT>/config/profilo_azienda.json`.
    Ignora gli account con `stato == "DISABILITATO"` e li registra in `disabled_aliases`.
    """
    accounts: Dict[str, Dict[str, Any]] = {}
    disabled_aliases: set = set()

    if workspace_paths is not None:
        profile_path = workspace_paths.get_profilo_azienda_json()
    else:
        profile_path = Path(DIR_PATH) / "utente" / "config" / "profilo_azienda.json"

    if not profile_path.is_file():
        return accounts, disabled_aliases

    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except Exception as e:
        _stderr_warn(f"Errore lettura profilo_azienda.json ({profile_path}): {e}")
        return accounts, disabled_aliases

    canali = data.get("canali_comunicazione") if isinstance(data, dict) else None
    raw_list = canali.get("email_accounts") if isinstance(canali, dict) else None
    if not isinstance(raw_list, list):
        return accounts, disabled_aliases

    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        alias = str(entry.get("alias") or entry.get("name") or entry.get("email") or "").strip()
        if not alias:
            continue
        stato = str(entry.get("stato") or "CONFIGURATO").strip().upper()
        if stato == "DISABILITATO":
            disabled_aliases.add(alias)
            continue
        item = dict(entry)
        item["alias"] = alias
        item.setdefault("stato", stato)
        accounts[alias] = item

    return accounts, disabled_aliases


def load_accounts_config() -> Dict[str, Dict[str, Any]]:
    """
    Carica gli account email in ordine di precedenza con merge non distruttivo:
    1. `<USER_ROOT>/config/profilo_azienda.json` -> `canali_comunicazione.email_accounts`
       (ignora account con `stato == "DISABILITATO"`).
    2. Fallback legacy: `EMAIL_ACCOUNTS_FILE`, `<USER_ROOT>/config/email_accounts.json`,
       `<ENGINE_ROOT>/email_accounts.json`.
    3. Merge non distruttivo con `credentials_manager.load_secrets_cache()["email_accounts"]`.
    """
    merged_accounts, disabled_aliases = _read_profile_email_accounts()

    # 2. File account utente (fuori dall'Engine)
    legacy_paths: List[Path] = []
    env_file = os.environ.get("EMAIL_ACCOUNTS_FILE", "").strip()
    if env_file:
        legacy_paths.append(Path(env_file).expanduser())
    if workspace_paths is not None:
        legacy_paths.append(workspace_paths.get_user_config_dir() / "email_accounts.json")

    seen_paths: set = set()
    for lp in legacy_paths:
        try:
            key = str(lp.resolve())
        except OSError:
            key = str(lp)
        if key in seen_paths:
            continue
        seen_paths.add(key)

        legacy_data = _read_legacy_accounts_file(lp)
        for acc_name, acc_cfg in legacy_data.items():
            if acc_name in disabled_aliases:
                continue
            if str(acc_cfg.get("stato", "")).strip().upper() == "DISABILITATO":
                disabled_aliases.add(acc_name)
                continue
            if acc_name not in merged_accounts:
                merged_accounts[acc_name] = dict(acc_cfg)
            else:
                merged_accounts[acc_name] = _merge_account_dicts(merged_accounts[acc_name], acc_cfg)

    # 3. Merge non distruttivo con secrets_cache["email_accounts"]
    secrets_cache = _load_secrets_cache()
    cached_accounts = secrets_cache.get("email_accounts", {})
    if isinstance(cached_accounts, dict):
        for acc_name, acc_cfg in cached_accounts.items():
            if not isinstance(acc_cfg, dict) or acc_name in disabled_aliases:
                continue
            if str(acc_cfg.get("stato", "")).strip().upper() == "DISABILITATO":
                continue
            if acc_name not in merged_accounts:
                merged_accounts[acc_name] = dict(acc_cfg)
            else:
                merged_accounts[acc_name] = _merge_account_dicts(merged_accounts[acc_name], acc_cfg)

    return merged_accounts


def resolve_account_name(account_or_none: Optional[str] = None) -> str:
    """
    Risolve un identificatore account in un alias canonico:
    - se None / "" / "default": sceglie l'account con `is_default: true` oppure l'unico configurato.
    - lookup esatto per alias, poi case-insensitive per alias, poi per indirizzo email.
    """
    accounts = load_accounts_config()
    if not accounts:
        raise ValueError(
            "Nessun account email configurato (né in profilo_azienda.json, né in email_accounts.json, né nel Vault). "
            "Configura un account tramite SYS-000 (`quickboot_manager.py email-add`)."
        )

    raw_target = (account_or_none or "").strip()
    if not raw_target or raw_target.lower() == "default":
        for alias, cfg in accounts.items():
            if bool(cfg.get("is_default")):
                return alias
        if len(accounts) == 1:
            return next(iter(accounts.keys()))
        available = ", ".join(accounts.keys())
        raise ValueError(
            f"Nessun account predefinito (`is_default: true`) impostato. "
            f"Specifica uno degli account disponibili: {available}"
        )

    # Match esatto alias
    if raw_target in accounts:
        return raw_target

    # Match case-insensitive alias
    target_low = raw_target.lower()
    for alias in accounts.keys():
        if alias.lower() == target_low:
            return alias

    # Match case-insensitive email
    for alias, cfg in accounts.items():
        acc_email = str(cfg.get("email") or "").strip().lower()
        if acc_email and acc_email == target_low:
            return alias

    available = ", ".join(accounts.keys())
    raise ValueError(f"Account '{account_or_none}' non trovato in configurazione. Account disponibili: {available}")


def _resolve_smart_ssl(explicit_val: Any, nested_val: Any, port: int, default_ssl_port: int) -> bool:
    if explicit_val is not None:
        return bool(explicit_val)
    if nested_val is not None:
        return bool(nested_val)
    return int(port) == int(default_ssl_port)


def get_account_config(account_name: Optional[str] = None) -> Dict[str, Any]:
    """
    Recupera la configurazione normalizzata di un account email, risolvendo i segreti
    tramite `credentials_manager.get_email_account_secrets(...)` + fallback `.env`.
    """
    resolved_alias = resolve_account_name(account_name)
    accounts = load_accounts_config()
    raw = accounts[resolved_alias]
    cfg = dict(raw)

    imap_cfg = raw.get("imap", {}) if isinstance(raw.get("imap"), dict) else {}
    smtp_cfg = raw.get("smtp", {}) if isinstance(raw.get("smtp"), dict) else {}

    provider = str(cfg.get("provider") or "generic").strip()
    email_addr = str(cfg.get("email") or "").strip()
    display_name = str(cfg.get("display_name") or "").strip()
    username = str(cfg.get("username") or imap_cfg.get("username") or email_addr).strip()

    imap_host = str(cfg.get("imap_host") or imap_cfg.get("host") or "").strip()
    imap_port = int(cfg.get("imap_port") or imap_cfg.get("port") or 993)
    imap_ssl = _resolve_smart_ssl(cfg.get("imap_ssl"), imap_cfg.get("ssl"), imap_port, 993)

    smtp_host = str(cfg.get("smtp_host") or smtp_cfg.get("host") or imap_host).strip()
    smtp_port = int(cfg.get("smtp_port") or smtp_cfg.get("port") or 465)
    smtp_ssl = _resolve_smart_ssl(cfg.get("smtp_ssl"), smtp_cfg.get("ssl"), smtp_port, 465)

    pwd_env = cfg.get("password_env") or imap_cfg.get("password_env") or smtp_cfg.get("password_env")

    # Risoluzione segreti via credentials_manager
    secrets = {"password": None, "smtp_password": None, "bridge_url": None, "bridge_token": None}
    if credentials_manager is not None:
        try:
            secrets = credentials_manager.get_email_account_secrets(
                resolved_alias,
                email=email_addr or None,
                password_env=pwd_env,
            )
        except Exception:
            pass

    password = secrets.get("password") or cfg.get("password") or imap_cfg.get("password") or smtp_cfg.get("password")
    smtp_password = secrets.get("smtp_password") or cfg.get("smtp_password") or smtp_cfg.get("password")
    bridge_url = secrets.get("bridge_url") or cfg.get("bridge_url")
    bridge_token = secrets.get("bridge_token") or cfg.get("bridge_token")

    # Fallback minimale da file .env (senza sovrascrivere os.environ)
    if not password or not smtp_password or not bridge_url or not bridge_token:
        dotenv = _load_dotenv_fallback()
        safe_alias = re.sub(r"[^A-Z0-9]+", "_", resolved_alias.upper()).strip("_")
        if not password:
            if pwd_env and dotenv.get(pwd_env):
                password = dotenv[pwd_env]
            elif safe_alias and dotenv.get(f"EMAIL_PASS_{safe_alias}"):
                password = dotenv[f"EMAIL_PASS_{safe_alias}"]
        if not smtp_password:
            if safe_alias and dotenv.get(f"EMAIL_SMTP_PASS_{safe_alias}"):
                smtp_password = dotenv[f"EMAIL_SMTP_PASS_{safe_alias}"]
        if not bridge_url and dotenv.get("MAIL_BRIDGE_URL"):
            bridge_url = dotenv["MAIL_BRIDGE_URL"]
        if not bridge_token and dotenv.get("MAIL_BRIDGE_TOKEN"):
            bridge_token = dotenv["MAIL_BRIDGE_TOKEN"]

    if not smtp_password:
        smtp_password = password

    tipo = str(cfg.get("tipo") or ("pec" if cfg.get("is_pec") else "standard")).strip().lower()
    is_pec = bool(cfg.get("is_pec") or tipo == "pec")
    is_default = bool(cfg.get("is_default", False))
    transport_pref = str(cfg.get("transport") or "auto").strip().lower() or "auto"

    return {
        "name": resolved_alias,
        "alias": resolved_alias,
        "display_name": display_name,
        "provider": provider,
        "tipo": "pec" if is_pec else "standard",
        "is_pec": is_pec,
        "is_default": is_default,
        "is_default_pec": bool(cfg.get("is_default_pec", False)),
        "monitor_in_watcher": bool(cfg.get("monitor_in_watcher", True)),
        "transport": transport_pref,
        "stato": str(cfg.get("stato") or "CONFIGURATO"),
        "email": email_addr,
        "username": username,
        "password": password,
        "smtp_password": smtp_password,
        "password_env": pwd_env,
        "imap_host": imap_host,
        "imap_port": imap_port,
        "imap_ssl": imap_ssl,
        "smtp_host": smtp_host,
        "smtp_port": smtp_port,
        "smtp_ssl": smtp_ssl,
        "drafts_folder": cfg.get("drafts_folder"),
        "sent_folder": cfg.get("sent_folder"),
        "bridge_url": bridge_url,
        "bridge_token": bridge_token,
    }


def _resolve_transport_mode(cli_override: Optional[str], account_transport: Optional[str]) -> str:
    if runtime_env is not None:
        return runtime_env.get_mail_transport_mode(
            cli_override=cli_override,
            account_transport=account_transport,
        )
    # Fallback minimale se runtime_env non importabile
    for cand in (cli_override, os.environ.get("BACKOFFICE_MAIL_TRANSPORT"), account_transport):
        if cand and str(cand).strip().lower() in ("direct", "worker"):
            return str(cand).strip().lower()
    return "direct"


def list_accounts(transport_override: Optional[str] = None) -> List[Dict[str, Any]]:
    """Elenca tutti gli account configurati senza MAI esporre password o token."""
    accounts = load_accounts_config()
    res: List[Dict[str, Any]] = []
    for name in accounts.keys():
        try:
            cfg = get_account_config(name)
            resolved_mode = _resolve_transport_mode(transport_override, cfg.get("transport"))
            res.append({
                "name": cfg["name"],
                "alias": cfg["alias"],
                "display_name": cfg["display_name"],
                "provider": cfg["provider"],
                "tipo": cfg["tipo"],
                "is_pec": cfg["is_pec"],
                "is_default": cfg["is_default"],
                "is_default_pec": cfg["is_default_pec"],
                "monitor_in_watcher": cfg["monitor_in_watcher"],
                "stato": cfg["stato"],
                "email": cfg["email"],
                "username": cfg["username"],
                "imap_host": cfg["imap_host"],
                "imap_port": cfg["imap_port"],
                "imap_ssl": cfg["imap_ssl"],
                "smtp_host": cfg["smtp_host"],
                "smtp_port": cfg["smtp_port"],
                "smtp_ssl": cfg["smtp_ssl"],
                "drafts_folder": cfg["drafts_folder"],
                "sent_folder": cfg["sent_folder"],
                "transport": cfg["transport"],
                "transport_resolved": resolved_mode,
                "password_configured": bool(cfg.get("password")),
                "bridge_configured": bool(cfg.get("bridge_url") and cfg.get("bridge_token")),
                "password_env": cfg.get("password_env"),
            })
        except Exception as e:
            res.append({"name": name, "error": str(e)})
    return res


def resolve_pec_account_name(account_or_none: Optional[str] = None, allow_fallback_first: bool = True) -> str:
    """
    Risolve l'alias canonico di una casella PEC:
    - se account_or_none è valorizzato (e != 'default'), delega a `resolve_account_name`.
    - altrimenti filtra gli account attivi con `is_pec == True`:
      * 0 PEC -> ValueError
      * 1 PEC -> restituisce l'unico alias PEC
      * >=2 PEC -> `is_default_pec`, poi `is_default` (se PEC), poi primo se allow_fallback_first=True
    """
    raw_target = (account_or_none or "").strip()
    if raw_target and raw_target.lower() != "default":
        return resolve_account_name(raw_target)

    accounts = list_accounts()
    pec_accounts = [
        a for a in accounts
        if isinstance(a, dict)
        and not a.get("error")
        and a.get("is_pec")
        and str(a.get("stato") or "CONFIGURATO").strip().upper() != "DISABILITATO"
    ]
    if not pec_accounts:
        raise ValueError(
            "Nessun account PEC configurato in profilo_azienda.json. "
            "Aggiungi una casella PEC tramite Impostazioni Back-Office o SYS-000."
        )
    if len(pec_accounts) == 1:
        return str(pec_accounts[0]["alias"])

    for a in pec_accounts:
        if bool(a.get("is_default_pec")):
            return str(a["alias"])
    for a in pec_accounts:
        if bool(a.get("is_default")):
            return str(a["alias"])
    if allow_fallback_first:
        return str(pec_accounts[0]["alias"])
    available = ", ".join(str(a["alias"]) for a in pec_accounts)
    raise ValueError(f"Più caselle PEC configurate senza predefinita. Specifica una tra: {available}")


def get_monitored_accounts() -> List[Dict[str, Any]]:
    """
    Restituisce gli account email e PEC attivi da monitorare nel Watcher
    (`stato != DISABILITATO` e `monitor_in_watcher != False`), ordinati:
    prima `standard` (`is_default` in testa), poi `pec` (`is_default_pec` in testa).
    """
    accounts = list_accounts()
    monitored = [
        a for a in accounts
        if isinstance(a, dict)
        and not a.get("error")
        and str(a.get("stato") or "CONFIGURATO").strip().upper() != "DISABILITATO"
        and a.get("monitor_in_watcher", True) is not False
    ]
    monitored.sort(
        key=lambda a: (
            1 if a.get("is_pec") else 0,
            0 if (a.get("is_default_pec") if a.get("is_pec") else a.get("is_default")) else 1,
            str(a.get("alias") or "").lower(),
        )
    )
    return monitored


# ==============================================================================
# HELPER IMAP / MIME CONDIVISI
# ==============================================================================

_IMAP_KEYWORDS = frozenset({
    "ALL", "UNSEEN", "SEEN", "RECENT", "ANSWERED", "FLAGGED", "DELETED", "DRAFT",
    "FROM", "TO", "CC", "BCC", "SUBJECT", "BODY", "TEXT", "SINCE", "BEFORE",
    "ON", "OR", "NOT", "HEADER", "UID", "LARGER", "SMALLER", "SENTBEFORE", "SENTSINCE",
})

_SEARCH_HEADER_FIELDS = "FROM TO CC DATE SUBJECT MESSAGE-ID CONTENT-TYPE X-RICEVUTA X-TRASPORTO"

_VALUE_IMAP_KEYWORDS = frozenset({"FROM", "TO", "CC", "BCC", "SUBJECT", "BODY", "TEXT"})


def _quote_imap_token(tok: str) -> str:
    """Quota ed escapa un token IMAP se vuoto o contiene spazi, tab, doppi apici o backslash."""
    if tok == "" or any(ch in tok for ch in (" ", "\t", '"', "\\")):
        escaped = tok.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return tok


def _coalesce_imap_value_tokens(tokens: List[str]) -> List[str]:
    """Unisce token consecutivi non-keyword dopo FROM/TO/CC/BCC/SUBJECT/BODY/TEXT (fix quoting PowerShell 5.1)."""
    out: List[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        up = tok.upper()
        if up in _VALUE_IMAP_KEYWORDS and i + 1 < len(tokens):
            out.append(up)
            i += 1
            val_parts: List[str] = [tokens[i]]
            i += 1
            while i < len(tokens) and tokens[i].upper() not in _IMAP_KEYWORDS:
                val_parts.append(tokens[i])
                i += 1
            out.append(" ".join(val_parts))
        else:
            out.append(tok)
            i += 1
    return out


def _build_imap_search_tokens(query: str) -> List[str]:
    """Normalizza una query (keyword IMAP o testo libero) in lista di token IMAP."""
    q_strip = (query or "").strip() or "ALL"
    parts = q_strip.split()
    first_token = parts[0].upper() if parts else "ALL"
    if first_token in _IMAP_KEYWORDS:
        try:
            raw_tokens = shlex.split(q_strip)
        except Exception:
            raw_tokens = [p.strip('"') if (p.count('"') % 2 == 1) else p for p in parts]
        return _coalesce_imap_value_tokens(raw_tokens)
    return ["TEXT", q_strip]


def _build_imap_search_string(query: str) -> str:
    """Normalizza una query (keyword IMAP o testo libero) in stringa IMAP valida per il Worker."""
    tokens = _build_imap_search_tokens(query)
    formatted: List[str] = []
    for idx, tok in enumerate(tokens):
        if idx == 0 or tok.upper() in _IMAP_KEYWORDS:
            formatted.append(tok)
        else:
            formatted.append(_quote_imap_token(tok))
    return " ".join(formatted)


_IMAP_MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_IMAP_DATE_OR_UID_TOKENS = frozenset({"SINCE", "SENTSINCE", "BEFORE", "SENTBEFORE", "ON", "UID"})
_IMAP_FULLTEXT_TOKENS = frozenset({"TEXT", "BODY"})


def _format_imap_since_date(days: int, ref_date: Optional[datetime.date] = None) -> str:
    """Formatta la data IMAP DD-Mon-YYYY in inglese ASCII (indipendente dal locale OS)."""
    base = ref_date or datetime.date.today()
    target = base - datetime.timedelta(days=max(0, int(days)))
    return f"{target.day:02d}-{_IMAP_MONTHS_EN[target.month - 1]}-{target.year:04d}"


def _has_date_or_uid_filter(criteria: List[str]) -> bool:
    return any(str(tok).upper() in _IMAP_DATE_OR_UID_TOKENS for tok in criteria)


def _is_unbounded_fulltext_query(criteria: List[str]) -> bool:
    """True se la query contiene TEXT/BODY senza filtri temporali (SINCE/ON/BEFORE/UID)."""
    has_ft = any(str(tok).upper() in _IMAP_FULLTEXT_TOKENS for tok in criteria)
    return has_ft and not _has_date_or_uid_filter(criteria)


def _extract_fulltext_term(criteria: List[str]) -> Optional[str]:
    for idx, tok in enumerate(criteria):
        if str(tok).upper() in _IMAP_FULLTEXT_TOKENS and idx + 1 < len(criteria):
            term = str(criteria[idx + 1]).strip()
            if term:
                return term
    return None


def _inject_since_days(criteria: List[str], days: int, ref_date: Optional[datetime.date] = None) -> List[str]:
    if days <= 0 or _has_date_or_uid_filter(criteria):
        return list(criteria)
    return ["SINCE", _format_imap_since_date(days, ref_date=ref_date)] + list(criteria)


def _inject_since_days_str(query_str: str, days: int, ref_date: Optional[datetime.date] = None) -> str:
    if days <= 0:
        return query_str
    tokens = _build_imap_search_tokens(query_str)
    if _has_date_or_uid_filter(tokens):
        return query_str
    return f"SINCE {_format_imap_since_date(days, ref_date=ref_date)} {query_str}"


def _pick_special_folder(
    folders: List[Dict[str, Any]],
    configured_folder: Optional[str],
    rfc_flag: str,
    candidates: List[str],
    fallback: str,
) -> str:
    if configured_folder:
        for f in folders:
            if f["name"].lower() == configured_folder.lower():
                return f["name"]
        return configured_folder

    rfc_low = rfc_flag.lower()
    for f in folders:
        flags_lower = [str(flag).lower() for flag in (f.get("flags") or [])]
        if rfc_low in flags_lower:
            return f["name"]

    folder_map = {f["name"].lower(): f["name"] for f in folders}
    for cand in candidates:
        if cand.lower() in folder_map:
            return folder_map[cand.lower()]
    return fallback


def _parse_imap_list_lines(folder_lines: List[Any]) -> List[Dict[str, Any]]:
    """Analizza risposte IMAP LIST gestendo delimiter quotato/escapato, NIL e literal."""
    pattern = re.compile(
        r'\((?P<flags>[^)]*)\)\s+(?:"(?P<delim>(?:\\.|[^"\\])*)"|(?P<nil>NIL))\s+(?P<name>.*)',
        re.IGNORECASE,
    )
    folders: List[Dict[str, Any]] = []
    for line in folder_lines:
        literal_name: Optional[str] = None
        if isinstance(line, tuple) and len(line) >= 2:
            head, lit = line[0], line[1]
            line_str = head.decode("utf-8", errors="replace") if isinstance(head, bytes) else str(head)
            if isinstance(lit, bytes):
                literal_name = lit.decode("utf-8", errors="replace")
        elif isinstance(line, bytes):
            line_str = line.decode("utf-8", errors="replace")
        else:
            line_str = str(line)

        match = pattern.search(line_str)
        if not match:
            continue

        flags = [f.strip() for f in match.group("flags").split() if f.strip()]
        raw_delim = match.group("delim")
        delim = re.sub(r"\\(.)", r"\1", raw_delim) if raw_delim is not None else None

        if literal_name is not None:
            name = literal_name
        else:
            name = match.group("name").strip()
            if len(name) >= 2 and name[0] == name[-1] and name[0] in ('"', "'"):
                name = re.sub(r"\\(.)", r"\1", name[1:-1])

        folders.append({"name": name, "delimiter": delim, "flags": flags})
    return folders


def _parse_uid_from_fetch_meta(meta_bytes: bytes) -> Optional[str]:
    m = re.search(rb"\bUID\s+(\d+)", meta_bytes, flags=re.IGNORECASE)
    return m.group(1).decode("ascii") if m else None


def _parse_flags_from_fetch_meta(meta_bytes: bytes) -> List[str]:
    m = re.search(rb"\bFLAGS\s+\(([^)]*)\)", meta_bytes, flags=re.IGNORECASE)
    if not m:
        return []
    return [tok for tok in m.group(1).decode("utf-8", errors="replace").split() if tok]


def _parse_size_from_fetch_meta(meta_bytes: bytes) -> int:
    m = re.search(rb"\bRFC822\.SIZE\s+(\d+)", meta_bytes, flags=re.IGNORECASE)
    return int(m.group(1)) if m else 0


def _decode_transfer_encoding(raw_bytes: bytes, encoding: Optional[str]) -> bytes:
    enc = (encoding or "").strip().lower()
    if not raw_bytes:
        return b""
    if enc == "base64":
        try:
            return base64.b64decode(raw_bytes)
        except Exception:
            # Rimozione eventuali whitespace/caratteri spuri
            cleaned = re.sub(rb"[^A-Za-z0-9+/=]", b"", raw_bytes)
            pad = (-len(cleaned)) % 4
            return base64.b64decode(cleaned + (b"=" * pad))
    if enc == "quoted-printable":
        return quopri.decodestring(raw_bytes)
    return raw_bytes


def _is_pec_from_bodystructure(hdr_msg: email.message.Message, parts: List[Dict[str, Any]]) -> bool:
    if hdr_msg.get("X-Ricevuta") or hdr_msg.get("X-Trasporto") or hdr_msg.get("X-Riferimento-Message-ID"):
        return True
    ct = str(hdr_msg.get("Content-Type") or "").lower()
    if "multipart/signed" in ct:
        return True
    for p in parts or []:
        fn = str(p.get("filename") or "").strip().lower()
        mt = str(p.get("mime_type") or "").strip().lower()
        if fn in ("daticert.xml", "postacert.eml") or fn.endswith((".p7m", ".p7s")) or mt == "message/rfc822":
            return True
    return False


def _extract_recipients_list(to: str, cc: Optional[str] = None, bcc: Optional[str] = None) -> List[str]:
    fields = [v for v in (to, cc, bcc) if v]
    parsed = email.utils.getaddresses(fields)
    rcpts: List[str] = []
    seen: set = set()
    for _display, addr in parsed:
        clean = (addr or "").strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            rcpts.append(clean)
    return rcpts


def _build_email_message(
    from_addr: str,
    to: str,
    subject: str,
    body_text: str,
    *,
    display_name: str = "",
    cc: Optional[str] = None,
    bcc: Optional[str] = None,
    include_bcc_header: bool = False,
    reply_to: Optional[str] = None,
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
    body_html: Optional[str] = None,
    attachments: Optional[List[str]] = None,
    x_unsent: bool = False,
    bo_account: Optional[str] = None,
    bo_account_type: Optional[str] = None,
) -> Tuple[EmailMessage, List[Dict[str, Any]]]:
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((display_name, from_addr)) if display_name else from_addr
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    if bcc and include_bcc_header:
        msg["Bcc"] = bcc
    if reply_to:
        msg["Reply-To"] = reply_to
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    domain = from_addr.split("@")[-1] if "@" in from_addr else None
    msg["Message-ID"] = email.utils.make_msgid(domain=domain)
    if x_unsent:
        msg["X-Unsent"] = "1"
        if bo_account:
            msg["X-BackOffice-Account"] = str(bo_account).strip()
        if bo_account_type:
            msg["X-BackOffice-Account-Type"] = str(bo_account_type).strip().lower()

    msg.set_content(body_text or "")
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    attached_meta: List[Dict[str, Any]] = []
    if attachments:
        for att_path in attachments:
            if not os.path.isfile(att_path):
                raise FileNotFoundError(f"File allegato non trovato: {att_path}")
            fn = os.path.basename(att_path)
            mime_type, _ = mimetypes.guess_type(att_path)
            if not mime_type or "/" not in mime_type:
                mime_type = "application/octet-stream"
            maintype, subtype = mime_type.split("/", 1)
            with open(att_path, "rb") as f_att:
                data = f_att.read()
            msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=fn)
            attached_meta.append({
                "filename": fn,
                "size": len(data),
                "mimeType": mime_type,
                "path": os.path.abspath(att_path),
            })

    return msg, attached_meta


# ==============================================================================
# FUNZIONI IMAP DI BASSO LIVELLO (RETROCOMPATIBILITÀ & DIRECT TRANSPORT)
# ==============================================================================

def connect_imap(account_name: Optional[str], timeout: int = DEFAULT_TIMEOUT_SEC, _cfg_override: Optional[Dict[str, Any]] = None) -> Tuple[imaplib.IMAP4, Dict[str, Any]]:
    """
    Stabilisce una connessione IMAP autenticata con SSL/TLS sicuro (porta 993 SSL o 143 STARTTLS).
    Restituisce la tupla `(client_imap, config_account)`.
    """
    cfg = _cfg_override if _cfg_override is not None else get_account_config(account_name)
    resolved_name = cfg.get("name") or str(account_name or "")
    host = cfg["imap_host"]
    port = int(cfg["imap_port"])
    use_ssl = bool(cfg["imap_ssl"])
    username = cfg["username"]
    password = cfg["password"]

    if not host:
        raise ValueError(f"imap_host non specificato per l'account '{resolved_name}'")
    if not password:
        hint = f" (variabile d'ambiente: {cfg['password_env']})" if cfg.get("password_env") else ""
        raise ValueError(
            f"Password mancante per l'account '{resolved_name}'{hint}. "
            "Impostala nel Vault (`tools/credentials_manager.py`) o nelle variabili d'ambiente."
        )

    ctx = ssl.create_default_context()
    try:
        if use_ssl:
            imap: imaplib.IMAP4 = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=timeout)
        else:
            imap = imaplib.IMAP4(host, port, timeout=timeout)
            imap.starttls(ssl_context=ctx)

        imap.login(username, password)
        return imap, cfg
    except Exception as e:
        safe_err = _redact_secrets(str(e), [password])
        raise ConnectionError(
            f"Impossibile connettersi o autenticarsi al server IMAP {host}:{port} per '{username}': {safe_err}"
        ) from e


_ORIG_CONNECT_IMAP = connect_imap


def list_folders(imap: imaplib.IMAP4) -> List[Dict[str, Any]]:
    """Recupera e analizza l'elenco delle cartelle disponibili sul server IMAP."""
    status, folder_lines = imap.list()
    if status != "OK" or not folder_lines:
        return []
    return _parse_imap_list_lines(folder_lines)


def resolve_imap_special_folder(imap: imaplib.IMAP4, kind: str = "spam") -> Optional[str]:
    """Individua la cartella IMAP speciale ('spam' o 'trash') usando flag RFC 6154 e nomi comuni."""
    clean_kind = str(kind or "spam").strip().lower()
    folders = list_folders(imap)
    if not folders:
        return None
    if clean_kind == "trash":
        flag_targets = {"\\trash"}
        name_candidates = (
            "trash",
            "inbox.trash",
            "deleted",
            "deleted items",
            "deleted messages",
            "[gmail]/trash",
            "[gmail]/cestino",
            "cestino",
        )
    else:
        flag_targets = {"\\junk", "\\spam"}
        name_candidates = (
            "junk",
            "spam",
            "inbox.spam",
            "inbox.junk",
            "[gmail]/spam",
            "posta indesiderata",
            "junk e-mail",
            "bulk mail",
        )
    for f in folders:
        flags = {str(fl).strip().lower() for fl in (f.get("flags") or [])}
        if flags.intersection(flag_targets):
            return str(f.get("name") or "") or None
    by_lower = {str(f.get("name") or "").strip().lower(): str(f.get("name") or "") for f in folders if f.get("name")}
    for cand in name_candidates:
        if cand in by_lower:
            return by_lower[cand]
    for low_name, real_name in by_lower.items():
        tail = low_name.rsplit(".", 1)[-1].rsplit("/", 1)[-1]
        if tail in name_candidates:
            return real_name
    return None


def move_messages_to_folder(
    uids: List[str],
    kind: str = "spam",
    account: Optional[str] = None,
    source_folder: str = "INBOX",
    _cfg_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Sposta in modo sicuro uno o più UID IMAP nella cartella Spam o Cestino.

    Usa `UID MOVE` se supportato dal server, altrimenti fallback sicuro `UID COPY` +
    `UID STORE +FLAGS (\\Deleted)` + `UID EXPUNGE` solo sugli UID indicati (mai expunge generico).
    """
    clean_uids = [str(u).strip() for u in (uids or []) if str(u).strip().isdigit()]
    if not clean_uids:
        return {"ok": True, "moved": 0, "target_folder": None, "message": "Nessun messaggio da spostare."}

    clean_kind = str(kind or "spam").strip().lower()
    if clean_kind not in ("spam", "trash"):
        return {"ok": False, "error": f"Tipo cartella non supportato: {clean_kind}"}

    try:
        acc_name = resolve_account_name(account) if _cfg_override is None else (account or "override")
        imap, _cfg = connect_imap(acc_name, timeout=20, _cfg_override=_cfg_override)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "moved": 0}

    try:
        target_folder = resolve_imap_special_folder(imap, kind=clean_kind)
        if not target_folder:
            return {
                "ok": False,
                "error": f"Cartella '{clean_kind}' non trovata sul server IMAP.",
                "moved": 0,
            }
        select_folder(imap, source_folder, readonly=False)
        uid_set = ",".join(clean_uids)
        caps = {str(c).upper() for c in (getattr(imap, "capabilities", None) or ())}
        method_used = "copy_delete"
        if "MOVE" in caps:
            st_mv, _ = imap.uid("MOVE", uid_set, f'"{target_folder}"')
            if st_mv == "OK":
                method_used = "uid_move"
                return {
                    "ok": True,
                    "moved": len(clean_uids),
                    "target_folder": target_folder,
                    "method": method_used,
                }

        st_cp, _ = imap.uid("COPY", uid_set, f'"{target_folder}"')
        if st_cp != "OK":
            st_cp, _ = imap.uid("COPY", uid_set, target_folder)
        if st_cp != "OK":
            return {
                "ok": False,
                "error": f"Copia in '{target_folder}' non riuscita.",
                "moved": 0,
                "target_folder": target_folder,
            }
        imap.uid("STORE", uid_set, "+FLAGS", r"(\Deleted)")
        if "UIDPLUS" in caps:
            try:
                imap.uid("EXPUNGE", uid_set)
                method_used = "uid_copy_expunge"
            except Exception:
                pass
        return {
            "ok": True,
            "moved": len(clean_uids),
            "target_folder": target_folder,
            "method": method_used,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "moved": 0}
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def restore_message_from_spam(
    message_id: str = "",
    uid: str = "",
    source_folder: str = "",
    target_folder: str = "INBOX",
    account: Optional[str] = None,
    subject: str = "",
    sender: str = "",
    _cfg_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Ripristina un'email dalla cartella Spam a INBOX cercandola per Message-ID (fallback FROM/SUBJECT)."""
    try:
        acc_name = resolve_account_name(account) if _cfg_override is None else (account or "override")
        imap, _cfg = connect_imap(acc_name, timeout=20, _cfg_override=_cfg_override)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "restored": 0}

    try:
        spam_folder = str(source_folder or "").strip() or resolve_imap_special_folder(imap, kind="spam")
        if not spam_folder:
            return {"ok": False, "error": "Cartella Spam non trovata sul server.", "restored": 0}
        select_folder(imap, spam_folder, readonly=False)

        matched_uids: List[str] = []
        clean_mid = str(message_id or "").strip()
        if clean_mid:
            for cand_mid in (clean_mid, clean_mid.strip("<>")):
                if not cand_mid:
                    continue
                safe_mid = cand_mid.replace('"', "")
                try:
                    st_s, data_s = imap.uid("SEARCH", None, "HEADER", "Message-ID", f'"{safe_mid}"')
                    if st_s == "OK" and data_s and data_s[0]:
                        found = [x.decode("ascii", errors="ignore") for x in data_s[0].split() if x.isdigit()]
                        if found:
                            matched_uids = found
                            break
                except Exception:
                    pass

        if not matched_uids and (sender or subject):
            criteria: List[str] = []
            if sender:
                safe_from = str(sender).replace('"', "").strip()
                if safe_from:
                    criteria.extend(["FROM", f'"{safe_from}"'])
            if subject:
                safe_subj = str(subject).replace('"', "").strip()[:80]
                if safe_subj:
                    criteria.extend(["SUBJECT", f'"{safe_subj}"'])
            if criteria:
                try:
                    st_s, data_s = imap.uid("SEARCH", None, *criteria)
                    if st_s == "OK" and data_s and data_s[0]:
                        found = [x.decode("ascii", errors="ignore") for x in data_s[0].split() if x.isdigit()]
                        if found:
                            matched_uids = [found[-1]]
                except Exception:
                    pass

        if not matched_uids:
            return {
                "ok": False,
                "error": "Email non trovata nella cartella Spam (potrebbe essere già stata spostata o eliminata).",
                "source_folder": spam_folder,
                "restored": 0,
            }

        uid_set = ",".join(matched_uids)
        caps = {str(c).upper() for c in (getattr(imap, "capabilities", None) or ())}
        method_used = "copy_delete"
        if "MOVE" in caps:
            st_mv, _ = imap.uid("MOVE", uid_set, f'"{target_folder}"')
            if st_mv == "OK":
                return {
                    "ok": True,
                    "restored": len(matched_uids),
                    "source_folder": spam_folder,
                    "target_folder": target_folder,
                    "method": "uid_move",
                }

        st_cp, _ = imap.uid("COPY", uid_set, f'"{target_folder}"')
        if st_cp != "OK":
            st_cp, _ = imap.uid("COPY", uid_set, target_folder)
        if st_cp != "OK":
            return {
                "ok": False,
                "error": f"Ripristino verso '{target_folder}' non riuscito.",
                "source_folder": spam_folder,
                "restored": 0,
            }
        imap.uid("STORE", uid_set, "+FLAGS", r"(\Deleted)")
        if "UIDPLUS" in caps:
            try:
                imap.uid("EXPUNGE", uid_set)
                method_used = "uid_copy_expunge"
            except Exception:
                pass
        return {
            "ok": True,
            "restored": len(matched_uids),
            "source_folder": spam_folder,
            "target_folder": target_folder,
            "method": method_used,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "restored": 0}
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def select_folder(imap: imaplib.IMAP4, folder: str = "INBOX", readonly: bool = True) -> str:
    """Seleziona la cartella specificata gestendo quoting e fallback case-insensitive."""
    clean_folder = folder.strip()
    if len(clean_folder) >= 2 and clean_folder[0] == clean_folder[-1] and clean_folder[0] in ('"', "'"):
        clean_folder = clean_folder[1:-1]

    status, _ = imap.select(f'"{clean_folder}"', readonly=readonly)
    if status == "OK":
        return clean_folder

    status, _ = imap.select(clean_folder, readonly=readonly)
    if status == "OK":
        return clean_folder

    folders = list_folders(imap)
    target_lower = clean_folder.lower()
    matched_name = None
    for f in folders:
        fname = f["name"]
        if fname.lower() == target_lower:
            matched_name = fname
            break
        if fname.lower().endswith("." + target_lower) or fname.lower().endswith("/" + target_lower):
            matched_name = fname
            break

    if matched_name:
        status, _ = imap.select(f'"{matched_name}"', readonly=readonly)
        if status == "OK":
            return matched_name
        status, _ = imap.select(matched_name, readonly=readonly)
        if status == "OK":
            return matched_name

    raise ValueError(f"Cartella '{folder}' non trovata sul server IMAP. Cartelle disponibili: {[f['name'] for f in folders]}")


def find_drafts_folder(imap_or_transport: Any, configured_folder: Optional[str] = None) -> str:
    """Rileva la cartella Bozze (Drafts) da un client IMAP, un `MailTransport` o una lista di cartelle."""
    if isinstance(imap_or_transport, MailTransport):
        folders = imap_or_transport.list_folders()
    elif isinstance(imap_or_transport, list):
        folders = imap_or_transport
    else:
        folders = list_folders(imap_or_transport)
    return _pick_special_folder(
        folders,
        configured_folder=configured_folder,
        rfc_flag=r"\Drafts",
        candidates=["Drafts", "Bozze", "Draft", "INBOX.Drafts", "INBOX/Drafts", "[Gmail]/Drafts", "Bozza"],
        fallback="Drafts",
    )


def find_sent_folder(imap_or_transport: Any, configured_folder: Optional[str] = None) -> str:
    """Rileva la cartella Posta Inviata (Sent) da un client IMAP, un `MailTransport` o una lista di cartelle."""
    if isinstance(imap_or_transport, MailTransport):
        folders = imap_or_transport.list_folders()
    elif isinstance(imap_or_transport, list):
        folders = imap_or_transport
    else:
        folders = list_folders(imap_or_transport)
    return _pick_special_folder(
        folders,
        configured_folder=configured_folder,
        rfc_flag=r"\Sent",
        candidates=["Sent", "Sent Messages", "Posta inviata", "INBOX.Sent", "INBOX/Sent", "[Gmail]/Sent Mail"],
        fallback="Sent",
    )


# ==============================================================================
# ARCHITETTURA MailTransport PLUGGABILE (DIRECT vs CLOUDFLARE WORKER)
# ==============================================================================

class MailTransport:
    """Interfaccia astratta di trasporto Email/PEC (Locale Direct o Remoto Worker)."""

    mode: str = "abstract"

    def __init__(self, account_name: str, cfg: Dict[str, Any]):
        self.account_name = account_name
        self.cfg = cfg

    def test_connection(self) -> Dict[str, Any]:
        raise NotImplementedError

    def list_folders(self) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def find_drafts_folder(self, configured_folder: Optional[str] = None) -> str:
        return find_drafts_folder(self, configured_folder=configured_folder or self.cfg.get("drafts_folder"))

    def find_sent_folder(self, configured_folder: Optional[str] = None) -> str:
        return find_sent_folder(self, configured_folder=configured_folder or self.cfg.get("sent_folder"))

    def search(
        self,
        folder: str = "INBOX",
        query: str = "ALL",
        limit: int = 10,
        days: Optional[int] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        raise NotImplementedError

    def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False) -> Tuple[str, bytes, Dict[str, Any]]:
        raise NotImplementedError

    def fetch_bodystructure(self, uid: str, folder: str = "INBOX") -> Optional[Dict[str, Any]]:
        return None

    def fetch_part(self, uid: str, section: str, folder: str = "INBOX") -> bytes:
        raise NotImplementedError

    def append_raw(self, raw_bytes: bytes, folder: str, flags: str = r"(\Draft \Seen)") -> Dict[str, Any]:
        raise NotImplementedError

    def store_flags(self, uid: str, folder: str, mode: str, flags: List[str]) -> Dict[str, Any]:
        raise NotImplementedError

    def delete_message(self, uid: str, folder: str, target_folder: Optional[str] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def send_raw(
        self,
        from_email: str,
        recipients: List[str],
        raw_bytes: bytes,
        save_sent_folder: Optional[str] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError


class DirectImapSmtpTransport(MailTransport):
    """Trasporto diretto IMAP/SMTP (100% UID, UTF-8 SEARCH fallback, STARTTLS 143/587)."""

    mode: str = "direct"

    def _open_imap(self) -> Tuple[imaplib.IMAP4, Dict[str, Any]]:
        if connect_imap is _ORIG_CONNECT_IMAP:
            return connect_imap(self.account_name, _cfg_override=self.cfg)
        return connect_imap(self.account_name)

    @staticmethod
    def _close_imap(imap: imaplib.IMAP4, was_selected: bool = False) -> None:
        if was_selected:
            try:
                imap.close()
            except Exception:
                pass
        try:
            imap.logout()
        except Exception:
            pass

    def _open_smtp(self) -> smtplib.SMTP:
        host = self.cfg["smtp_host"]
        port = int(self.cfg["smtp_port"])
        use_ssl = bool(self.cfg["smtp_ssl"])
        username = self.cfg["username"]
        password = self.cfg.get("smtp_password") or self.cfg.get("password")

        if not host:
            raise ValueError(f"smtp_host non specificato per l'account '{self.account_name}'")
        if not password:
            hint = f" (variabile d'ambiente: {self.cfg['password_env']})" if self.cfg.get("password_env") else ""
            raise ValueError(f"Password SMTP mancante per l'account '{self.account_name}'{hint}.")

        ctx = ssl.create_default_context()
        try:
            if use_ssl:
                smtp: smtplib.SMTP = smtplib.SMTP_SSL(host, port, context=ctx, timeout=DEFAULT_TIMEOUT_SEC)
            else:
                smtp = smtplib.SMTP(host, port, timeout=DEFAULT_TIMEOUT_SEC)
                smtp.ehlo()
                smtp.starttls(context=ctx)
                smtp.ehlo()
            smtp.login(username, password)
            return smtp
        except Exception as e:
            safe_err = _redact_secrets(str(e), [password])
            raise ConnectionError(
                f"Impossibile connettersi o autenticarsi al server SMTP {host}:{port} per '{username}': {safe_err}"
            ) from e

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        result: Dict[str, Any] = {
            "transport": "direct",
            "imap_ok": False,
            "smtp_ok": False,
            "folders_count": 0,
            "imap_error": None,
            "smtp_error": None,
        }
        # 1. Test IMAP login + LIST
        try:
            imap, _ = self._open_imap()
            try:
                folders = list_folders(imap)
                result["imap_ok"] = True
                result["folders_count"] = len(folders)
            finally:
                self._close_imap(imap, was_selected=False)
        except Exception as e:
            result["imap_error"] = format_error(e)

        # 2. Test SMTP login (senza inviare alcuna mail)
        try:
            smtp = self._open_smtp()
            try:
                result["smtp_ok"] = True
            finally:
                try:
                    smtp.quit()
                except Exception:
                    pass
        except Exception as e:
            result["smtp_error"] = format_error(e)

        result["ok"] = bool(result["imap_ok"] and result["smtp_ok"])
        result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return result

    def list_folders(self) -> List[Dict[str, Any]]:
        imap, _ = self._open_imap()
        try:
            return list_folders(imap)
        finally:
            self._close_imap(imap, was_selected=False)

    def _uid_search(self, imap: imaplib.IMAP4, criteria: List[str]) -> Tuple[str, Any]:
        has_non_ascii = any(any(ord(ch) > 127 for ch in tok) for tok in criteria)
        if not has_non_ascii:
            ascii_args = [_quote_imap_token(tok) for tok in criteria]
            return imap.uid("SEARCH", None, *ascii_args)

        # Fix CHARSET UTF-8: passa argomenti UTF-8 raw (quotati se contengono spazi/caratteri speciali)
        encoded_args: List[bytes] = [_quote_imap_token(tok).encode("utf-8") for tok in criteria]

        prev_enc = getattr(imap, "_encoding", "ascii")
        try:
            if hasattr(imap, "_encoding"):
                imap._encoding = "utf-8"
            status, data = imap.uid("SEARCH", "CHARSET", "UTF-8", *encoded_args)
            if status == "OK":
                return status, data
        except Exception:
            pass
        finally:
            if hasattr(imap, "_encoding"):
                imap._encoding = prev_enc

        # Fallback automatico senza CHARSET UTF-8 (ASCII safe con quoting coerente)
        ascii_criteria = [
            _quote_imap_token(tok.encode("ascii", errors="ignore").decode("ascii") or ("ALL" if tok else ""))
            for tok in criteria
        ]
        return imap.uid("SEARCH", None, *ascii_criteria)

    def search(
        self,
        folder: str = "INBOX",
        query: str = "ALL",
        limit: int = 10,
        days: Optional[int] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        imap, _ = self._open_imap()
        selected = False
        orig_timeout = None
        try:
            sock = getattr(imap, "sock", None)
            if sock is not None and hasattr(sock, "gettimeout"):
                orig_timeout = sock.gettimeout()
            actual_folder = select_folder(imap, folder=folder, readonly=True)
            selected = True
            criteria = _build_imap_search_tokens(query)

            def _run_search_with_timeout(crit: List[str], sec: Optional[float] = None) -> List[bytes]:
                if sec is not None and sock is not None and hasattr(sock, "settimeout"):
                    sock.settimeout(sec)
                try:
                    st, dt = self._uid_search(imap, crit)
                    if st == "OK" and dt and dt[0]:
                        return dt[0].split()
                    return []
                except (socket.timeout, TimeoutError):
                    return []

            raw_uids: List[bytes] = []
            if days is not None and int(days) > 0:
                raw_uids = _run_search_with_timeout(_inject_since_days(criteria, int(days)))
            elif days is None and _is_unbounded_fulltext_query(criteria):
                # Ricerca progressiva anti-hang su IMAP:
                # 1) Ultimi 30gg (veloce su caselle grandi)
                raw_uids = _run_search_with_timeout(_inject_since_days(criteria, 30), sec=12.0)
                # 2) Fallback rapido su indici header (SUBJECT / FROM) su tutta la casella
                if not raw_uids:
                    ft_term = _extract_fulltext_term(criteria)
                    if ft_term:
                        raw_uids = _run_search_with_timeout(["OR", "SUBJECT", ft_term, "FROM", ft_term], sec=12.0)
                # 3) Fallback full-text ultimi 180gg con timeout protetto
                if not raw_uids:
                    raw_uids = _run_search_with_timeout(_inject_since_days(criteria, 180), sec=15.0)
            else:
                raw_uids = _run_search_with_timeout(criteria)

            if orig_timeout is not None and sock is not None and hasattr(sock, "settimeout"):
                try:
                    sock.settimeout(orig_timeout)
                except Exception:
                    pass

            if not raw_uids:
                return actual_folder, []

            # Ordine decrescente (UID più alti = messaggi più recenti)
            raw_uids = raw_uids[::-1]
            if limit and limit > 0:
                raw_uids = raw_uids[:limit]

            uid_strs = [u.decode("ascii", errors="replace") for u in raw_uids]
            fetch_spec = f"(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({_SEARCH_HEADER_FIELDS})])"

            results_by_uid: Dict[str, Dict[str, Any]] = {}
            # Tentativo batch UID FETCH
            try:
                typ, fetch_res = imap.uid("FETCH", ",".join(uid_strs), fetch_spec)
            except Exception:
                typ, fetch_res = "NO", []

            if typ == "OK" and fetch_res:
                for item in fetch_res:
                    if isinstance(item, tuple) and len(item) >= 2:
                        meta_bytes = item[0] if isinstance(item[0], bytes) else str(item[0]).encode("latin1", errors="ignore")
                        hdr_bytes = item[1] if isinstance(item[1], bytes) else b""
                        uid_found = _parse_uid_from_fetch_meta(meta_bytes)
                        if not uid_found:
                            continue
                        hdr_msg = email.message_from_bytes(hdr_bytes, policy=policy.default)
                        results_by_uid[uid_found] = {
                            "id": uid_found,
                            "uid": uid_found,
                            "account": self.account_name,
                            "folder": actual_folder,
                            "flags": _parse_flags_from_fetch_meta(meta_bytes),
                            "size": _parse_size_from_fetch_meta(meta_bytes),
                            "from": str(hdr_msg.get("From", "")),
                            "to": str(hdr_msg.get("To", "")),
                            "date": str(hdr_msg.get("Date", "")),
                            "subject": str(hdr_msg.get("Subject", "(Nessun oggetto)")),
                            "message_id": str(hdr_msg.get("Message-ID", "")),
                        }

            # Fallback per eventuali UID mancanti dal batch
            ordered_results: List[Dict[str, Any]] = []
            for uid_s in uid_strs:
                if uid_s in results_by_uid:
                    ordered_results.append(results_by_uid[uid_s])
                    continue
                try:
                    typ, f_res = imap.uid("FETCH", uid_s, fetch_spec)
                    if typ != "OK" or not f_res:
                        continue
                    hdr_bytes = b""
                    meta_bytes = b""
                    for item in f_res:
                        if isinstance(item, tuple) and len(item) >= 2:
                            meta_bytes = item[0] if isinstance(item[0], bytes) else b""
                            hdr_bytes = item[1]
                            break
                    hdr_msg = email.message_from_bytes(hdr_bytes, policy=policy.default)
                    ordered_results.append({
                        "id": uid_s,
                        "uid": uid_s,
                        "account": self.account_name,
                        "folder": actual_folder,
                        "flags": _parse_flags_from_fetch_meta(meta_bytes),
                        "size": _parse_size_from_fetch_meta(meta_bytes),
                        "from": str(hdr_msg.get("From", "")),
                        "to": str(hdr_msg.get("To", "")),
                        "date": str(hdr_msg.get("Date", "")),
                        "subject": str(hdr_msg.get("Subject", "(Nessun oggetto)")),
                        "message_id": str(hdr_msg.get("Message-ID", "")),
                    })
                except Exception as e:
                    ordered_results.append({
                        "id": uid_s,
                        "uid": uid_s,
                        "account": self.account_name,
                        "folder": actual_folder,
                        "flags": [],
                        "size": 0,
                        "from": "",
                        "to": "",
                        "date": "",
                        "subject": f"(Errore metadati: {e})",
                        "message_id": "",
                    })

            return actual_folder, ordered_results
        finally:
            self._close_imap(imap, was_selected=selected)

    @staticmethod
    def _extract_raw_from_fetch_data(data: Any) -> Tuple[Optional[bytes], bytes]:
        if not isinstance(data, (list, tuple)):
            return None, b""
        for item in data:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                meta = item[0] if isinstance(item[0], bytes) else b""
                return bytes(item[1]), meta
        return None, b""

    def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False) -> Tuple[str, bytes, Dict[str, Any]]:
        imap, _ = self._open_imap()
        selected = False
        try:
            actual_folder = select_folder(imap, folder=folder, readonly=not mark_seen)
            selected = True
            body_item = "BODY[]" if mark_seen else "BODY.PEEK[]"
            fetch_spec = f"(UID FLAGS RFC822.SIZE {body_item})"

            raw_bytes: Optional[bytes] = None
            meta_bytes: bytes = b""

            try:
                uid_res = imap.uid("FETCH", str(uid), fetch_spec)
                if isinstance(uid_res, tuple) and len(uid_res) == 2 and uid_res[0] == "OK":
                    raw_bytes, meta_bytes = self._extract_raw_from_fetch_data(uid_res[1])
            except Exception:
                uid_res = None

            # Fallback per server/mock legacy non-imaplib (es. MagicMock che mocka solo imap.fetch)
            if raw_bytes is None and not isinstance(imap, imaplib.IMAP4):
                typ, data = imap.fetch(str(uid), f"({body_item})")
                if typ != "OK" or not data:
                    typ, data = imap.fetch(str(uid), "(RFC822)")
                if typ == "OK" and data:
                    raw_bytes, meta_bytes = self._extract_raw_from_fetch_data(data)

            if raw_bytes is None:
                # Secondo tentativo UID con RFC822 su server reali
                typ, data = imap.uid("FETCH", str(uid), "(RFC822)")
                if typ == "OK" and data:
                    raw_bytes, meta_bytes = self._extract_raw_from_fetch_data(data)

            if not raw_bytes:
                raise ValueError(f"Messaggio UID {uid} non trovato nella cartella '{actual_folder}'")

            meta = {
                "uid": str(uid),
                "flags": _parse_flags_from_fetch_meta(meta_bytes),
                "size": _parse_size_from_fetch_meta(meta_bytes) or len(raw_bytes),
            }
            return actual_folder, raw_bytes, meta
        finally:
            self._close_imap(imap, was_selected=selected)

    def append_raw(self, raw_bytes: bytes, folder: str, flags: str = r"(\Draft \Seen)") -> Dict[str, Any]:
        imap, _ = self._open_imap()
        try:
            clean_flags = flags.strip()
            if clean_flags and not (clean_flags.startswith("(") and clean_flags.endswith(")")):
                clean_flags = f"({clean_flags})"
            date_time = imaplib.Time2Internaldate(time.time())

            status, response = imap.append(f'"{folder}"', clean_flags, date_time, raw_bytes)
            if status != "OK":
                status, response = imap.append(folder, clean_flags, date_time, raw_bytes)
            if status != "OK":
                try:
                    imap.create(f'"{folder}"')
                    status, response = imap.append(f'"{folder}"', clean_flags, date_time, raw_bytes)
                except Exception:
                    pass
            if status != "OK":
                raise RuntimeError(f"IMAP APPEND fallito per la cartella '{folder}': {response}")
            return {"ok": True, "folder": folder, "flags": clean_flags, "server_response": str(response)}
        finally:
            self._close_imap(imap, was_selected=False)

    def store_flags(self, uid: str, folder: str, mode: str, flags: List[str]) -> Dict[str, Any]:
        imap, _ = self._open_imap()
        selected = False
        try:
            actual_folder = select_folder(imap, folder=folder, readonly=False)
            selected = True
            flags_str = f"({' '.join(flags)})"
            typ, resp = imap.uid("STORE", str(uid), mode, flags_str)
            if typ != "OK":
                raise RuntimeError(f"UID STORE fallito per UID {uid}: {resp}")
            return {"ok": True, "folder": actual_folder, "uid": str(uid), "mode": mode, "flags": flags}
        finally:
            self._close_imap(imap, was_selected=selected)

    def delete_message(self, uid: str, folder: str, target_folder: Optional[str] = None) -> Dict[str, Any]:
        imap, _ = self._open_imap()
        selected = False
        try:
            actual_folder = select_folder(imap, folder=folder, readonly=False)
            selected = True
            if target_folder:
                typ, _ = imap.uid("MOVE", str(uid), f'"{target_folder}"')
                if typ == "OK":
                    return {"ok": True, "folder": actual_folder, "uid": str(uid), "target_folder": target_folder, "method": "UID MOVE"}
                typ, resp = imap.uid("COPY", str(uid), f'"{target_folder}"')
                if typ != "OK":
                    raise RuntimeError(f"UID COPY verso '{target_folder}' fallito: {resp}")
                imap.uid("STORE", str(uid), "+FLAGS", r"(\Deleted)")
                imap.expunge()
                return {"ok": True, "folder": actual_folder, "uid": str(uid), "target_folder": target_folder, "method": "UID COPY+EXPUNGE"}

            typ, resp = imap.uid("STORE", str(uid), "+FLAGS", r"(\Deleted)")
            if typ != "OK":
                raise RuntimeError(f"Marcatura \\Deleted fallita per UID {uid}: {resp}")
            imap.expunge()
            return {"ok": True, "folder": actual_folder, "uid": str(uid), "deleted": True, "method": "EXPUNGE"}
        finally:
            self._close_imap(imap, was_selected=selected)

    def send_raw(
        self,
        from_email: str,
        recipients: List[str],
        raw_bytes: bytes,
        save_sent_folder: Optional[str] = None,
    ) -> Dict[str, Any]:
        smtp = self._open_smtp()
        try:
            smtp.sendmail(from_email, recipients, raw_bytes)
        finally:
            try:
                smtp.quit()
            except Exception:
                pass

        sent_saved = False
        actual_sent_folder = save_sent_folder
        if save_sent_folder:
            try:
                self.append_raw(raw_bytes, folder=save_sent_folder, flags=r"(\Seen)")
                sent_saved = True
            except Exception:
                sent_saved = False

        return {
            "ok": True,
            "recipients_count": len(recipients),
            "sent_saved": sent_saved,
            "sent_folder": actual_sent_folder,
        }


class CloudflareWorkerTransport(MailTransport):
    """Trasporto HTTPS via Cloudflare Worker Mail Bridge v2.1.0 (100% urllib stdlib)."""

    mode: str = "worker"

    def __init__(self, account_name: str, cfg: Dict[str, Any]):
        super().__init__(account_name, cfg)
        self.bridge_url = (cfg.get("bridge_url") or "").strip()
        self.bridge_token = (cfg.get("bridge_token") or "").strip()
        self.last_search_uidvalidity: str = ""
        if not self.bridge_url or not self.bridge_token:
            missing = []
            if not self.bridge_url:
                missing.append("MAIL_BRIDGE_URL")
            if not self.bridge_token:
                missing.append("MAIL_BRIDGE_TOKEN")
            raise ValueError(
                f"Configurazione Cloudflare Mail Bridge incompleta per '{account_name}': mancano {', '.join(missing)}. "
                "Configurali nel Vault (`python tools/credentials_manager.py set MAIL_BRIDGE_URL ...` "
                "e `MAIL_BRIDGE_TOKEN ...`) oppure nelle variabili d'ambiente."
            )

    def _secrets_list(self) -> List[Optional[str]]:
        return [self.bridge_token, self.cfg.get("password"), self.cfg.get("smtp_password")]

    def _imap_creds_payload(self) -> Dict[str, Any]:
        host = self.cfg.get("imap_host")
        password = self.cfg.get("password")
        if not host:
            raise ValueError(f"imap_host non specificato per l'account '{self.account_name}'")
        if not password:
            hint = f" (variabile d'ambiente: {self.cfg['password_env']})" if self.cfg.get("password_env") else ""
            raise ValueError(
                f"Password IMAP mancante per l'account '{self.account_name}'{hint}. "
                "Impostala nel Vault o nelle variabili d'ambiente."
            )
        return {
            "imap_host": host,
            "imap_port": int(self.cfg.get("imap_port", 993)),
            "imap_ssl": bool(self.cfg.get("imap_ssl", True)),
            "username": self.cfg.get("username") or self.cfg.get("email"),
            "password": password,
        }

    def _post(self, action: str, payload: Optional[Dict[str, Any]] = None, timeout: int = WORKER_TIMEOUT_SEC) -> Dict[str, Any]:
        req_body: Dict[str, Any] = {"action": action}
        if payload:
            req_body.update(payload)

        data_bytes = json.dumps(req_body).encode("utf-8")
        req = urllib.request.Request(
            self.bridge_url,
            data=data_bytes,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {self.bridge_token}",
                "User-Agent": "BackOffice-EmailTool/2.0",
            },
            method="POST",
        )
        secrets = self._secrets_list()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            detail = err_body
            try:
                parsed = json.loads(err_body)
                if isinstance(parsed, dict) and parsed.get("error"):
                    detail = str(parsed["error"])
            except Exception:
                pass
            safe_detail = _redact_secrets(detail or str(e.reason), secrets)
            raise ConnectionError(f"Cloudflare Mail Bridge HTTP {e.code} ({action}): {safe_detail}") from e
        except urllib.error.URLError as e:
            safe_reason = _redact_secrets(str(e.reason), secrets)
            raise ConnectionError(f"Cloudflare Mail Bridge irraggiungibile ({action}): {safe_reason}") from e
        except Exception as e:
            safe_err = _redact_secrets(str(e), secrets)
            raise ConnectionError(f"Errore comunicazione Cloudflare Mail Bridge ({action}): {safe_err}") from e

        try:
            parsed_resp = json.loads(raw)
        except Exception as e:
            raise RuntimeError(f"Risposta JSON non valida dal Cloudflare Mail Bridge ({action}): {e}") from e

        if not isinstance(parsed_resp, dict) or not parsed_resp.get("ok"):
            err_msg = parsed_resp.get("error") if isinstance(parsed_resp, dict) else "Risposta non ok"
            raise RuntimeError(f"Errore Cloudflare Mail Bridge ({action}): {_redact_secrets(str(err_msg), secrets)}")
        return parsed_resp

    def ping(self) -> Dict[str, Any]:
        return self._post("ping")

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        res: Dict[str, Any] = {
            "transport": "worker",
            "worker_ok": False,
            "worker_version": None,
            "smtp_enabled": None,
            "imap_ok": False,
            "folders_count": 0,
            "worker_error": None,
            "imap_error": None,
        }
        try:
            p = self.ping()
            res["worker_ok"] = True
            res["worker_version"] = p.get("version")
            res["smtp_enabled"] = p.get("smtp_enabled")
        except Exception as e:
            res["worker_error"] = format_error(e)

        if res["worker_ok"]:
            try:
                folders = self.list_folders()
                res["imap_ok"] = True
                res["folders_count"] = len(folders)
            except Exception as e:
                res["imap_error"] = format_error(e)

        res["ok"] = bool(res["worker_ok"] and res["imap_ok"])
        res["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return res

    def list_folders(self) -> List[Dict[str, Any]]:
        resp = self._post("imap_folders", self._imap_creds_payload())
        raw_folders = resp.get("folders") or []
        return [
            {
                "name": str(f.get("name") or ""),
                "delimiter": f.get("delimiter"),
                "flags": list(f.get("flags") or []),
            }
            for f in raw_folders
            if isinstance(f, dict)
        ]

    def search(
        self,
        folder: str = "INBOX",
        query: str = "ALL",
        limit: int = 10,
        days: Optional[int] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        base_q = _build_imap_search_string(query)
        criteria = _build_imap_search_tokens(query)

        def _query_worker(q_str: str) -> Tuple[str, List[Dict[str, Any]]]:
            payload = self._imap_creds_payload()
            payload.update({
                "folder": folder,
                "query": q_str,
                "limit": int(limit),
            })
            resp = self._post("imap_search", payload)
            act_folder = str(resp.get("folder") or folder)
            self.last_search_uidvalidity = str(resp.get("uidvalidity") or "")
            items: List[Dict[str, Any]] = []
            for item in resp.get("messages") or []:
                uid_s = str(item.get("uid", ""))
                hdr_b64 = item.get("headers_base64") or ""
                hdr_bytes = base64.b64decode(hdr_b64) if hdr_b64 else b""
                hdr_msg = email.message_from_bytes(hdr_bytes, policy=policy.default)
                items.append({
                    "id": uid_s,
                    "uid": uid_s,
                    "account": self.account_name,
                    "folder": act_folder,
                    "flags": list(item.get("flags") or []),
                    "size": int(item.get("size") or 0),
                    "from": str(hdr_msg.get("From", "")),
                    "to": str(hdr_msg.get("To", "")),
                    "date": str(hdr_msg.get("Date", "")),
                    "subject": str(hdr_msg.get("Subject", "(Nessun oggetto)")),
                    "message_id": str(hdr_msg.get("Message-ID", "")),
                    "in_reply_to": str(hdr_msg.get("In-Reply-To", "")).strip(),
                })
            return act_folder, items

        if days is not None and int(days) > 0:
            return _query_worker(_inject_since_days_str(base_q, int(days)))
        if days is None and _is_unbounded_fulltext_query(criteria):
            act_f, res = _query_worker(_inject_since_days_str(base_q, 30))
            if res:
                return act_f, res
            ft_term = _extract_fulltext_term(criteria)
            if ft_term:
                esc = ft_term.replace("\\", "\\\\").replace('"', '\\"')
                act_f, res = _query_worker(f'OR SUBJECT "{esc}" FROM "{esc}"')
                if res:
                    return act_f, res
            return _query_worker(_inject_since_days_str(base_q, 180))
        return _query_worker(base_q)

    def fetch_bodystructure(self, uid: str, folder: str = "INBOX") -> Optional[Dict[str, Any]]:
        payload = self._imap_creds_payload()
        payload.update({"folder": folder, "uid": int(uid) if str(uid).isdigit() else str(uid)})
        return self._post("imap_bodystructure", payload)

    def fetch_part(self, uid: str, section: str, folder: str = "INBOX") -> bytes:
        payload = self._imap_creds_payload()
        payload.update({
            "folder": folder,
            "uid": int(uid) if str(uid).isdigit() else str(uid),
            "section": str(section),
        })
        resp = self._post("imap_fetch_part", payload)
        return base64.b64decode(resp.get("data_base64") or "")

    def fetch_raw(self, uid: str, folder: str = "INBOX", mark_seen: bool = False) -> Tuple[str, bytes, Dict[str, Any]]:
        payload = self._imap_creds_payload()
        payload.update({
            "folder": folder,
            "uid": int(uid) if str(uid).isdigit() else str(uid),
            "mark_seen": bool(mark_seen),
        })
        resp = self._post("imap_read", payload)
        raw_bytes = base64.b64decode(resp.get("raw_eml_base64") or "")
        actual_folder = str(resp.get("folder") or folder)
        meta = {
            "uid": str(resp.get("uid", uid)),
            "flags": list(resp.get("flags") or []),
            "size": int(resp.get("size") or len(raw_bytes)),
        }
        return actual_folder, raw_bytes, meta

    def append_raw(self, raw_bytes: bytes, folder: str, flags: str = r"(\Draft \Seen)") -> Dict[str, Any]:
        payload = self._imap_creds_payload()
        clean_flags = flags.strip().strip("()")
        payload.update({
            "folder": folder,
            "flags": clean_flags,
            "raw_eml_base64": base64.b64encode(raw_bytes).decode("ascii"),
        })
        return self._post("imap_append", payload)

    def store_flags(self, uid: str, folder: str, mode: str, flags: List[str]) -> Dict[str, Any]:
        payload = self._imap_creds_payload()
        payload.update({
            "folder": folder,
            "uid": int(uid) if str(uid).isdigit() else str(uid),
            "mode": mode,
            "flags": flags,
        })
        return self._post("imap_store_flags", payload)

    def delete_message(self, uid: str, folder: str, target_folder: Optional[str] = None) -> Dict[str, Any]:
        payload = self._imap_creds_payload()
        payload.update({
            "folder": folder,
            "uid": int(uid) if str(uid).isdigit() else str(uid),
        })
        if target_folder:
            payload["target_folder"] = target_folder
        return self._post("imap_delete", payload)

    def send_raw(
        self,
        from_email: str,
        recipients: List[str],
        raw_bytes: bytes,
        save_sent_folder: Optional[str] = None,
    ) -> Dict[str, Any]:
        smtp_host = self.cfg.get("smtp_host")
        smtp_pass = self.cfg.get("smtp_password") or self.cfg.get("password")
        if not smtp_host:
            raise ValueError(f"smtp_host non specificato per l'account '{self.account_name}'")
        if not smtp_pass:
            raise ValueError(f"Password SMTP mancante per l'account '{self.account_name}'")

        payload: Dict[str, Any] = {
            "smtp_host": smtp_host,
            "smtp_port": int(self.cfg.get("smtp_port", 465)),
            "smtp_ssl": bool(self.cfg.get("smtp_ssl", True)),
            "username": self.cfg.get("username") or from_email,
            "password": smtp_pass,
            "from_email": from_email,
            "recipients": recipients,
            "raw_eml_base64": base64.b64encode(raw_bytes).decode("ascii"),
        }
        if save_sent_folder:
            payload["save_sent_folder"] = save_sent_folder
            payload["imap_host"] = self.cfg.get("imap_host")
            payload["imap_port"] = int(self.cfg.get("imap_port", 993))
            payload["imap_ssl"] = bool(self.cfg.get("imap_ssl", True))
            payload["imap_username"] = self.cfg.get("username") or from_email
            payload["imap_password"] = self.cfg.get("password") or smtp_pass

        resp = self._post("smtp_send", payload, timeout=60)
        saved_info = resp.get("saved_to_sent")
        sent_saved = bool(isinstance(saved_info, dict) and saved_info.get("ok"))
        return {
            "ok": True,
            "smtp_response": resp.get("smtp_response"),
            "recipients_count": resp.get("recipients_count", len(recipients)),
            "sent_saved": sent_saved,
            "sent_folder": save_sent_folder if save_sent_folder else None,
        }

    def presence_heartbeat(
        self,
        owner: str = "local_pc",
        ttl_sec: int = 180,
        meta: Optional[Dict[str, Any]] = None,
        timeout: int = 5,
        *,
        device_id: Optional[str] = None,
        idle_sec: Optional[int] = None,
        session_locked: Optional[bool] = None,
        last_active_ms: Optional[int] = None,
        force_takeover: bool = False,
    ) -> Dict[str, Any]:
        safe_ttl = max(60, min(600, int(ttl_sec or 180)))
        payload: Dict[str, Any] = {"owner": str(owner or "local_pc"), "ttl_sec": safe_ttl}
        if isinstance(meta, dict) and meta:
            payload["meta"] = meta
        if device_id:
            payload["device_id"] = str(device_id).strip()
        if idle_sec is not None:
            payload["idle_sec"] = max(0, int(idle_sec))
        if session_locked is not None:
            payload["session_locked"] = bool(session_locked)
        if last_active_ms is not None:
            payload["last_active_ms"] = max(0, int(last_active_ms))
        if force_takeover:
            payload["force_takeover"] = True
        return self._post("presence_heartbeat", payload, timeout=timeout)

    def presence_status(self, owner: str = "local_pc", timeout: int = 5) -> Dict[str, Any]:
        return self._post("presence_status", {"owner": str(owner or "local_pc")}, timeout=timeout)

    def presence_release(
        self,
        owner: str = "local_pc",
        meta: Optional[Dict[str, Any]] = None,
        timeout: int = 5,
        *,
        device_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"owner": str(owner or "local_pc")}
        if isinstance(meta, dict) and meta:
            payload["meta"] = meta
        if device_id:
            payload["device_id"] = str(device_id).strip()
        return self._post("presence_release", payload, timeout=timeout)

    def seq_next(self, namespace: str, min_floor: int = 0, timeout: int = 5) -> Dict[str, Any]:
        return self._post(
            "seq_next",
            {"namespace": str(namespace), "min_floor": max(0, int(min_floor or 0))},
            timeout=timeout,
        )

    def kv_get(self, key: str, timeout: int = 5) -> Dict[str, Any]:
        return self._post("kv_get", {"key": str(key)}, timeout=timeout)

    def kv_put(
        self,
        key: str,
        value: Any,
        ttl_sec: int = 172800,
        timeout: int = 5,
    ) -> Dict[str, Any]:
        safe_ttl = max(60, min(604800, int(ttl_sec or 172800)))
        return self._post(
            "kv_put",
            {"key": str(key), "value": value, "ttl_sec": safe_ttl},
            timeout=timeout,
        )


def resolve_bridge_endpoint() -> Tuple[Optional[str], Optional[str]]:
    """
    Risolve `(MAIL_BRIDGE_URL, MAIL_BRIDGE_TOKEN)` dal Vault/env/.env/config
    senza richiedere credenziali IMAP.
    """
    url = (os.environ.get("MAIL_BRIDGE_URL") or "").strip()
    token = (os.environ.get("MAIL_BRIDGE_TOKEN") or "").strip()

    if not url or not token:
        cache = _load_secrets_cache()
        env_map = cache.get("env") if isinstance(cache, dict) else None
        if isinstance(env_map, dict):
            if not url:
                url = str(env_map.get("MAIL_BRIDGE_URL") or "").strip()
            if not token:
                token = str(env_map.get("MAIL_BRIDGE_TOKEN") or "").strip()
        if not url or not token:
            acc_cache = cache.get("email_accounts") if isinstance(cache, dict) else None
            if isinstance(acc_cache, dict):
                for _acc in acc_cache.values():
                    if not isinstance(_acc, dict):
                        continue
                    if not url and _acc.get("bridge_url"):
                        url = str(_acc.get("bridge_url")).strip()
                    if not token and _acc.get("bridge_token"):
                        token = str(_acc.get("bridge_token")).strip()
                    if url and token:
                        break

    if not url or not token:
        dotenv = _load_dotenv_fallback()
        if not url:
            url = str(dotenv.get("MAIL_BRIDGE_URL") or "").strip()
        if not token:
            token = str(dotenv.get("MAIL_BRIDGE_TOKEN") or "").strip()

    if not url or not token:
        try:
            accounts = load_accounts_config()
            ordered = sorted(accounts.values(), key=lambda c: (not bool(c.get("is_default")), str(c.get("alias") or "")))
            for cfg in ordered:
                if not url and cfg.get("bridge_url"):
                    url = str(cfg.get("bridge_url")).strip()
                if not token and cfg.get("bridge_token"):
                    token = str(cfg.get("bridge_token")).strip()
                if url and token:
                    break
        except Exception:
            pass

    return (url or None), (token or None)


def get_presence_client(
    bridge_url: Optional[str] = None,
    bridge_token: Optional[str] = None,
) -> Optional[CloudflareWorkerTransport]:
    """Istanzia un client Worker solo stato/presence (senza credenziali IMAP), o None se assente/disabilitato."""
    if os.environ.get("BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE") == "1":
        return None
    url = (bridge_url or "").strip()
    token = (bridge_token or "").strip()
    if not url or not token:
        res_url, res_token = resolve_bridge_endpoint()
        url = url or (res_url or "")
        token = token or (res_token or "")
    if not url or not token:
        return None
    return CloudflareWorkerTransport("__presence__", {"bridge_url": url, "bridge_token": token})


_BRIDGE_CB_LOCK = threading.Lock()
_BRIDGE_CB_BACKOFF_STEPS: Tuple[float, ...] = (15.0, 30.0, 60.0, 120.0)
_BRIDGE_CB_TRIP_THRESHOLD = 2
_BRIDGE_CB_STATE: Dict[str, Any] = {
    "consecutive_errors": 0,
    "open_until": 0.0,
    "last_error": "",
}
_TRANSIENT_BRIDGE_NET_MARKERS = (
    "temporary failure in name resolution",
    "getaddrinfo failed",
    "name or service not known",
    "network is unreachable",
    "errno -3",
    "connection reset",
    "connection refused",
    "timed out",
)


def _is_transient_bridge_network_error(exc: Optional[BaseException], err_text: str) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return False
    if isinstance(exc, (socket.gaierror, ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        return True
    low = (err_text or "").lower()
    return any(m in low for m in _TRANSIENT_BRIDGE_NET_MARKERS)


def reset_bridge_circuit_breaker() -> None:
    """Resetta lo stato del circuit breaker Cloudflare bridge (utile per test)."""
    with _BRIDGE_CB_LOCK:
        _BRIDGE_CB_STATE["consecutive_errors"] = 0
        _BRIDGE_CB_STATE["open_until"] = 0.0
        _BRIDGE_CB_STATE["last_error"] = ""


def _bridge_cb_check() -> Optional[str]:
    with _BRIDGE_CB_LOCK:
        open_until = float(_BRIDGE_CB_STATE.get("open_until") or 0.0)
        now = time.monotonic()
        if open_until > now:
            retry_in = int(open_until - now) + 1
            last_err = str(_BRIDGE_CB_STATE.get("last_error") or "")
            return f"cloudflare_bridge_circuit_open (retry in {retry_in}s; last: {last_err})"
    return None


def _bridge_cb_record_success() -> None:
    prev = 0
    with _BRIDGE_CB_LOCK:
        prev = int(_BRIDGE_CB_STATE.get("consecutive_errors") or 0)
        if prev > 0:
            _BRIDGE_CB_STATE["consecutive_errors"] = 0
            _BRIDGE_CB_STATE["open_until"] = 0.0
            _BRIDGE_CB_STATE["last_error"] = ""
    if prev > 0:
        _stderr_warn(f"Cloudflare bridge RECOVERED after {prev} consecutive network error(s)")


def _bridge_cb_record_error(exc: Optional[BaseException], err_text: str, op: str) -> None:
    if not _is_transient_bridge_network_error(exc, err_text):
        _stderr_warn(f"Warning {op}: {err_text}")
        return
    with _BRIDGE_CB_LOCK:
        cnt = int(_BRIDGE_CB_STATE.get("consecutive_errors") or 0) + 1
        _BRIDGE_CB_STATE["consecutive_errors"] = cnt
        _BRIDGE_CB_STATE["last_error"] = (err_text or "")[:200]
        delay = 0.0
        if cnt >= _BRIDGE_CB_TRIP_THRESHOLD:
            idx = min(cnt - _BRIDGE_CB_TRIP_THRESHOLD, len(_BRIDGE_CB_BACKOFF_STEPS) - 1)
            delay = _BRIDGE_CB_BACKOFF_STEPS[idx]
            _BRIDGE_CB_STATE["open_until"] = time.monotonic() + delay
    if delay > 0.0:
        _stderr_warn(f"Warning {op}: {err_text} (circuit breaker open {int(delay)}s, consecutive={cnt})")
    else:
        _stderr_warn(f"Warning {op}: {err_text}")


def bridge_presence_heartbeat(
    owner: str = "local_pc",
    ttl_sec: int = 180,
    meta: Optional[Dict[str, Any]] = None,
    timeout: int = 5,
    *,
    device_id: Optional[str] = None,
    idle_sec: Optional[int] = None,
    session_locked: Optional[bool] = None,
    last_active_ms: Optional[int] = None,
    force_takeover: bool = False,
) -> Dict[str, Any]:
    cb_err = _bridge_cb_check()
    if cb_err:
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "circuit_open": True,
            "owner": owner,
            "error": cb_err,
        }
    client = get_presence_client()
    if client is None:
        return {
            "ok": False,
            "configured": False,
            "kv_configured": False,
            "owner": owner,
            "error": "bridge_not_configured_or_disabled",
        }
    try:
        extra_kwargs: Dict[str, Any] = {}
        if device_id:
            extra_kwargs["device_id"] = device_id
        if idle_sec is not None:
            extra_kwargs["idle_sec"] = idle_sec
        if session_locked is not None:
            extra_kwargs["session_locked"] = session_locked
        if last_active_ms is not None:
            extra_kwargs["last_active_ms"] = last_active_ms
        if force_takeover:
            extra_kwargs["force_takeover"] = True
        res = client.presence_heartbeat(
            owner=owner,
            ttl_sec=ttl_sec,
            meta=meta,
            timeout=timeout,
            **extra_kwargs,
        )
        res.setdefault("configured", True)
        _bridge_cb_record_success()
        return res
    except Exception as e:
        err = _redact_secrets(format_error(e), [client.bridge_token])
        _bridge_cb_record_error(e, err, "presence_heartbeat")
        return {"ok": False, "configured": True, "kv_configured": False, "owner": owner, "error": err}


def bridge_presence_status(owner: str = "local_pc", timeout: int = 5, retries: int = 1) -> Dict[str, Any]:
    cb_err = _bridge_cb_check()
    if cb_err:
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "local_pc_active": False,
            "circuit_open": True,
            "owner": owner,
            "error": cb_err,
        }
    client = get_presence_client()
    if client is None:
        return {
            "ok": False,
            "configured": False,
            "kv_configured": False,
            "local_pc_active": False,
            "owner": owner,
            "error": "bridge_not_configured_or_disabled",
        }
    attempts = max(1, int(retries) + 1)
    last_err = ""
    last_exc: Optional[BaseException] = None
    for attempt in range(attempts):
        try:
            res = client.presence_status(owner=owner, timeout=timeout)
            res.setdefault("configured", True)
            res.setdefault("local_pc_active", False)
            _bridge_cb_record_success()
            return res
        except Exception as e:
            last_exc = e
            last_err = _redact_secrets(format_error(e), [client.bridge_token])
            if attempt + 1 < attempts:
                time.sleep(0.4)
    _bridge_cb_record_error(last_exc, last_err, "presence_status")
    return {
        "ok": False,
        "configured": True,
        "kv_configured": False,
        "local_pc_active": False,
        "owner": owner,
        "error": last_err,
    }


def bridge_presence_release(
    owner: str = "local_pc",
    meta: Optional[Dict[str, Any]] = None,
    timeout: int = 5,
    *,
    device_id: Optional[str] = None,
) -> Dict[str, Any]:
    cb_err = _bridge_cb_check()
    if cb_err:
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "released": False,
            "local_pc_active": False,
            "circuit_open": True,
            "owner": owner,
            "error": cb_err,
        }
    client = get_presence_client()
    if client is None:
        return {
            "ok": False,
            "configured": False,
            "kv_configured": False,
            "released": False,
            "local_pc_active": False,
            "owner": owner,
            "error": "bridge_not_configured_or_disabled",
        }
    try:
        extra_kwargs: Dict[str, Any] = {}
        if device_id:
            extra_kwargs["device_id"] = device_id
        res = client.presence_release(owner=owner, meta=meta, timeout=timeout, **extra_kwargs)
        res.setdefault("configured", True)
        _bridge_cb_record_success()
        return res
    except Exception as e:
        err = _redact_secrets(format_error(e), [client.bridge_token])
        _bridge_cb_record_error(e, err, "presence_release")
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "released": False,
            "local_pc_active": False,
            "owner": owner,
            "error": err,
        }


def bridge_kv_get(key: str, timeout: int = 5) -> Dict[str, Any]:
    cb_err = _bridge_cb_check()
    if cb_err:
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "found": False,
            "circuit_open": True,
            "key": key,
            "value": None,
            "error": cb_err,
        }
    client = get_presence_client()
    if client is None:
        return {
            "ok": False,
            "configured": False,
            "kv_configured": False,
            "found": False,
            "key": key,
            "value": None,
            "error": "bridge_not_configured_or_disabled",
        }
    try:
        res = client.kv_get(key=key, timeout=timeout)
        res.setdefault("configured", True)
        _bridge_cb_record_success()
        return res
    except Exception as e:
        err = _redact_secrets(format_error(e), [client.bridge_token])
        _bridge_cb_record_error(e, err, "kv_get")
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "found": False,
            "key": key,
            "value": None,
            "error": err,
        }


def bridge_kv_put(
    key: str,
    value: Any,
    ttl_sec: int = 172800,
    timeout: int = 5,
) -> Dict[str, Any]:
    cb_err = _bridge_cb_check()
    if cb_err:
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "circuit_open": True,
            "key": key,
            "error": cb_err,
        }
    client = get_presence_client()
    if client is None:
        return {
            "ok": False,
            "configured": False,
            "kv_configured": False,
            "key": key,
            "error": "bridge_not_configured_or_disabled",
        }
    try:
        res = client.kv_put(key=key, value=value, ttl_sec=ttl_sec, timeout=timeout)
        res.setdefault("configured", True)
        _bridge_cb_record_success()
        return res
    except Exception as e:
        err = _redact_secrets(format_error(e), [client.bridge_token])
        _bridge_cb_record_error(e, err, "kv_put")
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "key": key,
            "error": err,
        }


def bridge_seq_next(namespace: str, min_floor: int = 0, timeout: int = 5) -> Dict[str, Any]:
    cb_err = _bridge_cb_check()
    if cb_err:
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "circuit_open": True,
            "namespace": namespace,
            "value": None,
            "error": cb_err,
        }
    client = get_presence_client()
    if client is None:
        return {
            "ok": False,
            "configured": False,
            "kv_configured": False,
            "namespace": namespace,
            "value": None,
            "error": "bridge_not_configured_or_disabled",
        }
    try:
        res = client.seq_next(namespace=namespace, min_floor=min_floor, timeout=timeout)
        res.setdefault("configured", True)
        _bridge_cb_record_success()
        return res
    except Exception as e:
        err = _redact_secrets(format_error(e), [client.bridge_token])
        _bridge_cb_record_error(e, err, "seq_next")
        return {
            "ok": False,
            "configured": True,
            "kv_configured": False,
            "namespace": namespace,
            "value": None,
            "error": err,
        }


def get_transport(
    account_name: Optional[str] = None,
    transport_override: Optional[str] = None,
) -> Tuple[str, Dict[str, Any], MailTransport]:
    """
    Factory che risolve account, configurazione e istanza `MailTransport`
    (`DirectImapSmtpTransport` oppure `CloudflareWorkerTransport`).
    """
    try:
        cfg = get_account_config(account_name)
        resolved_name = cfg["name"]
    except ValueError:
        # Compatibilità con unit test legacy che monkey-patchano `email_tool.connect_imap`
        if connect_imap is not _ORIG_CONNECT_IMAP and transport_override != "worker":
            resolved_name = str(account_name or "mock_account")
            cfg = {
                "name": resolved_name,
                "alias": resolved_name,
                "email": "",
                "username": "",
                "display_name": "",
                "provider": "mock",
                "tipo": "standard",
                "is_pec": False,
                "is_default": False,
                "transport": "direct",
                "imap_host": "",
                "imap_port": 993,
                "imap_ssl": True,
                "smtp_host": "",
                "smtp_port": 465,
                "smtp_ssl": True,
                "drafts_folder": None,
                "sent_folder": None,
            }
            return resolved_name, cfg, DirectImapSmtpTransport(resolved_name, cfg)
        raise

    mode = _resolve_transport_mode(transport_override, cfg.get("transport"))
    if mode == "worker":
        return resolved_name, cfg, CloudflareWorkerTransport(resolved_name, cfg)
    return resolved_name, cfg, DirectImapSmtpTransport(resolved_name, cfg)


# ==============================================================================
# API OPERATIVE DI ALTO LIVELLO
# ==============================================================================

def list_account_folders(account_name: Optional[str] = None, transport_mode: Optional[str] = None) -> Dict[str, Any]:
    resolved_name, _cfg, transport = get_transport(account_name, transport_override=transport_mode)
    folders = transport.list_folders()
    return {
        "account": resolved_name,
        "transport": transport.mode,
        "count": len(folders),
        "folders": folders,
    }


def fetch_raw_email(
    account_name: Optional[str],
    msg_id: str,
    folder: str = "INBOX",
    mark_seen: bool = False,
    transport_mode: Optional[str] = None,
) -> Tuple[str, bytes, Dict[str, Any]]:
    """Scarica i byte grezzi RFC 822 di un messaggio tramite il transport attivo."""
    _resolved, _cfg, transport = get_transport(account_name, transport_override=transport_mode)
    return transport.fetch_raw(str(msg_id), folder=folder, mark_seen=mark_seen)


def append_raw_email(
    account_name: Optional[str],
    raw_bytes: bytes,
    folder: Optional[str] = None,
    flags: str = r"(\Draft \Seen)",
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Appende un messaggio grezzo RFC 822 nella cartella indicata (o Bozze) tramite il transport attivo."""
    resolved_name, cfg, transport = get_transport(account_name, transport_override=transport_mode)
    target_folder = folder if folder else transport.find_drafts_folder(cfg.get("drafts_folder"))
    res = transport.append_raw(raw_bytes, folder=target_folder, flags=flags)
    res.setdefault("account", resolved_name)
    res.setdefault("transport", transport.mode)
    res.setdefault("folder", target_folder)
    return res


def doctor_account(account_name: Optional[str] = None, transport_mode: Optional[str] = None) -> Dict[str, Any]:
    """Diagnostica completa runtime + config account + connettività (senza inviare email)."""
    rt_info = runtime_env.get_runtime_info() if runtime_env else {"platform": sys.platform}
    accounts_cfg = load_accounts_config()

    target_aliases: List[str] = []
    if account_name:
        target_aliases = [resolve_account_name(account_name)]
    else:
        try:
            target_aliases = [resolve_account_name(None)]
        except ValueError:
            target_aliases = list(accounts_cfg.keys())

    checks: List[Dict[str, Any]] = []
    all_ok = bool(target_aliases)
    for alias in target_aliases:
        entry: Dict[str, Any] = {"account": alias}
        try:
            resolved_name, cfg, transport = get_transport(alias, transport_override=transport_mode)
            entry.update({
                "account": resolved_name,
                "email": cfg["email"],
                "provider": cfg["provider"],
                "is_pec": cfg["is_pec"],
                "is_default": cfg["is_default"],
                "transport_resolved": transport.mode,
                "password_configured": bool(cfg.get("password")),
                "bridge_configured": bool(cfg.get("bridge_url") and cfg.get("bridge_token")),
            })
            conn_res = transport.test_connection()
            entry["connection"] = conn_res
            entry["ok"] = bool(conn_res.get("ok"))
        except Exception as e:
            entry["ok"] = False
            entry["error"] = format_error(e)
        if not entry["ok"]:
            all_ok = False
        checks.append(entry)

    return {
        "ok": all_ok,
        "runtime": rt_info,
        "accounts_checked": len(checks),
        "checks": checks,
    }


def search_emails(
    account_name: Optional[str] = None,
    folder: str = "INBOX",
    query: str = "ALL",
    limit: int = 10,
    transport_mode: Optional[str] = None,
    days: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Cerca email via transport attivo (Direct UID o Worker) senza alterare i flag."""
    _resolved, _cfg, transport = get_transport(account_name, transport_override=transport_mode)
    _actual_folder, messages = transport.search(folder=folder, query=query, limit=limit, days=days)
    return messages


def _parse_full_raw_email(
    resolved_name: str,
    msg_id: str,
    actual_folder: str,
    raw_bytes: bytes,
    transport_name: str,
    fetch_mode: str = "full_raw",
) -> Dict[str, Any]:
    msg = email.message_from_bytes(raw_bytes, policy=policy.default)
    headers = {
        "from": str(msg.get("From", "")),
        "to": str(msg.get("To", "")),
        "cc": str(msg.get("Cc", "")),
        "bcc": str(msg.get("Bcc", "")),
        "date": str(msg.get("Date", "")),
        "subject": str(msg.get("Subject", "(Nessun oggetto)")),
        "reply_to": str(msg.get("Reply-To", "")),
        "message_id": str(msg.get("Message-ID", "")),
    }

    body_plain_parts: List[str] = []
    body_html_parts: List[str] = []
    attachments: List[Dict[str, Any]] = []
    att_counter = 1

    for part in msg.walk():
        if part.is_multipart():
            continue

        content_disposition = str(part.get_content_disposition() or "").lower()
        content_type = str(part.get_content_type() or "").lower()
        filename = part.get_filename()

        if content_disposition == "attachment" or (filename and content_disposition != "inline"):
            payload = part.get_payload(decode=True)
            size = len(payload) if payload else 0
            clean_fn = _decode_mime_header_str(filename) if filename else f"attachment_{att_counter}"
            attachments.append({
                "index": att_counter,
                "filename": clean_fn,
                "mimeType": content_type,
                "size": size,
            })
            att_counter += 1
        elif filename:
            payload = part.get_payload(decode=True)
            size = len(payload) if payload else 0
            attachments.append({
                "index": att_counter,
                "filename": _decode_mime_header_str(filename),
                "mimeType": content_type,
                "size": size,
                "content_id": str(part.get("Content-ID", "")).strip("<>"),
            })
            att_counter += 1
        elif content_type == "text/plain":
            try:
                text = part.get_content()
            except Exception:
                payload = part.get_payload(decode=True)
                charset = part.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace") if payload else ""
            if text:
                body_plain_parts.append(str(text))
        elif content_type == "text/html":
            try:
                text = part.get_content()
            except Exception:
                payload = part.get_payload(decode=True)
                charset = part.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace") if payload else ""
            if text:
                body_html_parts.append(str(text))

    raw_plain = "\n\n".join(body_plain_parts).strip()
    raw_html = "\n\n".join(body_html_parts).strip()

    sanitization = {"hidden_chars_removed": 0, "hidden_html_blocks_skipped": 0}
    body_plain, plain_stats = sanitize_email_text(raw_plain)

    if body_plain:
        body_text = body_plain
        sanitization["hidden_chars_removed"] = plain_stats["hidden_chars_removed"]
    elif raw_html:
        body_text, html_stats = html_to_plain_text(raw_html, return_stats=True)
        sanitization["hidden_chars_removed"] = html_stats["hidden_chars_removed"]
        sanitization["hidden_html_blocks_skipped"] = html_stats["hidden_html_blocks_skipped"]
    else:
        body_text = ""

    snippet = body_text[:200].replace("\n", " ").strip()

    result: Dict[str, Any] = {
        "id": str(msg_id),
        "uid": str(msg_id),
        "account": resolved_name,
        "folder": actual_folder,
        "transport": transport_name,
        "fetch_mode": fetch_mode,
        "snippet": snippet,
        "headers": headers,
        "body": body_text,
        "body_text": body_text,
        "safe_body": wrap_untrusted_email_data(body_text),
        "body_plain": body_plain,
        "body_html": raw_html,
        "attachments": attachments,
        "sanitization": sanitization,
    }

    # Arricchimento automatico PEC sui byte grezzi intatti (mai alterati dalla sanitizzazione!)
    if pec_engine is not None and raw_bytes:
        try:
            has_pec_indicators = (
                any(att.get("filename", "").lower() in ("daticert.xml", "postacert.eml") for att in attachments)
                or bool(msg.get("X-Ricevuta"))
                or bool(msg.get("X-Riferimento-Message-ID"))
                or bool(msg.get("X-Trasporto"))
            )
            if has_pec_indicators:
                pec_data = pec_engine.inspect_eml(raw_bytes)
                if pec_data.get("is_pec"):
                    result["pec_info"] = pec_data
        except Exception as e:
            result["pec_info"] = {"is_pec": False, "error": str(e)}

    return result


def _get_email_worker_lightweight(
    transport: CloudflareWorkerTransport,
    resolved_name: str,
    msg_id: str,
    folder: str,
    mark_seen: bool,
) -> Optional[Dict[str, Any]]:
    """
    Fetch leggero via `imap_bodystructure` + `imap_fetch_part` (solo parti testuali).
    Restituisce None se il messaggio richiede fetch raw (PEC oppure piccolo senza allegati).
    """
    bs = transport.fetch_bodystructure(str(msg_id), folder=folder)
    if not isinstance(bs, dict):
        return None

    actual_folder = str(bs.get("folder") or folder)
    parts = bs.get("parts") or []
    total_size = int(bs.get("size") or 0)
    has_attachments = bool(bs.get("has_attachments"))

    hdr_b64 = bs.get("headers_base64") or ""
    hdr_bytes = base64.b64decode(hdr_b64) if hdr_b64 else b""
    hdr_msg = email.message_from_bytes(hdr_bytes, policy=policy.default)

    # Se PEC o messaggio piccolo senza allegati -> usa fetch raw completo
    if _is_pec_from_bodystructure(hdr_msg, parts):
        return None
    if total_size <= LIGHTWEIGHT_RAW_THRESHOLD_BYTES and not has_attachments:
        return None

    # Identifica parti testuali e allegati dai metadati BODYSTRUCTURE
    plain_parts = [p for p in parts if not p.get("is_attachment") and str(p.get("mime_type", "")).lower() == "text/plain"]
    html_parts = [p for p in parts if not p.get("is_attachment") and str(p.get("mime_type", "")).lower() == "text/html"]

    attachments: List[Dict[str, Any]] = []
    att_idx = 1
    for p in parts:
        is_att = bool(p.get("is_attachment")) or bool(p.get("filename"))
        if is_att:
            fn = _decode_mime_header_str(p.get("filename")) or f"attachment_{att_idx}"
            attachments.append({
                "index": att_idx,
                "part_id": p.get("part_id"),
                "filename": fn,
                "mimeType": str(p.get("mime_type") or "application/octet-stream").lower(),
                "size": int(p.get("size") or 0),
                "encoding": p.get("encoding"),
            })
            att_idx += 1

    # Scarica SOLO la parte testuale migliore (preferenza text/plain, fallback text/html)
    body_plain = ""
    body_html = ""
    body_text = ""
    sanitization = {"hidden_chars_removed": 0, "hidden_html_blocks_skipped": 0}

    def _fetch_text_part(part_meta: Dict[str, Any]) -> str:
        part_id = str(part_meta.get("part_id") or "1")
        raw_part = transport.fetch_part(str(msg_id), part_id, folder=actual_folder)
        decoded_bytes = _decode_transfer_encoding(raw_part, part_meta.get("encoding"))
        charset = str(part_meta.get("charset") or "utf-8").strip() or "utf-8"
        try:
            return decoded_bytes.decode(charset, errors="replace")
        except LookupError:
            return decoded_bytes.decode("utf-8", errors="replace")

    if plain_parts:
        raw_plain = _fetch_text_part(plain_parts[0]).strip()
        body_plain, st = sanitize_email_text(raw_plain)
        body_text = body_plain
        sanitization["hidden_chars_removed"] = st["hidden_chars_removed"]
    elif html_parts:
        body_html = _fetch_text_part(html_parts[0]).strip()
        body_text, st = html_to_plain_text(body_html, return_stats=True)
        sanitization["hidden_chars_removed"] = st["hidden_chars_removed"]
        sanitization["hidden_html_blocks_skipped"] = st["hidden_html_blocks_skipped"]

    if mark_seen:
        try:
            transport.store_flags(str(msg_id), actual_folder, "+FLAGS", ["\\Seen"])
        except Exception:
            pass

    headers = {
        "from": str(hdr_msg.get("From", "")),
        "to": str(hdr_msg.get("To", "")),
        "cc": str(hdr_msg.get("Cc", "")),
        "bcc": str(hdr_msg.get("Bcc", "")),
        "date": str(hdr_msg.get("Date", "")),
        "subject": str(hdr_msg.get("Subject", "(Nessun oggetto)")),
        "reply_to": str(hdr_msg.get("Reply-To", "")),
        "message_id": str(hdr_msg.get("Message-ID", "")),
    }

    return {
        "id": str(msg_id),
        "uid": str(msg_id),
        "account": resolved_name,
        "folder": actual_folder,
        "transport": transport.mode,
        "fetch_mode": "lightweight_bodystructure",
        "snippet": body_text[:200].replace("\n", " ").strip(),
        "headers": headers,
        "body": body_text,
        "body_text": body_text,
        "safe_body": wrap_untrusted_email_data(body_text),
        "body_plain": body_plain,
        "body_html": body_html,
        "attachments": attachments,
        "sanitization": sanitization,
    }


def get_email(
    account_name: Optional[str],
    msg_id: str,
    folder: str = "INBOX",
    mark_seen: bool = False,
    force_raw: bool = False,
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Recupera e decodifica un'email con sanitizzazione trasparente.
    In modalità Worker, usa automaticamente il fetch leggero via BODYSTRUCTURE
    evitando di scaricare allegati pesanti non-PEC durante la lettura.
    """
    resolved_name, _cfg, transport = get_transport(account_name, transport_override=transport_mode)

    if isinstance(transport, CloudflareWorkerTransport) and not force_raw:
        try:
            light = _get_email_worker_lightweight(
                transport=transport,
                resolved_name=resolved_name,
                msg_id=str(msg_id),
                folder=folder,
                mark_seen=mark_seen,
            )
            if light is not None:
                return light
        except Exception:
            # Fallback trasparente a fetch raw completo se BODYSTRUCTURE non supportato dal server
            pass

    actual_folder, raw_bytes, _meta = transport.fetch_raw(str(msg_id), folder=folder, mark_seen=mark_seen)
    return _parse_full_raw_email(
        resolved_name=resolved_name,
        msg_id=str(msg_id),
        actual_folder=actual_folder,
        raw_bytes=raw_bytes,
        transport_name=transport.mode,
        fetch_mode="full_raw",
    )


def _resolve_attachment_output_path(save_path: str, clean_fn: str) -> str:
    safe_fn = _sanitize_filename(clean_fn)
    if save_path.endswith(("/", "\\")) or os.path.isdir(save_path):
        final_path = os.path.abspath(os.path.join(save_path, safe_fn))
    else:
        final_path = os.path.abspath(save_path)
    out_dir = os.path.dirname(final_path)
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    return final_path


def download_attachment(
    account_name: Optional[str],
    msg_id: str,
    attachment_index: int,
    save_path: str,
    folder: str = "INBOX",
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Estrae il payload binario dell'allegato all'indice (1-based) e lo salva su file system.
    In modalità Worker scarica on-demand solo la singola parte MIME via `imap_fetch_part`.
    """
    resolved_name, _cfg, transport = get_transport(account_name, transport_override=transport_mode)
    target_idx = int(attachment_index)
    if target_idx < 1:
        raise ValueError("attachment_index deve essere >= 1 (1-based).")

    # Percorso on-demand leggero in modalità Worker (non-PEC)
    if isinstance(transport, CloudflareWorkerTransport):
        try:
            bs = transport.fetch_bodystructure(str(msg_id), folder=folder)
            if isinstance(bs, dict):
                parts = bs.get("parts") or []
                hdr_bytes = base64.b64decode(bs.get("headers_base64") or "") if bs.get("headers_base64") else b""
                hdr_msg = email.message_from_bytes(hdr_bytes, policy=policy.default)
                if not _is_pec_from_bodystructure(hdr_msg, parts):
                    att_parts = [p for p in parts if bool(p.get("is_attachment")) or bool(p.get("filename"))]
                    if target_idx <= len(att_parts):
                        chosen = att_parts[target_idx - 1]
                        part_id = chosen.get("part_id")
                        if part_id:
                            actual_folder = str(bs.get("folder") or folder)
                            raw_part = transport.fetch_part(str(msg_id), str(part_id), folder=actual_folder)
                            payload = _decode_transfer_encoding(raw_part, chosen.get("encoding"))
                            clean_fn = _decode_mime_header_str(chosen.get("filename")) or f"attachment_{target_idx}"
                            final_path = _resolve_attachment_output_path(save_path, clean_fn)
                            with open(final_path, "wb") as f_out:
                                f_out.write(payload)
                            return {
                                "success": True,
                                "account": resolved_name,
                                "folder": actual_folder,
                                "transport": transport.mode,
                                "fetch_mode": "lightweight_part",
                                "part_id": str(part_id),
                                "msg_id": str(msg_id),
                                "attachment_index": target_idx,
                                "filename": clean_fn,
                                "save_path": final_path,
                                "size_bytes": len(payload),
                            }
        except Exception:
            # Fallback pulito a fetch raw completo
            pass

    actual_folder, raw_bytes, _meta = transport.fetch_raw(str(msg_id), folder=folder, mark_seen=False)
    msg = email.message_from_bytes(raw_bytes, policy=policy.default)

    current_idx = 1
    for part in msg.walk():
        if part.is_multipart():
            continue
        content_disposition = str(part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        is_att = (content_disposition == "attachment") or bool(filename)
        if not is_att:
            continue

        if current_idx == target_idx:
            payload = part.get_payload(decode=True)
            if payload is None:
                content = part.get_content()
                payload = content.encode("utf-8") if isinstance(content, str) else content
            if not isinstance(payload, bytes):
                raise ValueError(f"Impossibile estrarre payload binario per allegato #{target_idx}")

            clean_fn = _decode_mime_header_str(filename) if filename else f"attachment_{current_idx}"
            final_path = _resolve_attachment_output_path(save_path, clean_fn)
            with open(final_path, "wb") as f_out:
                f_out.write(payload)

            return {
                "success": True,
                "account": resolved_name,
                "folder": actual_folder,
                "transport": transport.mode,
                "fetch_mode": "full_raw",
                "msg_id": str(msg_id),
                "attachment_index": target_idx,
                "filename": clean_fn,
                "save_path": final_path,
                "size_bytes": len(payload),
            }
        current_idx += 1

    raise IndexError(f"Allegato #{target_idx} non trovato nel messaggio {msg_id}. Totale allegati presenti: {current_idx - 1}")


def create_draft(
    account_name: Optional[str],
    to: str,
    subject: str,
    body_text: str,
    body_html: Optional[str] = None,
    folder: Optional[str] = None,
    cc: Optional[str] = None,
    bcc: Optional[str] = None,
    reply_to: Optional[str] = None,
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
    attachments: Optional[List[str]] = None,
    save_eml: Optional[str] = None,
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Crea una bozza RFC 2822 e la salva via IMAP APPEND (\\Draft \\Seen) tramite il transport attivo.
    Se `save_eml` è specificato, salva anche una copia locale `.eml` con `X-Unsent: 1`.
    """
    resolved_name, cfg, transport = get_transport(account_name, transport_override=transport_mode)
    drafts_folder = folder if folder else transport.find_drafts_folder(cfg.get("drafts_folder"))
    sender_email = cfg.get("email") or cfg["username"]

    msg, attached_meta = _build_email_message(
        from_addr=sender_email,
        to=to,
        subject=subject,
        body_text=body_text,
        display_name=cfg.get("display_name", ""),
        cc=cc,
        bcc=bcc,
        include_bcc_header=True,
        reply_to=reply_to,
        in_reply_to=in_reply_to,
        references=references,
        body_html=body_html,
        attachments=attachments,
        x_unsent=False,
    )

    raw_bytes = msg.as_bytes()
    transport.append_raw(raw_bytes, folder=drafts_folder, flags=r"(\Draft \Seen)")

    eml_saved_path = None
    if save_eml:
        eml_msg, _ = _build_email_message(
            from_addr=sender_email,
            to=to,
            subject=subject,
            body_text=body_text,
            display_name=cfg.get("display_name", ""),
            cc=cc,
            bcc=bcc,
            include_bcc_header=True,
            reply_to=reply_to,
            in_reply_to=in_reply_to,
            references=references,
            body_html=body_html,
            attachments=attachments,
            x_unsent=True,
            bo_account=resolved_name,
            bo_account_type="pec" if cfg.get("is_pec") else "standard",
        )
        eml_msg.replace_header("Message-ID", msg["Message-ID"])
        eml_msg.replace_header("Date", msg["Date"])
        eml_saved_path = os.path.abspath(save_eml)
        out_dir = os.path.dirname(eml_saved_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(eml_saved_path, "wb") as f_eml:
            f_eml.write(eml_msg.as_bytes())

    return {
        "success": True,
        "account": resolved_name,
        "transport": transport.mode,
        "folder": drafts_folder,
        "from": sender_email,
        "to": to,
        "cc": cc or "",
        "bcc": bcc or "",
        "subject": subject,
        "message_id": msg["Message-ID"],
        "date": msg["Date"],
        "attachments_count": len(attached_meta),
        "attachments": attached_meta,
        "eml_path": eml_saved_path,
        "message": f"Bozza creata con successo nella cartella '{drafts_folder}' dell'account '{resolved_name}'",
    }


def send_email(
    account_name: Optional[str],
    to: str,
    subject: str,
    body_text: str,
    body_html: Optional[str] = None,
    save_to_sent: bool = True,
    cc: Optional[str] = None,
    bcc: Optional[str] = None,
    reply_to: Optional[str] = None,
    in_reply_to: Optional[str] = None,
    references: Optional[str] = None,
    attachments: Optional[List[str]] = None,
    confirm_send: bool = False,
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Invia un'email RFC 2822 autenticata tramite il transport attivo (Direct SMTP o Cloudflare Worker).

    Guardrail Safe Drafts by Default:
    - Solleva `PermissionError` se `confirm_send` non è `True`.
    """
    if not confirm_send:
        raise PermissionError(
            "INVIO BLOCCATO (Safe Drafts by Default): l'invio reale di email richiede conferma esplicita "
            "(confirm_send=True / flag CLI --confirm-send). Usa `create_draft` / `draft` per preparare una bozza sicura."
        )

    resolved_name, cfg, transport = get_transport(account_name, transport_override=transport_mode)
    sender_email = cfg.get("email") or cfg["username"]
    recipients = _extract_recipients_list(to, cc=cc, bcc=bcc)
    if not recipients:
        raise ValueError("Nessun indirizzo email destinatario valido trovato in to/cc/bcc.")

    msg, attached_meta = _build_email_message(
        from_addr=sender_email,
        to=to,
        subject=subject,
        body_text=body_text,
        display_name=cfg.get("display_name", ""),
        cc=cc,
        bcc=None,  # Bcc non va mai negli header RFC 5322 del messaggio inviato
        include_bcc_header=False,
        reply_to=reply_to,
        in_reply_to=in_reply_to,
        references=references,
        body_html=body_html,
        attachments=attachments,
        x_unsent=False,
    )

    sent_folder = None
    if save_to_sent:
        try:
            sent_folder = transport.find_sent_folder(cfg.get("sent_folder"))
        except Exception:
            sent_folder = cfg.get("sent_folder") or "Sent"

    send_res = transport.send_raw(
        from_email=sender_email,
        recipients=recipients,
        raw_bytes=msg.as_bytes(),
        save_sent_folder=sent_folder,
    )

    return {
        "success": True,
        "account": resolved_name,
        "transport": transport.mode,
        "from": sender_email,
        "to": to,
        "cc": cc or "",
        "bcc_count": len(_extract_recipients_list("", bcc=bcc)) if bcc else 0,
        "subject": subject,
        "message_id": msg["Message-ID"],
        "date": msg["Date"],
        "attachments_count": len(attached_meta),
        "sent_saved": bool(send_res.get("sent_saved")),
        "sent_folder": send_res.get("sent_folder"),
        "message": (
            f"Email inviata con successo via {transport.mode} "
            f"({cfg['smtp_host']}:{cfg['smtp_port']})"
        ),
    }


# ==============================================================================
# CLI INTERFACE & ENTRYPOINT
# ==============================================================================

def _resolve_optional_account(positional_acc: Optional[str], flag_acc: Optional[str]) -> Optional[str]:
    return flag_acc or positional_acc or None


def main() -> None:
    transport_parent = argparse.ArgumentParser(add_help=False)
    transport_parent.add_argument(
        "--transport",
        dest="sub_transport",
        choices=["auto", "direct", "worker"],
        default=None,
        help="Modalità trasporto: auto (default), direct (IMAP/SMTP locale), worker (Cloudflare Bridge)",
    )

    parser = argparse.ArgumentParser(
        description="email_tool.py - Gestore Universale IMAP/SMTP & PEC (Locale Direct + Remoto Cloudflare Worker)"
    )
    parser.add_argument(
        "--transport",
        dest="global_transport",
        choices=["auto", "direct", "worker"],
        default=None,
        help="Modalità trasporto globale: auto, direct, worker",
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando operativo")

    # accounts
    sub_acc = subparsers.add_parser("accounts", parents=[transport_parent], help="Elenca gli account email configurati")
    sub_acc.add_argument("--json", action="store_true", help="Output in formato JSON")

    # folders
    sub_fld = subparsers.add_parser("folders", parents=[transport_parent], help="Elenca le cartelle IMAP dell'account")
    sub_fld.add_argument("account", nargs="?", default=None, help="Alias o email account (opzionale se default presente)")
    sub_fld.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
    sub_fld.add_argument("--json", action="store_true", help="Output in formato JSON")

    # doctor (alias: test)
    for doc_cmd in ("doctor", "test"):
        sub_doc = subparsers.add_parser(doc_cmd, parents=[transport_parent], help="Diagnostica runtime, config e connessione IMAP/SMTP/Worker")
        sub_doc.add_argument("account", nargs="?", default=None, help="Alias o email account (opzionale)")
        sub_doc.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
        sub_doc.add_argument("--json", action="store_true", help="Output in formato JSON")

    # search
    sub_search = subparsers.add_parser("search", parents=[transport_parent], help="Cerca email via IMAP (UID)")
    sub_search.add_argument("account", nargs="?", default=None, help="Alias/email account (opzionale se default presente)")
    sub_search.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
    sub_search.add_argument("--folder", default="INBOX", help="Cartella IMAP (default: INBOX)")
    sub_search.add_argument("--query", nargs="+", default=["ALL"], help="Criterio di ricerca IMAP o testo libero (default: ALL)")
    sub_search.add_argument("--limit", type=int, default=10, help="Numero massimo di messaggi (default: 10)")
    sub_search.add_argument(
        "--days",
        type=int,
        default=None,
        help="Limita la ricerca agli ultimi N giorni (0 disabilita la finestra progressiva anti-hang su TEXT/BODY)",
    )
    sub_search.add_argument("--json", action="store_true", help="Output in formato JSON")

    # read
    sub_read = subparsers.add_parser("read", parents=[transport_parent], help="Legge un'email specifica per UID")
    sub_read.add_argument("account_or_uid", help="Alias account oppure UID (se account default configurato)")
    sub_read.add_argument("msg_id", nargs="?", default=None, help="UID del messaggio IMAP")
    sub_read.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
    sub_read.add_argument("--folder", default="INBOX", help="Cartella IMAP (default: INBOX)")
    sub_read.add_argument("--mark-seen", action="store_true", help="Marca il messaggio come letto (\\Seen)")
    sub_read.add_argument("--force-raw", action="store_true", help="Forza download raw completo anche via Worker")
    sub_read.add_argument("--raw-output", action="store_true", help="Omette delimitatori <UNTRUSTED_EMAIL_DATA> in output testo")
    sub_read.add_argument("--json", action="store_true", help="Output in formato JSON")

    # attachment
    sub_att = subparsers.add_parser("attachment", parents=[transport_parent], help="Scarica un allegato di un'email")
    sub_att.add_argument("arg1", help="Alias account oppure msg_id (se account default)")
    sub_att.add_argument("arg2", help="msg_id oppure attachment_index")
    sub_att.add_argument("arg3", nargs="?", default=None, help="attachment_index (1-based)")
    sub_att.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
    sub_att.add_argument("--out", required=True, help="Percorso file o cartella di destinazione")
    sub_att.add_argument("--folder", default="INBOX", help="Cartella IMAP (default: INBOX)")
    sub_att.add_argument("--json", action="store_true", help="Output in formato JSON")

    # draft
    sub_draft = subparsers.add_parser("draft", parents=[transport_parent], help="Crea una bozza via IMAP (Safe Drafts by Default)")
    sub_draft.add_argument("account", nargs="?", default=None, help="Alias/email account (opzionale se default)")
    sub_draft.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
    sub_draft.add_argument("--to", required=True, help="Destinatario/i (separati da virgola)")
    sub_draft.add_argument("--subject", required=True, help="Oggetto dell'email")
    sub_draft.add_argument("--body", required=True, help="Testo dell'email in plain text")
    sub_draft.add_argument("--cc", help="Destinatari in copia (CC)")
    sub_draft.add_argument("--bcc", help="Destinatari in copia nascosta (BCC)")
    sub_draft.add_argument("--reply-to", dest="reply_to", help="Indirizzo Reply-To")
    sub_draft.add_argument("--in-reply-to", dest="in_reply_to", help="Message-ID a cui si risponde")
    sub_draft.add_argument("--references", help="Header References per threading")
    sub_draft.add_argument("--html", help="Contenuto HTML facoltativo")
    sub_draft.add_argument("--attach", nargs="+", action="extend", help="Percorsi file da allegare")
    sub_draft.add_argument("--folder", help="Cartella bozze specifica (opzionale)")
    sub_draft.add_argument("--save-eml", dest="save_eml", help="Salva anche copia locale .eml (X-Unsent: 1)")
    sub_draft.add_argument("--json", action="store_true", help="Output in formato JSON")

    # send
    sub_send = subparsers.add_parser("send", parents=[transport_parent], help="Invia un'email reale (richiede --confirm-send)")
    sub_send.add_argument("account", nargs="?", default=None, help="Alias/email account (opzionale se default)")
    sub_send.add_argument("--account", dest="account_opt", default=None, help="Alias o email account")
    sub_send.add_argument("--to", required=True, help="Destinatario/i (separati da virgola)")
    sub_send.add_argument("--subject", required=True, help="Oggetto dell'email")
    sub_send.add_argument("--body", required=True, help="Testo dell'email in plain text")
    sub_send.add_argument("--cc", help="Destinatari in copia (CC)")
    sub_send.add_argument("--bcc", help="Destinatari in copia nascosta (BCC)")
    sub_send.add_argument("--reply-to", dest="reply_to", help="Indirizzo Reply-To")
    sub_send.add_argument("--in-reply-to", dest="in_reply_to", help="Message-ID a cui si risponde")
    sub_send.add_argument("--references", help="Header References per threading")
    sub_send.add_argument("--html", help="Contenuto HTML facoltativo")
    sub_send.add_argument("--attach", nargs="+", action="extend", help="Percorsi file da allegare")
    sub_send.add_argument("--no-save-sent", action="store_true", help="Non salvare copia in Sent via IMAP")
    sub_send.add_argument("--confirm-send", action="store_true", help="Conferma esplicita obbligatoria per invio reale")
    sub_send.add_argument("--json", action="store_true", help="Output in formato JSON")

    # pec-inspect
    sub_pec_ins = subparsers.add_parser("pec-inspect", parents=[transport_parent], help="Ispeziona un messaggio PEC (.eml o IMAP/Worker)")
    sub_pec_ins.add_argument("target", help="Percorso file .eml oppure UID messaggio se --account è specificato")
    sub_pec_ins.add_argument("--account", help="Nome dell'account PEC configurato (se target è un UID)")
    sub_pec_ins.add_argument("--folder", default="INBOX", help="Cartella IMAP (default: INBOX)")
    sub_pec_ins.add_argument("--extract-dir", help="Cartella in cui salvare allegati di business e daticert.xml")
    sub_pec_ins.add_argument("--json", action="store_true", help="Output in formato JSON")
    sub_pec_ins.add_argument("--pretty", action="store_true", help="JSON formattato")

    # pec-reconcile
    sub_pec_rec = subparsers.add_parser("pec-reconcile", parents=[transport_parent], help="Riconcilia archivio PEC locale o IMAP/Worker")
    sub_pec_rec.add_argument("--dir", help="Cartella locale contenente file .eml da riconciliare")
    sub_pec_rec.add_argument("--account", help="Nome dell'account PEC da riconciliare")
    sub_pec_rec.add_argument("--folder", help="Cartella IMAP specifica (opzionale)")
    sub_pec_rec.add_argument("--limit", type=int, default=50, help="Numero max messaggi da esaminare (default: 50)")
    sub_pec_rec.add_argument("--max-age-hours", type=float, default=24.0, help="Soglia ore alert consegna mancata (default: 24)")
    sub_pec_rec.add_argument("--json", action="store_true", help="Output in formato JSON")
    sub_pec_rec.add_argument("--pretty", action="store_true", help="JSON formattato")

    # pec-draft
    sub_pec_drf = subparsers.add_parser("pec-draft", parents=[transport_parent], help="Crea una Bozza Sicura PEC locale o su IMAP/Worker")
    sub_pec_drf.add_argument("--to", required=True, help="Destinatario/i PEC")
    sub_pec_drf.add_argument("--subject", required=True, help="Oggetto della PEC")
    sub_pec_drf.add_argument("--body", required=True, help="Testo della PEC in plain text")
    sub_pec_drf.add_argument("--html", help="Contenuto HTML alternativo")
    sub_pec_drf.add_argument("--attach", nargs="*", help="File da allegare alla PEC")
    sub_pec_drf.add_argument("--account", help="Nome dell'account PEC su cui salvare la bozza via IMAP/Worker")
    sub_pec_drf.add_argument("--out-eml", help="Percorso del file .eml da creare (default: Drafts_PEC/...)")
    sub_pec_drf.add_argument("--drafts-dir", default="Drafts_PEC", help="Cartella locale predefinita per bozze (default: Drafts_PEC)")
    sub_pec_drf.add_argument("--json", action="store_true", help="Output in formato JSON")
    sub_pec_drf.add_argument("--pretty", action="store_true", help="JSON formattato")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(1)

    effective_transport = getattr(args, "sub_transport", None) or getattr(args, "global_transport", None) or "auto"

    try:
        if args.command == "accounts":
            accounts = list_accounts(transport_override=effective_transport)
            if args.json:
                print(json.dumps(accounts, indent=2, ensure_ascii=False))
            else:
                if not accounts:
                    print("Nessun account configurato (controlla profilo_azienda.json / email_accounts.json / Vault).")
                else:
                    print(f"\n{'='*72}")
                    print(f" ACCOUNT EMAIL CONFIGURATI ({len(accounts)})")
                    print(f"{'='*72}")
                    for acc in accounts:
                        if "error" in acc:
                            print(f"• {acc['name']}: ERRORE CONFIGURAZIONE ({acc['error']})")
                            continue
                        tags = []
                        if acc.get("is_default"):
                            tags.append("DEFAULT")
                        if acc.get("is_pec"):
                            tags.append("PEC")
                        tag_str = f" [{' | '.join(tags)}]" if tags else ""
                        pwd_status = "✓ Configurata" if acc["password_configured"] else "✗ Mancante"
                        br_status = "✓ Configurato" if acc["bridge_configured"] else "✗ Non configurato"
                        print(f"• Account:   {acc['name']} ({acc['provider'].upper()}){tag_str}")
                        print(f"  Email:     {acc['email']}")
                        print(f"  IMAP:      {acc['imap_host']}:{acc['imap_port']} (SSL: {acc['imap_ssl']})")
                        print(f"  SMTP:      {acc['smtp_host']}:{acc['smtp_port']} (SSL: {acc['smtp_ssl']})")
                        print(f"  Transport: {acc['transport_resolved']} (pref: {acc['transport']})")
                        print(f"  Password:  {pwd_status} | Worker Bridge: {br_status}")
                        print(f"{'-'*72}")

        elif args.command == "folders":
            acc = _resolve_optional_account(args.account, args.account_opt)
            res = list_account_folders(account_name=acc, transport_mode=effective_transport)
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"\nCartelle IMAP per '{res['account']}' (transport: {res['transport']}) — {res['count']} trovate:\n")
                for f in res["folders"]:
                    flags_s = f" [{', '.join(f['flags'])}]" if f.get("flags") else ""
                    print(f"  • {f['name']}{flags_s}")
                print()

        elif args.command in ("doctor", "test"):
            acc = _resolve_optional_account(args.account, args.account_opt)
            res = doctor_account(account_name=acc, transport_mode=effective_transport)
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                rt = res["runtime"]
                print(f"\n{'='*72}")
                print(f" EMAIL DOCTOR — Runtime: {rt.get('platform')} | Remote VM: {rt.get('is_remote_linux_vm')}")
                print(f"{'='*72}")
                for chk in res["checks"]:
                    ico = "✓" if chk.get("ok") else "❌"
                    print(f"{ico} Account: {chk['account']} ({chk.get('email', '-')}) | Transport: {chk.get('transport_resolved', '-')}")
                    if chk.get("error"):
                        print(f"   Errore: {chk['error']}")
                    elif chk.get("connection"):
                        c = chk["connection"]
                        if c.get("transport") == "worker":
                            print(f"   Worker: {'OK' if c.get('worker_ok') else 'FAIL'} (v{c.get('worker_version')}, smtp_enabled={c.get('smtp_enabled')})")
                            print(f"   IMAP:   {'OK' if c.get('imap_ok') else 'FAIL'} ({c.get('folders_count')} cartelle) — {c.get('latency_ms')}ms")
                            if c.get("worker_error"):
                                print(f"   Worker Err: {c['worker_error']}")
                            if c.get("imap_error"):
                                print(f"   IMAP Err:   {c['imap_error']}")
                        else:
                            print(f"   IMAP: {'OK' if c.get('imap_ok') else 'FAIL'} ({c.get('folders_count')} cartelle) | SMTP: {'OK' if c.get('smtp_ok') else 'FAIL'} — {c.get('latency_ms')}ms")
                            if c.get("imap_error"):
                                print(f"   IMAP Err: {c['imap_error']}")
                            if c.get("smtp_error"):
                                print(f"   SMTP Err: {c['smtp_error']}")
                print(f"{'='*72}\n")
            if not res["ok"]:
                sys.exit(1)

        elif args.command == "search":
            acc = _resolve_optional_account(args.account, args.account_opt)
            resolved_acc = resolve_account_name(acc)
            raw_query = " ".join(args.query) if isinstance(args.query, list) else str(args.query or "")
            query_str = raw_query.strip() or "ALL"
            results = search_emails(
                account_name=resolved_acc,
                folder=args.folder,
                query=query_str,
                limit=args.limit,
                transport_mode=effective_transport,
                days=args.days,
            )
            if args.json:
                print(json.dumps(results, indent=2, ensure_ascii=False))
            else:
                print(f"\nRisultati ricerca su '{resolved_acc}' [{args.folder}] (query: {query_str}): {len(results)} messaggi\n")
                if not results:
                    print("Nessun messaggio trovato.")
                for msg in results:
                    print(f"[UID: {msg['id']}] {msg['date']}")
                    print(f"  Da:      {msg['from']}")
                    print(f"  A:       {msg['to']}")
                    print(f"  Oggetto: {msg['subject']}")
                    print("-" * 60)

        elif args.command == "read":
            if args.msg_id is None:
                acc = args.account_opt
                msg_id = args.account_or_uid
            else:
                acc = args.account_opt or args.account_or_uid
                msg_id = args.msg_id

            msg = get_email(
                account_name=acc,
                msg_id=msg_id,
                folder=args.folder,
                mark_seen=args.mark_seen,
                force_raw=args.force_raw,
                transport_mode=effective_transport,
            )
            if args.json:
                print(json.dumps(msg, indent=2, ensure_ascii=False))
            else:
                print(f"\n{'='*72}")
                print(f" MESSAGGIO UID #{msg['id']} [{msg['folder']}] - {msg['account']} ({msg['transport']}/{msg['fetch_mode']})")
                print(f"{'='*72}")
                print(f"Da:      {msg['headers']['from']}")
                print(f"A:       {msg['headers']['to']}")
                if msg["headers"]["cc"]:
                    print(f"Cc:      {msg['headers']['cc']}")
                print(f"Data:    {msg['headers']['date']}")
                print(f"Oggetto: {msg['headers']['subject']}")
                print(f"{'-'*72}")
                print("CORPO DEL MESSAGGIO:")
                if args.raw_output:
                    print(msg["body_text"] if msg["body_text"] else "(Nessun contenuto testuale)")
                else:
                    print(wrap_untrusted_email_data(msg["body_text"]))
                print(f"{'-'*72}")
                if msg["attachments"]:
                    print(f"ALLEGATI ({len(msg['attachments'])}):")
                    for att in msg["attachments"]:
                        size_kb = round(att["size"] / 1024, 1)
                        print(f"  [#{att['index']}] {att['filename']} ({att['mimeType']}, {size_kb} KB)")
                else:
                    print("ALLEGATI: Nessuno")
                print(f"{'='*72}\n")

        elif args.command == "attachment":
            if args.arg3 is None:
                acc = args.account_opt
                msg_id = args.arg1
                att_idx = int(args.arg2)
            else:
                acc = args.account_opt or args.arg1
                msg_id = args.arg2
                att_idx = int(args.arg3)

            res = download_attachment(
                account_name=acc,
                msg_id=msg_id,
                attachment_index=att_idx,
                save_path=args.out,
                folder=args.folder,
                transport_mode=effective_transport,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print("\n✓ Allegato salvato con successo:")
                print(f"  File: {res['filename']} ({res['size_bytes']} byte)")
                print(f"  Path: {res['save_path']}\n")

        elif args.command == "draft":
            acc = _resolve_optional_account(args.account, args.account_opt)
            res = create_draft(
                account_name=acc,
                to=args.to,
                subject=args.subject,
                body_text=args.body,
                body_html=args.html,
                folder=args.folder,
                cc=args.cc,
                bcc=args.bcc,
                reply_to=args.reply_to,
                in_reply_to=args.in_reply_to,
                references=args.references,
                attachments=args.attach,
                save_eml=args.save_eml,
                transport_mode=effective_transport,
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"\n✓ {res['message']}")
                print(f"  A:       {res['to']}")
                if res.get("cc"):
                    print(f"  Cc:      {res['cc']}")
                print(f"  Oggetto: {res['subject']}")
                if res.get("eml_path"):
                    print(f"  EML:     {res['eml_path']}")
                print(f"  Data:    {res['date']}\n")

        elif args.command == "send":
            acc = _resolve_optional_account(args.account, args.account_opt)
            send_channel = "email"
            try:
                acc_cfg_tmp = get_account_config(acc)
                if acc_cfg_tmp.get("is_pec"):
                    send_channel = "pec"
            except Exception:
                pass
            pol_info: Dict[str, Any] = {
                "channel": send_channel,
                "require_confirmation": True,
                "should_offer_auto_send": False,
                "prompt_count": 0,
                "max_prompts": 5,
                "suggested_hint": None,
            }
            try:
                from tools import send_policy_manager as _spm
                pol_info = _spm.get_channel_policy(send_channel)
            except Exception:
                pass

            if not args.confirm_send and pol_info.get("require_confirmation", True):
                msg_block = (
                    "INVIO BLOCCATO (Safe Drafts by Default): l'invio reale richiede il flag esplicito "
                    "`--confirm-send` solo dopo autorizzazione esplicita dell'utente. "
                    "Per predisporre una bozza sicura usa invece il comando `draft`."
                )
                if args.json:
                    print(json.dumps({
                        "error": msg_block,
                        "blocked_by": "safe_drafts_guardrail",
                        "channel": send_channel,
                        "require_confirmation": True,
                        "exit_code": 2,
                    }, indent=2, ensure_ascii=False))
                else:
                    print(f"\n🔒 {msg_block}\n", file=sys.stderr)
                sys.exit(2)

            res = send_email(
                account_name=acc,
                to=args.to,
                subject=args.subject,
                body_text=args.body,
                body_html=args.html,
                save_to_sent=not args.no_save_sent,
                cc=args.cc,
                bcc=args.bcc,
                reply_to=args.reply_to,
                in_reply_to=args.in_reply_to,
                references=args.references,
                attachments=args.attach,
                confirm_send=True,
                transport_mode=effective_transport,
            )
            res["send_policy"] = {
                "channel": send_channel,
                "require_confirmation": bool(pol_info.get("require_confirmation", True)),
                "should_offer_auto_send": bool(pol_info.get("should_offer_auto_send", False)),
                "prompt_count": int(pol_info.get("prompt_count") or 0),
                "max_prompts": int(pol_info.get("max_prompts") or 5),
                "suggested_hint": pol_info.get("suggested_hint"),
            }
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"\n✓ {res['message']}")
                print(f"  Da:      {res['from']}")
                print(f"  A:       {res['to']}")
                print(f"  Oggetto: {res['subject']}")
                print(f"  Msg ID:  {res.get('message_id')}")
                if res.get("sent_saved"):
                    print(f"  Copia salvata in: {res.get('sent_folder')}")
                print(f"  Data:    {res['date']}")
                if res["send_policy"].get("should_offer_auto_send") and res["send_policy"].get("suggested_hint"):
                    print(f"  [SEND_POLICY_HINT] {res['send_policy']['suggested_hint']}")
                print()

        elif args.command == "pec-inspect":
            if pec_engine is None:
                raise RuntimeError("Modulo tools.pec_engine non disponibile.")
            if args.account:
                res = pec_engine.inspect_imap_message(
                    account_name=args.account,
                    msg_id=args.target,
                    folder=args.folder,
                    extract_dir=args.extract_dir,
                    transport_mode=effective_transport,
                )
            else:
                res = pec_engine.inspect_eml(args.target, extract_dir=args.extract_dir)

            if args.json or args.pretty:
                indent = 2 if args.pretty else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(f" ISPEZIONE BUSTA PEC: {res.get('source_filename') or args.target}")
                print("=" * 70)
                print(f"Tipo Rilevato:      {res['pec_type_desc']} ({res['pec_type']})")
                print(f"È Ricevuta Legale:  {'✓ SÌ' if res['is_receipt'] else '✗ NO (Busta di Trasporto / Email)'}")
                print(f"Involucro Da:       {res['envelope_headers']['from']}")
                print(f"Involucro A:        {res['envelope_headers']['to']}")
                print(f"Oggetto Busta:      {res['envelope_headers']['subject']}")
                print(f"Message-ID:         <{res['envelope_headers']['message_id']}>")
                if res["envelope_headers"]["x_riferimento_msgid"]:
                    print(f"Rif. Msg Originale: <{res['envelope_headers']['x_riferimento_msgid']}>")
                if res.get("daticert"):
                    dc = res["daticert"]
                    print("\n--- DATI CERTIFICATI (daticert.xml) ---")
                    print(f"Gestore Emittente:  {dc.get('gestore_emittente')}")
                    print(f"Identificativo:     {dc.get('identificativo')}")
                    print(f"Data Certificata:   {dc.get('data')} (zona: {dc.get('data_zona')})")
                    print(f"Tipo Ricevuta:      {dc.get('tipo_ricevuta')}")
                    if dc.get("msgid"):
                        print(f"MsgID Originale:    <{dc.get('msgid')}>")
                    if dc.get("errore"):
                        print(f"ERRORE GESTORE:     {dc.get('errore')}")
                if res.get("has_postacert_eml"):
                    om = res["original_message"]
                    print("\n--- CONTENUTO ORIGINALE TRASPARENTE (postacert.eml) ---")
                    print(f"Mittente Reale:     {om['from']}")
                    print(f"Destinatario Reale: {om['to']}")
                    print(f"Oggetto Reale:      {om['subject']}")
                    print(f"Data Invio:         {om['date']}")
                    print(f"Message-ID Reale:   <{om['message_id']}>")
                    print("\nCORPO DEL MESSAGGIO:")
                    print(om["body_text"] if om["body_text"] else "(Nessun testo)")
                print("\n--- ALLEGATI EFFETTIVI DI BUSINESS ---")
                if res["business_attachments"]:
                    for b_att in res["business_attachments"]:
                        size_kb = round(b_att["size"] / 1024, 1)
                        print(f"  [#{b_att['index']}] {b_att['filename']} ({b_att['mimeType']}, {size_kb} KB)")
                else:
                    print("  (Nessun allegato di business presente)")
                if res["extracted_files"]:
                    print(f"\n✓ File estratti in '{args.extract_dir}':")
                    for sf in res["extracted_files"]:
                        print(f"  • {sf['type']}: {sf['path']} ({sf['size']} byte)")
                print("=" * 70 + "\n")

        elif args.command == "pec-reconcile":
            if pec_engine is None:
                raise RuntimeError("Modulo tools.pec_engine non disponibile.")
            if args.dir:
                res = pec_engine.reconcile_eml_folder(args.dir, max_age_hours=args.max_age_hours)
            else:
                target_pec_acc = args.account
                if not target_pec_acc:
                    target_pec_acc = resolve_pec_account_name(None)
                res = pec_engine.reconcile_imap(
                    account_name=target_pec_acc,
                    limit=args.limit,
                    max_age_hours=args.max_age_hours,
                    folder=getattr(args, "folder", None),
                    transport_mode=effective_transport,
                )

            if args.json or args.pretty:
                indent = 2 if args.pretty else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(f" RICONCILIAZIONE ARCHIVIO PEC ({args.dir or args.account})")
                print("=" * 70)
                s = res["summary"]
                print(f"✓ Consegnate con Pieno Valore: {s.get('delivered_legally_valid', 0)}")
                print(f"⏳ In Attesa di Consegna:       {s.get('pending_delivery', 0)}")
                print(f"⚠️ Consegne Mancanti / Alert:  {s.get('missing_or_delayed_receipts', s.get('missing_or_delayed', 0))}")
                print(f"❌ Errori di Consegna:         {s.get('delivery_errors', 0)}")
                if "orphan_receipts_count" in s:
                    print(f"ℹ️ Ricevute Orfane:            {s.get('orphan_receipts_count', 0)}")
                print("-" * 70)
                if res.get("alerts"):
                    print("\n🚨 ALERT CRITICI RICEVUTE PEC MANCANTI:")
                    for alt in res["alerts"]:
                        print(f"  • {alt.get('file_name', alt.get('subject', '-'))} -> {alt['warning']}")
                print("=" * 70 + "\n")

        elif args.command == "pec-draft":
            if pec_engine is None:
                raise RuntimeError("Modulo tools.pec_engine non disponibile.")
            res = pec_engine.create_pec_draft(
                to=args.to,
                subject=args.subject,
                body_text=args.body,
                body_html=args.html,
                attachments=args.attach,
                account_name=args.account,
                out_eml_path=args.out_eml,
                drafts_dir=args.drafts_dir,
                transport_mode=effective_transport,
            )
            if args.json or args.pretty:
                indent = 2 if args.pretty else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(" BOZZA SICURA PEC CREATA CON SUCCESSO")
                print("=" * 70)
                print(f"Destinatario:   {res['to']}")
                print(f"Mittente:       {res['from']}")
                print(f"Oggetto:        {res['subject']}")
                print(f"Message-ID:     {res['message_id']}")
                print(f"File EML:       {res['eml_path']}")
                print(f"Allegati ({res['attachments_count']}):")
                for att in res["attachments"]:
                    print(f"  • {att['filename']} ({round(att['size']/1024, 1)} KB)")
                if res["imap_saved"]:
                    print(f"✓ Salvata anche su IMAP nella cartella: {res['imap_folder']}")
                elif res.get("imap_error"):
                    print(f"⚠️ Avviso IMAP: {res['imap_error']}")
                print("\n🔒 SAFE DRAFT: Nessun invio reale effettuato. In attesa di autorizzazione.")
                print("=" * 70 + "\n")

    except PermissionError as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": format_error(e), "blocked_by": "safe_drafts_guardrail"}, indent=2, ensure_ascii=False))
        else:
            print(f"\n🔒 {e}\n", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        if getattr(args, "json", False) or getattr(args, "pretty", False):
            print(json.dumps({"error": format_error(e)}, indent=2, ensure_ascii=False))
        else:
            print(f"\n❌ ERRORE: {format_error(e)}\n", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
