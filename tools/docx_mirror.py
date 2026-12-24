#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/docx_mirror.py
--------------------
Traduttore bidirezionale e chirurgo OOXML <-> Mirror HTML semantico per .docx.

Formato Mirror HTML (1 blocco = 1 riga, UTF-8 pulito):
  <!-- docx-mirror v1 | doc="..." | rev=N | keep id="pN" / id="tN_rR_cC"; new <p>/<tr> without id clones sibling style -->
  <h1 id="p0">Titolo</h1>
  <p id="p1" data-list="1"><b><i>Voce</i></b> testo normale</p>
  <table id="t0">
  <tr id="t0_r0"><td id="t0_r0_c0"><b>A</b></td><td id="t0_r0_c1">B</td></tr>
  </table>

Sottocomandi:
  export  Esporta un .docx in .mirror.html (+ .mirror.meta.json con outline e lineIndex).
  sync    Diff chirurgico per id (pN, tN_rR_cC) dal .mirror.html verso il .docx.
          I paragrafi e le celle non modificati non vengono mai toccati nell'OOXML.
  locate  Trova le righe nel .mirror.html per query o heading.
"""

from __future__ import annotations

import argparse
import copy
import html
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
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

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_VALID_HIGHLIGHTS = {
    "yellow", "green", "cyan", "magenta", "blue", "red",
    "darkBlue", "darkCyan", "darkGreen", "darkMagenta", "darkRed",
    "darkYellow", "darkGray", "lightGray", "black", "white", "none",
}

_HIGHLIGHT_ALIASES = {
    "giallo": "yellow",
    "verde": "green",
    "ciano": "cyan",
    "blu": "blue",
    "rosso": "red",
    "grigio": "lightGray",
    "magenta": "magenta",
    "nessuno": "none",
    "clear": "none",
    "remove": "none",
}

_NORM_TRANS = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u201f": '"',
    "\u00a0": " ",
})

_STYLE_ATTR_KEYS = ("bold", "italic", "underline", "strike", "color", "highlight", "font", "sz")


def _norm_text(s: str) -> str:
    return (s or "").translate(_NORM_TRANS)


def _normalize_color_hex(color: str) -> Optional[str]:
    if not color:
        return None
    s = color.strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", s):
        s = "".join(c * 2 for c in s)
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return s.upper()
    named = {
        "red": "FF0000", "rosso": "FF0000",
        "blue": "0000FF", "blu": "0000FF",
        "green": "008000", "verde": "008000",
        "black": "000000", "nero": "000000",
        "gray": "666666", "grey": "666666", "grigio": "666666",
        "white": "FFFFFF", "bianco": "FFFFFF",
        "orange": "E67E22", "arancione": "E67E22",
    }
    return named.get(color.strip().lower())


def _normalize_highlight(val: str) -> Optional[str]:
    if not val:
        return None
    low = val.strip().lower()
    if low in _HIGHLIGHT_ALIASES:
        return _HIGHLIGHT_ALIASES[low]
    for h in _VALID_HIGHLIGHTS:
        if h.lower() == low:
            return h
    return None


def _atomic_write_text(path: str, content: str) -> None:
    target_dir = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".mirror_", suffix=".tmp", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except Exception:
            pass
        raise


def _atomic_save_docx(doc_obj, file_path: str) -> None:
    target_dir = os.path.dirname(os.path.abspath(file_path)) or "."
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".docx_mirror_", suffix=".docx", dir=target_dir)
    os.close(fd)
    try:
        doc_obj.save(tmp_path)
        if os.path.getsize(tmp_path) == 0:
            raise RuntimeError("Output .docx generato con 0 byte")
        os.replace(tmp_path, file_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except Exception:
            pass
        raise


# =============================================================================
# AST CONDIVISO (OOXML <-> HTML)
# =============================================================================

@dataclass
class InlineToken:
    kind: str  # "text" | "br" | "img"
    text: str = ""
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    color: str = ""       # uppercase 6-char hex without '#'
    highlight: str = ""   # Word highlight name
    font: str = ""
    sz: str = ""          # formatted pt string, e.g. "12" or "10.5"
    rid: str = ""         # existing hyperlink r:id
    href: str = ""        # new hyperlink href (when no rid)
    p_break: bool = False # only for kind=="br" inside table cell (<br data-p="1"/>)

    def style_key(self) -> Tuple[Any, ...]:
        return (
            self.bold,
            self.italic,
            self.underline,
            self.strike,
            self.color,
            self.highlight,
            self.font,
            self.sz,
            self.rid,
            self.href,
        )

    def canonical(self) -> Tuple[Any, ...]:
        if self.kind == "br":
            return ("br", bool(self.p_break))
        if self.kind == "img":
            return ("img",)
        return (
            "text",
            self.text,
            bool(self.bold),
            bool(self.italic),
            bool(self.underline),
            bool(self.strike),
            self.color.upper() if self.color else "",
            self.highlight.lower() if self.highlight else "",
            self.font,
            self.sz,
            self.rid,
            self.href,
        )


def _coalesce_tokens(tokens: List[InlineToken]) -> List[InlineToken]:
    out: List[InlineToken] = []
    for tok in tokens:
        if tok.kind == "text":
            if not tok.text:
                continue
            if out and out[-1].kind == "text" and out[-1].style_key() == tok.style_key():
                out[-1] = copy.copy(out[-1])
                out[-1].text += tok.text
                continue
        out.append(tok)
    return out


def _tokens_plain_text(tokens: List[InlineToken]) -> str:
    parts: List[str] = []
    for tok in tokens:
        if tok.kind == "text":
            parts.append(tok.text)
        elif tok.kind == "br":
            parts.append(" ")
    return "".join(parts).strip()


def _format_pt(half_pts_str: Optional[str]) -> str:
    if not half_pts_str:
        return ""
    try:
        hp = int(str(half_pts_str).strip())
        if hp <= 0:
            return ""
        pt = hp / 2.0
        if pt.is_integer():
            return str(int(pt))
        return f"{pt:g}"
    except (TypeError, ValueError):
        return ""


def _render_tokens_html(tokens: List[InlineToken]) -> str:
    """Serializza InlineToken[] in HTML inline minimale e leggibile."""
    tokens = _coalesce_tokens(tokens)
    out: List[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.kind == "br":
            out.append('<br data-p="1"/>' if tok.p_break else "<br/>")
            i += 1
            continue
        if tok.kind == "img":
            out.append('<img data-ooxml="preserved"/>')
            i += 1
            continue

        # Raggruppa token consecutivi con lo stesso hyperlink (rid/href)
        if tok.rid or tok.href:
            link_rid = tok.rid
            link_href = tok.href
            inner_parts: List[str] = []
            while i < n and tokens[i].kind == "text" and tokens[i].rid == link_rid and tokens[i].href == link_href:
                inner_parts.append(_render_styled_text(tokens[i]))
                i += 1
            if link_rid:
                attrs = f' data-rid="{html.escape(link_rid, quote=True)}"'
            else:
                attrs = f' href="{html.escape(link_href, quote=True)}"'
            out.append(f"<a{attrs}>{''.join(inner_parts)}</a>")
            continue

        out.append(_render_styled_text(tok))
        i += 1
    return "".join(out)


def _render_styled_text(tok: InlineToken) -> str:
    s = html.escape(tok.text, quote=False)
    # Rimuovi newline raw nei run (mantieni 1 blocco = 1 riga)
    s = s.replace("\r\n", "<br/>").replace("\n", "<br/>").replace("\r", "<br/>")

    span_attrs: List[str] = []
    if tok.color:
        span_attrs.append(f'data-c="#{tok.color.upper()}"')
    if tok.highlight and tok.highlight.lower() != "none":
        span_attrs.append(f'data-hl="{html.escape(tok.highlight, quote=True)}"')
    if tok.font:
        span_attrs.append(f'data-font="{html.escape(tok.font, quote=True)}"')
    if tok.sz:
        span_attrs.append(f'data-sz="{html.escape(tok.sz, quote=True)}"')

    if span_attrs:
        s = f"<span {' '.join(span_attrs)}>{s}</span>"
    if tok.strike:
        s = f"<s>{s}</s>"
    if tok.underline:
        s = f"<u>{s}</u>"
    if tok.italic:
        s = f"<i>{s}</i>"
    if tok.bold:
        s = f"<b>{s}</b>"
    return s


# =============================================================================
# PARSER HTML DEL MIRROR (stdlib html.parser)
# =============================================================================

@dataclass
class MirrorCell:
    cell_id: Optional[str]
    tokens: List[InlineToken] = field(default_factory=list)


@dataclass
class MirrorRow:
    row_id: Optional[str]
    cells: List[MirrorCell] = field(default_factory=list)


@dataclass
class MirrorBlock:
    kind: str  # "p" | "table"
    tag: str = "p"  # "p", "h1".."h6", "table"
    block_id: Optional[str] = None
    is_list: bool = False
    tokens: List[InlineToken] = field(default_factory=list)
    rows: List[MirrorRow] = field(default_factory=list)


class _MirrorHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[MirrorBlock] = []
        self.cur_block: Optional[MirrorBlock] = None
        self.cur_table: Optional[MirrorBlock] = None
        self.cur_row: Optional[MirrorRow] = None
        self.cur_cell: Optional[MirrorCell] = None
        self.style_stack: List[Tuple[str, Dict[str, Any]]] = []
        self.errors: List[str] = []

    def _current_style(self) -> Dict[str, Any]:
        st: Dict[str, Any] = {
            "bold": False,
            "italic": False,
            "underline": False,
            "strike": False,
            "color": "",
            "highlight": "",
            "font": "",
            "sz": "",
            "rid": "",
            "href": "",
        }
        for _, patch in self.style_stack:
            for k, v in patch.items():
                st[k] = v
        return st

    def _append_token(self, tok: InlineToken) -> None:
        if self.cur_cell is not None:
            self.cur_cell.tokens.append(tok)
        elif self.cur_block is not None and self.cur_block.kind == "p":
            self.cur_block.tokens.append(tok)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v if v is not None else "") for k, v in attrs}

        if t in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
            if self.cur_block is not None and self.cur_block.kind == "p":
                # Auto-close unclosed previous paragraph
                self.blocks.append(self.cur_block)
                self.cur_block = None
            if self.cur_cell is not None:
                if self.cur_cell.tokens:
                    self.cur_cell.tokens.append(InlineToken(kind="br", p_break=True))
                return
            self.style_stack = []
            bid = ad.get("id", "").strip() or None
            is_list = ad.get("data-list", "").strip() in ("1", "true", "yes")
            self.cur_block = MirrorBlock(kind="p", tag=t, block_id=bid, is_list=is_list)
            return

        if t == "table":
            if self.cur_block is not None and self.cur_block.kind == "p":
                self.blocks.append(self.cur_block)
                self.cur_block = None
            tid = ad.get("id", "").strip() or None
            self.cur_table = MirrorBlock(kind="table", tag="table", block_id=tid)
            return

        if t == "tr" and self.cur_table is not None:
            rid = ad.get("id", "").strip() or None
            self.cur_row = MirrorRow(row_id=rid)
            return

        if t in ("td", "th") and self.cur_row is not None:
            cid = ad.get("id", "").strip() or None
            self.cur_cell = MirrorCell(cell_id=cid)
            self.style_stack = []
            if t == "th":
                self.style_stack.append(("th", {"bold": True}))
            return

        if t == "br":
            is_p = ad.get("data-p", "").strip() in ("1", "true", "yes")
            self._append_token(InlineToken(kind="br", p_break=is_p))
            return

        if t == "img":
            self._append_token(InlineToken(kind="img"))
            return

        patch: Dict[str, Any] = {}
        if t in ("b", "strong"):
            patch["bold"] = True
        elif t in ("i", "em"):
            patch["italic"] = True
        elif t == "u":
            patch["underline"] = True
        elif t in ("s", "del", "strike"):
            patch["strike"] = True
        elif t == "mark":
            hl = _normalize_highlight(ad.get("data-hl", "") or "yellow") or "yellow"
            patch["highlight"] = hl
        elif t == "a":
            if ad.get("data-rid"):
                patch["rid"] = ad["data-rid"].strip()
            elif ad.get("href"):
                patch["href"] = ad["href"].strip()
        elif t == "span":
            if ad.get("data-c"):
                hx = _normalize_color_hex(ad["data-c"])
                if hx:
                    patch["color"] = hx
            if ad.get("data-hl"):
                hl = _normalize_highlight(ad["data-hl"])
                if hl and hl != "none":
                    patch["highlight"] = hl
            if ad.get("data-font"):
                patch["font"] = ad["data-font"].strip()
            if ad.get("data-sz"):
                patch["sz"] = ad["data-sz"].strip()
            css = ad.get("style", "")
            if css:
                m_c = re.search(r"(?:^|;)\s*color\s*:\s*([^;]+)", css, re.IGNORECASE)
                if m_c and "color" not in patch:
                    hx = _normalize_color_hex(m_c.group(1))
                    if hx:
                        patch["color"] = hx
                m_bg = re.search(r"background(?:-color)?\s*:\s*([^;]+)", css, re.IGNORECASE)
                if m_bg and "highlight" not in patch:
                    hl = _normalize_highlight(m_bg.group(1))
                    if hl and hl != "none":
                        patch["highlight"] = hl
                m_fw = re.search(r"font-weight\s*:\s*([^;]+)", css, re.IGNORECASE)
                if m_fw and m_fw.group(1).strip().lower() in ("bold", "700", "800", "900"):
                    patch["bold"] = True
                m_fs = re.search(r"font-style\s*:\s*([^;]+)", css, re.IGNORECASE)
                if m_fs and m_fs.group(1).strip().lower() == "italic":
                    patch["italic"] = True

        if patch or t in ("b", "strong", "i", "em", "u", "s", "del", "strike", "mark", "a", "span"):
            self.style_stack.append((t, patch))

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if t == "br":
            is_p = ad.get("data-p", "").strip() in ("1", "true", "yes")
            self._append_token(InlineToken(kind="br", p_break=is_p))
        elif t == "img":
            self._append_token(InlineToken(kind="img"))
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
            if self.cur_cell is not None:
                return
            if self.cur_block is not None and self.cur_block.kind == "p":
                self.cur_block.tokens = _coalesce_tokens(self.cur_block.tokens)
                self.blocks.append(self.cur_block)
                self.cur_block = None
                self.style_stack = []
            return

        if t in ("td", "th") and self.cur_row is not None and self.cur_cell is not None:
            self.cur_cell.tokens = _coalesce_tokens(self.cur_cell.tokens)
            self.cur_row.cells.append(self.cur_cell)
            self.cur_cell = None
            self.style_stack = []
            return

        if t == "tr" and self.cur_table is not None and self.cur_row is not None:
            self.cur_table.rows.append(self.cur_row)
            self.cur_row = None
            return

        if t == "table" and self.cur_table is not None:
            self.blocks.append(self.cur_table)
            self.cur_table = None
            self.cur_row = None
            self.cur_cell = None
            self.style_stack = []
            return

        # Chiudi l'ultimo tag inline compatibile nello stack
        for idx in range(len(self.style_stack) - 1, -1, -1):
            if self.style_stack[idx][0] == t:
                self.style_stack.pop(idx)
                break

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self.cur_cell is None and (self.cur_block is None or self.cur_block.kind != "p"):
            # Ignora whitespace tra blocchi
            if not data.strip():
                return
            return
        st = self._current_style()
        self._append_token(InlineToken(
            kind="text",
            text=data,
            bold=st["bold"],
            italic=st["italic"],
            underline=st["underline"],
            strike=st["strike"],
            color=st["color"],
            highlight=st["highlight"],
            font=st["font"],
            sz=st["sz"],
            rid=st["rid"],
            href=st["href"],
        ))


def _parse_mirror_html(raw_html: str) -> Tuple[List[MirrorBlock], Optional[str]]:
    if not raw_html or not raw_html.strip():
        return [], "Mirror HTML vuoto"
    parser = _MirrorHTMLParser()
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception as exc:
        return [], f"Errore parsing HTML mirror: {exc}"
    if parser.cur_block is not None:
        parser.cur_block.tokens = _coalesce_tokens(parser.cur_block.tokens)
        parser.blocks.append(parser.cur_block)
        parser.cur_block = None
    if parser.cur_table is not None:
        return [], "Tag <table> non chiuso nel mirror HTML"
    return parser.blocks, None


# =============================================================================
# ESTRAZIONE & RICOSTRUZIONE OOXML
# =============================================================================

def _extract_heading_level_from_style(p_el, W_PPR, W_PSTYLE, W_VAL) -> Optional[int]:
    ppr = p_el.find(W_PPR)
    if ppr is not None:
        ps = ppr.find(W_PSTYLE)
        if ps is not None:
            val = (ps.get(W_VAL) or "").strip()
            m = re.match(r"^(?:heading|titolo|title)\s*(\d+)$", val, re.IGNORECASE)
            if m:
                lvl = int(m.group(1))
                return max(1, min(6, lvl))
            if val.lower() in ("title", "titolo"):
                return 1
            if val.lower() in ("subtitle", "sottotitolo"):
                return 2
    return None


def _extract_heading_level_numbered(plain_text: str) -> Optional[int]:
    txt = (plain_text or "").strip()
    if not txt or len(txt) > 120:
        return None
    m_num = re.match(r"^(\d+(?:\.\d+)*)\.\s+\S", txt)
    if m_num and (not txt.endswith(".") or len(txt) <= 85):
        return max(1, min(6, m_num.group(1).count(".") + 1))
    return None


def _style_inherits_toggle(doc_obj, p_el, tag_name: str, qn_fn) -> bool:
    """Verifica se lo stile del paragrafo (o la sua catena basedOn) attiva w:b / w:i."""
    try:
        ppr = p_el.find(qn_fn("w:pPr"))
        style_id = None
        if ppr is not None:
            ps = ppr.find(qn_fn("w:pStyle"))
            if ps is not None:
                style_id = ps.get(qn_fn("w:val"))
        if not style_id:
            return False
        styles_el = doc_obj.styles.element
        seen = set()
        W_STYLE = qn_fn("w:style")
        W_STYLEID = qn_fn("w:styleId")
        W_BASEDON = qn_fn("w:basedOn")
        W_RPR = qn_fn("w:rPr")
        W_VAL = qn_fn("w:val")
        W_T = qn_fn(tag_name)
        by_id = {s.get(W_STYLEID): s for s in styles_el.findall(W_STYLE) if s.get(W_STYLEID)}
        cur = style_id
        while cur and cur not in seen:
            seen.add(cur)
            st_el = by_id.get(cur)
            if st_el is None:
                break
            rpr = st_el.find(W_RPR)
            if rpr is not None:
                t_el = rpr.find(W_T)
                if t_el is not None:
                    v = t_el.get(W_VAL)
                    return v is None or v.lower() not in ("0", "false", "off")
            bo = st_el.find(W_BASEDON)
            cur = bo.get(W_VAL) if bo is not None else None
    except Exception:
        pass
    return False


def _is_toggle_on(rpr, q_tag, W_VAL) -> bool:
    if rpr is None:
        return False
    el = rpr.find(q_tag)
    if el is None:
        return False
    val = el.get(W_VAL)
    return val is None or val.lower() not in ("0", "false", "off")


def _has_explicit_toggle_off(rpr, q_tag, W_VAL) -> bool:
    if rpr is None:
        return False
    el = rpr.find(q_tag)
    if el is None:
        return False
    val = el.get(W_VAL)
    return val is not None and val.lower() in ("0", "false", "off")


def _extract_run_tokens(p_el, doc_obj, qn_fn) -> List[InlineToken]:
    W_R = qn_fn("w:r")
    W_T = qn_fn("w:t")
    W_BR = qn_fn("w:br")
    W_TAB = qn_fn("w:tab")
    W_RPR = qn_fn("w:rPr")
    W_B = qn_fn("w:b")
    W_I = qn_fn("w:i")
    W_U = qn_fn("w:u")
    W_STRIKE = qn_fn("w:strike")
    W_COLOR = qn_fn("w:color")
    W_HIGHLIGHT = qn_fn("w:highlight")
    W_RFONTS = qn_fn("w:rFonts")
    W_SZ = qn_fn("w:sz")
    W_VAL = qn_fn("w:val")
    W_HYPERLINK = qn_fn("w:hyperlink")
    W_DRAWING = qn_fn("w:drawing")
    W_PICT = qn_fn("w:pict")
    W_OBJECT = qn_fn("w:object")
    R_ID = qn_fn("r:id")

    style_bold = _style_inherits_toggle(doc_obj, p_el, "w:b", qn_fn)
    style_italic = _style_inherits_toggle(doc_obj, p_el, "w:i", qn_fn)

    tokens: List[InlineToken] = []

    def _emit_r(r_el, rid: str = "") -> None:
        rpr = r_el.find(W_RPR)
        if _has_explicit_toggle_off(rpr, W_B, W_VAL):
            is_b = False
        elif _is_toggle_on(rpr, W_B, W_VAL):
            is_b = True
        else:
            is_b = style_bold

        if _has_explicit_toggle_off(rpr, W_I, W_VAL):
            is_i = False
        elif _is_toggle_on(rpr, W_I, W_VAL):
            is_i = True
        else:
            is_i = style_italic

        u_el = rpr.find(W_U) if rpr is not None else None
        u_val = (u_el.get(W_VAL) or "single").lower() if u_el is not None else "none"
        is_u = (u_el is not None and u_val not in ("none", "0", "false")) if not rid else False

        is_s = _is_toggle_on(rpr, W_STRIKE, W_VAL)

        c_val = ""
        if rpr is not None and not rid:
            c_el = rpr.find(W_COLOR)
            if c_el is not None:
                raw_c = (c_el.get(W_VAL) or "").strip().upper()
                if raw_c and raw_c != "AUTO" and re.fullmatch(r"[0-9A-F]{6}", raw_c):
                    c_val = raw_c

        hl_val = ""
        if rpr is not None:
            hl_el = rpr.find(W_HIGHLIGHT)
            if hl_el is not None:
                raw_hl = (hl_el.get(W_VAL) or "").strip()
                if raw_hl and raw_hl.lower() != "none":
                    hl_val = raw_hl

        for child in r_el:
            if child.tag == W_T and child.text:
                tokens.append(InlineToken(
                    kind="text",
                    text=child.text,
                    bold=is_b,
                    italic=is_i,
                    underline=is_u,
                    strike=is_s,
                    color=c_val,
                    highlight=hl_val,
                    rid=rid,
                ))
            elif child.tag == W_BR:
                tokens.append(InlineToken(kind="br"))
            elif child.tag == W_TAB:
                tokens.append(InlineToken(
                    kind="text",
                    text="\t",
                    bold=is_b,
                    italic=is_i,
                    underline=is_u,
                    strike=is_s,
                    color=c_val,
                    highlight=hl_val,
                    rid=rid,
                ))
            elif child.tag in (W_DRAWING, W_PICT, W_OBJECT):
                tokens.append(InlineToken(kind="img"))

    for child in p_el:
        if child.tag == W_R:
            _emit_r(child, rid="")
        elif child.tag == W_HYPERLINK:
            rid = (child.get(R_ID) or "").strip()
            for sub in child:
                if sub.tag == W_R:
                    _emit_r(sub, rid=rid)

    return _coalesce_tokens(tokens)


def _extract_cell_tokens(tc_el, doc_obj, qn_fn) -> List[InlineToken]:
    W_P = qn_fn("w:p")
    p_els = [c for c in tc_el if c.tag == W_P]
    all_toks: List[InlineToken] = []
    for idx, p_el in enumerate(p_els):
        if idx > 0:
            all_toks.append(InlineToken(kind="br", p_break=True))
        all_toks.extend(_extract_run_tokens(p_el, doc_obj, qn_fn))
    return _coalesce_tokens(all_toks)


def _canonical_tokens(tokens: List[InlineToken]) -> List[Tuple[Any, ...]]:
    return [t.canonical() for t in _coalesce_tokens(tokens)]


def _extract_body_structure(doc_obj) -> Tuple[List[MirrorBlock], Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    from docx.oxml.ns import qn

    W_P = qn("w:p")
    W_TBL = qn("w:tbl")
    W_TR = qn("w:tr")
    W_TC = qn("w:tc")
    W_PPR = qn("w:pPr")
    W_PSTYLE = qn("w:pStyle")
    W_NUMPR = qn("w:numPr")
    W_VAL = qn("w:val")

    blocks: List[MirrorBlock] = []
    p_map: Dict[str, Any] = {}
    t_map: Dict[str, Any] = {}
    r_map: Dict[str, Any] = {}
    c_map: Dict[str, Any] = {}

    p_idx = 0
    t_idx = 0
    body = doc_obj.element.body
    for child in body:
        if child.tag == W_P:
            bid = f"p{p_idx}"
            p_idx += 1
            lvl = _extract_heading_level_from_style(child, W_PPR, W_PSTYLE, W_VAL)
            tag = f"h{lvl}" if lvl else "p"
            ppr = child.find(W_PPR)
            is_list = ppr is not None and ppr.find(W_NUMPR) is not None
            toks = _extract_run_tokens(child, doc_obj, qn)
            blocks.append(MirrorBlock(kind="p", tag=tag, block_id=bid, is_list=is_list, tokens=toks))
            p_map[bid] = child
        elif child.tag == W_TBL:
            tid = f"t{t_idx}"
            t_idx += 1
            tbl_block = MirrorBlock(kind="table", tag="table", block_id=tid)
            t_map[tid] = child
            r_idx = 0
            for tr in child:
                if tr.tag != W_TR:
                    continue
                rid = f"{tid}_r{r_idx}"
                r_idx += 1
                row_obj = MirrorRow(row_id=rid)
                r_map[rid] = tr
                c_idx = 0
                for tc in tr:
                    if tc.tag != W_TC:
                        continue
                    cid = f"{rid}_c{c_idx}"
                    c_idx += 1
                    cell_toks = _extract_cell_tokens(tc, doc_obj, qn)
                    row_obj.cells.append(MirrorCell(cell_id=cid, tokens=cell_toks))
                    c_map[cid] = tc
                tbl_block.rows.append(row_obj)
            blocks.append(tbl_block)

    return blocks, p_map, t_map, r_map, c_map


def _build_mirror_html_and_meta(
    doc_obj,
    doc_name: str,
    target_path: str = "",
    rev: int = 0,
) -> Tuple[str, Dict[str, Any]]:
    blocks, _, _, _, _ = _extract_body_structure(doc_obj)

    header = (
        f'<!-- docx-mirror v1 | doc="{html.escape(doc_name, quote=True)}" | rev={int(rev)} '
        '| keep id="pN" / id="tN_rR_cC"; new <p>/<tr> without id clones sibling style -->'
    )
    lines: List[str] = [header]
    line_index: List[Dict[str, Any]] = []
    raw_headings: List[Tuple[int, str, int, str]] = []  # (line_no, id, level, title)

    has_real_heading = any(b.kind == "p" and b.tag.startswith("h") for b in blocks)

    for b in blocks:
        if b.kind == "p":
            inner = _render_tokens_html(b.tokens)
            list_attr = ' data-list="1"' if b.is_list else ""
            lines.append(f'<{b.tag} id="{b.block_id}"{list_attr}>{inner}</{b.tag}>')
            line_no = len(lines)
            plain = _tokens_plain_text(b.tokens)
            line_index.append({"line": line_no, "id": b.block_id, "text": plain[:2000]})
            if b.tag.startswith("h"):
                lvl = int(b.tag[1])
                if plain:
                    raw_headings.append((line_no, b.block_id or "", lvl, plain[:120]))
            elif not has_real_heading and plain:
                nlvl = _extract_heading_level_numbered(plain)
                if nlvl is not None:
                    raw_headings.append((line_no, b.block_id or "", nlvl, plain[:120]))
        elif b.kind == "table":
            lines.append(f'<table id="{b.block_id}">')
            for r in b.rows:
                tds = [f'<td id="{c.cell_id}">{_render_tokens_html(c.tokens)}</td>' for c in r.cells]
                lines.append(f'<tr id="{r.row_id}">{"".join(tds)}</tr>')
                line_no = len(lines)
                row_plain = " | ".join(_tokens_plain_text(c.tokens) for c in r.cells).strip()
                line_index.append({"line": line_no, "id": r.row_id, "text": row_plain[:2000]})
            lines.append("</table>")

    total_lines = len(lines)
    outline: List[Dict[str, Any]] = []
    for i, (s_line, bid, lvl, title) in enumerate(raw_headings):
        end_line = total_lines
        for j in range(i + 1, len(raw_headings)):
            next_line, _, next_lvl, _ = raw_headings[j]
            if next_lvl <= lvl:
                end_line = max(s_line, next_line - 1)
                break
        outline.append({
            "id": bid,
            "level": lvl,
            "title": title,
            "startLine": s_line,
            "endLine": end_line,
        })

    meta = {
        "version": 1,
        "targetPath": (target_path or "").replace("\\", "/"),
        "docName": doc_name,
        "rev": int(rev),
        "totalLines": total_lines,
        "outline": outline,
        "lineIndex": line_index,
    }
    return "\n".join(lines) + "\n", meta


def _extract_dominant_base_rpr(p_el, qn_fn):
    """Estrae un template <w:rPr> pulito dai run esistenti (font/size/lang), senza toggle inline."""
    from lxml import etree

    W_R = qn_fn("w:r")
    W_RPR = qn_fn("w:rPr")
    W_HYPERLINK = qn_fn("w:hyperlink")
    drop_tags = {
        qn_fn("w:b"), qn_fn("w:bCs"),
        qn_fn("w:i"), qn_fn("w:iCs"),
        qn_fn("w:u"), qn_fn("w:strike"),
        qn_fn("w:dstrike"), qn_fn("w:highlight"),
        qn_fn("w:color"), qn_fn("w:rStyle"),
    }

    best = None
    best_len = -1
    W_T = qn_fn("w:t")
    for child in p_el:
        if child.tag == W_R:
            rpr = child.find(W_RPR)
            if rpr is not None:
                t_len = sum(len(t.text or "") for t in child.findall(W_T))
                if t_len > best_len:
                    best_len = t_len
                    best = rpr
        elif child.tag == W_HYPERLINK:
            continue

    if best is None:
        return None
    cloned = copy.deepcopy(best)
    for sub in list(cloned):
        if sub.tag in drop_tags:
            cloned.remove(sub)
    if len(cloned) == 0:
        return None
    return cloned


def _build_rpr_for_token(tok: InlineToken, base_rpr, style_bold: bool, style_italic: bool, qn_fn):
    from lxml import etree

    W_RPR = qn_fn("w:rPr")
    W_VAL = qn_fn("w:val")
    rpr = copy.deepcopy(base_rpr) if base_rpr is not None else etree.Element(W_RPR)

    def _set_toggle(tag_names: Tuple[str, ...], want: bool, inherited: bool) -> None:
        for tname in tag_names:
            q = qn_fn(tname)
            el = rpr.find(q)
            if want:
                if el is None:
                    etree.SubElement(rpr, q)
                elif W_VAL in el.attrib:
                    del el.attrib[W_VAL]
            else:
                if inherited:
                    if el is None:
                        el = etree.SubElement(rpr, q)
                    el.set(W_VAL, "0")
                else:
                    if el is not None:
                        rpr.remove(el)

    _set_toggle(("w:b", "w:bCs"), tok.bold, style_bold)
    _set_toggle(("w:i", "w:iCs"), tok.italic, style_italic)

    if tok.strike:
        el = rpr.find(qn_fn("w:strike"))
        if el is None:
            etree.SubElement(rpr, qn_fn("w:strike"))
    else:
        el = rpr.find(qn_fn("w:strike"))
        if el is not None:
            rpr.remove(el)

    if tok.underline:
        u_el = rpr.find(qn_fn("w:u"))
        if u_el is None:
            u_el = etree.SubElement(rpr, qn_fn("w:u"))
        u_el.set(W_VAL, "single")
    elif not tok.rid and not tok.href:
        u_el = rpr.find(qn_fn("w:u"))
        if u_el is not None:
            rpr.remove(u_el)

    if tok.color:
        hx = _normalize_color_hex(tok.color)
        if hx:
            c_el = rpr.find(qn_fn("w:color"))
            if c_el is None:
                c_el = etree.SubElement(rpr, qn_fn("w:color"))
            c_el.set(W_VAL, hx)
            for attr in list(c_el.attrib.keys()):
                if attr != W_VAL:
                    del c_el.attrib[attr]
    elif tok.rid or tok.href:
        c_el = rpr.find(qn_fn("w:color"))
        if c_el is None:
            c_el = etree.SubElement(rpr, qn_fn("w:color"))
            c_el.set(W_VAL, "0563C1")

    if tok.highlight and tok.highlight.lower() != "none":
        hl_val = _normalize_highlight(tok.highlight)
        if hl_val and hl_val != "none":
            hl_el = rpr.find(qn_fn("w:highlight"))
            if hl_el is None:
                hl_el = etree.SubElement(rpr, qn_fn("w:highlight"))
            hl_el.set(W_VAL, hl_val)

    if tok.font:
        rf = rpr.find(qn_fn("w:rFonts"))
        if rf is None:
            rf = etree.SubElement(rpr, qn_fn("w:rFonts"))
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rf.set(qn_fn(attr), tok.font)

    if tok.sz:
        try:
            pts = float(tok.sz)
            if pts > 0:
                hp = str(int(round(pts * 2)))
                sz = rpr.find(qn_fn("w:sz"))
                if sz is None:
                    sz = etree.SubElement(rpr, qn_fn("w:sz"))
                sz.set(W_VAL, hp)
                szcs = rpr.find(qn_fn("w:szCs"))
                if szcs is None:
                    szcs = etree.SubElement(rpr, qn_fn("w:szCs"))
                szcs.set(W_VAL, hp)
        except (TypeError, ValueError):
            pass

    return rpr if len(rpr) > 0 else None


def _rebuild_paragraph_content(p_el, tokens: List[InlineToken], doc_obj, qn_fn) -> None:
    """Ricostruisce i run di <w:p> preservando <w:pPr>, hyperlink r:id e media."""
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from lxml import etree

    W_PPR = qn_fn("w:pPr")
    W_R = qn_fn("w:r")
    W_T = qn_fn("w:t")
    W_BR = qn_fn("w:br")
    W_HYPERLINK = qn_fn("w:hyperlink")
    W_DRAWING = qn_fn("w:drawing")
    W_PICT = qn_fn("w:pict")
    W_OBJECT = qn_fn("w:object")
    W_RPR = qn_fn("w:rPr")
    W_U = qn_fn("w:u")
    W_VAL = qn_fn("w:val")
    R_ID = qn_fn("r:id")

    # Salva template base rPr, hyperlink rPr originali e media runs
    base_rpr = _extract_dominant_base_rpr(p_el, qn_fn)
    hl_rpr_map: Dict[str, Any] = {}
    media_runs: List[Any] = []

    for child in list(p_el):
        if child.tag == W_HYPERLINK:
            rid = (child.get(R_ID) or "").strip()
            if rid and rid not in hl_rpr_map:
                first_r = child.find(W_R)
                if first_r is not None:
                    rpr = first_r.find(W_RPR)
                    if rpr is not None:
                        hl_rpr_map[rid] = copy.deepcopy(rpr)
        elif child.tag == W_R:
            if any(sub.tag in (W_DRAWING, W_PICT, W_OBJECT) for sub in child):
                media_runs.append(copy.deepcopy(child))

    style_bold = _style_inherits_toggle(doc_obj, p_el, "w:b", qn_fn)
    style_italic = _style_inherits_toggle(doc_obj, p_el, "w:i", qn_fn)

    # Rimuovi tutti i figli tranne w:pPr
    for child in list(p_el):
        if child.tag != W_PPR:
            p_el.remove(child)

    def _make_r_el(tok: InlineToken, custom_base=None):
        r_el = etree.Element(W_R)
        rpr = _build_rpr_for_token(tok, custom_base if custom_base is not None else base_rpr, style_bold, style_italic, qn_fn)
        if tok.rid or tok.href:
            if rpr is None:
                rpr = etree.Element(W_RPR)
            if rpr.find(W_U) is None:
                u_el = etree.SubElement(rpr, W_U)
                u_el.set(W_VAL, "single")
        if rpr is not None and len(rpr) > 0:
            r_el.append(rpr)
        if tok.kind == "br":
            etree.SubElement(r_el, W_BR)
        else:
            t_el = etree.SubElement(r_el, W_T)
            t_el.set(XML_SPACE, "preserve")
            t_el.text = tok.text
        return r_el

    media_idx = 0
    tokens = _coalesce_tokens(tokens)
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.kind == "img":
            if media_idx < len(media_runs):
                p_el.append(media_runs[media_idx])
                media_idx += 1
            i += 1
            continue

        if tok.kind == "text" and (tok.rid or tok.href):
            link_rid = tok.rid
            link_href = tok.href
            if not link_rid and link_href:
                try:
                    link_rid = doc_obj.part.relate_to(link_href, RT.HYPERLINK, is_external=True)
                except Exception:
                    link_rid = ""
            if link_rid:
                hl_el = etree.Element(W_HYPERLINK)
                hl_el.set(R_ID, link_rid)
                orig_hl_rpr = hl_rpr_map.get(link_rid)
                while i < n and tokens[i].kind == "text" and tokens[i].rid == tok.rid and tokens[i].href == tok.href:
                    sub_tok = copy.copy(tokens[i])
                    sub_tok.rid = link_rid
                    hl_el.append(_make_r_el(sub_tok, custom_base=orig_hl_rpr))
                    i += 1
                p_el.append(hl_el)
                continue

        p_el.append(_make_r_el(tok))
        i += 1


def _set_paragraph_heading_style(p_el, tag: str, doc_obj, qn_fn) -> None:
    from lxml import etree

    W_PPR = qn_fn("w:pPr")
    W_PSTYLE = qn_fn("w:pStyle")
    W_VAL = qn_fn("w:val")

    ppr = p_el.find(W_PPR)
    if ppr is None:
        ppr = etree.Element(W_PPR)
        p_el.insert(0, ppr)
    ps = ppr.find(W_PSTYLE)
    if tag.startswith("h"):
        lvl = tag[1]
        # Cerca stile heading compatibile nel documento
        style_id = f"Heading{lvl}"
        try:
            by_name = {s.name.lower(): s.style_id for s in doc_obj.styles if getattr(s, "name", None)}
            for cand in (f"heading {lvl}", f"titolo {lvl}"):
                if cand in by_name:
                    style_id = by_name[cand]
                    break
        except Exception:
            pass
        if ps is None:
            ps = etree.SubElement(ppr, W_PSTYLE)
        ps.set(W_VAL, style_id)
    elif tag == "p" and ps is not None:
        val = (ps.get(W_VAL) or "").lower()
        if val.startswith("heading") or val.startswith("titolo") or val == "title":
            ppr.remove(ps)


def _strip_transient_markers(p_el, qn_fn) -> None:
    for tag_drop in ("w:bookmarkStart", "w:bookmarkEnd", "w:commentRangeStart", "w:commentRangeEnd"):
        for el in list(p_el.findall(qn_fn(tag_drop))):
            p_el.remove(el)


def _rebuild_cell_content(tc_el, tokens: List[InlineToken], doc_obj, qn_fn) -> None:
    from lxml import etree

    W_P = qn_fn("w:p")
    W_PPR = qn_fn("w:pPr")

    # Dividi su <br data-p="1"/> in paragrafi multipli dentro la cella
    groups: List[List[InlineToken]] = [[]]
    for tok in tokens:
        if tok.kind == "br" and tok.p_break:
            groups.append([])
        else:
            groups[-1].append(tok)

    existing_ps = [c for c in tc_el if c.tag == W_P]
    anchor_p = existing_ps[0] if existing_ps else etree.SubElement(tc_el, W_P)

    for idx, grp in enumerate(groups):
        if idx < len(existing_ps):
            target_p = existing_ps[idx]
        else:
            target_p = copy.deepcopy(anchor_p)
            _strip_transient_markers(target_p, qn_fn)
            tc_el.append(target_p)
        _rebuild_paragraph_content(target_p, grp, doc_obj, qn_fn)

    # Rimuovi paragrafi in eccesso
    for extra in existing_ps[len(groups):]:
        tc_el.remove(extra)


def _clone_new_paragraph(tag: str, tokens: List[InlineToken], is_list: bool, sibling_p, doc_obj, qn_fn):
    from lxml import etree

    W_P = qn_fn("w:p")
    W_PPR = qn_fn("w:pPr")
    W_NUMPR = qn_fn("w:numPr")
    if sibling_p is not None:
        new_p = copy.deepcopy(sibling_p)
        _strip_transient_markers(new_p, qn_fn)
    else:
        new_p = etree.Element(W_P)

    if tag.startswith("h"):
        _set_paragraph_heading_style(new_p, tag, doc_obj, qn_fn)
        ppr = new_p.find(W_PPR)
        if ppr is not None:
            np_el = ppr.find(W_NUMPR)
            if np_el is not None:
                ppr.remove(np_el)
    else:
        if sibling_p is not None:
            _set_paragraph_heading_style(new_p, "p", doc_obj, qn_fn)
        if not is_list and sibling_p is not None:
            # Se il fratello e' una lista ma l'utente ha scritto <p data-list="0">, rimuovi numPr;
            # se ha scritto semplicemente <p>...</p> dopo una lista, eredita comunque numPr.
            pass

    _rebuild_paragraph_content(new_p, tokens, doc_obj, qn_fn)
    return new_p


def _sync_table(tbl_el, base_tbl: MirrorBlock, edited_tbl: MirrorBlock, r_map: Dict[str, Any], c_map: Dict[str, Any], doc_obj, qn_fn) -> Tuple[int, int, int]:
    """Sincronizza una singola tabella chirurgicamente per riga/cella. Ritorna (changed_cells, inserted_rows, deleted_rows)."""
    W_TR = qn_fn("w:tr")
    W_TC = qn_fn("w:tc")

    base_rows_by_id = {r.row_id: r for r in base_tbl.rows if r.row_id}
    changed_cells = 0
    inserted_rows = 0
    deleted_rows = 0

    existing_tr_els = [c for c in tbl_el if c.tag == W_TR]
    seen_row_ids = set()
    final_tr_els: List[Any] = []

    def _find_sibling_tr(cur_idx: int):
        if final_tr_els:
            return final_tr_els[-1]
        if existing_tr_els:
            return existing_tr_els[min(cur_idx, len(existing_tr_els) - 1)]
        return None

    for idx, ed_row in enumerate(edited_tbl.rows):
        if ed_row.row_id and ed_row.row_id in base_rows_by_id and ed_row.row_id in r_map:
            seen_row_ids.add(ed_row.row_id)
            tr_el = r_map[ed_row.row_id]
            base_row = base_rows_by_id[ed_row.row_id]
            base_cells_by_id = {c.cell_id: c for c in base_row.cells if c.cell_id}
            tc_els = [c for c in tr_el if c.tag == W_TC]

            for ci, ed_cell in enumerate(ed_row.cells):
                if ed_cell.cell_id and ed_cell.cell_id in base_cells_by_id and ed_cell.cell_id in c_map:
                    base_cell = base_cells_by_id[ed_cell.cell_id]
                    if _canonical_tokens(ed_cell.tokens) != _canonical_tokens(base_cell.tokens):
                        _rebuild_cell_content(c_map[ed_cell.cell_id], ed_cell.tokens, doc_obj, qn_fn)
                        changed_cells += 1
                elif ci < len(tc_els):
                    # Cella senza id: confronta posizionalmente
                    base_cell = base_row.cells[ci] if ci < len(base_row.cells) else None
                    if base_cell is None or _canonical_tokens(ed_cell.tokens) != _canonical_tokens(base_cell.tokens):
                        _rebuild_cell_content(tc_els[ci], ed_cell.tokens, doc_obj, qn_fn)
                        changed_cells += 1
            final_tr_els.append(tr_el)
        else:
            # Nuova riga <tr> clonata dal fratello piu' vicino
            sib_tr = _find_sibling_tr(idx)
            if sib_tr is None:
                continue
            new_tr = copy.deepcopy(sib_tr)
            new_tcs = [c for c in new_tr if c.tag == W_TC]
            for ci, tc_el in enumerate(new_tcs):
                toks = ed_row.cells[ci].tokens if ci < len(ed_row.cells) else []
                _rebuild_cell_content(tc_el, toks, doc_obj, qn_fn)
            final_tr_els.append(new_tr)
            inserted_rows += 1

    for r_id in base_rows_by_id:
        if r_id not in seen_row_ids:
            deleted_rows += 1

    if inserted_rows > 0 or deleted_rows > 0 or [c for c in tbl_el if c.tag == W_TR] != final_tr_els:
        # Preserva tblPr / tblGrid in testa
        for tr_old in [c for c in list(tbl_el) if c.tag == W_TR]:
            tbl_el.remove(tr_old)
        for tr_new in final_tr_els:
            tbl_el.append(tr_new)

    return changed_cells, inserted_rows, deleted_rows


# =============================================================================
# OPERAZIONI CLI: export / sync / locate
# =============================================================================

def export_mirror(
    docx_path: str,
    out_html_path: str,
    meta_path: Optional[str] = None,
    target_path: Optional[str] = None,
    rev: int = 0,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    from docx import Document

    if not os.path.isfile(docx_path):
        return {"ok": False, "error": f"File .docx non trovato: {docx_path}"}

    doc = Document(docx_path)
    eff_target = target_path or docx_path
    doc_name = os.path.basename(eff_target)
    html_text, meta = _build_mirror_html_and_meta(doc, doc_name=doc_name, target_path=eff_target, rev=rev)
    _atomic_write_text(out_html_path, html_text)
    if meta_path:
        _atomic_write_text(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "ok": True,
        "mirrorPath": out_html_path.replace("\\", "/"),
        "metaPath": meta_path.replace("\\", "/") if meta_path else None,
        "totalLines": meta["totalLines"],
        "outlineCount": len(meta["outline"]),
        "rev": int(rev),
        "elapsed_ms": elapsed_ms,
    }


def sync_mirror(base_docx_path: str, mirror_html_path: str, out_docx_path: str) -> Dict[str, Any]:
    t0 = time.perf_counter()
    from docx import Document
    from docx.oxml.ns import qn

    if not os.path.isfile(base_docx_path):
        return {"ok": False, "error": f"File base .docx non trovato: {base_docx_path}"}
    if not os.path.isfile(mirror_html_path):
        return {"ok": False, "error": f"File mirror HTML non trovato: {mirror_html_path}"}

    try:
        raw_html = open(mirror_html_path, "r", encoding="utf-8").read()
    except Exception as exc:
        return {"ok": False, "error": f"Errore lettura mirror HTML: {exc}"}

    edited_blocks, parse_err = _parse_mirror_html(raw_html)
    if parse_err:
        return {"ok": False, "error": parse_err}

    doc = Document(base_docx_path)
    base_blocks, p_map, t_map, r_map, c_map = _extract_body_structure(doc)
    if len(base_blocks) > 0 and len(edited_blocks) == 0:
        return {"ok": False, "error": "Mirror HTML senza blocchi validi: sync rifiutato (fail-safe)."}

    hyperlinks_before = len(doc.element.body.xpath(".//w:hyperlink"))
    base_by_id = {b.block_id: b for b in base_blocks if b.block_id}
    W_SECTPR = qn("w:sectPr")
    W_P = qn("w:p")
    W_TBL = qn("w:tbl")

    changed_paragraphs = 0
    inserted_paragraphs = 0
    deleted_paragraphs = 0
    changed_cells = 0
    inserted_rows = 0
    deleted_rows = 0
    deleted_tables = 0

    seen_ids = set()
    final_body_els: List[Any] = []
    body = doc.element.body
    orig_body_order = [c for c in body if c.tag in (W_P, W_TBL)]
    last_p_el = None

    def _find_sibling_p(cur_idx: int):
        if last_p_el is not None:
            return last_p_el
        for eb in edited_blocks[cur_idx + 1:]:
            if eb.kind == "p" and eb.block_id and eb.block_id in p_map:
                return p_map[eb.block_id]
        for b in base_blocks:
            if b.kind == "p" and b.block_id in p_map:
                return p_map[b.block_id]
        return None

    for idx, ed_b in enumerate(edited_blocks):
        if ed_b.kind == "p":
            if ed_b.block_id and ed_b.block_id in base_by_id and ed_b.block_id in p_map:
                seen_ids.add(ed_b.block_id)
                base_b = base_by_id[ed_b.block_id]
                p_el = p_map[ed_b.block_id]
                tag_changed = ed_b.tag != base_b.tag
                toks_changed = _canonical_tokens(ed_b.tokens) != _canonical_tokens(base_b.tokens)
                if tag_changed or toks_changed:
                    if tag_changed:
                        _set_paragraph_heading_style(p_el, ed_b.tag, doc, qn)
                    if toks_changed:
                        _rebuild_paragraph_content(p_el, ed_b.tokens, doc, qn)
                    changed_paragraphs += 1
                final_body_els.append(p_el)
                last_p_el = p_el
            else:
                sib_p = _find_sibling_p(idx)
                new_p = _clone_new_paragraph(ed_b.tag, ed_b.tokens, ed_b.is_list, sib_p, doc, qn)
                final_body_els.append(new_p)
                last_p_el = new_p
                inserted_paragraphs += 1
        elif ed_b.kind == "table":
            if ed_b.block_id and ed_b.block_id in base_by_id and ed_b.block_id in t_map:
                seen_ids.add(ed_b.block_id)
                base_tbl = base_by_id[ed_b.block_id]
                tbl_el = t_map[ed_b.block_id]
                cc, ir, dr = _sync_table(tbl_el, base_tbl, ed_b, r_map, c_map, doc, qn)
                changed_cells += cc
                inserted_rows += ir
                deleted_rows += dr
                final_body_els.append(tbl_el)

    for b in base_blocks:
        if b.block_id not in seen_ids:
            if b.kind == "p":
                deleted_paragraphs += 1
            elif b.kind == "table":
                deleted_tables += 1

    reordered = (len(final_body_els) == len(orig_body_order)) and any(
        a is not b for a, b in zip(orig_body_order, final_body_els)
    )
    total_changes = (
        changed_paragraphs + inserted_paragraphs + deleted_paragraphs
        + changed_cells + inserted_rows + deleted_rows + deleted_tables
        + (1 if reordered else 0)
    )

    if total_changes == 0:
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "ok": True,
            "noop": True,
            "total_changes": 0,
            "changed_paragraphs": 0,
            "inserted_paragraphs": 0,
            "deleted_paragraphs": 0,
            "changed_cells": 0,
            "inserted_rows": 0,
            "deleted_rows": 0,
            "deleted_tables": 0,
            "reordered": False,
            "hyperlinks_before": hyperlinks_before,
            "hyperlinks_after": hyperlinks_before,
            "elapsed_ms": elapsed_ms,
        }

    # Aggiorna il body mantenendo <w:sectPr> sempre in coda
    if inserted_paragraphs > 0 or deleted_paragraphs > 0 or deleted_tables > 0 or reordered:
        sect_prs = [c for c in list(body) if c.tag == W_SECTPR]
        for child in list(body):
            if child.tag in (W_P, W_TBL, W_SECTPR):
                body.remove(child)
        for el in final_body_els:
            body.append(el)
        for sp in sect_prs:
            body.append(sp)

    hyperlinks_after = len(doc.element.body.xpath(".//w:hyperlink"))
    _atomic_save_docx(doc, out_docx_path)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "ok": True,
        "noop": False,
        "total_changes": total_changes,
        "changed_paragraphs": changed_paragraphs,
        "inserted_paragraphs": inserted_paragraphs,
        "deleted_paragraphs": deleted_paragraphs,
        "changed_cells": changed_cells,
        "inserted_rows": inserted_rows,
        "deleted_rows": deleted_rows,
        "deleted_tables": deleted_tables,
        "reordered": reordered,
        "hyperlinks_before": hyperlinks_before,
        "hyperlinks_after": hyperlinks_after,
        "elapsed_ms": elapsed_ms,
    }


def locate_in_mirror(mirror_path: str, meta_path: Optional[str], query: str, heading: str = "") -> Dict[str, Any]:
    if not os.path.isfile(mirror_path):
        return {"ok": False, "error": f"Mirror non trovato: {mirror_path}"}
    meta = None
    if meta_path and os.path.isfile(meta_path):
        try:
            meta = json.loads(open(meta_path, "r", encoding="utf-8").read())
        except Exception:
            meta = None

    raw_lines = open(mirror_path, "r", encoding="utf-8").read().splitlines()
    q_low = _norm_text(query).strip().lower()
    h_low = _norm_text(heading).strip().lower()

    start_lim, end_lim = 1, len(raw_lines)
    if meta and h_low:
        for item in meta.get("outline") or []:
            if h_low in _norm_text(item.get("title", "")).lower():
                start_lim = int(item.get("startLine") or 1)
                end_lim = int(item.get("endLine") or len(raw_lines))
                break

    matches: List[Dict[str, Any]] = []
    if meta and isinstance(meta.get("lineIndex"), list):
        for entry in meta["lineIndex"]:
            ln = int(entry.get("line") or 0)
            if ln < start_lim or ln > end_lim:
                continue
            if not q_low or q_low in _norm_text(entry.get("text", "")).lower():
                matches.append({
                    "line": ln,
                    "id": entry.get("id"),
                    "text": entry.get("text"),
                    "html": raw_lines[ln - 1] if 1 <= ln <= len(raw_lines) else "",
                })
    else:
        for ln in range(start_lim, end_lim + 1):
            line = raw_lines[ln - 1]
            if not q_low or q_low in _norm_text(re.sub(r"<[^>]+>", "", line)).lower():
                matches.append({"line": ln, "html": line})

    return {"ok": True, "matches": matches[:50], "totalLines": len(raw_lines)}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Mirror HTML semantico <-> OOXML .docx (export, sync, locate).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="Esporta .docx -> .mirror.html (+ .mirror.meta.json)")
    p_exp.add_argument("--docx", required=True)
    p_exp.add_argument("--out", required=True)
    p_exp.add_argument("--meta")
    p_exp.add_argument("--target-path")
    p_exp.add_argument("--rev", type=int, default=0)
    p_exp.add_argument("--json", action="store_true")

    p_syn = sub.add_parser("sync", help="Diff chirurgico per id da .mirror.html -> .docx")
    p_syn.add_argument("--base-docx", required=True)
    p_syn.add_argument("--mirror", required=True)
    p_syn.add_argument("--out", required=True)
    p_syn.add_argument("--json", action="store_true")

    p_loc = sub.add_parser("locate", help="Trova righe nel .mirror.html per testo o sezione")
    p_loc.add_argument("--mirror", required=True)
    p_loc.add_argument("--meta")
    p_loc.add_argument("--query", default="")
    p_loc.add_argument("--heading", default="")
    p_loc.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "export":
        res = export_mirror(args.docx, args.out, meta_path=args.meta, target_path=args.target_path, rev=args.rev)
    elif args.cmd == "sync":
        res = sync_mirror(args.base_docx, args.mirror, args.out)
    else:
        res = locate_in_mirror(args.mirror, args.meta, args.query, args.heading)

    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
