#!/usr/bin/env python3
"""
Antigravity Keep-Alive Client (Cross-Platform: Windows ConPTY & Linux/Android Termux PTY).

Mantiene attiva la sessione remota Antigravity (--remote-agent) tramite ping periodici
con messaggi naturali in italiano, riutilizzando la stessa conversazione nell'arco della
giornata e rilevando eventuali scadenze di autenticazione (exit code 10).
"""

from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import queue
import random
import re
import select
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

# Assicura output UTF-8 su console Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


DEFAULT_CONFIG_PATH = "~/.gemini/keepalive_config.json"
DEFAULT_STATE_PATH = "~/.gemini/keepalive_state.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "project": "Back-Office Remoto",
    "model": "gemini-helium-low",
    "agy_bin": "agy",
    "wait_seconds": 25,
    "start_day_wait_seconds": 45,
    "stop_listener_wait_seconds": 35,
    "exit_wait_seconds": 6,
    "fast_wait_seconds": 12,
    "fast_exit_wait_seconds": 2,
    "coverage_hours": 6,
    "adaptive_schedule": True,
    "morning_interval_minutes": 180,
    "afternoon_interval_minutes": 90,
    "evening_interval_minutes": 60,
    "eod_min_gap_minutes": 25,
    "log_file": "~/.gemini/logs/agy_keepalive.log",
}

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_MISSING_DEP = 2
EXIT_AUTH_ERROR = 10

# Pool di messaggi naturali in italiano per modalità ping (>= 12 varianti)
PING_PROMPTS: list[str] = [
    "Ciao, tutto operativo? Conferma solo con ok.",
    "Piccolo check di controllo: confermami solo ok.",
    "Controllo rapido stato assistente: rispondi solo ok.",
    "Verifica di routine: sei attivo? Rispondi solo ok.",
    "Check veloce di collegamento: scrivi solo ok.",
    "Tutto regolare lato back-office? Conferma solo con ok.",
    "Controllo periodico di presidio: rispondi semplicemente ok.",
    "Salve, confermi che la sessione è attiva? Rispondi solo ok.",
    "Ping rapido di verifica: basta un ok.",
    "Piccola verifica di stato: tutto a posto? Rispondi solo ok.",
    "Controllo di continuità operativa: conferma solo con ok.",
    "Tutto pronto in ascolto? Rispondimi pure solo ok.",
    "Verifica veloce connessione remota: conferma solo ok.",
    "Check intermedio di giornata: confermi operatività? Rispondi solo ok.",
]

# Varianti per avvio giornata lavorativa (>= 4 varianti, tutte operative e inequivocabili)
START_DAY_PROMPTS: list[str] = [
    (
        "Avvio giornata lavorativa back-office: leggi Skills/SKILL_TELEGRAM_BRIDGE.md, "
        "verifica con `python3 tools/telegram_bridge.py status` se Poller Telegram, Subagente Listener "
        "e watcher remoto (`python3 tools/watcher/backoffice_watcher.py run --remote-telegram`) sono attivi; "
        "se non lo sono avviali subito secondo la skill (senza riavviarli se già operativi), poi conferma con ok."
    ),
    (
        "Buongiorno! Apertura turno remoto: consulta Skills/SKILL_TELEGRAM_BRIDGE.md e controlla "
        "`python3 tools/telegram_bridge.py status`. Se il Poller Telegram, il Subagente Listener o il "
        "watcher email remoto (`python3 tools/watcher/backoffice_watcher.py run --remote-telegram`) risultano "
        "fermi, avviali immediatamente secondo la skill; quando tutto è in ascolto rispondi brevemente ok."
    ),
    (
        "Inizio giornata operativa: leggi Skills/SKILL_TELEGRAM_BRIDGE.md, verifica lo stato del ponte Telegram "
        "(`python3 tools/telegram_bridge.py status`) e assicurati che Poller, Subagente Listener e watcher "
        "`python3 tools/watcher/backoffice_watcher.py run --remote-telegram` siano attivi (avviandoli subito se "
        "fermi, senza riavviarli se già vivi). Conferma brevemente con ok."
    ),
    (
        "Avvio presidio remoto back-office: segui Skills/SKILL_TELEGRAM_BRIDGE.md, controlla "
        "`python3 tools/telegram_bridge.py status` e avvia subito (se non già attivi) il Poller Telegram, "
        "il Subagente Listener e il watcher remoto (`python3 tools/watcher/backoffice_watcher.py run --remote-telegram`). "
        "Appena operativo rispondi solo ok."
    ),
    (
        "Buongiorno! Attivazione presidio Telegram e monitoraggio email remoto: leggi Skills/SKILL_TELEGRAM_BRIDGE.md, "
        "verifica `python3 tools/telegram_bridge.py status` e, se fermi, avvia Poller, Subagente Listener e "
        "`python3 tools/watcher/backoffice_watcher.py run --remote-telegram` come indicato nella skill, "
        "poi confermami brevemente con ok."
    ),
]

# Varianti per chiusura giornata PC (>= 4 varianti)
EOD_PROMPTS: list[str] = [
    "Chiusura PC di fine giornata: ultimo check per mantenere attivo il presidio remoto. Conferma solo con ok.",
    "Sto per chiudere il computer: controllo rapido di fine turno, rispondi solo ok.",
    "Check di chiusura giornata lavorativa: resta operativo in autonomia e confermami solo con ok.",
    "Ultimo controllo prima dello spegnimento del PC: tutto regolare per le prossime ore? Rispondi solo ok.",
    "Fine giornata in ufficio: verifica rapida prima di disconnettermi, rispondi solo ok.",
]

