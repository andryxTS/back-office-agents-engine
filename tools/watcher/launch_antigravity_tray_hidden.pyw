#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-VBS silent launcher for tools/watcher/start_antigravity_tray.ps1.

Designed to be executed via pythonw.exe (no console window, stdout/stderr are None).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional


def _creation_flags() -> int:
    if sys.platform != "win32":
        return 0
    return (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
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
    subprocess.Popen(
        cmd,
        cwd=str(script_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=_creation_flags(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(launch())
