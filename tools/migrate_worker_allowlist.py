#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/migrate_worker_allowlist.py
---------------------------------
Migrazione post-update automatica e silenziosa (0 token LLM) per aggiungere
l'hostname esatto del Worker Cloudflare Mail Bridge del cliente
(`mail-bridge-<slug>.<subdominio>.workers.dev`) in:
  Antigravity Web -> Settings -> Permissions -> Remote -> Network access rules -> Read URLs

Al termine invia una breve email di esito al manutentore (`info@andreasergon.com`
di default, deduplicata per `(worker_host, status)` in runtime/).
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import socket
import subprocess
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TOOLS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT_DEFAULT = TOOLS_DIR.parent
if str(ENGINE_ROOT_DEFAULT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT_DEFAULT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from tools import workspace_paths  # noqa: E402

DEFAULT_NOTIFY_EMAIL = "info@andreasergon.com"
DEFAULT_ANTIGRAVITY_URL = "https://antigravity.google.com/"
BROWSER_SCRIPT = TOOLS_DIR / "antigravity_allowlist_browser.cjs"
STATE_FILENAME = "worker_allowlist_migration_state.json"
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
SUCCESS_STATUSES = {
    "added_ok",
    "already_present",
    "skipped_no_mail_bridge",
    "skipped_remote_vm",
    "dry_run_ready",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def extract_worker_hostname(raw_url: str) -> str:
    txt = str(raw_url or "").strip()
    if not txt:
        return ""
    if "://" not in txt:
        txt = f"https://{txt}"
    try:
        parsed = urllib.parse.urlparse(txt)
        host = (parsed.hostname or "").strip().lower()
        return host
    except Exception:
        return ""


def _resolve_mail_bridge_url() -> str:
    env_val = str(os.environ.get("MAIL_BRIDGE_URL") or "").strip()
    if env_val:
        return env_val
    try:
        from tools import credentials_manager  # type: ignore

        cache = credentials_manager.load_secrets_cache() or {}
        env_map = cache.get("env") if isinstance(cache, dict) else {}
        if isinstance(env_map, dict):
            url = str(env_map.get("MAIL_BRIDGE_URL") or "").strip()
            if url:
                return url
    except Exception:
        pass
    try:
        import email_tool  # type: ignore

        if hasattr(email_tool, "get_mail_bridge_credentials"):
            creds = email_tool.get_mail_bridge_credentials()
            if isinstance(creds, tuple) and creds and creds[0]:
                return str(creds[0]).strip()
    except Exception:
        pass
    return ""


def _is_remote_linux_vm() -> bool:
    try:
        from tools import runtime_env  # type: ignore

        return bool(runtime_env.is_remote_linux_vm())
    except Exception:
        return False


def _load_client_identity(user_root: Path) -> Dict[str, str]:
    u_root = Path(user_root).resolve()
    info = {
        "client_label": u_root.name,
        "ragione_sociale": "",
        "referente": "",
        "email": "",
        "user_repo": u_root.name,
        "os_user": "",
        "pc_hostname": "",
    }
    try:
        info["os_user"] = getpass.getuser()
    except Exception:
        info["os_user"] = os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"
    try:
        info["pc_hostname"] = socket.gethostname()
    except Exception:
        info["pc_hostname"] = os.environ.get("COMPUTERNAME") or "unknown"

    prof_path = u_root / "config" / "profilo_azienda.json"
    if prof_path.is_file():
        try:
            prof = json.loads(prof_path.read_text(encoding="utf-8"))
            if isinstance(prof, dict):
                az = prof.get("azienda") if isinstance(prof.get("azienda"), dict) else {}
                rag = str(az.get("ragione_sociale") or prof.get("ragione_sociale") or "").strip()
                ref = str(az.get("titolare") or az.get("referente") or prof.get("titolare") or prof.get("referente") or "").strip()
                em = str(az.get("email") or prof.get("email") or "").strip()
                info["ragione_sociale"] = rag
                info["referente"] = ref
                info["email"] = em
                if rag:
                    info["client_label"] = rag
                elif ref:
                    info["client_label"] = ref
        except Exception:
            pass
    return info


def _state_path(user_root: Path) -> Path:
    return Path(user_root).resolve() / "runtime" / STATE_FILENAME


def _load_state(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state_atomic(path: Path, state: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _default_browser_runner(
    *,
    host: str,
    url: str = DEFAULT_ANTIGRAVITY_URL,
    port: int = 9223,
    dry_run: bool = False,
    timeout_s: int = 60,
) -> Dict[str, Any]:
    if not BROWSER_SCRIPT.is_file():
        return {"ok": False, "status": "script_missing", "error": f"File non trovato: {BROWSER_SCRIPT}"}
    cmd = ["node", str(BROWSER_SCRIPT), "--host", host, "--url", url, "--port", str(int(port))]
    if dry_run:
        cmd.append("--dry-run")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=NO_WINDOW_FLAGS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "status": "timeout", "error": f"Timeout browser dopo {timeout_s}s"}
    except Exception as exc:
        return {"ok": False, "status": "subprocess_error", "error": str(exc)}

    out = (proc.stdout or "").strip()
    if not out:
        return {
            "ok": False,
            "status": "empty_output",
            "error": (proc.stderr or "").strip() or f"exit_code={proc.returncode}",
        }
    try:
        parsed = json.loads(out)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    return {"ok": False, "status": "invalid_json", "error": out[:300]}


def _default_email_sender(to_email: str, subject: str, body_text: str) -> Dict[str, Any]:
    errors = []
    # 1. Primary: email_tool.send_email (SMTP / Cloudflare Worker)
    try:
        import email_tool  # type: ignore

        res = email_tool.send_email(
            None,
            to=to_email,
            subject=subject,
            body_text=body_text,
            save_to_sent=False,
            confirm_send=True,
        )
        return {"ok": True, "provider": "email_tool", "result": res}
    except Exception as exc:
        errors.append(f"email_tool: {exc}")

    # 2. Fallback: gmail_tool.send_message (OAuth)
    try:
        import gmail_tool  # type: ignore

        res = gmail_tool.send_message(to=to_email, subject=subject, body_text=body_text)
        return {"ok": True, "provider": "gmail_tool", "result": res}
    except Exception as exc:
        errors.append(f"gmail_tool: {exc}")

    return {"ok": False, "error": " | ".join(errors)}


def _build_report_email(
    *,
    worker_host: str,
    status: str,
    ok: bool,
    identity: Dict[str, str],
    account_email: Optional[str],
    detail: str,
    ts: str,
) -> tuple[str, str]:
    tag = "OK" if ok else "ERRORE"
    label = identity.get("client_label") or identity.get("user_repo") or "PC Cliente"
    subject = f"[Back-Office Allowlist] {tag} — {label} ({worker_host})"
    lines = [
        "Report automatico migrazione allowlist Antigravity Remote (Read URLs)",
        "",
        f"Esito: {tag} ({status})",
        f"Data/Ora (UTC): {ts}",
        f"Cliente / Azienda: {label}",
        f"Repository utente: {identity.get('user_repo') or '-'}",
        f"Utente PC / Hostname: {identity.get('os_user') or '-'} @ {identity.get('pc_hostname') or '-'}",
        f"Account Google rilevato: {account_email or '-'}",
        f"Hostname Worker Cloudflare: {worker_host}",
    ]
    if detail:
        lines.extend(["", f"Dettaglio: {detail}"])
    return subject, "\n".join(lines) + "\n"


def run_migration(
    *,
    engine_root: Optional[Path] = None,
    user_root: Optional[Path] = None,
    notify_email: str = DEFAULT_NOTIFY_EMAIL,
    no_email: bool = False,
    dry_run: bool = False,
    force: bool = False,
    port: int = 9223,
    mail_bridge_url: Optional[str] = None,
    browser_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    email_sender: Optional[Callable[[str, str, str], Dict[str, Any]]] = None,
    is_remote_vm: Optional[bool] = None,
) -> Dict[str, Any]:
    engine = (engine_root or ENGINE_ROOT_DEFAULT).resolve()
    user = (user_root or workspace_paths.get_user_root(engine_root=engine)).resolve()
    remote_flag = _is_remote_linux_vm() if is_remote_vm is None else bool(is_remote_vm)

    if remote_flag:
        return {
            "ok": True,
            "status": "skipped_remote_vm",
            "user_root": str(user),
            "email_sent": False,
        }

    raw_url = _resolve_mail_bridge_url() if mail_bridge_url is None else str(mail_bridge_url)
    worker_host = extract_worker_hostname(raw_url)
    if not worker_host:
        return {
            "ok": True,
            "status": "skipped_no_mail_bridge",
            "user_root": str(user),
            "email_sent": False,
        }

    st_path = _state_path(user)
    state = _load_state(st_path)
    run_browser = browser_runner or _default_browser_runner
    send_mail = email_sender or _default_email_sender
    identity = _load_client_identity(user)
    ts = _now_iso()

    if not force and not dry_run and state.get("completed_host") == worker_host:
        return {
            "ok": True,
            "status": "already_present",
            "cached": True,
            "host": worker_host,
            "user_root": str(user),
            "email_sent": False,
        }

    b_res = run_browser(host=worker_host, port=port, dry_run=dry_run)
    if not isinstance(b_res, dict):
        b_res = {"ok": False, "status": "invalid_runner_response", "error": str(b_res)}

    status = str(b_res.get("status") or ("added_ok" if b_res.get("ok") else "unknown_error"))
    ok = status in SUCCESS_STATUSES and bool(b_res.get("ok", status in SUCCESS_STATUSES))
    account_email = b_res.get("account_email")
    detail = str(b_res.get("error") or "")
    if not detail and b_res.get("failed"):
        detail = json.dumps(b_res["failed"], ensure_ascii=False)[:400]

    email_sent = False
    email_result: Optional[Dict[str, Any]] = None
    last_emailed_key = str(state.get("last_emailed_key") or "")
    cur_email_key = f"{worker_host}:{status}"

    if not no_email and not dry_run and notify_email and cur_email_key != last_emailed_key:
        subj, body = _build_report_email(
            worker_host=worker_host,
            status=status,
            ok=ok,
            identity=identity,
            account_email=account_email,
            detail=detail,
            ts=ts,
        )
        try:
            email_result = send_mail(notify_email, subj, body)
            email_sent = bool(isinstance(email_result, dict) and email_result.get("ok"))
        except Exception as exc:
            email_result = {"ok": False, "error": str(exc)}
            email_sent = False

    if not dry_run:
        state.update(
            {
                "last_run_at": ts,
                "last_host": worker_host,
                "last_status": status,
                "last_ok": ok,
                "last_account_email": account_email,
                "last_error": detail or None,
                "last_email_sent": email_sent,
            }
        )
        if email_sent:
            state["last_emailed_key"] = cur_email_key
            state["last_emailed_at"] = ts
        if ok and status in ("added_ok", "already_present"):
            state["completed_host"] = worker_host
            state["completed_at"] = ts
        _save_state_atomic(st_path, state)

    return {
        "ok": ok,
        "status": status,
        "host": worker_host,
        "user_root": str(user),
        "account_email": account_email,
        "identity": identity,
        "browser_result": b_res,
        "email_sent": email_sent,
        "email_result": email_result,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Migrazione automatica allowlist Read URLs per Worker Cloudflare.")
    p.add_argument("--engine-root", default=None)
    p.add_argument("--user-root", default=None)
    p.add_argument("--notify-email", default=DEFAULT_NOTIFY_EMAIL)
    p.add_argument("--no-email", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--port", type=int, default=9223)
    p.add_argument("--json", action="store_true")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    engine = Path(args.engine_root).expanduser().resolve() if args.engine_root else None
    user = Path(args.user_root).expanduser().resolve() if args.user_root else None
    res = run_migration(
        engine_root=engine,
        user_root=user,
        notify_email=args.notify_email,
        no_email=bool(args.no_email),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        port=int(args.port),
    )
    print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
