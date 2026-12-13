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

import base64
import copy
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
) -> Dict[str, Any]:
    """
    Aggiorna un file `.eml` preservando `X-Unsent: 1`, intestazioni di threading
    (`From`, `In-Reply-To`, `References`, `Message-ID`, `Reply-To`) e allegati verbatim.
    """
    existing: Dict[str, Any] = {}
    if eml_path.is_file():
        existing = _parse_eml_full(eml_path)

    final_from = existing.get("from_raw") or default_from
    final_to = (to_val if to_val is not None else existing.get("to_raw") or "").strip()
    final_cc = (cc_val if cc_val is not None else existing.get("cc") or "").strip()
    final_subject = (subject_val if subject_val is not None else existing.get("subject") or "").strip()
    final_body_text = (
        body_text_val if body_text_val is not None else existing.get("body_text") or ""
    )

    msg = EmailMessage()
    msg["X-Unsent"] = "1"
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


def _build_draft_from_preventivo(row: Dict[str, Any], include_detail: bool) -> Dict[str, Any]:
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

    item: Dict[str, Any] = {
        "id": f"prev:{numero}",
        "kind": "preventivo",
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

    item: Dict[str, Any] = {
        "id": f"arch_eml:{eml_path.name}" if archived else f"eml:{eml_path.name}",
        "kind": "email",
        "numero": None,
        "revisione": None,
        "status": "ARCHIVIATO" if archived else "BOZZA_EMAIL",
        "statusLabel": "Archiviata" if archived else "Bozza email",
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
        built_prev = _build_draft_from_preventivo(row_copy, include_detail=include_detail)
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
            built = _build_draft_from_eml(eml_p, include_detail=include_detail, archived=True)
            if built is not None:
                archived_drafts.append(built)

    archived_drafts.sort(key=lambda d: str(d.get("updatedAt") or ""), reverse=True)
    return archived_drafts


def load_all_drafts(user_root: Path, include_detail: bool = False) -> Tuple[List[Dict[str, Any]], set]:
    prev_rows, registered_eml_paths = _load_preventivi_rows(user_root)
    linked_path_keys = set(registered_eml_paths)
    linked_basenames = set()

    drafts: List[Dict[str, Any]] = []
    for row in prev_rows:
        eml_s = str(row.get("eml_draft_path") or "").strip()
        if eml_s:
            linked_path_keys.add(_norm_path_key(eml_s))
            linked_basenames.add(Path(eml_s).name.lower())
        drafts.append(_build_draft_from_preventivo(row, include_detail=include_detail))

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
            built = _build_draft_from_eml(eml_p, include_detail=include_detail)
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
            return _build_draft_from_eml(cand, include_detail=True)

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

            item = {
                "id": int(d["id"]),
                "source": source,
                "sourceLabel": _map_source_label(source),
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
            "emptyReason": "Nessuna bozza pronta trovata al momento.",
        }
    return {
        "ok": True,
        "viewMode": "inline_card",
        "draft": detail,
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
        _write_updated_eml(
            eml_path=target_eml,
            to_val=desired_to if (to_arg is not None or quote_updated) else None,
            cc_val=desired_cc if (cc_arg is not None or quote_updated) else None,
            subject_val=desired_subject if (subject_arg is not None or quote_updated) else None,
            body_text_val=desired_body if (body_text_arg is not None or quote_updated) else None,
            extra_attachments=[fresh_pdf_path] if fresh_pdf_path else None,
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
    return {
        "ok": True,
        "sent": True,
        "numero": eff_numero,
        "to": send_to,
        "subject": actual_subject,
        "sentSaved": bool(res_s.get("sent_saved")) if isinstance(res_s, dict) else False,
        "markSent": mark_sent_res,
        "detail": updated_detail,
        "message": (
            f"Email inviata a {send_to} e preventivo {eff_numero} aggiornato come inviato."
            if eff_numero
            else f"Email inviata correttamente a {send_to}."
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
# Impostazioni Preventivi Automatici (Watcher, Listino, Regole, Modelli)
# ------------------------------------------------------------------------------
DEFAULT_PREVENTIVI_CONFIG: Dict[str, Any] = {
    "schema_version": "1.0",
    "brand_title": "Consulenza & Automazione Back-Office",
    "brand_subtitle": "Proposta Commerciale / Documento Pro-Forma",
    "primary_color": "#1B365D",
    "accent_color": "#2B5B84",
    "prefisso_numero": "PREV",
    "validita_giorni": 30,
    "sconto_max_autonomo_pct": 5.0,
    "aliquota_iva_default": 22.0,
    "regime_fiscale_override": None,
    "bollo_forfettario_attivo": True,
    "bollo_forfettario_soglia": 77.47,
    "bollo_forfettario_importo": 2.00,
    "pagamento_nuovo_cliente": "30% all'accettazione / 70% a consegna",
    "pagamento_nuovo_acconto_pct": 30.0,
    "pagamento_cliente_storico": "Bonifico 30 gg D.F.",
    "pagamento_insoluto": "100% anticipato prima dell'avvio attività",
    "followup_giorni_default": 5,
    "duplicate_window_days": 45,
    "output_dir_rel": "runtime/preventivi",
    "default_email_account": None,
    "asset_listini": [],
    "asset_esempi_preventivi": [],
    "usa_storico_email_inviate": True,
    "istruzioni_ai": "",
    "firma_email": "",
    "stile_appreso": "",
}

DEFAULT_QUOTE_KEYWORDS: List[str] = [
    "preventivo",
    "quotazione",
    "offerta economica",
    "stima costi",
    "quanto costa",
    "listino",
    "pro-forma",
    "proforma",
]

DEFAULT_QUOTE_RULE: Dict[str, Any] = {
    "id": "richiesta_preventivo",
    "name": "Richiesta di Preventivo / Offerta",
    "enabled": False,
    "priority": 10,
    "source": "email",
    "action": "notify_and_wakeup",
    "match": {
        "any_keywords": list(DEFAULT_QUOTE_KEYWORDS),
        "min_keyword_hits": 1,
    },
    "prompt_template": (
        "Leggi Skills/SKILL_PREVENTIVI_COWORKING.md e elabora la richiesta di preventivo "
        "rilevata dal watcher ({sender} — '{subject}', account={account}, uid={uid}, "
        "source_path={source_path}). Prepara specchietto, Pro-Forma PDF e bozza sicura "
        "(MAI inviare senza conferma)."
    ),
}


def _read_json_file_safe(path: Path, default: Any) -> Any:
    if not path.is_file():
        return copy.deepcopy(default)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return copy.deepcopy(default)


def _atomic_write_json(target_path: Path, data: Any) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.is_file():
        try:
            shutil.copy2(target_path, Path(f"{target_path}.bak"))
        except OSError:
            pass
    tmp_path = target_path.with_name(f".{target_path.name}.{os.getpid()}.tmp")
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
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


def _parse_float_it(val: Any, default: float) -> float:
    if val is None or val == "":
        return default
    try:
        return float(str(val).strip().replace(",", "."))
    except (TypeError, ValueError):
        return default


def _parse_int_clamped(val: Any, default: int, lo: int, hi: int) -> int:
    if val is None or val == "":
        return default
    try:
        parsed = int(float(str(val).strip().replace(",", ".")))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, parsed))


def _slugify_code(text: str, max_len: int = 20) -> str:
    clean = re.sub(r"[^A-Za-z0-9]+", "_", (text or "").strip()).strip("_")
    return (clean[:max_len] or "VOCE").upper()


def _load_email_accounts_summary(user_root: Path) -> List[Dict[str, Any]]:
    profilo_path = workspace_paths.get_profilo_azienda_json(user_root=user_root)
    raw = _read_json_file_safe(profilo_path, {})
    canali = raw.get("canali_comunicazione") if isinstance(raw, dict) else {}
    if not isinstance(canali, dict):
        return []
    out: List[Dict[str, Any]] = []
    for acc in canali.get("email_accounts") or []:
        if not isinstance(acc, dict):
            continue
        alias = str(acc.get("alias") or "").strip()
        email_addr = str(acc.get("email") or "").strip()
        if not alias and not email_addr:
            continue
        out.append({
            "alias": alias or email_addr,
            "email": email_addr,
            "display_name": str(acc.get("display_name") or "").strip(),
            "is_default": bool(acc.get("is_default", False)),
        })
    return out


def _load_watcher_quote_section(user_root: Path) -> Dict[str, Any]:
    rules_path = workspace_paths.get_user_config_dir(user_root=user_root) / "watcher_rules.json"
    raw = _read_json_file_safe(rules_path, {})
    rules = raw.get("rules") if isinstance(raw, dict) and isinstance(raw.get("rules"), list) else []
    quote_rule = None
    for r in rules:
        if isinstance(r, dict) and str(r.get("id") or "").strip() == "richiesta_preventivo":
            quote_rule = r
            break

    eff_rule = quote_rule if quote_rule is not None else copy.deepcopy(DEFAULT_QUOTE_RULE)
    match_block = eff_rule.get("match") if isinstance(eff_rule.get("match"), dict) else {}
    kws = [
        str(k).strip()
        for k in (match_block.get("any_keywords") or DEFAULT_QUOTE_KEYWORDS)
        if str(k).strip()
    ]
    action_val = str(eff_rule.get("action") or "notify_and_wakeup").strip()
    if action_val not in ("notify_and_wakeup", "notify_only"):
        action_val = "notify_and_wakeup"

    email_cfg = raw.get("email") if isinstance(raw, dict) and isinstance(raw.get("email"), dict) else {}
    accounts = _load_email_accounts_summary(user_root)
    configured_alias = str(email_cfg.get("account") or "").strip()
    if not configured_alias and accounts:
        default_acc = next((a for a in accounts if a.get("is_default")), accounts[0])
        configured_alias = str(default_acc.get("alias") or "")

    resolved_email = ""
    for a in accounts:
        if a["alias"] == configured_alias or (configured_alias and a["email"] == configured_alias):
            resolved_email = a["email"]
            break
    if not resolved_email and accounts:
        resolved_email = accounts[0]["email"]

    poll_sec = _parse_int_clamped(
        raw.get("poll_interval_seconds") if isinstance(raw, dict) else 300,
        300,
        60,
        3600,
    )

    return {
        "enabled": bool(eff_rule.get("enabled", False)),
        "action": action_val,
        "keywords": kws,
        "min_keyword_hits": _parse_int_clamped(match_block.get("min_keyword_hits"), 1, 1, 10),
        "email_account": configured_alias,
        "email_address": resolved_email,
        "poll_interval_seconds": poll_sec,
        "available_accounts": accounts,
    }


def _load_preventivi_config_merged(user_root: Path) -> Dict[str, Any]:
    cfg_path = workspace_paths.get_user_config_dir(user_root=user_root) / "preventivi_config.json"
    cfg = copy.deepcopy(DEFAULT_PREVENTIVI_CONFIG)
    raw = _read_json_file_safe(cfg_path, {})
    if isinstance(raw, dict):
        for k, v in raw.items():
            if v is not None or k in ("regime_fiscale_override", "default_email_account"):
                cfg[k] = v
    return cfg


def _load_catalog_raw(user_root: Path) -> Dict[str, Any]:
    cat_path = workspace_paths.get_user_archivi_dir(user_root=user_root) / "catalogo_prestazioni.json"
    data = _read_json_file_safe(cat_path, {})
    if not isinstance(data, dict):
        data = {}
    items = [it for it in (data.get("items") or []) if isinstance(it, dict)]
    return {
        "schema_version": str(data.get("schema_version") or "1.0"),
        "archive_type": str(data.get("archive_type") or "catalogo_prestazioni"),
        "updated_at": str(data.get("updated_at") or ""),
        "items": items,
    }


def _load_templates_raw(user_root: Path) -> Dict[str, Any]:
    tpl_path = workspace_paths.get_user_archivi_dir(user_root=user_root) / "modelli_testi.json"
    data = _read_json_file_safe(tpl_path, {})
    if not isinstance(data, dict):
        data = {}
    items = [it for it in (data.get("items") or []) if isinstance(it, dict)]
    return {
        "schema_version": str(data.get("schema_version") or "1.0"),
        "archive_type": str(data.get("archive_type") or "modelli_testi"),
        "updated_at": str(data.get("updated_at") or ""),
        "items": items,
    }


_ASSET_EXTENSIONS = frozenset({".xlsx", ".xls", ".csv", ".pdf", ".docx", ".doc", ".eml", ".txt", ".md"})


def _normalize_asset_path_list(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    seen = set()
    for item in raw:
        s = str(item or "").strip()
        if not s:
            continue
        key = s.replace("\\", "/").lower() if os.name == "nt" else s.replace("\\", "/")
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def _inspect_asset_entries(paths: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for raw in paths:
        p_str = str(raw or "").strip()
        if not p_str:
            continue
        p = Path(p_str).expanduser()
        if p.is_dir():
            try:
                cnt = sum(
                    1 for f in p.iterdir()
                    if f.is_file() and not f.name.startswith(".") and not f.name.endswith(".bak")
                )
            except OSError:
                cnt = 0
            out.append({
                "path": str(p),
                "name": p.name or str(p),
                "kind": "dir",
                "exists": True,
                "file_count": cnt,
            })
        elif p.is_file():
            out.append({
                "path": str(p),
                "name": p.name,
                "kind": "file",
                "exists": True,
                "file_count": 1,
            })
        else:
            out.append({
                "path": p_str,
                "name": p.name or p_str,
                "kind": "missing",
                "exists": False,
                "file_count": 0,
            })
    return out


def _resolve_work_dir_safe(user_root: Path) -> Optional[Path]:
    try:
        wd = workspace_paths.get_work_dir(user_root=user_root)
        if wd and Path(wd).is_dir():
            return Path(wd).resolve()
    except Exception:
        pass
    return None


def _build_browse_ps_script(mode: str, purpose: str, initial_dir: str) -> str:
    safe_dir = initial_dir.replace("'", "''")
    if mode == "folder":
        desc = (
            "Seleziona la cartella con i listini prezzi"
            if purpose == "listino"
            else "Seleziona la cartella con preventivi o email di esempio"
        )
        return (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$owner = New-Object System.Windows.Forms.Form; "
            "$owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; "
            "$owner.Width = 1; $owner.Height = 1; $owner.ShowInTaskbar = $false; "
            "$owner.Opacity = 0; $owner.Show(); "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$dlg.Description = '{desc}'; "
            "$dlg.ShowNewFolderButton = $false; "
            f"if (Test-Path -LiteralPath '{safe_dir}') {{ $dlg.SelectedPath = '{safe_dir}' }}; "
            "$res = $dlg.ShowDialog($owner); "
            "$owner.Close(); $owner.Dispose(); "
            "if ($res -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) { "
            "  @{ cancelled = $false; paths = @($dlg.SelectedPath) } | ConvertTo-Json -Compress "
            "} else { "
            "  @{ cancelled = $true; paths = @() } | ConvertTo-Json -Compress "
            "}"
        )

    title = (
        "Seleziona listino prezzi o catalogo"
        if purpose == "listino"
        else "Seleziona preventivi o email di esempio"
    )
    filt = (
        "Documenti supportati (*.xlsx;*.xls;*.csv;*.pdf;*.docx;*.doc;*.eml;*.txt;*.md)"
        "|*.xlsx;*.xls;*.csv;*.pdf;*.docx;*.doc;*.eml;*.txt;*.md|Tutti i file (*.*)|*.*"
    )
    return (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$owner = New-Object System.Windows.Forms.Form; "
        "$owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; "
        "$owner.Width = 1; $owner.Height = 1; $owner.ShowInTaskbar = $false; "
        "$owner.Opacity = 0; $owner.Show(); "
        "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
        f"$dlg.Title = '{title}'; "
        f"$dlg.Filter = '{filt}'; "
        "$dlg.Multiselect = $true; "
        f"if (Test-Path -LiteralPath '{safe_dir}') {{ $dlg.InitialDirectory = '{safe_dir}' }}; "
        "$res = $dlg.ShowDialog($owner); "
        "$owner.Close(); $owner.Dispose(); "
        "if ($res -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.FileNames.Count -gt 0) { "
        "  @{ cancelled = $false; paths = @($dlg.FileNames) } | ConvertTo-Json -Compress "
        "} else { "
        "  @{ cancelled = $true; paths = @() } | ConvertTo-Json -Compress "
        "}"
    )


def action_browse_asset(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "error": "La finestra di selezione file nativa è disponibile solo su Windows."}
    eff_user_root = _resolve_eff_user_root(args, user_root)
    mode = "folder" if str(args.get("mode") or "file").strip().lower() == "folder" else "file"
    purpose = "esempi" if str(args.get("purpose") or "listino").strip().lower() == "esempi" else "listino"

    init_raw = str(args.get("initial_dir") or "").strip()
    init_dir = Path(init_raw).expanduser() if init_raw else None
    if init_dir is None or not init_dir.is_dir():
        init_dir = _resolve_work_dir_safe(eff_user_root) or (Path.home() / "Documents")

    ps_script = _build_browse_ps_script(mode, purpose, str(init_dir))
    encoded_cmd = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", encoded_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=_subprocess_creationflags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": True, "cancelled": True, "paths": [], "entries": []}
    except Exception as exc:
        return {"ok": False, "error": f"Impossibile aprire la finestra di selezione: {exc}"}

    out = (proc.stdout or "").strip()
    if not out:
        return {"ok": True, "cancelled": True, "paths": [], "entries": []}
    try:
        parsed = json.loads(out)
    except Exception:
        return {"ok": False, "error": "Risposta non valida dalla finestra di selezione."}

    cancelled = bool(parsed.get("cancelled", True))
    raw_paths = parsed.get("paths") or []
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    paths = _normalize_asset_path_list(raw_paths)
    return {
        "ok": True,
        "cancelled": cancelled or not paths,
        "paths": paths,
        "entries": _inspect_asset_entries(paths),
    }


def action_list_workspace_assets(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    work_dir = _resolve_work_dir_safe(eff_user_root)
    if work_dir is None:
        return {"ok": True, "work_dir": "", "entries": []}

    dirs: List[Dict[str, Any]] = []
    files: List[Dict[str, Any]] = []

    def _scan(cur: Path, depth: int) -> None:
        if depth > 2:
            return
        try:
            children = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for child in children:
            if child.name.startswith(".") or child.name.endswith(".bak"):
                continue
            rel = str(child.relative_to(work_dir)).replace("\\", "/")
            if child.is_dir():
                dirs.append({
                    "path": str(child),
                    "rel_path": rel,
                    "name": child.name,
                    "kind": "dir",
                    "ext": "",
                })
                if depth < 2:
                    _scan(child, depth + 1)
            elif child.is_file() and child.suffix.lower() in _ASSET_EXTENSIONS:
                files.append({
                    "path": str(child),
                    "rel_path": rel,
                    "name": child.name,
                    "kind": "file",
                    "ext": child.suffix.lower().lstrip("."),
                })

    _scan(work_dir, 1)
    entries = (dirs + files)[:80]
    return {
        "ok": True,
        "work_dir": str(work_dir),
        "entries": entries,
    }


def action_load_settings(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    cfg = _load_preventivi_config_merged(eff_user_root)
    templates = _load_templates_raw(eff_user_root)["items"]
    if not str(cfg.get("firma_email") or "").strip():
        firma_tpl = next(
            (t for t in templates if str(t.get("categoria") or "").lower() == "firma" and str(t.get("corpo") or "").strip()),
            None,
        )
        if firma_tpl:
            cfg["firma_email"] = str(firma_tpl.get("corpo") or "").strip()

    listini_paths = _normalize_asset_path_list(cfg.get("asset_listini"))
    esempi_paths = _normalize_asset_path_list(cfg.get("asset_esempi_preventivi"))
    cfg["asset_listini"] = listini_paths
    cfg["asset_esempi_preventivi"] = esempi_paths
    if not str(cfg.get("regime_fiscale_override") or "").strip():
        profilo_raw = _read_json_file_safe(workspace_paths.get_profilo_azienda_json(user_root=eff_user_root), {})
        anag = profilo_raw.get("anagrafica") if isinstance(profilo_raw, dict) and isinstance(profilo_raw.get("anagrafica"), dict) else {}
        cfg["effective_regime_fiscale"] = str(anag.get("regime_fiscale") or "RF01").strip().upper()
    else:
        cfg["effective_regime_fiscale"] = str(cfg["regime_fiscale_override"]).strip().upper()
    work_dir = _resolve_work_dir_safe(eff_user_root)

    return {
        "ok": True,
        "watcher": _load_watcher_quote_section(eff_user_root),
        "config": cfg,
        "assets_meta": {
            "listini": _inspect_asset_entries(listini_paths),
            "esempi": _inspect_asset_entries(esempi_paths),
        },
        "work_dir": str(work_dir) if work_dir else "",
        "catalog": _load_catalog_raw(eff_user_root)["items"],
        "templates": templates,
    }


def action_save_watcher_settings(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    rules_path = workspace_paths.get_user_config_dir(user_root=eff_user_root) / "watcher_rules.json"

    enabled = bool(args.get("enabled", False))
    action_val = str(args.get("action") or "notify_and_wakeup").strip()
    if action_val not in ("notify_and_wakeup", "notify_only"):
        return {"ok": False, "error": "Modalità di comportamento non valida."}

    raw_kws = args.get("keywords")
    if isinstance(raw_kws, str):
        tokens = re.split(r"[,;\r\n]+", raw_kws)
    elif isinstance(raw_kws, list):
        tokens = [str(k) for k in raw_kws]
    else:
        tokens = []

    dedup_kws: List[str] = []
    seen_low = set()
    for tok in tokens:
        clean = tok.strip()
        if not clean:
            continue
        low = clean.lower()
        if low not in seen_low:
            seen_low.add(low)
            dedup_kws.append(clean)

    if enabled and not dedup_kws:
        return {
            "ok": False,
            "error": "Inserisci almeno una parola chiave per attivare il controllo automatico.",
        }

    if rules_path.is_file():
        cfg = _read_json_file_safe(rules_path, {})
        if not isinstance(cfg, dict):
            cfg = {}
    else:
        try:
            watcher_dir = str(ENGINE_ROOT / "tools" / "watcher")
            if watcher_dir not in sys.path:
                sys.path.insert(0, watcher_dir)
            import rule_engine as _re_mod  # type: ignore
            cfg = copy.deepcopy(_re_mod.DEFAULT_WATCHER_RULES)
        except Exception:
            cfg = {
                "schema_version": "1.0",
                "poll_interval_seconds": 300,
                "email": {"account": None, "folder": "INBOX"},
                "rules": [copy.deepcopy(DEFAULT_QUOTE_RULE)],
            }

    rules = list(cfg.get("rules") or [])
    updated_rule = None
    for idx, r in enumerate(rules):
        if isinstance(r, dict) and str(r.get("id") or "").strip() == "richiesta_preventivo":
            r = copy.deepcopy(r)
            r["enabled"] = enabled
            r["action"] = action_val
            match_blk = dict(r.get("match") or {})
            if dedup_kws:
                match_blk["any_keywords"] = dedup_kws
            elif not match_blk.get("any_keywords"):
                match_blk["any_keywords"] = list(DEFAULT_QUOTE_KEYWORDS)
            match_blk.setdefault("min_keyword_hits", 1)
            r["match"] = match_blk
            rules[idx] = r
            updated_rule = r
            break

    if updated_rule is None:
        new_rule = copy.deepcopy(DEFAULT_QUOTE_RULE)
        new_rule["enabled"] = enabled
        new_rule["action"] = action_val
        new_rule["match"]["any_keywords"] = dedup_kws or list(DEFAULT_QUOTE_KEYWORDS)
        rules.insert(0, new_rule)

    cfg["rules"] = rules

    if "email_account" in args:
        acc_val = str(args.get("email_account") or "").strip()
        if acc_val:
            email_blk = dict(cfg.get("email") or {})
            email_blk["account"] = acc_val
            cfg["email"] = email_blk

    _atomic_write_json(rules_path, cfg)
    return {
        "ok": True,
        "message": "Controllo automatico email salvato.",
        "watcher": _load_watcher_quote_section(eff_user_root),
    }


def action_save_preventivi_config(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    cfg_path = workspace_paths.get_user_config_dir(user_root=eff_user_root) / "preventivi_config.json"
    cfg = _load_preventivi_config_merged(eff_user_root)

    if "brand_title" in args:
        val = str(args.get("brand_title") or "").strip()
        if val:
            cfg["brand_title"] = val
    if "brand_subtitle" in args:
        cfg["brand_subtitle"] = str(args.get("brand_subtitle") or "").strip()
    if "prefisso_numero" in args:
        raw_pref = re.sub(r"[^A-Za-z0-9_-]+", "", str(args.get("prefisso_numero") or "").strip()).upper()[:12]
        cfg["prefisso_numero"] = raw_pref or "PREV"
    if "validita_giorni" in args:
        cfg["validita_giorni"] = _parse_int_clamped(args.get("validita_giorni"), int(cfg.get("validita_giorni") or 30), 1, 365)
    if "sconto_max_autonomo_pct" in args:
        val = _parse_float_it(args.get("sconto_max_autonomo_pct"), float(cfg.get("sconto_max_autonomo_pct") or 5.0))
        cfg["sconto_max_autonomo_pct"] = round(max(0.0, min(100.0, val)), 2)
    if "aliquota_iva_default" in args:
        val = _parse_float_it(args.get("aliquota_iva_default"), float(cfg.get("aliquota_iva_default") or 22.0))
        cfg["aliquota_iva_default"] = round(max(0.0, min(100.0, val)), 2)
    if "regime_fiscale_override" in args:
        reg_val = str(args.get("regime_fiscale_override") or "").strip().upper()
        if reg_val in ("RF01", "RF19", "RF02", "ESENTE", "FUORI_CAMPO"):
            cfg["regime_fiscale_override"] = reg_val
        elif not reg_val:
            cfg["regime_fiscale_override"] = None
    if "bollo_forfettario_attivo" in args:
        cfg["bollo_forfettario_attivo"] = bool(args.get("bollo_forfettario_attivo"))
    if "pagamento_nuovo_cliente" in args:
        cfg["pagamento_nuovo_cliente"] = str(args.get("pagamento_nuovo_cliente") or "").strip()
    if "pagamento_cliente_storico" in args:
        cfg["pagamento_cliente_storico"] = str(args.get("pagamento_cliente_storico") or "").strip()
    if "pagamento_insoluto" in args:
        cfg["pagamento_insoluto"] = str(args.get("pagamento_insoluto") or "").strip()
    if "followup_giorni_default" in args:
        cfg["followup_giorni_default"] = _parse_int_clamped(
            args.get("followup_giorni_default"), int(cfg.get("followup_giorni_default") or 5), 1, 90
        )
    if "duplicate_window_days" in args:
        cfg["duplicate_window_days"] = _parse_int_clamped(
            args.get("duplicate_window_days"), int(cfg.get("duplicate_window_days") or 45), 1, 365
        )
    if "default_email_account" in args:
        acc_val = str(args.get("default_email_account") or "").strip()
        cfg["default_email_account"] = acc_val or None
    if "asset_listini" in args:
        cfg["asset_listini"] = _normalize_asset_path_list(args.get("asset_listini"))
    if "asset_esempi_preventivi" in args:
        cfg["asset_esempi_preventivi"] = _normalize_asset_path_list(args.get("asset_esempi_preventivi"))
    if "usa_storico_email_inviate" in args:
        cfg["usa_storico_email_inviate"] = bool(args.get("usa_storico_email_inviate"))
    if "istruzioni_ai" in args:
        cfg["istruzioni_ai"] = str(args.get("istruzioni_ai") or "").strip()
    if "firma_email" in args:
        cfg["firma_email"] = str(args.get("firma_email") or "").strip()
    if "stile_appreso" in args:
        cfg["stile_appreso"] = str(args.get("stile_appreso") or "").strip()

    _atomic_write_json(cfg_path, cfg)
    return {
        "ok": True,
        "message": "Impostazioni salvate.",
        "config": cfg,
        "assets_meta": {
            "listini": _inspect_asset_entries(_normalize_asset_path_list(cfg.get("asset_listini"))),
            "esempi": _inspect_asset_entries(_normalize_asset_path_list(cfg.get("asset_esempi_preventivi"))),
        },
    }


def action_save_catalog_item(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    cat_path = workspace_paths.get_user_archivi_dir(user_root=eff_user_root) / "catalogo_prestazioni.json"
    data = _load_catalog_raw(eff_user_root)
    items: List[Dict[str, Any]] = list(data["items"])

    nome = str(args.get("nome") or "").strip()
    if not nome:
        return {"ok": False, "error": "Il nome della voce di listino è obbligatorio."}

    prezzo = _parse_float_it(args.get("prezzo_unitario"), -1.0)
    if prezzo < 0:
        return {"ok": False, "error": "Inserisci un prezzo unitario valido (maggiore o uguale a zero)."}

    iva = _parse_float_it(args.get("aliquota_iva"), 22.0)
    iva = round(max(0.0, min(100.0, iva)), 2)

    raw_codice = str(args.get("codice") or "").strip()
    codice = raw_codice if raw_codice else _slugify_code(nome, max_len=16).replace("_", "-")
    unita = str(args.get("unita_misura") or "una_tantum").strip() or "una_tantum"
    categoria = str(args.get("categoria") or "").strip()
    descrizione = str(args.get("descrizione") or "").strip()
    natura_iva = str(args.get("natura_iva") or "").strip()
    note = str(args.get("note") or "").strip()
    attivo = bool(args.get("attivo", True))

    req_id = str(args.get("id") or "").strip()
    existing_idx = None
    if req_id:
        for idx, it in enumerate(items):
            if str(it.get("id") or "").strip() == req_id:
                existing_idx = idx
                break

    if existing_idx is not None:
        item_id = req_id
        updated_item = {
            "id": item_id,
            "codice": codice,
            "nome": nome,
            "categoria": categoria,
            "descrizione": descrizione,
            "unita_misura": unita,
            "prezzo_unitario": round(prezzo, 2),
            "aliquota_iva": iva,
            "natura_iva": natura_iva,
            "note": note,
            "attivo": attivo,
        }
        items[existing_idx] = updated_item
    else:
        existing_ids = {str(it.get("id") or "").strip() for it in items}
        base_slug = re.sub(r"[^a-z0-9]+", "_", nome.lower()).strip("_")[:24] or "voce"
        cand_id = f"pst_{base_slug}"
        counter = 2
        while cand_id in existing_ids:
            cand_id = f"pst_{base_slug}_{counter}"
            counter += 1
        updated_item = {
            "id": cand_id,
            "codice": codice,
            "nome": nome,
            "categoria": categoria,
            "descrizione": descrizione,
            "unita_misura": unita,
            "prezzo_unitario": round(prezzo, 2),
            "aliquota_iva": iva,
            "natura_iva": natura_iva,
            "note": note,
            "attivo": attivo,
        }
        items.append(updated_item)

    data["items"] = items
    data["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    _atomic_write_json(cat_path, data)
    return {
        "ok": True,
        "message": "Voce di listino salvata.",
        "item": updated_item,
        "catalog": items,
    }


def action_delete_catalog_item(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    cat_path = workspace_paths.get_user_archivi_dir(user_root=eff_user_root) / "catalogo_prestazioni.json"
    req_id = str(args.get("id") or "").strip()
    if not req_id:
        return {"ok": False, "error": "Identificativo voce di listino mancante."}

    data = _load_catalog_raw(eff_user_root)
    items = list(data["items"])
    kept = [it for it in items if str(it.get("id") or "").strip() != req_id]
    if len(kept) == len(items):
        return {"ok": False, "error": "Voce di listino non trovata."}

    data["items"] = kept
    data["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    _atomic_write_json(cat_path, data)
    return {
        "ok": True,
        "message": "Voce eliminata dal listino.",
        "catalog": kept,
    }


def action_save_template(args: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    eff_user_root = _resolve_eff_user_root(args, user_root)
    tpl_path = workspace_paths.get_user_archivi_dir(user_root=eff_user_root) / "modelli_testi.json"
    req_id = str(args.get("id") or "").strip()
    req_chiave = str(args.get("chiave") or "").strip()
    if not req_id and not req_chiave:
        return {"ok": False, "error": "Identificativo modello mancante."}

    corpo = str(args.get("corpo") or "").strip()
    if not corpo:
        return {"ok": False, "error": "Il testo del modello non può essere vuoto."}

    data = _load_templates_raw(eff_user_root)
    items = list(data["items"])
    target_idx = None
    for idx, it in enumerate(items):
        if req_id and str(it.get("id") or "").strip() == req_id:
            target_idx = idx
            break
        if req_chiave and str(it.get("chiave") or "").strip() == req_chiave:
            target_idx = idx
            break

    if target_idx is None:
        return {"ok": False, "error": "Modello non trovato."}

    updated = copy.deepcopy(items[target_idx])
    if "titolo" in args:
        t_val = str(args.get("titolo") or "").strip()
        if t_val:
            updated["titolo"] = t_val
    if "oggetto" in args:
        updated["oggetto"] = str(args.get("oggetto") or "").strip()
    updated["corpo"] = corpo
    if "attivo" in args:
        updated["attivo"] = bool(args.get("attivo"))

    items[target_idx] = updated
    data["items"] = items
    data["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    _atomic_write_json(tpl_path, data)
    return {
        "ok": True,
        "message": "Modello salvato.",
        "template": updated,
        "templates": items,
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
    "load_settings": action_load_settings,
    "save_watcher_settings": action_save_watcher_settings,
    "save_preventivi_config": action_save_preventivi_config,
    "save_catalog_item": action_save_catalog_item,
    "delete_catalog_item": action_delete_catalog_item,
    "save_template": action_save_template,
    "browse_asset": action_browse_asset,
    "list_workspace_assets": action_list_workspace_assets,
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
