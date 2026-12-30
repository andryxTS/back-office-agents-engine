#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
settings_bridge.py
------------------
Bridge Python deterministico (stdlib-only) per la MCP App
"Impostazioni Back-Office" (`ui://backoffice-suite/settings.html`).

Gestisce lettura/scrittura atomica di:
- Watcher / Centro Notifiche (`watcher_rules.json`, `watcher_custom_rules.json`, presence)
- Keep-Alive Windows & Telegram (`~/.gemini/keepalive_config.json`, `telegram_users.json`)
- Profilo Azienda & Cartelle lavoro (`profilo_azienda.json`, `local_machine.json`)
- Caselle Email/PEC & Vault Cifrato (`credentials_manager.py`, MAI valori in chiaro)

Regola ferrea: stdout SOLO JSON UTF-8; diagnostica solo su stderr.
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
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

    return home_default if home_default.is_dir() else cwd


ENGINE_ROOT = resolve_engine_root()
for _p in (
    str(ENGINE_ROOT),
    str(ENGINE_ROOT / "tools"),
    str(ENGINE_ROOT / "tools" / "watcher"),
    str(ENGINE_ROOT / "tools" / "keepalive_client"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import workspace_paths  # noqa: E402
from tools import communication_style as comm_style  # noqa: E402
from tools.watcher import rule_engine  # noqa: E402
from tools import telegram_users_manager as tum  # noqa: E402
from tools import credentials_manager as cm  # noqa: E402
from tools import send_policy_manager as spm  # noqa: E402
from tools import telegram_shift_relay as tsr  # noqa: E402
import agy_keepalive as ka  # noqa: E402


# ------------------------------------------------------------------------------
# Staffetta Cloud Automations Telegram (Opzione C) — Preset, Prompt & Stato Live
# ------------------------------------------------------------------------------
SHIFT_RELAY_DEFAULT_PRESET = "08_2015"
SHIFT_RELAY_PRESETS: Dict[str, Dict[str, Any]] = {
    "08_2015": {
        "label": "08:00 – 20:15 (4 turni, ~12h15m — consigliata)",
        "coverage_label": "08:00 – 20:15",
        "slot_hours": "8,12,16,20,20:15",
        "daily_end_time": "20:15",
        "automation_hours": ["08:00", "12:00", "16:00", "20:00"],
        "slots_display": ["08:00 – 11:58", "12:00 – 15:58", "16:00 – 19:58", "20:00 – 20:15"],
    },
    "08_20": {
        "label": "08:00 – 19:58 (3 turni, ~12h — margine extra)",
        "coverage_label": "08:00 – 19:58",
        "slot_hours": "8,12,16,20",
        "daily_end_time": "20:00",
        "automation_hours": ["08:00", "12:00", "16:00"],
        "slots_display": ["08:00 – 11:58", "12:00 – 15:58", "16:00 – 19:58"],
    },
    "09_2115": {
        "label": "09:00 – 21:15 (4 turni, ~12h15m — allineata al reset 09:00)",
        "coverage_label": "09:00 – 21:15",
        "slot_hours": "9,13,17,21,21:15",
        "daily_end_time": "21:15",
        "automation_hours": ["09:00", "13:00", "17:00", "21:00"],
        "slots_display": ["09:00 – 12:58", "13:00 – 16:58", "17:00 – 20:58", "21:00 – 21:15"],
    },
    "08_2h": {
        "label": "08:00 – 22:58 dinamico (7 turni da 2h + PC locale)",
        "coverage_label": "08:00 – 22:58 (dinamico)",
        "slot_hours": "8,10,12,14,16,18,20,23",
        "daily_end_time": "20:15",
        "automation_hours": ["08:00", "10:00", "12:00", "14:00", "16:00", "18:00", "20:00"],
        "slots_display": [
            "08:00 – 09:58",
            "10:00 – 11:58",
            "12:00 – 13:58",
            "14:00 – 15:58",
            "16:00 – 17:58",
            "18:00 – 19:58",
            "20:00 – 20:15/22:58 (dinamico)",
        ],
    },
}

_EMAIL_TOOL_MOD: Any = None


def _load_email_tool_module() -> Any:
    global _EMAIL_TOOL_MOD
    if _EMAIL_TOOL_MOD is not None:
        return _EMAIL_TOOL_MOD
    try:
        import email_tool as et  # noqa: E402
        _EMAIL_TOOL_MOD = et
        return et
    except Exception:
        return None


def _build_shift_relay_prompt(slot_hours: str) -> str:
    return tsr.build_shift_relay_prompt(slot_hours)


def _query_shift_relay_cf_live(timeout: int = 4) -> Dict[str, Any]:
    et = _load_email_tool_module()
    if et is None or not hasattr(et, "bridge_presence_status"):
        return {
            "primary": {"ok": False, "kv_configured": False, "active": False, "error": "email_tool_unavailable"},
            "handoff": {"ok": False, "kv_configured": False, "active": False},
        }
    try:
        primary = et.bridge_presence_status(owner="tg_shift_relay", timeout=timeout)
        if not isinstance(primary, dict):
            primary = {"ok": False, "kv_configured": False, "active": False}
    except Exception as exc:
        primary = {"ok": False, "kv_configured": False, "active": False, "error": str(exc)}
    try:
        handoff = et.bridge_presence_status(owner="tg_shift_handoff", timeout=timeout)
        if not isinstance(handoff, dict):
            handoff = {"ok": False, "kv_configured": False, "active": False}
    except Exception as exc:
        handoff = {"ok": False, "kv_configured": False, "active": False, "error": str(exc)}
    return {"primary": primary, "handoff": handoff}


# ------------------------------------------------------------------------------
# Utilità comuni
# ------------------------------------------------------------------------------
def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _resolve_user_root(payload: Dict[str, Any]) -> Path:
    raw = str(payload.get("user_root") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return workspace_paths.get_user_root()


def _get_rules_path(user_root: Path) -> Path:
    return user_root / "config" / "watcher_rules.json"


def _get_profilo_path(user_root: Path) -> Path:
    return user_root / "config" / "profilo_azienda.json"


def _get_local_machine_path(user_root: Path) -> Path:
    return user_root / "config" / "local_machine.json"


def _get_overlay_pos_path(user_root: Path) -> Path:
    return user_root / "config" / "overlay_pos.json"


_CU_CORNER_IDS = ("top-left", "top-right", "bottom-left", "bottom-right")
_CU_DEFAULT_CORNERS: Dict[str, bool] = {
    "top-left": False,
    "top-right": False,
    "bottom-left": True,
    "bottom-right": True,
}


def _read_overlay_pos_map(user_root: Path) -> Dict[str, Dict[str, Any]]:
    raw = _read_json(_get_overlay_pos_path(user_root), {})
    if not isinstance(raw, dict):
        raw = {}
    src = raw.get("corners") if isinstance(raw.get("corners"), dict) else raw
    result: Dict[str, Dict[str, Any]] = {}
    for cid in _CU_CORNER_IDS:
        entry = src.get(cid) if isinstance(src.get(cid), dict) else {}
        item: Dict[str, Any] = {
            "visible": bool(entry["visible"]) if "visible" in entry and entry["visible"] is not None else _CU_DEFAULT_CORNERS[cid],
        }
        if "x" in entry and entry["x"] is not None:
            try:
                item["x"] = int(entry["x"])
            except Exception:
                pass
        if "y" in entry and entry["y"] is not None:
            try:
                item["y"] = int(entry["y"])
            except Exception:
                pass
        result[cid] = item
    if not any(v.get("visible") for v in result.values()):
        result["bottom-right"]["visible"] = True
    return result


def _build_computer_use_summary(user_root: Path) -> Dict[str, Any]:
    cmap = _read_overlay_pos_map(user_root)
    corners_out: Dict[str, Dict[str, Any]] = {}
    visible_count = 0
    has_custom_positions = False
    for cid in _CU_CORNER_IDS:
        entry = cmap[cid]
        vis = bool(entry.get("visible"))
        if vis:
            visible_count += 1
        custom_pos = ("x" in entry and "y" in entry)
        if custom_pos:
            has_custom_positions = True
        corners_out[cid] = {
            "visible": vis,
            "has_custom_pos": custom_pos,
        }
    return {
        "corners": corners_out,
        "visible_count": visible_count,
        "has_custom_positions": has_custom_positions,
        "tray_mode": "active_only",
    }


def _get_keepalive_config_path(payload: Dict[str, Any]) -> Path:
    raw = str(payload.get("keepalive_config_path") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".gemini" / "keepalive_config.json").resolve()


def _get_keepalive_state_path(payload: Dict[str, Any]) -> Path:
    raw = str(payload.get("keepalive_state_path") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".gemini" / "keepalive_state.json").resolve()


def _resolve_watcher_ui_url(user_root: Path) -> Optional[str]:
    url_file = workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_ui.url"
    if not url_file.is_file():
        return None
    try:
        raw = url_file.read_text(encoding="utf-8").strip()
        if raw.startswith("http://127.0.0.1:") or raw.startswith("http://localhost:"):
            return raw.rstrip("/")
    except Exception:
        pass
    return None


def _http_json(
    url: str,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 2.0,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    data_bytes = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data_bytes is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return True, json.loads(raw), ""
            except Exception:
                return True, {"ok": True}, ""
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
            parsed = json.loads(err_body) if err_body.strip() else None
            if isinstance(parsed, dict):
                return False, parsed, str(parsed.get("error") or parsed.get("message") or f"HTTP {exc.code}")
        except Exception:
            pass
        return False, None, f"HTTP {exc.code}"
    except Exception as exc:
        return False, None, str(exc)


def _ensure_pywinpty_windows() -> Tuple[bool, str]:
    """Verifica o installa automaticamente `pywinpty` su Windows (necessario a agy_keepalive.py)."""
    if sys.platform != "win32":
        return True, "non_windows"
    if importlib.util.find_spec("winpty") is not None:
        return True, "already_installed"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "pywinpty"],
            capture_output=True,
            text=True,
            timeout=80,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            importlib.invalidate_caches()
            if importlib.util.find_spec("winpty") is not None:
                return True, "installed"
        err_tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()
        detail = err_tail[-1][:160] if err_tail else f"exit {proc.returncode}"
        return False, f"Installazione automatica 'pywinpty' non riuscita ({detail}). Esegui: python -m pip install pywinpty"
    except subprocess.TimeoutExpired:
        return False, "Timeout durante l'installazione automatica di 'pywinpty'."
    except Exception as exc:
        return False, f"Impossibile installare 'pywinpty': {exc}"


def _find_ahk_v2_exe() -> Optional[str]:
    if sys.platform != "win32":
        return None
    candidates = [
        Path(r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe"),
        Path(r"C:\Program Files\AutoHotkey\v2\AutoHotkey.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "AutoHotkey" / "v2" / "AutoHotkey64.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "AutoHotkey" / "v2" / "AutoHotkey.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    found = shutil.which("AutoHotkey64.exe") or shutil.which("AutoHotkey.exe")
    return found


def _get_startup_lnk_path() -> Path:
    return (
        Path(os.environ.get("APPDATA", ""))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / "AntigravityKeepAlive.lnk"
    )


def _check_keepalive_daemon_windows() -> Dict[str, Any]:
    """Verifica rapida (non bloccante) stato Keep-Alive su Windows (processo, Task Scheduler, Startup, prerequisiti)."""
    ahk_exe = _find_ahk_v2_exe()
    agy_available = bool(shutil.which("agy"))
    pywinpty_available = importlib.util.find_spec("winpty") is not None
    info: Dict[str, Any] = {
        "running": False,
        "pid": None,
        "installed_startup": False,
        "startup_method": "none",
        "ahk_available": bool(ahk_exe),
        "agy_available": agy_available,
        "pywinpty_available": pywinpty_available,
        "platform": sys.platform,
    }
    if sys.platform != "win32":
        return info

    try:
        if _get_startup_lnk_path().is_file():
            info["installed_startup"] = True
            info["startup_method"] = "startup_shortcut"
    except Exception:
        pass

    try:
        ps_cmd = (
            "$p = Get-CimInstance Win32_Process -Filter \"Name LIKE 'AutoHotkey%'\" -ErrorAction SilentlyContinue "
            "| Where-Object { $_.CommandLine -like '*antigravity_keepalive.ahk*' } | Select-Object -First 1; "
            "$t = Get-ScheduledTask -TaskName 'AntigravityKeepAlive' -ErrorAction SilentlyContinue; "
            "$taskState = if ($t -and $t.State -ne 'Disabled') { 'ACTIVE' } else { 'NONE' }; "
            "$procPid = if ($p) { $p.ProcessId } else { 0 }; "
            "Write-Output \"PID=$procPid;TASK=$taskState\""
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out:
            m_pid = re.search(r"PID=(\d+)", out)
            if m_pid and int(m_pid.group(1)) > 0:
                info["running"] = True
                info["pid"] = int(m_pid.group(1))
            if "TASK=ACTIVE" in out:
                info["installed_startup"] = True
                info["startup_method"] = "task_scheduler"
    except Exception:
        pass
    return info


def _stop_keepalive_ahk_windows() -> bool:
    """Termina SOLO il processo antigravity_keepalive.ahk (MAI altri script AHK)."""
    if sys.platform != "win32":
        return False
    ps_cmd = (
        "$procs = Get-CimInstance Win32_Process -Filter \"Name LIKE 'AutoHotkey%'\" -ErrorAction SilentlyContinue "
        "| Where-Object { $_.CommandLine -like '*antigravity_keepalive.ahk*' }; "
        "foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; "
        "Write-Output 'OK'"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return proc.returncode == 0
    except Exception:
        return False


def _install_keepalive_startup_windows(ahk_exe: str, ahk_script: Path) -> Tuple[bool, str]:
    """Crea shell:startup\\AntigravityKeepAlive.lnk (zero privilegi admin)."""
    lnk_path = _get_startup_lnk_path()
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps_script = (
        "$wsh = New-Object -ComObject WScript.Shell; "
        f"$s = $wsh.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
        f"$s.TargetPath = '{ahk_exe.replace(chr(39), chr(39)*2)}'; "
        f"$s.Arguments = '\"{str(ahk_script).replace(chr(39), chr(39)*2)}\"'; "
        f"$s.WorkingDirectory = '{str(ahk_script.parent).replace(chr(39), chr(39)*2)}'; "
        "$s.Description = 'Antigravity Back-Office Keep-Alive'; "
        "$s.Save()"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and lnk_path.is_file():
            return True, "startup_shortcut"
        return False, (proc.stderr or "Errore creazione collegamento avvio automatico.").strip()
    except Exception as exc:
        return False, str(exc)


def _remove_keepalive_startup_windows() -> None:
    """Rimuove AntigravityKeepAlive.lnk da shell:startup e prova best-effort a disabilitare eventuale Task."""
    try:
        lnk_path = _get_startup_lnk_path()
        if lnk_path.is_file():
            lnk_path.unlink()
    except Exception:
        pass
    try:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "if (Get-ScheduledTask -TaskName 'AntigravityKeepAlive' -ErrorAction SilentlyContinue) { "
                "Disable-ScheduledTask -TaskName 'AntigravityKeepAlive' -ErrorAction SilentlyContinue | Out-Null }",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


_QUICKBOOT_MOD: Any = None


def _load_quickboot_module() -> Any:
    global _QUICKBOOT_MOD
    if _QUICKBOOT_MOD is not None:
        return _QUICKBOOT_MOD
    qb_path = ENGINE_ROOT / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda" / "quickboot_manager.py"
    if not qb_path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("_bo_quickboot_manager", str(qb_path))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _QUICKBOOT_MOD = mod
            return mod
    except Exception:
        return None
    return None


def _build_vault_summary(user_root: Path) -> Dict[str, Any]:
    """Restituisce stato Vault e chiavi rigorosamente mascherate (MAI valori in chiaro)."""
    status_obj: Dict[str, Any] = {}
    try:
        status_obj = cm.get_vault_status(user_root=user_root)
    except Exception as exc:
        status_obj = {"error": str(exc), "vault_exists": False, "cache_ready": False}

    masked_keys: List[Dict[str, Any]] = []
    seen_names: set[str] = set()

    # 1. Leggi chiavi dalla cache ufficiale (valori mascherati)
    try:
        cache = cm.load_secrets_cache()
        if isinstance(cache, dict):
            env_map = cache.get("env")
            if isinstance(env_map, dict):
                for k in sorted(env_map.keys()):
                    v = env_map.get(k)
                    if isinstance(v, str) and v.strip():
                        masked_keys.append(
                            {
                                "name": str(k),
                                "section": "env",
                                "masked": cm._mask_secret_value(v),
                                "source": "cache",
                            }
                        )
                        seen_names.add(str(k))
    except Exception:
        pass

    # 2. Se passphrase disponibile localmente, integra eventuali chiavi presenti solo nel vault
    try:
        vault_path = cm.get_default_vault_path(user_root=user_root)
        passphrase, _src = cm.resolve_passphrase_with_source(user_root=user_root, required=False)
        if vault_path.is_file() and passphrase:
            vault_data = cm.load_vault(vault_path, passphrase)
            env_map = vault_data.get("env") if isinstance(vault_data, dict) else None
            if isinstance(env_map, dict):
                for k in sorted(env_map.keys()):
                    if str(k) in seen_names:
                        continue
                    v = env_map.get(k)
                    if isinstance(v, str) and v.strip():
                        masked_keys.append(
                            {
                                "name": str(k),
                                "section": "env",
                                "masked": cm._mask_secret_value(v),
                                "source": "vault",
                            }
                        )
                        seen_names.add(str(k))
    except Exception:
        pass

    return {
        "vault_exists": bool(status_obj.get("vault_exists")),
        "cache_ready": bool(status_obj.get("cache_ready")),
        "key_configured": bool(status_obj.get("key_configured")),
        "state": str(status_obj.get("state") or ("UNLOCKED" if status_obj.get("cache_ready") else "LOCKED")),
        "keys": masked_keys,
    }


def _sanitize_email_account(acc: Dict[str, Any]) -> Dict[str, Any]:
    provider = str(acc.get("provider") or "custom").strip().lower()
    default_drafts = "INBOX.Drafts" if provider == "netsons" else "Drafts"
    transport = str(acc.get("transport") or "auto").strip().lower()
    if transport == "bridge":
        transport = "worker"
    if transport not in ("auto", "direct", "worker"):
        transport = "auto"
    tipo = str(acc.get("tipo") or "standard").strip().lower()
    if tipo not in ("standard", "pec"):
        tipo = "standard"
    out = {
        "alias": str(acc.get("alias") or "").strip(),
        "email": str(acc.get("email") or "").strip(),
        "display_name": str(acc.get("display_name") or "").strip(),
        "tipo": tipo,
        "provider": provider,
        "imap_host": str(acc.get("imap_host") or "").strip(),
        "imap_port": int(acc.get("imap_port") or 993),
        "imap_ssl": bool(acc.get("imap_ssl", True)),
        "smtp_host": str(acc.get("smtp_host") or "").strip(),
        "smtp_port": int(acc.get("smtp_port") or 465),
        "smtp_ssl": bool(acc.get("smtp_ssl", True)),
        "drafts_folder": str(acc.get("drafts_folder") or default_drafts).strip() or default_drafts,
        "transport": transport,
        "is_default": bool(acc.get("is_default", False)),
        "is_default_pec": bool(acc.get("is_default_pec", False)) if tipo == "pec" else False,
        "monitor_in_watcher": bool(acc.get("monitor_in_watcher", True)),
        "stato": str(acc.get("stato") or "CONFIGURATO").strip(),
    }
    return out


def _clean_placeholder(val: Any) -> str:
    s = str(val or "").strip()
    return "" if s == "[NON CONFIGURATO]" else s


# ------------------------------------------------------------------------------
# Azione 1: load_all
# ------------------------------------------------------------------------------
def action_load_all(payload: Dict[str, Any]) -> Dict[str, Any]:
    if str(payload.get("_action") or "").strip().lower() == "installer_export":
        return action_installer_export(payload)
    if str(payload.get("_action") or "").strip().lower() == "second_pc_kit":
        return action_second_pc_kit(payload)
    user_root = _resolve_user_root(payload)
    rules_path = _get_rules_path(user_root)

    # 1. Watcher rules (system + custom)
    rules_cfg = rule_engine.load_watcher_rules(rules_path)
    rules_list = []
    for r in rules_cfg.get("rules") or []:
        if not isinstance(r, dict):
            continue
        rules_list.append(
            {
                "id": str(r.get("id") or ""),
                "name": str(r.get("name") or r.get("id") or ""),
                "source": str(r.get("source") or "email"),
                "origin": str(r.get("origin") or "system"),
                "mode": str(r.get("mode") or "recurring"),
                "action": str(r.get("action") or "notify_only"),
                "enabled": bool(r.get("enabled", True)),
                "user_intent": str(r.get("user_intent") or ""),
                "notification_title": str(r.get("notification_title") or ""),
                "on_match": str(r.get("on_match") or ("delete" if r.get("mode") == "one_shot" else "keep")),
                "bypass_automated_filters": bool(r.get("bypass_automated_filters", True)),
                "match": r.get("match") if isinstance(r.get("match"), dict) else {},
            }
        )

    watcher_block = {
        "poll_interval_seconds": int(rules_cfg.get("poll_interval_seconds") or 300),
        "quiet_hours": rules_cfg.get("quiet_hours") or {"enabled": False, "start": "21:00", "end": "07:30"},
        "presence": rules_cfg.get("presence") or {"local_email_paused": False, "ttl_sec": 600, "heartbeat_sec": 480},
        "doubtful_triage": rules_cfg.get("doubtful_triage") or {"enabled": True, "interval_minutes": 120},
        "scadenziario": rules_cfg.get("scadenziario") or {"enabled": False, "sync_todo": False},
        "proactive": rules_cfg.get("proactive") or {},
        "interactive_model": str((rules_cfg.get("wakeup") or {}).get("interactive_model") or "gemini-4-neon-low"),
        "rules": rules_list,
    }

    # 2. Watcher live state (best-effort, non bloccante)
    watcher_live: Dict[str, Any] = {
        "online": False,
        "ui_url": None,
        "unread_count": 0,
        "triage_pending_count": 0,
        "remote_bridge": {},
    }
    ui_url = _resolve_watcher_ui_url(user_root)
    if ui_url:
        ok, live_data, _err = _http_json(f"{ui_url}/api/state", method="GET", timeout=1.5)
        if ok and isinstance(live_data, dict):
            watcher_live = {
                "online": True,
                "ui_url": ui_url,
                "unread_count": int(live_data.get("unread_count") or 0),
                "triage_pending_count": int(live_data.get("triage_pending_count") or 0),
                "remote_bridge": live_data.get("remote_bridge") if isinstance(live_data.get("remote_bridge"), dict) else {},
                "presence": live_data.get("presence") if isinstance(live_data.get("presence"), dict) else watcher_block["presence"],
            }
            if isinstance(live_data.get("scadenziario"), dict):
                watcher_block["scadenziario"]["configured"] = bool(live_data["scadenziario"].get("configured", False))

    # 3. Keep-Alive config + state + daemon status (veritiero: mai "enabled: true" se mai configurato)
    ka_cfg_path = _get_keepalive_config_path(payload)
    ka_state_path = _get_keepalive_state_path(payload)
    ka_cfg_exists = ka_cfg_path.is_file()
    ka_cfg = dict(ka.DEFAULT_CONFIG)
    raw_ka = _read_json(ka_cfg_path, default={})
    if isinstance(raw_ka, dict):
        ka_cfg.update({k: v for k, v in raw_ka.items() if v is not None})
    ka_state = _read_json(ka_state_path, default={})
    if not isinstance(ka_state, dict):
        ka_state = {}
    daemon_info = _check_keepalive_daemon_windows() if not payload.get("_skip_process_check") else {
        "running": False,
        "pid": None,
        "installed_startup": False,
        "startup_method": "none",
        "ahk_available": False,
        "agy_available": False,
        "pywinpty_available": False,
        "platform": sys.platform,
    }
    if not ka_cfg_exists:
        ka_cfg["enabled"] = bool(daemon_info.get("running") or daemon_info.get("installed_startup"))
    effective_enabled = bool(ka_cfg.get("enabled", False))
    startup_missing = bool(
        effective_enabled
        and sys.platform == "win32"
        and not payload.get("_skip_process_check")
        and not daemon_info.get("installed_startup")
    )
    last_run_ts_val = float(ka_state.get("last_run_ts") or 0)
    raw_remote_state = str(ka_state.get("remote_listener_state") or "").strip().lower()
    cov_sec = float(ka_cfg.get("coverage_hours") or 6) * 3600.0
    if raw_remote_state == "stopped":
        eff_remote_state = "stopped"
    elif (
        last_run_ts_val > 0
        and (time.time() - last_run_ts_val) <= cov_sec
        and str(ka_state.get("last_mode") or "") in ("start_day", "ping", "eod")
    ):
        eff_remote_state = "running"
    else:
        eff_remote_state = "unknown"

    keepalive_block = {
        "config": ka_cfg,
        "config_exists": ka_cfg_exists,
        "effective_enabled": effective_enabled,
        "startup_missing": startup_missing,
        "state": {
            "date": ka_state.get("date"),
            "last_mode": ka_state.get("last_mode"),
            "last_run_ts": last_run_ts_val,
            "coverage_until": ka_state.get("coverage_until") or "",
            "remote_listener_state": eff_remote_state,
            "runs_today": int(ka_state.get("runs_today") or 0),
        },
        "daemon": daemon_info,
    }

    # 4. Profilo Azienda + Email Accounts + Telegram
    profilo = _read_json(_get_profilo_path(user_root), default={})
    if not isinstance(profilo, dict):
        profilo = {}
    anag = profilo.get("anagrafica") if isinstance(profilo.get("anagrafica"), dict) else {}
    banc = profilo.get("coordinate_bancarie") if isinstance(profilo.get("coordinate_bancarie"), dict) else {}
    ibans = banc.get("iban_principali") if isinstance(banc.get("iban_principali"), list) else []
    iban0 = ibans[0] if ibans and isinstance(ibans[0], dict) else {}
    canali = profilo.get("canali_comunicazione") if isinstance(profilo.get("canali_comunicazione"), dict) else {}
    email_ord = canali.get("email_ordinaria") if isinstance(canali.get("email_ordinaria"), dict) else {}
    pec_obj = canali.get("pec") if isinstance(canali.get("pec"), dict) else {}
    cal_obj = canali.get("calendario_primario") if isinstance(canali.get("calendario_primario"), dict) else {}
    eco = profilo.get("ecosistema_software") if isinstance(profilo.get("ecosistema_software"), dict) else {}
    local_machine = workspace_paths.load_local_machine_config(user_root=user_root)
    lm_paths = local_machine.get("paths") if isinstance(local_machine.get("paths"), dict) else {}
    work_dir_val = str(lm_paths.get("cartella_documenti_lavoro") or local_machine.get("work_dir") or "").strip()

    comm_info = comm_style.read_communication_style(user_root)

    profile_block = {
        "ragione_sociale": _clean_placeholder(anag.get("ragione_sociale")),
        "forma_giuridica": _clean_placeholder(anag.get("forma_giuridica")),
        "partita_iva": _clean_placeholder(anag.get("partita_iva")),
        "codice_fiscale": _clean_placeholder(anag.get("codice_fiscale")),
        "codice_sdi": _clean_placeholder(anag.get("codice_sdi")),
        "regime_fiscale": _clean_placeholder(anag.get("regime_fiscale")) or "RF01",
        "sede_legale": _clean_placeholder(anag.get("sede_legale")),
        "rappresentante_legale": _clean_placeholder(anag.get("rappresentante_legale")),
        "iban_etichetta": _clean_placeholder(iban0.get("etichetta")),
        "iban_banca": _clean_placeholder(iban0.get("banca")),
        "iban": _clean_placeholder(iban0.get("iban")),
        "bic": _clean_placeholder(iban0.get("bic")),
        "email_primaria": _clean_placeholder(email_ord.get("indirizzo_primario")),
        "email_secondaria": _clean_placeholder(email_ord.get("indirizzo_secondario")),
        "pec_indirizzo": _clean_placeholder(pec_obj.get("indirizzo")),
        "calendario_account": _clean_placeholder(cal_obj.get("account")),
        "gestionale": _clean_placeholder(eco.get("gestionale")),
        "crm": _clean_placeholder(eco.get("crm")),
        "work_dir": work_dir_val,
        "comm_register": comm_info["register"],
        "comm_title": comm_info["title"],
        "comm_enabled": comm_info["enabled"],
        "comm_preview": comm_info["preview"],
    }

    raw_accounts = canali.get("email_accounts") if isinstance(canali.get("email_accounts"), list) else []
    email_accounts = [_sanitize_email_account(a) for a in raw_accounts if isinstance(a, dict)]

    # 5. Telegram config & users
    tg_cfg = canali.get("telegram") if isinstance(canali.get("telegram"), dict) else {}
    tg_bots_list: List[Dict[str, str]] = []
    raw_bots = tg_cfg.get("bots")
    if isinstance(raw_bots, dict):
        for bk, bv in raw_bots.items():
            if isinstance(bv, dict):
                bu = _clean_placeholder(bv.get("bot_username"))
                if bu:
                    tg_bots_list.append(
                        {
                            "key": str(bk),
                            "display_name": _clean_placeholder(bv.get("display_name")) or str(bk).capitalize(),
                            "bot_username": bu,
                        }
                    )
    users_file = tum.resolve_users_file(user_root=user_root)
    users_cfg = tum.load_users_config(users_file) or tum.default_users_config(strict_mode=False)
    telegram_block = {
        "mode": str(tg_cfg.get("mode") or "single_bot"),
        "bot_username": _clean_placeholder(tg_cfg.get("bot_username")),
        "bots": tg_bots_list,
        "stato": _clean_placeholder(tg_cfg.get("stato")) or "NON CONFIGURATO",
        "strict_mode": bool(users_cfg.get("strict_mode", False)),
        "allowed": users_cfg.get("allowed") or [],
        "banned": users_cfg.get("banned") or [],
    }

    # 6. Staffetta Cloud Telegram (stato LIVE Cloudflare KV + preset fascia oraria)
    sr_saved = tg_cfg.get("shift_relay") if isinstance(tg_cfg.get("shift_relay"), dict) else {}
    preset_id = str(sr_saved.get("preset") or SHIFT_RELAY_DEFAULT_PRESET).strip()
    if preset_id not in SHIFT_RELAY_PRESETS:
        preset_id = SHIFT_RELAY_DEFAULT_PRESET
    preset_obj = SHIFT_RELAY_PRESETS[preset_id]

    skip_cf = bool(payload.get("_skip_cf_check")) or (
        bool(payload.get("_skip_process_check")) and not bool(payload.get("_force_cf_check"))
    )
    if skip_cf:
        cf_primary: Dict[str, Any] = {"ok": False, "kv_configured": False, "active": False}
        cf_handoff: Dict[str, Any] = {"ok": False, "kv_configured": False, "active": False}
    else:
        cf_live = _query_shift_relay_cf_live(timeout=4)
        cf_primary = cf_live.get("primary") or {}
        cf_handoff = cf_live.get("handoff") or {}

    active_meta = cf_primary.get("meta") if isinstance(cf_primary.get("meta"), dict) else {}
    last_meta = cf_primary.get("last_meta") if isinstance(cf_primary.get("last_meta"), dict) else {}
    shift_relay_block = {
        "kv_configured": bool(cf_primary.get("kv_configured")),
        "online_check_ok": bool(cf_primary.get("ok")),
        "active": bool(cf_primary.get("active")),
        "handoff_pending": bool(cf_handoff.get("active")),
        "shift_id": str(active_meta.get("shift_id") or last_meta.get("shift_id") or ""),
        "started_at": active_meta.get("started_at"),
        "ends_at": active_meta.get("ends_at"),
        "updated_at": cf_primary.get("updated_at") or "",
        "expires_at": cf_primary.get("expires_at") or "",
        "released": bool(cf_primary.get("released", False)),
        "last_released_at": last_meta.get("released_at"),
        "last_reason": str(last_meta.get("reason") or ""),
        "preset": preset_id,
        "slot_hours": preset_obj["slot_hours"],
        "daily_end_time": preset_obj["daily_end_time"],
        "automation_hours": preset_obj["automation_hours"],
        "slots_display": preset_obj["slots_display"],
        "coverage_label": preset_obj["coverage_label"],
        "prompt_template": _build_shift_relay_prompt(preset_obj["slot_hours"]),
        "presets": [
            {
                "id": k,
                "label": v["label"],
                "coverage_label": v["coverage_label"],
                "slot_hours": v["slot_hours"],
                "daily_end_time": v["daily_end_time"],
                "automation_hours": v["automation_hours"],
                "slots_display": v["slots_display"],
            }
            for k, v in SHIFT_RELAY_PRESETS.items()
        ],
        "legacy_keepalive_active": bool(
            daemon_info.get("running")
            or daemon_info.get("installed_startup")
            or effective_enabled
        ),
        "error": cf_primary.get("error") if not cf_primary.get("ok") else None,
    }

    # 7. Vault status (mascherato)
    vault_block = _build_vault_summary(user_root)

    # 8. Newsletter & Disiscrizioni
    mailing_lists_block = _build_mailing_lists_summary(user_root)

    # 9. Anti-Spam & Blacklist
    antispam_block = _build_antispam_summary(user_root)

    # 10. Maintainer-only Installer USB / Folder Exporter
    is_maintainer = _is_maintainer_environment(user_root)
    installer_export_block = (
        _build_installer_export_summary(
            user_root,
            skip_process_check=bool(payload.get("_skip_process_check")),
        )
        if is_maintainer
        else None
    )

    # 11. Kit di trasferimento 2° PC (disponibile sia su PC Cliente sia Manutentore)
    second_pc_kit_block = _build_second_pc_kit_summary(
        user_root,
        skip_process_check=bool(payload.get("_skip_process_check")),
    )

    return {
        "ok": True,
        "is_maintainer": is_maintainer,
        "watcher": watcher_block,
        "watcher_live": watcher_live,
        "keepalive": keepalive_block,
        "shift_relay": shift_relay_block,
        "telegram": telegram_block,
        "profile": profile_block,
        "communication_style": comm_info,
        "email_accounts": email_accounts,
        "vault": vault_block,
        "mailing_lists": mailing_lists_block,
        "antispam": antispam_block,
        "computer_use": _build_computer_use_summary(user_root),
        "send_policy": spm.build_settings_summary(user_root=user_root),
        "remote_support": _get_remote_support_status(),
        "installer_export": installer_export_block,
        "second_pc_kit": second_pc_kit_block,
    }


# ------------------------------------------------------------------------------
# Azione 2: save_watcher
# ------------------------------------------------------------------------------
def action_save_watcher(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    rules_path = _get_rules_path(user_root)
    res = rule_engine.update_watcher_settings(rules_path, payload)

    interactive_model = str(payload.get("interactive_model") or "").strip()
    if interactive_model:
        raw_cfg = _read_json(rules_path, default={})
        if isinstance(raw_cfg, dict):
            wk = raw_cfg.setdefault("wakeup", {})
            if isinstance(wk, dict):
                wk["interactive_model"] = interactive_model
                _atomic_write_json(rules_path, raw_cfg)

    return {
        "ok": bool(res.get("ok", True)),
        "watcher": {
            "poll_interval_seconds": res.get("poll_interval_seconds"),
            "quiet_hours": res.get("quiet_hours"),
            "doubtful_triage": res.get("doubtful_triage"),
            "scadenziario": res.get("scadenziario"),
            "proactive": res.get("proactive"),
            "interactive_model": interactive_model or None,
        },
        "message": "Impostazioni salvate.",
    }


# ------------------------------------------------------------------------------
# Azione 3: set_presence
# ------------------------------------------------------------------------------
def action_set_presence(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    rules_path = _get_rules_path(user_root)
    paused = bool(payload.get("local_email_paused", False))

    # Aggiorna sempre su disco
    res = rule_engine.update_presence_settings(rules_path, local_email_paused=paused)

    # Notifica best-effort al sidecar live se attivo
    live_notified = False
    ui_url = _resolve_watcher_ui_url(user_root)
    if ui_url:
        ok, _data, _err = _http_json(
            f"{ui_url}/api/presence/handoff",
            method="POST",
            body={"paused": paused},
            timeout=3.0,
        )
        live_notified = ok

    msg = (
        "Notifiche email passate a Telegram (modalità fuori ufficio)."
        if paused
        else "Notifiche email riprese su questo PC."
    )
    return {
        "ok": True,
        "local_email_paused": paused,
        "presence": res.get("presence"),
        "live_notified": live_notified,
        "message": msg,
    }


# ------------------------------------------------------------------------------
# Azione 4: manage_rule
# ------------------------------------------------------------------------------
def action_manage_rule(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    rules_path = _get_rules_path(user_root)
    op = str(payload.get("op") or "").strip().lower()

    if op == "toggle":
        rule_id = str(payload.get("rule_id") or "").strip()
        if not rule_id:
            return {"ok": False, "error": "Identificativo regola mancante."}
        enabled = bool(payload.get("enabled", True))
        try:
            res = rule_engine.toggle_user_rule(rules_path, rule_id, enabled)
        except (KeyError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": bool(res.get("ok", False)),
            "message": "Avviso attivato." if enabled else "Avviso disattivato.",
            "error": res.get("error"),
        }

    if op == "delete":
        rule_id = str(payload.get("rule_id") or "").strip()
        if not rule_id:
            return {"ok": False, "error": "Identificativo regola mancante."}
        try:
            res = rule_engine.remove_user_rule(rules_path, rule_id)
        except (KeyError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        return {
            "ok": bool(res.get("ok", False)),
            "message": "Avviso personalizzato eliminato.",
            "error": res.get("error"),
        }

    if op == "add":
        name = str(payload.get("name") or "").strip()
        if not name:
            return {"ok": False, "error": "Inserisci un nome per l'avviso."}
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "avviso"
        rule_id = str(payload.get("rule_id") or f"custom_{slug}").strip()
        mode = "one_shot" if str(payload.get("mode") or "").lower() == "one_shot" else "recurring"
        action = "notify_and_wakeup" if str(payload.get("action") or "").lower() == "notify_and_wakeup" else "notify_only"
        enabled = bool(payload["enabled"]) if "enabled" in payload else True

        def _split_list(val: Any) -> List[str]:
            if isinstance(val, list):
                return [str(x).strip() for x in val if str(x).strip()]
            return [x.strip() for x in str(val or "").split(",") if x.strip()]

        keywords = _split_list(payload.get("keywords"))
        exclude_keywords = _split_list(payload.get("exclude_keywords"))
        from_contains = _split_list(payload.get("from_contains"))
        if not keywords and not from_contains:
            return {"ok": False, "error": "Inserisci almeno una parola chiave o un mittente."}

        user_intent = str(payload.get("user_intent") or "").strip() or name
        notif_title = str(payload.get("notification_title") or payload.get("notify_title") or name).strip() or name

        try:
            res = rule_engine.add_or_update_user_rule(
                rules_path,
                rule_id=rule_id,
                name=name,
                enabled=enabled,
                mode=mode,
                action=action,
                any_keywords=keywords,
                exclude_keywords=exclude_keywords,
                from_contains=from_contains,
                user_intent=user_intent,
                notification_title=notif_title,
                storage="custom",
            )
        except (KeyError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}
        verb = "aggiornato" if res.get("updated") else "creato"
        return {
            "ok": bool(res.get("ok", True)),
            "rule_id": rule_id,
            "updated": bool(res.get("updated", False)),
            "message": f"Avviso '{name}' {verb}.",
        }

    return {"ok": False, "error": f"Operazione regola non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 5: save_keepalive
# ------------------------------------------------------------------------------
def action_save_keepalive(payload: Dict[str, Any]) -> Dict[str, Any]:
    action = str(payload.get("action") or "save").strip().lower()
    cfg_path = _get_keepalive_config_path(payload)

    if action == "save":
        cur = dict(ka.DEFAULT_CONFIG)
        existing = _read_json(cfg_path, default={})
        if isinstance(existing, dict):
            cur.update({k: v for k, v in existing.items() if v is not None})

        if "enabled" in payload:
            cur["enabled"] = bool(payload["enabled"])
        if "project" in payload and str(payload.get("project") or "").strip():
            cur["project"] = str(payload["project"]).strip()
        if "model" in payload and str(payload.get("model") or "").strip():
            cur["model"] = str(payload["model"]).strip()
        if "adaptive_schedule" in payload:
            cur["adaptive_schedule"] = bool(payload["adaptive_schedule"])
        for int_key, lo, hi in (
            ("morning_interval_minutes", 15, 360),
            ("afternoon_interval_minutes", 15, 360),
            ("evening_interval_minutes", 15, 360),
            ("eod_min_gap_minutes", 5, 180),
            ("coverage_hours", 1, 24),
        ):
            if int_key in payload and payload[int_key] is not None:
                try:
                    cur[int_key] = max(lo, min(hi, int(payload[int_key])))
                except (TypeError, ValueError):
                    pass

        _atomic_write_json(cfg_path, cur)

        # Se l'utente ha attivato/disattivato l'interruttore principale su Windows,
        # gestisce realmente avvio automatico (shell:startup) e processo antigravity_keepalive.ahk
        if (
            "enabled" in payload
            and sys.platform == "win32"
            and not payload.get("_skip_system_hooks")
            and not payload.get("_skip_process_check")
        ):
            if cur["enabled"]:
                ok_pty, pty_msg = _ensure_pywinpty_windows()
                if not ok_pty:
                    return {
                        "ok": False,
                        "config": cur,
                        "error": pty_msg,
                    }
                ahk_script = ENGINE_ROOT / "tools" / "keepalive_client" / "windows" / "antigravity_keepalive.ahk"
                ahk_exe = _find_ahk_v2_exe()
                if not ahk_exe or not ahk_script.is_file():
                    return {
                        "ok": False,
                        "config": cur,
                        "error": "AutoHotkey v2 o script Keep-Alive non trovato sul PC: impossibile attivare l'avvio automatico.",
                    }
                status_now = _check_keepalive_daemon_windows()
                if not status_now.get("installed_startup"):
                    ok_lnk, lnk_detail = _install_keepalive_startup_windows(ahk_exe, ahk_script)
                    if not ok_lnk:
                        return {
                            "ok": False,
                            "config": cur,
                            "error": f"Impostazione salvata ma avvio automatico Windows non registrato: {lnk_detail}",
                        }
                if not status_now.get("running"):
                    try:
                        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
                        subprocess.Popen([ahk_exe, str(ahk_script)], creationflags=flags)
                        time.sleep(0.6)
                    except Exception as exc:
                        return {
                            "ok": False,
                            "config": cur,
                            "error": f"Avvio automatico registrato, ma impossibile avviare subito il servizio: {exc}",
                        }
                return {
                    "ok": True,
                    "config": cur,
                    "message": "Assistente Telegram attivato all'avvio di Windows e avviato in background.",
                }
            else:
                _remove_keepalive_startup_windows()
                _stop_keepalive_ahk_windows()
                return {
                    "ok": True,
                    "config": cur,
                    "message": "Assistente Telegram disattivato all'avvio di Windows e servizio arrestato.",
                }

        return {
            "ok": True,
            "config": cur,
            "message": "Impostazioni assistente Telegram salvate.",
        }

    if action in ("ping_now", "start_day_now", "stop_listener_now"):
        if sys.platform == "win32" and not payload.get("_skip_system_hooks"):
            ok_pty, pty_msg = _ensure_pywinpty_windows()
            if not ok_pty:
                return {"ok": False, "error": pty_msg}
        ka_script = ENGINE_ROOT / "tools" / "keepalive_client" / "agy_keepalive.py"
        if not ka_script.is_file():
            return {"ok": False, "error": "Modulo Keep-Alive non trovato."}
        if action == "start_day_now":
            ka_mode, ka_timeout = "start_day", 75
        elif action == "stop_listener_now":
            ka_mode, ka_timeout = "stop_listener", 65
        else:
            ka_mode, ka_timeout = "ping", 45
        try:
            proc = subprocess.run(
                [sys.executable, str(ka_script), ka_mode, "--force"],
                capture_output=True,
                text=True,
                timeout=ka_timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out_txt = (proc.stdout or "").strip()
            parsed = None
            if out_txt:
                try:
                    parsed = json.loads(out_txt.splitlines()[-1])
                except Exception:
                    parsed = None
            if proc.returncode == 10:
                return {
                    "ok": False,
                    "auth_required": True,
                    "error": "Sessione scaduta: esegui l'accesso all'assistente remoto.",
                }
            if proc.returncode != 0:
                return {
                    "ok": False,
                    "error": (parsed.get("error") if isinstance(parsed, dict) else None)
                    or "Controllo non riuscito. Verifica connessione e accesso.",
                }
            cov = parsed.get("coverage_until") if isinstance(parsed, dict) else ""
            if action == "start_day_now":
                msg = (
                    f"Avvio Listener Telegram remoto inviato. Copertura stimata fino alle {cov}."
                    if cov
                    else "Avvio Listener Telegram remoto inviato."
                )
            elif action == "stop_listener_now":
                msg = "Comando di arresto inviato al Listener Telegram remoto."
            else:
                msg = f"Assistente remoto attivo. Copertura stimata fino alle {cov}." if cov else "Controllo riuscito."
            return {
                "ok": True,
                "coverage_until": cov,
                "message": msg,
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Il controllo ha superato il tempo limite."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if action == "start_daemon":
        if sys.platform != "win32":
            return {"ok": False, "error": "Avvio automatico disponibile solo su Windows."}
        if not payload.get("_skip_system_hooks"):
            ok_pty, pty_msg = _ensure_pywinpty_windows()
            if not ok_pty:
                return {"ok": False, "error": pty_msg}
        ahk_script = ENGINE_ROOT / "tools" / "keepalive_client" / "windows" / "antigravity_keepalive.ahk"
        if not ahk_script.is_file():
            return {"ok": False, "error": "Servizio Keep-Alive non trovato."}
        ahk_exe = _find_ahk_v2_exe()
        if not ahk_exe:
            return {"ok": False, "error": "AutoHotkey v2 non trovato sul PC."}
        try:
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            subprocess.Popen([ahk_exe, str(ahk_script)], creationflags=flags)
            time.sleep(0.5)
            return {"ok": True, "message": "Servizio avviato in background."}
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile avviare il servizio: {exc}"}

    if action == "stop_daemon":
        if sys.platform != "win32":
            return {"ok": False, "error": "Operazione disponibile solo su Windows."}
        ok_stop = _stop_keepalive_ahk_windows()
        return {
            "ok": ok_stop,
            "message": "Servizio arrestato." if ok_stop else "Impossibile arrestare il servizio.",
        }

    if action == "open_login":
        if sys.platform != "win32":
            return {"ok": False, "error": "Apertura guidata disponibile solo su Windows."}
        try:
            ps_cmd = (
                "Write-Host '=== Verifica / Accesso Account Antigravity CLI ===' -ForegroundColor Cyan; "
                "Write-Host 'Comandi utili dentro agy: /help (vedi account attivo), /projects (progetti remoti), /logout (cambia account), /exit (esci).' -ForegroundColor Yellow; "
                "Write-Host ''; agy"
            )
            subprocess.Popen(
                ["powershell", "-NoExit", "-Command", ps_cmd],
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            return {"ok": True, "message": "Terminale Antigravity aperto: usa /help per verificare l'account o /logout per cambiarlo."}
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile aprire la finestra di accesso: {exc}"}

    return {"ok": False, "error": f"Azione keepalive non supportata: {action}"}


# ------------------------------------------------------------------------------
# Azione 6: manage_telegram_user
# ------------------------------------------------------------------------------
def action_manage_telegram_user(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    users_file = tum.resolve_users_file(user_root=user_root)
    cfg = tum.load_users_config(users_file) or tum.default_users_config(strict_mode=False)
    op = str(payload.get("op") or "").strip().lower()

    if op == "set_strict":
        cfg["strict_mode"] = bool(payload.get("strict_mode", False))
        cfg["updated_at"] = tum._utc_now_iso()
        tum.save_users_config(users_file, cfg)
        return {
            "ok": True,
            "strict_mode": cfg["strict_mode"],
            "message": "Modalità rigida attivata." if cfg["strict_mode"] else "Modalità rigida disattivata.",
        }

    if op == "add":
        nome = str(payload.get("nome") or "").strip()
        cognome = str(payload.get("cognome") or "").strip()
        numero = str(payload.get("numero") or "").strip()
        uid = str(payload.get("id") or "").strip()
        role = tum.normalize_user_role(payload.get("role") or "titolare")
        if not nome and not numero and not uid:
            return {"ok": False, "error": "Inserisci almeno nome e numero di telefono (o ID)."}
        rec = {
            "nome": nome,
            "cognome": cognome,
            "numero": numero,
            "id": uid,
            "role": role,
            "added_at": tum._utc_now_iso(),
        }
        allowed = list(cfg.get("allowed") or [])
        allowed.append(rec)
        cfg["allowed"] = allowed
        cfg["updated_at"] = tum._utc_now_iso()
        tum.save_users_config(users_file, cfg)
        return {"ok": True, "message": f"Utente '{(nome + ' ' + cognome).strip() or numero}' aggiunto."}

    if op == "set_role":
        target_id = str(payload.get("id") or "").strip()
        target_num = str(payload.get("numero") or "").strip()
        role = tum.normalize_user_role(payload.get("role") or "titolare")
        found = False
        for item in cfg.get("allowed") or []:
            if not isinstance(item, dict):
                continue
            if (target_id and str(item.get("id") or "").strip() == target_id) or (
                target_num and tum.phones_match(str(item.get("numero") or ""), target_num)
            ):
                item["role"] = role
                found = True
                break
        if not found:
            return {"ok": False, "error": "Utente non trovato."}
        cfg["updated_at"] = tum._utc_now_iso()
        tum.save_users_config(users_file, cfg)
        return {"ok": True, "message": f"Ruolo aggiornato a '{role}'."}

    if op == "remove":
        target_id = str(payload.get("id") or "").strip()
        target_num = str(payload.get("numero") or "").strip()
        target_name = str(payload.get("nome") or "").strip().lower()
        before = list(cfg.get("allowed") or [])
        after = []
        removed = False
        for item in before:
            if not isinstance(item, dict):
                continue
            match_id = bool(target_id and str(item.get("id") or "").strip() == target_id)
            match_num = bool(target_num and tum.phones_match(str(item.get("numero") or ""), target_num))
            match_name = bool(not target_id and not target_num and target_name and str(item.get("nome") or "").strip().lower() == target_name)
            if not removed and (match_id or match_num or match_name):
                removed = True
                continue
            after.append(item)
        if not removed:
            return {"ok": False, "error": "Utente non trovato."}
        cfg["allowed"] = after
        cfg["updated_at"] = tum._utc_now_iso()
        tum.save_users_config(users_file, cfg)
        return {"ok": True, "message": "Utente rimosso dagli autorizzati."}

    if op == "unban":
        target_id = str(payload.get("id") or "").strip()
        before = list(cfg.get("banned") or [])
        after = [b for b in before if not (isinstance(b, dict) and str(b.get("id") or "").strip() == target_id)]
        cfg["banned"] = after
        cfg["updated_at"] = tum._utc_now_iso()
        tum.save_users_config(users_file, cfg)
        return {"ok": True, "message": "Utente sbloccato."}

    return {"ok": False, "error": f"Operazione utente Telegram non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 7: save_profile
# ------------------------------------------------------------------------------
def action_save_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    profilo_path = _get_profilo_path(user_root)

    if payload.get("_only_communication_style"):
        res_cs = comm_style.apply_communication_style(
            user_root,
            register=payload.get("comm_register", "default"),
            title=payload.get("comm_title", ""),
        )
        if not res_cs.get("ok"):
            return {"ok": False, "error": res_cs.get("error") or "Impossibile salvare lo stile di comunicazione."}
        return {
            "ok": True,
            "communication_style": res_cs,
            "message": "Stile di comunicazione salvato (attivo dalla prossima chat).",
        }

    # Validazione fiscale/bancaria tramite quickboot_manager (se valori non vuoti)
    qb = _load_quickboot_module()
    if qb is not None:
        piva_raw = str(payload.get("partita_iva") or "").strip()
        if piva_raw and piva_raw != "[NON CONFIGURATO]":
            v_piva = qb.validate_partita_iva(piva_raw)
            if not v_piva.get("valid"):
                return {"ok": False, "error": f"Partita IVA non valida: {v_piva.get('error', 'formato errato')}"}
        cf_raw = str(payload.get("codice_fiscale") or "").strip()
        if cf_raw and cf_raw != "[NON CONFIGURATO]":
            v_cf = qb.validate_codice_fiscale(cf_raw)
            if not v_cf.get("valid"):
                return {"ok": False, "error": f"Codice Fiscale non valido: {v_cf.get('error', 'formato errato')}"}
        iban_raw = str(payload.get("iban") or "").strip()
        if iban_raw and iban_raw != "[NON CONFIGURATO]":
            v_iban = qb.validate_iban(iban_raw)
            if not v_iban.get("valid"):
                return {"ok": False, "error": f"IBAN non valido: {v_iban.get('error', 'formato errato')}"}

    profilo = _read_json(profilo_path, default={})
    if not isinstance(profilo, dict):
        profilo = {}

    meta = profilo.setdefault("meta", {"schema_version": "2.0", "onboarding_status": "CONFIGURATO"})
    meta["updated_at"] = datetime.datetime.now().replace(microsecond=0).isoformat()

    anag = profilo.setdefault("anagrafica", {})
    for k in (
        "ragione_sociale",
        "forma_giuridica",
        "partita_iva",
        "codice_fiscale",
        "codice_sdi",
        "regime_fiscale",
        "sede_legale",
        "rappresentante_legale",
    ):
        if k in payload:
            val = str(payload.get(k) or "").strip()
            anag[k] = val if val else "[NON CONFIGURATO]"

    banc = profilo.setdefault("coordinate_bancarie", {})
    ibans = banc.setdefault("iban_principali", [])
    if any(k in payload for k in ("iban", "iban_banca", "iban_etichetta", "bic")):
        iban_val = str(payload.get("iban") or "").strip().replace(" ", "").upper()
        if not ibans or not isinstance(ibans[0], dict):
            ibans.insert(0, {"principale": True})
        ibans[0]["etichetta"] = str(payload.get("iban_etichetta") or ibans[0].get("etichetta") or "Conto Principale").strip()
        ibans[0]["banca"] = str(payload.get("iban_banca") or ibans[0].get("banca") or "").strip()
        ibans[0]["iban"] = iban_val
        ibans[0]["bic"] = str(payload.get("bic") or ibans[0].get("bic") or "").strip().upper()
        ibans[0]["principale"] = True

    canali = profilo.setdefault("canali_comunicazione", {})
    if "email_primaria" in payload or "email_secondaria" in payload:
        eo = canali.setdefault("email_ordinaria", {"tipo": "gmail_and_imap", "stato": "CONFIGURATO"})
        if "email_primaria" in payload:
            eo["indirizzo_primario"] = str(payload.get("email_primaria") or "").strip() or "[NON CONFIGURATO]"
        if "email_secondaria" in payload:
            eo["indirizzo_secondario"] = str(payload.get("email_secondaria") or "").strip() or "[NON CONFIGURATO]"
    if "pec_indirizzo" in payload:
        pec = canali.setdefault("pec", {})
        pv = str(payload.get("pec_indirizzo") or "").strip()
        pec["indirizzo"] = pv if pv else "[NON CONFIGURATO]"
        pec["stato"] = "CONFIGURATO" if pv else "[NON CONFIGURATO]"
    if "calendario_account" in payload:
        cal = canali.setdefault("calendario_primario", {"tipo": "google_calendar"})
        cv = str(payload.get("calendario_account") or "").strip()
        cal["account"] = cv if cv else "[NON CONFIGURATO]"
        cal["stato"] = "CONFIGURATO" if cv else "[NON CONFIGURATO]"

    eco = profilo.setdefault("ecosistema_software", {})
    if "gestionale" in payload:
        gv = str(payload.get("gestionale") or "").strip()
        eco["gestionale"] = gv if gv else "[NON CONFIGURATO]"
    if "crm" in payload:
        cv = str(payload.get("crm") or "").strip()
        eco["crm"] = cv if cv else "[NON CONFIGURATO]"

    _atomic_write_json(profilo_path, profilo)

    # Rigenera specchio Markdown PROFILO_AZIENDA.md (best-effort)
    if qb is not None and hasattr(qb, "generate_markdown"):
        try:
            md_path = profilo_path.parent / "PROFILO_AZIENDA.md"
            qb.generate_markdown(profilo, output_md_path=md_path, profile_path=profilo_path, user_root=user_root)
        except Exception as exc:
            sys.stderr.write(f"[settings_bridge] generate_markdown skipped: {exc}\n")

    # Cartella documenti di lavoro locale (local_machine.json -> paths.cartella_documenti_lavoro)
    if "work_dir" in payload:
        wd = str(payload.get("work_dir") or "").strip()
        lm = workspace_paths.load_local_machine_config(user_root=user_root)
        lm.pop("work_dir", None)
        lm.setdefault("paths", {})["cartella_documenti_lavoro"] = wd
        workspace_paths.save_local_machine_config(lm, user_root=user_root)

    comm_res: Optional[Dict[str, Any]] = None
    if "comm_register" in payload or "comm_title" in payload:
        comm_norm = comm_style.normalize_style(
            register=payload.get("comm_register", "default"),
            title=payload.get("comm_title", ""),
        )
        if (user_root / "AGENTS.md").is_file() or comm_norm["enabled"]:
            comm_res = comm_style.apply_communication_style(
                user_root,
                register=comm_norm["register"],
                title=comm_norm["title"],
            )
            if not comm_res.get("ok"):
                return {"ok": False, "error": comm_res.get("error") or "Impossibile salvare lo stile di comunicazione."}

    out_ok: Dict[str, Any] = {"ok": True, "message": "Profilo aziendale salvato."}
    if comm_res is not None:
        out_ok["communication_style"] = comm_res
    return out_ok


# ------------------------------------------------------------------------------
# Azione 8: manage_email_account
# ------------------------------------------------------------------------------
def action_manage_email_account(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "").strip().lower()

    if op == "test":
        alias = str(payload.get("alias") or "").strip()
        if not alias:
            return {"ok": False, "error": "Seleziona una casella da verificare."}
        email_tool = ENGINE_ROOT / "email_tool.py"
        if not email_tool.is_file():
            return {"ok": False, "error": "Strumento verifica email non trovato."}
        try:
            proc = subprocess.run(
                [sys.executable, str(email_tool), "doctor", alias],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                return {"ok": True, "message": f"Connessione riuscita per la casella '{alias}'."}
            raw_diag = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
            hint_line = ""
            for ln in reversed(raw_diag.splitlines()):
                t = ln.strip()
                if t and not t.startswith("{") and "password" not in t.lower() and "token" not in t.lower():
                    hint_line = t[:140]
                    break
            return {
                "ok": False,
                "error": f"Verifica non riuscita per '{alias}'. {hint_line or 'Controlla host, porta e password nel Vault.'}",
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "Timeout durante la verifica della casella email."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    profilo_path = _get_profilo_path(user_root)
    profilo = _read_json(profilo_path, default={})
    if not isinstance(profilo, dict):
        profilo = {}
    canali = profilo.setdefault("canali_comunicazione", {})
    accounts = list(canali.get("email_accounts") or [])

    if op == "toggle_watcher":
        alias = str(payload.get("alias") or "").strip()
        if not alias:
            return {"ok": False, "error": "Alias casella mancante."}
        enabled_val = bool(payload.get("monitor_in_watcher", True))
        found = False
        for a in accounts:
            if isinstance(a, dict) and str(a.get("alias") or "").strip() == alias:
                a["monitor_in_watcher"] = enabled_val
                found = True
                break
        if not found:
            return {"ok": False, "error": f"Casella '{alias}' non trovata."}
        canali["email_accounts"] = accounts
        _atomic_write_json(profilo_path, profilo)
        st_lbl = "attivate" if enabled_val else "disattivate"
        return {"ok": True, "message": f"Notifiche automatiche {st_lbl} per '{alias}'."}

    if op == "delete":
        alias = str(payload.get("alias") or "").strip()
        removed = next(
            (a for a in accounts if isinstance(a, dict) and str(a.get("alias") or "").strip() == alias),
            None,
        )
        new_accounts = [a for a in accounts if not (isinstance(a, dict) and str(a.get("alias") or "").strip() == alias)]
        if isinstance(removed, dict) and removed.get("is_default") and new_accounts:
            for a in new_accounts:
                if isinstance(a, dict) and str(a.get("stato") or "CONFIGURATO").upper() != "DISABILITATO":
                    a["is_default"] = True
                    break
        if isinstance(removed, dict) and removed.get("is_default_pec"):
            next_pec = next(
                (
                    a for a in new_accounts
                    if isinstance(a, dict)
                    and str(a.get("tipo") or "").strip().lower() == "pec"
                    and str(a.get("stato") or "CONFIGURATO").upper() != "DISABILITATO"
                ),
                None,
            )
            pec_sec = canali.setdefault("pec", {})
            if next_pec is not None:
                next_pec["is_default_pec"] = True
                pec_sec["indirizzo"] = str(next_pec.get("email") or "[NON CONFIGURATO]")
                pec_sec["provider"] = str(next_pec.get("provider") or "[NON CONFIGURATO]")
                pec_sec["account_key"] = str(next_pec.get("alias") or "[NON CONFIGURATO]")
                pec_sec["stato"] = "CONFIGURATO"
            elif str(pec_sec.get("account_key") or "").strip() == alias:
                pec_sec["indirizzo"] = "[NON CONFIGURATO]"
                pec_sec["provider"] = "[NON CONFIGURATO]"
                pec_sec["account_key"] = "[NON CONFIGURATO]"
                pec_sec["stato"] = "[NON CONFIGURATO]"
        canali["email_accounts"] = new_accounts
        _atomic_write_json(profilo_path, profilo)
        return {"ok": True, "message": f"Casella '{alias}' rimossa."}

    if op == "upsert":
        alias = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(payload.get("alias") or "").strip()).strip("_")
        email_addr = str(payload.get("email") or "").strip()
        if not alias or not email_addr:
            return {"ok": False, "error": "Alias e indirizzo email sono obbligatori."}
        existing_acc: Dict[str, Any] = {}
        for a in accounts:
            if isinstance(a, dict) and str(a.get("alias") or "").strip() == alias:
                existing_acc = dict(a)
                break
        merged_input = {**existing_acc, **{k: v for k, v in payload.items() if k != "password" and v is not None}}
        if not str(payload.get("drafts_folder") or "").strip() and existing_acc.get("drafts_folder"):
            merged_input["drafts_folder"] = existing_acc["drafts_folder"]
        if not str(payload.get("transport") or "").strip() and existing_acc.get("transport"):
            merged_input["transport"] = existing_acc["transport"]
        if "monitor_in_watcher" not in payload and "monitor_in_watcher" in existing_acc:
            merged_input["monitor_in_watcher"] = existing_acc["monitor_in_watcher"]
        sanitized = _sanitize_email_account(
            {
                **merged_input,
                "alias": alias,
                "email": email_addr,
                "stato": "CONFIGURATO",
            }
        )
        # Preserva eventuali campi extra non-segreti già presenti (es. username, password_env)
        record = {**existing_acc, **sanitized}
        record.pop("password", None)
        record.pop("smtp_password", None)

        if record["tipo"] == "pec":
            other_has_pec_def = any(
                isinstance(a, dict)
                and str(a.get("alias") or "").strip() != alias
                and str(a.get("tipo") or "").strip().lower() == "pec"
                and str(a.get("stato") or "CONFIGURATO").upper() != "DISABILITATO"
                and bool(a.get("is_default_pec"))
                for a in accounts
            )
            if record["is_default_pec"] or not other_has_pec_def:
                record["is_default_pec"] = True
                for a in accounts:
                    if isinstance(a, dict) and str(a.get("tipo") or "").strip().lower() == "pec":
                        a["is_default_pec"] = False
                pec_sec = canali.setdefault("pec", {})
                pec_sec["indirizzo"] = email_addr
                if record.get("provider"):
                    pec_sec["provider"] = record["provider"]
                pec_sec["account_key"] = alias
                pec_sec["stato"] = "CONFIGURATO"
            if record["is_default"]:
                for a in accounts:
                    if isinstance(a, dict):
                        a["is_default"] = False
            elif not accounts:
                record["is_default"] = True
        else:
            record["is_default_pec"] = False
            if record["is_default"] or not accounts:
                record["is_default"] = True
                for a in accounts:
                    if isinstance(a, dict) and str(a.get("tipo") or "standard").strip().lower() != "pec":
                        a["is_default"] = False

        replaced = False
        for i, a in enumerate(accounts):
            if isinstance(a, dict) and str(a.get("alias") or "").strip() == alias:
                accounts[i] = record
                replaced = True
                break
        if not replaced:
            accounts.append(record)
        canali["email_accounts"] = accounts
        _atomic_write_json(profilo_path, profilo)

        # Password opzionale -> salvata SOLO nel Vault cifrato, mai in profilo_azienda.json
        pwd = str(payload.get("password") or "")
        vault_msg = ""
        if pwd.strip():
            env_key = f"EMAIL_PASS_{alias.upper()}"
            v_res = action_vault_action(
                {
                    "user_root": str(user_root),
                    "op": "set_secret",
                    "name": env_key,
                    "value": pwd,
                }
            )
            if v_res.get("ok"):
                vault_msg = " Password salvata in modo cifrato."
            else:
                vault_msg = f" Casella salvata, ma password non salvata nel Vault ({v_res.get('error', 'errore')})."

        return {"ok": True, "message": f"Casella '{email_addr}' salvata.{vault_msg}"}

    return {"ok": False, "error": f"Operazione casella email non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 9: vault_action (zero esposizione valori in chiaro)
# ------------------------------------------------------------------------------
def action_vault_action(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "status").strip().lower()

    if op == "status":
        return {"ok": True, "vault": _build_vault_summary(user_root)}

    if op == "unlock":
        provided_pass = str(payload.get("passphrase") or "").strip()
        save_key_file = bool(payload.get("save_key_file", False))
        if not provided_pass:
            return {"ok": False, "error": "Inserisci la passphrase del Vault."}
        try:
            vault_path = cm.get_default_vault_path(user_root=user_root)
            if vault_path.is_file():
                data = cm.load_vault(vault_path, provided_pass)
            else:
                data = cm._empty_payload()
                cm.save_vault(vault_path, data, provided_pass, portable=True)
            cm._write_cache_with_mirror(data)
            if save_key_file:
                key_path = user_root / "config" / "secrets.key"
                key_path.parent.mkdir(parents=True, exist_ok=True)
                key_path.write_text(provided_pass + "\n", encoding="utf-8")
            return {
                "ok": True,
                "message": "Archivio credenziali sbloccato." + (" Chiave salvata su questo PC." if save_key_file else ""),
            }
        except Exception as exc:
            return {"ok": False, "error": cm._sanitize_error_message(str(exc), provided_pass)}

    if op == "set_secret":
        name = str(payload.get("name") or "").strip()
        value = str(payload.get("value") or "")
        provided_pass = str(payload.get("passphrase") or "").strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{1,80}$", name):
            return {"ok": False, "error": "Nome chiave non valido (usa solo lettere, numeri e underscore)."}
        if not value.strip():
            return {"ok": False, "error": "Il valore della credenziale non può essere vuoto."}

        try:
            vault_path = cm.get_default_vault_path(user_root=user_root)
            passphrase, _src = cm.resolve_passphrase_with_source(user_root=user_root, required=False)
            if not passphrase and provided_pass:
                passphrase = provided_pass
            if not passphrase:
                return {
                    "ok": False,
                    "error": "Chiave del Vault non presente su questo PC. Usa 'Sblocca per modifiche' inserendo la passphrase.",
                }
            if vault_path.is_file():
                data = cm.load_vault(vault_path, passphrase)
            else:
                data = cm._empty_payload()
            env_map = data.setdefault("env", {})
            env_map[name] = value
            cm.save_vault(vault_path, data, passphrase, portable=True)
            cm._write_cache_with_mirror(data)
            return {
                "ok": True,
                "name": name,
                "masked": cm._mask_secret_value(value),
                "message": f"Credenziale '{name}' salvata in modo cifrato.",
            }
        except Exception as exc:
            return {"ok": False, "error": cm._sanitize_error_message(str(exc), value)}

    if op == "remove_secret":
        name = str(payload.get("name") or "").strip()
        provided_pass = str(payload.get("passphrase") or "").strip()
        if not name:
            return {"ok": False, "error": "Nome chiave mancante."}
        try:
            vault_path = cm.get_default_vault_path(user_root=user_root)
            passphrase, _src = cm.resolve_passphrase_with_source(user_root=user_root, required=False)
            if not passphrase and provided_pass:
                passphrase = provided_pass
            if not passphrase or not vault_path.is_file():
                return {"ok": False, "error": "Vault non sbloccato in scrittura. Usa 'Sblocca per modifiche' prima di rimuovere una chiave."}
            data = cm.load_vault(vault_path, passphrase)
            env_map = data.get("env") if isinstance(data, dict) else None
            if isinstance(env_map, dict) and name in env_map:
                del env_map[name]
                cm.save_vault(vault_path, data, passphrase, portable=True)
                cm._write_cache_with_mirror(data)
                return {"ok": True, "message": f"Credenziale '{name}' rimossa."}
            return {"ok": False, "error": f"Credenziale '{name}' non trovata nel Vault."}
        except Exception as exc:
            return {"ok": False, "error": cm._sanitize_error_message(str(exc), provided_pass)}

    return {"ok": False, "error": f"Operazione Vault non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 10: watcher_action (proxy best-effort verso Centro Notifiche live)
# ------------------------------------------------------------------------------
def action_watcher_action(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "").strip().lower()
    ui_url = _resolve_watcher_ui_url(user_root)

    if not ui_url:
        return {
            "ok": False,
            "error": "Il servizio di monitoraggio notifiche non è al momento attivo.",
        }

    if op == "open_notifications_ui":
        if sys.platform == "win32":
            try:
                os.startfile(ui_url)  # type: ignore[attr-defined]
                return {"ok": True, "message": "Centro Notifiche aperto."}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": True, "ui_url": ui_url, "message": "Centro Notifiche attivo."}

    if op == "poll_now":
        ok, data, err = _http_json(f"{ui_url}/api/poll", method="POST", body={}, timeout=15.0)
        return {"ok": ok, "message": "Controllo completato." if ok else (err or "Controllo non riuscito.")}

    if op == "run_triage_now":
        ok, data, err = _http_json(f"{ui_url}/api/run-triage", method="POST", body={}, timeout=20.0)
        msg = (data.get("message") if isinstance(data, dict) else None) or ("Verifica email incerte avviata." if ok else err)
        return {"ok": ok, "message": msg}

    if op in ("sync_remote", "sync_keep"):
        ok, data, err = _http_json(
            f"{ui_url}/api/sync-remote",
            method="POST",
            body={},
            timeout=30.0,
        )
        msg = (data.get("message") if isinstance(data, dict) else None) or ("Sincronizzazione completata." if ok else err)
        return {"ok": ok, "message": msg}

    if op == "ack_all":
        ok, _data, err = _http_json(f"{ui_url}/api/ack", method="POST", body={"all": True, "source": "settings_app"}, timeout=5.0)
        return {"ok": ok, "message": "Tutte le notifiche segnate come lette." if ok else err}

    if op == "clear_remote_notifications":
        ok, _data, err = _http_json(f"{ui_url}/api/clear-remote-notifications", method="POST", body={}, timeout=5.0)
        return {"ok": ok, "message": "Avvisi dal telefono segnati come letti." if ok else err}

    return {"ok": False, "error": f"Azione watcher non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 5b: shift_relay (Staffetta Cloud Automations + Cloudflare KV Live)
# ------------------------------------------------------------------------------
def action_shift_relay(payload: Dict[str, Any]) -> Dict[str, Any]:
    op = str(payload.get("action") or payload.get("op") or "refresh").strip().lower()

    if op == "refresh":
        cf_live = _query_shift_relay_cf_live(timeout=5)
        primary = cf_live.get("primary") or {}
        handoff = cf_live.get("handoff") or {}
        active = bool(primary.get("active"))
        kv_ok = bool(primary.get("kv_configured"))
        if not kv_ok:
            msg = "Collegamento cloud non configurato sul profilo corrente."
        elif active:
            msg = "Assistente Telegram attivo in Cloud."
        else:
            msg = "Assistente Telegram in pausa / fuori orario."
        return {
            "ok": True,
            "active": active,
            "kv_configured": kv_ok,
            "handoff_pending": bool(handoff.get("active")),
            "message": msg,
        }

    if op == "request_stop":
        et = _load_email_tool_module()
        if et is None or not hasattr(et, "bridge_presence_status") or not hasattr(et, "bridge_presence_heartbeat"):
            return {"ok": False, "error": "Modulo di collegamento cloud non disponibile."}
        try:
            st = et.bridge_presence_status(owner="tg_shift_relay", timeout=5)
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile verificare lo stato cloud: {exc}"}
        if not isinstance(st, dict) or not st.get("kv_configured"):
            return {"ok": False, "error": "Collegamento cloud non configurato sul profilo corrente."}
        if not st.get("active"):
            return {
                "ok": True,
                "already_stopped": True,
                "message": "Nessun turno cloud attivo al momento.",
            }
        try:
            hb = et.bridge_presence_heartbeat(
                owner="tg_shift_handoff",
                ttl_sec=60,
                meta={"requester_shift_id": f"manual_stop_{int(time.time())}", "requested_at": int(time.time())},
                timeout=5,
            )
        except Exception as exc:
            return {"ok": False, "error": f"Errore invio segnale di chiusura: {exc}"}
        if not isinstance(hb, dict) or not hb.get("ok"):
            return {"ok": False, "error": str((hb or {}).get("error") or "Impossibile inviare il segnale di chiusura.")}
        return {
            "ok": True,
            "stop_requested": True,
            "message": "Segnale di chiusura inviato: il turno attivo si fermerà in modo pulito entro 15–20 secondi.",
        }

    if op == "save_schedule":
        preset = str(payload.get("preset") or "").strip()
        if preset not in SHIFT_RELAY_PRESETS:
            return {"ok": False, "error": f"Fascia oraria non valida: {preset}"}
        p_obj = SHIFT_RELAY_PRESETS[preset]
        user_root = _resolve_user_root(payload)
        prof_path = _get_profilo_path(user_root)
        profilo = _read_json(prof_path, default={})
        if not isinstance(profilo, dict):
            profilo = {}
        canali = profilo.setdefault("canali_comunicazione", {})
        if not isinstance(canali, dict):
            canali = {}
            profilo["canali_comunicazione"] = canali
        tg_cfg = canali.setdefault("telegram", {})
        if not isinstance(tg_cfg, dict):
            tg_cfg = {}
            canali["telegram"] = tg_cfg
        tg_cfg["shift_relay"] = {
            "preset": preset,
            "slot_hours": p_obj["slot_hours"],
            "daily_end_time": p_obj["daily_end_time"],
            "automation_hours": p_obj["automation_hours"],
            "updated_at": int(time.time()),
        }
        _atomic_write_json(prof_path, profilo)
        return {
            "ok": True,
            "preset": preset,
            "slot_hours": p_obj["slot_hours"],
            "daily_end_time": p_obj["daily_end_time"],
            "coverage_label": p_obj["coverage_label"],
            "prompt_template": _build_shift_relay_prompt(p_obj["slot_hours"]),
            "message": f"Fascia oraria salvata ({p_obj['coverage_label']}). Ricorda di aggiornare il prompt nelle automazioni Cloud.",
        }

    if op == "cleanup_legacy":
        cfg_path = _get_keepalive_config_path(payload)
        cur = dict(ka.DEFAULT_CONFIG)
        existing = _read_json(cfg_path, default={})
        if isinstance(existing, dict):
            cur.update({k: v for k, v in existing.items() if v is not None})
        cur["enabled"] = False
        _atomic_write_json(cfg_path, cur)
        if (
            sys.platform == "win32"
            and not payload.get("_skip_system_hooks")
            and not payload.get("_skip_process_check")
        ):
            _remove_keepalive_startup_windows()
            _stop_keepalive_ahk_windows()
        return {
            "ok": True,
            "message": "Vecchio timer locale su Windows disattivato e rimosso dall'avvio automatico.",
        }

    return {"ok": False, "error": f"Azione staffetta cloud non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 11: manage_mailing_lists (Newsletter & Disiscrizioni)
# ------------------------------------------------------------------------------
def _build_mailing_lists_summary(user_root: Path) -> Dict[str, Any]:
    try:
        import mailing_list_manager as mlm  # type: ignore

        cfg = mlm.load_config(user_root)
        store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=user_root))
        return {
            "enabled": bool(cfg.get("enabled", True)),
            "config": cfg,
            "stats": store.get_stats(),
            "pending_lists": store.get_pending_for_digest(limit=80),
            "persistent_lists": store.get_persistent_lists(limit=80),
            "history_lists": store.list_all(limit=120),
            "db_path": str(store.db_path),
        }
    except Exception as exc:
        return {
            "enabled": True,
            "config": {},
            "stats": {},
            "pending_lists": [],
            "persistent_lists": [],
            "history_lists": [],
            "error": str(exc),
        }


def action_manage_mailing_lists(payload: Dict[str, Any]) -> Dict[str, Any]:
    import mailing_list_manager as mlm  # type: ignore

    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "").strip().lower()
    cfg = mlm.load_config(user_root)
    store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=user_root))

    if op == "save_settings":
        for k in (
            "enabled",
            "notify_on_telegram",
            "daily_digest_time",
            "grace_period_days",
            "max_attempts",
            "persistent_action",
            "cleanup_old_emails_default",
            "gdpr_notice_enabled",
            "allow_mailto_unsubscribe",
            "use_browser_fallback",
        ):
            if k in payload and payload[k] is not None:
                cfg[k] = payload[k]
        mlm.save_config(user_root, cfg)
        return {"ok": True, "message": "Impostazioni newsletter salvate.", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "add_whitelist":
        pat = str(payload.get("pattern") or "").strip().lower()
        lbl = str(payload.get("label") or pat).strip()
        if not pat or ("@" not in pat and "." not in pat):
            return {"ok": False, "error": "Inserisci un indirizzo email o un dominio valido (es. @azienda.it)."}
        wl = list(cfg.get("whitelist") or [])
        if not any(str(w.get("pattern") or "").lower() == pat for w in wl):
            wl.append({"pattern": pat, "label": lbl, "added_at": mlm._now_iso(), "source": "manual"})
            cfg["whitelist"] = wl
            mlm.save_config(user_root, cfg)
        return {"ok": True, "message": f"Aggiunto alle liste approvate: {pat}", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "remove_whitelist":
        pat = str(payload.get("pattern") or "").strip().lower()
        cfg["whitelist"] = [w for w in (cfg.get("whitelist") or []) if str(w.get("pattern") or "").lower() != pat]
        mlm.save_config(user_root, cfg)
        return {"ok": True, "message": f"Rimosso dalle liste approvate: {pat}", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "add_alt_email":
        em = mlm._normalize_email(payload.get("email"))
        if not em:
            return {"ok": False, "error": "Inserisci un indirizzo email valido."}
        alts = list(cfg.get("alternative_emails") or [])
        if not any(str(a.get("email") or "").lower() == em for a in alts):
            alts.append({
                "email": em,
                "status": "confirmed",
                "detected_from": "manual",
                "added_at": mlm._now_iso(),
                "last_seen_at": mlm._now_iso(),
            })
            cfg["alternative_emails"] = alts
        cfg["ignored_alternative_emails"] = [x for x in (cfg.get("ignored_alternative_emails") or []) if x != em]
        mlm.save_config(user_root, cfg)
        return {"ok": True, "message": f"Email alternativa aggiunta: {em}", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "confirm_alt_email":
        em = mlm._normalize_email(payload.get("email"))
        for a in cfg.get("alternative_emails") or []:
            if str(a.get("email") or "").lower() == em:
                a["status"] = "confirmed"
        mlm.save_config(user_root, cfg)
        return {"ok": True, "message": f"Email alternativa confermata: {em}", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "remove_alt_email":
        em = mlm._normalize_email(payload.get("email"))
        cfg["alternative_emails"] = [a for a in (cfg.get("alternative_emails") or []) if str(a.get("email") or "").lower() != em]
        ign = list(cfg.get("ignored_alternative_emails") or [])
        if em and em not in ign:
            ign.append(em)
            cfg["ignored_alternative_emails"] = ign
        mlm.save_config(user_root, cfg)
        return {"ok": True, "message": f"Email alternativa rimossa: {em}", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "scan_recent":
        days = int(payload.get("days") or 30)
        res = mlm.scan_recent_emails(user_root, days=days)
        res["mailing_lists"] = _build_mailing_lists_summary(user_root)
        return res

    if op == "trigger_digest_now":
        ui_url = _resolve_watcher_ui_url(user_root)
        if ui_url:
            ok, data, err = _http_json(f"{ui_url}/api/mailing-lists/trigger-digest", method="POST", body={}, timeout=15.0)
            msg = (data.get("message") if isinstance(data, dict) else None) or (err or "Riepilogo aggiornato.")
            return {"ok": ok, "message": msg, "mailing_lists": _build_mailing_lists_summary(user_root)}
        pending = store.get_pending_for_digest(limit=80)
        return {
            "ok": True,
            "pending_count": len(pending),
            "message": f"Ci sono {len(pending)} newsletter in attesa di revisione.",
            "mailing_lists": _build_mailing_lists_summary(user_root),
        }

    if op == "set_list_status":
        lid = int(payload.get("id") or 0)
        new_st = str(payload.get("status") or "").strip().lower()
        auto_spam = payload.get("auto_spam_move")
        reset_att = bool(payload.get("reset_attempts", False))
        if lid <= 0 or not new_st:
            return {"ok": False, "error": "Parametri mancanti."}
        rec = store.set_status(
            lid,
            new_st,
            auto_spam_move=(bool(auto_spam) if auto_spam is not None else None),
            reset_attempts=reset_att,
        )
        if rec and new_st == "whitelisted":
            pat = str(rec.get("sender_email") or "").lower()
            if pat and not any(str(w.get("pattern") or "").lower() == pat for w in cfg.get("whitelist") or []):
                cfg.setdefault("whitelist", []).append({
                    "pattern": pat,
                    "label": str(rec.get("sender_name") or pat),
                    "added_at": mlm._now_iso(),
                    "source": "settings",
                })
                mlm.save_config(user_root, cfg)
        return {"ok": rec is not None, "message": "Stato lista aggiornato.", "mailing_lists": _build_mailing_lists_summary(user_root)}

    if op == "prepare_gdpr_draft":
        lid = int(payload.get("id") or 0)
        res = mlm.prepare_gdpr_draft(user_root, lid)
        res["mailing_lists"] = _build_mailing_lists_summary(user_root)
        return res

    if op == "open_unsubscribe_url":
        lid = int(payload.get("id") or 0)
        rec = store.get_by_id(lid)
        ok_u, url, err_msg = mlm.resolve_safe_unsubscribe_url(rec)
        if not ok_u:
            return {"ok": False, "error": err_msg}
        if not bool(payload.get("dry_run", False)):
            if sys.platform == "win32":
                try:
                    os.startfile(url)  # type: ignore[attr-defined]
                except Exception:
                    webbrowser.open(url)
            else:
                webbrowser.open(url)
        return {"ok": True, "url": url, "message": "Pagina di disiscrizione aperta nel browser."}

    if op == "mark_manual_unsubscribed":
        lid = int(payload.get("id") or 0)
        rec = store.get_by_id(lid)
        if not rec:
            return {"ok": False, "error": "Newsletter non trovata."}
        primary_em = str(rec.get("primary_email") or "").strip()
        alt_ems = [str(a).strip() for a in (rec.get("associated_alt_emails") or []) if str(a).strip()]
        emails_used = list(dict.fromkeys([e for e in [primary_em, *alt_ems] if e]))
        store.record_attempt(
            lid,
            method="manual_browser",
            outcome="success",
            emails_used=emails_used,
            target_url=str(rec.get("unsubscribe_url") or ""),
            detail="Disiscrizione completata manualmente dall'utente.",
            grace_period_days=int(cfg.get("grace_period_days") or 4),
            max_attempts=int(cfg.get("max_attempts") or 3),
        )
        return {
            "ok": True,
            "message": "Newsletter segnata come disiscritta.",
            "mailing_lists": _build_mailing_lists_summary(user_root),
        }

    return {"ok": False, "error": f"Operazione non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 12: manage_antispam (Anti-Spam, Blacklist & Registro Spam)
# ------------------------------------------------------------------------------
def _build_antispam_summary(user_root: Path) -> Dict[str, Any]:
    try:
        watcher_dir = str(resolve_engine_root() / "tools" / "watcher")
        if watcher_dir not in sys.path:
            sys.path.insert(0, watcher_dir)
        import spam_blacklist  # type: ignore
        from state_store import WatcherStateStore  # type: ignore

        blk_data = spam_blacklist.load_blacklist_data(user_root)
        entries = list(blk_data.get("entries") or [])
        whitelist = list(blk_data.get("whitelist") or [])
        settings = dict(blk_data.get("settings") or spam_blacklist.DEFAULT_BLACKLIST_SETTINGS)

        quarantine: List[Dict[str, Any]] = []
        state_db = workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_state.sqlite"
        if state_db.is_file():
            try:
                st = WatcherStateStore(state_db)
                quarantine = st.list_spam_quarantine(limit=60, include_restored=True)
            except Exception:
                quarantine = []

        total_hits = sum(int(e.get("blocked_count") or 0) for e in entries)
        total_moved = sum(1 for q in quarantine if q.get("moved_ok"))
        total_restored = sum(1 for q in quarantine if q.get("restored_at"))
        return {
            "settings": settings,
            "entries": entries,
            "whitelist": whitelist,
            "quarantine": quarantine,
            "stats": {
                "total_blocked_senders": len(entries),
                "total_hits": total_hits,
                "total_moved_spam": total_moved,
                "total_restored": total_restored,
            },
        }
    except Exception as exc:
        return {
            "settings": {},
            "entries": [],
            "whitelist": [],
            "quarantine": [],
            "stats": {},
            "error": str(exc),
        }


def action_manage_antispam(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    watcher_dir = str(resolve_engine_root() / "tools" / "watcher")
    if watcher_dir not in sys.path:
        sys.path.insert(0, watcher_dir)
    import spam_blacklist  # type: ignore
    from state_store import WatcherStateStore  # type: ignore

    op = str(payload.get("op") or "").strip().lower()
    if op == "save_settings":
        patch = {
            k: bool(payload[k])
            for k in spam_blacklist.DEFAULT_BLACKLIST_SETTINGS
            if k in payload and payload[k] is not None
        }
        spam_blacklist.save_blacklist_settings(user_root, patch)
        return {
            "ok": True,
            "message": "Impostazioni Anti-Spam salvate.",
            "antispam": _build_antispam_summary(user_root),
        }

    if op == "add_blacklist":
        pat = str(payload.get("pattern") or "").strip()
        scope = str(payload.get("scope") or "").strip().lower() or None
        reason = str(payload.get("reason") or "Aggiunto manualmente").strip()
        rules_raw = _read_json(_get_rules_path(user_root), {}) or {}
        own_domains = ((rules_raw.get("email") or {}).get("own_domains") or []) if isinstance(rules_raw, dict) else []
        res = spam_blacklist.add_blacklist_entry(
            user_root,
            pat,
            source="manual",
            reason=reason,
            scope=scope,
            own_domains=own_domains,
        )
        msg = f"Bloccato: {res.get('pattern') or pat}" if res.get("ok") else str(res.get("error") or "Impossibile aggiungere.")
        return {"ok": bool(res.get("ok")), "message": msg, "error": res.get("error"), "antispam": _build_antispam_summary(user_root)}

    if op == "remove_blacklist":
        key = str(payload.get("id") or payload.get("pattern") or "").strip()
        also_wl = bool(payload.get("also_whitelist"))
        res = spam_blacklist.remove_blacklist_entry(user_root, key, also_whitelist=also_wl)
        msg = "Mittente sbloccato e protetto in Whitelist." if (res.get("ok") and also_wl) else ("Rimosso dalla Blacklist." if res.get("ok") else str(res.get("error") or "Errore."))
        return {"ok": bool(res.get("ok")), "message": msg, "error": res.get("error"), "antispam": _build_antispam_summary(user_root)}

    if op == "add_whitelist":
        pat = str(payload.get("pattern") or "").strip()
        note = str(payload.get("note") or "").strip()
        res = spam_blacklist.add_whitelist_entry(user_root, pat, note=note)
        msg = f"Protetto in Whitelist: {res.get('pattern') or pat}" if res.get("ok") else str(res.get("error") or "Errore.")
        return {"ok": bool(res.get("ok")), "message": msg, "error": res.get("error"), "antispam": _build_antispam_summary(user_root)}

    if op == "remove_whitelist":
        pat = str(payload.get("pattern") or "").strip()
        res = spam_blacklist.remove_whitelist_entry(user_root, pat)
        msg = "Rimosso dalla Whitelist." if res.get("ok") else str(res.get("error") or "Errore.")
        return {"ok": bool(res.get("ok")), "message": msg, "error": res.get("error"), "antispam": _build_antispam_summary(user_root)}

    if op == "restore_email":
        entry_id = int(payload.get("id") or 0)
        also_wl = bool(payload.get("also_whitelist", True))
        state_db = workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_state.sqlite"
        if not state_db.is_file():
            return {"ok": False, "error": "Registro Spam non disponibile.", "antispam": _build_antispam_summary(user_root)}
        st = WatcherStateStore(state_db)
        row = st.get_spam_quarantine(entry_id)
        if not row:
            return {"ok": False, "error": "Email non trovata nel registro.", "antispam": _build_antispam_summary(user_root)}
        et = _load_email_tool_module()
        rs_res = et.restore_message_from_spam(
            message_id=str(row.get("message_id") or ""),
            uid=str(row.get("uid") or ""),
            source_folder=str(row.get("target_folder") or ""),
            target_folder=str(row.get("folder") or "INBOX"),
            account=str(row.get("account") or "").strip() or None,
            subject=str(row.get("subject") or ""),
            sender=str(row.get("sender") or ""),
        )
        if rs_res.get("ok"):
            st.mark_spam_quarantine_restored(entry_id)
        else:
            st.mark_spam_quarantine_restored(entry_id, error=str(rs_res.get("error") or ""))
        if also_wl:
            if row.get("blacklist_pattern"):
                spam_blacklist.remove_blacklist_entry(user_root, str(row["blacklist_pattern"]), also_whitelist=True)
            elif row.get("sender"):
                spam_blacklist.add_whitelist_entry(user_root, str(row["sender"]), note="Ripristinato da Spam")
        msg = (
            "Email ripristinata in Posta in Arrivo e mittente protetto."
            if rs_res.get("ok")
            else str(rs_res.get("error") or "Impossibile ripristinare l'email.")
        )
        return {"ok": bool(rs_res.get("ok")), "message": msg, "error": rs_res.get("error"), "antispam": _build_antispam_summary(user_root)}

    return {"ok": False, "error": f"Operazione non supportata: {op}"}


def action_save_computer_use(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "").strip().lower()
    cfg_path = _get_overlay_pos_path(user_root)

    if op == "toggle_corner":
        cid = str(payload.get("corner_id") or "").strip()
        if cid not in _CU_CORNER_IDS:
            return {"ok": False, "error": "Posizione pulsante non valida."}
        next_vis = bool(payload.get("visible"))
        cmap = _read_overlay_pos_map(user_root)
        cmap[cid]["visible"] = next_vis
        if not any(v.get("visible") for v in cmap.values()):
            return {
                "ok": False,
                "error": "Almeno un pulsante ARRESTA deve restare attivo.",
                "computer_use": _build_computer_use_summary(user_root),
            }
        _atomic_write_json(cfg_path, cmap)
        return {
            "ok": True,
            "message": "Pulsanti ARRESTA aggiornati.",
            "computer_use": _build_computer_use_summary(user_root),
        }

    if op == "reset_positions":
        defaults = {cid: {"visible": _CU_DEFAULT_CORNERS[cid]} for cid in _CU_CORNER_IDS}
        _atomic_write_json(cfg_path, defaults)
        return {
            "ok": True,
            "message": "Posizioni predefinite dei pulsanti ripristinate.",
            "computer_use": _build_computer_use_summary(user_root),
        }

    return {"ok": False, "error": f"Operazione non supportata: {op}"}


def action_save_send_policy(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "").strip().lower()

    if op == "set_channel":
        ch = str(payload.get("channel") or "").strip()
        if not ch:
            return {"ok": False, "error": "Canale mancante."}
        req = bool(payload.get("require_confirmation", True))
        try:
            res = spm.set_channel_confirmation(ch, req, user_root=user_root)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        label = res.get("label") or ch
        msg = (
            f"Conferma prima dell'invio attivata per {label}."
            if req
            else f"Invio diretto attivato per {label}."
        )
        return {
            "ok": True,
            "message": msg,
            "send_policy": spm.build_settings_summary(user_root=user_root),
        }

    if op == "reset_defaults":
        summary = spm.reset_all_confirmations(user_root=user_root)
        return {
            "ok": True,
            "message": "Conferma prima dell'invio ripristinata su tutti i canali.",
            "send_policy": summary,
        }

    return {"ok": False, "error": f"Operazione non supportata: {op}"}


# ------------------------------------------------------------------------------
# Dispatcher CLI
# ------------------------------------------------------------------------------
# ------------------------------------------------------------------------------
# Azione 15: remote_support_action (Assistenza Remota — Cliente)
# ------------------------------------------------------------------------------
def _rs_shared_temp_dir() -> Path:
    if sys.platform == "win32":
        for var in ("TEMP", "TMP"):
            val = str(os.environ.get(var) or "").strip()
            if val:
                p = Path(val)
                if p.is_dir():
                    return p
        local_app = str(os.environ.get("LOCALAPPDATA") or "").strip()
        if local_app:
            p = Path(local_app) / "Temp"
            if p.is_dir():
                return p
    return Path(tempfile.gettempdir())


def _rs_state_file() -> Path:
    return _rs_shared_temp_dir() / "backoffice_remote_support_state.json"


def _rs_candidate_state_files() -> List[Path]:
    primary = _rs_state_file()
    candidates = [primary]
    alt = Path(tempfile.gettempdir()) / "backoffice_remote_support_state.json"
    try:
        if os.path.normcase(str(alt)) != os.path.normcase(str(primary)):
            candidates.append(alt)
    except Exception:
        if alt != primary:
            candidates.append(alt)
    return candidates


def _rs_desktop_shortcut_path() -> Path:
    return Path.home() / "Desktop" / "Assistenza Remota Back-Office.lnk"


def _rs_pid_alive(pid: Any) -> bool:
    try:
        pid_int = int(pid)
    except Exception:
        return False
    if pid_int <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid_int, 0)
        return True
    except OSError:
        return False


def _get_remote_support_status(probe: bool = False) -> Dict[str, Any]:
    shortcut_exists = _rs_desktop_shortcut_path().is_file()
    base_idle: Dict[str, Any] = {
        "running": False,
        "active": False,
        "status": "idle",
        "connectionState": "idle",
        "consecutiveErrors": 0,
        "lastPollOkAt": None,
        "lastPollError": None,
        "relayReachable": None,
        "code": None,
        "mode": "read_only",
        "startedAt": None,
        "expiresAt": None,
        "hostname": os.environ.get("COMPUTERNAME") or "",
        "username": os.environ.get("USERNAME") or "",
        "commandCount": 0,
        "events": [],
        "lastError": None,
        "controlPort": None,
        "headless": False,
        "desktopShortcutExists": shortcut_exists,
    }
    state_path: Optional[Path] = None
    raw_state: Any = None
    for cand in _rs_candidate_state_files():
        loaded = _read_json(cand, None)
        if isinstance(loaded, dict):
            state_path = cand
            raw_state = loaded
            break
    if state_path is None or not isinstance(raw_state, dict):
        if probe:
            try:
                req = urllib.request.Request(
                    "https://backoffice-remote-support.sgaia.workers.dev/health",
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=3.5) as resp:
                    if 200 <= getattr(resp, "status", 200) < 300:
                        base_idle["relayReachable"] = True
                    else:
                        base_idle["relayReachable"] = False
                        base_idle["connectionState"] = "offline"
                        base_idle["lastError"] = "Connessione Internet assente o server di assistenza non raggiungibile. Verifica il Wi-Fi."
            except Exception:
                base_idle["relayReachable"] = False
                base_idle["connectionState"] = "offline"
                base_idle["lastError"] = "Connessione Internet assente o server di assistenza non raggiungibile. Verifica il Wi-Fi."
        return base_idle

    pid = raw_state.get("pid")
    port = raw_state.get("controlPort")
    if not _rs_pid_alive(pid) or not port:
        try:
            if state_path.exists():
                state_path.unlink()
        except Exception:
            pass
        if probe:
            try:
                req = urllib.request.Request(
                    "https://backoffice-remote-support.sgaia.workers.dev/health",
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=3.5) as resp:
                    base_idle["relayReachable"] = 200 <= getattr(resp, "status", 200) < 300
            except Exception:
                base_idle["relayReachable"] = False
                base_idle["connectionState"] = "offline"
                base_idle["lastError"] = "Connessione Internet assente o server di assistenza non raggiungibile. Verifica il Wi-Fi."
        return base_idle

    try:
        suffix = "?probe=1" if probe else ""
        timeout_sec = 5.0 if probe else 2.0
        req = urllib.request.Request(f"http://127.0.0.1:{int(port)}/api/status{suffix}", method="GET")
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict):
            conn_state = str(data.get("connectionState") or ("online" if data.get("active") else "idle"))
            probe_obj = data.get("probe") if isinstance(data.get("probe"), dict) else None
            relay_reachable = (
                bool(probe_obj.get("reachable"))
                if probe_obj is not None and "reachable" in probe_obj
                else (conn_state == "online" if data.get("active") else None)
            )
            return {
                "running": True,
                "active": bool(data.get("active") or data.get("status") == "connected"),
                "status": str(data.get("status") or "idle"),
                "connectionState": conn_state,
                "consecutiveErrors": int(data.get("consecutiveErrors") or 0),
                "lastPollOkAt": data.get("lastPollOkAt"),
                "lastPollError": data.get("lastPollError"),
                "relayReachable": relay_reachable,
                "code": data.get("code"),
                "mode": str(data.get("mode") or "read_only"),
                "startedAt": data.get("startedAt"),
                "expiresAt": data.get("expiresAt"),
                "hostname": data.get("hostname") or base_idle["hostname"],
                "username": data.get("username") or base_idle["username"],
                "commandCount": int(data.get("commandCount") or 0),
                "events": data.get("events") if isinstance(data.get("events"), list) else [],
                "lastError": data.get("lastError"),
                "controlPort": int(port),
                "headless": bool(data.get("headless")),
                "desktopShortcutExists": shortcut_exists,
            }
    except Exception:
        pass

    return base_idle


def _resolve_rs_node_exe() -> Optional[str]:
    node_candidates = [
        Path(os.environ.get("ProgramFiles", "")) / "nodejs" / "node.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs" / "node.exe",
    ]
    nvm_dir = os.environ.get("NVM_SYMLINK", "").strip()
    if nvm_dir:
        node_candidates.append(Path(nvm_dir) / "node.exe")
    node_exe = next((str(c) for c in node_candidates if str(c) and c.is_file()), None)
    if not node_exe:
        node_exe = shutil.which("node.exe") or shutil.which("node")
    return node_exe


def action_remote_support(payload: Dict[str, Any]) -> Dict[str, Any]:
    op = str(payload.get("op") or "status").strip().lower()

    if op == "status":
        do_probe = bool(payload.get("probe"))
        st = _get_remote_support_status(probe=do_probe)
        res: Dict[str, Any] = {"ok": True, "remote_support": st}
        if do_probe:
            conn_state = str(st.get("connectionState") or "idle")
            if st.get("relayReachable") is False or conn_state == "offline":
                res["warning"] = st.get("lastPollError") or st.get("lastError") or (
                    "Connessione Internet assente o server di assistenza non raggiungibile. Verifica il Wi-Fi."
                )
            elif conn_state == "reconnecting":
                res["warning"] = st.get("lastPollError") or (
                    "Connessione temporaneamente interrotta, tentativo di riconnessione in corso…"
                )
            elif st.get("active"):
                res["message"] = "Connessione di assistenza attiva e raggiungibile."
            else:
                res["message"] = "Nessuna sessione attiva. Rete pronta."
        return res

    if op == "start":
        mode = str(payload.get("mode") or "read_only").strip().lower()
        if mode not in ("read_only", "full"):
            mode = "read_only"

        cur = _get_remote_support_status()
        if cur.get("active") and cur.get("code"):
            if str(cur.get("mode") or "read_only").strip().lower() == mode:
                return {
                    "ok": True,
                    "message": "Sessione di assistenza già attiva.",
                    "remote_support": cur,
                }
            action_remote_support({"op": "stop"})

        gui_server = ENGINE_ROOT / "tools" / "remote_support" / "gui_server.mjs"
        if not gui_server.is_file():
            return {"ok": False, "error": "Modulo Assistenza Remota non trovato."}

        node_exe = _resolve_rs_node_exe()
        if not node_exe:
            return {"ok": False, "error": "Node.js non trovato. Verifica che Node.js sia installato."}
        creationflags = 0
        if sys.platform == "win32":
            creationflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        try:
            subprocess.Popen(
                [node_exe, str(gui_server), "--headless", "--auto-start", "--mode", mode],
                cwd=str(ENGINE_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
                close_fds=True,
            )
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile avviare il servizio di assistenza: {exc}"}

        deadline = time.time() + 10.0
        latest = _get_remote_support_status()
        while time.time() < deadline:
            time.sleep(0.35)
            latest = _get_remote_support_status()
            if latest.get("active") and latest.get("code"):
                return {
                    "ok": True,
                    "message": "Sessione di assistenza avviata.",
                    "remote_support": latest,
                }
            if latest.get("status") == "error" and latest.get("lastError"):
                return {
                    "ok": False,
                    "error": str(latest.get("lastError")),
                    "remote_support": latest,
                }

        return {
            "ok": False,
            "error": "Timeout durante l'apertura della sessione di assistenza. Riprova tra qualche secondo.",
            "remote_support": latest,
        }

    if op == "stop":
        for state_path in _rs_candidate_state_files():
            raw_state = _read_json(state_path, None)
            if isinstance(raw_state, dict):
                port = raw_state.get("controlPort")
                token = raw_state.get("controlToken") or ""
                pid = raw_state.get("pid")
                if port and token:
                    try:
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{int(port)}/api/stop",
                            data=b"{}",
                            method="POST",
                            headers={
                                "Content-Type": "application/json",
                                "X-Control-Token": str(token),
                            },
                        )
                        with urllib.request.urlopen(req, timeout=4.0) as resp:
                            resp.read()
                    except Exception:
                        pass
                # Attendi chiusura pulita fino a 2.5s
                deadline = time.time() + 2.5
                while time.time() < deadline and _rs_pid_alive(pid):
                    time.sleep(0.2)
                if _rs_pid_alive(pid) and raw_state.get("headless"):
                    try:
                        if sys.platform == "win32":
                            subprocess.run(
                                ["taskkill", "/PID", str(int(pid)), "/F"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                timeout=4,
                            )
                        else:
                            os.kill(int(pid), 15)
                    except Exception:
                        pass
                if not _rs_pid_alive(pid):
                    try:
                        if state_path.exists():
                            state_path.unlink()
                    except Exception:
                        pass

        return {
            "ok": True,
            "message": "Sessione di assistenza disconnessa.",
            "remote_support": _get_remote_support_status(),
        }

    if op == "open_window":
        if sys.platform != "win32":
            return {"ok": False, "error": "Finestra desktop disponibile solo su Windows."}
        gui_script = ENGINE_ROOT / "tools" / "remote_support" / "gui_server.mjs"
        if not gui_script.is_file():
            return {"ok": False, "error": "Script finestra Assistenza Remota non trovato."}
        node_exe = _resolve_rs_node_exe()
        if not node_exe:
            return {"ok": False, "error": "Node.js non trovato. Verifica che Node.js sia installato."}
        try:
            cflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                [node_exe, str(gui_script)],
                cwd=str(gui_script.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=cflags,
            )
            return {
                "ok": True,
                "message": "Finestra Assistenza Remota aperta.",
                "remote_support": _get_remote_support_status(),
            }
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile aprire la finestra: {exc}"}

    if op == "create_shortcut":
        if sys.platform != "win32":
            return {"ok": False, "error": "Collegamento Desktop disponibile solo su Windows."}
        ps_script = ENGINE_ROOT / "tools" / "remote_support" / "crea_collegamento_desktop.ps1"
        if not ps_script.is_file():
            return {"ok": False, "error": "Script collegamento Desktop non trovato."}
        try:
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ps_script),
                    "-Json",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            out = (proc.stdout or "").strip()
            res_obj = json.loads(out) if out else {}
            if proc.returncode == 0 and res_obj.get("ok"):
                return {
                    "ok": True,
                    "message": "Collegamento creato sul Desktop.",
                    "remote_support": _get_remote_support_status(),
                }
            return {
                "ok": False,
                "error": res_obj.get("error") or (proc.stderr or "").strip() or "Impossibile creare il collegamento.",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Errore creazione collegamento: {exc}"}

    return {"ok": False, "error": f"Operazione non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 16: installer_export (Solo Manutentore — Copia Installer su USB/Cartella)
# ------------------------------------------------------------------------------
_INSTALLER_PKG_SLOTS: Tuple[Tuple[str, str], ...] = (
    ("git", "Git"),
    ("python", "Python 3.12"),
    ("node", "Node.js LTS"),
    ("ahk", "AutoHotkey v2"),
    ("chrome", "Google Chrome"),
    ("gdrive", "Google Drive"),
    ("antigravity", "Antigravity 2.0"),
    ("node_portable", "Node.js portabile (Bootstrap)"),
)
_INSTALLER_SKIP_NAMES = {".ds_store", "thumbs.db", "desktop.ini", "optimizer_seed.json"}
_INSTALLER_SKIP_EXTS = {".tmp", ".bak"}


def _is_maintainer_environment(user_root: Path) -> bool:
    """True SOLO sull'ambiente Manutentore (mai sui PC cliente/mirror pubblico)."""
    has_engine_markers = (
        (ENGINE_ROOT / "Manutentore").is_dir()
        and (ENGINE_ROOT / "Business_Plan_Agevolatore.md").is_file()
        and (ENGINE_ROOT / ".agents" / "plugins" / "remote-support").is_dir()
    )
    if not has_engine_markers:
        return False

    head_file = ENGINE_ROOT / ".git" / "HEAD"
    on_main_branch = False
    if head_file.is_file():
        try:
            head_txt = head_file.read_text(encoding="utf-8", errors="ignore").strip()
            on_main_branch = head_txt == "ref: refs/heads/main"
        except Exception:
            pass

    user_meta = _read_json(user_root / ".backoffice-user.json", default={})
    profile_slug = str(user_meta.get("profile") or "").strip().lower() if isinstance(user_meta, dict) else ""

    if profile_slug == "sergon" or on_main_branch:
        return True
    if os.environ.get("BACKOFFICE_MAINTAINER_MODE", "").strip() == "1":
        return True
    return False


def _fmt_size_bytes(size_bytes: int) -> str:
    n = max(0, int(size_bytes or 0))
    if n >= 1024 * 1024 * 1024:
        return f"{n / (1024 ** 3):.2f} GB"
    if n >= 1024 * 1024:
        return f"{n / (1024 ** 2):.1f} MB"
    if n >= 1024:
        return f"{max(1, round(n / 1024))} KB"
    return f"{n} B"


def _get_installer_export_state_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=user_root) / "installer_export_state.json"


def _iter_installer_core_files() -> List[Tuple[Path, Path]]:
    """Restituisce coppie (src_abs, rel_path_from_export_root) per i file core dell'installer."""
    items: List[Tuple[Path, Path]] = []
    cmd_file = ENGINE_ROOT / "Installa_BackOffice.cmd"
    if cmd_file.is_file():
        items.append((cmd_file, Path("Installa_BackOffice.cmd")))

    bootstrap_cmd = ENGINE_ROOT / "Avvia_Assistenza_Bootstrap.cmd"
    if bootstrap_cmd.is_file():
        items.append((bootstrap_cmd, Path("Avvia_Assistenza_Bootstrap.cmd")))

    inst_dir = ENGINE_ROOT / "installer"
    if inst_dir.is_dir():
        for root_str, dirnames, filenames in os.walk(inst_dir):
            cur = Path(root_str)
            rel_from_inst = cur.relative_to(inst_dir)
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in {"__pycache__", ".git", "second_pc_bundle"}
                and not (rel_from_inst == Path(".") and d.lower() == "packages")
            ]
            for fn in filenames:
                low = fn.lower()
                if low in _INSTALLER_SKIP_NAMES or Path(low).suffix in _INSTALLER_SKIP_EXTS:
                    continue
                src = cur / fn
                rel = Path("installer") / rel_from_inst / fn
                items.append((src, rel))
    return items


def _iter_installer_package_files() -> List[Tuple[Path, Path]]:
    """Restituisce coppie (src_abs, rel_path_from_export_root) per installer/packages/."""
    items: List[Tuple[Path, Path]] = []
    pkg_dir = ENGINE_ROOT / "installer" / "packages"
    if not pkg_dir.is_dir():
        return items
    for root_str, dirnames, filenames in os.walk(pkg_dir):
        cur = Path(root_str)
        rel_from_pkg = cur.relative_to(pkg_dir)
        dirnames[:] = [d for d in dirnames if d.lower() not in {"__pycache__", ".git"}]
        for fn in filenames:
            low = fn.lower()
            if low in _INSTALLER_SKIP_NAMES or Path(low).suffix in _INSTALLER_SKIP_EXTS:
                continue
            src = cur / fn
            rel = Path("installer") / "packages" / rel_from_pkg / fn
            items.append((src, rel))
    return items


def _collect_installer_inventory() -> Dict[str, Any]:
    core_files = _iter_installer_core_files()
    core_size = 0
    latest_mtime = 0.0
    has_cmd = False
    has_wizard = False
    for src, rel in core_files:
        try:
            st = src.stat()
            core_size += int(st.st_size)
            if st.st_mtime > latest_mtime:
                latest_mtime = float(st.st_mtime)
        except OSError:
            pass
        rel_norm = str(rel).replace("\\", "/").lower()
        if rel_norm == "installa_backoffice.cmd":
            has_cmd = True
        elif rel_norm == "installer/setup_wizard.ps1":
            has_wizard = True

    latest_mtime_label = ""
    if latest_mtime > 0:
        try:
            dt = datetime.datetime.fromtimestamp(latest_mtime)
            latest_mtime_label = dt.strftime("%d/%m/%Y %H:%M")
        except Exception:
            pass

    pkg_files = _iter_installer_package_files()
    pkg_total_size = 0
    for src, _rel in pkg_files:
        try:
            pkg_total_size += int(src.stat().st_size)
        except OSError:
            pass

    pkg_dir = ENGINE_ROOT / "installer" / "packages"
    slots: List[Dict[str, Any]] = []
    present_count = 0
    for key, label in _INSTALLER_PKG_SLOTS:
        sub = pkg_dir / key
        bin_files: List[Path] = []
        slot_bytes = 0
        if sub.is_dir():
            for child in sub.iterdir():
                if child.is_file() and child.suffix.lower() in (".exe", ".msi"):
                    bin_files.append(child)
                    try:
                        slot_bytes += int(child.stat().st_size)
                    except OSError:
                        pass
        present = len(bin_files) > 0
        if present:
            present_count += 1
        slots.append(
            {
                "key": key,
                "label": label,
                "present": present,
                "file_name": bin_files[0].name if bin_files else "",
                "size_bytes": slot_bytes,
                "size_label": _fmt_size_bytes(slot_bytes) if slot_bytes > 0 else "",
            }
        )

    return {
        "core_ready": bool(has_cmd and has_wizard),
        "core_files_count": len(core_files),
        "core_size_bytes": core_size,
        "core_size_label": _fmt_size_bytes(core_size),
        "latest_mtime_label": latest_mtime_label,
        "packages_files_count": len(pkg_files),
        "packages_present_count": present_count,
        "packages_total_slots": len(_INSTALLER_PKG_SLOTS),
        "packages_size_bytes": pkg_total_size,
        "packages_size_label": _fmt_size_bytes(pkg_total_size),
        "slots": slots,
    }


def _inspect_windows_drive_root(letter: str, drive_kind: str) -> Optional[Dict[str, Any]]:
    root = f"{letter.upper()}:\\"
    if not os.path.isdir(root):
        return None
    label = ""
    fs_name = ""
    try:
        import ctypes

        vol_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root),
            vol_buf,
            len(vol_buf),
            None,
            None,
            None,
            fs_buf,
            len(fs_buf),
        )
        if ok:
            label = str(vol_buf.value or "").strip()
            fs_name = str(fs_buf.value or "").strip()
    except Exception:
        pass

    try:
        usage = shutil.disk_usage(root)
        total_bytes = int(usage.total)
        free_bytes = int(usage.free)
    except OSError:
        return None

    root_p = Path(root)
    existing_sub = root_p / "BackOffice_Installer" / "Installa_BackOffice.cmd"
    existing_root = root_p / "Installa_BackOffice.cmd"
    existing_path = ""
    if existing_sub.is_file():
        existing_path = str(existing_sub.parent)
    elif existing_root.is_file():
        existing_path = str(root_p)

    return {
        "letter": f"{letter.upper()}:",
        "root": root,
        "label": label or ("Disco USB" if drive_kind == "usb_disk" else "Chiavetta USB"),
        "fs": fs_name or "USB",
        "drive_kind": drive_kind,
        "total_bytes": total_bytes,
        "free_bytes": free_bytes,
        "total_label": _fmt_size_bytes(total_bytes),
        "free_label": _fmt_size_bytes(free_bytes),
        "has_existing_installer": bool(existing_path),
        "existing_path": existing_path,
    }


def _list_usb_drives(skip_ps: bool = False) -> List[Dict[str, Any]]:
    if sys.platform != "win32":
        return []

    found_letters: Dict[str, str] = {}
    try:
        import ctypes

        bitmask = int(ctypes.windll.kernel32.GetLogicalDrives())
        for idx in range(26):
            if not (bitmask & (1 << idx)):
                continue
            letter = chr(ord("A") + idx)
            if letter in ("A", "B"):
                continue
            root = f"{letter}:\\"
            dtype = int(ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)))
            if dtype == 2:  # DRIVE_REMOVABLE
                found_letters[letter] = "removable"
    except Exception:
        pass

    if not skip_ps:
        try:
            ps_cmd = (
                "Get-Disk -ErrorAction SilentlyContinue | Where-Object { $_.BusType -eq 'USB' } "
                "| Get-Partition -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } "
                "| ForEach-Object { [string]$_.DriveLetter }"
            )
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout:
                for ln in proc.stdout.splitlines():
                    ch = ln.strip().upper()[:1]
                    if ch and "C" <= ch <= "Z" and ch not in found_letters:
                        found_letters[ch] = "usb_disk"
        except Exception:
            pass

    drives: List[Dict[str, Any]] = []
    for letter in sorted(found_letters.keys()):
        info = _inspect_windows_drive_root(letter, found_letters[letter])
        if info:
            drives.append(info)
    return drives


def _build_installer_export_summary(user_root: Path, skip_process_check: bool = False) -> Dict[str, Any]:
    quick_folders: List[Dict[str, str]] = []
    for label, cand in (
        ("Desktop", Path.home() / "Desktop"),
        ("Download", Path.home() / "Downloads"),
    ):
        if cand.is_dir():
            quick_folders.append({"label": label, "path": str(cand)})

    last_export = _read_json(_get_installer_export_state_path(user_root), default=None)
    if not isinstance(last_export, dict):
        last_export = None

    local_cfg = workspace_paths.load_local_machine_config(user_root=user_root)
    opt_cfg = local_cfg.get("optimizer") if isinstance(local_cfg.get("optimizer"), dict) else {}
    drop_key_val = str(opt_cfg.get("drop_key") or "").strip()
    relay_url_val = str(opt_cfg.get("relay_url") or "https://backoffice-remote-support.sgaia.workers.dev").strip()
    masked_dk = (
        f"{drop_key_val[:6]}…{drop_key_val[-4:]}"
        if len(drop_key_val) >= 12
        else ("••••" if drop_key_val else "")
    )

    return {
        "available": True,
        "engine_root": str(ENGINE_ROOT),
        "inventory": _collect_installer_inventory(),
        "drives": _list_usb_drives(skip_ps=skip_process_check),
        "quick_folders": quick_folders,
        "last_export": last_export,
        "optimizer_drop_key": {
            "configured": bool(drop_key_val),
            "value": drop_key_val,
            "masked": masked_dk,
            "relay_url": relay_url_val,
            "config_path": str(workspace_paths.get_local_machine_config_path(user_root=user_root)),
        },
    }


def _copy_file_resilient(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        try:
            os.chmod(dst, 0o666)
        except OSError:
            pass
    shutil.copyfile(src, dst)
    try:
        st = src.stat()
        os.utime(dst, (st.st_atime, st.st_mtime))
    except OSError:
        pass


def _browse_folder_windows(initial_dir: str = "") -> Dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": False, "error": "Selettore cartelle nativo disponibile solo su Windows."}
    safe_init = str(initial_dir or "").strip().replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$owner = New-Object System.Windows.Forms.Form; "
        "$owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; $owner.Width = 1; $owner.Height = 1; $owner.ShowInTaskbar = $false; "
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$dlg.Description = 'Scegli la cartella o chiavetta USB dove copiare l''Installer Back-Office'; "
        "$dlg.ShowNewFolderButton = $true; "
        f"$initDir = '{safe_init}'; "
        "if ($initDir -and (Test-Path -LiteralPath $initDir)) { $dlg.SelectedPath = $initDir }; "
        "$res = $dlg.ShowDialog($owner); "
        "$owner.Dispose(); "
        "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath } else { Write-Output '__CANCELLED__' }"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or "").strip() or "Impossibile aprire il selettore cartelle."}
        if not out or out == "__CANCELLED__":
            return {"ok": True, "cancelled": True, "path": ""}
        chosen = out.splitlines()[-1].strip()
        return {"ok": True, "cancelled": False, "path": chosen}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "Selezione cartella scaduta per timeout."}
    except Exception as exc:
        return {"ok": False, "error": f"Errore apertura selettore cartelle: {exc}"}


def _find_existing_ancestor(p: Path) -> Optional[Path]:
    cur = p
    for _ in range(32):
        if cur.exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def action_installer_export(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    if not _is_maintainer_environment(user_root):
        return {"ok": False, "error": "Funzione disponibile solo sull'ambiente Manutentore."}

    op = str(payload.get("op") or "status").strip().lower()
    skip_proc = bool(payload.get("_skip_process_check"))

    if op in ("status", "refresh"):
        summary = _build_installer_export_summary(user_root, skip_process_check=skip_proc)
        n_drv = len(summary["drives"])
        msg = (
            f"Rilevate {n_drv} chiavette USB." if n_drv > 1
            else ("Rilevata 1 chiavetta USB." if n_drv == 1 else "Stato aggiornato (nessuna chiavetta USB rilevata).")
        )
        return {"ok": True, "message": msg, "installer_export": summary}

    if op == "browse_folder":
        return _browse_folder_windows(str(payload.get("initial_dir") or ""))

    if op == "open_folder":
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            return {"ok": False, "error": "Percorso cartella mancante."}
        target = Path(raw_path).expanduser()
        if not target.exists():
            return {"ok": False, "error": f"Cartella non trovata: {target}"}
        if sys.platform != "win32":
            return {"ok": True, "message": f"Cartella pronta: {target}"}
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(
                ["explorer.exe", str(target)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=flags,
            )
            return {"ok": True, "message": "Cartella aperta in Esplora Risorse."}
        except Exception:
            try:
                os.startfile(str(target))  # type: ignore[attr-defined]
                return {"ok": True, "message": "Cartella aperta in Esplora Risorse."}
            except Exception as exc:
                return {"ok": False, "error": f"Impossibile aprire Esplora Risorse: {exc}"}

    if op == "download_packages":
        if sys.platform != "win32":
            return {"ok": False, "error": "Download pacchetti offline disponibile solo su Windows."}
        dl_script = ENGINE_ROOT / "installer" / "download_offline_packages.ps1"
        if not dl_script.is_file():
            return {"ok": False, "error": f"Script non trovato: {dl_script}"}
        try:
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoExit",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(dl_script),
                ],
                cwd=str(ENGINE_ROOT),
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            return {
                "ok": True,
                "message": "Finestra di download pacchetti offline avviata. Al termine clicca 'Aggiorna stato'.",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile avviare il download pacchetti: {exc}"}

    if op == "save_drop_key":
        new_key = str(payload.get("drop_key") or "").strip()
        new_relay = str(payload.get("relay_url") or "").strip()
        if new_key and len(new_key) < 8:
            return {"ok": False, "error": "Chiave drop_key troppo corta (minimo 8 caratteri)."}
        local_cfg = workspace_paths.load_local_machine_config(user_root=user_root)
        opt_cfg = dict(local_cfg.get("optimizer") or {}) if isinstance(local_cfg.get("optimizer"), dict) else {}
        opt_cfg["drop_key"] = new_key
        if new_relay:
            opt_cfg["relay_url"] = new_relay.rstrip("/")
        elif not str(opt_cfg.get("relay_url") or "").strip():
            opt_cfg["relay_url"] = "https://backoffice-remote-support.sgaia.workers.dev"
        local_cfg["optimizer"] = opt_cfg
        workspace_paths.save_local_machine_config(local_cfg, user_root=user_root)
        msg = "Chiave drop_key salvata in local_machine.json." if new_key else "Chiave drop_key rimossa."
        return {
            "ok": True,
            "message": msg,
            "installer_export": _build_installer_export_summary(user_root, skip_process_check=skip_proc),
        }

    if op == "copy":
        raw_dest_str = str(payload.get("destination") or "").strip()
        if not raw_dest_str:
            return {"ok": False, "error": "Inserisci o seleziona una cartella o chiavetta di destinazione."}

        include_packages = bool(payload.get("include_packages", True))
        create_subfolder = bool(payload.get("create_subfolder", True))
        force_overwrite_packages = bool(payload.get("force_overwrite_packages", False))
        include_drop_key = bool(payload.get("include_drop_key", True))

        raw_dest = Path(raw_dest_str).expanduser()
        if raw_dest.anchor and not Path(raw_dest.anchor).exists():
            return {"ok": False, "error": f"Unità di destinazione non trovata o non montata: {raw_dest.anchor}"}
        if raw_dest.exists() and raw_dest.is_file():
            return {"ok": False, "error": "La destinazione selezionata è un file, non una cartella."}

        if create_subfolder and raw_dest.name.lower() != "backoffice_installer":
            target_dir = raw_dest / "BackOffice_Installer"
        else:
            target_dir = raw_dest

        # Protezione anti-self-copy sul repository sorgente
        try:
            resolved_target = target_dir.resolve()
            resolved_engine = ENGINE_ROOT.resolve()
            resolved_inst = (ENGINE_ROOT / "installer").resolve()
        except Exception as exc:
            return {"ok": False, "error": f"Percorso destinazione non valido: {exc}"}

        if (
            resolved_target == resolved_engine
            or resolved_target == resolved_inst
            or str(resolved_target).lower().startswith(str(resolved_inst).lower() + os.sep)
        ):
            return {"ok": False, "error": "La cartella di destinazione non può coincidere con il repository sorgente."}

        core_files = _iter_installer_core_files()
        if not core_files:
            return {"ok": False, "error": "File core dell'installer non trovati nel repository."}

        if include_packages:
            pkg_files = _iter_installer_package_files()
        else:
            pkg_files = []
            portable_node = ENGINE_ROOT / "installer" / "packages" / "node_portable" / "node.exe"
            if portable_node.is_file():
                pkg_files.append((portable_node, Path("installer") / "packages" / "node_portable" / "node.exe"))

        # Pianifica copia (core sempre aggiornati; packages con sync incrementale size + mtime <= 2.5s)
        to_copy: List[Tuple[Path, Path, int]] = []
        skipped_count = 0
        net_bytes_needed = 0

        for src, rel in core_files:
            dst = target_dir / rel
            src_size = int(src.stat().st_size)
            dst_size = int(dst.stat().st_size) if dst.is_file() else 0
            to_copy.append((src, dst, src_size))
            net_bytes_needed += max(0, src_size - dst_size)

        for src, rel in pkg_files:
            dst = target_dir / rel
            src_st = src.stat()
            src_size = int(src_st.st_size)
            if not force_overwrite_packages and dst.is_file():
                try:
                    dst_st = dst.stat()
                    if int(dst_st.st_size) == src_size and abs(float(dst_st.st_mtime) - float(src_st.st_mtime)) <= 2.5:
                        skipped_count += 1
                        continue
                    dst_size = int(dst_st.st_size)
                except OSError:
                    dst_size = 0
            else:
                dst_size = int(dst.stat().st_size) if dst.is_file() else 0
            to_copy.append((src, dst, src_size))
            net_bytes_needed += max(0, src_size - dst_size)

        # Controllo spazio libero su disco PRIMA di iniziare
        ancestor = _find_existing_ancestor(target_dir)
        if ancestor is not None:
            try:
                free_bytes = int(shutil.disk_usage(ancestor).free)
                margin_bytes = 10 * 1024 * 1024  # 10 MB margine sicurezza
                if net_bytes_needed + margin_bytes > free_bytes:
                    return {
                        "ok": False,
                        "error": (
                            f"Spazio insufficiente sulla destinazione: servono almeno "
                            f"{_fmt_size_bytes(net_bytes_needed + margin_bytes)}, "
                            f"disponibili {_fmt_size_bytes(free_bytes)}."
                        ),
                    }
            except OSError:
                pass

        t0 = time.monotonic()
        copied_count = 0
        bytes_copied = 0
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            for src, dst, src_size in to_copy:
                _copy_file_resilient(src, dst)
                copied_count += 1
                bytes_copied += src_size
        except Exception as exc:
            return {"ok": False, "error": f"Errore durante la copia in '{target_dir}': {exc}"}

        elapsed_sec = round(time.monotonic() - t0, 2)
        if not (target_dir / "Installa_BackOffice.cmd").is_file() or not (target_dir / "installer" / "setup_wizard.ps1").is_file():
            return {"ok": False, "error": "Copia incompleta: file principali dell'installer non verificati nella destinazione."}

        # Seed automatico drop_key (solo nella cartella/USB esportata, MAI nel repo sorgente)
        drop_key_bundled = False
        seed_dst = target_dir / "installer" / "optimizer_seed.json"
        try:
            local_cfg = workspace_paths.load_local_machine_config(user_root=user_root)
            opt_cfg = local_cfg.get("optimizer") if isinstance(local_cfg.get("optimizer"), dict) else {}
            dk_val = str(opt_cfg.get("drop_key") or "").strip()
            rl_val = str(opt_cfg.get("relay_url") or "https://backoffice-remote-support.sgaia.workers.dev").strip()
            if include_drop_key and dk_val:
                _atomic_write_json(seed_dst, {"relay_url": rl_val, "drop_key": dk_val})
                copied_count += 1
                drop_key_bundled = True
            elif not include_drop_key and seed_dst.is_file():
                seed_dst.unlink()
        except Exception:
            pass

        export_record = {
            "target_dir": str(target_dir),
            "raw_destination": raw_dest_str,
            "include_packages": include_packages,
            "create_subfolder": create_subfolder,
            "drop_key_bundled": drop_key_bundled,
            "copied_count": copied_count,
            "skipped_count": skipped_count,
            "bytes_copied": bytes_copied,
            "bytes_copied_label": _fmt_size_bytes(bytes_copied),
            "elapsed_sec": elapsed_sec,
            "timestamp_iso": datetime.datetime.now().replace(microsecond=0).isoformat(),
            "timestamp_label": datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
        }
        try:
            _atomic_write_json(_get_installer_export_state_path(user_root), export_record)
        except Exception:
            pass

        skip_note = f" ({skipped_count} invariati saltati)" if skipped_count > 0 else ""
        dk_note = " · drop_key inclusa" if drop_key_bundled else ""
        msg = f"Installer copiato in {target_dir}: {copied_count} file copiati{skip_note}{dk_note} — {_fmt_size_bytes(bytes_copied)} in {elapsed_sec}s."
        return {
            "ok": True,
            **export_record,
            "message": msg,
            "installer_export": _build_installer_export_summary(user_root, skip_process_check=skip_proc),
        }

    return {"ok": False, "error": f"Operazione installer non supportata: {op}"}


# ------------------------------------------------------------------------------
# Azione 17: second_pc_kit (Cliente + Manutentore — Kit Trasferimento 2° PC)
# ------------------------------------------------------------------------------
_OAUTH_TRANSFER_FILES: Tuple[str, ...] = (
    "client_secret.json",
    "token.json",
    "calendar_token.json",
    "gmail_token.json",
    "oauth_metadata.json",
)
_SECOND_PC_SNAPSHOT_SKIP_DIRS = {".git", "runtime", "data", "backups", "__pycache__", ".pytest_cache"}
_SECOND_PC_SNAPSHOT_SKIP_FILES = {"local_machine.json", "secrets.key", "secrets_cache.json"}


def _get_oauth_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "backoffice" / "oauth"
    return Path.home() / ".config" / "backoffice" / "oauth"


def _get_second_pc_kit_state_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=user_root) / "second_pc_kit_export_state.json"


def _read_git_origin_info(user_root: Path) -> Tuple[str, str, str]:
    """Restituisce (remote_url, github_owner, github_repo_name) in modalità read-only."""
    if not (user_root / ".git").exists():
        return "", "", ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(user_root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
            check=False,
        )
        if proc.returncode != 0:
            return "", "", ""
        remote_url = (proc.stdout or "").strip()
        m = re.search(r"[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", remote_url)
        if m:
            return remote_url, m.group(1), m.group(2)
        return remote_url, "", ""
    except Exception:
        return "", "", ""


def _resolve_user_slug_and_label(user_root: Path) -> Tuple[str, str]:
    slug = ""
    meta = _read_json(user_root / ".backoffice-user.json", default={})
    if isinstance(meta, dict):
        slug = str(meta.get("profile") or "").strip().lower()
    if not slug:
        m = re.match(r"^back-office-utente-(.+)$", user_root.name, re.IGNORECASE)
        if m:
            slug = m.group(1).strip().lower()
    if not slug:
        slug = "azienda"

    label = slug
    prof = _read_json(user_root / "config" / "profilo_azienda.json", default={})
    if isinstance(prof, dict):
        az = prof.get("azienda") if isinstance(prof.get("azienda"), dict) else {}
        rag = str(az.get("ragione_sociale") or prof.get("ragione_sociale") or "").strip()
        tit = str(az.get("titolare") or az.get("referente") or prof.get("titolare") or prof.get("referente") or "").strip()
        if rag:
            label = rag
        elif tit:
            label = tit
    return slug, label


def _collect_second_pc_inventory(user_root: Path) -> Dict[str, Any]:
    slug, client_label = _resolve_user_slug_and_label(user_root)
    secrets_key_path = user_root / "config" / "secrets.key"
    secrets_enc_path = user_root / "config" / "secrets.enc"
    oauth_dir = _get_oauth_dir()
    oauth_files = [
        fn for fn in _OAUTH_TRANSFER_FILES
        if (oauth_dir / fn).is_file()
    ]
    user_remote_url, github_owner, github_repo_name = _read_git_origin_info(user_root)
    if not github_repo_name:
        github_repo_name = user_root.name

    ssh_dir = Path.home() / ".ssh"
    ssh_key_name = f"backoffice_user_{slug}_ed25519"
    ssh_priv = ssh_dir / ssh_key_name
    ssh_pub = ssh_dir / f"{ssh_key_name}.pub"
    has_ssh_key = ssh_priv.is_file() and ssh_pub.is_file()

    local_cfg = workspace_paths.load_local_machine_config(user_root=user_root)
    opt_cfg = local_cfg.get("optimizer") if isinstance(local_cfg.get("optimizer"), dict) else {}
    has_drop_key = bool(str(opt_cfg.get("drop_key") or "").strip())

    has_cmd = (ENGINE_ROOT / "Installa_BackOffice.cmd").is_file()
    has_wizard = (ENGINE_ROOT / "installer" / "setup_wizard.ps1").is_file()

    return {
        "slug": slug,
        "client_label": client_label,
        "user_repo_name": user_root.name,
        "user_remote_url": user_remote_url,
        "github_owner": github_owner,
        "github_repo_name": github_repo_name,
        "has_secrets_key": secrets_key_path.is_file(),
        "has_secrets_enc": secrets_enc_path.is_file(),
        "oauth_dir": str(oauth_dir),
        "oauth_files": oauth_files,
        "oauth_count": len(oauth_files),
        "has_ssh_key": has_ssh_key,
        "ssh_key_filename": ssh_key_name if has_ssh_key else "",
        "has_drop_key": has_drop_key,
        "installer_core_ready": bool(has_cmd and has_wizard),
    }


def _build_second_pc_kit_summary(user_root: Path, skip_process_check: bool = False) -> Dict[str, Any]:
    drives = _list_usb_drives(skip_ps=skip_process_check)
    for drv in drives:
        root_p = Path(drv["root"])
        drv["has_existing_second_pc_kit"] = (
            (root_p / "BackOffice_Installer" / "second_pc_bundle" / "second_pc_manifest.json").is_file()
            or (root_p / "second_pc_bundle" / "second_pc_manifest.json").is_file()
        )
    quick_folders: List[Dict[str, str]] = []
    for label, cand in (
        ("Desktop", Path.home() / "Desktop"),
        ("Download", Path.home() / "Downloads"),
    ):
        if cand.is_dir():
            quick_folders.append({"label": label, "path": str(cand)})

    last_export = _read_json(_get_second_pc_kit_state_path(user_root), default=None)
    if not isinstance(last_export, dict):
        last_export = None

    return {
        "available": True,
        "inventory": _collect_second_pc_inventory(user_root),
        "drives": drives,
        "quick_folders": quick_folders,
        "last_export": last_export,
    }


def _copy_user_repo_snapshot(user_root: Path, dst_dir: Path) -> int:
    """Copia uno snapshot portabile del repo utente (escludendo .git, runtime, data, backups e segreti locali)."""
    copied = 0
    dst_dir.mkdir(parents=True, exist_ok=True)
    for root_str, dirnames, filenames in os.walk(user_root):
        cur = Path(root_str)
        rel = cur.relative_to(user_root)
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in _SECOND_PC_SNAPSHOT_SKIP_DIRS
        ]
        for fn in filenames:
            low = fn.lower()
            if low in _SECOND_PC_SNAPSHOT_SKIP_FILES or low in _INSTALLER_SKIP_NAMES or Path(low).suffix in _INSTALLER_SKIP_EXTS:
                continue
            src = cur / fn
            dst = dst_dir / rel / fn
            _copy_file_resilient(src, dst)
            copied += 1
    return copied


def action_second_pc_kit(payload: Dict[str, Any]) -> Dict[str, Any]:
    user_root = _resolve_user_root(payload)
    op = str(payload.get("op") or "status").strip().lower()
    skip_proc = bool(payload.get("_skip_process_check"))

    if op in ("status", "refresh"):
        summary = _build_second_pc_kit_summary(user_root, skip_process_check=skip_proc)
        n_drv = len(summary["drives"])
        msg = (
            f"Rilevate {n_drv} chiavette USB." if n_drv > 1
            else ("Rilevata 1 chiavetta USB." if n_drv == 1 else "Stato Kit 2° PC aggiornato.")
        )
        return {"ok": True, "message": msg, "second_pc_kit": summary}

    if op == "browse_folder":
        return _browse_folder_windows(str(payload.get("initial_dir") or ""))

    if op == "open_folder":
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            return {"ok": False, "error": "Percorso cartella mancante."}
        target = Path(raw_path).expanduser()
        if not target.exists():
            return {"ok": False, "error": f"Cartella non trovata: {target}"}
        if sys.platform != "win32":
            return {"ok": True, "message": f"Cartella pronta: {target}"}
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(
                ["explorer.exe", str(target)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=flags,
            )
            return {"ok": True, "message": "Cartella aperta in Esplora Risorse."}
        except Exception as exc:
            return {"ok": False, "error": f"Impossibile aprire Esplora Risorse: {exc}"}

    if op == "export":
        raw_dest_str = str(payload.get("destination") or "").strip()
        if not raw_dest_str:
            return {"ok": False, "error": "Inserisci o seleziona una chiavetta USB o cartella di destinazione."}

        sync_git_first = bool(payload.get("sync_git_first", True))
        include_ssh_key = bool(payload.get("include_ssh_key", True))
        include_installer_core = bool(payload.get("include_installer_core", True))
        create_subfolder = bool(payload.get("create_subfolder", True))

        raw_dest = Path(raw_dest_str).expanduser()
        if raw_dest.anchor and not Path(raw_dest.anchor).exists():
            return {"ok": False, "error": f"Unità di destinazione non trovata o non montata: {raw_dest.anchor}"}
        if raw_dest.exists() and raw_dest.is_file():
            return {"ok": False, "error": "La destinazione selezionata è un file, non una cartella."}

        if (raw_dest / "Installa_BackOffice.cmd").is_file():
            target_dir = raw_dest
        elif create_subfolder and raw_dest.name.lower() != "backoffice_installer":
            target_dir = raw_dest / "BackOffice_Installer"
        else:
            target_dir = raw_dest

        # Protezione anti-self-copy verso repository sorgenti
        try:
            resolved_target = target_dir.resolve()
            resolved_engine = ENGINE_ROOT.resolve()
            resolved_inst = (ENGINE_ROOT / "installer").resolve()
            resolved_user = user_root.resolve()
        except Exception as exc:
            return {"ok": False, "error": f"Percorso destinazione non valido: {exc}"}

        if (
            resolved_target == resolved_engine
            or resolved_target == resolved_inst
            or str(resolved_target).lower().startswith(str(resolved_inst).lower() + os.sep)
            or resolved_target == resolved_user
            or str(resolved_target).lower().startswith(str(resolved_user).lower() + os.sep)
        ):
            return {"ok": False, "error": "La cartella di destinazione non può coincidere con i repository sorgenti."}

        inv = _collect_second_pc_inventory(user_root)

        # 1. Sync Git best-effort del 1° PC (se richiesto)
        git_sync: Dict[str, Any] = {"requested": sync_git_first, "ran": False, "ok": False, "status": "skipped"}
        autosync_py = ENGINE_ROOT / "tools" / "user_git_autosync.py"
        if sync_git_first and (user_root / ".git").exists() and autosync_py.is_file():
            try:
                proc = subprocess.run(
                    [sys.executable, str(autosync_py), "--json"],
                    cwd=str(ENGINE_ROOT),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
                    check=False,
                )
                git_sync["ran"] = True
                parsed = json.loads((proc.stdout or "").strip()) if (proc.stdout or "").strip() else {}
                git_sync["ok"] = bool(proc.returncode == 0 and isinstance(parsed, dict) and parsed.get("ok", True))
                git_sync["status"] = str(parsed.get("status") or ("ok" if git_sync["ok"] else "error")) if isinstance(parsed, dict) else "error"
            except Exception as exc:
                git_sync["ran"] = True
                git_sync["ok"] = False
                git_sync["status"] = "error"
                git_sync["error"] = str(exc)[:200]

        t0 = time.monotonic()
        copied_count = 0
        try:
            target_dir.mkdir(parents=True, exist_ok=True)

            # 2. Aggiorna i file core dell'Installer (senza toccare installer/packages/ già sulla chiavetta)
            if include_installer_core:
                for src, rel in _iter_installer_core_files():
                    _copy_file_resilient(src, target_dir / rel)
                    copied_count += 1

            # 3. Ricrea second_pc_bundle/ pulito (nessun residuo di export precedenti)
            bundle_dir = target_dir / "second_pc_bundle"
            if bundle_dir.exists():
                shutil.rmtree(bundle_dir)
            bundle_dir.mkdir(parents=True, exist_ok=True)

            included = {
                "secrets_key": False,
                "oauth_files": [],
                "ssh_key": False,
                "ssh_key_filename": "",
                "drop_key": False,
                "user_repo_snapshot": False,
                "snapshot_files_count": 0,
                "installer_core": bool(include_installer_core and inv["installer_core_ready"]),
            }

            # secrets.key
            sk_src = user_root / "config" / "secrets.key"
            if sk_src.is_file():
                _copy_file_resilient(sk_src, bundle_dir / "secrets.key")
                included["secrets_key"] = True
                copied_count += 1

            # OAuth Google
            oauth_src_dir = _get_oauth_dir()
            oauth_dst_dir = bundle_dir / "oauth"
            for fn in inv["oauth_files"]:
                src = oauth_src_dir / fn
                if src.is_file():
                    _copy_file_resilient(src, oauth_dst_dir / fn)
                    included["oauth_files"].append(fn)
                    copied_count += 1

            # Chiave SSH Deploy Key del repo utente
            if include_ssh_key and inv["has_ssh_key"]:
                ssh_src_dir = Path.home() / ".ssh"
                ssh_dst_dir = bundle_dir / "ssh"
                key_name = inv["ssh_key_filename"]
                for nm in (key_name, f"{key_name}.pub"):
                    src = ssh_src_dir / nm
                    if src.is_file():
                        _copy_file_resilient(src, ssh_dst_dir / nm)
                        copied_count += 1
                included["ssh_key"] = True
                included["ssh_key_filename"] = key_name

            # drop_key SYS-004 (se presente)
            local_cfg = workspace_paths.load_local_machine_config(user_root=user_root)
            opt_cfg = local_cfg.get("optimizer") if isinstance(local_cfg.get("optimizer"), dict) else {}
            dk_val = str(opt_cfg.get("drop_key") or "").strip()
            rl_val = str(opt_cfg.get("relay_url") or "https://backoffice-remote-support.sgaia.workers.dev").strip()
            if dk_val:
                _atomic_write_json(bundle_dir / "optimizer_seed.json", {"relay_url": rl_val, "drop_key": dk_val})
                included["drop_key"] = True
                copied_count += 1

            # Fallback snapshot offline/no-SSH
            need_snapshot = (
                not inv["user_remote_url"]
                or not included["ssh_key"]
                or (git_sync["requested"] and not git_sync["ok"])
            )
            if need_snapshot:
                snap_count = _copy_user_repo_snapshot(user_root, bundle_dir / "user_repo_snapshot")
                included["user_repo_snapshot"] = snap_count > 0
                included["snapshot_files_count"] = snap_count
                copied_count += snap_count

            now_dt = datetime.datetime.now()
            manifest = {
                "version": 1,
                "created_at_iso": now_dt.replace(microsecond=0).isoformat(),
                "created_at_label": now_dt.strftime("%d/%m/%Y %H:%M"),
                "slug": inv["slug"],
                "client_label": inv["client_label"],
                "user_repo_name": inv["user_repo_name"],
                "user_remote_url": inv["user_remote_url"],
                "github_owner": inv["github_owner"],
                "github_repo_name": inv["github_repo_name"],
                "included": included,
                "git_sync": git_sync,
            }
            _atomic_write_json(bundle_dir / "second_pc_manifest.json", manifest)
            copied_count += 1

            readme_lines = [
                "KIT DI TRASFERIMENTO 2° PC — BACK-OFFICE AGENTS",
                "===============================================",
                f"Profilo: {inv['client_label']} ({inv['slug']})",
                f"Creato il: {manifest['created_at_label']}",
                "",
                "COME USARLO SUL 2° PC:",
                "1. Inserisci questa chiavetta USB nel 2° PC (o copia la cartella).",
                "2. Apri la cartella e fai doppio clic su Installa_BackOffice.cmd.",
                "3. Nella finestra dell'Installer clicca:",
                "   'Installa & Ripristina da Kit 2° PC (1-Clic)'.",
                "4. Dopo il completamento, clicca 'Elimina dati sensibili dalla chiavetta'",
                "   (rimuove in sicurezza la cartella second_pc_bundle/).",
                "",
                "ATTENZIONE SICUREZZA: questa cartella contiene chiavi private/OAuth.",
                "Non caricarla su servizi pubblici e rimuovila dalla chiavetta a fine setup.",
            ]
            (bundle_dir / "LEGGIMI_SECONDO_PC.txt").write_text("\n".join(readme_lines) + "\n", encoding="utf-8")
            copied_count += 1
        except Exception as exc:
            return {"ok": False, "error": f"Errore durante la creazione del Kit 2° PC: {exc}"}

        elapsed_sec = round(time.monotonic() - t0, 2)
        export_record = {
            "target_dir": str(target_dir),
            "bundle_dir": str(target_dir / "second_pc_bundle"),
            "raw_destination": raw_dest_str,
            "slug": inv["slug"],
            "client_label": inv["client_label"],
            "copied_count": copied_count,
            "included": included,
            "git_sync": git_sync,
            "elapsed_sec": elapsed_sec,
            "timestamp_iso": datetime.datetime.now().replace(microsecond=0).isoformat(),
            "timestamp_label": datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
        }
        try:
            _atomic_write_json(_get_second_pc_kit_state_path(user_root), export_record)
        except Exception:
            pass

        msg = (
            f"Kit 2° PC pronto in {target_dir} ({copied_count} file in {elapsed_sec}s). "
            "Inserisci la chiavetta nel 2° PC e avvia Installa_BackOffice.cmd."
        )
        return {
            "ok": True,
            **export_record,
            "message": msg,
            "second_pc_kit": _build_second_pc_kit_summary(user_root, skip_process_check=skip_proc),
        }

    return {"ok": False, "error": f"Operazione Kit 2° PC non supportata: {op}"}


ACTIONS = {
    "load_all": action_load_all,
    "save_watcher": action_save_watcher,
    "set_presence": action_set_presence,
    "manage_rule": action_manage_rule,
    "save_keepalive": action_save_keepalive,
    "shift_relay": action_shift_relay,
    "manage_telegram_user": action_manage_telegram_user,
    "save_profile": action_save_profile,
    "manage_email_account": action_manage_email_account,
    "vault_action": action_vault_action,
    "watcher_action": action_watcher_action,
    "manage_mailing_lists": action_manage_mailing_lists,
    "manage_antispam": action_manage_antispam,
    "save_computer_use": action_save_computer_use,
    "save_send_policy": action_save_send_policy,
    "remote_support_action": action_remote_support,
    "installer_export": action_installer_export,
    "second_pc_kit": action_second_pc_kit,
}


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print(json.dumps({"ok": False, "error": "Azione mancante."}, ensure_ascii=False))
        return 1

    action_name = str(args[0]).strip()
    fn = ACTIONS.get(action_name)
    if fn is None:
        print(json.dumps({"ok": False, "error": f"Azione sconosciuta: {action_name}"}, ensure_ascii=False))
        return 1

    payload: Dict[str, Any] = {}
    if "--stdin" in args:
        try:
            raw_in = sys.stdin.read()
            if raw_in.strip():
                parsed = json.loads(raw_in)
                if isinstance(parsed, dict):
                    payload = parsed
        except Exception as exc:
            print(json.dumps({"ok": False, "error": f"Payload JSON non valido: {exc}"}, ensure_ascii=False))
            return 1

    try:
        result = fn(payload)
    except Exception as exc:
        sys.stderr.write(f"[settings_bridge] unhandled error in {action_name}: {exc}\n")
        result = {"ok": False, "error": "Errore interno durante l'operazione richiesta."}

    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
