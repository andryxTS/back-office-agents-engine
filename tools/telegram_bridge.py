#!/usr/bin/env python3
"""Standalone cross-platform Telegram Bridge & Event Multiplexer (Disk-Based Consumer).

Supports:
- `wait`: Single-instance disk waiter polling `events_pending/` (zero Telegram HTTP calls),
  with poller health check (`poller_down`), FIFO atomic consumption into `events_processing/`,
  Smart Context Routing, and `idle` timeout.
- `ack`: Acknowledge processed event(s) in `events_processing/` (preserving `assets/` + TTL cleanup).
- `status`: Consolidated JSON status of poller health, locks, queues, assets, offset, and daemons.
- `send`: Send a Telegram message via `sendMessage`.
- `notify`: Daemon helper to enqueue an event in `events_pending/` and ping `/notify` best-effort.
- `heartbeat-report`: Diagnostic & stale-lock auto-recovery report.

Zero external dependencies (Python 3.11+ stdlib only).
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import telegram_users_manager as tum  # noqa: E402
import user_repo_git  # noqa: E402
import workspace_paths  # noqa: E402

# Ensure UTF-8 stdout on Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

DEFAULT_MAX_WAIT = 540
DEFAULT_PORT = 8765
DEFAULT_POLL_TIMEOUT = 25
DEFAULT_POLL_INTERVAL = 0.5
DEFAULT_COALESCE_MS = 1000
DEFAULT_HEALTH_STALE_SECONDS = 90.0
DEFAULT_REQUEUE_STALE_SECONDS = 600.0
DEFAULT_ASSET_TTL_HOURS = 24.0
DEFAULT_STATE_DIR = Path.home() / ".gemini" / "telegram_bridge"
SESSION_TIMEOUT_SECONDS = 1200  # 20 minutes
SESSION_HANDOVER_FILENAME = "session_handover.json"
HANDOVER_MAX_MESSAGES = 20
HANDOVER_MAX_MEDIA = 12
HANDOVER_MAX_TEXT_CHARS = 450
HANDOVER_MAX_JSON_BYTES = 16384

NEW_SESSION_TRIGGERS = {
    "/nuova",
    "/new",
    "avvia nuova chat",
    "nuova chat",
    "nuova sessione",
    "ricomincia",
}

CONTINUE_SESSION_TRIGGERS = {
    "/continua",
    "/continue",
    "continua la chat",
    "continua la sessione",
    "riprendi",
}


# ---------------------------------------------------------------------------
# Paths & Atomic IO
# ---------------------------------------------------------------------------

def get_state_dir(cli_state_dir: str | None = None) -> Path:
    """Resolve the state directory (holds wait.lock)."""
    raw = (
        cli_state_dir
        or os.environ.get("TELEGRAM_BRIDGE_STATE_DIR")
        or os.environ.get("BACKOFFICE_TELEGRAM_DIR")
    )
    if raw:
        path = Path(raw).expanduser().resolve()
    else:
        path = Path.home() / ".gemini" / "telegram_bridge"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_data_dir(state_dir: Path, cli_data_dir: str | None = None) -> Path:
    """Resolve the runtime data directory (media, .offset.json, events_pending, events_processing, routing_state)."""
    raw = cli_data_dir or os.environ.get("TELEGRAM_BRIDGE_DATA_DIR")
    if raw:
        path = Path(raw).expanduser().resolve()
    else:
        path = state_dir / "data"
    path.mkdir(parents=True, exist_ok=True)
    (path / "events_pending").mkdir(parents=True, exist_ok=True)
    (path / "events_processing").mkdir(parents=True, exist_ok=True)
    return path


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically using a temporary file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


atomic_write_json = _atomic_write_json


def cleanup_expired_assets(data_dir: Path, ttl_hours: float = DEFAULT_ASSET_TTL_HOURS) -> int:
    """Recursively remove subdirectories under events_pending/assets/ older than ttl_hours."""
    assets_root = data_dir / "events_pending" / "assets"
    if not assets_root.is_dir():
        return 0
    cutoff = time.time() - (max(float(ttl_hours), 0.0) * 3600.0)
    removed = 0
    try:
        children = list(assets_root.iterdir())
    except Exception:
        return 0
    for child in children:
        if not child.is_dir():
            continue
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child)
                removed += 1
        except Exception:
            continue
    return removed


def requeue_stale_processing_events(
    data_dir: Path,
    stale_seconds: float = DEFAULT_REQUEUE_STALE_SECONDS,
) -> list[str]:
    """Move stale JSON files in events_processing/ older than stale_seconds back to events_pending/."""
    if stale_seconds <= 0:
        return []
    processing_dir = data_dir / "events_processing"
    pending_dir = data_dir / "events_pending"
    if not processing_dir.is_dir():
        return []
    pending_dir.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - float(stale_seconds)
    requeued: list[str] = []
    for path in sorted(processing_dir.glob("*.json")):
        if not path.is_file():
            continue
        try:
            if path.stat().st_mtime <= cutoff:
                dest = pending_dir / path.name
                os.replace(path, dest)
                requeued.append(path.name)
        except Exception:
            continue
    return requeued


def _read_json(path: Path, default: Any = None) -> Any:
    """Read JSON from path, returning default if missing or corrupt."""
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Rolling Session Handover (Cross-Shift Continuity + Telegram file_id)
# ---------------------------------------------------------------------------

def _session_handover_path(data_dir: Path) -> Path:
    return data_dir / SESSION_HANDOVER_FILENAME


def load_session_handover(data_dir: Path) -> dict[str, Any]:
    """Load `<data_dir>/session_handover.json` returning a normalized structure."""
    raw = _read_json(_session_handover_path(data_dir), default=None)
    if not isinstance(raw, dict):
        return {"messages": [], "recent_media": [], "updated_at": 0.0, "last_synced_at": 0.0}
    messages = raw.get("messages") if isinstance(raw.get("messages"), list) else []
    recent_media = raw.get("recent_media") if isinstance(raw.get("recent_media"), list) else []
    try:
        updated_at = float(raw.get("updated_at") or 0.0)
    except Exception:
        updated_at = 0.0
    try:
        last_synced_at = float(raw.get("last_synced_at") or 0.0)
    except Exception:
        last_synced_at = 0.0
    return {
        "messages": [m for m in messages if isinstance(m, dict)][-HANDOVER_MAX_MESSAGES:],
        "recent_media": [m for m in recent_media if isinstance(m, dict)][-HANDOVER_MAX_MEDIA:],
        "updated_at": updated_at,
        "last_synced_at": last_synced_at,
    }


def _is_ack_placeholder_message(text: str, media: list[dict[str, Any]] | None) -> bool:
    if media:
        return False
    stripped = (text or "").strip()
    return stripped == "⏳ Ricevuto, ci sto lavorando..." or stripped.startswith("⏳ Ricevuto")


# ---------------------------------------------------------------------------
# Intermittent Native Typing Indicator Sessions (Disk-Backed Coordination)
# ---------------------------------------------------------------------------

TYPING_ACTIVE_DIRNAME = "typing_active"
DEFAULT_TYPING_MAX_TTL_SECONDS = 240.0
KEEP_TYPING_MAX_TTL_SECONDS = 480.0
DEFAULT_TYPING_FALLBACK_DELAY_SECONDS = 35.0
DEFAULT_TYPING_FALLBACK_TEXT = "Sto completando la richiesta, ti scrivo appena pronto."
LONG_TASK_ACK_HINT = (
    "Se questa richiesta richiederà >30s (ricerche multi-file/Drive, generazione PDF/documenti, "
    "procedure PROC-xxx, elaborazioni audio/video/MIDI o delega a Worker), prima di avviare i tool "
    "pesanti invia subito 1 breve messaggio naturale e contestuale con "
    "`telegram_bridge.py send --chat-id <id> --text \"...\" --keep-typing` annunciando su cosa "
    "stai lavorando (mai frasi generiche tipo 'Ricevuto...'). Per risposte rapide (<30s) rispondi "
    "direttamente senza preavviso."
)
TYPING_TELEGRAM_DURATION_SECONDS = 5.0
TYPING_SHORT_ACK_TEXTS = frozenset({
    "ok",
    "va bene",
    "grazie",
    "perfetto",
    "ricevuto",
    "si",
    "sì",
    "ottimo",
    "benissimo",
    "capito",
    "👍",
    "👌",
    "🙏",
    "✅",
})


def is_short_ack_message(text: str, media: list[Any] | None = None) -> bool:
    """Return True for short acknowledgement messages without media attachments."""
    if media:
        return False
    norm = (text or "").strip().rstrip(".!,").strip().lower()
    return norm in TYPING_SHORT_ACK_TEXTS


def _typing_session_path(data_dir: Path, bot_role: str, chat_id: str) -> Path:
    norm_role = _normalize_bot_role(bot_role)
    safe_chat = re.sub(r"[^A-Za-z0-9_-]", "_", str(chat_id or "").strip()) or "unknown"
    return data_dir / TYPING_ACTIVE_DIRNAME / f"{norm_role}_{safe_chat}.json"


def start_typing_session(
    data_dir: Path,
    *,
    bot_role: str = "assistant",
    chat_id: str,
    ttl_seconds: float = DEFAULT_TYPING_MAX_TTL_SECONDS,
    now_ts: float | None = None,
    announced: bool = False,
) -> dict[str, Any]:
    """Create or refresh an active typing indicator marker on disk."""
    now = float(time.time() if now_ts is None else now_ts)
    ttl = max(5.0, float(ttl_seconds))
    norm_role = _normalize_bot_role(bot_role)
    payload: dict[str, Any] = {
        "bot_role": norm_role,
        "chat_id": str(chat_id),
        "started_at": now,
        "expires_at": now + ttl,
        "ttl_seconds": ttl,
        "announced": bool(announced),
    }
    _atomic_write_json(_typing_session_path(data_dir, norm_role, str(chat_id)), payload)
    return payload


def mark_typing_session_announced(
    data_dir: Path,
    *,
    bot_role: str = "assistant",
    chat_id: str,
    now_ts: float | None = None,
) -> bool:
    """Mark an existing non-expired typing session as announced without creating a new one."""
    now = float(time.time() if now_ts is None else now_ts)
    path = _typing_session_path(data_dir, bot_role, str(chat_id))
    data = _read_json(path, default=None)
    if not isinstance(data, dict):
        return False
    try:
        expires_at = float(data.get("expires_at") or 0.0)
    except Exception:
        expires_at = 0.0
    if now >= expires_at:
        return False
    data["announced"] = True
    data["announced_at"] = now
    _atomic_write_json(path, data)
    return True


def stop_typing_session(
    data_dir: Path,
    *,
    bot_role: str | None = None,
    chat_id: str,
) -> bool:
    """Remove active typing marker(s) for `chat_id`. Returns True if at least one was removed."""
    if bot_role is None or str(bot_role).strip().lower() in ("", "auto"):
        roles: tuple[str, ...] = ("assistant", "manager")
    else:
        roles = (_normalize_bot_role(bot_role),)
    removed = False
    for role in roles:
        path = _typing_session_path(data_dir, role, str(chat_id))
        try:
            if path.exists():
                path.unlink(missing_ok=True)
                removed = True
        except Exception:
            pass
    return removed


def is_typing_session_active(
    data_dir: Path,
    *,
    bot_role: str = "assistant",
    chat_id: str,
    now_ts: float | None = None,
) -> tuple[bool, dict[str, Any] | None]:
    """Check whether a typing marker exists and has not expired."""
    now = float(time.time() if now_ts is None else now_ts)
    path = _typing_session_path(data_dir, bot_role, str(chat_id))
    data = _read_json(path, default=None)
    if not isinstance(data, dict):
        return False, None
    try:
        expires_at = float(data.get("expires_at") or 0.0)
    except Exception:
        expires_at = 0.0
    if now >= expires_at:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        return False, None
    return True, data


def list_active_typing_sessions(
    data_dir: Path,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Return all non-expired typing session markers, pruning stale or corrupt files."""
    typing_dir = data_dir / TYPING_ACTIVE_DIRNAME
    if not typing_dir.is_dir():
        return []
    now = float(time.time() if now_ts is None else now_ts)
    active: list[dict[str, Any]] = []
    for path in sorted(typing_dir.glob("*.json")):
        if not path.is_file():
            continue
        data = _read_json(path, default=None)
        if not isinstance(data, dict):
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
            continue
        try:
            expires_at = float(data.get("expires_at") or 0.0)
        except Exception:
            expires_at = 0.0
        if now >= expires_at:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
            continue
        active.append(data)
    return active


def _resolve_typing_stop_role(args: argparse.Namespace) -> str | None:
    """Resolve which typing marker role(s) to clear on send/stop (handles single_bot fallback)."""
    bot_arg = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    if bot_arg not in ("assistant", "manager"):
        return None
    if bot_arg == "manager":
        try:
            ast_tok = resolve_bot_token(bot_role="assistant")
            mgr_tok = resolve_bot_token(bot_role="manager")
            if ast_tok and mgr_tok and ast_tok == mgr_tok:
                return None
        except Exception:
            pass
    return bot_arg


