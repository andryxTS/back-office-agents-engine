#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/template_filler.py
========================
Compilatore Universale di Template per documenti Word (.docx) ed Excel (.xlsx).

Caratteristiche principali:
---------------------------
1. Supporto Word (.docx):
   - Sostituzione segnaposto {{TAG}} / {{TAG.FIELD}} in paragrafi, tabelle, header e footer.
   - Algoritmo avanzato per la gestione dei 'broken runs' di Word (quando {{, TAG, }}
     vengono frammentati su nodi XML distinti da Word): ricombina i run preservando al 100%
     gli stili tipografici (font, colore, dimensione, grassetto, corsivo).
   - Clonazione XML profonda (copy.deepcopy(template_row._tr)) per tabelle dinamiche 1-a-N:
     duplica la riga modello per ogni record di una lista (es. righe_tabella), popola i
     segnaposto, appende al genitore XML table._tbl e rimuove la riga template originale,
     mantenendo intatti bordi, sfondi, allineamenti e larghezze colonna.

2. Supporto Excel (.xlsx):
   - Sostituzione segnaposto {{TAG}} in tutte le celle di tutti i fogli di lavoro.
   - Preservazione automatica dei tipi numerici quando una cella contiene un unico segnaposto.
   - Espansione dinamica delle righe per collezioni 1-a-N con duplicazione completa degli
     stili (font, fill, border, alignment, number_format).

3. Modalità Singola e Batch:
   - Compilazione singola (fill) da JSON inline o file JSON.
   - Compilazione in serie (batch) da liste JSON o CSV con pattern di denominazione file.
   - Ispezione template (inspect / extract-tags / --dry-run) per estrarre tutti i tag.

Uso CLI:
--------
  # Ispezione tag presenti
  python tools/template_filler.py inspect modello.docx
  python tools/template_filler.py inspect preventivo.xlsx --json

  # Compilazione singola
  python tools/template_filler.py fill modello.docx --data '{"CLIENTE": "Mario Rossi", "TOTALE": "1.500 €"}' --out contratto_rossi.docx
  python tools/template_filler.py fill modello.docx --data-file dati.json --out output.docx

  # Compilazione in serie (Batch)
  python tools/template_filler.py batch modello.docx --records clienti.json --out-dir contratti/ --pattern "Contratto_{{CLIENTE}}_{{ID}}.docx"
  python tools/template_filler.py batch modello.xlsx --records ordini.csv --out-dir preventivi/ --pattern "Prev_{{NUMERO}}.xlsx"
