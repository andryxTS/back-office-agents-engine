---
name: excel-sheets-coworking
description: Guida operativa unificata per fogli di calcolo: Microsoft Excel/CSV locale (excel_editor.html su :3016, universal_xlsx_engine.py, openpyxl) e ponte verso Google Sheets Cloud (SKILL_GSHEETS_COWORKING.md).
---

# Skill: Fogli di Calcolo — Excel (`.xlsx` / `.csv`) & Google Sheets

> **Per Google Sheets Cloud (`gsheet`, URL `docs.google.com/spreadsheets`)**: leggi [`SKILL_GSHEETS_COWORKING.md`](./SKILL_GSHEETS_COWORKING.md) (CLI `/gsheets`, `FORMULA`, `--markdown-links`, Detached OAuth).
> **Per compilazione di template Excel (`{{TAG}}` / `{{item.*}}`) o creazione di nuovi modelli riutilizzabili da file finiti (con proposta proattiva)**: leggi [`documenti/02_TEMPLATE_FILLER.md`](./documenti/02_TEMPLATE_FILLER.md).
> **Per documenti di testo Word (`.docx`)**: leggi [`SKILL_DOCX_COWORKING.md`](./SKILL_DOCX_COWORKING.md).

## 1. Visualizzazione & Editing Live (`excel_editor.html` su `:3016`)
- **Link anteprima singolo file** (zero `file:///`, `\` → `/`, spazi → `%20`):
  ```markdown
  👉 **[Visualizza ed Edita <nome.xlsx> in Excel Grid](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**
  ```
  Per 2+ file usa `http://127.0.0.1:3016/?file=<path_urlencoded>` mettendo ogni link in elenco puntato (`- 👉`) o separato da una riga vuota (mai inline). Per ogni file `.xlsx`/`.csv` creato, esportato, salvato su disco o consegnato, chiama **sempre** anche `bo_file_card` (come ultimo tool call isolato prima della risposta) oltre al link `sidecar://`; puoi ometterla solo durante micro-edit iterativi sulla bozza live già aperta in Excel Grid.
- **Safe Drafts, Cronologia & Scarta Bozza (parità con Word)**:
  - Sia **Excel locale (`.xlsx`/`.csv`)** sia **Google Sheets Cloud (`gsheet`)** operano con bozza shadow isolata (`%TEMP%/backoffice_xlsx_drafts/` e `%TEMP%/backoffice_gsheet_drafts/`), **cronologia step-by-step persistente (`Ctrl+Z` / `Ctrl+Y`)** anche tra modifiche utente e agente, pulsante **`Scarta bozza`** (`#btnDiscardDraft`) e conferma definitiva solo con **`Ctrl+S`**.
- **Funzionalità interfaccia Fluent UI (`#107c41`)**:
  - Formattazione testo (B/I/U), allineamenti, colori sfondo/testo, formati numerici (`€ #,##0.00`, `0.0%`, `#,##0.00`).
  - Barra formule **`#formulaBar`** con ricalcolo immediato a catena (`=SUM`, `=AVERAGE`, riferimenti cella).
  - Gestione righe, colonne, resizer e fogli multipli (Sheet Tabs).
- **Motore backend (`docx_preview_sidecar/universal_xlsx_engine.py`)**:
  - Preservazione font, colori esadecimali, bordi e formule originali.
  - Salvataggio transazionale con **Blocco Salva-Vita Anti-Svuotamento** (rifiuta payload con 0 fogli o 0 celle).

## 2. Editing Rapido Safe Draft (`POST :3016/api/sheet/ops`) & Modifica Python (`openpyxl`)
- **Percorso PRIMARIO su file APERTO (`[BACKOFFICE_ACTIVE_PREVIEW | view=excel]`) — 1 sola chiamata**:
  Usa `POST http://127.0.0.1:3016/api/sheet/ops` (con `file`, `sheet` e array `ops`: `set_cells`, `write_range`, `copy_paste`/`propagate_formula`, `format_range`, `clear_range`, `insert_rows`/`delete_rows`, `insert_cols`/`delete_cols`, `add_sheet`, `rename_sheet`, `find_replace`). Esegue automaticamente flush bozza, shift riferimenti formula, preserva stili e altri fogli, aggiorna la cronologia `Ctrl+Z` e notifica la griglia via SSE senza toccare il file su disco. Per ispezione compatta: `GET http://127.0.0.1:3016/api/sheet/inspect?file=<path>&sheet=<nome>&range=<A1:J11>`.
- **Percorso SECONDARIO (script `openpyxl` complessi o file CHIUSO)**:
  - **File APERTO**: se `clientDirty`/`user_dirty`/`draftPendingSync`, esegui prima `python tools/active_context.py --json --flush-draft` e modifica **SEMPRE** `workingPath` (`.draft.xlsx`), **mai** il file originale su disco. Salva con `openpyxl` atomico (`tmp` + `os.replace`): la griglia si aggiorna via SSE in modalità bozza non salvata. Ricorda brevemente `Ctrl+S` per salvare e `Ctrl+Z` per annullare.
- **File CHIUSO (nessuna sessione aperta)**:
  - Modifica direttamente il file reale con salvataggio atomico (`tmp` + `os.replace`, creando copia `.bak` di sicurezza) e restituisci il link `sidecar://`.
1. Apri sempre con `openpyxl.load_workbook(path, data_only=False)` per **preservare le formule** (non usare `data_only=True` se devi risalvare!).
2. Clona lo stile delle celle adiacenti (`copy(cell.font)`, `copy(cell.fill)`, `copy(cell.border)`, `copy(cell.alignment)`, `cell.number_format`).
3. Per file `.csv`, usa il modulo standard `csv` con `encoding="utf-8-sig"` e rileva il delimitatore (`;` vs `,`) tipico di Excel italiano.
4. Per template aziendali già formattati, preferisci sempre `python tools/template_filler.py fill <template.xlsx> --data <dati.json> --out <out.xlsx>`.

## 3. Confronto Affiancato (Split-View)
Per riconciliazioni o confronti tra due fogli o tra Excel e fatture/banca:
```markdown
👉 **[Apri Confronto Split-View: <fileA> vs <fileB>](sidecar://backoffice-suite/docx_preview/?left=<fileA>&right=<fileB>)**
```
