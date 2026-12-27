#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
universal_xlsx_engine.py - Motore Universale di Ispezione, Lettura e Salvataggio XLSX / CSV
Supporta:
- Modalità 'read' / 'inspect': Legge file .xlsx (o .csv) e restituisce JSON completo con fogli, celle, valori calcolati, formule, stili e larghezza colonne.
- Modalità 'save': Aggiorna chirurgicamente file .xlsx preservando stili e metadati esistenti.
- Blocco di sicurezza salva-vita: impedisce la sovrascrittura se il payload contiene 0 fogli o 0 celle.
- Formule Excel (=SUM, =AVERAGE, moltiplicazioni, ecc.)
"""

import sys
import os
import re
import json
import csv
import argparse
from datetime import datetime, date
from typing import Optional, Dict, Any, List

if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

import openpyxl
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side, numbers
from openpyxl.styles.colors import COLOR_INDEX
from copy import copy as copy_style
from openpyxl.utils import get_column_letter, column_index_from_string
import xml.etree.ElementTree as ET
import shutil

# Palette Office Theme di default (indici 0..9: lt1, dk1, lt2, dk2, accent1..6)
DEFAULT_THEME_COLORS = [
    "FFFFFF",  # 0: lt1 (background1)
    "000000",  # 1: dk1 (text1)
    "E7E6E6",  # 2: lt2 (background2)
    "44546A",  # 3: dk2 (text2)
    "4472C4",  # 4: accent1
    "ED7D31",  # 5: accent2
    "A5A5A5",  # 6: accent3
    "FFC000",  # 7: accent4
    "5B9BD5",  # 8: accent5
    "70AD47",  # 9: accent6
]


def extract_theme_palette(wb) -> List[str]:
    """Estrae la palette colori del tema dal workbook XML se presente, altrimenti usa il fallback Office."""
    palette = list(DEFAULT_THEME_COLORS)
    try:
        loaded_theme = getattr(wb, 'loaded_theme', None)
        if loaded_theme:
            root = ET.fromstring(loaded_theme)
            ns = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
            clr_scheme = root.find('.//a:clrScheme', ns)
            if clr_scheme is not None:
                # Ordine standard Excel theme indices: lt1, dk1, lt2, dk2, accent1..6
                tags = ['lt1', 'dk1', 'lt2', 'dk2', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6']
                for idx, tag in enumerate(tags):
                    el = clr_scheme.find(f'a:{tag}', ns)
                    if el is not None:
                        srgb = el.find('a:srgbClr', ns)
                        sys_clr = el.find('a:sysClr', ns)
                        if srgb is not None and 'val' in srgb.attrib:
                            palette[idx] = srgb.attrib['val'].upper()
                        elif sys_clr is not None and 'lastClr' in sys_clr.attrib:
                            palette[idx] = sys_clr.attrib['lastClr'].upper()
    except Exception:
        pass
    return palette


def apply_tint(hex_rgb: str, tint: float) -> str:
    """Applica il fattore tint (-1.0 .. +1.0) di Excel a un colore RRGGBB."""
    if not tint or abs(tint) < 1e-6:
        return hex_rgb
    try:
        r = int(hex_rgb[0:2], 16)
        g = int(hex_rgb[2:4], 16)
        b = int(hex_rgb[4:6], 16)
        if tint < 0:
            factor = 1.0 + tint
            r = int(round(r * factor))
            g = int(round(g * factor))
            b = int(round(b * factor))
        else:
            r = int(round(r * (1.0 - tint) + 255.0 * tint))
            g = int(round(g * (1.0 - tint) + 255.0 * tint))
            b = int(round(b * (1.0 - tint) + 255.0 * tint))
        r = max(0, min(255, r))
        g = max(0, min(255, g))
        b = max(0, min(255, b))
        return f"{r:02X}{g:02X}{b:02X}"
    except Exception:
        return hex_rgb


def extract_hex_color(color_obj, theme_palette: Optional[List[str]] = None) -> Optional[str]:
    """Estrae una stringa esadecimale RRGGBB pulita da un oggetto Color di openpyxl (RGB, Theme, Indexed)."""
    if not color_obj:
        return None
    try:
        c_type = getattr(color_obj, 'type', None)
        if c_type == 'auto':
            return None

        # 1. RGB diretto
        rgb = getattr(color_obj, 'rgb', None)
        if rgb and isinstance(rgb, str):
            clean = rgb.strip().upper()
            if clean == '00000000' and c_type != 'rgb':
                pass
            elif len(clean) == 8:
                return clean[2:]
            elif len(clean) == 6:
                return clean

        # 2. Theme color + tint
        if c_type == 'theme':
            theme_idx = getattr(color_obj, 'theme', None)
            if theme_idx is not None and isinstance(theme_idx, int):
                pal = theme_palette or DEFAULT_THEME_COLORS
                if 0 <= theme_idx < len(pal):
                    base_hex = pal[theme_idx]
                    tint = getattr(color_obj, 'tint', 0.0) or 0.0
                    return apply_tint(base_hex, float(tint))

        # 3. Indexed color
        if c_type == 'indexed':
            idx = getattr(color_obj, 'indexed', None)
            if idx is not None and isinstance(idx, int):
                if 0 <= idx < len(COLOR_INDEX):
                    val = COLOR_INDEX[idx]
                    if val and len(val) == 8:
                        return val[2:].upper()
                elif idx == 64:
                    return "000000"
    except Exception:
        pass
    return None


def extract_borders(cell, theme_palette: Optional[List[str]] = None) -> Optional[Dict[str, Dict[str, str]]]:
    """Estrae i bordi (top, right, bottom, left) di una cella."""
    if not cell or not cell.border:
        return None
    borders: Dict[str, Dict[str, str]] = {}
    for side_name in ('top', 'right', 'bottom', 'left'):
        side = getattr(cell.border, side_name, None)
        if side and side.style and side.style != 'none':
            col = extract_hex_color(side.color, theme_palette) or "000000"
            borders[side_name] = {
                "style": str(side.style),
                "color": col
            }
    return borders if borders else None


def detect_csv_format(file_path: str) -> Dict[str, Any]:
    """Rileva formato, delimitatore, encoding ed eventuale corruzione ZIP/XLSX di un file CSV."""
    try:
        with open(file_path, 'rb') as bf:
            raw_head = bf.read(4096)
    except Exception:
        return {"is_zip": False, "delimiter": ",", "encoding": "utf-8", "has_bom": False}

    if raw_head.startswith(b'PK\x03\x04'):
        return {"is_zip": True, "delimiter": ",", "encoding": "utf-8", "has_bom": False}

    has_bom = raw_head.startswith(b'\xef\xbb\xbf')
    encodings = ['utf-8-sig', 'utf-8', 'cp1252', 'latin-1']
    sample = ""
    detected_enc = 'utf-8'

    for enc in encodings:
        try:
            with open(file_path, 'r', encoding=enc, newline='') as f:
                sample = f.read(4096)
            detected_enc = enc
            break
        except Exception:
            continue

    semi_count = sample.count(';')
    comma_count = sample.count(',')
    tab_count = sample.count('\t')

    if semi_count > comma_count and semi_count >= tab_count:
        delimiter = ';'
    elif tab_count > comma_count and tab_count > semi_count:
        delimiter = '\t'
    else:
        delimiter = ','

    return {
        "is_zip": False,
        "delimiter": delimiter,
        "encoding": "utf-8-sig" if has_bom else detected_enc,
        "has_bom": has_bom
    }


def read_csv_file(file_path: str, display_path: Optional[str] = None) -> Dict[str, Any]:
    """Legge un file CSV e lo restituisce nella struttura standard a foglio singolo."""
    fmt = detect_csv_format(file_path)
    if fmt.get("is_zip"):
        raise ValueError(
            f"Il file .csv contiene dati binari ZIP/XLSX anziché testo CSV: {file_path}"
        )

    delimiter = fmt.get("delimiter", ",")
    has_bom = bool(fmt.get("has_bom", False))
    rows = []
    # Rilevamento encoding (utf-8-sig prima di utf-8 per rimuovere eventuale BOM)
    encodings = ['utf-8-sig', 'utf-8', 'cp1252', 'latin-1']
    read_success = False
    detected_enc = 'utf-8'
    for enc in encodings:
        try:
            with open(file_path, 'r', encoding=enc, newline='') as f:
                reader = csv.reader(f, delimiter=delimiter)
                rows = list(reader)
                detected_enc = enc
                read_success = True
                break
        except Exception:
            continue

    if not read_success:
        raise ValueError(f"Impossibile leggere il file CSV con gli encoding supportati: {file_path}")

    sheet_name = os.path.splitext(os.path.basename(file_path))[0] or "CSV Data"
    max_row = len(rows)
    max_col = max((len(r) for r in rows), default=0)

    cells = {}
    col_widths = {}

    for r_idx, row in enumerate(rows, start=1):
        for c_idx, val in enumerate(row, start=1):
            col_letter = get_column_letter(c_idx)
            coord = f"{col_letter}{r_idx}"
            raw_val = val.strip()

            if not raw_val:
                continue

            # Determinazione tipo
            cell_type = 's'
            parsed_val = raw_val
            align = 'left'

            # Controllo se numerico
            try:
                if '.' in raw_val:
                    parsed_val = float(raw_val)
                    cell_type = 'n'
                    align = 'right'
                else:
                    parsed_val = int(raw_val)
                    cell_type = 'n'
                    align = 'right'
            except ValueError:
                # Controllo eventuale virgola decimale italiana
                if re.match(r'^-?\d+,\d+$', raw_val):
                    try:
                        parsed_val = float(raw_val.replace(',', '.'))
                        cell_type = 'n'
                        align = 'right'
                    except ValueError:
                        pass

            cells[coord] = {
                "v": parsed_val,
                "t": cell_type,
                "bold": (r_idx == 1),
                "italic": False,
                "align": align
            }

            # Stima larghezza colonna
            val_len = len(raw_val)
            col_widths[col_letter] = max(col_widths.get(col_letter, 10), min(val_len + 4, 40))

    resolved_filepath = (display_path or file_path).replace("\\", "/")
    return {
        "success": True,
        "filename": os.path.basename(file_path),
        "filepath": resolved_filepath,
        "csv_delimiter": delimiter,
        "csv_encoding": "utf-8-sig" if has_bom else detected_enc,
        "sheets": [
            {
                "name": sheet_name,
                "max_row": max(max_row, 1),
                "max_col": max(max_col, 1),
                "cells": cells,
                "col_widths": col_widths
            }
        ]
    }


def _split_top_level_args(args_str: str) -> List[str]:
    """Divide gli argomenti di una funzione Excel rispettando parentesi e virgolette."""
    args: List[str] = []
    cur: List[str] = []
    depth = 0
    in_quotes = False
    for ch in args_str:
        if ch == '"':
            in_quotes = not in_quotes
            cur.append(ch)
        elif not in_quotes:
            if ch == '(':
                depth += 1
                cur.append(ch)
            elif ch == ')':
                depth -= 1
                cur.append(ch)
            elif ch in (',', ';') and depth == 0:
                args.append(''.join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    if cur or args:
        args.append(''.join(cur).strip())
    return args


def evaluate_formula_fallback(formula_str: str, ws, ws_vals=None, cache: Optional[Dict[str, Any]] = None, visited: Optional[set] = None) -> Any:
    """Valutatore fallback per formule Excel comuni quando wb_vals (data_only=True) non ha valori cached."""
    if cache is None:
        cache = {}
    if visited is None:
        visited = set()

    expr = formula_str.strip()
    if expr.startswith('='):
        expr = expr[1:].strip()

    def get_cell_val(coord: str) -> Any:
        c_up = coord.upper().replace('$', '')
        if c_up in cache:
            return cache[c_up]
        if c_up in visited:
            return 0
        visited.add(c_up)
        raw = None
        if ws_vals:
            try:
                raw = ws_vals[c_up].value
            except Exception:
                raw = None
        if raw is None:
            raw = ws[c_up].value
        if isinstance(raw, str) and raw.startswith('='):
            res = evaluate_formula_fallback(raw, ws, ws_vals, cache, visited)
            cache[c_up] = res
            visited.discard(c_up)
            return res
        visited.discard(c_up)
        cache[c_up] = raw
        return raw

    def get_range_nums(range_str: str) -> List[float]:
        nums: List[float] = []
        parts = range_str.replace('$', '').split(':')
        if len(parts) == 2:
            m1 = re.match(r'^([A-Z]+)(\d+)$', parts[0].strip().upper())
            m2 = re.match(r'^([A-Z]+)(\d+)$', parts[1].strip().upper())
            if m1 and m2:
                c1, r1 = column_index_from_string(m1.group(1)), int(m1.group(2))
                c2, r2 = column_index_from_string(m2.group(1)), int(m2.group(2))
                for r in range(min(r1, r2), max(r1, r2) + 1):
                    for c in range(min(c1, c2), max(c1, c2) + 1):
                        v = get_cell_val(f"{get_column_letter(c)}{r}")
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            nums.append(float(v))
        elif len(parts) == 1:
            v = get_cell_val(parts[0].strip())
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                nums.append(float(v))
        return nums

    def eval_expr(e: str) -> Any:
        e = e.strip()
        if not e:
            return 0

        # String literal
        if len(e) >= 2 and e.startswith('"') and e.endswith('"') and e.count('"') == 2:
            return e[1:-1]

        # Gestione IF / SE(...) con parentesi bilanciate
        m_if = re.match(r'^(IF|SE)\s*\((.*)\)$', e, re.IGNORECASE | re.DOTALL)
        if m_if:
            args = _split_top_level_args(m_if.group(2))
            if len(args) >= 2:
                cond_str = args[0]
                cond_val = False
                for op in ('>=', '<=', '<>', '!=', '=', '>', '<'):
                    if op in cond_str:
                        lhs, rhs = cond_str.split(op, 1)
                        lv = eval_expr(lhs)
                        rv = eval_expr(rhs)
                        try:
                            if op in ('=', '=='):
                                cond_val = (lv == rv)
                            elif op in ('<>', '!='):
                                cond_val = (lv != rv)
                            elif op == '>':
                                cond_val = (float(lv) > float(rv))
                            elif op == '<':
                                cond_val = (float(lv) < float(rv))
                            elif op == '>=':
                                cond_val = (float(lv) >= float(rv))
                            elif op == '<=':
                                cond_val = (float(lv) <= float(rv))
                        except Exception:
                            cond_val = (str(lv) == str(rv)) if op in ('=', '==') else False
                        break
                else:
                    cond_val = bool(eval_expr(cond_str))
                if cond_val:
                    return eval_expr(args[1])
                elif len(args) >= 3:
                    return eval_expr(args[2])
                return False

        # Funzioni su range / argomenti (SUM, SOMMA, AVERAGE, MEDIA, COUNT, CONTA, MIN, MAX, ABS, ROUND)
        def replace_fn(match):
            fn = match.group(1).upper()
            inner = match.group(2).strip()
            if fn in ('SUM', 'SOMMA'):
                return str(sum(get_range_nums(inner)))
            elif fn in ('AVERAGE', 'MEDIA'):
                ns = get_range_nums(inner)
                return str(sum(ns) / len(ns) if ns else 0)
            elif fn in ('COUNT', 'CONTA'):
                return str(len(get_range_nums(inner)))
            elif fn == 'MIN':
                ns = get_range_nums(inner)
                return str(min(ns) if ns else 0)
            elif fn == 'MAX':
                ns = get_range_nums(inner)
                return str(max(ns) if ns else 0)
            elif fn == 'ABS':
                val = eval_expr(inner)
                try:
                    return str(abs(float(val)))
                except Exception:
                    return '0'
            elif fn == 'ROUND':
                r_args = _split_top_level_args(inner)
                if r_args:
                    v = float(eval_expr(r_args[0]))
                    d = int(eval_expr(r_args[1])) if len(r_args) > 1 else 0
                    return str(round(v, d))
            return '0'

        prev = None
        cur_e = e
        fn_pat = re.compile(r'\b(SUM|SOMMA|AVERAGE|MEDIA|COUNT|CONTA|MIN|MAX|ABS|ROUND)\s*\(([^()]*)\)', re.IGNORECASE)
        while prev != cur_e:
            prev = cur_e
            cur_e = fn_pat.sub(replace_fn, cur_e)

        # Sostituisci riferimenti cella (fuori dalle virgolette)
        def replace_cell(m):
            val = get_cell_val(m.group(0))
            if val is None or val == "":
                return "0"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return str(val)
            return json.dumps(str(val))

        cur_e = re.sub(r'\$?[A-Z]{1,3}\$?\d+\b', replace_cell, cur_e)

        if re.match(r'^[0-9\.\+\-\*\/\(\)\s]+$', cur_e):
            try:
                res = eval(cur_e, {"__builtins__": None}, {})
                if isinstance(res, float):
                    return round(res, 6)
                return res
            except Exception:
                return None
        return None

    try:
        return eval_expr(expr)
    except Exception:
        return None


def _is_date_number_format(num_fmt: Optional[str]) -> bool:
    """Ritorna True se il formato numerico Excel rappresenta una data (escludendo valuta/percentuale/numeri)."""
    if not num_fmt or str(num_fmt).strip().lower() == 'general':
        return False
    cleaned = re.sub(r'\[[^\]]*\]', '', str(num_fmt))
    cleaned = re.sub(r'"[^"]*"', '', cleaned)
    if any(ch in cleaned for ch in ('€', '$', '£', '#', '%')):
        return False
    return bool(re.search(r'[dmyga]', cleaned, re.IGNORECASE))


def _parse_date_value(val: Any, cell_type: Optional[str] = None, num_fmt: Optional[str] = None) -> Optional[Any]:
    """
    Converte stringhe data ISO (incluso legacy T00:00:00) o italiane GG/MM/AAAA in oggetti date/datetime nativi.
    Ritorna None se il valore non è una data valida.
    """
    if isinstance(val, (datetime, date)):
        return val
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s or s.startswith('='):
        return None

    # 1. ISO date o ISO midnight (es. 2026-10-25 oppure 2026-10-25T00:00:00)
    m_iso_date = re.match(r'^(\d{4})-(\d{2})-(\d{2})(?:[T ]00:00:00(?:\.0+)?)?$', s)
    if m_iso_date:
        try:
            y, mo, d = int(m_iso_date.group(1)), int(m_iso_date.group(2)), int(m_iso_date.group(3))
            return date(y, mo, d)
        except ValueError:
            return None

    # 2. ISO datetime con orario
    m_iso_dt = re.match(r'^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$', s)
    if m_iso_dt:
        try:
            y, mo, d = int(m_iso_dt.group(1)), int(m_iso_dt.group(2)), int(m_iso_dt.group(3))
            hh, mm = int(m_iso_dt.group(4)), int(m_iso_dt.group(5))
            ss = int(m_iso_dt.group(6) or 0)
            if hh == 0 and mm == 0 and ss == 0:
                return date(y, mo, d)
            return datetime(y, mo, d, hh, mm, ss)
        except ValueError:
            return None

    # 3. Formato italiano/europeo GG/MM/AAAA (sempre) o GG-MM-AAAA / GG.MM.AAAA (se tipo d o formato data)
    m_it = re.match(r'^(\d{1,2})([/\-.])(\d{1,2})\2(\d{2}|\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$', s)
    if m_it:
        sep = m_it.group(2)
        if sep != '/' and cell_type != 'd' and not _is_date_number_format(num_fmt):
            return None
        try:
            d = int(m_it.group(1))
            mo = int(m_it.group(3))
            y = int(m_it.group(4))
            if y < 100:
                y = (2000 + y) if y < 70 else (1900 + y)
            if m_it.group(5) is not None:
                hh = int(m_it.group(5))
                mm = int(m_it.group(6))
                ss = int(m_it.group(7) or 0)
                if hh == 0 and mm == 0 and ss == 0:
                    return date(y, mo, d)
                return datetime(y, mo, d, hh, mm, ss)
            return date(y, mo, d)
        except ValueError:
            return None

    return None


def read_xlsx_file(file_path: str, display_path: Optional[str] = None) -> Dict[str, Any]:
    """Legge un file .xlsx e restituisce JSON completo con fogli, celle, formule, merge, bordi, altezze e stili."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File non trovato: {file_path}")

    # 1. Carica il workbook completo (con formule)
    wb = load_workbook(file_path, data_only=False)
    theme_palette = extract_theme_palette(wb)

    # 2. Carica in sola lettura con data_only=True per estrarre valori pre-calcolati da Excel
    wb_vals = None
    try:
        wb_vals = load_workbook(file_path, data_only=True, read_only=True)
    except Exception:
        wb_vals = None

    sheets_data = []

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        ws_vals = None
        if wb_vals and sheet_name in wb_vals.sheetnames:
            try:
                ws_vals = wb_vals[sheet_name]
            except Exception:
                ws_vals = None

        max_row = ws.max_row or 1
        max_col = ws.max_column or 1

        # Estrazione celle unite (merged_cells)
        merged_ranges_list = []
        merged_top_left: Dict[tuple, Dict[str, int]] = {}
        merged_hidden_coords: set = set()
        merged_outer_bounds: Dict[tuple, tuple] = {}

        for rng in ws.merged_cells.ranges:
            colspan = rng.max_col - rng.min_col + 1
            rowspan = rng.max_row - rng.min_row + 1
            merged_ranges_list.append({
                "range": str(rng),
                "start_row": rng.min_row,
                "start_col": rng.min_col,
                "end_row": rng.max_row,
                "end_col": rng.max_col,
                "colspan": colspan,
                "rowspan": rowspan
            })
            merged_top_left[(rng.min_row, rng.min_col)] = {"colspan": colspan, "rowspan": rowspan}
            merged_outer_bounds[(rng.min_row, rng.min_col)] = (rng.max_row, rng.max_col)
            for mr in range(rng.min_row, rng.max_row + 1):
                for mc in range(rng.min_col, rng.max_col + 1):
                    if (mr, mc) != (rng.min_row, rng.min_col):
                        merged_hidden_coords.add((mr, mc))

        cells = {}
        formula_cache: Dict[str, Any] = {}

        for r in range(1, max_row + 1):
            for c in range(1, max_col + 1):
                cell = ws.cell(row=r, column=c)
                coord = cell.coordinate
                val = cell.value

                is_merged_tl = (r, c) in merged_top_left
                is_merged_hidden = (r, c) in merged_hidden_coords

                # Recupera eventuale valore precalcolato per formule
                calc_val = None
                if ws_vals:
                    try:
                        calc_val = ws_vals.cell(row=r, column=c).value
                    except Exception:
                        calc_val = None

                # Bordi e stili
                borders = extract_borders(cell, theme_palette)

                # Se cella unita top-left, eredita eventuali bordi esterni dalle celle di bordo del merge
                if is_merged_tl:
                    end_r, end_c = merged_outer_bounds[(r, c)]
                    if borders is None:
                        borders = {}
                    if 'right' not in borders and end_c != c:
                        rb = extract_borders(ws.cell(row=r, column=end_c), theme_palette)
                        if rb and 'right' in rb:
                            borders['right'] = rb['right']
                    if 'bottom' not in borders and end_r != r:
                        bb = extract_borders(ws.cell(row=end_r, column=c), theme_palette)
                        if bb and 'bottom' in bb:
                            borders['bottom'] = bb['bottom']
                    if not borders:
                        borders = None

                has_font = bool(cell.font and (cell.font.bold or cell.font.italic or cell.font.underline or cell.font.strike or cell.font.color))
                has_fill = bool(cell.fill and cell.fill.fill_type and cell.fill.fill_type != 'none')
                has_align = bool(cell.alignment and (cell.alignment.horizontal or cell.alignment.vertical or cell.alignment.wrap_text))

                if val is None and calc_val is None and not has_fill and not has_font and not borders and not has_align and not is_merged_tl and not is_merged_hidden:
                    continue

                formula = None
                display_val = val

                if val is not None and str(val).startswith('='):
                    formula = str(val)
                    if calc_val is not None:
                        display_val = calc_val
                    else:
                        eval_res = evaluate_formula_fallback(formula, ws, ws_vals, formula_cache)
                        display_val = eval_res if eval_res is not None else formula
                elif val is None and calc_val is not None:
                    display_val = calc_val

                # Tipo dato 't': s=string, n=number, b=boolean, d=date
                t = 's'
                if isinstance(display_val, bool):
                    t = 'b'
                elif isinstance(display_val, (int, float)):
                    t = 'n'
                elif isinstance(display_val, datetime):
                    t = 'd'
                    if (display_val.hour == 0 and display_val.minute == 0 and
                            display_val.second == 0 and display_val.microsecond == 0):
                        display_val = display_val.strftime('%Y-%m-%d')
                    else:
                        display_val = display_val.strftime('%Y-%m-%d %H:%M:%S')
                elif isinstance(display_val, date):
                    t = 'd'
                    display_val = display_val.strftime('%Y-%m-%d')
                elif hasattr(display_val, 'isoformat'):
                    t = 'd'
                    display_val = display_val.isoformat()
                elif display_val is not None:
                    t = 's'
                    s_val = str(display_val)
                    # Auto-riparazione legacy in lettura: stringhe 'YYYY-MM-DDT00:00:00' salvate come testo
                    if re.match(r'^(\d{4})-(\d{2})-(\d{2})T00:00:00(?:\.0+)?$', s_val.strip()):
                        parsed_legacy = _parse_date_value(s_val, cell_type='d')
                        if parsed_legacy is not None:
                            t = 'd'
                            display_val = parsed_legacy.strftime('%Y-%m-%d')
                        else:
                            display_val = s_val
                    else:
                        display_val = s_val
                else:
                    display_val = ""

                # Stili tipografici
                bold = False
                italic = False
                underline = False
                strike = False
                font_name = None
                font_size = None
                color = None
                if cell.font:
                    bold = bool(cell.font.bold)
                    italic = bool(cell.font.italic)
                    underline = bool(cell.font.underline and cell.font.underline != 'none')
                    strike = bool(cell.font.strike)
                    if cell.font.name:
                        font_name = str(cell.font.name)
                    if cell.font.size:
                        font_size = float(cell.font.size)
                    color = extract_hex_color(cell.font.color, theme_palette)

                bg = None
                if cell.fill and cell.fill.fill_type and cell.fill.fill_type != 'none':
                    bg = extract_hex_color(cell.fill.fgColor, theme_palette) or extract_hex_color(cell.fill.start_color, theme_palette)

                align = "left"
                if cell.alignment and cell.alignment.horizontal in ["left", "center", "right", "justify"]:
                    align = cell.alignment.horizontal
                elif t == 'n':
                    align = "right"

                vertical = None
                if cell.alignment and cell.alignment.vertical in ["top", "center", "bottom"]:
                    vertical = cell.alignment.vertical

                wrap_text = bool(cell.alignment and cell.alignment.wrap_text)

                num_format = None
                if cell.number_format and cell.number_format != 'General':
                    num_format = str(cell.number_format)

                cell_dict: Dict[str, Any] = {
                    "v": display_val,
                    "t": t,
                    "bold": bold,
                    "italic": italic,
                    "align": align
                }
                if underline:
                    cell_dict["underline"] = True
                if strike:
                    cell_dict["strike"] = True
                if font_name:
                    cell_dict["font_name"] = font_name
                if font_size:
                    cell_dict["font_size"] = font_size
                if vertical:
                    cell_dict["vertical"] = vertical
                if wrap_text:
                    cell_dict["wrap_text"] = True
                if formula:
                    cell_dict["f"] = formula
                if color:
                    cell_dict["color"] = color
                if bg:
                    cell_dict["bg"] = bg
                if num_format:
                    cell_dict["num_format"] = num_format
                if borders:
                    cell_dict["borders"] = borders
                if is_merged_tl:
                    cell_dict["colspan"] = merged_top_left[(r, c)]["colspan"]
                    cell_dict["rowspan"] = merged_top_left[(r, c)]["rowspan"]
                if is_merged_hidden:
                    cell_dict["merged_hidden"] = True

                cells[coord] = cell_dict

        # Larghezze colonne
        col_widths = {}
        for col_letter, col_dim in ws.column_dimensions.items():
            if col_dim.width:
                col_widths[col_letter] = round(float(col_dim.width), 1)

        # Altezze righe (pt -> px: 1pt = 96/72 px)
        row_heights = {}
        for r_idx, row_dim in ws.row_dimensions.items():
            if row_dim.height:
                row_heights[str(r_idx)] = round(float(row_dim.height) * 96.0 / 72.0, 1)

        # Griglia e Page Setup
        show_gridlines = True
        try:
            if ws.views and ws.views.sheetView:
                sg = ws.views.sheetView[0].showGridLines
                if sg is False:
                    show_gridlines = False
        except Exception:
            pass

        page_setup = {
            "orientation": getattr(ws.page_setup, 'orientation', None) or "portrait",
            "paper_size": getattr(ws.page_setup, 'paperSize', None) or 9,
            "fit_to_page": bool(getattr(getattr(ws.sheet_properties, 'pageSetUpPr', None), 'fitToPage', False))
        }

        sheets_data.append({
            "name": sheet_name,
            "max_row": max_row,
            "max_col": max_col,
            "cells": cells,
            "col_widths": col_widths,
            "row_heights": row_heights,
            "merged_cells": merged_ranges_list,
            "show_gridlines": show_gridlines,
            "page_setup": page_setup
        })

    if wb_vals:
        try:
            wb_vals.close()
        except Exception:
            pass

    resolved_filepath = (display_path or file_path).replace("\\", "/")
    return {
        "success": True,
        "filename": os.path.basename(file_path),
        "filepath": resolved_filepath,
        "sheets": sheets_data
    }


