#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/user_repo_git.py
----------------------
Helper Git condiviso (stdlib Python only) per sincronizzazione e commit
selettivo del repository utente (`<USER_ROOT>`).

Espone:
- `ensure_git_pull_once(...)`: esegue `git pull --rebase --autostash` una sola
  volta per sessione (cache in-process + marker atomico su disco).
- `reset_git_pull_session(...)`: azzera il marker di sessione.
- `commit_and_push_paths(...)`: stage, commit e push selettivo sui soli path
  specificati.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple, Union


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


_LOCK = threading.Lock()
_PULLED_KEYS: set[Tuple[str, str, str]] = set()


def _get_boot_id() -> str:
    """Restituisce il boot_id del kernel Linux se disponibile, altrimenti stringa vuota."""
    if sys.platform == "win32":
        return ""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def resolve_git_state_dir(state_dir: Optional[Path] = None) -> Path:
    """Risolve la directory dei marker di sessione Git."""
    if state_dir is not None:
        path = Path(state_dir).expanduser().resolve()
    else:
        raw = (
            os.environ.get("BACKOFFICE_GIT_SESSION_DIR", "").strip()
            or os.environ.get("TELEGRAM_BRIDGE_STATE_DIR", "").strip()
        )
        if raw:
            path = Path(raw).expanduser().resolve()
        else:
            path = (Path.home() / ".gemini" / "telegram_bridge").resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_session_id(session_id: Optional[str] = None) -> str:
    """Risolve l'identificativo di sessione corrente."""
    if session_id and str(session_id).strip():
        return str(session_id).strip()
    return (
        os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
        or os.environ.get("TELEGRAM_GIT_SESSION_ID", "").strip()
        or "default"
    )


def _session_key(user_root: Path, session_id: Optional[str] = None) -> Tuple[str, str, str]:
    """Costruisce la chiave canonica di sessione `(resolved_user_root, boot_id, session_id)`."""
    resolved_root = str(Path(user_root).expanduser().resolve())
    boot_id = _get_boot_id()
    eff_session = _resolve_session_id(session_id)
    return (resolved_root, boot_id, eff_session)


def _marker_path(resolved_state_dir: Path, key: Tuple[str, str, str]) -> Path:
    """Restituisce il percorso del file marker atomico per la chiave di sessione."""
    raw = "|".join(key)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return resolved_state_dir / f"git_pull_session_{digest}.json"


