#!/usr/bin/env python3
"""
Agent & CLI controller for ahk_suite/antigravity_dock.ahk.
Uses Win32 WM_COPYDATA IPC against hidden window "AntigravityDockManager_IPC"
and reads ahk_suite/dock_state.json for structured status reporting.
"""

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

IPC_WINDOW_TITLE = "AntigravityDockManager_IPC"
WM_COPYDATA = 0x004A
SMTO_ABORTIFHUNG = 0x0002

REPO_ROOT = Path(__file__).resolve().parent.parent
AHK_DIR = REPO_ROOT / "ahk_suite"
DOCK_SCRIPT = AHK_DIR / "antigravity_dock.ahk"
STATE_FILE = AHK_DIR / "dock_state.json"
CMD_FILE = AHK_DIR / "dock_cmd.json"


class COPYDATASTRUCT(ctypes.Structure):
    _fields_ = [
        ("dwData", ctypes.c_size_t),
        ("cbData", wintypes.DWORD),
        ("lpData", ctypes.c_void_p),
    ]


def _get_user32():
    if os.name != "nt":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    return user32


def find_ipc_hwnd() -> int:
    user32 = _get_user32()
    if user32 is None:
        return 0
    hwnd = user32.FindWindowW(None, IPC_WINDOW_TITLE)
    return int(hwnd or 0)


def send_ipc_command(payload: str, timeout_ms: int = 1500) -> tuple[bool, int]:
    user32 = _get_user32()
    if user32 is None:
        return False, 0

    hwnd = find_ipc_hwnd()
    if not hwnd:
        return False, 0

    encoded = (payload + "\x00").encode("utf-16-le")
    buf = ctypes.create_string_buffer(encoded)
    cds = COPYDATASTRUCT()
    cds.dwData = 0
    cds.cbData = len(encoded)
    cds.lpData = ctypes.addressof(buf)

    result = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(
        wintypes.HWND(hwnd),
        WM_COPYDATA,
        0,
        ctypes.addressof(cds),
        SMTO_ABORTIFHUNG,
        timeout_ms,
        ctypes.byref(result),
    )
    return bool(ok), int(result.value)


def is_pid_alive(pid: int) -> bool:
    if os.name != "nt" or not pid or pid <= 0:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    h_proc = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h_proc:
        return False
    try:
        exit_code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code)):
            return False
        return exit_code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(h_proc)


def get_live_dock_pid() -> int:
    state = read_state_file()
    raw_pid = state.get("pid")
    try:
        pid = int(raw_pid)
    except (TypeError, ValueError):
        return 0
    return pid if is_pid_alive(pid) else 0


def send_via_file_inbox(payload: str, timeout_s: float = 1.5) -> tuple[bool, dict]:
    cmd_id = f"{int(time.time() * 1000)}_{os.getpid()}_{time.monotonic_ns() % 100000}"
    tmp_path = CMD_FILE.with_suffix(".json.tmp")
    body = json.dumps({"id": cmd_id, "cmd": payload}, ensure_ascii=False)
    try:
        tmp_path.write_text(body, encoding="utf-8")
        os.replace(tmp_path, CMD_FILE)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
        return False, read_state_file()

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        state = read_state_file()
        if state.get("last_cmd_id") == cmd_id:
            return True, state
        time.sleep(0.03)
    return False, read_state_file()


def read_state_file() -> dict:
    if not STATE_FILE.is_file():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_state_mtime_ns() -> int:
    try:
        return STATE_FILE.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def wait_for_state_refresh(prev_mtime_ns: int, timeout_s: float = 0.65) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        cur_mtime = get_state_mtime_ns()
        if cur_mtime and cur_mtime != prev_mtime_ns:
            data = read_state_file()
            if data:
                return data
        time.sleep(0.03)
    return read_state_file()


