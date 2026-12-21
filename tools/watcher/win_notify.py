#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/win_notify.py
---------------------------
Notifiche Windows Toast native (PowerShell WinRT, zero dipendenze pip)
e Tray Icon Windows 100% ctypes (user32/shell32) con badge numerico generato via PIL.
"""

from __future__ import annotations

import html as html_lib
import logging
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

_LOGGER = logging.getLogger("backoffice_watcher.win_notify")
_REGISTERED_AUMIDS: set[str] = set()
_AUMID_LOCK = threading.Lock()
_REGISTERED_PROTOCOLS: set[str] = set()
_PROTOCOL_LOCK = threading.Lock()
DEFAULT_TOAST_PROTOCOL_SCHEME = "backoffice-toast"
_NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_SUBPROCESS_KWARGS: Dict[str, Any] = {"creationflags": _NO_WINDOW_FLAG} if _NO_WINDOW_FLAG else {}

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None


def ensure_windows_aumid_registered(
    app_id: str = "Antigravity.BackOffice.Watcher",
    display_name: str = "Assistente Back-Office",
    icon_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Registra in modo idempotente l'AUMID nel Registro HKCU per le notifiche Toast Windows."""
    clean_app_id = str(app_id or "Antigravity.BackOffice.Watcher").strip() or "Antigravity.BackOffice.Watcher"
    clean_name = str(display_name or "Assistente Back-Office").strip() or "Assistente Back-Office"
    if sys.platform != "win32":
        return {"ok": True, "skipped": True, "reason": "non-windows", "app_id": clean_app_id}
    try:
        import winreg

        reg_path = rf"Software\Classes\AppUserModelId\{clean_app_id}"
        resolved_icon = ""
        if icon_path:
            try:
                p_icon = Path(icon_path).expanduser().resolve()
                if p_icon.is_file():
                    resolved_icon = str(p_icon)
            except Exception:
                resolved_icon = ""

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, clean_name)
            winreg.SetValueEx(key, "ShowInSettings", 0, winreg.REG_DWORD, 1)
            if resolved_icon:
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, resolved_icon)

        with _AUMID_LOCK:
            _REGISTERED_AUMIDS.add(clean_app_id)

        return {
            "ok": True,
            "app_id": clean_app_id,
            "display_name": clean_name,
            "icon_uri": resolved_icon,
            "reg_path": f"HKCU\\{reg_path}",
        }
    except Exception as exc:
        _LOGGER.warning("Registrazione AUMID Windows fallita (%s): %s", clean_app_id, exc)
        return {"ok": False, "app_id": clean_app_id, "error": str(exc)}


def ensure_windows_toast_protocol_registered(
    scheme: str = DEFAULT_TOAST_PROTOCOL_SCHEME,
    watcher_script: Optional[Path] = None,
) -> Dict[str, Any]:
    """Registra in modo idempotente il protocollo URI silenzioso HKCU per i pulsanti Toast (es. Postponi)."""
    clean_scheme = str(scheme or DEFAULT_TOAST_PROTOCOL_SCHEME).strip().lower() or DEFAULT_TOAST_PROTOCOL_SCHEME
    if sys.platform != "win32":
        return {"ok": True, "skipped": True, "reason": "non-windows", "scheme": clean_scheme}
    try:
        import winreg

        script_p = (
            Path(watcher_script).expanduser().resolve()
            if watcher_script is not None
            else Path(__file__).resolve().with_name("backoffice_watcher.py")
        )
        py_exe = Path(sys.executable).resolve()
        pyw_exe = py_exe.with_name("pythonw.exe")
        runner = str(pyw_exe if pyw_exe.is_file() else py_exe)
        cmd_val = f'"{runner}" "{script_p}" handle-toast-uri "%1"'

        base_reg = rf"Software\Classes\{clean_scheme}"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, base_reg, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:BackOffice Toast Protocol")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, rf"{base_reg}\shell\open\command", 0, winreg.KEY_SET_VALUE) as cmd_key:
            winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd_val)

        with _PROTOCOL_LOCK:
            _REGISTERED_PROTOCOLS.add(clean_scheme)

        return {
            "ok": True,
            "scheme": clean_scheme,
            "command": cmd_val,
            "reg_path": f"HKCU\\{base_reg}",
        }
    except Exception as exc:
        _LOGGER.warning("Registrazione protocollo Toast Windows fallita (%s): %s", clean_scheme, exc)
        return {"ok": False, "scheme": clean_scheme, "error": str(exc)}