STOP_LISTENER_PROMPTS: list[str] = [
    (
        "Richiesta diretta dall'operatore/Manutentore di arresto completo del Listener Telegram: "
        "leggi Skills/SKILL_TELEGRAM_BRIDGE.md Sezione 5.1 ed esegui tutti e 4 gli step in ordine: "
        "(1) individua il Subagente Listener (`manage_subagents(Action='list')`) e ordinagli via `send_message` "
        "di fermare tutti i suoi processi attivi (`wait` ecc.) senza rilanciare `wait`, attendendo conferma; "
        "(2) esegui `python3 tools/telegram_bridge.py stop-poller` e termina eventuali task daemon di proprietà L1 "
        "(es. watcher `backoffice_watcher.py run --remote-telegram`); "
        "(3) verifica con `python3 tools/telegram_bridge.py status` che `poller.alive == false`; "
        "(4) lascia il Subagente Listener in `idle` senza killarlo e rispondi brevemente con fermato."
    ),
]

PROMPTS_BY_MODE: dict[str, list[str]] = {
    "ping": PING_PROMPTS,
    "start_day": START_DAY_PROMPTS,
    "eod": EOD_PROMPTS,
    "stop_listener": STOP_LISTENER_PROMPTS,
}

# Regex per stripping sequenze ANSI (CSI, OSC, 2-byte ESC e control chars)
ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
ANSI_ESC_RE = re.compile(r"\x1b[@-Z\\-_]")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Regex estrazione UUID conversazione
CONV_FLAG_RE = re.compile(r"--conversation=([0-9a-fA-F-]{36})")
CONV_FALLBACK_RE = re.compile(
    r"conversation[=:\s]+([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
    re.IGNORECASE,
)

# Regex rilevamento errori di autenticazione / sessione scaduta
AUTH_ERROR_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"not\s+logged\s+in", re.IGNORECASE),
    re.compile(r"login\s+required", re.IGNORECASE),
    re.compile(r"authentication\s+failed", re.IGNORECASE),
    re.compile(r"\bunauthenticated\b", re.IGNORECASE),
    re.compile(r"token\s+expired", re.IGNORECASE),
    re.compile(r"please\s+run\s+[`'\"]?agy\s+login[`'\"]?", re.IGNORECASE),
    re.compile(r"run\s+[`'\"]?agy\s+login[`'\"]?", re.IGNORECASE),
    re.compile(r"\boauth\b.*(?:error|fail|expired|invalid|required|login)", re.IGNORECASE),
    re.compile(r"(?:error|fail|expired|invalid|required|login).*\boauth\b", re.IGNORECASE),
    re.compile(r"401\s+unauthorized", re.IGNORECASE),
    re.compile(r"session\s+expired", re.IGNORECASE),
    re.compile(r"credentials?\s+(?:expired|invalid|missing)", re.IGNORECASE),
    re.compile(r"re-?authenticate", re.IGNORECASE),
    re.compile(r"(?:currently\s+)?not\s+signed\s+in", re.IGNORECASE),
    re.compile(r"please\s+sign\s+in", re.IGNORECASE),
]


# Regex rilevamento progetto remoto inesistente
PROJECT_NOT_FOUND_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"project\s+not\s+found", re.IGNORECASE),
    re.compile(r"remote\s+project\s+.+?\s+not\s+found", re.IGNORECASE),
]


def strip_ansi(text: str) -> str:
    """Rimuove codici ANSI (CSI, OSC, ESC) e caratteri di controllo residui."""
    if not text:
        return ""
    cleaned = ANSI_OSC_RE.sub("", text)
    cleaned = ANSI_CSI_RE.sub("", cleaned)
    cleaned = ANSI_ESC_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = CONTROL_CHARS_RE.sub("", cleaned)
    return cleaned


def extract_conversation_id(text: str) -> str | None:
    """Estrae l'UUID della conversazione dall'output CLI di agy."""
    cleaned = strip_ansi(text)
    matches = CONV_FLAG_RE.findall(cleaned)
    if matches:
        return matches[-1]
    fallback_matches = CONV_FALLBACK_RE.findall(cleaned)
    if fallback_matches:
        return fallback_matches[-1]
    return None


def detect_auth_error(text: str) -> bool:
    """Rileva errori di autenticazione o sessione scaduta nell'output PTY."""
    cleaned = strip_ansi(text)
    if not cleaned:
        return False
    return any(pattern.search(cleaned) for pattern in AUTH_ERROR_PATTERNS)


def detect_project_not_found(text: str) -> bool:
    """Rileva l'avviso 'Project Not Found' emesso da agy quando il nome del progetto remoto non esiste."""
    cleaned = strip_ansi(text)
    if not cleaned:
        return False
    return any(pattern.search(cleaned) for pattern in PROJECT_NOT_FOUND_PATTERNS)


def pick_prompt(mode: str, last_prompt: str | None = None) -> str:
    """Sceglie un prompt naturale italiano evitando ripetizioni consecutive."""
    pool = PROMPTS_BY_MODE.get(mode, PING_PROMPTS)
    candidates = [msg for msg in pool if msg != last_prompt]
    if not candidates:
        candidates = pool
    return random.choice(candidates)


def expand_path(path_str: str) -> Path:
    return Path(os.path.expanduser(path_str)).resolve()


