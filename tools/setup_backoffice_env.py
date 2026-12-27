#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/setup_backoffice_env.py
-----------------------------
Provisioning guidato e idempotente dell'ambiente Back-Office su Windows:
  - configure-paths   : pin `.backoffice_workspace.json`, env `BACKOFFICE_USER_DIR`/`BACKOFFICE_ENGINE_DIR`, directory Tier 3 e ChromeBackOffice
  - setup-ssh-key     : chiave Ed25519 isolata + blocco `~/.ssh/config` + remote SSH GitHub
  - install-autosync  : Scheduled Task invisibile (`pythonw.exe`, al login + ogni 3 ore)
  - uninstall-autosync: rimozione Scheduled Task
  - install-deps      : installa requirements.txt e pre-scarica modello ONNX memoria
  - scaffold-user-repo: crea repository utente pulito Blueprint v2.0 (back-office-utente-<slug>)
  - install-playwright: installa libreria JS Playwright in ~/.antigravity-tools (senza browser)
  - install-global-agents: installa config/global_agents.template.md in ~/.gemini/config/AGENTS.md
  - status            : riepilogo read-only completo
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = SCRIPT_DIR.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools.communication_style import (
    apply_communication_style,
    normalize_style,
    read_communication_style,
    render_agents_block,
)
from tools.workspace_paths import (
    resolve_node_exe,
    get_engine_root,
    get_local_machine_config_path,
    get_user_root,
    load_local_machine_config,
    save_local_machine_config,
)

