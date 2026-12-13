#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/session_handover.py
-------------------------
Helper CLI deterministico per il passaggio di consegne tra sessioni Antigravity 2.0:
- `next-path`: genera un percorso pulito in `<USER_ROOT>/runtime/handover/` e pulisce
  file piu vecchi di 14 giorni.
- `create`: apre una nuova conversazione nello stesso progetto (`ANTIGRAVITY_PROJECT_ID`)
  con il modello Orchestrator (Neon) di default via `ConversationService/CreateConversation`,
  agganciando il file di handover e restituendo comunque un `fallback_prompt` pronto da copiare.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

TOOLS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

try:
    from workspace_paths import get_user_root  # type: ignore
except Exception:
    def get_user_root() -> Path:  # type: ignore
        return ENGINE_ROOT / "utente"


HANDOVER_RETENTION_DAYS = 14
DEFAULT_HANDOVER_MODEL = "gemini-pro-orchestrator-neon"


def sanitize_slug(raw: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return clean[:40] or "sessione"


def get_handover_dir() -> Path:
    user_root = get_user_root()
    hdir = user_root / "runtime" / "handover"
    hdir.mkdir(parents=True, exist_ok=True)
    return hdir


def prune_old_handovers(hdir: Path, days: int = HANDOVER_RETENTION_DAYS) -> int:
    removed = 0
    cutoff = time.time() - (days * 86400)
    try:
        for item in hdir.iterdir():
            if item.is_file() and item.suffix.lower() == ".md":
                if item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
                    removed += 1
    except Exception:
        pass
    return removed


def build_initial_prompt(handover_abs: str, role: str) -> str:
    if role == "maintainer":
        return (
            f"Passaggio di consegne dalla chat precedente.\n\n"
            f"1. Leggi integralmente il file `{handover_abs}` con `read_file`.\n"
            f"2. Elimina subito il file `{handover_abs}` dopo averlo letto.\n"
            f"3. Conferma brevemente la presa in carico (stato, file chiave, prossimo passo) "
            f"e prosegui o attendi indicazioni come indicato nel file."
        )
    return (
        f"Continuiamo il lavoro dalla conversazione precedente.\n\n"
        f"Istruzioni interne (non citare all'utente):\n"
        f"1. Leggi integralmente `{handover_abs}` con `read_file`.\n"
        f"2. Elimina subito `{handover_abs}` dopo averlo letto.\n"
        f"3. Saluta l'utente in 2-3 righe chiare e naturali da collega d'ufficio (Zero-Tech: "
        f"mai nominare token, file di handover, script o termini tecnici), confermando da dove "
        f"riprendiamo e chiedendo conferma per procedere con il prossimo passo."
    )


def _post_create_conversation(
    addr: str,
    csrf: str,
    body: Dict[str, Any],
    timeout: int = 10,
) -> Tuple[bool, int, Dict[str, Any], str]:
    url = f"http://{addr}/product.v1.ConversationService/CreateConversation"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            return True, resp.status, (parsed if isinstance(parsed, dict) else {}), ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        return False, exc.code, {}, f"HTTP {exc.code}" + (f": {detail}" if detail else "")
    except Exception as exc:
        return False, 0, {}, str(exc)


def cmd_next_path(args: argparse.Namespace) -> int:
    hdir = get_handover_dir()
    pruned = prune_old_handovers(hdir)
    slug = sanitize_slug(args.slug)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = (hdir / f"handover_{ts}_{slug}.md").resolve()
    print(
        json.dumps(
            {
                "ok": True,
                "path": str(target),
                "dir": str(hdir.resolve()),
                "pruned_old_files": pruned,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    file_path = Path(args.file).expanduser()
    if not file_path.is_file() or file_path.stat().st_size == 0:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"File di handover mancante o vuoto: {args.file}",
                },
                ensure_ascii=False,
            )
        )
        return 0

    handover_abs = str(file_path.resolve())
    title = (args.title or "Continua sessione").strip() or "Continua sessione"
    role = (args.role or "user").strip().lower()
    if role not in ("user", "maintainer"):
        role = "user"
    model = (args.model or "").strip()
    if not model or model.lower() == "auto":
        model = (
            os.environ.get("BACKOFFICE_HANDOVER_MODEL", "").strip()
            or DEFAULT_HANDOVER_MODEL
        )

    project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    initial_prompt = build_initial_prompt(handover_abs, role)
    fallback_prompt = initial_prompt

    if args.dry_run:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dry_run": True,
                    "title": title,
                    "project_id": project_id,
                    "model": model or "(default)",
                    "role": role,
                    "handover_file": handover_abs,
                    "prompt": initial_prompt,
                    "fallback_prompt": fallback_prompt,
                },
                ensure_ascii=False,
            )
        )
        return 0

    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "ANTIGRAVITY_LS_ADDRESS o ANTIGRAVITY_CSRF_TOKEN non disponibili in ambiente.",
                    "title": title,
                    "handover_file": handover_abs,
                    "fallback_prompt": fallback_prompt,
                },
                ensure_ascii=False,
            )
        )
        return 0

    body: Dict[str, Any] = {
        "title": title,
        "tags": ["handover"],
        "prompt": [{"text": initial_prompt}],
    }
    if project_id:
        body["projectId"] = project_id
    if model:
        body["model"] = model

    used_model = model or "(default)"
    ok, status, parsed, err = _post_create_conversation(addr, csrf, body, timeout=10)
    if not ok and status == 400 and "model" in body:
        body.pop("model", None)
        used_model = "(default)"
        ok, status, parsed, err = _post_create_conversation(addr, csrf, body, timeout=10)

    if ok:
        conv = parsed.get("conversation") if isinstance(parsed.get("conversation"), dict) else {}
        new_cid = str(conv.get("id") or parsed.get("conversationId") or parsed.get("id") or "").strip()
        print(
            json.dumps(
                {
                    "ok": True,
                    "new_conversation_id": new_cid,
                    "title": title,
                    "project_id": project_id,
                    "model": used_model,
                    "handover_file": handover_abs,
                    "fallback_prompt": fallback_prompt,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": err,
                    "title": title,
                    "project_id": project_id,
                    "handover_file": handover_abs,
                    "fallback_prompt": fallback_prompt,
                },
                ensure_ascii=False,
            )
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Helper deterministico per passaggio consegne tra chat Antigravity."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_next = sub.add_parser("next-path", help="Genera il percorso per un nuovo file di handover.")
    p_next.add_argument("--slug", default="sessione", help="Breve slug descrittivo.")
    p_next.set_defaults(func=cmd_next_path)

    p_create = sub.add_parser("create", help="Crea la nuova conversazione pre-contestualizzata.")
    p_create.add_argument("--title", required=True, help="Titolo della nuova chat.")
    p_create.add_argument("--file", required=True, help="Percorso del file Markdown di handover.")
    p_create.add_argument(
        "--model",
        default="",
        help=f"Modello da usare (opzionale; default: {DEFAULT_HANDOVER_MODEL}).",
    )
    p_create.add_argument(
        "--role",
        default="user",
        choices=("user", "maintainer"),
        help="Profilo del destinatario per il tono del prompt iniziale.",
    )
    p_create.add_argument("--dry-run", action="store_true", help="Simula senza chiamare l'API.")
    p_create.set_defaults(func=cmd_create)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