def load_config(config_path_arg: str | None) -> dict[str, Any]:
    """Carica la configurazione JSON con fallback ai default."""
    cfg = dict(DEFAULT_CONFIG)
    raw_path = config_path_arg or os.environ.get("AGY_KEEPALIVE_CONFIG") or DEFAULT_CONFIG_PATH
    cfg_path = expand_path(raw_path)
    if cfg_path.is_file():
        try:
            with cfg_path.open("r", encoding="utf-8-sig") as fh:
                user_cfg = json.load(fh)
            if isinstance(user_cfg, dict):
                cfg.update({k: v for k, v in user_cfg.items() if v is not None})
        except Exception as exc:
            # Non blocchiamo l'esecuzione per un config corrotto: loggheremo dopo
            cfg["_config_warning"] = f"Impossibile leggere {cfg_path}: {exc}"
    return cfg


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def compute_coverage_until(coverage_hours: float) -> str:
    target = datetime.now() + timedelta(hours=float(coverage_hours))
    return target.strftime("%H:%M")


def compute_interval_minutes(hour: int, cfg: dict[str, Any] | None = None) -> int:
    """Restituisce l'intervallo di ping in minuti in base alla fascia oraria e alla config."""
    c = cfg if isinstance(cfg, dict) else DEFAULT_CONFIG
    morning = max(15, int(c.get("morning_interval_minutes", 180)))
    if not bool(c.get("adaptive_schedule", True)):
        return morning
    afternoon = max(15, int(c.get("afternoon_interval_minutes", 90)))
    evening = max(15, int(c.get("evening_interval_minutes", 60)))
    h = int(hour) % 24
    if h < 14:
        return morning
    if h < 17:
        return afternoon
    return evening


def load_state(state_path: Path) -> dict[str, Any]:
    """Carica lo stato giornaliero resettandolo automaticamente al cambio data."""
    today = today_str()
    default_state: dict[str, Any] = {
        "date": today,
        "conversation_id": None,
        "last_prompt": None,
        "last_mode": None,
        "last_run_ts": 0.0,
        "coverage_until": None,
        "runs_today": 0,
    }
    if not state_path.is_file():
        return default_state
    try:
        with state_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return default_state
    except Exception:
        return default_state

    if data.get("date") != today:
        # Nuova giornata: azzera conversation_id e contatore, mantiene last_prompt per varietà
        default_state["last_prompt"] = data.get("last_prompt")
        return default_state

    merged = dict(default_state)
    merged.update(data)
    return merged


