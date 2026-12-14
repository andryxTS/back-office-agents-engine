#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/auto_procedure_manager.py
-------------------------------
Motore separato e isolato per la scoperta automatica e la sintesi di Procedure Utente
Auto-Apprese (`APROC-xxx`) a partire da lavori ricorrenti (soglia default = 2 ripetizioni).

Architettura di Isolamento:
- Staging temporaneo: `<USER_ROOT>/runtime/auto_proc_staging/` (gitignored, MAI indicizzato
  in `memory_index.sqlite`, MAI iniettato nei contesti degli agenti ordinari):
  * `tracker.json`: contatore pattern ricorrenti (`tracking | ready_to_build | building | created | dismissed`)
  * `clusters/<cluster_id>/conv_<N>_<short_id>.json`: snapshot completi sanitizzati delle 3 chat
  * `archive/<cluster_id>/`: archivio post-build degli snapshot
- Output finale tracciato nel repo utente:
  * `<USER_ROOT>/procedure/auto/APROC-NNN-<slug>/PROCEDURA.md` (<= 6 KB) + `origin_meta.json`
  * `<USER_ROOT>/procedure/auto/INDICE_AUTO.md`
  * Sezione dedicata `## 🤖 Procedure Auto-Apprese` in `<USER_ROOT>/AGENTS.md` (guardia <= 18.5 KB)
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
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
import memory_manager  # noqa: E402


# ---------------------------------------------------------------------------
# Costanti
# ---------------------------------------------------------------------------

DEFAULT_TRIGGER_THRESHOLD = 2
DEFAULT_LOOKBACK_DAYS = 90
AUTO_PROC_BUILDER_MARKER = "[AUTO_PROC_BUILDER]"
MAX_USER_AGENTS_BYTES = 18500
MAX_PROCEDURA_MD_BYTES = 6144
AUTO_SECTION_HEADER = "## 🤖 Procedure Auto-Apprese (`procedure/auto/`)"

_SECRET_LEAK_RE = re.compile(
    r"(?:-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----|"
    r"\b(?:sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b|"
    r"(?i:\b(?:password|passwd|api[_\-]?key)\s*[:=]\s*['\"]?[^\s'\",;\[\]]{5,}))",
)

_REQUIRED_SECTION_GROUPS = (
    ("trigger", "quando usarla", "attivazione"),
    ("flusso", "passaggi", "strategia", "errori", "trappole"),
)


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def today_str() -> str:
    return datetime.date.today().strftime("%Y-%m-%d")


def _resolve_user_root(user_root: Optional[Path | str] = None) -> Path:
    if user_root:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def _slugify(text: str, max_len: int = 36) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return (s[:max_len] or "pattern").strip("_") or "pattern"


def _slugify_kebab(text: str, max_len: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (s[:max_len] or "procedura").strip("-") or "procedura"


def _normalize_keywords(keywords: Optional[Sequence[str]], title: str = "") -> List[str]:
    raw: List[str] = []
    for kw in (keywords or []):
        for tok in re.findall(r"[a-zA-Z0-9À-ÿ_]{3,}", str(kw).lower()):
            if tok not in memory_manager.ITALIAN_STOP_WORDS:
                raw.append(tok)
    for tok in re.findall(r"[a-zA-Z0-9À-ÿ_]{3,}", str(title).lower()):
        if tok not in memory_manager.ITALIAN_STOP_WORDS:
            raw.append(tok)
    out: List[str] = []
    seen = set()
    for t in raw:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out[:16]


def _jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    sa = {str(x).lower() for x in a if x}
    sb = {str(x).lower() for x in b if x}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


# ---------------------------------------------------------------------------
# Persistenza Isolata (`<USER_ROOT>/runtime/auto_proc_staging/`)
# ---------------------------------------------------------------------------

def get_tracker_path(user_root: Optional[Path | str] = None) -> Path:
    u_root = _resolve_user_root(user_root)
    return workspace_paths.get_auto_proc_staging_dir(user_root=u_root) / "tracker.json"


def _default_tracker() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "updated_at": now_iso(),
        "builds_today": {"date": today_str(), "count": 0},
        "clusters": [],
    }


