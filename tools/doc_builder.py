#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/doc_builder.py
--------------------
Generatore universale di documenti strutturati (.docx, .pdf o entrambi)
da un'unica specifica JSON compatta.

Supporta preventivi, offerte, relazioni, report, verbali, lettere formali,
schede tecniche, ordini e comunicazioni aziendali senza scrivere script
python-docx/HTML da zero.

Dipendenze:
  - python-docx (solo se richiesto --docx)
  - tools/pdf_generator.py (PyMuPDF Story, solo se richiesto --pdf)
  - tools/pdf_vision_prep.py (opzionale, solo se richiesto --vision-dir)

Subcomandi:
  - build (--spec <file.json> | --spec-stdin) [--docx <out.docx>] [--pdf <out.pdf>]
          [--vision-dir <dir>] [--dpi 150] [--no-backup] [--json]
  - schema [--json]
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# ---------------------------------------------------------------------------
# Temi e costanti di layout
# ---------------------------------------------------------------------------

THEME_PRESETS: Dict[str, Dict[str, str]] = {
    "corporate": {
        "primary": "#1B365D",
        "accent": "#2B5B84",
        "text": "#1E293B",
        "muted": "#64748B",
        "light_bg": "#EEF2F6",
        "alt_bg": "#F8FAFC",
        "border": "#CBD5E1",
        "font": "Calibri",
    },
    "modern": {
        "primary": "#0F4C5C",
        "accent": "#1E7F91",
        "text": "#1E293B",
        "muted": "#64748B",
        "light_bg": "#EDF5F7",
        "alt_bg": "#F6FAFB",
        "border": "#C7DCE1",
        "font": "Calibri",
    },
    "classic": {
        "primary": "#262626",
        "accent": "#525252",
        "text": "#171717",
        "muted": "#6B7280",
        "light_bg": "#F3F4F6",
        "alt_bg": "#F9FAFB",
        "border": "#D1D5DB",
        "font": "Calibri",
    },
    "warm": {
        "primary": "#6B1D2B",
        "accent": "#9A3448",
        "text": "#231F20",
        "muted": "#6B6466",
        "light_bg": "#F7F0F1",
        "alt_bg": "#FBF7F8",
        "border": "#DECED2",
        "font": "Calibri",
    },
    "emerald": {
        "primary": "#14532D",
        "accent": "#1E7A44",
        "text": "#1E293B",
        "muted": "#64748B",
        "light_bg": "#EDF6F0",
        "alt_bg": "#F6FAF7",
        "border": "#C6DCCD",
        "font": "Calibri",
    },
}

CALLOUT_TONES: Dict[str, Tuple[str, str]] = {
    "info": ("#1D4ED8", "#EFF6FF"),
    "warning": ("#B45309", "#FFFBEB"),
    "success": ("#15803D", "#F0FDF4"),
    "neutral": ("#475569", "#F8FAFC"),
}

PAGE_SIZES_MM: Dict[str, Tuple[float, float]] = {
    "a4": (210.0, 297.0),
    "a5": (148.0, 210.0),
    "letter": (215.9, 279.4),
}

SUPPORTED_BLOCKS: List[str] = [
    "info_grid",
    "heading",
    "paragraph",
    "bullets",
    "numbered",
    "callout",
    "kpi_row",
    "table",
    "summary_split",
    "key_value",
    "signatures",
    "divider",
    "spacer",
    "page_break",
]

_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*)|(\*[^*]+\*)")


# ---------------------------------------------------------------------------
# Utilità di normalizzazione e parsing
# ---------------------------------------------------------------------------

