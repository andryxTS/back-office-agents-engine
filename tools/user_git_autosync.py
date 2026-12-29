#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/user_git_autosync.py
--------------------------
Motore invisibile (zero-finestre / zero-flash con pythonw.exe e CREATE_NO_WINDOW)
per il backup automatico bidirezionale (commit + pull --rebase + push) del
repository utente (`<USER_ROOT>`).

Caratteristiche:
- Fast-path (~50ms) quando working tree e upstream sono puliti.
- Lock file atomico anti-sovrapposizione (`runtime/user_git_autosync.lock`).
- Doppia guardia anti-segreti (`secrets.key`, `local_machine.json`, `.env`, `*.key`, `*.pem`, chiavi SSH)
  e anti-file-pesanti (`> --max-file-mb`, default 10 MB).
- Log rotativo compatto (`runtime/user_git_autosync.log`, max 200 righe).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
import time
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
ENGINE_ROOT = SCRIPT_DIR.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools.workspace_paths import get_engine_root, get_user_root

STALE_LOCK_SECONDS = 600
MAX_LOG_LINES = 200

FORBIDDEN_EXACT_REL = {
    "config/secrets.key",
    "config/local_machine.json",
    ".env",
}
FORBIDDEN_DIR_PREFIXES = (
    "runtime/",
    "backups/",
    "data/indices/",
)
FORBIDDEN_BASENAME_GLOBS = (
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*id_ed25519*",
    "*id_rsa*",
)


def _git_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=15")
    return env


def _run_git(user_root: Path, args: Sequence[str], timeout: int = 25) -> Dict[str, Any]:
    cmd = ["git", "-C", str(user_root), *args]
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
            creationflags=cflags,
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


def _run_git_raw_bytes(user_root: Path, args: Sequence[str], timeout: int = 20) -> Tuple[int, bytes, str]:
    cmd = ["git", "-C", str(user_root), *args]
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.run(
        cmd,
        capture_output=True,
        env=_git_env(),
        creationflags=cflags,
        timeout=timeout,
        check=False,
    )
    err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
    return proc.returncode, (proc.stdout or b""), err


def _is_git_repo(user_root: Path) -> bool:
    if not user_root.is_dir():
        return False
    res = _run_git(user_root, ["rev-parse", "--is-inside-work-tree"], timeout=10)
    return res["ok"] and res["stdout"].strip().lower() == "true"


def _list_remotes(user_root: Path) -> List[str]:
    res = _run_git(user_root, ["remote"], timeout=10)
    if not res["ok"]:
        return []
    return [line.strip() for line in res["stdout"].splitlines() if line.strip()]


def _has_git_op_in_progress(user_root: Path) -> bool:
    git_dir_res = _run_git(user_root, ["rev-parse", "--git-dir"], timeout=10)
    if not git_dir_res["ok"]:
        return False
    git_dir = Path(git_dir_res["stdout"].strip())
    if not git_dir.is_absolute():
        git_dir = (user_root / git_dir).resolve()
    return any((git_dir / marker).exists() for marker in ("rebase-merge", "rebase-apply", "MERGE_HEAD"))


def _parse_porcelain_z(raw_bytes: bytes) -> List[Tuple[str, List[str]]]:
    """Parsa `git status --porcelain -uall -z` gestendo rename/copy a doppio token."""
    entries: List[Tuple[str, List[str]]] = []
    if not raw_bytes:
        return entries
    parts = raw_bytes.split(b"\x00")
    i = 0
    while i < len(parts):
        item = parts[i]
        i += 1
        if not item:
            continue
        txt = item.decode("utf-8", errors="replace")
        if len(txt) < 4:
            continue
        xy = txt[:2]
        path1 = txt[3:].replace("\\", "/")
        paths = [path1]
        if "R" in xy or "C" in xy:
            if i < len(parts) and parts[i]:
                paths.append(parts[i].decode("utf-8", errors="replace").replace("\\", "/"))
                i += 1
        entries.append((xy, paths))
    return entries


