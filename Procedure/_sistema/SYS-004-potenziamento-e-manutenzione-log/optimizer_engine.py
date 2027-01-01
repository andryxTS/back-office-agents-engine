#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py
-------------------------------------------------------------------------------
Motore deterministico v2.0 per l'Ottimizzazione Generale & Telemetria Privacy-First:
- Scansione incrementale dei log `transcript.jsonl` con cursore persistente
  (`<USER_ROOT>/runtime/optimizer_state.json`).
- Discovery dinamica di Skills (`Skills/*.md`, `.agents/skills/*/SKILL.md`),
  Procedure (`SYS-*`, `PROC-*`, `APROC-*`) e Tool (`tools/**/*.py|mjs|cjs`).
- Calcolo `friction_score`, classificazione in 3 bucket (priorità Engine) ed
  estrazione stralci mirati pseudoanonimizzati (`PseudoAnonymizer`) che rimuovono
  PII/nomi/segreti preservando integralmente comandi, flag, sintassi ed errori.
- Impacchettamento, Privacy Audit Gate, upload al Drop-Box Cloudflare Worker
  (`POST /api/proposals/upload` con `X-Proposal-Key`) e trigger locale per Remote Support.

100% Python stdlib, UTF-8 safe su Windows.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter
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

_PROC_DIR = Path(__file__).resolve().parent
_ENGINE_ROOT_DEFAULT = _PROC_DIR.parent.parent.parent
for _p in (str(_ENGINE_ROOT_DEFAULT), str(_ENGINE_ROOT_DEFAULT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import workspace_paths  # noqa: E402

OPTIMIZER_MARKER = "[SYS-004_OPTIMIZER]"
AUTO_OPTIMIZER_MARKER = "[AUTO_OPTIMIZER]"
DEFAULT_RELAY_URL = "https://backoffice-remote-support.sgaia.workers.dev"

YELLOW_PATH_PREFIXES = (
    "installer/",
    "remote_support_worker/",
)
YELLOW_EXACT_PATHS = frozenset({
    "AGENTS.md",
    "tools/engine_auto_update.py",
    "tools/credentials_manager.py",
    "Installa_BackOffice.cmd",
})

DEFAULT_CONFIG: Dict[str, Any] = {
    "schema_version": "2.0",
    "brain_directory": "~/.gemini/antigravity/brain",
    "max_file_reads_threshold": 2,
    "max_turns_threshold": 6,
    "command_failure_alert": True,
    "repetition_cluster_threshold": 2,
    "default_scan_limit": 40,
    "min_actionable_friction": 5,
    "large_patch_max_added_lines": 150,
    "large_patch_max_total_lines": 200,
    "max_excerpt_steps": 24,
    "max_bundle_bytes": 1500000,
    "relay_url": DEFAULT_RELAY_URL,
    "pending_notes_file": "manutentore/SEGNALAZIONI_PENDENTI.json",
    "pending_notes_fallback": "utente/manutentore/SEGNALAZIONI_PENDENTI.json",
}

SERVICE_MARKERS = (
    "[MEMORY_DIGEST]",
    "[AUTO_PROC_BUILDER]",
    "[SYS-004_OPTIMIZER]",
    "[AUTO_OPTIMIZER]",
    "[DOUBTFUL_TRIAGE]",
)

DEV_KEYWORDS = {
    "git", "commit", "push", "pull", "refactor", "pytest", "unittest",
    "subagent", "regista", "orchestratore", "boundary rule", "harness",
    "wrangler", "durable object",
    "manutentore", "remote support", "mcp", "sidecar",
}
PURE_DEV_KEYWORDS = DEV_KEYWORDS - {"manutentore"}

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
    in_engine = (engine_root_norm and (nmf == engine_root_norm or nmf.startswith(engine_root_norm + "/"))) or "/back-office-agents-suite/" in nmf
    if not in_engine:
        return False
    return not _is_user_work_document(nmf)

USER_CORRECTION_PATTERNS = (
    r"\bno[\s,]+(?:intendevo|non così|sbagliato|aspetta|ferma)\b",
    r"\bhai sbagliato\b",
    r"\bnon è quello\b",
    r"\briprova\b",
    r"\bnon funziona\b",
)

TEXT_EXTENSIONS = {
    ".md", ".txt", ".json", ".diff", ".patch", ".py", ".mjs", ".cjs", ".js",
    ".ts", ".ps1", ".toml", ".yaml", ".yml", ".csv", ".html", ".css", ".sql",
}

SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]+PRIVATE KEY-----"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{12,}\.[A-Za-z0-9_\-]{12,}\.[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"(?i)(\b(?:password|passwd|api[_\-]?key|secret[_\-]?key|drop[_\-]?key|maintainer[_\-]?key|bearer|token)\s*[:=]\s*['\"]?)([^\s'\",;\[\]\}]{5,})"),
)

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
IBAN_RE = re.compile(r"\bIT\d{2}[A-Z]\d{10}[A-Z0-9]{12}\b", re.IGNORECASE)
CF_RE = re.compile(r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?<!\w)(?:\+39[\s\-]?|0039[\s\-]?)?(?:3\d{2}[\s\-]?\d{3}[\s\-]?\d{3,4}|0\d{1,3}[\s\-]?\d{5,8})(?!\w)")
WIN_USER_PATH_RE = re.compile(r"([A-Za-z]:[/\\]Users[/\\])([^/\\:\s\"']+)", re.IGNORECASE)


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def load_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    target = config_path if (config_path and Path(config_path).is_file()) else (_PROC_DIR / "config.json")
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def _resolve_roots(
    engine_root: Optional[Path | str] = None,
    user_root: Optional[Path | str] = None,
) -> Tuple[Path, Path]:
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    usr = Path(user_root).expanduser().resolve() if user_root else workspace_paths.get_user_root(engine_root=eng)
    return eng, usr


def get_git_info(engine_root: Path) -> Dict[str, str]:
    info = {"commit": "", "branch": "", "source_main_commit": "", "release_published_at": ""}
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    for key, args in (("commit", ["rev-parse", "HEAD"]), ("branch", ["rev-parse", "--abbrev-ref", "HEAD"])):
        try:
            proc = subprocess.run(
                ["git", "-C", str(engine_root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=cflags,
                timeout=8,
                check=False,
            )
            if proc.returncode == 0:
                info[key] = (proc.stdout or "").strip()
        except Exception:
            pass
    meta_path = engine_root / ".engine_release_meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                info["source_main_commit"] = str(meta.get("source_main_commit") or "").strip()
                info["release_published_at"] = str(meta.get("published_at") or "").strip()
        except Exception:
            pass
    if not info["source_main_commit"] and info["branch"] == "main" and info["commit"]:
        info["source_main_commit"] = info["commit"]
    return info


def detect_environment_role(engine_root: Path, user_root: Path) -> Dict[str, Any]:
    """Rileva deterministicamente se siamo su PC Manutentore o PC Utente + Clean-Tree Guard."""
    eng = engine_root.expanduser().resolve()
    has_engine_markers = (
        (eng / "Manutentore").is_dir()
        and (eng / "Business_Plan_Agevolatore.md").is_file()
        and (eng / ".agents" / "plugins" / "remote-support").is_dir()
    )
    git_info = get_git_info(eng)
    branch = git_info.get("branch", "")
    commit = git_info.get("commit", "")
    on_main_branch = branch == "main"

    has_maintainer_key = bool(os.environ.get("REMOTE_SUPPORT_MAINTAINER_KEY", "").strip())
    if not has_maintainer_key:
        rs_cfg_path = Path.home() / ".backoffice_remote_support.json"
        if rs_cfg_path.is_file():
            try:
                rs = json.loads(rs_cfg_path.read_text(encoding="utf-8-sig"))
                has_maintainer_key = bool(str((rs or {}).get("maintainerKey") or "").strip())
            except Exception:
                pass

    dirty_files: List[str] = []
    clean_tracked_tree = True
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    if (eng / ".git").exists():
        try:
            st_proc = subprocess.run(
                ["git", "-C", str(eng), "status", "--porcelain", "--untracked-files=no"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=cflags,
                timeout=10,
                check=False,
            )
            if st_proc.returncode == 0:
                raw_lines = [ln for ln in (st_proc.stdout or "").splitlines() if ln.strip()]
                dirty_files = [ln[3:].strip().strip('"').replace("\\", "/") for ln in raw_lines[:20]]
                clean_tracked_tree = len(raw_lines) == 0
            else:
                clean_tracked_tree = False
        except Exception:
            clean_tracked_tree = False

    force_maint = os.environ.get("BACKOFFICE_MAINTAINER_MODE", "").strip() == "1"
    is_maintainer = bool((has_engine_markers and (on_main_branch or has_maintainer_key)) or force_maint)
    role = "maintainer" if is_maintainer else "client"
    can_auto_publish = bool(is_maintainer and on_main_branch and clean_tracked_tree)

    return {
        "role": role,
        "is_maintainer": is_maintainer,
        "has_engine_markers": has_engine_markers,
        "has_maintainer_key": has_maintainer_key,
        "branch": branch,
        "commit": commit,
        "on_main_branch": on_main_branch,
        "clean_tracked_tree": clean_tracked_tree,
        "dirty_tracked_count": len(dirty_files),
        "dirty_files": dirty_files,
        "can_auto_publish": can_auto_publish,
    }


def classify_target_paths(
    paths: Sequence[str],
    engine_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Classifica i target modificati in Corsia Verde (auto-publish) vs Corsia Gialla (richiede OK)."""
    green_paths: List[str] = []
    yellow_paths: List[str] = []
    reasons: List[str] = []
    seen: set[str] = set()

    for raw in paths:
        norm = str(raw or "").strip().replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        norm = norm.lstrip("/")
        if not norm or norm in seen:
            continue
        seen.add(norm)
        norm_low = norm.lower()

        is_yellow = False
        reason = ""
        if norm_low == "agents.md":
            is_yellow = True
            reason = "Modifica ad AGENTS.md (file centrale di regole): non viene toccato o sintetizzato in autonomia."
        elif norm_low == "tools/credentials_manager.py":
            is_yellow = True
            reason = "Modifica alla gestione credenziali e sicurezza (Vault)."
        elif norm_low == "tools/engine_auto_update.py":
            is_yellow = True
            reason = "Modifica al meccanismo di aggiornamento automatico della suite."
        elif norm_low == "installa_backoffice.cmd" or norm_low.startswith("installer/"):
            is_yellow = True
            reason = "Modifica alla procedura di installazione sui PC."
        elif norm_low.startswith("remote_support_worker/"):
            is_yellow = True
            reason = "Modifica al servizio cloud remoto (richiede verifica prima del rilascio)."
        elif norm in YELLOW_EXACT_PATHS or norm_low in {p.lower() for p in YELLOW_EXACT_PATHS}:
            is_yellow = True
            reason = f"{norm}: file protetto (richiede conferma)."
        elif any(norm_low.startswith(pref.lower()) for pref in YELLOW_PATH_PREFIXES):
            is_yellow = True
            reason = f"{norm}: area protetta (richiede conferma)."

        if is_yellow:
            yellow_paths.append(norm)
            reasons.append(reason)
        else:
            green_paths.append(norm)

    return {
        "ok": True,
        "lane": "yellow" if yellow_paths else "green",
        "green_paths": green_paths,
        "yellow_paths": yellow_paths,
        "reasons": reasons,
    }


def get_client_alias(user_root: Path, engine_root: Optional[Path] = None, override: Optional[str] = None) -> str:
    if override and str(override).strip():
        return re.sub(r"[^A-Za-z0-9._\-]", "-", str(override).strip())[:48]
    local_cfg = workspace_paths.load_local_machine_config(user_root=user_root, engine_root=engine_root)
    opt_cfg = local_cfg.get("optimizer") if isinstance(local_cfg.get("optimizer"), dict) else {}
    saved = str(opt_cfg.get("client_alias") or "").strip()
    if saved:
        return re.sub(r"[^A-Za-z0-9._\-]", "-", saved)[:48]
    digest = hashlib.sha256(str(user_root.resolve()).encode("utf-8")).hexdigest()[:8]
    return f"cli-{digest}"


# ---------------------------------------------------------------------------
# 1. Discovery Dinamica dell'Ecosistema (Skills, Procedure, Tools)
# ---------------------------------------------------------------------------

def discover_ecosystem(engine_root: Path, user_root: Path) -> Dict[str, Any]:
    skills: List[Dict[str, Any]] = []
    procedures: List[Dict[str, Any]] = []
    tools_list: List[str] = []

    # Skills Engine (`Skills/*.md` e `.agents/skills/*/SKILL.md`)
    skills_dir = engine_root / "Skills"
    if skills_dir.is_dir():
        for p in sorted(skills_dir.rglob("*.md")):
            rel = p.relative_to(engine_root).as_posix()
            skills.append({"name": p.stem, "rel_path": rel, "scope": "engine"})
    agents_skills = engine_root / ".agents" / "skills"
    if agents_skills.is_dir():
        for p in sorted(agents_skills.glob("*/SKILL.md")):
            rel = p.relative_to(engine_root).as_posix()
            skills.append({"name": p.parent.name, "rel_path": rel, "scope": "engine"})

    # Procedure Sistema (`Procedure/_sistema/SYS-*`)
    sys_dir = engine_root / "Procedure" / "_sistema"
    if sys_dir.is_dir():
        for entry in sorted(sys_dir.iterdir()):
            if entry.is_dir() and (entry / "PROCEDURA.md").is_file():
                m = re.match(r"^(SYS-\d{3})-(.+)$", entry.name, re.IGNORECASE)
                pid = m.group(1).upper() if m else entry.name
                slug = m.group(2) if m else entry.name
                scripts = [f.name for f in entry.glob("*.py") if f.name != "test_procedura.py"]
                procedures.append({
                    "id": pid,
                    "slug": slug,
                    "scope": "engine_sys",
                    "rel_path": (entry / "PROCEDURA.md").relative_to(engine_root).as_posix(),
                    "scripts": scripts,
                })

    # Procedure Utente (`<USER_ROOT>/procedure/PROC-*` e `procedure/auto/APROC-*`)
    user_proc_dir = workspace_paths.get_user_procedure_dir(user_root=user_root, engine_root=engine_root)
    if user_proc_dir.is_dir():
        for entry in sorted(user_proc_dir.iterdir()):
            if entry.is_dir() and entry.name.upper().startswith("PROC-") and (entry / "PROCEDURA.md").is_file():
                m = re.match(r"^(PROC-\d{3})-(.+)$", entry.name, re.IGNORECASE)
                pid = m.group(1).upper() if m else entry.name
                slug = m.group(2) if m else entry.name
                scripts = [f.name for f in entry.glob("*.py") if f.name != "test_procedura.py"]
                procedures.append({
                    "id": pid,
                    "slug": slug,
                    "scope": "user_proc",
                    "rel_path": f"procedure/{entry.name}/PROCEDURA.md",
                    "scripts": scripts,
                })

    auto_proc_dir = workspace_paths.get_user_auto_procedures_dir(user_root=user_root, engine_root=engine_root)
    if auto_proc_dir.is_dir():
        for entry in sorted(auto_proc_dir.iterdir()):
            if entry.is_dir() and entry.name.upper().startswith("APROC-") and (entry / "PROCEDURA.md").is_file():
                m = re.match(r"^(APROC-\d{3})-(.+)$", entry.name, re.IGNORECASE)
                pid = m.group(1).upper() if m else entry.name
                slug = m.group(2) if m else entry.name
                procedures.append({
                    "id": pid,
                    "slug": slug,
                    "scope": "user_auto",
                    "rel_path": f"procedure/auto/{entry.name}/PROCEDURA.md",
                    "scripts": [],
                })

    # Tools Engine
    tools_dir = engine_root / "tools"
    if tools_dir.is_dir():
        for p in sorted(tools_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".py", ".mjs", ".cjs") and "node_modules" not in p.parts:
                tools_list.append(p.relative_to(engine_root).as_posix())

    return {
        "skills": skills,
        "procedures": procedures,
        "tools": tools_list[:200],
    }


# ---------------------------------------------------------------------------
# 2. Motore di Pseudoanonimizzazione Deterministico + Privacy Audit Gate
# ---------------------------------------------------------------------------

class PseudoAnonymizer:
    """
    Pseudoanonimizza stralci di chat e proposte Engine:
    - Rimuove segreti, email, IBAN, CF, P.IVA, telefoni, username Windows,
      ragione sociale, contatti da `profilo_azienda.json` e `rubrica_contatti.json`,
      path documenti utente.
    - Preserva integralmente path Engine (`Skills/`, `tools/`, `Procedure/_sistema/`),
      flag CLI, errori di sintassi, exit code e traceback tecnici.
    """

    def __init__(self, user_root: Path, engine_root: Optional[Path] = None):
        self.user_root = user_root.resolve()
        self.engine_root = (engine_root or workspace_paths.get_engine_root()).resolve()
        self._counters: Dict[str, int] = Counter()
        self._map: Dict[str, str] = {}
        self.entity_terms: List[Tuple[str, str]] = []  # (raw_term, category_prefix)
        self.private_paths: List[Tuple[str, str]] = []  # (raw_path, placeholder)
        self.os_username: str = ""
        self._load_local_entities()

    def _alloc(self, prefix: str, raw_key: str) -> str:
        norm = raw_key.strip().lower()
        map_key = f"{prefix}:{norm}"
        if map_key not in self._map:
            self._counters[prefix] += 1
            self._map[map_key] = f"<{prefix}_{self._counters[prefix]}>"
        return self._map[map_key]

    def _add_entity(self, val: Any, prefix: str) -> None:
        if not isinstance(val, str):
            return
        s = val.strip()
        if len(s) < 4:
            return
        low = s.lower()
        if low in ("true", "false", "none", "null", "italy", "italia", "admin", "info", "ufficio", "studio"):
            return
        if low.startswith("[non configurato"):
            return
        self.entity_terms.append((s, prefix))

    def _load_local_entities(self) -> None:
        # Username OS & Hostname
        try:
            self.os_username = Path.home().name.strip()
        except Exception:
            self.os_username = ""
        try:
            host = socket.gethostname().strip()
            if len(host) >= 4:
                self._add_entity(host, "HOST")
        except Exception:
            pass

        # Repo utente nome cartella
        if self.user_root.name.lower().startswith("back-office-utente"):
            self.private_paths.append((self.user_root.name, "back-office-utente-<CLIENT>"))

        # Mount locali (`work://`, `nas://`)
        local_cfg = workspace_paths.load_local_machine_config(user_root=self.user_root, engine_root=self.engine_root)
        paths_sec = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}
        for k, ph in (("cartella_documenti_lavoro", "<WORK_DIR>"), ("archivio_nas", "<NAS_DIR>"), ("scansioni_inbox", "<INBOX_DIR>")):
            v = paths_sec.get(k)
            if isinstance(v, str) and len(v.strip()) >= 4:
                p_clean = v.strip().rstrip("\\/")
                self.private_paths.append((p_clean, ph))
                self.private_paths.append((p_clean.replace("\\", "/"), ph))

        # Profilo azienda
        prof_path = workspace_paths.get_profilo_azienda_json(user_root=self.user_root, engine_root=self.engine_root)
        if prof_path.is_file():
            try:
                prof = json.loads(prof_path.read_text(encoding="utf-8"))
                self._extract_profile_terms(prof)
            except Exception:
                pass

        # Rubrica contatti
        rub_path = workspace_paths.get_rubrica_path(user_root=self.user_root, engine_root=self.engine_root)
        if rub_path.is_file():
            try:
                rub = json.loads(rub_path.read_text(encoding="utf-8"))
                items = rub if isinstance(rub, list) else (rub.get("contatti") or rub.get("contacts") or rub.get("items") or [])
                for c in items:
                    if not isinstance(c, dict):
                        continue
                    for fk, pref in (
                        ("nome", "CONTATTO"),
                        ("cognome", "CONTATTO"),
                        ("nome_completo", "CONTATTO"),
                        ("display_name", "CONTATTO"),
                        ("ragione_sociale", "AZIENDA"),
                        ("azienda", "AZIENDA"),
                        ("company", "AZIENDA"),
                        ("p_iva", "PIVA"),
                        ("partita_iva", "PIVA"),
                        ("codice_fiscale", "CF"),
                        ("iban", "IBAN"),
                    ):
                        self._add_entity(c.get(fk), pref)
            except Exception:
                pass

        # Ordina per lunghezza decrescente per evitare sostituzioni parziali
        dedup: Dict[str, Tuple[str, str]] = {}
        for term, pref in self.entity_terms:
            key = term.lower()
            if key not in dedup:
                dedup[key] = (term, pref)
        self.entity_terms = sorted(dedup.values(), key=lambda x: len(x[0]), reverse=True)
        self.private_paths.sort(key=lambda x: len(x[0]), reverse=True)

    def _extract_profile_terms(self, prof: Any) -> None:
        if not isinstance(prof, dict):
            return
        anag = prof.get("anagrafica") if isinstance(prof.get("anagrafica"), dict) else prof
        for fk, pref in (
            ("ragione_sociale", "AZIENDA_UTENTE"),
            ("nome_azienda", "AZIENDA_UTENTE"),
            ("titolare", "TITOLARE"),
            ("legale_rappresentante", "TITOLARE"),
            ("partita_iva", "PIVA"),
            ("p_iva", "PIVA"),
            ("codice_fiscale", "CF"),
            ("iban_principale", "IBAN"),
            ("iban", "IBAN"),
            ("indirizzo", "INDIRIZZO"),
            ("sede_legale", "INDIRIZZO"),
            ("telefono", "PHONE"),
            ("cellulare", "PHONE"),
        ):
            self._add_entity(anag.get(fk), pref)

    def sanitize_text(self, text: str) -> str:
        if not text:
            return ""
        out = str(text)

        # 1. Segreti e credenziali
        for idx, rx in enumerate(SECRET_PATTERNS):
            if idx == 3:
                out = rx.sub(r"\1<SECRET_REDACTED>", out)
            else:
                out = rx.sub("<SECRET_REDACTED>", out)

        # 2. Path privati utente (prima dei path generici)
        for raw_p, ph in self.private_paths:
            if raw_p and raw_p.lower() in out.lower():
                out = re.sub(re.escape(raw_p), ph, out, flags=re.IGNORECASE)

        # 3. Username Windows nei percorsi (`C:\Users\<nome>`)
        out = WIN_USER_PATH_RE.sub(lambda m: f"{m.group(1)}<USER>", out)

        # 4. Identificatori strutturati (IBAN, Email, CF, Telefoni)
        out = IBAN_RE.sub(lambda m: self._alloc("IBAN", m.group(0)), out)
        out = EMAIL_RE.sub(lambda m: self._alloc("EMAIL", m.group(0)), out)
        out = CF_RE.sub(lambda m: self._alloc("CF", m.group(0)), out)
        out = PHONE_RE.sub(lambda m: self._alloc("PHONE", m.group(0)), out)

        # 5. Entità locali (ragione sociale, contatti rubrica, P.IVA, hostname)
        for term, pref in self.entity_terms:
            if term.lower() in out.lower():
                ph = self._alloc(pref, term)
                out = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", ph, out, flags=re.IGNORECASE)

        return out

    def audit_text(self, text: str, rel_file: str = "") -> List[Dict[str, str]]:
        findings: List[Dict[str, str]] = []
        if not text:
            return findings

        for idx, rx in enumerate(SECRET_PATTERNS):
            m = rx.search(text)
            if m:
                val = m.group(2) if idx == 3 else m.group(0)
                if "<SECRET_REDACTED>" not in val:
                    findings.append({"file": rel_file, "kind": "secret", "snippet": val[:12] + "..."})
        for kind, rx in (("email", EMAIL_RE), ("iban", IBAN_RE), ("cf", CF_RE)):
            m = rx.search(text)
            if m:
                findings.append({"file": rel_file, "kind": kind, "snippet": m.group(0)[:6] + "***"})
        if self.os_username and len(self.os_username) >= 3:
            if re.search(rf"[/\\]Users[/\\]{re.escape(self.os_username)}(?:[/\\]|$)", text, re.IGNORECASE):
                findings.append({"file": rel_file, "kind": "os_username_path", "snippet": "Users/<username>"})
        for term, pref in self.entity_terms:
            if pref in ("AZIENDA_UTENTE", "TITOLARE", "PIVA", "IBAN", "CF", "CONTATTO", "AZIENDA"):
                if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE):
                    findings.append({"file": rel_file, "kind": f"local_entity_{pref.lower()}", "snippet": term[:3] + "***"})
        return findings

    def sanitize_diff_text(self, text: str) -> str:
        """Sanitizza solo le righe aggiunte (`+`, escluso `+++ `) preservando header, contesto (` `) e rimozioni (`-`)."""
        if not text:
            return ""
        out_lines: List[str] = []
        for line in str(text).splitlines(keepends=True):
            if line.startswith("+") and not line.startswith("+++ "):
                eol = ""
                if line.endswith("\r\n"):
                    body = line[1:-2]
                    eol = "\r\n"
                elif line.endswith("\n"):
                    body = line[1:-1]
                    eol = "\n"
                else:
                    body = line[1:]
                out_lines.append("+" + self.sanitize_text(body) + eol)
            else:
                out_lines.append(line)
        return "".join(out_lines)

    def audit_bundle_dir(self, bundle_dir: Path) -> Dict[str, Any]:
        findings: List[Dict[str, str]] = []
        proposals_root = bundle_dir / "proposals"
        if proposals_root.is_dir():
            for p in sorted(proposals_root.rglob("*")):
                if not p.is_file() or p.suffix.lower() not in TEXT_EXTENSIONS:
                    continue
                rel = p.relative_to(bundle_dir).as_posix()
                try:
                    txt = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if p.suffix.lower() in (".diff", ".patch"):
                    added_only = "\n".join(
                        ln[1:] for ln in txt.splitlines()
                        if ln.startswith("+") and not ln.startswith("+++ ")
                    )
                    findings.extend(self.audit_text(added_only, rel_file=rel))
                else:
                    findings.extend(self.audit_text(txt, rel_file=rel))
        return {
            "passed": len(findings) == 0,
            "findings_count": len(findings),
            "findings": findings[:30],
        }


# ---------------------------------------------------------------------------
# 3. Stato Cursore & Scansione Incrementale (`prepare`)
# ---------------------------------------------------------------------------

def load_optimizer_state(user_root: Path, engine_root: Optional[Path] = None) -> Dict[str, Any]:
    path = workspace_paths.get_optimizer_state_path(user_root=user_root, engine_root=engine_root)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("analyzed_convs"), dict):
                return data
        except Exception:
            pass
    return {
        "schema_version": "2.0",
        "last_run_at": None,
        "analyzed_convs": {},
        "runs_history": [],
    }


def save_optimizer_state(state: Dict[str, Any], user_root: Path, engine_root: Optional[Path] = None) -> Path:
    path = workspace_paths.get_optimizer_state_path(user_root=user_root, engine_root=engine_root)
    _atomic_write_json(path, state)
    return path


def _parse_iso_dt(raw: Any) -> Optional[datetime.datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except Exception:
        return None


def _is_service_or_subagent(records: List[Dict[str, Any]]) -> bool:
    if not records:
        return True
    first = records[0]
    first_src = str(first.get("source") or "")
    first_content = str(first.get("content") or "")
    if first_src == "SYSTEM_MESSAGE":
        return True
    for mk in SERVICE_MARKERS:
        if mk in first_content:
            return True

    has_user_prompt = False
    has_user_explicit = False
    has_send_message = False
    for rec in records:
        src = str(rec.get("source") or "")
        rtype = str(rec.get("type") or "")
        if src == "USER_EXPLICIT" or rtype == "USER_INPUT":
            if _clean_user_prompt(str(rec.get("content") or "")):
                has_user_prompt = True
                if src == "USER_EXPLICIT":
                    has_user_explicit = True
        for tc in (rec.get("tool_calls") or []):
            if isinstance(tc, dict) and str(tc.get("name") or "") == "send_message":
                has_send_message = True

    if not has_user_prompt:
        return True
    if has_send_message and not has_user_explicit:
        return True
    return False


def _unquote_arg(val: Any) -> str:
    s = str(val or "")
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded
        except Exception:
            return s[1:-1].replace("\\\\", "\\")
    return s


def _normalize_path_str(raw: Any) -> str:
    s = _unquote_arg(raw).strip().strip('"').strip("'")
    if not s:
        return ""
    s = s.replace("\\", "/")
    s = re.sub(r"/+", "/", s)
    return s


def _clean_user_prompt(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", "", text, flags=re.IGNORECASE)
    s = re.sub(r"<USER_SETTINGS_CHANGE>[\s\S]*?</USER_SETTINGS_CHANGE>", "", s, flags=re.IGNORECASE)
    s = re.sub(r"<CONTEXT_SUMMARY>[\s\S]*?</CONTEXT_SUMMARY>", "", s, flags=re.IGNORECASE)
    s = re.sub(r"</?USER_REQUEST>", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def analyze_single_session(
    session_dir: Path,
    ecosystem: Dict[str, Any],
    anonymizer: PseudoAnonymizer,
    config: Dict[str, Any],
    engine_root: Path,
) -> Optional[Dict[str, Any]]:
    log_file = session_dir / ".system_generated" / "logs" / "transcript.jsonl"
    if not log_file.is_file():
        return None

    records: List[Dict[str, Any]] = []
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if isinstance(rec, dict):
                        records.append(rec)
                except Exception:
                    continue
    except OSError:
        return None

    if not records or _is_service_or_subagent(records):
        return None

    session_id = session_dir.name
    mtime = log_file.stat().st_mtime
    first_dt = _parse_iso_dt(records[0].get("created_at"))
    last_dt = _parse_iso_dt(records[-1].get("created_at"))
    duration_sec = round(max(0.0, (last_dt - first_dt).total_seconds()), 1) if (first_dt and last_dt) else 0.0

    max_reads = int(config.get("max_file_reads_threshold", 2))
    max_turns = int(config.get("max_turns_threshold", 6))
    max_excerpt_steps = int(config.get("max_excerpt_steps", 24))

    user_prompts: List[str] = []
    turns_count = 0
    tool_calls_count = 0
    tokens_total = 0
    file_reads: Counter = Counter()
    errors: List[Dict[str, Any]] = []
    retries_count = 0
    user_corrections = 0
    python_c_count = 0
    touched_engine_code_write = False
    touched_user_work_doc = False

    detected_skills: set[str] = set()
    detected_procs: set[str] = set()
    detected_tools: set[str] = set()

    eng_norm = str(engine_root.resolve()).replace("\\", "/").lower()
    skill_paths = {s["rel_path"].lower(): s["rel_path"] for s in ecosystem.get("skills", [])}
    proc_index = ecosystem.get("procedures", [])

    # Step timeline per estrazione stralci mirati
    timeline: List[Dict[str, Any]] = []
    hot_indices: set[int] = set()
    last_failed_tool: Optional[str] = None
    used_send_message = False
    touched_engine_internal = False

    for idx, rec in enumerate(records):
        src = str(rec.get("source") or "")
        rtype = str(rec.get("type") or "")
        status = str(rec.get("status") or "")
        content = str(rec.get("content") or "")

        if src == "USER_EXPLICIT" or rtype == "USER_INPUT":
            txt = _clean_user_prompt(content)
            if txt:
                user_prompts.append(txt)
                if idx <= 2:
                    hot_indices.add(len(timeline))
                if any(re.search(pat, txt, re.IGNORECASE) for pat in USER_CORRECTION_PATTERNS):
                    user_corrections += 1
                    hot_indices.add(len(timeline))
                timeline.append({
                    "step": idx,
                    "role": "user",
                    "text": anonymizer.sanitize_text(txt[:1500]),
                })

        elif rtype == "PLANNER_RESPONSE":
            turns_count += 1
            tokens_total += int(rec.get("input_tokens") or 0) + int(rec.get("cache_read_tokens") or 0) + int(rec.get("output_tokens") or 0)
            tcalls_out: List[Dict[str, Any]] = []
            for tc in (rec.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                tool_calls_count += 1
                tname = str(tc.get("name") or "")
                targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}

                if last_failed_tool and tname == last_failed_tool:
                    retries_count += 1
                    hot_indices.add(len(timeline))
                    last_failed_tool = None

                # Rileva file letti / scritti / comandi
                p_arg = _normalize_path_str(targs.get("Path") or targs.get("path") or "")
                cmd_arg = _unquote_arg(targs.get("CommandLine") or "")
                if tname in ("read_file", "view_file") and p_arg:
                    file_reads[p_arg] += 1
                if tname in ("edit_file", "write_file") and p_arg:
                    if _is_engine_code_or_rules_path(p_arg, eng_norm):
                        touched_engine_code_write = True
                    if _is_user_work_document(p_arg):
                        touched_user_work_doc = True
                if tname == "send_message":
                    used_send_message = True
                if tname == "run_command" and "python -c" in cmd_arg.lower():
                    python_c_count += 1

                # Match dinamico Skills, Procedure, Tools
                blob = re.sub(r"/+", "/", f"{p_arg} {cmd_arg}".replace("\\", "/")).lower()
                if any(tok in blob for tok in ("tools/", "infra/", "skills/", "procedure/_sistema/", ".agents/")):
                    touched_engine_internal = True
                for sp_low, sp_orig in skill_paths.items():
                    p_obj = Path(sp_orig)
                    fname_low = p_obj.name.lower()
                    if fname_low == "skill.md":
                        parent_pair = f"{p_obj.parent.name.lower()}/skill.md"
                        if sp_low in blob or parent_pair in blob:
                            detected_skills.add(sp_orig)
                    elif sp_low in blob or fname_low in blob:
                        detected_skills.add(sp_orig)
                for pr in proc_index:
                    if pr["id"].lower() in blob or pr["slug"].lower() in blob:
                        detected_procs.add(pr["id"])
                    elif any(sc.lower() in blob for sc in pr.get("scripts", [])):
                        detected_procs.add(pr["id"])
                for m_tool in re.finditer(r"tools/[A-Za-z0-9_./\-]+\.(?:py|mjs|cjs)", blob):
                    detected_tools.add(m_tool.group(0))

                san_args: Dict[str, str] = {}
                for k, v in list(targs.items())[:8]:
                    san_args[str(k)] = anonymizer.sanitize_text(_unquote_arg(v)[:600])
                tcalls_out.append({"name": tname, "args": san_args})

            step_entry: Dict[str, Any] = {"step": idx, "role": "assistant"}
            if content.strip():
                step_entry["text"] = anonymizer.sanitize_text(content[:1200])
            if tcalls_out:
                step_entry["tool_calls"] = tcalls_out
            timeline.append(step_entry)

        elif rtype != "SYSTEM_MESSAGE":
            is_err = (
                status == "ERROR"
                or "Traceback (most recent call last)" in content
                or "ParameterBindingException" in content
                or bool(re.search(r"Command exited with code\s+[1-9]\d*", content))
            )
            if is_err:
                m_code = re.search(r"Command exited with code\s+([1-9]\d*)", content)
                err_obj = {
                    "step": idx,
                    "exit_code": int(m_code.group(1)) if m_code else 1,
                    "snippet": anonymizer.sanitize_text(content[:500].strip()),
                }
                errors.append(err_obj)
                hot_indices.add(len(timeline))
                # Trova l'ultimo tool chiamato per rilevare retry
                for prev in reversed(timeline):
                    if prev.get("tool_calls"):
                        last_failed_tool = prev["tool_calls"][-1]["name"]
                        break
                timeline.append({
                    "step": idx,
                    "role": "tool_error",
                    "exit_code": err_obj["exit_code"],
                    "text": anonymizer.sanitize_text(content[:1200].strip()),
                })

    # Scarta chat banali senza attrito
    if turns_count <= 1 and tool_calls_count <= 1 and len(errors) == 0:
        return None

    # Rilevazione dev task (include subagenti interni con prompt utente vuoto; non blocca puro lavoro documentale con 'manutentore')
    combined_prompts_low = " ".join(user_prompts).lower()
    is_empty_prompt_subagent = (not user_prompts) and (used_send_message or touched_engine_internal)
    has_pure_dev_kw = any(kw in combined_prompts_low for kw in PURE_DEV_KEYWORDS)
    has_maint_kw = "manutentore" in combined_prompts_low
    is_dev_task = touched_engine_code_write or is_empty_prompt_subagent or has_pure_dev_kw or (has_maint_kw and not touched_user_work_doc)

    # Anomalous reads
    anomalous_reads = {
        anonymizer.sanitize_text(f): c
        for f, c in file_reads.items()
        if c > max_reads
    }

    # Friction score deterministico
    friction_score = (
        len(errors) * 3
        + retries_count * 2
        + len(anomalous_reads) * 2
        + (2 if turns_count > max_turns else 0)
        + user_corrections * 2
        + (1 if python_c_count >= 2 else 0)
    )

    has_skill_or_proc = bool(detected_skills or detected_procs)
    if has_skill_or_proc and friction_score > 0:
        bucket = "existing_skill_or_proc"
    elif not has_skill_or_proc:
        bucket = "no_skill_or_proc"
    else:
        bucket = "clean"

    # Estrai finestra ±2 attorno ai punti caldi + ultimo step (strategia vincente)
    selected_idx: set[int] = set()
    if timeline:
        selected_idx.add(0)
        selected_idx.add(len(timeline) - 1)
    for hi in hot_indices:
        for delta in (-2, -1, 0, 1, 2):
            pos = hi + delta
            if 0 <= pos < len(timeline):
                selected_idx.add(pos)
    pseudo_excerpt = [timeline[i] for i in sorted(selected_idx)[:max_excerpt_steps]]

    return {
        "conv_id": session_id,
        "mtime": mtime,
        "first_dt": first_dt.isoformat() if first_dt else None,
        "last_dt": last_dt.isoformat() if last_dt else None,
        "duration_seconds": duration_sec,
        "turns_count": turns_count,
        "tool_calls_count": tool_calls_count,
        "tokens_total": tokens_total,
        "errors_count": len(errors),
        "retries_count": retries_count,
        "user_corrections": user_corrections,
        "anomalous_file_reads": anomalous_reads,
        "friction_score": friction_score,
        "bucket": bucket,
        "is_dev_task": is_dev_task,
        "detected_skills": sorted(detected_skills),
        "detected_procedures": sorted(detected_procs),
        "detected_tools": sorted(detected_tools),
        "first_prompt_sanitized": anonymizer.sanitize_text(user_prompts[0][:300]) if user_prompts else "",
        "pseudo_excerpt": pseudo_excerpt,
    }


def _scan_pending_sessions_data(
    engine_root: Path,
    user_root: Path,
    limit: int = 40,
    include_all: bool = False,
    include_dev: bool = False,
    brain_dir: Optional[Path | str] = None,
    exclude_conv_id: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    min_friction: int = 0,
) -> Dict[str, Any]:
    cfg = config or load_config()
    bpath = Path(brain_dir or cfg.get("brain_directory") or DEFAULT_CONFIG["brain_directory"]).expanduser()
    state = load_optimizer_state(user_root, engine_root=engine_root)
    analyzed_map = state.get("analyzed_convs") or {}
    ecosystem = discover_ecosystem(engine_root, user_root)
    anonymizer = PseudoAnonymizer(user_root=user_root, engine_root=engine_root)
    env_info = detect_environment_role(engine_root, user_root)

    cur_conv = (exclude_conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    candidates: List[Tuple[float, Path]] = []
    if bpath.is_dir():
        for entry in bpath.iterdir():
            if not entry.is_dir() or entry.name == cur_conv:
                continue
            tf = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if tf.is_file():
                try:
                    mt = tf.stat().st_mtime
                except OSError:
                    continue
                prev = analyzed_map.get(entry.name)
                if not include_all and isinstance(prev, dict):
                    if abs(float(prev.get("mtime") or 0.0) - mt) < 1.0:
                        continue
                candidates.append((mt, entry))

    candidates.sort(key=lambda x: x[0], reverse=True)
    sessions_analyzed: List[Dict[str, Any]] = []
    skipped_dev = 0
    for _, sdir in candidates[: max(1, int(limit))]:
        parsed = analyze_single_session(sdir, ecosystem, anonymizer, cfg, engine_root)
        if not parsed:
            continue
        if parsed["is_dev_task"] and not include_dev:
            skipped_dev += 1
            continue
        if min_friction > 0 and int(parsed.get("friction_score") or 0) < int(min_friction):
            parsed["bucket"] = "clean"
        sessions_analyzed.append(parsed)

    # Ordina per friction_score decrescente
    sessions_analyzed.sort(key=lambda s: (s["friction_score"], s["errors_count"], s["turns_count"]), reverse=True)

    buckets = {
        "existing_skill_or_proc": [s for s in sessions_analyzed if s["bucket"] == "existing_skill_or_proc"],
        "no_skill_or_proc": [s for s in sessions_analyzed if s["bucket"] == "no_skill_or_proc"],
        "clean": [s for s in sessions_analyzed if s["bucket"] == "clean"],
    }

    # Stato auto_procedure_manager
    auto_proc_clusters: List[Dict[str, Any]] = []
    try:
        from tools import auto_procedure_manager as apm
        auto_proc_clusters = apm.list_clusters_compact(user_root)
    except Exception:
        pass

    # Segnalazioni pendenti
    pending_signals: List[Dict[str, Any]] = []
    pend_file = workspace_paths.get_segnalazioni_pendenti_json(user_root=user_root, engine_root=engine_root)
    if pend_file.is_file():
        try:
            raw_sig = json.loads(pend_file.read_text(encoding="utf-8"))
            if isinstance(raw_sig, list):
                pending_signals = [s for s in raw_sig if isinstance(s, dict) and s.get("status") == "pending"]
        except Exception:
            pass

    return {
        "environment": env_info,
        "client_alias": get_client_alias(user_root, engine_root=engine_root),
        "counts": {
            "new_sessions_found": len(sessions_analyzed),
            "skipped_dev": skipped_dev,
            "existing_skill_or_proc": len(buckets["existing_skill_or_proc"]),
            "no_skill_or_proc": len(buckets["no_skill_or_proc"]),
            "clean": len(buckets["clean"]),
            "auto_proc_clusters": len(auto_proc_clusters),
            "pending_signals": len(pending_signals),
        },
        "conv_ids": [s["conv_id"] for s in sessions_analyzed],
        "buckets": buckets,
        "auto_proc_clusters": auto_proc_clusters,
        "pending_signals": pending_signals,
        "ecosystem_summary": {
            "skills_count": len(ecosystem["skills"]),
            "procedures_count": len(ecosystem["procedures"]),
            "tools_count": len(ecosystem["tools"]),
        },
    }


def prepare_optimization_workpack(
    engine_root: Path,
    user_root: Path,
    limit: int = 40,
    include_all: bool = False,
    include_dev: bool = False,
    brain_dir: Optional[Path | str] = None,
    exclude_conv_id: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    min_friction: int = 0,
) -> Dict[str, Any]:
    scan = _scan_pending_sessions_data(
        engine_root=engine_root,
        user_root=user_root,
        limit=limit,
        include_all=include_all,
        include_dev=include_dev,
        brain_dir=brain_dir,
        exclude_conv_id=exclude_conv_id,
        config=config,
        min_friction=min_friction,
    )
    env_info = scan["environment"]

    workpack = {
        "schema_version": "2.1",
        "generated_at": now_iso(),
        "environment": env_info,
        "client_alias": scan["client_alias"],
        "base_engine_commit": env_info["commit"],
        "engine_branch": env_info["branch"],
        "counts": scan["counts"],
        "conv_ids": scan["conv_ids"],
        "buckets": scan["buckets"],
        "auto_proc_clusters": scan["auto_proc_clusters"],
        "pending_signals": scan["pending_signals"],
        "ecosystem_summary": scan["ecosystem_summary"],
    }

    wp_path = workspace_paths.get_optimizer_workpack_path(user_root=user_root, engine_root=engine_root)
    _atomic_write_json(wp_path, workpack)

    return {
        "ok": True,
        "workpack_path": str(wp_path),
        "environment": env_info,
        "client_alias": workpack["client_alias"],
        "base_engine_commit": workpack["base_engine_commit"],
        "engine_branch": workpack["engine_branch"],
        "counts": workpack["counts"],
        "conv_ids": workpack["conv_ids"],
    }


def _load_changelog_tracker_module(engine_root: Optional[Path] = None) -> Optional[Any]:
    import importlib.util

    eng = Path(engine_root).expanduser().resolve() if engine_root else _ENGINE_ROOT_DEFAULT
    script = eng / "Procedure" / "_sistema" / "SYS-004-potenziamento-e-manutenzione-log" / "changelog_tracker.py"
    if not script.is_file():
        script = Path(__file__).resolve().parent / "changelog_tracker.py"
    if not script.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_sys004_changelog_tracker", str(script))
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def probe_pending_work(
    engine_root: Path,
    user_root: Path,
    limit: int = 40,
    brain_dir: Optional[Path | str] = None,
    check_inbox: bool = True,
    inbox_timeout: int = 8,
    min_friction: Optional[int] = None,
    check_changelog: bool = False,
    increment_changelog_cycle: bool = False,
    force_changelog: bool = False,
) -> Dict[str, Any]:
    """Pre-check a 0 token (sola lettura, NON scrive workpack né modifica il cursore)."""
    cfg = load_config()
    thresh = int(min_friction) if min_friction is not None else int(cfg.get("min_actionable_friction", 5))
    scan = _scan_pending_sessions_data(
        engine_root=engine_root,
        user_root=user_root,
        limit=limit,
        include_all=False,
        include_dev=False,
        brain_dir=brain_dir,
        config=cfg,
    )
    env_info = scan["environment"]
    counts = scan["counts"]
    buckets_scan = scan.get("buckets") or {}
    actionable_pool = list(buckets_scan.get("existing_skill_or_proc") or []) + list(buckets_scan.get("no_skill_or_proc") or [])
    actionable_local = sum(1 for s in actionable_pool if int(s.get("friction_score") or 0) >= thresh)

    ready_clusters = [
        c for c in (scan.get("auto_proc_clusters") or [])
        if isinstance(c, dict) and (
            str(c.get("status") or "").lower() == "ready_for_build"
            or (str(c.get("status") or "").lower() == "tracking" and int(c.get("count") or 0) >= 2)
        )
    ]
    pending_signals_count = int(counts.get("pending_signals", 0))

    inbox_pending_count = 0
    inbox_bundle_ids: List[str] = []
    inbox_error = ""
    if env_info.get("is_maintainer") and check_inbox and env_info.get("has_maintainer_key"):
        try:
            from tools import engine_proposals_inbox as epi
            relay_url, m_key = epi.load_maintainer_config()
            if m_key:
                ls = epi._api_request(
                    relay_url,
                    m_key,
                    "GET",
                    "/api/proposals/list?status=pending&limit=50",
                    timeout=max(3, int(inbox_timeout)),
                )
                if ls.get("ok"):
                    items = ls.get("items") or []
                    inbox_bundle_ids = [str(it.get("bundle_id") or "") for it in items if isinstance(it, dict) and it.get("bundle_id")]
                    inbox_pending_count = len(inbox_bundle_ids)
                else:
                    inbox_error = str(ls.get("error") or ls.get("detail") or "inbox_list_failed")
        except Exception as exc:
            inbox_error = str(exc)

    changelog_pending_count = 0
    changelog_due = False
    changelog_pending_releases: List[Dict[str, Any]] = []
    changelog_error = ""
    if env_info.get("is_maintainer") and check_changelog:
        try:
            ct_mod = _load_changelog_tracker_module(engine_root)
            if ct_mod is not None:
                ct_res = ct_mod.probe_changelog(
                    engine_root=engine_root,
                    force=bool(force_changelog),
                    increment_cycle=bool(increment_changelog_cycle),
                )
                changelog_due = bool(ct_res.get("due"))
                changelog_pending_count = int(ct_res.get("pending_count") or 0)
                changelog_pending_releases = list(ct_res.get("pending_releases") or [])
                if not ct_res.get("ok"):
                    changelog_error = str(ct_res.get("error") or "changelog_probe_failed")
        except Exception as exc:
            changelog_error = str(exc)

    should_run = bool(
        actionable_local > 0
        or len(ready_clusters) > 0
        or pending_signals_count > 0
        or inbox_pending_count > 0
        or changelog_pending_count > 0
    )
    reasons: List[str] = []
    if actionable_local > 0:
        reasons.append(f"local_actionable={actionable_local}")
    if ready_clusters:
        reasons.append(f"ready_clusters={len(ready_clusters)}")
    if pending_signals_count > 0:
        reasons.append(f"pending_signals={pending_signals_count}")
    if inbox_pending_count > 0:
        reasons.append(f"inbox_pending={inbox_pending_count}")
    if changelog_pending_count > 0:
        reasons.append(f"changelog_pending={changelog_pending_count}")

    return {
        "ok": True,
        "environment": env_info,
        "local_counts": counts,
        "actionable_local_count": actionable_local,
        "ready_clusters_count": len(ready_clusters),
        "pending_signals_count": pending_signals_count,
        "inbox_pending_count": inbox_pending_count,
        "inbox_bundle_ids": inbox_bundle_ids,
        "inbox_error": inbox_error,
        "changelog_due": changelog_due,
        "changelog_pending_count": changelog_pending_count,
        "changelog_pending_releases": changelog_pending_releases,
        "changelog_error": changelog_error,
        "should_run": should_run,
        "reason": ", ".join(reasons) if reasons else "nothing_pending",
    }


# ---------------------------------------------------------------------------
# 4. Gestione Bundle Proposte (`init-bundle`, `pack`, `upload`, `mark-analyzed`)
# ---------------------------------------------------------------------------

def init_bundle(
    engine_root: Path,
    user_root: Path,
    client_alias: Optional[str] = None,
) -> Dict[str, Any]:
    proposals_base = workspace_paths.get_engine_proposals_dir(user_root=user_root, engine_root=engine_root)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    bundle_id = f"OPT-{ts}-{secrets.token_hex(2)}"
    bundle_dir = proposals_base / bundle_id
    (bundle_dir / "proposals").mkdir(parents=True, exist_ok=True)
    git_info = get_git_info(engine_root)
    alias = get_client_alias(user_root, engine_root=engine_root, override=client_alias)
    return {
        "ok": True,
        "bundle_id": bundle_id,
        "bundle_dir": str(bundle_dir),
        "proposals_dir": str(bundle_dir / "proposals"),
        "client_alias": alias,
        "base_engine_commit": git_info["commit"],
        "engine_branch": git_info["branch"],
    }


def _parse_proposal_metadata(prop_md: Path) -> Dict[str, Any]:
    text = prop_md.read_text(encoding="utf-8", errors="replace")
    meta: Dict[str, Any] = {
        "title": prop_md.parent.name,
        "kind": "skill_patch",
        "target_path": "",
        "severity": "medium",
        "occurrences": 1,
    }
    m_h1 = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    if m_h1:
        meta["title"] = m_h1.group(1).strip()[:140]
    for field, key in (
        ("kind", "kind"),
        ("target_path", "target_path"),
        ("target", "target_path"),
        ("severity", "severity"),
        ("occurrences", "occurrences"),
    ):
        m = re.search(rf"(?im)^\s*[-*]?\s*\**{field}\**\s*:\s*`?([^`\r\n]+)`?", text)
        if m:
            val = m.group(1).strip()
            if key == "occurrences":
                try:
                    meta[key] = max(1, int(re.findall(r"\d+", val)[0]))
                except Exception:
                    pass
            else:
                meta[key] = val
    return meta


def pack_bundle(
    bundle_dir: Path,
    engine_root: Path,
    user_root: Path,
    sanitize: bool = True,
    client_alias: Optional[str] = None,
    analyzed_conv_count: int = 0,
) -> Dict[str, Any]:
    bdir = bundle_dir.expanduser().resolve()
    props_dir = bdir / "proposals"
    if not props_dir.is_dir():
        return {"ok": False, "error": f"Directory proposals/ mancante in {bdir}"}

    anonymizer = PseudoAnonymizer(user_root=user_root, engine_root=engine_root)
    git_info = get_git_info(engine_root)
    alias = get_client_alias(user_root, engine_root=engine_root, override=client_alias)

    if sanitize:
        for p in sorted(props_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in TEXT_EXTENSIONS:
                raw = p.read_text(encoding="utf-8", errors="replace")
                if p.suffix.lower() in (".diff", ".patch"):
                    cleaned = anonymizer.sanitize_diff_text(raw)
                else:
                    cleaned = anonymizer.sanitize_text(raw)
                if cleaned != raw:
                    _atomic_write_text(p, cleaned)

    privacy_audit = anonymizer.audit_bundle_dir(bdir)

    proposals_meta: List[Dict[str, Any]] = []
    total_bytes = 0
    for entry in sorted(props_dir.iterdir()):
        if not entry.is_dir():
            continue
        prop_md = entry / "PROPOSAL.md"
        if not prop_md.is_file():
            continue
        pmeta = _parse_proposal_metadata(prop_md)
        has_patch = (entry / "patch.diff").is_file()
        new_files = sorted(
            f.relative_to(entry).as_posix()
            for f in (entry / "files").rglob("*")
            if f.is_file()
        ) if (entry / "files").is_dir() else []
        excerpt_files = sorted(
            f.relative_to(entry).as_posix()
            for f in (entry / "excerpts").rglob("*")
            if f.is_file()
        ) if (entry / "excerpts").is_dir() else []

        topic_slug = re.sub(r"^prop-\d+-", "", entry.name.lower()).strip() or entry.name.lower()
        fp_src = f"{pmeta['kind']}|{pmeta['target_path']}|{topic_slug}".lower()
        fingerprint = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:12]
        proposals_meta.append({
            "id": entry.name.split("-", 2)[0] + "-" + entry.name.split("-", 2)[1] if len(entry.name.split("-")) >= 2 else entry.name,
            "folder": entry.name,
            "slug": entry.name,
            "title": pmeta["title"],
            "kind": pmeta["kind"],
            "target_path": pmeta["target_path"],
            "severity": pmeta["severity"],
            "occurrences": pmeta["occurrences"],
            "fingerprint": fingerprint,
            "has_patch": has_patch,
            "new_files": new_files,
            "excerpt_files": excerpt_files,
        })
        for f in entry.rglob("*"):
            if f.is_file():
                total_bytes += f.stat().st_size

    manifest = {
        "schema_version": "2.0",
        "bundle_id": bdir.name,
        "created_at": now_iso(),
        "client_alias": alias,
        "base_engine_commit": git_info["commit"],
        "source_main_commit": git_info.get("source_main_commit", ""),
        "engine_branch": git_info["branch"],
        "analyzed_conv_count": int(analyzed_conv_count),
        "privacy_audit": privacy_audit,
        "proposals_count": len(proposals_meta),
        "proposals": proposals_meta,
        "total_size_bytes": total_bytes,
    }
    manifest_path = bdir / "manifest.json"
    _atomic_write_json(manifest_path, manifest)

    return {
        "ok": True,
        "bundle_id": bdir.name,
        "manifest_path": str(manifest_path),
        "proposals_count": len(proposals_meta),
        "total_size_bytes": total_bytes,
        "privacy_audit": privacy_audit,
    }


def _resolve_upload_credentials(
    user_root: Path,
    engine_root: Path,
    relay_url_arg: Optional[str] = None,
    drop_key_arg: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Ritorna (relay_url, key_value, header_name)."""
    local_cfg = workspace_paths.load_local_machine_config(user_root=user_root, engine_root=engine_root)
    opt_cfg = local_cfg.get("optimizer") if isinstance(local_cfg.get("optimizer"), dict) else {}

    relay = (
        (relay_url_arg or "").strip()
        or os.environ.get("BACKOFFICE_PROPOSAL_RELAY_URL", "").strip()
        or str(opt_cfg.get("relay_url") or "").strip()
        or DEFAULT_RELAY_URL
    ).rstrip("/")

    drop_key = (
        (drop_key_arg or "").strip()
        or os.environ.get("BACKOFFICE_PROPOSAL_DROP_KEY", "").strip()
        or str(opt_cfg.get("drop_key") or "").strip()
    )
    if drop_key:
        return relay, drop_key, "X-Proposal-Key"

    # Fallback manutentore: ~/.backoffice_remote_support.json
    rs_cfg_path = Path.home() / ".backoffice_remote_support.json"
    if rs_cfg_path.is_file():
        try:
            rs = json.loads(rs_cfg_path.read_text(encoding="utf-8-sig"))
            mk = str(rs.get("maintainerKey") or "").strip()
            if mk:
                r_url = str(rs.get("relayUrl") or relay).rstrip("/")
                return r_url, mk, "X-Maintainer-Key"
        except Exception:
            pass
    return relay, "", "X-Proposal-Key"


def upload_bundle(
    bundle_dir: Path,
    engine_root: Path,
    user_root: Path,
    relay_url: Optional[str] = None,
    drop_key: Optional[str] = None,
    dry_run: bool = False,
    timeout: int = 15,
) -> Dict[str, Any]:
    bdir = bundle_dir.expanduser().resolve()
    manifest_path = bdir / "manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "error": "manifest_missing", "detail": "Esegui prima `pack`."}

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pa = manifest.get("privacy_audit")
    if not (pa == "passed" or (isinstance(pa, dict) and pa.get("passed") is True)):
        return {"ok": False, "error": "privacy_audit_failed", "privacy_audit": pa}

    files_map: Dict[str, str] = {}
    props_dir = bdir / "proposals"
    if props_dir.is_dir():
        for p in sorted(props_dir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in TEXT_EXTENSIONS:
                continue
            rel = p.relative_to(bdir).as_posix()
            files_map[rel] = p.read_text(encoding="utf-8", errors="replace")

    payload = {"manifest": manifest, "files": files_map}
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    cfg = load_config()
    max_bytes = int(cfg.get("max_bundle_bytes", 1500000))
    if len(body_bytes) > max_bytes:
        return {"ok": False, "error": "bundle_too_large", "size_bytes": len(body_bytes), "max_bytes": max_bytes}

    url_base, key_val, header_name = _resolve_upload_credentials(
        user_root=user_root,
        engine_root=engine_root,
        relay_url_arg=relay_url,
        drop_key_arg=drop_key,
    )
    endpoint = f"{url_base}/api/proposals/upload"

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "endpoint": endpoint,
            "has_key": bool(key_val),
            "bundle_id": manifest.get("bundle_id"),
            "files_count": len(files_map),
            "size_bytes": len(body_bytes),
        }

    if not key_val:
        return {
            "ok": False,
            "error": "missing_drop_key",
            "detail": "Bundle salvato localmente; configurare optimizer.drop_key in local_machine.json o BACKOFFICE_PROPOSAL_DROP_KEY.",
            "bundle_dir": str(bdir),
        }

    req = urllib.request.Request(
        endpoint,
        data=body_bytes,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "BackOfficeSuite/2.0",
            header_name: key_val,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_txt = resp.read().decode("utf-8", errors="replace")
            resp_data = json.loads(resp_txt) if resp_txt.strip() else {"ok": True}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "error": f"http_{exc.code}", "detail": err_body}
    except Exception as exc:
        return {"ok": False, "error": "network_error", "detail": str(exc)}

    manifest["uploaded_at"] = now_iso()
    manifest["remote_status"] = "uploaded"
    _atomic_write_json(manifest_path, manifest)

    return {
        "ok": True,
        "bundle_id": manifest.get("bundle_id"),
        "endpoint": endpoint,
        "size_bytes": len(body_bytes),
        "remote_response": resp_data,
    }


def mark_analyzed(
    conv_ids: Sequence[str],
    engine_root: Path,
    user_root: Path,
    bundle_id: str = "",
    brain_dir: Optional[Path | str] = None,
) -> Dict[str, Any]:
    cfg = load_config()
    bpath = Path(brain_dir or cfg.get("brain_directory") or DEFAULT_CONFIG["brain_directory"]).expanduser()
    state = load_optimizer_state(user_root, engine_root=engine_root)
    analyzed_map = state.setdefault("analyzed_convs", {})
    ts = now_iso()

    marked = 0
    for cid in conv_ids:
        c = str(cid).strip()
        if not c:
            continue
        tf = bpath / c / ".system_generated" / "logs" / "transcript.jsonl"
        mt = tf.stat().st_mtime if tf.is_file() else 0.0
        analyzed_map[c] = {
            "analyzed_at": ts,
            "mtime": mt,
            "bundle_id": bundle_id,
        }
        marked += 1

    state["last_run_at"] = ts
    history = state.setdefault("runs_history", [])
    history.append({"at": ts, "marked_count": marked, "bundle_id": bundle_id})
    state["runs_history"] = history[-30:]
    st_path = save_optimizer_state(state, user_root, engine_root=engine_root)

    return {"ok": True, "marked_count": marked, "state_path": str(st_path)}


def get_status(engine_root: Path, user_root: Path, brain_dir: Optional[Path | str] = None) -> Dict[str, Any]:
    state = load_optimizer_state(user_root, engine_root=engine_root)
    props_base = workspace_paths.get_engine_proposals_dir(user_root=user_root, engine_root=engine_root)
    bundles: List[Dict[str, Any]] = []
    if props_base.is_dir():
        for entry in sorted(props_base.iterdir(), reverse=True):
            mf = entry / "manifest.json"
            if mf.is_file():
                try:
                    m = json.loads(mf.read_text(encoding="utf-8"))
                    bundles.append({
                        "bundle_id": m.get("bundle_id", entry.name),
                        "created_at": m.get("created_at"),
                        "proposals_count": m.get("proposals_count", 0),
                        "remote_status": m.get("remote_status", "local_only"),
                        "privacy_passed": (m.get("privacy_audit") or {}).get("passed", False),
                    })
                except Exception:
                    pass
    return {
        "ok": True,
        "environment": detect_environment_role(engine_root, user_root),
        "client_alias": get_client_alias(user_root, engine_root=engine_root),
        "last_run_at": state.get("last_run_at"),
        "analyzed_convs_total": len(state.get("analyzed_convs") or {}),
        "local_bundles_count": len(bundles),
        "local_bundles": bundles[:20],
    }


def append_optimization_log(
    engine_root: Path,
    *,
    trigger: str = "manual",
    summary: str = "",
    applied: Sequence[str] = (),
    skipped: Sequence[str] = (),
    blocked: Sequence[str] = (),
    bundles: Sequence[str] = (),
    local_convs: int = 0,
    tests: str = "",
    commit_sha: str = "",
    published: bool = False,
    notes: str = "",
    log_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Appende un'entry strutturata al diario Manutentore/OTTIMIZZAZIONI_APPLICATE.md."""
    target = Path(log_path).expanduser().resolve() if log_path else (engine_root / "Manutentore" / "OTTIMIZZAZIONI_APPLICATE.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        header = (
            "# Registro Ottimizzazioni Applicate (SYS-004)\n\n"
            "> Diario cronologico automatico delle ottimizzazioni integrate sull'Engine `back-office-agents-suite` "
            "(esecuzioni manuali e cicli autonomi ogni 3 giorni).\n\n"
        )
        _atomic_write_text(target, header)

    ts_local = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    trig_clean = str(trigger or "manual").strip()
    lines: List[str] = [f"## {ts_local} — `{trig_clean}`"]
    if summary.strip():
        lines.append(f"**Sintesi**: {summary.strip()}")
    meta_parts: List[str] = []
    if bundles:
        meta_parts.append(f"Bundle: {', '.join(f'`{b}`' for b in bundles if str(b).strip())}")
    if local_convs:
        meta_parts.append(f"Chat locali analizzate: {int(local_convs)}")
    if commit_sha.strip():
        meta_parts.append(f"Commit: `{commit_sha.strip()[:12]}`")
    meta_parts.append(f"Release pubblicata: {'Sì' if published else 'No'}")
    if tests.strip():
        meta_parts.append(f"Test: {tests.strip()}")
    lines.append("- **Metadati**: " + " | ".join(meta_parts))

    if applied:
        lines.append("- **Applicate (Corsia Verde)**:")
        for item in applied:
            if str(item).strip():
                lines.append(f"  - {str(item).strip()}")
    if skipped:
        lines.append("- **Scartate / Già risolte**:")
        for item in skipped:
            if str(item).strip():
                lines.append(f"  - {str(item).strip()}")
    if blocked:
        lines.append("- **Bloccate / In attesa di conferma (Corsia Gialla)**:")
        for item in blocked:
            if str(item).strip():
                lines.append(f"  - {str(item).strip()}")
    if notes.strip():
        lines.append(f"- **Note**: {notes.strip()}")
    lines.append("")

    existing = target.read_text(encoding="utf-8", errors="replace")
    if existing and not existing.endswith("\n\n"):
        existing = existing.rstrip("\n") + "\n\n"
    _atomic_write_text(target, existing + "\n".join(lines) + "\n")
    return {"ok": True, "log_path": str(target), "timestamp": ts_local, "trigger": trig_clean}


def _extract_problem_and_fix_from_proposal_md(md_text: str) -> Tuple[str, str]:
    """Estrae in modo pulito 'Il problema' e 'Il fix proposto' da PROPOSAL.md ignorando metadati e test."""
    raw = str(md_text or "").strip()
    if not raw:
        return "", ""

    sections: List[Tuple[str, str]] = []
    cur_heading = ""
    cur_lines: List[str] = []
    for line in raw.splitlines():
        m_h = re.match(r"^\s*##+\s+(.+?)\s*$", line)
        if m_h:
            if cur_heading or cur_lines:
                sections.append((cur_heading, "\n".join(cur_lines).strip()))
            cur_heading = m_h.group(1).strip()
            cur_lines = []
        else:
            cur_lines.append(line)
    if cur_heading or cur_lines:
        sections.append((cur_heading, "\n".join(cur_lines).strip()))

    def _clean_body(txt: str, max_chars: int = 900) -> str:
        s = re.sub(r"\n{3,}", "\n\n", str(txt or "").strip())
        if len(s) > max_chars:
            s = s[:max_chars].rstrip() + "..."
        return s

    problem_parts: List[str] = []
    fix_parts: List[str] = []
    has_named_sections = any(bool(h) for h, _ in sections)

    if has_named_sections:
        for heading, body in sections:
            if not heading or not body:
                continue
            h_low = heading.lower()
            if any(k in h_low for k in ("verifica", "test")):
                continue
            if any(k in h_low for k in ("diagnosi", "problema", "causa", "contesto", "collo di bottiglia")):
                problem_parts.append(body)
            elif any(k in h_low for k in ("modifica", "fix", "soluzione", "proposta", "intervento")):
                fix_parts.append(body)
        return _clean_body("\n\n".join(problem_parts)), _clean_body("\n\n".join(fix_parts))

    # Fallback senza sezioni ##: rimuovi # Titolo e bullet metadati (- **kind**: ...)
    body_lines: List[str] = []
    for line in raw.splitlines():
        st = line.strip()
        if st.startswith("# "):
            continue
        if re.match(r"^-\s+\*?\*?(?:kind|target_path|severity|occurrences|source_sessions)\*?\*?\s*:", st, re.IGNORECASE):
            continue
        body_lines.append(line)
    return _clean_body("\n".join(body_lines)), ""


def resolve_proposal_review_context(
    engine_root: Path,
    *,
    bundle_id: str = "",
    proposal_id: str = "",
    title: str = "",
    summary: str = "",
    details: str = "",
    kind: str = "",
    reason: str = "",
    problem: str = "",
    fix: str = "",
    files: Sequence[str] = (),
) -> Dict[str, Any]:
    """
    Risolve in pure-Python (0 subprocess git, <2ms) il contesto strutturato di una
    notifica Corsia Gialla leggendo manifest.json, PROPOSAL.md e patch.diff dall'inbox locale.
    Funziona anche retroattivamente su eventi legacy estraendo OPT-... / PROP-... via regex.
    """
    eng = Path(engine_root).expanduser().resolve()
    combined = "\n".join(x for x in (title, summary, details) if str(x or "").strip())

    bid = str(bundle_id or "").strip()
    if not bid:
        m_b = re.search(r"\b((?:OPT|AGY-CHANGELOG)-\d{8}-\d{6}-[A-Za-z0-9]+)\b", combined)
        if m_b:
            bid = m_b.group(1)

    pid_raw = str(proposal_id or "").strip()
    if not pid_raw:
        m_pf = re.search(r"\b(PROP-\d+(?:-[a-z0-9]+)+)\b", combined, re.IGNORECASE)
        if m_pf:
            pid_raw = m_pf.group(1)
        else:
            m_p = re.search(r"\b(PROP-\d+)\b", combined, re.IGNORECASE)
            if m_p:
                pid_raw = m_p.group(1).upper()

    pid_short = ""
    if pid_raw:
        m_sh = re.match(r"^(PROP-\d+)", pid_raw, re.IGNORECASE)
        pid_short = m_sh.group(1).upper() if m_sh else pid_raw

    inbox_dir = workspace_paths.get_maintainer_proposals_inbox_dir(engine_root=eng)
    bdir = (inbox_dir / bid) if bid else None
    manifest: Dict[str, Any] = {}
    if bdir and (bdir / "manifest.json").is_file():
        try:
            raw_m = json.loads((bdir / "manifest.json").read_text(encoding="utf-8-sig"))
            if isinstance(raw_m, dict):
                manifest = raw_m
        except Exception:
            manifest = {}

    client_alias = str(manifest.get("client_alias") or "").strip()
    prop_entry: Optional[Dict[str, Any]] = None
    folder_name = ""
    if bdir and bdir.is_dir():
        props_list = manifest.get("proposals") if isinstance(manifest.get("proposals"), list) else []
        for p in props_list:
            if not isinstance(p, dict):
                continue
            p_id = str(p.get("id") or "").strip().upper()
            p_folder = str(p.get("folder") or p.get("slug") or "").strip()
            if pid_raw and (p_folder.lower() == pid_raw.lower() or p_id == pid_short.upper()):
                prop_entry = p
                folder_name = p_folder
                if not pid_short and p_id:
                    pid_short = p_id
                break
        if not folder_name and (bdir / "proposals").is_dir() and pid_raw:
            for d in sorted((bdir / "proposals").iterdir()):
                if not d.is_dir():
                    continue
                if d.name.lower() == pid_raw.lower() or (pid_short and d.name.upper().startswith(pid_short + "-")):
                    folder_name = d.name
                    break

    prop_dir = (bdir / "proposals" / folder_name) if (bdir and folder_name) else None
    prop_md_path = (prop_dir / "PROPOSAL.md") if prop_dir else None
    patch_path = (prop_dir / "patch.diff") if prop_dir else None

    prop_md_text = ""
    if prop_md_path and prop_md_path.is_file():
        try:
            raw_md = prop_md_path.read_text(encoding="utf-8", errors="replace").strip()
            prop_md_text = raw_md[:6000] + ("\n\n...(troncato)" if len(raw_md) > 6000 else "")
        except Exception:
            prop_md_text = ""

    added_lines = 0
    removed_lines = 0
    hunks_count = 0
    diff_files: List[str] = []
    is_destructive_patch = False
    if patch_path and patch_path.is_file():
        try:
            raw_diff = patch_path.read_text(encoding="utf-8", errors="replace")
            diff_info = _parse_unified_diff(raw_diff)
            added_lines = int(diff_info.get("added_lines") or 0)
            removed_lines = int(diff_info.get("removed_lines") or 0)
            hunks_count = int(diff_info.get("hunks_count") or 0)
            diff_files = list(diff_info.get("files") or [])
            is_destructive_patch = _is_destructive_diff(diff_info)
        except Exception:
            is_destructive_patch = False

    all_files: List[str] = []
    seen_f: set[str] = set()
    candidates: List[str] = list(files or ())
    candidates.extend(diff_files)
    if prop_md_text:
        candidates.extend(_extract_paths_from_proposal_md(prop_md_text))
    if isinstance(prop_entry, dict) and prop_entry.get("target_path"):
        candidates.append(str(prop_entry.get("target_path")))
    for fp in candidates:
        norm = str(fp or "").strip().replace("\\", "/").lstrip("./")
        if norm and norm not in seen_f:
            seen_f.add(norm)
            all_files.append(norm)

    risk = classify_target_paths(all_files, engine_root=eng)
    yellow_set = set(risk.get("yellow_paths") or [])
    ordered_files = list(risk.get("yellow_paths") or []) + list(risk.get("green_paths") or [])

    cfg = load_config()
    max_added = int(cfg.get("large_patch_max_added_lines", 150))
    max_total = int(cfg.get("large_patch_max_total_lines", 200))
    is_large_patch = bool(
        (added_lines > max_added) or ((added_lines + removed_lines) > max_total)
    )

    eff_kind = str(kind or "").strip().lower()
    if not eff_kind:
        low_head = f"{title}\n{summary}".lower()
        if any(k in low_head for k in ("repo non pulito", "dirty", "branch '", "rimandata")) and not prop_md_text and not pid_short:
            eff_kind = "dirty_tree"
        elif prop_md_text or pid_short or ("corsia gialla" in combined.lower()):
            eff_kind = "yellow_proposal"
        else:
            eff_kind = "generic"

    extracted_problem, extracted_fix = _extract_problem_and_fix_from_proposal_md(prop_md_text)
    problem_summary = str(problem or "").strip() or extracted_problem or str(summary or "").strip()
    details_clean = str(details or "").strip()
    is_details_path_dump = details_clean.lower().startswith("target ")
    fix_summary = str(fix or "").strip() or extracted_fix
    if not fix_summary and details_clean and details_clean != problem_summary and not is_details_path_dump:
        fix_summary = details_clean

    block_reason = str(reason or "").strip()
    if not block_reason:
        r_parts: List[str] = []
        if risk.get("reasons"):
            r_parts.extend(str(r) for r in risk["reasons"][:3])
        if is_destructive_patch:
            r_parts.append("Operazione potenzialmente distruttiva (eliminazione file o rimozione consistente di codice esistente).")
        if is_large_patch:
            r_parts.append("Modifica ampia (probabile cambio architetturale o nuova funzionalità estesa).")
        if r_parts:
            block_reason = " · ".join(r_parts)
        elif eff_kind == "dirty_tree":
            block_reason = "Repository con modifiche locali non ancora salvate o su branch diverso da main."
        elif eff_kind == "yellow_proposal":
            block_reason = "Richiede la tua conferma prima di procedere."
        else:
            block_reason = "Richiede la tua conferma prima di procedere."

    prop_title = str((prop_entry or {}).get("title") or "").strip()
    severity = str((prop_entry or {}).get("severity") or "").strip()
    occurrences = int((prop_entry or {}).get("occurrences") or 0) if isinstance(prop_entry, dict) else 0

    return {
        "kind": eff_kind,
        "bundle_id": bid,
        "proposal_id": pid_short,
        "proposal_folder": folder_name,
        "proposal_title": prop_title,
        "client_alias": client_alias,
        "severity": severity,
        "occurrences": occurrences,
        "block_reason": block_reason,
        "problem_summary": problem_summary,
        "fix_summary": fix_summary,
        "proposal_markdown": prop_md_text,
        "added_lines": added_lines,
        "removed_lines": removed_lines,
        "hunks_count": hunks_count,
        "is_large_patch": is_large_patch,
        "is_destructive_patch": is_destructive_patch,
        "files": [{"path": p, "lane": "yellow" if p in yellow_set else "green"} for p in ordered_files],
        "yellow_paths": list(risk.get("yellow_paths") or []),
        "green_paths": list(risk.get("green_paths") or []),
        "proposal_md_path": str(prop_md_path) if (prop_md_path and prop_md_path.is_file()) else "",
        "patch_diff_path": str(patch_path) if (patch_path and patch_path.is_file()) else "",
        "log_path": str(eng / "Manutentore" / "OTTIMIZZAZIONI_APPLICATE.md"),
        "can_approve": bool(eff_kind == "yellow_proposal" and (bid or pid_short or prop_md_text)),
    }


def remove_sys004_bacheca_entries(user_root: Path, needles: Sequence[str] = ()) -> Dict[str, Any]:
    """Rimuove selettivamente le righe [SYS-004 Ottimizzazione] corrispondenti dalla bacheca locale."""
    fpath = Path(user_root).expanduser().resolve() / "notifiche" / "notifica_bacheca_agente_locale.md"
    if not fpath.is_file():
        return {"ok": True, "removed": 0, "remaining": 0}
    raw = fpath.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    clean_needles = [str(n or "").strip().lower() for n in needles if str(n or "").strip()]
    kept: List[str] = []
    removed = 0
    for ln in lines:
        low = ln.lower()
        is_sys004 = "[sys-004 ottimizzazione]" in low
        if is_sys004 and (not clean_needles or any(nd in low for nd in clean_needles)):
            removed += 1
            continue
        kept.append(ln)
    new_text = ("\n".join(kept).strip() + "\n") if any(x.strip() for x in kept) else ""
    _atomic_write_text(fpath, new_text)
    return {"ok": True, "removed": removed, "remaining": len([x for x in kept if x.strip()])}


def record_proposal_decision_in_manifest(
    engine_root: Path,
    bundle_id: str,
    proposal_id: str,
    status: str,
    note: str = "",
    event_id: Optional[int] = None,
    commit_sha: str = "",
) -> Dict[str, Any]:
    """Registra la decisione del Manutentore (approved|rejected) dentro manifest.json del bundle locale."""
    bid = str(bundle_id or "").strip()
    pid = str(proposal_id or "").strip()
    if not bid or not pid:
        return {"ok": False, "error": "missing_bundle_or_proposal_id"}
    inbox_dir = workspace_paths.get_maintainer_proposals_inbox_dir(engine_root=engine_root)
    mf = inbox_dir / bid / "manifest.json"
    if not mf.is_file():
        return {"ok": False, "error": "manifest_not_found", "path": str(mf)}
    try:
        m = json.loads(mf.read_text(encoding="utf-8-sig"))
        if not isinstance(m, dict):
            return {"ok": False, "error": "manifest_invalid"}
    except Exception as exc:
        return {"ok": False, "error": f"manifest_read_error: {exc}"}
    decs = m.setdefault("proposal_decisions", {})
    if not isinstance(decs, dict):
        decs = {}
        m["proposal_decisions"] = decs
    decs[pid] = {
        "status": str(status or "").strip().lower(),
        "at": now_iso(),
        "note": str(note or "").strip(),
        "event_id": int(event_id) if event_id is not None else None,
        "commit_sha": str(commit_sha or "").strip(),
    }
    _atomic_write_json(mf, m)
    if bid.startswith("AGY-CHANGELOG-") or str(m.get("source") or "").strip().lower() == "antigravity_changelog":
        try:
            ct_mod = _load_changelog_tracker_module(engine_root)
            if ct_mod is not None:
                ct_mod.record_proposal_decision(
                    engine_root=engine_root,
                    bundle_id=bid,
                    proposal_id=pid,
                    status=decs[pid]["status"],
                    note=str(note or "").strip(),
                    commit_sha=str(commit_sha or "").strip(),
                )
        except Exception:
            pass
    return {"ok": True, "manifest_path": str(mf), "proposal_id": pid, "status": decs[pid]["status"]}


def record_decision_result(
    engine_root: Path,
    user_root: Path,
    *,
    event_id: int,
    status: str,
    message: str,
    commit_sha: str = "",
    published: bool = False,
    note: str = "",
    bundle_id: str = "",
    proposal_id: str = "",
    state_db: Optional[Path] = None,
) -> Dict[str, Any]:
    """Aggiorna lo stato `opt_decision` su watcher_state.sqlite, manifest.json e bacheca locale."""
    for watcher_dir in (engine_root / "tools" / "watcher", _ENGINE_ROOT_DEFAULT / "tools" / "watcher"):
        if watcher_dir.is_dir() and str(watcher_dir) not in sys.path:
            sys.path.insert(0, str(watcher_dir))
    import state_store  # type: ignore

    db_path = Path(state_db).expanduser().resolve() if state_db else state_store.get_default_state_db(user_root)
    store = state_store.WatcherStateStore(db_path)
    evs = store.recent_events(unread_only=False, limit=200)
    ev = next((x for x in evs if int(x.get("id") or 0) == int(event_id)), None)
    prev_dec: Dict[str, Any] = {}
    if isinstance(ev, dict):
        pl = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if isinstance(pl.get("opt_decision"), dict):
            prev_dec = dict(pl["opt_decision"])

    ts = now_iso()
    st_clean = str(status or "").strip().lower()
    if st_clean not in ("approved", "rejected", "error"):
        st_clean = "error"
    eff_bid = str(bundle_id or prev_dec.get("bundle_id") or "").strip()
    eff_pid = str(proposal_id or prev_dec.get("proposal_id") or "").strip()
    eff_note = str(note or prev_dec.get("note") or "").strip()

    new_dec = {
        **prev_dec,
        "status": st_clean,
        "decision": prev_dec.get("decision") or ("approve" if st_clean == "approved" else ("reject" if st_clean == "rejected" else "approve")),
        "bundle_id": eff_bid,
        "proposal_id": eff_pid,
        "note": eff_note,
        "commit_sha": str(commit_sha or prev_dec.get("commit_sha") or "").strip(),
        "published": bool(published or prev_dec.get("published", False)),
        "message": str(message or "").strip(),
        "updated_at": ts,
        "completed_at": ts,
    }
    store.update_event_payload(int(event_id), {"opt_decision": new_dec})
    store.mark_read(int(event_id))

    manifest_res: Optional[Dict[str, Any]] = None
    bacheca_res: Optional[Dict[str, Any]] = None
    if st_clean in ("approved", "rejected"):
        if eff_bid and eff_pid:
            manifest_res = record_proposal_decision_in_manifest(
                engine_root=engine_root,
                bundle_id=eff_bid,
                proposal_id=eff_pid,
                status=st_clean,
                note=eff_note,
                event_id=int(event_id),
                commit_sha=new_dec["commit_sha"],
            )
        bacheca_res = remove_sys004_bacheca_entries(user_root, [eff_pid, eff_bid])

    return {
        "ok": True,
        "event_id": int(event_id),
        "opt_decision": new_dec,
        "manifest": manifest_res,
        "bacheca": bacheca_res,
    }


def notify_maintainer_blocked(
    engine_root: Path,
    user_root: Path,
    title: str,
    body: str,
    details: str = "",
    send_toast: bool = True,
    write_bacheca: bool = True,
    record_watcher_event: bool = True,
    state_db: Optional[Path] = None,
    bundle_id: str = "",
    proposal_id: str = "",
    kind: str = "",
    reason: str = "",
    problem: str = "",
    fix: str = "",
    files: Sequence[str] = (),
) -> Dict[str, Any]:
    """Notifica proattivamente il Manutentore su proposte Corsia Gialla, test falliti o repo sporco."""
    for watcher_dir in (engine_root / "tools" / "watcher", _ENGINE_ROOT_DEFAULT / "tools" / "watcher"):
        if watcher_dir.is_dir() and str(watcher_dir) not in sys.path:
            sys.path.insert(0, str(watcher_dir))

    review_ctx = resolve_proposal_review_context(
        engine_root=engine_root,
        bundle_id=bundle_id,
        proposal_id=proposal_id,
        title=title,
        summary=body,
        details=details,
        kind=kind,
        reason=reason,
        problem=problem,
        fix=fix,
        files=files,
    )

    event_id: Optional[int] = None
    event_err = ""
    if record_watcher_event:
        try:
            import state_store  # type: ignore
            db_path = Path(state_db).expanduser().resolve() if state_db else state_store.get_default_state_db(user_root)
            store = state_store.WatcherStateStore(db_path)
            ts_ms = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)
            ev_id, _ins = store.record_event(
                source="auto_optimizer",
                account="maintainer",
                external_id=f"sys004_blocked_{ts_ms}",
                title=title.strip()[:180],
                action="notify_only",
                rule_id="sys004_blocked",
                status="unread",
                wakeup_status="completed",
                payload={
                    "summary": body.strip(),
                    "details": details.strip(),
                    "log_path": str(engine_root / "Manutentore" / "OTTIMIZZAZIONI_APPLICATE.md"),
                    "optimizer_review": review_ctx,
                },
            )
            event_id = int(ev_id)
        except Exception as exc:
            event_err = str(exc)

    toast_res: Optional[Dict[str, Any]] = None
    if send_toast:
        try:
            import win_notify  # type: ignore
            launch_url: Optional[str] = None
            if event_id is not None:
                try:
                    ui_url_file = workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_ui.url"
                    if ui_url_file.is_file():
                        ui_url = ui_url_file.read_text(encoding="utf-8", errors="replace").strip()
                        if ui_url.startswith("http://"):
                            launch_url = f"{ui_url.rstrip('/')}/?event={event_id}"
                except Exception:
                    launch_url = None
            toast_res = win_notify.send_windows_toast(
                title=title.strip()[:120],
                body=body.strip()[:220],
                body2=details.strip()[:180] if details.strip() else None,
                launch_url=launch_url,
            )
        except Exception as exc:
            toast_res = {"ok": False, "error": str(exc)}

    bacheca_written = False
    bacheca_err = ""
    if write_bacheca:
        try:
            from tools import bacheca_manager
            msg = f"[SYS-004 Ottimizzazione] {title.strip()}: {body.strip()}"
            if details.strip():
                msg += f" — {details.strip()[:300]}"
            bacheca_manager.write_notifications(
                user_root=user_root,
                target="locale",
                message=msg,
                append=True,
                git_commit=False,
                push=False,
            )
            bacheca_written = True
        except Exception as exc:
            bacheca_err = str(exc)

    return {
        "ok": True,
        "event_id": event_id,
        "event_error": event_err,
        "toast": toast_res,
        "bacheca_written": bacheca_written,
        "bacheca_error": bacheca_err,
    }


def set_drop_key(
    engine_root: Path,
    user_root: Path,
    drop_key: Optional[str] = None,
    relay_url: Optional[str] = None,
    from_seed: Optional[Path | str] = None,
) -> Dict[str, Any]:
    """Salva `optimizer.drop_key` (e opz. `relay_url`) in `<USER_ROOT>/config/local_machine.json`."""
    eff_key = str(drop_key or "").strip()
    eff_relay = str(relay_url or "").strip()

    if from_seed:
        seed_path = Path(from_seed).expanduser()
        if not seed_path.is_file():
            return {"ok": False, "error": "seed_not_found", "seed_path": str(seed_path)}
        try:
            seed_data = json.loads(seed_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            return {"ok": False, "error": f"seed_read_error: {exc}", "seed_path": str(seed_path)}
        if not isinstance(seed_data, dict):
            return {"ok": False, "error": "seed_invalid_json", "seed_path": str(seed_path)}
        if not eff_key:
            eff_key = str(seed_data.get("drop_key") or "").strip()
        if not eff_relay:
            eff_relay = str(seed_data.get("relay_url") or "").strip()

    if len(eff_key) < 8:
        return {"ok": False, "error": "invalid_drop_key", "detail": "La drop_key deve contenere almeno 8 caratteri."}

    local_cfg = workspace_paths.load_local_machine_config(user_root=user_root, engine_root=engine_root)
    opt = dict(local_cfg.get("optimizer") or {}) if isinstance(local_cfg.get("optimizer"), dict) else {}
    opt["drop_key"] = eff_key
    if eff_relay:
        opt["relay_url"] = eff_relay.rstrip("/")
    elif not str(opt.get("relay_url") or "").strip():
        opt["relay_url"] = DEFAULT_RELAY_URL
    local_cfg["optimizer"] = opt
    cfg_path = workspace_paths.save_local_machine_config(local_cfg, user_root=user_root, engine_root=engine_root)

    masked = f"{eff_key[:6]}...{eff_key[-4:]}" if len(eff_key) >= 12 else "****"
    return {
        "ok": True,
        "config_path": str(cfg_path),
        "relay_url": opt["relay_url"],
        "drop_key_masked": masked,
    }


def trigger_local_optimization(
    engine_root: Path,
    user_root: Path,
    model: str = "pro",
    limit: int = 40,
) -> Dict[str, Any]:
    """Avvia localmente su Antigravity del PC utente la sessione di ottimizzazione SYS-004."""
    for watcher_dir in (engine_root / "tools" / "watcher", _ENGINE_ROOT_DEFAULT / "tools" / "watcher"):
        if watcher_dir.is_dir() and str(watcher_dir) not in sys.path:
            sys.path.insert(0, str(watcher_dir))
    try:
        import wakeup_adapter  # type: ignore
    except Exception as exc:
        return {"ok": False, "error": f"wakeup_adapter_unavailable: {exc}"}

    prompt = (
        f"{OPTIMIZER_MARKER} Fai partire l'ottimizzazione generale seguendo rigorosamente "
        f"`Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/PROCEDURA.md` "
        f"(limit={int(limit)}). Rileva il ruolo da `prepare --json`, analizza le chat nuove in locale, "
        f"applica eventuali miglioramenti locali utente, impacchetta e invia le proposte tecniche Engine sanitizzate, "
        f"e aggiorna il cursore `mark-analyzed`."
    )
    return wakeup_adapter.create_antigravity_conversation(
        prompt=prompt,
        title="Ottimizzazione generale sistema (SYS-004)",
        model=model,
        tags=["sys004", "optimizer"],
        timeout=20,
    )


def inspect_workpack(
    engine_root: Path,
    user_root: Path,
    top: int = 8,
    conv_id: Optional[str] = None,
    bucket: Optional[str] = None,
    include_excerpt: bool = False,
    min_friction: int = 0,
) -> Dict[str, Any]:
    wp_path = workspace_paths.get_optimizer_workpack_path(user_root=user_root, engine_root=engine_root)
    if not wp_path.is_file():
        return {"ok": False, "error": "workpack_not_found", "workpack_path": str(wp_path)}
    try:
        wp = json.loads(wp_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"workpack_read_error: {exc}", "workpack_path": str(wp_path)}

    buckets = wp.get("buckets") or {}
    if conv_id:
        needle = conv_id.strip().lower()
        all_sessions: List[Dict[str, Any]] = []
        for bname in ("existing_skill_or_proc", "no_skill_or_proc", "clean"):
            all_sessions.extend(buckets.get(bname) or [])
        match = next((s for s in all_sessions if str(s.get("conv_id") or "").lower() == needle), None)
        if not match:
            match = next((s for s in all_sessions if str(s.get("conv_id") or "").lower().startswith(needle)), None)
        if not match:
            return {"ok": False, "error": "conv_id_not_found", "conv_id": conv_id}
        return {
            "ok": True,
            "mode": "single",
            "workpack_path": str(wp_path),
            "client_alias": wp.get("client_alias"),
            "base_engine_commit": wp.get("base_engine_commit"),
            "session": match,
        }

    if bucket:
        pool = list(buckets.get(bucket) or [])
    else:
        pool = list(buckets.get("existing_skill_or_proc") or []) + list(buckets.get("no_skill_or_proc") or [])

    if min_friction > 0:
        pool = [s for s in pool if int(s.get("friction_score") or 0) >= int(min_friction)]

    pool.sort(
        key=lambda s: (int(s.get("friction_score") or 0), int(s.get("errors_count") or 0), int(s.get("turns_count") or 0)),
        reverse=True,
    )
    selected = pool[: max(1, int(top))]
    compact: List[Dict[str, Any]] = []
    for s in selected:
        err_snippets: List[Dict[str, Any]] = []
        for st in (s.get("pseudo_excerpt") or []):
            if st.get("role") == "tool_error":
                err_snippets.append({
                    "step": st.get("step"),
                    "exit_code": st.get("exit_code"),
                    "text": str(st.get("text") or "").replace("\n", " ")[:240],
                })
        item: Dict[str, Any] = {
            "conv_id": s.get("conv_id"),
            "bucket": s.get("bucket"),
            "is_dev_task": s.get("is_dev_task"),
            "friction_score": s.get("friction_score"),
            "errors_count": s.get("errors_count"),
            "retries_count": s.get("retries_count"),
            "turns_count": s.get("turns_count"),
            "detected_skills": s.get("detected_skills") or [],
            "detected_procedures": s.get("detected_procedures") or [],
            "detected_tools": s.get("detected_tools") or [],
            "first_prompt_sanitized": s.get("first_prompt_sanitized") or "",
            "error_snippets": err_snippets[:4],
        }
        if include_excerpt:
            item["pseudo_excerpt"] = s.get("pseudo_excerpt") or []
        compact.append(item)

    return {
        "ok": True,
        "mode": "top",
        "workpack_path": str(wp_path),
        "client_alias": wp.get("client_alias"),
        "base_engine_commit": wp.get("base_engine_commit"),
        "counts": wp.get("counts") or {},
        "auto_proc_clusters": wp.get("auto_proc_clusters") or [],
        "pending_signals": wp.get("pending_signals") or [],
        "sessions": compact,
    }


def format_inspect_text(res: Dict[str, Any]) -> str:
    if not res.get("ok"):
        return json.dumps(res, ensure_ascii=False, indent=2)

    lines: List[str] = []
    if res.get("mode") == "single":
        s = res["session"]
        lines.append(f"=== SESSIONE {s.get('conv_id')} ===")
        lines.append(
            f"bucket={s.get('bucket')} | is_dev_task={s.get('is_dev_task')} | "
            f"score={s.get('friction_score')} | errs={s.get('errors_count')} | "
            f"retries={s.get('retries_count')} | turns={s.get('turns_count')}"
        )
        lines.append(f"detected_skills: {s.get('detected_skills') or []}")
        lines.append(f"detected_procedures: {s.get('detected_procedures') or []}")
        lines.append(f"detected_tools: {s.get('detected_tools') or []}")
        if s.get("anomalous_file_reads"):
            lines.append(f"anomalous_file_reads: {s.get('anomalous_file_reads')}")
        lines.append(f"first_prompt: {str(s.get('first_prompt_sanitized') or '').replace(chr(10), ' ')[:260]}")
        lines.append("--- PSEUDO_EXCERPT ---")
        for st in (s.get("pseudo_excerpt") or []):
            role = st.get("role")
            step = st.get("step")
            if role == "tool_error":
                lines.append(f"[step {step} TOOL_ERROR exit={st.get('exit_code')}] {str(st.get('text') or '')[:500]}")
            elif role == "user":
                lines.append(f"[step {step} USER] {str(st.get('text') or '')[:500]}")
            else:
                tcalls = st.get("tool_calls") or []
                t_desc = ", ".join(f"{tc.get('name')}({list((tc.get('args') or {}).keys())})" for tc in tcalls)
                txt = str(st.get("text") or "").replace("\n", " ")[:240]
                lines.append(f"[step {step} ASSISTANT] tools=[{t_desc}] {txt}".strip())
        return "\n".join(lines)

    counts = res.get("counts") or {}
    lines.append(
        f"WORKPACK: client={res.get('client_alias')} | commit={res.get('base_engine_commit')} | "
        f"new={counts.get('new_sessions_found', 0)} (existing={counts.get('existing_skill_or_proc', 0)}, "
        f"no_skill={counts.get('no_skill_or_proc', 0)}, clean={counts.get('clean', 0)}, "
        f"skipped_dev={counts.get('skipped_dev', 0)})"
    )
    for idx, s in enumerate(res.get("sessions") or [], 1):
        lines.append(
            f"\n#{idx} {s.get('conv_id')} | bucket={s.get('bucket')} | dev={s.get('is_dev_task')} | "
            f"score={s.get('friction_score')} | errs={s.get('errors_count')} | "
            f"retries={s.get('retries_count')} | turns={s.get('turns_count')}"
        )
        lines.append(f"  skills={s.get('detected_skills')} | procs={s.get('detected_procedures')}")
        lines.append(f"  tools={s.get('detected_tools')}")
        prompt_preview = str(s.get("first_prompt_sanitized") or "").replace("\n", " ")[:220]
        lines.append(f"  prompt: {prompt_preview}")
        for es in (s.get("error_snippets") or []):
            lines.append(f"  [err step={es.get('step')} exit={es.get('exit_code')}]: {es.get('text')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 5. CLI
# ---------------------------------------------------------------------------
# 6b. Helper Deterministico Cross-Diff (`analyze-bundle`)
# ---------------------------------------------------------------------------

_DIFF_SYMBOL_RES = (
    re.compile(r"\bdef\s+([a-zA-Z_][a-zA-Z0-9_]{2,})\b"),
    re.compile(r"\bfunction\s+([a-zA-Z_][a-zA-Z0-9_]{2,})\b"),
    re.compile(r"(?<![A-Za-z0-9_-])(--[a-z][a-z0-9_-]{2,})\b"),
    re.compile(r"\b([A-Z][A-Z0-9_]{5,})\b"),
)


def _run_git_ro(engine_root: Path, args: List[str], timeout: int = 8) -> Tuple[int, str, str]:
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            ["git", "-C", str(engine_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=cflags,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or ""), (proc.stderr or "")
    except Exception as exc:
        return 1, "", str(exc)


def _parse_unified_diff(diff_text: str) -> Dict[str, Any]:
    files_order: List[str] = []
    files_set: set = set()
    deleted_files: List[str] = []
    added_lines = 0
    removed_lines = 0
    hunks: List[Dict[str, Any]] = []
    symbols_by_file: Dict[str, List[str]] = {}

    cur_file = ""
    cur_hunk: Optional[Dict[str, Any]] = None

    def _register_file(raw_path: str) -> str:
        p = raw_path.strip().split("\t")[0].strip()
        if p.startswith("a/") or p.startswith("b/"):
            p = p[2:]
        p = p.replace("\\", "/").lstrip("/")
        if p and p != "/dev/null" and p != "dev/null":
            if p not in files_set:
                files_set.add(p)
                files_order.append(p)
            return p
        return ""

    for line in diff_text.splitlines():
        if line.startswith("--- "):
            f = _register_file(line[4:])
            if f:
                cur_file = f
            cur_hunk = None
        elif line.startswith("+++ "):
            raw_plus = line[4:].strip().split("\t")[0].strip()
            if raw_plus in ("/dev/null", "dev/null") and cur_file and cur_file not in deleted_files:
                deleted_files.append(cur_file)
            f = _register_file(line[4:])
            if f:
                cur_file = f
            cur_hunk = None
        elif line.startswith("@@ "):
            cur_hunk = {
                "file": cur_file,
                "header": line.strip(),
                "anchors": [],
            }
            hunks.append(cur_hunk)
        elif line.startswith("+") and not line.startswith("+++ "):
            added_lines += 1
            body = line[1:]
            if cur_file:
                syms = symbols_by_file.setdefault(cur_file, [])
                for rx in _DIFF_SYMBOL_RES:
                    for m in rx.finditer(body):
                        tok = m.group(1)
                        if tok not in syms and len(syms) < 25:
                            syms.append(tok)
        elif line.startswith("-") and not line.startswith("--- "):
            removed_lines += 1
            body_s = line[1:].strip()
            if cur_hunk is not None and len(body_s) >= 18 and len(cur_hunk["anchors"]) < 3:
                cur_hunk["anchors"].append(body_s[:140])
        elif line.startswith(" "):
            body_s = line[1:].strip()
            if cur_hunk is not None and len(body_s) >= 18 and len(cur_hunk["anchors"]) < 3:
                cur_hunk["anchors"].append(body_s[:140])

    return {
        "files": files_order,
        "deleted_files": deleted_files,
        "added_lines": added_lines,
        "removed_lines": removed_lines,
        "hunks_count": len(hunks),
        "hunks": hunks,
        "symbols_by_file": symbols_by_file,
    }


def _is_destructive_diff(diff_info: Dict[str, Any]) -> bool:
    """Rileva deterministicamente eliminazioni di file o rimozioni consistenti di codice/regole."""
    if diff_info.get("deleted_files"):
        return True
    removed = int(diff_info.get("removed_lines") or 0)
    added = int(diff_info.get("added_lines") or 0)
    return removed >= 40 and removed > (added * 1.5)


def _extract_paths_from_proposal_md(text: str) -> List[str]:
    found: List[str] = []
    seen: set = set()
    rx = re.compile(
        r"`((?:Skills|tools|Procedure|docs_sidecar|docx_preview_sidecar|installer|\.agents)[/\\][A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+|(?:email_tool|calendar_tool|docs_sidecar|gmail_tool|AGENTS)\.(?:py|md))`"
    )
    for m in rx.finditer(text or ""):
        norm = m.group(1).replace("\\", "/").lstrip("/")
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)
    return found


def analyze_bundle(bundle_dir: Path, engine_root: Path) -> Dict[str, Any]:
    """Analisi deterministica cross-diff di un bundle rispetto a HEAD su main (0 token LLM)."""
    bdir = Path(bundle_dir).expanduser().resolve()
    eng = Path(engine_root).expanduser().resolve()
    mf_path = bdir / "manifest.json"
    if not mf_path.is_file():
        return {"ok": False, "error": f"manifest.json non trovato in {bdir}"}
    try:
        manifest = json.loads(mf_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"ok": False, "error": f"manifest.json invalido: {exc}"}

    base_engine_commit = str(manifest.get("base_engine_commit") or "").strip()
    source_main_commit = str(manifest.get("source_main_commit") or "").strip()
    created_at = str(manifest.get("created_at") or "").strip()
    head_info = get_git_info(eng)

    resolved_base_commit = ""
    base_resolution_mode = "date_fallback"
    for cand, mode in ((source_main_commit, "exact_source_main"), (base_engine_commit, "exact_base_commit")):
        if cand:
            rc, _, _ = _run_git_ro(eng, ["cat-file", "-e", f"{cand}^{{commit}}"])
            if rc == 0:
                resolved_base_commit = cand
                base_resolution_mode = mode
                break

    since_cutoff = ""
    if created_at:
        try:
            dt = datetime.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            since_cutoff = (dt - datetime.timedelta(days=3)).strftime("%Y-%m-%d")
        except Exception:
            since_cutoff = ""

    props_dir = bdir / "proposals"
    proposals_report: List[Dict[str, Any]] = []
    if props_dir.is_dir():
        for entry in sorted(props_dir.iterdir()):
            if not entry.is_dir():
                continue
            prop_md = entry / "PROPOSAL.md"
            pmeta = _parse_proposal_metadata(prop_md) if prop_md.is_file() else {
                "title": entry.name, "kind": "", "target_path": "", "severity": "medium", "occurrences": 1
            }
            md_text = prop_md.read_text(encoding="utf-8", errors="replace") if prop_md.is_file() else ""
            patch_path = entry / "patch.diff"
            has_patch = patch_path.is_file()

            diff_info: Dict[str, Any] = {
                "files": [], "added_lines": 0, "removed_lines": 0,
                "hunks_count": 0, "hunks": [], "symbols_by_file": {},
            }
            git_apply_clean = False
            git_apply_ignore_ws_clean = False
            git_apply_errors: List[str] = []

            if has_patch:
                diff_txt = patch_path.read_text(encoding="utf-8", errors="replace")
                diff_info = _parse_unified_diff(diff_txt)
                rc_a, _, err_a = _run_git_ro(eng, ["apply", "--check", "--verbose", str(patch_path)], timeout=10)
                git_apply_clean = (rc_a == 0)
                if not git_apply_clean:
                    git_apply_errors = [l.strip() for l in err_a.splitlines() if l.strip()][:12]
                    rc_ws, _, _ = _run_git_ro(eng, ["apply", "--check", "--ignore-whitespace", str(patch_path)], timeout=10)
                    git_apply_ignore_ws_clean = (rc_ws == 0)

            new_files: List[str] = []
            files_sub = entry / "files"
            if files_sub.is_dir():
                new_files = sorted(
                    f.relative_to(files_sub).as_posix()
                    for f in files_sub.rglob("*")
                    if f.is_file()
                )

            all_paths: List[str] = []
            for p in ([pmeta.get("target_path", "")] + diff_info["files"] + new_files + (
                _extract_paths_from_proposal_md(md_text) if not has_patch else []
            )):
                pn = str(p or "").strip().replace("\\", "/").lstrip("/")
                if pn and pn not in all_paths:
                    all_paths.append(pn)

            risk = classify_target_paths(all_paths, engine_root=eng)
            lane = risk["lane"]
            is_mixed = bool(risk["green_paths"] and risk["yellow_paths"])
            cfg_ab = load_config()
            max_added = int(cfg_ab.get("large_patch_max_added_lines", 150))
            max_total = int(cfg_ab.get("large_patch_max_total_lines", 200))
            total_changed = int(diff_info["added_lines"]) + int(diff_info["removed_lines"])
            is_large = (int(diff_info["added_lines"]) > max_added) or (total_changed > max_total)
            is_destructive = _is_destructive_diff(diff_info)
            promoted_destructive_to_yellow = False
            if is_destructive and lane == "green":
                lane = "yellow"
                promoted_destructive_to_yellow = True
                risk["reasons"].append(
                    "Operazione potenzialmente distruttiva (eliminazione file o rimozione consistente di codice esistente)."
                )
            promoted_large_to_yellow = False
            if is_large and lane == "green":
                lane = "yellow"
                promoted_large_to_yellow = True
                risk["reasons"].append(
                    f"Modifica ampia (+{diff_info['added_lines']}/-{diff_info['removed_lines']} righe > soglia {max_added}/{max_total})"
                )

            files_analysis: List[Dict[str, Any]] = []
            total_syms_checked = 0
            total_syms_present = 0
            total_syms_missing = 0

            for rel_f in all_paths:
                abs_f = eng / rel_f
                exists_on_head = abs_f.is_file()
                head_text = ""
                head_lines_list: List[str] = []
                head_bytes = 0
                if exists_on_head:
                    try:
                        head_bytes = abs_f.stat().st_size
                        head_text = abs_f.read_text(encoding="utf-8", errors="replace")
                        head_lines_list = head_text.splitlines()
                    except OSError:
                        pass

                recent_commits: List[str] = []
                diff_stat = ""
                if resolved_base_commit:
                    rc_l, out_l, _ = _run_git_ro(
                        eng,
                        ["log", "--date=short", "--pretty=format:%h|%ad|%s", f"{resolved_base_commit}..HEAD", "--", rel_f],
                    )
                    if rc_l == 0 and out_l.strip():
                        recent_commits = [ln.strip() for ln in out_l.splitlines() if ln.strip()][:10]
                    rc_d, out_d, _ = _run_git_ro(eng, ["diff", "--stat", f"{resolved_base_commit}..HEAD", "--", rel_f])
                    if rc_d == 0:
                        diff_stat = out_d.strip()
                else:
                    rc_l, out_l, _ = _run_git_ro(
                        eng,
                        ["log", "-n", "6", "--date=short", "--pretty=format:%h|%ad|%s", "--", rel_f],
                    )
                    if rc_l == 0 and out_l.strip():
                        for ln in out_l.splitlines():
                            parts = ln.strip().split("|", 2)
                            if len(parts) == 3:
                                if not since_cutoff or parts[1] >= since_cutoff:
                                    recent_commits.append(ln.strip())
                        if not recent_commits:
                            recent_commits = [ln.strip() for ln in out_l.splitlines() if ln.strip()][:3]

                syms = diff_info["symbols_by_file"].get(rel_f, [])
                already_present = [s for s in syms if exists_on_head and s in head_text]
                missing_syms = [s for s in syms if s not in already_present]
                total_syms_checked += len(syms)
                total_syms_present += len(already_present)
                total_syms_missing += len(missing_syms)

                hunk_anchors: List[Dict[str, Any]] = []
                if has_patch and not git_apply_clean and exists_on_head:
                    for hk in diff_info["hunks"]:
                        if hk.get("file") != rel_f:
                            continue
                        matched_line = None
                        matched_anchor = ""
                        for anc in hk.get("anchors") or []:
                            for idx_l, hline in enumerate(head_lines_list, 1):
                                if anc in hline:
                                    matched_line = idx_l
                                    matched_anchor = anc[:90]
                                    break
                            if matched_line is not None:
                                break
                        hunk_anchors.append({
                            "header": hk.get("header", ""),
                            "head_line": matched_line,
                            "anchor": matched_anchor,
                        })

                files_analysis.append({
                    "path": rel_f,
                    "exists_on_head": exists_on_head,
                    "head_lines": len(head_lines_list),
                    "head_bytes": head_bytes,
                    "recent_head_commits_to_preserve": recent_commits,
                    "diff_stat_since_base": diff_stat,
                    "already_present_symbols": already_present,
                    "missing_symbols": missing_syms,
                    "hunk_anchors_in_head": hunk_anchors,
                })

            prop_id_short = entry.name.split("-", 2)[0] + "-" + entry.name.split("-", 2)[1] if len(entry.name.split("-")) >= 2 else entry.name
            decisions_map = manifest.get("proposal_decisions") if isinstance(manifest.get("proposal_decisions"), dict) else {}
            maint_dec = decisions_map.get(prop_id_short) or decisions_map.get(entry.name) or None
            dec_status = str((maint_dec or {}).get("status") or "").strip().lower() if isinstance(maint_dec, dict) else ""

            if dec_status in ("approved", "rejected"):
                rec_action = "SKIP_ALREADY_DECIDED"
            elif lane == "yellow":
                if not risk["yellow_paths"]:
                    rec_action = "YELLOW_DESTRUCTIVE_PATCH" if promoted_destructive_to_yellow else "YELLOW_LARGE_PATCH"
                else:
                    rec_action = "YELLOW_ATOMIC_BLOCK"
            elif has_patch and total_syms_checked >= 2 and total_syms_missing == 0:
                rec_action = "LIKELY_ALREADY_RESOLVED"
            elif has_patch and (git_apply_clean or git_apply_ignore_ws_clean):
                rec_action = "GREEN_APPLY_CLEAN"
            elif has_patch:
                rec_action = "GREEN_SEMANTIC_PORT"
            else:
                rec_action = "GREEN_SPEC_ONLY"

            advisory_notes: List[str] = []
            if dec_status in ("approved", "rejected"):
                advisory_notes.append(
                    f"Proposta già decisa dal Manutentore ({dec_status}): salta nei cicli successivi."
                )
            if is_mixed:
                advisory_notes.append(
                    f"Proposta mista Verde+Giallo ({', '.join(risk['yellow_paths'])}): blocco atomico dell'intera proposta con notify-blocked."
                )
            if is_large:
                advisory_notes.append(
                    f"Patch ampia (+{diff_info['added_lines']}/-{diff_info['removed_lines']} righe, soglia micro-fix <= {max_added} aggiunte / {max_total} totali): spostata automaticamente in Corsia Gialla per revisione Manutentore."
                )

            proposals_report.append({
                "id": prop_id_short,
                "folder": entry.name,
                "title": pmeta.get("title") or entry.name,
                "kind": pmeta.get("kind") or "",
                "severity": pmeta.get("severity") or "medium",
                "occurrences": pmeta.get("occurrences") or 1,
                "has_patch": has_patch,
                "added_lines": diff_info["added_lines"],
                "removed_lines": diff_info["removed_lines"],
                "hunks_count": diff_info["hunks_count"],
                "is_large_patch": is_large,
                "is_destructive_patch": is_destructive,
                "git_apply_clean": git_apply_clean,
                "git_apply_ignore_ws_clean": git_apply_ignore_ws_clean,
                "git_apply_errors": git_apply_errors,
                "lane": lane,
                "is_mixed_proposal": is_mixed,
                "green_paths": risk["green_paths"],
                "yellow_paths": risk["yellow_paths"],
                "risk_reasons": risk["reasons"],
                "maintainer_decision": maint_dec,
                "recommended_action": rec_action,
                "advisory_notes": advisory_notes,
                "files": files_analysis,
            })

    return {
        "ok": True,
        "bundle_id": str(manifest.get("bundle_id") or bdir.name),
        "bundle_dir": str(bdir),
        "client_alias": str(manifest.get("client_alias") or ""),
        "created_at": created_at,
        "engine_branch": str(manifest.get("engine_branch") or ""),
        "base_engine_commit": base_engine_commit,
        "source_main_commit": source_main_commit,
        "resolved_base_commit": resolved_base_commit,
        "base_resolution_mode": base_resolution_mode,
        "head_commit": head_info.get("commit", ""),
        "head_branch": head_info.get("branch", ""),
        "proposals_count": len(proposals_report),
        "proposals": proposals_report,
    }


def analyze_inbox_bundles(inbox_dir: Path, engine_root: Path) -> Dict[str, Any]:
    idir = Path(inbox_dir).expanduser().resolve()
    if not idir.is_dir():
        return {"ok": True, "inbox_dir": str(idir), "bundles_analyzed": 0, "bundles": []}
    results: List[Dict[str, Any]] = []
    for entry in sorted(idir.iterdir()):
        if not entry.is_dir():
            continue
        mf = entry / "manifest.json"
        if not mf.is_file():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if m.get("maintainer_status") in ("processed", "archived"):
            continue
        if str(m.get("source") or "").strip().lower() == "antigravity_changelog" or entry.name.startswith("AGY-CHANGELOG-"):
            continue
        results.append(analyze_bundle(entry, engine_root=engine_root))
    return {
        "ok": True,
        "inbox_dir": str(idir),
        "bundles_analyzed": len(results),
        "bundles": results,
    }


def format_analyze_bundle_text(res: Dict[str, Any]) -> str:
    bundles = res.get("bundles") if "bundles" in res else [res]
    lines: List[str] = []
    for b in bundles:
        lines.append(
            f"=== BUNDLE {b.get('bundle_id')} ({b.get('client_alias')}) | base={b.get('base_resolution_mode')} | HEAD={str(b.get('head_commit'))[:8]} ==="
        )
        for p in b.get("proposals") or []:
            lines.append(
                f"  [{p.get('recommended_action')}] {p.get('id')} ({p.get('severity')}, lane={p.get('lane')}, +{p.get('added_lines')}/-{p.get('removed_lines')}) - {p.get('title')}"
            )
            for note in p.get("advisory_notes") or []:
                lines.append(f"    ! {note}")
            for f in p.get("files") or []:
                rc = f.get("recent_head_commits_to_preserve") or []
                lines.append(
                    f"    - {f.get('path')} (exists={f.get('exists_on_head')}, commits_to_preserve={len(rc)}, present_syms={len(f.get('already_present_symbols') or [])}, missing_syms={len(f.get('missing_symbols') or [])})"
                )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 7. CLI Entry Point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="optimizer_engine", description="Motore SYS-004 v2 (Ottimizzazione Generale & Drop-Box Engine)")
    p.add_argument("--engine-root", default=None)
    p.add_argument("--user-root", default=None)
    p.add_argument("--brain-dir", default=None)
    sub = p.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare", help="Scansiona solo le chat nuove e prepara optimizer_workpack.json.")
    p_prep.add_argument("--limit", type=int, default=40)
    p_prep.add_argument("--min-friction", type=int, default=0)
    p_prep.add_argument("--all", action="store_true", dest="include_all")
    p_prep.add_argument("--include-dev", action="store_true")
    p_prep.add_argument("--exclude-conv", default=None)
    p_prep.add_argument("--json", action="store_true")

    p_insp = sub.add_parser("inspect", help="Mostra in modo leggibile le top sessioni o una sessione specifica di optimizer_workpack.json.")
    p_insp.add_argument("--top", type=int, default=8)
    p_insp.add_argument("--min-friction", type=int, default=0)
    p_insp.add_argument("--conv-id", default=None)
    p_insp.add_argument("--bucket", choices=["existing_skill_or_proc", "no_skill_or_proc", "clean"], default=None)
    p_insp.add_argument("--excerpt", action="store_true")
    p_insp.add_argument("--json", action="store_true")

    p_init = sub.add_parser("init-bundle", help="Crea una nuova cartella bundle in <USER_ROOT>/manutentore/engine_proposals/.")
    p_init.add_argument("--client-alias", default=None)
    p_init.add_argument("--json", action="store_true")

    p_pack = sub.add_parser("pack", help="Sanitizza, valida privacy e genera manifest.json del bundle.")
    p_pack.add_argument("--bundle-dir", required=True)
    p_pack.add_argument("--sanitize", action="store_true")
    p_pack.add_argument("--client-alias", default=None)
    p_pack.add_argument("--analyzed-convs", type=int, default=0)
    p_pack.add_argument("--json", action="store_true")

    p_up = sub.add_parser("upload", help="Invia il bundle validato al Drop-Box Cloudflare Worker.")
    p_up.add_argument("--bundle-dir", required=True)
    p_up.add_argument("--relay-url", default=None)
    p_up.add_argument("--drop-key", default=None)
    p_up.add_argument("--dry-run", action="store_true")
    p_up.add_argument("--json", action="store_true")

    p_mk = sub.add_parser("mark-analyzed", help="Aggiorna il cursore delle chat analizzate.")
    p_mk.add_argument("--conv-ids", required=True, help="Lista conv_id separati da virgola.")
    p_mk.add_argument("--bundle-id", default="")
    p_mk.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Mostra stato cursore e bundle locali.")
    p_st.add_argument("--json", action="store_true")

    p_tr = sub.add_parser("trigger-local", help="Avvia la sessione di ottimizzazione locale (per Remote Support).")
    p_tr.add_argument("--model", default="pro")
    p_tr.add_argument("--limit", type=int, default=40)
    p_tr.add_argument("--json", action="store_true")

    p_dk = sub.add_parser("set-drop-key", help="Salva optimizer.drop_key in local_machine.json (da --key o --from-seed).")
    p_dk.add_argument("--key", default=None)
    p_dk.add_argument("--from-seed", default=None)
    p_dk.add_argument("--relay-url", default=None)
    p_dk.add_argument("--json", action="store_true")

    p_pr = sub.add_parser("probe", help="Pre-check a 0 token (ruolo, chat nuove actionable, bundle pending in inbox).")
    p_pr.add_argument("--limit", type=int, default=40)
    p_pr.add_argument("--no-inbox", action="store_true")
    p_pr.add_argument("--check-changelog", action="store_true")
    p_pr.add_argument("--force-changelog", action="store_true")
    p_pr.add_argument("--json", action="store_true")

    p_cr = sub.add_parser("classify-risk", help="Classifica path target in Corsia Verde vs Corsia Gialla.")
    p_cr.add_argument("--paths", required=True, help="Lista path separati da virgola.")
    p_cr.add_argument("--json", action="store_true")

    p_ab = sub.add_parser("analyze-bundle", help="Pre-flight cross-diff deterministico di un bundle o dell'intera inbox rispetto a HEAD.")
    p_ab.add_argument("--bundle-dir", default=None, help="Cartella di un singolo bundle scaricato.")
    p_ab.add_argument("--inbox-dir", default=None, help="Cartella inbox (default: Manutentore/engine_proposals_inbox).")
    p_ab.add_argument("--json", action="store_true")

    p_lr = sub.add_parser("log-run", help="Appende un'entry al diario Manutentore/OTTIMIZZAZIONI_APPLICATE.md.")
    p_lr.add_argument("--trigger", choices=["manual", "watcher_auto"], default="manual")
    p_lr.add_argument("--summary", default="")
    p_lr.add_argument("--applied", action="append", default=[])
    p_lr.add_argument("--skipped", action="append", default=[])
    p_lr.add_argument("--blocked", action="append", default=[])
    p_lr.add_argument("--bundles", default="")
    p_lr.add_argument("--local-convs", type=int, default=0)
    p_lr.add_argument("--tests", default="")
    p_lr.add_argument("--commit", default="")
    p_lr.add_argument("--published", action="store_true")
    p_lr.add_argument("--notes", default="")
    p_lr.add_argument("--input-json", default=None)
    p_lr.add_argument("--log-path", default=None)
    p_lr.add_argument("--json", action="store_true")

    p_nb = sub.add_parser("notify-blocked", help="Invia notifica proattiva al Manutentore (Centro Notifiche + Toast + bacheca).")
    p_nb.add_argument("--title", required=True)
    p_nb.add_argument("--body", required=True)
    p_nb.add_argument("--details", default="")
    p_nb.add_argument("--bundle-id", default="")
    p_nb.add_argument("--proposal-id", default="")
    p_nb.add_argument("--kind", default="")
    p_nb.add_argument("--reason", default="")
    p_nb.add_argument("--problem", default="")
    p_nb.add_argument("--fix", default="")
    p_nb.add_argument("--files", default="")
    p_nb.add_argument("--no-toast", action="store_true")
    p_nb.add_argument("--state-db", default=None)
    p_nb.add_argument("--json", action="store_true")

    p_rd = sub.add_parser("record-decision-result", help="Registra l'esito finale (approved|rejected|error) su watcher_state.sqlite e bacheca.")
    p_rd.add_argument("--event-id", type=int, required=True)
    p_rd.add_argument("--status", choices=["approved", "rejected", "error"], required=True)
    p_rd.add_argument("--message", required=True)
    p_rd.add_argument("--commit", default="")
    p_rd.add_argument("--published", action="store_true")
    p_rd.add_argument("--note", default="")
    p_rd.add_argument("--bundle-id", default="")
    p_rd.add_argument("--proposal-id", default="")
    p_rd.add_argument("--state-db", default=None)
    p_rd.add_argument("--json", action="store_true")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    eng, usr = _resolve_roots(args.engine_root, args.user_root)

    if args.command == "prepare":
        res = prepare_optimization_workpack(
            engine_root=eng,
            user_root=usr,
            limit=args.limit,
            include_all=args.include_all,
            include_dev=args.include_dev,
            brain_dir=args.brain_dir,
            exclude_conv_id=args.exclude_conv,
            min_friction=int(args.min_friction or 0),
        )
    elif args.command == "inspect":
        res = inspect_workpack(
            engine_root=eng,
            user_root=usr,
            top=args.top,
            conv_id=args.conv_id,
            bucket=args.bucket,
            include_excerpt=bool(args.excerpt),
            min_friction=int(args.min_friction or 0),
        )
        if not args.json and res.get("ok"):
            print(format_inspect_text(res))
            return 0
    elif args.command == "init-bundle":
        res = init_bundle(engine_root=eng, user_root=usr, client_alias=args.client_alias)
    elif args.command == "pack":
        res = pack_bundle(
            bundle_dir=Path(args.bundle_dir),
            engine_root=eng,
            user_root=usr,
            sanitize=bool(args.sanitize),
            client_alias=args.client_alias,
            analyzed_conv_count=args.analyzed_convs,
        )
    elif args.command == "upload":
        res = upload_bundle(
            bundle_dir=Path(args.bundle_dir),
            engine_root=eng,
            user_root=usr,
            relay_url=args.relay_url,
            drop_key=args.drop_key,
            dry_run=bool(args.dry_run),
        )
    elif args.command == "mark-analyzed":
        cids = [x.strip() for x in str(args.conv_ids or "").split(",") if x.strip()]
        res = mark_analyzed(
            conv_ids=cids,
            engine_root=eng,
            user_root=usr,
            bundle_id=args.bundle_id,
            brain_dir=args.brain_dir,
        )
    elif args.command == "status":
        res = get_status(engine_root=eng, user_root=usr, brain_dir=args.brain_dir)
    elif args.command == "trigger-local":
        res = trigger_local_optimization(engine_root=eng, user_root=usr, model=args.model, limit=args.limit)
    elif args.command == "set-drop-key":
        res = set_drop_key(
            engine_root=eng,
            user_root=usr,
            drop_key=args.key,
            relay_url=args.relay_url,
            from_seed=args.from_seed,
        )
    elif args.command == "probe":
        res = probe_pending_work(
            engine_root=eng,
            user_root=usr,
            limit=args.limit,
            brain_dir=args.brain_dir,
            check_inbox=not bool(args.no_inbox),
            check_changelog=bool(args.check_changelog or args.force_changelog),
            force_changelog=bool(args.force_changelog),
        )
    elif args.command == "classify-risk":
        plist = [x.strip() for x in str(args.paths or "").split(",") if x.strip()]
        res = classify_target_paths(plist, engine_root=eng)
    elif args.command == "analyze-bundle":
        if args.bundle_dir:
            res = analyze_bundle(Path(args.bundle_dir), engine_root=eng)
        else:
            idir = Path(args.inbox_dir) if args.inbox_dir else workspace_paths.get_maintainer_proposals_inbox_dir(engine_root=eng)
            res = analyze_inbox_bundles(idir, engine_root=eng)
        if not args.json and res.get("ok"):
            print(format_analyze_bundle_text(res))
            return 0
    elif args.command == "log-run":
        payload: Dict[str, Any] = {}
        if args.input_json:
            payload = json.loads(Path(args.input_json).read_text(encoding="utf-8-sig"))
        bundles_list = payload.get("bundles") or [x.strip() for x in str(args.bundles or "").split(",") if x.strip()]
        res = append_optimization_log(
            engine_root=eng,
            trigger=str(payload.get("trigger") or args.trigger),
            summary=str(payload.get("summary") or args.summary),
            applied=payload.get("applied") or args.applied,
            skipped=payload.get("skipped") or args.skipped,
            blocked=payload.get("blocked") or args.blocked,
            bundles=bundles_list,
            local_convs=int(payload.get("local_convs", args.local_convs)),
            tests=str(payload.get("tests") or args.tests),
            commit_sha=str(payload.get("commit_sha") or args.commit),
            published=bool(payload.get("published", args.published)),
            notes=str(payload.get("notes") or args.notes),
            log_path=Path(args.log_path) if args.log_path else None,
        )
    elif args.command == "notify-blocked":
        flist = [x.strip() for x in str(args.files or "").split(",") if x.strip()]
        res = notify_maintainer_blocked(
            engine_root=eng,
            user_root=usr,
            title=args.title,
            body=args.body,
            details=args.details,
            send_toast=not bool(args.no_toast),
            state_db=Path(args.state_db) if args.state_db else None,
            bundle_id=args.bundle_id,
            proposal_id=args.proposal_id,
            kind=args.kind,
            reason=args.reason,
            problem=args.problem,
            fix=args.fix,
            files=flist,
        )
    elif args.command == "record-decision-result":
        res = record_decision_result(
            engine_root=eng,
            user_root=usr,
            event_id=int(args.event_id),
            status=args.status,
            message=args.message,
            commit_sha=args.commit,
            published=bool(args.published),
            note=args.note,
            bundle_id=args.bundle_id,
            proposal_id=args.proposal_id,
            state_db=Path(args.state_db) if args.state_db else None,
        )
    else:
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
