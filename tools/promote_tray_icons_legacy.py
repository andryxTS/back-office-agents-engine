#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Promozione icone tray su Windows 10 / Windows 11 21H2 (CurrentBuild < 22621).

Su Windows 11 22H2+ (Build >= 22621) si usa HKCU:\\Control Panel\\NotifyIconSettings.
Su Build < 22621 Windows usa ancora:
  HKCU\\Software\\Classes\\Local Settings\\Software\\Microsoft\\Windows\\CurrentVersion\\TrayNotify\\IconStreams
(header 20 byte + entry da 1640 byte, path/tooltip in UTF-16LE codificati ROT13, vis uint32 a +528:
 2 = sempre visibile, 0 = overflow).

Per forzare il flush delle icone vive da Explorer in IconStreams si invia
WM_COMMAND/0x05B4 (uscita pulita Explorer), si aggiorna IconStreams con backup in %TEMP%
e si riavvia SEMPRE explorer.exe nel blocco finally.
"""

from __future__ import annotations

import argparse
import codecs
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TRAY_NOTIFY_SUBKEY = (
    r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\TrayNotify"
)
HEADER_SIZE = 20
ENTRY_SIZE = 1640
VIS_OFFSET = 528
TIP_OFFSET = 532
TIP_LEN = 512
WM_EXIT_EXPLORER = 0x05B4


def _shared_temp_dir() -> Path:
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


def _get_windows_build() -> int:
    if sys.platform != "win32":
        return 0
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "CurrentBuild")
            return int(str(val).strip())
    except Exception:
        try:
            return int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
        except Exception:
            return 0


def _decode_rot13_utf16(raw: bytes) -> str:
    txt = raw.decode("utf-16-le", errors="ignore").split("\x00", 1)[0]
    return codecs.decode(txt, "rot_13")


def _target_visibility(path_dec: str, tip_dec: str) -> Optional[int]:
    p_low = path_dec.lower()
    t_low = tip_dec.lower()

    if "autohotkey" in p_low:
        if "antigravity dock" in t_low:
            return 2
        if "back-office agents suite" in t_low:
            return 0
        return None

    if ("python.exe" in p_low or "pythonw.exe" in p_low) and (
        "assistente back-office" in t_low
        or "back-office" in t_low
        or "centro notifiche" in t_low
    ):
        return 2

    if "stopoverlay.exe" in p_low:
        return 2

    return None


def _is_explorer_running() -> bool:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq explorer.exe", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "explorer.exe" in (proc.stdout or "").lower()
    except Exception:
        return False


def _read_icon_streams() -> Tuple[bytes, int]:
    import winreg  # type: ignore

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TRAY_NOTIFY_SUBKEY, 0, winreg.KEY_READ) as key:
        data, reg_type = winreg.QueryValueEx(key, "IconStreams")
        return bytes(data), int(reg_type)


def _write_icon_streams(data: bytes) -> None:
    import winreg  # type: ignore

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TRAY_NOTIFY_SUBKEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "IconStreams", 0, winreg.REG_BINARY, data)


def _patch_icon_streams(data: bytes, dry_run: bool = False) -> Tuple[bytes, List[Dict[str, Any]], int, Optional[str]]:
    if len(data) < HEADER_SIZE or (len(data) - HEADER_SIZE) % ENTRY_SIZE != 0:
        return data, [], 0, f"unexpected_icon_streams_size:{len(data)}"

    buf = bytearray(data)
    count = (len(buf) - HEADER_SIZE) // ENTRY_SIZE
    changes: List[Dict[str, Any]] = []

    for idx in range(count):
        off = HEADER_SIZE + idx * ENTRY_SIZE
        path_dec = _decode_rot13_utf16(bytes(buf[off : off + VIS_OFFSET]))
        cur_vis = int.from_bytes(buf[off + VIS_OFFSET : off + VIS_OFFSET + 4], "little")
        tip_dec = _decode_rot13_utf16(bytes(buf[off + TIP_OFFSET : off + TIP_OFFSET + TIP_LEN]))

        target = _target_visibility(path_dec, tip_dec)
        if target is not None and target != cur_vis:
            if not dry_run:
                buf[off + VIS_OFFSET : off + VIS_OFFSET + 4] = int(target).to_bytes(4, "little")
            changes.append(
                {
                    "index": idx,
                    "path": path_dec,
                    "tooltip": tip_dec[:120],
                    "from": cur_vis,
                    "to": target,
                }
            )

    return bytes(buf), changes, count, None


def run(dry_run: bool = False, no_restart_explorer: bool = False) -> Dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": True, "skipped": True, "reason": "non_windows"}

    build = _get_windows_build()
    if build >= 22621:
        return {
            "ok": True,
            "skipped": True,
            "reason": "build_supports_notify_icon_settings",
            "build": build,
        }

    shell_tray_hwnd = int(ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None) or 0)
    if dry_run or no_restart_explorer:
        try:
            data, _ = _read_icon_streams()
        except OSError as exc:
            return {"ok": False, "build": build, "error": f"read_icon_streams_failed:{exc}"}
        _, changes, count, err = _patch_icon_streams(data, dry_run=True)
        if err:
            return {"ok": False, "build": build, "error": err}
        return {
            "ok": True,
            "dry_run": dry_run,
            "no_restart_explorer": no_restart_explorer,
            "build": build,
            "shell_tray_hwnd": shell_tray_hwnd,
            "entries": count,
            "changes": changes,
        }

    if shell_tray_hwnd == 0:
        return {
            "ok": False,
            "skipped": True,
            "reason": "isolated_desktop_no_shell_tray",
            "build": build,
            "shell_tray_hwnd": 0,
        }

    stopped_explorer = False
    backup_path = _shared_temp_dir() / "IconStreams.bak"
    changes: List[Dict[str, Any]] = []
    entries_count = 0
    write_ok = False
    err_msg: Optional[str] = None

    try:
        # Uscita pulita Explorer per forzare flush di tutte le icone vive in IconStreams
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(shell_tray_hwnd), WM_EXIT_EXPLORER, 0, 0)
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if not _is_explorer_running():
                stopped_explorer = True
                break
            time.sleep(0.25)

        if not stopped_explorer:
            return {
                "ok": False,
                "build": build,
                "shell_tray_hwnd": shell_tray_hwnd,
                "error": "explorer_did_not_exit_gracefully",
            }

        data, _ = _read_icon_streams()
        try:
            backup_path.write_bytes(data)
        except OSError:
            pass

        patched, changes, entries_count, err_msg = _patch_icon_streams(data, dry_run=False)
        if err_msg:
            return {
                "ok": False,
                "build": build,
                "entries": entries_count,
                "backup": str(backup_path),
                "error": err_msg,
            }

        if changes:
            _write_icon_streams(patched)
        write_ok = True
    finally:
        if stopped_explorer or not _is_explorer_running():
            try:
                subprocess.Popen(["explorer.exe"])
            except Exception:
                pass
            time.sleep(1.5)

    explorer_back = _is_explorer_running()
    return {
        "ok": bool(write_ok and explorer_back),
        "build": build,
        "shell_tray_hwnd": shell_tray_hwnd,
        "entries": entries_count,
        "changes": changes,
        "changed_count": len(changes),
        "backup": str(backup_path),
        "explorer_running_after": explorer_back,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Promozione icone tray su Windows Build < 22621 (IconStreams).")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-restart-explorer", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    result = run(dry_run=args.dry_run, no_restart_explorer=args.no_restart_explorer)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
