# Playbook Gestionali PMI Italia (NESSUNA Interfaccia COM Live)

> **STOP — REGOLA ZERO RISPARMIO TURNI**: I principali gestionali italiani **NON espongono server COM live** (`GetActiveObject` / `New-Object` falliscono sempre). **NON** tentare chiamate a vuoto su `cu_script(mode:"com_eval")` o `com_inspect` contro questi software.

## 1. Gestionali SENZA COM Live
- **TeamSystem**: Gamma Enterprise/Sprint, Alyante, TeamSystem Digital / TS Studio
- **Zucchetti**: Ad Hoc Revolution/Enterprise, Infinity, Mago4 / Mago.net
- **Danea**: Easyfatt (Win32) | **Passepartout**: Mexal / Mexal Web
- **Buffetti**: eBridge / Gestione Aziendale | **SaaS**: Fatture in Cloud, Aruba Fatturazione, Fattura24, Invoicex

## 2. Decision Ladder Corretta (Al Posto di COM)

| Tipo Gestionale | Esempi | Strumento Corretto |
| :--- | :--- | :--- |
| **Cloud / Web** | TeamSystem Digital, Zucchetti Infinity, Fatture in Cloud, Mexal Web | **Browser (`chrome-devtools-mcp`)** o **API REST / export ufficiali** |
| **Desktop Windows** | Gamma/Alyante, Ad Hoc, Mago4, Danea Easyfatt, Mexal client, Buffetti | **Livello 1 UIA2/MSAA**: `cu_observe` ➔ `cu_inspect` (diff-first) ➔ `cu_run` con DSL `ops` v2 (`focus_stolen: false`) |
| **Griglie Legacy non-UIA** | Tabelle Delphi/VB6/PowerBuilder (vecchi moduli Gamma/Ad Hoc/Mexal) | **Livello 2 controllato**: `cu_screenshot(crop:...)` / `cu_inspect(mode:"ocr")` + `cu_run(atomic_physical: true)` solo dove UIA manca |

## 3. Pipeline Ibrida Consigliata (Export ➔ L0A / COM a Valle)
Se il gestionale supporta **Esporta** (XML FatturaPA, CSV, `.xlsx`, PDF):
1. Usa browser o UIA `cu_run` solo per esportare su disco (scadenzario, registro fatture, distinta).
2. Elabora a **Livello 0A** (Python, SQLite, Sidecar `:3016`, `PROC-xxx`) o via ricette COM a valle:
   - Fogli aperti ➔ `excel_live` / `libreoffice_calc` | Lettere/contratti ➔ `word_live` / `libreoffice_writer`
   - Bozze email/solleciti ➔ `outlook_live` (o Mail Bridge / `.eml` `:3016`) | Scansioni ➔ `wia_scanner`

## 4. Safe Drafts Policy (TASSATIVA — RISCHIO FISCALE/BANCARIO)
Nei gestionali contabili/fiscali vige **Safe Drafts by Default (Tier 2)**:
- **Fermati SEMPRE alla bozza / anteprima / carrello** e verifica con `cu_inspect` o `snapshot_after: true`.
- **DIVIETO ASSOLUTO** (senza conferma umana out-of-band su `StopOverlay` o `PROC-xxx` autorizzata) di confermare:
  - **Invio SDI / Fattura Elettronica** (FatturaPA);
  - **Registrazioni contabili definitive** (prima nota, chiusure, storni);
  - **Liquidazioni IVA, F24, invii telematici Entratel/AdE**;
  - **Invio definitivo distinte SEPA / RiBa / pagamenti** o **cancellazione anagrafiche/fatture/movimenti**.

## 5. Checklist Rapida (Modelli Flash)
1. Identifica **Web** (browser MCP) vs **Desktop Win32** (`cu_observe` ➔ `cu_inspect`).
2. Controlla se esiste già un **export CSV/XML/Excel** (o `shell_explorer` `SelectedItems()`) prima di toccare la UI.
3. Raggruppa `>= 2` azioni in un solo `cu_run` con DSL `ops` v2 (`wait_el`/`expect`).
4. Consegna la **bozza pronta** indicando chiaramente quale conferma finale spetta all'utente.
