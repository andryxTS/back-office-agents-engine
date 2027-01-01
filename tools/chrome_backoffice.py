#!/usr/bin/env python3
"""
chrome_backoffice.py — Gestore istanza Chrome dedicata Back-Office (profilo isolato + CDP :9223).

Comandi CLI:
  start            Avvia (o riutilizza) Chrome Back-Office [--minimized | --hidden | --visible | --headless] [--mute-audio | --no-mute-audio] [--dock]
  status           Verifica stato CDP, tab aperte e timer inattività
  show             Prepara in taskbar con lampeggio (DEFAULT, zero focus-steal) o porta in primo piano con --foreground [--flash | --no-flash] [--dock]
  hide             Nasconde (SW_HIDE) la finestra di Chrome Back-Office [--if-offscreen | --if-not-foreground] [--idle-stop MIN]
  idle-stop        Arma/rinnova il timer esterno di chiusura automatica (default 10 min, solo se hidden)
  cancel-idle-stop Disarma/cancella il timer di chiusura automatica
  stop             Chiude pulitamente SOLO l'istanza sulla porta indicata (mai il Chrome personale)
  create-shortcut  Crea il collegamento .lnk sul Desktop (o --dest)

Zero dipendenze esterne obbligatorie (solo Python 3 stdlib + Win32 ctypes / PowerShell).
"""

import argparse
import ctypes
import ctypes.wintypes
import datetime
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_PORT = 9223
DEFAULT_PROFILE_DIR = (
    os.environ.get("BACKOFFICE_CHROME_PROFILE_DIR", "").strip()
    or os.path.join(os.path.expanduser("~"), "BackOffice", "ChromeBackOffice")
)
DEFAULT_SHORTCUT_NAME = "Chrome Back-Office"
DEFAULT_IDLE_MINUTES = 10.0
IDLE_TIMER_FILENAME = "idle_timer.json"
RUNTIME_MODE_FILENAME = "runtime_mode.json"
HIDDEN_OK_FILENAME = "last_hidden_ok.json"

# Win32 constants
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOW = 5
SW_MINIMIZE = 6
SW_SHOWMINNOACTIVE = 7
SW_RESTORE = 9
WM_CLOSE = 0x0010
FLASHW_STOP = 0
FLASHW_TRAY = 0x00000002
FLASHW_TIMERNOFG = 0x0000000C
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_SHOW = 0x8002
WINEVENT_OUTOFCONTEXT = 0x0000
TH32CS_SNAPPROCESS = 0x00000002
PM_REMOVE = 0x0001

MONITOR_DEFAULTTONULL = 0
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

_SHELL_EXCLUDED_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Windows.UI.Core.CoreWindow",
    "ForegroundStaging",
    "Shell_InputSwitchTopLevelWindow",
}

_SHELL_EXCLUDED_PROCESSES = {
    "stopoverlay.exe",
    "textinputhost.exe",
    "searchhost.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
}

_BROWSER_PROCESSES = {
    "brave.exe",
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
    "safari.exe",
}


class POINT(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.wintypes.LONG),
        ("y", ctypes.wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.DWORD),
        ("rcMonitor", ctypes.wintypes.RECT),
        ("rcWork", ctypes.wintypes.RECT),
        ("dwFlags", ctypes.wintypes.DWORD),
    ]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.wintypes.UINT),
        ("flags", ctypes.wintypes.UINT),
        ("showCmd", ctypes.wintypes.UINT),
        ("ptMinPosition", POINT),
        ("ptMaxPosition", POINT),
        ("rcNormalPosition", ctypes.wintypes.RECT),
    ]


class FLASHWINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.UINT),
        ("hwnd", ctypes.wintypes.HWND),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("uCount", ctypes.wintypes.UINT),
        ("dwTimeout", ctypes.wintypes.DWORD),
    ]


def stop_flash(hwnd: int) -> None:
    """Ferma qualsiasi lampeggio (arancione/rosso) sulla barra delle applicazioni per hwnd."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        fwi = FLASHWINFO(
            cbSize=ctypes.sizeof(FLASHWINFO),
            hwnd=hwnd,
            dwFlags=FLASHW_STOP,
            uCount=0,
            dwTimeout=0,
        )
        user32.FlashWindowEx(ctypes.byref(fwi))
    except Exception:
        pass


def flash_taskbar_attention(hwnd: int, count: int = 5) -> None:
    """Fa lampeggiare l'icona sulla taskbar (ambra/rosso) senza rubare il focus finché l'utente non la apre."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        fwi = FLASHWINFO(
            cbSize=ctypes.sizeof(FLASHWINFO),
            hwnd=hwnd,
            dwFlags=FLASHW_TRAY | FLASHW_TIMERNOFG,
            uCount=int(max(1, count)),
            dwTimeout=0,
        )
        user32.FlashWindowEx(ctypes.byref(fwi))
    except Exception:
        pass


def print_json(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _trigger_dock_best_effort() -> bool:
    """
    Richiama `tools/dock_control.py dock` in modo best-effort, non bloccante e silenzioso.
    Restituisce True se il processo è stato avviato, False in caso di assenza o errore.
    """
    if os.environ.get("BACKOFFICE_DISABLE_DOCK_TRIGGER", "").strip().lower() in ("1", "true", "yes"):
        return False
    if (
        ("unittest" in sys.modules or "pytest" in sys.modules)
        and os.environ.get("BACKOFFICE_ALLOW_DOCK_IN_TESTS", "").strip() != "1"
    ):
        return False
    try:
        dock_script = Path(__file__).resolve().with_name("dock_control.py")
        if not dock_script.is_file():
            return False

        cmd = [sys.executable, str(dock_script), "dock"]
        if sys.platform == "win32":
            creationflags = (NO_WINDOW_FLAGS or DETACHED_PROCESS) | CREATE_NEW_PROCESS_GROUP
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
                close_fds=True,
            )
        else:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        return True
    except Exception:
        return False


def find_chrome_executable() -> Optional[str]:
    """Individua automaticamente chrome.exe su Windows (con fallback PATH)."""
    candidates: List[str] = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(
            os.path.join(local_app_data, "Google", "Chrome", "Application", "chrome.exe")
        )

    for path in candidates:
        if os.path.isfile(path):
            return path

    for name in ("chrome", "chrome.exe", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found

    return None


def _get_chrome_major_version(chrome_exe: Optional[str]) -> str:
    """Ricava la major version di Chrome dalle cartelle versione adiacenti a chrome.exe (<1ms, zero subprocess)."""
    if chrome_exe:
        try:
            base_dir = os.path.dirname(os.path.abspath(chrome_exe))
            best_ver: Optional[Tuple[int, ...]] = None
            for entry in os.listdir(base_dir):
                if re.match(r"^\d+\.\d+\.\d+\.\d+$", entry):
                    parts = tuple(int(p) for p in entry.split("."))
                    if best_ver is None or parts > best_ver:
                        best_ver = parts
            if best_ver:
                return str(best_ver[0])
        except OSError:
            pass
    return "136"


def _build_clean_user_agent(chrome_exe: Optional[str] = None) -> str:
    major = _get_chrome_major_version(chrome_exe)
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{major}.0.0.0 Safari/537.36"
    )


def _runtime_mode_path(profile_dir: str) -> str:
    return os.path.join(os.path.abspath(profile_dir), RUNTIME_MODE_FILENAME)


def resolve_mute_audio(mode: str, mute_audio: Optional[bool] = None) -> bool:
    """
    Determina se avviare ChromeBackOffice con `--mute-audio`.
      - Override esplicito (`mute_audio=True|False`): ha sempre precedenza.
      - Default automatico per modalità:
          * `visible` -> audio attivo (`False`)
          * `hidden` / `minimized` / `headless` -> silenzioso (`True`)
    """
    if mute_audio is not None:
        return bool(mute_audio)
    return str(mode or "hidden").lower() != "visible"


def _write_runtime_mode(
    profile_dir: str,
    port: int,
    mode: str,
    pid: Optional[int],
    muted: Optional[bool] = None,
) -> None:
    try:
        os.makedirs(profile_dir, exist_ok=True)
        path = _runtime_mode_path(profile_dir)
        tmp = f"{path}.{os.getpid()}.tmp"
        payload: Dict[str, Any] = {
            "port": int(port),
            "mode": str(mode),
            "pid": pid,
            "ts": time.time(),
        }
        if muted is not None:
            payload["muted"] = bool(muted)
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def is_cdp_muted(port: int, profile_dir: Optional[str] = None) -> Optional[bool]:
    """Restituisce True/False se lo stato audio dell'istanza attiva è noto da runtime_mode.json, altrimenti None."""
    rt = _read_runtime_mode(profile_dir)
    if isinstance(rt, dict) and int(rt.get("port", -1)) == int(port) and isinstance(rt.get("muted"), bool):
        return bool(rt["muted"])
    return None


def _read_runtime_mode(profile_dir: Optional[str]) -> Optional[Dict[str, Any]]:
    if not profile_dir:
        return None
    path = _runtime_mode_path(profile_dir)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _clear_runtime_mode(profile_dir: Optional[str]) -> None:
    if not profile_dir:
        return
    try:
        path = _runtime_mode_path(profile_dir)
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def _hidden_ok_path(profile_dir: str) -> str:
    return os.path.join(os.path.abspath(profile_dir), HIDDEN_OK_FILENAME)


def _write_hidden_ok(profile_dir: str, port: int, hidden_count: int) -> None:
    try:
        os.makedirs(profile_dir, exist_ok=True)
        path = _hidden_ok_path(profile_dir)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(
                {"ts": time.time(), "port": int(port), "hidden_count": int(hidden_count)},
                fh,
                ensure_ascii=False,
            )
        os.replace(tmp, path)
    except OSError:
        pass


def _is_recent_hidden_ok(profile_dir: str, port: int, max_age_sec: float = 8.0) -> bool:
    path = _hidden_ok_path(profile_dir)
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return False
        if int(data.get("port", -1)) != int(port):
            return False
        if int(data.get("hidden_count", 0)) <= 0:
            return False
        return (time.time() - float(data.get("ts", 0))) <= max_age_sec
    except Exception:
        return False


def is_cdp_headless(
    port: int,
    profile_dir: Optional[str] = None,
    version_info: Optional[Dict[str, Any]] = None,
) -> bool:
    """Rileva se l'istanza ChromeBackOffice su `port` è in esecuzione in modalità --headless=new."""
    vi = version_info if version_info is not None else cdp_get_json(port, "/json/version", timeout=1.5)
    if isinstance(vi, dict):
        browser_str = str(vi.get("Browser") or "").lower()
        if "headless" in browser_str:
            return True
    rt = _read_runtime_mode(profile_dir)
    if isinstance(rt, dict) and int(rt.get("port", -1)) == int(port) and rt.get("mode") == "headless":
        if vi is not None:
            return True
    return False


