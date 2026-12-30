#!/usr/bin/env python3
"""Standalone cross-platform Telegram Long-Polling Daemon (`IsDaemon: true`).

Continuously polls Telegram `getUpdates`, pre-downloads media into
`<data_dir>/events_pending/assets/<event_id>/`, writes atomic event JSON files
into `<data_dir>/events_pending/`, commits `<data_dir>/.offset.json` strictly
after disk persistence, maintains `<state_dir>/poller_health.json`, dynamically
reloads `telegram_users.json` on change, and cleans expired media assets (TTL).

Zero external dependencies (Python 3.11+ stdlib only).
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import random
import re
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.error
from pathlib import Path
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import telegram_bridge as tb  # noqa: E402
import telegram_users_manager as tum  # noqa: E402
import user_repo_git  # noqa: E402
from telegram_bridge import (  # noqa: E402
    DEFAULT_ASSET_TTL_HOURS,
    SingleInstanceLock,
    atomic_write_json,
    cleanup_expired_assets,
    get_data_dir,
    get_state_dir,
    resolve_bot_token,
)

# Ensure UTF-8 stdout/stderr on Windows
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

DEFAULT_POLLER_POLL_TIMEOUT = 30
DEFAULT_HEALTH_INTERVAL = 30.0
ASSET_CLEANUP_INTERVAL_SECONDS = 3600.0
BACKOFF_STEPS = (2.0, 4.0, 8.0, 16.0, 30.0, 60.0)
TRANSIENT_NET_BACKOFF_STEPS = (2.0, 4.0, 8.0, 12.0, 15.0)
CONFLICT_409_BACKOFF_STEPS = (30.0, 45.0, 60.0)

_BOT_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


class _PollerShutdown(BaseException):
    """Signal-triggered immediate shutdown exception (bypasses `except Exception`)."""


# ---------------------------------------------------------------------------
# Token-Safe Rotating Logger
# ---------------------------------------------------------------------------

def _normalize_token_list(token: str | list[str] | tuple[str, ...] | set[str] | None = None) -> list[str]:
    if token is None:
        return []
    if isinstance(token, str):
        return [token] if token else []
    out: list[str] = []
    for item in token:
        if isinstance(item, str) and item:
            out.append(item)
    return out


def mask_token_text(text: str, token: str | list[str] | tuple[str, ...] | set[str] | None = None) -> str:
    """Mask Telegram bot tokens in arbitrary text/log/error strings."""
    if not text:
        return text
    masked = _BOT_TOKEN_RE.sub("bot***REDACTED***", text)
    for tok in _normalize_token_list(token):
        masked = masked.replace(tok, "***REDACTED***")
    return masked


class TokenMaskingFormatter(logging.Formatter):
    """Logging formatter that always redacts Telegram bot tokens."""

    def __init__(
        self,
        fmt: str,
        token: str | list[str] | tuple[str, ...] | set[str] | None = None,
    ) -> None:
        super().__init__(fmt)
        self._tokens = _normalize_token_list(token)

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        return mask_token_text(rendered, self._tokens)


def setup_poller_logger(
    state_dir: Path,
    token: str | list[str] | tuple[str, ...] | set[str] | None = None,
) -> logging.Logger:
    """Configure a rotating UTF-8 file logger at `<state_dir>/logs/telegram_poller.log`."""
    logs_dir = state_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "telegram_poller.log"

    logger = logging.getLogger(f"telegram_poller.{state_dir}")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # Clear existing handlers if re-initialized (e.g. in tests)
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass

    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    formatter = TokenMaskingFormatter(
        "%(asctime)s [%(levelname)s] [pid=%(process)d] %(message)s",
        token=token,
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger


# ---------------------------------------------------------------------------
# Dynamic `telegram_users.json` Reloader & Auth Evaluator
# ---------------------------------------------------------------------------

class DynamicUsersConfig:
    """Watches `telegram_users.json` by (mtime_ns, size) and reloads on change."""

    def __init__(
        self,
        users_file_path: Path | None,
        allowed_senders: set[str],
        allow_all: bool = False,
        strict_cli: bool = False,
        logger: logging.Logger | None = None,
    ) -> None:
        self.users_file_path = users_file_path
        self.allowed_senders = {str(s).strip() for s in allowed_senders if str(s).strip()}
        self.effective_allow_all = tb._is_allow_all_enabled(allow_all)
        self.strict_cli = bool(strict_cli)
        self.logger = logger

        self._lock = threading.Lock()
        self._last_stat: tuple[int, int] | None = None
        self.users_config: dict[str, Any] | None = None
        self.has_users_config: bool = False
        self.effective_strict: bool = False
        self.banned_ids: set[str] = set()
        self.allowed_by_id: dict[str, dict[str, Any]] = {}
        self.merged_allowed_ids: set[str] = set()
        self.pending_empty_id_count: int = 0

        self.reload_if_changed(force=True)

    def reload_if_changed(self, force: bool = False) -> bool:
        """Check file mtime/size and reload `telegram_users.json` if modified."""
        with self._lock:
            if self.users_file_path is None:
                if force:
                    self._apply_config(None)
                return False

            try:
                st = self.users_file_path.stat()
                sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
            except OSError:
                sig = None

            if not force and sig == self._last_stat:
                return False

            self._last_stat = sig
            loaded = tum.load_users_config(self.users_file_path) if sig is not None else None
            self._apply_config(loaded)
            if self.logger is not None:
                self.logger.info(
                    "Reloaded telegram_users.json (%s): exists=%s strict=%s allowed=%d banned=%d pending_empty_id=%d",
                    self.users_file_path,
                    self.has_users_config,
                    self.effective_strict,
                    len(self.allowed_by_id),
                    len(self.banned_ids),
                    self.pending_empty_id_count,
                )
            return True

    def _apply_config(self, config: dict[str, Any] | None) -> None:
        self.users_config = config
        self.has_users_config = isinstance(config, dict)
        self.effective_strict = (
            tb._is_strict_mode_enabled(self.strict_cli, config) if self.has_users_config else False
        )
        self.banned_ids = set()
        self.allowed_by_id = {}
        self.merged_allowed_ids = set(self.allowed_senders)
        self.pending_empty_id_count = 0

        if not self.has_users_config or config is None:
            return

        allowed_entries = [item for item in (config.get("allowed") or []) if isinstance(item, dict)]
        banned_entries = [item for item in (config.get("banned") or []) if isinstance(item, dict)]
        self.banned_ids = {
            str(item.get("id", "")).strip()
            for item in banned_entries
            if str(item.get("id", "")).strip()
        }
        self.allowed_by_id = {
            str(item.get("id", "")).strip(): item
            for item in allowed_entries
            if str(item.get("id", "")).strip()
        }
        self.merged_allowed_ids = set(self.allowed_by_id.keys()) | set(self.allowed_senders)
        self.pending_empty_id_count = sum(
            1 for item in allowed_entries if not str(item.get("id", "")).strip()
        )

    def evaluate_diagnostic_status(self, user_id: str, chat_id: str) -> str:
        """Compute `auth_status` string for `--diagnostic` mode."""
        with self._lock:
            if self.has_users_config:
                if (user_id and user_id in self.banned_ids) or (chat_id and chat_id in self.banned_ids):
                    return "banned"
                if (
                    self.effective_allow_all
                    or (user_id and user_id in self.merged_allowed_ids)
                    or (chat_id and chat_id in self.merged_allowed_ids)
                ):
                    return "authorized"
                if self.effective_strict:
                    return "unknown_strict_blocked"
                return "unknown_unverified"

            if self.effective_allow_all or (
                self.allowed_senders and (chat_id in self.allowed_senders or user_id in self.allowed_senders)
            ):
                return "authorized"
            return "unauthorized"

    def evaluate_message_auth(self, user_id: str, chat_id: str) -> tuple[bool, dict[str, Any] | None]:
        """Evaluate authorization for an incoming message.

        Returns `(should_accept, auth_payload)`.
        """
        with self._lock:
            if self.has_users_config:
                if (user_id and user_id in self.banned_ids) or (chat_id and chat_id in self.banned_ids):
                    return False, None

                if (
                    self.effective_allow_all
                    or (user_id and user_id in self.merged_allowed_ids)
                    or (chat_id and chat_id in self.merged_allowed_ids)
                ):
                    matched_user = self.allowed_by_id.get(user_id) or self.allowed_by_id.get(chat_id)
                    return True, {
                        "status": "authorized",
                        "strict_mode": self.effective_strict,
                        "user": matched_user,
                    }

                if self.effective_strict:
                    return False, None

                hint = (
                    f"Sono presenti {self.pending_empty_id_count} record con id vuoto in telegram_users.json: "
                    "chiedi nome, cognome e numero di telefono per verificare l'identita e associare l'ID."
                    if self.pending_empty_id_count > 0
                    else "Nessun record con id vuoto disponibile: chiedi di rivolgersi all admin e banna se non autorizzato"
                )
                return True, {
                    "status": "unknown_unverified",
                    "strict_mode": False,
                    "warning": "ATTENZIONE: utente non abilitato, al momento sconosciuto. NON eseguire richieste prima della verifica identita.",
                    "pending_empty_id_count": self.pending_empty_id_count,
                    "pending_empty_id_hint": hint,
                    "users_file": str(self.users_file_path) if self.users_file_path else None,
                }

            # Legacy mode (no telegram_users.json)
            if not self.effective_allow_all:
                if not self.allowed_senders or (
                    chat_id not in self.allowed_senders and user_id not in self.allowed_senders
                ):
                    return False, None
            return True, None


# ---------------------------------------------------------------------------
# Media Pre-Download (`events_pending/assets/<event_id>/`)
# ---------------------------------------------------------------------------

def _safe_filename(name: str, fallback: str) -> str:
    cleaned = Path(name).name.strip() if name else ""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", cleaned)
    return cleaned or fallback


def extract_media_to_assets(
    token: str,
    msg: dict[str, Any],
    data_dir: Path,
    event_id: str,
    logger: logging.Logger | None = None,
) -> list[dict[str, str]]:
    """Pre-download voice, audio, photo (largest), document, and video_note into assets/<event_id>/."""
    media: list[dict[str, str]] = []
    msg_id = msg.get("message_id", int(time.time()))
    assets_dir = data_dir / "events_pending" / "assets" / event_id

    downloads: list[tuple[str, str, Path]] = []

    voice = msg.get("voice")
    if isinstance(voice, dict) and voice.get("file_id"):
        downloads.append(("voice", str(voice["file_id"]), assets_dir / f"voice_{msg_id}.ogg"))

    audio = msg.get("audio")
    if isinstance(audio, dict) and audio.get("file_id"):
        raw_audio_name = str(audio.get("file_name") or "").strip()
        if raw_audio_name:
            audio_fname = f"audio_{msg_id}_{_safe_filename(raw_audio_name, 'track.mp3')}"
        else:
            mime = str(audio.get("mime_type") or "").lower()
            ext = ".ogg" if "ogg" in mime else (".m4a" if "m4a" in mime or "mp4" in mime else ".mp3")
            audio_fname = f"audio_{msg_id}{ext}"
        downloads.append(("audio", str(audio["file_id"]), assets_dir / audio_fname))

    photos = msg.get("photo")
    if isinstance(photos, list) and photos:
        largest = photos[-1]
        if isinstance(largest, dict) and largest.get("file_id"):
            downloads.append(("photo", str(largest["file_id"]), assets_dir / f"photo_{msg_id}.jpg"))

    doc = msg.get("document")
    if isinstance(doc, dict) and doc.get("file_id"):
        orig_name = _safe_filename(str(doc.get("file_name") or ""), f"doc_{msg_id}.bin")
        downloads.append(("document", str(doc["file_id"]), assets_dir / f"doc_{msg_id}_{orig_name}"))

    video_note = msg.get("video_note")
    if isinstance(video_note, dict) and video_note.get("file_id"):
        downloads.append(("video_note", str(video_note["file_id"]), assets_dir / f"video_note_{msg_id}.mp4"))

    for media_type, file_id, dest in downloads:
        try:
            saved = tb.download_telegram_file(token, file_id, dest)
            if saved is not None:
                media.append({"type": media_type, "path": str(saved), "file_id": file_id, "filename": saved.name})
        except Exception as exc:
            if logger is not None:
                logger.warning(
                    "Failed to download %s media for event_id=%s: %s",
                    media_type,
                    event_id,
                    mask_token_text(str(exc), token),
                )

    return media


# ---------------------------------------------------------------------------
# Health State Manager (`poller_health.json`)
# ---------------------------------------------------------------------------

class PollerHealthTracker:
    """Thread-safe writer for `<state_dir>/poller_health.json`."""

    def __init__(
        self,
        state_dir: Path,
        initial_offset: int | None = None,
        token: str | list[str] | tuple[str, ...] | set[str] | None = None,
    ) -> None:
        self.health_path = state_dir / "poller_health.json"
        self._lock = threading.Lock()
        self._tokens = _normalize_token_list(token)
        now = time.time()
        self._state: dict[str, Any] = {
            "status": "running",
            "pid": os.getpid(),
            "boot_id": tb._get_boot_id(),
            "hostname": socket.gethostname(),
            "started_at": now,
            "last_poll_ok_ts": None,
            "last_heartbeat_ts": now,
            "last_error": None,
            "last_error_ts": None,
            "consecutive_errors": 0,
            "conflict_409_count": 0,
            "timeout_error_since_ts": None,
            "network_status": "unknown",
            "network_down_since_ts": None,
            "network_recovered_ts": None,
            "last_recovery_downtime_sec": None,
            "last_recovery_error_count": 0,
            "last_recovered_error": None,
            "updates_processed": 0,
            "offset": initial_offset,
            "bots": {},
        }
        self.flush()

    def flush(self) -> None:
        with self._lock:
            self._state["last_heartbeat_ts"] = time.time()
            snapshot = dict(self._state)
        try:
            atomic_write_json(self.health_path, snapshot)
        except Exception:
            pass

    def record_poll_ok(
        self,
        updates_count: int = 0,
        offset: int | None = None,
        bot_role: str | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        recovery_info: dict[str, Any] | None = None
        with self._lock:
            prev_consecutive = int(self._state.get("consecutive_errors", 0))
            if prev_consecutive > 0:
                down_since = (
                    self._state.get("network_down_since_ts")
                    or self._state.get("timeout_error_since_ts")
                    or self._state.get("last_error_ts")
                    or now
                )
                downtime_sec = round(max(0.0, now - float(down_since)), 1)
                prev_err = self._state.get("last_error")
                self._state["network_recovered_ts"] = now
                self._state["last_recovery_downtime_sec"] = downtime_sec
                self._state["last_recovery_error_count"] = prev_consecutive
                self._state["last_recovered_error"] = prev_err
                self._state["last_error"] = None
                recovery_info = {
                    "recovered_ts": now,
                    "downtime_sec": downtime_sec,
                    "error_count": prev_consecutive,
                    "last_error": prev_err,
                }
            self._state["status"] = "running"
            self._state["network_status"] = "online"
            self._state["network_down_since_ts"] = None
            self._state["last_poll_ok_ts"] = now
            self._state["last_heartbeat_ts"] = now
            self._state["consecutive_errors"] = 0
            self._state["timeout_error_since_ts"] = None
            if updates_count:
                self._state["updates_processed"] = int(self._state.get("updates_processed", 0)) + updates_count
            if offset is not None:
                self._state["offset"] = offset
            if bot_role:
                bots_map = self._state.setdefault("bots", {})
                b_entry = bots_map.setdefault(bot_role, {"updates_processed": 0})
                b_entry["last_poll_ok_ts"] = now
                b_entry["network_status"] = "online"
                if prev_consecutive > 0:
                    b_entry["last_error"] = None
                    b_entry["network_recovered_ts"] = now
                if updates_count:
                    b_entry["updates_processed"] = int(b_entry.get("updates_processed", 0)) + updates_count
                if offset is not None:
                    b_entry["offset"] = offset
            snapshot = dict(self._state)
        try:
            atomic_write_json(self.health_path, snapshot)
        except Exception:
            pass
        return recovery_info

    def record_error(
        self,
        error_msg: str,
        is_409: bool = False,
        is_timeout: bool = False,
        is_network: bool = False,
        bot_role: str | None = None,
    ) -> int:
        now = time.time()
        safe_err = mask_token_text(error_msg, self._tokens)
        with self._lock:
            self._state["last_error"] = safe_err
            self._state["last_error_ts"] = now
            self._state["last_heartbeat_ts"] = now
            self._state["consecutive_errors"] = int(self._state.get("consecutive_errors", 0)) + 1
            if is_409:
                self._state["conflict_409_count"] = int(self._state.get("conflict_409_count", 0)) + 1
            if is_timeout and self._state.get("timeout_error_since_ts") is None:
                self._state["timeout_error_since_ts"] = now
            if is_network or is_timeout:
                self._state["network_status"] = "degraded"
                if self._state.get("network_down_since_ts") is None:
                    self._state["network_down_since_ts"] = now
            if bot_role:
                bots_map = self._state.setdefault("bots", {})
                b_entry = bots_map.setdefault(bot_role, {"updates_processed": 0})
                b_entry["last_error"] = safe_err
                b_entry["last_error_ts"] = now
                if is_network or is_timeout:
                    b_entry["network_status"] = "degraded"
            consecutive = int(self._state["consecutive_errors"])
            snapshot = dict(self._state)
        try:
            atomic_write_json(self.health_path, snapshot)
        except Exception:
            pass
        return consecutive

    def get_conflict_409_count(self) -> int:
        with self._lock:
            return int(self._state.get("conflict_409_count", 0))

    def set_offset(self, offset: int | None, bot_role: str | None = None) -> None:
        with self._lock:
            self._state["offset"] = offset
            if bot_role:
                bots_map = self._state.setdefault("bots", {})
                b_entry = bots_map.setdefault(bot_role, {"updates_processed": 0})
                b_entry["offset"] = offset

    def mark_stopped(self) -> None:
        with self._lock:
            self._state["status"] = "stopped"
            self._state["last_heartbeat_ts"] = time.time()
            snapshot = dict(self._state)
        try:
            atomic_write_json(self.health_path, snapshot)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Update Processing & Poll Iteration
# ---------------------------------------------------------------------------

def resolve_bot_offset_path(data_dir: Path, bot_role: str = "assistant", single_bot: bool = True) -> Path:
    """Risolve il file offset atomico per ruolo, migrando `.offset.json` -> `.offset_assistant.json` in dual-bot."""
    norm_role = "manager" if str(bot_role or "").strip().lower() == "manager" else "assistant"
    legacy_path = data_dir / ".offset.json"
    if single_bot and norm_role == "assistant":
        return legacy_path
    role_path = data_dir / f".offset_{norm_role}.json"
    if norm_role == "assistant" and not role_path.exists() and legacy_path.is_file():
        try:
            shutil.copy2(legacy_path, role_path)
        except Exception:
            pass
    return role_path


def _commit_offset(
    offset_path: Path,
    offset: int,
    health: PollerHealthTracker,
    bot_role: str | None = None,
) -> None:
    atomic_write_json(offset_path, {"offset": offset, "ts": time.time()})
    health.set_offset(offset, bot_role=bot_role)


DEFAULT_TYPING_TTL_SECONDS = tb.DEFAULT_TYPING_MAX_TTL_SECONDS
DEFAULT_TYPING_FALLBACK_DELAY_SECONDS = tb.DEFAULT_TYPING_FALLBACK_DELAY_SECONDS
TYPING_TELEGRAM_DURATION_SECONDS = 5.0
TYPING_BURST_INTERVAL_RANGE: tuple[float, float] = (3.8, 4.3)
TYPING_PAUSE_RANGE: tuple[float, float] = (1.0, 3.0)
TYPING_SYNC_INTERVAL_SECONDS = 1.0


def compute_next_typing_delay(
    burst_remaining: int,
    rng: random.Random | None = None,
) -> tuple[float, int]:
    """Compute delay before next sendChatAction('typing') pulse.

    Alternates bursts of 1-2 pulses (3.8-4.3s apart, continuous on Telegram)
    with a 1-3s visible pause after Telegram's 5s typing expiration (6.0-8.0s).
    """
    r = rng if rng is not None else random
    if burst_remaining > 0:
        return r.uniform(*TYPING_BURST_INTERVAL_RANGE), burst_remaining - 1
    visible_pause = r.uniform(*TYPING_PAUSE_RANGE)
    delay = TYPING_TELEGRAM_DURATION_SECONDS + visible_pause
    next_burst = r.choice((0, 1))
    return delay, next_burst


def _send_typing_action(token: str, chat_id: str) -> str:
    """Invia l'indicatore nativo 'sta scrivendo...' (best-effort, non bloccante).

    Returns one of: 'ok', 'stop' (HTTP 400/403), 'rate_limited:<sec>', or 'error'.
    """
    if not token or not chat_id:
        return "stop"
    try:
        tb.telegram_api_call(token, "sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=3)
        return "ok"
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 403):
            return "stop"
        if exc.code == 429:
            retry_after = 10.0
            try:
                _, parsed_body = _parse_http_error_body(exc)
                if isinstance(parsed_body, dict):
                    params_obj = parsed_body.get("parameters")
                    if isinstance(params_obj, dict) and params_obj.get("retry_after") is not None:
                        retry_after = max(1.0, float(params_obj["retry_after"]))
            except Exception:
                retry_after = 10.0
            return f"rate_limited:{retry_after}"
        return "error"
    except Exception:
        return "error"


def _send_fallback_message(token: str, chat_id: str, text: str) -> str:
    """Invia un breve avviso di fallback a 0 token se la lavorazione supera la soglia senza preavviso.

    Returns one of: 'ok', 'stop' (HTTP 400/403), 'rate_limited:<sec>', or 'error'.
    """
    if not token or not chat_id or not text:
        return "stop"
    try:
        tb.telegram_api_call(
            token,
            "sendMessage",
            {"chat_id": chat_id, "text": text},
            timeout=5,
        )
        return "ok"
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 403):
            return "stop"
        if exc.code == 429:
            retry_after = 10.0
            try:
                _, parsed_body = _parse_http_error_body(exc)
                if isinstance(parsed_body, dict):
                    params_obj = parsed_body.get("parameters")
                    if isinstance(params_obj, dict) and params_obj.get("retry_after") is not None:
                        retry_after = max(1.0, float(params_obj["retry_after"]))
            except Exception:
                retry_after = 10.0
            return f"rate_limited:{retry_after}"
        return "error"
    except Exception:
        return "error"


class TypingIndicatorManager:
    """Manages intermittent native 'typing' pulses driven by disk markers."""

    def __init__(
        self,
        *,
        data_dir: Path,
        tokens_by_role: dict[str, str],
        stop_event: threading.Event,
        logger: logging.Logger | None = None,
        ttl_seconds: float = DEFAULT_TYPING_TTL_SECONDS,
        sync_interval: float = TYPING_SYNC_INTERVAL_SECONDS,
        fallback_delay_seconds: float | None = DEFAULT_TYPING_FALLBACK_DELAY_SECONDS,
        fallback_text: str = tb.DEFAULT_TYPING_FALLBACK_TEXT,
        rng: random.Random | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.tokens_by_role = dict(tokens_by_role)
        self.stop_event = stop_event
        self.logger = logger
        self.ttl_seconds = max(5.0, float(ttl_seconds))
        self.sync_interval = max(0.05, float(sync_interval))
        if fallback_delay_seconds is None or float(fallback_delay_seconds) <= 0:
            self.fallback_delay_seconds = 0.0
        else:
            self.fallback_delay_seconds = float(fallback_delay_seconds)
        self.fallback_text = str(fallback_text or tb.DEFAULT_TYPING_FALLBACK_TEXT)
        self._rng = rng if rng is not None else random.Random()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._sessions: dict[tuple[str, str], dict[str, Any]] = {}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run_loop,
            name="poller-typing",
            daemon=True,
        )
        self._thread.start()

    def stop(self, join_timeout: float = 1.0) -> None:
        self._wake.set()
        if self._thread is not None and self._thread.is_alive():
            try:
                self._thread.join(timeout=max(0.1, float(join_timeout)))
            except Exception:
                pass

    def activate(
        self,
        bot_role: str,
        chat_id: str,
        ttl_seconds: float | None = None,
    ) -> dict[str, Any]:
        norm_role = "manager" if str(bot_role or "").strip().lower() == "manager" else "assistant"
        chat_str = str(chat_id or "").strip()
        payload = tb.start_typing_session(
            self.data_dir,
            bot_role=norm_role,
            chat_id=chat_str,
            ttl_seconds=self.ttl_seconds if ttl_seconds is None else float(ttl_seconds),
        )
        now_mono = time.monotonic()
        with self._lock:
            self._sessions[(norm_role, chat_str)] = {
                "started_at": float(payload["started_at"]),
                "next_pulse_mono": now_mono,
                "burst_remaining": self._rng.choice((0, 1)),
                "announced": False,
            }
        self._wake.set()
        return payload

    def step_once(
        self,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> float:
        """Synchronize with disk markers, fire due fallback/typing actions, and return wait duration."""
        cur_mono = float(time.monotonic() if now_mono is None else now_mono)
        cur_wall = float(time.time() if now_wall is None else now_wall)

        disk_records = tb.list_active_typing_sessions(self.data_dir, now_ts=cur_wall)
        disk_map: dict[tuple[str, str], dict[str, Any]] = {}
        for rec in disk_records:
            r_role = "manager" if str(rec.get("bot_role") or "").strip().lower() == "manager" else "assistant"
            r_chat = str(rec.get("chat_id") or "").strip()
            if r_chat:
                disk_map[(r_role, r_chat)] = rec

        due_keys: list[tuple[str, str]] = []
        fallback_due_keys: list[tuple[str, str]] = []
        with self._lock:
            for key in list(self._sessions.keys()):
                if key not in disk_map:
                    self._sessions.pop(key, None)

            for key, rec in disk_map.items():
                try:
                    rec_started = float(rec.get("started_at") or 0.0)
                except Exception:
                    rec_started = 0.0
                rec_announced = bool(rec.get("announced", False))
                existing = self._sessions.get(key)
                if existing is None:
                    self._sessions[key] = {
                        "started_at": rec_started,
                        "next_pulse_mono": cur_mono,
                        "burst_remaining": self._rng.choice((0, 1)),
                        "announced": rec_announced,
                    }
                elif rec_started > float(existing.get("started_at") or 0.0):
                    existing["started_at"] = rec_started
                    existing["announced"] = rec_announced
                    existing["next_pulse_mono"] = min(float(existing["next_pulse_mono"]), cur_mono)
                elif rec_announced:
                    existing["announced"] = True

            for key, entry in self._sessions.items():
                if (
                    self.fallback_delay_seconds > 0
                    and not entry.get("announced", False)
                    and (cur_wall - float(entry.get("started_at") or 0.0)) >= self.fallback_delay_seconds
                ):
                    fallback_due_keys.append(key)
                if float(entry["next_pulse_mono"]) <= cur_mono:
                    due_keys.append(key)

        for role, chat_id in fallback_due_keys:
            if self.stop_event.is_set():
                break
            is_active, fresh_rec = tb.is_typing_session_active(
                self.data_dir,
                bot_role=role,
                chat_id=chat_id,
                now_ts=cur_wall,
            )
            if not is_active:
                with self._lock:
                    self._sessions.pop((role, chat_id), None)
                due_keys = [k for k in due_keys if k != (role, chat_id)]
                continue
            fresh_announced = bool((fresh_rec or {}).get("announced", False))
            try:
                fresh_started = float((fresh_rec or {}).get("started_at") or 0.0)
            except Exception:
                fresh_started = 0.0
            if fresh_announced:
                with self._lock:
                    entry = self._sessions.get((role, chat_id))
                    if entry is not None:
                        entry["announced"] = True
                continue
            if (cur_wall - fresh_started) < self.fallback_delay_seconds:
                with self._lock:
                    entry = self._sessions.get((role, chat_id))
                    if entry is not None:
                        entry["started_at"] = fresh_started
                continue

            token = self.tokens_by_role.get(role) or next(iter(self.tokens_by_role.values()), "")
            fb_outcome = _send_fallback_message(token, chat_id, self.fallback_text)
            if fb_outcome == "stop":
                tb.stop_typing_session(self.data_dir, bot_role=role, chat_id=chat_id)
                with self._lock:
                    self._sessions.pop((role, chat_id), None)
                due_keys = [k for k in due_keys if k != (role, chat_id)]
                if self.logger is not None:
                    self.logger.info("Stopped typing session on fallback for %s:%s (chat unavailable/blocked)", role, chat_id)
                continue
            if fb_outcome == "ok":
                with self._lock:
                    entry = self._sessions.get((role, chat_id))
                    if entry is not None:
                        entry["announced"] = True
                tb.mark_typing_session_announced(
                    self.data_dir,
                    bot_role=role,
                    chat_id=chat_id,
                    now_ts=cur_wall,
                )
                if (role, chat_id) not in due_keys:
                    due_keys.append((role, chat_id))
                if self.logger is not None:
                    self.logger.info("Sent 0-token fallback progress notice for %s:%s", role, chat_id)
                continue
            with self._lock:
                entry = self._sessions.get((role, chat_id))
                if entry is not None:
                    entry["announced"] = True
            if self.logger is not None:
                self.logger.warning("Fallback progress notice failed (%s) for %s:%s", fb_outcome, role, chat_id)

        for role, chat_id in due_keys:
            if self.stop_event.is_set():
                break
            is_active, _ = tb.is_typing_session_active(
                self.data_dir,
                bot_role=role,
                chat_id=chat_id,
                now_ts=cur_wall,
            )
            if not is_active:
                with self._lock:
                    self._sessions.pop((role, chat_id), None)
                continue

            token = self.tokens_by_role.get(role) or next(iter(self.tokens_by_role.values()), "")
            outcome = _send_typing_action(token, chat_id)

            if outcome == "stop":
                tb.stop_typing_session(self.data_dir, bot_role=role, chat_id=chat_id)
                with self._lock:
                    self._sessions.pop((role, chat_id), None)
                if self.logger is not None:
                    self.logger.info("Stopped typing session for %s:%s (chat unavailable/blocked)", role, chat_id)
                continue

            if outcome.startswith("rate_limited:"):
                try:
                    retry_sec = max(1.0, float(outcome.split(":", 1)[1]))
                except Exception:
                    retry_sec = 10.0
                with self._lock:
                    entry = self._sessions.get((role, chat_id))
                    if entry is not None:
                        entry["next_pulse_mono"] = cur_mono + retry_sec + 1.0
                continue

            with self._lock:
                entry = self._sessions.get((role, chat_id))
                if entry is not None:
                    delay, next_burst = compute_next_typing_delay(int(entry.get("burst_remaining", 0)), self._rng)
                    entry["next_pulse_mono"] = cur_mono + delay
                    entry["burst_remaining"] = next_burst

        min_delta = self.sync_interval
        with self._lock:
            for entry in self._sessions.values():
                delta = float(entry["next_pulse_mono"]) - cur_mono
                if delta < min_delta:
                    min_delta = delta
                if self.fallback_delay_seconds > 0 and not entry.get("announced", False):
                    fb_delta = (float(entry.get("started_at") or 0.0) + self.fallback_delay_seconds) - cur_wall
                    if fb_delta < min_delta:
                        min_delta = fb_delta
        return max(0.05, min(self.sync_interval, min_delta))

    def _run_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                wait_s = self.step_once()
            except Exception as exc:
                if self.logger is not None:
                    self.logger.warning("TypingIndicatorManager loop error: %s", exc)
                wait_s = self.sync_interval
            if self.stop_event.is_set():
                break
            self._wake.wait(timeout=wait_s)
            self._wake.clear()


def process_updates_batch(
    updates: list[dict[str, Any]],
    *,
    token: str,
    data_dir: Path,
    offset_path: Path,
    users_mgr: DynamicUsersConfig,
    health: PollerHealthTracker,
    diagnostic: bool = False,
    logger: logging.Logger | None = None,
    bot_role: str = "assistant",
    bot_display_name: str = "",
    telegram_cfg: dict[str, Any] | None = None,
    single_bot: bool = True,
    typing_mgr: TypingIndicatorManager | None = None,
) -> tuple[int | None, int]:
    """Process a batch of Telegram updates, persisting events before committing offset.

    Returns `(latest_offset, written_events_count)`.
    """
    users_mgr.reload_if_changed()
    pending_dir = data_dir / "events_pending"
    pending_dir.mkdir(parents=True, exist_ok=True)
    norm_role = "manager" if str(bot_role or "").strip().lower() == "manager" else "assistant"

    latest_offset: int | None = None
    written = 0

    for upd in updates:
        if not isinstance(upd, dict):
            continue
        upd_id = upd.get("update_id")
        next_offset = (int(upd_id) + 1) if upd_id is not None else None
        msg = upd.get("message") or upd.get("edited_message")

        if not isinstance(msg, dict):
            if next_offset is not None:
                _commit_offset(offset_path, next_offset, health, bot_role=norm_role if not single_bot else None)
                latest_offset = next_offset
            continue

        chat_id = str(msg.get("chat", {}).get("id", ""))
        from_obj = msg.get("from", {}) if isinstance(msg.get("from"), dict) else {}
        user_id = str(from_obj.get("id", ""))
        text = msg.get("text") or msg.get("caption") or ""
        event_id = f"tg_{norm_role}_{upd_id}_{int(time.time() * 1000)}" if not single_bot else f"tg_{upd_id}_{int(time.time() * 1000)}"

        if diagnostic:
            diag_status = users_mgr.evaluate_diagnostic_status(user_id, chat_id)
            event_payload: dict[str, Any] = {
                "event_id": event_id,
                "event": "telegram_diagnostic",
                "bot_role": norm_role,
                "update_id": upd_id,
                "chat_id": chat_id,
                "user_id": user_id,
                "username": from_obj.get("username"),
                "first_name": from_obj.get("first_name"),
                "last_name": from_obj.get("last_name"),
                "text": text,
                "media": [],
                "auth_status": diag_status,
                "ts": time.time(),
            }
            if bot_display_name:
                event_payload["bot_display_name"] = bot_display_name
            event_path = pending_dir / f"{event_id}.json"
            atomic_write_json(event_path, event_payload)
            written += 1
            if next_offset is not None:
                _commit_offset(offset_path, next_offset, health, bot_role=norm_role if not single_bot else None)
                latest_offset = next_offset
            if logger is not None:
                logger.info("Queued diagnostic event_id=%s bot=%s update_id=%s status=%s", event_id, norm_role, upd_id, diag_status)
            continue

        should_accept, auth_payload = users_mgr.evaluate_message_auth(user_id, chat_id)
        if not should_accept:
            if next_offset is not None:
                _commit_offset(offset_path, next_offset, health, bot_role=norm_role if not single_bot else None)
                latest_offset = next_offset
            if logger is not None:
                logger.info("Ignored update_id=%s bot=%s chat_id=%s user_id=%s (unauthorized/banned/strict)", upd_id, norm_role, chat_id, user_id)
            continue

        # Hard ACL sul bot `manager` in dual_bot: utenti non autorizzati o con ruolo non manageriale non entrano mai in coda LLM
        if norm_role == "manager" and not single_bot and users_mgr.has_users_config:
            auth_status = auth_payload.get("status") if isinstance(auth_payload, dict) else None
            matched_user = auth_payload.get("user") if isinstance(auth_payload, dict) else None
            role_ok = (
                auth_status == "authorized"
                and (
                    (matched_user is not None and tum.is_user_allowed_for_bot(matched_user, "manager", telegram_cfg))
                    or (matched_user is None and users_mgr.effective_allow_all)
                )
            )
            if not role_ok:
                try:
                    tb.telegram_api_call(
                        token,
                        "sendMessage",
                        {"chat_id": chat_id, "text": "Accesso riservato all'amministrazione."},
                        timeout=5,
                    )
                except Exception:
                    pass
                if next_offset is not None:
                    _commit_offset(offset_path, next_offset, health, bot_role=norm_role)
                    latest_offset = next_offset
                if logger is not None:
                    logger.info(
                        "Blocked update_id=%s bot=manager chat_id=%s user_id=%s (unauthorized_role)",
                        upd_id,
                        chat_id,
                        user_id,
                    )
                continue

        media = extract_media_to_assets(token, msg, data_dir, event_id, logger=logger)
        event_payload = {
            "event_id": event_id,
            "event": "telegram_message",
            "bot_role": norm_role,
            "update_id": upd_id,
            "chat_id": chat_id,
            "user_id": user_id,
            "username": from_obj.get("username"),
            "text": text,
            "media": media,
            "ts": time.time(),
        }
        if bot_display_name:
            event_payload["bot_display_name"] = bot_display_name
        if auth_payload is not None:
            event_payload["auth"] = auth_payload

        event_path = pending_dir / f"{event_id}.json"
        atomic_write_json(event_path, event_payload)
        written += 1

        if auth_payload is None or auth_payload.get("status") != "unknown_unverified":
            if typing_mgr is not None:
                if tb.is_short_ack_message(text, media):
                    _send_typing_action(token, chat_id)
                else:
                    typing_mgr.activate(norm_role, chat_id)
            else:
                _send_typing_action(token, chat_id)

        # Commit offset atomically ONLY AFTER event JSON is persisted on disk
        if next_offset is not None:
            _commit_offset(offset_path, next_offset, health, bot_role=norm_role if not single_bot else None)
            latest_offset = next_offset

        if logger is not None:
            logger.info(
                "Queued event_id=%s bot=%s update_id=%s chat_id=%s media_count=%d",
                event_id,
                norm_role,
                upd_id,
                chat_id,
                len(media),
            )

    return latest_offset, written


def _parse_http_error_body(exc: urllib.error.HTTPError) -> tuple[str, dict[str, Any] | None]:
    raw_body = ""
    try:
        raw_bytes = exc.read()
        if raw_bytes:
            raw_body = raw_bytes.decode("utf-8", errors="replace")
    except Exception:
        raw_body = ""
    parsed: dict[str, Any] | None = None
    if raw_body:
        try:
            obj = json.loads(raw_body)
            if isinstance(obj, dict):
                parsed = obj
        except Exception:
            parsed = None
    return raw_body, parsed


def _is_timeout_exception(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (TimeoutError, socket.timeout)):
        return True
    return "timed out" in str(exc).lower()


_TRANSIENT_NET_MARKERS = (
    "temporary failure in name resolution",
    "name or service not known",
    "nodename nor servname",
    "getaddrinfo failed",
    "network is unreachable",
    "connection reset",
    "connection refused",
    "remote end closed",
    "timed out",
)
_TRANSIENT_NET_ERRNOS = frozenset({-3, -2, 101, 110, 111, 113})


def _is_transient_network_exception(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return False
    if isinstance(exc, (socket.gaierror, socket.timeout, TimeoutError, ConnectionError, urllib.error.URLError)):
        return True
    if isinstance(exc, OSError) and exc.errno in _TRANSIENT_NET_ERRNOS:
        return True
    msg_low = str(exc).lower()
    return any(m in msg_low for m in _TRANSIENT_NET_MARKERS)


def _interruptible_sleep(seconds: float, stop_event: threading.Event, health: PollerHealthTracker, health_interval: float) -> None:
    """Sleep for `seconds` while waking on `stop_event` and keeping health fresh."""
    deadline = time.monotonic() + max(seconds, 0.0)
    step = max(min(health_interval, 15.0), 1.0)
    while not stop_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        if stop_event.wait(timeout=min(remaining, step)):
            break
        health.flush()


def _poll_worker_loop(
    *,
    bot_cfg: dict[str, Any],
    data_dir: Path,
    users_mgr: DynamicUsersConfig,
    health: PollerHealthTracker,
    stop_event: threading.Event,
    poll_timeout: int,
    health_interval: float,
    asset_ttl_hours: float,
    diagnostic: bool,
    once: bool,
    logger: logging.Logger,
    manage_asset_cleanup: bool = True,
    typing_mgr: TypingIndicatorManager | None = None,
) -> None:
    token = str(bot_cfg["token"])
    bot_role = str(bot_cfg.get("bot_role") or "assistant")
    bot_display_name = str(bot_cfg.get("display_name") or "")
    single_bot = bool(bot_cfg.get("single_bot", True))
    tg_cfg = bot_cfg.get("telegram_cfg") if isinstance(bot_cfg.get("telegram_cfg"), dict) else {}

    offset_path = resolve_bot_offset_path(data_dir, bot_role=bot_role, single_bot=single_bot)
    offset_data = tb._read_json(offset_path, default={})
    offset: int | None = offset_data.get("offset") if isinstance(offset_data, dict) else None
    last_offset_mtime: float = -1.0
    try:
        if offset_path.is_file():
            last_offset_mtime = offset_path.stat().st_mtime
    except OSError:
        last_offset_mtime = -1.0
    health.set_offset(offset, bot_role=bot_role if not single_bot else None)

    last_asset_cleanup = time.monotonic()

    while not stop_event.is_set():
        if offset_path.is_file():
            try:
                cur_mtime = offset_path.stat().st_mtime
            except OSError:
                cur_mtime = -1.0
            if offset is None or (cur_mtime != last_offset_mtime and cur_mtime >= 0.0):
                last_offset_mtime = cur_mtime
                disk_data = tb._read_json(offset_path, default={})
                if isinstance(disk_data, dict):
                    disk_off = disk_data.get("offset")
                    if isinstance(disk_off, int) and disk_off > 0:
                        if offset is None or (
                            disk_data.get("seeded_by") == "telegram_shift_relay" and disk_off > offset
                        ):
                            offset = disk_off
                            health.set_offset(offset, bot_role=bot_role if not single_bot else None)
                            logger.info(
                                "[%s] Reloaded late-seeded offset=%d from %s",
                                bot_role,
                                offset,
                                offset_path.name,
                            )

        if manage_asset_cleanup:
            now_mono = time.monotonic()
            if (now_mono - last_asset_cleanup) >= ASSET_CLEANUP_INTERVAL_SECONDS:
                cleaned = cleanup_expired_assets(data_dir, ttl_hours=asset_ttl_hours)
                last_asset_cleanup = now_mono
                if cleaned:
                    logger.info("Cleaned %d expired asset directories (> %.1fh)", cleaned, asset_ttl_hours)

        try:
            params: dict[str, Any] = {
                "timeout": poll_timeout,
                "allowed_updates": ["message", "edited_message"],
            }
            if offset is not None:
                params["offset"] = offset

            resp = tb.telegram_api_call(token, "getUpdates", params, timeout=poll_timeout + 15)
            if not isinstance(resp, dict) or not resp.get("ok"):
                err_desc = str(resp.get("description") if isinstance(resp, dict) else "Invalid Telegram response")
                consecutive = health.record_error(
                    f"[{bot_role}] getUpdates not ok: {err_desc}",
                    bot_role=bot_role if not single_bot else None,
                )
                delay = BACKOFF_STEPS[min(consecutive - 1, len(BACKOFF_STEPS) - 1)]
                logger.warning("[%s] getUpdates returned ok=False (%s); backing off %.1fs", bot_role, err_desc, delay)
                if once:
                    break
                _interruptible_sleep(delay, stop_event, health, health_interval)
                continue

            updates = resp.get("result") or []
            if isinstance(updates, list) and updates:
                new_offset, written = process_updates_batch(
                    updates,
                    token=token,
                    data_dir=data_dir,
                    offset_path=offset_path,
                    users_mgr=users_mgr,
                    health=health,
                    diagnostic=diagnostic,
                    logger=logger,
                    bot_role=bot_role,
                    bot_display_name=bot_display_name,
                    telegram_cfg=tg_cfg,
                    single_bot=single_bot,
                    typing_mgr=typing_mgr,
                )
                if new_offset is not None:
                    offset = new_offset
                    try:
                        if offset_path.is_file():
                            last_offset_mtime = offset_path.stat().st_mtime
                    except OSError:
                        pass
                if single_bot:
                    rec = health.record_poll_ok(updates_count=written, offset=offset)
                else:
                    rec = health.record_poll_ok(updates_count=written, offset=offset, bot_role=bot_role)
            else:
                if single_bot:
                    rec = health.record_poll_ok(updates_count=0, offset=offset)
                else:
                    rec = health.record_poll_ok(updates_count=0, offset=offset, bot_role=bot_role)
            if isinstance(rec, dict):
                logger.info(
                    "[%s] Network/polling RECOVERED after %d consecutive error(s) (downtime=%.1fs, prev_error=%s)",
                    bot_role,
                    rec["error_count"],
                    rec["downtime_sec"],
                    rec["last_error"],
                )

        except urllib.error.HTTPError as exc:
            raw_body, parsed_body = _parse_http_error_body(exc)
            desc = (
                str(parsed_body.get("description"))
                if isinstance(parsed_body, dict) and parsed_body.get("description")
                else (exc.reason or raw_body or "HTTPError")
            )

            if exc.code == 409:
                health.record_error(
                    f"HTTP 409 Conflict ({bot_role}): {desc}",
                    is_409=True,
                    bot_role=bot_role if not single_bot else None,
                )
                c409 = health.get_conflict_409_count()
                delay = CONFLICT_409_BACKOFF_STEPS[min(c409 - 1, len(CONFLICT_409_BACKOFF_STEPS) - 1)]
                logger.error(
                    "[%s] HTTP 409 Conflict (#%d): %s — another poller may be active; backing off %.1fs",
                    bot_role,
                    c409,
                    mask_token_text(desc, token),
                    delay,
                )
                if once:
                    break
                _interruptible_sleep(delay, stop_event, health, health_interval)
                continue

            if exc.code == 429:
                retry_after = 10.0
                if isinstance(parsed_body, dict):
                    params_obj = parsed_body.get("parameters")
                    if isinstance(params_obj, dict) and params_obj.get("retry_after") is not None:
                        try:
                            retry_after = float(params_obj["retry_after"])
                        except (TypeError, ValueError):
                            retry_after = 10.0
                delay = max(retry_after, 1.0) + 1.0
                health.record_error(
                    f"HTTP 429 Too Many Requests (retry_after={retry_after}s): {desc}",
                    bot_role=bot_role if not single_bot else None,
                )
                logger.warning(
                    "[%s] HTTP 429 Too Many Requests: %s — waiting %.1fs",
                    bot_role,
                    mask_token_text(desc, token),
                    delay,
                )
                if once:
                    break
                _interruptible_sleep(delay, stop_event, health, health_interval)
                continue

            consecutive = health.record_error(
                f"HTTP {exc.code}: {desc}",
                bot_role=bot_role if not single_bot else None,
            )
            delay = BACKOFF_STEPS[min(consecutive - 1, len(BACKOFF_STEPS) - 1)]
            logger.warning(
                "[%s] HTTP %d error (consecutive=%d): %s — backing off %.1fs",
                bot_role,
                exc.code,
                consecutive,
                mask_token_text(desc, token),
                delay,
            )
            if once:
                break
            _interruptible_sleep(delay, stop_event, health, health_interval)

        except Exception as exc:
            if stop_event.is_set():
                break
            is_timeout = _is_timeout_exception(exc)
            is_network = _is_transient_network_exception(exc)
            err_text = f"{type(exc).__name__}: {exc}"
            consecutive = health.record_error(
                err_text,
                is_timeout=is_timeout,
                is_network=is_network,
                bot_role=bot_role if not single_bot else None,
            )
            steps = TRANSIENT_NET_BACKOFF_STEPS if (is_network or is_timeout) else BACKOFF_STEPS
            delay = steps[min(consecutive - 1, len(steps) - 1)]
            logger.warning(
                "[%s] Poll error (consecutive=%d, timeout=%s, network=%s): %s — backing off %.1fs",
                bot_role,
                consecutive,
                is_timeout,
                is_network,
                mask_token_text(err_text, token),
                delay,
            )
            if once:
                break
            _interruptible_sleep(delay, stop_event, health, health_interval)

        if once:
            break


def run_poller(args: argparse.Namespace) -> int:
    """Main poller daemon execution (supports single_bot and dual_bot in 1 process)."""
    state_dir = get_state_dir(args.state_dir)
    data_dir = get_data_dir(state_dir, args.data_dir)
    users_file_path = tb.resolve_users_file_path(args.users_file)
    u_root = tum.resolve_user_root(users_file_path) if users_file_path is not None else None
    bot_profile = str(getattr(args, "bot_profile", "all") or "all").strip().lower()

    if resolve_bot_token is not tb.resolve_bot_token:
        overridden_tok = resolve_bot_token()
        bot_configs = (
            [
                {
                    "bot_role": "assistant",
                    "bot_roles": ["assistant", "manager"],
                    "token": overridden_tok,
                    "display_name": "BackOffice Assistente",
                    "single_bot": True,
                    "telegram_cfg": tb.load_telegram_profile_config(user_root=u_root),
                }
            ]
            if overridden_tok
            else []
        )
    else:
        bot_configs = tb.resolve_active_bot_configs(user_root=u_root, bot_profile=bot_profile)

    all_tokens = [str(cfg["token"]) for cfg in bot_configs if cfg.get("token")]
    logger = setup_poller_logger(state_dir, token=all_tokens)

    lock = SingleInstanceLock(
        state_dir,
        force_unlock=args.force_unlock,
        lock_filename="poller.lock",
        mutex_prefix="AntigravityTelegramPoller",
    )
    try:
        lock.acquire()
    except RuntimeError as exc:
        msg = f"Another telegram_poller instance is already running: {exc}"
        logger.error(msg)
        print(json.dumps({"ok": False, "error": msg, "code": 2}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 2

    if not bot_configs:
        msg = "TELEGRAM_BOT_TOKEN not found"
        logger.error(msg)
        lock.release()
        print(json.dumps({"ok": False, "error": msg, "code": 1}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 1

    # Optional initial git pull for user repo
    if users_file_path is not None and users_file_path.is_file() and not args.no_git_pull:
        try:
            u_root_pull = tum.resolve_user_root(users_file_path)
            git_res = user_repo_git.ensure_git_pull_once(
                user_root=u_root_pull,
                state_dir=state_dir,
                force=bool(args.force_git_pull),
            )
            logger.info("Initial user repo git pull: %s", git_res)
        except Exception as exc:
            logger.warning("Initial git pull failed: %s", exc)

    allow_all = tb._is_allow_all_enabled(args.allow_all)
    allowed_senders = tb.resolve_allowed_senders(
        args.allowed_senders,
        warn_empty=(users_file_path is None or not users_file_path.is_file()) and not args.diagnostic,
        allow_all=allow_all,
    )
    users_mgr = DynamicUsersConfig(
        users_file_path=users_file_path,
        allowed_senders=allowed_senders,
        allow_all=allow_all,
        strict_cli=bool(args.strict),
        logger=logger,
    )

    first_cfg = bot_configs[0]
    first_offset_path = resolve_bot_offset_path(
        data_dir,
        bot_role=str(first_cfg.get("bot_role") or "assistant"),
        single_bot=bool(first_cfg.get("single_bot", True)),
    )
    first_offset_data = tb._read_json(first_offset_path, default={})
    initial_offset: int | None = first_offset_data.get("offset") if isinstance(first_offset_data, dict) else None

    health = PollerHealthTracker(state_dir, initial_offset=initial_offset, token=all_tokens)
    stop_event = threading.Event()
    shutdown_signal: dict[str, int | None] = {"signum": None}

    def _handle_signal(signum: int, _frame: Any) -> None:
        shutdown_signal["signum"] = signum
        stop_event.set()
        raise _PollerShutdown(f"signal {signum}")

    prev_handlers: dict[int, Any] = {}
    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_signal)
            except Exception:
                pass

    poll_timeout = max(int(args.poll_timeout), 1)
    health_interval = max(float(args.health_interval), 5.0)
    asset_ttl_hours = float(args.asset_ttl_hours)

    def _heartbeat_loop() -> None:
        while not stop_event.wait(timeout=health_interval):
            health.flush()

    hb_thread = threading.Thread(target=_heartbeat_loop, name="poller-heartbeat", daemon=True)
    hb_thread.start()

    tokens_by_role = {
        str(cfg.get("bot_role") or "assistant"): str(cfg["token"])
        for cfg in bot_configs
        if cfg.get("token")
    }
    typing_mgr: TypingIndicatorManager | None = None
    if not args.once:
        typing_mgr = TypingIndicatorManager(
            data_dir=data_dir,
            tokens_by_role=tokens_by_role,
            stop_event=stop_event,
            logger=logger,
            fallback_delay_seconds=getattr(
                args, "typing_fallback_seconds", DEFAULT_TYPING_FALLBACK_DELAY_SECONDS
            ),
        )
        typing_mgr.start()

    initial_cleaned = cleanup_expired_assets(data_dir, ttl_hours=asset_ttl_hours)
    roles_desc = [str(cfg.get("bot_role")) for cfg in bot_configs]
    logger.info(
        "telegram_poller started (pid=%d, bots=%s, poll_timeout=%ds, health_interval=%.1fs, asset_ttl=%.1fh, initial_assets_cleaned=%d, offset=%s)",
        os.getpid(),
        roles_desc,
        poll_timeout,
        health_interval,
        asset_ttl_hours,
        initial_cleaned,
        initial_offset,
    )

    try:
        if len(bot_configs) == 1:
            _poll_worker_loop(
                bot_cfg=bot_configs[0],
                data_dir=data_dir,
                users_mgr=users_mgr,
                health=health,
                stop_event=stop_event,
                poll_timeout=poll_timeout,
                health_interval=health_interval,
                asset_ttl_hours=asset_ttl_hours,
                diagnostic=bool(args.diagnostic),
                once=bool(args.once),
                logger=logger,
                manage_asset_cleanup=True,
                typing_mgr=typing_mgr,
            )
        else:
            worker_threads: list[threading.Thread] = []
            for idx, bcfg in enumerate(bot_configs):
                t = threading.Thread(
                    target=_poll_worker_loop,
                    kwargs={
                        "bot_cfg": bcfg,
                        "data_dir": data_dir,
                        "users_mgr": users_mgr,
                        "health": health,
                        "stop_event": stop_event,
                        "poll_timeout": poll_timeout,
                        "health_interval": health_interval,
                        "asset_ttl_hours": asset_ttl_hours,
                        "diagnostic": bool(args.diagnostic),
                        "once": bool(args.once),
                        "logger": logger,
                        "manage_asset_cleanup": (idx == 0),
                        "typing_mgr": typing_mgr,
                    },
                    name=f"poller-worker-{bcfg.get('bot_role')}",
                    daemon=True,
                )
                t.start()
                worker_threads.append(t)

            while any(t.is_alive() for t in worker_threads):
                for t in worker_threads:
                    t.join(timeout=0.5)
                if stop_event.is_set():
                    break
    except (_PollerShutdown, KeyboardInterrupt) as exc:
        sig_num = shutdown_signal.get("signum")
        if sig_num is not None:
            logger.info("Received signal %s, shutting down cleanly...", sig_num)
        else:
            logger.info("Shutdown requested (%s), shutting down cleanly...", type(exc).__name__)
    finally:
        stop_event.set()
        if typing_mgr is not None:
            try:
                typing_mgr.stop(join_timeout=0.5)
            except Exception:
                pass
        try:
            hb_thread.join(timeout=0.5)
        except Exception:
            pass
        try:
            health.mark_stopped()
        except Exception:
            pass
        try:
            lock.release()
        except Exception:
            pass
        for sig, prev in prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except Exception:
                pass
        try:
            logger.info("telegram_poller stopped cleanly.")
        except Exception:
            pass

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Standalone Telegram Long-Polling Daemon (IsDaemon: true). "
            "Polls Telegram getUpdates and writes atomic events to <data_dir>/events_pending/."
        )
    )
    parser.add_argument("--state-dir", default=None, help="Override state directory (default: ~/.gemini/telegram_bridge)")
    parser.add_argument("--data-dir", default=None, help="Override data directory (default: <state-dir>/data)")
    parser.add_argument("--poll-timeout", type=int, default=DEFAULT_POLLER_POLL_TIMEOUT, help="Telegram getUpdates long-poll timeout in seconds (default: 30)")
    parser.add_argument("--health-interval", type=float, default=DEFAULT_HEALTH_INTERVAL, help="Heartbeat update interval in seconds for poller_health.json (default: 30)")
    parser.add_argument("--users-file", default=None, help="Explicit path to config/telegram_users.json")
    parser.add_argument("--allowed-senders", default=None, help="Comma-separated chat_id/user_id whitelist")
    parser.add_argument("--allow-all", action="store_true", help="Allow incoming messages even if allowed_senders is empty")
    parser.add_argument("--strict", action="store_true", help="Force strict_mode (drop unknown senders silently)")
    parser.add_argument("--diagnostic", action="store_true", help="Diagnostic/onboarding mode: emit telegram_diagnostic for all updates")
    parser.add_argument("--no-git-pull", action="store_true", help="Skip initial ensure_git_pull_once on user repo")
    parser.add_argument("--force-git-pull", action="store_true", help="Force git pull ignoring session cache")
    parser.add_argument("--force-unlock", action="store_true", help="Force-remove existing poller.lock")
    parser.add_argument("--asset-ttl-hours", type=float, default=DEFAULT_ASSET_TTL_HOURS, help="TTL in hours for cleaning expired assets/ directories (default: 24)")
    parser.add_argument("--typing-fallback-seconds", type=float, default=DEFAULT_TYPING_FALLBACK_DELAY_SECONDS, help=f"Delay before 0-token fallback progress message when no agent reply/keep-typing arrived; 0 disables (default: {int(DEFAULT_TYPING_FALLBACK_DELAY_SECONDS)})")
    parser.add_argument("--bot-profile", choices=["all", "assistant", "manager"], default="all", help="Active bot profile(s) to poll (default: all)")
    parser.add_argument("--once", action="store_true", help="Run a single poll iteration and exit cleanly (useful for testing/debugging)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run_poller(args)


if __name__ == "__main__":
    raise SystemExit(main())
