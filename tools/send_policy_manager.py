#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/send_policy_manager.py
----------------------------
Gestione configurabile per singolo canale del fermo di conferma invio
(Safe Drafts by Default) e del promemoria conversazionale gentile.

Canali supportati (tutti con `require_confirmation: true` di default):
- `whatsapp`: Messaggi tramite WhatsApp Web
- `telegram`: Messaggi su Telegram Web e chat personali
- `email`:    Email ordinarie (Gmail e caselle aziendali)
- `pec`:      Posta Elettronica Certificata (valore legale)

Regole di throttling del promemoria conversazionale:
- Massimo 1 promemoria ogni 7 giorni per singolo canale (`PROMPT_COOLDOWN_DAYS = 7`)
- Massimo 5 promemoria totali per singolo canale (`MAX_PROMPTS_PER_CHANNEL = 5`)
- Dopo il 5° promemoria (o se l'invio diretto è già attivo), `should_offer_auto_send`
  è sempre `False`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import workspace_paths  # noqa: E402

SCHEMA_VERSION = 1
PROMPT_COOLDOWN_DAYS = 7
MAX_PROMPTS_PER_CHANNEL = 5
CONFIG_FILENAME = "send_policy.json"

CHANNEL_ORDER: Tuple[str, ...] = ("whatsapp", "telegram", "email", "pec")

CHANNEL_DEFINITIONS: Dict[str, Dict[str, str]] = {
    "whatsapp": {
        "label": "WhatsApp",
        "description": "Messaggi tramite WhatsApp Web",
    },
    "telegram": {
        "label": "Telegram",
        "description": "Messaggi su Telegram Web e chat personali",
    },
    "email": {
        "label": "Email",
        "description": "Email ordinarie (Gmail e caselle aziendali)",
    },
    "pec": {
        "label": "PEC",
        "description": "Posta Elettronica Certificata (valore legale)",
    },
}

_CHANNEL_ALIASES: Dict[str, str] = {
    "whatsapp": "whatsapp",
    "wa": "whatsapp",
    "whatsapp_web": "whatsapp",
    "telegram": "telegram",
    "tg": "telegram",
    "telegram_web": "telegram",
    "email": "email",
    "mail": "email",
    "gmail": "email",
    "posta": "email",
    "pec": "pec",
    "posta certificata": "pec",
    "posta_certificata": "pec",
}


def normalize_channel(channel: str) -> str:
    raw = str(channel or "").strip().lower()
    norm = _CHANNEL_ALIASES.get(raw)
    if not norm:
        raise ValueError(
            f"Canale non supportato: '{channel}'. Canali validi: {', '.join(CHANNEL_ORDER)}."
        )
    return norm


def _utc_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _format_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(raw: Any) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _default_channel_entry() -> Dict[str, Any]:
    return {
        "require_confirmation": True,
        "prompt_count": 0,
        "last_prompted_at": None,
        "updated_at": None,
    }


def _default_policy() -> Dict[str, Any]:
    return {
        "version": SCHEMA_VERSION,
        "channels": {ch: _default_channel_entry() for ch in CHANNEL_ORDER},
    }


def get_policy_path(user_root: Optional[Path | str] = None) -> Path:
    cfg_dir = workspace_paths.get_user_config_dir(
        engine_root=REPO_ROOT,
        user_root=user_root,
    )
    return cfg_dir / CONFIG_FILENAME


def _normalize_policy_dict(raw: Any) -> Dict[str, Any]:
    out = _default_policy()
    if not isinstance(raw, dict):
        return out
    src_channels = raw.get("channels") if isinstance(raw.get("channels"), dict) else {}
    for ch in CHANNEL_ORDER:
        entry = src_channels.get(ch)
        if not isinstance(entry, dict):
            continue
        req = entry.get("require_confirmation")
        req_bool = True if req is None else bool(req)
        try:
            pc = max(0, int(entry.get("prompt_count") or 0))
        except Exception:
            pc = 0
        last_p = entry.get("last_prompted_at")
        last_p_str = str(last_p).strip() if isinstance(last_p, str) and last_p.strip() else None
        upd = entry.get("updated_at")
        upd_str = str(upd).strip() if isinstance(upd, str) and upd.strip() else None
        out["channels"][ch] = {
            "require_confirmation": req_bool,
            "prompt_count": pc,
            "last_prompted_at": last_p_str,
            "updated_at": upd_str,
        }
    return out


def load_send_policy(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    """Legge la policy di invio da `<USER_ROOT>/config/send_policy.json` (fail-safe)."""
    try:
        path = get_policy_path(user_root=user_root)
        if not path.is_file():
            return _default_policy()
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        return _normalize_policy_dict(raw)
    except Exception:
        return _default_policy()


def save_send_policy(data: Dict[str, Any], user_root: Optional[Path | str] = None) -> Path:
    """Salva atomicamente la policy in `<USER_ROOT>/config/send_policy.json`."""
    normalized = _normalize_policy_dict(data)
    path = get_policy_path(user_root=user_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)
    return path


def _build_channel_view(
    channel: str,
    entry: Dict[str, Any],
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now_dt = _utc_now(now)
    meta = CHANNEL_DEFINITIONS[channel]
    req = bool(entry.get("require_confirmation", True))
    prompt_count = max(0, int(entry.get("prompt_count") or 0))
    prompts_remaining = max(0, MAX_PROMPTS_PER_CHANNEL - prompt_count)
    last_raw = entry.get("last_prompted_at")
    last_dt = _parse_iso(last_raw)

    cooldown_active = False
    next_prompt_after: Optional[str] = None
    if last_dt is not None:
        next_dt = last_dt + timedelta(days=PROMPT_COOLDOWN_DAYS)
        if now_dt < next_dt:
            cooldown_active = True
            next_prompt_after = _format_iso(next_dt)

    should_offer = bool(req and prompt_count < MAX_PROMPTS_PER_CHANNEL and not cooldown_active)
    suggested_hint = (
        f"Piccola nota: se per {meta['label']} preferisci che le prossime volte io invii "
        f"direttamente senza chiederti una seconda conferma, dimmelo pure e te lo imposto subito "
        f"(puoi comunque riattivare la conferma quando vuoi)."
        if should_offer
        else None
    )

    return {
        "channel": channel,
        "label": meta["label"],
        "description": meta["description"],
        "require_confirmation": req,
        "auto_send_allowed": not req,
        "prompt_count": prompt_count,
        "max_prompts": MAX_PROMPTS_PER_CHANNEL,
        "prompts_remaining": prompts_remaining,
        "last_prompted_at": _format_iso(last_dt) if last_dt is not None else None,
        "cooldown_days": PROMPT_COOLDOWN_DAYS,
        "cooldown_active": cooldown_active,
        "next_prompt_after": next_prompt_after,
        "should_offer_auto_send": should_offer,
        "suggested_hint": suggested_hint,
        "updated_at": entry.get("updated_at"),
    }


def get_channel_policy(
    channel: str,
    user_root: Optional[Path | str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    ch = normalize_channel(channel)
    data = load_send_policy(user_root=user_root)
    entry = data["channels"].get(ch) or _default_channel_entry()
    return _build_channel_view(ch, entry, now=now)


def is_confirmation_required(
    channel: str,
    user_root: Optional[Path | str] = None,
) -> bool:
    """Ritorna True se il canale richiede conferma prima dell'invio (fail-safe: True)."""
    try:
        return bool(get_channel_policy(channel, user_root=user_root)["require_confirmation"])
    except Exception:
        return True


def set_channel_confirmation(
    channel: str,
    require_confirmation: bool,
    user_root: Optional[Path | str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    ch = normalize_channel(channel)
    now_dt = _utc_now(now)
    data = load_send_policy(user_root=user_root)
    entry = data["channels"].setdefault(ch, _default_channel_entry())
    entry["require_confirmation"] = bool(require_confirmation)
    entry["updated_at"] = _format_iso(now_dt)
    save_send_policy(data, user_root=user_root)
    return _build_channel_view(ch, entry, now=now_dt)


def reset_all_confirmations(
    user_root: Optional[Path | str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now_dt = _utc_now(now)
    now_iso = _format_iso(now_dt)
    data = load_send_policy(user_root=user_root)
    for ch in CHANNEL_ORDER:
        entry = data["channels"].setdefault(ch, _default_channel_entry())
        entry["require_confirmation"] = True
        entry["updated_at"] = now_iso
    save_send_policy(data, user_root=user_root)
    return build_settings_summary(user_root=user_root, now=now_dt)


def record_auto_send_prompt(
    channel: str,
    user_root: Optional[Path | str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    ch = normalize_channel(channel)
    now_dt = _utc_now(now)
    now_iso = _format_iso(now_dt)
    data = load_send_policy(user_root=user_root)
    entry = data["channels"].setdefault(ch, _default_channel_entry())
    entry["prompt_count"] = max(0, int(entry.get("prompt_count") or 0)) + 1
    entry["last_prompted_at"] = now_iso
    entry["updated_at"] = now_iso
    save_send_policy(data, user_root=user_root)
    return _build_channel_view(ch, entry, now=now_dt)


def reset_prompts(
    channel: Optional[str] = None,
    user_root: Optional[Path | str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now_dt = _utc_now(now)
    now_iso = _format_iso(now_dt)
    data = load_send_policy(user_root=user_root)
    targets = [normalize_channel(channel)] if channel else list(CHANNEL_ORDER)
    for ch in targets:
        entry = data["channels"].setdefault(ch, _default_channel_entry())
        entry["prompt_count"] = 0
        entry["last_prompted_at"] = None
        entry["updated_at"] = now_iso
    save_send_policy(data, user_root=user_root)
    return build_settings_summary(user_root=user_root, now=now_dt)


def build_settings_summary(
    user_root: Optional[Path | str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    data = load_send_policy(user_root=user_root)
    channels_list: List[Dict[str, Any]] = []
    any_auto = False
    for ch in CHANNEL_ORDER:
        view = _build_channel_view(ch, data["channels"].get(ch) or _default_channel_entry(), now=now)
        if not view["require_confirmation"]:
            any_auto = True
        channels_list.append(view)
    return {
        "channels": channels_list,
        "any_auto_send": any_auto,
        "cooldown_days": PROMPT_COOLDOWN_DAYS,
        "max_prompts": MAX_PROMPTS_PER_CHANNEL,
        "policy_path": str(get_policy_path(user_root=user_root)),
    }


def _parse_bool_arg(raw: str) -> bool:
    s = str(raw or "").strip().lower()
    if s in ("1", "true", "yes", "si", "sì", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise argparse.ArgumentTypeError(f"Valore booleano non valido: '{raw}' (usa true/false).")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="send_policy_manager.py",
        description="Gestione fermo di conferma invio per canale (WhatsApp, Telegram, Email, PEC).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Mostra lo stato della policy per tutti i canali o un canale.")
    p_st.add_argument("--channel", default=None, help="Canale opzionale (whatsapp, telegram, email, pec).")
    p_st.add_argument("--user-root", default=None, help="Override opzionale <USER_ROOT>.")
    p_st.add_argument("--json", action="store_true", help="Output JSON.")

    p_ck = sub.add_parser("check-send", help="Verifica se un canale richiede conferma e se proporre l'invio diretto.")
    p_ck.add_argument("--channel", required=True, help="Canale (whatsapp, telegram, email, pec).")
    p_ck.add_argument("--user-root", default=None, help="Override opzionale <USER_ROOT>.")
    p_ck.add_argument("--json", action="store_true", help="Output JSON.")

    p_set = sub.add_parser("set", help="Attiva o disattiva la conferma prima dell'invio su un canale.")
    p_set.add_argument("--channel", required=True, help="Canale (whatsapp, telegram, email, pec).")
    grp = p_set.add_mutually_exclusive_group(required=True)
    grp.add_argument("--require-confirmation", type=_parse_bool_arg, default=None, help="true = conferma attiva, false = invio diretto.")
    grp.add_argument("--auto-send", type=_parse_bool_arg, default=None, help="true = invio diretto, false = conferma attiva.")
    p_set.add_argument("--user-root", default=None, help="Override opzionale <USER_ROOT>.")
    p_set.add_argument("--json", action="store_true", help="Output JSON.")

    p_rec = sub.add_parser("record-prompt", help="Registra l'avvenuto promemoria gentile per un canale (cooldown 7gg, max 5).")
    p_rec.add_argument("--channel", required=True, help="Canale (whatsapp, telegram, email, pec).")
    p_rec.add_argument("--user-root", default=None, help="Override opzionale <USER_ROOT>.")
    p_rec.add_argument("--json", action="store_true", help="Output JSON.")

    p_rst = sub.add_parser("reset-prompts", help="Azzera il contatore promemoria su uno o tutti i canali.")
    p_rst.add_argument("--channel", default=None, help="Canale opzionale (se omesso, azzera tutti).")
    p_rst.add_argument("--user-root", default=None, help="Override opzionale <USER_ROOT>.")
    p_rst.add_argument("--json", action="store_true", help="Output JSON.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    user_root = getattr(args, "user_root", None)

    try:
        if args.command == "status":
            if args.channel:
                res: Dict[str, Any] = {"ok": True, **get_channel_policy(args.channel, user_root=user_root)}
            else:
                res = {"ok": True, **build_settings_summary(user_root=user_root)}
        elif args.command == "check-send":
            res = {"ok": True, **get_channel_policy(args.channel, user_root=user_root)}
        elif args.command == "set":
            req_val = (
                bool(args.require_confirmation)
                if args.require_confirmation is not None
                else (not bool(args.auto_send))
            )
            res = {"ok": True, **set_channel_confirmation(args.channel, req_val, user_root=user_root)}
        elif args.command == "record-prompt":
            res = {"ok": True, **record_auto_send_prompt(args.channel, user_root=user_root)}
        elif args.command == "reset-prompts":
            res = {"ok": True, **reset_prompts(channel=args.channel, user_root=user_root)}
        else:
            res = {"ok": False, "error": f"Comando non riconosciuto: {args.command}"}
    except Exception as exc:
        err_out = {"ok": False, "error": str(exc)}
        print(json.dumps(err_out, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