def inspect_or_read(file_path: str, display_path: Optional[str] = None) -> Dict[str, Any]:
    """Punto di ingresso universale per la lettura/ispezione di file .xlsx o .csv."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File non trovato: {file_path}")

    ext = os.path.splitext(file_path)[1].lower()
    if ext == '.csv':
        return read_csv_file(file_path, display_path=display_path)
    elif ext in ['.xlsx', '.xlsm', '.xltx']:
        return read_xlsx_file(file_path, display_path=display_path)
    else:
        raise ValueError(f"Formato non supportato: {ext}. Supportati solo .xlsx e .csv.")


def save_csv_file(target_file: str, payload: Dict[str, Any], no_backup: bool = False) -> Dict[str, Any]:
    """
    Salva o aggiorna un file .csv in testo UTF-8 preservando delimitatore e BOM originali.
    Integra il BLOCCO SALVAVITA ANTI-SVUOTAMENTO e backup .bak automatico.
    """
    sheets = payload.get("sheets", [])
    if not sheets or len(sheets) == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Il payload CSV contiene 0 fogli. "
            "Salvataggio abortito per prevenire la cancellazione del file .csv!"
        )

    sheet_data = sheets[0] if isinstance(sheets[0], dict) else {}
    cells_map = sheet_data.get("cells", {})
    if not isinstance(cells_map, dict) or len(cells_map) == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Il payload CSV contiene 0 celle totali. "
            "Salvataggio abortito per prevenire lo svuotamento del file .csv!"
        )

    grid: Dict[tuple, str] = {}
    max_r = 0
    max_c = 0
    non_empty_count = 0

    for coord, c_info in cells_map.items():
        if not coord or not isinstance(c_info, dict) or c_info.get("merged_hidden"):
            continue
        m = re.match(r'^([A-Za-z]+)(\d+)$', str(coord).strip())
        if not m:
            continue
        col_idx = column_index_from_string(m.group(1).upper())
        row_idx = int(m.group(2))

        val = c_info.get("v")
        if val is None or val == "":
            f_val = c_info.get("f")
            val = f_val if (f_val is not None and f_val != "") else ""

        if val is None:
            str_val = ""
        elif val is True:
            str_val = "TRUE"
        elif val is False:
            str_val = "FALSE"
        elif c_info.get("t") == "d" and isinstance(val, str):
            parsed_csv_dt = _parse_date_value(val, cell_type='d', num_fmt=c_info.get("num_format"))
            if parsed_csv_dt is not None:
                nf_up = str(c_info.get("num_format") or "").upper()
                if "YYYY-MM-DD" in nf_up:
                    str_val = parsed_csv_dt.strftime('%Y-%m-%d %H:%M') if isinstance(parsed_csv_dt, datetime) else parsed_csv_dt.strftime('%Y-%m-%d')
                else:
                    str_val = parsed_csv_dt.strftime('%d/%m/%Y %H:%M') if isinstance(parsed_csv_dt, datetime) else parsed_csv_dt.strftime('%d/%m/%Y')
            else:
                str_val = str(val)
        else:
            str_val = str(val)

        grid[(row_idx, col_idx)] = str_val
        if str_val != "":
            if row_idx > max_r:
                max_r = row_idx
            if col_idx > max_c:
                max_c = col_idx
            non_empty_count += 1

    if non_empty_count == 0 or max_r == 0 or max_c == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Il payload CSV contiene 0 celle valorizzate. "
            "Salvataggio abortito per prevenire lo svuotamento del file .csv!"
        )

    valid_delimiters = {',', ';', '\t', '|'}
    disk_fmt: Optional[Dict[str, Any]] = None
    if os.path.exists(target_file):
        if not no_backup:
            try:
                shutil.copy2(target_file, target_file + ".bak")
            except Exception:
                pass
        disk_fmt = detect_csv_format(target_file)

    payload_delim = payload.get("csv_delimiter")
    if payload_delim in valid_delimiters:
        delimiter = payload_delim
    elif disk_fmt and not disk_fmt.get("is_zip") and disk_fmt.get("delimiter") in valid_delimiters:
        delimiter = disk_fmt["delimiter"]
    else:
        delimiter = ","

    if (disk_fmt and disk_fmt.get("has_bom")) or payload.get("csv_encoding") == "utf-8-sig":
        write_encoding = "utf-8-sig"
    else:
        write_encoding = "utf-8"

    target_dir = os.path.dirname(os.path.abspath(target_file))
    if not os.path.exists(target_dir):
        os.makedirs(target_dir, exist_ok=True)

    tmp_path = target_file + ".tmp"
    with open(tmp_path, "w", encoding=write_encoding, newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        for r in range(1, max_r + 1):
            writer.writerow([grid.get((r, c), "") for c in range(1, max_c + 1)])

    try:
        os.replace(tmp_path, target_file)
    except PermissionError:
        with open(target_file, "w", encoding=write_encoding, newline="") as f:
            writer = csv.writer(f, delimiter=delimiter)
            for r in range(1, max_r + 1):
                writer.writerow([grid.get((r, c), "") for c in range(1, max_c + 1)])
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except Exception:
            pass

    sheet_name = sheet_data.get("name") or os.path.splitext(os.path.basename(target_file))[0] or "CSV Data"
    return {
        "success": True,
        "file": os.path.abspath(target_file),
        "filepath": os.path.abspath(target_file).replace("\\", "/"),
        "format": "csv",
        "delimiter": delimiter,
        "encoding": write_encoding,
        "rows": max_r,
        "cols": max_c,
        "sheets_count": 1,
        "total_cells_updated": non_empty_count,
        "sheets": [sheet_name]
    }


def save_xlsx_file(target_file: str, payload: Dict[str, Any], no_backup: bool = False) -> Dict[str, Any]:
    """
    Salva o aggiorna un file .xlsx (o .csv tramite delega a save_csv_file) applicando chirurgicamente le modifiche ricevute.
    Integra il BLOCCO SALVAVITA ANTI-SVUOTAMENTO.
    """
    if os.path.splitext(target_file)[1].lower() == '.csv':
        return save_csv_file(target_file, payload, no_backup=no_backup)

    sheets = payload.get("sheets", [])

    # =========================================================================
    # BLOCCO DI SICUREZZA SALVA-VITA ANTI-SVUOTAMENTO
    # =========================================================================
    if not sheets or len(sheets) == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Il payload contiene 0 fogli. "
            "Salvataggio abortito per prevenire la cancellazione del file .xlsx!"
        )

    total_cells = sum(len(s.get("cells", {})) for s in sheets)
    if total_cells == 0:
        raise ValueError(
            "BLOCCO DI SICUREZZA SALVAVITA: Il payload contiene 0 celle totali. "
            "Salvataggio abortito per prevenire lo svuotamento o la corruzione del file .xlsx!"
        )

    # Apertura file esistente per preservare grafici, macro, bordi, merge o metadati, oppure creazione nuovo
    if os.path.exists(target_file) and target_file.lower().endswith(('.xlsx', '.xlsm')):
        if not no_backup:
            try:
                shutil.copy2(target_file, target_file + ".bak")
            except Exception:
                pass
        wb = load_workbook(target_file, data_only=False)
    else:
        wb = Workbook()
        # Se creiamo nuovo, rimuoveremo i fogli dummy iniziali dopo aver creato quelli voluti

    existing_sheetnames = list(wb.sheetnames)
    first_sheet_created = False

    for sheet_data in sheets:
        sheet_name = sheet_data.get("name", "Sheet1").strip()
        if not sheet_name:
            sheet_name = "Sheet1"

        if sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
        else:
            ws = wb.create_sheet(title=sheet_name)
            first_sheet_created = True

        cells_map = sheet_data.get("cells", {})
        for coord, c_info in cells_map.items():
            if not coord:
                continue

            # Salta le celle coperte da un merge (mantengono il valore vuoto/originale)
            if c_info.get("merged_hidden"):
                continue

            target_cell = ws[coord]
            formula = c_info.get("f")
            val = c_info.get("v")

            # Scrittura formula o valore
            parsed_dt = None
            was_general_fmt = (not target_cell.number_format or target_cell.number_format == 'General')
            if formula and str(formula).strip().startswith('='):
                target_cell.value = str(formula).strip()
            else:
                if val is not None:
                    parsed_dt = _parse_date_value(val, cell_type=c_info.get("t"), num_fmt=c_info.get("num_format"))
                    if parsed_dt is not None:
                        target_cell.value = parsed_dt
                    elif isinstance(val, str) and re.match(r'^-?\d+(\.\d+)?$', val.strip()):
                        try:
                            if '.' in val:
                                target_cell.value = float(val.strip())
                            else:
                                target_cell.value = int(val.strip())
                        except ValueError:
                            target_cell.value = val
                    else:
                        target_cell.value = val
                else:
                    target_cell.value = None

            # Formattazione Font (preserva attributi originali non modificati)
            bold = c_info.get("bold")
            italic = c_info.get("italic")
            underline = c_info.get("underline")
            strike = c_info.get("strike")
            font_name = c_info.get("font_name")
            font_size = c_info.get("font_size")
            color_hex = c_info.get("color")

            if any(x is not None for x in (bold, italic, underline, strike, font_name, font_size, color_hex)):
                orig_font = target_cell.font or Font()
                new_color = orig_font.color
                if color_hex:
                    clean_col = str(color_hex).replace('#', '').strip().upper()
                    if len(clean_col) == 6:
                        new_color = clean_col

                new_underline = orig_font.underline
                if underline is not None:
                    new_underline = 'single' if underline else None

                target_cell.font = Font(
                    name=font_name or orig_font.name or "Segoe UI",
                    size=font_size or orig_font.size or 11,
                    bold=bool(bold) if bold is not None else orig_font.bold,
                    italic=bool(italic) if italic is not None else orig_font.italic,
                    underline=new_underline,
                    strike=bool(strike) if strike is not None else orig_font.strike,
                    color=new_color
                )

            # Formattazione Colore di Sfondo (Fill) - preserva fill originale se bg non specificato
            bg_hex = c_info.get("bg")
            if bg_hex:
                clean_bg = str(bg_hex).replace('#', '').strip().upper()
                if len(clean_bg) == 6:
                    target_cell.fill = PatternFill(
                        start_color=clean_bg,
                        end_color=clean_bg,
                        fill_type="solid"
                    )

            # Formattazione Allineamento (preserva vertical e wrap_text originali)
            align = c_info.get("align")
            vertical = c_info.get("vertical")
            wrap_text = c_info.get("wrap_text")
            if align in ["left", "center", "right", "justify"] or vertical is not None or wrap_text is not None:
                orig_align = target_cell.alignment or Alignment()
                target_cell.alignment = Alignment(
                    horizontal=align if align in ["left", "center", "right", "justify"] else orig_align.horizontal,
                    vertical=vertical if vertical in ["top", "center", "bottom"] else (orig_align.vertical or "center"),
                    wrap_text=bool(wrap_text) if wrap_text is not None else orig_align.wrap_text
                )

            # Bordi (se forniti nel payload, aggiorna; altrimenti preserva i bordi originali)
            borders_info = c_info.get("borders")
            if isinstance(borders_info, dict) and borders_info:
                orig_b = target_cell.border or Border()
                sides = {}
                for s_name in ('top', 'right', 'bottom', 'left'):
                    if s_name in borders_info and isinstance(borders_info[s_name], dict):
                        s_style = borders_info[s_name].get('style', 'thin')
                        s_col = str(borders_info[s_name].get('color', '000000')).replace('#', '').strip().upper()
                        sides[s_name] = Side(style=s_style, color=s_col if len(s_col) == 6 else '000000')
                    else:
                        sides[s_name] = getattr(orig_b, s_name, None)
                target_cell.border = Border(**sides)

            # Formato Numerico
            num_fmt = c_info.get("num_format")
            if num_fmt:
                target_cell.number_format = str(num_fmt)
            elif parsed_dt is not None and was_general_fmt:
                target_cell.number_format = 'DD/MM/YYYY HH:MM' if isinstance(parsed_dt, datetime) else 'DD/MM/YYYY'

        # Dimensioni colonne se fornite
        col_widths = sheet_data.get("col_widths", {})
        for col_letter, width in col_widths.items():
            try:
                ws.column_dimensions[col_letter].width = max(float(width), 3.0)
            except Exception:
                pass

        # Altezze righe se fornite (solo se il foglio non ha già altezze impostate o se modificate)
        row_heights = sheet_data.get("row_heights", {})
        for r_key, h_px in row_heights.items():
            try:
                r_idx = int(r_key)
                if ws.row_dimensions[r_idx].height is None:
                    ws.row_dimensions[r_idx].height = round(float(h_px) * 72.0 / 96.0, 1)
            except Exception:
                pass

        # Merge cells se il foglio è nuovo e il payload li dichiara
        if not ws.merged_cells.ranges and sheet_data.get("merged_cells"):
            for m_item in sheet_data["merged_cells"]:
                rng_str = m_item.get("range") if isinstance(m_item, dict) else None
                if rng_str:
                    try:
                        ws.merge_cells(rng_str)
                    except Exception:
                        pass

    # Rimuovi eventuale foglio 'Sheet' vuoto di default se abbiamo creato altri fogli
    if first_sheet_created and "Sheet" in wb.sheetnames and len(wb.sheetnames) > len(sheets):
        try:
            default_sheet = wb["Sheet"]
            if default_sheet.max_row <= 1 and default_sheet.max_column <= 1 and default_sheet['A1'].value is None:
                wb.remove(default_sheet)
        except Exception:
            pass

    # Assicura che la directory di destinazione esista
    target_dir = os.path.dirname(os.path.abspath(target_file))
    if not os.path.exists(target_dir):
        os.makedirs(target_dir, exist_ok=True)

    # Salvataggio atomico su disco (tmp + os.replace)
    tmp_path = f"{target_file}.tmp.{os.getpid()}"
    wb.save(tmp_path)
    try:
        os.replace(tmp_path, target_file)
    except PermissionError:
        wb.save(target_file)
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except Exception:
            pass

    return {
        "success": True,
        "file": os.path.abspath(target_file),
        "filepath": os.path.abspath(target_file).replace("\\", "/"),
        "sheets_count": len(sheets),
        "total_cells_updated": total_cells,
        "sheets": [s.get("name") for s in sheets]
    }


def _parse_range_bounds(range_str: str):
    """Converte 'A1:J1' o 'B11' in (start_row, start_col, end_row, end_col) 1-based."""
    if not range_str or not isinstance(range_str, str):
        return None
    clean = range_str.strip()
    if '!' in clean:
        clean = clean.rsplit('!', 1)[1].strip()
    parts = [p.strip() for p in clean.split(':') if p.strip()]
    def _pc(s):
        m = re.match(r'^\$?([A-Za-z]{1,3})\$?(\d+)$', s)
        if not m:
            return None
        return int(m.group(2)), column_index_from_string(m.group(1).upper())
    if len(parts) == 1:
        p = _pc(parts[0])
        return (p[0], p[1], p[0], p[1]) if p else None
    if len(parts) == 2:
        p1, p2 = _pc(parts[0]), _pc(parts[1])
        if not p1 or not p2:
            return None
        return min(p1[0], p2[0]), min(p1[1], p2[1]), max(p1[0], p2[0]), max(p1[1], p2[1])
    return None


def shift_formula_refs(formula: str, delta_col: int = 0, delta_row: int = 0) -> str:
    """Trasla i riferimenti relativi in una formula rispettando stringhe "..." e ancoraggi $."""
    if not isinstance(formula, str) or not formula.startswith('='):
        return formula
    if delta_col == 0 and delta_row == 0:
        return formula

    segments = re.split(r'("(?:""|[^"])*")', formula)
    ref_re = re.compile(r"((?:'(?:''|[^'])+'|[A-Za-z0-9_]+)!)?(\$?)([A-Za-z]{1,3})(\$?)(\d+)\b")

    def _replace_ref(m):
        full = m.string
        end_pos = m.end()
        if end_pos < len(full) and full[end_pos] == '(':
            return m.group(0)
        sheet_prefix = m.group(1) or ''
        start_pos = m.start()
        if start_pos > 0 and not sheet_prefix and re.match(r'[A-Za-z0-9_.]', full[start_pos - 1]):
            return m.group(0)
        abs_col, col_letters, abs_row, row_digits = m.group(2), m.group(3), m.group(4), m.group(5)
        new_col = column_index_from_string(col_letters.upper())
        new_row = int(row_digits)
        if not abs_col and delta_col:
            new_col = max(1, new_col + delta_col)
        if not abs_row and delta_row:
            new_row = max(1, new_row + delta_row)
        return f"{sheet_prefix}{abs_col}{get_column_letter(new_col)}{abs_row}{new_row}"

    out = []
    for idx, seg in enumerate(segments):
        if idx % 2 == 1:
            out.append(seg)
        else:
            out.append(ref_re.sub(_replace_ref, seg))
    return ''.join(out)


def _apply_raw_value_openpyxl(cell, raw_val):
    if raw_val is None or raw_val == '':
        cell.value = None
    elif isinstance(raw_val, (int, float, bool)):
        cell.value = raw_val
    elif isinstance(raw_val, str):
        s = raw_val.strip()
        if s.startswith('='):
            cell.value = s
        else:
            dt = _parse_date_value(s)
            if dt is not None:
                cell.value = dt
            elif re.match(r'^-?\d+(\.\d+)?$', s):
                cell.value = float(s) if '.' in s else int(s)
            else:
                cell.value = raw_val
    else:
        cell.value = raw_val


def _apply_style_patch_openpyxl(cell, patch: Dict[str, Any]) -> bool:
    changed = False
    # Font
    font_keys = ('bold', 'italic', 'underline', 'strike', 'color', 'font_name', 'font_size')
    if any(k in patch and patch[k] is not None for k in font_keys) or ('color' in patch and patch['color'] is None):
        orig = copy_style(cell.font) if cell.font else Font()
        new_bold = bool(patch['bold']) if 'bold' in patch and patch['bold'] is not None else orig.bold
        new_italic = bool(patch['italic']) if 'italic' in patch and patch['italic'] is not None else orig.italic
        new_strike = bool(patch['strike']) if 'strike' in patch and patch['strike'] is not None else orig.strike
        new_underline = orig.underline
        if 'underline' in patch and patch['underline'] is not None:
            new_underline = 'single' if patch['underline'] else None
        new_name = str(patch['font_name']) if patch.get('font_name') else orig.name
        new_size = float(patch['font_size']) if patch.get('font_size') else orig.size
        new_color = orig.color
        if 'color' in patch:
            if patch['color'] is None or str(patch['color']).strip() == '':
                new_color = None
            else:
                clean = str(patch['color']).strip().lstrip('#').upper()
                if len(clean) == 3:
                    clean = ''.join(c * 2 for c in clean)
                if len(clean) == 6:
                    new_color = clean
        cell.font = Font(
            name=new_name,
            size=new_size,
            bold=new_bold,
            italic=new_italic,
            underline=new_underline,
            strike=new_strike,
            color=new_color,
        )
        changed = True

    # Fill
    if 'bg' in patch:
        if patch['bg'] is None or str(patch['bg']).strip() == '':
            cell.fill = PatternFill(fill_type=None)
            changed = True
        else:
            clean_bg = str(patch['bg']).strip().lstrip('#').upper()
            if len(clean_bg) == 3:
                clean_bg = ''.join(c * 2 for c in clean_bg)
            if len(clean_bg) == 6:
                cell.fill = PatternFill(start_color=clean_bg, end_color=clean_bg, fill_type='solid')
                changed = True

    # Alignment
    if any(k in patch and patch[k] is not None for k in ('align', 'vertical', 'wrap_text')):
        orig_a = copy_style(cell.alignment) if cell.alignment else Alignment()
        h = str(patch['align']).lower() if patch.get('align') else orig_a.horizontal
        if h not in ('left', 'center', 'right', 'justify', None):
            h = orig_a.horizontal
        v = str(patch['vertical']).lower() if patch.get('vertical') else orig_a.vertical
        w = bool(patch['wrap_text']) if 'wrap_text' in patch and patch['wrap_text'] is not None else orig_a.wrap_text
        cell.alignment = Alignment(horizontal=h, vertical=v, wrap_text=w)
        changed = True

    # Number format
    if 'num_format' in patch:
        if patch['num_format'] is None or str(patch['num_format']).strip() == '':
            cell.number_format = 'General'
        else:
            cell.number_format = str(patch['num_format'])
        changed = True

    return changed


def _resolve_ws(wb, spec, default_sheet=None):
    if isinstance(spec, int) and 0 <= spec < len(wb.sheetnames):
        return wb[wb.sheetnames[spec]]
    candidate = str(spec).strip() if isinstance(spec, str) and spec.strip() else (str(default_sheet).strip() if default_sheet else '')
    if candidate:
        for name in wb.sheetnames:
            if name.lower() == candidate.lower():
                return wb[name]
        raise ValueError(f"Foglio non trovato: '{candidate}' (disponibili: {', '.join(wb.sheetnames)})")
    if not wb.sheetnames:
        raise ValueError("Nessun foglio presente nel workbook")
    return wb[wb.sheetnames[0]]


def apply_ops_xlsx(target_file: str, ops_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Applica operazioni dichiarative chirurgiche su un file .xlsx/.xlsm/.csv preservando gli altri fogli."""
    if not os.path.exists(target_file):
        raise FileNotFoundError(f"File non trovato: {target_file}")

    ops = ops_payload.get('ops') if isinstance(ops_payload, dict) else ops_payload
    if isinstance(ops_payload, dict) and not ops and ops_payload.get('op'):
        ops = [ops_payload]
    if not isinstance(ops, list) or len(ops) == 0:
        raise ValueError("Elenco operazioni 'ops' vuoto")

    default_sheet = ops_payload.get('sheet') if isinstance(ops_payload, dict) else None
    ext = os.path.splitext(target_file)[1].lower()

    if ext == '.csv':
        data = read_csv_file(target_file)
        sh = data['sheets'][0]
        cells = sh.setdefault('cells', {})
        changes = 0
        applied = []
        labels = []
        for op in ops:
            if not isinstance(op, dict):
                continue
            op_type = str(op.get('op') or op.get('type') or '').strip().lower()
            if op_type == 'set_cells':
                cnt = 0
                for raw_c, val in (op.get('cells') or {}).items():
                    c = raw_c.strip().upper()
                    cur = cells.get(c) or {'v': '', 't': 's', 'bold': False, 'italic': False, 'align': 'left'}
                    if isinstance(val, dict):
                        if 'f' in val and val['f']:
                            cur['f'] = str(val['f']).strip()
                            cur['v'] = cur['f']
                        elif 'v' in val:
                            cur['v'] = val['v']
                            cur.pop('f', None)
                        for k in ('bold', 'italic', 'underline', 'color', 'bg', 'align', 'num_format'):
                            if k in val:
                                cur[k] = val[k]
                    else:
                        if isinstance(val, str) and val.strip().startswith('='):
                            cur['f'] = val.strip()
                            cur['v'] = val.strip()
                        else:
                            cur['v'] = val
                            cur.pop('f', None)
                    cells[c] = cur
                    cnt += 1
                changes += cnt
                applied.append({'op': op_type, 'sheet': sh['name'], 'count': cnt})
                labels.append(op_type)
            elif op_type == 'find_replace':
                needle = str(op.get('find') or '')
                repl = str(op.get('replace') or '')
                if needle:
                    flags = 0 if op.get('caseSensitive') else re.IGNORECASE
                    pat = re.compile(re.escape(needle), flags)
                    cnt = 0
                    for c_obj in cells.values():
                        if isinstance(c_obj.get('v'), str) and pat.search(c_obj['v']):
                            c_obj['v'] = pat.sub(repl, c_obj['v'])
                            cnt += 1
                    changes += cnt
                    applied.append({'op': op_type, 'count': cnt})
                    labels.append(op_type)
        save_csv_file(target_file, data, no_backup=True)
        return {
            'success': True,
            'ok': True,
            'applied': applied,
            'changes': changes,
            'touchedSheets': [sh['name']],
            'label': ', '.join(dict.fromkeys(labels)) or 'modifica',
            'sheets': [sh['name']],
        }

    wb = load_workbook(target_file, data_only=False)
    touched: List[str] = []
    applied: List[Dict[str, Any]] = []
    labels: List[str] = []
    total_changes = 0

    def _mark_touched(name: str):
        if name not in touched:
            touched.append(name)

    for raw_op in ops:
        if not isinstance(raw_op, dict):
            continue
        op_type = str(raw_op.get('op') or raw_op.get('type') or '').strip().lower()
        if not op_type:
            raise ValueError("Operazione priva di campo 'op'")

        if op_type == 'add_sheet':
            new_name = str(raw_op.get('name') or raw_op.get('title') or f'Foglio{len(wb.sheetnames)+1}').strip()
            if new_name not in wb.sheetnames:
                wb.create_sheet(title=new_name)
                _mark_touched(new_name)
                total_changes += 1
                applied.append({'op': 'add_sheet', 'sheet': new_name})
                labels.append('add_sheet')
            continue

        ws = _resolve_ws(wb, raw_op.get('sheet'), default_sheet)
        sh_name = ws.title

        if op_type == 'rename_sheet':
            new_name = str(raw_op.get('newName') or raw_op.get('name') or '').strip()
            if not new_name:
                raise ValueError("rename_sheet richiede 'newName'")
            ws.title = new_name
            _mark_touched(new_name)
            total_changes += 1
            applied.append({'op': 'rename_sheet', 'from': sh_name, 'to': new_name})
            labels.append('rename_sheet')
            continue

        if op_type == 'set_cells':
            cells_map = raw_op.get('cells')
            if not isinstance(cells_map, dict):
                raise ValueError("set_cells richiede oggetto 'cells'")
            cnt = 0
            for raw_coord, val in cells_map.items():
                coord = str(raw_coord).strip().upper().replace('$', '')
                cell = ws[coord]
                if isinstance(val, dict):
                    if 'f' in val and val['f']:
                        cell.value = str(val['f']).strip()
                    elif 'v' in val:
                        _apply_raw_value_openpyxl(cell, val['v'])
                    _apply_style_patch_openpyxl(cell, val)
                else:
                    _apply_raw_value_openpyxl(cell, val)
                cnt += 1
            _mark_touched(sh_name)
            total_changes += cnt
            applied.append({'op': 'set_cells', 'sheet': sh_name, 'count': cnt})
            labels.append('set_cells')
            continue

        if op_type == 'write_range':
            start_b = _parse_range_bounds(str(raw_op.get('start') or 'A1'))
            values = raw_op.get('values')
            if not start_b or not isinstance(values, list):
                raise ValueError("write_range richiede 'start' e 'values'")
            sr, sc = start_b[0], start_b[1]
            cnt = 0
            for r_off, row_arr in enumerate(values):
                if not isinstance(row_arr, list):
                    continue
                for c_off, val in enumerate(row_arr):
                    _apply_raw_value_openpyxl(ws.cell(row=sr + r_off, column=sc + c_off), val)
                    cnt += 1
            _mark_touched(sh_name)
            total_changes += cnt
            applied.append({'op': 'write_range', 'sheet': sh_name, 'start': raw_op.get('start') or 'A1', 'count': cnt})
            labels.append('write_range')
            continue

        if op_type in ('copy_paste', 'propagate_formula'):
            src_b = _parse_range_bounds(str(raw_op.get('from') or raw_op.get('source') or ''))
            dst_b = _parse_range_bounds(str(raw_op.get('to') or raw_op.get('destination') or ''))
            if not src_b or not dst_b:
                raise ValueError(f"{op_type} richiede 'from' e 'to' validi")
            mode = str(raw_op.get('mode') or 'all').lower()
            s_r1, s_c1, s_r2, s_c2 = src_b
            d_r1, d_c1, d_r2, d_c2 = dst_b
            src_h = s_r2 - s_r1 + 1
            src_w = s_c2 - s_c1 + 1
            cnt = 0
            for r in range(d_r1, d_r2 + 1):
                for c in range(d_c1, d_c2 + 1):
                    sr = s_r1 + ((r - d_r1) % src_h)
                    sc = s_c1 + ((c - d_c1) % src_w)
                    src_cell = ws.cell(row=sr, column=sc)
                    dst_cell = ws.cell(row=r, column=c)
                    d_col = c - sc
                    d_row = r - sr
                    if mode in ('all', 'formula'):
                        if isinstance(src_cell.value, str) and src_cell.value.startswith('='):
                            dst_cell.value = shift_formula_refs(src_cell.value, d_col, d_row)
                        elif mode == 'all' or not isinstance(src_cell.value, str) or not src_cell.value.startswith('='):
                            dst_cell.value = src_cell.value
                    elif mode == 'value':
                        dst_cell.value = src_cell.value
                    if mode in ('all', 'format'):
                        if src_cell.has_style:
                            dst_cell.font = copy_style(src_cell.font)
                            dst_cell.fill = copy_style(src_cell.fill)
                            dst_cell.border = copy_style(src_cell.border)
                            dst_cell.alignment = copy_style(src_cell.alignment)
                            dst_cell.number_format = src_cell.number_format
                    cnt += 1
            _mark_touched(sh_name)
            total_changes += cnt
            applied.append({'op': op_type, 'sheet': sh_name, 'from': raw_op.get('from') or raw_op.get('source'), 'to': raw_op.get('to') or raw_op.get('destination'), 'count': cnt})
            labels.append(op_type)
            continue

        if op_type == 'format_range':
            rng_b = _parse_range_bounds(str(raw_op.get('range') or ''))
            if not rng_b:
                raise ValueError("format_range richiede 'range' valido")
            patch = dict(raw_op.get('format') or {})
            patch.update(raw_op)
            cnt = 0
            for r in range(rng_b[0], rng_b[2] + 1):
                for c in range(rng_b[1], rng_b[3] + 1):
                    if _apply_style_patch_openpyxl(ws.cell(row=r, column=c), patch):
                        cnt += 1
            _mark_touched(sh_name)
            total_changes += cnt
            applied.append({'op': 'format_range', 'sheet': sh_name, 'range': raw_op.get('range'), 'count': cnt})
            labels.append('format_range')
            continue

        if op_type == 'clear_range':
            rng_b = _parse_range_bounds(str(raw_op.get('range') or ''))
            if not rng_b:
                raise ValueError("clear_range richiede 'range' valido")
            mode = str(raw_op.get('mode') or 'values').lower()
            cnt = 0
            for r in range(rng_b[0], rng_b[2] + 1):
                for c in range(rng_b[1], rng_b[3] + 1):
                    cell = ws.cell(row=r, column=c)
                    if mode in ('values', 'all'):
                        cell.value = None
                    if mode in ('formats', 'all'):
                        cell.font = Font()
                        cell.fill = PatternFill(fill_type=None)
                        cell.border = Border()
                        cell.alignment = Alignment()
                        cell.number_format = 'General'
                    cnt += 1
            _mark_touched(sh_name)
            total_changes += cnt
            applied.append({'op': 'clear_range', 'sheet': sh_name, 'range': raw_op.get('range'), 'mode': mode, 'count': cnt})
            labels.append('clear_range')
            continue

        if op_type == 'insert_rows':
            at_row = max(1, int(raw_op.get('at') or raw_op.get('row') or 1))
            count = max(1, int(raw_op.get('count') or 1))
            ws.insert_rows(at_row, amount=count)
            _mark_touched(sh_name)
            total_changes += count
            applied.append({'op': 'insert_rows', 'sheet': sh_name, 'at': at_row, 'count': count})
            labels.append('insert_rows')
            continue

        if op_type == 'delete_rows':
            at_row = max(1, int(raw_op.get('at') or raw_op.get('row') or 1))
            count = max(1, int(raw_op.get('count') or 1))
            ws.delete_rows(at_row, amount=count)
            _mark_touched(sh_name)
            total_changes += count
            applied.append({'op': 'delete_rows', 'sheet': sh_name, 'at': at_row, 'count': count})
            labels.append('delete_rows')
            continue

        if op_type == 'insert_cols':
            raw_at = raw_op.get('at') if raw_op.get('at') is not None else raw_op.get('col', 1)
            at_col = int(raw_at) if str(raw_at).isdigit() else column_index_from_string(str(raw_at).upper())
            count = max(1, int(raw_op.get('count') or 1))
            ws.insert_cols(at_col, amount=count)
            _mark_touched(sh_name)
            total_changes += count
            applied.append({'op': 'insert_cols', 'sheet': sh_name, 'at': at_col, 'count': count})
            labels.append('insert_cols')
            continue

        if op_type == 'delete_cols':
            raw_at = raw_op.get('at') if raw_op.get('at') is not None else raw_op.get('col', 1)
            at_col = int(raw_at) if str(raw_at).isdigit() else column_index_from_string(str(raw_at).upper())
            count = max(1, int(raw_op.get('count') or 1))
            ws.delete_cols(at_col, amount=count)
            _mark_touched(sh_name)
            total_changes += count
            applied.append({'op': 'delete_cols', 'sheet': sh_name, 'at': at_col, 'count': count})
            labels.append('delete_cols')
            continue

        if op_type == 'find_replace':
            needle = str(raw_op.get('find') or '')
            if not needle:
                raise ValueError("find_replace richiede 'find'")
            repl = str(raw_op.get('replace') or '')
            flags = 0 if raw_op.get('caseSensitive') else re.IGNORECASE
            pat = re.compile(re.escape(needle), flags)
            target_ws_list = [wb[n] for n in wb.sheetnames] if raw_op.get('allSheets') else [ws]
            cnt = 0
            for t_ws in target_ws_list:
                sh_hit = False
                for row_cells in t_ws.iter_rows():
                    for c_obj in row_cells:
                        if isinstance(c_obj.value, str) and not c_obj.value.startswith('='):
                            if pat.search(c_obj.value):
                                c_obj.value = pat.sub(repl, c_obj.value)
                                cnt += 1
                                sh_hit = True
                if sh_hit:
                    _mark_touched(t_ws.title)
            total_changes += cnt
            applied.append({'op': 'find_replace', 'count': cnt})
            labels.append('find_replace')
            continue

        raise ValueError(f"Operazione non supportata: '{op_type}'")

    tmp_path = f"{target_file}.tmp.{os.getpid()}"
    wb.save(tmp_path)
    try:
        os.replace(tmp_path, target_file)
    except PermissionError:
        wb.save(target_file)
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except Exception:
            pass

    return {
        'success': True,
        'ok': True,
        'applied': applied,
        'changes': total_changes,
        'touchedSheets': touched,
        'label': ', '.join(dict.fromkeys(labels)) or 'modifica',
        'sheets': list(wb.sheetnames),
    }


