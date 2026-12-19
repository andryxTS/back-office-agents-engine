#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
.agents/hooks/context_guard.py
------------------------------
PreInvocation lifecycle hook per Antigravity 2.0.
Monitora in < 2 ms (0 token) la saturazione reale della finestra contestuale
leggendo la coda del `transcriptPath` (`input_tokens + cache_read_tokens`) e
inietta un `systemMessage` puro (una sola volta per soglia e per ciclo di
compattazione) per proporre un handover pulito all'utente.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

DEFAULT_SOFT_TOKENS = 250_000
DEFAULT_HARD_TOKENS = 380_000
COMPACTION_REF_TOKENS = 500_000
COMPACTION_DROP_TOKENS = 100_000
DEFAULT_HANDOVER_MODEL = "gemini-pro-orchestrator-neon"

SERVICE_TAGS = {"watcher", "memory_digest", "automation", "service", "triage", "system_migration"}
SERVICE_TITLE_PREFIXES = ("aggiornamento memoria operativa", "[watcher]", "allineamento sistema back-office")
SERVICE_HEADER_MARKERS = (
    "TU SEI UN ESECUTORE OPERATIVO DIRETTO",
    "SOLO ORCHESTRATORE",
    "Aggiornamento memoria operativa",
    "triage_queue",
    "BACKOFFICE_WATCHER_SERVICE",
    "[SYSTEM_MIGRATION]",
)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if val > 0 else default
    except ValueError:
        return default


def read_live_context_tokens(transcript_path: str) -> Tuple[int, str]:
    """Legge la coda del transcript (64 KB, fallback 256 KB) e restituisce (context_tokens, model)."""
    if not transcript_path:
        return 0, ""
    p = Path(transcript_path)
    if not p.is_file():
        return 0, ""

    size = p.stat().st_size
    if size <= 0:
        return 0, ""

    for chunk_size in (65_536, 262_144):
        offset = max(0, size - chunk_size)
        with p.open("rb") as f:
            if offset > 0:
                f.seek(offset)
            tail_bytes = f.read()
        lines = tail_bytes.decode("utf-8", errors="replace").splitlines()
        for line in reversed(lines):
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            in_tok = obj.get("input_tokens")
            cache_tok = obj.get("cache_read_tokens")
            if in_tok is not None or cache_tok is not None:
                total = int(in_tok or 0) + int(cache_tok or 0)
                model = str(obj.get("model") or "").strip()
                return total, model
        if offset == 0:
            break
    return 0, ""


def resolve_state_path(artifact_dir: str, transcript_path: str) -> Optional[Path]:
    if artifact_dir:
        return Path(artifact_dir) / "scratch" / ".context_guard_state.json"
    if transcript_path:
        return Path(transcript_path).parent / ".context_guard_state.json"
    return None


def load_state(state_path: Optional[Path]) -> Dict[str, Any]:
    default_state: Dict[str, Any] = {
        "cycle": 0,
        "peak_tokens": 0,
        "warned_soft_cycle": -1,
        "warned_hard_cycle": -1,
        "skip_service_chat": None,
    }
    if not state_path or not state_path.is_file():
        return default_state
    try:
        parsed = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            default_state.update(parsed)
    except Exception:
        pass
    return default_state


