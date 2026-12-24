---
name: docx-coworking
description: Hub rapido per editing live di documenti di testo Word (.docx) tramite tools/docx_edit.py (--live optimistic refresh <25ms) e router verso Google Docs, Excel/Sheets, PDF, Template, OOXML avanzato e moduli della suite :3016.
---

# Skill: Word (`.docx`) & Documenti di Testo — Hub Rapido

> **Principio**: usa sempre **in 1 solo comando** `tools/docx_edit.py --live` per le modifiche standard sui `.docx` aperti (feedback visivo ottimistico `<25ms`, patch OOXML chirurgica ~200–400ms, zero script ad-hoc). Per domini specialistici (PDF, Excel/Sheets, Template, OOXML complesso, FatturaPA/SEPA/SQLite) apri la sotto-skill corrispondente nella tabella **Router** in fondo.

---

## 1. Fast Live-Edit in 1 Comando (`tools/docx_edit.py --live`)

- Solo stdlib in modalità `--live` (`POST http://127.0.0.1:3016/api/docx/ops`): gestisce automaticamente **flush bozza → optimistic refresh in anteprima → patch OOXML atomica → riconciliazione silenziosa** (o rollback automatico se 0 match/errore).
- Preserva `<w:hyperlink>`/`r:id`, stili, margini, `xml:space="preserve"`, virgolette/apostrofi tipografici (`’`↔`'`, `“`/`”`↔`"`), e gestisce in sicurezza `w:val="0"`.
- Restituisce `modified_preview` nel JSON (testo + run `bold`/`italic` dei paragrafi modificati): **zero script di verifica XML extra**.
- Se `:3016` è offline, aggiungi `--file <percorso.docx>` per fallback locale automatico.

### Operazioni universali (`--op`)
| `--op` | Uso principale | Parametri chiave |
| :--- | :--- | :--- |
| `format_text` | Formatta/rimuove stile su parole o interi paragrafi/run | `--find`, `--bold/--no-bold`, `--italic/--no-italic`, `--underline/--no-underline`, `--strike/--no-strike`, `--color`, `--highlight`, `--font-name`, `--font-size` |
| `replace_text` | Sostituisce testo preservando lo stile del run | `--find`, `--replace` (+ stili opzionali) |
| `replace_paragraph` | Sostituisce l'intero testo del paragrafo preservando `w:pPr`/`w:rPr` | `--text` (+ `--section`/`--contains`/`--equals`/`--paragraph-index`) |
| `insert_paragraph` | Clona il paragrafo ancora e inserisce prima/dopo | `--text`, `--position before|after` |
| `delete_paragraph` | Elimina il/i paragrafi target | `--section`/`--contains`/`--equals`/`--paragraph-index` |
| `edit_table_cell` | Modifica testo e/o stile cella preservando bordi/shading | `--table`, `--row`, `--col` (o `--contains`), `--text` |

