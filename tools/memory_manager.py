#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/memory_manager.py
-----------------------
Motore di Memoria Operativa Minimalista e Ricerca Ibrida Locale (BM25 FTS5 + Vettori ONNX)
per la Back-Office Agents Suite.

Architettura:
- File canonici Git-synced in `<USER_ROOT>/memory/`:
  * `timeline.json`: piramide temporale (daily 7gg -> weekly 4 sett -> monthly) + cursori `processed_convs`
  * `episodes_archive.jsonl`: archivio append-only degli episodi giornalieri completi
  * `knowledge.json`: memoria permanente unificata (`preference | fact | alias | lesson`,
    `source: explicit (pinned) | inferred`, `scope: global | domain | entity`)
- Indice locale ricostruibile (gitignored) in `<USER_ROOT>/data/indices/memory_index.sqlite`:
  * FTS5 BM25 + vettori float32 (`fastembed` `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` via ONNX CPU + `numpy`)
  * Indicizza: `knowledge.json`, `episodes_archive.jsonl`, `timeline.json`, `config/MEMO.md`,
    `data/todo_backlog.json` (open), `archivi/rubrica_contatti.json`
  * Fallback automatico a FTS5 puro se `fastembed` non è installato o `BACKOFFICE_MEMORY_DISABLE_VECTORS=1`
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

TOOLS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = TOOLS_DIR.parent
for _p in (str(TOOLS_DIR), str(ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import workspace_paths  # noqa: E402


# ---------------------------------------------------------------------------
# Costanti & Configurazione
# ---------------------------------------------------------------------------

DAILY_RETENTION_DAYS = 7
WEEKLY_RETENTION_WEEKS = 4
DEFAULT_EMBED_MODEL = os.environ.get("BACKOFFICE_MEMORY_EMBED_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
MEMORY_DIGEST_MARKER = "[MEMORY_DIGEST]"
AUTO_PROC_BUILDER_MARKER = "[AUTO_PROC_BUILDER]"
MAX_RECALL_CHARS = 2400
MIN_VECTOR_COSINE = 0.45  # Tarato per paraphrase-multilingual-MiniLM-L12-v2 (cosine 0.0-1.0 ben separato)

VALID_KINDS = ("preference", "fact", "alias", "lesson")
VALID_SOURCES = ("explicit", "inferred")
VALID_SCOPES = ("global", "domain", "entity")
VALID_EPISODE_STATUSES = ("DONE", "DRAFT", "PENDING", "BLOCKED")

ITALIAN_STOP_WORDS = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "dei", "degli", "delle",
    "di", "a", "da", "in", "con", "su", "per", "tra", "fra", "e", "ed", "o", "od",
    "ma", "però", "che", "chi", "cui", "come", "dove", "quando", "quanto", "quale",
    "del", "della", "dello", "al", "alla", "allo", "ai", "agli", "alle",
    "dal", "dalla", "dallo", "nel", "nella", "nello", "nei", "negli", "nelle",
    "sul", "sulla", "sullo", "sui", "sugli", "sulle",
    "mi", "ti", "ci", "vi", "si", "se", "ne", "me", "te", "lui", "lei", "noi", "voi", "loro",
    "ho", "hai", "ha", "abbiamo", "avete", "hanno", "sono", "sei", "è", "siamo", "siete",
    "era", "erano", "stato", "stata", "stati", "state", "essere", "avere", "fare", "fatto",
    "questo", "questa", "questi", "queste", "quello", "quella", "quelli", "quelle",
    "tutto", "tutti", "tutta", "tutte", "anche", "solo", "sempre", "ancora", "poi", "qui", "qua",
    "non", "più", "piu", "molto", "poco", "bene", "cosa", "cose", "posso", "puoi", "può",
    "vuoi", "voglio", "vorrei", "devo", "devi", "deve", "fammi", "dimmi", "guarda", "vedi",
    "ciao", "buongiorno", "buonasera", "grazie", "prego", "perfavore", "favore",
    "the", "and", "for", "with", "this", "that", "from", "are", "was", "have",
}

TEMPORAL_CONTINUITY_PATTERNS = (
    re.compile(r"\bieri\b", re.IGNORECASE),
    re.compile(r"\b(?:l['’]?\s*altra\s+volta|ultima\s+volta|giorni\s+scorsi|settimana\s+scorsa|mese\s+scorso)\b", re.IGNORECASE),
    re.compile(r"\b(?:riprendi|riprendiamo|dove\s+eravamo|rimasto\s+in\s+sospeso|in\s+sospeso|sospes[io]|pratiche\s+aperte)\b", re.IGNORECASE),
    re.compile(r"\b(?:ultime?\s+chat|cosa\s+abbiamo\s+fatto|lavori\s+recenti|cronologia|storico)\b", re.IGNORECASE),
    re.compile(r"\b(?:come\s+sempre|il\s+solito|la\s+solita|solito\s+file|solito\s+preventivo)\b", re.IGNORECASE),
    re.compile(r"\b(?:a\s+che\s+punto|abbiamo\s+gi[àa]|novit[àa]\s+su|stamattina|stamani)\b", re.IGNORECASE),
)

MAINTAINER_MARKERS = (
    "sono il manutentore",
    "sono un manutentore",
    "come manutentore",
    "modalità manutentore",
    "manutentore tecnico",
    "audit log",
    "sys-004",
    "sys-005",
    "sys-006",
    "computer-use",
    "subagente",
    "l3 tester",
    "altsnap",
    "agents.md",
    "panic button",
    "commit e push",
    "programmare uno script",
    "codificare",
)

DEV_KEYWORDS = {
    "git", "commit", "push", "pull", "pytest", "unittest", "refactor", "subagent", "regista",
    "orchestratore", "agents.md", "gemini.md", "boundary", "harness", "sidecar",
    "exit_plan_mode", "enter_plan_mode", "traceback", "sqlite3", "plugin", "sorgenti",
    "compilare", "autohotkey", "ahk", "mcp", "csharp", "dotnet", "powershell",
}

SUBAGENT_MARKERS = (
    "tu sei un esecutore",
    "solo orchestratore",
    "mandato l2",
    "mandato l3",
    "non esecutore",
)

SUBAGENT_REPLY_MARKERS = (
    "send_message",
    "riportato al parent",
    "report inviato al regista",
    "operaio l3 congedato",
    "resto in stato idle",
    "in stato `idle`",
)

DEV_EXTENSIONS = (
    ".cs", ".csproj", ".sln", ".ahk", ".mjs", ".cjs", ".ts", ".tsx",
    ".jsx", ".ps1", ".bat", ".sh", ".iss",
)

DEV_PATH_FRAGMENTS = (
    "/.agents/plugins/",
    "/docx_preview_sidecar/",
    "/ahk_suite/",
    "/tests/",
    "/procedure/_sistema/",
    "/procedure/_blueprint/",
)

DEV_COMMAND_MARKERS = (
    "git commit",
    "git push",
    "pytest",
    "unittest",
    "dotnet build",
    "build.ps1",
    "npm run",
    "npm test",
)

INPUT_ONLY_DIGEST_KEYS = frozenset({
    "pending_sessions",
    "rollup_candidates",
    "tracking_procedure_clusters",
    "existing_knowledge",
})

EXPECTED_OUTPUT_DIGEST_KEYS = frozenset({
    "episodes",
    "processed_convs",
    "knowledge_ops",
    "todo_ops",
    "rollup_ops",
    "procedure_candidates",
})

SYSTEM_CONV_TAGS = frozenset({
    "memory_digest",
    "auto_proc_builder",
    "watcher",
})

TRIAGE_MARKERS = (
    "cernita coda dubbi",
    "fai solo cernita veloce",
    "apply-triage",
)

# Regex anti-segreti e anti-PII
_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]+PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*\b", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_\-]?key|access[_\-]?token|refresh[_\-]?token|otp|pin)\s*([:=])\s*['\"]?([^\s'\",;]{3,})['\"]?"), r"\1\2[REDACTED]"),
)

_FINANCIAL_ID_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), "[REDACTED_IBAN]"),
    (re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b"), "[REDACTED_CARD]"),
)

# Singleton lazy per modello embedding (evita ricaricamento ONNX ripetuto nello stesso processo)
_EMBEDDER_CACHE: Dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Utility generali
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def today_str(reference_date: Optional[datetime.date] = None) -> str:
    d = reference_date or datetime.date.today()
    return d.strftime("%Y-%m-%d")


def _resolve_user_root(user_root: Optional[Path | str] = None) -> Path:
    if user_root:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def sanitize_text_for_memory(text: str, redact_financial_ids: bool = True) -> str:
    """Rimuove segreti/credenziali e (opzionalmente) IBAN/carte prima del salvataggio in memoria."""
    cleaned = str(text or "")
    for pat, repl in _SECRET_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    if redact_financial_ids:
        for pat, repl in _FINANCIAL_ID_PATTERNS:
            cleaned = pat.sub(repl, cleaned)
    return cleaned.strip()


def _slugify(text: str, max_len: int = 24) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return (s[:max_len] or "item").strip("_") or "item"


def _norm_cmp(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _is_temporal_or_continuity_query(prompt: str) -> bool:
    txt = str(prompt or "")
    return any(pat.search(txt) for pat in TEMPORAL_CONTINUITY_PATTERNS)


def _tokenize_query(text: str) -> List[str]:
    low = str(text or "").lower()
    low = re.sub(r"[^\w\s]", " ", low, flags=re.UNICODE)
    out: List[str] = []
    seen = set()
    for tok in low.split():
        if len(tok) < 3 or tok in ITALIAN_STOP_WORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


# ---------------------------------------------------------------------------
# Persistenza Canonica: timeline.json, episodes_archive.jsonl, knowledge.json
# ---------------------------------------------------------------------------

def _default_timeline() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "updated_at": now_iso(),
        "meta": {
            "last_digest_at": None,
            "last_rollup_at": None,
            "processed_convs": {},
        },
        "daily": [],
        "weekly": [],
        "monthly": [],
    }