def _check_blocked_path(user_root: Path, rel_posix: str, max_bytes: int) -> Optional[str]:
    norm = rel_posix.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    lower = norm.lower()
    if lower in FORBIDDEN_EXACT_REL:
        return "forbidden_secret_file"
    for prefix in FORBIDDEN_DIR_PREFIXES:
        if lower == prefix.rstrip("/") or lower.startswith(prefix):
            return "forbidden_runtime_or_backup_dir"
    base = Path(lower).name
    for pat in FORBIDDEN_BASENAME_GLOBS:
        if fnmatch.fnmatch(base, pat):
            return "forbidden_key_or_env_pattern"
    disk_path = user_root / norm
    try:
        if disk_path.is_file() and disk_path.stat().st_size > max_bytes:
            return f"exceeds_{max_bytes}_bytes"
    except OSError:
        pass
    return None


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
            os.write(fd, f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}\n".encode("utf-8"))
        finally:
            os.close(fd)
        return True, ""
    except FileExistsError:
        return False, "locked_by_other_instance"
    except OSError as exc:
        return False, str(exc)


def _append_rotating_log(log_path: Path, line: str) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        existing: List[str] = []
        if log_path.is_file():
            existing = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        existing.append(line.rstrip("\r\n"))
        trimmed = existing[-MAX_LOG_LINES:]
        tmp_path = log_path.with_name(f"{log_path.name}.{os.getpid()}.tmp")
        tmp_path.write_text("\n".join(trimmed) + "\n", encoding="utf-8")
        os.replace(tmp_path, log_path)
    except Exception:
        pass


