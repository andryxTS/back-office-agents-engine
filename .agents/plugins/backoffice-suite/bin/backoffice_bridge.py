#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backoffice_bridge.py
--------------------
Bridge Python deterministico per il server MCP `backoffice-suite` e la MCP App
"Scrivania Safe Drafts & Preventivi" (`ui://backoffice-suite/desk.html`).

Utilizza esclusivamente la libreria standard Python e i moduli core dell'Engine.
Tutti i risultati sono serializzati in JSON UTF-8 su stdout; eventuali errori
diagnostici vanno solo su stderr.
"""

from __future__ import annotations

import datetime
import email
import email.header
import email.policy
import email.utils
import html as html_lib
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ------------------------------------------------------------------------------
# UTF-8 su stdin / stdout / stderr
# ------------------------------------------------------------------------------
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


# ------------------------------------------------------------------------------
# Risoluzione portabile <ENGINE_ROOT>
# ------------------------------------------------------------------------------
def resolve_engine_root() -> Path:
    """
    Risolve `<ENGINE_ROOT>` in modo portabile sia da
    `<ENGINE_ROOT>/.agents/plugins/backoffice-suite/bin/` sia da
    `%USERPROFILE%\\.gemini\\config\\plugins\\backoffice-suite\\bin/`.
    """
    env_dir = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        if (cand / "tools" / "workspace_paths.py").is_file():
            return cand.resolve()

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "tools" / "workspace_paths.py").is_file():
            return parent.resolve()

    home_default = Path.home() / "BackOffice" / "back-office-agents-suite"
    if (home_default / "tools" / "workspace_paths.py").is_file():
        return home_default.resolve()

    cwd = Path.cwd()
    if (cwd / "tools" / "workspace_paths.py").is_file():
        return cwd.resolve()

    if env_dir and Path(env_dir).expanduser().is_dir():
        return Path(env_dir).expanduser().resolve()
    return home_default if home_default.is_dir() else cwd


ENGINE_ROOT = resolve_engine_root()
for _p in (str(ENGINE_ROOT), str(ENGINE_ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import workspace_paths  # noqa: E402


# ------------------------------------------------------------------------------
# Costanti, etichette Zero-Tech e helper generici
# ------------------------------------------------------------------------------
TIMEOUT_READ_SEC = 20
TIMEOUT_ACTION_SEC = 20
TIMEOUT_NETWORK_SEC = 35
MAX_BODY_PREVIEW_CHARS = 240
MAX_SNIPPET_CHARS = 240

STATUS_LABELS: Dict[str, str] = {
    "BOZZA": "Bozza pronta",
    "IN_ATTESA": "In attesa",
    "CHIARIMENTI": "Chiarimenti richiesti",
    "INVIATO": "Inviato",
    "BOZZA_EMAIL": "Bozza email",
    "ACCETTATO": "Accettato",
    "RIFIUTATO": "Rifiutato",
    "ANNULLATO": "Annullato",
    "ARCHIVIATO": "Archiviata",
}

TRIGGER_ZERO_TECH: Dict[str, Tuple[str, str, str]] = {
    "TRIG-PREV-01": (
        "critico",
        "Sconto superiore alla soglia standard",
        "Lo sconto applicato supera la soglia standard: verifica e conferma prima dell'invio.",
    ),
    "TRIG-PREV-02": (
        "avviso",
        "Richiesta incompleta: servono chiarimenti",
        "Mancano alcune informazioni per formulare un'offerta definitiva: richiedi chiarimenti al cliente.",
    ),
    "TRIG-PREV-03": (
        "critico",
        "Attenzione: pagamenti in sospeso in rubrica",
        "Il contatto presenta pagamenti in sospeso in rubrica: verifica le condizioni prima di procedere.",
    ),
    "TRIG-PREV-04": (
        "info",
        "Esiste già un preventivo recente per questo cliente",
        "Risulta già una proposta recente per questo cliente: verifica se aggiornare la versione esistente.",
    ),
    "TRIG-PREV-05": (
        "info",
        "Cliente abituale riconosciuto in rubrica",
        "Cliente già presente in rubrica: applicate le condizioni e il tono dedicati.",
    ),
}

_TECH_JARGON_RE = re.compile(
    r"\b(?:TRIG-PREV-\d+|SYS-\d+|PROC-\d+|APROC-\d+|SQLite|JSON|IMAP|SMTP|CDP|CLI|sidecar)\b",
    re.IGNORECASE,
)
_CLI_FLAG_RE = re.compile(r"\s*\(?--[a-z0-9][a-z0-9-]*\)?", re.IGNORECASE)
_HIDDEN_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")


def _clean_zero_tech(text: Any) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = _HIDDEN_CHARS_RE.sub("", raw)
    cleaned = _CLI_FLAG_RE.sub("", cleaned)
    cleaned = _TECH_JARGON_RE.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return cleaned.strip(" -:")


def _truncate(text: str, limit: int) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip() + "…"


def _norm_path_key(path_str: Optional[str]) -> str:
    if not path_str:
        return ""
    try:
        resolved = str(Path(path_str).expanduser().resolve())
    except Exception:
        resolved = str(path_str)
    resolved = resolved.replace("\\", "/")
    return resolved.lower() if os.name == "nt" else resolved


def _iso_from_mtime(path: Path) -> str:
    try:
        ts = path.stat().st_mtime
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M:%S")
    except OSError:
        return ""


def _decode_mime_header(val: Optional[str]) -> str:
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
        return "".join(chunks).strip()
    except Exception:
        return str(val).strip()


def _html_to_plain(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    lines = [ln.strip() for ln in text.splitlines()]
    out: List[str] = []
    blank = False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(ln)
            blank = False
    return _HIDDEN_CHARS_RE.sub("", "\n".join(out)).strip()


def _plain_to_html(body_text: str) -> str:
    escaped = html_lib.escape(body_text or "")
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", escaped) if p.strip()]
    if not paragraphs:
        return "<html><body><p></p></body></html>"
    html_pars = [f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paragraphs]
    return (
        "<html><body style=\"font-family:Segoe UI,Arial,sans-serif;font-size:14px;"
        "line-height:1.5;color:#1f2937;\">"
        + "".join(html_pars)
        + "</body></html>"
    )


def _attachment_kind(filename: str, content_type: str = "") -> str:
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if ext in ("pdf", "docx", "doc", "xlsx", "xls", "csv", "xml", "p7m", "eml", "png", "jpg", "jpeg", "zip"):
        return ext
    ct = (content_type or "").lower()
    if "pdf" in ct:
        return "pdf"
    if "word" in ct:
        return "docx"
    if "excel" in ct or "spreadsheet" in ct:
        return "xlsx"
    return ext or "file"


def _sanitize_filename(name: str, fallback: str = "allegato.bin") -> str:
    clean = _decode_mime_header(name).strip()
    clean = os.path.basename(clean.replace("\\", "/"))
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", clean).strip(" .")
    if not clean or clean in (".", ".."):
        return fallback
    return clean[:160]


def _extract_email_address(raw_header: str) -> Tuple[str, str]:
    """Restituisce `(display_name, email_address)` normalizzati da un header `To`/`From`."""
    raw = (raw_header or "").strip()
    if not raw:
        return "", ""
    # Gestisce eventuale lista separata da virgola prendendo il primo per display e preservando raw
    if "," in raw:
        addrs = email.utils.getaddresses([raw])
        valid = [a for _, a in addrs if a]
        first_name = addrs[0][0].strip() if addrs else ""
        return first_name, ", ".join(valid) if valid else raw
    name, addr = email.utils.parseaddr(raw)
    return name.strip(), (addr or raw).strip()


def _parse_eml_full(eml_path: Path) -> Dict[str, Any]:
    raw_bytes = eml_path.read_bytes()
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)

    to_raw = _decode_mime_header(msg.get("To"))
    cc_raw = _decode_mime_header(msg.get("Cc"))
    from_raw = _decode_mime_header(msg.get("From"))
    subject = _decode_mime_header(msg.get("Subject"))
    in_reply_to = str(msg.get("In-Reply-To") or "").strip()
    references = str(msg.get("References") or "").strip()
    message_id = str(msg.get("Message-ID") or "").strip()
    reply_to = _decode_mime_header(msg.get("Reply-To"))
    date_hdr = str(msg.get("Date") or "").strip()
    x_unsent = str(msg.get("X-Unsent") or "").strip()
    x_bo_account = str(msg.get("X-BackOffice-Account") or "").strip()
    x_bo_account_type = str(msg.get("X-BackOffice-Account-Type") or "").strip().lower()

    plain_parts: List[str] = []
    html_parts: List[str] = []
    attachments: List[Dict[str, Any]] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            disp = str(part.get_content_disposition() or "").lower()
            ctype = str(part.get_content_type() or "").lower()
            fname = part.get_filename()
            if disp == "attachment" or fname:
                payload = part.get_payload(decode=True) or b""
                decoded_name = _sanitize_filename(fname or "allegato.bin")
                attachments.append({
                    "name": decoded_name,
                    "content_type": ctype or "application/octet-stream",
                    "size_bytes": len(payload),
                    "payload": payload,
                    "kind": _attachment_kind(decoded_name, ctype),
                })
                continue
            if ctype == "text/plain":
                try:
                    plain_parts.append(str(part.get_content()))
                except Exception:
                    p = part.get_payload(decode=True) or b""
                    plain_parts.append(p.decode("utf-8", errors="replace"))
            elif ctype == "text/html":
                try:
                    html_parts.append(str(part.get_content()))
                except Exception:
                    p = part.get_payload(decode=True) or b""
                    html_parts.append(p.decode("utf-8", errors="replace"))
    else:
        ctype = str(msg.get_content_type() or "").lower()
        try:
            content = str(msg.get_content())
        except Exception:
            content = (msg.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
        if ctype == "text/html":
            html_parts.append(content)
        else:
            plain_parts.append(content)

    body_html = "\n".join(html_parts).strip()
    if plain_parts:
        body_text = _HIDDEN_CHARS_RE.sub("", "\n\n".join(plain_parts)).strip()
    elif body_html:
        body_text = _html_to_plain(body_html)
    else:
        body_text = ""

    rec_name, rec_email = _extract_email_address(to_raw)
    return {
        "from_raw": from_raw,
        "to_raw": to_raw,
        "recipient_name": rec_name,
        "recipient_email": rec_email,
        "cc": cc_raw,
        "subject": subject,
        "body_text": body_text,
        "body_html": body_html,
        "in_reply_to": in_reply_to,
        "references": references,
        "message_id": message_id,
        "reply_to": reply_to,
        "date": date_hdr,
        "x_unsent": x_unsent,
        "x_bo_account": x_bo_account,
        "x_bo_account_type": x_bo_account_type,
        "attachments": attachments,
    }


def _subprocess_creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _run_python_tool(args: List[str], timeout: int = TIMEOUT_ACTION_SEC) -> Tuple[int, Any, str]:
    """Esegue uno script Python dell'Engine con timeout rigido e parsing JSON tollerante."""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("BACKOFFICE_ENGINE_DIR", str(ENGINE_ROOT))
    cmd = [sys.executable, "-u", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ENGINE_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_subprocess_creationflags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, {"ok": False, "error": "Operazione scaduta per timeout."}, "timeout"
    except Exception as exc:
        return 1, {"ok": False, "error": str(exc)}, str(exc)

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    parsed: Any = None
    if stdout:
        try:
            parsed = json.loads(stdout)
        except Exception:
            # Tenta di estrarre l'ultimo blocco JSON valido
            m = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])\s*$", stdout)
            if m:
                try:
                    parsed = json.loads(m.group(1))
                except Exception:
                    parsed = None
    if parsed is None:
        parsed = {
            "ok": proc.returncode == 0,
            "stdout": stdout[:1000],
            "error": stderr[:500] if proc.returncode != 0 else None,
        }
    return proc.returncode, parsed, stderr


# ------------------------------------------------------------------------------
# Sicurezza Path Traversal per scrittura/lettura bozze .eml
# ------------------------------------------------------------------------------
def _is_under_dir(candidate: Path, base_dir: Path) -> bool:
    try:
        candidate.resolve().relative_to(base_dir.resolve())
        return True
    except Exception:
        return False


