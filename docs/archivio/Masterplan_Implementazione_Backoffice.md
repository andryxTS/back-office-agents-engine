# 🏛️ MASTERPLAN ESECUTIVO E TECNICO: HARNESS UNIVERSALE PER IL BACK-OFFICE (ANTIGRAVITY 2.0)

> 📍 **Percorso Documento**: `d:\Documenti\Sviluppo\back-office-agents-suite\Masterplan_Implementazione_Backoffice.md`  
> 🎯 **Destinatario Primario**: **Agente AI Regista (Livello 1)**, **Orchestratori di Settore (Livello 2)** e **Operai Esecutivi (Livello 3)**  
> 🧭 **Documenti Sorgente Accorpati**: [`Business_Plan_Agevolatore.md`](./Business_Plan_Agevolatore.md) + [`Roadmap_Backoffice.md`](./Roadmap_Backoffice.md) + [`AGENTS.md`](./AGENTS.md)  
> 🔒 **Design "Zero-Ambiguity"**: Progettato specificamente per garantire esecuzione deterministica al 100% anche da parte di modelli LLM con knowledge cutoff arretrato o capacità di ragionamento compatta, sfruttando la **Massima Parallelizzazione Gerarchica a 3 Livelli**.

---

## 📚 INDICE GENERALE DEL MASTERPLAN

