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
import urllib.request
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


def _fetch_active_context(base_url: str, timeout_sec: float = HTTP_TIMEOUT_SEC) -> Optional[Dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/api/active-context"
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
    user_dirty = view == "docx" and not is_cloud and client_dirty and draft_updated_by != "agent"
    ed = target.get("editorState") if isinstance(target.get("editorState"), dict) else {}
    sel = ed.get("selection") if isinstance(ed.get("selection"), dict) else {}
    sel_text = str(sel.get("text") or "").strip()
    sel_norm = sel_text[:120]
    return user_dirty, sel_text, sel_norm, sel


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
    vp_range = mirror.get("viewportRange")
    if isinstance(sel_range, dict) and sel_range.get("startLine") and sel_range.get("endLine"):
        out.append(f"Selezione attiva nel mirror: L{sel_range['startLine']}-L{sel_range['endLine']}")
        snippet = sel_range.get("snippet")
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


def _build_delta_message(target: Dict[str, Any], became_user_dirty: bool, new_selection: bool, new_mirror_sel: bool = False) -> str:
    view = str(target.get("view") or "documento").strip().lower()
    lines = [f"[BACKOFFICE_PREVIEW_UPDATE | view={view}]"]
    if became_user_dirty:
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

    ed = target.get("editorState") if isinstance(target.get("editorState"), dict) else {}
    sel = ed.get("selection") if isinstance(ed.get("selection"), dict) else {}
    sel_text = str(sel.get("text") or "").strip()
    if sel_text:
        snippet = sel_text if len(sel_text) <= 240 else (sel_text[:237] + "...")
        meta_parts = []
        if sel.get("heading"):
            meta_parts.append(f"sezione={sel.get('heading')}")
        if sel.get("page"):
            meta_parts.append(f"pag={sel.get('page')}")
        meta = f" ({', '.join(meta_parts)})" if meta_parts else ""
        lines.append(f"Selezione utente attiva{meta}: {snippet!r}")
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

    base_url = os.environ.get("BACKOFFICE_SIDECAR_URL", DEFAULT_SIDECAR_URL).strip() or DEFAULT_SIDECAR_URL
    data = _fetch_active_context(base_url, timeout_sec=HTTP_TIMEOUT_SEC)

    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    transcript_path = str(payload.get("transcriptPath") or "")
    conv_id = str(payload.get("conversationId") or "")
    state_path = _resolve_state_path(artifact_dir, transcript_path)
    state = _load_state(state_path)

    if not data:
        if state.get("last_doc_key") is not None or state.get("last_user_dirty") or state.get("last_sel_text"):
            state["last_doc_key"] = None
            state["last_user_dirty"] = False
            state["last_sel_text"] = ""
            _save_state(state_path, state)
        _emit({})
        return

    target, source = _select_preview_target(data)
    if not target:
        if state.get("last_doc_key") is not None or state.get("last_user_dirty") or state.get("last_sel_text"):
            state["last_doc_key"] = None
            state["last_user_dirty"] = False
            state["last_sel_text"] = ""
            _save_state(state_path, state)
        _emit({})
        return

    if state.get("skip_service_chat") is True:
        _emit({})
        return

    if state.get("skip_service_chat") is None:
        if _is_service_or_subagent(conv_id, transcript_path):
            state["skip_service_chat"] = True
            _save_state(state_path, state)
            _emit({})
            return
        state["skip_service_chat"] = False

    doc_key = _build_doc_key(target)
    user_dirty, sel_text, sel_norm, _ = _extract_delta_state(target)
    mirror_sel_key = _mirror_sel_key(target)

    if doc_key != state.get("last_doc_key"):
        state["last_doc_key"] = doc_key
        state["last_user_dirty"] = user_dirty
        state["last_sel_text"] = sel_norm
        state["last_mirror_sel_range"] = mirror_sel_key
        _save_state(state_path, state)

        msg = _build_system_message(target, source)
        _emit({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]})
        return

    prev_user_dirty = bool(state.get("last_user_dirty"))
    prev_sel = str(state.get("last_sel_text") or "")
    prev_mirror_sel = str(state.get("last_mirror_sel_range") or "")
    last_user_input = str(payload.get("lastUserInput") or "")
    sel_in_prompt = bool(sel_text and sel_text in last_user_input)
    became_user_dirty = user_dirty and not prev_user_dirty
    new_selection = bool(sel_norm and sel_norm != prev_sel and not sel_in_prompt)
    new_mirror_sel = bool(mirror_sel_key and mirror_sel_key != prev_mirror_sel and sel_norm != prev_sel)

    if user_dirty != prev_user_dirty or sel_norm != prev_sel or mirror_sel_key != prev_mirror_sel:
        state["last_user_dirty"] = user_dirty
        state["last_sel_text"] = sel_norm
        state["last_mirror_sel_range"] = mirror_sel_key
        _save_state(state_path, state)

    if not became_user_dirty and not new_selection and not new_mirror_sel:
        _emit({})
        return

    msg = _build_delta_message(target, became_user_dirty, new_selection, new_mirror_sel=new_mirror_sel)
    _emit({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            _emit({})
        except Exception:
            pass
    sys.exit(0)
