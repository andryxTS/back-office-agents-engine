#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/storage_guard.py
----------------------
Guardia universale cross-platform (100% Python stdlib) contro il salvataggio
di file video o file grandi (>15 MB; i normali brani .mp3 <=15 MB restano consentiti)
in cartelle sincronizzate con servizi cloud (Google Drive, OneDrive, Dropbox, iCloud,
Nextcloud o drive_mirror).

Gestisce inoltre il rilevamento di cartelle locali NON sincronizzate e la
configurazione persistente della cartella video predefinita (`paths.cartella_video`
in `<USER_ROOT>/config/local_machine.json`, schema logico `video://`).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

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

from tools import workspace_paths as wp  # noqa: E402

VIDEO_EXTENSIONS = frozenset({
    ".mp4",
    ".mov",
    ".m4v",
    ".mkv",
    ".avi",
    ".webm",
    ".mts",
    ".m2ts",
    ".wmv",
    ".flv",
    ".3gp",
    ".mpg",
    ".mpeg",
    ".ts",
    ".mxf",
    ".prores",
})

DEFAULT_LARGE_FILE_THRESHOLD_MB = 15.0

_CLOUD_HEURISTIC_PARTS = frozenset({
    "google drive",
    "my drive",
    "il mio drive",
    "onedrive",
    "dropbox",
    "iclouddrive",
    "cloudstorage",
})


def _norm_key(path_str: str | Path) -> str:
    """Chiave canonica per confronti path/sottocartella (case-insensitive su Windows)."""
    raw = str(path_str or "").strip()
    if not raw:
        return ""
    try:
        resolved = str(Path(os.path.expandvars(raw)).expanduser().resolve(strict=False))
    except OSError:
        resolved = os.path.abspath(os.path.expandvars(os.path.expanduser(raw)))
    return os.path.normcase(os.path.normpath(resolved))


def _resolve_clean_str(path_str: str | Path) -> str:
    """Risolve un percorso senza richiedere che esista su disco."""
    raw = str(path_str or "").strip()
    try:
        return str(Path(os.path.expandvars(raw)).expanduser().resolve(strict=False))
    except OSError:
        return os.path.abspath(os.path.expandvars(os.path.expanduser(raw)))


def _is_under_root(candidate_key: str, root_key: str) -> bool:
    if not candidate_key or not root_key:
        return False
    if candidate_key == root_key:
        return True
    sep = os.sep
    prefix = root_key if root_key.endswith(sep) else root_key + sep
    return candidate_key.startswith(prefix)


def _add_root(
    roots: List[Dict[str, str]],
    seen: set[str],
    path_str: Optional[str],
    provider: str,
    source: str,
) -> None:
    if not path_str or not str(path_str).strip():
        return
    clean = _resolve_clean_str(path_str)
    key = _norm_key(clean)
    if not key or key in seen:
        return
    seen.add(key)
    roots.append({
        "path": clean,
        "provider": provider,
        "source": source,
    })


