#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/telegram_users_manager.py
-------------------------------
Gestione unificata di `<USER_ROOT>/config/telegram_users.json` per whitelist,
associazioni ID Telegram, ban e strict_mode, con sincronizzazione Git selettiva.

Utilizza esclusivamente la libreria standard Python.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import user_repo_git  # noqa: E402
import workspace_paths  # noqa: E402


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


SCHEMA_VERSION = "1.0"
VALID_USER_ROLES = ("titolare", "amministrazione", "tecnico", "operatore")
DEFAULT_USER_ROLE = "titolare"
DEFAULT_BOT_ALLOWED_ROLES: Dict[str, List[str]] = {
    "assistant": ["titolare", "amministrazione", "tecnico", "operatore"],
    "manager": ["titolare", "amministrazione"],
}


def _utc_now_iso() -> str:
    """Restituisce il timestamp UTC corrente in formato ISO-8601."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_json(path: Path, data: Any) -> None:
    """Scrive JSON in modo atomico (`tmp` + `fsync` + `os.replace`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def normalize_name(value: str) -> str:
    """Normalizza un nome/cognome: strip, lowercase e collasso degli spazi multipli."""
    return " ".join((value or "").strip().lower().split())


def _clean_phone_chars(value: str) -> str:
    """Rimuove spazi, trattini, parentesi, punti e caratteri separatori."""
    cleaned = re.sub(r"[\s\-\(\)\.]+", "", (value or "").strip())
    return cleaned


def normalize_phone(value: str) -> str:
    """
    Normalizza un numero di telefono rimuovendo spazi, trattini, parentesi e punti.

    Converte eventuali prefissi internazionali espliciti `00` / `+` in forma
    numerica canonica mantenendo il prefisso nazionale quando presente.
    """
    cleaned = _clean_phone_chars(value)
    if not cleaned:
        return ""
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    elif cleaned.startswith("00") and len(cleaned) > 2:
        cleaned = cleaned[2:]
    return re.sub(r"\D+", "", cleaned)


def _is_compatible_local_without_39(local_part: str, explicit_intl: bool) -> bool:
    """
    Verifica se la parte locale dopo il prefisso `39` è compatibile con un
    numero nazionale reale senza generare falsi positivi su numeri corti.
    """
    if not local_part or not local_part.isdigit():
        return False
    if explicit_intl:
        return len(local_part) >= 6
    if local_part.startswith("0"):
        return 6 <= len(local_part) <= 11
    if local_part.startswith("3"):
        return 9 <= len(local_part) <= 10
    return len(local_part) >= 8


def phone_variants(value: str) -> set[str]:
    """
    Restituisce l'insieme delle forme confrontabili di un numero di telefono
    (forma completa e forma senza prefisso nazionale `39` se compatibile).
    """
    cleaned = _clean_phone_chars(value)
    if not cleaned:
        return set()

    explicit_39 = cleaned.startswith("+39") or cleaned.startswith("0039")
    digits = normalize_phone(cleaned)
    if not digits:
        return set()

    variants = {digits}
    if digits.startswith("39") and len(digits) > 2:
        local_part = digits[2:]
        if _is_compatible_local_without_39(local_part, explicit_intl=explicit_39):
            variants.add(local_part)
    elif _is_compatible_local_without_39(digits, explicit_intl=False):
        variants.add("39" + digits)

    return variants


def phones_match(phone_a: str, phone_b: str) -> bool:
    """Confronta due numeri di telefono gestendo `+39` / `0039` / `39` in sicurezza."""
    va = phone_variants(phone_a)
    vb = phone_variants(phone_b)
    if not va or not vb:
        return False
    return bool(va & vb)


def default_users_config(strict_mode: bool = False) -> Dict[str, Any]:
    """Restituisce uno schema vuoto valido per `telegram_users.json`."""
    return {
        "schema_version": SCHEMA_VERSION,
        "strict_mode": bool(strict_mode),
        "updated_at": _utc_now_iso(),
        "allowed": [],
        "banned": [],
    }


def normalize_user_role(raw: Any, default: str = DEFAULT_USER_ROLE) -> str:
    """Normalizza e valida un ruolo utente Telegram contro `VALID_USER_ROLES`."""
    if raw is None or str(raw).strip() == "":
        return default
    cleaned = str(raw).strip().lower()
    if cleaned not in VALID_USER_ROLES:
        raise ValueError(
            f"Ruolo utente non valido: {raw!r} (ammessi: {', '.join(VALID_USER_ROLES)})"
        )
    return cleaned


def _normalize_allowed_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizza un record nella lista `allowed` preservando campi essenziali e ruolo opzionale."""
    out: Dict[str, Any] = {
        "nome": str(rec.get("nome", "") or "").strip(),
        "cognome": str(rec.get("cognome", "") or "").strip(),
        "numero": str(rec.get("numero", "") or "").strip(),
        "id": str(rec.get("id", "") if rec.get("id") is not None else "").strip(),
    }
    raw_role = rec.get("role")
    if raw_role is not None and str(raw_role).strip() != "":
        out["role"] = normalize_user_role(raw_role)
    return out


def get_user_role(user_entry: Optional[Dict[str, Any]]) -> str:
    """Restituisce il ruolo normalizzato dell'utente (default retrocompatibile: `titolare`)."""
    if not isinstance(user_entry, dict):
        return DEFAULT_USER_ROLE
    raw_role = user_entry.get("role")
    if raw_role is None or str(raw_role).strip() == "":
        return DEFAULT_USER_ROLE
    try:
        return normalize_user_role(raw_role)
    except ValueError:
        return DEFAULT_USER_ROLE


def is_user_allowed_for_bot(
    user_entry: Optional[Dict[str, Any]],
    bot_role: str = "assistant",
    telegram_cfg: Optional[Dict[str, Any]] = None,
) -> bool:
    """Verifica se un utente `allowed` ha il ruolo richiesto per interagire col bot indicato."""
    norm_bot = str(bot_role or "assistant").strip().lower()
    if norm_bot in ("", "single", "auto"):
        norm_bot = "assistant"

    allowed_roles: Optional[List[str]] = None
    if isinstance(telegram_cfg, dict):
        bots = telegram_cfg.get("bots")
        if isinstance(bots, dict):
            bot_cfg = bots.get(norm_bot)
            if isinstance(bot_cfg, dict) and isinstance(bot_cfg.get("allowed_roles"), list):
                allowed_roles = [
                    str(r).strip().lower()
                    for r in bot_cfg["allowed_roles"]
                    if str(r).strip()
                ]

    if not allowed_roles:
        allowed_roles = DEFAULT_BOT_ALLOWED_ROLES.get(norm_bot, list(VALID_USER_ROLES))

    return get_user_role(user_entry) in set(allowed_roles)


def _load_telegram_cfg_for_root(user_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    try:
        u_root = Path(user_root).expanduser().resolve() if user_root else workspace_paths.get_user_root()
        prof_path = workspace_paths.get_profilo_azienda_json(user_root=u_root)
        if not prof_path.is_file():
            return {}
        data = json.loads(prof_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            canali = data.get("canali_comunicazione")
            if isinstance(canali, dict) and isinstance(canali.get("telegram"), dict):
                return canali["telegram"]
            if isinstance(data.get("telegram"), dict):
                return data["telegram"]
    except Exception:
        pass
    return {}


def get_authorized_chat_ids(
    user_root: Optional[Union[str, Path]] = None,
    bot_role: str = "manager",
    users_file: Optional[Union[str, Path]] = None,
    telegram_cfg: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Restituisce gli ID Telegram autorizzati per `bot_role` (esclusi banned e id vuoti)."""
    u_file = resolve_users_file(users_file=users_file, user_root=user_root)
    config = load_users_config(u_file)
    if not config:
        return []
    tg_cfg = telegram_cfg if isinstance(telegram_cfg, dict) else _load_telegram_cfg_for_root(user_root=user_root)
    banned_ids = {
        str(b.get("id", "")).strip()
        for b in (config.get("banned") or [])
        if isinstance(b, dict) and str(b.get("id", "")).strip()
    }
    authorized: set[str] = set()
    for entry in config.get("allowed") or []:
        if not isinstance(entry, dict):
            continue
        uid = str(entry.get("id", "")).strip()
        if not uid or uid in banned_ids:
            continue
        if is_user_allowed_for_bot(entry, bot_role=bot_role, telegram_cfg=tg_cfg):
            authorized.add(uid)
    return sorted(authorized)


def _normalize_banned_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizza un record nella lista `banned`."""
    return {
        "id": str(rec.get("id", "") if rec.get("id") is not None else "").strip(),
        "username": str(rec.get("username", "") or "").strip(),
        "reason": str(rec.get("reason", "") or "").strip(),
        "banned_at": str(rec.get("banned_at", "") or "").strip() or _utc_now_iso(),
    }


def normalize_users_config(raw: Any) -> Dict[str, Any]:
    """Normalizza un dizionario letto da `telegram_users.json` allo schema v1.0."""
    if not isinstance(raw, dict):
        return default_users_config()
    allowed_raw = raw.get("allowed")
    banned_raw = raw.get("banned")
    allowed = [
        _normalize_allowed_record(item)
        for item in (allowed_raw if isinstance(allowed_raw, list) else [])
        if isinstance(item, dict)
    ]
    banned = [
        _normalize_banned_record(item)
        for item in (banned_raw if isinstance(banned_raw, list) else [])
        if isinstance(item, dict) and str(item.get("id", "") or "").strip()
    ]
    return {
        "schema_version": str(raw.get("schema_version") or SCHEMA_VERSION),
        "strict_mode": bool(raw.get("strict_mode", False)),
        "updated_at": str(raw.get("updated_at") or _utc_now_iso()),
        "allowed": allowed,
        "banned": banned,
    }


def load_users_config(users_file: Path) -> Optional[Dict[str, Any]]:
    """
    Carica `telegram_users.json` se esiste ed è un JSON valido.

    Restituisce `None` se il file non esiste o non è leggibile/valido.
    """
    if not users_file.is_file():
        return None
    try:
        data = json.loads(users_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return normalize_users_config(data)


def save_users_config(users_file: Path, config: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizza, aggiorna `updated_at` e salva atomicamente `telegram_users.json`."""
    normalized = normalize_users_config(config)
    normalized["updated_at"] = _utc_now_iso()
    _atomic_write_json(users_file, normalized)
    return normalized


def resolve_users_file(
    users_file: Optional[Union[str, Path]] = None,
    user_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso di `telegram_users.json`."""
    if users_file is not None and str(users_file).strip():
        return Path(users_file).expanduser().resolve()
    u_root = Path(user_root).expanduser().resolve() if user_root else None
    return workspace_paths.get_telegram_users_json(user_root=u_root)


def resolve_user_root(
    users_file: Path,
    user_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve la root del repository utente a partire da `user_root` o `users_file`."""
    if user_root is not None and str(user_root).strip():
        return Path(user_root).expanduser().resolve()
    resolved = users_file.expanduser().resolve()
    if resolved.parent.name == "config":
        return resolved.parent.parent
    return workspace_paths.get_user_root()


def find_matching_allowed(
    config: Dict[str, Any],
    nome: str,
    cognome: str,
    numero: str,
    only_empty_id: bool = False,
) -> List[Dict[str, Any]]:
    """Restituisce i record `allowed` corrispondenti a nome, cognome e telefono."""
    target_nome = normalize_name(nome)
    target_cognome = normalize_name(cognome)
    matches: List[Dict[str, Any]] = []
    for rec in config.get("allowed", []):
        if not isinstance(rec, dict):
            continue
        if only_empty_id and str(rec.get("id", "")).strip() != "":
            continue
        if (
            normalize_name(rec.get("nome", "")) == target_nome
            and normalize_name(rec.get("cognome", "")) == target_cognome
            and phones_match(rec.get("numero", ""), numero)
        ):
            matches.append(rec)
    return matches


def summarize_users_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Calcola i contatori e gli insiemi ID da una configurazione `telegram_users.json`."""
    if not isinstance(config, dict):
        return {
            "exists": False,
            "strict_mode": False,
            "allowed_count": 0,
            "pending_empty_id_count": 0,
            "banned_count": 0,
            "allowed_ids": [],
            "banned_ids": [],
        }
    allowed = [r for r in config.get("allowed", []) if isinstance(r, dict)]
    banned = [r for r in config.get("banned", []) if isinstance(r, dict)]
    allowed_ids = sorted({str(r.get("id", "")).strip() for r in allowed if str(r.get("id", "")).strip()})
    banned_ids = sorted({str(r.get("id", "")).strip() for r in banned if str(r.get("id", "")).strip()})
    pending_empty_id_count = sum(1 for r in allowed if not str(r.get("id", "")).strip())
    return {
        "exists": True,
        "schema_version": config.get("schema_version", SCHEMA_VERSION),
        "strict_mode": bool(config.get("strict_mode", False)),
        "updated_at": config.get("updated_at"),
        "allowed_count": len(allowed),
        "pending_empty_id_count": pending_empty_id_count,
        "banned_count": len(banned),
        "allowed_ids": allowed_ids,
        "banned_ids": banned_ids,
    }


def _maybe_git_pull(
    user_root: Path,
    args: argparse.Namespace,
) -> Dict[str, Any]:
    """Esegue `ensure_git_pull_once` salvo `--no-git-pull`."""
    if getattr(args, "no_git_pull", False):
        return {"ok": True, "pulled": False, "skipped": True, "reason": "no_git_pull_flag"}
    state_dir = Path(args.state_dir).expanduser().resolve() if getattr(args, "state_dir", None) else None
    return user_repo_git.ensure_git_pull_once(
        user_root=user_root,
        state_dir=state_dir,
        force=bool(getattr(args, "force_git_pull", False)),
    )


def _maybe_git_commit_push(
    user_root: Path,
    users_file: Path,
    message: str,
    args: argparse.Namespace,
) -> Dict[str, Any]:
    """Esegue commit & push selettivo sul solo `telegram_users.json` se interno a `user_root`."""
    try:
        rel_path = users_file.resolve().relative_to(user_root.resolve()).as_posix()
    except ValueError:
        return {
            "ok": True,
            "committed": False,
            "pushed": False,
            "skipped": True,
            "reason": "users_file_outside_user_root",
        }
    return user_repo_git.commit_and_push_paths(
        user_root=user_root,
        rel_paths=[rel_path],
        message=message,
        push=not bool(getattr(args, "no_push", False)),
    )


def _is_duplicate_allowed_record(existing: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
    """Verifica se due record `allowed` rappresentano lo stesso utente/iscrizione."""
    cand_id = str(candidate.get("id", "")).strip()
    ex_id = str(existing.get("id", "")).strip()
    if cand_id and ex_id and cand_id == ex_id:
        return True
    return (
        normalize_name(existing.get("nome", "")) == normalize_name(candidate.get("nome", ""))
        and normalize_name(existing.get("cognome", "")) == normalize_name(candidate.get("cognome", ""))
        and phones_match(existing.get("numero", ""), candidate.get("numero", ""))
    )


def _parse_bool(val: str) -> bool:
    raw = str(val).strip().lower()
    if raw in {"1", "true", "yes", "on", "si", "sì"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise argparse.ArgumentTypeError(f"Valore booleano non valido: {val!r} (usa true|false)")


def _emit(payload: Dict[str, Any], as_json: bool = False) -> None:
    """Stampa il risultato su stdout (JSON formattato o compatto)."""
    if as_json:
        print(json.dumps(payload, ensure_ascii=False), flush=True)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    existing = load_users_config(users_file)
    existed_before = existing is not None
    config = existing if existing is not None else default_users_config(strict_mode=False)

    imported_count = 0
    skipped_duplicates = 0
    if args.users_json:
        raw_spec = args.users_json.strip()
        spec_path = Path(raw_spec).expanduser()
        if spec_path.is_file():
            parsed = json.loads(spec_path.read_text(encoding="utf-8"))
        else:
            parsed = json.loads(raw_spec)

        if isinstance(parsed, dict):
            if args.strict is None and "strict_mode" in parsed:
                config["strict_mode"] = bool(parsed.get("strict_mode"))
            entries = parsed.get("allowed", [])
        elif isinstance(parsed, list):
            entries = parsed
        else:
            _emit({"ok": False, "error": "invalid_users_json_format"}, as_json=args.json)
            return 1

        if not isinstance(entries, list):
            _emit({"ok": False, "error": "invalid_users_json_allowed_list"}, as_json=args.json)
            return 1

        for raw_entry in entries:
            if not isinstance(raw_entry, dict):
                continue
            cand = _normalize_allowed_record(raw_entry)
            if any(_is_duplicate_allowed_record(ex, cand) for ex in config["allowed"]):
                skipped_duplicates += 1
                continue
            config["allowed"].append(cand)
            imported_count += 1

    if args.strict is not None:
        config["strict_mode"] = bool(args.strict)

    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        "chore(telegram): init/update config/telegram_users.json",
        args,
    )
    summary = summarize_users_config(saved)
    _emit(
        {
            "ok": True,
            "action": "init",
            "existed_before": existed_before,
            "users_file": str(users_file),
            "user_root": str(user_root),
            "imported_count": imported_count,
            "skipped_duplicates": skipped_duplicates,
            **summary,
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    config = load_users_config(users_file)
    summary = summarize_users_config(config)
    _emit(
        {
            "ok": True,
            "action": "status",
            "users_file": str(users_file),
            "user_root": str(user_root),
            **summary,
            "allowed": config["allowed"] if config else [],
            "banned": config["banned"] if config else [],
            "git": git_pull_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_add_user(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    config = load_users_config(users_file) or default_users_config(strict_mode=False)
    if not (args.id or "").strip() and not (args.numero or "").strip():
        _emit(
            {
                "ok": False,
                "action": "add-user",
                "error": "missing_id_and_phone",
                "message": "Specifica --id (Telegram ID) oppure --numero di telefono.",
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 1

    rec_payload: Dict[str, Any] = {
        "nome": args.nome,
        "cognome": args.cognome or "",
        "numero": args.numero or "",
        "id": args.id or "",
    }
    if getattr(args, "role", None):
        rec_payload["role"] = args.role
    candidate = _normalize_allowed_record(rec_payload)

    if candidate["id"]:
        banned_ids = {str(b.get("id", "")).strip() for b in config["banned"]}
        if candidate["id"] in banned_ids:
            _emit(
                {
                    "ok": False,
                    "action": "add-user",
                    "error": "id_is_banned",
                    "id": candidate["id"],
                    "users_file": str(users_file),
                },
                as_json=args.json,
            )
            return 1

    if any(_is_duplicate_allowed_record(ex, candidate) for ex in config["allowed"]):
        _emit(
            {
                "ok": True,
                "action": "add-user",
                "added": False,
                "reason": "duplicate",
                "user": candidate,
                "users_file": str(users_file),
                "git_pull": git_pull_res,
            },
            as_json=args.json,
        )
        return 0

    config["allowed"].append(candidate)
    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        f"feat(telegram): add allowed user {candidate['nome']} {candidate['cognome']}".strip(),
        args,
    )
    _emit(
        {
            "ok": True,
            "action": "add-user",
            "added": True,
            "user": candidate,
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_auto_add_from_bot(args: argparse.Namespace) -> int:
    """Rileva l'ultimo mittente umano che ha scritto /start al bot (getUpdates read-only) e lo autorizza."""
    import urllib.error
    import urllib.request

    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        try:
            import credentials_manager  # noqa: E402

            cache = credentials_manager.load_secrets_cache() or {}
            env_map = cache.get("env") if isinstance(cache, dict) else {}
            if isinstance(env_map, dict):
                token = str(env_map.get("TELEGRAM_BOT_TOKEN") or "").strip()
        except Exception:
            token = ""

    if not token:
        _emit(
            {
                "ok": False,
                "action": "auto-add-from-bot",
                "error": "missing_bot_token",
                "message": "TELEGRAM_BOT_TOKEN non trovato nel Vault.",
            },
            as_json=args.json,
        )
        return 1

    limit = max(1, min(int(getattr(args, "limit", 20) or 20), 100))
    url = f"https://api.telegram.org/bot{token}/getUpdates?limit={limit}&timeout=0"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        _emit(
            {
                "ok": False,
                "action": "auto-add-from-bot",
                "error": "telegram_http_error",
                "message": f"Errore HTTP {exc.code} da Telegram getUpdates.",
            },
            as_json=args.json,
        )
        return 1
    except Exception as exc:
        _emit(
            {
                "ok": False,
                "action": "auto-add-from-bot",
                "error": "telegram_network_error",
                "message": str(exc),
            },
            as_json=args.json,
        )
        return 1

    updates = data.get("result") if isinstance(data, dict) else []
    if not isinstance(updates, list):
        updates = []

    latest_sender: Optional[Dict[str, Any]] = None
    for upd in reversed(updates):
        if not isinstance(upd, dict):
            continue
        msg = upd.get("message") or upd.get("edited_message") or upd.get("callback_query") or {}
        if not isinstance(msg, dict):
            continue
        sender = msg.get("from")
        if not isinstance(sender, dict) or sender.get("is_bot"):
            continue
        uid = sender.get("id")
        if uid is None or not str(uid).strip().isdigit():
            continue
        latest_sender = sender
        break

    if latest_sender is None:
        _emit(
            {
                "ok": False,
                "action": "auto-add-from-bot",
                "error": "no_updates_found",
                "message": "Nessun messaggio ricevuto dal bot: apri Telegram, cerca il tuo bot e premi Avvia (/start), poi riprova.",
            },
            as_json=args.json,
        )
        return 2

    uid_str = str(latest_sender["id"]).strip()
    first_name = str(latest_sender.get("first_name") or "").strip()
    last_name = str(latest_sender.get("last_name") or "").strip()
    username = str(latest_sender.get("username") or "").strip()
    nome = first_name or username or "Titolare"
    role = normalize_user_role(getattr(args, "role", None) or DEFAULT_USER_ROLE)

    config = load_users_config(users_file) or default_users_config(strict_mode=False)
    banned_ids = {str(b.get("id", "")).strip() for b in config["banned"]}
    if uid_str in banned_ids:
        _emit(
            {
                "ok": False,
                "action": "auto-add-from-bot",
                "error": "id_is_banned",
                "id": uid_str,
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 1

    candidate = _normalize_allowed_record(
        {
            "nome": nome,
            "cognome": last_name,
            "numero": "",
            "id": uid_str,
            "role": role,
        }
    )

    if any(str(ex.get("id", "")).strip() == uid_str for ex in config["allowed"]):
        _emit(
            {
                "ok": True,
                "action": "auto-add-from-bot",
                "added": False,
                "already_allowed": True,
                "user": candidate,
                "users_file": str(users_file),
                **summarize_users_config(config),
                "git_pull": git_pull_res,
            },
            as_json=args.json,
        )
        return 0

    config["allowed"].append(candidate)
    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        f"feat(telegram): auto-add allowed user {candidate['nome']} ({uid_str})".strip(),
        args,
    )
    _emit(
        {
            "ok": True,
            "action": "auto-add-from-bot",
            "added": True,
            "already_allowed": False,
            "user": candidate,
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_match(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    config = load_users_config(users_file)
    if config is None:
        _emit(
            {
                "ok": True,
                "action": "match",
                "exists": False,
                "matched": False,
                "count": 0,
                "matches": [],
                "users_file": str(users_file),
                "git_pull": git_pull_res,
            },
            as_json=args.json,
        )
        return 0

    matches = find_matching_allowed(
        config,
        nome=args.nome,
        cognome=args.cognome,
        numero=args.numero,
        only_empty_id=bool(args.only_empty_id),
    )
    _emit(
        {
            "ok": True,
            "action": "match",
            "exists": True,
            "matched": len(matches) > 0,
            "count": len(matches),
            "matches": matches,
            "only_empty_id": bool(args.only_empty_id),
            "users_file": str(users_file),
            "git_pull": git_pull_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_bind_id(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    tid = str(args.id or "").strip()
    if not tid:
        _emit({"ok": False, "action": "bind-id", "error": "empty_telegram_id"}, as_json=args.json)
        return 1

    config = load_users_config(users_file)
    if config is None:
        _emit(
            {
                "ok": False,
                "action": "bind-id",
                "error": "users_file_not_found",
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 1

    banned_ids = {str(b.get("id", "")).strip() for b in config["banned"]}
    if tid in banned_ids:
        _emit(
            {
                "ok": False,
                "action": "bind-id",
                "error": "id_is_banned",
                "id": tid,
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 1

    already_assigned = [
        rec for rec in config["allowed"] if str(rec.get("id", "")).strip() == tid
    ]
    if already_assigned:
        _emit(
            {
                "ok": False,
                "action": "bind-id",
                "error": "id_already_assigned",
                "id": tid,
                "assigned_to": already_assigned[0],
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 1

    matches = find_matching_allowed(
        config,
        nome=args.nome,
        cognome=args.cognome,
        numero=args.numero,
        only_empty_id=True,
    )
    if len(matches) == 0:
        _emit(
            {
                "ok": False,
                "action": "bind-id",
                "error": "no_matching_pending_user",
                "users_file": str(users_file),
                "git_pull": git_pull_res,
            },
            as_json=args.json,
        )
        return 1
    if len(matches) > 1:
        _emit(
            {
                "ok": False,
                "action": "bind-id",
                "error": "ambiguous_matches",
                "match_count": len(matches),
                "matches": matches,
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 1

    matches[0]["id"] = tid
    if getattr(args, "role", None):
        matches[0]["role"] = normalize_user_role(args.role)
    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        f"feat(telegram): bind id {tid} to {matches[0]['nome']} {matches[0]['cognome']}".strip(),
        args,
    )
    _emit(
        {
            "ok": True,
            "action": "bind-id",
            "bound": True,
            "user": matches[0],
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_ban(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    tid = str(args.id or "").strip()
    if not tid:
        _emit({"ok": False, "action": "ban", "error": "empty_telegram_id"}, as_json=args.json)
        return 1

    config = load_users_config(users_file) or default_users_config(strict_mode=False)

    unbound_count = 0
    new_allowed: List[Dict[str, Any]] = []
    for rec in config["allowed"]:
        if str(rec.get("id", "")).strip() == tid:
            unbound_count += 1
            if rec.get("nome") or rec.get("cognome") or rec.get("numero"):
                rec = dict(rec)
                rec["id"] = ""
                new_allowed.append(rec)
        else:
            new_allowed.append(rec)
    config["allowed"] = new_allowed

    now_iso = _utc_now_iso()
    existing_ban = next((b for b in config["banned"] if str(b.get("id", "")).strip() == tid), None)
    if existing_ban is not None:
        if args.username is not None:
            existing_ban["username"] = args.username.strip()
        if args.reason is not None:
            existing_ban["reason"] = args.reason.strip()
        existing_ban["banned_at"] = now_iso
        ban_record = existing_ban
        already_banned = True
    else:
        ban_record = {
            "id": tid,
            "username": (args.username or "").strip(),
            "reason": (args.reason or "").strip(),
            "banned_at": now_iso,
        }
        config["banned"].append(ban_record)
        already_banned = False

    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        f"chore(telegram): ban id {tid}",
        args,
    )
    _emit(
        {
            "ok": True,
            "action": "ban",
            "already_banned": already_banned,
            "unbound_from_allowed": unbound_count,
            "banned_record": ban_record,
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_unban(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    tid = str(args.id or "").strip()
    if not tid:
        _emit({"ok": False, "action": "unban", "error": "empty_telegram_id"}, as_json=args.json)
        return 1

    config = load_users_config(users_file)
    if config is None:
        _emit(
            {
                "ok": True,
                "action": "unban",
                "removed": False,
                "reason": "users_file_not_found",
                "users_file": str(users_file),
            },
            as_json=args.json,
        )
        return 0

    before = len(config["banned"])
    config["banned"] = [b for b in config["banned"] if str(b.get("id", "")).strip() != tid]
    removed = len(config["banned"]) < before

    if removed:
        saved = save_users_config(users_file, config)
        git_push_res = _maybe_git_commit_push(
            user_root,
            users_file,
            f"chore(telegram): unban id {tid}",
            args,
        )
    else:
        saved = config
        git_push_res = {"ok": True, "committed": False, "pushed": False, "skipped": True, "reason": "not_banned"}

    _emit(
        {
            "ok": True,
            "action": "unban",
            "id": tid,
            "removed": removed,
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_set_strict(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    config = load_users_config(users_file) or default_users_config(strict_mode=args.enabled)
    config["strict_mode"] = bool(args.enabled)
    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        f"chore(telegram): set strict_mode={str(bool(args.enabled)).lower()}",
        args,
    )
    _emit(
        {
            "ok": True,
            "action": "set-strict",
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_set_role(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    git_pull_res = _maybe_git_pull(user_root, args)

    config = load_users_config(users_file)
    if config is None:
        _emit({"ok": False, "action": "set-role", "error": "users_file_not_found", "users_file": str(users_file)}, as_json=args.json)
        return 1

    new_role = normalize_user_role(args.role)
    tid = str(getattr(args, "id", "") or "").strip()
    targets: List[Dict[str, Any]] = []
    if tid:
        targets = [r for r in config["allowed"] if str(r.get("id", "")).strip() == tid]
    elif args.nome and args.cognome and args.numero is not None:
        targets = find_matching_allowed(config, nome=args.nome, cognome=args.cognome, numero=args.numero, only_empty_id=False)
    else:
        _emit({"ok": False, "action": "set-role", "error": "specify_id_or_identity"}, as_json=args.json)
        return 1

    if not targets:
        _emit({"ok": False, "action": "set-role", "error": "user_not_found", "users_file": str(users_file)}, as_json=args.json)
        return 1
    if len(targets) > 1:
        _emit({"ok": False, "action": "set-role", "error": "ambiguous_matches", "match_count": len(targets)}, as_json=args.json)
        return 1

    targets[0]["role"] = new_role
    saved = save_users_config(users_file, config)
    git_push_res = _maybe_git_commit_push(
        user_root,
        users_file,
        f"chore(telegram): set role={new_role} for {targets[0].get('nome', '')} {targets[0].get('cognome', '')}".strip(),
        args,
    )
    _emit(
        {
            "ok": True,
            "action": "set-role",
            "user": targets[0],
            "role": new_role,
            "users_file": str(users_file),
            **summarize_users_config(saved),
            "git_pull": git_pull_res,
            "git_commit": git_push_res,
        },
        as_json=args.json,
    )
    return 0


def cmd_reset_git_session(args: argparse.Namespace) -> int:
    users_file = resolve_users_file(args.users_file, args.user_root)
    user_root = resolve_user_root(users_file, args.user_root)
    state_dir = Path(args.state_dir).expanduser().resolve() if args.state_dir else None
    res = user_repo_git.reset_git_pull_session(user_root=user_root, state_dir=state_dir)
    _emit({"ok": True, "action": "reset-git-session", **res}, as_json=args.json)
    return 0


def _add_common_flags(target: argparse.ArgumentParser, suppress_defaults: bool = False) -> None:
    d_none = argparse.SUPPRESS if suppress_defaults else None
    d_false = argparse.SUPPRESS if suppress_defaults else False
    target.add_argument("--users-file", default=d_none, help="Percorso esplicito a telegram_users.json")
    target.add_argument("--user-root", default=d_none, help="Root del repository utente (<USER_ROOT>)")
    target.add_argument("--state-dir", default=d_none, help="Directory marker sessione Git")
    target.add_argument("--no-git-pull", action="store_true", default=d_false, help="Salta ensure_git_pull_once")
    target.add_argument("--force-git-pull", action="store_true", default=d_false, help="Forza git pull ignorando la cache di sessione")
    target.add_argument("--no-push", action="store_true", default=d_false, help="Esegue commit locale senza git push")
    target.add_argument("--json", action="store_true", default=d_false, help="Output JSON compatto su una riga")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gestione unificata di config/telegram_users.json (whitelist, bind-id, ban, strict_mode)."
    )
    _add_common_flags(parser, suppress_defaults=False)

    sub_common = argparse.ArgumentParser(add_help=False)
    _add_common_flags(sub_common, suppress_defaults=True)

    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", parents=[sub_common], help="Inizializza o aggiorna telegram_users.json")
    p_init.add_argument("--strict", type=_parse_bool, default=None, help="Imposta strict_mode (true|false)")
    p_init.add_argument("--users-json", default=None, help="Stringa JSON o percorso file JSON con utenti iniziali")

    sub.add_parser("status", parents=[sub_common], help="Mostra lo stato di telegram_users.json e git")

    p_add = sub.add_parser("add-user", parents=[sub_common], help="Aggiunge un utente alla whitelist allowed")
    p_add.add_argument("--nome", required=True, help="Nome utente")
    p_add.add_argument("--cognome", default="", help="Cognome utente (opzionale se --id valorizzato)")
    p_add.add_argument("--numero", default="", help="Numero di telefono (opzionale se --id valorizzato)")
    p_add.add_argument("--id", default="", help="Telegram user/chat ID (opzionale)")
    p_add.add_argument("--role", choices=list(VALID_USER_ROLES), default=None, help="Ruolo ACL opzionale (default retrocompatibile: titolare)")

    p_auto = sub.add_parser("auto-add-from-bot", parents=[sub_common], help="Rileva l'ultimo mittente umano dal bot (getUpdates read-only) e lo aggiunge alla whitelist")
    p_auto.add_argument("--role", choices=list(VALID_USER_ROLES), default=DEFAULT_USER_ROLE, help="Ruolo ACL da assegnare (default: titolare)")
    p_auto.add_argument("--limit", type=int, default=20, help="Numero massimo di update Telegram da ispezionare (default: 20)")

    p_match = sub.add_parser("match", parents=[sub_common], help="Verifica corrispondenza in allowed")
    p_match.add_argument("--nome", required=True, help="Nome utente")
    p_match.add_argument("--cognome", required=True, help="Cognome utente")
    p_match.add_argument("--numero", required=True, help="Numero di telefono")
    p_match.add_argument("--only-empty-id", action="store_true", help="Filtra solo record con id vuoto")

    p_bind = sub.add_parser("bind-id", parents=[sub_common], help="Associa un Telegram ID a un utente pending in allowed")
    p_bind.add_argument("--nome", required=True, help="Nome utente")
    p_bind.add_argument("--cognome", required=True, help="Cognome utente")
    p_bind.add_argument("--numero", required=True, help="Numero di telefono")
    p_bind.add_argument("--id", required=True, help="Telegram ID da associare")
    p_bind.add_argument("--role", choices=list(VALID_USER_ROLES), default=None, help="Ruolo ACL opzionale da assegnare al binding")

    p_role = sub.add_parser("set-role", parents=[sub_common], help="Aggiorna il ruolo ACL di un utente in allowed")
    p_role.add_argument("--id", default="", help="Telegram ID utente")
    p_role.add_argument("--nome", default="", help="Nome utente (se senza --id)")
    p_role.add_argument("--cognome", default="", help="Cognome utente (se senza --id)")
    p_role.add_argument("--numero", default=None, help="Numero di telefono (se senza --id)")
    p_role.add_argument("--role", required=True, choices=list(VALID_USER_ROLES), help="Nuovo ruolo ACL")

    p_ban = sub.add_parser("ban", parents=[sub_common], help="Banna un Telegram ID e rimuove eventuale associazione")
    p_ban.add_argument("--id", required=True, help="Telegram ID da bannare")
    p_ban.add_argument("--username", default=None, help="Username Telegram opzionale")
    p_ban.add_argument("--reason", default=None, help="Motivo del ban opzionale")

    p_unban = sub.add_parser("unban", parents=[sub_common], help="Rimuove un Telegram ID dalla lista banned")
    p_unban.add_argument("--id", required=True, help="Telegram ID da sbannare")

    p_strict = sub.add_parser("set-strict", parents=[sub_common], help="Imposta strict_mode true|false")
    p_strict.add_argument("--enabled", required=True, type=_parse_bool, help="true|false")

    sub.add_parser("reset-git-session", parents=[sub_common], help="Azzera il marker git pull di sessione")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "init": cmd_init,
        "status": cmd_status,
        "add-user": cmd_add_user,
        "auto-add-from-bot": cmd_auto_add_from_bot,
        "match": cmd_match,
        "bind-id": cmd_bind_id,
        "set-role": cmd_set_role,
        "ban": cmd_ban,
        "unban": cmd_unban,
        "set-strict": cmd_set_strict,
        "reset-git-session": cmd_reset_git_session,
    }
    handler = handlers.get(args.command)
    if handler is None:
        return 1
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