def _hex_clean(value: str, fallback: str) -> str:
    s = str(value or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", s):
        return f"#{s.upper()}"
    return fallback


def _resolve_theme(spec: Dict[str, Any]) -> Dict[str, Any]:
    raw = spec.get("theme") if isinstance(spec.get("theme"), dict) else {}
    style_name = str(raw.get("style") or "corporate").strip().lower()
    base = dict(THEME_PRESETS.get(style_name, THEME_PRESETS["corporate"]))
    for key in ("primary", "accent", "text", "muted", "light_bg", "alt_bg", "border"):
        if raw.get(key):
            base[key] = _hex_clean(raw[key], base[key])
    if raw.get("font"):
        base["font"] = str(raw["font"]).strip()
    base["style"] = style_name if style_name in THEME_PRESETS else "corporate"
    base["compact"] = bool(raw.get("compact", True))
    return base


def _resolve_page(spec: Dict[str, Any], theme: Dict[str, Any]) -> Dict[str, Any]:
    raw = spec.get("page") if isinstance(spec.get("page"), dict) else {}
    size = str(raw.get("size") or "a4").strip().lower()
    if size not in PAGE_SIZES_MM:
        size = "a4"
    orientation = str(raw.get("orientation") or "portrait").strip().lower()
    if orientation not in ("portrait", "landscape"):
        orientation = "portrait"

    default_m = 13.0 if theme.get("compact", True) else 18.0
    m_raw = raw.get("margins_mm")
    if isinstance(m_raw, (int, float)):
        margins = (float(m_raw), float(m_raw), float(m_raw), float(m_raw))
    elif isinstance(m_raw, (list, tuple)) and len(m_raw) == 4:
        margins = tuple(float(x) for x in m_raw)  # type: ignore[assignment]
    else:
        margins = (default_m, default_m, default_m, default_m)

    w_mm, h_mm = PAGE_SIZES_MM[size]
    if orientation == "landscape":
        w_mm, h_mm = h_mm, w_mm

    return {
        "size": size,
        "orientation": orientation,
        "margins_mm": margins,  # top, right, bottom, left
        "width_mm": w_mm,
        "height_mm": h_mm,
        "content_width_mm": max(40.0, w_mm - margins[1] - margins[3]),
    }


def _resolve_footer(spec: Dict[str, Any]) -> Tuple[Optional[str], bool]:
    raw = spec.get("footer")
    if raw is None:
        return None, True
    if isinstance(raw, str):
        return raw.strip() or None, True
    if isinstance(raw, dict):
        text = str(raw.get("text") or "").strip() or None
        page_numbers = bool(raw.get("page_numbers", True))
        return text, page_numbers
    return None, True


def _as_lines(val: Any) -> List[str]:
    if val is None:
        return []
    if isinstance(val, str):
        return [x for x in val.splitlines() if x != ""] if "\n" in val else ([val] if val else [])
    if isinstance(val, (list, tuple)):
        return [str(x) for x in val if x is not None and str(x) != ""]
    return [str(val)]


def _parse_pct_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip().rstrip("%")
    try:
        v = float(s)
        return v if v > 0 else None
    except ValueError:
        return None


def _compute_col_fracs(columns: Sequence[Any], n_cols: int) -> List[float]:
    if n_cols <= 0:
        return []
    pcts: List[Optional[float]] = []
    for col in columns:
        if isinstance(col, dict):
            pcts.append(_parse_pct_float(col.get("width")))
        else:
            pcts.append(None)
    while len(pcts) < n_cols:
        pcts.append(None)

    specified = [p for p in pcts if p is not None]
    missing = [i for i, p in enumerate(pcts) if p is None]
    if not specified:
        return [1.0 / n_cols] * n_cols
    if not missing:
        tot = sum(specified)
        return [float(p or 0.0) / tot for p in pcts]
    tot_spec = sum(specified)
    scale = (96.0 / tot_spec) if tot_spec > 96.0 else 1.0
    fracs = [0.0] * n_cols
    used = 0.0
    for i, p in enumerate(pcts):
        if p is not None:
            fracs[i] = (p * scale) / 100.0
            used += fracs[i]
    rem = max(0.0, 1.0 - used)
    for i in missing:
        fracs[i] = rem / len(missing)
    return fracs


def _parse_inline_runs(text: str) -> List[Tuple[str, bool, bool]]:
    """Converte **grassetto** e *corsivo* in lista (testo, bold, italic)."""
    runs: List[Tuple[str, bool, bool]] = []
    s = str(text or "")
    pos = 0
    for m in _INLINE_RE.finditer(s):
        if m.start() > pos:
            runs.append((s[pos : m.start()], False, False))
        tok = m.group(0)
        if tok.startswith("**") and tok.endswith("**"):
            runs.append((tok[2:-2], True, False))
        elif tok.startswith("*") and tok.endswith("*"):
            runs.append((tok[1:-1], False, True))
        pos = m.end()
    if pos < len(s):
        runs.append((s[pos:], False, False))
    return runs or [("", False, False)]


def _inline_to_html(text: str) -> str:
    """Escape HTML sicuro + conversione **grassetto**, *corsivo* e newline -> <br />."""
    parts: List[str] = []
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for li, line in enumerate(lines):
        if li > 0:
            parts.append("<br />")
        for chunk, bold, italic in _parse_inline_runs(line):
            esc = html_lib.escape(chunk)
            if bold:
                parts.append(f"<strong>{esc}</strong>")
            elif italic:
                parts.append(f"<em>{esc}</em>")
            else:
                parts.append(esc)
    return "".join(parts)


def _mm_to_pt(mm: float) -> float:
    return mm * 72.0 / 25.4


def _mm_to_dxa(mm: float) -> int:
    return int(round(mm * 1440.0 / 25.4))


def _format_meta_line_html(item: Any) -> str:
    if isinstance(item, dict):
        lbl = html_lib.escape(str(item.get("label") or "").strip())
        val = html_lib.escape(str(item.get("value") or "").strip())
        return f"<strong>{lbl}:</strong> {val}" if lbl else val
    return _inline_to_html(str(item))


def _resolve_logo_path(raw_logo: Any, spec_dir: Optional[Path]) -> Optional[Path]:
    if not raw_logo:
        return None
    p = Path(str(raw_logo)).expanduser()
    if not p.is_absolute() and spec_dir is not None:
        p = spec_dir / p
    if p.is_file():
        return p.resolve()
    return None


# ---------------------------------------------------------------------------
# Rendering HTML (per PyMuPDF Story via tools/pdf_generator.py)
# ---------------------------------------------------------------------------

def render_html(
    spec: Dict[str, Any],
    *,
    theme: Dict[str, Any],
    page: Dict[str, Any],
    spec_dir: Optional[Path] = None,
) -> str:
    primary = theme["primary"]
    accent = theme["accent"]
    text_col = theme["text"]
    muted = theme["muted"]
    light_bg = theme["light_bg"]
    alt_bg = theme["alt_bg"]
    border = theme["border"]
    compact = bool(theme.get("compact", True))
    doc_title = html_lib.escape(str(spec.get("title") or "Documento"))

    body_fs = 8.4 if compact else 9.4
    pad_cell_v = 4.6 if compact else 6.0
    pad_cell_h = 5.5 if compact else 7.0
    gap_sm = 6.0 if compact else 9.0
    gap_md = 9.0 if compact else 13.0

    css = f"""
@page {{ margin: 0; }}
body {{
  font-family: SuiteSans, Calibri, Arial, sans-serif;
  font-size: {body_fs:.1f}pt;
  line-height: 1.32;
  color: {text_col};
  margin: 0;
  padding: 0;
}}
table {{
  width: 100%;
  border-collapse: collapse;
  margin: 0;
  padding: 0;
}}
th, td {{
  border: none;
  padding: 0;
  vertical-align: top;
}}
p {{
  margin: 0 0 {gap_sm:.1f}pt 0;
}}
.hdr-wrap {{
  margin-bottom: {gap_md:.1f}pt;
}}
.hdr-brand {{
  font-size: {14.5 if compact else 16.5:.1f}pt;
  font-weight: bold;
  color: {primary};
  margin: 0 0 1.5pt 0;
}}
.hdr-sub {{
  font-size: {8.3 if compact else 9.0:.1f}pt;
  font-weight: bold;
  color: {text_col};
  margin: 0 0 2.5pt 0;
}}
.hdr-det {{
  font-size: {7.5 if compact else 8.0:.1f}pt;
  color: {muted};
  line-height: 1.28;
}}
.hdr-rule {{
  border-bottom: 1.8pt solid {primary};
  padding-bottom: {gap_sm:.1f}pt;
}}
.badge-solid {{
  background-color: {primary};
  color: #FFFFFF;
  padding: 8pt 11pt;
  text-align: right;
  vertical-align: middle;
}}
.badge-plain {{
  background-color: #FFFFFF;
  color: {primary};
  padding: 0 2pt {gap_sm:.1f}pt 8pt;
  text-align: right;
  vertical-align: top;
}}
.badge-title-solid {{
  font-size: {14.0 if compact else 16.0:.1f}pt;
  font-weight: bold;
  color: #FFFFFF;
  margin: 0 0 3pt 0;
}}
.badge-title-plain {{
  font-size: {15.5 if compact else 17.5:.1f}pt;
  font-weight: bold;
  color: {primary};
  margin: 0 0 3pt 0;
}}
.badge-meta-solid {{
  font-size: 7.6pt;
  color: #E2E8F0;
  line-height: 1.32;
}}
.badge-meta-plain {{
  font-size: 7.8pt;
  color: {text_col};
  line-height: 1.32;
}}
.info-table {{
  margin: 0 0 {gap_md:.1f}pt 0;
}}
.info-cell {{
  background-color: {light_bg};
  border-top: 1.5pt solid {primary};
  padding: 6.5pt 9pt;
}}
.info-spacer {{
  background-color: #FFFFFF;
  width: 2.5%;
}}
.info-label {{
  font-size: 6.8pt;
  font-weight: bold;
  color: {accent};
  text-transform: uppercase;
  margin: 0 0 2pt 0;
}}
.info-title {{
  font-size: {9.4 if compact else 10.2:.1f}pt;
  font-weight: bold;
  color: {primary};
  margin: 0 0 1.5pt 0;
}}
.info-line {{
  font-size: 7.8pt;
  color: {text_col};
  line-height: 1.28;
}}
.h1 {{
  font-size: 12.0pt;
  font-weight: bold;
  color: {primary};
  margin: 10pt 0 4pt 0;
  padding-bottom: 2.5pt;
  border-bottom: 1.2pt solid {primary};
  page-break-after: avoid;
}}
.h2 {{
  font-size: 9.2pt;
  font-weight: bold;
  color: {primary};
  margin: 9pt 0 4pt 0;
  padding-bottom: 2pt;
  border-bottom: 0.8pt solid {primary};
  page-break-after: avoid;
}}
.h3 {{
  font-size: 8.6pt;
  font-weight: bold;
  color: {accent};
  margin: 7pt 0 2.5pt 0;
  page-break-after: avoid;
}}
.data-tbl {{
  margin: 0 0 3pt 0;
}}
.data-tbl th {{
  background-color: {primary};
  color: #FFFFFF;
  font-size: 7.8pt;
  font-weight: bold;
  padding: {pad_cell_v + 0.6:.1f}pt {pad_cell_h:.1f}pt;
  border-bottom: 1pt solid {primary};
}}
.data-tbl td {{
  font-size: {7.9 if compact else 8.4:.1f}pt;
  padding: {pad_cell_v:.1f}pt {pad_cell_h:.1f}pt;
  border-bottom: 0.5pt solid {border};
  vertical-align: top;
}}
.data-tbl tr.alt td {{
  background-color: {alt_bg};
}}
.cell-title {{
  font-weight: bold;
  color: {text_col};
  font-size: {8.0 if compact else 8.5:.1f}pt;
  margin-bottom: 1.2pt;
}}
.cell-sub {{
  color: {muted};
  font-size: {7.4 if compact else 7.8:.1f}pt;
  line-height: 1.26;
}}
.tbl-footnote {{
  font-size: 7.2pt;
  color: {muted};
  font-style: italic;
  margin: 2pt 0 {gap_md:.1f}pt 0;
}}
.split-wrap {{
  margin: {gap_sm:.1f}pt 0 {gap_md:.1f}pt 0;
}}
.split-left {{
  padding: 2pt 12pt 2pt 0;
}}
.split-title {{
  font-size: 7.3pt;
  font-weight: bold;
  color: {primary};
  text-transform: uppercase;
  margin: 0 0 3pt 0;
}}
.split-line {{
  font-size: 7.7pt;
  color: {text_col};
  line-height: 1.3;
}}
.split-note {{
  font-size: 7.4pt;
  color: {muted};
  font-style: italic;
  margin-top: 3pt;
}}
.tot-tbl td {{
  font-size: 8.1pt;
  padding: 4pt 6pt;
  border-bottom: 0.5pt solid {border};
}}
.tot-tbl tr.tot-em td {{
  background-color: {light_bg};
  color: {primary};
  font-weight: bold;
  font-size: 8.9pt;
  border-top: 1.2pt solid {primary};
  border-bottom: 1.2pt solid {primary};
  padding: 5pt 6pt;
}}
.kv-tbl {{
  margin: 2pt 0 {gap_md:.1f}pt 0;
}}
.kv-tbl td {{
  font-size: {7.9 if compact else 8.4:.1f}pt;
  padding: 3.6pt 4pt;
  border-bottom: 0.4pt solid {border};
  vertical-align: top;
}}
.kv-label {{
  font-weight: bold;
  color: {primary};
}}
.callout {{
  margin: 4pt 0 {gap_sm + 2:.1f}pt 0;
}}
.callout-title {{
  font-size: 8.1pt;
  font-weight: bold;
  color: {primary};
  margin: 0 0 2pt 0;
}}
.callout-body {{
  font-size: 7.9pt;
  color: {text_col};
  line-height: 1.3;
}}
.kpi-tbl {{
  margin: 2pt 0 {gap_md:.1f}pt 0;
}}
.kpi-card {{
  background-color: {light_bg};
  border-top: 1.5pt solid {primary};
  padding: 6pt 8pt;
  text-align: center;
}}
.kpi-label {{
  font-size: 6.9pt;
  font-weight: bold;
  color: {muted};
  text-transform: uppercase;
  margin: 0 0 2pt 0;
}}
.kpi-val {{
  font-size: 13.0pt;
  font-weight: bold;
  color: {primary};
  margin: 0 0 1pt 0;
}}
.kpi-sub {{
  font-size: 7.0pt;
  color: {muted};
}}
.sig-intro {{
  font-size: 7.8pt;
  color: {muted};
  font-style: italic;
  margin: 4pt 0 18pt 0;
}}
.sig-cell {{
  padding: 0 14pt 0 0;
}}
.sig-line {{
  border-top: 0.7pt solid {border};
  padding-top: 3pt;
  font-size: 7.6pt;
  color: {muted};
}}
.list-ul, .list-ol {{
  margin: 2pt 0 {gap_sm + 1:.1f}pt 0;
  padding-left: 15pt;
}}
.list-ul li, .list-ol li {{
  font-size: {body_fs:.1f}pt;
  margin: 0 0 2.5pt 0;
  line-height: 1.3;
}}
.divider {{
  border-top: 0.7pt solid {border};
  margin: 8pt 0;
  height: 1pt;
}}
.page-break {{
  page-break-before: always;
}}
""".strip()

    parts: List[str] = [
        '<!DOCTYPE html><html lang="it"><head><meta charset="utf-8" />',
        f"<title>{doc_title}</title>",
        f"<style>{css}</style></head><body>",
    ]

    # Header block
    hdr = spec.get("header")
    if isinstance(hdr, dict):
        brand = str(hdr.get("brand") or hdr.get("title") or "").strip()
        subtitle = str(hdr.get("subtitle") or "").strip()
        details = _as_lines(hdr.get("details"))
        badge_title = str(hdr.get("badge_title") or "").strip()
        badge_style = str(hdr.get("badge_style") or ("solid" if badge_title else "plain")).strip().lower()
        meta_items = hdr.get("meta") if isinstance(hdr.get("meta"), list) else _as_lines(hdr.get("meta"))
        logo_path = _resolve_logo_path(hdr.get("logo"), spec_dir)

        has_right = bool(badge_title or meta_items)
        left_w = "62%" if has_right else "100%"
        left_inner: List[str] = []
        if logo_path is not None:
            left_inner.append(
                f'<img src="{html_lib.escape(str(logo_path.name))}" style="max-height:30pt;margin-bottom:3pt;" />'
            )
        if brand:
            left_inner.append(f'<div class="hdr-brand">{_inline_to_html(brand)}</div>')
        if subtitle:
            left_inner.append(f'<div class="hdr-sub">{_inline_to_html(subtitle)}</div>')
        if details:
            left_inner.append('<div class="hdr-det">' + "<br />".join(_inline_to_html(d) for d in details) + "</div>")

        rule_cls = " hdr-rule" if hdr.get("border_bottom", True) and badge_style != "solid" else ""
        parts.append('<table class="hdr-wrap"><tr>')
        parts.append(f'<td style="width:{left_w};padding:0 10pt 0 0;" class="{rule_cls.strip()}">{"".join(left_inner)}</td>')
        if has_right:
            b_cls = "badge-solid" if badge_style == "solid" else f"badge-plain{rule_cls}"
            bt_cls = "badge-title-solid" if badge_style == "solid" else "badge-title-plain"
            bm_cls = "badge-meta-solid" if badge_style == "solid" else "badge-meta-plain"
            right_inner: List[str] = []
            if badge_title:
                right_inner.append(f'<div class="{bt_cls}">{html_lib.escape(badge_title)}</div>')
            if meta_items:
                right_inner.append(
                    f'<div class="{bm_cls}">' + "<br />".join(_format_meta_line_html(m) for m in meta_items) + "</div>"
                )
            parts.append(f'<td style="width:38%;" class="{b_cls}">{"".join(right_inner)}</td>')
        parts.append("</tr></table>")

    # Body blocks
    blocks = spec.get("blocks") if isinstance(spec.get("blocks"), list) else []
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        btype = str(blk.get("type") or "").strip().lower()

        if btype == "info_grid":
            cards = [c for c in (blk.get("cards") or []) if isinstance(c, dict)]
            if not cards:
                continue
            n = len(cards)
            spacer_pct = 2.5 if n >= 2 else 0.0
            card_pct = (100.0 - spacer_pct * (n - 1)) / n
            parts.append('<table class="info-table"><tr>')
            for i, card in enumerate(cards):
                if i > 0:
                    parts.append(f'<td class="info-spacer" style="width:{spacer_pct:.2f}%;"></td>')
                inner: List[str] = []
                if card.get("label"):
                    inner.append(f'<div class="info-label">{html_lib.escape(str(card["label"]))}</div>')
                if card.get("title"):
                    inner.append(f'<div class="info-title">{_inline_to_html(str(card["title"]))}</div>')
                for line in _as_lines(card.get("lines")):
                    inner.append(f'<div class="info-line">{_inline_to_html(line)}</div>')
                parts.append(f'<td class="info-cell" style="width:{card_pct:.2f}%;">{"".join(inner)}</td>')
            parts.append("</tr></table>")

        elif btype == "heading":
            lvl = int(blk.get("level") or 2)
            lvl = max(1, min(3, lvl))
            cls = f"h{lvl}"
            style_extra = " border-bottom: none;" if blk.get("underline") is False else ""
            parts.append(f'<div class="{cls}" style="{style_extra}">{_inline_to_html(str(blk.get("text") or ""))}</div>')

        elif btype == "paragraph":
            txt = str(blk.get("text") or "")
            align = str(blk.get("align") or "left").lower()
            st = [f"text-align:{align};"]
            if blk.get("muted"):
                st.append(f"color:{muted};font-size:7.8pt;")
            if blk.get("italic"):
                st.append("font-style:italic;")
            if blk.get("bold"):
                st.append("font-weight:bold;")
            parts.append(f'<p style="{"".join(st)}">{_inline_to_html(txt)}</p>')

        elif btype in ("bullets", "numbered"):
            items = blk.get("items") or []
            if not items:
                continue
            tag = "ul" if btype == "bullets" else "ol"
            cls = "list-ul" if btype == "bullets" else "list-ol"
            parts.append(f'<{tag} class="{cls}">')
            for item in items:
                if isinstance(item, dict):
                    lbl = str(item.get("label") or "").strip()
                    txt = str(item.get("text") or "").strip()
                    inner = f"<strong>{html_lib.escape(lbl)}:</strong> {_inline_to_html(txt)}" if lbl else _inline_to_html(txt)
                else:
                    inner = _inline_to_html(str(item))
                parts.append(f"<li>{inner}</li>")
            parts.append(f"</{tag}>")

        elif btype == "callout":
            tone = str(blk.get("tone") or "info").lower()
            bar_col, bg_col = CALLOUT_TONES.get(tone, CALLOUT_TONES["info"])
            inner = []
            if blk.get("title"):
                inner.append(f'<div class="callout-title" style="color:{bar_col};">{_inline_to_html(str(blk["title"]))}</div>')
            body_lines = _as_lines(blk.get("lines")) or ([str(blk["text"])] if blk.get("text") else [])
            if body_lines:
                inner.append('<div class="callout-body">' + "<br />".join(_inline_to_html(l) for l in body_lines) + "</div>")
            parts.append(
                f'<table class="callout"><tr>'
                f'<td style="background-color:{bg_col};border-left:3pt solid {bar_col};padding:6pt 9pt;">'
                f'{"".join(inner)}</td></tr></table>'
            )

        elif btype == "kpi_row":
            items = [x for x in (blk.get("items") or []) if isinstance(x, dict)]
            if not items:
                continue
            n = len(items)
            spacer_pct = 2.0 if n >= 2 else 0.0
            card_pct = (100.0 - spacer_pct * (n - 1)) / n
            parts.append('<table class="kpi-tbl"><tr>')
            for i, it in enumerate(items):
                if i > 0:
                    parts.append(f'<td style="width:{spacer_pct:.2f}%;background-color:#FFFFFF;"></td>')
                inner = []
                if it.get("label"):
                    inner.append(f'<div class="kpi-label">{html_lib.escape(str(it["label"]))}</div>')
                if it.get("value") is not None:
                    inner.append(f'<div class="kpi-val">{html_lib.escape(str(it["value"]))}</div>')
                if it.get("sub"):
                    inner.append(f'<div class="kpi-sub">{_inline_to_html(str(it["sub"]))}</div>')
                parts.append(f'<td class="kpi-card" style="width:{card_pct:.2f}%;">{"".join(inner)}</td>')
            parts.append("</tr></table>")

        elif btype == "table":
            columns = blk.get("columns") or []
            rows = blk.get("rows") or []
            n_cols = len(columns) or (max((len(r) for r in rows if isinstance(r, list)), default=0))
            if n_cols == 0:
                continue
            fracs = _compute_col_fracs(columns, n_cols)
            col_aligns: List[str] = []
            parts.append('<table class="data-tbl">')
            if columns:
                parts.append("<thead><tr>")
                for ci in range(n_cols):
                    col = columns[ci] if ci < len(columns) else {}
                    lbl = str(col.get("label") or "") if isinstance(col, dict) else str(col)
                    al = str(col.get("align") or "left").lower() if isinstance(col, dict) else "left"
                    col_aligns.append(al)
                    parts.append(
                        f'<th style="width:{fracs[ci]*100:.2f}%;text-align:{al};">{html_lib.escape(lbl)}</th>'
                    )
                parts.append("</tr></thead>")
            else:
                col_aligns = ["left"] * n_cols
            parts.append("<tbody>")
            striped = bool(blk.get("striped", True))
            for ri, row in enumerate(rows):
                if not isinstance(row, (list, tuple)):
                    continue
                tr_cls = ' class="alt"' if striped and (ri % 2 == 1) else ""
                parts.append(f"<tr{tr_cls}>")
                for ci in range(n_cols):
                    cell = row[ci] if ci < len(row) else ""
                    al = col_aligns[ci] if ci < len(col_aligns) else "left"
                    if isinstance(cell, dict):
                        ctitle = str(cell.get("title") or "")
                        csub = str(cell.get("subtitle") or "")
                        c_html = ""
                        if ctitle:
                            c_html += f'<div class="cell-title">{_inline_to_html(ctitle)}</div>'
                        if csub:
                            c_html += f'<div class="cell-sub">{_inline_to_html(csub)}</div>'
                    else:
                        c_html = _inline_to_html(str(cell if cell is not None else ""))
                    parts.append(
                        f'<td style="width:{fracs[ci]*100:.2f}%;text-align:{al};">{c_html}</td>'
                    )
                parts.append("</tr>")
            parts.append("</tbody></table>")
            if blk.get("footnote"):
                parts.append(f'<div class="tbl-footnote">{_inline_to_html(str(blk["footnote"]))}</div>')
            else:
                parts.append(f'<div style="height:{gap_sm:.1f}pt;"></div>')

        elif btype == "summary_split":
            left_cfg = blk.get("left") if isinstance(blk.get("left"), dict) else {}
            totals = [t for t in (blk.get("totals") or []) if isinstance(t, dict)]
            left_pct = _parse_pct_float(blk.get("left_width")) or 54.0
            left_pct = max(25.0, min(75.0, left_pct))
            right_pct = 100.0 - left_pct

            left_inner = []
            if left_cfg.get("title"):
                left_inner.append(f'<div class="split-title">{html_lib.escape(str(left_cfg["title"]))}</div>')
            for line in _as_lines(left_cfg.get("lines")):
                left_inner.append(f'<div class="split-line">{_inline_to_html(line)}</div>')
            if left_cfg.get("note"):
                left_inner.append(f'<div class="split-note">{_inline_to_html(str(left_cfg["note"]))}</div>')

            right_rows = []
            for t in totals:
                em = bool(t.get("emphasis"))
                tr_cls = ' class="tot-em"' if em else ""
                lbl = html_lib.escape(str(t.get("label") or ""))
                val = html_lib.escape(str(t.get("value") or ""))
                right_rows.append(
                    f'<tr{tr_cls}>'
                    f'<td style="width:62%;text-align:left;">{lbl}</td>'
                    f'<td style="width:38%;text-align:right;white-space:nowrap;">{val}</td>'
                    f"</tr>"
                )
            right_html = f'<table class="tot-tbl">{"".join(right_rows)}</table>' if right_rows else ""

            parts.append('<table class="split-wrap"><tr>')
            parts.append(f'<td class="split-left" style="width:{left_pct:.1f}%;">{"".join(left_inner)}</td>')
            parts.append(f'<td style="width:{right_pct:.1f}%;">{right_html}</td>')
            parts.append("</tr></table>")

        elif btype == "key_value":
            rows = [r for r in (blk.get("rows") or []) if isinstance(r, dict)]
            if not rows:
                continue
            lw = _parse_pct_float(blk.get("label_width")) or 30.0
            lw = max(15.0, min(60.0, lw))
            rw = 100.0 - lw
            parts.append('<table class="kv-tbl">')
            for r in rows:
                lbl = html_lib.escape(str(r.get("label") or ""))
                val = _inline_to_html(str(r.get("value") or ""))
                parts.append(
                    f'<tr><td class="kv-label" style="width:{lw:.1f}%;">{lbl}</td>'
                    f'<td style="width:{rw:.1f}%;">{val}</td></tr>'
                )
            parts.append("</table>")

        elif btype == "signatures":
            cols = [str(c) for c in (blk.get("columns") or []) if str(c).strip()]
            if blk.get("intro"):
                parts.append(f'<div class="sig-intro">{_inline_to_html(str(blk["intro"]))}</div>')
            else:
                parts.append('<div style="height:18pt;"></div>')
            if cols:
                w = 100.0 / len(cols)
                parts.append('<table class="sig-tbl"><tr>')
                for ci, label in enumerate(cols):
                    pr = "0" if ci == len(cols) - 1 else "16pt"
                    parts.append(
                        f'<td style="width:{w:.2f}%;padding:0 {pr} 0 0;">'
                        f'<div class="sig-line">{html_lib.escape(label)}</div></td>'
                    )
                parts.append("</tr></table>")

        elif btype == "divider":
            parts.append('<div class="divider"></div>')

        elif btype == "spacer":
            pt = float(blk.get("pt") or 8)
            parts.append(f'<div style="height:{max(1.0, pt):.1f}pt;"></div>')

        elif btype == "page_break":
            parts.append('<div class="page-break"></div>')

    parts.append("</body></html>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Rendering DOCX (python-docx OOXML)
# ---------------------------------------------------------------------------

def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _docx_build(
    spec: Dict[str, Any],
    out_path: Path,
    *,
    theme: Dict[str, Any],
    page: Dict[str, Any],
    spec_dir: Optional[Path] = None,
    backup: bool = True,
) -> Dict[str, Any]:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.shared import Mm, Pt, RGBColor

    font_name = theme["font"]
    primary_h = theme["primary"].lstrip("#")
    accent_h = theme["accent"].lstrip("#")
    light_bg_h = theme["light_bg"].lstrip("#")
    alt_bg_h = theme["alt_bg"].lstrip("#")
    border_h = theme["border"].lstrip("#")

    c_primary = RGBColor(*_hex_to_rgb(theme["primary"]))
    c_accent = RGBColor(*_hex_to_rgb(theme["accent"]))
    c_text = RGBColor(*_hex_to_rgb(theme["text"]))
    c_muted = RGBColor(*_hex_to_rgb(theme["muted"]))
    c_white = RGBColor(0xFF, 0xFF, 0xFF)
    compact = bool(theme.get("compact", True))
    body_pt = 8.8 if compact else 9.8
    content_w_mm = page["content_width_mm"]

    align_map = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
        "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    }

    def set_shading(cell: Any, fill_hex: str) -> None:
        tcPr = cell._tc.get_or_add_tcPr()
        for child in list(tcPr):
            if child.tag == qn("w:shd"):
                tcPr.remove(child)
        tcPr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex.lstrip("#")}"/>'))

    def set_cell_margins(cell: Any, top: int = 70, bottom: int = 70, left: int = 100, right: int = 100) -> None:
        tcPr = cell._tc.get_or_add_tcPr()
        for child in list(tcPr):
            if child.tag == qn("w:tcMar"):
                tcPr.remove(child)
        tcMar = OxmlElement("w:tcMar")
        for m, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
            node = OxmlElement(f"w:{m}")
            node.set(qn("w:w"), str(val))
            node.set(qn("w:type"), "dxa")
            tcMar.append(node)
        tcPr.append(tcMar)

    def set_cell_borders(
        cell: Any,
        top: Optional[Tuple[str, str]] = None,
        bottom: Optional[Tuple[str, str]] = None,
        left: Optional[Tuple[str, str]] = None,
        right: Optional[Tuple[str, str]] = None,
    ) -> None:
        tcPr = cell._tc.get_or_add_tcPr()
        for child in list(tcPr):
            if child.tag == qn("w:tcBorders"):
                tcPr.remove(child)
        tcBorders = OxmlElement("w:tcBorders")
        for side, spec_b in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
            el = OxmlElement(f"w:{side}")
            if spec_b is None:
                el.set(qn("w:val"), "none")
            else:
                el.set(qn("w:val"), "single")
                el.set(qn("w:sz"), str(spec_b[0]))
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), spec_b[1].lstrip("#"))
            tcBorders.append(el)
        tcPr.append(tcBorders)

    def set_table_fixed_widths(table: Any, widths_mm: Sequence[float]) -> None:
        table.autofit = False
        tblPr = table._tbl.tblPr
        total_dxa = sum(_mm_to_dxa(w) for w in widths_mm)
        for tag in ("w:tblW", "w:tblLayout", "w:tblBorders"):
            for child in list(tblPr):
                if child.tag == qn(tag):
                    tblPr.remove(child)
        tblW = OxmlElement("w:tblW")
        tblW.set(qn("w:w"), str(total_dxa))
        tblW.set(qn("w:type"), "dxa")
        tblPr.append(tblW)
        tblLayout = OxmlElement("w:tblLayout")
        tblLayout.set(qn("w:type"), "fixed")
        tblPr.append(tblLayout)
        tblPr.append(
            parse_xml(
                f'<w:tblBorders {nsdecls("w")}>'
                '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
                '<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/>'
                "</w:tblBorders>"
            )
        )
        old_grid = table._tbl.find(qn("w:tblGrid"))
        if old_grid is not None:
            table._tbl.remove(old_grid)
        tblGrid = OxmlElement("w:tblGrid")
        for w in widths_mm:
            gc = OxmlElement("w:gridCol")
            gc.set(qn("w:w"), str(_mm_to_dxa(w)))
            tblGrid.append(gc)
        tblPr.addnext(tblGrid)
        for row in table.rows:
            for ci, w in enumerate(widths_mm):
                if ci >= len(row.cells):
                    break
                tcPr = row.cells[ci]._tc.get_or_add_tcPr()
                for child in list(tcPr):
                    if child.tag == qn("w:tcW"):
                        tcPr.remove(child)
                tcW = OxmlElement("w:tcW")
                tcW.set(qn("w:w"), str(_mm_to_dxa(w)))
                tcW.set(qn("w:type"), "dxa")
                tcPr.append(tcW)

    def set_row_flag(row: Any, flag_name: str) -> None:
        trPr = row._tr.get_or_add_trPr()
        if trPr.find(qn(flag_name)) is None:
            trPr.append(OxmlElement(flag_name))

    def add_p_border_bottom(paragraph: Any, color_hex: str, sz: str = "6") -> None:
        pPr = paragraph._p.get_or_add_pPr()
        pBdr = parse_xml(
            f'<w:pBdr {nsdecls("w")}>'
            f'<w:bottom w:val="single" w:sz="{sz}" w:space="2" w:color="{color_hex.lstrip("#")}"/>'
            "</w:pBdr>"
        )
        pPr.append(pBdr)

    def add_inline_runs(
        paragraph: Any,
        text: str,
        *,
        size_pt: float = body_pt,
        color: Any = c_text,
        bold_default: bool = False,
        italic_default: bool = False,
    ) -> None:
        lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for li, line in enumerate(lines):
            if li > 0:
                paragraph.add_run().add_break()
            for chunk, is_b, is_i in _parse_inline_runs(line):
                if not chunk:
                    continue
                r = paragraph.add_run(chunk)
                r.font.name = font_name
                r.font.size = Pt(size_pt)
                r.font.color.rgb = color
                r.bold = bold_default or is_b
                r.italic = italic_default or is_i

    def add_word_field(paragraph: Any, field_name: str, size_pt: float, color: Any) -> None:
        def _new_run() -> Any:
            r = paragraph.add_run()
            r.font.name = font_name
            r.font.size = Pt(size_pt)
            r.font.color.rgb = color
            return r

        r_begin = _new_run()
        fc_begin = OxmlElement("w:fldChar")
        fc_begin.set(qn("w:fldCharType"), "begin")
        r_begin._r.append(fc_begin)

        r_instr = _new_run()
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = f" {field_name} "
        r_instr._r.append(instr)

        r_sep = _new_run()
        fc_sep = OxmlElement("w:fldChar")
        fc_sep.set(qn("w:fldCharType"), "separate")
        r_sep._r.append(fc_sep)

        r_txt = _new_run()
        r_txt.text = "1"

        r_end = _new_run()
        fc_end = OxmlElement("w:fldChar")
        fc_end.set(qn("w:fldCharType"), "end")
        r_end._r.append(fc_end)

    def clear_cell_p(cell: Any) -> Any:
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        return p

    def add_spacer_p(pt_val: float) -> None:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(max(1.0, pt_val))
        p.paragraph_format.line_spacing = Pt(1)

    doc = Document()
    if spec.get("title"):
        doc.core_properties.title = str(spec["title"])

    normal = doc.styles["Normal"]
    normal.font.name = font_name
    normal.font.size = Pt(body_pt)
    normal.font.color.rgb = c_text

    section = doc.sections[0]
    section.page_width = Mm(page["width_mm"])
    section.page_height = Mm(page["height_mm"])
    section.orientation = WD_ORIENT.LANDSCAPE if page["orientation"] == "landscape" else WD_ORIENT.PORTRAIT
    top_mm, right_mm, bottom_mm, left_mm = page["margins_mm"]
    section.top_margin = Mm(max(top_mm, 13.5) if spec.get("running_header") else top_mm)
    section.right_margin = Mm(right_mm)
    section.bottom_margin = Mm(max(bottom_mm, 13.5) if spec.get("footer") else bottom_mm)
    section.left_margin = Mm(left_mm)
    section.header_distance = Mm(6)
    section.footer_distance = Mm(6)

    # Running header
    if spec.get("running_header"):
        hp = section.header.paragraphs[0]
        hp.paragraph_format.space_before = Pt(0)
        hp.paragraph_format.space_after = Pt(2)
        add_inline_runs(hp, str(spec["running_header"]), size_pt=7.5, color=c_muted)
        add_p_border_bottom(hp, border_h, sz="4")

    # Footer con campi PAGE / NUMPAGES
    footer_text, footer_page_nums = _resolve_footer(spec)
    if footer_text or footer_page_nums:
        section.footer.paragraphs[0].paragraph_format.space_after = Pt(0)
        ftbl = section.footer.add_table(rows=1, cols=2 if (footer_text and footer_page_nums) else 1, width=Mm(content_w_mm))
        ftbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        if footer_text and footer_page_nums:
            set_table_fixed_widths(ftbl, [content_w_mm * 0.78, content_w_mm * 0.22])
            c_left, c_right = ftbl.rows[0].cells[0], ftbl.rows[0].cells[1]
            set_cell_borders(c_left, top=("4", border_h))
            set_cell_borders(c_right, top=("4", border_h))
            set_cell_margins(c_left, top=45, bottom=0, left=0, right=60)
            set_cell_margins(c_right, top=45, bottom=0, left=0, right=0)
            pl = clear_cell_p(c_left)
            add_inline_runs(pl, footer_text, size_pt=7.5, color=c_muted)
            pr = clear_cell_p(c_right)
            pr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            add_inline_runs(pr, "Pagina ", size_pt=7.5, color=c_muted)
            add_word_field(pr, "PAGE", 7.5, c_muted)
            add_inline_runs(pr, " di ", size_pt=7.5, color=c_muted)
            add_word_field(pr, "NUMPAGES", 7.5, c_muted)
        elif footer_text:
            set_table_fixed_widths(ftbl, [content_w_mm])
            c_only = ftbl.rows[0].cells[0]
            set_cell_borders(c_only, top=("4", border_h))
            set_cell_margins(c_only, top=45, bottom=0, left=0, right=0)
            pl = clear_cell_p(c_only)
            add_inline_runs(pl, footer_text, size_pt=7.5, color=c_muted)
        else:
            set_table_fixed_widths(ftbl, [content_w_mm])
            c_only = ftbl.rows[0].cells[0]
            set_cell_borders(c_only, top=("4", border_h))
            set_cell_margins(c_only, top=45, bottom=0, left=0, right=0)
            pr = clear_cell_p(c_only)
            pr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            add_inline_runs(pr, "Pagina ", size_pt=7.5, color=c_muted)
            add_word_field(pr, "PAGE", 7.5, c_muted)
            add_inline_runs(pr, " di ", size_pt=7.5, color=c_muted)
            add_word_field(pr, "NUMPAGES", 7.5, c_muted)
        # Rimuove paragrafo vuoto sopra la tabella footer
        p0 = section.footer.paragraphs[0]._element
        p0.getparent().remove(p0)

    # Header principale documento
    hdr = spec.get("header")
    if isinstance(hdr, dict):
        brand = str(hdr.get("brand") or hdr.get("title") or "").strip()
        subtitle = str(hdr.get("subtitle") or "").strip()
        details = _as_lines(hdr.get("details"))
        badge_title = str(hdr.get("badge_title") or "").strip()
        badge_style = str(hdr.get("badge_style") or ("solid" if badge_title else "plain")).strip().lower()
        meta_items = hdr.get("meta") if isinstance(hdr.get("meta"), list) else _as_lines(hdr.get("meta"))
        logo_path = _resolve_logo_path(hdr.get("logo"), spec_dir)
        has_right = bool(badge_title or meta_items)

        htbl = doc.add_table(rows=1, cols=2 if has_right else 1)
        htbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        if has_right:
            set_table_fixed_widths(htbl, [content_w_mm * 0.62, content_w_mm * 0.38])
        else:
            set_table_fixed_widths(htbl, [content_w_mm])

        cl = htbl.rows[0].cells[0]
        cl.vertical_alignment = WD_ALIGN_VERTICAL.TOP
        set_cell_margins(cl, top=0, bottom=80, left=0, right=120)
        if hdr.get("border_bottom", True) and badge_style != "solid":
            set_cell_borders(cl, bottom=("12", primary_h))
        pl = clear_cell_p(cl)
        if logo_path is not None:
            pl.add_run().add_picture(str(logo_path), width=Mm(30))
            pl = cl.add_paragraph()
            pl.paragraph_format.space_before = Pt(2)
            pl.paragraph_format.space_after = Pt(0)
        if brand:
            add_inline_runs(pl, brand, size_pt=14.5 if compact else 16.5, color=c_primary, bold_default=True)
            pl.paragraph_format.space_after = Pt(1.5)
        if subtitle:
            ps = cl.add_paragraph()
            ps.paragraph_format.space_before = Pt(0)
            ps.paragraph_format.space_after = Pt(2.5)
            add_inline_runs(ps, subtitle, size_pt=8.4 if compact else 9.2, color=c_text, bold_default=True)
        if details:
            pd = cl.add_paragraph()
            pd.paragraph_format.space_before = Pt(0)
            pd.paragraph_format.space_after = Pt(0)
            add_inline_runs(pd, "\n".join(details), size_pt=7.5 if compact else 8.0, color=c_muted)

        if has_right:
            cr = htbl.rows[0].cells[1]
            if badge_style == "solid":
                cr.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                set_shading(cr, primary_h)
                set_cell_margins(cr, top=110, bottom=110, left=140, right=150)
                t_col = c_white
                m_col = RGBColor(0xE2, 0xE8, 0xF0)
            else:
                cr.vertical_alignment = WD_ALIGN_VERTICAL.TOP
                set_cell_margins(cr, top=0, bottom=80, left=100, right=20)
                if hdr.get("border_bottom", True):
                    set_cell_borders(cr, bottom=("12", primary_h))
                t_col = c_primary
                m_col = c_text
            pr = clear_cell_p(cr)
            pr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if badge_title:
                add_inline_runs(pr, badge_title, size_pt=14.0 if compact else 16.0, color=t_col, bold_default=True)
                pr.paragraph_format.space_after = Pt(2.5)
            if meta_items:
                pm = cr.add_paragraph() if badge_title else pr
                pm.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                pm.paragraph_format.space_before = Pt(0)
                pm.paragraph_format.space_after = Pt(0)
                for mi, m in enumerate(meta_items):
                    if mi > 0:
                        pm.add_run().add_break()
                    if isinstance(m, dict):
                        lbl = str(m.get("label") or "").strip()
                        val = str(m.get("value") or "").strip()
                        if lbl:
                            add_inline_runs(pm, f"{lbl}: ", size_pt=7.6, color=m_col, bold_default=True)
                        add_inline_runs(pm, val, size_pt=7.6, color=m_col)
                    else:
                        add_inline_runs(pm, str(m), size_pt=7.6, color=m_col)
        add_spacer_p(8 if compact else 11)

    # Blocks
    blocks = spec.get("blocks") if isinstance(spec.get("blocks"), list) else []
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        btype = str(blk.get("type") or "").strip().lower()

        if btype == "info_grid":
            cards = [c for c in (blk.get("cards") or []) if isinstance(c, dict)]
            if not cards:
                continue
            n = len(cards)
            spacer_mm = 4.0 if n >= 2 else 0.0
            card_mm = (content_w_mm - spacer_mm * (n - 1)) / n
            widths: List[float] = []
            for i in range(n):
                if i > 0:
                    widths.append(spacer_mm)
                widths.append(card_mm)
            tbl = doc.add_table(rows=1, cols=len(widths))
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            set_table_fixed_widths(tbl, widths)
            for i, card in enumerate(cards):
                cell = tbl.rows[0].cells[i * 2]
                set_shading(cell, light_bg_h)
                set_cell_borders(cell, top=("12", primary_h))
                set_cell_margins(cell, top=80, bottom=80, left=120, right=120)
                p = clear_cell_p(cell)
                if card.get("label"):
                    add_inline_runs(p, str(card["label"]).upper(), size_pt=6.8, color=c_accent, bold_default=True)
                    p.paragraph_format.space_after = Pt(2)
                    p = cell.add_paragraph()
                    p.paragraph_format.space_before = Pt(0)
                    p.paragraph_format.space_after = Pt(0)
                if card.get("title"):
                    add_inline_runs(p, str(card["title"]), size_pt=9.5, color=c_primary, bold_default=True)
                    p.paragraph_format.space_after = Pt(1.5)
                    p = cell.add_paragraph()
                    p.paragraph_format.space_before = Pt(0)
                    p.paragraph_format.space_after = Pt(0)
                lines = _as_lines(card.get("lines"))
                if lines:
                    add_inline_runs(p, "\n".join(lines), size_pt=7.8, color=c_text)
            add_spacer_p(7 if compact else 10)

        elif btype == "heading":
            lvl = max(1, min(3, int(blk.get("level") or 2)))
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.space_before = Pt(9 if lvl == 1 else (7 if lvl == 2 else 5))
            p.paragraph_format.space_after = Pt(3)
            sz = 12.0 if lvl == 1 else (9.2 if lvl == 2 else 8.6)
            col = c_accent if lvl == 3 else c_primary
            add_inline_runs(p, str(blk.get("text") or ""), size_pt=sz, color=col, bold_default=True)
            if lvl in (1, 2) and blk.get("underline") is not False:
                add_p_border_bottom(p, primary_h, sz="8" if lvl == 1 else "6")

        elif btype == "paragraph":
            p = doc.add_paragraph()
            p.alignment = align_map.get(str(blk.get("align") or "left").lower(), WD_ALIGN_PARAGRAPH.LEFT)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(5.5 if compact else 7.5)
            p.paragraph_format.line_spacing = 1.22
            add_inline_runs(
                p,
                str(blk.get("text") or ""),
                size_pt=7.8 if blk.get("muted") else body_pt,
                color=c_muted if blk.get("muted") else c_text,
                bold_default=bool(blk.get("bold")),
                italic_default=bool(blk.get("italic")),
            )

        elif btype in ("bullets", "numbered"):
            items = blk.get("items") or []
            for idx, item in enumerate(items, start=1):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Mm(5.5)
                p.paragraph_format.first_line_indent = Mm(-3.5)
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(2.5)
                prefix = "•  " if btype == "bullets" else f"{idx}.  "
                add_inline_runs(p, prefix, size_pt=body_pt, color=c_primary, bold_default=True)
                if isinstance(item, dict):
                    lbl = str(item.get("label") or "").strip()
                    txt = str(item.get("text") or "").strip()
                    if lbl:
                        add_inline_runs(p, f"{lbl}: ", size_pt=body_pt, color=c_text, bold_default=True)
                    add_inline_runs(p, txt, size_pt=body_pt, color=c_text)
                else:
                    add_inline_runs(p, str(item), size_pt=body_pt, color=c_text)
            add_spacer_p(3)

        elif btype == "callout":
            tone = str(blk.get("tone") or "info").lower()
            bar_hex, bg_hex = CALLOUT_TONES.get(tone, CALLOUT_TONES["info"])
            tbl = doc.add_table(rows=1, cols=1)
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            set_table_fixed_widths(tbl, [content_w_mm])
            cell = tbl.rows[0].cells[0]
            set_shading(cell, bg_hex)
            set_cell_borders(cell, left=("18", bar_hex))
            set_cell_margins(cell, top=80, bottom=80, left=130, right=120)
            p = clear_cell_p(cell)
            if blk.get("title"):
                add_inline_runs(
                    p,
                    str(blk["title"]),
                    size_pt=8.2,
                    color=RGBColor(*_hex_to_rgb(bar_hex)),
                    bold_default=True,
                )
                p.paragraph_format.space_after = Pt(2)
                p = cell.add_paragraph()
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(0)
            body_lines = _as_lines(blk.get("lines")) or ([str(blk["text"])] if blk.get("text") else [])
            if body_lines:
                add_inline_runs(p, "\n".join(body_lines), size_pt=8.0, color=c_text)
            add_spacer_p(6)

        elif btype == "kpi_row":
            items = [x for x in (blk.get("items") or []) if isinstance(x, dict)]
            if not items:
                continue
            n = len(items)
            spacer_mm = 3.5 if n >= 2 else 0.0
            card_mm = (content_w_mm - spacer_mm * (n - 1)) / n
            widths = []
            for i in range(n):
                if i > 0:
                    widths.append(spacer_mm)
                widths.append(card_mm)
            tbl = doc.add_table(rows=1, cols=len(widths))
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            set_table_fixed_widths(tbl, widths)
            for i, it in enumerate(items):
                cell = tbl.rows[0].cells[i * 2]
                set_shading(cell, light_bg_h)
                set_cell_borders(cell, top=("12", primary_h))
                set_cell_margins(cell, top=85, bottom=85, left=80, right=80)
                p = clear_cell_p(cell)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                if it.get("label"):
                    add_inline_runs(p, str(it["label"]).upper(), size_pt=6.8, color=c_muted, bold_default=True)
                    p.paragraph_format.space_after = Pt(2)
                    p = cell.add_paragraph()
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p.paragraph_format.space_before = Pt(0)
                    p.paragraph_format.space_after = Pt(0)
                if it.get("value") is not None:
                    add_inline_runs(p, str(it["value"]), size_pt=13.0, color=c_primary, bold_default=True)
                    p.paragraph_format.space_after = Pt(1)
                if it.get("sub"):
                    ps = cell.add_paragraph()
                    ps.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    ps.paragraph_format.space_before = Pt(0)
                    ps.paragraph_format.space_after = Pt(0)
                    add_inline_runs(ps, str(it["sub"]), size_pt=7.0, color=c_muted)
            add_spacer_p(7)

        elif btype == "table":
            columns = blk.get("columns") or []
            rows = [r for r in (blk.get("rows") or []) if isinstance(r, (list, tuple))]
            n_cols = len(columns) or (max((len(r) for r in rows), default=0))
            if n_cols == 0:
                continue
            fracs = _compute_col_fracs(columns, n_cols)
            col_widths_mm = [content_w_mm * f for f in fracs]
            col_aligns = [
                str(c.get("align") or "left").lower() if isinstance(c, dict) else "left"
                for c in (columns[:n_cols] + [{}] * max(0, n_cols - len(columns)))
            ]
            has_hdr = bool(columns)
            tbl = doc.add_table(rows=(1 if has_hdr else 0) + len(rows), cols=n_cols)
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            set_table_fixed_widths(tbl, col_widths_mm)

            r_offset = 0
            if has_hdr:
                hrow = tbl.rows[0]
                set_row_flag(hrow, "w:tblHeader")
                set_row_flag(hrow, "w:cantSplit")
                for ci in range(n_cols):
                    col = columns[ci]
                    lbl = str(col.get("label") or "") if isinstance(col, dict) else str(col)
                    cell = hrow.cells[ci]
                    set_shading(cell, primary_h)
                    set_cell_margins(cell, top=80, bottom=80, left=85, right=85)
                    set_cell_borders(cell, bottom=("8", primary_h))
                    p = clear_cell_p(cell)
                    p.alignment = align_map.get(col_aligns[ci], WD_ALIGN_PARAGRAPH.LEFT)
                    add_inline_runs(p, lbl, size_pt=7.9, color=c_white, bold_default=True)
                r_offset = 1

            striped = bool(blk.get("striped", True))
            for ri, row_data in enumerate(rows):
                drow = tbl.rows[r_offset + ri]
                set_row_flag(drow, "w:cantSplit")
                is_alt = striped and (ri % 2 == 1)
                for ci in range(n_cols):
                    val = row_data[ci] if ci < len(row_data) else ""
                    cell = drow.cells[ci]
                    if is_alt:
                        set_shading(cell, alt_bg_h)
                    set_cell_margins(cell, top=75, bottom=75, left=85, right=85)
                    set_cell_borders(cell, bottom=("4", border_h))
                    p = clear_cell_p(cell)
                    p.alignment = align_map.get(col_aligns[ci], WD_ALIGN_PARAGRAPH.LEFT)
                    if isinstance(val, dict):
                        if val.get("title"):
                            add_inline_runs(p, str(val["title"]), size_pt=8.1, color=c_text, bold_default=True)
                            if val.get("subtitle"):
                                p.paragraph_format.space_after = Pt(1.5)
                                ps = cell.add_paragraph()
                                ps.alignment = align_map.get(col_aligns[ci], WD_ALIGN_PARAGRAPH.LEFT)
                                ps.paragraph_format.space_before = Pt(0)
                                ps.paragraph_format.space_after = Pt(0)
                                add_inline_runs(ps, str(val["subtitle"]), size_pt=7.4, color=c_muted)
                        elif val.get("subtitle"):
                            add_inline_runs(p, str(val["subtitle"]), size_pt=7.4, color=c_muted)
                    else:
                        add_inline_runs(p, str(val if val is not None else ""), size_pt=8.0, color=c_text)

            if blk.get("footnote"):
                pf = doc.add_paragraph()
                pf.paragraph_format.space_before = Pt(2)
                pf.paragraph_format.space_after = Pt(7 if compact else 10)
                add_inline_runs(pf, str(blk["footnote"]), size_pt=7.2, color=c_muted, italic_default=True)
            else:
                add_spacer_p(6)

        elif btype == "summary_split":
            left_cfg = blk.get("left") if isinstance(blk.get("left"), dict) else {}
            totals = [t for t in (blk.get("totals") or []) if isinstance(t, dict)]
            left_pct = max(25.0, min(75.0, _parse_pct_float(blk.get("left_width")) or 54.0))
            left_mm = content_w_mm * (left_pct / 100.0)
            right_mm = content_w_mm - left_mm

            tbl = doc.add_table(rows=1, cols=2)
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            set_table_fixed_widths(tbl, [left_mm, right_mm])
            set_row_flag(tbl.rows[0], "w:cantSplit")

            cl, cr = tbl.rows[0].cells[0], tbl.rows[0].cells[1]
            set_cell_margins(cl, top=20, bottom=20, left=0, right=140)
            set_cell_margins(cr, top=0, bottom=0, left=0, right=0)

            pl = clear_cell_p(cl)
            if left_cfg.get("title"):
                add_inline_runs(pl, str(left_cfg["title"]).upper(), size_pt=7.3, color=c_primary, bold_default=True)
                pl.paragraph_format.space_after = Pt(2.5)
                pl = cl.add_paragraph()
                pl.paragraph_format.space_before = Pt(0)
                pl.paragraph_format.space_after = Pt(0)
            lines = _as_lines(left_cfg.get("lines"))
            if lines:
                add_inline_runs(pl, "\n".join(lines), size_pt=7.7, color=c_text)
            if left_cfg.get("note"):
                pn = cl.add_paragraph()
                pn.paragraph_format.space_before = Pt(3)
                pn.paragraph_format.space_after = Pt(0)
                add_inline_runs(pn, str(left_cfg["note"]), size_pt=7.3, color=c_muted, italic_default=True)

            if totals:
                p0 = cr.paragraphs[0]._element
                ttbl = cr.add_table(rows=len(totals), cols=2)
                ttbl.alignment = WD_TABLE_ALIGNMENT.RIGHT
                set_table_fixed_widths(ttbl, [right_mm * 0.62, right_mm * 0.38])
                for ti, t in enumerate(totals):
                    em = bool(t.get("emphasis"))
                    c0, c1 = ttbl.rows[ti].cells[0], ttbl.rows[ti].cells[1]
                    for cc in (c0, c1):
                        if em:
                            set_shading(cc, light_bg_h)
                            set_cell_borders(cc, top=("10", primary_h), bottom=("10", primary_h))
                            set_cell_margins(cc, top=70, bottom=70, left=80, right=80)
                        else:
                            set_cell_borders(cc, bottom=("4", border_h))
                            set_cell_margins(cc, top=55, bottom=55, left=80, right=80)
                    pt0 = clear_cell_p(c0)
                    pt1 = clear_cell_p(c1)
                    pt1.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    add_inline_runs(pt0, str(t.get("label") or ""), size_pt=8.9 if em else 8.1, color=c_primary if em else c_text, bold_default=em)
                    add_inline_runs(pt1, str(t.get("value") or ""), size_pt=8.9 if em else 8.1, color=c_primary if em else c_text, bold_default=em)
                p0.getparent().remove(p0)
            add_spacer_p(7 if compact else 10)

        elif btype == "key_value":
            rows = [r for r in (blk.get("rows") or []) if isinstance(r, dict)]
            if not rows:
                continue
            lw_pct = max(15.0, min(60.0, _parse_pct_float(blk.get("label_width")) or 30.0))
            lw_mm = content_w_mm * (lw_pct / 100.0)
            rw_mm = content_w_mm - lw_mm
            tbl = doc.add_table(rows=len(rows), cols=2)
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            set_table_fixed_widths(tbl, [lw_mm, rw_mm])
            for ri, r in enumerate(rows):
                set_row_flag(tbl.rows[ri], "w:cantSplit")
                c0, c1 = tbl.rows[ri].cells[0], tbl.rows[ri].cells[1]
                for cc in (c0, c1):
                    set_cell_borders(cc, bottom=("4", border_h))
                    set_cell_margins(cc, top=55, bottom=55, left=40, right=60)
                p0 = clear_cell_p(c0)
                p1 = clear_cell_p(c1)
                add_inline_runs(p0, str(r.get("label") or ""), size_pt=8.0, color=c_primary, bold_default=True)
                add_inline_runs(p1, str(r.get("value") or ""), size_pt=8.0, color=c_text)
            add_spacer_p(6 if compact else 9)

        elif btype == "signatures":
            cols = [str(c) for c in (blk.get("columns") or []) if str(c).strip()]
            if blk.get("intro"):
                pi = doc.add_paragraph()
                pi.paragraph_format.space_before = Pt(3)
                pi.paragraph_format.space_after = Pt(18)
                add_inline_runs(pi, str(blk["intro"]), size_pt=7.8, color=c_muted, italic_default=True)
            else:
                add_spacer_p(18)
            if cols:
                tbl = doc.add_table(rows=1, cols=len(cols))
                tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
                w_mm = content_w_mm / len(cols)
                set_table_fixed_widths(tbl, [w_mm] * len(cols))
                for ci, lbl in enumerate(cols):
                    cell = tbl.rows[0].cells[ci]
                    set_cell_margins(cell, top=40, bottom=0, left=0, right=200 if ci < len(cols) - 1 else 0)
                    set_cell_borders(cell, top=("6", border_h))
                    p = clear_cell_p(cell)
                    add_inline_runs(p, lbl, size_pt=7.6, color=c_muted)

        elif btype == "divider":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(6)
            add_p_border_bottom(p, border_h, sz="6")

        elif btype == "spacer":
            add_spacer_p(float(blk.get("pt") or 8))

        elif btype == "page_break":
            doc.add_page_break()

    out_resolved = out_path.expanduser().resolve()
    out_resolved.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Optional[str] = None
    if backup and out_resolved.exists():
        bak_path = out_resolved.with_name(f"{out_resolved.name}.bak")
        shutil.copy2(out_resolved, bak_path)
        backup_path = str(bak_path)

    tmp_docx = out_resolved.with_name(f".{out_resolved.name}.{os.getpid()}.tmp")
    try:
        doc.save(str(tmp_docx))
        os.replace(tmp_docx, out_resolved)
    finally:
        if tmp_docx.exists():
            try:
                tmp_docx.unlink()
            except OSError:
                pass

    res: Dict[str, Any] = {
        "ok": True,
        "path": str(out_resolved),
        "bytes": out_resolved.stat().st_size,
    }
    if backup_path:
        res["backup_path"] = backup_path
    return res


