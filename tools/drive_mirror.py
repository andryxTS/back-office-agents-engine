#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/drive_mirror.py
---------------------
Motore multi-sorgente sicuro (safe-by-default) per sincronizzazione bidirezionale
su PC Windows (`sync`) e accesso on-demand da VM Linux remota (`sources`,
`remote-list`, `remote-get`, `remote-put`), con autenticazione OAuth standalone
indipendente da Antigravity (`auth-status`, `auth-login`).

Caratteristiche di sicurezza e architettura:
- Separazione Portabile (`profilo_azienda.json -> archivi_e_integrazioni.work_sources[]`)
  vs Locale (`local_machine.json -> drive_mirror.sources[<id>]`), 100% retrocompatibile
  con il modello single-source di Fase 2.
- Blocklist anti-segreti prioritaria coerente con `tools/nas_search.py`
  (+ `data/indices/*`, `runtime/*`).
- Filtri PMI di default: `max_file_mb=25`, `extensions_profile="office"`.
- Safe-by-default: `sync`, `sync-up`, `sync-down`, `init-remote`, `remote-put`
  operano in dry-run senza `--apply`.
- Zero stampa di segreti OAuth (`access_token`, `refresh_token`, `client_secret`).
- Lockfile anti-sovrapposizione con stale-lock recovery (30 min / PID check).
- Gestione conflitti non distruttiva (`<stem>.conflict-<YYYYMMDD_HHMMSS><ext>`).
- Snapshot SQLite atomico tramite `sqlite3.Connection.backup()`.
- Health status (`runtime/drive_mirror_health.json`) e log rotante (`runtime/drive_mirror.log`, 200 KB).
- Python stdlib, Windows/Linux-safe, UTF-8, `DriveClient` iniettabile per test offline.
"""

from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import http.server
import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from tools import credentials_manager as cred_mgr
from tools import workspace_paths as wp

# ============================================================================
# COSTANTI, FILTRI PMI & BLOCKLIST ANTI-SEGRETI
# ============================================================================

STATE_FILENAME = ".drive_mirror_state.json"
LOCK_FILENAME = ".drive_mirror.lock"
HEALTH_FILENAME = "drive_mirror_health.json"
LOG_FILENAME = "drive_mirror.log"

STALE_LOCK_SECONDS = 1800  # 30 minuti
LOG_MAX_BYTES = 200 * 1024  # 200 KB

DEFAULT_MAX_FILE_MB = 25
DEFAULT_SCHEDULER_INTERVAL_MINUTES = 10
DEFAULT_SCHEDULER_TASK_NAME = "AntigravityDriveMirror"
GOOGLE_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
GOOGLE_OAUTH_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URI = "https://oauth2.googleapis.com/token"

OFFICE_EXTENSIONS = frozenset({
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".csv",
    ".pdf",
    ".xml",
    ".p7m",
    ".eml",
    ".ics",
    ".vcf",
    ".txt",
    ".md",
    ".json",
    ".pptx",
    ".odt",
    ".ods",
    ".rtf",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
})

BLOCKED_DIR_NAMES = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    "backups",
    "runtime",
    "backoffice_credentials",
})

BLOCKED_EXACT_FILENAMES = frozenset({
    "email_accounts.json",
    "local_machine.json",
    STATE_FILENAME,
    LOCK_FILENAME,
    HEALTH_FILENAME,
    LOG_FILENAME,
})

BLOCKED_EXTENSIONS = frozenset({
    ".enc",
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".bak",
    ".tmp",
})

SQLITE_EXTENSIONS = frozenset({".sqlite", ".sqlite3", ".db"})
SQLITE_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")


class InvalidGrantError(RuntimeError):
    """Sollevata quando Google OAuth risponde `invalid_grant` durante il refresh token."""


class FileNotEligibleError(ValueError):
    """Sollevata quando un file non supera `evaluate_file_eligibility`."""

    def __init__(self, rel_path: str, category: str, reason: str):
        self.rel_path = rel_path
        self.category = category
        self.reason = reason
        super().__init__(f"File escluso dalle policy di sicurezza/filtro ({category}: {reason}): {rel_path}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_rel_path(rel_path: str | Path) -> str:
    raw = str(rel_path).replace("\\", "/").strip()
    while raw.startswith("./"):
        raw = raw[2:]
    return raw.strip("/")


def is_safe_relative_path(rel_path: str) -> bool:
    """Verifica che un percorso relativo non contenga traversal (`..`) né sia assoluto."""
    raw = str(rel_path).replace("\\", "/").strip()
    if not raw or raw.startswith("/"):
        return False
    p_raw = Path(raw)
    if p_raw.is_absolute() or p_raw.drive:
        return False
    norm = _normalize_rel_path(raw)
    if not norm:
        return False
    p = Path(norm)
    if p.is_absolute() or p.drive:
        return False
    for part in p.parts:
        if part in ("..", ""):
            return False
    return True


def is_sqlite_file(path: Path) -> bool:
    return path.suffix.lower() in SQLITE_EXTENSIONS


def is_sqlite_sidecar(path: Path) -> bool:
    low = path.name.lower()
    return any(low.endswith(suf) for suf in SQLITE_SIDECAR_SUFFIXES)


def is_blocked_path(path: Path | str) -> Tuple[bool, str]:
    """
    Blocklist anti-segreti coerente con `tools/nas_search.py` (+ `data/indices/*`, `runtime/*`).
    Restituisce `(True, motivo)` se il percorso deve essere escluso, `(False, "")` altrimenti.
    """
    p = Path(path)
    parts_lower = [part.lower() for part in p.parts if part not in ("", "/", "\\")]

    # 1. Cartelle vietate
    for idx, seg in enumerate(parts_lower):
        if seg in BLOCKED_DIR_NAMES:
            return True, f"blocked_dir:{seg}"
        if seg == "indices" and idx > 0 and parts_lower[idx - 1] == "data":
            return True, "blocked_dir:data/indices"

    name_lower = p.name.lower()
    if not name_lower:
        return False, ""

    # 2. File esatti vietati
    if name_lower in BLOCKED_EXACT_FILENAMES:
        return True, f"blocked_file:{name_lower}"

    # 3. .env e .env.*
    if name_lower == ".env" or name_lower.startswith(".env."):
        return True, "blocked_pattern:.env*"

    # 4. Prefissi / file temporanei Office / indice FTS5
    if name_lower.startswith("~$"):
        return True, "blocked_prefix:~$*"
    if name_lower.startswith("nas_search_index.sqlite"):
        return True, "blocked_file:nas_search_index.sqlite*"

    # 5. Pattern sensibili
    if fnmatch.fnmatch(name_lower, "*token*.json"):
        return True, "blocked_pattern:*token*.json"
    if "secret" in name_lower:
        return True, "blocked_pattern:*secret*"
    if "credential" in name_lower:
        return True, "blocked_pattern:*credential*"

    # 6. Estensioni sensibili / backup / temporanee
    ext_lower = p.suffix.lower()
    if ext_lower in BLOCKED_EXTENSIONS:
        return True, f"blocked_ext:{ext_lower}"

    # 7. Sidecar WAL/SHM/Journal SQLite mai sincronizzati grezzi
    if is_sqlite_sidecar(p):
        return True, "blocked_sqlite_sidecar"

    return False, ""


def _normalize_extension_list(extensions: Optional[Sequence[str]]) -> set[str]:
    out: set[str] = set()
    if not extensions:
        return out
    for raw in extensions:
        item = str(raw or "").strip().lower()
        if not item:
            continue
        if not item.startswith("."):
            item = "." + item
        out.add(item)
    return out


def evaluate_file_eligibility(
    path: Path,
    rel_path: str,
    *,
    max_file_mb: float = DEFAULT_MAX_FILE_MB,
    extensions_profile: str = "office",
    allowed_extensions: Optional[List[str]] = None,
    include_sqlite: bool = False,
) -> Tuple[bool, str, str]:
    """
    Valuta se un file è idoneo alla sincronizzazione / upload secondo le guardie PMI:
    1. Blocklist anti-segreti (prioritaria): `(False, "skipped_blocked", reason)`
    2. Soglia dimensione (`max_file_mb`): `(False, "skipped_too_large", f"size_mb>{max_file_mb}")`
    3. SQLite (`include_sqlite`): escluso se `False`, ammesso se `True`
    4. Profilo estensioni (`office` / `all` / `custom` + `allowed_extensions`):
       `(False, "skipped_extension", f"ext_not_in_{extensions_profile}")`
    5. Altrimenti: `(True, "eligible", "ok")`
    """
    p = Path(path)
    raw_rel = str(rel_path or "").strip()
    if raw_rel:
        if not is_safe_relative_path(raw_rel):
            return False, "skipped_blocked", "blocked_unsafe_path"
        rel_for_check = Path(_normalize_rel_path(raw_rel))
    else:
        rel_for_check = Path(p.name)

    # 1. Blocklist anti-segreti prioritaria
    blocked, reason = is_blocked_path(rel_for_check)
    if blocked:
        return False, "skipped_blocked", reason

    # 2. Guardia dimensione massima
    if max_file_mb is not None and float(max_file_mb) > 0:
        try:
            if p.is_file():
                size_bytes = p.stat().st_size
                limit_bytes = float(max_file_mb) * 1024.0 * 1024.0
                if size_bytes > limit_bytes:
                    mb_lbl = int(max_file_mb) if float(max_file_mb).is_integer() else max_file_mb
                    return False, "skipped_too_large", f"size_mb>{mb_lbl}"
        except OSError:
            pass

    # 3. Database SQLite (governati da include_sqlite)
    if is_sqlite_file(rel_for_check):
        if not include_sqlite:
            return False, "skipped_sqlite", "sqlite_excluded_use_include_sqlite"
        return True, "eligible", "ok"

    # 4. Profilo estensioni
    profile = str(extensions_profile or "office").strip().lower()
    if profile == "all":
        return True, "eligible", "ok"

    ext = rel_for_check.suffix.lower()
    custom_exts = _normalize_extension_list(allowed_extensions)
    if profile == "office":
        allowed_set = set(OFFICE_EXTENSIONS) | custom_exts
    else:
        allowed_set = custom_exts

    if ext not in allowed_set:
        return False, "skipped_extension", f"ext_not_in_{profile}"

    return True, "eligible", "ok"


# ============================================================================
# MODELLO DATI MULTI-SORGENTE (PORTABILE VS LOCALE + RETROCOMPATIBILITÀ)
# ============================================================================

def _normalize_mode(raw_mode: Any, default: str = "unconfigured") -> str:
    val = str(raw_mode or "").strip().lower()
    if not val:
        return default
    if val in ("api_mirror", "oauth_api", "api", "mirror"):
        return "api_mirror"
    if val in ("native_drive", "drive_desktop", "native", "google_drive_desktop"):
        return "native_drive"
    if val == "none":
        return "unconfigured"
    return val


def _load_profilo_safe(user_root: Optional[Path] = None) -> Dict[str, Any]:
    prof_path = wp.get_profilo_azienda_json(user_root=user_root, engine_root=_ENGINE_ROOT)
    if not prof_path.is_file():
        return {}
    try:
        raw = json.loads(prof_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def get_scheduler_config(user_root: Optional[Path] = None) -> Dict[str, Any]:
    """Legge la configurazione scheduler da `local_machine.json -> drive_mirror`."""
    local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}
    raw_interval = dm_cfg.get("interval_minutes", DEFAULT_SCHEDULER_INTERVAL_MINUTES)
    try:
        interval = max(1, int(raw_interval))
    except Exception:
        interval = DEFAULT_SCHEDULER_INTERVAL_MINUTES
    task_name = str(dm_cfg.get("task_name") or DEFAULT_SCHEDULER_TASK_NAME).strip() or DEFAULT_SCHEDULER_TASK_NAME
    return {
        "scheduler_enabled": bool(dm_cfg.get("scheduler_enabled", False)),
        "interval_minutes": interval,
        "task_name": task_name,
    }


def load_merged_sources(user_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    Unisce le sorgenti portabili (`profilo_azienda.json -> archivi_e_integrazioni.work_sources[]`)
    con i mapping locali (`local_machine.json -> drive_mirror.sources[<id>]`).

    Retrocompatibilità: se `work_sources[]` e `drive_mirror.sources` sono vuoti ma esistono
    campi legacy single-source (`drive_mirror.remote_folder_id` / `remote_folder_name` /
    `paths.cartella_documenti_lavoro`), espone una sorgente implicita `"default"`.
    """
    profilo = _load_profilo_safe(user_root=user_root)
    local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}

    archivi_sec = profilo.get("archivi_e_integrazioni")
    raw_work_sources = (
        archivi_sec.get("work_sources")
        if isinstance(archivi_sec, dict) and isinstance(archivi_sec.get("work_sources"), list)
        else []
    )
    raw_local_sources = (
        dm_cfg.get("sources")
        if isinstance(dm_cfg.get("sources"), dict)
        else {}
    )

    merged: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _build_source_record(
        src_id: str,
        portable: Dict[str, Any],
        local_entry: Optional[Dict[str, Any]],
        *,
        legacy: bool = False,
    ) -> Dict[str, Any]:
        loc = local_entry if isinstance(local_entry, dict) else {}
        local_path_str = str(loc.get("local_path") or "").strip()
        local_path_exists = False
        if local_path_str:
            try:
                local_path_exists = Path(local_path_str).expanduser().is_dir()
            except OSError:
                local_path_exists = False

        remote_folder_name = str(
            portable.get("remote_folder_name") or loc.get("remote_folder_name") or ""
        ).strip()
        remote_folder_id = str(
            portable.get("remote_folder_id") or loc.get("remote_folder_id") or ""
        ).strip()

        raw_max_mb = portable.get("max_file_mb", DEFAULT_MAX_FILE_MB)
        try:
            max_file_mb = float(raw_max_mb) if raw_max_mb is not None else float(DEFAULT_MAX_FILE_MB)
            if max_file_mb.is_integer():
                max_file_mb = int(max_file_mb)
        except Exception:
            max_file_mb = DEFAULT_MAX_FILE_MB

        ext_profile = str(portable.get("extensions_profile") or "office").strip().lower() or "office"
        raw_allowed = portable.get("allowed_extensions")
        allowed_exts = sorted(_normalize_extension_list(raw_allowed if isinstance(raw_allowed, list) else []))
        include_sqlite = bool(portable.get("include_sqlite", False))

        if loc:
            mode = _normalize_mode(loc.get("mode"), default="api_mirror" if local_path_str else "unconfigured")
            enabled = bool(loc.get("enabled", True))
        else:
            mode = "unconfigured"
            enabled = False

        return {
            "id": src_id,
            "label": str(portable.get("label") or src_id).strip(),
            "description": str(portable.get("description") or "").strip(),
            "remote_folder_name": remote_folder_name,
            "remote_folder_id": remote_folder_id,
            "max_file_mb": max_file_mb,
            "extensions_profile": ext_profile,
            "allowed_extensions": allowed_exts,
            "include_sqlite": include_sqlite,
            "local_path": local_path_str,
            "local_path_exists": local_path_exists,
            "mode": mode,
            "enabled": enabled,
            "remote_ready": bool(remote_folder_id),
            "legacy": legacy,
        }

    # 1. Sorgenti dichiarate nel profilo portabile
    for entry in raw_work_sources:
        if not isinstance(entry, dict):
            continue
        src_id = str(entry.get("id") or "").strip()
        if not src_id or src_id in seen_ids:
            continue
        seen_ids.add(src_id)
        local_entry = raw_local_sources.get(src_id) if isinstance(raw_local_sources.get(src_id), dict) else None
        merged.append(_build_source_record(src_id, entry, local_entry, legacy=False))

    # 2. Eventuali sorgenti presenti solo in local_machine.json -> drive_mirror.sources
    for src_id, loc_entry in raw_local_sources.items():
        clean_id = str(src_id or "").strip()
        if not clean_id or clean_id in seen_ids or not isinstance(loc_entry, dict):
            continue
        seen_ids.add(clean_id)
        merged.append(_build_source_record(clean_id, {}, loc_entry, legacy=False))

    # 3. Fallback retrocompatibile single-source Fase 2 -> sorgente implicita "default"
    if not merged:
        legacy_remote_id = str(dm_cfg.get("remote_folder_id") or "").strip()
        legacy_remote_name = str(dm_cfg.get("remote_folder_name") or "").strip()
        legacy_work_dir = wp.get_work_dir(user_root=user_root, engine_root=_ENGINE_ROOT)
        if legacy_remote_id or legacy_remote_name or legacy_work_dir is not None:
            legacy_mode = _normalize_mode(dm_cfg.get("mode"), default="api_mirror")
            if legacy_mode == "unconfigured" and (legacy_remote_id or legacy_work_dir is not None):
                legacy_mode = "api_mirror"
            legacy_enabled = bool(dm_cfg.get("enabled", bool(legacy_remote_id or legacy_work_dir is not None)))
            merged.append(
                _build_source_record(
                    "default",
                    {
                        "id": "default",
                        "label": "Documenti di Lavoro (legacy)",
                        "description": "Sorgente implicita retrocompatibile single-source",
                        "remote_folder_name": legacy_remote_name,
                        "remote_folder_id": legacy_remote_id,
                        "max_file_mb": DEFAULT_MAX_FILE_MB,
                        "extensions_profile": "office",
                        "allowed_extensions": [],
                        "include_sqlite": bool(dm_cfg.get("sync_sqlite", False)),
                    },
                    {
                        "local_path": str(legacy_work_dir) if legacy_work_dir is not None else "",
                        "mode": legacy_mode,
                        "enabled": legacy_enabled,
                    },
                    legacy=True,
                )
            )

    return merged


def _get_source_by_id(source_id: str, user_root: Optional[Path] = None) -> Dict[str, Any]:
    target = str(source_id or "").strip()
    if not target:
        raise ValueError("Parametro --source non può essere vuoto.")
    sources = load_merged_sources(user_root=user_root)
    for src in sources:
        if src["id"] == target:
            return src
    known = ", ".join(s["id"] for s in sources) if sources else "(nessuna sorgente configurata)"
    raise ValueError(f"Sorgente '{target}' non trovata. Sorgenti disponibili: {known}")


# ============================================================================
# HASHING, SNAPSHOT SQLITE ATOMICO & CONFLITTI
# ============================================================================

def compute_file_hashes(file_path: Path) -> Tuple[str, str]:
    """Calcola `(sha256_hex, md5_hex)` leggendo a blocchi da 64 KB."""
    h_sha = hashlib.sha256()
    h_md5 = hashlib.md5()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h_sha.update(chunk)
            h_md5.update(chunk)
    return h_sha.hexdigest(), h_md5.hexdigest()


def create_sqlite_snapshot(source_db: Path, temp_dir: Optional[Path] = None) -> Path:
    """
    Crea uno snapshot atomico e consistente di un database SQLite tramite `sqlite3.Connection.backup()`.
    Il chiamante è responsabile della rimozione del file temporaneo restituito.
    """
    src_path = Path(source_db).resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"Database SQLite non trovato: {src_path}")

    target_dir = str(temp_dir) if temp_dir is not None else tempfile.gettempdir()
    fd, tmp_name = tempfile.mkstemp(prefix="bo_sqlite_snap_", suffix=".sqlite", dir=target_dir)
    os.close(fd)
    snap_path = Path(tmp_name)

    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        try:
            src_uri = src_path.as_uri() + "?mode=ro"
            src_conn = sqlite3.connect(src_uri, uri=True, timeout=15.0)
        except Exception:
            src_conn = sqlite3.connect(str(src_path), timeout=15.0)
        dst_conn = sqlite3.connect(str(snap_path), timeout=15.0)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
            dst_conn = None
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass
            src_conn = None
        try:
            snap_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    return snap_path