def main():
    parser = argparse.ArgumentParser(description="Universal XLSX & CSV Engine (Read, Inspect, Save)")
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # Comando 'read' / 'inspect'
    read_parser = subparsers.add_parser("read", help="Legge e ispeziona un file .xlsx o .csv")
    read_parser.add_argument("file", help="Percorso del file .xlsx o .csv")
    read_parser.add_argument("--pretty", action="store_true", help="Formatta l'output JSON con indentazione")
    read_parser.add_argument("--display-path", dest="display_path", default=None, help="Path relativo o di visualizzazione da preservare nel campo filepath")

    # Alias 'inspect'
    inspect_parser = subparsers.add_parser("inspect", help="Alias per 'read'")
    inspect_parser.add_argument("file", help="Percorso del file .xlsx o .csv")
    inspect_parser.add_argument("--pretty", action="store_true", help="Formatta l'output JSON")
    inspect_parser.add_argument("--display-path", dest="display_path", default=None, help="Path relativo o di visualizzazione da preservare nel campo filepath")

    # Comando 'save'
    save_parser = subparsers.add_parser("save", help="Salva o aggiorna un file .xlsx con payload JSON")
    save_parser.add_argument("file", help="Percorso del file .xlsx di output")
    save_parser.add_argument("payload", nargs="?", default="-", help="File JSON del payload o '-' per leggere da stdin")
    save_parser.add_argument("--payload", dest="payload_opt", default=None, help="Percorso file JSON del payload (opzionale)")
    save_parser.add_argument("--no-backup", dest="no_backup", action="store_true", help="Non creare copia .bak (usato per bozze shadow)")

    # Comando 'apply-ops'
    ops_parser = subparsers.add_parser("apply-ops", help="Applica operazioni dichiarative chirurgiche su .xlsx/.csv")
    ops_parser.add_argument("file", help="Percorso del file .xlsx o .csv")
    ops_parser.add_argument("--ops-file", dest="ops_file", default=None, help="File JSON con le operazioni")
    ops_parser.add_argument("--ops-stdin", dest="ops_stdin", action="store_true", help="Leggi operazioni JSON da stdin")

    args = parser.parse_args()

    if not args.command:
        # Se chiamato senza subcommand ma con un file come primo argomento
        if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
            target = sys.argv[1]
            try:
                res = inspect_or_read(target)
                print(json.dumps(res, ensure_ascii=False))
                sys.exit(0)
            except Exception as e:
                print(json.dumps({"success": False, "error": str(e)}, ensure_ascii=False))
                sys.exit(1)
        else:
            parser.print_help()
            sys.exit(1)

    if args.command in ["read", "inspect"]:
        try:
            res = inspect_or_read(args.file, display_path=getattr(args, "display_path", None))
            indent = 2 if getattr(args, "pretty", False) else None
            print(json.dumps(res, ensure_ascii=False, indent=indent))
            sys.exit(0)
        except Exception as e:
            print(json.dumps({"success": False, "error": str(e)}, ensure_ascii=False))
            sys.exit(1)

    elif args.command == "save":
        payload_data = None
        payload_arg = getattr(args, "payload_opt", None) or args.payload
        try:
            if payload_arg == "-" or not payload_arg:
                # Lettura da stdin
                payload_str = sys.stdin.read()
                payload_data = json.loads(payload_str)
            elif os.path.exists(payload_arg):
                # Lettura da file
                with open(payload_arg, "r", encoding="utf-8") as f:
                    payload_data = json.load(f)
            else:
                # Stringa JSON diretta
                payload_data = json.loads(payload_arg)
        except Exception as e:
            print(json.dumps({"success": False, "error": f"Errore parsing payload JSON: {str(e)}"}, ensure_ascii=False))
            sys.exit(1)

        try:
            res = save_xlsx_file(args.file, payload_data, no_backup=getattr(args, "no_backup", False))
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)
        except Exception as e:
            print(json.dumps({"success": False, "error": str(e)}, ensure_ascii=False))
            sys.exit(1)

    elif args.command == "apply-ops":
        try:
            if getattr(args, "ops_file", None) and os.path.exists(args.ops_file):
                with open(args.ops_file, "r", encoding="utf-8") as f:
                    ops_payload = json.load(f)
            else:
                ops_payload = json.loads(sys.stdin.read())
            res = apply_ops_xlsx(args.file, ops_payload)
            print(json.dumps(res, ensure_ascii=False))
            sys.exit(0)
        except Exception as e:
            print(json.dumps({"success": False, "ok": False, "error": str(e)}, ensure_ascii=False))
            sys.exit(1)


if __name__ == "__main__":
    main()
