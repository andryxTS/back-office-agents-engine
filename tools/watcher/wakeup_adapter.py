#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/wakeup_adapter.py
-------------------------------
Thin Wakeup Adapter sostituibile (design anti-lock-in in vista di Google Bot).

Ordine backend in modalità 'auto':
1. agentapi (`agentapi new-conversation --model=... --title=... <prompt>`)
2. ConversationService locale HTTP+JSON (`CreateConversation` su ANTIGRAVITY_LS_ADDRESS)
3. agy CLI (`agy [--project ...] -i <prompt>`) con rilevamento auth error
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


AUTH_ERROR_PATTERNS = (
    re.compile(r"not\s+logged\s+in", re.IGNORECASE),
    re.compile(r"login\s+required", re.IGNORECASE),
    re.compile(r"authentication\s+failed", re.IGNORECASE),
    re.compile(r"\bunauthenticated\b", re.IGNORECASE),
    re.compile(r"token\s+expired", re.IGNORECASE),
    re.compile(r"agy\s+login", re.IGNORECASE),
    re.compile(r"401\s+unauthorized", re.IGNORECASE),
)

_MODEL_ALIAS_MAP = {
    "flash": "gemini-helium-low",
    "flash_lite": "gemini-helium-low",
    "pro": "gemini-4-neon-medium",
    "orchestrator": "gemini-pro-orchestrator-neon",
    "helium_low": "gemini-helium-low",
    "helium_medium": "gemini-helium-medium",
    "helium_high": "gemini-helium-high",
    "helium_xhigh": "gemini-helium-xhigh",
    "neon_high": "gemini-4-neon-high",
    "neon_medium": "gemini-4-neon-medium",
    "neon_low": "gemini-4-neon-low",
    # Retro-mapping difensivo per config client legacy su Hydrogen
    "gemini-4-hydrogen-low": "gemini-helium-low",
    "gemini-4-hydrogen-medium": "gemini-helium-medium",
    "gemini-4-hydrogen-high": "gemini-helium-high",
    "gemini-4-hydrogen-xhigh": "gemini-helium-xhigh",
}

WATCHER_PROJECT_DISPLAY_NAME = "Centro Notifiche Back-Office"
WATCHER_SIDECAR_ID = "backoffice_watcher"
WATCHER_PLUGIN_SIDECAR_ID = "backoffice-suite/backoffice_watcher"


def is_watcher_sidecar_id(sid: Any) -> bool:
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


def _iter_project_sidecars(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    sc = data.get("sidecar")
    if isinstance(sc, dict):
        entries.append(sc)
    scs = data.get("sidecars")
    if isinstance(scs, list):
        for item in scs:
            if isinstance(item, dict):
                entries.append(item)
    return entries


def _sidecar_entry_active_flags(proj_data: Dict[str, Any], sc: Optional[Dict[str, Any]]) -> Tuple[int, int]:
    """
    Valuta stato di attivazione del progetto/sidecar:
    - `not_disabled`: 0 se esplicitamente disabilitato/fermo/archiviato, altrimenti 1
    - `has_active_runtime`: 1 se ha token, porta attiva, url/endpoint o stato running/active, altrimenti 0
    """
    inactive_statuses = {"disabled", "inactive", "stopped", "archived", "removed", "error"}
    active_statuses = {"active", "running", "online", "ready", "started"}

    for obj in (proj_data, sc):
        if not isinstance(obj, dict):
            continue
        if obj.get("disabled") is True or obj.get("archived") is True:
            return 0, 0
        if obj.get("enabled") is False or obj.get("active") is False:
            return 0, 0
        st = str(obj.get("status") or obj.get("state") or "").strip().lower()
        if st in inactive_statuses:
            return 0, 0

    for obj in (sc, proj_data):
        if not isinstance(obj, dict):
            continue
        if obj.get("active") is True:
            return 1, 1
        st = str(obj.get("status") or obj.get("state") or "").strip().lower()
        if st in active_statuses:
            return 1, 1
        for tok_key in ("token", "authToken", "csrfToken", "accessToken"):
            if str(obj.get(tok_key) or "").strip():
                return 1, 1
        port_val = obj.get("port")
        if isinstance(port_val, int) and not isinstance(port_val, bool) and port_val > 0:
            return 1, 1
        if isinstance(port_val, str) and port_val.strip().isdigit() and int(port_val.strip()) > 0:
            return 1, 1
        for url_key in ("url", "baseUrl", "endpoint"):
            if str(obj.get(url_key) or "").strip():
                return 1, 1
    return 1, 0


def _plugin_sidecar_rank(sid: str) -> int:
    norm = urllib.parse.unquote(str(sid or "").strip()).strip().lower()
    if norm == WATCHER_PLUGIN_SIDECAR_ID:
        return 2
    if norm.endswith(f"/{WATCHER_SIDECAR_ID}"):
        return 1
    return 0


def resolve_agy_model(model: str) -> str:
    clean = (model or "").strip()
    if not clean:
        return "gemini-helium-low"
    return _MODEL_ALIAS_MAP.get(clean.lower(), clean)


def _find_agentapi() -> Optional[str]:
    found = shutil.which("agentapi")
    if found:
        return found
    candidate = Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi.BAT"
    if candidate.is_file():
        return str(candidate)
    return None


def _resolve_agentapi_cmd(bin_path: str) -> List[str]:
    """Su Windows bypassa i wrapper .BAT/.CMD (es. agentapi.BAT) invocando direttamente l'.exe.

    Evita che cmd.exe interpreti `<`, `>`, `|`, `&`, `%` dentro prompt arbitrari.
    """
    raw = str(bin_path or "").strip()
    if not raw:
        return []
    if os.name == "nt" and raw.lower().endswith((".bat", ".cmd")):
        try:
            content = Path(raw).read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"([^"]+\.exe)"\s+agentapi\b', content, re.IGNORECASE)
            if m:
                exe_path = m.group(1).strip()
                if exe_path and Path(exe_path).is_file():
                    return [exe_path, "agentapi"]
        except Exception:
            pass
    return [raw]