def load_timeline(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    path = workspace_paths.get_memory_timeline_path(user_root=u_root)
    if not path.is_file():
        return _default_timeline()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            base = _default_timeline()
            base.update({k: v for k, v in raw.items() if k in base})
            if not isinstance(base.get("meta"), dict):
                base["meta"] = _default_timeline()["meta"]
            if not isinstance(base["meta"].get("processed_convs"), dict):
                base["meta"]["processed_convs"] = {}
            for k in ("daily", "weekly", "monthly"):
                if not isinstance(base.get(k), list):
                    base[k] = []
            return base
    except Exception:
        pass
    return _default_timeline()


def save_timeline(timeline: Dict[str, Any], user_root: Optional[Path | str] = None) -> Path:
    u_root = _resolve_user_root(user_root)
    path = workspace_paths.get_memory_timeline_path(user_root=u_root)
    timeline["updated_at"] = now_iso()
    atomic_write_json(path, timeline)
    return path


def resolve_timeline_episode(
    user_root: Optional[Path | str],
    conv_id: str = "",
    date: str = "",
    title: str = "",
    status: str = "DONE",
) -> Dict[str, Any]:
    """Segna come risolta/archiviata (es. DONE) un'attività in `timeline.json` (daily flat/annidata o today)."""
    u_root = _resolve_user_root(user_root)
    timeline = load_timeline(u_root)
    target_cid = str(conv_id or "").strip()
    target_date = str(date or "").strip()[:10]
    target_title = str(title or "").strip().lower()
    new_status = str(status or "DONE").strip().upper() or "DONE"

    def _matches(ep: Dict[str, Any], day_date: str) -> bool:
        ep_cid = str(ep.get("conv_id") or "").strip()
        if target_cid:
            return ep_cid == target_cid
        if not target_title:
            return False
        ep_date = str(ep.get("date") or day_date or "").strip()[:10]
        if target_date and ep_date and ep_date != target_date:
            return False
        candidates = {
            str(ep.get("title") or "").strip().lower(),
            str(ep.get("topic") or "").strip().lower(),
            derive_episode_title(ep).strip().lower(),
        }
        return target_title in candidates

    for day in timeline.get("daily") or []:
        if not isinstance(day, dict):
            continue
        day_date = str(day.get("date") or "").strip()[:10]
        if isinstance(day.get("episodes"), list):
            for ep in day["episodes"]:
                if isinstance(ep, dict) and _matches(ep, day_date):
                    ep["status"] = new_status
                    ep["resolved_at"] = now_iso()
                    save_timeline(timeline, user_root=u_root)
                    return {
                        "ok": True,
                        "updated": True,
                        "mode": "daily",
                        "conv_id": str(ep.get("conv_id") or target_cid),
                        "status": new_status,
                    }
        else:
            if _matches(day, day_date):
                day["status"] = new_status
                day["resolved_at"] = now_iso()
                save_timeline(timeline, user_root=u_root)
                return {
                    "ok": True,
                    "updated": True,
                    "mode": "daily",
                    "conv_id": str(day.get("conv_id") or target_cid),
                    "status": new_status,
                }

    if target_cid:
        meta = timeline.setdefault("meta", {})
        dismissed = list(meta.get("dismissed_today_convs") or [])
        if target_cid not in dismissed:
            dismissed.append(target_cid)
        if len(dismissed) > 200:
            dismissed = dismissed[-200:]
        meta["dismissed_today_convs"] = dismissed
        save_timeline(timeline, user_root=u_root)
        return {
            "ok": True,
            "updated": True,
            "mode": "today_dismissed",
            "conv_id": target_cid,
            "status": new_status,
        }

    return {"ok": False, "updated": False, "error": "not_found"}


def append_episodes_archive(episodes: Sequence[Dict[str, Any]], user_root: Optional[Path | str] = None) -> Path:
    u_root = _resolve_user_root(user_root)
    path = workspace_paths.get_memory_episodes_archive_path(user_root=u_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not episodes:
        return path
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        for ep in episodes:
            fh.write(json.dumps(ep, ensure_ascii=False) + "\n")
    return path


def load_episodes_archive(user_root: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    """Carica `episodes_archive.jsonl` deduplicando per `conv_id` (ultima versione vince)."""
    u_root = _resolve_user_root(user_root)
    path = workspace_paths.get_memory_episodes_archive_path(user_root=u_root)
    if not path.is_file():
        return []
    by_id: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                cid = str(obj.get("conv_id") or f"ep_{idx}").strip()
                if cid not in by_id:
                    order.append(cid)
                by_id[cid] = obj
    except OSError:
        return []
    return [by_id[k] for k in order]


def _default_knowledge() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "updated_at": now_iso(),
        "items": [],
    }


def load_knowledge(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    path = workspace_paths.get_memory_knowledge_path(user_root=u_root)
    if not path.is_file():
        return _default_knowledge()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return raw
    except Exception:
        pass
    return _default_knowledge()


def save_knowledge(knowledge: Dict[str, Any], user_root: Optional[Path | str] = None) -> Path:
    u_root = _resolve_user_root(user_root)
    path = workspace_paths.get_memory_knowledge_path(user_root=u_root)
    knowledge["updated_at"] = now_iso()
    atomic_write_json(path, knowledge)
    return path


def _append_explicit_to_memo(
    user_root: Path,
    key: str,
    value: str,
    scope: str,
    domain: str,
    entity: str,
) -> bool:
    """Appende una riga leggibile in `<USER_ROOT>/config/MEMO.md` senza duplicati identici."""
    memo_path = workspace_paths.get_memo_md(user_root=user_root)
    date_tag = today_str()
    ctx_parts = [p for p in (entity, domain) if p]
    ctx_str = f" ({' / '.join(ctx_parts)})" if ctx_parts else ""
    label = key.strip() if key.strip() else "Nota"
    entry = f"- `[{date_tag}]`: **{label}{ctx_str}** — {value.strip()}"

    if not memo_path.is_file():
        memo_path.parent.mkdir(parents=True, exist_ok=True)
        content = (
            "# 🗂️ REGISTRO NOTE & PROMEMORIA PASSIVI (LIVELLO 3 — `MEMO.md`)\n\n"
            "## 📥 Note Varie & Inbox Rapida\n\n"
            f"{entry}\n"
        )
        atomic_write_text(memo_path, content)
        return True

    existing = memo_path.read_text(encoding="utf-8", errors="replace")
    if value.strip() in existing and label in existing:
        return False

    marker = "## 📥 Note Varie & Inbox Rapida"
    if marker in existing:
        idx = existing.index(marker) + len(marker)
        new_text = existing[:idx] + f"\n\n{entry}" + existing[idx:]
    else:
        new_text = existing.rstrip() + f"\n\n{marker}\n\n{entry}\n"
    atomic_write_text(memo_path, new_text)
    return True


def remember_item(
    user_root: Optional[Path | str],
    value: str,
    kind: str = "preference",
    source: str = "explicit",
    scope: str = "global",
    domain: str = "",
    entity: str = "",
    key: str = "",
    aliases: Optional[Sequence[str]] = None,
    conv_id: str = "",
    confidence: Optional[str] = None,
    sync_memo: bool = True,
) -> Dict[str, Any]:
    """Salva o aggiorna un record in `memory/knowledge.json` con deduplica, promozione e protezione pinned."""
    u_root = _resolve_user_root(user_root)
    clean_kind = str(kind or "preference").strip().lower()
    if clean_kind not in VALID_KINDS:
        clean_kind = "preference"
    clean_source = str(source or "explicit").strip().lower()
    if clean_source not in VALID_SOURCES:
        clean_source = "explicit"
    clean_scope = str(scope or "global").strip().lower()
    if clean_scope not in VALID_SCOPES:
        clean_scope = "global"

    redact_fin = clean_source != "explicit"
    clean_val = sanitize_text_for_memory(value, redact_financial_ids=redact_fin)
    if not clean_val:
        raise ValueError("Valore vuoto dopo sanitizzazione.")
    clean_domain = sanitize_text_for_memory(domain, redact_financial_ids=False).lower()
    clean_entity = sanitize_text_for_memory(entity, redact_financial_ids=False)
    clean_key = sanitize_text_for_memory(key, redact_financial_ids=redact_fin) or clean_val[:60]
    clean_aliases = []
    for a in (aliases or []):
        aa = sanitize_text_for_memory(str(a), redact_financial_ids=False)
        if aa and aa.lower() not in {x.lower() for x in clean_aliases}:
            clean_aliases.append(aa)

    if clean_scope == "entity" and not clean_entity:
        clean_scope = "domain" if clean_domain else "global"
    elif clean_scope == "domain" and not clean_domain:
        clean_scope = "global"

    knowledge = load_knowledge(u_root)
    items: List[Dict[str, Any]] = knowledge.setdefault("items", [])

    match_tuple = (
        clean_kind,
        clean_scope,
        clean_domain.lower(),
        clean_entity.lower(),
        clean_key.lower(),
    )
    existing = None
    for it in items:
        if it.get("status", "active") != "active":
            continue
        it_tuple = (
            str(it.get("kind") or "").lower(),
            str(it.get("scope") or "").lower(),
            str(it.get("domain") or "").lower(),
            str(it.get("entity") or "").lower(),
            str(it.get("key") or "").lower(),
        )
        if it_tuple == match_tuple:
            existing = it
            break

    ts = now_iso()

    if existing is not None:
        # Protezione: un record `inferred` non sovrascrive MAI un record `explicit/pinned`
        if existing.get("source") == "explicit" and clean_source == "inferred":
            return {
                "ok": True,
                "action": "skipped_pinned",
                "skipped_pinned": True,
                "item": existing,
            }

        # Stesso valore -> conferma / incrementa occorrenze
        if _norm_cmp(existing.get("value", "")) == _norm_cmp(clean_val):
            occ = int(existing.get("occurrences") or 1) + 1
            existing["occurrences"] = occ
            existing["last_seen_at"] = ts
            existing["updated_at"] = ts
            if clean_source == "explicit":
                existing["source"] = "explicit"
                existing["confidence"] = "pinned"
            elif existing.get("confidence") != "pinned" and occ >= 2:
                existing["confidence"] = "confirmed"
            if conv_id:
                convs = list(existing.get("source_convs") or [])
                if conv_id not in convs:
                    convs.append(conv_id)
                existing["source_convs"] = convs[-20:]
            if clean_aliases:
                cur_a = list(existing.get("aliases") or [])
                for aa in clean_aliases:
                    if aa.lower() not in {x.lower() for x in cur_a}:
                        cur_a.append(aa)
                existing["aliases"] = cur_a
            save_knowledge(knowledge, u_root)
            return {"ok": True, "action": "confirmed", "item": existing}

        # Valore diverso -> supersede del vecchio record
        new_id = f"kn_{_slugify(clean_key)}_{uuid.uuid4().hex[:4]}"
        existing["status"] = "superseded"
        existing["superseded_by"] = new_id
        existing["updated_at"] = ts
    else:
        new_id = f"kn_{_slugify(clean_key)}_{uuid.uuid4().hex[:4]}"

    if clean_source == "explicit":
        resolved_conf = "pinned"
    elif confidence in ("confirmed", "tentative"):
        resolved_conf = confidence
    else:
        resolved_conf = "tentative"

    new_item: Dict[str, Any] = {
        "id": new_id,
        "kind": clean_kind,
        "source": clean_source,
        "scope": clean_scope,
        "domain": clean_domain,
        "entity": clean_entity,
        "key": clean_key,
        "value": clean_val,
        "aliases": clean_aliases,
        "confidence": resolved_conf,
        "occurrences": 1,
        "status": "active",
        "superseded_by": None,
        "source_convs": [conv_id] if conv_id else [],
        "created_at": ts,
        "updated_at": ts,
        "last_seen_at": ts,
    }
    items.append(new_item)
    save_knowledge(knowledge, u_root)

    memo_synced = False
    if sync_memo and clean_source == "explicit" and clean_kind in ("fact", "preference", "lesson"):
        try:
            memo_synced = _append_explicit_to_memo(
                u_root,
                key=clean_key,
                value=clean_val,
                scope=clean_scope,
                domain=clean_domain,
                entity=clean_entity,
            )
        except Exception:
            memo_synced = False

    return {
        "ok": True,
        "action": "superseded_and_added" if existing is not None else "added",
        "item": new_item,
        "superseded_id": existing["id"] if existing is not None else None,
        "memo_synced": memo_synced,
    }


def forget_items(
    user_root: Optional[Path | str],
    item_id: Optional[str] = None,
    query: Optional[str] = None,
    all_matching: bool = False,
) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    knowledge = load_knowledge(u_root)
    items = knowledge.get("items", [])
    deleted_ids: List[str] = []
    ts = now_iso()

    q_low = (query or "").strip().lower()
    for it in items:
        if it.get("status", "active") != "active":
            continue
        hit = False
        if item_id and it.get("id") == item_id.strip():
            hit = True
        elif q_low:
            hay = " ".join([
                str(it.get("key") or ""),
                str(it.get("value") or ""),
                str(it.get("entity") or ""),
                str(it.get("domain") or ""),
                " ".join(it.get("aliases") or []),
            ]).lower()
            if q_low in hay:
                hit = True
        if hit:
            it["status"] = "deleted"
            it["updated_at"] = ts
            deleted_ids.append(str(it.get("id")))
            if not all_matching:
                break

    if deleted_ids:
        save_knowledge(knowledge, u_root)
    return {"ok": True, "deleted_count": len(deleted_ids), "deleted_ids": deleted_ids}


def confirm_knowledge_item(
    user_root: Optional[Path | str],
    item_id: str,
    sync_memo: bool = True,
) -> Dict[str, Any]:
    """Promuove una voce appresa automaticamente (`inferred`) a preferenza confermata (`explicit`/`pinned`)."""
    u_root = _resolve_user_root(user_root)
    clean_id = str(item_id or "").strip()
    if not clean_id:
        return {"ok": False, "error": "id_mancante"}
    knowledge = load_knowledge(u_root)
    target = None
    ts = now_iso()
    for it in knowledge.get("items", []):
        if it.get("status", "active") == "active" and it.get("id") == clean_id:
            it["source"] = "explicit"
            it["confidence"] = "pinned"
            it["pinned"] = True
            it["updated_at"] = ts
            target = it
            break
    if target is None:
        return {"ok": False, "error": "voce_non_trovata"}
    save_knowledge(knowledge, u_root)
    if sync_memo and target.get("kind") in ("fact", "preference", "lesson"):
        try:
            _append_explicit_to_memo(
                u_root,
                key=str(target.get("key") or "Preferenza"),
                value=str(target.get("value") or ""),
                scope=str(target.get("scope") or "global"),
                domain=str(target.get("domain") or ""),
                entity=str(target.get("entity") or ""),
            )
        except Exception:
            pass
    return {"ok": True, "item": target}


_INTERNAL_FILE_PREFIXES = (
    "skills/",
    "tools/",
    "procedure/",
    "archivi/",
    "config/",
    ".agents/",
    "tests/",
)
_INTERNAL_FILE_NAMES = {
    "agents.md",
    "gemini.md",
    "procedura.md",
    "skill.md",
    "rubrica_contatti.json",
    "profilo_azienda.json",
    "watcher_rules.json",
    "todo_backlog.json",
    "timeline.json",
    "knowledge.json",
}
_INTERNAL_FILE_EXTS = (".py", ".mjs", ".cjs", ".js", ".ts", ".cs", ".ps1", ".sqlite", ".db", ".json", ".jsonl")


def is_user_facing_file(path_str: str) -> bool:
    """Ritorna True solo per documenti reali dell'utente (esclude file interni di suite/codice/config)."""
    raw = str(path_str or "").strip().replace("\\", "/")
    if not raw:
        return False
    low = raw.lower().lstrip("./")
    if any(low.startswith(pref) for pref in _INTERNAL_FILE_PREFIXES):
        return False
    if any(seg in low for seg in ("/skills/", "/tools/", "/.agents/", "/.gemini/", "/tests/")):
        return False
    base = Path(raw).name.lower()
    if base in _INTERNAL_FILE_NAMES or base.startswith("skill_"):
        return False
    if any(base.endswith(ext) for ext in _INTERNAL_FILE_EXTS):
        return False
    return True


_DOMAIN_HUMAN_LABELS = {
    "preventivi": "Preventivo",
    "email": "Email",
    "pec": "PEC",
    "contabilita": "Contabilità",
    "fatture": "Fattura",
    "scadenze": "Scadenze",
    "calendario": "Calendario",
    "agenda": "Agenda",
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "documenti": "Documento",
    "contratti": "Contratto",
}


def humanize_episode_summary(text: str) -> str:
    """Ripulisce in presentazione eventuali dettagli/sigle tecniche residue da un riepilogo episodio."""
    s = str(text or "").strip()
    if not s:
        return ""
    # Rimuove parentesi puramente tecniche (UID, account IMAP, \Seen, X-Unsent)
    s = re.sub(r"\s*\([^)]*(?:\bUID\b|netsons_|\\Seen|X-Unsent|INBOX\.Drafts|final_reply)[^)]*\)", "", s, flags=re.IGNORECASE)
    # Sostituzioni puntuali di gergo tecnico con italiano naturale
    replacements = (
        (r"\bin\s+INBOX\.Drafts(?:\s+su\s+[a-z0-9_.-]+)?", "tra le Bozze email"),
        (r"\bINBOX\.Drafts\b", "Bozze email"),
        (r"\bfile\s+\.eml\s+locale\b", "bozza email"),
        (r"\bbozza\s+\.eml\s+locale\b", "bozza email"),
        (r"\bsenza\s+marcare\s+\\?Seen\b", "lasciata da leggere"),
        (r"\b\\Seen\s+non\s+impostato\b", "email lasciata da leggere"),
        (r"\bX-Unsent:\s*1\b", ""),
        (r"\bmappata\s+su\s+voce\s+listino\s+[A-Z0-9_-]+\b", "calcolata dal listino"),
        (r"\bstato\s+CHIARIMENTI\b", "in attesa di chiarimenti"),
        (r"\bstato\s+BOZZA\b", "in bozza"),
        (r"\bdopo\s+\d+\s+turni\s+senza\s+risposta\s+finale\s+n[ée]\s+generazione\s+bozza\b", "senza completare la bozza"),
        (r"\bfinal_reply\s+vuota;?\s*", ""),
        (r"\bnessun\s+write_file\s+eseguito\.?", ""),
        (r"\bapplicando\s+regole\s+Identit[àa]\s+Mittente:\s*", "con "),
        (r"\bsu\s+netsons_[a-z0-9_]+", ""),
        (r"\brubrica_contatti\.json\b", "rubrica"),
        (r"\btra\s+le\s+Bozze\s+email\s+e\s+bozza\s+email\b", "tra le Bozze email"),
    )
    for pat, rep in replacements:
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    # Ripulisce doppi spazi, parentesi vuote o punteggiatura doppia
    s = re.sub(r"\(\s*,?\s*\)", "", s)
    s = re.sub(r",\s*\)", ")", s)
    s = re.sub(r"\(\s*,\s*", "(", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;:")
    return s


def derive_episode_title(ep: Dict[str, Any]) -> str:
    """Ricava un titolo parlante in italiano per un episodio (mai 'Riepilogo del YYYY-MM-DD')."""
    if not isinstance(ep, dict):
        return "Attività Back-Office"
    for cand_key in ("title", "topic"):
        cand = str(ep.get(cand_key) or "").strip()
        if cand and not re.match(r"^riepilogo\s+del\s+\d{4}-\d{2}-\d{2}$", cand, flags=re.IGNORECASE):
            return cand[:78]

    domain_raw = str(ep.get("domain") or "").strip().lower()
    domain_lbl = _DOMAIN_HUMAN_LABELS.get(domain_raw, domain_raw.capitalize() if domain_raw else "")
    entities = [str(e).strip() for e in (ep.get("entities") or []) if str(e).strip()]
    primary_entity = entities[0] if entities else ""
    summary = str(ep.get("summary") or "").strip()
    status = str(ep.get("status") or "").strip().upper()

    # Cerca un eventuale codice pratica leggibile (es. PREV-2026-0008, FT-123)
    code_m = re.search(r"\b(PREV-\d{4}-\d{3,5}|FT[-/]?\d{2,6})\b", summary, flags=re.IGNORECASE)
    code_str = code_m.group(1).upper() if code_m else ""

    if domain_lbl and primary_entity:
        if code_str:
            return f"{domain_lbl} {primary_entity} ({code_str})"[:78]
        if status == "PENDING" and "interrotta" in summary.lower():
            return f"{domain_lbl} {primary_entity} — interrotta"[:78]
        return f"{domain_lbl} · {primary_entity}"[:78]
    if primary_entity:
        return f"Pratica {primary_entity}"[:78]

    # Fallback pulito dalla prima frase del summary
    clean_sum = humanize_episode_summary(summary)
    clean_sum = re.sub(
        r"^(?:Elaborata\s+richiesta\s+|Avviata\s+elaborazione\s+richiesta\s+|Rigenerato\s+|Preparata?\s+)",
        "",
        clean_sum,
        flags=re.IGNORECASE,
    ).strip()
    first_clause = re.split(r"[:.;]", clean_sum)[0].strip()
    if first_clause:
        return (first_clause[0].upper() + first_clause[1:])[:72]
    return domain_lbl or "Attività Back-Office"


# ---------------------------------------------------------------------------
# Piramide Temporale: Compattazione 7gg -> 4 sett -> Mesi
# ---------------------------------------------------------------------------

def _parse_date_safe(date_str: str) -> Optional[datetime.date]:
    try:
        return datetime.date.fromisoformat(str(date_str or "")[:10])
    except Exception:
        return None


def _iso_week_key(d: datetime.date) -> str:
    iso = d.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _iso_week_bounds(iso_week: str) -> Tuple[str, str]:
    m = re.match(r"^(\d{4})-W(\d{2})$", iso_week)
    if not m:
        return iso_week, iso_week
    yr, wk = int(m.group(1)), int(m.group(2))
    mon = datetime.date.fromisocalendar(yr, wk, 1)
    sun = datetime.date.fromisocalendar(yr, wk, 7)
    return mon.isoformat(), sun.isoformat()


def get_rollup_candidates(
    timeline: Dict[str, Any],
    reference_date: Optional[datetime.date] = None,
) -> Dict[str, Any]:
    """Individua settimane (da daily > 7gg) e mesi (da weekly > 35gg) pronti per rollup."""
    ref = reference_date or datetime.date.today()
    cutoff_daily = ref - datetime.timedelta(days=DAILY_RETENTION_DAYS)
    cutoff_weekly = ref - datetime.timedelta(days=DAILY_RETENTION_DAYS + WEEKLY_RETENTION_WEEKS * 7)

    weeks_to_rollup: Dict[str, List[Dict[str, Any]]] = {}
    for ep in timeline.get("daily", []):
        d = _parse_date_safe(str(ep.get("date") or ""))
        if d is not None and d < cutoff_daily:
            wk = _iso_week_key(d)
            weeks_to_rollup.setdefault(wk, []).append(ep)

    months_to_rollup: Dict[str, List[Dict[str, Any]]] = {}
    for w in timeline.get("weekly", []):
        to_d = _parse_date_safe(str(w.get("to_date") or w.get("from_date") or ""))
        if to_d is not None and to_d < cutoff_weekly:
            mo = to_d.strftime("%Y-%m")
            months_to_rollup.setdefault(mo, []).append(w)

    return {
        "weeks_to_rollup": weeks_to_rollup,
        "months_to_rollup": months_to_rollup,
        "needs_rollup": bool(weeks_to_rollup or months_to_rollup),
    }


def _dedupe_list(vals: Iterable[str], limit: int = 12) -> List[str]:
    out: List[str] = []
    seen = set()
    for v in vals:
        s = str(v or "").strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
            if len(out) >= limit:
                break
    return out


def compact_timeline_pyramid(
    timeline: Dict[str, Any],
    rollup_ops: Optional[Dict[str, Any]] = None,
    reference_date: Optional[datetime.date] = None,
) -> Dict[str, Any]:
    """Compatta daily (>7gg) -> weekly e weekly (>35gg) -> monthly in modo idempotente."""
    ref = reference_date or datetime.date.today()
    cutoff_daily = ref - datetime.timedelta(days=DAILY_RETENTION_DAYS)
    cutoff_weekly = ref - datetime.timedelta(days=DAILY_RETENTION_DAYS + WEEKLY_RETENTION_WEEKS * 7)

    rollup_ops = rollup_ops or {}
    llm_weekly = {
        str(w.get("iso_week")): w
        for w in (rollup_ops.get("weekly_summaries") or [])
        if isinstance(w, dict) and w.get("iso_week")
    }
    llm_monthly = {
        str(m.get("month")): m
        for m in (rollup_ops.get("monthly_summaries") or [])
        if isinstance(m, dict) and m.get("month")
    }

    # 1. Daily -> Weekly
    kept_daily: List[Dict[str, Any]] = []
    overflow_by_week: Dict[str, List[Dict[str, Any]]] = {}
    for ep in timeline.get("daily", []):
        d = _parse_date_safe(str(ep.get("date") or ""))
        if d is not None and d < cutoff_daily:
            overflow_by_week.setdefault(_iso_week_key(d), []).append(ep)
        else:
            kept_daily.append(ep)

    weekly_by_key: Dict[str, Dict[str, Any]] = {
        str(w.get("iso_week")): dict(w)
        for w in timeline.get("weekly", [])
        if isinstance(w, dict) and w.get("iso_week")
    }

    weekly_rolled = 0
    for wk, eps in sorted(overflow_by_week.items()):
        from_d, to_d = _iso_week_bounds(wk)
        prev = weekly_by_key.get(wk)
        llm_w = llm_weekly.get(wk)

        all_entities = _dedupe_list(
            list((prev or {}).get("entities") or [])
            + [e for ep in eps for e in (ep.get("entities") or [])]
            + list((llm_w or {}).get("entities") or []),
            limit=12,
        )
        all_files = _dedupe_list(
            list((prev or {}).get("key_files") or [])
            + [f for ep in eps for f in (ep.get("files") or [])]
            + list((llm_w or {}).get("key_files") or []),
            limit=10,
        )
        all_cids = _dedupe_list(
            list((prev or {}).get("conv_ids") or [])
            + [str(ep.get("conv_id") or "") for ep in eps],
            limit=30,
        )

        if llm_w and str(llm_w.get("summary") or "").strip():
            summary = sanitize_text_for_memory(str(llm_w["summary"]), redact_financial_ids=True)[:420]
        else:
            parts = []
            if prev and prev.get("summary"):
                parts.append(str(prev["summary"]))
            for ep in eps:
                st = str(ep.get("status") or "DONE")
                sm = str(ep.get("summary") or "").strip()
                if sm:
                    parts.append(f"[{st}] {sm}")
            summary = "; ".join(_dedupe_list(parts, limit=8))[:420]

        weekly_by_key[wk] = {
            "iso_week": wk,
            "from_date": from_d,
            "to_date": to_d,
            "summary": summary,
            "entities": all_entities,
            "key_files": all_files,
            "conv_ids": all_cids,
            "updated_at": now_iso(),
        }
        weekly_rolled += 1

    # 2. Weekly -> Monthly
    kept_weekly: List[Dict[str, Any]] = []
    overflow_by_month: Dict[str, List[Dict[str, Any]]] = {}
    for wk, wobj in sorted(weekly_by_key.items()):
        to_d = _parse_date_safe(str(wobj.get("to_date") or wobj.get("from_date") or ""))
        if to_d is not None and to_d < cutoff_weekly:
            mo = to_d.strftime("%Y-%m")
            overflow_by_month.setdefault(mo, []).append(wobj)
        else:
            kept_weekly.append(wobj)

    monthly_by_key: Dict[str, Dict[str, Any]] = {
        str(m.get("month")): dict(m)
        for m in timeline.get("monthly", [])
        if isinstance(m, dict) and m.get("month")
    }

    monthly_rolled = 0
    for mo, wlist in sorted(overflow_by_month.items()):
        prev = monthly_by_key.get(mo)
        llm_m = llm_monthly.get(mo)
        all_entities = _dedupe_list(
            list((prev or {}).get("entities") or [])
            + [e for w in wlist for e in (w.get("entities") or [])]
            + list((llm_m or {}).get("entities") or []),
            limit=15,
        )
        all_cids = _dedupe_list(
            list((prev or {}).get("conv_ids") or [])
            + [c for w in wlist for c in (w.get("conv_ids") or [])],
            limit=50,
        )
        if llm_m and str(llm_m.get("summary") or "").strip():
            summary = sanitize_text_for_memory(str(llm_m["summary"]), redact_financial_ids=True)[:420]
        else:
            parts = []
            if prev and prev.get("summary"):
                parts.append(str(prev["summary"]))
            for w in wlist:
                sm = str(w.get("summary") or "").strip()
                if sm:
                    parts.append(f"{w.get('iso_week')}: {sm}")
            summary = " | ".join(_dedupe_list(parts, limit=6))[:420]

        monthly_by_key[mo] = {
            "month": mo,
            "summary": summary,
            "entities": all_entities,
            "conv_ids": all_cids,
            "updated_at": now_iso(),
        }
        monthly_rolled += 1

    # Ordina cronologicamente (più recenti prima su daily/weekly/monthly)
    kept_daily.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("ts") or "")), reverse=True)
    kept_weekly.sort(key=lambda x: str(x.get("iso_week") or ""), reverse=True)
    kept_monthly = sorted(monthly_by_key.values(), key=lambda x: str(x.get("month") or ""), reverse=True)

    timeline["daily"] = kept_daily
    timeline["weekly"] = kept_weekly
    timeline["monthly"] = kept_monthly
    if weekly_rolled or monthly_rolled:
        timeline.setdefault("meta", {})["last_rollup_at"] = now_iso()

    return {
        "weekly_rolled": weekly_rolled,
        "monthly_rolled": monthly_rolled,
        "daily_count": len(kept_daily),
        "weekly_count": len(kept_weekly),
        "monthly_count": len(kept_monthly),
    }


# ---------------------------------------------------------------------------
# Isolamento Progetto / Workspace & Cache Metadati Conversazioni
# ---------------------------------------------------------------------------

def _normalize_path_str(raw: str) -> str:
    """Normalizza URI file:///, virgolette spurie, double-slash e drive Windows."""
    s = str(raw or "").strip().strip('"').strip("'").strip()
    if not s:
        return ""
    if s.lower().startswith("file:///"):
        s = urllib.parse.unquote(s[8:])
    elif s.lower().startswith("file://"):
        s = urllib.parse.unquote(s[7:])
    s = s.replace("\\", "/")
    s = re.sub(r"/{2,}", "/", s)
    if len(s) >= 2 and s[1] == ":":
        s = s[0].lower() + s[1:]
    return s.rstrip("/")


def _extract_project_resource_paths(proj_data: Dict[str, Any]) -> List[str]:
    paths: List[str] = []
    pr = proj_data.get("projectResources")
    resources = pr.get("resources") if isinstance(pr, dict) else []
    if not isinstance(resources, list):
        return paths
    for item in resources:
        if not isinstance(item, dict):
            continue
        candidates = []
        gf = item.get("gitFolder")
        if isinstance(gf, dict) and gf.get("folderUri"):
            candidates.append(str(gf["folderUri"]))
        for k in ("folderUri", "uri", "path"):
            if item.get(k):
                candidates.append(str(item[k]))
        for c in candidates:
            norm = _normalize_path_str(c)
            if norm and norm not in paths:
                paths.append(norm)
    return paths


WATCHER_SIDECAR_ID = "backoffice_watcher"


def _is_watcher_sidecar_id(sid: Any) -> bool:
    """Ritorna True per standalone `backoffice_watcher` o plugin `<plugin>/backoffice_watcher` (anche URL-encoded)."""
    if not isinstance(sid, str):
        return False
    clean = sid.strip()
    if not clean:
        return False
    norm = urllib.parse.unquote(clean).strip().lower()
    if not norm:
        return False
    return norm == WATCHER_SIDECAR_ID or norm.endswith(f"/{WATCHER_SIDECAR_ID}")


def _is_watcher_sidecar_project(proj_data: Dict[str, Any]) -> bool:
    if not isinstance(proj_data, dict):
        return False
    sc = proj_data.get("sidecar")
    if isinstance(sc, dict) and _is_watcher_sidecar_id(sc.get("sidecarId")):
        return True
    scs = proj_data.get("sidecars")
    if isinstance(scs, list) and any(
        isinstance(x, dict) and _is_watcher_sidecar_id(x.get("sidecarId"))
        for x in scs
    ):
        return True
    if str(proj_data.get("name") or "").strip().lower() == "centro notifiche back-office":
        return True
    return False


def _is_sidecar_project(proj_data: Dict[str, Any]) -> bool:
    # 1. Il progetto dedicato al watcher Centro Notifiche è sempre un sidecar da escludere di default.
    if _is_watcher_sidecar_project(proj_data):
        return True
    # 2. Utility sidecar senza risorse workspace reali (es. docx_preview, swarm_board, test_event_trigger).
    has_sidecar_meta = (
        (isinstance(proj_data.get("sidecar"), dict) and bool(proj_data["sidecar"]))
        or (isinstance(proj_data.get("sidecars"), list) and bool(proj_data["sidecars"]))
    )
    if has_sidecar_meta and not _extract_project_resource_paths(proj_data):
        return True
    return False


def _is_watcher_sidecar_project_id(pid: str, projects_dir: Path) -> bool:
    clean_pid = str(pid or "").strip()
    if not clean_pid or not projects_dir.is_dir():
        return False
    pf = projects_dir / f"{clean_pid}.json"
    if not pf.is_file():
        return False
    try:
        data = json.loads(pf.read_text(encoding="utf-8", errors="replace"))
        return isinstance(data, dict) and _is_watcher_sidecar_project(data)
    except Exception:
        return False


def discover_backoffice_project_ids(
    user_root: Optional[Path | str] = None,
    engine_root: Optional[Path | str] = None,
    projects_dir: Optional[Path | str] = None,
    explicit_allowed_ids: Optional[Sequence[str]] = None,
    include_watcher_project: bool = False,
) -> List[str]:
    """Individua automaticamente i `projectId` Antigravity appartenenti al workspace Back-Office."""
    if explicit_allowed_ids:
        cleaned = [str(x).strip() for x in explicit_allowed_ids if str(x).strip()]
        if cleaned:
            return cleaned

    u_root = _resolve_user_root(user_root)
    e_root = Path(engine_root).expanduser().resolve() if engine_root else ENGINE_ROOT.resolve()
    u_norm = _normalize_path_str(str(u_root))
    e_norm = _normalize_path_str(str(e_root))
    is_fallback_utente = (u_norm == _normalize_path_str(str(e_root / "utente")))

    pdir = Path(projects_dir).expanduser().resolve() if projects_dir else (Path.home() / ".gemini" / "config" / "projects")
    matched: List[str] = []
    if pdir.is_dir():
        for pf in sorted(pdir.glob("*.json")):
            try:
                data = json.loads(pf.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            pid = str(data.get("id") or pf.stem).strip()
            if not pid:
                continue
            is_sc = _is_sidecar_project(data)
            if is_sc:
                if not include_watcher_project or not _is_watcher_sidecar_project(data):
                    continue
            res_paths = _extract_project_resource_paths(data)
            if not res_paths:
                continue
            has_user = any(rp == u_norm for rp in res_paths)
            has_engine = any(rp == e_norm for rp in res_paths)
            if has_user or (is_fallback_utente and has_engine):
                if pid not in matched:
                    matched.append(pid)

    if not matched:
        # Hint da <USER_ROOT>/config/watcher_rules.json -> wakeup.project (escludendo sempre il watcher sidecar)
        try:
            wr_path = u_root / "config" / "watcher_rules.json"
            if wr_path.is_file():
                wr_data = json.loads(wr_path.read_text(encoding="utf-8", errors="replace"))
                hint_pid = str(((wr_data.get("wakeup") or {}).get("project") if isinstance(wr_data, dict) else "") or "").strip()
                if hint_pid and (include_watcher_project or not _is_watcher_sidecar_project_id(hint_pid, pdir)):
                    matched.append(hint_pid)
        except Exception:
            pass

    if not matched:
        env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        if env_pid and (include_watcher_project or not _is_watcher_sidecar_project_id(env_pid, pdir)):
            matched.append(env_pid)
    return matched


def get_conv_project_cache_path(user_root: Optional[Path | str] = None) -> Path:
    u_root = _resolve_user_root(user_root)
    return workspace_paths.get_runtime_dir(user_root=u_root) / "conv_project_cache.json"


def load_conv_project_cache(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    path = get_conv_project_cache_path(user_root)
    if not path.is_file():
        return {"updated_at": None, "allowed_project_ids": [], "conversations": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("conversations"), dict):
            return raw
    except Exception:
        pass
    return {"updated_at": None, "allowed_project_ids": [], "conversations": {}}


def refresh_project_conversation_cache(
    user_root: Optional[Path | str],
    allowed_project_ids: Sequence[str],
    page_size: int = 100,
    timeout: int = 15,
) -> Dict[str, Any]:
    """
    Aggiorna `<USER_ROOT>/runtime/conv_project_cache.json` tramite 1 chiamata
    `ConversationService/ListConversations(projectId=pid, parentConversationId="")` per progetto.
    Fail-safe se Language Server non raggiungibile.
    """
    u_root = _resolve_user_root(user_root)
    cache = load_conv_project_cache(u_root)
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf or not allowed_project_ids:
        return cache

    convs_map: Dict[str, Dict[str, Any]] = dict(cache.get("conversations") or {})
    fetched_any = False
    url = f"http://{addr}/product.v1.ConversationService/ListConversations"

    for pid in allowed_project_ids:
        clean_pid = str(pid or "").strip()
        if not clean_pid:
            continue
        body = {
            "projectId": clean_pid,
            "parentConversationId": "",
            "pageSize": max(10, min(100, int(page_size))),
        }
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
                for c in (parsed.get("conversations") or []):
                    if not isinstance(c, dict):
                        continue
                    cid = str(c.get("id") or "").strip()
                    if not cid:
                        continue
                    meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
                    ann = c.get("annotations") if isinstance(c.get("annotations"), dict) else {}
                    st = c.get("state") if isinstance(c.get("state"), dict) else {}
                    convs_map[cid] = {
                        "project_id": str(meta.get("projectId") or clean_pid).strip(),
                        "parent_id": str(meta.get("parentConversationId") or "").strip(),
                        "tags": list(meta.get("tags") or []),
                        "title": str(ann.get("title") or st.get("summary") or "")[:120],
                        "update_time": str(st.get("updateTime") or ""),
                    }
                fetched_any = True
        except Exception:
            continue

    if fetched_any:
        new_cache = {
            "updated_at": now_iso(),
            "allowed_project_ids": [str(x) for x in allowed_project_ids],
            "conversations": convs_map,
        }
        try:
            atomic_write_json(get_conv_project_cache_path(u_root), new_cache)
        except Exception:
            pass
        return new_cache
    return cache


def _allowed_workspace_prefixes(user_root: Path, engine_root: Optional[Path] = None) -> List[str]:
    e_root = Path(engine_root).expanduser().resolve() if engine_root else ENGINE_ROOT.resolve()
    raw_dirs: List[Optional[Path]] = [
        user_root,
        e_root,
        workspace_paths.get_work_dir(user_root=user_root),
        workspace_paths.get_nas_dir(user_root=user_root),
        workspace_paths.get_scansioni_dir(user_root=user_root),
    ]
    prefixes: List[str] = []
    for d in raw_dirs:
        if d is not None:
            norm = _normalize_path_str(str(d))
            if norm and norm not in prefixes:
                prefixes.append(norm)
    return prefixes


def _is_path_under_any(norm_path: str, prefixes: Sequence[str]) -> bool:
    for pref in prefixes:
        if norm_path == pref or norm_path.startswith(pref + "/"):
            return True
    return False


def _is_ignorable_system_path(norm_path: str) -> bool:
    return (
        "/.gemini/antigravity/brain/" in norm_path
        or "/appdata/local/temp/" in norm_path
        or norm_path.startswith("/tmp/")
    )


def check_workspace_ownership(
    skel: Dict[str, Any],
    user_root: Path,
    allowed_convs: Optional[Dict[str, Dict[str, Any]]] = None,
    allowed_project_ids: Optional[Sequence[str]] = None,
    strict: bool = True,
    engine_root: Optional[Path] = None,
) -> Tuple[bool, str]:
    """
    Verifica appartenenza al progetto Back-Office (fail-closed in modalità strict).
    Ritorna `(ok, reason_if_rejected)`.
    """
    cid = str(skel.get("conv_id") or "")
    allowed_pid_set = {str(p).strip() for p in (allowed_project_ids or []) if str(p).strip()}

    # 1. Se abbiamo metadati ufficiali da ConversationService/cache
    if allowed_convs:
        meta = allowed_convs.get(cid)
        if meta is None:
            return False, "foreign_project"
        if str(meta.get("parent_id") or "").strip():
            return False, "subagent_parent_id"
        if allowed_pid_set and str(meta.get("project_id") or "").strip() not in allowed_pid_set:
            return False, "foreign_project"
        tags = {str(t).strip().lower() for t in (meta.get("tags") or [])}
        if tags.intersection(SYSTEM_CONV_TAGS):
            return False, "system_tagged_session"
        return True, ""

    # 2. Fallback offline su path/workspace (fail-closed quando strict=True)
    if not strict:
        return True, ""

    prefixes = _allowed_workspace_prefixes(user_root, engine_root=engine_root)
    all_paths = list(skel.get("files_touched") or []) + list(skel.get("files_modified") or [])
    # Estrae eventuali path Windows assoluti nei prompt/comandi
    text_blob = " \n ".join(list(skel.get("user_messages") or []) + list(skel.get("commands_used") or []))
    for m in re.finditer(r"[A-Za-z]:[\\/][^\s\"'<>|;]+", text_blob):
        all_paths.append(m.group(0))

    has_allowed_evidence = False
    for raw_p in all_paths:
        np = _normalize_path_str(raw_p)
        if not np or _is_ignorable_system_path(np):
            continue
        if _is_path_under_any(np, prefixes):
            has_allowed_evidence = True
        elif len(np) >= 3 and np[1] == ":":
            # Path assoluto su disco chiaramente fuori da tutti i mount Back-Office!
            return False, "foreign_workspace_path"

    if has_allowed_evidence:
        return True, ""
    return False, "unverified_project"


# ---------------------------------------------------------------------------
# Scanner 0-Token di `brain/*/transcript.jsonl`
# ---------------------------------------------------------------------------

def get_default_brain_dir(override: Optional[Path | str] = None) -> Path:
    if override:
        return Path(override).expanduser().resolve()
    env_dir = os.environ.get("BACKOFFICE_BRAIN_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".gemini" / "antigravity" / "brain").resolve()


def _clean_user_prompt(raw: str) -> str:
    txt = str(raw or "")
    # Se contiene <USER_REQUEST>...</USER_REQUEST>, estrai il contenuto interno
    m = re.search(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>", txt, re.IGNORECASE)
    if m:
        txt = m.group(1)
    txt = re.sub(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", " ", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<SYSTEM_MESSAGE>[\s\S]*?</SYSTEM_MESSAGE>", " ", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


_USER_WORK_DOC_EXTS = (
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx", ".odt", ".ods",
    ".rtf", ".eml", ".ics", ".vcf", ".html", ".htm", ".md", ".markdown", ".txt",
    ".mid", ".midi", ".wav", ".mp3", ".mp4", ".mov", ".png", ".jpg", ".jpeg", ".webp",
)

_INTERNAL_DOC_NAMES = frozenset({
    "agents.md", "gemini.md", "procedura.md", "skill.md", "readme.md",
    "changelog.md", "ottimizzazioni_applicate.md", "note_manutentore.md",
    "indice.md", "indice_auto.md",
})

_INTERNAL_PATH_SEGS = (
    "/skills/", "/tools/", "/.agents/", "/procedure/_sistema/",
    "/procedure/_blueprint/", "/tests/", "/infra/", "/installer/",
    "/manutentore/", "/docx_preview_sidecar/", "/ahk_suite/", "/.gemini/", "/scratch/",
)


def _is_user_work_document(path_str: str) -> bool:
    """True per documenti/media reali su cui l'utente lavora (esclude codice/regole/internal)."""
    nfp = _normalize_path_str(path_str).lower()
    if not nfp:
        return False
    if any(seg in nfp for seg in _INTERNAL_PATH_SEGS):
        return False
    base = Path(nfp).name.lower()
    if base in _INTERNAL_DOC_NAMES or base.startswith("skill_") or base.startswith("direttive_"):
        return False
    return any(base.endswith(ext) for ext in _USER_WORK_DOC_EXTS)


def _is_engine_code_or_rules_path(path_str: str, engine_root_norm: str) -> bool:
    """True se il path appartiene all'Engine e NON è un semplice documento utente."""
    nmf = _normalize_path_str(path_str).lower()
    if not nmf:
        return False
    e_norm_low = engine_root_norm.lower()
    in_engine = (e_norm_low and (nmf == e_norm_low or nmf.startswith(e_norm_low + "/"))) or "/back-office-agents-suite/" in nmf
    if not in_engine:
        return False
    return not _is_user_work_document(nmf)


def classify_session_mode(
    user_prompts: Sequence[str],
    raw_first_prompt: str,
    turns_count: int,
    files_touched: Sequence[str],
    tools_used: Sequence[str] = (),
    is_subagent: bool = False,
    files_modified: Sequence[str] = (),
    commands_used: Sequence[str] = (),
    final_reply: str = "",
    engine_root: Optional[Path | str] = None,
) -> Tuple[str, str]:
    """Classifica la sessione in 3 fasce: ('full', ''), ('preferences_only', dev_reason), ('exclude', reason)."""
    raw_low = str(raw_first_prompt or "").lower()
    joined_low = " \n ".join(user_prompts).lower()
    reply_low = str(final_reply or "").lower()
    tools_set = {str(t).strip().lower() for t in tools_used}

    if MEMORY_DIGEST_MARKER.lower() in raw_low or MEMORY_DIGEST_MARKER.lower() in joined_low:
        return "exclude", "memory_digest_self"
    if AUTO_PROC_BUILDER_MARKER.lower() in raw_low or AUTO_PROC_BUILDER_MARKER.lower() in joined_low:
        return "exclude", "auto_proc_builder_self"
    if any(mk in raw_low or mk in joined_low for mk in TRIAGE_MARKERS):
        return "exclude", "watcher_triage"
    if re.match(r"^\s*\[richiesta\s+#\d+\]", raw_low) or "rilevata dal watcher" in raw_low:
        return "exclude", "watcher_auto_request"

    # Subagenti: step 0 SYSTEM_MESSAGE o firme esplicite in prompt/risposta
    if is_subagent:
        return "exclude", "subagent_system_start"
    if any(mk in raw_low or mk in joined_low for mk in SUBAGENT_MARKERS):
        return "exclude", "subagent_delegation"
    if any(mk in reply_low for mk in SUBAGENT_REPLY_MARKERS):
        return "exclude", "subagent_reply_signature"

    # Orchestrazione multi-agente L1/L2/L3 (esclusiva del Manutentore per AGENTS.md)
    if "invoke_subagent" in tools_set and ("manage_subagents" in tools_set or "send_message" in tools_set):
        return "exclude", "multi_agent_orchestration"

    if turns_count < 1 or not user_prompts:
        return "exclude", "empty_session"

    # Chat banali (1 solo messaggio brevissimo senza file/tool)
    if len(user_prompts) == 1 and len(user_prompts[0]) < 40 and not files_touched and not tools_used:
        return "exclude", "trivial_greeting"

    # Rilevamento sessioni dev/manutentore (priorità invariata)
    dev_reason = ""
    e_norm = _normalize_path_str(str(Path(engine_root).expanduser().resolve() if engine_root else ENGINE_ROOT.resolve()))
    for mf in files_modified:
        nmf = _normalize_path_str(mf)
        if not nmf:
            continue
        if _is_engine_code_or_rules_path(nmf, e_norm):
            dev_reason = "engine_code_modified"
            break
        if nmf.endswith("/agents.md") or "/skills/" in nmf:
            dev_reason = "dev_rules_modified"
            break

    if not dev_reason:
        for fp in list(files_touched) + list(files_modified):
            nfp = _normalize_path_str(fp)
            if not nfp:
                continue
            if any(nfp.endswith(ext) for ext in DEV_EXTENSIONS):
                dev_reason = "dev_source_files"
                break
            if any(frag in nfp for frag in DEV_PATH_FRAGMENTS):
                dev_reason = "dev_source_files"
                break

    if not dev_reason:
        cmds_low = " \n ".join(commands_used).lower()
        if any(cm in cmds_low for cm in DEV_COMMAND_MARKERS):
            dev_reason = "dev_commands"

    if not dev_reason:
        if "commit e push" in reply_low or "origin/main" in reply_low or ("**commit**:" in reply_low and "push" in reply_low):
            dev_reason = "dev_git_reply"

    if not dev_reason:
        if any(mk in joined_low for mk in MAINTAINER_MARKERS):
            dev_reason = "maintainer_session"

    if not dev_reason:
        tokens = set(re.findall(r"[a-z0-9_.]+", joined_low))
        dev_hits = tokens.intersection(DEV_KEYWORDS)
        dev_thresh = 3 if len(joined_low) >= 500 else 2
        if len(dev_hits) >= dev_thresh:
            dev_reason = "dev_technical_session"

    if dev_reason:
        has_user_work_docs = any(_is_user_work_document(f) for f in files_modified)
        if has_user_work_docs:
            return "preferences_only", dev_reason
        return "exclude", dev_reason

    return "full", ""


def is_excluded_session(
    user_prompts: Sequence[str],
    raw_first_prompt: str,
    turns_count: int,
    files_touched: Sequence[str],
    tools_used: Sequence[str] = (),
    is_subagent: bool = False,
    files_modified: Sequence[str] = (),
    commands_used: Sequence[str] = (),
    final_reply: str = "",
    engine_root: Optional[Path | str] = None,
) -> Tuple[bool, str]:
    """Compat wrapper: True se la sessione non entra nel digest completo."""
    mode, reason = classify_session_mode(
        user_prompts=user_prompts,
        raw_first_prompt=raw_first_prompt,
        turns_count=turns_count,
        files_touched=files_touched,
        tools_used=tools_used,
        is_subagent=is_subagent,
        files_modified=files_modified,
        commands_used=commands_used,
        final_reply=final_reply,
        engine_root=engine_root,
    )
    return mode != "full", reason


def parse_transcript_skeleton(session_dir: Path) -> Optional[Dict[str, Any]]:
    """Estrae uno scheletro compatto a 0 token da `transcript.jsonl`."""
    log_file = session_dir / ".system_generated" / "logs" / "transcript.jsonl"
    if not log_file.is_file():
        return None
    try:
        st = log_file.stat()
    except OSError:
        return None

    conv_id = session_dir.name
    user_prompts: List[str] = []
    raw_first_prompt = ""
    final_reply = ""
    files_touched: List[str] = []
    files_modified: List[str] = []
    files_seen = set()
    mod_seen = set()
    commands_used: List[str] = []
    tools_used = set()
    turns_count = 0
    first_at = ""
    last_at = ""
    first_record_source = ""
    first_record_type = ""
    seen_first_record = False

    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if not isinstance(rec, dict):
                    continue
                src = str(rec.get("source") or "")
                rtype = str(rec.get("type") or "")
                if not seen_first_record:
                    first_record_source = src
                    first_record_type = rtype
                    seen_first_record = True

                ts = str(rec.get("created_at") or "").strip()
                if ts:
                    if not first_at:
                        first_at = ts
                    last_at = ts

                content = str(rec.get("content") or "")

                if src == "USER_EXPLICIT" or rtype == "USER_INPUT":
                    if not raw_first_prompt and content.strip():
                        raw_first_prompt = content.strip()
                    cleaned = _clean_user_prompt(content)
                    if cleaned:
                        user_prompts.append(cleaned)

                elif rtype == "PLANNER_RESPONSE":
                    turns_count += 1
                    if content.strip():
                        final_reply = re.sub(r"\s+", " ", content.strip())[:500]
                    for tc in (rec.get("tool_calls") or []):
                        if not isinstance(tc, dict):
                            continue
                        tname = str(tc.get("name") or "").strip()
                        if tname:
                            tools_used.add(tname)
                        targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                        if tname in ("read_file", "view_file", "write_file", "edit_file"):
                            p = targs.get("Path") or targs.get("path")
                            if p:
                                np = _normalize_path_str(str(p))
                                if np and "/.system_generated/" not in np:
                                    if np not in files_seen:
                                        files_seen.add(np)
                                        files_touched.append(np)
                                    if tname in ("write_file", "edit_file") and np not in mod_seen:
                                        mod_seen.add(np)
                                        files_modified.append(np)
                        elif tname == "run_command" and len(commands_used) < 15:
                            cmd_s = str(targs.get("CommandLine") or "").strip()
                            if cmd_s:
                                commands_used.append(cmd_s[:180])
    except OSError:
        return None

    def _iso_to_local_date(ts_str: str) -> Optional[str]:
        raw_ts = str(ts_str or "").strip()
        if len(raw_ts) < 10:
            return None
        try:
            iso_norm = raw_ts[:-1] + "+00:00" if raw_ts.endswith("Z") else raw_ts
            dt_obj = datetime.datetime.fromisoformat(iso_norm)
            if dt_obj.tzinfo is not None:
                dt_obj = dt_obj.astimezone()
            return dt_obj.strftime("%Y-%m-%d")
        except Exception:
            return raw_ts[:10]

    mtime_date = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
    started_date = _iso_to_local_date(first_at) or mtime_date
    last_activity_date = _iso_to_local_date(last_at) or mtime_date
    ep_date = started_date
    is_subagent = (first_record_source.upper() == "SYSTEM" or first_record_type.upper() == "SYSTEM_MESSAGE")

    return {
        "conv_id": conv_id,
        "date": ep_date,
        "last_activity_date": last_activity_date,
        "first_at": first_at,
        "last_at": last_at,
        "mtime": float(st.st_mtime),
        "size": int(st.st_size),
        "turns_count": turns_count,
        "is_subagent": is_subagent,
        "raw_first_prompt": raw_first_prompt,
        "user_messages": user_prompts,
        "final_reply": final_reply,
        "files_touched": files_touched[:12],
        "files_modified": files_modified[:12],
        "commands_used": commands_used[:15],
        "tools_used": sorted(tools_used)[:12],
    }


def scan_today_activity(
    brain_dir: Optional[Path | str] = None,
    exclude_conv_id: str = "",
    max_items: int = 8,
    reference_date: Optional[datetime.date] = None,
    user_root: Optional[Path | str] = None,
    strict_project_isolation: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """Scanner deterministico 0-token delle conversazioni odierne (isolato per progetto, 0 chiamate HTTP)."""
    bdir = get_default_brain_dir(brain_dir)
    if not bdir.is_dir():
        return []
    u_root = _resolve_user_root(user_root)
    is_custom_brain = brain_dir is not None
    strict = (not is_custom_brain) if strict_project_isolation is None else bool(strict_project_isolation)

    cache = load_conv_project_cache(u_root) if strict else {}
    allowed_convs = cache.get("conversations") if isinstance(cache.get("conversations"), dict) and cache.get("conversations") else None
    allowed_pids = cache.get("allowed_project_ids") if isinstance(cache.get("allowed_project_ids"), list) else []

    target_date = today_str(reference_date)
    excl = str(exclude_conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    candidates: List[Tuple[float, Path]] = []
    try:
        for entry in bdir.iterdir():
            if not entry.is_dir():
                continue
            if excl and entry.name == excl:
                continue
            if allowed_convs is not None and entry.name not in allowed_convs:
                continue
            log_file = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if not log_file.is_file():
                continue
            try:
                mt = log_file.stat().st_mtime
            except OSError:
                continue
            if datetime.datetime.fromtimestamp(mt).strftime("%Y-%m-%d") == target_date:
                candidates.append((mt, entry))
    except OSError:
        return []

    candidates.sort(key=lambda x: x[0], reverse=True)
    out: List[Dict[str, Any]] = []
    for _, sdir in candidates:
        skel = parse_transcript_skeleton(sdir)
        if not skel:
            continue
        if str(skel.get("date") or "") != target_date:
            continue
        ok_ws, _ = check_workspace_ownership(
            skel,
            user_root=u_root,
            allowed_convs=allowed_convs,
            allowed_project_ids=allowed_pids,
            strict=strict,
        )
        if not ok_ws:
            continue
        excluded, _ = is_excluded_session(
            skel["user_messages"],
            skel["raw_first_prompt"],
            skel["turns_count"],
            skel["files_touched"],
            skel["tools_used"],
            is_subagent=skel["is_subagent"],
            files_modified=skel["files_modified"],
            commands_used=skel["commands_used"],
            final_reply=skel["final_reply"],
        )
        if excluded:
            continue
        first_msg = skel["user_messages"][0][:180] if skel["user_messages"] else ""
        cached_meta = (allowed_convs or {}).get(skel["conv_id"]) if isinstance(allowed_convs, dict) else None
        cached_title = str((cached_meta or {}).get("title") or "").strip() if isinstance(cached_meta, dict) else ""
        out.append({
            "conv_id": skel["conv_id"],
            "title": cached_title,
            "updated_at": datetime.datetime.fromtimestamp(skel["mtime"]).strftime("%H:%M"),
            "turns": skel["turns_count"],
            "prompt": sanitize_text_for_memory(first_msg, redact_financial_ids=True),
            "files": [Path(p).name for p in skel["files_touched"][:4]],
        })
        if len(out) >= max_items:
            break
    return out


def extract_pending_skeletons(
    user_root: Optional[Path | str] = None,
    brain_dir: Optional[Path | str] = None,
    min_idle_minutes: int = 20,
    max_sessions: int = 10,
    exclude_conv_id: str = "",
    now_ts: Optional[float] = None,
    lookback_days: int = 7,
    allowed_project_ids: Optional[Sequence[str]] = None,
    strict_project_isolation: Optional[bool] = None,
    use_conversation_service: Optional[bool] = None,
    enabled_since: Optional[str] = None,
    only_conv_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Estrae le conversazioni nuove/modificate e idle del SOLO progetto Back-Office (più recenti prima)."""
    u_root = _resolve_user_root(user_root)
    bdir = get_default_brain_dir(brain_dir)
    timeline = load_timeline(u_root)
    processed: Dict[str, Any] = timeline.get("meta", {}).get("processed_convs", {})

    target_ids = [str(c).strip() for c in (only_conv_ids or []) if str(c).strip()]
    is_targeted = bool(target_ids)

    is_custom_brain = brain_dir is not None
    strict = False if is_targeted else ((not is_custom_brain) if strict_project_isolation is None else bool(strict_project_isolation))
    use_cs = False if is_targeted else ((not is_custom_brain) if use_conversation_service is None else bool(use_conversation_service))

    resolved_pids: List[str] = []
    allowed_convs: Optional[Dict[str, Dict[str, Any]]] = None
    if strict or allowed_project_ids:
        resolved_pids = discover_backoffice_project_ids(
            user_root=u_root,
            explicit_allowed_ids=allowed_project_ids,
        )
        if use_cs and resolved_pids:
            cache = refresh_project_conversation_cache(u_root, resolved_pids)
        else:
            cache = load_conv_project_cache(u_root)
        if isinstance(cache.get("conversations"), dict) and cache["conversations"]:
            allowed_convs = cache["conversations"]

    if not bdir.is_dir():
        return {
            "pending_sessions": [],
            "skipped_convs": {},
            "scanned": 0,
            "allowed_project_ids": resolved_pids,
        }

    now_epoch = float(now_ts if now_ts is not None else time.time())
    idle_cutoff = now_epoch - max(0, int(min_idle_minutes)) * 60.0
    lookback_cutoff = now_epoch - max(1, int(lookback_days)) * 86400.0

    # Watermark enabled_since (opzionale, da config o timeline.meta)
    eff_since = str(enabled_since or (timeline.get("meta") or {}).get("enabled_since") or "").strip()
    if eff_since:
        try:
            dt_since = datetime.datetime.fromisoformat(eff_since[:19])
            lookback_cutoff = max(lookback_cutoff, dt_since.timestamp())
        except Exception:
            pass

    today_d = datetime.datetime.fromtimestamp(now_epoch).strftime("%Y-%m-%d")
    excl = str(exclude_conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    candidates: List[Tuple[float, int, Path]] = []
    try:
        if is_targeted:
            entries_iter = [bdir / cid for cid in target_ids if (bdir / cid).is_dir()]
        # Fast-path: se abbiamo la mappa ufficiale ConversationService/cache, scansioniamo SOLO quei conv_id!
        elif allowed_convs is not None:
            entries_iter = [bdir / cid for cid in allowed_convs.keys() if (bdir / cid).is_dir()]
        else:
            entries_iter = [e for e in bdir.iterdir() if e.is_dir()]

        for entry in entries_iter:
            if not is_targeted and excl and entry.name == excl:
                continue
            log_file = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if not log_file.is_file():
                continue
            try:
                st = log_file.stat()
            except OSError:
                continue
            if not is_targeted:
                if st.st_mtime < lookback_cutoff:
                    continue
                prev = processed.get(entry.name)
                if isinstance(prev, dict):
                    if abs(float(prev.get("mtime") or 0) - float(st.st_mtime)) < 1.0 and int(prev.get("size") or 0) == int(st.st_size):
                        continue
                f_date = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
                if f_date == today_d and st.st_mtime > idle_cutoff:
                    continue
            candidates.append((st.st_mtime, st.st_size, entry))
    except OSError:
        return {
            "pending_sessions": [],
            "skipped_convs": {},
            "scanned": 0,
            "allowed_project_ids": resolved_pids,
        }

    # Più recenti prima: le chat di ieri/oggi hanno sempre priorità sullo storico vecchio!
    candidates.sort(key=lambda x: x[0], reverse=True)

    pending_sessions: List[Dict[str, Any]] = []
    skipped_convs: Dict[str, Dict[str, Any]] = {}
    scanned = 0

    for mt, sz, sdir in candidates:
        scanned += 1
        skel = parse_transcript_skeleton(sdir)
        if not skel:
            continue
        if not is_targeted:
            ok_ws, ws_reason = check_workspace_ownership(
                skel,
                user_root=u_root,
                allowed_convs=allowed_convs,
                allowed_project_ids=resolved_pids,
                strict=strict,
            )
            if not ok_ws:
                skipped_convs[skel["conv_id"]] = {
                    "mtime": float(mt),
                    "size": int(sz),
                    "distilled_at": now_iso(),
                    "skipped": True,
                    "reason": ws_reason,
                }
                continue

        mode, reason = classify_session_mode(
            skel["user_messages"],
            skel["raw_first_prompt"],
            skel["turns_count"],
            skel["files_touched"],
            skel["tools_used"],
            is_subagent=skel["is_subagent"],
            files_modified=skel["files_modified"],
            commands_used=skel["commands_used"],
            final_reply=skel["final_reply"],
        )
        if mode == "exclude":
            skipped_convs[skel["conv_id"]] = {
                "mtime": float(mt),
                "size": int(sz),
                "distilled_at": now_iso(),
                "skipped": True,
                "reason": reason,
            }
            continue

        clean_skel = {
            "conv_id": skel["conv_id"],
            "date": skel["date"],
            "turns_count": skel["turns_count"],
            "mtime": skel["mtime"],
            "size": skel["size"],
            "extract_mode": mode,
            "user_messages": [sanitize_text_for_memory(m, redact_financial_ids=True) for m in skel["user_messages"]],
            "final_reply": sanitize_text_for_memory(skel["final_reply"], redact_financial_ids=True),
            "files_touched": skel["files_touched"],
            "tools_used": skel["tools_used"],
        }
        if mode == "preferences_only":
            clean_skel["extract_reason"] = reason
        pending_sessions.append(clean_skel)
        if len(pending_sessions) >= max_sessions:
            break

    return {
        "pending_sessions": pending_sessions,
        "skipped_convs": skipped_convs,
        "scanned": scanned,
        "allowed_project_ids": resolved_pids,
    }


# ---------------------------------------------------------------------------
# Embedding Engine Locale (fastembed ONNX + numpy) con Graceful Fallback
# ---------------------------------------------------------------------------

def _vectors_disabled_by_env() -> bool:
    return os.environ.get("BACKOFFICE_MEMORY_DISABLE_VECTORS", "").strip().lower() in ("1", "true", "yes")


def is_vector_engine_available() -> Tuple[bool, str]:
    if _vectors_disabled_by_env():
        return False, "disabled_by_env"
    try:
        import numpy  # noqa: F401
        import fastembed  # noqa: F401
        return True, DEFAULT_EMBED_MODEL
    except Exception as exc:
        return False, f"unavailable:{type(exc).__name__}"


def get_fastembed_cache_dir() -> Path:
    """Restituisce una directory persistente per i modelli ONNX di fastembed (immune da TMPDIR)."""
    override = os.environ.get("BACKOFFICE_FASTEMBED_CACHE_DIR", "").strip()
    if override:
        cache_dir = Path(override).expanduser()
    elif os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app) if local_app else (Path.home() / "AppData" / "Local")
        cache_dir = base / "backoffice" / "models" / "fastembed_cache"
    else:
        cache_dir = Path.home() / ".cache" / "backoffice" / "fastembed_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def _get_embedder(model_name: str = DEFAULT_EMBED_MODEL) -> Any:
    if model_name in _EMBEDDER_CACHE:
        return _EMBEDDER_CACHE[model_name]
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    cache_dir = get_fastembed_cache_dir()
    from fastembed import TextEmbedding  # type: ignore

    try:
        emb = TextEmbedding(model_name=model_name, cache_dir=str(cache_dir))
    except TypeError:
        emb = TextEmbedding(model_name=model_name)
    _EMBEDDER_CACHE[model_name] = emb
    return emb


def _embed_texts(texts: Sequence[str], prefix: str = "passage: ", model_name: str = DEFAULT_EMBED_MODEL) -> Tuple[Optional[Any], int]:
    """Calcola embedding L2-normalizzati float32 via fastembed + numpy."""
    if not texts:
        return None, 0
    import numpy as np  # type: ignore

    embedder = _get_embedder(model_name)
    # I modelli E5 beneficiano dei prefissi 'passage: ' / 'query: '
    is_e5 = "e5" in model_name.lower()
    prepared = [f"{prefix}{t}" if is_e5 else str(t) for t in texts]
    vecs = list(embedder.embed(prepared))
    if not vecs:
        return None, 0
    arr = np.asarray(vecs, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    arr = arr / norms
    return arr, int(arr.shape[1])


# ---------------------------------------------------------------------------
# Indice Ibrido SQLite (`data/indices/memory_index.sqlite`)
# ---------------------------------------------------------------------------

def _init_index_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_docs (
            doc_id TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            scope TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            entity TEXT NOT NULL DEFAULT '',
            confidence TEXT NOT NULL DEFAULT '',
            date TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            meta_json TEXT NOT NULL DEFAULT '{}',
            content_hash TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
            doc_id UNINDEXED,
            title,
            body,
            entity,
            domain,
            tokenize='unicode61 remove_diacritics 2'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_vectors (
            doc_id TEXT PRIMARY KEY,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vec BLOB NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS index_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()


def _parse_memo_docs(user_root: Path) -> List[Dict[str, Any]]:
    """Estrae righe/note significative da `config/MEMO.md` (sola lettura, salta esempi)."""
    memo_path = workspace_paths.get_memo_md(user_root=user_root)
    if not memo_path.is_file():
        return []
    docs: List[Dict[str, Any]] = []
    try:
        lines = memo_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    current_section = ""
    idx = 0
    for raw in lines:
        ln = raw.strip()
        if not ln or ln.startswith(">") or ln.startswith("```") or ln.startswith("---"):
            continue
        if ln.startswith("#"):
            current_section = ln.lstrip("#").strip()
            continue
        if "*(Esempio)*" in ln or "*(Formato nuove note" in ln:
            continue
        if ln.startswith("| :---") or ln.startswith("| Soggetto") or ln.startswith("| Fornitore") or ln.startswith("| Professionista"):
            continue
        # Righe bullet o righe tabella utili
        if ln.startswith("- ") or (ln.startswith("|") and ln.endswith("|")):
            clean_ln = re.sub(r"\s+", " ", ln.strip("| ")).strip()
            if len(clean_ln) < 12:
                continue
            idx += 1
            docs.append({
                "doc_id": f"memo_{idx}",
                "source_type": "memo",
                "kind": "fact",
                "scope": "global",
                "domain": "",
                "entity": "",
                "confidence": "pinned",
                "date": "",
                "title": current_section[:80] or "MEMO",
                "body": clean_ln[:500],
                "meta": {"section": current_section},
            })
    return docs


def _collect_all_indexable_docs(user_root: Path) -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []

    # 1. Knowledge (solo active)
    kn = load_knowledge(user_root)
    for it in kn.get("items", []):
        if it.get("status", "active") != "active":
            continue
        aliases_txt = " | ".join(it.get("aliases") or [])
        body = str(it.get("value") or "")
        if aliases_txt:
            body = f"{body} (alias: {aliases_txt})"
        docs.append({
            "doc_id": f"kn:{it.get('id')}",
            "source_type": "knowledge",
            "kind": str(it.get("kind") or "preference"),
            "scope": str(it.get("scope") or "global"),
            "domain": str(it.get("domain") or ""),
            "entity": str(it.get("entity") or ""),
            "confidence": str(it.get("confidence") or "tentative"),
            "date": str(it.get("updated_at") or "")[:10],
            "title": str(it.get("key") or ""),
            "body": body,
            "meta": {
                "id": it.get("id"),
                "source": it.get("source"),
                "occurrences": it.get("occurrences", 1),
                "aliases": it.get("aliases") or [],
            },
        })

    # 2. Episodi (episodes_archive.jsonl + eventuali daily non ancora in archive)
    seen_cids = set()
    for ep in load_episodes_archive(user_root):
        cid = str(ep.get("conv_id") or "").strip()
        if not cid:
            continue
        seen_cids.add(cid)
        ents = ", ".join(ep.get("entities") or [])
        files_short = ", ".join(Path(f).name for f in (ep.get("files") or [])[:5])
        notes = str(ep.get("notes") or "").strip()
        body_parts = [str(ep.get("summary") or "")]
        if notes:
            body_parts.append(f"note: {notes}")
        if files_short:
            body_parts.append(f"file: {files_short}")
        docs.append({
            "doc_id": f"ep:{cid}",
            "source_type": "episode",
            "kind": str(ep.get("status") or "DONE"),
            "scope": "episode",
            "domain": str(ep.get("domain") or ""),
            "entity": ents,
            "confidence": "confirmed",
            "date": str(ep.get("date") or ""),
            "title": f"{ep.get('date') or ''} {ents}".strip(),
            "body": " | ".join(p for p in body_parts if p),
            "meta": {
                "conv_id": cid,
                "status": ep.get("status") or "DONE",
                "files": ep.get("files") or [],
            },
        })

    tl = load_timeline(user_root)
    for ep in tl.get("daily", []):
        cid = str(ep.get("conv_id") or "").strip()
        if not cid or cid in seen_cids:
            continue
        seen_cids.add(cid)
        ents = ", ".join(ep.get("entities") or [])
        docs.append({
            "doc_id": f"ep:{cid}",
            "source_type": "episode",
            "kind": str(ep.get("status") or "DONE"),
            "scope": "episode",
            "domain": str(ep.get("domain") or ""),
            "entity": ents,
            "confidence": "confirmed",
            "date": str(ep.get("date") or ""),
            "title": f"{ep.get('date') or ''} {ents}".strip(),
            "body": str(ep.get("summary") or ""),
            "meta": {"conv_id": cid, "status": ep.get("status") or "DONE", "files": ep.get("files") or []},
        })

    for w in tl.get("weekly", []):
        wk = str(w.get("iso_week") or "")
        if not wk:
            continue
        ents = ", ".join(w.get("entities") or [])
        docs.append({
            "doc_id": f"wk:{wk}",
            "source_type": "rollup",
            "kind": "weekly",
            "scope": "rollup",
            "domain": "",
            "entity": ents,
            "confidence": "confirmed",
            "date": str(w.get("to_date") or ""),
            "title": f"Settimana {wk}",
            "body": str(w.get("summary") or ""),
            "meta": {"iso_week": wk, "conv_ids": w.get("conv_ids") or []},
        })

    for m in tl.get("monthly", []):
        mo = str(m.get("month") or "")
        if not mo:
            continue
        ents = ", ".join(m.get("entities") or [])
        docs.append({
            "doc_id": f"mo:{mo}",
            "source_type": "rollup",
            "kind": "monthly",
            "scope": "rollup",
            "domain": "",
            "entity": ents,
            "confidence": "confirmed",
            "date": f"{mo}-01",
            "title": f"Mese {mo}",
            "body": str(m.get("summary") or ""),
            "meta": {"month": mo, "conv_ids": m.get("conv_ids") or []},
        })

    # 3. MEMO.md (sola lettura)
    docs.extend(_parse_memo_docs(user_root))

    # 4. ToDo aperti (`data/todo_backlog.json`)
    backlog_path = workspace_paths.get_user_data_dir(user_root=user_root) / "todo_backlog.json"
    if backlog_path.is_file():
        try:
            bl = json.loads(backlog_path.read_text(encoding="utf-8"))
            for it in (bl.get("items") or []):
                if it.get("status") == "done":
                    continue
                tid = str(it.get("id") or "")
                if not tid:
                    continue
                body = " | ".join(
                    p for p in (
                        str(it.get("title") or ""),
                        str(it.get("notes") or ""),
                        f"rif:{it['ref']}" if it.get("ref") else "",
                        f"entro:{it['due']}" if it.get("due") else "",
                    )
                    if p
                )
                docs.append({
                    "doc_id": f"todo:{tid}",
                    "source_type": "todo",
                    "kind": str(it.get("origin") or "user_explicit"),
                    "scope": "todo",
                    "domain": str(it.get("category") or ""),
                    "entity": str(it.get("entity") or ""),
                    "confidence": "confirmed",
                    "date": str(it.get("due") or it.get("created_at") or "")[:10],
                    "title": str(it.get("title") or ""),
                    "body": body,
                    "meta": {
                        "id": tid,
                        "origin": it.get("origin") or "user_explicit",
                        "conv_id": it.get("conv_id") or "",
                        "due": it.get("due") or "",
                        "ref": it.get("ref") or "",
                        "files": it.get("files") or [],
                    },
                })
        except Exception:
            pass

    # 5. Rubrica contatti (`archivi/rubrica_contatti.json` — campi compatti)
    rub_path = workspace_paths.get_rubrica_path(user_root=user_root)
    if rub_path.is_file():
        try:
            rub = json.loads(rub_path.read_text(encoding="utf-8"))
            contacts = rub.get("contatti") if isinstance(rub, dict) else (rub if isinstance(rub, list) else [])
            for c in (contacts or [])[:300]:
                if not isinstance(c, dict):
                    continue
                cid = str(c.get("id") or c.get("email") or c.get("nome") or "").strip()
                if not cid:
                    continue
                nome = str(c.get("nome_visualizzato") or c.get("ragione_sociale") or c.get("nome") or "").strip()
                ruoli = ", ".join(c.get("ruoli") or []) if isinstance(c.get("ruoli"), list) else str(c.get("ruolo") or "")
                email = str(c.get("email") or c.get("pec") or "").strip()
                note = str(c.get("note") or "")[:180]
                if not nome:
                    continue
                body = " | ".join(p for p in (ruoli, email, note) if p)
                docs.append({
                    "doc_id": f"rub:{cid}",
                    "source_type": "rubrica",
                    "kind": "contact",
                    "scope": "entity",
                    "domain": "rubrica",
                    "entity": nome,
                    "confidence": "confirmed",
                    "date": "",
                    "title": nome,
                    "body": body,
                    "meta": {"email": email, "ruoli": ruoli},
                })
        except Exception:
            pass

    # 6. Procedure Auto-Apprese (`procedure/auto/APROC-*/PROCEDURA.md` — solo titolo + trigger, MAI lo staging!)
    auto_dir = workspace_paths.get_user_auto_procedures_dir(user_root=user_root)
    if auto_dir.is_dir():
        for entry in sorted(auto_dir.iterdir()):
            if not entry.is_dir() or not entry.name.upper().startswith("APROC-"):
                continue
            proc_md = entry / "PROCEDURA.md"
            if not proc_md.is_file():
                continue
            try:
                raw_txt = proc_md.read_text(encoding="utf-8", errors="replace")
                meta_p = entry / "origin_meta.json"
                meta_j = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.is_file() else {}
                proc_id = str(meta_j.get("proc_id") or entry.name.split("-", 1)[0]).strip()
                title = str(meta_j.get("title") or entry.name).strip()
                triggers = str(meta_j.get("triggers") or "").strip()
                snippet = re.sub(r"\s+", " ", raw_txt[:450]).strip()
                rel_path = f"procedure/auto/{entry.name}/PROCEDURA.md"
                docs.append({
                    "doc_id": f"aproc:{proc_id}",
                    "source_type": "auto_proc",
                    "kind": "auto_procedure",
                    "scope": "global",
                    "domain": "procedure",
                    "entity": "",
                    "confidence": "pinned",
                    "date": str(meta_j.get("created_at") or "")[:10],
                    "title": f"{proc_id} {title}",
                    "body": f"Trigger: {triggers} | {snippet}" if triggers else snippet,
                    "meta": {"proc_id": proc_id, "title": title, "rel_path": rel_path},
                })
            except Exception:
                continue

    return docs


def _source_files_max_mtime(user_root: Path) -> float:
    paths = [
        workspace_paths.get_memory_timeline_path(user_root=user_root),
        workspace_paths.get_memory_knowledge_path(user_root=user_root),
        workspace_paths.get_memory_episodes_archive_path(user_root=user_root),
        workspace_paths.get_memo_md(user_root=user_root),
        workspace_paths.get_user_data_dir(user_root=user_root) / "todo_backlog.json",
        workspace_paths.get_rubrica_path(user_root=user_root),
    ]
    max_mt = 0.0
    for p in paths:
        try:
            if p.is_file():
                mt = p.stat().st_mtime
                if mt > max_mt:
                    max_mt = mt
        except OSError:
            pass
    return max_mt


def rebuild_index(
    user_root: Optional[Path | str] = None,
    use_vectors: bool = True,
    model_name: str = DEFAULT_EMBED_MODEL,
) -> Dict[str, Any]:
    """Ricostruisce l'indice SQLite FTS5 e aggiorna incrementalmente i vettori ONNX solo per doc cambiati."""
    u_root = _resolve_user_root(user_root)
    db_path = workspace_paths.get_memory_index_db(user_root=u_root)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    docs = _collect_all_indexable_docs(u_root)
    vec_ok, vec_info = is_vector_engine_available() if use_vectors else (False, "disabled_by_flag")

    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        _init_index_schema(conn)

        # Legge hash esistenti per caching incrementale dei vettori
        existing_hashes: Dict[str, str] = {}
        for row in conn.execute("SELECT doc_id, content_hash FROM memory_docs"):
            existing_hashes[str(row[0])] = str(row[1])

        existing_vec_models: Dict[str, str] = {}
        for row in conn.execute("SELECT doc_id, model FROM memory_vectors"):
            existing_vec_models[str(row[0])] = str(row[1])

        new_ids = set()
        docs_to_embed: List[Tuple[str, str]] = []

        conn.execute("DELETE FROM memory_docs")
        conn.execute("DELETE FROM memory_fts")

        for d in docs:
            doc_id = str(d["doc_id"])
            new_ids.add(doc_id)
            embed_text = " | ".join(
                p for p in (d["title"], d["entity"], d["domain"], d["body"]) if p
            )
            c_hash = hashlib.sha256(embed_text.encode("utf-8")).hexdigest()[:16]
            conn.execute(
                """
                INSERT INTO memory_docs
                    (doc_id, source_type, kind, scope, domain, entity, confidence, date, title, body, meta_json, content_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc_id,
                    d["source_type"],
                    d["kind"],
                    d["scope"],
                    d["domain"],
                    d["entity"],
                    d["confidence"],
                    d["date"],
                    d["title"],
                    d["body"],
                    json.dumps(d.get("meta") or {}, ensure_ascii=False),
                    c_hash,
                ),
            )
            conn.execute(
                "INSERT INTO memory_fts (doc_id, title, body, entity, domain) VALUES (?, ?, ?, ?, ?)",
                (doc_id, d["title"], d["body"], d["entity"], d["domain"]),
            )
            if vec_ok:
                if existing_hashes.get(doc_id) != c_hash or existing_vec_models.get(doc_id) != model_name:
                    docs_to_embed.append((doc_id, embed_text))

        # Rimuove vettori orfani (doc eliminati)
        for old_id in set(existing_vec_models.keys()) - new_ids:
            conn.execute("DELETE FROM memory_vectors WHERE doc_id = ?", (old_id,))

        embedded_now = 0
        if vec_ok and docs_to_embed:
            try:
                arr, dim = _embed_texts([t for _, t in docs_to_embed], prefix="passage: ", model_name=model_name)
                if arr is not None and dim > 0:
                    for idx, (doc_id, _) in enumerate(docs_to_embed):
                        blob = arr[idx].tobytes()
                        conn.execute(
                            """
                            INSERT INTO memory_vectors (doc_id, model, dim, vec)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(doc_id) DO UPDATE SET
                                model = excluded.model,
                                dim = excluded.dim,
                                vec = excluded.vec
                            """,
                            (doc_id, model_name, dim, blob),
                        )
                    embedded_now = len(docs_to_embed)
            except Exception as exc:
                vec_ok = False
                vec_info = f"embed_error:{type(exc).__name__}"

        vec_total = int(conn.execute("SELECT COUNT(*) FROM memory_vectors").fetchone()[0])
        now_ts_str = str(time.time())
        for k, v in (
            ("rebuilt_at", now_iso()),
            ("rebuilt_epoch", now_ts_str),
            ("doc_count", str(len(docs))),
            ("vector_count", str(vec_total)),
            ("vector_model", model_name if vec_ok else ""),
        ):
            conn.execute(
                "INSERT INTO index_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "db_path": str(db_path),
        "doc_count": len(docs),
        "vectors_enabled": vec_ok,
        "vector_info": vec_info,
        "embedded_now": embedded_now,
        "vector_total": vec_total,
    }


def ensure_index_fresh(user_root: Path, use_vectors: bool = True) -> None:
    db_path = workspace_paths.get_memory_index_db(user_root=user_root)
    if not db_path.is_file():
        rebuild_index(user_root, use_vectors=use_vectors)
        return
    src_mt = _source_files_max_mtime(user_root)
    try:
        db_mt = db_path.stat().st_mtime
    except OSError:
        db_mt = 0.0
    if src_mt > db_mt + 0.2:
        rebuild_index(user_root, use_vectors=use_vectors)


# ---------------------------------------------------------------------------
# Ricerca Ibrida (Alias + FTS5 BM25 + Vettori ONNX + RRF)
# ---------------------------------------------------------------------------

def hybrid_search(
    user_root: Optional[Path | str],
    prompt: str,
    domain: str = "",
    entity: str = "",
    limit: int = 8,
    use_vectors: bool = True,
    model_name: str = DEFAULT_EMBED_MODEL,
) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    ensure_index_fresh(u_root, use_vectors=use_vectors)
    db_path = workspace_paths.get_memory_index_db(user_root=u_root)

    prompt_clean = str(prompt or "").strip()
    prompt_low = prompt_clean.lower()
    tokens = _tokenize_query(prompt_clean)

    # 1. Alias exact/substring match diretto su knowledge.json
    alias_hits: List[Dict[str, Any]] = []
    alias_doc_ids = set()
    kn = load_knowledge(u_root)
    for it in kn.get("items", []):
        if it.get("status", "active") != "active" or it.get("kind") != "alias":
            continue
        triggers = [str(it.get("key") or "")] + [str(a) for a in (it.get("aliases") or [])]
        for trg in triggers:
            t_low = trg.strip().lower()
            if len(t_low) >= 3 and t_low in prompt_low:
                alias_hits.append(it)
                alias_doc_ids.add(f"kn:{it.get('id')}")
                break

    fts_ranks: Dict[str, int] = {}
    vec_ranks: Dict[str, int] = {}
    vec_scores: Dict[str, float] = {}
    docs_map: Dict[str, Dict[str, Any]] = {}
    vec_used = False

    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        # 2. FTS5 BM25
        if tokens or entity or domain:
            q_terms = list(tokens)
            if entity:
                q_terms.extend(_tokenize_query(entity))
            if domain:
                q_terms.extend(_tokenize_query(domain))
            # Sanitizza e costruisce query FTS5 OR sicura
            safe_terms = [re.sub(r"[^a-zA-Z0-9À-ÿ_]", "", t) for t in q_terms]
            safe_terms = [t for t in safe_terms if len(t) >= 2]
            if safe_terms:
                fts_q = " OR ".join(f'"{t}"*' for t in safe_terms[:12])
                try:
                    rows = conn.execute(
                        """
                        SELECT d.*, bm25(memory_fts) AS bm25_score
                        FROM memory_fts
                        JOIN memory_docs d ON d.doc_id = memory_fts.doc_id
                        WHERE memory_fts MATCH ?
                        ORDER BY bm25_score ASC
                        LIMIT 25
                        """,
                        (fts_q,),
                    ).fetchall()
                    for rank_idx, r in enumerate(rows, start=1):
                        did = str(r["doc_id"])
                        fts_ranks[did] = rank_idx
                        docs_map[did] = dict(r)
                except sqlite3.OperationalError:
                    pass

        # 3. Vector Cosine Similarity (numpy su BLOB float32)
        vec_ok, _ = is_vector_engine_available() if use_vectors else (False, "disabled")
        if vec_ok and prompt_clean:
            vec_rows = conn.execute(
                "SELECT doc_id, dim, vec FROM memory_vectors WHERE model = ?",
                (model_name,),
            ).fetchall()
            if vec_rows:
                try:
                    import numpy as np  # type: ignore

                    q_arr, q_dim = _embed_texts([prompt_clean], prefix="query: ", model_name=model_name)
                    if q_arr is not None and q_dim > 0:
                        q_vec = q_arr[0]
                        valid_ids: List[str] = []
                        mat_rows = []
                        for vr in vec_rows:
                            if int(vr["dim"]) != q_dim:
                                continue
                            v = np.frombuffer(vr["vec"], dtype=np.float32)
                            if v.shape[0] == q_dim:
                                valid_ids.append(str(vr["doc_id"]))
                                mat_rows.append(v)
                        if mat_rows:
                            mat = np.vstack(mat_rows)
                            sims = mat @ q_vec
                            order = np.argsort(-sims)[:25]
                            vec_used = True
                            for rank_idx, idx_i in enumerate(order, start=1):
                                sc = float(sims[int(idx_i)])
                                did = valid_ids[int(idx_i)]
                                vec_scores[did] = sc
                                # Applica soglia minima anti-rumore se non c'è hit FTS
                                if sc >= MIN_VECTOR_COSINE or did in fts_ranks:
                                    vec_ranks[did] = rank_idx
                except Exception:
                    vec_used = False

        # Carica metadati per i doc trovati solo via vettori o alias
        missing_ids = (set(vec_ranks.keys()) | alias_doc_ids) - set(docs_map.keys())
        if missing_ids:
            placeholders = ",".join("?" for _ in missing_ids)
            for r in conn.execute(f"SELECT * FROM memory_docs WHERE doc_id IN ({placeholders})", tuple(missing_ids)):
                docs_map[str(r["doc_id"])] = dict(r)
    finally:
        conn.close()

    # 4. Reciprocal Rank Fusion (RRF) + Boost contestuale
    scored: List[Tuple[float, Dict[str, Any]]] = []
    dom_low = domain.strip().lower()
    ent_low = entity.strip().lower()

    for did, doc in docs_map.items():
        r_fts = fts_ranks.get(did)
        r_vec = vec_ranks.get(did)
        is_alias = did in alias_doc_ids
        if r_fts is None and r_vec is None and not is_alias:
            continue

        score = 0.0
        if r_fts is not None:
            score += 1.0 / (60.0 + r_fts)
        if r_vec is not None:
            score += 1.15 / (60.0 + r_vec)
        if is_alias:
            score += 0.06

        conf = str(doc.get("confidence") or "")
        if conf == "pinned":
            score += 0.012
        elif conf == "confirmed":
            score += 0.006

        if dom_low and str(doc.get("domain") or "").lower() == dom_low:
            score += 0.015
        if ent_low and ent_low in str(doc.get("entity") or "").lower():
            score += 0.025

        doc_out = dict(doc)
        try:
            doc_out["meta"] = json.loads(doc_out.pop("meta_json", "{}"))
        except Exception:
            doc_out["meta"] = {}
        doc_out["rrf_score"] = round(score, 5)
        doc_out["fts_rank"] = r_fts
        doc_out["vec_rank"] = r_vec
        doc_out["vec_cosine"] = round(vec_scores[did], 4) if did in vec_scores else None
        scored.append((score, doc_out))

    scored.sort(key=lambda x: x[0], reverse=True)
    results = [d for _, d in scored[:limit]]

    return {
        "ok": True,
        "query": prompt_clean,
        "vectors_used": vec_used,
        "alias_hits": alias_hits,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Formattazione Machine-Dense (`recall` & `briefing`)
# ---------------------------------------------------------------------------

def format_timeline_compact(timeline: Dict[str, Any], max_daily: int = 12, max_weekly: int = 4, max_monthly: int = 3) -> List[str]:
    lines: List[str] = []
    for ep in (timeline.get("daily") or [])[:max_daily]:
        cid = str(ep.get("conv_id") or "")[:8]
        st = str(ep.get("status") or "DONE")
        dt = str(ep.get("date") or "")
        ents = ",".join(ep.get("entities") or [])
        sm = str(ep.get("summary") or "").strip()
        prefix = f"{dt} | c:{cid} | {st}"
        if ents:
            prefix += f" | {ents}"
        lines.append(f"D: {prefix} | {sm}")
    for w in (timeline.get("weekly") or [])[:max_weekly]:
        lines.append(f"W: {w.get('iso_week')} | {w.get('summary')}")
    for m in (timeline.get("monthly") or [])[:max_monthly]:
        lines.append(f"M: {m.get('month')} | {m.get('summary')}")
    return lines


def build_recall_packet(
    user_root: Optional[Path | str],
    prompt: str,
    domain: str = "",
    entity: str = "",
    limit: int = 6,
    exclude_conv_id: str = "",
    brain_dir: Optional[Path | str] = None,
    use_vectors: bool = True,
) -> Dict[str, Any]:
    """Entry-point del Memory-First Reflex: restituisce blocco compatto o `EMPTY`."""
    u_root = _resolve_user_root(user_root)
    search_res = hybrid_search(
        user_root=u_root,
        prompt=prompt,
        domain=domain,
        entity=entity,
        limit=limit,
        use_vectors=use_vectors,
    )
    temporal = _is_temporal_or_continuity_query(prompt)

    alias_lines: List[str] = []
    auto_proc_lines: List[str] = []
    pref_lines: List[str] = []
    todo_lines: List[str] = []
    hist_lines: List[str] = []
    today_lines: List[str] = []

    seen_alias_ids = set()
    for a in search_res["alias_hits"]:
        aid = str(a.get("id") or "")
        seen_alias_ids.add(f"kn:{aid}")
        alias_lines.append(f'"{a.get("key")}" -> {a.get("value")}')

    for r in search_res["results"]:
        st = r.get("source_type")
        did = str(r.get("doc_id") or "")
        if did in seen_alias_ids:
            continue
        if st == "knowledge":
            if r.get("kind") == "alias":
                alias_lines.append(f'"{r.get("title")}" -> {r.get("body")}')
            else:
                tag = r.get("entity") or r.get("domain") or r.get("scope") or "global"
                pref_lines.append(f"[{r.get('kind')}:{tag}|{r.get('confidence')}] {r.get('title')}: {r.get('body')}")
        elif st == "memo":
            pref_lines.append(f"[memo:{r.get('title')}] {r.get('body')}")
        elif st == "rubrica":
            pref_lines.append(f"[rubrica] {r.get('title')}: {r.get('body')}")
        elif st == "todo":
            m = r.get("meta") or {}
            orig = "auto" if m.get("origin") == "auto_chat_loop" else m.get("origin", "todo")
            cid_s = f" c:{str(m.get('conv_id') or '')[:8]}" if m.get("conv_id") else ""
            todo_lines.append(f"[{orig}|id:{m.get('id')}{cid_s}] {r.get('body')}")
        elif st == "auto_proc":
            m = r.get("meta") or {}
            auto_proc_lines.append(f"{m.get('proc_id') or r.get('title')} ({m.get('title') or ''}) -> {m.get('rel_path') or ''}")
        elif st in ("episode", "rollup"):
            m = r.get("meta") or {}
            cid_s = f"c:{str(m.get('conv_id') or '')[:8]} | " if m.get("conv_id") else ""
            hist_lines.append(f"{r.get('date') or r.get('title')} | {cid_s}{r.get('kind')} | {r.get('body')}")

    if temporal:
        tl = load_timeline(u_root)
        for ln in format_timeline_compact(tl, max_daily=7, max_weekly=4, max_monthly=2):
            if ln not in hist_lines:
                hist_lines.append(ln)
        for td in scan_today_activity(brain_dir=brain_dir, exclude_conv_id=exclude_conv_id, max_items=5, user_root=u_root):
            f_s = f" [{','.join(td['files'])}]" if td["files"] else ""
            today_lines.append(f"{td['updated_at']} | c:{td['conv_id'][:8]} | {td['prompt']}{f_s}")
        # Aggiunge eventuali ToDo aperti se non già inclusi
        backlog_path = workspace_paths.get_user_data_dir(user_root=u_root) / "todo_backlog.json"
        if backlog_path.is_file():
            try:
                bl = json.loads(backlog_path.read_text(encoding="utf-8"))
                for it in (bl.get("items") or []):
                    if it.get("status") == "done":
                        continue
                    tid = str(it.get("id") or "")
                    if any(tid in ln for ln in todo_lines):
                        continue
                    orig = "auto" if it.get("origin") == "auto_chat_loop" else it.get("origin", "todo")
                    due_s = f" entro:{it['due']}" if it.get("due") else ""
                    todo_lines.append(f"[{orig}|id:{tid}] {it.get('title')}{due_s}")
                    if len(todo_lines) >= 6:
                        break
            except Exception:
                pass

    blocks: List[str] = []
    if auto_proc_lines:
        blocks.append("[AUTO_PROC]\n" + "\n".join(f"- {x}" for x in auto_proc_lines[:4]))
    if alias_lines:
        blocks.append("[ALIAS]\n" + "\n".join(f"- {x}" for x in alias_lines[:5]))
    if pref_lines:
        blocks.append("[PREFS/MEMO]\n" + "\n".join(f"- {x}" for x in pref_lines[:6]))
    if todo_lines:
        blocks.append("[OPEN_TODO]\n" + "\n".join(f"- {x}" for x in todo_lines[:6]))
    if hist_lines:
        blocks.append("[HISTORY]\n" + "\n".join(f"- {x}" for x in hist_lines[:8]))
    if today_lines:
        blocks.append("[TODAY]\n" + "\n".join(f"- {x}" for x in today_lines[:5]))

    if not blocks:
        text = "EMPTY"
    else:
        text = "\n".join(blocks)
        if len(text) > MAX_RECALL_CHARS:
            text = text[: MAX_RECALL_CHARS - 16].rstrip() + "\n...[truncated]"

    return {
        "ok": True,
        "empty": text == "EMPTY",
        "temporal_triggered": temporal,
        "vectors_used": search_res["vectors_used"],
        "hits_count": len(search_res["results"]) + len(search_res["alias_hits"]),
        "text": text,
    }


def build_briefing(
    user_root: Optional[Path | str] = None,
    exclude_conv_id: str = "",
    brain_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    tl = load_timeline(u_root)
    kn = load_knowledge(u_root)
    today_items = scan_today_activity(brain_dir=brain_dir, exclude_conv_id=exclude_conv_id, max_items=6, user_root=u_root)

    global_prefs = [
        it for it in kn.get("items", [])
        if it.get("status", "active") == "active"
        and it.get("scope") == "global"
        and it.get("confidence") in ("pinned", "confirmed")
    ][:10]

    open_todos: List[Dict[str, Any]] = []
    backlog_path = workspace_paths.get_user_data_dir(user_root=u_root) / "todo_backlog.json"
    if backlog_path.is_file():
        try:
            bl = json.loads(backlog_path.read_text(encoding="utf-8"))
            open_todos = [it for it in (bl.get("items") or []) if it.get("status") != "done"][:10]
        except Exception:
            pass

    blocks: List[str] = []
    if global_prefs:
        blocks.append("[CORE_PREFS]\n" + "\n".join(f"- [{p.get('kind')}] {p.get('key')}: {p.get('value')}" for p in global_prefs))
    if open_todos:
        blocks.append(
            "[OPEN_TODO]\n"
            + "\n".join(
                f"- [{t.get('origin', 'todo')}|id:{t.get('id')}] {t.get('title')}"
                + (f" (entro {t['due']})" if t.get("due") else "")
                for t in open_todos
            )
        )
    if today_items:
        blocks.append(
            "[TODAY]\n"
            + "\n".join(f"- {x['updated_at']} | c:{x['conv_id'][:8]} | {x['prompt']}" for x in today_items)
        )
    tl_lines = format_timeline_compact(tl)
    if tl_lines:
        blocks.append("[TIMELINE]\n" + "\n".join(f"- {x}" for x in tl_lines))

    text = "\n".join(blocks) if blocks else "EMPTY"
    if len(text) > MAX_RECALL_CHARS:
        text = text[: MAX_RECALL_CHARS - 16].rstrip() + "\n...[truncated]"

    return {
        "ok": True,
        "empty": text == "EMPTY",
        "today_count": len(today_items),
        "open_todo_count": len(open_todos),
        "daily_count": len(tl.get("daily") or []),
        "weekly_count": len(tl.get("weekly") or []),
        "monthly_count": len(tl.get("monthly") or []),
        "text": text,
    }


# ---------------------------------------------------------------------------
# Pipeline Distillazione (`prepare_digest` + `apply_digest`)
# ---------------------------------------------------------------------------

def prepare_digest(
    user_root: Optional[Path | str] = None,
    brain_dir: Optional[Path | str] = None,
    min_idle_minutes: int = 20,
    max_sessions: int = 10,
    exclude_conv_id: str = "",
    reference_date: Optional[datetime.date] = None,
    now_ts: Optional[float] = None,
    persist_skipped: bool = True,
    lookback_days: int = 7,
    allowed_project_ids: Optional[Sequence[str]] = None,
    strict_project_isolation: Optional[bool] = None,
    use_conversation_service: Optional[bool] = None,
    enabled_since: Optional[str] = None,
    only_conv_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Prepara il payload compatto per il distillatore AI (a 0 token)."""
    u_root = _resolve_user_root(user_root)
    extracted = extract_pending_skeletons(
        user_root=u_root,
        brain_dir=brain_dir,
        min_idle_minutes=min_idle_minutes,
        max_sessions=max_sessions,
        exclude_conv_id=exclude_conv_id,
        now_ts=now_ts,
        lookback_days=lookback_days,
        allowed_project_ids=allowed_project_ids,
        strict_project_isolation=strict_project_isolation,
        use_conversation_service=use_conversation_service,
        enabled_since=enabled_since,
        only_conv_ids=only_conv_ids,
    )
    timeline = load_timeline(u_root)

    # Salva subito gli ID scartati (rumore/manutentore) per non riesaminarli
    if persist_skipped and extracted["skipped_convs"]:
        timeline.setdefault("meta", {}).setdefault("processed_convs", {}).update(extracted["skipped_convs"])
        save_timeline(timeline, u_root)

    skipped_reasons: Dict[str, int] = {}
    for _cid, _meta in (extracted.get("skipped_convs") or {}).items():
        r = str((_meta or {}).get("reason") or "unknown")
        skipped_reasons[r] = skipped_reasons.get(r, 0) + 1

    is_targeted = bool([str(c).strip() for c in (only_conv_ids or []) if str(c).strip()])
    if is_targeted:
        rollup = {"needs_rollup": False, "weeks_to_rollup": [], "months_to_rollup": []}
    else:
        rollup = get_rollup_candidates(timeline, reference_date=reference_date)
    kn = load_knowledge(u_root)
    compact_kn = [
        {
            "id": it.get("id"),
            "kind": it.get("kind"),
            "source": it.get("source"),
            "scope": it.get("scope"),
            "domain": it.get("domain"),
            "entity": it.get("entity"),
            "key": it.get("key"),
            "value": it.get("value"),
            "confidence": it.get("confidence"),
        }
        for it in kn.get("items", [])
        if it.get("status", "active") == "active"
    ][:80]

    open_todos: List[Dict[str, Any]] = []
    backlog_path = workspace_paths.get_user_data_dir(user_root=u_root) / "todo_backlog.json"
    if backlog_path.is_file():
        try:
            bl = json.loads(backlog_path.read_text(encoding="utf-8"))
            open_todos = [
                {
                    "id": it.get("id"),
                    "title": it.get("title"),
                    "origin": it.get("origin"),
                    "entity": it.get("entity") or "",
                    "conv_id": it.get("conv_id") or "",
                }
                for it in (bl.get("items") or [])
                if it.get("status") != "done"
            ][:40]
        except Exception:
            pass

    tracking_clusters: List[Dict[str, Any]] = []
    try:
        import auto_procedure_manager  # type: ignore

        tracking_clusters = auto_procedure_manager.list_clusters_compact(u_root)
    except Exception:
        tracking_clusters = []

    return {
        "ok": True,
        "generated_at": now_iso(),
        "user_root": str(u_root),
        "allowed_project_ids": extracted.get("allowed_project_ids") or [],
        "pending_count": len(extracted["pending_sessions"]),
        "skipped_count": len(extracted["skipped_convs"]),
        "skipped_reasons": skipped_reasons,
        "needs_rollup": rollup["needs_rollup"],
        "pending_sessions": extracted["pending_sessions"],
        "rollup_candidates": {
            "weeks_to_rollup": rollup["weeks_to_rollup"],
            "months_to_rollup": rollup["months_to_rollup"],
        },
        "existing_knowledge": compact_kn,
        "open_todos": open_todos,
        "tracking_procedure_clusters": tracking_clusters,
    }


def _bridge_repetitive_signals_to_sys004(user_root: Path, signals: Sequence[Dict[str, Any]]) -> int:
    if not signals:
        return 0
    pend_path = workspace_paths.get_segnalazioni_pendenti_json(user_root=user_root)
    pend_path.parent.mkdir(parents=True, exist_ok=True)
    data: Dict[str, Any] = {"schema_version": "1.0", "segnalazioni": []}
    if pend_path.is_file():
        try:
            loaded = json.loads(pend_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("segnalazioni"), list):
                data = loaded
            elif isinstance(loaded, list):
                data = {"schema_version": "1.0", "segnalazioni": loaded}
        except Exception:
            pass

    existing_titles = {
        _norm_cmp(str(s.get("titolo") or s.get("title") or ""))
        for s in data["segnalazioni"]
        if isinstance(s, dict)
    }
    added = 0
    for sig in signals:
        if not isinstance(sig, dict):
            continue
        titolo = sanitize_text_for_memory(str(sig.get("title") or sig.get("titolo") or ""), redact_financial_ids=True)
        if not titolo or _norm_cmp(titolo) in existing_titles:
            continue
        existing_titles.add(_norm_cmp(titolo))
        data["segnalazioni"].append({
            "id": f"SIG-MEM-{datetime.datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}",
            "data": today_str(),
            "titolo": titolo,
            "descrizione": sanitize_text_for_memory(str(sig.get("detail") or sig.get("descrizione") or ""), redact_financial_ids=True),
            "origine": "memory_digest",
            "status": "pending",
            "occorrenze": int(sig.get("occurrences") or 2),
        })
        added += 1

    if added:
        atomic_write_json(pend_path, data)
    return added


def apply_digest(
    payload: Dict[str, Any],
    user_root: Optional[Path | str] = None,
    use_vectors: bool = True,
    reference_date: Optional[datetime.date] = None,
    bridge_sys004: bool = True,
    brain_dir: Optional[Path | str] = None,
    auto_proc_threshold: int = 2,
    expected_conv_ids: Optional[Sequence[str]] = None,
    prefs_only_conv_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Applica il JSON prodotto dal distillatore AI con validazione rigorosa (rifiuta input file / no-op)."""
    if not isinstance(payload, dict):
        return {"ok": False, "error": "invalid_payload_not_dict"}

    # 0. Validazione hard PRIMA di qualsiasi scrittura su disco
    input_keys_found = sorted(k for k in INPUT_ONLY_DIGEST_KEYS if k in payload)
    if input_keys_found:
        return {
            "ok": False,
            "error": "invalid_payload_input_file_passed",
            "detail": f"Il file contiene chiavi di input ({', '.join(input_keys_found)}): passare memory_digest_output.json, MAI memory_digest_input.json.",
        }

    if not any(k in payload for k in EXPECTED_OUTPUT_DIGEST_KEYS):
        return {
            "ok": False,
            "error": "invalid_payload_missing_output_keys",
            "detail": "Payload privo di tutte le chiavi di output attese (episodes, processed_convs, knowledge_ops, todo_ops, rollup_ops, procedure_candidates).",
        }

    raw_eps = [e for e in (payload.get("episodes") or []) if isinstance(e, dict) and str(e.get("conv_id") or "").strip() and str(e.get("summary") or "").strip()]
    raw_proc = [c for c in (payload.get("processed_convs") or []) if isinstance(c, dict) and str(c.get("conv_id") or "").strip()]
    raw_kn = [k for k in (payload.get("knowledge_ops") or []) if isinstance(k, dict) and str(k.get("value") or "").strip()]
    raw_todo = [t for t in (payload.get("todo_ops") or []) if isinstance(t, dict)]
    raw_pc = [p for p in (payload.get("procedure_candidates") or []) if isinstance(p, dict) and str(p.get("conv_id") or "").strip()]
    raw_rollup = payload.get("rollup_ops") if isinstance(payload.get("rollup_ops"), dict) else {}
    has_rollup_ops = bool((raw_rollup.get("weekly_summaries") or []) or (raw_rollup.get("monthly_summaries") or []))

    if not (raw_eps or raw_proc or raw_kn or raw_todo or raw_pc or has_rollup_ops):
        return {
            "ok": False,
            "error": "empty_digest_noop",
            "detail": "Nessuna operazione valida nel payload: last_digest_at NON aggiornato.",
        }

    prefs_only_set = {str(x).strip() for x in (prefs_only_conv_ids or []) if str(x).strip()}
    exp_set = {str(x).strip() for x in (expected_conv_ids or []) if str(x).strip()}
    all_expected_prefs_only = bool(exp_set and exp_set.issubset(prefs_only_set))
    episodes_blocked_prefs_only = 0
    knowledge_blocked_prefs_only = 0

    if exp_set:
        handled_set = {str(e.get("conv_id") or "").strip() for e in raw_eps} | {str(c.get("conv_id") or "").strip() for c in raw_proc}
        if not exp_set.intersection(handled_set):
            return {
                "ok": False,
                "error": "expected_convs_not_handled",
                "detail": f"Nessuno dei {len(exp_set)} conv_id attesi è presente in episodes o processed_convs.",
            }

    u_root = _resolve_user_root(user_root)
    timeline = load_timeline(u_root)
    processed: Dict[str, Any] = timeline.setdefault("meta", {}).setdefault("processed_convs", {})

    # 1. Episodi giornalieri
    new_episodes: List[Dict[str, Any]] = []
    daily_by_cid: Dict[str, Dict[str, Any]] = {
        str(ep.get("conv_id")): ep
        for ep in (timeline.get("daily") or [])
        if isinstance(ep, dict) and ep.get("conv_id")
    }

    bdir_stat = get_default_brain_dir(brain_dir)

    def _stat_conv_cursor(cid_val: str, raw_obj: Dict[str, Any]) -> Tuple[float, int]:
        mt_val = float(raw_obj.get("mtime") or 0.0)
        sz_val = int(raw_obj.get("size") or 0)
        if sz_val <= 0 or mt_val <= 0.0:
            lf = bdir_stat / cid_val / ".system_generated" / "logs" / "transcript.jsonl"
            if lf.is_file():
                try:
                    st_f = lf.stat()
                    mt_val = float(st_f.st_mtime)
                    sz_val = int(st_f.st_size)
                except OSError:
                    pass
        if mt_val <= 0.0:
            mt_val = time.time()
        return mt_val, sz_val

    for raw_ep in (payload.get("episodes") or []):
        if not isinstance(raw_ep, dict):
            continue
        cid = str(raw_ep.get("conv_id") or "").strip()
        summary = sanitize_text_for_memory(str(raw_ep.get("summary") or ""), redact_financial_ids=True)
        if not cid or not summary:
            continue
        if cid in prefs_only_set:
            episodes_blocked_prefs_only += 1
            real_mt, real_sz = _stat_conv_cursor(cid, raw_ep)
            processed[cid] = {
                "mtime": real_mt,
                "size": real_sz,
                "distilled_at": now_iso(),
                "skipped": False,
                "mode": "preferences_only",
                "reason": "preferences_only",
            }
            continue
        st_raw = str(raw_ep.get("status") or "DONE").strip().upper()
        if st_raw not in VALID_EPISODE_STATUSES:
            st_raw = "DONE"
        ep_date = str(raw_ep.get("date") or today_str(reference_date))[:10]
        clean_files = _dedupe_list(
            [str(f).strip() for f in (raw_ep.get("files") or []) if is_user_facing_file(str(f))],
            limit=10,
        )
        ep = {
            "conv_id": cid,
            "date": ep_date,
            "ts": str(raw_ep.get("ts") or now_iso()),
            "title": "",
            "status": st_raw,
            "domain": sanitize_text_for_memory(str(raw_ep.get("domain") or ""), redact_financial_ids=False).lower(),
            "entities": _dedupe_list([sanitize_text_for_memory(str(e), redact_financial_ids=False) for e in (raw_ep.get("entities") or [])], limit=10),
            "files": clean_files,
            "summary": summary[:320],
            "notes": sanitize_text_for_memory(str(raw_ep.get("notes") or ""), redact_financial_ids=True)[:240],
        }
        raw_title = sanitize_text_for_memory(str(raw_ep.get("title") or raw_ep.get("topic") or ""), redact_financial_ids=True).strip()
        ep["title"] = raw_title[:78] if raw_title else derive_episode_title(ep)
        daily_by_cid[cid] = ep
        new_episodes.append(ep)
        real_mt, real_sz = _stat_conv_cursor(cid, raw_ep)
        processed[cid] = {
            "mtime": real_mt,
            "size": real_sz,
            "distilled_at": now_iso(),
            "skipped": False,
            "reason": "",
        }

    # Eventuali conv_id processati senza episodio (es. giudicati irrilevanti o preferences_only dal distillatore)
    for meta_c in (payload.get("processed_convs") or []):
        if isinstance(meta_c, dict) and meta_c.get("conv_id"):
            cid = str(meta_c["conv_id"]).strip()
            if cid not in processed:
                real_mt, real_sz = _stat_conv_cursor(cid, meta_c)
                entry_meta: Dict[str, Any] = {
                    "mtime": real_mt,
                    "size": real_sz,
                    "distilled_at": now_iso(),
                    "skipped": bool(meta_c.get("skipped", False)),
                    "reason": str(meta_c.get("reason") or ""),
                }
                if cid in prefs_only_set:
                    entry_meta["mode"] = "preferences_only"
                    if not entry_meta["reason"]:
                        entry_meta["reason"] = "preferences_only"
                processed[cid] = entry_meta

    timeline["daily"] = list(daily_by_cid.values())
    if new_episodes:
        append_episodes_archive(new_episodes, u_root)

    # 2. Compattazione piramidale
    rollup_res = compact_timeline_pyramid(
        timeline,
        rollup_ops=payload.get("rollup_ops") if isinstance(payload.get("rollup_ops"), dict) else None,
        reference_date=reference_date,
    )
    timeline.setdefault("meta", {})["last_digest_at"] = now_iso()
    save_timeline(timeline, u_root)

    # 3. Knowledge Ops (`add` / `confirm` / `supersede` -> gestiti da remember_item)
    kn_applied = 0
    kn_skipped_pinned = 0
    for op in (payload.get("knowledge_ops") or []):
        if not isinstance(op, dict):
            continue
        val = str(op.get("value") or "").strip()
        if not val:
            continue
        op_cid = str(op.get("conv_id") or "").strip()
        op_kind = str(op.get("kind") or "preference").strip().lower()
        if (op_cid in prefs_only_set or (not op_cid and all_expected_prefs_only)) and op_kind != "preference":
            knowledge_blocked_prefs_only += 1
            continue
        try:
            res_k = remember_item(
                user_root=u_root,
                value=val,
                kind=op_kind,
                source="inferred",  # Il distillatore automatico non crea mai record 'explicit/pinned'
                scope=str(op.get("scope") or "domain"),
                domain=str(op.get("domain") or ""),
                entity=str(op.get("entity") or ""),
                key=str(op.get("key") or ""),
                aliases=op.get("aliases") if isinstance(op.get("aliases"), list) else None,
                conv_id=op_cid,
                confidence=str(op.get("confidence") or "tentative"),
                sync_memo=False,
            )
            if res_k.get("skipped_pinned"):
                kn_skipped_pinned += 1
            else:
                kn_applied += 1
        except Exception:
            continue

    # 4. ToDo Ops (accorpate in `todo_manager.py`, `origin="auto_chat_loop"`)
    todo_opened = 0
    todo_closed = 0
    todo_ops = payload.get("todo_ops") or []
    if todo_ops:
        try:
            import todo_manager  # type: ignore

            provider = todo_manager.get_provider(user_root=u_root)
            existing_open = provider.list_items(status_filter="open")
            existing_titles = {_norm_cmp(str(it.get("title") or "")) for it in existing_open}
            for top in todo_ops:
                if not isinstance(top, dict):
                    continue
                top_cid = str(top.get("conv_id") or "").strip()
                if top_cid in prefs_only_set or (not top_cid and all_expected_prefs_only):
                    continue
                act = str(top.get("action") or "open_loop").strip().lower()
                if act == "close_loop":
                    tid = str(top.get("task_id") or top.get("id") or "").strip()
                    if tid:
                        try:
                            provider.mark_done(tid)
                            todo_closed += 1
                        except KeyError:
                            pass
                elif act == "open_loop":
                    title = sanitize_text_for_memory(str(top.get("title") or ""), redact_financial_ids=True)
                    if not title or _norm_cmp(title) in existing_titles:
                        continue
                    existing_titles.add(_norm_cmp(title))
                    provider.add(
                        title=title,
                        category=str(top.get("category") or top.get("domain") or "pratiche"),
                        ref=str(top.get("ref") or ""),
                        due=str(top.get("due") or ""),
                        priority=str(top.get("priority") or "media"),
                        notes=sanitize_text_for_memory(str(top.get("notes") or ""), redact_financial_ids=True),
                        origin="auto_chat_loop",
                        sync_to_keep=False,
                        conv_id=str(top.get("conv_id") or ""),
                        entity=str(top.get("entity") or ""),
                        files=top.get("files") if isinstance(top.get("files"), list) else None,
                    )
                    todo_opened += 1
        except Exception:
            pass

    # 5. Ponte opzionale SYS-004 (task ripetitivi)
    sys004_added = 0
    if bridge_sys004 and payload.get("repetitive_task_signals"):
        try:
            filtered_sigs = [
                sig for sig in payload["repetitive_task_signals"]
                if isinstance(sig, dict)
                and str(sig.get("conv_id") or "").strip() not in prefs_only_set
                and not (not str(sig.get("conv_id") or "").strip() and all_expected_prefs_only)
            ]
            if filtered_sigs:
                sys004_added = _bridge_repetitive_signals_to_sys004(u_root, filtered_sigs)
        except Exception:
            sys004_added = 0

    # 5b. Auto-Procedure Candidates (inoltrati al modulo separato auto_procedure_manager, staging isolato in runtime/)
    proc_cands_recorded = 0
    ready_clusters: List[str] = []
    if payload.get("procedure_candidates"):
        try:
            import auto_procedure_manager  # type: ignore

            for pc in (payload.get("procedure_candidates") or []):
                if not isinstance(pc, dict):
                    continue
                pc_cid = str(pc.get("conv_id") or "").strip()
                if pc_cid in prefs_only_set or (not pc_cid and all_expected_prefs_only):
                    continue
                pc_title = str(pc.get("title") or "").strip()
                if not pc_cid or not pc_title:
                    continue
                rec_p = auto_procedure_manager.record_candidate(
                    user_root=u_root,
                    conv_id=pc_cid,
                    cluster_id=str(pc.get("cluster_id") or pc_title),
                    title=pc_title,
                    keywords=pc.get("keywords") if isinstance(pc.get("keywords"), list) else None,
                    friction_notes=str(pc.get("friction_notes") or ""),
                    brain_dir=brain_dir,
                    threshold=auto_proc_threshold,
                )
                if rec_p.get("action") in ("recorded", "triggered_ready_to_build"):
                    proc_cands_recorded += 1
                if rec_p.get("triggered") and rec_p.get("cluster_id"):
                    ready_clusters.append(str(rec_p["cluster_id"]))
        except Exception:
            pass

    # 6. Aggiornamento incrementale indice ibrido
    idx_res = rebuild_index(u_root, use_vectors=use_vectors)

    return {
        "ok": True,
        "episodes_added": len(new_episodes),
        "episodes_blocked_prefs_only": episodes_blocked_prefs_only,
        "rollup": rollup_res,
        "knowledge_applied": kn_applied,
        "knowledge_blocked_prefs_only": knowledge_blocked_prefs_only,
        "knowledge_skipped_pinned": kn_skipped_pinned,
        "todo_opened": todo_opened,
        "todo_closed": todo_closed,
        "sys004_signals_added": sys004_added,
        "procedure_candidates_recorded": proc_cands_recorded,
        "ready_to_build_clusters": ready_clusters,
        "index": idx_res,
    }


def get_status(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    tl = load_timeline(u_root)
    kn = load_knowledge(u_root)
    active_kn = [it for it in kn.get("items", []) if it.get("status", "active") == "active"]
    archive_eps = load_episodes_archive(u_root)
    db_path = workspace_paths.get_memory_index_db(user_root=u_root)
    vec_avail, vec_info = is_vector_engine_available()

    idx_meta: Dict[str, str] = {}
    if db_path.is_file():
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            _init_index_schema(conn)
            for k, v in conn.execute("SELECT key, value FROM index_meta"):
                idx_meta[str(k)] = str(v)
        finally:
            conn.close()

    return {
        "ok": True,
        "user_root": str(u_root),
        "memory_dir": str(workspace_paths.get_user_memory_dir(user_root=u_root)),
        "index_db": str(db_path),
        "index_exists": db_path.is_file(),
        "vectors_available": vec_avail,
        "vector_model": vec_info,
        "timeline": {
            "daily_count": len(tl.get("daily") or []),
            "weekly_count": len(tl.get("weekly") or []),
            "monthly_count": len(tl.get("monthly") or []),
            "archive_episodes_count": len(archive_eps),
            "processed_convs_count": len((tl.get("meta") or {}).get("processed_convs") or {}),
            "last_digest_at": (tl.get("meta") or {}).get("last_digest_at"),
            "last_rollup_at": (tl.get("meta") or {}).get("last_rollup_at"),
        },
        "knowledge": {
            "active_count": len(active_kn),
            "explicit_count": sum(1 for it in active_kn if it.get("source") == "explicit"),
            "inferred_count": sum(1 for it in active_kn if it.get("source") == "inferred"),
            "aliases_count": sum(1 for it in active_kn if it.get("kind") == "alias"),
        },
        "index_meta": idx_meta,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memory_manager",
        description="Memoria Operativa Minimalista & Ricerca Ibrida Locale (FTS5 + Vettori ONNX).",
    )
    parser.add_argument("--user-root", default=None, help="Override path repo utente.")
    parser.add_argument("--brain-dir", default=None, help="Override directory brain Antigravity.")
    parser.add_argument("--no-vectors", action="store_true", help="Disabilita ricerca vettoriale (solo FTS5).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("recall", help="Auto-recall silenzioso dal messaggio naturale utente.")
    p_rec.add_argument("--prompt", required=True, help="Messaggio naturale dell'utente.")
    p_rec.add_argument("--domain", default="")
    p_rec.add_argument("--entity", default="")
    p_rec.add_argument("--limit", type=int, default=6)
    p_rec.add_argument("--exclude-conv", default="")
    p_rec.add_argument("--json", action="store_true")

    p_br = sub.add_parser("briefing", help="Panoramica compatta: piramide + oggi + sospesi + preferenze core.")
    p_br.add_argument("--exclude-conv", default="")
    p_br.add_argument("--json", action="store_true")

    p_rem = sub.add_parser("remember", help="Salva preferenza, fatto, alias o lezione in knowledge.json.")
    p_rem.add_argument("--text", required=True, help="Valore/regola/target da ricordare.")
    p_rem.add_argument("--kind", default="preference", choices=list(VALID_KINDS))
    p_rem.add_argument("--source", default="explicit", choices=list(VALID_SOURCES))
    p_rem.add_argument("--pin", action="store_true", help="Alias esplicito: forza --source explicit (confidence='pinned').")
    p_rem.add_argument("--scope", default="global", choices=list(VALID_SCOPES))
    p_rem.add_argument("--domain", default="")
    p_rem.add_argument("--category", default="", help="Alias compatibile per --domain (usato se --domain e omesso).")
    p_rem.add_argument("--entity", default="")
    p_rem.add_argument("--key", default="")
    p_rem.add_argument("--aliases", default="", help="Alias separati da virgola.")
    p_rem.add_argument("--conv-id", default="")
    p_rem.add_argument("--no-memo-sync", action="store_true")
    p_rem.add_argument("--json", action="store_true")

    p_fgt = sub.add_parser("forget", help="Rimuove (soft-delete) uno o più record da knowledge.json.")
    p_fgt.add_argument("--id", dest="item_id", default=None)
    p_fgt.add_argument("--query", default=None)
    p_fgt.add_argument("--all-matching", action="store_true")
    p_fgt.add_argument("--json", action="store_true")

    p_lk = sub.add_parser("list-knowledge", help="Elenca i record attivi in knowledge.json.")
    p_lk.add_argument("--kind", default=None, choices=list(VALID_KINDS))
    p_lk.add_argument("--source", default=None, choices=list(VALID_SOURCES))
    p_lk.add_argument("--scope", default=None, choices=list(VALID_SCOPES))
    p_lk.add_argument("--json", action="store_true")

    p_pd = sub.add_parser("prepare-digest", help="Estrae scheletri pendenti e candidati rollup (0 token).")
    p_pd.add_argument("--min-idle-minutes", type=int, default=20)
    p_pd.add_argument("--max-sessions", type=int, default=10)
    p_pd.add_argument("--exclude-conv", default="")
    p_pd.add_argument("--conv-id", default="", help="Elabora solo uno o più conv_id specifici separati da virgola.")
    p_pd.add_argument("--no-persist-skipped", action="store_true")
    p_pd.add_argument("--out", default=None, help="Salva il payload JSON su file.")
    p_pd.add_argument("--json", action="store_true")

    p_ad = sub.add_parser("apply-digest", help="Applica il JSON di distillazione prodotto dall'agente.")
    p_ad.add_argument("--input", required=True, help="File JSON di output del distillatore.")
    p_ad.add_argument("--expect-convs", default="", help="Elenco opzionale di conv_id attesi separati da virgola.")
    p_ad.add_argument("--prefs-only-convs", default="", help="Elenco opzionale di conv_id in modalità solo preferenze.")
    p_ad.add_argument("--no-sys004", action="store_true")
    p_ad.add_argument("--auto-proc-threshold", type=int, default=2)
    p_ad.add_argument("--json", action="store_true")

    p_ri = sub.add_parser("rebuild-index", help="Ricostruisce l'indice SQLite FTS5 + Vettori.")
    p_ri.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Stato memoria operativa, piramide e motore ibrido.")
    p_st.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    u_root = Path(args.user_root).expanduser().resolve() if args.user_root else None
    b_dir = Path(args.brain_dir).expanduser().resolve() if args.brain_dir else None
    use_vec = not bool(args.no_vectors)

    if args.command == "recall":
        res = build_recall_packet(
            user_root=u_root,
            prompt=args.prompt,
            domain=args.domain,
            entity=args.entity,
            limit=args.limit,
            exclude_conv_id=args.exclude_conv,
            brain_dir=b_dir,
            use_vectors=use_vec,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else res["text"])
        return 0

    if args.command == "briefing":
        res = build_briefing(user_root=u_root, exclude_conv_id=args.exclude_conv, brain_dir=b_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else res["text"])
        return 0

    if args.command == "remember":
        al = [x.strip() for x in str(args.aliases or "").split(",") if x.strip()]
        effective_source = "explicit" if getattr(args, "pin", False) else args.source
        effective_domain = args.domain or getattr(args, "category", "") or ""
        res = remember_item(
            user_root=u_root,
            value=args.text,
            kind=args.kind,
            source=effective_source,
            scope=args.scope,
            domain=effective_domain,
            entity=args.entity,
            key=args.key,
            aliases=al,
            conv_id=args.conv_id,
            sync_memo=not bool(args.no_memo_sync),
        )
        rebuild_index(u_root, use_vectors=use_vec)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"{res['action']}: {res['item']['id']}")
        return 0

    if args.command == "forget":
        if not args.item_id and not args.query:
            sys.stderr.write("ERRORE: specifica --id oppure --query.\n")
            return 1
        res = forget_items(u_root, item_id=args.item_id, query=args.query, all_matching=bool(args.all_matching))
        if res["deleted_count"] > 0:
            rebuild_index(u_root, use_vectors=use_vec)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Eliminati: {res['deleted_count']}")
        return 0

    if args.command == "list-knowledge":
        kn = load_knowledge(u_root)
        items = [it for it in kn.get("items", []) if it.get("status", "active") == "active"]
        if args.kind:
            items = [it for it in items if it.get("kind") == args.kind]
        if args.source:
            items = [it for it in items if it.get("source") == args.source]
        if args.scope:
            items = [it for it in items if it.get("scope") == args.scope]
        payload = {"ok": True, "count": len(items), "items": items}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for it in items:
                print(f"- [{it['id']}] ({it['kind']}|{it['source']}|{it['scope']}|{it['confidence']}) {it['key']}: {it['value']}")
        return 0

    if args.command == "prepare-digest":
        only_ids = [x.strip() for x in str(getattr(args, "conv_id", "") or "").split(",") if x.strip()]
        res = prepare_digest(
            user_root=u_root,
            brain_dir=b_dir,
            min_idle_minutes=args.min_idle_minutes,
            max_sessions=args.max_sessions,
            exclude_conv_id=args.exclude_conv,
            persist_skipped=not bool(args.no_persist_skipped),
            only_conv_ids=only_ids or None,
        )
        if args.out:
            atomic_write_json(Path(args.out).expanduser().resolve(), res)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"pending={res['pending_count']} skipped={res['skipped_count']} needs_rollup={res['needs_rollup']}")
        return 0

    if args.command == "apply-digest":
        in_path = Path(args.input).expanduser().resolve()
        if in_path.name.lower() == "memory_digest_input.json":
            err_obj = {
                "ok": False,
                "error": "invalid_input_filename",
                "detail": "Passato memory_digest_input.json invece di memory_digest_output.json.",
            }
            print(json.dumps(err_obj, ensure_ascii=False, indent=2) if args.json else f"ERRORE: {err_obj['detail']}")
            return 1
        if not in_path.is_file():
            sys.stderr.write(f"ERRORE: file non trovato: {in_path}\n")
            return 1
        raw = json.loads(in_path.read_text(encoding="utf-8"))
        exp_ids = [x.strip() for x in str(getattr(args, "expect_convs", "") or "").split(",") if x.strip()]
        prefs_only_ids = [x.strip() for x in str(getattr(args, "prefs_only_convs", "") or "").split(",") if x.strip()]
        res = apply_digest(
            raw,
            user_root=u_root,
            use_vectors=use_vec,
            bridge_sys004=not bool(args.no_sys004),
            brain_dir=b_dir,
            auto_proc_threshold=int(getattr(args, "auto_proc_threshold", 2) or 2),
            expected_conv_ids=exp_ids or None,
            prefs_only_conv_ids=prefs_only_ids or None,
        )
        if not res.get("ok"):
            print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"ERRORE: {res.get('error')} - {res.get('detail', '')}")
            return 1
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Applicato: episodes={res['episodes_added']} kn={res['knowledge_applied']} todo+={res['todo_opened']}")
        return 0

    if args.command == "rebuild-index":
        res = rebuild_index(u_root, use_vectors=use_vec)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Indice ricostruito: {res['doc_count']} doc (vectors={res['vectors_enabled']})")
        return 0

    if args.command == "status":
        res = get_status(u_root)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else json.dumps(res, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