def build_toast_snooze_uri(
    event_id: int,
    minutes: int = 10,
    scheme: str = DEFAULT_TOAST_PROTOCOL_SCHEME,
) -> str:
    """Costruisce l'URI silenzioso per il pulsante Postponi di un avviso Windows."""
    clean_scheme = str(scheme or DEFAULT_TOAST_PROTOCOL_SCHEME).strip().lower() or DEFAULT_TOAST_PROTOCOL_SCHEME
    clean_mins = max(1, min(240, int(minutes or 10)))
    return f"{clean_scheme}://snooze?event={int(event_id)}&minutes={clean_mins}"


def build_toast_ack_uri(
    event_id: int,
    scheme: str = DEFAULT_TOAST_PROTOCOL_SCHEME,
) -> str:
    """Costruisce l'URI silenzioso per segnare come letto e chiudere un avviso Windows senza aprirlo."""
    clean_scheme = str(scheme or DEFAULT_TOAST_PROTOCOL_SCHEME).strip().lower() or DEFAULT_TOAST_PROTOCOL_SCHEME
    return f"{clean_scheme}://ack?event={int(event_id)}"


def build_toast_xml(
    title: str,
    body: str,
    launch_url: Optional[str] = None,
    buttons: Optional[List[Dict[str, str]]] = None,
    body2: Optional[str] = None,
) -> str:
    """Costruisce l'XML ToastGeneric con escaping sicuro per attributi e testo."""
    safe_title = html_lib.escape((title or "Back-Office")[:120])
    safe_body = html_lib.escape((body or "")[:240])
    body2_clean = str(body2 or "").strip()
    body2_xml = f"<text>{html_lib.escape(body2_clean[:200])}</text>" if body2_clean else ""
    launch_attr = ""
    if launch_url:
        launch_attr = f" launch='{html_lib.escape(launch_url, quote=True)}' activationType='protocol'"

    actions_xml = ""
    if buttons:
        btns_parts = []
        for b in buttons[:5]:
            lbl = html_lib.escape(str(b.get("label") or "Apri"), quote=True)
            arg = html_lib.escape(str(b.get("url") or launch_url or "http://127.0.0.1:3016/"), quote=True)
            btns_parts.append(f"<action content='{lbl}' arguments='{arg}' activationType='protocol'/>")
        actions_xml = f"<actions>{''.join(btns_parts)}</actions>"

    return (
        f"<toast{launch_attr}>"
        f"<visual><binding template='ToastGeneric'>"
        f"<text>{safe_title}</text>"
        f"<text>{safe_body}</text>"
        f"{body2_xml}"
        f"</binding></visual>"
        f"{actions_xml}"
        f"</toast>"
    )