# ---------------------------------------------------------------------------
# Entrypoint build & CLI
# ---------------------------------------------------------------------------

def _normalize_spec(spec: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Normalizza alias comuni della spec JSON e segnala blocchi vuoti o sconosciuti."""
    import copy

    norm = copy.deepcopy(spec)
    warnings: List[str] = []

    hdr = norm.get("header")
    if isinstance(hdr, dict) and isinstance(hdr.get("meta"), list):
        new_meta: List[Any] = []
        for m in hdr["meta"]:
            if isinstance(m, (list, tuple)) and len(m) == 2:
                new_meta.append({"label": str(m[0]), "value": str(m[1])})
            else:
                new_meta.append(m)
        hdr["meta"] = new_meta

    raw_blocks = norm.get("blocks")
    if not isinstance(raw_blocks, list):
        return norm, warnings

    supported_set = set(SUPPORTED_BLOCKS)
    new_blocks: List[Any] = []
    for idx, blk in enumerate(raw_blocks):
        if not isinstance(blk, dict):
            warnings.append(f"blocks[{idx}]: ignorato perché non è un oggetto JSON.")
            continue
        btype = str(blk.get("type") or "").strip().lower()
        if btype not in supported_set:
            warnings.append(f"blocks[{idx}]: tipo sconosciuto '{btype}'.")
            continue

        if btype == "info_grid":
            if not blk.get("cards"):
                cards: List[Dict[str, Any]] = []
                if isinstance(blk.get("items"), list):
                    cards = [c for c in blk["items"] if isinstance(c, dict)]
                else:
                    for side in ("left", "right"):
                        s_val = blk.get(side)
                        if isinstance(s_val, dict):
                            cards.append(s_val)
                if cards:
                    blk["cards"] = cards
            if not blk.get("cards"):
                warnings.append(f"blocks[{idx}] (info_grid): nessuna card valida trovata.")

        elif btype == "table":
            if not blk.get("columns") and isinstance(blk.get("headers"), list):
                hdrs = blk["headers"]
                aligns = blk.get("align") if isinstance(blk.get("align"), list) else []
                widths = blk.get("widths") if isinstance(blk.get("widths"), list) else []
                cols: List[Dict[str, Any]] = []
                for ci, h in enumerate(hdrs):
                    cobj = dict(h) if isinstance(h, dict) else {"label": str(h)}
                    if "align" not in cobj and ci < len(aligns) and aligns[ci]:
                        cobj["align"] = str(aligns[ci])
                    if "width" not in cobj and ci < len(widths) and widths[ci]:
                        cobj["width"] = str(widths[ci])
                    cols.append(cobj)
                blk["columns"] = cols
            if not blk.get("columns") and not blk.get("rows"):
                warnings.append(f"blocks[{idx}] (table): né columns né rows specificati.")

        elif btype == "summary_split":
            left_val = blk.get("left")
            if isinstance(left_val, str):
                blk["left"] = {"lines": _as_lines(left_val)}
            elif isinstance(left_val, (list, tuple)):
                blk["left"] = {"lines": _as_lines(left_val)}
            if not blk.get("totals"):
                alt_tot = blk.get("right") if isinstance(blk.get("right"), list) else blk.get("rows")
                if isinstance(alt_tot, list):
                    blk["totals"] = alt_tot
            if not blk.get("left") and not blk.get("totals"):
                warnings.append(f"blocks[{idx}] (summary_split): né left né totals specificati.")

        elif btype == "key_value":
            if not blk.get("rows") and isinstance(blk.get("items"), list):
                blk["rows"] = blk["items"]
            if isinstance(blk.get("rows"), list):
                kv_rows: List[Dict[str, Any]] = []
                for r in blk["rows"]:
                    if isinstance(r, dict):
                        kv_rows.append(r)
                    elif isinstance(r, (list, tuple)) and len(r) == 2:
                        kv_rows.append({"label": str(r[0]), "value": str(r[1])})
                blk["rows"] = kv_rows
            if not blk.get("rows"):
                warnings.append(f"blocks[{idx}] (key_value): nessuna riga valida trovata.")

        elif btype == "kpi_row":
            if not blk.get("items"):
                warnings.append(f"blocks[{idx}] (kpi_row): nessun item valido trovato.")

        elif btype in ("bullets", "numbered"):
            if not blk.get("items"):
                warnings.append(f"blocks[{idx}] ({btype}): lista items vuota.")

        elif btype == "signatures":
            if not blk.get("columns"):
                alt_cols = blk.get("items") if isinstance(blk.get("items"), list) else blk.get("labels")
                if isinstance(alt_cols, list):
                    blk["columns"] = alt_cols
            if isinstance(blk.get("columns"), list):
                sig_cols: List[str] = []
                for c in blk["columns"]:
                    if isinstance(c, dict):
                        lbl = str(c.get("label") or c.get("title") or "").strip()
                        if lbl:
                            sig_cols.append(lbl)
                    elif str(c).strip():
                        sig_cols.append(str(c))
                blk["columns"] = sig_cols
            if not blk.get("columns"):
                warnings.append(f"blocks[{idx}] (signatures): nessuna colonna firma trovata.")

        new_blocks.append(blk)

    norm["blocks"] = new_blocks
    return norm, warnings


def build_document(
    spec: Dict[str, Any],
    *,
    docx_out: Optional[Path] = None,
    pdf_out: Optional[Path] = None,
    vision_dir: Optional[Path] = None,
    dpi: int = 150,
    no_backup: bool = False,
    spec_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    if docx_out is None and pdf_out is None:
        raise ValueError("Specificare almeno uno tra --docx e --pdf.")

    norm_spec, warnings = _normalize_spec(spec)
    theme = _resolve_theme(norm_spec)
    page = _resolve_page(norm_spec, theme)
    result: Dict[str, Any] = {"ok": True}
    if warnings:
        result["warnings"] = warnings

    if docx_out is not None:
        result["docx"] = _docx_build(
            norm_spec,
            docx_out,
            theme=theme,
            page=page,
            spec_dir=spec_dir,
            backup=not no_backup,
        )

    if pdf_out is not None:
        from tools.pdf_generator import render_pdf

        html_src = render_html(norm_spec, theme=theme, page=page, spec_dir=spec_dir)
        top_mm, right_mm, bottom_mm, left_mm = page["margins_mm"]
        margin_spec = (
            f"{_mm_to_pt(top_mm):.1f},"
            f"{_mm_to_pt(right_mm):.1f},"
            f"{_mm_to_pt(bottom_mm):.1f},"
            f"{_mm_to_pt(left_mm):.1f}"
        )
        footer_text, page_numbers = _resolve_footer(norm_spec)
        running_header = str(norm_spec.get("running_header") or "").strip() or None
        base_dir = spec_dir
        hdr = norm_spec.get("header")
        if isinstance(hdr, dict):
            lp = _resolve_logo_path(hdr.get("logo"), spec_dir)
            if lp is not None:
                base_dir = lp.parent

        result["pdf"] = render_pdf(
            html_src,
            pdf_out,
            page_size=page["size"],
            orientation=page["orientation"],
            margin_spec=margin_spec,
            title=str(norm_spec.get("title") or "").strip() or None,
            use_default_css=False,
            base_dir=base_dir,
            header=running_header,
            footer=footer_text,
            page_numbers=page_numbers,
            backup=not no_backup,
        )

        if vision_dir is not None:
            from tools.pdf_vision_prep import export_vision_pages

            result["vision"] = export_vision_pages(
                result["pdf"]["path"],
                out_dir=vision_dir,
                dpi=int(dpi),
            )

    return result


def get_schema() -> Dict[str, Any]:
    return {
        "ok": True,
        "themes": list(THEME_PRESETS.keys()),
        "page_sizes": list(PAGE_SIZES_MM.keys()),
        "blocks": SUPPORTED_BLOCKS,
        "top_level_fields": [
            "title",
            "theme{style,primary,accent,text,muted,light_bg,alt_bg,border,font,compact}",
            "page{size,orientation,margins_mm}",
            "header{brand,subtitle,details[],logo,badge_title,badge_style,meta[],border_bottom}",
            "running_header",
            "footer{text,page_numbers}",
            "blocks[]",
        ],
        "header_meta_format": "list of str | {label,value} | [label,value]",
        "block_schemas": {
            "info_grid": "{cards:[{label,title,lines[]}]} (aliases: left/right/items)",
            "heading": "{text,level:1|2|3,underline:bool}",
            "paragraph": "{text,muted:bool,italic:bool,bold:bool,align}",
            "bullets": "{items:[str|{label,text}]}",
            "numbered": "{items:[str|{label,text}]}",
            "callout": "{title,text|lines[],tone:info|warning|success|neutral}",
            "kpi_row": "{items:[{label,value,sub}]}",
            "table": "{columns:[str|{label,width,align}],rows:[[str|{title,subtitle}]],striped:bool,footnote} (aliases: headers,align,widths)",
            "summary_split": "{left:{title,lines[],note},totals:[{label,value,emphasis:bool}],left_width} (aliases: right,rows)",
            "key_value": "{rows:[{label,value}],label_width} (aliases: items, [label,value])",
            "signatures": "{intro,columns:[str]} (aliases: items,labels)",
            "divider": "{}",
            "spacer": "{pt:number}",
            "page_break": "{}",
        },
        "inline_markup": ["**bold**", "*italic*", "\\n"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Builder universale DOCX + PDF da specifica JSON compatta (zero script python-docx/HTML ad-hoc)."
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_schema = sub.add_parser("schema", help="Mostra lo schema JSON supportato.")
    p_schema.add_argument("--json", action="store_true", help="Output JSON.")

    p_build = sub.add_parser("build", help="Genera .docx, .pdf o entrambi da una specifica JSON.")
    src = p_build.add_mutually_exclusive_group(required=True)
    src.add_argument("--spec", help="Percorso file JSON della specifica documento.")
    src.add_argument("--spec-stdin", action="store_true", help="Legge la specifica JSON da stdin.")
    p_build.add_argument("--docx", default=None, help="Percorso output .docx.")
    p_build.add_argument("--pdf", default=None, help="Percorso output .pdf.")
    p_build.add_argument("--vision-dir", default=None, help="Cartella PNG per verifica visiva (solo con --pdf).")
    p_build.add_argument("--dpi", type=int, default=150, help="DPI export visione (default: 150).")
    p_build.add_argument("--no-backup", action="store_true", help="Non creare .bak se il file esiste già.")
    p_build.add_argument("--json", action="store_true", help="Output JSON.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.subcommand == "schema":
        s = get_schema()
        if args.json:
            print(json.dumps(s, ensure_ascii=False, indent=2))
        else:
            print(f"Temi: {', '.join(s['themes'])}")
            print(f"Formati: {', '.join(s['page_sizes'])}")
            print(f"Blocchi: {', '.join(s['blocks'])}")
        return 0

    if args.subcommand == "build":
        try:
            spec_dir: Optional[Path] = None
            if args.spec:
                sp = Path(args.spec).expanduser().resolve()
                if not sp.is_file():
                    raise FileNotFoundError(f"File specifica JSON non trovato: {sp}")
                spec = json.loads(sp.read_text(encoding="utf-8"))
                spec_dir = sp.parent
            else:
                raw_stdin = sys.stdin.read()
                if not raw_stdin.strip():
                    raise ValueError("Input stdin vuoto.")
                spec = json.loads(raw_stdin)

            if not isinstance(spec, dict):
                raise ValueError("La specifica JSON deve essere un oggetto.")

            res = build_document(
                spec,
                docx_out=Path(args.docx) if args.docx else None,
                pdf_out=Path(args.pdf) if args.pdf else None,
                vision_dir=Path(args.vision_dir) if args.vision_dir else None,
                dpi=args.dpi,
                no_backup=bool(args.no_backup),
                spec_dir=spec_dir,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False))
            else:
                parts = []
                if "docx" in res:
                    parts.append(f"DOCX: {res['docx']['path']} ({res['docx']['bytes']} B)")
                if "pdf" in res:
                    parts.append(f"PDF: {res['pdf']['path']} ({res['pdf']['pages']} pag., {res['pdf']['bytes']} B)")
                if "vision" in res:
                    parts.append(f"Vision: {res['vision']['exported_count']} PNG in {res['vision']['output_directory']}")
                print("[OK] " + " | ".join(parts))
            return 0
        except Exception as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            else:
                print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
