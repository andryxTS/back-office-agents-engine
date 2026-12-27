#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
========================================================================================
UNIVERSAL PDF ENGINE - BACK-OFFICE AGENTS DOCUMENT SUITE
========================================================================================
Motore unificato ad altissime prestazioni per ispezione, rendering e mutazione di PDF.
Supporta:
  - Ispezione completa di metadati, pagine, AcroForms e layer di testo
  - Rendering hi-res (Base64 PNG / SVG) senza dipendenze client
  - Compilazione interattiva AcroForms (Text, Checkbox, Choice)
  - Modifica testo in-place con redazione ottica e reinserimento tipografico
  - Annotazioni, highlight e note
  - Timbri ufficiali stilizzati (APPROVATO, BOZZA, PAGATO, RISERVATO)
  - Redazioni coprenti permanenti per conformità GDPR
  - Operazioni su pagine (rotazione, eliminazione, riordino)
  - Blocco Salvavita Anti-Corruzione con copia di sicurezza transazionale
========================================================================================
"""

import sys
import os
import io
import json
import base64
import time
import shutil
import argparse
from typing import Dict, List, Any, Optional, Tuple, Union

# Import sicuro PyMuPDF (compatibilità multipiattaforma)
try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        sys.stderr.write("ERRORE CRITICO: PyMuPDF (pymupdf/fitz) non e installato. Esegui: pip install pymupdf\n")
        sys.exit(1)


# ========================================================================================
# HELPER COLORI E TIPOGRAFIA
# ========================================================================================

COLOR_MAP = {
    "red": (179 / 255.0, 11 / 255.0, 0 / 255.0),       # #b30b00 Acrobat Red
    "darkred": (0.50, 0.02, 0.0),
    "green": (5 / 255.0, 150 / 255.0, 105 / 255.0),    # #059669
    "blue": (37 / 255.0, 99 / 255.0, 235 / 255.0),     # #2563eb
    "yellow": (1.0, 0.88, 0.0),                        # #ffe000
    "amber": (217 / 255.0, 119 / 255.0, 6 / 255.0),    # #d97706
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
    "gray": (0.5, 0.5, 0.5),
    "lightgray": (0.9, 0.9, 0.9),
}

STAMP_FILL_MAP = {
    "green": (236 / 255.0, 253 / 255.0, 245 / 255.0),  # #ecfdf5
    "amber": (255 / 255.0, 251 / 255.0, 235 / 255.0),  # #fffbeb
    "blue": (239 / 255.0, 246 / 255.0, 255 / 255.0),   # #eff6ff
    "red": (254 / 255.0, 242 / 255.0, 242 / 255.0),    # #fef2f2
}

def parse_color(color_val: Any, default: Tuple[float, float, float] = (0.0, 0.0, 0.0)) -> Tuple[float, float, float]:
    """Converte rappresentazioni eterogenee di colori in tuple (r, g, b) float tra 0.0 e 1.0."""
    if color_val is None:
        return default
    if isinstance(color_val, (list, tuple)) and len(color_val) >= 3:
        r, g, b = color_val[0], color_val[1], color_val[2]
        # Se valori 0-255 normalizza
        if any(c > 1.0 for c in (r, g, b)):
            return (r / 255.0, g / 255.0, b / 255.0)
        return (float(r), float(g), float(b))
    if isinstance(color_val, str):
        c_str = color_val.strip().lower()
        if c_str in COLOR_MAP:
            return COLOR_MAP[c_str]
        if c_str.startswith("#"):
            hex_str = c_str.lstrip("#")
            if len(hex_str) == 6:
                r = int(hex_str[0:2], 16) / 255.0
                g = int(hex_str[2:4], 16) / 255.0
                b = int(hex_str[4:6], 16) / 255.0
                return (r, g, b)
            elif len(hex_str) == 3:
                r = int(hex_str[0]*2, 16) / 255.0
                g = int(hex_str[1]*2, 16) / 255.0
                b = int(hex_str[2]*2, 16) / 255.0
                return (r, g, b)
    if isinstance(color_val, int):
        # Valore intero da PyMuPDF (es. sRGB 0xRRGGBB)
        r = ((color_val >> 16) & 0xFF) / 255.0
        g = ((color_val >> 8) & 0xFF) / 255.0
        b = (color_val & 0xFF) / 255.0
        return (r, g, b)
    return default

def color_to_hex(color_val: Any) -> str:
    """Restituisce la rappresentazione esadecimale #RRGGBB."""
    r, g, b = parse_color(color_val)
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


# ========================================================================================
# MODALITÀ INSPECT: ESTRAZIONE STRUTTURATA COMPLETA
# ========================================================================================