def _validate_eml_strict_in_dir(
    target_path: Path,
    allowed_dir: Path,
    err_outside: str = "Percorso file bozza fuori dalla cartella consentita.",
) -> Tuple[bool, str, Optional[Path]]:
    """
    Validazione rigorosa anti path-traversal (solo top-level):
    consente SOLO file regolari `.eml` direttamente dentro `allowed_dir`,
    rifiutando `..`, sottocartelle, file esterni, directory, non-`.eml` e symlink escape.
    """
    try:
        allowed_resolved = allowed_dir.expanduser().resolve()
        candidate = target_path.expanduser()
        if candidate.is_symlink():
            return False, err_outside, None
        resolved = candidate.resolve(strict=False)
    except Exception:
        return False, "Percorso bozza non valido.", None

    if resolved == allowed_resolved or resolved.parent != allowed_resolved:
        return False, err_outside, None

    if resolved.suffix.lower() != ".eml":
        return False, "Sono consentiti solo file di bozza email.", None

    if resolved.is_dir():
        return False, "Il percorso indicato non è un file valido.", None

    if not resolved.is_file():
        return False, "File della bozza non trovato.", None

    return True, "", resolved


def _validate_eml_strict_in_bozze_dir(
    target_path: Path,
    bozze_dir: Path,
) -> Tuple[bool, str, Optional[Path]]:
    """
    Validazione rigorosa anti path-traversal per archiviazione:
    consente SOLO file regolari `.eml` top-level dentro `bozze_dir`.
    """
    return _validate_eml_strict_in_dir(
        target_path,
        bozze_dir,
        err_outside="Percorso file bozza fuori dalla cartella consentita.",
    )


def _validate_eml_strict_in_archive_dir(
    target_path: Path,
    bozze_dir: Path,
) -> Tuple[bool, str, Optional[Path]]:
    """
    Validazione rigorosa anti path-traversal per ripristino da archivio:
    consente SOLO file regolari `.eml` top-level dentro `<bozze_dir>/_archivio/`.
    """
    archive_dir = bozze_dir.expanduser().resolve() / "_archivio"
    return _validate_eml_strict_in_dir(
        target_path,
        archive_dir,
        err_outside="Percorso file bozza fuori dalla cartella archivio consentita.",
    )


def _validate_eml_strict_in_bozze_or_archive(
    target_path: Path,
    bozze_dir: Path,
) -> Tuple[bool, str, Optional[Path], bool]:
    """
    Validazione rigorosa anti path-traversal per eliminazione definitiva:
    consente SOLO file regolari `.eml` strettamente top-level in `<bozze_dir>/`
    oppure strettamente top-level in `<bozze_dir>/_archivio/`.
    Restituisce `(ok, err, resolved_path, is_archived)`.
    """
    try:
        bozze_resolved = bozze_dir.expanduser().resolve()
        archive_resolved = bozze_resolved / "_archivio"
        candidate = target_path.expanduser()
        if candidate.is_symlink():
            return False, "Percorso file bozza fuori dalla cartella consentita.", None, False
        resolved = candidate.resolve(strict=False)
    except Exception:
        return False, "Percorso bozza non valido.", None, False

    if resolved.parent == bozze_resolved:
        is_archived = False
    elif resolved.parent == archive_resolved:
        is_archived = True
    else:
        return False, "Percorso file bozza fuori dalla cartella consentita.", None, False

    if resolved.suffix.lower() != ".eml":
        return False, "Sono consentiti solo file di bozza email.", None, is_archived

    if resolved.is_dir():
        return False, "Il percorso indicato non è un file valido.", None, is_archived

    if not resolved.is_file():
        return False, "File della bozza non trovato.", None, is_archived

    return True, "", resolved, is_archived


def _resolve_eff_user_root(args: Dict[str, Any], default_user_root: Path) -> Path:
    raw = str(args.get("user_root") or "").strip()
    if raw:
        try:
            cand = Path(raw).expanduser().resolve()
            if cand.is_dir():
                return cand
        except Exception:
            pass
    return default_user_root


def _archive_eml_file(eml_file: Path, bozze_dir: Path) -> Path:
    """Sposta un file `.eml` in `<bozze_dir>/_archivio/` gestendo collisioni e `.bak`."""
    archive_dir = bozze_dir.resolve() / "_archivio"
    archive_dir.mkdir(parents=True, exist_ok=True)

    dest = archive_dir / eml_file.name
    if dest.exists():
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        cand = archive_dir / f"{eml_file.stem}_{ts}{eml_file.suffix}"
        counter = 2
        while cand.exists():
            cand = archive_dir / f"{eml_file.stem}_{ts}_{counter}{eml_file.suffix}"
            counter += 1
        dest = cand

    shutil.move(str(eml_file), str(dest))

    bak_file = Path(f"{eml_file}.bak")
    try:
        if bak_file.is_file() and _is_under_dir(bak_file, bozze_dir):
            bak_file.unlink(missing_ok=True)
    except OSError:
        pass

    return dest.resolve()


def _restore_eml_file(eml_file: Path, bozze_dir: Path) -> Path:
    """Sposta un file `.eml` da `<bozze_dir>/_archivio/` a `<bozze_dir>/` gestendo collisioni."""
    dest_dir = bozze_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    dest = dest_dir / eml_file.name
    if dest.exists():
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        cand = dest_dir / f"{eml_file.stem}_{ts}{eml_file.suffix}"
        counter = 2
        while cand.exists():
            cand = dest_dir / f"{eml_file.stem}_{ts}_{counter}{eml_file.suffix}"
            counter += 1
        dest = cand

    shutil.move(str(eml_file), str(dest))

    bak_file = Path(f"{eml_file}.bak")
    try:
        if bak_file.is_file() and _is_under_dir(bak_file, bozze_dir):
            bak_file.unlink(missing_ok=True)
    except OSError:
        pass

    return dest.resolve()


def _delete_eml_file(eml_file: Path, bozze_dir: Path) -> None:
    """Elimina definitivamente un file `.eml` e l'eventuale backup `.bak`."""
    eml_file.unlink()
    bak_file = Path(f"{eml_file}.bak")
    try:
        if bak_file.is_file() and _is_under_dir(bak_file, bozze_dir):
            bak_file.unlink(missing_ok=True)
    except OSError:
        pass


def _validate_eml_write_path(
    target_path: Path,
    user_root: Path,
    registered_eml_paths: Optional[set] = None,
) -> Tuple[bool, str]:
    """
    Consente scrittura SOLO su file `.eml` dentro `<USER_ROOT>/runtime/bozze_email/`
    oppure su un `eml_draft_path` registrato in `preventivi.sqlite` dentro `<USER_ROOT>`.
    """
    try:
        resolved = target_path.expanduser().resolve()
    except Exception:
        return False, "Percorso bozza non valido."

    if resolved.suffix.lower() != ".eml":
        return False, "Sono consentiti solo file di bozza email (.eml)."

    bozze_dir = workspace_paths.get_bozze_dir(user_root=user_root).resolve()
    if _is_under_dir(resolved, bozze_dir):
        return True, ""

    if registered_eml_paths and _norm_path_key(str(resolved)) in registered_eml_paths:
        if _is_under_dir(resolved, user_root.resolve()):
            return True, ""

    return False, "Percorso file bozza fuori dalle cartelle consentite."


