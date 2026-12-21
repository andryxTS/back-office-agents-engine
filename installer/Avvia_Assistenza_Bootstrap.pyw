#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-VBS silent launcher for installer/bootstrap_remote_support.mjs.

Designed to be executed via pythonw.exe (no console window, stdout/stderr are None).
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple


def _semver_sort_key(name: str) -> Tuple[int, ...]:
    cleaned = name[1:] if name.lower().startswith("v") else name
    parts = re.split(r"[.\-+]", cleaned)
    nums = []
    for part in parts:
        if part.isdigit():
            nums.append(int(part))
        else:
            break
    return tuple(nums)


def _creation_flags() -> int:
    if sys.platform != "win32":
        return 0
    # NOTE: Do NOT combine DETACHED_PROCESS with CREATE_NO_WINDOW on Windows.
    return (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )


def _show_error(message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                message,
                "Assistenza Remota Back-Office",
                0x10,
            )
        except Exception:
            pass


def resolve_node_exe(engine_root: Optional[Path] = None) -> str:
    """Resolve node.exe prioritizing the portable binary bundled in installer/."""
    root = engine_root if engine_root is not None else Path(__file__).resolve().parent.parent
    candidates = [
        root / "installer" / "packages" / "node_portable" / "node.exe",
    ]

    program_files = os.environ.get("ProgramFiles", "").strip()
    if program_files and "%" not in program_files:
        candidates.append(Path(program_files) / "nodejs" / "node.exe")

    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if local_appdata and "%" not in local_appdata:
        candidates.append(Path(local_appdata) / "Programs" / "nodejs" / "node.exe")

    nvm_symlink = os.environ.get("NVM_SYMLINK", "").strip()
    if nvm_symlink and "%" not in nvm_symlink:
        candidates.append(Path(nvm_symlink) / "node.exe")

    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            pass

    appdata = os.environ.get("APPDATA", "").strip()
    if appdata and "%" not in appdata:
        fnm_root = Path(appdata) / "fnm" / "node-versions"
        try:
            if fnm_root.is_dir():
                best_path: Optional[Path] = None
                best_key: Tuple[int, ...] = ()
                for entry in fnm_root.iterdir():
                    if not entry.is_dir():
                        continue
                    candidate = entry / "installation" / "node.exe"
                    if candidate.is_file():
                        key = _semver_sort_key(entry.name)
                        if best_path is None or key > best_key:
                            best_key = key
                            best_path = candidate
                if best_path is not None:
                    return str(best_path)
        except OSError:
            pass

    found = shutil.which("node.exe") or shutil.which("node")
    if found:
        return found

    return "node.exe"


def launch(engine_root: Optional[Path] = None, argv: Optional[List[str]] = None) -> int:
    root = engine_root if engine_root is not None else Path(__file__).resolve().parent.parent
    bs_script = root / "installer" / "bootstrap_remote_support.mjs"
    if not bs_script.is_file():
        _show_error(
            "Impossibile avviare Assistenza Remota.\n"
            f"Script non trovato: {bs_script}"
        )
        return 1

    extra_args = list(argv) if argv is not None else sys.argv[1:]
    if not extra_args:
        extra_args = ["--auto-start", "--mode", "full"]

    node_exe = resolve_node_exe(root)
    try:
        subprocess.Popen(
            [node_exe, str(bs_script), *extra_args],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=_creation_flags(),
        )
        return 0
    except OSError as exc:
        _show_error(
            "Impossibile avviare Assistenza Remota.\n"
            "Verifica che Node.js sia installato.\n\n"
            f"Dettaglio: {exc}"
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(launch())
