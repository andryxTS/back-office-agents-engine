#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
universal_docx_engine.py - Motore Universale di Salvataggio HTML/DOM -> .docx
Supporta:
- Patch chirurgica OOXML in-place quando `base_docx` esiste:
  * Preserva header, footer, stili, temi, immagini, bordi tabella, margini, segnalibri
  * Preserva formattazione originale di titoli/paragrafi/celle invariati e modificati
  * Inserisce/elimina paragrafi e tabelle nel punto esatto senza ricreare il documento da zero
- Tag <article> e <section class="docx"> di docx-preview (esclude <header>/<footer> duplicati)
- Estrazione ricorsiva dei run inline (<b><i><u>...</u></i></b> senza appiattimento)
- Salvataggio atomico (tmp + os.replace)
- Blocco di sicurezza salva-vita: impedisce la sovrascrittura con documenti vuoti
"""

import sys
import os
import re
import copy
import json
import difflib
import argparse
from typing import Optional, List, Tuple, Dict, Any

if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

from bs4 import BeautifulSoup, NavigableString, Tag
from lxml import etree
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

XML_SPACE_ATTR = '{http://www.w3.org/XML/1998/namespace}space'
BLOCK_TAGS = {'p', 'h1', 'h2', 'h3', 'h4', 'table', 'ul', 'ol', 'hr', 'div', 'article'}
SKIP_TAGS = {'style', 'script', 'meta', 'link', 'header', 'footer', 'noscript'}


def _norm_ws(text: str) -> str:
    return re.sub(r'\s+', ' ', (text or '')).strip()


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
        return RGBColor(int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))

    rgb_match = re.match(r'^rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$', color_str)
    if rgb_match:
        return RGBColor(int(rgb_match.group(1)), int(rgb_match.group(2)), int(rgb_match.group(3)))

    return None


def _rgb_to_hex(rgb: RGBColor) -> str:
    return f"{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def set_cell_background(cell, hex_color: str):
    """Imposta il colore di sfondo di una cella XML."""
    if hex_color.startswith('#'):
        hex_color = hex_color[1:]
    shading_elm = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color.upper()}"/>')
    cell._tc.get_or_add_tcPr().append(shading_elm)


def set_cell_margins(cell, top=100, bottom=100, left=120, right=120):
    """Imposta il padding interno di una cella."""
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = parse_xml(
        f'<w:tcMar {nsdecls("w")}>'
        f'<w:top w:w="{top}" w:type="dxa"/>'
        f'<w:bottom w:w="{bottom}" w:type="dxa"/>'
        f'<w:left w:w="{left}" w:type="dxa"/>'
        f'<w:right w:w="{right}" w:type="dxa"/>'
        f'</w:tcMar>'
    )
    tcPr.append(tcMar)


def _should_skip_tag(tag: Tag) -> bool:
    name = (tag.name or '').lower()
    if name in SKIP_TAGS:
        return True
    el_id = str(tag.get('id', '') or '')
    if el_id == 'gdoc-page-guides-overlay':
        return True
    classes = set(c.lower() for c in (tag.get('class') or []))
    if 'gdoc-page-guides-overlay' in classes:
        return True
    return False


def _parse_bo_bool_attr(tag: Tag, attr_name: str) -> Optional[bool]:
    val = tag.get(attr_name)
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ('1', 'true', 'yes'):
        return True
    if s in ('0', 'false', 'no'):
        return False
    return None


def _apply_bo_data_attrs(tag: Tag, fmt: Dict[str, Any]) -> None:
    for key, attr in (
        ('bold', 'data-bo-bold'),
        ('italic', 'data-bo-italic'),
        ('underline', 'data-bo-underline'),
        ('strike', 'data-bo-strike'),
    ):
        bval = _parse_bo_bool_attr(tag, attr)
        if bval is not None:
            fmt[key] = bval


def extract_inline_runs(element, inherited_fmt: Optional[Dict[str, Any]] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """
    Estrae ricorsivamente tuple (text, explicit_fmt) preservando tag annidati
    come <b><i><u>testo</u></i></b> senza appiattire con get_text().
    Supporta anche attributi espliciti data-bo-bold/italic/underline/strike emessi dall'editor.
    """
    base_fmt = dict(inherited_fmt) if inherited_fmt else {}
    if isinstance(element, Tag) and not inherited_fmt:
        _apply_bo_data_attrs(element, base_fmt)
    runs: List[Tuple[str, Dict[str, Any]]] = []

    for child in element.children:
        if isinstance(child, NavigableString):
            txt = str(child)
            if txt:
                runs.append((txt, dict(base_fmt)))
        elif isinstance(child, Tag):
            tag_name = child.name.lower()
            if _should_skip_tag(child):
                continue
            if tag_name == 'br':
                runs.append(('\n', dict(base_fmt)))
                continue

            cur_fmt = dict(base_fmt)
            style_str = child.get('style', '') or ''
            style_lower = style_str.lower()

            if tag_name in ('b', 'strong') or re.search(r'font-weight\s*:\s*(bold|[6-9]00)', style_lower):
                cur_fmt['bold'] = True
            elif re.search(r'font-weight\s*:\s*(normal|[1-4]00)', style_lower):
                cur_fmt['bold'] = False

            if tag_name in ('i', 'em') or 'font-style: italic' in style_lower or 'font-style:italic' in style_lower:
                cur_fmt['italic'] = True
            elif 'font-style: normal' in style_lower or 'font-style:normal' in style_lower:
                cur_fmt['italic'] = False

            has_td_none = bool(re.search(r'text-decoration(?:-line)?\s*:\s*none\b', style_lower))
            has_underline_css = bool(re.search(r'text-decoration(?:-line)?\s*:[^;]*underline', style_lower))
            has_strike_css = bool(re.search(r'text-decoration(?:-line)?\s*:[^;]*line-through', style_lower))

            if tag_name == 'u' or has_underline_css:
                cur_fmt['underline'] = True
            elif has_td_none and not has_underline_css:
                cur_fmt['underline'] = False

            if tag_name in ('s', 'strike', 'del') or has_strike_css:
                cur_fmt['strike'] = True
            elif has_td_none and not has_strike_css:
                cur_fmt['strike'] = False

            size_match = re.search(r'font-size\s*:\s*([\d.]+)\s*pt', style_lower)
            if size_match:
                try:
                    cur_fmt['font_size'] = float(size_match.group(1))
                except ValueError:
                    pass
            else:
                px_match = re.search(r'font-size\s*:\s*([\d.]+)\s*px', style_lower)
                if px_match:
                    try:
                        cur_fmt['font_size'] = float(px_match.group(1)) * 0.75
                    except ValueError:
                        pass

            ff_match = re.search(r'font-family\s*:\s*([^;]+)', style_str, flags=re.IGNORECASE)
            if ff_match:
                ff = ff_match.group(1).split(',')[0].replace("'", "").replace('"', '').strip()
                if ff:
                    cur_fmt['font_family'] = ff

            color_match = re.search(r'(?:^|;|\s)color\s*:\s*([^;]+)', style_lower)
            if color_match:
                rgb = parse_hex_color(color_match.group(1))
                if rgb:
                    cur_fmt['color'] = rgb

            if tag_name == 'a' and child.get('href'):
                cur_fmt['href'] = str(child.get('href')).strip()

            # Explicit editor data-bo-* flags override CSS/tag inference on dirty blocks
            _apply_bo_data_attrs(child, cur_fmt)

            runs.extend(extract_inline_runs(child, cur_fmt))

    return runs


def _merge_adjacent_runs(runs: List[Tuple[str, Dict[str, Any]]]) -> List[Tuple[str, Dict[str, Any]]]:
    merged: List[Tuple[str, Dict[str, Any]]] = []
    for txt, fmt in runs:
        if not txt:
            continue
        if merged and merged[-1][1] == fmt:
            merged[-1] = (merged[-1][0] + txt, fmt)
        else:
            merged.append((txt, fmt))
    return merged


def _extract_blocks_from_node(node: Tag, out: List[Dict[str, Any]]) -> None:
    for elem in node.children:
        if isinstance(elem, NavigableString):
            txt = _norm_ws(str(elem))
            if txt:
                out.append({'kind': 'p', 'tag': None, 'text': txt, 'runs': [(txt, {})], 'level': 0, 'prefix': ''})
            continue
        if not isinstance(elem, Tag) or _should_skip_tag(elem):
            continue

        tag_name = elem.name.lower()
        if tag_name == 'article':
            _extract_blocks_from_node(elem, out)
        elif tag_name == 'div':
            has_block_child = any(
                isinstance(c, Tag) and not _should_skip_tag(c) and c.name.lower() in BLOCK_TAGS
                for c in elem.children
            )
            if has_block_child:
                _extract_blocks_from_node(elem, out)
            else:
                runs = _merge_adjacent_runs(extract_inline_runs(elem))
                txt = _norm_ws(''.join(t for t, _ in runs))
                if txt:
                    out.append({'kind': 'p', 'tag': elem, 'text': txt, 'runs': runs, 'level': 0, 'prefix': '', 'dirty': elem.get('data-bo-dirty') == '1'})
        elif tag_name in ('h1', 'h2', 'h3', 'h4'):
            level = int(tag_name[1])
            runs = _merge_adjacent_runs(extract_inline_runs(elem))
            txt = _norm_ws(''.join(t for t, _ in runs))
            out.append({'kind': 'p', 'tag': elem, 'text': txt, 'runs': runs, 'level': level, 'prefix': '', 'dirty': elem.get('data-bo-dirty') == '1'})
        elif tag_name == 'p':
            runs = _merge_adjacent_runs(extract_inline_runs(elem))
            txt = _norm_ws(''.join(t for t, _ in runs))
            out.append({'kind': 'p', 'tag': elem, 'text': txt, 'runs': runs, 'level': 0, 'prefix': '', 'dirty': elem.get('data-bo-dirty') == '1'})
        elif tag_name in ('ul', 'ol'):
            is_ordered = tag_name == 'ol'
            for idx, li in enumerate(elem.find_all('li', recursive=False)):
                prefix = f"{idx + 1}. " if is_ordered else "• "
                runs = _merge_adjacent_runs(extract_inline_runs(li))
                txt = _norm_ws(prefix + ''.join(t for t, _ in runs))
                out.append({'kind': 'p', 'tag': li, 'text': txt, 'runs': runs, 'level': 0, 'prefix': prefix, 'dirty': li.get('data-bo-dirty') == '1'})
        elif tag_name == 'table':
            rows = _extract_html_table_rows(elem)
            if rows:
                flat_txt = _norm_ws(' | '.join(_norm_ws(c['text']) for r in rows for c in r))
                tbl_dirty = (elem.get('data-bo-dirty') == '1') or any(c.get('dirty') for r in rows for c in r)
                out.append({'kind': 'tbl', 'tag': elem, 'text': flat_txt, 'rows': rows, 'dirty': tbl_dirty})
        elif tag_name == 'hr':
            out.append({'kind': 'hr', 'tag': elem, 'text': '____', 'runs': [('____________________________________________________________', {})], 'level': 0, 'prefix': '', 'dirty': False})


def _extract_html_table_rows(table_tag: Tag) -> List[List[Dict[str, Any]]]:
    rows: List[List[Dict[str, Any]]] = []
    tr_tags = table_tag.find_all('tr')
    for tr in tr_tags:
        cells_data: List[Dict[str, Any]] = []
        for cell in tr.find_all(['td', 'th'], recursive=False):
            cell_dirty = cell.get('data-bo-dirty') == '1'
            p_tags = cell.find_all('p', recursive=False)
            if p_tags:
                paras = []
                for p in p_tags:
                    p_dirty = p.get('data-bo-dirty') == '1'
                    if p_dirty:
                        cell_dirty = True
                    runs = _merge_adjacent_runs(extract_inline_runs(p))
                    paras.append({'runs': runs, 'text': _norm_ws(''.join(t for t, _ in runs)), 'dirty': p_dirty})
                cell_txt = _norm_ws(' '.join(p['text'] for p in paras if p['text']))
            else:
                runs = _merge_adjacent_runs(extract_inline_runs(cell))
                cell_txt = _norm_ws(''.join(t for t, _ in runs))
                paras = [{'runs': runs, 'text': cell_txt, 'dirty': cell_dirty}]
            cells_data.append({
                'tag': cell,
                'text': cell_txt,
                'paras': paras,
                'dirty': cell_dirty
            })
        if cells_data:
            rows.append(cells_data)
    return rows


def extract_html_blocks(html_content: str) -> List[Dict[str, Any]]:
    soup = BeautifulSoup(html_content, 'html.parser')
    container = (
        soup.find('div', id='document-container')
        or soup.find('div', class_='docx-wrapper')
        or soup.body
        or soup
    )
    page_sections = container.find_all('section', class_='docx')
    if not page_sections:
        page_sections = [container]

    blocks: List[Dict[str, Any]] = []
    for section in page_sections:
        articles = section.find_all('article', recursive=False)
        if articles:
            for art in articles:
                _extract_blocks_from_node(art, blocks)
        else:
            _extract_blocks_from_node(section, blocks)
    return blocks


def _get_w_p_text(p_el) -> str:
    return ''.join((t.text or '') for t in p_el.iter(qn('w:t')))


def _get_w_tbl_text(tbl_el) -> str:
    return _norm_ws(' | '.join(_norm_ws(_get_w_p_text(p)) for p in tbl_el.iter(qn('w:p'))))


def _collect_body_blocks(body_el) -> List[Tuple[str, Any, str]]:
    blocks = []
    for child in body_el:
        if child.tag == qn('w:p'):
            blocks.append(('p', child, _norm_ws(_get_w_p_text(child))))
        elif child.tag == qn('w:tbl'):
            blocks.append(('tbl', child, _get_w_tbl_text(child)))
    return blocks


def _has_non_text_run_content(r_el) -> bool:
    for tag in ('w:drawing', 'w:pict', 'w:object', 'w:fldChar', 'w:instrText'):
        if r_el.find(qn(tag)) is not None:
            return True
    return False


_OFF_VALS = {'0', 'false', 'off', 'none'}


def _ooxml_run_bool(rPr, tag_name: str) -> Optional[bool]:
    if rPr is None:
        return None
    el = rPr.find(qn(tag_name))
    if el is None:
        return None
    val = el.get(qn('w:val'))
    if val is None:
        return True
    return str(val).strip().lower() not in _OFF_VALS


def _ooxml_run_fmt(rPr) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if rPr is None:
        return out
    b = _ooxml_run_bool(rPr, 'w:b')
    out['bold'] = False if b is None else b
    it = _ooxml_run_bool(rPr, 'w:i')
    out['italic'] = False if it is None else it
    u_el = rPr.find(qn('w:u'))
    if u_el is not None:
        u_val = (u_el.get(qn('w:val')) or 'single').strip().lower()
        out['underline'] = u_val not in ('none', '0', 'false')
    else:
        out['underline'] = False
    st = _ooxml_run_bool(rPr, 'w:strike')
    out['strike'] = False if st is None else st
    c_el = rPr.find(qn('w:color'))
    if c_el is not None and c_el.get(qn('w:val')):
        col_val = c_el.get(qn('w:val')).strip().upper()
        if col_val and col_val != 'AUTO':
            out['color'] = col_val
    sz_el = rPr.find(qn('w:sz'))
    if sz_el is not None and sz_el.get(qn('w:val')):
        try:
            out['font_size'] = float(sz_el.get(qn('w:val'))) / 2.0
        except ValueError:
            pass
    rf_el = rPr.find(qn('w:rFonts'))
    if rf_el is not None:
        ff = rf_el.get(qn('w:ascii')) or rf_el.get(qn('w:hAnsi')) or ''
        if ff:
            out['font_family'] = ff.strip()
    return out


_FMT_KEYS = ('bold', 'italic', 'underline', 'strike', 'color', 'font_size', 'font_family')


def _iter_paragraph_text_runs(p_el):
    """Itera i run <w:r> di testo in ordine di documento, inclusi quelli dentro <w:hyperlink>."""
    for child in p_el:
        if child.tag == qn('w:r'):
            if not _has_non_text_run_content(child):
                yield child
        elif child.tag == qn('w:hyperlink'):
            for sub in child:
                if sub.tag == qn('w:r') and not _has_non_text_run_content(sub):
                    yield sub


def _paragraph_formatting_changed(p_el, html_runs: List[Tuple[str, Dict[str, Any]]]) -> bool:
    """Rileva se html_runs introduce modifiche di sola formattazione rispetto a p_el."""
    explicit_keys = set()
    h_sig: List[Tuple[str, Tuple[Tuple[str, Any], ...]]] = []
    for txt, fmt in _merge_adjacent_runs(html_runs):
        nt = _norm_ws(txt)
        if not nt:
            continue
        sub = {}
        for k in _FMT_KEYS:
            if k in fmt:
                explicit_keys.add(k)
                v = fmt[k]
                if k == 'color' and isinstance(v, RGBColor):
                    sub[k] = _rgb_to_hex(v)
                elif k == 'font_size':
                    sub[k] = round(float(v), 1)
                elif k == 'font_family':
                    sub[k] = str(v).strip().lower()
                else:
                    sub[k] = bool(v)
        h_sig.append((nt, tuple(sorted(sub.items()))))

    if not explicit_keys:
        return False

    o_sig: List[Tuple[str, Tuple[Tuple[str, Any], ...]]] = []
    for child in _iter_paragraph_text_runs(p_el):
        txt = ''.join((t.text or '') for t in child.iter(qn('w:t')))
        nt = _norm_ws(txt)
        if not nt:
            continue
        rfmt = _ooxml_run_fmt(child.find(qn('w:rPr')))
        sub = {}
        for k in explicit_keys:
            if k in rfmt:
                v = rfmt[k]
                if k == 'font_size':
                    sub[k] = round(float(v), 1)
                elif k == 'font_family':
                    sub[k] = str(v).strip().lower()
                else:
                    sub[k] = v
            elif k in ('bold', 'italic', 'underline', 'strike'):
                sub[k] = False
        o_sig.append((nt, tuple(sorted(sub.items()))))

    # Confronta anche se i testi nei singoli run non sono partizionati allo stesso modo
    norm_h = []
    for nt, items in h_sig:
        d = dict(items)
        full = tuple((k, d.get(k)) for k in sorted(explicit_keys))
        if norm_h and norm_h[-1][1] == full:
            norm_h[-1] = (_norm_ws(norm_h[-1][0] + ' ' + nt), full)
        else:
            norm_h.append((nt, full))

    norm_o = []
    for nt, items in o_sig:
        d = dict(items)
        full = tuple((k, d.get(k)) for k in sorted(explicit_keys))
        if norm_o and norm_o[-1][1] == full:
            norm_o[-1] = (_norm_ws(norm_o[-1][0] + ' ' + nt), full)
        else:
            norm_o.append((nt, full))

    if len(norm_h) != len(norm_o):
        return True
    for (ht, hf), (ot, of) in zip(norm_h, norm_o):
        if ht != ot:
            return True
        for hv, ov in zip(hf, of):
            if hv[1] is not None and hv[1] != ov[1]:
                return True
    return False


def _set_oxml_bool_off(rPr, tag_name: str) -> None:
    existing = rPr.find(qn(tag_name))
    if existing is None:
        existing = OxmlElement(tag_name)
        rPr.append(existing)
    existing.set(qn('w:val'), '0')


def _set_oxml_bool_on(rPr, tag_name: str) -> None:
    existing = rPr.find(qn(tag_name))
    if existing is None:
        rPr.append(OxmlElement(tag_name))
    else:
        existing.attrib.pop(qn('w:val'), None)


def _apply_fmt_to_rpr(rPr, fmt: Dict[str, Any]) -> None:
    if 'bold' in fmt:
        if fmt['bold']:
            _set_oxml_bool_on(rPr, 'w:b')
            b_cs = rPr.find(qn('w:bCs'))
            if b_cs is not None and (b_cs.get(qn('w:val')) or '').strip().lower() in _OFF_VALS:
                rPr.remove(b_cs)
        else:
            _set_oxml_bool_off(rPr, 'w:b')
            _set_oxml_bool_off(rPr, 'w:bCs')

    if 'italic' in fmt:
        if fmt['italic']:
            _set_oxml_bool_on(rPr, 'w:i')
            i_cs = rPr.find(qn('w:iCs'))
            if i_cs is not None and (i_cs.get(qn('w:val')) or '').strip().lower() in _OFF_VALS:
                rPr.remove(i_cs)
        else:
            _set_oxml_bool_off(rPr, 'w:i')
            _set_oxml_bool_off(rPr, 'w:iCs')

    if 'underline' in fmt:
        existing = rPr.find(qn('w:u'))
        if fmt['underline']:
            if existing is None:
                u = OxmlElement('w:u')
                u.set(qn('w:val'), 'single')
                rPr.append(u)
            else:
                existing.set(qn('w:val'), 'single')
        else:
            if existing is None:
                u = OxmlElement('w:u')
                u.set(qn('w:val'), 'none')
                rPr.append(u)
            else:
                existing.set(qn('w:val'), 'none')

    if 'strike' in fmt:
        if fmt['strike']:
            _set_oxml_bool_on(rPr, 'w:strike')
        else:
            _set_oxml_bool_off(rPr, 'w:strike')

    if fmt.get('font_size'):
        half_pts = str(int(round(float(fmt['font_size']) * 2)))
        for tag in ('w:sz', 'w:szCs'):
            el = rPr.find(qn(tag))
            if el is None:
                el = OxmlElement(tag)
                rPr.append(el)
            el.set(qn('w:val'), half_pts)

    if fmt.get('font_family'):
        rf = rPr.find(qn('w:rFonts'))
        if rf is None:
            rf = OxmlElement('w:rFonts')
            rPr.append(rf)
        for attr in ('w:ascii', 'w:hAnsi', 'w:cs'):
            rf.set(qn(attr), fmt['font_family'])

    if fmt.get('color'):
        col_el = rPr.find(qn('w:color'))
        if col_el is None:
            col_el = OxmlElement('w:color')
            rPr.append(col_el)
        col_el.set(qn('w:val'), _rgb_to_hex(fmt['color']))


def _build_w_run(text: str, base_rpr=None, fmt: Optional[Dict[str, Any]] = None):
    r_el = OxmlElement('w:r')
    rPr = copy.deepcopy(base_rpr) if base_rpr is not None else OxmlElement('w:rPr')
    if fmt:
        _apply_fmt_to_rpr(rPr, fmt)
    if len(rPr) > 0:
        r_el.append(rPr)

    parts = text.split('\n')
    for idx, part in enumerate(parts):
        if idx > 0:
            r_el.append(OxmlElement('w:br'))
        if part:
            t_el = OxmlElement('w:t')
            t_el.set(XML_SPACE_ATTR, 'preserve')
            t_el.text = part
            r_el.append(t_el)
    return r_el


def _patch_paragraph_inplace(p_el, html_runs: List[Tuple[str, Dict[str, Any]]], prefix: str = '', rels=None) -> None:
    """Sostituisce i run di testo e gli hyperlink preservando <w:pPr>, <w:rPr>, drawing e r:id."""
    base_rpr = None
    removable_nodes = []
    saved_hyperlinks = []
    r_id_attr = qn('r:id')

    for child in list(p_el):
        if child.tag == qn('w:r'):
            if _has_non_text_run_content(child):
                continue
            if base_rpr is None:
                found_rpr = child.find(qn('w:rPr'))
                if found_rpr is not None:
                    base_rpr = copy.deepcopy(found_rpr)
            removable_nodes.append(child)
        elif child.tag == qn('w:hyperlink'):
            has_non_text = any(
                _has_non_text_run_content(sub)
                for sub in child
                if sub.tag == qn('w:r')
            )
            if has_non_text:
                continue
            r_id = child.attrib.get(r_id_attr)
            target = None
            if rels is not None and r_id and r_id in rels:
                try:
                    target = str(rels[r_id]._target)
                except Exception:
                    target = None
            hl_rpr = None
            for sub in child:
                if sub.tag == qn('w:r'):
                    found_rpr = sub.find(qn('w:rPr'))
                    if found_rpr is not None:
                        hl_rpr = copy.deepcopy(found_rpr)
                        break
            saved_hyperlinks.append({
                'attrib': dict(child.attrib),
                'text': _norm_ws(''.join((t.text or '') for t in child.iter(qn('w:t')))),
                'target': target,
                'rpr': hl_rpr,
                'used': False,
            })
            removable_nodes.append(child)

    for node in removable_nodes:
        p_el.remove(node)

    runs_to_write = list(html_runs)
    if prefix:
        runs_to_write.insert(0, (prefix, {}))
    for txt, fmt in _merge_adjacent_runs(runs_to_write):
        if not txt:
            continue
        href = fmt.get('href')
        clean_fmt = {k: v for k, v in fmt.items() if k != 'href'} if 'href' in fmt else fmt
        if href:
            matched_hl = None
            for hl in saved_hyperlinks:
                if not hl['used'] and hl['target'] is not None and hl['target'] == href:
                    matched_hl = hl
                    break
            if matched_hl is None:
                norm_txt = _norm_ws(txt)
                for hl in saved_hyperlinks:
                    if not hl['used'] and hl['text'] == norm_txt:
                        matched_hl = hl
                        break
            if matched_hl is not None:
                matched_hl['used'] = True
                hl_el = OxmlElement('w:hyperlink')
                for k, v in matched_hl['attrib'].items():
                    hl_el.set(k, v)
                hl_base_rpr = matched_hl['rpr'] if matched_hl['rpr'] is not None else base_rpr
                hl_el.append(_build_w_run(txt, base_rpr=hl_base_rpr, fmt=clean_fmt))
                p_el.append(hl_el)
                continue
        p_el.append(_build_w_run(txt, base_rpr=base_rpr, fmt=clean_fmt))


def _is_vmerge_continuation(tc_el) -> bool:
    tcPr = tc_el.find(qn('w:tcPr'))
    if tcPr is None:
        return False
    vm = tcPr.find(qn('w:vMerge'))
    if vm is None:
        return False
    val = vm.get(qn('w:val'))
    return val is None or val == 'continue'


def _patch_table_inplace(tbl_el, html_rows: List[List[Dict[str, Any]]], rels=None) -> None:
    """Aggiorna chirurgicamente solo le celle modificate preservando bordi, griglia, shading e merge."""
    tr_els = [c for c in tbl_el if c.tag == qn('w:tr')]
    if not tr_els:
        return

    common_rows = min(len(tr_els), len(html_rows))
    for r_idx in range(common_rows):
        tr_el = tr_els[r_idx]
        tc_els = [c for c in tr_el if c.tag == qn('w:tc') and not _is_vmerge_continuation(c)]
        h_cells = html_rows[r_idx]
        for c_idx in range(min(len(tc_els), len(h_cells))):
            tc_el = tc_els[c_idx]
            h_cell = h_cells[c_idx]
            p_els = [p for p in tc_el if p.tag == qn('w:p')]
            orig_cell_txt = _norm_ws(' '.join(_norm_ws(_get_w_p_text(p)) for p in p_els))
            h_paras = h_cell['paras'] or [{'runs': [], 'text': '', 'dirty': False}]
            if orig_cell_txt == h_cell['text'] and not h_cell.get('dirty'):
                any_fmt_diff = False
                for p_i in range(min(len(p_els), len(h_paras))):
                    if _paragraph_formatting_changed(p_els[p_i], h_paras[p_i]['runs']):
                        any_fmt_diff = True
                        break
                if not any_fmt_diff:
                    continue
            base_ppr = p_els[0].find(qn('w:pPr')) if p_els else None
            base_rpr = None
            if p_els:
                for r in p_els[0].findall(qn('w:r')):
                    if r.find(qn('w:rPr')) is not None:
                        base_rpr = copy.deepcopy(r.find(qn('w:rPr')))
                        break
            for p_i in range(min(len(p_els), len(h_paras))):
                _patch_paragraph_inplace(p_els[p_i], h_paras[p_i]['runs'], rels=rels)
            if len(h_paras) > len(p_els):
                for hp in h_paras[len(p_els):]:
                    new_p = OxmlElement('w:p')
                    if base_ppr is not None:
                        new_p.append(copy.deepcopy(base_ppr))
                    for txt, fmt in _merge_adjacent_runs(hp['runs']):
                        clean_fmt = {k: v for k, v in fmt.items() if k != 'href'} if 'href' in fmt else fmt
                        new_p.append(_build_w_run(txt, base_rpr=base_rpr, fmt=clean_fmt))
                    tc_el.append(new_p)
            elif len(p_els) > len(h_paras):
                for extra_p in p_els[len(h_paras):]:
                    tc_el.remove(extra_p)

    # Aggiunta righe nuove clonando stile dell'ultima riga esistente
    if len(html_rows) > len(tr_els):
        template_tr = tr_els[-1]
        for h_cells in html_rows[len(tr_els):]:
            new_tr = copy.deepcopy(template_tr)
            tc_els = [c for c in new_tr if c.tag == qn('w:tc')]
            for c_idx, tc_el in enumerate(tc_els):
                p_els = [p for p in tc_el if p.tag == qn('w:p')]
                runs = h_cells[c_idx]['paras'][0]['runs'] if c_idx < len(h_cells) and h_cells[c_idx]['paras'] else []
                if p_els:
                    _patch_paragraph_inplace(p_els[0], runs, rels=rels)
                    for extra_p in p_els[1:]:
                        tc_el.remove(extra_p)
            tbl_el.append(new_tr)
    elif len(tr_els) > len(html_rows):
        for extra_tr in tr_els[len(html_rows):]:
            tbl_el.remove(extra_tr)


def _create_new_p_element(block: Dict[str, Any], default_font: str = "Segoe UI", default_size: float = 11.0):
    p_el = OxmlElement('w:p')
    pPr = OxmlElement('w:pPr')
    tag = block.get('tag')
    level = int(block.get('level') or 0)

    if tag is not None:
        align_style = (tag.get('style') or '').lower()
        jc_val = None
        if 'text-align: center' in align_style or 'text-align:center' in align_style:
            jc_val = 'center'
        elif 'text-align: right' in align_style or 'text-align:right' in align_style:
            jc_val = 'right'
        elif 'text-align: justify' in align_style or 'text-align:justify' in align_style:
            jc_val = 'both'
        if jc_val:
            jc = OxmlElement('w:jc')
            jc.set(qn('w:val'), jc_val)
            pPr.append(jc)

    if level > 0:
        pPr.append(OxmlElement('w:keepNext'))
    if len(pPr) > 0:
        p_el.append(pPr)

    runs = list(block.get('runs') or [])
    if block.get('prefix'):
        runs.insert(0, (block['prefix'], {}))

    base_fmt = {
        'font_family': default_font,
        'font_size': 18 if level == 1 else (15 if level == 2 else (13 if level >= 3 else default_size)),
    }
    if level > 0:
        base_fmt['bold'] = True
        base_fmt['color'] = RGBColor(30, 58, 138) if level == 1 else RGBColor(15, 23, 42)

    for txt, fmt in _merge_adjacent_runs(runs):
        merged_fmt = dict(base_fmt)
        merged_fmt.update(fmt)
        p_el.append(_build_w_run(txt, base_rpr=None, fmt=merged_fmt))
    return p_el


def _create_new_tbl_element(doc: Document, block: Dict[str, Any]):
    rows = block.get('rows') or []
    num_rows = len(rows)
    num_cols = max((len(r) for r in rows), default=1)
    tbl = doc.add_table(rows=num_rows, cols=num_cols)
    tbl.style = 'Table Grid'
    for r_idx, row in enumerate(rows):
        for c_idx, h_cell in enumerate(row):
            if c_idx >= num_cols:
                break
            doc_cell = tbl.cell(r_idx, c_idx)
            tag = h_cell.get('tag')
            if tag is not None:
                style_str = tag.get('style', '') or ''
                bg_match = re.search(r'background(?:-color)?\s*:\s*([^;]+)', style_str, flags=re.IGNORECASE)
                if bg_match:
                    bg_col = bg_match.group(1).strip()
                    if bg_col.startswith('#') and len(bg_col) >= 4:
                        set_cell_background(doc_cell, bg_col)
            set_cell_margins(doc_cell, top=100, bottom=100, left=120, right=120)
            p_el = doc_cell.paragraphs[0]._p
            runs = h_cell['paras'][0]['runs'] if h_cell.get('paras') else []
            _patch_paragraph_inplace(p_el, runs)
    tbl_el = tbl._tbl
    tbl_el.getparent().remove(tbl_el)
    return tbl_el


def _insert_before_anchor(body_el, anchor_el, new_el) -> None:
    if anchor_el is not None and anchor_el.getparent() is body_el:
        anchor_el.addprevious(new_el)
        return
    sect_pr = body_el.find(qn('w:sectPr'))
    if sect_pr is not None:
        sect_pr.addprevious(new_el)
    else:
        body_el.append(new_el)


def _atomic_save_docx(doc: Document, output_path: str) -> None:
    out_abs = os.path.abspath(output_path)
    tmp_path = f"{out_abs}.tmp.{os.getpid()}"
    try:
        doc.save(tmp_path)
        os.replace(tmp_path, out_abs)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except Exception:
            pass
        raise


def _block_sig(kind: str, text: str) -> str:
    return f"{kind}::{text}"


def _patch_document_inplace(doc: Document, html_blocks: List[Dict[str, Any]]) -> None:
    body_el = doc.element.body
    rels = getattr(doc.part, 'rels', None)
    orig_blocks = _collect_body_blocks(body_el)

    orig_sigs = [_block_sig(k, txt) for k, _, txt in orig_blocks]
    html_sigs = [_block_sig('p' if b['kind'] == 'hr' else b['kind'], b.get('text', '')) for b in html_blocks]

    matcher = difflib.SequenceMatcher(None, orig_sigs, html_sigs, autojunk=False)
    opcodes = matcher.get_opcodes()

    def make_new_el(b):
        if b['kind'] == 'tbl':
            return _create_new_tbl_element(doc, b)
        return _create_new_p_element(b)

    for tag, i1, i2, j1, j2 in opcodes:
        if tag == 'equal':
            for offset in range(i2 - i1):
                o_kind, o_el, _ = orig_blocks[i1 + offset]
                h_blk = html_blocks[j1 + offset]
                h_kind = 'p' if h_blk['kind'] == 'hr' else h_blk['kind']
                if o_kind == 'p' and h_kind == 'p':
                    runs = h_blk.get('runs') or []
                    if h_blk.get('dirty') or _paragraph_formatting_changed(o_el, runs):
                        _patch_paragraph_inplace(o_el, runs, prefix=h_blk.get('prefix') or '', rels=rels)
                elif o_kind == 'tbl' and h_kind == 'tbl':
                    rows = h_blk.get('rows') or []
                    if h_blk.get('dirty') or _table_has_formatting_changes(o_el, rows):
                        _patch_table_inplace(o_el, rows, rels=rels)
            continue

        anchor_el = orig_blocks[i2][1] if i2 < len(orig_blocks) else None

        if tag == 'delete':
            for idx in range(i1, i2):
                el = orig_blocks[idx][1]
                if el.getparent() is body_el and el.tag != qn('w:sectPr'):
                    body_el.remove(el)
            continue

        if tag == 'insert':
            for j in range(j1, j2):
                _insert_before_anchor(body_el, anchor_el, make_new_el(html_blocks[j]))
            continue

        if tag == 'replace':
            orig_slice = orig_blocks[i1:i2]
            html_slice = html_blocks[j1:j2]
            common = min(len(orig_slice), len(html_slice))
            for k in range(common):
                o_kind, o_el, _ = orig_slice[k]
                h_blk = html_slice[k]
                h_kind = 'p' if h_blk['kind'] == 'hr' else h_blk['kind']
                if o_kind == 'p' and h_kind == 'p':
                    _patch_paragraph_inplace(o_el, h_blk.get('runs') or [], prefix=h_blk.get('prefix') or '', rels=rels)
                elif o_kind == 'tbl' and h_kind == 'tbl':
                    _patch_table_inplace(o_el, h_blk.get('rows') or [], rels=rels)
                else:
                    _insert_before_anchor(body_el, o_el, make_new_el(h_blk))
                    if o_el.getparent() is body_el and o_el.tag != qn('w:sectPr'):
                        body_el.remove(o_el)

            if len(html_slice) > common:
                ins_anchor = orig_slice[common - 1][1].getnext() if common > 0 else anchor_el
                for h_blk in html_slice[common:]:
                    _insert_before_anchor(body_el, ins_anchor, make_new_el(h_blk))
            elif len(orig_slice) > common:
                for _, o_el, _ in orig_slice[common:]:
                    if o_el.getparent() is body_el and o_el.tag != qn('w:sectPr'):
                        body_el.remove(o_el)


def _table_has_formatting_changes(tbl_el, html_rows: List[List[Dict[str, Any]]]) -> bool:
    tr_els = [c for c in tbl_el if c.tag == qn('w:tr')]
    if len(tr_els) != len(html_rows):
        return True
    for r_idx, tr_el in enumerate(tr_els):
        tc_els = [c for c in tr_el if c.tag == qn('w:tc') and not _is_vmerge_continuation(c)]
        h_cells = html_rows[r_idx]
        for c_idx in range(min(len(tc_els), len(h_cells))):
            h_cell = h_cells[c_idx]
            if h_cell.get('dirty'):
                return True
            p_els = [p for p in tc_els[c_idx] if p.tag == qn('w:p')]
            h_paras = h_cell.get('paras') or []
            for p_i in range(min(len(p_els), len(h_paras))):
                if _paragraph_formatting_changed(p_els[p_i], h_paras[p_i].get('runs') or []):
                    return True
    return False


_VOLATILE_XML_ATTRS = frozenset({
    'rsidR', 'rsidRPr', 'rsidP', 'rsidRDefault', 'rsidTr', 'rsidSect',
    'rsidDel', 'rsidRDefault', 'paraId', 'textId'
})


def _canonical_block_xml(el) -> str:
    clone = copy.deepcopy(el)
    to_remove = []
    for node in clone.iter():
        if node.tag == qn('w:proofErr'):
            to_remove.append(node)
            continue
        for attr_key in list(node.attrib.keys()):
            local_name = attr_key.rsplit('}', 1)[-1]
            if local_name in _VOLATILE_XML_ATTRS:
                del node.attrib[attr_key]
    for node in to_remove:
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)
    return etree.tostring(clone, encoding='unicode')


def _diff_blocks_refined(
    base_blocks: List[Tuple[str, Any, str]],
    base_xml: List[str],
    other_blocks: List[Tuple[str, Any, str]],
    other_xml: List[str],
) -> List[Tuple[str, int, int, int, int]]:
    """Restituisce opcode (tag, b1, b2, x1, x2) rilevando anche modifiche di sola formattazione."""
    b_sigs = [_block_sig(k, txt) for k, _, txt in base_blocks]
    x_sigs = [_block_sig(k, txt) for k, _, txt in other_blocks]
    matcher = difflib.SequenceMatcher(None, b_sigs, x_sigs, autojunk=False)
    refined: List[Tuple[str, int, int, int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            if tag == 'replace' and (i2 - i1) == (j2 - j1) and (i2 - i1) > 1:
                for offset in range(i2 - i1):
                    bi = i1 + offset
                    xi = j1 + offset
                    if base_xml[bi] != other_xml[xi]:
                        refined.append(('replace', bi, bi + 1, xi, xi + 1))
            else:
                refined.append((tag, i1, i2, j1, j2))
            continue
        for offset in range(i2 - i1):
            bi = i1 + offset
            xi = j1 + offset
            if base_xml[bi] != other_xml[xi]:
                refined.append(('replace', bi, bi + 1, xi, xi + 1))
    return refined


def _merge_table_3way(b_tbl, o_tbl, t_tbl) -> Tuple[int, int]:
    """Merge cell-by-cell tra 3 tabelle. Restituisce (ours_preserved, conflicts)."""
    ours_preserved = 0
    conflicts = 0
    b_rows = [c for c in b_tbl if c.tag == qn('w:tr')]
    o_rows = [c for c in o_tbl if c.tag == qn('w:tr')]
    t_rows = [c for c in t_tbl if c.tag == qn('w:tr')]

    common_rows = min(len(b_rows), len(o_rows), len(t_rows))
    for r_idx in range(common_rows):
        b_tcs = [c for c in b_rows[r_idx] if c.tag == qn('w:tc')]
        o_tcs = [c for c in o_rows[r_idx] if c.tag == qn('w:tc')]
        t_tcs = [c for c in t_rows[r_idx] if c.tag == qn('w:tc')]
        common_cols = min(len(b_tcs), len(o_tcs), len(t_tcs))
        for c_idx in range(common_cols):
            b_cx = _canonical_block_xml(b_tcs[c_idx])
            o_cx = _canonical_block_xml(o_tcs[c_idx])
            t_cx = _canonical_block_xml(t_tcs[c_idx])
            if o_cx == b_cx:
                continue
            if o_cx == t_cx:
                continue
            if t_cx == b_cx:
                # Solo utente (ours) ha cambiato questa cella: preserva i <w:p> di ours
                t_tc = t_tcs[c_idx]
                for old_p in [p for p in list(t_tc) if p.tag == qn('w:p')]:
                    t_tc.remove(old_p)
                for new_p in [p for p in o_tcs[c_idx] if p.tag == qn('w:p')]:
                    t_tc.append(copy.deepcopy(new_p))
                ours_preserved += 1
            else:
                conflicts += 1

    # Gestione righe aggiunte/rimosse solo da uno dei due lati
    if len(t_rows) == len(b_rows) and len(o_rows) != len(b_rows):
        if len(o_rows) > len(b_rows):
            for extra_tr in o_rows[len(b_rows):]:
                t_tbl.append(copy.deepcopy(extra_tr))
                ours_preserved += 1
        else:
            for rem_tr in t_rows[len(o_rows):]:
                if rem_tr.getparent() is t_tbl:
                    t_tbl.remove(rem_tr)
                    ours_preserved += 1

    return ours_preserved, conflicts


def _map_base_boundary(
    base_idx: int,
    ops: List[Tuple[str, int, int, int, int]],
    other_len: int,
    include_insert_at_boundary: bool,
) -> int:
    delta = 0
    for _, b1, b2, x1, x2 in ops:
        if b1 == b2:  # pure insert at gap b1
            if b1 < base_idx or (include_insert_at_boundary and b1 == base_idx):
                delta += (x2 - x1)
            elif b1 > base_idx:
                break
        else:  # delete or replace on [b1, b2)
            if b2 <= base_idx:
                delta += (x2 - x1) - (b2 - b1)
            elif b1 < base_idx < b2:
                return max(0, min(other_len, x2 if include_insert_at_boundary else x1))
            else:
                break
    return max(0, min(other_len, base_idx + delta))


def _slice_for_base_range(
    b_start: int,
    b_end: int,
    ops: List[Tuple[str, int, int, int, int]],
    other_blocks: List[Tuple[str, Any, str]],
) -> List[Any]:
    """Estrae gli elementi di `other` corrispondenti all'intervallo base [b_start, b_end) o al gap puro (k, k)."""
    if b_start == b_end:
        x_start = _map_base_boundary(b_start, ops, len(other_blocks), include_insert_at_boundary=False)
        x_end = _map_base_boundary(b_end, ops, len(other_blocks), include_insert_at_boundary=True)
    else:
        x_start = _map_base_boundary(b_start, ops, len(other_blocks), include_insert_at_boundary=True)
        x_end = _map_base_boundary(b_end, ops, len(other_blocks), include_insert_at_boundary=False)
    return [other_blocks[k][1] for k in range(max(0, x_start), min(len(other_blocks), x_end))]


