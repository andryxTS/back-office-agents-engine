#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
.agents/hooks/sidecar_context_hook.py
-------------------------------------
PreInvocation lifecycle hook per Antigravity 2.0.
Interroga rapidamente http://127.0.0.1:3016/api/active-context (timeout 350ms,
stdlib only, fail-open) e, quando c'e un documento aperto nella Finestra di
anteprima (o in handoff recente durante il remount Nuova Chat -> Conversazione),
inietta un `systemMessage` sintetico e deduplicato cosi l'agente conosce subito
il file attivo senza dover chiedere "quale documento modificare?".
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

HOOKS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = HOOKS_DIR.parents[1]
for _p in (str(ENGINE_ROOT), str(HOOKS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_SIDECAR_URL = "http://127.0.0.1:3016"
HTTP_TIMEOUT_SEC = 0.35
IGNORED_VIEWS = {"", "launcher", "home"}


def _emit(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _resolve_state_path(artifact_dir: str, transcript_path: str) -> Optional[Path]:
    if artifact_dir:
        return Path(artifact_dir) / "scratch" / ".sidecar_context_hook_state.json"
    if transcript_path:
        return Path(transcript_path).parent / ".sidecar_context_hook_state.json"
    return None


def _load_state(state_path: Optional[Path]) -> Dict[str, Any]:
    state: Dict[str, Any] = {
        "last_doc_key": None,
        "last_user_dirty": False,
        "last_sel_text": "",
        "last_mirror_sel_range": "",
        "last_cursor_key": "",
        "last_sheet_key": "",
        "last_draft_rev": 0,
        "last_media_step_index": -1,
        "seen_uploads": [],
        "skip_service_chat": None,
    }
    if not state_path or not state_path.is_file():
        return state
    try:
        parsed = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            state.update(parsed)
    except Exception:
        pass
    return state


def _save_state(state_path: Optional[Path], state: Dict[str, Any]) -> None:
    if not state_path:
        return
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(state, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def _is_service_or_subagent(conv_id: str, transcript_path: str) -> bool:
    try:
        import context_guard  # type: ignore

        return bool(context_guard.is_service_or_subagent(conv_id, transcript_path))
    except Exception:
        return False


def _resolve_chat_started_at_ms(transcript_path: str, state: Dict[str, Any]) -> Tuple[int, bool]:
    cached = state.get("chat_created_at_ms")
    if isinstance(cached, int) and cached > 0:
        return cached, False

    if transcript_path:
        p = Path(transcript_path)
        if p.is_file():
            try:
                with p.open("r", encoding="utf-8", errors="replace") as f:
                    first_line = f.readline(4096).strip()
                if first_line.startswith("{"):
                    obj = json.loads(first_line)
                    raw_ts = str(obj.get("created_at") or "").strip() if isinstance(obj, dict) else ""
                    if raw_ts:
                        iso = raw_ts[:-1] + "+00:00" if raw_ts.endswith("Z") else raw_ts
                        ts_ms = int(datetime.fromisoformat(iso).timestamp() * 1000)
                        if ts_ms > 0:
                            state["chat_created_at_ms"] = ts_ms
                            return ts_ms, True
            except Exception:
                pass

    now_ms = int(time.time() * 1000)
    state["chat_created_at_ms"] = now_ms
    return now_ms, True


def _fetch_active_context(
    base_url: str,
    timeout_sec: float = HTTP_TIMEOUT_SEC,
    conversation_id: str = "",
    claim: bool = True,
    chat_started_at_ms: int = 0,
) -> Optional[Dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/api/active-context"
    if conversation_id:
        params: Dict[str, str] = {
            "conversationId": conversation_id,
            "claim": "1" if claim else "0",
        }
        if chat_started_at_ms > 0:
            params["chatStartedAt"] = str(chat_started_at_ms)
        qs = urllib.parse.urlencode(params)
        url = f"{url}?{qs}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def _ensure_text_draft(
    base_url: str,
    file_path: str,
    timeout_sec: float = 0.85,
) -> Optional[Dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/api/draft/ensure"
    body = json.dumps({
        "file": file_path,
        "flush": True,
        "createIfMissing": True,
    }).encode("utf-8")
    try:
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def _select_preview_target(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    ac = data.get("activeClient")
    if isinstance(ac, dict) and ac.get("visible") and str(ac.get("view") or "").strip().lower() not in IGNORED_VIEWS:
        return ac, "live"

    # Se il launcher e' attivamente visibile e in primo piano, non sovrascrivere con la sessione precedente
    if isinstance(ac, dict) and ac.get("visible") and str(ac.get("view") or "").strip().lower() in ("launcher", "home"):
        return None, ""

    lad = data.get("lastActiveDocument")
    if isinstance(lad, dict) and str(lad.get("view") or "").strip().lower() not in IGNORED_VIEWS:
        return lad, "recent"

    pn = data.get("pendingNavigate")
    if isinstance(pn, dict) and not pn.get("launcher"):
        pn_view = str(pn.get("view") or "").strip().lower()
        if pn_view not in ("launcher", "home") and (pn.get("path") or pn.get("left") or pn.get("docId") or pn.get("sheetId")):
            return pn, "pending"

    return None, ""


def _build_doc_key(target: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "view": str(target.get("view") or "").strip().lower(),
        "path": str(target.get("fullPath") or target.get("resolvedPath") or target.get("path") or target.get("file") or ""),
        "left": str(target.get("left") or ""),
        "right": str(target.get("right") or ""),
        "doc_id": str(target.get("docId") or target.get("gdoc") or ""),
        "sheet_id": str(target.get("sheetId") or target.get("gsheet") or ""),
    }


def _extract_delta_state(target: Dict[str, Any]) -> Tuple[bool, str, str, Dict[str, Any]]:
    view = str(target.get("view") or "").strip().lower()
    is_cloud = bool(target.get("isCloud") or view in ("gdoc", "gsheet"))
    client_dirty = bool(target.get("clientDirty")) if "clientDirty" in target else bool(target.get("isDirty"))
    draft_updated_by = str(target.get("draftUpdatedBy") or "").strip().lower()
    user_dirty = view in ("docx", "excel", "gsheet", "text") and client_dirty and draft_updated_by != "agent"
    ed = target.get("editorState") if isinstance(target.get("editorState"), dict) else {}
    sel = ed.get("selection") if isinstance(ed.get("selection"), dict) else {}
    sel_text = str(sel.get("text") or "").strip()
    sel_norm = sel_text[:120]
    return user_dirty, sel_text, sel_norm, sel


def _extract_cursor_state(target: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    ed = target.get("editorState") if isinstance(target.get("editorState"), dict) else {}
    cur = ed.get("cursor") if isinstance(ed.get("cursor"), dict) else {}
    if not cur or cur.get("hasCursor") is not True:
        return False, "", {}
    has_payload = any(
        bool(str(cur.get(k) or "").strip())
        for k in ("blockText", "beforeCaret", "afterCaret", "wordAtCaret", "heading")
    )
    if not has_payload:
        return False, "", {}
    mirror = target.get("mirror") if isinstance(target.get("mirror"), dict) else {}
    cr = mirror.get("cursorRange") if isinstance(mirror.get("cursorRange"), dict) else {}
    tc = cur.get("tableCell") if isinstance(cur.get("tableCell"), dict) else {}
    tc_key = f"{tc.get('tableIndex')},{tc.get('row')},{tc.get('col')}" if tc else ""
    key = "|".join([
        str(cur.get("blockIndex")),
        str(cur.get("offsetInBlock")),
        str(cur.get("beforeCaret") or "")[-40:],
        str(cur.get("afterCaret") or "")[:40],
        str(cur.get("wordAtCaret") or ""),
        tc_key,
        str(cr.get("line") or ""),
    ])
    return True, key, cur


def _format_cursor_summary(cur: Dict[str, Any]) -> str:
    meta_parts = []
    if cur.get("heading"):
        meta_parts.append(f"sezione={cur.get('heading')}")
    if cur.get("page"):
        meta_parts.append(f"pag={cur.get('page')}")
    if cur.get("inTable") and isinstance(cur.get("tableCell"), dict):
        tc = cur["tableCell"]
        t_num = int(tc.get("tableIndex") or 0) + 1
        r_num = int(tc.get("row") or 0) + 1
        c_num = int(tc.get("col") or 0) + 1
        meta_parts.append(f"tabella #{t_num} riga {r_num} col {c_num}")
    word = str(cur.get("wordAtCaret") or "").strip()
    if word:
        meta_parts.append(f"parola={word!r}")
    fmt = cur.get("format") if isinstance(cur.get("format"), dict) else None
    if fmt is not None:
        flags = []
        if fmt.get("bold"):
            flags.append("grassetto")
        if fmt.get("italic"):
            flags.append("corsivo")
        if fmt.get("underline"):
            flags.append("sottolineato")
        if fmt.get("strike"):
            flags.append("barrato")
        if fmt.get("inLink"):
            flags.append("link")
        meta_parts.append(f"stile=[{', '.join(flags) if flags else 'normale'}]")
    meta = f" ({', '.join(meta_parts)})" if meta_parts else ""

    before = " ".join(str(cur.get("beforeCaret") or "").split())[-60:]
    after = " ".join(str(cur.get("afterCaret") or "").split())[:60]
    if before or after:
        prefix = "..." if len(str(cur.get("beforeCaret") or "")) > 60 else ""
        suffix = "..." if len(str(cur.get("afterCaret") or "")) > 60 else ""
        ctx = f"{prefix}{before}|{after}{suffix}"
    else:
        ctx = " ".join(str(cur.get("blockText") or "").split())[:120]
    return f"Cursore utente posizionato{meta}: {ctx!r}"


def _extract_spreadsheet_state(target: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
    ed = target.get("editorState") if isinstance(target.get("editorState"), dict) else {}
    sp = ed.get("spreadsheet") if isinstance(ed.get("spreadsheet"), dict) else {}
    if not sp:
        return False, "", {}
    coord = str(sp.get("activeCoord") or "").strip()
    range_ref = str(sp.get("rangeRef") or "").strip()
    if not coord and not range_ref:
        return False, "", {}
    fmt = sp.get("format") if isinstance(sp.get("format"), dict) else {}
    fmt_key = f"{int(bool(fmt.get('bold')))}{int(bool(fmt.get('italic')))}{int(bool(fmt.get('underline')))}"
    key = "|".join([
        str(sp.get("sheetName") or ""),
        coord,
        range_ref,
        str(sp.get("value") or "")[:80],
        str(sp.get("formula") or "")[:80],
        fmt_key,
    ])
    return True, key, sp


def _format_spreadsheet_lines(sp: Dict[str, Any]) -> list:
    out = []
    sheet_name = str(sp.get("sheetName") or "").strip()
    sheet_gid = sp.get("sheetGid")
    used_range = str(sp.get("usedRange") or "").strip()
    sheet_count = int(sp.get("sheetCount") or 0)
    sheet_names = sp.get("sheetNames") if isinstance(sp.get("sheetNames"), list) else []
    if sheet_name:
        meta_parts = []
        if sheet_gid is not None:
            meta_parts.append(f"gid={sheet_gid}")
        if used_range:
            meta_parts.append(f"range usato={used_range}")
        if sheet_count > 1 and sheet_names:
            listed = ", ".join(str(n) for n in sheet_names[:10] if str(n).strip())
            if listed:
                meta_parts.append(f"fogli: {listed}")
        extra = f" ({', '.join(meta_parts)})" if meta_parts else ""
        out.append(f"Foglio attivo: {sheet_name!r}{extra}")

    header_range = str(sp.get("headerRange") or "").strip()
    headers = sp.get("headers") if isinstance(sp.get("headers"), list) else []
    if header_range and headers:
        h_text = " | ".join(str(h) for h in headers[:18])
        if len(h_text) > 400:
            h_text = h_text[:397] + "..."
        out.append(f"Intestazione ({header_range}): {h_text}")

    coord = str(sp.get("activeCoord") or "").strip()
    range_ref = str(sp.get("rangeRef") or coord).strip()
    is_multi = bool(sp.get("isMultiCell"))
    if is_multi and range_ref:
        r_rows = int(sp.get("rangeRows") or 1)
        r_cols = int(sp.get("rangeCols") or 1)
        out.append(f"Intervallo selezionato: {range_ref} ({r_rows}x{r_cols}, cella attiva={coord})")

    if coord:
        meta_parts = []
        col_h = str(sp.get("colHeader") or "").strip()
        row_h = str(sp.get("rowHeader") or "").strip()
        if col_h:
            meta_parts.append(f"colonna={col_h!r}")
        if row_h:
            meta_parts.append(f"riga={row_h!r}")
        meta = f" ({', '.join(meta_parts)})" if meta_parts else ""

        details = []
        val = str(sp.get("value") if sp.get("value") is not None else "")
        details.append(f"valore={val!r}" if val != "" else "vuota")
        formula = str(sp.get("formula") or "").strip()
        if formula:
            details.append(f"formula={formula!r}")
        num_fmt = str(sp.get("numFormat") or "").strip()
        if num_fmt:
            details.append(f"formato={num_fmt!r}")
        fmt = sp.get("format") if isinstance(sp.get("format"), dict) else None
        if fmt is not None:
            flags = []
            if fmt.get("bold"):
                flags.append("grassetto")
            if fmt.get("italic"):
                flags.append("corsivo")
            if fmt.get("underline"):
                flags.append("sottolineato")
            details.append(f"stile=[{', '.join(flags) if flags else 'normale'}]")
        out.append(f"Cella attiva {coord}{meta}: " + ", ".join(details))

    preview = sp.get("selectedPreview") if isinstance(sp.get("selectedPreview"), list) else []
    if is_multi and preview:
        out.append("Anteprima intervallo:")
        for row in preview[:12]:
            if isinstance(row, list):
                out.append("  " + " | ".join(str(c) for c in row[:8]))
    return out


def _format_mirror_lines(target: Dict[str, Any]) -> list:
    mirror = target.get("mirror")
    if not isinstance(mirror, dict) or not mirror.get("mirrorPath"):
        return []
    out = []
    m_path = str(mirror["mirrorPath"])
    total_lines = int(mirror.get("totalLines") or 0)
    out.append(f"Mirror HTML editabile: `{m_path}` ({total_lines} righe)")

    outline = mirror.get("outline")
    if isinstance(outline, list) and outline:
        parts = []
        used = 0
        for item in outline:
            if not isinstance(item, dict):
                continue
            s_ln = item.get("startLine")
            e_ln = item.get("endLine")
            title = str(item.get("title") or "").strip()
            if not s_ln or not e_ln or not title:
                continue
            if len(title) > 48:
                title = title[:45] + "..."
            seg = f'L{s_ln}-L{e_ln} "{title}"'
            if used + len(seg) + 3 > 1200 and parts:
                parts.append("...")
                break
            parts.append(seg)
            used += len(seg) + 3
        if parts:
            out.append("Indice sezioni (righe): " + " | ".join(parts))

    sel_range = mirror.get("selectionRange")
    cur_range = mirror.get("cursorRange")
    vp_range = mirror.get("viewportRange")
    if isinstance(sel_range, dict) and sel_range.get("startLine") and sel_range.get("endLine"):
        out.append(f"Selezione attiva nel mirror: L{sel_range['startLine']}-L{sel_range['endLine']}")
        snippet = sel_range.get("snippet")
        if isinstance(snippet, str) and snippet.strip():
            out.append("```html\n" + snippet + "\n```")
    elif isinstance(cur_range, dict) and cur_range.get("line"):
        out.append(f"Riga del cursore nel mirror: L{cur_range['line']}")
        snippet = cur_range.get("snippet")
        if isinstance(snippet, str) and snippet.strip():
            out.append("```html\n" + snippet + "\n```")
    elif isinstance(vp_range, dict) and vp_range.get("startLine") and vp_range.get("endLine"):
        out.append(f"Area visibile a schermo: ~L{vp_range['startLine']}-L{vp_range['endLine']}")

    out.append(
        "Per MODIFICHE sul documento aperto modifica direttamente il Mirror HTML con `edit_file`: "
        "se lo snippet della selezione/sezione è già qui sopra puoi chiamare `edit_file` subito senza leggere altri file o skill "
        "(altrimenti leggi solo le righe `StartLine`-`EndLine` della sezione). "
        "Mantieni `id=\"pN\"` / `id=\"tN_rR_cC\"`; inserisci `<p>`/`<tr>` senza `id` per aggiungere; elimina la riga per rimuovere. "
        "Inline supportati: `<b>`, `<i>`, `<u>`, `<s>`, `<a data-rid=\"...\">`, `<a href=\"...\">`, `<span data-c=\"#RRGGBB\">` "
        "(per formattare un link metti `<b>`/`<i>` dentro `<a>`). Il salvataggio sincronizza bozza e anteprima automaticamente."
    )
    return out


def _mirror_sel_key(target: Dict[str, Any]) -> str:
    mirror = target.get("mirror")
    if not isinstance(mirror, dict):
        return ""
    sr = mirror.get("selectionRange")
    if not isinstance(sr, dict) or not sr.get("startLine") or not sr.get("endLine"):
        return ""
    snip = str(sr.get("snippet") or "")[:80]
    return f"{sr['startLine']}-{sr['endLine']}:{snip}"


def _build_delta_message(
    target: Dict[str, Any],
    became_user_dirty: bool,
    new_selection: bool,
    new_mirror_sel: bool = False,
    new_cursor: bool = False,
    new_spreadsheet: bool = False,
) -> str:
    view = str(target.get("view") or "documento").strip().lower()
    lines = [f"[BACKOFFICE_PREVIEW_UPDATE | view={view}]"]
    if became_user_dirty:
        if view == "excel":
            lines.append(
                "Modifiche manuali non salvate in Excel Grid sul documento aperto: "
                "per modifiche standard usa direttamente `POST http://127.0.0.1:3016/api/sheet/ops` (esegue il flush automatico della bozza); "
                "per `openpyxl` esegui prima `python tools/active_context.py --json --flush-draft` e modifica ESCLUSIVAMENTE `working_path`."
            )
        elif view == "gsheet":
            lines.append(
                "Modifiche manuali non salvate su Google Sheets aperto in anteprima: "
                "usa `POST http://127.0.0.1:3016/api/sheet/ops` (esegue automaticamente il flush della bozza prima di applicare le modifiche)."
            )
        elif view == "text":
            working_path = str(target.get("workingPath") or "").strip()
            draft_rev = int(target.get("draftRevision") or 0)
            if working_path:
                lines.append(
                    f"Modifiche manuali non salvate nell'editor testo/Markdown (rev={draft_rev}): "
                    f"per rileggere il contenuto aggiornato o applicare modifiche usa ESCLUSIVAMENTE "
                    f"`read_file` / `edit_file` su `{working_path}` (MAI sul file originale su disco!)."
                )
            else:
                lines.append(
                    "Modifiche manuali non salvate nell'editor testo/Markdown: "
                    "esegui prima `python tools/active_context.py --json --flush-draft` e usa `working_path`."
                )
        else:
            lines.append(
                "Modifiche manuali non salvate nell'editor sul documento aperto: "
                "per MODIFICHE standard usa direttamente `python tools/docx_edit.py --live ...` "
                "(gestisce automaticamente flush bozza + optimistic refresh + sync OOXML); "
                "per leggere il testo modificato non salvato o per ristrutturazioni OOXML complesse esegui "
                "`python tools/active_context.py --json --flush-draft` e usa `working_path` "
                "(alias `draft_ensure.workingPath`)."
            )
    if new_selection:
        _, sel_text, _, sel = _extract_delta_state(target)
        snippet = sel_text if len(sel_text) <= 240 else (sel_text[:237] + "...")
        meta_parts = []
        if sel.get("heading"):
            meta_parts.append(f"sezione={sel.get('heading')}")
        if sel.get("page"):
            meta_parts.append(f"pag={sel.get('page')}")
        meta = f" ({', '.join(meta_parts)})" if meta_parts else ""
        lines.append(f"Selezione utente attiva{meta}: {snippet!r}")
    if new_mirror_sel:
        mirror = target.get("mirror") if isinstance(target.get("mirror"), dict) else {}
        sr = mirror.get("selectionRange") if isinstance(mirror.get("selectionRange"), dict) else {}
        if mirror.get("mirrorPath") and sr.get("startLine") and sr.get("endLine"):
            lines.append(
                f"Mirror HTML `{mirror['mirrorPath']}` — selezione attiva: L{sr['startLine']}-L{sr['endLine']}"
            )
            snip = sr.get("snippet")
            if isinstance(snip, str) and snip.strip():
                lines.append("```html\n" + snip + "\n```")
    if new_cursor and not new_selection:
        has_cursor, _, cur = _extract_cursor_state(target)
        if has_cursor:
            lines.append(_format_cursor_summary(cur))
            mirror = target.get("mirror") if isinstance(target.get("mirror"), dict) else {}
            cr = mirror.get("cursorRange") if isinstance(mirror.get("cursorRange"), dict) else {}
            if mirror.get("mirrorPath") and cr.get("line"):
                lines.append(
                    f"Mirror HTML `{mirror['mirrorPath']}` — riga del cursore: L{cr['line']}"
                )
                snip = cr.get("snippet")
                if isinstance(snip, str) and snip.strip():
                    lines.append("```html\n" + snip + "\n```")
    if new_spreadsheet:
        has_sp, _, sp = _extract_spreadsheet_state(target)
        if has_sp:
            lines.extend(_format_spreadsheet_lines(sp))
    return "\n".join(lines)


def _build_system_message(target: Dict[str, Any], source: str) -> str:
    view = str(target.get("view") or "documento").strip().lower()
    is_cloud = bool(target.get("isCloud") or view in ("gdoc", "gsheet"))
    title = str(target.get("title") or "").strip()
    doc_id = str(target.get("docId") or target.get("gdoc") or "").strip()
    sheet_id = str(target.get("sheetId") or target.get("gsheet") or "").strip()
    left = str(target.get("left") or "").strip()
    right = str(target.get("right") or "").strip()
    primary_path = str(target.get("fullPath") or target.get("resolvedPath") or target.get("path") or target.get("file") or "").strip()
    working_path = str(target.get("workingPath") or "").strip()
    is_dirty = bool(target.get("isDirty"))
    has_draft = bool(target.get("hasDraft"))

    lines = [f"[BACKOFFICE_ACTIVE_PREVIEW | source={source} | view={view}]"]
    if view == "split" or (left and right):
        lines.append(f"Confronto attivo: left={left} | right={right}")
    elif is_cloud:
        cid = doc_id or sheet_id or primary_path
        label = f"titolo={title} | " if title else ""
        lines.append(f"Documento Cloud aperto: {label}id={cid}")
    elif primary_path:
        lines.append(f"Documento aperto: {primary_path}")

    if view == "docx" and not is_cloud:
        client_dirty = bool(target.get("clientDirty")) if "clientDirty" in target else bool(target.get("isDirty"))
        draft_updated_by = str(target.get("draftUpdatedBy") or "").strip().lower()
        user_dirty = client_dirty and draft_updated_by != "agent"
        has_mirror = isinstance(target.get("mirror"), dict) and bool(target["mirror"].get("mirrorPath"))
        wp_note = f" | workingPath={working_path}" if working_path else ""
        if has_mirror:
            if user_dirty:
                lines.append(
                    f"Stato bozza: modifiche manuali non salvate nell'editor (clientDirty=True, hasDraft={has_draft}){wp_note}."
                )
                lines.append(
                    "Solo per leggere modifiche manuali appena fatte o per ristrutturazioni OOXML complesse esegui "
                    "`python tools/active_context.py --json --flush-draft` e usa `working_path` "
                    "(alias `draft_ensure.workingPath`)."
                )
            elif has_draft and draft_updated_by != "init":
                read_target = working_path or primary_path
                lines.append(f"Stato bozza: bozza aggiornata su disco (workingPath={read_target}).")
                lines.append(
                    f"Per domande o lettura leggi direttamente `{read_target}` con `read_file` "
                    "(NON eseguire `--flush-draft`)."
                )
            else:
                lines.append("Stato bozza: nessuna modifica non salvata.")
                lines.append(
                    f"Per domande o lettura leggi direttamente `{primary_path}` con `read_file` "
                    "(NON eseguire `--flush-draft`)."
                )
            lines.extend(_format_mirror_lines(target))
        else:
            if client_dirty:
                lines.append(
                    f"Stato bozza: modifiche non salvate nell'editor (clientDirty=True, hasDraft={has_draft}){wp_note}."
                )
                lines.append(
                    "Per MODIFICHE standard (formattazione, sostituzioni, paragrafi, tabelle) "
                    "usa direttamente in 1 comando `python tools/docx_edit.py --live ...` "
                    "(gestisce flush bozza + optimistic refresh + sync OOXML). "
                    "Per leggere il testo modificato non salvato o per ristrutturazioni OOXML complesse esegui "
                    "`python tools/active_context.py --json --flush-draft` e usa `working_path` "
                    "(alias `draft_ensure.workingPath`)."
                )
            elif has_draft and draft_updated_by != "init":
                read_target = working_path or primary_path
                lines.append(f"Stato bozza: bozza aggiornata su disco (workingPath={read_target}).")
                lines.append(
                    f"Per domande o lettura leggi direttamente `{read_target}` con `read_file` "
                    "(NON eseguire `--flush-draft`). Per MODIFICHE standard (formattazione, sostituzioni, paragrafi, tabelle) "
                    "usa in 1 solo comando `python tools/docx_edit.py --live ...` (optimistic refresh istantaneo); "
                    "usa `python tools/active_context.py --json --flush-draft` solo per ristrutturazioni OOXML complesse."
                )
            else:
                lines.append("Stato bozza: nessuna modifica non salvata.")
                lines.append(
                    f"Per domande o lettura leggi direttamente `{primary_path}` con `read_file` "
                    "(NON eseguire `--flush-draft`). Per MODIFICHE standard (formattazione, sostituzioni, paragrafi, tabelle) "
                    "usa in 1 solo comando `python tools/docx_edit.py --live ...` (optimistic refresh istantaneo); "
                    "usa `python tools/active_context.py --json --flush-draft` solo per ristrutturazioni OOXML complesse."
                )
    elif view == "excel" and not is_cloud:
        client_dirty = bool(target.get("clientDirty")) if "clientDirty" in target else bool(target.get("isDirty"))
        draft_updated_by = str(target.get("draftUpdatedBy") or "").strip().lower()
        draft_pending = bool(target.get("draftPendingSync"))
        user_dirty = client_dirty and draft_updated_by != "agent"
        if user_dirty or draft_pending:
            wp_note = f" (workingPath={working_path})" if working_path else ""
            lines.append(
                f"Stato bozza: modifiche manuali non salvate in Excel Grid (clientDirty={client_dirty}, hasDraft={has_draft}){wp_note}."
            )
            lines.append(
                "Prima di leggere o modificare questo foglio, esegui `python tools/active_context.py --json --flush-draft` "
                "per ottenere il `working_path` aggiornato, poi applica le modifiche `openpyxl` ESCLUSIVAMENTE su `working_path` "
                "(MAI sul file originale su disco: il salvataggio della bozza aggiorna l'anteprima in diretta con Ctrl+Z/Ctrl+S)."
            )
        elif working_path and working_path.lower() != primary_path.lower():
            lines.append(f"Bozza attiva (workingPath): `{working_path}`")
            lines.append(
                f"Questo file è APERTO nella Finestra di anteprima: per modifiche rapide (celle, formule, propagazioni, formattazione) "
                f"usa in 1 chiamata `POST http://127.0.0.1:3016/api/sheet/ops` (Safe Draft + cronologia Ctrl+Z + anteprima live); "
                f"per script `openpyxl` complessi leggi e modifica ESCLUSIVAMENTE `{working_path}` (MAI sovrascrivere il file originale su disco!)."
            )
    elif view == "gsheet" and is_cloud:
        cid = sheet_id or primary_path
        client_dirty = bool(target.get("clientDirty")) if "clientDirty" in target else bool(target.get("isDirty"))
        draft_rev = int(target.get("draftRevision") or 0)
        if client_dirty or has_draft:
            lines.append(f"Stato bozza Cloud: attiva (rev={draft_rev}, modificata={client_dirty}).")
        lines.append(
            f"Per MODIFICHE sul foglio aperto usa in 1 chiamata `POST http://127.0.0.1:3016/api/sheet/ops` "
            f"(applica le modifiche in bozza sicura con ricalcolo, cronologia Ctrl+Z e anteprima live senza toccare Google Sheets finché l'utente non preme Ctrl+S); "
            f"per ispezioni rapide usa `GET http://127.0.0.1:3016/api/sheet/inspect?sheetId={cid}`."
        )
    elif view == "text" and not is_cloud:
        client_dirty = bool(target.get("clientDirty")) if "clientDirty" in target else bool(target.get("isDirty"))
        draft_rev = int(target.get("draftRevision") or 0)
        draft_pending = bool(target.get("draftPendingSync"))
        draft_hist = target.get("draftHistory") if isinstance(target.get("draftHistory"), dict) else {}
        at_disk = draft_hist.get("atDiskState") is not False
        if working_path and working_path.lower() != primary_path.lower():
            if client_dirty or not at_disk:
                lines.append(f"Stato bozza: modifiche non salvate nell'editor (rev={draft_rev}).")
            else:
                lines.append("Stato bozza: sincronizzata con il file su disco.")
            lines.append(f"Bozza live editabile (workingPath): `{working_path}`")
            if draft_pending:
                lines.append(
                    "ATTENZIONE: flush bozza non completato in tempo; esegui prima "
                    "`python tools/active_context.py --json --flush-draft` e usa `working_path`."
                )
            lines.append(
                f"Per LEGGERE e MODIFICARE il documento aperto usa SEMPRE `read_file` / `edit_file` / `write_file` "
                f"ESCLUSIVAMENTE su `{working_path}` (MAI sul file originale su disco `{primary_path}`): "
                "contiene già le modifiche non salvate dell'utente, e ogni tua modifica aggiorna in diretta "
                "l'anteprima con supporto Undo (`Ctrl+Z`) e salvataggio definitivo (`Ctrl+S`)."
            )
        elif draft_pending:
            lines.append(
                "Stato bozza: modifiche non salvate nell'editor in attesa di flush; esegui "
                "`python tools/active_context.py --json --flush-draft` e usa `working_path`."
            )

    ed = target.get("editorState") if isinstance(target.get("editorState"), dict) else {}
    sel = ed.get("selection") if isinstance(ed.get("selection"), dict) else {}
    sel_text = str(sel.get("text") or "").strip()
    has_sp, _, sp = _extract_spreadsheet_state(target)
    if has_sp:
        lines.extend(_format_spreadsheet_lines(sp))
    elif sel_text:
        snippet = sel_text if len(sel_text) <= 240 else (sel_text[:237] + "...")
        meta_parts = []
        if sel.get("heading"):
            meta_parts.append(f"sezione={sel.get('heading')}")
        if sel.get("page"):
            meta_parts.append(f"pag={sel.get('page')}")
        meta = f" ({', '.join(meta_parts)})" if meta_parts else ""
        lines.append(f"Selezione utente attiva{meta}: {snippet!r}")
    else:
        has_cursor, _, cur = _extract_cursor_state(target)
        if has_cursor:
            lines.append(_format_cursor_summary(cur))
        else:
            vp = ed.get("viewport") if isinstance(ed.get("viewport"), dict) else {}
            if vp.get("currentPage"):
                lines.append(f"Posizione corrente: pagina {vp.get('currentPage')}")

    quoted = target.get("lastQuotedSelection") if isinstance(target.get("lastQuotedSelection"), dict) else {}
    q_text = str(quoted.get("text") or "").strip()
    if q_text:
        q_snip = q_text if len(q_text) <= 240 else (q_text[:237] + "...")
        lines.append(f"Ultima citazione inviata alla chat: {q_snip!r}")

    lines.append(
        "Istruzione: usa automaticamente questo documento se la richiesta dell'utente "
        "si riferisce implicitamente al file aperto (es. \"sostituisci...\", \"correggi...\", "
        "\"riassumi...\", \"questo documento\") senza chiedere quale file modificare. "
        "Ignora questo contesto se l'utente cita esplicitamente un altro file o un task non correlato."
    )
    return "\n".join(lines)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")

    raw_stdin = sys.stdin.read()
    if not raw_stdin.strip():
        _emit({})
        return

    payload = json.loads(raw_stdin)
    if not isinstance(payload, dict):
        _emit({})
        return

    inv_num = payload.get("invocationNum")
    if isinstance(inv_num, int) and inv_num != 0:
        _emit({})
        return

    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    transcript_path = str(payload.get("transcriptPath") or "")
    conv_id = str(payload.get("conversationId") or "")
    state_path = _resolve_state_path(artifact_dir, transcript_path)
    state = _load_state(state_path)

    if state.get("skip_service_chat") is True:
        _emit({})
        return

    state_dirty = False
    chat_started_at_ms, created_dirty = _resolve_chat_started_at_ms(transcript_path, state)
    if created_dirty:
        state_dirty = True

    base_url = os.environ.get("BACKOFFICE_SIDECAR_URL", DEFAULT_SIDECAR_URL).strip() or DEFAULT_SIDECAR_URL
    can_claim_now = state.get("skip_service_chat") is False
    data = _fetch_active_context(
        base_url,
        timeout_sec=HTTP_TIMEOUT_SEC,
        conversation_id=conv_id,
        claim=can_claim_now,
        chat_started_at_ms=chat_started_at_ms,
    )
    sidecar_online = data is not None

    new_uploads: list = []
    extract_fn = resolve_fn = format_fn = None
    try:
        from tools.resolve_uploaded_attachment import (
            extract_latest_turn_uploads as extract_fn,
            format_uploaded_attachments_block as format_fn,
            resolve_uploaded_files as resolve_fn,
        )
        new_uploads, upload_state_patch = extract_fn(transcript_path, artifact_dir, state)
        for k, v in upload_state_patch.items():
            if state.get(k) != v:
                state[k] = v
                state_dirty = True
    except Exception:
        new_uploads = []

    target, source = _select_preview_target(data) if data else (None, "")

    if isinstance(target, dict) and str(target.get("view") or "").strip().lower() == "text" and not target.get("isCloud"):
        t_primary = str(target.get("fullPath") or target.get("resolvedPath") or target.get("path") or target.get("file") or "").strip()
        if t_primary and (bool(target.get("draftPendingSync")) or not target.get("draftPath")):
            ensured = _ensure_text_draft(base_url, t_primary)
            if isinstance(ensured, dict) and ensured.get("ok"):
                if ensured.get("workingPath"):
                    target["workingPath"] = ensured["workingPath"]
                if ensured.get("draftPath"):
                    target["draftPath"] = ensured["draftPath"]
                    target["hasDraft"] = True
                target["draftPendingSync"] = False
                if "revision" in ensured:
                    target["draftRevision"] = ensured.get("revision")
                if "updatedBy" in ensured:
                    target["draftUpdatedBy"] = ensured.get("updatedBy")
                if isinstance(ensured.get("history"), dict):
                    target["draftHistory"] = ensured["history"]
                    if ensured["history"].get("atDiskState") is False:
                        target["isDirty"] = True

    if not new_uploads and not target:
        if state.get("last_doc_key") is not None or state.get("last_user_dirty") or state.get("last_sel_text") or state.get("last_cursor_key") or state.get("last_sheet_key") or state.get("last_draft_rev"):
            state["last_doc_key"] = None
            state["last_user_dirty"] = False
            state["last_sel_text"] = ""
            state["last_cursor_key"] = ""
            state["last_sheet_key"] = ""
            state["last_draft_rev"] = 0
            state_dirty = True
        if state_dirty:
            _save_state(state_path, state)
        _emit({})
        return

    if state.get("skip_service_chat") is None:
        if _is_service_or_subagent(conv_id, transcript_path):
            state["skip_service_chat"] = True
            _save_state(state_path, state)
            _emit({})
            return
        state["skip_service_chat"] = False
        state_dirty = True
        if conv_id and target:
            _fetch_active_context(
                base_url,
                timeout_sec=HTTP_TIMEOUT_SEC,
                conversation_id=conv_id,
                claim=True,
                chat_started_at_ms=chat_started_at_ms,
            )

    upload_msg = ""
    if new_uploads and resolve_fn and format_fn:
        try:
            resolved_items = resolve_fn(
                new_uploads,
                base_url=base_url,
                sidecar_online=sidecar_online,
                budget_sec=0.45,
            )
            upload_msg = format_fn(
                resolved_items,
                has_recent_preview=(source == "recent"),
            )
        except Exception:
            upload_msg = ""

    preview_msg = ""
    if not target:
        if state.get("last_doc_key") is not None or state.get("last_user_dirty") or state.get("last_sel_text") or state.get("last_cursor_key") or state.get("last_sheet_key") or state.get("last_draft_rev"):
            state["last_doc_key"] = None
            state["last_user_dirty"] = False
            state["last_sel_text"] = ""
            state["last_cursor_key"] = ""
            state["last_sheet_key"] = ""
            state["last_draft_rev"] = 0
            state_dirty = True
    else:
        doc_key = _build_doc_key(target)
        user_dirty, sel_text, sel_norm, _ = _extract_delta_state(target)
        mirror_sel_key = _mirror_sel_key(target)
        _, cursor_key, _ = _extract_cursor_state(target)
        _, sheet_key, _ = _extract_spreadsheet_state(target)
        effective_cursor_key = "" if sel_norm else cursor_key
        curr_draft_rev = int(target.get("draftRevision") or 0)

        if doc_key != state.get("last_doc_key"):
            state["last_doc_key"] = doc_key
            state["last_user_dirty"] = user_dirty
            state["last_sel_text"] = sel_norm
            state["last_mirror_sel_range"] = mirror_sel_key
            state["last_cursor_key"] = effective_cursor_key
            state["last_sheet_key"] = sheet_key
            state["last_draft_rev"] = curr_draft_rev
            state_dirty = True
            preview_msg = _build_system_message(target, source)
        else:
            prev_user_dirty = bool(state.get("last_user_dirty"))
            prev_sel = str(state.get("last_sel_text") or "")
            prev_mirror_sel = str(state.get("last_mirror_sel_range") or "")
            prev_cursor_key = str(state.get("last_cursor_key") or "")
            prev_sheet_key = str(state.get("last_sheet_key") or "")
            prev_draft_rev = int(state.get("last_draft_rev") or 0)
            last_user_input = str(payload.get("lastUserInput") or "")
            sel_in_prompt = bool(sel_text and sel_text in last_user_input)
            became_user_dirty = user_dirty and not prev_user_dirty
            if (
                str(target.get("view") or "").strip().lower() == "text"
                and curr_draft_rev > prev_draft_rev
                and str(target.get("draftUpdatedBy") or "").strip().lower() != "agent"
            ):
                became_user_dirty = True
            new_selection = bool(sel_norm and sel_norm != prev_sel and not sel_in_prompt)
            new_mirror_sel = bool(mirror_sel_key and mirror_sel_key != prev_mirror_sel and sel_norm != prev_sel)
            new_cursor = bool(effective_cursor_key and effective_cursor_key != prev_cursor_key and not sel_norm)
            new_spreadsheet = bool(sheet_key and sheet_key != prev_sheet_key)

            if (
                user_dirty != prev_user_dirty
                or sel_norm != prev_sel
                or mirror_sel_key != prev_mirror_sel
                or effective_cursor_key != prev_cursor_key
                or sheet_key != prev_sheet_key
                or curr_draft_rev != prev_draft_rev
            ):
                state["last_user_dirty"] = user_dirty
                state["last_sel_text"] = sel_norm
                state["last_mirror_sel_range"] = mirror_sel_key
                state["last_cursor_key"] = effective_cursor_key
                state["last_sheet_key"] = sheet_key
                state["last_draft_rev"] = curr_draft_rev
                state_dirty = True

            if became_user_dirty or new_selection or new_mirror_sel or new_cursor or new_spreadsheet:
                preview_msg = _build_delta_message(
                    target,
                    became_user_dirty,
                    new_selection,
                    new_mirror_sel=new_mirror_sel,
                    new_cursor=new_cursor,
                    new_spreadsheet=new_spreadsheet,
                )

    if state_dirty:
        _save_state(state_path, state)

    parts = [p for p in (upload_msg, preview_msg) if p]
    if not parts:
        _emit({})
        return

    _emit({"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(parts)}}]})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            _emit({})
        except Exception:
            pass
    sys.exit(0)
