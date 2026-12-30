#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/agy_login_gate.py
-----------------------
Blocco obbligatorio, impossibile da saltare e auto-rimuovente per richiedere
agli utenti Telegram sulle 4 postazioni esistenti il login Google una-tantum
su `agy.exe` ("Andrea ha modificato il sistema Telegram e ti chiede di fare
un login Google una-tantum").

Sui PC dove Telegram non è configurato o dove `agy` è già autenticata resta
completamente invisibile (< 2 ms in cache, zero rete).
Zero dipendenze esterne (solo libreria standard Python).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT_DEFAULT = TOOLS_DIR.parent
for _p in (str(ENGINE_ROOT_DEFAULT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import agy_cli_setup  # noqa: E402
from tools import workspace_paths  # noqa: E402

STATE_FILENAME = "agy_login_gate_state.json"
AUTH_CACHE_TTL_SEC = 1800.0  # 30 min when authenticated (ultra-fast hook path)
UNAUTH_CACHE_TTL_SEC = 60.0  # 60s when unauthenticated (fast clearance after login)
TOAST_REPEAT_SEC = 1200.0  # Repeat Windows toast every 20 minutes until signed in

EVENT_SOURCE = "agy_login_gate"
EVENT_EXTERNAL_ID = "agy_login_gate:mandatory"
EVENT_RULE_ID = "agy_login_required"

NOTIFY_TITLE = "⚠️ Azione obbligatoria da Andrea — Login Telegram"
NOTIFY_BODY = (
    "Andrea ha modificato il sistema Telegram e ti chiede di fare un login Google una-tantum. "
    "Senza questo accesso il sistema Telegram non può funzionare."
)
NOTIFY_DETAIL = (
    "Andrea ha modificato il sistema Telegram per renderlo più affidabile e veloce.\n\n"
    "Serve un unico login Google di 10 secondi su questo computer: senza questo accesso "
    "il sistema Telegram non può funzionare.\n\n"
    "Clicca su «Accedi ora con Google (1 clic)», seleziona il tuo account nel browser "
    "e conferma su Continua / Consenti. Poi premi «Ho fatto — Verifica accesso» qui sotto "
    "e questo avviso sparirà per sempre."
)

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _is_remote_linux_vm() -> bool:
    try:
        from tools import runtime_env  # type: ignore

        return bool(runtime_env.is_remote_linux_vm())
    except Exception:
        return sys.platform != "win32" and Path("/home/antigravity").is_dir()


def _state_path(user_root: Path) -> Path:
    return Path(user_root).resolve() / "runtime" / STATE_FILENAME


def _load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state_atomic(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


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


def is_gate_required(
    user_root: Path | str | None = None,
    *,
    engine_root: Path | str | None = None,
    force_refresh: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Return whether the mandatory Google login gate must block this workstation."""
    eng = Path(engine_root).resolve() if engine_root else ENGINE_ROOT_DEFAULT
    usr = Path(user_root).resolve() if user_root else workspace_paths.get_user_root(engine_root=eng).resolve()
    now = float(time.time() if now_ts is None else now_ts)
    st_path = _state_path(usr)
    state = _load_state(st_path)

    if os.environ.get("BACKOFFICE_DISABLE_AGY_LOGIN_GATE", "").strip() == "1":
        return {
            "ok": True,
            "required": False,
            "reason": "disabled_by_env",
            "state_path": str(st_path),
            "last_event_id": state.get("last_event_id"),
            "last_toast_ts": float(state.get("last_toast_ts") or 0.0),
        }

    if os.environ.get("BACKOFFICE_FORCE_AGY_LOGIN_GATE", "").strip() == "1":
        return {
            "ok": True,
            "required": True,
            "forced": True,
            "telegram_configured": True,
            "installed": True,
            "authenticated": False,
            "path": agy_cli_setup.find_agy_binary(),
            "version": str(state.get("version") or ""),
            "state_path": str(st_path),
            "last_event_id": state.get("last_event_id"),
            "last_toast_ts": float(state.get("last_toast_ts") or 0.0),
        }

    if _is_remote_linux_vm():
        return {
            "ok": True,
            "required": False,
            "reason": "remote_vm",
            "state_path": str(st_path),
            "last_event_id": state.get("last_event_id"),
            "last_toast_ts": float(state.get("last_toast_ts") or 0.0),
        }

    tg_ok = _is_telegram_configured(usr)
    if not tg_ok:
        return {
            "ok": True,
            "required": False,
            "telegram_configured": False,
            "reason": "no_telegram",
            "state_path": str(st_path),
            "last_event_id": state.get("last_event_id"),
            "last_toast_ts": float(state.get("last_toast_ts") or 0.0),
        }

    checked_at = float(state.get("checked_at") or 0.0)
    cached_auth = state.get("authenticated")
    cached_inst = state.get("installed")
    ttl = AUTH_CACHE_TTL_SEC if cached_auth is True else UNAUTH_CACHE_TTL_SEC
    use_cache = (
        not force_refresh
        and cached_auth is not None
        and cached_inst is not None
        and (now - checked_at) < ttl
    )

    if use_cache:
        installed = bool(cached_inst)
        authenticated = bool(cached_auth)
        path_val = state.get("path")
        version = str(state.get("version") or "")
    else:
        st = agy_cli_setup.get_agy_status()
        installed = bool(st.get("installed"))
        authenticated = bool(st.get("authenticated"))
        path_val = st.get("path")
        version = str(st.get("version") or "")
        state["installed"] = installed
        state["authenticated"] = authenticated
        state["path"] = path_val
        state["version"] = version
        state["checked_at"] = now
        try:
            _save_state_atomic(st_path, state)
        except Exception:
            pass

    return {
        "ok": True,
        "required": not authenticated,
        "telegram_configured": True,
        "installed": installed,
        "authenticated": authenticated,
        "path": path_val,
        "version": version,
        "state_path": str(st_path),
        "last_event_id": state.get("last_event_id"),
        "last_toast_ts": float(state.get("last_toast_ts") or 0.0),
    }


def build_blocking_hook_message(status: dict[str, Any] | None = None) -> str:
    """Build the strict Zero-Tech blocking directive injected into every local chat turn."""
    _ = status
    return (
        "[BACKOFFICE_MANDATORY_AGY_LOGIN]\n"
        "BLOCCO TASSATIVO PRIORITARIO: Prima di eseguire qualsiasi richiesta dell'utente, "
        "su questo PC manca il login Google una-tantum richiesto da Andrea per il nuovo sistema Telegram.\n"
        "NON eseguire la richiesta originale finché il login non risulta verificato come completato.\n\n"
        "COSA FARE ADESSO:\n"
        "1. Se l'utente scrive che ha già completato l'accesso (es. «fatto», «ho fatto», «ok», «acceduto», «ho cliccato»):\n"
        "   - Esegui subito: `python tools/agy_login_gate.py verify --json`\n"
        "   - Se `authenticated` è `true`: ringrazia brevemente l'utente («Perfetto, accesso confermato!») e procedi subito con la sua richiesta.\n"
        "   - Se `authenticated` è ancora `false`: avvisalo gentilmente che l'accesso non risulta ancora completato, rilancia "
        "`python tools/agy_login_gate.py launch-login --json` e chiedigli di completare il clic su «Continua / Consenti» nel browser.\n"
        "2. In tutti gli altri casi (primo blocco o se cambia argomento senza aver fatto il login):\n"
        "   - Esegui subito: `python tools/agy_login_gate.py launch-login --json`\n"
        "   - Rifiuta con gentilezza ma fermezza di procedere con altre attività e rispondi ESCLUSIVAMENTE con questo messaggio "
        "chiaro in italiano Zero-Tech (MAI nominare CLI, agy, OAuth, token, script, JSON, hook o processi tecnici):\n"
        "   \"Prima di poter fare qualsiasi operazione, serve un passaggio obbligatorio di 10 secondi: "
        "Andrea ha modificato il sistema Telegram e ti chiede di fare un login Google una-tantum. "
        "Senza questo accesso il sistema Telegram non può funzionare e non posso procedere con altre attività.\n\n"
        "Ho appena aperto la pagina di accesso Google nel tuo browser: seleziona il tuo account e clicca su "
        "Continua / Consenti. Appena hai finito scrivimi «Fatto» qui in chat e riprendiamo subito!\""
    )


def evaluate_for_watcher(
    user_root: Path | str | None = None,
    *,
    engine_root: Path | str | None = None,
    now_ts: float | None = None,
    repeat_interval_sec: float = TOAST_REPEAT_SEC,
) -> dict[str, Any]:
    """Evaluate watcher notification + toast bombardment cadence."""
    now = float(time.time() if now_ts is None else now_ts)
    res = is_gate_required(
        user_root=user_root,
        engine_root=engine_root,
        force_refresh=True,
        now_ts=now,
    )
    last_ev_id = res.get("last_event_id")
    if not res.get("required"):
        return {
            **res,
            "should_notify": False,
            "should_toast": False,
            "should_clear_event_id": last_ev_id,
        }

    last_toast_ts = float(res.get("last_toast_ts") or 0.0)
    should_toast = (now - last_toast_ts) >= max(60.0, float(repeat_interval_sec))
    return {
        **res,
        "should_notify": True,
        "should_toast": should_toast,
        "should_clear_event_id": None,
        "title": NOTIFY_TITLE,
        "body": NOTIFY_BODY,
        "detail": NOTIFY_DETAIL,
    }


def mark_watcher_notified(
    state_path: Path,
    event_id: int,
    *,
    toasted: bool,
    now_ts: float | None = None,
) -> None:
    st = _load_state(state_path)
    st["last_event_id"] = int(event_id)
    if toasted:
        st["last_toast_ts"] = float(time.time() if now_ts is None else now_ts)
    _save_state_atomic(state_path, st)


def clear_watcher_notification(state_path: Path) -> None:
    st = _load_state(state_path)
    st["last_event_id"] = None
    st["last_toast_ts"] = 0.0
    _save_state_atomic(state_path, st)


def launch_login_flow() -> dict[str, Any]:
    """Install `agy.exe` if missing, then launch the detached Google OAuth sign-in flow."""
    st = agy_cli_setup.get_agy_status()
    if not st.get("installed"):
        inst = agy_cli_setup.install_agy_cli()
        if not inst.get("ok"):
            return {"ok": False, "status": "install_failed", "install": inst}
    return agy_cli_setup.launch_agy_login()


def verify_and_sync(
    user_root: Path | str | None = None,
    *,
    engine_root: Path | str | None = None,
) -> dict[str, Any]:
    """Force-verify auth status and clear any pinned Centro Notifiche alert if signed in."""
    eng = Path(engine_root).resolve() if engine_root else ENGINE_ROOT_DEFAULT
    usr = Path(user_root).resolve() if user_root else workspace_paths.get_user_root(engine_root=eng).resolve()
    res = is_gate_required(user_root=usr, engine_root=eng, force_refresh=True)
    cleared_event_id = None
    if res.get("authenticated") and res.get("last_event_id"):
        ev_id = int(res["last_event_id"])
        try:
            from tools.watcher import state_store as _ss  # type: ignore

            db_path = usr / "runtime" / "watcher_state.sqlite"
            if db_path.is_file():
                store = _ss.WatcherStateStore(db_path)
                store.mark_read(ev_id)
                cleared_event_id = ev_id
        except Exception:
            pass
        try:
            clear_watcher_notification(Path(res["state_path"]))
        except Exception:
            pass
    return {**res, "cleared_event_id": cleared_event_id}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Blocco obbligatorio login Google una-tantum per Telegram.")
    sub = p.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Verifica se il login obbligatorio e' ancora richiesto.")
    p_st.add_argument("--user-root", default=None)
    p_st.add_argument("--force", action="store_true")
    p_st.add_argument("--json", action="store_true")

    p_vf = sub.add_parser("verify", help="Riesegue la verifica login e rimuove l'avviso se autenticato.")
    p_vf.add_argument("--user-root", default=None)
    p_vf.add_argument("--json", action="store_true")

    p_lg = sub.add_parser("launch-login", help="Installa agy.exe se assente e apre il login Google nel browser.")
    p_lg.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "status":
        res = is_gate_required(user_root=args.user_root, force_refresh=bool(args.force))
    elif args.command == "verify":
        res = verify_and_sync(user_root=args.user_root)
    else:
        res = launch_login_flow()
    print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2), flush=True)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