def build_chrome_flags(
    port: int,
    profile_dir: str,
    mode: str,
    url: Optional[str] = None,
    window_size: Optional[Tuple[int, int]] = None,
    chrome_exe: Optional[str] = None,
    mute_audio: Optional[bool] = None,
) -> List[str]:
    should_mute = resolve_mute_audio(mode, mute_audio)
    flags = [
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if should_mute:
        flags.append("--mute-audio")
    flags.extend(
        [
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
        ]
    )
    if window_size and window_size[0] > 0 and window_size[1] > 0:
        flags.append(f"--window-size={int(window_size[0])},{int(window_size[1])}")
    elif mode == "headless":
        flags.append("--window-size=1366,900")
    if mode in ("minimized", "hidden"):
        flags.append("--window-position=-32000,-32000")
    elif mode == "headless":
        flags.append("--headless=new")
        flags.append(f"--user-agent={_build_clean_user_agent(chrome_exe)}")
    if url:
        flags.append(url)
    return flags


def cdp_get_json(port: int, endpoint: str, timeout: float = 2.0) -> Optional[Any]:
    url = f"http://127.0.0.1:{port}{endpoint}"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None
    return None


def cdp_open_url(port: int, target_url: str, timeout: float = 3.0) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Apre una nuova tab via CDP /json/new?<url> (PUT con fallback GET)."""
    encoded = urllib.parse.quote(target_url, safe=":/?&=#%+-_.~")
    endpoint = f"http://127.0.0.1:{port}/json/new?{encoded}"

    for method in ("PUT", "GET"):
        req = urllib.request.Request(endpoint, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    raw = resp.read().decode("utf-8", errors="replace")
                    try:
                        return True, json.loads(raw)
                    except json.JSONDecodeError:
                        return True, {"raw": raw}
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return False, None


def cdp_activate_target(port: int, target_id: str, timeout: float = 2.0) -> bool:
    """Attiva una tab Chrome esistente via CDP /json/activate/<target_id>."""
    tid = str(target_id or "").strip()
    if not tid:
        return False
    encoded_id = urllib.parse.quote(tid, safe="")
    endpoint = f"http://127.0.0.1:{port}/json/activate/{encoded_id}"
    req = urllib.request.Request(endpoint, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _normalize_url_for_tab_match(raw_url: str) -> Tuple[str, urllib.parse.SplitResult]:
    parsed = urllib.parse.urlsplit(raw_url.strip())
    scheme = (parsed.scheme or "").lower()
    netloc = (parsed.netloc or "").lower()
    path = (parsed.path or "").rstrip("/")
    query = parsed.query or ""
    if scheme and netloc:
        norm = f"{scheme}://{netloc}{path}{('?' + query) if query else ''}"
    else:
        norm = raw_url.strip().rstrip("/")
    return norm, parsed


def cdp_find_matching_tab(
    port: int, url_or_pattern: str, timeout: float = 2.0
) -> Optional[Dict[str, Any]]:
    """
    Cerca in /json/list una tab `type == "page"` corrispondente a url_or_pattern:
      1. Match esatto (ignorando `/` finale e maiuscole su scheme/host);
      2. Match prefisso con confine di path (`norm_tab.startswith(norm_target)`);
      3. Pattern senza schema (es. "github.com"): match substring case-insensitive;
      4. URL root con schema (es. "https://keep.google.com/"): match stesso hostname.
    Non matcha deep-path diversi dello stesso dominio.
    """
    pattern = (url_or_pattern or "").strip()
    if not pattern:
        return None
    raw_tabs = cdp_get_json(port, "/json/list", timeout=timeout)
    if not isinstance(raw_tabs, list):
        return None

    pages = [
        t
        for t in raw_tabs
        if isinstance(t, dict)
        and t.get("type") == "page"
        and isinstance(t.get("id"), str)
        and t.get("id")
        and isinstance(t.get("url"), str)
        and t.get("url")
    ]
    if not pages:
        return None

    norm_target, parsed_target = _normalize_url_for_tab_match(pattern)
    has_scheme = bool(parsed_target.scheme and parsed_target.netloc)
    is_root_url = has_scheme and (parsed_target.path in ("", "/")) and not parsed_target.query

    # 1. Match esatto
    for t in pages:
        norm_tab, _ = _normalize_url_for_tab_match(t["url"])
        if norm_tab == norm_target:
            return t

    # 2. Match prefisso (solo se target ha schema)
    if has_scheme:
        for t in pages:
            norm_tab, _ = _normalize_url_for_tab_match(t["url"])
            if norm_tab.startswith(norm_target):
                rest = norm_tab[len(norm_target):]
                if not rest or rest[0] in ("/", "?", "#"):
                    return t

    # 3. Pattern senza schema (es. "github.com")
    if not has_scheme:
        pat_low = pattern.lower()
        for t in pages:
            if pat_low in t["url"].lower():
                return t
        return None

    # 4. URL root (es. "https://keep.google.com/" o "https://web.whatsapp.com") -> stesso hostname
    if is_root_url:
        target_host = parsed_target.netloc.lower()
        for t in pages:
            _, parsed_tab = _normalize_url_for_tab_match(t["url"])
            if parsed_tab.netloc.lower() == target_host:
                return t

    return None


def _normalize_path_for_match(path_str: str) -> str:
    cleaned = path_str.strip().strip('"').strip("'")
    if not cleaned:
        return ""
    return os.path.normcase(os.path.normpath(cleaned)).rstrip("\\/")


def _extract_user_data_dir(cmdline: str) -> Optional[str]:
    m = re.search(r'--user-data-dir=(?:"([^"]+)"|\'([^\']+)\'|(\S+))', cmdline, re.IGNORECASE)
    if not m:
        return None
    raw = m.group(1) or m.group(2) or m.group(3) or ""
    return _normalize_path_for_match(raw) or None


def get_chrome_pids_for_port(port: int, profile_dir: Optional[str] = None) -> List[int]:
    """
    Restituisce i PID dei processi chrome.exe associati a `--remote-debugging-port=<port>`
    O a `--user-data-dir=<profile_dir>` (normalizzando slash e case), includendo il
    processo browser padre se anch'esso e' chrome.exe.
    """
    if sys.platform != "win32":
        return []

    ps_script = (
        "$p = Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" "
        "| Select-Object ProcessId, ParentProcessId, CommandLine; "
        "if ($p) { @($p) | ConvertTo-Json -Compress } else { '[]' }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            creationflags=NO_WINDOW_FLAGS,
        )
        out = (proc.stdout or "").strip()
        if not out:
            return []
        data = json.loads(out)
        if isinstance(data, dict):
            rows = [data]
        elif isinstance(data, list):
            rows = [r for r in data if isinstance(r, dict)]
        else:
            return []
    except Exception:
        return []

    port_re = re.compile(rf"--remote-debugging-port={port}(?:\s|$)", re.IGNORECASE)
    target_profile = _normalize_path_for_match(profile_dir) if profile_dir else None

    all_chrome_pids = set()
    parent_map: Dict[int, int] = {}
    matched_pids: List[int] = []
    matched_set = set()

    for row in rows:
        pid_raw = row.get("ProcessId")
        if not isinstance(pid_raw, int):
            continue
        all_chrome_pids.add(pid_raw)
        ppid_raw = row.get("ParentProcessId")
        if isinstance(ppid_raw, int):
            parent_map[pid_raw] = ppid_raw

        cmdline = row.get("CommandLine") or ""
        if not isinstance(cmdline, str):
            continue

        is_match = bool(port_re.search(cmdline))
        if not is_match and target_profile:
            row_profile = _extract_user_data_dir(cmdline)
            if row_profile and row_profile == target_profile:
                is_match = True

        if is_match and pid_raw not in matched_set:
            matched_set.add(pid_raw)
            matched_pids.append(pid_raw)

    # Includi eventuali processi browser padre (chrome.exe) dei processi matchati
    for pid in list(matched_pids):
        ppid = parent_map.get(pid)
        if ppid and ppid in all_chrome_pids and ppid not in matched_set:
            matched_set.add(ppid)
            matched_pids.insert(0, ppid)

    return matched_pids


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.wintypes.DWORD),
        ("cntUsage", ctypes.wintypes.DWORD),
        ("th32ProcessID", ctypes.wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.wintypes.DWORD),
        ("cntThreads", ctypes.wintypes.DWORD),
        ("th32ParentProcessID", ctypes.wintypes.DWORD),
        ("pcPriClassBase", ctypes.wintypes.LONG),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _get_chrome_pids_fast_win32(seed_pids: Any) -> set:
    """
    Trova in <1ms (zero PowerShell) tutti i PID chrome.exe discendenti/genitori di seed_pids
    tramite CreateToolhelp32Snapshot.
    """
    seeds = {int(p) for p in seed_pids if p}
    if sys.platform != "win32" or not seeds:
        return seeds
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = ctypes.wintypes.BOOL
        kernel32.Process32NextW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = ctypes.wintypes.BOOL
        kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        kernel32.CloseHandle.restype = ctypes.wintypes.BOOL

        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == ctypes.wintypes.HANDLE(-1).value:
            return seeds
        try:
            chrome_parent: Dict[int, int] = {}
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                if str(entry.szExeFile).lower() == "chrome.exe":
                    chrome_parent[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))

            found = set(seeds)
            changed = True
            while changed:
                changed = False
                for pid, ppid in chrome_parent.items():
                    if pid in found and ppid in chrome_parent and ppid not in found:
                        found.add(ppid)
                        changed = True
                    elif ppid in found and pid not in found:
                        found.add(pid)
                        changed = True
            return found
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        return seeds


def find_windows_for_pids(pids: List[int], require_title: bool = True) -> List[int]:
    """
    Trova gli HWND delle finestre top-level `Chrome_WidgetWin_1` appartenenti ai PID dati
    (incluse finestre nascoste con SW_HIDE o minimizzate).
    Se require_title=False (usato durante hide), intercetta anche finestre appena create
    prima che il titolo venga popolato purché visibili o con WS_EX_APPWINDOW.
    """
    if sys.platform != "win32" or not pids:
        return []

    user32 = ctypes.windll.user32
    _configure_user32_signatures(user32)
    pid_set = set(pids)
    hwnds: List[int] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )

    def _callback(hwnd: int, _lparam: int) -> bool:
        proc_id = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
        if proc_id.value in pid_set:
            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            if class_buf.value == "Chrome_WidgetWin_1":
                title_len = int(user32.GetWindowTextLengthW(hwnd))
                if require_title:
                    if title_len > 0:
                        hwnds.append(hwnd)
                else:
                    if (
                        title_len > 0
                        or bool(user32.IsWindowVisible(hwnd))
                        or bool(_get_window_exstyle(user32, hwnd) & WS_EX_APPWINDOW)
                    ):
                        hwnds.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    return hwnds


def find_chrome_windows_for_port(
    port: int, profile_dir: Optional[str] = None
) -> List[int]:
    """Risolve gli HWND principali di ChromeBackOffice per porta CDP e/o profile_dir."""
    pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
    return find_windows_for_pids(pids)


def get_adaptive_window_rect() -> Tuple[int, int, int, int, int, int]:
    """
    Calcola un rettangolo finestra adattivo (85% larghezza, 88% altezza) centrato
    nell'area utile del monitor primario (SPI_GETWORKAREA).
    Restituisce (x, y, right, bottom, w, h).
    """
    left, top, right, bottom = 0, 0, 1920, 1040
    if sys.platform == "win32":
        try:
            work_area = ctypes.wintypes.RECT()
            ok = ctypes.windll.user32.SystemParametersInfoW(
                0x0030, 0, ctypes.byref(work_area), 0
            )
            if ok and work_area.right > work_area.left and work_area.bottom > work_area.top:
                left = int(work_area.left)
                top = int(work_area.top)
                right = int(work_area.right)
                bottom = int(work_area.bottom)
        except Exception:
            pass
    w = int((right - left) * 0.85)
    h = int((bottom - top) * 0.88)
    x = left + (right - left - w) // 2
    y = top + (bottom - top - h) // 2
    return (x, y, x + w, y + h, w, h)


def _get_process_name_win32(pid: int) -> str:
    """Risolve il nome eseguibile (lowercase) di un PID via Win32 ctypes (< 1ms, zero PowerShell)."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
    kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.wintypes.DWORD,
        ctypes.wintypes.LPWSTR,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL

    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not hproc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(hproc)
    return ""


def _clamp_rect_to_work_area(
    rect: Tuple[int, int, int, int], work_area: Tuple[int, int, int, int]
) -> Tuple[int, int, int, int]:
    """Clampa un rettangolo finestra in modo sicuro rispetto a rcWork (tollerando bordi DWM di <= 16px)."""
    l, t, r, b = rect
    wl, wt, wr, wb = work_area
    tol = 16
    if l < wl - tol:
        l = wl
    if t < wt - tol:
        t = wt
    if r > wr + tol:
        r = wr
    if b > wb + tol:
        b = wb
    if r - l < 400 or b - t < 300:
        w = int((wr - wl) * 0.85)
        h = int((wb - wt) * 0.88)
        x = wl + (wr - wl - w) // 2
        y = wt + (wb - wt - h) // 2
        return (x, y, x + w, y + h)
    return (l, t, r, b)


def compute_smart_target_rect(exclude_pids: Optional[Any] = None) -> Dict[str, Any]:
    """
    Calcola il rettangolo target intelligente sul monitor attivo dell'utente con cascata a 3 livelli:
      - level1_browser: ricalca il browser piu' grande sul monitor attivo (esclusi exclude_pids)
      - level2_largest_app: ricalca la finestra non-Antigravity piu' grande sul monitor attivo
      - level3_antigravity_side: affianca Antigravity.exe a tutta altezza se spazio libero > 50%
      - level3_fallback: viewport adattivo 85% x 88% centrato in rcWork
    """
    work_l, work_t, work_r, work_b = 0, 0, 1920, 1040
    mon_l, mon_t, mon_r, mon_b = 0, 0, 1920, 1040

    if sys.platform != "win32":
        w = int((work_r - work_l) * 0.85)
        h = int((work_b - work_t) * 0.88)
        x = work_l + (work_r - work_l - w) // 2
        y = work_t + (work_b - work_t - h) // 2
        return {
            "rect": (x, y, x + w, y + h),
            "work_area": (work_l, work_t, work_r, work_b),
            "monitor_area": (mon_l, mon_t, mon_r, mon_b),
            "level": "level3_fallback",
            "matched_process": None,
            "matched_title": None,
        }

    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.wintypes.HWND
    user32.MonitorFromWindow.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.DWORD]
    user32.MonitorFromWindow.restype = ctypes.wintypes.HANDLE
    user32.MonitorFromPoint.argtypes = [POINT, ctypes.wintypes.DWORD]
    user32.MonitorFromPoint.restype = ctypes.wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = ctypes.wintypes.BOOL

    # 1. Monitor attivo dell'utente
    got_monitor = False
    try:
        fg = user32.GetForegroundWindow()
        hmon = user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST) if fg else None
        if not hmon:
            pt = POINT()
            if user32.GetCursorPos(ctypes.byref(pt)):
                hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
        if hmon:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                rw = mi.rcWork
                rm = mi.rcMonitor
                if rw.right > rw.left and rw.bottom > rw.top:
                    work_l, work_t, work_r, work_b = int(rw.left), int(rw.top), int(rw.right), int(rw.bottom)
                    mon_l, mon_t, mon_r, mon_b = int(rm.left), int(rm.top), int(rm.right), int(rm.bottom)
                    got_monitor = True
    except Exception:
        pass

    if not got_monitor:
        try:
            wa = ctypes.wintypes.RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0):
                if wa.right > wa.left and wa.bottom > wa.top:
                    work_l, work_t, work_r, work_b = int(wa.left), int(wa.top), int(wa.right), int(wa.bottom)
                    mon_l, mon_t, mon_r, mon_b = work_l, work_t, work_r, work_b
        except Exception:
            pass

    work_area = (work_l, work_t, work_r, work_b)
    monitor_area = (mon_l, mon_t, mon_r, mon_b)
    exclude_set = set(int(p) for p in exclude_pids) if exclude_pids else set()

    # 2. EnumWindows delle finestre candidate sul monitor attivo
    candidates: List[Dict[str, Any]] = []
    pid_name_cache: Dict[int, str] = {}

    EnumWindowsProc = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM
    )

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            title_len = int(user32.GetWindowTextLengthW(hwnd))
            if title_len <= 0:
                return True

            proc_id = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            pid = int(proc_id.value)
            if pid in exclude_set:
                return True

            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            cls_name = class_buf.value
            if cls_name in _SHELL_EXCLUDED_CLASSES:
                return True

            r = ctypes.wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
                return True
            w = int(r.right) - int(r.left)
            h = int(r.bottom) - int(r.top)
            if w <= 0 or h <= 0:
                return True
            area = w * h
            if area <= 40000:
                return True

            # Appartenenza al monitor attivo: intersezione > 50% o centro dentro rcWork
            cx = (int(r.left) + int(r.right)) // 2
            cy = (int(r.top) + int(r.bottom)) // 2
            center_in = (work_l <= cx <= work_r) and (work_t <= cy <= work_b)
            inter_w = max(0, min(int(r.right), work_r) - max(int(r.left), work_l))
            inter_h = max(0, min(int(r.bottom), work_b) - max(int(r.top), work_t))
            inter_area = inter_w * inter_h
            if not center_in and (inter_area / float(area)) <= 0.5:
                return True

            if pid not in pid_name_cache:
                pid_name_cache[pid] = _get_process_name_win32(pid)
            proc_name = pid_name_cache[pid]
            if not proc_name or proc_name in _SHELL_EXCLUDED_PROCESSES:
                return True

            title_buf = ctypes.create_unicode_buffer(min(title_len + 1, 512))
            user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
            title = title_buf.value.strip()
            if proc_name == "applicationframehost.exe" and not title:
                return True

            candidates.append(
                {
                    "hwnd": int(hwnd),
                    "pid": pid,
                    "process": proc_name,
                    "title": title,
                    "rect": (int(r.left), int(r.top), int(r.right), int(r.bottom)),
                    "area": area,
                }
            )
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)

    # 3. Cascata a 3 livelli
    # Livello 1: Altro browser sul monitor attivo
    browsers = [c for c in candidates if c["process"] in _BROWSER_PROCESSES]
    if browsers:
        best = max(browsers, key=lambda c: c["area"])
        return {
            "rect": _clamp_rect_to_work_area(best["rect"], work_area),
            "work_area": work_area,
            "monitor_area": monitor_area,
            "level": "level1_browser",
            "matched_process": best["process"],
            "matched_title": best["title"],
        }

    # Livello 2: Finestra piu' grande non-Antigravity sul monitor attivo
    non_ag = [c for c in candidates if c["process"] != "antigravity.exe"]
    if non_ag:
        best = max(non_ag, key=lambda c: c["area"])
        return {
            "rect": _clamp_rect_to_work_area(best["rect"], work_area),
            "work_area": work_area,
            "monitor_area": monitor_area,
            "level": "level2_largest_app",
            "matched_process": best["process"],
            "matched_title": best["title"],
        }

    # Livello 3: Affiancamento ad Antigravity.exe
    ag_wins = [c for c in candidates if c["process"] == "antigravity.exe"]
    if ag_wins:
        ag = max(ag_wins, key=lambda c: c["area"])
        ag_l, _ag_t, ag_r, _ag_b = ag["rect"]
        left_space = ag_l - work_l
        right_space = work_r - ag_r
        work_w = work_r - work_l
        if max(left_space, right_space) > 0.5 * work_w:
            if left_space >= right_space:
                side_rect = (work_l, work_t, ag_l, work_b)
            else:
                side_rect = (ag_r, work_t, work_r, work_b)
            return {
                "rect": side_rect,
                "work_area": work_area,
                "monitor_area": monitor_area,
                "level": "level3_antigravity_side",
                "matched_process": ag["process"],
                "matched_title": ag["title"],
            }

    # Fallback: viewport adattivo 85% x 88% centrato in rcWork
    w = int((work_r - work_l) * 0.85)
    h = int((work_b - work_t) * 0.88)
    x = work_l + (work_r - work_l - w) // 2
    y = work_t + (work_b - work_t - h) // 2
    return {
        "rect": (x, y, x + w, y + h),
        "work_area": work_area,
        "monitor_area": monitor_area,
        "level": "level3_fallback",
        "matched_process": None,
        "matched_title": None,
    }