"""

from __future__ import annotations

import os
import sys
import re
import csv
import json
import copy
import argparse
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

# Configura encoding UTF-8 su console Windows per evitare crash su caratteri accentati/simboli
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Dipendenze opzionali caricate con controllo chiaro
try:
    import docx
    from docx.table import _Row, Table
except ImportError:
    docx = None
    _Row = None
    Table = Any

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Border, Alignment
except ImportError:
    openpyxl = None
    Font = PatternFill = Border = Alignment = None


# ==============================================================================
# 1. HELPER E UTILITY CONDIVISE
# ==============================================================================

TAG_PATTERN = re.compile(r"\{\{([^{}]+)\}\}")
TAG_EXACT_PATTERN = re.compile(r"^\s*\{\{\s*([^{}]+)\s*\}\}\s*$")


def sanitize_filename(name: str) -> str:
    """Rimuove o sostituisce caratteri non ammessi nei nomi di file Windows/POSIX."""
    name = str(name).strip()
    # Caratteri non validi: < > : " / \ | ? *
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)
    cleaned = re.sub(r'_+', '_', cleaned).strip(' ._')
    return cleaned or "output_document"


def resolve_placeholder(key: str, data: Dict[str, Any]) -> Optional[Any]:
    """
    Risolve il valore di un segnaposto data una chiave, gestendo:
    - Corrispondenza diretta (key)
    - Corrispondenza case-insensitive o stripped
    - Accesso puntato a proprietà annidate (es. 'cliente.indirizzo.citta')
    - Alias prefissati come 'item.nome', 'riga.descrizione', 'row.prezzo'
    """
    key_clean = key.strip()
    if key_clean in data:
        return data[key_clean]

    # Cerca senza prefissi comuni come 'item.', 'row.', 'riga.'
    for prefix in ("item.", "row.", "riga.", "record.", "dati."):
        if key_clean.startswith(prefix):
            sub_key = key_clean[len(prefix):]
            if sub_key in data:
                return data[sub_key]

    # Accesso annidato con dot-notation (es. a.b.c)
    if "." in key_clean:
        parts = key_clean.split(".")
        current = data
        for part in parts:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                current = None
                break
        if current is not None:
            return current

    # Tentativo case-insensitive
    lower_map = {k.lower(): v for k, v in data.items() if isinstance(k, str)}
    if key_clean.lower() in lower_map:
        return lower_map[key_clean.lower()]

    return None


def extract_tags_from_text(text: Optional[str]) -> List[str]:
    """Estrae tutti i tag {{...}} unici da una stringa."""
    if not text or "{{" not in text:
        return []
    tags = []
    for match in TAG_PATTERN.finditer(text):
        tag = match.group(1).strip()
        if tag not in tags:
            tags.append(tag)
    return tags


def find_dynamic_list_in_data(data: Dict[str, Any], candidate_keys: Set[str]) -> Optional[Tuple[str, List[Any]]]:
    """
    Identifica se tra i campi presenti nei tag di una riga vi sia una corrispondenza
    con una lista di elementi (1-a-N) presente in data.
    Restituisce (list_key, list_items) oppure None.
    """
    list_candidates = []
    for k, v in data.items():
        if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict):
            list_candidates.append((k, v))

    if not list_candidates or not candidate_keys:
        return None

    # Verifica corrispondenze dirette o prefissate
    best_match = None
    max_score = 0

    for list_key, items in list_candidates:
        sample_item = items[0]
        score = 0
        for tag in candidate_keys:
            tag_clean = tag.strip()
            # Prefisso esplicito: {{item.codice}}, {{righe_tabella.codice}}
            if tag_clean.startswith(f"{list_key}.") or tag_clean.startswith("item.") or tag_clean.startswith("riga.") or tag_clean.startswith("row."):
                score += 10
            # Nome campo corrispondente alla chiave dell'elemento
            elif tag_clean in sample_item and tag_clean not in data:
                score += 5
            elif tag_clean in sample_item:
                score += 2

        if score > max_score:
            max_score = score
            best_match = (list_key, items)

    if max_score > 0:
        return best_match

    return None


# ==============================================================================
# 2. MOTORE WORD (.DOCX) - BROKEN RUNS & CLONAZIONE XML PROFONDA
# ==============================================================================

def replace_placeholders_in_paragraph(paragraph, data: Dict[str, Any]) -> int:
    """
    Sostituisce i segnaposto {{TAG}} nel paragrafo specificato.
    Risolve il problema critico dei 'broken runs' di Word frammentati in nodi XML:
    preserva la formattazione (font, colore, grassetto) del run originario.
    Restituisce il numero di sostituzioni effettuate.
    """
    if "{{" not in paragraph.text:
        return 0

    replacements_count = 0
    unresolved_tags: Set[str] = set()

    # Se il paragrafo ha testo ma zero runs (caso limite XML), creiamo un run
    if not paragraph.runs and paragraph.text:
        paragraph.add_run(paragraph.text)

    # Ciclo di sostituzione fino a esaurimento tag risolvibili
    while True:
        full_text = "".join(r.text for r in paragraph.runs)
        if "{{" not in full_text:
            break

        matches = list(TAG_PATTERN.finditer(full_text))
        target_match = None
        target_value_str = None

        for m in matches:
            tag_name = m.group(1).strip()
            if tag_name in unresolved_tags:
                continue
            val = resolve_placeholder(tag_name, data)
            if val is not None:
                target_match = m
                target_value_str = str(val)
                break
            else:
                unresolved_tags.add(tag_name)

        if not target_match or target_value_str is None:
            break

        m_start = target_match.start()
        m_end = target_match.end()

        # Mappatura coordinate su ciascun run
        run_spans = []
        curr_pos = 0
        for r in paragraph.runs:
            rlen = len(r.text)
            run_spans.append((curr_pos, curr_pos + rlen, r))
            curr_pos += rlen

        # Individua i run sovrapposti al range del segnaposto
        overlapping = []
        for r_start, r_end, r in run_spans:
            if max(r_start, m_start) < min(r_end, m_end):
                overlapping.append((r_start, r_end, r))

        if not overlapping:
            break

        first_start, first_end, first_run = overlapping[0]
        last_start, last_end, last_run = overlapping[-1]

        local_m_start = max(0, m_start - first_start)
        prefix = first_run.text[:local_m_start]

        local_m_end = max(0, m_end - last_start)
        suffix = last_run.text[local_m_end:]

        if len(overlapping) == 1:
            first_run.text = prefix + target_value_str + suffix
        else:
            first_run.text = prefix + target_value_str
            for _, _, mid_run in overlapping[1:-1]:
                mid_run.text = ""
            last_run.text = suffix

        replacements_count += 1

    return replacements_count


def _process_docx_table(table: Table, data: Dict[str, Any]) -> int:
    """
    Elabora una tabella Word:
    1. Identifica righe modello dinamiche (1-a-N) e le clona via copy.deepcopy(tr._tr).
    2. Sostituisce i segnaposto statici nelle altre righe e celle.
    3. Gestisce tabelle nidificate all'interno delle celle.
    """
    replacements = 0
    i = 0
    while i < len(table.rows):
        row = table.rows[i]
        
        # Estrai tutti i tag presenti nella riga corrente
        row_tags = set()
        for cell in row.cells:
            for p in cell.paragraphs:
                for t in extract_tags_from_text(p.text):
                    row_tags.add(t)

        dynamic_match = find_dynamic_list_in_data(data, row_tags) if row_tags else None

        if dynamic_match:
            list_key, items = dynamic_match
            template_tr = row._tr

            # Clona la riga per ogni elemento della lista
            for item_idx, item in enumerate(items):
                new_tr = copy.deepcopy(template_tr)
                template_tr.addprevious(new_tr)
                new_row = _Row(new_tr, table)

                # Costruisci contesto di riga unendo dati globali ed elemento corrente
                row_ctx = dict(data)
                if isinstance(item, dict):
                    row_ctx.update(item)
                    row_ctx["item"] = item
                    row_ctx["riga"] = item
                    row_ctx["row"] = item
                    row_ctx[list_key] = item
                else:
                    row_ctx["item"] = item
                    row_ctx["valore"] = item
                row_ctx["_index"] = item_idx + 1
                row_ctx["index"] = item_idx + 1
                row_ctx["i"] = item_idx + 1

                for cell in new_row.cells:
                    for cp in cell.paragraphs:
                        replacements += replace_placeholders_in_paragraph(cp, row_ctx)
                    # Gestisci eventuali sotto-tabelle nella cella clonata
                    for sub_tbl in cell.tables:
                        replacements += _process_docx_table(sub_tbl, row_ctx)

            # Rimuovi la riga modello originale
            parent = template_tr.getparent()
            parent.remove(template_tr)
            
            # Avanza l'indice di quanti elementi sono stati inseriti
            i += len(items)
        else:
            # Riga statica: sostituzione diretta nelle celle
            for cell in row.cells:
                for cp in cell.paragraphs:
                    replacements += replace_placeholders_in_paragraph(cp, data)
                for sub_tbl in cell.tables:
                    replacements += _process_docx_table(sub_tbl, data)
            i += 1

    return replacements


def fill_docx_template(template_path: Union[str, Path], data: Dict[str, Any], output_path: Union[str, Path]) -> str:
    """
    Compila un template Word (.docx) sostituendo tutti i segnaposto e clonando
    le tabelle dinamiche. Salva il risultato nel percorso di output indicato.
    """
    if docx is None:
        raise RuntimeError("Modulo 'python-docx' non installato. Esegui: pip install python-docx")

    template_path = Path(template_path).resolve()
    output_path = Path(output_path).resolve()

    if not template_path.exists():
        raise FileNotFoundError(f"File template docx non trovato: {template_path}")

    doc = docx.Document(str(template_path))
    total_replacements = 0

    # 1. Paragrafi nel corpo principale
    for p in doc.paragraphs:
        total_replacements += replace_placeholders_in_paragraph(p, data)

    # 2. Tabelle nel corpo principale
    for table in doc.tables:
        total_replacements += _process_docx_table(table, data)

    # 3. Header e Footer di tutte le sezioni
    for section in doc.sections:
        headers_footers = [
            section.header,
            section.footer,
            getattr(section, "first_page_header", None),
            getattr(section, "first_page_footer", None),
            getattr(section, "even_page_header", None),
            getattr(section, "even_page_footer", None),
        ]
        for hf in headers_footers:
            if hf is None:
                continue
            for hp in hf.paragraphs:
                total_replacements += replace_placeholders_in_paragraph(hp, data)
            for ht in hf.tables:
                total_replacements += _process_docx_table(ht, data)

    # Assicura la directory di destinazione e salva
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return str(output_path)


def extract_tags_docx(template_path: Union[str, Path]) -> List[str]:
    """Estrae l'elenco ordinato di tutti i tag {{...}} presenti in un file .docx."""
    if docx is None:
        raise RuntimeError("Modulo 'python-docx' non installato. Esegui: pip install python-docx")

    template_path = Path(template_path).resolve()
    doc = docx.Document(str(template_path))
    tags = set()

    for p in doc.paragraphs:
        for t in extract_tags_from_text(p.text):
            tags.add(t)

    def scan_table(table):
        for row in table.rows:
            for cell in row.cells:
                for cp in cell.paragraphs:
                    for t in extract_tags_from_text(cp.text):
                        tags.add(t)
                for st in cell.tables:
                    scan_table(st)

    for table in doc.tables:
        scan_table(table)

    for section in doc.sections:
        for hf in [section.header, section.footer, getattr(section, "first_page_header", None), getattr(section, "first_page_footer", None)]:
            if hf:
                for hp in hf.paragraphs:
                    for t in extract_tags_from_text(hp.text):
                        tags.add(t)
                for ht in hf.tables:
                    scan_table(ht)

    return sorted(list(tags))


