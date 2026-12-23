#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/antigravity_update_reminder.py
------------------------------------
Modulo pure-stdlib per il rilevamento affidabile degli aggiornamenti di
Antigravity App e la gestione del promemoria dual-front (notifica Watcher +
hook `PreInvocation` in chat).

Caratteristiche principali:
- Confronto locale `FileVersion` (`pending > installed`) via `ctypes`
  `version.dll` (`GetFileVersionInfoW`, < 1 ms, zero sottoprocessi).
- Fallback remoto opzionale solo lato Watcher (max 1 chiamata/24h su
  `releases.json`) se Antigravity risulta obsoleto da >= 20 giorni senza
  installer `pending` pronto.
- Cooldown minimo di 10 giorni dall'ultimo aggiornamento installato e dopo
  ogni ciclo completo di 3 promemoria in chat.
- Raffica da 3 promemoria in chat spaziati di 2 giorni di calendario locale
  (se il PC resta spento un giorno, il promemoria scatta al primo uso).
- Bypass urgente opzionale tramite `config/antigravity_compat.json`
  (`min_antigravity_version`).
- Esclusione automatica del PC Manutentore (`.no-auto-update` oppure
  `.git/HEAD` su `main`), con override env per collaudo/kill-switch.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import sys
import urllib.request
from ctypes import wintypes
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT_DEFAULT = SCRIPT_DIR.parent
if str(ENGINE_ROOT_DEFAULT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT_DEFAULT))

from tools import workspace_paths  # noqa: E402

SENTINEL_FILENAME = ".no-auto-update"
COMPAT_CONFIG_REL = Path("config") / "antigravity_compat.json"
RELEASES_JSON_URL = "https://antigravity.google/api/releases.json"
REMOTE_CHECK_INTERVAL_SECONDS = 86_400.0

DEFAULT_COMPAT_CONFIG: Dict[str, Any] = {
    "schema_version": "1.0",
    "min_antigravity_version": "",
    "urgent_reason": "",
    "cooldown_days": 10,
    "burst_max_reminders": 3,
    "burst_gap_days": 2,
    "remote_stale_fallback_days": 20,
}

DEFAULT_STATE: Dict[str, Any] = {
    "schema_version": "1.0",
    "last_seen_installed_version": "",
    "last_installed_at": "",
    "pending_version": "",
    "pending_first_seen_at": "",
    "remote_latest_hub_version": "",
    "last_remote_check_at": "",
    "cycle_index": 0,
    "burst_count": 0,
    "last_hook_shown_at": "",
    "last_hook_day": "",
    "last_notify_cycle": -1,
    "last_notify_event_id": None,
    "cooldown_until": "",
}


# ---------------------------------------------------------------------------
# Helper di tempo e versioni
# ---------------------------------------------------------------------------

def _utc_now(now_utc: Optional[datetime] = None) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def _today_local(local_today: Optional[date] = None, now_utc: Optional[datetime] = None) -> date:
    if local_today is not None:
        return local_today
    if now_utc is not None:
        return _utc_now(now_utc).astimezone().date()
    return datetime.now().astimezone().date()


def _to_iso_utc(dt: datetime) -> str:
    return _utc_now(dt).isoformat()