def inspect_pdf(pdf_path: str, dpi: int = 216, include_images: bool = True, include_svg: bool = False) -> Dict[str, Any]:
    """
    Ispeziona dettagliatamente un file PDF restituendo metadati, pagine,
    campi AcroForms interattivi, annotazioni, blocchi/linee di testo e rendering Base64/SVG.
    """
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"File PDF non trovato: {pdf_path}")

    doc = fitz.open(pdf_path)
    result: Dict[str, Any] = {
        "status": "ok",
        "file": os.path.basename(pdf_path),
        "filepath": os.path.abspath(pdf_path),
        "filesize": os.path.getsize(pdf_path),
        "page_count": len(doc),
        "metadata": {
            "format": doc.metadata.get("format", "PDF"),
            "title": doc.metadata.get("title", ""),
            "author": doc.metadata.get("author", ""),
            "subject": doc.metadata.get("subject", ""),
            "keywords": doc.metadata.get("keywords", ""),
            "creator": doc.metadata.get("creator", ""),
            "producer": doc.metadata.get("producer", ""),
            "creationDate": doc.metadata.get("creationDate", ""),
            "modDate": doc.metadata.get("modDate", ""),
            "is_encrypted": doc.is_encrypted,
        },
        "pages": []
    }

    for page_idx, page in enumerate(doc):
        rect = page.rect
        width = float(rect.width)
        height = float(rect.height)
        rotation = int(page.rotation)

        page_data: Dict[str, Any] = {
            "page_number": page_idx + 1,
            "page_index": page_idx,
            "width": width,
            "height": height,
            "width_pt": width,
            "height_pt": height,
            "dpi": dpi,
            "rotation": rotation,
            "form_fields": [],
            "text_blocks": [],
            "text_lines": [],
            "annotations": [],
        }

        # 1. Estrazione Campi AcroForms (separando i timbri foreground __bo_stamp_*)
        for widget in page.widgets():
            w_rect = widget.rect
            w_name = widget.field_name or ""
            if w_name.startswith("__bo_stamp_"):
                c_type, c_val = doc.xref_get_key(widget.xref, "Contents")
                content_str = c_val if c_type == "string" else ""
                stamp_color_hex = "#b30b00"
                if content_str:
                    try:
                        parsed_meta = json.loads(content_str)
                        if isinstance(parsed_meta, dict) and parsed_meta.get("color"):
                            stamp_color_hex = color_to_hex(parsed_meta["color"])
                    except Exception:
                        pass
                page_data["annotations"].append({
                    "id": w_name,
                    "type": "Stamp",
                    "rect": [round(w_rect.x0, 2), round(w_rect.y0, 2), round(w_rect.x1, 2), round(w_rect.y1, 2)],
                    "color": stamp_color_hex,
                    "content": content_str,
                    "title": "backoffice_stamp",
                    "colors": {},
                    "info": {"title": "backoffice_stamp", "content": content_str},
                })
                continue

            w_type_str = widget.field_type_string or "Text"
            val = widget.field_value
            # Normalizzazione tipo
            norm_type = "text"
            if "check" in w_type_str.lower():
                norm_type = "checkbox"
            elif "choice" in w_type_str.lower() or "combo" in w_type_str.lower() or "list" in w_type_str.lower():
                norm_type = "choice"
            elif "button" in w_type_str.lower():
                norm_type = "button"
            elif "sign" in w_type_str.lower():
                norm_type = "signature"

            flags = getattr(widget, "field_flags", 0) or 0
            is_ro = bool(flags & getattr(fitz, "PDF_FIELD_IS_READ_ONLY", 1))
            is_multiline = bool(flags & getattr(fitz, "PDF_TX_FIELD_IS_MULTILINE", 4096))

            raw_choices = getattr(widget, "choice_values", None)
            choice_values = None
            if raw_choices:
                choice_values = [
                    c[1] if isinstance(c, (list, tuple)) and len(c) > 1 else (c[0] if isinstance(c, (list, tuple)) else str(c))
                    for c in raw_choices
                ]

            text_fontsize = float(getattr(widget, "text_fontsize", 0.0) or 0.0)
            raw_text_color = getattr(widget, "text_color", None)
            text_color_hex = color_to_hex(raw_text_color) if raw_text_color is not None else "#000000"

            field_info = {
                "field_name": widget.field_name,
                "field_type": norm_type,
                "field_type_string": w_type_str,
                "raw_type": w_type_str,
                "field_value": val,
                "rect": [round(w_rect.x0, 2), round(w_rect.y0, 2), round(w_rect.x1, 2), round(w_rect.y1, 2)],
                "page": page_idx,
                "read_only": is_ro,
                "multiline": is_multiline,
                "choice_values": choice_values,
                "text_fontsize": text_fontsize,
                "text_color": text_color_hex,
            }
            page_data["form_fields"].append(field_info)

        # 2. Estrazione Layer Testo (blocchi, linee e span)
        try:
            text_dict = page.get_text("dict")
            for b_idx, block in enumerate(text_dict.get("blocks", [])):
                if block.get("type") == 0:  # Blocco di testo standard
                    b_bbox = [round(c, 2) for c in block["bbox"]]
                    block_lines = []
                    block_full_text = []

                    for l_idx, line in enumerate(block.get("lines", [])):
                        l_bbox = [round(c, 2) for c in line["bbox"]]
                        spans_text = []
                        font_sizes = []
                        font_names = set()
                        colors = []

                        for span in line.get("spans", []):
                            t = span.get("text", "")
                            spans_text.append(t)
                            font_sizes.append(span.get("size", 10.0))
                            if span.get("font"):
                                font_names.add(span["font"])
                            colors.append(color_to_hex(span.get("color", 0)))

                        line_text = "".join(spans_text)
                        if not line_text.strip():
                            continue

                        avg_size = round(sum(font_sizes) / len(font_sizes), 1) if font_sizes else 10.0
                        dom_font = list(font_names)[0] if font_names else "helv"
                        dom_color = colors[0] if colors else "#000000"

                        line_obj = {
                            "id": f"p{page_idx}_b{b_idx}_l{l_idx}",
                            "bbox": l_bbox,
                            "text": line_text,
                            "fontsize": avg_size,
                            "fontname": dom_font,
                            "color": dom_color,
                            "page": page_idx
                        }
                        block_lines.append(line_obj)
                        block_full_text.append(line_text)
                        page_data["text_lines"].append(line_obj)

                    if block_lines:
                        page_data["text_blocks"].append({
                            "id": f"p{page_idx}_b{b_idx}",
                            "bbox": b_bbox,
                            "text": "\n".join(block_full_text),
                            "lines": block_lines,
                            "page": page_idx
                        })
        except Exception as e:
            page_data["text_extraction_error"] = str(e)

        # 3. Estrazione Annotazioni Esistenti
        try:
            for a_idx, annot in enumerate(page.annots()):
                a_rect = annot.rect
                ann_type = annot.type[1] if isinstance(annot.type, (list, tuple)) else str(annot.type)
                ann_colors = annot.colors or {}
                raw_col = ann_colors.get("stroke") or ann_colors.get("fill")
                ann_color_hex = color_to_hex(raw_col) if raw_col else "#ffe000"
                ann_info = annot.info or {}
                page_data["annotations"].append({
                    "id": ann_info.get("id") or f"p{page_idx}_a{a_idx}",
                    "type": ann_type,
                    "rect": [round(a_rect.x0, 2), round(a_rect.y0, 2), round(a_rect.x1, 2), round(a_rect.y1, 2)],
                    "color": ann_color_hex,
                    "content": ann_info.get("content", "") or "",
                    "title": ann_info.get("title", "") or "",
                    "colors": ann_colors,
                    "info": ann_info
                })
        except Exception:
            pass

        # 4. Esportazione Immagine Base64 PNG ad alta fedelta (annots=False per evitare ghosting con overlay HTML)
        if include_images:
            try:
                pix = page.get_pixmap(dpi=dpi, annots=False)
                png_bytes = pix.tobytes("png")
                b64_str = base64.b64encode(png_bytes).decode("ascii")
                page_data["image_base64"] = f"data:image/png;base64,{b64_str}"
                page_data["render_width"] = pix.width
                page_data["render_height"] = pix.height
            except Exception as e:
                page_data["image_error"] = str(e)

        # 5. Esportazione SVG vettoriale opzionale
        if include_svg:
            try:
                page_data["svg"] = page.get_svg_image()
            except Exception as e:
                page_data["svg_error"] = str(e)

        result["pages"].append(page_data)

    doc.close()
    return result


