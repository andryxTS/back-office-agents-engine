---
name: docx-coworking
description: Hub rapido per editing live di documenti di testo Word (.docx) tramite Mirror HTML semantico (edit_file nativo) e tools/docx_edit.py per operazioni massive/file chiusi, piu' router verso Google Docs, Excel/Sheets, PDF, Template, OOXML avanzato e moduli della suite :3016.
---

# Skill: Word (`.docx`) & Documenti di Testo — Hub Rapido

> **Principio**: per i documenti `.docx` aperti in anteprima, modifica direttamente il **Mirror HTML semantico** (`<doc>__<hash>.mirror.html`) con **`edit_file` nativo** (zero shell, zero flag CLI, diff chirurgico OOXML per `id`). Usa `tools/docx_edit.py` per sostituzioni massive su documenti lunghi o per `.docx` non aperti.

---

## 1. Metodo Primario: Mirror HTML Semantico (`edit_file` nativo)

La sidecar `:3016` mantiene automaticamente un file specchio ultra-pulito in `%TEMP%/backoffice_docx_drafts/<doc>__<hash>.mirror.html`, dove **1 blocco = 1 riga** con `id` 1:1 sui nodi OOXML:

```html
<!-- docx-mirror v1 | doc="contratto.docx" | rev=2 | keep id="pN" / id="tN_rR_cC"; new <p>/<tr> without id clones sibling style -->
<h1 id="p0">1. Oggetto del contratto</h1>
<p id="p1" data-list="1"><b><i>Verificare </i></b>documentazione tecnica</p>
<table id="t0">
<tr id="t0_r0"><td id="t0_r0_c0"><b>Voce</b></td><td id="t0_r0_c1"><b>Esito</b></td></tr>
</table>
<p id="p18">Contatto: <span data-c="#1E3A8A">Studio Bianchi S.r.l.</span> (<a data-rid="rId5">info@esempio.it</a>)</p>
```

### Come navigare documenti lunghi
- Usa `Indice sezioni (righe)` già fornito dall'hook (`L142-L198 "..."`) e chiama `read_file(..., StartLine=..., EndLine=...)` **solo** sulla sezione interessata (mai dump integrali di centinaia di pagine).
- Se la selezione utente è già inclusa nello snippet ` ```html ` dell'hook, puoi chiamare **`edit_file` direttamente** senza `read_file` aggiuntivo.

### Regole di editing (`edit_file` → sync automatico)
- **Preserva sempre `id="pN"` / `id="tN_rR_cC"`**: i blocchi non modificati non vengono nemmeno toccati nell'OOXML (margini, header/footer, immagini, commenti e relazioni restano intatti).
- **Tag inline supportati**: `<b>` (`<strong>`), `<i>` (`<em>`), `<u>`, `<s>` (`<del>`), `<span data-c="#RRGGBB" data-hl="yellow" data-font="Calibri" data-sz="12">`, `<mark>`, `<a data-rid="rIdN">` (preserva link originale), `<a href="https://...">` (crea nuovo hyperlink).
- **Aggiungere**: inserisci una nuova riga `<p>...</p>` (o `<h2>...</h2>` o `<tr><td>...</td></tr>`) **senza `id`** nel punto desiderato; eredita automaticamente lo stile del fratello adiacente (la sidecar assegna il nuovo `id` al termine del sync).
- **Eliminare**: rimuovi l'intera riga `<p id="pN">...</p>` o `<tr id="t0_rR">...</tr>`.
- **Sincronizzazione automatica**: appena `edit_file` salva il `.mirror.html`, la sidecar applica il diff chirurgico su `.draft.docx` e aggiorna l'anteprima dal vivo. Per `Ctrl+Z` / `Ctrl+S` il flusso resta identico.

---

## 2. Metodo Secondario: `tools/docx_edit.py` (Bulk & File Chiusi)

Usa `tools/docx_edit.py` quando devi fare:
- **sostituzioni massive** su documenti enormi (es. aggiornare un anno/sigla ovunque);
- **modifiche su `.docx` non aperti** in anteprima (`--file <percorso.docx>`).

| `--op` | Uso principale | Parametri chiave |
| :--- | :--- | :--- |
| `format_text` | Formatta/rimuove stile su parole o paragrafi | `--find`, `--bold/--no-bold`, `--italic/--no-italic`, `--underline/--no-underline`, `--strike/--no-strike`, `--color`, `--highlight`, `--font-name`, `--font-size` |
| `replace_text` | Sostituisce testo preservando lo stile del run | `--find`, `--replace` |
| `replace_paragraph` | Sostituisce l'intero testo preservando `w:pPr` | `--text` (+ `--section`/`--contains`/`--equals`/`--paragraph-index`) |
| `insert_paragraph` | Clona il paragrafo ancora e inserisce prima/dopo | `--text`, `--position before|after` |
| `delete_paragraph` | Elimina il/i paragrafi target | `--section`/`--contains`/`--equals`/`--paragraph-index` |
| `edit_table_cell` | Modifica testo/stile cella preservando bordi | `--table`, `--row`, `--col` (o `--contains`), `--text` |

```powershell
# Sostituzione rapida su documento chiuso
python tools/docx_edit.py --file "D:/Documenti/contratto.docx" --op replace_text --find "2025" --replace "2026" --all-document
```

> **Tip Windows PowerShell 5.1**: per operazioni batch JSON evita `--ops-json '[...]'` inline (PowerShell rimuove le virgolette doppie); usa sempre `--ops-stdin` via here-string verbatim (`@'...'@ | python tools/docx_edit.py --file "<path>" --ops-stdin`) oppure `--ops-file <file.json>`. Con `--live`, passa anche `--file "<path>"` se il percorso è già noto.

---

## 2-bis. Creazione Documenti Strutturati da Zero (`.docx` + `.pdf`) — `tools/doc_builder.py`

Per creare **da zero** documenti aziendali strutturati (preventivi, offerte, relazioni, report, verbali, lettere, schede tecniche, ordini) — soprattutto quando servono **sia `.docx` sia `.pdf`** coerenti tra loro — usa **`tools/doc_builder.py`** con una singola specifica JSON compatta (scritta in `scratch/` con `write_file`, mai `Set-Content`, oppure via `--spec-stdin`) invece di scrivere script `python-docx` / HTML ad-hoc:

```powershell
# Schema rapido blocchi/temi
python tools/doc_builder.py schema --json

