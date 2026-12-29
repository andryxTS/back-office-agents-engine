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

import base64
import fnmatch
import gzip
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union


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


# ---------------------------------------------------------------------------
# Cloudflare Durable Object Outbox (fallback universale per `git push` 403
# nei run unattended delle Cloud Automations remote)
# ---------------------------------------------------------------------------

CF_OUTBOX_INDEX_KEY = "user_repo_outbox_index"
CF_OUTBOX_OP_PREFIX = "user_repo_outbox_op_"
CF_OUTBOX_TTL_SEC = 7 * 24 * 3600
CF_OUTBOX_MAX_VALUE_BYTES = 22000
CF_OUTBOX_MAX_OPS = 100
CF_OUTBOX_TEXT_THRESHOLD_BYTES = 12000

_CF_OUTBOX_FORBIDDEN_EXACT = {
    "config/secrets.key",
    "config/local_machine.json",
    ".env",
}
_CF_OUTBOX_FORBIDDEN_PREFIXES = (
    "runtime/",
    "backups/",
    "data/indices/",
)
_CF_OUTBOX_FORBIDDEN_BASENAME_GLOBS = (
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*id_ed25519*",
    "*id_rsa*",
)


def _now_iso_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_cf_outbox_disabled() -> bool:
    return os.environ.get("BACKOFFICE_DISABLE_CF_OUTBOX", "").strip().lower() in ("1", "true", "yes", "on")


def _is_remote_outbox_env() -> bool:
    if _is_cf_outbox_disabled():
        return False
    if os.environ.get("BACKOFFICE_FORCE_CF_OUTBOX", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    try:
        from tools import runtime_env
        return bool(runtime_env.is_remote_linux_vm())
    except Exception:
        return False


def _is_cf_outbox_forbidden_path(rel_posix: str) -> Optional[str]:
    norm = str(rel_posix or "").strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return "empty_path"
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        return "absolute_path"
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "path_traversal"
    lower = norm.lower()
    if lower in _CF_OUTBOX_FORBIDDEN_EXACT:
        return "forbidden_secret_file"
    for prefix in _CF_OUTBOX_FORBIDDEN_PREFIXES:
        if lower == prefix.rstrip("/") or lower.startswith(prefix):
            return "forbidden_runtime_or_backup_dir"
    base = parts[-1].lower()
    for pat in _CF_OUTBOX_FORBIDDEN_BASENAME_GLOBS:
        if fnmatch.fnmatch(base, pat):
            return "forbidden_key_or_env_pattern"
    return None


def _default_cf_kv_get(key: str, timeout: int = 5) -> Dict[str, Any]:
    try:
        engine_dir = Path(__file__).resolve().parent.parent
        if str(engine_dir) not in sys.path:
            sys.path.insert(0, str(engine_dir))
        import email_tool  # type: ignore

        return email_tool.bridge_kv_get(key=key, timeout=timeout)
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "found": False, "key": key, "error": str(exc)}


def _default_cf_kv_put(key: str, value: Any, ttl_sec: int = CF_OUTBOX_TTL_SEC, timeout: int = 5) -> Dict[str, Any]:
    try:
        engine_dir = Path(__file__).resolve().parent.parent
        if str(engine_dir) not in sys.path:
            sys.path.insert(0, str(engine_dir))
        import email_tool  # type: ignore

        return email_tool.bridge_kv_put(key=key, value=value, ttl_sec=ttl_sec, timeout=timeout)
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "key": key, "error": str(exc)}


def _serialize_outbox_file(user_root: Path, rel_posix: str) -> Dict[str, Any]:
    fpath = (Path(user_root).resolve() / rel_posix).resolve()
    if not fpath.is_file():
        return {"path": rel_posix, "deleted": True}
    raw = fpath.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if len(raw) <= CF_OUTBOX_TEXT_THRESHOLD_BYTES:
        try:
            text = raw.decode("utf-8")
            return {
                "path": rel_posix,
                "deleted": False,
                "encoding": "utf-8",
                "sha256": sha,
                "content": text,
            }
        except UnicodeDecodeError:
            pass
    gz_b64 = base64.b64encode(gzip.compress(raw, compresslevel=6)).decode("ascii")
    return {
        "path": rel_posix,
        "deleted": False,
        "encoding": "gzip+base64",
        "sha256": sha,
        "content": gz_b64,
    }


