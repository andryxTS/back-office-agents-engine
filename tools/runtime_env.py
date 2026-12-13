#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/runtime_env.py
--------------------
Rilevamento runtime deterministico (Windows/macOS locale vs VM Linux remota)
e risoluzione della modalità di trasporto email (`direct` vs `worker`).

100% Python stdlib, zero dipendenze esterne.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

VALID_MAIL_TRANSPORTS = ("auto", "direct", "worker")


def is_remote_linux_vm() -> bool:
    """
    Rileva se il processo è in esecuzione in una VM Linux remota Antigravity.

    Priorità:
    1. Override esplicito `BACKOFFICE_ENV`: `"remote"` -> True, `"local"` -> False.
    2. Su Linux (`sys.platform.startswith("linux")`): True se presente almeno un
       segnale tipico della sandbox remota (`/home/antigravity`, `/shared/user/.gemini`,
       `USER=antigravity`, `ANTIGRAVITY_REMOTE=1|true|yes`, oppure assenza di `DISPLAY`).
    3. Su Windows (`win32`) e macOS (`darwin`): sempre False salvo `BACKOFFICE_ENV=remote`.
    """
    env_override = os.environ.get("BACKOFFICE_ENV", "").strip().lower()
    if env_override == "remote":
        return True
    if env_override == "local":
        return False

    if not sys.platform.startswith("linux"):
        return False

    if Path.home() == Path("/home/antigravity"):
        return True
    if Path("/shared/user/.gemini").exists():
        return True
    if os.environ.get("USER") == "antigravity":
        return True
    if os.environ.get("ANTIGRAVITY_REMOTE", "").strip().lower() in ("1", "true", "yes"):
        return True
    if not os.environ.get("DISPLAY"):
        return True

    return False


def _normalize_transport(value: Optional[str], source: str) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    if not cleaned:
        return None
    if cleaned not in VALID_MAIL_TRANSPORTS:
        raise ValueError(
            f"Valore mail transport non valido ({source}): '{value}'. "
            f"Valori validi: {', '.join(VALID_MAIL_TRANSPORTS)}."
        )
    return cleaned


def get_mail_transport_mode(
    cli_override: str | None = None,
    account_transport: str | None = None,
) -> str:
    """
    Risolve la modalità effettiva di trasporto mail: ritorna sempre `"direct"` oppure `"worker"`.

    Valori validi in ingresso (case-insensitive): `"auto"`, `"direct"`, `"worker"`.
    Solleva `ValueError` su valori sconosciuti.

    Priorità:
    1. `cli_override` (se `direct` o `worker`)
    2. env `BACKOFFICE_MAIL_TRANSPORT` (se `direct` o `worker`)
    3. `account_transport` (se `direct` o `worker`)
    4. auto (`"worker"` se `is_remote_linux_vm()` altrimenti `"direct"`).
    """
    cli_val = _normalize_transport(cli_override, "cli_override")
    env_val = _normalize_transport(
        os.environ.get("BACKOFFICE_MAIL_TRANSPORT"),
        "BACKOFFICE_MAIL_TRANSPORT",
    )
    acc_val = _normalize_transport(account_transport, "account_transport")

    for candidate in (cli_val, env_val, acc_val):
        if candidate in ("direct", "worker"):
            return candidate

    return "worker" if is_remote_linux_vm() else "direct"


def get_runtime_info() -> Dict[str, Any]:
    """Restituisce un dizionario diagnostico compatto sull'ambiente runtime corrente."""
    env_override = os.environ.get("BACKOFFICE_ENV", "").strip() or None
    mail_override = os.environ.get("BACKOFFICE_MAIL_TRANSPORT", "").strip() or None
    return {
        "platform": sys.platform,
        "os_name": os.name,
        "home": str(Path.home()),
        "is_remote_linux_vm": is_remote_linux_vm(),
        "env_override": env_override,
        "mail_transport_override": mail_override,
        "resolved_mail_transport": get_mail_transport_mode(),
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    print(json.dumps(get_runtime_info(), ensure_ascii=False, indent=2))