def _find_agy() -> Optional[str]:
    found = shutil.which("agy")
    if found:
        return found
    for cand in (
        Path.home() / ".gemini" / "bin" / "agy.EXE",
        Path.home() / ".gemini" / "bin" / "agy.exe",
        Path.home() / ".gemini" / "bin" / "agy",
    ):
        if cand.is_file():
            return str(cand)
    return None


def _has_ls_env() -> bool:
    return bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))


def doctor() -> Dict[str, Any]:
    agentapi_bin = _find_agentapi()
    agy_bin = _find_agy()
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    has_csrf = bool(os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))
    has_ls = bool(ls_addr and has_csrf)
    return {
        "ok": bool(agentapi_bin or has_ls or agy_bin),
        "backends": {
            "agentapi": {
                "available": bool(agentapi_bin),
                "path": agentapi_bin,
                "note": "Richiede sessione Antigravity/language_server attiva in runtime.",
            },
            "conversation_service": {
                "available": has_ls,
                "address": ls_addr or None,
                "project_id": os.environ.get("ANTIGRAVITY_PROJECT_ID") or None,
            },
            "agy_cli": {
                "available": bool(agy_bin),
                "path": agy_bin,
                "note": "Fallback garantito cross-session via CLI.",
            },
        },
        "recommended_order": ["agentapi", "conversation_service", "agy_cli"],
    }


def _try_agentapi(prompt: str, title: str, model: str, timeout: int = 10) -> Dict[str, Any]:
    if not os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip():
        return {"ok": False, "backend": "agentapi", "skipped": True, "error": "sessione Antigravity non presente in env"}
    bin_path = _find_agentapi()
    if not bin_path:
        return {"ok": False, "backend": "agentapi", "error": "agentapi non trovato"}
    cmd = [*_resolve_agentapi_cmd(bin_path), "new-conversation", f"--model={model}", f"--title={title}", prompt]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if proc.returncode == 0:
            return {"ok": True, "backend": "agentapi", "output": out[:500], "command": cmd}
        return {"ok": False, "backend": "agentapi", "returncode": proc.returncode, "error": out[:400]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "backend": "agentapi", "error": f"timeout {timeout}s"}
    except Exception as exc:
        return {"ok": False, "backend": "agentapi", "error": str(exc)}


def _read_project_name_by_id(project_id: str, projects_dir: Optional[Path] = None) -> str:
    clean_id = str(project_id or "").strip()
    if not clean_id:
        return ""
    try:
        pdir = Path(projects_dir) if projects_dir is not None else (Path.home() / ".gemini" / "config" / "projects")
        cfg_path = pdir / f"{clean_id}.json"
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return str(data.get("name") or "").strip()
    except Exception:
        pass
    return ""


def _is_watcher_project_data(data: Dict[str, Any]) -> bool:
    if not isinstance(data, dict):
        return False
    if any(is_watcher_sidecar_id(sc.get("sidecarId")) for sc in _iter_project_sidecars(data)):
        return True
    if str(data.get("name") or "").strip().lower() == WATCHER_PROJECT_DISPLAY_NAME.lower():
        return True
    return False