@contextlib.contextmanager
def sqlite_atomic_snapshot(source_db: Path) -> Iterator[Path]:
    """Context manager che produce uno snapshot atomico SQLite e lo elimina all'uscita."""
    snap_path = create_sqlite_snapshot(source_db)
    try:
        yield snap_path
    finally:
        try:
            snap_path.unlink(missing_ok=True)
        except OSError:
            pass


def make_conflict_path(target_path: Path, timestamp: Optional[str] = None) -> Path:
    """Costruisce `<stem>.conflict-<YYYYMMDD_HHMMSS><ext>` nello stesso folder."""
    ts = timestamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    return target_path.with_name(f"{target_path.stem}.conflict-{ts}{target_path.suffix}")


# ============================================================================
# STATO LOCALE (runtime/.drive_mirror_state.json), LOCKFILE, HEALTH & LOG
# ============================================================================

def _atomic_write_json(path: Path, payload: Dict[str, Any], restrict_permissions: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        if restrict_permissions and os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, path)
        if restrict_permissions and os.name != "nt":
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def get_state_file_path(user_root: Optional[Path] = None) -> Path:
    return wp.get_runtime_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / STATE_FILENAME


def get_lock_file_path(user_root: Optional[Path] = None) -> Path:
    return wp.get_runtime_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / LOCK_FILENAME


def get_health_file_path(user_root: Optional[Path] = None) -> Path:
    return wp.get_runtime_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / HEALTH_FILENAME


def get_log_file_path(user_root: Optional[Path] = None) -> Path:
    return wp.get_runtime_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / LOG_FILENAME


