#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
.agents/hooks/agy_login_gate_hook.py
------------------------------------
PreInvocation lifecycle hook per Antigravity 2.0.
Sui PC clienti con Telegram configurato e `agy.exe` non ancora autenticata,
inietta un blocco tassativo che obbliga l'utente a completare il login Google
una-tantum richiesto da Andrea prima di qualsiasi altra operazione.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HOOKS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = HOOKS_DIR.parents[1]
for _p in (str(ENGINE_ROOT), str(HOOKS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import agy_login_gate as _gate  # noqa: E402
from tools import workspace_paths  # noqa: E402


def _is_service_or_subagent(conv_id: str, transcript_path: str) -> bool:
    try:
        import context_guard  # type: ignore

        return bool(context_guard.is_service_or_subagent(conv_id, transcript_path))
    except Exception:
        return False


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")

    raw_stdin = sys.stdin.read()
    if not raw_stdin.strip():
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    payload = json.loads(raw_stdin)
    if not isinstance(payload, dict):
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    inv_num = payload.get("invocationNum")
    if isinstance(inv_num, int) and inv_num != 0:
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    user_root = workspace_paths.get_user_root(engine_root=ENGINE_ROOT)
    gate_res = _gate.is_gate_required(
        user_root=user_root,
        engine_root=ENGINE_ROOT,
        force_refresh=False,
    )
    if not gate_res.get("required"):
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    conv_id = str(payload.get("conversationId") or "")
    transcript_path = str(payload.get("transcriptPath") or "")
    if _is_service_or_subagent(conv_id, transcript_path):
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    msg = _gate.build_blocking_hook_message(gate_res)
    out = {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
    sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            sys.stdout.write("{}\n")
            sys.stdout.flush()
        except Exception:
            pass
    sys.exit(0)