def _configure_user32_signatures(user32: Any) -> None:
    """Configura argtypes/restype su user32 per evitare troncamenti HWND su Windows 64-bit."""
    if sys.platform != "win32":
        return
    try:
        user32.SetWindowPos.argtypes = [
            ctypes.wintypes.HWND,
            ctypes.wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.wintypes.BOOL
        user32.ShowWindow.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.wintypes.BOOL
        user32.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
        user32.GetWindowRect.restype = ctypes.wintypes.BOOL
        user32.GetWindowPlacement.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        user32.GetWindowPlacement.restype = ctypes.wintypes.BOOL
        user32.SetWindowPlacement.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        user32.SetWindowPlacement.restype = ctypes.wintypes.BOOL
        user32.MonitorFromRect.argtypes = [ctypes.POINTER(ctypes.wintypes.RECT), ctypes.wintypes.DWORD]
        user32.MonitorFromRect.restype = ctypes.wintypes.HANDLE
        user32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]
        user32.IsWindowVisible.restype = ctypes.wintypes.BOOL
        user32.IsIconic.argtypes = [ctypes.wintypes.HWND]
        user32.IsIconic.restype = ctypes.wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [ctypes.wintypes.HWND]
        user32.SetForegroundWindow.restype = ctypes.wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = ctypes.wintypes.HWND
    except Exception:
        pass


def _get_window_exstyle(user32: Any, hwnd: int) -> int:
    """Legge GWL_EXSTYLE in modo sicuro su Windows 32/64-bit."""
    if ctypes.sizeof(ctypes.c_void_p) == 8 and hasattr(user32, "GetWindowLongPtrW"):
        fn = user32.GetWindowLongPtrW
    else:
        fn = user32.GetWindowLongW
    try:
        fn.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
        fn.restype = ctypes.c_ssize_t
    except Exception:
        pass
    try:
        return int(fn(hwnd, GWL_EXSTYLE))
    except Exception:
        return 0


def _set_window_exstyle(user32: Any, hwnd: int, exstyle: int) -> None:
    """Imposta GWL_EXSTYLE in modo sicuro su Windows 32/64-bit."""
    if ctypes.sizeof(ctypes.c_void_p) == 8 and hasattr(user32, "SetWindowLongPtrW"):
        fn = user32.SetWindowLongPtrW
    else:
        fn = user32.SetWindowLongW
    try:
        fn.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        fn.restype = ctypes.c_ssize_t
    except Exception:
        pass
    try:
        fn(hwnd, GWL_EXSTYLE, exstyle)
    except Exception:
        pass


def _is_rect_offscreen(rect: Tuple[int, int, int, int], user32: Optional[Any] = None) -> bool:
    """Rileva coordinate fuori schermo (-32000,-32000), dimensioni degeneri o assenza di monitor."""
    l, t, r, b = rect
    if l <= -10000 or t <= -10000 or r <= -10000 or b <= -10000:
        return True
    if (r - l) < 300 or (b - t) < 200:
        return True
    u32 = user32 if user32 is not None else (ctypes.windll.user32 if sys.platform == "win32" else None)
    if u32 is not None:
        try:
            u32.MonitorFromRect.argtypes = [ctypes.POINTER(ctypes.wintypes.RECT), ctypes.wintypes.DWORD]
            u32.MonitorFromRect.restype = ctypes.wintypes.HANDLE
            rc = ctypes.wintypes.RECT(int(l), int(t), int(r), int(b))
            if not u32.MonitorFromRect(ctypes.byref(rc), MONITOR_DEFAULTTONULL):
                return True
        except Exception:
            pass
    return False


def _get_primary_work_area() -> Tuple[int, int, int, int]:
    """Restituisce (left, top, right, bottom) dell'area utile del monitor primario."""
    wa = (0, 0, 1920, 1040)
    if sys.platform == "win32":
        try:
            rect = ctypes.wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                if rect.right > rect.left and rect.bottom > rect.top:
                    wa = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        except Exception:
            pass
    return wa


def sanitize_profile_window_placement(
    profile_dir: str, target_rect: Optional[Tuple[int, int, int, int]] = None
) -> bool:
    """
    Corregge browser.window_placement in <profile_dir>/Default/Preferences se avvelenato
    con coordinate off-screen (es. -32000,-32000) o dimensioni degeneri.
    """
    prefs_path = os.path.join(profile_dir, "Default", "Preferences")
    if not os.path.isfile(prefs_path):
        return False
    try:
        with open(prefs_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return False

    if not isinstance(data, dict):
        return False
    browser_cfg = data.get("browser")
    if not isinstance(browser_cfg, dict):
        return False
    wp = browser_cfg.get("window_placement")
    if not isinstance(wp, dict):
        return False

    try:
        l = int(wp.get("left", 0))
        t = int(wp.get("top", 0))
        r = int(wp.get("right", 0))
        b = int(wp.get("bottom", 0))
    except (TypeError, ValueError):
        l, t, r, b = -32000, -32000, -30080, -30968

    if l > -10000 and t > -10000 and (r - l) >= 300 and (b - t) >= 200:
        return False

    if target_rect is not None:
        nl, nt, nr, nb = (int(target_rect[0]), int(target_rect[1]), int(target_rect[2]), int(target_rect[3]))
    else:
        nl, nt, nr, nb, _, _ = get_adaptive_window_rect()
    wl, wt, wr, wb = _get_primary_work_area()

    wp["left"] = nl
    wp["top"] = nt
    wp["right"] = nr
    wp["bottom"] = nb
    wp["work_area_left"] = wl
    wp["work_area_top"] = wt
    wp["work_area_right"] = wr
    wp["work_area_bottom"] = wb

    tmp_path = f"{prefs_path}.{os.getpid()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp_path, prefs_path)
        return True
    except OSError:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False


def ensure_profile_defaults(profile_dir: str) -> Dict[str, Any]:
    """
    Garantisce le impostazioni di default del profilo dedicato ChromeBackOffice in
    <profile_dir>/Default/Preferences (chiamare SOLO quando Chrome non e' in esecuzione):
      - session.restore_on_startup = 1 ("Continua dal punto in cui avevi interrotto")
      - profile.default_content_setting_values.notifications = 2 (blocca notifiche web/toast)
      - forza a 2 eventuali eccezioni notifiche gia' concesse (es. WhatsApp/Telegram)
    """
    default_dir = os.path.join(os.path.abspath(profile_dir), "Default")
    prefs_path = os.path.join(default_dir, "Preferences")
    os.makedirs(default_dir, exist_ok=True)

    existed = os.path.isfile(prefs_path)
    data: Dict[str, Any] = {}
    if existed:
        try:
            with open(prefs_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
            else:
                return {"ok": False, "changed": False, "error": "Preferences non e' un oggetto JSON"}
        except Exception as exc:
            return {"ok": False, "changed": False, "error": str(exc)}

    changed = not existed

    session_cfg = data.get("session")
    if not isinstance(session_cfg, dict):
        session_cfg = {}
        data["session"] = session_cfg
        changed = True
    if session_cfg.get("restore_on_startup") != 1:
        session_cfg["restore_on_startup"] = 1
        changed = True

    profile_cfg = data.get("profile")
    if not isinstance(profile_cfg, dict):
        profile_cfg = {}
        data["profile"] = profile_cfg
        changed = True

    dcsv = profile_cfg.get("default_content_setting_values")
    if not isinstance(dcsv, dict):
        dcsv = {}
        profile_cfg["default_content_setting_values"] = dcsv
        changed = True
    if dcsv.get("notifications") != 2:
        dcsv["notifications"] = 2
        changed = True

    cs = profile_cfg.get("content_settings")
    if not isinstance(cs, dict):
        cs = {}
        profile_cfg["content_settings"] = cs
        changed = True
    exc_map = cs.get("exceptions")
    if not isinstance(exc_map, dict):
        exc_map = {}
        cs["exceptions"] = exc_map
        changed = True
    notif_exc = exc_map.get("notifications")
    if not isinstance(notif_exc, dict):
        notif_exc = {}
        exc_map["notifications"] = notif_exc
        changed = True

    blocked_exceptions = 0
    for _origin, entry in notif_exc.items():
        if isinstance(entry, dict) and entry.get("setting") != 2:
            entry["setting"] = 2
            blocked_exceptions += 1
            changed = True

    if not changed:
        return {
            "ok": True,
            "changed": False,
            "prefs_path": prefs_path,
            "blocked_exceptions": 0,
        }

    tmp_path = f"{prefs_path}.{os.getpid()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp_path, prefs_path)
        return {
            "ok": True,
            "changed": True,
            "prefs_path": prefs_path,
            "blocked_exceptions": blocked_exceptions,
        }
    except OSError as exc:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return {"ok": False, "changed": False, "prefs_path": prefs_path, "error": str(exc)}


def _apply_win32_show(hwnds: List[int], exclude_pids: Optional[Any] = None) -> int:
    if sys.platform != "win32" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    _configure_user32_signatures(user32)
    swp_flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
    swp_style_flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    smart: Optional[Dict[str, Any]] = None
    count = 0
    for hwnd in hwnds:
        stop_flash(hwnd)
        ex = _get_window_exstyle(user32, hwnd)
        if (ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)) or not (ex & WS_EX_APPWINDOW):
            # Nasconde brevemente così la Shell Windows rimuove/aggiorna correttamente il pulsante taskbar
            user32.ShowWindow(hwnd, SW_HIDE)
            new_ex = (ex & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)) | WS_EX_APPWINDOW
            _set_window_exstyle(user32, hwnd, new_ex)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_style_flags)

        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        got_wp = bool(user32.GetWindowPlacement(hwnd, ctypes.byref(wp)))
        rect = ctypes.wintypes.RECT()
        got_rect = bool(user32.GetWindowRect(hwnd, ctypes.byref(rect)))

        wp_offscreen = got_wp and _is_rect_offscreen(
            (
                int(wp.rcNormalPosition.left),
                int(wp.rcNormalPosition.top),
                int(wp.rcNormalPosition.right),
                int(wp.rcNormalPosition.bottom),
            ),
            user32=user32,
        )
        rect_offscreen = got_rect and _is_rect_offscreen(
            (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
            user32=user32,
        )

        if wp_offscreen or rect_offscreen:
            if smart is None:
                smart = compute_smart_target_rect(exclude_pids=exclude_pids)
            sl, st, sr, sb = smart["rect"]
            wa = smart.get("work_area")
            ma = smart.get("monitor_area")
            wx, wy, wr, wb = sl, st, sr, sb
            if wa and ma:
                dx = wa[0] - ma[0]
                dy = wa[1] - ma[1]
                wx -= dx
                wr -= dx
                wy -= dy
                wb -= dy
            wp.rcNormalPosition = ctypes.wintypes.RECT(wx, wy, wr, wb)
            wp.showCmd = SW_SHOWNORMAL
            user32.SetWindowPlacement(hwnd, ctypes.byref(wp))
            user32.ShowWindow(hwnd, SW_SHOW)
            user32.SetWindowPos(hwnd, 0, sl, st, sr - sl, sb - st, SWP_SHOWWINDOW)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)

        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, swp_flags)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, swp_flags)
        user32.SetForegroundWindow(hwnd)
        stop_flash(hwnd)
        count += 1
    return count


