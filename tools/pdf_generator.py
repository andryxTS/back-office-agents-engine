#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/pdf_generator.py
----------------------
Generatore PDF canonico della Back-Office Agents Suite.
Motore unico: PyMuPDF (`pymupdf.Story` + `DocumentWriter`), zero dipendenze esterne,
supporto nativo UTF-8 (accenti italiani, simbolo €), tabelle HTML/GFM, immagini locali
(`--base-dir`), orientamento portrait/landscape, header/footer e numerazione pagine.

Subcomandi:
  - check [--json]
  - render (--html-file | --html | --md-file | --md) --out <file.pdf> [opzioni]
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


DEFAULT_PDF_CSS = """
@page {
  margin: 0;
}
body {
  font-family: SuiteSans, sans-serif;
  font-size: 9.8pt;
  line-height: 1.48;
  color: #1E293B;
  margin: 0;
  padding: 0;
}
h1 {
  font-size: 18pt;
  font-weight: bold;
  color: #1B365D;
  margin: 0 0 10pt 0;
  padding-bottom: 5pt;
  border-bottom: 1.6pt solid #1B365D;
}
h2 {
  font-size: 13pt;
  font-weight: bold;
  color: #1B365D;
  margin: 15pt 0 6pt 0;
}
h3 {
  font-size: 10.8pt;
  font-weight: bold;
  color: #2B5B84;
  margin: 11pt 0 4pt 0;
}
h4 {
  font-size: 10pt;
  font-weight: bold;
  color: #334155;
  margin: 9pt 0 3pt 0;
}
p {
  margin: 0 0 7pt 0;
}
ul, ol {
  margin: 0 0 8pt 0;
  padding-left: 18pt;
}
li {
  margin: 0 0 3pt 0;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 8pt 0 11pt 0;
  font-size: 9pt;
}
th {
  background-color: #1B365D;
  color: #FFFFFF;
  font-weight: bold;
  text-align: left;
  padding: 5.5pt 7pt;
  border: 0.6pt solid #1B365D;
}
td {
  padding: 5pt 7pt;
  border: 0.6pt solid #CBD5E1;
  vertical-align: top;
}
tbody tr:nth-child(even) td {
  background-color: #F8FAFC;
}
blockquote {
  margin: 8pt 0;
  padding: 6pt 10pt;
  border-left: 3pt solid #2B5B84;
  background-color: #F1F5F9;
  color: #334155;
}
pre {
  font-family: monospace;
  font-size: 8.3pt;
  line-height: 1.38;
  background-color: #F1F5F9;
  border: 0.6pt solid #CBD5E1;
  padding: 7pt 9pt;
  margin: 7pt 0 10pt 0;
  white-space: pre-wrap;
}
code {
  font-family: monospace;
  font-size: 8.8pt;
  background-color: #F1F5F9;
  padding: 0.5pt 2.5pt;
}
pre code {
  background-color: transparent;
  padding: 0;
}
hr {
  border: none;
  border-top: 0.8pt solid #CBD5E1;
  margin: 12pt 0;
}
img {
  max-width: 100%;
  height: auto;
}
.callout {
  margin: 8pt 0 10pt 0;
  padding: 7pt 10pt;
  background-color: #EFF6FF;
  border: 0.6pt solid #BFDBFE;
  border-left: 3pt solid #1D4ED8;
}
.text-right { text-align: right; }
.text-center { text-align: center; }
.muted { color: #64748B; font-size: 8.8pt; }
""".strip()


_INLINE_TOKEN_RE = re.compile(
    r"(`[^`]+`)"
    r"|(\[[^\]]+\]\([^)]+\))"
    r"|(\*\*[^*]+\*\*)"
    r"|(__[^_]+__)"
    r"|(\*[^*]+\*)"
    r"|(_[^_]+_)"
)


def _import_pymupdf() -> Any:
    try:
        import pymupdf as mod  # type: ignore
        return mod
    except ImportError:
        try:
            import fitz as mod  # type: ignore
            return mod
        except ImportError as exc:
            raise RuntimeError(
                "PyMuPDF (pymupdf) non installato. Esegui: python -m pip install pymupdf"
            ) from exc


def _render_inline_md(text: str) -> str:
    parts: List[str] = []
    pos = 0
    for m in _INLINE_TOKEN_RE.finditer(text):
        if m.start() > pos:
            parts.append(html_lib.escape(text[pos : m.start()]))
        tok = m.group(0)
        if tok.startswith("`") and tok.endswith("`"):
            parts.append(f"<code>{html_lib.escape(tok[1:-1])}</code>")
        elif tok.startswith("[") and "](" in tok and tok.endswith(")"):
            sep = tok.index("](")
            label = tok[1:sep]
            url = tok[sep + 2 : -1].strip()
            safe_url = html_lib.escape(url, quote=True)
            if url.lower().startswith(("http://", "https://", "mailto:")):
                parts.append(f'<a href="{safe_url}">{html_lib.escape(label)}</a>')
            else:
                parts.append(html_lib.escape(label))
        elif (tok.startswith("**") and tok.endswith("**")) or (tok.startswith("__") and tok.endswith("__")):
            parts.append(f"<strong>{html_lib.escape(tok[2:-2])}</strong>")
        elif (tok.startswith("*") and tok.endswith("*")) or (tok.startswith("_") and tok.endswith("_")):
            parts.append(f"<em>{html_lib.escape(tok[1:-1])}</em>")
        else:
            parts.append(html_lib.escape(tok))
        pos = m.end()
    if pos < len(text):
        parts.append(html_lib.escape(text[pos:]))
    return "".join(parts)


