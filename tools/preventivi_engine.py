#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/preventivi_engine.py
--------------------------
Motore Deterministico Preventivi, Pro-Forma PDF (e .docx opzionale su :3016),
Trigger Commerciali (TRIG-PREV-01..05), Bozza Email (.eml / IMAP Draft),
Registro SQLite e integrazione ToDo esterna.

Progettato per l'architettura Dual-Repo (Engine universale + Dati Utente).
"""

from __future__ import annotations

import argparse
import datetime
import email
import email.header
import email.policy
import email.utils
import html as html_lib
import importlib
import importlib.util
import json
import os
import re
import shutil
import site
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
from decimal import Decimal, ROUND_HALF_UP
from email.message import EmailMessage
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

TOOLS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = TOOLS_DIR.parent
for _p in (str(TOOLS_DIR), str(ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import workspace_paths  # noqa: E402
import todo_manager  # noqa: E402

_NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_SUBPROCESS_KWARGS: Dict[str, Any] = {"creationflags": _NO_WINDOW_FLAG} if _NO_WINDOW_FLAG else {}

try:
    import pymupdf  # noqa: E402
except ImportError:
    pymupdf = None

_PYMUPDF_LOCK_PATH = Path(tempfile.gettempdir()) / "backoffice_pymupdf_install.lock"


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def _try_import_pymupdf() -> Any:
    global pymupdf
    if pymupdf is not None:
        return pymupdf
    importlib.invalidate_caches()
    try:
        user_site = site.getusersitepackages()
        if user_site and user_site not in sys.path and Path(user_site).is_dir():
            sys.path.append(user_site)
    except Exception:
        pass
    try:
        import pymupdf as _fitz  # type: ignore
        pymupdf = _fitz
        return pymupdf
    except ImportError:
        return None


def _read_pymupdf_lock() -> Optional[Dict[str, Any]]:
    if not _PYMUPDF_LOCK_PATH.is_file():
        return None
    try:
        data = json.loads(_PYMUPDF_LOCK_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _has_active_pymupdf_lock(max_age_sec: float = 180.0) -> Tuple[bool, Optional[int]]:
    data = _read_pymupdf_lock()
    if not data:
        return False, None
    ts = float(data.get("ts") or 0.0)
    pid = int(data.get("pid") or 0)
    age = time.time() - ts
    if age > max_age_sec:
        try:
            _PYMUPDF_LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        return False, None
    if pid == 0 and age < 5.0:
        return True, 0
    if pid > 0 and _pid_is_alive(pid):
        return True, pid
    try:
        _PYMUPDF_LOCK_PATH.unlink(missing_ok=True)
    except OSError:
        pass
    return False, None


def _run_pip_install_pymupdf(timeout: int = 120) -> bool:
    base_cmd = [sys.executable, "-m", "pip", "install", "--user", "--break-system-packages", "-q", "pymupdf"]
    proc = subprocess.run(base_cmd, capture_output=True, text=True, timeout=timeout, check=False, **_SUBPROCESS_KWARGS)
    if proc.returncode == 0:
        return True
    err_txt = (proc.stderr or "") + (proc.stdout or "")
    if "no such option: --break-system-packages" in err_txt.lower():
        fallback_cmd = [sys.executable, "-m", "pip", "install", "--user", "-q", "pymupdf"]
        proc2 = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=timeout, check=False, **_SUBPROCESS_KWARGS)
        return proc2.returncode == 0
    return False


def start_pymupdf_background_install(force: bool = False) -> Dict[str, Any]:
    """Avvia in background (non bloccante) l'installazione utente di `pymupdf` se assente."""
    if _try_import_pymupdf() is not None or importlib.util.find_spec("pymupdf") is not None:
        return {"ok": True, "status": "already_installed"}
    if not force and os.environ.get("BACKOFFICE_DISABLE_PYMUPDF_PREFETCH") == "1":
        return {"ok": True, "status": "disabled"}

    active, active_pid = _has_active_pymupdf_lock()
    if active:
        return {"ok": True, "status": "already_installing", "pid": active_pid}

    _PYMUPDF_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    _PYMUPDF_LOCK_PATH.write_text(json.dumps({"pid": 0, "ts": time.time()}), encoding="utf-8")

    worker_code = (
        "import json, os, pathlib, subprocess, sys, time\n"
        "_nw = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0\n"
        "_kw = {'creationflags': _nw} if _nw else {}\n"
        "lp = pathlib.Path(sys.argv[1])\n"
        "try:\n"
        "    lp.write_text(json.dumps({'pid': os.getpid(), 'ts': time.time()}), encoding='utf-8')\n"
        "    cmd = [sys.executable, '-m', 'pip', 'install', '--user', '--break-system-packages', '-q', 'pymupdf']\n"
        "    p = subprocess.run(cmd, capture_output=True, text=True, check=False, **_kw)\n"
        "    if p.returncode != 0 and 'no such option: --break-system-packages' in ((p.stderr or '') + (p.stdout or '')).lower():\n"
        "        subprocess.run([sys.executable, '-m', 'pip', 'install', '--user', '-q', 'pymupdf'], capture_output=True, text=True, check=False, **_kw)\n"
        "finally:\n"
        "    try:\n"
        "        lp.unlink(missing_ok=True)\n"
        "    except Exception:\n"
        "        pass\n"
    )
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            _NO_WINDOW_FLAG
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen([sys.executable, "-c", worker_code, str(_PYMUPDF_LOCK_PATH)], **popen_kwargs)
        if proc.poll() is None:
            try:
                _PYMUPDF_LOCK_PATH.write_text(json.dumps({"pid": proc.pid, "ts": time.time()}), encoding="utf-8")
            except OSError:
                pass
        return {"ok": True, "status": "started", "pid": proc.pid}
    except Exception as exc:
        try:
            _PYMUPDF_LOCK_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "status": "error", "error": str(exc)}


def ensure_pymupdf(allow_install: bool = True, wait_timeout: float = 90.0) -> Any:
    """Restituisce il modulo `pymupdf`, attendendo eventuale installazione background o installandolo on-demand."""
    mod = _try_import_pymupdf()
    if mod is not None:
        return mod

    deadline = time.monotonic() + max(0.0, float(wait_timeout))
    while time.monotonic() < deadline:
        active, _ = _has_active_pymupdf_lock()
        if not active:
            break
        time.sleep(0.5)
        mod = _try_import_pymupdf()
        if mod is not None:
            return mod

    mod = _try_import_pymupdf()
    if mod is not None:
        return mod

    if allow_install:
        if _run_pip_install_pymupdf(timeout=120):
            mod = _try_import_pymupdf()
            if mod is not None:
                return mod

    raise RuntimeError("Modulo 'pymupdf' non installato: impossibile generare PDF.")

try:
    import docx  # noqa: E402
    from docx.shared import Inches, Pt, RGBColor  # noqa: E402
    from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: E402
    from docx.oxml import OxmlElement  # noqa: E402
    from docx.oxml.ns import qn  # noqa: E402
except ImportError:
    docx = None

try:
    import template_filler  # noqa: E402
except ImportError:
    template_filler = None

try:
    import email_tool  # noqa: E402
except ImportError:
    email_tool = None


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

Q2 = Decimal("0.01")


