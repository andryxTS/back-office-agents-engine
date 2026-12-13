#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/log_analyzer.py
Motore deterministico per l'analisi dei log (transcript.jsonl) di Antigravity,
l'ottimizzazione delle procedure esistenti, il rilevamento di compiti ripetitivi
e la gestione delle segnalazioni pendenti del Manutentore (SYS-004 / REM-001).

NOTA TASSATIVA DI GOVERNANCE:
È escluso qualsiasi controllo sui sub-agenti spawnati, in quanto la politica
è già stata formalizzata a monte nel sistema.
"""

import os
import sys
import re
import json
import argparse
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter, defaultdict
from typing import Dict, Any, List, Optional, Tuple, Set

# Configurazione encoding UTF-8 per ambienti Windows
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

_SCRIPT_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_SCRIPT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_REPO_ROOT))

from tools.workspace_paths import (
    get_engine_root,
    get_indice_utente_md,
    get_segnalazioni_pendenti_json,
    get_user_manutentore_dir,
    get_user_procedure_dir,
    get_user_root,
    is_external_user_repo,
)

DEFAULT_CONFIG: Dict[str, Any] = {
    "brain_directory": "~/.gemini/antigravity/brain",
    "max_file_reads_threshold": 2,
    "max_turns_threshold": 6,
    "command_failure_alert": True,
    "repetition_cluster_threshold": 2,
    "pending_notes_file": "manutentore/SEGNALAZIONI_PENDENTI.json",
    "pending_notes_fallback": "utente/manutentore/SEGNALAZIONI_PENDENTI.json",
}

KNOWN_PROCEDURES: Dict[str, Dict[str, Any]] = {
    "SYS-000": {
        "slug": "quickboot-azienda",
        "title": "Onboarding & Quickboot Azienda",
        "keywords": ["quickboot", "onboarding", "profilo_azienda", "anagrafica aziendale", "check-domain", "iban", "partita iva", "codice fiscale"],
        "scripts": ["quickboot_manager.py"]
    },
    "PROC-001": {
        "slug": "calendario-lezioni-chitarra",
        "title": "Calendario e Orari Lezioni Chitarra",
        "keywords": ["chitarra", "lezioni chitarra", "orari lezioni", "recupero chitarra", "allievi chitarra", "agenda chitarra"],
        "scripts": ["calcola_disponibilita.py", "orari_lezioni.json"]
    },
    "SYS-002": {
        "slug": "sincronizzazione-regole-globali",
        "title": "Sincronizzazione Regole Globali e Remote Skills",
        "keywords": ["sincronizza regole", "sync regole", "remote skills", "global-agent-rules", "project-agent-rules"],
        "scripts": ["sincronizza_regole.py"]
    },
    "PROC-003": {
        "slug": "gestione-insoluti-e-fornitori",
        "title": "Gestione Insoluti Clienti, Fornitori e Audit PEC",
        "keywords": ["insoluti", "solleciti", "bonifici", "sepa", "fornitori", "regole rossi", "fatture bloccate", "audit pec", "pain.001"],
        "scripts": ["esegui_controllo_pmi.py", "regole_rossi.json", "termoidraulica.sqlite"]
    },
    "SYS-004": {
        "slug": "potenziamento-e-manutenzione-log",
        "title": "Potenziamento e Manutenzione Log",
        "keywords": ["analisi log", "audit log", "log analyzer", "manutenzione log", "segnalazioni pendenti", "bottleneck log"],
        "scripts": ["log_analyzer.py"]
    },
    "SYS-005": {
        "slug": "aggiornamento-suite",
        "title": "Aggiornamento & Allineamento Suite Engine/Utente",
        "keywords": ["aggiorna suite", "aggiornamento suite", "suite_updater", "allineamento procedure", "verifica blueprint"],
        "scripts": ["suite_updater.py"]
    }
}

DEV_KEYWORDS = {
    "git", "commit", "push", "pull", "cantiere", "pytest", "refactor",
    "subagent", "regista", "orchestratore", "gemini.md", "agents.md",
    "system prompt", "boundary rule", "harness", "user_request",
    "additional_metadata", "system_message"
}

ITALIAN_STOP_WORDS = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una",
    "di", "a", "da", "in", "con", "su", "per", "tra", "fra",
    "e", "ed", "o", "se", "che", "del", "della", "dello", "dei", "degli", "delle",
    "al", "alla", "allo", "ai", "agli", "alle", "nel", "nella", "nello", "nei", "negli", "nelle",
    "sul", "sulla", "sullo", "sui", "sugli", "sulle", "ho", "ha", "hanno", "mi", "ti", "ci", "vi", "si",
    "ma", "anche", "come", "cosa", "non", "piu", "più", "questo", "questa", "questi", "queste",
    "quello", "quella", "tutto", "tutti", "tutta", "tutte", "qui", "qua", "bene", "fare", "vedere",
    "the", "and", "for", "with", "this", "that", "from", "current", "local"
}


def get_default_workspace() -> Path:
    """Individua la radice del workspace Engine back-office-agents-suite."""
    env_ws = os.environ.get("BACKOFFICE_WORKSPACE")
    if env_ws and os.path.isdir(env_ws):
        return Path(env_ws).resolve()
    return get_engine_root()


def _is_direct_user_root(ws: Path) -> bool:
    """Riconosce se `ws` è direttamente la root di un repository utente."""
    if (ws / ".backoffice-user.json").is_file():
        return True
    has_user_subdirs = any(
        (ws / sub).is_dir() for sub in ("manutentore", "procedure", "config")
    )
    has_engine_markers = any(
        (ws / sub).is_dir() for sub in ("utente", "Manutentore", "Procedure")
    )
    return has_user_subdirs and not has_engine_markers


def resolve_workspace_layout(workspace_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Risolve i percorsi Engine e Utente per SYS-004 supportando:
    - Engine live (via `tools.workspace_paths`: Dual-Repo Fratelli, `BACKOFFICE_USER_DIR`, pin, `./utente/`);
    - Directory di test isolate (Dual-Repo fittizi, `user_root` diretto, `./utente/`, fallback legacy `Manutentore/`).
    """
    engine_root = get_engine_root().resolve()

    def _build_user_layout(
        eng_ws: Path,
        u_root: Path,
        external: bool,
    ) -> Dict[str, Any]:
        man_dir = get_user_manutentore_dir(user_root=u_root, engine_root=eng_ws)
        proc_dir = get_user_procedure_dir(user_root=u_root, engine_root=eng_ws)
        pend_file = get_segnalazioni_pendenti_json(user_root=u_root, engine_root=eng_ws)
        idx_utente = get_indice_utente_md(user_root=u_root, engine_root=eng_ws)
        if external:
            if u_root.parent == eng_ws.parent:
                man_disp = f"{u_root.name}/manutentore"
                idx_disp = f"{u_root.name}/procedure/INDICE_UTENTE.md"
            else:
                man_disp = str(man_dir).replace("\\", "/")
                idx_disp = str(idx_utente).replace("\\", "/")
        else:
            man_disp = "utente/manutentore"
            idx_disp = "utente/procedure/INDICE_UTENTE.md"
        return {
            "engine_ws": eng_ws,
            "user_root": u_root,
            "is_external": external,
            "has_user_layout": True,
            "manutentore_dir": man_dir,
            "procedure_dir": proc_dir,
            "pending_signals_file": pend_file,
            "indice_utente_md": idx_utente,
            "manutentore_display": man_disp,
            "indice_utente_display": idx_disp,
        }

    if workspace_dir is None:
        u_root = get_user_root(engine_root=engine_root)
        external = is_external_user_repo(engine_root=engine_root)
        return _build_user_layout(engine_root, u_root, external)

    ws = Path(workspace_dir).expanduser().resolve()
    if ws == engine_root:
        u_root = get_user_root(engine_root=engine_root)
        external = is_external_user_repo(engine_root=engine_root)
        return _build_user_layout(engine_root, u_root, external)

    # 1. `ws` è direttamente un user repo (`.backoffice-user.json` o `manutentore/`/`procedure/`/`config/`).
    if _is_direct_user_root(ws):
        return _build_user_layout(engine_root, ws, True)

    # 2. Layout legacy isolato nei test (`Manutentore/` senza `utente/`, `Procedure/` o pin workspace).
    if (
        (ws / "Manutentore").is_dir()
        and not (ws / "utente").is_dir()
        and not (ws / "Procedure").is_dir()
        and not (ws / ".backoffice_workspace.json").is_file()
    ):
        man_dir = ws / "Manutentore"
        return {
            "engine_ws": ws,
            "user_root": None,
            "is_external": False,
            "has_user_layout": False,
            "manutentore_dir": man_dir,
            "procedure_dir": ws / "Procedure",
            "pending_signals_file": man_dir / "SEGNALAZIONI_PENDENTI.json",
            "indice_utente_md": ws / "utente" / "procedure" / "INDICE_UTENTE.md",
            "manutentore_display": "Manutentore",
            "indice_utente_display": "utente/procedure/INDICE_UTENTE.md",
        }

    # 3. Repo sorella `back-office-utente*` / `.backoffice-user.json` / `BACKOFFICE_USER_DIR` / pin.
    if is_external_user_repo(engine_root=ws):
        u_root = get_user_root(engine_root=ws)
        return _build_user_layout(ws, u_root, True)

    # 4. Monorepo test (`utente/` o `Procedure/` presenti).
    if (ws / "utente").is_dir() or (ws / "Procedure").is_dir():
        u_root = get_user_root(engine_root=ws)
        external = is_external_user_repo(engine_root=ws)
        return _build_user_layout(ws, u_root, external)

    # 5. Fallback legacy `ws / "Manutentore"` se nessun altro layout è presente.
    man_dir = ws / "Manutentore"
    return {
        "engine_ws": ws,
        "user_root": None,
        "is_external": False,
        "has_user_layout": False,
        "manutentore_dir": man_dir,
        "procedure_dir": ws / "Procedure",
        "pending_signals_file": man_dir / "SEGNALAZIONI_PENDENTI.json",
        "indice_utente_md": ws / "utente" / "procedure" / "INDICE_UTENTE.md",
        "manutentore_display": "Manutentore",
        "indice_utente_display": "utente/procedure/INDICE_UTENTE.md",
    }


