---
name: docx-coworking
description: Guida operativa per la Unified Back-Office Document Suite nel plugin unificato backoffice-suite (Word A4, Excel Grid, PDF Studio, FatturaPA, SQLite e Split-View via sidecar://backoffice-suite/docx_preview/ e HTTP :3016), motori di manipolazione OOXML/openpyxl/PyMuPDF e compilazione deterministica di template Word ed Excel via template_filler.py.
---

# Skill: Unified Back-Office Document Suite (Word + Excel + PDF + Dati) & Coworking Collaborativo

> [!IMPORTANT]
> **Setup Iniziale, Plugin Unificato `backoffice-suite` & Provisioning Multi-PC**: Per l'installazione su un nuovo PC, la configurazione iniziale del progetto Google Cloud, la generazione dei token permanenti e il setup dell'infrastruttura locale (Plugin Unificato `backoffice-suite`, Sidecar `backoffice-suite/docx_preview`, Bridge, Demone Unified Suite `:3016`, Integrazione Windows 11 / AHK v2), fare riferimento alla Master Skill:
> 👉 [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md)
> *(Nota: per bozze email rapide inline in chat il plugin core `backoffice-suite` espone `bo_draft_card`; per la gestione strutturata di risposte automatiche a richieste di preventivo è disponibile il plugin opzionale `preventivi-auto` con `bo_open_preventivi`.)*

Questa skill definisce le regole operative, i principi di integrità grafica e i flussi di lavoro per consentire a un agente AI di collaborare **a quattro mani** con gli utenti (inclusi profili d'ufficio e non tecnici) sui documenti della suite da ufficio e aziendale:
1. 📄 **Microsoft Word (`.docx`)**: Visualizzazione A4 OOXML, editing WYSIWYG a fogli bianchi e clonazione profonda XML.
2. 📊 **Microsoft Excel (`.xlsx`, `.csv`)**: Griglia interattiva Excel, formula bar (`#formulaBar`), ricalcolo dinamico e openpyxl engine.
3. 📑 **Adobe PDF (`.pdf`)**: Universal PDF Studio, compilazione AcroForms, modifiche testi in-place, annotazioni, timbri e redazioni GDPR.
4. 📑 **Compilazione Template Word ed Excel**: Motore deterministico ultraveloce [`tools/template_filler.py`](../tools/template_filler.py) con segnaposto `{{TAG}}` e sezioni dinamiche tabelle `{{#RIGHE}}...{{/RIGHE}}` a preservazione stilistica totale.
5. 🧾 **FatturaPA & Banche SEPA**: Visualizzatori ministeriali FatturaPA (`.xml`, `.xml.p7m`), distinte bonifici bancari SEPA `pain.001` e modalità affiancata Split-View (`/?left=...&right=...`).
6. 🗄️ **Database SQLite Live Grid (`.sqlite`, `.db`)**: Visualizzatore ed editor tabellare live con gestione nativa dei dati binari/BLOB.
7. 📧 **Posta Elettronica & PEC (`.eml`)**: Visualizzatore Fluent UI in stile Outlook con rendering HTML sandboxed, badge bozze `X-Unsent: 1`, decodifica certificata AgID e gestione allegati.
8. 📅 **Calendario iCalendar (`.ics`)**: Visualizzatore RFC 5545 con schede evento, durata, mappe, partecipanti e aggiunta diretta a Google Calendar.
9. 📇 **Rubrica & Contatti vCard (`.vcf`)**: Visualizzatore contatti PMI con ricerca fuzzy live, filtri PEC/P.IVA e tabella densa.
10. 🌐 **Pagine & Guide HTML Interattive (`.html`, `.htm`)**: rendering nativo nella Finestra di anteprima (`sidecar://backoffice-suite/docx_preview/?file=<path>`) con bridge SSE `navigate_to`, evitando il visualizzatore di codice sorgente.

---

## 1. 🎯 Filosofia e Principi Fondamentali

- **Zero Attrito per l'Utente**: L'utente lavora visivamente sul documento come se fosse in Microsoft Word o Google Docs. Non deve conoscere Markdown, Git, terminali o codice.
- **Inviolabilità Grafica**: Qualsiasi contenuto inserito o modificato dall'agente deve risultare **completamente indistinguibile** dal resto del documento in termini di font, dimensioni, colori, interlinea e margini.
- **Sincronizzazione Trasparente e Bassa Latenza**: Utente e agente condividono lo stesso file binario `.docx` su disco. Gli aggiornamenti avvengono in tempo reale senza conflitti né attese ingiustificate.
- **Human-in-the-Loop Reale**: L'operatore umano mantiene sempre la visibilità e il controllo del documento, potendo correggere, salvare o indirizzare l'agente a colpo d'occhio.

---

## 2. 🏛️ Architettura Consolidata Antigravity 2.0 Standalone (e Nota Archivio Binario 1 IDE)

> [!NOTE]
> **Architettura Attiva (`Antigravity 2.0 Standalone`, `>= v2.38.0`)**: Il flusso di coworking operativo converge al 100% su **Antigravity 2.0 Standalone** (Chat + Subagenti + Plugin Unificato `backoffice-suite` con sidecar `backoffice-suite/docx_preview` su backend HTTP `:3016` e motori Python `universal_*_engine.py` + `tools/template_filler.py`, Hot-Reload SSE `● Live`, salvataggio atomico `Ctrl+S` con protezione anti-svuotamento e `.bak`).

---

## 3. 🧬 Motore OpenXML & Clonazione Strutturale (Deep XML Cloning)

### 3.1 Prerequisiti Python OpenXML

1. **Motore di Manipolazione Agente (Attivo)**:
   - **Python 3.12** con librerie **`python-docx`**, **`lxml`** e manipolazione diretta dei nodi **OpenXML (`docx.oxml`)**.
   - Script di riferimento programmatico: [`docx_deep_cloning.py`](#61-script-programmatico-docx_deep_cloningpy) per modifiche batch preservando al 100% stili e formattazioni.
2. **Controllo Versioni Trasparente**:
   - Git con filtro `textconv` basato su **Pandoc** (`git config diff.docx.textconv "pandoc --to=markdown"`) per il tracciamento pulito delle modifiche nel repository senza disturbare l'utente.

---

### 3.2 🛡️ La Regola Aurea: Clonazione XML Profonda (Deep XML Cloning)

> [!WARNING]
> **DIVIETO CATEGORICO**: L'agente non deve MAI aggiungere testo, titoli o tabelle usando stili di default generici (es. colore nero `#000000`, interlinee standard o trattini `- ` manuali).

Per garantire la perfetta coerenza visiva, l'agente deve applicare il pattern della **Clonazione Strutturale**:

1. **Ispezione Preliminare**:
   Prima di scrivere, l'agente analizza i nodi XML dei paragrafi o delle celle adiacenti nel documento originale.
2. **Mappatura degli Attributi di Stile**:
   - **Font**: Rilevare `w:rFonts` (es. `Arial`, `Calibri`, `Segoe UI`, `Times New Roman`).
   - **Dimensione**: Rilevare `w:sz` (espresso in mezzi punti, es. 22 = 11pt, 18 = 9pt).
   - **Colore**: Rilevare `w:color` (es. `#333333` per grigio scuro, mai assumere nero puro).
   - **Stile Carattere**: Verificare grassetto (`w:b`), corsivo (`w:i`), sottolineato (`w:u`), barrato (`w:strike`).
   - **Allineamento & Margini**: Rilevare `w:jc` (sinistra, destra, centrato, giustificato) e `w:ind` (rientri).
   - **Interlinea & Spaziatura**: Rilevare `w:spacing` (`w:line`, `w:before`, `w:after`).
   - **Elenchi Puntati / Numerati**: Se la sezione usa punti elenco, estrarre il blocco `<w:numPr>` (con `w:numId` e `w:ilvl`). **MAI digitare trattini testuali (`- `)**: i bullet devono essere generati dal motore di numerazione nativo di Word.
3. **Clonazione Profonda (`copy.deepcopy`)**:
   Invece di creare elementi da zero con costruttori ad alto livello, clonare il nodo XML (`_p` o `_tr`) di un paragrafo o di una riga esistente e sostituire unicamente il testo nei tag `<w:t>`.

---

### 3.3 ⚠️ Le 3 Trappole Nascoste di Word OpenXML (Da Evitare Assolutamente)

1. **La trappola dei Collegamenti Ipertestuali (`<w:hyperlink>`)**:
   - In `python-docx`, l'iterazione classica `for r in paragraph.runs` considera **SOLO i run figli diretti** di `<w:p>`, ignorando completamente i run annidati dentro tag `<w:hyperlink>` (es. indirizzi email `info@...`, link web, note).
   - Per trovare e sostituire testo dentro i link, usare SEMPRE XPath sull'elemento XML: `p._p.xpath('.//w:t')`.
   - Inoltre, Word memorizza l'URL effettivo del link nel file relazioni `word/_rels/document.xml.rels` accessibile via `doc.part.rels`. Se si sostituisce un'email o un link nel testo visibile, **è tassativo aggiornare anche il target della relazione** (`rel._target`).

2. **La trappola delle Virgolette Tipografiche (Curly Quotes)**:
   - Word converte automaticamente virgolette e apostrofi in caratteri tipografici speciali:
     - Virgolette aperte: `“` (`\u201c`)
     - Virgolette chiuse: `”` (`\u201d`)
     - Apostrofi curvi: `’` (`\u2019`)
   - Sostituzioni basate su caratteri ASCII standard (`"`, `'`) falliscono silenziosamente con 0 occorrenze. Nelle sostituzioni batch, normalizzare preventivamente le varianti tipografiche o includere esplicitamente i caratteri Unicode.

3. **Ordinamento per Lunghezza Decrescente delle Sostituzioni**:
   - Se il dizionario delle sostituzioni include sia un'intera frase che un singolo termine in essa contenuto, ordinare SEMPRE le chiavi per lunghezza decrescente (`sorted(replacements, key=lambda x: len(x[0]), reverse=True)`) prima del ciclo: altrimenti il termine breve sostituito per primo frammenterà la frase più lunga impedendone il match.

---

### 3.4 Riconoscimento Interazioni Visive dell'Utente (Note & Evidenziazioni)
L'utente d'ufficio comunica visivamente con l'agente attraverso tre meccanismi nativi:
- **Note testuali provvisorie**: Frasi nel testo tipo *«Gemini, aggiorna questa tabella...»* (l'agente le individua e le rimuove al termine).
- **Evidenziazioni colorate (`w:shd` o `w:highlight`)**: L'impiegato seleziona e colora (con qualsiasi colore dell'evidenziatore) i passaggi da riformulare o espandere. L'agente estrae i run evidenziati, applica la trasformazione e **ripulisce l'evidenziazione** per restituire il documento pulito.
- **Cancellazioni / Suggerimenti di rimozione (`w:del`)**: L'impiegato usa il tasto cancella in modalità revisione su un termine che desidera sostituire. L'agente rileva il nodo `w:del`, rimuove il tag e inietta il testo corretto.

---

## 4. 🪟 Binario 2 — Modalità Antigravity 2.0 Standalone (Plugin `backoffice-suite`, `sidecar://` & HTTP `:3016`)

### 4.1 Visualizzazione ed Editing A4 in Antigravity 2.0 (Sidecar Consolidato & Demone Locale)
Nell'harness **Antigravity 2.0** (`>= v2.38.0`, Standalone / Non-IDE), la visualizzazione e l'editing dei documenti avvengono tramite la Webview Fluent UI integrata nel plugin unificato **`backoffice-suite`** (ID sidecar: **`backoffice-suite/docx_preview`**, manifesto in `.agents/plugins/backoffice-suite/sidecars/docx_preview/sidecar.json`), alimentata dal demone locale Node.js (`server.mjs` su porta `3016`) dietro bridge HTTP+SSE e dal motore di salvataggio OOXML (`universal_docx_engine.py`).

> [!IMPORTANT]
> **Protocollo Link Consolidato (`Antigravity >= v2.38.0` — `sidecar://` vs HTTP `:3016`)**:
> Con il plugin unificato `backoffice-suite`, lo schema nativo **`sidecar://backoffice-suite/docx_preview/`** è pienamente supportato e **auto-apre automaticamente** il pannello laterale di Antigravity senza alcun clic da parte dell'utente e senza necessità di chiamate manuali a `POST /api/navigate`:
> 1. **Singolo documento creato, modificato o aperto** *(default)*:
>    ```markdown
>    👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**
>    ```
>    *(supporta nativamente anche `?gdoc=<ID>`, `?gsheet=<ID>`, `?left=<A>&right=<B>` e `?file=<path>&view=sepa`)*.
> 2. **Home Launcher Documenti aperto esplicitamente**:
>    ```markdown
>    👉 **[Apri Back-Office Document Suite](sidecar://backoffice-suite/docx_preview/)**
>    ```
>    *(apre `launcher.html` con redesign chiaro/scuro, ricerca full-text FTS5, filtro automatico file interni, pulsante Sfoglia PC nativo `/api/browse-native`, lista recenti, sorgenti multi-root da `config/profilo_azienda.json` e dock Split-View)*.
> 3. **Liste multi-file (2+ file nella stessa risposta), quick-link discreti o link esterni**:
>    Usare **`http://127.0.0.1:3016/...`** (es. `http://127.0.0.1:3016/?file=<path_urlencoded>` oppure `http://127.0.0.1:3016/`) per evitare sovrascritture multiple del pannello laterale (in alternativa, usare `sidecar://backoffice-suite/docx_preview/...` **solo per il file principale** e `http://127.0.0.1:3016/...` per tutti gli altri).
> 4. **Regole invarianti & Zero Link Grezzi**: normalizzare sempre `\` ➔ `/` e spazi ➔ `%20`. **DIVIETO ASSOLUTO** di link `file:///` e di URL grezzi o duplicati in chiaro (`🌐 Link diretto:...`).
> 5. **Integrazione Scrivania Back-Office (`backoffice-suite`)**: per bozze e flussi di approvazione strutturati (email/PEC, preventivi, azioni sensibili) il plugin unificato mette a disposizione anche i tool MCP **`bo_draft_card`** e **`bo_open_desk`**, complementari all'anteprima documentale `docx_preview`.

> [!TIP]
> **Regola del Pre-Flight Check del Demone Word (:3016) & Pattern Zero-Window Background Daemon**:
> - **Verifica Rapida (Health Check)**:
>   Prima di fornire il link all'utente, l'agente verifica rapidamente se il demone risponde su porta 3016:
>   ```powershell
>   try { (curl.exe -s http://127.0.0.1:3016/api/list-docs).Trim().Length -gt 0 } catch { $false }
>   ```
> - **Gotcha Visibilità Console (`node.exe` Subsystem)**:
>   `node.exe` appartiene al subsystem CONSOLE di Windows. Se invocato direttamente da Task Scheduler nella sessione interattiva dell'utente, Windows alloca una finestra di terminale/prompt comandi sul desktop.
> - **Soluzione Architetturale Zero-Window (`pythonw.exe` + `launch_hidden.pyw`, zero-VBS)**:
>   Per garantire un'esecuzione **100% invisibile in background (zero finestre, zero flash e zero icone sulla barra delle applicazioni, senza dipendere da VBScript/WSH)**, il Task Scheduler esegue l'interprete GUI `pythonw.exe` (subsystem WINDOWS_GUI) invocando [`launch_hidden.pyw`](../docx_preview_sidecar/launch_hidden.pyw), che lancia Node.js con `CREATE_NO_WINDOW`:
>   ```powershell
>   # Avvio istantaneo e 100% invisibile via Windows Task Scheduler
>   Start-ScheduledTask -TaskName "AntigravityWordServer"
>   ```
>   *Task registrato con:* `Action: pythonw.exe "<REPO>\docx_preview_sidecar\launch_hidden.pyw"`, `Settings: -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 365)`.
>   *Fallback alternativo (dalla radice repo):* `Start-Process "pythonw.exe" -ArgumentList "`"$PWD\docx_preview_sidecar\launch_hidden.pyw`""`.
>   Il server integra la blindatura EPIPE su stdout/stderr, il disaccoppiamento da stdin e il logging continuo su `docx_preview_sidecar/server.log`.

> [!NOTE]
> **Opzione In-App Auxiliary Pane (Scheda Artifacts)**:
> Qualora l'utente preferisca consultare ed editare il documento direttamente all'interno dell'interfaccia di Antigravity nel pannello laterale ausiliario (Auxiliary Pane) senza passare dal browser esterno, l'agente può generare un **Artifact HTML standalone inlined** tramite lo script di supporto:
> ```powershell
> python docx_preview_sidecar/docx_wysiwyg_generator.py "<nome_documento.docx>" --outDir "<appDataDir>\brain\<conversation-id>"
> ```
> (ad esempio generando `Verbale_Riunione_Cliente_2026-11-04_Word_A4.html`). L'artifact generato racchiude in un unico file autonomo il documento Base64, il rendering A4 OOXML e gli script vendor (`docx-preview` e `JSZip`), comparendo istantaneamente nella scheda "Artifacts" integrata dell'harness.

---

### 4.2 Caratteristiche dell'Interfaccia Fluent UI A4 (Microsoft 365 Ultra-Compatta)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ W  [Contratto_2026.docx  ▼]       ● Salvato             [💾] [📂] [📥] [🖨️]  │ 30px Titlebar
├──────────────────────────────────────────────────────────────────────────────┤
│ [B] [I] [U] | [L] [C] [R] [J] | [•] | [-] 100% [+] | [Normal ▼] [Segoe ▼] [⋯]│ 32px Ribbon
├──────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│       ┌──────────────────────────────────────────────────────────────┐       │
│       │ CONTRATTO DI COLLABORAZIONE PROFESSIONALE                    │       │ Desk A4 Reale
│       │                                                              │       │ (docx-preview)
│       │ Tra le parti sottoscritte...                                 │       │ Fogli A4 bianchi
│       │                                                              │       │ Margini pgMar
│       │                                                              │       │ Editing WYSIWYG
│       └──────────────────────────────────────────────────────────────┘       │
│                                                                              │
├──────────────────────────────────────────────────────────────────────────────┤
│ Pagina 1 di 3 | 540 parole                                      A4 (210×297) │ 20px Statusbar
└──────────────────────────────────────────────────────────────────────────────┘
```

1. **Titlebar Superiore (`30px`, `#185abd`)**:
   - Icona Word `W` nitida (`18×18px`).
   - **Unico Selettore/Titolo Documento** (`#doc-selector`): menu a tendina fungente da titolo, con troncamento automatico ad ellissi (`max-width: 260px`) e cambio rapido di file nel workspace.
   - **Badge Stato Salvataggio Blindato** (`#save-status`): `white-space: nowrap !important; flex-shrink: 0; display: inline-flex; height: 18px;` — zero rischio di ritorno a capo del puntino verde ("● Salvato") o giallo ("● Modifiche non salvate").
   - Icone vettoriali SVG per Salva (`Ctrl+S`), Apri da disco, Scarica `.docx` e Stampa/Esporta PDF A4.
2. **Ribbon Toolbar Multifunzione (`32px`) & Popover "⋯" Google Docs Style**:
   - **Strumenti Sempre Visibili**:
     - Allineamenti completi: Sinistra, Centro, Destra, Giustificato (icone SVG 24×24);
     - Elenco Puntato (`insertUnorderedList`);
     - Controlli Zoom: Zoom indietro (`-`), visualizzazione percentuale con reset rapido (`100%`), Zoom avanti (`+`);
     - Formattazione essenziale: Grassetto (`B`), Corsivo (`I`), Sottolineato (`U`).
   - **Pulsante `⋯` Sempre Visibile all'Estrema Destra**:
     - Apre un popover galleggiante con ombra morbida che racchiude: Tabelle (3×2) e Aggiunta riga, Interruzione di pagina (`Ctrl+Enter`), Linea divisoria, Barrato (`strikeThrough`), Elenco numerato, Checkbox interattive, Stili e Font a schermi stretti.
   - **Media Query Intelligenti (Zero Pulsanti Tagliati)**:
     - `> 760px`: tutto visibile direttamente nella ribbon;
     - `<= 760px` (`.hide-md`): lo stile paragrafo migra nel popover `⋯`;
     - `<= 600px` (`.hide-sm`): la famiglia font migra nel popover `⋯`;
     - `<= 440px` (`.hide-xs`): dimensione e tavolozze migrano nel popover `⋯`. Allineamenti, elenco puntato, zoom e B/I/U restano rigorosamente visibili senza alcun overflow orizzontale (`scrollWidth <= clientWidth`).
3. **Ingombro Totale Header**: esattamente **`62px`** (30px + 32px), lasciando l'intero spazio visivo disponibile per la lettura del foglio A4.
4. **Desk A4 Reale & Editing Diretto**:
   - Il motore `docx-preview` renderizza fogli A4 indipendenti con margini OOXML Word reali (`pgMar`), interlinea, ombreggiatura tridimensionale e formattazione nativa delle tabelle.
   - **Editing WYSIWYG**: l'utente fa semplicemente clic su qualsiasi punto del foglio per scrivere o formattare con la tastiera.
   - Scorciatoie da tastiera: `Ctrl+S` (Salva), `Ctrl+Enter` (Interruzione pagina), `Escape` (Chiudi popover).
5. **Dual-Mode UX, Clearance Inferiore `72px` & Redesign `launcher.html` (Chiaro/Scuro)**:
   - **Tema Chiaro/Scuro (`launcher.html`)**: l'Home Launcher adotta un redesign light/dark theme adattivo coerente con il tema attivo in Antigravity.
   - **Clearance Inferiore `72px` (Floating Composer `v2.36+`)**: il launcher e le viste viewer prevedono una **clearance inferiore di `72px`** per garantire che contenuti, tabelle e controlli a fondo pagina non vengano mai coperti dalla **barra rapida / dettatura vocale in basso** quando l'utente lavora in modalità **Focus In-App** (anteprima massimizzata + dettatura vocale), complementare alla modalità **Affiancamento Dock** (chat a destra e resto a sinistra tramite *Antigravity Dock*).
   - **Terminologia Zero-Tech verso l'utente**: riferirsi sempre a *"Finestra di anteprima in Antigravity"*, *"Antigravity Dock"* e *"barra rapida / dettatura vocale in basso"* (mai esporre termini tecnici come `sidecar`, `:3016`, `Floating Composer`, `bridge` o `SSE`).

---

### 4.3 Live Hot-Reload Bidirezionale via Server-Sent Events (SSE — Stato `● Live`)

Il server locale Node.js (`server.mjs`) integra un broker SSE persistente su `/api/events` (instradato in streaming senza buffering attraverso `antigravity_sidecar_bridge.mjs`) e un file watcher su disco con debounce di 350ms. Quando il canale SSE è agganciato via bridge, l'interfaccia espone l'indicatore **`● Live`** a conferma della sincronizzazione real-time attiva senza necessità di ricaricamenti manuali:

```
[Agente scrive sul .docx] ➔ [fs.watch intercetta l'evento] ➔ [SSE via bridge (● Live): file_changed] ➔ [Webview ricarica in-place]
```

1. Quando l'agente AI scrive o aggiorna un documento `.docx` sul disco (via script Python o SDK), il watcher rileva la modifica e trasmette un payload SSE:
   ```json
   { "event": "file_changed", "file": "Contratto.docx", "timestamp": 1730734800000 }
   ```
2. La webview connessa in stato **`● Live`** riceve l'evento attraverso il bridge: se l'utente non ha modifiche non salvate in corso, il foglio A4 si ricarica all'istante (latenza < 100ms) mostrando i nuovi paragrafi o tabelle generate dall'AI, **senza alcun ricaricamento dell'intera pagina**.

---

### 4.4 Motore di Salvataggio Universale (`universal_docx_engine.py`)

Quando l'utente modifica il documento nella webview e preme `Ctrl+S`, il client invia il DOM HTML serializzato a `POST /api/save`. Il backend esegue [`universal_docx_engine.py`](#52-motore-di-salvataggio-universale-universal_docx_enginepy):

- **Supporto Elementi Ricco**:
  - Sezioni e pagine A4 (`section.docx`);
  - Titoli `<h1>`, `<h2>`, `<h3>` con gerarchia tipografica Word e colori dedicati;
  - Paragrafi con allineamento (sinistra, centro, destra, giustificato), interlinea e rientri;
  - Run inline con font personalizzati, dimensione pt, grassetto, corsivo, sottolineato, barrato e colori esadecimali (`#RRGGBB` o `rgb(...)`);
  - Liste puntate (`<ul>`) e numerate (`<ol>`);
  - Tabelle con righe, colonne, bordi a griglia, padding celle e colori di sfondo (`w:shd`);
  - Linee orizzontali divisorie (`<hr>`).
- **🛡️ Blocco di Sicurezza Salva-Vita Anti-Svuotamento**:
  - Il motore conta ricorsivamente ogni singolo elemento o blocco estratto dall'albero DOM.
  - **Se il conteggio elementi è pari a 0** (es. errore di parsing, richiesta inviata a caricamento incompleto o disconnessione), l'engine solleva un'eccezione esplicita ed **aborta immediatamente la scrittura su disco**.
  - Questo previene in modo assoluto la corruzione del file originale o la generazione di documenti vuoti da 0 byte.

---

### 4.5 Risoluzione dei 4 Gotchas dell'Harness Antigravity 2.0

1. **Proxy Gateway HTTP+SSE (`● Live`) & Normalizzazione Prefissi (`antigravity_sidecar_bridge.mjs`)**:
   - L'Auxiliary Pane opera sotto un reverse proxy con path prefissato (es. `/gateway/v1/sidecars/backoffice-suite/docx_preview/`).
   - Il bridge [`antigravity_sidecar_bridge.mjs`](../docx_preview_sidecar/antigravity_sidecar_bridge.mjs) espone un proxy **HTTP + SSE** (mantenendo attivo lo stato **`● Live`** real-time senza reload) verso `http://127.0.0.1:3016`, normalizza automaticamente i prefissi gateway (`/gateway/v\d+/sidecars/<id>`) e avvia `:3016` se offline (`schtasks /run /tn "AntigravityWordServer"` o fallback detached `server.mjs`). Lato client, `shared_nav.js` e `getApiUrl()` risolvono relativamente gli endpoint (`api/save`, `api/docx`, `api/list-docs`, `api/events`).
2. **Home Launcher (`launcher.html` Chiaro/Scuro), Filtro File Interni (`?includeInternal=1`) & Inlining Viewer**:
   - All'apertura della root (`GET /`), `server.mjs` serve l'**Home Launcher (`launcher.html`)** con redesign chiaro/scuro (light/dark theme), clearance inferiore `72px` per la barra rapida / dettatura vocale in basso, ricerca FTS5, `/api/browse-native`, recenti, multi-root da `config/profilo_azienda.json` e Split-View.
   - **Filtro Automatico File Interni**: le liste e le ricerche della Suite (`/api/list-docs`, `/api/search`) nascondono di default i file interni/di sistema per mantenere pulita la vista operativa; per manutenzione o debug è possibile includerli aggiungendo il parametro query **`?includeInternal=1`** (es. `/api/list-docs?meta=1&includeInternal=1` o `/api/search?q=...&includeInternal=1`).
   - L'inlining nel payload HTML (librerie vendor e `INITIAL_DOCX_BASE64`) avviene **solo sulle viste viewer aperte con `?file=`**, garantendo rendering istantaneo a 0ms e immunità da errori 404/timeout.
3. **Porta Fissa `:3016` dietro il Bridge & Manifesto Sidecar Consolidato nel Plugin `backoffice-suite`**:
   - Il backend `server.mjs` gira su **porta fissa `:3016`**, mentre `antigravity_sidecar_bridge.mjs` assorbe la porta dinamica `ANTIGRAVITY_SIDECAR_WEB_PORT` assegnata da Antigravity.
   - Il manifesto sidecar è consolidato nel plugin unificato in **`.agents/plugins/backoffice-suite/sidecars/docx_preview/sidecar.json`** (ID sidecar: **`backoffice-suite/docx_preview`**, da salvare tassativamente in **`UTF-8 senza BOM`**), che abilita sia lo schema `sidecar://backoffice-suite/docx_preview/` sia l'apertura diretta dei documenti da **`Overview -> Files`** tramite `file_extensions`.
4. **Isolamento Processi**:
   - Il sidecar e il demone `:3016` sono processi Node.js a basso consumo, avviati e gestiti in background, senza finestre orfane o leak di socket.

---

### 4.5.1 Rilevamento Presenza, Contesto Live & Bozza di Lavoro Silente (`:3016/api/active-context`, `:3016/api/draft/ensure`)

Per consentire all'agente AI (tramite `python tools/active_context.py --json --flush-draft`, il tool MCP `cu_observe` con `include_suite: true`, oppure il fallback CLI [`tools/os_vision.py`](../tools/os_vision.py)) di collaborare **senza mai bloccare l'utente** sul badge `● Modificato` e conoscendo selezione, cursore e viewport in tempo reale:
- **`GET /api/active-context`**: restituisce per ogni client attivo `file`, `view`, `fullPath`, `visible`, `focused`, `stale`, `pingAgeMs`, più:
  - **Working Draft (Bozza temporanea `.draft.docx`)**: `isDirty`, `hasDraft`, `draftPath`, `workingPath`, `draftUpdatedAt`, `draftRevision`.
  - **Contesto Live Editor (`editorState`)**: `selection` (testo selezionato, lunghezza, blocco, heading, pagina, cella tabella), `cursor` (paragrafo, testo prima/dopo il cursore, heading, pagina), `viewport` (pagina corrente, titoli visibili, anteprima testo visibile).
  - **Ultima Citazione (`lastQuotedSelection`)**: testo integrale inviato dal pulsante discreto **`✨ Chiedi in chat`** o dal menu contestuale tasto destro.
- **`POST /api/draft/ensure`**: forza il flush sincrono delle modifiche non ancora salvate dell'utente nella bozza temporanea `%TEMP%/backoffice_docx_drafts/*.draft.docx` (creandola dal file originale se assente) e restituisce `workingPath`.

#### Protocollo Working Draft (Zero Blocchi `● Modificato`):
1. **MAI** fermarsi a chiedere all'utente di premere `Ctrl+S` solo perché il badge mostra `● Modificato`!
2. Prima di leggere o modificare un `.docx` aperto, eseguire `python tools/active_context.py --json --flush-draft` (o `POST http://127.0.0.1:3016/api/draft/ensure`) e lavorare sul percorso **`working_path`** (la bozza temporanea `.draft.docx`).
3. Il watcher bozze di `:3016` rileva subito la modifica dell'agente tramite impronta stat/SHA-1 ed emette `draft_changed`: l'editor ricarica **in-place senza flash** preservando scroll, mantenendo `● Modificato` e aggiungendo lo step allo stack Undo (`Ctrl+Z`).
4. Il file `.docx` definitivo su disco viene aggiornato **solo** quando l'utente salva esplicitamente (`Ctrl+S`), che promuove la bozza in modo atomico (con `.bak`) ed elimina il file temporaneo.
5. **Pill Flottante & Menu Contestuale Word**: la selezione di testo mostra il tasto discreto **`Chiedi in chat`**; il tasto destro dentro il foglio apre il menu contestuale stile Word (Chiedi in chat, Taglia/Copia/Incolla/Incolla senza formattazione/Seleziona tutto, mini-barra B/I/U/S/Evidenzia/Rimuovi stile, allineamento/elenchi, azioni tabella/immagine/link, Annulla/Ripristina).

#### Architettura del Watchdog Anti-Ghosting in `shared_nav.js`:
1. **Loop `requestAnimationFrame` (`rafLoop`)**: monitora continuamente la frequenza di rendering della pagina webview. Quando il tab dell'Auxiliary Pane viene nascosto o minimizzato, il browser arresta o riduce drasticamente i callback `rAF`.
2. **`IntersectionObserver` su `document.body`**: verifica che l'elemento principale del documento sia effettivamente visibile all'interno del viewport e non collassato a dimensioni zero.
3. **Heartbeat di Presenza (Intervallo 3000 ms)**: ogni 3 secondi, `shared_nav.js` invia un ping a `POST /api/client-presence` confermando la visibilità (`visible: true`), il focus della finestra (`focused`) e lo stato attivo del renderer (`rafAlive: true`).
4. **Ascolto Eventi Page Lifecycle (`freeze` / `resume`)**: se Antigravity o Electron congelano il rendering del tab in background, il listener intercetta l'evento `freeze` e notifica tempestivamente la disattivazione (`visible: false`), riattivando il loop al successivo `resume`.
5. **Filtro di Freschezza Lato Server (`ACTIVE_PING_TTL_MS = 7000`)**: in `server.mjs`, se un client non trasmette un heartbeat entro 7 secondi, viene automaticamente declassato a stato `stale: true` (punteggio 0 nell'algoritmo di rilevanza), garantendo che `GET /api/active-context` non restituisca mai documenti "fantasma" rimasti in cache da sessioni precedenti.

---

### 4.6 Caratteristiche di Microsoft Excel Spreadsheet Grid (`excel_editor.html`)
Per i fogli di calcolo (`.xlsx`, `.csv`), la suite offre un'interfaccia Fluent UI stile Microsoft Excel con ricalcolo immediato a video e motore openpyxl:
- **Titlebar Verde Excel (`#107c41`)**: Selettore rapido dei documenti, badge di salvataggio live, reload rapido e pulsante salva.
- **Ribbon Toolbar Compatta**:
  * Formattazione testo: Grassetto (`btnBold`), Corsivo (`btnItalic`), Sottolineato (`btnUnderline`).
  * Allineamento: Sinistra, Centro, Destra.
  * Colori: Color picker per sfondo cella (`bgColorPicker`) e colore testo (`textColorPicker`).
  * Formattazione numerica: Valuta (`€ #,##0.00`), Percentuale (`0.0%`), Numero con separatore (`#,##0.00`).
  * Struttura: Inserisci Riga (`btnAddRow`), Inserisci Colonna (`btnAddCol`), Elimina Riga/Colonna.
- **Barra delle Formule (`#formulaBar`)**:
  * Indicatore coordinate attive (es. `E4`, `A1`).
  * Input testuale `#formulaBar` con valutazione immediata delle formule matematiche (`=SUM`, `=AVERAGE`, moltiplicazioni `=C4*D4`, sottrazioni, percentuali).
- **Desk Griglia a Righe e Colonne**:
  * Header colonne con lettere (A, B, C...) e resizer per la larghezza colonna.
  * Header righe numerate (1, 2, 3...) con selezione della riga intera.
  * Navigazione con frecce tastiera, selezione di intervalli, ricalcolo a catena di tutte le celle dipendenti.
- **Barra dei Fogli (Sheet Tabs)**:
  * Navigazione multi-foglio (es. "Preventivo Servizi", "Riepilogo Costi") e aggiunta di nuovi fogli (`btnAddSheet`).
- **Motore Backend (`universal_xlsx_engine.py`)**:
  * Lettura e ispezione completa con preservazione di font, colori esadecimali, bordi e formule originali.
  * Salvataggio protetto transazionale con Blocco Salvavita Anti-Svuotamento (blocca la scrittura se il payload contiene 0 fogli o 0 celle).

---

### 4.7 Caratteristiche di Universal PDF Studio (`pdf_editor.html`)
Per i documenti PDF (`.pdf`), la suite offre uno studio completo di consultazione, annotazione e modifica basato su PyMuPDF:
- **Titlebar Acrobat Red (`#b30b00`)**: Selettore documenti PDF, indicatore di stato modifiche ("● Salvato" / "● Modifiche non salvate"), pulsante Ricarica e Salva.
- **Ribbon Toolbar Multifunzione**:
  * 🖐️ **Pan (`#toolPan`)**: Scorrimento fluido e navigazione nel documento.
  * ✏️ **Modifica Testo (`#toolTextEdit`)**: Clicca su qualsiasi riga di testo per modificarla in-place (redazione ottica automatica del testo originale e reinserimento del nuovo testo con identico font, corpo e colore).
  * 📝 **Compila Moduli (`#toolFormFill`)**: Compilazione interattiva di campi AcroForm (Text, Checkbox, Choice).
  * 🖍️ **Evidenzia (`#toolHighlight`)**: Evidenziazione colorata su parole e frasi.
  * ⬛ **Oscura GDPR (`#toolRedact`)**: Copertura opaca permanente per eliminazione di dati sensibili (codici fiscali, IBAN, indirizzi).
  * 🏷️ **Timbro Ufficiale (`#toolStamp`)**: Popover con timbri professionali stilizzati (`APPROVATO` verde, `BOZZA` ambra, `PAGATO` blu, `RISERVATO` rosso).
  * 🔄 **Ruota Pagina (`#toolRotate`)**: Rotazione della pagina attiva a passi di 90°.
  * **Zoom & Adattamento**: Zoom in, Zoom out e pulsante "Adatta" per la larghezza ottimale.
- **Desk A4 Multi-Pagina**: Rendering vettoriale/raster ad alta definizione a 150 DPI per ogni pagina con overlay SVG interattivo.
- **Motore Backend (`universal_pdf_engine.py`)**:
  * Ispezione profonda di blocchi di testo, bounding box, AcroForms e metadati.
  * Motore di mutazione atomica con salvataggio sicuro e backup transazionale automatico.
- **Preparazione Vision & Manipolazione Pagine (`tools/pdf_vision_prep.py`)**:
  * Per PDF scansionati, layout grafici complessi o **documenti lunghi (`> 150` pagine)**, evitare dump testuali integrali nel contesto LLM: filtrare in-memory per sezione oppure estrarre/renderizzare selettivamente le pagine mirate tramite [`tools/pdf_vision_prep.py`](../tools/pdf_vision_prep.py) e ispezionare i PNG con `read_file` multimodale nativo (vietato OCR esterno).
  * **Naming deterministico garantito**: `export-vision` salva sempre `<out_dir>/<stem>_p<NNN>.<ext>` (pagina 1-based zero-padded a 3 cifre, es. `fattura.pdf` pag. 1 ➔ `<out_dir>/fattura_p001.png`; default `--out-dir`: `scratch/vision_pages/`, `--format`: `png`).
  * **Pattern 1-turno (`run_command` + `read_file`)**: passa `--out-dir <dir_assoluto>` (es. `<appDataDir>/brain/<conversation-id>/scratch/vision_pages`) e accoda direttamente `read_file("<dir_assoluto>/<stem>_p001.png")` (e le eventuali pagine successive richieste) **nello stesso turno** subito dopo `run_command` (esecuzione sequenziale nell'ordine di emissione; elimina il turno extra di discovery/lettura).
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

---

### 4.8 Catalogo Completo degli 11 Moduli Suite (+ Split-View) & Pattern Link Markdown Obbligatori

La Unified Back-Office Suite (`docx_preview_sidecar/server.mjs`, porta `:3016`, sidecar **`backoffice-suite/docx_preview`**) unifica **11 moduli** + **Split-View** (`/?left=...&right=...`):
1. **Word `.docx`** (`index.html`, A4 OOXML, `universal_docx_engine.py` / `template_filler.py`)
2. **Excel `.xlsx`/`.csv`** (`excel_editor.html`, `#formulaBar`, `universal_xlsx_engine.py`)
3. **PDF Studio `.pdf`** (`pdf_editor.html`, AcroForms/redazione/timbri, `universal_pdf_engine.py` / `pdf_vision_prep.py`)
4. **FatturaPA `.xml`/`.xml.p7m`** (`fatturapa_viewer.html`, CAdES-BES)
5. **SQLite Live Grid `.sqlite`/`.db`** (`sqlite_viewer.html`, `sqlite_engine.py`)
6. **SEPA `pain.001` `.xml`** (`sepa_viewer.html`)
7. **Email & PEC `.eml`** (`eml_viewer.html`, `X-Unsent: 1`, `daticert.xml`)
8. **Calendario `.ics`** (`ics_viewer.html`)
9. **Rubrica `.vcf`** (`vcf_viewer.html`)
10. **Google Docs Cloud A4** (`/?gdoc=<DOC_ID>`, poller on-demand integrato)
11. **Google Sheets Cloud Grid** (`/?gsheet=<SHEET_ID>`, poller on-demand integrato)

> 🛑 **REGOLE LINK (`sidecar://` vs HTTP `:3016`, BANDO `file:///`)**:
> - **DIVIETO ASSOLUTO** di link `file:///` e di URL grezzi o duplicati (`\` ➔ `/`, spazi ➔ `%20`).
> - **Singolo documento creato/modificato/aperto & Launcher esplicito**: usare **`sidecar://backoffice-suite/docx_preview/...`** (auto-apertura automatica nel pannello laterale di Antigravity senza clic utente e senza `POST /api/navigate`).
> - **Liste multi-file (2+ file nella stessa risposta), quick-link discreti o link esterni**: sostituire il prefisso con **`http://127.0.0.1:3016/...`** (stessi parametri query) per evitare sovrascritture multiple del pannello laterale (oppure `sidecar://backoffice-suite/docx_preview/...` solo per il file principale e `http://127.0.0.1:3016/...` per gli altri).

| Vista / Formato | Pattern Link Markdown (Singolo / Auto-Apertura) |
| :--- | :--- |
| **Word (`.docx`)** | `👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**` |
| **Excel (`.xlsx`, `.csv`)** | `👉 **[Visualizza ed Edita <nome.xlsx> in Excel Grid](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**` |
| **PDF (`.pdf`)** | `👉 **[Visualizza <nome.pdf>](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**` *(sola lettura rapida; tasto `✏️ Modifica PDF` on-demand)* |
| **FatturaPA (`.xml`, `.xml.p7m`)** | `👉 **[Visualizza Fattura Elettronica <file.xml>](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**` |
| **SQLite Live Grid (`.sqlite`, `.db`)** | `👉 **[Apri Registro Live <file.sqlite> in Data Grid](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>)**` *(o `Ispeziona Database`)* |
| **Distinta SEPA (`pain.001` `.xml`)** | `👉 **[Verifica Distinta Bonifici SEPA <file.xml>](sidecar://backoffice-suite/docx_preview/?file=<path_urlencoded>&view=sepa)**` |
| **Bozza Email/PEC (`.eml`), `.ics`, `.vcf`** | `👉 **[Visualizza Bozza Email](sidecar://backoffice-suite/docx_preview/?file=Bozze_Email/Bozza.eml)**` / `👉 **[Esplora Rubrica](sidecar://backoffice-suite/docx_preview/?file=Archivio_NAS_Locale/rubrica.vcf)**` |
| **Confronto Split-View** | `👉 **[Apri Confronto Split-View: <fileA> vs <fileB>](sidecar://backoffice-suite/docx_preview/?left=<fileA>&right=<fileB>)**` |
| **Home Launcher Documenti (esplicito)** | `👉 **[Apri Back-Office Document Suite](sidecar://backoffice-suite/docx_preview/)**` *(solo su richiesta esplicita dell'utente)* |
| **Google Docs Cloud A4** | `👉 **[Apri e Modifica su Google Docs Cloud A4](sidecar://backoffice-suite/docx_preview/?gdoc=<DOC_ID>)**` |
| **Google Sheets Cloud Grid** | `👉 **[Apri e Modifica su Google Sheets Cloud Grid](sidecar://backoffice-suite/docx_preview/?gsheet=<SHEET_ID>)**` |

---

## 5. 🤝 Protocollo Operativo di Coworking a 4 Mani

### 5.1 Come l'Agente Assiste l'Utente in Chat

Quando l'utente richiede la creazione, revisione o modifica di un documento Word `.docx`, l'agente segue questo protocollo:

1. **Pre-Flight Check & Apertura in Antigravity 2.0 Standalone**:
   - Esegue preventivamente il pre-flight check del demone (`curl.exe -s --max-time 3 http://127.0.0.1:3016/api/list-docs`), avviando il task silenzioso `schtasks /run /tn "AntigravityWordServer"` se offline.
   - Genera o individua il file `.docx` e **fornisce sempre il link Markdown `sidecar://backoffice-suite/docx_preview/` per il singolo documento** (auto-apertura automatica nel pannello laterale di Antigravity senza clic utente e senza `POST /api/navigate`; per liste di 2+ file o quick-link discreti usare invece `http://127.0.0.1:3016/...`, sempre zero `file:///` e zero URL grezzi):
     ```markdown
     Ho predisposto la bozza del documento **Verbale_Assemblea_2026.docx**.
     Puoi visualizzarlo con impaginazione A4 e modificarlo direttamente a 4 mani:

     👉 **[Visualizza ed Edita in Word A4](sidecar://backoffice-suite/docx_preview/?file=Verbale_Assemblea_2026.docx)**
     ```
   - **Apertura Rapida Allegati & Comando `/apri`**: Per file allegati o trascinati in chat senza istruzioni o con comandi secchi (`"apri"`, `"visualizza"`), seguire la regola [`.agents/rules/apertura-rapida-sidecar.md`](../.agents/rules/apertura-rapida-sidecar.md) (risoluzione percorso reale tramite `/api/search` e `/api/list-docs?meta=1` — con `?includeInternal=1` solo per debug/manutenzione — e link `sidecar://backoffice-suite/docx_preview/` in testa alla risposta; mai quick-link automatici al Launcher senza richiesta) oppure la skill **`/apri`** ([`.agents/skills/apri/SKILL.md`](../.agents/skills/apri/SKILL.md)).
   - *(Opzionale per Auxiliary Pane)*: Se l'utente desidera la scheda standalone all'interno di Antigravity, genera l'artifact HTML inlined nella cartella Artifacts tramite `docx_preview_sidecar/docx_wysiwyg_generator.py`.

2. **Ciclo Bidirezionale Human-in-the-Loop**:
   - **Caso A (L'Agente scrive, l'Operatore vede)**:
     1. L'agente modifica il file `.docx` tramite Python (`python-docx`).
     2. Il watcher intercetta la scrittura e invia l'evento SSE `file_changed` attraverso il bridge (stato **`● Live`**).
     3. La webview ricarica il foglio A4 in ~100ms mostrando il nuovo testo all'utente senza reload della pagina.
   - **Caso B (L'Operatore corregge, l'Agente prosegue)**:
     1. L'operatore legge il foglio A4, corregge un valore numerico o una clausola e preme `Ctrl+S`.
     2. Il server salva il DOM via `universal_docx_engine.py` e il badge conferma "● Salvato".
     3. L'agente legge il file `.docx` aggiornato sul disco e procede con i task successivi (es. export PDF, bozza email con allegato, firma o archiviazione).

---

### 5.2 Diagramma di Sequenza del Flusso Bidirezionale

```mermaid
sequenceDiagram
    autonumber
    actor Utente as Utente (Back-Office)
    participant Pane as Auxiliary Pane (A4 Webview)
    participant Server as Sidecar HTTP Server (:3016 / SSE)
    participant Disco as File .docx su Disco
    participant Agente as Agente Antigravity (Python)

    Note over Utente,Agente: SCENARIO 1: L'Agente scrive, l'Utente vede all'istante
    Agente->>Disco: Scrittura modifiche .docx (python-docx / Deep Cloning)
    Disco-->>Server: fs.watch intercetta modifica file
    Server->>Pane: SSE push: {"event":"file_changed", "file":"Doc.docx"}
    Pane->>Pane: Hot-Reload istantaneo foglio A4 (docx-preview)
    Utente->>Pane: Vede il nuovo paragrafo generato dall'AI

    Note over Utente,Agente: SCENARIO 2: L'Utente modifica a video, l'Agente riceve
    Utente->>Pane: Clicca sul foglio A4, modifica testo, preme Ctrl+S
    Pane->>Server: POST /api/save { html: DOM, file: "Doc.docx" }
    Server->>Server: Esegue universal_docx_engine.py (Check Blocco Salva-Vita)
    Server->>Disco: Aggiorna file .docx binario preservando stili e tabelle
    Server-->>Pane: HTTP 200 { success: true }
    Pane->>Pane: Badge visualizza "● Salvato"
    Utente->>Agente: "Ho corretto la tabella, procedi con l'invio bozza"
    Agente->>Disco: Legge il .docx aggiornato e completa il task
```

---

## 6. 💻 Script e Template di Riferimento Python

### 6.1 Script Programmatico: `docx_deep_cloning.py`
Questo modulo contiene le funzioni di riferimento per manipolare file `.docx` a livello di nodi XML, garantendo l'inviolabilità grafica e prevenendo ogni errore di sostituzione o frammentazione run:

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
docx_deep_cloning.py - Modulo di Clonazione Profonda XML e Batch-Replace per Microsoft Word
Preserva al 100% font, colori, interlinea, elenchi nativi e relazioni .rels.
"""

import copy
import re
from typing import Dict, List, Tuple
import docx
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

def fast_batch_replace_docx(docx_path: str, replacements: List[Tuple[str, str]]) -> Dict[str, int]:
    """
    Esegue in un UNICO passaggio atomico la sostituzione sicura di stringhe
    su paragrafi, tabelle, collegamenti ipertestuali (<w:hyperlink>)
    e relazioni (.rels mailto/web), preservando al 100% font, colori e stili.
    
    replacements: list of tuples (old_str, new_str)
    """
    doc = Document(docx_path)
    
    # 1. Ordina sempre per lunghezza decrescente per evitare frammentazioni
    sorted_replacements = sorted(replacements, key=lambda x: len(x[0]), reverse=True)
    counts = {old: 0 for old, _ in sorted_replacements}

    def replace_in_element(elem):
        for t_node in elem.xpath('.//w:t'):
            if t_node.text:
                for old, new in sorted_replacements:
                    if old in t_node.text:
                        t_node.text = t_node.text.replace(old, new)
                        counts[old] += 1

    # 2. Scansione paragrafi corpo
    for p in doc.paragraphs:
        replace_in_element(p._p)

    # 3. Scansione tabelle e celle
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    replace_in_element(p._p)

    # 4. Scansione Header e Footer di tutte le sezioni
    for sec in doc.sections:
        for hf in [sec.header, sec.first_page_header, sec.even_page_header,
                   sec.footer, sec.first_page_footer, sec.even_page_footer]:
            if hf:
                for p in hf.paragraphs:
                    replace_in_element(p._p)
                for table in hf.tables:
                    for row in table.rows:
                        for cell in row.cells:
                            for p in cell.paragraphs:
                                replace_in_element(p._p)

    # 5. Aggiornamento target nelle relazioni (es. mailto: o url in .rels)
    for rId, rel in list(doc.part.rels.items()):
        if rel.target_ref:
            for old, new in sorted_replacements:
                if old in rel.target_ref:
                    rel._target = rel.target_ref.replace(old, new)

    doc.save(docx_path)
    return counts

def clone_paragraph_with_text(template_p_elem, new_text: str):
    """
    Clona un elemento XML di paragrafo preservando al 100% font, colore,
    spaziatura, rientri e numerazioni/bullet nativi.
    """
    new_p = copy.deepcopy(template_p_elem)
    runs = new_p.xpath('.//w:r')
    if runs:
        for extra in runs[1:]:
            new_p.remove(extra)
        text_nodes = runs[0].xpath('.//w:t')
        if text_nodes:
            text_nodes[0].text = new_text
    return new_p

def clean_visual_cues_and_notes(docx_path: str):
    """
    Rimuove evidenziazioni di lavoro temporanee e note visive dell'utente.
    """
    doc = Document(docx_path)
    
    # Rimuove evidenziazioni su tutti i run
    for p in doc.paragraphs:
        for r in p.runs:
            if r.font.highlight_color:
                r.font.highlight_color = None
        # Rimuove evidenziazioni XML dirette
        for shd in p._p.xpath('.//w:r//w:highlight | .//w:r//w:shd'):
            shd.getparent().remove(shd)

    # Scansione tabelle
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    for r in p.runs:
                        if r.font.highlight_color:
                            r.font.highlight_color = None

    doc.save(docx_path)
```

---

### 6.2 Motore di Salvataggio Universale: `universal_docx_engine.py`
Questo script converte il DOM HTML modificato dall'utente nella Webview nel file `.docx` finale. Include il **Blocco di Sicurezza Salva-Vita** che impedisce la scrittura se non viene estratto alcun elemento:

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
universal_docx_engine.py - Motore Universale HTML/DOM -> .docx con Blocco Salva-Vita
"""

import sys
import os
import re
import json
import argparse
from bs4 import BeautifulSoup, NavigableString, Tag
import docx
from docx import Document
from docx.shared import Pt, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

def parse_hex_color(color_str: str):
    if not color_str:
        return None
    color_str = color_str.strip().lower()
    hex_match = re.match(r'^#([0-9a-f]{6})$', color_str)
    if hex_match:
        h = hex_match.group(1)
        return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    rgb_match = re.match(r'^rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$', color_str)
    if rgb_match:
        return RGBColor(int(rgb_match.group(1)), int(rgb_match.group(2)), int(rgb_match.group(3)))
    return None

def convert_html_to_docx(html_content: str, output_path: str, base_docx: str = None) -> str:
    soup = BeautifulSoup(html_content, 'html.parser')
    container = soup.find('div', id='document-container') or soup.find('div', class_='docx-wrapper') or soup.body or soup

    page_sections = container.find_all('section', class_='docx')
    if not page_sections:
        page_sections = [container]

    doc = Document()
    
    # Preserva margini del documento base originale se presente
    if base_docx and os.path.exists(base_docx):
        try:
            template_doc = Document(base_docx)
            for s_idx, sec in enumerate(doc.sections):
                if s_idx < len(template_doc.sections):
                    orig_sec = template_doc.sections[s_idx]
                    sec.top_margin = orig_sec.top_margin
                    sec.bottom_margin = orig_sec.bottom_margin
                    sec.left_margin = orig_sec.left_margin
                    sec.right_margin = orig_sec.right_margin
                    sec.page_width = orig_sec.page_width
                    sec.page_height = orig_sec.page_height
        except Exception:
            pass

    total_elements = 0
    for p_idx, page in enumerate(page_sections):
        if p_idx > 0:
            doc.add_page_break()
        # Elabora paragrafi, titoli, tabelle ed elenchi
        for elem in page.children:
            if isinstance(elem, Tag):
                tag = elem.name.lower()
                if tag in ['h1', 'h2', 'h3', 'h4']:
                    p = doc.add_paragraph()
                    r = p.add_run(elem.get_text())
                    r.bold = True
                    r.font.size = Pt(16 if tag == 'h1' else 14)
                    total_elements += 1
                elif tag == 'p':
                    p = doc.add_paragraph()
                    p.add_run(elem.get_text())
                    total_elements += 1
                elif tag == 'table':
                    rows = elem.find_all('tr')
                    if rows:
                        num_cols = max(len(r.find_all(['td', 'th'])) for r in rows)
                        table = doc.add_table(rows=len(rows), cols=num_cols)
                        table.style = 'Table Grid'
                        for r_i, row in enumerate(rows):
                            for c_i, cell in enumerate(row.find_all(['td', 'th'])):
                                if c_i < num_cols:
                                    table.cell(r_i, c_i).text = cell.get_text().strip()
                        total_elements += 1

    # 🛡️ BLOCCO DI SICUREZZA SALVA-VITA (Anti-Corruzione)
    if total_elements == 0:
        raise ValueError("BLOCCO DI SICUREZZA SALVA-VITA: Nessun elemento estratto dall'HTML. Salvataggio abortito per prevenire la corruzione o lo svuotamento del file .docx.")

    doc.save(output_path)
    return output_path
```

---

### 6.3 ⚡ Compilazione Deterministica Template Word ed Excel: `tools/template_filler.py`

Per la generazione automatica di preventivi, contratti, perizie, lettere di sollecito o fatture a partire da modelli grafici aziendali senza degradare minimamente la qualità tipografica, il sistema adotta [`tools/template_filler.py`](../tools/template_filler.py).

#### 1. Sintassi dei Segnaposto
- **Campi Singoli**: `{{NOME_CAMPO}}` (es. `{{CLIENTE}}`, `{{DATA_DOCUMENTO}}`, `{{IBAN}}`, `{{TOTALE_COMPLESSIVO}}`). Il motore sostituisce il segnaposto preservando font, corpo, colore, spaziatura ed evidenziazioni originali del run XML o della cella Excel.
- **Sezioni Tabellari Dinamiche (Multi-Riga)**:
  `{{#RIGHE}}` ... `{{/RIGHE}}` *(o `{{#LINEE}}` ... `{{/LINEE}}`)*
  In una riga di tabella Word o Excel, la presenza del tag di apertura `{{#TAG}}` nella prima cella e di chiusura `{{/TAG}}` nell'ultima istruisce il compilatore a clonare profondamente la riga per ogni elemento della lista JSON, popolando le singole colonne (`{{CODICE}}`, `{{DESCRIZIONE}}`, `{{PREZZO}}`, `{{IVA}}`) e mantenendo bordi, sfondi, allineamenti e formule.

#### 2. Cheat Sheet Comandi CLI
```powershell
# 1. Ispezione segnaposto presenti in un template .docx o .xlsx
python tools/template_filler.py inspect <template.docx_o_xlsx> [--json]

# 2. Compilazione singola di un documento con payload JSON (--data stringa/file o --data-file)
python tools/template_filler.py fill <template.docx> --data <dati.json> --out <documento_compilato.docx> [--dry-run] [--json]

# 3. Compilazione batch in serie (N documenti da lista JSON o CSV; --records alias --data-list)
python tools/template_filler.py batch <template.docx> --records <lista_clienti.json> --out-dir <cartella_output> [--pattern <nome_{{TAG}}.docx>] [--json]
```

#### 3. Apertura Istantanea nella Suite (`sidecar://` & HTTP `:3016`)
Non appena il documento è generato da `template_filler.py`, l'agente fornisce il link `sidecar://backoffice-suite/docx_preview/` per l'auto-apertura automatica nel pannello laterale di Antigravity (o link `http://127.0.0.1:3016/?file=...` nel caso di elenchi multi-file da compilazione `batch`):
```markdown
👉 **[Visualizza ed Edita in Word A4](sidecar://backoffice-suite/docx_preview/?file=<documento_compilato.docx>)**
```
Il watcher del server `:3016` notifica via SSE (`● Live` via bridge) il cambio file e la vista A4 si aggiorna in tempo reale senza reload.

---

## 7. 🚀 Estensioni Future & Roadmap
- **Revisioni Tracciate Native**: Generazione di tag `<w:ins>` e `<w:del>` per consentire all'utente di approvare o rifiutare le proposte dell'agente con i comandi nativi Word "Accetta/Rifiuta".
- **Commenti a Margine**: Inserimento di commenti Word nativi (`<w:comment>`) per apporre note esplicative a latere del testo.
- **Supporto Immagini e Forme Vettoriali**: Preservazione avanzata dei blocchi di disegno OpenXML (`w:drawing`).