### Scope & filtri (universali)
- **Scope**: `--section "<titolo>"` *(+ `--include-heading` per includere il titolo stesso)*, `--contains "<testo>"` *(ripetibile: 2+ valori = OR)*, `--equals "<testo>"`, `--paragraph-index <N>`, `--occurrence all|first|last`, `--selection` *(usa selezione live)*, `--all-document` *(obbligatorio per modifiche sull'intero documento senza filtri)*, `--case-insensitive`, `--no-tables`, `--include-hyperlinks`.
- **Regola di targeting**: quando la richiesta cita già righe/passaggi (`> ...`), usa **sempre** `--contains "..."` (ripetibile per più righe) o `--section "..."` / `--find "..."` (con `--file "<path>"` se noto); riserva `--selection` **solo** se l'utente chiede di modificare "la selezione" senza citare testo.

### Esempi one-liner
```powershell
# Metti in corsivo una ragione sociale o una frase specifica preservando eventuali link
python tools/docx_edit.py --live --op format_text --section "Oggetto del contratto" --find "Studio Bianchi S.r.l." --italic

# Riscrivi/accorcia un paragrafo
python tools/docx_edit.py --live --op replace_paragraph --section "Condizioni di pagamento" --contains "bonifico" --text "Pagamento a 30 giorni data fattura."

# Inserisci una nuova riga subito dopo un paragrafo esistente
python tools/docx_edit.py --live --op insert_paragraph --section "Attività incluse" --contains "Consegna finale" --position after --text "Assistenza post-vendita di 12 mesi."

# Batch multi-operazione (in PowerShell 5.1 usa --ops-stdin per non perdere le virgolette!)
@'
[{"op":"replace_text","find":"vecchio","replace":"nuovo"},{"op":"format_text","section":"Oggetto","find":"nuovo","bold":true}]
'@ | python tools/docx_edit.py --live --ops-stdin
```

---

## 2. Protocollo Working Draft & Lettura
1. **Modifica standard** → chiama direttamente `python tools/docx_edit.py --live ...` (non serve `active_context.py` né chiedere `Ctrl+S` se il badge mostra `● Modificato`).
2. **Lettura su documento pulito** → `read_file` diretto sul `.docx` indicato (zero `--flush-draft`).
3. **Lettura di modifiche manuali non ancora salvate**, **formattazione condizionata sullo stile esistente dei run** o **ristrutturazioni OOXML complesse** (es. righe tabella, XML avanzato) → esegui `python tools/active_context.py --json --flush-draft` (~80ms, `--sidecar-only` default), lavora su `working_path` e consulta [`documenti/03_OOXML_AVANZATO.md`](./documenti/03_OOXML_AVANZATO.md).
4. **Consegna**: restituisci sempre il link di anteprima (normalizzando `\` → `/`, spazi → `%20`, mai `file:///`):
   ```markdown
   👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**
   ```
   Per file nuovi/consegnati abbina **`bo_file_card`** (`{ "path": "<percorso_assoluto_locale>" }`). Ricorda brevemente `Ctrl+S` per salvare e `Ctrl+Z` per annullare.

---

## 3. Router Sotto-Skill (Carica SOLO quella che ti serve)

| Dominio | Quando aprirla | File |
| :--- | :--- | :--- |
| **Google Docs & Slides** | Documenti/presentazioni Cloud (`gdoc`, CLI `/gdocs`, sync, 3-way merge) | [`SKILL_GDOCS_COWORKING.md`](./SKILL_GDOCS_COWORKING.md) |
| **Excel / CSV (locale)** | Fogli di calcolo `.xlsx`/`.csv`, `excel_editor.html`, `openpyxl` | [`SKILL_EXCEL_SHEETS_COWORKING.md`](./SKILL_EXCEL_SHEETS_COWORKING.md) |
| **Google Sheets (Cloud)** | Fogli Cloud (`gsheet`, CLI `/gsheets`, `FORMULA`, Detached OAuth) | [`SKILL_GSHEETS_COWORKING.md`](./SKILL_GSHEETS_COWORKING.md) |
| **PDF Studio, Generazione & Vision** | Creare PDF (`pdf_generator.py` / `pymupdf.Story`), editare PDF, `pdf_vision_prep.py` | [`documenti/01_PDF_STUDIO_E_GENERAZIONE.md`](./documenti/01_PDF_STUDIO_E_GENERAZIONE.md) |
| **Template Word & Excel** | Compilazione `{{TAG}}` / `{{#RIGHE}}` con `tools/template_filler.py` | [`documenti/02_TEMPLATE_FILLER.md`](./documenti/02_TEMPLATE_FILLER.md) |
| **OOXML Avanzato** | Deep XML cloning, `<w:hyperlink>`/`.rels`, `w:del`, `universal_docx_engine.py` | [`documenti/03_OOXML_AVANZATO.md`](./documenti/03_OOXML_AVANZATO.md) |
| **Moduli Suite & Architettura `:3016`** | FatturaPA, SEPA, SQLite, EML/ICS/VCF, HTML, Split-View, SSE, watchdog | [`documenti/04_SUITE_MODULI_E_ARCHITETTURA.md`](./documenti/04_SUITE_MODULI_E_ARCHITETTURA.md) |