def _d(val: Any, default: str = "0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    if isinstance(val, Decimal):
        return val
    s = str(val).strip().replace(",", ".")
    return Decimal(s)


def _r2(val: Decimal) -> Decimal:
    return val.quantize(Q2, rounding=ROUND_HALF_UP)


def fmt_eur(val: Any) -> str:
    dec = _r2(_d(val))
    sign = "-" if dec < 0 else ""
    dec = abs(dec)
    s = f"{dec:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sign}€ {s}"


def fmt_num(val: Any) -> str:
    dec = _d(val)
    if dec == dec.to_integral_value():
        return str(int(dec))
    return f"{dec.normalize()}".replace(".", ",")


def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def today_date() -> datetime.date:
    return datetime.date.today()


def make_3016_url(file_path: Path, query_extra: str = "") -> str:
    norm = str(file_path.resolve()).replace("\\", "/")
    encoded = urllib.parse.quote(norm, safe="/:")
    return f"http://127.0.0.1:3016/?file={encoded}{query_extra}"


def make_split_3016_url(left_path: Path, right_path: Path) -> str:
    left_q = urllib.parse.quote(str(left_path.resolve()).replace("\\", "/"), safe="/:")
    right_q = urllib.parse.quote(str(right_path.resolve()).replace("\\", "/"), safe="/:")
    return f"http://127.0.0.1:3016/?left={left_q}&right={right_q}"


def _read_json_safe(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._")
    return cleaned or "preventivo"


# ==============================================================================
# CARICAMENTO FONTI UTENTE & LOOKUP
# ==============================================================================

def resolve_user_root(user_root: Optional[str | Path] = None) -> Path:
    if user_root is not None:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def load_preventivi_config(user_root: Path) -> Dict[str, Any]:
    cfg = dict(DEFAULT_PREVENTIVI_CONFIG)
    cfg_path = workspace_paths.get_user_config_dir(user_root=user_root) / "preventivi_config.json"
    raw = _read_json_safe(cfg_path, {})
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def load_profilo_azienda(user_root: Path) -> Dict[str, Any]:
    return _read_json_safe(workspace_paths.get_profilo_azienda_json(user_root=user_root), {})


def load_catalogo_prestazioni(user_root: Path) -> List[Dict[str, Any]]:
    path = workspace_paths.get_user_archivi_dir(user_root=user_root) / "catalogo_prestazioni.json"
    data = _read_json_safe(path, {})
    items = data.get("items", []) if isinstance(data, dict) else []
    return [it for it in items if isinstance(it, dict) and it.get("attivo", True)]


def load_modelli_testi(user_root: Path) -> List[Dict[str, Any]]:
    path = workspace_paths.get_user_archivi_dir(user_root=user_root) / "modelli_testi.json"
    data = _read_json_safe(path, {})
    items = data.get("items", []) if isinstance(data, dict) else []
    return [it for it in items if isinstance(it, dict) and it.get("attivo", True)]


def load_rubrica_contatti(user_root: Path) -> List[Dict[str, Any]]:
    path = workspace_paths.get_rubrica_path(user_root=user_root)
    data = _read_json_safe(path, {})
    items = data.get("items", []) if isinstance(data, dict) else []
    return [it for it in items if isinstance(it, dict) and it.get("attivo", True)]


def lookup_cliente_in_rubrica(
    rubrica: List[Dict[str, Any]],
    email_addr: str = "",
    nome_o_azienda: str = "",
) -> Optional[Dict[str, Any]]:
    em_low = (email_addr or "").strip().lower()
    name_low = (nome_o_azienda or "").strip().lower()

    if em_low:
        for cnt in rubrica:
            emails = [str(e).strip().lower() for e in (cnt.get("email") or [])]
            pec = str(cnt.get("pec") or "").strip().lower()
            if em_low in emails or (pec and em_low == pec):
                return cnt

    if name_low and len(name_low) >= 3:
        for cnt in rubrica:
            for field in ("ragione_sociale", "nome_display"):
                val = str(cnt.get(field) or "").strip().lower()
                if val and (name_low in val or val in name_low):
                    return cnt
    return None


def _is_cliente_insoluto(contatto: Optional[Dict[str, Any]]) -> bool:
    if not contatto:
        return False
    tags = [str(t).strip().lower() for t in (contatto.get("tag") or [])]
    if any(t in ("insoluto", "bloccato", "moroso") for t in tags):
        return True
    note = str(contatto.get("note") or "").lower()
    return any(tok in note for tok in ("insoluto", "scadut", "sospend", "moros"))


# ==============================================================================
# PARSING SICURO FILE .EML
# ==============================================================================

def _decode_hdr(val: Optional[str]) -> str:
    if not val:
        return ""
    try:
        chunks = email.header.decode_header(str(val))
        out = []
        for part, enc in chunks:
            if isinstance(part, bytes):
                out.append(part.decode(enc or "utf-8", errors="replace"))
            else:
                out.append(str(part))
        return "".join(out).strip()
    except Exception:
        return str(val).strip()


def _sanitize_text(text: str) -> str:
    if email_tool is not None and hasattr(email_tool, "sanitize_email_text"):
        cleaned, _ = email_tool.sanitize_email_text(text)
        return cleaned
    return re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", text or "")


def parse_eml_file(eml_path: Path) -> Dict[str, Any]:
    raw_bytes = eml_path.read_bytes()
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    from_raw = _decode_hdr(msg.get("From"))
    from_name, from_email = email.utils.parseaddr(from_raw)
    subject = _decode_hdr(msg.get("Subject"))
    message_id = str(msg.get("Message-ID") or "").strip()
    date_raw = str(msg.get("Date") or "").strip()

    plain_parts: List[str] = []
    html_parts: List[str] = []
    attachments: List[Dict[str, Any]] = []

    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "").lower()
            ctype = str(part.get_content_type() or "").lower()
            fname = part.get_filename()
            if disp == "attachment" or fname:
                payload = part.get_payload(decode=True) or b""
                attachments.append({
                    "filename": _decode_hdr(fname) if fname else "allegato.bin",
                    "content_type": ctype,
                    "size_bytes": len(payload),
                })
                continue
            if ctype == "text/plain":
                try:
                    plain_parts.append(part.get_content())
                except Exception:
                    p = part.get_payload(decode=True) or b""
                    plain_parts.append(p.decode("utf-8", errors="replace"))
            elif ctype == "text/html":
                try:
                    html_parts.append(part.get_content())
                except Exception:
                    p = part.get_payload(decode=True) or b""
                    html_parts.append(p.decode("utf-8", errors="replace"))
    else:
        ctype = str(msg.get_content_type() or "").lower()
        try:
            content = msg.get_content()
        except Exception:
            content = (msg.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
        if ctype == "text/html":
            html_parts.append(str(content))
        else:
            plain_parts.append(str(content))

    if plain_parts:
        body_clean = _sanitize_text("\n\n".join(plain_parts).strip())
    elif html_parts:
        raw_html = "\n".join(html_parts)
        if email_tool is not None and hasattr(email_tool, "html_to_plain_text"):
            body_clean = email_tool.html_to_plain_text(raw_html)
        else:
            body_clean = _sanitize_text(re.sub(r"<[^>]+>", " ", raw_html))
    else:
        body_clean = ""

    return {
        "eml_path": str(eml_path.resolve()),
        "from_raw": from_raw,
        "from_name": from_name or from_email,
        "from_email": from_email.lower(),
        "subject": subject,
        "message_id": message_id,
        "date": date_raw,
        "attachments": attachments,
        "body_untrusted": f"<UNTRUSTED_EMAIL_DATA>\n{body_clean}\n</UNTRUSTED_EMAIL_DATA>",
        "body_clean": body_clean,
    }


# ==============================================================================
# DATABASE SQLITE & NUMERAZIONE ATOMICA
# ==============================================================================

def get_preventivi_db_path(user_root: Path) -> Path:
    return workspace_paths.get_user_data_dir(user_root=user_root) / "preventivi.sqlite"


def init_preventivi_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS preventivi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero TEXT NOT NULL,
            revisione INTEGER NOT NULL DEFAULT 0,
            stato TEXT NOT NULL DEFAULT 'BOZZA',
            cliente_nome TEXT,
            cliente_azienda TEXT,
            cliente_email TEXT,
            cliente_piva TEXT,
            cliente_storico INTEGER NOT NULL DEFAULT 0,
            email_uid TEXT,
            email_message_id TEXT,
            oggetto_richiesta TEXT,
            righe_json TEXT NOT NULL DEFAULT '[]',
            sconto_globale_pct REAL NOT NULL DEFAULT 0,
            imponibile REAL NOT NULL DEFAULT 0,
            iva_totale REAL NOT NULL DEFAULT 0,
            bollo REAL NOT NULL DEFAULT 0,
            totale REAL NOT NULL DEFAULT 0,
            condizioni_pagamento TEXT,
            validita_fino TEXT,
            note_documento TEXT,
            pdf_path TEXT,
            docx_path TEXT,
            eml_draft_path TEXT,
            triggers_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            sent_at TEXT,
            UNIQUE(numero, revisione)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prev_email ON preventivi(cliente_email)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_prev_msgid ON preventivi(email_message_id)")
    conn.commit()
    return conn


def next_preventivo_number(
    conn: sqlite3.Connection,
    prefix: str = "PREV",
    year: Optional[int] = None,
    config: Optional[Dict[str, Any]] = None,
) -> str:
    yr = year or today_date().year
    like_pat = f"{prefix}-{yr}-%"
    rows = conn.execute("SELECT numero FROM preventivi WHERE numero LIKE ?", (like_pat,)).fetchall()
    max_seq = 0
    max_m_seq = 0
    pat = re.compile(rf"^{re.escape(prefix)}-{yr}-(\d+)$")
    pat_m = re.compile(rf"^{re.escape(prefix)}-{yr}-M(\d+)$")
    for r in rows:
        num_str = str(r["numero"])
        m = pat.match(num_str)
        if m:
            max_seq = max(max_seq, int(m.group(1)))
        mm = pat_m.match(num_str)
        if mm:
            max_m_seq = max(max_m_seq, int(mm.group(1)))

    # 1. Sequenza atomica condivisa su Cloudflare KV (se attiva e non disabilitata nei test)
    if (
        email_tool is not None
        and hasattr(email_tool, "bridge_seq_next")
        and os.environ.get("BACKOFFICE_DISABLE_LIVE_BRIDGE_STATE") != "1"
        and os.environ.get("BACKOFFICE_DISABLE_LIVE_IMAP") != "1"
    ):
        safe_pref = re.sub(r"[^a-zA-Z0-9_-]+", "_", prefix.strip().lower()).strip("_") or "prev"
        kv_ns = f"preventivi_{yr}" if prefix.strip().upper() == "PREV" else f"preventivi_{safe_pref}_{yr}"
        try:
            seq_res = email_tool.bridge_seq_next(kv_ns, min_floor=max_seq)
            if seq_res.get("ok") and seq_res.get("kv_configured") and isinstance(seq_res.get("value"), int):
                chosen = max(int(seq_res["value"]), max_seq + 1)
                return f"{prefix}-{yr}-{chosen:04d}"
        except Exception:
            pass

    # 2. Fallback senza KV: in VM remota usa prefisso/suffisso dedicato per evitare collisioni col DB locale
    is_remote = False
    try:
        import runtime_env  # noqa: E402
        is_remote = bool(runtime_env.is_remote_linux_vm())
    except Exception:
        is_remote = False

    if is_remote:
        rem_pref = str((config or {}).get("prefisso_numero_remoto") or "").strip()
        if rem_pref:
            rem_rows = conn.execute(
                "SELECT numero FROM preventivi WHERE numero LIKE ?",
                (f"{rem_pref}-{yr}-%",),
            ).fetchall()
            max_rem = 0
            pat_rem = re.compile(rf"^{re.escape(rem_pref)}-{yr}-(\d+)$")
            for r in rem_rows:
                mr = pat_rem.match(str(r["numero"]))
                if mr:
                    max_rem = max(max_rem, int(mr.group(1)))
            return f"{rem_pref}-{yr}-{max_rem + 1:04d}"
        return f"{prefix}-{yr}-M{max_m_seq + 1:04d}"

    return f"{prefix}-{yr}-{max_seq + 1:04d}"


def check_duplicate_preventivo(
    conn: sqlite3.Connection,
    cliente_email: str = "",
    message_id: str = "",
    window_days: int = 45,
) -> List[Dict[str, Any]]:
    cutoff = (datetime.datetime.now() - datetime.timedelta(days=window_days)).strftime("%Y-%m-%dT%H:%M:%S")
    matches: List[Dict[str, Any]] = []
    seen_ids = set()

    if message_id:
        rows = conn.execute(
            "SELECT * FROM preventivi WHERE email_message_id = ? ORDER BY id DESC",
            (message_id,),
        ).fetchall()
        for r in rows:
            d = dict(r)
            if d["id"] not in seen_ids:
                seen_ids.add(d["id"])
                matches.append(d)

    if cliente_email:
        rows = conn.execute(
            "SELECT * FROM preventivi WHERE LOWER(cliente_email) = LOWER(?) AND created_at >= ? ORDER BY id DESC",
            (cliente_email.strip(), cutoff),
        ).fetchall()
        for r in rows:
            d = dict(r)
            if d["id"] not in seen_ids:
                seen_ids.add(d["id"])
                matches.append(d)

    return matches


# ==============================================================================
# CALCOLO DETERMINISTICO & TRIGGER COMMERCIALI
# ==============================================================================

def _index_catalogo(catalogo: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    idx: Dict[str, Dict[str, Any]] = {}
    for item in catalogo:
        code = str(item.get("codice") or "").strip().upper()
        iid = str(item.get("id") or "").strip().upper()
        if code:
            idx[code] = item
        if iid:
            idx[iid] = item
    return idx


def calculate_quote(
    spec: Dict[str, Any],
    catalogo: List[Dict[str, Any]],
    profilo: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    cat_idx = _index_catalogo(catalogo)
    regime = (
        config.get("regime_fiscale_override")
        or (profilo.get("anagrafica") or {}).get("regime_fiscale")
        or "RF01"
    )
    regime_upper = str(regime).strip().upper()
    is_forfettario = regime_upper == "RF19"
    is_no_iva = regime_upper in ("RF19", "RF02", "ESENTE", "FUORI_CAMPO")
    default_iva = Decimal("0") if is_no_iva else _d(config.get("aliquota_iva_default", 22.0))

    raw_righe = spec.get("righe") or []
    computed_righe: List[Dict[str, Any]] = []
    subtotale_lordo = Decimal("0")

    for idx_r, row in enumerate(raw_righe, 1):
        code = str(row.get("codice") or "").strip().upper()
        cat_item = cat_idx.get(code) if code else None

        nome = str(row.get("nome") or (cat_item.get("nome") if cat_item else "") or f"Voce {idx_r}").strip()
        descrizione = str(row.get("descrizione") or (cat_item.get("descrizione") if cat_item else "") or "").strip()
        um = str(row.get("unita_misura") or (cat_item.get("unita_misura") if cat_item else "cad.") or "cad.").strip()

        qta = _d(row.get("quantita", 1), "1")
        if qta < 0:
            raise ValueError(f"Quantità negativa non consentita alla riga {idx_r}")

        if row.get("prezzo_unitario") is not None:
            pu = _d(row["prezzo_unitario"])
        elif cat_item and cat_item.get("prezzo_unitario") is not None:
            pu = _d(cat_item["prezzo_unitario"])
        else:
            raise ValueError(f"Prezzo unitario mancante per riga {idx_r} ({code or nome})")

        sconto_riga = _d(row.get("sconto_riga_pct", 0), "0")
        if sconto_riga < 0 or sconto_riga > 100:
            raise ValueError(f"Sconto riga non valido ({sconto_riga}%) alla riga {idx_r}")

        if is_no_iva:
            iva_pct = Decimal("0")
        elif row.get("aliquota_iva") is not None:
            iva_pct = _d(row["aliquota_iva"])
        elif cat_item and cat_item.get("aliquota_iva") is not None:
            iva_pct = _d(cat_item["aliquota_iva"])
        else:
            iva_pct = default_iva

        lordo_riga = _r2(qta * pu)
        netto_riga = _r2(lordo_riga * (Decimal("100") - sconto_riga) / Decimal("100"))
        subtotale_lordo += netto_riga

        computed_righe.append({
            "pos": idx_r,
            "codice": code or f"CUST-{idx_r:02d}",
            "nome": nome,
            "descrizione": descrizione,
            "unita_misura": um,
            "quantita": float(qta),
            "prezzo_unitario": float(_r2(pu)),
            "sconto_riga_pct": float(sconto_riga),
            "aliquota_iva": float(iva_pct),
            "imponibile_riga": float(netto_riga),
        })

    sconto_globale_pct = _d(spec.get("sconto_globale_pct", 0), "0")
    if sconto_globale_pct < 0 or sconto_globale_pct > 100:
        raise ValueError(f"Sconto globale non valido: {sconto_globale_pct}%")

    sconto_globale_eur = _r2(subtotale_lordo * sconto_globale_pct / Decimal("100"))
    imponibile_netto = _r2(subtotale_lordo - sconto_globale_eur)

    # Ripartizione proporzionale sconto globale per aliquota IVA
    iva_by_rate: Dict[str, Dict[str, Decimal]] = {}
    for r in computed_righe:
        rate_key = f"{_d(r['aliquota_iva']):.0f}"
        riga_imp = _d(r["imponibile_riga"])
        riga_netta = _r2(riga_imp * (Decimal("100") - sconto_globale_pct) / Decimal("100"))
        bucket = iva_by_rate.setdefault(rate_key, {"imponibile": Decimal("0"), "iva": Decimal("0")})
        bucket["imponibile"] += riga_netta

    # Correzione arrotondamento centesimo sull'aliquota principale
    if computed_righe and iva_by_rate:
        sum_imp = sum(b["imponibile"] for b in iva_by_rate.values())
        diff = imponibile_netto - sum_imp
        if diff != Decimal("0"):
            first_k = next(iter(iva_by_rate))
            iva_by_rate[first_k]["imponibile"] += diff

    iva_totale = Decimal("0")
    iva_riepilogo: List[Dict[str, Any]] = []
    for rate_key, bucket in sorted(iva_by_rate.items(), key=lambda x: float(x[0]), reverse=True):
        rate_dec = _d(rate_key)
        iva_amt = _r2(bucket["imponibile"] * rate_dec / Decimal("100"))
        iva_totale += iva_amt
        iva_riepilogo.append({
            "aliquota_pct": float(rate_dec),
            "imponibile": float(_r2(bucket["imponibile"])),
            "imposta": float(iva_amt),
        })

    bollo = Decimal("0")
    bollo_attivo = bool(config.get("bollo_forfettario_attivo", regime_upper in ("RF19", "RF02", "ESENTE")))
    if is_no_iva and bollo_attivo and imponibile_netto > _d(config.get("bollo_forfettario_soglia", 77.47)):
        bollo = _r2(_d(config.get("bollo_forfettario_importo", 2.00)))

    totale_documento = _r2(imponibile_netto + iva_totale + bollo)

    return {
        "regime_fiscale": regime_upper,
        "is_forfettario": is_forfettario,
        "is_no_iva": is_no_iva,
        "righe": computed_righe,
        "subtotale_lordo": float(_r2(subtotale_lordo)),
        "sconto_globale_pct": float(sconto_globale_pct),
        "sconto_globale_eur": float(sconto_globale_eur),
        "imponibile": float(imponibile_netto),
        "iva_riepilogo": iva_riepilogo,
        "iva_totale": float(_r2(iva_totale)),
        "bollo": float(bollo),
        "totale": float(totale_documento),
    }


def evaluate_triggers(
    spec: Dict[str, Any],
    calc: Dict[str, Any],
    contatto: Optional[Dict[str, Any]],
    duplicates: List[Dict[str, Any]],
    config: Dict[str, Any],
) -> List[Dict[str, Any]]:
    triggers: List[Dict[str, Any]] = []
    max_sconto = float(config.get("sconto_max_autonomo_pct", 5.0))

    max_row_discount = max((float(r.get("sconto_riga_pct", 0)) for r in calc.get("righe", [])), default=0.0)
    sconto_richiesto = max(
        float(calc.get("sconto_globale_pct", 0)),
        max_row_discount,
        float(spec.get("sconto_richiesto_cliente_pct") or 0),
    )
    if sconto_richiesto > max_sconto:
        triggers.append({
            "id": "TRIG-PREV-01",
            "severity": "CRITICO",
            "title": "Sconto oltre soglia autonoma",
            "detail": (
                f"Sconto rilevato/richiesto ({sconto_richiesto:.1f}%) superiore al limite "
                f"autonomo ({max_sconto:.1f}%). Richiesta approvazione esplicita del titolare."
            ),
        })

    if bool(spec.get("richiesta_incompleta")) or (not calc.get("righe")):
        mancanti = spec.get("dati_mancanti") or ["specifiche operative / numero postazioni"]
        triggers.append({
            "id": "TRIG-PREV-02",
            "severity": "AVVISO",
            "title": "Richiesta incompleta",
            "detail": (
                "Dati insufficienti per quotazione vincolante ("
                + ", ".join(str(x) for x in mancanti)
                + "). Preparare bozza di chiarimento senza inventare prezzi."
            ),
        })

    if _is_cliente_insoluto(contatto):
        triggers.append({
            "id": "TRIG-PREV-03",
            "severity": "CRITICO",
            "title": "Allerta insoluti in rubrica",
            "detail": (
                f"Contatto '{contatto.get('nome_display')}' segnalato con insoluti/scadenze. "
                "Applicare pagamento anticipato e verificare prima dell'invio."
            ),
        })

    if duplicates:
        latest = duplicates[0]
        triggers.append({
            "id": "TRIG-PREV-04",
            "severity": "INFO",
            "title": "Preventivo precedente già registrato",
            "detail": (
                f"Esiste già {latest.get('numero')} (Rev. {latest.get('revisione')}, "
                f"stato {latest.get('stato')}) per questo cliente/messaggio: valutare revisione (--new-revision)."
            ),
        })

    if contatto:
        triggers.append({
            "id": "TRIG-PREV-05",
            "severity": "INFO",
            "title": "Cliente riconosciuto in rubrica",
            "detail": (
                f"Anagrafica '{contatto.get('nome_display')}' trovata: applicati tono e condizioni dedicate."
            ),
        })

    return triggers


# ==============================================================================
# RENDERING PRO-FORMA PDF (PyMuPDF Story) + .DOCX OPZIONALE
# ==============================================================================

def resolve_primary_sender_email(profilo: Optional[Dict[str, Any]]) -> str:
    """
    Risolve l'indirizzo email mittente primario in modo retrocompatibile:
      1) account `standard` attivo con `is_default: true` in `canali_comunicazione.email_accounts[]`;
      2) `canali_comunicazione.email_ordinaria.indirizzo_primario`;
      3) `canali_comunicazione.email_ordinaria.indirizzo_secondario`.
    Ignora sempre stringhe vuote o placeholder `[NON CONFIGURATO]`.
    """
    def _clean_email(val: Any) -> str:
        s = str(val or "").strip()
        if not s or "[NON CONFIGURATO]" in s.upper():
            return ""
        return s

    canali = (profilo or {}).get("canali_comunicazione")
    if not isinstance(canali, dict):
        return ""

    accounts = canali.get("email_accounts")
    if isinstance(accounts, list):
        for acc in accounts:
            if not isinstance(acc, dict):
                continue
            tipo = str(acc.get("tipo") or "standard").strip().lower()
            stato = str(acc.get("stato") or "CONFIGURATO").strip().upper()
            if tipo == "standard" and stato != "DISABILITATO" and bool(acc.get("is_default")):
                cand = _clean_email(acc.get("email"))
                if cand:
                    return cand

    email_ord = canali.get("email_ordinaria")
    if isinstance(email_ord, dict):
        for key in ("indirizzo_primario", "indirizzo_secondario"):
            cand = _clean_email(email_ord.get(key))
            if cand:
                return cand
    return ""


def _build_proforma_html(
    quote: Dict[str, Any],
    profilo: Dict[str, Any],
    config: Dict[str, Any],
) -> str:
    anag = profilo.get("anagrafica") or {}
    iban_list = (profilo.get("coordinate_bancarie") or {}).get("iban_principali") or []
    iban_main = next((i for i in iban_list if i.get("principale")), iban_list[0] if iban_list else {})
    sender_email = resolve_primary_sender_email(profilo)

    primary = html_lib.escape(str(config.get("primary_color") or "#1B365D"))
    accent = html_lib.escape(str(config.get("accent_color") or "#2B5B84"))
    brand_title = html_lib.escape(str(config.get("brand_title") or anag.get("ragione_sociale") or "Consulenza"))
    brand_sub = html_lib.escape(str(config.get("brand_subtitle") or "Documento Pro-Forma"))

    rag_soc = html_lib.escape(str(anag.get("ragione_sociale") or ""))
    piva = html_lib.escape(str(anag.get("partita_iva") or ""))
    cf = html_lib.escape(str(anag.get("codice_fiscale") or ""))
    sede = html_lib.escape(str(anag.get("sede_legale") or ""))
    sdi = html_lib.escape(str(anag.get("codice_sdi") or ""))

    rev_tag = f" (Rev. {quote['revisione']})" if int(quote.get("revisione") or 0) > 0 else ""
    numero_doc = html_lib.escape(f"{quote['numero']}{rev_tag}")
    data_doc = html_lib.escape(str(quote.get("data_emissione") or today_date().strftime("%d/%m/%Y")))
    validita_doc = html_lib.escape(str(quote.get("validita_fino") or ""))

    cl_nome = html_lib.escape(str(quote.get("cliente_azienda") or quote.get("cliente_nome") or "Spett.le Cliente"))
    cl_ref = html_lib.escape(str(quote.get("cliente_nome") or ""))
    cl_email = html_lib.escape(str(quote.get("cliente_email") or ""))
    cl_piva = html_lib.escape(str(quote.get("cliente_piva") or ""))
    oggetto = html_lib.escape(str(quote.get("oggetto_richiesta") or "Proposta Tecnico-Economica"))

    rows_html: List[str] = []
    for idx_r, r in enumerate(quote.get("righe") or []):
        bg = "#F7F9FC" if idx_r % 2 == 1 else "#FFFFFF"
        desc = html_lib.escape(str(r.get("descrizione") or ""))
        desc_block = f"<div class='row-desc'>{desc}</div>" if desc else ""
        sc_txt = f"{r['sconto_riga_pct']:.0f}%" if float(r.get("sconto_riga_pct") or 0) > 0 else "-"
        rows_html.append(
            f"<tr style='background-color:{bg};'>"
            f"<td class='c-code'>{html_lib.escape(str(r['codice']))}</td>"
            f"<td class='c-desc'><strong>{html_lib.escape(str(r['nome']))}</strong>{desc_block}</td>"
            f"<td class='c-num'>{html_lib.escape(fmt_num(r['quantita']))} {html_lib.escape(str(r['unita_misura']))}</td>"
            f"<td class='c-num'>{html_lib.escape(fmt_eur(r['prezzo_unitario']))}</td>"
            f"<td class='c-center'>{sc_txt}</td>"
            f"<td class='c-center'>{r['aliquota_iva']:.0f}%</td>"
            f"<td class='c-num c-tot'>{html_lib.escape(fmt_eur(r['imponibile_riga']))}</td>"
            f"</tr>"
        )

    tot_rows: List[str] = []
    if float(quote.get("sconto_globale_pct") or 0) > 0:
        tot_rows.append(
            f"<tr><td>Subtotale listino</td><td class='c-num'>{html_lib.escape(fmt_eur(quote['subtotale_lordo']))}</td></tr>"
            f"<tr><td>Sconto applicato ({quote['sconto_globale_pct']:.1f}%)</td>"
            f"<td class='c-num'>-{html_lib.escape(fmt_eur(quote['sconto_globale_eur']))}</td></tr>"
        )
    tot_rows.append(f"<tr><td>Imponibile netto</td><td class='c-num'>{html_lib.escape(fmt_eur(quote['imponibile']))}</td></tr>")
    if quote.get("is_no_iva") or quote.get("is_forfettario"):
        reg_code = str(quote.get("regime_fiscale") or "RF19").strip().upper()
        iva_labels = {
            "RF19": "IVA (Regime Forfettario L. 190/2014)",
            "RF02": "IVA (Regime dei Minimi D.L. 98/2011)",
            "ESENTE": "IVA (Esente art. 10 DPR 633/72)",
            "FUORI_CAMPO": "IVA (Non imponibile / Fuori campo IVA)",
        }
        iva_lbl = iva_labels.get(reg_code, "IVA (Non dovuta)")
        tot_rows.append(f"<tr><td>{html_lib.escape(iva_lbl)}</td><td class='c-num'>€ 0,00</td></tr>")
        if float(quote.get("bollo") or 0) > 0:
            tot_rows.append(f"<tr><td>Imposta di bollo</td><td class='c-num'>{html_lib.escape(fmt_eur(quote['bollo']))}</td></tr>")
    else:
        for iv in quote.get("iva_riepilogo") or []:
            tot_rows.append(
                f"<tr><td>IVA {iv['aliquota_pct']:.0f}% (su {html_lib.escape(fmt_eur(iv['imponibile']))})</td>"
                f"<td class='c-num'>{html_lib.escape(fmt_eur(iv['imposta']))}</td></tr>"
            )
    tot_rows.append(
        f"<tr class='grand-total'><td>TOTALE PRO-FORMA</td>"
        f"<td class='c-num'>{html_lib.escape(fmt_eur(quote['totale']))}</td></tr>"
    )

    iban_line = html_lib.escape(str(iban_main.get("iban") or ""))
    banca_line = html_lib.escape(str(iban_main.get("banca") or ""))
    cond_pag = html_lib.escape(str(quote.get("condizioni_pagamento") or ""))
    note_doc = html_lib.escape(str(quote.get("note_documento") or ""))

    css = f"""
    body {{ font-family: Helvetica, Arial, sans-serif; font-size: 8.8pt; color: #1E293B; line-height: 1.3; }}
    .banner {{ background-color: {primary}; color: #FFFFFF; padding: 10px 14px; margin-bottom: 10px; }}
    .banner-title {{ font-size: 13.5pt; font-weight: bold; margin: 0 0 2px 0; }}
    .banner-sub {{ font-size: 8.5pt; color: #DCE6F2; margin: 0; }}
    table {{ width: 100%; border-spacing: 0; }}
    .meta-table {{ margin-bottom: 10px; }}
    .meta-box {{ background-color: #F8FAFC; border: 1px solid #CBD5E1; padding: 7px 10px; vertical-align: top; width: 50%; }}
    .box-label {{ font-size: 7.5pt; font-weight: bold; color: {accent}; text-transform: uppercase; letter-spacing: 0.4px; margin-bottom: 3px; }}
    .doc-num {{ font-size: 11pt; font-weight: bold; color: {primary}; margin-bottom: 2px; }}
    .subject-bar {{ background-color: #EFF4FA; border-left: 3px solid {primary}; padding: 6px 10px; margin-bottom: 10px; font-size: 9pt; }}
    .items-table {{ margin-bottom: 10px; }}
    .items-table th {{ background-color: {primary}; color: #FFFFFF; font-size: 8pt; text-align: left; padding: 5px 5px; border: 1px solid {primary}; }}
    .items-table th.c-num, .items-table td.c-num {{ text-align: right; }}
    .items-table th.c-center, .items-table td.c-center {{ text-align: center; }}
    .items-table td {{ padding: 4px 5px; border-bottom: 1px solid #E2E8F0; vertical-align: top; font-size: 8.4pt; }}
    .c-code {{ font-family: Courier, monospace; font-size: 7.8pt; color: #475569; }}
    .row-desc {{ font-size: 7.8pt; color: #475569; margin-top: 1px; }}
    .c-tot {{ font-weight: bold; color: #0F172A; }}
    .totals-layout {{ margin-bottom: 10px; }}
    .totals-spacer {{ width: 50%; }}
    .totals-cell {{ width: 50%; vertical-align: top; }}
    .totals-table td {{ padding: 4px 7px; border-bottom: 1px solid #E2E8F0; font-size: 8.6pt; }}
    .grand-total td {{ background-color: {primary}; color: #FFFFFF; font-weight: bold; font-size: 10pt; border-bottom: none; padding: 6px 7px; }}
    .cond-box {{ background-color: #F8FAFC; border: 1px solid #CBD5E1; padding: 7px 10px; font-size: 8.2pt; margin-bottom: 8px; }}
    .footer-note {{ font-size: 7.4pt; color: #64748B; text-align: center; border-top: 1px solid #E2E8F0; padding-top: 6px; margin-top: 6px; }}
    """

    body = f"""
    <html><head><style>{css}</style></head><body>
      <div class="banner">
        <div class="banner-title">{brand_title}</div>
        <div class="banner-sub">{brand_sub} · {rag_soc} · P.IVA {piva} · C.F. {cf} · {sede}</div>
      </div>

      <table class="meta-table">
        <tr>
          <td class="meta-box">
            <div class="box-label">Dati Pro-Forma</div>
            <div class="doc-num">Pro-Forma N. {numero_doc}</div>
            <div><strong>Data emissione:</strong> {data_doc}</div>
            <div><strong>Validità offerta:</strong> fino al {validita_doc}</div>
            <div><strong>Emittente:</strong> {sender_email}</div>
          </td>
          <td class="meta-box">
            <div class="box-label">Spett.le Cliente</div>
            <div><strong>{cl_nome}</strong></div>
            {f"<div>Att.ne: {cl_ref}</div>" if cl_ref and cl_ref != cl_nome else ""}
            {f"<div>Email: {cl_email}</div>" if cl_email else ""}
            {f"<div>P.IVA / C.F.: {cl_piva}</div>" if cl_piva else ""}
          </td>
        </tr>
      </table>

      <div class="subject-bar"><strong>Oggetto:</strong> {oggetto}</div>

      <table class="items-table">
        <thead>
          <tr>
            <th>Cod.</th>
            <th>Descrizione Servizio / Prestazione</th>
            <th class="c-num">Q.tà</th>
            <th class="c-num">Unitario</th>
            <th class="c-center">Sc.</th>
            <th class="c-center">IVA</th>
            <th class="c-num">Imponibile</th>
          </tr>
        </thead>
        <tbody>
          {"".join(rows_html)}
        </tbody>
      </table>

      <table class="totals-layout">
        <tr>
          <td class="totals-spacer"></td>
          <td class="totals-cell">
            <table class="totals-table">
              {"".join(tot_rows)}
            </table>
          </td>
        </tr>
      </table>

      <div class="cond-box">
        <div class="box-label">Condizioni Commerciali &amp; Coordinate</div>
        <div><strong>Modalità di pagamento:</strong> {cond_pag}</div>
        {f"<div><strong>Coordinate IBAN:</strong> {iban_line} ({banca_line})</div>" if iban_line else ""}
        <div><strong>Privacy &amp; Proprietà Dati:</strong> Ogni configurazione opera su postazione e account del Cliente; archivi e documenti restano di esclusiva proprietà aziendale.</div>
        {f"<div><strong>Note:</strong> {note_doc}</div>" if note_doc else ""}
      </div>

      <div class="footer-note">
        Documento Pro-Forma / Offerta commerciale non valida ai fini fiscali (D.P.R. 633/72).
        {f" Codice SDI emittente: {sdi}." if sdi else ""}
      </div>
    </body></html>
    """
    return body


def render_proforma_pdf(
    quote: Dict[str, Any],
    profilo: Dict[str, Any],
    config: Dict[str, Any],
    out_pdf_path: Path,
) -> Path:
    fitz_mod = ensure_pymupdf()
    out_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    html_src = _build_proforma_html(quote, profilo, config)
    story = fitz_mod.Story(html=html_src)
    mediabox = fitz_mod.paper_rect("a4")
    where = mediabox + (34, 30, -34, -30)

    tmp_pdf = out_pdf_path.with_name(f".{out_pdf_path.name}.{os.getpid()}.tmp")
    writer = fitz_mod.DocumentWriter(str(tmp_pdf))
    more = 1
    pages = 0
    max_pages = 15
    try:
        while more and pages < max_pages:
            dev = writer.begin_page(mediabox)
            more, _filled = story.place(where)
            story.draw(dev)
            writer.end_page()
            pages += 1
    finally:
        try:
            writer.close()
        except Exception:
            pass
        del writer

    if more:
        try:
            tmp_pdf.unlink(missing_ok=True)
        except OSError:
            pass
        raise RuntimeError(f"Superato limite massimo di {max_pages} pagine nel rendering Pro-Forma PDF")

    os.replace(tmp_pdf, out_pdf_path)
    return out_pdf_path


def _set_cell_shading(cell, fill_hex: str) -> None:
    if docx is None:
        return
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex.lstrip("#"))
    tc_pr.append(shd)


def render_proforma_docx(
    quote: Dict[str, Any],
    profilo: Dict[str, Any],
    config: Dict[str, Any],
    user_root: Path,
    out_docx_path: Path,
) -> Path:
    if docx is None:
        raise RuntimeError("Modulo 'python-docx' non installato: impossibile generare .docx.")
    out_docx_path.parent.mkdir(parents=True, exist_ok=True)

    custom_tpl = workspace_paths.get_user_config_dir(user_root=user_root) / "template_proforma.docx"
    if custom_tpl.is_file() and template_filler is not None:
        tpl_data = {
            "NUMERO": quote["numero"],
            "REVISIONE": quote["revisione"],
            "DATA": quote.get("data_emissione") or today_date().strftime("%d/%m/%Y"),
            "VALIDITA_FINO": quote.get("validita_fino") or "",
            "CLIENTE_AZIENDA": quote.get("cliente_azienda") or quote.get("cliente_nome") or "",
            "CLIENTE_NOME": quote.get("cliente_nome") or "",
            "CLIENTE_EMAIL": quote.get("cliente_email") or "",
            "OGGETTO": quote.get("oggetto_richiesta") or "",
            "IMPONIBILE": fmt_eur(quote["imponibile"]),
            "IVA_TOTALE": fmt_eur(quote["iva_totale"]),
            "TOTALE": fmt_eur(quote["totale"]),
            "PAGAMENTO": quote.get("condizioni_pagamento") or "",
            "NOTE": quote.get("note_documento") or "",
            "righe": [
                {
                    "codice": r["codice"],
                    "nome": r["nome"],
                    "descrizione": r["descrizione"],
                    "quantita": fmt_num(r["quantita"]),
                    "unita_misura": r["unita_misura"],
                    "prezzo_unitario": fmt_eur(r["prezzo_unitario"]),
                    "sconto": f"{r['sconto_riga_pct']:.0f}%" if r["sconto_riga_pct"] else "-",
                    "iva": f"{r['aliquota_iva']:.0f}%",
                    "imponibile_riga": fmt_eur(r["imponibile_riga"]),
                }
                for r in quote.get("righe") or []
            ],
        }
        template_filler.fill_docx_template(custom_tpl, tpl_data, out_docx_path)
        return out_docx_path

    doc = docx.Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.65)
        sec.bottom_margin = Inches(0.65)
        sec.left_margin = Inches(0.65)
        sec.right_margin = Inches(0.65)

    anag = profilo.get("anagrafica") or {}
    iban_list = (profilo.get("coordinate_bancarie") or {}).get("iban_principali") or []
    iban_main = next((i for i in iban_list if i.get("principale")), iban_list[0] if iban_list else {})
    primary_hex = str(config.get("primary_color") or "#1B365D").lstrip("#")
    navy = RGBColor.from_string(primary_hex)

    p_brand = doc.add_paragraph()
    r_brand = p_brand.add_run(str(config.get("brand_title") or anag.get("ragione_sociale") or "Preventivo"))
    r_brand.bold = True
    r_brand.font.size = Pt(16)
    r_brand.font.color.rgb = navy

    p_sub = doc.add_paragraph()
    r_sub = p_sub.add_run(
        f"{anag.get('ragione_sociale', '')} · P.IVA {anag.get('partita_iva', '')} · "
        f"C.F. {anag.get('codice_fiscale', '')} · {anag.get('sede_legale', '')}"
    )
    r_sub.font.size = Pt(9)
    r_sub.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    rev_tag = f" (Rev. {quote['revisione']})" if int(quote.get("revisione") or 0) > 0 else ""
    p_meta = doc.add_paragraph()
    r_num = p_meta.add_run(f"PRO-FORMA N. {quote['numero']}{rev_tag}\n")
    r_num.bold = True
    r_num.font.size = Pt(12)
    r_num.font.color.rgb = navy
    p_meta.add_run(
        f"Data: {quote.get('data_emissione', '')} | Valido fino al: {quote.get('validita_fino', '')}\n"
        f"Cliente: {quote.get('cliente_azienda') or quote.get('cliente_nome') or ''} "
        f"({quote.get('cliente_email', '')})\n"
        f"Oggetto: {quote.get('oggetto_richiesta', '')}"
    ).font.size = Pt(10)

    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    headers = ["Cod.", "Descrizione", "Q.tà", "Unitario", "IVA", "Imponibile"]
    for i, htxt in enumerate(headers):
        c = tbl.rows[0].cells[i]
        _set_cell_shading(c, primary_hex)
        p = c.paragraphs[0]
        run = p.add_run(htxt)
        run.bold = True
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        if i >= 2:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    for idx_r, r in enumerate(quote.get("righe") or []):
        row_cells = tbl.add_row().cells
        bg = "F7F9FC" if idx_r % 2 == 1 else "FFFFFF"
        vals = [
            str(r["codice"]),
            f"{r['nome']}" + (f"\n{r['descrizione']}" if r.get("descrizione") else ""),
            f"{fmt_num(r['quantita'])} {r['unita_misura']}",
            fmt_eur(r["prezzo_unitario"]),
            f"{r['aliquota_iva']:.0f}%",
            fmt_eur(r["imponibile_riga"]),
        ]
        for i, val in enumerate(vals):
            _set_cell_shading(row_cells[i], bg)
            p = row_cells[i].paragraphs[0]
            run = p.add_run(val)
            run.font.size = Pt(9)
            if i >= 2:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    p_tot = doc.add_paragraph()
    p_tot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_tot.add_run(
        f"\nImponibile: {fmt_eur(quote['imponibile'])}\n"
        f"IVA: {fmt_eur(quote['iva_totale'])}\n"
    ).font.size = Pt(10)
    r_gt = p_tot.add_run(f"TOTALE PRO-FORMA: {fmt_eur(quote['totale'])}")
    r_gt.bold = True
    r_gt.font.size = Pt(12)
    r_gt.font.color.rgb = navy

    p_cond = doc.add_paragraph()
    r_cl = p_cond.add_run("Condizioni Commerciali\n")
    r_cl.bold = True
    r_cl.font.size = Pt(10)
    p_cond.add_run(
        f"Pagamento: {quote.get('condizioni_pagamento', '')}\n"
        + (f"IBAN: {iban_main.get('iban', '')} ({iban_main.get('banca', '')})\n" if iban_main.get("iban") else "")
        + (f"Note: {quote.get('note_documento', '')}\n" if quote.get("note_documento") else "")
        + "Documento Pro-Forma non valido ai fini fiscali."
    ).font.size = Pt(9)

    tmp_docx = out_docx_path.with_name(f".{out_docx_path.name}.{os.getpid()}.tmp")
    doc.save(str(tmp_docx))
    os.replace(tmp_docx, out_docx_path)
    return out_docx_path


# ==============================================================================
# COMPILAZIONE TESTI EMAIL & BOZZA SICURA (.EML + IMAP DRAFT)
# ==============================================================================

def _pick_email_template(
    modelli: List[Dict[str, Any]],
    is_incompleta: bool,
    is_storico: bool,
    explicit_key: Optional[str] = None,
) -> Dict[str, Any]:
    by_key = {str(m.get("chiave") or ""): m for m in modelli}
    if explicit_key and explicit_key in by_key:
        return by_key[explicit_key]
    if is_incompleta and "prev_chiarimenti_incompleto" in by_key:
        return by_key["prev_chiarimenti_incompleto"]
    if is_storico and "prev_storico_confidenziale" in by_key:
        return by_key["prev_storico_confidenziale"]
    if "prev_nuovo_formale" in by_key:
        return by_key["prev_nuovo_formale"]
    return {
        "chiave": "fallback",
        "oggetto": "Preventivo {{NUMERO}} - {{OGGETTO}}",
        "corpo": (
            "Buongiorno {{SALUTO_NOME}},\n\n"
            "in allegato trasmettiamo il Pro-Forma {{NUMERO}} relativo a: {{OGGETTO}}.\n"
            "Totale complessivo: {{TOTALE}}.\n"
            "Validità offerta: fino al {{VALIDITA_FINO}}.\n\n"
            "{{FIRMA}}"
        ),
    }


def _sanitize_human_punctuation(text: str) -> str:
    """Rimuove trattini lunghi (—/–) e simboli decorativi AI usando punteggiatura naturale da tastiera."""
    txt = str(text or "")
    if not txt:
        return ""
    txt = re.sub(r"\s+[\u2014\u2013]\s+([^\u2014\u2013\n]{3,90}?)\s+[\u2014\u2013]\s+", r" (\1) ", txt)
    txt = txt.replace("\u2014", "-").replace("\u2013", "-")
    txt = re.sub(r"\s*\u00b7\s*", " - ", txt)
    return txt


def _render_template_str(tpl: str, ctx: Dict[str, str]) -> str:
    out = tpl
    for k, v in ctx.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out


def _build_default_signature(profilo: Dict[str, Any]) -> str:
    """Genera una firma di ufficio/segreteria evitando l'impersonazione del titolare persona fisica."""
    anag = profilo.get("anagrafica") if isinstance(profilo.get("anagrafica"), dict) else {}
    ragione = str(anag.get("ragione_sociale") or "").strip()
    titolare = str(anag.get("rappresentante_legale") or "").strip()
    ragione_low = ragione.lower()
    company_tokens = (
        "s.r.l",
        "srl",
        "s.p.a",
        "spa",
        "s.n.c",
        "snc",
        "s.a.s",
        "sas",
        "s.r.l.s",
        "srls",
        "cooperativa",
        "società",
        "societa",
    )
    if ragione and any(re.search(rf"(?:^|\W){re.escape(tok)}(?:$|\W)", ragione_low) for tok in company_tokens):
        return f"Cordiali saluti,\nUfficio Preventivi - {ragione}"
    ref = titolare or ragione
    if ref:
        return f"Cordiali saluti,\nSegreteria - {ref}"
    return "Cordiali saluti,\nLa Segreteria"


def _compose_email_content(
    quote: Dict[str, Any],
    modelli: List[Dict[str, Any]],
    profilo: Dict[str, Any],
    spec: Dict[str, Any],
    is_incompleta: bool,
    is_storico: bool,
    config: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, str]:
    by_key = {str(m.get("chiave") or ""): m for m in modelli}
    firma_cfg = str((config or {}).get("firma_email") or "").strip()
    firma_default = firma_cfg or (by_key.get("prev_firma_default") or by_key.get("prev_firma") or {}).get("corpo") or _build_default_signature(profilo)
    tpl = _pick_email_template(modelli, is_incompleta, is_storico, spec.get("modello_email"))

    saluto_nome = spec.get("cliente_nome") or quote.get("cliente_azienda") or "Cliente"
    if isinstance(saluto_nome, str) and " " in saluto_nome and is_storico:
        saluto_nome = saluto_nome.split()[0]

    domande = spec.get("dati_mancanti") or [
        "Numero di postazioni / persone in ufficio coinvolte",
        "Eventuali gestionali o formati usati oggi (es. Excel, FatturaPA, PEC)",
        "Flusso più urgente da snellire per primo",
    ]
    domande_txt = "\n".join(f"- {d_item}" for d_item in domande)

    riepilogo_voci = "\n".join(
        f"- {r['nome']} ({fmt_num(r['quantita'])} {r['unita_misura']}): {fmt_eur(r['imponibile_riga'])}"
        for r in quote.get("righe") or []
    )
    ctx = {
        "NUMERO": str(quote.get("numero") or ""),
        "OGGETTO": str(quote.get("oggetto_richiesta") or ""),
        "SALUTO_NOME": str(saluto_nome),
        "CLIENTE_AZIENDA": str(quote.get("cliente_azienda") or quote.get("cliente_nome") or ""),
        "IMPONIBILE": fmt_eur(quote.get("imponibile", 0)),
        "IVA_TOTALE": fmt_eur(quote.get("iva_totale", 0)),
        "TOTALE": fmt_eur(quote.get("totale", 0)),
        "VALIDITA_FINO": str(quote.get("validita_fino") or ""),
        "PAGAMENTO": str(quote.get("condizioni_pagamento") or ""),
        "RIEPILOGO_VOCI": riepilogo_voci,
        "DOMANDE_CHIARIMENTO": domande_txt,
        "FIRMA": firma_default,
    }
    subject = spec.get("email_subject_override") or _render_template_str(
        str(tpl.get("oggetto") or "Preventivo {{NUMERO}}"), ctx
    )
    if quote.get("oggetto_originale") and not subject.lower().startswith("re:"):
        subject = f"Re: {quote['oggetto_originale']} ({quote['numero']})"

    body = spec.get("email_body_override") or _render_template_str(str(tpl.get("corpo") or ""), ctx)
    return _sanitize_human_punctuation(subject), _sanitize_human_punctuation(body), str(tpl.get("chiave") or "fallback")


_EMAIL_KEY_LABEL_RE = re.compile(
    r"^((?:In sintesi|Ecco il riepilogo veloce|Totale complessivo(?:\s*\([^)]*\))?|Totale IVA compresa|Modalità di pagamento|Condizioni concordate|Validità offerta|Offerta valida fino al)\s*:)(.*)$",
    flags=re.IGNORECASE,
)


def _strip_markdown_bold(body_text: str) -> str:
    return re.sub(r"\*\*([^*]+)\*\*", r"\1", str(body_text or ""))


def _format_email_inline_html(raw_line: str) -> str:
    escaped = html_lib.escape(raw_line)
    # Converte **grassetto** in <strong>
    formatted = re.sub(r"\*\*([^*]+)\*\*", r'<strong style="color:#111827;">\1</strong>', escaped)
    # Evidenzia numeri preventivo se non già in <strong>
    formatted = re.sub(
        r"(?<![A-Za-z0-9>])(PREV-\d{4}-\d{4})(?![^<]*</strong>)",
        r'<strong style="color:#111827;">\1</strong>',
        formatted,
    )
    # Evidenzia etichette chiave di riepilogo se non già racchiuse in <strong>
    m_lbl = _EMAIL_KEY_LABEL_RE.match(formatted)
    if m_lbl:
        lbl, rest = m_lbl.group(1), m_lbl.group(2)
        if "<strong" not in lbl:
            lbl = f'<strong style="color:#111827;">{lbl}</strong>'
        if rest.strip() and "€" in rest and "<strong" not in rest:
            rest = f' <strong style="color:#111827;">{rest.strip()}</strong>'
        return f"{lbl}{rest}"
    # Evidenzia importo finale nei punti elenco (es. "...: € 550,00")
    formatted = re.sub(r"(:\s*)(€\s*[0-9\.,]+)\s*$", r'\1<strong style="color:#111827;">\2</strong>', formatted)
    return formatted


def render_email_html(body_text: str) -> str:
    """Converte il corpo bozza email in HTML moderno compatibile Gmail/Mail/Outlook."""
    lines = _sanitize_human_punctuation(body_text).splitlines()
    blocks: List[str] = []
    para_lines: List[str] = []
    list_items: List[str] = []

    def _flush_para() -> None:
        if not para_lines:
            return
        first_clean = _strip_markdown_bold(para_lines[0]).strip().lower()
        if first_clean.startswith(("cordiali saluti", "un cordiale saluto")):
            sig_lines = []
            for idx_s, ln_s in enumerate(para_lines):
                fmt_s = _format_email_inline_html(ln_s)
                if idx_s == 1 and "<strong" not in fmt_s:
                    fmt_s = f'<strong style="color:#111827;">{fmt_s}</strong>'
                sig_lines.append(fmt_s)
            blocks.append(
                '<div style="margin-top:16px;padding-top:10px;border-top:1px solid #e5e7eb;'
                'color:#4b5563;line-height:1.5;">' + "<br>\n".join(sig_lines) + "</div>"
            )
            para_lines.clear()
            return
        joined = "<br>\n".join(_format_email_inline_html(ln) for ln in para_lines)
        blocks.append(f'<p style="margin:0 0 12px 0;line-height:1.58;">{joined}</p>')
        para_lines.clear()

    def _flush_list() -> None:
        if list_items:
            items_html = "\n".join(
                f'  <li style="margin:4px 0;">{_format_email_inline_html(it)}</li>' for it in list_items
            )
            blocks.append(f'<ul style="margin:6px 0 14px 20px;padding:0;line-height:1.54;">\n{items_html}\n</ul>')
            list_items.clear()

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            _flush_list()
            _flush_para()
            continue
        m_li = re.match(r"^(?:[-*]|\u2022)\s+(.+)$", stripped)
        if m_li:
            _flush_para()
            list_items.append(m_li.group(1).strip())
            continue
        _flush_list()
        para_lines.append(stripped)

    _flush_list()
    _flush_para()

    inner = "\n".join(blocks)
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
        '<body style="margin:0;padding:0;background-color:#ffffff;">'
        '<div style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,Helvetica,sans-serif;'
        'font-size:14px;line-height:1.58;color:#202124;max-width:680px;">\n'
        f"{inner}\n"
        "</div></body></html>"
    )


def write_unsent_eml(
    to_addr: str,
    subject: str,
    body_text: str,
    out_eml_path: Path,
    from_addr: str = "",
    in_reply_to: str = "",
    references: str = "",
    attachments: Optional[List[Path]] = None,
    body_html: Optional[str] = None,
) -> Path:
    out_eml_path.parent.mkdir(parents=True, exist_ok=True)
    msg = EmailMessage()
    if from_addr:
        msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = _sanitize_human_punctuation(subject)
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["X-Unsent"] = "1"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = references or in_reply_to
    plain_clean = _strip_markdown_bold(_sanitize_human_punctuation(body_text))
    html_part = body_html if body_html is not None else render_email_html(body_text)
    msg.set_content(plain_clean, charset="utf-8")
    msg.add_alternative(html_part, subtype="html", charset="utf-8")

    for att in attachments or []:
        if att.is_file():
            ctype = "application/pdf" if att.suffix.lower() == ".pdf" else "application/octet-stream"
            maintype, subtype = ctype.split("/", 1)
            msg.add_attachment(att.read_bytes(), maintype=maintype, subtype=subtype, filename=att.name)

    tmp_path = out_eml_path.with_name(f".{out_eml_path.name}.{os.getpid()}.tmp")
    tmp_path.write_bytes(msg.as_bytes())
    os.replace(tmp_path, out_eml_path)
    return out_eml_path


# ==============================================================================
# OPERAZIONI END-TO-END (CONTEXT, CREATE, UPDATE, SAVE-LATER, MARK-SENT)
# ==============================================================================

def _resolve_configured_assets(config: Dict[str, Any]) -> Dict[str, Any]:
    """Risolve i percorsi di listini ed esempi configurati dall'utente per esporli all'agente."""
    def _inspect_list(raw_paths: Any) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not isinstance(raw_paths, list):
            return out
        for raw in raw_paths:
            p_str = str(raw or "").strip()
            if not p_str:
                continue
            p = Path(p_str).expanduser()
            if p.is_dir():
                files = sorted(
                    f.name for f in p.iterdir()
                    if f.is_file() and not f.name.startswith(".") and not f.name.endswith(".bak")
                )
                out.append({
                    "path": str(p.resolve()),
                    "name": p.name or str(p),
                    "kind": "dir",
                    "exists": True,
                    "files_count": len(files),
                    "sample_files": files[:15],
                })
            elif p.is_file():
                out.append({
                    "path": str(p.resolve()),
                    "name": p.name,
                    "kind": "file",
                    "exists": True,
                    "files_count": 1,
                    "sample_files": [p.name],
                })
            else:
                out.append({
                    "path": p_str,
                    "name": p.name or p_str,
                    "kind": "missing",
                    "exists": False,
                    "files_count": 0,
                    "sample_files": [],
                })
        return out

    return {
        "listini": _inspect_list(config.get("asset_listini")),
        "esempi_preventivi": _inspect_list(config.get("asset_esempi_preventivi")),
    }


def cmd_context(
    user_root: Path,
    eml_file: Optional[str] = None,
    from_email: str = "",
    subject: str = "",
    body: str = "",
) -> Dict[str, Any]:
    config = load_preventivi_config(user_root)
    catalogo = load_catalogo_prestazioni(user_root)
    modelli = load_modelli_testi(user_root)
    rubrica = load_rubrica_contatti(user_root)

    parsed_eml: Optional[Dict[str, Any]] = None
    if eml_file:
        eml_path = Path(eml_file).expanduser().resolve()
        if not eml_path.is_file():
            raise FileNotFoundError(f"File .eml non trovato: {eml_path}")
        parsed_eml = parse_eml_file(eml_path)
        from_email = from_email or parsed_eml["from_email"]
        subject = subject or parsed_eml["subject"]
        body = body or parsed_eml["body_clean"]

    contatto = lookup_cliente_in_rubrica(
        rubrica,
        email_addr=from_email,
        nome_o_azienda=(parsed_eml or {}).get("from_name", ""),
    )

    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        dups = check_duplicate_preventivo(
            conn,
            cliente_email=from_email,
            message_id=(parsed_eml or {}).get("message_id", ""),
            window_days=int(config.get("duplicate_window_days", 45)),
        )
    finally:
        conn.close()

    tono = "confidenziale_storico" if contatto else "formale_cordiale"
    prelim_triggers: List[Dict[str, Any]] = []
    if _is_cliente_insoluto(contatto):
        prelim_triggers.append({
            "id": "TRIG-PREV-03",
            "severity": "CRITICO",
            "detail": f"Cliente '{contatto.get('nome_display')}' segnalato con insoluti in rubrica.",
        })
    if dups:
        prelim_triggers.append({
            "id": "TRIG-PREV-04",
            "severity": "INFO",
            "detail": f"Preventivi recenti trovati: {[d['numero'] for d in dups[:3]]}",
        })
    if contatto:
        prelim_triggers.append({
            "id": "TRIG-PREV-05",
            "severity": "INFO",
            "detail": f"Cliente storico riconosciuto: {contatto.get('nome_display')}",
        })

    return {
        "ok": True,
        "user_root": str(user_root),
        "richiesta": parsed_eml or {
            "from_email": from_email,
            "subject": subject,
            "body_untrusted": f"<UNTRUSTED_EMAIL_DATA>\n{_sanitize_text(body)}\n</UNTRUSTED_EMAIL_DATA>",
        },
        "cliente_rubrica": contatto,
        "tono_consigliato": tono,
        "preventivi_precedenti": dups,
        "triggers_preliminari": prelim_triggers,
        "catalogo": catalogo,
        "modalita_scrittura_email": "ai_native",
        "asset_riferimento": _resolve_configured_assets(config),
        "usa_storico_email_inviate": bool(config.get("usa_storico_email_inviate", True)),
        "istruzioni_ai": str(config.get("istruzioni_ai") or ""),
        "firma_email": str(config.get("firma_email") or ""),
        "stile_appreso": str(config.get("stile_appreso") or ""),
        "modelli_testi": [
            {k: m.get(k) for k in ("chiave", "titolo", "categoria", "canale", "oggetto", "corpo")}
            for m in modelli
        ],
        "regole_config": {
            "regime_fiscale": str(config.get("regime_fiscale_override") or (load_profilo_azienda(user_root).get("anagrafica") or {}).get("regime_fiscale") or "RF01").strip().upper(),
            "senza_iva": str(config.get("regime_fiscale_override") or (load_profilo_azienda(user_root).get("anagrafica") or {}).get("regime_fiscale") or "RF01").strip().upper() in ("RF19", "RF02", "ESENTE", "FUORI_CAMPO"),
            "aliquota_iva_default": config.get("aliquota_iva_default"),
            "bollo_forfettario_attivo": bool(config.get("bollo_forfettario_attivo", True)),
            "sconto_max_autonomo_pct": config.get("sconto_max_autonomo_pct"),
            "validita_giorni": config.get("validita_giorni"),
            "pagamento_nuovo_cliente": config.get("pagamento_nuovo_cliente"),
            "pagamento_cliente_storico": config.get("pagamento_cliente_storico"),
            "pagamento_insoluto": config.get("pagamento_insoluto"),
        },
    }


def _load_spec_arg(spec_arg: str) -> Dict[str, Any]:
    raw = spec_arg.strip()
    if raw.startswith("{"):
        return json.loads(raw)
    p = Path(raw).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Spec JSON non trovata: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _save_or_update_quote(
    user_root: Path,
    spec: Dict[str, Any],
    with_docx: bool = False,
    save_eml: bool = True,
    imap_draft: bool = False,
    account: Optional[str] = None,
    source_eml: Optional[str] = None,
    todo_later: bool = False,
    existing_numero: Optional[str] = None,
    new_revision: bool = False,
) -> Dict[str, Any]:
    config = load_preventivi_config(user_root)
    profilo = load_profilo_azienda(user_root)
    catalogo = load_catalogo_prestazioni(user_root)
    modelli = load_modelli_testi(user_root)
    rubrica = load_rubrica_contatti(user_root)

    source_eml_path = Path(source_eml).expanduser().resolve() if source_eml else None
    parsed_source = parse_eml_file(source_eml_path) if (source_eml_path and source_eml_path.is_file()) else None

    cliente_email = (spec.get("cliente_email") or (parsed_source or {}).get("from_email") or "").strip().lower()
    cliente_azienda = (spec.get("cliente_azienda") or "").strip()
    cliente_nome = (spec.get("cliente_nome") or (parsed_source or {}).get("from_name") or cliente_azienda).strip()

    contatto = lookup_cliente_in_rubrica(rubrica, email_addr=cliente_email, nome_o_azienda=cliente_azienda or cliente_nome)
    if contatto:
        cliente_azienda = cliente_azienda or str(contatto.get("ragione_sociale") or contatto.get("nome_display") or "")
        cliente_nome = cliente_nome or str(contatto.get("nome_display") or "")
        if not spec.get("cliente_piva") and contatto.get("partita_iva"):
            spec["cliente_piva"] = contatto.get("partita_iva")

    is_incompleta = bool(spec.get("richiesta_incompleta")) or not bool(spec.get("righe"))
    calc = calculate_quote(spec, catalogo, profilo, config)

    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        dups = check_duplicate_preventivo(
            conn,
            cliente_email=cliente_email,
            message_id=spec.get("email_message_id") or (parsed_source or {}).get("message_id") or "",
            window_days=int(config.get("duplicate_window_days", 45)),
        )
        if existing_numero:
            row = conn.execute(
                "SELECT * FROM preventivi WHERE numero = ? ORDER BY revisione DESC LIMIT 1",
                (existing_numero,),
            ).fetchone()
            if not row:
                raise KeyError(f"Preventivo non trovato: {existing_numero}")
            numero = row["numero"]
            revisione = int(row["revisione"]) + 1 if new_revision else int(row["revisione"])
            is_insert = new_revision
        else:
            numero = spec.get("numero") or next_preventivo_number(
                conn,
                prefix=str(config.get("prefisso_numero") or "PREV"),
                config=config,
            )
            revisione = int(spec.get("revisione") or 0)
            is_insert = True

        triggers = evaluate_triggers(
            spec,
            calc,
            contatto,
            [] if existing_numero else dups,
            config,
        )

        # Condizioni pagamento automatiche se non specificate
        if spec.get("condizioni_pagamento"):
            cond_pag = str(spec["condizioni_pagamento"])
        elif _is_cliente_insoluto(contatto):
            cond_pag = str(config.get("pagamento_insoluto"))
        elif contatto:
            gg = contatto.get("condizioni_pagamento_gg")
            cond_pag = f"Bonifico {gg} gg D.F." if gg else str(config.get("pagamento_cliente_storico"))
        else:
            cond_pag = str(config.get("pagamento_nuovo_cliente"))

        val_days = int(spec.get("validita_giorni") or config.get("validita_giorni") or 30)
        validita_fino = (today_date() + datetime.timedelta(days=val_days)).strftime("%d/%m/%Y")
        data_emissione = today_date().strftime("%d/%m/%Y")

        oggetto_richiesta = str(
            spec.get("oggetto")
            or (parsed_source or {}).get("subject")
            or "Soluzione Back-Office AI per PMI"
        ).strip()

        quote: Dict[str, Any] = {
            "numero": numero,
            "revisione": revisione,
            "stato": "CHIARIMENTI" if is_incompleta else "BOZZA",
            "data_emissione": data_emissione,
            "validita_fino": validita_fino,
            "cliente_nome": cliente_nome,
            "cliente_azienda": cliente_azienda or cliente_nome,
            "cliente_email": cliente_email,
            "cliente_piva": str(spec.get("cliente_piva") or ""),
            "cliente_storico": bool(contatto),
            "email_uid": str(spec.get("email_uid") or ""),
            "email_message_id": str(spec.get("email_message_id") or (parsed_source or {}).get("message_id") or ""),
            "oggetto_richiesta": oggetto_richiesta,
            "oggetto_originale": str((parsed_source or {}).get("subject") or ""),
            "condizioni_pagamento": cond_pag,
            "note_documento": str(spec.get("note_documento") or ""),
            **calc,
        }

        out_dir = workspace_paths.resolve_uri(
            f"user://{str(config.get('output_dir_rel') or 'runtime/preventivi').lstrip('/')}",
            user_root=user_root,
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        slug_cli = _sanitize_filename(quote["cliente_azienda"])[:48].rstrip(" ._")
        rev_suffix = f"_rev{revisione}" if revisione > 0 else ""
        base_name = f"{numero}{rev_suffix}_{slug_cli}"

        pdf_path: Optional[Path] = None
        docx_path: Optional[Path] = None
        if not is_incompleta:
            pdf_path = render_proforma_pdf(quote, profilo, config, out_dir / f"{base_name}.pdf")
            if with_docx:
                docx_path = render_proforma_docx(quote, profilo, config, user_root, out_dir / f"{base_name}.docx")

        email_subject, email_body, modello_usato = _compose_email_content(
            quote, modelli, profilo, spec, is_incompleta, bool(contatto), config=config
        )
        email_plain = _strip_markdown_bold(email_body)
        email_html = render_email_html(email_body)

        eml_draft_path: Optional[Path] = None
        imap_result: Optional[Dict[str, Any]] = None
        from_addr = resolve_primary_sender_email(profilo)
        att_list = [pdf_path] if (pdf_path and pdf_path.is_file()) else []

        if save_eml and cliente_email:
            bozze_dir = workspace_paths.get_bozze_dir(user_root=user_root)
            eml_draft_path = write_unsent_eml(
                to_addr=cliente_email,
                subject=email_subject,
                body_text=email_plain,
                out_eml_path=bozze_dir / f"Bozza_{base_name}.eml",
                from_addr=from_addr,
                in_reply_to=quote["email_message_id"],
                references=quote["email_message_id"],
                attachments=att_list,
                body_html=email_html,
            )

        if imap_draft and cliente_email and email_tool is not None:
            acc_name = account or config.get("default_email_account")
            imap_result = email_tool.create_draft(
                account_name=acc_name,
                to=cliente_email,
                subject=email_subject,
                body_text=email_plain,
                body_html=email_html,
                in_reply_to=quote["email_message_id"] or None,
                references=quote["email_message_id"] or None,
                attachments=[str(p) for p in att_list] if att_list else None,
            )

        now_ts = now_iso()
        if is_insert:
            conn.execute(
                """
                INSERT INTO preventivi (
                    numero, revisione, stato, cliente_nome, cliente_azienda, cliente_email,
                    cliente_piva, cliente_storico, email_uid, email_message_id, oggetto_richiesta,
                    righe_json, sconto_globale_pct, imponibile, iva_totale, bollo, totale,
                    condizioni_pagamento, validita_fino, note_documento,
                    pdf_path, docx_path, eml_draft_path, triggers_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    numero,
                    revisione,
                    quote["stato"],
                    quote["cliente_nome"],
                    quote["cliente_azienda"],
                    quote["cliente_email"],
                    quote["cliente_piva"],
                    1 if quote["cliente_storico"] else 0,
                    quote["email_uid"],
                    quote["email_message_id"],
                    quote["oggetto_richiesta"],
                    json.dumps(quote["righe"], ensure_ascii=False),
                    quote["sconto_globale_pct"],
                    quote["imponibile"],
                    quote["iva_totale"],
                    quote["bollo"],
                    quote["totale"],
                    quote["condizioni_pagamento"],
                    quote["validita_fino"],
                    quote["note_documento"],
                    str(pdf_path) if pdf_path else None,
                    str(docx_path) if docx_path else None,
                    str(eml_draft_path) if eml_draft_path else None,
                    json.dumps(triggers, ensure_ascii=False),
                    now_ts,
                    now_ts,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE preventivi SET
                    stato=?, cliente_nome=?, cliente_azienda=?, cliente_email=?, cliente_piva=?,
                    cliente_storico=?, oggetto_richiesta=?, righe_json=?, sconto_globale_pct=?,
                    imponibile=?, iva_totale=?, bollo=?, totale=?, condizioni_pagamento=?,
                    validita_fino=?, note_documento=?, pdf_path=?, docx_path=?, eml_draft_path=?,
                    triggers_json=?, updated_at=?
                WHERE numero=? AND revisione=?
                """,
                (
                    quote["stato"],
                    quote["cliente_nome"],
                    quote["cliente_azienda"],
                    quote["cliente_email"],
                    quote["cliente_piva"],
                    1 if quote["cliente_storico"] else 0,
                    quote["oggetto_richiesta"],
                    json.dumps(quote["righe"], ensure_ascii=False),
                    quote["sconto_globale_pct"],
                    quote["imponibile"],
                    quote["iva_totale"],
                    quote["bollo"],
                    quote["totale"],
                    quote["condizioni_pagamento"],
                    quote["validita_fino"],
                    quote["note_documento"],
                    str(pdf_path) if pdf_path else None,
                    str(docx_path) if docx_path else None,
                    str(eml_draft_path) if eml_draft_path else None,
                    json.dumps(triggers, ensure_ascii=False),
                    now_ts,
                    numero,
                    revisione,
                ),
            )
        conn.commit()
    finally:
        conn.close()

    todo_res: Optional[Dict[str, Any]] = None
    if todo_later:
        todo_res = cmd_save_later(user_root=user_root, numero=numero)

    db_path = get_preventivi_db_path(user_root)
    links_3016: Dict[str, Optional[str]] = {
        "pdf": make_3016_url(pdf_path) if pdf_path else None,
        "docx": make_3016_url(docx_path) if docx_path else None,
        "eml_draft": make_3016_url(eml_draft_path) if eml_draft_path else None,
        "registro_sqlite": make_3016_url(db_path),
        "split_view": (
            make_split_3016_url(source_eml_path, docx_path or pdf_path)
            if (source_eml_path and source_eml_path.is_file() and (docx_path or pdf_path))
            else None
        ),
    }

    return {
        "ok": True,
        "numero": numero,
        "revisione": revisione,
        "stato": quote["stato"],
        "is_incompleta": is_incompleta,
        "quote": quote,
        "triggers": triggers,
        "email_draft": {
            "to": cliente_email,
            "subject": email_subject,
            "body": email_body,
            "modello_usato": modello_usato,
            "eml_path": str(eml_draft_path) if eml_draft_path else None,
            "imap_result": imap_result,
        },
        "files": {
            "pdf_path": str(pdf_path) if pdf_path else None,
            "docx_path": str(docx_path) if docx_path else None,
            "eml_draft_path": str(eml_draft_path) if eml_draft_path else None,
            "sqlite_db": str(db_path),
        },
        "links_3016": links_3016,
        "todo": todo_res,
    }


def generate_quote_docx(user_root: Path, numero: str) -> Dict[str, Any]:
    """Genera in modo deterministico il file .docx modificabile per un preventivo esistente."""
    profilo = load_profilo_azienda(user_root)
    config = load_preventivi_config(user_root)
    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        row = conn.execute(
            "SELECT * FROM preventivi WHERE numero = ? ORDER BY revisione DESC LIMIT 1",
            (numero,),
        ).fetchone()
        if not row:
            raise KeyError(f"Preventivo non trovato: {numero}")
        quote = dict(row)
        quote["righe"] = json.loads(quote.pop("righe_json", "[]") or "[]")
        quote["triggers"] = json.loads(quote.pop("triggers_json", "[]") or "[]")
        out_dir = workspace_paths.resolve_uri(
            f"user://{str(config.get('output_dir_rel') or 'runtime/preventivi').lstrip('/')}",
            user_root=user_root,
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        pdf_p = Path(str(quote.get("pdf_path"))) if quote.get("pdf_path") else None
        if pdf_p is not None and pdf_p.stem:
            base_name = pdf_p.stem
        else:
            slug_cli = _sanitize_filename(str(quote.get("cliente_azienda") or quote.get("cliente_nome") or "Cliente"))[:48].rstrip(" ._")
            rev_n = int(quote.get("revisione") or 0)
            rev_suffix = f"_rev{rev_n}" if rev_n > 0 else ""
            base_name = f"{numero}{rev_suffix}_{slug_cli}"
        docx_path = render_proforma_docx(quote, profilo, config, user_root, out_dir / f"{base_name}.docx")
        ts = now_iso()
        conn.execute(
            "UPDATE preventivi SET docx_path = ?, updated_at = ? WHERE id = ?",
            (str(docx_path), ts, quote["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "numero": numero,
        "docx_path": str(docx_path),
        "docx_url": make_3016_url(docx_path),
    }


def _parse_draft_eml(eml_path: Path) -> Dict[str, Any]:
    raw_bytes = eml_path.read_bytes()
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    to_hdr = _decode_hdr(msg.get("To"))
    _, to_addr = email.utils.parseaddr(to_hdr)
    subject = _decode_hdr(msg.get("Subject"))
    in_reply_to = str(msg.get("In-Reply-To") or "").strip()
    references = str(msg.get("References") or "").strip()
    plain_parts: List[str] = []
    html_parts: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "").lower()
            ctype = str(part.get_content_type() or "").lower()
            if disp == "attachment" or part.get_filename():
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
    return {
        "to": to_addr or to_hdr,
        "subject": subject,
        "body_text": "\n\n".join(plain_parts).strip(),
        "body_html": "\n".join(html_parts).strip(),
        "in_reply_to": in_reply_to,
        "references": references,
    }


def _add_todo_item(provider: Any, async_sync: bool = False, **kwargs: Any) -> Dict[str, Any]:
    try:
        return provider.add(async_sync=async_sync, **kwargs)
    except TypeError:
        return provider.add(**kwargs)


def cmd_save_later(
    user_root: Path,
    numero: str,
    note: str = "",
    due: str = "",
    async_todo_sync: bool = False,
    upload_imap_draft: bool = True,
    account: Optional[str] = None,
) -> Dict[str, Any]:
    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        row = conn.execute(
            "SELECT * FROM preventivi WHERE numero = ? ORDER BY revisione DESC LIMIT 1",
            (numero,),
        ).fetchone()
        if not row:
            raise KeyError(f"Preventivo non trovato: {numero}")
        conn.execute(
            "UPDATE preventivi SET stato = 'IN_ATTESA', updated_at = ? WHERE id = ?",
            (now_iso(), row["id"]),
        )
        conn.commit()
        data = dict(row)
    finally:
        conn.close()

    disable_live_imap = os.environ.get("BACKOFFICE_DISABLE_LIVE_IMAP", "").strip().lower() in ("1", "true", "yes", "on")
    imap_draft_res: Dict[str, Any]
    if not upload_imap_draft:
        imap_draft_res = {"ok": True, "skipped": True, "reason": "disabled_by_caller"}
    elif disable_live_imap:
        imap_draft_res = {"ok": True, "skipped": True, "reason": "disabled_by_env"}
    elif email_tool is None:
        imap_draft_res = {"ok": False, "skipped": True, "reason": "email_tool_unavailable"}
    else:
        cliente_email = str(data.get("cliente_email") or "").strip()
        if not cliente_email:
            imap_draft_res = {"ok": False, "skipped": True, "reason": "missing_cliente_email"}
        else:
            config = load_preventivi_config(user_root)
            parsed_eml: Dict[str, Any] = {}
            eml_str = str(data.get("eml_draft_path") or "").strip()
            if eml_str and Path(eml_str).is_file():
                try:
                    parsed_eml = _parse_draft_eml(Path(eml_str))
                except Exception:
                    parsed_eml = {}
            if parsed_eml:
                to_addr = str(parsed_eml.get("to") or "").strip() or cliente_email
                subject = str(parsed_eml.get("subject") or "").strip() or f"Preventivo {numero}"
                body_text = str(parsed_eml.get("body_text") or "").strip() or f"In allegato il documento Pro-Forma {numero}."
                body_html = str(parsed_eml.get("body_html") or "").strip() or None
                in_reply_to = str(parsed_eml.get("in_reply_to") or "").strip()
                references = str(parsed_eml.get("references") or "").strip()
            else:
                to_addr = cliente_email
                subject = f"Preventivo {numero} - {data.get('oggetto_richiesta') or ''}".strip(" -")
                body_text = f"In allegato il documento Pro-Forma {numero}."
                body_html = None
                in_reply_to = str(data.get("email_message_id") or "").strip()
                references = in_reply_to
            in_reply_to = in_reply_to or str(data.get("email_message_id") or "").strip()
            references = references or in_reply_to
            pdf_p = Path(str(data["pdf_path"])) if data.get("pdf_path") else None
            att_paths = [str(pdf_p)] if (pdf_p and pdf_p.is_file()) else None
            acc_name = account or config.get("default_email_account")
            try:
                raw_res = email_tool.create_draft(
                    account_name=acc_name,
                    to=to_addr,
                    subject=subject,
                    body_text=body_text,
                    body_html=body_html or None,
                    in_reply_to=in_reply_to or None,
                    references=references or None,
                    attachments=att_paths,
                )
                if isinstance(raw_res, dict):
                    if "ok" not in raw_res and "success" in raw_res:
                        imap_draft_res = {**raw_res, "ok": bool(raw_res.get("success"))}
                    else:
                        imap_draft_res = raw_res
                else:
                    imap_draft_res = {"ok": bool(raw_res), "result": raw_res}
            except Exception as exc:
                imap_draft_res = {"ok": False, "error": str(exc)}

    due_date = due or (today_date() + datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    provider = todo_manager.get_provider(user_root=user_root)
    is_remote = False
    try:
        import runtime_env  # noqa: E402
        is_remote = runtime_env.is_remote_linux_vm()
    except Exception:
        is_remote = False
    ref_file = data.get("eml_draft_path") or data.get("pdf_path") or ""
    link = "" if is_remote else (make_3016_url(Path(ref_file)) if ref_file else "")
    todo_res = _add_todo_item(
        provider,
        async_sync=async_todo_sync,
        title=f"Completare/inviare {numero} - {data.get('cliente_azienda') or data.get('cliente_nome')}",
        category="preventivo",
        ref=numero,
        due=due_date,
        priority="alta",
        notes=note or f"Totale {fmt_eur(data.get('totale', 0))} · Email: {data.get('cliente_email', '')}",
        link=link,
    )

    warnings: List[str] = []
    if upload_imap_draft and not disable_live_imap and not bool((imap_draft_res or {}).get("ok")):
        err_msg = (imap_draft_res or {}).get("error") or (imap_draft_res or {}).get("reason") or "errore sconosciuto"
        warnings.append(f"Salvataggio bozza su IMAP Drafts fallito ({err_msg}).")
    qev = ((todo_res.get("remote_sync") or todo_res.get("keep_sync") or {}).get("queue_event") or {})
    if qev and not qev.get("ok") and not qev.get("git_pushed") and not qev.get("outbox_synced"):
        q_err = qev.get("git_error") or (qev.get("git") or {}).get("stderr") or "git push non riuscito"
        warnings.append(f"Sincronizzazione remota promemoria su Git non riuscita ({q_err}).")

    return {
        "ok": True,
        "numero": numero,
        "stato": "IN_ATTESA",
        "imap_draft": imap_draft_res,
        "todo": todo_res,
        "warnings": warnings,
    }


def cmd_mark_sent(
    user_root: Path,
    numero: str,
    follow_up_days: Optional[int] = None,
    async_todo_sync: bool = False,
) -> Dict[str, Any]:
    config = load_preventivi_config(user_root)
    fup_days = int(follow_up_days if follow_up_days is not None else config.get("followup_giorni_default", 5))
    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        row = conn.execute(
            "SELECT * FROM preventivi WHERE numero = ? ORDER BY revisione DESC LIMIT 1",
            (numero,),
        ).fetchone()
        if not row:
            raise KeyError(f"Preventivo non trovato: {numero}")
        ts = now_iso()
        conn.execute(
            "UPDATE preventivi SET stato = 'INVIATO', sent_at = ?, updated_at = ? WHERE id = ?",
            (ts, ts, row["id"]),
        )
        conn.commit()
        data = dict(row)
    finally:
        conn.close()

    todo_res: Optional[Dict[str, Any]] = None
    if fup_days > 0:
        due_date = (today_date() + datetime.timedelta(days=fup_days)).strftime("%Y-%m-%d")
        provider = todo_manager.get_provider(user_root=user_root)
        is_remote = False
        try:
            import runtime_env  # noqa: E402
            is_remote = runtime_env.is_remote_linux_vm()
        except Exception:
            is_remote = False
        todo_link = "" if is_remote else (make_3016_url(Path(data["pdf_path"])) if data.get("pdf_path") else "")
        todo_res = _add_todo_item(
            provider,
            async_sync=async_todo_sync,
            title=f"Follow-up {numero} ({data.get('cliente_azienda') or data.get('cliente_nome')})",
            category="followup",
            ref=numero,
            due=due_date,
            priority="media",
            notes=f"Ricontattare se nessuna risposta entro {fup_days}gg (Tot. {fmt_eur(data.get('totale', 0))})",
            link=todo_link,
        )
    return {"ok": True, "numero": numero, "stato": "INVIATO", "follow_up_todo": todo_res}


def cmd_show(user_root: Path, numero: str) -> Dict[str, Any]:
    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        row = conn.execute(
            "SELECT * FROM preventivi WHERE numero = ? ORDER BY revisione DESC LIMIT 1",
            (numero,),
        ).fetchone()
        if not row:
            raise KeyError(f"Preventivo non trovato: {numero}")
        d = dict(row)
        d["righe"] = json.loads(d.pop("righe_json", "[]"))
        d["triggers"] = json.loads(d.pop("triggers_json", "[]"))
        return {"ok": True, "preventivo": d}
    finally:
        conn.close()


def cmd_list(user_root: Path, status: Optional[str] = None, limit: int = 20) -> Dict[str, Any]:
    conn = init_preventivi_db(get_preventivi_db_path(user_root))
    try:
        if status:
            rows = conn.execute(
                "SELECT id, numero, revisione, stato, cliente_azienda, cliente_email, totale, created_at, pdf_path FROM preventivi WHERE stato = ? ORDER BY id DESC LIMIT ?",
                (status.upper(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, numero, revisione, stato, cliente_azienda, cliente_email, totale, created_at, pdf_path FROM preventivi ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return {"ok": True, "count": len(rows), "items": [dict(r) for r in rows]}
    finally:
        conn.close()


# ==============================================================================
# CLI
# ==============================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preventivi_engine",
        description="Motore Deterministico Preventivi, Pro-Forma PDF e Bozza Sicura.",
    )
    parser.add_argument("--user-root", default=None, help="Override path repo utente (test/sandbox).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ctx = sub.add_parser("context", help="Carica contesto richiesta (.eml/testo + rubrica + listino + modelli + duplicati).")
    p_ctx.add_argument("--eml-file", default=None)
    p_ctx.add_argument("--from-email", nargs="?", const="", default="")
    p_ctx.add_argument("--subject", nargs="?", const="", default="")
    p_ctx.add_argument("--body", nargs="?", const="", default="")
    p_ctx.add_argument("--json", action="store_true")

    p_cr = sub.add_parser("create", help="Calcola preventivo, genera Pro-Forma PDF (e .docx opzionale) e bozza .eml.")
    p_cr.add_argument("--spec", required=True, help="JSON inline o path file JSON.")
    p_cr.add_argument("--with-docx", action="store_true")
    p_cr.add_argument("--no-eml", action="store_true")
    p_cr.add_argument("--imap-draft", action="store_true")
    p_cr.add_argument("--account", default=None)
    p_cr.add_argument("--source-eml", default=None)
    p_cr.add_argument("--todo-later", action="store_true")
    p_cr.add_argument("--json", action="store_true")

    p_up = sub.add_parser("update", help="Aggiorna preventivo esistente (o crea nuova revisione).")
    p_up.add_argument("numero")
    p_up.add_argument("--spec", required=True)
    p_up.add_argument("--with-docx", action="store_true")
    p_up.add_argument("--no-eml", action="store_true")
    p_up.add_argument("--imap-draft", action="store_true")
    p_up.add_argument("--account", default=None)
    p_up.add_argument("--source-eml", default=None)
    p_up.add_argument("--new-revision", action="store_true")
    p_up.add_argument("--json", action="store_true")

    p_sl = sub.add_parser("save-later", help="Salva bozza in IMAP Drafts, imposta IN_ATTESA e aggiunge promemoria.")
    p_sl.add_argument("numero")
    p_sl.add_argument("--note", nargs="?", const="", default="")
    p_sl.add_argument("--due", nargs="?", const="", default="")
    p_sl.add_argument("--no-imap-draft", action="store_true")
    p_sl.add_argument("--account", default=None)
    p_sl.add_argument("--json", action="store_true")

    p_ms = sub.add_parser("mark-sent", help="Marca preventivo come INVIATO e pianifica follow-up ToDo.")
    p_ms.add_argument("numero")
    p_ms.add_argument("--follow-up-days", type=int, default=None)
    p_ms.add_argument("--json", action="store_true")

    p_sh = sub.add_parser("show", help="Mostra dettaglio preventivo.")
    p_sh.add_argument("numero")
    p_sh.add_argument("--json", action="store_true")

    p_ls = sub.add_parser("list", help="Elenca preventivi.")
    p_ls.add_argument("--status", default=None)
    p_ls.add_argument("--limit", type=int, default=20)
    p_ls.add_argument("--json", action="store_true")

    p_dup = sub.add_parser("check-duplicate", help="Verifica preventivi recenti per email o Message-ID.")
    p_dup.add_argument("--email", nargs="?", const="", default="")
    p_dup.add_argument("--message-id", nargs="?", const="", default="")
    p_dup.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    u_root = resolve_user_root(args.user_root)

    try:
        if args.command == "context":
            res = cmd_context(
                user_root=u_root,
                eml_file=args.eml_file,
                from_email=args.from_email,
                subject=args.subject,
                body=args.body,
            )
        elif args.command == "create":
            spec = _load_spec_arg(args.spec)
            res = _save_or_update_quote(
                user_root=u_root,
                spec=spec,
                with_docx=args.with_docx,
                save_eml=not args.no_eml,
                imap_draft=args.imap_draft,
                account=args.account,
                source_eml=args.source_eml,
                todo_later=args.todo_later,
            )
        elif args.command == "update":
            spec = _load_spec_arg(args.spec)
            res = _save_or_update_quote(
                user_root=u_root,
                spec=spec,
                with_docx=args.with_docx,
                save_eml=not args.no_eml,
                imap_draft=args.imap_draft,
                account=args.account,
                source_eml=args.source_eml,
                existing_numero=args.numero,
                new_revision=args.new_revision,
            )
        elif args.command == "save-later":
            res = cmd_save_later(
                user_root=u_root,
                numero=args.numero,
                note=args.note,
                due=args.due,
                upload_imap_draft=not args.no_imap_draft,
                account=args.account,
            )
        elif args.command == "mark-sent":
            res = cmd_mark_sent(user_root=u_root, numero=args.numero, follow_up_days=args.follow_up_days)
        elif args.command == "show":
            res = cmd_show(user_root=u_root, numero=args.numero)
        elif args.command == "list":
            res = cmd_list(user_root=u_root, status=args.status, limit=args.limit)
        elif args.command == "check-duplicate":
            cfg = load_preventivi_config(u_root)
            conn = init_preventivi_db(get_preventivi_db_path(u_root))
            try:
                dups = check_duplicate_preventivo(
                    conn,
                    cliente_email=args.email,
                    message_id=args.message_id,
                    window_days=int(cfg.get("duplicate_window_days", 45)),
                )
            finally:
                conn.close()
            res = {"ok": True, "count": len(dups), "duplicates": dups}
        else:
            return 1
    except Exception as exc:
        err = {"ok": False, "error": str(exc)}
        if getattr(args, "json", False):
            print(json.dumps(err, ensure_ascii=False, indent=2))
        else:
            sys.stderr.write(f"ERRORE: {exc}\n")
        return 1

    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if args.command in ("create", "update"):
            q = res["quote"]
            print(f"{res['numero']} (Rev. {res['revisione']}) [{res['stato']}] — {q['cliente_azienda']} — Totale: {fmt_eur(q['totale'])}")
            if res["files"]["pdf_path"]:
                print(f"PDF: {res['files']['pdf_path']}")
            if res["files"]["docx_path"]:
                print(f"DOCX: {res['files']['docx_path']}")
            if res["files"]["eml_draft_path"]:
                print(f"EML: {res['files']['eml_draft_path']}")
        elif args.command == "list":
            for it in res["items"]:
                print(f"{it['numero']} r{it['revisione']} [{it['stato']}] {it['cliente_azienda']} — {fmt_eur(it['totale'])}")
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
