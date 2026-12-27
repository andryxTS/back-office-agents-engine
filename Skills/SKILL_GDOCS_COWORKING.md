---
name: gdocs-coworking
description: Guida operativa per il coworking collaborativo a quattro mani su Google Docs e Google Slides, visualizzazione (Docked In-IDE vs affiancamento Antigravity 2.0), avvio automatico proattivo del Sidecar :3055 e integrazione con il plugin ufficiale /gdocs.
---

# Skill: Coworking Collaborativo su Google Docs & Slides

> [!IMPORTANT]
> **Setup Iniziale & Provisioning Multi-PC**: Per l'installazione su un nuovo PC, la configurazione iniziale del progetto Google Cloud, la generazione dei token permanenti e il setup dell'infrastruttura locale (Sidecar, Docking, Bridge AHK), fare riferimento alla Master Skill:
> 👉 [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md)

Questa skill definisce il flusso operativo per consentire all'agente di lavorare a quattro mani con l'utente sui documenti cloud (**Google Docs** e **Google Slides**), eliminando qualsiasi automazione visiva della GUI (vietati clicker e screenshot).

---

## 1. 🔌 Motore Documenti: Plugin Ufficiale `/gdocs`

Per tutte le operazioni di lettura, scrittura, formattazione, tabelle, immagini, commenti, esportazione e sincronizzazione Markdown su **Google Docs**, **NON duplicare comandi né logiche proprietarie**:

> 👉 **Fai riferimento esclusivo al plugin ufficiale**: Skill `gdocs` (`%USERPROFILE%\.gemini\config\plugins\gdocs\skills\gdocs\SKILL.md`)  
> CLI Tool: `%USERPROFILE%\.gemini\config\plugins\gdocs\skills\gdocs\scripts\gdocs.cmd` (o `$GDOCS` in PATH)

### Principali capacità delegate al plugin:
- **Lettura & Info**: `gdocs readonly read <docId>`, `gdocs readonly info <docId>`
- **Modifiche & Sostituzioni**: `gdocs mutate replace <docId> --find "..." --replace "..."`, `mutate append`, `mutate insert`
- **Sincronizzazione Markdown**: `gdocs mutate sync <docId> file.md` (3-way merge bidirezionale!), `readonly pull`, `mutate import-md`
- **Tabelle, Immagini & Stili**: `mutate insert-table`, `mutate insert-image-from-file`, `mutate format-text`
- **Commenti & Revisioni**: `mutate add-comment`, `mutate reply-comment`, `readonly list-revisions`
- **Esportazione**: `gdocs readonly export <docId> --format pdf|docx|txt|md|png`

*(Non inserire qui descrizioni dettagliate dei singoli comandi del plugin: consulta direttamente la documentazione del plugin per garantire allineamento alle versioni e agli aggiornamenti futuri).*

---

## 2. 🖥️ Visualizzazione & Coworking (`Antigravity 2.0 Standalone`)

A differenza del plugin CLI headless, la suite supporta il coworking visivo collaborativo su **Antigravity 2.0 Standalone** tramite la **Finestra di anteprima in Antigravity** (`sidecar://backoffice-suite/docx_preview/?gdoc=<DOC_ID>` / `:3016`) con sync bidirezionale Cloud A4 (`gcloud_sync_engine.py`).

---

### Scenario A: In Antigravity IDE (Modalità Incastonata "Docked Overlay")
Nell'IDE l'utente beneficia della massima integrazione visiva nello spazio di lavoro:
1. **Finestra Incastonata al Millimetro**:
   - Eseguendo `python open_doc.py <doc_alias_o_id>` (oppure tramite scorciatoia `Alt + D` / bottone StatusBar `Apri Docs`), lo script `open_doc.py` *(legacy archiviato)* rileva i divisori dell'IDE in ~25ms.
   - Lancia Brave/Chrome in modalità `--app` e incastona la finestra con `Always-On-Top` perfettamente nello spazio centrale dell'editor.
2. **Auto-Selection Bridge Trasparente (`docs_selection_bridge.ahk` — *legacy archiviato*)**:
   - Quando l'utente evidenzia del testo con il mouse su Google Docs o Slides, il bridge cattura la selezione (ripristinando la clipboard in 15ms) e mostra il badge `💬 Invia all'Agente`.
   - Tramite SSE invia l'estratto direttamente nel prompt dell'agente: `SELEZIONE: «<testo>»\n\n`.
3. **Gestione del Prompt con Selezione**:
   - Se l'estratto tra caporali `«...»` è univoco: applicare subito la modifica con il plugin `gdocs`.
   - Se ambiguo o incompleto: interrogare `GET http://127.0.0.1:3055/selection` per prelevare il testo integrale.

---

