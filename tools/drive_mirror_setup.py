#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/drive_mirror_setup.py
---------------------------
Wizard CLI deterministico, sicuro (safe-by-default) e 100% Python stdlib per:
1. `discover`: ricognizione read-only delle cartelle documentali candidate,
   rilevamento Google Drive for Desktop, stato OAuth standalone, Task Scheduler e health.
2. `add-source`: registrazione atomica multi-sorgente separando metadati portabili
   (`profilo_azienda.json -> archivi_e_integrazioni.work_sources[]` + rigenerazione
   `PROFILO_AZIENDA.md`) e mapping locale (`local_machine.json -> drive_mirror.sources[<id>]`).
3. `remove-source`: rimozione pulita di una sorgente da profilo portabile e config locale.
4. `scheduler status|install|run-now|remove`: gestione Task Scheduler Windows silente
   (`pythonw.exe` diretto o fallback PowerShell nascosto zero-VBS) senza finestre console nere.

Sicurezza & Invarianti:
- Zero dipendenze esterne (solo Python stdlib), UTF-8 e Windows-safe.
- Safe-by-default: `add-source`, `remove-source` e `scheduler install|run-now|remove`
  eseguono in `dry_run: true` se non si passa esplicitamente `--apply`.
- Zero path assoluti Windows in `profilo_azienda.json` / `PROFILO_AZIENDA.md`.
- Zero segreti OAuth stampati in stdout/stderr.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from tools import drive_mirror as dm
from tools import workspace_paths as wp

# ============================================================================
# COSTANTI & VALIDAZIONE
# ============================================================================

SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
VALID_MODES = ("api_mirror", "native_drive")
VALID_EXTENSION_PROFILES = ("office", "all", "custom")
_WINDOWS_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\]")

DEFAULT_DISCOVER_MAX_DEPTH = 4
DEFAULT_DISCOVER_MAX_FILES = 5000
DRIVE_ROOT_MAX_DEPTH = 2
DRIVE_ROOT_MAX_FILES = 1000

HEAVY_SYSTEM_DIR_NAMES = frozenset({
    "appdata",
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "$recycle.bin",
    "system volume information",
    "recovery",
    "perflogs",
    "msocache",
    ".vscode",
    ".idea",
})

_QUICKBOOT_MODULE_CACHE: Any = None