def _apply_win32_hide(
    hwnds: List[int],
    only_if_offscreen: bool = False,
    only_if_not_foreground: bool = False,
) -> int:
    if sys.platform != "win32" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    _configure_user32_signatures(user32)
    fg_hwnd = int(user32.GetForegroundWindow() or 0) if only_if_not_foreground else 0
    swp_style_flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    count = 0
    for hwnd in hwnds:
        if only_if_not_foreground and fg_hwnd and int(hwnd) == fg_hwnd:
            continue
        ex = _get_window_exstyle(user32, hwnd)
        if only_if_offscreen:
            rect = ctypes.wintypes.RECT()
            got_rect = bool(user32.GetWindowRect(hwnd, ctypes.byref(rect)))
            rect_tuple = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)) if got_rect else (0, 0, 0, 0)
            if user32.IsWindowVisible(hwnd) and not _is_rect_offscreen(rect_tuple, user32=user32) and not (ex & WS_EX_TOOLWINDOW):
                continue

        stop_flash(hwnd)
        user32.ShowWindow(hwnd, SW_HIDE)
        new_ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        if new_ex != ex:
            _set_window_exstyle(user32, hwnd, new_ex)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_style_flags)
        user32.ShowWindow(hwnd, SW_HIDE)
        stop_flash(hwnd)
        count += 1
    return count


def _apply_win32_minimize_quiet(
    hwnds: List[int],
    target_rect: Optional[Tuple[int, int, int, int]] = None,
    work_area: Optional[Tuple[int, int, int, int]] = None,
    monitor_area: Optional[Tuple[int, int, int, int]] = None,
    flash: bool = False,
) -> int:
    if sys.platform != "win32" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    _configure_user32_signatures(user32)
    swp_style_flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    if target_rect is None:
        smart = compute_smart_target_rect()
        target_rect = smart["rect"]
        work_area = smart["work_area"]
        monitor_area = smart.get("monitor_area")

    x, y, r, b = target_rect
    # SetWindowPlacement usa coordinate workspace: compensa offset taskbar se in alto/sinistra
    if work_area and monitor_area:
        dx = work_area[0] - monitor_area[0]
        dy = work_area[1] - monitor_area[1]
        if dx != 0 or dy != 0:
            x -= dx
            r -= dx
            y -= dy
            b -= dy

    count = 0
    for hwnd in hwnds:
        ex = _get_window_exstyle(user32, hwnd)
        if (ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)) or not (ex & WS_EX_APPWINDOW):
            # Ripristina il pulsante sulla barra applicazioni senza attivare né rubare il focus
            user32.ShowWindow(hwnd, SW_HIDE)
            new_ex = (ex & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)) | WS_EX_APPWINDOW
            _set_window_exstyle(user32, hwnd, new_ex)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp_style_flags)

        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if not user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            wp = WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        wp.rcNormalPosition = ctypes.wintypes.RECT(x, y, r, b)
        wp.showCmd = SW_SHOWMINNOACTIVE
        user32.SetWindowPlacement(hwnd, ctypes.byref(wp))

        user32.ShowWindow(hwnd, SW_HIDE)
        time.sleep(0.04)
        user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
        if flash:
            flash_taskbar_attention(hwnd)
        else:
            stop_flash(hwnd)
        count += 1
    return count


def _count_user_visible_windows(hwnds: List[int]) -> int:
    """
    Conta gli HWND effettivamente visibili/attivi per l'utente (non nascosti con SW_HIDE,
    non marcati WS_EX_TOOLWINDOW e non posizionati off-screen se non minimizzati).
    """
    if sys.platform != "win32" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    _configure_user32_signatures(user32)
    visible_count = 0
    for hwnd in hwnds:
        try:
            if not user32.IsWindowVisible(hwnd):
                continue
            ex = _get_window_exstyle(user32, hwnd)
            if ex & WS_EX_TOOLWINDOW:
                continue
            if user32.IsIconic(hwnd):
                visible_count += 1
                continue
            rect = ctypes.wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                rect_tuple = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
                if not _is_rect_offscreen(rect_tuple, user32=user32):
                    visible_count += 1
            else:
                visible_count += 1
        except Exception:
            visible_count += 1
    return visible_count


def _post_wm_close(hwnds: List[int]) -> int:
    """Invia WM_CLOSE gentile a ciascun HWND ChromeBackOffice."""
    if sys.platform != "win32" or not hwnds:
        return 0
    user32 = ctypes.windll.user32
    count = 0
    for hwnd in hwnds:
        try:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            count += 1
        except Exception:
            pass
    return count


def _run_interactive_win32_op_detail(
    action: str, port: int, profile_dir: str, timeout: float = 4.0
) -> Optional[Dict[str, Any]]:
    """
    Esegue _win32-op nel desktop interattivo utente via COM Schedule.Service
    (TASK_LOGON_INTERACTIVE_TOKEN = 3) usando pythonw.exe (zero console).
    Restituisce il dizionario JSON risultato oppure None in caso di errore/timeout.
    """
    if sys.platform != "win32":
        return None

    py_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(py_dir, "pythonw.exe")
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    script_path = os.path.abspath(__file__)

    fd, out_file = tempfile.mkstemp(prefix="chrome_bo_win32_", suffix=".json")
    os.close(fd)
    try:
        os.remove(out_file)
    except OSError:
        pass

    args_list = [
        script_path,
        "_win32-op",
        "--action",
        action,
        "--port",
        str(port),
        "--profile-dir",
        profile_dir,
        "--out",
        out_file,
    ]
    args_line = subprocess.list2cmdline(args_list)
    exe_escaped = exe.replace("'", "''")
    args_escaped = args_line.replace("'", "''")
    task_name = "ChromeBackOfficeWin32Op"
    ps_sched = (
        "$svc = New-Object -ComObject Schedule.Service; "
        "$svc.Connect(); "
        "$folder = $svc.GetFolder('\\'); "
        "$td = $svc.NewTask(0); "
        "$td.Settings.Enabled = $true; "
        "$td.Settings.AllowDemandStart = $true; "
        "$td.Settings.DisallowStartIfOnBatteries = $false; "
        "$td.Settings.StopIfGoingOnBatteries = $false; "
        "$td.Principal.LogonType = 3; "
        "$act = $td.Actions.Create(0); "
        f"$act.Path = '{exe_escaped}'; "
        f"$act.Arguments = '{args_escaped}'; "
        f"$folder.RegisterTaskDefinition('{task_name}', $td, 6, $null, $null, 3) | Out-Null; "
        f"$folder.GetTask('{task_name}').Run($null) | Out-Null"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_sched],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            creationflags=NO_WINDOW_FLAGS,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if os.path.isfile(out_file):
                try:
                    with open(out_file, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    if isinstance(data, dict):
                        return data
                except Exception:
                    pass
            time.sleep(0.1)
    except Exception:
        return None
    finally:
        try:
            if os.path.isfile(out_file):
                os.remove(out_file)
        except OSError:
            pass
    return None


def _run_interactive_win32_op(
    action: str, port: int, profile_dir: str, timeout: float = 4.0
) -> int:
    data = _run_interactive_win32_op_detail(action, port, profile_dir, timeout=timeout)
    if not isinstance(data, dict):
        return 0
    try:
        return int(data.get("count", 0))
    except (TypeError, ValueError):
        return 0


def is_chrome_window_visible_to_user(port: int, profile_dir: str) -> Optional[bool]:
    """
    Restituisce:
      - True se almeno una finestra ChromeBackOffice e' visibile all'utente;
      - False se nessun processo e' attivo, se e' headless, oppure tutte le finestre sono nascoste (hidden);
      - None se non e' stato possibile determinare con certezza (fail-safe: non chiudere).
    """
    if sys.platform != "win32":
        return False
    if is_cdp_headless(port, profile_dir=profile_dir):
        return False
    pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
    if not pids:
        return False
    hwnds = find_windows_for_pids(pids)
    if hwnds:
        return _count_user_visible_windows(hwnds) > 0
    detail = _run_interactive_win32_op_detail("check_visible", port, profile_dir, timeout=4.0)
    if isinstance(detail, dict) and detail.get("ok") is True:
        return int(detail.get("count", 0)) > 0
    return None


def _idle_task_name(port: int) -> str:
    return f"ChromeBackOfficeIdleStop_{int(port)}"


def _idle_timer_path(profile_dir: str) -> str:
    return os.path.join(os.path.abspath(profile_dir), IDLE_TIMER_FILENAME)


def read_idle_timer(profile_dir: str) -> Optional[Dict[str, Any]]:
    path = _idle_timer_path(profile_dir)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("token"):
            return data
    except Exception:
        return None
    return None


def get_idle_timer_status(profile_dir: str) -> Dict[str, Any]:
    state = read_idle_timer(profile_dir)
    if not state:
        return {"armed": False}
    now = time.time()
    try:
        deadline = float(state.get("deadline_epoch", 0))
    except (TypeError, ValueError):
        return {"armed": False}
    remaining = max(0, int(round(deadline - now)))
    deadline_local = datetime.datetime.fromtimestamp(deadline).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "armed": True,
        "minutes": state.get("minutes"),
        "remaining_sec": remaining,
        "deadline_epoch": deadline,
        "deadline_local": deadline_local,
        "armed_by": state.get("armed_by"),
        "scheduler": state.get("scheduler"),
    }


def _delete_scheduled_idle_task(port: int) -> bool:
    if sys.platform != "win32":
        return False
    task_name = _idle_task_name(port)
    ps_del = (
        "$svc = New-Object -ComObject Schedule.Service; "
        "$svc.Connect(); "
        "$folder = $svc.GetFolder('\\'); "
        f"try {{ $folder.DeleteTask('{task_name}', 0); Write-Output 'DEL_OK' }} "
        "catch { Write-Output 'DEL_NONE' }"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_del],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=8,
            creationflags=NO_WINDOW_FLAGS,
        )
        return res.returncode == 0 and "DEL_OK" in (res.stdout or "")
    except Exception:
        return False


def cancel_idle_timer(
    profile_dir: str = DEFAULT_PROFILE_DIR,
    port: int = DEFAULT_PORT,
    remove_task: bool = False,
) -> Dict[str, Any]:
    """Disarma istantaneamente (< 1ms) il timer rimuovendo idle_timer.json (e opzionalmente il task)."""
    prof_abs = os.path.abspath(profile_dir)
    path = _idle_timer_path(prof_abs)
    existed = False
    try:
        if os.path.isfile(path):
            os.remove(path)
            existed = True
    except OSError:
        pass
    task_deleted = False
    if remove_task:
        task_deleted = _delete_scheduled_idle_task(port)
    return {
        "ok": True,
        "cancelled": existed,
        "task_deleted": task_deleted,
        "port": int(port),
        "profile_dir": prof_abs,
    }