# ==============================================================================
# 3. MOTORE EXCEL (.XLSX) - PRESERVAZIONE STILI & ESPANSIONE RIGHE
# ==============================================================================

def copy_openpyxl_cell_style(src_cell, dst_cell):
    """Copia fedelmente font, riempimento, bordi, allineamento e formato numerico tra celle openpyxl."""
    if src_cell.has_style:
        if src_cell.font:
            dst_cell.font = copy.copy(src_cell.font)
        if src_cell.fill:
            dst_cell.fill = copy.copy(src_cell.fill)
        if src_cell.border:
            dst_cell.border = copy.copy(src_cell.border)
        if src_cell.alignment:
            dst_cell.alignment = copy.copy(src_cell.alignment)
        if src_cell.number_format:
            dst_cell.number_format = src_cell.number_format
        if src_cell.protection:
            dst_cell.protection = copy.copy(src_cell.protection)


def render_cell_value(val: Any, data: Dict[str, Any]) -> Any:
    """
    Rende il valore di una cella Excel:
    - Se è una stringa con un unico segnaposto {{NUM}}, restituisce il valore tipizzato (int, float, bool).
    - Se contiene testo misto, esegue la sostituzione testuale.
    - Se non contiene {{, restituisce il valore inalterato.
    """
    if not isinstance(val, str) or "{{" not in val:
        return val

    # Controllo segnaposto esatto e singolo (es. '{{TOTALE_FATTURA}}')
    exact_match = TAG_EXACT_PATTERN.match(val)
    if exact_match:
        tag_key = exact_match.group(1).strip()
        resolved = resolve_placeholder(tag_key, data)
        if resolved is not None:
            return resolved

    def _replace_tag(m):
        k = m.group(1).strip()
        r = resolve_placeholder(k, data)
        return str(r) if r is not None else m.group(0)

    return TAG_PATTERN.sub(_replace_tag, val)