def merge_docx_3way(base_path: str, ours_path: str, theirs_path: str, output_path: str) -> Dict[str, Any]:
    """
    Merge OOXML a 3 vie (block-level + table cell-level):
    - base: snapshot comune iniziale
    - ours: modifiche utente da preservare
    - theirs: modifiche agente (host XML per stili/relazioni/immagini)
    """
    base_doc = Document(base_path)
    ours_doc = Document(ours_path)
    theirs_doc = Document(theirs_path)

    b_blocks = _collect_body_blocks(base_doc.element.body)
    o_blocks = _collect_body_blocks(ours_doc.element.body)
    t_blocks = _collect_body_blocks(theirs_doc.element.body)

    b_xml = [_canonical_block_xml(el) for _, el, _ in b_blocks]
    o_xml = [_canonical_block_xml(el) for _, el, _ in o_blocks]
    t_xml = [_canonical_block_xml(el) for _, el, _ in t_blocks]

    o_ops = _diff_blocks_refined(b_blocks, b_xml, o_blocks, o_xml)
    t_ops = _diff_blocks_refined(b_blocks, b_xml, t_blocks, t_xml)

    # Costruisci gli intervalli di conflitto/cambio non sovrapposti unendo gli intervalli base di O e T
    all_intervals: List[Tuple[int, int, str]] = []
    for _, b1, b2, _, _ in o_ops:
        all_intervals.append((b1, b2, 'o'))
    for _, b1, b2, _, _ in t_ops:
        all_intervals.append((b1, b2, 't'))
    all_intervals.sort(key=lambda it: (it[0], it[1], 0 if it[2] == 'o' else 1))

    # Raggruppa intervalli sovrapposti (inclusi insert nello stesso gap)
    regions: List[Tuple[int, int, bool, bool]] = []
    for b1, b2, side in all_intervals:
        if not regions:
            regions.append((b1, b2, side == 'o', side == 't'))
            continue
        prev_b1, prev_b2, prev_o, prev_t = regions[-1]
        overlaps = (b1 < prev_b2) or (b1 == b2 and prev_b1 == prev_b2 and b1 == prev_b1)
        if overlaps:
            regions[-1] = (prev_b1, max(prev_b2, b2), prev_o or (side == 'o'), prev_t or (side == 't'))
        else:
            regions.append((b1, b2, side == 'o', side == 't'))

    ours_preserved = 0
    theirs_applied = 0
    conflicts = 0
    merged_elements: List[Any] = []

    cursor_b = 0
    for r_b1, r_b2, has_o, has_t in regions:
        if cursor_b < r_b1:
            unchanged = _slice_for_base_range(cursor_b, r_b1, t_ops, t_blocks)
            for el in unchanged:
                merged_elements.append(copy.deepcopy(el))

        if has_o and not has_t:
            o_slice = _slice_for_base_range(r_b1, r_b2, o_ops, o_blocks)
            for el in o_slice:
                merged_elements.append(copy.deepcopy(el))
            ours_preserved += 1
        elif has_t and not has_o:
            t_slice = _slice_for_base_range(r_b1, r_b2, t_ops, t_blocks)
            for el in t_slice:
                merged_elements.append(copy.deepcopy(el))
            theirs_applied += 1
        else:
            o_slice = _slice_for_base_range(r_b1, r_b2, o_ops, o_blocks)
            t_slice = _slice_for_base_range(r_b1, r_b2, t_ops, t_blocks)
            o_cxml = [_canonical_block_xml(el) for el in o_slice]
            t_cxml = [_canonical_block_xml(el) for el in t_slice]

            if o_cxml == t_cxml:
                for el in t_slice:
                    merged_elements.append(copy.deepcopy(el))
            elif r_b1 == r_b2:
                # Entrambi hanno inserito nello stesso punto: preserva entrambi senza perdere testo
                for el in o_slice:
                    merged_elements.append(copy.deepcopy(el))
                for el in t_slice:
                    merged_elements.append(copy.deepcopy(el))
                ours_preserved += len(o_slice)
                theirs_applied += len(t_slice)
            elif (
                (r_b2 - r_b1) == 1
                and b_blocks[r_b1][0] == 'tbl'
                and len(o_slice) == 1 and o_slice[0].tag == qn('w:tbl')
                and len(t_slice) == 1 and t_slice[0].tag == qn('w:tbl')
            ):
                t_tbl_copy = copy.deepcopy(t_slice[0])
                p_cnt, c_cnt = _merge_table_3way(b_blocks[r_b1][1], o_slice[0], t_tbl_copy)
                merged_elements.append(t_tbl_copy)
                ours_preserved += p_cnt
                theirs_applied += 1
                conflicts += c_cnt
            else:
                # Conflitto reale sullo stesso paragrafo: vince theirs (modifica richiesta all'agente)
                for el in t_slice:
                    merged_elements.append(copy.deepcopy(el))
                theirs_applied += 1
                conflicts += 1

        cursor_b = max(cursor_b, r_b2)

    if cursor_b < len(b_blocks):
        tail = _slice_for_base_range(cursor_b, len(b_blocks), t_ops, t_blocks)
        for el in tail:
            merged_elements.append(copy.deepcopy(el))

    body_el = theirs_doc.element.body
    sect_pr = body_el.find(qn('w:sectPr'))
    for child in list(body_el):
        if child.tag in (qn('w:p'), qn('w:tbl')):
            body_el.remove(child)
    for el in merged_elements:
        if sect_pr is not None:
            sect_pr.addprevious(el)
        else:
            body_el.append(el)

    _atomic_save_docx(theirs_doc, output_path)
    return {
        "success": True,
        "saved_to": os.path.abspath(output_path),
        "merged": True,
        "ours_blocks_preserved": ours_preserved,
        "theirs_blocks_applied": theirs_applied,
        "conflicts": conflicts,
    }


