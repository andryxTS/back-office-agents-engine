#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/active_context.py
-----------------------
Sensore passivo deterministico e zero-screenshot per risolvere riferimenti impliciti
dell'utente ("questo file", "il documento aperto", "questa cartella", "l'ultimo PDF scaricato").

Fonti consultate (~50-150ms):
1. ahk_suite/dock_state.json (ultima finestra di lavoro affiancata ad Antigravity)
2. Sidecar :3016 (/api/active-context)
3. Documenti Office aperti (Word, Excel, PowerPoint via COM)
4. Finestre Esplora Risorse aperte e file selezionati (Shell.Application COM)
5. Ultimi file in Download reali (da registro Windows) e %APPDATA%/Microsoft/Windows/Recent
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parent.parent


def get_downloads_dir() -> Path:
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            if val:
                expanded = os.path.expandvars(str(val))
                p = Path(expanded)
                if p.is_dir():
                    return p
    except Exception:
        pass
    return Path.home() / "Downloads"


def read_dock_state() -> Dict[str, Any]:
    state_path = REPO_ROOT / "ahk_suite" / "dock_state.json"
    if not state_path.is_file():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return {
            "enabled": data.get("enabled"),
            "effective_state": data.get("effective_state"),
            "last_work_hwnd": data.get("last_work_hwnd", 0),
            "last_work_exe": data.get("last_work_exe", ""),
            "last_work_title": data.get("last_work_title", ""),
            "updated_at": data.get("updated_at", ""),
        }
    except Exception:
        return {}


