#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/os_vision.py
------------------
Motore di produzione portabile OS Vision a 3 livelli (Cascade) per Windows 10/11:
- Tier 1 (Sidecar Fast-Path): interrogazione HTTP timeout 0.5s su :3016 (/api/active-context).
- Tier 2 (OS Observe): Win32 Z-Order DPI-Aware V2, occlusione 2D esatta, dialoghi #32770,
  COM Explorer multi-tab (IT/EN) + Office ROT, UIA Browser URL/Tab (IT/EN),
  e risoluzione automatica percorsi documenti da titolo finestra (Explorer -> :3016 -> es.exe -> FTS5).
- Tier 3 (Capture Screens - Piano C): cattura GDI BitBlt multi-monitor DPI-Aware V2 silenziosa,
  con encoder PNG Pillow opzionale e fallback pure-Python stdlib (zlib + struct) ad alte prestazioni.

Progettato per essere 100% portabile su qualsiasi PC Windows 10/11 senza dipendenze pip obbligatorie
né percorsi hardcoded specifici della macchina.
"""

import argparse
import ctypes
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

# Forza codifica UTF-8 su console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

IS_WINDOWS = os.name == "nt"

_SCRIPT_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPT_REPO_ROOT not in sys.path:
    sys.path.insert(0, _SCRIPT_REPO_ROOT)

from tools.workspace_paths import get_engine_root, get_nas_search_index_db

REPO_ROOT = str(get_engine_root())
DEFAULT_FTS5_DB = str(get_nas_search_index_db())
DEFAULT_SCREENS_DIR = os.path.join(tempfile.gettempdir(), "antigravity_os_vision_screens")

SIDECAR_ENDPOINTS = (
    (3016, "http://127.0.0.1:3016/api/active-context"),
)
SIDECAR_LIST_DOCS_URL = "http://127.0.0.1:3016/api/list-docs?meta=1"

try:
    from PIL import Image as PILImage
    HAS_PILLOW = True
except ImportError:
    PILImage = None
    HAS_PILLOW = False


# ---------------------------------------------------------------------------
# Costanti Win32 & Classificazione Applicazioni
# ---------------------------------------------------------------------------
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MONITOR_DEFAULTTONEAREST = 2
MDT_EFFECTIVE_DPI = 0
DESKTOP_ALL_ACCESS = 0x01FF
UOI_NAME = 2

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
RASTER_OP = SRCCOPY | CAPTUREBLT
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

SHELL_EXCLUDED_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "IME",
    "MSCTFIME UI",
    "NotifyIconOverflowWindow",
}

BROWSER_PROCESS_TOKENS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi")
PDF_VIEWER_TOKENS = ("acro", "sumatra", "foxit", "pdf")
EDITOR_TOKENS = ("code", "notepad", "sublime", "cursor", "devenv")
OFFICE_TOKENS = ("winword", "excel", "powerpnt", "soffice")
COMM_TOKENS = ("telegram", "whatsapp", "slack", "teams", "discord")

DOC_EXTENSIONS = (
    ".xml.p7m", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pdf", ".xml", ".p7m",
    ".sqlite", ".db", ".eml", ".ics", ".vcf", ".pptx", ".ppt", ".odt", ".ods",
    ".odp", ".rtf", ".txt", ".md", ".json", ".log", ".py", ".ts", ".tsx", ".js",
    ".jsx", ".html", ".htm",
)

APP_TITLE_SUFFIXES = (
    "LibreOffice Writer",
    "LibreOffice Calc",
    "LibreOffice Impress",
    "LibreOffice Draw",
    "LibreOffice",
    "OpenOffice Writer",
    "OpenOffice Calc",
    "Microsoft Word",
    "Microsoft Excel",
    "Microsoft PowerPoint",
    "WPS Writer",
    "WPS Spreadsheets",
    "SumatraPDF",
    "Adobe Acrobat Reader DC",
    "Adobe Acrobat Reader",
    "Adobe Acrobat",
    "Adobe Reader",
    "Foxit PDF Reader",
    "Foxit Reader",
    "PDF-XChange Editor",
    "Nitro PDF",
    "Blocco note",
    "Notepad++",
    "Notepad",
    "WordPad",
    "Visual Studio Code",
    "VS Code",
    "Sublime Text",
    "Cursor",
    "Word",
    "Excel",
    "PowerPoint",
)

GENERIC_UNTITLED_NAMES = {
    "", "senza titolo", "untitled", "nuovo documento", "new document",
    "documento1", "document1", "cartel1", "book1", "foglio1", "sheet1",
    "presentazione1", "presentation1", "new tab", "nuova scheda",
}


# ---------------------------------------------------------------------------
# Strutture & Binding Win32 (condivisi tra Tier 2 e Tier 3)
# ---------------------------------------------------------------------------
class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


if IS_WINDOWS:
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM
    )
else:
    WNDENUMPROC = None
    MONITORENUMPROC = None

_WIN32_APIS = None
_DPI_STATE = None


def _get_win32_apis():
    """Carica e configura una sola volta le DLL e le firme Win64 per user32/gdi32/dwmapi/shcore/kernel32."""
    global _WIN32_APIS
    if _WIN32_APIS is not None:
        return _WIN32_APIS
    if not IS_WINDOWS:
        raise RuntimeError("Le funzioni OS Vision Win32 richiedono Windows.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # kernel32
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    # user32 desktop & windows
    user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenDesktopW.restype = wintypes.HANDLE
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    user32.SetThreadDesktop.restype = wintypes.BOOL
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.restype = wintypes.BOOL
    user32.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
    ]
    user32.GetUserObjectInformationW.restype = wintypes.BOOL
    user32.EnumDesktopWindows.argtypes = [wintypes.HANDLE, WNDENUMPROC, wintypes.LPARAM]
    user32.EnumDesktopWindows.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    if hasattr(user32, "SetProcessDpiAwarenessContext"):
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
    if hasattr(user32, "SetProcessDPIAware"):
        user32.SetProcessDPIAware.argtypes = []
        user32.SetProcessDPIAware.restype = wintypes.BOOL
    if hasattr(user32, "GetDpiForSystem"):
        user32.GetDpiForSystem.argtypes = []
        user32.GetDpiForSystem.restype = wintypes.UINT

    # gdi32
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT
    ]
    gdi32.GetDIBits.restype = ctypes.c_int

    # dwmapi & shcore
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
    shcore.SetProcessDpiAwareness.restype = ctypes.c_long
    shcore.GetDpiForMonitor.argtypes = [
        wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)
    ]
    shcore.GetDpiForMonitor.restype = ctypes.c_long

    _WIN32_APIS = (user32, gdi32, dwmapi, shcore, kernel32)
    return _WIN32_APIS


def ensure_dpi_awareness():
    """Inizializza Per-Monitor DPI Awareness V2 con fallback tracciati (eseguito una volta)."""
    global _DPI_STATE
    if _DPI_STATE is not None:
        return _DPI_STATE

    user32, _, _, shcore, _ = _get_win32_apis()
    diagnostics = []

    if hasattr(user32, "SetProcessDpiAwarenessContext"):
        try:
            ctypes.set_last_error(0)
            if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
                _DPI_STATE = ("Per-Monitor V2 (SetProcessDpiAwarenessContext(-4))", diagnostics)
                return _DPI_STATE
            err = ctypes.get_last_error()
            diagnostics.append({
                "source": "SetProcessDpiAwarenessContext",
                "error_code": err,
                "message": f"SetProcessDpiAwarenessContext(-4) ha restituito False (Win32 error {err})",
            })
        except Exception as exc:
            diagnostics.append({"source": "SetProcessDpiAwarenessContext", "message": str(exc)})

    try:
        hr = shcore.SetProcessDpiAwareness(2)
        if hr == 0:
            _DPI_STATE = ("Per-Monitor V1 (SetProcessDpiAwareness(2))", diagnostics)
            return _DPI_STATE
        diagnostics.append({
            "source": "SetProcessDpiAwareness",
            "hresult": f"0x{hr & 0xFFFFFFFF:08X}",
            "message": f"SetProcessDpiAwareness(2) fallito con HRESULT 0x{hr & 0xFFFFFFFF:08X}",
        })
    except Exception as exc:
        diagnostics.append({"source": "SetProcessDpiAwareness", "message": str(exc)})

    if hasattr(user32, "SetProcessDPIAware"):
        try:
            ctypes.set_last_error(0)
            if user32.SetProcessDPIAware():
                _DPI_STATE = ("System DPI Aware (SetProcessDPIAware)", diagnostics)
                return _DPI_STATE
            err = ctypes.get_last_error()
            diagnostics.append({
                "source": "SetProcessDPIAware",
                "error_code": err,
                "message": f"SetProcessDPIAware() ha restituito False (Win32 error {err})",
            })
        except Exception as exc:
            diagnostics.append({"source": "SetProcessDPIAware", "message": str(exc)})

    _DPI_STATE = ("DPI Awareness non confermata (fallback/errore)", diagnostics)
    return _DPI_STATE


def _get_desktop_name(h_desktop):
    """Restituisce il nome testuale dell'handle desktop Win32 oppure stringa vuota."""
    if not h_desktop:
        return ""
    user32, _, _, _, _ = _get_win32_apis()
    buf = ctypes.create_unicode_buffer(256)
    needed = wintypes.DWORD(0)
    if user32.GetUserObjectInformationW(h_desktop, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
        return buf.value.strip()
    return ""


class InteractiveDesktopScope:
    """
    Context manager condiviso per agganciare temporaneamente il thread corrente al desktop
    interattivo ('default' / InputDesktop), garantendo ripristino e CloseDesktop in __exit__.
    """

    def __init__(self, errors, diagnostics, prefer_input_first=False):
        self.errors = errors
        self.diagnostics = diagnostics
        self.prefer_input_first = prefer_input_first
        self.h_desktop = None
        self.orig_desktop = None
        self.switched = False
        self.note = ""

    def __enter__(self):
        user32, _, _, _, kernel32 = _get_win32_apis()
        self.orig_desktop = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
        orig_name = _get_desktop_name(self.orig_desktop)

        if orig_name.lower() == "default":
            self.h_desktop = self.orig_desktop
            self.switched = False
            self.note = "Thread già sul desktop interattivo 'default'"
            return self

        if self.prefer_input_first:
            attempts = [("input", lambda: user32.OpenInputDesktop(0, False, DESKTOP_ALL_ACCESS)),
                        ("default", lambda: user32.OpenDesktopW("default", 0, False, DESKTOP_ALL_ACCESS))]
        else:
            attempts = [("default", lambda: user32.OpenDesktopW("default", 0, False, DESKTOP_ALL_ACCESS)),
                        ("input", lambda: user32.OpenInputDesktop(0, False, DESKTOP_ALL_ACCESS))]

        desktop_source = None
        opened_handle = None
        attempt_notes = []
        for label, opener in attempts:
            ctypes.set_last_error(0)
            h = opener()
            if h:
                opened_handle = h
                desktop_source = label
                break
            err = ctypes.get_last_error()
            attempt_notes.append(f"{label} Win32 error {err}")

        if not opened_handle:
            msg = f"Impossibile aprire desktop interattivo ({'; '.join(attempt_notes)})"
            self.errors.append({"source": "InteractiveDesktop", "message": msg})
            self.note = msg
            self.h_desktop = self.orig_desktop
            return self

        self.h_desktop = opened_handle
        ctypes.set_last_error(0)
        self.switched = bool(user32.SetThreadDesktop(opened_handle))
        if not self.switched:
            err_set = ctypes.get_last_error()
            msg = f"SetThreadDesktop('{desktop_source}') da '{orig_name}' ha restituito Win32 error {err_set}"
            # Error 170 (ERROR_BUSY) è spesso innocuo su thread già legati a finestre/COM
            if err_set == 170:
                self.diagnostics.append({"source": "SetThreadDesktop", "error_code": err_set, "message": msg})
            else:
                self.errors.append({"source": "SetThreadDesktop", "error_code": err_set, "message": msg})
            self.note = msg
            # Mantieni comunque l'handle valido per EnumDesktopWindows se serve, verrà chiuso in __exit__
            return self

        self.note = f"Switch al desktop '{desktop_source}' riuscito"
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        user32, _, _, _, _ = _get_win32_apis()
        if self.switched and self.orig_desktop:
            ctypes.set_last_error(0)
            if not user32.SetThreadDesktop(self.orig_desktop):
                err = ctypes.get_last_error()
                self.diagnostics.append({
                    "source": "SetThreadDesktop(restore)",
                    "error_code": err,
                    "message": f"Ripristino desktop originale fallito (Win32 error {err})",
                })
        if self.h_desktop and self.h_desktop != self.orig_desktop:
            ctypes.set_last_error(0)
            if not user32.CloseDesktop(self.h_desktop):
                err = ctypes.get_last_error()
                self.diagnostics.append({
                    "source": "CloseDesktop",
                    "error_code": err,
                    "message": f"CloseDesktop fallito (Win32 error {err})",
                })
        return False


def enumerate_monitors(errors):
    """
    Enumera tutti i monitor attivi restituendo DPI reale, scaling %, rettangoli fisici,
    area di lavoro e coordinate logiche coerenti con il desktop virtuale.
    """
    user32, _, _, shcore, _ = _get_win32_apis()
    monitors = []

    def mon_cb(h_monitor, hdc, lprc_monitor, dw_data):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        ctypes.set_last_error(0)
        if not user32.GetMonitorInfoW(h_monitor, ctypes.byref(mi)):
            err = ctypes.get_last_error()
            errors.append({
                "source": "GetMonitorInfoW",
                "error_code": err,
                "message": f"GetMonitorInfoW fallito per monitor {int(h_monitor)} (Win32 error {err})",
            })
            return True

        dpi_x = wintypes.UINT(96)
        dpi_y = wintypes.UINT(96)
        try:
            hr = shcore.GetDpiForMonitor(h_monitor, MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
            if hr != 0 and hasattr(user32, "GetDpiForSystem"):
                sys_dpi = user32.GetDpiForSystem()
                if sys_dpi > 0:
                    dpi_x.value = sys_dpi
        except Exception as exc:
            errors.append({"source": "GetDpiForMonitor", "device": mi.szDevice, "message": str(exc)})

        val_dpi = dpi_x.value if dpi_x.value > 0 else 96
        scaling_pct = int(round((val_dpi / 96.0) * 100))
        scale_factor = scaling_pct / 100.0

        rc = mi.rcMonitor
        rc_work = mi.rcWork
        phys_w = rc.right - rc.left
        phys_h = rc.bottom - rc.top
        log_w = int(round(phys_w / scale_factor)) if scale_factor > 0 else phys_w
        log_h = int(round(phys_h / scale_factor)) if scale_factor > 0 else phys_h

        phys_rect = {
            "left": rc.left,
            "top": rc.top,
            "right": rc.right,
            "bottom": rc.bottom,
            "width": phys_w,
            "height": phys_h,
        }
        work_rect = {
            "left": rc_work.left,
            "top": rc_work.top,
            "right": rc_work.right,
            "bottom": rc_work.bottom,
            "width": rc_work.right - rc_work.left,
            "height": rc_work.bottom - rc_work.top,
        }
        log_rect = {
            "left": rc.left,
            "top": rc.top,
            "right": rc.left + log_w,
            "bottom": rc.top + log_h,
            "width": log_w,
            "height": log_h,
        }

        monitors.append({
            "h_monitor": int(h_monitor),
            "hmonitor": int(h_monitor),
            "device": mi.szDevice,
            "device_name": mi.szDevice,
            "is_primary": bool(mi.dwFlags & 1),
            "dpi": val_dpi,
            "scaling_pct": scaling_pct,
            "rc_monitor": phys_rect,
            "rc_work": work_rect,
            "physical_rect": phys_rect,
            "work_area_rect": work_rect,
            "logical_rect": log_rect,
        })
        return True

    ctypes.set_last_error(0)
    if not user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(mon_cb), 0):
        err = ctypes.get_last_error()
        errors.append({
            "source": "EnumDisplayMonitors",
            "error_code": err,
            "message": f"EnumDisplayMonitors fallito (Win32 error {err})",
        })

    monitors.sort(key=lambda m: (not m["is_primary"], m["rc_monitor"]["left"], m["rc_monitor"]["top"]))
    for idx, mon in enumerate(monitors, start=1):
        mon["monitor_index"] = idx
        mon["index"] = idx

    return monitors


# ---------------------------------------------------------------------------
# Tier 1: Sidecar Fast-Path (:3016)
# ---------------------------------------------------------------------------
def _fetch_json_http(url, timeout=0.5):
    """Esegue GET HTTP con timeout breve e restituisce (ok, payload_dict, error_str)."""
    req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return True, json.loads(raw), None
    except urllib.error.HTTPError as exc:
        return False, None, f"HTTP {exc.code}"
    except Exception as exc:
        return False, None, str(exc)


def _extract_sidecar_doc_refs(client):
    """Estrae i riferimenti documento/file aperti da un client telemetry sidecar."""
    if not isinstance(client, dict):
        return []
    refs = []
    for key in ("fullPath", "resolvedPath", "file", "left", "right", "gdoc", "gsheet", "docId", "sheetId"):
        val = client.get(key)
        if isinstance(val, str) and val.strip():
            refs.append((key, val.strip()))
    return refs


def _is_valid_active_sidecar_client(client):
    """Verifica che il client sia visibile, non-launcher, non-embed e con documento/file valido aperto."""
    if not isinstance(client, dict):
        return False
    if client.get("visible") is not True:
        return False
    if client.get("embed") is True:
        return False
    view = str(client.get("view") or "").strip().lower()
    if view == "launcher":
        return False
    refs = _extract_sidecar_doc_refs(client)
    return len(refs) > 0


def _pick_best_sidecar_client(payload):
    """Seleziona il miglior client attivo non-launcher visibile dal payload /api/active-context."""
    if not isinstance(payload, dict) or not payload.get("isOpen"):
        return None
    active = payload.get("activeClient")
    if _is_valid_active_sidecar_client(active):
        return active
    clients = payload.get("clients") or []
    if isinstance(clients, list):
        valid = [c for c in clients if _is_valid_active_sidecar_client(c)]
        if valid:
            valid.sort(
                key=lambda c: (
                    1 if c.get("focused") else 0,
                    c.get("lastSeenAt") or 0,
                ),
                reverse=True,
            )
            return valid[0]
    return None


def probe_sidecar_tier1(timeout=0.5):
    """
    Interroga il sidecar locale :3016 (/api/active-context, timeout 0.5s).
    Ritorna un dizionario diagnostico + eventuale client attivo valido trovato.
    """
    t0 = time.perf_counter()
    port_results = {}

    endpoints = list(SIDECAR_ENDPOINTS)

    with ThreadPoolExecutor(max_workers=len(endpoints)) as pool:
        futures = {
            port: pool.submit(_fetch_json_http, url, timeout)
            for port, url in endpoints
        }
        for port, fut in futures.items():
            ok, data, err = fut.result()
            port_results[str(port)] = {
                "reachable": ok,
                "error": err,
                "is_open": bool(data.get("isOpen")) if isinstance(data, dict) else False,
                "top_level_count": data.get("topLevelCount", 0) if isinstance(data, dict) else 0,
                "payload": data,
            }

    best_match = None
    for port, _ in endpoints:
        info = port_results[str(port)]
        if not info["reachable"] or not info["payload"]:
            continue
        client = _pick_best_sidecar_client(info["payload"])
        if client is not None:
            best_match = (port, client)
            break

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    summary_ports = {}
    for p_str, info in port_results.items():
        ac = (info.get("payload") or {}).get("activeClient") if isinstance(info.get("payload"), dict) else None
        summary_ports[p_str] = {
            "reachable": info["reachable"],
            "is_open": info["is_open"],
            "active_view": ac.get("view") if isinstance(ac, dict) else None,
            "active_file": (ac.get("fullPath") or ac.get("resolvedPath") or ac.get("file")) if isinstance(ac, dict) else None,
            "error": info["error"],
        }

    return {
        "timing_ms": elapsed_ms,
        "matched_port": best_match[0] if best_match else None,
        "selected_client": best_match[1] if best_match else None,
        "ports": summary_ports,
    }


def _build_tier1_cascade_result(probe_info):
    """Costruisce il payload JSON finale quando Tier 1 Sidecar soddisfa la richiesta."""
    port = probe_info["matched_port"]
    client = probe_info["selected_client"]
    src_label = f"tier1_sidecar_{port}"

    resolved_docs = []
    primary_path = client.get("fullPath") or client.get("resolvedPath") or client.get("file")
    if primary_path:
        resolved_docs.append({
            "hwnd": None,
            "process_name": f"sidecar:{port}",
            "window_title": f"Back-Office Suite :{port} ({client.get('view') or 'doc'})",
            "candidate_name": os.path.basename(str(primary_path).replace("/", os.sep)),
            "resolved_path": primary_path,
            "resolution_source": src_label,
            "z_index": 0,
        })
    for split_key in ("left", "right"):
        sval = client.get(split_key)
        if isinstance(sval, str) and sval.strip():
            resolved_docs.append({
                "hwnd": None,
                "process_name": f"sidecar:{port}",
                "window_title": f"Split-View {split_key} :{port}",
                "candidate_name": os.path.basename(sval.strip().replace("/", os.sep)),
                "resolved_path": sval.strip(),
                "resolution_source": src_label,
                "z_index": 0,
            })
    for cloud_key in ("gdoc", "gsheet", "docId", "sheetId"):
        cval = client.get(cloud_key)
        if isinstance(cval, str) and cval.strip() and not resolved_docs:
            resolved_docs.append({
                "hwnd": None,
                "process_name": f"sidecar:{port}",
                "window_title": f"Cloud Suite :{port} ({cloud_key})",
                "candidate_name": cval.strip(),
                "resolved_path": cval.strip(),
                "resolution_source": src_label,
                "z_index": 0,
            })

    doc_label = primary_path or (resolved_docs[0]["resolved_path"] if resolved_docs else client.get("view"))
    summary = (
        f"=== OS VISION TIER 1 FAST-PATH (Sidecar :{port}) ===\n"
        f"⏱️ Tempo probe Tier 1: {probe_info['timing_ms']} ms\n"
        f"📄 Documento attivo visibile: '{doc_label}' (view={client.get('view')}, focused={client.get('focused')})\n"
        f"⚡ COM/UIA/GDI saltati automaticamente."
    )

    return {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "tier_used": "tier1_sidecar",
        "tier1_sidecar": probe_info,
        "resolved_documents": resolved_docs,
        "errors": [],
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Tier 2: Win32 Z-Order, Occlusione, COM Explorer/Office, UIA Browser
# ---------------------------------------------------------------------------
def classify_app_category(process_name, exe_path, title, class_name=""):
    """Classifica la categoria funzionale della finestra."""
    if class_name == "#32770":
        return "file_dialog"
    p = (process_name or "").lower()
    if any(b in p for b in BROWSER_PROCESS_TOKENS):
        return "browser"
    if any(pdf in p for pdf in PDF_VIEWER_TOKENS):
        return "pdf_viewer"
    if any(ed in p for ed in EDITOR_TOKENS):
        return "editor"
    if any(off in p for off in OFFICE_TOKENS):
        return "office"
    if any(comm in p for comm in COMM_TOKENS):
        return "communication"
    if "explorer" in p:
        return "file_manager"
    return "other"


def _get_monitor_index_for_window(hwnd, monitors):
    """Restituisce il monitor_index della finestra tramite MonitorFromWindow."""
    user32, _, _, _, _ = _get_win32_apis()
    h_mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    for m in monitors:
        if m["h_monitor"] == int(h_mon):
            return m["monitor_index"]
    return 1 if monitors else 0


def get_window_details(hwnd, fg_hwnd, monitors, errors, logged_pid_errors=None, logged_dwm_errors=None):
    """Estrae i metadati Win32 completi della finestra (coordinate fisiche DPI-aware)."""
    user32, _, dwmapi, _, kernel32 = _get_win32_apis()
    if logged_pid_errors is None:
        logged_pid_errors = set()
    if logged_dwm_errors is None:
        logged_dwm_errors = set()

    length = user32.GetWindowTextLengthW(hwnd)
    title = ""
    if length > 0:
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()

    class_buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buf, 256)
    class_name = class_buf.value

    rect = RECT()
    ctypes.set_last_error(0)
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        err = ctypes.get_last_error()
        errors.append({
            "source": "GetWindowRect",
            "hwnd": int(hwnd),
            "error_code": err,
            "message": f"GetWindowRect fallito per HWND {int(hwnd)} (Win32 error {err})",
        })
    w = rect.right - rect.left
    h = rect.bottom - rect.top

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe_path = ""
    if pid.value > 0:
        ctypes.set_last_error(0)
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h_proc:
            try:
                buf_size = wintypes.DWORD(1024)
                path_buf = ctypes.create_unicode_buffer(1024)
                ctypes.set_last_error(0)
                if kernel32.QueryFullProcessImageNameW(h_proc, 0, path_buf, ctypes.byref(buf_size)):
                    exe_path = path_buf.value
                else:
                    err_q = ctypes.get_last_error()
                    if pid.value not in logged_pid_errors:
                        logged_pid_errors.add(pid.value)
                        errors.append({
                            "source": "QueryFullProcessImageNameW",
                            "hwnd": int(hwnd),
                            "pid": pid.value,
                            "error_code": err_q,
                            "message": f"QueryFullProcessImageNameW fallito per PID {pid.value} (Win32 error {err_q})",
                        })
            finally:
                kernel32.CloseHandle(h_proc)
        else:
            err_op = ctypes.get_last_error()
            if pid.value not in logged_pid_errors and err_op != 5:
                logged_pid_errors.add(pid.value)
                errors.append({
                    "source": "OpenProcess",
                    "hwnd": int(hwnd),
                    "pid": pid.value,
                    "error_code": err_op,
                    "message": f"OpenProcess fallito per PID {pid.value} (Win32 error {err_op})",
                })

    proc_name = os.path.basename(exe_path) if exe_path else ""

    cloaked = wintypes.DWORD(0)
    hr_dwm = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
    if hr_dwm != 0 and int(hwnd) not in logged_dwm_errors:
        logged_dwm_errors.add(int(hwnd))
        errors.append({
            "source": "DwmGetWindowAttribute(DWMWA_CLOAKED)",
            "hwnd": int(hwnd),
            "hresult": f"0x{hr_dwm & 0xFFFFFFFF:08X}",
            "message": f"DwmGetWindowAttribute fallito per HWND {int(hwnd)} (HRESULT 0x{hr_dwm & 0xFFFFFFFF:08X})",
        })
    is_cloaked = bool(cloaked.value != 0)

    is_min = bool(user32.IsIconic(hwnd))
    is_max = bool(user32.IsZoomed(hwnd))
    state = "minimized" if is_min else ("maximized" if is_max else "normal")

    is_antigravity = (proc_name.lower() == "antigravity.exe")
    is_dialog = (class_name == "#32770")
    category = classify_app_category(proc_name, exe_path, title, class_name=class_name)

    return {
        "hwnd": int(hwnd),
        "title": title,
        "class_name": class_name,
        "category": category,
        "pid": pid.value,
        "process_name": proc_name,
        "exe_path": exe_path,
        "rect": {
            "left": rect.left,
            "top": rect.top,
            "right": rect.right,
            "bottom": rect.bottom,
            "width": w,
            "height": h,
        },
        "monitor_index": _get_monitor_index_for_window(hwnd, monitors),
        "state": state,
        "is_cloaked": is_cloaked,
        "is_antigravity": is_antigravity,
        "is_dialog": is_dialog,
        "is_foreground": (int(hwnd) == int(fg_hwnd)) if fg_hwnd else False,
        "visible_pct": 0.0,
        "occluded_by": [],
        "occluded_by_topmost": None,
    }


def enumerate_z_order_windows(h_desktop, fg_hwnd, monitors, errors, logged_pid_errors=None, logged_dwm_errors=None):
    """Enumera le finestre top-level visibili nel loro Z-Order esatto (dall'alto verso il basso)."""
    user32, _, _, _, _ = _get_win32_apis()
    raw_windows = []

    def enum_cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True

        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        if class_buf.value in SHELL_EXCLUDED_CLASSES:
            return True

        rect = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            if (rect.right - rect.left) <= 10 or (rect.bottom - rect.top) <= 10:
                return True

        if user32.GetWindowTextLengthW(hwnd) <= 0:
            return True

        details = get_window_details(
            hwnd, fg_hwnd, monitors, errors,
            logged_pid_errors=logged_pid_errors,
            logged_dwm_errors=logged_dwm_errors,
        )
        if details["title"]:
            raw_windows.append(details)
        return True

    ctypes.set_last_error(0)
    if not user32.EnumDesktopWindows(h_desktop, WNDENUMPROC(enum_cb), 0):
        err = ctypes.get_last_error()
        errors.append({
            "source": "EnumDesktopWindows",
            "error_code": err,
            "message": f"EnumDesktopWindows fallito (Win32 error {err})",
        })

    for z_idx, win in enumerate(raw_windows):
        win["z_index"] = z_idx
    return raw_windows


def compute_window_occlusions(z_windows):
    """Calcola geometricamente l'area scoperta reale (visible_pct) tramite compressione coordinate 2D."""
    active_above = []
    for win in z_windows:
        r = win["rect"]
        win_w = max(0, r["width"])
        win_h = max(0, r["height"])
        win_area = win_w * win_h

        if win["is_cloaked"] or win["state"] == "minimized" or win_area <= 0:
            win["visible_pct"] = 0.0
            win["occluded_by"] = []
            win["occluded_by_topmost"] = None
            continue

        occluding_rects = []
        occluded_by = []
        wl, wt, wr, wb = r["left"], r["top"], r["right"], r["bottom"]

        for upper in active_above:
            ur = upper["rect"]
            ix1 = max(wl, ur["left"])
            iy1 = max(wt, ur["top"])
            ix2 = min(wr, ur["right"])
            iy2 = min(wb, ur["bottom"])
            if ix2 > ix1 and iy2 > iy1:
                occluding_rects.append((ix1, iy1, ix2, iy2))
                inter_area = (ix2 - ix1) * (iy2 - iy1)
                occluded_by.append({
                    "hwnd": upper["hwnd"],
                    "z_index": upper["z_index"],
                    "process_name": upper["process_name"],
                    "title": upper["title"],
                    "overlap_pct": round((inter_area / win_area) * 100.0, 1),
                })

        if not occluding_rects:
            visible_pct = 100.0
        else:
            xs = sorted({wl, wr} | {x for rx1, _, rx2, _ in occluding_rects for x in (rx1, rx2)})
            ys = sorted({wt, wb} | {y for _, ry1, _, ry2 in occluding_rects for y in (ry1, ry2)})
            covered_area = 0
            for xi in range(len(xs) - 1):
                dx = xs[xi + 1] - xs[xi]
                if dx <= 0:
                    continue
                cx = (xs[xi] + xs[xi + 1]) * 0.5
                for yj in range(len(ys) - 1):
                    dy = ys[yj + 1] - ys[yj]
                    if dy <= 0:
                        continue
                    cy = (ys[yj] + ys[yj + 1]) * 0.5
                    for rx1, ry1, rx2, ry2 in occluding_rects:
                        if rx1 <= cx <= rx2 and ry1 <= cy <= ry2:
                            covered_area += dx * dy
                            break
            visible_pct = round(max(0.0, min(100.0, ((win_area - covered_area) / win_area) * 100.0)), 1)

        win["visible_pct"] = visible_pct
        win["occluded_by"] = occluded_by
        win["occluded_by_topmost"] = occluded_by[0] if occluded_by else None
        active_above.append(win)


_PS_NATIVE_DESKTOP_CS = r'''
public class OsVisionNativeDesktop {
    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern IntPtr OpenDesktop(string lpszDesktop, uint dwFlags, bool fInherit, uint dwDesiredAccess);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr OpenInputDesktop(uint dwFlags, bool fInherit, uint dwDesiredAccess);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetThreadDesktop(IntPtr hDesktop);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr GetThreadDesktop(uint dwThreadId);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool CloseDesktop(IntPtr hDesktop);
    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool GetUserObjectInformation(IntPtr hObj, int nIndex, System.Text.StringBuilder pvInfo, int nLength, out int lpnLengthNeeded);
    public static string GetDesktopName(IntPtr hDesk) {
        if (hDesk == IntPtr.Zero) return "";
        var sb = new System.Text.StringBuilder(256);
        int needed = 0;
        if (GetUserObjectInformation(hDesk, 2, sb, sb.Capacity * 2, out needed)) {
            return sb.ToString();
        }
        return "";
    }
}
'''


def _run_powershell_json(ps_code, timeout_sec):
    """Esegue uno script PowerShell in modo silenzioso e restituisce (parsed_json, err_msg)."""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return json.loads(proc.stdout.strip()), None
    err_msg = proc.stderr.strip() or f"PowerShell exit code {proc.returncode}"
    return None, err_msg


def query_explorer_and_office_com(errors, diagnostics):
    """
    Interroga via PowerShell COM sul desktop interattivo:
    1. Shell.Application (Explorer multi-tab IT/EN, cartelle virtuali, selezione file);
    2. Marshal.GetActiveObject su Word/Excel/PowerPoint (zero-instantiation).
    Eventuali Win32 error 170 non fatali di SetThreadDesktop finiscono in diagnostics[].
    """
    ps_code = rf'''
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
{_PS_NATIVE_DESKTOP_CS}
"@ -ErrorAction SilentlyContinue

$res = @{{
    explorer = @()
    office = @()
    item_errors = @()
    desktop_diag = $null
    desktop_error = $null
}}

$origDesk = [OsVisionNativeDesktop]::GetThreadDesktop([OsVisionNativeDesktop]::GetCurrentThreadId())
$curDeskName = [OsVisionNativeDesktop]::GetDesktopName($origDesk)
$hDesk = [IntPtr]::Zero
$switched = $false
if ($curDeskName -notmatch "^(?i)default$") {{
    $hDesk = [OsVisionNativeDesktop]::OpenDesktop("default", 0, $false, 0x01FF)
    if ($hDesk -eq [IntPtr]::Zero) {{
        $hDesk = [OsVisionNativeDesktop]::OpenInputDesktop(0, $false, 0x01FF)
    }}
    if ($hDesk -ne [IntPtr]::Zero) {{
        $switched = [OsVisionNativeDesktop]::SetThreadDesktop($hDesk)
        if (-not $switched) {{
            $errCode = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
            $msg = "COM SetThreadDesktop from '$curDeskName' returned Win32 error $errCode"
            if ($errCode -eq 170) {{ $res.desktop_diag = $msg }} else {{ $res.desktop_error = $msg }}
        }}
    }} else {{
        $errCode = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
        $res.desktop_error = "COM OpenDesktop/OpenInputDesktop failed (Win32 error $errCode)"
    }}
}}

try {{
    try {{
        $shell = New-Object -ComObject Shell.Application
        foreach ($w in $shell.Windows()) {{
            try {{
                $hwnd = 0
                try {{ $hwnd = [int64]$w.HWND }} catch {{ $res.item_errors += "Explorer HWND read error: $($_.Exception.Message)" }}
                $name = ""
                try {{ $name = [string]$w.Name }} catch {{}}
                $fullName = ""
                try {{ $fullName = [string]$w.FullName }} catch {{}}
                $locName = ""
                try {{ $locName = [string]$w.LocationName }} catch {{}}
                $url = ""
                try {{ $url = [string]$w.LocationURL }} catch {{}}

                $path = ""
                $folderTitle = ""
                try {{
                    if ($w.Document -and $w.Document.Folder) {{
                        try {{ $folderTitle = [string]$w.Document.Folder.Title }} catch {{}}
                        try {{
                            if ($w.Document.Folder.Self) {{
                                $path = [string]$w.Document.Folder.Self.Path
                            }}
                        }} catch {{}}
                    }}
                }} catch {{}}

                $selected = @()
                try {{
                    if ($w.Document) {{
                        foreach ($item in $w.Document.SelectedItems()) {{
                            $p = ""
                            try {{ $p = [string]$item.Path }} catch {{}}
                            if (-not $p) {{
                                try {{ $p = [string]$item.Name }} catch {{}}
                            }}
                            if ($p) {{ $selected += $p }}
                        }}
                    }}
                }} catch {{}}

                $isExplorer = ($fullName -match "(?i)explorer\.exe$") -or ($name -match "(?i)File\s*Explorer|Windows\s*Explorer|Explorer|Esplora\s*file|Esplora\s*risorse") -or [bool]$path
                if ($isExplorer) {{
                    $res.explorer += @{{
                        hwnd = $hwnd
                        name = $name
                        full_name = $fullName
                        folder_path = $path
                        folder_name = if ($folderTitle) {{ $folderTitle }} else {{ $locName }}
                        location_name = $locName
                        location_url = $url
                        selected_items = @($selected)
                        is_virtual = (-not [bool]$path)
                    }}
                }}
            }} catch {{
                $res.item_errors += "Explorer window item error: $($_.Exception.Message)"
            }}
        }}
    }} catch {{
        $res.explorer_error = $_.Exception.Message
    }}

    $officeApps = @(
        @{{ name = "Word"; progId = "Word.Application"; docsProp = "Documents" }},
        @{{ name = "Excel"; progId = "Excel.Application"; docsProp = "Workbooks" }},
        @{{ name = "PowerPoint"; progId = "PowerPoint.Application"; docsProp = "Presentations" }}
    )

    foreach ($appInfo in $officeApps) {{
        $app = $null
        try {{
            $app = [System.Runtime.InteropServices.Marshal]::GetActiveObject($appInfo.progId)
        }} catch [System.Runtime.InteropServices.COMException] {{
            if ($_.Exception.HResult -ne -2147221021 -and $_.Exception.HResult -ne -2147221005) {{
                $res.item_errors += "Office GetActiveObject($($appInfo.progId)) COMException: $($_.Exception.Message)"
            }}
        }} catch {{
            $res.item_errors += "Office GetActiveObject($($appInfo.progId)) error: $($_.Exception.Message)"
        }}

        if ($app) {{
            $docsList = @()
            try {{
                $docs = $app.($appInfo.docsProp)
                if ($docs) {{
                    for ($i = 1; $i -le $docs.Count; $i++) {{
                        try {{
                            $d = $docs.Item($i)
                            $dName = ""
                            try {{ $dName = [string]$d.Name }} catch {{}}
                            $dFull = ""
                            try {{ $dFull = [string]$d.FullName }} catch {{}}
                            if ($dName -or $dFull) {{
                                $docsList += @{{ name = $dName; full_name = $dFull }}
                            }}
                        }} catch {{
                            $res.item_errors += "$($appInfo.name) item($i) error: $($_.Exception.Message)"
                        }}
                    }}
                }}
            }} catch {{
                $res.item_errors += "$($appInfo.name) collection error: $($_.Exception.Message)"
            }}
            $res.office += @{{
                app = $appInfo.name
                progId = $appInfo.progId
                open_documents = @($docsList)
            }}
        }}
    }}
}} finally {{
    if ($switched -and $origDesk -ne [IntPtr]::Zero) {{
        [OsVisionNativeDesktop]::SetThreadDesktop($origDesk) | Out-Null
    }}
    if ($hDesk -ne [IntPtr]::Zero) {{
        [OsVisionNativeDesktop]::CloseDesktop($hDesk) | Out-Null
    }}
}}

$res | ConvertTo-Json -Depth 6 -Compress
'''
    try:
        parsed, err_msg = _run_powershell_json(ps_code, timeout_sec=3.5)
        if parsed is not None:
            if parsed.get("desktop_diag"):
                diagnostics.append({"source": "COM_DesktopSwitch", "message": parsed["desktop_diag"]})
            if parsed.get("desktop_error"):
                # Se COM explorer ha funzionato regolarmente, declassa a diagnostics invece di falso error
                if parsed.get("explorer_error"):
                    errors.append({"source": "COM_DesktopSwitch", "message": parsed["desktop_error"]})
                else:
                    diagnostics.append({"source": "COM_DesktopSwitch", "message": parsed["desktop_error"]})
            if parsed.get("explorer_error"):
                errors.append({"source": "Explorer_COM", "message": parsed["explorer_error"]})
            for ierr in parsed.get("item_errors", []) or []:
                errors.append({"source": "COM_Bridge_Item", "message": ierr})
            return parsed

        errors.append({"source": "Explorer_Office_COM", "message": err_msg})
        return {"explorer": [], "office": [], "error": err_msg}
    except subprocess.TimeoutExpired:
        msg = "Timeout (3.5s) durante query PowerShell COM Explorer/Office"
        errors.append({"source": "Explorer_Office_COM", "message": msg})
        return {"explorer": [], "office": [], "error": msg}
    except Exception as exc:
        errors.append({"source": "Explorer_Office_COM", "message": str(exc)})
        return {"explorer": [], "office": [], "error": str(exc)}


def aggregate_explorer_windows(raw_explorer, z_windows):
    """Aggrega le tab Explorer Win11 che condividono lo stesso HWND preservando la retrocompatibilità."""
    if isinstance(raw_explorer, dict):
        raw_explorer = [raw_explorer]

    z_by_hwnd = {zw["hwnd"]: zw for zw in z_windows}
    grouped = {}
    anonymous_entries = []

    for entry in raw_explorer or []:
        hwnd = int(entry.get("hwnd") or 0)
        sel = entry.get("selected_items") or []
        if isinstance(sel, str):
            sel = [sel]
        tab_obj = {
            "folder_path": entry.get("folder_path") or "",
            "folder_name": entry.get("folder_name") or entry.get("location_name") or "",
            "location_url": entry.get("location_url") or "",
            "selected_items": sel,
            "is_virtual": bool(entry.get("is_virtual", False)),
            "name": entry.get("name") or "",
            "is_active": False,
        }
        if hwnd > 0:
            grouped.setdefault(hwnd, []).append(tab_obj)
        else:
            anonymous_entries.append(tab_obj)

    aggregated = []
    for hwnd, tabs in grouped.items():
        zw = z_by_hwnd.get(hwnd)
        win_title = zw["title"] if zw else ""

        active_idx = 0
        if win_title:
            wt_low = win_title.lower()
            for idx, t in enumerate(tabs):
                fname = (t["folder_name"] or "").lower()
                fpath = (t["folder_path"] or "").lower()
                base = os.path.basename(fpath.rstrip("\\/")) if fpath else ""
                if (fname and (wt_low == fname or wt_low.startswith(fname + " "))) or (
                    base and (wt_low == base or wt_low.startswith(base + " "))
                ):
                    active_idx = idx
                    break
            else:
                for idx, t in enumerate(tabs):
                    if t["selected_items"]:
                        active_idx = idx
                        break

        for idx, t in enumerate(tabs):
            t["tab_index"] = idx
            t["is_active"] = (idx == active_idx)

        active_tab = tabs[active_idx]
        obj = {
            "hwnd": hwnd,
            "window_title": win_title,
            "name": active_tab["name"],
            "folder_path": active_tab["folder_path"],
            "folder_name": active_tab["folder_name"],
            "location_url": active_tab["location_url"],
            "selected_items": active_tab["selected_items"],
            "is_virtual": active_tab["is_virtual"],
            "tabs_count": len(tabs),
            "tabs": tabs,
        }
        if zw:
            obj["z_index"] = zw["z_index"]
            obj["state"] = zw["state"]
            obj["monitor_index"] = zw["monitor_index"]
            obj["visible_pct"] = zw["visible_pct"]
        aggregated.append(obj)

    for t in anonymous_entries:
        t["tab_index"] = 0
        t["is_active"] = True
        aggregated.append({
            "hwnd": 0,
            "window_title": "",
            "name": t["name"],
            "folder_path": t["folder_path"],
            "folder_name": t["folder_name"],
            "location_url": t["location_url"],
            "selected_items": t["selected_items"],
            "is_virtual": t["is_virtual"],
            "tabs_count": 1,
            "tabs": [t],
        })

    return aggregated


def query_browsers_uia_batch(hwnds, want_url=True, want_tabs=True, errors=None, diagnostics=None):
    """
    Interroga in batch unico PowerShell/C# tutte le finestre browser target via UIA:
    - Traversal bloccato prima di ControlType.Document;
    - Selettori barra indirizzi IT + EN + AutomationId/ClassName (OmniboxViewViews, urlbar);
    - Estrazione ControlType.TabItem (name, is_selected).
    """
    if errors is None:
        errors = []
    if diagnostics is None:
        diagnostics = []
    if not hwnds or (not want_url and not want_tabs):
        return {}

    hwnd_list_literal = ",".join(str(int(h)) for h in hwnds)
    want_url_ps = "$true" if want_url else "$false"
    want_tabs_ps = "$true" if want_tabs else "$false"

    ps_code = rf'''
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

$csharpUia = @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows.Automation;

{_PS_NATIVE_DESKTOP_CS}

public class BrowserTabInfo {{
    public string name;
    public bool is_selected;
}}

public class BrowserUiaResult {{
    public long hwnd;
    public string url;
    public string edit_name;
    public string edit_automation_id;
    public string status;
    public long duration_ms;
    public List<BrowserTabInfo> tabs = new List<BrowserTabInfo>();
}}

public class BrowserUiaInspector {{
    private class NodeDepth {{
        public AutomationElement el;
        public int depth;
        public NodeDepth(AutomationElement e, int d) {{ el = e; depth = d; }}
    }}

    private static int ScoreOmnibox(string name, string autoId, string className) {{
        string n = (name ?? "").ToLowerInvariant();
        string a = (autoId ?? "").ToLowerInvariant();
        string c = (className ?? "").ToLowerInvariant();
        if (a.Contains("omnibox") || a.Contains("urlbar") || a == "address" || a.Contains("addressbar") || c.Contains("omniboxviewviews")) {{
            return 3;
        }}
        if (
            n.Contains("barra degli indirizzi e di ricerca") ||
            n.Contains("address and search bar") ||
            n.Contains("search or enter address") ||
            n.Contains("barra degli indirizzi") ||
            n.Contains("address bar") ||
            n.Contains("indirizzo") ||
            n.Contains("address") ||
            n.Contains("url")
        ) {{
            return 2;
        }}
        if (n.Contains("search") || n.Contains("ricerca") || n.Contains("cerca")) {{
            return 1;
        }}
        return 0;
    }}

    private static bool LooksLikeUrlOrPath(string val) {{
        if (string.IsNullOrEmpty(val)) return false;
        string v = val.ToLowerInvariant();
        return v.Contains("http://") || v.Contains("https://") || v.Contains("file://") ||
               v.Contains("chrome://") || v.Contains("edge://") || v.Contains("brave://") ||
               v.Contains("about:") || v.Contains("localhost") || v.Contains(".") ||
               v.Contains("\\") || v.Contains("/");
    }}

    public static BrowserUiaResult InspectWindow(long hwndVal, bool wantUrl, bool wantTabs) {{
        Stopwatch sw = Stopwatch.StartNew();
        BrowserUiaResult res = new BrowserUiaResult();
        res.hwnd = hwndVal;
        res.url = null;
        res.edit_name = "";
        res.edit_automation_id = "";
        res.status = "not_found";

        try {{
            AutomationElement root = AutomationElement.FromHandle(new IntPtr(hwndVal));
            if (root == null) {{
                res.status = "root_null";
                sw.Stop();
                res.duration_ms = sw.ElapsedMilliseconds;
                return res;
            }}

            TreeWalker walker = TreeWalker.ControlViewWalker;
            Queue<NodeDepth> queue = new Queue<NodeDepth>();
            queue.Enqueue(new NodeDepth(root, 0));

            int visited = 0;
            int maxNodes = 2500;
            int maxDepth = 20;

            int bestScore = 0;
            string bestUrl = null;
            string bestEditName = "";
            string bestAutoId = "";

            while (queue.Count > 0 && visited < maxNodes) {{
                NodeDepth cur = queue.Dequeue();
                visited++;
                AutomationElement node = cur.el;
                ControlType ct = null;
                try {{ ct = node.Current.ControlType; }} catch {{ continue; }}

                if (ct == ControlType.Document) {{
                    continue;
                }}

                if (wantTabs && ct == ControlType.TabItem) {{
                    string tabName = "";
                    try {{ tabName = node.Current.Name ?? ""; }} catch {{}}
                    bool isSel = false;
                    try {{
                        object selObj;
                        if (node.TryGetCurrentPattern(SelectionItemPattern.Pattern, out selObj) && selObj != null) {{
                            isSel = ((SelectionItemPattern)selObj).Current.IsSelected;
                        }}
                    }} catch {{}}
                    if (!string.IsNullOrEmpty(tabName)) {{
                        BrowserTabInfo ti = new BrowserTabInfo();
                        ti.name = tabName;
                        ti.is_selected = isSel;
                        res.tabs.Add(ti);
                    }}
                    continue;
                }}

                if (wantUrl && ct == ControlType.Edit) {{
                    string eName = "";
                    string eAuto = "";
                    string eClass = "";
                    try {{
                        eName = node.Current.Name ?? "";
                        eAuto = node.Current.AutomationId ?? "";
                        eClass = node.Current.ClassName ?? "";
                    }} catch {{}}
                    int score = ScoreOmnibox(eName, eAuto, eClass);
                    if (score > 0) {{
                        object valObj;
                        string val = null;
                        try {{
                            if (node.TryGetCurrentPattern(ValuePattern.Pattern, out valObj) && valObj != null) {{
                                val = ((ValuePattern)valObj).Current.Value;
                            }}
                        }} catch {{}}

                        if (!string.IsNullOrEmpty(val)) {{
                            if (score >= 2 || LooksLikeUrlOrPath(val)) {{
                                if (score > bestScore) {{
                                    bestScore = score;
                                    bestUrl = val;
                                    bestEditName = eName;
                                    bestAutoId = eAuto;
                                }}
                            }}
                        }}
                    }}
                }}

                if (cur.depth < maxDepth) {{
                    try {{
                        AutomationElement child = walker.GetFirstChild(node);
                        while (child != null) {{
                            queue.Enqueue(new NodeDepth(child, cur.depth + 1));
                            child = walker.GetNextSibling(child);
                        }}
                    }} catch {{}}
                }}
            }}

            if (wantUrl && !string.IsNullOrEmpty(bestUrl)) {{
                res.url = bestUrl;
                res.edit_name = bestEditName;
                res.edit_automation_id = bestAutoId;
                res.status = "success";
            }} else if (wantTabs && res.tabs.Count > 0 && !wantUrl) {{
                res.status = "tabs_only_success";
            }} else if (wantTabs && res.tabs.Count > 0) {{
                res.status = "tabs_found_url_not_found";
            }} else {{
                res.status = "not_found";
            }}
        }} catch (Exception ex) {{
            res.status = "error: " + ex.Message;
        }}

        sw.Stop();
        res.duration_ms = sw.ElapsedMilliseconds;
        return res;
    }}
}}
"@
Add-Type -TypeDefinition $csharpUia -ReferencedAssemblies UIAutomationClient, UIAutomationTypes

$targetHwnds = @({hwnd_list_literal})
$wantUrl = {want_url_ps}
$wantTabs = {want_tabs_ps}
$out = @{{ results = @(); desktop_diag = $null; desktop_error = $null }}

$origDesk = [OsVisionNativeDesktop]::GetThreadDesktop([OsVisionNativeDesktop]::GetCurrentThreadId())
$curDeskName = [OsVisionNativeDesktop]::GetDesktopName($origDesk)
$hDesk = [IntPtr]::Zero
$switched = $false
if ($curDeskName -notmatch "^(?i)default$") {{
    $hDesk = [OsVisionNativeDesktop]::OpenDesktop("default", 0, $false, 0x01FF)
    if ($hDesk -eq [IntPtr]::Zero) {{
        $hDesk = [OsVisionNativeDesktop]::OpenInputDesktop(0, $false, 0x01FF)
    }}
    if ($hDesk -ne [IntPtr]::Zero) {{
        $switched = [OsVisionNativeDesktop]::SetThreadDesktop($hDesk)
        if (-not $switched) {{
            $errCode = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
            $msg = "UIA SetThreadDesktop from '$curDeskName' returned Win32 error $errCode"
            if ($errCode -eq 170) {{ $out.desktop_diag = $msg }} else {{ $out.desktop_error = $msg }}
        }}
    }} else {{
        $errCode = [System.Runtime.InteropServices.Marshal]::GetLastWin32Error()
        $out.desktop_error = "UIA OpenDesktop/OpenInputDesktop failed (Win32 error $errCode)"
    }}
}}

try {{
    foreach ($h in $targetHwnds) {{
        $r = [BrowserUiaInspector]::InspectWindow([int64]$h, $wantUrl, $wantTabs)
        $tabArr = @()
        foreach ($t in $r.tabs) {{
            $tabArr += @{{ name = $t.name; is_selected = $t.is_selected }}
        }}
        $out.results += @{{
            hwnd = $r.hwnd
            url = $r.url
            edit_name = $r.edit_name
            edit_automation_id = $r.edit_automation_id
            status = $r.status
            duration_ms = $r.duration_ms
            tabs = @($tabArr)
        }}
    }}
}} finally {{
    if ($switched -and $origDesk -ne [IntPtr]::Zero) {{
        [OsVisionNativeDesktop]::SetThreadDesktop($origDesk) | Out-Null
    }}
    if ($hDesk -ne [IntPtr]::Zero) {{
        [OsVisionNativeDesktop]::CloseDesktop($hDesk) | Out-Null
    }}
}}

$out | ConvertTo-Json -Depth 6 -Compress
'''
    timeout_sec = max(3.5, 2.0 + 0.8 * len(hwnds))
    try:
        payload, err_msg = _run_powershell_json(ps_code, timeout_sec=timeout_sec)
        if payload is not None:
            if payload.get("desktop_diag"):
                diagnostics.append({"source": "UIA_DesktopSwitch", "message": payload["desktop_diag"]})
            res_map = {}
            raw_list = payload.get("results") or []
            if isinstance(raw_list, dict):
                raw_list = [raw_list]
            any_ok = False
            for item in raw_list:
                tabs = item.get("tabs") or []
                if isinstance(tabs, dict):
                    tabs = [tabs]
                item["tabs"] = tabs
                h = int(item.get("hwnd", 0))
                res_map[h] = item
                st = str(item.get("status", ""))
                if st in ("success", "tabs_only_success", "tabs_found_url_not_found"):
                    any_ok = True
                elif st.startswith("error:"):
                    errors.append({"source": "UIA_InspectWindow", "hwnd": h, "message": st})

            if payload.get("desktop_error"):
                if any_ok:
                    diagnostics.append({"source": "UIA_DesktopSwitch", "message": payload["desktop_error"]})
                else:
                    errors.append({"source": "UIA_DesktopSwitch", "message": payload["desktop_error"]})
            return res_map

        errors.append({"source": "UIA_Batch", "message": err_msg})
        return {
            int(h): {"hwnd": int(h), "url": None, "tabs": [], "status": "powershell_failed", "duration_ms": 0}
            for h in hwnds
        }
    except subprocess.TimeoutExpired:
        msg = f"Timeout ({timeout_sec:.1f}s) durante query UIA batch su {len(hwnds)} finestre browser"
        errors.append({"source": "UIA_Batch", "message": msg})
        return {
            int(h): {"hwnd": int(h), "url": None, "tabs": [], "status": "timeout", "duration_ms": 0}
            for h in hwnds
        }
    except Exception as exc:
        errors.append({"source": "UIA_Batch", "message": str(exc)})
        return {
            int(h): {"hwnd": int(h), "url": None, "tabs": [], "status": f"exception: {exc}", "duration_ms": 0}
            for h in hwnds
        }


def strip_browser_suffix(title):
    """Rimuove il suffisso del browser dal titolo finestra."""
    if not title:
        return ""
    cleaned = re.sub(
        r"\s*[-–—]\s*(?:Profilo\s+\d+\s*[-–—]\s*|Personal\s*[-–—]\s*|Work\s*[-–—]\s*)?"
        r"(?:Google Chrome|Brave|Microsoft\s*Edge|Mozilla Firefox|Opera|Vivaldi)(?:\s*\(.*?\))?$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    return cleaned or title.strip()


def extract_filename_from_url(url_str):
    """Estrae il basename leggibile da un URL file:/// o http(s)://..."""
    if not url_str:
        return None
    try:
        parsed = urllib.parse.urlparse(url_str)
        path = urllib.parse.unquote(parsed.path or "")
        base = os.path.basename(path.rstrip("/\\"))
        return base or None
    except Exception:
        return None


def infer_browser_or_viewer_context(window_info, with_url=False, with_tabs=False, uia_res=None):
    """Classifica il contesto semantico di finestre browser, PDF viewer, editor, Office e dialoghi."""
    cat = window_info.get("category") or classify_app_category(
        window_info["process_name"],
        window_info["exe_path"],
        window_info["title"],
        class_name=window_info.get("class_name", ""),
    )
    title = window_info["title"]

    inferred_service = None
    inferred_document = None
    real_url = None
    tabs = []
    uia_attempted = False
    uia_status = "fastpath_title_only"
    uia_duration_ms = 0.0

    if cat == "browser":
        if (with_url or with_tabs) and uia_res is not None:
            uia_attempted = True
            real_url = uia_res.get("url")
            tabs = uia_res.get("tabs", [])
            uia_status = uia_res.get("status", "unknown")
            uia_duration_ms = uia_res.get("duration_ms", 0.0)

        clean_title = strip_browser_suffix(title)
        title_lower = clean_title.lower()
        url_lower = (real_url or "").lower()
        combined = f"{title_lower} {url_lower}".strip()

        is_pdf = bool(re.search(r"\.pdf(?:\b|$|[?#])", title_lower) or re.search(r"\.pdf(?:\b|$|[?#])", url_lower))
        matched_doc_ext = None
        for ext in DOC_EXTENSIONS:
            if ext in title_lower or ext in url_lower:
                matched_doc_ext = ext
                break
        is_file_scheme = "file:///" in url_lower or "file:///" in title_lower

        if is_pdf:
            inferred_service = "PDF in Browser"
            inferred_document = clean_title if ".pdf" in title_lower else (extract_filename_from_url(real_url) or clean_title)
        elif matched_doc_ext or is_file_scheme:
            inferred_service = "File Locale in Browser"
            inferred_document = clean_title if (matched_doc_ext and matched_doc_ext in title_lower) else (extract_filename_from_url(real_url) or clean_title)
        elif "google calendar" in combined or "calendar.google.com" in url_lower or "calendario" in title_lower:
            inferred_service = "Google Calendar"
        elif "fogli google" in title_lower or "google sheets" in title_lower or "docs.google.com/spreadsheets" in url_lower:
            inferred_service = "Google Sheets"
        elif "documenti google" in title_lower or "google docs" in title_lower or "docs.google.com/document" in url_lower:
            inferred_service = "Google Docs"
        elif "gmail" in combined or "mail.google.com" in url_lower or "posta in arrivo" in title_lower:
            inferred_service = "Gmail"
        elif "github" in combined:
            inferred_service = "GitHub"
        elif "youtube" in combined:
            inferred_service = "YouTube"
        elif "chatgpt" in combined or "openai.com" in url_lower:
            inferred_service = "ChatGPT"
        elif "back-office" in title_lower or "127.0.0.1:3016" in combined or "localhost:3016" in combined:
            inferred_service = "Unified Back-Office Suite (:3016)"

    elif cat in ("pdf_viewer", "editor", "office", "file_dialog"):
        inferred_document = title

    return {
        "hwnd": window_info["hwnd"],
        "process_name": window_info["process_name"],
        "category": cat,
        "window_title": title,
        "monitor_index": window_info.get("monitor_index"),
        "visible_pct": window_info.get("visible_pct"),
        "inferred_service": inferred_service,
        "inferred_document": inferred_document,
        "real_url": real_url,
        "tabs_count": len(tabs),
        "tabs": tabs,
        "uia_attempted": uia_attempted,
        "uia_status": uia_status,
        "uia_duration_ms": uia_duration_ms,
    }


def select_effective_target_window(z_windows, exclude_harness=True):
    """Seleziona la finestra applicativa di lavoro utente più rilevante (esclude Antigravity se exclude_harness=True, visibile)."""
    candidates = [
        w for w in z_windows
        if (not exclude_harness or not w["is_antigravity"])
        and not w["is_cloaked"]
        and w["state"] != "minimized"
        and w["title"]
    ]
    for w in candidates:
        if w["rect"]["width"] >= 300 and w["rect"]["height"] >= 200 and w["visible_pct"] >= 15.0:
            return w
    for w in candidates:
        if w["rect"]["width"] > 100 and w["rect"]["height"] > 100 and w["visible_pct"] > 0.0:
            return w
    for w in candidates:
        if w["rect"]["width"] > 100 and w["rect"]["height"] > 100:
            return w
    return None


# ---------------------------------------------------------------------------
# Risoluzione Automatica Percorso Documento da Titolo Finestra
# ---------------------------------------------------------------------------
def _extract_candidate_from_title(title, category):
    """
    Estrae il candidato path assoluto o nome file dal titolo della finestra,
    rimuovendo suffissi app IT/EN, indicatori di modifica '*'/'●' e tag tra parentesi.
    """
    if not title:
        return None

    # 1. Path Windows esplicito nel titolo (es. "C:\...\file.txt - Notepad++")
    abs_match = re.search(r"([A-Za-z]:\\[^<>\"|?*\r\n]+|\\\\[^<>\"|?*\r\n]+)", title)
    if abs_match:
        raw_path = abs_match.group(1).strip()
        for suffix in APP_TITLE_SUFFIXES:
            raw_path = re.sub(
                rf"\s*[-–—]\s*{re.escape(suffix)}.*$", "", raw_path, flags=re.IGNORECASE
            ).strip()
        raw_path = raw_path.strip(" *●•")
        if raw_path:
            return raw_path

    # 2. Pulizia suffissi applicazione
    cleaned = title.strip()
    for _ in range(2):
        for suffix in APP_TITLE_SUFFIXES:
            cleaned = re.sub(
                rf"\s*[-–—]\s*(?:\[[^\]]+\]\s*)?{re.escape(suffix)}(?:\s*[-–—].*)?$",
                "",
                cleaned,
                flags=re.IGNORECASE,
            ).strip()

    # Rimuovi tag stato tipo [Modalità protetta], [Sola lettura], [Read-Only], (1)
    cleaned = re.sub(
        r"\s*[\[(](?:Modalit[àa]\s+protetta|Protected\s+View|Sola\s+lettura|Read-Only|Compatibilit[àa]|Compatibility\s+Mode)[\])]\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()

    cleaned = cleaned.lstrip("*●• ").rstrip("* ").strip()

    # Per editor tipo VS Code ("file.py - workspace"), prendi il primo segmento se contiene un'estensione nota
    if " - " in cleaned or " — " in cleaned or " – " in cleaned:
        parts = [p.strip().strip("*") for p in re.split(r"\s*[-–—]\s*", cleaned) if p.strip()]
        if parts:
            ext_part = next(
                (p for p in parts if any(p.lower().endswith(ext) for ext in DOC_EXTENSIONS)),
                None,
            )
            cleaned = ext_part or parts[0]

    low = cleaned.lower()
    if low in GENERIC_UNTITLED_NAMES:
        return None

    has_known_ext = any(low.endswith(ext) for ext in DOC_EXTENSIONS) or bool(re.search(r"\.[a-z0-9]{2,5}$", low))
    if not has_known_ext and category not in ("office", "pdf_viewer", "editor"):
        return None
    if not has_known_ext and category == "other":
        return None

    return cleaned if len(cleaned) >= 2 else None


def _find_es_executable():
    """Cerca es.exe dinamicamente su PATH o nelle directory standard di Everything."""
    which_es = shutil.which("es.exe")
    if which_es and os.path.isfile(which_es):
        return which_es
    for candidate in (
        r"C:\Program Files\Everything\es.exe",
        r"C:\Program Files (x86)\Everything\es.exe",
        r"C:\Tools\Everything\es.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def _match_candidate_name(candidate, file_path):
    """Verifica corrispondenza esatta sul nome file (case-insensitive) o sullo stem se privo di estensione."""
    if not file_path:
        return False
    base = os.path.basename(file_path)
    cand_low = candidate.lower()
    base_low = base.lower()
    if base_low == cand_low:
        return True
    cand_stem, cand_ext = os.path.splitext(cand_low)
    base_stem, _ = os.path.splitext(base_low)
    return (not cand_ext) and (base_stem == cand_stem)


def _search_explorer_selected(candidate, explorer_windows):
    """Cerca il candidato tra i file selezionati nelle finestre Esplora File."""
    for exp in explorer_windows or []:
        pools = list(exp.get("selected_items") or [])
        for tab in exp.get("tabs") or []:
            pools.extend(tab.get("selected_items") or [])
        for item in pools:
            if item and _match_candidate_name(candidate, item) and os.path.isfile(item):
                return item
    return None


def _search_explorer_folders(candidate, explorer_windows):
    """Cerca il candidato dentro le cartelle aperte nelle finestre Esplora File."""
    folders = []
    seen = set()
    for exp in explorer_windows or []:
        candidates_dirs = [exp.get("folder_path")]
        for tab in exp.get("tabs") or []:
            candidates_dirs.append(tab.get("folder_path"))
        for d in candidates_dirs:
            if d and os.path.isdir(d) and d.lower() not in seen:
                seen.add(d.lower())
                folders.append(d)

    has_ext = bool(os.path.splitext(candidate)[1])
    for folder in folders:
        direct = os.path.join(folder, candidate)
        if os.path.isfile(direct):
            return direct
        if not has_ext:
            try:
                for fname in os.listdir(folder):
                    full = os.path.join(folder, fname)
                    if _match_candidate_name(candidate, full) and os.path.isfile(full):
                        return full
            except OSError:
                continue
    return None


def _load_sidecar_docs_cache():
    """Carica la lista file dall'indice :3016/api/list-docs?meta=1 con timeout 0.5s."""
    ok, data, _ = _fetch_json_http(SIDECAR_LIST_DOCS_URL, timeout=0.5)
    if ok and isinstance(data, dict):
        files = data.get("files")
        if isinstance(files, list):
            return files
    return []


def _search_sidecar_index(candidate, sidecar_files):
    """Cerca il candidato nell'indice restituito da :3016."""
    for entry in sidecar_files or []:
        full_p = entry.get("fullPath") or entry.get("path")
        name = entry.get("name") or (os.path.basename(full_p) if full_p else "")
        if full_p and name and _match_candidate_name(candidate, name) and os.path.isfile(full_p):
            return full_p
    return None


def _search_everything_cli(candidate, es_exe):
    """Cerca il candidato tramite Everything CLI (es.exe)."""
    if not es_exe:
        return None
    try:
        proc = subprocess.run(
            [es_exe, "-n", "10", candidate],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
        )
        if proc.returncode != 0:
            return None
        for line in proc.stdout.splitlines():
            p = line.strip()
            if p and _match_candidate_name(candidate, p) and os.path.isfile(p):
                return p
    except Exception:
        return None
    return None


def _search_fts5_index(candidate, db_path):
    """Cerca il candidato in sola lettura dentro utente/data/nas_search_index.sqlite."""
    if not db_path or not os.path.isfile(db_path):
        return None
    conn = None
    try:
        uri = f"file:{urllib.request.pathname2url(db_path)}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        except Exception:
            conn = sqlite3.connect(db_path, timeout=1.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT abspath, filename FROM indexed_files WHERE lower(filename) = lower(?) LIMIT 10",
            (candidate,),
        ).fetchall()
        for row in rows:
            absp = row["abspath"]
            if absp and os.path.isfile(absp):
                return absp

        if not os.path.splitext(candidate)[1]:
            rows = conn.execute(
                "SELECT abspath, filename FROM indexed_files WHERE lower(filename) LIKE lower(?) LIMIT 10",
                (f"{candidate}.%",),
            ).fetchall()
            for row in rows:
                absp = row["abspath"]
                if absp and _match_candidate_name(candidate, absp) and os.path.isfile(absp):
                    return absp
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None


def resolve_open_document_paths(z_windows, effective_target_window, explorer_windows, office_open_docs, exclude_harness=True):
    """
    Risolve i percorsi reali dei documenti aperti per le finestre rilevanti (non-browser)
    seguendo la catena di priorità:
    0. Path assoluto già presente nel titolo ('window_title_path')
    1. File selezionati in Explorer ('explorer_selected')
    2. Cartelle aperte in Explorer ('explorer_folder')
    3. Indice :3016/api/list-docs?meta=1 ('sidecar_index')
    4. Everything CLI es.exe ('everything_cli')
    5. DB SQLite FTS5 locale utente/data/nas_search_index.sqlite ('fts5_index')
    """
    target_hwnd = effective_target_window["hwnd"] if effective_target_window else None
    candidates = []
    seen_hwnds = set()

    ordered_windows = ([effective_target_window] if effective_target_window else []) + list(z_windows)
    for w in ordered_windows:
        if not w or w["hwnd"] in seen_hwnds:
            continue
        if (exclude_harness and w.get("is_antigravity")) or w.get("is_cloaked") or w.get("state") == "minimized":
            continue
        cat = w.get("category")
        is_target = (w["hwnd"] == target_hwnd)
        if cat == "browser":
            continue
        if not is_target and cat not in ("office", "pdf_viewer", "editor", "other"):
            continue

        cand_name = _extract_candidate_from_title(w.get("title", ""), cat)
        if not cand_name:
            continue
        seen_hwnds.add(w["hwnd"])
        candidates.append((w, cand_name))

    if not candidates:
        return []

    # Cache lazy per sorgenti esterne (inizializzate solo se servono)
    sidecar_loaded = False
    sidecar_files = []
    es_checked = False
    es_exe = None
    fts_exists = os.path.isfile(DEFAULT_FTS5_DB)

    # Mappa veloce da Office ROT se disponibile
    office_paths = []
    for o in office_open_docs or []:
        for doc in o.get("open_documents") or []:
            fn = doc.get("full_name") or ""
            if fn and os.path.isfile(fn):
                office_paths.append(fn)

    resolved_documents = []
    for w, cand in candidates:
        resolved_path = None
        source = None

        # 0. Path assoluto già nel titolo
        if os.path.isabs(cand) and os.path.isfile(cand):
            resolved_path = cand
            source = "window_title_path"

        # 0b. Match diretto Office COM ROT se finestra Office
        if not resolved_path and w.get("category") == "office":
            for op in office_paths:
                if _match_candidate_name(cand, op):
                    resolved_path = op
                    source = "office_com"
                    break

        # 1. File selezionati in Explorer
        if not resolved_path:
            hit = _search_explorer_selected(cand, explorer_windows)
            if hit:
                resolved_path = hit
                source = "explorer_selected"

        # 2. Cartelle aperte in Explorer
        if not resolved_path:
            hit = _search_explorer_folders(cand, explorer_windows)
            if hit:
                resolved_path = hit
                source = "explorer_folder"

        # 3. Indice Sidecar :3016
        if not resolved_path:
            if not sidecar_loaded:
                sidecar_files = _load_sidecar_docs_cache()
                sidecar_loaded = True
            hit = _search_sidecar_index(cand, sidecar_files)
            if hit:
                resolved_path = hit
                source = "sidecar_index"

        # 4. Everything CLI (es.exe)
        if not resolved_path:
            if not es_checked:
                es_exe = _find_es_executable()
                es_checked = True
            hit = _search_everything_cli(cand, es_exe)
            if hit:
                resolved_path = hit
                source = "everything_cli"

        # 5. DB SQLite FTS5 locale
        if not resolved_path and fts_exists:
            hit = _search_fts5_index(cand, DEFAULT_FTS5_DB)
            if hit:
                resolved_path = hit
                source = "fts5_index"

        if resolved_path:
            entry = {
                "hwnd": w["hwnd"],
                "process_name": w["process_name"],
                "window_title": w["title"],
                "candidate_name": cand,
                "resolved_path": resolved_path,
                "resolution_source": source,
                "z_index": w.get("z_index"),
            }
            resolved_documents.append(entry)
            if target_hwnd and w["hwnd"] == target_hwnd and effective_target_window is not None:
                effective_target_window["resolved_path"] = resolved_path
                effective_target_window["resolution_source"] = source

    return resolved_documents


def generate_observe_summary(data, dpi_mode_label):
    """Genera un Executive Summary testuale compatto e leggibile dell'osservazione OS."""
    lines = ["=== OS VISION TIER 2 OBSERVE (DPI-Aware V2) ==="]
    t = data["timing_ms"]
    lines.append(
        f"⏱️ Tempo scansione: {t['total_ms']:.1f} ms "
        f"(Win32: {t['windows_enum_ms']:.1f}ms, COM/PS: {t['explorer_office_com_ms']:.1f}ms, "
        f"Context/UIA: {t['browser_viewer_ctx_ms']:.1f}ms, Resolve: {t.get('path_resolve_ms', 0.0):.1f}ms)"
    )

    fg = data.get("foreground_window")
    if fg:
        ag_badge = " [ANTIGRAVITY]" if fg["is_antigravity"] else ""
        dlg_badge = " [FILE_DIALOG #32770]" if fg.get("is_dialog") else ""
        lines.append(
            f"📌 Foreground: '{fg['title']}' ({fg['process_name']}, HWND {fg['hwnd']}){ag_badge}{dlg_badge} "
            f"[Monitor {fg['monitor_index']}] Vis:{fg['visible_pct']}%"
        )

    et = data.get("effective_target_window")
    if et:
        res_note = f" -> Path: {et['resolved_path']} [{et['resolution_source']}]" if et.get("resolved_path") else ""
        lines.append(
            f"🎯 Target Lavoro Utente: '{et['title']}' ({et['process_name']}, HWND {et['hwnd']}, "
            f"Z#{et['z_index']}, M{et['monitor_index']}, Vis:{et['visible_pct']}%){res_note}"
        )
    else:
        lines.append("🎯 Target Lavoro Utente: Nessuna applicazione esterna visibile trovata")

    rdocs = data.get("resolved_documents", [])
    if rdocs:
        lines.append(f"📎 Percorsi Documenti Risolti ({len(rdocs)}):")
        for rd in rdocs:
            lines.append(
                f"   - [Z#{rd.get('z_index')}] {rd['process_name']}: '{rd['candidate_name']}' -> "
                f"{rd['resolved_path']} ({rd['resolution_source']})"
            )

    dlgs = data.get("file_dialogs", [])
    if dlgs:
        lines.append(f"🗂️ Dialoghi #32770 ({len(dlgs)}):")
        for d in dlgs:
            lines.append(f"   - [Z#{d['z_index']} | M{d['monitor_index']}] {d['process_name']}: '{d['title']}'")

    for b in data.get("browser_and_viewer_context", []):
        if b["category"] == "browser":
            parts = []
            if b.get("real_url"):
                parts.append(f"URL: {b['real_url']}")
            if b.get("inferred_service"):
                parts.append(f"Service: {b['inferred_service']}")
            if b.get("inferred_document"):
                parts.append(f"Doc: {b['inferred_document']}")
            if b.get("tabs"):
                parts.append(f"Tabs ({len(b['tabs'])})")
            lines.append(
                f"🌐 Browser [{b['process_name']} HWND {b['hwnd']} | M{b.get('monitor_index')}]: "
                f"'{b['window_title']}'" + (f" | {' | '.join(parts)}" if parts else "")
            )

    exp = data.get("explorer_windows", [])
    if exp:
        lines.append(f"📂 Esplora File ({len(exp)}):")
        for e in exp:
            p_label = e["folder_path"] if e["folder_path"] else f"[Virtuale: {e.get('folder_name') or e.get('location_url')}]"
            sel_str = f" | Sel: {', '.join(e['selected_items'][:3])}" if e.get("selected_items") else ""
            lines.append(f"   - HWND {e['hwnd']} [{e.get('tabs_count', 1)} tab]: {p_label}{sel_str}")

    off = data.get("office_open_docs", [])
    active_docs = [
        f"{o['app']}: {d['name']} ({d['full_name']})"
        for o in off
        for d in o.get("open_documents", [])
    ]
    if active_docs:
        lines.append(f"📄 Office ROT ({len(active_docs)}): " + "; ".join(active_docs))

    mons = data.get("monitors", [])
    lines.append(f"🖥️ Monitor ({len(mons)}) [{dpi_mode_label}]")

    errs = data.get("errors", [])
    if errs:
        lines.append(f"⚠️ Errori ({len(errs)}): " + "; ".join(e.get("message", "") for e in errs[:3]))

    return "\n".join(lines)


def run_os_observation(with_url=False, with_tabs=False, exclude_harness=True):
    """Esegue l'osservazione completa Tier 2 (Win32 + COM + UIA + Risoluzione Percorsi)."""
    t_start = time.perf_counter()
    dpi_mode_label, dpi_diags = ensure_dpi_awareness()
    errors = []
    diagnostics = list(dpi_diags)
    limits_and_notes = []
    logged_pid_errors = set()
    logged_dwm_errors = set()

    with InteractiveDesktopScope(errors, diagnostics, prefer_input_first=False) as desk:
        desktop_note = desk.note
        monitors = enumerate_monitors(errors)

        t_win_0 = time.perf_counter()
        user32, _, _, _, _ = _get_win32_apis()
        fg_hwnd = user32.GetForegroundWindow()
        z_windows = enumerate_z_order_windows(
            desk.h_desktop,
            fg_hwnd,
            monitors,
            errors,
            logged_pid_errors=logged_pid_errors,
            logged_dwm_errors=logged_dwm_errors,
        )
        compute_window_occlusions(z_windows)

        foreground_window = None
        if fg_hwnd:
            fg_int = int(fg_hwnd)
            foreground_window = next((zw for zw in z_windows if zw["hwnd"] == fg_int), None)
            if foreground_window is None:
                foreground_window = get_window_details(
                    fg_hwnd, fg_hwnd, monitors, errors,
                    logged_pid_errors=logged_pid_errors,
                    logged_dwm_errors=logged_dwm_errors,
                )
        t_win_1 = time.perf_counter()

    effective_target_window = select_effective_target_window(z_windows, exclude_harness=exclude_harness)
    visible_side_by_side = [
        w for w in z_windows
        if not w["is_cloaked"]
        and w["state"] != "minimized"
        and w["rect"]["width"] > 100
        and w["rect"]["height"] > 100
        and w["visible_pct"] > 0.0
    ]

    ref_mon = (
        effective_target_window["monitor_index"]
        if effective_target_window
        else (foreground_window["monitor_index"] if foreground_window else 1)
    )
    side_by_side_grouped = {
        "reference_monitor": ref_mon,
        "same_monitor": [w for w in visible_side_by_side if w["monitor_index"] == ref_mon],
        "other_monitors": [w for w in visible_side_by_side if w["monitor_index"] != ref_mon],
    }

    file_dialogs = [
        w for w in z_windows
        if w["is_dialog"] and not w["is_cloaked"] and w["state"] != "minimized"
    ]

    t_com_0 = time.perf_counter()
    com_data = query_explorer_and_office_com(errors, diagnostics)
    t_com_1 = time.perf_counter()

    explorer_windows = aggregate_explorer_windows(com_data.get("explorer", []), z_windows)
    office_open_docs = com_data.get("office", [])
    if isinstance(office_open_docs, dict):
        office_open_docs = [office_open_docs]

    t_ctx_0 = time.perf_counter()
    candidate_windows = []
    seen_hwnds = set()
    for w in ([foreground_window] if foreground_window else []) + (
        [effective_target_window] if effective_target_window else []
    ) + z_windows:
        if w and w["hwnd"] not in seen_hwnds and w["title"]:
            seen_hwnds.add(w["hwnd"])
            candidate_windows.append(w)

    want_url_uia = bool(with_url)
    want_tabs_uia = bool(with_url or with_tabs)
    browser_hwnds_for_uia = [
        cw["hwnd"] for cw in candidate_windows
        if cw.get("category") == "browser" and not cw.get("is_cloaked") and cw.get("state") != "minimized"
    ] if (want_url_uia or want_tabs_uia) else []

    uia_results_map = query_browsers_uia_batch(
        browser_hwnds_for_uia,
        want_url=want_url_uia,
        want_tabs=want_tabs_uia,
        errors=errors,
        diagnostics=diagnostics,
    ) if browser_hwnds_for_uia else {}

    browser_and_viewer_context = []
    for cw in candidate_windows:
        cat = cw.get("category") or classify_app_category(
            cw["process_name"], cw["exe_path"], cw["title"], class_name=cw.get("class_name", "")
        )
        if cat in ("browser", "pdf_viewer", "editor", "office", "file_dialog"):
            uia_res = uia_results_map.get(cw["hwnd"]) if cat == "browser" else None
            browser_and_viewer_context.append(
                infer_browser_or_viewer_context(cw, with_url=want_url_uia, with_tabs=want_tabs_uia, uia_res=uia_res)
            )
    t_ctx_1 = time.perf_counter()

    t_res_0 = time.perf_counter()
    resolved_documents = resolve_open_document_paths(
        z_windows, effective_target_window, explorer_windows, office_open_docs,
        exclude_harness=exclude_harness,
    )
    t_res_1 = time.perf_counter()

    timings = {
        "windows_enum_ms": round((t_win_1 - t_win_0) * 1000.0, 2),
        "explorer_office_com_ms": round((t_com_1 - t_com_0) * 1000.0, 2),
        "browser_viewer_ctx_ms": round((t_ctx_1 - t_ctx_0) * 1000.0, 2),
        "path_resolve_ms": round((t_res_1 - t_res_0) * 1000.0, 2),
        "total_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
    }

    cloaked_count = sum(1 for w in z_windows if w["is_cloaked"])
    limits_and_notes.append(f"DPI Awareness: {dpi_mode_label}.")
    limits_and_notes.append(f"Desktop Isolation: {desktop_note}.")
    limits_and_notes.append(
        f"Z-Order & Occlusion: {len(z_windows)} finestre enumerate ({cloaked_count} cloaked escluse)."
    )
    limits_and_notes.append(
        f"COM Explorer & Office: {len(explorer_windows)} finestre Explorer, {len(office_open_docs)} app Office attive."
    )
    limits_and_notes.append(
        f"Path Resolution: {len(resolved_documents)} documenti risolti su disco."
    )

    payload = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "timing_ms": timings,
        "monitors": monitors,
        "foreground_window": foreground_window,
        "effective_target_window": effective_target_window,
        "visible_side_by_side_windows": visible_side_by_side,
        "visible_side_by_side_by_monitor": side_by_side_grouped,
        "file_dialogs": file_dialogs,
        "windows_z_order": z_windows,
        "explorer_windows": explorer_windows,
        "office_open_docs": office_open_docs,
        "browser_and_viewer_context": browser_and_viewer_context,
        "resolved_documents": resolved_documents,
        "diagnostics": diagnostics,
        "errors": errors,
        "limits_and_notes": limits_and_notes,
    }
    payload["summary"] = generate_observe_summary(payload, dpi_mode_label)
    return payload


# ---------------------------------------------------------------------------
# Tier 3: Cattura Screenshot Multi-Monitor Silenziosa & Encoder PNG Pure-Python
# ---------------------------------------------------------------------------
def _png_chunk(chunk_type, data):
    """Costruisce un chunk PNG conforme allo standard (Length + Type + Data + CRC32)."""
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def encode_bgrx_to_png_pure_python(raw_buffer, width, height, compress_level=3):
    """
    Encoder PNG pure-Python stdlib (zlib + struct) ad alte prestazioni:
    converte BGRX -> RGB con bytearray slice assignment, aggiunge byte filter=0 per scanline
    e comprime in chunk IHDR / IDAT / IEND 100% conformi allo standard PNG.
    """
    n_pixels = width * height
    rgb = bytearray(n_pixels * 3)
    mv = memoryview(raw_buffer)
    rgb[0::3] = mv[2::4]  # R
    rgb[1::3] = mv[1::4]  # G
    rgb[2::3] = mv[0::4]  # B

    row_bytes = width * 3
    stride = row_bytes + 1
    scanlines = bytearray(height * stride)
    rgb_mv = memoryview(rgb)
    scan_mv = memoryview(scanlines)
    for y in range(height):
        src_off = y * row_bytes
        dst_off = y * stride + 1
        scan_mv[dst_off:dst_off + row_bytes] = rgb_mv[src_off:src_off + row_bytes]

    compressed = zlib.compress(scanlines, level=compress_level)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"".join((
        b"\x89PNG\r\n\x1a\n",
        _png_chunk(b"IHDR", ihdr),
        _png_chunk(b"IDAT", compressed),
        _png_chunk(b"IEND", b""),
    ))


def _capture_rect_bgrx(x, y, width, height):
    """Cattura via GDI BitBlt (SRCCOPY | CAPTUREBLT) un rettangolo del desktop virtuale in formato BGRX."""
    user32, gdi32, _, _, kernel32 = _get_win32_apis()
    t_start = time.perf_counter()

    hdc_screen = user32.GetDC(None)
    if not hdc_screen:
        err = ctypes.get_last_error() or kernel32.GetLastError()
        raise RuntimeError(f"GetDC(None) fallito (Win32 error {err})")

    hdc_mem = None
    hbm = None
    hbm_old = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            err = ctypes.get_last_error()
            raise RuntimeError(f"CreateCompatibleDC fallito (Win32 error {err})")

        hbm = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        if not hbm:
            err = ctypes.get_last_error()
            raise RuntimeError(f"CreateCompatibleBitmap({width}, {height}) fallito (Win32 error {err})")

        hbm_old = gdi32.SelectObject(hdc_mem, hbm)
        if not gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, x, y, RASTER_OP):
            err = ctypes.get_last_error()
            raise RuntimeError(f"BitBlt fallito per ({x}, {y}, {width}, {height}) (Win32 error {err})")

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        raw_buffer = ctypes.create_string_buffer(width * height * 4)
        lines_copied = gdi32.GetDIBits(hdc_mem, hbm, 0, height, raw_buffer, ctypes.byref(bmi), 0)
        if lines_copied != height:
            err = ctypes.get_last_error()
            raise RuntimeError(f"GetDIBits ha copiato {lines_copied}/{height} linee (Win32 error {err})")
    finally:
        if hdc_mem and hbm_old:
            gdi32.SelectObject(hdc_mem, hbm_old)
        if hbm:
            gdi32.DeleteObject(hbm)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        if hdc_screen:
            user32.ReleaseDC(None, hdc_screen)

    capture_ms = (time.perf_counter() - t_start) * 1000.0
    return raw_buffer, capture_ms


def _save_bgrx_as_png(raw_buffer, width, height, out_path, compress_level=3, use_pure_python_png=False):
    """Salva il buffer BGRX su disco come PNG usando Pillow se disponibile (e non forzato stdlib), altrimenti pure-Python."""
    t0 = time.perf_counter()
    if HAS_PILLOW and not use_pure_python_png:
        img = PILImage.frombuffer("RGB", (width, height), raw_buffer, "raw", "BGRX", 0, 1)
        img.save(out_path, format="PNG", compress_level=compress_level)
        encoder_used = "pillow"
    else:
        png_bytes = encode_bgrx_to_png_pure_python(raw_buffer, width, height, compress_level=compress_level)
        with open(out_path, "wb") as f:
            f.write(png_bytes)
        encoder_used = "pure_python_png"
    save_ms = (time.perf_counter() - t0) * 1000.0
    return encoder_used, save_ms


def execute_capture_screens(output_dir=None, compress_level=3, use_pure_python_png=False):
    """
    Cattura desktop virtuale e singoli monitor in file PNG DPI-Aware V2 silenziosi.
    """
    t_global_start = time.perf_counter()
    target_dir = output_dir or DEFAULT_SCREENS_DIR
    os.makedirs(target_dir, exist_ok=True)

    dpi_mode_label, dpi_diags = ensure_dpi_awareness()
    errors = []
    diagnostics = list(dpi_diags)

    with InteractiveDesktopScope(errors, diagnostics, prefer_input_first=True) as desk:
        user32, _, _, _, _ = _get_win32_apis()
        monitors = enumerate_monitors(errors)

        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)

        timings = {}
        vd_path = os.path.join(target_dir, "virtual_desktop.png")
        vd_buf, vd_cap_ms = _capture_rect_bgrx(vx, vy, vw, vh)
        encoder_used, vd_save_ms = _save_bgrx_as_png(
            vd_buf, vw, vh, vd_path, compress_level=compress_level, use_pure_python_png=use_pure_python_png
        )
        timings["virtual_desktop_capture_ms"] = round(vd_cap_ms, 2)
        timings["virtual_desktop_save_ms"] = round(vd_save_ms, 2)

        captures_monitors = []
        for mon in monitors:
            idx = mon["index"]
            fname = f"monitor_{idx}.png"
            mpath = os.path.join(target_dir, fname)
            r = mon["physical_rect"]
            mbuf, m_cap_ms = _capture_rect_bgrx(r["left"], r["top"], r["width"], r["height"])
            m_enc, m_save_ms = _save_bgrx_as_png(
                mbuf, r["width"], r["height"], mpath, compress_level=compress_level, use_pure_python_png=use_pure_python_png
            )
            captures_monitors.append({
                "index": idx,
                "device_name": mon["device_name"],
                "is_primary": mon["is_primary"],
                "file_name": fname,
                "file_path": os.path.abspath(mpath),
                "image_size": {"width": r["width"], "height": r["height"]},
                "file_bytes": os.path.getsize(mpath),
                "encoder": m_enc,
                "dpi": mon["dpi"],
                "scaling_pct": mon["scaling_pct"],
                "capture_ms": round(m_cap_ms, 2),
                "save_ms": round(m_save_ms, 2),
                "total_ms": round(m_cap_ms + m_save_ms, 2),
            })
            timings[f"monitor_{idx}_capture_ms"] = round(m_cap_ms, 2)
            timings[f"monitor_{idx}_save_ms"] = round(m_save_ms, 2)

    timings["total_execution_ms"] = round((time.perf_counter() - t_global_start) * 1000.0, 2)

    return {
        "status": "success",
        "desktop_attachment": desk.note,
        "dpi_mode": dpi_mode_label,
        "encoder": encoder_used,
        "monitors_count": len(monitors),
        "virtual_desktop": {
            "rect": {"left": vx, "top": vy, "width": vw, "height": vh, "right": vx + vw, "bottom": vy + vh}
        },
        "monitors": monitors,
        "captures": {
            "virtual_desktop": {
                "file_name": "virtual_desktop.png",
                "file_path": os.path.abspath(vd_path),
                "image_size": {"width": vw, "height": vh},
                "file_bytes": os.path.getsize(vd_path),
                "encoder": encoder_used,
                "capture_ms": round(vd_cap_ms, 2),
                "save_ms": round(vd_save_ms, 2),
                "total_ms": round(vd_cap_ms + vd_save_ms, 2),
            },
            "monitors": captures_monitors,
        },
        "timings": timings,
        "diagnostics": diagnostics,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Orchestrazione Cascade (Tier 1 -> Tier 2 -> Tier 3 opzionale) & CLI
# ---------------------------------------------------------------------------
def run_cascade(
    force_os=False,
    with_url=False,
    with_tabs=False,
    with_screens=False,
    out_dir=None,
    compress_level=3,
    use_pure_python_png=False,
    exclude_harness=True,
):
    """Orchestra la cascata intelligente Tier 1 Sidecar -> Tier 2 OS Observe -> Tier 3 Capture Screens."""
    if not force_os:
        tier1 = probe_sidecar_tier1(timeout=0.5)
        if tier1["selected_client"] is not None:
            return _build_tier1_cascade_result(tier1)
    else:
        tier1 = {
            "skipped": True,
            "reason": "--force-os specificato",
            "matched_port": None,
            "selected_client": None,
            "ports": {},
        }

    obs = run_os_observation(with_url=with_url, with_tabs=with_tabs, exclude_harness=exclude_harness)
    obs["tier_used"] = "tier2_os_observe"
    obs["tier1_sidecar"] = tier1

    if with_screens:
        screens = execute_capture_screens(
            output_dir=out_dir or DEFAULT_SCREENS_DIR,
            compress_level=compress_level,
            use_pure_python_png=use_pure_python_png,
        )
        obs["tier_used"] = "tier2_os_observe+tier3_screens"
        obs["tier3_screens"] = screens
        if screens.get("errors"):
            obs["errors"].extend(screens["errors"])
        obs["summary"] = (
            obs["summary"]
            + f"\n📸 Tier 3 Screens catturati ({screens['encoder']}): {screens['captures']['virtual_desktop']['file_path']}"
        )

    return obs


def _emit_json_output(data, out_file="", pretty=False, summary_only=False):
    """Salva su eventuale file --out (log su stderr) e stampa JSON puro (o summary) su stdout."""
    if out_file:
        abs_out = os.path.abspath(out_file)
        parent = os.path.dirname(abs_out)
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)
        with open(abs_out, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"Output salvato con successo in: {abs_out}", file=sys.stderr)

    if summary_only and "summary" in data:
        print(data["summary"])
    elif not out_file or pretty:
        indent = 2 if pretty else None
        print(json.dumps(data, ensure_ascii=False, indent=indent))


def _build_arg_parser():
    parser = argparse.ArgumentParser(
        description="tools/os_vision.py - Motore OS Vision 3-Tier (Sidecar -> Win32/COM/UIA -> GDI Screens)"
    )
    parser.add_argument(
        "--include-antigravity",
        action="store_true",
        default=False,
        help="Include anche le finestre di Antigravity.exe nella selezione target e risoluzione documenti (default: escluse)",
    )
    sub = parser.add_subparsers(dest="command", help="Sotto-comando (default: cascade)")

    # cascade
    p_cas = sub.add_parser("cascade", help="Esecuzione intelligente a cascata Tier 1 -> Tier 2 -> Tier 3 (--with-screens)")
    p_cas.add_argument("--force-os", action="store_true", help="Salta fast-path Tier 1 Sidecar e forza ispezione OS")
    p_cas.add_argument(
        "--include-antigravity",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Include anche le finestre di Antigravity.exe nella selezione target e risoluzione documenti (default: escluse)",
    )
    p_cas.add_argument("--with-url", action="store_true", help="Estrae barra indirizzi browser via UIA batch")
    p_cas.add_argument("--with-tabs", action="store_true", help="Estrae tab browser aperte via UIA batch")
    p_cas.add_argument("--with-screens", action="store_true", help="Esegue anche Tier 3 capture-screens")
    p_cas.add_argument("--out-dir", "--output-dir", dest="out_dir", default=DEFAULT_SCREENS_DIR, help="Directory output PNG per Tier 3")
    p_cas.add_argument("--compress-level", type=int, default=3, choices=range(0, 10), help="Compressione zlib PNG (0-9)")
    p_cas.add_argument("--use-pure-python-png", action="store_true", help="Forza encoder PNG pure-Python stdlib")
    p_cas.add_argument("--pretty", action="store_true", help="Stampa JSON formattato (indent=2)")
    p_cas.add_argument("--out", type=str, default="", help="Salva l'output JSON su file")
    p_cas.add_argument("--summary", action="store_true", help="Stampa il riepilogo testuale")

    # observe
    p_obs = sub.add_parser("observe", help="Esegue direttamente Tier 2 OS Vision (Win32, COM, UIA, Path Resolution)")
    p_obs.add_argument(
        "--include-antigravity",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Include anche le finestre di Antigravity.exe nella selezione target e risoluzione documenti (default: escluse)",
    )
    p_obs.add_argument("--with-url", action="store_true", help="Estrae barra indirizzi browser via UIA batch")
    p_obs.add_argument("--with-tabs", action="store_true", help="Estrae tab browser aperte via UIA batch")
    p_obs.add_argument("--pretty", action="store_true", help="Stampa JSON formattato (indent=2)")
    p_obs.add_argument("--out", type=str, default="", help="Salva l'output JSON su file")
    p_obs.add_argument("--summary", action="store_true", help="Stampa il riepilogo testuale")

    # capture-screens
    p_cap = sub.add_parser("capture-screens", help="Esegue Tier 3 Piano C: cattura PNG multi-monitor silenziosa")
    p_cap.add_argument("--out-dir", "--output-dir", dest="out_dir", default=DEFAULT_SCREENS_DIR, help="Directory output PNG")
    p_cap.add_argument("--compress-level", type=int, default=3, choices=range(0, 10), help="Compressione zlib PNG (0-9)")
    p_cap.add_argument("--use-pure-python-png", action="store_true", help="Forza encoder PNG pure-Python stdlib")
    p_cap.add_argument("--pretty", action="store_true", help="Stampa JSON formattato (indent=2)")
    p_cap.add_argument("--out", type=str, default="", help="Salva l'output JSON su file")

    return parser


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    known_cmds = {"cascade", "observe", "capture-screens"}
    if not raw_argv:
        raw_argv = ["cascade"]
    else:
        cmd_idx = next((i for i, a in enumerate(raw_argv) if a in known_cmds), None)
        if cmd_idx is not None and cmd_idx > 0:
            cmd = raw_argv.pop(cmd_idx)
            raw_argv.insert(0, cmd)
        elif raw_argv[0] not in known_cmds and "-h" not in raw_argv and "--help" not in raw_argv:
            raw_argv = ["cascade"] + raw_argv

    parser = _build_arg_parser()
    args = parser.parse_args(raw_argv)
    exclude_harness = not getattr(args, "include_antigravity", False)

    try:
        if args.command == "observe":
            data = run_os_observation(
                with_url=args.with_url,
                with_tabs=args.with_tabs,
                exclude_harness=exclude_harness,
            )
            _emit_json_output(data, out_file=args.out, pretty=args.pretty, summary_only=args.summary)
        elif args.command == "capture-screens":
            data = execute_capture_screens(
                output_dir=args.out_dir,
                compress_level=args.compress_level,
                use_pure_python_png=args.use_pure_python_png,
            )
            _emit_json_output(data, out_file=args.out, pretty=args.pretty)
        else:
            data = run_cascade(
                force_os=args.force_os,
                with_url=args.with_url,
                with_tabs=args.with_tabs,
                with_screens=args.with_screens,
                out_dir=args.out_dir,
                compress_level=args.compress_level,
                use_pure_python_png=args.use_pure_python_png,
                exclude_harness=exclude_harness,
            )
            _emit_json_output(data, out_file=args.out, pretty=args.pretty, summary_only=args.summary)
    except Exception as exc:
        err_res = {
            "status": "error",
            "error_type": exc.__class__.__name__,
            "error_message": str(exc),
        }
        print(json.dumps(err_res, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
