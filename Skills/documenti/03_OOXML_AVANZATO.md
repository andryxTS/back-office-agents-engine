---
name: ooxml-avanzato
description: Riferimento per ristrutturazioni OOXML complesse non coperte da tools/docx_edit.py: Deep XML Cloning, trappole OpenXML, segnali visivi utente e universal_docx_engine.py.
---

# Sotto-Skill 03: OOXML Avanzato & Deep XML Cloning

> **Hub di riferimento**: [`../SKILL_DOCX_COWORKING.md`](../SKILL_DOCX_COWORKING.md)
> *(Per modifiche standard — formattazione, predicati stile, sostituzioni, paragrafi, celle tabella — usa prima [`tools/docx_edit.py --live`](../../tools/docx_edit.py). Leggi questa sotto-skill solo per ristrutturazioni XML complesse.)*

## 1. Clonazione Strutturale (Deep XML Cloning)
> ⚠️ **DIVIETO**: mai aggiungere testo, titoli o tabelle usando stili di default generici (nero `#000000`, interlinee standard o trattini `- ` manuali).

1. **Ispezione Preliminare**: analizzare i nodi XML adiacenti nel documento originale (`w:rFonts`, `w:sz` in mezzi punti es. `22 = 11pt`, `w:color`, `w:b`/`w:i`/`w:u`/`w:strike`, `w:jc`, `w:ind`, `w:spacing`, `<w:numPr>` per elenchi nativi).
2. **Clonazione Profonda (`copy.deepcopy`)**: clonare il nodo `_p` o `_tr` esistente e sostituire unicamente il testo nei tag `<w:t>` con `xml:space="preserve"`.

## 2. Le 3 Trappole Nascoste di Word OpenXML
1. **Collegamenti Ipertestuali (`<w:hyperlink>`)**: `for r in p.runs` ignora i run annidati dentro `<w:hyperlink>`. Per leggerli/sostituirli usare XPath `p._p.xpath('.//w:t')` e aggiornare anche `rel._target` in `doc.part.rels`.
2. **Virgolette Tipografiche (Curly Quotes)**: Word converte in `“` (`\u201c`), `”` (`\u201d`), `’` (`\u2019`). Normalizzare sempre le varianti nelle ricerche.
3. **Ordinamento Lunghezza Decrescente**: ordinare `sorted(replacements, key=lambda x: len(x[0]), reverse=True)` prima di sostituzioni batch per evitare frammentazioni.

## 3. Segnali Visivi dell'Utente
- **Note testuali provvisorie** (*"Gemini, aggiorna questa tabella..."*): individuare ed eliminare al termine.
- **Evidenziazioni colorate (`w:shd` / `w:highlight`)**: applicare la trasformazione richiesta e ripulire l'evidenziazione.
- **Cancellazioni (`w:del`)**: rimuovere il tag e inserire il testo corretto.

## 4. Script di Riferimento (`docx_deep_cloning.py`)
```python
import copy
from typing import Dict, List, Tuple
from docx import Document

def fast_batch_replace_docx(docx_path: str, replacements: List[Tuple[str, str]]) -> Dict[str, int]:
    """Sostituzione atomica su paragrafi, tabelle, header/footer, <w:hyperlink> e .rels."""
    doc = Document(docx_path)
    sorted_replacements = sorted(replacements, key=lambda x: len(x[0]), reverse=True)
    counts = {old: 0 for old, _ in sorted_replacements}

    def replace_in_element(elem):
        for t_node in elem.xpath('.//w:t'):
            if t_node.text:
                for old, new in sorted_replacements:
                    if old in t_node.text:
                        t_node.text = t_node.text.replace(old, new)
                        counts[old] += 1

    for p in doc.paragraphs:
        replace_in_element(p._p)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    replace_in_element(p._p)
    for sec in doc.sections:
        for hf in (sec.header, sec.first_page_header, sec.even_page_header,
                   sec.footer, sec.first_page_footer, sec.even_page_footer):
            if hf:
                for p in hf.paragraphs:
                    replace_in_element(p._p)
                for table in hf.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            for p in cell.paragraphs:
                                replace_in_element(p._p)
    for _rId, rel in list(doc.part.rels.items()):
        if rel.target_ref:
            for old, new in sorted_replacements:
                if old in rel.target_ref:
                    rel._target = rel.target_ref.replace(old, new)
    doc.save(docx_path)
    return counts

def clone_paragraph_with_text(template_p_elem, new_text: str):
    """Clona un nodo <w:p> preservando font, colore, spaziatura e numerazioni/bullet nativi."""
    new_p = copy.deepcopy(template_p_elem)
    runs = new_p.xpath('.//w:r')
    if runs:
        for extra in runs[1:]:
            new_p.remove(extra)
        text_nodes = runs[0].xpath('.//w:t')
        if text_nodes:
            text_nodes[0].text = new_text
    return new_p
```

## 5. Motore di Salvataggio Universale (`universal_docx_engine.py`)
Converte il DOM HTML modificato nella webview (`POST /api/save`) nel `.docx` binario su disco:
- Supporta `section.docx`, `h1`-`h4`, paragrafi con allineamenti/rientri, run inline (`b`/`i`/`u`/`strike`/font/color), liste `<ul>`/`<ol>`, tabelle con bordi e `w:shd`, `<hr>`.
- **Blocco di Sicurezza Salva-Vita**: se il numero di elementi estratti dal DOM è `0`, solleva un'eccezione e **aborta** la scrittura per impedire svuotamenti o file da 0 byte.
- **Git `textconv`**: `git config diff.docx.textconv "pandoc --to=markdown"` per diff leggibili.
