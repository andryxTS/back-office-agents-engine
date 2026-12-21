#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-VBS silent launcher for tools/watcher/start_antigravity_tray.ps1.

Designed to be executed via pythonw.exe (no console window, stdout/stderr are None).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import List, Optional


def _log_launcher_error(message: str) -> None:
    try:
        log_path = Path(tempfile.gettempdir()) / "antigravity_tray_autostart.log"
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] LAUNCHER ERRORE: {message}\n")
    except OSError:
        pass


def _creation_flags() -> int:
    if sys.platform != "win32":
        return 0
    # NOTE: Do NOT combine DETACHED_PROCESS with CREATE_NO_WINDOW on Windows:
    # CreateProcessW ignores CREATE_NO_WINDOW when DETACHED_PROCESS is set, and
    # Windows PowerShell 5.1 ConsoleHost exits immediately with code 0 without
    # running the script when launched with DETACHED_PROCESS.
    return (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )


def _resolve_powershell_exe() -> str:
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or ""
    if windir and "%" not in windir:
        candidate = Path(windir) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            pass
    return "powershell.exe"


def launch(argv: Optional[List[str]] = None) -> int:
    script_dir = Path(__file__).resolve().parent
    ps_script = script_dir / "start_antigravity_tray.ps1"
    if not ps_script.is_file():
        _log_launcher_error(f"Script non trovato: {ps_script}")
        return 1

    extra_args = list(argv) if argv is not None else sys.argv[1:]
    ps_exe = _resolve_powershell_exe()
    cmd = [
        ps_exe,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(ps_script),
        *extra_args,
    ]
    try:
        subprocess.Popen(
            cmd,
            cwd=str(script_dir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=_creation_flags(),
        )
    except OSError as exc:
        _log_launcher_error(f"Impossibile avviare powershell.exe ({ps_exe}): {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(launch())