def _decode_outbox_file_bytes(file_entry: Dict[str, Any]) -> bytes:
    enc = str(file_entry.get("encoding") or "utf-8").strip().lower()
    content = file_entry.get("content", "")
    if enc == "gzip+base64":
        return gzip.decompress(base64.b64decode(str(content).encode("ascii")))
    return str(content).encode("utf-8")


def _merge_telegram_users_json(existing_raw: bytes, incoming_raw: bytes) -> bytes:
    """Safe union merge per `config/telegram_users.json` (preserva allowed/banned da entrambi i lati)."""
    incoming = json.loads(incoming_raw.decode("utf-8"))
    if not isinstance(incoming, dict):
        return incoming_raw
    try:
        existing = json.loads(existing_raw.decode("utf-8")) if existing_raw else {}
    except Exception:
        existing = {}
    if not isinstance(existing, dict):
        existing = {}

    def _allowed_key(rec: Dict[str, Any]) -> Tuple[str, ...]:
        rid = str(rec.get("id") or "").strip()
        if rid:
            return ("id", rid)
        return (
            "profile",
            str(rec.get("nome") or "").strip().lower(),
            str(rec.get("cognome") or "").strip().lower(),
            str(rec.get("numero") or "").strip(),
        )

    merged_allowed: List[Dict[str, Any]] = []
    seen_allowed: set[Tuple[str, ...]] = set()
    for src_list in (existing.get("allowed") or [], incoming.get("allowed") or []):
        if not isinstance(src_list, list):
            continue
        for rec in src_list:
            if not isinstance(rec, dict):
                continue
            k = _allowed_key(rec)
            if k in seen_allowed:
                continue
            seen_allowed.add(k)
            merged_allowed.append(dict(rec))

    merged_banned: List[Dict[str, Any]] = []
    seen_banned: set[str] = set()
    for src_list in (existing.get("banned") or [], incoming.get("banned") or []):
        if not isinstance(src_list, list):
            continue
        for rec in src_list:
            if not isinstance(rec, dict):
                continue
            rid = str(rec.get("id") or "").strip()
            if not rid or rid in seen_banned:
                continue
            seen_banned.add(rid)
            merged_banned.append(dict(rec))

    # Se un ID è stato bannato da uno dei due lati, mantienilo fuori da allowed solo se incoming lo ha rimosso
    inc_allowed_ids = {str(r.get("id") or "").strip() for r in (incoming.get("allowed") or []) if isinstance(r, dict) and str(r.get("id") or "").strip()}
    inc_banned_ids = {str(r.get("id") or "").strip() for r in (incoming.get("banned") or []) if isinstance(r, dict) and str(r.get("id") or "").strip()}
    if inc_banned_ids:
        merged_allowed = [
            r for r in merged_allowed
            if not (str(r.get("id") or "").strip() in inc_banned_ids and str(r.get("id") or "").strip() not in inc_allowed_ids)
        ]

    ex_upd = str(existing.get("updated_at") or "")
    inc_upd = str(incoming.get("updated_at") or "")
    out_doc = dict(existing)
    out_doc.update(incoming)
    out_doc["schema_version"] = str(incoming.get("schema_version") or existing.get("schema_version") or "1.0")
    out_doc["strict_mode"] = bool(existing.get("strict_mode", incoming.get("strict_mode", False)))
    if "strict_mode" in incoming and inc_upd >= ex_upd:
        out_doc["strict_mode"] = bool(incoming.get("strict_mode"))
    out_doc["updated_at"] = max(ex_upd, inc_upd) or _now_iso_utc()
    out_doc["allowed"] = merged_allowed
    out_doc["banned"] = merged_banned
    return (json.dumps(out_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp_path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def _apply_outbox_file(user_root: Path, file_entry: Dict[str, Any]) -> Tuple[bool, str]:
    rel_posix = str(file_entry.get("path") or "").strip().replace("\\", "/")
    forbidden = _is_cf_outbox_forbidden_path(rel_posix)
    if forbidden is not None:
        return False, f"forbidden:{forbidden}"
    root_resolved = Path(user_root).resolve()
    target = (root_resolved / rel_posix).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError:
        return False, "forbidden:outside_user_root"

    if file_entry.get("deleted") is True:
        if target.exists():
            target.unlink(missing_ok=True)
            return True, "deleted"
        return False, "already_absent"

    raw_bytes = _decode_outbox_file_bytes(file_entry)
    expected_sha = str(file_entry.get("sha256") or "").strip().lower()
    if expected_sha and hashlib.sha256(raw_bytes).hexdigest() != expected_sha:
        return False, "sha256_mismatch"

    if target.is_file():
        cur_bytes = target.read_bytes()
        if rel_posix.lower() == "config/telegram_users.json":
            merged_bytes = _merge_telegram_users_json(cur_bytes, raw_bytes)
            if merged_bytes == cur_bytes:
                return False, "unchanged_merged"
            _atomic_write_bytes(target, merged_bytes)
            return True, "merged"
        if hashlib.sha256(cur_bytes).hexdigest() == hashlib.sha256(raw_bytes).hexdigest():
            return False, "unchanged"
    _atomic_write_bytes(target, raw_bytes)
    return True, "written"


def enqueue_cf_outbox_op(
    user_root: Path,
    rel_paths: Sequence[Union[str, Path]],
    message: str,
    *,
    kv_get: Optional[Callable[[str], Dict[str, Any]]] = None,
    kv_put: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Salva atomicamente un'operazione di commit utente nell'outbox Cloudflare DO:
    1. Scrive prima `user_repo_outbox_op_<op_id>`.
    2. Aggiorna poi `user_repo_outbox_index` con l'`op_id`.
    """
    if _is_cf_outbox_disabled():
        return {"ok": False, "reason": "cf_outbox_disabled"}
    root_path = Path(user_root).expanduser().resolve()
    try:
        norm_paths = _normalize_rel_paths(root_path, rel_paths)
    except ValueError as exc:
        return {"ok": False, "reason": "invalid_path", "error": str(exc)}

    for p in norm_paths:
        bad = _is_cf_outbox_forbidden_path(p)
        if bad is not None:
            return {"ok": False, "reason": "forbidden_path", "path": p, "detail": bad}

    files_payload = [_serialize_outbox_file(root_path, p) for p in norm_paths]
    op_id = f"op_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:6]}"
    op_key = f"{CF_OUTBOX_OP_PREFIX}{op_id}"
    op_payload: Dict[str, Any] = {
        "schema_version": "1.0",
        "op_id": op_id,
        "message": str(message or "remote-outbox: update")[:240],
        "created_at": _now_iso_utc(),
        "paths": norm_paths,
        "files": files_payload,
    }
    op_size = len(json.dumps(op_payload, ensure_ascii=False).encode("utf-8"))
    if op_size > CF_OUTBOX_MAX_VALUE_BYTES:
        return {
            "ok": False,
            "reason": "payload_too_large",
            "bytes": op_size,
            "max_bytes": CF_OUTBOX_MAX_VALUE_BYTES,
        }

    get_fn = kv_get or _default_cf_kv_get
    put_fn = kv_put or _default_cf_kv_put

    put_op_res = put_fn(op_key, op_payload, ttl_sec=CF_OUTBOX_TTL_SEC)
    if not isinstance(put_op_res, dict) or not put_op_res.get("ok") or put_op_res.get("kv_configured") is False:
        return {
            "ok": False,
            "reason": "cf_outbox_op_write_failed",
            "error": (put_op_res or {}).get("error") or "kv_put_failed",
            "kv_result": put_op_res,
        }

    idx_res = get_fn(CF_OUTBOX_INDEX_KEY)
    existing_ids: List[str] = []
    if isinstance(idx_res, dict) and idx_res.get("ok") and idx_res.get("found"):
        raw_val = idx_res.get("value")
        if isinstance(raw_val, dict) and isinstance(raw_val.get("ops"), list):
            existing_ids = [str(x).strip() for x in raw_val["ops"] if str(x).strip()]
    if op_id not in existing_ids:
        existing_ids.append(op_id)
    if len(existing_ids) > CF_OUTBOX_MAX_OPS:
        existing_ids = existing_ids[-CF_OUTBOX_MAX_OPS:]

    idx_payload = {
        "schema_version": "1.0",
        "updated_at": _now_iso_utc(),
        "ops": existing_ids,
    }
    put_idx_res = put_fn(CF_OUTBOX_INDEX_KEY, idx_payload, ttl_sec=CF_OUTBOX_TTL_SEC)
    if not isinstance(put_idx_res, dict) or not put_idx_res.get("ok") or put_idx_res.get("kv_configured") is False:
        return {
            "ok": False,
            "reason": "cf_outbox_index_write_failed",
            "error": (put_idx_res or {}).get("error") or "kv_put_index_failed",
            "op_id": op_id,
            "kv_result": put_idx_res,
        }

    return {
        "ok": True,
        "op_id": op_id,
        "paths": norm_paths,
        "transport": "cf_outbox",
        "bytes": op_size,
        "pending_ops_count": len(existing_ids),
    }


def hydrate_cf_outbox(
    user_root: Path,
    *,
    kv_get: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Scarica e applica su `user_root` tutte le operazioni pendenti nell'outbox Cloudflare DO
    SENZA rimuoverle dall'indice (safe per continuità tra turni remoti e pre-commit PC locale).
    """
    if _is_cf_outbox_disabled():
        return {"ok": True, "skipped": True, "reason": "cf_outbox_disabled", "applied_op_ids": [], "applied_paths": [], "skipped_op_ids": []}
    root_path = Path(user_root).expanduser().resolve()
    get_fn = kv_get or _default_cf_kv_get

    idx_res = get_fn(CF_OUTBOX_INDEX_KEY)
    if not isinstance(idx_res, dict) or not idx_res.get("ok"):
        return {
            "ok": False,
            "reason": "cf_outbox_index_read_failed",
            "error": (idx_res or {}).get("error") or "kv_get_failed",
            "applied_op_ids": [],
            "applied_paths": [],
            "skipped_op_ids": [],
        }
    if not idx_res.get("found"):
        return {
            "ok": True,
            "found": False,
            "applied_op_ids": [],
            "applied_paths": [],
            "skipped_op_ids": [],
        }

    raw_idx = idx_res.get("value")
    op_ids: List[str] = []
    if isinstance(raw_idx, dict) and isinstance(raw_idx.get("ops"), list):
        op_ids = [str(x).strip() for x in raw_idx["ops"] if str(x).strip()]

    applied_op_ids: List[str] = []
    applied_paths: List[str] = []
    skipped_op_ids: List[str] = []
    errors: List[Dict[str, Any]] = []

    for oid in op_ids:
        op_res = get_fn(f"{CF_OUTBOX_OP_PREFIX}{oid}")
        if not isinstance(op_res, dict) or not op_res.get("ok") or not op_res.get("found"):
            skipped_op_ids.append(oid)
            continue
        op_val = op_res.get("value")
        if not isinstance(op_val, dict) or not isinstance(op_val.get("files"), list):
            skipped_op_ids.append(oid)
            continue
        op_applied_any = False
        op_had_error = False
        for fentry in op_val["files"]:
            if not isinstance(fentry, dict):
                continue
            try:
                changed, status = _apply_outbox_file(root_path, fentry)
                if status.startswith("forbidden:") or status == "sha256_mismatch":
                    errors.append({"op_id": oid, "path": fentry.get("path"), "error": status})
                    op_had_error = True
                    continue
                if changed:
                    op_applied_any = True
                    rel_p = str(fentry.get("path") or "").replace("\\", "/")
                    if rel_p and rel_p not in applied_paths:
                        applied_paths.append(rel_p)
            except Exception as exc:
                errors.append({"op_id": oid, "path": fentry.get("path"), "error": str(exc)})
                op_had_error = True
        if not op_had_error:
            applied_op_ids.append(oid)
        elif op_applied_any:
            errors.append({"op_id": oid, "error": "partial_apply"})

    return {
        "ok": len(errors) == 0,
        "found": True,
        "total_ops": len(op_ids),
        "applied_op_ids": applied_op_ids,
        "applied_paths": applied_paths,
        "skipped_op_ids": skipped_op_ids,
        "errors": errors,
    }


def ack_cf_outbox_ops(
    op_ids: Sequence[str],
    *,
    kv_get: Optional[Callable[[str], Dict[str, Any]]] = None,
    kv_put: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Rimuove da `user_repo_outbox_index` i soli `op_id` confermati dal PC locale.
    Rilegge sempre l'indice più recente per non perdere operazioni aggiunte in parallelo.
    """
    to_remove = {str(x).strip() for x in (op_ids or []) if str(x).strip()}
    if not to_remove:
        return {"ok": True, "removed": [], "remaining_count": 0, "skipped": True}
    if _is_cf_outbox_disabled():
        return {"ok": True, "removed": [], "skipped": True, "reason": "cf_outbox_disabled"}

    get_fn = kv_get or _default_cf_kv_get
    put_fn = kv_put or _default_cf_kv_put

    idx_res = get_fn(CF_OUTBOX_INDEX_KEY)
    if not isinstance(idx_res, dict) or not idx_res.get("ok"):
        return {
            "ok": False,
            "reason": "cf_outbox_index_read_failed",
            "error": (idx_res or {}).get("error") or "kv_get_failed",
        }
    if not idx_res.get("found"):
        return {"ok": True, "removed": [], "remaining_count": 0}

    raw_val = idx_res.get("value")
    current_ops: List[str] = []
    if isinstance(raw_val, dict) and isinstance(raw_val.get("ops"), list):
        current_ops = [str(x).strip() for x in raw_val["ops"] if str(x).strip()]

    remaining = [oid for oid in current_ops if oid not in to_remove]
    removed = [oid for oid in current_ops if oid in to_remove]
    if not removed:
        return {"ok": True, "removed": [], "remaining_count": len(remaining)}

    put_res = put_fn(
        CF_OUTBOX_INDEX_KEY,
        {
            "schema_version": "1.0",
            "updated_at": _now_iso_utc(),
            "ops": remaining,
        },
        ttl_sec=CF_OUTBOX_TTL_SEC,
    )
    if not isinstance(put_res, dict) or not put_res.get("ok"):
        return {
            "ok": False,
            "reason": "cf_outbox_index_write_failed",
            "error": (put_res or {}).get("error") or "kv_put_failed",
        }
    return {"ok": True, "removed": removed, "remaining_count": len(remaining)}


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
        result: Dict[str, Any] = {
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
        if _is_remote_outbox_env():
            try:
                result["cf_outbox_hydrated"] = hydrate_cf_outbox(root_path)
            except Exception as exc:
                result["cf_outbox_hydrated"] = {"ok": False, "error": str(exc)}
        return result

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
        posix_rel = p.as_posix()
        while posix_rel.startswith("./"):
            posix_rel = posix_rel[2:]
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
    cf_outbox_fallback: bool = True,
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
    cf_outbox_error: Optional[str] = None
    if not push_res["ok"] and cf_outbox_fallback and _is_remote_outbox_env():
        outbox_res = enqueue_cf_outbox_op(root_path, norm_paths, message)
        if outbox_res.get("ok"):
            return {
                "ok": True,
                "committed": True,
                "pushed": False,
                "outbox_synced": True,
                "transport": "cf_outbox",
                "op_id": outbox_res.get("op_id"),
                "pending_ops_count": outbox_res.get("pending_ops_count"),
                "git_push_failed": True,
                "git_push_stderr": push_res["stderr"],
                "skipped": False,
                **({"rebase_aborted": True} if rebase_aborted else {}),
                "paths": norm_paths,
                "returncode": 0,
                "stdout": push_res["stdout"],
                "stderr": push_res["stderr"],
            }
        cf_outbox_error = str(outbox_res.get("error") or outbox_res.get("reason") or "cf_outbox_failed")

    return {
        "ok": push_res["ok"],
        "committed": True,
        "pushed": push_res["ok"],
        "skipped": False,
        **({"reason": "git_push_failed"} if not push_res["ok"] else {}),
        **({"cf_outbox_error": cf_outbox_error} if cf_outbox_error else {}),
        **({"rebase_aborted": True} if rebase_aborted else {}),
        "paths": norm_paths,
        "returncode": push_res["returncode"],
        "stdout": push_res["stdout"],
        "stderr": push_res["stderr"],
        **({"timed_out": True} if push_res.get("timed_out") else {}),
    }
