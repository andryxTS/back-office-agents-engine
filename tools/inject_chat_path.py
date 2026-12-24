#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/inject_chat_path.py
-------------------------
Invia 1 o N percorsi (file/cartelle) o il comando INJECT_EXPLORER_SELECTION
al daemon AHK `AntigravityBackOfficeAHKDaemon_IPC` via WM_COPYDATA.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Any, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

IPC_WINDOW_TITLE = "AntigravityBackOfficeAHKDaemon_IPC"
WM_COPYDATA = 0x004A
SMTO_ABORTIFHUNG = 0x0002
ASFW_ANY = -1


class COPYDATASTRUCT(ctypes.Structure):
    _fields_ = [
        ("dwData", ctypes.c_void_p),
        ("cbData", wintypes.DWORD),
        ("lpData", ctypes.c_void_p),
    ]


def format_paths_for_chat(paths: List[str]) -> str:
    cleaned: List[str] = []
    seen = set()
    for p in paths:
        s = str(p or "").strip().strip('"').strip("'")
        if not s:
            continue
        norm = os.path.normpath(s)
        key = norm.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(norm)
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return f'"{cleaned[0]}" '
    return "\n".join(f'"{p}"' for p in cleaned) + "\n"


def _find_ipc_hwnd() -> int:
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    hwnd = user32.FindWindowW(None, IPC_WINDOW_TITLE)
    return int(hwnd) if hwnd else 0


def _resolve_ahk_exe() -> Optional[Path]:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "AutoHotkey" / "v2" / "AutoHotkey64.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "AutoHotkey" / "v2" / "AutoHotkey64.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "AutoHotkey" / "v2" / "AutoHotkey64.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _send_wm_copydata(hwnd: int, payload: str, timeout_ms: int = 2000) -> bool:
    user32 = ctypes.windll.user32
    try:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value:
            user32.AllowSetForegroundWindow(int(pid.value))
        user32.AllowSetForegroundWindow(ASFW_ANY)
    except Exception:
        pass

    buf = ctypes.create_unicode_buffer(payload)
    cb_data = (len(payload) + 1) * 2
    cds = COPYDATASTRUCT()
    cds.dwData = 0
    cds.cbData = cb_data
    cds.lpData = ctypes.addressof(buf)

    res = ctypes.c_size_t(0)
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        ctypes.c_void_p,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    ok = user32.SendMessageTimeoutW(
        wintypes.HWND(hwnd),
        WM_COPYDATA,
        0,
        ctypes.byref(cds),
        SMTO_ABORTIFHUNG,
        timeout_ms,
        ctypes.byref(res),
    )
    return bool(ok and res.value != 0)


def inject_paths(
    paths: List[str],
    explorer_selection: bool = False,
    allow_autostart: bool = False,
) -> Dict[str, Any]:
    cleaned: List[str] = []
    seen = set()
    for p in paths:
        s = str(p or "").strip().strip('"').strip("'")
        if not s:
            continue
        norm = os.path.normpath(s)
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(norm)

    if not explorer_selection and not cleaned:
        return {
            "ok": False,
            "error": "Nessun percorso valido fornito.",
            "paths": [],
            "formatted": "",
            "count": 0,
            "mode": "empty",
        }

    formatted = format_paths_for_chat(cleaned)
    payload = "INJECT_EXPLORER_SELECTION" if explorer_selection else ("INJECT_PATH|" + "\n".join(cleaned))

    hwnd = _find_ipc_hwnd()
    mode = "hot_ipc"

    if not hwnd and allow_autostart:
        repo_root = Path(__file__).resolve().parent.parent
        daemon_ahk = repo_root / "ahk_suite" / "backoffice_daemon.ahk"
        ahk_exe = _resolve_ahk_exe()
        if ahk_exe and daemon_ahk.is_file():
            try:
                subprocess.Popen(
                    [str(ahk_exe), str(daemon_ahk)],
                    cwd=str(daemon_ahk.parent),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=0x08000000 | 0x00000200,  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
                )
                deadline = time.time() + 2.5
                while time.time() < deadline:
                    time.sleep(0.06)
                    hwnd = _find_ipc_hwnd()
                    if hwnd:
                        mode = "cold_autostart_ipc"
                        break
            except Exception:
                pass

    if not hwnd:
        return {
            "ok": False,
            "error": "Daemon Back-Office AHK non attivo su questo desktop.",
            "paths": cleaned,
            "formatted": formatted,
            "count": len(cleaned),
            "mode": "daemon_offline",
        }

    sent = _send_wm_copydata(hwnd, payload)
    if not sent:
        return {
            "ok": False,
            "error": "Invio IPC al daemon AHK fallito o scaduto.",
            "paths": cleaned,
            "formatted": formatted,
            "count": len(cleaned),
            "mode": "ipc_failed",
        }

    return {
        "ok": True,
        "paths": cleaned,
        "formatted": formatted,
        "count": len(cleaned),
        "mode": mode,
    }