def _atomic_write_json(path: Path, data: Any) -> None:
    """Scrive JSON in modo atomico (`tmp` + `fsync` + `os.replace`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def _read_json(path: Path, default: Any = None) -> Any:
    """Legge un file JSON restituendo `default` in caso di assenza o errore."""
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _run_git(
    user_root: Path,
    args: Sequence[str],
    timeout: int = 20,
) -> Dict[str, Any]:
    """Esegue un comando `git -C <user_root>` catturando esito ed eventuali errori/timeout."""
    cmd = ["git", "-C", str(user_root), *args]
    run_env = os.environ.copy()
    run_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=run_env,
            creationflags=cflags,
            timeout=timeout,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        stdout_val = exc.stdout if isinstance(exc.stdout, str) else (
            exc.stdout.decode("utf-8", errors="replace") if exc.stdout else ""
        )
        stderr_val = exc.stderr if isinstance(exc.stderr, str) else (
            exc.stderr.decode("utf-8", errors="replace") if exc.stderr else ""
        )
        return {
            "ok": False,
            "returncode": -1,
            "stdout": stdout_val.strip(),
            "stderr": stderr_val.strip() or f"git timeout after {timeout}s",
            "timed_out": True,
            "error": f"TimeoutExpired after {timeout}s",
        }
    except OSError as exc:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
            "timed_out": False,
            "error": str(exc),
        }


def _is_git_repo(user_root: Path, timeout: int = 10) -> bool:
    """Verifica se `user_root` è una working tree Git valida."""
    if not user_root.is_dir():
        return False
    res = _run_git(user_root, ["rev-parse", "--is-inside-work-tree"], timeout=timeout)
    return res["ok"] and res["stdout"].lower() == "true"


def _resolve_git_dir(user_root: Path, timeout: int = 10) -> Optional[Path]:
    """Risolve la directory `.git` effettiva del repository."""
    res = _run_git(user_root, ["rev-parse", "--git-dir"], timeout=timeout)
    if not res["ok"] or not res["stdout"]:
        return None
    gdir = Path(res["stdout"])
    if not gdir.is_absolute():
        gdir = (user_root / gdir).resolve()
    return gdir


def _is_git_in_progress(user_root: Path, timeout: int = 10) -> bool:
    """Rileva rebase/merge/cherry-pick in corso per evitare commit o pull su stato corrotto."""
    gdir = _resolve_git_dir(user_root, timeout=timeout)
    if gdir is None:
        return False
    return any(
        (gdir / marker).exists()
        for marker in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD")
    )


def _abort_git_in_progress(user_root: Path, timeout: int = 15) -> bool:
    """Annulla pulitamente un rebase o merge in conflitto per non lasciare marker <<<<<<< su disco."""
    gdir = _resolve_git_dir(user_root, timeout=min(timeout, 10))
    if gdir is None:
        return False
    aborted = False
    if (gdir / "rebase-merge").exists() or (gdir / "rebase-apply").exists():
        res = _run_git(user_root, ["rebase", "--abort"], timeout=timeout)
        aborted = aborted or bool(res["ok"])
    if (gdir / "MERGE_HEAD").exists():
        res = _run_git(user_root, ["merge", "--abort"], timeout=timeout)
        aborted = aborted or bool(res["ok"])
    return aborted


def _list_remotes(user_root: Path, timeout: int = 10) -> list[str]:
    """Restituisce i nomi dei remote configurati per `user_root`."""
    res = _run_git(user_root, ["remote"], timeout=timeout)
    if not res["ok"]:
        return []
    return [line.strip() for line in res["stdout"].splitlines() if line.strip()]


def ensure_git_pull_once(
    user_root: Path,
    state_dir: Optional[Path] = None,
    session_id: Optional[str] = None,
    force: bool = False,
    timeout: int = 20,
) -> Dict[str, Any]:
    """
    Esegue `git -C <user_root> pull --rebase --autostash` al massimo una volta
    per chiave di sessione `(resolved_user_root, boot_id, session_id)`.

    Mantiene sia la cache in-process (`_PULLED_KEYS`) sia un marker atomico su
    disco in `state_dir`. Se `force=True`, ignora cache e marker e riesegue il
    pull. Se `user_root` non è un repository Git o non ha remote configurati,
    restituisce `{"pulled": False, "skipped": True, "reason": ...}` senza errori.
    """
    root_path = Path(user_root).expanduser().resolve()
    eff_state_dir = resolve_git_state_dir(state_dir)
    key = _session_key(root_path, session_id=session_id)
    marker = _marker_path(eff_state_dir, key)
    key_str = "|".join(key)

    if not force:
        with _LOCK:
            if key in _PULLED_KEYS:
                return {
                    "ok": True,
                    "pulled": False,
                    "skipped": True,
                    "reason": "already_pulled_in_process",
                    "user_root": key[0],
                    "boot_id": key[1],
                    "session_id": key[2],
                    "marker_path": str(marker),
                }
        cached = _read_json(marker)
        if (
            isinstance(cached, dict)
            and cached.get("pulled_ok") is True
            and cached.get("user_root") == key[0]
            and cached.get("boot_id") == key[1]
            and cached.get("session_id") == key[2]
        ):
            with _LOCK:
                _PULLED_KEYS.add(key)
            return {
                "ok": True,
                "pulled": False,
                "skipped": True,
                "reason": "already_pulled_in_session",
                "user_root": key[0],
                "boot_id": key[1],
                "session_id": key[2],
                "marker_path": str(marker),
            }

    if not _is_git_repo(root_path, timeout=min(timeout, 10)):
        return {
            "ok": True,
            "pulled": False,
            "skipped": True,
            "reason": "no_git_repo",
            "user_root": key[0],
            "session_id": key[2],
        }

    remotes = _list_remotes(root_path, timeout=min(timeout, 10))
    if not remotes:
        return {
            "ok": True,
            "pulled": False,
            "skipped": True,
            "reason": "no_remote",
            "user_root": key[0],
            "session_id": key[2],
        }

    if _is_git_in_progress(root_path, timeout=min(timeout, 10)):
        return {
            "ok": False,
            "pulled": False,
            "skipped": True,
            "reason": "git_in_progress",
            "user_root": key[0],
            "boot_id": key[1],
            "session_id": key[2],
        }

    pull_res = _run_git(root_path, ["pull", "--rebase", "--autostash"], timeout=timeout)
    if pull_res["ok"]:
        with _LOCK:
            _PULLED_KEYS.add(key)
        _atomic_write_json(
            marker,
            {
                "user_root": key[0],
                "boot_id": key[1],
                "session_id": key[2],
                "session_key": key_str,
                "pulled_ok": True,
                "ts": time.time(),
                "returncode": pull_res["returncode"],
                "stdout": pull_res["stdout"],
                "stderr": pull_res["stderr"],
            },
        )
        return {
            "ok": True,
            "pulled": True,
            "skipped": False,
            "user_root": key[0],
            "boot_id": key[1],
            "session_id": key[2],
            "marker_path": str(marker),
            "returncode": pull_res["returncode"],
            "stdout": pull_res["stdout"],
            "stderr": pull_res["stderr"],
        }

    rebase_aborted = False
    if _is_git_in_progress(root_path, timeout=min(timeout, 10)):
        rebase_aborted = _abort_git_in_progress(root_path, timeout=min(timeout, 15))

    return {
        "ok": False,
        "pulled": False,
        "skipped": False,
        "reason": "git_pull_failed",
        "user_root": key[0],
        "boot_id": key[1],
        "session_id": key[2],
        "returncode": pull_res["returncode"],
        "stdout": pull_res["stdout"],
        "stderr": pull_res["stderr"],
        **({"rebase_aborted": True} if rebase_aborted else {}),
        **({"timed_out": True} if pull_res.get("timed_out") else {}),
        **({"error": pull_res["error"]} if "error" in pull_res else {}),
    }


def reset_git_pull_session(
    user_root: Path,
    state_dir: Optional[Path] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Azzera il marker di sessione Git e la cache in-process per `user_root`.

    Se `session_id` è specificato, rimuove solo il marker della sessione indicata;
    altrimenti rimuove tutti i marker associati a `user_root`.
    """
    resolved_root = str(Path(user_root).expanduser().resolve())
    eff_state_dir = resolve_git_state_dir(state_dir)
    cleared_memory = 0

    with _LOCK:
        if session_id is not None:
            key = _session_key(Path(resolved_root), session_id=session_id)
            if key in _PULLED_KEYS:
                _PULLED_KEYS.discard(key)
                cleared_memory = 1
        else:
            to_remove = {k for k in _PULLED_KEYS if k[0] == resolved_root}
            cleared_memory = len(to_remove)
            _PULLED_KEYS.difference_update(to_remove)

    removed_markers: list[str] = []
    if session_id is not None:
        target = _marker_path(eff_state_dir, _session_key(Path(resolved_root), session_id=session_id))
        if target.exists():
            target.unlink(missing_ok=True)
            removed_markers.append(str(target))
    else:
        for candidate in sorted(eff_state_dir.glob("git_pull_session_*.json")):
            data = _read_json(candidate)
            if isinstance(data, dict) and data.get("user_root") == resolved_root:
                try:
                    candidate.unlink(missing_ok=True)
                    removed_markers.append(str(candidate))
                except OSError:
                    pass

    return {
        "ok": True,
        "reset": True,
        "user_root": resolved_root,
        "cleared_memory_keys": cleared_memory,
        "removed_markers": removed_markers,
    }