def _load_raw_state_file(user_root: Optional[Path] = None) -> Dict[str, Any]:
    state_path = get_state_file_path(user_root=user_root)
    if not state_path.is_file():
        return {}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def load_mirror_state(
    user_root: Optional[Path] = None,
    source_id: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Carica `<USER_ROOT>/runtime/.drive_mirror_state.json`.
    Supporta sia lo schema multi-sorgente (`sources[<id>].files`) sia quello legacy (`files`).
    Restituisce `{rel_path: {sha256, size, mtime, drive_file_id, synced_at}}`.
    """
    raw = _load_raw_state_file(user_root=user_root)
    if not raw:
        return {}

    source_map: Optional[Dict[str, Any]] = None
    if source_id:
        sources_sec = raw.get("sources")
        if isinstance(sources_sec, dict):
            src_entry = sources_sec.get(source_id)
            if isinstance(src_entry, dict) and isinstance(src_entry.get("files"), dict):
                source_map = src_entry["files"]
        if source_map is None and source_id == "default":
            if isinstance(raw.get("files"), dict):
                source_map = raw["files"]
        if source_map is None:
            return {}
    else:
        if isinstance(raw.get("files"), dict):
            source_map = raw["files"]
        elif isinstance(raw.get("sources"), dict) and isinstance(raw["sources"].get("default"), dict):
            default_files = raw["sources"]["default"].get("files")
            if isinstance(default_files, dict):
                source_map = default_files
        else:
            source_map = raw

    out: Dict[str, Dict[str, Any]] = {}
    for k, v in source_map.items():
        if k in ("schema_version", "updated_at", "remote_folder_id", "sources", "files"):
            continue
        if isinstance(v, dict):
            out[_normalize_rel_path(k)] = dict(v)
    return out


def save_mirror_state(
    state_map: Dict[str, Dict[str, Any]],
    user_root: Optional[Path] = None,
    remote_folder_id: str = "",
    source_id: Optional[str] = None,
) -> Path:
    """Salva `<USER_ROOT>/runtime/.drive_mirror_state.json` in modo atomico (multi-sorgente + legacy)."""
    state_path = get_state_file_path(user_root=user_root)
    existing = _load_raw_state_file(user_root=user_root)
    now_iso = _now_iso()
    sorted_files = {k: state_map[k] for k in sorted(state_map.keys())}

    sources_sec: Dict[str, Any] = {}
    if isinstance(existing.get("sources"), dict):
        sources_sec = {k: dict(v) for k, v in existing["sources"].items() if isinstance(v, dict)}

    top_files = existing.get("files") if isinstance(existing.get("files"), dict) else {}
    top_remote_id = str(existing.get("remote_folder_id") or "")

    if source_id:
        sources_sec[source_id] = {
            "remote_folder_id": remote_folder_id,
            "updated_at": now_iso,
            "files": sorted_files,
        }
        if source_id == "default":
            top_files = sorted_files
            top_remote_id = remote_folder_id
    else:
        top_files = sorted_files
        top_remote_id = remote_folder_id

    payload = {
        "schema_version": "2.0",
        "updated_at": now_iso,
        "remote_folder_id": top_remote_id,
        "files": top_files,
        "sources": sources_sec,
    }
    return _atomic_write_json(state_path, payload, restrict_permissions=False)


def _is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                err = ctypes.get_last_error()
                return err == 5  # ERROR_ACCESS_DENIED => processo vivo ma protetto
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_lock_info(lock_path: Path) -> Dict[str, Any]:
    try:
        raw = json.loads(lock_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def _is_lock_stale(lock_path: Path, info: Dict[str, Any], stale_seconds: int = STALE_LOCK_SECONDS) -> bool:
    now_ts = time.time()
    started_ts = info.get("started_ts")
    if isinstance(started_ts, (int, float)) and started_ts > 0:
        age = now_ts - float(started_ts)
    else:
        started_iso = info.get("started_at")
        parsed_ts = _parse_iso_mtime(started_iso)
        if parsed_ts > 0:
            age = now_ts - parsed_ts
        else:
            try:
                age = now_ts - lock_path.stat().st_mtime
            except OSError:
                return True

    if age > stale_seconds:
        return True

    pid = info.get("pid")
    lock_host = str(info.get("hostname") or "").strip().lower()
    cur_host = socket.gethostname().strip().lower()
    if isinstance(pid, int) and pid > 0:
        if not lock_host or lock_host == cur_host:
            if not _is_pid_alive(pid):
                return True
        return False

    # Lock corrotto senza PID valido: consideralo stale
    return True


def acquire_sync_lock(
    user_root: Optional[Path] = None,
    stale_seconds: int = STALE_LOCK_SECONDS,
) -> Tuple[bool, Path, Dict[str, Any], bool]:
    """
    Acquisisce `<USER_ROOT>/runtime/.drive_mirror.lock` in modo esclusivo.
    Restituisce `(acquired, lock_path, lock_info, stale_recovered)`.
    """
    lock_path = get_lock_file_path(user_root=user_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    my_info = {
        "pid": os.getpid(),
        "started_at": _now_iso(),
        "started_ts": time.time(),
        "hostname": socket.gethostname(),
    }
    stale_recovered = False

    for _attempt in range(2):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(my_info, f, indent=2, ensure_ascii=False)
            except Exception:
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            return True, lock_path, my_info, stale_recovered
        except FileExistsError:
            existing = _read_lock_info(lock_path)
            if _is_lock_stale(lock_path, existing, stale_seconds=stale_seconds):
                try:
                    lock_path.unlink(missing_ok=True)
                    stale_recovered = True
                    continue
                except OSError:
                    return False, lock_path, existing, False
            return False, lock_path, existing, False

    return False, lock_path, _read_lock_info(lock_path), stale_recovered


def release_sync_lock(lock_path: Path) -> None:
    try:
        if lock_path.is_file():
            info = _read_lock_info(lock_path)
            if not info or info.get("pid") == os.getpid():
                lock_path.unlink(missing_ok=True)
    except OSError:
        pass


def write_health_status(
    user_root: Optional[Path] = None,
    *,
    ok: bool,
    auth_status: str = "unknown",
    invalid_grant: bool = False,
    last_error: Optional[str] = None,
    sources_summary: Optional[List[Dict[str, Any]]] = None,
    totals: Optional[Dict[str, Any]] = None,
) -> Path:
    """Scrive `<USER_ROOT>/runtime/drive_mirror_health.json` in modo atomico."""
    health_path = get_health_file_path(user_root=user_root)
    payload = {
        "updated_at": _now_iso(),
        "ok": bool(ok),
        "auth_status": str(auth_status or "unknown"),
        "invalid_grant": bool(invalid_grant),
        "last_error": str(last_error) if last_error else None,
        "sources_summary": list(sources_summary or []),
        "totals": dict(totals or {}),
    }
    return _atomic_write_json(health_path, payload, restrict_permissions=False)


def read_health_status(user_root: Optional[Path] = None) -> Dict[str, Any]:
    """Legge `<USER_ROOT>/runtime/drive_mirror_health.json` senza mai sollevare eccezioni."""
    health_path = get_health_file_path(user_root=user_root)
    if not health_path.is_file():
        return {
            "exists": False,
            "health_file": str(health_path),
            "updated_at": None,
            "ok": None,
            "auth_status": "unknown",
            "invalid_grant": False,
            "last_error": None,
            "sources_summary": [],
            "totals": {},
        }
    try:
        raw = json.loads(health_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("invalid json")
        out = dict(raw)
        out["exists"] = True
        out["health_file"] = str(health_path)
        return out
    except Exception:
        return {
            "exists": False,
            "health_file": str(health_path),
            "updated_at": None,
            "ok": False,
            "auth_status": "corrupted",
            "invalid_grant": False,
            "last_error": "drive_mirror_health.json non leggibile",
            "sources_summary": [],
            "totals": {},
        }


def _append_mirror_log(
    user_root: Optional[Path],
    line: str,
    max_bytes: int = LOG_MAX_BYTES,
) -> Path:
    """Appende una riga sintetica in `runtime/drive_mirror.log` con rotazione a 200 KB (`.log.1`)."""
    log_path = get_log_file_path(user_root=user_root)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = f"[{_now_iso()}] {line.strip()}\n"
    try:
        if log_path.is_file() and log_path.stat().st_size >= max_bytes:
            rotated = log_path.with_name(log_path.name + ".1")
            os.replace(log_path, rotated)
    except OSError:
        pass
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry)
    return log_path


# ============================================================================
# AUTH STANDALONE INDIPENDENTE DA ANTIGRAVITY (ZERO SEGRETI IN OUTPUT)
# ============================================================================

def _oauth_candidate_entries(user_root: Optional[Path] = None) -> List[Tuple[Path, str]]:
    """
    Restituisce `(path, location_type)` in ordine di priorità.
    `location_type` in `{"env_standalone", "user_config_standalone", "engine_standalone", "antigravity_plugin"}`.
    """
    entries: List[Tuple[Path, str]] = []
    env_tok = os.environ.get("GDRIVE_TOKEN_FILE", "").strip()
    if env_tok:
        p_env = Path(env_tok).expanduser()
        loc_type = "antigravity_plugin" if _is_plugin_token_path(p_env) else "env_standalone"
        entries.append((p_env, loc_type))

    user_cfg_dir = wp.get_user_config_dir(user_root=user_root, engine_root=_ENGINE_ROOT)
    oauth_dir = wp.get_oauth_dir()
    entries.extend([
        (user_cfg_dir / "gdrive_token.json", "user_config_standalone"),
        (oauth_dir / "gdrive_token.json", "oauth_standalone"),
        (oauth_dir / "token.json", "oauth_standalone"),
        (Path.home() / ".gemini" / "config" / "plugins" / "gdrive" / "token.json", "antigravity_plugin"),
        (Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gdrive" / "token.json", "antigravity_plugin"),
        (Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gcalendar" / "token.json", "antigravity_plugin"),
    ])

    unique: List[Tuple[Path, str]] = []
    seen: set[str] = set()
    for p, ltype in entries:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append((p, ltype))
    return unique


def _is_plugin_token_path(path: Path) -> bool:
    norm = str(path).replace("\\", "/").lower()
    return "/plugin_data/" in norm or "/.gemini/config/plugins/" in norm


def _oauth_candidate_paths(user_root: Optional[Path] = None) -> List[Path]:
    return [p for p, _ in _oauth_candidate_entries(user_root=user_root)]


def _extract_token_fields(data: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae i campi OAuth da un token JSON senza esporli all'esterno."""
    nested = data.get("token") if isinstance(data.get("token"), dict) else {}
    raw_scopes = (
        data.get("scope")
        or data.get("scopes")
        or nested.get("scope")
        or nested.get("scopes")
        or ""
    )
    if isinstance(raw_scopes, list):
        scopes_str = " ".join(str(s) for s in raw_scopes if s)
    else:
        scopes_str = str(raw_scopes or "")

    access_token = (
        data.get("access_token")
        or nested.get("access_token")
        or (data.get("token") if isinstance(data.get("token"), str) else "")
        or ""
    )
    refresh_token = data.get("refresh_token") or nested.get("refresh_token") or ""
    client_id = data.get("client_id") or nested.get("client_id") or ""
    client_secret = data.get("client_secret") or nested.get("client_secret") or ""
    token_uri = data.get("token_uri") or nested.get("token_uri") or GOOGLE_OAUTH_TOKEN_URI
    expiry = data.get("expiry") or nested.get("expiry") or None

    return {
        "scopes_str": scopes_str.strip(),
        "has_drive_scope": ("drive" in scopes_str.lower()) if scopes_str.strip() else False,
        "access_token": str(access_token).strip() if isinstance(access_token, str) else "",
        "refresh_token": str(refresh_token).strip() if isinstance(refresh_token, str) else "",
        "client_id": str(client_id).strip() if isinstance(client_id, str) else "",
        "client_secret": str(client_secret).strip() if isinstance(client_secret, str) else "",
        "token_uri": str(token_uri).strip() or GOOGLE_OAUTH_TOKEN_URI,
        "expiry": str(expiry) if expiry else None,
        "nested_key": isinstance(data.get("token"), dict),
    }


def _refresh_google_token_detailed(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    token_uri: str = GOOGLE_OAUTH_TOKEN_URI,
    timeout: int = 10,
) -> Dict[str, Any]:
    """
    Effettua il refresh OAuth2 (POST form-encoded, timeout 10s, ZERO chiamate Drive).
    Restituisce `{"ok": True, "access_token": ..., "expires_in": ...}` oppure
    `{"ok": False, "invalid_grant": bool, "error": ..., "error_description": ...}`.
    """
    body = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(
        token_uri or GOOGLE_OAUTH_TOKEN_URI,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            access_tok = str(payload.get("access_token") or "").strip()
            if not access_tok:
                return {
                    "ok": False,
                    "invalid_grant": False,
                    "error": "empty_access_token",
                    "error_description": "Risposta OAuth priva di access_token.",
                }
            return {
                "ok": True,
                "access_token": access_tok,
                "expires_in": payload.get("expires_in"),
                "token_type": payload.get("token_type", "Bearer"),
                "scope": payload.get("scope"),
            }
    except urllib.error.HTTPError as exc:
        err_code = f"http_{exc.code}"
        err_desc = str(exc)
        try:
            raw_err = exc.read().decode("utf-8", errors="replace")
            parsed_err = json.loads(raw_err)
            if isinstance(parsed_err, dict):
                err_code = str(parsed_err.get("error") or err_code)
                err_desc = str(parsed_err.get("error_description") or err_desc)
        except Exception:
            pass
        return {
            "ok": False,
            "invalid_grant": (err_code.strip().lower() == "invalid_grant"),
            "error": err_code,
            "error_description": err_desc,
        }
    except Exception as exc:
        return {
            "ok": False,
            "invalid_grant": False,
            "error": "network_or_runtime_error",
            "error_description": str(exc),
        }


def _update_token_file_access_token(
    token_path: Path,
    new_access_token: str,
    expires_in: Optional[int] = None,
) -> None:
    """Aggiorna atomicamente solo `access_token` e `expiry` nel file token locale."""
    raw = json.loads(token_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return
    expiry_iso: Optional[str] = None
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        expiry_iso = (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))).isoformat()

    if isinstance(raw.get("token"), dict):
        raw["token"]["access_token"] = new_access_token
        if expiry_iso:
            raw["token"]["expiry"] = expiry_iso
        if expires_in is not None:
            raw["token"]["expires_in"] = expires_in
    else:
        raw["access_token"] = new_access_token
        if isinstance(raw.get("token"), str):
            raw["token"] = new_access_token
        if expiry_iso:
            raw["expiry"] = expiry_iso
        if expires_in is not None:
            raw["expires_in"] = expires_in
    raw["refreshed_at"] = _now_iso()
    _atomic_write_json(token_path, raw, restrict_permissions=True)


def inspect_standalone_auth(
    user_root: Optional[Path] = None,
    verify_refresh: bool = False,
) -> Dict[str, Any]:
    """
    Ispeziona i candidati token Google Drive standalone e segnala se l'auth è
    indipendente da Antigravity (`independent_from_antigravity`) e se è disponibile
    il percorso Zero-GCP tramite CLI `gdrive` del plugin Antigravity (`gdrive_cli_available`,
    `remote_ready_via_gdrive_cli`, `recommended_pmi_mode`).
    MAI restituire o stampare `access_token`, `refresh_token` o `client_secret`.
    Con `verify_refresh=True` verifica il refresh via OAuth2 (senza toccare Drive).
    """
    gdrive_bin = shutil.which("gdrive")
    gdrive_cli_available = bool(gdrive_bin)
    remote_ready_via_gdrive_cli = gdrive_cli_available
    recommended_pmi_mode = "native_drive" if gdrive_cli_available else "api_mirror"

    selected_path: Optional[Path] = None
    selected_loc_type: str = "none"
    selected_fields: Optional[Dict[str, Any]] = None
    checked_candidates: List[Dict[str, Any]] = []

    for path, loc_type in _oauth_candidate_entries(user_root=user_root):
        exists = path.is_file()
        if not exists:
            checked_candidates.append({"path": str(path), "location_type": loc_type, "exists": False})
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            checked_candidates.append({"path": str(path), "location_type": loc_type, "exists": True, "valid_json": False})
            continue
        if not isinstance(data, dict):
            continue

        fields = _extract_token_fields(data)
        is_standalone_loc = loc_type != "antigravity_plugin"
        checked_candidates.append({
            "path": str(path),
            "location_type": loc_type,
            "exists": True,
            "valid_json": True,
            "has_drive_scope": fields["has_drive_scope"],
            "has_refresh_token": bool(fields["refresh_token"]),
            "has_client_credentials": bool(fields["client_id"] and fields["client_secret"]),
            "standalone_location": is_standalone_loc,
        })

        # Priorità: primo token valido con scope drive (o il primo valido trovato come fallback)
        if fields["has_drive_scope"]:
            if selected_fields is None or not selected_fields["has_drive_scope"]:
                selected_path = path
                selected_loc_type = loc_type
                selected_fields = fields
                if is_standalone_loc:
                    break
        elif selected_fields is None:
            selected_path = path
            selected_loc_type = loc_type
            selected_fields = fields

    notes: List[str] = []
    if selected_path is None or selected_fields is None:
        if gdrive_cli_available:
            no_tok_note = (
                "Nessun token OAuth standalone trovato, ma la CLI 'gdrive' del plugin Antigravity è disponibile: "
                "accesso remoto on-demand pronto in modalità Zero-GCP (Percorso Standard PMI con Google Drive for Desktop su Windows). "
                "Se serve mirror API schedulato senza Drive Desktop, esegui `python tools/drive_mirror.py auth-login`."
            )
        else:
            no_tok_note = (
                "Nessun token OAuth Google Drive trovato e CLI 'gdrive' non presente nel PATH. "
                "Collega il plugin 'gdrive' di Antigravity (Zero-GCP) oppure esegui `python tools/drive_mirror.py auth-login` "
                "per generare un token standalone."
            )
        return {
            "ok": True,
            "action": "auth-status",
            "token_found": False,
            "token_file": None,
            "location_type": "none",
            "independent_from_antigravity": False,
            "gdrive_cli_available": gdrive_cli_available,
            "gdrive_cli_path": gdrive_bin,
            "remote_ready_via_gdrive_cli": remote_ready_via_gdrive_cli,
            "recommended_pmi_mode": recommended_pmi_mode,
            "has_drive_scope": False,
            "has_refresh_token": False,
            "has_access_token": False,
            "has_client_id": False,
            "has_client_secret": False,
            "expiry": None,
            "refresh_verified": False if verify_refresh else None,
            "invalid_grant": False,
            "notes": [no_tok_note],
            "checked_candidates": checked_candidates,
        }

    is_standalone_loc = selected_loc_type != "antigravity_plugin"
    has_refresh = bool(selected_fields["refresh_token"])
    has_cid = bool(selected_fields["client_id"])
    has_csec = bool(selected_fields["client_secret"])
    has_drive = bool(selected_fields["has_drive_scope"])
    has_access = bool(selected_fields["access_token"])

    independent = bool(is_standalone_loc and has_refresh and has_cid and has_csec and has_drive)

    if not is_standalone_loc:
        notes.append(
            "Il token rilevato si trova dentro `plugin_data/` o `.gemini/config/plugins/` (dipendente dal plugin Antigravity). "
            "Per autonomia completa (Task Scheduler Windows e VM Linux), esegui `python tools/drive_mirror.py auth-login`."
        )
    if not has_drive:
        notes.append("Il token trovato non include esplicitamente lo scope 'drive'.")
    if not (has_refresh and has_cid and has_csec):
        notes.append("Mancano uno o più campi necessari al refresh offline (refresh_token, client_id, client_secret).")

    result: Dict[str, Any] = {
        "ok": True,
        "action": "auth-status",
        "token_found": True,
        "token_file": str(selected_path),
        "location_type": selected_loc_type,
        "independent_from_antigravity": independent,
        "gdrive_cli_available": gdrive_cli_available,
        "gdrive_cli_path": gdrive_bin,
        "remote_ready_via_gdrive_cli": remote_ready_via_gdrive_cli,
        "recommended_pmi_mode": recommended_pmi_mode,
        "has_drive_scope": has_drive,
        "has_refresh_token": has_refresh,
        "has_access_token": has_access,
        "has_client_id": has_cid,
        "has_client_secret": has_csec,
        "expiry": selected_fields["expiry"],
        "refresh_verified": None,
        "expires_in": None,
        "invalid_grant": False,
        "notes": notes,
        "checked_candidates": checked_candidates,
    }

    if verify_refresh:
        if not (has_refresh and has_cid and has_csec):
            result["refresh_verified"] = False
            result["refresh_error"] = "missing_refresh_credentials"
            result["message"] = "Impossibile verificare il refresh: mancano refresh_token/client_id/client_secret nel file token."
            return result

        ref = _refresh_google_token_detailed(
            selected_fields["client_id"],
            selected_fields["client_secret"],
            selected_fields["refresh_token"],
            token_uri=selected_fields["token_uri"],
            timeout=10,
        )
        if ref.get("ok"):
            try:
                _update_token_file_access_token(
                    selected_path,
                    str(ref["access_token"]),
                    expires_in=ref.get("expires_in"),
                )
            except Exception as exc:
                notes.append(f"Refresh riuscito ma aggiornamento file locale fallito: {exc}")
            result["refresh_verified"] = True
            result["expires_in"] = ref.get("expires_in")
            result["has_access_token"] = True
            result["invalid_grant"] = False
            result["message"] = "Refresh OAuth verificato con successo (nessuna operazione su Drive eseguita)."
        else:
            is_ig = bool(ref.get("invalid_grant"))
            err_msg = f"{ref.get('error', 'refresh_failed')}: {ref.get('error_description', '')}".strip(": ")
            result["refresh_verified"] = False
            result["invalid_grant"] = is_ig
            result["refresh_error"] = err_msg
            if is_ig:
                prev_health = read_health_status(user_root=user_root)
                write_health_status(
                    user_root=user_root,
                    ok=False,
                    auth_status="invalid_grant",
                    invalid_grant=True,
                    last_error=err_msg,
                    sources_summary=prev_health.get("sources_summary") or [],
                    totals=prev_health.get("totals") or {},
                )
                result["relogin_command"] = "python tools/drive_mirror.py auth-login"
                result["message"] = (
                    "Refresh token revocato o scaduto (`invalid_grant`). "
                    "Riesegui il login standalone con: python tools/drive_mirror.py auth-login"
                )
            else:
                result["message"] = f"Verifica refresh fallita: {err_msg}"

    return result


def inspect_drive_auth_offline(user_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Ispeziona 100% offline lo stato dell'autenticazione Google Drive (CLI `gdrive` + token OAuth).
    Mantiene il formato Fase 2 + campo `standalone` di Fase 2B.
    NON legge né espone mai i valori di access_token, refresh_token o client_secret.
    """
    gdrive_bin = shutil.which("gdrive")
    standalone = inspect_standalone_auth(user_root=user_root, verify_refresh=False)
    oauth_info = {
        "token_found": standalone["token_found"],
        "token_file": standalone["token_file"],
        "has_drive_scope": standalone["has_drive_scope"],
        "has_refresh_token": standalone["has_refresh_token"],
        "has_access_token": standalone["has_access_token"],
        "independent_from_antigravity": standalone["independent_from_antigravity"],
        "location_type": standalone["location_type"],
    }
    return {
        "gdrive_cli_available": bool(gdrive_bin),
        "gdrive_cli_path": gdrive_bin,
        "remote_ready_via_gdrive_cli": standalone["remote_ready_via_gdrive_cli"],
        "recommended_pmi_mode": standalone["recommended_pmi_mode"],
        "oauth": oauth_info,
        "standalone": {
            "independent_from_antigravity": standalone["independent_from_antigravity"],
            "token_file": standalone["token_file"],
            "location_type": standalone["location_type"],
            "notes": standalone["notes"],
        },
    }


def _find_client_secret_file(
    explicit_path: Optional[str] = None,
    user_root: Optional[Path] = None,
) -> Optional[Path]:
    if explicit_path:
        p = Path(explicit_path).expanduser()
        return p if p.is_file() else None
    candidates = [
        wp.get_oauth_dir() / "client_secret.json",
        wp.get_user_config_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / "client_secret.json",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _parse_client_secret_json(path: Path) -> Dict[str, str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"client_secret.json non valido: {path}")
    section = raw.get("installed") or raw.get("web") or raw
    if not isinstance(section, dict):
        raise ValueError(f"Struttura OAuth non valida in: {path}")
    client_id = str(section.get("client_id") or "").strip()
    client_secret = str(section.get("client_secret") or "").strip()
    auth_uri = str(section.get("auth_uri") or GOOGLE_OAUTH_AUTH_URI).strip() or GOOGLE_OAUTH_AUTH_URI
    token_uri = str(section.get("token_uri") or GOOGLE_OAUTH_TOKEN_URI).strip() or GOOGLE_OAUTH_TOKEN_URI
    if not client_id or not client_secret:
        raise ValueError(f"client_id o client_secret mancanti in: {path}")
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": auth_uri,
        "token_uri": token_uri,
    }


def _find_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_oauth_auth_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    auth_uri: str = GOOGLE_OAUTH_AUTH_URI,
    scope: str = GOOGLE_DRIVE_SCOPE,
) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scope,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"{auth_uri}?{urllib.parse.urlencode(params)}"


def cmd_auth_login(
    user_root: Optional[Path] = None,
    client_secret_arg: Optional[str] = None,
    out_token_arg: Optional[str] = None,
    timeout: int = 300,
    dry_run: bool = False,
    no_browser: bool = False,
    json_mode: bool = False,
) -> Dict[str, Any]:
    """
    Flusso OAuth2 Installed App standalone (`http://127.0.0.1:<porta_libera>`, scope `drive`,
    `access_type=offline`, `prompt=consent`).
    Con `dry_run=True` non avvia server né browser e restituisce `auth_url`, `client_secret_found`,
    `target_token_path`.
    """
    target_token_path = (
        Path(out_token_arg).expanduser().resolve()
        if out_token_arg
        else (wp.get_user_config_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / "gdrive_token.json")
    )
    cs_path = _find_client_secret_file(explicit_path=client_secret_arg, user_root=user_root)
    client_secret_found = cs_path is not None

    if dry_run:
        auth_url: Optional[str] = None
        port = _find_free_local_port()
        redirect_uri = f"http://127.0.0.1:{port}"
        parse_error: Optional[str] = None
        if cs_path is not None:
            try:
                cs = _parse_client_secret_json(cs_path)
                state = secrets.token_urlsafe(24)
                auth_url = _build_oauth_auth_url(
                    client_id=cs["client_id"],
                    redirect_uri=redirect_uri,
                    state=state,
                    auth_uri=cs["auth_uri"],
                    scope=GOOGLE_DRIVE_SCOPE,
                )
            except Exception as exc:
                parse_error = str(exc)

        res: Dict[str, Any] = {
            "ok": True,
            "dry_run": True,
            "action": "auth-login",
            "client_secret_found": client_secret_found,
            "client_secret_path": str(cs_path) if cs_path else None,
            "target_token_path": str(target_token_path),
            "redirect_uri": redirect_uri,
            "scope": GOOGLE_DRIVE_SCOPE,
            "auth_url": auth_url,
            "message": (
                "Dry-run auth-login: nessun server avviato né browser aperto."
                if client_secret_found
                else "Dry-run auth-login: client_secret.json non trovato (posizionalo in <USER_ROOT>/config/client_secret.json o <ENGINE_ROOT>/client_secret.json)."
            ),
        }
        if parse_error:
            res["warning"] = parse_error
        return res

    if cs_path is None:
        raise FileNotFoundError(
            "File client_secret.json non trovato. Passa --client-secret <path> oppure posizionalo in "
            f"{wp.get_user_config_dir(user_root=user_root, engine_root=_ENGINE_ROOT) / 'client_secret.json'} "
            f"o {_ENGINE_ROOT / 'client_secret.json'}."
        )

    cs = _parse_client_secret_json(cs_path)
    state = secrets.token_urlsafe(24)
    callback_result: Dict[str, Any] = {"code": None, "error": None, "state": None}
    done_event = threading.Event()

    class _OAuthCallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            callback_result["code"] = (qs.get("code") or [None])[0]
            callback_result["error"] = (qs.get("error") or [None])[0]
            callback_result["state"] = (qs.get("state") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if callback_result["code"] and not callback_result["error"]:
                body_html = (
                    "<html><body style='font-family:sans-serif;padding:24px'>"
                    "<h2>Autenticazione Google Drive completata</h2>"
                    "<p>Puoi chiudere questa finestra e tornare al Back-Office.</p>"
                    "</body></html>"
                )
            else:
                body_html = (
                    "<html><body style='font-family:sans-serif;padding:24px'>"
                    "<h2>Autenticazione non completata</h2>"
                    "<p>Controlla il terminale per i dettagli.</p>"
                    "</body></html>"
                )
            self.wfile.write(body_html.encode("utf-8"))
            done_event.set()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _OAuthCallbackHandler)
    port = int(server.server_address[1])
    redirect_uri = f"http://127.0.0.1:{port}"
    auth_url = _build_oauth_auth_url(
        client_id=cs["client_id"],
        redirect_uri=redirect_uri,
        state=state,
        auth_uri=cs["auth_uri"],
        scope=GOOGLE_DRIVE_SCOPE,
    )

    server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    server_thread.start()

    try:
        out_stream = sys.stderr if json_mode else sys.stdout
        print(f"Apri questo URL nel browser per autorizzare Google Drive:\n{auth_url}", file=out_stream, flush=True)
        if not no_browser:
            try:
                webbrowser.open(auth_url)
            except Exception:
                pass

        wait_sec = max(5, int(timeout))
        if not done_event.wait(timeout=wait_sec):
            raise TimeoutError(f"Timeout ({wait_sec}s) in attesa del callback OAuth su {redirect_uri}.")
    finally:
        server.shutdown()
        server.server_close()

    if callback_result["error"]:
        raise RuntimeError(f"Autorizzazione OAuth rifiutata o fallita: {callback_result['error']}")
    if callback_result["state"] != state:
        raise RuntimeError("Validazione CSRF `state` OAuth fallita.")
    auth_code = str(callback_result["code"] or "").strip()
    if not auth_code:
        raise RuntimeError("Codice OAuth mancante nel callback.")

    # Scambia code -> access_token + refresh_token
    exchange_body = urllib.parse.urlencode({
        "code": auth_code,
        "client_id": cs["client_id"],
        "client_secret": cs["client_secret"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request(
        cs["token_uri"],
        data=exchange_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        tok_payload = json.loads(resp.read().decode("utf-8"))

    access_token = str(tok_payload.get("access_token") or "").strip()
    refresh_token = str(tok_payload.get("refresh_token") or "").strip()
    if not access_token:
        raise RuntimeError("Risposta Google OAuth priva di access_token.")

    expires_in = tok_payload.get("expires_in")
    expiry_iso = (
        (datetime.now(timezone.utc) + timedelta(seconds=int(expires_in))).isoformat()
        if isinstance(expires_in, (int, float)) and expires_in > 0
        else None
    )
    scope_str = str(tok_payload.get("scope") or GOOGLE_DRIVE_SCOPE)
    token_data = {
        "token_uri": cs["token_uri"],
        "client_id": cs["client_id"],
        "client_secret": cs["client_secret"],
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": str(tok_payload.get("token_type") or "Bearer"),
        "scope": scope_str,
        "scopes": scope_str.split(),
        "expires_in": expires_in,
        "expiry": expiry_iso,
        "obtained_at": _now_iso(),
    }
    _atomic_write_json(target_token_path, token_data, restrict_permissions=True)

    return {
        "ok": True,
        "dry_run": False,
        "action": "auth-login",
        "target_token_path": str(target_token_path),
        "has_refresh_token": bool(refresh_token),
        "has_drive_scope": "drive" in scope_str.lower(),
        "independent_from_antigravity": not _is_plugin_token_path(target_token_path) and bool(refresh_token),
        "expiry": expiry_iso,
        "message": f"Token OAuth standalone salvato in {target_token_path}.",
    }


def _acquire_drive_access_token(user_root: Optional[Path] = None) -> Optional[str]:
    """
    Ottiene un access token OAuth valido per Drive API v3 con priorità ai token standalone.
    Solleva `InvalidGrantError` se il refresh token è revocato/scaduto (`invalid_grant`).
    Da chiamare SOLO quando è necessaria rete.
    """
    saw_invalid_grant: Optional[str] = None
    for path, _loc_type in _oauth_candidate_entries(user_root=user_root):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        fields = _extract_token_fields(data)
        if fields["scopes_str"] and not fields["has_drive_scope"]:
            continue

        if fields["refresh_token"] and fields["client_id"] and fields["client_secret"]:
            ref = _refresh_google_token_detailed(
                fields["client_id"],
                fields["client_secret"],
                fields["refresh_token"],
                token_uri=fields["token_uri"],
                timeout=10,
            )
            if ref.get("ok") and ref.get("access_token"):
                try:
                    _update_token_file_access_token(
                        path,
                        str(ref["access_token"]),
                        expires_in=ref.get("expires_in"),
                    )
                except Exception:
                    pass
                return str(ref["access_token"])
            if ref.get("invalid_grant"):
                saw_invalid_grant = f"invalid_grant su {path}: {ref.get('error_description', '')}"
                continue

        if fields["access_token"]:
            return fields["access_token"]

    if saw_invalid_grant:
        raise InvalidGrantError(
            f"{saw_invalid_grant}. Riesegui il login standalone con: python tools/drive_mirror.py auth-login"
        )
    return cred_mgr._find_drive_oauth_token()


# ============================================================================
# DRIVE CLIENT ASTRAZIONE (MOCKABILE PER TEST UNITARI) & REST IMPLEMENTATION
# ============================================================================

def _parse_iso_mtime(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return 0.0
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except Exception:
        return 0.0


def _drive_list_folder_detailed(token: str, folder_id: str, page_size: int = 200) -> List[Dict[str, Any]]:
    q = f"'{cred_mgr._escape_drive_q(folder_id)}' in parents and trashed = false"
    all_items: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        params: Dict[str, Any] = {
            "q": q,
            "pageSize": page_size,
            "fields": "nextPageToken, files(id,name,mimeType,size,modifiedTime,sha256Checksum,md5Checksum)",
        }
        if page_token:
            params["pageToken"] = page_token
        url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(params)
        res = json.loads(cred_mgr._drive_rest_request(url, token).decode("utf-8"))
        all_items.extend(res.get("files") or [])
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return all_items


def _drive_list_recursive(
    token: str,
    root_folder_id: str,
    prefix: str = "",
) -> Dict[str, Dict[str, Any]]:
    """Lista ricorsivamente i file sotto `root_folder_id` (solo lettura)."""
    entries: Dict[str, Dict[str, Any]] = {}
    items = _drive_list_folder_detailed(token, root_folder_id)
    for item in items:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        rel = _normalize_rel_path(f"{prefix}/{name}" if prefix else name)
        mime = str(item.get("mimeType") or "")
        if mime == "application/vnd.google-apps.folder":
            blocked, _ = is_blocked_path(Path(rel))
            if blocked:
                continue
            sub = _drive_list_recursive(token, str(item["id"]), prefix=rel)
            entries.update(sub)
        else:
            if mime.startswith("application/vnd.google-apps."):
                continue
            entries[rel] = {
                "rel_path": rel,
                "id": str(item.get("id") or ""),
                "drive_file_id": str(item.get("id") or ""),
                "sha256": str(item.get("sha256Checksum") or "").lower(),
                "md5": str(item.get("md5Checksum") or "").lower(),
                "md5Checksum": str(item.get("md5Checksum") or "").lower(),
                "size": int(item.get("size") or 0),
                "mtime": _parse_iso_mtime(item.get("modifiedTime")),
                "modifiedTime": str(item.get("modifiedTime") or ""),
                "modified_time": str(item.get("modifiedTime") or ""),
                "mime_type": mime,
            }
    return entries


def _drive_ensure_folder_path(
    token: str,
    root_folder_id: str,
    rel_dir_parts: Tuple[str, ...],
    folder_cache: Dict[Tuple[str, ...], str],
) -> str:
    """Risolve o crea su Drive la catena di sottocartelle relativa a `root_folder_id`."""
    current_id = root_folder_id
    built: Tuple[str, ...] = ()
    for part in rel_dir_parts:
        built = built + (part,)
        if built in folder_cache:
            current_id = folder_cache[built]
            continue
        found = cred_mgr._drive_rest_find_folder(token, part, parent_id=current_id)
        if not found:
            found = cred_mgr._drive_rest_create_folder(token, part, parent_id=current_id)
        folder_cache[built] = found
        current_id = found
    return current_id


class DriveClient:
    """Interfaccia pluggabile per Google Drive API v3 / CLI `gdrive` (consente mock/DI nei test senza rete)."""

    backend_name: str = "drive_client"

    def list_recursive(self, root_folder_id: str) -> Dict[str, Dict[str, Any]]:
        raise NotImplementedError

    def list_files_recursive(self, root_folder_id: str) -> Dict[str, Dict[str, Any]]:
        """Alias compatibile di `list_recursive`."""
        return self.list_recursive(root_folder_id)

    def find_folder(self, folder_name: str, parent_id: Optional[str] = None) -> Optional[str]:
        raise NotImplementedError

    def create_folder(self, folder_name: str, parent_id: Optional[str] = None) -> str:
        raise NotImplementedError

    def ensure_folder_path(
        self,
        root_folder_id: str,
        rel_dir_parts: Tuple[str, ...],
        folder_cache: Optional[Dict[Tuple[str, ...], str]] = None,
    ) -> str:
        cache = folder_cache if folder_cache is not None else {}
        current_id = root_folder_id
        built: Tuple[str, ...] = ()
        for part in rel_dir_parts:
            built = built + (part,)
            if built in cache:
                current_id = cache[built]
                continue
            found = self.find_folder(part, parent_id=current_id)
            if not found:
                found = self.create_folder(part, parent_id=current_id)
            cache[built] = found
            current_id = found
        return current_id

    def upload_file(
        self,
        folder_id: str,
        local_file: Path,
        *,
        filename: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> str:
        raise NotImplementedError

    def download_file(self, file_id: str, dest_file: Path) -> None:
        raise NotImplementedError


class GoogleDriveRestClient(DriveClient):
    """Implementazione reale basata su `tools/credentials_manager.py` + Drive REST v3."""

    backend_name: str = "google_drive_api"

    def __init__(self, token: str):
        self.token = token

    def list_recursive(self, root_folder_id: str) -> Dict[str, Dict[str, Any]]:
        return _drive_list_recursive(self.token, root_folder_id)

    def find_folder(self, folder_name: str, parent_id: Optional[str] = None) -> Optional[str]:
        return cred_mgr._drive_rest_find_folder(self.token, folder_name, parent_id=parent_id)

    def create_folder(self, folder_name: str, parent_id: Optional[str] = None) -> str:
        return cred_mgr._drive_rest_create_folder(self.token, folder_name, parent_id=parent_id)

    def ensure_folder_path(
        self,
        root_folder_id: str,
        rel_dir_parts: Tuple[str, ...],
        folder_cache: Optional[Dict[Tuple[str, ...], str]] = None,
    ) -> str:
        cache = folder_cache if folder_cache is not None else {}
        return _drive_ensure_folder_path(self.token, root_folder_id, rel_dir_parts, cache)

    def upload_file(
        self,
        folder_id: str,
        local_file: Path,
        *,
        filename: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> str:
        return cred_mgr._drive_rest_upload_to_folder(
            self.token,
            folder_id,
            local_file,
            mime_type=mime_type,
            filename=filename,
        )

    def download_file(self, file_id: str, dest_file: Path) -> None:
        cred_mgr._drive_rest_download_file_id(self.token, file_id, dest_file)


class GDriveCliClient(DriveClient):
    """
    Implementazione `DriveClient` Zero-GCP basata sulla CLI `gdrive` del plugin Antigravity
    (ideale per VM Linux remota senza `client_secret.json` né Google Cloud Console).
    """

    backend_name: str = "gdrive_cli"
    DEFAULT_TIMEOUT: int = 30

    def __init__(self, gdrive_bin: Optional[str] = None, timeout: int = DEFAULT_TIMEOUT):
        resolved = gdrive_bin or shutil.which("gdrive")
        if not resolved:
            raise FileNotFoundError(
                "CLI 'gdrive' non trovata nel PATH. Collega il plugin 'gdrive' di Antigravity "
                "oppure configura un token OAuth standalone con `python tools/drive_mirror.py auth-login`."
            )
        self.gdrive_bin = str(resolved)
        self.timeout = max(1, int(timeout))

    def _run_cli(self, args: Sequence[str]) -> str:
        cmd = [self.gdrive_bin, *[str(a) for a in args]]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
            env=cred_mgr._gdrive_subprocess_env(),
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            sub_lbl = " ".join(str(a) for a in args[:2])
            raise RuntimeError(f"gdrive {sub_lbl} fallito (rc={proc.returncode}): {detail}")
        return proc.stdout or ""

    @staticmethod
    def _safe_int(value: Any, default: int = 0) -> int:
        try:
            if value is None or value == "":
                return default
            return int(value)
        except (TypeError, ValueError):
            return default

    def _list_folder_items(self, folder_id: str) -> List[Dict[str, Any]]:
        stdout = self._run_cli(["readonly", "ls", folder_id, "--max", "0", "--json"])
        return cred_mgr._parse_gdrive_json_items(stdout)

    def _list_recursive_inner(self, root_folder_id: str, prefix: str = "") -> Dict[str, Dict[str, Any]]:
        entries: Dict[str, Dict[str, Any]] = {}
        items = self._list_folder_items(root_folder_id)
        for item in items:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            rel = _normalize_rel_path(f"{prefix}/{name}" if prefix else name)
            mime = str(item.get("mimeType") or item.get("mime_type") or "")
            is_folder = (
                mime == "application/vnd.google-apps.folder"
                or bool(item.get("is_folder"))
                or str(item.get("type") or "").strip().lower() == "folder"
            )
            if is_folder:
                blocked, _ = is_blocked_path(Path(rel))
                if blocked:
                    continue
                sub_id = str(item.get("id") or "").strip()
                if sub_id:
                    entries.update(self._list_recursive_inner(sub_id, prefix=rel))
                continue

            if mime.startswith("application/vnd.google-apps."):
                continue

            fid = str(item.get("id") or "").strip()
            sha256_val = str(
                item.get("sha256Checksum") or item.get("sha256_checksum") or item.get("sha256") or ""
            ).lower()
            md5_val = str(
                item.get("md5Checksum") or item.get("md5_checksum") or item.get("md5") or ""
            ).lower()
            mod_time = str(item.get("modifiedTime") or item.get("modified_time") or "")
            entries[rel] = {
                "rel_path": rel,
                "id": fid,
                "drive_file_id": fid,
                "sha256": sha256_val,
                "md5": md5_val,
                "md5Checksum": md5_val,
                "size": self._safe_int(item.get("size"), 0),
                "mtime": _parse_iso_mtime(mod_time),
                "modifiedTime": mod_time,
                "modified_time": mod_time,
                "mime_type": mime,
            }
        return entries

    def list_recursive(self, root_folder_id: str) -> Dict[str, Dict[str, Any]]:
        return self._list_recursive_inner(root_folder_id, prefix="")

    def find_folder(self, folder_name: str, parent_id: Optional[str] = None) -> Optional[str]:
        args: List[str] = [
            "readonly",
            "search",
            "--name-exact",
            folder_name,
            "--type",
            "folder",
        ]
        if parent_id:
            args.extend(["--parent-id", parent_id])
        args.append("--json")
        stdout = self._run_cli(args)
        items = cred_mgr._parse_gdrive_json_items(stdout)
        if not items:
            return None
        return str(items[0].get("id") or "").strip() or None

    def _find_file_in_folder(self, folder_id: str, filename: str) -> Optional[str]:
        stdout = self._run_cli([
            "readonly",
            "search",
            "--name-exact",
            filename,
            "--parent-id",
            folder_id,
            "--json",
        ])
        items = cred_mgr._parse_gdrive_json_items(stdout)
        for item in items:
            mime = str(item.get("mimeType") or item.get("mime_type") or "")
            if mime == "application/vnd.google-apps.folder":
                continue
            fid = str(item.get("id") or "").strip()
            if fid:
                return fid
        return None

    def create_folder(self, folder_name: str, parent_id: Optional[str] = None) -> str:
        args: List[str] = ["mutate", "mkdir", folder_name]
        if parent_id:
            args.extend(["--parent", parent_id])
        args.append("--json")
        stdout = self._run_cli(args)
        items = cred_mgr._parse_gdrive_json_items(stdout)
        folder_id = str(items[0].get("id") or "").strip() if items else ""
        if not folder_id:
            folder_id = self.find_folder(folder_name, parent_id=parent_id) or ""
        if not folder_id:
            raise RuntimeError(f"Impossibile risolvere l'ID della cartella '{folder_name}' appena creata via gdrive CLI.")
        return folder_id

    def download_file(self, file_id: str, dest_file: Path) -> None:
        dest = Path(dest_file)
        dest.parent.mkdir(parents=True, exist_ok=True)
        self._run_cli(["readonly", "download", file_id, "--out", str(dest)])
        if not dest.is_file():
            raise RuntimeError(f"gdrive readonly download completato ma file destinazione mancante: {dest}")

    def upload_file(
        self,
        folder_id: str,
        local_file: Path,
        *,
        filename: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> str:
        src = Path(local_file)
        target_name = str(filename or src.name).strip() or src.name
        existing_id = self._find_file_in_folder(folder_id, target_name)

        if existing_id:
            args: List[str] = ["mutate", "update", existing_id, str(src)]
            if mime_type:
                args.extend(["--mime-type", mime_type])
            args.append("--json")
            stdout = self._run_cli(args)
            items = cred_mgr._parse_gdrive_json_items(stdout)
            updated_id = str(items[0].get("id") or "").strip() if items else ""
            return updated_id or existing_id

        tmp_stage_dir: Optional[Path] = None
        upload_src = src
        try:
            if target_name != src.name:
                tmp_stage_dir = Path(tempfile.mkdtemp(prefix="bo_gdrive_cli_up_"))
                upload_src = tmp_stage_dir / target_name
                shutil.copy2(src, upload_src)

            args = ["mutate", "upload", str(upload_src), "--parent", folder_id]
            if mime_type:
                args.extend(["--mime-type", mime_type])
            args.append("--json")
            stdout = self._run_cli(args)
            items = cred_mgr._parse_gdrive_json_items(stdout)
            created_id = str(items[0].get("id") or "").strip() if items else ""
            if not created_id:
                created_id = self._find_file_in_folder(folder_id, target_name) or ""
            if not created_id:
                raise RuntimeError(
                    f"Upload via gdrive CLI completato per '{target_name}' ma impossibile risolvere drive_file_id."
                )
            return created_id
        finally:
            if tmp_stage_dir is not None:
                shutil.rmtree(tmp_stage_dir, ignore_errors=True)


def _get_drive_backend_preference() -> str:
    raw = os.environ.get("BACKOFFICE_DRIVE_BACKEND", "auto").strip().lower()
    pref = raw or "auto"
    if pref not in ("auto", "rest", "cli"):
        raise ValueError(
            f"Valore BACKOFFICE_DRIVE_BACKEND non valido: '{raw}' (attesi: auto, rest, cli)."
        )
    return pref


def _missing_drive_backend_message(context: str = "") -> str:
    pref = _get_drive_backend_preference()
    prefix = f"Impossibile eseguire {context}: " if context else ""
    if pref == "cli":
        return (
            f"{prefix}backend Google Drive forzato su 'cli' (BACKOFFICE_DRIVE_BACKEND=cli) ma la CLI 'gdrive' "
            "non è presente nel PATH. Collega il plugin 'gdrive' di Antigravity oppure reimposta BACKOFFICE_DRIVE_BACKEND=auto."
        )
    if pref == "rest":
        return (
            f"{prefix}backend Google Drive forzato su 'rest' (BACKOFFICE_DRIVE_BACKEND=rest) ma nessun token OAuth "
            "con scope 'drive' è disponibile. Esegui `python tools/drive_mirror.py auth-login` "
            "oppure reimposta BACKOFFICE_DRIVE_BACKEND=auto per abilitare il fallback Zero-GCP via plugin 'gdrive'."
        )
    return (
        f"{prefix}nessun backend Google Drive disponibile (né token OAuth con scope 'drive', né CLI 'gdrive' nel PATH). "
        "Scegli una delle due vie: "
        "(1) Zero-GCP (consigliata per VM Linux / Percorso Standard PMI): collega il plugin 'gdrive' in Antigravity; "
        "(2) OAuth standalone: esegui `python tools/drive_mirror.py auth-login`."
    )


def _resolve_drive_client(
    user_root: Optional[Path],
    drive_client: Optional[DriveClient] = None,
    *,
    backend: Optional[str] = None,
) -> Optional[DriveClient]:
    """
    Risolve il `DriveClient` attivo secondo `BACKOFFICE_DRIVE_BACKEND=auto|rest|cli`:
    - `auto` (default): Priorità 1 `GoogleDriveRestClient` (token OAuth con scope `drive`);
      Priorità 2 fallback automatico Zero-GCP `GDriveCliClient` se `shutil.which("gdrive")` è nel PATH.
    - `rest`: solo `GoogleDriveRestClient`.
    - `cli`: solo `GDriveCliClient`.
    """
    if drive_client is not None:
        return drive_client

    pref = (backend.strip().lower() if isinstance(backend, str) and backend.strip() else _get_drive_backend_preference())
    if pref not in ("auto", "rest", "cli"):
        raise ValueError(f"Backend Google Drive non valido: '{pref}' (attesi: auto, rest, cli).")

    if pref in ("auto", "rest"):
        token = _acquire_drive_access_token(user_root=user_root)
        if token:
            return GoogleDriveRestClient(token)

    if pref in ("auto", "cli"):
        gdrive_bin = shutil.which("gdrive")
        if gdrive_bin:
            return GDriveCliClient(gdrive_bin=gdrive_bin)

    return None


_build_drive_client = _resolve_drive_client


def create_or_find_remote_folder(
    folder_name: str,
    user_root: Optional[Path] = None,
    dry_run: bool = True,
    *,
    parent_id: Optional[str] = None,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    """
    Helper riusabile (es. da `drive_mirror_setup.py`) per cercare o creare una cartella su Drive.
    Con `dry_run=True` non effettua alcuna chiamata/scrittura su Drive.
    """
    clean_name = str(folder_name or "").strip()
    if not clean_name:
        raise ValueError("Il nome della cartella remota non può essere vuoto.")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "folder_name": clean_name,
            "remote_folder_id": "",
            "created": False,
            "message": "Dry-run: nessuna operazione eseguita su Google Drive.",
        }

    client = _resolve_drive_client(user_root=user_root, drive_client=drive_client)
    if client is None:
        raise RuntimeError(_missing_drive_backend_message("create_or_find_remote_folder"))

    existing_id = client.find_folder(clean_name, parent_id=parent_id)
    if existing_id:
        return {
            "ok": True,
            "dry_run": False,
            "folder_name": clean_name,
            "remote_folder_id": existing_id,
            "created": False,
        }

    created_id = client.create_folder(clean_name, parent_id=parent_id)
    return {
        "ok": True,
        "dry_run": False,
        "folder_name": clean_name,
        "remote_folder_id": created_id,
        "created": True,
    }


# ============================================================================
# SCANSIONE LOCALE & CARICAMENTO MANIFEST REMOTO
# ============================================================================

def scan_local_directory_detailed(
    local_dir: Path,
    *,
    max_file_mb: float = DEFAULT_MAX_FILE_MB,
    extensions_profile: str = "office",
    allowed_extensions: Optional[List[str]] = None,
    include_sqlite: bool = False,
) -> Dict[str, Any]:
    """
    Scansiona `local_dir` applicando `evaluate_file_eligibility` (blocklist anti-segreti,
    `max_file_mb`, `extensions_profile`, `include_sqlite`).
    """
    base = Path(local_dir).expanduser().resolve()
    if not base.exists() or not base.is_dir():
        raise NotADirectoryError(f"Directory locale non valida o inesistente: {base}")

    files_map: Dict[str, Dict[str, Any]] = {}
    skipped_blocked: List[Dict[str, Any]] = []
    skipped_too_large: List[Dict[str, Any]] = []
    skipped_extension: List[Dict[str, Any]] = []
    skipped_sqlite: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []

    for root, dirs, files in os.walk(base):
        root_p = Path(root)
        allowed_dirs: List[str] = []
        for dname in sorted(dirs):
            d_rel = (root_p / dname).relative_to(base)
            blocked, reason = is_blocked_path(d_rel)
            if blocked:
                item = {
                    "rel_path": _normalize_rel_path(d_rel),
                    "category": "skipped_blocked",
                    "reason": reason,
                }
                skipped_blocked.append(item)
                excluded.append(item)
            else:
                allowed_dirs.append(dname)
        dirs[:] = allowed_dirs

        for fname in sorted(files):
            file_p = root_p / fname
            rel_p = file_p.relative_to(base)
            rel_str = _normalize_rel_path(rel_p)

            eligible, category, reason = evaluate_file_eligibility(
                file_p,
                rel_str,
                max_file_mb=max_file_mb,
                extensions_profile=extensions_profile,
                allowed_extensions=allowed_extensions,
                include_sqlite=include_sqlite,
            )
            if not eligible:
                rec: Dict[str, Any] = {
                    "rel_path": rel_str,
                    "category": category,
                    "reason": reason,
                }
                try:
                    rec["size"] = file_p.stat().st_size
                except OSError:
                    pass
                excluded.append(rec)
                if category == "skipped_blocked":
                    skipped_blocked.append(rec)
                elif category == "skipped_too_large":
                    skipped_too_large.append(rec)
                elif category == "skipped_extension":
                    skipped_extension.append(rec)
                elif category == "skipped_sqlite":
                    skipped_sqlite.append(rec)
                else:
                    skipped_blocked.append(rec)
                continue

            sqlite_flag = is_sqlite_file(file_p)
            st = file_p.stat()
            if sqlite_flag:
                with sqlite_atomic_snapshot(file_p) as snap_p:
                    sha256_hex, md5_hex = compute_file_hashes(snap_p)
                    snap_size = snap_p.stat().st_size
                files_map[rel_str] = {
                    "rel_path": rel_str,
                    "abs_path": str(file_p),
                    "sha256": sha256_hex,
                    "md5": md5_hex,
                    "size": snap_size,
                    "mtime": st.st_mtime,
                    "is_sqlite": True,
                }
            else:
                sha256_hex, md5_hex = compute_file_hashes(file_p)
                files_map[rel_str] = {
                    "rel_path": rel_str,
                    "abs_path": str(file_p),
                    "sha256": sha256_hex,
                    "md5": md5_hex,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "is_sqlite": False,
                }

    return {
        "files": files_map,
        "skipped_blocked": skipped_blocked,
        "skipped_too_large": skipped_too_large,
        "skipped_extension": skipped_extension,
        "skipped_sqlite": skipped_sqlite,
        "excluded": excluded,
    }


def scan_local_directory(
    local_dir: Path,
    include_sqlite: bool = False,
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, str]], List[Dict[str, str]]]:
    """
    Wrapper retrocompatibile Fase 2: restituisce `(files_map, skipped_security, skipped_sqlite)`
    con `extensions_profile="all"` e nessun limite di dimensione per non rompere chiamanti legacy.
    """
    res = scan_local_directory_detailed(
        local_dir,
        max_file_mb=0,
        extensions_profile="all",
        include_sqlite=include_sqlite,
    )
    sec = [{"rel_path": x["rel_path"], "reason": x["reason"]} for x in res["skipped_blocked"]]
    sq = [{"rel_path": x["rel_path"], "reason": x["reason"]} for x in res["skipped_sqlite"]]
    return res["files"], sec, sq


def load_remote_manifest_file(manifest_path: Path) -> Dict[str, Dict[str, Any]]:
    """Carica un manifest remoto offline (JSON) per test/pianificazione dry-run."""
    p = Path(manifest_path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Manifest remoto non trovato: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))

    out: Dict[str, Dict[str, Any]] = {}

    def _normalize_entry(rel_key: str, meta: Dict[str, Any]) -> None:
        rel = _normalize_rel_path(rel_key)
        if not rel:
            return
        fid = str(meta.get("drive_file_id") or meta.get("id") or "")
        md5_val = str(meta.get("md5") or meta.get("md5Checksum") or "").lower()
        mod_val = str(meta.get("modified_time") or meta.get("modifiedTime") or "")
        out[rel] = {
            "rel_path": rel,
            "id": fid,
            "drive_file_id": fid,
            "sha256": str(meta.get("sha256") or meta.get("sha256Checksum") or "").lower(),
            "md5": md5_val,
            "md5Checksum": md5_val,
            "size": int(meta.get("size") or 0),
            "mtime": _parse_iso_mtime(meta.get("mtime") or meta.get("modifiedTime")),
            "modified_time": mod_val,
            "modifiedTime": mod_val,
        }

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                rel_k = item.get("rel_path") or item.get("path") or item.get("name") or ""
                _normalize_entry(str(rel_k), item)
        return out

    if isinstance(raw, dict):
        if "files" in raw:
            files_val = raw["files"]
            if isinstance(files_val, dict):
                for rel_k, meta in files_val.items():
                    if isinstance(meta, dict):
                        _normalize_entry(str(rel_k), meta)
                return out
            if isinstance(files_val, list):
                for item in files_val:
                    if isinstance(item, dict):
                        rel_k = item.get("rel_path") or item.get("path") or item.get("name") or ""
                        _normalize_entry(str(rel_k), item)
                return out

        for rel_k, meta in raw.items():
            if rel_k in ("schema_version", "generated_at", "remote_folder_id"):
                continue
            if isinstance(meta, dict):
                _normalize_entry(str(rel_k), meta)

    return out


# ============================================================================
# CALCOLO PIANO DI SINCRONIZZAZIONE (DIFF ENGINE)
# ============================================================================

def _same_content(local_item: Dict[str, Any], remote_item: Dict[str, Any]) -> bool:
    l_sha = str(local_item.get("sha256") or "").lower()
    r_sha = str(remote_item.get("sha256") or "").lower()
    if l_sha and r_sha:
        return l_sha == r_sha

    l_md5 = str(local_item.get("md5") or "").lower()
    r_md5 = str(remote_item.get("md5") or remote_item.get("md5Checksum") or "").lower()
    if l_md5 and r_md5:
        return l_md5 == r_md5

    l_size = int(local_item.get("size") or 0)
    r_size = int(remote_item.get("size") or 0)
    l_mtime = float(local_item.get("mtime") or 0.0)
    r_mtime = float(remote_item.get("mtime") or 0.0)
    if l_size == r_size and r_mtime > 0 and abs(l_mtime - r_mtime) <= 2.0:
        return True
    return False


def _local_changed_vs_state(local_item: Dict[str, Any], prev_item: Optional[Dict[str, Any]]) -> bool:
    if prev_item is None:
        return True
    p_sha = str(prev_item.get("sha256") or "").lower()
    l_sha = str(local_item.get("sha256") or "").lower()
    if p_sha and l_sha:
        return l_sha != p_sha
    return (
        int(local_item.get("size") or 0) != int(prev_item.get("size") or 0)
        or abs(float(local_item.get("mtime") or 0.0) - float(prev_item.get("mtime") or 0.0)) > 2.0
    )


def _remote_changed_vs_state(remote_item: Dict[str, Any], prev_item: Optional[Dict[str, Any]]) -> bool:
    if prev_item is None:
        return True
    p_sha = str(prev_item.get("sha256") or "").lower()
    r_sha = str(remote_item.get("sha256") or "").lower()
    if p_sha and r_sha:
        return r_sha != p_sha
    p_md5 = str(prev_item.get("md5") or "").lower()
    r_md5 = str(remote_item.get("md5") or remote_item.get("md5Checksum") or "").lower()
    if p_md5 and r_md5:
        return r_md5 != p_md5
    r_mtime = float(remote_item.get("mtime") or 0.0)
    p_mtime = float(prev_item.get("remote_mtime") or prev_item.get("mtime") or 0.0)
    if int(remote_item.get("size") or 0) != int(prev_item.get("size") or 0):
        return True
    if r_mtime > 0 and p_mtime > 0 and abs(r_mtime - p_mtime) > 2.0:
        return True
    return False


def compute_sync_plan(
    local_files: Dict[str, Dict[str, Any]],
    remote_files: Dict[str, Dict[str, Any]],
    prev_state: Dict[str, Dict[str, Any]],
    direction: str = "both",
    skipped_security: Optional[List[Dict[str, Any]]] = None,
    skipped_sqlite: Optional[List[Dict[str, Any]]] = None,
    skipped_too_large: Optional[List[Dict[str, Any]]] = None,
    skipped_extension: Optional[List[Dict[str, Any]]] = None,
    excluded: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Calcola il piano dry-run classificando ogni percorso in:
      `upload`, `download`, `conflict`, `unchanged`, `skipped_blocked` (= `skipped_security`),
      `skipped_too_large`, `skipped_extension`, `skipped_sqlite` e `excluded[]`.
    """
    if direction not in ("up", "down", "both"):
        raise ValueError(f"Direzione non valida: {direction} (attesi: up, down, both)")

    sec_list: List[Dict[str, Any]] = [dict(x) for x in (skipped_security or [])]
    sqlite_list: List[Dict[str, Any]] = [dict(x) for x in (skipped_sqlite or [])]
    too_large_list: List[Dict[str, Any]] = [dict(x) for x in (skipped_too_large or [])]
    ext_list: List[Dict[str, Any]] = [dict(x) for x in (skipped_extension or [])]

    excluded_list: List[Dict[str, Any]]
    if excluded is not None:
        excluded_list = [dict(x) for x in excluded]
    else:
        excluded_list = []
        for x in sec_list:
            rec = dict(x)
            rec.setdefault("category", "skipped_blocked")
            excluded_list.append(rec)
        for x in too_large_list:
            rec = dict(x)
            rec.setdefault("category", "skipped_too_large")
            excluded_list.append(rec)
        for x in ext_list:
            rec = dict(x)
            rec.setdefault("category", "skipped_extension")
            excluded_list.append(rec)
        for x in sqlite_list:
            rec = dict(x)
            rec.setdefault("category", "skipped_sqlite")
            excluded_list.append(rec)

    # Filtra sicurezza e traversal anche sui percorsi provenienti da remoto
    safe_remote: Dict[str, Dict[str, Any]] = {}
    for rel, meta in remote_files.items():
        if not is_safe_relative_path(rel):
            item = {"rel_path": rel, "category": "skipped_blocked", "reason": "blocked_unsafe_remote_path"}
            sec_list.append(item)
            excluded_list.append(item)
            continue
        blocked, reason = is_blocked_path(Path(rel))
        if blocked:
            item = {"rel_path": rel, "category": "skipped_blocked", "reason": f"remote_{reason}"}
            sec_list.append(item)
            excluded_list.append(item)
            continue
        safe_remote[rel] = meta

    upload: List[Dict[str, Any]] = []
    download: List[Dict[str, Any]] = []
    conflict: List[Dict[str, Any]] = []
    unchanged: List[Dict[str, Any]] = []

    all_paths = sorted(set(local_files.keys()) | set(safe_remote.keys()))

    for rel in all_paths:
        loc = local_files.get(rel)
        rem = safe_remote.get(rel)
        prev = prev_state.get(rel)

        if loc is not None and rem is None:
            if direction in ("up", "both"):
                upload.append({
                    "rel_path": rel,
                    "reason": "new_local" if prev is None else "missing_remote",
                    "local_sha256": loc["sha256"],
                    "size": loc["size"],
                    "is_sqlite": bool(loc.get("is_sqlite")),
                })
            else:
                unchanged.append({
                    "rel_path": rel,
                    "reason": "local_only_skipped_in_down",
                    "local_sha256": loc["sha256"],
                })
            continue

        if loc is None and rem is not None:
            if direction in ("down", "both"):
                download.append({
                    "rel_path": rel,
                    "reason": "new_remote" if prev is None else "missing_local",
                    "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
                    "remote_sha256": rem.get("sha256", ""),
                    "size": rem.get("size", 0),
                })
            else:
                unchanged.append({
                    "rel_path": rel,
                    "reason": "remote_only_skipped_in_up",
                    "remote_sha256": rem.get("sha256", ""),
                })
            continue

        assert loc is not None and rem is not None
        if _same_content(loc, rem):
            unchanged.append({
                "rel_path": rel,
                "reason": "hash_match",
                "sha256": loc["sha256"],
                "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
            })
            continue

        loc_changed = _local_changed_vs_state(loc, prev)
        rem_changed = _remote_changed_vs_state(rem, prev)

        if prev is None or (loc_changed and rem_changed):
            conflict.append({
                "rel_path": rel,
                "reason": "both_modified" if prev is not None else "diverged_without_prior_state",
                "local_sha256": loc["sha256"],
                "remote_sha256": rem.get("sha256", ""),
                "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
                "is_sqlite": bool(loc.get("is_sqlite")),
            })
        elif loc_changed and not rem_changed:
            if direction in ("up", "both"):
                upload.append({
                    "rel_path": rel,
                    "reason": "local_modified",
                    "local_sha256": loc["sha256"],
                    "remote_sha256": rem.get("sha256", ""),
                    "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
                    "size": loc["size"],
                    "is_sqlite": bool(loc.get("is_sqlite")),
                })
            else:
                unchanged.append({
                    "rel_path": rel,
                    "reason": "local_ahead_preserved_in_down",
                    "local_sha256": loc["sha256"],
                })
        elif rem_changed and not loc_changed:
            if direction in ("down", "both"):
                download.append({
                    "rel_path": rel,
                    "reason": "remote_modified",
                    "local_sha256": loc["sha256"],
                    "remote_sha256": rem.get("sha256", ""),
                    "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
                    "size": rem.get("size", 0),
                })
            else:
                conflict.append({
                    "rel_path": rel,
                    "reason": "remote_ahead_in_up",
                    "local_sha256": loc["sha256"],
                    "remote_sha256": rem.get("sha256", ""),
                    "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
                    "is_sqlite": bool(loc.get("is_sqlite")),
                })
        else:
            conflict.append({
                "rel_path": rel,
                "reason": "content_mismatch",
                "local_sha256": loc["sha256"],
                "remote_sha256": rem.get("sha256", ""),
                "drive_file_id": rem.get("drive_file_id") or rem.get("id") or "",
                "is_sqlite": bool(loc.get("is_sqlite")),
            })

    return {
        "direction": direction,
        "summary": {
            "upload": len(upload),
            "download": len(download),
            "conflict": len(conflict),
            "unchanged": len(unchanged),
            "skipped_blocked": len(sec_list),
            "skipped_security": len(sec_list),
            "skipped_too_large": len(too_large_list),
            "skipped_extension": len(ext_list),
            "skipped_sqlite": len(sqlite_list),
        },
        "upload": upload,
        "download": download,
        "conflict": conflict,
        "conflicts": conflict,
        "unchanged": unchanged,
        "skipped_blocked": sec_list,
        "skipped_security": sec_list,
        "skipped_too_large": too_large_list,
        "skipped_extension": ext_list,
        "skipped_sqlite": sqlite_list,
        "excluded": excluded_list,
    }


# ============================================================================
# RISOLUZIONE LOCAL DIR, REMOTO & COMANDI OPERATIVI
# ============================================================================

def _resolve_local_dir(explicit_dir: Optional[str], user_root: Optional[Path]) -> Path:
    if explicit_dir:
        return wp.resolve_uri(explicit_dir, user_root=user_root, engine_root=_ENGINE_ROOT).expanduser().resolve()
    work_dir = wp.get_work_dir(user_root=user_root, engine_root=_ENGINE_ROOT)
    if work_dir is None:
        raise ValueError(
            "Cartella locale di lavoro non configurata (paths.cartella_documenti_lavoro in config/local_machine.json). "
            "Passa --local-dir <path> oppure configura config/local_machine.json."
        )
    return work_dir.expanduser().resolve()


def _resolve_remote_files_for_folder(
    remote_folder_id: str,
    user_root: Optional[Path],
    *,
    remote_manifest_path: Optional[str] = None,
    allow_network: bool = True,
    drive_client: Optional[DriveClient] = None,
) -> Tuple[Dict[str, Dict[str, Any]], str, Optional[DriveClient], Optional[str]]:
    if remote_manifest_path:
        return load_remote_manifest_file(Path(remote_manifest_path)), "manifest_file", drive_client, None

    if not remote_folder_id:
        return {}, "none_unconfigured", drive_client, "remote_folder_id non configurato."

    if drive_client is not None:
        files = drive_client.list_recursive(remote_folder_id)
        return files, "drive_client", drive_client, None

    if not allow_network:
        return {}, "offline_skipped", None, None

    client = _resolve_drive_client(user_root=user_root, drive_client=None)
    if client is None:
        return {}, "oauth_missing", None, _missing_drive_backend_message("lettura manifest remoto")

    files = client.list_recursive(remote_folder_id)
    return files, getattr(client, "backend_name", "google_drive_api"), client, None


def _download_atomic_with_client(
    client: DriveClient,
    drive_id: str,
    dest: Path,
) -> Tuple[str, str, int, float]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest = dest.with_name(f".{dest.name}.{os.getpid()}.{time.time_ns()}.download.tmp")
    try:
        client.download_file(drive_id, tmp_dest)
        os.replace(tmp_dest, dest)
    except Exception:
        try:
            tmp_dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    sha_hex, md5_hex = compute_file_hashes(dest)
    st = dest.stat()
    return sha_hex, md5_hex, st.st_size, st.st_mtime


def cmd_sources(user_root: Optional[Path] = None) -> Dict[str, Any]:
    """Elenca tutte le sorgenti (merge portabile `profilo_azienda.json` + locale `local_machine.json`)."""
    sources = load_merged_sources(user_root=user_root)
    return {
        "ok": True,
        "action": "sources",
        "user_root": str(wp.get_user_root(engine_root=_ENGINE_ROOT) if user_root is None else user_root),
        "scheduler": get_scheduler_config(user_root=user_root),
        "count": len(sources),
        "sources": sources,
    }


def cmd_status(user_root: Optional[Path] = None) -> Dict[str, Any]:
    """100% offline e read-only: nessuna chiamata di rete, nessun segreto esposto."""
    local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}
    paths_cfg = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}
    work_dir = wp.get_work_dir(user_root=user_root, engine_root=_ENGINE_ROOT)
    auth_info = inspect_drive_auth_offline(user_root=user_root)
    sources = load_merged_sources(user_root=user_root)
    health = read_health_status(user_root=user_root)

    state_path = get_state_file_path(user_root=user_root)
    raw_state = _load_raw_state_file(user_root=user_root)
    state_map = load_mirror_state(user_root=user_root)
    total_tracked = len(state_map)
    if isinstance(raw_state.get("sources"), dict) and raw_state["sources"]:
        per_src_total = sum(
            len(v.get("files") or {})
            for v in raw_state["sources"].values()
            if isinstance(v, dict)
        )
        total_tracked = max(total_tracked, per_src_total)

    return {
        "ok": True,
        "offline": True,
        "action": "status",
        "user_root": str(wp.get_user_root(engine_root=_ENGINE_ROOT) if user_root is None else user_root),
        "local_machine_config": str(wp.get_local_machine_config_path(user_root=user_root, engine_root=_ENGINE_ROOT)),
        "paths": {
            "cartella_documenti_lavoro": paths_cfg.get("cartella_documenti_lavoro", ""),
            "resolved_work_dir": str(work_dir) if work_dir is not None else None,
            "work_dir_exists": bool(work_dir is not None and work_dir.is_dir()),
        },
        "drive_mirror": {
            "enabled": bool(dm_cfg.get("enabled", False)),
            "mode": str(dm_cfg.get("mode") or "none"),
            "remote_folder_name": str(dm_cfg.get("remote_folder_name") or ""),
            "remote_folder_id": str(dm_cfg.get("remote_folder_id") or ""),
            "sync_sqlite": bool(dm_cfg.get("sync_sqlite", False)),
        },
        "scheduler": get_scheduler_config(user_root=user_root),
        "sources": sources,
        "auth": auth_info,
        "health": health,
        "state": {
            "state_file": str(state_path),
            "exists": state_path.is_file(),
            "tracked_files": total_tracked,
            "updated_at": raw_state.get("updated_at") if isinstance(raw_state, dict) else None,
        },
    }