def append_session_handover(
    data_dir: Path,
    *,
    direction: str,
    chat_id: str,
    bot_role: str = "assistant",
    sender: str = "",
    text: str = "",
    media: list[dict[str, Any]] | None = None,
    ts: float | None = None,
) -> dict[str, Any]:
    """Append a compact in/out turn to `<data_dir>/session_handover.json` (<= 16 KB, atomic)."""
    state = load_session_handover(data_dir)
    norm_dir = "out" if str(direction).strip().lower() == "out" else "in"
    clean_text = str(text or "").strip()

    compact_media: list[dict[str, Any]] = []
    if isinstance(media, list):
        for item in media:
            if not isinstance(item, dict):
                continue
            m_type = str(item.get("type") or "file").strip()[:24]
            file_id = str(item.get("file_id") or "").strip()[:160]
            filename = str(item.get("filename") or "").strip()[:120]
            if not filename and item.get("path"):
                try:
                    filename = Path(str(item["path"])).name[:120]
                except Exception:
                    filename = ""
            m_rec: dict[str, Any] = {"type": m_type}
            if file_id:
                m_rec["file_id"] = file_id
            if filename:
                m_rec["filename"] = filename
            compact_media.append(m_rec)

    if norm_dir == "out" and _is_ack_placeholder_message(clean_text, compact_media):
        return state
    if not clean_text and not compact_media:
        return state

    now_ts = float(time.time() if ts is None else ts)
    entry: dict[str, Any] = {
        "ts": round(now_ts, 3),
        "dir": norm_dir,
        "chat_id": str(chat_id or ""),
        "bot_role": str(bot_role or "assistant")[:24],
    }
    if sender:
        entry["sender"] = str(sender).strip()[:60]
    if clean_text:
        entry["text"] = clean_text[:HANDOVER_MAX_TEXT_CHARS]
    if compact_media:
        entry["media"] = compact_media[:5]

    messages = list(state["messages"])
    messages.append(entry)
    messages = messages[-HANDOVER_MAX_MESSAGES:]

    recent_media = list(state["recent_media"])
    for m_rec in compact_media:
        fid = m_rec.get("file_id")
        if not fid:
            continue
        recent_media = [x for x in recent_media if x.get("file_id") != fid]
        media_entry: dict[str, Any] = {
            "ts": round(now_ts, 3),
            "dir": norm_dir,
            "chat_id": str(chat_id or ""),
            "bot_role": str(bot_role or "assistant")[:24],
            "type": m_rec.get("type", "file"),
            "file_id": fid,
        }
        if m_rec.get("filename"):
            media_entry["filename"] = m_rec["filename"]
        if clean_text:
            media_entry["caption"] = clean_text[:160]
        recent_media.append(media_entry)
    recent_media = recent_media[-HANDOVER_MAX_MEDIA:]

    updated_at = max(now_ts, time.time())
    new_state: dict[str, Any] = {
        "messages": messages,
        "recent_media": recent_media,
        "updated_at": round(updated_at, 3),
        "last_synced_at": state["last_synced_at"],
    }

    # Trim oldest messages/media until UTF-8 JSON fits <= HANDOVER_MAX_JSON_BYTES
    while len(json.dumps(new_state, ensure_ascii=False).encode("utf-8")) > HANDOVER_MAX_JSON_BYTES:
        if len(new_state["messages"]) > 1:
            new_state["messages"].pop(0)
        elif len(new_state["recent_media"]) > 1:
            new_state["recent_media"].pop(0)
        else:
            break

    _atomic_write_json(_session_handover_path(data_dir), new_state)
    return new_state


# ---------------------------------------------------------------------------
# Token Resolution (Read-Only, Zero-Leak)
# ---------------------------------------------------------------------------

def _find_repo_root() -> Path:
    """Locate the repository root by walking up from this script."""
    current = Path(__file__).resolve().parent
    for candidate in [current, *current.parents]:
        if (candidate / ".git").exists() or (candidate / ".env").exists():
            return candidate
    return Path.cwd()


def _read_dotenv_key(env_path: Path, key_name: str) -> str | None:
    """Parse a key from a .env file without modifying anything."""
    if not env_path.is_file():
        return None
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                key, val = stripped.split("=", 1)
                if key.strip() == key_name:
                    cleaned = val.strip().strip('"').strip("'")
                    if cleaned:
                        return cleaned
    except Exception:
        pass
    return None


def _read_token_from_dotenv(env_path: Path) -> str | None:
    """Parse TELEGRAM_BOT_TOKEN from a .env file without modifying anything."""
    return _read_dotenv_key(env_path, "TELEGRAM_BOT_TOKEN")


def _dotenv_candidates(repo_root: Path) -> list[Path]:
    """Return candidate .env paths (Engine root + sibling back-office-utente* repos)."""
    candidates = [repo_root / ".env"]
    parent = repo_root.parent
    if parent.is_dir():
        for sibling in sorted(parent.glob("back-office-utente*")):
            candidates.append(sibling / ".env")
    return candidates


def _profilo_candidates(repo_root: Path) -> list[Path]:
    """Return candidate profilo_azienda.json paths (local utente/ + sibling repos)."""
    candidates: list[Path] = []
    env_user_dir = os.environ.get("BACKOFFICE_USER_DIR")
    if env_user_dir:
        base = Path(env_user_dir)
        candidates.append(base / "config" / "profilo_azienda.json")
        candidates.append(base / "profilo_azienda.json")
    candidates.append(repo_root / "utente" / "config" / "profilo_azienda.json")
    candidates.append(repo_root / "utente" / "profilo_azienda.json")
    parent = repo_root.parent
    if parent.is_dir():
        for sibling in sorted(parent.glob("back-office-utente*")):
            candidates.append(sibling / "utente" / "config" / "profilo_azienda.json")
            candidates.append(sibling / "utente" / "profilo_azienda.json")
            candidates.append(sibling / "config" / "profilo_azienda.json")
    return candidates


def _read_token_from_winreg(key_name: str = "TELEGRAM_BOT_TOKEN") -> str | None:
    """Read a Telegram bot token from HKCU\\Environment on Windows."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            val, _ = winreg.QueryValueEx(key, key_name)
            if isinstance(val, str) and val.strip():
                return val.strip()
    except Exception:
        pass
    return None


def _extract_telegram_cfg_from_profile_dict(data: dict[str, Any]) -> dict[str, Any]:
    canali = data.get("canali_comunicazione")
    if isinstance(canali, dict) and isinstance(canali.get("telegram"), dict):
        return dict(canali["telegram"])
    tg = data.get("telegram")
    if isinstance(tg, dict):
        return dict(tg)
    return {}


def load_telegram_profile_config(user_root: Path | str | None = None) -> dict[str, Any]:
    """Carica la sezione `telegram` da `<USER_ROOT>/config/profilo_azienda.json`."""
    candidates: list[Path] = []
    if user_root is not None and str(user_root).strip():
        base = Path(user_root).expanduser()
        candidates.extend([base / "config" / "profilo_azienda.json", base / "profilo_azienda.json"])
    else:
        candidates.extend(_profilo_candidates(_find_repo_root()))
        try:
            candidates.append(workspace_paths.get_profilo_azienda_json())
        except Exception:
            pass

    for path in candidates:
        data = _read_json(path)
        if isinstance(data, dict):
            tg_cfg = _extract_telegram_cfg_from_profile_dict(data)
            if tg_cfg:
                return tg_cfg
    return {}


def _read_token_from_profilo(repo_root: Path) -> str | None:
    """Read TELEGRAM_BOT_TOKEN from profilo_azienda.json if present."""
    for path in _profilo_candidates(repo_root):
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        for key in ("TELEGRAM_BOT_TOKEN", "telegram_bot_token"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        tg = _extract_telegram_cfg_from_profile_dict(data)
        if tg:
            bots = tg.get("bots")
            if isinstance(bots, dict) and isinstance(bots.get("assistant"), dict):
                val = bots["assistant"].get("bot_token") or bots["assistant"].get("token")
                if isinstance(val, str) and val.strip():
                    return val.strip()
            val = tg.get("bot_token") or tg.get("token")
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _secrets_cache_candidates() -> list[Path]:
    """Return candidate paths for secrets_cache.json."""
    candidates: list[Path] = []
    env_cache = os.environ.get("BACKOFFICE_SECRETS_CACHE_FILE", "").strip()
    if env_cache:
        candidates.append(Path(env_cache).expanduser())
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        candidates.append(Path(xdg) / "backoffice" / "secrets_cache.json")
    candidates.append(Path.home() / ".config" / "backoffice" / "secrets_cache.json")
    candidates.append(Path.home() / ".gemini" / "backoffice" / "secrets_cache.json")
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        candidates.append(Path(appdata) / "backoffice" / "secrets_cache.json")
    return candidates


def _read_token_from_secrets_cache(env_name: str = "TELEGRAM_BOT_TOKEN") -> str | None:
    """Read a Telegram bot token from secrets_cache.json if present."""
    for path in _secrets_cache_candidates():
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        env_block = data.get("env")
        if isinstance(env_block, dict):
            val = env_block.get(env_name)
            if isinstance(val, str) and val.strip():
                return val.strip()
        val = data.get(env_name)
        if isinstance(val, str) and val.strip():
            return val.strip()
        tg = data.get("telegram")
        if isinstance(tg, dict):
            if env_name == "TELEGRAM_BOT_TOKEN":
                val = tg.get("bot_token") or tg.get("token")
                if isinstance(val, str) and val.strip():
                    return val.strip()
            elif env_name == "TELEGRAM_BOT_TOKEN_MANAGER":
                val = tg.get("manager_bot_token")
                if isinstance(val, str) and val.strip():
                    return val.strip()
                bots = tg.get("bots")
                if isinstance(bots, dict) and isinstance(bots.get("manager"), dict):
                    mval = bots["manager"].get("bot_token") or bots["manager"].get("token")
                    if isinstance(mval, str) and mval.strip():
                        return mval.strip()
    return None


def _read_token_from_gemini_fallbacks(env_name: str = "TELEGRAM_BOT_TOKEN") -> str | None:
    """Read bot token from ~/.gemini/.env.secrets or ~/.gemini/telegram_bridge/bot_token.txt."""
    gemini_dir = Path.home() / ".gemini"
    env_secrets_tok = _read_dotenv_key(gemini_dir / ".env.secrets", env_name)
    if env_secrets_tok:
        return env_secrets_tok

    if env_name == "TELEGRAM_BOT_TOKEN":
        token_txt = gemini_dir / "telegram_bridge" / "bot_token.txt"
        if token_txt.is_file():
            try:
                raw = token_txt.read_text(encoding="utf-8").strip()
                if raw:
                    return raw
            except Exception:
                pass
    return None


def _resolve_token_by_env_name(env_name: str, repo_root: Path) -> str | None:
    """Risolve un bot token cercando in env, .env, winreg, secrets_cache e fallback."""
    env_tok = os.environ.get(env_name, "").strip()
    if env_tok:
        return env_tok

    for env_path in _dotenv_candidates(repo_root):
        dotenv_tok = _read_dotenv_key(env_path, env_name)
        if dotenv_tok:
            return dotenv_tok

    reg_tok = _read_token_from_winreg() if env_name == "TELEGRAM_BOT_TOKEN" else _read_token_from_winreg(env_name)
    if reg_tok:
        return reg_tok

    cache_tok = (
        _read_token_from_secrets_cache()
        if env_name == "TELEGRAM_BOT_TOKEN"
        else _read_token_from_secrets_cache(env_name)
    )
    if cache_tok:
        return cache_tok

    if env_name == "TELEGRAM_BOT_TOKEN":
        profilo_tok = _read_token_from_profilo(repo_root)
        if profilo_tok:
            return profilo_tok

    return _read_token_from_gemini_fallbacks(env_name)


def _normalize_bot_role(bot_role: str | None) -> str:
    raw = str(bot_role or "").strip().lower()
    if raw == "manager":
        return "manager"
    return "assistant"


def resolve_bot_token(
    explicit_token: str | None = None,
    bot_role: str | None = None,
    user_root: Path | str | None = None,
) -> str | None:
    """Resolve Telegram bot token (`assistant` or `manager`) in read-only priority order."""
    if explicit_token and str(explicit_token).strip():
        return str(explicit_token).strip()

    repo_root = _find_repo_root()
    norm_role = str(bot_role or "").strip().lower()

    if norm_role == "manager":
        tg_cfg = load_telegram_profile_config(user_root=user_root)
        bots_cfg = tg_cfg.get("bots") if isinstance(tg_cfg.get("bots"), dict) else {}
        mgr_cfg = bots_cfg.get("manager") if isinstance(bots_cfg.get("manager"), dict) else {}
        mgr_env = str(mgr_cfg.get("bot_token_env") or "TELEGRAM_BOT_TOKEN_MANAGER").strip() or "TELEGRAM_BOT_TOKEN_MANAGER"

        mgr_tok = _resolve_token_by_env_name(mgr_env, repo_root)
        if not mgr_tok:
            raw_mgr = mgr_cfg.get("bot_token") or mgr_cfg.get("token") or tg_cfg.get("manager_bot_token")
            if isinstance(raw_mgr, str) and raw_mgr.strip():
                mgr_tok = raw_mgr.strip()
        if mgr_tok:
            return mgr_tok

        mode = str(tg_cfg.get("mode") or "single_bot").strip().lower()
        fallback_allowed = bool(mgr_cfg.get("fallback_to_assistant", True)) or mode != "dual_bot"
        if fallback_allowed:
            return resolve_bot_token(bot_role="assistant", user_root=user_root)
        return None

    if norm_role == "assistant":
        tg_cfg = load_telegram_profile_config(user_root=user_root)
        bots_cfg = tg_cfg.get("bots") if isinstance(tg_cfg.get("bots"), dict) else {}
        ast_cfg = bots_cfg.get("assistant") if isinstance(bots_cfg.get("assistant"), dict) else {}
        ast_env = str(ast_cfg.get("bot_token_env") or tg_cfg.get("bot_token_env") or "TELEGRAM_BOT_TOKEN").strip()
        if ast_env and ast_env != "TELEGRAM_BOT_TOKEN":
            custom_tok = _resolve_token_by_env_name(ast_env, repo_root)
            if custom_tok:
                return custom_tok
        raw_ast = ast_cfg.get("bot_token") or ast_cfg.get("token")
        if isinstance(raw_ast, str) and raw_ast.strip():
            return raw_ast.strip()

    return _resolve_token_by_env_name("TELEGRAM_BOT_TOKEN", repo_root)


def resolve_active_bot_configs(
    user_root: Path | str | None = None,
    bot_profile: str = "all",
) -> list[dict[str, Any]]:
    """
    Risolve e deduplica i profili bot attivi per `telegram_poller.py`:
    - `single_bot` (o token identico): restituisce 1 configurazione (zero 409 Conflict).
    - `dual_bot` (2 token distinti): restituisce 2 configurazioni (`assistant` e `manager`).
    """
    profile = str(bot_profile or "all").strip().lower()
    if profile not in ("all", "assistant", "manager"):
        profile = "all"

    tg_cfg = load_telegram_profile_config(user_root=user_root)
    bots_cfg = tg_cfg.get("bots") if isinstance(tg_cfg.get("bots"), dict) else {}
    ast_meta = bots_cfg.get("assistant") if isinstance(bots_cfg.get("assistant"), dict) else {}
    mgr_meta = bots_cfg.get("manager") if isinstance(bots_cfg.get("manager"), dict) else {}

    ast_tok = resolve_bot_token(bot_role="assistant", user_root=user_root)
    mgr_tok = resolve_bot_token(bot_role="manager", user_root=user_root)

    if profile == "assistant":
        if not ast_tok:
            return []
        return [
            {
                "bot_role": "assistant",
                "bot_roles": ["assistant"],
                "token": ast_tok,
                "display_name": str(ast_meta.get("display_name") or "BackOffice Assistente"),
                "bot_username": str(ast_meta.get("bot_username") or tg_cfg.get("bot_username") or ""),
                "single_bot": True,
                "telegram_cfg": tg_cfg,
            }
        ]

    if profile == "manager":
        if not mgr_tok:
            return []
        same_as_ast = bool(ast_tok and mgr_tok == ast_tok)
        return [
            {
                "bot_role": "manager",
                "bot_roles": ["assistant", "manager"] if same_as_ast else ["manager"],
                "token": mgr_tok,
                "display_name": str(mgr_meta.get("display_name") or "BackOffice Manager"),
                "bot_username": str(mgr_meta.get("bot_username") or ""),
                "single_bot": same_as_ast,
                "telegram_cfg": tg_cfg,
            }
        ]

    # profile == "all"
    configs: list[dict[str, Any]] = []
    if ast_tok and mgr_tok and ast_tok != mgr_tok:
        configs.append(
            {
                "bot_role": "assistant",
                "bot_roles": ["assistant"],
                "token": ast_tok,
                "display_name": str(ast_meta.get("display_name") or "BackOffice Assistente"),
                "bot_username": str(ast_meta.get("bot_username") or tg_cfg.get("bot_username") or ""),
                "single_bot": False,
                "telegram_cfg": tg_cfg,
            }
        )
        configs.append(
            {
                "bot_role": "manager",
                "bot_roles": ["manager"],
                "token": mgr_tok,
                "display_name": str(mgr_meta.get("display_name") or "BackOffice Manager"),
                "bot_username": str(mgr_meta.get("bot_username") or ""),
                "single_bot": False,
                "telegram_cfg": tg_cfg,
            }
        )
    elif ast_tok:
        configs.append(
            {
                "bot_role": "assistant",
                "bot_roles": ["assistant", "manager"],
                "token": ast_tok,
                "display_name": str(ast_meta.get("display_name") or "BackOffice Assistente"),
                "bot_username": str(ast_meta.get("bot_username") or tg_cfg.get("bot_username") or ""),
                "single_bot": True,
                "telegram_cfg": tg_cfg,
            }
        )
    elif mgr_tok:
        configs.append(
            {
                "bot_role": "manager",
                "bot_roles": ["manager"],
                "token": mgr_tok,
                "display_name": str(mgr_meta.get("display_name") or "BackOffice Manager"),
                "bot_username": str(mgr_meta.get("bot_username") or ""),
                "single_bot": False,
                "telegram_cfg": tg_cfg,
            }
        )
    return configs


# ---------------------------------------------------------------------------
# Cross-Platform Single-Instance Lock
# ---------------------------------------------------------------------------

def _get_boot_id() -> str:
    """Return the Linux kernel boot_id UUID if available, else empty string."""
    if sys.platform == "win32":
        return ""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def _is_pid_alive(pid: int) -> bool:
    """Check if a process with the given PID is currently running."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def check_poller_health(
    state_dir: Path,
    stale_seconds: float = DEFAULT_HEALTH_STALE_SECONDS,
) -> dict[str, Any]:
    """Inspect `<state_dir>/poller_health.json` + PID + boot_id + heartbeat freshness."""
    health_path = state_dir / "poller_health.json"
    health = _read_json(health_path, default=None)
    if not isinstance(health, dict):
        return {
            "alive": False,
            "stale": True,
            "reason": "health_file_missing",
            "health": None,
        }

    status = str(health.get("status") or "").strip().lower()
    if status != "running":
        return {
            "alive": False,
            "stale": True,
            "reason": f"poller_status_{status or 'unknown'}",
            "health": health,
        }

    boot_id = str(health.get("boot_id") or "").strip()
    current_boot_id = _get_boot_id()
    if boot_id and current_boot_id and boot_id != current_boot_id:
        return {
            "alive": False,
            "stale": True,
            "reason": "boot_id_mismatch",
            "health": health,
        }

    pid = health.get("pid")
    if not isinstance(pid, int) or not _is_pid_alive(pid):
        return {
            "alive": False,
            "stale": True,
            "reason": "pid_not_running",
            "health": health,
        }

    last_hb = health.get("last_heartbeat_ts")
    if not isinstance(last_hb, (int, float)):
        return {
            "alive": False,
            "stale": True,
            "reason": "missing_heartbeat_ts",
            "health": health,
        }

    age = time.time() - float(last_hb)
    if age > float(stale_seconds):
        return {
            "alive": False,
            "stale": True,
            "reason": f"health_stale ({round(age, 1)}s > {stale_seconds}s)",
            "age_seconds": round(age, 2),
            "health": health,
        }

    return {
        "alive": True,
        "stale": False,
        "reason": "ok",
        "age_seconds": round(age, 2),
        "health": health,
    }


