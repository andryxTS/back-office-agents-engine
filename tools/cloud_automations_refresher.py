#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/cloud_automations_refresher.py
------------------------------------
Macchina a stati deterministica (0 token LLM) per il rinnovo periodico delle
credenziali Cloud Automations su Antigravity Web:
  https://antigravity.google.com/remote/sidecars

Comandi CLI:
  status   Mostra lo stato persistito corrente [--json]
  check    Esegue un controllo dry-run in background [--expected-email ...] [--json]
  run      Esegue il rinnovo se dovuto (o --force) [--dry-run] [--expected-email ...] [--json]
  resume   Riattiva manualmente il monitoraggio se sospeso [--json]
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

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
ENGINE_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import workspace_paths  # noqa: E402

AUTOMATIONS_URL = "https://antigravity.google.com/remote/sidecars"
DEFAULT_REFRESH_INTERVAL_DAYS = 6
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BACKOFF_MINUTES: Tuple[int, ...] = (30, 120, 240)
DEFAULT_NOTIFY_COOLDOWN_HOURS = 24
DEFAULT_KV_RESUME_CHECK_HOURS = 12
STATE_FILENAME = "cloud_automations_refresh_state.json"
BROWSER_SCRIPT = TOOLS_DIR / "cloud_automations_refresh_browser.cjs"
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

AUTH_FAST_NOTIFY_STATUSES = {
    "login_required",
    "wrong_account",
    "oauth_prompt_required",
}