def resolve_autohotkey64_exe() -> str | None:
    candidates: list[Path] = []
    for env_var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_var)
        if base:
            candidates.append(Path(base) / "AutoHotkey" / "v2" / "AutoHotkey64.exe")
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "AutoHotkey" / "v2" / "AutoHotkey64.exe")

    for cand in candidates:
        if cand.is_file():
            return str(cand)

    which_path = shutil.which("AutoHotkey64.exe")
    if which_path and Path(which_path).is_file():
        return which_path

    if os.name == "nt":
        try:
            import winreg

            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\AutoHotkey") as key:
                        install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
                        if install_dir:
                            for rel in ("v2\\AutoHotkey64.exe", "AutoHotkey64.exe"):
                                p = Path(install_dir) / rel
                                if p.is_file():
                                    return str(p)
                except OSError:
                    continue
        except ImportError:
            pass
    return None


def print_json(obj: dict, exit_code: int = 0) -> int:
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return exit_code


def cmd_start() -> int:
    if os.name != "nt":
        return print_json({"ok": False, "error": "Antigravity Dock è supportato solo su Windows."}, 1)

    if find_ipc_hwnd():
        prev_mtime = get_state_mtime_ns()
        ok, _ = send_ipc_command("STATUS")
        state = wait_for_state_refresh(prev_mtime, 0.35) if ok else read_state_file()
        return print_json({"ok": True, "already_running": True, **(state or {"running": True})}, 0)

    if get_live_dock_pid() > 0:
        ok, state = send_via_file_inbox("STATUS", 1.2)
        if ok:
            return print_json({"ok": True, "already_running": True, "transport": "file_inbox", **state}, 0)

    if not DOCK_SCRIPT.is_file():
        return print_json({"ok": False, "error": f"Script non trovato: {DOCK_SCRIPT}"}, 1)

    ahk_exe = resolve_autohotkey64_exe()
    if not ahk_exe:
        return print_json(
            {"ok": False, "error": "AutoHotkey64.exe (v2) non trovato. Installa con: winget install AutoHotkey.AutoHotkey"},
            1,
        )

    creation_flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [ahk_exe, str(DOCK_SCRIPT)],
        cwd=str(AHK_DIR),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation_flags,
        close_fds=True,
    )

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if find_ipc_hwnd():
            ok, ret = send_ipc_command("PING")
            if ok and ret == 1:
                time.sleep(0.32)  # allow initial layout pass & state flush
                prev_mtime = get_state_mtime_ns()
                send_ipc_command("STATUS")
                state = wait_for_state_refresh(prev_mtime, 0.4)
                return print_json({"ok": True, "started": True, **(state or {"running": True})}, 0)
        time.sleep(0.06)

    return print_json({"ok": False, "error": "Timeout in attesa di AntigravityDockManager_IPC dopo l'avvio."}, 1)


def cmd_status() -> int:
    if find_ipc_hwnd():
        prev_mtime = get_state_mtime_ns()
        ok, _ = send_ipc_command("STATUS")
        if not ok:
            return print_json({"ok": False, "running": False, "error": "IPC STATUS timeout o fallito."}, 1)
        state = wait_for_state_refresh(prev_mtime, 0.45)
        if not state:
            return print_json({"ok": True, "running": True}, 0)
        return print_json(state, 0)

    if get_live_dock_pid() > 0:
        ok, state = send_via_file_inbox("STATUS", 1.5)
        if ok and state:
            return print_json({"transport": "file_inbox", **state}, 0)
        return print_json({"ok": False, "running": True, "transport": "file_inbox", "error": "Timeout risposta STATUS via dock_cmd.json."}, 1)

    return print_json({"ok": True, "running": False}, 0)