def save_state_atomic(state_path: Path, state: dict[str, Any]) -> None:
    """Salva lo stato JSON in modo atomico (file temporaneo + os.replace)."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_name(f".{state_path.name}.{os.getpid()}.tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, state_path)


def setup_logger(log_file_str: str) -> logging.Logger:
    """Configura RotatingFileHandler (1 MB x 3 backup)."""
    logger = logging.getLogger("agy_keepalive")
    logger.setLevel(logging.INFO)
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass
    try:
        log_path = expand_path(log_file_str)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            str(log_path),
            maxBytes=1_048_576,
            backupCount=3,
            encoding="utf-8",
        )
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    except Exception:
        logger.addHandler(logging.NullHandler())
    return logger


def build_command(
    agy_bin: str,
    project: str,
    prompt: str,
    conversation_id: str | None,
    model: str | None = None,
) -> list[str]:
    cmd = [agy_bin, "--remote-agent", "--project", project]
    if model and str(model).strip():
        cmd.extend(["--model", str(model).strip()])
    if conversation_id:
        # Quando si riprende una conversazione esistente, agy ignora -i:
        # il prompt viene inviato su stdin PTY dopo Loading conversation...
        cmd.append(f"--conversation={conversation_id}")
    else:
        cmd.extend(["-i", prompt])
    return cmd


class _NativeConPtyProcess:
    """ConPTY nativo Windows (kernel32.CreatePseudoConsole + SW_HIDE) senza OpenConsole.exe."""

    def __init__(
        self,
        hpc: Any,
        h_process: Any,
        h_thread: Any,
        pipe_in_w: Any,
        pipe_out_r: Any,
        attr_buf: Any,
    ) -> None:
        self._hpc = hpc
        self._h_process = h_process
        self._h_thread = h_thread
        self._pipe_in_w = pipe_in_w
        self._pipe_out_r = pipe_out_r
        self._attr_buf = attr_buf
        self._closed = False
        self.exitstatus: int | None = None

    @classmethod
    def spawn(cls, cmd: list[str], cols: int = 80, rows: int = 24) -> "_NativeConPtyProcess":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        resolved_exe = shutil.which(cmd[0])
        if not resolved_exe:
            try:
                from tools import agy_cli_setup  # noqa: E402

                resolved_exe = agy_cli_setup.find_agy_binary(cmd[0])
            except Exception:
                resolved_exe = None
        if not resolved_exe:
            raise FileNotFoundError(f"Executable not found: {cmd[0]}")
        resolved_cmd = [resolved_exe, *cmd[1:]]
        cmdline = subprocess.list2cmdline(resolved_cmd)

        # Argtypes/restypes espliciti per sicurezza ABI x64
        kernel32.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.CreatePipe.restype = wintypes.BOOL

        kernel32.CreatePseudoConsole.argtypes = [
            ctypes.c_uint32,
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        kernel32.CreatePseudoConsole.restype = ctypes.c_long

        kernel32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
        kernel32.ClosePseudoConsole.restype = None

        kernel32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL

        kernel32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL

        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel32.DeleteProcThreadAttributeList.restype = None

        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        class _STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("lpReserved", wintypes.LPWSTR),
                ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR),
                ("dwX", wintypes.DWORD),
                ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD),
                ("dwYSize", wintypes.DWORD),
                ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD),
                ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD),
                ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE),
                ("hStdOutput", wintypes.HANDLE),
                ("hStdError", wintypes.HANDLE),
            ]

        class _STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [
                ("StartupInfo", _STARTUPINFOW),
                ("lpAttributeList", ctypes.c_void_p),
            ]

        class _PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", wintypes.HANDLE),
                ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD),
            ]

        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.BOOL,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOEXW),
            ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL

        pty_in_r = wintypes.HANDLE()
        pty_in_w = wintypes.HANDLE()
        pty_out_r = wintypes.HANDLE()
        pty_out_w = wintypes.HANDLE()

        if not kernel32.CreatePipe(ctypes.byref(pty_in_r), ctypes.byref(pty_in_w), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel32.CreatePipe(ctypes.byref(pty_out_r), ctypes.byref(pty_out_w), None, 0):
            kernel32.CloseHandle(pty_in_r)
            kernel32.CloseHandle(pty_in_w)
            raise ctypes.WinError(ctypes.get_last_error())

        hpc = ctypes.c_void_p()
        coord_packed = ctypes.c_uint32(((rows & 0xFFFF) << 16) | (cols & 0xFFFF))
        hr = kernel32.CreatePseudoConsole(coord_packed, pty_in_r, pty_out_w, 0, ctypes.byref(hpc))
        kernel32.CloseHandle(pty_in_r)
        kernel32.CloseHandle(pty_out_w)
        if hr != 0:
            kernel32.CloseHandle(pty_in_w)
            kernel32.CloseHandle(pty_out_r)
            raise OSError(f"CreatePseudoConsole failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}")

        attr_size = ctypes.c_size_t(0)
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
        attr_buf = ctypes.create_string_buffer(attr_size.value)
        if not kernel32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(attr_size)):
            err = ctypes.get_last_error()
            kernel32.ClosePseudoConsole(hpc)
            kernel32.CloseHandle(pty_in_w)
            kernel32.CloseHandle(pty_out_r)
            raise ctypes.WinError(err)

        PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
        if not kernel32.UpdateProcThreadAttribute(
            attr_buf,
            0,
            PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            ctypes.c_void_p(hpc.value),
            ctypes.sizeof(ctypes.c_void_p),
            None,
            None,
        ):
            err = ctypes.get_last_error()
            kernel32.DeleteProcThreadAttributeList(attr_buf)
            kernel32.ClosePseudoConsole(hpc)
            kernel32.CloseHandle(pty_in_w)
            kernel32.CloseHandle(pty_out_r)
            raise ctypes.WinError(err)

        STARTF_USESHOWWINDOW = 0x00000001
        STARTF_USESTDHANDLES = 0x00000100
        SW_HIDE = 0
        EXTENDED_STARTUPINFO_PRESENT = 0x00080000

        si_ex = _STARTUPINFOEXW()
        si_ex.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        si_ex.StartupInfo.dwFlags = STARTF_USESHOWWINDOW | STARTF_USESTDHANDLES
        si_ex.StartupInfo.wShowWindow = SW_HIDE
        si_ex.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)

        pi = _PROCESS_INFORMATION()
        cmd_buf = ctypes.create_unicode_buffer(cmdline)
        ok = kernel32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            False,
            EXTENDED_STARTUPINFO_PRESENT,
            None,
            None,
            ctypes.byref(si_ex),
            ctypes.byref(pi),
        )
        if not ok:
            err = ctypes.get_last_error()
            kernel32.DeleteProcThreadAttributeList(attr_buf)
            kernel32.ClosePseudoConsole(hpc)
            kernel32.CloseHandle(pty_in_w)
            kernel32.CloseHandle(pty_out_r)
            raise ctypes.WinError(err)

        return cls(hpc, pi.hProcess, pi.hThread, pty_in_w, pty_out_r, attr_buf)

    def read(self, size: int = 4096) -> str:
        import ctypes
        from ctypes import wintypes

        if self._closed or not self._pipe_out_r:
            raise EOFError()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        buf = ctypes.create_string_buffer(max(1, int(size)))
        read_bytes = wintypes.DWORD(0)
        ok = kernel32.ReadFile(self._pipe_out_r, buf, len(buf), ctypes.byref(read_bytes), None)
        if not ok or read_bytes.value == 0:
            raise EOFError()
        return buf.raw[: read_bytes.value].decode("utf-8", errors="replace")

    def write(self, data: str) -> int:
        import ctypes
        from ctypes import wintypes

        if self._closed or not self._pipe_in_w:
            raise OSError("ConPTY closed")
        raw = data.encode("utf-8")
        if not raw:
            return 0
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        written = wintypes.DWORD(0)
        ok = kernel32.WriteFile(self._pipe_in_w, raw, len(raw), ctypes.byref(written), None)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return int(written.value)

    def isalive(self) -> bool:
        import ctypes
        from ctypes import wintypes

        if not self._h_process:
            return False
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        WAIT_TIMEOUT = 0x00000102
        res = kernel32.WaitForSingleObject(self._h_process, 0)
        if res == WAIT_TIMEOUT:
            return True
        code = wintypes.DWORD(0)
        if kernel32.GetExitCodeProcess(self._h_process, ctypes.byref(code)):
            self.exitstatus = int(code.value)
        return False

    def terminate(self, force: bool = False) -> None:
        import ctypes

        if self._h_process and self.isalive():
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.TerminateProcess(self._h_process, 1)

    def close(self) -> None:
        import ctypes

        if self._closed:
            return
        self._closed = True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
        kernel32.ClosePseudoConsole.restype = None
        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel32.DeleteProcThreadAttributeList.restype = None
        try:
            if self._hpc:
                kernel32.ClosePseudoConsole(self._hpc)
                self._hpc = None
        except Exception:
            pass
        for attr_name in ("_pipe_in_w", "_pipe_out_r", "_h_thread", "_h_process"):
            handle = getattr(self, attr_name, None)
            if handle:
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
                setattr(self, attr_name, None)
        if self._attr_buf is not None:
            try:
                kernel32.DeleteProcThreadAttributeList(self._attr_buf)
            except Exception:
                pass
            self._attr_buf = None


def _spawn_windows_pty(cmd: list[str], logger: logging.Logger) -> Any:
    """Avvia ConPTY nativo Windows (SW_HIDE, zero OpenConsole.exe) con fallback a pywinpty."""
    if os.environ.get("AGY_KEEPALIVE_USE_WINPTY") != "1":
        try:
            logger.info("Avvio ConPTY nativo Windows (SW_HIDE): %s", cmd)
            return _NativeConPtyProcess.spawn(cmd)
        except FileNotFoundError:
            raise
        except Exception as exc:
            logger.warning("ConPTY nativo non disponibile (%s), fallback a pywinpty.", exc)

    try:
        from winpty import PtyProcess  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "Modulo 'pywinpty' non installato. Esegui: pip install pywinpty"
        ) from exc

    logger.info("Avvio ConPTY Windows (pywinpty fallback): %s", cmd)
    return PtyProcess.spawn(cmd)


def _run_pty_windows(
    cmd: list[str],
    wait_seconds: float,
    exit_wait_seconds: float,
    logger: logging.Logger,
    stdin_prompt: str | None = None,
    load_wait_seconds: float = 10.0,
) -> tuple[str, int, bool]:
    """Esegue il comando in ConPTY invisibile (nativo SW_HIDE o fallback pywinpty)."""
    proc = _spawn_windows_pty(cmd, logger)

    chunk_queue: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        try:
            while True:
                try:
                    data = proc.read(4096)
                except EOFError:
                    break
                except Exception:
                    break
                if not data:
                    if not proc.isalive():
                        break
                    time.sleep(0.05)
                    continue
                chunk_queue.put(data)
        finally:
            chunk_queue.put(None)

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()

    chunks: list[str] = []
    auth_detected = False

    def _drain_for(duration: float, stop_on_auth: bool) -> None:
        nonlocal auth_detected
        deadline = time.monotonic() + max(0.0, duration)
        while time.monotonic() < deadline:
            remaining = max(0.05, min(0.25, deadline - time.monotonic()))
            try:
                item = chunk_queue.get(timeout=remaining)
            except queue.Empty:
                if not proc.isalive():
                    break
                continue
            if item is None:
                break
            chunks.append(item)
            if stop_on_auth and detect_auth_error("".join(chunks)):
                auth_detected = True
                break

    try:
        if stdin_prompt:
            _drain_for(load_wait_seconds, stop_on_auth=True)
            if proc.isalive() and not auth_detected:
                prompt_line = " ".join(stdin_prompt.splitlines()).strip()
                try:
                    # Non inviare mai \x1b (Esc) o \x03 (Ctrl+C): in agy TUI interrompono il turno attivo
                    proc.write(prompt_line)
                    time.sleep(0.5)
                    proc.write("\r")
                    logger.info(
                        "Prompt inviato su stdin PTY nella conversazione ripresa (%d char)",
                        len(prompt_line),
                    )
                except Exception as exc:
                    logger.warning("Impossibile inviare prompt su stdin ConPTY: %s", exc)

        _drain_for(wait_seconds, stop_on_auth=True)

        if proc.isalive() and not auth_detected:
            try:
                # Non inviare mai \x1b (Esc) o \x03 (Ctrl+C): interrompono il turno remoto ("interrotta dall'utente").
                # Solo Ctrl+D (\x04) x2 (cli.exit) per disconnettere il client locale lasciando proseguire l'agente remoto.
                proc.write("\x04")
                time.sleep(0.25)
                proc.write("\x04")
            except Exception as exc:
                logger.warning("Impossibile inviare Ctrl+D al ConPTY: %s", exc)
            _drain_for(exit_wait_seconds, stop_on_auth=False)
    finally:
        if proc.isalive():
            try:
                proc.terminate(force=True)
            except Exception:
                pass
        try:
            proc.close()
        except Exception:
            pass
        reader_thread.join(timeout=1.5)

    # Svuota eventuali chunk residui
    while True:
        try:
            item = chunk_queue.get_nowait()
            if item:
                chunks.append(item)
        except queue.Empty:
            break

    raw_output = "".join(chunks)
    if detect_auth_error(raw_output):
        auth_detected = True
    exit_code = proc.exitstatus if proc.exitstatus is not None else 0
    return raw_output, int(exit_code), auth_detected


def _run_pty_posix(
    cmd: list[str],
    wait_seconds: float,
    exit_wait_seconds: float,
    logger: logging.Logger,
    stdin_prompt: str | None = None,
    load_wait_seconds: float = 10.0,
) -> tuple[str, int, bool]:
    """Esegue il comando in un PTY POSIX (Linux / Android Termux) usando solo stdlib."""
    import pty

    logger.info("Avvio PTY POSIX: %s", cmd)
    master_fd, slave_fd = pty.openpty()
    proc: subprocess.Popen[bytes] | None = None
    chunks: list[str] = []
    auth_detected = False

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            close_fds=True,
            start_new_session=True,
        )
    finally:
        try:
            os.close(slave_fd)
        except OSError:
            pass

    def _drain_for(duration: float, stop_on_auth: bool) -> None:
        nonlocal auth_detected
        deadline = time.monotonic() + max(0.0, duration)
        while time.monotonic() < deadline:
            remaining = max(0.05, min(0.25, deadline - time.monotonic()))
            try:
                readable, _, _ = select.select([master_fd], [], [], remaining)
            except (OSError, ValueError):
                break
            if readable:
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    # EIO su Linux indica chiusura lato slave
                    break
                if not data:
                    break
                text = data.decode("utf-8", errors="replace")
                chunks.append(text)
                if stop_on_auth and detect_auth_error("".join(chunks)):
                    auth_detected = True
                    break
            elif proc.poll() is not None:
                break

    try:
        if stdin_prompt:
            _drain_for(load_wait_seconds, stop_on_auth=True)
            if proc.poll() is None and not auth_detected:
                prompt_line = " ".join(stdin_prompt.splitlines()).strip()
                try:
                    # Non inviare mai \x1b (Esc) o \x03 (Ctrl+C): in agy TUI interrompono il turno attivo
                    os.write(master_fd, prompt_line.encode("utf-8"))
                    time.sleep(0.5)
                    os.write(master_fd, b"\r")
                    logger.info(
                        "Prompt inviato su stdin PTY nella conversazione ripresa (%d char)",
                        len(prompt_line),
                    )
                except OSError as exc:
                    logger.warning("Impossibile inviare prompt su stdin PTY POSIX: %s", exc)

        _drain_for(wait_seconds, stop_on_auth=True)

        if proc.poll() is None and not auth_detected:
            try:
                # Non inviare mai \x1b (Esc) o \x03 (Ctrl+C): interrompono il turno remoto ("interrotta dall'utente").
                # Solo Ctrl+D (\x04) x2 (cli.exit) per disconnettere il client locale lasciando proseguire l'agente remoto.
                os.write(master_fd, b"\x04")
                time.sleep(0.25)
                os.write(master_fd, b"\x04")
            except OSError as exc:
                logger.warning("Impossibile inviare Ctrl+D al PTY POSIX: %s", exc)
            _drain_for(exit_wait_seconds, stop_on_auth=False)
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        try:
            os.close(master_fd)
        except OSError:
            pass

    raw_output = "".join(chunks)
    if detect_auth_error(raw_output):
        auth_detected = True
    exit_code = proc.returncode if proc.returncode is not None else 0
    return raw_output, int(exit_code), auth_detected


def run_pty_command(
    cmd: list[str],
    wait_seconds: float,
    exit_wait_seconds: float,
    logger: logging.Logger,
    stdin_prompt: str | None = None,
    load_wait_seconds: float = 10.0,
) -> tuple[str, int, bool]:
    if sys.platform == "win32":
        return _run_pty_windows(
            cmd,
            wait_seconds,
            exit_wait_seconds,
            logger,
            stdin_prompt=stdin_prompt,
            load_wait_seconds=load_wait_seconds,
        )
    if os.name == "posix":
        return _run_pty_posix(
            cmd,
            wait_seconds,
            exit_wait_seconds,
            logger,
            stdin_prompt=stdin_prompt,
            load_wait_seconds=load_wait_seconds,
        )
    raise RuntimeError(f"Piattaforma non supportata per PTY: {sys.platform} / {os.name}")


def trigger_remote_handback(
    prompt: str,
    *,
    project: str = "Back-Office Remoto",
    model: str = "flash",
    agy_bin: str = "agy",
    wait_seconds: float = 25.0,
    exit_wait_seconds: float = 4.0,
    logger: logging.Logger | None = None,
) -> dict[str, Any]:
    """Lancia in modo invisibile (ConPTY SW_HIDE + Ctrl+D x2) una nuova chat remota per l'handback."""
    eff_logger = logger if logger is not None else logging.getLogger("agy_keepalive")
    cmd = build_command(agy_bin, project, prompt, conversation_id=None, model=model)
    try:
        raw_output, proc_rc, auth_error = run_pty_command(
            cmd=cmd,
            wait_seconds=wait_seconds,
            exit_wait_seconds=exit_wait_seconds,
            logger=eff_logger,
            stdin_prompt=None,
        )
    except ImportError as exc:
        return {
            "ok": False,
            "status": "missing_dep",
            "returncode": EXIT_MISSING_DEP,
            "conversation_id": None,
            "output_tail": str(exc)[:240],
        }
    except FileNotFoundError as exc:
        return {
            "ok": False,
            "status": "error",
            "returncode": EXIT_ERROR,
            "conversation_id": None,
            "output_tail": str(exc)[:240],
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "returncode": EXIT_ERROR,
            "conversation_id": None,
            "output_tail": str(exc)[:240],
        }

    clean_output = strip_ansi(raw_output)
    conv_id = extract_conversation_id(clean_output)
    tail = " ".join(clean_output.split())[-240:]

    if auth_error or detect_auth_error(clean_output):
        return {
            "ok": False,
            "status": "auth_error",
            "returncode": EXIT_AUTH_ERROR,
            "conversation_id": conv_id,
            "output_tail": tail,
        }
    if detect_project_not_found(clean_output):
        return {
            "ok": False,
            "status": "project_not_found",
            "returncode": EXIT_ERROR,
            "conversation_id": conv_id,
            "output_tail": tail,
        }
    return {
        "ok": True,
        "status": "ok",
        "returncode": int(proc_rc),
        "conversation_id": conv_id,
        "output_tail": tail,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agy_keepalive",
        description="Client Keep-Alive Cross-Platform per Antigravity Remote Agent.",
    )
    parser.add_argument(
        "mode",
        choices=["start_day", "ping", "eod", "stop_listener"],
        help="Modalità di esecuzione: start_day, ping, eod o stop_listener.",
    )
    parser.add_argument("--config", default=None, help="Percorso file di configurazione JSON.")
    parser.add_argument("--state-file", default=None, help="Percorso file di stato giornaliero JSON.")
    parser.add_argument("--project", default=None, help="Nome progetto remoto Antigravity.")
    parser.add_argument("--model", default=None, help="Modello Antigravity CLI (default: gemini-helium-low).")
    parser.add_argument("--agy-bin", default=None, help="Comando o percorso eseguibile agy.")
    parser.add_argument("--wait-seconds", type=float, default=None, help="Secondi di attesa risposta PTY.")
    parser.add_argument("--exit-wait-seconds", type=float, default=None, help="Secondi di attesa dopo /exit.")
    parser.add_argument("--coverage-hours", type=float, default=None, help="Ore di autonomia stimata (default 6).")
    parser.add_argument("--fast", action="store_true", help="Modalità rapida per shutdown/eod (attese PTY ridotte).")
    parser.add_argument("--force", action="store_true", help="Forza esecuzione anche se enabled=false in config.")
    parser.add_argument("--dry-run", action="store_true", help="Simula l'esecuzione senza invocare agy.")
    parser.add_argument("--json", action="store_true", help="Output JSON su stdout (attivo di default).")
    return parser.parse_args(argv)


