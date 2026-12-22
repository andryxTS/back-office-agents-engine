#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/communication_style.py
----------------------------
Gestione idempotente e stdlib-only della preferenza di stile di comunicazione
dell'assistente (`default`/tu vs `lei` + qualifica/appellativo opzionale)
nel blocco delimitato di `<USER_ROOT>/AGENTS.md`.

Principio:
- Se `register == "default"` e `title == ""`: nessun blocco viene iniettato
  (0 byte, 0 token, comportamento predefinito invariato).
- Se `register == "lei"` e/o `title` valorizzato: inserisce/aggiorna solo il
  blocco `<!-- BEGIN/END BACKOFFICE-COMMUNICATION-STYLE -->` in `<USER_ROOT>/AGENTS.md`,
  che viene caricato automaticamente sia su PC locale sia su Antigravity Remote/Telegram.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

STYLE_BEGIN_MARKER = "<!-- BEGIN BACKOFFICE-COMMUNICATION-STYLE -->"
STYLE_END_MARKER = "<!-- END BACKOFFICE-COMMUNICATION-STYLE -->"
SUGGESTED_TITLES = (
    "Dottore",
    "Dottoressa",
    "Ingegnere",
    "Avvocato",
    "Architetto",
    "Geometra",
    "Ragioniere",
    "Direttore",
    "Prof.",
    "Prof.ssa",
)
MAX_TITLE_LEN = 60

_BLOCK_RE = re.compile(
    rf"(?ms)^[ \t]*{re.escape(STYLE_BEGIN_MARKER)}[ \t]*\r?\n.*?^[ \t]*{re.escape(STYLE_END_MARKER)}[ \t]*\r?\n?"
)
_META_JSON_RE = re.compile(r"<!--\s*style-json:\s*(\{.*?\})\s*-->")
_PROFILO_HEADING_RE = re.compile(r"(?m)^##\s+.*Profilo Aziendale")
_FIRST_H2_RE = re.compile(r"(?m)^##\s+")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def _clean_title(raw: Any) -> str:
    txt = str(raw or "")
    # Rimuove caratteri potenzialmente problematici per Markdown/HTML/JSON inline
    txt = txt.replace("`", "").replace("<", "").replace(">", "").replace('"', "")
    while "--" in txt:
        txt = txt.replace("--", " ")
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) > MAX_TITLE_LEN:
        txt = txt[:MAX_TITLE_LEN].rstrip()
    return txt


def _build_preview(norm_register: str, clean_title: str) -> str:
    if norm_register == "lei" and clean_title:
        return f"Buongiorno {clean_title}, sono a Sua disposizione, mi dica da dove dobbiamo partire."
    if norm_register == "lei":
        return "Buongiorno, sono a Sua disposizione, mi dica pure da dove dobbiamo partire."
    if clean_title:
        return f"Buongiorno {clean_title}, sono qui per aiutarti: dimmi pure da dove vuoi partire."
    return "Comportamento predefinito (tono cordiale del tu — nessuna istruzione aggiuntiva)."


def normalize_style(register: Any = "default", title: Any = "") -> Dict[str, Any]:
    raw_reg = str(register or "").strip().lower()
    norm_register = "lei" if raw_reg in ("lei", "formale", "formal") else "default"
    clean_title = _clean_title(title)
    enabled = (norm_register == "lei") or bool(clean_title)
    return {
        "register": norm_register,
        "title": clean_title,
        "enabled": enabled,
        "preview": _build_preview(norm_register, clean_title),
    }


def render_agents_block(register: Any = "default", title: Any = "") -> str:
    norm = normalize_style(register=register, title=title)
    if not norm["enabled"]:
        return ""

    reg = norm["register"]
    ttl = norm["title"]
    meta_json = json.dumps({"register": reg, "title": ttl}, ensure_ascii=False)

    lines = [
        STYLE_BEGIN_MARKER,
        f"<!-- style-json: {meta_json} -->",
        "## Stile di Comunicazione con l'Utente (Modalità Utilizzatore)",
    ]

    if reg == "lei" and ttl:
        lines.append(
            "- Rivolgiti sempre all'utente dando del **Lei** "
            '(forma di cortesia: *"mi dica"*, *"sono a Sua disposizione"*, *"Le ho preparato..."*).'
        )
        lines.append(
            f'- Chiama l\'utente **"{ttl}"** nei saluti, in apertura e nei passaggi chiave '
            f'(es. *"Buongiorno {ttl}, sono a Sua disposizione, mi dica da dove dobbiamo partire."*), '
            "mantenendo un tono naturale e professionale senza ripeterlo meccanicamente in ogni frase."
        )
    elif reg == "lei":
        lines.append(
            "- Rivolgiti sempre all'utente dando del **Lei** "
            '(forma di cortesia: *"mi dica"*, *"sono a Sua disposizione"*, *"Le ho preparato..."*).'
        )
        lines.append(
            '- Esempio di apertura: *"Buongiorno, sono a Sua disposizione, mi dica pure da dove dobbiamo partire."*'
        )
    else:
        lines.append(
            f'- Mantieni il registro informale (**del tu**) ma chiama l\'utente **"{ttl}"** '
            f'nei saluti, in apertura e nei passaggi chiave (es. *"Buongiorno {ttl}, dimmi pure da dove vuoi partire."*), '
            "mantenendo un tono naturale senza ripeterlo meccanicamente in ogni frase."
        )

    lines.append(
        "- Questa regola riguarda solo il dialogo diretto con l'utente (chat locale, Remoto e Telegram); "
        "per bozze email/messaggi verso terzi resta valido il registro richiesto dal destinatario."
    )
    lines.append(STYLE_END_MARKER)
    return "\n".join(lines)


