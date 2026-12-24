---
name: excel-sheets-coworking
description: Guida operativa unificata per fogli di calcolo: Microsoft Excel/CSV locale (excel_editor.html su :3016, universal_xlsx_engine.py, openpyxl) e ponte verso Google Sheets Cloud (SKILL_GSHEETS_COWORKING.md).
---

# Skill: Fogli di Calcolo — Excel (`.xlsx` / `.csv`) & Google Sheets

> **Per Google Sheets Cloud (`gsheet`, URL `docs.google.com/spreadsheets`)**: leggi [`SKILL_GSHEETS_COWORKING.md`](./SKILL_GSHEETS_COWORKING.md) (CLI `/gsheets`, `FORMULA`, `--markdown-links`, Detached OAuth).
> **Per compilazione di template Excel con segnaposto `{{TAG}}` / `{{#RIGHE}}`**: leggi [`documenti/02_TEMPLATE_FILLER.md`](./documenti/02_TEMPLATE_FILLER.md).
> **Per documenti di testo Word (`.docx`)**: leggi [`SKILL_DOCX_COWORKING.md`](./SKILL_DOCX_COWORKING.md).

## 1. Visualizzazione & Editing Live (`excel_editor.html` su `:3016`)
- **Link anteprima singolo file** (zero `file:///`, `\` → `/`, spazi → `%20`):
  ```markdown
  👉 **[Visualizza ed Edita <nome.xlsx> in Excel Grid](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**
  ```
  Per 2+ file usa `http://127.0.0.1:3016/?file=<path_urlencoded>`. Abbina sempre la card **`bo_file_card`** (`{ "path": "<percorso_assoluto_locale>" }`) per i file creati/modificati.
- **Funzionalità interfaccia Fluent UI (`#107c41`)**:
  - Formattazione testo (B/I/U), allineamenti, colori sfondo/testo, formati numerici (`€ #,##0.00`, `0.0%`, `#,##0.00`).
  - Barra formule **`#formulaBar`** con ricalcolo immediato a catena (`=SUM`, `=AVERAGE`, riferimenti cella).
  - Gestione righe, colonne, resizer e fogli multipli (Sheet Tabs).
- **Motore backend (`docx_preview_sidecar/universal_xlsx_engine.py`)**:
  - Preservazione font, colori esadecimali, bordi e formule originali.
  - Salvataggio transazionale con **Blocco Salva-Vita Anti-Svuotamento** (rifiuta payload con 0 fogli o 0 celle).

## 2. Modifica Programmatica Locale (Python `openpyxl`)
1. Apri sempre il file reale con `openpyxl.load_workbook(path, data_only=False)` per **preservare le formule** (non usare `data_only=True` se devi risalvare!).
2. Clona lo stile delle celle adiacenti (`copy(cell.font)`, `copy(cell.fill)`, `copy(cell.border)`, `copy(cell.alignment)`, `cell.number_format`).
3. Per file `.csv`, usa il modulo standard `csv` con `encoding="utf-8-sig"` e rileva il delimitatore (`;` vs `,`) tipico di Excel italiano.
4. Salva atomicamente (tmp + `os.replace`) e verifica che il sidecar `:3016` aggiorni la vista live.
5. Per template aziendali già formattati, preferisci sempre `python tools/template_filler.py fill <template.xlsx> --data <dati.json> --out <out.xlsx>`.

## 3. Confronto Affiancato (Split-View)
Per riconciliazioni o confronti tra due fogli o tra Excel e fatture/banca:
```markdown
👉 **[Apri Confronto Split-View: <fileA> vs <fileB>](sidecar://backoffice-suite/docx_preview/?left=<fileA>&right=<fileB>)**
```