def _plan_single_source(
    src: Dict[str, Any],
    *,
    user_root: Optional[Path],
    direction: str = "both",
    local_dir_override: Optional[str] = None,
    remote_manifest_arg: Optional[str] = None,
    include_sqlite_override: bool = False,
    max_file_mb_override: Optional[float] = None,
    extensions_profile_override: Optional[str] = None,
    allow_network: bool = True,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    src_id = src["id"]
    if not local_dir_override and src.get("mode") == "native_drive":
        return {
            "ok": True,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": "native_drive",
            "status": "handled_by_native_drive",
            "local_dir": src.get("local_path", ""),
            "remote_folder_id": src.get("remote_folder_id", ""),
            "message": "Gestita da Google Drive for Desktop (nessun mirror API necessario).",
            "summary": {
                "upload": 0,
                "download": 0,
                "conflict": 0,
                "unchanged": 0,
                "skipped_blocked": 0,
                "skipped_security": 0,
                "skipped_too_large": 0,
                "skipped_extension": 0,
                "skipped_sqlite": 0,
            },
            "upload": [],
            "download": [],
            "conflict": [],
            "conflicts": [],
            "unchanged": [],
            "excluded": [],
        }

    raw_local = local_dir_override or src.get("local_path") or ""
    if not raw_local:
        return {
            "ok": False,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": src.get("mode", "unconfigured"),
            "status": "local_path_unconfigured",
            "error": f"Nessun local_path configurato per la sorgente '{src_id}'.",
            "summary": {
                "upload": 0,
                "download": 0,
                "conflict": 0,
                "unchanged": 0,
                "skipped_blocked": 0,
                "skipped_security": 0,
                "skipped_too_large": 0,
                "skipped_extension": 0,
                "skipped_sqlite": 0,
            },
            "excluded": [],
        }

    local_dir = wp.resolve_uri(raw_local, user_root=user_root, engine_root=_ENGINE_ROOT).expanduser().resolve()
    if not local_dir.is_dir():
        return {
            "ok": False,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": src.get("mode", "unconfigured"),
            "status": "local_path_missing",
            "local_dir": str(local_dir),
            "error": f"Directory locale non trovata per sorgente '{src_id}': {local_dir}",
            "summary": {
                "upload": 0,
                "download": 0,
                "conflict": 0,
                "unchanged": 0,
                "skipped_blocked": 0,
                "skipped_security": 0,
                "skipped_too_large": 0,
                "skipped_extension": 0,
                "skipped_sqlite": 0,
            },
            "excluded": [],
        }

    eff_sqlite = bool(include_sqlite_override or src.get("include_sqlite", False))
    eff_max_mb = max_file_mb_override if max_file_mb_override is not None else src.get("max_file_mb", DEFAULT_MAX_FILE_MB)
    eff_profile = extensions_profile_override or src.get("extensions_profile") or "office"
    eff_allowed = src.get("allowed_extensions") or []

    scan = scan_local_directory_detailed(
        local_dir,
        max_file_mb=eff_max_mb,
        extensions_profile=eff_profile,
        allowed_extensions=eff_allowed,
        include_sqlite=eff_sqlite,
    )
    prev_state = load_mirror_state(user_root=user_root, source_id=src_id)
    remote_folder_id = str(src.get("remote_folder_id") or "").strip()
    remote_files, remote_source, _client, warning = _resolve_remote_files_for_folder(
        remote_folder_id,
        user_root=user_root,
        remote_manifest_path=remote_manifest_arg,
        allow_network=allow_network,
        drive_client=drive_client,
    )

    plan = compute_sync_plan(
        local_files=scan["files"],
        remote_files=remote_files,
        prev_state=prev_state,
        direction=direction,
        skipped_security=scan["skipped_blocked"],
        skipped_sqlite=scan["skipped_sqlite"],
        skipped_too_large=scan["skipped_too_large"],
        skipped_extension=scan["skipped_extension"],
        excluded=scan["excluded"],
    )

    out: Dict[str, Any] = {
        "ok": True,
        "source_id": src_id,
        "label": src.get("label", src_id),
        "mode": src.get("mode", "api_mirror"),
        "status": "planned",
        "local_dir": str(local_dir),
        "include_sqlite": eff_sqlite,
        "max_file_mb": eff_max_mb,
        "extensions_profile": eff_profile,
        "remote_source": remote_source,
        "remote_folder_id": remote_folder_id,
        **plan,
    }
    if warning:
        out["warning"] = warning
    return out


def cmd_plan(
    user_root: Optional[Path] = None,
    direction: str = "both",
    local_dir_arg: Optional[str] = None,
    remote_manifest_arg: Optional[str] = None,
    include_sqlite: bool = False,
    source_id: Optional[str] = None,
    max_file_mb: Optional[float] = None,
    extensions_profile: Optional[str] = None,
    allow_network: bool = True,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    """
    Calcola il piano dry-run (singola sorgente, `--local-dir` esplicito o multi-sorgente).
    Riporta nel `summary` i contatori distinti `skipped_blocked` (= `skipped_security`),
    `skipped_too_large`, `skipped_extension`, `skipped_sqlite` e la lista `excluded[]`.
    """
    if source_id:
        src = _get_source_by_id(source_id, user_root=user_root)
        single = _plan_single_source(
            src,
            user_root=user_root,
            direction=direction,
            local_dir_override=local_dir_arg,
            remote_manifest_arg=remote_manifest_arg,
            include_sqlite_override=include_sqlite,
            max_file_mb_override=max_file_mb,
            extensions_profile_override=extensions_profile,
            allow_network=allow_network,
            drive_client=drive_client,
        )
        return {
            "dry_run": True,
            "action": "plan",
            **single,
        }

    if local_dir_arg:
        local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)
        dm_cfg = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}
        ad_hoc_src = {
            "id": "default",
            "label": "Ad-hoc Local Dir",
            "mode": "api_mirror",
            "enabled": True,
            "local_path": local_dir_arg,
            "remote_folder_id": str(dm_cfg.get("remote_folder_id") or ""),
            "max_file_mb": max_file_mb if max_file_mb is not None else DEFAULT_MAX_FILE_MB,
            "extensions_profile": extensions_profile or "office",
            "allowed_extensions": [],
            "include_sqlite": bool(include_sqlite or dm_cfg.get("sync_sqlite", False)),
        }
        single = _plan_single_source(
            ad_hoc_src,
            user_root=user_root,
            direction=direction,
            local_dir_override=local_dir_arg,
            remote_manifest_arg=remote_manifest_arg,
            include_sqlite_override=include_sqlite,
            max_file_mb_override=max_file_mb,
            extensions_profile_override=extensions_profile,
            allow_network=allow_network,
            drive_client=drive_client,
        )
        return {
            "dry_run": True,
            "action": "plan",
            **single,
        }

    sources = load_merged_sources(user_root=user_root)
    if not sources:
        # Fallback coerente con Fase 2: solleva errore chiaro su work dir non configurata
        _resolve_local_dir(None, user_root)

    if len(sources) == 1:
        single = _plan_single_source(
            sources[0],
            user_root=user_root,
            direction=direction,
            remote_manifest_arg=remote_manifest_arg,
            include_sqlite_override=include_sqlite,
            max_file_mb_override=max_file_mb,
            extensions_profile_override=extensions_profile,
            allow_network=allow_network,
            drive_client=drive_client,
        )
        return {
            "dry_run": True,
            "action": "plan",
            "sources": [single],
            **single,
        }

    # Multi-sorgente
    per_source: List[Dict[str, Any]] = []
    agg_summary = {
        "upload": 0,
        "download": 0,
        "conflict": 0,
        "unchanged": 0,
        "skipped_blocked": 0,
        "skipped_security": 0,
        "skipped_too_large": 0,
        "skipped_extension": 0,
        "skipped_sqlite": 0,
    }
    agg_excluded: List[Dict[str, Any]] = []
    overall_ok = True

    for src in sources:
        if not src.get("enabled") and src.get("mode") != "native_drive":
            per_source.append({
                "ok": True,
                "source_id": src["id"],
                "label": src.get("label", src["id"]),
                "mode": src.get("mode", "unconfigured"),
                "status": "disabled",
                "summary": {k: 0 for k in agg_summary},
                "excluded": [],
            })
            continue
        sp = _plan_single_source(
            src,
            user_root=user_root,
            direction=direction,
            remote_manifest_arg=remote_manifest_arg,
            include_sqlite_override=include_sqlite,
            max_file_mb_override=max_file_mb,
            extensions_profile_override=extensions_profile,
            allow_network=allow_network,
            drive_client=drive_client,
        )
        per_source.append(sp)
        if not sp.get("ok"):
            overall_ok = False
        s_sum = sp.get("summary") or {}
        for k in agg_summary:
            agg_summary[k] += int(s_sum.get(k, 0))
        for ex in sp.get("excluded") or []:
            tagged = dict(ex)
            tagged["source_id"] = src["id"]
            agg_excluded.append(tagged)

    return {
        "ok": overall_ok,
        "dry_run": True,
        "action": "plan",
        "direction": direction,
        "multi_source": True,
        "sources_count": len(per_source),
        "summary": agg_summary,
        "excluded": agg_excluded,
        "sources": per_source,
    }