def save_state(state_path: Optional[Path], state: Dict[str, Any]) -> None:
    if not state_path:
        return
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(state, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def is_service_or_subagent(conv_id: str, transcript_path: str) -> bool:
    """Rileva subagenti o chat di servizio (chiamata solo al superamento soglia)."""
    if transcript_path:
        try:
            p = Path(transcript_path)
            if p.is_file():
                with p.open("rb") as f:
                    head = f.read(4096).decode("utf-8", errors="replace")
                for marker in SERVICE_HEADER_MARKERS:
                    if marker in head:
                        return True
        except Exception:
            pass

    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if addr and csrf and conv_id:
        try:
            url = f"http://{addr}/product.v1.ConversationService/GetConversation"
            req = urllib.request.Request(
                url,
                data=json.dumps({"conversationId": conv_id}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw else {}
            conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else data
            if isinstance(conv, dict):
                meta = conv.get("metadata") if isinstance(conv.get("metadata"), dict) else {}
                ann = conv.get("annotations") if isinstance(conv.get("annotations"), dict) else {}
                st = conv.get("state") if isinstance(conv.get("state"), dict) else {}
                if str(meta.get("parentConversationId") or "").strip():
                    return True
                all_tags = {
                    str(t).strip().lower()
                    for t in ((meta.get("tags") or []) + (ann.get("tags") or []))
                }
                if all_tags & SERVICE_TAGS:
                    return True
                title = str(ann.get("title") or st.get("summary") or "").strip().lower()
                if any(title.startswith(pref) for pref in SERVICE_TITLE_PREFIXES):
                    return True
        except Exception:
            pass
    return False


def build_system_message(level: str, context_tokens: int, effective_model: str) -> str:
    tokens_k = max(1, round(context_tokens / 1000))
    pct = min(99, round((context_tokens / COMPACTION_REF_TOKENS) * 100))
    model_arg = f' --model "{effective_model}"' if effective_model else ""

    if level == "hard":
        urgency_note = (
            "SOGLIA ALTA RAGGIUNTA: concludi la risposta alla richiesta attuale senza creare "
            "allarmismi. In coda raccomanda con chiarezza di passare ora a una nuova chat pulita "
            "prima che la conversazione si appesantisca e i dettagli piu vecchi inizino a sfumare "
            "(restando comunque disponibile a chiudere qui se manca davvero un ultimissimo ritocco)."
        )
    else:
        urgency_note = (
            "SOGLIA MORBIDA RAGGIUNTA: concludi normalmente la risposta alla richiesta attuale "
            "senza interrompere il lavoro. Solo in coda aggiungi una breve nota amichevole "
            "proponendo di trasferire il lavoro in una nuova chat pulita per mantenere massima "
            "velocita e precisione, precisando subito che se mancano solo pochi messaggi o il "
            "lavoro e quasi finito potete continuare tranquillamente qui."
        )

    return (
        f"[BACKOFFICE_CONTEXT_GUARD | level={level} | ~{tokens_k}k token (~{pct}% prima della compattazione)]\n"
        f"{urgency_note}\n"
        "ADATTAMENTO TONO: se stai parlando con l'Utilizzatore usa linguaggio naturale Zero-Tech da "
        "collega d'ufficio (MAI nominare token, finestra contestuale, compattazione, script, JSON, "
        "file di sistema o API); se stai parlando con il Manutentore puoi essere diretto e tecnico.\n"
        "REGOLA ANTI-MOLESTIA: fai questa proposta UNA SOLA VOLTA in questa risposta. Se l'utente "
        "la ignora o rifiuta, NON ripeterla nei turni successivi e prosegui normalmente con il lavoro.\n"
        "ALTERNATIVA STESSA CHAT (/compact): se l'utente dice di preferire restare nella stessa chat "
        "senza dividerla (o per il Manutentore che vuole restare nello stesso thread), suggerisci "
        "brevemente di scrivere `/compact` e premere Invio per alleggerire la conversazione senza "
        "aprire una nuova chat (l'agente non puo eseguirlo in autonomia).\n"
        "PROCEDURA DI PASSAGGIO CONSEGNE (esegui SOLO se/quando l'utente accetta di aprire la nuova chat):\n"
        '1) Ottieni il percorso file: `python tools/session_handover.py next-path --slug "<breve-argomento>"` '
        "e scrivi li un riepilogo Markdown completo (obiettivo, fatto finora, decisioni prese, "
        "file/link rilevanti, punti aperti, prossimo passo esatto).\n"
        f'2) Crea la nuova chat nello stesso progetto: `python tools/session_handover.py create --title "Continua: <argomento breve>" --file "<percorso_file>"'
        f'{model_arg} --role <user|maintainer>`.\n'
        '3) Se `ok: true`, avvisa l\'utente che la nuova chat `"Continua: <argomento breve>"` e gia '
        "pronta in cima alla lista a sinistra e basta cliccarci sopra per riprendere da li (il nuovo "
        "assistente ha gia letto tutto). Se `ok: false`, mostra il `fallback_prompt` restituito dallo "
        "script dentro un blocco da 4 backtick."
    )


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

    soft_tokens = _env_int("BACKOFFICE_CONTEXT_SOFT_TOKENS", DEFAULT_SOFT_TOKENS)
    hard_tokens = _env_int("BACKOFFICE_CONTEXT_HARD_TOKENS", DEFAULT_HARD_TOKENS)
    if hard_tokens <= soft_tokens:
        hard_tokens = soft_tokens + 50_000

    transcript_path = str(payload.get("transcriptPath") or "")
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    conv_id = str(payload.get("conversationId") or "")

    context_tokens, transcript_model = read_live_context_tokens(transcript_path)
    if context_tokens <= 0:
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    state_path = resolve_state_path(artifact_dir, transcript_path)
    state = load_state(state_path)

    if state.get("skip_service_chat") is True:
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    cycle = int(state.get("cycle") or 0)
    peak = int(state.get("peak_tokens") or 0)
    warned_soft = int(state.get("warned_soft_cycle", -1))
    warned_hard = int(state.get("warned_hard_cycle", -1))
    state_dirty = False

    if peak >= soft_tokens and context_tokens < (peak - COMPACTION_DROP_TOKENS):
        cycle += 1
        peak = context_tokens
        state["cycle"] = cycle
        state["peak_tokens"] = peak
        state_dirty = True
    elif context_tokens > peak:
        peak = context_tokens
        state["peak_tokens"] = peak
        if peak >= (soft_tokens // 2):
            state_dirty = True

    level = ""
    if context_tokens >= hard_tokens and warned_hard < cycle:
        level = "hard"
    elif context_tokens >= soft_tokens and warned_soft < cycle:
        level = "soft"

    if not level:
        if state_dirty:
            save_state(state_path, state)
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    if state.get("skip_service_chat") is None:
        if is_service_or_subagent(conv_id, transcript_path):
            state["skip_service_chat"] = True
            save_state(state_path, state)
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return
        state["skip_service_chat"] = False

    if level == "hard":
        state["warned_soft_cycle"] = cycle
        state["warned_hard_cycle"] = cycle
    else:
        state["warned_soft_cycle"] = cycle
    save_state(state_path, state)

    effective_model = (
        os.environ.get("BACKOFFICE_HANDOVER_MODEL", "").strip()
        or DEFAULT_HANDOVER_MODEL
    )
    msg = build_system_message(level, context_tokens, effective_model)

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