# ========================================================================================
# MODALITÀ RENDER PAGE SINGOLA
# ========================================================================================

def render_page_base64(pdf_path: str, page_number: int = 1, dpi: int = 216) -> Dict[str, Any]:
    """Genera e restituisce il Base64 PNG di una specifica pagina del PDF."""
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"File PDF non trovato: {pdf_path}")

    doc = fitz.open(pdf_path)
    page_idx = page_number - 1 if page_number > 0 else 0
    if page_idx < 0 or page_idx >= len(doc):
        doc.close()
        raise IndexError(f"Numero pagina non valido: {page_number} (totale pagine: {len(doc)})")

    page = doc[page_idx]
    pix = page.get_pixmap(dpi=dpi, annots=False)
    png_bytes = pix.tobytes("png")
    b64_str = base64.b64encode(png_bytes).decode("ascii")
    res = {
        "status": "ok",
        "page_number": page_number,
        "width": page.rect.width,
        "height": page.rect.height,
        "width_pt": page.rect.width,
        "height_pt": page.rect.height,
        "dpi": dpi,
        "render_width": pix.width,
        "render_height": pix.height,
        "image_base64": f"data:image/png;base64,{b64_str}"
    }
    doc.close()
    return res


# ========================================================================================
# MODALITÀ MUTATE & SAVE (CON BLOCCO SALVAVITA ANTI-CORRUZIONE)
# ========================================================================================