def fill_xlsx_template(template_path: Union[str, Path], data: Dict[str, Any], output_path: Union[str, Path]) -> str:
    """
    Compila un template Excel (.xlsx):
    - Sostituisce i segnaposto in ogni foglio e cella.
    - Espande le collezioni 1-a-N duplicando formattazione e stili per ogni elemento.
    """
    if openpyxl is None:
        raise RuntimeError("Modulo 'openpyxl' non installato. Esegui: pip install openpyxl")

    template_path = Path(template_path).resolve()
    output_path = Path(output_path).resolve()

    if not template_path.exists():
        raise FileNotFoundError(f"File template xlsx non trovato: {template_path}")

    wb = openpyxl.load_workbook(str(template_path))

    for ws in wb.worksheets:
        # Scansione dal basso verso l'alto per non alterare gli indici delle righe superiori
        # quando si inseriscono nuove righe dinamiche
        row_idx = ws.max_row
        while row_idx >= 1:
            row_cells = [ws.cell(row=row_idx, column=c) for c in range(1, ws.max_column + 1)]
            row_tags = set()
            for cell in row_cells:
                if isinstance(cell.value, str):
                    for t in extract_tags_from_text(cell.value):
                        row_tags.add(t)

            dynamic_match = find_dynamic_list_in_data(data, row_tags) if row_tags else None

            if dynamic_match:
                list_key, items = dynamic_match
                num_items = len(items)

                # Salva i valori template originali della riga
                original_values = [cell.value for cell in row_cells]
                original_height = ws.row_dimensions[row_idx].height

                if num_items == 0:
                    # Salva e rimuovi temporaneamente merge e altezze sotto/su row_idx prima di delete_rows
                    merged_snapshot = [
                        (r.min_col, r.min_row, r.max_col, r.max_row)
                        for r in list(ws.merged_cells.ranges)
                    ]
                    saved_heights = {
                        r: ws.row_dimensions[r].height
                        for r in list(ws.row_dimensions.keys())
                        if r > row_idx and ws.row_dimensions[r].height is not None
                    }
                    for min_col, min_row, max_col, max_row in merged_snapshot:
                        if max_row >= row_idx:
                            ws.unmerge_cells(
                                start_row=min_row,
                                start_column=min_col,
                                end_row=max_row,
                                end_column=max_col,
                            )

                    # Rimuovi la riga se la lista è vuota
                    ws.delete_rows(row_idx, 1)

                    # Riallinea altezze riga spostate verso l'alto di 1
                    for old_r in sorted(saved_heights.keys()):
                        ws.row_dimensions[old_r - 1].height = saved_heights[old_r]
                    last_old_r = max(saved_heights.keys(), default=None)
                    if last_old_r is not None and last_old_r not in {r - 1 for r in saved_heights}:
                        ws.row_dimensions[last_old_r].height = None

                    # Ri-applica i merge riallineati
                    for min_col, min_row, max_col, max_row in merged_snapshot:
                        if max_row < row_idx:
                            continue
                        if min_row > row_idx:
                            ws.merge_cells(
                                start_row=min_row - 1,
                                start_column=min_col,
                                end_row=max_row - 1,
                                end_column=max_col,
                            )
                        elif min_row == row_idx and max_row == row_idx:
                            # Range interamente sulla riga eliminata: scartato
                            continue
                        else:
                            # Range che attraversava row_idx: ridotto di 1 riga se restano >= 2 celle
                            new_end_row = max_row - 1
                            if (new_end_row > min_row) or (max_col > min_col):
                                ws.merge_cells(
                                    start_row=min_row,
                                    start_column=min_col,
                                    end_row=new_end_row,
                                    end_column=max_col,
                                )
                elif num_items == 1:
                    # Popola direttamente la riga corrente
                    item_ctx = dict(data)
                    item_data = items[0]
                    if isinstance(item_data, dict):
                        item_ctx.update(item_data)
                        item_ctx["item"] = item_data
                        item_ctx["riga"] = item_data
                        item_ctx[list_key] = item_data
                    else:
                        item_ctx["item"] = item_data
                    item_ctx["index"] = 1
                    item_ctx["_index"] = 1

                    for col_idx in range(1, ws.max_column + 1):
                        c = ws.cell(row=row_idx, column=col_idx)
                        c.value = render_cell_value(original_values[col_idx - 1], item_ctx)
                else:
                    delta = num_items - 1

                    # Salva e rimuovi temporaneamente merge e altezze sotto/su row_idx prima di insert_rows
                    merged_snapshot = [
                        (r.min_col, r.min_row, r.max_col, r.max_row)
                        for r in list(ws.merged_cells.ranges)
                    ]
                    saved_heights = {
                        r: ws.row_dimensions[r].height
                        for r in list(ws.row_dimensions.keys())
                        if r > row_idx and ws.row_dimensions[r].height is not None
                    }
                    for min_col, min_row, max_col, max_row in merged_snapshot:
                        if max_row >= row_idx:
                            ws.unmerge_cells(
                                start_row=min_row,
                                start_column=min_col,
                                end_row=max_row,
                                end_column=max_col,
                            )

                    # Inserisci num_items - 1 righe subito sotto row_idx
                    ws.insert_rows(row_idx + 1, amount=delta)

                    # Ripristina altezze spostate verso il basso di delta e azzera slot appena inseriti
                    for old_r in sorted(saved_heights.keys(), reverse=True):
                        ws.row_dimensions[old_r + delta].height = saved_heights[old_r]
                    for r in range(row_idx + 1, row_idx + 1 + delta):
                        ws.row_dimensions[r].height = None

                    # Popola la riga row_idx con item 0
                    item0_ctx = dict(data)
                    item0_data = items[0]
                    if isinstance(item0_data, dict):
                        item0_ctx.update(item0_data)
                        item0_ctx["item"] = item0_data
                        item0_ctx["riga"] = item0_data
                        item0_ctx[list_key] = item0_data
                    else:
                        item0_ctx["item"] = item0_data
                    item0_ctx["index"] = 1
                    item0_ctx["_index"] = 1

                    for col_idx in range(1, ws.max_column + 1):
                        c = ws.cell(row=row_idx, column=col_idx)
                        c.value = render_cell_value(original_values[col_idx - 1], item0_ctx)

                    # Popola le righe clonate successive da 1 a num_items - 1
                    for k in range(1, num_items):
                        target_row = row_idx + k
                        if original_height:
                            ws.row_dimensions[target_row].height = original_height

                        item_k_ctx = dict(data)
                        item_k_data = items[k]
                        if isinstance(item_k_data, dict):
                            item_k_ctx.update(item_k_data)
                            item_k_ctx["item"] = item_k_data
                            item_k_ctx["riga"] = item_k_data
                            item_k_ctx[list_key] = item_k_data
                        else:
                            item_k_ctx["item"] = item_k_data
                        item_k_ctx["index"] = k + 1
                        item_k_ctx["_index"] = k + 1

                        for col_idx in range(1, ws.max_column + 1):
                            src_c = ws.cell(row=row_idx, column=col_idx)
                            dst_c = ws.cell(row=target_row, column=col_idx)
                            copy_openpyxl_cell_style(src_c, dst_c)
                            dst_c.value = render_cell_value(original_values[col_idx - 1], item_k_ctx)

                    # Ri-applica i merge DOPO aver scritto tutte le celle (evita errori su MergedCell read-only)
                    for min_col, min_row, max_col, max_row in merged_snapshot:
                        if max_row < row_idx:
                            continue
                        if min_row > row_idx:
                            ws.merge_cells(
                                start_row=min_row + delta,
                                start_column=min_col,
                                end_row=max_row + delta,
                                end_column=max_col,
                            )
                        elif min_row == row_idx and max_row == row_idx:
                            for k in range(0, num_items):
                                ws.merge_cells(
                                    start_row=row_idx + k,
                                    start_column=min_col,
                                    end_row=row_idx + k,
                                    end_column=max_col,
                                )
                        else:
                            ws.merge_cells(
                                start_row=min_row,
                                start_column=min_col,
                                end_row=max_row + delta,
                                end_column=max_col,
                            )

            else:
                # Riga statica: sostituisci normalmente i tag presenti
                for cell in row_cells:
                    if isinstance(cell.value, str) and "{{" in cell.value:
                        cell.value = render_cell_value(cell.value, data)

            row_idx -= 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return str(output_path)