### Scenario B: In Antigravity 2.0 (Webview A4 Cloud Suite `sidecar://` / HTTP `:3016` + Live Sync SSE)
In Antigravity 2.0 (dove non si applicano gli script di docking geometrico AHK dell'IDE), l'utente dispone della visualizzazione Google Docs integrata direttamente nella **Unified Back-Office Suite (`sidecar://backoffice-suite/docx_preview/` / `:3016`)**, che permette di aprire, visualizzare e modificare i veri documenti Google Docs direttamente nella Finestra di anteprima in Antigravity (Auxiliary Pane) o nel browser in formato **Foglio A4 WYSIWYG** con sincronizzazione bidirezionale reale sul Cloud senza richiedere un demone separato:

1. **Architettura Google Docs integrata in `:3016`**:
   - **Demone Unificato HTTP + SSE (`docx_preview_sidecar/server.mjs`)**: Server Node.js attivo in background a zero finestre (`MainWindowHandle == 0`) sulla porta **`3016`**, gestito tramite Windows Task Scheduler (`AntigravityWordServer` / `launch_hidden.pyw`).
   - **Motore Python Cloud Sync (`gcloud_sync_engine.py`)**:
     * `pull_gdoc(doc_id)`: Scarica in tempo reale il documento da Google Docs/Drive API (`files().export(mimeType='text/html')` + metadati `revisionId` e `modifiedTime` da Docs API v1), preservando stili, tabelle, elenchi e formattazione su foglio A4.
     * `push_gdoc(doc_id, html, title)`: Al salvataggio con **`Ctrl+S`** (o pulsante *☁️ Salva su Google Cloud*), applica il **Blocco Salvavita Anti-Svuotamento** (rifiuta scritture con `< 10` caratteri) e aggiorna il Google Doc reale **in-place** tramite `drive.files().update` mantenendo invariato il `doc_id`.
   - **Toolbar WYSIWYG Responsiva Multi-Riga**:
     * Progettata con `flex-wrap: wrap` per adattarsi senza alcuno scroll orizzontale anche a pannelli stretti (`480px–600px`), con selettore rapido dei documenti Cloud, barra per incollare qualsiasi URL/ID Google Docs, creazione nuovo documento Cloud (`➕ Nuovo`) e selettore zoom (`Adatta larghezza` / `100%`).

2. **Pre-Flight Check Proattivo del Demone (`:3016`) & Link Cliccabile al 100%**:
   - Prima di fornire il link all'utente, verificare che la porta `3016` sia attiva:
     ```powershell
     try { (Invoke-RestMethod -Uri "http://127.0.0.1:3016/api/health" -TimeoutSec 2).ok } catch { $false }
     ```
   - Se offline, avviare il demone Zero-Window tramite Task Scheduler:
     ```powershell
     schtasks /run /tn "AntigravityWordServer"
     ```
   - **Protocollo Link (`sidecar://` vs `:3016`)**:
     * **Singolo documento / documento principale** *(default — auto-apre automaticamente nella Finestra di anteprima in Antigravity senza clic utente e senza `POST /api/navigate`)*:
       👉 **[Apri e Modifica su Google Docs Cloud A4](sidecar://backoffice-suite/docx_preview/?gdoc=<DOC_ID>)**
       *(sostituendo `<DOC_ID>` con l'ID estratto dall'URL `docs.google.com/document/d/<DOC_ID>/edit`)*
     * **Liste multi-file (2+ documenti nella stessa risposta), link secondari o esterni**: usare `http://127.0.0.1:3016/?gdoc=<DOC_ID>` per tutti i documenti secondari (o per l'intera lista), evitando sovrascritture ripetute del pannello laterale. Divieto assoluto di link `file:///` e di URL grezzi o duplicati in chiaro.

3. **Coworking a 4 Mani & Live Hot-Reload Bidirezionale (SSE)**:
   - **Modifiche Utente ➔ Cloud**: L'utente modifica il testo o le tabelle nel foglio A4 (`:3016`) e preme **`Ctrl+S`**. Il documento viene sincronizzato istantaneamente sul vero Google Doc nel Cloud; l'agente può leggerlo subito con `gdocs readonly read <docId>` o `/api/gdoc/pull`.
   - **Modifiche Agente ➔ Webview Utente**: Quando l'agente modifica il Google Doc tramite CLI (`gdocs mutate ...`) o API REST, il poller SSE in background su `:3016` (o una chiamata esplicita a `POST http://127.0.0.1:3016/api/notify-change` con `{"id": "<docId>", "type": "gdoc"}`) invia l'evento SSE `cloud_changed` alla webview, che ricarica automaticamente il foglio A4 a video!

---

## 3. 🚀 Avvio Automatico Proattivo del Sidecar (:3055) & Selection Bridge

Su **Antigravity 2.0** non sono presenti bottoni nella barra di stato come nell'IDE. Pertanto, l'avvio del server e del bridge di selezione è regolato dalla seguente **direttiva proattiva per l'agente**:

### 🤖 Direttiva Obbligatoria per l'Agente:
Non appena l'utente:
- Richiede di visualizzare o modificare un documento Google Docs o presentazione Slides;
- Condivide un URL `docs.google.com/...` o un document ID;
- Usa il comando o menzione `/gdocs`;

L'agente deve **automaticamente e silenziosamente**:
1. **Eseguire il ping di verifica** sul demone locale:
   ```powershell
   try { (Invoke-RestMethod -Uri "http://127.0.0.1:3055/health" -TimeoutSec 1).status } catch { "offline" }
   ```
2. **Avviare immediatamente il demone se offline**:
   - Invoca `run_command` con:
     `CommandLine: "python -u docs_sidecar.py"`, `IsDaemon: true`, `WaitMsBeforeAsync: 1500`.
3. **Verificare e avviare il Bridge AHK se non attivo**:
   - Se il processo AutoHotkey non è in esecuzione, lanciare in background:
     `Start-Process "docs_selection_bridge.ahk"`
4. **Completare l'azione richiesta senza chiedere conferme all'utente**.

### ⚡ Launcher Rapido Utente (`start_coworking.cmd`):
Per l'avvio manuale rapido (da terminale o con doppio clic prima di iniziare la sessione di lavoro):
- File: `start_coworking.cmd` *(legacy archiviato)*
- Esegue in 1 secondo il controllo e l'avvio congiunto sia di `docs_sidecar.py` (porta 3055) sia di `docs_selection_bridge.ahk`.

---

## 4. 📊 Supporto Esteso: Google Slides (Non coperto dal plugin `gdocs`)

Poiché il plugin ufficiale `gdocs` è focalizzato esclusivamente sui documenti di testo Google Docs, per **Google Slides** manteniamo la gestione diretta tramite REST API:

1. **Visualizzazione**:
   - `python open_doc.py slide` (o scorciatoia `Alt + S` / bottone StatusBar `Apri Slide`).
2. **Editing via REST API**:
   - Endpoint: `POST https://slides.googleapis.com/v1/presentations/{presentationId}:batchUpdate`
   - Scope richiesto: `https://www.googleapis.com/auth/presentations`
   - Modifiche testuali atomiche con `replaceAllText` o `insertText`.
3. **Rigenerazione Token & Recovery `invalid_grant`**:
   - I token `token.json` (Docs/Slides) e `gmail_token.json` usano auto-refresh offline. In caso di errore `invalid_grant` o necessità di ri-autenticazione per Docs/Slides, eseguire `python -u auth_gdocs.py` (listener locale porta `8085`) completando il flusso di consenso descritto nella Fase 2 di [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md).

---

## 5. ⚡ Pattern Risolutivi One-Shot: Best Practice & Soluzioni Deterministiche

Nelle operazioni di impaginazione avanzata con Google Docs, per evitare cicli iterativi di tentativi ed errori (che dilatano i tempi di risposta), applicare direttamente i seguenti **pattern deterministici in un singolo passaggio**:

### 5.1 Intestazione Esclusiva sulla Prima Pagina (Header Isolato via Section Breaks)
- **Il Problema**: Impostare semplicemente `useFirstPageHeaderFooter: true` nell'API REST non genera automaticamente `firstPageHeaderId`, mentre `createHeader` con `type: "DEFAULT"` genera l'errore `Default header already exists`.
- **La Soluzione Deterministica**:
  1. Inserire un `SectionBreak` (`sectionType: "NEXT_PAGE"`) alla fine della prima pagina.
  2. Chiamare `createHeader` con `sectionBreakLocation` puntato a quel `SectionBreak` (crea un header indipendente per la Sezione 2, ovvero le pagine successive).
  3. Popolare il testo dell'header della Sezione 1 (`kix...`) con lo stile desiderato (es. Heading 2, bold).
  4. Lasciare vuoto l'header della Sezione 2.
  5. Impostare `useFirstPageHeaderFooter: false` su `documentStyle`: in questo modo la Sezione 1 (Page 1) usa il proprio header, mentre la Sezione 2 (Pages 2+) usa il proprio header vuoto. L'intestazione compare **esclusivamente a pagina 1**.

### 5.2 Prevenzione ed Eliminazione Pagine Bianche (Ghost Pages & Trappola del PageBreak)
- **Trappola 1 — Eredità dello Stile su `insertPageBreak`**:
  Quando si inserisce una nuova pagina con `insertPageBreak`, il paragrafo che lo ospita eredita spesso lo stile del blocco precedente (es. `HEADING_1`). Un heading ha `spaceAbove` e `spaceBelow` considerevoli: se il testo precedente riempiva quasi tutta la pagina, questo paragrafo vuoto slitta alla pagina successiva, e il `pageBreak` si attiva da lì, **creando una pagina completamente bianca**.
  - *Soluzione*: Impostare SEMPRE sul paragrafo del `pageBreak`:
    `namedStyleType: "NORMAL_TEXT"`, `fontSize: 10pt`, `spaceAbove: 0pt`, `spaceBelow: 0pt`.
- **Trappola 2 — Paragrafi vuoti prima del PageBreak**:
  Rimuovere sempre eventuali `\n` vuoti prima del comando `insertPageBreak`.
- **Trappola 3 — Invariante dell'ultimo carattere del documento**:
  Nel comando `deleteContentRange`, l'indice finale **NON può mai coincidere con l'ultimo newline assoluto del body** (`endIndex` finale), altrimenti l'API restituisce `400 Bad Request`. Il range massimo cancellabile è `endIndex - 1`.
- **Verifica Rapida del Numero di Pagine**:
  Per verificare in 1 secondo quante pagine reali ha il documento ed escludere pagine vuote, esportare in PDF e leggere i caratteri per pagina con PyMuPDF (`fitz`):
  ```powershell
  & "$GDOCS" readonly export <docId> --format pdf --output scratch/check.pdf
  python -c "import fitz; doc=fitz.open('scratch/check.pdf'); print([(i+1, len(p.get_text().strip())) for i, p in enumerate(doc)])"
  ```

### 5.3 Fork & Recupero di Revisioni Storiche (`pull-revision` + `create`)
Per creare un nuovo documento a partire da uno stato precedente (senza alterare la cronologia del documento corrente):
1. Elencare le revisioni: `gdocs readonly list-revisions <docId>`.
2. Individuare la revisione pre-sessione (data/utente).
3. Scaricare il testo: `gdocs readonly pull-revision <docId> <revId> scratch/original.md`.
4. Creare il nuovo documento: `gdocs mutate create --title "<Nuovo Titolo>" --pageless=false --json`.
5. Popolare il nuovo documento in un'unica batch REST atomica (`insertText` + `createHeader`).

### 5.4 Formattazione Spartiti / Canzoni ("Text-Chord" Sopra il Testo)
Per creare una resa professionale in stile spartito / chord sheet online:
- **Font Monospazio Obbligatorio**: Impostare sia la riga degli accordi sia la riga del testo in font monospazio (`Courier New` o `Roboto Mono`), così che ogni spazio corrisponda esattamente a un carattere, mantenendo l'allineamento perfetto tra accordo e sillaba.
- **Colore Accordi**: Evidenziare gli accordi in **blu elettrico (`#1a73e8` / `rgb: 0.1, 0.45, 0.91`)** e in grassetto (`bold: true`).
- **Notazione Italiana**: Mappare gli accordi anglosassoni nella notazione standard:
  `Em` $\rightarrow$ `Mim`, `D` $\rightarrow$ `Re`, `A` $\rightarrow$ `La`, `E` $\rightarrow$ `Mi`, `G` $\rightarrow$ `Sol`, `C` $\rightarrow$ `Do`, `F` $\rightarrow$ `Fa`, `B` $\rightarrow$ `Si`.

### 5.5 Separazione `replace` vs `append` / `insert-table` in `mutate batch`
- **Il Problema**: Quando si inserisce `replace` (`replaceAllText`) **nella stessa chiamata** `gdocs mutate batch` insieme a `append`, `heading` o `insert-table`, la CLI `gdocs` calcola staticamente gli indici di append **prima** che `replaceAllText` modifichi la lunghezza del testo. Se la sostituzione allunga il documento (es. +3 caratteri), l'indice di inserimento slitta indietro e **taglia l'ultima parola/paragrafo** (es. `possibi[TABELLA]le.`).
- **La Regola Deterministica**:
  1. Eseguire **sempre** `replace` in una chiamata separata (`mutate sed` o `mutate batch` dedicata).
  2. Solo in una **seconda chiamata** distinta eseguire `heading` / `insert-table` in coda al documento.
  3. Se l'ultimo paragrafo non è vuoto e non termina con un a capo separato, inserire esplicitamente un newline/paragrafo vuoto prima del nuovo heading o tabella così da non fonderlo con l'ultima riga esistente.
  4. **Indentazione ereditata dalle tabelle**: Google Docs fissa `margin-left` sulla tabella **al momento di `insertTable`** ereditando `indentStart` dal paragrafo di inserimento (azzerare il paragrafo *dopo* non sposta una tabella già creata). Prima di chiamare `insertTable` dopo testo rientrato, azzerare esplicitamente `indentStart: 0` e `indentFirstLine: 0` (`namedStyleType: "NORMAL_TEXT"`) sul paragrafo target (e impostare `foregroundColor` nelle celle dati) per evitare sforamenti sul margine destro nell'export PDF.

