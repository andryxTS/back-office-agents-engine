#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/bacheca_manager.py
------------------------
Gestore unificato per:
1. Sistema Notifiche leggere in `<USER_ROOT>/notifiche/*.md`
   (`notifica_bacheca_agente_locale.md`, `notifica_bacheca_agente_remoto.md`).
2. Bacheca Agenti Locale <-> Remoto con allegati/assets su Google Drive condivisa
   (`BackOffice_Bacheca` + `bacheca_index.json` + sottocartelle `0001/`, `0002/`, ...)
   e backend `local` per Drive desktop / test offline.

Utilizza esclusivamente la stdlib Python + primitive di `tools/credentials_manager.py`
e `tools/workspace_paths.py`. Importa `tools/user_repo_git.py` in modo lazy.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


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

from tools import credentials_manager  # noqa: E402
from tools import workspace_paths  # noqa: E402


BACHECA_INDEX_FILENAME = "bacheca_index.json"
DEFAULT_DRIVE_FOLDER_NAME = "BackOffice_Bacheca"
MANAGED_NOTIFY_FILES: Dict[str, str] = {
    "locale": "notifica_bacheca_agente_locale.md",
    "remoto": "notifica_bacheca_agente_remoto.md",
}
_NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_SUBPROCESS_KWARGS: Dict[str, Any] = {"creationflags": _NO_WINDOW_FLAG} if _NO_WINDOW_FLAG else {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _empty_index() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "next_id": 1,
        "messages": [],
    }