def cleanup_stale_lock(lock_path: Path, force: bool = False) -> dict[str, Any]:
    """Inspect wait.lock and remove it if stale, boot_id mismatched, or force=True."""
    if not lock_path.exists():
        return {"status": "absent", "cleaned": False}

    info = _read_json(lock_path, default={})
    pid = info.get("pid") if isinstance(info, dict) else None
    lock_boot_id = info.get("boot_id") if isinstance(info, dict) else None
    current_boot_id = _get_boot_id()
    boot_mismatch = bool(
        isinstance(lock_boot_id, str)
        and lock_boot_id
        and current_boot_id
        and lock_boot_id != current_boot_id
    )
    pid_dead = isinstance(pid, int) and not _is_pid_alive(pid)

    if force or boot_mismatch or pid_dead:
        reason = "force" if force else ("boot_id_mismatch" if boot_mismatch else "pid_dead")
        try:
            lock_path.unlink(missing_ok=True)
            return {
                "status": "stale_cleaned",
                "cleaned": True,
                "stale_pid": pid,
                "reason": reason,
                "boot_id_mismatch": boot_mismatch,
            }
        except Exception as exc:
            return {"status": "cleanup_failed", "cleaned": False, "error": str(exc)}

    return {
        "status": "active",
        "cleaned": False,
        "pid": pid,
        "boot_id": lock_boot_id,
        "hostname": info.get("hostname") if isinstance(info, dict) else None,
    }


class SingleInstanceLock:
    """Cross-platform single-instance lock (CreateMutexW on Windows, flock on POSIX)."""

    def __init__(
        self,
        state_dir: Path,
        force_unlock: bool = False,
        lock_filename: str = "wait.lock",
        mutex_prefix: str = "AntigravityTelegramBridgeWait",
    ) -> None:
        self.lock_path = state_dir / lock_filename
        self.lock_filename = lock_filename
        self.mutex_prefix = mutex_prefix
        self.force_unlock = force_unlock
        self._mutex_handle: int | None = None
        self._lock_fh: Any = None

    def acquire(self) -> None:
        """Acquire the single-instance lock or raise RuntimeError if already held."""
        cleanup_stale_lock(self.lock_path, force=self.force_unlock)
        lock_meta = {
            "pid": os.getpid(),
            "ts": time.time(),
            "platform": sys.platform,
            "boot_id": _get_boot_id(),
            "hostname": socket.gethostname(),
        }

        if sys.platform == "win32":
            digest = hashlib.sha256(str(self.lock_path).encode("utf-8")).hexdigest()[:16]
            mutex_name = f"Local\\{self.mutex_prefix}_{digest}"
            handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
            if not handle:
                raise RuntimeError(f"Failed to create Windows mutex for {self.lock_filename}")
            last_err = ctypes.windll.kernel32.GetLastError()
            ERROR_ALREADY_EXISTS = 183
            if last_err == ERROR_ALREADY_EXISTS:
                ctypes.windll.kernel32.CloseHandle(handle)
                raise RuntimeError(f"Another instance is already running (lock: {self.lock_path})")
            self._mutex_handle = handle
            _atomic_write_json(self.lock_path, lock_meta)
        else:
            import fcntl
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.lock_path, "a+", encoding="utf-8")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fh.close()
                raise RuntimeError(f"Another instance is already running (lock: {self.lock_path})")
            fh.seek(0)
            fh.truncate()
            fh.write(json.dumps(lock_meta))
            fh.flush()
            self._lock_fh = fh

    def release(self) -> None:
        """Release the held lock."""
        if sys.platform == "win32":
            if self._mutex_handle:
                ctypes.windll.kernel32.CloseHandle(self._mutex_handle)
                self._mutex_handle = None
            try:
                self.lock_path.unlink(missing_ok=True)
            except Exception:
                pass
        else:
            if self._lock_fh:
                try:
                    import fcntl
                    fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
                    self._lock_fh.close()
                except Exception:
                    pass
                self._lock_fh = None


# ---------------------------------------------------------------------------
# Smart Context Routing (Pure Function + Persistent State)
# ---------------------------------------------------------------------------