def _build_fresh_document(html_blocks: List[Dict[str, Any]]) -> Document:
    doc = Document()
    for sec in doc.sections:
        if not sec.page_width:
            sec.page_width = Inches(8.27)
            sec.page_height = Inches(11.69)
        if not sec.left_margin:
            sec.left_margin = Inches(1.0)
            sec.right_margin = Inches(1.0)
            sec.top_margin = Inches(1.0)
            sec.bottom_margin = Inches(1.0)
    body_el = doc.element.body
    sect_pr = body_el.find(qn('w:sectPr'))
    for b in html_blocks:
        el = _create_new_tbl_element(doc, b) if b['kind'] == 'tbl' else _create_new_p_element(b)
        if sect_pr is not None:
            sect_pr.addprevious(el)
        else:
            body_el.append(el)
    return doc


def convert_html_to_docx(html_content: str, output_path: str, base_docx: str = None) -> str:
    """Converte l'albero HTML in un file .docx preservando stili/XML se `base_docx` esiste."""
    html_blocks = extract_html_blocks(html_content)

    # BLOCCO DI SICUREZZA SALVA-VITA:
    if len(html_blocks) == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA: Nessun elemento estratto dall'HTML. "
            "Salvataggio abortito per prevenire la corruzione del file .docx."
        )

    if base_docx and os.path.exists(base_docx):
        doc = Document(base_docx)
        _patch_document_inplace(doc, html_blocks)
    else:
        doc = _build_fresh_document(html_blocks)

    _atomic_save_docx(doc, output_path)
    return output_path