def query_sidecar_3016(
    timeout_sec: float = 1.5,
    conversation_id: Optional[str] = None,
    base_url: str = "http://127.0.0.1:3016",
) -> Dict[str, Any]:
    url = f"{base_url.rstrip('/')}/api/active-context"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status != 200:
                return {"online": False}
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            ac = data.get("activeClient") or {}
            lad = data.get("lastActiveDocument") or {}
            now_ms = int(time.time() * 1000)

            active_client_obj = None
            scope = None
            preview_scope_hint = None
            if ac:
                last_real_ts = max(
                    int(ac.get("lastInteractionAt") or 0),
                    int(ac.get("lastFocusedAt") or 0),
                    int(ac.get("firstConnectedAt") or 0),
                    int(ac.get("connectedAt") or 0),
                )
                last_activity_age_sec = (
                    round(max(0.0, (now_ms - last_real_ts) / 1000.0), 1)
                    if last_real_ts > 0
                    else None
                )
                owner_conv = ac.get("ownerConversationId") or None
                in_current_chat: Optional[bool] = None
                if conversation_id:
                    if owner_conv == conversation_id:
                        in_current_chat = True
                        scope = "current_chat"
                        preview_scope_hint = "Documento aperto nella Finestra di anteprima di questa chat."
                    elif owner_conv and owner_conv != conversation_id:
                        in_current_chat = False
                        scope = "other_chat_or_window"
                        preview_scope_hint = (
                            "ATTENZIONE: questo documento risulta aperto nella Finestra di anteprima "
                            "di un'altra chat/finestra recente (non risulta attivo in questa chat). "
                            "Comunicalo chiaramente come 'aperto nell'anteprima di un'altra chat o finestra recente', "
                            "NON come aperto nella chat corrente."
                        )
                    elif not ac.get("focused") and last_activity_age_sec is not None and last_activity_age_sec > 20.0:
                        in_current_chat = False
                        scope = "other_chat_or_window"
                        preview_scope_hint = (
                            f"ATTENZIONE: questo documento e' stato aperto in un'altra finestra/chat "
                            f"circa {int(last_activity_age_sec)}s fa senza attivita' recente in questa chat. "
                            "Comunicalo come 'aperto nell'anteprima di un'altra chat o finestra recente', "
                            "NON come aperto nella chat corrente."
                        )
                    else:
                        in_current_chat = None
                        scope = "global_recent"
                        preview_scope_hint = (
                            "Documento aperto di recente nella Finestra di anteprima "
                            "(verifica se appartiene a questa chat o a un'altra finestra)."
                        )
                else:
                    if owner_conv or (
                        not ac.get("focused")
                        and last_activity_age_sec is not None
                        and last_activity_age_sec > 20.0
                    ):
                        scope = "global_unverified_chat"
                        age_note = (
                            f" (ultima attivita' reale ~{int(last_activity_age_sec)}s fa)"
                            if last_activity_age_sec is not None
                            else ""
                        )
                        preview_scope_hint = (
                            f"NOTA: questa verifica e' globale su tutte le chat/finestre{age_note}. "
                            "Se in questa chat NON hai ricevuto [BACKOFFICE_ACTIVE_PREVIEW], "
                            "il pannello di anteprima di questa chat e' chiuso e questo documento "
                            "e' aperto nell'anteprima di un'altra chat o finestra recente: "
                            "comunicalo come tale e NON come aperto nella chat corrente."
                        )
                    else:
                        scope = "global_recent"
                        preview_scope_hint = (
                            "NOTA: verifica globale su tutte le chat/finestre; se in questa chat "
                            "NON hai ricevuto [BACKOFFICE_ACTIVE_PREVIEW], precisa che risulta aperto "
                            "nell'anteprima di un'altra chat/finestra recente."
                        )

                active_client_obj = {
                    "view": ac.get("view"),
                    "full_path": ac.get("fullPath"),
                    "resolved_path": ac.get("resolvedPath"),
                    "file": ac.get("file"),
                    "title": ac.get("title"),
                    "is_cloud": bool(ac.get("isCloud")),
                    "doc_id": ac.get("docId"),
                    "sheet_id": ac.get("sheetId"),
                    "left": ac.get("left"),
                    "right": ac.get("right"),
                    "visible": bool(ac.get("visible")),
                    "focused": bool(ac.get("focused")),
                    "is_dirty": bool(ac.get("isDirty")),
                    "has_draft": bool(ac.get("hasDraft")),
                    "draft_pending_sync": ac.get("draftPendingSync"),
                    "draft_path": ac.get("draftPath"),
                    "working_path": ac.get("workingPath"),
                    "mirror_path": (ac.get("mirror") or {}).get("mirrorPath") if isinstance(ac.get("mirror"), dict) else None,
                    "draft_updated_at": ac.get("draftUpdatedAt"),
                    "draft_revision": ac.get("draftRevision", 0),
                    "editor_state": ac.get("editorState"),
                    "last_quoted_selection": ac.get("lastQuotedSelection"),
                    "owner_conversation_id": owner_conv,
                    "via_bridge": bool(ac.get("viaBridge")),
                    "is_direct_agy_browser": bool(ac.get("isDirectAgyBrowser")),
                    "background_idle": bool(ac.get("backgroundIdle")),
                    "last_activity_age_sec": last_activity_age_sec,
                    "in_current_chat": in_current_chat,
                }
            elif lad:
                lad_owner = lad.get("ownerConversationId") or None
                if conversation_id and lad_owner and lad_owner != conversation_id:
                    scope = "other_chat_or_window"
                    preview_scope_hint = (
                        "ATTENZIONE: questo documento risulta nell'anteprima recente di un'altra chat/finestra. "
                        "Comunicalo come 'aperto di recente nell'anteprima di un'altra chat o finestra', "
                        "NON come aperto nella chat corrente."
                    )
                else:
                    scope = "recent_handoff"
                    preview_scope_hint = (
                        "NOTA: nessun pannello attualmente aperto; questo e' l'ultimo documento "
                        "aperto di recente nella Finestra di anteprima."
                    )

            return {
                "online": True,
                "is_open": bool(data.get("isOpen")),
                "scope": scope,
                "preview_scope_hint": preview_scope_hint,
                "active_client": active_client_obj,
                "last_active_document": {
                    "view": lad.get("view"),
                    "full_path": lad.get("fullPath"),
                    "resolved_path": lad.get("resolvedPath"),
                    "file": lad.get("file"),
                    "title": lad.get("title"),
                    "is_cloud": bool(lad.get("isCloud")),
                    "doc_id": lad.get("docId"),
                    "sheet_id": lad.get("sheetId"),
                    "left": lad.get("left"),
                    "right": lad.get("right"),
                    "is_dirty": bool(lad.get("isDirty")),
                    "has_draft": bool(lad.get("hasDraft")),
                    "draft_path": lad.get("draftPath"),
                    "working_path": lad.get("workingPath"),
                    "mirror_path": (lad.get("mirror") or {}).get("mirrorPath") if isinstance(lad.get("mirror"), dict) else None,
                    "draft_updated_at": lad.get("draftUpdatedAt"),
                    "draft_revision": lad.get("draftRevision", 0),
                    "editor_state": lad.get("editorState"),
                    "last_quoted_selection": lad.get("lastQuotedSelection"),
                    "owner_conversation_id": lad.get("ownerConversationId") or None,
                    "age_ms": lad.get("ageMs"),
                }
                if lad
                else None,
            }
    except Exception:
        return {"online": False, "is_open": False, "scope": None, "preview_scope_hint": None, "active_client": None, "last_active_document": None}


