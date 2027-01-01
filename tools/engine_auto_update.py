#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/engine_auto_update.py
---------------------------
Motore invisibile (zero-finestre / zero-flash con pythonw.exe e CREATE_NO_WINDOW)
per l'aggiornamento automatico giornaliero del repository Engine (`back-office-agents-suite`)
sul branch stabile (`release`), con:
- Tripla protezione anti-manutentore (opt-in `local_machine.json` + Branch Guard + Clean-Tree Guard + sentinella `.no-auto-update`).
- Lock file atomico anti-sovrapposizione e throttle giornaliero (`interval_hours`, default 24h).
- Hook post-pull intelligenti solo su nuovi commit: rebuild `computer-use`, dipendenze `pip`/`npm`,
  riavvio selettivo `:3016`/`:3055`, audit Blueprint `SYS-005` in sola lettura + notifica bacheca locale.
- Subcomando manutentore `publish`: promuove `main` -> `release` senza mai eseguire `git checkout`.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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
ENGINE_ROOT_DEFAULT = SCRIPT_DIR.parent
if str(ENGINE_ROOT_DEFAULT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT_DEFAULT))

from tools import bacheca_manager
from tools.workspace_paths import (
    get_engine_root,
    get_user_root,
    load_local_machine_config,
)

DEFAULT_TASK_NAME = "AntigravityEngineAutoUpdate"
DEFAULT_BRANCH = "release"
DEFAULT_REMOTE = "origin"
DEFAULT_INTERVAL_HOURS = 24
DEFAULT_PUBLIC_MIRROR_REMOTE = "public-release"
DEFAULT_PUBLIC_MIRROR_URL = "https://github.com/andryxTS/back-office-agents-engine.git"
DEFAULT_PUBLIC_MIRROR_BRANCH = "release"
RELEASE_META_FILENAME = ".engine_release_meta.json"
PUBLIC_MIRROR_EXCLUDE_PATHS = (
    "Business_Plan_Agevolatore.md",
    "Dimensionamento_Quote_e_Costi_PMI.md",
    "Appunti_Onboarding_e_Marketing_Clienti.md",
    "Manutentore",
    ".agents/plugins/remote-support",
    "_legacy_archive",
    "remote_config",
)
PUBLIC_MIRROR_LICENSE_TEXT = (
    "PROPRIETARY SOFTWARE - ALL RIGHTS RESERVED\n\n"
    "Copyright (c) 2026 andryxTS\n\n"
    "This repository contains the source-available distribution of Back-Office Agents Engine.\n"
    "Access to this repository is provided solely for authorized clients, beta testers,\n"
    "and deployments of Back-Office Agents Suite.\n\n"
    "Redistribution, resale, sublicensing, or unauthorized commercial use of this software\n"
    "or any derivative work is strictly prohibited without prior written permission from\n"
    "the copyright holder.\n"
)
STALE_LOCK_SECONDS = 600
MAX_LOG_LINES = 200
SENTINEL_FILENAME = ".no-auto-update"
AUTO_RESETTABLE_PREBUILT_FILES = frozenset({
    ".agents/plugins/computer-use/bin/prebuilt/ComputerUseWorker.exe",
    ".agents/plugins/computer-use/bin/prebuilt/PiPHost.exe",
    ".agents/plugins/computer-use/bin/prebuilt/StopOverlay.exe",
})
AUTO_RESETTABLE_PREBUILT_PREFIX = ".agents/plugins/computer-use/bin/prebuilt/"
SELF_UPDATE_HOOK_FILES = frozenset({
    "tools/engine_auto_update.py",
    "tools/post_update_migrations.py",
    "tools/migrate_vbs_launchers.py",
    "tools/migrate_worker_allowlist.py",
    "tools/antigravity_allowlist_browser.cjs",
    "tools/agy_cli_setup.py",
    "tools/agy_login_gate.py",
    "tools/migrate_telegram_2h_automations.py",
    "tools/cloud_automations_sync.py",
    "tools/cloud_automations_sync_browser.cjs",
    "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py",
})


def _is_auto_resettable_prebuilt(path: str) -> bool:
    norm = path.strip().replace("\\", "/")
    return norm in AUTO_RESETTABLE_PREBUILT_FILES or norm.startswith(AUTO_RESETTABLE_PREBUILT_PREFIX)


def _parse_porcelain_path(line: str) -> str:
    raw = line[3:].strip() if len(line) >= 3 else line.strip()
    if " -> " in raw:
        raw = raw.split(" -> ", 1)[1].strip()
    return raw.strip('"').replace("\\", "/")


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _git_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault(
        "GIT_SSH_COMMAND",
        "ssh -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new",
    )
    return env


def _run_git(repo_root: Path, args: Sequence[str], timeout: int = 30) -> Dict[str, Any]:
    cmd = ["git", "-C", str(repo_root), *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
            creationflags=_creation_flags(),
            timeout=timeout,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").rstrip("\r\n"),
            "stderr": (proc.stderr or "").strip(),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": f"git timeout after {timeout}s",
            "timed_out": True,
        }
    except OSError as exc:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
            "timed_out": False,
        }


def _ps_single_quote(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def _run_powershell(script: str, timeout: int = 20) -> Tuple[int, str, str]:
    try:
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
    except (subprocess.TimeoutExpired, OSError) as exc:
        return -1, "", str(exc)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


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


def _append_rotating_log(log_path: Path, line: str) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        existing: List[str] = []
        if log_path.is_file():
            existing = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        existing.append(line.rstrip("\r\n"))
        trimmed = existing[-MAX_LOG_LINES:]
        _atomic_write_text(log_path, "\n".join(trimmed) + "\n")
    except Exception:
        pass


def _acquire_lock(lock_path: Path) -> Tuple[bool, str]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.exists():
        try:
            age = time.time() - lock_path.stat().st_mtime
            if age > STALE_LOCK_SECONDS:
                lock_path.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, f"{os.getpid()} {_now_iso()}\n".encode("utf-8"))
        finally:
            os.close(fd)
        return True, ""
    except FileExistsError:
        return False, "locked_by_other_instance"
    except OSError as exc:
        return False, str(exc)


def _load_state(state_path: Path) -> Dict[str, Any]:
    if not state_path.is_file():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state_path: Path, state: Dict[str, Any]) -> None:
    try:
        _atomic_write_text(state_path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _is_git_repo(repo_root: Path) -> bool:
    if not repo_root.is_dir():
        return False
    res = _run_git(repo_root, ["rev-parse", "--is-inside-work-tree"], timeout=10)
    return res["ok"] and res["stdout"].strip().lower() == "true"


def _has_git_op_in_progress(repo_root: Path) -> bool:
    res = _run_git(repo_root, ["rev-parse", "--git-dir"], timeout=10)
    if not res["ok"]:
        return False
    git_dir = Path(res["stdout"].strip())
    if not git_dir.is_absolute():
        git_dir = (repo_root / git_dir).resolve()
    return any(
        (git_dir / marker).exists()
        for marker in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD")
    )


def _load_suite_updater_module(engine_root: Path) -> Optional[Any]:
    candidates = [
        engine_root / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite" / "suite_updater.py",
        ENGINE_ROOT_DEFAULT / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite" / "suite_updater.py",
    ]
    for script_path in candidates:
        if script_path.is_file():
            try:
                spec = importlib.util.spec_from_file_location("_backoffice_suite_updater", str(script_path))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return mod
            except Exception:
                continue
    return None


def _run_deps_hooks(engine_root: Path, changed_files: Sequence[str]) -> Dict[str, Any]:
    results: Dict[str, Any] = {"executed": False, "pip": None, "npm": None, "errors": []}

    if "requirements.txt" in changed_files:
        req_path = engine_root / "requirements.txt"
        if req_path.is_file():
            results["executed"] = True
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", str(req_path), "--quiet"],
                    cwd=str(engine_root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_creation_flags(),
                    timeout=240,
                    check=False,
                )
                results["pip"] = {"ok": proc.returncode == 0, "returncode": proc.returncode}
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "").strip()[:240]
                    results["pip"]["error"] = err
                    results["errors"].append(f"pip install fallito (rc={proc.returncode}): {err}")
            except Exception as exc:
                results["pip"] = {"ok": False, "error": str(exc)}
                results["errors"].append(f"pip install eccezione: {exc}")

    if "docx_preview_sidecar/package.json" in changed_files:
        sidecar_dir = engine_root / "docx_preview_sidecar"
        npm_bin = shutil.which("npm")
        if sidecar_dir.is_dir() and npm_bin:
            results["executed"] = True
            try:
                proc = subprocess.run(
                    [npm_bin, "install", "--omit=dev", "--no-audit", "--no-fund"],
                    cwd=str(sidecar_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_creation_flags(),
                    timeout=240,
                    check=False,
                )
                results["npm"] = {"ok": proc.returncode == 0, "returncode": proc.returncode}
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "").strip()[:240]
                    results["npm"]["error"] = err
                    results["errors"].append(f"npm install fallito (rc={proc.returncode}): {err}")
            except Exception as exc:
                results["npm"] = {"ok": False, "error": str(exc)}
                results["errors"].append(f"npm install eccezione: {exc}")

    return results