def load_config(config_path: Optional[Path] = None, workspace_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Carica la configurazione del modulo o restituisce i default."""
    cfg = dict(DEFAULT_CONFIG)
    target = None
    if config_path and Path(config_path).is_file():
        target = Path(config_path)
    else:
        # Cerca config.json nella cartella dello script
        local_cfg = Path(__file__).resolve().parent / "config.json"
        if local_cfg.is_file():
            target = local_cfg
        elif workspace_dir:
            ws_sys_cfg = Path(workspace_dir) / "Procedure" / "_sistema" / "SYS-004-potenziamento-e-manutenzione-log" / "config.json"
            ws_cfg = Path(workspace_dir) / "Procedure" / "potenziamento-e-manutenzione-log" / "config.json"
            target = ws_sys_cfg if ws_sys_cfg.is_file() else (ws_cfg if ws_cfg.is_file() else None)
    if target and target.is_file():
        try:
            with open(target, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg.update(loaded)
        except Exception:
            pass
    return cfg


def parse_iso_datetime(dt_str: Optional[str]) -> Optional[datetime]:
    """Converte una stringa ISO 8601 in oggetto datetime."""
    if not dt_str:
        return None
    try:
        # Gestisce Z standard
        clean = dt_str.replace("Z", "+00:00")
        return datetime.fromisoformat(clean)
    except Exception:
        return None


def clean_text_for_clustering(text: str) -> List[str]:
    """Estrae token significativi per il raggruppamento semantico dei prompt."""
    text = text.lower()
    # Rimuove tag XML / HTML (es. <user_request>, </system_message>, etc.)
    text = re.sub(r'<[^>]+>', ' ', text)
    # Rimuove URL, percorsi, caratteri speciali
    text = re.sub(r'https?://\S+|file://\S+', ' ', text)
    text = re.sub(r'[^\w\s]', ' ', text)
    tokens = [t.strip() for t in text.split() if len(t.strip()) > 2]
    # Rimuove stop words e numeri puri
    filtered = [t for t in tokens if t not in ITALIAN_STOP_WORDS and not t.isdigit()]
    return filtered


def match_procedure(text: str, tool_names: List[str], tool_args: List[Dict[str, Any]]) -> List[str]:
    """Identifica se il testo o i tool calls corrispondono a procedure note."""
    matched = []
    text_lower = text.lower()
    
    # Controlla per ogni procedura nota
    for proc_id, meta in KNOWN_PROCEDURES.items():
        hit = False
        # Controllo ID diretto (es. PROC-001)
        if proc_id.lower() in text_lower or meta["slug"] in text_lower:
            hit = True
        else:
            # Controllo keywords
            for kw in meta["keywords"]:
                if kw in text_lower:
                    hit = True
                    break
        if not hit:
            # Controllo script nei tool_args
            for arg in tool_args:
                arg_str = json.dumps(arg, ensure_ascii=False).lower()
                for sc in meta["scripts"]:
                    if sc.lower() in arg_str:
                        hit = True
                        break
                if hit:
                    break
        if hit and proc_id not in matched:
            matched.append(proc_id)
    return matched


def parse_session(session_dir: Path, config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Analizza il file transcript.jsonl di una singola sessione."""
    log_file = session_dir / ".system_generated" / "logs" / "transcript.jsonl"
    if not log_file.is_file():
        return None

    records: List[Dict[str, Any]] = []
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return None

    if not records:
        return None

    session_id = session_dir.name
    first_dt = parse_iso_datetime(records[0].get("created_at"))
    last_dt = parse_iso_datetime(records[-1].get("created_at"))
    duration_sec = 0.0
    if first_dt and last_dt:
        duration_sec = max(0.0, (last_dt - first_dt).total_seconds())

    user_prompts: List[str] = []
    total_tokens = {"input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0, "total": 0}
    file_reads: Counter = Counter()
    command_failures: List[Dict[str, Any]] = []
    executed_commands: List[str] = []
    tool_calls_all: List[Dict[str, Any]] = []
    tool_args_all: List[Dict[str, Any]] = []
    turns_count = 0
    raw_text_corpus: List[str] = []

    # Soglia per file riletti da config
    max_file_reads = config.get("max_file_reads_threshold", 2)

    for i, rec in enumerate(records):
        source = rec.get("source", "")
        rec_type = rec.get("type", "")
        content = rec.get("content", "") or ""
        raw_text_corpus.append(str(content))

        # Rilevamento prompt utente
        if source == "USER_EXPLICIT" or rec_type == "USER_INPUT":
            if content and content.strip():
                user_prompts.append(content.strip())

        # Rilevamento turni e token
        if rec_type == "PLANNER_RESPONSE":
            turns_count += 1
            it = rec.get("input_tokens") or 0
            ct = rec.get("cache_read_tokens") or 0
            ot = rec.get("output_tokens") or 0
            total_tokens["input_tokens"] += it
            total_tokens["cache_read_tokens"] += ct
            total_tokens["output_tokens"] += ot
            total_tokens["total"] += (it + ct + ot)

            # Estrazione tool calls
            tcalls = rec.get("tool_calls") or []
            for tc in tcalls:
                tname = tc.get("name", "")
                targs = tc.get("args") or {}
                tool_calls_all.append(tc)
                tool_args_all.append(targs)

                # Lettura file
                if tname in ("read_file", "view_file"):
                    p = targs.get("Path") or targs.get("path")
                    if p:
                        # Normalizza percorso
                        norm_p = str(p).replace("\\", "/").strip('"').strip("'")
                        file_reads[norm_p] += 1

                # Esecuzione comando
                if tname == "run_command":
                    cmd = targs.get("CommandLine", "")
                    executed_commands.append(cmd)

        # Rilevamento errori / fallimenti nei comandi (GENERIC o status ERROR)
        if rec.get("status") == "ERROR":
            command_failures.append({
                "step_index": rec.get("step_index", i),
                "error": content[:200]
            })
        elif rec_type == "GENERIC":
            content_str = str(content)
            # Controllo exit code != 0
            if "Command exited with code" in content_str:
                m = re.search(r"Command exited with code\s+([1-9]\d*)", content_str)
                if m:
                    command_failures.append({
                        "step_index": rec.get("step_index", i),
                        "exit_code": int(m.group(1)),
                        "snippet": content_str[:250].strip()
                    })
            elif "ParameterBindingException" in content_str or "Traceback (most recent call last)" in content_str:
                command_failures.append({
                    "step_index": rec.get("step_index", i),
                    "exit_code": 1,
                    "snippet": content_str[:250].strip()
                })

    # File riletti anomali (più della soglia consentita)
    anomalous_reads = {f: c for f, c in file_reads.items() if c > max_file_reads}

    # Catene di tool vs script unico
    python_c_commands = [c for c in executed_commands if "python -c" in c.lower()]

    # Procedura associata
    combined_user_text = " \n ".join(user_prompts)
    detected_procs = match_procedure(combined_user_text, [tc.get("name", "") for tc in tool_calls_all], tool_args_all)

    # Identificazione se la sessione era chiaramente sviluppo/dev dell'engine
    user_words = set(clean_text_for_clustering(combined_user_text))
    is_dev = bool(user_words.intersection(DEV_KEYWORDS))

    return {
        "session_id": session_id,
        "session_dir": str(session_dir),
        "first_dt": first_dt.isoformat() if first_dt else None,
        "last_dt": last_dt.isoformat() if last_dt else None,
        "duration_seconds": duration_sec,
        "turns_count": turns_count,
        "tokens": total_tokens,
        "user_prompts": user_prompts,
        "file_reads_count": dict(file_reads),
        "anomalous_file_reads": anomalous_reads,
        "command_failures": command_failures,
        "executed_commands_count": len(executed_commands),
        "python_c_commands": python_c_commands,
        "detected_procedures": detected_procs,
        "is_dev_task": is_dev
    }


def scan_sessions(
    limit: int = 30,
    brain_dir: Optional[str] = None,
    workspace_filter: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Scansiona le sessioni recenti in brain_dir e restituisce le metriche analitiche."""
    if not config:
        config = load_config()

    bpath_str = brain_dir or config.get("brain_directory") or DEFAULT_CONFIG["brain_directory"]
    bpath = Path(bpath_str).expanduser()
    if not bpath.is_dir():
        return []

    # Cerca tutte le sottocartelle con transcript.jsonl
    session_dirs: List[Tuple[float, Path]] = []
    try:
        for entry in bpath.iterdir():
            if entry.is_dir():
                log_file = entry / ".system_generated" / "logs" / "transcript.jsonl"
                if log_file.is_file():
                    try:
                        mtime = log_file.stat().st_mtime
                        session_dirs.append((mtime, entry))
                    except Exception:
                        pass
    except Exception:
        pass

    # Ordina per mtime decrescente (più recenti prima)
    session_dirs.sort(key=lambda x: x[0], reverse=True)
    target_dirs = [d for _, d in session_dirs[:limit]]

    results: List[Dict[str, Any]] = []
    for sdir in target_dirs:
        parsed = parse_session(sdir, config)
        if parsed:
            results.append(parsed)

    return results


def analyze_existing_procedures(sessions: List[Dict[str, Any]], config: Dict[str, Any]) -> Dict[str, Any]:
    """Raggruppa le metriche per le procedure note eseguite."""
    max_turns_thresh = config.get("max_turns_threshold", 6)
    proc_stats: Dict[str, Any] = {}

    for proc_id, meta in KNOWN_PROCEDURES.items():
        proc_stats[proc_id] = {
            "proc_id": proc_id,
            "title": meta["title"],
            "slug": meta["slug"],
            "runs_count": 0,
            "total_duration_sec": 0.0,
            "durations": [],
            "turns": [],
            "tokens": {"input": 0, "cache": 0, "output": 0, "total": 0},
            "anomalous_file_reads": Counter(),
            "command_failures": [],
            "excessive_turns_sessions": [],
            "python_c_commands_count": 0
        }

    for s in sessions:
        procs = s.get("detected_procedures") or []
        for pid in procs:
            if pid in proc_stats:
                st = proc_stats[pid]
                st["runs_count"] += 1
                dur = s.get("duration_seconds", 0.0)
                st["total_duration_sec"] += dur
                st["durations"].append(dur)
                turns = s.get("turns_count", 0)
                st["turns"].append(turns)
                if turns > max_turns_thresh:
                    st["excessive_turns_sessions"].append({
                        "session_id": s["session_id"],
                        "turns": turns
                    })
                # Token
                tok = s.get("tokens", {})
                st["tokens"]["input"] += tok.get("input_tokens", 0)
                st["tokens"]["cache"] += tok.get("cache_read_tokens", 0)
                st["tokens"]["output"] += tok.get("output_tokens", 0)
                st["tokens"]["total"] += tok.get("total", 0)

                # Anomalous reads
                for fpath, cnt in s.get("anomalous_file_reads", {}).items():
                    st["anomalous_file_reads"][fpath] += cnt

                # Failures
                for fail in s.get("command_failures", []):
                    st["command_failures"].append({
                        "session_id": s["session_id"],
                        "detail": fail
                    })

                st["python_c_commands_count"] += len(s.get("python_c_commands", []))

    # Calcola medie
    for pid, st in proc_stats.items():
        cnt = st["runs_count"]
        if cnt > 0:
            st["avg_duration_sec"] = round(sum(st["durations"]) / cnt, 1)
            st["max_duration_sec"] = round(max(st["durations"]), 1)
            st["avg_turns"] = round(sum(st["turns"]) / cnt, 1)
            st["avg_tokens"] = round(st["tokens"]["total"] / cnt)
        else:
            st["avg_duration_sec"] = 0.0
            st["max_duration_sec"] = 0.0
            st["avg_turns"] = 0.0
            st["avg_tokens"] = 0

    return proc_stats


def cluster_repetitive_tasks(sessions: List[Dict[str, Any]], config: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Identifica cluster di task ripetuti dall'utente non coperti da procedure standard."""
    min_cluster_size = config.get("repetition_cluster_threshold", 2)
    candidate_prompts: List[Dict[str, Any]] = []

    for s in sessions:
        # Se ha già una procedura censita o è un task di dev engine, escludi
        if s.get("detected_procedures") or s.get("is_dev_task"):
            continue

        for p in s.get("user_prompts", []):
            clean_tokens = clean_text_for_clustering(p)
            if len(clean_tokens) >= 2:
                candidate_prompts.append({
                    "session_id": s["session_id"],
                    "raw_prompt": p,
                    "tokens": set(clean_tokens),
                    "duration_sec": s.get("duration_seconds", 0.0),
                    "tokens_used": s.get("tokens", {}).get("total", 0)
                })

    if not candidate_prompts:
        return []

    # Clustering euristico su similarità Jaccard / token overlap
    clusters: List[Dict[str, Any]] = []
    used_indices = set()

    for i in range(len(candidate_prompts)):
        if i in used_indices:
            continue
        current_item = candidate_prompts[i]
        current_cluster = [current_item]
        used_indices.add(i)

        for j in range(i + 1, len(candidate_prompts)):
            if j in used_indices:
                continue
            other_item = candidate_prompts[j]
            inter = len(current_item["tokens"].intersection(other_item["tokens"]))
            union = len(current_item["tokens"].union(other_item["tokens"]))
            similarity = inter / union if union > 0 else 0.0

            if similarity >= 0.35 or inter >= 3:
                current_cluster.append(other_item)
                used_indices.add(j)

        if len(current_cluster) >= min_cluster_size:
            # Calcolo metriche del cluster
            all_tokens: Counter = Counter()
            total_dur = 0.0
            total_toks = 0
            prompts_list = []
            for item in current_cluster:
                all_tokens.update(item["tokens"])
                total_dur += item["duration_sec"]
                total_toks += item["tokens_used"]
                prompts_list.append(item["raw_prompt"])

            top_keywords = [kw for kw, _ in all_tokens.most_common(4)]
            cluster_title = " ".join(top_keywords).capitalize()

            # Stima ore risparmiabili: tra 5.0 e 20.0 ore/mese o proporzionale
            hours_saved = round(max(5.0, len(current_cluster) * 2.5), 1)
            # Stima token risparmiabili: ~85% dei token consumati
            tokens_saved = int(total_toks * 0.85) if total_toks > 0 else 35000

            clusters.append({
                "title": f"Procedura per {cluster_title}",
                "keywords": top_keywords,
                "occurrences": len(current_cluster),
                "total_duration_sec": total_dur,
                "estimated_hours_saved": hours_saved,
                "estimated_tokens_saved": tokens_saved,
                "example_prompts": prompts_list[:3]
            })

    # Ordina per numero di occorrenze decrescente
    clusters.sort(key=lambda x: x["occurrences"], reverse=True)
    return clusters


def detect_trigger_lexical_drift(sessions: List[Dict[str, Any]], workspace_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Rileva se gli utenti hanno formulato prompt per procedure note usando nuovi sinonimi."""
    layout = resolve_workspace_layout(workspace_dir)
    indice_sys_path = str(layout["engine_ws"] / "Procedure" / "INDICE.md")
    indice_utente_path = str(layout["indice_utente_md"])
    indice_utente_display = layout["indice_utente_display"]

    drift_proposals: List[Dict[str, Any]] = []

    for s in sessions:
        procs = s.get("detected_procedures", [])
        if not procs:
            continue
        prompts = s.get("user_prompts", [])
        for pid in procs:
            meta = KNOWN_PROCEDURES.get(pid)
            if not meta:
                continue
            known_kws = set(meta["keywords"])
            for pr in prompts:
                clean_toks = clean_text_for_clustering(pr)
                # Cerca parole non presenti nei trigger ufficiali ma presenti nel prompt
                for tok in clean_toks:
                    if tok not in known_kws and len(tok) >= 5:
                        drift_proposals.append({
                            "proc_id": pid,
                            "proc_title": meta["title"],
                            "prompt": pr,
                            "suggested_trigger": tok
                        })

    # Raggruppa per (proc_id, suggested_trigger)
    grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for d in drift_proposals:
        k = (d["proc_id"], d["suggested_trigger"])
        if k not in grouped:
            is_sys = str(d["proc_id"]).startswith("SYS-")
            grouped[k] = {
                "proc_id": d["proc_id"],
                "proc_title": d["proc_title"],
                "suggested_trigger": d["suggested_trigger"],
                "target_indice": "Procedure/INDICE.md" if is_sys else indice_utente_display,
                "target_indice_path": indice_sys_path if is_sys else indice_utente_path,
                "occurrences": 0,
                "example_prompts": []
            }
        grouped[k]["occurrences"] += 1
        if len(grouped[k]["example_prompts"]) < 2:
            grouped[k]["example_prompts"].append(d["prompt"])

    res = list(grouped.values())
    res.sort(key=lambda x: x["occurrences"], reverse=True)
    return res


def resolve_pending_signals_path(ws: Optional[Path], for_write: bool = False) -> Path:
    """Risolve il percorso di SEGNALAZIONI_PENDENTI.json supportando Dual-Repo Fratelli, utente/ e legacy."""
    _ = for_write  # Mantenuto per retrocompatibilità firma
    layout = resolve_workspace_layout(ws)
    return layout["pending_signals_file"]


def get_pending_signals(filepath: Optional[Path] = None, workspace_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Legge le segnalazioni pendenti dal file SEGNALAZIONI_PENDENTI.json."""
    ws = workspace_dir or get_default_workspace()
    target = filepath or resolve_pending_signals_path(ws, for_write=False)
    if not target.is_file():
        return []
    try:
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
    except Exception:
        pass
    return []


def add_pending_signal(signal_dict: Dict[str, Any], filepath: Optional[Path] = None, workspace_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Aggiunge una nuova segnalazione pendente a SEGNALAZIONI_PENDENTI.json."""
    ws = workspace_dir or get_default_workspace()
    target = filepath or resolve_pending_signals_path(ws, for_write=True)
    target.parent.mkdir(parents=True, exist_ok=True)

    signals = get_pending_signals(target, ws)
    
    # Genera ID progressivo giornaliero se mancante
    now = datetime.now()
    date_str = now.strftime("%Y%m%d")
    if not signal_dict.get("id"):
        count_today = sum(1 for s in signals if s.get("id", "").startswith(f"SIG-{date_str}-"))
        signal_dict["id"] = f"SIG-{date_str}-{count_today + 1:02d}"

    if not signal_dict.get("timestamp"):
        signal_dict["timestamp"] = now.isoformat()
    if not signal_dict.get("status"):
        signal_dict["status"] = "pending"

    # Campi default conformi al ciclo manutentore
    defaults = {
        "title": "Nuova segnalazione",
        "category": "Nuova Procedura",
        "desc": "",
        "prompt": "",
        "slow_steps": "Analisi manuale ripetuta",
        "empty_calls": "Nessuna chiamata a vuoto registrata",
        "edge_cases": "",
        "hours_saved": 15.0,
        "tokens_saved": 40000,
        "context": "PMI Back-Office"
    }
    for k, v in defaults.items():
        if k not in signal_dict:
            signal_dict[k] = v

    signals.append(signal_dict)
    with open(target, "w", encoding="utf-8") as f:
        json.dump(signals, f, indent=2, ensure_ascii=False)

    return signal_dict


def export_signal_to_case_payload(signal_id_or_dict: Any, filepath: Optional[Path] = None, workspace_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Trasforma una segnalazione pendente nel payload pronto per tools/manutentore_telemetry.py create_case."""
    ws = workspace_dir or get_default_workspace()
    signal = None
    if isinstance(signal_id_or_dict, dict):
        signal = signal_id_or_dict
    elif isinstance(signal_id_or_dict, str):
        signals = get_pending_signals(filepath, ws)
        for s in signals:
            if s.get("id") == signal_id_or_dict:
                signal = s
                break

    if not signal:
        return None

    return {
        "title": signal.get("title", "Segnalazione"),
        "desc": signal.get("desc", ""),
        "category": signal.get("category", "Nuova Procedura"),
        "prompt": signal.get("prompt", ""),
        "slow_steps": signal.get("slow_steps", ""),
        "empty_calls": signal.get("empty_calls", ""),
        "edge_cases": signal.get("edge_cases", ""),
        "hours_saved": float(signal.get("hours_saved", 15.0)),
        "tokens_saved": int(signal.get("tokens_saved", 40000)),
        "context": signal.get("context", "PMI Back-Office")
    }


def generate_report(
    sessions: List[Dict[str, Any]],
    proc_stats: Dict[str, Any],
    repetitive_clusters: List[Dict[str, Any]],
    drift_proposals: List[Dict[str, Any]],
    pending_signals: List[Dict[str, Any]],
    workspace_dir: Optional[Path] = None,
) -> str:
    """Genera il report analitico a 2 sezioni per il Manutentore Tecnico."""
    layout = resolve_workspace_layout(workspace_dir)
    lines: List[str] = []

    # Intestazione
    lines.append("# 🛠️ AUDIT & DIAGNOSTICA LOG ANTIGRAVITY (SYS-004)")
    lines.append(f"> **Sessioni analizzate**: {len(sessions)} | **Data Generazione**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # SEZIONE 1: Sintesi Esecutiva Manutentore
    lines.append("## 📋 SEZIONE 1: SINTESI ESECUTIVA MANUTENTORE")
    lines.append("")

    # 1.1 Segnalazioni Pendenti
    lines.append("### 📌 1.1 Segnalazioni Silenti Pendenti (`SEGNALAZIONI_PENDENTI.json`)")
    if pending_signals:
        lines.append("| ID Segnalazione | Data | Titolo / Richiesta | Categoria | Ore Risparmiabili | Azione Consigliata |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for s in pending_signals:
            sig_id = s.get("id", "SIG-???")
            s_date = s.get("timestamp", "")[:10]
            s_title = s.get("title", "")
            s_cat = s.get("category", "Nuova Procedura")
            s_hrs = s.get("hours_saved", 15.0)
            lines.append(f"| `{sig_id}` | {s_date} | {s_title} | {s_cat} | ~{s_hrs}h/mese | Convertire in caso via `create-case` |")
    else:
        lines.append("*Nessuna segnalazione pendente in `SEGNALAZIONI_PENDENTI.json`. Il registro è pulito.*")
    lines.append("")

    # 1.2 Candidati a Nuova Procedura
    lines.append("### 💡 1.2 Compiti Ripetitivi Senza Procedura (Candidati Nuove PROC-xxx)")
    if repetitive_clusters:
        lines.append("| Candidato Procedura | Frequenza | Ore Stimate / Mese | Token Risparmiabili | Esempio Prompt Utente |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for c in repetitive_clusters:
            ex_prompt = c["example_prompts"][0][:60] + "..." if c["example_prompts"] else "-"
            lines.append(f"| **{c['title']}** | {c['occurrences']} volte | ~{c['estimated_hours_saved']}h | -{c['estimated_tokens_saved']:,} | *\"{ex_prompt}\"* |")
    else:
        lines.append("*Nessun cluster di compiti ripetitivi non censiti riscontrato nelle sessioni esaminate.*")
    lines.append("")

    # 1.3 Raccomandazioni Immediate
    lines.append("### 🎯 1.3 Raccomandazioni Immediate di Intervento")
    recommendations = []
    if pending_signals:
        recommendations.append(
            f"Promuovere le {len(pending_signals)} segnalazioni pendenti a casi formali in `{layout['manutentore_display']}/` usando `manutentore_telemetry.py create-case`."
        )
    if repetitive_clusters:
        recommendations.append(f"Istituire una nuova procedura standard per: '{repetitive_clusters[0]['title']}'.")

    # Controlla se ci sono anomalie nelle procedure esistenti
    anomalous_procs = [pid for pid, st in proc_stats.items() if st["runs_count"] > 0 and (st["anomalous_file_reads"] or st["command_failures"] or st["excessive_turns_sessions"])]
    if anomalous_procs:
        recommendations.append(f"Risolvere i bottleneck tecnici sulle procedure esistenti: {', '.join(anomalous_procs)} (vedi Sezione 2).")

    if not recommendations:
        recommendations.append("Tutte le procedure e i log sono ottimali. Nessun intervento correttivo urgente richiesto.")

    for i, rec in enumerate(recommendations, 1):
        lines.append(f"{i}. {rec}")

    lines.append("")
    lines.append("---")
    lines.append("")

    # SEZIONE 2: Diagnostica Bottleneck Procedure Attive
    lines.append("## 🔍 SEZIONE 2: DIAGNOSTICA BOTTLENECK PROCEDURE ATTIVE")
    lines.append("")

    # Tabella riassuntiva procedure
    active_procs = {pid: st for pid, st in proc_stats.items() if st["runs_count"] > 0}
    if active_procs:
        lines.append("### 📊 2.1 Efficienza Procedure Eseguite")
        lines.append("| Procedura | Esecuzioni | Durata Media | Turni Medi | Token Medi | Riletture Anomale | Errori Comandi |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for pid, st in active_procs.items():
            anom_reads = sum(st["anomalous_file_reads"].values())
            errs = len(st["command_failures"])
            lines.append(f"| `{pid}` ({st['slug']}) | {st['runs_count']} | {st['avg_duration_sec']}s | {st['avg_turns']} | {st['avg_tokens']:,} | {anom_reads} | {errs} |")
        lines.append("")

        # Dettaglio anomalie
        lines.append("### ⚠️ 2.2 Dettaglio Anomalie e Chiamate a Vuoto")
        for pid, st in active_procs.items():
            has_issues = False
            lines.append(f"#### Procedura `{pid}` — {st['title']}")
            
            # File riletti
            if st["anomalous_file_reads"]:
                has_issues = True
                lines.append("- **File riletti ripetutamente (>= 3 volte nella stessa sessione)**:")
                for fpath, cnt in st["anomalous_file_reads"].most_common(5):
                    lines.append(f"  * `{fpath}`: letto **{cnt}** volte")
            
            # Comandi falliti
            if st["command_failures"]:
                has_issues = True
                lines.append(f"- **Comandi shell falliti ({len(st['command_failures'])} occorrenze)**:")
                for fail in st["command_failures"][:3]:
                    detail = fail.get("detail", {})
                    snip = detail.get("snippet") or detail.get("error") or "Errore sconosciuto"
                    lines.append(f"  * [Step {detail.get('step_index')}] {snip[:120]}")

            # Turni eccessivi
            if st["excessive_turns_sessions"]:
                has_issues = True
                lines.append(f"- **Sessioni con turni superiori alla soglia ({len(st['excessive_turns_sessions'])} volte)**:")
                for s_turn in st["excessive_turns_sessions"][:3]:
                    lines.append(f"  * Sessione `{s_turn['session_id'][:8]}...`: {s_turn['turns']} turni")

            if not has_issues:
                lines.append("- *Nessun bottleneck rilevato. Esecuzione fluida e deterministica.*")
            lines.append("")
    else:
        lines.append("*Nessuna procedura formalizzata eseguita nelle sessioni recenti analizzate.*")
        lines.append("")

    # 2.3 Deriva Lessicale Trigger
    lines.append("### 🔤 2.3 Deriva Lessicale dei Trigger (Nuovi Sinonimi Rilevati)")
    if drift_proposals:
        lines.append("| Procedura | Sinonimo / Parola Utente | Frequenza | Esempio Prompt Rilevato | Proposta di Azione |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for d in drift_proposals[:5]:
            ex = d["example_prompts"][0][:50] + "..." if d["example_prompts"] else "-"
            default_target = (
                "Procedure/INDICE.md"
                if str(d["proc_id"]).startswith("SYS-")
                else layout["indice_utente_display"]
            )
            indice_target = d.get("target_indice") or default_target
            lines.append(f"| `{d['proc_id']}` | **`{d['suggested_trigger']}`** | {d['occurrences']} | *\"{ex}\"* | Aggiungere a `{indice_target}` |")
    else:
        lines.append(
            f"*Nessuna deriva lessicale rilevata. I trigger censiti in `Procedure/INDICE.md` e `{layout['indice_utente_display']}` coprono accuratamente le richieste utente.*"
        )
    lines.append("")

    return "\n".join(lines)


def run_audit(
    limit: int = 30,
    brain_dir: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
    config_path: Optional[Path] = None
) -> Dict[str, Any]:
    """Funzione ad alto livello per eseguire l'intero audit e restituire il pacchetto dati."""
    ws = workspace_dir or get_default_workspace()
    layout = resolve_workspace_layout(ws)
    cfg = load_config(config_path, ws)
    sessions = scan_sessions(limit=limit, brain_dir=brain_dir, config=cfg)
    proc_stats = analyze_existing_procedures(sessions, cfg)
    clusters = cluster_repetitive_tasks(sessions, cfg)
    drift = detect_trigger_lexical_drift(sessions, ws)
    pending = get_pending_signals(None, ws)

    report_md = generate_report(sessions, proc_stats, clusters, drift, pending, workspace_dir=ws)

    return {
        "timestamp": datetime.now().isoformat(),
        "sessions_analyzed": len(sessions),
        "pending_signals_path": str(layout["pending_signals_file"]),
        "indice_utente_path": str(layout["indice_utente_md"]),
        "proc_stats": proc_stats,
        "repetitive_clusters": clusters,
        "trigger_drift": drift,
        "pending_signals": pending,
        "markdown_report": report_md
    }


def main():
    parser = argparse.ArgumentParser(
        description="SYS-004: Analizzatore Log Antigravity, Ottimizzazione Procedure e Telemetria Manutentore"
    )
    parser.add_argument("--scan", type=int, default=30, help="Numero massimo di sessioni da scansionare (default: 30)")
    parser.add_argument("--brain-dir", help="Percorso della directory brain")
    parser.add_argument("--workspace", help="Percorso del workspace")
    parser.add_argument("--config", help="Percorso alternativo di config.json")
    parser.add_argument("--pending", action="store_true", help="Visualizza solo le segnalazioni pendenti")
    parser.add_argument("--add-pending", action="store_true", help="Aggiunge una segnalazione pendente")
    parser.add_argument("--title", help="Titolo della segnalazione (per --add-pending)")
    parser.add_argument("--desc", help="Descrizione della segnalazione (per --add-pending)")
    parser.add_argument("--prompt", help="Prompt utente (per --add-pending)")
    parser.add_argument("--category", default="Nuova Procedura", help="Categoria segnalazione")
    parser.add_argument("--export-case", help="Esporta una segnalazione pendente come payload create-case")
    parser.add_argument("--json", action="store_true", help="Output in formato JSON")
    parser.add_argument("--report", action="store_true", help="Stampa il report completo a 2 sezioni")

    args = parser.parse_args()
    ws_path = Path(args.workspace).resolve() if args.workspace else get_default_workspace()
    cfg_path = Path(args.config).resolve() if args.config else None

    # 1. Visualizzazione o esportazione segnalazioni pendenti
    if args.pending:
        pending = get_pending_signals(workspace_dir=ws_path)
        if args.json:
            print(json.dumps(pending, indent=2, ensure_ascii=False))
        else:
            print(f"[SEGNALAZIONI PENDENTI] Totale: {len(pending)}")
            for s in pending:
                print(f" - [{s.get('id')}] {s.get('title')} (~{s.get('hours_saved', 0)}h/mese)")
        return

    # 2. Aggiunta segnalazione pendente
    if args.add_pending:
        if not args.title:
            print("[ERRORE] Il parametro --title è obbligatorio per --add-pending", file=sys.stderr)
            sys.exit(1)
        sig = add_pending_signal({
            "title": args.title,
            "desc": args.desc or "",
            "prompt": args.prompt or "",
            "category": args.category
        }, workspace_dir=ws_path)
        if args.json:
            print(json.dumps(sig, indent=2, ensure_ascii=False))
        else:
            pending_path = resolve_pending_signals_path(ws_path, for_write=True)
            try:
                disp_path = pending_path.relative_to(ws_path)
            except ValueError:
                disp_path = pending_path
            print(f"[OK] Segnalazione aggiunta con ID: {sig['id']}")
            print(f"     File: {disp_path}")
        return

    # 3. Esportazione verso create-case
    if args.export_case:
        payload = export_signal_to_case_payload(args.export_case, workspace_dir=ws_path)
        if not payload:
            print(f"[ERRORE] Segnalazione {args.export_case} non trovata.", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    # 4. Scansione / Report standard
    results = run_audit(
        limit=args.scan,
        brain_dir=args.brain_dir,
        workspace_dir=ws_path,
        config_path=cfg_path
    )

    if args.json:
        # Rimuove il report markdown dall'output JSON puro se non necessario o lo include
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        print(results["markdown_report"])


if __name__ == "__main__":
    main()