DEFAULT_TASK_NAME = "AntigravityUserGitAutoSync"
DEFAULT_ENGINE_TASK_NAME = "AntigravityEngineAutoUpdate"
DEFAULT_ENGINE_REPO_SSH = "andryxTS/back-office-agents-suite"
DEFAULT_ENGINE_SSH_HOST = "github-backoffice-engine"
SLUG_RE = re.compile(r"^[a-z0-9_-]{2,40}$")
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _atomic_write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _run_powershell(script: str, timeout: int = 20) -> Tuple[int, str, str]:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_creation_flags(),
        timeout=timeout,
        check=False,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _ps_single_quote(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def _resolve_target_user_dir(
    engine: Path,
    base_dir: Path,
    user_dir_arg: Optional[str],
    slug_arg: Optional[str],
) -> Path:
    if user_dir_arg:
        return Path(user_dir_arg).expanduser().resolve()
    discovered = get_user_root(engine_root=engine).resolve()
    if discovered != (engine / "utente").resolve() and discovered.is_dir():
        return discovered
    if slug_arg:
        slug_clean = slug_arg.strip().lower()
        return (base_dir / f"back-office-utente-{slug_clean}").resolve()
    return discovered


def cmd_configure_paths(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    base_dir = Path(args.base_dir).expanduser().resolve() if args.base_dir else (Path.home() / "BackOffice").resolve()
    user_dir = _resolve_target_user_dir(engine, base_dir, args.user_dir, args.slug)
    chrome_dir = (base_dir / "ChromeBackOffice").resolve()
    pin_file = engine / ".backoffice_workspace.json"
    tier3_recipes = user_dir / "config" / "computer_use_recipes"

    env_updated = False
    if not args.dry_run:
        tier3_recipes.mkdir(parents=True, exist_ok=True)
        chrome_dir.mkdir(parents=True, exist_ok=True)

        pin_data: Dict[str, Any] = {}
        if pin_file.is_file():
            try:
                loaded = json.loads(pin_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    pin_data = loaded
            except Exception:
                pin_data = {}
        pin_data["user_root"] = str(user_dir)
        pin_data["chrome_profile_dir"] = str(chrome_dir)
        _atomic_write_text(pin_file, json.dumps(pin_data, indent=2, ensure_ascii=False) + "\n")

        if sys.platform == "win32":
            ps_script = (
                f"[Environment]::SetEnvironmentVariable('BACKOFFICE_USER_DIR', {_ps_single_quote(str(user_dir))}, 'User'); "
                f"[Environment]::SetEnvironmentVariable('BACKOFFICE_ENGINE_DIR', {_ps_single_quote(str(engine))}, 'User'); "
                f"[Environment]::SetEnvironmentVariable('BACKOFFICE_CHROME_PROFILE_DIR', {_ps_single_quote(str(chrome_dir))}, 'User')"
            )
            rc, _out, err = _run_powershell(ps_script, timeout=15)
            if rc != 0:
                return 1, {"ok": False, "error": f"Impossibile impostare variabili d'ambiente Windows: {err}"}
            env_updated = True

    return 0, {
        "ok": True,
        "dry_run": bool(args.dry_run),
        "base_dir": str(base_dir),
        "engine_root": str(engine),
        "user_root": str(user_dir),
        "chrome_profile_dir": str(chrome_dir),
        "tier3_recipes_dir": str(tier3_recipes),
        "pin_file": str(pin_file),
        "env_updated": env_updated,
    }


def _upsert_ssh_config_block(ssh_config_path: Path, slug: str, key_path: Path) -> str:
    host_alias = f"github-backoffice-{slug}"
    begin_marker = f"# BEGIN BACKOFFICE-AUTOSYNC {slug}"
    end_marker = f"# END BACKOFFICE-AUTOSYNC {slug}"
    posix_key = key_path.resolve().as_posix()
    block = "\n".join(
        [
            begin_marker,
            f"Host {host_alias}",
            "    HostName github.com",
            "    User git",
            f'    IdentityFile "{posix_key}"',
            "    IdentitiesOnly yes",
            "    StrictHostKeyChecking accept-new",
            end_marker,
        ]
    )

    existing = ssh_config_path.read_text(encoding="utf-8", errors="replace") if ssh_config_path.is_file() else ""
    pattern = re.compile(
        rf"(?ms)^{re.escape(begin_marker)}\r?\n.*?^{re.escape(end_marker)}\r?\n?",
    )
    if pattern.search(existing):
        updated = pattern.sub(block + "\n", existing)
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + block + "\n"

    _atomic_write_text(ssh_config_path, updated)
    if sys.platform != "win32":
        try:
            os.chmod(ssh_config_path, 0o600)
        except OSError:
            pass
    return host_alias


def _find_ssh_keygen() -> Optional[str]:
    found = shutil.which("ssh-keygen")
    if found:
        return found
    win_default = Path(r"C:\Windows\System32\OpenSSH\ssh-keygen.exe")
    if win_default.is_file():
        return str(win_default)
    return None


def cmd_setup_ssh_key(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    slug = (args.slug or "").strip().lower()
    if not SLUG_RE.match(slug):
        return 1, {"ok": False, "error": f"Slug non valido {args.slug!r}: attesi [a-z0-9_-] (2..40 char)."}

    ssh_keygen = _find_ssh_keygen()
    if not ssh_keygen:
        return 1, {"ok": False, "error": "ssh-keygen non trovato (installare OpenSSH Client Windows)."}

    ssh_dir = Path(args.ssh_dir).expanduser().resolve() if args.ssh_dir else (Path.home() / ".ssh").resolve()
    ssh_dir.mkdir(parents=True, exist_ok=True)
    key_path = ssh_dir / f"backoffice_user_{slug}_ed25519"
    pub_path = ssh_dir / f"backoffice_user_{slug}_ed25519.pub"

    generated = False
    if args.force and key_path.exists():
        key_path.unlink(missing_ok=True)
        pub_path.unlink(missing_ok=True)

    if not key_path.is_file() or not pub_path.is_file():
        proc = subprocess.run(
            [
                ssh_keygen,
                "-t", "ed25519",
                "-N", "",
                "-C", f"backoffice-autosync-{slug}",
                "-f", str(key_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            return 1, {"ok": False, "error": f"ssh-keygen fallito: {proc.stderr.strip() or proc.stdout.strip()}"}
        generated = True

    if sys.platform != "win32":
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass

    pub_key = pub_path.read_text(encoding="utf-8").strip()
    ssh_config_path = ssh_dir / "config"
    host_alias = _upsert_ssh_config_block(ssh_config_path, slug, key_path)

    remote_url: Optional[str] = None
    deploy_keys_url: Optional[str] = None
    remote_updated = False

    if args.repo_ssh:
        repo_spec = args.repo_ssh.strip().rstrip("/")
        if repo_spec.endswith(".git"):
            repo_spec = repo_spec[:-4]
        if not REPO_SLUG_RE.match(repo_spec):
            return 1, {"ok": False, "error": f"--repo-ssh non valido {args.repo_ssh!r}: atteso formato <owner>/<repo>."}
        remote_url = f"git@{host_alias}:{repo_spec}.git"
        deploy_keys_url = f"https://github.com/{repo_spec}/settings/keys"

        engine = get_engine_root().resolve()
        user_dir = Path(args.user_dir).expanduser().resolve() if args.user_dir else get_user_root(engine_root=engine).resolve()
        if (user_dir / ".git").exists():
            rem_check = subprocess.run(
                ["git", "-C", str(user_dir), "remote"],
                capture_output=True, text=True, encoding="utf-8",
                creationflags=_creation_flags(), timeout=10, check=False,
            )
            remotes = [r.strip() for r in (rem_check.stdout or "").splitlines() if r.strip()]
            git_cmd = ["git", "-C", str(user_dir), "remote", "set-url" if "origin" in remotes else "add", "origin", remote_url]
            set_res = subprocess.run(
                git_cmd, capture_output=True, text=True, encoding="utf-8",
                creationflags=_creation_flags(), timeout=10, check=False,
            )
            if set_res.returncode != 0:
                return 1, {"ok": False, "error": f"Impossibile impostare remote origin: {set_res.stderr.strip()}"}
            remote_updated = True

    return 0, {
        "ok": True,
        "slug": slug,
        "generated": generated,
        "key_path": str(key_path),
        "pub_key_path": str(pub_path),
        "public_key": pub_key,
        "ssh_config_path": str(ssh_config_path),
        "ssh_host_alias": host_alias,
        "remote_url": remote_url,
        "remote_updated": remote_updated,
        "github_deploy_keys_url": deploy_keys_url,
    }


def _find_pythonw() -> Path:
    exe = Path(sys.executable).resolve()
    cand = exe.with_name("pythonw.exe")
    if cand.is_file():
        return cand
    return exe


def _build_register_task_ps(
    task_name: str,
    pythonw_path: Path,
    autosync_script: Path,
    user_dir: Path,
    interval_hours: int,
    login_delay_minutes: int,
) -> str:
    arg_str = f'"{autosync_script}" --user-root "{user_dir}" --quiet'
    hours = max(1, int(interval_hours))
    delay_min = max(0, int(login_delay_minutes))
    return "\n".join(
        [
            f"$taskName = {_ps_single_quote(task_name)}",
            f"$action = New-ScheduledTaskAction -Execute {_ps_single_quote(str(pythonw_path))} -Argument {_ps_single_quote(arg_str)} -WorkingDirectory {_ps_single_quote(str(ENGINE_ROOT))}",
            f"$tLogin = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME",
            f"$tLogin.Delay = 'PT{delay_min}M'",
            f"$tRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours {hours})",
            "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew -Hidden",
            "$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited",
            "Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($tLogin, $tRepeat) -Settings $settings -Principal $principal -Force | Out-Null",
        ]
    )


def cmd_install_autosync(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    user_dir = Path(args.user_dir).expanduser().resolve() if args.user_dir else get_user_root(engine_root=engine).resolve()
    autosync_script = (engine / "tools" / "user_git_autosync.py").resolve()
    if not autosync_script.is_file():
        return 1, {"ok": False, "error": f"Script autosync mancante: {autosync_script}"}

    pythonw_path = _find_pythonw()
    ps_script = _build_register_task_ps(
        task_name=args.task_name,
        pythonw_path=pythonw_path,
        autosync_script=autosync_script,
        user_dir=user_dir,
        interval_hours=args.interval_hours,
        login_delay_minutes=args.login_delay_minutes,
    )

    if args.dry_run:
        return 0, {
            "ok": True,
            "dry_run": True,
            "task_name": args.task_name,
            "pythonw": str(pythonw_path),
            "user_root": str(user_dir),
            "interval_hours": int(args.interval_hours),
            "login_delay_minutes": int(args.login_delay_minutes),
            "powershell_script": ps_script,
        }

    if sys.platform != "win32":
        return 1, {"ok": False, "error": "Windows Task Scheduler supportato solo su Windows."}

    rc, out, err = _run_powershell(ps_script, timeout=25)
    if rc != 0:
        return 1, {"ok": False, "error": f"Register-ScheduledTask fallito: {err or out}"}

    return 0, {
        "ok": True,
        "dry_run": False,
        "installed": True,
        "task_name": args.task_name,
        "pythonw": str(pythonw_path),
        "user_root": str(user_dir),
        "interval_hours": int(args.interval_hours),
        "login_delay_minutes": int(args.login_delay_minutes),
    }


def cmd_uninstall_autosync(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    if sys.platform != "win32":
        return 1, {"ok": False, "error": "Windows Task Scheduler supportato solo su Windows."}
    ps_script = (
        f"if (Get-ScheduledTask -TaskName {_ps_single_quote(args.task_name)} -ErrorAction SilentlyContinue) {{ "
        f"Unregister-ScheduledTask -TaskName {_ps_single_quote(args.task_name)} -Confirm:$false; Write-Output 'REMOVED' }} "
        "else { Write-Output 'NOT_FOUND' }"
    )
    rc, out, err = _run_powershell(ps_script, timeout=15)
    if rc != 0:
        return 1, {"ok": False, "error": err or out}
    return 0, {"ok": True, "task_name": args.task_name, "result": out}


def _query_task_info(task_name: str) -> Dict[str, Any]:
    task_info: Dict[str, Any] = {"exists": False}
    if sys.platform == "win32":
        ps_query = (
            f"$t = Get-ScheduledTask -TaskName {_ps_single_quote(task_name)} -ErrorAction SilentlyContinue; "
            "if ($null -eq $t) { Write-Output '{\"exists\":false}' } else { "
            f"$i = Get-ScheduledTaskInfo -TaskName {_ps_single_quote(task_name)}; "
            "[PSCustomObject]@{ exists=$true; state=$t.State.ToString(); last_run=$i.LastRunTime.ToString('o'); "
            "next_run=$i.NextRunTime.ToString('o'); last_result=$i.LastTaskResult } | ConvertTo-Json -Compress }"
        )
        rc, out, _err = _run_powershell(ps_query, timeout=15)
        if rc == 0 and out:
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    task_info = parsed
            except Exception:
                pass
    return task_info


def _upsert_engine_ssh_config_block(ssh_config_path: Path, key_path: Path) -> str:
    host_alias = DEFAULT_ENGINE_SSH_HOST
    begin_marker = "# BEGIN BACKOFFICE-ENGINE-UPDATE"
    end_marker = "# END BACKOFFICE-ENGINE-UPDATE"
    posix_key = key_path.resolve().as_posix()
    block = "\n".join(
        [
            begin_marker,
            f"Host {host_alias}",
            "    HostName github.com",
            "    User git",
            f'    IdentityFile "{posix_key}"',
            "    IdentitiesOnly yes",
            "    StrictHostKeyChecking accept-new",
            end_marker,
        ]
    )

    existing = ssh_config_path.read_text(encoding="utf-8", errors="replace") if ssh_config_path.is_file() else ""
    pattern = re.compile(
        rf"(?ms)^{re.escape(begin_marker)}\r?\n.*?^{re.escape(end_marker)}\r?\n?",
    )
    if pattern.search(existing):
        updated = pattern.sub(block + "\n", existing)
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + block + "\n"

    _atomic_write_text(ssh_config_path, updated)
    if sys.platform != "win32":
        try:
            os.chmod(ssh_config_path, 0o600)
        except OSError:
            pass
    return host_alias


def cmd_setup_engine_ssh_key(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    repo_spec = (args.repo_ssh or DEFAULT_ENGINE_REPO_SSH).strip().rstrip("/")
    if repo_spec.endswith(".git"):
        repo_spec = repo_spec[:-4]
    if not REPO_SLUG_RE.match(repo_spec):
        return 1, {"ok": False, "error": f"--repo-ssh non valido {args.repo_ssh!r}: atteso formato <owner>/<repo>."}

    ssh_keygen = _find_ssh_keygen()
    if not ssh_keygen:
        return 1, {"ok": False, "error": "ssh-keygen non trovato (installare OpenSSH Client Windows)."}

    label = (args.label or socket.gethostname() or "client").strip()
    label_safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", label).strip("-") or "client"

    ssh_dir = Path(args.ssh_dir).expanduser().resolve() if args.ssh_dir else (Path.home() / ".ssh").resolve()
    ssh_dir.mkdir(parents=True, exist_ok=True)
    key_path = ssh_dir / "backoffice_engine_readonly_ed25519"
    pub_path = ssh_dir / "backoffice_engine_readonly_ed25519.pub"

    generated = False
    if args.force and key_path.exists():
        key_path.unlink(missing_ok=True)
        pub_path.unlink(missing_ok=True)

    if not key_path.is_file() or not pub_path.is_file():
        proc = subprocess.run(
            [
                ssh_keygen,
                "-t", "ed25519",
                "-N", "",
                "-C", f"backoffice-engine-ro-{label_safe}",
                "-f", str(key_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            return 1, {"ok": False, "error": f"ssh-keygen fallito: {proc.stderr.strip() or proc.stdout.strip()}"}
        generated = True

    if sys.platform != "win32":
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass

    pub_key = pub_path.read_text(encoding="utf-8").strip()
    ssh_config_path = ssh_dir / "config"
    host_alias = _upsert_engine_ssh_config_block(ssh_config_path, key_path)
    remote_url = f"git@{host_alias}:{repo_spec}.git"
    deploy_keys_url = f"https://github.com/{repo_spec}/settings/keys"

    engine_dir = Path(args.engine_dir).expanduser().resolve() if args.engine_dir else get_engine_root().resolve()
    remote_updated = False
    if (engine_dir / ".git").exists():
        rem_check = subprocess.run(
            ["git", "-C", str(engine_dir), "remote"],
            capture_output=True, text=True, encoding="utf-8",
            creationflags=_creation_flags(), timeout=10, check=False,
        )
        remotes = [r.strip() for r in (rem_check.stdout or "").splitlines() if r.strip()]
        git_cmd = ["git", "-C", str(engine_dir), "remote", "set-url" if "origin" in remotes else "add", "origin", remote_url]
        set_res = subprocess.run(
            git_cmd, capture_output=True, text=True, encoding="utf-8",
            creationflags=_creation_flags(), timeout=10, check=False,
        )
        if set_res.returncode != 0:
            return 1, {"ok": False, "error": f"Impossibile impostare remote origin Engine: {set_res.stderr.strip()}"}
        remote_updated = True

    clipboard_copied = False
    if getattr(args, "copy_clipboard", False) and sys.platform == "win32":
        clip_bin = shutil.which("clip") or r"C:\Windows\System32\clip.exe"
        if Path(clip_bin).is_file():
            try:
                cp = subprocess.run(
                    [clip_bin],
                    input=pub_key,
                    text=True,
                    encoding="utf-8",
                    creationflags=_creation_flags(),
                    timeout=10,
                    check=False,
                )
                clipboard_copied = cp.returncode == 0
            except OSError:
                clipboard_copied = False

    gh_registered = False
    gh_error: Optional[str] = None
    if getattr(args, "register_gh", False):
        gh_bin = shutil.which("gh")
        if not gh_bin:
            gh_error = "gh CLI non trovata nel PATH."
        else:
            # Rigorosamente Read-Only (SENZA --allow-write)
            gh_proc = subprocess.run(
                [
                    gh_bin,
                    "repo",
                    "deploy-key",
                    "add",
                    str(pub_path),
                    "--repo",
                    repo_spec,
                    "--title",
                    f"BackOffice Engine RO ({label_safe})",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_creation_flags(),
                timeout=25,
                check=False,
            )
            if gh_proc.returncode == 0:
                gh_registered = True
            else:
                gh_error = (gh_proc.stderr or gh_proc.stdout or "").strip()

    return 0, {
        "ok": True,
        "repo_ssh": repo_spec,
        "generated": generated,
        "key_path": str(key_path),
        "pub_key_path": str(pub_path),
        "public_key": pub_key,
        "ssh_config_path": str(ssh_config_path),
        "ssh_host_alias": host_alias,
        "remote_url": remote_url,
        "remote_updated": remote_updated,
        "github_deploy_keys_url": deploy_keys_url,
        "read_only": True,
        "clipboard_copied": clipboard_copied,
        "gh_registered": gh_registered,
        "gh_error": gh_error,
    }


def _build_register_engine_update_task_ps(
    task_name: str,
    pythonw_path: Path,
    update_script: Path,
    engine_dir: Path,
    user_dir: Path,
    interval_hours: int,
    login_delay_minutes: int,
) -> str:
    arg_str = f'"{update_script}" run --engine-root "{engine_dir}" --user-root "{user_dir}" --quiet'
    hours = max(1, int(interval_hours))
    delay_min = max(0, int(login_delay_minutes))
    return "\n".join(
        [
            f"$taskName = {_ps_single_quote(task_name)}",
            f"$action = New-ScheduledTaskAction -Execute {_ps_single_quote(str(pythonw_path))} -Argument {_ps_single_quote(arg_str)} -WorkingDirectory {_ps_single_quote(str(engine_dir))}",
            "$tLogin = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME",
            f"$tLogin.Delay = 'PT{delay_min}M'",
            f"$tRepeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours {hours})",
            "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew -Hidden",
            "$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited",
            "Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($tLogin, $tRepeat) -Settings $settings -Principal $principal -Force | Out-Null",
        ]
    )


def cmd_install_engine_autoupdate(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = Path(args.engine_dir).expanduser().resolve() if args.engine_dir else get_engine_root().resolve()
    user_dir = Path(args.user_dir).expanduser().resolve() if args.user_dir else get_user_root(engine_root=engine).resolve()
    target_branch = (args.branch or "release").strip() or "release"

    update_script = (engine / "tools" / "engine_auto_update.py").resolve()
    if not update_script.is_file():
        fallback_script = (ENGINE_ROOT / "tools" / "engine_auto_update.py").resolve()
        if fallback_script.is_file():
            update_script = fallback_script
        else:
            return 1, {"ok": False, "error": f"Script engine_auto_update.py mancante: {update_script}"}

    br_proc = subprocess.run(
        ["git", "-C", str(engine), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=_creation_flags(), timeout=10, check=False,
    )
    active_branch = (br_proc.stdout or "").strip() if br_proc.returncode == 0 else ""

    if active_branch != target_branch and not getattr(args, "switch_to_release", False):
        return 1, {
            "ok": False,
            "error": (
                f"Engine attualmente sul branch '{active_branch}' (atteso '{target_branch}'). "
                "Sul PC cliente passare --switch-to-release; sul PC manutentore NON installare l'auto-update."
            ),
            "active_branch": active_branch,
            "expected_branch": target_branch,
        }

    pythonw_path = _find_pythonw()
    ps_script = _build_register_engine_update_task_ps(
        task_name=args.task_name,
        pythonw_path=pythonw_path,
        update_script=update_script,
        engine_dir=engine,
        user_dir=user_dir,
        interval_hours=args.interval_hours,
        login_delay_minutes=args.login_delay_minutes,
    )

    if args.dry_run:
        return 0, {
            "ok": True,
            "dry_run": True,
            "task_name": args.task_name,
            "engine_root": str(engine),
            "user_root": str(user_dir),
            "active_branch": active_branch,
            "branch": target_branch,
            "would_switch_branch": active_branch != target_branch,
            "pythonw": str(pythonw_path),
            "interval_hours": int(args.interval_hours),
            "login_delay_minutes": int(args.login_delay_minutes),
            "powershell_script": ps_script,
        }

    switched_branch = False
    if active_branch != target_branch and getattr(args, "switch_to_release", False):
        st_proc = subprocess.run(
            ["git", "-C", str(engine), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=_creation_flags(), timeout=10, check=False,
        )
        dirty = [ln for ln in (st_proc.stdout or "").splitlines() if ln.strip()]
        if dirty:
            return 1, {
                "ok": False,
                "error": f"Impossibile passare al branch '{target_branch}': {len(dirty)} file tracciati modificati nell'Engine.",
                "active_branch": active_branch,
            }
        git_env = os.environ.copy()
        git_env["GIT_TERMINAL_PROMPT"] = "0"
        git_env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new")
        f_proc = subprocess.run(
            ["git", "-C", str(engine), "fetch", "origin", target_branch],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=git_env, creationflags=_creation_flags(), timeout=30, check=False,
        )
        if f_proc.returncode != 0:
            return 1, {"ok": False, "error": f"git fetch origin {target_branch} fallito: {f_proc.stderr.strip() or f_proc.stdout.strip()}"}
        co_proc = subprocess.run(
            ["git", "-C", str(engine), "checkout", "-B", target_branch, f"origin/{target_branch}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=git_env, creationflags=_creation_flags(), timeout=20, check=False,
        )
        if co_proc.returncode != 0:
            return 1, {"ok": False, "error": f"git checkout {target_branch} fallito: {co_proc.stderr.strip() or co_proc.stdout.strip()}"}
        switched_branch = True
        active_branch = target_branch

    if sys.platform != "win32":
        return 1, {"ok": False, "error": "Windows Task Scheduler supportato solo su Windows."}

    local_cfg = load_local_machine_config(user_root=user_dir, engine_root=engine)
    upd_sec = dict(local_cfg.get("engine_auto_update") or {})
    upd_sec.update(
        {
            "enabled": True,
            "branch": target_branch,
            "interval_hours": int(args.interval_hours),
            "task_name": args.task_name,
        }
    )
    local_cfg["engine_auto_update"] = upd_sec
    cfg_path = save_local_machine_config(local_cfg, user_root=user_dir, engine_root=engine)

    rc, out, err = _run_powershell(ps_script, timeout=25)
    if rc != 0:
        return 1, {"ok": False, "error": f"Register-ScheduledTask fallito: {err or out}"}

    return 0, {
        "ok": True,
        "dry_run": False,
        "installed": True,
        "task_name": args.task_name,
        "engine_root": str(engine),
        "user_root": str(user_dir),
        "branch": target_branch,
        "switched_branch": switched_branch,
        "local_machine_config_path": str(cfg_path),
        "pythonw": str(pythonw_path),
        "interval_hours": int(args.interval_hours),
        "login_delay_minutes": int(args.login_delay_minutes),
    }


def cmd_uninstall_engine_autoupdate(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    user_dir = Path(args.user_dir).expanduser().resolve() if args.user_dir else get_user_root(engine_root=engine).resolve()

    task_result = "SKIPPED_NON_WINDOWS"
    if sys.platform == "win32":
        ps_script = (
            f"if (Get-ScheduledTask -TaskName {_ps_single_quote(args.task_name)} -ErrorAction SilentlyContinue) {{ "
            f"Unregister-ScheduledTask -TaskName {_ps_single_quote(args.task_name)} -Confirm:$false; Write-Output 'REMOVED' }} "
            "else { Write-Output 'NOT_FOUND' }"
        )
        rc, out, err = _run_powershell(ps_script, timeout=15)
        if rc != 0:
            return 1, {"ok": False, "error": err or out}
        task_result = out

    config_updated = False
    cfg_path = get_local_machine_config_path(user_root=user_dir, engine_root=engine)
    if cfg_path.is_file():
        local_cfg = load_local_machine_config(user_root=user_dir, engine_root=engine)
        upd_sec = dict(local_cfg.get("engine_auto_update") or {})
        upd_sec["enabled"] = False
        local_cfg["engine_auto_update"] = upd_sec
        save_local_machine_config(local_cfg, user_root=user_dir, engine_root=engine)
        config_updated = True

    return 0, {
        "ok": True,
        "task_name": args.task_name,
        "result": task_result,
        "local_machine_config_updated": config_updated,
    }


def cmd_install_deps(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    req_path = Path(args.requirements).expanduser().resolve() if args.requirements else (engine / "requirements.txt")
    if not req_path.is_file() and not args.skip_pip:
        return 1, {"ok": False, "error": f"File requirements non trovato: {req_path}"}

    do_warmup = bool(getattr(args, "warmup_memory_model", True)) and not bool(getattr(args, "no_warmup", False))
    pip_cmd = [sys.executable, "-m", "pip", "install", "--prefer-binary", "-r", str(req_path)]

    if args.dry_run:
        return 0, {
            "ok": True,
            "dry_run": True,
            "requirements_path": str(req_path),
            "requirements_exists": req_path.is_file(),
            "skip_pip": bool(args.skip_pip),
            "pip_command": pip_cmd,
            "warmup_memory_model": do_warmup,
        }

    pip_res: Dict[str, Any] = {"skipped": bool(args.skip_pip), "ok": True}
    if not args.skip_pip:
        try:
            proc = subprocess.run(
                pip_cmd,
                cwd=str(engine),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_creation_flags(),
                timeout=600,
                check=False,
            )
            pip_res = {
                "skipped": False,
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
            }
            if proc.returncode != 0:
                pip_res["error"] = (proc.stderr or proc.stdout or "").strip()[:400]
                return 1, {"ok": False, "pip": pip_res, "requirements_path": str(req_path)}
        except Exception as exc:
            return 1, {"ok": False, "pip": {"ok": False, "error": str(exc)}, "requirements_path": str(req_path)}

    warmup_res: Dict[str, Any] = {"skipped": not do_warmup, "ok": True}
    if do_warmup:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        try:
            from tools import memory_manager  # type: ignore

            vec_ok, vec_info = memory_manager.is_vector_engine_available()
            if vec_ok:
                cache_dir = str(memory_manager.get_fastembed_cache_dir())
                memory_manager._get_embedder(memory_manager.DEFAULT_EMBED_MODEL)
                warmup_res = {
                    "skipped": False,
                    "ok": True,
                    "model": memory_manager.DEFAULT_EMBED_MODEL,
                    "cache_dir": cache_dir,
                }
            else:
                warmup_res = {"skipped": False, "ok": False, "reason": vec_info}
        except Exception as exc:
            warmup_res = {"skipped": False, "ok": False, "error": str(exc)}

    return 0, {
        "ok": True,
        "requirements_path": str(req_path),
        "pip": pip_res,
        "warmup": warmup_res,
    }


USER_REPO_GITIGNORE = """# Backup automatici pre-aggiornamento (mantiene solo .gitkeep)
backups/*
!backups/.gitkeep

# Database locali e indici binari/runtime (mantiene eventuale .gitkeep)
data/*.sqlite*
data/*.db
data/indices/
!data/.gitkeep

# Cartella runtime locale efimera (bozze email, inbox telegram, cache)
runtime/

# File temporanei e backup di sistema/editor
*.bak
*.tmp
__pycache__/
*.py[cod]
.pytest_cache/
.DS_Store
Thumbs.db

# Configurazione locale per macchina, stato runtime UI e segreti locali
local_machine.json
config/overlay_pos.json
# config/secrets.enc (vault cifrato PBKDF2 600k) e' tracciato nel repo utente privato; MAI tracciare secrets.key!
secrets.key
config/email_accounts.json
gdrive_token.json
client_secret.json
.env
.env.*
"""


def _render_user_agents_md(
    slug: str,
    comm_register: str = "default",
    comm_title: str = "",
) -> str:
    comm_block = render_agents_block(register=comm_register, title=comm_title)
    comm_section = f"{comm_block}\n\n" if comm_block else ""
    return (
        f"# CONTESTO E PROCEDURE PERSONALIZZATE UTENTE (`back-office-utente-{slug}`)\n\n"
        f"> Repository Dedicato Utilizzatore (Dual-Repo Architecture): identificato da "
        f"[`.backoffice-user.json`](./.backoffice-user.json) (`profile: \"{slug}\"`, "
        f"`engine_repo: \"back-office-agents-suite\"`), separato dal repository Engine "
        f"(`BACKOFFICE_ENGINE_DIR`) e protetto da backup automatici locali (`backups/`) tramite `SYS-005`.\n\n"
        f"{comm_section}"
        "## Profilo Aziendale & Dati Locali\n"
        "- **Profilo Strutturato (Source of Truth)**: [`config/profilo_azienda.json`](./config/profilo_azienda.json) — gestito tramite `SYS-000`.\n"
        "- **Archivi Strutturati Universali (`archivi/`)**: [`archivi/manifest.json`](./archivi/manifest.json) e [`archivi/rubrica_contatti.json`](./archivi/rubrica_contatti.json).\n"
        "- **Note Passive Livello 3**: [`config/MEMO.md`](./config/MEMO.md).\n"
        "- **Controllo Accessi Telegram**: [`config/telegram_users.json`](./config/telegram_users.json).\n"
        "- **Vault Credenziali Cifrato**: `config/secrets.enc` (chiave `config/secrets.key` sempre gitignored).\n"
        "- **Notifiche Inter-Agente**: `notifiche/`.\n"
        "- **Telemetria & Manutenzione**: `manutentore/` ([`INDICE.md`](./manutentore/INDICE.md), `SEGNALAZIONI_PENDENTI.json`).\n\n"
        "## Ambiente Remoto Linux (Antigravity Remote)\n"
        "- Su VM Linux remota (`/home/antigravity`), il motore Back-Office viene clonato automaticamente dal *Setup script* in `../back-office-agents-engine` (oppure `../back-office-agents-suite` se già montato).\n"
        "- Esegui tutti gli script `tools/*.py` e leggi le guide `Skills/*.md` dalla root Engine (`ENG=$(ls -d ../back-office-agents-engine ../back-office-agents-suite . 2>/dev/null | head -n 1)`).\n\n"
        "## Procedure Aziendali Personalizzate (`procedure/`)\n\n"
        "| ID | Procedura | Trigger di Attivazione | Motore & Output | Percorso Guida |\n"
        "| :--- | :--- | :--- | :--- | :--- |\n"
        "| *(nessuna procedura personalizzata ancora attiva)* | — | — | — | — |\n"
    )


def cmd_scaffold_user_repo(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    slug = (args.slug or "").strip().lower()
    if not SLUG_RE.match(slug):
        return 1, {"ok": False, "error": f"Slug non valido {args.slug!r}: attesi [a-z0-9_-] (2..40 char)."}

    engine = get_engine_root().resolve()
    base_dir = Path(args.base_dir).expanduser().resolve() if args.base_dir else (Path.home() / "BackOffice").resolve()
    target_dir = (
        Path(args.target_dir).expanduser().resolve()
        if args.target_dir
        else (base_dir / f"back-office-utente-{slug}").resolve()
    )

    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    profile_tpl_path = engine / "config" / "profilo_azienda.template.json"
    if profile_tpl_path.is_file():
        profile_data = json.loads(profile_tpl_path.read_text(encoding="utf-8"))
        if isinstance(profile_data, dict):
            meta = dict(profile_data.get("meta") or {})
            meta["profile_slug"] = slug
            meta["updated_at"] = now_iso
            profile_data["meta"] = meta
        profile_content = json.dumps(profile_data, indent=2, ensure_ascii=False) + "\n"
    else:
        profile_content = (
            json.dumps(
                {
                    "meta": {
                        "schema_version": "2.0",
                        "updated_at": now_iso,
                        "profile_slug": slug,
                        "onboarding_status": "NON CONFIGURATO",
                    }
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )

    comm_register = getattr(args, "comm_register", "default") or "default"
    comm_title = getattr(args, "comm_title", "") or ""
    comm_norm = normalize_style(register=comm_register, title=comm_title)

    planned_files: Dict[str, str] = {
        ".backoffice-user.json": json.dumps(
            {
                "schema_version": "1.0",
                "profile": slug,
                "engine_repo": "back-office-agents-suite",
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        ".gitignore": USER_REPO_GITIGNORE,
        "AGENTS.md": _render_user_agents_md(
            slug,
            comm_register=comm_norm["register"],
            comm_title=comm_norm["title"],
        ),
        "config/profilo_azienda.json": profile_content,
        "config/MEMO.md": f"# Memo Operativo ({slug})\n\n_Nessuna nota salvata._\n",
        "config/telegram_users.json": json.dumps(
            {"strict_mode": False, "allowed": [], "banned": []},
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        "config/computer_use_recipes/.gitkeep": "",
        "procedure/.gitkeep": "",
        "notifiche/.gitkeep": "",
        "manutentore/INDICE.md": f"# Indice Manutenzione (`back-office-utente-{slug}`)\n\n_Nessun caso aperto._\n",
        "manutentore/SEGNALAZIONI_PENDENTI.json": "[]\n",
        "data/.gitkeep": "",
        "runtime/.gitkeep": "",
        "backups/.gitkeep": "",
    }

    archivi_tpl_dir = engine / "config" / "archivi_templates"
    if archivi_tpl_dir.is_dir():
        for tpl_file in sorted(archivi_tpl_dir.glob("*.template.json")):
            dest_name = tpl_file.name.replace(".template.json", ".json")
            planned_files[f"archivi/{dest_name}"] = tpl_file.read_text(encoding="utf-8")

    created_files: List[str] = []
    skipped_files: List[str] = []
    force = bool(getattr(args, "force", False))

    for rel_path, content in planned_files.items():
        dest = target_dir / rel_path
        if dest.exists() and not force:
            skipped_files.append(rel_path)
            continue
        created_files.append(rel_path)
        if not args.dry_run:
            _atomic_write_text(dest, content)

    git_initialized = False
    git_error: Optional[str] = None
    if getattr(args, "git_init", False) and not (target_dir / ".git").exists():
        if args.dry_run:
            git_initialized = True
        else:
            target_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                ["git", "init", "-b", "main", str(target_dir)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_creation_flags(),
                timeout=15,
                check=False,
            )
            if proc.returncode != 0:
                proc = subprocess.run(
                    ["git", "init", str(target_dir)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_creation_flags(),
                    timeout=15,
                    check=False,
                )
            if proc.returncode == 0:
                git_initialized = True
            else:
                git_error = (proc.stderr or proc.stdout or "").strip()

    comm_style_result: Optional[Dict[str, Any]] = None
    if (
        "AGENTS.md" in skipped_files
        and not force
        and (bool(getattr(args, "apply_comm_style", False)) or comm_norm["enabled"])
    ):
        comm_style_result = apply_communication_style(
            target_dir,
            register=comm_norm["register"],
            title=comm_norm["title"],
            dry_run=bool(args.dry_run),
        )

    return 0, {
        "ok": True,
        "dry_run": bool(args.dry_run),
        "slug": slug,
        "target_dir": str(target_dir),
        "created_files": created_files,
        "skipped_files": skipped_files,
        "git_initialized": git_initialized,
        "git_error": git_error,
        "communication_style": comm_style_result or comm_norm,
    }


def cmd_set_communication_style(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    base_dir = Path(args.base_dir).expanduser().resolve() if args.base_dir else (Path.home() / "BackOffice").resolve()
    user_dir = _resolve_target_user_dir(engine, base_dir, args.user_dir, args.slug)
    res = apply_communication_style(
        user_dir,
        register=args.register,
        title=args.title,
        dry_run=bool(args.dry_run),
    )
    return (0 if res.get("ok") else 1), res


def _read_playwright_version(tools_dir: Path) -> Optional[str]:
    pkg_json = tools_dir / "node_modules" / "playwright" / "package.json"
    if not pkg_json.is_file():
        return None
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        return str(data.get("version") or "installed")
    except Exception:
        return "installed"


def cmd_install_playwright(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    tools_dir = (
        Path(args.tools_dir).expanduser().resolve()
        if args.tools_dir
        else (Path.home() / ".antigravity-tools").resolve()
    )
    existing_ver = _read_playwright_version(tools_dir)
    force = bool(getattr(args, "force", False))

    npm_bin = resolve_node_exe("npm")
    cmd = [
        npm_bin or "npm",
        "--prefix",
        str(tools_dir),
        "install",
        "--no-audit",
        "--no-fund",
        "playwright",
    ]

    if existing_ver and not force:
        return 0, {
            "ok": True,
            "dry_run": bool(args.dry_run),
            "tools_dir": str(tools_dir),
            "already_installed": True,
            "installed": True,
            "version": existing_ver,
            "command": cmd,
        }

    if args.dry_run:
        return 0, {
            "ok": True,
            "dry_run": True,
            "tools_dir": str(tools_dir),
            "already_installed": bool(existing_ver),
            "installed": False,
            "version": existing_ver,
            "npm_found": bool(npm_bin),
            "command": cmd,
            "env": {"PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1"},
        }

    if not npm_bin:
        return 1, {
            "ok": False,
            "error": "npm non trovato nel PATH (installare Node.js LTS prima di procedere).",
            "tools_dir": str(tools_dir),
        }

    tools_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(tools_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=300,
            check=False,
        )
    except Exception as exc:
        return 1, {"ok": False, "error": f"Errore esecuzione npm: {exc}", "tools_dir": str(tools_dir)}

    if proc.returncode != 0:
        return 1, {
            "ok": False,
            "error": (proc.stderr or proc.stdout or "").strip()[:500],
            "returncode": proc.returncode,
            "tools_dir": str(tools_dir),
        }

    ver = _read_playwright_version(tools_dir)
    if not ver:
        return 1, {
            "ok": False,
            "error": "npm completato ma node_modules/playwright/package.json non trovato.",
            "tools_dir": str(tools_dir),
        }

    return 0, {
        "ok": True,
        "dry_run": False,
        "tools_dir": str(tools_dir),
        "already_installed": False,
        "installed": True,
        "version": ver,
        "command": cmd,
    }


def cmd_install_global_agents(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    source = (
        Path(args.source).expanduser().resolve()
        if args.source
        else (engine / "config" / "global_agents.template.md").resolve()
    )
    target = (
        Path(args.target).expanduser().resolve()
        if args.target
        else (Path.home() / ".gemini" / "config" / "AGENTS.md").resolve()
    )
    if not source.is_file():
        return 1, {"ok": False, "error": f"Template globale non trovato: {source}"}

    raw_tpl_text = source.read_text(encoding="utf-8")
    try:
        from tools import post_update_migrations as _pum

        src_text = _pum.render_template_for_machine(raw_tpl_text)
    except Exception:
        _pum = None  # type: ignore[assignment]
        src_text = raw_tpl_text.replace("C:\\Users\\info", "%USERPROFILE%").replace("C:/Users/info", "%USERPROFILE%")
    force = bool(getattr(args, "force", False))
    backup_path: Optional[str] = None

    def _record_sync_state() -> None:
        if _pum is None:
            return
        try:
            u_root = get_user_root(engine_root=engine).resolve()
            _pum.record_global_agents_applied(u_root, src_text, src_text, mode="installer")
        except Exception:
            pass

    if target.is_file():
        cur_text = target.read_text(encoding="utf-8", errors="replace")
        if cur_text == src_text and not force:
            if not args.dry_run:
                _record_sync_state()
            return 0, {
                "ok": True,
                "dry_run": bool(args.dry_run),
                "source": str(source),
                "target": str(target),
                "status": "up_to_date",
                "backup_path": None,
            }
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak = target.with_name(f"{target.name}.bak.{stamp}")
        backup_path = str(bak)
        if args.dry_run:
            return 0, {
                "ok": True,
                "dry_run": True,
                "source": str(source),
                "target": str(target),
                "status": "would_update",
                "backup_path": backup_path,
            }
        shutil.copy2(target, bak)
        _atomic_write_text(target, src_text)
        _record_sync_state()
        return 0, {
            "ok": True,
            "dry_run": False,
            "source": str(source),
            "target": str(target),
            "status": "updated",
            "backup_path": backup_path,
        }

    if args.dry_run:
        return 0, {
            "ok": True,
            "dry_run": True,
            "source": str(source),
            "target": str(target),
            "status": "would_create",
            "backup_path": None,
        }

    _atomic_write_text(target, src_text)
    _record_sync_state()
    return 0, {
        "ok": True,
        "dry_run": False,
        "source": str(source),
        "target": str(target),
        "status": "created",
        "backup_path": None,
    }


def _resolve_npx_executable() -> str:
    return resolve_node_exe("npx") or ("npx.cmd" if sys.platform == "win32" else "npx")


def cmd_install_mcp_config(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    target = (
        Path(args.target).expanduser().resolve()
        if args.target
        else (Path.home() / ".gemini" / "config" / "mcp_config.json").resolve()
    )
    port = int(getattr(args, "port", 9223) or 9223)
    browser_url = f"http://127.0.0.1:{port}"
    force = bool(getattr(args, "force", False))

    if sys.platform == "win32":
        npx_exe = _resolve_npx_executable()
        desired_entry: Dict[str, Any] = {
            "command": "cmd.exe",
            "args": ["/c", npx_exe, "-y", "chrome-devtools-mcp@latest", f"--browserUrl={browser_url}"],
        }
    else:
        desired_entry = {
            "command": "npx",
            "args": ["-y", "chrome-devtools-mcp@latest", f"--browserUrl={browser_url}"],
        }

    existing_data: Dict[str, Any] = {}
    file_existed = target.is_file()
    if file_existed:
        try:
            parsed = json.loads(target.read_text(encoding="utf-8", errors="replace"))
            if isinstance(parsed, dict):
                existing_data = parsed
        except Exception:
            existing_data = {}

    servers = existing_data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}

    cur_entry = servers.get("chrome-devtools-mcp")
    if (
        not force
        and isinstance(cur_entry, dict)
        and cur_entry.get("command") == desired_entry["command"]
        and cur_entry.get("args") == desired_entry["args"]
    ):
        return 0, {
            "ok": True,
            "dry_run": bool(args.dry_run),
            "target": str(target),
            "status": "up_to_date",
            "browser_url": browser_url,
            "backup_path": None,
        }

    new_servers = dict(servers)
    new_servers["chrome-devtools-mcp"] = desired_entry
    new_data = dict(existing_data)
    new_data["mcpServers"] = new_servers
    serialized = json.dumps(new_data, ensure_ascii=False, indent=2) + "\n"

    backup_path: Optional[str] = None
    if file_existed:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak = target.with_name(f"{target.name}.bak.{stamp}")
        backup_path = str(bak)

    if args.dry_run:
        return 0, {
            "ok": True,
            "dry_run": True,
            "target": str(target),
            "status": "would_update" if file_existed else "would_create",
            "browser_url": browser_url,
            "backup_path": backup_path,
            "entry": desired_entry,
        }

    if file_existed and backup_path:
        shutil.copy2(target, backup_path)

    _atomic_write_text(target, serialized)
    return 0, {
        "ok": True,
        "dry_run": False,
        "target": str(target),
        "status": "updated" if file_existed else "created",
        "browser_url": browser_url,
        "backup_path": backup_path,
        "entry": desired_entry,
    }


def cmd_status(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    engine = get_engine_root().resolve()
    user_dir = Path(args.user_dir).expanduser().resolve() if args.user_dir else get_user_root(engine_root=engine).resolve()
    pin_file = engine / ".backoffice_workspace.json"
    chrome_dir = Path(
        os.environ.get("BACKOFFICE_CHROME_PROFILE_DIR", "").strip()
        or str((Path.home() / "BackOffice" / "ChromeBackOffice").resolve())
    )
    tier3_dir = user_dir / "config" / "computer_use_recipes"
    log_file = user_dir / "runtime" / "user_git_autosync.log"

    recent_logs: List[str] = []
    if log_file.is_file():
        recent_logs = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-5:]

    task_info = _query_task_info(args.task_name)
    local_cfg = load_local_machine_config(user_root=user_dir, engine_root=engine)
    eng_upd_cfg = local_cfg.get("engine_auto_update") if isinstance(local_cfg.get("engine_auto_update"), dict) else {}
    engine_task_name = str(eng_upd_cfg.get("task_name") or DEFAULT_ENGINE_TASK_NAME)
    engine_task_info = _query_task_info(engine_task_name)

    br_proc = subprocess.run(
        ["git", "-C", str(engine), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=_creation_flags(), timeout=10, check=False,
    )
    engine_branch = (br_proc.stdout or "").strip() if br_proc.returncode == 0 else ""

    mem_vec_ok = False
    mem_vec_model = ""
    try:
        from tools import memory_manager as _mm  # type: ignore

        mem_vec_ok, mem_vec_model = _mm.is_vector_engine_available()
    except Exception:
        pass

    pw_tools_dir = (Path.home() / ".antigravity-tools").resolve()
    pw_ver = _read_playwright_version(pw_tools_dir)
    global_agents_path = (Path.home() / ".gemini" / "config" / "AGENTS.md").resolve()

    return 0, {
        "ok": True,
        "engine_root": str(engine),
        "engine_branch": engine_branch,
        "user_root": str(user_dir),
        "env_backoffice_user_dir": os.environ.get("BACKOFFICE_USER_DIR", ""),
        "pin_file_exists": pin_file.is_file(),
        "requirements_file_exists": (engine / "requirements.txt").is_file(),
        "memory_vectors_available": mem_vec_ok,
        "memory_vector_model": mem_vec_model,
        "playwright_tools_dir": str(pw_tools_dir),
        "playwright_installed": bool(pw_ver),
        "playwright_version": pw_ver or "",
        "global_agents_path": str(global_agents_path),
        "global_agents_exists": global_agents_path.is_file(),
        "chrome_profile_dir": str(chrome_dir),
        "chrome_profile_exists": chrome_dir.is_dir(),
        "tier3_recipes_dir_exists": tier3_dir.is_dir(),
        "autosync_task": task_info,
        "engine_auto_update_enabled": bool(eng_upd_cfg.get("enabled", False)),
        "engine_autoupdate_task": engine_task_info,
        "communication_style": read_communication_style(user_dir),
        "recent_log_lines": recent_logs,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Setup guidato ambiente Back-Office e Auto-Sync Git SSH.")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_cfg = sub.add_parser("configure-paths", help="Configura BACKOFFICE_USER_DIR, pin JSON e cartelle standard.")
    p_cfg.add_argument("--base-dir", default=None)
    p_cfg.add_argument("--user-dir", default=None)
    p_cfg.add_argument("--slug", default=None)
    p_cfg.add_argument("--create-dirs", action="store_true")
    p_cfg.add_argument("--dry-run", action="store_true")
    p_cfg.add_argument("--json", action="store_true")

    p_ssh = sub.add_parser("setup-ssh-key", help="Genera SSH Deploy Key Ed25519 isolata per repo utente.")
    p_ssh.add_argument("--slug", required=True)
    p_ssh.add_argument("--repo-ssh", default=None, help="Formato <owner>/<repo>")
    p_ssh.add_argument("--user-dir", default=None)
    p_ssh.add_argument("--ssh-dir", default=None)
    p_ssh.add_argument("--force", action="store_true")
    p_ssh.add_argument("--json", action="store_true")

    p_ins = sub.add_parser("install-autosync", help="Installa Scheduled Task invisibile per auto-sync Git.")
    p_ins.add_argument("--user-dir", default=None)
    p_ins.add_argument("--interval-hours", type=int, default=3)
    p_ins.add_argument("--login-delay-minutes", type=int, default=2)
    p_ins.add_argument("--task-name", default=DEFAULT_TASK_NAME)
    p_ins.add_argument("--dry-run", action="store_true")
    p_ins.add_argument("--json", action="store_true")

    p_un = sub.add_parser("uninstall-autosync", help="Rimuove il Scheduled Task di auto-sync.")
    p_un.add_argument("--task-name", default=DEFAULT_TASK_NAME)
    p_un.add_argument("--json", action="store_true")

    p_essh = sub.add_parser("setup-engine-ssh-key", help="Genera SSH Deploy Key Read-Only Ed25519 isolata per Engine.")
    p_essh.add_argument("--repo-ssh", default=DEFAULT_ENGINE_REPO_SSH, help="Formato <owner>/<repo>")
    p_essh.add_argument("--engine-dir", default=None)
    p_essh.add_argument("--ssh-dir", default=None)
    p_essh.add_argument("--label", default=None, help="Etichetta PC cliente per commento/titolo Deploy Key")
    p_essh.add_argument("--register-gh", action="store_true", help="Registra automaticamente la Deploy Key RO via gh CLI")
    p_essh.add_argument("--copy-clipboard", action="store_true", help="Copia la chiave pubblica negli appunti Windows")
    p_essh.add_argument("--force", action="store_true")
    p_essh.add_argument("--json", action="store_true")

    p_eins = sub.add_parser("install-engine-autoupdate", help="Abilita auto-pull giornaliero Engine su branch release (solo clienti).")
    p_eins.add_argument("--engine-dir", default=None)
    p_eins.add_argument("--user-dir", default=None)
    p_eins.add_argument("--branch", default="release")
    p_eins.add_argument("--interval-hours", type=int, default=24)
    p_eins.add_argument("--login-delay-minutes", type=int, default=3)
    p_eins.add_argument("--task-name", default=DEFAULT_ENGINE_TASK_NAME)
    p_eins.add_argument("--switch-to-release", action="store_true", help="Passa l'Engine sul branch release (solo PC cliente)")
    p_eins.add_argument("--dry-run", action="store_true")
    p_eins.add_argument("--json", action="store_true")

    p_eun = sub.add_parser("uninstall-engine-autoupdate", help="Disabilita e rimuove il Scheduled Task di auto-update Engine.")
    p_eun.add_argument("--user-dir", default=None)
    p_eun.add_argument("--task-name", default=DEFAULT_ENGINE_TASK_NAME)
    p_eun.add_argument("--json", action="store_true")

    p_deps = sub.add_parser("install-deps", help="Installa requirements.txt e pre-scarica il modello ONNX della memoria.")
    p_deps.add_argument("--requirements", default=None)
    p_deps.add_argument("--skip-pip", action="store_true")
    p_deps.add_argument("--warmup-memory-model", action="store_true", default=True)
    p_deps.add_argument("--no-warmup", action="store_true")
    p_deps.add_argument("--dry-run", action="store_true")
    p_deps.add_argument("--json", action="store_true")

    p_scaf = sub.add_parser("scaffold-user-repo", help="Crea repository utente pulito Blueprint v2.0 (back-office-utente-<slug>).")
    p_scaf.add_argument("--slug", required=True)
    p_scaf.add_argument("--target-dir", default=None)
    p_scaf.add_argument("--base-dir", default=None)
    p_scaf.add_argument("--comm-register", default="default", choices=["default", "lei"])
    p_scaf.add_argument("--comm-title", default="")
    p_scaf.add_argument("--apply-comm-style", action="store_true")
    p_scaf.add_argument("--git-init", action="store_true")
    p_scaf.add_argument("--force", action="store_true")
    p_scaf.add_argument("--dry-run", action="store_true")
    p_scaf.add_argument("--json", action="store_true")

    p_cs = sub.add_parser(
        "set-communication-style",
        help="Imposta o rimuove lo stile di comunicazione dell'assistente in <USER_ROOT>/AGENTS.md.",
    )
    p_cs.add_argument("--register", default="default", choices=["default", "lei"])
    p_cs.add_argument("--title", default="")
    p_cs.add_argument("--user-dir", default=None)
    p_cs.add_argument("--slug", default=None)
    p_cs.add_argument("--base-dir", default=None)
    p_cs.add_argument("--dry-run", action="store_true")
    p_cs.add_argument("--json", action="store_true")

    p_pw = sub.add_parser("install-playwright", help="Installa libreria JS Playwright in ~/.antigravity-tools senza scaricare Chromium.")
    p_pw.add_argument("--tools-dir", default=None)
    p_pw.add_argument("--force", action="store_true")
    p_pw.add_argument("--dry-run", action="store_true")
    p_pw.add_argument("--json", action="store_true")

    p_ga = sub.add_parser("install-global-agents", help="Copia config/global_agents.template.md in ~/.gemini/config/AGENTS.md (con backup).")
    p_ga.add_argument("--source", default=None)
    p_ga.add_argument("--target", default=None)
    p_ga.add_argument("--force", action="store_true")
    p_ga.add_argument("--dry-run", action="store_true")
    p_ga.add_argument("--json", action="store_true")

    p_mcp = sub.add_parser("install-mcp-config", help="Configura chrome-devtools-mcp su ChromeBackOffice :9223 in ~/.gemini/config/mcp_config.json.")
    p_mcp.add_argument("--target", default=None)
    p_mcp.add_argument("--port", type=int, default=9223)
    p_mcp.add_argument("--force", action="store_true")
    p_mcp.add_argument("--dry-run", action="store_true")
    p_mcp.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Stato configurazione Back-Office, Auto-Sync e Engine Auto-Update.")
    p_st.add_argument("--task-name", default=DEFAULT_TASK_NAME)
    p_st.add_argument("--user-dir", default=None)
    p_st.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "configure-paths":
        code, res = cmd_configure_paths(args)
    elif args.subcommand == "setup-ssh-key":
        code, res = cmd_setup_ssh_key(args)
    elif args.subcommand == "install-autosync":
        code, res = cmd_install_autosync(args)
    elif args.subcommand == "uninstall-autosync":
        code, res = cmd_uninstall_autosync(args)
    elif args.subcommand == "setup-engine-ssh-key":
        code, res = cmd_setup_engine_ssh_key(args)
    elif args.subcommand == "install-engine-autoupdate":
        code, res = cmd_install_engine_autoupdate(args)
    elif args.subcommand == "uninstall-engine-autoupdate":
        code, res = cmd_uninstall_engine_autoupdate(args)
    elif args.subcommand == "install-deps":
        code, res = cmd_install_deps(args)
    elif args.subcommand == "scaffold-user-repo":
        code, res = cmd_scaffold_user_repo(args)
    elif args.subcommand == "set-communication-style":
        code, res = cmd_set_communication_style(args)
    elif args.subcommand == "install-playwright":
        code, res = cmd_install_playwright(args)
    elif args.subcommand == "install-global-agents":
        code, res = cmd_install_global_agents(args)
    elif args.subcommand == "install-mcp-config":
        code, res = cmd_install_mcp_config(args)
    elif args.subcommand == "status":
        code, res = cmd_status(args)
    else:
        code, res = 1, {"ok": False, "error": f"Subcomando sconosciuto: {args.subcommand}"}

    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
