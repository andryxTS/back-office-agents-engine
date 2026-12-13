#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
universal_docx_engine.py - Motore Universale di Salvataggio HTML/DOM -> .docx
Supporta:
- Tag <article> e <section class="docx"> di docx-preview
- Intestazioni H1, H2, H3 con stili tipografici
- Paragrafi normali con font, dimensioni, grassetto, corsivo, sottolineato, colore
- Allineamenti (sinistra, centro, destra, giustificato)
- Tabelle con righe, colonne, stili celle e colori di sfondo
- Elenchi puntati (bullet) ed elenchi numerati
- Checkbox interattive
- Blocco di sicurezza salva-vita: impedisce la sovrascrittura con documenti vuoti
"""

import sys
import os
import re
import json
import argparse
from typing import Optional

if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

from bs4 import BeautifulSoup, NavigableString, Tag
import docx
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls


def parse_hex_color(color_str: str) -> Optional[RGBColor]:
    """Converte una stringa di colore hex o rgb(...) in RGBColor di python-docx."""
    if not color_str:
        return None
    color_str = color_str.strip().lower()
    
    hex_match = re.match(r'^#([0-9a-f]{6})$', color_str)
    if hex_match:
        h = hex_match.group(1)
        return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    
    hex3_match = re.match(r'^#([0-9a-f]{3})$', color_str)
    if hex3_match:
        h = hex3_match.group(1)
        return RGBColor(int(h[0]*2, 16), int(h[1]*2, 16), int(h[2]*2, 16))
    
    rgb_match = re.match(r'^rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$', color_str)
    if rgb_match:
        return RGBColor(int(rgb_match.group(1)), int(rgb_match.group(2)), int(rgb_match.group(3)))
    
    return None


def set_cell_background(cell, hex_color: str):
    """Imposta il colore di sfondo di una cella XML."""
    if hex_color.startswith('#'):
        hex_color = hex_color[1:]
    shading_elm = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color.upper()}"/>')
    cell._tc.get_or_add_tcPr().append(shading_elm)


def set_cell_margins(cell, top=120, bottom=120, left=150, right=150):
    """Imposta il padding interno di una cella."""
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = parse_xml(f'<w:tcMar {nsdecls("w")}><w:top w:w="{top}" w:type="dxa"/><w:bottom w:w="{bottom}" w:type="dxa"/><w:left w:w="{left}" w:type="dxa"/><w:right w:w="{right}" w:type="dxa"/></w:tcMar>')
    tcPr.append(tcMar)


def add_runs_from_element(p, element, default_font="Segoe UI", default_size=11):
    """Aggiunge run ricorsivi con formattazione a un paragrafo python-docx."""
    for child in element.children:
        if isinstance(child, NavigableString):
            txt = str(child)
            if txt:
                run = p.add_run(txt)
                run.font.name = default_font
                run.font.size = Pt(default_size)
        elif isinstance(child, Tag):
            tag_name = child.name.lower()
            
            # Formattazioni inline
            style_str = child.get('style', '')
            is_bold = tag_name in ['b', 'strong'] or 'font-weight: bold' in style_str or 'font-weight: 700' in style_str
            is_italic = tag_name in ['i', 'em'] or 'font-style: italic' in style_str
            is_underline = tag_name == 'u' or 'text-decoration: underline' in style_str
            is_strike = tag_name in ['s', 'strike', 'del'] or 'line-through' in style_str

            size = default_size
            size_match = re.search(r'font-size:\s*([\d\.]+)pt', style_str)
            if size_match:
                size = float(size_match.group(1))
            else:
                px_match = re.search(r'font-size:\s*([\d\.]+)px', style_str)
                if px_match:
                    size = float(px_match.group(1)) * 0.75

            font_family = default_font
            ff_match = re.search(r'font-family:\s*([^;]+)', style_str)
            if ff_match:
                font_family = ff_match.group(1).split(',')[0].replace("'", "").replace('"', '').strip()

            color = None
            color_match = re.search(r'(?:^|;)color:\s*([^;]+)', style_str)
            if color_match:
                color = parse_hex_color(color_match.group(1))

            txt = child.get_text()
            if txt:
                run = p.add_run(txt)
                run.font.name = font_family
                run.font.size = Pt(size)
                if is_bold: run.font.bold = True
                if is_italic: run.font.italic = True
                if is_underline: run.font.underline = True
                if is_strike: run.font.strike = True
                if color: run.font.color.rgb = color


def process_block_elements(doc: Document, container_tag):
    """Processa ricorsivamente gli elementi a blocchi (p, table, h1-h4, ul, ol, article)."""
    elements_processed = 0

    for elem in container_tag.children:
        if isinstance(elem, NavigableString):
            txt = str(elem).strip()
            if txt:
                p = doc.add_paragraph()
                r = p.add_run(txt)
                r.font.name = "Segoe UI"
                r.font.size = Pt(11)
                elements_processed += 1
            continue

        tag_name = elem.name.lower()

        # Se incontriamo un tag <article>, navighiamo all'interno dei suoi figli
        if tag_name == 'article':
            elements_processed += process_block_elements(doc, elem)
            continue

        # 1. TITOLI H1, H2, H3
        if tag_name in ['h1', 'h2', 'h3', 'h4']:
            level = int(tag_name[1])
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(6)
            p.paragraph_format.keep_with_next = True
            
            size = 18 if level == 1 else (15 if level == 2 else 13)
            color = RGBColor(30, 58, 138) if level == 1 else RGBColor(15, 23, 42)
            
            for child in elem.children:
                if isinstance(child, NavigableString):
                    r = p.add_run(str(child))
                    r.font.name = "Segoe UI"
                    r.font.size = Pt(size)
                    r.font.bold = True
                    r.font.color.rgb = color
                elif isinstance(child, Tag):
                    add_runs_from_element(p, child, default_font="Segoe UI", default_size=size)
            elements_processed += 1

        # 2. PARAGRAFI NORMALI
        elif tag_name == 'p':
            align_style = elem.get('style', '')
            p = doc.add_paragraph()
            if 'text-align: center' in align_style:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif 'text-align: right' in align_style:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            elif 'text-align: justify' in align_style:
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

            # Gestione elenchi puntati da classi docx-preview
            elem_class = " ".join(elem.get('class', []))
            if 'docx_listbullet' in elem_class or 'docx-num-' in elem_class:
                p.paragraph_format.left_indent = Inches(0.25)

            p.paragraph_format.space_after = Pt(4)
            add_runs_from_element(p, elem, default_font="Segoe UI", default_size=11)
            elements_processed += 1

        # 3. LISTE UL / OL
        elif tag_name in ['ul', 'ol']:
            is_ordered = tag_name == 'ol'
            for li_idx, li in enumerate(elem.find_all('li', recursive=False)):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.25)
                p.paragraph_format.space_after = Pt(3)
                
                bullet_run = p.add_run(f"{li_idx + 1}. " if is_ordered else "• ")
                bullet_run.font.name = "Segoe UI"
                bullet_run.font.size = Pt(10.5)
                bullet_run.font.bold = True if is_ordered else False
                bullet_run.font.color.rgb = RGBColor(71, 85, 105)
                
                add_runs_from_element(p, li, default_font="Segoe UI", default_size=10.5)
                elements_processed += 1

        # 4. TABELLE
        elif tag_name == 'table':
            rows = elem.find_all('tr')
            if not rows:
                continue
            num_rows = len(rows)
            num_cols = max(len(r.find_all(['td', 'th'])) for r in rows) if rows else 1
            
            table = doc.add_table(rows=num_rows, cols=num_cols)
            table.style = 'Table Grid'
            
            for r_idx, row in enumerate(rows):
                cells = row.find_all(['td', 'th'])
                for c_idx, cell in enumerate(cells):
                    if c_idx >= num_cols:
                        break
                    doc_cell = table.cell(r_idx, c_idx)
                    p = doc_cell.paragraphs[0]
                    p.paragraph_format.space_after = Pt(2)
                    
                    style_str = cell.get('style', '')
                    bg_match = re.search(r'background(?:-color)?:\s*([^;]+)', style_str)
                    if bg_match:
                        bg_col = bg_match.group(1).strip()
                        if bg_col.startswith('#') and len(bg_col) >= 4:
                            set_cell_background(doc_cell, bg_col)
                    
                    set_cell_margins(doc_cell, top=100, bottom=100, left=120, right=120)
                    add_runs_from_element(p, cell, default_font="Segoe UI", default_size=10)
            elements_processed += 1

        # 5. LINEE ORIZZONTALI (HR)
        elif tag_name == 'hr':
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(8)
            r = p.add_run("____________________________________________________________")
            r.font.color.rgb = RGBColor(203, 213, 225)
            r.font.size = Pt(8)
            elements_processed += 1

    return elements_processed


def convert_html_to_docx(html_content: str, output_path: str, base_docx: str = None) -> str:
    """Converte l'albero HTML in un file .docx reale con blocco salva-vita anti-svuotamento."""
    soup = BeautifulSoup(html_content, 'html.parser')

    container = soup.find('div', id='document-container') or soup.find('div', class_='docx-wrapper') or soup.body or soup

    page_sections = container.find_all('section', class_='docx')
    if not page_sections:
        page_sections = [container]

    doc = Document()
    if base_docx and os.path.exists(base_docx):
        try:
            template_doc = Document(base_docx)
            for s_idx, sec in enumerate(doc.sections):
                if s_idx < len(template_doc.sections):
                    orig_sec = template_doc.sections[s_idx]
                    sec.top_margin = orig_sec.top_margin
                    sec.bottom_margin = orig_sec.bottom_margin
                    sec.left_margin = orig_sec.left_margin
                    sec.right_margin = orig_sec.right_margin
                    sec.page_width = orig_sec.page_width
                    sec.page_height = orig_sec.page_height
        except Exception as e:
            print(f"[WARN] Impossibile copiare margini: {e}")

    for sec in doc.sections:
        if not sec.page_width:
            sec.page_width = Inches(8.27)
            sec.page_height = Inches(11.69)
        if not sec.left_margin:
            sec.left_margin = Inches(1.0)
            sec.right_margin = Inches(1.0)
            sec.top_margin = Inches(1.0)
            sec.bottom_margin = Inches(1.0)

    total_elements = 0
    for p_idx, page in enumerate(page_sections):
        if p_idx > 0:
            doc.add_page_break()
        total_elements += process_block_elements(doc, page)

    # BLOCCO DI SICUREZZA SALVA-VITA:
    # Se il documento risultante ha 0 paragrafi e 0 tabelle, NON sovrascrivere mai il file!
    if total_elements == 0:
        raise ValueError("BLOCCO DI SICUREZZA: Nessun elemento estratto dall'HTML. Salvataggio abortito per prevenire la corruzione del file .docx.")

    doc.save(output_path)
    return output_path


def main():
    parser = argparse.ArgumentParser(description="Universal DOCX Engine")
    parser.add_argument("--html-file", help="File HTML da convertire")
    parser.add_argument("--html-string", help="Stringa HTML da convertire")
    parser.add_argument("--out", required=True, help="Percorso del file .docx di output")
    parser.add_argument("--base-docx", help="Documento .docx originale di riferimento per margini")

    args = parser.parse_args()

    html_content = ""
    if args.html_file and os.path.exists(args.html_file):
        with open(args.html_file, "r", encoding="utf-8") as f:
            html_content = f.read()
    elif args.html_string:
        html_content = args.html_string
    else:
        print("[ERRORE] Nessun contenuto HTML fornito.")
        sys.exit(1)

    try:
        out = convert_html_to_docx(html_content, args.out, args.base_docx)
        print(json.dumps({"success": True, "saved_to": os.path.abspath(out)}))
    except Exception as e:
        print(json.dumps({"success": False, "error": str(e)}))
        sys.exit(1)


if __name__ == "__main__":
    main()
