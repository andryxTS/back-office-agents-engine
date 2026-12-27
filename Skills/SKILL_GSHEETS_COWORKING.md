---
name: gsheets-coworking
description: Guida operativa completa per il coworking collaborativo su Google Sheets, visualizzazione (Docked In-IDE vs affiancamento Antigravity 2.0), protocollo di autenticazione Detached OAuth & Clean Handoff (zero dipendenza da Chrome/DevTools e zero blocco dell'interfaccia/turni di Antigravity), e gestione avanzata dati con la CLI ufficiale gsheets.
---

# Skill: Coworking Collaborativo su Google Sheets

> [!IMPORTANT]
> **Setup Iniziale & Provisioning Multi-PC**: Per l'installazione su un nuovo PC, la configurazione iniziale del progetto Google Cloud, la generazione dei token permanenti e il setup dell'infrastruttura locale (Sidecar, Docking, Bridge AHK), fare riferimento alla Master Skill:
> 👉 [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md)

Questa skill definisce il flusso operativo per consentire all'agente di lavorare a quattro mani con l'utente sui fogli di calcolo cloud (**Google Sheets**), eliminando qualsiasi automazione visiva della GUI (vietati clicker e screenshot casuali) e garantendo operazioni deterministiche, veloci e a zero attrito.

---

## 0. ⚡ Editing Rapido in Safe Draft su Foglio Aperto (`POST :3016/api/sheet/ops`)

Quando il foglio Google Sheets è **già aperto** nella Finestra di anteprima (`[BACKOFFICE_ACTIVE_PREVIEW | view=gsheet]`), **usa sempre in 1 sola chiamata locale** `POST http://127.0.0.1:3016/api/sheet/ops` invece di lanciare la CLI `gsheets` più volte:
- Applica modifiche in **bozza sicura locale** (`%TEMP%/backoffice_gsheet_drafts/`) con **ricalcolo immediato**, **cronologia step-by-step (`Ctrl+Z`/`Ctrl+Y`)**, pulsante **Scarta bozza** e aggiornamento live in anteprima.
- **Zero scritture premature su Google Cloud**: il foglio reale viene aggiornato solo quando l'utente preme **`Ctrl+S`** (push chirurgico diff cella-per-cella che **salta i fogli non toccati**).
- Per ispezioni rapide del foglio attivo (metadati `gid`, `usedRange`, `headerRange`, `headers`, celle): `GET http://127.0.0.1:3016/api/sheet/inspect?sheetId=<ID>&sheet=<nome>&range=<A1:J11>`.

```powershell
# Esempio one-shot: propaga formula in orizzontale + formatta intestazione in corsivo (solo foglio attivo)
$body = @{
  sheetId = "<SHEET_ID>"
  sheet   = "Ordini"
  ops = @(
    @{ op = "copy_paste"; from = "A11"; to = "B11"; mode = "all" }
    @{ op = "format_range"; range = "A1:J1"; italic = $true }
  )
} | ConvertTo-Json -Depth 6
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:3016/api/sheet/ops" -ContentType "application/json" -Body $body -TimeoutSec 10
```

Operazioni supportate da `ops`: `set_cells`, `write_range`, `copy_paste` / `propagate_formula` (`mode: "all"|"formula"|"value"|"format"` con shift automatico riferimenti e `$`), `format_range` (chirurgico: `bold`, `italic`, `underline`, `strike`, `color`, `bg`, `align`, `num_format`, `wrap_text`), `clear_range`, `insert_rows`, `delete_rows`, `insert_cols`, `delete_cols`, `add_sheet`, `rename_sheet`, `find_replace`.

---

## 1. 🔌 Motore Google Sheets: Plugin Ufficiale `/gsheets` (Fogli Chiusi / Cloud Diretto)

Tutte le operazioni di lettura, scrittura, formattazione, formule, tabelle, filtri, grafici ed esportazione sono delegate alla CLI ufficiale:

> 👉 **CLI Ufficiale**: `gsheets` (script sorgente: `%USERPROFILE%\.gemini\config\plugins\gsheets\skills\gsheets\scripts\gsheets.cmd` o `$GSHEETS` in PATH).  
> Guida di riferimento comandi: Skill `gsheets` (`%USERPROFILE%\.gemini\config\plugins\gsheets\skills\gsheets\SKILL.md`).

### Regole Fondamentali di Esecuzione:
1. **Verifica Presenza nel PATH**:
   Se `gsheets` non è ancora registrato nel PATH dell'agente, eseguire una prima volta:
   ```powershell
   & "$env:USERPROFILE\.gemini\config\plugins\gsheets\skills\gsheets\scripts\gsheets.cmd" auth status
   ```
   Tutte le chiamate successive usano direttamente `gsheets`.
2. **Scrittura al Minimo Raggio Utile**:
   Mai sovrascrivere un intero foglio per modificare poche celle. Sovrascrivere solo il range target per non alterare formule, convalide e formattazioni esistenti.
3. **Divieto di Operazioni Distruttive Non Esplicitamente Richieste**:
   `mutate delete-sheet`, `mutate delete-rows`, `mutate delete-cols`, `mutate clear` e in particolare `mutate delete` (che distrugge l'intero file) sono categoricamente vietate senza autorizzazione esplicita dell'utente.

---

## 2. 🔑 Autenticazione & Gestione Token (Protocollo "Detached OAuth: Idle & Wakeup via send_message")

> ⚠️ **LEZIONE CRITICA SULL'INTERFACCIA DI ANTIGRAVITY**: Se un subagente avvia un comando di background bloccante (come `gsheets auth login`) e rimane attivo o in stato `waiting_for_dependents`, l'interfaccia di Antigravity considera il turno **ancora in corso** (`1 subagent running`). Di conseguenza, **NON invia la notifica sonora/desktop di completamento all'utente**, lasciandolo all'oscuro del fatto che l'agente ha bisogno del suo click.  
> Inoltre, l'utente è libero di usare qualsiasi browser (Brave, Chrome, Firefox, Edge, ecc.): è tassativamente vietato pilotare forzatamente Chrome con DevTools o tentare automazioni GUI invasive.

### 2.1 Verifica Preventiva dello Stato di Login
Prima di eseguire qualsiasi comando operativo su uno spreadsheet:
```powershell
gsheets auth status
```
- Se l'output contiene `Logged in as <email>`, procedere immediatamente con le operazioni sui dati.
- Se l'output segnala `Not logged in` o token non presente, attivare immediatamente il **Protocollo Detached OAuth: Idle & Wakeup via send_message**.

### 2.2 Protocollo Risolutivo "Detached OAuth: Idle & Wakeup via send_message"
Quando è richiesto il login:

1. **Avvio come Processo di Sistema Operativo Distaccato (Detached Process)**:
   Il subagente **NON deve** avviare il processo come task figlio bloccante né restare appeso in `waiting_for_dependents`.
   Il processo di autenticazione deve essere avviato come processo di sistema operativo completamente distaccato tramite PowerShell `Start-Process`, con reindirizzamento dello standard output su un file di log in `scratch/`:
   ```powershell
   Start-Process -FilePath "cmd.exe" -ArgumentList "/c gsheets auth login --timeout 15m" -RedirectStandardOutput "scratch/oauth_login.log" -RedirectStandardError "scratch/oauth_login_err.log" -WindowStyle Hidden
   ```
2. **Estrazione Istantanea dell'URL dal File di Log**:
   Attendere 1-2 secondi (il tempo necessario al demone locale di avviare il listener HTTP su porta casuale o 8080) e leggere `scratch/oauth_login.log` per estrarre l'URL OAuth generato:
   `https://accounts.google.com/o/oauth2/v2/auth?...&redirect_uri=http%3A%2F%2F127.0.0.1%3A<PORTA>%2F...`
3. **Divieto di Automazione DevTools o Browser Forzato**:
   L'utente è libero di usare il browser preferito e potrebbe non avere finestre Chrome aperte. È TASSATIVAMENTE vietato tentare di pilotare Chrome via `chrome-devtools-mcp` o lanciare browser forzati.
4. **Relay Immediato all'Orchestratore di Livello 1 (`send_message`)**:
   Il subagente invia immediatamente un `send_message` all'Orchestratore di Livello 1 contenente:
   - Notifica che è richiesta l'autenticazione OAuth per Google Sheets;
   - Il link Markdown cliccabile pronto per l'utente:
     `👉 [Clicca qui per autorizzare l'accesso a Google Sheets](<URL_OAUTH_ESTRATTO>)`
   - Lo stato di avanzamento e i dati in memoria (che rimangono preservati nel contesto del subagente);
   - L'indicazione che il subagente entra in stato **IDLE** in attesa del messaggio di sblocco dall'Orchestratore.
5. **Transizione Automatica in IDLE (Preservazione Contesto & Sblocco Notifiche)**:
   - **TASSATIVO**: Il subagente conclude il turno smettendo di chiamare tool (stop calling tools). **NON si auto-termina / non viene killato**, rimanendo vivo in memoria nello stato `idle`.
   - **Effetto sull'Interfaccia**: L'Orchestratore riceve il messaggio, risponde all'utente nella chat principale esponendo il link e conclude il proprio turno. Poiché nessun subagente è in esecuzione attiva (`running`), Antigravity rileva tutti gli agenti a riposo ed **emette tempestivamente la notifica sonora/desktop di sistema all'utente**.
6. **Autorizzazione Utente nel Browser**:
   L'utente legge il messaggio, clicca sul link nel suo browser abituale e concede i consensi. Il demone OS distaccato riceve la callback su `http://127.0.0.1:<PORTA>/` e salva il file `token.json`.
7. **Wakeup Diretto via `send_message` (Zero Perdita di Contesto)**:
   L'utente scrive semplicemente "Fatto" (o conferma l'avvenuto login). L'Orchestratore **NON spawna un nuovo subagente**, bensì risveglia lo stesso subagente tramite:
   `send_message(Recipient: <subagent_conversation_id>, Message: "Autenticazione completata con successo, procedi.")`
   Il subagente si riattiva istantaneamente con tutte le variabili, memorie e piani di lavoro intatti nel suo contesto, verifica `gsheets auth status` e prosegue senza alcuna discontinuità.

### 2.3 Regola Tassativa sull'Isolamento dei Token
- **DIVIETO ASSOLUTO di copiare `token.json` da un plugin all'altro**:
   Non tentare mai di copiare `plugin_data/gdocs/token.json` in `plugin_data/gsheets/token.json`. Sebbene condividano lo stesso `client_id`, i token OAuth contengono scope strettamente separati (`spreadsheets` vs `documents`). Un token di Docs su Sheets genererà errori `403 Forbidden: Insufficient Permission`.

---

## 3. 🖥️ Visualizzazione & Coworking: Riconoscimento Ambiente

### Scenario A: In Antigravity IDE (Docked Overlay Centrale)
1. **Docking al Millimetro**:
   - Incastonare il foglio Google Sheets tra la sidebar e la chat eseguendo:
     `python open_doc.py "https://docs.google.com/spreadsheets/d/<SPREADSHEET_ID>/edit#gid=<GID>"`
   - Brave/Chrome si posiziona in modalità `--app` a filo perfetto nello spazio centrale dell'editor con `Always-On-Top`.
2. **Lavoro Simultaneo**:
   - L'utente visualizza le celle in tempo reale al centro dell'IDE.
   - L'agente esegue letture, scritture e formattazioni tramite la CLI `gsheets`. Il foglio si aggiorna all'istante a video sul monitor dell'utente.

### Scenario B: In Antigravity 2.0 (Webview Grid Cloud Suite `sidecar://` / HTTP `:3016` + Live Sync SSE)
In Antigravity 2.0 l'utente dispone della griglia Google Sheets integrata direttamente nella **Unified Back-Office Suite (`sidecar://backoffice-suite/docx_preview/` / `:3016`)** con l'editor interattivo **Google Sheets Cloud (`sheets_editor.html`)**, utilizzabile direttamente nella Finestra di anteprima in Antigravity (Auxiliary Pane) o nel browser e collegato in tempo reale ai veri fogli Google Sheets nel Cloud senza richiedere un secondo demone:

1. **Architettura Google Sheets Cloud integrata in `:3016`**:
   - **Demone Unificato HTTP + SSE (`docx_preview_sidecar/server.mjs`)**: Attivo in background a zero finestre (`MainWindowHandle == 0`) sulla porta **`3016`** tramite il task pianificato `AntigravityWordServer` (`launch_hidden.pyw`).
   - **Motore Python Cloud Sync (`gcloud_sync_engine.py`)**:
     * `pull_gsheet(sheet_id)`: Legge via Google Sheets API v4 (`includeGridData=True`) tutti i tab del foglio, i valori formattati, le formule sottostanti (`=SUM(...)`, `=C4*D4`, `=IF(...)`), i colori, gli allineamenti e le larghezze colonne.
     * `push_gsheet(sheet_id, payload)`: Al salvataggio con **`Ctrl+S`** (o pulsante *☁️ Salva su Google Sheets*), applica il **Blocco Salvavita Anti-Svuotamento** (rifiuta se `0` celle valorizzate), crea eventuali nuovi tab e aggiorna il Google Sheet reale con `spreadsheets.values.batchUpdate` (`valueInputOption="USER_ENTERED"`), facendo valutare e salvare nativamente tutte le formule da Google Sheets.
   - **Griglia Fluent UI, Barra Formula `fx` e Resize Colonne Libero**:
     * Toolbar multi-riga responsiva (`flex-wrap: wrap`, zero scrollbar orizzontali anche a `500px`), barra della formula `#formulaBar`, motore di ricalcolo istantaneo client-side, tab multi-foglio in basso e **ridimensionamento colonne libero** (trascinando il bordo dell'intestazione è possibile sia allargare sia stringere qualsiasi colonna fino a `28px`, troncando visivamente il testo lungo con `text-overflow: ellipsis` come su Excel/Google Sheets nativo).

2. **Pre-Flight Check Proattivo (`:3016`) & Link Cliccabile al 100%**:
   - Verificare che il server Suite `:3016` risponda:
     ```powershell
     try { (Invoke-RestMethod -Uri "http://127.0.0.1:3016/api/health" -TimeoutSec 2).ok } catch { $false }
     ```
   - Se offline, avviarlo in modalità Zero-Window:
     ```powershell
     schtasks /run /tn "AntigravityWordServer"
     ```
   - **Protocollo Link (`sidecar://` vs `:3016`)**:
     * **Singolo foglio / documento principale** *(default — auto-apre automaticamente nella Finestra di anteprima in Antigravity senza clic utente e senza `POST /api/navigate`)*:
       👉 **[Apri e Modifica su Google Sheets Cloud Grid](sidecar://backoffice-suite/docx_preview/?gsheet=<SHEET_ID>)**
       *(sostituendo `<SHEET_ID>` con l'ID estratto dall'URL `docs.google.com/spreadsheets/d/<SHEET_ID>/edit`)*
     * **Liste multi-file (2+ fogli/documenti nella stessa risposta), link secondari o esterni**: usare `http://127.0.0.1:3016/?gsheet=<SHEET_ID>` per tutti i documenti secondari (o per l'intera lista), evitando sovrascritture ripetute del pannello laterale. Divieto assoluto di link `file:///` e di URL grezzi o duplicati in chiaro.

3. **Coworking a 4 Mani & Live Hot-Reload Bidirezionale (SSE)**:
   - **Modifiche Utente ➔ Cloud**: L'utente modifica celle/formule nella griglia web e preme **`Ctrl+S`**. Le modifiche vengono salvate sul vero Google Sheet nel Cloud (`USER_ENTERED`).
   - **Modifiche Agente ➔ Webview Utente**: Quando l'agente aggiorna il foglio tramite CLI (`gsheets mutate ...`) o API REST, il poller SSE su `:3016` (o una chiamata a `POST http://127.0.0.1:3016/api/notify-change` con `{"id": "<sheetId>", "type": "gsheet"}`) notifica istantaneamente la webview tramite `/api/events` (`cloud_changed`), aggiornando la griglia a video senza ricaricare la pagina.

---

## 4. 📊 Ricettario & Sintassi Avanzata della CLI `gsheets`

### 4.1 Lettura Dati (`readonly`)
- **Lettura Range**:
  ```powershell
  gsheets readonly read <ID> 'Sheet1!A1:D10' --json
  ```
- **Lettura Formule Sottostanti (non solo valori calcolati)**:
  ```powershell
  gsheets readonly read <ID> 'Sheet1!A1:D10' --value-render-option FORMULA --json
  ```
- **Lettura Integrale di Tutti i Fogli**:
  ```powershell
  gsheets readonly read-all <ID> --json
  ```
- **Estrazione Link Markdown e Smart Chips (People / File / Rich Links)**:
  ```powershell
  gsheets readonly read-links <ID> 'Sheet1!A1:D10' --json
  # oppure flag --markdown-links su lettura range
  gsheets readonly read <ID> 'Sheet1!A1:D10' --markdown-links --json
  ```
  *(Converte i link e gli smart chips in formato `[Testo](URL)` o `mailto:`).*
- **Metadati, Fogli e Tabelle Strutturate**:
  ```powershell
  gsheets readonly info <ID> --json
  gsheets readonly list-sheets <ID> --json
  ```
- **Diagnostica Profonda di Cella (Errori, Tipi, Dipendenze)**:
  ```powershell
  gsheets readonly inspect-cell <ID> 'Sheet1!B4' --json
  ```

### 4.2 Scrittura Dati (`mutate`)
- **Scrittura Valori Multi-Riga**:
  Separatore riga pipe `|` o newline `\n`:
  ```powershell
  gsheets mutate write <ID> 'Sheet1!A1:B2' "Nome,Cognome|Mario,Rossi"
  gsheets mutate write <ID> 'Sheet1!A1:B2' $'Nome,Cognome\nMario,Rossi'
  ```
- **Escape Virgole nei Testi**:
  Per inserire una virgola in un testo di cella, anteporre il backslash: `\,` (es. `"Rossi\, Mario"`).
- **Append Righe in Fondo**:
  ```powershell
  gsheets mutate append <ID> 'Sheet1!A1' "Valore 1,Valore 2,Valore 3"
  ```
- **Trova e Sostituisci Globale**:
  ```powershell
  gsheets mutate find-replace <ID> --find "Vecchio" --replace "Nuovo"
  ```

### 4.3 Formattazione, Colori & Layout (`mutate format` vs `mutate raw-batch`)
> ⚠️ **Limiti reali della CLI `gsheets` (evita round-trip `--help`)**:
> - `mutate format` supporta **solo** `--bold`, `--align`, `--bg-color`, `--fg-color`, `--wrap` (**NON** supporta `--italic`, `--underline`, `--num-format`).
> - `mutate formula-fill` propaga **solo in verticale** (lungo una colonna), **non** in orizzontale (`A11 -> B11`).
> - Per `italic`, `underline`, `numberFormat` o propagazioni orizzontali con preservazione degli stili esistenti su fogli **chiusi** (non aperti in anteprima), usa **`gsheets mutate raw-batch <ID> --file <scratch.json>`** in 1 solo comando PowerShell:

```powershell
# Esempio one-shot raw-batch (copyPaste orizzontale + corsivo preservando bold/colori)
$tmp = Join-Path $env:TEMP "gs_batch_$([guid]::NewGuid().ToString('N')).json"
Set-Content -Path $tmp -Encoding utf8 -Value @'
{
  "requests": [
    {
      "copyPaste": {
        "source": { "sheetId": 0, "startRowIndex": 10, "endRowIndex": 11, "startColumnIndex": 0, "endColumnIndex": 1 },
        "destination": { "sheetId": 0, "startRowIndex": 10, "endRowIndex": 11, "startColumnIndex": 1, "endColumnIndex": 2 },
        "pasteType": "PASTE_NORMAL"
      }
    },
    {
      "repeatCell": {
        "range": { "sheetId": 0, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 10 },
        "cell": { "userEnteredFormat": { "textFormat": { "italic": true } } },
        "fields": "userEnteredFormat.textFormat.italic"
      }
    }
  ]
}
'@
gsheets mutate raw-batch <ID> --file $tmp --json
Remove-Item $tmp -ErrorAction SilentlyContinue
```

- **Attenzione alle Coordinate**: `mutate format` richiede `--sheet-id` (GID numerico) e coordinate zero-based a indici interi, NON la notazione A1:
  ```powershell
  gsheets mutate format <ID> --sheet-id 0 --start-row 0 --end-row 1 --start-col 0 --end-col 5 --bold --align CENTER --bg-color "#1a73e8" --fg-color "#ffffff"
  ```
- **Bordi Cella**:
  ```powershell
  gsheets mutate borders <ID> --sheet-id 0 --style SOLID --color "#cccccc"
  ```
- **Larghezza Colonne e Autosize**:
  ```powershell
  gsheets mutate set-col-width <ID> --sheet-id 0 --start-col 0 --end-col 1 --pixels 180
  gsheets mutate autosize <ID> --sheet-id 0 --start-col 0 --end-col 5
  ```
- **Congelamento Righe/Colonne (Freeze Panes)**:
  ```powershell
  gsheets mutate freeze <ID> --sheet-id 0 --rows 1 --cols 0
  ```
- **Formattazione Condizionale**:
  ```powershell
  gsheets mutate conditional-format <ID> --sheet-id 0 --start-row 1 --end-row 50 --start-col 2 --end-col 3 --condition NUMBER_GREATER --value "100" --color "#d9ead3"
  ```

### 4.4 Formule e Riempi Serie (`formula-fill` & `smart-fill`)
- **Propagazione Formule con Riferimenti Relativi**:
  ```powershell
  gsheets mutate formula-fill <ID> --range 'Sheet1!C2:C20' --formula "=A2*B2"
  ```
  *(Adatta automaticamente gli indici relativi riga per riga: `=A3*B3`, `=A4*B4`, ecc.).*
- **Smart Fill Automatico**:
  ```powershell
  gsheets mutate smart-fill <ID> 'Sheet1!B2'
  ```

### 4.5 Batch Operations (`mutate batch`)
Per eseguire più operazioni in una singola chiamata atomica:
```json
[
  {"op": "read",   "range": "Sheet1!A1:B2"},
  {"op": "write",  "range": "Sheet1!A1",     "data": [["ID", "Stato"]]},
  {"op": "append", "range": "Sheet1!A1",     "data": [["101", "Attivo"]]},
  {"op": "clear",  "range": "Sheet1!C1:C10"}
]
```
> [!IMPORTANT]
> Il campo per i dati è tassativamente `"data"` (array bidimensionale `[[...]]`). L'uso di `"values"` causa errore immediato di parsing JSON.

### 4.6 Tabelle Strutturate Native & Filtri
Google Sheets supporta tabelle native tipizzate con header e filtri automatici:
- **Creazione Tabella Strutturata**:
  ```powershell
  gsheets mutate add-table <ID> "CatalogoProdotti" 'Sheet1!A1:E20'
  ```
- **Aggiornamento Raggio Tabella**:
  ```powershell
  gsheets mutate update-table <ID> "CatalogoProdotti" 'Sheet1!A1:E50'
  ```
- **Viste Filtro Personalizzate**:
  ```powershell
  gsheets mutate add-filter-view <ID> "FiltroUrgente" --sheet-id 0
  ```

### 4.7 Esportazione Multiformato
- **Esportazione Foglio o Tab Specifico**:
  ```powershell
  gsheets readonly export <ID> scratch/dati.csv --format csv --sheet "Sheet2"
  gsheets readonly export <ID> scratch/foglio.xlsx --format xlsx
  gsheets readonly export <ID> scratch/documento.pdf --format pdf
  ```
- **Esportazione Immagine (Anteprima Rapida)**:
  ```powershell
  gsheets readonly export <ID> scratch/anteprima.png --format png --page 1
  ```

---

## 5. 📋 Checklist Operativa per gli Agenti

Quando ricevi un task su Google Sheets:
1. [ ] **Verifica Login**: Esegui `gsheets auth status`. Se non autenticato, attiva il Protocollo Detached OAuth: Idle & Wakeup via send_message (Sezione 2.2): avvia il demone distaccato con `Start-Process`, estrai l'URL da `scratch/oauth_login.log`, invialo via `send_message` all'Orchestratore con i dati di contesto e termina il turno per andare in IDLE e far emettere la notifica desktop/sonora all'utente. Alla conferma, l'Orchestratore ti risveglierà via `send_message` mantenendo intatto il contesto.
2. [ ] **Mappatura Foglio**: Estrai l'ID del foglio e il GID target dall'URL. Se non conosci la struttura, lancia `gsheets readonly info <ID> --json` per ottenere titoli, GID e dimensioni di ogni tab.
3. [ ] **Lettura Mirata**: Leggi solo il range necessario con `--json`. Se ti servono le formule, aggiungi `--value-render-option FORMULA`.
4. [ ] **Scrittura Atomica e Raggio Minimo**: Scrivi solo i dati richiesti senza cancellare o alterare altre colonne/righe.
5. [ ] **Reporting Chiaro**: Mostra all'utente il link diretto al foglio aggiornato e riepiloga le celle modificate.