def ensure_sidecar_draft(file_path: Optional[str] = None, timeout_sec: float = 4.0) -> Dict[str, Any]:
    """Chiede al sidecar :3016 di fare flush e restituire il workingPath della bozza attiva (.draft.docx)."""
    url = "http://127.0.0.1:3016/api/draft/ensure"
    body_obj: Dict[str, Any] = {"flush": True, "createIfMissing": True}
    if file_path:
        body_obj["file"] = file_path
    body_bytes = json.dumps(body_obj).encode("utf-8")
    try:
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def query_com_office_and_explorer() -> Dict[str, Any]:
    """Query active Word/Excel/PowerPoint docs + Explorer folders/selections via COM."""
    office_docs: List[Dict[str, str]] = []
    explorer_windows: List[Dict[str, Any]] = []

    # Fast path: pywin32 if available
    try:
        import win32com.client  # type: ignore

        for app_name, prog_id, prop_name in (
            ("word", "Word.Application", "ActiveDocument"),
            ("excel", "Excel.Application", "ActiveWorkbook"),
            ("powerpoint", "PowerPoint.Application", "ActivePresentation"),
        ):
            try:
                app = win32com.client.GetActiveObject(prog_id)
                doc = getattr(app, prop_name, None)
                if doc is not None:
                    full_name = str(getattr(doc, "FullName", "") or "")
                    if full_name:
                        office_docs.append({"app": app_name, "path": full_name})
            except Exception:
                pass

        try:
            shell = win32com.client.Dispatch("Shell.Application")
            for w in shell.Windows():
                try:
                    doc = w.Document
                    folder_path = str(doc.Folder.Self.Path)
                    sel_items = []
                    for item in doc.SelectedItems():
                        p = str(item.Path)
                        if p:
                            sel_items.append(p)
                    explorer_windows.append(
                        {
                            "hwnd": int(w.HWND),
                            "folder_path": folder_path,
                            "selected_items": sel_items,
                        }
                    )
                except Exception:
                    continue
        except Exception:
            pass

        return {"office_documents": office_docs, "explorer_windows": explorer_windows, "source": "pywin32"}
    except ImportError:
        pass

    # Fallback: single fast PowerShell COM probe (timeout 3s)
    ps_script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$office = @()