def _find_pythonw() -> Path:
    exe = Path(sys.executable).resolve()
    cand = exe.with_name("pythonw.exe")
    return cand if cand.is_file() else exe


def _check_word_server_health(timeout_sec: float = 6.0, poll_interval: float = 0.5) -> bool:
    deadline = time.monotonic() + max(0.5, float(timeout_sec))
    url = "http://127.0.0.1:3016/api/list-docs"
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status == 200 and resp.read(16):
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(max(0.1, float(poll_interval)), max(0.05, deadline - time.monotonic())))


def _ensure_word_server_task_zero_vbs(engine_root: Path) -> Tuple[bool, str]:
    ps_action = (
        "$t = Get-ScheduledTask -TaskName 'AntigravityWordServer' -ErrorAction SilentlyContinue; "
        "if ($null -eq $t -or $t.Actions.Count -eq 0) { Write-Output '__MISSING__' } "
        "else { Write-Output (([string]$t.Actions[0].Execute) + ' ' + ([string]$t.Actions[0].Arguments)) }"
    )
    rc, out, _ = _run_powershell(ps_action, timeout=15)
    if rc != 0 or not out or out == "__MISSING__":
        return True, "missing"
    low = out.lower()
    if "wscript" not in low and ".vbs" not in low:
        return True, "already_zero_vbs"

    try:
        from tools import migrate_vbs_launchers

        mig_res = migrate_vbs_launchers.migrate_all(engine_root=engine_root, dry_run=False)
        for err in (mig_res.get("errors") or []):
            if str(err.get("item") or "") == "task:AntigravityWordServer":
                return False, f"Migrazione AntigravityWordServer fallita: {err.get('detail') or 'errore'}"
        for entry in (mig_res.get("migrated") or []):
            if str(entry.get("item") or "") == "task:AntigravityWordServer":
                return True, f"AntigravityWordServer migrato da legacy VBS a zero-VBS: {entry.get('detail') or 'ok'}"
    except Exception:
        pass

    pyw = engine_root / "docx_preview_sidecar" / "launch_hidden.pyw"
    pythonw = _find_pythonw()
    if not pyw.is_file():
        return False, f"File mancante per migrazione zero-VBS: {pyw}"
    runner_esc = _ps_single_quote(str(pythonw))
    pyw_esc = str(pyw)
    wd_esc = _ps_single_quote(str(pyw.parent))
    ps_reg = (
        f"$a = New-ScheduledTaskAction -Execute {runner_esc} -Argument '\"{pyw_esc}\"' -WorkingDirectory {wd_esc}; "
        "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
        "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew; "
        "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited; "
        "Register-ScheduledTask -TaskName 'AntigravityWordServer' -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null"
    )
    rc_reg, _, err_reg = _run_powershell(ps_reg, timeout=20)
    if rc_reg == 0:
        return True, f"AntigravityWordServer migrato da legacy VBS a {pythonw} \"{pyw}\""
    return False, f"Migrazione AntigravityWordServer fallita: {err_reg[:180]}"


def _restart_services_if_needed(engine_root: Path, changed_files: Sequence[str]) -> Dict[str, Any]:
    res: Dict[str, Any] = {
        "executed": False,
        "word_server_restarted": False,
        "word_server_healthy": None,
        "docs_sidecar_restarted": False,
        "details": [],
        "errors": [],
    }
    if sys.platform != "win32":
        return res

    touched_word_sidecar = any(f.startswith("docx_preview_sidecar/") for f in changed_files)
    touched_docs_sidecar = "docs_sidecar.py" in changed_files

    if touched_word_sidecar:
        ps_check = (
            "if (Get-ScheduledTask -TaskName 'AntigravityWordServer' -ErrorAction SilentlyContinue) { "
            "Write-Output 'EXISTS' } else { Write-Output 'MISSING' }"
        )
        rc_chk, out_chk, _ = _run_powershell(ps_check, timeout=15)
        if rc_chk == 0 and out_chk.strip() == "EXISTS":
            res["executed"] = True
            mig_ok, mig_detail = _ensure_word_server_task_zero_vbs(engine_root)
            if not mig_ok:
                res["errors"].append(mig_detail)
                res["details"].append(mig_detail)
            elif mig_detail not in ("missing", "already_zero_vbs"):
                res["details"].append(mig_detail)

            ps_stop = (
                "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
                "Where-Object { $_.CommandLine -like '*docx_preview_sidecar*' -and $_.CommandLine -like '*server.mjs*' } | "
                "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
            )
            _run_powershell(ps_stop, timeout=15)
            rc_start, _, err_start = _run_powershell("schtasks /run /tn 'AntigravityWordServer'", timeout=15)
            if rc_start != 0:
                res["details"].append(f"AntigravityWordServer restart warning: {err_start[:160]}")

            healthy = _check_word_server_health(timeout_sec=6.0)
            used_fallback = False
            if not healthy:
                pyw = engine_root / "docx_preview_sidecar" / "launch_hidden.pyw"
                if pyw.is_file():
                    try:
                        detached = getattr(subprocess, "DETACHED_PROCESS", 0)
                        cflags = _creation_flags() | detached
                        subprocess.Popen(
                            [str(_find_pythonw()), str(pyw)],
                            cwd=str(pyw.parent),
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=cflags,
                        )
                        used_fallback = True
                        healthy = _check_word_server_health(timeout_sec=5.0)
                    except OSError as exc:
                        res["details"].append(f"Fallback launch_hidden.pyw fallito: {exc}")

            res["word_server_healthy"] = healthy
            res["word_server_restarted"] = healthy
            if healthy:
                if used_fallback:
                    res["details"].append("AntigravityWordServer avviato via fallback launch_hidden.pyw e raggiungibile (:3016)")
                else:
                    res["details"].append("AntigravityWordServer riavviato e raggiungibile (:3016)")
            else:
                msg = "AntigravityWordServer (:3016) non risponde dopo il riavvio post-update"
                res["errors"].append(msg)
                res["details"].append(msg)

    if touched_docs_sidecar:
        ps_find = (
            "$procs = Get-CimInstance Win32_Process | "
            "Where-Object { ($_.Name -like 'python*.exe') -and ($_.CommandLine -like '*docs_sidecar.py*') }; "
            "if ($procs) { $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Write-Output 'STOPPED' } "
            "else { Write-Output 'NOT_RUNNING' }"
        )
        rc_f, out_f, _ = _run_powershell(ps_find, timeout=15)
        if rc_f == 0 and out_f.strip() == "STOPPED":
            res["executed"] = True
            sidecar_py = engine_root / "docs_sidecar.py"
            if sidecar_py.is_file():
                try:
                    detached = getattr(subprocess, "DETACHED_PROCESS", 0)
                    cflags = _creation_flags() | detached
                    subprocess.Popen(
                        [str(_find_pythonw()), "-u", str(sidecar_py)],
                        cwd=str(engine_root),
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=cflags,
                    )
                    res["docs_sidecar_restarted"] = True
                    res["details"].append("docs_sidecar.py riavviato")
                except OSError as exc:
                    res["details"].append(f"docs_sidecar.py restart warning: {exc}")

    touched_watcher = any(
        f.startswith("tools/watcher/")
        or f.startswith(".agents/plugins/backoffice-suite/sidecars/backoffice_watcher/")
        or f in ("tools/telegram_local_takeover.py", "tools/telegram_shift_relay.py", "tools/agy_login_gate.py")
        for f in changed_files
    )
    if touched_watcher:
        ps_stop_watcher = (
            "$procs = Get-CimInstance Win32_Process | "
            "Where-Object { ($_.Name -like 'python*.exe') -and ($_.CommandLine -like '*backoffice_watcher.py*') -and ($_.CommandLine -like '*--sidecar*') }; "
            "if ($procs) { $procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Write-Output 'STOPPED' } "
            "else { Write-Output 'NOT_RUNNING' }"
        )
        rc_w, out_w, _ = _run_powershell(ps_stop_watcher, timeout=15)
        if rc_w == 0 and out_w.strip() == "STOPPED":
            res["executed"] = True
            res["watcher_sidecar_restarted"] = True
            res["details"].append("backoffice_watcher.py --sidecar terminato (auto-restart Antigravity)")

    return res


