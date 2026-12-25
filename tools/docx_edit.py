#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/docx_edit.py
------------------
Motore chirurgico universale per modifiche live su documenti Word (.docx).

Due modalita':
1. --live (default se --file non e' specificato):
   Solo stdlib Python (~40ms startup, zero import python-docx/lxml).
   Invia POST http://127.0.0.1:3016/api/docx/ops con optimistic refresh immediato
   sulla Finestra di anteprima e riconciliazione atomica della bozza OOXML in background.

2. --file <percorso.docx>:
   Esegue le operazioni OOXML chirurgicamente in-place preserving al 100%
   stili, run inline, margini, tabelle, header/footer e <w:hyperlink> (con relazioni r:id).
   Salvataggio atomico (tmp + os.replace) con verifica integrita'.
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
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

DEFAULT_SIDECAR_URL = os.environ.get("BACKOFFICE_SIDECAR_URL", "http://127.0.0.1:3016").rstrip("/")
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

# Mappa caratteri tipografici <-> ASCII per matching tollerante senza alterare il documento originale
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


def _norm_text(s: str) -> str:
    return (s or "").translate(_NORM_TRANS)


def _find_all_norm(haystack: str, needle: str, case_sensitive: bool = True) -> List[Tuple[int, int]]:
    """Trova tutti gli span (start, end) in `haystack` usando matching normalizzato."""
    if not needle:
        return []
    h = _norm_text(haystack)
    n = _norm_text(needle)
    if not case_sensitive:
        h = h.lower()
        n = n.lower()
    spans: List[Tuple[int, int]] = []
    pos = 0
    step = max(1, len(n))
    while True:
        idx = h.find(n, pos)
        if idx == -1:
            break
        spans.append((idx, idx + len(n)))
        pos = idx + step
    return spans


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
    s = val.strip()
    low = s.lower()
    if low in _HIGHLIGHT_ALIASES:
        return _HIGHLIGHT_ALIASES[low]
    for h in _VALID_HIGHLIGHTS:
        if h.lower() == low:
            return h
    return None


def _filter_spans_by_occurrence(spans: List[Tuple[int, int]], occurrence: str) -> List[Tuple[int, int]]:
    if not spans:
        return []
    occ = (occurrence or "all").strip().lower()
    if occ == "first":
        return [spans[0]]
    if occ == "last":
        return [spans[-1]]
    return spans


def _selection_lines(selection: Optional[Dict[str, Any]]) -> List[str]:
    if not selection or not isinstance(selection, dict):
        return []
    raw = str(selection.get("text") or "")
    if not raw.strip():
        return []
    return [line.strip() for line in re.split(r"\r?\n", raw) if line.strip()]


def _has_explicit_scope(op: Dict[str, Any]) -> bool:
    if not op or not isinstance(op, dict):
        return False
    if op.get("section") or op.get("contains") or op.get("equals"):
        return True
    c_any = op.get("contains_any")
    if isinstance(c_any, list) and any(str(x).strip() for x in c_any):
        return True
    if op.get("paragraph_index") is not None:
        return True
    if op.get("find") is not None and str(op.get("find")).strip() != "":
        return True
    return False


# =============================================================================
# MOTORE OOXML LOCALE (import lazy python-docx/lxml)
# =============================================================================

def _apply_local_ops(file_path: str, ops: List[Dict[str, Any]], selection: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    t0 = time.perf_counter()
    from lxml import etree
    from docx import Document
    from docx.oxml.ns import qn

    if not os.path.isfile(file_path):
        return {"ok": False, "error": f"File non trovato: {file_path}", "applied_count": 0}

    W_R = qn("w:r")
    W_T = qn("w:t")
    W_P = qn("w:p")
    W_PPR = qn("w:pPr")
    W_RPR = qn("w:rPr")
    W_PSTYLE = qn("w:pStyle")
    W_HYPERLINK = qn("w:hyperlink")
    W_VAL = qn("w:val")
    W_COLOR = qn("w:color")
    W_HIGHLIGHT = qn("w:highlight")
    W_RFONTS = qn("w:rFonts")
    W_SZ = qn("w:sz")
    W_SZCS = qn("w:szCs")
    W_U = qn("w:u")

    def get_run_text(r_el) -> str:
        parts = []
        for child in r_el:
            if child.tag == W_T and child.text:
                parts.append(child.text)
        return "".join(parts)

    def set_run_text(r_el, text: str) -> None:
        for old_t in list(r_el.findall(W_T)):
            r_el.remove(old_t)
        t_el = etree.SubElement(r_el, W_T)
        if text != text.strip() or "  " in text or "\t" in text or "\n" in text:
            t_el.set(XML_SPACE, "preserve")
        else:
            t_el.set(XML_SPACE, "preserve")
        t_el.text = text

    def get_para_full_text(p_el) -> str:
        return "".join((t.text or "") for t in p_el.xpath(".//w:t"))

    def ensure_rpr(r_el):
        rpr = r_el.find(W_RPR)
        if rpr is None:
            rpr = etree.Element(W_RPR)
            r_el.insert(0, rpr)
        return rpr

    def _is_toggle_on(rpr, tag_name: str) -> bool:
        if rpr is None:
            return False
        el = rpr.find(qn(tag_name))
        if el is None:
            return False
        val = el.get(W_VAL)
        return val is None or val.lower() not in ("0", "false", "off")

    def snapshot_paragraph_preview(p_el) -> Dict[str, Any]:
        runs_out: List[Dict[str, Any]] = []
        for r_el in p_el.findall(W_R):
            txt = get_run_text(r_el)
            if not txt:
                continue
            rpr = r_el.find(W_RPR)
            runs_out.append({
                "text": txt[:240],
                "bold": _is_toggle_on(rpr, "w:b"),
                "italic": _is_toggle_on(rpr, "w:i"),
            })
        return {
            "text": get_para_full_text(p_el)[:240],
            "runs": runs_out,
        }

    def set_toggle_prop(rpr, tag_names: Tuple[str, ...], enabled: bool) -> None:
        for tname in tag_names:
            q = qn(tname)
            el = rpr.find(q)
            if enabled:
                if el is None:
                    etree.SubElement(rpr, q)
                else:
                    if W_VAL in el.attrib:
                        del el.attrib[W_VAL]
            else:
                if el is None:
                    el = etree.SubElement(rpr, q)
                el.set(W_VAL, "0")

    def apply_style_to_run(r_el, style_spec: Dict[str, Any]) -> bool:
        changed = False
        rpr = ensure_rpr(r_el)
        if style_spec.get("bold") is not None:
            set_toggle_prop(rpr, ("w:b", "w:bCs"), bool(style_spec["bold"]))
            changed = True
        if style_spec.get("italic") is not None:
            set_toggle_prop(rpr, ("w:i", "w:iCs"), bool(style_spec["italic"]))
            changed = True
        if style_spec.get("strike") is not None:
            set_toggle_prop(rpr, ("w:strike",), bool(style_spec["strike"]))
            changed = True
        if style_spec.get("underline") is not None:
            u_el = rpr.find(W_U)
            if bool(style_spec["underline"]):
                if u_el is None:
                    u_el = etree.SubElement(rpr, W_U)
                u_el.set(W_VAL, "single")
            else:
                if u_el is None:
                    u_el = etree.SubElement(rpr, W_U)
                u_el.set(W_VAL, "none")
            changed = True
        if style_spec.get("color"):
            hx = _normalize_color_hex(str(style_spec["color"]))
            if hx:
                c_el = rpr.find(W_COLOR)
                if c_el is None:
                    c_el = etree.SubElement(rpr, W_COLOR)
                c_el.set(W_VAL, hx)
                for attr in list(c_el.attrib.keys()):
                    if attr != W_VAL:
                        del c_el.attrib[attr]
                changed = True
        if style_spec.get("highlight") is not None:
            raw_hl = str(style_spec["highlight"])
            hl_val = _normalize_highlight(raw_hl)
            if hl_val:
                hl_el = rpr.find(W_HIGHLIGHT)
                if hl_val == "none":
                    if hl_el is not None:
                        rpr.remove(hl_el)
                else:
                    if hl_el is None:
                        hl_el = etree.SubElement(rpr, W_HIGHLIGHT)
                    hl_el.set(W_VAL, hl_val)
                changed = True
        if style_spec.get("font_name"):
            fname = str(style_spec["font_name"]).strip()
            if fname:
                rf = rpr.find(W_RFONTS)
                if rf is None:
                    rf = etree.SubElement(rpr, W_RFONTS)
                for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
                    rf.set(qn(attr), fname)
                changed = True
        if style_spec.get("font_size") is not None:
            try:
                pts = float(style_spec["font_size"])
                if pts > 0:
                    half_pts = str(int(round(pts * 2)))
                    sz = rpr.find(W_SZ)
                    if sz is None:
                        sz = etree.SubElement(rpr, W_SZ)
                    sz.set(W_VAL, half_pts)
                    szcs = rpr.find(W_SZCS)
                    if szcs is None:
                        szcs = etree.SubElement(rpr, W_SZCS)
                    szcs.set(W_VAL, half_pts)
                    changed = True
            except (TypeError, ValueError):
                pass
        return changed

    def extract_style_spec(op: Dict[str, Any]) -> Dict[str, Any]:
        keys = ("bold", "italic", "underline", "strike", "color", "highlight", "font_name", "font_size")
        return {k: op[k] for k in keys if k in op and op[k] is not None}

    def get_heading_level(p_el) -> Optional[int]:
        ppr = p_el.find(W_PPR)
        if ppr is not None:
            ps = ppr.find(W_PSTYLE)
            if ps is not None:
                val = (ps.get(W_VAL) or "").strip()
                m = re.match(r"^(?:heading|titolo|title)\s*(\d+)$", val, re.IGNORECASE)
                if m:
                    return int(m.group(1))
                if val.lower() in ("title", "titolo"):
                    return 0
                if val.lower() in ("subtitle", "sottotitolo"):
                    return 1
        txt = get_para_full_text(p_el).strip()
        if txt and len(txt) <= 120:
            # Rilevamento titolo numerato solo se stile non esplicito (conservativo)
            m_num = re.match(r"^(\d+(?:\.\d+)*)\.\s+\S", txt)
            if m_num:
                # Verifica che il paragrafo non sia un corpo lungo con punto
                if not txt.endswith(".") or len(txt) <= 85:
                    return m_num.group(1).count(".") + 1
        return None

    def get_run_groups(p_el, include_hyperlinks: bool = False) -> List[Tuple[Any, List[Any]]]:
        """Restituisce gruppi di nodi (parent, [w:r contigui]) senza attraversare hyperlink."""
        groups: List[Tuple[Any, List[Any]]] = []
        cur: List[Any] = []
        for child in list(p_el):
            if child.tag == W_R:
                cur.append(child)
            else:
                if cur:
                    groups.append((p_el, cur))
                    cur = []
                if include_hyperlinks and child.tag == W_HYPERLINK:
                    hl_runs = [sub for sub in list(child) if sub.tag == W_R]
                    if hl_runs:
                        groups.append((child, hl_runs))
        if cur:
            groups.append((p_el, cur))
        return groups

    def count_hyperlinks(doc_obj) -> int:
        return len(doc_obj.element.body.xpath(".//w:hyperlink"))

    def resolve_section_range(paragraphs, section_query: str) -> Optional[Tuple[int, int]]:
        sq = _norm_text(section_query).strip().lower()
        if not sq:
            return None
        start_idx = None
        start_lvl = None
        for i, p in enumerate(paragraphs):
            txt_norm = _norm_text(get_para_full_text(p._p)).strip().lower()
            if sq in txt_norm:
                lvl = get_heading_level(p._p)
                if start_idx is None:
                    start_idx = i
                    start_lvl = lvl
                    if lvl is not None:
                        break
        if start_idx is None:
            return None
        end_idx = len(paragraphs)
        for j in range(start_idx + 1, len(paragraphs)):
            lvl_j = get_heading_level(paragraphs[j]._p)
            if lvl_j is not None:
                if start_lvl is None or lvl_j <= start_lvl:
                    end_idx = j
                    break
        return (start_idx, end_idx)

    def _all_candidate_paragraphs(doc_obj, include_tables: bool = True) -> List[Any]:
        pool = list(doc_obj.paragraphs)
        if include_tables:
            seen = {id(p._p) for p in pool}
            for tbl in doc_obj.tables:
                for row in tbl.rows:
                    for cell in row.cells:
                        for p in cell.paragraphs:
                            if id(p._p) not in seen:
                                seen.add(id(p._p))
                                pool.append(p)
        return pool

    def _line_matches_para(line_norm_low: str, para_norm_low: str) -> bool:
        if not line_norm_low or not para_norm_low:
            return False
        return line_norm_low in para_norm_low or para_norm_low in line_norm_low

    def resolve_selection_targets(doc_obj, op: Dict[str, Any], sel: Optional[Dict[str, Any]]) -> List[Tuple[Any, Optional[str]]]:
        sel_lines = _selection_lines(sel)
        if not sel_lines:
            return []
        include_tables = bool(op.get("in_tables", True))
        candidates = _all_candidate_paragraphs(doc_obj, include_tables=include_tables)
        norm_texts = [_norm_text(get_para_full_text(p._p)).strip() for p in candidates]

        if len(sel_lines) >= 2:
            sel_norm_low = [_norm_text(line).strip().lower() for line in sel_lines]
            non_empty = [
                (p, txt, txt.lower())
                for p, txt in zip(candidates, norm_texts)
                if txt
            ]
            # 1. Cerca match contiguo ordinato tra i paragrafi non vuoti
            matched_seq: Optional[List[Tuple[Any, Optional[str]]]] = None
            n_sel = len(sel_norm_low)
            for i in range(0, len(non_empty) - n_sel + 1):
                ok = True
                for k in range(n_sel):
                    if not _line_matches_para(sel_norm_low[k], non_empty[i + k][2]):
                        ok = False
                        break
                if ok:
                    pairs: List[Tuple[Any, Optional[str]]] = []
                    for k in range(n_sel):
                        p_obj, _p_txt, p_low = non_empty[i + k]
                        full_match = (p_low == sel_norm_low[k]) or (p_low in sel_norm_low[k])
                        pairs.append((p_obj, None if full_match else sel_lines[k]))
                    matched_seq = pairs
                    break
            if matched_seq is not None:
                return matched_seq

            # 2. Fallback: sottosequenza ordinata sui paragrafi non vuoti
            sub_pairs: List[Tuple[Any, Optional[str]]] = []
            cursor = 0
            for k, s_low in enumerate(sel_norm_low):
                for j in range(cursor, len(non_empty)):
                    p_obj, _p_txt, p_low = non_empty[j]
                    if _line_matches_para(s_low, p_low):
                        full_match = (p_low == s_low) or (p_low in s_low)
                        sub_pairs.append((p_obj, None if full_match else sel_lines[k]))
                        cursor = j + 1
                        break
            if sub_pairs:
                return sub_pairs

            # 3. Fallback: qualsiasi paragrafo che contiene una delle righe selezionate (mai tutto il doc)
            any_pairs: List[Tuple[Any, Optional[str]]] = []
            for p_obj, _p_txt, p_low in non_empty:
                for k, s_low in enumerate(sel_norm_low):
                    if s_low and s_low in p_low:
                        full_match = (p_low == s_low)
                        any_pairs.append((p_obj, None if full_match else sel_lines[k]))
                        break
            return any_pairs

        # Selezione su riga singola
        needle = sel_lines[0]
        needle_low = _norm_text(needle).strip().lower()
        block_text = str((sel or {}).get("blockText") or "").strip()
        heading_q = str((sel or {}).get("heading") or "").strip()
        matched: List[Any] = []

        if block_text:
            bt_low = _norm_text(block_text).strip().lower()
            matched = [
                p for p, txt in zip(candidates, norm_texts)
                if txt.lower() == bt_low and needle_low in txt.lower()
            ]
        if not matched and heading_q:
            rng = resolve_section_range(list(doc_obj.paragraphs), heading_q)
            if rng is not None:
                sec_pool = list(doc_obj.paragraphs)[rng[0] : rng[1]]
                matched = [
                    p for p in sec_pool
                    if needle_low in _norm_text(get_para_full_text(p._p)).strip().lower()
                ]
        if not matched:
            matched = [
                p for p, txt in zip(candidates, norm_texts)
                if needle_low in txt.lower()
            ]

        return [
            (p, None if _norm_text(get_para_full_text(p._p)).strip().lower() == needle_low else needle)
            for p in matched
        ]

    def select_target_paragraphs(doc_obj, op: Dict[str, Any], sel: Optional[Dict[str, Any]]) -> List[Any]:
        paragraphs = list(doc_obj.paragraphs)
        include_tables = bool(op.get("in_tables", True))
        include_heading = bool(op.get("include_heading", False))

        # 1. paragraph_index esplicito
        if op.get("paragraph_index") is not None:
            pidx = int(op["paragraph_index"])
            if 0 <= pidx < len(paragraphs):
                return [paragraphs[pidx]]
            return []

        # 2. Scope di sezione (opzionale)
        section_q = op.get("section")
        if not section_q and op.get("use_selection") and sel and sel.get("heading"):
            section_q = sel["heading"]

        pool: List[Any]
        if section_q:
            rng = resolve_section_range(paragraphs, str(section_q))
            if rng is not None:
                start_i = rng[0] if include_heading else rng[0] + 1
                pool = paragraphs[start_i : rng[1]]
            else:
                pool = paragraphs
        else:
            pool = _all_candidate_paragraphs(doc_obj, include_tables=include_tables)

        # 3. Filtri equals / contains
        eq_q = op.get("equals")
        if eq_q:
            eq_norm = _norm_text(str(eq_q)).strip().lower()
            pool = [p for p in pool if _norm_text(get_para_full_text(p._p)).strip().lower() == eq_norm]

        contains_q = op.get("contains")
        if contains_q:
            c_norm = _norm_text(str(contains_q)).strip().lower()
            pool = [p for p in pool if c_norm in _norm_text(get_para_full_text(p._p)).lower()]

        contains_any = op.get("contains_any")
        if isinstance(contains_any, list) and contains_any:
            needles = [_norm_text(str(x)).strip().lower() for x in contains_any if str(x).strip()]
            if needles:
                pool = [
                    p for p in pool
                    if any(n in _norm_text(get_para_full_text(p._p)).lower() for n in needles)
                ]

        return pool

    def format_span_in_group(parent, run_group: List[Any], start: int, end: int, style_spec: Dict[str, Any]) -> bool:
        """Applica style_spec allo span carattere [start, end) su una lista contigua di <w:r>."""
        texts = [get_run_text(r) for r in run_group]
        cursor = 0
        covered = []
        for ri, txt in enumerate(texts):
            r_start = cursor
            r_end = cursor + len(txt)
            cursor = r_end
            if r_end <= start or r_start >= end:
                continue
            covered.append((ri, max(start, r_start) - r_start, min(end, r_end) - r_start))
        if not covered:
            return False

        new_map: Dict[int, List[Any]] = {}
        changed_any = False
        for ri, s_off, e_off in covered:
            r_el = run_group[ri]
            txt = texts[ri]
            parts = []
            if s_off > 0:
                r_pre = copy.deepcopy(r_el)
                set_run_text(r_pre, txt[:s_off])
                parts.append(r_pre)
            r_mid = copy.deepcopy(r_el)
            set_run_text(r_mid, txt[s_off:e_off])
            if apply_style_to_run(r_mid, style_spec):
                changed_any = True
            parts.append(r_mid)
            if e_off < len(txt):
                r_post = copy.deepcopy(r_el)
                set_run_text(r_post, txt[e_off:])
                parts.append(r_post)

            insert_idx = list(parent).index(r_el)
            for off, new_r in enumerate(parts):
                parent.insert(insert_idx + off, new_r)
            parent.remove(r_el)
            new_map[ri] = parts

        updated = []
        for ri, r_el in enumerate(run_group):
            if ri in new_map:
                updated.extend(new_map[ri])
            else:
                updated.append(r_el)
        run_group[:] = updated
        return changed_any

    def replace_span_in_group(parent, run_group: List[Any], start: int, end: int, replacement: str, style_spec: Dict[str, Any]) -> bool:
        """Sostituisce lo span carattere [start, end) con `replacement` preservando stile del primo run del match."""
        texts = [get_run_text(r) for r in run_group]
        cursor = 0
        covered = []
        for ri, txt in enumerate(texts):
            r_start = cursor
            r_end = cursor + len(txt)
            cursor = r_end
            if r_end <= start or r_start >= end:
                continue
            covered.append((ri, max(start, r_start) - r_start, min(end, r_end) - r_start))
        if not covered:
            return False

        first_ri = covered[0][0]
        last_ri = covered[-1][0]
        new_map: Dict[int, List[Any]] = {}

        for ri, s_off, e_off in covered:
            r_el = run_group[ri]
            txt = texts[ri]
            parts = []
            if ri == first_ri and ri == last_ri:
                if s_off > 0:
                    r_pre = copy.deepcopy(r_el)
                    set_run_text(r_pre, txt[:s_off])
                    parts.append(r_pre)
                r_mid = copy.deepcopy(r_el)
                set_run_text(r_mid, replacement)
                if style_spec:
                    apply_style_to_run(r_mid, style_spec)
                parts.append(r_mid)
                if e_off < len(txt):
                    r_post = copy.deepcopy(r_el)
                    set_run_text(r_post, txt[e_off:])
                    parts.append(r_post)
            elif ri == first_ri:
                if s_off > 0:
                    r_pre = copy.deepcopy(r_el)
                    set_run_text(r_pre, txt[:s_off])
                    parts.append(r_pre)
                r_mid = copy.deepcopy(r_el)
                set_run_text(r_mid, replacement)
                if style_spec:
                    apply_style_to_run(r_mid, style_spec)
                parts.append(r_mid)
            elif ri == last_ri:
                if e_off < len(txt):
                    r_post = copy.deepcopy(r_el)
                    set_run_text(r_post, txt[e_off:])
                    parts.append(r_post)
            # middle runs are removed (parts remains empty)

            insert_idx = list(parent).index(r_el)
            for off, new_r in enumerate(parts):
                parent.insert(insert_idx + off, new_r)
            parent.remove(r_el)
            new_map[ri] = parts

        updated = []
        for ri, r_el in enumerate(run_group):
            if ri in new_map:
                updated.extend(new_map[ri])
            else:
                updated.append(r_el)
        run_group[:] = updated
        return True

    def replace_whole_paragraph_text(p_el, new_text: str, style_spec: Dict[str, Any]) -> None:
        runs = [c for c in list(p_el) if c.tag == W_R]
        if runs:
            r0 = runs[0]
            set_run_text(r0, new_text)
            if style_spec:
                apply_style_to_run(r0, style_spec)
            for extra in runs[1:]:
                p_el.remove(extra)
            # Rimuove eventuali hyperlink residui se si sovrascrive l'intero paragrafo
            for hl in list(p_el.findall(W_HYPERLINK)):
                p_el.remove(hl)
        else:
            r_el = etree.SubElement(p_el, W_R)
            set_run_text(r_el, new_text)
            if style_spec:
                apply_style_to_run(r_el, style_spec)

    doc = Document(file_path)
    hyperlinks_before = count_hyperlinks(doc)
    paragraphs_before = len(doc.paragraphs)
    tables_before = len(doc.tables)

    ops_results: List[Dict[str, Any]] = []
    total_applied = 0
    modified_p_els: List[Any] = []
    modified_p_ids = set()

    def track_modified_p(p_el) -> None:
        if p_el is None:
            return
        pid = id(p_el)
        if pid not in modified_p_ids:
            modified_p_ids.add(pid)
            modified_p_els.append(p_el)

    for idx_op, op in enumerate(ops):
        op_type = str(op.get("op") or op.get("type") or "").strip().lower()
        res_entry: Dict[str, Any] = {"index": idx_op, "op": op_type, "applied": 0}
        style_spec = extract_style_spec(op)
        include_hl = bool(op.get("include_hyperlinks", False))
        occurrence = str(op.get("occurrence") or "all").lower()
        case_sensitive = bool(op.get("case_sensitive", True))

        has_explicit = _has_explicit_scope(op)
        sel_lines = _selection_lines(selection)
        if op.get("use_selection") and not has_explicit and not sel_lines:
            res_entry["error"] = "Nessuna selezione attiva disponibile per --selection."
            ops_results.append(res_entry)
            continue
        if op_type in ("format_text", "replace_paragraph", "delete_paragraph") and not op.get("all_document") and not op.get("use_selection") and not has_explicit:
            res_entry["error"] = (
                f"Scope mancante per {op_type}: specifica --section, --contains, --equals, "
                "--find, --paragraph-index oppure --all-document."
            )
            ops_results.append(res_entry)
            continue

        if op_type == "format_text":
            if not style_spec:
                res_entry["error"] = "Nessuno stile specificato per format_text"
                ops_results.append(res_entry)
                continue

            matches_found = 0
            if op.get("use_selection") and not has_explicit:
                sel_pairs = resolve_selection_targets(doc, op, selection)
                for p, sub_find in sel_pairs:
                    p_el = p._p
                    p_changed = False
                    groups = get_run_groups(p_el, include_hyperlinks=include_hl)
                    if sub_find:
                        for parent, grp in groups:
                            full = "".join(get_run_text(r) for r in grp)
                            spans = _filter_spans_by_occurrence(
                                _find_all_norm(full, str(sub_find), case_sensitive=case_sensitive),
                                occurrence,
                            )
                            for s_i, e_i in reversed(spans):
                                if format_span_in_group(parent, grp, s_i, e_i, style_spec):
                                    matches_found += 1
                                    p_changed = True
                    else:
                        for _, grp in groups:
                            for r_el in grp:
                                if not get_run_text(r_el):
                                    continue
                                if apply_style_to_run(r_el, style_spec):
                                    matches_found += 1
                                    p_changed = True
                    if p_changed:
                        track_modified_p(p_el)
            else:
                find_str = op.get("find")
                targets = select_target_paragraphs(doc, op, selection)
                for p in targets:
                    p_el = p._p
                    p_changed = False
                    groups = get_run_groups(p_el, include_hyperlinks=include_hl)
                    if find_str:
                        for parent, grp in groups:
                            full = "".join(get_run_text(r) for r in grp)
                            spans = _filter_spans_by_occurrence(
                                _find_all_norm(full, str(find_str), case_sensitive=case_sensitive),
                                occurrence,
                            )
                            # Applica in ordine inverso per non invalidare gli offset
                            for s_i, e_i in reversed(spans):
                                if format_span_in_group(parent, grp, s_i, e_i, style_spec):
                                    matches_found += 1
                                    p_changed = True
                    else:
                        for _, grp in groups:
                            for r_el in grp:
                                if not get_run_text(r_el):
                                    continue
                                if apply_style_to_run(r_el, style_spec):
                                    matches_found += 1
                                    p_changed = True
                    if p_changed:
                        track_modified_p(p_el)
            res_entry["applied"] = matches_found
            total_applied += matches_found

        elif op_type == "replace_text":
            find_str = op.get("find")
            replace_str = str(op.get("replace") if op.get("replace") is not None else op.get("text", ""))
            if not find_str and op.get("use_selection"):
                if len(sel_lines) > 1:
                    res_entry["error"] = "replace_text con selezione multi-paragrafo non supportato: usa replace_paragraph o specifica --find."
                    ops_results.append(res_entry)
                    continue
                if len(sel_lines) == 1:
                    find_str = sel_lines[0]
            if not find_str:
                res_entry["error"] = "Parametro 'find' mancante per replace_text"
                ops_results.append(res_entry)
                continue

            if op.get("use_selection") and not op.get("section") and not op.get("contains") and not op.get("contains_any") and not op.get("equals") and op.get("paragraph_index") is None:
                targets = [p for p, _ in resolve_selection_targets(doc, op, selection)]
            else:
                targets = select_target_paragraphs(doc, op, selection)
            replaced = 0
            for p in targets:
                p_el = p._p
                p_changed = False
                groups = get_run_groups(p_el, include_hyperlinks=include_hl)
                for parent, grp in groups:
                    full = "".join(get_run_text(r) for r in grp)
                    spans = _filter_spans_by_occurrence(
                        _find_all_norm(full, str(find_str), case_sensitive=case_sensitive),
                        occurrence,
                    )
                    for s_i, e_i in reversed(spans):
                        if replace_span_in_group(parent, grp, s_i, e_i, replace_str, style_spec):
                            replaced += 1
                            p_changed = True
                if p_changed:
                    track_modified_p(p_el)
            res_entry["applied"] = replaced
            total_applied += replaced

        elif op_type == "replace_paragraph":
            new_text = op.get("text")
            if new_text is None:
                res_entry["error"] = "Parametro 'text' mancante per replace_paragraph"
                ops_results.append(res_entry)
                continue
            if op.get("use_selection") and not has_explicit:
                targets = [p for p, _ in resolve_selection_targets(doc, op, selection)]
            else:
                targets = select_target_paragraphs(doc, op, selection)
            if not targets:
                res_entry["error"] = "Paragrafo target non trovato"
                ops_results.append(res_entry)
                continue
            # Se multipli senza 'all', prendi il primo
            if occurrence == "last":
                targets = [targets[-1]]
            elif occurrence != "all":
                targets = [targets[0]]
            for p in targets:
                replace_whole_paragraph_text(p._p, str(new_text), style_spec)
                track_modified_p(p._p)
                res_entry["applied"] += 1
            total_applied += res_entry["applied"]

        elif op_type == "insert_paragraph":
            new_text = str(op.get("text", ""))
            position = str(op.get("position") or "after").strip().lower()
            if op.get("use_selection") and not has_explicit:
                targets = [p for p, _ in resolve_selection_targets(doc, op, selection)]
            else:
                targets = select_target_paragraphs(doc, op, selection)
            if targets:
                anchor = targets[0]._p if position == "before" else targets[-1]._p
                new_p = copy.deepcopy(anchor)
                # Rimuovi bookmark/comment range dal clone
                for tag_drop in ("w:bookmarkStart", "w:bookmarkEnd", "w:commentRangeStart", "w:commentRangeEnd"):
                    for el in list(new_p.findall(qn(tag_drop))):
                        new_p.remove(el)
                replace_whole_paragraph_text(new_p, new_text, style_spec)
                parent = anchor.getparent()
                ins_idx = list(parent).index(anchor) + (0 if position == "before" else 1)
                parent.insert(ins_idx, new_p)
                track_modified_p(new_p)
                res_entry["applied"] = 1
                total_applied += 1
            elif op.get("section") is None and op.get("contains") is None and op.get("paragraph_index") is None:
                new_p_obj = doc.add_paragraph()
                replace_whole_paragraph_text(new_p_obj._p, new_text, style_spec)
                track_modified_p(new_p_obj._p)
                res_entry["applied"] = 1
                total_applied += 1
            else:
                res_entry["error"] = "Paragrafo ancora non trovato per insert_paragraph"

        elif op_type == "delete_paragraph":
            if op.get("use_selection") and not has_explicit:
                targets = [p for p, _ in resolve_selection_targets(doc, op, selection)]
            else:
                targets = select_target_paragraphs(doc, op, selection)
            if not targets:
                res_entry["error"] = "Paragrafo target non trovato per delete_paragraph"
                ops_results.append(res_entry)
                continue
            if occurrence == "first":
                targets = [targets[0]]
            elif occurrence == "last":
                targets = [targets[-1]]
            deleted = 0
            for p in targets:
                parent = p._p.getparent()
                if parent is not None:
                    parent.remove(p._p)
                    deleted += 1
            res_entry["applied"] = deleted
            total_applied += deleted

        elif op_type == "edit_table_cell":
            t_idx = op.get("table_index")
            r_idx = op.get("row")
            c_idx = op.get("col")
            contains_q = op.get("contains")
            new_text = op.get("text")
            edited = 0

            if t_idx is not None and r_idx is not None and c_idx is not None:
                ti, ri, ci = int(t_idx), int(r_idx), int(c_idx)
                if 0 <= ti < len(doc.tables):
                    tbl = doc.tables[ti]
                    if 0 <= ri < len(tbl.rows):
                        row = tbl.rows[ri]
                        if 0 <= ci < len(row.cells):
                            cell = row.cells[ci]
                            if new_text is not None:
                                if cell.paragraphs:
                                    p0 = cell.paragraphs[0]
                                    replace_whole_paragraph_text(p0._p, str(new_text), style_spec)
                                    for extra_p in cell.paragraphs[1:]:
                                        extra_p._p.getparent().remove(extra_p._p)
                                else:
                                    p0 = cell.add_paragraph(str(new_text))
                                    if style_spec:
                                        for r_el in p0._p.findall(W_R):
                                            apply_style_to_run(r_el, style_spec)
                                edited += 1
                            elif style_spec:
                                for p in cell.paragraphs:
                                    for r_el in p._p.findall(W_R):
                                        if apply_style_to_run(r_el, style_spec):
                                            edited += 1
            elif contains_q:
                c_norm = _norm_text(str(contains_q)).strip().lower()
                for tbl in doc.tables:
                    for row in tbl.rows:
                        for cell in row.cells:
                            if c_norm in _norm_text(cell.text).lower():
                                if new_text is not None and cell.paragraphs:
                                    replace_whole_paragraph_text(cell.paragraphs[0]._p, str(new_text), style_spec)
                                    edited += 1
                                elif style_spec:
                                    for p in cell.paragraphs:
                                        for r_el in p._p.findall(W_R):
                                            if apply_style_to_run(r_el, style_spec):
                                                edited += 1
            res_entry["applied"] = edited
            total_applied += edited

        else:
            res_entry["error"] = f"Operazione non supportata: {op_type}"

        ops_results.append(res_entry)

    hyperlinks_after = count_hyperlinks(doc)
    paragraphs_after = len(doc.paragraphs)
    tables_after = len(doc.tables)

    if total_applied > 0:
        # Salvataggio atomico (tmp nella stessa directory + os.replace)
        target_dir = os.path.dirname(os.path.abspath(file_path)) or "."
        fd, tmp_path = tempfile.mkstemp(prefix=".docx_edit_", suffix=".docx", dir=target_dir)
        os.close(fd)
        try:
            doc.save(tmp_path)
            if os.path.getsize(tmp_path) == 0:
                raise RuntimeError("Output .docx generato con 0 byte")
            os.replace(tmp_path, file_path)
        except Exception as exc:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except Exception:
                pass
            return {
                "ok": False,
                "error": f"Errore salvataggio atomico: {exc}",
                "applied_count": 0,
                "ops_results": ops_results,
            }

    modified_preview = [snapshot_paragraph_preview(p_el) for p_el in modified_p_els[:8]]
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "ok": total_applied > 0,
        "file": file_path.replace("\\", "/"),
        "applied_count": total_applied,
        "ops_results": ops_results,
        "modified_preview": modified_preview,
        "hyperlinks_before": hyperlinks_before,
        "hyperlinks_after": hyperlinks_after,
        "paragraphs_before": paragraphs_before,
        "paragraphs_after": paragraphs_after,
        "tables_before": tables_before,
        "tables_after": tables_after,
        "elapsed_ms": elapsed_ms,
    }


# =============================================================================
# MODALITA' LIVE (solo stdlib HTTP -> POST /api/docx/ops su :3016)
# =============================================================================

def _send_live_ops(
    ops: List[Dict[str, Any]],
    file_path: Optional[str] = None,
    optimistic: bool = True,
    base_url: str = DEFAULT_SIDECAR_URL,
    timeout_sec: float = 15.0,
) -> Tuple[bool, Dict[str, Any]]:
    payload: Dict[str, Any] = {
        "ops": ops,
        "optimistic": bool(optimistic),
    }
    if file_path:
        payload["file"] = file_path
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/docx/ops",
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return True, json.loads(raw)
    except urllib.error.HTTPError as err:
        raw = ""
        try:
            raw = err.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            return True, parsed
        except Exception:
            return True, {"ok": False, "status": err.code, "error": raw or str(err)}
    except Exception as exc:
        return False, {"ok": False, "unreachable": True, "error": str(exc)}


def _build_op_from_args(args: argparse.Namespace) -> Optional[Dict[str, Any]]:
    if not args.op:
        return None
    op: Dict[str, Any] = {"op": args.op}
    if args.section:
        op["section"] = args.section
    if args.contains:
        if len(args.contains) == 1:
            op["contains"] = args.contains[0]
        else:
            op["contains_any"] = list(args.contains)
    if args.equals:
        op["equals"] = args.equals
    if args.paragraph_index is not None:
        op["paragraph_index"] = args.paragraph_index
    if args.find is not None:
        op["find"] = args.find
    if args.replace is not None:
        op["replace"] = args.replace
    if args.text is not None:
        op["text"] = args.text
    if args.occurrence:
        op["occurrence"] = args.occurrence
    if args.position:
        op["position"] = args.position
    if args.selection:
        op["use_selection"] = True
    if args.all_document:
        op["all_document"] = True
    if args.include_heading:
        op["include_heading"] = True
    if args.include_hyperlinks:
        op["include_hyperlinks"] = True
    if args.no_tables:
        op["in_tables"] = False
    if args.case_insensitive:
        op["case_sensitive"] = False
    if args.bold is not None:
        op["bold"] = args.bold
    if args.italic is not None:
        op["italic"] = args.italic
    if args.underline is not None:
        op["underline"] = args.underline
    if args.strike is not None:
        op["strike"] = args.strike
    if args.color:
        op["color"] = args.color
    if args.highlight:
        op["highlight"] = args.highlight
    if args.font_name:
        op["font_name"] = args.font_name
    if args.font_size is not None:
        op["font_size"] = args.font_size
    if args.table is not None:
        op["table_index"] = args.table
    if args.row is not None:
        op["row"] = args.row
    if args.col is not None:
        op["col"] = args.col
    return op


def _decode_ops_payload(raw_text: str) -> Any:
    text = (raw_text or "").strip()
    if not text:
        return []
    try:
        return json.loads(text)
    except json.JSONDecodeError as json_err:
        try:
            parsed = ast.literal_eval(text)
            if isinstance(parsed, (dict, list)):
                return parsed
        except Exception:
            pass
        raise json_err


def _normalize_ops_payload(data: Any) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    if isinstance(data, dict):
        selection = data.get("selection") if isinstance(data.get("selection"), dict) else None
        if data.get("op") or data.get("type"):
            return [data], selection
        ops_val = data.get("ops") or []
        return (list(ops_val) if isinstance(ops_val, list) else []), selection
    if isinstance(data, list):
        return list(data), None
    raise ValueError(f"Formato operazioni non valido: atteso array o oggetto JSON, ricevuto {type(data).__name__}")


def _parse_ops_input(args: argparse.Namespace) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    if args.ops_stdin:
        raw = sys.stdin.read()
        return _normalize_ops_payload(_decode_ops_payload(raw))
    if args.ops_file:
        with open(args.ops_file, "r", encoding="utf-8") as f:
            return _normalize_ops_payload(_decode_ops_payload(f.read()))
    if args.ops_json:
        raw_arg = args.ops_json.strip()
        if raw_arg == "-":
            raw_arg = sys.stdin.read()
        elif raw_arg.startswith("@") and len(raw_arg) > 1 and os.path.isfile(raw_arg[1:]):
            with open(raw_arg[1:], "r", encoding="utf-8") as f:
                raw_arg = f.read()
        return _normalize_ops_payload(_decode_ops_payload(raw_arg))
    single = _build_op_from_args(args)
    return ([single] if single else []), None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Modifiche chirurgiche universali OOXML su .docx (live optimistic o file locale).")
    parser.add_argument("--live", action="store_true", help="Invia via HTTP a :3016/api/docx/ops (optimistic refresh immediato).")
    parser.add_argument("--file", help="Percorso del file .docx (se omesso, usa il documento attivo su :3016).")
    parser.add_argument("--no-optimistic", action="store_true", help="Disabilita optimistic broadcast su :3016.")
    parser.add_argument("--sidecar-url", default=DEFAULT_SIDECAR_URL, help="URL base del sidecar documentale.")
    parser.add_argument("--json", action="store_true", help="Output JSON compatto.")

    parser.add_argument("--ops-json", help="Array o oggetto JSON di operazioni.")
    parser.add_argument("--ops-file", help="Percorso file JSON contenente le operazioni.")
    parser.add_argument("--ops-stdin", action="store_true", help="Legge le operazioni JSON da stdin.")

    parser.add_argument(
        "--op",
        choices=["format_text", "replace_text", "replace_paragraph", "insert_paragraph", "delete_paragraph", "edit_table_cell"],
        help="Tipo singola operazione.",
    )
    parser.add_argument("--section", help="Titolo sezione target.")
    parser.add_argument("--contains", action="append", help="Filtro sottostringa paragrafo/cella (ripetibile: 2+ valori = OR).")
    parser.add_argument("--equals", help="Filtro testo esatto paragrafo.")
    parser.add_argument("--paragraph-index", type=int, help="Indice paragrafo (0-based).")
    parser.add_argument("--find", help="Testo da cercare.")
    parser.add_argument("--replace", help="Testo sostitutivo (per replace_text).")
    parser.add_argument("--text", help="Nuovo testo (per replace_paragraph, insert_paragraph, edit_table_cell).")
    parser.add_argument("--occurrence", choices=["all", "first", "last"], default="all")
    parser.add_argument("--position", choices=["before", "after"], default="after")
    parser.add_argument("--selection", action="store_true", help="Usa la selezione utente live dell'editor.")
    parser.add_argument("--all-document", action="store_true", help="Consente operazioni sull'intero documento senza filtri di scope.")
    parser.add_argument("--include-heading", action="store_true", help="Include anche il titolo della sezione indicata con --section.")
    parser.add_argument("--include-hyperlinks", action="store_true", help="Include anche il testo dentro w:hyperlink.")
    parser.add_argument("--no-tables", action="store_true", help="Esclude le tabelle dal matching.")
    parser.add_argument("--case-insensitive", action="store_true", help="Matching case-insensitive.")

    parser.add_argument("--bold", dest="bold", action="store_true", default=None)
    parser.add_argument("--no-bold", dest="bold", action="store_false")
    parser.add_argument("--italic", dest="italic", action="store_true", default=None)
    parser.add_argument("--no-italic", dest="italic", action="store_false")
    parser.add_argument("--underline", dest="underline", action="store_true", default=None)
    parser.add_argument("--no-underline", dest="underline", action="store_false")
    parser.add_argument("--strike", dest="strike", action="store_true", default=None)
    parser.add_argument("--no-strike", dest="strike", action="store_false")
    parser.add_argument("--color", help="Colore testo hex (#RRGGBB) o nome base.")
    parser.add_argument("--highlight", help="Colore evidenziazione Word (es. yellow, green, none).")
    parser.add_argument("--font-name", help="Famiglia font (es. Calibri, Arial).")
    parser.add_argument("--font-size", type=float, help="Dimensione font in pt.")

    parser.add_argument("--table", type=int, help="Indice tabella (0-based).")
    parser.add_argument("--row", type=int, help="Indice riga tabella (0-based).")
    parser.add_argument("--col", type=int, help="Indice colonna tabella (0-based).")

    args = parser.parse_args(argv)
    try:
        ops, selection = _parse_ops_input(args)
    except Exception as exc:
        err_payload: Dict[str, Any] = {"ok": False, "error": f"Errore parsing operazioni: {exc}"}
        if args.ops_json:
            err_payload["hint"] = (
                "In Windows PowerShell 5.1 le virgolette doppie dentro '--ops-json' vengono rimosse dalla shell "
                "prima di raggiungere Python. Passa il JSON via stdin con here-string verbatim "
                "(@'...'@ | python tools/docx_edit.py --ops-stdin ...) oppure usa --ops-file <percorso.json>."
            )
        print(json.dumps(err_payload, ensure_ascii=False))
        return 2

    if not ops:
        print(json.dumps({"ok": False, "error": "Nessuna operazione specificata (--op o --ops-json/--ops-file/--ops-stdin)."}, ensure_ascii=False))
        return 2

    use_live = bool(args.live or not args.file)
    if use_live:
        reached, result = _send_live_ops(
            ops=ops,
            file_path=args.file,
            optimistic=not args.no_optimistic,
            base_url=args.sidecar_url,
        )
        if reached:
            if not result.get("ok") and not args.file and "hint" not in result:
                err_msg = str(result.get("error") or "")
                if "nessun documento word attivo" in err_msg.lower():
                    result["hint"] = (
                        'Passa esplicitamente --file "<percorso.docx>" (dal contesto [BACKOFFICE_ACTIVE_PREVIEW] '
                        "o percorso noto) oppure riapri il documento nella Finestra di anteprima."
                    )
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get("ok") else 1
        if not args.file:
            if "hint" not in result:
                result["hint"] = (
                    'Sidecar documentale non raggiungibile: specifica --file "<percorso.docx>" '
                    "per modificare direttamente il file su disco."
                )
            print(json.dumps(result, ensure_ascii=False))
            return 1
        # Fallback automatico al file locale se sidecar offline

    result = _apply_local_ops(args.file, ops, selection=selection)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