def extract_tags_xlsx(template_path: Union[str, Path]) -> List[str]:
    """Estrae l'elenco ordinato di tutti i tag {{...}} presenti in un file .xlsx."""
    if openpyxl is None:
        raise RuntimeError("Modulo 'openpyxl' non installato. Esegui: pip install openpyxl")

    template_path = Path(template_path).resolve()
    wb = openpyxl.load_workbook(str(template_path), data_only=False)
    tags = set()

    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for val in row:
                if isinstance(val, str):
                    for t in extract_tags_from_text(val):
                        tags.add(t)

    return sorted(list(tags))


# ==============================================================================
# 4. ENTRYPOINTS UNIVERSALI & GENERAZIONE IN SERIE (BATCH)
# ==============================================================================

def fill_template(template_path: Union[str, Path], data: Dict[str, Any], output_path: Union[str, Path]) -> str:
    """Riconosce l'estensione del template (.docx o .xlsx) e invoca il motore dedicato."""
    path = Path(template_path)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return fill_docx_template(template_path, data, output_path)
    elif suffix in (".xlsx", ".xlsm"):
        return fill_xlsx_template(template_path, data, output_path)
    else:
        raise ValueError(f"Formato template non supportato: '{suffix}'. Sono supportati solo .docx e .xlsx.")