def _sync_single_source(
    src: Dict[str, Any],
    *,
    user_root: Optional[Path],
    apply: bool,
    drive_client: Optional[DriveClient],
    remote_manifest_arg: Optional[str] = None,
) -> Dict[str, Any]:
    src_id = src["id"]
    mode = src.get("mode", "unconfigured")

    if mode == "native_drive":
        return {
            "ok": True,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": "native_drive",
            "status": "handled_by_native_drive",
            "message": "Sorgente gestita nativamente da Google Drive for Desktop (nessuna duplicazione).",
            "summary": {
                "uploaded": 0,
                "downloaded": 0,
                "conflicts": 0,
                "unchanged": 0,
                "skipped_blocked": 0,
                "skipped_security": 0,
                "skipped_too_large": 0,
                "skipped_extension": 0,
                "skipped_sqlite": 0,
            },
        }

    local_path_raw = str(src.get("local_path") or "").strip()
    if not local_path_raw:
        return {
            "ok": False,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": mode,
            "status": "local_path_unconfigured",
            "error": f"local_path non configurato per la sorgente '{src_id}'.",
        }

    local_dir = wp.resolve_uri(local_path_raw, user_root=user_root, engine_root=_ENGINE_ROOT).expanduser().resolve()
    if not local_dir.is_dir():
        return {
            "ok": False,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": mode,
            "status": "local_path_missing",
            "local_dir": str(local_dir),
            "error": f"Directory locale inesistente: {local_dir}",
        }

    remote_folder_id = str(src.get("remote_folder_id") or "").strip()
    if apply and not remote_folder_id:
        return {
            "ok": False,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": mode,
            "status": "remote_folder_unconfigured",
            "local_dir": str(local_dir),
            "error": f"remote_folder_id non configurato per la sorgente '{src_id}'.",
        }

    scan = scan_local_directory_detailed(
        local_dir,
        max_file_mb=src.get("max_file_mb", DEFAULT_MAX_FILE_MB),
        extensions_profile=src.get("extensions_profile") or "office",
        allowed_extensions=src.get("allowed_extensions") or [],
        include_sqlite=bool(src.get("include_sqlite", False)),
    )
    prev_state = load_mirror_state(user_root=user_root, source_id=src_id)
    remote_files, remote_source, active_client, warning = _resolve_remote_files_for_folder(
        remote_folder_id,
        user_root=user_root,
        remote_manifest_path=remote_manifest_arg,
        allow_network=bool(apply or (not remote_manifest_arg and remote_folder_id)),
        drive_client=drive_client,
    )

    plan = compute_sync_plan(
        local_files=scan["files"],
        remote_files=remote_files,
        prev_state=prev_state,
        direction="both",
        skipped_security=scan["skipped_blocked"],
        skipped_sqlite=scan["skipped_sqlite"],
        skipped_too_large=scan["skipped_too_large"],
        skipped_extension=scan["skipped_extension"],
        excluded=scan["excluded"],
    )

    if not apply:
        out: Dict[str, Any] = {
            "ok": True,
            "dry_run": True,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": mode,
            "status": "dry_run_ready",
            "local_dir": str(local_dir),
            "remote_folder_id": remote_folder_id,
            "remote_source": remote_source,
            **plan,
        }
        if warning:
            out["warning"] = warning
        return out

    if active_client is None:
        active_client = _resolve_drive_client(user_root=user_root, drive_client=drive_client)
    if active_client is None:
        return {
            "ok": False,
            "source_id": src_id,
            "label": src.get("label", src_id),
            "mode": mode,
            "status": "oauth_missing",
            "error": _missing_drive_backend_message("sync --apply"),
        }

    folder_cache: Dict[Tuple[str, ...], str] = {}
    new_state = dict(prev_state)
    uploaded: List[Dict[str, Any]] = []
    downloaded: List[Dict[str, Any]] = []
    conflicts_resolved: List[Dict[str, Any]] = []

    # 1. Upload nuovi/modificati solo locale
    for item in plan["upload"]:
        rel = item["rel_path"]
        loc = scan["files"][rel]
        loc_path = Path(loc["abs_path"])
        rel_parts = Path(rel).parts
        parent_parts = rel_parts[:-1]
        filename = rel_parts[-1]
        target_folder_id = (
            active_client.ensure_folder_path(remote_folder_id, parent_parts, folder_cache)
            if parent_parts
            else remote_folder_id
        )

        if loc.get("is_sqlite"):
            with sqlite_atomic_snapshot(loc_path) as snap_path:
                drive_id = active_client.upload_file(
                    target_folder_id,
                    snap_path,
                    filename=filename,
                    mime_type="application/x-sqlite3",
                )
        else:
            drive_id = active_client.upload_file(
                target_folder_id,
                loc_path,
                filename=filename,
            )

        new_state[rel] = {
            "sha256": loc["sha256"],
            "md5": loc["md5"],
            "size": loc["size"],
            "mtime": loc["mtime"],
            "drive_file_id": drive_id,
            "synced_at": _now_iso(),
        }
        uploaded.append({
            "rel_path": rel,
            "drive_file_id": drive_id,
            "sha256": loc["sha256"],
            "size": loc["size"],
            "is_sqlite": bool(loc.get("is_sqlite")),
        })

    # 2. Download nuovi/modificati solo remoto
    for item in plan["download"]:
        rel = item["rel_path"]
        if not is_safe_relative_path(rel):
            continue
        dest_path = (local_dir / Path(rel)).resolve()
        dest_path.relative_to(local_dir)
        drive_id = str(item.get("drive_file_id") or "")
        if not drive_id:
            continue
        sha_hex, md5_hex, f_size, f_mtime = _download_atomic_with_client(active_client, drive_id, dest_path)
        new_state[rel] = {
            "sha256": sha_hex,
            "md5": md5_hex,
            "size": f_size,
            "mtime": f_mtime,
            "drive_file_id": drive_id,
            "synced_at": _now_iso(),
        }
        downloaded.append({
            "rel_path": rel,
            "drive_file_id": drive_id,
            "sha256": sha_hex,
            "size": f_size,
        })

    # 3. Conflitti non distruttivi: salva copia locale `<stem>.conflict-<ts><ext>` e scarica remoto
    for c_item in plan["conflict"]:
        rel = c_item["rel_path"]
        if not is_safe_relative_path(rel):
            continue
        dest_path = (local_dir / Path(rel)).resolve()
        dest_path.relative_to(local_dir)
        drive_id = str(c_item.get("drive_file_id") or "")
        conflict_copy_str: Optional[str] = None
        if dest_path.is_file():
            conflict_copy = make_conflict_path(dest_path)
            shutil.copy2(dest_path, conflict_copy)
            conflict_copy_str = str(conflict_copy)
        if drive_id:
            sha_hex, md5_hex, f_size, f_mtime = _download_atomic_with_client(active_client, drive_id, dest_path)
            new_state[rel] = {
                "sha256": sha_hex,
                "md5": md5_hex,
                "size": f_size,
                "mtime": f_mtime,
                "drive_file_id": drive_id,
                "synced_at": _now_iso(),
            }
        conflicts_resolved.append({
            "rel_path": rel,
            "reason": c_item.get("reason", "both_modified"),
            "local_conflict_copy": conflict_copy_str,
            "drive_file_id": drive_id,
        })

    # Aggiorna stato anche per file invariati se drive_file_id appena scoperto
    for u_item in plan["unchanged"]:
        rel = u_item["rel_path"]
        if rel not in new_state and rel in scan["files"]:
            loc = scan["files"][rel]
            new_state[rel] = {
                "sha256": loc["sha256"],
                "md5": loc["md5"],
                "size": loc["size"],
                "mtime": loc["mtime"],
                "drive_file_id": u_item.get("drive_file_id", ""),
                "synced_at": _now_iso(),
            }

    state_file = save_mirror_state(
        new_state,
        user_root=user_root,
        remote_folder_id=remote_folder_id,
        source_id=src_id,
    )

    return {
        "ok": True,
        "dry_run": False,
        "source_id": src_id,
        "label": src.get("label", src_id),
        "mode": mode,
        "status": "synced",
        "local_dir": str(local_dir),
        "remote_folder_id": remote_folder_id,
        "state_file": str(state_file),
        "uploaded": uploaded,
        "downloaded": downloaded,
        "conflicts": conflicts_resolved,
        "excluded": plan["excluded"],
        "summary": {
            "uploaded": len(uploaded),
            "downloaded": len(downloaded),
            "conflicts": len(conflicts_resolved),
            "unchanged": len(plan["unchanged"]),
            "skipped_blocked": len(plan["skipped_blocked"]),
            "skipped_security": len(plan["skipped_security"]),
            "skipped_too_large": len(plan["skipped_too_large"]),
            "skipped_extension": len(plan["skipped_extension"]),
            "skipped_sqlite": len(plan["skipped_sqlite"]),
        },
    }


