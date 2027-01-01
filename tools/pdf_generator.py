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
            left_txt = html_lib.escape(footer) if footer else ""
            right_txt = f"Pagina {idx + 1} di {total_pages}" if page_numbers else ""
            ftr_html = (
                f'<div style="font-family:{font_family_css};font-size:7.6pt;color:#64748B;'
                'border-top:0.5pt solid #E2E8F0;padding-top:2pt;">'
                '<table style="width:100%;border-collapse:collapse;margin:0;padding:0;"><tr>'
                f'<td style="border:none;padding:0;text-align:left;color:#64748B;font-size:7.6pt;font-family:{font_family_css};">{left_txt}</td>'
                f'<td style="border:none;padding:0;text-align:right;color:#64748B;font-size:7.6pt;font-family:{font_family_css};">{right_txt}</td>'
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
    user_css = "\n".join(user_css_parts)

    full_html = build_html_document(html_src, title=title)
    story = fitz_mod.Story(html=full_html, user_css=user_css, archive=archive)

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