def extract_tags(template_path: Union[str, Path]) -> List[str]:
    """Estrae tutti i tag segnaposto dal template (.docx o .xlsx)."""
    path = Path(template_path)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return extract_tags_docx(template_path)
    elif suffix in (".xlsx", ".xlsm"):
        return extract_tags_xlsx(template_path)
    else:
        raise ValueError(f"Formato template non supportato: '{suffix}'.")


def inspect_template(template_path: Union[str, Path]) -> Dict[str, Any]:
    """Fornisce un'analisi strutturata dei tag e delle collezioni presenti nel template."""
    path = Path(template_path).resolve()
    tags = extract_tags(path)

    # Identifica possibili collezioni dinamiche basandosi sui prefissi
    dynamic_prefixes = set()
    for t in tags:
        if "." in t:
            prefix = t.split(".")[0]
            dynamic_prefixes.add(prefix)

    return {
        "template_file": str(path.name),
        "template_path": str(path),
        "format": path.suffix.lower(),
        "total_tags": len(tags),
        "tags": tags,
        "detected_dynamic_collections": sorted(list(dynamic_prefixes)),
    }


def load_records(records_source: Union[str, Path, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Carica una lista di record da file JSON, file CSV o direttamente da lista Python."""
    if isinstance(records_source, list):
        return records_source

    path = Path(records_source).resolve()
    if not path.exists():
        raise FileNotFoundError(f"File sorgente record non trovato: {path}")

    suffix = path.suffix.lower()
    if suffix == ".json":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return data
            elif isinstance(data, dict):
                # Se è un dict con una chiave lista principale, estraila
                for v in data.values():
                    if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict):
                        return v
                return [data]
            else:
                raise ValueError("Il file JSON deve contenere un array di oggetti.")
    elif suffix == ".csv":
        records = []
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                records.append(dict(row))
        return records
    else:
        raise ValueError(f"Formato file record non supportato: '{suffix}'. Usa .json o .csv.")


def batch_fill_template(
    template_path: Union[str, Path],
    records_source: Union[str, Path, List[Dict[str, Any]]],
    out_dir: Union[str, Path],
    filename_pattern: str,
) -> List[str]:
    """
    Compilazione in serie: genera N file (.docx o .xlsx) a partire da una lista di record.
    Il nome del file viene costruito sostituendo i segnaposto in 'filename_pattern'.
    """
    records = load_records(records_source)
    out_dir_path = Path(out_dir).resolve()
    out_dir_path.mkdir(parents=True, exist_ok=True)

    generated_files = []

    for idx, record in enumerate(records, 1):
        # Aggiungi metadati automatici al record
        record_ctx = dict(record)
        record_ctx.setdefault("INDEX", idx)
        record_ctx.setdefault("ID", idx)

        # Genera il nome file dal pattern
        def _sub_pattern(m):
            k = m.group(1).strip()
            val = resolve_placeholder(k, record_ctx)
            return sanitize_filename(str(val)) if val is not None else m.group(0)

        raw_filename = TAG_PATTERN.sub(_sub_pattern, filename_pattern)
        clean_filename = sanitize_filename(raw_filename)

        # Se il pattern non aveva estensione, aggiungila da quella del template
        if not Path(clean_filename).suffix:
            clean_filename += Path(template_path).suffix

        output_file_path = out_dir_path / clean_filename
        fill_template(template_path, record_ctx, output_file_path)
        generated_files.append(str(output_file_path))

    return generated_files


# ==============================================================================
# 5. INTERFACCIA A RIGA DI COMANDO (CLI)
# ==============================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compilatore Universale di Template Word (.docx) ed Excel (.xlsx) per il Back-Office.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True, help="Comando da eseguire")

    # Comando: inspect
    p_inspect = subparsers.add_parser("inspect", help="Ispeziona un template ed estrae tutti i tag segnaposto")
    p_inspect.add_argument("template", help="Percorso del file template .docx o .xlsx")
    p_inspect.add_argument("--json", action="store_true", help="Formatta l'output come JSON")

    # Comando: fill
    p_fill = subparsers.add_parser("fill", help="Compila un singolo documento template")
    p_fill.add_argument("template", help="Percorso del file template .docx o .xlsx")
    p_fill.add_argument("--out", required=True, help="Percorso del file compilato di destinazione")
    p_fill.add_argument("--data", help="Dati in formato JSON stringa oppure percorso di un file .json")
    p_fill.add_argument("--data-file", help="File JSON contenente i dati di compilazione")
    p_fill.add_argument("--dry-run", action="store_true", help="Esegue solo l'ispezione dei tag senza generare il file")
    p_fill.add_argument("--json", action="store_true", help="Formatta l'esito dell'operazione come JSON")

    # Comando: batch
    p_batch = subparsers.add_parser("batch", help="Genera N documenti in serie da una lista JSON o CSV")
    p_batch.add_argument("template", help="Percorso del file template .docx o .xlsx")
    p_batch.add_argument("--records", "--data-list", dest="records", required=True, help="Percorso del file JSON o CSV con i record")
    p_batch.add_argument("--out-dir", required=True, help="Cartella di destinazione dei file generati")
    p_batch.add_argument(
        "--pattern",
        default=None,
        help="Pattern per il nome dei file (es. 'Contratto_{{CLIENTE}}_{{ID}}.docx')",
    )
    p_batch.add_argument("--json", action="store_true", help="Formatta l'esito come JSON")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command == "inspect":
            info = inspect_template(args.template)
            if args.json:
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                print(f"\n📋 ISPEZIONE TEMPLATE: {info['template_file']} ({info['format'].upper()})")
                print(f"Totale tag segnaposto trovati: {info['total_tags']}")
                if info["tags"]:
                    print("Tag rilevati:")
                    for t in info["tags"]:
                        print(f"  - {{{{{t}}}}}")
                if info["detected_dynamic_collections"]:
                    print("Collezioni dinamiche rilevate (1-a-N):")
                    for c in info["detected_dynamic_collections"]:
                        print(f"  • {c}")
                print()

        elif args.command == "fill":
            if args.dry_run:
                info = inspect_template(args.template)
                if args.json:
                    print(json.dumps(info, ensure_ascii=False, indent=2))
                else:
                    print(f"[DRY-RUN] Tag presenti in '{args.template}': {info['tags']}")
                return

            data = {}
            if args.data:
                is_file = False
                try:
                    is_file = Path(args.data).is_file()
                except OSError:
                    is_file = False
                if is_file:
                    try:
                        with open(args.data, "r", encoding="utf-8") as f:
                            data.update(json.load(f))
                    except json.JSONDecodeError as e:
                        sys.stderr.write(f"Errore parsing JSON nel file --data '{args.data}': {e}\n")
                        sys.exit(1)
                else:
                    try:
                        data.update(json.loads(args.data))
                    except json.JSONDecodeError as e:
                        sys.stderr.write(f"Errore parsing JSON in --data: {e}\n")
                        sys.exit(1)
            if args.data_file:
                with open(args.data_file, "r", encoding="utf-8") as f:
                    data.update(json.load(f))

            out_file = fill_template(args.template, data, args.out)

            if args.json:
                res = {
                    "status": "success",
                    "template": str(Path(args.template).resolve()),
                    "output_file": str(Path(out_file).resolve()),
                    "message": "Template compilato con successo.",
                }
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"✅ Template compilato con successo!")
                print(f"   Sorgente:    {args.template}")
                print(f"   Destinazione: {out_file}")

        elif args.command == "batch":
            tpl_p = Path(args.template)
            pattern = args.pattern or f"{tpl_p.stem}_{{{{INDEX}}}}{tpl_p.suffix}"
            generated = batch_fill_template(args.template, args.records, args.out_dir, pattern)
            if args.json:
                res = {
                    "status": "success",
                    "total_generated": len(generated),
                    "output_directory": str(Path(args.out_dir).resolve()),
                    "files": generated,
                }
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"✅ Generazione batch completata con successo!")
                print(f"   Documenti generati: {len(generated)}")
                print(f"   Cartella di output: {args.out_dir}")
                for g in generated:
                    print(f"   - {Path(g).name}")

    except Exception as exc:
        if getattr(args, "json", False):
            err_res = {"status": "error", "error": str(exc), "type": exc.__class__.__name__}
            print(json.dumps(err_res, ensure_ascii=False, indent=2))
        else:
            sys.stderr.write(f"\n❌ ERRORE: {exc}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