def load_tracker(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    path = get_tracker_path(user_root)
    if not path.is_file():
        return _default_tracker()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("clusters"), list):
            base = _default_tracker()
            base.update(raw)
            if not isinstance(base.get("builds_today"), dict):
                base["builds_today"] = {"date": today_str(), "count": 0}
            return base
    except Exception:
        pass
    return _default_tracker()


def save_tracker(tracker: Dict[str, Any], user_root: Optional[Path | str] = None) -> Path:
    path = get_tracker_path(user_root)
    tracker["updated_at"] = now_iso()
    memory_manager.atomic_write_json(path, tracker)
    return path


def extract_full_chat_snapshot(
    conv_id: str,
    brain_dir: Optional[Path | str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Estrae uno snapshot completo e ricco di dettagli operativi (turni, tool_calls, args,
    errori, tentativi a vuoto, strategia vincente) da `brain/<conv_id>/.../transcript.jsonl`,
    sanitizzando password/API key/token/IBAN. Salvato solo in `runtime/auto_proc_staging/`.
    """
    bdir = memory_manager.get_default_brain_dir(brain_dir)
    log_file = bdir / str(conv_id).strip() / ".system_generated" / "logs" / "transcript.jsonl"
    if not log_file.is_file():
        return None

    steps: List[Dict[str, Any]] = []
    turns_count = 0
    tool_calls_count = 0
    errors_count = 0
    first_at = ""
    last_at = ""

    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if not isinstance(rec, dict):
                    continue
                ts = str(rec.get("created_at") or "").strip()
                if ts:
                    if not first_at:
                        first_at = ts
                    last_at = ts

                src = str(rec.get("source") or "")
                rtype = str(rec.get("type") or "")
                status = str(rec.get("status") or "")
                content = str(rec.get("content") or "")

                if src == "USER_EXPLICIT" or rtype == "USER_INPUT":
                    cleaned = memory_manager._clean_user_prompt(content)
                    if cleaned:
                        steps.append({
                            "idx": idx,
                            "role": "user",
                            "ts": ts,
                            "text": memory_manager.sanitize_text_for_memory(cleaned[:2500], redact_financial_ids=True),
                        })
                elif rtype == "PLANNER_RESPONSE":
                    turns_count += 1
                    tcalls_clean: List[Dict[str, Any]] = []
                    for tc in (rec.get("tool_calls") or []):
                        if not isinstance(tc, dict):
                            continue
                        tool_calls_count += 1
                        tname = str(tc.get("name") or "")
                        targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                        args_san: Dict[str, Any] = {}
                        for k, v in list(targs.items())[:12]:
                            s_v = memory_manager.sanitize_text_for_memory(str(v)[:1200], redact_financial_ids=True)
                            args_san[str(k)] = s_v
                        tcalls_clean.append({"name": tname, "args": args_san})
                    step_obj: Dict[str, Any] = {
                        "idx": idx,
                        "role": "assistant",
                        "ts": ts,
                    }
                    if content.strip():
                        step_obj["text"] = memory_manager.sanitize_text_for_memory(content[:3000], redact_financial_ids=True)
                    if tcalls_clean:
                        step_obj["tool_calls"] = tcalls_clean
                    steps.append(step_obj)
                else:
                    # Cattura errori, exit code != 0 e traceback (fondamentali per capire i vicoli ciechi!)
                    is_err = (
                        status == "ERROR"
                        or "Traceback (most recent call last)" in content
                        or bool(re.search(r"Command exited with code\s+[1-9]\d*", content))
                    )
                    if is_err:
                        errors_count += 1
                        steps.append({
                            "idx": idx,
                            "role": "tool_error",
                            "ts": ts,
                            "status": status or "ERROR",
                            "text": memory_manager.sanitize_text_for_memory(content[:3000], redact_financial_ids=True),
                        })
                    elif content.strip() and len(steps) < 120:
                        # Output sintetico di tool rilevanti (troncato per leggibilità)
                        steps.append({
                            "idx": idx,
                            "role": "tool_output",
                            "ts": ts,
                            "text": memory_manager.sanitize_text_for_memory(content[:1500], redact_financial_ids=True),
                        })
    except OSError:
        return None

    ep_date = last_at[:10] if len(last_at) >= 10 else today_str()
    return {
        "schema_version": "1.0",
        "conv_id": str(conv_id).strip(),
        "date": ep_date,
        "first_at": first_at,
        "last_at": last_at,
        "turns_count": turns_count,
        "tool_calls_count": tool_calls_count,
        "errors_count": errors_count,
        "steps": steps[:120],
    }


# ---------------------------------------------------------------------------
# Registrazione Candidati & Trigger 3-peat
# ---------------------------------------------------------------------------

def record_candidate(
    user_root: Optional[Path | str],
    conv_id: str,
    cluster_id: str,
    title: str,
    keywords: Optional[Sequence[str]] = None,
    friction_notes: str = "",
    brain_dir: Optional[Path | str] = None,
    threshold: int = DEFAULT_TRIGGER_THRESHOLD,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    force: bool = False,
) -> Dict[str, Any]:
    """Registra una chat candidata nel tracker isolato, salva lo snapshot completo e triggera a >= threshold."""
    u_root = _resolve_user_root(user_root)
    cid = str(conv_id or "").strip()
    clean_title = memory_manager.sanitize_text_for_memory(str(title or ""), redact_financial_ids=True)
    if not cid or not clean_title:
        raise ValueError("conv_id e title sono obbligatori.")

    raw_slug = _slugify(cluster_id or clean_title)
    norm_cluster_id = raw_slug if raw_slug.startswith("pat_") else f"pat_{raw_slug}"
    norm_kws = _normalize_keywords(keywords, title=clean_title)
    clean_friction = memory_manager.sanitize_text_for_memory(str(friction_notes or ""), redact_financial_ids=True)[:400]

    snapshot = extract_full_chat_snapshot(cid, brain_dir=brain_dir)
    if snapshot is None:
        if not force:
            return {"ok": True, "action": "skipped_missing_transcript", "conv_id": cid}
        snapshot = {
            "schema_version": "1.0",
            "conv_id": cid,
            "date": today_str(),
            "turns_count": 2,
            "tool_calls_count": 2,
            "errors_count": 0,
            "steps": [{"idx": 0, "role": "note", "text": clean_friction or clean_title}],
        }

    # Guardrail anti-banale: non creare procedure per chat da 1 turno senza tool né errori
    if not force:
        if (
            int(snapshot.get("turns_count") or 0) < 2
            and int(snapshot.get("tool_calls_count") or 0) < 2
            and int(snapshot.get("errors_count") or 0) == 0
        ):
            return {
                "ok": True,
                "action": "skipped_trivial",
                "conv_id": cid,
                "turns_count": snapshot.get("turns_count", 0),
                "tool_calls_count": snapshot.get("tool_calls_count", 0),
            }

    tracker = load_tracker(u_root)
    clusters: List[Dict[str, Any]] = tracker.setdefault("clusters", [])

    # 1. Cerca match esatto per cluster_id
    target: Optional[Dict[str, Any]] = next(
        (c for c in clusters if str(c.get("cluster_id") or "") == norm_cluster_id),
        None,
    )
    # 2. Se non trovato, cerca match per similarità keyword sui cluster 'tracking'
    if target is None and norm_kws:
        best_score = 0.0
        best_c = None
        for c in clusters:
            if c.get("status") != "tracking":
                continue
            sc = _jaccard(norm_kws, c.get("keywords") or [])
            if sc >= 0.45 and sc > best_score:
                best_score = sc
                best_c = c
        target = best_c

    if target is not None:
        st = str(target.get("status") or "tracking")
        if st in ("created", "dismissed"):
            return {
                "ok": True,
                "action": f"already_{st}",
                "cluster_id": target["cluster_id"],
                "created_proc_id": target.get("created_proc_id"),
            }
        # Dedup per conv_id
        if any(str(occ.get("conv_id") or "") == cid for occ in (target.get("occurrences") or [])):
            return {
                "ok": True,
                "action": "duplicate_conv",
                "cluster_id": target["cluster_id"],
                "count": int(target.get("count") or 0),
                "status": st,
            }
    else:
        target = {
            "cluster_id": norm_cluster_id,
            "title": clean_title,
            "keywords": norm_kws,
            "occurrences": [],
            "count": 0,
            "status": "tracking",
            "created_proc_id": None,
            "created_proc_dir": None,
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "triggered_at": None,
        }
        clusters.append(target)

    # Salva lo snapshot integrale nella cartella isolata del cluster
    staging_dir = workspace_paths.get_auto_proc_staging_dir(user_root=u_root)
    cluster_dir = staging_dir / "clusters" / target["cluster_id"]
    cluster_dir.mkdir(parents=True, exist_ok=True)
    occ_num = len(target["occurrences"]) + 1
    snap_name = f"conv_{occ_num}_{cid[:8]}.json"
    snap_path = cluster_dir / snap_name
    memory_manager.atomic_write_json(snap_path, snapshot)

    target["occurrences"].append({
        "conv_id": cid,
        "date": str(snapshot.get("date") or today_str()),
        "turns": int(snapshot.get("turns_count") or 0),
        "tool_calls": int(snapshot.get("tool_calls_count") or 0),
        "errors": int(snapshot.get("errors_count") or 0),
        "friction_notes": clean_friction,
        "snapshot_file": str(snap_path),
        "recorded_at": now_iso(),
    })

    # Aggiorna keywords fuse
    merged_kws = _normalize_keywords(list(target.get("keywords") or []) + norm_kws)
    target["keywords"] = merged_kws
    target["updated_at"] = now_iso()

    # Conteggio occorrenze distinte nella finestra mobile lookback_days
    cutoff_d = datetime.date.today() - datetime.timedelta(days=max(7, int(lookback_days)))
    recent_cids = set()
    for occ in target["occurrences"]:
        try:
            d = datetime.date.fromisoformat(str(occ.get("date") or "")[:10])
        except Exception:
            d = datetime.date.today()
        if d >= cutoff_d:
            recent_cids.add(str(occ.get("conv_id") or ""))
    target["count"] = len(recent_cids)

    triggered_now = False
    if target["status"] == "tracking" and target["count"] >= max(2, int(threshold)):
        target["status"] = "ready_to_build"
        target["triggered_at"] = now_iso()
        triggered_now = True

    save_tracker(tracker, u_root)
    return {
        "ok": True,
        "action": "triggered_ready_to_build" if triggered_now else "recorded",
        "cluster_id": target["cluster_id"],
        "title": target["title"],
        "count": target["count"],
        "threshold": int(threshold),
        "status": target["status"],
        "triggered": triggered_now,
        "snapshot_file": str(snap_path),
    }


def list_clusters_compact(user_root: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    tracker = load_tracker(user_root)
    out: List[Dict[str, Any]] = []
    for c in tracker.get("clusters", []):
        st = str(c.get("status") or "tracking")
        if st == "dismissed":
            continue
        out.append({
            "cluster_id": c.get("cluster_id"),
            "title": c.get("title"),
            "count": int(c.get("count") or 0),
            "status": st,
            "keywords": (c.get("keywords") or [])[:6],
            "created_proc_id": c.get("created_proc_id"),
        })
    return out[:40]


def get_ready_clusters(user_root: Optional[Path | str] = None) -> List[Dict[str, Any]]:
    tracker = load_tracker(user_root)
    return [c for c in tracker.get("clusters", []) if c.get("status") == "ready_to_build"]


def mark_cluster_building(user_root: Optional[Path | str], cluster_id: str) -> bool:
    tracker = load_tracker(user_root)
    for c in tracker.get("clusters", []):
        if c.get("cluster_id") == cluster_id and c.get("status") == "ready_to_build":
            c["status"] = "building"
            c["updated_at"] = now_iso()
            save_tracker(tracker, user_root)
            return True
    return False


def revert_cluster_ready(user_root: Optional[Path | str], cluster_id: str) -> bool:
    tracker = load_tracker(user_root)
    for c in tracker.get("clusters", []):
        if c.get("cluster_id") == cluster_id and c.get("status") == "building":
            c["status"] = "ready_to_build"
            c["updated_at"] = now_iso()
            save_tracker(tracker, user_root)
            return True
    return False


def can_build_today(user_root: Optional[Path | str] = None, max_builds_per_day: int = 2) -> bool:
    tracker = load_tracker(user_root)
    bt = tracker.get("builds_today") or {}
    if bt.get("date") != today_str():
        return True
    return int(bt.get("count") or 0) < max(1, int(max_builds_per_day))


def increment_builds_today(user_root: Optional[Path | str] = None) -> int:
    tracker = load_tracker(user_root)
    td = today_str()
    bt = tracker.get("builds_today") or {}
    if bt.get("date") != td:
        bt = {"date": td, "count": 0}
    bt["count"] = int(bt.get("count") or 0) + 1
    tracker["builds_today"] = bt
    save_tracker(tracker, user_root)
    return int(bt["count"])


def next_auto_proc_id(user_root: Optional[Path | str] = None) -> str:
    u_root = _resolve_user_root(user_root)
    auto_dir = workspace_paths.get_user_auto_procedures_dir(user_root=u_root)
    max_num = 0
    if auto_dir.is_dir():
        for entry in auto_dir.iterdir():
            if not entry.is_dir():
                continue
            m = re.match(r"^APROC-(\d+)", entry.name, re.IGNORECASE)
            if m:
                max_num = max(max_num, int(m.group(1)))
    # Controlla anche tracker per sicurezza
    tracker = load_tracker(u_root)
    for c in tracker.get("clusters", []):
        pid = str(c.get("created_proc_id") or "")
        m = re.match(r"^APROC-(\d+)", pid, re.IGNORECASE)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"APROC-{max_num + 1:03d}"


# ---------------------------------------------------------------------------
# Validazione, Registrazione & Finalizzazione Builder (`finalize_build`)
# ---------------------------------------------------------------------------

def validate_auto_procedura_md(proc_md_path: Path) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    if not proc_md_path.is_file():
        return False, [f"PROCEDURA.md non trovato: {proc_md_path}"]
    raw_bytes = proc_md_path.read_bytes()
    if len(raw_bytes) > MAX_PROCEDURA_MD_BYTES:
        errors.append(f"PROCEDURA.md supera il limite di {MAX_PROCEDURA_MD_BYTES} byte ({len(raw_bytes)} byte).")
    text = raw_bytes.decode("utf-8", errors="replace")
    if len(text.strip()) < 100:
        errors.append("PROCEDURA.md troppo corto (< 100 caratteri).")
    if _SECRET_LEAK_RE.search(text):
        errors.append("Rilevato potenziale segreto/credenziale in PROCEDURA.md.")
    low = text.lower()
    for group in _REQUIRED_SECTION_GROUPS:
        if not any(kw in low for kw in group):
            errors.append(f"Sezione obbligatoria mancante (atteso uno tra: {', '.join(group)}).")
    return len(errors) == 0, errors


def _update_indice_auto_md(
    user_root: Path,
    proc_id: str,
    slug: str,
    title: str,
    triggers: str,
    rel_proc_md: str,
) -> Path:
    idx_path = workspace_paths.get_indice_auto_md(user_root=user_root)
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    clean_trig = triggers.replace("|", "/").replace("\n", " ").strip()
    clean_title = title.replace("|", "/").replace("\n", " ").strip()
    row = f"| **`{proc_id}`** | `{slug}` | {clean_title} | {clean_trig} | [`{proc_id}-{slug}/PROCEDURA.md`]({rel_proc_md}) |"

    if not idx_path.is_file():
        content = (
            "# 🤖 INDICE PROCEDURE AUTO-APPRESE (`procedure/auto/`)\n\n"
            "> Categoria separata dalle `PROC-xxx` certificate dal Manutentore. "
            "Generate automaticamente dopo 2 ripetizioni dello stesso lavoro.\n\n"
            "| ID | Slug | Lavoro | Trigger Principali | Guida Quickboot |\n"
            "| :--- | :--- | :--- | :--- | :--- |\n"
            f"{row}\n"
        )
        memory_manager.atomic_write_text(idx_path, content)
        return idx_path

    existing = idx_path.read_text(encoding="utf-8", errors="replace")
    pattern = re.compile(rf"(?m)^\| \*\*`{re.escape(proc_id)}`\*\*.*$")
    if pattern.search(existing):
        updated = pattern.sub(row, existing)
    else:
        updated = existing.rstrip() + "\n" + row + "\n"
    memory_manager.atomic_write_text(idx_path, updated)
    return idx_path


def _update_user_agents_auto_section(
    user_root: Path,
    proc_id: str,
    slug: str,
    triggers: str,
    summary: str,
) -> Tuple[bool, bool]:
    """
    Aggiunge/aggiorna 1 riga compatta nella sezione separata `## 🤖 Procedure Auto-Apprese`
    di `<USER_ROOT>/AGENTS.md` rispettando rigorosamente il cap `MAX_USER_AGENTS_BYTES`.
    Ritorna `(updated, skipped_budget)`.
    """
    agents_path = user_root / "AGENTS.md"
    if not agents_path.is_file():
        return False, False

    existing = agents_path.read_text(encoding="utf-8", errors="replace")
    rel_link = f"./procedure/auto/{proc_id}-{slug}/PROCEDURA.md"
    clean_trig = triggers.replace("|", "/").replace("\n", " ").strip()[:140]
    clean_sum = (summary or slug).replace("|", "/").replace("\n", " ").strip()[:100]
    row = f"| **`{proc_id}`** | {clean_trig} | {clean_sum} | [`PROCEDURA.md`]({rel_link}) |"

    if AUTO_SECTION_HEADER in existing:
        pattern = re.compile(rf"(?m)^\| \*\*`{re.escape(proc_id)}`\*\*.*$")
        if pattern.search(existing):
            candidate = pattern.sub(row, existing)
        else:
            candidate = existing.rstrip() + "\n" + row + "\n"
    else:
        section = (
            f"\n\n{AUTO_SECTION_HEADER}\n\n"
            "> Procedure create automaticamente dal sistema dopo 2 ripetizioni dello stesso lavoro "
            "(separate dalle `PROC-xxx` del Manutentore; indice completo in [`procedure/auto/INDICE_AUTO.md`](./procedure/auto/INDICE_AUTO.md)).\n\n"
            "| ID | Trigger di Attivazione | Flusso | Guida |\n"
            "| :--- | :--- | :--- | :--- |\n"
            f"{row}\n"
        )
        candidate = existing.rstrip() + section

    if len(candidate.encode("utf-8")) > MAX_USER_AGENTS_BYTES:
        return False, True

    memory_manager.atomic_write_text(agents_path, candidate)
    return True, False


def finalize_build(
    user_root: Optional[Path | str],
    cluster_id: str,
    proc_id: str,
    proc_dir: Path | str,
    title: str,
    triggers: str,
    summary: str = "",
    use_vectors: bool = True,
) -> Dict[str, Any]:
    """Valida la procedura creata dal Builder, la registra in INDICE_AUTO + AGENTS.md e archivia lo staging."""
    u_root = _resolve_user_root(user_root)
    p_dir = Path(proc_dir).expanduser().resolve()
    proc_md = p_dir / "PROCEDURA.md"

    ok_val, val_errors = validate_auto_procedura_md(proc_md)
    if not ok_val:
        return {"ok": False, "errors": val_errors, "proc_md": str(proc_md)}

    tracker = load_tracker(u_root)
    cluster = next((c for c in tracker.get("clusters", []) if c.get("cluster_id") == cluster_id), None)
    source_conv_ids = [str(o.get("conv_id") or "") for o in ((cluster or {}).get("occurrences") or []) if o.get("conv_id")]

    # Ricava slug pulito dalla cartella o dal titolo
    folder_name = p_dir.name
    m_slug = re.match(rf"^{re.escape(proc_id)}-(.+)$", folder_name, re.IGNORECASE)
    slug = m_slug.group(1) if m_slug else _slugify_kebab(title)

    # 1. origin_meta.json nella cartella della procedura
    meta_path = p_dir / "origin_meta.json"
    meta_obj = {
        "schema_version": "1.0",
        "proc_id": proc_id,
        "category": "auto_learned",
        "cluster_id": cluster_id,
        "title": title,
        "triggers": triggers,
        "summary": summary,
        "source_conv_ids": source_conv_ids,
        "occurrences_count": len(source_conv_ids),
        "created_at": now_iso(),
    }
    memory_manager.atomic_write_json(meta_path, meta_obj)

    # 2. INDICE_AUTO.md
    rel_from_auto = f"./{p_dir.name}/PROCEDURA.md"
    idx_path = _update_indice_auto_md(u_root, proc_id, slug, title, triggers, rel_from_auto)

    # 3. Sezione separata in <USER_ROOT>/AGENTS.md
    agents_updated, agents_skipped_budget = _update_user_agents_auto_section(
        u_root, proc_id, slug, triggers, summary or title
    )

    # 4. Archivia snapshot staging pesanti (fuori da clusters/) e marca cluster 'created'
    staging_dir = workspace_paths.get_auto_proc_staging_dir(user_root=u_root)
    src_cluster_dir = staging_dir / "clusters" / cluster_id
    archive_dir = staging_dir / "archive" / cluster_id
    archived_snapshots = False
    if src_cluster_dir.is_dir():
        archive_dir.parent.mkdir(parents=True, exist_ok=True)
        if archive_dir.exists():
            shutil.rmtree(archive_dir, ignore_errors=True)
        shutil.move(str(src_cluster_dir), str(archive_dir))
        archived_snapshots = True

    if cluster is not None:
        cluster["status"] = "created"
        cluster["created_proc_id"] = proc_id
        try:
            cluster["created_proc_dir"] = p_dir.relative_to(u_root).as_posix()
        except ValueError:
            cluster["created_proc_dir"] = str(p_dir)
        cluster["updated_at"] = now_iso()
        save_tracker(tracker, u_root)

    increment_builds_today(u_root)

    # 5. Aggiorna indice ibrido memoria così anche `recall --prompt` conosce la nuova APROC-xxx
    idx_res = memory_manager.rebuild_index(u_root, use_vectors=use_vectors)

    return {
        "ok": True,
        "proc_id": proc_id,
        "cluster_id": cluster_id,
        "proc_dir": str(p_dir),
        "indice_auto": str(idx_path),
        "agents_md_updated": agents_updated,
        "agents_md_skipped_budget": agents_skipped_budget,
        "archived_snapshots": archived_snapshots,
        "memory_index_docs": idx_res.get("doc_count"),
    }


def dismiss_cluster(user_root: Optional[Path | str], cluster_id: str, reason: str = "") -> Dict[str, Any]:
    tracker = load_tracker(user_root)
    for c in tracker.get("clusters", []):
        if c.get("cluster_id") == cluster_id:
            c["status"] = "dismissed"
            c["dismiss_reason"] = reason
            c["updated_at"] = now_iso()
            save_tracker(tracker, user_root)
            return {"ok": True, "cluster_id": cluster_id, "status": "dismissed"}
    return {"ok": False, "error": f"Cluster non trovato: {cluster_id}"}


def get_status(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    u_root = _resolve_user_root(user_root)
    tracker = load_tracker(u_root)
    clusters = tracker.get("clusters", [])
    by_status: Dict[str, int] = {}
    for c in clusters:
        st = str(c.get("status") or "tracking")
        by_status[st] = by_status.get(st, 0) + 1
    auto_dir = workspace_paths.get_user_auto_procedures_dir(user_root=u_root)
    auto_procs = sorted(p.name for p in auto_dir.iterdir() if p.is_dir() and p.name.upper().startswith("APROC-")) if auto_dir.is_dir() else []
    return {
        "ok": True,
        "user_root": str(u_root),
        "staging_dir": str(workspace_paths.get_auto_proc_staging_dir(user_root=u_root)),
        "auto_procedures_dir": str(auto_dir),
        "total_clusters": len(clusters),
        "by_status": by_status,
        "builds_today": tracker.get("builds_today"),
        "auto_procedures": auto_procs,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto_procedure_manager",
        description="Motore isolato di scoperta e sintesi Procedure Auto-Apprese (2+ ripetizioni -> APROC-xxx).",
    )
    parser.add_argument("--user-root", default=None)
    parser.add_argument("--brain-dir", default=None)
    parser.add_argument("--no-vectors", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Stato tracker, cluster e procedure auto-apprese.")
    p_st.add_argument("--json", action="store_true")

    p_ls = sub.add_parser("list", help="Elenca i cluster in tracking/pronti/creati.")
    p_ls.add_argument("--json", action="store_true")

    p_rd = sub.add_parser("ready", help="Elenca i cluster pronti (ready_to_build).")
    p_rd.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("record", help="Registra una chat candidata in un cluster.")
    p_rec.add_argument("--conv-id", required=True)
    p_rec.add_argument("--cluster-id", required=True)
    p_rec.add_argument("--title", required=True)
    p_rec.add_argument("--keywords", default="")
    p_rec.add_argument("--friction", default="")
    p_rec.add_argument("--threshold", type=int, default=DEFAULT_TRIGGER_THRESHOLD)
    p_rec.add_argument("--force", action="store_true")
    p_rec.add_argument("--json", action="store_true")

    p_fb = sub.add_parser("finalize-build", help="Valida e registra una procedura auto-appresa creata dal Builder.")
    p_fb.add_argument("--cluster-id", required=True)
    p_fb.add_argument("--proc-id", required=True)
    p_fb.add_argument("--proc-dir", required=True)
    p_fb.add_argument("--title", required=True)
    p_fb.add_argument("--triggers", required=True)
    p_fb.add_argument("--summary", default="")
    p_fb.add_argument("--json", action="store_true")

    p_dis = sub.add_parser("dismiss", help="Scarta un cluster per non triggerarlo.")
    p_dis.add_argument("--cluster-id", required=True)
    p_dis.add_argument("--reason", default="")
    p_dis.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    u_root = Path(args.user_root).expanduser().resolve() if args.user_root else None
    b_dir = Path(args.brain_dir).expanduser().resolve() if args.brain_dir else None
    use_vec = not bool(args.no_vectors)

    if args.command == "status":
        res = get_status(u_root)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else json.dumps(res, ensure_ascii=False))
        return 0

    if args.command == "list":
        res = {"ok": True, "clusters": list_clusters_compact(u_root)}
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0

    if args.command == "ready":
        res = {"ok": True, "ready": get_ready_clusters(u_root)}
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0

    if args.command == "record":
        kws = [x.strip() for x in str(args.keywords or "").split(",") if x.strip()]
        res = record_candidate(
            user_root=u_root,
            conv_id=args.conv_id,
            cluster_id=args.cluster_id,
            title=args.title,
            keywords=kws,
            friction_notes=args.friction,
            brain_dir=b_dir,
            threshold=args.threshold,
            force=bool(args.force),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"{res['action']}: {res.get('cluster_id')}")
        return 0

    if args.command == "finalize-build":
        res = finalize_build(
            user_root=u_root,
            cluster_id=args.cluster_id,
            proc_id=args.proc_id,
            proc_dir=args.proc_dir,
            title=args.title,
            triggers=args.triggers,
            summary=args.summary,
            use_vectors=use_vec,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0 if res.get("ok") else 1

    if args.command == "dismiss":
        res = dismiss_cluster(u_root, args.cluster_id, reason=args.reason)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0 if res.get("ok") else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