def _schedule_idle_stop_windows(
    port: int, profile_dir: str, token: str, deadline_epoch: float
) -> bool:
    if sys.platform != "win32":
        return False
    py_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(py_dir, "pythonw.exe")
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    script_path = os.path.abspath(__file__)
    args_list = [
        script_path,
        "_idle-stop-run",
        "--port",
        str(int(port)),
        "--profile-dir",
        os.path.abspath(profile_dir),
        "--token",
        token,
    ]
    args_line = subprocess.list2cmdline(args_list)
    exe_escaped = exe.replace("'", "''")
    args_escaped = args_line.replace("'", "''")
    task_name = _idle_task_name(port)
    trigger_dt = datetime.datetime.fromtimestamp(math.ceil(deadline_epoch) + 1)
    start_boundary = trigger_dt.strftime("%Y-%m-%dT%H:%M:%S")
    ps_sched = (
        "$svc = New-Object -ComObject Schedule.Service; "
        "$svc.Connect(); "
        "$folder = $svc.GetFolder('\\'); "
        "$td = $svc.NewTask(0); "
        "$td.Settings.Enabled = $true; "
        "$td.Settings.AllowDemandStart = $true; "
        "$td.Settings.DisallowStartIfOnBatteries = $false; "
        "$td.Settings.StopIfGoingOnBatteries = $false; "
        "$td.Settings.WakeToRun = $false; "
        "$td.Settings.StartWhenAvailable = $true; "
        "$td.Principal.LogonType = 3; "
        "$trig = $td.Triggers.Create(1); "
        f"$trig.StartBoundary = '{start_boundary}'; "
        "$trig.Enabled = $true; "
        "$act = $td.Actions.Create(0); "
        f"$act.Path = '{exe_escaped}'; "
        f"$act.Arguments = '{args_escaped}'; "
        f"$folder.RegisterTaskDefinition('{task_name}', $td, 6, $null, $null, 3) | Out-Null; "
        "Write-Output 'IDLE_SCHED_OK'"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_sched],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            creationflags=NO_WINDOW_FLAGS,
        )
        return res.returncode == 0 and "IDLE_SCHED_OK" in (res.stdout or "")
    except Exception:
        return False


def _spawn_idle_stop_fallback(
    port: int, profile_dir: str, token: str, deadline_epoch: float
) -> bool:
    py_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(py_dir, "pythonw.exe") if sys.platform == "win32" else sys.executable
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    cmd = [
        exe,
        os.path.abspath(__file__),
        "_idle-stop-run",
        "--port",
        str(int(port)),
        "--profile-dir",
        os.path.abspath(profile_dir),
        "--token",
        token,
        "--sleep-until",
        f"{deadline_epoch:.3f}",
    ]
    try:
        if sys.platform == "win32":
            flags_primary = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB | NO_WINDOW_FLAGS
            try:
                subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags_primary,
                    close_fds=True,
                )
                return True
            except OSError:
                flags_fb = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | NO_WINDOW_FLAGS
                subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags_fb,
                    close_fds=True,
                )
                return True
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


def arm_idle_timer(
    port: int = DEFAULT_PORT,
    profile_dir: str = DEFAULT_PROFILE_DIR,
    minutes: float = DEFAULT_IDLE_MINUTES,
    armed_by: str = "manual",
) -> Dict[str, Any]:
    """
    Arma o rinnova il timer esterno di chiusura automatica di ChromeBackOffice.
    Non arma se Chrome e' spento o se la finestra e' visibile all'utente (HITL).
    """
    prof_abs = os.path.abspath(profile_dir)
    if float(minutes) <= 0:
        cancel_idle_timer(prof_abs, port=port, remove_task=True)
        return {"ok": True, "armed": False, "reason": "disabled_non_positive", "port": int(port)}

    if cdp_get_json(port, "/json/version", timeout=1.5) is None:
        cancel_idle_timer(prof_abs, port=port, remove_task=False)
        return {"ok": True, "armed": False, "reason": "chrome_not_running", "port": int(port)}

    vis = is_chrome_window_visible_to_user(port, prof_abs)
    if vis is True:
        cancel_idle_timer(prof_abs, port=port, remove_task=False)
        return {"ok": True, "armed": False, "reason": "window_visible", "port": int(port)}

    os.makedirs(prof_abs, exist_ok=True)
    token = uuid.uuid4().hex
    now = time.time()
    deadline = now + float(minutes) * 60.0
    deadline_local = datetime.datetime.fromtimestamp(deadline).strftime("%Y-%m-%d %H:%M:%S")

    scheduler = "task_scheduler"
    scheduled = _schedule_idle_stop_windows(port, prof_abs, token, deadline)
    if not scheduled:
        scheduler = "detached_watchdog"
        scheduled = _spawn_idle_stop_fallback(port, prof_abs, token, deadline)

    if not scheduled:
        return {
            "ok": False,
            "armed": False,
            "error": "Impossibile schedulare il timer di inattivita'.",
            "port": int(port),
        }

    state = {
        "token": token,
        "port": int(port),
        "profile_dir": prof_abs,
        "armed_at": now,
        "deadline_epoch": deadline,
        "minutes": float(minutes),
        "armed_by": str(armed_by or "manual"),
        "scheduler": scheduler,
    }
    timer_path = _idle_timer_path(prof_abs)
    tmp_path = f"{timer_path}.{os.getpid()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, timer_path)
    except OSError as exc:
        try:
            if os.path.isfile(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return {"ok": False, "armed": False, "error": str(exc), "port": int(port)}

    return {
        "ok": True,
        "armed": True,
        "scheduler": scheduler,
        "token": token,
        "port": int(port),
        "minutes": float(minutes),
        "deadline_epoch": deadline,
        "deadline_local": deadline_local,
        "armed_by": state["armed_by"],
    }


def launch_chrome_detached(
    chrome_exe: str,
    args: List[str],
    mode: str,
    port: int = DEFAULT_PORT,
    profile_dir: Optional[str] = None,
    url: Optional[str] = None,
    mute_audio: Optional[bool] = None,
) -> Optional[int]:
    """
    Avvia Chrome in modo completamente staccato dalla shell/Job Object corrente.
    Restituisce il PID se noto, altrimenti None.
    """
    cmd = [chrome_exe] + args

    if sys.platform != "win32":
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return proc.pid

    # Tentativo 1 (Primario Windows): COM Schedule.Service (Task Scheduler one-shot interattivo).
    # Il processo nasce dal servizio Task Scheduler (100% fuori dal Job Object della shell)
    # con TASK_LOGON_INTERACTIVE_TOKEN (3), quindi nel desktop interattivo utente con HWND reale.
    # Per minimized/hidden avvia il wrapper unico `_launch-interactive` in pythonw.exe (zero console)
    # che lancia Chrome e intercetta l'HWND in < 30ms nello stesso processo interattivo.
    if mode in ("minimized", "hidden"):
        py_dir = os.path.dirname(sys.executable)
        pythonw = os.path.join(py_dir, "pythonw.exe")
        sched_exe = pythonw if os.path.isfile(pythonw) else sys.executable
        script_path = os.path.abspath(__file__)
        sched_args_list = [
            script_path,
            "_launch-interactive",
            "--chrome-exe",
            chrome_exe,
            "--port",
            str(port),
            "--profile-dir",
            profile_dir or DEFAULT_PROFILE_DIR,
            "--mode",
            mode,
        ]
        if mute_audio is not None:
            sched_args_list.append("--mute-audio" if mute_audio else "--no-mute-audio")
        if url:
            sched_args_list.extend(["--url", url])
        sched_args_line = subprocess.list2cmdline(sched_args_list)
    else:
        sched_exe = chrome_exe
        sched_args_line = subprocess.list2cmdline(args)

    exe_escaped = chrome_exe.replace("'", "''")
    sched_exe_escaped = sched_exe.replace("'", "''")
    sched_args_escaped = sched_args_line.replace("'", "''")
    task_name = "ChromeBackOfficeLauncher"
    ps_sched = (
        "$svc = New-Object -ComObject Schedule.Service; "
        "$svc.Connect(); "
        "$folder = $svc.GetFolder('\\'); "
        "$td = $svc.NewTask(0); "
        "$td.Settings.Enabled = $true; "
        "$td.Settings.AllowDemandStart = $true; "
        "$td.Settings.DisallowStartIfOnBatteries = $false; "
        "$td.Settings.StopIfGoingOnBatteries = $false; "
        "$td.Principal.LogonType = 3; "
        "$act = $td.Actions.Create(0); "
        f"$act.Path = '{sched_exe_escaped}'; "
        f"$act.Arguments = '{sched_args_escaped}'; "
        f"$folder.RegisterTaskDefinition('{task_name}', $td, 6, $null, $null, 3) | Out-Null; "
        f"$folder.GetTask('{task_name}').Run($null) | Out-Null; "
        "Write-Output 'SCHED_OK'"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_sched],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            creationflags=NO_WINDOW_FLAGS,
        )
        if res.returncode == 0 and "SCHED_OK" in (res.stdout or ""):
            return None
    except Exception:
        pass

    startupinfo = subprocess.STARTUPINFO()
    if mode in ("minimized", "hidden", "headless"):
        startupinfo.dwFlags |= STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_HIDE
    elif mode == "visible":
        startupinfo.dwFlags |= STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_SHOWNORMAL

    # Tentativo 2 (Fallback): Popen con CREATE_BREAKAWAY_FROM_JOB
    flags_primary = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
            creationflags=flags_primary,
            close_fds=True,
        )
        return proc.pid
    except OSError:
        pass

    # Tentativo 3 (Fallback): PowerShell Start-Process nel desktop interattivo
    window_style = "Minimized" if mode == "minimized" else ("Hidden" if mode in ("hidden", "headless") else "Normal")
    ps_args = ", ".join("'" + a.replace("'", "''") + "'" for a in args)
    ps_cmd = (
        f"$p = Start-Process -FilePath '{exe_escaped}' "
        f"-ArgumentList @({ps_args}) "
        f"-WindowStyle {window_style} -PassThru; "
        f"if ($p) {{ $p.Id }}"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            creationflags=NO_WINDOW_FLAGS,
        )
        out = (res.stdout or "").strip()
        if out.isdigit():
            return int(out)
    except Exception:
        pass

    # Tentativo 4 (Fallback estremo): Popen senza CREATE_BREAKAWAY_FROM_JOB
    flags_fallback = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        startupinfo=startupinfo,
        creationflags=flags_fallback,
        close_fds=True,
    )
    return proc.pid


