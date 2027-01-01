---
name: pdf-studio-e-generazione
description: Sotto-skill per Universal PDF Studio (:3016), creazione PDF canonica (tools/pdf_generator.py + pymupdf.Story) e preparazione vision/manipolazione pagine (tools/pdf_vision_prep.py).
---

# Sotto-Skill 01: PDF Studio, Generazione Canonica & Vision

> **Hub di riferimento**: [`../SKILL_DOCX_COWORKING.md`](../SKILL_DOCX_COWORKING.md)

## 1. Universal PDF Studio (`pdf_editor.html` & `universal_pdf_engine.py`)
Per i documenti `.pdf`, la suite su `:3016` offre uno studio completo di consultazione, annotazione e modifica basato su PyMuPDF:
- **Titlebar Acrobat Red (`#b30b00`)**: selettore documenti PDF, indicatore stato modifiche (`● Salvato` / `● Modifiche non salvate`), ricarica e salva.
- **Ribbon Toolbar**:
  - **Pan (`#toolPan`)**: scorrimento fluido.
  - **Modifica Testo (`#toolTextEdit`)**: modifica righe di testo in-place (redazione ottica automatica e reinserimento con stesso font, corpo e colore).
  - **Compila Moduli (`#toolFormFill`)**: compilazione interattiva di AcroForms (Text, Checkbox, Choice).
  - **Evidenzia (`#toolHighlight`)**: evidenziazione colorata.
  - **Oscura GDPR (`#toolRedact`)**: copertura opaca permanente per dati sensibili (CF, IBAN, indirizzi).
  - **Timbro Ufficiale (`#toolStamp`)**: `APPROVATO` verde, `BOZZA` ambra, `PAGATO` blu, `RISERVATO` rosso.
  - **Ruota Pagina (`#toolRotate`)**: rotazione a passi di 90°.
  - **Zoom & Adatta**: controllo zoom e adattamento larghezza.
- **Desk A4 Multi-Pagina**: rendering a 150 DPI con overlay SVG interattivo.
- **Motore Backend (`universal_pdf_engine.py`)**: ispezione blocchi testo/bounding box/AcroForms/metadati e salvataggio atomico con backup automatico.

## 2. Creazione PDF da Zero — Standard Canonico (`tools/pdf_generator.py` + `pymupdf.Story`)
> 🛑 **DIVIETO DI PROBING LIBRERIE PDF**: **NON** sondare `reportlab`, `weasyprint`, `fpdf`, `xhtml2pdf`, `wkhtmltopdf` o simili — non fanno parte dello stack. L'unico motore standard della suite (PC Windows locale e VM Linux remota) è **`pymupdf` (`Story` HTML+CSS → PDF)** tramite [`tools/pdf_generator.py`](../../tools/pdf_generator.py), con supporto UTF-8 nativo (accenti italiani e `€`), tabelle HTML/GFM, immagini locali (`--base-dir`), orientamento `portrait`/`landscape`, intestazione/piè di pagina e numerazione pagine.

```powershell
# Verifica rapida motore canonico (opzionale)
python tools/pdf_generator.py check --json

# Da file HTML con numeri pagina e header/footer
python tools/pdf_generator.py render --html-file doc.html --out output.pdf --title "Titolo" --page-numbers --header "Azienda S.r.l." --footer "Riservato" --json

# Da file Markdown (convertitore GFM pure-Python integrato)
python tools/pdf_generator.py render --md-file report.md --out report.pdf --page-numbers --json

# Orientamento orizzontale e immagini relative da una cartella base
python tools/pdf_generator.py render --html-file tabella.html --out tabella.pdf --orientation landscape --base-dir ./assets --json
```

> [!NOTE]
> **Garanzie automatiche & buone pratiche CSS (`pymupdf.Story`)**:
> - L'Engine incorpora automaticamente **`SuiteSans`** TrueType (baseline Regular/Bold allineata), comprime il PDF con **`subset_fonts()` + `deflate`**, converte **`width: XX%` e `<colgroup>`** in `pt` compensati `content-box` (rimuovendo `<colgroup>`), auto-proporziona le colonne delle tabelle Markdown/HTML prive di larghezze esplicite e impagina il **footer a larghezza piena** su una sola riga.
> - Nelle tabelle custom usare sempre **`border-collapse: collapse`** (evitare `border-collapse: separate`, `border-spacing` e margini negativi); sui layout editoriali multi-pagina curati verificare sempre il risultato con `pdf_vision_prep.py export-vision` + `read_file`.

*Consegna*: dopo la creazione di un PDF fornire sempre:
- `👉 **[Visualizza <nome.pdf>](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**` *(sola lettura rapida; tasto `✏️ Modifica PDF` on-demand)*
- card inline **`bo_file_card`** (`{ "path": "<percorso_assoluto_locale>" }`).

## 3. Preparazione Vision & Manipolazione Pagine (`tools/pdf_vision_prep.py`)
Per PDF scansionati, layout grafici complessi o **documenti lunghi (`> 150` pagine)**: evitare dump testuali integrali nel contesto LLM; filtrare in-memory per sezione oppure renderizzare selettivamente le pagine mirate e ispezionare i PNG con `read_file` multimodale nativo (vietato OCR esterno).

- **Naming deterministico**: `export-vision` salva `<out_dir>/<stem>_p<NNN>.<ext>` (pagina 1-based zero-padded a 3 cifre, es. `fattura.pdf` pag. 1 → `<out_dir>/fattura_p001.png`; default `--out-dir`: `scratch/vision_pages/`, `--format`: `png`).
- **Pattern 1-turno**: passare `--out-dir <dir_assoluto>` (es. `<appDataDir>/brain/<conversation-id>/scratch/vision_pages`) e accodare `read_file("<dir_assoluto>/<stem>_p001.png")` nello stesso turno subito dopo `run_command`.

```powershell
# Rendering pagine in PNG/JPG per ispezione visiva multimodale (alias: render-pages)
python tools/pdf_vision_prep.py export-vision <doc.pdf> [--dpi 150] [--pages 1-3,5] [--out-dir <dir>] [--json]

# Ispezione strutturale testo, pagine e layout (alias: extract-text-layout)
python tools/pdf_vision_prep.py inspect <doc.pdf> [--json]

# Estrazione intervallo pagine o split singolo (--each)
python tools/pdf_vision_prep.py split <doc.pdf> [--pages 1-3] [--out <estratto.pdf>] [--each]

# Rotazione pagine (90, 180, 270 gradi)
python tools/pdf_vision_prep.py rotate <doc.pdf> --angle 90 [--pages 1,3] [--out <ruotato.pdf>]
```