def inject_text(text: str, allow_autostart: bool = False) -> Dict[str, Any]:
    cleaned = str(text or "").replace("\x00", "")
    if not cleaned.strip():
        return {
            "ok": False,
            "error": "Nessun testo valido fornito.",
            "text": "",
            "formatted": "",
            "length": 0,
            "mode": "empty",
        }

    payload = "INJECT_TEXT|" + cleaned
    hwnd = _find_ipc_hwnd()
    mode = "hot_ipc"

    if not hwnd and allow_autostart:
        repo_root = Path(__file__).resolve().parent.parent
        daemon_ahk = repo_root / "ahk_suite" / "backoffice_daemon.ahk"
        ahk_exe = _resolve_ahk_exe()
        if ahk_exe and daemon_ahk.is_file():
            try:
                subprocess.Popen(
                    [str(ahk_exe), str(daemon_ahk)],
                    cwd=str(daemon_ahk.parent),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=0x08000000 | 0x00000200,  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
                )
                deadline = time.time() + 2.5
                while time.time() < deadline:
                    time.sleep(0.06)
                    hwnd = _find_ipc_hwnd()
                    if hwnd:
                        mode = "cold_autostart_ipc"
                        break
            except Exception:
                pass

    if not hwnd:
        return {
            "ok": False,
            "error": "Daemon Back-Office AHK non attivo su questo desktop.",
            "text": cleaned,
            "formatted": cleaned,
            "length": len(cleaned),
            "mode": "daemon_offline",
        }

    sent = _send_wm_copydata(hwnd, payload)
    if not sent:
        return {
            "ok": False,
            "error": "Invio IPC al daemon AHK fallito o scaduto.",
            "text": cleaned,
            "formatted": cleaned,
            "length": len(cleaned),
            "mode": "ipc_failed",
        }

    return {
        "ok": True,
        "text": cleaned,
        "formatted": cleaned,
        "length": len(cleaned),
        "mode": mode,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Inietta percorsi file/cartelle o testo nella chat di Antigravity.")
    parser.add_argument("paths", nargs="*", help="Percorsi assoluti di file o cartelle.")
    parser.add_argument("--explorer-selection", action="store_true", help="Inietta la selezione corrente di Esplora Risorse.")
    parser.add_argument("--text", help="Testo/citazione da inserire nella chat di Antigravity.")
    parser.add_argument("--text-stdin", action="store_true", help="Legge il testo UTF-8 da stdin.")
    parser.add_argument("--autostart", action="store_true", help="Avvia backoffice_daemon.ahk se non attivo.")
    parser.add_argument("--json", action="store_true", help="Output JSON strutturato.")
    args = parser.parse_args(argv)

    if args.text is not None or args.text_stdin:
        text_val = sys.stdin.read() if args.text_stdin else str(args.text or "")
        result = inject_text(text_val, allow_autostart=args.autostart)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            if result["ok"]:
                print(f"OK ({result['mode']}): {result['length']} caratteri inviati.")
            else:
                print(f"ERRORE ({result['mode']}): {result.get('error', 'Sconosciuto')}", file=sys.stderr)
        return 0 if result["ok"] else 1

    result = inject_paths(
        args.paths,
        explorer_selection=args.explorer_selection,
        allow_autostart=args.autostart,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        if result["ok"]:
            print(f"OK ({result['mode']}): {result['count']} elementi inviati.")
        else:
            print(f"ERRORE ({result['mode']}): {result.get('error', 'Sconosciuto')}", file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