def cmd_start(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    idle_stop_min: Optional[float] = getattr(args, "idle_stop", None)
    armed_by: str = str(getattr(args, "armed_by", None) or "start")
    dock_enabled: bool = bool(getattr(args, "dock", True))
    mute_arg: Optional[bool] = getattr(args, "mute_audio", None)
    if args.minimized:
        mode = "minimized"
    elif args.visible:
        mode = "visible"
    elif args.headless:
        mode = "headless"
    else:
        mode = "hidden"
    target_muted = resolve_mute_audio(mode, mute_arg)

    # Ogni start disarma eventuali timer di inattivita' precedenti
    cancel_idle_timer(profile_dir, port=port, remove_task=False)

    swapped_from_headless = False
    swapped_for_audio = False

    # Verifica se già attivo
    existing = cdp_get_json(port, "/json/version", timeout=1.5)
    if existing:
        running_headless = is_cdp_headless(port, profile_dir=profile_dir, version_info=existing)
        running_muted = is_cdp_muted(port, profile_dir=profile_dir)
        if running_headless and mode in ("hidden", "visible", "minimized"):
            # Upgrade sicuro da --headless a finestra reale PRIMA che inizino lavori HITL
            _stop_chrome_instance(port, profile_dir)
            swapped_from_headless = True
            existing = None
        elif mute_arg is False and running_muted is not False:
            # Swap pulito quando viene richiesto esplicitamente audio attivo su istanza muta
            _stop_chrome_instance(port, profile_dir)
            swapped_for_audio = True
            existing = None

    if existing:
        running_headless = is_cdp_headless(port, profile_dir=profile_dir, version_info=existing)
        running_muted = is_cdp_muted(port, profile_dir=profile_dir)
        url_opened = False
        if args.url and mode not in ("hidden", "headless"):
            url_opened, _ = cdp_open_url(port, args.url)
        pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
        if sys.platform == "win32" and mode == "hidden" and not running_headless and pids:
            hwnds = find_windows_for_pids(pids, require_title=False)
            if hwnds:
                _apply_win32_hide(hwnds, only_if_offscreen=True)
            else:
                _run_interactive_win32_op("hide_if_offscreen", port, profile_dir)
        timer_res = None
        if mode in ("hidden", "headless") and idle_stop_min is not None and float(idle_stop_min) > 0:
            timer_res = arm_idle_timer(port=port, profile_dir=profile_dir, minutes=float(idle_stop_min), armed_by=armed_by)
        dock_triggered = _trigger_dock_best_effort() if (mode == "visible" and dock_enabled) else False
        payload: Dict[str, Any] = {
            "ok": True,
            "already_running": True,
            "port": port,
            "profile_dir": profile_dir,
            "mode": "headless" if running_headless else mode,
            "headless": running_headless,
            "muted": running_muted,
            "browser": existing.get("Browser"),
            "ws_url": existing.get("webSocketDebuggerUrl"),
            "pid": pids[0] if pids else None,
            "url_opened": url_opened if args.url else None,
            "dock_triggered": dock_triggered,
        }
        if not running_headless and mode == "headless":
            payload["reused_gui_instance"] = True
        if timer_res is not None:
            payload["idle_timer"] = timer_res
        print_json(payload)
        return 0

    chrome_exe = find_chrome_executable()
    if not chrome_exe:
        print_json(
            {
                "ok": False,
                "error": "Eseguibile Google Chrome (chrome.exe) non trovato nel sistema.",
                "port": port,
                "profile_dir": profile_dir,
            }
        )
        return 1

    os.makedirs(profile_dir, exist_ok=True)
    ensure_profile_defaults(profile_dir)
    sanitize_profile_window_placement(profile_dir)
    chrome_args = build_chrome_flags(
        port,
        profile_dir,
        mode,
        args.url,
        chrome_exe=chrome_exe,
        mute_audio=target_muted,
    )

    pid = launch_chrome_detached(
        chrome_exe,
        chrome_args,
        mode,
        port=port,
        profile_dir=profile_dir,
        url=args.url,
        mute_audio=target_muted,
    )

    # Polling fino a 10 secondi (ogni 0.25s) su /json/version
    deadline = time.monotonic() + 10.0
    version_info: Optional[Dict[str, Any]] = None
    while time.monotonic() < deadline:
        version_info = cdp_get_json(port, "/json/version", timeout=1.0)
        if version_info:
            break
        time.sleep(0.25)

    if not version_info:
        print_json(
            {
                "ok": False,
                "already_running": False,
                "error": f"Timeout (10s) in attesa di CDP su http://127.0.0.1:{port}/json/version",
                "port": port,
                "profile_dir": profile_dir,
                "mode": mode,
                "pid": pid,
            }
        )
        return 1

    pids_after = get_chrome_pids_for_port(port, profile_dir=profile_dir)
    if pid is None:
        pid = pids_after[0] if pids_after else None

    _write_runtime_mode(profile_dir, port, mode, pid, muted=target_muted)

    if sys.platform == "win32" and mode == "hidden":
        if not _is_recent_hidden_ok(profile_dir, port, max_age_sec=8.0):
            hide_deadline = time.monotonic() + 1.5
            pids_for_hide = list(pids_after) if pids_after else ([pid] if pid else [])
            hwnds_for_hide = find_windows_for_pids(pids_for_hide, require_title=False) if pids_for_hide else []
            while not hwnds_for_hide and time.monotonic() < hide_deadline:
                if _is_recent_hidden_ok(profile_dir, port, max_age_sec=8.0):
                    break
                time.sleep(0.1)
                pids_for_hide = get_chrome_pids_for_port(port, profile_dir=profile_dir) or pids_for_hide
                if pids_for_hide:
                    hwnds_for_hide = find_windows_for_pids(pids_for_hide, require_title=False)
                    if hwnds_for_hide:
                        break
            if hwnds_for_hide:
                _apply_win32_hide(hwnds_for_hide)
            elif pids_for_hide and not _is_recent_hidden_ok(profile_dir, port, max_age_sec=8.0):
                _run_interactive_win32_op("hide", port, profile_dir)

    timer_res = None
    if mode in ("hidden", "headless") and idle_stop_min is not None and float(idle_stop_min) > 0:
        timer_res = arm_idle_timer(port=port, profile_dir=profile_dir, minutes=float(idle_stop_min), armed_by=armed_by)

    dock_triggered = _trigger_dock_best_effort() if (mode == "visible" and dock_enabled) else False
    out_payload: Dict[str, Any] = {
        "ok": True,
        "already_running": False,
        "port": port,
        "profile_dir": profile_dir,
        "mode": mode,
        "headless": mode == "headless",
        "muted": target_muted,
        "browser": version_info.get("Browser"),
        "ws_url": version_info.get("webSocketDebuggerUrl"),
        "pid": pid,
        "dock_triggered": dock_triggered,
    }
    if swapped_from_headless:
        out_payload["swapped_from_headless"] = True
    if swapped_for_audio:
        out_payload["swapped_for_audio"] = True
    if timer_res is not None:
        out_payload["idle_timer"] = timer_res
    print_json(out_payload)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(getattr(args, "profile_dir", DEFAULT_PROFILE_DIR))
    idle_status = get_idle_timer_status(profile_dir)
    version_info = cdp_get_json(port, "/json/version", timeout=2.0)
    if not version_info:
        print_json(
            {
                "running": False,
                "port": port,
                "browser": None,
                "ws_url": None,
                "tabs_count": 0,
                "tabs": [],
                "idle_timer": idle_status,
            }
        )
        return 0

    raw_tabs = cdp_get_json(port, "/json/list", timeout=2.0) or []
    tabs: List[Dict[str, Any]] = []
    if isinstance(raw_tabs, list):
        for item in raw_tabs:
            if isinstance(item, dict):
                tabs.append(
                    {
                        "id": item.get("id"),
                        "title": item.get("title"),
                        "url": item.get("url"),
                        "type": item.get("type"),
                    }
                )

    print_json(
        {
            "running": True,
            "port": port,
            "headless": is_cdp_headless(port, profile_dir=profile_dir, version_info=version_info),
            "muted": is_cdp_muted(port, profile_dir=profile_dir),
            "browser": version_info.get("Browser"),
            "ws_url": version_info.get("webSocketDebuggerUrl"),
            "tabs_count": len(tabs),
            "tabs": tabs,
            "idle_timer": idle_status,
        }
    )
    return 0


def _open_new_window_for_existing_instance(
    port: int,
    profile_dir: str,
    url: Optional[str] = None,
    wait_sec: float = 3.0,
) -> Tuple[bool, int]:
    """
    Quando ChromeBackOffice è attivo solo in background/tray (es. Chrome_StatusTrayWindow)
    con 0 finestre Chrome_WidgetWin_1, lancia `chrome.exe --user-data-dir=<profile_dir> --new-window`
    per far aprire all'istanza esistente una finestra visibile, poi la porta in primo piano.
    Restituisce (launched, windows_restored).
    """
    chrome_exe = find_chrome_executable()
    if not chrome_exe:
        return False, 0

    cmd: List[str] = [
        chrome_exe,
        f"--user-data-dir={profile_dir}",
        "--new-window",
    ]
    if url:
        cmd.append(url)

    try:
        creationflags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
    except OSError:
        return False, 0

    deadline = time.monotonic() + max(0.5, float(wait_sec))
    while time.monotonic() < deadline:
        time.sleep(0.25)
        pids_now = get_chrome_pids_for_port(port, profile_dir=profile_dir)
        if not pids_now:
            continue
        hwnds = find_windows_for_pids(pids_now)
        if hwnds:
            restored = _apply_win32_show(hwnds, exclude_pids=pids_now)
            return True, restored

    # Fallback desktop interattivo (se chiamato da WinSta0\exebox-*)
    restored_interactive = _run_interactive_win32_op("show", port, profile_dir)
    return True, restored_interactive


def cmd_show(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    target_id_arg: Optional[str] = getattr(args, "target_id", None)
    url_arg: Optional[str] = getattr(args, "url", None)
    foreground: bool = bool(getattr(args, "foreground", False)) and not bool(getattr(args, "no_focus", False))
    no_focus: bool = not foreground
    flash_enabled: bool = bool(getattr(args, "flash", True))
    dock_enabled: bool = bool(getattr(args, "dock", False)) and foreground
    mute_arg: Optional[bool] = getattr(args, "mute_audio", None)

    # Portare in primo piano o preparare in taskbar per uso umano/HITL disarma SEMPRE il timer di auto-chiusura
    cancel_idle_timer(profile_dir, port=port, remove_task=False)

    # Auto-start: default zero-focus (minimizzata in taskbar con lampeggio); visibile solo con --foreground esplicito
    ver_info = cdp_get_json(port, "/json/version", timeout=1.0)
    if not ver_info and not get_chrome_pids_for_port(port, profile_dir=profile_dir):
        start_args = argparse.Namespace(
            port=port,
            profile_dir=profile_dir,
            minimized=no_focus,
            hidden=False,
            visible=foreground,
            headless=False,
            url=url_arg,
            dock=dock_enabled,
            mute_audio=(False if (no_focus and mute_arg is None) else mute_arg),
            idle_stop=None,
            armed_by="show_taskbar" if no_focus else "show_foreground",
            timeout=getattr(args, "timeout", 15.0),
        )
        rc = cmd_start(start_args)
        if rc == 0 and no_focus and flash_enabled and sys.platform == "win32":
            pids_after = get_chrome_pids_for_port(port, profile_dir=profile_dir)
            hwnds_after = find_windows_for_pids(pids_after) if pids_after else []
            for h in hwnds_after:
                flash_taskbar_attention(h)
        return rc

    # Se ChromeBackOffice è attivo in modalità --headless=new (es. avviato da Telegram/WhatsApp),
    # esegui swap pulito a --minimized (default) o --visible (--foreground) conservando profilo/cookie/tab (restore_on_startup=1).
    # Se invece è attivo in GUI muta e l'utente richiede esplicitamente --no-mute-audio, esegui swap pulito con audio ON.
    need_headless_swap = bool(ver_info and is_cdp_headless(port, profile_dir=profile_dir, version_info=ver_info))
    need_audio_swap = bool(ver_info and mute_arg is False and is_cdp_muted(port, profile_dir=profile_dir) is not False)
    if need_headless_swap or need_audio_swap:
        start_args = argparse.Namespace(
            port=port,
            profile_dir=profile_dir,
            minimized=no_focus,
            hidden=False,
            visible=foreground,
            headless=False,
            url=url_arg,
            dock=dock_enabled,
            mute_audio=(False if (no_focus and mute_arg is None) else mute_arg),
            idle_stop=None,
            armed_by="show_taskbar" if no_focus else "show_foreground",
            timeout=getattr(args, "timeout", 15.0),
        )
        rc = cmd_start(start_args)
        if rc == 0 and no_focus and flash_enabled and sys.platform == "win32":
            pids_after = get_chrome_pids_for_port(port, profile_dir=profile_dir)
            hwnds_after = find_windows_for_pids(pids_after) if pids_after else []
            for h in hwnds_after:
                flash_taskbar_attention(h)
        return rc

    tab_activated = False
    activated_target_id: Optional[str] = None
    url_opened = False

    # Attiva o apre la tab target PRIMA di mostrare/preparare la finestra
    if target_id_arg:
        tab_activated = cdp_activate_target(port, target_id_arg)
        if tab_activated:
            activated_target_id = target_id_arg
    elif url_arg:
        matched = cdp_find_matching_tab(port, url_arg)
        if matched and matched.get("id"):
            tid = str(matched["id"])
            tab_activated = cdp_activate_target(port, tid)
            if tab_activated:
                activated_target_id = tid
        if not tab_activated:
            url_opened, created = cdp_open_url(port, url_arg)
            if url_opened and isinstance(created, dict) and created.get("id"):
                activated_target_id = str(created["id"])

    pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
    windows_restored = 0
    new_window_launched = False

    if sys.platform == "win32" and pids:
        hwnds = find_windows_for_pids(pids)
        if hwnds:
            if no_focus:
                smart = compute_smart_target_rect(exclude_pids=pids)
                windows_restored = _apply_win32_minimize_quiet(
                    hwnds,
                    target_rect=smart["rect"],
                    work_area=smart["work_area"],
                    monitor_area=smart.get("monitor_area"),
                    flash=flash_enabled,
                )
            else:
                windows_restored = _apply_win32_show(hwnds, exclude_pids=pids)
        else:
            if no_focus:
                op_name = "show_taskbar" if flash_enabled else "minimize_quiet"
            else:
                op_name = "show"
            windows_restored = _run_interactive_win32_op(op_name, port, profile_dir)

        if windows_restored == 0 and foreground:
            new_window_launched, windows_restored = _open_new_window_for_existing_instance(
                port=port,
                profile_dir=profile_dir,
                url=None if (url_opened or tab_activated) else url_arg,
            )

    ok = windows_restored > 0 or bool(pids) or url_opened or tab_activated
    dock_triggered = _trigger_dock_best_effort() if (ok and dock_enabled and foreground) else False
    print_json(
        {
            "ok": ok,
            "port": port,
            "foreground": foreground,
            "no_focus": no_focus,
            "flashed": bool(no_focus and flash_enabled and ok),
            "windows_restored": windows_restored,
            "new_window_launched": new_window_launched,
            "url_opened": url_opened if url_arg else False,
            "tab_activated": tab_activated,
            "activated_target_id": activated_target_id,
            "muted": is_cdp_muted(port, profile_dir=profile_dir),
            "dock_triggered": dock_triggered,
        }
    )
    return 0 if ok else 1


def cmd_hide(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    only_if_offscreen = bool(getattr(args, "if_offscreen", False))
    only_if_not_foreground = bool(getattr(args, "if_not_foreground", False))
    idle_stop_min: Optional[float] = getattr(args, "idle_stop", None)
    armed_by: str = str(getattr(args, "armed_by", None) or "hide")

    # Fast-path headless: nessuna finestra Win32 da nascondere, arma solo idle-stop
    if is_cdp_headless(port, profile_dir=profile_dir):
        timer_res = None
        if idle_stop_min is not None and float(idle_stop_min) > 0:
            timer_res = arm_idle_timer(
                port=port,
                profile_dir=profile_dir,
                minutes=float(idle_stop_min),
                armed_by=armed_by,
            )
        payload: Dict[str, Any] = {
            "ok": True,
            "port": port,
            "headless": True,
            "windows_hidden": 0,
            "only_if_offscreen": only_if_offscreen,
            "only_if_not_foreground": only_if_not_foreground,
        }
        if timer_res is not None:
            payload["idle_timer"] = timer_res
        print_json(payload)
        return 0

    pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
    windows_hidden = 0

    if sys.platform == "win32" and pids:
        hwnds = find_windows_for_pids(pids, require_title=False)
        if hwnds:
            windows_hidden = _apply_win32_hide(
                hwnds,
                only_if_offscreen=only_if_offscreen and not only_if_not_foreground,
                only_if_not_foreground=only_if_not_foreground,
            )
        else:
            if only_if_not_foreground:
                op_name = "hide_if_not_foreground"
            elif only_if_offscreen:
                op_name = "hide_if_offscreen"
            else:
                op_name = "hide"
            windows_hidden = _run_interactive_win32_op(op_name, port, profile_dir)

    timer_res = None
    if idle_stop_min is not None and float(idle_stop_min) > 0:
        timer_res = arm_idle_timer(
            port=port,
            profile_dir=profile_dir,
            minutes=float(idle_stop_min),
            armed_by=armed_by,
        )

    ok = windows_hidden > 0 or bool(pids)
    payload: Dict[str, Any] = {
        "ok": ok,
        "port": port,
        "windows_hidden": windows_hidden,
        "only_if_offscreen": only_if_offscreen,
        "only_if_not_foreground": only_if_not_foreground,
    }
    if timer_res is not None:
        payload["idle_timer"] = timer_res
    print_json(payload)
    return 0 if ok else 1


def cmd_launch_interactive(args: argparse.Namespace) -> int:
    """
    Wrapper eseguito in pythonw.exe tramite Schedule.Service (desktop interattivo WinSta0\\Default).
    Calcola il rettangolo target intelligente, avvia Chrome con --window-size adeguato e,
    per minimized/hidden, intercetta l'HWND Chrome_WidgetWin_1 ogni 30ms applicando
    immediatamente minimize_quiet (con rcNormalPosition = target_rect) o hide senza flash rosso.
    """
    chrome_exe: str = args.chrome_exe
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    mode: str = args.mode
    url: Optional[str] = args.url

    existing_pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
    smart = compute_smart_target_rect(exclude_pids=existing_pids)
    work_l, work_t, work_r, work_b = smart["work_area"]
    work_w = max(800, work_r - work_l)
    work_h = max(600, work_b - work_t)

    # Salva diagnostica smart rect nella cartella profilo
    try:
        os.makedirs(profile_dir, exist_ok=True)
        diag_path = os.path.join(profile_dir, "last_smart_rect.json")
        diag_payload = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "level": smart["level"],
            "matched_process": smart["matched_process"],
            "matched_title": smart["matched_title"],
            "rect": list(smart["rect"]),
            "work_area": list(smart["work_area"]),
            "monitor_area": list(smart.get("monitor_area", smart["work_area"])),
            "window_size": [work_w, work_h],
        }
        with open(diag_path, "w", encoding="utf-8") as fh:
            json.dump(diag_payload, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass

    ensure_profile_defaults(profile_dir)
    sanitize_profile_window_placement(profile_dir, target_rect=smart["rect"])
    chrome_args = build_chrome_flags(
        port,
        profile_dir,
        mode,
        url,
        window_size=(work_w, work_h),
        chrome_exe=chrome_exe,
        mute_audio=getattr(args, "mute_audio", None),
    )
    cmd = [chrome_exe] + chrome_args
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32" and mode in ("minimized", "hidden"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= STARTF_USESHOWWINDOW
        si.wShowWindow = SW_HIDE if mode == "hidden" else SW_SHOWMINNOACTIVE
        popen_kwargs["startupinfo"] = si
    proc = subprocess.Popen(cmd, **popen_kwargs)

    if sys.platform == "win32" and mode == "minimized":
        start_t = time.monotonic()
        deadline = start_t + 4.0
        hwnds: List[int] = []
        watch_pids = _get_chrome_pids_fast_win32({proc.pid}) | {proc.pid}
        last_pid_refresh = start_t
        while time.monotonic() < deadline:
            now = time.monotonic()
            if (now - last_pid_refresh) >= 0.15:
                watch_pids.update(_get_chrome_pids_fast_win32(watch_pids))
                last_pid_refresh = now
            hwnds = find_windows_for_pids(list(watch_pids), require_title=True)
            if hwnds:
                break
            time.sleep(0.025)

        if hwnds:
            _apply_win32_minimize_quiet(
                hwnds,
                target_rect=smart["rect"],
                work_area=smart["work_area"],
                monitor_area=smart.get("monitor_area"),
            )
    elif sys.platform == "win32" and mode == "hidden":
        user32 = ctypes.windll.user32
        _configure_user32_signatures(user32)
        watch_pids = _get_chrome_pids_fast_win32({proc.pid}) | {proc.pid}
        seen_hwnds: set = set()
        first_hide_t: Optional[float] = None

        WinEventProc = ctypes.WINFUNCTYPE(
            None,
            ctypes.wintypes.HANDLE,
            ctypes.wintypes.DWORD,
            ctypes.wintypes.HWND,
            ctypes.wintypes.LONG,
            ctypes.wintypes.LONG,
            ctypes.wintypes.DWORD,
            ctypes.wintypes.DWORD,
        )

        def _on_win_event(_hook, _event, hwnd, _id_obj, _id_child, _thread, _time):
            nonlocal first_hide_t
            if not hwnd:
                return
            try:
                pid_val = ctypes.wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
                if int(pid_val.value) not in watch_pids:
                    return
                cls_buf = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, cls_buf, 64)
                if cls_buf.value == "Chrome_WidgetWin_1":
                    _apply_win32_hide([int(hwnd)])
                    seen_hwnds.add(int(hwnd))
                    if first_hide_t is None:
                        first_hide_t = time.monotonic()
            except Exception:
                pass

        # Mantieni riferimento vivo al callback Win32 per tutta la durata dell'hook
        cb_ref = WinEventProc(_on_win_event)
        hook = None
        try:
            user32.SetWinEventHook.argtypes = [
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.HMODULE,
                WinEventProc,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
            ]
            user32.SetWinEventHook.restype = ctypes.wintypes.HANDLE
            user32.UnhookWinEvent.argtypes = [ctypes.wintypes.HANDLE]
            user32.UnhookWinEvent.restype = ctypes.wintypes.BOOL
            hook = user32.SetWinEventHook(
                EVENT_OBJECT_CREATE,
                EVENT_OBJECT_SHOW,
                0,
                cb_ref,
                0,
                0,
                WINEVENT_OUTOFCONTEXT,
            )
        except Exception:
            hook = None

        msg = ctypes.wintypes.MSG()
        start_t = time.monotonic()
        hard_deadline = start_t + 3.0
        last_pid_refresh = start_t
        try:
            while time.monotonic() < hard_deadline:
                now = time.monotonic()
                if first_hide_t is not None and (now - first_hide_t) >= 1.2:
                    break
                if (now - last_pid_refresh) >= 0.15:
                    watch_pids.update(_get_chrome_pids_fast_win32(watch_pids))
                    last_pid_refresh = now

                # Drena eventuali eventi Win32 dell'hook
                while user32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, PM_REMOVE):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                cur_hwnds = find_windows_for_pids(list(watch_pids), require_title=False)
                to_hide: List[int] = []
                for h in cur_hwnds:
                    ex = _get_window_exstyle(user32, h)
                    if h not in seen_hwnds or user32.IsWindowVisible(h) or not (ex & WS_EX_TOOLWINDOW):
                        seen_hwnds.add(h)
                        to_hide.append(h)
                if to_hide:
                    _apply_win32_hide(to_hide)
                    if first_hide_t is None:
                        first_hide_t = time.monotonic()
                time.sleep(0.015)
        finally:
            if hook:
                try:
                    user32.UnhookWinEvent(hook)
                except Exception:
                    pass

        if seen_hwnds:
            _write_hidden_ok(profile_dir, port, len(seen_hwnds))

    return 0


def cmd_win32_op(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    pids: List[int] = []
    hwnds: List[int] = []
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        pids = get_chrome_pids_for_port(port, profile_dir=profile_dir)
        hwnds = find_windows_for_pids(pids)
        if hwnds:
            break
        time.sleep(0.1)

    out_data: Dict[str, Any] = {"ok": True, "count": 0, "hwnds": hwnds}
    if args.action == "show":
        out_data["count"] = _apply_win32_show(hwnds, exclude_pids=pids)
    elif args.action == "hide":
        out_data["count"] = _apply_win32_hide(hwnds, only_if_offscreen=False)
    elif args.action == "hide_if_offscreen":
        out_data["count"] = _apply_win32_hide(hwnds, only_if_offscreen=True)
    elif args.action == "hide_if_not_foreground":
        out_data["count"] = _apply_win32_hide(hwnds, only_if_not_foreground=True)
    elif args.action == "show_taskbar":
        smart = compute_smart_target_rect(exclude_pids=pids)
        out_data["count"] = _apply_win32_minimize_quiet(
            hwnds,
            target_rect=smart["rect"],
            work_area=smart["work_area"],
            monitor_area=smart.get("monitor_area"),
            flash=True,
        )
    elif args.action == "close":
        out_data["count"] = _post_wm_close(hwnds)
    elif args.action == "check_visible":
        out_data["count"] = _count_user_visible_windows(hwnds)
        out_data["total_hwnds"] = len(hwnds)
    else:
        smart = compute_smart_target_rect(exclude_pids=pids)
        out_data["count"] = _apply_win32_minimize_quiet(
            hwnds,
            target_rect=smart["rect"],
            work_area=smart["work_area"],
            monitor_area=smart.get("monitor_area"),
        )

    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(out_data, fh)
        except OSError:
            pass
    return 0


def _stop_chrome_instance(port: int, profile_dir: str) -> Dict[str, Any]:
    """
    Chiude pulitamente SOLO l'istanza ChromeBackOffice su `port`/`profile_dir`.
    Invia prima WM_CLOSE (anche via desktop interattivo) per salvare la sessione tab
    (`restore_on_startup = 1`), poi taskkill gentile e solo come ultimo fallback /F.
    """
    prof_abs = os.path.abspath(profile_dir)
    was_headless = is_cdp_headless(port, profile_dir=prof_abs)
    cancel_idle_timer(prof_abs, port=port, remove_task=True)
    pids = get_chrome_pids_for_port(port, profile_dir=prof_abs)

    if not pids:
        still_up = cdp_get_json(port, "/json/version", timeout=1.0) is not None
        if not still_up:
            _clear_runtime_mode(prof_abs)
            sanitize_profile_window_placement(prof_abs)
            ensure_profile_defaults(prof_abs)
        return {
            "ok": not still_up,
            "port": port,
            "stopped_pids": [],
            "note": "Nessun processo chrome.exe trovato su questa porta." if not still_up else "Porta ancora attiva ma PID non identificati.",
        }

    # 1. Chiusura gentile via WM_CLOSE sulle finestre ChromeBackOffice (salva le tab pulitamente; saltato se headless)
    if sys.platform == "win32":
        if not was_headless:
            hwnds = find_windows_for_pids(pids)
            if hwnds:
                _post_wm_close(hwnds)
            else:
                _run_interactive_win32_op("close", port, prof_abs, timeout=3.0)

            # Attesa fino a 2.0s dopo WM_CLOSE prima di toccare taskkill
            wm_deadline = time.monotonic() + 2.0
            while time.monotonic() < wm_deadline:
                remaining = get_chrome_pids_for_port(port, profile_dir=prof_abs)
                if not remaining and cdp_get_json(port, "/json/version", timeout=0.5) is None:
                    break
                time.sleep(0.25)

        # 2. Se restano processi (o in headless), taskkill gentile (senza /F) e attesa fino a 2.5s
        remaining = get_chrome_pids_for_port(port, profile_dir=prof_abs)
        if remaining:
            for pid in remaining:
                subprocess.run(
                    ["taskkill", "/PID", str(pid)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                    creationflags=NO_WINDOW_FLAGS,
                )
            tk_deadline = time.monotonic() + 2.5
            while time.monotonic() < tk_deadline:
                remaining = get_chrome_pids_for_port(port, profile_dir=prof_abs)
                if not remaining and cdp_get_json(port, "/json/version", timeout=0.5) is None:
                    break
                time.sleep(0.25)

    # 3. Fallback forzato SOLO sui PID residui della porta specifica
    remaining = get_chrome_pids_for_port(port, profile_dir=prof_abs)
    if remaining and sys.platform == "win32":
        for pid in remaining:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(pid)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                creationflags=NO_WINDOW_FLAGS,
            )
        time.sleep(0.5)

    still_up = cdp_get_json(port, "/json/version", timeout=1.0) is not None
    if not still_up:
        _clear_runtime_mode(prof_abs)
        sanitize_profile_window_placement(prof_abs)
        ensure_profile_defaults(prof_abs)
    return {
        "ok": not still_up,
        "port": port,
        "stopped_pids": pids,
    }


def cmd_stop(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(getattr(args, "profile_dir", DEFAULT_PROFILE_DIR))
    res = _stop_chrome_instance(port, profile_dir)
    print_json(res)
    return 0 if res.get("ok") else 1


def cmd_idle_stop(args: argparse.Namespace) -> int:
    res = arm_idle_timer(
        port=args.port,
        profile_dir=os.path.abspath(args.profile_dir),
        minutes=float(args.minutes),
        armed_by=str(args.armed_by or "manual"),
    )
    print_json(res)
    return 0 if res.get("ok") else 1


def cmd_cancel_idle_stop(args: argparse.Namespace) -> int:
    res = cancel_idle_timer(
        profile_dir=os.path.abspath(args.profile_dir),
        port=args.port,
        remove_task=not bool(getattr(args, "keep_task", False)),
    )
    print_json(res)
    return 0 if res.get("ok") else 1


def cmd_idle_stop_run(args: argparse.Namespace) -> int:
    """
    Worker one-shot eseguito dal Task Scheduler (o watchdog detached) allo scadere del timer.
    Applica le 3 guardie di sicurezza prima di chiudere pulitamente ChromeBackOffice:
      1. idle_timer.json presente con token esatto e deadline raggiunta;
      2. ChromeBackOffice ancora attivo su CDP;
      3. Finestra sicuramente nascosta (se visibile o indeterminata -> ABORT senza chiudere).
    """
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    token: str = str(args.token or "").strip()
    sleep_until: Optional[float] = getattr(args, "sleep_until", None)

    if sleep_until is not None:
        while True:
            state = read_idle_timer(profile_dir)
            if not state or state.get("token") != token:
                return 0
            remaining = float(sleep_until) - time.time()
            if remaining <= 0:
                break
            time.sleep(min(5.0, remaining))

    # Guardia 1: token valido e deadline raggiunta
    state = read_idle_timer(profile_dir)
    if not state or state.get("token") != token:
        return 0
    try:
        deadline_epoch = float(state.get("deadline_epoch", 0))
    except (TypeError, ValueError):
        return 0
    if time.time() + 1.0 < deadline_epoch:
        return 0

    # Guardia 2: Chrome gia' spento
    if cdp_get_json(port, "/json/version", timeout=1.5) is None:
        cancel_idle_timer(profile_dir, port=port, remove_task=True)
        return 0

    # Guardia 3: finestra visibile all'utente (o indeterminata -> fail-safe)
    vis = is_chrome_window_visible_to_user(port, profile_dir)
    if vis is not False:
        cancel_idle_timer(profile_dir, port=port, remove_task=True)
        return 0

    # Tutte le guardie superate: chiusura pulita (salva tab per restore_on_startup = 1)
    _stop_chrome_instance(port, profile_dir)
    return 0


def cmd_create_shortcut(args: argparse.Namespace) -> int:
    port: int = args.port
    profile_dir: str = os.path.abspath(args.profile_dir)
    name: str = args.name
    dest_dir: str = (
        os.path.abspath(args.dest)
        if args.dest
        else os.path.join(os.path.expanduser("~"), "Desktop")
    )

    chrome_exe = find_chrome_executable()
    if not chrome_exe:
        print_json(
            {
                "ok": False,
                "error": "Eseguibile Google Chrome (chrome.exe) non trovato nel sistema.",
            }
        )
        return 1

    os.makedirs(dest_dir, exist_ok=True)
    if cdp_get_json(port, "/json/version", timeout=0.8) is None:
        ensure_profile_defaults(profile_dir)
    lnk_name = name if name.lower().endswith(".lnk") else f"{name}.lnk"
    shortcut_path = os.path.join(dest_dir, lnk_name)

    mute_flag = "--mute-audio " if bool(getattr(args, "mute_audio", False)) else ""
    arguments = (
        f'--user-data-dir="{profile_dir}" '
        f"--remote-debugging-port={port} "
        "--no-first-run "
        "--no-default-browser-check "
        f"{mute_flag}"
        "--disable-background-timer-throttling "
        "--disable-backgrounding-occluded-windows "
        "--disable-renderer-backgrounding"
    )
    description = f"Configura Accessi Back-Office (Profilo Dedicato :{port})"
    icon_location = f"{chrome_exe},4"

    def _ps_escape(val: str) -> str:
        return val.replace("'", "''")

    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{_ps_escape(shortcut_path)}'); "
        f"$sc.TargetPath = '{_ps_escape(chrome_exe)}'; "
        f"$sc.Arguments = '{_ps_escape(arguments)}'; "
        f"$sc.Description = '{_ps_escape(description)}'; "
        f"$sc.IconLocation = '{_ps_escape(icon_location)}'; "
        "$sc.Save()"
    )

    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        creationflags=NO_WINDOW_FLAGS,
    )
    if res.returncode != 0 or not os.path.isfile(shortcut_path):
        print_json(
            {
                "ok": False,
                "error": (res.stderr or res.stdout or "Errore creazione collegamento .lnk").strip(),
                "shortcut_path": shortcut_path,
            }
        )
        return 1

    print_json(
        {
            "ok": True,
            "shortcut_path": shortcut_path,
            "target": chrome_exe,
            "arguments": arguments,
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chrome_backoffice.py",
        description="Gestione istanza dedicata Google Chrome Back-Office (profilo isolato + CDP).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # start
    p_start = subparsers.add_parser("start", help="Avvia o riutilizza Chrome Back-Office.")
    mode_group = p_start.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--minimized",
        action="store_true",
        help="Avvia Chrome reale minimizzato sulla taskbar senza lampeggio.",
    )
    mode_group.add_argument(
        "--hidden",
        action="store_true",
        help="Avvia Chrome nascosto (SW_HIDE, zero icona sulla taskbar; ripristinabile con show) (default).",
    )
    mode_group.add_argument(
        "--visible",
        action="store_true",
        help="Avvia Chrome con finestra normale visibile.",
    )
    mode_group.add_argument(
        "--headless",
        action="store_true",
        help="Avvia Chrome in modalità --headless=new.",
    )
    p_start.add_argument("--url", type=str, default=None, help="URL iniziale da aprire.")
    p_start.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_start.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_start.add_argument(
        "--idle-stop",
        type=float,
        default=None,
        help="Minuti opzionali di inattività prima della chiusura automatica (solo con --hidden).",
    )
    p_start.add_argument(
        "--dock",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Affianca con Antigravity Dock solo se richiesto esplicitamente dall'utente con --visible (default: disattivo).",
    )
    p_start.add_argument(
        "--mute-audio",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Forza --mute-audio o audio attivo (--no-mute-audio). Default: audio ON se --visible, muto in background.",
    )
    p_start.add_argument("--armed-by", type=str, default="start", help=argparse.SUPPRESS)
    p_start.set_defaults(func=cmd_start)

    # status
    p_status = subparsers.add_parser("status", help="Verifica stato CDP, tab aperte e timer inattività.")
    p_status.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_status.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_status.set_defaults(func=cmd_status)

    # show
    p_show = subparsers.add_parser("show", help="De-minimizza e porta in primo piano Chrome Back-Office.")
    p_show.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_show.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_show.add_argument("--url", type=str, default=None, help="URL opzionale da attivare (se già aperta) o aprire in una nuova tab.")
    p_show.add_argument("--target-id", type=str, default=None, help="ID target CDP specifico da attivare prima di mostrare la finestra.")
    p_show.add_argument(
        "--dock",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Affianca con Antigravity Dock solo se richiesto esplicitamente dall'utente con --foreground (default: disattivo).",
    )
    p_show.add_argument(
        "--mute-audio",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Forza --mute-audio o audio attivo (--no-mute-audio). Con --no-mute-audio riavvia pulitamente un'istanza muta.",
    )
    p_show.add_argument(
        "--foreground",
        action="store_true",
        default=False,
        help="Porta la finestra in primo piano (SOLO su richiesta o clic esplicito dell'utente). Default: minimizzata sulla taskbar con lampeggio.",
    )
    p_show.add_argument(
        "--flash",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Fa lampeggiare l'icona sulla taskbar in modalità default senza focus (default: attivo; disattiva con --no-flash).",
    )
    p_show.add_argument(
        "--no-focus",
        "--background",
        dest="no_focus",
        action="store_true",
        default=False,
        help="Alias retrocompatibile della modalità default (taskbar senza rubare il focus).",
    )
    p_show.set_defaults(func=cmd_show)

    # hide
    p_hide = subparsers.add_parser("hide", help="Nasconde (SW_HIDE) la finestra Chrome Back-Office mantenendo CDP attivo.")
    p_hide.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_hide.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_hide.add_argument(
        "--if-offscreen",
        action="store_true",
        help="Nasconde solo se la finestra è off-screen, nascosta o con stile WS_EX_TOOLWINDOW.",
    )
    p_hide.add_argument(
        "--if-not-foreground",
        action="store_true",
        help="De-escalation pulita: nasconde completamente la finestra solo se NON è attualmente in primo piano.",
    )
    p_hide.add_argument(
        "--idle-stop",
        type=float,
        default=None,
        help="Arma/rinnova il timer di chiusura automatica (minuti, solo se finestra hidden).",
    )
    p_hide.add_argument("--armed-by", type=str, default="hide", help=argparse.SUPPRESS)
    p_hide.set_defaults(func=cmd_hide)

    # idle-stop
    p_idle = subparsers.add_parser(
        "idle-stop",
        help="Arma/rinnova il timer esterno di chiusura automatica per inattività (solo se finestra hidden).",
    )
    p_idle.add_argument(
        "--minutes",
        type=float,
        default=DEFAULT_IDLE_MINUTES,
        help=f"Minuti di inattività prima della chiusura (default: {int(DEFAULT_IDLE_MINUTES)}).",
    )
    p_idle.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_idle.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_idle.add_argument("--armed-by", type=str, default="manual", help="Origine che arma il timer.")
    p_idle.set_defaults(func=cmd_idle_stop)

    # cancel-idle-stop
    p_cancel = subparsers.add_parser(
        "cancel-idle-stop",
        help="Disarma e cancella il timer di chiusura automatica.",
    )
    p_cancel.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_cancel.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_cancel.add_argument(
        "--keep-task",
        action="store_true",
        help="Rimuove solo idle_timer.json senza interrogare Task Scheduler.",
    )
    p_cancel.set_defaults(func=cmd_cancel_idle_stop)

    # stop
    p_stop = subparsers.add_parser("stop", help="Chiude pulitamente SOLO Chrome Back-Office sulla porta indicata.")
    p_stop.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_stop.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_stop.set_defaults(func=cmd_stop)

    # create-shortcut
    p_sc = subparsers.add_parser("create-shortcut", help="Crea il collegamento .lnk sul Desktop (o --dest).")
    p_sc.add_argument(
        "--name",
        type=str,
        default=DEFAULT_SHORTCUT_NAME,
        help=f'Nome collegamento (default: "{DEFAULT_SHORTCUT_NAME}").',
    )
    p_sc.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Porta CDP (default: {DEFAULT_PORT}).")
    p_sc.add_argument(
        "--profile-dir",
        type=str,
        default=DEFAULT_PROFILE_DIR,
        help=f"Cartella profilo Chrome (default: {DEFAULT_PROFILE_DIR}).",
    )
    p_sc.add_argument("--dest", type=str, default=None, help="Cartella destinazione (default: Desktop utente).")
    p_sc.add_argument(
        "--mute-audio",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Include --mute-audio nel collegamento (default: audio attivo perché il collegamento è per uso umano).",
    )
    p_sc.set_defaults(func=cmd_create_shortcut)

    # _win32-op (helper interno per esecuzione interattiva via Schedule.Service)
    p_w32 = subparsers.add_parser("_win32-op", help=argparse.SUPPRESS)
    p_w32.add_argument(
        "--action",
        choices=("show", "show_taskbar", "hide", "hide_if_offscreen", "hide_if_not_foreground", "minimize_quiet", "minimize-quiet", "close", "check_visible"),
        required=True,
    )
    p_w32.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_w32.add_argument("--profile-dir", type=str, default=DEFAULT_PROFILE_DIR)
    p_w32.add_argument("--out", type=str, default=None)
    p_w32.set_defaults(func=cmd_win32_op)

    # _idle-stop-run (worker interno eseguito dal Task Scheduler / watchdog allo scadere del timer)
    p_isr = subparsers.add_parser("_idle-stop-run", help=argparse.SUPPRESS)
    p_isr.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_isr.add_argument("--profile-dir", type=str, default=DEFAULT_PROFILE_DIR)
    p_isr.add_argument("--token", type=str, required=True)
    p_isr.add_argument("--sleep-until", type=float, default=None)
    p_isr.set_defaults(func=cmd_idle_stop_run)

    # _launch-interactive (wrapper unico in pythonw.exe via Schedule.Service)
    p_li = subparsers.add_parser("_launch-interactive", help=argparse.SUPPRESS)
    p_li.add_argument("--chrome-exe", type=str, required=True)
    p_li.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_li.add_argument("--profile-dir", type=str, default=DEFAULT_PROFILE_DIR)
    p_li.add_argument(
        "--mode",
        choices=("minimized", "hidden", "visible", "headless"),
        default="hidden",
    )
    p_li.add_argument("--url", type=str, default=None)
    p_li.add_argument(
        "--mute-audio",
        action=argparse.BooleanOptionalAction,
        default=None,
    )
    p_li.set_defaults(func=cmd_launch_interactive)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
