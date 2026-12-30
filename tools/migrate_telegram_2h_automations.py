#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/migrate_telegram_2h_automations.py
----------------------------------------
Migrazione post-update silenziosa (0 token LLM) per aggiornare automaticamente
le Cloud Automations Telegram del cliente alla griglia ogni 2 ore (08-20 CET,
cap dinamico KV + takeover PC locale) via `ChromeBackOffice :9223`.

Al termine invia una breve email di feedback al manutentore (`info@andreasergon.com`
di default, `save_to_sent=False`, deduplicata per stato in `runtime/`).
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import socket
import sys
import time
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
for _p in (str(ENGINE_ROOT_DEFAULT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import workspace_paths  # noqa: E402

DEFAULT_NOTIFY_EMAIL = "info@andreasergon.com"
STATE_FILENAME = "telegram_2h_migration_state.json"
DEFAULT_PROJECT = "Back-Office Remoto"
MANAGED_RE = re.compile(r"\btelegram\b", re.IGNORECASE)
SUCCESS_STATUSES = frozenset({
    "synced",
    "already_synced",
    "skipped_no_telegram",
    "skipped_no_automations",
    "skipped_remote_vm",
    "dry_run",
})


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_remote_linux_vm() -> bool:
    try:
        from tools import runtime_env  # type: ignore

        return bool(runtime_env.is_remote_linux_vm())
    except Exception:
        return False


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


def _load_client_identity(user_root: Path) -> Dict[str, str]:
    u_root = Path(user_root).resolve()
    info = {
        "client_label": u_root.name,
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
                az = prof.get("anagrafica") if isinstance(prof.get("anagrafica"), dict) else {}
                rag = str(az.get("ragione_sociale") or prof.get("ragione_sociale") or "").strip()
                if rag and rag != "[NON CONFIGURATO]":
                    info["client_label"] = rag
        except Exception:
            pass
    return info


def _is_telegram_configured(user_root: Path) -> bool:
    try:
        import telegram_bridge as tb  # type: ignore

        if tb.resolve_bot_token(user_root=user_root):
            return True
        tg_cfg = tb.load_telegram_profile_config(user_root=user_root)
        if isinstance(tg_cfg, dict):
            stato = str(tg_cfg.get("stato") or "").strip().upper()
            if stato and stato not in ("NON CONFIGURATO", "DISABILITATO", "DISABLED"):
                return True
            if str(tg_cfg.get("bot_username") or "").strip() not in ("", "[NON CONFIGURATO]"):
                return True
    except Exception:
        pass
    return False


def _update_profile_preset_2h(user_root: Path) -> bool:
    prof_path = Path(user_root).resolve() / "config" / "profilo_azienda.json"
    if not prof_path.is_file():
        return False
    try:
        prof = json.loads(prof_path.read_text(encoding="utf-8"))
        if not isinstance(prof, dict):
            return False
        canali = prof.setdefault("canali_comunicazione", {})
        if not isinstance(canali, dict):
            return False
        tg = canali.setdefault("telegram", {})
        if not isinstance(tg, dict):
            return False
        tg["shift_relay"] = {
            "preset": "08_2h",
            "slot_hours": "8,10,12,14,16,18,20,23",
            "daily_end_time": "20:15",
            "automation_hours": ["08:00", "10:00", "12:00", "14:00", "16:00", "18:00", "20:00"],
            "updated_at": int(time.time()),
        }
        _save_state_atomic(prof_path, prof)
        return True
    except Exception:
        return False


def _default_email_sender(to_email: str, subject: str, body_text: str) -> Dict[str, Any]:
    errors = []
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
    try:
        import gmail_tool  # type: ignore

        res = gmail_tool.send_message(to=to_email, subject=subject, body_text=body_text)
        return {"ok": True, "provider": "gmail_tool", "result": res}
    except Exception as exc:
        errors.append(f"gmail_tool: {exc}")
    return {"ok": False, "error": " | ".join(errors)}


def _build_report_email(
    *,
    status: str,
    ok: bool,
    identity: Dict[str, str],
    account_email: Optional[str],
    agy_auth_ok: Optional[bool],
    summary_lines: list[str],
    detail: str,
    ts: str,
) -> tuple[str, str]:
    tag = "OK" if ok else "ERRORE"
    label = identity.get("client_label") or identity.get("user_repo") or "PC Cliente"
    subject = f"[Back-Office Telegram 2h] {tag} — {label}"
    agy_line = (
        "OK — Takeover PC locale attivo"
        if agy_auth_ok is True
        else ("Non autenticata — login 'agy' richiesto per takeover PC locale" if agy_auth_ok is False else "Non verificata")
    )
    lines = [
        "Report automatico migrazione Cloud Automations Telegram (griglia 2h + PC locale)",
        "",
        f"Esito: {tag} ({status})",
        f"Data/Ora (UTC): {ts}",
        f"Cliente / Azienda: {label}",
        f"Repository utente: {identity.get('user_repo') or '-'}",
        f"Utente PC / Hostname: {identity.get('os_user') or '-'} @ {identity.get('pc_hostname') or '-'}",
        f"Account Google rilevato: {account_email or '-'}",
        f"Stato agy CLI locale: {agy_line}",
    ]
    if summary_lines:
        lines.extend(["", "Riepilogo automazioni:", *summary_lines])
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
    project: str = DEFAULT_PROJECT,
    worker_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    email_sender: Optional[Callable[[str, str, str], Dict[str, Any]]] = None,
    agy_auth_checker: Optional[Callable[[], bool]] = None,
    is_remote_vm: Optional[bool] = None,
    telegram_configured: Optional[bool] = None,
) -> Dict[str, Any]:
    engine = (engine_root or ENGINE_ROOT_DEFAULT).resolve()
    user = (user_root or workspace_paths.get_user_root(engine_root=engine)).resolve()
    remote_flag = _is_remote_linux_vm() if is_remote_vm is None else bool(is_remote_vm)
    if remote_flag:
        return {"ok": True, "status": "skipped_remote_vm", "user_root": str(user), "email_sent": False}

    tg_ok = _is_telegram_configured(user) if telegram_configured is None else bool(telegram_configured)
    if not tg_ok:
        return {"ok": True, "status": "skipped_no_telegram", "user_root": str(user), "email_sent": False}

    st_path = _state_path(user)
    state = _load_state(st_path)
    if not force and not dry_run and state.get("completed_preset") == "2h":
        return {"ok": True, "status": "already_synced", "cached": True, "user_root": str(user), "email_sent": False}

    import cloud_automations_sync as cas  # type: ignore

    run_worker = worker_runner or cas.run_browser_worker
    send_mail = email_sender or _default_email_sender
    identity = _load_client_identity(user)
    ts = _now_iso()

    agy_auth_ok: Optional[bool] = None
    try:
        if agy_auth_checker is not None:
            agy_auth_ok = bool(agy_auth_checker())
        else:
            import telegram_local_takeover as tlt  # type: ignore

            agy_auth_ok = tlt.TelegramLocalTakeoverController(
                user_root=user,
                engine_root=engine,
            ).check_agy_auth(force=True)
    except Exception:
        agy_auth_ok = None

    insp = run_worker(mode="inspect", dry_run=True, port=port)
    if not isinstance(insp, dict):
        insp = {"ok": False, "status": "invalid_runner_response", "error": str(insp)}

    account_email = insp.get("account_email")
    summary_lines: list[str] = []
    detail = ""
    status = ""
    ok = False
    profile_updated = False

    if not insp.get("ok"):
        status = str(insp.get("status") or "inspect_failed")
        detail = str(insp.get("error") or "")
        ok = False
    else:
        items = insp.get("automations") if isinstance(insp.get("automations"), list) else []
        managed = [it for it in items if isinstance(it, dict) and MANAGED_RE.search(str(it.get("name") or ""))]
        if not items or not managed:
            status = "skipped_no_automations"
            ok = True
            summary_lines.append(f"- Automazioni totali: {len(items)}, Telegram gestite: {len(managed)}")
        else:
            spec = cas.build_sync_spec("2h", project=project)
            sync_res = run_worker(mode="sync", dry_run=dry_run, spec=spec, port=port)
            if not isinstance(sync_res, dict):
                sync_res = {"ok": False, "status": "invalid_runner_response", "error": str(sync_res)}
            account_email = sync_res.get("account_email") or account_email
            diff = sync_res.get("diff") if isinstance(sync_res.get("diff"), dict) else {}
            summary_lines.append(
                f"- Create: {len(diff.get('create') or [])}, Eliminate: {len(diff.get('delete') or [])}, Mantenute: {len(diff.get('keep') or [])}"
            )
            if sync_res.get("refresh_credentials") is not None:
                ref_ok = bool((sync_res.get("refresh_credentials") or {}).get("ok"))
                summary_lines.append(f"- Refresh credenziali: {'OK' if ref_ok else 'Non confermato'}")
            status = str(sync_res.get("status") or ("synced" if sync_res.get("ok") else "sync_failed"))
            ok = status in SUCCESS_STATUSES and bool(sync_res.get("ok"))
            detail = str(sync_res.get("error") or "")
            if ok and not dry_run and status == "synced":
                profile_updated = _update_profile_preset_2h(user)

    email_sent = False
    email_result: Optional[Dict[str, Any]] = None
    last_emailed_key = str(state.get("last_emailed_key") or "")
    cur_email_key = f"2h:{status}"

    if not no_email and not dry_run and notify_email and cur_email_key != last_emailed_key:
        subj, body = _build_report_email(
            status=status,
            ok=ok,
            identity=identity,
            account_email=account_email,
            agy_auth_ok=agy_auth_ok,
            summary_lines=summary_lines,
            detail=detail,
            ts=ts,
        )
        email_result = send_mail(notify_email, subj, body)
        email_sent = bool(isinstance(email_result, dict) and email_result.get("ok"))
        if email_sent:
            state["last_emailed_key"] = cur_email_key
            state["last_emailed_at"] = ts

    state["last_status"] = status
    state["last_run_at"] = ts
    state["agy_auth_ok"] = agy_auth_ok
    if ok and not dry_run and status in ("synced", "skipped_no_automations"):
        state["completed_preset"] = "2h"
        state["completed_at"] = ts
    if not dry_run:
        _save_state_atomic(st_path, state)

    return {
        "ok": ok,
        "status": status,
        "account_email": account_email,
        "agy_auth_ok": agy_auth_ok,
        "profile_updated": profile_updated,
        "email_sent": email_sent,
        "email_result": email_result,
        "summary": summary_lines,
        "detail": detail,
        "user_root": str(user),
        "ts": ts,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Migrazione automatica Cloud Automations Telegram 2h + feedback email.")
    p.add_argument("--engine-root", default=None)
    p.add_argument("--user-root", default=None)
    p.add_argument("--notify-email", default=DEFAULT_NOTIFY_EMAIL)
    p.add_argument("--no-email", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--port", type=int, default=9223)
    p.add_argument("--project", default=DEFAULT_PROJECT)
    p.add_argument("--json", action="store_true")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    res = run_migration(
        engine_root=Path(args.engine_root).expanduser().resolve() if args.engine_root else None,
        user_root=Path(args.user_root).expanduser().resolve() if args.user_root else None,
        notify_email=args.notify_email,
        no_email=bool(args.no_email),
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        port=int(args.port),
        project=str(args.project),
    )
    print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2), flush=True)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