# Generazione 1-step di DOCX + PDF + PNG di verifica visiva (senza lasciare .bak)
python tools/doc_builder.py build --spec "<scratch>/spec.json" --docx "<out.docx>" --pdf "<out.pdf>" --vision-dir "<scratch>/vision" --no-backup --json
```

- **Temi (`theme.style`)**: `corporate` (default blu navy), `modern`, `classic`, `warm`, `emerald` (con override colori e `compact: true|false`).
- **Blocchi (`blocks[]`)**: `info_grid`, `heading`, `paragraph`, `bullets`, `numbered`, `callout`, `kpi_row`, `table` (celle testo o `{title, subtitle}`), `summary_split` (note/IBAN a sx + totali a dx), `key_value`, `signatures`, `divider`, `spacer`, `page_break`. Inline: `**grassetto**`, `*corsivo*`, `\n`.

---

## 3. Protocollo Working Draft & Consegna
1. **Modifica standard su `.docx` aperto** → `edit_file` sul `.mirror.html` indicato dall'hook (non serve `active_context.py`).
2. **Lettura su documento pulito** → `read_file` sul `.docx` o direttamente sul `.mirror.html` (più compatto, solo le righe utili).
3. **Ristrutturazioni OOXML complesse** (margini, sezioni, header/footer, XML avanzato) → `python tools/active_context.py --json --flush-draft` e consulta [`documenti/03_OOXML_AVANZATO.md`](./documenti/03_OOXML_AVANZATO.md).
4. **Consegna**: restituisci sempre il link di anteprima (normalizzando `\` → `/`, spazi → `%20`, mai `file:///`):
   ```markdown
   👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**
   ```
   Per ogni nuovo file `.docx` creato, esportato, salvato su disco o consegnato, chiama **sempre** anche `bo_file_card` (come ultimo tool call isolato prima della risposta) oltre al link `sidecar://`; puoi ometterla solo durante micro-edit iterativi sulla bozza live già aperta in anteprima Word A4. Ricorda brevemente `Ctrl+S` per salvare e `Ctrl+Z` per annullare.

---

## 4. Router Sotto-Skill (Carica SOLO quella che ti serve)

| Dominio | Quando aprirla | File |
| :--- | :--- | :--- |
| **Google Docs & Slides** | Documenti/presentazioni Cloud (`gdoc`, CLI `/gdocs`, sync, 3-way merge) | [`SKILL_GDOCS_COWORKING.md`](./SKILL_GDOCS_COWORKING.md) |
| **Excel / CSV (locale)** | Fogli di calcolo `.xlsx`/`.csv`, `excel_editor.html`, `openpyxl` | [`SKILL_EXCEL_SHEETS_COWORKING.md`](./SKILL_EXCEL_SHEETS_COWORKING.md) |
| **Google Sheets (Cloud)** | Fogli Cloud (`gsheet`, CLI `/gsheets`, `FORMULA`, Detached OAuth) | [`SKILL_GSHEETS_COWORKING.md`](./SKILL_GSHEETS_COWORKING.md) |
| **PDF Studio, Generazione & Vision** | Creare PDF (`pdf_generator.py` / `pymupdf.Story`), editare PDF, `pdf_vision_prep.py` | [`documenti/01_PDF_STUDIO_E_GENERAZIONE.md`](./documenti/01_PDF_STUDIO_E_GENERAZIONE.md) |
| **Template Word & Excel** | Compilazione (`{{TAG}}` / `{{item.*}}`) e creazione modelli da file finiti (reverse templating + proposta proattiva) con `tools/template_filler.py` | [`documenti/02_TEMPLATE_FILLER.md`](./documenti/02_TEMPLATE_FILLER.md) |
| **OOXML Avanzato** | Deep XML cloning, `<w:hyperlink>`/`.rels`, `w:del`, `universal_docx_engine.py` | [`documenti/03_OOXML_AVANZATO.md`](./documenti/03_OOXML_AVANZATO.md) |
| **Moduli Suite & Architettura `:3016`** | FatturaPA, SEPA, SQLite, EML/ICS/VCF, HTML, Split-View, SSE, watchdog | [`documenti/04_SUITE_MODULI_E_ARCHITETTURA.md`](./documenti/04_SUITE_MODULI_E_ARCHITETTURA.md) |
