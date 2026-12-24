---
name: template-filler
description: Compilazione deterministica di template Word (.docx) ed Excel (.xlsx) tramite tools/template_filler.py con segnaposto {{TAG}} e sezioni dinamiche {{#RIGHE}}...{{/RIGHE}}.
---

# Sotto-Skill 02: Compilazione Deterministica Template (`tools/template_filler.py`)

> **Hub di riferimento**: [`../SKILL_DOCX_COWORKING.md`](../SKILL_DOCX_COWORKING.md) | **Excel**: [`../SKILL_EXCEL_SHEETS_COWORKING.md`](../SKILL_EXCEL_SHEETS_COWORKING.md)

Per la generazione automatica di preventivi, contratti, perizie, lettere di sollecito o fatture a partire da modelli grafici aziendali senza degradare la qualità tipografica, usa [`tools/template_filler.py`](../../tools/template_filler.py).

## 1. Sintassi dei Segnaposto
- **Campi Singoli**: `{{NOME_CAMPO}}` (es. `{{CLIENTE}}`, `{{DATA_DOCUMENTO}}`, `{{IBAN}}`, `{{TOTALE_COMPLESSIVO}}`). Il motore sostituisce il segnaposto preservando font, corpo, colore, spaziatura ed evidenziazioni originali del run XML o della cella Excel.
- **Sezioni Tabellari Dinamiche (Multi-Riga)**: `{{#RIGHE}}` ... `{{/RIGHE}}` *(o `{{#LINEE}}` ... `{{/LINEE}}`)*.
  In una riga di tabella Word o Excel, la presenza di `{{#TAG}}` nella prima cella e `{{/TAG}}` nell'ultima istruisce il compilatore a clonare profondamente la riga per ogni elemento della lista JSON, popolando le colonne (`{{CODICE}}`, `{{DESCRIZIONE}}`, `{{PREZZO}}`, `{{IVA}}`) e mantenendo bordi, sfondi, allineamenti e formule.

## 2. Comandi CLI
```powershell
# 1. Ispezione segnaposto presenti in un template .docx o .xlsx
python tools/template_filler.py inspect <template.docx_o_xlsx> [--json]

# 2. Compilazione singola con payload JSON (--data stringa/file o --data-file)
python tools/template_filler.py fill <template.docx> --data <dati.json> --out <documento_compilato.docx> [--dry-run] [--json]

# 3. Compilazione batch in serie (N documenti da lista JSON o CSV; --records alias --data-list)
python tools/template_filler.py batch <template.docx> --records <lista_clienti.json> --out-dir <cartella_output> [--pattern <nome_{{TAG}}.docx>] [--json]
```

## 3. Apertura Istantanea nella Suite
- **Singolo documento**: `👉 **[Visualizza ed Edita in Word A4](sidecar://backoffice-suite/docx_preview/?file=<documento_compilato.docx>)**` (oppure `Excel Grid` per `.xlsx`).
- **Batch multi-file (2+ documenti)**: usa `sidecar://backoffice-suite/docx_preview/...` solo per il file principale e `http://127.0.0.1:3016/?file=...` per gli altri.
- Abbina sempre la card **`bo_file_card`** (`{ "path": "<percorso_assoluto_locale>" }`) per ogni file consegnato.
