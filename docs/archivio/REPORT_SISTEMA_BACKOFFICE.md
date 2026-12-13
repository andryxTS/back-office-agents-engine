# 🏛️ MASTER REPORT: ARCHITETTURA, FUNZIONALITÀ E VISIONE STRATEGICA DEL PROGETTO "BACK-OFFICE AGENTS SUITE" (EX ESPERIMENTI DOCS)

> 📍 **Percorso File**: `REPORT_SISTEMA_BACKOFFICE.md`  
> 📅 **Data Documento**: 10 Novembre 2026  
> 🏷️ **Versione Architetturale**: 3.5 (Unified Back-Office Suite & Multi-Channel Coworking)  
> 🎯 **Destinatario**: AI Analyst / Senior Systems Architect per Audit Strategico ed Evoluzione Futura  

---

## 📑 INDICE GENERALE DEI CONTENUTI

1. [Visione d'Insieme & Filosofia Progettuale](#1-visione-dinsieme--filosofia-progettuale)
2. [Architettura Tecnica Globale: Il Modello Hub & Spoke e il Triplo Binario](#2-architettura-tecnica-globale-il-modello-hub--spoke-e-il-triplo-binario)
3. [Censimento e Analisi Approfondita dei Moduli & Funzionalità Operative](#3-censimento-e-analisi-approfondita-dei-moduli--funzionalità-operative)
   - 3.1 [Microsoft Word (.docx): Rendering A4, Fluent UI e Deep XML Cloning](#31-microsoft-word-docx-rendering-a4-fluent-ui-e-deep-xml-cloning)
   - 3.2 [Microsoft Excel (.xlsx, .csv): Spreadsheet Grid, Formula Bar e OpenPyXL](#32-microsoft-excel-xlsx-csv-spreadsheet-grid-formula-bar-e-openpyxl)
   - 3.3 [Universal PDF Studio (.pdf): Modifica In-Place, AcroForms e Redazione GDPR](#33-universal-pdf-studio-pdf-modifica-in-place-acroforms-e-redazione-gdpr)
   - 3.4 [Google Workspace Cloud Suite: Docs, Sheets e Slides](#34-google-workspace-cloud-suite-docs-sheets-e-slides)
   - 3.5 [Posta Elettronica Universale: Gmail API + IMAP/SMTP Standard e "Bozze Sicure"](#35-posta-elettronica-universale-gmail-api--imapsmtp-standard-e-bozze-sicure)
   - 3.6 [Google Calendar: Doppio Binario CLI/REST, Latenza Zero e Procedura Musica](#36-google-calendar-doppio-binario-clirest-latenza-zero-e-procedura-musica)
4. [Framework di Governance, Standard "Procedure/" & Ottimizzazione del Contesto](#4-framework-di-governance-standard-procedure--ottimizzazione-del-contesto)
5. [Adattamento Multi-Ambiente & Cross-Platform (Windows vs Linux Headless)](#5-adattamento-multi-ambiente--cross-platform-windows-vs-linux-headless)
6. [Registro Sperimentale, Scelte Architetturali Chiave & Pattern Salvavita](#6-registro-sperimentale-scelte-architetturali-chiave--pattern-salvavita)
7. [Analisi Critica: Limiti Attuali, Attriti e Debito Tecnico](#7-analisi-critica-limiti-attuali-attriti-e-debito-tecnico)
8. [Probabile Direzione Futura e Scenari Evolutivi (Roadmap per l'AI Analyst)](#8-probabile-direzione-futura-e-scenari-evolutivi-roadmap-per-lai-analyst)

---

## 1. 🌟 VISIONE D'INSIEME & FILOSOFIA PROGETTUALE

### 1.1 Che cos'è "Back-Office Agents Suite"
Il progetto **Back-Office Agents Suite** (precedentemente denominato *Esperimenti Docs*) è una piattaforma avanzata di **Coworking Uomo-Agente (Human-in-the-Loop)** progettata per consentire ad agenti di intelligenza artificiale di operare a quattro mani con l'utente sui flussi di lavoro documentali, amministrativi e di comunicazione tipici del back-office aziendale e professionale.

A differenza dei software di automazione rigidi (RPA tradizionali) o dei semplici wrapper di API, il progetto trasforma l'agente AI in un **collaboratore d'ufficio virtuale seduto alla stessa scrivania dell'operatore umano**, capace di manipolare in tempo reale:
- **Documenti di Testo**: Microsoft Word (`.docx`) locale e Google Docs su cloud.
- **Fogli di Calcolo**: Microsoft Excel (`.xlsx`, `.csv`) locale e Google Sheets su cloud.
- **Documenti Fissi e Modulistica**: Adobe PDF (`.pdf`) per compilazione contratti, timbri, firme e redazione dati sensibili.
- **Presentazioni**: Google Slides.
- **Posta Elettronica**: Caselle Google Workspace (`@gmail.com`) e caselle aziendali su domini personalizzati (protocolli standard IMAP4rev1/SMTP su hosting come Netsons, Aruba, cPanel).
- **Agende e Pianificazione**: Google Calendar per la gestione appuntamenti e disponibilità.

### 1.2 Il Superamento dei Chatbot Convenzionali
Nei chatbot LLM convenzionali (ChatGPT, Claude, interfacce web standard), l'interazione documentale soffre di profonde fratture operative:
1. **L'Attrito del Copia-Incolla**: L'utente deve copiare testi frammentari dalla chat, incollarli in Word o Excel, correggere font sballati, sistemare margini e rigenerare layout.
2. **La Corruzione Grafica e Tipografica**: Quando un modello convenzionale riscrive un documento formattato (es. un CV, un contratto o un prospetto contabile), distrugge sistematicamente gli stili originali (font, colori esadecimali, interlinea, elenchi numerati nativi, gerarchie OpenXML), generando testi piatti o stili di default generici.
3. **Il Fallimento delle Automazioni GUI Basate su Visione**: I tentativi di far pilotare interfacce web di Google Docs o Office tramite agenti di visione (screenshot continui, clicker virtuali del mouse, OCR) falliscono miseramente per latenza inaccettabile (decine di secondi a modifica), fragilità delle canvas web e consumo smisurato di token.
4. **Il Rischio "Allucinazione da Invio Diretto" nelle Email**: Consentire a un agente di spedire messaggi di posta in autonomia espone a rischi inaccettabili di reputazione, refusi, invii a destinatari errati o comunicazioni imprecise.

### 1.3 I Pilastri Fondamentali del Paradigma di Coworking
Per risolvere queste criticità alla radice, il progetto adotta quattro pilastri non negoziabili:

```mermaid
graph TD
    A["🎯 FILOSOFIA BACK-OFFICE AGENTS"] --> B["1. Zero Attrito per l'Utente<br/>(Visual-First, Nessun Codice)"]
    A --> C["2. Inviolabilità Grafica & Stilistica<br/>(Deep XML Cloning & OpenXML)"]
    A --> D["3. Sincronizzazione a Bassa Latenza<br/>(Live SSE Hot-Reload < 100ms)"]
    A --> E["4. Principio Human-in-the-Loop<br/>(Bozze Sicure & Supervisione Visiva)"]
```

- **Zero Attrito**: L'utente (anche un profilo d'ufficio non tecnico) interagisce visivamente con fogli A4 reali o griglie Excel direttamente nel proprio ambiente di lavoro. Non deve conoscere comandi di terminale, Git o linguaggi di programmazione.
- **Inviolabilità Grafica**: Qualsiasi paragrafo, riga di tabella o valore numerico iniettato dall'agente deve risultare visivamente e strutturalmente indistinguibile dai contenuti originali redatti dall'uomo.
- **Live Hot-Reload Bidirezionale (< 100ms)**: Agente e utente operano sullo stesso file su disco o sullo stesso foglio cloud. Quando l'agente applica una modifica, l'interfaccia a video si aggiorna all'istante senza ricaricare l'intera pagina.
- **Bozze Sicure di Default (Safe Drafts)**: Per la posta elettronica, l'invio diretto autonomo è bandito. L'agente compone bozze MIME perfette depositate sul server (Gmail Drafts o IMAP `\Draft`); l'utente mantiene sempre il controllo finale tramite un clic consapevole.

---

## 2. 🏛️ ARCHITETTURA TECNICA GLOBALE: IL MODELLO HUB & SPOKE E IL TRIPLO BINARIO

L'infrastruttura del progetto non è un monolite, bensì una federazione modulare orchestrata secondo il modello **Hub & Spoke** e fruibile attraverso un **Triplo Binario Operativo**.

```mermaid
graph TB
    subgraph HUB ["🎯 MASTER HUB DI PROVISIONING & GOVERNANCE"]
        MASTER["SKILL_INSTALLAZIONE_BACKOFFICE.md<br/>• Provisioning GCP & OAuth Automatizzato<br/>• Configurazione Multi-Account IMAP/SMTP<br/>• Setup Demoni Locali & Task Scheduler Zero-Window"]
    end

    subgraph BINARIO_A ["🖥️ BINARIO A: ANTIGRAVITY IDE (VS CODE BASED)"]
        DOCK["open_doc.py + Task Scheduler AHK<br/>• Frameless Docked Overlay (Brave/Chrome --app)<br/>• Scansione divisori in 25ms (GDI BitBlt)<br/>• Always-On-Top incastonato al millimetro"]
        SEL_BRIDGE["docs_selection_bridge.ahk<br/>• Cattura selezione mouse in 15ms<br/>• ClipboardAll binary restore trasparente<br/>• Badge flottante d'invio focus"]
        EXT["antigravity-extension (docs-companion)<br/>• Ascolto stream SSE :3055/events<br/>• Iniezione automatica prompt (Lexical API)<br/>• StatusBar: Alt+D (Docs), Alt+S (Slide)"]
        SUPERDOC["Estensione SuperDoc Editor<br/>• Rendering nativo DOCX in-tab"]
    end

    subgraph BINARIO_B ["🌐 BINARIO B: ANTIGRAVITY 2.0 STANDALONE (MICRO-SERVIZI WEBVIEW)"]
        SUITE_3016["Demone Locale Suite :3016 (server.mjs)<br/>• Word A4 Fluent UI (docx-preview inlined)<br/>• Excel Spreadsheet Grid (formula bar fx)<br/>• PDF Studio (AcroForms, annotazioni, GDPR)<br/>• Hot-Reload SSE debounced a 350ms"]
        SUITE_3017["Google Workspace Cloud Suite integrata in :3016<br/>• Google Docs Cloud A4 (gcloud_sync_engine.py)<br/>• Google Sheets Cloud Grid (USER_ENTERED)<br/>• Live Hot-Reload SSE cloud_changed (senza demone :3017)"]
    end

    subgraph BINARIO_C ["⚡ BINARIO C: FAST REST SIDECAR (:3055)"]
        SIDECAR["docs_sidecar.py (FastAPI / HTTP Router)<br/>• Google Docs/Slides Batch Updates<br/>• Gmail API & IMAP/SMTP drafts router<br/>• Google Calendar Fast REST sub-millisecondo<br/>• SSE Event Broker & In-Memory Selection"]
    end

    subgraph STORAGE ["🔐 ISOLAMENTO CRITTOGRAFICO CREDENZIALI"]
        T_GMAIL["gmail_token.json (OAuth Workspace)"]
        T_EMAIL["email_accounts.json (Config IMAP/SMTP & env)"]
        T_DOCS["token.json (Google Docs/Slides)"]
        T_GCAL["plugin_data/gcalendar/token.json (Calendar A Vita)"]
    end

    MASTER --> BINARIO_A
    MASTER --> BINARIO_B
    MASTER --> BINARIO_C
    BINARIO_A --> BINARIO_C
    BINARIO_B --> STORAGE
    BINARIO_C --> STORAGE
```

### 2.1 L'Architettura Hub & Spoke
- **Master Hub (`Skills/SKILL_INSTALLAZIONE_BACKOFFICE.md`)**: È il punto unificato di configurazione, provisioning cloud (GCP Console automatizzata tramite subagent browser nativo DevTools), generazione token permanenti offline, configurazione caselle hosting e deployment dei servizi locali.
- **Vertical Spokes (Skill Operative Quotidiane)**:
  - `Skills/SKILL_DOCX_COWORKING.md`: suite unificata Word, Excel e PDF.
  - `Skills/SKILL_GDOCS_COWORKING.md`: Google Docs e Google Slides con visualizzazione integrata.
  - `Skills/SKILL_GSHEETS_COWORKING.md`: Google Sheets e protocollo Detached OAuth.
  - `Skills/SKILL_EMAIL_COWORKING.md`: hub universale di posta elettronica (Gmail + IMAP/SMTP).
  - `Skills/SKILL_GMAIL_COWORKING.md`: motore specializzato caselle Google Workspace.
  - `Skills/SKILL_GCALENDAR_COWORKING.md`: motore di agenda e appuntamenti sub-secondo.
  - `Procedure/`: catalogo di procedure verticali isolate ad attivazione condizionale.

### 2.2 Il Triplo Binario di Esecuzione

#### 1. Binario A: Antigravity IDE (VS Code-based Workspace)
Dedicato all'utente che sviluppa o lavora all'interno dell'ambiente IDE.
- **Rilevamento Geometrico al Millimetro (`open_doc.py`)**: Uno script Python esegue in ~25ms la cattura dello schermo via GDI nativo Windows (`BitBlt`), individua la coordinata X di separazione tra la Sidebar Explorer (a sinistra) e il Pannello Chat dell'Agente (a destra), e calcola la larghezza esatta dell'area editor centrale.
- **Frameless Docked Overlay (`open_doc_window.ahk`)**: Tramite il Task Scheduler di Windows (`AntigravityDocViewer`), lancia un browser Chromium (Brave o Chrome) in modalità `--app="<URL>"`, lo priva della cornice del sistema operativo, lo incastona a filo perfetto tra i pannelli dell'IDE e vi applica la proprietà `Always-On-Top`. Per l'utente, la finestra cloud appare come una tab nativa dell'IDE.
- **Auto-Selection Bridge Trasparente (`docs_selection_bridge.ahk`)**: Monitora costantemente la selezione del mouse sui documenti. Esegue un backup binario istantaneo degli appunti (`ClipboardAll`), estrae il testo evidenziato in 15ms e ripristina la clipboard originale dell'utente senza alterarne il contenuto. Mostra a video un badge elegante (`💬 Invia all'Agente: "..."`) e trasmette il testo al Sidecar locale.
- **Estensione Nativa IDE (`docs-companion`)**: Un'estensione VS Code collegata in symlink ascolta il demone Sidecar via SSE (`:3055/events`). Alla pressione del badge o all'attivazione del focus, inietta automaticamente il testo selezionato direttamente nel prompt di chat dell'agente (`SELEZIONE: «...»`) tramite le API private dell'interfaccia (Lexical editor). Offre inoltre scorciatoie da tastiera dedicate (`Alt+D` per Docs, `Alt+S` per Slides) e pulsanti interattivi nella StatusBar.

#### 2. Binario B: Antigravity 2.0 Standalone Webview Suite (Micro-Servizi Locali)
Dedicato all'ambiente Antigravity 2.0 (app conversazionale desktop senza struttura multi-pannello VS Code).
- **Demone Locale Suite :3016 (`server.mjs`)**: Un micro-servizio Node.js leggero e resiliente che serve la suite documentale d'ufficio (Word, Excel, PDF) con interfacce web responsive in Fluent UI Microsoft 365, broker SSE e motori di salvataggio atomici Python.
- **Demone Cloud Suite (Integrato in `:3016`)**: Originariamente implementato come micro-servizio separato su porta `:3017` (`gworkspace_cloud_suite/server.mjs`), è stato consolidato e unificato direttamente all'interno della Unified Back-Office Suite (`:3016`), eliminando la necessità del secondo demone Node.js.
- **Architettura Zero-Window (`launch_hidden.vbs` + Task Scheduler)**: Poiché `node.exe` appartiene al subsystem CONSOLE di Windows (che provocherebbe l'apertura fastidiosa di finestre nere di prompt comandi sul desktop), i demoni vengono avviati tramite Windows Task Scheduler invocando l'interprete GUI di sistema `wscript.exe` con flag `SW_HIDE` (`0`). I server operano in background con zero finestre, zero sfarfallii e zero icone sulla barra delle applicazioni.

#### 3. Binario C: Fast REST Sidecar :3055 (`docs_sidecar.py`)
Un demone Python/FastAPI asincrono che funge da router ad alte prestazioni e broker di eventi per l'intero ecosistema. Mantiene le connessioni attive e le librerie caricate in memoria, consentendo consultazioni dell'agenda Calendar in 15ms, dispatching di email in 35ms, aggiornamenti batch di documenti Google e bridging SSE delle selezioni testuali.

---

## 3. 🔍 CENSIMENTO E ANALISI APPROFONDITA DEI MODULI & FUNZIONALITÀ OPERATIVE

```mermaid
graph LR
    subgraph MODULI ["📦 SUITE APPLICATIVA UNIFICATA"]
        M_WORD["📄 Microsoft Word (.docx)<br/>Fluent UI A4 + Deep XML Cloning"]
        M_EXCEL["📊 Microsoft Excel (.xlsx, .csv)<br/>Grid Fluent UI + Formula Bar fx"]
        M_PDF["📑 Universal PDF Studio (.pdf)<br/>In-Place Edit + AcroForms + GDPR"]
        M_GWS["☁️ Google Workspace Cloud<br/>Docs A4 + Sheets Grid + Slides"]
        M_MAIL["📧 Email Coworking Hub<br/>Gmail Workspace + IMAP/SMTP Standard"]
        M_CAL["📅 Google Calendar Fast REST<br/>Latenza Zero + PROC-001 Musica"]
    end
```

### 3.1 Microsoft Word (.docx): Rendering A4, Fluent UI e Deep XML Cloning
Il modulo Word permette all'agente e all'utente di co-editare documenti complessi preservando al 100% l'integrità tipografica originale.

- **Interfaccia Webview Fluent UI A4 (`index.html`)**:
  - Titlebar Word (`30px`, colore ufficiale `#185abd`) con selettore documenti del workspace ad ellissi automatica e badge di salvataggio blindato a capo-zero ("● Salvato" / "● Modifiche non salvate").
  - Ribbon Toolbar Multifunzione ultra-compatta (`32px`, totale header esattamente `62px` per massimizzare lo spazio utile del foglio).
  - Popover "⋯" intelligente in stile Google Docs per schermi stretti: include controlli per tabelle (3×2, inserimento righe), interruzione pagina (`Ctrl+Enter`), linea divisoria, barrato, elenchi numerati e checkbox interattive.
  - Rendering A4 reale basato su `docx-preview` inlined a zero dipendenze esterne: visualizza margini reali di pagina (`pgMar`), interlinee, ombreggiature 3D dei fogli e supporto WYSIWYG per digitazione diretta con tastiera.
- **Motore di Manipolazione: Deep XML Cloning (`docx_deep_cloning.py`)**:
  - L'agente non utilizza costruttori generici di `python-docx` con stili di default (es. colore `#000000` o interlinee standard).
  - Ispezione preliminare dei nodi XML adiacenti: rileva font (`w:rFonts`), corpo in mezzi punti (`w:sz`), colore esatto (`w:color`), stili (`w:b`, `w:i`, `w:u`), allineamento (`w:jc`), interlinea (`w:spacing`) ed elenchi puntati nativi (`w:numPr`).
  - Clonazione strutturale (`copy.deepcopy` sui nodi `_p` e `_tr`): clona l'intero elemento XML originale e si limita a rimpiazzare il testo nei tag `<w:t>`, garantendo che le nuove righe o sezioni siano visivamente indistinguibili dal documento preesistente.
- **Risoluzione delle Trappole OpenXML**:
  - *Collegamenti Ipertestuali (`<w:hyperlink>`)*: estrazione e sostituzione tramite XPath `.//w:t` e sincronizzazione obbligatoria del target di relazione in `doc.part.rels`.
  - *Virgolette Tipografiche (Curly Quotes)*: normalizzazione bidirezionale di virgolette e apostrofi curvi (`\u201c`, `\u201d`, `\u2019`) per prevenire mancate sostituzioni.
  - *Ordinamento decrescente delle sostituzioni*: ordinamento per lunghezza delle chiavi prima della scansione batch per evitare che parole brevi frammentino frasi complesse.
- **Interazione Visiva con l'Utente**:
  - Rilevamento ed esecuzione di note provvisorie lasciate nel testo (*«Gemini, compila questa sezione...»*).
  - Elaborazione e ripulitura automatica di evidenziazioni colorate applicate dall'utente (`w:shd` o `w:highlight`).
  - Gestione dei suggerimenti di revisione e testo cancellato (`w:del`).
- **Motore di Salvataggio Universale (`universal_docx_engine.py`)**:
  - Serializza il DOM modificato dalla webview e lo riconverte in OpenXML nativo.
  - Integra il **Blocco di Sicurezza Salva-Vita Anti-Svuotamento**: conta ricorsivamente ogni elemento estratto; se il conteggio è pari a 0 (errore di parsing o rete), abortisce tassativamente la scrittura su disco impedendo la corruzione o il troncamento a 0 byte del file.

### 3.2 Microsoft Excel (.xlsx, .csv): Spreadsheet Grid, Formula Bar e OpenPyXL
Il modulo per i fogli di calcolo colma il divario tra dati tabellari statici e analisi interattiva.

- **Interfaccia Webview Fluent UI Excel (`excel_editor.html`)**:
  - Titlebar Verde Excel (`#107c41`) con monitoraggio dello stato di salvataggio.
  - Ribbon Toolbar per formattazione celle (grassetto, corsivo, sottolineato, allineamento, tavolozza colori sfondo/testo, inserimento/eliminazione righe e colonne, formattazione valuta `€` e percentuale `%`).
  - **Barra delle Formule Interattiva (`#formulaBar`)**: visualizza la coordinata attiva (es. `E4`), riceve input matematici e valuta in tempo reale formule (`=SUM(...)`, `=AVERAGE(...)`, moltiplicazioni tra coordinate `=C4*D4`, percentuali e sottrazioni).
  - Griglia a righe numerate e colonne alfabetiche con selezione fluida, navigazione tramite frecce direzionali e **ridimensionamento libero delle colonne** (trascinamento bordo fino a 28px con testo ad ellissi `...`).
  - Gestione multi-foglio (Sheet Tabs) in basso con aggiunta e navigazione tra schede di lavoro.
- **Motore Backend (`universal_xlsx_engine.py`)**:
  - Basato su `openpyxl`, legge le formule native memorizzate nei file `.xlsx` (`data_only=False`), preserva formattazioni, larghezze colonne e stili.
  - Scrittura transazionale protetta da Blocco Salvavita Anti-Svuotamento (rifiuta payload con 0 fogli o 0 celle valorizzate).

### 3.3 Universal PDF Studio (.pdf): Modifica In-Place, AcroForms e Redazione GDPR
Uno studio completo integrato nella suite per la manipolazione di documenti non modificabili.

- **Interfaccia Webview Acrobat Red (`pdf_editor.html`, `#b30b00`)**:
  - Desk A4 multi-pagina con rendering raster ad alta definizione (150 DPI) per visualizzazione nitida e overlay vettoriale SVG per interazioni geometriche.
- **Funzionalità Operative Avanzate**:
  - 🖐️ **Pan & Zoom fluido**: navigazione continua con centratura automatica della larghezza ottimale.
  - ✏️ **Modifica Testo In-Place**: consente di cliccare su qualsiasi riga o paragrafo del PDF, eseguire la redazione ottica trasparente del testo sottostante e reinserire il testo modificato clonando automaticamente font, dimensione pt e colore originale.
  - 📝 **Compilatore Interattivo di Moduli AcroForms**: compilazione guidata di campi di testo, checkbox e menu a tendina presenti in moduli PDF ufficiali e contratti.
  - 🖍️ **Evidenziatore Colorato**: marcatura visuale di frasi ed estratti normativi o contrattuali.
  - ⬛ **Oscuramento Irreversibile GDPR (Redaction)**: applicazione di rettangoli opaci con rimozione crittografica permanente dei dati sottostanti (codici fiscali, IBAN, numeri di telefono, indirizzi personali), garantendo piena conformità alle normative sulla privacy.
  - 🏷️ **Timbri Professionali Stilizzati**: applicazione immediata con un clic di timbri aziendali preconfigurati (`APPROVATO` verde, `BOZZA` ambra, `PAGATO` blu, `RISERVATO` rosso).
  - 🔄 **Rotazione Pagine**: correzione rapida dell'orientamento a passi di 90°.
- **Motore Backend (`universal_pdf_engine.py`)**:
  - Sviluppato con **PyMuPDF (`fitz`)**, esegue scansione di blocchi di testo, coordinate bounding box, estrazione metadati e salvataggio atomico con backup transazionale.

### 3.4 Google Workspace Cloud Suite: Docs, Sheets e Slides
La gestione dei documenti Google nel cloud supera le limitazioni dei browser esterni tramite sincronizzazione trasparente.

- **Google Workspace Cloud Suite (Integrata su Porta :3016)**:
  - Servita direttamente dalla Unified Back-Office Suite `:3016` con poller Cloud on-demand (precedentemente su demone dedicato `:3017`).
  - Motore di sincronizzazione Python `gcloud_sync_engine.py`:
    * `pull_gdoc`: esporta il Google Doc in HTML via Drive/Docs API v1, preservando gerarchie e stili per la webview A4 locale.
    * `push_gdoc`: alla pressione di `Ctrl+S`, valida il contenuto (Blocco Salvavita: rifiuta payload < 10 caratteri) e aggiorna in-place il vero Google Doc nel cloud tramite `drive.files().update` preservando l'ID del file.
    * `pull_gsheet` e `push_gsheet`: estrae i dati completi con Google Sheets API v4 (`includeGridData=True`), espone la griglia interattiva con barra formula e salva con `valueInputOption="USER_ENTERED"` facendo valutare le formule nativamente dai server di Google.
- **Integrazione con i Plugin Ufficiali Antigravity**:
  - `/gdocs`: CLI `gdocs.cmd` per manipolazione headless avanzata (3-way sync Markdown con `mutate sync`, sostituzioni batch, inserimento tabelle ed export).
  - `/gsheets`: CLI `gsheets.cmd` per operazioni mirate (`readonly read` con formule `--value-render-option FORMULA`, estrazione smart chips `read-links`).
  - Google Slides: manipolazione diretta tramite REST API Google Slides v1 (`presentations.batchUpdate`) per sostituzioni atomiche (`replaceAllText`).
- **Pattern Deterministici Google Docs Risolti**:
  - *Intestazione Esclusiva a Pagina 1*: creazione di un `SectionBreak` (`NEXT_PAGE`), generazione di un header indipendente per la Sezione 2 lasciato vuoto e valorizzazione dell'header della Sezione 1, impostando `useFirstPageHeaderFooter: false`.
  - *Eliminazione Ghost Pages (Pagine Bianche)*: forzatura dello stile `NORMAL_TEXT` con 0pt prima e dopo sui paragrafi di `insertPageBreak`.
  - *Invariante Ultimo Carattere*: divieto di cancellare l'ultimo newline assoluto del body (`endIndex - 1`) per evitare errori `400 Bad Request`.

### 3.5 Posta Elettronica Universale: Gmail API + IMAP/SMTP Standard e "Bozze Sicure"
Un hub di comunicazione unificato per caselle personali e domini aziendali.

- **Canale Google Workspace / Gmail (`gmail_tool.py`)**:
  - Interazione diretta con Google Gmail REST API v1.
  - Decodifica ricorsiva MIME multipart complessa (messaggi annidati, alternanze testo/HTML).
  - Sanitizzazione HTML avanzata con BeautifulSoup4 per estrazione di testo puro pulito privo di script o stili inline.
  - Gestione token isolato `gmail_token.json` con auto-refresh silenzioso.
- **Canale Hosting Standard IMAP/SMTP (`email_tool.py`)**:
  - Piena aderenza agli standard RFC 3501 (IMAP4rev1 con SSL porta 993) e RFC 5321 (SMTP con SSL porta 465).
  - Compatibilità certificata con hosting **Netsons**, **Aruba**, **cPanel**, **Plesk** e server Postfix/Dovecot.
  - Multi-account in `email_accounts.json` con estrazione sicura delle password da variabili d'ambiente di sistema (`password_env`), garantendo zero password nei sorgenti o su Git.
  - Algoritmo di Auto-Discovery euristico per cartelle speciali: individua dinamicamente `INBOX.Drafts` o `Drafts` e `INBOX.Sent` o `Sent`.
- **Il Principio Inviolabile delle "Bozze Sicure" (Safe Drafts by Default)**:
  - *Default categorico*: Quando l'agente riceve l'ordine di preparare un'email, rispondere a un messaggio o generare un briefing, compone il messaggio MIME conforme a RFC 2822 e lo deposita **esclusivamente come bozza sul server remoto** (su Gmail via `users.drafts.create`, su IMAP via comando `APPEND` nella cartella bozze con flag `\Draft`). Nessuna sessione di invio SMTP viene aperta.
  - *Controllo umano finale*: L'utente visualizza la bozza nella propria webmail o client, ne controlla la correttezza e la spedisce con un singolo clic.
  - *Invio diretto autorizzato (`send`)*: Eseguito solo ed esclusivamente dietro comando esplicito e consapevole dell'utente; in caso di invio SMTP, una copia conforme viene archiviata automaticamente in `INBOX.Sent` via IMAP APPEND.

### 3.6 Google Calendar: Doppio Binario CLI/REST, Latenza Zero e Procedura Musica
Gestione completa del tempo e delle scadenze senza attriti.

- **Architettura a Doppio Binario Coordinato**:
  - *Fast REST / Python (`calendar_tool.py` + Sidecar `:3055`)*: esecuzione in-process sub-secondo per consultazioni immediate dell'agenda odierna (`GET /calendar/today`), verifica stato (`GET /calendar/status`) e creazione rapida di impegni (`POST /calendar/events`).
  - *CLI Ufficiale Google Antigravity (`gcalendar`)*: per calcoli complessi di disponibilità (`gcalendar readonly conflicts`), finestre libere (`next-free`), orari di lavoro (`working-hours`) e gestione inviti (`rsvp`).
- **Gestione Token a Vita & Zero Duplicazioni**:
  - Entrambi i binari condividono lo stesso identico file di credenziali offline permanente:  
    `~/.gemini/antigravity/plugin_data/gcalendar/token.json` (`access_type=offline`, `prompt=consent`).
  - Eliminato ogni rischio di token revocati a 7 giorni o conflitti tra CLI e script.
- **Blindature Anti-Errore**:
  - Fuso orario esplicito `Europe/Rome` in formato ISO 8601 / RFC 3339 (`+01:00` solare, `+02:00` legale) per azzerare gli slittamenti di orario su Calendar.
  - Parametro di sicurezza `--send-updates none` per non inviare inviti email accidentali ai partecipanti.
- **Applicazione Specialistica: `PROC-001` (Calendario Lezioni Chitarra)**:
  - Interroga Google Calendar e le festività nazionali, applica regole complesse di business (fasce orarie lavorative di Andrea, cap automatico a 50 minuti per eventi con prefisso `Lez`, limite massimo di 6 lezioni giornaliere, 0 minuti di pausa tra lezioni, gestione eventi All-Day e progetti paralleli `Musica *`).
  - Produce un report a 2 sezioni: Sezione 1 pronta per copia-incolla WhatsApp per gli allievi (tra 3 backtick, pulita e priva di note interne) e Sezione 2 con note interne complete e avvisi trasparenti.

---

## 4. 📐 FRAMEWORK DI GOVERNANCE, STANDARD "PROCEDURE/" & OTTIMIZZAZIONE DEL CONTESTO

Una delle innovazioni architetturali più rilevanti del progetto risiede nel **Framework di Governance delle Istruzioni**, progettato per scongiurare la saturazione della finestra di contesto dell'agente e garantire determinismo assoluto.

```mermaid
graph TD
    subgraph GOVERNANCE ["📐 ARCHITETTURA PROMEMORIA A 3 LIVELLI"]
        L1["🚨 LIVELLO 1: CRITICI GLOBALI (AGENTS.md)<br/>• Letto all'avvio sessione<br/>• Regola SILENTE: Zero ripetizioni a vuoto<br/>• Notificato solo su evento critico bloccante"]
        L2["📌 LIVELLO 2: PROCEDURALI ON-DEMAND (PROCEDURA.md)<br/>• Letto SOLO all'attivazione del trigger di procedura<br/>• Regola SILENTE se nominale<br/>• Regola EVIDENZA ASSOLUTA: Banner > [!IMPORTANT] in cima se anomalia"]
        L3["📚 LIVELLO 3: ARCHIVIO NOTE & MEMO PASSIVI (MEMO.md)<br/>• 100% Passivo: MAI letto all'avvio o durante routine<br/>• Letto ed editato SOLO su esplicita richiesta utente"]
    end
```

### 4.1 Il Problema del Contesto Saturo nei Sistemi Multi-Agente
Nei sistemi complessi basati su LLM, inserire centinaia di regole operative, cheat sheet CLI e procedure nel file primario (`AGENTS.md`) comporta:
1. Spreco massiccio di token (migliaia di token consumati ad ogni singolo turno prima ancora che l'utente parli).
2. Degrado cognitivo del modello (dilatazione dei tempi di risposta e dimenticanza delle boundary rules).
3. Compattazioni precoci e distruttive della cronologia della conversazione.

### 4.2 Lo Standard Architetturale `Procedure/` (PROC-xxx)
Il framework isola ogni flusso operativo verticale all'interno della cartella dedicata `Procedure/<kebab-case-nome>/`:
- **Progressive Disclosure & Lazy-Loading**: Il file `AGENTS.md` contiene **esclusivamente un indice tabellare sintetico** delle procedure (Trigger di attivazione, Descrizione, Percorso). Nessun dettaglio esecutivo o parametro CLI viene caricato in memoria finché l'utente non formula una richiesta che fa scattare il trigger.
- **Autosufficienza Deterministica**: Lo script di procedura (in Python standard library) raccoglie internamente il 100% delle sorgenti informative (API Calendar, festività, file JSON di configurazione, fusi orari). L'agente ha il divieto di eseguire query manuali duplicate.
- **Completezza Nativa dell'Output**: Lo script emette direttamente il report finale pronto per l'utente (Sezione 1 per l'esterno + Sezione 2 note interne). È vietato scrivere micro-script usa-e-getta in `scratch/` per manipolare l'output.
- **Delega Diretta L1 ➔ Esecutore Rapido**: Per i task coperti da una procedura censita, l'agente principale L1 non avvia gerarchie complesse a 3 livelli, ma delega direttamente a un subagente rapido (`flash` o `inherit`) che esegue lo script e riporta l'esito.

### 4.3 L'Architettura dei Promemoria e Note a 3 Livelli
1. **Livello 1 — Promemoria Critici di Sessione Globale (`AGENTS.md`)**:
   - Conserva esclusivamente pochissimi avvisi critici con impatto trasversale sull'intero workspace (es. cambi imminenti di credenziali, scadenze bloccanti).
   - **Regola SILENTE**: L'agente li memorizza all'avvio ma **ha il divieto tassativo di ripeterli a vuoto all'utente**. Vengono notificati solo se scatta la condizione esatta.
2. **Livello 2 — Promemoria Procedurali On-Demand (`Procedure/<nome>/PROCEDURA.md`)**:
   - Caricati esclusivamente al momento dell'attivazione della specifica procedura.
   - Se la condizione non si verifica, restano silenti.
   - **Regola di EVIDENZA ASSOLUTA**: Se si manifesta un'anomalia (es. allievi saturi, festività rilevata, disallineamento token), l'agente **deve posizionare in cima assoluta alla risposta** il banner standard:
     `> [!IMPORTANT] ### 🚨 PROMEMORIA ATTIVO: [TITOLO AVVISO]`.
3. **Livello 3 — Archivio Note & Memo Passivi (`MEMO.md`)**:
   - Situato alla radice del workspace, funge da registro permanente delle preferenze personali, convenzioni clienti e schede allievi.
   - **100% Passivo**: Ha il divieto assoluto di essere letto all'avvio sessione o durante le routine standard. Viene aperto e consultato **solo ed esclusivamente su domanda esplicita dell'utente** (*"ricordami che...", "cosa ho segnato per l'allievo X?"*).

### 4.4 Il Registro dei Casi del Manutentore (`Manutentore/`)
Per garantire la continua evoluzione dell'ecosistema, la cartella `Manutentore/` ospita un registro cronologico strutturato (`INDICE.md` e dossier `CASO-YYYYMMDD-XX-titolo/CASO.md`) in cui gli agenti registrano:
- Rilevamento di compiti ripetitivi svolti dall'utente candidabili a diventare nuove procedure standard (`Procedure/`).
- Segnalazione di bottleneck architetturali, anomalie prestazionali o chiamate a vuoto.
- Tracciamento delle modifiche di sistema prima del loro consolidamento.

---

## 5. 🌐 ADATTAMENTO MULTI-AMBIENTE & CROSS-PLATFORM (WINDOWS VS LINUX HEADLESS)

Il progetto è nativamente predisposto per operare sia sul **Desktop Locale Windows dell'utente** sia all'interno di **Sandbox Linux VM Remote** (ambienti cloud headless containerizzati con home `/home/antigravity`).

```mermaid
flowchart TD
    subgraph SORGENTI ["☁️ SORGENTI LIVE"]
        G_DRIVE["Google Drive Live<br/>(AGENTS.md Globale Live)"]
        LOCAL_REPO["Root Workspace Locale<br/>(AGENTS.md Progetto Locale)"]
    end

    subgraph ENGINE ["⚙️ PROCEDURA PROC-002 (sincronizza_regole.py)"]
        PARSE["Parser & Normalizzatore AST<br/>• Traduzione Path: C:\\... ➔ /home/antigravity/...<br/>• Traduzione Shell: PowerShell ➔ Bash<br/>• Rimozione logiche desktop Windows GUI (AHK/Docking)<br/>• Regola Zero File Reads per Linux"]
        BUILD["Sanitizzazione YAML Frontmatter<br/>(Separatori === e Indentazione Protetta)"]
    end

    subgraph INJECTION ["🚀 SYSTEM PROMPT (TURNO 0)"]
        SKILL_G["System Skill: global-agent-rules<br/>(Iniezione Blocco <skills>)"]
        SKILL_P["System Skill: project-agent-rules<br/>(Iniezione Blocco <skills>)"]
    end

    G_DRIVE --> PARSE
    LOCAL_REPO --> PARSE
    PARSE --> BUILD
    BUILD -->|save_skill overwrite=True| SKILL_G
    BUILD -->|save_skill overwrite=True| SKILL_P
```

### 5.1 La Sfida dell'Ambiente Linux Headless
In una sandbox Linux remota:
- Non sono presenti server grafici, desktop Windows, scorciatoie AHK né i demoni GUI (`open_doc.py`).
- I file `AGENTS.md` e `GEMINI.md` su disco **non vengono iniettati automaticamente** nel prompt dell'agente a Turno 0. Leggerli manualmente ad ogni turno comporterebbe latenza e spreco di chiamate tool.

### 5.2 La Procedura `PROC-002` e l'Iniezione a Turno 0 via System Skills
La procedura [`Procedure/sincronizzazione-regole-globali/`](./Procedure/sincronizzazione-regole-globali/PROCEDURA.md) risolve brillantemente la sincronizzazione:
1. **Download e Adattamento Semantico (`sincronizza_regole.py`)**:
   - Scarica la versione più recente di `AGENTS.md` globale dalla cartella condivisa Google Drive e legge l'`AGENTS.md` di progetto locale.
   - Converte automaticamente percorsi Windows (`C:\...`) nei corrispondenti percorsi POSIX (`/home/antigravity/...`).
   - Converte cmdlet PowerShell in comandi compatibili `/bin/bash` (`pkill`, `ps aux`).
   - Rimuove le logiche desktop locali (AutoHotkey, docking finestre, Task Scheduler) preservando la totalità della governance di business (`Procedure/`, *Bozze Sicure*, Calendar).
2. **Generazione e Registrazione delle System Skills**:
   - I documenti convertiti vengono formattati nel campo `description` di due System Skills dedicate: `global-agent-rules` e `project-agent-rules`.
   - Tramite il tool nativo `save_skill(overwrite=True)`, le skill vengono registrate nell'harness Antigravity.
   - **Vantaggio Straordinario**: Il campo `description` delle skill registrate viene **iniettato nativamente e integralmente nel blocco `<skills>` del System Prompt a Turno 0**, rendendo le regole attive per qualsiasi subagente a **zero chiamate tool e zero token sprecati in letture di file**.
3. **Trigger Automatico Post-Pull**: In ambiente remoto Linux, ogni qualvolta l'utente o l'agente esegue un comando `git pull` o `pull`, il sistema attiva automaticamente `PROC-002`, garantendo che qualsiasi modifica scaricata dal repository entri immediatamente in vigore nel runtime.

---

## 6. 🧪 REGISTRO SPERIMENTALE, SCELTE ARCHITETTURALI CHIAVE & PATTERN SALVAVITA

Lo stato attuale del progetto è il frutto di rigorose validazioni empiriche sul campo. Gli esperimenti falliti hanno consentito di eliminare vicoli ciechi e consolidare pattern stabili.

### 6.1 Matrice degli Esperimenti: Fallimenti vs Soluzioni Vincenti

| Settore | Esperimento Fallito | Perché è Stato Abbandonato | Soluzione Vincente Adottata |
| :--- | :--- | :--- | :--- |
| **Editing Google Docs** | Pilotaggio GUI web tramite Browser Subagent (Visione, clicker e screenshot). | • Latenza enorme (decine di secondi a modifica).<br/>• Fragilità del DOM Docs (canvas rendering, iframe nascosti, popup Gemini).<br/>• Consumo vertiginoso di token per screenshot continui. | **Bando totale automazione GUI**.<br/>Adozione CLI ufficiale `/gdocs` (3-way merge Markdown) e Webview Cloud Suite integrata in `:3016` collegata via REST API v1. |
| **Visualizzazione Standalone Word** | Utilizzo di schemi URL personalizzati `sidecar://docx_preview/` nei messaggi di chat. | • Sanitizzazione DOMPurify nei parser React della chat.<br/>• Blocco policy `UNCONFIRMED_ALLOWED_SCHEMES` in Electron (`dist/externalUrl.js`).<br/>• Il link risultava inerte e non cliccabile. | **Bando assoluto di `sidecar://`**.<br/>Utilizzo esclusivo di link HTTP standard verso `:3016` (`http://127.0.0.1:3016/?file=...`) perfettamente gestiti dall'Auxiliary Pane. |
| **Demoni di Background** | Avvio diretto di `node.exe` tramite Windows Task Scheduler nella sessione utente. | `node.exe` appartiene al subsystem CONSOLE di Windows: compariva una sgradevole finestra di prompt comandi nera sul desktop. | **Architettura Zero-Window**:<br/>Esecuzione tramite `wscript.exe` (subsystem WINDOWS_GUI) e runner `launch_hidden.vbs` con flag `SW_HIDE` (`0`). |
| **Autenticazione OAuth CLI Sheets/Docs** | Subagente in attesa sincrona con comandi bloccanti (`gsheets auth login`). | L'interfaccia dell'harness considerava il turno in corso (`running`), **bloccando l'emissione del suono e della notifica desktop all'utente**. | **Protocollo Detached OAuth (Idle & Wakeup)**:<br/>Avvio processo OS disaccoppiato, subagente in `idle` (notifica desktop sbloccata), wakeup tramite `send_message`. |
| **Durata Token Google APIs** | Esecuzione con progetto GCP in stato *"Testing"*. | Google revoca i refresh token dopo soli 7 giorni, costringendo l'utente a re-autenticarsi continuamente con `invalid_grant`. | **Switch obbligatorio a "In produzione" (Publish App)** nel playbook GCP: il `refresh_token` diventa **permanente a vita**. |
| **Integrità File Documentali** | Salvataggio diretto del buffer serializzato dal frontend web. | Se la richiesta di salvataggio partiva durante un caricamento parziale o disconnessione, il file `.docx`/`.xlsx` veniva azzerato a 0 byte. | **Blocco Salva-Vita Anti-Svuotamento** integrato nei motori Python: rifiuto tassativo della scrittura se gli elementi estratti sono pari a 0. |

### 6.2 I 3 Pattern Salvavita dell'Infrastruttura
1. **Blocco Salva-Vita Anti-Svuotamento (Zero-Byte Protection)**:
   Presente in `universal_docx_engine.py`, `universal_xlsx_engine.py`, `universal_pdf_engine.py` e `gcloud_sync_engine.py`. Prima di toccare il file binario o invocare le API di aggiornamento, l'engine conta i blocchi semantici. Se il payload è vuoto, solleva un'eccezione critica e preserva intatta la copia precedente.
2. **Protocollo "Detached OAuth: Idle & Wakeup via send_message"**:
   Consente di gestire flussi di autenticazione interattivi senza bloccare la macchina a stati dell'harness. Il subagente lancia il processo di sistema distaccato, trasmette l'URL all'Orchestratore e si sospende in `idle`. L'harness emette regolarmente il feedback sonoro; l'utente autorizza nel suo browser preferito (senza DevTools forzati); una volta confermato, l'Orchestratore risveglia il subagente con `send_message`, preservando il 100% delle variabili in memoria.
3. **Isolamento Crittografico dei File di Credenziali**:
   Rigoroso divieto di cross-copying tra token. `gmail_token.json`, `token.json` (Docs), `email_accounts.json` e `plugin_data/gcalendar/token.json` operano in perimetri crittografici isolati, azzerando le violazioni di scope (`403 Forbidden`).

---

## 7. ⚠️ ANALISI CRITICA: LIMITI ATTUALI, ATTRITI E DEBITO TECNICO

Nonostante l'elevata efficienza raggiunta, un audit ingegneristico approfondito evidenzia aree di complessità e attriti che richiedono attenzione evolutiva:

### 7.1 Frammentazione dei Demoni di Rete e Porte Locali
Attualmente il sistema richiede l'esecuzione e il presidio di **tre porte di rete distinte**, oltre a quelle effimere di autenticazione:
- Porta `3016`: demone Unified Document Suite locale (Word, Excel, PDF).
- Porta `3017` (deprecata/unificata): demone Google Workspace Cloud Suite assorbito direttamente in `:3016`.
- Porta `3055`: demone Sidecar FastAPI (router REST, eventi Calendar, SSE selezioni).
- Porta `8085` (effimera): listener di callback per i flussi OAuth PKCE locali.

*Impatto*: Sebbene i task pianificati Zero-Window funzionino stabilmente, la gestione di porte multiple aumenta il rischio di collisioni (`EADDRINUSE`) in ambienti con altri dev server attivi e complica il monitoraggio dell'infrastruttura.

### 7.2 Dipendenza da AutoHotkey e Risoluzione Monitor per la Modalità IDE
Il meccanismo di incastonatura millimetrica (`open_doc.py` + `open_doc_window.ahk`):
- È strettamente dipendente dal sistema operativo Windows e dalle API grafiche GDI (`BitBlt`).
- È sensibile a fattori esterni come il fattore di scala DPI dello schermo (125%, 150%), configurazioni multi-monitor complesse con risoluzioni disallineate o temi grafici personalizzati dell'IDE che alterano i pixel dei divisori.
- Richiede la presenza di AutoHotkey installato sulla macchina host.

### 7.3 Stack Tecnologico Eterogeneo (Multi-Language Complexity)
Il repository combina una pluralità di linguaggi e runtime:
- **Node.js**: per i server Express e i broker SSE (`server.mjs`).
- **Python**: per FastAPI (`docs_sidecar.py`), i motori di parsing (`python-docx`, `openpyxl`, `pymupdf`, `BeautifulSoup4`) e i tool CLI (`gmail_tool.py`, `calendar_tool.py`).
- **AutoHotkey (v1/v2)**: per il window management e la clipboard monitoring.
- **VBScript & Batch**: per i wrapper Zero-Window di Task Scheduler.
- **PowerShell / Bash**: per l'automazione di sistema e i bridge cross-platform.

*Impatto*: Aumenta la superficie di manutenzione per i nuovi sviluppatori o agenti manutentori, richiedendo competenze trasversali tra ecosistemi differenti.

### 7.4 Sincronizzazione dello Stato tra Ambienti Eterogenei
Mentre le regole e le configurazioni vengono sincronizzate tramite Google Drive (`PROC-002`), i file di token crittografici rimangono isolati localmente. La configurazione di un nuovo ambiente (da locale a remoto) richiede passaggi di bootstrap (anche se agevolati dal playbook automatizzato) che non consentono ancora un deployment "zero-touch" istantaneo al 100%.

---

## 8. 🚀 PROBABILE DIREZIONE FUTURA E SCENARI EVOLUTIVI (ROADMAP PER L'AI ANALYST)

Questo capitolo traccia le direttrici strategiche e le ipotesi di refactoring architetturale per guidare la prossima generazione della piattaforma:

```mermaid
graph LR
    subgraph EVOLUZIONE ["🚀 ROADMAP STRATEGICA DI EVOLUZIONE"]
        E1["1. Gateway Unificato di Back-Office<br/>(Super-Sidecar su Singola Porta)"]
        E2["2. Agenti Autonomi Proattivi<br/>(Event-Driven Background Workers)"]
        E3["3. Protocollo Open Document Coworking<br/>(ODCP Standard Inter-Agent)"]
        E4["4. Integrazione CRM / ERP Enterprise<br/>(Zucchetti, SAP, FatturaPA, SDI)"]
        E5["5. Audit Trail Immutabile & Privacy Vault<br/>(Time Machine Rollback & Zero-PII)"]
    end
```

### 8.1 1. Gateway Unificato di Back-Office (Single Super-Daemon)
- **Obiettivo**: Consolidare i servizi rimanenti (`:3016` e `:3055`, dopo l'assorbimento già avvenuto di `:3017` in `:3016`) in un **unico micro-servizio unificato** (sviluppato in un unico runtime compatto, ad es. un binario nativo Go/Rust o un servizio Node/FastAPI ibrido) attivo su una singola porta standard (es. `3016` o dinamica).
- **Routing Interno Modulare**:
  - `/office/word/*` $\rightarrow$ Webview A4 e motore OOXML.
  - `/office/excel/*` $\rightarrow$ Griglia di calcolo e formule.
  - `/office/pdf/*` $\rightarrow$ PDF Studio e AcroForms.
  - `/cloud/gdocs/*` e `/cloud/gsheets/*` $\rightarrow$ Sincronizzatori Google Workspace.
  - `/api/calendar/*`, `/api/email/*` $\rightarrow$ Router di comunicazione e agenda.
  - `/events` $\rightarrow$ Broker SSE centralizzato per tutti i client.
- **Benefici**: Riduzione drastica dell'impronta di memoria, eliminazione delle collisioni di porte e gestione di un unico task di background Zero-Window.

### 8.2 2. Evoluzione verso Agenti Autonomi di Back-Office Proattivi (Event-Driven)
- **Dall'Assistente Reattivo all'Impiegato Virtuale Proattivo**:
  - Attualmente l'agente agisce prevalentemente su trigger dell'utente (o cron programmati con `/automation`).
  - L'evoluzione naturale prevede l'adozione di un'architettura **completamente basata su eventi (Event-Driven Background Workers)**:
    * *Inbound Email Watcher*: Webhook o polling silenzioso che analizza la posta in arrivo. Quando riceve una richiesta contrattuale o un messaggio allievi, estrae i dati, controlla l'agenda e predispone autonomamente la bozza di risposta e l'aggiornamento del file Excel prima ancora che l'utente apra il PC.
    * *Calendar Pre-Flight*: 15 minuti prima di ogni riunione o lezione, l'agente genera automaticamente il foglio briefing con lo storico dell'interlocutore e lo posiziona nella scheda Artifacts.

### 8.3 3. Formalizzazione dell'Open Document Coworking Protocol (ODCP)
- **Obiettivo**: Distillare l'innovazione sviluppata in questo progetto (la combinazione di Live SSE Hot-Reload, Webview A4/Grid inlined e motori di clonazione semantica OpenXML con blocco salvavita) in uno **standard architetturale riutilizzabile**.
- Creazione di un package o sidecar universale (`open-document-coworking`) agnostico rispetto all'harness, in grado di funzionare non solo con Antigravity, ma anche con altri ambienti di sviluppo assistiti da AI (Cursor, Claude Code, Windsurf, agenti aziendali personalizzati).

### 8.4 4. Integrazione con Sistemi Gestionali, CRM ed ERP Enterprise
- **Espansione del Perimetro di Business**:
  - Estendere il modulo Excel e PDF verso connettori standard per:
    * Sistemi di fatturazione elettronica (tracciati XML FatturaPA / SDI).
    * Gestionali contabili diffusi (Zucchetti, TeamSystem, SAP).
    * CRM cloud (HubSpot, Salesforce) per la sincronizzazione bidirezionale tra verbali di riunione Word, anagrafiche e scadenze.

### 8.5 5. Audit Trail Immutabile & Privacy Vault GDPR Enterprise
- **Tracciabilità e Sicurezza Formale**:
  - Integrazione di un registro di audit crittografico locale che traccia ogni singola mutazione applicata dall'AI su qualsiasi documento o casella email con timestamp e snapshot visuale.
  - Meccanismo di **Rollback Istantaneo ("Time Machine")**: possibilità per l'utente di ripristinare il documento a qualsiasi stato precedente con un clic.
  - **Privacy Vault On-The-Fly**: estensione del motore di redazione di PDF Studio a un middleware trasparente che anonimizza automaticamente i dati PII (Personally Identifiable Information) prima di trasmettere estratti di documenti o email ai modelli linguistici nel cloud.

---

## 9. 📊 SCHEDA SINOTTICA RIASSUNTIVA DEL SISTEMA

| Componente / Modulo | Tecnologie Chiave | Protocolli & Standard | Ruolo Operativo |
| :--- | :--- | :--- | :--- |
| **Unified Word Suite** | Python (`python-docx`, `lxml`), JS (`docx-preview`, `jszip`), Node.js | OpenXML OOXML, HTML5, SSE (`/api/events`) | Editing A4 a quattro mani, Deep XML Cloning, Live Hot-Reload, Blocco Salvavita. |
| **Unified Excel Suite** | Python (`openpyxl`), HTML5 Fluent UI, Node.js | Formati `.xlsx`, `.csv`, SSE | Griglia interattiva, barra formula `fx`, ricalcolo client-side, resize libero colonne. |
| **Universal PDF Studio** | Python (`PyMuPDF` / `fitz`), SVG Overlay, Node.js | PDF 1.7, AcroForms, SVG, Base64 | Modifica testi in-place, compilazione moduli, timbri aziendali, redazione oscurata GDPR. |
| **Google Workspace Suite** | Node.js, Python (`google-api-python-client`), CLI `/gdocs`, `/gsheets` | Google Docs API v1, Sheets API v4, Drive API v3 | Coworking Cloud A4/Grid integrato su porta `:3016`, sincronizzazione bidirezionale con `Ctrl+S`. |
| **Email Coworking Hub** | Python (`email_tool.py`, `gmail_tool.py`), BeautifulSoup4 | RFC 3501 (IMAP SSL 993), RFC 5321 (SMTP SSL 465), Gmail API | Gestione multi-account (Gmail Workspace + Netsons/Aruba), Principio "Bozze Sicure" di default. |
| **Calendar Coworking Hub** | Python (`calendar_tool.py`), CLI `/gcalendar` | Google Calendar API v3, RFC 3339 | Agenda sub-secondo Fast REST (:3055), calcolo disponibilità, procedura lezioni musica. |
| **Sidecar & Bridge** | FastAPI / Python (`docs_sidecar.py`), AutoHotkey v2 | REST HTTP, Server-Sent Events, GDI BitBlt | Docking millimetrico, cattura selezioni mouse trasparente, iniezione prompt Lexical. |
| **Governance Procedure** | Python 3 stdlib, Markdown, JSON | Standard `Procedure/` (PROC-xxx), Lazy-Loading | Esecuzione deterministica flussi verticali, separazione note interne/esterne, promemoria a 3 livelli. |
| **Cross-Platform Sync** | Python (`sincronizza_regole.py`), System Skills | YAML Frontmatter, POSIX/Windows normalization | Adattamento automatico da Drive per Sandbox Linux VM, iniezione System Prompt a Turno 0. |

---

> 📝 **Conclusione dell'Analisi**:  
> Il progetto "Back-Office Agents Suite" (ex "Esperimenti Docs") non è un mero insieme di script di utilità, ma rappresenta un'**architettura matura e pionieristica di Coworking Uomo-Macchina**. Risolvendo le criticità storiche della cooperazione con gli LLM (perdita di formattazione, latenza da automazione GUI, allucinazioni da invio e saturazione del contesto), il sistema costituisce una solida base per la transizione verso un vero **Impiegato Autonomo di Back-Office Enterprise**.