def cmd_sync(
    user_root: Optional[Path] = None,
    *,
    source_id: Optional[str] = None,
    apply: bool = False,
    quiet: bool = False,
    remote_manifest_arg: Optional[str] = None,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    """
    Sync bidirezionale multi-sorgente sicuro (safe-by-default: dry-run senza `--apply`).
    Gestisce lockfile anti-sovrapposizione, `native_drive` skip, conflitti non distruttivi,
    `drive_mirror_health.json` e log rotante `drive_mirror.log`.
    """
    acquired, lock_path, lock_info, stale_recovered = acquire_sync_lock(user_root=user_root)
    if not acquired:
        return {
            "ok": True,
            "dry_run": not apply,
            "action": "sync",
            "skipped_locked": True,
            "lock_file": str(lock_path),
            "lock_info": lock_info,
            "message": "Sync saltato: un'altra istanza di drive_mirror è già in esecuzione.",
        }

    try:
        if source_id:
            target_sources = [_get_source_by_id(source_id, user_root=user_root)]
        else:
            target_sources = load_merged_sources(user_root=user_root)

        if not target_sources:
            res_empty: Dict[str, Any] = {
                "ok": True,
                "dry_run": not apply,
                "action": "sync",
                "skipped_locked": False,
                "stale_lock_recovered": stale_recovered,
                "sources": [],
                "totals": {
                    "uploaded": 0,
                    "downloaded": 0,
                    "conflicts": 0,
                    "unchanged": 0,
                    "skipped_blocked": 0,
                    "skipped_too_large": 0,
                    "skipped_extension": 0,
                    "skipped_sqlite": 0,
                },
                "message": "Nessuna sorgente configurata in profilo_azienda.json o local_machine.json.",
            }
            if apply:
                write_health_status(
                    user_root=user_root,
                    ok=True,
                    auth_status="no_sources",
                    invalid_grant=False,
                    last_error=None,
                    sources_summary=[],
                    totals=res_empty["totals"],
                )
                _append_mirror_log(user_root, "SYNC APPLY ok=True sources=0 (nessuna sorgente configurata)")
            return res_empty

        # Seleziona sorgenti abilitate (o esplicita --source)
        sources_results: List[Dict[str, Any]] = []
        totals = {
            "uploaded": 0,
            "downloaded": 0,
            "conflicts": 0,
            "unchanged": 0,
            "skipped_blocked": 0,
            "skipped_too_large": 0,
            "skipped_extension": 0,
            "skipped_sqlite": 0,
        }
        overall_ok = True
        invalid_grant_hit = False
        last_error: Optional[str] = None

        # Pre-acquisisce client una volta sola per il giro se ci sono sorgenti api_mirror in --apply
        shared_client = drive_client
        if shared_client is None and apply:
            needs_api = any(
                (source_id is not None or s.get("enabled"))
                and s.get("mode") != "native_drive"
                and s.get("local_path")
                and s.get("remote_folder_id")
                for s in target_sources
            )
            if needs_api:
                try:
                    shared_client = _resolve_drive_client(user_root=user_root, drive_client=None)
                except InvalidGrantError as exc:
                    invalid_grant_hit = True
                    overall_ok = False
                    last_error = str(exc)

        for src in target_sources:
            if not source_id and not src.get("enabled") and src.get("mode") != "native_drive":
                sources_results.append({
                    "ok": True,
                    "source_id": src["id"],
                    "label": src.get("label", src["id"]),
                    "mode": src.get("mode", "unconfigured"),
                    "status": "disabled",
                })
                continue

            if invalid_grant_hit and src.get("mode") != "native_drive":
                sources_results.append({
                    "ok": False,
                    "source_id": src["id"],
                    "label": src.get("label", src["id"]),
                    "mode": src.get("mode", "api_mirror"),
                    "status": "invalid_grant",
                    "error": last_error,
                })
                continue

            try:
                sr = _sync_single_source(
                    src,
                    user_root=user_root,
                    apply=apply,
                    drive_client=shared_client,
                    remote_manifest_arg=remote_manifest_arg,
                )
            except InvalidGrantError as exc:
                invalid_grant_hit = True
                overall_ok = False
                last_error = str(exc)
                sr = {
                    "ok": False,
                    "source_id": src["id"],
                    "label": src.get("label", src["id"]),
                    "mode": src.get("mode", "api_mirror"),
                    "status": "invalid_grant",
                    "error": str(exc),
                }
            except Exception as exc:
                overall_ok = False
                last_error = str(exc)
                sr = {
                    "ok": False,
                    "source_id": src["id"],
                    "label": src.get("label", src["id"]),
                    "mode": src.get("mode", "api_mirror"),
                    "status": "error",
                    "error": str(exc),
                }

            sources_results.append(sr)
            if not sr.get("ok"):
                overall_ok = False
                if sr.get("error"):
                    last_error = str(sr["error"])

            s_sum = sr.get("summary") or {}
            totals["uploaded"] += int(s_sum.get("uploaded", s_sum.get("upload", 0)))
            totals["downloaded"] += int(s_sum.get("downloaded", s_sum.get("download", 0)))
            totals["conflicts"] += int(s_sum.get("conflicts", s_sum.get("conflict", 0)))
            totals["unchanged"] += int(s_sum.get("unchanged", 0))
            totals["skipped_blocked"] += int(s_sum.get("skipped_blocked", s_sum.get("skipped_security", 0)))
            totals["skipped_too_large"] += int(s_sum.get("skipped_too_large", 0))
            totals["skipped_extension"] += int(s_sum.get("skipped_extension", 0))
            totals["skipped_sqlite"] += int(s_sum.get("skipped_sqlite", 0))

        sources_summary = [
            {
                "id": sr.get("source_id"),
                "mode": sr.get("mode"),
                "status": sr.get("status"),
                "ok": bool(sr.get("ok")),
                "summary": sr.get("summary") or {},
                "error": sr.get("error"),
            }
            for sr in sources_results
        ]

        auth_status = (
            "invalid_grant"
            if invalid_grant_hit
            else ("ok" if overall_ok else ("oauth_missing" if any(s.get("status") == "oauth_missing" for s in sources_results) else "error"))
        )

        health_path: Optional[Path] = None
        log_path: Optional[Path] = None
        if apply:
            health_path = write_health_status(
                user_root=user_root,
                ok=overall_ok,
                auth_status=auth_status,
                invalid_grant=invalid_grant_hit,
                last_error=last_error,
                sources_summary=sources_summary,
                totals=totals,
            )
            log_path = _append_mirror_log(
                user_root,
                (
                    f"SYNC APPLY ok={overall_ok} auth={auth_status} sources={len(sources_results)} "
                    f"up={totals['uploaded']} down={totals['downloaded']} "
                    f"conflicts={totals['conflicts']} unchanged={totals['unchanged']} "
                    f"blocked={totals['skipped_blocked']} too_large={totals['skipped_too_large']} "
                    f"ext={totals['skipped_extension']}"
                    + (f" err={last_error}" if last_error else "")
                ),
            )

        out: Dict[str, Any] = {
            "ok": overall_ok,
            "dry_run": not apply,
            "action": "sync",
            "quiet": bool(quiet),
            "skipped_locked": False,
            "stale_lock_recovered": stale_recovered,
            "auth_status": auth_status,
            "invalid_grant": invalid_grant_hit,
            "totals": totals,
            "sources": sources_results,
        }
        if not apply:
            out["message"] = "Modalità dry-run (safe-by-default). Aggiungi --apply per sincronizzare con Google Drive."
        if last_error:
            out["last_error"] = last_error
        if health_path is not None:
            out["health_file"] = str(health_path)
        if log_path is not None:
            out["log_file"] = str(log_path)
        return out
    finally:
        release_sync_lock(lock_path)


# ============================================================================
# COMANDI ON-DEMAND PER VM LINUX REMOTA (ZERO FULL-MIRROR)
# ============================================================================

def cmd_remote_list(
    source_id: str,
    *,
    user_root: Optional[Path] = None,
    query: Optional[str] = None,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    """Elenca ricorsivamente i file su Google Drive della sorgente senza scaricare nulla."""
    src = _get_source_by_id(source_id, user_root=user_root)
    remote_folder_id = str(src.get("remote_folder_id") or "").strip()
    if not remote_folder_id:
        raise ValueError(
            f"remote_folder_id non configurato per la sorgente '{source_id}' "
            f"(controlla profilo_azienda.json -> archivi_e_integrazioni.work_sources)."
        )

    client = _resolve_drive_client(user_root=user_root, drive_client=drive_client)
    if client is None:
        raise RuntimeError(_missing_drive_backend_message("remote-list"))

    raw_map = client.list_recursive(remote_folder_id)
    q_low = str(query or "").strip().lower()
    files_list: List[Dict[str, Any]] = []
    for rel in sorted(raw_map.keys()):
        if not is_safe_relative_path(rel):
            continue
        blocked, _ = is_blocked_path(Path(rel))
        if blocked:
            continue
        if q_low and q_low not in rel.lower():
            continue
        meta = raw_map[rel]
        fid = str(meta.get("id") or meta.get("drive_file_id") or "")
        md5_val = str(meta.get("md5Checksum") or meta.get("md5") or "")
        mod_val = str(meta.get("modifiedTime") or meta.get("modified_time") or "")
        files_list.append({
            "rel_path": rel,
            "id": fid,
            "drive_file_id": fid,
            "size": int(meta.get("size") or 0),
            "modifiedTime": mod_val,
            "md5Checksum": md5_val,
            "mime_type": str(meta.get("mime_type") or ""),
        })

    return {
        "ok": True,
        "action": "remote-list",
        "backend": getattr(client, "backend_name", "drive_client"),
        "source_id": src["id"],
        "label": src.get("label", src["id"]),
        "remote_folder_id": remote_folder_id,
        "query": query or "",
        "total_remote_files": len(raw_map),
        "count": len(files_list),
        "files": files_list,
    }


def cmd_remote_get(
    source_id: str,
    remote_path: str,
    *,
    user_root: Optional[Path] = None,
    out_path: Optional[str] = None,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    """Scarica on-demand un singolo file da Google Drive (con guardia anti-traversal)."""
    src = _get_source_by_id(source_id, user_root=user_root)
    remote_folder_id = str(src.get("remote_folder_id") or "").strip()
    if not remote_folder_id:
        raise ValueError(f"remote_folder_id non configurato per la sorgente '{source_id}'.")

    if not is_safe_relative_path(remote_path):
        raise ValueError(f"Percorso remoto non sicuro (traversal o assoluto vietato): {remote_path!r}")
    norm_rel = _normalize_rel_path(remote_path)
    blocked, reason = is_blocked_path(Path(norm_rel))
    if blocked:
        raise ValueError(f"Download vietato dalla blocklist anti-segreti ({reason}): {norm_rel}")

    if out_path:
        dest_path = Path(out_path).expanduser().resolve()
    else:
        cache_root = (
            wp.get_runtime_dir(user_root=user_root, engine_root=_ENGINE_ROOT)
            / "remote_cache"
            / src["id"]
        ).resolve()
        dest_path = (cache_root / Path(norm_rel)).resolve()
        try:
            dest_path.relative_to(cache_root)
        except ValueError as exc:
            raise ValueError(f"Path traversal rilevato in remote-get: {remote_path!r}") from exc

    client = _resolve_drive_client(user_root=user_root, drive_client=drive_client)
    if client is None:
        raise RuntimeError(_missing_drive_backend_message("remote-get"))

    remote_map = client.list_recursive(remote_folder_id)
    target_meta = remote_map.get(norm_rel)
    if target_meta is None:
        raise FileNotFoundError(
            f"File remoto '{norm_rel}' non trovato nella sorgente '{src['id']}' (folder_id={remote_folder_id})."
        )

    drive_id = str(target_meta.get("drive_file_id") or target_meta.get("id") or "")
    if not drive_id:
        raise RuntimeError(f"ID file Drive mancante per '{norm_rel}'.")

    sha_hex, md5_hex, f_size, _f_mtime = _download_atomic_with_client(client, drive_id, dest_path)

    return {
        "ok": True,
        "action": "remote-get",
        "backend": getattr(client, "backend_name", "drive_client"),
        "source_id": src["id"],
        "remote_folder_id": remote_folder_id,
        "remote_path": norm_rel,
        "drive_file_id": drive_id,
        "local_path": str(dest_path),
        "size": f_size,
        "sha256": sha_hex,
        "md5": md5_hex,
    }


def cmd_remote_put(
    source_id: str,
    local_file: str,
    *,
    remote_path: Optional[str] = None,
    user_root: Optional[Path] = None,
    apply: bool = False,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    """
    Carica o aggiorna on-demand un singolo file nella sorgente Google Drive.
    Applica sempre `evaluate_file_eligibility` (blocklist, `max_file_mb`, `extensions_profile`).
    Safe-by-default: dry-run senza `--apply`.
    """
    src = _get_source_by_id(source_id, user_root=user_root)
    src_path = Path(local_file).expanduser().resolve()
    if not src_path.is_file():
        raise FileNotFoundError(f"File locale non trovato: {src_path}")

    raw_rel = remote_path if (remote_path and remote_path.strip()) else src_path.name
    if not is_safe_relative_path(raw_rel):
        raise ValueError(f"Percorso remoto non sicuro (traversal o assoluto vietato): {raw_rel!r}")
    norm_rel = _normalize_rel_path(raw_rel)

    eligible, category, reason = evaluate_file_eligibility(
        src_path,
        norm_rel,
        max_file_mb=src.get("max_file_mb", DEFAULT_MAX_FILE_MB),
        extensions_profile=src.get("extensions_profile") or "office",
        allowed_extensions=src.get("allowed_extensions") or [],
        include_sqlite=bool(src.get("include_sqlite", False)),
    )
    if not eligible:
        raise FileNotEligibleError(norm_rel, category, reason)

    remote_folder_id = str(src.get("remote_folder_id") or "").strip()
    if apply and not remote_folder_id:
        raise ValueError(f"remote_folder_id non configurato per la sorgente '{source_id}'.")

    sha_hex, md5_hex = compute_file_hashes(src_path)
    file_size = src_path.stat().st_size

    # Determina create vs update se remoto interrogabile
    existing_drive_id: Optional[str] = None
    operation = "create"
    warning: Optional[str] = None
    active_client = drive_client

    if remote_folder_id:
        if active_client is None and apply:
            active_client = _resolve_drive_client(user_root=user_root, drive_client=None)
        elif active_client is None and not apply:
            try:
                active_client = _resolve_drive_client(user_root=user_root, drive_client=None)
            except Exception as exc:
                warning = f"Lookup remoto saltato in dry-run: {exc}"
                active_client = None

        if active_client is not None:
            remote_map = active_client.list_recursive(remote_folder_id)
            if norm_rel in remote_map:
                existing_drive_id = str(remote_map[norm_rel].get("drive_file_id") or remote_map[norm_rel].get("id") or "")
                operation = "update"
            else:
                operation = "create"
        elif not apply:
            operation = "create_or_update"
            warning = warning or "Nessun backend Google Drive disponibile in dry-run (né OAuth né CLI 'gdrive'): impossibile distinguere create vs update."
    else:
        operation = "create_or_update"
        warning = "remote_folder_id non ancora configurato per questa sorgente."

    if not apply:
        out: Dict[str, Any] = {
            "ok": True,
            "dry_run": True,
            "action": "remote-put",
            "backend": getattr(active_client, "backend_name", None) if active_client is not None else None,
            "source_id": src["id"],
            "local_file": str(src_path),
            "remote_path": norm_rel,
            "remote_folder_id": remote_folder_id,
            "eligible": True,
            "operation": operation,
            "existing_drive_file_id": existing_drive_id,
            "size": file_size,
            "sha256": sha_hex,
            "message": "Modalità dry-run (safe-by-default). Aggiungi --apply per caricare il file su Google Drive.",
        }
        if warning:
            out["warning"] = warning
        return out

    if active_client is None:
        raise RuntimeError(_missing_drive_backend_message("remote-put --apply"))

    rel_parts = Path(norm_rel).parts
    parent_parts = rel_parts[:-1]
    filename = rel_parts[-1]
    target_folder_id = (
        active_client.ensure_folder_path(remote_folder_id, parent_parts)
        if parent_parts
        else remote_folder_id
    )

    if is_sqlite_file(src_path):
        with sqlite_atomic_snapshot(src_path) as snap_path:
            drive_id = active_client.upload_file(
                target_folder_id,
                snap_path,
                filename=filename,
                mime_type="application/x-sqlite3",
            )
    else:
        drive_id = active_client.upload_file(
            target_folder_id,
            src_path,
            filename=filename,
        )

    return {
        "ok": True,
        "dry_run": False,
        "action": "remote-put",
        "backend": getattr(active_client, "backend_name", "drive_client"),
        "source_id": src["id"],
        "local_file": str(src_path),
        "remote_path": norm_rel,
        "remote_folder_id": remote_folder_id,
        "operation": operation,
        "drive_file_id": drive_id,
        "size": file_size,
        "sha256": sha_hex,
        "md5": md5_hex,
    }


# ============================================================================
# COMANDI RETROCOMPATIBILI FASE 2 (`sync-up`, `sync-down`, `init-remote`)
# ============================================================================

def cmd_sync_up(
    user_root: Optional[Path],
    apply: bool = False,
    local_dir_arg: Optional[str] = None,
    remote_manifest_arg: Optional[str] = None,
    include_sqlite: bool = False,
    source_id: Optional[str] = None,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}

    if source_id:
        src = _get_source_by_id(source_id, user_root=user_root)
        remote_folder_id = str(src.get("remote_folder_id") or "").strip()
        effective_sqlite = bool(include_sqlite or src.get("include_sqlite", False))
        local_dir = _resolve_local_dir(local_dir_arg or src.get("local_path"), user_root)
        max_mb = src.get("max_file_mb", DEFAULT_MAX_FILE_MB)
        ext_prof = src.get("extensions_profile") or "office"
        allowed_exts = src.get("allowed_extensions") or []
    else:
        remote_folder_id = str(dm_cfg.get("remote_folder_id") or "").strip()
        effective_sqlite = bool(include_sqlite or dm_cfg.get("sync_sqlite", False))
        local_dir = _resolve_local_dir(local_dir_arg, user_root)
        max_mb = DEFAULT_MAX_FILE_MB
        ext_prof = "office"
        allowed_exts = []

    if apply and not remote_folder_id:
        raise ValueError(
            "remote_folder_id non configurato. "
            "Esegui prima: python tools/drive_mirror.py init-remote --folder-name <nome> --apply"
        )

    scan = scan_local_directory_detailed(
        local_dir,
        max_file_mb=max_mb,
        extensions_profile=ext_prof,
        allowed_extensions=allowed_exts,
        include_sqlite=effective_sqlite,
    )
    prev_state = load_mirror_state(user_root=user_root, source_id=source_id)
    remote_files, remote_source, active_client, warning = _resolve_remote_files_for_folder(
        remote_folder_id,
        user_root=user_root,
        remote_manifest_path=remote_manifest_arg,
        allow_network=bool(apply or (not remote_manifest_arg and remote_folder_id)),
        drive_client=drive_client,
    )

    plan = compute_sync_plan(
        local_files=scan["files"],
        remote_files=remote_files,
        prev_state=prev_state,
        direction="up",
        skipped_security=scan["skipped_blocked"],
        skipped_sqlite=scan["skipped_sqlite"],
        skipped_too_large=scan["skipped_too_large"],
        skipped_extension=scan["skipped_extension"],
        excluded=scan["excluded"],
    )

    if not apply:
        res: Dict[str, Any] = {
            "ok": True,
            "dry_run": True,
            "action": "sync-up",
            "message": "Modalità dry-run (safe-by-default). Aggiungi --apply per eseguire gli upload su Google Drive.",
            "local_dir": str(local_dir),
            "include_sqlite": effective_sqlite,
            "remote_source": remote_source,
            "remote_folder_id": remote_folder_id,
            **plan,
        }
        if warning:
            res["warning"] = warning
        return res

    if active_client is None:
        active_client = _resolve_drive_client(user_root=user_root, drive_client=drive_client)
    if active_client is None:
        raise RuntimeError(_missing_drive_backend_message("sync-up --apply"))

    folder_cache: Dict[Tuple[str, ...], str] = {}
    new_state = dict(prev_state)
    uploaded: List[Dict[str, Any]] = []
    conflicts_preserved: List[Dict[str, Any]] = []

    for item in plan["upload"]:
        rel = item["rel_path"]
        loc = scan["files"][rel]
        loc_path = Path(loc["abs_path"])
        rel_parts = Path(rel).parts
        parent_parts = rel_parts[:-1]
        filename = rel_parts[-1]
        target_folder_id = (
            active_client.ensure_folder_path(remote_folder_id, parent_parts, folder_cache)
            if parent_parts
            else remote_folder_id
        )

        if loc.get("is_sqlite"):
            with sqlite_atomic_snapshot(loc_path) as snap_path:
                drive_id = active_client.upload_file(
                    target_folder_id,
                    snap_path,
                    mime_type="application/x-sqlite3",
                    filename=filename,
                )
        else:
            drive_id = active_client.upload_file(
                target_folder_id,
                loc_path,
                filename=filename,
            )

        new_state[rel] = {
            "sha256": loc["sha256"],
            "md5": loc["md5"],
            "size": loc["size"],
            "mtime": loc["mtime"],
            "drive_file_id": drive_id,
            "synced_at": _now_iso(),
        }
        uploaded.append({
            "rel_path": rel,
            "drive_file_id": drive_id,
            "sha256": loc["sha256"],
            "is_sqlite": bool(loc.get("is_sqlite")),
        })

    for c_item in plan["conflict"]:
        rel = c_item["rel_path"]
        loc_path = (local_dir / Path(rel)).resolve()
        loc_path.relative_to(local_dir)
        preserved_path: Optional[str] = None
        drive_id = str(c_item.get("drive_file_id") or "")
        if drive_id:
            conflict_copy = make_conflict_path(loc_path)
            active_client.download_file(drive_id, conflict_copy)
            preserved_path = str(conflict_copy)
        conflicts_preserved.append({
            "rel_path": rel,
            "reason": c_item.get("reason", "conflict"),
            "preserved_remote_copy": preserved_path,
        })

    state_file = save_mirror_state(
        new_state,
        user_root=user_root,
        remote_folder_id=remote_folder_id,
        source_id=source_id,
    )
    return {
        "ok": True,
        "dry_run": False,
        "action": "sync-up",
        "local_dir": str(local_dir),
        "remote_folder_id": remote_folder_id,
        "state_file": str(state_file),
        "uploaded": uploaded,
        "conflicts_preserved": conflicts_preserved,
        "summary": {
            "uploaded": len(uploaded),
            "conflicts": len(conflicts_preserved),
            "unchanged": len(plan["unchanged"]),
            "skipped_blocked": len(plan["skipped_blocked"]),
            "skipped_security": len(plan["skipped_security"]),
            "skipped_too_large": len(plan["skipped_too_large"]),
            "skipped_extension": len(plan["skipped_extension"]),
            "skipped_sqlite": len(plan["skipped_sqlite"]),
        },
    }


def cmd_sync_down(
    user_root: Optional[Path],
    apply: bool = False,
    local_dir_arg: Optional[str] = None,
    remote_manifest_arg: Optional[str] = None,
    include_sqlite: bool = False,
    source_id: Optional[str] = None,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}

    if source_id:
        src = _get_source_by_id(source_id, user_root=user_root)
        remote_folder_id = str(src.get("remote_folder_id") or "").strip()
        effective_sqlite = bool(include_sqlite or src.get("include_sqlite", False))
        local_dir = _resolve_local_dir(local_dir_arg or src.get("local_path"), user_root)
        max_mb = src.get("max_file_mb", DEFAULT_MAX_FILE_MB)
        ext_prof = src.get("extensions_profile") or "office"
        allowed_exts = src.get("allowed_extensions") or []
    else:
        remote_folder_id = str(dm_cfg.get("remote_folder_id") or "").strip()
        effective_sqlite = bool(include_sqlite or dm_cfg.get("sync_sqlite", False))
        local_dir = _resolve_local_dir(local_dir_arg, user_root)
        max_mb = DEFAULT_MAX_FILE_MB
        ext_prof = "office"
        allowed_exts = []

    if apply and not remote_folder_id:
        raise ValueError(
            "remote_folder_id non configurato. "
            "Esegui prima: python tools/drive_mirror.py init-remote --folder-name <nome> --apply"
        )

    scan = scan_local_directory_detailed(
        local_dir,
        max_file_mb=max_mb,
        extensions_profile=ext_prof,
        allowed_extensions=allowed_exts,
        include_sqlite=effective_sqlite,
    )
    prev_state = load_mirror_state(user_root=user_root, source_id=source_id)
    remote_files, remote_source, active_client, warning = _resolve_remote_files_for_folder(
        remote_folder_id,
        user_root=user_root,
        remote_manifest_path=remote_manifest_arg,
        allow_network=bool(apply or (not remote_manifest_arg and remote_folder_id)),
        drive_client=drive_client,
    )

    plan = compute_sync_plan(
        local_files=scan["files"],
        remote_files=remote_files,
        prev_state=prev_state,
        direction="down",
        skipped_security=scan["skipped_blocked"],
        skipped_sqlite=scan["skipped_sqlite"],
        skipped_too_large=scan["skipped_too_large"],
        skipped_extension=scan["skipped_extension"],
        excluded=scan["excluded"],
    )

    if not apply:
        res: Dict[str, Any] = {
            "ok": True,
            "dry_run": True,
            "action": "sync-down",
            "message": "Modalità dry-run (safe-by-default). Aggiungi --apply per scaricare i file da Google Drive.",
            "local_dir": str(local_dir),
            "include_sqlite": effective_sqlite,
            "remote_source": remote_source,
            "remote_folder_id": remote_folder_id,
            **plan,
        }
        if warning:
            res["warning"] = warning
        return res

    if active_client is None:
        active_client = _resolve_drive_client(user_root=user_root, drive_client=drive_client)
    if active_client is None:
        raise RuntimeError(_missing_drive_backend_message("sync-down --apply"))

    new_state = dict(prev_state)
    downloaded: List[Dict[str, Any]] = []
    conflicts_preserved: List[Dict[str, Any]] = []

    for item in plan["download"]:
        rel = item["rel_path"]
        if not is_safe_relative_path(rel):
            continue
        dest_path = (local_dir / Path(rel)).resolve()
        dest_path.relative_to(local_dir)
        drive_id = str(item.get("drive_file_id") or "")
        if not drive_id:
            continue
        sha_hex, md5_hex, f_size, f_mtime = _download_atomic_with_client(active_client, drive_id, dest_path)
        new_state[rel] = {
            "sha256": sha_hex,
            "md5": md5_hex,
            "size": f_size,
            "mtime": f_mtime,
            "drive_file_id": drive_id,
            "synced_at": _now_iso(),
        }
        downloaded.append({
            "rel_path": rel,
            "drive_file_id": drive_id,
            "sha256": sha_hex,
        })

    for c_item in plan["conflict"]:
        rel = c_item["rel_path"]
        if not is_safe_relative_path(rel):
            continue
        dest_path = (local_dir / Path(rel)).resolve()
        dest_path.relative_to(local_dir)
        drive_id = str(c_item.get("drive_file_id") or "")
        preserved_copy: Optional[str] = None
        if dest_path.is_file():
            conflict_copy = make_conflict_path(dest_path)
            shutil.copy2(dest_path, conflict_copy)
            preserved_copy = str(conflict_copy)
        if drive_id:
            sha_hex, md5_hex, f_size, f_mtime = _download_atomic_with_client(active_client, drive_id, dest_path)
            new_state[rel] = {
                "sha256": sha_hex,
                "md5": md5_hex,
                "size": f_size,
                "mtime": f_mtime,
                "drive_file_id": drive_id,
                "synced_at": _now_iso(),
            }
        conflicts_preserved.append({
            "rel_path": rel,
            "reason": c_item.get("reason", "conflict"),
            "preserved_local_copy": preserved_copy,
            "drive_file_id": drive_id,
        })

    state_file = save_mirror_state(
        new_state,
        user_root=user_root,
        remote_folder_id=remote_folder_id,
        source_id=source_id,
    )
    return {
        "ok": True,
        "dry_run": False,
        "action": "sync-down",
        "local_dir": str(local_dir),
        "remote_folder_id": remote_folder_id,
        "state_file": str(state_file),
        "downloaded": downloaded,
        "conflicts_preserved": conflicts_preserved,
        "summary": {
            "downloaded": len(downloaded),
            "conflicts": len(conflicts_preserved),
            "unchanged": len(plan["unchanged"]),
            "skipped_blocked": len(plan["skipped_blocked"]),
            "skipped_security": len(plan["skipped_security"]),
            "skipped_too_large": len(plan["skipped_too_large"]),
            "skipped_extension": len(plan["skipped_extension"]),
            "skipped_sqlite": len(plan["skipped_sqlite"]),
        },
    }


def cmd_init_remote(
    user_root: Optional[Path],
    folder_name: str,
    apply: bool = False,
    drive_client: Optional[DriveClient] = None,
) -> Dict[str, Any]:
    clean_name = folder_name.strip()
    if not clean_name:
        raise ValueError("Il parametro --folder-name non può essere vuoto.")

    cfg_path = wp.get_local_machine_config_path(user_root=user_root, engine_root=_ENGINE_ROOT)
    local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=_ENGINE_ROOT)

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "action": "init-remote",
            "folder_name": clean_name,
            "config_path": str(cfg_path),
            "would_update_config": {
                "drive_mirror": {
                    "enabled": True,
                    "mode": "api_mirror",
                    "remote_folder_name": clean_name,
                    "remote_folder_id": "<resolved_or_created_on_apply>",
                }
            },
            "message": "Modalità dry-run (safe-by-default): nessuna scrittura su Google Drive né su local_machine.json. Aggiungi --apply per confermare.",
        }

    folder_res = create_or_find_remote_folder(
        clean_name,
        user_root=user_root,
        dry_run=False,
        drive_client=drive_client,
    )
    folder_id = folder_res["remote_folder_id"]
    created = bool(folder_res["created"])

    dm_sec = dict(local_cfg.get("drive_mirror") or {})
    dm_sec.update({
        "enabled": True,
        "mode": "api_mirror",
        "remote_folder_name": clean_name,
        "remote_folder_id": folder_id,
    })
    local_cfg["drive_mirror"] = dm_sec
    saved_path = wp.save_local_machine_config(local_cfg, user_root=user_root, engine_root=_ENGINE_ROOT)

    return {
        "ok": True,
        "dry_run": False,
        "action": "init-remote",
        "folder_name": clean_name,
        "remote_folder_id": folder_id,
        "created_on_drive": created,
        "config_path": str(saved_path),
        "drive_mirror": dm_sec,
    }


# ============================================================================
# FORMATTAZIONE TESTO & CLI
# ============================================================================

def _print_human(result: Dict[str, Any]) -> None:
    if result.get("quiet") and result.get("ok"):
        return

    action = str(result.get("action") or ("status" if "auth" in result else "result"))

    if action == "status":
        dm = result.get("drive_mirror", {})
        paths = result.get("paths", {})
        auth = result.get("auth", {})
        oauth = auth.get("oauth", {})
        st = result.get("state", {})
        sched = result.get("scheduler", {})
        sources = result.get("sources") or []
        print("=== DRIVE MIRROR STATUS (OFFLINE / READ-ONLY) ===")
        print(f"User Root         : {result.get('user_root')}")
        print(f"Work Dir          : {paths.get('resolved_work_dir') or 'NON CONFIGURATA'} (exists={paths.get('work_dir_exists')})")
        print(f"Sources           : {len(sources)}")
        for s in sources:
            print(
                f"  - {s['id']} ({s['label']}): mode={s['mode']} enabled={s['enabled']} "
                f"remote_ready={s['remote_ready']} max_mb={s['max_file_mb']} prof={s['extensions_profile']}"
            )
        print(f"Scheduler         : enabled={sched.get('scheduler_enabled')} interval={sched.get('interval_minutes')}m task={sched.get('task_name')}")
        print(f"Legacy Mirror     : enabled={dm.get('enabled')} mode={dm.get('mode')} folder={dm.get('remote_folder_name') or '-'}")
        print(
            f"OAuth Standalone  : found={oauth.get('token_found')} "
            f"independent={oauth.get('independent_from_antigravity')} "
            f"drive_scope={oauth.get('has_drive_scope')} "
            f"refresh={oauth.get('has_refresh_token')} "
            f"file={oauth.get('token_file') or '-'}"
        )
        print(f"State File        : {st.get('state_file')} (tracked={st.get('tracked_files')})")
        return

    if action == "sources":
        print("=== DRIVE MIRROR SOURCES ===")
        for s in result.get("sources") or []:
            print(
                f"- {s['id']:<20} | {s['label']} | mode={s['mode']} | enabled={s['enabled']} | "
                f"remote_ready={s['remote_ready']} | local={s['local_path'] or '-'}"
            )
        return

    if action == "auth-status":
        print("=== DRIVE MIRROR AUTH-STATUS ===")
        print(f"Token Found       : {result.get('token_found')} ({result.get('token_file') or '-'})")
        print(f"Location Type     : {result.get('location_type')}")
        print(f"Standalone Indep. : {result.get('independent_from_antigravity')}")
        print(f"Drive Scope       : {result.get('has_drive_scope')} | Refresh Token: {result.get('has_refresh_token')}")
        print(
            f"gdrive CLI (0-GCP): {result.get('gdrive_cli_available')} "
            f"(remote_ready={result.get('remote_ready_via_gdrive_cli')})"
        )
        print(f"Recommended PMI   : {result.get('recommended_pmi_mode')}")
        if result.get("refresh_verified") is not None:
            print(f"Refresh Verified  : {result.get('refresh_verified')} (invalid_grant={result.get('invalid_grant')})")
        for note in result.get("notes") or []:
            print(f"[NOTE] {note}")
        if result.get("message"):
            print(f"[INFO] {result['message']}")
        return

    if action == "auth-login":
        mode_lbl = "DRY-RUN" if result.get("dry_run") else "COMPLETED"
        print(f"=== DRIVE MIRROR AUTH-LOGIN [{mode_lbl}] ===")
        print(f"Target Token      : {result.get('target_token_path')}")
        if result.get("auth_url"):
            print(f"Auth URL          : {result.get('auth_url')}")
        if result.get("message"):
            print(f"[INFO] {result['message']}")
        return

    if action == "remote-list":
        print(f"=== REMOTE-LIST [{result.get('source_id')}] ({result.get('count')} file) ===")
        for item in result.get("files") or []:
            print(f"  {item['rel_path']}  ({item['size']} B, id={item['id']})")
        return

    if action == "remote-get":
        print(f"=== REMOTE-GET [{result.get('source_id')}] ===")
        print(f"Remote Path       : {result.get('remote_path')}")
        print(f"Local Path        : {result.get('local_path')} ({result.get('size')} B)")
        return

    if action == "remote-put":
        mode_lbl = "DRY-RUN" if result.get("dry_run") else "APPLIED"
        print(f"=== REMOTE-PUT [{result.get('source_id')}] [{mode_lbl}] ===")
        print(f"Local File        : {result.get('local_file')}")
        print(f"Remote Path       : {result.get('remote_path')} (op={result.get('operation')})")
        if result.get("drive_file_id"):
            print(f"Drive File ID     : {result.get('drive_file_id')}")
        if result.get("message"):
            print(f"[INFO] {result['message']}")
        return

    if action == "init-remote":
        mode_lbl = "DRY-RUN" if result.get("dry_run") else "APPLIED"
        print(f"=== DRIVE MIRROR INIT-REMOTE [{mode_lbl}] ===")
        print(f"Folder Name       : {result.get('folder_name')}")
        if result.get("remote_folder_id"):
            print(f"Remote Folder ID  : {result.get('remote_folder_id')} (created={result.get('created_on_drive')})")
        print(f"Config Path       : {result.get('config_path')}")
        if result.get("message"):
            print(f"Info              : {result.get('message')}")
        return

    if action == "sync":
        if result.get("skipped_locked"):
            print(f"[LOCKED] {result.get('message')}")
            return
        mode_lbl = "DRY-RUN" if result.get("dry_run") else "APPLIED"
        print(f"=== DRIVE MIRROR SYNC [{mode_lbl}] ===")
        totals = result.get("totals") or {}
        for k, v in totals.items():
            print(f"  {k:<18}: {v}")
        for sr in result.get("sources") or []:
            print(f"  [{sr.get('source_id')}] status={sr.get('status')} mode={sr.get('mode')}")
        if result.get("message"):
            print(f"[INFO] {result['message']}")
        return

    mode_lbl = "DRY-RUN" if result.get("dry_run") else "APPLIED"
    print(f"=== DRIVE MIRROR {action.upper()} [{mode_lbl}] ===")
    if result.get("local_dir"):
        print(f"Local Dir         : {result.get('local_dir')}")
    if result.get("remote_source"):
        print(f"Remote Source     : {result.get('remote_source')}")
    summary = result.get("summary") or {}
    for k, v in summary.items():
        print(f"  {k:<18}: {v}")
    if result.get("warning"):
        print(f"[WARN] {result['warning']}")
    if result.get("message"):
        print(f"[INFO] {result['message']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="tools/drive_mirror.py - Mirror multi-sorgente safe-by-default e accesso on-demand Google Drive"
    )
    parser.add_argument("--user-root", dest="user_root", default=None, help="Root utente esplicita (override)")
    parser.add_argument("--json", action="store_true", default=False, help="Output formattato in JSON")

    sub = parser.add_subparsers(dest="command", help="Sottocomando da eseguire")

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--user-root", dest="user_root", default=argparse.SUPPRESS)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # status
    p_status = sub.add_parser("status", help="Stato offline configurazione, sorgenti, auth Drive, health e state")
    _add_common(p_status)

    # sources
    p_sources = sub.add_parser("sources", help="Elenca sorgenti unite (profilo_azienda.json + local_machine.json)")
    _add_common(p_sources)

    # plan
    p_plan = sub.add_parser("plan", help="Calcola il piano di sincronizzazione (100% dry-run)")
    p_plan.add_argument("--source", dest="source_id", default=None, help="ID sorgente specifica")
    p_plan.add_argument("--direction", choices=("up", "down", "both"), default="both")
    p_plan.add_argument("--local-dir", dest="local_dir", default=None)
    p_plan.add_argument("--remote-manifest", dest="remote_manifest", default=None)
    p_plan.add_argument("--include-sqlite", action="store_true", default=False)
    p_plan.add_argument("--max-file-mb", dest="max_file_mb", type=float, default=None)
    p_plan.add_argument("--extensions-profile", dest="extensions_profile", default=None)
    _add_common(p_plan)

    # sync (bidirezionale multi-sorgente)
    p_sync = sub.add_parser("sync", help="Sync bidirezionale multi-sorgente sicuro (dry-run senza --apply)")
    p_sync.add_argument("--source", dest="source_id", default=None, help="Sincronizza solo questa sorgente")
    p_sync.add_argument("--dry-run", action="store_true", default=False)
    p_sync.add_argument("--apply", action="store_true", default=False)
    p_sync.add_argument("--quiet", action="store_true", default=False)
    p_sync.add_argument("--remote-manifest", dest="remote_manifest", default=None)
    _add_common(p_sync)

    # remote-list
    p_rlist = sub.add_parser("remote-list", help="Lista ricorsiva file su Google Drive senza scaricare (VM remota)")
    p_rlist.add_argument("--source", dest="source_id", required=True, help="ID sorgente dal profilo")
    p_rlist.add_argument("--query", default=None, help="Filtro substring case-insensitive sul percorso")
    _add_common(p_rlist)

    # remote-get
    p_rget = sub.add_parser("remote-get", help="Scarica on-demand un singolo file da Google Drive")
    p_rget.add_argument("--source", dest="source_id", required=True, help="ID sorgente dal profilo")
    p_rget.add_argument("--remote-path", dest="remote_path", required=True, help="Percorso relativo su Drive")
    p_rget.add_argument("--out", dest="out_path", default=None, help="Percorso destinazione locale")
    _add_common(p_rget)

    # remote-put
    p_rput = sub.add_parser("remote-put", help="Carica/aggiorna un singolo file su Drive (dry-run senza --apply)")
    p_rput.add_argument("--source", dest="source_id", required=True, help="ID sorgente dal profilo")
    p_rput.add_argument("--local-file", dest="local_file", required=True, help="File locale da caricare")
    p_rput.add_argument("--remote-path", dest="remote_path", default=None, help="Percorso relativo su Drive")
    p_rput.add_argument("--dry-run", action="store_true", default=False)
    p_rput.add_argument("--apply", action="store_true", default=False)
    _add_common(p_rput)

    # auth-status
    p_auth_st = sub.add_parser("auth-status", help="Ispeziona auth OAuth standalone Google Drive (zero segreti)")
    p_auth_st.add_argument("--verify-refresh", action="store_true", default=False, help="Verifica refresh token via OAuth2")
    _add_common(p_auth_st)

    # auth-login
    p_auth_in = sub.add_parser("auth-login", help="Login OAuth2 Installed App standalone (scope drive offline)")
    p_auth_in.add_argument("--client-secret", dest="client_secret", default=None)
    p_auth_in.add_argument("--out-token", dest="out_token", default=None)
    p_auth_in.add_argument("--timeout", type=int, default=300)
    p_auth_in.add_argument("--dry-run", action="store_true", default=False)
    p_auth_in.add_argument("--no-browser", action="store_true", default=False)
    _add_common(p_auth_in)

    # sync-up (legacy / unidirezionale)
    p_up = sub.add_parser("sync-up", help="Sincronizza locale -> Google Drive (dry-run senza --apply)")
    p_up.add_argument("--source", dest="source_id", default=None)
    p_up.add_argument("--dry-run", action="store_true", default=False)
    p_up.add_argument("--apply", action="store_true", default=False)
    p_up.add_argument("--local-dir", dest="local_dir", default=None)
    p_up.add_argument("--remote-manifest", dest="remote_manifest", default=None)
    p_up.add_argument("--include-sqlite", action="store_true", default=False)
    _add_common(p_up)

    # sync-down (legacy / unidirezionale)
    p_down = sub.add_parser("sync-down", help="Sincronizza Google Drive -> locale (dry-run senza --apply)")
    p_down.add_argument("--source", dest="source_id", default=None)
    p_down.add_argument("--dry-run", action="store_true", default=False)
    p_down.add_argument("--apply", action="store_true", default=False)
    p_down.add_argument("--local-dir", dest="local_dir", default=None)
    p_down.add_argument("--remote-manifest", dest="remote_manifest", default=None)
    p_down.add_argument("--include-sqlite", action="store_true", default=False)
    _add_common(p_down)

    # init-remote (legacy)
    p_init = sub.add_parser("init-remote", help="Inizializza cartella remota Drive e aggiorna local_machine.json (dry-run senza --apply)")
    p_init.add_argument("--folder-name", required=True, help="Nome della cartella radice su Google Drive")
    p_init.add_argument("--apply", action="store_true", default=False)
    _add_common(p_init)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 1

    user_root = Path(args.user_root).expanduser().resolve() if getattr(args, "user_root", None) else None
    json_mode = bool(getattr(args, "json", False))

    try:
        if args.command == "status":
            res = cmd_status(user_root=user_root)
        elif args.command == "sources":
            res = cmd_sources(user_root=user_root)
        elif args.command == "plan":
            res = cmd_plan(
                user_root=user_root,
                direction=args.direction,
                local_dir_arg=args.local_dir,
                remote_manifest_arg=args.remote_manifest,
                include_sqlite=bool(args.include_sqlite),
                source_id=args.source_id,
                max_file_mb=args.max_file_mb,
                extensions_profile=args.extensions_profile,
            )
        elif args.command == "sync":
            apply_mode = bool(args.apply) and not bool(args.dry_run)
            res = cmd_sync(
                user_root=user_root,
                source_id=args.source_id,
                apply=apply_mode,
                quiet=bool(args.quiet),
                remote_manifest_arg=args.remote_manifest,
            )
        elif args.command == "remote-list":
            res = cmd_remote_list(
                source_id=args.source_id,
                user_root=user_root,
                query=args.query,
            )
        elif args.command == "remote-get":
            res = cmd_remote_get(
                source_id=args.source_id,
                remote_path=args.remote_path,
                user_root=user_root,
                out_path=args.out_path,
            )
        elif args.command == "remote-put":
            apply_mode = bool(args.apply) and not bool(args.dry_run)
            res = cmd_remote_put(
                source_id=args.source_id,
                local_file=args.local_file,
                remote_path=args.remote_path,
                user_root=user_root,
                apply=apply_mode,
            )
        elif args.command == "auth-status":
            res = inspect_standalone_auth(
                user_root=user_root,
                verify_refresh=bool(args.verify_refresh),
            )
        elif args.command == "auth-login":
            res = cmd_auth_login(
                user_root=user_root,
                client_secret_arg=args.client_secret,
                out_token_arg=args.out_token,
                timeout=int(args.timeout),
                dry_run=bool(args.dry_run),
                no_browser=bool(args.no_browser),
                json_mode=json_mode,
            )
        elif args.command == "sync-up":
            apply_mode = bool(args.apply) and not bool(args.dry_run)
            res = cmd_sync_up(
                user_root=user_root,
                apply=apply_mode,
                local_dir_arg=args.local_dir,
                remote_manifest_arg=args.remote_manifest,
                include_sqlite=bool(args.include_sqlite),
                source_id=args.source_id,
            )
        elif args.command == "sync-down":
            apply_mode = bool(args.apply) and not bool(args.dry_run)
            res = cmd_sync_down(
                user_root=user_root,
                apply=apply_mode,
                local_dir_arg=args.local_dir,
                remote_manifest_arg=args.remote_manifest,
                include_sqlite=bool(args.include_sqlite),
                source_id=args.source_id,
            )
        elif args.command == "init-remote":
            res = cmd_init_remote(
                user_root=user_root,
                folder_name=args.folder_name,
                apply=bool(args.apply),
            )
        else:
            parser.error(f"Comando non supportato: {args.command}")
            return 2

        if json_mode:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            _print_human(res)
        return 0 if res.get("ok", True) else 1

    except FileNotEligibleError as exc:
        if json_mode:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "eligible": False,
                        "rel_path": exc.rel_path,
                        "category": exc.category,
                        "reason": exc.reason,
                        "error": str(exc),
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(f"[ESCLUSO] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        if json_mode:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