def _read_drivefs_roots_windows() -> List[Tuple[str, str]]:
    """
    Legge in sola lettura `%LOCALAPPDATA%\\Google\\DriveFS\\root_preference_sqlite.db`
    estraindo le cartelle sincronizzate attive di Google Drive for Desktop.
    """
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app:
        return []
    db_path = Path(local_app) / "Google" / "DriveFS" / "root_preference_sqlite.db"
    if not db_path.is_file():
        return []

    found: List[Tuple[str, str]] = []
    tmp_dir: Optional[str] = None

    def _query_sqlite(target_db: Path, *, uri_ro: bool) -> List[Tuple[str, str]]:
        rows_out: List[Tuple[str, str]] = []
        if uri_ro:
            uri = f"file:{quote(str(target_db).replace(os.sep, '/'), safe='/:')}?mode=ro"
            con = sqlite3.connect(uri, uri=True, timeout=1.5)
        else:
            con = sqlite3.connect(str(target_db), timeout=1.5)
        try:
            cur = con.cursor()
            tables = {
                r[0]
                for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "roots" not in tables:
                return rows_out
            media_map: Dict[str, str] = {}
            if "media" in tables:
                m_cols = {r[1] for r in cur.execute("PRAGMA table_info(media)").fetchall()}
                if {"media_id", "last_mount_point"}.issubset(m_cols):
                    for mid, mp in cur.execute("SELECT media_id, last_mount_point FROM media").fetchall():
                        if mid and mp:
                            media_map[str(mid)] = str(mp)

            r_cols = {r[1] for r in cur.execute("PRAGMA table_info(roots)").fetchall()}
            sel_cols = [c for c in ("last_seen_absolute_path", "media_id", "root_path", "state") if c in r_cols]
            if not sel_cols:
                return rows_out
            q = f"SELECT {', '.join(sel_cols)} FROM roots"
            for row in cur.execute(q).fetchall():
                rec = dict(zip(sel_cols, row))
                abs_p = str(rec.get("last_seen_absolute_path") or "").strip()
                if abs_p:
                    rows_out.append((abs_p, "google_drive_desktop_db"))
                    continue
                mid = str(rec.get("media_id") or "").strip()
                rel_p = str(rec.get("root_path") or "").strip()
                mp = media_map.get(mid, "").strip()
                if mp and rel_p:
                    joined = os.path.join(mp, rel_p)
                    rows_out.append((joined, "google_drive_desktop_db_mount"))
        finally:
            con.close()
        return rows_out

    try:
        found = _query_sqlite(db_path, uri_ro=True)
    except Exception:
        try:
            tmp_dir = tempfile.mkdtemp(prefix="bo_drivefs_")
            dst_db = Path(tmp_dir) / db_path.name
            shutil.copy2(db_path, dst_db)
            for suffix in ("-wal", "-shm"):
                side = Path(str(db_path) + suffix)
                if side.is_file():
                    try:
                        shutil.copy2(side, Path(str(dst_db) + suffix))
                    except OSError:
                        pass
            found = _query_sqlite(dst_db, uri_ro=False)
        except Exception:
            found = []
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    return found


def _read_dropbox_roots() -> List[str]:
    """Legge eventuali file info.json di Dropbox e restituisce i percorsi configurati."""
    candidates: List[Path] = []
    if sys.platform == "win32":
        for env_key in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(env_key, "").strip()
            if base:
                candidates.append(Path(base) / "Dropbox" / "info.json")
    candidates.append(Path.home() / ".dropbox" / "info.json")

    out: List[str] = []
    for info_file in candidates:
        if not info_file.is_file():
            continue
        try:
            data = json.loads(info_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for acct_key in ("personal", "business"):
            acct = data.get(acct_key)
            if isinstance(acct, dict):
                p = acct.get("path")
                if isinstance(p, str) and p.strip():
                    out.append(p.strip())
    return out


def _read_windows_shell_folder(value_name: str) -> Optional[str]:
    """Legge una Known Folder Windows da HKCU\\...\\User Shell Folders (espandendo env vars)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
        if isinstance(val, str) and val.strip():
            return os.path.expandvars(val.strip())
    except Exception:
        return None
    return None


def _read_xdg_videos_dir() -> Optional[str]:
    """Legge XDG_VIDEOS_DIR da ~/.config/user-dirs.dirs su Linux."""
    cfg = Path.home() / ".config" / "user-dirs.dirs"
    if not cfg.is_file():
        return None
    try:
        for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or not line.startswith("XDG_VIDEOS_DIR="):
                continue
            val = line.split("=", 1)[1].strip().strip('"').strip("'")
            val = val.replace("$HOME", str(Path.home()))
            if val:
                return os.path.expandvars(val)
    except Exception:
        return None
    return None


def detect_cloud_sync_roots(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
    *,
    include_system_probes: bool = True,
) -> List[Dict[str, str]]:
    """
    Rileva tutte le cartelle radice sincronizzate con cloud (deduplicate).
    - Legge sempre `<USER_ROOT>/config/local_machine.json` (`drive_mirror`).
    - Se `include_system_probes=True`, interroga anche Google Drive for Desktop,
      OneDrive, Dropbox, iCloud e Nextcloud presenti sul sistema operativo.
    """
    roots: List[Dict[str, str]] = []
    seen: set[str] = set()

    # 1. Config locale Back-Office (`local_machine.json` -> `drive_mirror`)
    try:
        local_cfg = wp.load_local_machine_config(user_root=user_root, engine_root=engine_root)
    except Exception:
        local_cfg = {}

    dm_sec = local_cfg.get("drive_mirror") if isinstance(local_cfg.get("drive_mirror"), dict) else {}
    paths_sec = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}

    sources = dm_sec.get("sources") if isinstance(dm_sec.get("sources"), dict) else {}
    for src_id, src_cfg in sources.items():
        if not isinstance(src_cfg, dict):
            continue
        if src_cfg.get("enabled") is False:
            continue
        lp = src_cfg.get("local_path")
        if isinstance(lp, str) and lp.strip():
            _add_root(roots, seen, lp, "google_drive_mirror", f"local_machine.drive_mirror.sources.{src_id}")

    if dm_sec.get("enabled") and str(dm_sec.get("mode") or "").strip().lower() in ("native_drive", "api_mirror"):
        work_p = paths_sec.get("cartella_documenti_lavoro")
        if isinstance(work_p, str) and work_p.strip():
            _add_root(roots, seen, work_p, "google_drive_mirror", "local_machine.paths.cartella_documenti_lavoro")

    if not include_system_probes:
        return roots

    home = Path.home()

    # 2. Google Drive for Desktop / mount comuni
    if sys.platform == "win32":
        for p, src in _read_drivefs_roots_windows():
            _add_root(roots, seen, p, "google_drive_desktop", src)
        for cand in (
            Path("G:\\Il mio Drive"),
            Path("G:\\My Drive"),
            home / "Google Drive",
            home / "My Drive",
            home / "Il mio Drive",
        ):
            try:
                if cand.is_dir():
                    _add_root(roots, seen, str(cand), "google_drive_desktop", "common_mount")
            except OSError:
                continue
    elif sys.platform == "darwin":
        cs_dir = home / "Library" / "CloudStorage"
        if cs_dir.is_dir():
            try:
                for entry in cs_dir.iterdir():
                    if entry.is_dir() and entry.name.lower().startswith("googledrive"):
                        _add_root(roots, seen, str(entry), "google_drive_desktop", "macos_cloudstorage")
            except OSError:
                pass
        for cand in (home / "Google Drive", home / "My Drive", home / "Il mio Drive"):
            if cand.is_dir():
                _add_root(roots, seen, str(cand), "google_drive_desktop", "common_mount")
    else:
        for cand in (home / "Google Drive", home / "My Drive", home / "Il mio Drive"):
            if cand.is_dir():
                _add_root(roots, seen, str(cand), "google_drive_desktop", "common_mount")

    # 3. Microsoft OneDrive
    for env_key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        val = os.environ.get(env_key, "").strip()
        if val:
            _add_root(roots, seen, val, "onedrive", f"env.{env_key}")
    od_home = home / "OneDrive"
    try:
        if od_home.is_dir():
            _add_root(roots, seen, str(od_home), "onedrive", "home_default")
    except OSError:
        pass
    if sys.platform == "darwin":
        cs_dir = home / "Library" / "CloudStorage"
        if cs_dir.is_dir():
            try:
                for entry in cs_dir.iterdir():
                    if entry.is_dir() and entry.name.lower().startswith("onedrive"):
                        _add_root(roots, seen, str(entry), "onedrive", "macos_cloudstorage")
            except OSError:
                pass

    # 4. Dropbox
    for p in _read_dropbox_roots():
        _add_root(roots, seen, p, "dropbox", "dropbox_info_json")

    # 5. iCloud / Nextcloud
    for cand, prov in (
        (home / "iCloudDrive", "icloud"),
        (home / "Library" / "Mobile Documents" / "com~apple~CloudDocs", "icloud"),
        (home / "Nextcloud", "nextcloud"),
    ):
        try:
            if cand.is_dir():
                _add_root(roots, seen, str(cand), prov, "home_default")
        except OSError:
            continue

    return roots


def is_cloud_synced_path(
    path: str | Path,
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
    *,
    include_system_probes: bool = True,
    extra_cloud_roots: Optional[Sequence[str | Path]] = None,
) -> Dict[str, Any]:
    """Verifica se `path` coincide o ricade dentro una cartella sincronizzata con cloud."""
    resolved = _resolve_clean_str(path)
    cand_key = _norm_key(resolved)

    roots = detect_cloud_sync_roots(
        user_root=user_root,
        engine_root=engine_root,
        include_system_probes=include_system_probes,
    )
    if extra_cloud_roots:
        seen = {_norm_key(r["path"]) for r in roots}
        for er in extra_cloud_roots:
            _add_root(roots, seen, str(er), "custom_cloud", "extra_cloud_roots")

    # Ordina dalla root più specifica alla più generica
    roots_sorted = sorted(roots, key=lambda r: len(_norm_key(r["path"])), reverse=True)
    for r in roots_sorted:
        rk = _norm_key(r["path"])
        if _is_under_root(cand_key, rk):
            return {
                "is_cloud_synced": True,
                "provider": r["provider"],
                "matched_root": r["path"],
                "reason": f"Il percorso ricade nella cartella sincronizzata '{r['path']}' ({r['provider']}).",
                "resolved_path": resolved,
            }

    # Fallback euristico su nomi di segmenti tipici cloud
    try:
        parts = [p.lower().strip() for p in Path(resolved).parts]
    except Exception:
        parts = []
    for part in parts:
        if part in _CLOUD_HEURISTIC_PARTS:
            return {
                "is_cloud_synced": True,
                "provider": "cloud_heuristic",
                "matched_root": part,
                "reason": f"Il percorso contiene il segmento cloud '{part}'.",
                "resolved_path": resolved,
            }

    return {
        "is_cloud_synced": False,
        "provider": "",
        "matched_root": "",
        "reason": "",
        "resolved_path": resolved,
    }


def _get_free_gb(path: Path) -> Optional[float]:
    probe = path
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            return None
        probe = parent
    try:
        usage = shutil.disk_usage(probe)
        return round(usage.free / (1024.0 ** 3), 1)
    except OSError:
        return None


def discover_local_video_dir_candidates(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
    *,
    include_system_probes: bool = True,
    extra_cloud_roots: Optional[Sequence[str | Path]] = None,
) -> List[Dict[str, Any]]:
    """
    Individua cartelle locali NON sincronizzate con cloud idonee ad ospitare
    file video intermedi e definitivi, ordinate per priorità.
    """
    raw_candidates: List[Tuple[str, str, str]] = []  # (path, label, reason)
    home = Path.home()

    if sys.platform == "win32":
        my_video = _read_windows_shell_folder("My Video")
        if my_video:
            raw_candidates.append((my_video, "Cartella Video di Windows", "Cartella standard Video del sistema."))
        for sub in ("Videos", "Video"):
            cand = home / sub
            if cand.is_dir():
                raw_candidates.append((str(cand), f"Cartella utente {sub}", "Cartella video nella home utente."))

        # Eventuale disco dati secondario ricavato da Personal / work_dir
        data_drives: List[str] = []
        for hint in (_read_windows_shell_folder("Personal"), str(wp.get_work_dir(user_root, engine_root) or "")):
            if hint:
                drv = Path(hint).drive
                if drv and drv.upper() != (home.drive or "C:").upper() and drv not in data_drives:
                    data_drives.append(drv)
        for drv in data_drives:
            for folder_name, lbl in (("Video", f"Cartella Video su {drv}"), ("Video_BackOffice", f"Cartella Video_BackOffice su {drv}")):
                p = Path(f"{drv}\\") / folder_name
                if p.is_dir():
                    raw_candidates.append((str(p), lbl, "Cartella locale dedicata sul disco dati."))

        # Fallback proposta creazione (non ancora esistente)
        if data_drives:
            raw_candidates.append((f"{data_drives[0]}\\Video_BackOffice", f"Nuova cartella {data_drives[0]}\\Video_BackOffice", "Percorso locale consigliato da creare fuori dal cloud."))
        else:
            raw_candidates.append((str(home / "Video_BackOffice"), "Nuova cartella Video_BackOffice", "Percorso locale consigliato da creare nella cartella utente."))
    elif sys.platform == "darwin":
        movies = home / "Movies"
        raw_candidates.append((str(movies), "Cartella Filmati (Movies)", "Cartella video standard di macOS."))
        raw_candidates.append((str(movies / "BackOffice_Video"), "BackOffice_Video in Movies", "Sottocartella dedicata dentro Movies."))
    else:
        xdg = _read_xdg_videos_dir()
        if xdg:
            raw_candidates.append((xdg, "Cartella Video (XDG)", "Cartella standard Video del sistema."))
        for sub in ("Videos", "Video"):
            cand = home / sub
            if cand.is_dir():
                raw_candidates.append((str(cand), f"Cartella utente {sub}", "Cartella video nella home utente."))
        raw_candidates.append((str(home / "Video_BackOffice"), "Nuova cartella Video_BackOffice", "Percorso locale consigliato da creare fuori dal cloud."))

    seen: set[str] = set()
    results: List[Dict[str, Any]] = []
    for raw_p, label, reason in raw_candidates:
        clean = _resolve_clean_str(raw_p)
        key = _norm_key(clean)
        if not key or key in seen:
            continue
        seen.add(key)

        check = is_cloud_synced_path(
            clean,
            user_root=user_root,
            engine_root=engine_root,
            include_system_probes=include_system_probes,
            extra_cloud_roots=extra_cloud_roots,
        )
        if check["is_cloud_synced"]:
            continue

        p_obj = Path(clean)
        exists = p_obj.is_dir()
        results.append({
            "path": clean,
            "label": label,
            "exists": exists,
            "free_gb": _get_free_gb(p_obj),
            "recommended": False,
            "reason": reason,
        })

    # Preferisci la prima cartella esistente non-cloud; altrimenti la prima non-cloud
    rec_idx = next((i for i, item in enumerate(results) if item["exists"]), 0 if results else -1)
    if rec_idx >= 0:
        results[rec_idx]["recommended"] = True
    return results


def get_video_dir_status(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
    *,
    include_system_probes: bool = True,
) -> Dict[str, Any]:
    """Restituisce lo stato completo della cartella video predefinita (`video://`)."""
    video_dir = wp.get_video_dir(user_root=user_root, engine_root=engine_root)
    cloud_roots = detect_cloud_sync_roots(
        user_root=user_root,
        engine_root=engine_root,
        include_system_probes=include_system_probes,
    )
    suggestions = discover_local_video_dir_candidates(
        user_root=user_root,
        engine_root=engine_root,
        include_system_probes=include_system_probes,
    )

    if video_dir is None:
        return {
            "configured": False,
            "video_dir": None,
            "exists": False,
            "video_dir_is_cloud_synced": False,
            "cloud_check": None,
            "suggestions": suggestions,
            "cloud_roots": cloud_roots,
        }

    resolved = _resolve_clean_str(video_dir)
    cloud_check = is_cloud_synced_path(
        resolved,
        user_root=user_root,
        engine_root=engine_root,
        include_system_probes=include_system_probes,
    )
    return {
        "configured": True,
        "video_dir": resolved,
        "exists": Path(resolved).is_dir(),
        "video_dir_is_cloud_synced": bool(cloud_check["is_cloud_synced"]),
        "cloud_check": cloud_check,
        "suggestions": suggestions,
        "cloud_roots": cloud_roots,
    }


def _try_regenerate_profilo_md(user_root: Path) -> bool:
    """Rigenera PROFILO_AZIENDA.md in modo fail-safe se esiste profilo_azienda.json."""
    prof_path = wp.get_profilo_azienda_json(user_root=user_root, engine_root=_ENGINE_ROOT)
    md_path = wp.get_profilo_azienda_md(user_root=user_root, engine_root=_ENGINE_ROOT)
    if not prof_path.is_file():
        return False
    qm_path = (
        wp.get_system_procedures_dir(engine_root=_ENGINE_ROOT)
        / "SYS-000-quickboot-azienda"
        / "quickboot_manager.py"
    )
    if not qm_path.is_file():
        return False
    try:
        profile = json.loads(prof_path.read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            return False
        spec = importlib.util.spec_from_file_location("bo_qm_regen_md", str(qm_path))
        if spec is None or spec.loader is None:
            return False
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.generate_markdown(profile, md_path, profile_path=prof_path, user_root=user_root)
        return True
    except Exception:
        return False


def set_video_dir(
    path: str | Path,
    *,
    create: bool = False,
    allow_cloud: bool = False,
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
    include_system_probes: bool = True,
) -> Dict[str, Any]:
    """
    Salva la cartella video predefinita (`paths.cartella_video`) in `config/local_machine.json`.
    Blocca qualsiasi percorso sincronizzato su cloud salvo `allow_cloud=True`.
    """
    raw = str(path or "").strip()
    if not raw:
        raise ValueError("Percorso cartella video vuoto.")

    resolved = _resolve_clean_str(raw)
    cloud_check = is_cloud_synced_path(
        resolved,
        user_root=user_root,
        engine_root=engine_root,
        include_system_probes=include_system_probes,
    )
    if cloud_check["is_cloud_synced"] and not allow_cloud:
        raise ValueError(
            f"Impossibile impostare una cartella sincronizzata su cloud come cartella Video predefinita: "
            f"'{resolved}' ({cloud_check['provider']}: '{cloud_check['matched_root']}'). "
            f"Scegli una cartella locale fuori da Drive/OneDrive/Dropbox/iCloud."
        )

    p_obj = Path(resolved)
    if create:
        p_obj.mkdir(parents=True, exist_ok=True)

    eff_user = Path(user_root).expanduser().resolve() if user_root is not None else wp.get_user_root(engine_root=engine_root)
    cfg = wp.load_local_machine_config(user_root=eff_user, engine_root=engine_root)
    paths_sec = cfg.setdefault("paths", {})
    paths_sec["cartella_video"] = resolved
    if not str(cfg.get("machine_name") or "").strip():
        cfg["machine_name"] = socket.gethostname()
    if not str(cfg.get("os") or "").strip():
        cfg["os"] = platform.system().lower()

    saved_path = wp.save_local_machine_config(cfg, user_root=eff_user, engine_root=engine_root)
    md_updated = _try_regenerate_profilo_md(eff_user)

    return {
        "ok": True,
        "video_dir": resolved,
        "exists": p_obj.is_dir(),
        "created": bool(create),
        "cloud_synced": bool(cloud_check["is_cloud_synced"]),
        "local_machine_path": str(saved_path),
        "profilo_md_updated": md_updated,
    }


def check_large_file_destination(
    dest_path: str | Path,
    *,
    size_mb: Optional[float] = None,
    kind: str = "auto",
    threshold_mb: float = DEFAULT_LARGE_FILE_THRESHOLD_MB,
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
    include_system_probes: bool = True,
) -> Dict[str, Any]:
    """
    Valuta se salvare `dest_path` è consentito rispetto alla regola
    "NO video o file > 15 MB in cartelle sincronizzate con cloud (ok normali MP3 <= 15 MB)".
    """
    resolved = _resolve_clean_str(dest_path)
    ext = Path(resolved).suffix.lower()
    norm_kind = str(kind or "auto").strip().lower()

    effective_size_mb: Optional[float] = float(size_mb) if size_mb is not None else None
    if effective_size_mb is None and os.path.isfile(resolved):
        try:
            effective_size_mb = os.path.getsize(resolved) / (1024.0 * 1024.0)
        except OSError:
            effective_size_mb = None

    is_video = (norm_kind == "video") or (norm_kind == "auto" and ext in VIDEO_EXTENSIONS)
    is_large = (norm_kind == "large") or (
        effective_size_mb is not None and effective_size_mb > float(threshold_mb)
    )

    if not is_video and not is_large:
        return {
            "allowed": True,
            "is_video": False,
            "is_large": False,
            "size_mb": round(effective_size_mb, 2) if effective_size_mb is not None else None,
            "threshold_mb": float(threshold_mb),
            "resolved_path": resolved,
            "reason": "File consentito (non video e sotto soglia dimensione).",
        }

    cloud_check = is_cloud_synced_path(
        resolved,
        user_root=user_root,
        engine_root=engine_root,
        include_system_probes=include_system_probes,
    )
    if not cloud_check["is_cloud_synced"]:
        return {
            "allowed": True,
            "is_video": is_video,
            "is_large": is_large,
            "size_mb": round(effective_size_mb, 2) if effective_size_mb is not None else None,
            "threshold_mb": float(threshold_mb),
            "resolved_path": resolved,
            "reason": "Destinazione locale non sincronizzata con cloud.",
        }

    configured_video_dir_obj = wp.get_video_dir(user_root=user_root, engine_root=engine_root)
    configured_video_dir = _resolve_clean_str(configured_video_dir_obj) if configured_video_dir_obj else None
    suggestions: List[Dict[str, Any]] = []
    if is_video and not configured_video_dir:
        suggestions = discover_local_video_dir_candidates(
            user_root=user_root,
            engine_root=engine_root,
            include_system_probes=include_system_probes,
        )

    what = "file video" if is_video else f"file grande ({effective_size_mb:.1f} MB > {threshold_mb:.0f} MB)" if effective_size_mb is not None else f"file grande (> {threshold_mb:.0f} MB)"
    return {
        "allowed": False,
        "error_code": "CLOUD_SYNCED_DESTINATION",
        "is_video": is_video,
        "is_large": is_large,
        "size_mb": round(effective_size_mb, 2) if effective_size_mb is not None else None,
        "threshold_mb": float(threshold_mb),
        "resolved_path": resolved,
        "provider": cloud_check["provider"],
        "matched_root": cloud_check["matched_root"],
        "configured_video_dir": configured_video_dir,
        "suggestions": suggestions,
        "reason": (
            f"Vietato salvare {what} dentro una cartella sincronizzata con cloud "
            f"('{cloud_check['matched_root']}', provider: {cloud_check['provider']})."
        ),
    }


def _print_output(data: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Guardia storage locale/cloud e gestione cartella Video predefinita."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # video-dir
    p_vd = sub.add_parser("video-dir", help="Stato o configurazione della cartella Video predefinita.")
    vd_sub = p_vd.add_subparsers(dest="action", required=True)

    p_vd_st = vd_sub.add_parser("status", help="Mostra stato e suggerimenti locali non-cloud.")
    p_vd_st.add_argument("--user-root", default=None)
    p_vd_st.add_argument("--no-system-probes", action="store_true")
    p_vd_st.add_argument("--json", action="store_true")

    p_vd_set = vd_sub.add_parser("set", help="Imposta la cartella Video locale predefinita.")
    p_vd_set.add_argument("--path", required=True)
    p_vd_set.add_argument("--create", action="store_true")
    p_vd_set.add_argument("--allow-cloud", action="store_true")
    p_vd_set.add_argument("--user-root", default=None)
    p_vd_set.add_argument("--no-system-probes", action="store_true")
    p_vd_set.add_argument("--json", action="store_true")

    # check-dest
    p_chk = sub.add_parser("check-dest", help="Verifica se salvare un file nella destinazione e consentito.")
    p_chk.add_argument("--path", required=True)
    p_chk.add_argument("--size-mb", type=float, default=None)
    p_chk.add_argument("--kind", choices=("auto", "video", "large", "audio"), default="auto")
    p_chk.add_argument("--threshold-mb", type=float, default=DEFAULT_LARGE_FILE_THRESHOLD_MB)
    p_chk.add_argument("--user-root", default=None)
    p_chk.add_argument("--no-system-probes", action="store_true")
    p_chk.add_argument("--json", action="store_true")

    # cloud-roots
    p_cr = sub.add_parser("cloud-roots", help="Elenca le cartelle sincronizzate con cloud rilevate.")
    p_cr.add_argument("--user-root", default=None)
    p_cr.add_argument("--no-system-probes", action="store_true")
    p_cr.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    include_probes = not bool(getattr(args, "no_system_probes", False))

    if args.cmd == "video-dir":
        if args.action == "status":
            res = get_video_dir_status(
                user_root=args.user_root,
                include_system_probes=include_probes,
            )
            _print_output(res, bool(args.json))
            return 0
        if args.action == "set":
            try:
                res = set_video_dir(
                    args.path,
                    create=bool(args.create),
                    allow_cloud=bool(args.allow_cloud),
                    user_root=args.user_root,
                    include_system_probes=include_probes,
                )
            except ValueError as exc:
                _print_output({"ok": False, "error": str(exc)}, bool(args.json))
                return 2
            _print_output(res, bool(args.json))
            return 0

    if args.cmd == "check-dest":
        res = check_large_file_destination(
            args.path,
            size_mb=args.size_mb,
            kind=args.kind,
            threshold_mb=args.threshold_mb,
            user_root=args.user_root,
            include_system_probes=include_probes,
        )
        _print_output(res, bool(args.json))
        return 0 if res.get("allowed") else 2

    if args.cmd == "cloud-roots":
        roots = detect_cloud_sync_roots(
            user_root=args.user_root,
            include_system_probes=include_probes,
        )
        _print_output({"cloud_roots": roots, "count": len(roots)}, bool(args.json))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