def parse_iso_utc(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def parse_version(raw: Any) -> Tuple[int, ...]:
    """Estrae le componenti numeriche della versione (es. '2.43.0.0' -> (2, 43, 0))."""
    if not isinstance(raw, str):
        raw = str(raw or "")
    text = raw.strip()
    if not text:
        return ()
    m = re.search(r"\d+(?:\.\d+)*", text)
    if not m:
        return ()
    parts = [int(p) for p in m.group(0).split(".")]
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def compare_versions(a: str, b: str) -> int:
    """Confronta due stringhe di versione: -1 se a < b, 0 se uguali, 1 se a > b."""
    pa = list(parse_version(a))
    pb = list(parse_version(b))
    if not pa and not pb:
        return 0
    if not pa:
        return -1
    if not pb:
        return 1
    max_len = max(len(pa), len(pb))
    pa.extend([0] * (max_len - len(pa)))
    pb.extend([0] * (max_len - len(pb)))
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


class _VSFixedFileInfo(ctypes.Structure):
    _fields_ = [
        ("dwSignature", wintypes.DWORD),
        ("dwStrucVersion", wintypes.DWORD),
        ("dwFileVersionMS", wintypes.DWORD),
        ("dwFileVersionLS", wintypes.DWORD),
        ("dwProductVersionMS", wintypes.DWORD),
        ("dwProductVersionLS", wintypes.DWORD),
        ("dwFileFlagsMask", wintypes.DWORD),
        ("dwFileFlags", wintypes.DWORD),
        ("dwFileOS", wintypes.DWORD),
        ("dwFileType", wintypes.DWORD),
        ("dwFileSubtype", wintypes.DWORD),
        ("dwFileDateMS", wintypes.DWORD),
        ("dwFileDateLS", wintypes.DWORD),
    ]


def get_exe_file_version(exe_path: Path) -> str:
    """Legge FileVersion su Windows tramite version.dll senza sottoprocessi."""
    if sys.platform != "win32":
        return ""
    if not exe_path or not exe_path.is_file():
        return ""
    try:
        version_dll = ctypes.windll.version
        GetFileVersionInfoSizeW = version_dll.GetFileVersionInfoSizeW
        GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        GetFileVersionInfoSizeW.restype = wintypes.DWORD

        GetFileVersionInfoW = version_dll.GetFileVersionInfoW
        GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        GetFileVersionInfoW.restype = wintypes.BOOL

        VerQueryValueW = version_dll.VerQueryValueW
        VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        VerQueryValueW.restype = wintypes.BOOL

        path_str = str(exe_path)
        dummy = wintypes.DWORD(0)
        size = GetFileVersionInfoSizeW(path_str, ctypes.byref(dummy))
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not GetFileVersionInfoW(path_str, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        if not ptr or length.value < ctypes.sizeof(_VSFixedFileInfo):
            return ""
        ffi = ctypes.cast(ptr, ctypes.POINTER(_VSFixedFileInfo)).contents
        if ffi.dwSignature != 0xFEEF04BD:
            return ""
        major = (ffi.dwFileVersionMS >> 16) & 0xFFFF
        minor = ffi.dwFileVersionMS & 0xFFFF
        build = (ffi.dwFileVersionLS >> 16) & 0xFFFF
        rev = ffi.dwFileVersionLS & 0xFFFF
        if rev:
            return f"{major}.{minor}.{build}.{rev}"
        return f"{major}.{minor}.{build}"
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Percorsi locali e configurazione compatibilità
# ---------------------------------------------------------------------------

def _get_local_appdata() -> Path:
    raw = os.environ.get("LOCALAPPDATA", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / "Local"


def get_installed_antigravity_exe() -> Path:
    override = os.environ.get("BACKOFFICE_ANTIGRAVITY_EXE", "").strip()
    if override:
        return Path(override)
    return _get_local_appdata() / "Programs" / "antigravity" / "Antigravity.exe"


def get_pending_antigravity_exe() -> Path:
    override = os.environ.get("BACKOFFICE_ANTIGRAVITY_PENDING_EXE", "").strip()
    if override:
        return Path(override)
    pending_dir = _get_local_appdata() / "antigravity-updater" / "pending"
    info_path = pending_dir / "update-info.json"
    filename = "Antigravity-x64.exe"
    if info_path.is_file():
        try:
            data = json.loads(info_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw_name = str(data.get("fileName") or "").strip()
                if raw_name:
                    safe_name = Path(raw_name).name
                    if safe_name and safe_name not in (".", ".."):
                        filename = safe_name
        except Exception:
            pass
    return pending_dir / filename


def load_compat_config(engine_root: Optional[Path] = None) -> Dict[str, Any]:
    eng = (engine_root or workspace_paths.get_engine_root()).resolve()
    cfg = dict(DEFAULT_COMPAT_CONFIG)
    cfg_path = eng / COMPAT_CONFIG_REL
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in DEFAULT_COMPAT_CONFIG:
                    if key in raw and raw[key] is not None:
                        cfg[key] = raw[key]
        except Exception:
            pass
    cfg["min_antigravity_version"] = str(cfg.get("min_antigravity_version") or "").strip()
    cfg["urgent_reason"] = str(cfg.get("urgent_reason") or "").strip()
    cfg["cooldown_days"] = max(1, int(cfg.get("cooldown_days") or 10))
    cfg["burst_max_reminders"] = max(1, int(cfg.get("burst_max_reminders") or 3))
    cfg["burst_gap_days"] = max(1, int(cfg.get("burst_gap_days") or 2))
    cfg["remote_stale_fallback_days"] = max(1, int(cfg.get("remote_stale_fallback_days") or 20))
    return cfg


# ---------------------------------------------------------------------------
# Rilevamento PC Manutentore (zero sottoprocessi)
# ---------------------------------------------------------------------------

def _read_git_head_line(engine_root: Path) -> str:
    git_entry = engine_root / ".git"
    try:
        if git_entry.is_dir():
            head_file = git_entry / "HEAD"
        elif git_entry.is_file():
            content = git_entry.read_text(encoding="utf-8", errors="replace").strip()
            if not content.lower().startswith("gitdir:"):
                return ""
            git_dir_raw = content.split(":", 1)[1].strip()
            git_dir = Path(git_dir_raw)
            if not git_dir.is_absolute():
                git_dir = (engine_root / git_dir).resolve()
            head_file = git_dir / "HEAD"
        else:
            return ""
        if not head_file.is_file():
            return ""
        return head_file.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""


def is_maintainer_machine(engine_root: Path) -> bool:
    if (engine_root / SENTINEL_FILENAME).exists():
        return True
    head = _read_git_head_line(engine_root)
    if head.lower().startswith("ref:") and head.rstrip().endswith("/main"):
        return True
    return False


def is_reminder_enabled(engine_root: Path) -> Tuple[bool, str]:
    if os.environ.get("BACKOFFICE_UPDATE_REMINDER_DISABLE", "").strip() == "1":
        return False, "disabled_by_env"
    if os.environ.get("BACKOFFICE_UPDATE_REMINDER_FORCE", "").strip() == "1":
        return True, "forced_by_env"
    if is_maintainer_machine(engine_root):
        return False, "maintainer_machine"
    return True, "enabled"


# ---------------------------------------------------------------------------
# Ispezione locale e fallback remoto
# ---------------------------------------------------------------------------

def inspect_local_binaries() -> Dict[str, Any]:
    installed_exe = get_installed_antigravity_exe()
    pending_exe = get_pending_antigravity_exe()
    installed_ver = get_exe_file_version(installed_exe)
    installed_mtime_iso = ""
    if installed_exe.is_file():
        try:
            ts = installed_exe.stat().st_mtime
            installed_mtime_iso = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except OSError:
            pass
    pending_ver = get_exe_file_version(pending_exe)
    has_ready = bool(installed_ver and pending_ver and compare_versions(pending_ver, installed_ver) > 0)
    return {
        "installed_exe": str(installed_exe),
        "installed_version": installed_ver,
        "installed_mtime_iso": installed_mtime_iso,
        "pending_exe": str(pending_exe),
        "pending_version": pending_ver,
        "has_ready_update": has_ready,
    }


def _extract_hub_version_from_releases(data: Any) -> str:
    if isinstance(data, dict):
        for container_key in ("releases", "products"):
            container = data.get(container_key)
            if isinstance(container, dict):
                hub = container.get("hub")
                if isinstance(hub, dict):
                    ver = str(hub.get("version") or "").strip()
                    if ver:
                        return ver
                elif isinstance(hub, str) and hub.strip():
                    return hub.strip()
            elif isinstance(container, list):
                for item in container:
                    if isinstance(item, dict) and str(item.get("product") or "").strip().lower() == "hub":
                        ver = str(item.get("version") or "").strip()
                        if ver:
                            return ver
        hub_top = data.get("hub")
        if isinstance(hub_top, dict):
            ver = str(hub_top.get("version") or "").strip()
            if ver:
                return ver
        elif isinstance(hub_top, str) and hub_top.strip():
            return hub_top.strip()
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and str(item.get("product") or "").strip().lower() == "hub":
                ver = str(item.get("version") or "").strip()
                if ver:
                    return ver
    return ""


def fetch_latest_hub_release(timeout: float = 5.0) -> Optional[Dict[str, str]]:
    try:
        req = urllib.request.Request(
            RELEASES_JSON_URL,
            headers={"Accept": "application/json", "User-Agent": "BackOfficeWatcher/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}
        ver = _extract_hub_version_from_releases(data)
        if not ver:
            return None
        return {"product": "hub", "version": ver}
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Persistenza atomica stato
# ---------------------------------------------------------------------------

def load_state(state_path: Path) -> Dict[str, Any]:
    state = dict(DEFAULT_STATE)
    if not state_path.is_file():
        return state
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            state.update(raw)
    except Exception:
        pass
    return state


def save_state(state_path: Path, state: Dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(f"{state_path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, state_path)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def mark_watcher_notified(state_path: Path, cycle_index: int, event_id: Optional[int]) -> None:
    state = load_state(state_path)
    state["last_notify_cycle"] = int(cycle_index)
    state["last_notify_event_id"] = int(event_id) if event_id is not None else None
    save_state(state_path, state)


# ---------------------------------------------------------------------------
# Macchina a stati e testi Zero-Tech
# ---------------------------------------------------------------------------

def _sync_state_with_snapshot(
    state: Dict[str, Any],
    snapshot: Dict[str, Any],
    compat: Dict[str, Any],
    now_utc: datetime,
    *,
    allow_remote_fallback: bool = True,
) -> Dict[str, Any]:
    now_iso = _to_iso_utc(now_utc)
    cooldown_days = int(compat["cooldown_days"])
    burst_max = int(compat["burst_max_reminders"])
    stale_days = int(compat["remote_stale_fallback_days"])
    min_ver = str(compat.get("min_antigravity_version") or "").strip()

    installed_ver = str(snapshot.get("installed_version") or "").strip()
    pending_ver = str(snapshot.get("pending_version") or "").strip()
    has_ready = bool(snapshot.get("has_ready_update"))
    if not has_ready and installed_ver and pending_ver:
        has_ready = compare_versions(pending_ver, installed_ver) > 0

    if not installed_ver:
        return {
            "actionable": False,
            "due": False,
            "upgraded": False,
            "reason": "antigravity_not_found",
            "dirty": False,
            "reset_notification_event_id": None,
        }

    dirty = False
    last_seen = str(state.get("last_seen_installed_version") or "").strip()
    if not last_seen:
        state["last_seen_installed_version"] = installed_ver
        state["last_installed_at"] = str(snapshot.get("installed_mtime_iso") or "").strip() or now_iso
        dirty = True
        last_seen = installed_ver
    elif compare_versions(installed_ver, last_seen) > 0:
        prev_ev_id = state.get("last_notify_event_id")
        state["last_seen_installed_version"] = installed_ver
        state["last_installed_at"] = now_iso
        state["pending_version"] = ""
        state["pending_first_seen_at"] = ""
        state["burst_count"] = 0
        state["last_hook_shown_at"] = ""
        state["last_hook_day"] = ""
        state["last_notify_event_id"] = None
        state["cooldown_until"] = _to_iso_utc(now_utc + timedelta(days=cooldown_days))
        state["cycle_index"] = int(state.get("cycle_index") or 0) + 1
        return {
            "actionable": False,
            "due": False,
            "upgraded": True,
            "reason": "upgraded",
            "dirty": True,
            "reset_notification_event_id": prev_ev_id,
        }

    last_installed_dt = parse_iso_utc(state.get("last_installed_at"))
    if last_installed_dt is None:
        last_installed_dt = parse_iso_utc(snapshot.get("installed_mtime_iso")) or now_utc
        state["last_installed_at"] = _to_iso_utc(last_installed_dt)
        dirty = True

    urgent_bypass = bool(min_ver and compare_versions(installed_ver, min_ver) < 0)

    remote_latest = str(state.get("remote_latest_hub_version") or "").strip()
    remote_newer = bool(remote_latest and compare_versions(remote_latest, installed_ver) > 0)
    installed_age_days = (now_utc - last_installed_dt).total_seconds() / 86_400.0
    stale_remote_fallback = bool(
        allow_remote_fallback
        and not has_ready
        and remote_newer
        and installed_age_days >= stale_days
    )

    actionable = has_ready or urgent_bypass or stale_remote_fallback
    if not actionable:
        if state.get("pending_version") or state.get("pending_first_seen_at"):
            state["pending_version"] = ""
            state["pending_first_seen_at"] = ""
            dirty = True
        return {
            "actionable": False,
            "due": False,
            "upgraded": False,
            "reason": "up_to_date",
            "dirty": dirty,
            "reset_notification_event_id": None,
        }

    if has_ready:
        target_version = pending_ver
        cta_mode = "button"
    elif urgent_bypass and remote_newer:
        target_version = remote_latest
        cta_mode = "restart"
    elif urgent_bypass:
        target_version = min_ver
        cta_mode = "restart"
    else:
        target_version = remote_latest
        cta_mode = "restart"

    if str(state.get("pending_version") or "") != target_version:
        state["pending_version"] = target_version
        state["pending_first_seen_at"] = now_iso
        dirty = True
    elif not state.get("pending_first_seen_at"):
        state["pending_first_seen_at"] = now_iso
        dirty = True

    base_wait_dt = last_installed_dt + timedelta(days=cooldown_days)
    cooldown_dt = parse_iso_utc(state.get("cooldown_until"))
    if urgent_bypass:
        gate_dt = cooldown_dt
    else:
        candidates: List[datetime] = [base_wait_dt]
        if cooldown_dt is not None:
            candidates.append(cooldown_dt)
        gate_dt = max(candidates)

    if gate_dt is not None and now_utc < gate_dt:
        return {
            "actionable": True,
            "due": False,
            "upgraded": False,
            "reason": "waiting_cooldown",
            "gate_until": _to_iso_utc(gate_dt),
            "target_version": target_version,
            "cta_mode": cta_mode,
            "urgent_bypass": urgent_bypass,
            "dirty": dirty,
            "reset_notification_event_id": None,
        }

    burst_count = int(state.get("burst_count") or 0)
    cycle_index = int(state.get("cycle_index") or 0)
    if burst_count >= burst_max:
        cycle_index += 1
        burst_count = 0
        state["cycle_index"] = cycle_index
        state["burst_count"] = 0
        state["last_hook_shown_at"] = ""
        state["last_hook_day"] = ""
        state["cooldown_until"] = ""
        dirty = True

    return {
        "actionable": True,
        "due": True,
        "upgraded": False,
        "reason": "due",
        "target_version": target_version,
        "cta_mode": cta_mode,
        "urgent_bypass": urgent_bypass,
        "cycle_index": cycle_index,
        "burst_count": burst_count,
        "dirty": dirty,
        "reset_notification_event_id": None,
    }


def build_notification_copy(cta_mode: str, urgent_bypass: bool = False, urgent_reason: str = "") -> Dict[str, str]:
    title = (
        "Aggiornamento importante di Antigravity disponibile"
        if urgent_bypass
        else "Aggiornamento di Antigravity disponibile"
    )
    motivation = (
        "mantenere tutti gli strumenti Back-Office perfettamente allineati e garantire le ultime protezioni di sicurezza"
    )
    if urgent_reason:
        motivation_line = f"È necessario aggiornare per {motivation} ({urgent_reason})."
    else:
        motivation_line = f"Ti consigliamo di aggiornare per {motivation}."

    if cta_mode == "button":
        body = (
            "Clicca il pulsante di aggiornamento in alto a destra nella finestra: "
            "Antigravity si chiuderà, si aggiornerà e si riaprirà da solo in pochi secondi."
        )
        detail = (
            f"{motivation_line}\n\n"
            "Per completare l'operazione basta cliccare il pulsante di aggiornamento "
            "in alto a destra nella barra superiore della finestra. "
            "Antigravity si chiuderà, installerà l'aggiornamento e si riaprirà automaticamente in pochi secondi."
        )
    else:
        body = (
            "Quando hai un momento, chiudi e riapri Antigravity per applicare "
            "gli ultimi aggiornamenti di allineamento e sicurezza."
        )
        detail = (
            f"{motivation_line}\n\n"
            "Quando ti è comodo, chiudi e riapri Antigravity: se è disponibile un aggiornamento "
            "pronto, troverai anche il pulsante dedicato in alto a destra nella barra superiore."
        )
    return {"title": title, "body": body, "detail": detail}


def build_hook_system_message(
    step: int,
    max_steps: int,
    cta_mode: str,
    urgent_bypass: bool = False,
    urgent_reason: str = "",
) -> str:
    if cta_mode == "button":
        action_hint = (
            "cliccare il pulsante di aggiornamento in alto a destra nella barra superiore della finestra "
            "(Antigravity si chiuderà, si aggiornerà e si riaprirà da solo in pochi secondi)"
        )
    else:
        action_hint = (
            "chiudere e riaprire Antigravity appena ha un momento per verificare e completare l'aggiornamento"
        )

    if step <= 1:
        step_note = (
            f"PRIMO PROMEMORIA ({step}/{max_steps}): avvisa in modo cordiale e chiaro che è disponibile un "
            f"aggiornamento di Antigravity e invita l'utente a {action_hint}."
        )
    elif step < max_steps:
        step_note = (
            f"PROMEMORIA ({step}/{max_steps}): ricorda brevemente (es. 'Ti ricordo che c'è un aggiornamento "
            f"da installare...') di {action_hint}."
        )
    else:
        step_note = (
            f"ULTIMO PROMEMORIA DEL CICLO ({step}/{max_steps}): fai un ultimo breve cenno invitando a "
            f"{action_hint}, rassicurando che poi non verrà più disturbato per i prossimi giorni."
        )

    urgent_note = (
        f"NOTA PRIORITÀ: questo aggiornamento è richiesto per la compatibilità attuale"
        f"{f' ({urgent_reason})' if urgent_reason else ''}, mantenendo un tono calmo e rassicurante.\n"
        if urgent_bypass
        else ""
    )

    return (
        "[BACKOFFICE_ANTIGRAVITY_UPDATE]\n"
        f"{step_note}\n"
        f"{urgent_note}"
        "MOTIVAZIONE: spiegare in breve che serve per mantenere gli strumenti Back-Office allineati e per la sicurezza.\n"
        "STILE E POSIZIONE: rispondi prima in modo completo alla richiesta attuale dell'utente; solo in coda "
        "aggiungi una breve nota naturale di 2-3 righe.\n"
        "ZERO-TECH OBBLIGATORIO: usa un italiano semplice da ufficio. VIETATO nominare parole tecniche come "
        "harness, engine, hook, JSON, script, updater, release o numeri di versione.\n"
        "REGOLA ANTI-MOLESTIA: mostra questo avviso UNA SOLA VOLTA in questa risposta. Se l'utente lo ignora "
        "o preferisce aggiornare dopo, prosegui normalmente senza ripeterlo."
    )


# ---------------------------------------------------------------------------
# API pubbliche: Watcher e Hook PreInvocation
# ---------------------------------------------------------------------------

def evaluate_for_watcher(
    engine_root: Optional[Path] = None,
    user_root: Optional[Path] = None,
    *,
    now_utc: Optional[datetime] = None,
    local_today: Optional[date] = None,
    snapshot_override: Optional[Dict[str, Any]] = None,
    remote_fetcher: Optional[Callable[[], Optional[Dict[str, str]]]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    _ = local_today
    eng = (engine_root or workspace_paths.get_engine_root()).resolve()
    usr = (user_root or workspace_paths.get_user_root(engine_root=eng)).resolve()
    enabled, enabled_reason = is_reminder_enabled(eng)
    state_path = workspace_paths.get_antigravity_update_state_path(user_root=usr, engine_root=eng)
    if not enabled:
        return {
            "ok": True,
            "enabled": False,
            "reason": enabled_reason,
            "should_notify": False,
            "reset_notification_event_id": None,
            "state_path": str(state_path),
        }

    compat = load_compat_config(eng)
    now_dt = _utc_now(now_utc)
    state = load_state(state_path)
    snapshot = dict(snapshot_override) if snapshot_override is not None else inspect_local_binaries()

    dirty_remote = False
    if not snapshot.get("has_ready_update"):
        last_remote_dt = parse_iso_utc(state.get("last_remote_check_at"))
        should_check_remote = (
            last_remote_dt is None
            or (now_dt - last_remote_dt).total_seconds() >= REMOTE_CHECK_INTERVAL_SECONDS
        )
        if should_check_remote:
            fetcher = remote_fetcher if remote_fetcher is not None else fetch_latest_hub_release
            rel = fetcher()
            state["last_remote_check_at"] = _to_iso_utc(now_dt)
            dirty_remote = True
            if isinstance(rel, dict) and rel.get("version"):
                state["remote_latest_hub_version"] = str(rel["version"]).strip()

    sync = _sync_state_with_snapshot(state, snapshot, compat, now_dt, allow_remote_fallback=True)
    if (sync.get("dirty") or dirty_remote) and not dry_run:
        save_state(state_path, state)

    if not sync.get("due"):
        return {
            "ok": True,
            "enabled": True,
            "reason": sync.get("reason"),
            "upgraded": bool(sync.get("upgraded")),
            "should_notify": False,
            "reset_notification_event_id": sync.get("reset_notification_event_id"),
            "gate_until": sync.get("gate_until", ""),
            "state_path": str(state_path),
            "snapshot": snapshot,
        }

    cycle_index = int(sync["cycle_index"])
    last_notify_cycle = int(state.get("last_notify_cycle", -1))
    should_notify = last_notify_cycle < cycle_index
    copy = build_notification_copy(
        cta_mode=str(sync["cta_mode"]),
        urgent_bypass=bool(sync.get("urgent_bypass")),
        urgent_reason=str(compat.get("urgent_reason") or ""),
    )
    target_ver = str(sync.get("target_version") or "latest")
    return {
        "ok": True,
        "enabled": True,
        "reason": "due",
        "upgraded": False,
        "should_notify": should_notify,
        "reset_notification_event_id": None,
        "external_id": f"ag_update:{target_ver}:c{cycle_index}",
        "cycle_index": cycle_index,
        "target_version": target_ver,
        "cta_mode": str(sync["cta_mode"]),
        "urgent_bypass": bool(sync.get("urgent_bypass")),
        "notification_title": copy["title"],
        "notification_body": copy["body"],
        "notification_detail": copy["detail"],
        "state_path": str(state_path),
        "snapshot": snapshot,
    }


def evaluate_for_hook(
    engine_root: Optional[Path] = None,
    user_root: Optional[Path] = None,
    *,
    now_utc: Optional[datetime] = None,
    local_today: Optional[date] = None,
    snapshot_override: Optional[Dict[str, Any]] = None,
    consume: bool = True,
) -> Dict[str, Any]:
    eng = (engine_root or workspace_paths.get_engine_root()).resolve()
    usr = (user_root or workspace_paths.get_user_root(engine_root=eng)).resolve()
    enabled, enabled_reason = is_reminder_enabled(eng)
    state_path = workspace_paths.get_antigravity_update_state_path(user_root=usr, engine_root=eng)
    if not enabled:
        return {
            "ok": True,
            "enabled": False,
            "reason": enabled_reason,
            "should_inject": False,
            "state_path": str(state_path),
        }

    compat = load_compat_config(eng)
    now_dt = _utc_now(now_utc)
    today = _today_local(local_today=local_today, now_utc=now_dt)
    state = load_state(state_path)
    snapshot = dict(snapshot_override) if snapshot_override is not None else inspect_local_binaries()

    sync = _sync_state_with_snapshot(state, snapshot, compat, now_dt, allow_remote_fallback=True)
    if not sync.get("due"):
        if sync.get("dirty") and consume:
            save_state(state_path, state)
        return {
            "ok": True,
            "enabled": True,
            "reason": sync.get("reason"),
            "should_inject": False,
            "gate_until": sync.get("gate_until", ""),
            "state_path": str(state_path),
        }

    burst_count = int(sync["burst_count"])
    burst_max = int(compat["burst_max_reminders"])
    gap_days = int(compat["burst_gap_days"])

    if burst_count > 0:
        last_day_raw = str(state.get("last_hook_day") or "").strip()
        days_since: Optional[int] = None
        if last_day_raw:
            try:
                days_since = (today - date.fromisoformat(last_day_raw)).days
            except ValueError:
                days_since = None
        if days_since is None:
            last_dt = parse_iso_utc(state.get("last_hook_shown_at"))
            if last_dt is not None:
                days_since = (now_dt - last_dt).days
        if days_since is not None and days_since < gap_days:
            if sync.get("dirty") and consume:
                save_state(state_path, state)
            return {
                "ok": True,
                "enabled": True,
                "reason": "waiting_burst_gap",
                "days_since_last_hook": days_since,
                "gap_days": gap_days,
                "should_inject": False,
                "state_path": str(state_path),
            }

    step = burst_count + 1
    msg = build_hook_system_message(
        step=step,
        max_steps=burst_max,
        cta_mode=str(sync["cta_mode"]),
        urgent_bypass=bool(sync.get("urgent_bypass")),
        urgent_reason=str(compat.get("urgent_reason") or ""),
    )

    if consume:
        state["burst_count"] = step
        state["last_hook_shown_at"] = _to_iso_utc(now_dt)
        state["last_hook_day"] = today.isoformat()
        if step >= burst_max:
            state["cooldown_until"] = _to_iso_utc(now_dt + timedelta(days=int(compat["cooldown_days"])))
        save_state(state_path, state)

    return {
        "ok": True,
        "enabled": True,
        "reason": "due",
        "should_inject": True,
        "step": step,
        "max_steps": burst_max,
        "cycle_index": int(sync["cycle_index"]),
        "cta_mode": str(sync["cta_mode"]),
        "urgent_bypass": bool(sync.get("urgent_bypass")),
        "system_message": msg,
        "state_path": str(state_path),
    }


# ---------------------------------------------------------------------------
# CLI diagnostica
# ---------------------------------------------------------------------------

def _cmd_status(as_json: bool) -> int:
    eng = workspace_paths.get_engine_root()
    usr = workspace_paths.get_user_root(engine_root=eng)
    enabled, enabled_reason = is_reminder_enabled(eng)
    state_path = workspace_paths.get_antigravity_update_state_path(user_root=usr, engine_root=eng)
    payload = {
        "ok": True,
        "engine_root": str(eng),
        "user_root": str(usr),
        "enabled": enabled,
        "enabled_reason": enabled_reason,
        "compat": load_compat_config(eng),
        "snapshot": inspect_local_binaries(),
        "state_path": str(state_path),
        "state": load_state(state_path),
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        snap = payload["snapshot"]
        print(
            f"enabled={enabled} ({enabled_reason}) | "
            f"installed={snap['installed_version'] or '?'} | "
            f"pending={snap['pending_version'] or '-'} | "
            f"has_ready_update={snap['has_ready_update']}"
        )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Antigravity Update Reminder utility")
    sub = parser.add_subparsers(dest="command")
    p_status = sub.add_parser("status", help="Mostra stato locale (sola lettura)")
    p_status.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args(argv)
    if args.command in (None, "status"):
        return _cmd_status(as_json=bool(getattr(args, "json", False)))
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