def run_autosync(
    user_root: Path,
    dry_run: bool = False,
    no_pull: bool = False,
    max_file_mb: int = 10,
    timeout: int = 25,
    sync_remote_todos: bool = True,
) -> Dict[str, Any]:
    started = time.perf_counter()
    root = Path(user_root).expanduser().resolve()
    max_bytes = max(1, int(max_file_mb)) * 1024 * 1024
    log_path = root / "runtime" / "user_git_autosync.log"
    lock_path = root / "runtime" / "user_git_autosync.lock"

    if not _is_git_repo(root):
        res = {"ok": True, "status": "skipped_no_git", "user_root": str(root)}
        return res

    remotes = _list_remotes(root)
    if not remotes:
        res = {"ok": True, "status": "skipped_no_remote", "user_root": str(root)}
        return res

    if _has_git_op_in_progress(root):
        res = {"ok": True, "status": "skipped_git_in_progress", "user_root": str(root)}
        _append_rotating_log(log_path, f"{datetime.now(timezone.utc).isoformat()} | skipped_git_in_progress")
        return res

    acquired, lock_err = _acquire_lock(lock_path)
    if not acquired:
        return {"ok": True, "status": "skipped_locked", "reason": lock_err, "user_root": str(root)}

    try:
        is_remote_vm_early = False
        try:
            from tools import runtime_env as _rte_early
            is_remote_vm_early = bool(_rte_early.is_remote_linux_vm())
        except Exception:
            is_remote_vm_early = False

        cf_outbox_res: Optional[Dict[str, Any]] = None
        cf_applied_op_ids: List[str] = []
        if not dry_run and not is_remote_vm_early:
            try:
                from tools import user_repo_git as _urg
                cf_outbox_res = _urg.hydrate_cf_outbox(root)
                if isinstance(cf_outbox_res, dict):
                    cf_applied_op_ids = [
                        str(x) for x in (cf_outbox_res.get("applied_op_ids") or []) if str(x).strip()
                    ]
            except Exception as exc:
                cf_outbox_res = {"ok": False, "error": str(exc), "applied_op_ids": []}

        rc_st, raw_st, err_st = _run_git_raw_bytes(root, ["status", "--porcelain", "-uall", "-z"], timeout=15)
        if rc_st != 0:
            res = {"ok": False, "status": "git_status_failed", "error": err_st, "user_root": str(root)}
            if cf_outbox_res is not None:
                res["cf_outbox"] = cf_outbox_res
            _append_rotating_log(log_path, f"{datetime.now(timezone.utc).isoformat()} | git_status_failed | {err_st}")
            return res

        entries = _parse_porcelain_z(raw_st)
        safe_paths: List[str] = []
        blocked_files: List[Dict[str, str]] = []

        for _xy, paths in entries:
            entry_blocked = False
            for p in paths:
                reason = _check_blocked_path(root, p, max_bytes)
                if reason is not None:
                    blocked_files.append({"path": p, "reason": reason})
                    entry_blocked = True
            if not entry_blocked:
                for p in paths:
                    if p not in safe_paths:
                        safe_paths.append(p)

        committed = False
        commit_files_count = 0
        pushed = False
        pulled = False
        pull_status = "skipped"
        push_status = "skipped"
        ok = True
        error_msg = ""

        if safe_paths and not dry_run:
            # Stage in chunk da 50 per sicurezza riga comando Windows
            add_ok = True
            for idx in range(0, len(safe_paths), 50):
                chunk = safe_paths[idx : idx + 50]
                add_res = _run_git(root, ["add", "-A", "--", *chunk], timeout=timeout)
                if not add_res["ok"]:
                    add_ok = False
                    ok = False
                    error_msg = add_res["stderr"] or "git add failed"
                    break
            if add_ok:
                diff_res = _run_git(root, ["diff", "--cached", "--quiet"], timeout=15)
                if diff_res["returncode"] == 1:
                    msg = f"chore(auto-sync): backup automatico {datetime.now().strftime('%Y-%m-%d %H:%M')}"
                    has_name = _run_git(root, ["config", "--get", "user.name"], timeout=10)["ok"]
                    has_email = _run_git(root, ["config", "--get", "user.email"], timeout=10)["ok"]
                    commit_cmd = []
                    if not has_name:
                        commit_cmd.extend(["-c", "user.name=Back-Office User"])
                    if not has_email:
                        commit_cmd.extend(["-c", "user.email=backoffice-user@local"])
                    commit_cmd.extend(["commit", "-m", msg])
                    commit_res = _run_git(root, commit_cmd, timeout=timeout)
                    if commit_res["ok"]:
                        committed = True
                        commit_files_count = len(safe_paths)
                    else:
                        ok = False
                        error_msg = commit_res["stderr"] or "git commit failed"

        if ok and not dry_run and not no_pull:
            # Verifica se esiste almeno un commit sul remote upstream
            up_check = _run_git(root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], timeout=10)
            if up_check["ok"]:
                pull_res = _run_git(root, ["pull", "--rebase", "--autostash"], timeout=timeout)
                if pull_res["ok"]:
                    pulled = True
                    pull_status = "ok"
                else:
                    if _has_git_op_in_progress(root):
                        _run_git(root, ["rebase", "--abort"], timeout=10)
                    ok = False
                    pull_status = "pull_failed_offline_or_error"
                    error_msg = pull_res["stderr"] or pull_res["stdout"] or "git pull failed"
            else:
                pull_status = "no_upstream"

        if ok and not dry_run:
            head_res = _run_git(root, ["rev-parse", "--verify", "HEAD"], timeout=10)
            if head_res["ok"]:
                up_res = _run_git(root, ["rev-list", "--count", "@{u}..HEAD"], timeout=10)
                if up_res["ok"]:
                    try:
                        ahead = int(up_res["stdout"].strip() or "0")
                    except ValueError:
                        ahead = 0
                    if ahead > 0:
                        push_res = _run_git(root, ["push"], timeout=timeout)
                        if push_res["ok"]:
                            pushed = True
                            push_status = "ok"
                        else:
                            ok = False
                            push_status = "push_failed_offline_or_error"
                            error_msg = push_res["stderr"] or "git push failed"
                    else:
                        push_status = "up_to_date"
                else:
                    branch_res = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
                    branch = branch_res["stdout"].strip() if branch_res["ok"] else "main"
                    if branch and branch != "HEAD":
                        push_res = _run_git(root, ["push", "-u", remotes[0], branch], timeout=timeout)
                        if push_res["ok"]:
                            pushed = True
                            push_status = "ok_set_upstream"
                        else:
                            ok = False
                            push_status = "push_failed_offline_or_error"
                            error_msg = push_res["stderr"] or "git push -u failed"

        cf_ack_res: Optional[Dict[str, Any]] = None
        if ok and not dry_run and cf_applied_op_ids:
            try:
                from tools import user_repo_git as _urg
                cf_ack_res = _urg.ack_cf_outbox_ops(cf_applied_op_ids)
                if isinstance(cf_outbox_res, dict):
                    cf_outbox_res["ack"] = cf_ack_res
            except Exception as exc:
                cf_ack_res = {"ok": False, "error": str(exc)}
                if isinstance(cf_outbox_res, dict):
                    cf_outbox_res["ack"] = cf_ack_res

        todo_sync_res: Optional[Dict[str, Any]] = None
        if ok and not dry_run and sync_remote_todos:
            is_remote_vm = is_remote_vm_early
            if not is_remote_vm:
                q_dir = root / "notifiche" / "todo_queue"
                if q_dir.is_dir() and any(q_dir.glob("*.json")):
                    try:
                        from tools import todo_manager
                        todo_sync_res = todo_manager.consume_remote_queue(
                            user_root=root,
                            sync_keep=False,
                            git_commit=True,
                            push=True,
                        )
                    except Exception as exc:
                        todo_sync_res = {"ok": False, "error": str(exc)}

        dur_ms = int((time.perf_counter() - started) * 1000)
        status = (
            "dry_run"
            if dry_run
            else ("synced" if (committed or pushed or pulled) else ("ok_clean" if ok else "sync_error"))
        )
        res = {
            "ok": ok,
            "status": status,
            "user_root": str(root),
            "remote": remotes[0],
            "safe_paths_count": len(safe_paths),
            "safe_paths": safe_paths[:20],
            "blocked_files": blocked_files,
            "committed": committed,
            "committed_files_count": commit_files_count,
            "pulled": pulled,
            "pull_status": pull_status,
            "pushed": pushed,
            "push_status": push_status,
            "duration_ms": dur_ms,
        }
        if cf_outbox_res is not None:
            res["cf_outbox"] = cf_outbox_res
        if todo_sync_res is not None:
            res["todo_sync"] = todo_sync_res
        if error_msg:
            res["error"] = error_msg

        cf_tag = f" | cf_ops={len(cf_applied_op_ids)}" if cf_applied_op_ids else ""
        todo_tag = f" | todo={todo_sync_res.get('status') or todo_sync_res.get('reason') or todo_sync_res.get('ok')}" if todo_sync_res is not None else ""
        log_line = (
            f"{datetime.now(timezone.utc).isoformat()} | {status} | ok={ok} | "
            f"commit={commit_files_count} | pull={pull_status} | push={push_status} | "
            f"blocked={len(blocked_files)}{cf_tag}{todo_tag} | {dur_ms}ms"
        )
        if error_msg:
            log_line += f" | err={error_msg[:180]}"
        _append_rotating_log(log_path, log_line)
        return res
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Auto-sync Git invisibile per il repository utente Back-Office.")
    p.add_argument("--user-root", default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-pull", action="store_true")
    p.add_argument("--no-todo-sync", action="store_true")
    p.add_argument("--max-file-mb", type=int, default=10)
    p.add_argument("--timeout", type=int, default=25)
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.user_root:
        user_root = Path(args.user_root).expanduser().resolve()
    else:
        engine = get_engine_root().resolve()
        user_root = get_user_root(engine_root=engine).resolve()

    res = run_autosync(
        user_root=user_root,
        dry_run=bool(args.dry_run),
        no_pull=bool(args.no_pull),
        max_file_mb=args.max_file_mb,
        timeout=args.timeout,
        sync_remote_todos=not bool(args.no_todo_sync),
    )

    if not args.quiet:
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            print(json.dumps(res, ensure_ascii=False, indent=2))

    if args.quiet:
        return 0
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