def _utc_now(now_dt: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now_dt is not None:
        if now_dt.tzinfo is None:
            return now_dt.replace(tzinfo=datetime.timezone.utc)
        return now_dt.astimezone(datetime.timezone.utc)
    return datetime.datetime.now(datetime.timezone.utc)


def _iso_utc(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(raw: Any) -> Optional[datetime.datetime]:
    txt = str(raw or "").strip()
    if not txt:
        return None
    try:
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def get_state_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=Path(user_root).resolve()) / STATE_FILENAME


def default_state() -> Dict[str, Any]:
    return {
        "last_refreshed_at": None,
        "last_attempt_at": None,
        "last_status": None,
        "last_account_email": None,
        "last_toast_text": None,
        "last_error": None,
        "consecutive_failures": 0,
        "next_retry_at": None,
        "paused_by_user": False,
        "pause_reason": None,
        "paused_since": None,
        "last_kv_check_at": None,
        "last_notify_at": None,
        "last_notify_event_id": None,
    }


def load_state(state_path: Path) -> Dict[str, Any]:
    st = default_state()
    if not state_path.is_file():
        return st
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            st.update(data)
    except Exception:
        pass
    return st


def save_state_atomic(state_path: Path, state: Dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_name(f".{state_path.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, state_path)


def _extract_cfg(rules_cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    raw = (rules_cfg or {}).get("cloud_automations_refresh")
    return raw if isinstance(raw, dict) else {}


def is_telegram_relay_configured(
    user_root: Path,
    rules_cfg: Optional[Dict[str, Any]] = None,
    state: Optional[Dict[str, Any]] = None,
) -> bool:
    cfg = _extract_cfg(rules_cfg)
    if cfg.get("enabled") is False:
        return False
    if cfg.get("enabled") is True:
        return True
    if state and state.get("last_refreshed_at"):
        return True
    profile_path = Path(user_root).resolve() / "config" / "profilo_azienda.json"
    if profile_path.is_file():
        try:
            prof = json.loads(profile_path.read_text(encoding="utf-8"))
            tg = ((prof.get("canali_comunicazione") or {}).get("telegram")) if isinstance(prof, dict) else None
            if isinstance(tg, dict):
                if tg.get("enabled") is True or tg.get("attivo") is True:
                    return True
                if any(str(tg.get(k) or "").strip() for k in ("bot_username", "mode", "project_name")):
                    return True
            elif tg:
                return True
        except Exception:
            pass
    return False


def _default_kv_checker() -> Dict[str, Any]:
    try:
        import telegram_shift_relay as tsr  # type: ignore

        res = tsr._cf_presence_status("tg_shift_relay", timeout=5)
        return res if isinstance(res, dict) else {"ok": False}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _is_kv_shift_active(kv_res: Dict[str, Any], paused_since: Optional[datetime.datetime]) -> bool:
    if not isinstance(kv_res, dict) or not kv_res.get("ok"):
        return False
    if kv_res.get("active") is True:
        return True
    if paused_since is not None:
        upd = _parse_iso(kv_res.get("updated_at") or (kv_res.get("meta") or {}).get("updated_at"))
        if upd is not None and upd > paused_since:
            return True
    return False


def _default_browser_runner(
    *,
    url: str,
    dry_run: bool = False,
    expected_email: str = "",
    port: int = 9223,
    timeout_s: int = 45,
) -> Dict[str, Any]:
    if not BROWSER_SCRIPT.is_file():
        return {"ok": False, "status": "script_missing", "error": f"File non trovato: {BROWSER_SCRIPT}"}
    node_exe = workspace_paths.resolve_node_exe("node")
    if not node_exe:
        return {
            "ok": False,
            "status": "node_missing",
            "error": "Eseguibile Node.js non trovato (verifica BACKOFFICE_NODE_EXE, PATH, fnm o installazione Node.js).",
        }
    cmd = [node_exe, str(BROWSER_SCRIPT), "--url", str(url), "--port", str(int(port))]
    if dry_run:
        cmd.append("--dry-run")
    if expected_email:
        cmd.extend(["--expected-email", str(expected_email)])
    env = dict(os.environ)
    env.setdefault("BACKOFFICE_PYTHON", sys.executable)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            creationflags=NO_WINDOW_FLAGS,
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
    return {
        "ok": False,
        "status": "invalid_json",
        "error": out[:300],
    }


def _build_notification_payload(status: str, url: str, detail: str = "") -> Dict[str, Any]:
    title = "Rinnovo accesso assistente Telegram richiesto"
    body = (
        "Non è stato possibile aggiornare automaticamente l'accesso alle automazioni remote. "
        "Apri la pagina indicata e clicca «Refresh all credentials»."
    )
    if status == "wrong_account":
        body = (
            "Il browser dedicato risulta collegato a un account Google diverso da quello dell'assistente Telegram. "
            "Apri la pagina indicata, verifica l'account e clicca «Refresh all credentials»."
        )
    elif status in ("login_required", "oauth_prompt_required"):
        body = (
            "Per mantenere attivo l'assistente Telegram serve una rapida conferma di accesso su Antigravity Web. "
            "Apri la pagina indicata, accedi e clicca «Refresh all credentials»."
        )
    steps = [
        "Apri la pagina delle automazioni remote tramite il pulsante qui sotto.",
        "Controlla di essere collegato all'account Google dell'assistente Telegram.",
        "Clicca il pulsante «Refresh all credentials» in alto a destra.",
    ]
    return {
        "notification_title": title,
        "notification_body": body,
        "notification_detail": detail or body,
        "action_url": url,
        "steps": steps,
    }


def mark_watcher_notified(
    state_path: Path,
    event_id: int,
    *,
    now_dt: Optional[datetime.datetime] = None,
) -> None:
    st = load_state(state_path)
    st["last_notify_at"] = _iso_utc(_utc_now(now_dt))
    st["last_notify_event_id"] = int(event_id)
    save_state_atomic(state_path, st)


def evaluate_for_watcher(
    *,
    user_root: Path,
    rules_cfg: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    force: bool = False,
    expected_email: str = "",
    now_dt: Optional[datetime.datetime] = None,
    browser_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    kv_checker: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    now = _utc_now(now_dt)
    user_root = Path(user_root).resolve()
    state_path = get_state_path(user_root)
    st = load_state(state_path)
    cfg = _extract_cfg(rules_cfg)

    url = str(cfg.get("url") or AUTOMATIONS_URL).strip() or AUTOMATIONS_URL
    interval_days = max(1, int(cfg.get("interval_days") or DEFAULT_REFRESH_INTERVAL_DAYS))
    max_retries = max(1, int(cfg.get("max_retries") or DEFAULT_MAX_RETRIES))
    notify_cooldown_h = max(1, int(cfg.get("notify_cooldown_hours") or DEFAULT_NOTIFY_COOLDOWN_HOURS))
    kv_resume_h = max(1, int(cfg.get("kv_resume_check_hours") or DEFAULT_KV_RESUME_CHECK_HOURS))
    eff_expected_email = str(expected_email or cfg.get("expected_email") or "").strip()

    if not force and not is_telegram_relay_configured(user_root, rules_cfg=rules_cfg, state=st):
        return {
            "ok": True,
            "skipped": True,
            "reason": "telegram_not_configured",
            "state_path": str(state_path),
            "should_notify": False,
        }

    check_kv = kv_checker or _default_kv_checker
    run_browser = browser_runner or _default_browser_runner

    # Auto-resume via Cloudflare KV quando sospeso dall'utente
    if st.get("paused_by_user") and not force:
        last_kv = _parse_iso(st.get("last_kv_check_at"))
        kv_due = last_kv is None or (now - last_kv) >= datetime.timedelta(hours=kv_resume_h)
        if not kv_due:
            return {
                "ok": True,
                "skipped": True,
                "reason": "paused_by_user",
                "pause_reason": st.get("pause_reason"),
                "state_path": str(state_path),
                "should_notify": False,
            }
        kv_res = check_kv()
        st["last_kv_check_at"] = _iso_utc(now)
        paused_since = _parse_iso(st.get("paused_since"))
        if _is_kv_shift_active(kv_res, paused_since):
            st["paused_by_user"] = False
            st["pause_reason"] = None
            st["paused_since"] = None
            st["consecutive_failures"] = 0
            st["next_retry_at"] = None
            if not dry_run:
                save_state_atomic(state_path, st)
        else:
            if not dry_run:
                save_state_atomic(state_path, st)
            return {
                "ok": True,
                "skipped": True,
                "reason": "paused_by_user",
                "pause_reason": st.get("pause_reason"),
                "kv_active": False,
                "state_path": str(state_path),
                "should_notify": False,
            }

    # Controlla se è il momento di eseguire il refresh
    if not force:
        last_ref = _parse_iso(st.get("last_refreshed_at"))
        next_retry = _parse_iso(st.get("next_retry_at"))
        failures = int(st.get("consecutive_failures") or 0)
        if failures > 0 and next_retry is not None:
            if now < next_retry:
                return {
                    "ok": True,
                    "skipped": True,
                    "reason": "retry_backoff",
                    "next_retry_at": _iso_utc(next_retry),
                    "consecutive_failures": failures,
                    "state_path": str(state_path),
                    "should_notify": False,
                }
        elif last_ref is not None and (now - last_ref) < datetime.timedelta(days=interval_days):
            return {
                "ok": True,
                "skipped": True,
                "reason": "not_due",
                "last_refreshed_at": _iso_utc(last_ref),
                "next_due_at": _iso_utc(last_ref + datetime.timedelta(days=interval_days)),
                "state_path": str(state_path),
                "should_notify": False,
            }

    # Esegue il worker browser deterministico
    try:
        b_res = run_browser(
            url=url,
            dry_run=dry_run,
            expected_email=eff_expected_email,
        )
        if not isinstance(b_res, dict):
            b_res = {"ok": False, "status": "invalid_runner_response", "error": str(b_res)}
    except Exception as exc:
        b_res = {"ok": False, "status": "runner_exception", "error": str(exc)}

    status = str(b_res.get("status") or ("refreshed_ok" if b_res.get("ok") else "unknown_error"))
    st["last_attempt_at"] = _iso_utc(now)
    st["last_status"] = status
    if b_res.get("account_email"):
        st["last_account_email"] = b_res.get("account_email")

    out: Dict[str, Any] = {
        "ok": bool(b_res.get("ok")),
        "status": status,
        "skipped": False,
        "dry_run": dry_run,
        "state_path": str(state_path),
        "browser_result": b_res,
        "should_notify": False,
        "reset_notification_event_id": None,
        "action_url": url,
    }

    if dry_run:
        return out

    # Caso 1: Refresh confermato (toast o HTTP 200)
    if status in ("refreshed_ok", "refreshed_ok_http"):
        prev_notify_id = st.get("last_notify_event_id")
        st["last_refreshed_at"] = _iso_utc(now)
        st["last_toast_text"] = b_res.get("toast_text")
        st["last_error"] = None
        st["consecutive_failures"] = 0
        st["next_retry_at"] = None
        st["paused_by_user"] = False
        st["pause_reason"] = None
        st["paused_since"] = None
        if prev_notify_id:
            out["reset_notification_event_id"] = int(prev_notify_id)
            st["last_notify_event_id"] = None
        save_state_atomic(state_path, st)
        out["ok"] = True
        out["last_refreshed_at"] = st["last_refreshed_at"]
        return out

    # Caso 2: Tutte le automazioni risultano disattivate dall'utente
    if status == "all_paused":
        st["paused_by_user"] = True
        st["pause_reason"] = "all_paused"
        st["paused_since"] = _iso_utc(now)
        st["consecutive_failures"] = 0
        st["next_retry_at"] = None
        st["last_error"] = None
        save_state_atomic(state_path, st)
        out["ok"] = True
        out["paused_by_user"] = True
        return out

    # Caso 3: 0 automazioni trovate — distingui staffetta spenta vs account sbagliato
    if status == "no_automations_found":
        kv_res = check_kv()
        st["last_kv_check_at"] = _iso_utc(now)
        kv_active = _is_kv_shift_active(kv_res, None)
        if not kv_active and not eff_expected_email:
            st["paused_by_user"] = True
            st["pause_reason"] = "no_automations_found"
            st["paused_since"] = _iso_utc(now)
            st["consecutive_failures"] = 0
            st["next_retry_at"] = None
            st["last_error"] = None
            save_state_atomic(state_path, st)
            out["ok"] = True
            out["paused_by_user"] = True
            out["kv_active"] = False
            return out
        # Altrimenti tratta come anomalia (es. account Google sbagliato)
        status = "wrong_account" if kv_active else "no_automations_found"
        st["last_status"] = status
        out["status"] = status
        out["kv_active"] = kv_active

    # Caso 4: Errore / login richiesto / popup OAuth / toast mancante -> retry + fallback notifica
    failures = int(st.get("consecutive_failures") or 0) + 1
    st["consecutive_failures"] = failures
    st["last_error"] = str(b_res.get("error") or b_res.get("toast_text") or status)

    idx = min(failures - 1, len(DEFAULT_RETRY_BACKOFF_MINUTES) - 1)
    backoff_min = DEFAULT_RETRY_BACKOFF_MINUTES[idx]
    st["next_retry_at"] = _iso_utc(now + datetime.timedelta(minutes=backoff_min))

    notify_threshold = min(2, max_retries) if status in AUTH_FAST_NOTIFY_STATUSES else max_retries
    last_notify = _parse_iso(st.get("last_notify_at"))
    cooldown_ok = last_notify is None or (now - last_notify) >= datetime.timedelta(hours=notify_cooldown_h)

    if failures >= notify_threshold and cooldown_ok:
        notif = _build_notification_payload(status, url, detail=st["last_error"] or "")
        out.update(notif)
        out["should_notify"] = True
        out["external_id"] = f"cloud_auto_refresh:{now.strftime('%Y-%m-%d')}:{status}"

    save_state_atomic(state_path, st)
    out["ok"] = False
    out["consecutive_failures"] = failures
    out["next_retry_at"] = st["next_retry_at"]
    return out


def _print_result(payload: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"ok={payload.get('ok')} status={payload.get('status') or payload.get('reason')}")
        if payload.get("last_refreshed_at"):
            print(f"last_refreshed_at={payload['last_refreshed_at']}")
        if payload.get("next_retry_at"):
            print(f"next_retry_at={payload['next_retry_at']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Rinnovo automatico credenziali Cloud Automations (0 token).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="Mostra lo stato persistito.")
    p_status.add_argument("--json", action="store_true")

    p_check = sub.add_parser("check", help="Esegue un controllo dry-run in background.")
    p_check.add_argument("--expected-email", default="")
    p_check.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="Esegue il rinnovo (se dovuto o con --force).")
    p_run.add_argument("--force", action="store_true")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--expected-email", default="")
    p_run.add_argument("--json", action="store_true")

    p_resume = sub.add_parser("resume", help="Riattiva il monitoraggio sospeso.")
    p_resume.add_argument("--json", action="store_true")

    args = parser.parse_args()
    user_root = workspace_paths.get_user_root()
    state_path = get_state_path(user_root)

    if args.cmd == "status":
        st = load_state(state_path)
        _print_result({"ok": True, "state_path": str(state_path), "state": st}, args.json)
        return 0

    if args.cmd == "resume":
        st = load_state(state_path)
        st["paused_by_user"] = False
        st["pause_reason"] = None
        st["paused_since"] = None
        st["consecutive_failures"] = 0
        st["next_retry_at"] = None
        save_state_atomic(state_path, st)
        _print_result({"ok": True, "status": "resumed", "state_path": str(state_path), "state": st}, args.json)
        return 0

    if args.cmd == "check":
        res = evaluate_for_watcher(
            user_root=user_root,
            dry_run=True,
            force=True,
            expected_email=args.expected_email,
        )
        _print_result(res, args.json)
        return 0 if res.get("ok") else 1

    if args.cmd == "run":
        res = evaluate_for_watcher(
            user_root=user_root,
            dry_run=bool(args.dry_run),
            force=bool(args.force),
            expected_email=args.expected_email,
        )
        _print_result(res, args.json)
        return 0 if res.get("ok") else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
