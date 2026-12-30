#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/agy_cli_setup.py
----------------------
Rilevamento, stato di autenticazione, installazione silenziosa (zero UAC, SHA-512
verificato dallo script ufficiale Google) e avvio login OAuth per `agy.exe`.

Zero dipendenze esterne (solo libreria standard Python).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

INSTALL_PS1_URL = "https://antigravity.google/cli/install.ps1"

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _creation_flags() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if sys.platform == "win32" else 0


def _is_remote_linux_vm() -> bool:
    try:
        from tools import runtime_env  # type: ignore

        return bool(runtime_env.is_remote_linux_vm())
    except Exception:
        return sys.platform != "win32" and Path("/home/antigravity").is_dir()


def _detect_auth_error(text: str) -> bool:
    low = (text or "").lower()
    return any(
        needle in low
        for needle in (
            "not signed in",
            "currently not signed in",
            "please sign in",
            "authentication required",
            "authentication failed",
            "unauthenticated",
            "login required",
        )
    )


def _candidate_paths() -> list[Path]:
    cands: list[Path] = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            cands.append(Path(local_app) / "agy" / "bin" / "agy.exe")
        home = Path.home()
        cands.append(home / ".gemini" / "bin" / "agy.exe")
        cands.append(home / ".local" / "bin" / "agy.exe")
    else:
        home = Path.home()
        cands.append(home / ".local" / "bin" / "agy")
        cands.append(home / ".gemini" / "bin" / "agy")
    return cands


def find_agy_binary(configured: str | None = None) -> str | None:
    """Resolve `agy` / `agy.exe` via explicit path, PATH, and standard install locations."""
    if configured:
        raw = str(configured).strip()
        if raw:
            p = Path(raw).expanduser()
            if p.is_file():
                return str(p.resolve())
            found_cfg = shutil.which(raw)
            if found_cfg:
                return found_cfg

    found_path = shutil.which("agy")
    if found_path:
        return found_path

    for cand in _candidate_paths():
        try:
            if cand.is_file():
                return str(cand.resolve())
        except OSError:
            continue
    return None


def get_agy_status(agy_bin: str | None = None) -> dict[str, Any]:
    """Inspect whether `agy` CLI is installed, its version, and OAuth auth status."""
    bin_path = find_agy_binary(agy_bin)
    if not bin_path:
        return {
            "ok": True,
            "installed": False,
            "authenticated": False,
            "path": None,
            "version": "",
            "status": "not_installed",
        }

    version = ""
    try:
        vproc = subprocess.run(
            [bin_path, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=_creation_flags(),
            check=False,
        )
        if vproc.returncode == 0:
            version = (vproc.stdout or vproc.stderr or "").strip().splitlines()[0].strip()
    except Exception:
        version = ""

    authenticated = False
    try:
        aproc = subprocess.run(
            [bin_path, "login", "--status"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=_creation_flags(),
            check=False,
        )
        combined = (aproc.stdout or "") + "\n" + (aproc.stderr or "")
        low = combined.lower()
        if "unknown flag" in low or "flag provided but not defined" in low:
            mproc = subprocess.run(
                [bin_path, "models"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=_creation_flags(),
                check=False,
            )
            mcombined = (mproc.stdout or "") + "\n" + (mproc.stderr or "")
            authenticated = mproc.returncode == 0 and not _detect_auth_error(mcombined)
        else:
            authenticated = aproc.returncode == 0 and not _detect_auth_error(combined)
    except Exception:
        authenticated = False

    return {
        "ok": True,
        "installed": True,
        "authenticated": authenticated,
        "path": bin_path,
        "version": version,
        "status": "authenticated" if authenticated else "not_authenticated",
    }


def install_agy_cli(
    *,
    dry_run: bool = False,
    force: bool = False,
    url: str = INSTALL_PS1_URL,
    timeout: int = 120,
) -> dict[str, Any]:
    """Install `agy.exe` silently via Google's official PowerShell installer (SHA-512, no UAC)."""
    if _is_remote_linux_vm():
        return {"ok": True, "status": "skipped_remote_vm", "installed": False}

    if not force:
        cur = get_agy_status()
        if cur.get("installed"):
            return {**cur, "ok": True, "status": "already_installed"}

    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "would_install_from": url,
            "installed": False,
        }

    if sys.platform != "win32":
        return {"ok": False, "status": "unsupported_platform", "platform": sys.platform}

    tmp_path: Path | None = None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BackOffice-Suite-Installer/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            script_bytes = resp.read()
        script_text = script_bytes.decode("utf-8", errors="replace")
        if not script_text.strip() or "Invoke-Install" not in script_text:
            return {"ok": False, "status": "invalid_install_script", "url": url}

        fd, raw_tmp = tempfile.mkstemp(prefix="install_agy_cli_", suffix=".ps1")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(script_text)
        tmp_path = Path(raw_tmp)

        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(tmp_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_creation_flags(),
            check=False,
        )
        post = get_agy_status()
        ok = bool(post.get("installed")) and proc.returncode == 0
        return {
            **post,
            "ok": ok,
            "status": "installed" if ok else "install_failed",
            "returncode": proc.returncode,
            "stderr": (proc.stderr or "").strip()[:300],
        }
    except Exception as exc:
        return {"ok": False, "status": "install_error", "error": str(exc)[:300]}
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def launch_agy_login(agy_bin: str | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    """Launch `agy login` detached so the browser OAuth sign-in flow opens cleanly."""
    bin_path = find_agy_binary(agy_bin)
    if not bin_path:
        return {"ok": False, "status": "not_installed"}
    if dry_run:
        return {"ok": True, "status": "dry_run", "path": bin_path}
    try:
        subprocess.Popen(
            [bin_path, "login"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_creation_flags(),
            close_fds=True,
        )
        return {"ok": True, "status": "login_launched", "path": bin_path}
    except Exception as exc:
        return {"ok": False, "status": "launch_failed", "error": str(exc)[:300]}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Rilevamento, installazione silenziosa e login per agy CLI.")
    sub = p.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Controlla se agy CLI e' installata e autenticata.")
    p_st.add_argument("--agy-bin", default=None)
    p_st.add_argument("--json", action="store_true")

    p_in = sub.add_parser("install", help="Installa silenziosamente agy.exe (script ufficiale Google).")
    p_in.add_argument("--dry-run", action="store_true")
    p_in.add_argument("--force", action="store_true")
    p_in.add_argument("--json", action="store_true")

    p_lg = sub.add_parser("login", help="Apre il login OAuth browser di agy CLI.")
    p_lg.add_argument("--agy-bin", default=None)
    p_lg.add_argument("--dry-run", action="store_true")
    p_lg.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "status":
        res = get_agy_status(args.agy_bin)
    elif args.command == "install":
        res = install_agy_cli(dry_run=bool(args.dry_run), force=bool(args.force))
    else:
        res = launch_agy_login(args.agy_bin, dry_run=bool(args.dry_run))
    print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2), flush=True)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