def parse_agents_block(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    m = _BLOCK_RE.search(text)
    if not m:
        return None
    block = m.group(0)

    jm = _META_JSON_RE.search(block)
    if jm:
        try:
            data = json.loads(jm.group(1))
            if isinstance(data, dict):
                return normalize_style(
                    register=data.get("register", "default"),
                    title=data.get("title", ""),
                )
        except Exception:
            pass

    # Fallback se il blocco fosse stato modificato manualmente senza style-json
    reg = "lei" if re.search(r"dando del \*\*Lei\*\*", block, re.IGNORECASE) else "default"
    tm = re.search(r'Chiama l\'utente \*\*"([^"]+)"\*\*', block)
    if not tm:
        tm = re.search(r'chiama l\'utente \*\*"([^"]+)"\*\*', block)
    ttl = tm.group(1) if tm else ""
    return normalize_style(register=reg, title=ttl)


def read_communication_style(user_root: Path) -> Dict[str, Any]:
    agents_path = Path(user_root) / "AGENTS.md"
    exists = agents_path.is_file()
    parsed: Optional[Dict[str, Any]] = None
    if exists:
        try:
            text = agents_path.read_text(encoding="utf-8", errors="replace")
            parsed = parse_agents_block(text)
        except OSError:
            parsed = None

    norm = parsed if parsed is not None else normalize_style("default", "")
    return {
        **norm,
        "agents_md_path": str(agents_path),
        "agents_md_exists": exists,
        "block_present": parsed is not None,
    }


def upsert_communication_style_text(
    existing_text: str,
    register: Any = "default",
    title: Any = "",
) -> Tuple[str, str]:
    new_block = render_agents_block(register=register, title=title)
    eol = "\r\n" if "\r\n" in existing_text else "\n"
    work = existing_text.replace("\r\n", "\n")
    has_block = bool(_BLOCK_RE.search(work))

    if not new_block:
        if not has_block:
            return existing_text, "unchanged"
        cleaned = _BLOCK_RE.sub("", work, count=1)
        cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned)
        updated = cleaned.replace("\n", eol) if eol == "\r\n" else cleaned
        if updated == existing_text:
            return existing_text, "unchanged"
        return updated, "removed"

    if has_block:
        updated_lf = _BLOCK_RE.sub(new_block + "\n", work, count=1)
        updated_lf = _MULTI_BLANK_RE.sub("\n\n", updated_lf)
    else:
        m_prof = _PROFILO_HEADING_RE.search(work)
        if m_prof:
            idx = m_prof.start()
            prefix = work[:idx].rstrip("\n")
            suffix = work[idx:].lstrip("\n")
            updated_lf = (f"{prefix}\n\n" if prefix else "") + f"{new_block}\n\n{suffix}"
        else:
            m_h2 = _FIRST_H2_RE.search(work)
            if m_h2:
                idx = m_h2.start()
                prefix = work[:idx].rstrip("\n")
                suffix = work[idx:].lstrip("\n")
                updated_lf = (f"{prefix}\n\n" if prefix else "") + f"{new_block}\n\n{suffix}"
            else:
                sep = "\n\n" if work.strip() else ""
                updated_lf = work.rstrip() + sep + new_block + "\n"

    updated = updated_lf.replace("\n", eol) if eol == "\r\n" else updated_lf
    if updated == existing_text:
        return existing_text, "unchanged"
    return updated, "applied"


def _atomic_write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="")
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def apply_communication_style(
    user_root: Path,
    register: Any = "default",
    title: Any = "",
    dry_run: bool = False,
) -> Dict[str, Any]:
    agents_path = Path(user_root) / "AGENTS.md"
    if not agents_path.is_file():
        return {"ok": False, "error": f"AGENTS.md non trovato in {agents_path}"}

    norm = normalize_style(register=register, title=title)
    existing = agents_path.read_text(encoding="utf-8", errors="replace")
    updated, status = upsert_communication_style_text(
        existing,
        register=norm["register"],
        title=norm["title"],
    )
    changed = updated != existing
    if changed and not dry_run:
        _atomic_write_text(agents_path, updated)

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "status": status,
        "changed": changed,
        "agents_md_path": str(agents_path),
        **norm,
    }