def resolve_primary_backoffice_project(
    user_root: Optional[Path] = None,
    engine_root: Optional[Path] = None,
    preferred_project: str = "",
    projects_dir: Optional[Path] = None,
) -> Tuple[str, str]:
    """Risolve (project_id, project_name) del progetto Back-Office principale, escludendo il progetto Centro Notifiche."""
    pdir = Path(projects_dir) if projects_dir is not None else (Path.home() / ".gemini" / "config" / "projects")
    pref = str(preferred_project or "").strip()

    # Priority 1: preferred_project esplicito (se non punta al progetto watcher)
    if pref:
        pref_file = pdir / f"{pref}.json"
        if pref_file.is_file():
            try:
                data = json.loads(pref_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict) and not _is_watcher_project_data(data):
                    pid = str(data.get("id") or pref_file.stem).strip()
                    pname = str(data.get("name") or "").strip() or "Back-Office"
                    return pid, pname
            except Exception:
                pass
        else:
            if pdir.is_dir():
                pref_low = pref.lower()
                for cfg_file in sorted(pdir.glob("*.json")):
                    try:
                        data = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
                        if not isinstance(data, dict) or _is_watcher_project_data(data):
                            continue
                        pname = str(data.get("name") or "").strip()
                        if pname.lower() == pref_low:
                            pid = str(data.get("id") or cfg_file.stem).strip()
                            return pid, pname
                    except Exception:
                        continue
            return pref, _read_project_name_by_id(pref, projects_dir=pdir) or "Back-Office"

    # Priority 2: auto-discovery in projects_dir sulle cartelle Engine/Utente
    if pdir.is_dir():
        try:
            expected = _resolve_expected_watcher_folders(user_root=user_root, engine_root=engine_root)
        except Exception:
            expected = []
        e_res = Path(engine_root).expanduser().resolve() if engine_root is not None else (expected[0] if len(expected) >= 1 else None)
        u_res = Path(user_root).expanduser().resolve() if user_root is not None else (expected[1] if len(expected) >= 2 else None)
        e_norm = os.path.normcase(os.path.normpath(str(e_res))) if e_res is not None else ""
        u_norm = os.path.normcase(os.path.normpath(str(u_res))) if u_res is not None else ""
        is_fallback_utente = bool(e_res and u_norm == os.path.normcase(os.path.normpath(str(e_res / "utente"))))

        best_score: Optional[Tuple[int, int, int]] = None
        best_pair: Optional[Tuple[str, str]] = None
        for cfg_file in sorted(pdir.glob("*.json")):
            try:
                data = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(data, dict) or _is_watcher_project_data(data):
                    continue
                res_paths = [_folder_uri_to_norm_path(u) for u in _extract_project_resource_uris(data) if u]
                res_paths = [rp for rp in res_paths if rp]
                if not res_paths:
                    continue
                has_user = bool(u_norm) and any(rp == u_norm for rp in res_paths)
                has_engine = bool(e_norm) and any(rp == e_norm for rp in res_paths)
                if not (has_user or (is_fallback_utente and has_engine)):
                    continue
                pid = str(data.get("id") or cfg_file.stem).strip()
                if not pid:
                    continue
                pname = str(data.get("name") or "").strip() or "Back-Office"
                score = (
                    1 if (has_user and has_engine) else 0,
                    1 if not _iter_project_sidecars(data) else 0,
                    1 if not data.get("isWorkspaceOnly") else 0,
                )
                if best_score is None or score > best_score:
                    best_score = score
                    best_pair = (pid, pname)
            except Exception:
                continue
        if best_pair is not None:
            return best_pair

    # Priority 3: fallback vuoto (lascia decidere a _resolve_ls_project_id)
    return "", ""