def route_message(
    text: str,
    now_ts: float,
    state: dict[str, Any] | None,
    timeout_seconds: int = SESSION_TIMEOUT_SECONDS,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pure, deterministic Smart Context Routing decision for a chat_id.

    Returns (decision, updated_state).
    """
    current = dict(state) if isinstance(state, dict) else {}
    active_id = current.get("active_worker_id")
    last_id = current.get("last_worker_id")
    last_ts = current.get("last_activity_ts")
    turn_count = int(current.get("turn_count") or 0)

    normalized = (text or "").strip().lower()

    # 1. Explicit new session trigger
    if normalized in NEW_SESSION_TRIGGERS:
        archived_id = active_id or last_id
        new_state = {
            "active_worker_id": None,
            "last_worker_id": archived_id,
            "last_activity_ts": now_ts,
            "turn_count": 1,
        }
        return {"action": "new_worker", "reason": "explicit_new_trigger", "target_worker_id": None}, new_state

    # 2. Explicit continue last session trigger (works even >= 20 min)
    if normalized in CONTINUE_SESSION_TRIGGERS:
        target_id = last_id or active_id
        new_state = {
            "active_worker_id": target_id,
            "last_worker_id": last_id,
            "last_activity_ts": now_ts,
            "turn_count": turn_count + 1,
        }
        return {
            "action": "continue_last",
            "reason": "explicit_continue_trigger",
            "target_worker_id": target_id,
        }, new_state

    # 3. Time-based rule (< 20 min -> send_message, >= 20 min -> new_worker)
    elapsed = (now_ts - float(last_ts)) if last_ts is not None else None
    if active_id and elapsed is not None and elapsed < timeout_seconds:
        new_state = {
            "active_worker_id": active_id,
            "last_worker_id": last_id,
            "last_activity_ts": now_ts,
            "turn_count": turn_count + 1,
        }
        return {
            "action": "send_message",
            "reason": "within_session_window",
            "target_worker_id": active_id,
            "elapsed_seconds": round(elapsed, 2),
        }, new_state

    archived_id = active_id or last_id
    new_state = {
        "active_worker_id": None,
        "last_worker_id": archived_id,
        "last_activity_ts": now_ts,
        "turn_count": 1,
    }
    return {
        "action": "new_worker",
        "reason": "session_expired_or_uninitialized",
        "target_worker_id": None,
        "elapsed_seconds": round(elapsed, 2) if elapsed is not None else None,
    }, new_state


def _routing_state_key(chat_id: int | str, bot_role: str | None = None) -> str:
    """Chiave isolata per `(bot_role, chat_id)` (retrocompatibile per `assistant`/default)."""
    norm_role = _normalize_bot_role(bot_role)
    cid = str(chat_id)
    if norm_role == "manager":
        return f"manager:{cid}"
    return cid


def apply_routing(
    data_dir: Path,
    chat_id: int | str,
    text: str,
    now_ts: float | None = None,
    update_last_chat_id: bool = False,
    bot_role: str | None = None,
) -> dict[str, Any]:
    """Load routing_state.json, compute route_message, and persist atomically."""
    ts = now_ts if now_ts is not None else time.time()
    state_path = data_dir / "routing_state.json"
    all_states = _read_json(state_path, default={})
    if not isinstance(all_states, dict):
        all_states = {}

    norm_role = _normalize_bot_role(bot_role)
    cid = str(chat_id)
    key = _routing_state_key(cid, bot_role=norm_role)
    decision, updated_chat_state = route_message(text, ts, all_states.get(key))
    all_states[key] = updated_chat_state
    if cid:
        by_bot = all_states.get("last_chat_id_by_bot")
        if not isinstance(by_bot, dict):
            by_bot = {}
        if update_last_chat_id or not by_bot.get(norm_role):
            by_bot[norm_role] = cid
        all_states["last_chat_id_by_bot"] = by_bot
        if norm_role == "assistant" and (update_last_chat_id or not all_states.get("last_chat_id")):
            all_states["last_chat_id"] = cid
        elif not all_states.get("last_chat_id"):
            all_states["last_chat_id"] = cid
    _atomic_write_json(state_path, all_states)
    return decision


# ---------------------------------------------------------------------------
# Telegram HTTP Client (Stdlib + Env Proxy Support)
# ---------------------------------------------------------------------------

def _build_opener() -> urllib.request.OpenerDirector:
    """Build a urllib opener that respects HTTP_PROXY / HTTPS_PROXY env vars."""
    return urllib.request.build_opener(urllib.request.ProxyHandler())


def telegram_api_call(
    token: str,
    method: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 35,
) -> dict[str, Any]:
    """Call a Telegram Bot API method using stdlib urllib."""
    url = f"https://api.telegram.org/bot{token}/{method}"
    data_bytes = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = _build_opener()
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def telegram_api_upload(
    token: str,
    method: str,
    fields: dict[str, str],
    file_field: str,
    file_path: Path,
    timeout: int = 30,
) -> dict[str, Any]:
    """Call a Telegram Bot API multipart/form-data upload method using stdlib urllib."""
    boundary = f"----AntigravityBoundary{uuid.uuid4().hex}"
    body = bytearray()

    for key, val in fields.items():
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"))
        body.extend(str(val).encode("utf-8"))
        body.extend(b"\r\n")

    mime_type, _ = mimetypes.guess_type(file_path.name)
    content_type = mime_type or "application/octet-stream"
    safe_name = file_path.name.replace('"', "_")
    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{safe_name}"\r\n'.encode("utf-8")
    )
    body.extend(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
    body.extend(file_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        url,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    opener = _build_opener()
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def download_telegram_file(token: str, file_id: str, dest_path: Path) -> Path | None:
    """Download a Telegram file by file_id into dest_path."""
    info = telegram_api_call(token, "getFile", {"file_id": file_id}, timeout=20)
    if not info.get("ok"):
        return None
    file_path = info.get("result", {}).get("file_path")
    if not file_path:
        return None

    file_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    opener = _build_opener()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
    with opener.open(file_url, timeout=60) as resp, open(tmp_path, "wb") as out:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)
    os.replace(tmp_path, dest_path)
    return dest_path


# ---------------------------------------------------------------------------
# Pending Events Queue (events_pending/)
# ---------------------------------------------------------------------------

def peek_pending_events(data_dir: Path) -> tuple[list[dict[str, Any]], list[Path]]:
    """Read all pending event JSON files from events_pending/ without deleting them yet."""
    pending_dir = data_dir / "events_pending"
    if not pending_dir.is_dir():
        return [], []
    events: list[dict[str, Any]] = []
    paths: list[Path] = []
    for path in sorted(pending_dir.glob("*.json")):
        data = _read_json(path)
        if data is not None:
            events.append(data)
        paths.append(path)
    return events, paths


def ack_pending_events(paths: list[Path]) -> None:
    """Delete pending event files after payload serialization."""
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


def drain_pending_events(data_dir: Path) -> list[dict[str, Any]]:
    """Read and remove all pending event JSON files from events_pending/."""
    events, paths = peek_pending_events(data_dir)
    ack_pending_events(paths)
    return events


# ---------------------------------------------------------------------------
# Wait Mode: Thread A (Telegram), Thread B (HTTP /notify), Timer (keepalive)
# ---------------------------------------------------------------------------

def _is_allow_all_enabled(cli_allow_all: bool = False) -> bool:
    if cli_allow_all:
        return True
    raw = os.environ.get("TELEGRAM_ALLOW_ALL", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _normalize_senders_value(val: Any) -> set[str]:
    """Normalize a string, int, or list of sender IDs into a set of strings."""
    if isinstance(val, str):
        return {item.strip() for item in val.split(",") if item.strip()}
    if isinstance(val, int):
        return {str(val)}
    if isinstance(val, list):
        return {str(item).strip() for item in val if str(item).strip()}
    return set()


def resolve_allowed_senders(
    cli_val: str | None = None,
    warn_empty: bool = True,
    allow_all: bool = False,
) -> set[str]:
    """Resolve allowed Telegram sender IDs from CLI, env, .env, secrets_cache, or profilo_azienda.json."""
    raw = cli_val or os.environ.get("TELEGRAM_ALLOWED_SENDERS", "")
    senders = _normalize_senders_value(raw)
    if senders:
        return senders

    repo_root = _find_repo_root()
    for env_path in _dotenv_candidates(repo_root):
        dotenv_val = _read_dotenv_key(env_path, "TELEGRAM_ALLOWED_SENDERS")
        if dotenv_val:
            senders = _normalize_senders_value(dotenv_val)
            if senders:
                return senders

    for path in _secrets_cache_candidates():
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        env_block = data.get("env")
        if isinstance(env_block, dict):
            senders = _normalize_senders_value(env_block.get("TELEGRAM_ALLOWED_SENDERS"))
            if senders:
                return senders
        for key in ("TELEGRAM_ALLOWED_SENDERS", "allowed_senders"):
            senders = _normalize_senders_value(data.get(key))
            if senders:
                return senders
        tg = data.get("telegram")
        if isinstance(tg, dict):
            for key in ("allowed_senders", "chat_id", "admin_chat_id"):
                senders = _normalize_senders_value(tg.get(key))
                if senders:
                    return senders

    for path in _profilo_candidates(repo_root):
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        for key in ("TELEGRAM_ALLOWED_SENDERS", "telegram_allowed_senders", "allowed_senders"):
            senders = _normalize_senders_value(data.get(key))
            if senders:
                return senders
        tg = data.get("telegram")
        if isinstance(tg, dict):
            for key in ("allowed_senders", "chat_id", "admin_chat_id"):
                senders = _normalize_senders_value(tg.get(key))
                if senders:
                    return senders

    if warn_empty and not _is_allow_all_enabled(allow_all):
        print(
            "[telegram_bridge] WARNING: allowed_senders is empty; all incoming Telegram messages will be ignored (pass --allow-all or set TELEGRAM_ALLOW_ALL=1 to allow all).",
            file=sys.stderr,
            flush=True,
        )
    return set()


def _parse_allowed_senders(cli_val: str | None) -> set[str]:
    return resolve_allowed_senders(cli_val, warn_empty=False)


def _extract_media(token: str, msg: dict[str, Any], data_dir: Path) -> list[dict[str, str]]:
    """Download voice, photo, or document attachments to data_dir."""
    media: list[dict[str, str]] = []
    msg_id = msg.get("message_id", int(time.time()))

    voice = msg.get("voice")
    if isinstance(voice, dict) and voice.get("file_id"):
        dest = data_dir / f"voice_{msg_id}.ogg"
        if download_telegram_file(token, voice["file_id"], dest):
            media.append({"type": "voice", "path": str(dest)})

    photos = msg.get("photo")
    if isinstance(photos, list) and photos:
        largest = photos[-1]
        if isinstance(largest, dict) and largest.get("file_id"):
            dest = data_dir / f"photo_{msg_id}.jpg"
            if download_telegram_file(token, largest["file_id"], dest):
                media.append({"type": "photo", "path": str(dest)})

    doc = msg.get("document")
    if isinstance(doc, dict) and doc.get("file_id"):
        orig_name = Path(doc.get("file_name") or f"doc_{msg_id}.bin").name
        dest = data_dir / f"doc_{msg_id}_{orig_name}"
        if download_telegram_file(token, doc["file_id"], dest):
            media.append({"type": "document", "path": str(dest)})

    return media


def resolve_users_file_path(cli_users_file: str | None = None) -> Path | None:
    """Resolve `config/telegram_users.json` from CLI, workspace_paths, or sibling/local fallbacks."""
    if cli_users_file and str(cli_users_file).strip():
        return Path(cli_users_file).expanduser().resolve()

    try:
        candidate = workspace_paths.get_telegram_users_json()
        if candidate.is_file():
            return candidate
    except Exception:
        candidate = None

    repo_root = _find_repo_root()
    fallbacks: list[Path] = []
    parent = repo_root.parent
    if parent.is_dir():
        for sibling in sorted(parent.glob("back-office-utente*")):
            fallbacks.append(sibling / "config" / "telegram_users.json")
    fallbacks.append(repo_root / "utente" / "config" / "telegram_users.json")

    for path in fallbacks:
        if path.is_file():
            return path.resolve()

    return candidate


def _is_strict_mode_enabled(cli_strict: bool = False, users_config: dict[str, Any] | None = None) -> bool:
    """Resolve effective strict_mode from CLI, environment, and telegram_users.json."""
    if cli_strict:
        return True
    env_raw = os.environ.get("TELEGRAM_STRICT_MODE", "").strip().lower()
    if env_raw in {"1", "true", "yes", "on"}:
        return True
    if isinstance(users_config, dict) and users_config.get("strict_mode"):
        return True
    return False


# ---------------------------------------------------------------------------
# Disk Queue Helpers (events_pending/ -> events_processing/)
# ---------------------------------------------------------------------------

def _list_pending_json_files(data_dir: Path) -> list[Path]:
    """Return pending .json files sorted in chronological FIFO order (mtime_ns, name), ignoring .tmp and subdirs."""
    pending_dir = data_dir / "events_pending"
    if not pending_dir.is_dir():
        return []
    candidates: list[tuple[int, str, Path]] = []
    for path in pending_dir.glob("*.json"):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            continue
        candidates.append((mtime_ns, path.name, path))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in candidates]


def _list_processing_json_files(data_dir: Path) -> list[Path]:
    """Return .json files currently in events_processing/ sorted by name."""
    processing_dir = data_dir / "events_processing"
    if not processing_dir.is_dir():
        return []
    return sorted(p for p in processing_dir.glob("*.json") if p.is_file() and not p.name.endswith(".tmp"))


def _count_assets_dirs(data_dir: Path) -> int:
    """Count event asset directories under events_pending/assets/."""
    assets_root = data_dir / "events_pending" / "assets"
    if not assets_root.is_dir():
        return 0
    try:
        return sum(1 for child in assets_root.iterdir() if child.is_dir())
    except Exception:
        return 0


def _build_telegram_batch_payload(
    data_dir: Path,
    claimed_events: list[dict[str, Any]],
    telegram_events: list[dict[str, Any]],
    other_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Group drained Telegram events by (bot_role, chat_id, user_id) in chronological order and build telegram_batch."""
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for ev in telegram_events:
        bot_role_str = _normalize_bot_role(ev.get("bot_role"))
        chat_id_str = str(ev.get("chat_id", ""))
        user_id_str = str(ev.get("user_id", ""))
        key = (bot_role_str, chat_id_str, user_id_str)
        grouped.setdefault(key, []).append(ev)

    user_groups: list[dict[str, Any]] = []
    for (bot_role_str, chat_id_str, user_id_str), group_events in grouped.items():
        username: Any = None
        first_name: Any = None
        auth: dict[str, Any] | None = None
        bot_display_name: str | None = None
        texts: list[str] = []
        aggregated_media: list[Any] = []
        messages: list[dict[str, Any]] = []
        group_event_ids: list[str] = []

        for ev in group_events:
            if username is None and ev.get("username") is not None:
                username = ev.get("username")
            if first_name is None and ev.get("first_name") is not None:
                first_name = ev.get("first_name")
            if bot_display_name is None and ev.get("bot_display_name"):
                bot_display_name = str(ev.get("bot_display_name"))
            if isinstance(ev.get("auth"), dict):
                auth = ev["auth"]

            raw_text = ev.get("text")
            text_str = raw_text if isinstance(raw_text, str) else ("" if raw_text is None else str(raw_text))
            if text_str.strip():
                texts.append(text_str)

            ev_media = ev.get("media")
            media_list = list(ev_media) if isinstance(ev_media, list) else []
            if media_list:
                aggregated_media.extend(media_list)

            eid = ev["event_id"]
            group_event_ids.append(eid)
            msg_entry: dict[str, Any] = {
                "event_id": eid,
                "update_id": ev.get("update_id"),
                "message_id": ev.get("message_id"),
                "ts": ev.get("ts"),
                "text": text_str,
                "media": media_list,
                "processing_file": ev["processing_file"],
            }
            if ev.get("event") == "telegram_diagnostic":
                msg_entry["event"] = "telegram_diagnostic"
            messages.append(msg_entry)

        combined_text = "\n".join(texts)
        auth_status = auth.get("status") if isinstance(auth, dict) else None
        pending_empty_id_hint = auth.get("pending_empty_id_hint") if isinstance(auth, dict) else None
        is_authorized = not isinstance(auth, dict) or auth_status == "authorized"
        group_ts = group_events[-1].get("ts")

        routing = apply_routing(
            data_dir,
            chat_id_str,
            combined_text,
            group_ts,
            update_last_chat_id=is_authorized,
            bot_role=bot_role_str,
        )

        group_obj: dict[str, Any] = {
            "bot_role": bot_role_str,
            "chat_id": chat_id_str,
            "user_id": user_id_str,
            "username": username,
            "first_name": first_name,
            "auth": auth,
            "auth_status": auth_status,
            "pending_empty_id_hint": pending_empty_id_hint,
            "routing": routing,
            "event_ids": group_event_ids,
            "messages": messages,
            "combined_text": combined_text,
            "media": aggregated_media,
        }
        if bot_display_name:
            group_obj["bot_display_name"] = bot_display_name
        user_groups.append(group_obj)

    batch_payload: dict[str, Any] = {
        "event": "telegram_batch",
        "total_events": len(claimed_events),
        "event_ids": [ev["event_id"] for ev in claimed_events],
        "user_groups": user_groups,
        "other_events": other_events,
        "ts": time.time(),
    }
    if any(
        grp.get("auth_status") != "unknown_unverified"
        and not is_short_ack_message(grp.get("combined_text", ""), grp.get("media"))
        for grp in user_groups
    ):
        batch_payload["long_task_hint"] = LONG_TASK_ACK_HINT
    return batch_payload


def _event_matches_bot_profile(raw_event: Any, bot_profile: str) -> bool:
    if bot_profile not in ("assistant", "manager"):
        return True
    if not isinstance(raw_event, dict):
        return True
    ev_role = str(raw_event.get("bot_role") or "").strip().lower()
    if ev_role in ("assistant", "manager"):
        return ev_role == bot_profile
    ev_name = str(raw_event.get("event") or "").strip().lower()
    inferred = "manager" if ev_name.startswith("proactive_") else "assistant"
    return inferred == bot_profile


def _consume_pending_events(data_dir: Path, bot_profile: str = "all") -> dict[str, Any] | None:
    """Atomically drain pending events from events_pending/ -> events_processing/ in chronological order."""
    pending_files = _list_pending_json_files(data_dir)
    if not pending_files:
        return None

    norm_profile = str(bot_profile or "all").strip().lower()
    processing_dir = data_dir / "events_processing"
    processing_dir.mkdir(parents=True, exist_ok=True)

    claimed_events: list[dict[str, Any]] = []
    for path in pending_files:
        raw_event = _read_json(path, default=None)
        if norm_profile in ("assistant", "manager") and not _event_matches_bot_profile(raw_event, norm_profile):
            continue
        processing_path = processing_dir / path.name
        try:
            os.replace(path, processing_path)
        except FileNotFoundError:
            continue
        except Exception:
            continue

        if not isinstance(raw_event, dict):
            # Corrupt/unreadable file already moved out of the way to events_processing/
            continue

        event_id = str(raw_event.get("event_id") or path.stem)
        enriched = dict(raw_event)
        enriched["event_id"] = event_id
        enriched["processing_file"] = str(processing_path)
        claimed_events.append(enriched)

    if not claimed_events:
        return None

    # Single-event full backward compatibility
    if len(claimed_events) == 1:
        ev = claimed_events[0]
        evt_type = ev.get("event")
        if evt_type in {"telegram_message", "telegram_diagnostic"}:
            if "event_ids" not in ev:
                ev["event_ids"] = [ev["event_id"]]
            if evt_type == "telegram_message":
                auth = ev.get("auth")
                is_authorized = not isinstance(auth, dict) or auth.get("status") == "authorized"
                routing = apply_routing(
                    data_dir,
                    ev.get("chat_id", ""),
                    ev.get("text", ""),
                    ev.get("ts"),
                    update_last_chat_id=is_authorized,
                    bot_role=ev.get("bot_role"),
                )
                ev["routing"] = routing
                if is_authorized and not is_short_ack_message(ev.get("text", ""), ev.get("media")):
                    ev["long_task_hint"] = LONG_TASK_ACK_HINT
            return ev

        return {
            "event": "pending_events",
            "event_id": ev["event_id"],
            "event_ids": [ev["event_id"]],
            "processing_files": [ev["processing_file"]],
            "events": [ev],
            "ts": time.time(),
        }

    # Multiple events drained: separate Telegram events from non-Telegram events
    telegram_events: list[dict[str, Any]] = []
    other_events: list[dict[str, Any]] = []
    for ev in claimed_events:
        if ev.get("event") in {"telegram_message", "telegram_diagnostic"}:
            telegram_events.append(ev)
        else:
            other_events.append(ev)

    if not telegram_events:
        return {
            "event": "pending_events",
            "event_id": other_events[0]["event_id"],
            "event_ids": [e["event_id"] for e in other_events],
            "processing_files": [e["processing_file"] for e in other_events],
            "events": other_events,
            "ts": time.time(),
        }

    return _build_telegram_batch_payload(data_dir, claimed_events, telegram_events, other_events)


_consume_next_pending_event = _consume_pending_events


# ---------------------------------------------------------------------------
# Daemon Manifest (daemons.json) Helpers
# ---------------------------------------------------------------------------

def _daemons_path(state_dir: Path) -> Path:
    return state_dir / "daemons.json"


def _load_daemons(state_dir: Path) -> dict[str, Any]:
    raw = _read_json(_daemons_path(state_dir), default={})
    return raw if isinstance(raw, dict) else {}


# ---------------------------------------------------------------------------
# Subcommand Handlers
# ---------------------------------------------------------------------------

def _emit_and_exit(payload: dict[str, Any], lock: SingleInstanceLock) -> int:
    """Serialize payload to stdout, flush, release lock, and terminate cleanly."""
    serialized = json.dumps(payload, ensure_ascii=False)
    print(serialized, flush=True)
    sys.stdout.flush()
    sys.stderr.flush()
    lock.release()
    os._exit(0)


def cmd_wait(args: argparse.Namespace) -> int:
    """Pure disk-based event consumer (zero HTTP calls to Telegram)."""
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    lock = SingleInstanceLock(state_dir, force_unlock=args.force_unlock)

    try:
        lock.acquire()
    except RuntimeError as exc:
        print(json.dumps({"event": "error", "error": str(exc)}, ensure_ascii=False), flush=True)
        return 1

    def _handle_wait_signal(signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt(f"signal {signum}")

    prev_handlers: dict[int, Any] = {}
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_wait_signal)
            except Exception:
                pass

    max_wait = max(float(getattr(args, "max_wait", DEFAULT_MAX_WAIT)), 0.0)
    poll_interval = max(float(getattr(args, "poll_interval", DEFAULT_POLL_INTERVAL)), 0.05)
    coalesce_ms = max(int(getattr(args, "coalesce_ms", DEFAULT_COALESCE_MS)), 0)
    health_stale_seconds = max(float(getattr(args, "health_stale_seconds", DEFAULT_HEALTH_STALE_SECONDS)), 1.0)
    requeue_stale_seconds = float(getattr(args, "requeue_stale_seconds", DEFAULT_REQUEUE_STALE_SECONDS))
    skip_poller_check = bool(getattr(args, "skip_poller_check", False))
    bot_profile = str(getattr(args, "bot_profile", "all") or "all").strip().lower()

    try:
        # 1. Recover any orphaned events stuck in events_processing/
        if requeue_stale_seconds > 0:
            requeue_stale_processing_events(data_dir, stale_seconds=requeue_stale_seconds)

        # 2. Check poller health before entering wait loop (unless skipped)
        if not skip_poller_check:
            poller_status = check_poller_health(state_dir, stale_seconds=health_stale_seconds)
            if not poller_status["alive"]:
                return _emit_and_exit(
                    {
                        "event": "poller_down",
                        "reason": poller_status["reason"],
                        "health": poller_status["health"],
                        "ts": time.time(),
                    },
                    lock,
                )

        deadline = time.monotonic() + max_wait
        last_health_check = time.monotonic()
        health_check_period = 5.0

        while True:
            # 3. Check for pending events; if present, wait coalesce window then drain all atomically
            if _list_pending_json_files(data_dir):
                if coalesce_ms > 0:
                    coalesce_sec = coalesce_ms / 1000.0
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(coalesce_sec, remaining))
                event = _consume_pending_events(data_dir, bot_profile=bot_profile)
                if event is not None:
                    return _emit_and_exit(event, lock)

            now_mono = time.monotonic()
            if now_mono >= deadline:
                return _emit_and_exit(
                    {
                        "event": "idle",
                        "max_wait": args.max_wait,
                        "ts": time.time(),
                    },
                    lock,
                )

            # 4. Periodic poller health check every 5s
            if not skip_poller_check and (now_mono - last_health_check) >= health_check_period:
                last_health_check = now_mono
                poller_status = check_poller_health(state_dir, stale_seconds=health_stale_seconds)
                if not poller_status["alive"]:
                    return _emit_and_exit(
                        {
                            "event": "poller_down",
                            "reason": poller_status["reason"],
                            "health": poller_status["health"],
                            "ts": time.time(),
                        },
                        lock,
                    )

            sleep_for = min(poll_interval, max(0.0, deadline - time.monotonic()))
            if sleep_for > 0:
                time.sleep(sleep_for)
    except KeyboardInterrupt:
        lock.release()
        return 130
    finally:
        for sig, prev in prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except Exception:
                pass