def _atomic_write_eml_bytes(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.is_file():
        try:
            shutil.copy2(target_path, Path(f"{target_path}.bak"))
        except OSError:
            pass
    tmp_path = target_path.with_name(f"{target_path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _write_updated_eml(
    eml_path: Path,
    to_val: Optional[str] = None,
    cc_val: Optional[str] = None,
    subject_val: Optional[str] = None,
    body_text_val: Optional[str] = None,
    extra_attachments: Optional[List[Path]] = None,
    default_from: str = "",
    from_val: Optional[str] = None,
    account_alias: Optional[str] = None,
    account_type: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Aggiorna un file `.eml` preservando `X-Unsent: 1`, intestazioni di threading
    (`From`, `In-Reply-To`, `References`, `Message-ID`, `Reply-To`) e allegati verbatim.
    """
    existing: Dict[str, Any] = {}
    if eml_path.is_file():
        existing = _parse_eml_full(eml_path)

    final_from = (from_val if from_val is not None else (existing.get("from_raw") or default_from)).strip()
    final_acc_alias = (account_alias if account_alias is not None else (existing.get("x_bo_account") or "")).strip()
    final_acc_type = (account_type if account_type is not None else (existing.get("x_bo_account_type") or "")).strip().lower()
    final_to = (to_val if to_val is not None else existing.get("to_raw") or "").strip()
    final_cc = (cc_val if cc_val is not None else existing.get("cc") or "").strip()
    final_subject = (subject_val if subject_val is not None else existing.get("subject") or "").strip()
    final_body_text = (
        body_text_val if body_text_val is not None else existing.get("body_text") or ""
    )

    msg = EmailMessage()
    msg["X-Unsent"] = "1"
    if final_acc_alias:
        msg["X-BackOffice-Account"] = final_acc_alias
    if final_acc_type:
        msg["X-BackOffice-Account-Type"] = final_acc_type
    if final_from:
        msg["From"] = final_from
    if final_to:
        msg["To"] = final_to
    if final_cc:
        msg["Cc"] = final_cc
    msg["Subject"] = final_subject
    msg["Date"] = existing.get("date") or email.utils.formatdate(localtime=True)
    msg["Message-ID"] = existing.get("message_id") or email.utils.make_msgid(domain="backoffice.local")
    if existing.get("reply_to"):
        msg["Reply-To"] = existing["reply_to"]
    if existing.get("in_reply_to"):
        msg["In-Reply-To"] = existing["in_reply_to"]
    if existing.get("references"):
        msg["References"] = existing["references"]

    msg.set_content(final_body_text, subtype="plain", charset="utf-8")
    # Rigenera parte HTML pulita se il testo è stato modificato o se esisteva già una parte HTML
    if body_text_val is not None:
        msg.add_alternative(_plain_to_html(final_body_text), subtype="html", charset="utf-8")
    elif existing.get("body_html"):
        msg.add_alternative(existing["body_html"], subtype="html", charset="utf-8")

    # Allegati verbatim dall'.eml esistente (eventualmente rimpiazzati da file rigenerati con lo stesso nome)
    replacement_by_name: Dict[str, Path] = {}
    for p in (extra_attachments or []):
        if p and p.is_file():
            replacement_by_name[p.name.lower()] = p

    attached_names = set()
    for att in existing.get("attachments") or []:
        att_name = str(att.get("name") or "allegato.bin")
        low = att_name.lower()
        if low in replacement_by_name:
            rep = replacement_by_name[low]
            ctype, _ = mimetypes.guess_type(str(rep))
            maintype, subtype = (ctype.split("/", 1) if ctype and "/" in ctype else ("application", "octet-stream"))
            msg.add_attachment(rep.read_bytes(), maintype=maintype, subtype=subtype, filename=rep.name)
            attached_names.add(low)
        else:
            ctype = str(att.get("content_type") or "application/octet-stream")
            maintype, subtype = (ctype.split("/", 1) if "/" in ctype else ("application", "octet-stream"))
            msg.add_attachment(
                att.get("payload") or b"",
                maintype=maintype,
                subtype=subtype,
                filename=att_name,
            )
            attached_names.add(low)

    for low, rep in replacement_by_name.items():
        if low not in attached_names:
            ctype, _ = mimetypes.guess_type(str(rep))
            maintype, subtype = (ctype.split("/", 1) if ctype and "/" in ctype else ("application", "octet-stream"))
            msg.add_attachment(rep.read_bytes(), maintype=maintype, subtype=subtype, filename=rep.name)
            attached_names.add(low)

    _atomic_write_eml_bytes(eml_path, msg.as_bytes())
    return {
        "to": final_to,
        "cc": final_cc,
        "subject": final_subject,
        "body_text": final_body_text,
        "eml_path": str(eml_path.resolve()),
    }


# ------------------------------------------------------------------------------
# Traduzione Trigger Zero-Tech
# ------------------------------------------------------------------------------
def _translate_triggers(raw_triggers: Any) -> List[Dict[str, str]]:
    if isinstance(raw_triggers, str):
        try:
            raw_triggers = json.loads(raw_triggers)
        except Exception:
            raw_triggers = []
    if not isinstance(raw_triggers, list):
        return []

    alerts: List[Dict[str, str]] = []
    for trig in raw_triggers:
        if not isinstance(trig, dict):
            continue
        tid = str(trig.get("id") or "").strip().upper()
        raw_detail = str(trig.get("detail") or trig.get("message") or "").strip()
        raw_title = str(trig.get("title") or "").strip()
        raw_sev = str(trig.get("severity") or "info").strip().lower()

        if tid in TRIGGER_ZERO_TECH:
            sev, zt_title, fallback_msg = TRIGGER_ZERO_TECH[tid]
            clean_msg = _clean_zero_tech(raw_detail) or fallback_msg
            alerts.append({
                "severity": sev,
                "title": zt_title,
                "message": clean_msg,
            })
        else:
            if raw_sev in ("critico", "critical", "high", "alta", "error"):
                sev = "critico"
            elif raw_sev in ("avviso", "warning", "warn", "media"):
                sev = "avviso"
            else:
                sev = "info"
            title = _clean_zero_tech(raw_title) or "Segnalazione da verificare"
            msg = _clean_zero_tech(raw_detail) or title
            alerts.append({"severity": sev, "title": title, "message": msg})
    return alerts


# ------------------------------------------------------------------------------
# Risoluzione Caselle Email & PEC Disponibili (Solo Metadati Sicuri)
# ------------------------------------------------------------------------------
_PEC_DOMAIN_HINTS = (
    "pec.it",
    "legalmail.it",
    "arubapec.it",
    "postecert.it",
    "sicurezzapostale.it",
    "namirial.it",
    "telecompost.it",
    "infocert.it",
)


def _is_pec_recipient_hint(email_addr: str) -> bool:
    low = (email_addr or "").strip().lower()
    if not low or "@" not in low:
        return False
    if "@pec." in low or ".pec." in low or "@cert." in low or ".cert." in low:
        return True
    dom = low.rsplit("@", 1)[-1]
    return any(dom == h or dom.endswith("." + h) for h in _PEC_DOMAIN_HINTS)


def _load_available_email_accounts(user_root: Path) -> List[Dict[str, Any]]:
    """Carica metadati non sensibili di tutte le caselle attive da profilo_azienda.json."""
    profile_path = workspace_paths.get_profilo_azienda_json(user_root=user_root)
    if not profile_path.is_file():
        return []
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    canali = data.get("canali_comunicazione") if isinstance(data, dict) else None
    raw_list = canali.get("email_accounts") if isinstance(canali, dict) else None
    if not isinstance(raw_list, list):
        return []

    out: List[Dict[str, Any]] = []
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        stato = str(entry.get("stato") or "CONFIGURATO").strip().upper()
        if stato == "DISABILITATO":
            continue
        alias = str(entry.get("alias") or "").strip()
        email_addr = str(entry.get("email") or "").strip()
        if not alias or not email_addr:
            continue
        tipo_raw = str(entry.get("tipo") or ("pec" if entry.get("is_pec") else "standard")).strip().lower()
        tipo = "pec" if tipo_raw == "pec" else "standard"
        out.append({
            "alias": alias,
            "email": email_addr,
            "display_name": str(entry.get("display_name") or "").strip(),
            "tipo": tipo,
            "is_default": bool(entry.get("is_default", False)),
            "is_default_pec": bool(entry.get("is_default_pec", False)),
        })

    out.sort(
        key=lambda a: (
            1 if a["tipo"] == "pec" else 0,
            0 if (a["is_default_pec"] if a["tipo"] == "pec" else a["is_default"]) else 1,
            a["alias"].lower(),
        )
    )
    return out


def _pick_default_pec_account(accounts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    pecs = [a for a in accounts if a.get("tipo") == "pec"]
    if not pecs:
        return None
    for a in pecs:
        if a.get("is_default_pec"):
            return a
    for a in pecs:
        if a.get("is_default"):
            return a
    return pecs[0]


def _pick_default_standard_account(accounts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    stds = [a for a in accounts if a.get("tipo") != "pec"]
    if stds:
        for a in stds:
            if a.get("is_default"):
                return a
        return stds[0]
    for a in accounts:
        if a.get("is_default"):
            return a
    return accounts[0] if accounts else None


def _resolve_draft_sender_account(
    parsed_eml: Dict[str, Any],
    accounts: List[Dict[str, Any]],
    draft_kind: str = "email",
) -> Tuple[Optional[str], Optional[str], bool]:
    """Risolve `(alias, email, is_pec)` della casella mittente di una bozza."""
    x_acc = str(parsed_eml.get("x_bo_account") or "").strip()
    x_type = str(parsed_eml.get("x_bo_account_type") or "").strip().lower()
    from_raw = str(parsed_eml.get("from_raw") or "").strip()
    _, from_email = _extract_email_address(from_raw)
    from_email_low = (from_email or "").strip().lower()
    rec_email = str(parsed_eml.get("recipient_email") or "").strip()

    chosen: Optional[Dict[str, Any]] = None
    if x_acc and accounts:
        chosen = next((a for a in accounts if a["alias"].lower() == x_acc.lower()), None)
    if chosen is None and from_email_low and accounts:
        chosen = next((a for a in accounts if a["email"].lower() == from_email_low), None)

    wants_pec = (
        draft_kind == "pec"
        or x_type == "pec"
        or (chosen is not None and chosen.get("tipo") == "pec")
        or _is_pec_recipient_hint(rec_email)
    )
    if chosen is None and accounts:
        chosen = _pick_default_pec_account(accounts) if wants_pec else _pick_default_standard_account(accounts)

    if chosen is not None:
        return chosen["alias"], chosen["email"], (chosen["tipo"] == "pec")
    return (x_acc or None), (from_email or None), (x_type == "pec" or draft_kind == "pec")


# ------------------------------------------------------------------------------
# Lettura Bozze (Preventivi SQLite + runtime/bozze_email/*.eml deduplicati)
# ------------------------------------------------------------------------------
def _load_preventivi_rows(user_root: Path) -> Tuple[List[Dict[str, Any]], set]:
    db_path = workspace_paths.get_user_data_dir(user_root=user_root) / "preventivi.sqlite"
    if not db_path.is_file():
        return [], set()

    rows_out: List[Dict[str, Any]] = []
    registered_eml_paths: set = set()
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        cur = conn.execute(
            """
            SELECT p.*
            FROM preventivi p
            INNER JOIN (
                SELECT numero, MAX(revisione) AS max_rev
                FROM preventivi
                GROUP BY numero
            ) latest ON p.numero = latest.numero AND p.revisione = latest.max_rev
            ORDER BY p.updated_at DESC, p.id DESC
            """
        )
        for r in cur.fetchall():
            d = dict(r)
            rows_out.append(d)
            if d.get("eml_draft_path"):
                registered_eml_paths.add(_norm_path_key(str(d["eml_draft_path"])))
    except Exception:
        return [], set()
    finally:
        if conn is not None:
            conn.close()
    return rows_out, registered_eml_paths


def _build_draft_from_preventivo(
    row: Dict[str, Any],
    include_detail: bool,
    available_accounts: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    numero = str(row.get("numero") or "").strip()
    revisione = int(row.get("revisione") or 0)
    status = str(row.get("stato") or "BOZZA").strip().upper()
    status_label = STATUS_LABELS.get(status, status.replace("_", " ").capitalize())

    eml_str = str(row.get("eml_draft_path") or "").strip() or None
    pdf_str = str(row.get("pdf_path") or "").strip() or None
    docx_str = str(row.get("docx_path") or "").strip() or None

    eml_path_obj = Path(eml_str) if eml_str else None
    pdf_path_obj = Path(pdf_str) if pdf_str else None
    docx_path_obj = Path(docx_str) if docx_str else None

    eml_exists = bool(eml_path_obj and eml_path_obj.is_file())
    pdf_exists = bool(pdf_path_obj and pdf_path_obj.is_file())
    docx_exists = bool(docx_path_obj and docx_path_obj.is_file())

    parsed_eml: Dict[str, Any] = {}
    if eml_exists and eml_path_obj is not None:
        try:
            parsed_eml = _parse_eml_full(eml_path_obj)
        except Exception:
            parsed_eml = {}

    cliente_azienda = str(row.get("cliente_azienda") or "").strip()
    cliente_nome = str(row.get("cliente_nome") or "").strip()
    recipient_name = cliente_azienda or cliente_nome or str(parsed_eml.get("recipient_name") or "").strip()
    recipient_email = (
        str(parsed_eml.get("recipient_email") or "").strip()
        or str(row.get("cliente_email") or "").strip()
    )
    cc = str(parsed_eml.get("cc") or "").strip()

    oggetto_richiesta = str(row.get("oggetto_richiesta") or "").strip()
    subject = str(parsed_eml.get("subject") or "").strip()
    if not subject:
        subject = f"Preventivo {numero}" + (f" - {oggetto_richiesta}" if oggetto_richiesta else "")

    body_text = str(parsed_eml.get("body_text") or "").strip()
    body_preview = _truncate(body_text or oggetto_richiesta, MAX_BODY_PREVIEW_CHARS)

    attachments: List[Dict[str, Any]] = []
    seen_att_names = set()
    if pdf_exists and pdf_path_obj is not None:
        attachments.append({
            "name": pdf_path_obj.name,
            "path": str(pdf_path_obj.resolve()),
            "kind": "pdf",
        })
        seen_att_names.add(pdf_path_obj.name.lower())
    if docx_exists and docx_path_obj is not None:
        attachments.append({
            "name": docx_path_obj.name,
            "path": str(docx_path_obj.resolve()),
            "kind": "docx",
        })
        seen_att_names.add(docx_path_obj.name.lower())
    for att in parsed_eml.get("attachments") or []:
        aname = str(att.get("name") or "").strip()
        if not aname or aname.lower() in seen_att_names:
            continue
        attachments.append({
            "name": aname,
            "path": None,
            "kind": str(att.get("kind") or _attachment_kind(aname)),
        })
        seen_att_names.add(aname.lower())

    try:
        righe = json.loads(row.get("righe_json") or "[]")
        if not isinstance(righe, list):
            righe = []
    except Exception:
        righe = []

    alerts = _translate_triggers(row.get("triggers_json"))
    sent_at = str(row.get("sent_at") or "").strip() or None
    updated_at = str(row.get("updated_at") or row.get("created_at") or "").strip()
    can_send = (
        status != "INVIATO"
        and not sent_at
        and bool(recipient_email)
        and bool(subject)
        and eml_exists
    )

    rev_tag = f" (Rev. {revisione})" if revisione > 0 else ""
    title_parts = [p for p in (f"{numero}{rev_tag}", recipient_name) if p]
    title = " — ".join(title_parts) if title_parts else (subject or numero)

    sender_alias, sender_email, sender_is_pec = _resolve_draft_sender_account(
        parsed_eml, available_accounts or [], draft_kind="preventivo"
    )
    item: Dict[str, Any] = {
        "id": f"prev:{numero}",
        "kind": "preventivo",
        "isPec": bool(sender_is_pec),
        "account": sender_alias or "",
        "fromEmail": sender_email or "",
        "numero": numero,
        "revisione": revisione,
        "status": status,
        "statusLabel": status_label,
        "title": title,
        "recipientName": recipient_name,
        "recipientEmail": recipient_email,
        "cc": cc,
        "subject": subject,
        "bodyPreview": body_preview,
        "totale": float(row["totale"]) if row.get("totale") is not None else None,
        "imponibile": float(row["imponibile"]) if row.get("imponibile") is not None else None,
        "ivaTotale": float(row["iva_totale"]) if row.get("iva_totale") is not None else None,
        "condizioniPagamento": str(row.get("condizioni_pagamento") or "").strip() or None,
        "validitaFino": str(row.get("validita_fino") or "").strip() or None,
        "noteDocumento": str(row.get("note_documento") or "").strip() or None,
        "righe": righe if include_detail else righe[:12],
        "emlPath": str(eml_path_obj.resolve()) if eml_exists and eml_path_obj else eml_str,
        "pdfPath": str(pdf_path_obj.resolve()) if pdf_exists and pdf_path_obj else pdf_str,
        "docxPath": str(docx_path_obj.resolve()) if docx_exists and docx_path_obj else docx_str,
        "attachments": attachments,
        "alerts": alerts,
        "updatedAt": updated_at,
        "sentAt": sent_at,
        "isArchived": status == "ANNULLATO",
        "canSend": can_send,
    }
    if include_detail:
        item["bodyText"] = body_text
    return item


def _build_draft_from_eml(
    eml_path: Path,
    include_detail: bool,
    archived: bool = False,
    available_accounts: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    try:
        parsed = _parse_eml_full(eml_path)
    except Exception:
        return None

    subject = parsed.get("subject") or eml_path.stem.replace("_", " ")
    rec_email = str(parsed.get("recipient_email") or "").strip()
    rec_name = str(parsed.get("recipient_name") or "").strip() or rec_email
    body_text = str(parsed.get("body_text") or "").strip()

    attachments = [
        {
            "name": str(att.get("name") or "allegato"),
            "path": None,
            "kind": str(att.get("kind") or "file"),
        }
        for att in (parsed.get("attachments") or [])
    ]

    sender_alias, sender_email, sender_is_pec = _resolve_draft_sender_account(
        parsed, available_accounts or [], draft_kind="email"
    )
    item: Dict[str, Any] = {
        "id": f"arch_eml:{eml_path.name}" if archived else f"eml:{eml_path.name}",
        "kind": "pec" if sender_is_pec else "email",
        "isPec": bool(sender_is_pec),
        "account": sender_alias or "",
        "fromEmail": sender_email or "",
        "numero": None,
        "revisione": None,
        "status": "ARCHIVIATO" if archived else "BOZZA_EMAIL",
        "statusLabel": "Archiviata" if archived else ("Bozza PEC" if sender_is_pec else "Bozza email"),
        "title": subject or eml_path.name,
        "recipientName": rec_name,
        "recipientEmail": rec_email,
        "cc": str(parsed.get("cc") or "").strip(),
        "subject": subject,
        "bodyPreview": _truncate(body_text, MAX_BODY_PREVIEW_CHARS),
        "totale": None,
        "imponibile": None,
        "ivaTotale": None,
        "condizioniPagamento": None,
        "validitaFino": None,
        "noteDocumento": None,
        "righe": [],
        "emlPath": str(eml_path.resolve()),
        "pdfPath": None,
        "docxPath": None,
        "attachments": attachments,
        "alerts": [],
        "updatedAt": _iso_from_mtime(eml_path),
        "sentAt": None,
        "isArchived": archived,
        "canSend": False if archived else bool(rec_email and subject),
    }
    if include_detail:
        item["bodyText"] = body_text
    return item


def load_archived_drafts(user_root: Path, include_detail: bool = False) -> List[Dict[str, Any]]:
    """
    Carica tutte le bozze archiviate:
    - Preventivi con `stato == "ANNULLATO"` da `preventivi.sqlite`
    - File `.eml` top-level dentro `<bozze_dir>/_archivio/` (deduplicati rispetto ai preventivi archiviati).
    """
    available_accounts = _load_available_email_accounts(user_root)
    bozze_dir = workspace_paths.get_bozze_dir(user_root=user_root)
    archive_dir = bozze_dir / "_archivio"

    prev_rows, _ = _load_preventivi_rows(user_root)
    linked_path_keys: set = set()
    linked_basenames: set = set()

    archived_drafts: List[Dict[str, Any]] = []
    for row in prev_rows:
        st = str(row.get("stato") or "").strip().upper()
        if st != "ANNULLATO":
            continue
        row_copy = dict(row)
        eml_s = str(row_copy.get("eml_draft_path") or "").strip()
        if eml_s:
            linked_path_keys.add(_norm_path_key(eml_s))
            eml_name = Path(eml_s).name
            linked_basenames.add(eml_name.lower())
            # Se l'.eml originale è stato spostato in _archivio/, risolvilo lì per leggere bodyText/allegati
            if not Path(eml_s).is_file() and archive_dir.is_dir():
                cand_arch = archive_dir / eml_name
                if cand_arch.is_file() and not cand_arch.is_symlink():
                    row_copy["eml_draft_path"] = str(cand_arch.resolve())
                    linked_path_keys.add(_norm_path_key(str(cand_arch)))
        built_prev = _build_draft_from_preventivo(
            row_copy, include_detail=include_detail, available_accounts=available_accounts
        )
        built_prev["status"] = "ANNULLATO"
        built_prev["statusLabel"] = "Archiviata"
        built_prev["isArchived"] = True
        built_prev["canSend"] = False
        archived_drafts.append(built_prev)

    if archive_dir.is_dir():
        try:
            eml_files = sorted(
                (
                    p
                    for p in archive_dir.iterdir()
                    if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".eml"
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            eml_files = []
        for eml_p in eml_files:
            pkey = _norm_path_key(str(eml_p))
            if pkey in linked_path_keys or eml_p.name.lower() in linked_basenames:
                continue
            built = _build_draft_from_eml(
                eml_p, include_detail=include_detail, archived=True, available_accounts=available_accounts
            )
            if built is not None:
                archived_drafts.append(built)

    archived_drafts.sort(key=lambda d: str(d.get("updatedAt") or ""), reverse=True)
    return archived_drafts


def load_all_drafts(user_root: Path, include_detail: bool = False) -> Tuple[List[Dict[str, Any]], set]:
    available_accounts = _load_available_email_accounts(user_root)
    prev_rows, registered_eml_paths = _load_preventivi_rows(user_root)
    linked_path_keys = set(registered_eml_paths)
    linked_basenames = set()

    drafts: List[Dict[str, Any]] = []
    for row in prev_rows:
        eml_s = str(row.get("eml_draft_path") or "").strip()
        if eml_s:
            linked_path_keys.add(_norm_path_key(eml_s))
            linked_basenames.add(Path(eml_s).name.lower())
        drafts.append(
            _build_draft_from_preventivo(row, include_detail=include_detail, available_accounts=available_accounts)
        )

    bozze_dir = workspace_paths.get_bozze_dir(user_root=user_root)
    if bozze_dir.is_dir():
        try:
            eml_files = sorted(
                (p for p in bozze_dir.iterdir() if p.is_file() and p.suffix.lower() == ".eml"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            eml_files = []
        for eml_p in eml_files:
            pkey = _norm_path_key(str(eml_p))
            if pkey in linked_path_keys or eml_p.name.lower() in linked_basenames:
                continue
            built = _build_draft_from_eml(eml_p, include_detail=include_detail, available_accounts=available_accounts)
            if built is not None:
                drafts.append(built)

    drafts.sort(key=lambda d: str(d.get("updatedAt") or ""), reverse=True)
    return drafts, registered_eml_paths


def find_draft_detail(
    user_root: Path,
    draft_id: Optional[str] = None,
    numero: Optional[str] = None,
    eml_path: Optional[str] = None,
    kind: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    drafts, _ = load_all_drafts(user_root, include_detail=True)

    target_id = str(draft_id or "").strip()
    target_num = str(numero or "").strip()
    target_eml_key = _norm_path_key(eml_path) if eml_path else ""

    if target_id:
        low_id = target_id.lower()
        # Se richiesto esplicitamente un archivio (arch_eml:...) cercalo prima tra le bozze archiviate
        if low_id.startswith("arch_eml:"):
            archived = load_archived_drafts(user_root, include_detail=True)
            for d in archived:
                if d["id"].lower() == low_id:
                    return d
                if d.get("emlPath") and Path(str(d["emlPath"])).name.lower() == low_id[9:]:
                    return d
            return None

        for d in drafts:
            if d["id"].lower() == low_id:
                if str(d.get("status") or "").upper() == "ANNULLATO":
                    archived = load_archived_drafts(user_root, include_detail=True)
                    for ad in archived:
                        if ad["id"].lower() == low_id:
                            return ad
                return d
            if d.get("numero") and str(d["numero"]).lower() == low_id:
                if str(d.get("status") or "").upper() == "ANNULLATO":
                    archived = load_archived_drafts(user_root, include_detail=True)
                    for ad in archived:
                        if ad.get("numero") and str(ad["numero"]).lower() == low_id:
                            return ad
                return d
            if low_id.startswith("prev:") and d.get("numero") and str(d["numero"]).lower() == low_id[5:]:
                if str(d.get("status") or "").upper() == "ANNULLATO":
                    archived = load_archived_drafts(user_root, include_detail=True)
                    for ad in archived:
                        if ad.get("numero") and str(ad["numero"]).lower() == low_id[5:]:
                            return ad
                return d
            if low_id.startswith("eml:") and d.get("emlPath") and Path(str(d["emlPath"])).name.lower() == low_id[4:]:
                return d

        # Fallback: verifica tra le bozze archiviate
        archived = load_archived_drafts(user_root, include_detail=True)
        for ad in archived:
            if ad["id"].lower() == low_id:
                return ad

    if target_num:
        low_num = target_num.lower()
        for d in drafts:
            if d.get("numero") and str(d["numero"]).lower() == low_num:
                return d

    if target_eml_key:
        target_name = Path(str(eml_path)).name.lower()
        for d in drafts:
            for field in ("emlPath", "pdfPath", "docxPath"):
                val = d.get(field)
                if val and _norm_path_key(str(val)) == target_eml_key:
                    return d
        for d in drafts:
            for field in ("emlPath", "pdfPath", "docxPath"):
                val = d.get(field)
                if val and Path(str(val)).name.lower() == target_name:
                    return d
        # Fallback read-only se path punta a un .eml reale dentro <USER_ROOT>
        cand = Path(str(eml_path)).expanduser()
        if cand.is_file() and cand.suffix.lower() == ".eml" and _is_under_dir(cand, user_root):
            return _build_draft_from_eml(
                cand, include_detail=True, available_accounts=_load_available_email_accounts(user_root)
            )

    # Nessun selettore esplicito -> selezione automatica per bo_draft_card
    if not target_id and not target_num and not target_eml_key:
        filtered = drafts
        k = (kind or "auto").strip().lower()
        if k in ("preventivo", "email"):
            filtered = [d for d in drafts if d.get("kind") == k]
        # Preferisci bozze non ancora inviate
        pending = [d for d in filtered if str(d.get("status") or "").upper() != "INVIATO"]
        if pending:
            return pending[0]
        if filtered:
            return filtered[0]

    return None


# ------------------------------------------------------------------------------
# Lettura Notifiche (runtime/watcher_state.sqlite)
# ------------------------------------------------------------------------------
def _map_source_label(source: str) -> str:
    s = (source or "").strip().lower()
    if "pec" in s:
        return "PEC"
    if "scadenz" in s or "reconcil" in s or "pagament" in s:
        return "Scadenziario"
    if "email" in s or "mail" in s or "imap" in s or "gmail" in s:
        return "Email"
    return "Sistema"


def _infer_priority(action: str, payload: Dict[str, Any]) -> str:
    raw = str(payload.get("priority") or payload.get("severity") or "").strip().lower()
    if raw in ("alta", "high", "critical", "critico", "urgent", "urgente"):
        return "alta"
    if raw in ("bassa", "low"):
        return "bassa"
    if raw in ("media", "medium", "normal"):
        return "media"
    if action == "notify_and_wakeup":
        return "alta"
    return "media"


def load_notifications(
    user_root: Path,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
    search: str = "",
) -> Tuple[List[Dict[str, Any]], int]:
    db_path = workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_state.sqlite"
    if not db_path.is_file():
        return [], 0

    conn: Optional[sqlite3.Connection] = None
    items: List[Dict[str, Any]] = []
    unread_total = 0
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        row_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM events WHERE status = 'unread' AND action != 'discard' AND action != 'triage_queue'"
        ).fetchone()
        unread_total = int(row_cnt["c"]) if row_cnt else 0

        if include_archived:
            sql = "SELECT * FROM events ORDER BY id DESC LIMIT 400"
            rows = conn.execute(sql).fetchall()
        else:
            sql = "SELECT * FROM events WHERE action != 'discard' ORDER BY id DESC LIMIT 400"
            rows = conn.execute(sql).fetchall()

        q_low = (search or "").strip().lower()
        for r in rows:
            d = dict(r)
            try:
                payload = json.loads(d.get("payload_json") or "{}")
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                payload = {}

            sig = payload.get("signal") if isinstance(payload.get("signal"), dict) else {}
            action = str(d.get("action") or "").strip()
            raw_status = str(d.get("status") or "unread").strip().lower()
            wakeup_status = str(d.get("wakeup_status") or "").strip().lower()

            if action == "triage_queue" and wakeup_status == "triage_pending":
                norm_status = "triage"
                status_label = "Da verificare"
            elif raw_status == "unread" and action != "discard":
                norm_status = "unread"
                status_label = "Da leggere"
            else:
                norm_status = "read"
                status_label = "Gestita"

            is_unread = (norm_status == "unread") and (action != "discard")
            source = str(d.get("source") or "sistema").strip()
            title = _clean_zero_tech(d.get("title") or payload.get("notification_title") or sig.get("subject") or "Avviso")
            sender = str(sig.get("sender_name") or d.get("sender") or sig.get("sender") or "").strip()
            raw_snippet = (
                sig.get("body_snippet")
                or payload.get("summary")
                or payload.get("message")
                or payload.get("rule_name")
                or ""
            )
            snippet = _truncate(_clean_zero_tech(raw_snippet), MAX_SNIPPET_CHARS)

            acc_alias_n = str(d.get("account") or "").strip()
            item = {
                "id": int(d["id"]),
                "source": source,
                "sourceLabel": _map_source_label(source),
                "account": acc_alias_n,
                "title": title,
                "sender": sender,
                "snippet": snippet,
                "status": norm_status,
                "statusLabel": status_label,
                "isUnread": is_unread,
                "priority": _infer_priority(action, payload),
                "action": action,
                "createdAt": str(d.get("created_at") or ""),
            }
            if q_low:
                hay = f"{item['title']} {item['sender']} {item['snippet']} {item['sourceLabel']}".lower()
                if q_low not in hay:
                    continue
            items.append(item)
    except Exception:
        return [], 0
    finally:
        if conn is not None:
            conn.close()

    sliced = items[max(0, offset): max(0, offset) + max(1, limit)]
    return sliced, unread_total


# ------------------------------------------------------------------------------
# Lettura ToDo (data/todo_backlog.json coerente con todo_manager.py)
# ------------------------------------------------------------------------------
def load_todos(
    user_root: Path,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
    search: str = "",
) -> Tuple[List[Dict[str, Any]], int]:
    backlog_path = workspace_paths.get_user_data_dir(user_root=user_root) / "todo_backlog.json"
    raw_items: List[Dict[str, Any]] = []
    if backlog_path.is_file():
        try:
            data = json.loads(backlog_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                raw_items = [it for it in data["items"] if isinstance(it, dict)]
        except Exception:
            raw_items = []
    else:
        # Fallback deterministico CLI se backlog non presente su percorso standard
        code, parsed, _ = _run_python_tool(
            [str(ENGINE_ROOT / "tools" / "todo_manager.py"), "--user-root", str(user_root), "list", "--status", "all", "--json"],
            timeout=TIMEOUT_READ_SEC,
        )
        if code == 0 and isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
            raw_items = [it for it in parsed["items"] if isinstance(it, dict)]

    open_count = sum(1 for it in raw_items if str(it.get("status") or "open").lower() != "done")

    q_low = (search or "").strip().lower()
    normalized: List[Dict[str, Any]] = []
    for it in raw_items:
        st = str(it.get("status") or "open").strip().lower()
        if not include_archived and st == "done":
            continue
        item = {
            "id": str(it.get("id") or ""),
            "title": str(it.get("title") or ""),
            "category": str(it.get("category") or "generale"),
            "ref": str(it.get("ref") or ""),
            "due": str(it.get("due") or ""),
            "priority": str(it.get("priority") or "media"),
            "notes": _clean_zero_tech(it.get("notes") or ""),
            "status": st,
            "files": [str(f) for f in (it.get("files") or []) if str(f).strip()],
            "createdAt": str(it.get("created_at") or ""),
        }
        if q_low:
            hay = f"{item['title']} {item['category']} {item['ref']} {item['notes']}".lower()
            if q_low not in hay:
                continue
        normalized.append(item)

    # Ordina: aperti prima (per scadenza crescente poi data creazione decrescente), completati dopo
    def _sort_key(it: Dict[str, Any]) -> Tuple[int, str, str]:
        is_done = 1 if it["status"] == "done" else 0
        due_sort = it["due"] if it["due"] else "9999-12-31"
        return (is_done, due_sort, it["createdAt"])

    normalized.sort(key=_sort_key)
    sliced = normalized[max(0, offset): max(0, offset) + max(1, limit)]
    return sliced, open_count


# ------------------------------------------------------------------------------
# Azioni Bridge
# ------------------------------------------------------------------------------
def _filter_drafts(
    drafts: List[Dict[str, Any]],
    search: str = "",
    status_filter: str = "",
    include_archived: bool = False,
) -> List[Dict[str, Any]]:
    q_low = (search or "").strip().lower()
    sf = (status_filter or "").strip().upper()
    out: List[Dict[str, Any]] = []
    for d in drafts:
        st = str(d.get("status") or "").upper()
        if not include_archived and not sf and st == "INVIATO":
            # In vista standard escludi gli inviati solo se non richiesti esplicitamente
            pass
        if sf and sf != "ALL":
            if sf == "PENDING":
                if st == "INVIATO":
                    continue
            elif sf == "BOZZA":
                if st not in ("BOZZA", "BOZZA_EMAIL"):
                    continue
            elif st != sf:
                continue
        elif not include_archived and st in ("ANNULLATO", "RIFIUTATO"):
            continue
        if q_low:
            hay = (
                f"{d.get('title', '')} {d.get('numero', '')} {d.get('recipientName', '')} "
                f"{d.get('recipientEmail', '')} {d.get('subject', '')} {d.get('bodyPreview', '')}"
            ).lower()
            if q_low not in hay:
                continue
        out.append(d)
    return out


def action_draft_card(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    kind = str(args.get("kind") or "auto").strip().lower()
    draft_id = str(args.get("id") or "").strip() or None
    path_arg = str(args.get("path") or "").strip() or None
    available_accounts = _load_available_email_accounts(user_root)

    detail = find_draft_detail(
        user_root=user_root,
        draft_id=draft_id,
        eml_path=path_arg,
        kind=kind,
    )
    if detail is None:
        return {
            "ok": True,
            "viewMode": "inline_card",
            "draft": None,
            "availableAccounts": available_accounts,
            "emptyReason": "Nessuna bozza pronta trovata al momento.",
        }
    return {
        "ok": True,
        "viewMode": "inline_card",
        "draft": detail,
        "availableAccounts": available_accounts,
    }


def action_open_desk(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    selected_id = str(args.get("selected_id") or "").strip() or None
    default_tab = "drafts" if selected_id else "todos"
    tab = str(args.get("tab") or default_tab).strip().lower()
    if tab not in ("drafts", "notifications", "todos"):
        tab = default_tab

    all_drafts, _ = load_all_drafts(user_root, include_detail=False)
    active_drafts = _filter_drafts(all_drafts, include_archived=False)
    active_drafts_count = sum(
        1
        for d in active_drafts
        if str(d.get("status") or "").upper() not in ("INVIATO", "ANNULLATO", "RIFIUTATO")
    )
    drafts_list = active_drafts[:40]
    archived_list = load_archived_drafts(user_root, include_detail=False)[:40]
    notifications_list, unread_notif = load_notifications(user_root, include_archived=False, limit=40, offset=0)
    todos_list, open_todos = load_todos(user_root, include_archived=False, limit=40, offset=0)

    selected_detail: Optional[Dict[str, Any]] = None
    if selected_id:
        selected_detail = find_draft_detail(user_root, draft_id=selected_id)
    elif drafts_list:
        first_pending = next((d for d in drafts_list if str(d.get("status") or "").upper() != "INVIATO"), drafts_list[0])
        selected_id = first_pending["id"]
        selected_detail = find_draft_detail(user_root, draft_id=selected_id)

    return {
        "ok": True,
        "viewMode": "desk",
        "tab": tab,
        "selected_id": selected_id,
        "availableAccounts": _load_available_email_accounts(user_root),
        "counts": {
            "drafts": active_drafts_count,
            "unreadNotifications": unread_notif,
            "openTodos": open_todos,
        },
        "drafts": drafts_list,
        "archived_drafts": archived_list,
        "notifications": notifications_list,
        "todos": todos_list,
        "selectedDetail": selected_detail,
    }


def action_load_desk(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    tab = str(args.get("tab") or "all").strip().lower()
    if tab not in ("all", "drafts", "notifications", "todos"):
        tab = "all"
    search = str(args.get("search") or "").strip()
    status_filter = str(args.get("status_filter") or "").strip()
    include_archived = bool(args.get("include_archived", False))
    try:
        limit = max(1, min(200, int(args.get("limit") or 50)))
    except Exception:
        limit = 50
    try:
        offset = max(0, int(args.get("offset") or 0))
    except Exception:
        offset = 0
    detail_id = str(args.get("detail_id") or "").strip() or None

    all_drafts, _ = load_all_drafts(user_root, include_detail=False)
    active_drafts_count = sum(
        1
        for d in all_drafts
        if str(d.get("status") or "").upper() not in ("INVIATO", "ANNULLATO", "RIFIUTATO")
    )
    notifs_all, unread_notif = load_notifications(
        user_root,
        include_archived=include_archived,
        limit=limit if tab in ("all", "notifications") else 1,
        offset=offset if tab in ("all", "notifications") else 0,
        search=search if tab in ("all", "notifications") else "",
    )
    todos_all, open_todos = load_todos(
        user_root,
        include_archived=include_archived,
        limit=limit if tab in ("all", "todos") else 1,
        offset=offset if tab in ("all", "todos") else 0,
        search=search if tab in ("all", "todos") else "",
    )

    result: Dict[str, Any] = {
        "ok": True,
        "availableAccounts": _load_available_email_accounts(user_root),
        "counts": {
            "drafts": active_drafts_count,
            "unreadNotifications": unread_notif,
            "openTodos": open_todos,
        },
    }

    if tab in ("all", "drafts"):
        filtered = _filter_drafts(
            all_drafts,
            search=search,
            status_filter=status_filter,
            include_archived=include_archived,
        )
        result["drafts"] = filtered[offset: offset + limit]
        archived_all = load_archived_drafts(user_root, include_detail=False)
        if search:
            q_low = search.strip().lower()
            archived_all = [
                d
                for d in archived_all
                if q_low
                in (
                    f"{d.get('title', '')} {d.get('numero', '')} {d.get('recipientName', '')} "
                    f"{d.get('recipientEmail', '')} {d.get('subject', '')} {d.get('bodyPreview', '')}"
                ).lower()
            ]
        result["archived_drafts"] = archived_all[offset: offset + limit]
    if tab in ("all", "notifications"):
        result["notifications"] = notifs_all
    if tab in ("all", "todos"):
        result["todos"] = todos_all
    if detail_id:
        result["detail"] = find_draft_detail(user_root, draft_id=detail_id)

    return result


def _parse_date_flexible(raw: str) -> Optional[datetime.date]:
    s = (raw or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def action_save_draft(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    draft_id = str(args.get("id") or "").strip() or None
    kind = str(args.get("kind") or "").strip().lower()
    numero = str(args.get("numero") or "").strip() or None
    eml_path_arg = str(args.get("eml_path") or "").strip() or None

    to_arg = args.get("to") if "to" in args else None
    cc_arg = args.get("cc") if "cc" in args else None
    subject_arg = args.get("subject") if "subject" in args else None
    body_text_arg = args.get("body_text") if "body_text" in args else None
    account_arg = str(args.get("account") or "").strip() or None
    cond_pag_arg = args.get("condizioni_pagamento") if "condizioni_pagamento" in args else None
    validita_arg = args.get("validita_fino") if "validita_fino" in args else None
    note_doc_arg = args.get("note_documento") if "note_documento" in args else None

    _, registered_eml_paths = _load_preventivi_rows(user_root)
    current = find_draft_detail(
        user_root=user_root,
        draft_id=draft_id,
        numero=numero,
        eml_path=eml_path_arg,
    )
    if current is None:
        return {"ok": False, "error": "Bozza non trovata."}

    if str(current.get("status") or "").upper() == "INVIATO":
        return {"ok": False, "error": "Impossibile modificare una bozza già inviata."}

    eff_kind = kind or str(current.get("kind") or "email")
    eff_numero = numero or (str(current.get("numero") or "").strip() or None)
    eff_eml_str = eml_path_arg or str(current.get("emlPath") or "").strip()

    # Preserva i testi email desiderati prima dell'eventuale rigenerazione PDF/preventivo
    desired_to = str(to_arg).strip() if to_arg is not None else str(current.get("recipientEmail") or "").strip()
    desired_cc = str(cc_arg).strip() if cc_arg is not None else str(current.get("cc") or "").strip()
    desired_subject = str(subject_arg).strip() if subject_arg is not None else str(current.get("subject") or "").strip()
    desired_body = str(body_text_arg) if body_text_arg is not None else str(current.get("bodyText") or "")

    quote_updated = False
    fresh_pdf_path: Optional[Path] = None

    if eff_kind == "preventivo" and eff_numero:
        db_path = workspace_paths.get_user_data_dir(user_root=user_root) / "preventivi.sqlite"
        if not db_path.is_file():
            return {"ok": False, "error": "Archivio preventivi non trovato."}

        conn = sqlite3.connect(str(db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            row_obj = conn.execute(
                "SELECT * FROM preventivi WHERE numero = ? ORDER BY revisione DESC LIMIT 1",
                (eff_numero,),
            ).fetchone()
            row = dict(row_obj) if row_obj else None
        finally:
            conn.close()

        if not row:
            return {"ok": False, "error": f"Preventivo {eff_numero} non trovato."}

        old_cond = str(row.get("condizioni_pagamento") or "").strip()
        old_val = str(row.get("validita_fino") or "").strip()
        old_note = str(row.get("note_documento") or "").strip()

        new_cond = str(cond_pag_arg).strip() if cond_pag_arg is not None else old_cond
        new_val = str(validita_arg).strip() if validita_arg is not None else old_val
        new_note = str(note_doc_arg).strip() if note_doc_arg is not None else old_note

        quote_fields_changed = (
            (cond_pag_arg is not None and new_cond != old_cond)
            or (validita_arg is not None and new_val != old_val)
            or (note_doc_arg is not None and new_note != old_note)
        )

        if quote_fields_changed:
            try:
                existing_righe = json.loads(row.get("righe_json") or "[]")
                if not isinstance(existing_righe, list):
                    existing_righe = []
            except Exception:
                existing_righe = []

            spec: Dict[str, Any] = {
                "cliente_nome": row.get("cliente_nome") or "",
                "cliente_azienda": row.get("cliente_azienda") or "",
                "cliente_email": desired_to or row.get("cliente_email") or "",
                "cliente_piva": row.get("cliente_piva") or "",
                "email_uid": row.get("email_uid") or "",
                "email_message_id": row.get("email_message_id") or "",
                "oggetto": row.get("oggetto_richiesta") or "",
                "righe": existing_righe,
                "sconto_globale_pct": float(row.get("sconto_globale_pct") or 0),
                "condizioni_pagamento": new_cond,
                "note_documento": new_note,
            }
            if str(row.get("stato") or "").upper() == "CHIARIMENTI" and not existing_righe:
                spec["richiesta_incompleta"] = True

            parsed_dt = _parse_date_flexible(new_val)
            if parsed_dt is not None:
                delta_days = (parsed_dt - datetime.date.today()).days
                if delta_days >= 1:
                    spec["validita_giorni"] = delta_days

            tmp_fd, tmp_spec_str = tempfile.mkstemp(prefix="bo_prev_spec_", suffix=".json")
            tmp_spec_path = Path(tmp_spec_str)
            try:
                os.close(tmp_fd)
                tmp_spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
                cmd = [
                    str(ENGINE_ROOT / "tools" / "preventivi_engine.py"),
                    "--user-root",
                    str(user_root),
                    "update",
                    eff_numero,
                    "--spec",
                    str(tmp_spec_path),
                    "--json",
                ]
                if row.get("docx_path") and Path(str(row["docx_path"])).is_file():
                    cmd.append("--with-docx")
                code, up_res, stderr = _run_python_tool(cmd, timeout=TIMEOUT_ACTION_SEC)
                if code != 0 or not isinstance(up_res, dict) or not up_res.get("ok"):
                    err_detail = (up_res.get("error") if isinstance(up_res, dict) else None) or stderr or "Aggiornamento preventivo fallito."
                    return {"ok": False, "error": _clean_zero_tech(err_detail)}
                quote_updated = True
                files_obj = up_res.get("files") if isinstance(up_res.get("files"), dict) else {}
                if files_obj.get("pdf_path") and Path(str(files_obj["pdf_path"])).is_file():
                    fresh_pdf_path = Path(str(files_obj["pdf_path"]))
                if files_obj.get("eml_draft_path"):
                    eff_eml_str = str(files_obj["eml_draft_path"])
                    registered_eml_paths.add(_norm_path_key(eff_eml_str))
            finally:
                try:
                    tmp_spec_path.unlink(missing_ok=True)
                except OSError:
                    pass

            # Assicura persistenza esatta di validita_fino se data custom/passata
            if validita_arg is not None and new_val:
                conn2 = sqlite3.connect(str(db_path), timeout=5.0)
                try:
                    conn2.execute(
                        "UPDATE preventivi SET validita_fino = ?, updated_at = ? WHERE id = ?",
                        (new_val, datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), row["id"]),
                    )
                    conn2.commit()
                finally:
                    conn2.close()
        elif to_arg is not None and desired_to and desired_to != str(row.get("cliente_email") or "").strip():
            conn2 = sqlite3.connect(str(db_path), timeout=5.0)
            try:
                conn2.execute(
                    "UPDATE preventivi SET cliente_email = ?, updated_at = ? WHERE id = ?",
                    (desired_to, datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), row["id"]),
                )
                conn2.commit()
            finally:
                conn2.close()

    # Salvataggio .eml (sempre con guardia anti-path-traversal)
    if eff_eml_str:
        target_eml = Path(eff_eml_str)
        allowed, reason = _validate_eml_write_path(target_eml, user_root, registered_eml_paths)
        if not allowed:
            return {"ok": False, "error": reason}
        from_val_arg: Optional[str] = None
        acc_alias_arg: Optional[str] = None
        acc_type_arg: Optional[str] = None
        if account_arg:
            avail_accs = _load_available_email_accounts(user_root)
            matched_acc = next((a for a in avail_accs if a["alias"].lower() == account_arg.lower()), None)
            if matched_acc is not None:
                acc_alias_arg = matched_acc["alias"]
                acc_type_arg = matched_acc["tipo"]
                from_val_arg = (
                    email.utils.formataddr((matched_acc["display_name"], matched_acc["email"]))
                    if matched_acc.get("display_name")
                    else matched_acc["email"]
                )
        _write_updated_eml(
            eml_path=target_eml,
            to_val=desired_to if (to_arg is not None or quote_updated) else None,
            cc_val=desired_cc if (cc_arg is not None or quote_updated) else None,
            subject_val=desired_subject if (subject_arg is not None or quote_updated) else None,
            body_text_val=desired_body if (body_text_arg is not None or quote_updated) else None,
            extra_attachments=[fresh_pdf_path] if fresh_pdf_path else None,
            from_val=from_val_arg,
            account_alias=acc_alias_arg,
            account_type=acc_type_arg,
        )

    updated_detail = find_draft_detail(
        user_root=user_root,
        draft_id=current["id"],
        numero=eff_numero,
        eml_path=eff_eml_str or None,
    )
    return {
        "ok": True,
        "quoteUpdated": quote_updated,
        "detail": updated_detail,
        "message": "Modifiche salvate correttamente nella bozza.",
    }


def _extract_eml_attachments_to_dir(parsed_eml: Dict[str, Any], out_dir: Path) -> List[Path]:
    extracted: List[Path] = []
    used_names = set()
    for idx, att in enumerate(parsed_eml.get("attachments") or [], 1):
        name = _sanitize_filename(str(att.get("name") or f"allegato_{idx}.bin"))
        base = Path(name).stem
        ext = Path(name).suffix
        cand = name
        n = 2
        while cand.lower() in used_names:
            cand = f"{base}_{n}{ext}"
            n += 1
        used_names.add(cand.lower())
        dest = out_dir / cand
        dest.write_bytes(att.get("payload") or b"")
        extracted.append(dest)
    return extracted


def action_save_later(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    draft_id = str(args.get("id") or "").strip() or None
    kind = str(args.get("kind") or "").strip().lower()
    numero = str(args.get("numero") or "").strip() or None
    eml_path_arg = str(args.get("eml_path") or "").strip() or None
    note = str(args.get("note") or "").strip()
    due = str(args.get("due") or "").strip()

    _, registered_eml_paths = _load_preventivi_rows(user_root)
    current = find_draft_detail(
        user_root=user_root,
        draft_id=draft_id,
        numero=numero,
        eml_path=eml_path_arg,
    )
    if current is None:
        return {"ok": False, "error": "Bozza non trovata."}

    eff_kind = kind or str(current.get("kind") or "email")
    eff_numero = numero or (str(current.get("numero") or "").strip() or None)

    if eff_kind == "preventivo" and eff_numero:
        cmd = [
            str(ENGINE_ROOT / "tools" / "preventivi_engine.py"),
            "--user-root",
            str(user_root),
            "save-later",
            eff_numero,
            "--json",
        ]
        if note:
            cmd.extend(["--note", note])
        if due:
            cmd.extend(["--due", due])
        code, res, stderr = _run_python_tool(cmd, timeout=TIMEOUT_NETWORK_SEC)
        if code != 0 or not isinstance(res, dict) or not res.get("ok"):
            err = (res.get("error") if isinstance(res, dict) else None) or stderr or "Salvataggio per dopo non riuscito."
            return {"ok": False, "error": _clean_zero_tech(err)}
        updated = find_draft_detail(user_root, draft_id=current["id"], numero=eff_numero)
        return {
            "ok": True,
            "kind": "preventivo",
            "numero": eff_numero,
            "detail": updated,
            "warnings": [_clean_zero_tech(w) for w in (res.get("warnings") or [])],
            "message": "Preventivo messo in attesa e aggiunto ai promemoria.",
        }

    # Bozza .eml standalone -> email_tool.py draft + todo_manager.py add
    eff_eml_str = eml_path_arg or str(current.get("emlPath") or "").strip()
    if not eff_eml_str:
        return {"ok": False, "error": "File della bozza email non trovato."}
    eml_file = Path(eff_eml_str)
    allowed, reason = _validate_eml_write_path(eml_file, user_root, registered_eml_paths)
    if not allowed or not eml_file.is_file():
        return {"ok": False, "error": reason or "File bozza email inesistente."}

    parsed = _parse_eml_full(eml_file)
    to_addr = str(parsed.get("recipient_email") or parsed.get("to_raw") or "").strip()
    subject = str(parsed.get("subject") or eml_file.stem).strip()
    body_text = str(parsed.get("body_text") or "").strip() or "(Bozza vuota)"
    if not to_addr:
        return {"ok": False, "error": "Destinatario mancante nella bozza email."}

    tmp_att_dir = Path(tempfile.mkdtemp(prefix="bo_draft_att_"))
    warnings: List[str] = []
    imap_res: Dict[str, Any] = {}
    try:
        att_paths = _extract_eml_attachments_to_dir(parsed, tmp_att_dir)
        cmd_draft = [
            str(ENGINE_ROOT / "email_tool.py"),
            "draft",
            "--to",
            to_addr,
            "--subject",
            subject,
            "--body",
            body_text,
            "--json",
        ]
        if parsed.get("cc"):
            cmd_draft.extend(["--cc", str(parsed["cc"])])
        if parsed.get("body_html"):
            cmd_draft.extend(["--html", str(parsed["body_html"])])
        if parsed.get("in_reply_to"):
            cmd_draft.extend(["--in-reply-to", str(parsed["in_reply_to"])])
        if parsed.get("references"):
            cmd_draft.extend(["--references", str(parsed["references"])])
        if att_paths:
            cmd_draft.append("--attach")
            cmd_draft.extend(str(p) for p in att_paths)

        code_d, res_d, err_d = _run_python_tool(cmd_draft, timeout=TIMEOUT_NETWORK_SEC)
        imap_ok = code_d == 0 and isinstance(res_d, dict) and bool(res_d.get("ok") or res_d.get("success"))
        imap_res = res_d if isinstance(res_d, dict) else {"ok": imap_ok}
        if not imap_ok:
            msg_w = (res_d.get("error") if isinstance(res_d, dict) else None) or err_d or "salvataggio nelle bozze posta non riuscito"
            warnings.append(_clean_zero_tech(msg_w))
    finally:
        shutil.rmtree(tmp_att_dir, ignore_errors=True)

    due_date = due or (datetime.date.today() + datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    todo_title = f"Completare e inviare email: {subject[:80]}"
    todo_notes = note or f"Destinatario: {to_addr}"
    cmd_todo = [
        str(ENGINE_ROOT / "tools" / "todo_manager.py"),
        "--user-root",
        str(user_root),
        "add",
        "--title",
        todo_title,
        "--category",
        "email",
        "--ref",
        eml_file.name,
        "--due",
        due_date,
        "--priority",
        "media",
        "--notes",
        todo_notes,
        "--file",
        str(eml_file.resolve()),
        "--json",
    ]
    code_t, res_t, err_t = _run_python_tool(cmd_todo, timeout=TIMEOUT_ACTION_SEC)
    if code_t != 0 or not isinstance(res_t, dict) or not res_t.get("ok"):
        err = (res_t.get("error") if isinstance(res_t, dict) else None) or err_t or "Creazione promemoria non riuscita."
        return {"ok": False, "error": _clean_zero_tech(err)}

    return {
        "ok": True,
        "kind": "email",
        "imapSaved": bool(imap_res.get("ok") or imap_res.get("success")),
        "todo": res_t.get("item"),
        "warnings": warnings,
        "message": "Bozza salvata e promemoria creato.",
    }


def action_send_confirmed(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    """
    GUARDRAIL CRITICO SAFE DRAFTS:
    Rifiuta IMMEDIATAMENTE (senza mai invocare `email_tool.py`) se manca una sola
    condizione di conferma esplicita o se destinatario/oggetto non coincidono.
    """
    confirmed = args.get("confirmed")
    user_confirmed_dialog = args.get("user_confirmed_dialog")
    if confirmed is not True or user_confirmed_dialog is not True:
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: è richiesta la conferma esplicita dell'utente nella finestra di dialogo.",
        }

    confirm_recipient = str(args.get("confirm_recipient") or "").strip()
    confirm_subject = str(args.get("confirm_subject") or "").strip()
    if not confirm_recipient:
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: destinatario di conferma mancante.",
        }
    if not confirm_subject:
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: oggetto di conferma mancante.",
        }

    draft_id = str(args.get("id") or "").strip() or None
    kind = str(args.get("kind") or "").strip().lower()
    numero = str(args.get("numero") or "").strip() or None
    eml_path_arg = str(args.get("eml_path") or "").strip() or None
    account = str(args.get("account") or "").strip() or None

    _, registered_eml_paths = _load_preventivi_rows(user_root)
    current = find_draft_detail(
        user_root=user_root,
        draft_id=draft_id,
        numero=numero,
        eml_path=eml_path_arg,
    )
    if current is None:
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: la bozza richiesta non esiste.",
        }

    if str(current.get("status") or "").upper() == "INVIATO" or current.get("sentAt"):
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: questa bozza risulta già inviata.",
        }

    eff_eml_str = eml_path_arg or str(current.get("emlPath") or "").strip()
    if not eff_eml_str:
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: file bozza email non presente.",
        }
    eml_file = Path(eff_eml_str)
    allowed, reason = _validate_eml_write_path(eml_file, user_root, registered_eml_paths)
    if not allowed or not eml_file.is_file():
        return {
            "ok": False,
            "blocked": True,
            "error": f"Invio bloccato: {reason or 'file bozza non trovato.'}",
        }

    parsed = _parse_eml_full(eml_file)
    actual_to_raw = str(parsed.get("to_raw") or "").strip()
    actual_email = str(parsed.get("recipient_email") or "").strip() or str(current.get("recipientEmail") or "").strip()
    actual_subject = str(parsed.get("subject") or "").strip() or str(current.get("subject") or "").strip()

    accepted_recipients = {
        v.strip().lower()
        for v in (actual_to_raw, actual_email, str(current.get("recipientEmail") or "").strip())
        if v and v.strip()
    }
    if not accepted_recipients or confirm_recipient.strip().lower() not in accepted_recipients:
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: il destinatario confermato non coincide con quello della bozza.",
        }

    if not actual_subject or confirm_subject.strip() != actual_subject.strip():
        return {
            "ok": False,
            "blocked": True,
            "error": "Invio bloccato: l'oggetto confermato non coincide con quello della bozza.",
        }

    send_to = actual_email or actual_to_raw
    send_body = str(parsed.get("body_text") or "").strip()
    send_html = str(parsed.get("body_html") or "").strip()
    if not send_body and send_html:
        send_body = _html_to_plain(send_html)
    if not send_body:
        send_body = "(Nessun testo)"

    avail_accounts_send = _load_available_email_accounts(user_root)
    resolved_send_alias: Optional[str] = None
    resolved_send_email: Optional[str] = None
    resolved_send_is_pec = False
    if account:
        m_acc = next((a for a in avail_accounts_send if a["alias"].lower() == account.lower()), None)
        resolved_send_alias = m_acc["alias"] if m_acc else account
        resolved_send_email = m_acc["email"] if m_acc else None
        resolved_send_is_pec = bool(m_acc and m_acc["tipo"] == "pec")
    else:
        resolved_send_alias, resolved_send_email, resolved_send_is_pec = _resolve_draft_sender_account(
            parsed, avail_accounts_send, draft_kind=(kind or str(current.get("kind") or "email"))
        )
    account = resolved_send_alias

    tmp_att_dir = Path(tempfile.mkdtemp(prefix="bo_send_att_"))
    try:
        att_paths = _extract_eml_attachments_to_dir(parsed, tmp_att_dir)
        # Se il preventivo ha un PDF e l'.eml non conteneva allegati, allega il PDF
        if not att_paths and current.get("pdfPath"):
            pdf_cand = Path(str(current["pdfPath"]))
            if pdf_cand.is_file():
                att_paths.append(pdf_cand)

        cmd_send = [str(ENGINE_ROOT / "email_tool.py"), "send"]
        if account:
            cmd_send.extend(["--account", account])
        cmd_send.extend([
            "--to",
            send_to,
            "--subject",
            actual_subject,
            "--body",
            send_body,
        ])
        if parsed.get("cc"):
            cmd_send.extend(["--cc", str(parsed["cc"])])
        if send_html:
            cmd_send.extend(["--html", send_html])
        if parsed.get("in_reply_to"):
            cmd_send.extend(["--in-reply-to", str(parsed["in_reply_to"])])
        if parsed.get("references"):
            cmd_send.extend(["--references", str(parsed["references"])])
        if att_paths:
            cmd_send.append("--attach")
            cmd_send.extend(str(p) for p in att_paths)
        cmd_send.extend(["--confirm-send", "--json"])

        code_s, res_s, err_s = _run_python_tool(cmd_send, timeout=TIMEOUT_NETWORK_SEC)
    finally:
        shutil.rmtree(tmp_att_dir, ignore_errors=True)

    send_ok = code_s == 0 and isinstance(res_s, dict) and bool(res_s.get("ok") or res_s.get("success"))
    if not send_ok:
        err_msg = (res_s.get("error") if isinstance(res_s, dict) else None) or err_s or "Invio email non riuscito."
        return {
            "ok": False,
            "sent": False,
            "error": _clean_zero_tech(err_msg),
        }

    eff_kind = kind or str(current.get("kind") or "email")
    eff_numero = numero or (str(current.get("numero") or "").strip() or None)
    mark_sent_res: Optional[Dict[str, Any]] = None
    if eff_kind == "preventivo" and eff_numero:
        code_m, res_m, _ = _run_python_tool(
            [
                str(ENGINE_ROOT / "tools" / "preventivi_engine.py"),
                "--user-root",
                str(user_root),
                "mark-sent",
                eff_numero,
                "--json",
            ],
            timeout=TIMEOUT_ACTION_SEC,
        )
        if code_m == 0 and isinstance(res_m, dict):
            mark_sent_res = res_m

    updated_detail = find_draft_detail(
        user_root=user_root,
        draft_id=current["id"],
        numero=eff_numero,
        eml_path=eff_eml_str,
    )
    send_label = "PEC" if resolved_send_is_pec else "Email"
    from_suffix = f" da {resolved_send_email}" if (len(avail_accounts_send) > 1 and resolved_send_email) else ""
    return {
        "ok": True,
        "sent": True,
        "numero": eff_numero,
        "account": account,
        "fromEmail": resolved_send_email,
        "to": send_to,
        "subject": actual_subject,
        "sentSaved": bool(res_s.get("sent_saved")) if isinstance(res_s, dict) else False,
        "markSent": mark_sent_res,
        "detail": updated_detail,
        "message": (
            f"{send_label} inviata a {send_to}{from_suffix} e preventivo {eff_numero} aggiornato come inviato."
            if eff_numero
            else f"{send_label} inviata correttamente a {send_to}{from_suffix}."
        ),
    }


def action_ack_event(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    todo_id = str(args.get("todo_id") or "").strip()
    if todo_id:
        code, res, stderr = _run_python_tool(
            [
                str(ENGINE_ROOT / "tools" / "todo_manager.py"),
                "--user-root",
                str(user_root),
                "done",
                todo_id,
                "--json",
            ],
            timeout=TIMEOUT_ACTION_SEC,
        )
        if code != 0 or not isinstance(res, dict) or not res.get("ok"):
            err = (res.get("error") if isinstance(res, dict) else None) or stderr or "Impossibile completare il promemoria."
            return {"ok": False, "error": _clean_zero_tech(err)}
        return {
            "ok": True,
            "kind": "todo",
            "todo_id": todo_id,
            "message": "Promemoria segnato come completato.",
        }

    mark_all = args.get("all") is True
    event_id = args.get("event_id")
    if mark_all:
        target = "--all"
    elif event_id is not None and str(event_id).strip() != "":
        try:
            target = str(int(event_id))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Identificativo notifica non valido."}
    else:
        return {"ok": False, "error": "Specificare una notifica, tutti gli avvisi o un promemoria."}

    code, res, stderr = _run_python_tool(
        [
            str(ENGINE_ROOT / "tools" / "watcher" / "backoffice_watcher.py"),
            "--user-root",
            str(user_root),
            "ack",
            target,
            "--json",
        ],
        timeout=TIMEOUT_ACTION_SEC,
    )
    if code != 0 or not isinstance(res, dict) or not res.get("ok"):
        err = (res.get("error") if isinstance(res, dict) else None) or stderr or "Impossibile aggiornare la notifica."
        return {"ok": False, "error": _clean_zero_tech(err)}

    return {
        "ok": True,
        "kind": "notification",
        "unreadNotifications": int(res.get("unread_count") or 0),
        "message": "Tutte le notifiche segnate come lette." if mark_all else "Notifica segnata come letta.",
    }


def _resolve_target_draft_for_lifecycle(
    args: Dict[str, Any],
    user_root: Path,
    bozze_dir: Path,
    allow_archived: bool = False,
) -> Tuple[Optional[Dict[str, Any]], Optional[Path], Optional[str]]:
    """
    Risolve la bozza target per archiviazione/eliminazione applicando validazione
    path rigorosa anti path-traversal su `eml_path` e su `draft_id` (`eml:` / `arch_eml:`).
    Se `allow_archived=True` (es. `delete_draft`), accetta SOLO file regolari `.eml`
    strettamente top-level in `<bozze_dir>/` oppure `<bozze_dir>/_archivio/`.
    Restituisce `(draft_dict, validated_eml_path, error_message)`.
    """
    draft_id = str(args.get("draft_id") or args.get("id") or "").strip() or None
    eml_path_arg = str(args.get("eml_path") or "").strip() or None

    if not draft_id and not eml_path_arg:
        return None, None, "Specificare la bozza da gestire."

    archive_dir = bozze_dir.resolve() / "_archivio"

    # 1. Validazione immediata anti path-traversal su eml_path esplicito
    validated_arg_eml: Optional[Path] = None
    arg_is_archived = False
    if eml_path_arg:
        if allow_archived:
            ok, err, resolved, arg_is_archived = _validate_eml_strict_in_bozze_or_archive(
                Path(eml_path_arg), bozze_dir
            )
        else:
            ok, err, resolved = _validate_eml_strict_in_bozze_dir(Path(eml_path_arg), bozze_dir)
        if not ok:
            return None, None, err
        validated_arg_eml = resolved

    # 2. Validazione immediata su draft_id con prefisso eml: o arch_eml:
    if draft_id and draft_id.lower().startswith("eml:"):
        raw_name = draft_id[4:]
        if not raw_name or "/" in raw_name or "\\" in raw_name or ".." in raw_name:
            return None, None, "Identificativo bozza non valido."
        if validated_arg_eml is None:
            cand = bozze_dir / raw_name
            ok, err, resolved = _validate_eml_strict_in_bozze_dir(cand, bozze_dir)
            if not ok:
                return None, None, err
            validated_arg_eml = resolved
    elif draft_id and draft_id.lower().startswith("arch_eml:"):
        if not allow_archived:
            return None, None, "Questa bozza è già archiviata."
        raw_name = draft_id[9:]
        if not raw_name or "/" in raw_name or "\\" in raw_name or ".." in raw_name:
            return None, None, "Identificativo bozza archiviata non valido."
        if validated_arg_eml is None:
            cand = archive_dir / raw_name
            ok, err, resolved = _validate_eml_strict_in_archive_dir(cand, bozze_dir)
            if not ok:
                return None, None, err
            validated_arg_eml = resolved
            arg_is_archived = True

    current = find_draft_detail(
        user_root=user_root,
        draft_id=draft_id,
        eml_path=str(validated_arg_eml) if validated_arg_eml else None,
    )

    if current is None and validated_arg_eml is not None:
        current = _build_draft_from_eml(validated_arg_eml, include_detail=False, archived=arg_is_archived)

    if current is None:
        return None, None, "Bozza non trovata."

    # Se è una bozza email, richiedi sempre un file .eml validato strettamente nelle directory consentite
    if current.get("kind") != "preventivo":
        eff_eml = validated_arg_eml
        if eff_eml is None:
            curr_eml_str = str(current.get("emlPath") or "").strip()
            if not curr_eml_str:
                return None, None, "File della bozza non trovato."
            if allow_archived:
                ok, err, eff_eml, _ = _validate_eml_strict_in_bozze_or_archive(Path(curr_eml_str), bozze_dir)
            else:
                ok, err, eff_eml = _validate_eml_strict_in_bozze_dir(Path(curr_eml_str), bozze_dir)
            if not ok:
                return None, None, err
        return current, eff_eml, None

    # Se è un preventivo, valida l'eventuale eml_draft_path associato solo se presente ed esistente
    eff_eml = validated_arg_eml
    if eff_eml is None:
        curr_eml_str = str(current.get("emlPath") or "").strip()
        if curr_eml_str:
            cand = Path(curr_eml_str)
            if not cand.exists() and allow_archived:
                cand_arch = archive_dir / cand.name
                if cand_arch.exists():
                    cand = cand_arch
            if cand.exists():
                if allow_archived:
                    ok, _, resolved, _ = _validate_eml_strict_in_bozze_or_archive(cand, bozze_dir)
                else:
                    ok, _, resolved = _validate_eml_strict_in_bozze_dir(cand, bozze_dir)
                if ok:
                    eff_eml = resolved

    return current, eff_eml, None


def action_archive_draft(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    bozze_dir = workspace_paths.get_bozze_dir(user_root=eff_user_root)

    current, eml_file, err = _resolve_target_draft_for_lifecycle(
        args, eff_user_root, bozze_dir, allow_archived=False
    )
    if err or current is None:
        return {"ok": False, "error": err or "Bozza non trovata."}

    archived_path: Optional[Path] = None
    if eml_file is not None and eml_file.is_file():
        archived_path = _archive_eml_file(eml_file, bozze_dir)

    if current.get("kind") == "preventivo" and current.get("numero"):
        numero = str(current["numero"]).strip()
        db_path = workspace_paths.get_user_data_dir(user_root=eff_user_root) / "preventivi.sqlite"
        if db_path.is_file():
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = sqlite3.connect(str(db_path), timeout=5.0)
                now_iso = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                if archived_path is not None:
                    conn.execute(
                        """
                        UPDATE preventivi
                        SET stato = 'ANNULLATO', eml_draft_path = ?, updated_at = ?
                        WHERE numero = ?
                          AND revisione = (SELECT MAX(revisione) FROM preventivi WHERE numero = ?)
                        """,
                        (str(archived_path), now_iso, numero, numero),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE preventivi
                        SET stato = 'ANNULLATO', updated_at = ?
                        WHERE numero = ?
                          AND revisione = (SELECT MAX(revisione) FROM preventivi WHERE numero = ?)
                        """,
                        (now_iso, numero, numero),
                    )
                conn.commit()
            except Exception as exc:
                return {"ok": False, "error": _clean_zero_tech(f"Impossibile archiviare il preventivo: {exc}")}
            finally:
                if conn is not None:
                    conn.close()

    desk_payload = action_load_desk({"tab": "all"}, eff_user_root)
    return {
        "ok": True,
        "action": "archived",
        "draftId": current["id"],
        "archivedPath": str(archived_path) if archived_path else None,
        "message": "Bozza archiviata.",
        "desk": desk_payload,
    }


def action_restore_draft(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    bozze_dir = workspace_paths.get_bozze_dir(user_root=eff_user_root)
    archive_dir = bozze_dir.resolve() / "_archivio"

    draft_id = str(args.get("draft_id") or args.get("id") or "").strip() or None
    eml_path_arg = str(args.get("eml_path") or "").strip() or None
    if not draft_id and not eml_path_arg:
        return {"ok": False, "error": "Specificare la bozza archiviata da ripristinare."}

    validated_arch_eml: Optional[Path] = None
    if eml_path_arg:
        ok, err, resolved = _validate_eml_strict_in_archive_dir(Path(eml_path_arg), bozze_dir)
        if not ok:
            return {"ok": False, "error": err}
        validated_arch_eml = resolved

    if draft_id and draft_id.lower().startswith("arch_eml:"):
        raw_name = draft_id[9:]
        if not raw_name or "/" in raw_name or "\\" in raw_name or ".." in raw_name:
            return {"ok": False, "error": "Identificativo bozza archiviata non valido."}
        if validated_arch_eml is None:
            ok, err, resolved = _validate_eml_strict_in_archive_dir(archive_dir / raw_name, bozze_dir)
            if not ok:
                return {"ok": False, "error": err}
            validated_arch_eml = resolved
    elif draft_id and draft_id.lower().startswith("eml:"):
        return {"ok": False, "error": "La bozza indicata è già attiva."}

    archived_list = load_archived_drafts(eff_user_root, include_detail=False)
    current: Optional[Dict[str, Any]] = None
    if draft_id:
        low_id = draft_id.lower()
        for item in archived_list:
            if item["id"].lower() == low_id:
                current = item
                break
            if item.get("numero") and str(item["numero"]).lower() == low_id:
                current = item
                break
            if low_id.startswith("prev:") and item.get("numero") and str(item["numero"]).lower() == low_id[5:]:
                current = item
                break
    if current is None and validated_arch_eml is not None:
        vkey = _norm_path_key(str(validated_arch_eml))
        for item in archived_list:
            if item.get("emlPath") and _norm_path_key(str(item["emlPath"])) == vkey:
                current = item
                break
        if current is None:
            current = _build_draft_from_eml(validated_arch_eml, include_detail=False, archived=True)

    if current is None:
        return {"ok": False, "error": "Bozza archiviata non trovata."}

    restored_path: Optional[Path] = None
    if current.get("kind") == "preventivo" and current.get("numero"):
        numero = str(current["numero"]).strip()
        if str(current.get("status") or "").upper() != "ANNULLATO":
            return {"ok": False, "error": "Il preventivo indicato non risulta archiviato."}

        eml_to_restore = validated_arch_eml
        if eml_to_restore is None:
            curr_eml_str = str(current.get("emlPath") or "").strip()
            if curr_eml_str:
                cand = Path(curr_eml_str)
                if not cand.exists():
                    cand = archive_dir / cand.name
                if cand.exists():
                    ok, _, resolved = _validate_eml_strict_in_archive_dir(cand, bozze_dir)
                    if ok:
                        eml_to_restore = resolved

        if eml_to_restore is not None and eml_to_restore.is_file():
            restored_path = _restore_eml_file(eml_to_restore, bozze_dir)

        db_path = workspace_paths.get_user_data_dir(user_root=eff_user_root) / "preventivi.sqlite"
        if not db_path.is_file():
            return {"ok": False, "error": "Archivio preventivi non trovato."}

        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(str(db_path), timeout=5.0)
            now_iso = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
            if restored_path is not None:
                conn.execute(
                    """
                    UPDATE preventivi
                    SET stato = 'BOZZA', eml_draft_path = ?, updated_at = ?
                    WHERE numero = ?
                      AND revisione = (SELECT MAX(revisione) FROM preventivi WHERE numero = ?)
                    """,
                    (str(restored_path), now_iso, numero, numero),
                )
            else:
                conn.execute(
                    """
                    UPDATE preventivi
                    SET stato = 'BOZZA', updated_at = ?
                    WHERE numero = ?
                      AND revisione = (SELECT MAX(revisione) FROM preventivi WHERE numero = ?)
                    """,
                    (now_iso, numero, numero),
                )
            conn.commit()
        except Exception as exc:
            return {"ok": False, "error": _clean_zero_tech(f"Impossibile ripristinare il preventivo: {exc}")}
        finally:
            if conn is not None:
                conn.close()

        new_draft_id = f"prev:{numero}"
    else:
        eml_to_restore = validated_arch_eml
        if eml_to_restore is None:
            curr_eml_str = str(current.get("emlPath") or "").strip()
            if not curr_eml_str:
                return {"ok": False, "error": "File della bozza archiviata non trovato."}
            ok, err, eml_to_restore = _validate_eml_strict_in_archive_dir(Path(curr_eml_str), bozze_dir)
            if not ok:
                return {"ok": False, "error": err}

        if eml_to_restore is None or not eml_to_restore.is_file():
            return {"ok": False, "error": "File della bozza archiviata non trovato."}

        restored_path = _restore_eml_file(eml_to_restore, bozze_dir)
        new_draft_id = f"eml:{restored_path.name}"

    desk_payload = action_load_desk({"tab": "all"}, eff_user_root)
    return {
        "ok": True,
        "action": "restored",
        "draftId": new_draft_id,
        "restoredPath": str(restored_path) if restored_path else None,
        "message": "Bozza ripristinata.",
        "desk": desk_payload,
    }


def action_delete_draft(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    if args.get("confirmed") is not True or args.get("user_confirmed_dialog") is not True:
        return {
            "ok": False,
            "blocked": True,
            "error": "Conferma esplicita richiesta per eliminare definitivamente la bozza.",
        }

    eff_user_root = _resolve_eff_user_root(args, user_root)
    bozze_dir = workspace_paths.get_bozze_dir(user_root=eff_user_root)

    current, eml_file, err = _resolve_target_draft_for_lifecycle(
        args, eff_user_root, bozze_dir, allow_archived=True
    )
    if err or current is None:
        return {"ok": False, "error": err or "Bozza non trovata."}

    if current.get("kind") == "preventivo":
        status_upper = str(current.get("status") or "").upper()
        if status_upper == "INVIATO" or current.get("sentAt"):
            return {
                "ok": False,
                "blocked": True,
                "error": "Questo preventivo è già stato inviato e non può essere eliminato definitivamente. Usa Archivia per nasconderlo conservando lo storico.",
            }

        if eml_file is not None and eml_file.is_file():
            _delete_eml_file(eml_file, bozze_dir)

        numero = str(current.get("numero") or "").strip()
        if numero:
            db_path = workspace_paths.get_user_data_dir(user_root=eff_user_root) / "preventivi.sqlite"
            if db_path.is_file():
                conn: Optional[sqlite3.Connection] = None
                try:
                    conn = sqlite3.connect(str(db_path), timeout=5.0)
                    conn.execute("DELETE FROM preventivi WHERE numero = ?", (numero,))
                    conn.commit()
                except Exception as exc:
                    return {"ok": False, "error": _clean_zero_tech(f"Impossibile eliminare il preventivo: {exc}")}
                finally:
                    if conn is not None:
                        conn.close()
    else:
        if eml_file is None or not eml_file.is_file():
            return {"ok": False, "error": "File della bozza non trovato."}
        _delete_eml_file(eml_file, bozze_dir)

    desk_payload = action_load_desk({"tab": "all"}, eff_user_root)
    return {
        "ok": True,
        "action": "deleted",
        "draftId": current["id"],
        "message": "Bozza eliminata definitivamente.",
        "desk": desk_payload,
    }


# ------------------------------------------------------------------------------
# Entrypoint CLI
# ------------------------------------------------------------------------------
ACTIONS = {
    "draft_card": action_draft_card,
    "open_desk": action_open_desk,
    "load_desk": action_load_desk,
    "save_draft": action_save_draft,
    "save_later": action_save_later,
    "send_confirmed": action_send_confirmed,
    "ack_event": action_ack_event,
    "archive_draft": action_archive_draft,
    "restore_draft": action_restore_draft,
    "delete_draft": action_delete_draft,
}


def main(argv: Optional[List[str]] = None) -> int:
    cli_args = list(sys.argv[1:] if argv is None else argv)
    if not cli_args:
        print(json.dumps({"ok": False, "error": "Azione bridge mancante."}, ensure_ascii=False))
        return 1

    action_name = cli_args[0].strip()
    if action_name not in ACTIONS:
        print(json.dumps({"ok": False, "error": f"Azione non supportata: {action_name}"}, ensure_ascii=False))
        return 1

    raw_payload = ""
    use_stdin = False
    rest = cli_args[1:]
    idx = 0
    while idx < len(rest):
        tok = rest[idx]
        if tok == "--stdin":
            use_stdin = True
        elif tok == "--args-json" and idx + 1 < len(rest):
            raw_payload = rest[idx + 1].strip()
            idx += 1
        elif tok.startswith("--args-json="):
            raw_payload = tok.split("=", 1)[1].strip()
        elif not raw_payload and tok.strip().startswith("{"):
            raw_payload = tok.strip()
        idx += 1

    if use_stdin and not raw_payload:
        try:
            raw_payload = sys.stdin.read().strip()
        except Exception:
            raw_payload = ""

    payload: Dict[str, Any] = {}
    if raw_payload:
        try:
            parsed = json.loads(raw_payload)
            if isinstance(parsed, dict):
                payload = parsed
        except Exception as exc:
            print(json.dumps({"ok": False, "error": f"Payload JSON non valido: {exc}"}, ensure_ascii=False))
            return 1

    try:
        user_root = workspace_paths.get_user_root(engine_root=ENGINE_ROOT)
        result = ACTIONS[action_name](payload, user_root)
    except Exception as exc:
        print(f"[backoffice_bridge] Errore in {action_name}: {exc}", file=sys.stderr)
        result = {"ok": False, "error": _clean_zero_tech(str(exc)) or "Errore interno durante l'operazione."}

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