def _pdf_escape_winansi(text: str) -> bytes:
    """Codifica una stringa per literal string PDF (WinAnsiEncoding/cp1252) con escape di \\, ( e )."""
    try:
        raw = str(text).encode("cp1252", errors="replace")
    except Exception:
        raw = str(text).encode("latin-1", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _attach_stamp_foreground_annot(
    page: Any,
    r: Any,
    border_color: Tuple[float, float, float],
    fill_color: Tuple[float, float, float],
    text: str,
    subtext: str,
    title_fs: float,
    sub_fs: float,
    tx1: float,
    ty1: float,
    tx2: float,
    ty2: float,
    stamp_meta: Dict[str, Any],
) -> None:
    """
    Aggiunge il timbro come widget button read-only (/Subtype /Widget, /FT /Btn)
    in coda a /Annots con Form XObject /AP /N vettoriale identico al content stream.
    In PDFium, MuPDF, PDF.js e Acrobat tutti i widget vengono disegnati nello stesso
    layer superiore in ordine di /Annots, quindi questo timbro copre sempre eventuali
    campi input AcroForm sottostanti senza alterare l'editabilità degli altri campi.
    """
    doc = getattr(page, "parent", None)
    if doc is None:
        return

    existing_w = list(page.widgets())
    btn = fitz.Widget()
    btn.field_type = fitz.PDF_WIDGET_TYPE_BUTTON
    btn.field_name = f"__bo_stamp_{int(time.time() * 1000)}_{len(existing_w)}"
    btn.field_flags = fitz.PDF_FIELD_IS_READ_ONLY | fitz.PDF_BTN_FIELD_IS_PUSHBUTTON
    btn.rect = r
    btn.border_color = border_color
    btn.fill_color = fill_color
    btn.border_width = 2.2
    added = page.add_widget(btn)
    btn_xref = added.xref if getattr(added, "xref", 0) else list(page.widgets())[-1].xref

    hebo_xref = doc.get_new_xref()
    doc.update_object(
        hebo_xref,
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    )
    helv_xref = doc.get_new_xref()
    doc.update_object(
        helv_xref,
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    )

    w = float(r.width)
    h = float(r.height)
    br, bg, bb = border_color
    fr, fg, fb = fill_color

    lines = [
        b"q",
        f"{fr:.4f} {fg:.4f} {fb:.4f} rg".encode("ascii"),
        f"{br:.4f} {bg:.4f} {bb:.4f} RG".encode("ascii"),
        b"2.2 w",
        f"1.1 1.1 {max(1.0, w - 2.2):.2f} {max(1.0, h - 2.2):.2f} re B".encode("ascii"),
        b"0.8 w",
        f"3.2 3.2 {max(1.0, w - 6.4):.2f} {max(1.0, h - 6.4):.2f} re S".encode("ascii"),
        f"{br:.4f} {bg:.4f} {bb:.4f} rg".encode("ascii"),
        b"BT",
        f"/HeBo {title_fs:.2f} Tf".encode("ascii"),
        f"{tx1 - r.x0:.2f} {r.y1 - ty1:.2f} Td".encode("ascii"),
        b"(" + _pdf_escape_winansi(text) + b") Tj",
        b"ET",
    ]
    if subtext:
        lines.extend([
            b"BT",
            f"/Helv {sub_fs:.2f} Tf".encode("ascii"),
            f"{tx2 - r.x0:.2f} {r.y1 - ty2:.2f} Td".encode("ascii"),
            b"(" + _pdf_escape_winansi(subtext) + b") Tj",
            b"ET",
        ])
    lines.append(b"Q")
    stream_bytes = b"\n".join(lines)

    ap_xref = doc.get_new_xref()
    ap_dict = (
        f"<< /Type /XObject /Subtype /Form /BBox [0 0 {w:.2f} {h:.2f}] "
        f"/Matrix [1 0 0 1 0 0] "
        f"/Resources << /Font << /HeBo {hebo_xref} 0 R /Helv {helv_xref} 0 R >> >> >>"
    )
    doc.update_object(ap_xref, ap_dict)
    doc.update_stream(ap_xref, stream_bytes)

    doc.xref_set_key(btn_xref, "AP", f"<< /N {ap_xref} 0 R >>")
    doc.xref_set_key(btn_xref, "F", "4")
    meta_escaped = _pdf_escape_winansi(json.dumps(stamp_meta, ensure_ascii=False)).decode("latin-1")
    doc.xref_set_key(btn_xref, "Contents", f"({meta_escaped})")


def apply_stamp(page: Any, stamp: Dict[str, Any]):
    """Disegna un timbro stilizzato ufficiale su una pagina PDF (allineato 1:1 con l'anteprima Studio)."""
    text = str(stamp.get("text", "APPROVATO")).upper().strip()
    color_val = stamp.get("color", "red")
    color_key = str(color_val).strip().lower() if isinstance(color_val, str) else ""
    border_color = parse_color(color_val, default=COLOR_MAP["red"])
    default_fill = STAMP_FILL_MAP.get(color_key, (1.0, 0.95, 0.95))
    fill_color = parse_color(stamp.get("fill"), default=default_fill)

    # Sottotesto / data opzionale (mai aggiunta automaticamente se vuota o assente)
    raw_sub = stamp.get("subtext")
    subtext = "" if raw_sub is None else str(raw_sub).strip()

    # Coordinate personalizzate o calcolo automatico top-right
    if "rect" in stamp and stamp["rect"]:
        r_coords = stamp["rect"]
        r = fitz.Rect(r_coords[0], r_coords[1], r_coords[2], r_coords[3])
    else:
        page_w = page.rect.width
        default_h = 50 if subtext else 40
        r = fitz.Rect(page_w - 185, 45, page_w - 45, 45 + default_h)

    # Disegna doppio bordo classico da timbro (WYSIWYG con CSS frontend)
    shape = page.new_shape()
    shape.draw_rect(r)
    shape.finish(color=border_color, fill=fill_color, width=2.2)

    inner_r = fitz.Rect(r.x0 + 3.2, r.y0 + 3.2, r.x1 - 3.2, r.y1 - 3.2)
    shape.draw_rect(inner_r)
    shape.finish(color=border_color, width=0.8)
    shape.commit()

    # Centramento orizzontale e verticale preciso con Helvetica Bold (titolo) e Regular (sottotesto)
    title_fs = float(stamp.get("fontsize", 13.0))
    sub_fs = float(stamp.get("subtext_fontsize", 8.5))
    max_w = max(10.0, inner_r.width - 6.0)

    title_w = fitz.get_text_length(text, fontname="hebo", fontsize=title_fs)
    if title_w > max_w:
        title_fs = max(7.0, title_fs * (max_w / title_w))
        title_w = fitz.get_text_length(text, fontname="hebo", fontsize=title_fs)

    tx2 = 0.0
    ty2 = 0.0
    if subtext:
        sub_w = fitz.get_text_length(subtext, fontname="helv", fontsize=sub_fs)
        if sub_w > max_w:
            sub_fs = max(5.5, sub_fs * (max_w / sub_w))
            sub_w = fitz.get_text_length(subtext, fontname="helv", fontsize=sub_fs)
        gap = 3.5
        title_cap = title_fs * 0.72
        sub_cap = sub_fs * 0.72
        block_h = title_cap + gap + sub_cap
        block_top = (inner_r.y0 + inner_r.y1 - block_h) / 2.0
        ty1 = block_top + title_cap
        ty2 = ty1 + gap + sub_cap
        tx1 = inner_r.x0 + (inner_r.width - title_w) / 2.0
        tx2 = inner_r.x0 + (inner_r.width - sub_w) / 2.0
        page.insert_text(fitz.Point(tx1, ty1), text, fontsize=title_fs, fontname="hebo", color=border_color)
        page.insert_text(fitz.Point(tx2, ty2), subtext, fontsize=sub_fs, fontname="helv", color=border_color)
    else:
        tx1 = inner_r.x0 + (inner_r.width - title_w) / 2.0
        ty1 = (inner_r.y0 + inner_r.y1) / 2.0 + (title_fs * 0.36)
        page.insert_text(fitz.Point(tx1, ty1), text, fontsize=title_fs, fontname="hebo", color=border_color)

    # Aggiunge anche annotazione Stamp in coda a /Annots per restare sopra i campi AcroForm
    stamp_meta = {
        "text": text,
        "subtext": subtext,
        "color": color_key or "red",
        "fill": color_to_hex(fill_color),
        "fontsize": round(title_fs, 2),
        "subtext_fontsize": round(sub_fs, 2),
    }
    _attach_stamp_foreground_annot(
        page, r, border_color, fill_color,
        text, subtext, title_fs, sub_fs,
        tx1, ty1, tx2, ty2, stamp_meta,
    )

def mutate_pdf(pdf_path: str, payload_data: Union[str, Dict[str, Any]], output_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Applica mutazioni strutturate al PDF e salva il risultato applicando il
    BLOCCO SALVAVITA ANTI-CORRUZIONE transazionale con validazione fitz e backup.
    """
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"File PDF sorgente non trovato: {pdf_path}")

    # Risoluzione payload
    if isinstance(payload_data, str):
        if os.path.exists(payload_data):
            with open(payload_data, "r", encoding="utf-8") as f:
                payload = json.load(f)
        else:
            payload = json.loads(payload_data)
    else:
        payload = payload_data

    target_path = os.path.abspath(output_path if output_path else pdf_path)
    abs_src_path = os.path.abspath(pdf_path)

    # 1. Creazione backup transazionale
    backup_path = target_path + ".bak"
    try:
        shutil.copy2(abs_src_path, backup_path)
    except Exception as e:
        sys.stderr.write(f"AVVISO: Impossibile creare copia backup {backup_path}: {e}\n")

    # 2. Apertura documento in memoria
    doc = fitz.open(abs_src_path)

    mutations_applied = {
        "form_fields": 0,
        "text_edits": 0,
        "annotations": 0,
        "stamps": 0,
        "redactions": 0,
        "page_ops": 0,
    }

    try:
        # A. OPERAZIONI SU PAGINE (Rotazione, Riordino, Eliminazione)
        page_ops = payload.get("page_ops", {})
        if isinstance(page_ops, dict):
            # Rotazioni
            rotations = page_ops.get("rotations", [])
            for rot in rotations:
                p_idx = rot.get("page", 0)
                if 0 <= p_idx < len(doc):
                    deg = rot.get("rotation", 90)
                    if isinstance(deg, str) and deg.startswith("+"):
                        doc[p_idx].set_rotation((doc[p_idx].rotation + int(deg[1:])) % 360)
                    else:
                        doc[p_idx].set_rotation(int(deg) % 360)
                    mutations_applied["page_ops"] += 1

            # Eliminazione pagine
            del_pages = page_ops.get("delete_pages", [])
            if del_pages:
                sorted_dels = sorted(list(set(del_pages)), reverse=True)
                for p_idx in sorted_dels:
                    if 0 <= p_idx < len(doc):
                        doc.delete_page(p_idx)
                        mutations_applied["page_ops"] += 1

            # Riordino pagine
            reorder = page_ops.get("reorder_pages", [])
            if reorder and len(reorder) == len(doc):
                doc.select(reorder)
                mutations_applied["page_ops"] += 1

        # B. COMPILAZIONE CAMPI ACROFORM (Text, Checkbox, Choice)
        form_fields = payload.get("form_fields", {})
        fields_map: Dict[str, Any] = {}
        if isinstance(form_fields, list):
            for item in form_fields:
                if isinstance(item, dict) and "field_name" in item:
                    fields_map[item["field_name"]] = item.get("field_value")
                elif isinstance(item, dict) and "name" in item:
                    fields_map[item["name"]] = item.get("value")
        elif isinstance(form_fields, dict):
            fields_map = form_fields

        if fields_map:
            for page in doc:
                for widget in page.widgets():
                    w_name = widget.field_name
                    if (w_name or "").startswith("__bo_stamp_"):
                        continue
                    if w_name in fields_map:
                        val = fields_map[w_name]
                        if widget.field_type == fitz.PDF_WIDGET_TYPE_CHECKBOX:
                            is_checked = val in (True, "Yes", "yes", "true", "True", "1", 1, "on", "On")
                            widget.field_value = is_checked
                        else:
                            widget.field_value = "" if val is None else str(val)
                        widget.update()
                        mutations_applied["form_fields"] += 1

        # C. REDAZIONI / OSCURAMENTO GDPR
        redactions = payload.get("redactions", [])
        if isinstance(redactions, list) and redactions:
            for red in redactions:
                p_idx = red.get("page", 0)
                if 0 <= p_idx < len(doc):
                    page = doc[p_idx]
                    r_coords = red.get("rect", red.get("bbox", []))
                    if len(r_coords) == 4:
                        rect = fitz.Rect(r_coords[0], r_coords[1], r_coords[2], r_coords[3])
                        fill_c = parse_color(red.get("fill"), default=(0.0, 0.0, 0.0))
                        page.add_redact_annot(rect, fill=fill_c)
                        page.apply_redactions()
                        mutations_applied["redactions"] += 1

        # D. MODIFICA TESTO IN-PLACE (Redazione bianca + Reinserimento tipografico)
        text_edits = payload.get("text_edits", [])
        if isinstance(text_edits, list) and text_edits:
            for edit in text_edits:
                p_idx = edit.get("page", 0)
                if 0 <= p_idx < len(doc):
                    page = doc[p_idx]
                    bbox = edit.get("bbox", edit.get("rect", []))
                    new_text = str(edit.get("new_text", ""))
                    if len(bbox) == 4:
                        rect = fitz.Rect(bbox[0], bbox[1], bbox[2], bbox[3])
                        fill_color = parse_color(edit.get("fill"), default=(1.0, 1.0, 1.0))
                        text_color = parse_color(edit.get("color"), default=(0.0, 0.0, 0.0))
                        fontsize = float(edit.get("fontsize", 9.0))
                        fontname = edit.get("fontname", "helv")
                        
                        # 1. Redazione del vecchio bounding box con colore di sfondo (default bianco)
                        page.add_redact_annot(rect, fill=fill_color)
                        page.apply_redactions()

                        # 2. Inserimento del nuovo testo
                        if new_text:
                            # Prova inserimento tramite textbox con word-wrapping
                            # Espandiamo leggermente il box in altezza di 1pt per prevenire overflow
                            write_rect = fitz.Rect(rect.x0, rect.y0, max(rect.x1, rect.x0 + 40), rect.y1 + 2)
                            res_fit = page.insert_textbox(
                                write_rect,
                                new_text,
                                fontsize=fontsize,
                                fontname=fontname,
                                color=text_color,
                                align=fitz.TEXT_ALIGN_LEFT
                            )
                            # Se res_fit < 0 (il testo eccede il box), inserisci come testo lineare diretto
                            if res_fit < 0:
                                page.insert_text(
                                    fitz.Point(rect.x0, rect.y1 - 1.5),
                                    new_text,
                                    fontsize=fontsize,
                                    fontname=fontname,
                                    color=text_color
                                )
                        mutations_applied["text_edits"] += 1

        # E. ANNOTAZIONI & HIGHLIGHT
        annotations = payload.get("annotations", [])
        if isinstance(annotations, list) and annotations:
            for ann in annotations:
                p_idx = ann.get("page", 0)
                if 0 <= p_idx < len(doc):
                    page = doc[p_idx]
                    ann_type = ann.get("type", "highlight").lower()
                    rect_coords = ann.get("rect", ann.get("bbox", []))
                    color = parse_color(ann.get("color"), default=COLOR_MAP["yellow"])

                    if ann_type in ("highlight", "evidenzia") and len(rect_coords) == 4:
                        rect = fitz.Rect(rect_coords[0], rect_coords[1], rect_coords[2], rect_coords[3])
                        h_annot = page.add_highlight_annot(rect)
                        h_annot.set_colors(stroke=color)
                        h_annot.update()
                        mutations_applied["annotations"] += 1

                    elif ann_type in ("text", "nota", "note"):
                        pt_coords = ann.get("point", [rect_coords[0], rect_coords[1]] if rect_coords else [50, 50])
                        txt = ann.get("text", "")
                        t_annot = page.add_text_annot(fitz.Point(pt_coords[0], pt_coords[1]), txt)
                        t_annot.update()
                        mutations_applied["annotations"] += 1

                    elif ann_type in ("rect", "box") and len(rect_coords) == 4:
                        rect = fitz.Rect(rect_coords[0], rect_coords[1], rect_coords[2], rect_coords[3])
                        shape = page.new_shape()
                        shape.draw_rect(rect)
                        shape.finish(color=color, width=float(ann.get("width", 1.5)))
                        shape.commit()
                        mutations_applied["annotations"] += 1

        # F. TIMBRI UFFICIALI (APPROVATO, BOZZA, PAGATO, RISERVATO)
        stamps = payload.get("stamps", [])
        if isinstance(stamps, list) and stamps:
            for st in stamps:
                p_idx = st.get("page", 0)
                if 0 <= p_idx < len(doc):
                    apply_stamp(doc[p_idx], st)
                    mutations_applied["stamps"] += 1

        # ==============================================================================
        # BLOCCO SALVAVITA ANTI-CORRUZIONE TRANSAZIONALE
        # ==============================================================================
        temp_save_path = target_path + f".tmp_{int(time.time()*1000)}"
        
        # Salva inizialmente nel file temporaneo
        doc.save(temp_save_path, garbage=3, deflate=True)
        doc.close()

        # Verifica di integrità 1: esistenza e dimensione > 0
        if not os.path.exists(temp_save_path) or os.path.getsize(temp_save_path) == 0:
            raise ValueError(f"BLOCCO SALVAVITA: Il file temporaneo {temp_save_path} ha dimensione 0 byte.")

        # Verifica di integrità 2: apertura e parsing reale con PyMuPDF
        test_doc = None
        try:
            test_doc = fitz.open(temp_save_path)
            if len(test_doc) == 0:
                raise ValueError("BLOCCO SALVAVITA: Il documento salvato non contiene pagine.")
        finally:
            if test_doc:
                test_doc.close()

        # Verifica superata: sostituzione atomica del file destinazione
        if os.path.exists(target_path):
            try:
                os.replace(temp_save_path, target_path)
            except Exception:
                # Fallback Windows se il file e bloccato brevemente
                time.sleep(0.05)
                os.remove(target_path)
                os.rename(temp_save_path, target_path)
        else:
            os.rename(temp_save_path, target_path)

        final_size = os.path.getsize(target_path)

        return {
            "status": "ok",
            "file": os.path.basename(target_path),
            "filepath": target_path,
            "filesize": final_size,
            "mutations": mutations_applied,
            "backup": backup_path,
            "timestamp": time.time()
        }

    except Exception as exc:
        # RIPRISTINO IMMEDIATO IN CASO DI ERRORE
        sys.stderr.write(f"ERRORE CRITICO DURANTE MUTATE: {exc}\n")
        try:
            if not doc.is_closed:
                doc.close()
        except Exception:
            pass
        temp_tmp = locals().get("temp_save_path")
        if temp_tmp and os.path.exists(temp_tmp):
            try:
                os.remove(temp_tmp)
            except Exception:
                pass
        
        if os.path.exists(backup_path):
            try:
                shutil.copy2(backup_path, target_path)
                sys.stderr.write(f"BLOCCO SALVAVITA ATTIVATO: Ripristinato file originale da {backup_path}\n")
            except Exception as r_err:
                sys.stderr.write(f"ERRORE RIPRISTINO BACKUP: {r_err}\n")

        raise RuntimeError(f"Salvataggio PDF interrotto dal Blocco Salvavita Anti-Corruzione: {exc}")


# ========================================================================================
# CLI DISPATCHER
# ========================================================================================

def main():
    parser = argparse.ArgumentParser(
        description="Universal PDF Engine - Back-Office Document Suite",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="command", help="Comandi disponibili")

    # 1. Comado inspect
    inspect_p = subparsers.add_parser("inspect", help="Ispeziona pagine, campi e testi del PDF")
    inspect_p.add_argument("file", help="Percorso del file PDF da ispezionare")
    inspect_p.add_argument("--out", "-o", help="File di destinazione dove scrivere il JSON", default=None)
    inspect_p.add_argument("--dpi", type=int, default=216, help="Risoluzione rendering pagine in DPI (default: 216)")
    inspect_p.add_argument("--no-images", action="store_true", help="Non includere rendering immagini Base64")
    inspect_p.add_argument("--svg", action="store_true", help="Includi rendering vettoriale SVG delle pagine")

    # 2. Comando mutate
    mutate_p = subparsers.add_parser("mutate", help="Applica payload di mutazioni al PDF con Blocco Salvavita")
    mutate_p.add_argument("file", help="Percorso del file PDF da mutare")
    mutate_p.add_argument("payload", help="File JSON o stringa JSON contenente le modifiche")
    mutate_p.add_argument("--out", "-o", help="File di destinazione (se omesso sovrascrive il sorgente)", default=None)

    # 3. Comando render-page
    render_p = subparsers.add_parser("render-page", help="Estrae rendering Base64 di una singola pagina")
    render_p.add_argument("file", help="Percorso del file PDF")
    render_p.add_argument("page", type=int, default=1, help="Numero pagina (1-indexed)")
    render_p.add_argument("--dpi", type=int, default=216, help="Risoluzione in DPI (default: 216)")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    try:
        if args.command == "inspect":
            data = inspect_pdf(
                args.file,
                dpi=args.dpi,
                include_images=not args.no_images,
                include_svg=args.svg
            )
            json_str = json.dumps(data, ensure_ascii=False, indent=2)
            if args.out:
                with open(args.out, "w", encoding="utf-8") as f:
                    f.write(json_str)
                print(f"Ispezione completata: scritto in {args.out}")
            else:
                sys.stdout.reconfigure(encoding="utf-8")
                sys.stdout.write(json_str + "\n")

        elif args.command == "mutate":
            res = mutate_pdf(args.file, args.payload, output_path=args.out)
            sys.stdout.reconfigure(encoding="utf-8")
            print(json.dumps(res, ensure_ascii=False, indent=2))

        elif args.command == "render-page":
            res = render_page_base64(args.file, page_number=args.page, dpi=args.dpi)
            sys.stdout.reconfigure(encoding="utf-8")
            print(json.dumps(res, ensure_ascii=False, indent=2))

    except Exception as e:
        sys.stderr.write(f"ERRORE: {e}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