def cmd_ack(args: argparse.Namespace) -> int:
    """Acknowledge one or more processed event(s) by removing JSON from events_processing/ (preserving assets/)."""
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    processing_dir = data_dir / "events_processing"
    processing_dir.mkdir(parents=True, exist_ok=True)

    target_ids: list[str] = []
    seen_targets: set[str] = set()

    def _add_target(val: Any) -> None:
        if isinstance(val, str):
            cleaned = val.strip()
            if cleaned and cleaned not in seen_targets:
                seen_targets.add(cleaned)
                target_ids.append(cleaned)
        elif isinstance(val, (list, tuple)):
            for item in val:
                _add_target(item)

    _add_target(getattr(args, "event_ids", None))
    _add_target(getattr(args, "event_id", None))
    _add_target(getattr(args, "event_id_opt", None))

    ack_all = bool(getattr(args, "all", False))
    ttl_hours = float(getattr(args, "asset_ttl_hours", DEFAULT_ASSET_TTL_HOURS))

    if not ack_all and not target_ids:
        print(
            json.dumps(
                {"ok": False, "error": "Specify one or more event_id(s) (positional or --event-id) or pass --all"},
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 1

    acked: list[str] = []
    not_found: list[str] = []
    if ack_all:
        for path in _list_processing_json_files(data_dir):
            data = _read_json(path, default={})
            eid = str(data.get("event_id") or path.stem) if isinstance(data, dict) else path.stem
            try:
                path.unlink(missing_ok=True)
                acked.append(eid)
            except Exception:
                pass
    else:
        for target_event_id in target_ids:
            found = False
            direct_path = processing_dir / f"{target_event_id}.json"
            if direct_path.is_file():
                try:
                    direct_path.unlink(missing_ok=True)
                    acked.append(target_event_id)
                    found = True
                except Exception:
                    pass
            if not found:
                for path in _list_processing_json_files(data_dir):
                    data = _read_json(path, default={})
                    file_eid = str(data.get("event_id") or "") if isinstance(data, dict) else ""
                    if file_eid == target_event_id or path.stem == target_event_id:
                        try:
                            path.unlink(missing_ok=True)
                            acked.append(file_eid or path.stem)
                            found = True
                            break
                        except Exception:
                            pass
            if not found:
                not_found.append(target_event_id)

    expired_cleaned = cleanup_expired_assets(data_dir, ttl_hours=ttl_hours)
    print(
        json.dumps(
            {
                "ok": True,
                "acked": acked,
                "not_found": not_found,
                "removed_count": len(acked),
                "assets_cleaned": expired_cleaned,
                "expired_assets_cleaned": expired_cleaned,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Return consolidated JSON status for poller, locks, queues, assets, offset, and daemons."""
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    stale_seconds = float(getattr(args, "health_stale_seconds", DEFAULT_HEALTH_STALE_SECONDS))

    poller_status = check_poller_health(state_dir, stale_seconds=stale_seconds)
    wait_lock = cleanup_stale_lock(state_dir / "wait.lock", force=False)
    poller_lock = cleanup_stale_lock(state_dir / "poller.lock", force=False)
    pending_files = _list_pending_json_files(data_dir)
    processing_files = _list_processing_json_files(data_dir)
    assets_dirs_count = _count_assets_dirs(data_dir)
    offset_data = _read_json(data_dir / ".offset.json", default=None)
    offsets_by_bot: dict[str, Any] = {}
    for role_name, fname in (
        ("default", ".offset.json"),
        ("assistant", ".offset_assistant.json"),
        ("manager", ".offset_manager.json"),
    ):
        val = _read_json(data_dir / fname, default=None)
        if val is not None:
            offsets_by_bot[role_name] = val
    daemons = _load_daemons(state_dir)

    report = {
        "ok": True,
        "poller": poller_status,
        "wait_lock": wait_lock,
        "poller_lock": poller_lock,
        "pending_count": len(pending_files),
        "processing_count": len(processing_files),
        "assets_dirs_count": assets_dirs_count,
        "offset": offset_data,
        "offsets_by_bot": offsets_by_bot,
        "daemons": daemons,
        "state_dir": str(state_dir),
        "data_dir": str(data_dir),
        "ts": time.time(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return 0


def _resolve_target_chat_id(args: argparse.Namespace) -> str | None:
    """Resolve explicit --chat-id or fallback to routing_state.json / allowed_senders / ACL."""
    chat_id = getattr(args, "chat_id", None)
    if chat_id:
        return str(chat_id)
    bot_arg = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    bot_role = _normalize_bot_role(bot_arg) if bot_arg != "auto" else None

    state_dir = get_state_dir(getattr(args, "state_dir", None))
    data_dir = get_data_dir(state_dir, getattr(args, "data_dir", None))
    routing_state = _read_json(data_dir / "routing_state.json", default={})
    if isinstance(routing_state, dict):
        if bot_role:
            by_bot = routing_state.get("last_chat_id_by_bot")
            if isinstance(by_bot, dict) and by_bot.get(bot_role):
                return str(by_bot[bot_role])
        if bot_role == "manager":
            mgr_ids = tum.get_authorized_chat_ids(
                bot_role="manager",
                users_file=getattr(args, "users_file", None),
            )
            if mgr_ids:
                return mgr_ids[0]
        if routing_state.get("last_chat_id"):
            return str(routing_state["last_chat_id"])

    if bot_role == "manager":
        mgr_ids = tum.get_authorized_chat_ids(
            bot_role="manager",
            users_file=getattr(args, "users_file", None),
        )
        if mgr_ids:
            return mgr_ids[0]

    senders = resolve_allowed_senders(warn_empty=False)
    if senders:
        return sorted(senders)[0]
    users_file_path = resolve_users_file_path(getattr(args, "users_file", None))
    if users_file_path is not None and users_file_path.is_file():
        users_cfg = tum.load_users_config(users_file_path)
        if users_cfg:
            summary = tum.summarize_users_config(users_cfg)
            if summary["allowed_ids"]:
                return summary["allowed_ids"][0]
    return None


def _markdown_to_telegram_html(text: str) -> str:
    """Convert lightweight Markdown (*bold*, **bold**, _italic_, `code`) to Telegram HTML safely."""
    url_tokens: list[str] = []

    def _hold_url(match: re.Match[str]) -> str:
        idx = len(url_tokens)
        url_tokens.append(html.escape(match.group(0), quote=False))
        return f"\x00TGURL{idx}\x00"

    protected = re.sub(r"https?://[^\s<>()]+", _hold_url, text)
    escaped = html.escape(protected, quote=False)

    code_tokens: list[str] = []

    def _hold_code(match: re.Match[str]) -> str:
        idx = len(code_tokens)
        code_tokens.append(f"<code>{match.group(1)}</code>")
        return f"\x00TGCODE{idx}\x00"

    escaped = re.sub(r"`([^`\n]+)`", _hold_code, escaped)
    escaped = re.sub(r"\*\*(\S(?:[^\n]*?\S)?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<![A-Za-z0-9\\])\*(?!\s)([^\n*]+?)(?<!\s)\*(?![A-Za-z0-9])", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<![A-Za-z0-9_\\])_(?!\s)([^\n_]+?)(?<!\s)_(?![A-Za-z0-9_])", r"<i>\1</i>", escaped)

    for idx, code_html in enumerate(code_tokens):
        escaped = escaped.replace(f"\x00TGCODE{idx}\x00", code_html)
    for idx, url_html in enumerate(url_tokens):
        escaped = escaped.replace(f"\x00TGURL{idx}\x00", url_html)
    return escaped


def _resolve_send_text(args: argparse.Namespace) -> str | None:
    """Resolve message text from --text-file, --text -, or --text."""
    text_file = getattr(args, "text_file", None)
    if text_file:
        return Path(text_file).expanduser().read_text(encoding="utf-8")
    raw = getattr(args, "text", None)
    if raw is None:
        return None
    if raw == "-":
        return sys.stdin.read()
    return raw


def _resolve_token_for_cmd(args: argparse.Namespace) -> str | None:
    bot_arg = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    if bot_arg in ("assistant", "manager"):
        return resolve_bot_token(bot_role=bot_arg)
    return resolve_bot_token()


def cmd_send(args: argparse.Namespace) -> int:
    token = _resolve_token_for_cmd(args)
    if not token:
        print(json.dumps({"ok": False, "error": "TELEGRAM_BOT_TOKEN not found"}, ensure_ascii=False), flush=True)
        return 1
    chat_id = _resolve_target_chat_id(args)
    if not chat_id:
        print(
            json.dumps(
                {"ok": False, "error": "chat_id not provided and no fallback found in routing_state.json or allowed_senders"},
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 1

    try:
        raw_text = _resolve_send_text(args)
    except OSError as exc:
        print(json.dumps({"ok": False, "error": f"Failed to read --text-file: {exc}"}, ensure_ascii=False), flush=True)
        return 1

    if not raw_text:
        print(json.dumps({"ok": False, "error": "Provide --text or --text-file"}, ensure_ascii=False), flush=True)
        return 1

    # Backward-compatible suppression of legacy placeholder from older Cloud Automations prompts
    if _is_ack_placeholder_message(raw_text, None) and not getattr(args, "allow_placeholder", False):
        print(
            json.dumps(
                {
                    "ok": True,
                    "suppressed_placeholder": True,
                    "chat_id": chat_id,
                    "reason": "replaced_by_typing_indicator",
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 0

    st_dir = get_state_dir(getattr(args, "state_dir", None))
    dt_dir = get_data_dir(st_dir, getattr(args, "data_dir", None))
    keep_typing = bool(getattr(args, "keep_typing", False))

    parse_mode = getattr(args, "parse_mode", "auto") or "auto"
    base_payload: dict[str, Any] = {"chat_id": chat_id}
    if args.reply_to is not None:
        base_payload["reply_to_message_id"] = args.reply_to
    if getattr(args, "no_preview", False) or re.search(r"https?://\S+\.pdf\b", raw_text, re.I):
        base_payload["link_preview_options"] = {"is_disabled": True}
        base_payload["disable_web_page_preview"] = True

    payload = dict(base_payload)
    if parse_mode == "auto":
        payload["text"] = _markdown_to_telegram_html(raw_text)
        payload["parse_mode"] = "HTML"
    elif parse_mode in ("HTML", "Markdown"):
        payload["text"] = raw_text
        payload["parse_mode"] = parse_mode
    else:
        payload["text"] = raw_text

    retry_delays = (1.0, 2.0, 4.0)
    last_error: str | None = None
    bot_role_for_log = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    if bot_role_for_log not in ("assistant", "manager"):
        bot_role_for_log = "assistant"

    if not keep_typing:
        try:
            stop_typing_session(dt_dir, bot_role=_resolve_typing_stop_role(args), chat_id=chat_id)
        except Exception:
            pass

    def _log_sent_ok() -> None:
        try:
            append_session_handover(
                dt_dir,
                direction="out",
                chat_id=chat_id,
                bot_role=bot_role_for_log,
                text=raw_text,
            )
        except Exception:
            pass
        if keep_typing:
            try:
                stop_role = _resolve_typing_stop_role(args)
                if stop_role is None:
                    stop_typing_session(dt_dir, bot_role=None, chat_id=chat_id)
                    effective_keep_role = "assistant"
                else:
                    effective_keep_role = stop_role
                start_typing_session(
                    dt_dir,
                    bot_role=effective_keep_role,
                    chat_id=chat_id,
                    ttl_seconds=KEEP_TYPING_MAX_TTL_SECONDS,
                    announced=True,
                )
            except Exception:
                pass

    for attempt in range(len(retry_delays) + 1):
        try:
            resp = telegram_api_call(token, "sendMessage", payload, timeout=20)
            if resp.get("ok"):
                _log_sent_ok()
            print(json.dumps(resp, ensure_ascii=False), flush=True)
            return 0 if resp.get("ok") else 1
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}: {exc.reason}"
            if exc.code == 400 and parse_mode == "auto" and "parse_mode" in payload:
                try:
                    plain_payload = dict(base_payload)
                    plain_payload["text"] = raw_text
                    resp = telegram_api_call(token, "sendMessage", plain_payload, timeout=20)
                    if resp.get("ok"):
                        _log_sent_ok()
                    print(json.dumps(resp, ensure_ascii=False), flush=True)
                    return 0 if resp.get("ok") else 1
                except Exception as fallback_exc:
                    last_error = f"{last_error}; plain fallback failed: {fallback_exc}"
            if exc.code >= 500 and attempt < len(retry_delays):
                time.sleep(retry_delays[attempt])
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt < len(retry_delays):
                time.sleep(retry_delays[attempt])
                continue
            break

    print(
        json.dumps(
            {"ok": False, "error": last_error or "sendMessage failed", "attempts": len(retry_delays) + 1},
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 1


def cmd_send_document(args: argparse.Namespace) -> int:
    token = _resolve_token_for_cmd(args)
    if not token:
        print(json.dumps({"ok": False, "error": "TELEGRAM_BOT_TOKEN not found"}, ensure_ascii=False), flush=True)
        return 1
    chat_id = _resolve_target_chat_id(args)
    if not chat_id:
        print(
            json.dumps(
                {"ok": False, "error": "chat_id not provided and no fallback found in routing_state.json or allowed_senders"},
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 1

    raw_files: list[str] = []
    if getattr(args, "file", None):
        if isinstance(args.file, list):
            raw_files.extend(args.file)
        else:
            raw_files.append(str(args.file))
    if getattr(args, "files", None):
        raw_files.extend(args.files)

    resolved_files: list[Path] = []
    for rf in raw_files:
        s = str(rf or "").strip()
        if not s:
            continue
        try:
            fp = workspace_paths.resolve_uri(s).resolve()
        except Exception:
            fp = Path(s).expanduser().resolve()
        if not fp.is_file():
            print(json.dumps({"ok": False, "error": f"File not found: {fp}"}, ensure_ascii=False), flush=True)
            return 1
        resolved_files.append(fp)

    if not resolved_files:
        print(json.dumps({"ok": False, "error": "At least one --file or --files path is required"}, ensure_ascii=False), flush=True)
        return 1

    st_dir = get_state_dir(getattr(args, "state_dir", None))
    dt_dir = get_data_dir(st_dir, getattr(args, "data_dir", None))
    keep_typing = bool(getattr(args, "keep_typing", False))
    bot_role_doc = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    if bot_role_doc not in ("assistant", "manager"):
        bot_role_doc = "assistant"

    if not keep_typing:
        try:
            stop_typing_session(dt_dir, bot_role=_resolve_typing_stop_role(args), chat_id=chat_id)
        except Exception:
            pass

    retry_delays = (1.0, 2.0, 4.0)
    results: list[dict[str, Any]] = []
    for idx, file_path in enumerate(resolved_files):
        fields: dict[str, str] = {"chat_id": chat_id}
        if getattr(args, "caption", None) and idx == len(resolved_files) - 1:
            fields["caption"] = str(args.caption)[:1024]
        if getattr(args, "reply_to", None) is not None and idx == 0:
            fields["reply_to_message_id"] = str(args.reply_to)

        last_error: str | None = None
        sent_resp: dict[str, Any] | None = None
        for attempt in range(len(retry_delays) + 1):
            try:
                resp = telegram_api_upload(token, "sendDocument", fields, "document", file_path, timeout=30)
                if resp.get("ok"):
                    try:
                        doc_obj = (resp.get("result") or {}).get("document") or {}
                        doc_fid = str(doc_obj.get("file_id") or "").strip()
                        doc_fname = str(doc_obj.get("file_name") or file_path.name).strip()
                        media_list = (
                            [{"type": "document", "file_id": doc_fid, "filename": doc_fname}]
                            if doc_fid
                            else [{"type": "document", "filename": doc_fname}]
                        )
                        append_session_handover(
                            dt_dir,
                            direction="out",
                            chat_id=chat_id,
                            bot_role=bot_role_doc,
                            text=fields.get("caption", ""),
                            media=media_list,
                        )
                    except Exception:
                        pass
                sent_resp = resp
                break
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}: {exc.reason}"
                if exc.code >= 500 and attempt < len(retry_delays):
                    time.sleep(retry_delays[attempt])
                    continue
                break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = str(exc)
                if attempt < len(retry_delays):
                    time.sleep(retry_delays[attempt])
                    continue
                break

        if sent_resp is None or not sent_resp.get("ok"):
            err_payload = {
                "ok": False,
                "file": str(file_path),
                "error": (sent_resp or {}).get("description") or last_error or "sendDocument failed",
                "sent_before_error": len(results),
            }
            print(json.dumps(err_payload, ensure_ascii=False), flush=True)
            return 1
        results.append(sent_resp)

    if keep_typing:
        try:
            stop_role = _resolve_typing_stop_role(args)
            if stop_role is None:
                stop_typing_session(dt_dir, bot_role=None, chat_id=chat_id)
                effective_keep_role = "assistant"
            else:
                effective_keep_role = stop_role
            start_typing_session(
                dt_dir,
                bot_role=effective_keep_role,
                chat_id=chat_id,
                ttl_seconds=KEEP_TYPING_MAX_TTL_SECONDS,
                announced=True,
            )
        except Exception:
            pass

    if len(results) == 1:
        print(json.dumps(results[0], ensure_ascii=False), flush=True)
    else:
        print(json.dumps({"ok": True, "count": len(results), "results": results}, ensure_ascii=False), flush=True)
    return 0


def cmd_typing(args: argparse.Namespace) -> int:
    """Start or stop the intermittent native 'typing' indicator for a Telegram chat."""
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    chat_id = _resolve_target_chat_id(args)
    if not chat_id:
        print(
            json.dumps(
                {"ok": False, "error": "chat_id not provided and no fallback found in routing_state.json or allowed_senders"},
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 1

    if getattr(args, "stop", False):
        removed = stop_typing_session(data_dir, bot_role=_resolve_typing_stop_role(args), chat_id=chat_id)
        print(json.dumps({"ok": True, "action": "stop", "chat_id": chat_id, "removed": removed}, ensure_ascii=False), flush=True)
        return 0

    bot_arg = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    norm_role = _normalize_bot_role(bot_arg)
    session = start_typing_session(
        data_dir,
        bot_role=norm_role,
        chat_id=chat_id,
        ttl_seconds=float(getattr(args, "ttl", DEFAULT_TYPING_MAX_TTL_SECONDS)),
    )
    if not getattr(args, "no_pulse", False):
        token = _resolve_token_for_cmd(args)
        if token:
            try:
                telegram_api_call(token, "sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=3)
            except Exception:
                pass
    print(
        json.dumps(
            {
                "ok": True,
                "action": "start",
                "chat_id": chat_id,
                "bot_role": norm_role,
                "session": session,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


def cmd_notify(args: argparse.Namespace) -> int:
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)

    extra_payload: Any = None
    if args.payload_json:
        try:
            extra_payload = json.loads(args.payload_json)
        except Exception:
            extra_payload = args.payload_json

    event_id = f"evt_{int(time.time() * 1000)}_{os.getpid()}"
    event_obj: dict[str, Any] = {
        "event_id": event_id,
        "source": args.source,
        "summary": args.summary,
        "payload": extra_payload,
        "ts": time.time(),
    }
    bot_arg = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    if bot_arg in ("assistant", "manager"):
        event_obj["bot_role"] = bot_arg
    event_file = data_dir / "events_pending" / f"{event_id}.json"
    _atomic_write_json(event_file, event_obj)

    notified_http = False
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{args.port}/notify",
            data=json.dumps(event_obj).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=0.5) as resp:
            notified_http = resp.status == 200
    except Exception:
        notified_http = False

    print(
        json.dumps(
            {
                "ok": True,
                "event_id": event_id,
                "queued_file": str(event_file),
                "http_notified": notified_http,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


def cmd_heartbeat_report(args: argparse.Namespace) -> int:
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    lock_status = cleanup_stale_lock(state_dir / "wait.lock", force=False)
    pending_files = sorted(str(p.name) for p in _list_pending_json_files(data_dir))
    processing_files = sorted(str(p.name) for p in _list_processing_json_files(data_dir))
    offset_data = _read_json(data_dir / ".offset.json", default=None)
    daemons = _load_daemons(state_dir)
    poller_status = check_poller_health(state_dir)

    report = {
        "ok": True,
        "state_dir": str(state_dir),
        "data_dir": str(data_dir),
        "current_boot_id": _get_boot_id(),
        "hostname": socket.gethostname(),
        "lock": lock_status,
        "poller_alive": poller_status["alive"],
        "poller_health": poller_status["health"],
        "pending_events_count": len(pending_files),
        "pending_events": pending_files,
        "processing_events_count": len(processing_files),
        "processing_events": processing_files,
        "offset": offset_data,
        "daemons": daemons,
        "ts": time.time(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return 0


def cmd_set_routing(args: argparse.Namespace) -> int:
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    state_path = data_dir / "routing_state.json"
    all_states = _read_json(state_path, default={})
    if not isinstance(all_states, dict):
        all_states = {}

    bot_arg = str(getattr(args, "bot", "auto") or "auto").strip().lower()
    norm_role = _normalize_bot_role(bot_arg)

    if args.last_chat_id is not None:
        by_bot = all_states.get("last_chat_id_by_bot")
        if not isinstance(by_bot, dict):
            by_bot = {}
        by_bot[norm_role] = str(args.last_chat_id)
        all_states["last_chat_id_by_bot"] = by_bot
        if norm_role == "assistant" or not all_states.get("last_chat_id"):
            all_states["last_chat_id"] = str(args.last_chat_id)

    target_chat = str(
        args.chat_id
        or args.last_chat_id
        or (all_states.get("last_chat_id_by_bot") or {}).get(norm_role)
        or all_states.get("last_chat_id")
        or ""
    )
    if args.active_worker_id is not None:
        if target_chat:
            key = _routing_state_key(target_chat, bot_role=norm_role)
            entry = dict(all_states.get(key)) if isinstance(all_states.get(key), dict) else {}
            entry["active_worker_id"] = args.active_worker_id
            entry["last_activity_ts"] = time.time()
            all_states[key] = entry
        else:
            all_states["active_worker_id"] = args.active_worker_id

    _atomic_write_json(state_path, all_states)
    print(
        json.dumps(
            {
                "ok": True,
                "routing_state_path": str(state_path),
                "bot_role": norm_role,
                "last_chat_id": all_states.get("last_chat_id"),
                "target_chat": target_chat or None,
                "active_worker_id": args.active_worker_id,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


def cmd_register_daemon(args: argparse.Namespace) -> int:
    state_dir = get_state_dir(args.state_dir)
    daemons = _load_daemons(state_dir)
    entry = {
        "name": args.name,
        "command": args.daemon_command,
        "cwd": args.cwd or str(Path.cwd()),
        "pid": args.pid,
        "notes": args.notes,
        "registered_at": time.time(),
    }
    daemons[args.name] = entry
    _atomic_write_json(_daemons_path(state_dir), daemons)
    print(json.dumps({"ok": True, "daemon": entry}, ensure_ascii=False), flush=True)
    return 0


def cmd_list_daemons(args: argparse.Namespace) -> int:
    state_dir = get_state_dir(args.state_dir)
    daemons = _load_daemons(state_dir)
    print(json.dumps({"ok": True, "daemons": daemons, "count": len(daemons)}, ensure_ascii=False, indent=2), flush=True)
    return 0


def cmd_unregister_daemon(args: argparse.Namespace) -> int:
    state_dir = get_state_dir(args.state_dir)
    daemons = _load_daemons(state_dir)
    removed = daemons.pop(args.name, None) is not None
    _atomic_write_json(_daemons_path(state_dir), daemons)
    print(json.dumps({"ok": True, "name": args.name, "removed": removed}, ensure_ascii=False), flush=True)
    return 0


def _wait_pid_exit(pid: int, timeout: float) -> bool:
    """Poll `_is_pid_alive(pid)` every 0.05s until it exits or `timeout` elapses. Returns True if exited."""
    deadline = time.monotonic() + max(float(timeout), 0.0)
    while True:
        if not _is_pid_alive(pid):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return not _is_pid_alive(pid)
        time.sleep(min(0.05, remaining))


def _terminate_pid(pid: int, timeout: float = 3.0) -> tuple[bool, bool]:
    """Terminate a process cross-platform. Returns `(stopped, forced_kill)`."""
    forced_kill = False
    if sys.platform == "win32":
        PROCESS_TERMINATE = 0x0001
        terminated_via_win32 = False
        try:
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if handle:
                try:
                    if ctypes.windll.kernel32.TerminateProcess(handle, 0):
                        terminated_via_win32 = True
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            terminated_via_win32 = False

        if not terminated_via_win32:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                return True, False
            except Exception:
                pass
        return _wait_pid_exit(pid, timeout), forced_kill

    # POSIX: graceful SIGTERM then SIGKILL fallback
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True, False

    if _wait_pid_exit(pid, timeout):
        return True, False

    sigkill = getattr(signal, "SIGKILL", None)
    if sigkill is not None:
        forced_kill = True
        try:
            os.kill(pid, sigkill)
        except ProcessLookupError:
            return True, forced_kill
        return _wait_pid_exit(pid, 1.0), forced_kill

    return not _is_pid_alive(pid), forced_kill


def cmd_stop_poller(args: argparse.Namespace) -> int:
    """Stop any running telegram_poller cleanly, mark poller_health.json stopped, and remove poller.lock."""
    state_dir = get_state_dir(args.state_dir)
    timeout = max(float(getattr(args, "timeout", 3.0)), 0.0)

    lock_path = state_dir / "poller.lock"
    health_path = state_dir / "poller_health.json"
    lock_info = _read_json(lock_path, default=None)
    health_info = _read_json(health_path, default=None)

    pid: int | None = None
    boot_id: str = ""

    if isinstance(lock_info, dict) and isinstance(lock_info.get("pid"), int) and lock_info["pid"] > 0:
        pid = int(lock_info["pid"])
        boot_id = str(lock_info.get("boot_id") or "").strip()
    elif isinstance(health_info, dict):
        status = str(health_info.get("status") or "").strip().lower()
        h_pid = health_info.get("pid")
        if status == "running" and isinstance(h_pid, int) and h_pid > 0:
            pid = int(h_pid)
            boot_id = str(health_info.get("boot_id") or "").strip()

    current_boot_id = _get_boot_id()
    boot_mismatch = bool(boot_id and current_boot_id and boot_id != current_boot_id)

    was_running = False
    stopped_pid: int | None = None
    forced_kill = False
    stopped_ok = True

    if pid is not None and not boot_mismatch and _is_pid_alive(pid):
        was_running = True
        stopped_pid = pid
        stopped_ok, forced_kill = _terminate_pid(pid, timeout=timeout)

    if stopped_ok:
        if health_path.exists():
            updated_health = dict(health_info) if isinstance(health_info, dict) else {}
            updated_health["status"] = "stopped"
            updated_health["last_heartbeat_ts"] = time.time()
            _atomic_write_json(health_path, updated_health)
        try:
            lock_path.unlink(missing_ok=True)
        except Exception:
            pass

    payload: dict[str, Any] = {
        "ok": stopped_ok,
        "stopped_pid": stopped_pid,
        "was_running": was_running,
        "forced_kill": forced_kill,
        "ts": time.time(),
    }
    if not stopped_ok:
        payload["error"] = f"Poller PID {pid} did not terminate within timeout"
    print(json.dumps(payload, ensure_ascii=False), flush=True)
    return 0 if stopped_ok else 1


def _maybe_prefetch_pymupdf_remote() -> dict[str, Any] | None:
    """In VM Linux remota avvia in background l'installazione lazy di pymupdf senza bloccare start-poller."""
    try:
        import runtime_env  # noqa: E402
        if not runtime_env.is_remote_linux_vm() and os.environ.get("BACKOFFICE_FORCE_PYMUPDF_PREFETCH") != "1":
            return None
        import preventivi_engine  # noqa: E402
        return preventivi_engine.start_pymupdf_background_install()
    except Exception as exc:
        return {"ok": False, "status": "error", "error": str(exc)}


def cmd_start_poller(args: argparse.Namespace) -> int:
    """Idempotently start telegram_poller.py as a detached OS daemon and wait until healthy."""
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    stale_seconds = float(getattr(args, "health_stale_seconds", DEFAULT_HEALTH_STALE_SECONDS))
    pymupdf_prefetch = _maybe_prefetch_pymupdf_remote()

    existing = check_poller_health(state_dir, stale_seconds=stale_seconds)
    if existing["alive"]:
        health = existing["health"]
        payload_alive: dict[str, Any] = {
            "ok": True,
            "already_running": True,
            "pid": health.get("pid") if isinstance(health, dict) else None,
            "health": health,
            "ts": time.time(),
        }
        if pymupdf_prefetch is not None:
            payload_alive["pymupdf_prefetch"] = pymupdf_prefetch
        print(
            json.dumps(
                payload_alive,
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 0

    poller_script = Path(__file__).resolve().parent / "telegram_poller.py"
    cmd: list[str] = [
        sys.executable,
        str(poller_script),
        "--state-dir", str(state_dir),
        "--data-dir", str(data_dir),
        "--poll-timeout", str(args.poll_timeout),
        "--health-interval", str(args.health_interval),
        "--asset-ttl-hours", str(args.asset_ttl_hours),
    ]
    if args.users_file:
        cmd.extend(["--users-file", str(args.users_file)])
    if args.allowed_senders:
        cmd.extend(["--allowed-senders", str(args.allowed_senders)])
    if args.allow_all:
        cmd.append("--allow-all")
    if args.strict:
        cmd.append("--strict")
    if args.diagnostic:
        cmd.append("--diagnostic")
    if args.no_git_pull:
        cmd.append("--no-git-pull")
    if args.force_git_pull:
        cmd.append("--force-git-pull")
    bot_profile = str(getattr(args, "bot_profile", "all") or "all").strip().lower()
    if bot_profile != "all":
        cmd.extend(["--bot-profile", bot_profile])

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)

    wait_ready = max(float(getattr(args, "wait_ready", 5.0)), 0.0)
    deadline = time.monotonic() + wait_ready
    while True:
        rc = proc.poll()
        if rc is not None:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": f"telegram_poller exited prematurely with code {rc}",
                        "returncode": rc,
                        "pid": proc.pid,
                        "ts": time.time(),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return 1

        poller_status = check_poller_health(state_dir, stale_seconds=stale_seconds)
        if poller_status["alive"]:
            payload_started: dict[str, Any] = {
                "ok": True,
                "already_running": False,
                "pid": proc.pid,
                "health": poller_status["health"],
                "ts": time.time(),
            }
            if pymupdf_prefetch is not None:
                payload_started["pymupdf_prefetch"] = pymupdf_prefetch
            print(
                json.dumps(
                    payload_started,
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return 0

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": f"telegram_poller did not become ready within {wait_ready}s (reason: {poller_status['reason']})",
                        "pid": proc.pid,
                        "health": poller_status["health"],
                        "ts": time.time(),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return 1

        time.sleep(min(0.1, remaining))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Standalone Telegram Bridge & Event Multiplexer. "
            "ATTENZIONE: eseguire 'wait' SEMPRE con IsDaemon: false e WaitMsBeforeAsync: 500 (MAI IsDaemon: true)."
        )
    )
    parser.add_argument("--state-dir", default=None, help="Override state directory (default: ~/.gemini/telegram_bridge)")
    parser.add_argument("--data-dir", default=None, help="Override data directory (default: <state-dir>/data)")

    sub = parser.add_subparsers(dest="command", required=True)

    p_wait = sub.add_parser(
        "wait",
        help="Poll events_pending/ on disk (zero Telegram HTTP calls), check poller health, or exit idle",
        description="Disk-based FIFO event waiter with poller health monitoring (zero Telegram HTTP calls).",
        epilog="ATTENZIONE: eseguire SEMPRE con IsDaemon: false e WaitMsBeforeAsync: 500 (MAI IsDaemon: true).",
    )
    p_wait.add_argument("--max-wait", type=int, default=DEFAULT_MAX_WAIT, help="Idle timeout in seconds (default: 540)")
    p_wait.add_argument("--poll-interval", type=float, default=DEFAULT_POLL_INTERVAL, help="Disk poll interval in seconds (default: 0.5)")
    p_wait.add_argument("--coalesce-ms", type=int, default=DEFAULT_COALESCE_MS, help="Coalescing window in milliseconds after first pending event is detected; 0 disables (default: 1000)")
    p_wait.add_argument("--health-stale-seconds", type=float, default=DEFAULT_HEALTH_STALE_SECONDS, help="Max poller heartbeat age before emitting poller_down (default: 90)")
    p_wait.add_argument("--requeue-stale-seconds", type=float, default=DEFAULT_REQUEUE_STALE_SECONDS, help="Requeue orphaned events_processing/*.json older than N seconds; 0 disables (default: 600)")
    p_wait.add_argument("--skip-poller-check", action="store_true", help="Skip poller_health.json liveness checks (useful for tests or notify-only usage)")
    p_wait.add_argument("--force-unlock", action="store_true", help="Force-remove existing wait.lock")
    p_wait.add_argument("--bot-profile", choices=["all", "assistant", "manager"], default="all", help="Filter pending events by bot profile (default: all)")
    # Legacy flags kept for CLI backward compatibility (handled by telegram_poller.py)
    p_wait.add_argument("--port", type=int, default=DEFAULT_PORT, help="[Legacy/unused] Local /notify HTTP port")
    p_wait.add_argument("--allowed-senders", default=None, help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--allow-all", action="store_true", help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--users-file", default=None, help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--strict", action="store_true", help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--diagnostic", action="store_true", help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--no-git-pull", action="store_true", help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--force-git-pull", action="store_true", help="[Legacy/unused] Handled by telegram_poller.py")
    p_wait.add_argument("--session-id", default=None, help="[Legacy/unused] Handled by telegram_poller.py")

    p_ack = sub.add_parser("ack", help="Acknowledge processed event(s) in events_processing/ (preserves assets/)")
    p_ack.add_argument("event_ids", nargs="*", default=[], help="One or more event IDs to acknowledge")
    p_ack.add_argument("--event-id", dest="event_id_opt", action="append", default=None, help="Event ID to acknowledge (optional repeatable flag form)")
    p_ack.add_argument("--all", action="store_true", help="Acknowledge all events in events_processing/")
    p_ack.add_argument("--asset-ttl-hours", type=float, default=DEFAULT_ASSET_TTL_HOURS, help="TTL in hours for cleaning expired assets/ directories (default: 24)")

    p_status = sub.add_parser("status", help="Report consolidated poller, lock, queue, asset, offset, and daemon status")
    p_status.add_argument("--health-stale-seconds", type=float, default=DEFAULT_HEALTH_STALE_SECONDS, help="Max poller heartbeat age before considered stale (default: 90)")

    p_send = sub.add_parser("send", help="Send a Telegram message")
    p_send.add_argument("--chat-id", default=None, help="Target Telegram chat_id (optional; falls back to routing_state.json or allowed_senders)")
    p_send.add_argument("--text", default=None, help="Message text (pass '-' to read from stdin)")
    p_send.add_argument("--text-file", default=None, help="Read message text from UTF-8 file (avoids bash backtick/dollar expansion)")
    p_send.add_argument("--parse-mode", choices=["auto", "plain", "HTML", "Markdown"], default="auto", help="Formatting mode (default: auto Markdown->HTML with plain fallback)")
    p_send.add_argument("--reply-to", type=int, default=None, help="Optional message_id to reply to")
    p_send.add_argument("--no-preview", action="store_true", help="Disable Telegram web link preview")
    p_send.add_argument("--users-file", default=None, help="Explicit path to config/telegram_users.json for fallback chat_id")
    p_send.add_argument("--bot", choices=["auto", "assistant", "manager"], default="auto", help="Bot profile to send from (default: auto)")
    p_send.add_argument("--keep-typing", action="store_true", help="Keep/restart intermittent 'typing' indicator after sending this message")
    p_send.add_argument("--allow-placeholder", action="store_true", help="Bypass suppression of legacy placeholder ack messages")

    p_send_doc = sub.add_parser("send-document", help="Send one or more file/PDF documents to Telegram")
    p_send_doc.add_argument("--chat-id", default=None, help="Target Telegram chat_id (optional; falls back to routing_state.json or allowed_senders)")
    p_send_doc.add_argument("--file", action="append", default=None, help="Path (or user:///runtime:// URI) of a document to send (repeatable)")
    p_send_doc.add_argument("--files", nargs="+", default=None, help="Multiple file paths/URIs to send sequentially")
    p_send_doc.add_argument("--caption", default=None, help="Optional caption (max 1024 chars)")
    p_send_doc.add_argument("--reply-to", type=int, default=None, help="Optional message_id to reply to")
    p_send_doc.add_argument("--users-file", default=None, help="Explicit path to config/telegram_users.json for fallback chat_id")
    p_send_doc.add_argument("--bot", choices=["auto", "assistant", "manager"], default="auto", help="Bot profile to send from (default: auto)")
    p_send_doc.add_argument("--keep-typing", action="store_true", help="Keep/restart intermittent 'typing' indicator after sending document(s)")

    p_typing = sub.add_parser("typing", help="Start or stop intermittent 'typing' indicator for a chat")
    p_typing.add_argument("--chat-id", default=None, help="Target Telegram chat_id (optional; falls back to routing_state.json or allowed_senders)")
    p_typing.add_argument("--bot", choices=["auto", "assistant", "manager"], default="auto", help="Bot profile (default: auto)")
    p_typing.add_argument("--stop", action="store_true", help="Stop active typing session for chat_id")
    p_typing.add_argument("--ttl", type=float, default=DEFAULT_TYPING_MAX_TTL_SECONDS, help=f"Max safety TTL in seconds (default: {int(DEFAULT_TYPING_MAX_TTL_SECONDS)})")
    p_typing.add_argument("--no-pulse", action="store_true", help="Do not send an immediate one-shot sendChatAction pulse")
    p_typing.add_argument("--users-file", default=None, help="Explicit path to config/telegram_users.json for fallback chat_id")

    p_notify = sub.add_parser("notify", help="Enqueue pending event and ping local /notify")
    p_notify.add_argument("--source", required=True, help="Event source identifier")
    p_notify.add_argument("--summary", required=True, help="Short event summary")
    p_notify.add_argument("--payload-json", default=None, help="Optional JSON payload string")
    p_notify.add_argument("--port", type=int, default=DEFAULT_PORT, help="Local /notify HTTP port (default: 8765)")
    p_notify.add_argument("--bot", choices=["auto", "assistant", "manager"], default="auto", help="Optional target bot profile tag (default: auto)")

    sub.add_parser("heartbeat-report", help="Clean stale locks and report bridge health")

    p_sr = sub.add_parser("set-routing", help="Atomically update routing_state.json")
    p_sr.add_argument("--active-worker-id", default=None, help="Active worker conversation ID")
    p_sr.add_argument("--last-chat-id", default=None, help="Last Telegram chat_id")
    p_sr.add_argument("--chat-id", default=None, help="Target chat_id entry to update (defaults to last-chat-id)")
    p_sr.add_argument("--bot", choices=["auto", "assistant", "manager"], default="auto", help="Bot profile to update routing for (default: auto)")

    p_rd = sub.add_parser("register-daemon", help="Register a background IsDaemon process in daemons.json")
    p_rd.add_argument("--name", required=True, help="Unique daemon name")
    p_rd.add_argument("--command", dest="daemon_command", required=True, help="Command to restart the daemon")
    p_rd.add_argument("--cwd", default=None, help="Working directory")
    p_rd.add_argument("--pid", type=int, default=None, help="Optional PID")
    p_rd.add_argument("--notes", default=None, help="Optional notes")

    sub.add_parser("list-daemons", help="List registered background daemons from daemons.json")

    p_ud = sub.add_parser("unregister-daemon", help="Remove a daemon entry from daemons.json")
    p_ud.add_argument("--name", required=True, help="Unique daemon name to remove")

    p_stop = sub.add_parser("stop-poller", help="Stop any running telegram_poller daemon cleanly")
    p_stop.add_argument("--timeout", type=float, default=3.0, help="Graceful shutdown wait timeout in seconds before SIGKILL (default: 3.0)")
    p_stop.add_argument("--health-stale-seconds", type=float, default=DEFAULT_HEALTH_STALE_SECONDS, help="Health stale threshold in seconds (default: 90)")

    p_start = sub.add_parser("start-poller", help="Idempotently start telegram_poller.py as a detached OS daemon")
    p_start.add_argument("--wait-ready", type=float, default=5.0, help="Max seconds to wait for poller_health.json to report alive (default: 5.0)")
    p_start.add_argument("--poll-timeout", type=int, default=30, help="Telegram getUpdates long-poll timeout in seconds (default: 30)")
    p_start.add_argument("--health-interval", type=float, default=30.0, help="Heartbeat update interval in seconds (default: 30)")
    p_start.add_argument("--health-stale-seconds", type=float, default=DEFAULT_HEALTH_STALE_SECONDS, help="Max poller heartbeat age before considered stale (default: 90)")
    p_start.add_argument("--users-file", default=None, help="Explicit path to config/telegram_users.json")
    p_start.add_argument("--allowed-senders", default=None, help="Comma-separated chat_id/user_id whitelist")
    p_start.add_argument("--allow-all", action="store_true", help="Allow incoming messages even if allowed_senders is empty")
    p_start.add_argument("--strict", action="store_true", help="Force strict_mode (drop unknown senders silently)")
    p_start.add_argument("--diagnostic", action="store_true", help="Diagnostic/onboarding mode")
    p_start.add_argument("--no-git-pull", action="store_true", help="Skip initial ensure_git_pull_once on user repo")
    p_start.add_argument("--force-git-pull", action="store_true", help="Force git pull ignoring session cache")
    p_start.add_argument("--asset-ttl-hours", type=float, default=DEFAULT_ASSET_TTL_HOURS, help="TTL in hours for cleaning expired assets/ directories (default: 24)")
    p_start.add_argument("--bot-profile", choices=["all", "assistant", "manager"], default="all", help="Active bot profile(s) for poller (default: all)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "wait":
        return cmd_wait(args)
    if args.command == "ack":
        return cmd_ack(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "send":
        return cmd_send(args)
    if args.command == "send-document":
        return cmd_send_document(args)
    if args.command == "typing":
        return cmd_typing(args)
    if args.command == "notify":
        return cmd_notify(args)
    if args.command == "heartbeat-report":
        return cmd_heartbeat_report(args)
    if args.command == "set-routing":
        return cmd_set_routing(args)
    if args.command == "register-daemon":
        return cmd_register_daemon(args)
    if args.command == "list-daemons":
        return cmd_list_daemons(args)
    if args.command == "unregister-daemon":
        return cmd_unregister_daemon(args)
    if args.command == "stop-poller":
        return cmd_stop_poller(args)
    if args.command == "start-poller":
        return cmd_start_poller(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