def main():
    parser = argparse.ArgumentParser(description="Universal DOCX Engine")
    parser.add_argument("--html-file", help="File HTML da convertire")
    parser.add_argument("--html-string", help="Stringa HTML da convertire")
    parser.add_argument("--merge-base", help="Documento base comune per merge 3-vie")
    parser.add_argument("--merge-ours", help="Documento ours (modifiche utente) per merge 3-vie")
    parser.add_argument("--merge-theirs", help="Documento theirs (modifiche agente) per merge 3-vie")
    parser.add_argument("--out", required=True, help="Percorso del file .docx di output")
    parser.add_argument("--base-docx", help="Documento .docx originale di riferimento per patch in-place")

    args = parser.parse_args()

    if args.merge_base or args.merge_ours or args.merge_theirs:
        if not (args.merge_base and args.merge_ours and args.merge_theirs):
            print(json.dumps({"success": False, "error": "Per il merge 3-vie servono --merge-base, --merge-ours e --merge-theirs"}))
            sys.exit(1)
        try:
            res = merge_docx_3way(args.merge_base, args.merge_ours, args.merge_theirs, args.out)
            print(json.dumps(res))
        except Exception as e:
            print(json.dumps({"success": False, "error": str(e)}))
            sys.exit(1)
        return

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