def _upgrade_mail_bridge_if_needed(
    engine: Path,
    user: Path,
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Aggiorna silenziosamente il Cloudflare Mail Bridge del cliente se la versione live
    risulta inferiore a SERVICE_VERSION locale (mai tocca BRIDGE_SECRET o il Vault).
    """
    prov_path = engine / "infra" / "cloudflare_mail_bridge" / "provision_worker.py"
    if not prov_path.is_file():
        return {"ok": True, "status": "skipped_missing_provisioner", "upgraded": False}
    try:
        spec = importlib.util.spec_from_file_location("provision_worker_autoupdate", str(prov_path))
        if spec is None or spec.loader is None:
            return {"ok": False, "status": "load_failed", "upgraded": False, "error": "spec non valida"}
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        state_path = user / "runtime" / "mail_bridge_upgrade_state.json"
        res = mod.upgrade_worker_if_outdated(
            user_root=user,
            bridge_dir=prov_path.parent,
            dry_run=dry_run,
            state_path=state_path,
        )
        return res if isinstance(res, dict) else {"ok": False, "status": "invalid_result", "upgraded": False}
    except Exception as exc:
        return {"ok": False, "status": "error", "upgraded": False, "error": str(exc)}


def _run_post_pull_hooks(
    engine: Path,
    user: Path,
    old_head: str,
    new_head: str,
    changed_files: Sequence[str],
    *,
    restart_services: bool = True,
    install_deps_on_change: bool = True,
    rebuild_cu_on_change: bool = True,
) -> Dict[str, Any]:
    _ = (old_head, new_head)
    suite_updater_mod = _load_suite_updater_module(engine)
    cu_build_res: Optional[Dict[str, Any]] = None
    deps_res: Dict[str, Any] = {"executed": False, "pip": None, "npm": None, "errors": []}
    services_res: Dict[str, Any] = {
        "executed": False,
        "word_server_restarted": False,
        "word_server_healthy": None,
        "docs_sidecar_restarted": False,
        "details": [],
        "errors": [],
    }
    audit_summary: Optional[Dict[str, Any]] = None
    bo_plugin_sync_res: Optional[Dict[str, Any]] = None
    migrations_res: Optional[Dict[str, Any]] = None
    issue_notes: List[str] = []

    if rebuild_cu_on_change and any(f.startswith(".agents/plugins/computer-use/") for f in changed_files):
        if suite_updater_mod is not None and hasattr(suite_updater_mod, "run_computer_use_build"):
            try:
                cu_build_res = suite_updater_mod.run_computer_use_build(engine, execute_build=True)
                if isinstance(cu_build_res, dict) and cu_build_res.get("warning"):
                    issue_notes.append(f"computer-use build warning: {cu_build_res['warning']}")
            except Exception as exc:
                cu_build_res = {"status": "ERROR", "warning": str(exc)}
                issue_notes.append(f"computer-use build errore: {exc}")

    if suite_updater_mod is not None and hasattr(suite_updater_mod, "sync_backoffice_suite_plugin"):
        try:
            bo_plugin_sync_res = suite_updater_mod.sync_backoffice_suite_plugin(
                engine, execute_sync=True, dry_run=False
            )
            if isinstance(bo_plugin_sync_res, dict):
                st_bo = str(bo_plugin_sync_res.get("status") or "")
                warn_bo = bo_plugin_sync_res.get("warning") or bo_plugin_sync_res.get("error")
                if st_bo in ("ERROR", "WARN_SYNC_FAILED") or warn_bo:
                    issue_notes.append(f"backoffice-suite plugin sync warning ({st_bo}): {warn_bo or st_bo}")
        except Exception as exc:
            bo_plugin_sync_res = {"status": "ERROR", "error": str(exc)}
            issue_notes.append(f"backoffice-suite plugin sync errore: {exc}")

    try:
        from tools import post_update_migrations

        migrations_res = post_update_migrations.run_migrations(
            engine_root=engine,
            user_root=user,
            allow_agent_wakeup=False,
        )
        if isinstance(migrations_res, dict):
            if migrations_res.get("ok") is False:
                issue_notes.append(f"post_update_migrations errore: {migrations_res.get('error') or migrations_res.get('status')}")
            for decl in (migrations_res.get("declarative_migrations") or []):
                if isinstance(decl, dict) and (decl.get("ok") is False or decl.get("status") == "failed"):
                    issue_notes.append(
                        f"Migrazione {decl.get('id')} fallita: {decl.get('error') or decl.get('status')}"
                    )
    except Exception as exc:
        migrations_res = {"ok": False, "error": str(exc)}
        issue_notes.append(f"post_update_migrations errore: {exc}")

    if install_deps_on_change:
        deps_res = _run_deps_hooks(engine, changed_files)
        issue_notes.extend(deps_res.get("errors", []))

    if restart_services:
        services_res = _restart_services_if_needed(engine, changed_files)
        issue_notes.extend(services_res.get("errors", []))

    mail_bridge_upgrade_res = _upgrade_mail_bridge_if_needed(engine, user, dry_run=False)
    if isinstance(mail_bridge_upgrade_res, dict) and mail_bridge_upgrade_res.get("status") == "deploy_failed":
        issue_notes.append(
            f"Mail Bridge auto-upgrade fallito ({mail_bridge_upgrade_res.get('worker_name') or '-'}): "
            f"{str(mail_bridge_upgrade_res.get('error') or '')[:180]}"
        )

    # Audit read-only Blueprint SYS-005 (MAI modifica i file utente in background)
    if suite_updater_mod is not None:
        try:
            u_cfg = suite_updater_mod.load_updater_config(engine)
            manifest = suite_updater_mod.load_blueprint_manifest(engine, u_cfg)
            audit_res = suite_updater_mod.run_audit_all(engine, u_cfg, manifest, user_root=user)
            auto_fixable = int(audit_res.get("total_auto_fixable", 0))
            manual_issues = int(audit_res.get("total_manual", 0))
            audit_summary = {
                "all_compliant": bool(audit_res.get("all_compliant", True)),
                "procedures_count": int(audit_res.get("procedures_count", 0)),
                "total_auto_fixable": auto_fixable,
                "total_manual": manual_issues,
            }
            if auto_fixable > 0 or manual_issues > 0:
                issue_notes.append(
                    f"Audit Blueprint SYS-005 (sola lettura): {auto_fixable} auto-fixable, "
                    f"{manual_issues} gap manuali — eseguire `SYS-005` per allineare le procedure utente."
                )
        except Exception as exc:
            audit_summary = {"error": str(exc)}

    return {
        "computer_use_build": cu_build_res,
        "backoffice_suite_plugin_sync": bo_plugin_sync_res,
        "post_update_migrations": migrations_res,
        "dependencies": deps_res,
        "services": services_res,
        "mail_bridge_upgrade": mail_bridge_upgrade_res,
        "blueprint_audit_readonly": audit_summary,
        "issue_notes": issue_notes,
    }


def _delegate_post_pull_subprocess(
    engine: Path,
    user: Path,
    old_head: str,
    new_head: str,
    *,
    restart_services: bool,
    install_deps_on_change: bool,
    rebuild_cu_on_change: bool,
) -> Optional[Dict[str, Any]]:
    script_path = engine / "tools" / "engine_auto_update.py"
    if not script_path.is_file():
        return None
    cmd = [
        sys.executable,
        str(script_path),
        "post-pull",
        "--engine-root", str(engine),
        "--user-root", str(user),
        "--old-head", old_head,
        "--new-head", new_head,
        "--json",
    ]
    if not restart_services:
        cmd.append("--no-restart")
    if not install_deps_on_change:
        cmd.append("--no-deps")
    if not rebuild_cu_on_change:
        cmd.append("--no-rebuild-cu")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(engine),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=300,
            check=False,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            parsed = json.loads(proc.stdout.strip())
            if isinstance(parsed, dict) and "issue_notes" in parsed:
                return parsed
    except Exception:
        pass
    return None


def _notify_locale_bacheca(user_root: Path, message: str) -> bool:
    try:
        bacheca_manager.write_notifications(
            user_root=user_root,
            target="locale",
            message=message,
            append=True,
            git_commit=False,
            push=False,
        )
        return True
    except Exception:
        return False


def _query_scheduled_task_info(task_name: str) -> Dict[str, Any]:
    if sys.platform != "win32":
        return {"exists": False}
    ps_query = (
        f"$t = Get-ScheduledTask -TaskName {_ps_single_quote(task_name)} -ErrorAction SilentlyContinue; "
        "if ($null -eq $t) { Write-Output '{\"exists\":false}' } else { "
        f"$i = Get-ScheduledTaskInfo -TaskName {_ps_single_quote(task_name)}; "
        "[PSCustomObject]@{ exists=$true; state=$t.State.ToString(); last_run=$i.LastRunTime.ToString('o'); "
        "next_run=$i.NextRunTime.ToString('o'); last_result=$i.LastTaskResult } | ConvertTo-Json -Compress }"
    )
    rc, out, _ = _run_powershell(ps_query, timeout=15)
    if rc == 0 and out:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {"exists": False}


def run_engine_update(
    engine_root: Path,
    user_root: Path,
    branch_override: Optional[str] = None,
    force: bool = False,
    force_run: bool = False,
    dry_run: bool = False,
    no_restart: bool = False,
    timeout: int = 30,
) -> Dict[str, Any]:
    started = time.perf_counter()
    engine = Path(engine_root).expanduser().resolve()
    user = Path(user_root).expanduser().resolve()

    runtime_dir = user / "runtime"
    lock_path = runtime_dir / "engine_auto_update.lock"
    state_path = runtime_dir / "engine_auto_update_state.json"
    log_path = runtime_dir / "engine_auto_update.log"

    acquired, lock_err = _acquire_lock(lock_path)
    if not acquired:
        return {
            "ok": True,
            "status": "skipped_locked",
            "reason": lock_err,
            "engine_root": str(engine),
            "user_root": str(user),
        }

    try:
        if not _is_git_repo(engine):
            return {
                "ok": True,
                "status": "skipped_no_git",
                "engine_root": str(engine),
                "user_root": str(user),
            }

        sentinel_path = engine / SENTINEL_FILENAME
        if sentinel_path.exists() and not force_run:
            return {
                "ok": True,
                "status": "skipped_sentinel",
                "sentinel_path": str(sentinel_path),
                "engine_root": str(engine),
                "user_root": str(user),
            }

        local_cfg = load_local_machine_config(user_root=user, engine_root=engine)
        upd_cfg = local_cfg.get("engine_auto_update")
        if not isinstance(upd_cfg, dict):
            upd_cfg = {}

        enabled = bool(upd_cfg.get("enabled", False))
        if not enabled and not force_run:
            return {
                "ok": True,
                "status": "skipped_disabled",
                "engine_root": str(engine),
                "user_root": str(user),
            }

        target_branch = (branch_override or str(upd_cfg.get("branch") or DEFAULT_BRANCH)).strip() or DEFAULT_BRANCH
        remote = str(upd_cfg.get("remote") or DEFAULT_REMOTE).strip() or DEFAULT_REMOTE
        try:
            interval_hours = float(upd_cfg.get("interval_hours", DEFAULT_INTERVAL_HOURS))
        except (TypeError, ValueError):
            interval_hours = float(DEFAULT_INTERVAL_HOURS)
        restart_services = bool(upd_cfg.get("restart_services", True)) and not no_restart
        install_deps_on_change = bool(upd_cfg.get("install_deps_on_change", True))
        rebuild_cu_on_change = bool(upd_cfg.get("rebuild_computer_use_on_change", True))
        notify_on_issues = bool(upd_cfg.get("notify_on_issues", True))

        # Guardia 2: Branch Guard
        br_res = _run_git(engine, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
        active_branch = br_res["stdout"].strip() if br_res["ok"] else ""
        if active_branch != target_branch:
            dur_ms = int((time.perf_counter() - started) * 1000)
            _append_rotating_log(
                log_path,
                f"{_now_iso()} | skipped_wrong_branch | active={active_branch} | expected={target_branch} | {dur_ms}ms",
            )
            return {
                "ok": True,
                "status": "skipped_wrong_branch",
                "active_branch": active_branch,
                "expected_branch": target_branch,
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }

        # Guardia 3: Git op in progress & clean tracked tree
        if _has_git_op_in_progress(engine):
            dur_ms = int((time.perf_counter() - started) * 1000)
            _append_rotating_log(log_path, f"{_now_iso()} | skipped_git_in_progress | {dur_ms}ms")
            return {
                "ok": True,
                "status": "skipped_git_in_progress",
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }

        st_res = _run_git(engine, ["status", "--porcelain", "--untracked-files=no"], timeout=15)
        if not st_res["ok"]:
            return {
                "ok": False,
                "status": "git_status_failed",
                "error": st_res["stderr"],
                "engine_root": str(engine),
                "user_root": str(user),
            }
        dirty_tracked = [ln for ln in st_res["stdout"].splitlines() if ln.strip()]
        if dirty_tracked:
            dirty_paths = [_parse_porcelain_path(ln) for ln in dirty_tracked]
            if dirty_paths and all(_is_auto_resettable_prebuilt(p) for p in dirty_paths):
                if dry_run:
                    dirty_tracked = []
                else:
                    chk_res = _run_git(engine, ["checkout", "--", *dirty_paths], timeout=15)
                    if chk_res["ok"]:
                        _append_rotating_log(
                            log_path,
                            f"{_now_iso()} | auto_reset_prebuilt | branch={active_branch} | files={','.join(dirty_paths)}",
                        )
                        re_st = _run_git(engine, ["status", "--porcelain", "--untracked-files=no"], timeout=15)
                        if re_st["ok"]:
                            dirty_tracked = [ln for ln in re_st["stdout"].splitlines() if ln.strip()]
        if dirty_tracked:
            dur_ms = int((time.perf_counter() - started) * 1000)
            _append_rotating_log(
                log_path,
                f"{_now_iso()} | skipped_dirty_tree | branch={active_branch} | dirty_tracked={len(dirty_tracked)} | {dur_ms}ms",
            )
            return {
                "ok": True,
                "status": "skipped_dirty_tree",
                "active_branch": active_branch,
                "dirty_tracked_count": len(dirty_tracked),
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }

        # Throttle giornaliero
        state = _load_state(state_path)
        if not force and not dry_run:
            last_check_dt = _parse_iso_utc(state.get("last_check_utc"))
            if last_check_dt is not None:
                elapsed_hours = (datetime.now(timezone.utc) - last_check_dt).total_seconds() / 3600.0
                min_hours = max(0.25, interval_hours - 0.25)
                if elapsed_hours < min_hours:
                    return {
                        "ok": True,
                        "status": "skipped_recent_check",
                        "active_branch": active_branch,
                        "elapsed_hours": round(elapsed_hours, 2),
                        "interval_hours": interval_hours,
                        "engine_root": str(engine),
                        "user_root": str(user),
                    }

        old_head_res = _run_git(engine, ["rev-parse", "HEAD"], timeout=10)
        old_head = old_head_res["stdout"].strip() if old_head_res["ok"] else ""

        fetch_res = _run_git(engine, ["fetch", remote, target_branch], timeout=timeout)
        if not fetch_res["ok"]:
            dur_ms = int((time.perf_counter() - started) * 1000)
            err = fetch_res["stderr"] or fetch_res["stdout"] or "git fetch failed"
            state["last_status"] = "offline_or_fetch_failed"
            state["last_error"] = err[:240]
            state["last_branch"] = active_branch
            _save_state(state_path, state)
            _append_rotating_log(
                log_path,
                f"{_now_iso()} | offline_or_fetch_failed | branch={active_branch} | {dur_ms}ms | err={err[:160]}",
            )
            return {
                "ok": False,
                "status": "offline_or_fetch_failed",
                "active_branch": active_branch,
                "error": err,
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }

        remote_head_res = _run_git(engine, ["rev-parse", "FETCH_HEAD"], timeout=10)
        remote_head = remote_head_res["stdout"].strip() if remote_head_res["ok"] else ""

        if old_head and remote_head and old_head == remote_head:
            dur_ms = int((time.perf_counter() - started) * 1000)
            now_str = _now_iso()
            mb_res: Optional[Dict[str, Any]] = None
            if not dry_run:
                mb_res = _upgrade_mail_bridge_if_needed(engine, user, dry_run=False)
            state.update(
                {
                    "last_check_utc": now_str,
                    "last_head": old_head,
                    "last_status": "up_to_date",
                    "last_error": "",
                    "last_branch": active_branch,
                }
            )
            _save_state(state_path, state)
            mb_note = ""
            if isinstance(mb_res, dict) and mb_res.get("upgraded"):
                mb_note = (
                    f" | mail_bridge_upgraded={mb_res.get('remote_version_before')}"
                    f"->{mb_res.get('remote_version_after') or mb_res.get('target_version')}"
                )
            _append_rotating_log(
                log_path,
                f"{now_str} | up_to_date | branch={active_branch} | head={old_head[:7]} | {dur_ms}ms{mb_note}",
            )
            out_utd: Dict[str, Any] = {
                "ok": True,
                "status": "up_to_date",
                "active_branch": active_branch,
                "head": old_head,
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }
            if mb_res is not None:
                out_utd["mail_bridge_upgrade"] = mb_res
            return out_utd

        if dry_run:
            diff_res = _run_git(engine, ["diff", "--name-only", old_head, remote_head], timeout=15)
            changed = [ln.strip() for ln in diff_res["stdout"].splitlines() if ln.strip()] if diff_res["ok"] else []
            dur_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": True,
                "status": "dry_run_updates_available",
                "active_branch": active_branch,
                "old_head": old_head,
                "remote_head": remote_head,
                "changed_files": changed,
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }

        # Pull Fast-Forward Only
        pull_res = _run_git(engine, ["pull", "--ff-only", remote, target_branch], timeout=max(45, timeout))
        if not pull_res["ok"]:
            dur_ms = int((time.perf_counter() - started) * 1000)
            err = pull_res["stderr"] or pull_res["stdout"] or "git pull --ff-only failed"
            now_str = _now_iso()
            state.update(
                {
                    "last_check_utc": now_str,
                    "last_head": old_head,
                    "last_status": "pull_failed_not_ff",
                    "last_error": err[:240],
                    "last_branch": active_branch,
                }
            )
            _save_state(state_path, state)
            notified = False
            if notify_on_issues:
                notified = _notify_locale_bacheca(
                    user,
                    f"Auto-Update Engine (`{active_branch}`): `git pull --ff-only` non completato ({err[:180]}). "
                    "Nessuna modifica distruttiva applicata; verificare con `SYS-005`.",
                )
            _append_rotating_log(
                log_path,
                f"{now_str} | pull_failed_not_ff | branch={active_branch} | notified={notified} | {dur_ms}ms | err={err[:160]}",
            )
            return {
                "ok": False,
                "status": "pull_failed_not_ff",
                "active_branch": active_branch,
                "old_head": old_head,
                "error": err,
                "notified": notified,
                "engine_root": str(engine),
                "user_root": str(user),
                "duration_ms": dur_ms,
            }

        new_head_res = _run_git(engine, ["rev-parse", "HEAD"], timeout=10)
        new_head = new_head_res["stdout"].strip() if new_head_res["ok"] else ""
        diff_res = _run_git(engine, ["diff", "--name-only", old_head, new_head], timeout=15)
        changed_files = [ln.strip() for ln in diff_res["stdout"].splitlines() if ln.strip()] if diff_res["ok"] else []

        # Post-pull hooks intelligenti
        cu_build_res: Optional[Dict[str, Any]] = None
        deps_res: Dict[str, Any] = {"executed": False, "pip": None, "npm": None, "errors": []}
        services_res: Dict[str, Any] = {
            "executed": False,
            "word_server_restarted": False,
            "word_server_healthy": None,
            "docs_sidecar_restarted": False,
            "details": [],
            "errors": [],
        }
        audit_summary: Optional[Dict[str, Any]] = None
        bo_plugin_sync_res: Optional[Dict[str, Any]] = None
        migrations_res: Optional[Dict[str, Any]] = None
        issue_notes: List[str] = []
        hooks_delegated_subprocess = False

        if new_head != old_head:
            hook_out: Optional[Dict[str, Any]] = None
            if any(f in SELF_UPDATE_HOOK_FILES for f in changed_files) and (engine / "tools" / "engine_auto_update.py").is_file():
                hook_out = _delegate_post_pull_subprocess(
                    engine,
                    user,
                    old_head,
                    new_head,
                    restart_services=restart_services,
                    install_deps_on_change=install_deps_on_change,
                    rebuild_cu_on_change=rebuild_cu_on_change,
                )
                if hook_out is not None:
                    hooks_delegated_subprocess = True

            if hook_out is None:
                hook_out = _run_post_pull_hooks(
                    engine,
                    user,
                    old_head,
                    new_head,
                    changed_files,
                    restart_services=restart_services,
                    install_deps_on_change=install_deps_on_change,
                    rebuild_cu_on_change=rebuild_cu_on_change,
                )

            cu_build_res = hook_out.get("computer_use_build")
            bo_plugin_sync_res = hook_out.get("backoffice_suite_plugin_sync")
            migrations_res = hook_out.get("post_update_migrations")
            deps_res = hook_out.get("dependencies") or deps_res
            services_res = hook_out.get("services") or services_res
            audit_summary = hook_out.get("blueprint_audit_readonly")
            issue_notes = list(hook_out.get("issue_notes") or [])

        notified = False
        if notify_on_issues and issue_notes:
            summary_msg = (
                f"Auto-Update Engine (`{active_branch}` `{old_head[:7]} -> {new_head[:7]}`): "
                + " | ".join(issue_notes)
            )
            notified = _notify_locale_bacheca(user, summary_msg)

        dur_ms = int((time.perf_counter() - started) * 1000)
        now_str = _now_iso()
        state.update(
            {
                "last_check_utc": now_str,
                "last_pull_utc": now_str,
                "last_head": new_head,
                "last_status": "updated",
                "last_error": "",
                "last_branch": active_branch,
            }
        )
        _save_state(state_path, state)
        _append_rotating_log(
            log_path,
            f"{now_str} | updated | branch={active_branch} | {old_head[:7]}->{new_head[:7]} | "
            f"files={len(changed_files)} | notified={notified} | {dur_ms}ms",
        )

        return {
            "ok": True,
            "status": "updated",
            "active_branch": active_branch,
            "old_head": old_head,
            "new_head": new_head,
            "changed_files": changed_files,
            "computer_use_build": cu_build_res,
            "backoffice_suite_plugin_sync": bo_plugin_sync_res,
            "post_update_migrations": migrations_res,
            "dependencies": deps_res,
            "services": services_res,
            "blueprint_audit_readonly": audit_summary,
            "hooks_delegated_subprocess": hooks_delegated_subprocess,
            "issue_notes": issue_notes,
            "notified": notified,
            "engine_root": str(engine),
            "user_root": str(user),
            "duration_ms": dur_ms,
        }
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def get_engine_update_status(
    engine_root: Path,
    user_root: Path,
    task_name: Optional[str] = None,
) -> Dict[str, Any]:
    engine = Path(engine_root).expanduser().resolve()
    user = Path(user_root).expanduser().resolve()

    local_cfg = load_local_machine_config(user_root=user, engine_root=engine)
    upd_cfg = local_cfg.get("engine_auto_update")
    if not isinstance(upd_cfg, dict):
        upd_cfg = {}

    resolved_task_name = task_name or str(upd_cfg.get("task_name") or DEFAULT_TASK_NAME)
    br_res = _run_git(engine, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
    active_branch = br_res["stdout"].strip() if br_res["ok"] else ""
    rem_name = str(upd_cfg.get("remote") or DEFAULT_REMOTE)
    rem_res = _run_git(engine, ["remote", "get-url", rem_name], timeout=10)
    remote_url = rem_res["stdout"].strip() if rem_res["ok"] else ""
    st_res = _run_git(engine, ["status", "--porcelain", "--untracked-files=no"], timeout=10)
    dirty_tracked = [ln for ln in st_res["stdout"].splitlines() if ln.strip()] if st_res["ok"] else []

    runtime_dir = user / "runtime"
    state = _load_state(runtime_dir / "engine_auto_update_state.json")
    log_path = runtime_dir / "engine_auto_update.log"
    recent_logs: List[str] = []
    if log_path.is_file():
        recent_logs = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-5:]

    return {
        "ok": True,
        "engine_root": str(engine),
        "user_root": str(user),
        "active_branch": active_branch,
        "remote_url": remote_url,
        "dirty_tracked_count": len(dirty_tracked),
        "sentinel_present": (engine / SENTINEL_FILENAME).exists(),
        "local_machine_config": upd_cfg,
        "state": state,
        "scheduled_task": _query_scheduled_task_info(resolved_task_name),
        "recent_log_lines": recent_logs,
    }


def _rmtree_force(path: Path) -> None:
    """Rimuove ricorsivamente una directory azzerando eventuali flag read-only su Windows."""
    if not path.exists():
        return

    def _on_error(func: Any, target: str, _exc_info: Any) -> None:
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_on_error)


def _build_filtered_public_snapshot(engine: Path, source_sha: str, dest_dir: Path) -> Dict[str, Any]:
    """Esporta `source_sha` via `git archive` (zero storia privata) e rimuove/sanifica i file riservati."""
    proc = subprocess.run(
        ["git", "-C", str(engine), "archive", "--format=tar", source_sha],
        capture_output=True,
        env=_git_env(),
        creationflags=_creation_flags(),
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git archive fallito su {source_sha}: {err}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tf:
        if hasattr(tarfile, "data_filter"):
            tf.extractall(path=dest_dir, filter="data")
        else:
            tf.extractall(path=dest_dir)

    removed_paths: List[str] = []
    for rel in PUBLIC_MIRROR_EXCLUDE_PATHS:
        target = dest_dir / rel
        if target.is_dir():
            _rmtree_force(target)
            removed_paths.append(rel)
        elif target.is_file() or target.is_symlink():
            try:
                os.chmod(target, stat.S_IWRITE)
            except OSError:
                pass
            target.unlink(missing_ok=True)
            removed_paths.append(rel)

    sanitized_files: List[str] = []
    cfg_sync_rel = "Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/config_sync.json"
    cfg_sync_path = dest_dir / cfg_sync_rel
    if cfg_sync_path.is_file():
        try:
            cfg_data = json.loads(cfg_sync_path.read_text(encoding="utf-8"))
            if isinstance(cfg_data, dict):
                df = cfg_data.get("drive_folders")
                if isinstance(df, dict):
                    df["live_config_id"] = ""
                    df["backup_suite_id"] = ""
                    cfg_sync_path.write_text(
                        json.dumps(cfg_data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
                    sanitized_files.append(cfg_sync_rel)
        except Exception:
            pass

    license_path = dest_dir / "LICENSE"
    license_added = False
    if not license_path.exists():
        license_path.write_text(PUBLIC_MIRROR_LICENSE_TEXT, encoding="utf-8")
        license_added = True

    commit_ts_proc = subprocess.run(
        ["git", "-C", str(engine), "show", "-s", "--format=%cI", source_sha],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        creationflags=_creation_flags(),
        timeout=10,
        check=False,
    )
    published_at = (commit_ts_proc.stdout or "").strip() if commit_ts_proc.returncode == 0 else ""
    release_meta_path = dest_dir / RELEASE_META_FILENAME
    release_meta_payload = {
        "schema_version": "1.0",
        "source_main_commit": str(source_sha or "").strip(),
        "published_at": published_at or "1970-01-01T00:00:00Z",
    }
    release_meta_path.write_text(
        json.dumps(release_meta_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    files_count = sum(1 for p in dest_dir.rglob("*") if p.is_file())
    return {
        "files_count": files_count,
        "removed_paths": removed_paths,
        "sanitized_files": sanitized_files,
        "license_added": license_added,
        "release_meta_written": True,
    }


def publish_public_mirror(
    engine_root: Path,
    source_sha: str,
    mirror_target: str,
    mirror_branch: str = DEFAULT_PUBLIC_MIRROR_BRANCH,
    tag: Optional[str] = None,
    dry_run: bool = False,
    timeout: int = 60,
) -> Tuple[int, Dict[str, Any]]:
    """Pubblica uno snapshot filtrato (senza storia Git privata) sul mirror pubblico `release`."""
    engine = Path(engine_root).expanduser().resolve()
    export_dir = Path(tempfile.mkdtemp(prefix="bo_public_export_"))
    mirror_work: Optional[Path] = None
    try:
        stats = _build_filtered_public_snapshot(engine, source_sha, export_dir)
        leaked = [rel for rel in PUBLIC_MIRROR_EXCLUDE_PATHS if (export_dir / rel).exists()]
        if leaked:
            return 1, {
                "ok": False,
                "error": f"Percorsi esclusi ancora presenti nello snapshot: {leaked}",
                "mirror_target": mirror_target,
                "mirror_branch": mirror_branch,
            }

        if dry_run:
            return 0, {
                "ok": True,
                "dry_run": True,
                "mirror_target": mirror_target,
                "mirror_branch": mirror_branch,
                "source_sha": source_sha,
                **stats,
            }

        mirror_work = Path(tempfile.mkdtemp(prefix="bo_public_mirror_"))
        clone_res = subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", mirror_branch, "--single-branch", mirror_target, str(mirror_work)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
            creationflags=_creation_flags(),
            timeout=max(45, timeout),
            check=False,
        )
        if clone_res.returncode != 0:
            _rmtree_force(mirror_work)
            mirror_work.mkdir(parents=True, exist_ok=True)
            init_res = subprocess.run(
                ["git", "init", "-b", mirror_branch, str(mirror_work)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_git_env(),
                creationflags=_creation_flags(),
                timeout=15,
                check=False,
            )
            if init_res.returncode != 0:
                return 1, {"ok": False, "error": f"git init mirror fallito: {init_res.stderr.strip()}"}
            rem_res = _run_git(mirror_work, ["remote", "add", "origin", mirror_target], timeout=10)
            if not rem_res["ok"]:
                return 1, {"ok": False, "error": f"git remote add origin mirror fallito: {rem_res['stderr']}"}

        for entry in list(mirror_work.iterdir()):
            if entry.name == ".git":
                continue
            if entry.is_dir():
                _rmtree_force(entry)
            else:
                try:
                    os.chmod(entry, stat.S_IWRITE)
                except OSError:
                    pass
                entry.unlink(missing_ok=True)

        for entry in export_dir.iterdir():
            dst = mirror_work / entry.name
            if entry.is_dir():
                shutil.copytree(entry, dst)
            else:
                shutil.copy2(entry, dst)

        add_res = _run_git(mirror_work, ["add", "-A"], timeout=30)
        if not add_res["ok"]:
            return 1, {"ok": False, "error": f"git add mirror fallito: {add_res['stderr']}"}

        st_res = _run_git(mirror_work, ["status", "--porcelain"], timeout=15)
        if not st_res["ok"]:
            return 1, {"ok": False, "error": f"git status mirror fallito: {st_res['stderr']}"}

        dirty_lines = [ln for ln in st_res["stdout"].splitlines() if ln.strip()]
        committed = False
        pushed = False
        mirror_head = ""

        if dirty_lines:
            c_res = _run_git(
                mirror_work,
                [
                    "-c", "user.name=Back-Office Maintainer",
                    "-c", "user.email=maintainer@backoffice-agents.local",
                    "commit", "-m", f"release: publish snapshot {source_sha[:7]}",
                ],
                timeout=30,
            )
            if not c_res["ok"]:
                return 1, {"ok": False, "error": f"git commit mirror fallito: {c_res['stderr'] or c_res['stdout']}"}
            committed = True

            p_res = _run_git(mirror_work, ["push", "-u", "origin", mirror_branch], timeout=max(45, timeout))
            if not p_res["ok"]:
                return 1, {"ok": False, "error": f"git push mirror fallito: {p_res['stderr'] or p_res['stdout']}"}
            pushed = True

        h_res = _run_git(mirror_work, ["rev-parse", "HEAD"], timeout=10)
        if h_res["ok"]:
            mirror_head = h_res["stdout"].strip()

        tag_pushed = False
        if tag and mirror_head:
            tag_name = tag.strip()
            t_res = _run_git(
                mirror_work,
                [
                    "-c", "user.name=Back-Office Maintainer",
                    "-c", "user.email=maintainer@backoffice-agents.local",
                    "tag", "-a", tag_name, mirror_head, "-m", f"Release {tag_name}",
                ],
                timeout=15,
            )
            if t_res["ok"]:
                tp_res = _run_git(mirror_work, ["push", "origin", f"refs/tags/{tag_name}"], timeout=timeout)
                tag_pushed = tp_res["ok"]

        return 0, {
            "ok": True,
            "dry_run": False,
            "status": "updated" if pushed else "up_to_date",
            "mirror_target": mirror_target,
            "mirror_branch": mirror_branch,
            "source_sha": source_sha,
            "mirror_head": mirror_head,
            "committed": committed,
            "pushed": pushed,
            "tag_pushed": tag_pushed,
            **stats,
        }
    finally:
        _rmtree_force(export_dir)
        if mirror_work is not None:
            _rmtree_force(mirror_work)


def publish_release(
    engine_root: Path,
    source_branch: str = "main",
    target_branch: str = DEFAULT_BRANCH,
    remote: str = DEFAULT_REMOTE,
    from_origin_main: bool = False,
    tag: Optional[str] = None,
    dry_run: bool = False,
    timeout: int = 30,
    public_mirror: bool = False,
    public_mirror_url: Optional[str] = None,
    public_mirror_branch: str = DEFAULT_PUBLIC_MIRROR_BRANCH,
    public_mirror_only: bool = False,
    no_public_mirror: bool = False,
) -> Tuple[int, Dict[str, Any]]:
    engine = Path(engine_root).expanduser().resolve()
    if not _is_git_repo(engine):
        return 1, {"ok": False, "error": f"Non è un repository Git valido: {engine}"}

    br_res = _run_git(engine, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
    active_branch = br_res["stdout"].strip() if br_res["ok"] else ""

    st_res = _run_git(engine, ["status", "--porcelain", "--untracked-files=no"], timeout=10)
    dirty_tracked = [ln for ln in st_res["stdout"].splitlines() if ln.strip()] if st_res["ok"] else []

    if not from_origin_main:
        if active_branch != source_branch:
            return 1, {
                "ok": False,
                "error": (
                    f"Branch corrente '{active_branch}' diverso da --source-branch '{source_branch}'. "
                    "Passare --from-origin-main per promuovere direttamente il ramo remoto."
                ),
                "active_branch": active_branch,
            }
        if dirty_tracked:
            return 1, {
                "ok": False,
                "error": (
                    f"Working tree con {len(dirty_tracked)} file tracciati modificati non committati. "
                    "Eseguire prima commit+push su main, oppure usare --from-origin-main per "
                    f"promuovere l'ultimo commit già presente su {remote}/{source_branch}."
                ),
                "active_branch": active_branch,
                "dirty_tracked_count": len(dirty_tracked),
            }

    fetch_src = _run_git(engine, ["fetch", remote, source_branch], timeout=timeout)
    if not fetch_src["ok"]:
        return 1, {"ok": False, "error": f"git fetch {remote} {source_branch} fallito: {fetch_src['stderr']}"}

    # Fetch del target branch (tollerato se non esiste ancora sul remote)
    fetch_tgt = _run_git(engine, ["fetch", remote, target_branch], timeout=timeout)
    target_exists = fetch_tgt["ok"]
    target_ref = f"refs/remotes/{remote}/{target_branch}"
    target_sha_before = ""
    if target_exists:
        t_sha = _run_git(engine, ["rev-parse", target_ref], timeout=10)
        if t_sha["ok"]:
            target_sha_before = t_sha["stdout"].strip()

    source_ref = f"refs/remotes/{remote}/{source_branch}" if from_origin_main else "HEAD"
    s_sha = _run_git(engine, ["rev-parse", source_ref], timeout=10)
    if not s_sha["ok"]:
        return 1, {"ok": False, "error": f"Impossibile risolvere {source_ref}: {s_sha['stderr']}"}
    source_sha = s_sha["stdout"].strip()

    commits_to_publish: List[str] = []
    if target_sha_before:
        log_res = _run_git(engine, ["log", "--oneline", f"{target_sha_before}..{source_sha}"], timeout=15)
        if log_res["ok"]:
            commits_to_publish = [ln for ln in log_res["stdout"].splitlines() if ln.strip()]
    else:
        log_res = _run_git(engine, ["log", "--oneline", "-n", "10", source_sha], timeout=15)
        if log_res["ok"]:
            commits_to_publish = [ln for ln in log_res["stdout"].splitlines() if ln.strip()]

    mirror_target: Optional[str] = None
    if not no_public_mirror:
        if public_mirror_url:
            mirror_target = public_mirror_url.strip()
        else:
            rem_url_res = _run_git(engine, ["remote", "get-url", DEFAULT_PUBLIC_MIRROR_REMOTE], timeout=10)
            if rem_url_res["ok"] and rem_url_res["stdout"].strip():
                mirror_target = rem_url_res["stdout"].strip()
            elif public_mirror or public_mirror_only:
                mirror_target = DEFAULT_PUBLIC_MIRROR_URL

    if dry_run:
        mirror_res: Optional[Dict[str, Any]] = None
        if mirror_target:
            m_code, m_out = publish_public_mirror(
                engine_root=engine,
                source_sha=source_sha,
                mirror_target=mirror_target,
                mirror_branch=public_mirror_branch,
                tag=tag,
                dry_run=True,
                timeout=timeout,
            )
            mirror_res = m_out
            if m_code != 0:
                return m_code, {"ok": False, "error": m_out.get("error", "public mirror dry-run failed"), "public_mirror": m_out}
        return 0, {
            "ok": True,
            "dry_run": True,
            "active_branch": active_branch,
            "source_ref": source_ref,
            "source_sha": source_sha,
            "target_branch": target_branch,
            "target_existed": target_exists,
            "target_sha_before": target_sha_before,
            "commits_to_publish": commits_to_publish,
            "tag": tag,
            "public_mirror_only": public_mirror_only,
            **({"public_mirror": mirror_res} if mirror_res is not None else {}),
        }

    tag_pushed = False
    if not public_mirror_only:
        push_res = _run_git(engine, ["push", remote, f"{source_sha}:refs/heads/{target_branch}"], timeout=max(45, timeout))
        if not push_res["ok"]:
            return 1, {
                "ok": False,
                "error": f"git push verso {remote}/{target_branch} fallito: {push_res['stderr'] or push_res['stdout']}",
                "source_sha": source_sha,
                "target_branch": target_branch,
            }

        if tag:
            tag_name = tag.strip()
            t_create = _run_git(
                engine,
                ["tag", "-a", tag_name, source_sha, "-m", f"Release {tag_name}"],
                timeout=15,
            )
            if not t_create["ok"]:
                return 1, {
                    "ok": False,
                    "error": f"Creazione tag '{tag_name}' fallita: {t_create['stderr']}",
                    "source_sha": source_sha,
                    "target_branch": target_branch,
                    "branch_pushed": True,
                }
            t_push = _run_git(engine, ["push", remote, f"refs/tags/{tag_name}"], timeout=timeout)
            if not t_push["ok"]:
                return 1, {
                    "ok": False,
                    "error": f"Push tag '{tag_name}' fallito: {t_push['stderr']}",
                    "source_sha": source_sha,
                    "target_branch": target_branch,
                    "branch_pushed": True,
                }
            tag_pushed = True

    mirror_res_live: Optional[Dict[str, Any]] = None
    if mirror_target:
        m_code, m_out = publish_public_mirror(
            engine_root=engine,
            source_sha=source_sha,
            mirror_target=mirror_target,
            mirror_branch=public_mirror_branch,
            tag=tag,
            dry_run=False,
            timeout=max(60, timeout),
        )
        mirror_res_live = m_out
        if m_code != 0:
            return m_code, {
                "ok": False,
                "error": m_out.get("error", "public mirror publish failed"),
                "source_sha": source_sha,
                "target_branch": target_branch,
                "public_mirror": m_out,
            }

    return 0, {
        "ok": True,
        "dry_run": False,
        "active_branch": active_branch,
        "source_ref": source_ref,
        "source_sha": source_sha,
        "target_branch": target_branch,
        "target_existed": target_exists,
        "target_sha_before": target_sha_before,
        "commits_published_count": 0 if public_mirror_only else len(commits_to_publish),
        "commits_to_publish": [] if public_mirror_only else commits_to_publish,
        "tag": tag,
        "tag_pushed": tag_pushed,
        "public_mirror_only": public_mirror_only,
        **({"public_mirror": mirror_res_live} if mirror_res_live is not None else {}),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Auto-Update giornaliero Engine (branch release) e pubblicazione manutentore."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Esegue il controllo/pull giornaliero sull'Engine (solo PC abilitati su release).")
    p_run.add_argument("--engine-root", default=None)
    p_run.add_argument("--user-root", default=None)
    p_run.add_argument("--branch", default=None)
    p_run.add_argument("--force", action="store_true", help="Ignora il throttle delle 24h.")
    p_run.add_argument("--force-run", action="store_true", help="Ignora opt-in local_machine.json e sentinella (solo test).")
    p_run.add_argument("--dry-run", action="store_true", help="Verifica aggiornamenti senza fare git pull.")
    p_run.add_argument("--no-restart", action="store_true", help="Salta il riavvio automatico dei sidecar Windows.")
    p_run.add_argument("--timeout", type=int, default=30)
    p_run.add_argument("--quiet", action="store_true")
    p_run.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Stato read-only della protezione, configurazione e task auto-update.")
    p_st.add_argument("--engine-root", default=None)
    p_st.add_argument("--user-root", default=None)
    p_st.add_argument("--task-name", default=None)
    p_st.add_argument("--json", action="store_true")

    p_pub = sub.add_parser("publish", help="[Manutentore] Promuove main -> release senza mai fare git checkout.")
    p_pub.add_argument("--engine-root", default=None)
    p_pub.add_argument("--source-branch", default="main")
    p_pub.add_argument("--target-branch", default=DEFAULT_BRANCH)
    p_pub.add_argument("--remote", default=DEFAULT_REMOTE)
    p_pub.add_argument(
        "--from-origin-main",
        action="store_true",
        help="Promuove refs/remotes/origin/main anche se il working tree locale ha modifiche non committate.",
    )
    p_pub.add_argument("--tag", default=None, help="Tag annotato opzionale da creare e pushare (es. v1.4.0).")
    p_pub.add_argument("--public-mirror", action="store_true", help="Pubblica anche lo snapshot filtrato sul mirror pubblico.")
    p_pub.add_argument("--public-mirror-url", default=None, help="URL/percorso del mirror pubblico (default: remote public-release o repo ufficiale).")
    p_pub.add_argument("--public-mirror-branch", default=DEFAULT_PUBLIC_MIRROR_BRANCH, help="Branch target sul mirror pubblico (default: release).")
    p_pub.add_argument("--public-mirror-only", action="store_true", help="Aggiorna solo il mirror pubblico senza pushare origin/release.")
    p_pub.add_argument("--no-public-mirror", action="store_true", help="Disabilita il mirror pubblico anche se il remote public-release è configurato.")
    p_pub.add_argument("--dry-run", action="store_true")
    p_pub.add_argument("--timeout", type=int, default=30)
    p_pub.add_argument("--json", action="store_true")

    p_pp = sub.add_parser("post-pull", help="Esegue gli hook post-pull usando la versione aggiornata di engine_auto_update.py.")
    p_pp.add_argument("--engine-root", default=None)
    p_pp.add_argument("--user-root", default=None)
    p_pp.add_argument("--old-head", required=True)
    p_pp.add_argument("--new-head", required=True)
    p_pp.add_argument("--no-restart", action="store_true")
    p_pp.add_argument("--no-deps", action="store_true")
    p_pp.add_argument("--no-rebuild-cu", action="store_true")
    p_pp.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    engine_root = (
        Path(args.engine_root).expanduser().resolve()
        if getattr(args, "engine_root", None)
        else get_engine_root().resolve()
    )

    if args.command == "run":
        user_root = (
            Path(args.user_root).expanduser().resolve()
            if args.user_root
            else get_user_root(engine_root=engine_root).resolve()
        )
        res = run_engine_update(
            engine_root=engine_root,
            user_root=user_root,
            branch_override=args.branch,
            force=bool(args.force),
            force_run=bool(args.force_run),
            dry_run=bool(args.dry_run),
            no_restart=bool(args.no_restart),
            timeout=int(args.timeout),
        )
        if not args.quiet:
            if args.json:
                print(json.dumps(res, ensure_ascii=False))
            else:
                print(json.dumps(res, ensure_ascii=False, indent=2))
        if args.quiet:
            return 0
        return 0 if res.get("ok") else 1

    if args.command == "status":
        user_root = (
            Path(args.user_root).expanduser().resolve()
            if args.user_root
            else get_user_root(engine_root=engine_root).resolve()
        )
        res = get_engine_update_status(
            engine_root=engine_root,
            user_root=user_root,
            task_name=args.task_name,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "post-pull":
        user_root = (
            Path(args.user_root).expanduser().resolve()
            if args.user_root
            else get_user_root(engine_root=engine_root).resolve()
        )
        diff_res = _run_git(engine_root, ["diff", "--name-only", args.old_head, args.new_head], timeout=15)
        changed_files = [ln.strip() for ln in diff_res["stdout"].splitlines() if ln.strip()] if diff_res["ok"] else []
        res = _run_post_pull_hooks(
            engine_root,
            user_root,
            args.old_head,
            args.new_head,
            changed_files,
            restart_services=not bool(args.no_restart),
            install_deps_on_change=not bool(args.no_deps),
            rebuild_cu_on_change=not bool(args.no_rebuild_cu),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "publish":
        code, res = publish_release(
            engine_root=engine_root,
            source_branch=args.source_branch,
            target_branch=args.target_branch,
            remote=args.remote,
            from_origin_main=bool(args.from_origin_main),
            tag=args.tag,
            dry_run=bool(args.dry_run),
            timeout=int(args.timeout),
            public_mirror=bool(args.public_mirror),
            public_mirror_url=args.public_mirror_url,
            public_mirror_branch=args.public_mirror_branch,
            public_mirror_only=bool(args.public_mirror_only),
            no_public_mirror=bool(args.no_public_mirror),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        return code

    return 1


if __name__ == "__main__":
    sys.exit(main())