def _normalize_rel_paths(user_root: Path, rel_paths: Sequence[Union[str, Path]]) -> list[str]:
    """Normalizza i percorsi relativi rispetto a `user_root` per i comandi Git."""
    normalized: list[str] = []
    resolved_root = user_root.resolve()
    for raw in rel_paths:
        p = Path(raw)
        if p.is_absolute():
            p_res = p.resolve()
            p = p_res.relative_to(resolved_root)
        posix_rel = p.as_posix().lstrip("./")
        if not posix_rel:
            raise ValueError(f"Percorso relativo non valido: {raw!r}")
        if posix_rel not in normalized:
            normalized.append(posix_rel)
    return normalized


def commit_and_push_paths(
    user_root: Path,
    rel_paths: Sequence[Union[str, Path]],
    message: str,
    push: bool = True,
    timeout: int = 25,
) -> Dict[str, Any]:
    """
    Esegue stage, commit e (opzionalmente) push selettivo sui soli `rel_paths`.

    - Stagea esclusivamente `rel_paths` (`git add -- <paths>`).
    - Se `git diff --cached --quiet -- <paths>` non rileva modifiche, ritorna
      `{"committed": False, "pushed": False, "skipped": True, "reason": "no_changes"}`.
    - Altrimenti esegue `git commit -m <message> -- <paths>` e, se `push=True`
      e esiste almeno un remote, `git push`.
    """
    root_path = Path(user_root).expanduser().resolve()
    if not rel_paths:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "skipped": True,
            "reason": "empty_paths",
        }

    if not _is_git_repo(root_path, timeout=min(timeout, 10)):
        return {
            "ok": True,
            "committed": False,
            "pushed": False,
            "skipped": True,
            "reason": "no_git_repo",
            "user_root": str(root_path),
        }

    try:
        norm_paths = _normalize_rel_paths(root_path, rel_paths)
    except ValueError as exc:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "skipped": False,
            "reason": "invalid_path",
            "error": str(exc),
        }

    if _is_git_in_progress(root_path, timeout=min(timeout, 10)):
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "skipped": True,
            "reason": "git_in_progress",
            "paths": norm_paths,
        }

    add_res = _run_git(root_path, ["add", "--", *norm_paths], timeout=timeout)
    if not add_res["ok"]:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "skipped": False,
            "reason": "git_add_failed",
            "paths": norm_paths,
            "returncode": add_res["returncode"],
            "stdout": add_res["stdout"],
            "stderr": add_res["stderr"],
        }

    diff_res = _run_git(root_path, ["diff", "--cached", "--quiet", "--", *norm_paths], timeout=timeout)
    if diff_res["returncode"] == 0:
        return {
            "ok": True,
            "committed": False,
            "pushed": False,
            "skipped": True,
            "reason": "no_changes",
            "paths": norm_paths,
        }
    if diff_res["returncode"] != 1:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "skipped": False,
            "reason": "git_diff_failed",
            "paths": norm_paths,
            "returncode": diff_res["returncode"],
            "stdout": diff_res["stdout"],
            "stderr": diff_res["stderr"],
        }

    name_res = _run_git(root_path, ["config", "--get", "user.name"], timeout=min(timeout, 10))
    email_res = _run_git(root_path, ["config", "--get", "user.email"], timeout=min(timeout, 10))
    identity_args: List[str] = []
    if not name_res["ok"] or not str(name_res.get("stdout") or "").strip():
        identity_args.extend(["-c", "user.name=Back-Office Agent"])
    if not email_res["ok"] or not str(email_res.get("stdout") or "").strip():
        identity_args.extend(["-c", "user.email=backoffice-agent@local"])

    commit_res = _run_git(root_path, [*identity_args, "commit", "-m", message, "--", *norm_paths], timeout=timeout)
    if not commit_res["ok"]:
        return {
            "ok": False,
            "committed": False,
            "pushed": False,
            "skipped": False,
            "reason": "git_commit_failed",
            "paths": norm_paths,
            "returncode": commit_res["returncode"],
            "stdout": commit_res["stdout"],
            "stderr": commit_res["stderr"],
        }

    if not push:
        return {
            "ok": True,
            "committed": True,
            "pushed": False,
            "skipped_push": True,
            "reason": "push_disabled",
            "paths": norm_paths,
            "returncode": commit_res["returncode"],
            "stdout": commit_res["stdout"],
            "stderr": commit_res["stderr"],
        }

    remotes = _list_remotes(root_path, timeout=min(timeout, 10))
    if not remotes:
        return {
            "ok": True,
            "committed": True,
            "pushed": False,
            "skipped_push": True,
            "reason": "no_remote",
            "paths": norm_paths,
            "returncode": commit_res["returncode"],
            "stdout": commit_res["stdout"],
            "stderr": commit_res["stderr"],
        }

    push_res = _run_git(root_path, ["push"], timeout=timeout)
    rebase_aborted = False
    if not push_res["ok"]:
        err_low = str(push_res.get("stderr") or "").lower()
        if any(tok in err_low for tok in ("non-fast-forward", "fetch first", "rejected", "updates were rejected")):
            rebase_res = _run_git(root_path, [*identity_args, "pull", "--rebase", "--autostash"], timeout=timeout)
            if rebase_res["ok"]:
                push_res = _run_git(root_path, ["push"], timeout=timeout)
            elif _is_git_in_progress(root_path, timeout=min(timeout, 10)):
                rebase_aborted = _abort_git_in_progress(root_path, timeout=min(timeout, 15))
    return {
        "ok": push_res["ok"],
        "committed": True,
        "pushed": push_res["ok"],
        "skipped": False,
        **({"reason": "git_push_failed"} if not push_res["ok"] else {}),
        **({"rebase_aborted": True} if rebase_aborted else {}),
        "paths": norm_paths,
        "returncode": push_res["returncode"],
        "stdout": push_res["stdout"],
        "stderr": push_res["stderr"],
        **({"timed_out": True} if push_res.get("timed_out") else {}),
    }
