#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
explorer_bridge.py
------------------
Bridge Python locale per l'MCP App "Esplora Documenti" (`bo_open_explorer`).
Legge JSON da stdin, esegue l'azione richiesta e restituisce JSON UTF-8 su stdout.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

def resolve_engine_root() -> Path:
    env_dir = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        if (cand / "tools" / "workspace_paths.py").is_file():
            return cand.resolve()

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "tools" / "workspace_paths.py").is_file():
            return parent.resolve()

    home_default = Path.home() / "BackOffice" / "back-office-agents-suite"
    if (home_default / "tools" / "workspace_paths.py").is_file():
        return home_default.resolve()

    cwd = Path.cwd()
    if (cwd / "tools" / "workspace_paths.py").is_file():
        return cwd.resolve()

    return home_default if home_default.is_dir() else cwd


ENGINE_ROOT = resolve_engine_root()
REPO_ROOT = ENGINE_ROOT
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools.active_context import get_downloads_dir, list_recent_downloads
from tools.inject_chat_path import format_paths_for_chat, inject_paths
from tools.workspace_paths import get_nas_dir, get_work_dir

PREVIEW_EXTS = {
    ".docx", ".xlsx", ".csv", ".pdf", ".xml", ".p7m",
    ".eml", ".ics", ".vcf", ".sqlite", ".db",
}

SKIP_NAMES = {"desktop.ini", "thumbs.db", "$recycle.bin", "system volume information"}


def fmt_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 ** 3):.2f} GB"
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 ** 2):.1f} MB"
    if size_bytes >= 1024:
        return f"{max(1, round(size_bytes / 1024))} KB"
    return f"{size_bytes} B"


def fmt_mtime_it(ts: float) -> str:
    months = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
    dt = datetime.fromtimestamp(ts)
    now = datetime.now()
    if dt.date() == now.date():
        return f"oggi, {dt.strftime('%H:%M')}"
    return f"{dt.day} {months[dt.month - 1]}, {dt.strftime('%H:%M')}"


def get_roots() -> List[Dict[str, Any]]:
    roots: List[Dict[str, Any]] = []
    seen = set()

    def add_root(rid: str, label: str, icon: str, p: Optional[Path]) -> None:
        if not p:
            return
        try:
            rp = p.resolve()
        except Exception:
            rp = p
        if not rp.is_dir():
            return
        key = str(rp).lower()
        if key in seen:
            return
        seen.add(key)
        roots.append({"id": rid, "label": label, "icon": icon, "path": str(rp)})

    try:
        add_root("work", "Documenti Lavoro", "📁", get_work_dir(engine_root=REPO_ROOT))
    except Exception:
        pass
    add_root("downloads", "Download", "⬇️", get_downloads_dir())
    add_root("desktop", "Desktop", "🖥️", Path.home() / "Desktop")
    add_root("documents", "Documenti PC", "📄", Path.home() / "Documents")
    try:
        nas = get_nas_dir(engine_root=REPO_ROOT)
        if nas:
            add_root("nas", "Archivio NAS", "🗄️", nas)
    except Exception:
        pass

    return roots


def build_breadcrumbs(dir_path: Path) -> List[Dict[str, str]]:
    crumbs: List[Dict[str, str]] = []
    cur = dir_path
    parts: List[Path] = []
    while True:
        parts.append(cur)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    for p in reversed(parts):
        label = p.name if p.name else str(p).rstrip("\\/")
        crumbs.append({"label": label, "path": str(p)})
    return crumbs


def _dir_has_subdirs(p: Path, show_hidden: bool = False) -> bool:
    try:
        with os.scandir(p) as it:
            for de in it:
                nm = de.name
                if not show_hidden and nm.startswith("."):
                    continue
                if nm.lower() in SKIP_NAMES:
                    continue
                try:
                    if de.is_dir(follow_symlinks=False):
                        return True
                except OSError:
                    continue
    except (PermissionError, OSError):
        return False
    return False


def entry_to_dict(
    p: Path,
    is_dir: bool,
    st: os.stat_result,
    parent_label: str = "",
    has_subdirs: Optional[bool] = None,
) -> Dict[str, Any]:
    ext = "" if is_dir else p.suffix.lower()
    out: Dict[str, Any] = {
        "name": p.name,
        "path": str(p),
        "is_dir": is_dir,
        "ext": ext,
        "ext_badge": "DIR" if is_dir else (ext[1:].upper() if ext else "FILE"),
        "size_bytes": 0 if is_dir else int(st.st_size),
        "size_label": "" if is_dir else fmt_size(int(st.st_size)),
        "mtime": float(st.st_mtime),
        "mtime_label": fmt_mtime_it(float(st.st_mtime)),
        "preview_supported": (not is_dir) and (ext in PREVIEW_EXTS),
    }
    if parent_label:
        out["parent_label"] = parent_label
    if is_dir and has_subdirs is not None:
        out["has_subdirs"] = bool(has_subdirs)
    return out


