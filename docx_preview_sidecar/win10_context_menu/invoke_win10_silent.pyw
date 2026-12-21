#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-VBS silent launcher for Windows 10 context menu -> send_to_sidecar.ps1.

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
    # NOTE: Do NOT combine DETACHED_PROCESS with CREATE_NO_WINDOW on Windows:
    # CreateProcessW ignores CREATE_NO_WINDOW when DETACHED_PROCESS is set, and
    # Windows PowerShell 5.1 ConsoleHost exits immediately with code 0 without
    # running the script when launched with DETACHED_PROCESS.
    return (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )


def _resolve_powershell_exe() -> str:
    sys_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or ""
    if sys_root and "%" not in sys_root:
        candidate = Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            pass
    return "powershell.exe"


def run(argv: Optional[List[str]] = None) -> int:
    args = list(argv) if argv is not None else sys.argv[1:]
    if not args or not str(args[0]).strip():
        return 0

    target_file = str(args[0])
    sidecar_dir = Path(__file__).resolve().parent.parent
    ps_script = sidecar_dir / "send_to_sidecar.ps1"
    if not ps_script.is_file():
        return 1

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
        "-FilePath",
        target_file,
    ]
    subprocess.Popen(
        cmd,
        cwd=str(sidecar_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=_creation_flags(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