def _load_quickboot_module() -> Any:
    """Carica dinamicamente `quickboot_manager.py` dall'Engine senza sporcare `sys.path`."""
    global _QUICKBOOT_MODULE_CACHE
    if _QUICKBOOT_MODULE_CACHE is not None:
        return _QUICKBOOT_MODULE_CACHE

    qm_path = (
        wp.get_system_procedures_dir(engine_root=_ENGINE_ROOT)
        / "SYS-000-quickboot-azienda"
        / "quickboot_manager.py"
    )
    if not qm_path.is_file():
        raise FileNotFoundError(f"quickboot_manager.py non trovato: {qm_path}")

    spec = importlib.util.spec_from_file_location("bo_quickboot_manager", str(qm_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Impossibile caricare modulo quickboot_manager da: {qm_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _QUICKBOOT_MODULE_CACHE = module
    return module


def _resolve_user_root(user_root: Optional[Path | str] = None) -> Path:
    if user_root is not None:
        return Path(user_root).expanduser().resolve()
    return wp.get_user_root(engine_root=_ENGINE_ROOT)


def _norm_path_key(path: Path | str) -> str:
    try:
        resolved = str(Path(path).expanduser().resolve())
    except OSError:
        resolved = str(Path(path).expanduser())
    return os.path.normcase(os.path.normpath(resolved))


def _is_under_or_equal(candidate: Path, root_str: Optional[str]) -> bool:
    if not root_str:
        return False
    try:
        cand_key = _norm_path_key(candidate)
        root_key = _norm_path_key(root_str)
    except Exception:
        return False
    if cand_key == root_key:
        return True
    sep = os.sep
    if not root_key.endswith(sep):
        root_key = root_key + sep
    return cand_key.startswith(root_key)


def _contains_windows_abs_path(value: Any) -> bool:
    if isinstance(value, str):
        s = value.strip()
        return bool(_WINDOWS_ABS_PATH_RE.search(s)) or s.startswith("\\\\")
    if isinstance(value, dict):
        return any(_contains_windows_abs_path(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_windows_abs_path(v) for v in value)
    return False


def _slugify_id(raw: str) -> str:
    text = unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii")
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text:
        return "work_source"
    if not text[0].isalnum():
        text = "s_" + text
    return text[:48].rstrip("_") or "work_source"


def _normalize_allowed_ext_arg(raw_arg: Optional[str | Sequence[str]]) -> List[str]:
    if not raw_arg:
        return []
    tokens: List[str] = []
    if isinstance(raw_arg, str):
        tokens = [t.strip() for t in raw_arg.split(",")]
    else:
        for item in raw_arg:
            tokens.extend(t.strip() for t in str(item or "").split(","))
    out: set[str] = set()
    for tok in tokens:
        if not tok:
            continue
        low = tok.lower()
        if not low.startswith("."):
            low = "." + low
        out.add(low)
    return sorted(out)


def _normalize_max_mb(raw_mb: float) -> int | float:
    val = float(raw_mb)
    if val < 0:
        raise ValueError(f"--max-file-mb deve essere >= 0 (ricevuto: {raw_mb})")
    return int(val) if val.is_integer() else round(val, 2)


# ============================================================================
# RILEVAMENTO GOOGLE DRIVE FOR DESKTOP (WINDOWS, READ-ONLY, TIMEOUT 5s)
# ============================================================================

def _resolve_windows_lnk(lnk_path: Path, timeout: int = 5) -> Optional[str]:
    """Risolve il target di un file `.lnk` su Windows via PowerShell WScript.Shell."""
    if os.name != "nt" or not lnk_path.is_file():
        return None
    env = dict(os.environ)
    env["BO_LNK_PATH"] = str(lnk_path)
    ps_script = (
        "$sh = New-Object -ComObject WScript.Shell; "
        "$sc = $sh.CreateShortcut($env:BO_LNK_PATH); "
        "if ($sc.TargetPath) { Write-Output $sc.TargetPath }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            errors="replace",
        )
        if proc.returncode == 0:
            target = proc.stdout.strip()
            if target:
                return target
    except Exception:
        return None
    return None


def detect_google_drive_desktop() -> Dict[str, Any]:
    """
    Rileva in sola lettura Google Drive for Desktop su Windows:
    - Processo `GoogleDriveFS.exe` (`tasklist`, timeout 5s)
    - Volume `G:\\` (`Il mio Drive`, `My Drive`, `.lnk`) o cartelle comuni `D:\\Drive`, `~/Google Drive`.
    """
    if os.name != "nt":
        return {
            "detected": False,
            "running": False,
            "mount_drive": None,
            "mirror_root": None,
        }

    running = False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq GoogleDriveFS.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            errors="replace",
        )
        if proc.returncode == 0 and "googledrivefs.exe" in (proc.stdout or "").lower():
            running = True
    except Exception:
        running = False

    mount_drive: Optional[str] = None
    mirror_root: Optional[str] = None

    g_drive = Path("G:\\")
    # Controllo diretto delle sottocartelle note anche se la root G:\ è bloccata dalla sandbox Windows
    for subdir_name in ("Il mio Drive", "My Drive"):
        cand_dir = g_drive / subdir_name
        try:
            if cand_dir.is_dir():
                mount_drive = "G:\\"
                mirror_root = str(cand_dir)
                break
        except OSError:
            continue

    if mirror_root is None:
        try:
            if g_drive.exists():
                mount_drive = "G:\\"
                for lnk_name in ("Il mio Drive.lnk", "My Drive.lnk"):
                    cand_lnk = g_drive / lnk_name
                    if cand_lnk.is_file():
                        resolved_target = _resolve_windows_lnk(cand_lnk, timeout=5)
                        if resolved_target and Path(resolved_target).is_dir():
                            mirror_root = str(Path(resolved_target).resolve())
                            break
        except OSError:
            pass

    if mirror_root is None:
        common_roots = [
            Path("D:\\Drive"),
            Path.home() / "Google Drive",
            Path.home() / "My Drive",
            Path.home() / "Il mio Drive",
        ]
        for cand in common_roots:
            try:
                if cand.is_dir():
                    mirror_root = str(cand.resolve())
                    break
            except OSError:
                continue

    detected = bool(running or mount_drive or mirror_root)
    return {
        "detected": detected,
        "running": running,
        "mount_drive": mount_drive,
        "mirror_root": mirror_root,
    }


# ============================================================================
# 1. DISCOVER (100% READ-ONLY, PROTETTO DA LIMITI ANTI-BLOAT)
# ============================================================================

def _scan_candidate_directory(
    directory: Path,
    *,
    max_file_mb: float,
    extensions_profile: str,
    max_depth: int,
    max_files_scan: int,
) -> Dict[str, Any]:
    """Scansione leggera read-only (solo `stat`, zero lettura/hash) con limiti rigidi."""
    base = directory.resolve()
    eligible_count = 0
    eligible_bytes = 0
    skipped_large_count = 0
    skipped_extension_count = 0
    skipped_blocked_count = 0
    skipped_sqlite_count = 0
    scanned_files = 0
    scan_truncated = False

    base_parts_len = len(base.parts)

    def _on_walk_error(_err: OSError) -> None:
        return None

    for root, dirs, files in os.walk(base, topdown=True, onerror=_on_walk_error, followlinks=False):
        root_p = Path(root)
        depth = max(0, len(root_p.parts) - base_parts_len)

        # Filtra sottocartelle di sistema/pesanti e bloccate
        kept_dirs: List[str] = []
        for dname in sorted(dirs):
            low = dname.lower()
            if low in HEAVY_SYSTEM_DIR_NAMES:
                continue
            try:
                d_rel = (root_p / dname).relative_to(base)
            except ValueError:
                continue
            blocked, _ = dm.is_blocked_path(d_rel)
            if blocked:
                skipped_blocked_count += 1
                continue
            kept_dirs.append(dname)

        if depth >= max_depth:
            if kept_dirs:
                scan_truncated = True
            dirs[:] = []
        else:
            dirs[:] = kept_dirs

        for fname in sorted(files):
            if scanned_files >= max_files_scan:
                scan_truncated = True
                break
            scanned_files += 1
            file_p = root_p / fname
            try:
                rel_p = file_p.relative_to(base)
            except ValueError:
                continue
            rel_str = rel_p.as_posix()

            eligible, category, _reason = dm.evaluate_file_eligibility(
                file_p,
                rel_str,
                max_file_mb=max_file_mb,
                extensions_profile=extensions_profile,
                allowed_extensions=None,
                include_sqlite=False,
            )
            if eligible:
                eligible_count += 1
                try:
                    eligible_bytes += file_p.stat().st_size
                except OSError:
                    pass
            elif category == "skipped_too_large":
                skipped_large_count += 1
            elif category == "skipped_extension":
                skipped_extension_count += 1
            elif category == "skipped_blocked":
                skipped_blocked_count += 1
            elif category == "skipped_sqlite":
                skipped_sqlite_count += 1
            else:
                skipped_blocked_count += 1

        if scan_truncated and scanned_files >= max_files_scan:
            break

    return {
        "eligible_docs_count": eligible_count,
        "eligible_docs_mb": round(eligible_bytes / (1024.0 * 1024.0), 2),
        "skipped_large_count": skipped_large_count,
        "skipped_extension_count": skipped_extension_count,
        "skipped_blocked_count": skipped_blocked_count,
        "skipped_sqlite_count": skipped_sqlite_count,
        "scanned_files_count": scanned_files,
        "scan_truncated": scan_truncated,
    }


def _suggest_label_and_id(path: Path, role_hint: str) -> Tuple[str, str]:
    name = path.name.strip()
    if role_hint == "drive_root":
        label = f"Google Drive ({name})" if name else "Google Drive"
        slug = _slugify_id(name or "google_drive")
        return label, slug
    if role_hint == "work_dir":
        label = name or "Documenti di Lavoro"
        slug = _slugify_id(name or "documenti_lavoro")
        return label, slug
    if role_hint == "documents":
        return "Documenti Utente", "documenti"
    if role_hint == "desktop":
        return "Desktop Utente", "desktop"
    label = name or str(path)
    return label, _slugify_id(name or "cartella_extra")


def cmd_discover(
    *,
    user_root: Optional[Path] = None,
    extra_dirs: Optional[Sequence[str]] = None,
    max_file_mb: float = dm.DEFAULT_MAX_FILE_MB,
    extensions_profile: str = "office",
    max_depth: int = DEFAULT_DISCOVER_MAX_DEPTH,
    max_files_scan: int = DEFAULT_DISCOVER_MAX_FILES,
) -> Dict[str, Any]:
    """Ricognizione 100% read-only delle sorgenti documentali, Google Drive Desktop, auth e scheduler."""
    resolved_user_root = _resolve_user_root(user_root)
    norm_max_mb = _normalize_max_mb(max_file_mb)
    ext_profile = str(extensions_profile or "office").strip().lower()
    if ext_profile not in VALID_EXTENSION_PROFILES:
        raise ValueError(
            f"extensions_profile non valido: '{ext_profile}' (ammessi: {', '.join(VALID_EXTENSION_PROFILES)})"
        )
    eff_max_depth = max(1, int(max_depth))
    eff_max_files = max(1, int(max_files_scan))

    gdrive_desktop = detect_google_drive_desktop()
    configured_sources = dm.load_merged_sources(user_root=resolved_user_root)

    # Mappa path locale normalizzato -> source_id già configurato
    configured_by_path: Dict[str, str] = {}
    for src in configured_sources:
        lp = str(src.get("local_path") or "").strip()
        if lp:
            configured_by_path[_norm_path_key(lp)] = str(src["id"])

    # Raccogli cartelle candidate deduplicate per path reale
    raw_candidates: List[Tuple[Path, str, int, int]] = []
    work_dir = wp.get_work_dir(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    if work_dir is not None:
        raw_candidates.append((work_dir, "work_dir", eff_max_depth, eff_max_files))

    home = Path.home()
    raw_candidates.append((home / "Documents", "documents", eff_max_depth, eff_max_files))
    raw_candidates.append((home / "Desktop", "desktop", eff_max_depth, eff_max_files))

    for extra in extra_dirs or []:
        if str(extra or "").strip():
            raw_candidates.append((Path(str(extra)).expanduser(), "extra", eff_max_depth, eff_max_files))

    if gdrive_desktop.get("mirror_root"):
        raw_candidates.append((
            Path(str(gdrive_desktop["mirror_root"])),
            "drive_root",
            min(eff_max_depth, DRIVE_ROOT_MAX_DEPTH),
            min(eff_max_files, DRIVE_ROOT_MAX_FILES),
        ))

    candidates_out: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    used_slugs: set[str] = set()

    for raw_path, role_hint, c_depth, c_max_files in raw_candidates:
        try:
            if not raw_path.exists() or not raw_path.is_dir():
                continue
            resolved_p = raw_path.resolve()
        except OSError:
            continue

        norm_key = _norm_path_key(resolved_p)
        if norm_key in seen_keys:
            continue
        seen_keys.add(norm_key)

        is_native = _is_under_or_equal(resolved_p, gdrive_desktop.get("mirror_root")) or _is_under_or_equal(
            resolved_p, gdrive_desktop.get("mount_drive")
        )
        suggested_mode = "native_drive" if is_native else "api_mirror"
        label_sugg, base_slug = _suggest_label_and_id(resolved_p, role_hint)
        id_sugg = base_slug
        suffix = 2
        while id_sugg in used_slugs:
            id_sugg = f"{base_slug[:44]}_{suffix}"
            suffix += 1
        used_slugs.add(id_sugg)

        stats = _scan_candidate_directory(
            resolved_p,
            max_file_mb=float(norm_max_mb),
            extensions_profile=ext_profile,
            max_depth=c_depth,
            max_files_scan=c_max_files,
        )

        configured_id = configured_by_path.get(norm_key)
        candidates_out.append({
            "path": str(resolved_p),
            "label_suggestion": label_sugg,
            "id_suggestion": id_sugg,
            "suggested_mode": suggested_mode,
            "eligible_docs_count": stats["eligible_docs_count"],
            "eligible_docs_mb": stats["eligible_docs_mb"],
            "skipped_large_count": stats["skipped_large_count"],
            "skipped_extension_count": stats["skipped_extension_count"],
            "skipped_blocked_count": stats["skipped_blocked_count"],
            "scan_truncated": stats["scan_truncated"],
            "already_configured": configured_id is not None,
            "configured_source_id": configured_id,
        })

    try:
        oauth_standalone = dm.inspect_standalone_auth(user_root=resolved_user_root, verify_refresh=False)
    except OSError:
        oauth_standalone = {
            "token_found": False,
            "independent_from_antigravity": False,
            "has_drive_scope": False,
            "has_refresh_token": False,
        }
    scheduler_status = get_scheduler_status(user_root=resolved_user_root)
    health_status = dm.read_health_status(user_root=resolved_user_root)

    return {
        "ok": True,
        "action": "discover",
        "user_root": str(resolved_user_root),
        "scan_limits": {
            "max_file_mb": norm_max_mb,
            "extensions_profile": ext_profile,
            "max_depth": eff_max_depth,
            "max_files_scan": eff_max_files,
        },
        "google_drive_desktop": gdrive_desktop,
        "candidates": candidates_out,
        "oauth_standalone": oauth_standalone,
        "scheduler": scheduler_status,
        "health": health_status,
        "configured_sources": configured_sources,
    }


# ============================================================================
# 2. ADD-SOURCE & 3. REMOVE-SOURCE (SAFE-BY-DEFAULT)
# ============================================================================

def _load_or_init_profile(qm: Any, prof_path: Path) -> Dict[str, Any]:
    template_path = wp.get_engine_profile_template(engine_root=_ENGINE_ROOT)
    if prof_path.is_file():
        return qm.load_profile(profile_path=prof_path, template_path=template_path, auto_init=False)
    if template_path.is_file():
        return qm.load_profile(profile_path=prof_path, template_path=template_path, auto_init=True)
    return qm._default_v2_template()


def cmd_add_source(
    *,
    source_id: str,
    label: str,
    local_path: str,
    mode: str,
    description: str = "",
    remote_folder_name: Optional[str] = None,
    remote_folder_id: Optional[str] = None,
    max_file_mb: float = dm.DEFAULT_MAX_FILE_MB,
    extensions_profile: str = "office",
    allowed_ext: Optional[str | Sequence[str]] = None,
    include_sqlite: bool = False,
    create_remote: bool = False,
    apply: bool = False,
    user_root: Optional[Path] = None,
    drive_client: Optional[dm.DriveClient] = None,
) -> Dict[str, Any]:
    """Registra o aggiorna una sorgente documentale (portabile in profilo + locale in local_machine.json)."""
    resolved_user_root = _resolve_user_root(user_root)

    clean_id = str(source_id or "").strip()
    if not SOURCE_ID_RE.match(clean_id):
        raise ValueError(
            f"ID sorgente non valido: '{clean_id}' (deve rispettare ^[a-z0-9][a-z0-9_-]{{0,47}}$)"
        )

    clean_mode = str(mode or "").strip().lower()
    if clean_mode not in VALID_MODES:
        raise ValueError(f"Mode non valido: '{clean_mode}' (ammessi: {', '.join(VALID_MODES)})")

    ext_profile = str(extensions_profile or "office").strip().lower()
    if ext_profile not in VALID_EXTENSION_PROFILES:
        raise ValueError(
            f"extensions_profile non valido: '{ext_profile}' (ammessi: {', '.join(VALID_EXTENSION_PROFILES)})"
        )

    clean_label = str(label or "").strip()
    if not clean_label:
        raise ValueError("--label non può essere vuoto.")

    clean_description = str(description or "").strip()
    norm_max_mb = _normalize_max_mb(max_file_mb)
    norm_allowed_exts = _normalize_allowed_ext_arg(allowed_ext)

    if ext_profile == "custom" and not norm_allowed_exts:
        raise ValueError("Con --extensions-profile custom è necessario specificare --allowed-ext (es. .pdf,.docx).")

    raw_local = str(local_path or "").strip()
    if not raw_local:
        raise ValueError("--local-path non può essere vuoto.")
    resolved_local_path = Path(raw_local).expanduser().resolve()
    local_path_exists = resolved_local_path.is_dir()

    clean_remote_name = (
        str(remote_folder_name).strip()
        if remote_folder_name and str(remote_folder_name).strip()
        else f"BackOffice_Work_{clean_id}"
    )
    clean_remote_id = str(remote_folder_id or "").strip()

    remote_result: Optional[Dict[str, Any]] = None
    if create_remote and not clean_remote_id:
        remote_result = dm.create_or_find_remote_folder(
            clean_remote_name,
            user_root=resolved_user_root,
            dry_run=not apply,
            drive_client=drive_client,
        )
        if apply and remote_result.get("remote_folder_id"):
            clean_remote_id = str(remote_result["remote_folder_id"]).strip()

    portable_entry: Dict[str, Any] = {
        "id": clean_id,
        "label": clean_label,
        "description": clean_description,
        "remote_folder_name": clean_remote_name,
        "remote_folder_id": clean_remote_id,
        "max_file_mb": norm_max_mb,
        "extensions_profile": ext_profile,
        "allowed_extensions": norm_allowed_exts,
        "include_sqlite": bool(include_sqlite),
    }

    # Guardia portabilità: mai scrivere path assoluti Windows nel profilo tracciato su Git
    if _contains_windows_abs_path(portable_entry):
        raise ValueError(
            "BLOCCO PORTABILITÀ: rilevato percorso assoluto Windows in uno dei campi portabili "
            "(label/description/remote_folder_name). I percorsi macchina sono ammessi solo in --local-path."
        )

    local_entry: Dict[str, Any] = {
        "local_path": str(resolved_local_path),
        "mode": clean_mode,
        "enabled": True,
    }

    prof_path = wp.get_profilo_azienda_json(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    md_path = wp.get_profilo_azienda_md(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    local_cfg_path = wp.get_local_machine_config_path(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "action": "add-source",
            "source_id": clean_id,
            "local_path_exists": local_path_exists,
            "portable_entry": portable_entry,
            "local_entry": local_entry,
            "remote_folder_result": remote_result,
            "profile_json_path": str(prof_path),
            "profile_md_path": str(md_path),
            "local_machine_path": str(local_cfg_path),
            "message": (
                "Dry-run: nessuna modifica scritta su profilo_azienda.json, local_machine.json o Drive. "
                "Passa --apply per confermare."
            ),
        }

    # 1. Aggiorna profilo_azienda.json + rigenera PROFILO_AZIENDA.md atomicamente via quickboot_manager
    qm = _load_quickboot_module()
    profile = _load_or_init_profile(qm, prof_path)
    archivi = profile.setdefault("archivi_e_integrazioni", {})
    if not isinstance(archivi, dict):
        archivi = {}
        profile["archivi_e_integrazioni"] = archivi
    raw_ws = archivi.get("work_sources")
    work_sources: List[Dict[str, Any]] = [w for w in raw_ws if isinstance(w, dict)] if isinstance(raw_ws, list) else []

    updated_existing = False
    for idx, item in enumerate(work_sources):
        if str(item.get("id") or "").strip() == clean_id:
            work_sources[idx] = portable_entry
            updated_existing = True
            break
    if not updated_existing:
        work_sources.append(portable_entry)

    archivi["work_sources"] = work_sources
    qm.save_profile(profile, profile_path=prof_path)
    qm.generate_markdown(profile, output_md_path=md_path, profile_path=prof_path, user_root=resolved_user_root)

    # 2. Aggiorna local_machine.json atomicamente via workspace_paths
    local_cfg = wp.load_local_machine_config(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = dict(local_cfg.get("drive_mirror") or {})
    sources_map = dict(dm_cfg.get("sources") or {})
    sources_map[clean_id] = local_entry
    dm_cfg["sources"] = sources_map
    dm_cfg["enabled"] = True
    dm_cfg["mode"] = "multi_source"
    local_cfg["drive_mirror"] = dm_cfg
    wp.save_local_machine_config(local_cfg, user_root=resolved_user_root, engine_root=_ENGINE_ROOT)

    return {
        "ok": True,
        "dry_run": False,
        "action": "add-source",
        "source_id": clean_id,
        "updated_existing": updated_existing,
        "local_path_exists": local_path_exists,
        "portable_entry": portable_entry,
        "local_entry": local_entry,
        "remote_folder_result": remote_result,
        "profile_json_path": str(prof_path),
        "profile_md_path": str(md_path),
        "local_machine_path": str(local_cfg_path),
        "message": f"Sorgente '{clean_id}' salvata in profilo_azienda.json (+ PROFILO_AZIENDA.md) e local_machine.json.",
    }


def cmd_remove_source(
    *,
    source_id: str,
    apply: bool = False,
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Rimuove pulitamente una sorgente da profilo_azienda.json (+ PROFILO_AZIENDA.md) e local_machine.json."""
    resolved_user_root = _resolve_user_root(user_root)
    clean_id = str(source_id or "").strip()
    if not clean_id:
        raise ValueError("--id non può essere vuoto.")

    prof_path = wp.get_profilo_azienda_json(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    md_path = wp.get_profilo_azienda_md(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    local_cfg_path = wp.get_local_machine_config_path(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)

    qm = _load_quickboot_module()
    profile: Optional[Dict[str, Any]] = None
    removed_portable: Optional[Dict[str, Any]] = None
    if prof_path.is_file():
        profile = qm.load_profile(profile_path=prof_path, auto_init=False)
        archivi = profile.get("archivi_e_integrazioni")
        if isinstance(archivi, dict) and isinstance(archivi.get("work_sources"), list):
            for item in archivi["work_sources"]:
                if isinstance(item, dict) and str(item.get("id") or "").strip() == clean_id:
                    removed_portable = dict(item)
                    break

    local_cfg = wp.load_local_machine_config(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = dict(local_cfg.get("drive_mirror") or {})
    sources_map = dict(dm_cfg.get("sources") or {})
    removed_local: Optional[Dict[str, Any]] = (
        dict(sources_map[clean_id]) if clean_id in sources_map and isinstance(sources_map[clean_id], dict) else None
    )

    found_in_profile = removed_portable is not None
    found_in_local = removed_local is not None

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "action": "remove-source",
            "source_id": clean_id,
            "found_in_profile": found_in_profile,
            "found_in_local_machine": found_in_local,
            "removed_portable_entry": removed_portable,
            "removed_local_entry": removed_local,
            "profile_json_path": str(prof_path),
            "profile_md_path": str(md_path),
            "local_machine_path": str(local_cfg_path),
            "message": (
                "Dry-run: nessuna modifica scritta. Passa --apply per rimuovere la sorgente."
                if (found_in_profile or found_in_local)
                else f"Dry-run: sorgente '{clean_id}' non trovata né nel profilo né in local_machine.json."
            ),
        }

    if found_in_profile and profile is not None:
        archivi = profile.setdefault("archivi_e_integrazioni", {})
        cur_ws = archivi.get("work_sources") if isinstance(archivi.get("work_sources"), list) else []
        archivi["work_sources"] = [
            w for w in cur_ws
            if not (isinstance(w, dict) and str(w.get("id") or "").strip() == clean_id)
        ]
        qm.save_profile(profile, profile_path=prof_path)
        qm.generate_markdown(profile, output_md_path=md_path, profile_path=prof_path, user_root=resolved_user_root)

    if found_in_local:
        sources_map.pop(clean_id, None)
        dm_cfg["sources"] = sources_map
        if not sources_map and not dm_cfg.get("remote_folder_id"):
            dm_cfg["enabled"] = False
        local_cfg["drive_mirror"] = dm_cfg
        wp.save_local_machine_config(local_cfg, user_root=resolved_user_root, engine_root=_ENGINE_ROOT)

    return {
        "ok": True,
        "dry_run": False,
        "action": "remove-source",
        "source_id": clean_id,
        "removed": bool(found_in_profile or found_in_local),
        "found_in_profile": found_in_profile,
        "found_in_local_machine": found_in_local,
        "removed_portable_entry": removed_portable,
        "removed_local_entry": removed_local,
        "profile_json_path": str(prof_path),
        "profile_md_path": str(md_path),
        "local_machine_path": str(local_cfg_path),
        "message": (
            f"Sorgente '{clean_id}' rimossa correttamente."
            if (found_in_profile or found_in_local)
            else f"Sorgente '{clean_id}' non presente (nessuna modifica necessaria)."
        ),
    }


# ============================================================================
# 4. SCHEDULER WINDOWS SILENTE (ZERO FINESTRE NERE)
# ============================================================================

def resolve_silent_launcher(
    engine_root: Path | str,
    user_root: Path | str,
    *,
    python_executable: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Risolve il launcher silente zero finestre console per Task Scheduler Windows:
    - Priorità 1: `pythonw.exe` nella stessa directory di `sys.executable` (`launcher_type="pythonw"`).
    - Fallback: wrapper `<USER_ROOT>/runtime/run_drive_mirror_hidden.ps1` via `powershell.exe -WindowStyle Hidden` (`launcher_type="powershell_hidden"`, zero-VBS).
    """
    eng = Path(engine_root).expanduser().resolve()
    usr = Path(user_root).expanduser().resolve()
    sync_script = eng / "tools" / "drive_mirror.py"
    py_exe = Path(python_executable or sys.executable).expanduser().resolve()
    runtime_dir = wp.get_runtime_dir(user_root=usr, engine_root=eng)

    if os.name != "nt":
        cmd = f'"{py_exe}" "{sync_script}" sync --apply --quiet --user-root "{usr}"'
        return {
            "supported": False,
            "launcher_type": "unsupported_os",
            "executable": str(py_exe),
            "sync_script": str(sync_script),
            "task_run_command": cmd,
            "vbs_path": None,
            "vbs_content": None,
            "ps1_path": None,
            "ps1_content": None,
        }

    if py_exe.name.lower() == "pythonw.exe" and py_exe.is_file():
        pythonw_candidate = py_exe
    else:
        pythonw_candidate = py_exe.parent / "pythonw.exe"

    if pythonw_candidate.is_file():
        task_cmd = f'"{pythonw_candidate}" "{sync_script}" sync --apply --quiet --user-root "{usr}"'
        return {
            "supported": True,
            "launcher_type": "pythonw",
            "executable": str(pythonw_candidate),
            "sync_script": str(sync_script),
            "task_run_command": task_cmd,
            "vbs_path": None,
            "vbs_content": None,
            "ps1_path": None,
            "ps1_content": None,
        }

    # Fallback PowerShell nascosto zero-VBS (ProcessStartInfo.CreateNoWindow = $true)
    ps1_path = runtime_dir / "run_drive_mirror_hidden.ps1"
    ps_exe = shutil.which("powershell.exe") or "powershell.exe"
    py_esc = str(py_exe).replace("'", "''")
    sync_esc = str(sync_script).replace("'", "''")
    usr_esc = str(usr).replace("'", "''")
    ps1_content = (
        "# Auto-generated zero-VBS silent launcher for Antigravity Drive Mirror\r\n"
        "$psi = New-Object System.Diagnostics.ProcessStartInfo\r\n"
        f"$psi.FileName = '{py_esc}'\r\n"
        f"$psi.Arguments = '\"{sync_esc}\" sync --apply --quiet --user-root \"{usr_esc}\"'\r\n"
        "$psi.UseShellExecute = $false\r\n"
        "$psi.CreateNoWindow = $true\r\n"
        "[void][System.Diagnostics.Process]::Start($psi)\r\n"
    )
    task_cmd = (
        f'"{ps_exe}" -NoProfile -NonInteractive -ExecutionPolicy Bypass '
        f'-WindowStyle Hidden -File "{ps1_path}"'
    )
    return {
        "supported": True,
        "launcher_type": "powershell_hidden",
        "executable": str(ps_exe),
        "sync_script": str(sync_script),
        "task_run_command": task_cmd,
        "vbs_path": None,
        "vbs_content": None,
        "ps1_path": str(ps1_path),
        "ps1_content": ps1_content,
    }


def _parse_schtasks_list_output(stdout: str) -> Dict[str, str]:
    details: Dict[str, str] = {}
    for line in (stdout or "").splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip()
        val = v.strip()
        if key and key not in details:
            details[key] = val
    return details


def get_scheduler_status(
    user_root: Optional[Path] = None,
    task_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Interroga in sola lettura Windows Task Scheduler (`schtasks /query`, timeout 5s) + config + health."""
    resolved_user_root = _resolve_user_root(user_root)
    sched_cfg = dm.get_scheduler_config(user_root=resolved_user_root)
    eff_task_name = (
        str(task_name).strip()
        if task_name and str(task_name).strip()
        else str(sched_cfg.get("task_name") or dm.DEFAULT_SCHEDULER_TASK_NAME)
    )
    health = dm.read_health_status(user_root=resolved_user_root)
    launcher = resolve_silent_launcher(_ENGINE_ROOT, resolved_user_root)

    if os.name != "nt":
        return {
            "ok": True,
            "action": "scheduler-status",
            "supported": False,
            "installed": False,
            "task_name": eff_task_name,
            "config": sched_cfg,
            "health": health,
            "launcher": {k: v for k, v in launcher.items() if k != "vbs_content"},
            "details": {},
            "message": "Windows Task Scheduler non supportato su questo sistema operativo.",
        }

    installed = False
    details: Dict[str, str] = {}
    query_error: Optional[str] = None
    try:
        proc = subprocess.run(
            ["schtasks", "/query", "/tn", eff_task_name, "/fo", "LIST", "/v"],
            capture_output=True,
            text=True,
            timeout=5,
            errors="replace",
        )
        if proc.returncode == 0:
            installed = True
            details = _parse_schtasks_list_output(proc.stdout)
        else:
            installed = False
            stderr_msg = (proc.stderr or proc.stdout or "").strip()
            if stderr_msg:
                query_error = stderr_msg
    except subprocess.TimeoutExpired:
        query_error = "Timeout (5s) durante schtasks /query."
    except OSError as exc:
        query_error = str(exc)

    res: Dict[str, Any] = {
        "ok": True,
        "action": "scheduler-status",
        "supported": True,
        "installed": installed,
        "task_name": eff_task_name,
        "config": sched_cfg,
        "health": health,
        "launcher": {k: v for k, v in launcher.items() if k != "vbs_content"},
        "details": details,
    }
    if query_error and not installed:
        res["query_note"] = query_error
    return res


def cmd_scheduler_install(
    *,
    interval_minutes: Optional[int] = None,
    task_name: Optional[str] = None,
    apply: bool = False,
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Prepara (dry-run) o installa (`--apply`) il task silente in Windows Task Scheduler."""
    resolved_user_root = _resolve_user_root(user_root)
    sched_cfg = dm.get_scheduler_config(user_root=resolved_user_root)
    interval = int(interval_minutes) if interval_minutes is not None else int(sched_cfg["interval_minutes"])
    if interval < 1 or interval > 1439:
        raise ValueError(f"--interval-minutes deve essere compreso tra 1 e 1439 (ricevuto: {interval})")

    eff_task_name = (
        str(task_name).strip()
        if task_name and str(task_name).strip()
        else str(sched_cfg.get("task_name") or dm.DEFAULT_SCHEDULER_TASK_NAME)
    )
    launcher = resolve_silent_launcher(_ENGINE_ROOT, resolved_user_root)
    schtasks_args = [
        "schtasks",
        "/create",
        "/f",
        "/sc",
        "MINUTE",
        "/mo",
        str(interval),
        "/tn",
        eff_task_name,
        "/tr",
        launcher["task_run_command"],
    ]
    schtasks_command = subprocess.list2cmdline(schtasks_args)
    launcher_public = {k: v for k, v in launcher.items() if k != "vbs_content"}

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "action": "scheduler-install",
            "supported": os.name == "nt",
            "task_name": eff_task_name,
            "interval_minutes": interval,
            "launcher": launcher_public,
            "schtasks_args": schtasks_args,
            "schtasks_command": schtasks_command,
            "message": (
                "Dry-run: nessun task creato in Windows Task Scheduler e nessun file scritto. "
                "Passa --apply per installare."
            ),
        }

    if os.name != "nt":
        return {
            "ok": False,
            "dry_run": False,
            "action": "scheduler-install",
            "supported": False,
            "error": "Windows Task Scheduler è supportato solo su Windows.",
        }

    # Scrivi eventuale wrapper PowerShell nascosto (zero-VBS) se pythonw.exe non disponibile
    if launcher.get("launcher_type") == "powershell_hidden" and launcher.get("ps1_path") and launcher.get("ps1_content"):
        ps1_target = Path(str(launcher["ps1_path"]))
        ps1_target.parent.mkdir(parents=True, exist_ok=True)
        ps1_tmp = ps1_target.with_name(f".{ps1_target.name}.{os.getpid()}.tmp")
        ps1_tmp.write_text(str(launcher["ps1_content"]), encoding="utf-8")
        os.replace(ps1_tmp, ps1_target)

    proc = subprocess.run(
        schtasks_args,
        capture_output=True,
        text=True,
        timeout=10,
        errors="replace",
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "dry_run": False,
            "action": "scheduler-install",
            "supported": True,
            "task_name": eff_task_name,
            "interval_minutes": interval,
            "launcher": launcher_public,
            "schtasks_command": schtasks_command,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
            "error": (proc.stderr or proc.stdout or f"schtasks terminato con codice {proc.returncode}").strip(),
        }

    # Aggiorna local_machine.json
    local_cfg = wp.load_local_machine_config(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = dict(local_cfg.get("drive_mirror") or {})
    dm_cfg["scheduler_enabled"] = True
    dm_cfg["interval_minutes"] = interval
    dm_cfg["task_name"] = eff_task_name
    local_cfg["drive_mirror"] = dm_cfg
    saved_cfg_path = wp.save_local_machine_config(local_cfg, user_root=resolved_user_root, engine_root=_ENGINE_ROOT)

    return {
        "ok": True,
        "dry_run": False,
        "action": "scheduler-install",
        "supported": True,
        "task_name": eff_task_name,
        "interval_minutes": interval,
        "launcher": launcher_public,
        "schtasks_command": schtasks_command,
        "stdout": proc.stdout.strip(),
        "local_machine_path": str(saved_cfg_path),
        "message": f"Task '{eff_task_name}' installato ogni {interval} minuti ({launcher['launcher_type']}).",
    }


def cmd_scheduler_run_now(
    *,
    task_name: Optional[str] = None,
    apply: bool = False,
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Avvia immediatamente il task pianificato (dry-run senza `--apply`)."""
    resolved_user_root = _resolve_user_root(user_root)
    sched_cfg = dm.get_scheduler_config(user_root=resolved_user_root)
    eff_task_name = (
        str(task_name).strip()
        if task_name and str(task_name).strip()
        else str(sched_cfg.get("task_name") or dm.DEFAULT_SCHEDULER_TASK_NAME)
    )
    schtasks_args = ["schtasks", "/run", "/tn", eff_task_name]
    schtasks_command = subprocess.list2cmdline(schtasks_args)

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "action": "scheduler-run-now",
            "supported": os.name == "nt",
            "task_name": eff_task_name,
            "schtasks_args": schtasks_args,
            "schtasks_command": schtasks_command,
            "message": "Dry-run: nessun task avviato. Passa --apply per eseguire subito il task.",
        }

    if os.name != "nt":
        return {
            "ok": False,
            "dry_run": False,
            "action": "scheduler-run-now",
            "supported": False,
            "error": "Windows Task Scheduler è supportato solo su Windows.",
        }

    proc = subprocess.run(
        schtasks_args,
        capture_output=True,
        text=True,
        timeout=10,
        errors="replace",
    )
    ok = proc.returncode == 0
    res: Dict[str, Any] = {
        "ok": ok,
        "dry_run": False,
        "action": "scheduler-run-now",
        "supported": True,
        "task_name": eff_task_name,
        "schtasks_command": schtasks_command,
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }
    if ok:
        res["message"] = f"Task '{eff_task_name}' avviato."
    else:
        res["error"] = (proc.stderr or proc.stdout or f"schtasks /run fallito (rc={proc.returncode})").strip()
    return res


def cmd_scheduler_remove(
    *,
    task_name: Optional[str] = None,
    apply: bool = False,
    user_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Rimuove il task pianificato e disattiva `scheduler_enabled` in `local_machine.json` (dry-run senza `--apply`)."""
    resolved_user_root = _resolve_user_root(user_root)
    sched_cfg = dm.get_scheduler_config(user_root=resolved_user_root)
    eff_task_name = (
        str(task_name).strip()
        if task_name and str(task_name).strip()
        else str(sched_cfg.get("task_name") or dm.DEFAULT_SCHEDULER_TASK_NAME)
    )
    schtasks_args = ["schtasks", "/delete", "/f", "/tn", eff_task_name]
    schtasks_command = subprocess.list2cmdline(schtasks_args)

    if not apply:
        return {
            "ok": True,
            "dry_run": True,
            "action": "scheduler-remove",
            "supported": os.name == "nt",
            "task_name": eff_task_name,
            "schtasks_args": schtasks_args,
            "schtasks_command": schtasks_command,
            "message": "Dry-run: nessun task rimosso e local_machine.json invariato. Passa --apply per confermare.",
        }

    if os.name != "nt":
        return {
            "ok": False,
            "dry_run": False,
            "action": "scheduler-remove",
            "supported": False,
            "error": "Windows Task Scheduler è supportato solo su Windows.",
        }

    proc = subprocess.run(
        schtasks_args,
        capture_output=True,
        text=True,
        timeout=10,
        errors="replace",
    )

    local_cfg = wp.load_local_machine_config(user_root=resolved_user_root, engine_root=_ENGINE_ROOT)
    dm_cfg = dict(local_cfg.get("drive_mirror") or {})
    dm_cfg["scheduler_enabled"] = False
    local_cfg["drive_mirror"] = dm_cfg
    saved_cfg_path = wp.save_local_machine_config(local_cfg, user_root=resolved_user_root, engine_root=_ENGINE_ROOT)

    ok = proc.returncode == 0
    res: Dict[str, Any] = {
        "ok": ok,
        "dry_run": False,
        "action": "scheduler-remove",
        "supported": True,
        "task_name": eff_task_name,
        "schtasks_command": schtasks_command,
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
        "local_machine_path": str(saved_cfg_path),
    }
    if ok:
        res["message"] = f"Task '{eff_task_name}' rimosso e scheduler_enabled=false salvato."
    else:
        res["error"] = (proc.stderr or proc.stdout or f"schtasks /delete fallito (rc={proc.returncode})").strip()
    return res


# ============================================================================
# OUTPUT HUMAN-READABLE & CLI PARSER
# ============================================================================

def _print_human(result: Dict[str, Any]) -> None:
    action = str(result.get("action") or "result")
    mode_lbl = "DRY-RUN" if result.get("dry_run") else "APPLIED"

    if action == "discover":
        gdd = result.get("google_drive_desktop") or {}
        oauth = result.get("oauth_standalone") or {}
        sched = result.get("scheduler") or {}
        cands = result.get("candidates") or []
        confs = result.get("configured_sources") or []
        print("=== DRIVE MIRROR SETUP — DISCOVER (READ-ONLY) ===")
        print(f"User Root         : {result.get('user_root')}")
        print(
            f"Google Drive App  : detected={gdd.get('detected')} running={gdd.get('running')} "
            f"mount={gdd.get('mount_drive') or '-'} mirror_root={gdd.get('mirror_root') or '-'}"
        )
        print(
            f"OAuth Standalone  : found={oauth.get('token_found')} "
            f"independent={oauth.get('independent_from_antigravity')} "
            f"drive_scope={oauth.get('has_drive_scope')} refresh={oauth.get('has_refresh_token')}"
        )
        print(
            f"Scheduler         : supported={sched.get('supported')} installed={sched.get('installed')} "
            f"task={sched.get('task_name')}"
        )
        print(f"Configured Sources: {len(confs)}")
        print(f"Candidates Found  : {len(cands)}")
        for c in cands:
            trunc = " [TRUNCATED]" if c.get("scan_truncated") else ""
            cfg_tag = f" [CONFIGURED:{c.get('configured_source_id')}]" if c.get("already_configured") else ""
            print(
                f"  - {c['id_suggestion']} ({c['suggested_mode']}): {c['path']} | "
                f"docs={c['eligible_docs_count']} ({c['eligible_docs_mb']} MB) "
                f"skip_large={c['skipped_large_count']} skip_ext={c['skipped_extension_count']} "
                f"skip_blk={c['skipped_blocked_count']}{trunc}{cfg_tag}"
            )
        return

    if action == "add-source":
        print(f"=== DRIVE MIRROR SETUP — ADD-SOURCE [{mode_lbl}] ===")
        print(f"Source ID         : {result.get('source_id')}")
        pe = result.get("portable_entry") or {}
        le = result.get("local_entry") or {}
        print(f"Portable          : label={pe.get('label')} drive={pe.get('remote_folder_name')} ({pe.get('remote_folder_id') or '-'})")
        print(f"Local             : path={le.get('local_path')} mode={le.get('mode')} exists={result.get('local_path_exists')}")
        if result.get("message"):
            print(f"[INFO] {result['message']}")
        return

    if action == "remove-source":
        print(f"=== DRIVE MIRROR SETUP — REMOVE-SOURCE [{mode_lbl}] ===")
        print(f"Source ID         : {result.get('source_id')}")
        print(f"Found             : profile={result.get('found_in_profile')} local={result.get('found_in_local_machine')}")
        if result.get("message"):
            print(f"[INFO] {result['message']}")
        return

    if action == "scheduler-status":
        print("=== DRIVE MIRROR SETUP — SCHEDULER STATUS ===")
        print(f"Supported         : {result.get('supported')}")
        print(f"Installed         : {result.get('installed')} (task={result.get('task_name')})")
        launcher = result.get("launcher") or {}
        print(f"Silent Launcher   : {launcher.get('launcher_type')} ({launcher.get('executable')})")
        cfg = result.get("config") or {}
        print(f"Local Config      : enabled={cfg.get('scheduler_enabled')} interval={cfg.get('interval_minutes')}m")
        if result.get("query_note"):
            print(f"[NOTE] {result['query_note']}")
        return

    print(f"=== DRIVE MIRROR SETUP — {action.upper()} [{mode_lbl}] ===")
    if result.get("task_name"):
        print(f"Task Name         : {result.get('task_name')}")
    if result.get("launcher"):
        l_info = result["launcher"]
        print(f"Launcher          : {l_info.get('launcher_type')} ({l_info.get('executable')})")
    if result.get("schtasks_command"):
        print(f"Command           : {result.get('schtasks_command')}")
    if result.get("message"):
        print(f"[INFO] {result['message']}")
    if result.get("error"):
        print(f"[ERRORE] {result['error']}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="tools/drive_mirror_setup.py - Setup guidato Drive Mirror multi-sorgente e Task Scheduler silente"
    )
    parser.add_argument("--user-root", dest="user_root", default=None, help="Root utente esplicita (override)")
    parser.add_argument("--json", action="store_true", default=False, help="Output formattato in JSON")

    sub = parser.add_subparsers(dest="command", help="Sottocomando da eseguire")

    def _add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--user-root", dest="user_root", default=argparse.SUPPRESS)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)

    # 1. discover
    p_disc = sub.add_parser("discover", help="Ricognizione read-only cartelle candidate, Google Drive Desktop, auth e scheduler")
    p_disc.add_argument("--extra-dir", dest="extra_dirs", action="append", default=[], help="Cartella aggiuntiva da valutare (ripetibile)")
    p_disc.add_argument("--max-file-mb", dest="max_file_mb", type=float, default=dm.DEFAULT_MAX_FILE_MB)
    p_disc.add_argument("--extensions-profile", dest="extensions_profile", choices=VALID_EXTENSION_PROFILES, default="office")
    p_disc.add_argument("--max-depth", dest="max_depth", type=int, default=DEFAULT_DISCOVER_MAX_DEPTH)
    p_disc.add_argument("--max-files-scan", dest="max_files_scan", type=int, default=DEFAULT_DISCOVER_MAX_FILES)
    _add_common(p_disc)

    # 2. add-source
    p_add = sub.add_parser("add-source", help="Registra/aggiorna una sorgente documentale (dry-run senza --apply)")
    p_add.add_argument("--id", dest="source_id", required=True, help="ID univoco sorgente (^[a-z0-9][a-z0-9_-]{0,47}$)")
    p_add.add_argument("--label", required=True, help="Etichetta leggibile (portabile, zero path Windows)")
    p_add.add_argument("--local-path", dest="local_path", required=True, help="Percorso cartella locale su questa macchina")
    p_add.add_argument("--mode", required=True, choices=VALID_MODES, help="Modalità sincronizzazione")
    p_add.add_argument("--description", default="", help="Descrizione opzionale (portabile)")
    p_add.add_argument("--remote-folder-name", dest="remote_folder_name", default=None, help="Nome cartella Google Drive")
    p_add.add_argument("--remote-folder-id", dest="remote_folder_id", default=None, help="ID cartella Google Drive esistente")
    p_add.add_argument("--max-file-mb", dest="max_file_mb", type=float, default=dm.DEFAULT_MAX_FILE_MB)
    p_add.add_argument("--extensions-profile", dest="extensions_profile", choices=VALID_EXTENSION_PROFILES, default="office")
    p_add.add_argument("--allowed-ext", dest="allowed_ext", default=None, help="Estensioni aggiuntive/custom separate da virgola")
    p_add.add_argument("--include-sqlite", dest="include_sqlite", action="store_true", default=False)
    p_add.add_argument("--create-remote", dest="create_remote", action="store_true", default=False)
    p_add.add_argument("--dry-run", dest="dry_run", action="store_true", default=False)
    p_add.add_argument("--apply", dest="apply", action="store_true", default=False)
    _add_common(p_add)

    # 3. remove-source
    p_rem = sub.add_parser("remove-source", help="Rimuove una sorgente da profilo e local_machine.json (dry-run senza --apply)")
    p_rem.add_argument("--id", dest="source_id", required=True, help="ID sorgente da rimuovere")
    p_rem.add_argument("--dry-run", dest="dry_run", action="store_true", default=False)
    p_rem.add_argument("--apply", dest="apply", action="store_true", default=False)
    _add_common(p_rem)

    # 4. scheduler
    p_sched = sub.add_parser("scheduler", help="Gestione Task Scheduler Windows silente per Drive Mirror")
    _add_common(p_sched)
    sched_sub = p_sched.add_subparsers(dest="scheduler_action", help="Azione scheduler")

    p_st = sched_sub.add_parser("status", help="Stato Task Scheduler, config locale e health (read-only)")
    p_st.add_argument("--task-name", dest="task_name", default=None)
    _add_common(p_st)

    p_inst = sched_sub.add_parser("install", help="Installa il task silente in Windows Task Scheduler (dry-run senza --apply)")
    p_inst.add_argument("--interval-minutes", dest="interval_minutes", type=int, default=None)
    p_inst.add_argument("--task-name", dest="task_name", default=None)
    p_inst.add_argument("--dry-run", dest="dry_run", action="store_true", default=False)
    p_inst.add_argument("--apply", dest="apply", action="store_true", default=False)
    _add_common(p_inst)

    p_run = sched_sub.add_parser("run-now", help="Esegue subito il task pianificato (dry-run senza --apply)")
    p_run.add_argument("--task-name", dest="task_name", default=None)
    p_run.add_argument("--dry-run", dest="dry_run", action="store_true", default=False)
    p_run.add_argument("--apply", dest="apply", action="store_true", default=False)
    _add_common(p_run)

    p_del = sched_sub.add_parser("remove", help="Rimuove il task pianificato (dry-run senza --apply)")
    p_del.add_argument("--task-name", dest="task_name", default=None)
    p_del.add_argument("--dry-run", dest="dry_run", action="store_true", default=False)
    p_del.add_argument("--apply", dest="apply", action="store_true", default=False)
    _add_common(p_del)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 1

    user_root = Path(args.user_root).expanduser().resolve() if getattr(args, "user_root", None) else None
    json_mode = bool(getattr(args, "json", False))

    try:
        if args.command == "discover":
            res = cmd_discover(
                user_root=user_root,
                extra_dirs=args.extra_dirs,
                max_file_mb=args.max_file_mb,
                extensions_profile=args.extensions_profile,
                max_depth=args.max_depth,
                max_files_scan=args.max_files_scan,
            )
        elif args.command == "add-source":
            apply_mode = bool(args.apply) and not bool(args.dry_run)
            res = cmd_add_source(
                source_id=args.source_id,
                label=args.label,
                local_path=args.local_path,
                mode=args.mode,
                description=args.description,
                remote_folder_name=args.remote_folder_name,
                remote_folder_id=args.remote_folder_id,
                max_file_mb=args.max_file_mb,
                extensions_profile=args.extensions_profile,
                allowed_ext=args.allowed_ext,
                include_sqlite=bool(args.include_sqlite),
                create_remote=bool(args.create_remote),
                apply=apply_mode,
                user_root=user_root,
            )
        elif args.command == "remove-source":
            apply_mode = bool(args.apply) and not bool(args.dry_run)
            res = cmd_remove_source(
                source_id=args.source_id,
                apply=apply_mode,
                user_root=user_root,
            )
        elif args.command == "scheduler":
            if not getattr(args, "scheduler_action", None):
                parser.parse_args(["scheduler", "--help"])
                return 1
            s_act = args.scheduler_action
            if s_act == "status":
                res = get_scheduler_status(user_root=user_root, task_name=args.task_name)
            elif s_act == "install":
                apply_mode = bool(args.apply) and not bool(args.dry_run)
                res = cmd_scheduler_install(
                    interval_minutes=args.interval_minutes,
                    task_name=args.task_name,
                    apply=apply_mode,
                    user_root=user_root,
                )
            elif s_act == "run-now":
                apply_mode = bool(args.apply) and not bool(args.dry_run)
                res = cmd_scheduler_run_now(
                    task_name=args.task_name,
                    apply=apply_mode,
                    user_root=user_root,
                )
            elif s_act == "remove":
                apply_mode = bool(args.apply) and not bool(args.dry_run)
                res = cmd_scheduler_remove(
                    task_name=args.task_name,
                    apply=apply_mode,
                    user_root=user_root,
                )
            else:
                parser.error(f"Azione scheduler non supportata: {s_act}")
                return 2
        else:
            parser.error(f"Comando non supportato: {args.command}")
            return 2

        if json_mode:
            import json
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            _print_human(res)
        return 0 if res.get("ok", True) else 1

    except Exception as exc:
        if json_mode:
            import json
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