def action_roots(_args: Dict[str, Any]) -> Dict[str, Any]:
    roots = get_roots()
    default_dir = roots[0]["path"] if roots else str(Path.home())
    return {"ok": True, "roots": roots, "default_dir": default_dir}


def action_list(args: Dict[str, Any]) -> Dict[str, Any]:
    raw_dir = str(args.get("dir") or "").strip()
    if not raw_dir:
        roots = get_roots()
        raw_dir = roots[0]["path"] if roots else str(Path.home())

    target = Path(raw_dir)
    if not target.is_dir():
        return {"ok": False, "error": f"Cartella non trovata: {raw_dir}"}

    sort_by = str(args.get("sort") or "name").lower()
    show_hidden = bool(args.get("show_hidden", False))
    filter_ext = str(args.get("filter_ext") or "").strip().lower()
    dirs_only = bool(args.get("dirs_only", False))

    dirs: List[Dict[str, Any]] = []
    files: List[Dict[str, Any]] = []
    try:
        with os.scandir(target) as it:
            for de in it:
                nm = de.name
                if not show_hidden and nm.startswith("."):
                    continue
                if nm.lower() in SKIP_NAMES:
                    continue
                try:
                    is_dir = de.is_dir(follow_symlinks=False)
                    if dirs_only and not is_dir:
                        continue
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not is_dir and filter_ext:
                    if not nm.lower().endswith(filter_ext):
                        continue
                dep = Path(de.path)
                has_sub = _dir_has_subdirs(dep, show_hidden=show_hidden) if is_dir else None
                item = entry_to_dict(dep, is_dir, st, has_subdirs=has_sub)
                if is_dir:
                    dirs.append(item)
                else:
                    files.append(item)
    except PermissionError:
        return {"ok": False, "error": f"Accesso negato alla cartella: {target}"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    if sort_by == "mtime":
        dirs.sort(key=lambda x: x["mtime"], reverse=True)
        files.sort(key=lambda x: x["mtime"], reverse=True)
    elif sort_by == "size":
        dirs.sort(key=lambda x: x["name"].lower())
        files.sort(key=lambda x: x["size_bytes"], reverse=True)
    else:
        dirs.sort(key=lambda x: x["name"].lower())
        files.sort(key=lambda x: x["name"].lower())

    parent_dir = str(target.parent) if target.parent != target else ""
    return {
        "ok": True,
        "dir": str(target),
        "parent_dir": parent_dir,
        "breadcrumbs": build_breadcrumbs(target),
        "items": (dirs + files)[:400],
        "total_count": len(dirs) + len(files),
    }


def action_recent(args: Dict[str, Any]) -> Dict[str, Any]:
    limit = max(5, min(int(args.get("limit") or 40), 100))
    items: List[Dict[str, Any]] = []
    seen = set()

    # 1. Recent downloads
    try:
        dls = list_recent_downloads(limit=limit)
    except Exception:
        dls = []
    for dl in dls:
        p = Path(dl["path"])
        key = str(p).lower()
        if key in seen or not p.is_file():
            continue
        if p.name.startswith(".") or p.name.lower() in SKIP_NAMES or p.suffix.lower() == ".bak":
            continue
        seen.add(key)
        try:
            items.append(entry_to_dict(p, False, p.stat(), parent_label="Download"))
        except OSError:
            continue

    # 2. Recently modified files in Documenti Lavoro (depth <= 2)
    try:
        work_dir = get_work_dir(engine_root=REPO_ROOT)
        if work_dir and work_dir.is_dir():
            for cur_root, dirnames, filenames in os.walk(work_dir):
                cur_p = Path(cur_root)
                rel_parts = cur_p.relative_to(work_dir).parts
                dirnames[:] = [
                    d for d in dirnames
                    if not d.startswith(".")
                    and d.lower() not in {"node_modules", "__pycache__", ".git"}
                    and d.lower() not in SKIP_NAMES
                ]
                if len(rel_parts) >= 2:
                    dirnames[:] = []
                parent_lbl = "Documenti Lavoro" if not rel_parts else f"Documenti Lavoro / {' / '.join(rel_parts)}"
                for fn in filenames:
                    if fn.startswith(".") or fn.lower() in SKIP_NAMES or fn.lower().endswith(".bak"):
                        continue
                    fp = cur_p / fn
                    key = str(fp).lower()
                    if key in seen:
                        continue
                    try:
                        st = fp.stat()
                        seen.add(key)
                        items.append(entry_to_dict(fp, False, st, parent_label=parent_lbl))
                    except OSError:
                        continue
    except Exception:
        pass

    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {"ok": True, "items": items[:limit], "total_count": len(items)}


def action_search(args: Dict[str, Any]) -> Dict[str, Any]:
    query = str(args.get("query") or "").strip()
    base_dir = str(args.get("dir") or "").strip()
    all_roots = bool(args.get("all_roots", True))
    limit = max(5, min(int(args.get("limit") or 50), 100))
    if not query:
        return {"ok": True, "query": "", "items": [], "total_count": 0}

    q_low = query.lower()
    results: List[Dict[str, Any]] = []
    seen = set()

    search_roots: List[tuple[Path, str]] = []
    seen_roots = set()
    if base_dir and Path(base_dir).is_dir():
        bp = Path(base_dir).resolve()
        seen_roots.add(str(bp).lower())
        search_roots.append((bp, bp.name or str(bp)))
    if all_roots or not search_roots:
        for r in get_roots():
            rp = Path(r["path"])
            if rp.is_dir():
                rk = str(rp).lower()
                if rk not in seen_roots:
                    seen_roots.add(rk)
                    search_roots.append((rp, r["label"]))

    # 1. Fast filename match across selected/all roots (depth <= 2)
    for root_p, root_lbl in search_roots:
        for cur_root, dirnames, filenames in os.walk(root_p):
            cur_p = Path(cur_root)
            rel_parts = cur_p.relative_to(root_p).parts
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".")
                and d.lower() not in {"node_modules", "__pycache__", ".git"}
                and d.lower() not in SKIP_NAMES
            ]
            if len(rel_parts) >= 2:
                dirnames[:] = []
            parent_lbl = root_lbl if not rel_parts else f"{root_lbl} / {' / '.join(rel_parts)}"
            for fn in filenames:
                if q_low in fn.lower():
                    fp = cur_p / fn
                    key = str(fp).lower()
                    if key not in seen:
                        try:
                            item = entry_to_dict(fp, False, fp.stat(), parent_label=parent_lbl)
                            item["match_source"] = "nome"
                            seen.add(key)
                            results.append(item)
                        except OSError:
                            pass
                if len(results) >= limit:
                    break
            if len(results) >= limit:
                break
        if len(results) >= limit:
            break

    # 2. FTS5 search via nas_search.py (if index exists)
    try:
        from tools.nas_search import resolve_default_index_db, search_fts5

        db_path = resolve_default_index_db(read_only=True)
        if db_path.is_file():
            fts_hits = search_fts5(query, db_path=db_path, limit=limit)
            for hit in fts_hits:
                raw_p = hit.get("path") or hit.get("full_path") or ""
                if not raw_p:
                    continue
                fp = Path(raw_p)
                key = str(fp).lower()
                if key in seen or not fp.is_file():
                    continue
                try:
                    item = entry_to_dict(fp, False, fp.stat(), parent_label=fp.parent.name)
                    item["snippet"] = str(hit.get("snippet") or "")[:180]
                    item["match_source"] = "contenuto"
                    seen.add(key)
                    results.append(item)
                except OSError:
                    continue
    except Exception:
        pass

    return {"ok": True, "query": query, "items": results[:limit], "total_count": len(results)}