foreach ($spec in @(
    @{ app='word'; prog='Word.Application'; prop='ActiveDocument' },
    @{ app='excel'; prog='Excel.Application'; prop='ActiveWorkbook' },
    @{ app='powerpoint'; prog='PowerPoint.Application'; prop='ActivePresentation' }
)) {
    try {
        $obj = [Runtime.InteropServices.Marshal]::GetActiveObject($spec.prog)
        if ($obj) {
            $doc = $obj.($spec.prop)
            if ($doc -and $doc.FullName) {
                $office += @{ app = $spec.app; path = [string]$doc.FullName }
            }
        }
    } catch {}
}
$explorer = @()
try {
    $shell = New-Object -ComObject Shell.Application
    foreach ($w in $shell.Windows()) {
        try {
            $fp = [string]$w.Document.Folder.Self.Path
            if ($fp) {
                $sel = @()
                foreach ($it in $w.Document.SelectedItems()) {
                    if ($it.Path) { $sel += [string]$it.Path }
                }
                $explorer += @{ hwnd = [int64]$w.HWND; folder_path = $fp; selected_items = $sel }
            }
        } catch {}
    }
} catch {}
@{ office_documents = $office; explorer_windows = $explorer } | ConvertTo-Json -Depth 4 -Compress
"""
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=3.0,
            creationflags=0x08000000,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout.strip())
            od = parsed.get("office_documents") or []
            ew = parsed.get("explorer_windows") or []
            if isinstance(od, dict):
                od = [od]
            if isinstance(ew, dict):
                ew = [ew]
            return {"office_documents": od, "explorer_windows": ew, "source": "powershell_com"}
    except Exception:
        pass

    return {"office_documents": [], "explorer_windows": [], "source": "unavailable"}


def list_recent_downloads(limit: int = 8) -> List[Dict[str, Any]]:
    dl_dir = get_downloads_dir()
    if not dl_dir.is_dir():
        return []
    entries: List[Dict[str, Any]] = []
    try:
        with os.scandir(dl_dir) as it:
            for de in it:
                if de.name.startswith(".") or de.name.lower() in ("desktop.ini", "thumbs.db"):
                    continue
                if de.name.lower().endswith((".tmp", ".crdownload", ".part")):
                    continue
                try:
                    st = de.stat()
                    if not de.is_file():
                        continue
                    entries.append(
                        {
                            "name": de.name,
                            "path": str(Path(de.path)),
                            "size_bytes": st.st_size,
                            "mtime": st.st_mtime,
                            "mtime_iso": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                        }
                    )
                except OSError:
                    continue
    except OSError:
        return []

    entries.sort(key=lambda x: x["mtime"], reverse=True)
    return entries[:limit]


def build_suggested_active_files(
    dock: Dict[str, Any],
    sidecar: Dict[str, Any],
    office_docs: List[Dict[str, str]],
    explorer_windows: List[Dict[str, Any]],
    recent_downloads: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    suggestions: List[Dict[str, str]] = []
    seen = set()

    def add(path: Optional[str], reason: str) -> None:
        if not path:
            return
        key = path.lower()
        if key in seen:
            return
        seen.add(key)
        suggestions.append({"path": path, "reason": reason})

    # 1. Sidecar :3016 visible document (with recent handoff fallback during remount)
    ac = sidecar.get("active_client") if isinstance(sidecar, dict) else None
    added_sidecar_doc = False
    if ac and ac.get("visible") and ac.get("view") not in (None, "", "launcher"):
        canonical_path = ac.get("full_path") or ac.get("resolved_path")
        working_path = ac.get("working_path")
        reason_prefix = "sidecar_3016_other_chat" if sidecar.get("scope") == "other_chat_or_window" else "sidecar_3016"
        add(canonical_path, f"{reason_prefix}:{ac.get('view')}")
        if canonical_path:
            added_sidecar_doc = True
        if working_path and canonical_path and working_path != canonical_path and suggestions:
            suggestions[-1]["working_path"] = working_path
            suggestions[-1]["has_draft"] = bool(ac.get("has_draft"))

    if not added_sidecar_doc and isinstance(sidecar, dict):
        if not ac or not ac.get("visible") or ac.get("view") != "launcher":
            lad = sidecar.get("last_active_document")
            if lad and lad.get("view") not in (None, "", "launcher"):
                canonical_path = lad.get("full_path") or lad.get("resolved_path")
                working_path = lad.get("working_path")
                add(canonical_path, f"sidecar_3016_recent:{lad.get('view')}")
                if working_path and canonical_path and working_path != canonical_path and suggestions:
                    suggestions[-1]["working_path"] = working_path
                    suggestions[-1]["has_draft"] = bool(lad.get("has_draft"))

    # 2. Office document matching last_work_exe
    last_exe = str(dock.get("last_work_exe") or "").lower()
    for doc in office_docs:
        app = str(doc.get("app") or "").lower()
        if (app == "word" and "winword" in last_exe) or (app == "excel" and "excel" in last_exe) or (app == "powerpoint" and "powerpnt" in last_exe):
            add(doc.get("path"), f"office_foreground:{app}")

    # 3. Any other open Office documents
    for doc in office_docs:
        add(doc.get("path"), f"office_open:{doc.get('app')}")

    # 4. Selected items in Explorer (preferring last_work_hwnd)
    last_hwnd = dock.get("last_work_hwnd") or 0
    ordered_explorer = sorted(
        explorer_windows,
        key=lambda w: (0 if w.get("hwnd") == last_hwnd else 1),
    )
    for ew in ordered_explorer:
        for sel in ew.get("selected_items") or []:
            add(sel, "explorer_selected")
    if ordered_explorer and ordered_explorer[0].get("folder_path"):
        add(ordered_explorer[0]["folder_path"], "explorer_active_folder")

    # 5. Latest downloads
    for dl in recent_downloads[:3]:
        add(dl.get("path"), "recent_download")

    return suggestions


def collect_active_context(
    recent_limit: int = 8,
    sidecar_only: bool = False,
    conversation_id: Optional[str] = None,
    sidecar_base_url: str = "http://127.0.0.1:3016",
) -> Dict[str, Any]:
    dock = {} if sidecar_only else read_dock_state()
    sidecar = query_sidecar_3016(conversation_id=conversation_id, base_url=sidecar_base_url)
    if sidecar_only:
        office_docs: List[Dict[str, str]] = []
        explorer_windows: List[Dict[str, Any]] = []
        downloads: List[Dict[str, Any]] = []
    else:
        com_data = query_com_office_and_explorer()
        office_docs = com_data.get("office_documents", [])
        explorer_windows = com_data.get("explorer_windows", [])
        downloads = list_recent_downloads(limit=recent_limit)

    suggestions = build_suggested_active_files(
        dock=dock,
        sidecar=sidecar,
        office_docs=office_docs,
        explorer_windows=explorer_windows,
        recent_downloads=downloads,
    )

    result: Dict[str, Any] = {
        "ok": True,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "dock_last_window": dock,
        "sidecar_3016": sidecar,
        "office_documents": office_docs,
        "explorer_windows": explorer_windows,
        "recent_downloads": downloads,
        "suggested_active_files": suggestions,
    }
    if sidecar.get("preview_scope_hint"):
        result["sidecar_hint"] = sidecar.get("preview_scope_hint")
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Rileva il contesto attivo locale (documenti aperti, Explorer, :3016, Download).")
    parser.add_argument("--json", action="store_true", help="Stampa output JSON.")
    parser.add_argument("--recent-limit", type=int, default=8, help="Numero massimo di download recenti.")
    parser.add_argument("--flush-draft", "--ensure-draft", dest="flush_draft", action="store_true", help="Chiede a :3016 il flush immediato della bozza Word attiva e restituisce working_path.")
    parser.add_argument("--sidecar-only", action="store_true", help="Interroga solo :3016 saltando probe COM/Download (~80ms).")
    parser.add_argument("--full", action="store_true", help="Forza scansione completa (COM + Download) anche con --flush-draft.")
    parser.add_argument("--conversation-id", default=None, help="ID della chat corrente per distinguere i pannelli di altre chat/finestre.")
    args = parser.parse_args(argv)

    draft_ensure = None
    if args.flush_draft:
        draft_ensure = ensure_sidecar_draft()

    use_sidecar_only = bool(args.sidecar_only or (args.flush_draft and not args.full))
    data = collect_active_context(
        recent_limit=max(1, min(args.recent_limit, 30)),
        sidecar_only=use_sidecar_only,
        conversation_id=args.conversation_id,
    )
    if draft_ensure is not None:
        data["draft_ensure"] = draft_ensure

    if isinstance(draft_ensure, dict) and draft_ensure.get("ok"):
        data["file_path"] = draft_ensure.get("targetPath")
        data["working_path"] = draft_ensure.get("workingPath")
        data["mirror_path"] = draft_ensure.get("mirrorPath")
    else:
        sc = data.get("sidecar_3016") if isinstance(data.get("sidecar_3016"), dict) else {}
        ac = sc.get("active_client") if isinstance(sc.get("active_client"), dict) else None
        lad = sc.get("last_active_document") if isinstance(sc.get("last_active_document"), dict) else None
        chosen = None
        if ac and ac.get("visible") and str(ac.get("view") or "").lower() not in ("", "launcher", "home"):
            chosen = ac
        elif lad and str(lad.get("view") or "").lower() not in ("", "launcher", "home"):
            chosen = lad
        if chosen:
            fp = chosen.get("full_path") or chosen.get("resolved_path")
            wp = chosen.get("working_path") or fp
            data["file_path"] = fp
            data["working_path"] = wp
            data["mirror_path"] = chosen.get("mirror_path")
        else:
            data["file_path"] = None
            data["working_path"] = None
            data["mirror_path"] = None

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print("Contesto attivo rilevato:")
        if data.get("sidecar_hint"):
            print(f"Nota: {data['sidecar_hint']}")
        for s in data["suggested_active_files"]:
            extra = f" [bozza: {s['working_path']}]" if s.get("working_path") else ""
            print(f" - [{s['reason']}] {s['path']}{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
