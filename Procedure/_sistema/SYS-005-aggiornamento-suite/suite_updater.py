#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
suite_updater.py - Motore CLI e API per SYS-005 (Aggiornamento & Allineamento Suite).
Supporta l'architettura Dual-Repo Fratelli (back-office-agents-suite/ + back-office-utente-*/)
e il fallback monorepo ./utente/ tramite tools/workspace_paths.py:
- git pull opera ESCLUSIVAMENTE su engine_root (mai sul .git di user_root);
- audit, backup, allineamento a Procedure/_blueprint/ e rollback operano su user_root.
"""

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_WORKSPACE = SCRIPT_DIR.parent.parent.parent
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "config_update.json"
BACKOFFICE_SUITE_PLUGIN_REL = ".agents/plugins/backoffice-suite"
SCADENZE_ORDINI_PLUGIN_REL = ".agents/plugins/scadenze-ordini"
PREVENTIVI_AUTO_PLUGIN_REL = ".agents/plugins/preventivi-auto"
VIDEO_STUDIO_PLUGIN_REL = ".agents/plugins/video-studio"
BACKOFFICE_SUITE_IGNORE_PATTERNS: Tuple[str, ...] = (
    "node_modules",
    ".git",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.log",
    "*.tmp",
    "*.bak",
    "tmp",
    "temp",
    "logs",
    ".DS_Store",
    "Thumbs.db",
)

if str(DEFAULT_WORKSPACE) not in sys.path:
    sys.path.insert(0, str(DEFAULT_WORKSPACE))

from tools.workspace_paths import (
    get_blueprint_dir,
    get_engine_root,
    get_indice_utente_md,
    get_user_backups_dir,
    get_user_config_dir,
    get_user_procedure_dir,
    get_user_root,
    is_external_user_repo,
)


def load_updater_config(ws: Path, config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Carica config_update.json con fallback su valori predefiniti."""
    defaults: Dict[str, Any] = {
        "architecture": "dual-repo-fratelli-with-legacy-fallback",
        "blueprint_dir": "Procedure/_blueprint",
        "user_root_subpaths": {
            "procedures": "procedure",
            "config": "config",
            "archivi": "archivi",
            "notifiche": "notifiche",
            "agents_file": "AGENTS.md",
            "index_file": "procedure/INDICE_UTENTE.md",
            "backups": "backups",
        },
        "user_procedures_dir": "utente/procedure",
        "user_config_dir": "utente/config",
        "user_archivi_dir": "utente/archivi",
        "user_notifiche_dir": "utente/notifiche",
        "user_agents_file": "utente/AGENTS.md",
        "user_index_file": "utente/procedure/INDICE_UTENTE.md",
        "backups_dir": "utente/backups",
        "max_backups": 10,
        "git_remote": "origin",
        "git_branch": "main",
        "git_pull_scope": "engine_only",
    }
    candidates = []
    if config_path:
        candidates.append(Path(config_path))
    candidates.append(ws / "Procedure" / "_sistema" / "SYS-005-aggiornamento-suite" / "config_update.json")
    candidates.append(DEFAULT_CONFIG_PATH)

    for c in candidates:
        if c.is_file():
            with open(c, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    merged_subpaths = dict(defaults["user_root_subpaths"])
                    if isinstance(loaded.get("user_root_subpaths"), dict):
                        merged_subpaths.update(loaded["user_root_subpaths"])
                    defaults.update(loaded)
                    defaults["user_root_subpaths"] = merged_subpaths
                    break
    return defaults


def resolve_paths(
    engine_root: Path,
    cfg: Dict[str, Any],
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Risolve separatamente i percorsi Engine e Utente tramite tools/workspace_paths.py
    (supportando Dual-Repo Fratelli, BACKOFFICE_USER_DIR, --user-root e fallback ./utente/).
    """
    engine = Path(engine_root).expanduser().resolve()
    if user_root is not None:
        user = Path(user_root).expanduser().resolve()
        external = user != (engine / "utente").resolve()
    else:
        user = get_user_root(engine_root=engine).resolve()
        external = is_external_user_repo(engine_root=engine)

    subpaths = cfg.get("user_root_subpaths", {})
    if not isinstance(subpaths, dict):
        subpaths = {}

    cfg_bp = cfg.get("blueprint_dir", "Procedure/_blueprint")
    if isinstance(cfg_bp, str) and cfg_bp.strip() and cfg_bp.strip() != "Procedure/_blueprint":
        blueprint_dir = engine / cfg_bp.strip()
    else:
        blueprint_dir = get_blueprint_dir(engine_root=engine)

    def _resolve_user_path(
        subpath_key: str,
        default_subpath: str,
        legacy_key: str,
        default_legacy: str,
        wp_getter: Any,
    ) -> Path:
        custom_sub = subpaths.get(subpath_key)
        if isinstance(custom_sub, str) and custom_sub.strip() and custom_sub.strip() != default_subpath:
            return user / custom_sub.strip()
        legacy_val = cfg.get(legacy_key)
        if not external and isinstance(legacy_val, str) and legacy_val.strip() and legacy_val.strip() != default_legacy:
            return engine / legacy_val.strip()
        return wp_getter(user_root=user, engine_root=engine)

    user_procedures_dir = _resolve_user_path(
        "procedures", "procedure", "user_procedures_dir", "utente/procedure", get_user_procedure_dir
    )
    user_config_dir = _resolve_user_path(
        "config", "config", "user_config_dir", "utente/config", get_user_config_dir
    )
    user_archivi_dir = _resolve_user_path(
        "archivi",
        "archivi",
        "user_archivi_dir",
        "utente/archivi",
        lambda user_root, engine_root: user_root / "archivi",
    )
    user_notifiche_dir = _resolve_user_path(
        "notifiche",
        "notifiche",
        "user_notifiche_dir",
        "utente/notifiche",
        lambda user_root, engine_root: user_root / "notifiche",
    )
    backups_dir = _resolve_user_path(
        "backups", "backups", "backups_dir", "utente/backups", get_user_backups_dir
    )
    user_index_file = _resolve_user_path(
        "index_file", "procedure/INDICE_UTENTE.md", "user_index_file", "utente/procedure/INDICE_UTENTE.md", get_indice_utente_md
    )
    user_agents_file = _resolve_user_path(
        "agents_file", "AGENTS.md", "user_agents_file", "utente/AGENTS.md", lambda user_root, engine_root: user_root / "AGENTS.md"
    )

    return {
        "engine_root": engine,
        "user_root": user,
        "is_external_user_repo": external,
        "blueprint_dir": blueprint_dir,
        "user_procedures_dir": user_procedures_dir,
        "user_config_dir": user_config_dir,
        "user_archivi_dir": user_archivi_dir,
        "user_notifiche_dir": user_notifiche_dir,
        "backups_dir": backups_dir,
        "user_index_file": user_index_file,
        "user_agents_file": user_agents_file,
        "proc_rel_prefix": "procedure" if external else "utente/procedure",
    }


def load_blueprint_manifest(ws: Path, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Carica Procedure/_blueprint/blueprint_manifest.json dall'Engine."""
    cfg_bp = cfg.get("blueprint_dir", "Procedure/_blueprint")
    if isinstance(cfg_bp, str) and cfg_bp.strip() and cfg_bp.strip() != "Procedure/_blueprint":
        bp_dir = ws / cfg_bp.strip()
    else:
        bp_dir = get_blueprint_dir(engine_root=ws)
    manifest_path = bp_dir / "blueprint_manifest.json"
    if not manifest_path.is_file():
        # Fallback al blueprint del repository engine se ws è isolato
        fallback = get_blueprint_dir(engine_root=DEFAULT_WORKSPACE) / "blueprint_manifest.json"
        if fallback.is_file():
            manifest_path = fallback
        else:
            raise FileNotFoundError(f"Blueprint manifest non trovato: {manifest_path}")
    with open(manifest_path, "r", encoding="utf-8") as f:
        return json.load(f)


def parse_proc_identity(dir_name: str) -> Tuple[str, str]:
    """Estrae (proc_id, slug) da es. PROC-001-calendario-lezioni-chitarra."""
    m = re.match(r"^(PROC-\d+)-(.+)$", dir_name)
    if m:
        return m.group(1), m.group(2)
    return dir_name.upper(), dir_name


def discover_user_procedures(
    ws: Path,
    cfg: Dict[str, Any],
    user_root: Optional[Path] = None,
) -> List[Path]:
    """Elenca le cartelle procedura valide dentro <USER_ROOT>/procedure/."""
    paths = resolve_paths(ws, cfg, user_root=user_root)
    user_proc_root = paths["user_procedures_dir"]
    if not user_proc_root.is_dir():
        return []
    dirs = [
        p for p in sorted(user_proc_root.iterdir(), key=lambda x: x.name)
        if p.is_dir() and not p.name.startswith((".", "_", "__"))
    ]
    return dirs


def legacy_path_pattern(slug: str) -> re.Pattern:
    """Regex restrittiva che individua vecchi riferimenti Procedure/<slug> senza toccare repo esterni."""
    return re.compile(rf"(?<![A-Za-z0-9_\\/])Procedure([/\\]){re.escape(slug)}(?=[/\\\"'`\s]|$)")


def external_legacy_utente_path_pattern(proc_dir_name: str, slug: str) -> re.Pattern:
    """
    Individua riferimenti monorepo `[./]utente/procedure/<proc_dir_name|slug>` quando la procedura
    risiede in un repository utente esterno (Dual-Repo Fratelli).
    Non tocca percorsi tipo `back-office-utente/procedure/...`.
    """
    names = "|".join(dict.fromkeys([re.escape(proc_dir_name), re.escape(slug)]))
    return re.compile(
        rf"(?<![A-Za-z0-9_\\/.-])(\.[/\\])?utente([/\\])procedure\2(?:{names})(?=[/\\\"'`\s)]|$)"
    )


def has_dynamic_engine_root_resolver(py_text: str) -> bool:
    """
    Verifica se lo script Python adotta il pattern canonico di risoluzione dinamica
    `ENGINE_ROOT` / `BACKOFFICE_ENGINE_DIR` / `tools.workspace_paths` definito in
    `Procedure/_blueprint/DIRETTIVE_PROCEDURE.md`.
    """
    if "BACKOFFICE_ENGINE_DIR" in py_text:
        return True
    if "resolve_engine_root_from_script" in py_text or "resolve_engine_root" in py_text:
        return True
    if "tools.workspace_paths" in py_text and "ENGINE_ROOT" in py_text:
        return True
    if "get_engine_root" in py_text and "workspace_paths" in py_text:
        return True
    return False


def imports_engine_tools(py_text: str) -> bool:
    """Rileva import diretti dal package `tools` dell'Engine."""
    return bool(re.search(r"^\s*(?:from\s+tools(?:\.|\s+import)|import\s+tools\b)", py_text, re.MULTILINE))


def audit_single_procedure(
    proc_dir: Path,
    manifest: Dict[str, Any],
    user_agents_text: str,
    user_index_text: str,
    is_external_user_repo_flag: bool = False,
) -> Dict[str, Any]:
    """Confronta una procedura utente rispetto al Blueprint Manifest."""
    proc_id, slug = parse_proc_identity(proc_dir.name)
    auto_fixable: List[Dict[str, str]] = []
    manual_issues: List[Dict[str, str]] = []
    agents_label = "AGENTS.md" if is_external_user_repo_flag else "utente/AGENTS.md"
    index_label = "procedure/INDICE_UTENTE.md" if is_external_user_repo_flag else "utente/procedure/INDICE_UTENTE.md"

    # 1. File obbligatori
    for req_file in manifest.get("required_files", []):
        if not (proc_dir / req_file).is_file():
            manual_issues.append({
                "code": "MISSING_FILE",
                "detail": f"File obbligatorio mancante: {req_file}"
            })

    # 2. Cartelle obbligatorie
    for req_dir in manifest.get("required_dirs", []):
        if not (proc_dir / req_dir).is_dir():
            auto_fixable.append({
                "code": "MISSING_DIR",
                "detail": f"Cartella obbligatoria mancante: {req_dir}/"
            })

    # 3. Configurazione JSON & Motore Python
    if manifest.get("require_json_config", False) and not list(proc_dir.glob("*.json")):
        manual_issues.append({
            "code": "MISSING_JSON_CONFIG",
            "detail": "Nessun file di configurazione .json trovato nella cartella procedura."
        })

    py_engines = [p for p in proc_dir.glob("*.py") if p.name != "test_procedura.py"]
    if manifest.get("require_python_engine", False) and not py_engines:
        manual_issues.append({
            "code": "MISSING_PYTHON_ENGINE",
            "detail": "Nessun motore CLI .py trovato nella cartella procedura."
        })

    # 4. Regole su PROCEDURA.md
    proc_md_path = proc_dir / "PROCEDURA.md"
    md_rules = manifest.get("procedura_md_rules", {})
    badge = md_rules.get("required_header_badge", "> 📐 **Blueprint Standard**: v2.0")
    max_bytes = int(md_rules.get("max_size_bytes", 6144))
    req_sections = md_rules.get("required_sections", [])
    leg_pat = legacy_path_pattern(slug)
    ext_leg_pat = external_legacy_utente_path_pattern(proc_dir.name, slug)

    if proc_md_path.is_file():
        md_text = proc_md_path.read_text(encoding="utf-8")
        md_bytes = len(md_text.encode("utf-8"))
        if badge not in md_text:
            auto_fixable.append({
                "code": "MISSING_BLUEPRINT_BADGE",
                "detail": f"Badge '{badge}' assente in PROCEDURA.md"
            })
        if leg_pat.search(md_text):
            auto_fixable.append({
                "code": "LEGACY_PATH_IN_MD",
                "detail": f"Riferimenti legacy 'Procedure/{slug}' rilevati in PROCEDURA.md"
            })
        elif is_external_user_repo_flag and ext_leg_pat.search(md_text):
            auto_fixable.append({
                "code": "LEGACY_PATH_IN_MD",
                "detail": f"Riferimenti monorepo 'utente/procedure/' rilevati in PROCEDURA.md (atteso 'procedure/{proc_dir.name}/')"
            })
        if md_bytes > max_bytes:
            manual_issues.append({
                "code": "PROCEDURA_TOO_LARGE",
                "detail": f"PROCEDURA.md supera {max_bytes} byte ({md_bytes} byte)"
            })
        md_lower = md_text.lower()
        for sec in req_sections:
            alternatives = [alt.strip().lower() for alt in str(sec).split("|") if alt.strip()]
            if not any(alt in md_lower for alt in alternatives):
                manual_issues.append({
                    "code": "MISSING_SECTION",
                    "detail": f"Sezione/parola chiave '{sec}' non trovata in PROCEDURA.md"
                })

    # 5. Controllo path legacy in sotto-procedure/*.md
    sub_dir = proc_dir / "sotto-procedure"
    if sub_dir.is_dir():
        for smd in sub_dir.glob("*.md"):
            stext = smd.read_text(encoding="utf-8")
            if leg_pat.search(stext):
                auto_fixable.append({
                    "code": "LEGACY_PATH_IN_SUBPROC",
                    "detail": f"Path legacy 'Procedure/{slug}' in sotto-procedure/{smd.name}"
                })
            elif is_external_user_repo_flag and ext_leg_pat.search(stext):
                auto_fixable.append({
                    "code": "LEGACY_PATH_IN_SUBPROC",
                    "detail": f"Path monorepo 'utente/procedure/' in sotto-procedure/{smd.name}"
                })

    # 6. Regole su motori Python (.py) e risoluzione dinamica ENGINE_ROOT (Dual-Repo Fratelli)
    py_rules = manifest.get("python_engine_rules", {})
    engine_resolver_detected = False
    for py_file in py_engines:
        py_text = py_file.read_text(encoding="utf-8", errors="replace")
        if py_rules.get("require_utf8_reconfigure", False) and "reconfigure" not in py_text:
            manual_issues.append({
                "code": "MISSING_UTF8_RECONFIGURE",
                "detail": f"{py_file.name}: manca sys.stdout.reconfigure(encoding='utf-8')"
            })
        if py_rules.get("require_json_flag", False) and "--json" not in py_text:
            manual_issues.append({
                "code": "MISSING_JSON_FLAG",
                "detail": f"{py_file.name}: manca flag CLI --json"
            })
        has_resolver = has_dynamic_engine_root_resolver(py_text)
        if has_resolver:
            engine_resolver_detected = True
        if is_external_user_repo_flag and imports_engine_tools(py_text) and not has_resolver:
            manual_issues.append({
                "code": "MISSING_ENGINE_ROOT_RESOLVER",
                "detail": (
                    f"{py_file.name}: importa 'tools' in repo utente esterno senza resolver dinamico "
                    "ENGINE_ROOT / BACKOFFICE_ENGINE_DIR (vedi _blueprint/DIRETTIVE_PROCEDURE.md)"
                ),
            })

    # 7. Registrazione in <USER_ROOT>/AGENTS.md e <USER_ROOT>/procedure/INDICE_UTENTE.md
    if proc_id not in user_agents_text and proc_dir.name not in user_agents_text:
        auto_fixable.append({
            "code": "UNREGISTERED_IN_USER_AGENTS",
            "detail": f"{proc_id} non registrata in {agents_label}"
        })
    elif is_external_user_repo_flag and ext_leg_pat.search(user_agents_text):
        auto_fixable.append({
            "code": "LEGACY_PATH_IN_USER_AGENTS",
            "detail": f"Path monorepo 'utente/procedure/{proc_dir.name}' in {agents_label} (atteso 'procedure/{proc_dir.name}')"
        })

    if proc_id not in user_index_text and proc_dir.name not in user_index_text:
        auto_fixable.append({
            "code": "UNREGISTERED_IN_USER_INDEX",
            "detail": f"{proc_id} non censita in {index_label}"
        })
    elif is_external_user_repo_flag and ext_leg_pat.search(user_index_text):
        auto_fixable.append({
            "code": "LEGACY_PATH_IN_USER_INDEX",
            "detail": f"Path monorepo 'utente/procedure/{proc_dir.name}' in {index_label} (atteso 'procedure/{proc_dir.name}')"
        })

    compliant = (len(auto_fixable) == 0 and len(manual_issues) == 0)
    return {
        "dir_name": proc_dir.name,
        "proc_id": proc_id,
        "slug": slug,
        "compliant": compliant,
        "engine_root_resolver_detected": engine_resolver_detected,
        "auto_fixable_issues": auto_fixable,
        "manual_issues": manual_issues,
    }


def audit_user_archivi(
    user_root: Path,
    user_archivi_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Check leggero e non distruttivo su <USER_ROOT>/archivi/manifest.json.
    Verifica l'esistenza del manifest e la validità JSON, senza impattare
    la conformità delle procedure PROC-*.
    """
    archivi_dir = user_archivi_dir if user_archivi_dir is not None else (user_root / "archivi")
    manifest_path = archivi_dir / "manifest.json"
    init_cmd = "python tools/archivi_manager.py init"

    if not manifest_path.is_file():
        return {
            "status": "MISSING",
            "severity": "info",
            "exists": False,
            "valid_json": False,
            "archivi_dir": str(archivi_dir),
            "manifest_path": str(manifest_path),
            "archivi_count": None,
            "warning": None,
            "message": "Manifest archivi utente assente (archivi/manifest.json non trovato).",
            "suggestion": f"Eseguire '{init_cmd}' per inizializzare gli archivi utente canonici.",
        }

    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "INVALID_JSON",
            "severity": "warning",
            "exists": True,
            "valid_json": False,
            "archivi_dir": str(archivi_dir),
            "manifest_path": str(manifest_path),
            "archivi_count": None,
            "warning": f"archivi/manifest.json non è un JSON valido: {exc}",
            "message": f"Errore parsing JSON in archivi/manifest.json: {exc}",
            "suggestion": f"Verificare la sintassi di archivi/manifest.json o rigenerarlo con '{init_cmd}'.",
        }

    if not isinstance(parsed, dict):
        return {
            "status": "INVALID_JSON_ROOT",
            "severity": "warning",
            "exists": True,
            "valid_json": False,
            "archivi_dir": str(archivi_dir),
            "manifest_path": str(manifest_path),
            "archivi_count": None,
            "warning": "archivi/manifest.json deve contenere un oggetto JSON radice.",
            "message": "archivi/manifest.json non ha un oggetto JSON radice valido.",
            "suggestion": f"Verificare la struttura di archivi/manifest.json o rigenerarlo con '{init_cmd}'.",
        }

    archivi_entries = parsed.get("archivi")
    archivi_count = len(archivi_entries) if isinstance(archivi_entries, (dict, list)) else None
    return {
        "status": "OK",
        "severity": "ok",
        "exists": True,
        "valid_json": True,
        "archivi_dir": str(archivi_dir),
        "manifest_path": str(manifest_path),
        "archivi_count": archivi_count,
        "warning": None,
        "message": "archivi/manifest.json presente e valido.",
        "suggestion": None,
    }


def run_audit_all(
    ws: Path,
    cfg: Dict[str, Any],
    manifest: Dict[str, Any],
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Esegue l'audit completo su tutte le procedure utente in <USER_ROOT>/procedure/."""
    paths = resolve_paths(ws, cfg, user_root=user_root)
    user_agents_path = paths["user_agents_file"]
    user_index_path = paths["user_index_file"]
    user_agents_text = user_agents_path.read_text(encoding="utf-8") if user_agents_path.is_file() else ""
    user_index_text = user_index_path.read_text(encoding="utf-8") if user_index_path.is_file() else ""
    external = paths["is_external_user_repo"]

    proc_dirs = discover_user_procedures(ws, cfg, user_root=paths["user_root"])
    results = [
        audit_single_procedure(
            p,
            manifest,
            user_agents_text,
            user_index_text,
            is_external_user_repo_flag=external,
        )
        for p in proc_dirs
    ]
    total_auto = sum(len(r["auto_fixable_issues"]) for r in results)
    total_manual = sum(len(r["manual_issues"]) for r in results)
    archivi_audit = audit_user_archivi(paths["user_root"], paths["user_archivi_dir"])
    return {
        "blueprint_version": manifest.get("schema_version", "2.0"),
        "blueprint_updated_at": manifest.get("updated_at", ""),
        "engine_root": str(paths["engine_root"]),
        "user_root": str(paths["user_root"]),
        "is_external_user_repo": external,
        "procedures_count": len(results),
        "all_compliant": all(r["compliant"] for r in results) if results else True,
        "total_auto_fixable": total_auto,
        "total_manual": total_manual,
        "user_archivi_audit": archivi_audit,
        "procedures": results,
    }


def run_git_pull(ws: Path, cfg: Dict[str, Any], skip_pull: bool = False) -> Dict[str, Any]:
    """
    Verifica stato repository Git ed esegue git pull --ff-only ESCLUSIVAMENTE su engine_root.
    Tutti i comandi git usano cwd=str(engine_root) e non toccano mai user_root.
    """
    engine_root = Path(ws).expanduser().resolve()
    if skip_pull:
        return {
            "executed": False,
            "scope": "engine_only",
            "engine_root": str(engine_root),
            "status": "SKIPPED (--skip-pull)",
            "output": "",
        }
    if not (engine_root / ".git").exists():
        return {
            "executed": False,
            "scope": "engine_only",
            "engine_root": str(engine_root),
            "status": "SKIPPED_NO_GIT",
            "output": "Repository .git non presente nell'Engine",
        }

    st = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(engine_root),
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    dirty_lines = [ln for ln in st.stdout.splitlines() if ln.strip()]

    remote = cfg.get("git_remote", "origin")
    cfg_branch = str(cfg.get("git_branch", "auto") or "auto").strip()
    br_proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(engine_root),
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    active_branch = br_proc.stdout.strip() if br_proc.returncode == 0 else ""
    if active_branch and active_branch != "HEAD":
        branch = active_branch
    elif cfg_branch and cfg_branch != "auto":
        branch = cfg_branch
    else:
        branch = "main"

    if branch == "release":
        st_tracked = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=str(engine_root),
            capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        prebuilt_dirty: List[str] = []
        for ln in st_tracked.stdout.splitlines():
            if not ln.strip():
                continue
            raw = ln[3:].strip() if len(ln) >= 3 else ln.strip()
            if " -> " in raw:
                raw = raw.split(" -> ", 1)[1].strip()
            norm = raw.strip('"').replace("\\", "/")
            if norm.startswith(".agents/plugins/computer-use/bin/prebuilt/"):
                prebuilt_dirty.append(norm)
        if prebuilt_dirty:
            subprocess.run(
                ["git", "checkout", "--", *prebuilt_dirty],
                cwd=str(engine_root),
                capture_output=True, text=True, encoding="utf-8", errors="replace"
            )
            st_re = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(engine_root),
                capture_output=True, text=True, encoding="utf-8", errors="replace"
            )
            dirty_lines = [ln for ln in st_re.stdout.splitlines() if ln.strip()]

    pull = subprocess.run(
        ["git", "pull", "--ff-only", remote, branch],
        cwd=str(engine_root),
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    combined = (pull.stdout + "\n" + pull.stderr).strip()
    if pull.returncode == 0:
        return {
            "executed": True,
            "scope": "engine_only",
            "engine_root": str(engine_root),
            "branch": branch,
            "status": "UPDATED" if "Already up to date" not in combined else "UP_TO_DATE",
            "dirty_files_count": len(dirty_lines),
            "output": combined,
        }
    return {
        "executed": True,
        "scope": "engine_only",
        "engine_root": str(engine_root),
        "branch": branch,
        "status": "WARN_PULL_FAILED",
        "dirty_files_count": len(dirty_lines),
        "output": combined,
    }


def _sync_computer_use_global_plugin(plugin_root: Path) -> Tuple[bool, str, bool]:
    """
    Sincronizza best-effort .agents/plugins/computer-use verso ~/.gemini/config/plugins/computer-use
    così il plugin MCP computer-use è disponibile anche in workspace esterni all'engine.
    Rimuove inoltre in sicurezza le vecchie directory legacy bg-desktop (plugins/skills) per
    evitare server MCP duplicati dopo l'aggiornamento sui PC clienti.
    Restituisce (synced_ok, info_or_path, legacy_bg_desktop_removed).
    """
    legacy_removed = False
    try:
        ws_agents_dir = plugin_root.parent.parent
        for ws_legacy in (
            ws_agents_dir / "plugins" / "bg-desktop",
            ws_agents_dir / "skills" / "bg-desktop",
        ):
            if ws_legacy.exists() or ws_legacy.is_symlink():
                try:
                    if ws_legacy.is_dir() and not ws_legacy.is_symlink():
                        shutil.rmtree(ws_legacy)
                    else:
                        ws_legacy.unlink()
                    legacy_removed = True
                except Exception:
                    pass

        config_dir = Path.home() / ".gemini" / "config"
        if not config_dir.is_dir():
            return False, "Directory ~/.gemini/config non presente", legacy_removed

        for legacy_path in (
            config_dir / "plugins" / "bg-desktop",
            config_dir / "skills" / "bg-desktop",
        ):
            if legacy_path.exists() or legacy_path.is_symlink():
                try:
                    if legacy_path.is_dir() and not legacy_path.is_symlink():
                        shutil.rmtree(legacy_path)
                    else:
                        legacy_path.unlink()
                    legacy_removed = True
                except Exception:
                    pass

        global_plugins_dir = config_dir / "plugins"
        dst = global_plugins_dir / "computer-use"
        global_plugins_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            plugin_root,
            dst,
            ignore=shutil.ignore_patterns("node_modules", ".git", "__pycache__", "*.pyc"),
            dirs_exist_ok=True,
        )
        return True, str(dst), legacy_removed
    except Exception as exc:
        return False, str(exc), legacy_removed


def run_computer_use_build(ws: Path, execute_build: bool = True) -> Dict[str, Any]:
    """
    Verifica e ricompila automaticamente il worker C# del plugin nativo computer-use
    (.agents/plugins/computer-use/build.ps1) con csc.exe post-pull / durante update o status,
    sincronizza la copia globale in ~/.gemini/config/plugins/computer-use e rimuove eventuali
    residui legacy bg-desktop.
    In caso di errore non bloccante (o assenza di csc.exe), emette un warning e segnala
    l'uso del binario paracadute precompilato bin/prebuilt/ComputerUseWorker.exe.
    """
    rel_plugin = ".agents/plugins/computer-use"
    rel_prebuilt = f"{rel_plugin}/bin/prebuilt/ComputerUseWorker.exe"
    plugin_root = ws / ".agents" / "plugins" / "computer-use"
    build_ps1 = plugin_root / "build.ps1"
    prebuilt_exe = plugin_root / "bin" / "prebuilt" / "ComputerUseWorker.exe"

    if not build_ps1.is_file():
        return {
            "plugin_dir": rel_plugin,
            "build_script_found": False,
            "executed": False,
            "status": "SKIPPED_NOT_FOUND",
            "prebuilt_fallback_available": prebuilt_exe.is_file(),
            "prebuilt_path": rel_prebuilt,
            "global_plugin_synced": False,
            "global_plugin_path": None,
            "legacy_bg_desktop_removed": False,
            "warning": None,
            "output": f"Script {rel_plugin}/build.ps1 non presente nel workspace.",
        }

    if sys.platform != "win32":
        return {
            "plugin_dir": rel_plugin,
            "build_script_found": True,
            "executed": False,
            "status": "SKIPPED_NON_WINDOWS",
            "prebuilt_fallback_available": prebuilt_exe.is_file(),
            "prebuilt_path": rel_prebuilt,
            "global_plugin_synced": False,
            "global_plugin_path": None,
            "legacy_bg_desktop_removed": False,
            "warning": (
                f"Ambiente non-Windows: compilazione csc.exe saltata; "
                f"verrà utilizzato il binario paracadute precompilato '{rel_prebuilt}'."
            ),
            "output": "",
        }

    if not execute_build:
        return {
            "plugin_dir": rel_plugin,
            "build_script_found": True,
            "executed": False,
            "status": "READY_PREBUILT" if prebuilt_exe.is_file() else "BUILD_REQUIRED",
            "prebuilt_fallback_available": prebuilt_exe.is_file(),
            "prebuilt_path": rel_prebuilt,
            "global_plugin_synced": (Path.home() / ".gemini" / "config" / "plugins" / "computer-use" / "plugin.json").is_file(),
            "global_plugin_path": str(Path.home() / ".gemini" / "config" / "plugins" / "computer-use"),
            "legacy_bg_desktop_removed": False,
            "warning": None if prebuilt_exe.is_file() else f"Binario precompilato '{rel_prebuilt}' assente; eseguire update o status per compilare.",
            "output": "",
        }

    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(build_ps1),
            ],
            cwd=str(plugin_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        synced_ok, synced_info, legacy_removed = _sync_computer_use_global_plugin(plugin_root)
        if proc.returncode == 0:
            return {
                "plugin_dir": rel_plugin,
                "build_script_found": True,
                "executed": True,
                "status": "BUILT_OK",
                "prebuilt_fallback_available": prebuilt_exe.is_file(),
                "prebuilt_path": rel_prebuilt,
                "global_plugin_synced": synced_ok,
                "global_plugin_path": synced_info if synced_ok else None,
                "legacy_bg_desktop_removed": legacy_removed,
                "warning": None,
                "output": combined,
            }
        warn_msg = (
            f"Compilazione C# (csc.exe) di computer-use non riuscita (exit={proc.returncode}); "
            f"verrà utilizzato il binario paracadute precompilato '{rel_prebuilt}'."
        )
        return {
            "plugin_dir": rel_plugin,
            "build_script_found": True,
            "executed": True,
            "status": "WARN_BUILD_FAILED_USING_PREBUILT" if prebuilt_exe.is_file() else "WARN_BUILD_FAILED_NO_PREBUILT",
            "prebuilt_fallback_available": prebuilt_exe.is_file(),
            "prebuilt_path": rel_prebuilt,
            "global_plugin_synced": synced_ok,
            "global_plugin_path": synced_info if synced_ok else None,
            "legacy_bg_desktop_removed": legacy_removed,
            "warning": warn_msg,
            "output": combined,
        }
    except Exception as exc:
        synced_ok, synced_info, legacy_removed = _sync_computer_use_global_plugin(plugin_root)
        warn_msg = (
            f"Impossibile eseguire build.ps1 / csc.exe per computer-use ({exc}); "
            f"verrà utilizzato il binario paracadute precompilato '{rel_prebuilt}'."
        )
        return {
            "plugin_dir": rel_plugin,
            "build_script_found": True,
            "executed": True,
            "status": "WARN_BUILD_FAILED_USING_PREBUILT" if prebuilt_exe.is_file() else "WARN_BUILD_FAILED_NO_PREBUILT",
            "prebuilt_fallback_available": prebuilt_exe.is_file(),
            "prebuilt_path": rel_prebuilt,
            "global_plugin_synced": synced_ok,
            "global_plugin_path": synced_info if synced_ok else None,
            "legacy_bg_desktop_removed": legacy_removed,
            "warning": warn_msg,
            "output": str(exc),
        }


def _matches_any_pattern(name: str, patterns: Tuple[str, ...]) -> bool:
    """Restituisce True se il nome corrisponde ad almeno un pattern fnmatch."""
    return any(fnmatch.fnmatch(name, pat) for pat in patterns)


def _iter_plugin_files(root: Path, ignore_patterns: Tuple[str, ...]) -> List[Path]:
    """
    Elenca ricorsivamente i file validi dentro `root`, potando subito le directory
    ignorate (es. node_modules, .git, __pycache__, tmp, temp, logs) e restituendo
    percorsi relativi ordinati in modo deterministico (POSIX).
    """
    rel_files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if not _matches_any_pattern(d, ignore_patterns)
        )
        cur_dir = Path(dirpath)
        for fname in sorted(filenames):
            if _matches_any_pattern(fname, ignore_patterns):
                continue
            full_path = cur_dir / fname
            if full_path.is_file():
                rel_files.append(full_path.relative_to(root))
    rel_files.sort(key=lambda p: p.as_posix())
    return rel_files


def _sha256_file(path: Path) -> str:
    """Calcola il digest SHA-256 esadecimale di un file."""
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _read_plugin_version(plugin_dir: Path) -> Optional[str]:
    """Legge il campo `version` da `plugin.json` se presente e JSON valido."""
    manifest_path = plugin_dir / "plugin.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        ver = data.get("version")
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    return None


def _optional_plugin_json_bytes(src_file: Path, dst_file: Path) -> bytes:
    """
    Per i plugin opzionali (scadenze-ordini, preventivi-auto, video-studio):
    se dst_file/plugin.json esiste già, preserva lo stato locale del flag `disabled`
    (così gli aggiornamenti SYS-005 non ri-disabilitano plugin abilitati sul singolo PC).
    """
    src_bytes = src_file.read_bytes()
    if not dst_file.is_file():
        return src_bytes
    try:
        src_obj = json.loads(src_bytes.decode("utf-8"))
        dst_obj = json.loads(dst_file.read_text(encoding="utf-8"))
        if isinstance(src_obj, dict) and isinstance(dst_obj, dict):
            if "disabled" in dst_obj:
                src_obj["disabled"] = dst_obj["disabled"]
            else:
                src_obj.pop("disabled", None)
            return (json.dumps(src_obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except Exception:
        pass
    return src_bytes


def sync_backoffice_suite_plugin(
    ws: Path,
    execute_sync: bool = True,
    dry_run: bool = False,
    config_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Sincronizza in modo incrementale (confronto SHA-256) il plugin nativo
    `.agents/plugins/backoffice-suite/` verso `~/.gemini/config/plugins/backoffice-suite/`.
    Esclude directory e file temporanei/build/cache definiti in BACKOFFICE_SUITE_IGNORE_PATTERNS.
    """
    src = ws / ".agents" / "plugins" / "backoffice-suite"
    cfg_dir = config_dir if config_dir is not None else (Path.home() / ".gemini" / "config")
    dst = cfg_dir / "plugins" / "backoffice-suite"

    runtime_artifacts = {
        "plugin.json": (src / "plugin.json").is_file(),
        "mcp_config.json": (src / "mcp_config.json").is_file(),
        "bin": (src / "bin").is_dir(),
        "dist/draft-card.html": (src / "dist" / "draft-card.html").is_file(),
        "dist/file-card.html": (src / "dist" / "file-card.html").is_file(),
        "dist/settings.html": (src / "dist" / "settings.html").is_file(),
        "sidecars": (src / "sidecars").is_dir(),
        "src": (src / "src").is_dir(),
    }

    if not src.is_dir():
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": False,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NOT_FOUND",
            "source_version": None,
            "installed_version": _read_plugin_version(dst),
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    rel_files = _iter_plugin_files(src, BACKOFFICE_SUITE_IGNORE_PATTERNS)
    source_version = _read_plugin_version(src)
    installed_version = _read_plugin_version(dst)

    if not rel_files:
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_EMPTY",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    files_total = len(rel_files)
    changed_rel_files: List[Path] = []
    for rel in rel_files:
        dst_file = dst / rel
        if not dst_file.is_file() or _sha256_file(src / rel) != _sha256_file(dst_file):
            changed_rel_files.append(rel)

    if not cfg_dir.is_dir():
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NO_GEMINI_CONFIG",
            "source_version": source_version,
            "installed_version": None,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": False,
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if dry_run:
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": True,
            "status": "DRY_RUN_WOULD_SYNC" if changed_rel_files else "DRY_RUN_UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "planned_files": [p.as_posix() for p in changed_rel_files[:20]],
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not execute_sync:
        if not changed_rel_files:
            st = "UP_TO_DATE"
        elif not dst.is_dir():
            st = "NOT_INSTALLED"
        else:
            st = "SYNC_REQUIRED"
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": False,
            "status": st,
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not changed_rel_files:
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    copied = 0
    try:
        for rel in changed_rel_files:
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, dst_file)
            copied += 1
        # Pulizia artefatto legacy dist/desk.html se presente nella copia globale
        legacy_desk = dst / "dist" / "desk.html"
        if legacy_desk.is_file():
            try:
                legacy_desk.unlink()
            except OSError:
                pass
        installed_version = _read_plugin_version(dst)
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "SYNCED_OK",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }
    except Exception as exc:
        return {
            "plugin_dir": BACKOFFICE_SUITE_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "WARN_SYNC_FAILED",
            "source_version": source_version,
            "installed_version": _read_plugin_version(dst),
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": str(exc),
        }


def sync_scadenze_ordini_plugin(
    ws: Path,
    execute_sync: bool = True,
    dry_run: bool = False,
    config_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Sincronizza in modo incrementale (confronto SHA-256) il plugin opzionale
    `.agents/plugins/scadenze-ordini/` verso `~/.gemini/config/plugins/scadenze-ordini/`.
    """
    src = ws / ".agents" / "plugins" / "scadenze-ordini"
    cfg_dir = config_dir if config_dir is not None else (Path.home() / ".gemini" / "config")
    dst = cfg_dir / "plugins" / "scadenze-ordini"

    runtime_artifacts = {
        "plugin.json": (src / "plugin.json").is_file(),
        "mcp_config.json": (src / "mcp_config.json").is_file(),
        "assets/logo.svg": (src / "assets" / "logo.svg").is_file(),
        "bin/mcp-server.mjs": (src / "bin" / "mcp-server.mjs").is_file(),
        "bin/reconciliation_bridge.py": (src / "bin" / "reconciliation_bridge.py").is_file(),
        "dist/reconciliation.html": (src / "dist" / "reconciliation.html").is_file(),
    }

    if not src.is_dir():
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": False,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NOT_FOUND",
            "source_version": None,
            "installed_version": _read_plugin_version(dst),
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    rel_files = _iter_plugin_files(src, BACKOFFICE_SUITE_IGNORE_PATTERNS)
    source_version = _read_plugin_version(src)
    installed_version = _read_plugin_version(dst)

    if not rel_files:
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_EMPTY",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    files_total = len(rel_files)
    changed_rel_files: List[Path] = []
    for rel in rel_files:
        dst_file = dst / rel
        if rel == Path("plugin.json") and dst_file.is_file():
            expected = _optional_plugin_json_bytes(src / rel, dst_file)
            if dst_file.read_bytes() != expected:
                changed_rel_files.append(rel)
        elif not dst_file.is_file() or _sha256_file(src / rel) != _sha256_file(dst_file):
            changed_rel_files.append(rel)

    if not cfg_dir.is_dir():
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NO_GEMINI_CONFIG",
            "source_version": source_version,
            "installed_version": None,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": False,
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if dry_run:
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": True,
            "status": "DRY_RUN_WOULD_SYNC" if changed_rel_files else "DRY_RUN_UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "planned_files": [p.as_posix() for p in changed_rel_files[:20]],
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not execute_sync:
        if not changed_rel_files:
            st = "UP_TO_DATE"
        elif not dst.is_dir():
            st = "NOT_INSTALLED"
        else:
            st = "SYNC_REQUIRED"
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": False,
            "status": st,
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not changed_rel_files:
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    copied = 0
    try:
        for rel in changed_rel_files:
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if rel == Path("plugin.json") and dst_file.is_file():
                dst_file.write_bytes(_optional_plugin_json_bytes(src / rel, dst_file))
            else:
                shutil.copy2(src / rel, dst_file)
            copied += 1
        installed_version = _read_plugin_version(dst)
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "SYNCED_OK",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }
    except Exception as exc:
        return {
            "plugin_dir": SCADENZE_ORDINI_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "WARN_SYNC_FAILED",
            "source_version": source_version,
            "installed_version": _read_plugin_version(dst),
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": str(exc),
        }


def sync_preventivi_auto_plugin(
    ws: Path,
    execute_sync: bool = True,
    dry_run: bool = False,
    config_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Sincronizza in modo incrementale (confronto SHA-256) il plugin opzionale
    `.agents/plugins/preventivi-auto/` verso `~/.gemini/config/plugins/preventivi-auto/`.
    """
    src = ws / ".agents" / "plugins" / "preventivi-auto"
    cfg_dir = config_dir if config_dir is not None else (Path.home() / ".gemini" / "config")
    dst = cfg_dir / "plugins" / "preventivi-auto"

    runtime_artifacts = {
        "plugin.json": (src / "plugin.json").is_file(),
        "mcp_config.json": (src / "mcp_config.json").is_file(),
        "assets/logo.svg": (src / "assets" / "logo.svg").is_file(),
        "bin/mcp-server.mjs": (src / "bin" / "mcp-server.mjs").is_file(),
        "bin/preventivi_bridge.py": (src / "bin" / "preventivi_bridge.py").is_file(),
        "dist/preventivi.html": (src / "dist" / "preventivi.html").is_file(),
    }

    if not src.is_dir():
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": False,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NOT_FOUND",
            "source_version": None,
            "installed_version": _read_plugin_version(dst),
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    rel_files = _iter_plugin_files(src, BACKOFFICE_SUITE_IGNORE_PATTERNS)
    source_version = _read_plugin_version(src)
    installed_version = _read_plugin_version(dst)

    if not rel_files:
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_EMPTY",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    files_total = len(rel_files)
    changed_rel_files: List[Path] = []
    for rel in rel_files:
        dst_file = dst / rel
        if rel == Path("plugin.json") and dst_file.is_file():
            expected = _optional_plugin_json_bytes(src / rel, dst_file)
            if dst_file.read_bytes() != expected:
                changed_rel_files.append(rel)
        elif not dst_file.is_file() or _sha256_file(src / rel) != _sha256_file(dst_file):
            changed_rel_files.append(rel)

    if not cfg_dir.is_dir():
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NO_GEMINI_CONFIG",
            "source_version": source_version,
            "installed_version": None,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": False,
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if dry_run:
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": True,
            "status": "DRY_RUN_WOULD_SYNC" if changed_rel_files else "DRY_RUN_UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "planned_files": [p.as_posix() for p in changed_rel_files[:20]],
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not execute_sync:
        if not changed_rel_files:
            st = "UP_TO_DATE"
        elif not dst.is_dir():
            st = "NOT_INSTALLED"
        else:
            st = "SYNC_REQUIRED"
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": False,
            "status": st,
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not changed_rel_files:
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    copied = 0
    try:
        for rel in changed_rel_files:
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if rel == Path("plugin.json") and dst_file.is_file():
                dst_file.write_bytes(_optional_plugin_json_bytes(src / rel, dst_file))
            else:
                shutil.copy2(src / rel, dst_file)
            copied += 1
        installed_version = _read_plugin_version(dst)
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "SYNCED_OK",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }
    except Exception as exc:
        return {
            "plugin_dir": PREVENTIVI_AUTO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "WARN_SYNC_FAILED",
            "source_version": source_version,
            "installed_version": _read_plugin_version(dst),
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": str(exc),
        }


def sync_video_studio_plugin(
    ws: Path,
    execute_sync: bool = True,
    dry_run: bool = False,
    config_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Sincronizza in modo incrementale (confronto SHA-256) il plugin nativo
    `.agents/plugins/video-studio/` verso `~/.gemini/config/plugins/video-studio/`.
    Esclude directory e file temporanei/build/cache definiti in BACKOFFICE_SUITE_IGNORE_PATTERNS.
    """
    src = ws / ".agents" / "plugins" / "video-studio"
    cfg_dir = config_dir if config_dir is not None else (Path.home() / ".gemini" / "config")
    dst = cfg_dir / "plugins" / "video-studio"

    runtime_artifacts = {
        "plugin.json": (src / "plugin.json").is_file(),
        "mcp_config.json": (src / "mcp_config.json").is_file(),
        "assets/logo.svg": (src / "assets" / "logo.svg").is_file(),
        "bin/studio-core.mjs": (src / "bin" / "studio-core.mjs").is_file(),
        "bin/mcp-server.mjs": (src / "bin" / "mcp-server.mjs").is_file(),
        "bin/sidecar-server.mjs": (src / "bin" / "sidecar-server.mjs").is_file(),
        "sidecars/studio/sidecar.json": (src / "sidecars" / "studio" / "sidecar.json").is_file(),
        "sidecars/studio/launch.mjs": (src / "sidecars" / "studio" / "launch.mjs").is_file(),
        "dist/studio.html": (src / "dist" / "studio.html").is_file(),
        "skills": (src / "skills").is_dir(),
    }

    if not src.is_dir():
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": False,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NOT_FOUND",
            "source_version": None,
            "installed_version": _read_plugin_version(dst),
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    rel_files = _iter_plugin_files(src, BACKOFFICE_SUITE_IGNORE_PATTERNS)
    source_version = _read_plugin_version(src)
    installed_version = _read_plugin_version(dst)

    if not rel_files:
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_EMPTY",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": 0,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    files_total = len(rel_files)
    changed_rel_files: List[Path] = []
    for rel in rel_files:
        dst_file = dst / rel
        if rel == Path("plugin.json") and dst_file.is_file():
            expected = _optional_plugin_json_bytes(src / rel, dst_file)
            if dst_file.read_bytes() != expected:
                changed_rel_files.append(rel)
        elif not dst_file.is_file() or _sha256_file(src / rel) != _sha256_file(dst_file):
            changed_rel_files.append(rel)

    if not cfg_dir.is_dir():
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": bool(dry_run),
            "status": "SKIPPED_NO_GEMINI_CONFIG",
            "source_version": source_version,
            "installed_version": None,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": False,
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if dry_run:
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": True,
            "status": "DRY_RUN_WOULD_SYNC" if changed_rel_files else "DRY_RUN_UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "planned_files": [p.as_posix() for p in changed_rel_files[:20]],
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not execute_sync:
        if not changed_rel_files:
            st = "UP_TO_DATE"
        elif not dst.is_dir():
            st = "NOT_INSTALLED"
        else:
            st = "SYNC_REQUIRED"
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": False,
            "dry_run": False,
            "status": st,
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    if not changed_rel_files:
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "UP_TO_DATE",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": 0,
            "files_copied": 0,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }

    copied = 0
    try:
        for rel in changed_rel_files:
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            if rel == Path("plugin.json") and dst_file.is_file():
                dst_file.write_bytes(_optional_plugin_json_bytes(src / rel, dst_file))
            else:
                shutil.copy2(src / rel, dst_file)
            copied += 1
        installed_version = _read_plugin_version(dst)
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "SYNCED_OK",
            "source_version": source_version,
            "installed_version": installed_version,
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": None,
        }
    except Exception as exc:
        return {
            "plugin_dir": VIDEO_STUDIO_PLUGIN_REL,
            "source_path": str(src),
            "global_plugin_path": str(dst),
            "source_exists": True,
            "executed": True,
            "dry_run": False,
            "status": "WARN_SYNC_FAILED",
            "source_version": source_version,
            "installed_version": _read_plugin_version(dst),
            "files_total": files_total,
            "files_changed": len(changed_rel_files),
            "files_copied": copied,
            "global_plugin_synced": (dst / "plugin.json").is_file(),
            "runtime_artifacts": runtime_artifacts,
            "warning": str(exc),
        }


def create_backup(
    ws: Path,
    cfg: Dict[str, Any],
    blueprint_version: str,
    reason: str,
    user_root: Optional[Path] = None,
) -> Path:
    """Crea un backup completo in <USER_ROOT>/backups/suite_update_YYYYMMDD_HHMMSS/."""
    paths = resolve_paths(ws, cfg, user_root=user_root)
    backups_root = paths["backups_dir"]
    backups_root.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = backups_root / f"suite_update_{ts}"
    suffix = 1
    while backup_dir.exists():
        backup_dir = backups_root / f"suite_update_{ts}_{suffix}"
        suffix += 1
    backup_dir.mkdir(parents=True, exist_ok=True)

    ignore_fn = shutil.ignore_patterns("__pycache__", "*.pyc")
    backed_up: List[str] = []

    src_proc = paths["user_procedures_dir"]
    if src_proc.is_dir():
        shutil.copytree(src_proc, backup_dir / "procedure", ignore=ignore_fn)
        backed_up.append("procedure/")

    src_cfg = paths["user_config_dir"]
    if src_cfg.is_dir():
        shutil.copytree(src_cfg, backup_dir / "config", ignore=ignore_fn)
        backed_up.append("config/")

    src_archivi = paths["user_archivi_dir"]
    if src_archivi.is_dir():
        shutil.copytree(src_archivi, backup_dir / "archivi", ignore=ignore_fn)
        backed_up.append("archivi/")

    src_notifiche = paths["user_notifiche_dir"]
    if src_notifiche.is_dir():
        shutil.copytree(src_notifiche, backup_dir / "notifiche", ignore=ignore_fn)
        backed_up.append("notifiche/")

    src_agents = paths["user_agents_file"]
    if src_agents.is_file():
        shutil.copy2(src_agents, backup_dir / "AGENTS.md")
        backed_up.append("AGENTS.md")

    manifest = {
        "backup_id": backup_dir.name,
        "timestamp": datetime.now().isoformat(),
        "reason": reason,
        "blueprint_version": blueprint_version,
        "engine_root": str(paths["engine_root"]),
        "user_root": str(paths["user_root"]),
        "is_external_user_repo": paths["is_external_user_repo"],
        "backed_up_items": backed_up,
    }
    with open(backup_dir / "backup_manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")

    # Pruning oltre max_backups
    max_bkp = int(cfg.get("max_backups", 10))
    existing = sorted(
        [d for d in backups_root.iterdir() if d.is_dir() and d.name.startswith("suite_update_")],
        key=lambda x: x.stat().st_mtime,
    )
    while len(existing) > max_bkp:
        oldest = existing.pop(0)
        shutil.rmtree(oldest, ignore_errors=True)

    return backup_dir


def _rewrite_markdown_paths(
    text: str,
    proc_dir_name: str,
    slug: str,
    is_external_user_repo_flag: bool = False,
) -> str:
    """
    Aggiorna riferimenti legacy Procedure/<slug> (e in Dual-Repo anche utente/procedure/<...>):
    - Dual-Repo Fratelli (external=True): -> procedure/<proc_dir_name>
    - Monorepo Fallback (external=False): -> utente/procedure/<proc_dir_name>
    """
    pat = legacy_path_pattern(slug)

    def _repl(match: re.Match) -> str:
        sep = match.group(1)
        if is_external_user_repo_flag:
            return f"procedure{sep}{proc_dir_name}"
        return f"utente{sep}procedure{sep}{proc_dir_name}"

    updated = pat.sub(_repl, text)
    if is_external_user_repo_flag:
        ext_pat = external_legacy_utente_path_pattern(proc_dir_name, slug)

        def _ext_repl(match: re.Match) -> str:
            dot_prefix = match.group(1) or ""
            sep = match.group(2)
            return f"{dot_prefix}procedure{sep}{proc_dir_name}"

        updated = ext_pat.sub(_ext_repl, updated)
    return updated


def _extract_proc_title(proc_md_text: str, fallback: str) -> str:
    for line in proc_md_text.splitlines():
        if line.startswith("# "):
            return re.sub(r"^#\s*", "", line).strip()
    return fallback


def ensure_user_index_entry(
    index_path: Path,
    proc_dir_name: str,
    proc_id: str,
    slug: str,
    title: str,
    is_external_user_repo_flag: bool = False,
) -> bool:
    """Aggiunge o allinea la riga della procedura in <USER_ROOT>/procedure/INDICE_UTENTE.md."""
    index_path.parent.mkdir(parents=True, exist_ok=True)
    header_rel = "procedure/" if is_external_user_repo_flag else "utente/procedure/"
    scope_note = (
        "repository utente dedicato, protetto da `SYS-005`."
        if is_external_user_repo_flag
        else "ignorato da Git, protetto da `SYS-005`."
    )
    if index_path.is_file():
        content = index_path.read_text(encoding="utf-8")
    else:
        content = (
            f"# 📚 INDICE PROCEDURE UTENTE (`{header_rel}`)\n\n"
            f"> 🔒 **Spazio Esclusivo Utilizzatore**: {scope_note}\n\n"
            "| ID | Cartella / Slug | Descrizione | Guida Quickboot |\n"
            "| :--- | :--- | :--- | :--- |\n"
        )

    changed = False
    if is_external_user_repo_flag:
        ext_pat = external_legacy_utente_path_pattern(proc_dir_name, slug)
        rewritten = ext_pat.sub(lambda m: f"{m.group(1) or ''}procedure{m.group(2)}{proc_dir_name}", content)
        if rewritten != content:
            content = rewritten
            changed = True

    if proc_id not in content and proc_dir_name not in content:
        clean_title = title.replace("|", "-")
        label_path = (
            f"procedure/{proc_dir_name}/PROCEDURA.md"
            if is_external_user_repo_flag
            else f"{proc_dir_name}/PROCEDURA.md"
        )
        new_row = f"| **`{proc_id}`** | `{slug}` | {clean_title} | [`{label_path}`](./{proc_dir_name}/PROCEDURA.md) |"
        if not content.endswith("\n"):
            content += "\n"
        content += new_row + "\n"
        changed = True

    if changed:
        index_path.write_text(content, encoding="utf-8")
    return changed


def ensure_user_agents_entry(
    agents_path: Path,
    proc_dir_name: str,
    proc_id: str,
    slug: str,
    title: str,
    is_external_user_repo_flag: bool = False,
) -> bool:
    """Aggiunge o allinea la procedura nella tabella di <USER_ROOT>/AGENTS.md."""
    agents_path.parent.mkdir(parents=True, exist_ok=True)
    header_rel = "procedure/" if is_external_user_repo_flag else "utente/procedure/"
    if agents_path.is_file():
        content = agents_path.read_text(encoding="utf-8")
    else:
        content = (
            "# 👤 CONTESTO E PROCEDURE PERSONALIZZATE UTENTE\n\n"
            f"## 📋 Procedure Aziendali Attive (`{header_rel}`)\n\n"
            "| ID | Cartella | Trigger / Descrizione | Percorso |\n"
            "| :--- | :--- | :--- | :--- |\n"
        )

    changed = False
    if is_external_user_repo_flag:
        ext_pat = external_legacy_utente_path_pattern(proc_dir_name, slug)
        rewritten = ext_pat.sub(lambda m: f"{m.group(1) or ''}procedure{m.group(2)}{proc_dir_name}", content)
        if rewritten != content:
            content = rewritten
            changed = True

    if proc_id not in content and proc_dir_name not in content:
        clean_title = title.replace("|", "-")
        label_path = (
            f"procedure/{proc_dir_name}/PROCEDURA.md"
            if is_external_user_repo_flag
            else f"utente/procedure/{proc_dir_name}/PROCEDURA.md"
        )
        new_row = f"| **`{proc_id}`** | `{slug}` | {clean_title} | [`{label_path}`](./procedure/{proc_dir_name}/PROCEDURA.md) |"
        if not content.endswith("\n"):
            content += "\n"
        content += new_row + "\n"
        changed = True

    if changed:
        agents_path.write_text(content, encoding="utf-8")
    return changed


def align_user_procedures(
    ws: Path,
    cfg: Dict[str, Any],
    manifest: Dict[str, Any],
    audit_before: Dict[str, Any],
    user_root: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Applica allineamenti sicuri alle procedure disallineate in <USER_ROOT>."""
    applied_changes: List[Dict[str, Any]] = []
    badge = manifest.get("procedura_md_rules", {}).get("required_header_badge", "> 📐 **Blueprint Standard**: v2.0")
    paths = resolve_paths(ws, cfg, user_root=user_root)
    user_proc_root = paths["user_procedures_dir"]
    user_index_path = paths["user_index_file"]
    user_agents_path = paths["user_agents_file"]
    external = paths["is_external_user_repo"]
    rel_prefix = paths["proc_rel_prefix"]
    agents_label = "AGENTS.md" if external else "utente/AGENTS.md"
    index_label = "procedure/INDICE_UTENTE.md" if external else "utente/procedure/INDICE_UTENTE.md"

    for proc_info in audit_before["procedures"]:
        if not proc_info["auto_fixable_issues"]:
            continue
        proc_dir = user_proc_root / proc_info["dir_name"]
        proc_id = proc_info["proc_id"]
        slug = proc_info["slug"]
        changes: List[str] = []

        # 1. Crea cartella sotto-procedure/ se mancante (con .gitkeep così Git la traccia)
        sub_dir = proc_dir / "sotto-procedure"
        if not sub_dir.is_dir():
            sub_dir.mkdir(parents=True, exist_ok=True)
            gitkeep = sub_dir / ".gitkeep"
            if not any(sub_dir.iterdir()):
                gitkeep.write_text("", encoding="utf-8")
            changes.append("Creata cartella sotto-procedure/ (con .gitkeep)")

        # 2. Allinea PROCEDURA.md (badge Blueprint + path procedure/ o utente/procedure/)
        proc_md = proc_dir / "PROCEDURA.md"
        title = slug
        if proc_md.is_file():
            orig = proc_md.read_text(encoding="utf-8")
            title = _extract_proc_title(orig, slug)
            updated = _rewrite_markdown_paths(
                orig, proc_dir.name, slug, is_external_user_repo_flag=external
            )
            if badge not in updated:
                badge_line = f"{badge} | **Tipo**: Utente"
                lines = updated.splitlines()
                inserted = False
                new_lines: List[str] = []
                for idx, ln in enumerate(lines):
                    new_lines.append(ln)
                    if not inserted and ln.startswith("# "):
                        new_lines.append("")
                        new_lines.append(badge_line)
                        inserted = True
                    elif inserted and idx > 0 and lines[idx - 1].startswith("# ") and ln.strip() == "":
                        # Evita doppia riga vuota subito dopo l'inserimento del badge
                        new_lines.pop()
                if not inserted:
                    new_lines = [badge_line, ""] + lines
                updated = "\n".join(new_lines)
                if orig.endswith("\n") and not updated.endswith("\n"):
                    updated += "\n"
            if updated != orig:
                proc_md.write_text(updated, encoding="utf-8")
                changes.append(f"Allineato PROCEDURA.md a Blueprint v2.0 & path {rel_prefix}/")

        # 3. Allinea sotto-procedure/*.md
        if sub_dir.is_dir():
            for smd in sorted(sub_dir.glob("*.md")):
                s_orig = smd.read_text(encoding="utf-8")
                s_upd = _rewrite_markdown_paths(
                    s_orig, proc_dir.name, slug, is_external_user_repo_flag=external
                )
                if s_upd != s_orig:
                    smd.write_text(s_upd, encoding="utf-8")
                    changes.append(f"Aggiornati path in sotto-procedure/{smd.name}")

        # 4. Allinea registrazioni in INDICE_UTENTE.md e <USER_ROOT>/AGENTS.md
        if ensure_user_index_entry(
            user_index_path, proc_dir.name, proc_id, slug, title, is_external_user_repo_flag=external
        ):
            changes.append(f"Registrata/allineata in {index_label}")
        if ensure_user_agents_entry(
            user_agents_path, proc_dir.name, proc_id, slug, title, is_external_user_repo_flag=external
        ):
            changes.append(f"Registrata/allineata in {agents_label}")

        if changes:
            applied_changes.append({
                "dir_name": proc_dir.name,
                "proc_id": proc_id,
                "actions": changes,
            })

    return applied_changes


def perform_rollback(
    ws: Path,
    cfg: Dict[str, Any],
    backup_id: str = "latest",
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Ripristina procedure/, config/, archivi/, notifiche/ e AGENTS.md dentro <USER_ROOT> da backup (senza toccare .git)."""
    paths = resolve_paths(ws, cfg, user_root=user_root)
    backups_root = paths["backups_dir"]
    if not backups_root.is_dir():
        raise FileNotFoundError(f"Cartella backup inesistente: {backups_root}")

    candidates = sorted(
        [d for d in backups_root.iterdir() if d.is_dir() and d.name.startswith("suite_update_")],
        key=lambda x: x.name,
    )
    if not candidates:
        raise FileNotFoundError("Nessun backup disponibile per il rollback.")

    if backup_id == "latest":
        target_bkp = candidates[-1]
    else:
        target_bkp = backups_root / backup_id
        if not target_bkp.is_dir():
            raise FileNotFoundError(f"Backup richiesto non trovato: {target_bkp}")

    restored: List[str] = []
    bkp_proc = target_bkp / "procedure"
    dst_proc = paths["user_procedures_dir"]
    if bkp_proc.is_dir():
        if dst_proc.exists():
            shutil.rmtree(dst_proc)
        shutil.copytree(bkp_proc, dst_proc)
        restored.append("procedure/")

    bkp_cfg = target_bkp / "config"
    dst_cfg = paths["user_config_dir"]
    if bkp_cfg.is_dir():
        if dst_cfg.exists():
            shutil.rmtree(dst_cfg)
        shutil.copytree(bkp_cfg, dst_cfg)
        restored.append("config/")

    bkp_archivi = target_bkp / "archivi"
    dst_archivi = paths["user_archivi_dir"]
    if bkp_archivi.is_dir():
        if dst_archivi.exists():
            shutil.rmtree(dst_archivi)
        shutil.copytree(bkp_archivi, dst_archivi)
        restored.append("archivi/")

    bkp_notifiche = target_bkp / "notifiche"
    dst_notifiche = paths["user_notifiche_dir"]
    if bkp_notifiche.is_dir():
        if dst_notifiche.exists():
            shutil.rmtree(dst_notifiche)
        shutil.copytree(bkp_notifiche, dst_notifiche)
        restored.append("notifiche/")

    bkp_agents = target_bkp / "AGENTS.md"
    dst_agents = paths["user_agents_file"]
    if bkp_agents.is_file():
        dst_agents.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bkp_agents, dst_agents)
        restored.append("AGENTS.md")

    return {
        "success": True,
        "backup_id": target_bkp.name,
        "user_root": str(paths["user_root"]),
        "is_external_user_repo": paths["is_external_user_repo"],
        "restored_items": restored,
    }


def format_report(payload: Dict[str, Any]) -> str:
    """Genera report canonico a 2 sezioni per il Manutentore."""
    lines: List[str] = []
    mode = payload.get("mode", "audit")
    audit_after = payload.get("audit_after") or payload.get("audit", {})
    bp_ver = audit_after.get("blueprint_version", "2.0")
    external = payload.get("is_external_user_repo", audit_after.get("is_external_user_repo", False))
    arch_label = "Dual-Repo Fratelli" if external else "Monorepo Fallback (./utente/)"
    proc_rel = "procedure/" if external else "utente/procedure/"

    # Banner Livello 2 eventuale
    cu_warn = payload.get("computer_use_build", {}).get("warning")
    bo_warn = payload.get("backoffice_suite_plugin", {}).get("warning")
    so_warn = payload.get("scadenze_ordini_plugin", {}).get("warning")
    pa_warn = payload.get("preventivi_auto_plugin", {}).get("warning")
    vs_warn = payload.get("video_studio_plugin", {}).get("warning")
    if (
        audit_after.get("total_manual", 0) > 0
        or payload.get("git_pull", {}).get("status") == "WARN_PULL_FAILED"
        or cu_warn
        or bo_warn
        or so_warn
        or pa_warn
        or vs_warn
    ):
        lines.append("> [!IMPORTANT]")
        lines.append("> ### 🚨 PROMEMORIA ATTIVO: Verifiche Richieste Post-Aggiornamento Suite")
        if payload.get("git_pull", {}).get("status") == "WARN_PULL_FAILED":
            lines.append(f"> - **Condizione rilevata**: `git pull` non completato automaticamente ({payload['git_pull'].get('status')}).")
        if cu_warn:
            lines.append(f"> - **Condizione rilevata (`computer-use`)**: {cu_warn}")
        if bo_warn:
            lines.append(f"> - **Condizione rilevata (`backoffice-suite`)**: {bo_warn}")
        if so_warn:
            lines.append(f"> - **Condizione rilevata (`scadenze-ordini`)**: {so_warn}")
        if pa_warn:
            lines.append(f"> - **Condizione rilevata (`preventivi-auto`)**: {pa_warn}")
        if vs_warn:
            lines.append(f"> - **Condizione rilevata (`video-studio`)**: {vs_warn}")
        if audit_after.get("total_manual", 0) > 0:
            lines.append(f"> - **Condizione rilevata**: {audit_after['total_manual']} gap strutturali richiedono intervento guidato su codice/test.")
        lines.append("> - 👉 **Azione Operativa Richiesta**: Controllare i dettagli in Sezione 1 e Sezione 2.")
        lines.append("")

    lines.append(f"# 🔄 AGGIORNAMENTO & AUDIT SUITE (SYS-005 — Blueprint v{bp_ver})")
    lines.append("")
    lines.append("## 📋 SEZIONE 1: RIEPILOGO AGGIORNAMENTO & BACKUP")
    lines.append(f"- **Modalità eseguita**: `{mode}` (`{arch_label}`)")
    if payload.get("engine_root") or audit_after.get("engine_root"):
        lines.append(f"- **Engine Root**: `{payload.get('engine_root') or audit_after.get('engine_root')}`")
    if payload.get("user_root") or audit_after.get("user_root"):
        lines.append(f"- **User Root**: `{payload.get('user_root') or audit_after.get('user_root')}`")
    if "git_pull" in payload:
        gp = payload["git_pull"]
        lines.append(f"- **Stato `git pull` Engine (solo Engine)**: `{gp['status']}`")
    if "computer_use_build" in payload:
        cub = payload["computer_use_build"]
        fb_state = "PRESENTE" if cub.get("prebuilt_fallback_available") else "ASSENTE"
        lines.append(
            f"- **Auto-Build Plugin `computer-use` (`csc.exe`)**: `{cub['status']}` "
            f"(Fallback `{cub.get('prebuilt_path', 'bin/prebuilt/ComputerUseWorker.exe')}`: `{fb_state}`)"
        )
        if cub.get("legacy_bg_desktop_removed"):
            lines.append("  - 🧹 **Pulizia Legacy `bg-desktop`**: rimosse vecchie directory globali `~/.gemini/config/(plugins|skills)/bg-desktop`.")
        if cub.get("warning"):
            lines.append(f"  - ⚠️ **Warning `computer-use`**: {cub['warning']}")
    if "backoffice_suite_plugin" in payload:
        bop = payload["backoffice_suite_plugin"]
        ver_src = bop.get("source_version")
        ver_dst = bop.get("installed_version")
        ver_info = f"v{ver_src}" if ver_src else "n/d"
        if ver_dst and ver_dst != ver_src:
            ver_info = f"{ver_info} / installata v{ver_dst}"
        files_changed = bop.get("files_changed", 0)
        files_total = bop.get("files_total", 0)
        dst_path = bop.get("global_plugin_path") or "~/.gemini/config/plugins/backoffice-suite"
        lines.append(
            f"- **Sync Plugin `backoffice-suite`**: `{bop['status']}` "
            f"(versione `{ver_info}`, file `{files_changed}/{files_total}`, destinazione `{dst_path}`)"
        )
        if bop.get("warning"):
            lines.append(f"  - ⚠️ **Warning `backoffice-suite`**: {bop['warning']}")
    if "scadenze_ordini_plugin" in payload:
        sop = payload["scadenze_ordini_plugin"]
        ver_src = sop.get("source_version")
        ver_dst = sop.get("installed_version")
        ver_info = f"v{ver_src}" if ver_src else "n/d"
        if ver_dst and ver_dst != ver_src:
            ver_info = f"{ver_info} / installata v{ver_dst}"
        files_changed = sop.get("files_changed", 0)
        files_total = sop.get("files_total", 0)
        dst_path = sop.get("global_plugin_path") or "~/.gemini/config/plugins/scadenze-ordini"
        lines.append(
            f"- **Sync Plugin `scadenze-ordini`**: `{sop['status']}` "
            f"(versione `{ver_info}`, file `{files_changed}/{files_total}`, destinazione `{dst_path}`)"
        )
        if sop.get("warning"):
            lines.append(f"  - ⚠️ **Warning `scadenze-ordini`**: {sop['warning']}")
    if "preventivi_auto_plugin" in payload:
        pap = payload["preventivi_auto_plugin"]
        ver_src = pap.get("source_version")
        ver_dst = pap.get("installed_version")
        ver_info = f"v{ver_src}" if ver_src else "n/d"
        if ver_dst and ver_dst != ver_src:
            ver_info = f"{ver_info} / installata v{ver_dst}"
        files_changed = pap.get("files_changed", 0)
        files_total = pap.get("files_total", 0)
        dst_path = pap.get("global_plugin_path") or "~/.gemini/config/plugins/preventivi-auto"
        lines.append(
            f"- **Sync Plugin `preventivi-auto`**: `{pap['status']}` "
            f"(versione `{ver_info}`, file `{files_changed}/{files_total}`, destinazione `{dst_path}`)"
        )
        if pap.get("warning"):
            lines.append(f"  - ⚠️ **Warning `preventivi-auto`**: {pap['warning']}")
    if "video_studio_plugin" in payload:
        vsp = payload["video_studio_plugin"]
        ver_src = vsp.get("source_version")
        ver_dst = vsp.get("installed_version")
        ver_info = f"v{ver_src}" if ver_src else "n/d"
        if ver_dst and ver_dst != ver_src:
            ver_info = f"{ver_info} / installata v{ver_dst}"
        files_changed = vsp.get("files_changed", 0)
        files_total = vsp.get("files_total", 0)
        dst_path = vsp.get("global_plugin_path") or "~/.gemini/config/plugins/video-studio"
        lines.append(
            f"- **Sync Plugin `video-studio`**: `{vsp['status']}` "
            f"(versione `{ver_info}`, file `{files_changed}/{files_total}`, destinazione `{dst_path}`)"
        )
        if vsp.get("warning"):
            lines.append(f"  - ⚠️ **Warning `video-studio`**: {vsp['warning']}")
    if payload.get("backup_created"):
        lines.append(f"- **Backup automatico creato**: `{payload['backup_created']}`")
    else:
        lines.append("- **Backup automatico**: *Non necessario (nessuna modifica richiesta ai file utente)*")

    archivi_audit = audit_after.get("user_archivi_audit")
    if isinstance(archivi_audit, dict):
        a_status = archivi_audit.get("status", "UNKNOWN")
        if a_status == "OK":
            count_info = (
                f" ({archivi_audit['archivi_count']} archivi censiti)"
                if archivi_audit.get("archivi_count") is not None
                else ""
            )
            lines.append(f"- **Archivi utente (`archivi/manifest.json`)**: `OK`{count_info}")
        elif a_status == "MISSING":
            lines.append(
                f"- **Archivi utente (`archivi/manifest.json`)**: `MISSING` — "
                f"*{archivi_audit.get('suggestion', 'Eseguire python tools/archivi_manager.py init')}*"
            )
        else:
            lines.append(
                f"- **Archivi utente (`archivi/manifest.json`)**: ⚠️ `{a_status}` — "
                f"{archivi_audit.get('warning') or archivi_audit.get('message', '')}"
            )

    applied = payload.get("applied_changes", [])
    if applied:
        lines.append("- **Allineamenti automatici applicati**:")
        for ch in applied:
            lines.append(f"  - `{ch['dir_name']}`: " + "; ".join(ch["actions"]))
    lines.append("")

    lines.append("## 🔍 SEZIONE 2: STATO ALLINEAMENTO PROCEDURE UTENTE vs BLUEPRINT")
    procs = audit_after.get("procedures", [])
    if not procs:
        lines.append(f"*Nessuna procedura utente trovata in `{proc_rel}`.*")
    else:
        lines.append("| ID | Cartella Procedura | Stato Blueprint | Note / Azioni |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for p in procs:
            if p["compliant"]:
                status_str = f"🟢 CONFORME (v{bp_ver})"
                notes = "Nessuna azione richiesta"
            else:
                issues = [i["detail"] for i in (p["auto_fixable_issues"] + p["manual_issues"])]
                status_str = "🟡 DISALLINEATA (auto-fixable)" if not p["manual_issues"] else "🔴 GAP STRUTTURALE"
                notes = " ; ".join(issues)
            lines.append(f"| `{p['proc_id']}` | `{p['dir_name']}` | {status_str} | {notes} |")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="SYS-005: Aggiornamento & Allineamento Suite Engine/Utente")
    parser.add_argument("--workspace", help="Percorso root repository Engine (default: get_engine_root())")
    parser.add_argument(
        "--user-root",
        help="Percorso root repository/cartella Utente (default: auto-rilevato da BACKOFFICE_USER_DIR, repo fratello o <engine>/utente)",
    )
    parser.add_argument("--config", help="Percorso alternativo config_update.json")
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("status", "audit"):
        p_a = sub.add_parser(cmd_name, help="Verifica allineamento procedure utente vs Blueprint e stato plugin nativi")
        p_a.add_argument("--skip-build", action="store_true", help="Salta la ricompilazione di computer-use e il sync di backoffice-suite durante status")
        p_a.add_argument("--dry-run", action="store_true", help="Simula build/sync dei plugin senza scritture su disco")
        p_a.add_argument("--json", action="store_true", help="Output JSON strutturato")

    p_u = sub.add_parser("update", help="Esegue git pull (solo Engine), auto-build computer-use, sync plugin backoffice-suite, backup su disallineamenti e allineamento a Blueprint")
    p_u.add_argument("--skip-pull", action="store_true", help="Salta git pull ed esegue solo verifica/allineamento locale")
    p_u.add_argument("--skip-build", action="store_true", help="Salta la ricompilazione automatica di computer-use")
    p_u.add_argument("--dry-run", action="store_true", help="Simula l'aggiornamento senza git pull, build, sync plugin, backup o scritture su disco")
    p_u.add_argument("--force-backup", action="store_true", help="Forza la creazione del backup anche se già allineato")
    p_u.add_argument("--json", action="store_true", help="Output JSON strutturato")

    p_r = sub.add_parser("rollback", help="Ripristina i dati utente da un backup precedente")
    p_r.add_argument("--backup", default="latest", help="Nome cartella backup o 'latest' (default: latest)")
    p_r.add_argument("--json", action="store_true", help="Output JSON strutturato")

    args = parser.parse_args()
    ws = Path(args.workspace).expanduser().resolve() if args.workspace else get_engine_root()
    explicit_user_root = Path(args.user_root).expanduser().resolve() if args.user_root else None
    cfg = load_updater_config(ws, Path(args.config) if args.config else None)
    manifest = load_blueprint_manifest(ws, cfg)
    paths = resolve_paths(ws, cfg, user_root=explicit_user_root)
    user_root = paths["user_root"]
    external = paths["is_external_user_repo"]

    if args.command in ("status", "audit"):
        audit_res = run_audit_all(ws, cfg, manifest, user_root=user_root)
        is_dry_run = bool(getattr(args, "dry_run", False))
        exec_build = (args.command == "status") and not getattr(args, "skip_build", False) and not is_dry_run
        exec_bo_sync = (args.command == "status") and not getattr(args, "skip_build", False) and not is_dry_run
        cu_build = run_computer_use_build(ws, execute_build=exec_build)
        bo_plugin = sync_backoffice_suite_plugin(ws, execute_sync=exec_bo_sync, dry_run=is_dry_run)
        so_plugin = sync_scadenze_ordini_plugin(ws, execute_sync=exec_bo_sync, dry_run=is_dry_run)
        pa_plugin = sync_preventivi_auto_plugin(ws, execute_sync=exec_bo_sync, dry_run=is_dry_run)
        vs_plugin = sync_video_studio_plugin(ws, execute_sync=exec_bo_sync, dry_run=is_dry_run)
        payload: Dict[str, Any] = {
            "mode": args.command,
            "dry_run": is_dry_run,
            "engine_root": str(ws),
            "user_root": str(user_root),
            "is_external_user_repo": external,
            "computer_use_build": cu_build,
            "backoffice_suite_plugin": bo_plugin,
            "scadenze_ordini_plugin": so_plugin,
            "preventivi_auto_plugin": pa_plugin,
            "video_studio_plugin": vs_plugin,
            "audit": audit_res,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(format_report(payload))
        return 0

    if args.command == "update":
        is_dry_run = bool(getattr(args, "dry_run", False))
        if is_dry_run:
            gp = run_git_pull(ws, cfg, skip_pull=True)
            gp["status"] = "SKIPPED (--dry-run)"
            cu_build = run_computer_use_build(ws, execute_build=False)
            bo_plugin = sync_backoffice_suite_plugin(ws, execute_sync=False, dry_run=True)
            so_plugin = sync_scadenze_ordini_plugin(ws, execute_sync=False, dry_run=True)
            pa_plugin = sync_preventivi_auto_plugin(ws, execute_sync=False, dry_run=True)
            vs_plugin = sync_video_studio_plugin(ws, execute_sync=False, dry_run=True)
            audit_before = run_audit_all(ws, cfg, manifest, user_root=user_root)
            backup_created: Optional[str] = None
            backup_created_path: Optional[str] = None
            applied_changes: List[Dict[str, Any]] = []
            audit_after = audit_before
        else:
            gp = run_git_pull(ws, cfg, skip_pull=args.skip_pull)
            cu_build = run_computer_use_build(ws, execute_build=not getattr(args, "skip_build", False))
            bo_plugin = sync_backoffice_suite_plugin(ws, execute_sync=True, dry_run=False)
            so_plugin = sync_scadenze_ordini_plugin(ws, execute_sync=True, dry_run=False)
            pa_plugin = sync_preventivi_auto_plugin(ws, execute_sync=True, dry_run=False)
            vs_plugin = sync_video_studio_plugin(ws, execute_sync=True, dry_run=False)
            # Ricarica manifest dopo eventuale git pull sull'Engine
            manifest = load_blueprint_manifest(ws, cfg)
            audit_before = run_audit_all(ws, cfg, manifest, user_root=user_root)
            backup_created = None
            backup_created_path = None
            applied_changes = []

            if audit_before["total_auto_fixable"] > 0 or args.force_backup:
                bkp_dir = create_backup(
                    ws,
                    cfg,
                    manifest.get("schema_version", "2.0"),
                    reason="pre_suite_update",
                    user_root=user_root,
                )
                backup_created_path = str(bkp_dir)
                if not external and bkp_dir.is_relative_to(ws):
                    backup_created = str(bkp_dir.relative_to(ws)).replace("\\", "/")
                else:
                    backup_created = str(bkp_dir)

            if audit_before["total_auto_fixable"] > 0:
                applied_changes = align_user_procedures(ws, cfg, manifest, audit_before, user_root=user_root)

            audit_after = run_audit_all(ws, cfg, manifest, user_root=user_root)
        payload = {
            "mode": "update",
            "dry_run": is_dry_run,
            "engine_root": str(ws),
            "user_root": str(user_root),
            "is_external_user_repo": external,
            "git_pull": gp,
            "computer_use_build": cu_build,
            "backoffice_suite_plugin": bo_plugin,
            "scadenze_ordini_plugin": so_plugin,
            "preventivi_auto_plugin": pa_plugin,
            "video_studio_plugin": vs_plugin,
            "backup_created": backup_created,
            "backup_created_path": backup_created_path,
            "applied_changes": applied_changes,
            "audit_before": audit_before,
            "audit_after": audit_after,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(format_report(payload))
        return 0

    if args.command == "rollback":
        rb = perform_rollback(ws, cfg, backup_id=args.backup, user_root=user_root)
        if args.json:
            print(json.dumps(rb, indent=2, ensure_ascii=False))
        else:
            print("## 📋 SEZIONE 1: RIEPILOGO ROLLBACK COMPLETATO")
            print(f"- **Backup ripristinato**: `{rb['backup_id']}`")
            print(f"- **User Root**: `{rb['user_root']}`")
            print(f"- **Elementi ripristinati**: {', '.join(rb['restored_items'])}")
            print("\n## 🔍 SEZIONE 2: VERIFICA POST-ROLLBACK")
            print("- Eseguire `suite_updater.py audit` per controllare lo stato risultante delle procedure utente.")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