def _copy_to_windows_clipboard(text: str) -> bool:
    if not text:
        return False
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
            input=text,
            text=True,
            encoding="utf-8",
            timeout=4,
            capture_output=True,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        return proc.returncode == 0
    except Exception:
        return False


def action_inject_chat(args: Dict[str, Any]) -> Dict[str, Any]:
    raw_paths = args.get("paths") or []
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    paths = [str(p).strip() for p in raw_paths if str(p).strip()]
    if not paths:
        return {"ok": False, "error": "Nessun percorso selezionato.", "formatted": ""}
    formatted = format_paths_for_chat(paths)
    try:
        res = inject_paths(paths, explorer_selection=False, allow_autostart=False)
    except Exception as exc:
        res = {"ok": False, "error": str(exc), "paths": paths, "count": len(paths), "mode": "error"}
    res["formatted"] = formatted
    if not res.get("ok"):
        if _copy_to_windows_clipboard(formatted):
            return {
                "ok": True,
                "mode": "clipboard",
                "paths": paths,
                "count": len(paths),
                "formatted": formatted,
                "message": "Percorso copiato negli appunti — premi Ctrl+V in chat",
            }
    return res


ACTIONS = {
    "roots": action_roots,
    "list": action_list,
    "recent": action_recent,
    "search": action_search,
    "inject_chat": action_inject_chat,
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ACTIONS:
        print(json.dumps({"ok": False, "error": "Azione non valida."}, ensure_ascii=False))
        return 1
    action = sys.argv[1]
    raw_in = sys.stdin.read()
    try:
        args = json.loads(raw_in) if raw_in.strip() else {}
    except Exception:
        args = {}
    if not isinstance(args, dict):
        args = {}

    try:
        out = ACTIONS[action](args)
    except Exception as exc:
        out = {"ok": False, "error": str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