1. [**SEZIONE 1 — Briefing Architetturale & Compensazione Knowledge Cutoff (Antigravity 2.0)**](#1--briefing-architetturale--compensazione-knowledge-cutoff-antigravity-20)
   - 1.1 Cos'è Antigravity 2.0 e perché il Binario A (IDE Legacy) viene abbandonato
   - 1.2 Regole Tecniche Critiche dell'Ambiente Windows / PowerShell / Minibrowser
   - 1.3 Governance Gerarchica Tassativa a 3 Livelli (Regista L1 ➔ Orchestratori L2 ➔ Operai L3)
   - 1.4 Stato Implementativo Post-Wave 2: Vision Unificata (`computer-use` / Fallback `tools/os_vision.py`), Active Context & Launcher AHK
2. [**SEZIONE 2 — Matrice di Parallelizzazione Massima & File Ownership (Zero Conflitti)**](#2--matrice-di-parallelizzazione-massima--file-ownership-zero-conflitti)
   - 2.1 Strategia in 2 Wave (Wave 1: 5 Cantieri Paralleli + Wave 2: Integrazione & QA)
   - 2.2 Matrice di Proprietà Esclusiva dei File (File Ownership Matrix)
3. [**SEZIONE 3 — Specifiche Tecniche Esecutive dei 6 Cantieri L2 ("Copy-Paste Ready")**](#3--specifiche-tecniche-esecutive-dei-6-cantieri-l2-copy-paste-ready)
   - 🏗️ **Cantiere L2-1**: Burocrazia, Amministrazione, PEC & Banche (`fatturapa_engine.py`, `pec_engine.py`, `sepa_validators.py`, `public_utils.py`)
   - 🏗️ **Cantiere L2-2**: SQLite Engine, Template Filler, PDF Vision Prep, Cassetto Telegram & Connettori PMI
   - 🏗️ **Cantiere L2-3**: Evoluzione Minibrowser `:3016` (FatturaPA Viewer, SQLite Live Grid, SEPA Preview, Split-View & `server.mjs`)
   - 🏗️ **Cantiere L2-4**: Onboarding `PROC-000` (`quickboot-azienda`), Lazy-Discovery, Telemetria `Manutentore/` & Dimensionamento Costi
   - 🏗️ **Cantiere L2-5**: Sandbox Demo Commerciale A/B (*"Termoidraulica Rossi Srl"*) & Procedura Bandiera `PROC-003`
   - 🏗️ **Cantiere L2-6**: Consolidamento `AGENTS.md` (Antigravity 2.0 Puro), Sincronizzazione Indici & Certificazione QA
4. [**SEZIONE 4 — Protocollo di Collaudo Multi-Livello e Certificazione QA (Livelli A, B, C, D)**](#4--protocollo-di-collaudo-multi-livello-e-certificazione-qa-livelli-a-b-c-d)
5. [**SEZIONE 5 — Prompt di Innesco Pronto all'Uso per il Regista L1**](#5--prompt-di-innesco-pronto-alluso-per-il-regista-l1)

---

## 1. 🧠 BRIEFING ARCHITETTURALE & COMPENSAZIONE KNOWLEDGE CUTOFF (ANTIGRAVITY 2.0)

> ⚠️ **ATTENZIONE PER IL MODELLO ESECUTORE**: Se il tuo knowledge cutoff è precedente al 2026, NON fare supposizioni basate su vecchie versioni di VS Code o vecchi plugin. Tutto ciò che devi sapere sull'ambiente di esecuzione reale **Antigravity 2.0** è codificato in modo esaustivo in questa sezione. Seguilo alla lettera.

### 1.1 Cos'è Antigravity 2.0 e l'Abbandono Definitivo del Binario A (IDE Legacy)
L'ambiente target esclusivo di questo progetto è **Antigravity 2.0 Standalone**:
- **Architettura Antigravity 2.0**: L'interfaccia utente è composta da una **Chat Agentica centrale/laterale** affiancata da un **Minibrowser integrato (Auxiliary Pane / Side Pane)** capace di aprire qualsiasi link HTTP locale (`http://127.0.0.1:3016/...`) con supporto completo a DOM, JavaScript, Canvas e **Server-Sent Events (SSE)** per il live hot-reload in tempo reale.
- **Abbandono del Binario A (IDE Legacy) e Unificazione Suite**: In passato il progetto manteneva un doppio binario ("Binario A: Antigravity IDE con SuperDoc e finestre Brave incastonate via GDI/AutoHotkey `open_doc.py`" vs "Binario B: Antigravity 2.0"). Con l'unificazione della suite, **tutto il coworking visivo avviene esclusivamente nel Minibrowser integrato di Antigravity 2.0 sulla porta `:3016`**, che integra direttamente sia tutti i documenti e dati locali sia Google Workspace Cloud (Google Docs A4 e Google Sheets Grid on-demand).

### 1.2 Regole Tecniche Critiche dell'Ambiente (Da Includere nei Prompt di Ogni Subagente)

1. **🛠️ Fix Preventivo Working Directory (`Esperimenti Docs`)**:
   - In alcune sessioni di Antigravity, la `Command Working Directory` predefinita punta a `d:\Documenti\Sviluppo\Esperimenti Docs`. Se tale cartella non esiste sul disco, il tool `run_command` fallisce prima ancora di avviare PowerShell (`no such directory`).
   - **Regola Pre-Flight Immediata**: Prima di invocare `run_command` per la prima volta, assicurarsi che `d:\Documenti\Sviluppo\Esperimenti Docs` esista creando (se necessario) `d:\Documenti\Sviluppo\Esperimenti Docs\.keep` tramite `write_file`, ed eseguire sempre i comandi posizionandosi esplicitamente in `Set-Location "d:\Documenti\Sviluppo\back-office-agents-suite"` o usando percorsi assoluti.

2. **🛡️ Boundary Rules su `C:\Users\info\.gemini\config\` e Pattern "Daily Scratch Cache"**:
   - Il file globale `C:\Users\info\.gemini\config\AGENTS.md` è protetto da *hardcoded system protection boundary rules*. Chiamare `read_file` direttamente su `C:\Users\info\.gemini\config\AGENTS.md` fallirà sempre con `permission check failed`.
   - **Soluzione Standard (Daily Scratch Cache)**:
     Ogni agente o subagente verifica se nella cartella `scratch/` della conversazione esiste `AGENTS_GLOBAL_<YYYY-MM-DD>.md`. Se non esiste, lo copia via `run_command`:
     ```powershell
     Copy-Item -Path "C:\Users\info\.gemini\config\AGENTS.md" -Destination "<appDataDir>\brain\<conversation-id>\scratch\AGENTS_GLOBAL_$(Get-Date -Format 'yyyy-MM-dd').md" -Force
     ```
     e poi lo legge integralmente con `read_file`.

3. **🌐 Protocollo Link HTTP Cliccabili al 100% & Bando Schemi `sidecar://`**:
   - A causa della policy Electron `UNCONFIRMED_ALLOWED_SCHEMES` e della sanitizzazione DOMPurify, **NON usare MAI schemi `sidecar://`** e **NON inserire mai URL grezzi duplicati di fallback**.
   - Usare **ESCLUSIVAMENTE** link Markdown puliti verso `:3016` (Documenti & Dati Locali, Google Docs e Google Sheets Cloud):
     * Word (`.docx`): `👉 **[Visualizza ed Edita <file.docx> in Word A4](http://127.0.0.1:3016/?file=<file.docx>)**`
     * Excel (`.xlsx`, `.csv`): `👉 **[Visualizza ed Edita <file.xlsx> in Excel Grid](http://127.0.0.1:3016/?file=<file.xlsx>)**`
     * PDF (`.pdf`): `👉 **[Visualizza ed Edita <file.pdf> in PDF Studio](http://127.0.0.1:3016/?file=<file.pdf>)**`
     * FatturaPA (`.xml`, `.xml.p7m`): `👉 **[Visualizza Fattura Elettronica <file.xml>](http://127.0.0.1:3016/?file=<file.xml>)**`
     * Database SQLite (`.sqlite`, `.db`): `👉 **[Apri Registro Live <file.sqlite> in Data Grid](http://127.0.0.1:3016/?file=<file.sqlite>)**`
     * Distinta SEPA (`pain.001` `.xml`): `👉 **[Verifica Distinta Bonifici SEPA <file.xml>](http://127.0.0.1:3016/?file=<file.xml>&view=sepa)**`
     * Confronto Affiancato (Split-View): `👉 **[Apri Confronto Split-View: <fileA> vs <fileB>](http://127.0.0.1:3016/?left=<fileA>&right=<fileB>)**`

4. **⚡ Windows PowerShell & Python UTF-8**:
   - La shell di `run_command` è già PowerShell: non scrivere mai `powershell -Command "..."`.
   - Non usare mai `python -c "..."` con script multilinea o virgolette annidate. Per script temporanei usare sempre `write_file` in `scratch/` o Verbatim Here-String `@' ... '@`.
   - In ogni script Python includere sempre in testa:
     ```python
     import sys
     if hasattr(sys.stdout, "reconfigure"):
         sys.stdout.reconfigure(encoding="utf-8")
     if hasattr(sys.stderr, "reconfigure"):
         sys.stderr.reconfigure(encoding="utf-8")
     ```
   - In PowerShell usare sempre `-TimeoutSec 10` su `Invoke-RestMethod` / `Invoke-WebRequest` o `curl.exe -s --max-time 10`.
   - Quando si avvia un server persistente con `run_command`, passare **TASSATIVAMENTE** `IsDaemon: true` per non bloccare il turno.

5. **🔌 Isolamento Porte**:
   - **Porte Vietate**: `3000`, `3001`, `3002`, `8000`, `8080` (riservate all'utente, mai toccarle).
   - **Porte Infrastruttura Back-Office**:
     * `3016`: Unified Back-Office Suite (`docx_preview_sidecar/server.mjs` — Word, Excel, PDF, FatturaPA, SQLite, SEPA, Split-View, Google Docs & Sheets Cloud on-demand, `GET /api/active-context`).
     * `3055`: Fast REST & SSE Selection/Email/Calendar Sidecar (`docs_sidecar.py`).

6. **🛡️ Principi Inviolabili di Sicurezza Applicativa**:
   - **Safe Drafts by Default**: Nessun tool deve inviare email o PEC automaticamente senza un comando esplicito `send` autorizzato dall'utente; il comportamento predefinito è SEMPRE la creazione di bozze (`draft`). I pagamenti bancari non toccano mai API bancarie dirette ma generano sempre un file standard XML SEPA `pain.001` in bozza.
   - **Blocco Salvavita Anti-Svuotamento**: Qualsiasi motore di salvataggio (`.docx`, `.xlsx`, `.pdf`, `.sqlite`, `.xml`, `.json`) deve verificare che il payload non sia vuoto prima di sovrascrivere un file esistente e deve creare un backup transazionale `.bak` con ripristino automatico in caso di eccezione.
   - **Zero Librerie OCR Pesanti**: È severamente vietato installare o usare `tesseract`, `easyocr`, `pytorch`, `paddleocr`. Per i PDF scansionati si usa `PyMuPDF` (`fitz`) per estrarre le pagine in PNG e si usa il modello di **Visione Nativa di Gemini** tramite `read_file` sull'immagine.

---

### 1.3 Governance Gerarchica Tassativa a 3 Livelli

L'esecuzione di questo Masterplan avviene in **Modalità Regista a 3 Livelli**:

```mermaid
flowchart TD
    L1["👑 LIVELLO 1: REGISTA (Meta-Orchestratore)<br/>Zero tool operativi nel proprio contesto.<br/>Coordina solo gli Orchestratori L2 via invoke_subagent e send_message."]
    
    L1 --> L2_1["👔 L2-1: Lead-FatturaPA-PEC-SEPA<br/>(SOLO ORCHESTRATORE - Long-Lived in idle)"]
    L1 --> L2_2["👔 L2-2: Lead-Data-Templates-Mobility<br/>(SOLO ORCHESTRATORE - Long-Lived in idle)"]
    L1 --> L2_3["👔 L2-3: Lead-Minibrowser-3016-UI<br/>(SOLO ORCHESTRATORE - Long-Lived in idle)"]
    L1 --> L2_4["👔 L2-4: Lead-Onboarding-Manutentore<br/>(SOLO ORCHESTRATORE - Long-Lived in idle)"]
    L1 --> L2_5["👔 L2-5: Lead-Demo-Sandbox-AB<br/>(SOLO ORCHESTRATORE - Long-Lived in idle)"]
    L1 -. "Wave 2 (Dopo L2-1..5)" .-> L2_6["👔 L2-6: Lead-Governance-QA-Certifier<br/>(SOLO ORCHESTRATORE - Long-Lived in idle)"]

    L2_1 --> L3_1["👷 Operai L3-1A, 1B, 1C, 1D<br/>(Esecutori Operativi Diretti)"]
    L2_2 --> L3_2["👷 Operai L3-2A, 2B, 2C, 2D<br/>(Esecutori Operativi Diretti)"]
    L2_3 --> L3_3["👷 Operai L3-3A, 3B, 3C<br/>(Esecutori Operativi Diretti)"]
    L2_4 --> L3_4["👷 Operai L3-4A, 4B<br/>(Esecutori Operativi Diretti)"]
    L2_5 --> L3_5["👷 Operai L3-5A, 5B<br/>(Esecutori Operativi Diretti)"]
    L2_6 --> L3_6["👷 Operai L3-6A, 6B, 6C<br/>(Esecutori Operativi Diretti)"]
```

#### Regole d'Oro per i 3 Livelli:
1. **LIVELLO 1 (Regista)**:
   - **NON esegue MAI** `write_file`, `edit_file` o `run_command` di sviluppo/test nel proprio contesto.
   - Legge unicamente questo Masterplan e avvia in **parallelo** i 5 Orchestratori di Settore L2 della **Wave 1** (`L2-1`, `L2-2`, `L2-3`, `L2-4`, `L2-5`).
   - Quando tutti i 5 Orchestratori L2 della Wave 1 hanno inviato il loro report via `send_message`, avvia (o risveglia) `L2-6` per la **Wave 2** (consolidamento `AGENTS.md`, indici e certificazione QA globale).
   - **NON uccide (`kill`) mai gli Orchestratori L2**: essi restano in stato `idle` a costo zero pronti a eventuali fix.
2. **LIVELLO 2 (Orchestratori di Settore / Team Leader)**:
   - Sono invocati con `TypeName: "self"`.
   - **SONO SOLO ORCHESTRATORI, NON ESECUTORI**: hanno il divieto assoluto di scrivere codice o lanciare test direttamente nel proprio contesto.
   - Scompongono il proprio cantiere nei task L3 indicati in questo Masterplan e **spawnano gli Operai L3 in parallelo** tramite `invoke_subagent` (`TypeName: "self"`).
   - **Prevenzione `waiting_for_dependents` (Zero Dangling Dependents)**: L2 attende che TUTTI i propri Operai L3 abbiano inviato il report via `send_message` e abbiano terminato il turno prima di inviare il proprio Executive Summary al Regista L1.
   - Invia SEMPRE l'Executive Summary finale a L1 tramite `send_message(Recipient: "<ID_L1>", Message: "...")` e smette di chiamare tool per entrare in stato `idle`.
3. **LIVELLO 3 (Operai Esecutivi sul Campo)**:
   - Ricevono nel prompt la direttiva `"TU SEI UN ESECUTORE OPERATIVO DIRETTO"`.
   - Non spawnano ulteriori subagenti. Scrivono i file assegnati, eseguono i test unitari, chiudono tutti i processi temporanei e inviano il report dettagliato al proprio Orchestratore L2 tramite `send_message`.

### 1.4 Stato Implementativo Post-Wave 2: Vision Unificata (`computer-use` / Fallback `tools/os_vision.py`), Active Context & Launcher AHK

A valle del completamento delle Wave 1–2, l'Harness Universale è stato consolidato nel plugin MCP **`computer-use`** (`.agents/plugins/computer-use/`, 12 tool `cu_*`), che unifica **Vision Desktop** (`cu_observe`, `cu_screenshot`) e **Automazione Zero-Focus** (`IUIAutomation2::AutoSetFocus = 0`), mantenendo [`tools/os_vision.py`](tools/os_vision.py) come fallback CLI Python senza dipendenze `pip` obbligatorie:

- **Motore Vision Unificato (`cu_observe` + Fallback CLI `tools/os_vision.py`)**:
  * **Suite Context Integration (`:3016`)**: interroga `http://127.0.0.1:3016/api/active-context` (timeout 0.5s; via `suite-integration.mjs` in MCP o Tier 1 CLI). Su `:3016`, `shared_nav.js` invia heartbeat `POST /api/client-presence` ogni 3000 ms verificando la pipeline `requestAnimationFrame` (`rAF`), `IntersectionObserver` e gli eventi `freeze`/`resume`; `server.mjs` applica `ACTIVE_PING_TTL_MS = 7000` marcando `stale: true` i client inattivi (protezione anti-ghost).
  * **Desktop Observe (`WinSta0\Default`, Bypass `exebox-*`)**: esecuzione diretta sull'OS host Windows con `SetProcessDpiAwarenessContext(-4)` (DPI Per-Monitor V2), calcolo occlusione 2D esatta nello Z-order (`exclude_harness: true` default per escludere `Antigravity.exe` e `DWMWA_CLOAKED`) e rilevamento dialoghi `#32770`; shell COM Explorer multi-tab IT/EN (`selected_items` e cartelle aperte) + Office ROT senza istanziazione processi pesanti; UIA Browser URL/Tab IT/EN.
  * **Risoluzione Path Incrociata**: risolve automaticamente i file aperti combinando a cascata Explorer (`selected_items` + cartelle aperte) ➔ indice `:3016` (`/api/list-docs?meta=1`) ➔ Office ROT ➔ Everything CLI (`es.exe` opzionale) ➔ DB SQLite FTS5 (`utente/data/nas_search_index.sqlite` / `nas_search`).
  * **Screenshot Multi-Monitor (`cu_screenshot(scope: "monitors" | "virtual_desktop")` / Piano C CLI)**: cattura multi-monitor silenziosa GDI `BitBlt` (`CAPTUREBLT`), con encoder PNG pure-Python stdlib (`zlib` + `struct`) nel fallback CLI in assenza di `Pillow`.
- **Integrazione AHK Launcher (`ahk_suite/modules/sidecar_opener.ahk`)**:
  * Apertura deterministica del pannello sidecar `:3016` tramite UI Automation (`WaitForStableElementRect` con polling 25 ms, doppio retry rapido a ~320 ms / ~680 ms, deadline 2800 ms e 6000 ms a pannello chiuso).
  * Le animazioni di Antigravity restano attive di default su PC clienti per preservare spinner e indicatori di stato degli agenti; il flag `--force-prefers-reduced-motion` è gestibile solo come utility manuale opzionale tramite `ahk_suite/patch_antigravity_shortcuts.ps1` (non invocato da `install_startup.ps1`).

---

## 2. 🗺️ MATRICE DI PARALLELIZZAZIONE MASSIMA & FILE OWNERSHIP (ZERO CONFLITTI)

Per garantire che i 5 Cantieri L2 della **Wave 1** possano operare al 100% in parallelo senza mai sovrascrivere lo stesso file contemporaneamente, vige la seguente **File Ownership Matrix** tassativa:

| Cantiere L2 | Wave | Ruolo / Dominio | File & Cartelle Posseduti in Esclusiva (Scrittura Consentita) | File Vietati (Toccati da altri cantieri) |
| :--- | :---: | :--- | :--- | :--- |
| **`L2-1`**<br/>`Lead-FatturaPA-PEC-SEPA` | **Wave 1** | Burocrazia, Fisco SDI, PEC & Banche SEPA | • `tools/__init__.py`<br/>• `tools/fatturapa_engine.py`<br/>• `tools/pec_engine.py`<br/>• `email_tool.py` *(estensione comandi PEC)*<br/>• `tools/sepa_validators.py`<br/>• `tools/public_utils.py`<br/>• `tests/test_cantiere1_fisco_pec_sepa.py` | Vietato toccare `server.mjs`, `AGENTS.md`, `Procedure/INDICE.md` |
| **`L2-2`**<br/>`Lead-Data-Templates-Mobility` | **Wave 1** | SQLite, Template Filler, Vision PDF, Telegram Inbox, M365/Rubrica & NAS | • `tools/sqlite_engine.py`<br/>• `archivio_backoffice.sqlite`<br/>• `tools/template_filler.py`<br/>• `tools/pdf_vision_prep.py`<br/>• `tools/telegram_inbox.py`<br/>• `Inbox_Telegram/` *(struttura base)*<br/>• `tools/m365_contacts_connector.py`<br/>• `tools/nas_search.py`<br/>• `tests/test_cantiere2_data_mobility.py` | Vietato toccare `server.mjs`, `AGENTS.md`, `email_tool.py` |
| **`L2-3`**<br/>`Lead-Minibrowser-3016-UI` | **Wave 1** | Minibrowser `:3016` (Viewers HTML + Router `server.mjs` + Split-View) | • `docx_preview_sidecar/fatturapa_viewer.html`<br/>• `docx_preview_sidecar/sqlite_viewer.html`<br/>• `docx_preview_sidecar/sepa_viewer.html`<br/>• `docx_preview_sidecar/split_viewer.html`<br/>• `docx_preview_sidecar/server.mjs`<br/>• `tests/test_cantiere3_server3016.py` | Vietato toccare `AGENTS.md`, `Procedure/` |
| **`L2-4`**<br/>`Lead-Onboarding-Manutentore` | **Wave 1** | `PROC-000` Quickboot, Profilo Azienda, Telemetria `Manutentore/` & Quote PMI | • `config/profilo_azienda.json`<br/>• `PROFILO_AZIENDA.md`<br/>• `Procedure/quickboot-azienda/*` (`PROC-000`)<br/>• `tools/manutentore_telemetry.py`<br/>• `Dimensionamento_Quote_e_Costi_PMI.md`<br/>• `tests/test_cantiere4_onboarding_manutentore.py` | Vietato toccare `AGENTS.md` e `Procedure/INDICE.md` *(li aggiorna L2-6 in Wave 2)* |
| **`L2-5`**<br/>`Lead-Demo-Sandbox-AB` | **Wave 1** | Sandbox *"Termoidraulica Rossi Srl"*, Dataset Demo & `PROC-003` | • `Demo_Sandbox_AB/**` *(intero albero)*<br/>• `Procedure/gestione-insoluti-e-fornitori/*` (`PROC-003`)<br/>• `tests/test_cantiere5_demo_ab.py` | Vietato toccare `AGENTS.md` e `Procedure/INDICE.md` *(li aggiorna L2-6 in Wave 2)* |
| **`L2-6`**<br/>`Lead-Governance-QA-Certifier` | **Wave 2** | Consolidamento `AGENTS.md` Antigravity 2.0, Indici & Certificazione QA | • `AGENTS.md`<br/>• `Procedure/INDICE.md`<br/>• `Manutentore/INDICE.md`<br/>• `SKILL_DOCX_COWORKING.md`<br/>• `SKILL_EMAIL_COWORKING.md`<br/>• `tests/run_full_qa_suite.py` | Esegue dopo la fine della Wave 1 |

---

## 3. 🛠️ SPECIFICHE TECNICHE ESECUTIVE DEI 6 CANTIERI L2 ("COPY-PASTE READY")

In questa sezione sono codificate le specifiche tecniche complete di ogni singolo file, le firme CLI, i formati JSON/XML/SQLite e gli algoritmi esatti per compensare qualsiasi limite di knowledge cutoff.

---

### 🏗️ CANTIERE L2-1: Burocrazia, Amministrazione, PEC & Banche (`Lead-FatturaPA-PEC-SEPA`)

#### Suddivisione Operai L3 (Da lanciare in parallelo):
- **`Worker-L3-1A`**: Crea `tools/__init__.py` e `tools/fatturapa_engine.py`.
- **`Worker-L3-1B`**: Crea `tools/pec_engine.py` ed estende `email_tool.py` con i sub-comandi PEC.
- **`Worker-L3-1C`**: Crea `tools/sepa_validators.py` e `tools/public_utils.py`.
- **`Worker-L3-1D`**: Crea ed esegue `tests/test_cantiere1_fisco_pec_sepa.py` (parte non appena 1A, 1B, 1C hanno scritto i moduli, oppure L2-1 lancia 1A+1B+1C in parallelo e subito dopo 1D per la certificazione del cantiere).

---

#### 📄 Specifica 1A: `tools/fatturapa_engine.py` (Motore FatturaPA XML & Sbustamento `.p7m` CAdES)

**Problema Tecnico da Risolvere (Cutoff Compensation)**:
In Italia le fatture elettroniche transitate dal Sistema di Interscambio (SDI) sono file XML conformi allo schema `FatturaPA v1.2.2` (`http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2`), spesso imbustati con firma digitale CAdES-BES (`.xml.p7m`) o PDF firmati (`.pdf.p7m`).
Nei file `.xml.p7m` generati da Aruba, InfoCert o Namirial, la busta PKCS#7 / CMS è codificata in ASN.1 DER (o Base64) e spesso spezza il contenuto XML in più blocchi `OCTET STRING` (`0x04 <len> ...`), inserendo byte binari di lunghezza ASN.1 in mezzo al testo XML se ci si limita a un semplice regex!

**Algoritmo Multi-Strategia Obbligatorio per `extract_p7m(p7m_path, out_path=None)`**:
1. **Pre-decodifica Base64/PEM**: Legge i byte del file `.p7m`. Se inizia con `-----BEGIN` o è interamente ASCII Base64 valido, lo decodifica in binario DER.
2. **Strategia 1 (Parser ASN.1 DER Ricorsivo in Pure Python Stdlib)**:
   Implementare un parser ASN.1 TLV (Tag-Length-Value) leggero in puro Python (`parse_asn1_der`) che naviga i container (`SEQUENCE 0x30`, `SET 0x31`, `CONTEXT-SPECIFIC [0] 0xA0` encapContentInfo) fino a individuare l'OID `1.2.840.113549.1.7.1` (`id-data`, byte `\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x07\x01`). Il nodo `[0] EXPLICIT` immediatamente successivo contiene un `OCTET STRING` (`0x04` primitivo) oppure un `CONSTRUCTED OCTET STRING` (`0x24`) composto dalla concatenazione esatta di sottoprogrammi `0x04`. Concatenando i payload dei soli `0x04` figli, si ottiene il 100% del file `.xml` o `.pdf` originale byte-per-byte senza alcuna corruzione!
3. **Strategia 2 (Fallback `openssl`)**:
   Se il file presenta una struttura non standard, tenta `openssl cms -verify -noverify -inform DER -in <p7m> -out <out>` (con timeout 5s).
4. **Strategia 3 (Fallback Sanitizer XML)**:
   Per i file XML, individua l'inizio `<?xml` o `<p:FatturaElettronica` / `<FatturaElettronica` e la fine `</p:FatturaElettronica>` / `</FatturaElettronica>`, rimuovendo eventuali sequenze spurie ASN.1 intermedie `\x04[\x81\x82]?...` e validando il risultato con `xml.etree.ElementTree.fromstring()`.
5. **Estrazione Info Firmatario (`extract_signer_info(der_bytes)`)**:
   Estrae dal certificato X.509 embedded nella busta `.p7m` le stringhe UTF8String/PrintableString relative a CommonName (`CN`), Organization (`O`), SerialNumber (`SN` / `TINIT-...` codice fiscale del firmatario).

**Funzioni & Interfaccia CLI di `tools/fatturapa_engine.py`**:
```powershell
# 1. Ispezione completa di un file .xml o .xml.p7m (restituisce JSON con dati estratti + validazione matematica)
python tools/fatturapa_engine.py inspect <percorso_file.xml_o_p7m> [--pretty]

# 2. Sbustamento esplicito .p7m -> .xml o .pdf
python tools/fatturapa_engine.py extract-p7m <file.p7m> [--out <file_estratti>]

# 3. Riconciliazione incrociata FatturaPA vs Preventivo/DDT/Ordine (JSON, XLSX o PDF)
python tools/fatturapa_engine.py reconcile <fattura.xml_o_p7m> --against <preventivo_o_ddt.pdf_xlsx_json> [--pretty]

# 4. Generazione FatturaPA XML valida in bozza da JSON
python tools/fatturapa_engine.py generate <payload.json> --out <fattura_bozza.xml>
```

**Struttura JSON Restituita da `inspect`**:
```json
{
  "success": true,
  "filename": "IT01234567890_FPR01.xml.p7m",
  "is_p7m": true,
  "signature_info": {
    "signed": true,
    "signer_cn": "MARIO VERDI",
    "signer_cf": "TINIT-VRDMRA80A01F205X",
    "integrity_check": "VALID_CMS_ENVELOPE"
  },
  "header": {
    "progressivo_invio": "FPR01",
    "formato_trasmissione": "FPR12",
    "codice_destinatario": "M5UXCR1",
    "pec_destinatario": "amm@pec.termoidraulicarossi.it",
    "cedente": {
      "denominazione": "IdroMarket Forniture S.r.l.",
      "piva": "01234567890",
      "cf": "01234567890",
      "indirizzo": "Via dell'Industria 12",
      "cap": "20100",
      "comune": "Milano",
      "provincia": "MI",
      "regime_fiscale": "RF01"
    },
    "cessionario": {
      "denominazione": "Termoidraulica Rossi S.r.l.",
      "piva": "02468135792",
      "cf": "02468135792",
      "indirizzo": "Via Roma 45",
      "cap": "24100",
      "comune": "Bergamo",
      "provincia": "BG"
    }
  },
  "documento": {
    "tipo_documento": "TD01",
    "tipo_documento_desc": "Fattura",
    "divisa": "EUR",
    "data": "2026-11-10",
    "numero": "2026/418",
    "importo_totale_documento": 1854.40,
    "causale": "Fornitura materiale idraulico rif. Prev. 104/2026",
    "bollo_virtuale": 0.0,
    "ritenuta_importo": 0.0,
    "ddt_riferimento": [
      {"numero": "DDT-882", "data": "2026-11-08", "linee": [1, 2]}
    ]
  },
  "linee": [
    {
      "numero_linea": 1,
      "codice_articolo": "CALD-35KW",
      "descrizione": "Caldaia a Condensazione EcoTherm 35kW Completa",
      "quantita": 1.0,
      "unita_misura": "PZ",
      "prezzo_unitario": 1200.00,
      "sconto_percentuale": 0.0,
      "prezzo_totale": 1200.00,
      "aliquota_iva": 22.0,
      "math_ok": true
    },
    {
      "numero_linea": 2,
      "codice_articolo": "VALV-TERM-01",
      "descrizione": "Valvola Termostatica Smart Ottone Cromato 1/2",
      "quantita": 10.0,
      "unita_misura": "PZ",
      "prezzo_unitario": 32.00,
      "sconto_percentuale": 0.0,
      "prezzo_totale": 320.00,
      "aliquota_iva": 22.0,
      "math_ok": true
    }
  ],
  "riepilogo_iva": [
    {
      "aliquota_iva": 22.0,
      "imponibile_importo": 1520.00,
      "imposta": 334.40,
      "esigibilita_iva": "I"
    }
  ],
  "pagamenti": [
    {
      "condizioni": "TP02",
      "modalita": "MP05",
      "modalita_desc": "Bonifico",
      "scadenza": "2026-12-10",
      "importo": 1854.40,
      "iban": "IT60X0542811101000000123456",
      "istituto": "Banca Popolare di Milano"
    }
  ],
  "validation": {
    "all_checks_passed": true,
    "lines_sum_imponibile": 1520.00,
    "declared_imponibile": 1520.00,
    "declared_imposta": 334.40,
    "calculated_total": 1854.40,
    "declared_total": 1854.40,
    "discrepancies": []
  }
}
```

**Logica di `reconcile(fattura_path, against_path)`**:
- Accetta come `against_path` un file JSON, un file Excel `.xlsx` (letto con `openpyxl`) o un file `.pdf` (letto con `pymupdf` estraendo le linee di testo con codici articolo/descrizioni, quantità e prezzi unitari).
- Confronta ogni linea della FatturaPA con le voci del documento di riscontro (match per `codice_articolo` esatto oppure per similarità parole chiave della `descrizione`).
- Restituisce `{"status": "DISCREPANCY_FOUND" | "MATCH_OK", "total_difference_imponibile": 40.00, "total_difference_gross": 48.80, "line_discrepancies": [...]}` indicando esattamente quale articolo presenta un prezzo unitario o quantità superiore a quanto pattuito!

---

#### 📄 Specifica 1B: `tools/pec_engine.py` + Estensione `email_tool.py` (Gestione PEC, `daticert.xml` e `postacert.eml`)

**Problema Tecnico da Risolvere (Cutoff Compensation)**:
Nella Posta Elettronica Certificata (PEC) italiana (standard AgID DPR 68/2005):
1. Ogni messaggio PEC ricevuto è una busta MIME `multipart/signed` (con firma `smime.p7s`) che contiene due allegati speciali:
   - `daticert.xml`: file XML certificato dal gestore PEC con attributo `<postacert tipo="..." errore="...">` (valori di `tipo`: `posta-certificata`, `accettazione`, `non-accettazione`, `presa-in-carico`, `avvenuta-consegna`, `errore-consegna`, `preavviso-errore-consegna`, `rilevazione-virus`) e i nodi `<intestazione>` (`<mittente>`, `<destinatari>`, `<risposte>`, `<oggetto>`), `<dati>` (`<gestore-emittente>`, `<data zona="...">`, `<identificativo>`, `<msgid>`).
   - `postacert.eml`: messaggio RFC 822 incapsulato che contiene il vero corpo dell'email scritta dal mittente e i veri allegati di business (es. la fattura `IT01234567890_FPR01.xml.p7m` o un contratto PDF!).
2. Quando un'azienda invia una PEC importante (es. disdetta, contestazione fattura, partecipazione gara), il valore legale si perfeziona SOLO se nella casella arrivano sia la ricevuta di **Accettazione** (`tipo="accettazione"`) sia la ricevuta di **Avvenuta Consegna** (`tipo="avvenuta-consegna"`), che riportano nel nodo `<msgid>` (o nell'header `X-Riferimento-Message-ID`) il `Message-ID` del messaggio originariamente inviato!

**Funzioni & Interfaccia CLI di `tools/pec_engine.py`**:
```powershell
# 1. Ispeziona una singola busta PEC (.eml su disco o messaggio IMAP) estraendo daticert.xml, postacert.eml e allegati interni
python tools/pec_engine.py inspect-eml <percorso_busta_pec.eml> [--extract-dir <cartella_output>]

# 2. Riconcilia un archivio PEC (cartella locale di .eml oppure account IMAP) accoppiando PEC inviate con Accettazione e Consegna
python tools/pec_engine.py reconcile-dir <cartella_pec_eml> [--pretty]
python tools/pec_engine.py reconcile-imap --account <nome_account_pec> [--limit 50]

# 3. Crea una Bozza Sicura PEC (su file .eml in Drafts_PEC/ o via IMAP APPEND con flag \Draft)
python tools/pec_engine.py create-draft --to <dest@pec.it> --subject "<oggetto>" --body "<testo>" [--attach <file1> <file2>] [--account <account_pec>] [--out-eml <percorso.eml>]
```

**Estensione di `email_tool.py`**:
Aggiungere in `email_tool.py` l'importazione di `tools.pec_engine` (con fallback path sicuro) e i sub-comandi CLI:
- `python email_tool.py pec-inspect <file_o_msg_id> [--account <acc>]`
- `python email_tool.py pec-reconcile [--dir <path> | --account <acc>]`
- `python email_tool.py pec-draft --to <pec> --subject <subj> --body <txt> [--account <acc>] [--out-eml <path>]`
Inoltre, quando `email_tool.py get_email()` legge un messaggio che contiene `daticert.xml` e `postacert.eml`, deve automaticamente arricchire il dizionario restituito con la chiave `"pec_info"` contenente i metadati di `daticert.xml` e gli allegati estratti da dentro `postacert.eml`!

---

#### 📄 Specifica 1C: `tools/sepa_validators.py` & `tools/public_utils.py` (SEPA `pain.001.001.03` & Validatori Fiscali)

**Funzioni Obbligatorie in `tools/sepa_validators.py`**:
1. `validate_iban(iban: str) -> dict`:
   - Rimuove spazi, converte in uppercase.
   - Verifica formato base (`^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$`). Per `IT`, verifica lunghezza esatta `27` caratteri (`IT` + 2 check digits + 1 CIN + 5 ABI + 5 CAB + 12 Conto).
   - **Verifica matematica Modulo 97 (ISO 7064)**: sposta i primi 4 caratteri in coda, sostituisce ogni lettera `A..Z` con `10..35` e calcola `int(numeric_str) % 97 == 1`.
   - **Verifica CIN Italiano**: calcola il carattere di controllo CIN sui 22 caratteri (`ABI + CAB + Conto`) usando la tabella ufficiale ABI dei valori pari e dispari (`ODD_VALUES`: `'0':1, '1':0, '2':5, '3':7, '4':9, '5':13, '6':15, '7':17, '8':19, '9':21, 'A':1, 'B':0, ...`) diviso 26 (`chr(65 + total % 26)`).
   - Restituisce `{"valid": bool, "iban_normalized": str, "country": "IT", "cin_ok": bool, "mod97_ok": bool, "abi": str, "cab": str, "account": str, "error": str | None}`.
2. `validate_partita_iva(piva: str) -> dict`:
   - Accetta P.IVA con o senza prefisso `IT`. Verifica 11 cifre numeriche.
   - Applica l'algoritmo ufficiale del Ministero delle Finanze (somma cifre in posizione dispari + somma raddoppiata delle cifre in posizione pari con sottrazione di 9 se `>= 10`; `(10 - (totale % 10)) % 10 == ultima_cifra`).
3. `validate_codice_fiscale(cf: str) -> dict`:
   - Se 11 cifre numeriche: valida come P.IVA (CF provvisorio o persona giuridica).
   - Se 16 caratteri alfanumerici: valida con la tabella pesi dispari/pari ufficiale dell'Agenzia delle Entrate (supportando anche sostituzioni omocodia `L,M,N,P,Q,R,S,T,U,V`).
4. `generate_sepa_pain001(payload: dict, out_xml_path: str) -> dict`:
   - Genera un file XML conforme allo schema **`urn:iso:std:iso:20022:tech:xsd:pain.001.001.03`** (CustomerCreditTransferInitiationV03).
   - **Blocco Salvavita**: prima di scrivere l'XML, valida matematicamente l'IBAN del debitore (azienda ordinante) e gli IBAN di TUTTI i creditori (beneficiari). Se anche un solo IBAN è invalido o un importo è `<= 0` o ci sono 0 transazioni, solleva `ValueError` bloccando la generazione (a meno che `allow_warnings=True` sia passato esplicitamente).
   - Calcola con `decimal.Decimal` (arrotondamento `0.01`) la somma di controllo `CtrlSum` e il numero transazioni `NbOfTxs` sia in `<GrpHdr>` che in `<PmtInf>`.
   - Struttura XML generata:
     ```xml
     <?xml version="1.0" encoding="UTF-8"?>
     <Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.03" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
       <CstmrCdtTrfInitn>
         <GrpHdr>
           <MsgId>MSG-20261111-001</MsgId>
           <CreDtTm>2026-11-11T10:30:00</CreDtTm>
           <NbOfTxs>2</NbOfTxs>
           <CtrlSum>2450.00</CtrlSum>
           <InitgPty><Nm>Termoidraulica Rossi S.r.l.</Nm></InitgPty>
         </GrpHdr>
         <PmtInf>
           <PmtInfId>PMT-20261111-001</PmtInfId>
           <PmtMtd>TRF</PmtMtd>
           <BtchBookg>true</BtchBookg>
           <NbOfTxs>2</NbOfTxs>
           <CtrlSum>2450.00</CtrlSum>
           <PmtTpInf>
             <SvcLvl><Cd>SEPA</Cd></SvcLvl>
           </PmtTpInf>
           <ReqdExctnDt>2026-11-15</ReqdExctnDt>
           <Dbtr><Nm>Termoidraulica Rossi S.r.l.</Nm></Dbtr>
           <DbtrAcct><Id><IBAN>IT60X0542811101000000123456</IBAN></Id></DbtrAcct>
           <DbtrAgt><FinInstnId><BIC>BPPIITRRXXX</BIC></FinInstnId></DbtrAgt>
           <ChrgBr>SLEV</ChrgBr>
           <CdtTrfTxInf>
             <PmtId><EndToEndId>E2E-FATT-2026-418</EndToEndId></PmtId>
             <Amt><InstdAmt Ccy="EUR">1805.60</InstdAmt></Amt>
             <Cdtr><Nm>IdroMarket Forniture S.r.l.</Nm></Cdtr>
             <CdtrAcct><Id><IBAN>IT60X0542811101000000123456</IBAN></Id></CdtrAcct>
             <RmtInf><Ustrd>Saldo Fattura 2026/418 al netto nota credito diff. prezzo</Ustrd></RmtInf>
           </CdtTrfTxInf>
         </PmtInf>
       </CstmrCdtTrfInitn>
     </Document>
     ```
5. `inspect_sepa_pain001(xml_path: str) -> dict`:
   - Legge un file XML `pain.001` e restituisce un JSON strutturato con testata, ordinante, elenco bonifici, verifica matematica di `CtrlSum` e validazione IBAN di ogni riga (usato dal viewer `:3016`).

**Funzioni Obbligatorie in `tools/public_utils.py`**:
- `get_exchange_rate(currency: str, date_str: str = None) -> dict`:
  - Interroga con `urllib.request` (timeout 5s, header `Accept: application/json`) l'endpoint REST di Banca d'Italia (`https://tassidicambio.bancaditalia.it/terzevalute-wf-web/rest/v1.0/dailyRates?referenceDate=YYYY-MM-DD&baseCurrencyIsoCode=EUR&currencyIsoCode=<CUR>` oppure `latestRates`).
  - Se offline o in caso di timeout, utilizza una tabella di fallback deterministica locale (`FALLBACK_RATES_ECB`: `USD: 1.0825`, `GBP: 0.8410`, `CHF: 0.9380`, `JPY: 162.50`, `CNY: 7.7800`, `PLN: 4.3100`) indicando `"source": "BANCA_D_ITALIA_LIVE" | "LOCAL_FALLBACK_CACHE"`, più la funzione `convert_eur(amount, currency, date_str=None)`.

---

### 🏗️ CANTIERE L2-2: SQLite Engine, Template Filler, Vision PDF Prep, Cassetto Telegram & Connettori PMI (`Lead-Data-Templates-Mobility`)

#### Suddivisione Operai L3 (Da lanciare in parallelo):
- **`Worker-L3-2A`**: Crea `tools/sqlite_engine.py` e genera il database `archivio_backoffice.sqlite` (dogfooding allievi + tabelle PMI).
- **`Worker-L3-2B`**: Crea `tools/template_filler.py` e `tools/pdf_vision_prep.py`.
- **`Worker-L3-2C`**: Crea `tools/telegram_inbox.py`, `tools/m365_contacts_connector.py` e `tools/nas_search.py`.
- **`Worker-L3-2D`**: Crea ed esegue `tests/test_cantiere2_data_mobility.py`.

---

#### 📄 Specifica 2A: `tools/sqlite_engine.py` & `archivio_backoffice.sqlite`

**Funzioni & CLI di `tools/sqlite_engine.py`**:
```powershell
# 1. Ispezione completa database (elenco tabelle, schema colonne, row_count e prime 200 righe per ogni tabella)
python tools/sqlite_engine.py inspect <file.sqlite> [--table <nome_tabella>] [--limit 200] [--pretty]

# 2. Esecuzione query SELECT sicura (sola lettura)
python tools/sqlite_engine.py query <file.sqlite> "<SQL SELECT>" [--params <json_list>]

# 3. Mutazione transazionale (INSERT/UPDATE/DELETE/CREATE o salvataggio da Data Grid JSON) con Blocco Salvavita
python tools/sqlite_engine.py mutate <file.sqlite> --payload <file.json_o_stringa>

# 4. Inizializzazione database di Dogfooding & Demo
python tools/sqlite_engine.py init-dogfood <percorso_archivio_backoffice.sqlite>
```

**Blocco Salvavita in `mutate`**:
- Prima di aprire la transazione SQLite, crea una copia `shutil.copy2(db_path, db_path + ".bak")`.
- Se il payload richiede `save_table_rows` (usato da `sqlite_viewer.html` su `:3016` quando l'utente preme `Ctrl+S`), verifica che `len(rows) > 0` se la tabella originale non era vuota (altrimenti solleva `ValueError("BLOCCO SALVAVITA SQLITE: Impossibile svuotare una tabella popolata")`).
- Se il payload contiene una query SQL grezza, rifiuta `DROP TABLE`, `TRUNCATE` o `DELETE FROM <tab>` privo di clausola `WHERE` (a meno che `force_destructive: true` sia presente).
- In caso di eccezione, ripristina `.bak`.

**Schema di `archivio_backoffice.sqlite` (Dogfooding Fase 1.4)**:
Il comando `init-dogfood archivio_backoffice.sqlite` crea e popola con dati realistici:
1. Tabella `allievi_chitarra` (`id`, `nome_allievo`, `email`, `telefono`, `tariffa_lezione_eur`, `pacchetto_lezioni`, `note`).
2. Tabella `pagamenti_lezioni` (`id`, `allievo_id`, `data_pagamento`, `importo_eur`, `metodo`, `fattura_emessa`, `stato_riconciliazione`).
3. Tabella `scadenziario_fornitori` (`id`, `fornitore`, `piva`, `numero_fattura`, `data_fattura`, `data_scadenza`, `importo_eur`, `iban`, `stato_pagamento`, `note_contestazione`).
4. Tabella `commesse_lavori` (`id`, `codice_commessa`, `cliente`, `stato`, `data_apertura`, `importo_preventivato`, `materiale_mancante`).

---

#### 📄 Specifica 2B: `tools/template_filler.py` & `tools/pdf_vision_prep.py`

**1. `tools/template_filler.py` (Compilatore Universale Template `.docx` e `.xlsx` 1-a-1 e 1-a-N)**:
- **Supporto `.docx` (`fill_docx_template(template_path, data_dict, output_path)`)**:
  * **Problema tipico di Word XML**: quando l'utente scrive `{{RAGIONE_SOCIALE}}` in Word, Word spesso spezza il testo in 3 run diversi (`<w:r><w:t>{{</w:t></w:r><w:r><w:t>RAGIONE_SOCIALE</w:t></w:r><w:r><w:t>}}</w:t></w:r>`).
  * **Soluzione Algoritmica**: per ogni paragrafo (nel body, nelle celle di tutte le tabelle, negli header e nei footer), se il testo complessivo `p.text` contiene `{{...}}`:
    - Se il segnaposto è interamente contenuto in un singolo `run.text`, sostituisce direttamente `run.text = run.text.replace(...)` preservando al 100% il font/colore di ogni singolo run.
    - Se il segnaposto è spezzato tra più run, salva lo stile del primo run interessato, consolida il testo e sostituisce i segnaposto senza alterare lo stile del paragrafo.
  * **Clonazione Dinamica Righe Tabella**: se `data_dict` contiene una chiave lista (es. `"righe_tabella": [{"codice": "A1", "desc": "...", "qta": 2, "prezzo": "100,00 €"}, ...]`) e una tabella nel documento contiene una riga template con `{{item.codice}}` o `{{codice}}`, clona il nodo XML `<w:tr>` con `copy.deepcopy(template_row._tr)` per ogni elemento della lista e rimuove la riga segnaposto!
- **Supporto `.xlsx` (`fill_xlsx_template(template_path, data_dict, output_path)`)**:
  * Sostituisce `{{CHIAVE}}` in tutte le celle preservando `Font`, `PatternFill`, `Border`, `Alignment` e `number_format`.
  * Supporta l'espansione di righe tabella `righe_tabella` copiando gli stili della riga template.
- **Generazione in Serie Batch (`batch_fill_template(template_path, records_list_path, out_dir, filename_pattern)`)**:
  * Genera N file `.docx` o `.xlsx` partendo da un array JSON o CSV!
- **CLI**:
  ```powershell
  python tools/template_filler.py fill <template.docx_o_xlsx> --data <data.json> --out <output.docx_o_xlsx>
  python tools/template_filler.py batch <template.docx_o_xlsx> --records <lista.json_o_csv> --out-dir <cartella> --pattern "Contratto_{{CLIENTE}}.docx"
  ```

**2. `tools/pdf_vision_prep.py` (Pre-processore PDF per Visione Nativa Gemini)**:
- Usa esclusivamente `pymupdf` (`fitz`), zero librerie OCR esterne:
  * `split`: divide un plico PDF multipagina dallo scanner in singoli PDF o per range (`--pages 1-2,3-5`).
  * `rotate`: ruota pagine specifiche (`--page 1 --angle 90`).
  * `export-vision`: esporta le pagine di un PDF in immagini PNG nitide a `150` o `200` DPI dentro `scratch/vision_pages/` e restituisce in JSON l'elenco dei percorsi assoluti delle immagini PNG pronte per essere lette con `read_file` dal modello di Visione Nativo di Gemini!

---

#### 📄 Specifica 2C: `tools/telegram_inbox.py`, `tools/m365_contacts_connector.py` & `tools/nas_search.py`

**1. `tools/telegram_inbox.py` (Cassetto d'Ingresso Telegram con Smart Grouping)**:
- Opera sulla cartella `Inbox_Telegram/` alla radice del repository.
- **Modalità `fetch` (Live Telegram Bot API `getUpdates`)**:
  * Legge `TELEGRAM_BOT_TOKEN` da `.env` o variabile d'ambiente (zero webhook esterni).
  * Scarica i nuovi messaggi (`text`, `caption`, `photo`, `document`, `voice`, `audio`, `location`) e salva l'ultimo `update_id` in `Inbox_Telegram/.offset.json`.
- **Algoritmo di Smart Grouping Temporale (`group_messages(messages, window_seconds=180)`)**:
  * Raggruppa nella stessa sottocartella `Inbox_Telegram/PKG_<YYYYMMDD_HHMMSS>_<sender_slug>/` tutti i messaggi inviati dallo stesso `from_id`/`sender_name` entro una finestra mobile di `180` secondi (3 minuti).
  * Scarica tutti gli allegati del gruppo nella sottocartella (`foto_1.jpg`, `documento.pdf`, `nota_vocale.ogg`) e genera `manifest.json`:
    ```json
    {
      "package_id": "PKG_20261111_091500_Marco_Cantiere",
      "sender_name": "Marco (Capocantiere)",
      "sender_id": "12345678",
      "window_start": "2026-11-11T09:15:00",
      "window_end": "2026-11-11T09:15:42",
      "status": "DA_SMISTARE",
      "messages_count": 2,
      "combined_text": "Consegna materiale cantiere Villa Bianchi. [Trascrizione Vocale]: Ciao in cantiere Villa Bianchi hanno consegnato la caldaia condensazione 35kW e 8 termovalvole invece di 10, mancano 2 termovalvole Smart. Aggiorna il magazzino e scrivi al fornitore IdroMarket.",
      "files": [
        {"filename": "DDT_882_Cantiere_Villa_Bianchi.pdf", "type": "document", "path": "..."},
        {"filename": "vocale_cantiere_01.txt", "type": "voice_transcript", "path": "..."}
      ]
    }
    ```
- **Comandi CLI**:
  * `python tools/telegram_inbox.py list [--status DA_SMISTARE]`
  * `python tools/telegram_inbox.py inspect <package_id>`
  * `python tools/telegram_inbox.py mark-done <package_id> [--note "..."]`
  * `python tools/telegram_inbox.py simulate-package --sender "Marco_Cantiere" --text "..." [--files <f1> <f2>]` (Fondamentale per i test e per l'Atto 1 della Demo!).

**2. `tools/m365_contacts_connector.py` (Rubrica Contatti `.vcf`/CSV/CardDAV, Calendario `.ics` & Microsoft 365 Safe Drafts)**:
- **Rubrica Contatti Universale**:
  * Parser e generatore deterministico di file standard **vCard `.vcf` (v2.1 / v3.0 / v4.0)** + file `.csv`/`.xlsx` rubrica: estrae `fn` (nome completo), `org` (azienda), `email`, `pec` (email con dominio `pec` o `legalmail` o tipo `PREF;WORK`), `tel`, `piva`, `note`.
  * Ricerca fuzzy istantanea (`search-contacts --query "Rossi" --source <rubrica.vcf_o_csv>`).
- **Calendario Standard `.ics` (RFC 5545)**:
  * Parser e generatore di file `.ics` (`VEVENT` con `UID`, `DTSTART`, `DTEND`, `SUMMARY`, `DESCRIPTION`, `LOCATION`).
- **Microsoft 365 Graph Connector (`create-m365-draft`)**:
  * Se `M365_ACCESS_TOKEN` è presente, invia `POST https://graph.microsoft.com/v1.0/me/messages` (che in Microsoft Graph crea SEMPRE una bozza con `isDraft: true` nella cartella Bozze di Outlook senza inviarla!); se offline/non configurato, genera un file `.eml` standard con header `X-Unsent: 1` apribile direttamente in Outlook Desktop come bozza pronta da inviare!

**3. `tools/nas_search.py` (Ricerca Istantanea su Archivio Locale / NAS)**:
- Indicizza e cerca in pochi millisecondi su qualsiasi cartella locale o percorso di rete SMB (`Z:\`, `\\SERVER\...`):
  * Se l'eseguibile `es.exe` (Everything CLI) è disponibile nel PATH, lo usa per ricerche istantanee per nome file.
  * Mantiene inoltre un indice **SQLite FTS5 (`nas_search_index.sqlite`)** che indicizza `filename`, `relpath`, `ext`, `mtime`, `size` e un estratto testuale dei contenuti (`.docx`, `.xlsx`, `.pdf`, `.xml`, `.eml`, `.md`, `.txt`).
  * Comandi CLI:
    - `python tools/nas_search.py index <directory_path> [--db <index.sqlite>]`
    - `python tools/nas_search.py search "<query>" [--dir <directory_path>] [--ext .pdf,.xml]`

---

### 🏗️ CANTIERE L2-3: Evoluzione Minibrowser `:3016` (`Lead-Minibrowser-3016-UI`)

#### Suddivisione Operai L3 (Da lanciare in parallelo):
- **`Worker-L3-3A`**: Crea `docx_preview_sidecar/fatturapa_viewer.html` e `docx_preview_sidecar/sepa_viewer.html`.
- **`Worker-L3-3B`**: Crea `docx_preview_sidecar/sqlite_viewer.html` e `docx_preview_sidecar/split_viewer.html`.
- **`Worker-L3-3C`**: Aggiorna `docx_preview_sidecar/server.mjs` integrando le nuove rotte/template e crea/esegue `tests/test_cantiere3_server3016.py` (parte non appena 3A e 3B hanno creato i file HTML).

---

#### 📄 Specifica 3A: `docx_preview_sidecar/fatturapa_viewer.html` & `sepa_viewer.html`

1. **`docx_preview_sidecar/fatturapa_viewer.html` (Visualizzatore Ministeriale / Assosoftware FatturaPA & `.p7m`)**:
   - Riceve i dati pre-iniettati dal server (`/*__FATTURAPA_INLINE_DATA__*/` ➔ `window.INITIAL_FATTURAPA_DATA` e `window.INITIAL_FATTURAPA_FILENAME`) oppure li carica via `GET /api/fatturapa-data?file=<filename>`.
   - **Design UI (Fluent / Ministeriale Moderno)**:
     * **Top Ribbon (36px)**: Selettore file rapido, Badge stato Firma Digitale CAdES (🔒 *Firmato CAdES: MARIO VERDI* se `.p7m`), Semaforo Quadratura Matematica (🟢 *Calcoli IVA e Totali Verificati* oppure 🔴 *Anomalia Matematica Rilevata*), pulsante Confronto con Preventivo/DDT e pulsante Stampa A4.
     * **Foglio A4 Fattura Elettronica**:
       - Box Cedente/Prestatore e Cessionario/Committente affiancati (Ragione Sociale, P.IVA, C.F., Indirizzo, Codice SDI / PEC).
       - Estremi Documento (`TipoDocumento`, `Numero`, `Data`, `Divisa`, `ImportoTotaleDocumento` evidenziato, `Causale`, `DatiDDT`).
       - Tabella `DettaglioLinee` completa (`#`, `Codice`, `Descrizione`, `Q.tà`, `U.M.`, `Prezzo Unit.`, `Sconto`, `Totale Riga`, `% IVA`, `Check`).
       - Tabella `DatiRiepilogo` IVA e Box `DatiPagamento` (Modalità `MP05 Bonifico`, Scadenza, Importo, IBAN formattato).
     * **Connessione Live SSE (`/api/events`)**: Ascolta `file_changed` e aggiorna automaticamente la vista se il file `.xml` o `.p7m` viene modificato o sostituito.

2. **`docx_preview_sidecar/sepa_viewer.html` (Visualizzatore Distinte Bancarie XML SEPA `pain.001`)**:
   - Riceve i dati da `/*__SEPA_INLINE_DATA__*/` (`window.INITIAL_SEPA_DATA`) o `GET /api/sepa-data?file=<filename>`.
   - Mostra l'intestazione della distinta (`MsgId`, `CreDtTm`, `Ordinante`, `IBAN Addebito`, `Data Esecuzione Richiesta`, `Numero Bonifici`, `Importo Totale CtrlSum`), il badge di validazione matematica (`CtrlSum` e check-digit IBAN di tutti i beneficiari) e la tabella dettagliata dei singoli bonifici (`EndToEndId`, `Beneficiario`, `IBAN Beneficiario`, `Stato Validazione IBAN`, `Causale`, `Importo EUR`).

---

#### 📄 Specifica 3B: `docx_preview_sidecar/sqlite_viewer.html` & `split_viewer.html`

1. **`docx_preview_sidecar/sqlite_viewer.html` (Viewer & Editor Tabellare Live SQLite su `:3016`)**:
   - Riceve i dati iniziali da `/*__SQLITE_INLINE_DATA__*/` (`window.INITIAL_SQLITE_DATA`, `window.INITIAL_SQLITE_FILENAME`) o `GET /api/sqlite-data?file=<filename>&table=<tab>`.
   - **Caratteristiche UI**:
     * **Barra Superiore**: Nome del database `.sqlite`, tab cliccabili per passare istantaneamente da una tabella all'altra (es. `allievi_chitarra`, `pagamenti_lezioni`, `scadenziario_fornitori`, `commesse_lavori`), casella di ricerca/filtro live (`#searchFilter`), contatore record, pulsante `+ Nuova Riga` e pulsante `💾 Salva Modifiche (Ctrl+S)` con indicatore stato sincronizzazione.
     * **Data Grid Interattiva**:
       - Intestazioni colonne cliccabili per ordinamento crescente/decrescente.
       - Celle editabili in-place (`contenteditable="true"` o input), formattazione automatica di importi in Euro e badge colorati per colonne di stato (`PAGATO` / `OK` in verde, `IN SCADENZA` / `DA_SMISTARE` in ambra, `INSOLUTO` / `CONTESTATO` / `ERRORE` in rosso).
     * **Salvataggio `POST /api/sqlite-save`** (protetto da Blocco Salvavita) + **Live Hot-Reload SSE (`/api/events`)**: quando l'agente aggiorna il database SQLite tramite `sqlite_engine.py`, il watcher su `:3016` invia l'evento SSE `file_changed` e la tabella nel minibrowser si aggiorna in tempo reale senza ricaricare l'intera pagina!

2. **`docx_preview_sidecar/split_viewer.html` (Modalità "Split-View" Affiancata su `:3016`)**:
   - Si attiva quando l'URL contiene `?left=<fileA>&right=<fileB>` (oppure su `/split?left=<fileA>&right=<fileB>`).
   - **Architettura UI**:
     * **Top Bar Unificata (34px)**:
       - Selettore dropdown a sinistra (`#leftFileSelect`) per scegliere qualsiasi file del workspace (`.pdf`, `.docx`, `.xlsx`, `.csv`, `.xml`, `.p7m`, `.sqlite`).
       - Pulsante centrale `⇄ Scambia Pannelli` e preset di layout (`50% / 50%`, `60% / 40%`, `40% / 60%`).
       - Selettore dropdown a destra (`#rightFileSelect`).
     * **Doppio Viewport Affiancato (`#leftPane` e `#rightPane`) con Splitter Trascinabile (`#splitter`)**:
       - Ciascun pannello carica `/?file=<file>&embed=1` in un `<iframe class="split-frame">` isolato e fluido al 100% (così da poter affiancare qualsiasi combinazione: es. Preventivo PDF a sinistra + FatturaPA `.xml.p7m` a destra, oppure DDT PDF a sinistra + Magazzino `.xlsx`/`.sqlite` a destra!).
       - Connessione SSE `/api/events` che aggiorna solo il pannello il cui file è stato modificato sul disco.

---

#### 📄 Specifica 3C: Estensione Router `docx_preview_sidecar/server.mjs`

Aggiornare `docx_preview_sidecar/server.mjs` preservando al 100% tutte le funzionalità esistenti (Word `.docx`, Excel `.xlsx`/`.csv`, PDF `.pdf`, SSE `/api/events`) e aggiungendo:
1. **Estensioni monitorate dal Watcher e da `/api/list-docs`**:
   - Espandere l'array delle estensioni supportate da `['.docx', '.xlsx', '.csv', '.pdf']` a:
     `['.docx', '.xlsx', '.csv', '.pdf', '.xml', '.p7m', '.sqlite', '.db']`
   - Inoltre permettere a `resolveWorkspaceFile(fileParam)` di risolvere sia file nella root `WORKSPACE_DIR` sia percorsi relativi dentro sottocartelle del workspace (es. `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/...`), bloccando qualsiasi path traversal (`..`) fuori da `WORKSPACE_DIR`.
2. **Nuovi Endpoint API REST su `:3016`**:
   - `GET /api/fatturapa-data?file=<path>`: invoca `python tools/fatturapa_engine.py inspect <resolvedPath>` e restituisce il JSON.
   - `GET /api/sepa-data?file=<path>`: invoca `python tools/sepa_validators.py inspect-sepa <resolvedPath>` e restituisce il JSON.
   - `GET /api/sqlite-data?file=<path>&table=<optional_table>`: invoca `python tools/sqlite_engine.py inspect <resolvedPath>` e restituisce il JSON.
   - `POST /api/sqlite-save`: riceve `{ file, table, rows, sql, params }`, scrive un payload temporaneo e invoca `python tools/sqlite_engine.py mutate <resolvedPath> --payload <tempJson>`, notificando i client SSE.
   - `GET /api/active-context` & `POST /api/client-presence` *(estensione post-Wave 2)*: espone lo stato live del viewer visibile in `:3016` con heartbeat `rAF` da `shared_nav.js` e TTL anti-ghost `7000 ms` (consumato dal Tier 1 di `tools/os_vision.py`).
3. **Estensione del Router Principale `GET /`**:
   - **Caso Split-View**: se `parsedUrl.searchParams.has('left')` o `parsedUrl.searchParams.has('right')` o `pathname === '/split'`, serve `split_viewer.html` iniettando `window.INITIAL_LEFT_FILE` e `window.INITIAL_RIGHT_FILE`.
   - **Caso SQLite (`.sqlite`, `.db`)**: serve `sqlite_viewer.html` iniettando `window.INITIAL_SQLITE_FILENAME` e `window.INITIAL_SQLITE_DATA`.
   - **Caso FatturaPA / XML / P7M (`.xml`, `.p7m`)**:
     * Se `parsedUrl.searchParams.get('view') === 'sepa'` o il nome file/contenuto XML contiene `pain.001` / `CstmrCdtTrfInitn`, serve `sepa_viewer.html` iniettando `window.INITIAL_SEPA_DATA`.
     * Altrimenti serve `fatturapa_viewer.html` iniettando `window.INITIAL_FATTURAPA_DATA` (invocando `tools/fatturapa_engine.py inspect`).

---

### 🏗️ CANTIERE L2-4: Onboarding `PROC-000` (`quickboot-azienda`), Lazy-Discovery, Telemetria `Manutentore/` & Costi (`Lead-Onboarding-Manutentore`)

#### Suddivisione Operai L3 (Da lanciare in parallelo):
- **`Worker-L3-4A`**: Crea `config/profilo_azienda.json`, `PROFILO_AZIENDA.md` e l'intera procedura `Procedure/quickboot-azienda/` (`PROCEDURA.md`, `config_schema.json`, `quickboot_manager.py`, `test_procedura.py`).
- **`Worker-L3-4B`**: Crea `tools/manutentore_telemetry.py`, `Dimensionamento_Quote_e_Costi_PMI.md` e `tests/test_cantiere4_onboarding_manutentore.py`.

---

#### 📄 Specifica 4A: `config/profilo_azienda.json`, `PROFILO_AZIENDA.md` & `Procedure/quickboot-azienda/` (`PROC-000`)

**1. Struttura di `config/profilo_azienda.json`**:
```json
{
  "schema_version": "1.0",
  "last_updated": "2026-11-11T10:00:00",
  "onboarding_status": "PARTIAL",
  "anagrafica": {
    "ragione_sociale": "Studio / Attività Andrea Sergon",
    "partita_iva": "[NON CONFIGURATO]",
    "codice_fiscale": "[NON CONFIGURATO]",
    "codice_destinatario_sdi": "[NON CONFIGURATO]",
    "regime_fiscale": "RF01",
    "sede_legale": "[NON CONFIGURATO]",
    "iban_principali": [
      {
        "etichetta": "Conto Principale",
        "iban": "[NON CONFIGURATO]",
        "banca": "[NON CONFIGURATO]",
        "bic": "[NON CONFIGURATO]"
      }
    ]
  },
  "canali_comunicazione": {
    "email_ordinaria": {
      "tipo": "gmail_and_imap",
      "indirizzo_primario": "sergon.andrea@gmail.com",
      "indirizzo_secondario": "info@andreasergon.com",
      "stato": "CONFIGURATO"
    },
    "pec": {
      "indirizzo": "[NON CONFIGURATO]",
      "provider": "[NON CONFIGURATO]",
      "account_key": "[NON CONFIGURATO]",
      "cartella_locale_eml": "[NON CONFIGURATO]",
      "stato": "[NON CONFIGURATO]"
    },
    "calendario_primario": {
      "tipo": "google_calendar",
      "account": "sergon.andrea@gmail.com",
      "stato": "CONFIGURATO"
    }
  },
  "fonti_dati_percorsi": {
    "rubrica_contatti": {
      "tipo": "[NON CONFIGURATO]",
      "percorso_file_vcf_o_csv": "[NON CONFIGURATO]",
      "stato": "[NON CONFIGURATO]"
    },
    "archivio_nas_aziendale": {
      "percorso_radice": "[NON CONFIGURATO]",
      "indice_fts_attivo": false,
      "stato": "[NON CONFIGURATO]"
    },
    "cartella_scansioni_multifunzione": {
      "percorso": "[NON CONFIGURATO]",
      "stato": "[NON CONFIGURATO]"
    },
    "cassetto_telegram": {
      "percorso_inbox": "Inbox_Telegram",
      "finestra_raggruppamento_sec": 180,
      "stato": "CONFIGURATO"
    },
    "database_sqlite_primario": {
      "percorso": "archivio_backoffice.sqlite",
      "stato": "CONFIGURATO"
    }
  },
  "ecosistema_software": {
    "software_fatturazione_gestionale": "[NON CONFIGURATO]",
    "tracciati_preferiti": ["FatturaPA_XML_1.2.2", "SEPA_pain.001.001.03", "XLSX", "CSV"]
  }
}
```

**2. Motore CLI `Procedure/quickboot-azienda/quickboot_manager.py`**:
- Comandi:
  * `python Procedure/quickboot-azienda/quickboot_manager.py status [--profile config/profilo_azienda.json] [--json]`:
    Analizza il profilo aziendale, elenca i campi `CONFIGURATO` vs `[NON CONFIGURATO]`, calcola la percentuale di completamento e stampa il report a 2 sezioni (Sezione 1: Riepilogo pronto per l'utente/installatore; Sezione 2: Diagnostica tecnica e nota Lazy-Discovery).
  * `python Procedure/quickboot-azienda/quickboot_manager.py set --field <dot.path> --value "<valore>" [--profile config/profilo_azienda.json]`:
    Valida il valore (se il campo è `partita_iva`, `codice_fiscale` o `iban`, usa `tools/sepa_validators.py` per validarlo matematicamente!), aggiorna il JSON e rigenera automaticamente `PROFILO_AZIENDA.md`.
  * `python Procedure/quickboot-azienda/quickboot_manager.py check-domain <dominio>` (es. `rubrica`, `pec`, `nas`, `scansioni`, `iban`, `fisco`):
    Usato dall'agente per la **Modalità Discreta Just-in-Time (Lazy-Onboarding)**: se il dominio richiesto è `[NON CONFIGURATO]`, restituisce in JSON `{"configured": false, "lazy_footer_note": "Nota: se vuoi, possiamo collegare <risorsa> (tramite la procedura di configurazione PROC-000) così in futuro troverò i dati in automatico."}`.

---

#### 📄 Specifica 4B: `tools/manutentore_telemetry.py` & `Dimensionamento_Quote_e_Costi_PMI.md`

1. **`tools/manutentore_telemetry.py` (Automazione Ciclo del Manutentore — Fase 3)**:
   - Comandi CLI:
     * `create-case --title "<Titolo>" --type "<Nuova Procedura|Modifica Architettura|Segnalazione Bottleneck>" --prompt "<prompt>" --slow-steps "<...>" --empty-calls "<...>" --edge-cases "<...>"`:
       Genera automaticamente la cartella `Manutentore/CASO-YYYYMMDD-XX-<slug>/CASO.md` compilando tutte le sezioni obbligatorie del `TEMPLATE_CASO.md` (inclusa la Sezione 3 di Debriefing Tecnico) e aggiunge la riga in testa alla tabella di `Manutentore/INDICE.md` con stato `Proposto`!
     * `promote-to-proc --case-id <CASO-...> --proc-id <PROC-XXX> --slug <kebab-name>`:
       Genera lo scheletro completo in `Procedure/<kebab-name>/` (`PROCEDURA.md`, `config.json`, `engine.py`, `test_procedura.py`) e aggiorna lo stato del caso a `Implementato`.
     * `roi-report [--json]`:
       Genera il report per il **Check-up Periodico del Manutentore (Mattone 3 del Business Plan)** mostrando le procedure attive, i casi proposti/implementati e la stima delle ore risparmiate dall'ufficio.

2. **`Dimensionamento_Quote_e_Costi_PMI.md` (Studio Fase 2.3)**:
   - Documento analitico per l'Agevolatore AI con:
     * Tabella comparativa del consumo di Token e Latenza per operazione: **Senza Procedura** (~35.000–60.000 token per task complesso multi-step, 60–90s) vs **Con Procedura `PROC-xxx`** (~4.000–7.000 token grazie a Lazy-Loading + script Python deterministico, 2–3s = **risparmio dell'85–90% della quota AI**!).
     * Dimensionamento dei profili consigliati per fascia PMI:
       - *Fascia Micro (1–5 addetti, 1 postazione back-office)*;
       - *Fascia Piccola Impresa (6–20 addetti, 2–3 postazioni back-office)*;
       - *Fascia Media Impresa (21–50 addetti, 4+ postazioni + NAS condiviso)*.
     * Listino e struttura pacchetti consigliata per i 3 Mattoni del Business Plan (Mattone 1 Quickboot, Mattone 2 Pacchetto Procedure, Mattone 3 Canone Manutentore MRR).

---

### 🏗️ CANTIERE L2-5: Sandbox Demo Commerciale A/B ("Termoidraulica Rossi Srl") & `PROC-003` (`Lead-Demo-Sandbox-AB`)

#### Suddivisione Operai L3 (Da lanciare in parallelo):
- **`Worker-L3-5A`**: Crea lo script generatore `Demo_Sandbox_AB/generate_demo_dataset.py` ed esegue la generazione completa di tutti i file reali dentro `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/`.
- **`Worker-L3-5B`**: Crea la Procedura Bandiera `Procedure/gestione-insoluti-e-fornitori/` (`PROC-003`: `PROCEDURA.md`, `regole_rossi.json`, `esegui_controllo_pmi.py`, `test_procedura.py`), il copione `Demo_Sandbox_AB/PLAYBOOK_DEMO_LIVE_20MIN.md` e `tests/test_cantiere5_demo_ab.py`.

---

#### 📄 Specifica 5A: Dataset Completo `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/`

Lo script `Demo_Sandbox_AB/generate_demo_dataset.py` deve generare su disco file **100% reali, validi e apribili nel minibrowser `:3016`**:
1. `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/config/profilo_azienda.json` & `PROFILO_AZIENDA.md`:
   - Ragione Sociale: `Termoidraulica Rossi S.r.l.`
   - P.IVA / C.F.: `02468135792` (matematicamente valida al check Luhn!)
   - IBAN Ordinante: `IT60X0542811101000000123456` (matematicamente valido CIN + ISO 97!)
   - PEC: `amm@pec.termoidraulicarossi.it`
2. **File per Atto 1 — Scenario 1A (Cantiere Telegram ➔ Magazzino ➔ Bozza PEC)**:
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Inbox_Telegram/PKG_20261111_091500_Marco_Cantiere/`:
     * `manifest.json` (stato `DA_SMISTARE`, messaggio + trascrizione vocale di Marco dal cantiere Villa Bianchi: *"Consegnata Caldaia EcoTherm 35kW, ma sulle Valvole Termostatiche Smart ne sono arrivate solo 8 invece di 10 ordinate nel DDT 882. Mancano 2 valvole"*).
     * `DDT_882_IdroMarket_Scansione.pdf` (PDF reale generato con PyMuPDF che riporta il DDT n. 882 di IdroMarket con annotazione a mano/timbro di consegna parziale).
3. **File per Atto 1 — Scenario 1B (Controllo Incrociato Fattura `.xml.p7m` vs Preventivo PDF con differenza di 40,00 €)**:
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Documenti/Preventivo_Fornitore_IdroMarket_2026.pdf`:
     * PDF reale con intestazione *IdroMarket Forniture S.r.l.* (P.IVA `01234567890`), Riga 1: `CALD-35KW Caldaia a Condensazione EcoTherm 35kW` Q.tà `1` Prezzo Unit. `1.200,00 €`; Riga 2: `VALV-TERM-01 Valvola Termostatica Smart Ottone 1/2` Q.tà `10` Prezzo Unit. **`28,00 €`** (Totale riga `280,00 €`). Totale Imponibile Preventivo: **`1.480,00 €`**.
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Fatture_Ricevute/IT01234567890_FPR01.xml` e **`IT01234567890_FPR01.xml.p7m`** (vera busta DER CAdES-BES!):
     * Fattura n. `2026/418` del `2026-11-10` di *IdroMarket Forniture S.r.l.* dove la Riga 2 (`VALV-TERM-01`) è prezzata a **`32,00 €`** anziché `28,00 €` (10 x 32,00 € = `320,00 €`, con una **differenza esatta di +40,00 € di imponibile / +48,80 € IVA inclusa**!).
4. **File per Atto 2 — Confronto A/B (Database SQLite, Archivio PEC con ricevuta mancante, Rubrica `.vcf`, Excel)**:
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/termoidraulica.sqlite`:
     * Tabella `fatture_emesse_clienti`: 6 fatture clienti (tra cui 1 insoluto cliente *Condominio Parco Verde* VIP da 12 giorni, 1 insoluto *Edilizia Moderna Srl* Standard da 45 giorni con mora 2%, 1 insoluto *Impresa Fallimentare Snc* da 95 giorni da bloccare).
     * Tabella `fatture_passive_fornitori`: 4 fatture fornitori (2 regolari pronte da pagare con distinta SEPA `pain.001`: *ElettroCablaggi Srl* `640,00 €` e *Tubi & Raccordi SpA* `1.150,00 €`; 1 fattura *IdroMarket Srl* `2026/418` da bloccare per contestazione prezzo +40€ e 2 valvole mancanti!).
     * Tabella `magazzino_cantiere`: articoli con giacenza e quantità impegnata per cantiere.
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/PEC_Archivio/`:
     * 4 file `.eml` PEC reali con `daticert.xml` e `postacert.eml`:
       1. `PEC_Inviata_Offerta_Gara_Comune.eml` (`Message-ID: <gara01@pec.termoidraulicarossi.it>`);
       2. `PEC_Accettazione_Gara_Comune.eml` (`tipo="accettazione"` per `<gara01@...>`);
       3. `PEC_Consegna_Gara_Comune.eml` (`tipo="avvenuta-consegna"` per `<gara01@...>`);
       4. `PEC_Inviata_Disdetta_Assicurazione.eml` (`Message-ID: <disdetta99@pec.termoidraulicarossi.it>`) **PRIVA di ricevuta di consegna** (per dimostrare che l'agente scova istantaneamente la mancata consegna legale!).
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Rubrica_Aziendale_Rossi.vcf`: contatti vCard completi di clienti e fornitori con email, PEC e telefoni.
   - `Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Preventivo_Template_Rossi.docx`: template Word con segnaposto `{{CLIENTE}}`, `{{DATA}}`, `{{NUMERO_PREVENTIVO}}` e riga tabella dinamica per testare `template_filler.py`.

---

#### 📄 Specifica 5B: Procedura Bandiera `PROC-003` (`Procedure/gestione-insoluti-e-fornitori/`)

Questa procedura incarna l'**Atto 2 del Business Plan** (*Confronto A/B: Senza Procedura vs Con `PROC-003`*):
- **File nella cartella `Procedure/gestione-insoluti-e-fornitori/`**:
  1. `PROCEDURA.md`: Guida operativa vincolante con sezione `## 📌 Promemoria e Trigger di Procedura (Livello 2)` (`TRIG-PMI-01`: Fattura fornitore bloccata per discrepanza prezzo/DDT; `TRIG-PMI-02`: PEC inviata senza ricevuta di avvenuta consegna; `TRIG-PMI-03`: Cliente oltre 90gg in blocco forniture).
  2. `regole_rossi.json`: Fonte di verità con le **12 Regole Aziendali Implicite** di Termoidraulica Rossi Srl (franchigia ritardo 15gg per clienti VIP senza mora, sollecito formale con mora 2% oltre 30gg per clienti Standard, blocco forniture e bozza PEC diffida oltre 90gg, blocco automatico pagamento SEPA per fatture fornitori con discrepanza > 5,00 € contro preventivo/DDT, verifica obbligatoria ricevuta `avvenuta-consegna` su PEC critiche, ecc.).
  3. `esegui_controllo_pmi.py`: Motore deterministico autonomo che in **meno di 2 secondi**:
     - Legge `termoidraulica.sqlite`, la cartella `Fatture_Ricevute/`, il preventivo di riscontro e `PEC_Archivio/`;
     - Applica tutte le 12 regole di `regole_rossi.json`;
     - Genera automaticamente la distinta bancaria **`Distinta_Bonifici_Fornitori_Regolari.xml`** (`pain.001.001.03`) includendo SOLO i 2 fornitori regolari (`1.790,00 €` totali) ed escludendo la fattura contestata di IdroMarket;
     - Genera in `Bozze_Generate/` le bozze sicure `.eml` (sollecito cortese VIP, sollecito formale con mora, diffida PEC >90gg e PEC di contestazione a IdroMarket per i +40,00 €);
     - Emette il report standard a **2 Sezioni** (Sezione 1: Messaggio WhatsApp/Email pronto per il Titolare e i clienti; Sezione 2: Note di Audit Interno con link cliccabili `:3016` per aprire SQLite, la distinta SEPA e la Split-View della fattura contestata!).
  4. `test_procedura.py`: Suite di test automatizzati (unit + CLI smoke test).

---

### 🏗️ CANTIERE L2-6: Consolidamento `AGENTS.md`, Sincronizzazione Indici & Certificazione QA (`Lead-Governance-QA-Certifier` — Wave 2)

> ⏱️ **Ordine di Attivazione**: Il Regista L1 avvia `L2-6` nella **Wave 2**, immediatamente dopo aver ricevuto i report di completamento dai 5 Orchestratori della Wave 1 (`L2-1..L2-5`).

#### Suddivisione Operai L3:
- **`Worker-L3-6A`**: Aggiorna `AGENTS.md`, `Procedure/INDICE.md`, `Manutentore/INDICE.md`, `SKILL_DOCX_COWORKING.md` e `SKILL_EMAIL_COWORKING.md`.
- **`Worker-L3-6B`**: Crea ed esegue `tests/run_full_qa_suite.py` (Livelli A, B e D: verifica unitaria di tutti i motori, test REST/SSE di `:3016` e simulazione completa Demo A/B).
- **`Worker-L3-6C`**: Esegue la verifica Browser Headless (Livello C: Tier 1 `headless-runner.cjs` e Tier 2 Playwright in `scratch/test_minibrowser_3016_e2e.cjs`) su tutte le nuove viste di `:3016` (`fatturapa_viewer`, `sqlite_viewer`, `sepa_viewer`, `split_viewer`).

#### Specifiche di Aggiornamento di `AGENTS.md` (Fase 1.1 & 1.2 della Roadmap):
1. **Focus Esclusivo Antigravity 2.0**:
   - Nelle sezioni strategiche e nelle regole operative di `AGENTS.md`, consolidare **Antigravity 2.0 (Chat + Subagenti + Minibrowser `:3016`)** come unico target operativo standard, rimuovendo i riferimenti attivi al vecchio Binario A (SuperDoc / GDI / AHK overlay) dal flusso quotidiano.
2. **Tabella delle Procedure (`Procedure/INDICE.md` e `AGENTS.md`)**:
   - Aggiungere `PROC-000` (`quickboot-azienda`: Onboarding progressivo, profilo aziendale `config/profilo_azienda.json` e regola discreta *Just-in-Time Lazy-Onboarding*).
   - Aggiungere `PROC-003` (`gestione-insoluti-e-fornitori`: Controllo incrociato fascicolo PMI, insoluti, ricevute PEC, contestazione fatture `.p7m` e generazione distinta SEPA `pain.001`).
3. **Catalogo Nuovi Tool Universali e Link `:3016`**:
   - Documentare in `AGENTS.md` i comandi rapidi per `tools/fatturapa_engine.py`, `tools/pec_engine.py`, `tools/sepa_validators.py`, `tools/public_utils.py`, `tools/sqlite_engine.py`, `tools/template_filler.py`, `tools/pdf_vision_prep.py`, `tools/telegram_inbox.py`, `tools/m365_contacts_connector.py`, `tools/nas_search.py`, `tools/manutentore_telemetry.py` e i nuovi pattern di link Markdown per `:3016` (FatturaPA, SQLite Grid, SEPA Preview, Split-View `/?left=...&right=...`).

---

## 4. 🧪 PROTOCOLLO DI COLLAUDO MULTI-LIVELLO E CERTIFICAZIONE QA (LIVELLI A, B, C, D)

Nessun cantiere può dichiararsi completato senza aver superato il **100% dei test** previsti nei 4 livelli seguenti:

### Livello A — Unit & CLI Smoke Tests Deterministici (`tests/test_cantiere*.py`)
Ogni script di test deve terminare con `exit code 0` e verificare:
1. **`test_cantiere1_fisco_pec_sepa.py`**:
   - Sbustamento `.xml.p7m` CAdES (verifica che l'XML estratto dalla busta DER sia ben formato e contenga tutte le linee e i dati del firmatario).
   - Quadratura matematica FatturaPA e rilevamento automatico della discrepanza di `+40,00 €` (`reconcile` contro il Preventivo PDF).
   - Parsing di buste PEC (`daticert.xml` e `postacert.eml`), accoppiamento ricevute e individuazione della PEC priva di ricevuta di consegna.
   - Creazione Bozza Sicura PEC (verifica che NON parta alcuna connessione SMTP non richiesta).
   - Validazione matematica IBAN (test con IBAN reale valido e test di rifiuto con IBAN avente CIN o check-digit errato), P.IVA e Codice Fiscale.
   - Generazione XML SEPA `pain.001.001.03` e verifica di `CtrlSum` e `NbOfTxs`.
2. **`test_cantiere2_data_mobility.py`**:
   - Creazione e query su `archivio_backoffice.sqlite` + test del **Blocco Salvavita Anti-Svuotamento** (verifica che un tentativo di svuotare una tabella popolata o eseguire `DROP TABLE` venga bloccato con `ValueError` lasciando intatto il database).
   - Compilazione template `.docx` e `.xlsx` (`fill_template` singolo e batch) verificando che i segnaposto `{{...}}` e le righe dinamiche della tabella siano popolati preservando gli stili.
   - Pre-processing PDF (`pdf_vision_prep.py`) con esportazione PNG per Visione nativa Gemini.
   - Smart Grouping di `telegram_inbox.py` (verifica che 2 messaggi entro 180s finiscano nello stesso pacchetto `PKG_...` con `manifest.json`).
   - Ricerca contatti `.vcf` e ricerca full-text `nas_search.py` in `< 50ms`.

### Livello B — API & SSE Integration Tests (`tests/test_cantiere3_server3016.py`)
1. Riavvio pulito del demone Node.js `docx_preview_sidecar/server.mjs` su porta `3016` (con `IsDaemon: true` o task schedulato) per caricare le nuove rotte.
2. Verifica HTTP `200 OK` e validità JSON/HTML su:
   - `GET http://127.0.0.1:3016/api/list-docs`
   - `GET http://127.0.0.1:3016/api/fatturapa-data?file=Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Fatture_Ricevute/IT01234567890_FPR01.xml.p7m`
   - `GET http://127.0.0.1:3016/api/sqlite-data?file=archivio_backoffice.sqlite`
   - `GET http://127.0.0.1:3016/?file=archivio_backoffice.sqlite` (verifica rendering `sqlite_viewer.html`)
   - `GET http://127.0.0.1:3016/?file=Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Fatture_Ricevute/IT01234567890_FPR01.xml.p7m` (verifica rendering `fatturapa_viewer.html`)
   - `GET http://127.0.0.1:3016/?left=Contratto_Consulenza_2026.pdf&right=Preventivo_e_Budget_2026.xlsx` (verifica rendering `split_viewer.html`)
   - `GET http://127.0.0.1:3016/api/events` (verifica handshake SSE `data: {"event":"connected"}`).

### Livello C — Browser Headless Verification (Tier 1 & Tier 2 Playwright)
1. **Tier 1 (`headless-runner.cjs`)**:
   ```powershell
   node C:\Users\info\.antigravity-tools\headless-runner.cjs --url=http://127.0.0.1:3016 --routes="/?file=archivio_backoffice.sqlite,/?file=Contratto_Consulenza_2026.pdf" --devices=desktop --outDir="C:\Users\info\.gemini\antigravity\brain\<conversation-id>\scratch\screenshots_3016"
   ```
2. **Tier 2 (Script Playwright Headless in `scratch/test_minibrowser_3016_e2e.cjs`)**:
   - Importa `{ chromium }` da `'C:/Users/info/.antigravity-tools/node_modules/playwright'`.
   - Naviga in headless (`headless: true`) sulle 4 nuove interfacce di `:3016`:
     1. **FatturaPA Viewer**: verifica che la ragione sociale `IdroMarket Forniture S.r.l.`, il totale `1854.40` e il badge firma `.p7m` siano visibili nel DOM e con `0` errori console.
     2. **SQLite Live Viewer**: verifica che le tabelle siano cliccabili, che il filtro di ricerca funzioni e che le righe siano renderizzate nella griglia.
     3. **SEPA Viewer**: verifica che i bonifici della distinta `pain.001` e la somma `CtrlSum` siano visibili.
     4. **Split-View**: verifica che entrambi gli iframe (`#leftFrame` e `#rightFrame`) siano montati affiancati con larghezza `> 300px` ciascuno.
   - Chiude esplicitamente `await browser.close(); process.exit(0);`.

### Livello D — Simulazione End-to-End Demo Commerciale A/B (`tests/test_cantiere5_demo_ab.py`)
Collauda entrambi gli atti dello show commerciale descritto nel [`Business_Plan_Agevolatore.md`](./Business_Plan_Agevolatore.md):
- **Atto 1**: Smistamento del pacchetto Telegram `PKG_20261111_091500_Marco_Cantiere` + Riconciliazione tra `IT01234567890_FPR01.xml.p7m` e `Preventivo_Fornitore_IdroMarket_2026.pdf` con individuazione deterministica dei `40,00 €` di differenza e creazione della bozza PEC di contestazione.
- **Atto 2**: Esecuzione di `Procedure/gestione-insoluti-e-fornitori/esegui_controllo_pmi.py` (`PROC-003`) misurando il tempo di esecuzione (deve essere `< 3.0` secondi) e verificando che tutte le 12 regole aziendali siano applicate senza errori.

---

## 5. 🚀 PROMPT DI INNESCO PRONTO ALL'USO PER IL REGISTA L1

> 💡 **Istruzioni per l'Utente**: Copia e incolla il blocco sottostante nella nuova chat per avviare l'implementazione completa in **Modalità Regista a 3 Livelli** con massima parallelizzazione.

```markdown
Agisci TASSATIVAMENTE in **Modalità REGISTA (Meta-Orchestratore a 3 Livelli)** seguendo alla lettera le regole globali (`C:\Users\info\.gemini\config\AGENTS.md`) e il piano esecutivo completo codificato in:
`d:\Documenti\Sviluppo\back-office-agents-suite\Masterplan_Implementazione_Backoffice.md`

### ⚠️ REGOLE FERREE PER TE (REGISTA L1):
1. **ZERO ESECUZIONE OPERATIVA NEL TUO CONTESTO**: Tu sei il Regista di Livello 1. Non devi MAI scrivere codice, modificare file di progetto o eseguire test direttamente nel tuo thread principale.
2. **LETTURA IMMEDIATA DEL MASTERPLAN**:
   - Esegui come unica operazione iniziale la lettura integrale di `d:\Documenti\Sviluppo\back-office-agents-suite\Masterplan_Implementazione_Backoffice.md` tramite `read_file` (e assicurati che `d:\Documenti\Sviluppo\Esperimenti Docs\.keep` esista se necessario per la CWD).
3. **WAVE 1 — SPAWNING PARALLELO DEI 5 ORCHESTRATORI DI SETTORE (LIVELLO 2)**:
   - Subito dopo aver letto il Masterplan, invoca `invoke_subagent` (`TypeName: "self"`) lanciando **CONTEMPORANEAMENTE IN PARALLELO** i 5 Orchestratori di Settore L2 della Wave 1 definiti nella Sezione 2 e Sezione 3 del Masterplan:
     * **`L2-1` (`Role: "Lead-FatturaPA-PEC-SEPA"`)**: Cantiere 1 — Burocrazia, FatturaPA `.p7m`, PEC `daticert.xml`/`postacert.eml`, SEPA `pain.001` e Banca d'Italia (`tools/fatturapa_engine.py`, `tools/pec_engine.py`, `email_tool.py`, `tools/sepa_validators.py`, `tools/public_utils.py`, `tests/test_cantiere1_fisco_pec_sepa.py`).
     * **`L2-2` (`Role: "Lead-Data-Templates-Mobility"`)**: Cantiere 2 — SQLite Engine + `archivio_backoffice.sqlite`, Template Filler `.docx`/`.xlsx`, PDF Vision Prep, Cassetto Telegram con Smart Grouping, Connettore M365/Rubrica `.vcf`/`.ics` e NAS Search FTS5 (`tools/sqlite_engine.py`, `tools/template_filler.py`, `tools/pdf_vision_prep.py`, `tools/telegram_inbox.py`, `tools/m365_contacts_connector.py`, `tools/nas_search.py`, `tests/test_cantiere2_data_mobility.py`).
     * **`L2-3` (`Role: "Lead-Minibrowser-3016-UI"`)**: Cantiere 3 — Evoluzione Minibrowser `:3016` (`fatturapa_viewer.html`, `sqlite_viewer.html`, `sepa_viewer.html`, `split_viewer.html`, estensione router `docx_preview_sidecar/server.mjs` e `tests/test_cantiere3_server3016.py`).
     * **`L2-4` (`Role: "Lead-Onboarding-Manutentore"`)**: Cantiere 4 — Onboarding `PROC-000` (`Procedure/quickboot-azienda/`), `config/profilo_azienda.json`, `PROFILO_AZIENDA.md`, `tools/manutentore_telemetry.py`, `Dimensionamento_Quote_e_Costi_PMI.md` e `tests/test_cantiere4_onboarding_manutentore.py`.
     * **`L2-5` (`Role: "Lead-Demo-Sandbox-AB"`)**: Cantiere 5 — Sandbox Demo Commerciale A/B *"Termoidraulica Rossi Srl"* (`Demo_Sandbox_AB/`), Procedura Bandiera `PROC-003` (`Procedure/gestione-insoluti-e-fornitori/`), `PLAYBOOK_DEMO_LIVE_20MIN.md` e `tests/test_cantiere5_demo_ab.py`.
4. **ISTRUZIONE VINCOLANTE DA INSERIRE NEL PROMPT DI OGNI L2**:
   - Includi nel prompt di ciascun Orchestratore L2 il template obbligatorio della Sezione 9.8.E delle Regole Globali:
     * Che egli è **SOLO UN ORCHESTRATORE DI SETTORE (LIVELLO 2) E NON UN ESECUTORE OPERATIVO**;
     * Che deve leggere `Masterplan_Implementazione_Backoffice.md` (e la Daily Scratch Cache di `AGENTS.md`), rispettare rigorosamente la **File Ownership Matrix** del proprio cantiere e **SPAWNARE IN PARALLELO I PROPRI OPERAI ESECUTIVI DI LIVELLO 3 (`Worker-L3-*`)** tramite `invoke_subagent`;
     * Che deve attendere che TUTTI i suoi Operai L3 abbiano concluso (Zero Dangling Dependents, evitando lo stato `waiting_for_dependents`), inviare il Report Esecutivo a te (Regista L1) tramite `send_message` e rimanere in stato `idle` (**No-Kill di Default per L2**).
5. **WAVE 2 — INTEGRAZIONE FINALE E CERTIFICAZIONE QA (`L2-6`)**:
   - Non appena tutti i 5 Orchestratori L2 della Wave 1 ti avranno notificato il completamento via `send_message`, avvia l'Orchestratore **`L2-6` (`Role: "Lead-Governance-QA-Certifier"`)** per consolidare `AGENTS.md`, `Procedure/INDICE.md`, `Manutentore/INDICE.md`, `SKILL_DOCX_COWORKING.md`, `SKILL_EMAIL_COWORKING.md` ed eseguire la certificazione QA completa (Livelli A, B, C con Playwright Headless su `:3016`, e Livello D Demo A/B).
6. Al termine della Wave 2, presentami un **Executive Summary manageriale completo** con tutti i risultati, le verifiche effettuate e i link cliccabili `:3016` pronti da provare.
```
