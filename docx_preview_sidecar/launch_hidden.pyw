#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-VBS silent launcher for docx_preview_sidecar/server.mjs (:3016).

Designed to be executed via pythonw.exe (no console window, stdout/stderr are None).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple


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
    return (
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )


def resolve_node_exe() -> str:
    """Resolve node.exe with the same priority order as the legacy VBS launcher."""
    candidates = []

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


def launch(sidecar_dir: Optional[Path] = None) -> int:
    target_dir = sidecar_dir if sidecar_dir is not None else Path(__file__).resolve().parent
    server_script = target_dir / "server.mjs"
    if not server_script.is_file():
        return 1

    node_exe = resolve_node_exe()
    subprocess.Popen(
        [node_exe, str(server_script)],
        cwd=str(target_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=_creation_flags(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(launch())