def cmd_mutate(payload: str, command_name: str, silent_if_offline: bool = False) -> int:
    if find_ipc_hwnd():
        prev_mtime = get_state_mtime_ns()
        ok, ipc_ret = send_ipc_command(payload)
        if not ok or ipc_ret == 0:
            return print_json(
                {"ok": False, "running": True, "command": command_name, "ipc_return": ipc_ret, "error": "Comando IPC rifiutato o timeout."},
                1,
            )

        if silent_if_offline and ipc_ret in (2, 3):
            return print_json(
                {
                    "ok": True,
                    "running": True,
                    "skipped": True,
                    "command": command_name,
                    "reason": "auto_expand_disabled" if ipc_ret == 2 else "antigravity_not_focused",
                },
                0,
            )

        state = wait_for_state_refresh(prev_mtime, 0.65)
        return print_json({"ok": True, "command": command_name, "transport": "wm_copydata", **(state or {"running": True})}, 0)

    if get_live_dock_pid() > 0:
        ok, state = send_via_file_inbox(payload, 1.5)
        if not ok:
            return print_json(
                {"ok": False, "running": True, "command": command_name, "transport": "file_inbox", "error": "Timeout risposta via dock_cmd.json."},
                1,
            )
        cmd_res = state.get("last_cmd_result", "")
        if cmd_res == "unknown":
            return print_json(
                {"ok": False, "running": True, "command": command_name, "transport": "file_inbox", "error": "Comando rifiutato dal Dock."},
                1,
            )
        if silent_if_offline and cmd_res in ("skipped_disabled", "skipped_not_focused"):
            return print_json(
                {
                    "ok": True,
                    "running": True,
                    "skipped": True,
                    "command": command_name,
                    "transport": "file_inbox",
                    "reason": "auto_expand_disabled" if cmd_res == "skipped_disabled" else "antigravity_not_focused",
                },
                0,
            )
        return print_json({"ok": True, "command": command_name, "transport": "file_inbox", **state}, 0)

    if silent_if_offline:
        return print_json({"ok": True, "running": False, "skipped": True, "command": command_name}, 0)
    return print_json(
        {
            "ok": False,
            "running": False,
            "command": command_name,
            "error": "Antigravity Dock non attivo. Avvialo con: python tools/dock_control.py start",
        },
        1,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Controllo CLI e agente per ahk_suite/antigravity_dock.ahk (AltSnap-lite & Auto-Dock)."
    )
    sub = parser.add_subparsers(dest="action", required=True)

    for simple in (
        "start",
        "status",
        "on",
        "off",
        "toggle",
        "expand",
        "expand-3016",
        "expand-3016-if-focused",
        "dock",
        "apply",
        "restore",
    ):
        sub.add_parser(simple)

    p_width = sub.add_parser("width", help="Imposta larghezza striscia Antigravity in % (18..52, min 500 DIP auto-applicato; preset default 28, 36, 44)")
    p_width.add_argument("pct", type=int, help="Percentuale larghezza (18..52)")

    p_side = sub.add_parser("side", help="Sposta striscia su 'right' o 'left'")
    p_side.add_argument("side", choices=["right", "left"])

    p_pin = sub.add_parser("pin", help="Attiva/disattiva Always-on-Top su Antigravity ('on' o 'off')")
    p_pin.add_argument("mode", choices=["on", "off", "1", "0"])

    p_bgap = sub.add_parser("bottom-gap", help="Imposta spazio inferiore in px dalla barra delle applicazioni (0..300)")
    p_bgap.add_argument("px", type=int, help="Spazio inferiore in pixel (0..300)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    act = args.action

    if act == "start":
        return cmd_start()
    if act == "status":
        return cmd_status()
    if act in ("on", "off", "toggle", "expand", "dock", "apply", "restore"):
        return cmd_mutate(act.upper(), act)
    if act == "expand-3016":
        return cmd_mutate("EXPAND_3016", act, silent_if_offline=True)
    if act == "expand-3016-if-focused":
        return cmd_mutate("EXPAND_3016_IF_FOCUSED", act, silent_if_offline=True)
    if act == "width":
        if not (18 <= args.pct <= 52):
            return print_json({"ok": False, "error": f"Percentuale non valida ({args.pct}). Intervallo consentito: 18..52."}, 2)
        return cmd_mutate(f"WIDTH|{args.pct}", "width")
    if act == "side":
        return cmd_mutate(f"SIDE|{args.side}", "side")
    if act == "pin":
        val = "1" if args.mode in ("on", "1") else "0"
        return cmd_mutate(f"PIN|{val}", "pin")
    if act == "bottom-gap":
        if not (0 <= args.px <= 300):
            return print_json({"ok": False, "error": f"Spazio inferiore non valido ({args.px}). Intervallo consentito: 0..300."}, 2)
        return cmd_mutate(f"BOTTOM_GAP|{args.px}", "bottom-gap")

    return print_json({"ok": False, "error": f"Azione sconosciuta: {act}"}, 2)


if __name__ == "__main__":
    sys.exit(main())