def _find_watcher_project_details(projects_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Scansiona `~/.gemini/config/projects/*.json` cercando il progetto del watcher.
    Supporta sia lo standalone `backoffice_watcher` sia il plugin `<plugin>/backoffice_watcher`,
    gestendo la coesistenza con priorità deterministica:
    attivo/non-disabilitato > runtime attivo (token/porta) > match sidecarId > plugin unificato > nome progetto.
    """
    default_res: Dict[str, Any] = {
        "project_id": "",
        "project_name": WATCHER_PROJECT_DISPLAY_NAME,
        "sidecar_id": "",
    }
    try:
        pdir = Path(projects_dir) if projects_dir is not None else (Path.home() / ".gemini" / "config" / "projects")
        if not pdir.is_dir():
            return default_res
        best_score: Optional[Tuple[int, int, int, int, int]] = None
        best_res: Optional[Dict[str, Any]] = None
        for cfg_file in sorted(pdir.glob("*.json")):
            try:
                data = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(data, dict):
                    continue
                proj_name = str(data.get("name") or "").strip()
                name_match = 1 if proj_name.lower() == WATCHER_PROJECT_DISPLAY_NAME.lower() else 0
                matching_sidecars = [
                    sc for sc in _iter_project_sidecars(data)
                    if is_watcher_sidecar_id(sc.get("sidecarId"))
                ]
                if not matching_sidecars and not name_match:
                    continue
                proj_id = str(data.get("id") or cfg_file.stem).strip()
                if matching_sidecars:
                    for sc in matching_sidecars:
                        raw_sid = str(sc.get("sidecarId") or "").strip()
                        not_disabled, has_active = _sidecar_entry_active_flags(data, sc)
                        score = (
                            not_disabled,
                            has_active,
                            1,
                            _plugin_sidecar_rank(raw_sid),
                            name_match,
                        )
                        if best_score is None or score > best_score:
                            best_score = score
                            best_res = {
                                "project_id": proj_id,
                                "project_name": proj_name or WATCHER_PROJECT_DISPLAY_NAME,
                                "sidecar_id": raw_sid,
                            }
                else:
                    not_disabled, has_active = _sidecar_entry_active_flags(data, None)
                    score = (not_disabled, has_active, 0, 0, name_match)
                    if best_score is None or score > best_score:
                        best_score = score
                        best_res = {
                            "project_id": proj_id,
                            "project_name": proj_name or WATCHER_PROJECT_DISPLAY_NAME,
                            "sidecar_id": "",
                        }
            except Exception:
                continue
        if best_res is not None:
            return best_res
    except Exception:
        pass
    return default_res


def _find_watcher_project_meta(projects_dir: Optional[Path] = None) -> Tuple[str, str]:
    """Scansiona ~/.gemini/config/projects/*.json cercando il progetto del watcher."""
    details = _find_watcher_project_details(projects_dir=projects_dir)
    return str(details.get("project_id") or ""), str(details.get("project_name") or WATCHER_PROJECT_DISPLAY_NAME)


def resolve_watcher_notification_project(projects_dir: Optional[Path] = None) -> Tuple[str, str]:
    """Risolve (project_id, project_name) del progetto dedicato 'Centro Notifiche Back-Office'."""
    pid, pname = _find_watcher_project_meta(projects_dir=projects_dir)
    if not pid:
        env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
        if env_pid:
            pid = env_pid
            pname = _read_project_name_by_id(env_pid, projects_dir=projects_dir) or pname
    return str(pid or "").strip(), str(pname or WATCHER_PROJECT_DISPLAY_NAME).strip()


def _path_to_antigravity_folder_uri(folder: Path) -> str:
    """Converte un Path nel formato URI usato da Antigravity 2.0 (es. file:///c%3A/Users/...)."""
    resolved = str(Path(folder).expanduser().resolve())
    if os.name == "nt" or re.match(r"^[A-Za-z]:[\\/]", resolved):
        posix_path = resolved.replace("\\", "/")
        if re.match(r"^[A-Za-z]:/", posix_path):
            drive = posix_path[0].lower()
            rest = posix_path[2:]  # inizia con '/'
            encoded_rest = urllib.parse.quote(rest, safe="/")
            return f"file:///{drive}%3A{encoded_rest}"
    posix_path = resolved.replace("\\", "/")
    if not posix_path.startswith("/"):
        posix_path = "/" + posix_path
    return "file://" + urllib.parse.quote(posix_path, safe="/")


def _folder_uri_to_norm_path(uri: str) -> str:
    """Normalizza una folderUri (file:///c%3A/...) in percorso confrontabile cross-platform."""
    raw = str(uri or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("file://"):
        parsed = urllib.parse.urlsplit(raw)
        path_part = urllib.parse.unquote(parsed.path or "")
        if re.match(r"^/[A-Za-z]:/", path_part):
            path_part = path_part[1:]
        raw = path_part
    return os.path.normcase(os.path.normpath(raw))


def _extract_project_resource_uris(proj_data: Dict[str, Any]) -> List[str]:
    """Estrae tutte le folderUri da projectResources.resources (sia folderUri che gitFolder.folderUri)."""
    uris: List[str] = []
    pr = proj_data.get("projectResources")
    resources = pr.get("resources") if isinstance(pr, dict) else None
    if isinstance(resources, list):
        for item in resources:
            if not isinstance(item, dict):
                continue
            direct_uri = str(item.get("folderUri") or "").strip()
            if direct_uri:
                uris.append(direct_uri)
            gf = item.get("gitFolder")
            if isinstance(gf, dict):
                git_uri = str(gf.get("folderUri") or "").strip()
                if git_uri:
                    uris.append(git_uri)
    return uris


def _resolve_expected_watcher_folders(
    user_root: Optional[Path] = None,
    engine_root: Optional[Path] = None,
) -> List[Path]:
    """Risolve le 3 cartelle Back-Office attese nel progetto Centro Notifiche (Engine, Utente, Documenti)."""
    import sys as _sys

    tools_dir = Path(__file__).resolve().parents[1]
    if str(tools_dir) not in _sys.path:
        _sys.path.insert(0, str(tools_dir))
    import workspace_paths  # type: ignore

    eng = Path(engine_root).expanduser().resolve() if engine_root is not None else workspace_paths.get_engine_root()
    usr = Path(user_root).expanduser().resolve() if user_root is not None else workspace_paths.get_user_root(engine_root=eng)
    folders: List[Path] = [eng, usr]
    try:
        work_dir = workspace_paths.get_work_dir(user_root=usr)
        if work_dir is not None:
            work_res = Path(work_dir).expanduser().resolve()
            if work_res.exists():
                folders.append(work_res)
    except Exception:
        pass

    dedup: List[Path] = []
    seen: set[str] = set()
    for f in folders:
        norm = os.path.normcase(os.path.normpath(str(f)))
        if norm not in seen:
            seen.add(norm)
            dedup.append(f)
    return dedup


def inspect_watcher_project(
    user_root: Optional[Path] = None,
    engine_root: Optional[Path] = None,
    projects_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Verifica che il progetto Antigravity del watcher abbia nome corretto e le 3 cartelle Back-Office."""
    pdir = Path(projects_dir) if projects_dir is not None else (Path.home() / ".gemini" / "config" / "projects")
    details = _find_watcher_project_details(projects_dir=pdir)
    proj_id = str(details.get("project_id") or "").strip()
    proj_name = str(details.get("project_name") or "").strip()
    sidecar_id = str(details.get("sidecar_id") or "").strip()
    proj_file = (pdir / f"{proj_id}.json") if proj_id else None
    expected_folders = _resolve_expected_watcher_folders(user_root=user_root, engine_root=engine_root)

    if not proj_id or proj_file is None or not proj_file.is_file():
        return {
            "ok": False,
            "project_found": False,
            "project_id": "",
            "project_file": "",
            "project_name": "",
            "expected_name": WATCHER_PROJECT_DISPLAY_NAME,
            "name_ok": False,
            "sidecar_id": "",
            "configured_folders": [],
            "expected_folders": [str(f) for f in expected_folders],
            "missing_folders": [str(f) for f in expected_folders],
            "issues": ["Progetto Antigravity del watcher non trovato in ~/.gemini/config/projects/."],
        }

    try:
        data = json.loads(proj_file.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            data = {}
    except Exception as exc:
        return {
            "ok": False,
            "project_found": False,
            "project_id": proj_id,
            "project_file": str(proj_file),
            "project_name": proj_name,
            "expected_name": WATCHER_PROJECT_DISPLAY_NAME,
            "name_ok": False,
            "sidecar_id": sidecar_id,
            "configured_folders": [],
            "expected_folders": [str(f) for f in expected_folders],
            "missing_folders": [str(f) for f in expected_folders],
            "issues": [f"Impossibile leggere {proj_file}: {exc}"],
        }

    actual_name = str(data.get("name") or "").strip()
    name_ok = actual_name == WATCHER_PROJECT_DISPLAY_NAME
    configured_uris = _extract_project_resource_uris(data)
    configured_norms = {_folder_uri_to_norm_path(u) for u in configured_uris if u}

    missing_folders: List[str] = []
    for f in expected_folders:
        if os.path.normcase(os.path.normpath(str(f))) not in configured_norms:
            missing_folders.append(str(f))

    issues: List[str] = []
    if not name_ok:
        issues.append(
            f"Nome progetto '{actual_name}' diverso da '{WATCHER_PROJECT_DISPLAY_NAME}'."
        )
    if missing_folders:
        issues.append(
            f"Mancano {len(missing_folders)} cartelle di lavoro nel progetto watcher: {', '.join(missing_folders)}."
        )

    return {
        "ok": bool(name_ok and not missing_folders),
        "project_found": True,
        "project_id": proj_id,
        "project_file": str(proj_file),
        "project_name": actual_name,
        "expected_name": WATCHER_PROJECT_DISPLAY_NAME,
        "name_ok": name_ok,
        "sidecar_id": sidecar_id,
        "configured_folders": configured_uris,
        "expected_folders": [str(f) for f in expected_folders],
        "missing_folders": missing_folders,
        "issues": issues,
    }


def ensure_watcher_project_config(
    user_root: Optional[Path] = None,
    engine_root: Optional[Path] = None,
    projects_dir: Optional[Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Rinomina il progetto watcher in 'Centro Notifiche Back-Office' e aggiunge le cartelle mancanti."""
    pdir = Path(projects_dir) if projects_dir is not None else (Path.home() / ".gemini" / "config" / "projects")
    before = inspect_watcher_project(user_root=user_root, engine_root=engine_root, projects_dir=pdir)
    if not before.get("project_found"):
        return {
            "ok": False,
            "changed": False,
            "dry_run": dry_run,
            "error": "watcher_project_not_found",
            "before": before,
        }

    proj_file = Path(str(before["project_file"]))
    data = json.loads(proj_file.read_text(encoding="utf-8", errors="replace"))
    changed = False
    renamed_from: Optional[str] = None
    added_folders: List[str] = []

    if not before.get("name_ok"):
        renamed_from = str(data.get("name") or "")
        data["name"] = WATCHER_PROJECT_DISPLAY_NAME
        changed = True

    missing = list(before.get("missing_folders") or [])
    if missing:
        pr = data.get("projectResources")
        if not isinstance(pr, dict):
            pr = {}
            data["projectResources"] = pr
        resources = pr.get("resources")
        if not isinstance(resources, list):
            resources = []
            pr["resources"] = resources
        for folder_str in missing:
            folder_p = Path(folder_str)
            uri = _path_to_antigravity_folder_uri(folder_p)
            if (folder_p / ".git").exists():
                resources.append({"gitFolder": {"folderUri": uri}})
            else:
                resources.append({"folderUri": uri})
            added_folders.append(folder_str)
        changed = True

    if changed and not dry_run:
        bak_path = proj_file.with_suffix(proj_file.suffix + ".bak")
        shutil.copy2(proj_file, bak_path)
        tmp_path = proj_file.with_suffix(proj_file.suffix + ".tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(proj_file)

    after = before if dry_run else inspect_watcher_project(user_root=user_root, engine_root=engine_root, projects_dir=pdir)
    return {
        "ok": True,
        "changed": changed,
        "dry_run": dry_run,
        "renamed_from": renamed_from,
        "added_folders": added_folders,
        "project_file": str(proj_file),
        "after": after,
    }


def _resolve_ls_project_id(addr: str, csrf: str, timeout: int = 5) -> Tuple[str, str]:
    proj = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if proj:
        proj_name = _read_project_name_by_id(proj) or WATCHER_PROJECT_DISPLAY_NAME
        return proj, proj_name

    w_proj_id, w_proj_name = _find_watcher_project_meta()
    if w_proj_id:
        return w_proj_id, (w_proj_name or WATCHER_PROJECT_DISPLAY_NAME)

    url = f"http://{addr}/product.v1.ConversationService/ListConversations"
    req = urllib.request.Request(
        url,
        data=json.dumps({"pageSize": 1}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=max(2, min(timeout, 5))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            convs = parsed.get("conversations") or []
            if isinstance(convs, list) and convs and isinstance(convs[0], dict):
                meta = convs[0].get("metadata") or {}
                found = str(meta.get("projectId") or convs[0].get("projectId") or "").strip()
                if found:
                    found_name = _read_project_name_by_id(found) or WATCHER_PROJECT_DISPLAY_NAME
                    return found, found_name
    except Exception:
        pass
    return "", WATCHER_PROJECT_DISPLAY_NAME


def _try_conversation_service(
    prompt: str,
    title: str,
    model: str,
    tags: Optional[List[str]] = None,
    timeout: int = 10,
    project_id: str = "",
) -> Dict[str, Any]:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf:
        return {"ok": False, "backend": "conversation_service", "error": "ANTIGRAVITY_LS_ADDRESS/CSRF mancanti"}
    url = f"http://{addr}/product.v1.ConversationService/CreateConversation"
    clean_model = resolve_agy_model(model or "gemini-4-neon-low")
    body: Dict[str, Any] = {
        "title": title,
        "model": clean_model,
        "tags": list(tags) if tags else ["watcher"],
        "prompt": [{"text": prompt}],
    }
    explicit_proj = str(project_id or "").strip()
    if explicit_proj:
        proj = explicit_proj
        proj_name = _read_project_name_by_id(proj) or WATCHER_PROJECT_DISPLAY_NAME
    else:
        proj, proj_name = _resolve_ls_project_id(addr, csrf, timeout=timeout)
    if proj:
        body["projectId"] = proj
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
            conv = parsed.get("conversation") or {}
            cid = str(conv.get("id") or parsed.get("conversationId") or parsed.get("id") or "").strip()
            return {
                "ok": True,
                "backend": "conversation_service",
                "conversation_id": cid,
                "title": title,
                "project_id": proj,
                "project_name": proj_name or WATCHER_PROJECT_DISPLAY_NAME,
            }
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return {"ok": False, "backend": "conversation_service", "error": f"HTTP {exc.code}" + (f": {detail}" if detail else "")}
    except Exception as exc:
        return {"ok": False, "backend": "conversation_service", "error": str(exc)}


def create_antigravity_conversation(
    prompt: str,
    title: str,
    model: str = "flash",
    tags: Optional[List[str]] = None,
    timeout: int = 10,
    project: str = "",
    cwd: Optional[str] = None,
    add_dirs: Optional[List[str]] = None,
    project_id: str = "",
) -> Dict[str, Any]:
    """Crea una nuova conversazione pre-contestualizzata in Antigravity (CreateConversation -> agentapi -> agy)."""
    clean_prompt = str(prompt or "").strip()
    clean_title = str(title or "Back-Office").strip()
    if not clean_prompt:
        return {"ok": False, "backend": "none", "error": "Prompt vuoto", "project_name": WATCHER_PROJECT_DISPLAY_NAME}

    explicit_pid = str(project_id or "").strip()
    env_proj_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if explicit_pid:
        default_project_name = _read_project_name_by_id(explicit_pid) or WATCHER_PROJECT_DISPLAY_NAME
    elif env_proj_id:
        default_project_name = _read_project_name_by_id(env_proj_id) or WATCHER_PROJECT_DISPLAY_NAME
    else:
        _, default_project_name = _find_watcher_project_meta()
        default_project_name = default_project_name or WATCHER_PROJECT_DISPLAY_NAME

    # 1. Primario: ConversationService/CreateConversation (1 chiamata HTTP atomica)
    if _has_ls_env():
        cs_res = _try_conversation_service(
            prompt=clean_prompt,
            title=clean_title,
            model=model,
            tags=tags or ["watcher"],
            timeout=timeout,
            project_id=explicit_pid,
        )
        if cs_res.get("ok"):
            cs_res.setdefault("project_name", default_project_name)
            return cs_res

    # 2. Fallback 1: agentapi new-conversation
    if has_agentapi_runtime():
        ag_res = start_agentapi_conversation(
            prompt=clean_prompt,
            title=clean_title,
            model=model,
            timeout=max(timeout, 25),
        )
        if ag_res.get("ok"):
            ag_res.setdefault("title", clean_title)
            ag_res.setdefault("project_name", default_project_name)
            return ag_res

    # 3. Fallback 2: terminale interattivo agy (solo standalone fuori da Antigravity)
    if not _has_ls_env():
        term_res = launch_interactive_agy_terminal(
            prompt=clean_prompt,
            project=project,
            model=model,
            cwd=cwd,
            add_dirs=add_dirs,
        )
        term_res.setdefault("title", clean_title)
        term_res.setdefault("project_name", default_project_name)
        return term_res

    return {
        "ok": False,
        "backend": "conversation_service",
        "title": clean_title,
        "project_name": default_project_name,
        "error": "Impossibile creare una nuova conversazione in Antigravity.",
    }


def cleanup_memory_digest_conversations(
    keep_id: str = "",
    title_prefix: str = "Aggiornamento memoria operativa",
    tag: str = "memory_digest",
    timeout: int = 10,
    idle_only: bool = False,
) -> Dict[str, Any]:
    """
    Elimina le vecchie chat di servizio 'Aggiornamento memoria operativa' tramite
    ConversationService/ListConversations + DeleteConversation (0 token, fail-safe).
    """
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf:
        return {"ok": False, "skipped": True, "reason": "no_ls_env", "deleted_ids": [], "deleted_count": 0}

    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf,
    }
    list_url = f"http://{addr}/product.v1.ConversationService/ListConversations"
    del_url = f"http://{addr}/product.v1.ConversationService/DeleteConversation"
    clean_keep = str(keep_id or "").strip()
    clean_prefix = str(title_prefix or "").strip().lower()

    candidates: Dict[str, str] = {}
    queries: List[Dict[str, Any]] = []
    if tag:
        queries.append({"tags": [tag], "pageSize": 50, "includeArchived": True})
    w_pid, _ = _find_watcher_project_meta()
    if w_pid:
        queries.append({"projectId": w_pid, "pageSize": 50, "includeArchived": True})

    for q_body in queries:
        req = urllib.request.Request(
            list_url,
            data=json.dumps(q_body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=max(3, min(timeout, 10))) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
        except Exception:
            continue
        for c in (parsed.get("conversations") or []):
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "").strip()
            if not cid or cid == clean_keep:
                continue
            meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
            ann = c.get("annotations") if isinstance(c.get("annotations"), dict) else {}
            st_obj = c.get("state") if isinstance(c.get("state"), dict) else {}
            if idle_only:
                run_st = str(st_obj.get("runState") or "").strip().upper()
                if run_st in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING"):
                    continue
            title_c = str(ann.get("title") or st_obj.get("summary") or "").strip()
            tags_c = [str(t).strip().lower() for t in ((meta.get("tags") or []) + (ann.get("tags") or []))]
            has_tag = bool(tag and tag.lower() in tags_c)
            has_prefix = bool(clean_prefix and title_c.lower().startswith(clean_prefix))
            if has_tag or has_prefix:
                candidates[cid] = title_c

    deleted: List[str] = []
    errors: List[str] = []
    for cid in candidates:
        req_d = urllib.request.Request(
            del_url,
            data=json.dumps({"conversationId": cid}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req_d, timeout=max(3, min(timeout, 10))) as resp_d:
                _ = resp_d.read()
            deleted.append(cid)
        except Exception as exc:
            errors.append(f"{cid}: {exc}")

    return {
        "ok": True,
        "deleted_ids": deleted,
        "deleted_count": len(deleted),
        "errors": errors,
    }


def delete_antigravity_conversation(
    conversation_id: str,
    timeout: int = 10,
) -> Dict[str, Any]:
    """Elimina una singola conversazione tramite ConversationService/DeleteConversation (0 token, fail-safe)."""
    clean_cid = str(conversation_id or "").strip()
    if not clean_cid:
        return {"ok": False, "skipped": True, "reason": "empty_cid", "conversation_id": ""}
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf:
        return {"ok": False, "skipped": True, "reason": "no_ls_env", "conversation_id": clean_cid}

    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf,
    }
    del_url = f"http://{addr}/product.v1.ConversationService/DeleteConversation"
    req_d = urllib.request.Request(
        del_url,
        data=json.dumps({"conversationId": clean_cid}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req_d, timeout=max(3, min(timeout, 10))) as resp_d:
            _ = resp_d.read()
        return {"ok": True, "conversation_id": clean_cid}
    except Exception as exc:
        return {"ok": False, "conversation_id": clean_cid, "error": str(exc)}


def cleanup_silent_worker_conversations(
    keep_id: str = "",
    tag: str = "silent_worker",
    timeout: int = 10,
    idle_only: bool = False,
) -> Dict[str, Any]:
    """
    Elimina le chat di servizio silenziose marcate con `tag` (default `silent_worker`)
    tramite ConversationService/ListConversations + DeleteConversation (0 token, fail-safe).
    """
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not csrf:
        return {"ok": False, "skipped": True, "reason": "no_ls_env", "deleted_ids": [], "deleted_count": 0}

    headers = {
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "x-antigravity-csrf-token": csrf,
    }
    list_url = f"http://{addr}/product.v1.ConversationService/ListConversations"
    del_url = f"http://{addr}/product.v1.ConversationService/DeleteConversation"
    clean_keep = str(keep_id or "").strip()
    clean_tag = str(tag or "silent_worker").strip().lower()

    candidates: List[str] = []
    seen_ids = set()
    queries: List[Dict[str, Any]] = []
    if clean_tag:
        queries.append({"tags": [clean_tag], "pageSize": 50, "includeArchived": True})
    w_pid, _ = _find_watcher_project_meta()
    if w_pid:
        queries.append({"projectId": w_pid, "pageSize": 50, "includeArchived": True})

    for q_body in queries:
        req = urllib.request.Request(
            list_url,
            data=json.dumps(q_body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=max(3, min(timeout, 10))) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
        except Exception:
            continue
        for c in (parsed.get("conversations") or []):
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "").strip()
            if not cid or cid == clean_keep or cid in seen_ids:
                continue
            meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
            ann = c.get("annotations") if isinstance(c.get("annotations"), dict) else {}
            st_obj = c.get("state") if isinstance(c.get("state"), dict) else {}
            if idle_only:
                run_st = str(st_obj.get("runState") or "").strip().upper()
                if run_st in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING"):
                    continue
            tags_c = [str(t).strip().lower() for t in ((meta.get("tags") or []) + (ann.get("tags") or []))]
            if clean_tag and clean_tag in tags_c:
                seen_ids.add(cid)
                candidates.append(cid)

    deleted: List[str] = []
    errors: List[str] = []
    for cid in candidates:
        req_d = urllib.request.Request(
            del_url,
            data=json.dumps({"conversationId": cid}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req_d, timeout=max(3, min(timeout, 10))) as resp_d:
                _ = resp_d.read()
            deleted.append(cid)
        except Exception as exc:
            errors.append(f"{cid}: {exc}")

    return {
        "ok": True,
        "deleted_ids": deleted,
        "deleted_count": len(deleted),
        "errors": errors,
    }


def launch_interactive_agy_terminal(
    prompt: str,
    project: str = "",
    model: str = "gemini-helium-low",
    cwd: Optional[str] = None,
    dry_run: bool = False,
    resume_conv_id: str = "",
    mode: str = "auto",
    skip_permissions: bool = True,
    add_dirs: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Apre una finestra terminale interattiva visibile con `agy -i` su esplicito clic utente."""
    agy_bin = _find_agy()
    if not agy_bin:
        return {"ok": False, "backend": "agy_interactive_terminal", "error": "agy CLI non trovato"}
    resolved_model = resolve_agy_model(model)
    single_line_prompt = " ".join(str(prompt or "").split())
    cmd = [agy_bin]
    if project:
        cmd.extend(["--project", project])
    if resolved_model:
        cmd.extend(["--model", resolved_model])
    if mode:
        cmd.extend(["--mode", mode])
    if skip_permissions:
        cmd.append("--dangerously-skip-permissions")
    for extra_dir in (add_dirs or []):
        d_str = str(extra_dir or "").strip()
        if d_str:
            cmd.extend(["--add-dir", d_str])
    if resume_conv_id:
        cmd.extend(["--resume", resume_conv_id])
    cmd.extend(["-i", single_line_prompt])

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "opened": False,
            "backend": "agy_interactive_terminal",
            "model": resolved_model,
            "command": cmd,
        }

    creationflags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd or None,
            creationflags=creationflags,
        )
        return {
            "ok": True,
            "opened": True,
            "backend": "agy_interactive_terminal",
            "pid": proc.pid,
            "model": resolved_model,
            "command": cmd,
            "message": "Finestra terminale AI aperta.",
        }
    except Exception as exc:
        return {"ok": False, "backend": "agy_interactive_terminal", "error": str(exc), "command": cmd}


def has_agentapi_runtime() -> bool:
    """Verifica se il sidecar gira dentro il runtime Antigravity con agentapi disponibile."""
    return bool(_find_agentapi() and os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip())


def start_agentapi_conversation(
    prompt: str,
    title: str = "Back-Office Preventivo",
    model: str = "flash",
    timeout: int = 30,
) -> Dict[str, Any]:
    """Avvia una conversazione ufficiale in background tramite `agentapi new-conversation`."""
    bin_path = _find_agentapi()
    if not bin_path:
        return {"ok": False, "backend": "agentapi", "error": "agentapi non trovato"}
    single_line_prompt = " ".join(str(prompt or "").split())
    if not single_line_prompt:
        return {"ok": False, "backend": "agentapi", "error": "Prompt vuoto"}
    clean_model = resolve_agy_model(model or "gemini-4-neon-low")
    cmd = [*_resolve_agentapi_cmd(bin_path), "new-conversation", f"--model={clean_model}", f"--title={title}", single_line_prompt]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode != 0:
            return {"ok": False, "backend": "agentapi", "returncode": proc.returncode, "error": err or out[:400]}
        cid = ""
        if out.startswith("{"):
            try:
                parsed = json.loads(out)
                cid = (
                    ((parsed.get("response") or {}).get("newConversation") or {}).get("conversationId")
                    or ""
                )
            except json.JSONDecodeError:
                cid = ""
        if not cid:
            m = re.search(r'"conversationId"\s*:\s*"([0-9a-f-]+)"', out)
            if m:
                cid = m.group(1)
        return {
            "ok": True,
            "backend": "agentapi",
            "conversation_id": cid,
            "output": out[:500],
            "message": "Elaborazione avviata.",
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "backend": "agentapi", "error": f"timeout {timeout}s"}
    except Exception as exc:
        return {"ok": False, "backend": "agentapi", "error": str(exc)}


def send_agentapi_message(
    conversation_id: str,
    message: str,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Invia un messaggio di follow-up a una conversazione esistente via `agentapi send-message`."""
    bin_path = _find_agentapi()
    if not bin_path:
        return {"ok": False, "backend": "agentapi", "error": "agentapi non trovato"}
    clean_cid = str(conversation_id or "").strip()
    single_line_msg = " ".join(str(message or "").split())
    if not clean_cid:
        return {"ok": False, "backend": "agentapi", "error": "conversation_id mancante"}
    if not single_line_msg:
        return {"ok": False, "backend": "agentapi", "error": "Messaggio vuoto"}
    cmd = [*_resolve_agentapi_cmd(bin_path), "send-message", clean_cid, single_line_msg]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode == 0:
            return {
                "ok": True,
                "backend": "agentapi",
                "conversation_id": clean_cid,
                "output": out[:500],
                "message": "Istruzione inviata all'assistente.",
            }
        return {"ok": False, "backend": "agentapi", "returncode": proc.returncode, "error": err or out[:400]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "backend": "agentapi", "error": f"timeout {timeout}s"}
    except Exception as exc:
        return {"ok": False, "backend": "agentapi", "error": str(exc)}


def trigger_wakeup(
    prompt: str,
    title: str = "Back-Office Watcher Wakeup",
    model: str = "flash",
    preferred_backend: str = "auto",
    project: str = "",
    cwd: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Avvio su azione manuale dell'utente: apre esclusivamente il terminale interattivo visibile `agy -i`."""
    chosen = "agy_interactive_terminal" if preferred_backend in ("auto", "", "agy_interactive_terminal", "agy_cli") else preferred_backend
    if chosen != "agy_interactive_terminal":
        return {"ok": False, "backend": chosen, "error": f"Backend automatico disabilitato per compliance: {chosen}"}
    res = launch_interactive_agy_terminal(
        prompt=prompt,
        project=project,
        model=model,
        cwd=cwd,
        dry_run=dry_run,
    )
    if dry_run:
        res["title"] = title
    return res