def emit_json(payload: dict[str, Any]) -> None:
    if sys.stdout is not None:
        print(json.dumps(payload, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.config)

    if args.project is not None:
        cfg["project"] = args.project
    if args.model is not None:
        cfg["model"] = args.model
    if args.agy_bin is not None:
        cfg["agy_bin"] = args.agy_bin
    if args.wait_seconds is not None:
        cfg["wait_seconds"] = args.wait_seconds
    if args.exit_wait_seconds is not None:
        cfg["exit_wait_seconds"] = args.exit_wait_seconds
    if args.coverage_hours is not None:
        cfg["coverage_hours"] = args.coverage_hours

    logger = setup_logger(str(cfg["log_file"]))
    if "_config_warning" in cfg:
        logger.warning(cfg["_config_warning"])

    state_path = expand_path(args.state_file or DEFAULT_STATE_PATH)
    state = load_state(state_path)

    mode: str = args.mode
    project: str = str(cfg["project"])
    model: str | None = str(cfg.get("model") or "").strip() or None
    agy_bin: str = str(cfg["agy_bin"])
    wait_seconds: float = float(cfg["wait_seconds"])
    exit_wait_seconds: float = float(cfg["exit_wait_seconds"])
    coverage_hours: float = float(cfg["coverage_hours"])
    fast_mode: bool = bool(args.fast)
    if mode == "start_day" and not fast_mode and args.wait_seconds is None:
        wait_seconds = max(wait_seconds, float(cfg.get("start_day_wait_seconds", 45)))
    elif mode == "stop_listener" and not fast_mode and args.wait_seconds is None:
        wait_seconds = max(wait_seconds, float(cfg.get("stop_listener_wait_seconds", 35)))
    if fast_mode:
        if args.wait_seconds is None:
            wait_seconds = min(wait_seconds, float(cfg.get("fast_wait_seconds", 12)))
        if args.exit_wait_seconds is None:
            exit_wait_seconds = min(exit_wait_seconds, float(cfg.get("fast_exit_wait_seconds", 2)))

    now_ts = time.time()
    if not bool(cfg.get("enabled", True)) and not args.force:
        logger.info("Keep-alive disabilitato da configurazione (enabled=false): salto mode=%s", mode)
        emit_json(
            {
                "ok": True,
                "status": "disabled",
                "mode": mode,
                "project": project,
                "enabled": False,
                "dry_run": bool(args.dry_run),
                "exit_code": EXIT_OK,
                "ts": now_ts,
            }
        )
        return EXIT_OK

    current_conv_id: str | None = state.get("conversation_id")
    prompt = pick_prompt(mode, state.get("last_prompt"))
    cmd = build_command(agy_bin, project, prompt, current_conv_id, model=model)
    coverage_until = compute_coverage_until(coverage_hours)

    if args.dry_run:
        logger.info(
            "[DRY-RUN] mode=%s project=%s model=%s conv=%s fast=%s wait=%ss/%ss prompt=%r cmd=%s",
            mode,
            project,
            model,
            current_conv_id,
            fast_mode,
            wait_seconds,
            exit_wait_seconds,
            prompt,
            cmd,
        )
        emit_json(
            {
                "ok": True,
                "status": "dry_run",
                "mode": mode,
                "project": project,
                "model": model,
                "conversation_id": current_conv_id,
                "prompt": prompt,
                "command": cmd,
                "coverage_until": coverage_until,
                "wait_seconds": wait_seconds,
                "exit_wait_seconds": exit_wait_seconds,
                "fast": fast_mode,
                "dry_run": True,
                "exit_code": EXIT_OK,
                "ts": now_ts,
            }
        )
        return EXIT_OK

    try:
        raw_output, proc_rc, auth_error = run_pty_command(
            cmd=cmd,
            wait_seconds=wait_seconds,
            exit_wait_seconds=exit_wait_seconds,
            logger=logger,
            stdin_prompt=prompt if current_conv_id else None,
            load_wait_seconds=10.0,
        )
    except ImportError as exc:
        logger.error("Dipendenza mancante: %s", exc)
        if sys.stderr is not None:
            sys.stderr.write(f"ERRORE: {exc}\n")
        emit_json(
            {
                "ok": False,
                "status": "missing_dependency",
                "error": str(exc),
                "mode": mode,
                "project": project,
                "conversation_id": current_conv_id,
                "prompt": prompt,
                "coverage_until": coverage_until,
                "dry_run": False,
                "exit_code": EXIT_MISSING_DEP,
                "ts": now_ts,
            }
        )
        return EXIT_MISSING_DEP
    except FileNotFoundError as exc:
        msg = f"Eseguibile '{agy_bin}' non trovato nel PATH: {exc}"
        logger.error(msg)
        if sys.stderr is not None:
            sys.stderr.write(f"ERRORE: {msg}\n")
        emit_json(
            {
                "ok": False,
                "status": "command_not_found",
                "error": msg,
                "mode": mode,
                "project": project,
                "conversation_id": current_conv_id,
                "prompt": prompt,
                "coverage_until": coverage_until,
                "dry_run": False,
                "exit_code": EXIT_ERROR,
                "ts": now_ts,
            }
        )
        return EXIT_ERROR
    except Exception as exc:
        msg = f"Errore imprevisto durante esecuzione PTY: {exc}"
        logger.exception(msg)
        if sys.stderr is not None:
            sys.stderr.write(f"ERRORE: {msg}\n")
        emit_json(
            {
                "ok": False,
                "status": "error",
                "error": msg,
                "mode": mode,
                "project": project,
                "conversation_id": current_conv_id,
                "prompt": prompt,
                "coverage_until": coverage_until,
                "dry_run": False,
                "exit_code": EXIT_ERROR,
                "ts": now_ts,
            }
        )
        return EXIT_ERROR

    clean_output = strip_ansi(raw_output)
    extracted_conv_id = extract_conversation_id(clean_output)
    final_conv_id = extracted_conv_id or current_conv_id

    if auth_error:
        logger.error(
            "Rilevato errore di autenticazione (exit 10). Output estratto: %s",
            clean_output[-500:].replace("\n", " | "),
        )
        emit_json(
            {
                "ok": False,
                "status": "auth_error",
                "error": "Sessione agy non autenticata o scaduta. Apri 'agy' in terminale per verificare l'accesso.",
                "mode": mode,
                "project": project,
                "conversation_id": final_conv_id,
                "prompt": prompt,
                "coverage_until": coverage_until,
                "dry_run": False,
                "exit_code": EXIT_AUTH_ERROR,
                "ts": now_ts,
            }
        )
        return EXIT_AUTH_ERROR

    if detect_project_not_found(clean_output):
        err_msg = (
            f"Progetto remoto '{project}' non trovato sull'account Antigravity attivo. "
            "Verifica il nome esatto (es. 'Back-Office Remoto') nelle Impostazioni."
        )
        logger.error("%s", err_msg)
        emit_json(
            {
                "ok": False,
                "status": "project_not_found",
                "error": err_msg,
                "mode": mode,
                "project": project,
                "conversation_id": current_conv_id,
                "prompt": prompt,
                "coverage_until": None,
                "dry_run": False,
                "exit_code": EXIT_ERROR,
                "ts": now_ts,
            }
        )
        return EXIT_ERROR

    # Aggiorna e persiste lo stato giornaliero in modo atomico
    remote_listener_state = "stopped" if mode == "stop_listener" else "running"
    eff_coverage_until = None if mode == "stop_listener" else coverage_until
    new_state = {
        "date": today_str(),
        "conversation_id": final_conv_id,
        "last_prompt": prompt,
        "last_mode": mode,
        "last_run_ts": now_ts,
        "coverage_until": eff_coverage_until,
        "remote_listener_state": remote_listener_state,
        "runs_today": int(state.get("runs_today") or 0) + 1,
    }
    try:
        save_state_atomic(state_path, new_state)
    except Exception as exc:
        logger.warning("Impossibile salvare lo stato in %s: %s", state_path, exc)

    tail_preview = " ".join(clean_output.split())[-240:]
    logger.info(
        "Keep-alive completato: mode=%s project=%s conv=%s rc=%s state=%s coverage_until=%s runs_today=%s tail=%r",
        mode,
        project,
        final_conv_id,
        proc_rc,
        remote_listener_state,
        eff_coverage_until,
        new_state["runs_today"],
        tail_preview,
    )

    emit_json(
        {
            "ok": True,
            "status": "ok",
            "mode": mode,
            "project": project,
            "model": model,
            "conversation_id": final_conv_id,
            "prompt": prompt,
            "coverage_until": eff_coverage_until,
            "remote_listener_state": remote_listener_state,
            "dry_run": False,
            "exit_code": EXIT_OK,
            "ts": now_ts,
        }
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