def send_windows_toast(
    title: str,
    body: str,
    launch_url: Optional[str] = None,
    buttons: Optional[List[Dict[str, str]]] = None,
    app_id: str = "Antigravity.BackOffice.Watcher",
    body2: Optional[str] = None,
) -> Dict[str, Any]:
    """Invia una notifica Toast Windows nativa tramite WinRT in PowerShell nascosto."""
    if sys.platform != "win32":
        return {"ok": False, "skipped": True, "reason": "non-windows"}

    clean_app_id = str(app_id or "Antigravity.BackOffice.Watcher").strip() or "Antigravity.BackOffice.Watcher"
    with _AUMID_LOCK:
        need_reg = clean_app_id not in _REGISTERED_AUMIDS
    if need_reg:
        ensure_windows_aumid_registered(app_id=clean_app_id)
    app_id = clean_app_id

    if buttons and any(str(b.get("url") or "").startswith(f"{DEFAULT_TOAST_PROTOCOL_SCHEME}://") for b in buttons):
        with _PROTOCOL_LOCK:
            need_proto = DEFAULT_TOAST_PROTOCOL_SCHEME not in _REGISTERED_PROTOCOLS
        if need_proto:
            ensure_windows_toast_protocol_registered(scheme=DEFAULT_TOAST_PROTOCOL_SCHEME)

    toast_xml = build_toast_xml(
        title=title,
        body=body,
        launch_url=launch_url,
        buttons=buttons,
        body2=body2,
    )

    ps_script = f"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
{toast_xml}
'@)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app_id}')
$notifier.Show($toast)
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            **_SUBPROCESS_KWARGS,
        )
        return {"ok": proc.returncode == 0, "stderr": (proc.stderr or "").strip()[:300]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _default_windows_browser_hint() -> str:
    """Legge il browser predefinito HTTP dell'utente da Registro di Windows (brave/chrome/edge)."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        reg_path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
            prog_id, _ = winreg.QueryValueEx(key, "ProgId")
            low = str(prog_id or "").lower()
            if "brave" in low:
                return "brave"
            if "chrome" in low:
                return "chrome"
            if "edge" in low or "msedge" in low:
                return "edge"
    except Exception:
        pass
    return ""


def _find_chromium_app_browser() -> Optional[str]:
    """Individua il browser Chromium disponibile (priorita' al predefinito Windows, poi Brave/Chrome/Edge)."""
    if sys.platform != "win32":
        return None
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    pf86 = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))

    by_family = {
        "brave": [
            shutil.which("brave.exe"),
            str(pf / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
            str(pf86 / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
            str(local_app / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
        ],
        "chrome": [
            shutil.which("chrome.exe"),
            str(pf / "Google" / "Chrome" / "Application" / "chrome.exe"),
            str(pf86 / "Google" / "Chrome" / "Application" / "chrome.exe"),
            str(local_app / "Google" / "Chrome" / "Application" / "chrome.exe"),
        ],
        "edge": [
            shutil.which("msedge.exe"),
            str(pf86 / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(pf / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
        ],
    }

    hint = _default_windows_browser_hint()
    order = []
    if hint in by_family:
        order.append(hint)
    for fam in ("brave", "chrome", "edge"):
        if fam not in order:
            order.append(fam)

    for fam in order:
        for cand in by_family[fam]:
            if cand and Path(cand).is_file():
                return str(cand)
    return None


def _focus_existing_app_window(title_prefix: str = "Centro Back-Office") -> bool:
    """Porta in primo piano una finestra dedicata gia' aperta evitando duplicati."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        found_hwnd = [0]
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: Any, _lparam: Any) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value or ""
            if title.startswith(title_prefix):
                cls_buf = ctypes.create_unicode_buffer(128)
                user32.GetClassNameW(hwnd, cls_buf, 128)
                if "Chrome_WidgetWin" in cls_buf.value or "Mozilla" in cls_buf.value or title == title_prefix:
                    found_hwnd[0] = int(hwnd)
                    return False
            return True

        cb_ref = EnumWindowsProc(_cb)
        user32.EnumWindows(cb_ref, 0)
        hwnd = found_hwnd[0]
        if hwnd:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def find_antigravity_window() -> Optional[Dict[str, Any]]:
    """Individua la finestra principale top-level di Antigravity.exe (read-only, zero focus)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        primary_match: List[Optional[Dict[str, Any]]] = [None]
        fallback_match: List[Optional[Dict[str, Any]]] = [None]
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: Any, _lparam: Any) -> bool:
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                if user32.GetWindow(hwnd, 4):  # GW_OWNER == 4
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                cls_buf = ctypes.create_unicode_buffer(128)
                user32.GetClassNameW(hwnd, cls_buf, 128)
                cls_name = cls_buf.value or ""
                if "Chrome_WidgetWin" not in cls_name:
                    return True

                title_buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, title_buf, length + 1)
                win_title = (title_buf.value or "").strip()
                title_low = win_title.lower()
                if "centro back-office" in title_low:
                    return True

                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_val = int(pid.value)
                exe_path = ""
                if pid_val > 0:
                    hproc = kernel32.OpenProcess(0x1000, False, pid_val)
                    if hproc:
                        try:
                            size = wintypes.DWORD(1024)
                            exe_buf = ctypes.create_unicode_buffer(1024)
                            if kernel32.QueryFullProcessImageNameW(hproc, 0, exe_buf, ctypes.byref(size)):
                                exe_path = exe_buf.value or ""
                        finally:
                            kernel32.CloseHandle(hproc)

                if exe_path.lower().endswith("\\antigravity.exe"):
                    primary_match[0] = {
                        "hwnd": int(hwnd),
                        "title": win_title,
                        "pid": pid_val,
                        "exe": exe_path,
                    }
                    return False

                if fallback_match[0] is None and "antigravity" in title_low:
                    fallback_match[0] = {
                        "hwnd": int(hwnd),
                        "title": win_title,
                        "pid": pid_val,
                        "exe": exe_path,
                    }
            except Exception:
                pass
            return True

        cb_ref = EnumWindowsProc(_cb)
        user32.EnumWindows(cb_ref, 0)
        return primary_match[0] or fallback_match[0]
    except Exception:
        return None


def focus_antigravity_window() -> Dict[str, Any]:
    """Porta in primo piano la finestra di Antigravity.exe (Win32 ctypes puro, zero eccezioni)."""
    if sys.platform != "win32":
        return {"ok": False, "focused": False, "reason": "non-windows"}
    try:
        import ctypes
        from ctypes import wintypes

        target = find_antigravity_window()
        if not target:
            return {"ok": False, "focused": False, "reason": "antigravity_window_not_found"}

        hwnd = int(target["hwnd"])
        win_title = str(target["title"])
        pid = int(target["pid"])

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.SetFocus.argtypes = [wintypes.HWND]
        user32.SetFocus.restype = wintypes.HWND
        user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        user32.AllowSetForegroundWindow.restype = wintypes.BOOL
        user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
        user32.keybd_event.restype = None

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE

        cur_tid = int(kernel32.GetCurrentThreadId() or 0)
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = int(user32.GetWindowThreadProcessId(fg_hwnd, None) or 0) if fg_hwnd else 0
        target_tid = int(user32.GetWindowThreadProcessId(hwnd, None) or 0)

        attached_fg = False
        attached_target = False
        focused = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

            user32.BringWindowToTop(hwnd)
            focused = bool(user32.SetForegroundWindow(hwnd))
            user32.SetFocus(hwnd)

            if not focused:
                user32.AllowSetForegroundWindow(0xFFFFFFFF)
                user32.keybd_event(0x12, 0, 0, 0)  # VK_MENU down
                user32.keybd_event(0x12, 0, 2, 0)  # VK_MENU up
                focused = bool(user32.SetForegroundWindow(hwnd))
                if not focused:
                    user32.ShowWindow(hwnd, 5)  # SW_SHOW
                    user32.BringWindowToTop(hwnd)
        finally:
            if attached_target and target_tid:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg and fg_tid:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

        return {
            "ok": True,
            "focused": bool(focused),
            "hwnd": hwnd,
            "title": win_title,
            "pid": pid,
        }
    except Exception as exc:
        return {"ok": False, "focused": False, "reason": str(exc)}


def find_antigravity_exe() -> Optional[str]:
    """Individua l'eseguibile desktop Antigravity.exe su Windows."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(local_app, "Programs", "antigravity", "Antigravity.exe") if local_app else "",
        r"C:\Program Files\Antigravity\Antigravity.exe",
        shutil.which("Antigravity.exe") or "",
        shutil.which("antigravity") or "",
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return str(Path(cand))
    return None


_ANTIGRAVITY_STRIPPED_ENV_KEYS = frozenset({
    "electron_run_as_node",
    "node_options",
    "node_channel_fd",
    "node_channel_serialization_mode",
})


def _clean_antigravity_gui_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Rimuove le variabili Node/Electron che impedirebbero ad Antigravity.exe di avviarsi come GUI."""
    source = base_env if base_env is not None else os.environ
    return {
        k: v
        for k, v in source.items()
        if str(k).lower() not in _ANTIGRAVITY_STRIPPED_ENV_KEYS
    }


def is_antigravity_process_running() -> bool:
    """Verifica se almeno un processo Antigravity.exe è attivo (anche se chiuso nella System Tray)."""
    if find_antigravity_window() is not None:
        return True
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return False
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
                return False
            while True:
                if str(entry.szExeFile or "").strip().lower() == "antigravity.exe":
                    return True
                if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                    break
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        return False
    return False


def launch_or_focus_antigravity() -> Dict[str, Any]:
    """Porta in primo piano Antigravity.exe oppure lo avvia/ripristina dalla tray (single-instance)."""
    f_res = focus_antigravity_window()
    if f_res.get("focused"):
        return {
            "ok": True,
            "action": "focused",
            "focused": True,
            "message": "Antigravity portato in primo piano.",
        }

    exe = find_antigravity_exe()
    if exe:
        was_running = is_antigravity_process_running()
        try:
            cflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) if os.name == "nt" else 0
            subprocess.Popen(
                [exe],
                env=_clean_antigravity_gui_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=cflags,
                close_fds=True,
            )
            if was_running:
                return {
                    "ok": True,
                    "action": "restored",
                    "focused": True,
                    "exe": exe,
                    "message": "Antigravity portato in primo piano.",
                }
            return {
                "ok": True,
                "action": "launched",
                "focused": True,
                "exe": exe,
                "message": "Avvio di Antigravity in corso...",
            }
        except Exception as exc:
            _LOGGER.warning("Errore avvio Antigravity.exe (%s): %s", exe, exc)
            return {
                "ok": False,
                "error": str(exc),
                "message": "Impossibile avviare Antigravity automaticamente. Aprilo dal menu Start.",
            }

    return {
        "ok": False,
        "error": "antigravity_not_found",
        "message": "Antigravity non trovato su questo PC. Aprilo dal menu Start.",
    }


def ensure_antigravity_running_background() -> Dict[str, Any]:
    """Avvia Antigravity in secondo piano (minimizzato, senza rubare il focus) solo se non è già aperto."""
    if find_antigravity_window() is not None or is_antigravity_process_running():
        return {
            "ok": True,
            "action": "already_running",
            "focused": False,
            "message": "Antigravity è già in esecuzione.",
        }

    exe = find_antigravity_exe()
    if not exe:
        return {
            "ok": False,
            "action": "not_found",
            "focused": False,
            "error": "antigravity_not_found",
        }

    try:
        kwargs: Dict[str, Any] = {
            "env": _clean_antigravity_gui_env(),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            cflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7  # SW_SHOWMINNOACTIVE: avvia minimizzato senza rubare il focus
            kwargs["creationflags"] = cflags
            kwargs["startupinfo"] = si
        subprocess.Popen([exe], **kwargs)
        return {
            "ok": True,
            "action": "launched_background",
            "focused": False,
            "exe": exe,
            "message": "Antigravity avviato in secondo piano.",
        }
    except Exception as exc:
        _LOGGER.warning("Errore avvio Antigravity in secondo piano (%s): %s", exe, exc)
        return {
            "ok": False,
            "action": "error",
            "focused": False,
            "error": str(exc),
        }


def open_in_app_window(url: str, reuse_existing: bool = True) -> Dict[str, Any]:
    """Apre l'interfaccia in finestra app dedicata (riusa esistente se possibile)."""
    target = str(url or "").strip()
    if not target:
        return {"ok": False, "error": "URL mancante."}
    if reuse_existing and "event=" not in target and "settings=" not in target and _focus_existing_app_window("Centro Back-Office"):
        return {"ok": True, "mode": "focused_existing", "message": "Finestra Centro Back-Office portata in primo piano."}
    browser_bin = _find_chromium_app_browser()
    if browser_bin:
        try:
            subprocess.Popen(
                [browser_bin, f"--app={target}", "--window-size=1180,860"],
                **_SUBPROCESS_KWARGS,
            )
            return {"ok": True, "mode": "app_window", "browser": Path(browser_bin).name, "message": "Finestra dedicata aperta."}
        except Exception as exc:
            _LOGGER.warning("Fallback webbrowser dopo errore --app=: %s", exc)
    try:
        webbrowser.open(target)
        return {"ok": True, "mode": "browser", "message": "Aperto nel browser predefinito."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _load_bold_font(size: int) -> Any:
    for cand in (
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path(r"C:\Windows\Fonts\calibrib.ttf"),
    ):
        if cand.is_file():
            try:
                return ImageFont.truetype(str(cand), size=size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def generate_badge_icon_ico(count: int, out_ico_path: Path) -> Path:
    """Genera icona .ico nitida: numero grande a tutta icona se >0, spunta grigia neutra se 0."""
    if Image is None or ImageDraw is None or ImageFont is None:
        raise RuntimeError("PIL (Pillow) non disponibile per generare l'icona tray.")
    out_ico_path = Path(out_ico_path).resolve()
    out_ico_path.parent.mkdir(parents=True, exist_ok=True)

    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if count > 0:
        label = str(count) if count <= 99 else "99+"
        draw.ellipse([4, 4, size - 4, size - 4], fill=(220, 38, 38, 255), outline=(255, 255, 255, 235), width=4)
        font_sz = 80 if len(label) == 1 else (62 if len(label) == 2 else 46)
        font = _load_bold_font(font_sz)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = (size - tw) / 2 - bbox[0]
        ty = (size - th) / 2 - bbox[1] - 2
        draw.text((tx, ty), label, fill=(255, 255, 255, 255), font=font)
    else:
        draw.ellipse([8, 8, size - 8, size - 8], fill=(110, 110, 115, 255), outline=(255, 255, 255, 210), width=4)
        draw.line([(36, 66), (56, 88), (94, 42)], fill=(255, 255, 255, 255), width=14, joint="curve")

    tmp_ico = out_ico_path.with_name(f".{out_ico_path.name}.{os.getpid()}.tmp.ico")
    img.save(str(tmp_ico), format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    os.replace(tmp_ico, out_ico_path)
    return out_ico_path


class WindowsTrayApp:
    """Tray icon nativa Win32 via ctypes (zero pystray) con badge dinamico."""

    WM_USER = 0x0400
    WM_TRAY = WM_USER + 20
    WM_COMMAND = 0x0111
    WM_DESTROY = 0x0002
    WM_LBUTTONUP = 0x0202
    WM_RBUTTONUP = 0x0205
    WM_LBUTTONDBLCLK = 0x0203
    WM_STOP_TRAY = 0x8002

    NIF_MESSAGE = 0x01
    NIF_ICON = 0x02
    NIF_TIP = 0x04
    NIF_GUID = 0x20
    NIM_ADD = 0x00
    NIM_MODIFY = 0x01
    NIM_DELETE = 0x02

    ID_OPEN_CENTER = 1001
    ID_POLL_NOW = 1002
    ID_WAKEUP_LAST = 1003
    ID_MARK_READ = 1004
    ID_OPEN_ARCHIVE = 1005
    ID_EXIT = 1006
    ID_OPEN_SETTINGS = 1007
    ID_TOGGLE_PRESENCE = 1008

    def __init__(
        self,
        icon_dir: Path,
        center_url: str = "http://127.0.0.1:3016/",
        archive_url: str = "http://127.0.0.1:3016/",
        get_unread_count: Optional[Callable[[], int]] = None,
        on_poll_now: Optional[Callable[[], None]] = None,
        on_wakeup_last: Optional[Callable[[], None]] = None,
        on_mark_read: Optional[Callable[[], None]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
        get_presence_paused: Optional[Callable[[], bool]] = None,
        on_toggle_presence: Optional[Callable[[bool], None]] = None,
        on_exit: Optional[Callable[[], None]] = None,
        allow_exit: bool = True,
    ) -> None:
        self.icon_dir = Path(icon_dir).resolve()
        self.center_url = center_url
        self.archive_url = archive_url
        self.get_unread_count = get_unread_count
        self.on_poll_now = on_poll_now
        self.on_wakeup_last = on_wakeup_last
        self.on_mark_read = on_mark_read
        self.on_open_settings = on_open_settings
        self.get_presence_paused = get_presence_paused
        self.on_toggle_presence = on_toggle_presence
        self.on_exit = on_exit
        self.allow_exit = bool(allow_exit)
        self._hwnd = None
        self._hicon = None
        self._wndproc_ref = None
        self._nid = None
        self._use_guid = True
        self._lock = threading.Lock()

    @staticmethod
    def _build_tooltip(unread_count: int, presence_paused: bool = False) -> str:
        if presence_paused:
            if unread_count > 0:
                return f"Assistente Back-Office (Telegram attivo) — {unread_count} nuove notifiche"[:127]
            return "Assistente Back-Office — Gestione su Telegram attiva"[:127]
        if unread_count > 0:
            return f"Assistente Back-Office — {unread_count} nuove notifiche"[:127]
        return "Assistente Back-Office — Nessuna notifica"[:127]

    def _safe_presence_paused(self) -> bool:
        if not self.get_presence_paused:
            return False
        try:
            return bool(self.get_presence_paused())
        except Exception:
            return False

    def build_menu_items(self) -> List[Dict[str, Any]]:
        """Costruisce la lista ordinata e testabile delle voci del menu click destro."""
        unread_now = 0
        if self.get_unread_count:
            try:
                unread_now = int(self.get_unread_count())
            except Exception:
                unread_now = 0
        paused_now = self._safe_presence_paused()
        open_label = f"Apri Centro Back-Office ({unread_now})" if unread_now > 0 else "Apri Centro Back-Office"
        items: List[Dict[str, Any]] = [
            {"type": "item", "id": self.ID_OPEN_CENTER, "label": open_label},
            {"type": "item", "id": self.ID_OPEN_SETTINGS, "label": "Impostazioni..."},
            {"type": "separator"},
        ]
        if self.on_toggle_presence is not None:
            switch_label = (
                "Controllo: Telegram attivo  →  Riprendi su PC"
                if paused_now
                else "Controllo: PC attivo  →  Passa a Telegram"
            )
            items.append({"type": "item", "id": self.ID_TOGGLE_PRESENCE, "label": switch_label})
            items.append({"type": "separator"})
        items.extend(
            [
                {"type": "item", "id": self.ID_POLL_NOW, "label": "Controlla nuove email adesso"},
                {"type": "item", "id": self.ID_WAKEUP_LAST, "label": "Elabora ultima notifica con AI"},
                {"type": "item", "id": self.ID_MARK_READ, "label": "Segna tutto come letto"},
                {"type": "separator"},
                {"type": "item", "id": self.ID_OPEN_ARCHIVE, "label": "Apri Archivio Documenti"},
            ]
        )
        if self.allow_exit:
            items.append({"type": "separator"})
            items.append({"type": "item", "id": self.ID_EXIT, "label": "Chiudi Assistente Notifiche"})
        return items

    @staticmethod
    def _try_promote_tray_icon_win11() -> None:
        """Best-effort per promuovere l'icona in Windows 11 NotifyIconSettings."""
        if sys.platform != "win32":
            return
        try:
            import winreg

            base_path = r"Control Panel\NotifyIconSettings"
            target_guid = "{7e4a9d12-5b3c-4f81-9a2e-6c1d8b4f20a1}"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base_path) as root_key:
                idx = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(root_key, idx)
                    except OSError:
                        break
                    idx += 1
                    try:
                        with winreg.OpenKey(
                            winreg.HKEY_CURRENT_USER,
                            f"{base_path}\\{sub_name}",
                            0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE,
                        ) as sub_key:
                            guid_val = ""
                            tip_val = ""
                            exe_val = ""
                            try:
                                guid_val, _ = winreg.QueryValueEx(sub_key, "IconGuid")
                            except OSError:
                                pass
                            try:
                                tip_val, _ = winreg.QueryValueEx(sub_key, "InitialTooltip")
                            except OSError:
                                pass
                            try:
                                exe_val, _ = winreg.QueryValueEx(sub_key, "ExecutablePath")
                            except OSError:
                                pass
                            guid_str = str(guid_val or "").strip().lower()
                            tip_str = str(tip_val or "")
                            exe_str = str(exe_val or "").lower()
                            if (
                                guid_str == target_guid
                                or "Assistente Back-Office" in tip_str
                                or (("pythonw.exe" in exe_str or "python.exe" in exe_str) and "Back-Office" in tip_str)
                            ):
                                winreg.SetValueEx(sub_key, "IsPromoted", 0, winreg.REG_DWORD, 1)
                    except OSError:
                        continue
        except Exception:
            pass

    def update_badge(self, unread_count: int) -> None:
        if sys.platform != "win32" or not self._hwnd or self._nid is None:
            return
        try:
            ico_path = generate_badge_icon_ico(unread_count, self.icon_dir / f"tray_{min(unread_count, 99)}.ico")
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.DestroyIcon.argtypes = [wintypes.HICON]
            user32.DestroyIcon.restype = wintypes.BOOL

            hicon = user32.LoadImageW(None, str(ico_path), 1, 32, 32, 0x00000010)
            if hicon:
                with self._lock:
                    if not self._hwnd or self._nid is None:
                        user32.DestroyIcon(hicon)
                        return
                    old = self._hicon
                    self._hicon = hicon
                    self._nid.hIcon = hicon
                    self._nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP | (self.NIF_GUID if self._use_guid else 0)
                    self._nid.szTip = self._build_tooltip(unread_count, presence_paused=self._safe_presence_paused())
                    shell32.Shell_NotifyIconW(self.NIM_MODIFY, ctypes.byref(self._nid))
                    if old:
                        user32.DestroyIcon(old)
        except Exception as exc:
            _LOGGER.exception("Errore update_badge tray: %s", exc)

    def stop(self) -> None:
        """Richiede la chiusura pulita della tray icon dal thread chiamante."""
        hwnd = self._hwnd
        if sys.platform == "win32" and hwnd:
            try:
                import ctypes

                ctypes.windll.user32.PostMessageW(hwnd, self.WM_STOP_TRAY, 0, 0)
            except Exception:
                pass

    def run_blocking(self, initial_unread: int = 0) -> None:
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256),
                ("uTimeoutOrVersion", wintypes.UINT),
                ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", GUID),
                ("hBalloonIcon", wintypes.HICON),
            ]

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = wintypes.UINT
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.PostQuitMessage.restype = None
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = LRESULT
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        def _dispatch_command(cmd_id: int) -> None:
            if cmd_id == self.ID_OPEN_CENTER:
                open_in_app_window(self.center_url)
            elif cmd_id == self.ID_OPEN_SETTINGS:
                if self.on_open_settings:
                    threading.Thread(target=self.on_open_settings, daemon=True).start()
                else:
                    open_in_app_window(f"{self.center_url.rstrip('/')}/?settings=1", reuse_existing=False)
            elif cmd_id == self.ID_TOGGLE_PRESENCE and self.on_toggle_presence:
                target_paused = not self._safe_presence_paused()
                threading.Thread(target=self.on_toggle_presence, args=(target_paused,), daemon=True).start()
            elif cmd_id == self.ID_POLL_NOW and self.on_poll_now:
                threading.Thread(target=self.on_poll_now, daemon=True).start()
            elif cmd_id == self.ID_WAKEUP_LAST and self.on_wakeup_last:
                threading.Thread(target=self.on_wakeup_last, daemon=True).start()
            elif cmd_id == self.ID_MARK_READ and self.on_mark_read:
                threading.Thread(target=self.on_mark_read, daemon=True).start()
            elif cmd_id == self.ID_OPEN_ARCHIVE:
                webbrowser.open(self.archive_url)
            elif cmd_id == self.ID_EXIT:
                if self.on_exit:
                    self.on_exit()
                user32.PostQuitMessage(0)

        def _show_menu(hwnd: Any) -> None:
            menu = user32.CreatePopupMenu()
            for entry in self.build_menu_items():
                if entry.get("type") == "separator":
                    user32.AppendMenuW(menu, 0x800, 0, None)
                else:
                    user32.AppendMenuW(menu, 0x0, int(entry["id"]), str(entry["label"]))
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            # TPM_RETURNCMD (0x0100) | TPM_RIGHTBUTTON (0x0002) restituisce direttamente l'ID selezionato
            cmd_id = int(user32.TrackPopupMenu(menu, 0x0102, pt.x, pt.y, 0, hwnd, None) or 0)
            user32.PostMessageW(hwnd, 0x0000, 0, 0)
            user32.DestroyMenu(menu)
            if cmd_id:
                _dispatch_command(cmd_id)

        wm_taskbar_created = int(user32.RegisterWindowMessageW("TaskbarCreated") or 0)

        def _wndproc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
            try:
                if wm_taskbar_created and msg == wm_taskbar_created and self._nid is not None:
                    with self._lock:
                        shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self._nid))
                    self._try_promote_tray_icon_win11()
                    return 0
                if msg == self.WM_TRAY:
                    if lparam == self.WM_RBUTTONUP:
                        _show_menu(hwnd)
                    elif lparam in (self.WM_LBUTTONUP, self.WM_LBUTTONDBLCLK):
                        open_in_app_window(self.center_url)
                    return 0
                if msg == self.WM_COMMAND:
                    _dispatch_command(wparam & 0xFFFF)
                    return 0
                if msg == self.WM_STOP_TRAY:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == self.WM_DESTROY:
                    self._hwnd = None
                    user32.PostQuitMessage(0)
                    return 0
            except Exception as exc:
                _LOGGER.exception("Errore _wndproc tray: %s", exc)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "AntigravityBackOfficeWatcherTray"
        self._wndproc_ref = WNDPROC(_wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, cls_name, "Assistente Back-Office", 0, 0, 0, 0, 0, None, None, hinst, None)
        ico_path = generate_badge_icon_ico(initial_unread, self.icon_dir / f"tray_{min(initial_unread, 99)}.ico")
        self._hicon = user32.LoadImageW(None, str(ico_path), 1, 32, 32, 0x00000010)

        tray_guid = GUID(
            0x7E4A9D12,
            0x5B3C,
            0x4F81,
            (ctypes.c_ubyte * 8)(0x9A, 0x2E, 0x6C, 0x1D, 0x8B, 0x4F, 0x20, 0xA1),
        )
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP | self.NIF_GUID
        nid.uCallbackMessage = self.WM_TRAY
        nid.hIcon = self._hicon
        nid.guidItem = tray_guid
        nid.szTip = self._build_tooltip(initial_unread, presence_paused=self._safe_presence_paused())
        self._nid = nid
        self._use_guid = True
        self._hwnd = hwnd
        self._try_promote_tray_icon_win11()
        if not shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self._nid)):
            self._use_guid = False
            self._nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
            if not shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(self._nid)):
                _LOGGER.error("Shell_NotifyIconW(NIM_ADD) fallito")
        self._try_promote_tray_icon_win11()
        t_promote = threading.Timer(1.0, self._try_promote_tray_icon_win11)
        t_promote.daemon = True
        t_promote.start()

        msg_struct = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg_struct))
            user32.DispatchMessageW(ctypes.byref(msg_struct))

        shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self._nid))
        if self._hicon:
            user32.DestroyIcon(self._hicon)
