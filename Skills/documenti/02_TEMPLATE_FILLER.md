---
name: template-filler
description: Compilazione deterministica di template Word (.docx) ed Excel (.xlsx) tramite tools/template_filler.py ({{TAG}} e righe dinamiche {{item.*}}) e creazione standard di nuovi modelli riutilizzabili da file finiti (reverse templating + proposta proattiva).
---

# Sotto-Skill 02: Template Word & Excel (`tools/template_filler.py`)

> **Hub di riferimento**: [`../SKILL_DOCX_COWORKING.md`](../SKILL_DOCX_COWORKING.md) | **Excel**: [`../SKILL_EXCEL_SHEETS_COWORKING.md`](../SKILL_EXCEL_SHEETS_COWORKING.md)

Per generare preventivi, contratti, perizie, lettere di sollecito o fatture da modelli grafici aziendali — oppure per ricavare nuovi modelli riutilizzabili da documenti già compilati — usa [`tools/template_filler.py`](../../tools/template_filler.py).

## 1. Sintassi dei Segnaposto
- **Campi Singoli (scalari)**: `{{NOME_CAMPO}}` in `UPPER_SNAKE_CASE` (es. `{{CLIENTE}}`, `{{P_IVA}}`, `{{DATA}}`, `{{NUMERO_PREVENTIVO}}`, `{{TOTALE}}`). Il motore sostituisce il segnaposto preservando font, corpo, colore, spaziatura ed evidenziazioni originali del run XML o della cella Excel.
- **Righe Tabellari Dinamiche (1-a-N)**: sintassi a **dot-notation** sulla riga modello, ad es.:
  `{{item.codice}}`, `{{item.descrizione}}`, `{{item.quantita}}`, `{{item.prezzo_unitario}}`, `{{item.importo}}` *(sono riconosciuti anche `<chiave_lista>.<campo>`, `riga.<campo>` e `row.<campo>`; non servono marcatori `{{#...}}` / `{{/...}}`)*.
  Il compilatore clona la riga modello per ogni elemento della lista JSON, mantenendo bordi, sfondi, allineamenti, altezze e riallineando automaticamente eventuali celle unite (`merged_cells`) sotto la tabella Excel.
- **Nota Valute / Numeri in Excel**: sulle celle che hanno già un `number_format` (es. `#,##0.00 "€"`), passa valori numerici nel payload (es. `450`, non `"€ 450,00"`) per preservare i tipi numerici ed evitare simboli valuta doppi.

## 2. Comandi CLI
```powershell
# 1. Ispezione segnaposto presenti in un template .docx o .xlsx
python tools/template_filler.py inspect <template.docx_o_xlsx> [--json]

# 2. Compilazione singola (--data accetta JSON inline o percorso file .json; --data-file alias esplicito)
python tools/template_filler.py fill <template.docx> --data <dati.json_o_stringa> --out <documento_compilato.docx> [--dry-run] [--json]

# 3. Compilazione batch in serie (N documenti da lista JSON o CSV; --records alias --data-list)
python tools/template_filler.py batch <template.docx> --records <lista_clienti.json> --out-dir <cartella_output> [--pattern <nome_{{TAG}}.docx>] [--json]
```

## 3. Creazione Template da File Finito (Reverse Templating) & Proposta Proattiva

### Quando proporlo proattivamente (Zero-Tech)
L'utente medio non conosce il termine *"template"*. Quando chiede di rifare un documento partendo da uno esistente (*"fammi un altro preventivo uguale a quello per Rossi, ma per Bianchi"*, *"aggiorna questo contratto/DDT/listino per un nuovo cliente"*) oppure gestisce documenti ricorrenti, **porta prima a termine la richiesta** e poi proponi brevemente in italiano da ufficio (zero gergo tecnico):

> *"Se usi spesso questo tipo di documento, posso ricavarne un modello riutilizzabile già pronto: la prossima volta ti basterà darmi i dati del nuovo cliente e lo compilo in un attimo mantenendo intatta la tua grafica. Vuoi che te lo prepari?"*

### Procedura Standard in 4 Passi
1. **Analisi & Mappatura**: leggi il file finito con `read_file` (`.docx` con `page_text`; `.xlsx` con `data` + `formulas`). Separa gli elementi **fissi** (logo, intestazione aziendale, condizioni generali, formule) dai campi **variabili** (anagrafica cliente, data, numero, righe tabellari, totali). In caso di campi dubbi, mostra prima una breve tabella di mappatura all'utente per conferma.
2. **Convenzioni Tag**:
   - Campi scalari: `{{UPPER_SNAKE_CASE}}` (es. `{{CLIENTE}}`, `{{P_IVA}}`, `{{DATA}}`, `{{NUMERO_PREVENTIVO}}`, `{{TOTALE}}`).
   - Colonne di righe ripetibili: `{{item.lower_snake_case}}` (es. `{{item.codice}}`, `{{item.descrizione}}`, `{{item.quantita}}`, `{{item.prezzo_unitario}}`, `{{item.importo}}`).
3. **Generazione Copia Modello (mai sovrascrivere l'originale)**:
   - Salva sempre una nuova copia (es. `template_<tipo>.docx`/`.xlsx` o `<nome>_template.<ext>`).
   - **Word (`.docx`)**: modifica via `python-docx` (script temporaneo in `scratch/`, poi rimosso) preservando `rPr`, header/footer, immagini e bordi; per tabelle multi-riga trasforma la 1ª riga dati nella riga modello `{{item.*}}` e rimuovi le righe dati 2..N lasciando intestazione e riga totale intatte.
   - **Excel (`.xlsx`)**: apri con `openpyxl.load_workbook(path, data_only=False)`; sostituisci solo i valori variabili preservando `number_format`, font, bordi, riempimenti e formule; per tabelle multi-riga mantieni 1 sola riga modello `{{item.*}}`, rimuovi le righe extra riallineando eventuali `merged_cells` e formule sotto la tabella.
4. **Validazione Obbligatoria**:
   - Esegui `python tools/template_filler.py inspect <nuovo_template> --json` e verifica 0 tag rotti (e `detected_dynamic_collections: ["item"]` se tabellare).
   - Esegui un `read_file` di controllo sul modello generato.
   - Consegna con link `sidecar://` e `bo_file_card`, elencando in italiano semplice i campi pronti per le compilazioni future.

## 4. Apertura Istantanea nella Suite
- **Singolo documento**: `👉 **[Visualizza ed Edita in Word A4](sidecar://backoffice-suite/docx_preview/?file=<documento_compilato.docx>)**` (oppure `Excel Grid` per `.xlsx`).
- **Batch multi-file (2+ documenti)**: usa `sidecar://backoffice-suite/docx_preview/...` **solo per il file principale** e `http://127.0.0.1:3016/?file=...` per gli altri. Disponi **sempre** ogni link come **elenco puntato** (`- 👉 **[...](...)**`) oppure separato da **una riga vuota** (mai due link consecutivi senza riga vuota o elenco, che verrebbero stampati inline).
- Abbina **`bo_file_card`** (`{ "path": "<percorso_assoluto_locale>" }`) per file nuovi creati ex-novo (non già aperti in anteprima).
