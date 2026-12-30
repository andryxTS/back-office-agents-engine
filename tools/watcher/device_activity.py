#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/device_activity.py
--------------------------------
Helper leggeri (<0.1ms, zero rete) per:
- identità univoca locale per macchina (`<USER_ROOT>/runtime/machine_id.json`),
- rilevamento attività umana nativa OS su Windows (`GetLastInputInfo` + `OpenInputDesktop`).
"""

from __future__ import annotations

import datetime
import json
import os
import re
import socket
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

_DEVICE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{3,64}$")
_SAFE_HOST_RE = re.compile(r"[^a-zA-Z0-9._-]+")
ACTIVE_IDLE_THRESHOLD_SEC = 30
_DESKTOP_READOBJECTS = 0x0001
_UOI_NAME = 2


def _get_machine_id_path(user_root: Path) -> Path:
    try:
        tools_dir = str(Path(__file__).resolve().parent.parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import workspace_paths  # type: ignore

        return workspace_paths.get_runtime_dir(user_root=user_root) / "machine_id.json"
    except Exception:
        return Path(user_root).expanduser().resolve() / "runtime" / "machine_id.json"


def _sanitize_host_prefix(hostname: str) -> str:
    cleaned = _SAFE_HOST_RE.sub("-", str(hostname or "pc").strip()).strip("-._")
    if not cleaned:
        cleaned = "pc"
    return cleaned[:48]


def get_or_create_machine_identity(user_root: Path) -> Dict[str, str]:
    """Legge o crea atomicamente l'identità univoca locale della macchina."""
    host = socket.gethostname() or "pc"
    path = _get_machine_id_path(user_root)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                dev_id = str(raw.get("device_id") or "").strip()
                if _DEVICE_ID_RE.match(dev_id):
                    return {
                        "device_id": dev_id,
                        "hostname": host,
                        "created_at": str(raw.get("created_at") or ""),
                    }
        except Exception:
            pass

    prefix = _sanitize_host_prefix(host)
    dev_id = f"{prefix}_{uuid.uuid4().hex[:10]}"[:64]
    created_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {
        "device_id": dev_id,
        "hostname": host,
        "created_at": created_at,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass
    return record


def _get_windows_idle_seconds() -> Optional[int]:
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", ctypes.c_uint),
                ("dwTime", ctypes.c_uint),
            ]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return None
        tick = int(kernel32.GetTickCount()) & 0xFFFFFFFF
        last = int(lii.dwTime) & 0xFFFFFFFF
        elapsed_ms = (tick - last) & 0xFFFFFFFF
        return max(0, int(elapsed_ms // 1000))
    except Exception:
        return None


def _is_windows_workstation_locked() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user32.OpenInputDesktop.restype = wintypes.HANDLE
        user32.GetUserObjectInformationW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetUserObjectInformationW.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop.restype = wintypes.BOOL

        hdesk = user32.OpenInputDesktop(0, False, _DESKTOP_READOBJECTS)
        if not hdesk:
            # In Windows session lock (Win+L) OpenInputDesktop returns NULL (e.g. ACCESS_DENIED)
            return True
        try:
            needed = wintypes.DWORD(0)
            buf = ctypes.create_unicode_buffer(256)
            ok = user32.GetUserObjectInformationW(
                hdesk,
                _UOI_NAME,
                buf,
                ctypes.sizeof(buf),
                ctypes.byref(needed),
            )
            if not ok:
                return False
            name = str(buf.value or "").strip().lower()
            return bool(name and name != "default")
        finally:
            user32.CloseDesktop(hdesk)
    except Exception:
        return False


def get_os_activity_snapshot(now_ms: Optional[int] = None) -> Dict[str, Any]:
    """Restituisce snapshot istantaneo di attività utente OS: idle_sec, session_locked, last_active_ms."""
    now = int(now_ms) if now_ms is not None else int(time.time() * 1000)
    if sys.platform != "win32":
        return {
            "idle_sec": 0,
            "session_locked": False,
            "last_active_ms": now,
            "active": True,
            "supported": False,
        }

    idle_raw = _get_windows_idle_seconds()
    idle_sec = max(0, int(idle_raw)) if idle_raw is not None else 0
    locked = bool(_is_windows_workstation_locked())
    last_active_ms = max(0, now - idle_sec * 1000)
    return {
        "idle_sec": idle_sec,
        "session_locked": locked,
        "last_active_ms": last_active_ms,
        "active": (not locked and idle_sec < ACTIVE_IDLE_THRESHOLD_SEC),
        "supported": True,
    }


def get_power_status_snapshot() -> Dict[str, Any]:
    """Restituisce stato alimentazione/batteria OS (`GetSystemPowerStatus` su Windows)."""
    if sys.platform != "win32":
        return {
            "ac_online": True,
            "has_battery": False,
            "battery_percent": None,
            "supported": False,
        }
    try:
        import ctypes
        from ctypes import wintypes

        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", wintypes.BYTE),
                ("BatteryFlag", wintypes.BYTE),
                ("BatteryLifePercent", wintypes.BYTE),
                ("SystemStatusFlag", wintypes.BYTE),
                ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD),
            ]

        sps = SYSTEM_POWER_STATUS()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps))
        if not ok:
            return {
                "ac_online": True,
                "has_battery": False,
                "battery_percent": None,
                "supported": False,
            }
        no_battery = (int(sps.BatteryFlag) & 0x80) != 0 or int(sps.BatteryLifePercent) == 255
        if no_battery:
            return {
                "ac_online": True,
                "has_battery": False,
                "battery_percent": None,
                "supported": True,
            }
        ac_online = int(sps.ACLineStatus) == 1
        battery_percent = max(0, min(100, int(sps.BatteryLifePercent)))
        return {
            "ac_online": ac_online,
            "has_battery": True,
            "battery_percent": battery_percent,
            "supported": True,
        }
    except Exception:
        return {
            "ac_online": True,
            "has_battery": False,
            "battery_percent": None,
            "supported": False,
        }