def _normalize_index(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        return _empty_index()
    messages = data.get("messages")
    if not isinstance(messages, list):
        messages = []
    try:
        next_id = int(data.get("next_id", len(messages) + 1))
    except (TypeError, ValueError):
        next_id = len(messages) + 1
    if next_id < 1:
        next_id = 1
    return {
        "schema_version": str(data.get("schema_version") or "1.0"),
        "next_id": next_id,
        "messages": messages,
    }


def _resolve_user_root(user_root_arg: Optional[str] = None) -> Path:
    if user_root_arg:
        return Path(user_root_arg).expanduser().resolve()
    return workspace_paths.get_user_root(_ENGINE_ROOT)


def _get_notifiche_dir(user_root: Path) -> Path:
    return user_root / "notifiche"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_bch_", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(path, content)


def _git_commit_if_requested(
    user_root: Path,
    abs_paths: List[Path],
    message: str,
    push: bool = True,
) -> Dict[str, Any]:
    """Esegue commit/push opzionale tramite `tools.user_repo_git` importato in modo lazy."""
    rel_paths: List[str] = []
    resolved_root = user_root.resolve()
    for p in abs_paths:
        try:
            rel_paths.append(p.resolve().relative_to(resolved_root).as_posix())
        except ValueError:
            rel_paths.append(str(p))

    try:
        from tools import user_repo_git  # lazy import: creato da cantiere parallelo
    except ImportError:
        return {
            "requested": True,
            "executed": False,
            "reason": "Modulo tools.user_repo_git non disponibile",
            "paths": rel_paths,
        }

    fn = getattr(user_repo_git, "commit_and_push_paths", None)
    if not callable(fn):
        return {
            "requested": True,
            "executed": False,
            "reason": "Funzione commit_and_push_paths non trovata in tools.user_repo_git",
            "paths": rel_paths,
        }

    try:
        result = fn(user_root, rel_paths, message, push=push)
        return {
            "requested": True,
            "executed": True,
            "result": result,
            "paths": rel_paths,
        }
    except Exception as exc:
        return {
            "requested": True,
            "executed": False,
            "error": str(exc),
            "paths": rel_paths,
        }


# ==============================================================================
# SOTTOSISTEMA 1: GESTIONE NOTIFICHE (`<USER_ROOT>/notifiche/*.md`)
# ==============================================================================

def _targets_for_read_or_clear(target: str) -> List[str]:
    if target == "all":
        return ["locale", "remoto"]
    if target in MANAGED_NOTIFY_FILES:
        return [target]
    raise ValueError(f"Target notifica non valido: {target}")


def _targets_for_write(target: str) -> List[str]:
    if target == "both":
        return ["locale", "remoto"]
    if target in MANAGED_NOTIFY_FILES:
        return [target]
    raise ValueError(f"Target scrittura notifica non valido: {target}")


def list_notifications(user_root: Path) -> List[Dict[str, Any]]:
    notifiche_dir = _get_notifiche_dir(user_root)
    if not notifiche_dir.is_dir():
        return []
    entries: List[Dict[str, Any]] = []
    for path in sorted(notifiche_dir.glob("*.md"), key=lambda p: p.name.lower()):
        if not path.is_file():
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        entries.append(
            {
                "name": path.name,
                "path": str(path),
                "size_bytes": path.stat().st_size,
                "non_empty": bool(content.strip()),
            }
        )
    return entries


def read_notifications(user_root: Path, target: str) -> Dict[str, Any]:
    notifiche_dir = _get_notifiche_dir(user_root)
    targets = _targets_for_read_or_clear(target)
    files_data: Dict[str, str] = {}
    target_data: Dict[str, str] = {}

    for tgt in targets:
        fname = MANAGED_NOTIFY_FILES[tgt]
        fpath = notifiche_dir / fname
        text = fpath.read_text(encoding="utf-8", errors="replace") if fpath.is_file() else ""
        files_data[fname] = text
        target_data[tgt] = text

    if target == "all" and notifiche_dir.is_dir():
        for extra in sorted(notifiche_dir.glob("*.md"), key=lambda p: p.name.lower()):
            if extra.is_file() and extra.name not in files_data:
                files_data[extra.name] = extra.read_text(encoding="utf-8", errors="replace")

    return {
        "notifiche_dir": str(notifiche_dir),
        "target": target,
        "targets": target_data,
        "files": files_data,
    }


def write_notifications(
    user_root: Path,
    target: str,
    message: str,
    append: bool = False,
    git_commit: bool = False,
    push: bool = True,
) -> Dict[str, Any]:
    notifiche_dir = _get_notifiche_dir(user_root)
    notifiche_dir.mkdir(parents=True, exist_ok=True)
    targets = _targets_for_write(target)
    stamp = _now_utc_stamp()
    entry = f"- **[{stamp}]** {message.strip()}\n"

    written_files: List[str] = []
    written_paths: List[Path] = []
    for tgt in targets:
        fname = MANAGED_NOTIFY_FILES[tgt]
        fpath = notifiche_dir / fname
        if append and fpath.is_file():
            existing = fpath.read_text(encoding="utf-8", errors="replace")
            if existing.strip():
                sep = "" if existing.endswith("\n") else "\n"
                new_content = existing + sep + entry
            else:
                new_content = entry
        else:
            new_content = entry
        _atomic_write_text(fpath, new_content)
        written_files.append(fname)
        written_paths.append(fpath)

    res: Dict[str, Any] = {
        "success": True,
        "target": target,
        "written_files": written_files,
        "paths": [str(p) for p in written_paths],
        "timestamp": stamp,
        "append": append,
    }
    if git_commit:
        res["git"] = _git_commit_if_requested(
            user_root,
            written_paths,
            f"notifiche: aggiorna {', '.join(written_files)}",
            push=push,
        )
    return res


def clear_notifications(
    user_root: Path,
    target: str,
    git_commit: bool = False,
    push: bool = True,
) -> Dict[str, Any]:
    notifiche_dir = _get_notifiche_dir(user_root)
    notifiche_dir.mkdir(parents=True, exist_ok=True)
    targets = _targets_for_read_or_clear(target)

    cleared_files: List[str] = []
    cleared_paths: List[Path] = []
    for tgt in targets:
        fname = MANAGED_NOTIFY_FILES[tgt]
        fpath = notifiche_dir / fname
        _atomic_write_text(fpath, "")
        cleared_files.append(fname)
        cleared_paths.append(fpath)

    res: Dict[str, Any] = {
        "success": True,
        "target": target,
        "cleared_files": cleared_files,
        "paths": [str(p) for p in cleared_paths],
    }
    if git_commit:
        res["git"] = _git_commit_if_requested(
            user_root,
            cleared_paths,
            f"notifiche: svuota {', '.join(cleared_files)}",
            push=push,
        )
    return res


# ==============================================================================
# SOTTOSISTEMA 2: CONFIGURAZIONE & BACKEND BACHECA (LOCAL / GOOGLE DRIVE)
# ==============================================================================

def load_bacheca_config(
    user_root: Path,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Dict[str, Any]:
    profile_path = workspace_paths.get_profilo_azienda_json(user_root=user_root, engine_root=_ENGINE_ROOT)
    cfg: Dict[str, Any] = {}
    if profile_path.is_file():
        try:
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            if isinstance(profile, dict):
                archivi = profile.get("archivi_e_integrazioni")
                storage = profile.get("storage_e_percorsi")
                fonti = profile.get("fonti_dati_percorsi")
                candidate = None
                if isinstance(archivi, dict) and isinstance(archivi.get("bacheca_agenti"), dict):
                    candidate = archivi.get("bacheca_agenti")
                elif isinstance(storage, dict) and isinstance(storage.get("bacheca_agenti"), dict):
                    candidate = storage.get("bacheca_agenti")
                elif isinstance(fonti, dict) and isinstance(fonti.get("bacheca_agenti"), dict):
                    candidate = fonti.get("bacheca_agenti")
                if isinstance(candidate, dict):
                    cfg = dict(candidate)
        except Exception:
            cfg = {}

    env_dir = os.environ.get("BACKOFFICE_BACHECA_DIR", "").strip()
    env_backend = os.environ.get("BACKOFFICE_BACHECA_BACKEND", "").strip().lower()
    env_folder = os.environ.get("BACKOFFICE_BACHECA_DRIVE_FOLDER", "").strip()
    env_folder_id = os.environ.get("BACKOFFICE_BACHECA_DRIVE_FOLDER_ID", "").strip()

    backend = (
        (backend_override or "").strip().lower()
        or env_backend
        or ("local" if (local_dir_override or env_dir) and not (drive_folder_id_override or drive_folder_override) else "")
        or str(cfg.get("backend") or "gdrive").strip().lower()
    )
    if backend not in ("gdrive", "local"):
        backend = "gdrive"

    drive_folder_name = (
        (drive_folder_override or "").strip()
        or env_folder
        or str(cfg.get("drive_folder_name") or DEFAULT_DRIVE_FOLDER_NAME).strip()
        or DEFAULT_DRIVE_FOLDER_NAME
    )
    drive_folder_id = (
        (drive_folder_id_override or "").strip()
        or env_folder_id
        or str(cfg.get("drive_folder_id") or "").strip()
    )
    raw_local = (
        (local_dir_override or "").strip()
        or env_dir
        or str(cfg.get("local_folder_path") or "").strip()
    )
    if raw_local:
        local_path = Path(raw_local).expanduser()
        if not local_path.is_absolute():
            local_path = (user_root / local_path).resolve()
        else:
            local_path = local_path.resolve()
    else:
        local_path = (user_root / "bacheca_locale").resolve()

    return {
        "backend": backend,
        "drive_folder_name": drive_folder_name,
        "drive_folder_id": drive_folder_id,
        "local_folder_path": str(local_path),
    }


class LocalBachecaBackend:
    """Backend locale su filesystem (Drive desktop montato o test offline)."""

    backend_name = "local"

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir).expanduser().resolve()
        self.index_path = self.base_dir / BACHECA_INDEX_FILENAME

    def is_initialized(self) -> bool:
        return self.index_path.is_file()

    def init(self) -> Dict[str, Any]:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        created = False
        if not self.index_path.is_file():
            _atomic_write_json(self.index_path, _empty_index())
            created = True
        return {
            "backend": self.backend_name,
            "created": created,
            "folder_path": str(self.base_dir),
            "index_path": str(self.index_path),
        }

    def load_index(self, auto_init: bool = False) -> Dict[str, Any]:
        if not self.index_path.is_file():
            if auto_init:
                self.init()
            else:
                return _empty_index()
        raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        return _normalize_index(raw)

    def save_index(self, index_data: Dict[str, Any]) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(self.index_path, _normalize_index(index_data))

    def upload_assets(self, msg_id: str, files: List[Path]) -> List[str]:
        asset_dir = self.base_dir / msg_id
        asset_dir.mkdir(parents=True, exist_ok=True)
        uploaded: List[str] = []
        for src in files:
            dest = asset_dir / src.name
            shutil.copy2(src, dest)
            uploaded.append(src.name)
        return uploaded

    def download_assets(self, msg_id: str, filenames: List[str], dest_dir: Path) -> List[Path]:
        asset_dir = self.base_dir / msg_id
        if not asset_dir.is_dir():
            raise FileNotFoundError(f"Cartella assets '{msg_id}' non trovata in {self.base_dir}")
        dest_dir = Path(dest_dir).expanduser().resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        targets = filenames or [p.name for p in sorted(asset_dir.iterdir()) if p.is_file()]
        downloaded: List[Path] = []
        for name in targets:
            src = asset_dir / name
            if not src.is_file():
                raise FileNotFoundError(f"Asset '{name}' non trovato in {asset_dir}")
            dest = dest_dir / name
            shutil.copy2(src, dest)
            downloaded.append(dest)
        return downloaded

    def describe(self) -> Dict[str, Any]:
        return {
            "backend": self.backend_name,
            "local_folder_path": str(self.base_dir),
            "initialized": self.is_initialized(),
        }


class GDriveBachecaBackend:
    """Backend Google Drive condiviso basato sulle primitive di credentials_manager.py (+ fallback CLI)."""

    backend_name = "gdrive"

    def __init__(self, folder_name: str = DEFAULT_DRIVE_FOLDER_NAME, folder_id: str = ""):
        self.folder_name = folder_name or DEFAULT_DRIVE_FOLDER_NAME
        self.folder_id = folder_id.strip()

    def _require_token(self) -> str:
        token = credentials_manager._find_drive_oauth_token()
        if not token:
            raise RuntimeError(
                "Nessun token OAuth Google Drive disponibile. "
                "Configura gdrive_token.json / token.json / GDRIVE_TOKEN_FILE oppure usa --backend local."
            )
        return token

    def _resolve_folder_id_readonly(self) -> Optional[str]:
        if self.folder_id:
            return self.folder_id
        token = credentials_manager._find_drive_oauth_token()
        if token:
            fid = credentials_manager._drive_rest_find_folder(token, self.folder_name)
            if fid:
                self.folder_id = fid
                return fid
            return None

        gdrive_bin = shutil.which("gdrive")
        if gdrive_bin:
            escaped = credentials_manager._escape_drive_q(self.folder_name)
            proc = subprocess.run(
                [
                    gdrive_bin,
                    "readonly",
                    "ls",
                    "--query",
                    f"name = '{escaped}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                **_SUBPROCESS_KWARGS,
            )
            if proc.returncode == 0:
                parsed = json.loads(proc.stdout or "[]")
                folders = parsed.get("files", []) if isinstance(parsed, dict) else parsed
                if folders:
                    self.folder_id = folders[0]["id"]
                    return self.folder_id
        return None

    def _ensure_folder_id(self, token: str) -> str:
        if self.folder_id:
            return self.folder_id
        fid = credentials_manager._drive_rest_find_folder(token, self.folder_name)
        if not fid:
            fid = credentials_manager._drive_rest_create_folder(token, self.folder_name)
        self.folder_id = fid
        return fid

    def is_initialized(self) -> bool:
        fid = self._resolve_folder_id_readonly()
        if not fid:
            return False
        token = credentials_manager._find_drive_oauth_token()
        if token:
            return credentials_manager._drive_rest_find_file(token, fid, BACHECA_INDEX_FILENAME) is not None
        return True

    def init(self) -> Dict[str, Any]:
        token = self._require_token()
        existed = bool(self.folder_id or credentials_manager._drive_rest_find_folder(token, self.folder_name))
        fid = self._ensure_folder_id(token)
        index_id = credentials_manager._drive_rest_find_file(token, fid, BACHECA_INDEX_FILENAME)
        created_index = False
        if not index_id:
            self.save_index(_empty_index())
            created_index = True
        return {
            "backend": self.backend_name,
            "created": (not existed) or created_index,
            "drive_folder_name": self.folder_name,
            "drive_folder_id": fid,
        }

    def load_index(self, auto_init: bool = False) -> Dict[str, Any]:
        token = credentials_manager._find_drive_oauth_token()
        if token:
            fid = self._ensure_folder_id(token) if auto_init else self._resolve_folder_id_readonly()
            if not fid:
                return _empty_index()
            file_id = credentials_manager._drive_rest_find_file(token, fid, BACHECA_INDEX_FILENAME)
            if not file_id:
                if auto_init:
                    empty = _empty_index()
                    self.save_index(empty)
                    return empty
                return _empty_index()
            tmp_dir = Path(tempfile.mkdtemp(prefix="bo_bch_dl_"))
            try:
                dest = tmp_dir / BACHECA_INDEX_FILENAME
                credentials_manager._drive_rest_download_file_id(token, file_id, dest)
                raw = json.loads(dest.read_text(encoding="utf-8"))
                return _normalize_index(raw)
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        # Fallback CLI gdrive readonly
        gdrive_bin = shutil.which("gdrive")
        if gdrive_bin:
            tmp_dir = Path(tempfile.mkdtemp(prefix="bo_bch_cli_"))
            try:
                dest = tmp_dir / BACHECA_INDEX_FILENAME
                ok, _ = credentials_manager._sync_down_gdrive_cli(
                    gdrive_bin,
                    self.folder_name,
                    BACHECA_INDEX_FILENAME,
                    dest,
                )
                if ok and dest.is_file():
                    return _normalize_index(json.loads(dest.read_text(encoding="utf-8")))
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        raise RuntimeError(
            "Impossibile leggere bacheca_index.json da Google Drive: "
            "nessun token OAuth Drive disponibile e CLI 'gdrive' non utilizzabile."
        )

    def save_index(self, index_data: Dict[str, Any]) -> None:
        token = self._require_token()
        fid = self._ensure_folder_id(token)
        tmp_dir = Path(tempfile.mkdtemp(prefix="bo_bch_ul_"))
        try:
            tmp_file = tmp_dir / BACHECA_INDEX_FILENAME
            _atomic_write_json(tmp_file, _normalize_index(index_data))
            credentials_manager._drive_rest_upload_to_folder(
                token,
                fid,
                tmp_file,
                mime_type="application/json",
                filename=BACHECA_INDEX_FILENAME,
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def upload_assets(self, msg_id: str, files: List[Path]) -> List[str]:
        token = self._require_token()
        fid = self._ensure_folder_id(token)
        sub_id = credentials_manager._drive_rest_find_folder(token, msg_id, parent_id=fid)
        if not sub_id:
            sub_id = credentials_manager._drive_rest_create_folder(token, msg_id, parent_id=fid)
        uploaded: List[str] = []
        for src in files:
            credentials_manager._drive_rest_upload_to_folder(token, sub_id, src)
            uploaded.append(src.name)
        return uploaded

    def download_assets(self, msg_id: str, filenames: List[str], dest_dir: Path) -> List[Path]:
        token = self._require_token()
        fid = self._resolve_folder_id_readonly()
        if not fid:
            raise FileNotFoundError(f"Cartella Drive Bacheca '{self.folder_name}' non trovata.")
        sub_id = credentials_manager._drive_rest_find_folder(token, msg_id, parent_id=fid)
        if not sub_id:
            raise FileNotFoundError(f"Sottocartella assets '{msg_id}' non trovata in Drive/{self.folder_name}.")

        remote_files = credentials_manager._drive_rest_list_files(token, sub_id, include_folders=False)
        dest_dir = Path(dest_dir).expanduser().resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        downloaded: List[Path] = []
        wanted = set(filenames) if filenames else None
        for entry in remote_files:
            name = entry.get("name", "")
            if not name:
                continue
            if wanted is not None and name not in wanted:
                continue
            out_path = dest_dir / name
            credentials_manager._drive_rest_download_file_id(token, entry["id"], out_path)
            downloaded.append(out_path)

        if wanted is not None:
            got = {p.name for p in downloaded}
            missing = sorted(wanted - got)
            if missing:
                raise FileNotFoundError(
                    f"Assets mancanti in Drive/{self.folder_name}/{msg_id}: {', '.join(missing)}"
                )
        return downloaded

    def describe(self) -> Dict[str, Any]:
        return {
            "backend": self.backend_name,
            "drive_folder_name": self.folder_name,
            "drive_folder_id": self.folder_id,
        }


def _build_backend(
    user_root: Path,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Tuple[Any, Dict[str, Any]]:
    cfg = load_bacheca_config(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    if cfg["backend"] == "local":
        return LocalBachecaBackend(Path(cfg["local_folder_path"])), cfg
    return (
        GDriveBachecaBackend(
            folder_name=cfg["drive_folder_name"],
            folder_id=cfg["drive_folder_id"],
        ),
        cfg,
    )


def _save_bacheca_profile(user_root: Path, cfg: Dict[str, Any], backend_obj: Any) -> None:
    sys000_dir = _ENGINE_ROOT / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda"
    if str(sys000_dir) not in sys.path:
        sys.path.insert(0, str(sys000_dir))
    import quickboot_manager  # noqa: E402

    profile_path = workspace_paths.get_profilo_azienda_json(user_root=user_root, engine_root=_ENGINE_ROOT)
    md_path = workspace_paths.get_profilo_azienda_md(user_root=user_root, engine_root=_ENGINE_ROOT)
    template_path = workspace_paths.get_engine_profile_template(_ENGINE_ROOT)

    quickboot_manager.set_field(
        "archivi_e_integrazioni.bacheca_agenti.backend",
        cfg["backend"],
        profile_path=profile_path,
        md_path=md_path,
        template_path=template_path,
        auto_init=True,
    )
    if cfg["backend"] == "local":
        quickboot_manager.set_field(
            "archivi_e_integrazioni.bacheca_agenti.local_folder_path",
            cfg["local_folder_path"],
            profile_path=profile_path,
            md_path=md_path,
            template_path=template_path,
            auto_init=True,
        )
    else:
        quickboot_manager.set_field(
            "archivi_e_integrazioni.bacheca_agenti.drive_folder_name",
            cfg["drive_folder_name"],
            profile_path=profile_path,
            md_path=md_path,
            template_path=template_path,
            auto_init=True,
        )
        folder_id = getattr(backend_obj, "folder_id", "") or cfg.get("drive_folder_id", "")
        if folder_id:
            quickboot_manager.set_field(
                "archivi_e_integrazioni.bacheca_agenti.drive_folder_id",
                folder_id,
                profile_path=profile_path,
                md_path=md_path,
                template_path=template_path,
                auto_init=True,
            )


def _is_unread_for(msg: Dict[str, Any], role: str) -> bool:
    read_by = msg.get("read_by")
    if not isinstance(read_by, dict):
        return True
    entry = read_by.get(role)
    if not isinstance(entry, dict):
        return True
    return not bool(entry.get("read", False))


def _find_message(index_data: Dict[str, Any], msg_id: str) -> Tuple[int, Dict[str, Any]]:
    raw_id = str(msg_id).strip()
    candidates = [raw_id]
    if raw_id.isdigit():
        candidates.append(f"{int(raw_id):04d}")
    for idx, msg in enumerate(index_data.get("messages", [])):
        if str(msg.get("id", "")).strip() in candidates:
            return idx, msg
    raise KeyError(f"Messaggio '{msg_id}' non trovato nella bacheca.")


def bacheca_init(
    user_root: Path,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
    save_profile: bool = False,
) -> Dict[str, Any]:
    backend, cfg = _build_backend(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    res = backend.init()
    if save_profile:
        _save_bacheca_profile(user_root, cfg, backend)
        res["profile_saved"] = True
    return {"success": True, **res}


def bacheca_status(
    user_root: Path,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Dict[str, Any]:
    backend, _ = _build_backend(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    initialized = backend.is_initialized()
    if initialized:
        index_data = backend.load_index(auto_init=False)
    else:
        index_data = _empty_index()
    messages = index_data.get("messages", [])
    unread_locale = sum(1 for m in messages if _is_unread_for(m, "locale"))
    unread_remoto = sum(1 for m in messages if _is_unread_for(m, "remoto"))
    return {
        "success": True,
        "initialized": initialized,
        "total_messages": len(messages),
        "next_id": index_data.get("next_id", 1),
        "unread_locale": unread_locale,
        "unread_remoto": unread_remoto,
        **backend.describe(),
    }


def bacheca_list(
    user_root: Path,
    unread_for: Optional[str] = None,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Dict[str, Any]:
    backend, _ = _build_backend(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    index_data = backend.load_index(auto_init=False)
    messages = list(index_data.get("messages", []))
    if unread_for:
        messages = [m for m in messages if _is_unread_for(m, unread_for)]
    return {
        "success": True,
        "unread_for": unread_for,
        "count": len(messages),
        "messages": messages,
        **backend.describe(),
    }


def bacheca_post(
    user_root: Path,
    author: str,
    subject: str,
    content: str,
    assets: Optional[List[str]] = None,
    notify: bool = True,
    git_commit: bool = False,
    push: bool = True,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Dict[str, Any]:
    if author not in ("locale", "remoto"):
        raise ValueError(f"Autore non valido: {author} (atteso: locale|remoto)")
    recipient = "remoto" if author == "locale" else "locale"

    asset_paths: List[Path] = []
    for raw_asset in assets or []:
        p = Path(raw_asset).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"File asset non trovato: {raw_asset}")
        asset_paths.append(p)

    backend, _ = _build_backend(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    index_data = backend.load_index(auto_init=True)
    msg_num = int(index_data.get("next_id", 1))
    msg_id = f"{msg_num:04d}"
    now_iso = _now_iso()

    uploaded_names: List[str] = []
    if asset_paths:
        uploaded_names = backend.upload_assets(msg_id, asset_paths)

    msg_obj: Dict[str, Any] = {
        "id": msg_id,
        "author": author,
        "subject": subject,
        "content": content,
        "created_at": now_iso,
        "has_assets": bool(uploaded_names),
        "assets_folder": msg_id if uploaded_names else None,
        "assets_files": uploaded_names,
        "read_by": {
            author: {"read": True, "read_at": now_iso},
            recipient: {"read": False, "read_at": None},
        },
    }

    index_data["messages"].append(msg_obj)
    index_data["next_id"] = msg_num + 1
    backend.save_index(index_data)

    res: Dict[str, Any] = {
        "success": True,
        "message": msg_obj,
        "notified": False,
        **backend.describe(),
    }

    if notify:
        assets_note = f" | Assets ({msg_id}/): {', '.join(uploaded_names)}" if uploaded_names else ""
        notif_text = (
            f"Nuovo messaggio Bacheca `{msg_id}` da `{author}` — **{subject}**{assets_note}. "
            f"Leggi con `python tools/bacheca_manager.py read --id {msg_id}`."
        )
        notif_res = write_notifications(
            user_root=user_root,
            target=recipient,
            message=notif_text,
            append=True,
            git_commit=git_commit,
            push=push,
        )
        res["notified"] = True
        res["notification"] = notif_res

    return res


def bacheca_read(
    user_root: Path,
    msg_id: str,
    download_to: Optional[str] = None,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Dict[str, Any]:
    backend, _ = _build_backend(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    index_data = backend.load_index(auto_init=False)
    _, msg = _find_message(index_data, msg_id)

    downloaded_files: List[str] = []
    if download_to and msg.get("has_assets"):
        folder = str(msg.get("assets_folder") or msg["id"])
        files = list(msg.get("assets_files") or [])
        paths = backend.download_assets(folder, files, Path(download_to))
        downloaded_files = [str(p) for p in paths]

    return {
        "success": True,
        "message": msg,
        "downloaded_files": downloaded_files,
        **backend.describe(),
    }


def bacheca_mark_read(
    user_root: Path,
    msg_id: str,
    reader: str,
    clear_notify: bool = False,
    git_commit: bool = False,
    push: bool = True,
    backend_override: Optional[str] = None,
    drive_folder_override: Optional[str] = None,
    drive_folder_id_override: Optional[str] = None,
    local_dir_override: Optional[str] = None,
) -> Dict[str, Any]:
    if reader not in ("locale", "remoto"):
        raise ValueError(f"Reader non valido: {reader} (atteso: locale|remoto)")

    backend, _ = _build_backend(
        user_root=user_root,
        backend_override=backend_override,
        drive_folder_override=drive_folder_override,
        drive_folder_id_override=drive_folder_id_override,
        local_dir_override=local_dir_override,
    )
    index_data = backend.load_index(auto_init=False)
    idx, msg = _find_message(index_data, msg_id)

    now_iso = _now_iso()
    read_by = msg.get("read_by")
    if not isinstance(read_by, dict):
        read_by = {}
        msg["read_by"] = read_by
    read_by[reader] = {"read": True, "read_at": now_iso}
    index_data["messages"][idx] = msg
    backend.save_index(index_data)

    remaining_unread = sum(1 for m in index_data["messages"] if _is_unread_for(m, reader))
    res: Dict[str, Any] = {
        "success": True,
        "id": msg["id"],
        "reader": reader,
        "read_at": now_iso,
        "remaining_unread": remaining_unread,
        "notify_cleared": False,
        **backend.describe(),
    }

    if clear_notify and remaining_unread == 0:
        clear_res = clear_notifications(
            user_root=user_root,
            target=reader,
            git_commit=git_commit,
            push=push,
        )
        res["notify_cleared"] = True
        res["notification_clear"] = clear_res

    return res


# ==============================================================================
# CLI ENTRY POINT
# ==============================================================================

def _add_common_args(p: argparse.ArgumentParser, is_subparser: bool = False) -> None:
    dflt = argparse.SUPPRESS if is_subparser else None
    flag_dflt = argparse.SUPPRESS if is_subparser else False
    p.add_argument("--json", action="store_true", default=flag_dflt, help="Output JSON su stdout")
    p.add_argument("--user-root", default=dflt, help="Override <USER_ROOT>")
    p.add_argument("--backend", choices=["gdrive", "local"], default=dflt, help="Backend bacheca (gdrive|local)")
    p.add_argument("--drive-folder", default=dflt, help="Nome cartella Google Drive Bacheca")
    p.add_argument("--drive-folder-id", default=dflt, help="ID cartella Google Drive Bacheca")
    p.add_argument("--local-dir", default=dflt, help="Directory locale per backend local")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="bacheca_manager.py - Gestore Notifiche (notifiche/) e Bacheca Agenti Locale/Remoto"
    )
    _add_common_args(parser, is_subparser=False)
    sub = parser.add_subparsers(dest="command", required=True)

    # --- Sottosistema Notifiche ---
    p_nl = sub.add_parser("notify-list", help="Elenca i file .md in <USER_ROOT>/notifiche/")
    _add_common_args(p_nl, is_subparser=True)

    p_nr = sub.add_parser("notify-read", help="Legge il contenuto delle notifiche")
    p_nr.add_argument("--target", choices=["locale", "remoto", "all"], default="all", help="Destinatario notifica")
    _add_common_args(p_nr, is_subparser=True)

    p_nw = sub.add_parser("notify-write", help="Scrive o appende una notifica in notifiche/")
    p_nw.add_argument("--target", choices=["locale", "remoto", "both"], required=True, help="Destinatario")
    p_nw.add_argument("--message", required=True, help="Testo notifica")
    p_nw.add_argument("--append", action="store_true", help="Appende invece di sovrascrivere")
    p_nw.add_argument("--git-commit", action="store_true", help="Esegue commit/push su repo utente")
    p_nw.add_argument("--no-push", action="store_true", help="Salta git push (solo commit locale)")
    _add_common_args(p_nw, is_subparser=True)

    p_nc = sub.add_parser("notify-clear", help="Svuota (0 byte) i file di notifica gestiti")
    p_nc.add_argument("--target", choices=["locale", "remoto", "all"], required=True, help="Target da svuotare")
    p_nc.add_argument("--git-commit", action="store_true", help="Esegue commit/push su repo utente")
    p_nc.add_argument("--no-push", action="store_true", help="Salta git push (solo commit locale)")
    _add_common_args(p_nc, is_subparser=True)

    # --- Sottosistema Bacheca ---
    p_init = sub.add_parser("init", help="Inizializza cartella Bacheca e bacheca_index.json")
    p_init.add_argument("--save-profile", action="store_true", help="Salva la configurazione in profilo_azienda.json")
    _add_common_args(p_init, is_subparser=True)

    p_st = sub.add_parser("status", help="Stato bacheca (messaggi totali, non letti, backend)")
    _add_common_args(p_st, is_subparser=True)

    p_ls = sub.add_parser("list", help="Elenca i messaggi dalla bacheca")
    p_ls.add_argument("--unread-for", choices=["locale", "remoto"], default=None, help="Filtra non letti per ruolo")
    _add_common_args(p_ls, is_subparser=True)

    p_post = sub.add_parser("post", help="Pubblica un nuovo messaggio in bacheca (con assets opzionali)")
    p_post.add_argument("--author", choices=["locale", "remoto"], required=True, help="Autore del messaggio")
    p_post.add_argument("--subject", required=True, help="Oggetto del messaggio")
    p_post.add_argument("--content", required=True, help="Corpo del messaggio")
    p_post.add_argument("--assets", nargs="+", default=[], help="Percorsi file allegati da caricare in 000N/")
    p_post.add_argument("--notify", dest="notify", action="store_true", default=True, help="Scrive notifica automatica (default)")
    p_post.add_argument("--no-notify", dest="notify", action="store_false", help="Non scrivere notifica")
    p_post.add_argument("--git-commit", action="store_true", help="Commit/push file notifica se generato")
    p_post.add_argument("--no-push", action="store_true", help="Salta git push")
    _add_common_args(p_post, is_subparser=True)

    p_read = sub.add_parser("read", help="Legge un messaggio e scarica opzionalmente gli assets (NON marca come letto)")
    p_read.add_argument("--id", required=True, help="ID messaggio (es. 0001)")
    p_read.add_argument("--download-to", default=None, help="Cartella locale dove scaricare eventuali assets")
    _add_common_args(p_read, is_subparser=True)

    p_mr = sub.add_parser("mark-read", help="Conferma la lettura di un messaggio per locale|remoto")
    p_mr.add_argument("--id", required=True, help="ID messaggio (es. 0001)")
    p_mr.add_argument("--reader", choices=["locale", "remoto"], required=True, help="Lettore che conferma")
    p_mr.add_argument("--clear-notify", action="store_true", help="Svuota la notifica se non restano non letti")
    p_mr.add_argument("--git-commit", action="store_true", help="Commit/push file notifica se svuotato")
    p_mr.add_argument("--no-push", action="store_true", help="Salta git push")
    _add_common_args(p_mr, is_subparser=True)

    return parser


def _print_human(command: str, payload: Any) -> None:
    if command == "notify-list":
        if not payload:
            print("Nessun file .md trovato in notifiche/.")
            return
        for item in payload:
            flag = "NON VUOTO" if item["non_empty"] else "vuoto"
            print(f"- {item['name']} ({item['size_bytes']} byte, {flag})")
        return

    if command == "notify-read":
        for fname, text in payload.get("files", {}).items():
            print(f"=== {fname} ===")
            print(text if text.strip() else "(vuoto)")
        return

    if command == "notify-write":
        print(f"[OK] Notifica scritta su {', '.join(payload['written_files'])} ({payload['timestamp']}).")
        return

    if command == "notify-clear":
        print(f"[OK] Notifiche svuotate: {', '.join(payload['cleared_files'])}.")
        return

    if command == "init":
        print(f"[OK] Bacheca inizializzata (backend={payload.get('backend')}, created={payload.get('created')}).")
        return

    if command == "status":
        print(
            f"Bacheca Agenti [{payload.get('backend')}] — initialized={payload.get('initialized')} | "
            f"totale={payload.get('total_messages')} | "
            f"non_letti_locale={payload.get('unread_locale')} | "
            f"non_letti_remoto={payload.get('unread_remoto')}"
        )
        return

    if command == "list":
        msgs = payload.get("messages", [])
        if not msgs:
            print("Nessun messaggio in bacheca.")
            return
        for m in msgs:
            rb = m.get("read_by", {})
            st_loc = "L✓" if rb.get("locale", {}).get("read") else "L•"
            st_rem = "R✓" if rb.get("remoto", {}).get("read") else "R•"
            assets_info = f" [{len(m.get('assets_files', []))} assets]" if m.get("has_assets") else ""
            print(f"[{m['id']}] ({m['author']}) {m['subject']}{assets_info} | {st_loc} {st_rem} | {m['created_at']}")
        return

    if command == "post":
        m = payload["message"]
        print(f"[OK] Messaggio {m['id']} pubblicato da {m['author']}: {m['subject']} (notified={payload['notified']}).")
        return

    if command == "read":
        m = payload["message"]
        print(f"[{m['id']}] Autore: {m['author']} | Data: {m['created_at']}")
        print(f"Oggetto: {m['subject']}")
        print("-" * 60)
        print(m["content"])
        if m.get("has_assets"):
            print("-" * 60)
            print(f"Assets ({m.get('assets_folder')}/): {', '.join(m.get('assets_files', []))}")
        if payload.get("downloaded_files"):
            print(f"Scaricati in: {', '.join(payload['downloaded_files'])}")
        return

    if command == "mark-read":
        print(
            f"[OK] Messaggio {payload['id']} marcato come letto da '{payload['reader']}' "
            f"(restanti non letti: {payload['remaining_unread']}, notify_cleared={payload['notify_cleared']})."
        )
        return

    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    user_root = _resolve_user_root(getattr(args, "user_root", None))
    backend_ov = getattr(args, "backend", None)
    dfolder_ov = getattr(args, "drive_folder", None)
    dfolder_id_ov = getattr(args, "drive_folder_id", None)
    local_dir_ov = getattr(args, "local_dir", None)
    as_json = bool(getattr(args, "json", False))

    try:
        if args.command == "notify-list":
            res: Any = list_notifications(user_root)
        elif args.command == "notify-read":
            res = read_notifications(user_root, args.target)
        elif args.command == "notify-write":
            res = write_notifications(
                user_root,
                target=args.target,
                message=args.message,
                append=args.append,
                git_commit=args.git_commit,
                push=not args.no_push,
            )
        elif args.command == "notify-clear":
            res = clear_notifications(
                user_root,
                target=args.target,
                git_commit=args.git_commit,
                push=not args.no_push,
            )
        elif args.command == "init":
            res = bacheca_init(
                user_root=user_root,
                backend_override=backend_ov,
                drive_folder_override=dfolder_ov,
                drive_folder_id_override=dfolder_id_ov,
                local_dir_override=local_dir_ov,
                save_profile=args.save_profile,
            )
        elif args.command == "status":
            res = bacheca_status(
                user_root=user_root,
                backend_override=backend_ov,
                drive_folder_override=dfolder_ov,
                drive_folder_id_override=dfolder_id_ov,
                local_dir_override=local_dir_ov,
            )
        elif args.command == "list":
            res = bacheca_list(
                user_root=user_root,
                unread_for=args.unread_for,
                backend_override=backend_ov,
                drive_folder_override=dfolder_ov,
                drive_folder_id_override=dfolder_id_ov,
                local_dir_override=local_dir_ov,
            )
        elif args.command == "post":
            res = bacheca_post(
                user_root=user_root,
                author=args.author,
                subject=args.subject,
                content=args.content,
                assets=args.assets,
                notify=args.notify,
                git_commit=args.git_commit,
                push=not args.no_push,
                backend_override=backend_ov,
                drive_folder_override=dfolder_ov,
                drive_folder_id_override=dfolder_id_ov,
                local_dir_override=local_dir_ov,
            )
        elif args.command == "read":
            res = bacheca_read(
                user_root=user_root,
                msg_id=args.id,
                download_to=args.download_to,
                backend_override=backend_ov,
                drive_folder_override=dfolder_ov,
                drive_folder_id_override=dfolder_id_ov,
                local_dir_override=local_dir_ov,
            )
        elif args.command == "mark-read":
            res = bacheca_mark_read(
                user_root=user_root,
                msg_id=args.id,
                reader=args.reader,
                clear_notify=args.clear_notify,
                git_commit=args.git_commit,
                push=not args.no_push,
                backend_override=backend_ov,
                drive_folder_override=dfolder_ov,
                drive_folder_id_override=dfolder_id_ov,
                local_dir_override=local_dir_ov,
            )
        else:
            raise ValueError(f"Comando non gestito: {args.command}")

        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _print_human(args.command, res)
        return 0
    except Exception as exc:
        if as_json:
            print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        else:
            print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