def _split_md_table_row(line: str) -> List[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_md_table_separator(line: str) -> bool:
    stripped = line.strip()
    if "|" not in stripped and "-" not in stripped:
        return False
    cells = _split_md_table_row(stripped)
    if not cells:
        return False
    return all(bool(re.fullmatch(r":?-{3,}:?", c.replace(" ", ""))) for c in cells)


def _md_table_alignments(sep_line: str) -> List[str]:
    aligns: List[str] = []
    for c in _split_md_table_row(sep_line):
        cs = c.replace(" ", "")
        if cs.startswith(":") and cs.endswith(":"):
            aligns.append("center")
        elif cs.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def markdown_to_html(md_text: str) -> str:
    """Convertitore Markdown -> HTML pure-Python senza dipendenze esterne."""
    lines = md_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fence = stripped[:3]
            code_lines: List[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith(fence):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            code_html = html_lib.escape("\n".join(code_lines))
            out.append(f"<pre><code>{code_html}</code></pre>")
            continue

        # Heading
        m_h = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", stripped)
        if m_h:
            lvl = len(m_h.group(1))
            out.append(f"<h{lvl}>{_render_inline_md(m_h.group(2))}</h{lvl}>")
            i += 1
            continue

        # Horizontal rule
        if re.fullmatch(r"(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,}", stripped):
            out.append("<hr />")
            i += 1
            continue

        # GFM Table
        if "|" in stripped and i + 1 < n and _is_md_table_separator(lines[i + 1]):
            headers = _split_md_table_row(line)
            aligns = _md_table_alignments(lines[i + 1])
            i += 2
            rows: List[List[str]] = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(_split_md_table_row(lines[i]))
                i += 1
            th_cells = []
            for idx, h in enumerate(headers):
                al = aligns[idx] if idx < len(aligns) else "left"
                style = f' style="text-align:{al};"' if al != "left" else ""
                th_cells.append(f"<th{style}>{_render_inline_md(h)}</th>")
            tbl = ["<table>", "<thead><tr>" + "".join(th_cells) + "</tr></thead>", "<tbody>"]
            for row in rows:
                td_cells = []
                for idx in range(len(headers)):
                    val = row[idx] if idx < len(row) else ""
                    al = aligns[idx] if idx < len(aligns) else "left"
                    style = f' style="text-align:{al};"' if al != "left" else ""
                    td_cells.append(f"<td{style}>{_render_inline_md(val)}</td>")
                tbl.append("<tr>" + "".join(td_cells) + "</tr>")
            tbl.append("</tbody></table>")
            out.append("".join(tbl))
            continue

        # Blockquote
        if stripped.startswith(">"):
            bq_lines: List[str] = []
            while i < n and lines[i].strip().startswith(">"):
                bq_lines.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            bq_html = "<br />".join(_render_inline_md(x) for x in bq_lines)
            out.append(f"<blockquote>{bq_html}</blockquote>")
            continue

        # Unordered list
        if re.match(r"^[-*+]\s+", stripped):
            items: List[str] = []
            while i < n and re.match(r"^\s*[-*+]\s+", lines[i]):
                item_txt = re.sub(r"^\s*[-*+]\s+", "", lines[i]).strip()
                items.append(f"<li>{_render_inline_md(item_txt)}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue

        # Ordered list
        if re.match(r"^\d+[.)]\s+", stripped):
            items = []
            while i < n and re.match(r"^\s*\d+[.)]\s+", lines[i]):
                item_txt = re.sub(r"^\s*\d+[.)]\s+", "", lines[i]).strip()
                items.append(f"<li>{_render_inline_md(item_txt)}</li>")
                i += 1
            out.append("<ol>" + "".join(items) + "</ol>")
            continue

        # Paragraph
        para_lines: List[str] = [stripped]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith(("```", "~~~", "#", ">"))
                or re.match(r"^[-*+]\s+", nxt)
                or re.match(r"^\d+[.)]\s+", nxt)
                or re.fullmatch(r"(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,}", nxt)
                or ("|" in nxt and i + 1 < n and _is_md_table_separator(lines[i + 1]))
            ):
                break
            para_lines.append(nxt)
            i += 1
        out.append("<p>" + "<br />".join(_render_inline_md(p) for p in para_lines) + "</p>")

    return "\n".join(out)


def parse_margins(spec: Optional[str]) -> Tuple[float, float, float, float]:
    """Restituisce (top, right, bottom, left) in punti PDF."""
    if not spec or not str(spec).strip():
        return (36.0, 36.0, 36.0, 36.0)
    parts = [p.strip() for p in str(spec).split(",") if p.strip()]
    if len(parts) == 1:
        v = float(parts[0])
        if v < 0:
            raise ValueError("Il margine non può essere negativo.")
        return (v, v, v, v)
    if len(parts) == 4:
        vals = tuple(float(p) for p in parts)
        if any(v < 0 for v in vals):
            raise ValueError("I margini non possono essere negativi.")
        return vals  # type: ignore[return-value]
    raise ValueError("Formato --margin non valido: usa un numero (es. 36) oppure top,right,bottom,left.")


def build_html_document(raw_html: str, title: Optional[str] = None) -> str:
    if re.search(r"<html\b", raw_html, flags=re.IGNORECASE):
        if title and not re.search(r"<title\b", raw_html, flags=re.IGNORECASE):
            safe_title = html_lib.escape(title)
            if re.search(r"<head\b", raw_html, flags=re.IGNORECASE):
                return re.sub(
                    r"(<head\b[^>]*>)",
                    rf"\1<title>{safe_title}</title>",
                    raw_html,
                    count=1,
                    flags=re.IGNORECASE,
                )
        return raw_html
    safe_title = html_lib.escape(title or "Documento")
    return (
        f"<!DOCTYPE html><html lang=\"it\"><head>"
        f"<meta charset=\"utf-8\" /><title>{safe_title}</title>"
        f"</head><body>{raw_html}</body></html>"
    )


def _detect_system_sans_fonts() -> Optional[Tuple[Path, Dict[str, str]]]:
    """Individua una famiglia sans-serif TrueType completa (regular + bold, opz. italic)."""
    candidates: List[Tuple[str, Dict[str, str]]] = [
        (
            r"C:\Windows\Fonts",
            {
                "regular": "segoeui.ttf",
                "bold": "segoeuib.ttf",
                "italic": "segoeuii.ttf",
                "bold_italic": "segoeuiz.ttf",
            },
        ),
        (
            r"C:\Windows\Fonts",
            {
                "regular": "calibri.ttf",
                "bold": "calibrib.ttf",
                "italic": "calibrii.ttf",
                "bold_italic": "calibriz.ttf",
            },
        ),
        (
            r"C:\Windows\Fonts",
            {
                "regular": "arial.ttf",
                "bold": "arialbd.ttf",
                "italic": "ariali.ttf",
                "bold_italic": "arialbi.ttf",
            },
        ),
        (
            "/usr/share/fonts/truetype/dejavu",
            {
                "regular": "DejaVuSans.ttf",
                "bold": "DejaVuSans-Bold.ttf",
                "italic": "DejaVuSans-Oblique.ttf",
                "bold_italic": "DejaVuSans-BoldOblique.ttf",
            },
        ),
        (
            "/usr/share/fonts/truetype/liberation",
            {
                "regular": "LiberationSans-Regular.ttf",
                "bold": "LiberationSans-Bold.ttf",
                "italic": "LiberationSans-Italic.ttf",
                "bold_italic": "LiberationSans-BoldItalic.ttf",
            },
        ),
        (
            "/usr/share/fonts/truetype/noto",
            {
                "regular": "NotoSans-Regular.ttf",
                "bold": "NotoSans-Bold.ttf",
                "italic": "NotoSans-Italic.ttf",
                "bold_italic": "NotoSans-BoldItalic.ttf",
            },
        ),
    ]
    for dir_str, mapping in candidates:
        font_dir = Path(dir_str)
        if not font_dir.is_dir():
            continue
        reg = font_dir / mapping["regular"]
        bold = font_dir / mapping["bold"]
        if reg.is_file() and bold.is_file():
            found: Dict[str, str] = {
                "regular": mapping["regular"],
                "bold": mapping["bold"],
            }
            if (font_dir / mapping["italic"]).is_file():
                found["italic"] = mapping["italic"]
            if (font_dir / mapping["bold_italic"]).is_file():
                found["bold_italic"] = mapping["bold_italic"]
            return font_dir, found
    return None


def _build_font_archive_and_css(
    fitz_mod: Any,
    base_dir: Optional[Path] = None,
) -> Tuple[Any, str]:
    """Costruisce Archive PyMuPDF e regole @font-face per la famiglia coerente SuiteSans."""
    archive = None
    if base_dir is not None and base_dir.is_dir():
        archive = fitz_mod.Archive(str(base_dir.resolve()))

    detected = _detect_system_sans_fonts()
    if detected is None:
        return archive, ""

    font_dir, files = detected
    if archive is None:
        archive = fitz_mod.Archive(str(font_dir))
    else:
        archive.add(str(font_dir))

    rules: List[str] = [
        f'@font-face {{ font-family: SuiteSans; src: url({files["regular"]}); font-weight: normal; font-style: normal; }}',
        f'@font-face {{ font-family: SuiteSans; src: url({files["bold"]}); font-weight: bold; font-style: normal; }}',
    ]
    if "italic" in files:
        rules.append(
            f'@font-face {{ font-family: SuiteSans; src: url({files["italic"]}); font-weight: normal; font-style: italic; }}'
        )
    if "bold_italic" in files:
        rules.append(
            f'@font-face {{ font-family: SuiteSans; src: url({files["bold_italic"]}); font-weight: bold; font-style: italic; }}'
        )
    return archive, "\n".join(rules)


_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_STYLE_TAG_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
_CSS_AT_BLOCK_RE = re.compile(r"@(?:font-face|page|keyframes)\b[^{]*\{[^{}]*\}", re.IGNORECASE | re.DOTALL)
_LEN_PT_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(pt|px|mm|cm|in)?\s*$", re.IGNORECASE)
_PCT_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*$")


def _parse_length_pt(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    val = str(raw).strip().lower()
    if not val or val in ("none", "auto", "0", "0px", "0pt"):
        if val in ("0", "0px", "0pt", "none"):
            return 0.0
        return None
    m = _LEN_PT_RE.match(val)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "px").lower()
    if unit == "pt":
        return num
    if unit == "px":
        return num * 0.75
    if unit == "mm":
        return num * 72.0 / 25.4
    if unit == "cm":
        return num * 72.0 / 2.54
    if unit == "in":
        return num * 72.0
    return None


def _parse_pct(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    m = _PCT_RE.match(str(raw).strip())
    if not m:
        return None
    val = float(m.group(1))
    if 0.0 < val <= 100.0:
        return val
    return None


def _parse_style_dict(style_str: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not style_str:
        return out
    for part in str(style_str).split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        key = k.strip().lower()
        val = v.strip()
        if key:
            out[key] = val
    return out


def _serialize_style_dict(d: Dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in d.items() if v != "") + (";" if d else "")


def _strip_at_blocks(css_text: str) -> str:
    """Rimuove commenti CSS e blocchi @font-face/@page/@media preservando le regole interne semplici."""
    cleaned = _CSS_COMMENT_RE.sub("", css_text)
    cleaned = _CSS_AT_BLOCK_RE.sub("", cleaned)
    # Rimuove eventuali blocchi @media annidati (non rilevanti per PDF statico)
    while "@media" in cleaned.lower():
        m = re.search(r"@media\b[^{]*\{", cleaned, flags=re.IGNORECASE)
        if not m:
            break
        start = m.start()
        depth = 0
        pos = m.end() - 1
        while pos < len(cleaned):
            if cleaned[pos] == "{":
                depth += 1
            elif cleaned[pos] == "}":
                depth -= 1
                if depth == 0:
                    pos += 1
                    break
            pos += 1
        cleaned = cleaned[:start] + cleaned[pos:]
    return cleaned


def _extract_css_rules(css_text: str) -> List[Tuple[str, Dict[str, str]]]:
    rules: List[Tuple[str, Dict[str, str]]] = []
    if not css_text:
        return rules
    cleaned = _strip_at_blocks(css_text)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", cleaned):
        raw_sel = m.group(1).strip()
        raw_decl = m.group(2).strip()
        if not raw_sel or not raw_decl or raw_sel.startswith("@"):
            continue
        decls = _parse_style_dict(raw_decl)
        if not decls:
            continue
        for sel in raw_sel.split(","):
            s = sel.strip().lower()
            if s:
                rules.append((s, decls))
    return rules


_MUPDF_BG_NONE_RE = re.compile(
    r"(?i)\b(background(?:-color)?)\s*:\s*none(\s*!important)?(?=\s*(?:;|}|\"|'|$))"
)
_INLINE_STYLE_ATTR_RE = re.compile(
    r"""(?i)\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')"""
)


def _sanitize_mupdf_css(css_text: str) -> str:
    if not css_text:
        return css_text
    return _MUPDF_BG_NONE_RE.sub(r"\1: transparent\2", css_text)


def _sanitize_mupdf_html(html_text: str) -> str:
    if not html_text:
        return html_text

    def _fix_style_tag(m: re.Match[str]) -> str:
        full = m.group(0)
        inner = m.group(1)
        fixed = _sanitize_mupdf_css(inner)
        if fixed == inner:
            return full
        start = m.start(1) - m.start(0)
        end = m.end(1) - m.start(0)
        return full[:start] + fixed + full[end:]

    def _fix_style_attr(m: re.Match[str]) -> str:
        if m.group(1) is not None:
            val = m.group(1)
            fixed = _sanitize_mupdf_css(val)
            return m.group(0) if fixed == val else f'style="{fixed}"'
        val = m.group(2)
        fixed = _sanitize_mupdf_css(val)
        return m.group(0) if fixed == val else f"style='{fixed}'"

    out = _STYLE_TAG_RE.sub(_fix_style_tag, html_text)
    out = _INLINE_STYLE_ATTR_RE.sub(_fix_style_attr, out)
    return out


def _get_attr(node: Any, key: str) -> Optional[str]:
    if hasattr(node, "get_attributes"):
        attrs = node.get_attributes()
        if isinstance(attrs, dict):
            if key in attrs:
                return attrs[key]
            low = key.lower()
            for k, v in attrs.items():
                if str(k).lower() == low:
                    return v
            return None
    return node.get_attribute_value(key)


def _simple_selector_part_matches(
    part: str,
    tag: str,
    classes: List[str],
    node_id: Optional[str] = None,
) -> bool:
    """Matcha un singolo selettore composto (*, tag, .cls, #id)."""
    p = part.strip().lower()
    if not p:
        return False
    if p == "*":
        return True
    if ":nth-" in p or ":hover" in p:
        return False
    base = p.split(":", 1)[0]
    m_tag = re.match(r"^[a-z][a-z0-9-]*", base)
    sel_tag = m_tag.group(0) if m_tag else None
    sel_classes = re.findall(r"\.([a-z0-9_-]+)", base)
    sel_ids = re.findall(r"#([a-z0-9_-]+)", base)
    if sel_tag and sel_tag != tag:
        return False
    if sel_classes and not all(c in classes for c in sel_classes):
        return False
    if sel_ids:
        if not node_id:
            return False
        if not all(sid == node_id.lower() for sid in sel_ids):
            return False
    return bool(sel_tag or sel_classes or sel_ids)


def _node_matches_part(node: Any, part: str, tag_override: Optional[str] = None) -> bool:
    tag = (tag_override or getattr(node, "tagname", "") or "").lower()
    classes = _node_classes(node)
    node_id = _get_attr(node, "id")
    return _simple_selector_part_matches(part, tag, classes, node_id)


def _selector_matches_node(
    selector: str,
    node: Any,
    *,
    tag_override: Optional[str] = None,
) -> bool:
    """Matcha selettori CSS con combinatori discendente (' ') e figlio ('>') risalendo node.parent."""
    if "+" in selector or "~" in selector:
        return False
    raw = re.sub(r"\s*>\s*", " > ", selector.strip().lower())
    tokens = [t for t in raw.split() if t]
    if not tokens:
        return False
    # Rimuovi combinatori pendenti in testa/coda
    if tokens[-1] == ">" or tokens[0] == ">":
        return False
    if not _node_matches_part(node, tokens[-1], tag_override=tag_override):
        return False

    cur = node
    idx = len(tokens) - 2
    while idx >= 0:
        if tokens[idx] == ">":
            if idx - 1 < 0:
                return False
            target = tokens[idx - 1]
            idx -= 2
            parent = getattr(cur, "parent", None)
            while parent is not None and getattr(parent, "is_text", False):
                parent = getattr(parent, "parent", None)
            if parent is None or not _node_matches_part(parent, target):
                return False
            cur = parent
        else:
            target = tokens[idx]
            idx -= 1
            anc = getattr(cur, "parent", None)
            matched = None
            while anc is not None:
                if not getattr(anc, "is_text", False) and _node_matches_part(anc, target):
                    matched = anc
                    break
                anc = getattr(anc, "parent", None)
            if matched is None:
                return False
            cur = matched
    return True


def _node_classes(node: Any) -> List[str]:
    cls_attr = _get_attr(node, "class") or ""
    return [c.strip().lower() for c in cls_attr.split() if c.strip()]


def _merged_decls_for_node(
    css_rules: List[Tuple[str, Dict[str, str]]],
    node: Any,
    *,
    tag_override: Optional[str] = None,
) -> Dict[str, str]:
    merged: Dict[str, str] = {}
    for sel, decls in css_rules:
        if _selector_matches_node(sel, node, tag_override=tag_override):
            merged.update(decls)
    inline = _parse_style_dict(_get_attr(node, "style"))
    merged.update(inline)
    return merged


def _parse_shorthand_lr_pt(val: str) -> Optional[float]:
    parts = val.strip().split()
    if not parts:
        return None
    if len(parts) == 1:
        p = _parse_length_pt(parts[0])
        return p * 2.0 if p is not None else None
    if len(parts) in (2, 3):
        p = _parse_length_pt(parts[1])
        return p * 2.0 if p is not None else None
    p_r = _parse_length_pt(parts[1])
    p_l = _parse_length_pt(parts[3])
    if p_r is not None and p_l is not None:
        return p_r + p_l
    return None


def _parse_border_width_pt(val: str) -> Optional[float]:
    low = val.strip().lower()
    if low in ("none", "0", "0px", "0pt"):
        return 0.0
    for tok in low.split():
        p = _parse_length_pt(tok)
        if p is not None:
            return p
    return None


def _extract_cell_padding_and_border(
    css_rules: List[Tuple[str, Dict[str, str]]],
    cell_node: Any,
    use_default_css: bool,
) -> Tuple[float, float]:
    decls = _merged_decls_for_node(css_rules, cell_node)
    pad_h: Optional[float] = None
    if "padding" in decls:
        pad_h = _parse_shorthand_lr_pt(decls["padding"])
    pad_l = _parse_length_pt(decls.get("padding-left"))
    pad_r = _parse_length_pt(decls.get("padding-right"))
    if pad_l is not None or pad_r is not None:
        base_half = (pad_h / 2.0) if pad_h is not None else 0.0
        pad_h = (pad_l if pad_l is not None else base_half) + (pad_r if pad_r is not None else base_half)

    border_w: Optional[float] = None
    if "border" in decls:
        border_w = _parse_border_width_pt(decls["border"])
    b_l = _parse_border_width_pt(decls["border-left"]) if "border-left" in decls else None
    b_r = _parse_border_width_pt(decls["border-right"]) if "border-right" in decls else None
    if b_l is not None or b_r is not None:
        base_b = border_w if border_w is not None else 0.0
        border_w = max(b_l if b_l is not None else base_b, b_r if b_r is not None else base_b)

    if pad_h is None:
        pad_h = 14.0 if use_default_css else 4.0
    if border_w is None:
        border_w = 0.6
    return pad_h, border_w


def _body_has_zero_hmargin(
    css_rules: List[Tuple[str, Dict[str, str]]],
    use_default_css: bool,
) -> bool:
    if use_default_css:
        return True
    merged: Dict[str, str] = {}
    for sel, decls in css_rules:
        if sel == "body":
            merged.update(decls)
    if "margin" in merged:
        lr = _parse_shorthand_lr_pt(merged["margin"])
        if lr is not None and lr == 0.0:
            ml = _parse_length_pt(merged.get("margin-left"))
            mr = _parse_length_pt(merged.get("margin-right"))
            return (ml in (None, 0.0)) and (mr in (None, 0.0))
    ml = _parse_length_pt(merged.get("margin-left"))
    mr = _parse_length_pt(merged.get("margin-right"))
    return (ml == 0.0) and (mr == 0.0)


def _iter_xml_children(node: Any) -> List[Any]:
    items: List[Any] = []
    cur = getattr(node, "first_child", None)
    while cur is not None:
        items.append(cur)
        cur = getattr(cur, "next", None)
    return items


def _collect_node_text(node: Any) -> str:
    if getattr(node, "is_text", False):
        return str(getattr(node, "text", "") or "")
    parts: List[str] = []
    for ch in _iter_xml_children(node):
        parts.append(_collect_node_text(ch))
    return " ".join(p for p in parts if p)


def _find_top_level_tables(root: Any) -> List[Any]:
    tables: List[Any] = []
    for ch in _iter_xml_children(root):
        if getattr(ch, "is_text", False):
            continue
        if (getattr(ch, "tagname", "") or "").lower() == "table":
            tables.append(ch)
        else:
            tables.extend(_find_top_level_tables(ch))
    return tables


def _get_colspan(cell_node: Any) -> int:
    raw = _get_attr(cell_node, "colspan")
    if not raw:
        return 1
    try:
        v = int(str(raw).strip())
        return v if v >= 1 else 1
    except ValueError:
        return 1


def _get_rowspan(cell_node: Any) -> int:
    raw = _get_attr(cell_node, "rowspan")
    if not raw:
        return 1
    try:
        v = int(str(raw).strip())
        return v if v >= 1 else 1
    except ValueError:
        return 1


def _get_declared_width(
    node: Any,
    css_rules: List[Tuple[str, Dict[str, str]]],
) -> Tuple[Optional[float], Optional[float]]:
    """Ritorna (pct, fixed_pt) da style inline, attributo HTML `width` o CSS di classe."""
    inline = _parse_style_dict(_get_attr(node, "style"))
    w_raw = inline.get("width")
    if w_raw is None:
        w_raw = _get_attr(node, "width")
    if w_raw is not None:
        pct = _parse_pct(w_raw)
        if pct is not None:
            return pct, None
        pt = _parse_length_pt(w_raw)
        if pt is not None and pt > 0.0:
            return None, pt

    # Fallback: sola dichiarazione width su selettori con classe esplicita
    classes = _node_classes(node)
    if classes:
        cls_w: Optional[str] = None
        for sel, decls in css_rules:
            if "width" not in decls or "." not in sel:
                continue
            if _selector_matches_node(sel, node):
                cls_w = decls["width"]
        if cls_w is not None:
            pct = _parse_pct(cls_w)
            if pct is not None:
                return pct, None
            pt = _parse_length_pt(cls_w)
            if pt is not None and pt > 0.0:
                return None, pt
    return None, None


def _normalize_story_tables(
    story: Any,
    full_html: str,
    user_css: str,
    where_width: float,
    use_default_css: bool,
) -> None:
    """
    Corregge le due limitazioni storiche di `pymupdf.Story` sulle tabelle:
    1) Converte larghezze `%` e `<colgroup>`/`<col>` in `width: XX.XXpt` su `<th>`/`<td>`
       compensate per `box-sizing: content-box` (rimuovendo `<colgroup>`).
    2) Per tabelle senza larghezze esplicite (es. Markdown GFM o HTML pulito), calcola
       larghezze proporzionali al contenuto testuale reale delle colonne invece di 50/50.
    """
    html_styles = "\n".join(m.group(1) for m in _STYLE_TAG_RE.finditer(full_html))
    css_rules = _extract_css_rules(user_css) + _extract_css_rules(html_styles)
    zero_body_h = _body_has_zero_hmargin(css_rules, use_default_css)
    avail_w = max(80.0, float(where_width) - (0.0 if zero_body_h else 24.0))

    body = getattr(story, "body", None)
    if body is None:
        return

    for tbl in _find_top_level_tables(body):
        colgroups: List[Any] = []
        col_nodes: List[Any] = []
        rows: List[Tuple[bool, List[Any]]] = []

        for ch in _iter_xml_children(tbl):
            if getattr(ch, "is_text", False):
                continue
            tag = (getattr(ch, "tagname", "") or "").lower()
            if tag == "colgroup":
                colgroups.append(ch)
                for sub in _iter_xml_children(ch):
                    if not getattr(sub, "is_text", False) and (getattr(sub, "tagname", "") or "").lower() == "col":
                        col_nodes.append(sub)
            elif tag == "col":
                col_nodes.append(ch)
            elif tag == "tr":
                rows.append((False, _iter_xml_children(ch)))
            elif tag in ("thead", "tbody", "tfoot"):
                is_hdr = tag == "thead"
                for sub in _iter_xml_children(ch):
                    if not getattr(sub, "is_text", False) and (getattr(sub, "tagname", "") or "").lower() == "tr":
                        rows.append((is_hdr, _iter_xml_children(sub)))

        if not rows:
            continue

        grid_rows: List[Tuple[bool, List[Tuple[int, int, Any]]]] = []
        n_cols = 0
        active_rowspans: Dict[int, int] = {}
        for is_hdr, row_children in rows:
            cells_info: List[Tuple[int, int, Any]] = []
            next_rowspans: Dict[int, int] = {}
            col_idx = 0
            while active_rowspans.get(col_idx, 0) > 0:
                col_idx += 1
            all_th = True
            for cell in row_children:
                if getattr(cell, "is_text", False):
                    continue
                ctag = (getattr(cell, "tagname", "") or "").lower()
                if ctag not in ("th", "td"):
                    continue
                if ctag != "th":
                    all_th = False
                while active_rowspans.get(col_idx, 0) > 0:
                    col_idx += 1
                cspan = _get_colspan(cell)
                rspan = _get_rowspan(cell)
                cells_info.append((col_idx, cspan, cell))
                if rspan > 1:
                    for c in range(col_idx, col_idx + cspan):
                        next_rowspans[c] = max(next_rowspans.get(c, 0), rspan - 1)
                col_idx += cspan
                while active_rowspans.get(col_idx, 0) > 0:
                    col_idx += 1
            if cells_info:
                grid_rows.append((is_hdr or all_th, cells_info))
            updated_rowspans: Dict[int, int] = {}
            for c, rem in active_rowspans.items():
                if rem > 1:
                    updated_rowspans[c] = rem - 1
            for c, rem in next_rowspans.items():
                updated_rowspans[c] = max(updated_rowspans.get(c, 0), rem)
            active_rowspans = updated_rowspans
            max_active = (max(active_rowspans.keys()) + 1) if active_rowspans else 0
            if col_idx > n_cols:
                n_cols = col_idx
            if max_active > n_cols:
                n_cols = max_active

        if n_cols < 2:
            continue

        # Determina larghezza utile della singola tabella
        tbl_pct, tbl_pt = _get_declared_width(tbl, css_rules)
        if tbl_pt is not None and tbl_pt > 0.0:
            table_width = min(tbl_pt, avail_w)
        elif tbl_pct is not None and 0.0 < tbl_pct < 100.0:
            table_width = max(60.0, avail_w * (tbl_pct / 100.0))
        else:
            table_width = avail_w

        # Rileva eventuali larghezze esplicite per colonna (col -> th/td)
        pcts: List[Optional[float]] = [None] * n_cols
        fixed_pts: List[Optional[float]] = [None] * n_cols

        for c_idx, c_node in enumerate(col_nodes):
            if c_idx >= n_cols:
                break
            p, f = _get_declared_width(c_node, css_rules)
            if p is not None:
                pcts[c_idx] = p
            elif f is not None:
                fixed_pts[c_idx] = f

        for _is_hdr, cells_info in grid_rows:
            for c_idx, span, cell in cells_info:
                if span != 1 or c_idx >= n_cols:
                    continue
                if pcts[c_idx] is not None or fixed_pts[c_idx] is not None:
                    continue
                p, f = _get_declared_width(cell, css_rules)
                if p is not None:
                    pcts[c_idx] = p
                elif f is not None:
                    fixed_pts[c_idx] = f

        # Non interferire con tabelle già calibrate manualmente in `pt` (senza `%`)
        if any(v is not None for v in fixed_pts) and not any(v is not None for v in pcts):
            continue

        # Stima padding e bordo per ogni colonna dalla prima cella non-colspan
        col_pad_h: List[float] = [14.0 if use_default_css else 4.0] * n_cols
        col_border_w: List[float] = [0.6] * n_cols
        seen_col = [False] * n_cols
        for _is_hdr, cells_info in grid_rows:
            for c_idx, span, cell in cells_info:
                if span == 1 and c_idx < n_cols and not seen_col[c_idx]:
                    ph, bw = _extract_cell_padding_and_border(css_rules, cell, use_default_css)
                    col_pad_h[c_idx] = ph
                    col_border_w[c_idx] = bw
                    seen_col[c_idx] = True

        # Calcola punteggi di contenuto per colonne senza `%` esplicita
        hdr_lens = [0] * n_cols
        body_lens: List[List[int]] = [[] for _ in range(n_cols)]
        short_word_max = [0] * n_cols

        for is_hdr, cells_info in grid_rows:
            for c_idx, span, cell in cells_info:
                if span != 1 or c_idx >= n_cols:
                    continue
                txt = re.sub(r"\s+", " ", _collect_node_text(cell)).strip()
                tlen = len(txt)
                if is_hdr:
                    if tlen > hdr_lens[c_idx]:
                        hdr_lens[c_idx] = tlen
                else:
                    body_lens[c_idx].append(tlen)
                if is_hdr or tlen <= 28:
                    for word in txt.split():
                        if len(word) > short_word_max[c_idx]:
                            short_word_max[c_idx] = len(word)

        raw_w: List[float] = []
        min_fracs: List[float] = []
        for c in range(n_cols):
            bl = body_lens[c]
            if bl:
                avg_b = sum(bl) / float(len(bl))
                max_b = float(max(bl))
                body_score = avg_b * 0.65 + max_b * 0.35
            else:
                body_score = 0.0
            score = max(hdr_lens[c] * 1.05, body_score)
            raw_w.append((score + 4.0) ** 0.72)
            wl = min(short_word_max[c], 16)
            mf = (wl * 5.0 + col_pad_h[c] + 6.0) / table_width
            min_fracs.append(min(0.28, max(0.11, mf)))

        fracs: List[float]
        if any(v is not None for v in pcts):
            specified = [v for v in pcts if v is not None]
            missing = [c for c in range(n_cols) if pcts[c] is None]
            if not missing:
                total_pct = sum(specified)
                fracs = [float(pcts[c] or 0.0) / total_pct for c in range(n_cols)] if total_pct > 0 else [1.0 / n_cols] * n_cols
            else:
                total_spec = sum(specified)
                scale = (95.0 / total_spec) if total_spec > 95.0 else 1.0
                fracs = [0.0] * n_cols
                used = 0.0
                for c in range(n_cols):
                    if pcts[c] is not None:
                        fracs[c] = (float(pcts[c]) * scale) / 100.0
                        used += fracs[c]
                rem = max(0.0, 1.0 - used)
                rem_raw = sum(raw_w[c] for c in missing)
                for c in missing:
                    fracs[c] = rem * (raw_w[c] / rem_raw) if rem_raw > 0 else rem / len(missing)
        else:
            max_r = max(raw_w)
            min_r = max(min(raw_w), 0.1)
            if (max_r / min_r) < 1.25:
                fracs = [1.0 / n_cols] * n_cols
            else:
                total_r = sum(raw_w)
                fracs = [r / total_r for r in raw_w]
                # Applica floor minimi senza superare 1.0
                sum_mf = sum(min_fracs)
                eff_mf = [m / sum_mf for m in min_fracs] if sum_mf > 1.0 else min_fracs
                locked = [False] * n_cols
                for _ in range(n_cols):
                    changed = False
                    for c in range(n_cols):
                        if not locked[c] and fracs[c] < eff_mf[c]:
                            fracs[c] = eff_mf[c]
                            locked[c] = True
                            changed = True
                    if not changed:
                        break
                    locked_sum = sum(fracs[c] for c in range(n_cols) if locked[c])
                    free_idx = [c for c in range(n_cols) if not locked[c]]
                    free_raw = sum(raw_w[c] for c in free_idx)
                    rem = max(0.0, 1.0 - locked_sum)
                    for c in free_idx:
                        fracs[c] = rem * (raw_w[c] / free_raw) if free_raw > 0 else rem / len(free_idx)

        # Rimuovi <colgroup> perché MuPDF in sua presenza ignora `width: XXpt` sulle celle
        for cg in colgroups:
            try:
                cg.remove()
            except Exception:
                pass

        # Applica larghezze esatte in `pt` (box-sizing: content-box compensato)
        col_content_w: List[float] = []
        for c in range(n_cols):
            outer_w = fracs[c] * table_width
            cw = outer_w - col_pad_h[c] - col_border_w[c] - (col_border_w[c] / float(n_cols))
            col_content_w.append(max(14.0, cw))

        for _is_hdr, cells_info in grid_rows:
            for c_idx, span, cell in cells_info:
                if span != 1 or c_idx >= n_cols:
                    continue
                if _get_attr(cell, "width") is not None:
                    try:
                        cell.remove_attribute("width")
                    except Exception:
                        pass
                style_dict = _parse_style_dict(_get_attr(cell, "style"))
                style_dict["width"] = f"{col_content_w[c_idx]:.2f}pt"
                cell.set_attribute("style", _serialize_style_dict(style_dict))


def _apply_margin_chrome(
    doc: Any,
    fitz_mod: Any,
    margins: Tuple[float, float, float, float],
    *,
    header: Optional[str] = None,
    footer: Optional[str] = None,
    page_numbers: bool = False,
    title: Optional[str] = None,
    archive: Any = None,
    font_css: str = "",
) -> None:
    if title:
        meta = dict(doc.metadata or {})
        meta["title"] = title
        doc.set_metadata(meta)

    if not header and not footer and not page_numbers:
        return

    top_m, right_m, bottom_m, left_m = margins
    total_pages = len(doc)
    font_family_css = "SuiteSans,sans-serif" if font_css else "sans-serif"

    for idx in range(total_pages):
        page = doc[idx]
        w = float(page.rect.width)
        h = float(page.rect.height)
        x0 = max(12.0, left_m)
        x1 = max(x0 + 40.0, w - max(12.0, right_m))

        if header:
            hdr_bottom = max(20.0, top_m - 6.0)
            hdr_top = max(6.0, hdr_bottom - 16.0)
            hdr_rect = fitz_mod.Rect(x0, hdr_top, x1, hdr_bottom)
            hdr_html = (
                f'<div style="font-family:{font_family_css};font-size:7.6pt;color:#64748B;'
                'border-bottom:0.5pt solid #E2E8F0;padding-bottom:2pt;">'
                f"{html_lib.escape(header)}</div>"
            )
            page.insert_htmlbox(hdr_rect, hdr_html, archive=archive, css=font_css or None)

        if footer or page_numbers:
            ftr_top = min(h - 18.0, h - max(18.0, bottom_m - 6.0))
            ftr_bottom = min(h - 4.0, ftr_top + 16.0)
            ftr_rect = fitz_mod.Rect(x0, ftr_top, x1, ftr_bottom)
            ftr_w = max(80.0, float(ftr_rect.width))
            left_txt = html_lib.escape(footer) if footer else ""
            right_txt = f"Pagina {idx + 1} di {total_pages}" if page_numbers else ""
            if footer and page_numbers:
                right_w = min(82.0, ftr_w * 0.25)
                left_w = max(40.0, ftr_w - right_w)
                row_html = (
                    f'<td style="width:{left_w:.1f}pt;border:none;padding:0;text-align:left;color:#64748B;font-size:7.6pt;font-family:{font_family_css};white-space:nowrap;">{left_txt}</td>'
                    f'<td style="width:{right_w:.1f}pt;border:none;padding:0;text-align:right;color:#64748B;font-size:7.6pt;font-family:{font_family_css};white-space:nowrap;">{right_txt}</td>'
                )
            elif footer:
                row_html = (
                    f'<td style="width:{ftr_w:.1f}pt;border:none;padding:0;text-align:left;color:#64748B;font-size:7.6pt;font-family:{font_family_css};white-space:nowrap;">{left_txt}</td>'
                )
            else:
                row_html = (
                    f'<td style="width:{ftr_w:.1f}pt;border:none;padding:0;text-align:right;color:#64748B;font-size:7.6pt;font-family:{font_family_css};white-space:nowrap;">{right_txt}</td>'
                )
            ftr_html = (
                f'<div style="font-family:{font_family_css};font-size:7.6pt;color:#64748B;'
                'border-top:0.5pt solid #E2E8F0;padding-top:2pt;">'
                '<table style="width:100%;border-collapse:collapse;margin:0;padding:0;"><tr>'
                f"{row_html}"
                "</tr></table></div>"
            )
            page.insert_htmlbox(ftr_rect, ftr_html, archive=archive, css=font_css or None)


def render_pdf(
    html_src: str,
    out_path: Path,
    *,
    page_size: str = "a4",
    orientation: str = "portrait",
    margin_spec: Optional[str] = None,
    title: Optional[str] = None,
    css_extra: str = "",
    use_default_css: bool = True,
    base_dir: Optional[Path] = None,
    header: Optional[str] = None,
    footer: Optional[str] = None,
    page_numbers: bool = False,
    max_pages: int = 100,
    backup: bool = True,
) -> Dict[str, Any]:
    fitz_mod = _import_pymupdf()
    if not hasattr(fitz_mod, "Story"):
        raise RuntimeError(
            f"La versione di PyMuPDF installata ({getattr(fitz_mod, '__version__', '?')}) non supporta Story. "
            "Aggiorna con: python -m pip install --upgrade pymupdf"
        )

    out_resolved = out_path.expanduser().resolve()
    out_resolved.parent.mkdir(parents=True, exist_ok=True)

    margins = parse_margins(margin_spec)
    top_m, right_m, bottom_m, left_m = margins
    # Spazio extra minimo per header/footer se presenti
    eff_top = max(top_m, 38.0) if header else top_m
    eff_bottom = max(bottom_m, 38.0) if (footer or page_numbers) else bottom_m
    eff_margins = (eff_top, right_m, eff_bottom, left_m)

    base_rect = fitz_mod.paper_rect(page_size.lower())
    if base_rect.is_empty or base_rect.is_infinite:
        raise ValueError(f"Formato pagina non valido: {page_size}")

    if orientation.lower() == "landscape":
        mediabox = fitz_mod.Rect(0, 0, base_rect.height, base_rect.width)
    else:
        mediabox = fitz_mod.Rect(base_rect)

    where = fitz_mod.Rect(
        mediabox.x0 + left_m,
        mediabox.y0 + eff_top,
        mediabox.x1 - right_m,
        mediabox.y1 - eff_bottom,
    )
    if where.width <= 20 or where.height <= 20:
        raise ValueError("I margini specificati sono troppo ampi per il formato pagina selezionato.")

    archive, font_css = _build_font_archive_and_css(fitz_mod, base_dir)

    user_css_parts: List[str] = []
    if font_css:
        user_css_parts.append(font_css)
    if use_default_css:
        user_css_parts.append(DEFAULT_PDF_CSS)
    if css_extra:
        user_css_parts.append(css_extra)
    user_css = _sanitize_mupdf_css("\n".join(user_css_parts))

    full_html = _sanitize_mupdf_html(build_html_document(html_src, title=title))
    story = fitz_mod.Story(html=full_html, user_css=user_css, archive=archive)
    try:
        _normalize_story_tables(story, full_html, user_css, float(where.width), use_default_css)
    except Exception:
        pass

    pid = os.getpid()
    tmp_raw = out_resolved.with_name(f".{out_resolved.name}.{pid}.raw.tmp")
    tmp_final = out_resolved.with_name(f".{out_resolved.name}.{pid}.final.tmp")
    writer = None

    try:
        writer = fitz_mod.DocumentWriter(str(tmp_raw))
        more = 1
        pages = 0
        while more and pages < max_pages:
            dev = writer.begin_page(mediabox)
            more, _filled = story.place(where)
            story.draw(dev)
            writer.end_page()
            pages += 1
        writer.close()
        writer = None

        if more:
            raise RuntimeError(
                f"Superato il limite massimo di {max_pages} pagine (aumentare --max-pages se intenzionale)."
            )

        needs_postpass = bool(header or footer or page_numbers or title or font_css)
        if needs_postpass:
            doc = fitz_mod.open(str(tmp_raw))
            try:
                _apply_margin_chrome(
                    doc,
                    fitz_mod,
                    eff_margins,
                    header=header,
                    footer=footer,
                    page_numbers=page_numbers,
                    title=title,
                    archive=archive,
                    font_css=font_css,
                )
                if font_css and hasattr(doc, "subset_fonts"):
                    try:
                        doc.subset_fonts()
                    except Exception:
                        pass
                doc.save(str(tmp_final), garbage=4, deflate=True)
                page_count = len(doc)
            finally:
                doc.close()
            candidate = tmp_final
        else:
            candidate = tmp_raw
            page_count = pages

        backup_path: Optional[str] = None
        if backup and out_resolved.exists():
            bak_path = out_resolved.with_name(f"{out_resolved.name}.bak")
            shutil.copy2(out_resolved, bak_path)
            backup_path = str(bak_path)

        os.replace(candidate, out_resolved)
        size_bytes = out_resolved.stat().st_size

        res: Dict[str, Any] = {
            "ok": True,
            "path": str(out_resolved),
            "pages": page_count,
            "bytes": size_bytes,
            "engine": "pymupdf",
            "version": str(getattr(fitz_mod, "__version__", "")),
            "page_size": page_size.lower(),
            "orientation": orientation.lower(),
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass
        for tmp_file in (tmp_raw, tmp_final):
            try:
                if tmp_file.exists():
                    tmp_file.unlink()
            except OSError:
                pass


def cmd_check(args: argparse.Namespace) -> int:
    try:
        fitz_mod = _import_pymupdf()
        version = str(getattr(fitz_mod, "__version__", "unknown"))
        story_ok = bool(hasattr(fitz_mod, "Story"))
        payload = {
            "ok": story_ok,
            "engine": "pymupdf",
            "version": version,
            "story_supported": story_ok,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            status = "OK" if story_ok else "OUTDATED"
            print(f"[{status}] pymupdf {version} (Story={story_ok})")
        return 0 if story_ok else 1
    except Exception as exc:
        payload = {"ok": False, "engine": "pymupdf", "error": str(exc)}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


def cmd_render(args: argparse.Namespace) -> int:
    try:
        base_dir: Optional[Path] = None
        if args.base_dir:
            base_dir = Path(args.base_dir).expanduser().resolve()

        if args.html_file:
            src_path = Path(args.html_file).expanduser().resolve()
            if not src_path.is_file():
                raise FileNotFoundError(f"File HTML non trovato: {src_path}")
            html_src = src_path.read_text(encoding="utf-8")
            if base_dir is None:
                base_dir = src_path.parent
        elif args.html is not None:
            html_src = args.html
        elif args.md_file:
            src_path = Path(args.md_file).expanduser().resolve()
            if not src_path.is_file():
                raise FileNotFoundError(f"File Markdown non trovato: {src_path}")
            md_src = src_path.read_text(encoding="utf-8")
            html_src = markdown_to_html(md_src)
            if base_dir is None:
                base_dir = src_path.parent
        elif args.md is not None:
            html_src = markdown_to_html(args.md)
        else:
            raise ValueError("Specificare una sorgente: --html-file, --html, --md-file o --md.")

        css_extra = ""
        if args.css_file:
            css_path = Path(args.css_file).expanduser().resolve()
            if not css_path.is_file():
                raise FileNotFoundError(f"File CSS non trovato: {css_path}")
            css_extra = css_path.read_text(encoding="utf-8")

        res = render_pdf(
            html_src,
            Path(args.out),
            page_size=args.page_size,
            orientation=args.orientation,
            margin_spec=args.margin,
            title=args.title,
            css_extra=css_extra,
            use_default_css=not args.no_default_css,
            base_dir=base_dir,
            header=args.header,
            footer=args.footer,
            page_numbers=bool(args.page_numbers),
            max_pages=int(args.max_pages),
            backup=not bool(args.no_backup),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False))
        else:
            print(
                f"[OK] PDF creato: {res['path']} "
                f"({res['pages']} pag., {res['bytes']} byte, {res['page_size'].upper()} {res['orientation']})"
            )
        return 0
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "engine": "pymupdf", "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generatore PDF canonico Back-Office Suite (PyMuPDF Story HTML/MD -> PDF)."
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_check = sub.add_parser("check", help="Verifica disponibilità di PyMuPDF e supporto Story.")
    p_check.add_argument("--json", action="store_true", help="Output in formato JSON.")

    p_render = sub.add_parser("render", help="Genera un PDF da HTML o Markdown usando PyMuPDF Story.")
    src_group = p_render.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--html-file", help="Percorso file HTML UTF-8.")
    src_group.add_argument("--html", help="Contenuto HTML inline.")
    src_group.add_argument("--md-file", help="Percorso file Markdown UTF-8.")
    src_group.add_argument("--md", help="Contenuto Markdown inline.")

    p_render.add_argument("--out", required=True, help="Percorso del PDF di output.")
    p_render.add_argument("--page-size", default="a4", choices=["a4", "a5", "letter"], help="Formato pagina (default: a4).")
    p_render.add_argument("--orientation", default="portrait", choices=["portrait", "landscape"], help="Orientamento (default: portrait).")
    p_render.add_argument("--margin", default="36", help="Margini in pt: valore unico o top,right,bottom,left (default: 36).")
    p_render.add_argument("--title", default=None, help="Titolo documento nei metadati PDF e tag <title>.")
    p_render.add_argument("--css-file", default=None, help="File CSS aggiuntivo opzionale.")
    p_render.add_argument("--no-default-css", action="store_true", help="Disabilita il CSS tipografico di default.")
    p_render.add_argument("--base-dir", default=None, help="Cartella base per immagini e risorse relative.")
    p_render.add_argument("--header", default=None, help="Testo intestazione pagina.")
    p_render.add_argument("--footer", default=None, help="Testo piè di pagina sinistro.")
    p_render.add_argument("--page-numbers", action="store_true", help="Aggiunge numerazione 'Pagina X di Y'.")
    p_render.add_argument("--max-pages", type=int, default=100, help="Limite massimo di pagine (default: 100).")
    p_render.add_argument("--no-backup", action="store_true", help="Non creare .bak se il file di output esiste già.")
    p_render.add_argument("--json", action="store_true", help="Output in formato JSON.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "check":
        return cmd_check(args)
    if args.subcommand == "render":
        return cmd_render(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
