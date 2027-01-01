---
name: installazione-backoffice
description: Master skill di configurazione, provisioning cloud e installazione per l'ecosistema Back-Office Agents su Antigravity 2.0 Standalone (Unified Back-Office Suite :3016 con Google Docs/Sheets integrati, Sidecar REST :3055, Gmail, Provider IMAP/SMTP standard come Netsons/Aruba, Cassetto Telegram e integrazione nativa Windows 11 con Sidecar Bridge, Sparse Package e demone AHK v2). Include playbook 100% automatizzato via ChromeBackOffice :9223 (profilo Chrome dedicato persistente via CDP/Playwright; vietato browser interno harness su siti autenticati) per Google Cloud Console & OAuth production, provisioning IMAP/SMTP, architettura di isolamento token/credenziali e smoke test di collaudo.
---

# Master Skill: Installazione & Provisioning "Back-Office Agents"

> [!TIP]
> **Percorso Rapido Beta-Tester (Split Installer GUI + Prima Chat)**:
> 1. **Infrastruttura Windows** (prerequisiti `winget`, clone repo, scaffold utente, dipendenze Python/Node/Playwright/ONNX, integrazioni Windows): esegui **`Installa_BackOffice.cmd`** (`installer/setup_wizard.ps1`).
> 2. **Prima Chat in Antigravity** (profilo azienda `SYS-000`, OAuth Google su `ChromeBackOffice :9223`, Email/PEC nel Vault, Telegram, QR WhatsApp/Telegram Web, smoke test): usa la guida snella [`SKILL_ONBOARDING_PRIMA_CHAT.md`](./SKILL_ONBOARDING_PRIMA_CHAT.md).
> Questa Master Skill resta il riferimento completo per provisioning avanzato, deploy PMI e troubleshooting.

Questa Master Skill definisce la procedura operativa, standardizzata e a prova di errore per il provisioning e la messa in opera dell'ecosistema **Back-Office Agents** su **Antigravity 2.0 Standalone** su qualsiasi **nuovo PC Windows** e con qualsiasi **nuovo account Google**.

---

## 1. 🏛️ Identità del Progetto & Architettura Hub & Spoke

L'ecosistema **Back-Office Agents** è una piattaforma di agenti cooperativi per il lavoro d'ufficio e back-office (scrittura documenti Word/Excel/PDF, FatturaPA/SEPA, SQLite live, gestione fogli e documenti cloud, posta elettronica ordinaria/PEC, agenda calendario e cassetto mobile Telegram).

### 1.1 Modello Architetturale "Hub & Spoke"
- **Master Skill (Hub di Provisioning)**: Questo documento (`SKILL_INSTALLAZIONE_BACKOFFICE.md`) rappresenta il punto unico di configurazione dell'ambiente, gestione delle credenziali di sistema, configurazione cloud, setup dei demoni locali (`:3016`, `:3055`) e integrazione nativa con Windows 11.
- **Skill Operative (Spoke sul Campo)**: Le skill specializzate che governano le interazioni quotidiane a quattro mani tra agente e utente:
  1. [`SKILL_DOCX_COWORKING.md`](./SKILL_DOCX_COWORKING.md): Unified Back-Office Suite su **Antigravity 2.0 Standalone** (HTTP `:3016`, 9 moduli integrati + Split-View + `launcher.html`, motori OOXML/openpyxl/PyMuPDF, `tools/template_filler.py`, SSE Hot-Reload, `antigravity_sidecar_bridge.mjs` e schede Artifacts).
  2. [`SKILL_GDOCS_COWORKING.md`](./SKILL_GDOCS_COWORKING.md): Lavoro su Google Docs e Google Slides via plugin CLI `/gdocs`, Google Docs Cloud A4 integrato in `:3016` ed eventi SSE.
  3. [`SKILL_GSHEETS_COWORKING.md`](./SKILL_GSHEETS_COWORKING.md): Gestione dati su Google Sheets via plugin `/gsheets`, Cloud Grid integrata in `:3016` e protocollo *Detached OAuth (Idle & Wakeup)*.
  4. [`SKILL_GMAIL_COWORKING.md`](./SKILL_GMAIL_COWORKING.md): Core engine per caselle Google Workspace (`@gmail.com`), allegati e principio *Bozze Sicure*.
  5. [`SKILL_EMAIL_COWORKING.md`](./SKILL_EMAIL_COWORKING.md): Hub universale per la posta elettronica collaborativa (Gmail API + Provider IMAP/SMTP standard Netsons, Aruba, cPanel e PEC con `daticert.xml`).
  6. [`SKILL_GCALENDAR_COWORKING.md`](./SKILL_GCALENDAR_COWORKING.md): Coworking su Google Calendar via doppio binario (Fast REST `:3055` e CLI `gcalendar`), agenda di oggi e appuntamenti con token permanente a vita.
  7. [`SKILL_COMPUTER_USE_COWORKING.md`](./SKILL_COMPUTER_USE_COWORKING.md): Computer Use Windows unificato v2.2.0 — **6 Tool Eager `cu_*`** (`cu_observe`, `cu_inspect`, `cu_run`, `cu_screenshot`, `cu_script`, `cu_watch`) via `.agents/plugins/computer-use/`: **Vision** (`cu_observe` con `exclude_harness` e `include_suite` per `:3016` + `nas_search`, `cu_screenshot` multi-monitor/crop), **Level 0C COM/JSX/DeepLink** (`cu_script`) e **Automazione Desktop Zero-Focus** (`IUIAutomation2::AutoSetFocus = 0`, UIA diff-first, DSL `ops` v2 con `expect`/`wait_el`, OCR locale WinRT, sensore `cu_watch` e telemetria anti-allucinazione).
  8. [`SKILL_TELEGRAM_BRIDGE.md`](./SKILL_TELEGRAM_BRIDGE.md): Architettura Split Poller (`tools/telegram_poller.py` + `tools/telegram_bridge.py`), Staffetta **Cloud Automations + Cloudflare KV** (`tools/telegram_shift_relay.py`, Opzione C), controllo accessi (`telegram_users_manager.py`), cassetto mobile (`telegram_inbox.py`) e fallback Keep-Alive locale (`agy_keepalive.py`).
  9. [`SKILL_TOOLS_CONTABILITA_UTILITY.md`](./SKILL_TOOLS_CONTABILITA_UTILITY.md): Prontuario CLI per moduli deterministici (`fatturapa_engine.py`, `sepa_validators.py`, `public_utils.py`, `sqlite_engine.py`, `m365_contacts_connector.py`, `nas_search.py`, `bacheca_manager.py`, `user_repo_git.py`, `workspace_paths.py`, `dock_control.py`, `chrome_backoffice.py`, `manutentore_telemetry.py`).
  10. [`SKILL_MEMORIA_OPERATIVA.md`](./SKILL_MEMORIA_OPERATIVA.md): Motore di Memoria Operativa Minimalista & Ricerca Ibrida Locale (`tools/memory_manager.py` con SQLite FTS5 + vettori ONNX `fastembed`, piramide 7g/4s/M, `knowledge.json`, specchio `MEMO.md`, sospesi in `todo_manager.py`) + Auto-Procedure 3-peat (`tools/auto_procedure_manager.py`).

```mermaid
graph TD
    subgraph HUB ["🎯 MASTER HUB (Provisioning & Configurazione)"]
        MASTER["SKILL_INSTALLAZIONE_BACKOFFICE.md<br/>• Provisioning GCP & OAuth Automatizzato<br/>• Provisioning IMAP/SMTP Netsons/Aruba/cPanel<br/>• Demoni :3016 / :3055 & Integrazione Win11"]
    end

    subgraph SPOKES ["⚡ SPOKE OPERATIVI (Daily Coworking)"]
        S_DOCX["SKILL_DOCX_COWORKING.md<br/>• Unified Suite HTTP :3016 (9 Moduli + Launcher)<br/>• Deep XML Cloning & template_filler.py<br/>• Auxiliary Pane & Sidecar Bridge"]
        S_GDOCS["SKILL_GDOCS_COWORKING.md<br/>• Plugin /gdocs CLI<br/>• Google Slides & Cloud A4 in :3016<br/>• Sync Bidirezionale SSE"]
        S_GSHEETS["SKILL_GSHEETS_COWORKING.md<br/>• Plugin /gsheets CLI<br/>• Detached OAuth Protocol<br/>• Cloud Grid in :3016"]
        S_EMAIL["SKILL_EMAIL_COWORKING.md<br/>• Posta Elettronica Universale & PEC<br/>• Gmail API + IMAP/SMTP Netsons/Aruba<br/>• Principio 'Bozze Sicure' Unificato"]
        S_GCAL["SKILL_GCALENDAR_COWORKING.md<br/>• Google Calendar Coworking<br/>• Fast REST :3055 & CLI gcalendar<br/>• Agenda Oggi & Appuntamenti"]
    end

    subgraph INFRA ["🛠️ INFRASTRUTTURA & MOTORI CONDIVISI"]
        GCP["Google Cloud APIs<br/>(Gmail, Docs, Drive, Sheets, Slides, Calendar)"]
        IMAP_SMTP["Server IMAP / SMTP<br/>(Netsons, Aruba, cPanel, PEC)"]
        SIDECAR["server.mjs (:3016 con Cloud integrato) + docs_sidecar.py (:3055)<br/>antigravity_sidecar_bridge.mjs & SSE Broker"]
        WIN11["Integrazione Windows 11 & Chat<br/>Sparse Package + SendTo + ahk_suite (v2) + .agents/rules"]
        TOKENS["Credenziali & Token Isolati<br/>gmail_token.json / email_accounts.json / token.json / gcalendar"]
    end

    MASTER -->|Genera & Inizializza| SPOKES
    SPOKES -->|Utilizzano| INFRA
    GCP -->|Autenticazione OAuth| TOKENS
    IMAP_SMTP -->|Configurazione & Env| TOKENS
    TOKENS -->|Consumi Offline| SIDECAR
    WIN11 -->|Apertura 1-Click in Auxiliary Pane| SIDECAR
```

---

## 1.2 📋 Panoramica Account, Canali Connessi & Trasparenza Cliente (Briefing Pre-Installazione)

> [!IMPORTANT]
> **Da condividere con il cliente PRIMA di avviare il provisioning** (rispecchiato 1:1 nello **Step 0** dell'Installer GUI `Installa_BackOffice.cmd`): oltre all'account Google già necessario per Antigravity (con piano **Google AI Pro / Ultra** se usa il Remote/Telegram), chiarire sempre **cosa verrà creato a suo nome**, **a quali canali si connette la suite** e la differenza tra **permessi tecnici (R/W)** e **guardrail operativi (*Safe Drafts*)**.

### A. Account e servizi creati / attivati a nome del cliente
1. **Progetto Google Cloud (GCP — gratuito, App OAuth "In Produzione")** — **Obbligatorio**:
   - Serve per le **anteprime live di Google Docs & Google Sheets** nella Finestra di anteprima (`:3016`, `token.json` via `auth_gdocs.py` con scope `documents`, `spreadsheets`, `drive`, `presentations`) e per il **Sensore Calendario del Watcher** (`calendar_token.json` via `auth_gcalendar.py`).
   - Impostando lo stato di pubblicazione su **"In produzione"** (*Publish App*), il `refresh_token` diventa **permanente a vita** (zero scadenza a 7 giorni).
2. **Account GitHub gratuito** — **Obbligatorio per backup automatico e Antigravity Remote**:
   - Registrabile con *"Continue with Google"*. Ospita il repository **privato** `back-office-utente-<slug>` (profilo aziendale, archivi, procedure, memoria, Vault cifrato `secrets.enc`) + Deploy Key SSH RW dedicata al PC.
3. **Account Cloudflare gratuito** — **Obbligatorio per Bot Telegram / accesso email da VM remota**:
   - Registrabile con *"Continue with Google"* (€0/mese, zero carta di credito). Ospita il Worker Mail Bridge con storage stato predefinito **Durable Object SQLite `BridgeStateDO` (`BRIDGE_STATE_DO`)** per il Presence Lease (zero notifiche doppie PC↔Telegram; Piano Free: 100.000 righe scritte/giorno). *(In Fase 1 può essere ospitato sul tenant dell'Agevolatore, esplicitandolo nell'incarico/DPA GDPR.)*
4. **Bot Telegram dedicato (`@BotFather`)** — *Opzionale (assistente da smartphone)*:
   - Intestato all'account Telegram del cliente, con whitelist utente e 4 Automazioni Remote (`08:00 / 12:00 / 16:00 / 20:00`).
5. **Verifica in 2 passaggi Google (2FA) + App Password Gmail (16 caratteri)** — *Se usa `@gmail.com`*:
   - Abilita l'Email Watcher in background a 0 token via IMAP senza scadenza.
6. **Chiave di cifratura del Vault (`config/secrets.key`)** — *Automatica*:
   - Chiave AES-256 che resta solo sul PC del cliente e nello Setup Script di Antigravity Remote (mai committata in chiaro su GitHub).

### B. Cosa fa il Sensore Calendario del Watcher (`tools/watcher/sensors/calendar_sensor.py`, 0 token LLM)
Monitora in sola lettura Google Calendar in background senza consumare token LLM e attiva 4 funzioni:
- **Meeting-Aware DND**: rileva se è in corso una riunione e mette automaticamente in pausa le notifiche non urgenti;
- **Pre-Meeting Briefing**: prima di un appuntamento riconosciuto nella rubrica/ToDo/preventivi/memoria locale prepara un riepilogo contestuale;
- **Avvisi conflitti orari**: segnala sovrapposizioni `>= 5 min` nelle prossime 24h;
- **Task automatici `[AI]` / `#ai`**: trasforma eventi taggati `[AI]` o `#ai` in attività guidate (sempre nel rispetto di *Safe Drafts*).

### C. Componenti e canali collegati in automatico
- **Comuni a quasi tutti gli utenti**: **Google Workspace** (Gmail, Drive + Drive for Desktop `G:\`, Docs, Sheets, Slides, Calendar), **Email aziendali & PEC** (IMAP/SMTP multi-account), **WhatsApp Web** e **Telegram Web** (sessioni persistenti su profilo isolato `ChromeBackOffice :9223`), **File locali Windows & eventuale NAS/SMB** (indice locale FTS5), **Desktop Windows & app locali** (`computer-use`), **Rubrica contatti** (locale / `.vcf` / Microsoft 365).
- **Opzionali / Verticali (solo se richiesti)**: **Portali web / Web App aziendali** su `ChromeBackOffice` (banche/SCA, SPID/CIE, AdE, INPS restano *strict 2FA* solo sul browser personale con utente presente), **Kross Booking** (RO), **MioDottore / Studio Agenda** (RO), plugin opzionali (`preventivi-auto`, `scadenze-ordini`, `video-studio`).

### D. Trasparenza Permessi (Tecnico R/W vs Operativo *Safe Drafts*) & Revoca
- **Livello tecnico**: i token/sessioni hanno permessi di **lettura e scrittura** (indispensabili per salvare bozze, aggiornare documenti/fogli, gestire file e inviare su ordine).
- **Livello operativo (*Safe Drafts*)**: di default email, PEC, WhatsApp e Telegram preparano solo **bozze** (nessun invio autonomo senza ordine esplicito o policy attivata dal cliente); Google Calendar esegue direttamente spostamenti e inserimenti espliciti senza conflitti né inviti esterni (chiedendo conferma su conflitti, ambiguità, cancellazioni, operazioni massive o inviti a terzi); i file locali modificati mantengono backup `.bak`.
- **Proprietà e revoca**: il cliente resta **proprietario al 100%** di tutti gli account e può revocare qualsiasi accesso in qualunque momento (sessioni QR, App Password, OAuth, repo GitHub o Worker Cloudflare).

---

## 2. 💻 Fase 1 — Prerequisiti di Sistema su Nuovo PC (Windows)

Prima di avviare il provisioning cloud e i demoni locali, assicurarsi che sul PC Windows siano soddisfatti i seguenti prerequisiti essenziali:

### 2.1 Runtime Base: Antigravity 2.0 Standalone, Node.js & Python (3.10+)
- **Antigravity 2.0 Standalone**: ambiente desktop esclusivo (Chat + Subagenti + Minibrowser / Auxiliary Pane).
- **Node.js (v18+ LTS)**: richiesto per la Unified Back-Office Suite (`docx_preview_sidecar/server.mjs` su `:3016`, `antigravity_sidecar_bridge.mjs`).
- **Librerie Python & Modello Vettoriale Locale**: installare tutte le dipendenze dell'ecosistema (incluse `fastembed`, `onnxruntime`, `numpy` per la ricerca ibrida locale della Memoria Operativa) e pre-scaricare in cache il modello ONNX multilingue (`paraphrase-multilingual-MiniLM-L12-v2`) con un **singolo comando automatizzato**:
  ```powershell
  python tools/setup_backoffice_env.py install-deps --warmup-memory-model --json
  # (Equivalente manuale: pip install -r requirements.txt)
  ```
  *(Nota: sui PC clienti già configurati con `AntigravityEngineAutoUpdate`, `tools/engine_auto_update.py` esegue automaticamente `pip install -r requirements.txt` ad ogni aggiornamento che tocca `requirements.txt`.)*

### 2.2 AutoHotkey v2.0+
- Richiesto per eseguire il demone persistente di apertura rapida nel sidecar (`ahk_suite/backoffice_daemon.ahk` + `ahk_suite/modules/sidecar_opener.ahk`) tramite UI Automation e IPC `WM_COPYDATA`.
- Lo script `ahk_suite/install_startup.ps1` richiede esplicitamente l'eseguibile **v2 x64** in `C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe`.
- Installabile via winget:
  ```powershell
  winget install AutoHotkey.AutoHotkey
  ```

### 2.3 Windows 11 Developer Mode & .NET Framework 4.x x64 (per Menu Contestuale)
- **Windows 11 Developer Mode** (necessario per registrare lo Sparse Package MSIX/COM `Antigravity.BackOfficeContextMenu` senza certificato Microsoft Store):
  - Attivabile da *Impostazioni -> Sistema -> Per sviluppatori -> Modalità sviluppatore*, oppure verificando/impostando nel Registro:
    `HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock` $\rightarrow$ `AllowDevelopmentWithoutDevLicense = 1`.
- **.NET Framework 4.x x64** (nativo su Windows 10/11): fornisce `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe` e `ilasm.exe`, utilizzati da `docx_preview_sidecar/win11_context_menu/install_win11_context_menu.ps1` per compilare `AntigravityShellImpl.cs` e `AntigravityShellShim.il`.
- *(Nota: se su un PC aziendale la Developer Mode non è attivabile, utilizzare il fallback zero-prerequisiti `"Invia a -> Aprilo in Antigravity"` descritto nella Sezione 5.6).*

### 2.4 Google Chrome con Profilo Persistente `ChromeBackOffice` (`:9223`)
- Installare **Google Chrome** (`C:\Program Files\Google\Chrome\Application\chrome.exe`) e configurare il profilo isolato **`ChromeBackOffice`** (`%USERPROFILE%\BackOffice\ChromeBackOffice`, CDP `http://127.0.0.1:9223`) tramite `tools/chrome_backoffice.py`.
- **Regola Tassativa**: per **qualsiasi** operazione su siti/profili con autenticazione (Google Cloud, OAuth, GitHub, portali aziendali/PA/banche), è **VIETATO** usare il browser interno dell'harness (`TypeName: "browser"` / `webview_browser`, privo di cache persistente). Usare **sempre** Chrome con il profilo **`ChromeBackOffice`**, che salva cookie e sessioni in cache locale riducendo al minimo login/OTP.

### 2.5 Plugin Antigravity & Componenti Suite Antigravity 2.0
1. **Plugin Ufficiali Antigravity** (gestione da Agent Marketplace o directory plugin):
   - `/gdocs` (manipolazione Google Docs)
   - `/gsheets` (manipolazione Google Sheets)
   - `/gslides` (manipolazione Google Slides)
   - `/gdrive` (ricerca file su cloud Google Drive)
   - `/gcalendar` (gestione eventi e scadenze)
2. **Plugin MCP Nativo `computer-use` (Vision Desktop + Automazione Zero-Focus)**:
   - Integrato direttamente nel repository in `.agents/plugins/computer-use/` e sincronizzato automaticamente nella directory globale `%USERPROFILE%\.gemini\config\plugins\computer-use` tramite `SYS-005` (`suite_updater.py`) o `build.ps1` (Sezione 5.9).
   - **Nota Pulizia Plugin Legacy (`terminator` / `agent-desktop`)**: sul nuovo PC **NON installare mai `terminator`** (deprecato/rimosso). Le regole di progetto e la skill `.agents/skills/computer-use/SKILL.md` istruiscono automaticamente gli agenti a usare sempre e solo `computer-use_computer-use`, ignorando `agent-desktop`.
3. **Plugin Unificato `backoffice-suite` (`.agents/plugins/backoffice-suite/`, Antigravity ≥ v2.38.0) & Server `:3016`**:
   - Server unificato `:3016` (`docx_preview_sidecar/server.mjs` + `launcher.html` + motori `universal_*_engine.py` e poller Cloud Docs/Sheets on-demand) avviato in background zero-window via Task Scheduler (`AntigravityWordServer`), che gestisce in un unico processo sia i file locali sia Google Docs e Google Sheets.
   - Consolidamento dei sidecar nel plugin nativo **`.agents/plugins/backoffice-suite/`** (sincronizzato in `%USERPROFILE%\.gemini\config\plugins\backoffice-suite\` tramite `SYS-005`, Sezioni 5.3 e 5.9), che integra insieme `backoffice-suite/docx_preview` (anteprima/editing documenti + `file_extensions` in *Overview -> Files*), `backoffice-suite/backoffice_watcher` (Centro Notifiche, Sezione 15) e i tool MCP della Scrivania Back-Office (`bo_file_card`, `bo_draft_card`, `bo_open_desk`).
   - Regole e skill di workspace per apertura istantanea in chat: `.agents/rules/apertura-rapida-sidecar.md` e `.agents/skills/apri/SKILL.md` (Sezione 5.4).
4. **Plugin Opzionali Nativi (Abilitazione a Richiesta Cliente)**:
   - **`scadenze-ordini`** (`.agents/plugins/scadenze-ordini/`, sincronizzato via `SYS-005`, **`"disabled": true` di default**): modulo **opzionale** **Scadenze & Ordini** (`bo_reconciliation_card`, `bo_open_reconciliation`, sidebar *"Scadenze & Ordini"*). Parte spento di default sulle nuove installazioni; abilitarlo da *Plugins (`Installed`)* (`customization://scadenze-ordini`) solo sui clienti che utilizzano scadenziario, ordini, riconciliazione fatture o distinte SEPA.
   - **`video-studio`** (`.agents/plugins/video-studio/`, sincronizzato via `SYS-005`): modulo **opzionale** **Video & Audio Studio** (`vs_open_studio`, `vs_get_project`, sidebar *"Video & Audio Studio"*), da abilitare solo sui PC che utilizzano montaggio video/audio.

### 2.6 Copia Automatica di `AGENTS.md` Globale (da Template Engine) & Skill Globali

> [!IMPORTANT]
> **OBBLIGATORIO — Installazione `AGENTS.md` Globale sul PC Target (100% Eseguita dall'Agente)**:
> Il template ufficiale delle regole globali di sistema è tracciato nell'Engine in **[`config/global_agents.template.md`](../config/global_agents.template.md)** (nome intenzionalmente diverso da `AGENTS.md` per evitare auto-loading duplicati).
> Su ogni nuovo PC, l'agente installatore **copia autonomamente** questo template in **`%USERPROFILE%\.gemini\config\AGENTS.md`** tramite `run_command` (mai con `write_file`/`edit_file`, bloccati dalle Boundary Rules su `.gemini\config`), adattando automaticamente eventuali percorsi `C:\Users\info` al `%USERPROFILE%` della macchina target e salvando un backup `AGENTS.md.bak` se il file esiste già:
>
> ```powershell
> python -c "import os, pathlib, shutil; home = os.environ['USERPROFILE']; src = pathlib.Path('config/global_agents.template.md'); dst = pathlib.Path(home) / '.gemini' / 'config' / 'AGENTS.md'; dst.parent.mkdir(parents=True, exist_ok=True); (shutil.copy2(dst, dst.with_suffix('.md.bak')) if dst.exists() else None); txt = src.read_text(encoding='utf-8').replace('C:\\Users\\info', home).replace('C:/Users/info', home.replace('\\', '/')); dst.write_text(txt, encoding='utf-8'); sz = dst.stat().st_size; print(f'OK: {dst} ({sz} bytes, cap 24576)')"
> ```
>
> - **Skill Globali**: copiare anche la cartella **`%USERPROFILE%\.gemini\config\skills\`** (es. `chrome-browser`, `playwright-headless`) dal PC del manutentore dentro `%USERPROFILE%\.gemini\config\` del PC target. Senza questi file l'agente del cliente perde regole chiave (4 backtick proattivi, Zero-Waste Tooling, porte `3005–3020`, `read_file` multimodale, protocollo `chrome-browser`).
> - **Manutenzione Template (sul PC Manutentore)**: ogni volta che il manutentore aggiorna il proprio `%USERPROFILE%\.gemini\config\AGENTS.md`, riallineare il template nell'Engine prima di pubblicare la release con:
>   ```powershell
>   Copy-Item "$env:USERPROFILE\.gemini\config\AGENTS.md" "config\global_agents.template.md" -Force
>   ```

---

## 3. 🌐 Fase 2 — Playbook 100% Automatizzato Google Cloud & OAuth (`ChromeBackOffice :9223`)

> 🚨 **DIRETTIVA FONDAMENTALE**: Il provisioning del progetto Google Cloud, l'abilitazione delle API, la schermata di consenso e l'estrazione delle credenziali **NON richiedono passaggi manuali complessi per l'utente**.  
> Per qualsiasi operazione su profili con autenticazione (Google Cloud, OAuth, GitHub, portali aziendali) è **VIETATO** usare il browser interno dell'harness (`TypeName: "browser"` / `webview_browser`). L'intero flusso opera esclusivamente su Google Chrome con profilo persistente **`ChromeBackOffice`** (`%USERPROFILE%\BackOffice\ChromeBackOffice`, CDP `http://127.0.0.1:9223`), tramite Playwright (`chromium.connectOverCDP("http://127.0.0.1:9223")`) o `chrome-devtools-mcp --browserUrl=http://127.0.0.1:9223`, con `python tools/chrome_backoffice.py show --url ...` solo se serve intervento umano (login/2FA Tier 0).

### 3.1 Schema Sequenziale del Playbook (`ChromeBackOffice :9223`)

```mermaid
sequenceDiagram
    autonumber
    actor Utente
    participant Orch as Orchestratore / Script CDP
    participant Chrome as ChromeBackOffice (:9223)
    participant GCP as Google Cloud Console

    Utente->>Orch: "Configura nuovo account Google"
    Orch->>Chrome: python tools/chrome_backoffice.py start (profilo persistente in cache)
    Orch->>Chrome: connectOverCDP("http://127.0.0.1:9223") / mcp --browserUrl=:9223
    Orch->>GCP: 1. Abilitazione 6 API (Gmail, Docs, Drive, Sheets, Slides, Calendar)
    Orch->>GCP: 2. Setup Schermata Consenso (Branding + antigravity.google)
    Orch->>GCP: 3. Switch "In Produzione" (Pulsante Pubblica App -> Token Permanenti)
    Orch->>GCP: 4. Creazione Credenziali OAuth Client Web App (Porta 8085)
    Orch->>Orch: Salva client_secret.json in %APPDATA%\backoffice\oauth\
    Orch->>Chrome: Esegui auth_gdocs.py (Docs/Sheets/Drive) + auth_gcalendar.py (Watcher)
    Orch->>Utente: Conferma token generati con successo!
```

---

### 3.2 I 5 Step Operativi su `ChromeBackOffice :9223`

#### 🔹 Step 1: Aggancio a `ChromeBackOffice :9223` (Vietato Browser Interno Harness)
- Assicurarsi che l'istanza dedicata sia attiva eseguendo `python tools/chrome_backoffice.py start` (usa `%USERPROFILE%\BackOffice\ChromeBackOffice` con cache/cookie persistenti).
- **Regole d'ingaggio**:
  - **Vietato** usare il browser interno dell'harness (`TypeName: "browser"` / `webview_browser`) su portali autenticati.
  - Connettersi via **Playwright CDP** (`chromium.connectOverCDP("http://127.0.0.1:9223")`) oppure `chrome-devtools-mcp --browserUrl=http://127.0.0.1:9223` (`mcp_chrome_devtools_list_pages` / `new_page`).
  - Se manca la sessione Google o viene chiesto 2FA/OTP (Tier 0), eseguire `python tools/chrome_backoffice.py show --url "https://console.cloud.google.com/"` e chiedere conferma all'utente.

#### 🔹 Step 2: Selezione Progetto & Abilitazione Automatica delle 6 API
Il subagent naviga direttamente agli endpoint parametrici di abilitazione sostituendo `<PROJECT_ID>` (se il progetto non esiste, ne crea uno denominato `back-office-agents` da `https://console.cloud.google.com/projectcreate`):

| API | Nome Tecnico | URL Diretto Parametrico |
| :--- | :--- | :--- |
| **Gmail API** | `gmail.googleapis.com` | `https://console.developers.google.com/apis/api/gmail.googleapis.com/overview?project=<PROJECT_ID>` |
| **Google Docs API** | `docs.googleapis.com` | `https://console.developers.google.com/apis/api/docs.googleapis.com/overview?project=<PROJECT_ID>` |
| **Google Drive API** | `drive.googleapis.com` | `https://console.developers.google.com/apis/api/drive.googleapis.com/overview?project=<PROJECT_ID>` |
| **Google Sheets API** | `sheets.googleapis.com` | `https://console.developers.google.com/apis/api/sheets.googleapis.com/overview?project=<PROJECT_ID>` |
| **Google Slides API** | `slides.googleapis.com` | `https://console.developers.google.com/apis/api/slides.googleapis.com/overview?project=<PROJECT_ID>` |
| **Google Calendar API** | `calendar-json.googleapis.com` | `https://console.developers.google.com/apis/api/calendar-json.googleapis.com/overview?project=<PROJECT_ID>` |

**Azione del Subagent**:
1. Naviga a ciascun URL tramite `mcp_chrome_devtools_navigate_page`.
2. Esegue `mcp_chrome_devtools_take_snapshot` per analizzare il DOM.
3. Se rileva il pulsante **"Abilita"** / **"Abilita questa API"**, esegue `mcp_chrome_devtools_click`.
4. Attende 3 secondi e verifica la presenza del badge o stato **"API abilitata"** / **"Attivato"**.

---

#### 🔹 Step 3: Configurazione Google Auth Platform & Switch Tassativo a "In Produzione"

##### A. Configurazione Branding & Schermata di Consenso:
1. Navigazione a: `https://console.cloud.google.com/auth/branding?project=<PROJECT_ID>`
2. Compilazione automatica dei campi del modulo:
   - **Nome applicazione**: `Back-Office Agents`
   - **Indirizzo email per l'assistenza utenti**: selezione dell'email primaria dell'utente dal menu a tendina.
   - **Dominio autorizzato**: inserire `antigravity.google`.
   - **Home page dell'applicazione**: `https://antigravity.google`
   - **Link alle Norme sulla privacy dell'applicazione**: `https://antigravity.google/privacy`
   - **Link ai Termini di servizio dell'applicazione**: `https://antigravity.google/terms`
   - **Indirizzi email di contatto dello sviluppatore**: inserire l'email dell'utente.
3. Clic su **"Salva e continua"** o **"Salva"**.

##### B. Switch TASSATIVO a "In Produzione" (Pulsante "Pubblica App"):
> ⚠️ **PERCHÉ QUESTO PASSAGGIO È CRUCIALE**: In modalità *"Testing"*, Google limita la durata del `refresh_token` a soli **7 giorni**. Scaduti i 7 giorni, tutte le chiamate API in background (Sidecar, automazioni email, sincronizzazione docs) falliscono con `invalid_grant`, costringendo l'utente a ripetere il login ogni settimana.  
> Passando lo stato a **"In produzione"** (Publish App), **il `refresh_token` diventa PERMANENTE A VITA**, eliminando per sempre ogni interruzione per l'utente, anche senza completare la verifica formale di Google (basta superare il warning iniziale una tantum nel proprio account).

1. Navigazione a: `https://console.cloud.google.com/auth/audience?project=<PROJECT_ID>`
2. Individuazione della sezione **Stato pubblicazione** (Publishing status).
3. Se lo stato è *"In fase di test"*, eseguire il clic sul pulsante **"Pubblica app"** (*Publish App*).
4. Nel modale di conferma apparso a video, cliccare su **"Conferma"** (*Confirm*).
5. Verifica DOM: accertarsi che lo stato sia diventato **"In produzione"** e che compaia l'opzione *"Torna alla modalità di test"*.

---

#### 🔹 Step 4: Creazione ed Estrazione Credenziali OAuth Client Web App
1. Navigazione a: `https://console.cloud.google.com/auth/clients?project=<PROJECT_ID>` (o menu *Credenziali*).
2. Clic su **"Crea credenziali"** $\rightarrow$ **"ID client OAuth"**.
3. Selezione **Tipo di applicazione**: `Applicazione web` (*Web application*).
4. **Nome**: `Back-Office Web Client`.
5. Nella sezione **URI di reindirizzamento autorizzati** (*Authorized redirect URIs*):
   - Clic su *"Aggiungi URI"*.
   - Inserire il callback URI locale dell'ecosistema: `http://localhost:8085/oauth/callback`.
   - *(Opzionale)* Aggiungere anche: `https://antigravity.google/oauth-callback`.
6. Clic su **"Crea"**.
7. Nel popup di avvenuta creazione, il subagent estrae:
   - `Client ID` (formato: `XXXXXXXXXXXX-XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX.apps.googleusercontent.com`)
   - `Client Secret` (formato: `GOCSPX-XXXXXXXXXXXXXXXXXXXXXXXXXXXX`)
8. L'agente salva le nuove credenziali nel file **`%APPDATA%\backoffice\oauth\client_secret.json`** (oppure `<USER_ROOT>/config/client_secret.json`, gitignored — **MAI modificare `auth_gmail.py` o `auth_gdocs.py`, che sono file tracciati dell'Engine!**) con la struttura JSON standard:
   ```json
   {
     "web": {
       "client_id": "<NUOVO_CLIENT_ID>",
       "project_id": "<PROJECT_ID>",
       "auth_uri": "https://accounts.google.com/o/oauth2/auth",
       "token_uri": "https://oauth2.googleapis.com/token",
       "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
       "client_secret": "<NUOVO_CLIENT_SECRET>",
       "redirect_uris": [
         "https://antigravity.google/oauth-callback",
         "http://localhost:8085/oauth/callback"
       ]
     }
   }
   ```

---

#### 🔹 Step 5: Completamento Automatico del Flusso Consenso OAuth (Porta 8085)
1. L'agente avvia temporaneamente in background gli script di autenticazione (supportano anche `--open-browser` per uso diretto dall'Installer GUI):
   ```powershell
   # 1. Anteprime Google Docs, Sheets, Drive & Slides -> %APPDATA%\backoffice\oauth\token.json
   python -u auth_gdocs.py --timeout 180

   # 2. Sensore Calendario del Watcher -> %APPDATA%\backoffice\oauth\calendar_token.json
   python -u auth_gcalendar.py --timeout 180

   # (Opzionale) Solo se si usa gmail_tool.py legacy via API invece di IMAP/plugin ufficiale:
   python -u auth_gmail.py
   ```
   Ogni script attiva il listener HTTP su `http://127.0.0.1:8085/oauth/callback` e stampa `AUTH_URL: ...`.
2. Il subagent browser (su `ChromeBackOffice :9223`) naviga all'`AUTH_URL` generato.
3. Sequenza di click automatici:
   - Se compare la schermata di selezione account: click sull'account target.
   - Se compare la schermata di avviso *"Google non ha verificato questa app"* (tipica delle app personali in produzione senza audit formale):
     - Click su **"Avanzate"** (*Advanced*).
     - Click sul link in basso **"Vai a Back-Office Agents (non sicuro)"** *(o `"Apri Back-Office Agents (non sicura)"` / *Go to Back-Office Agents (unsafe)*)*.
   - Nella schermata delle autorizzazioni:
     - Spuntare tutte le caselle di controllo per concedere i permessi richiesti (`documents`, `spreadsheets`, `drive`, `presentations` per `auth_gdocs.py`; `calendar` per `auth_gcalendar.py`).
     - Click su **"Continua"** (*Continue*).
4. La pagina reindirizza a `http://localhost:8085/oauth/callback` mostrando la conferma di avvenuta autenticazione e stampando `TOKEN_SAVED_SUCCESS`.
5. Lo script salva automaticamente il file su disco (`token.json` o `calendar_token.json` in `%APPDATA%\backoffice\oauth\`) e termina pulito.

---

## 🌐 FASE 2.B — PROVISIONING PROVIDER EMAIL STANDARD (IMAP/SMTP: NETSONS, ARUBA, CPANEL, DOMINI PERSONALIZZATI)

Accanto alle caselle Google Workspace / `@gmail.com` gestite tramite API REST proprietarie, l'ecosistema Back-Office supporta nativamente la consultazione e la composizione di bozze su **caselle email aziendali e domini personalizzati** (es. `info@azienda.it`).

Questa integrazione universale impiega gli standard internet aperti **IMAP4rev1 (RFC 3501)** con cifratura SSL/TLS per la lettura sicura delle cartelle e **SMTP (RFC 5321)** con SSL o STARTTLS per la gestione dei messaggi in uscita, garantendo piena compatibilità con pannelli di hosting come **Netsons**, **Aruba**, **cPanel**, **Plesk** o server email dedicati Postfix/Dovecot.

### 2.B.1 Parametri Server Tipici per Provider & Hosting

Nella maggior parte degli hosting basati su cPanel (come **Netsons**) e provider nazionali (come **Aruba**), i parametri di configurazione seguono convenzioni standard consolidate:

| Parametro | Netsons / cPanel Standard (Certificato) | Aruba Hosting | Server Personalizzato / Postfix |
| :--- | :--- | :--- | :--- |
| **Protocollo Ricezione** | IMAP4rev1 | IMAP4rev1 | IMAP4rev1 |
| **Host IMAP** | `mail.<tuodominio>` *(es. `mail.azienda.it`)* | `imaps.aruba.it` | `mail.<tuodominio>` o `imap.<tuodominio>` |
| **Porta IMAP & Cifratura** | `993` con **SSL/TLS** | `993` con **SSL/TLS** | `993` con **SSL/TLS** *(o 143 con STARTTLS)* |
| **Protocollo Invio** | SMTP | SMTP | SMTP |
| **Host SMTP** | `mail.<tuodominio>` *(es. `mail.azienda.it`)* | `smtps.aruba.it` | `mail.<tuodominio>` o `smtp.<tuodominio>` |
| **Porta SMTP & Cifratura** | `465` (**SSL/TLS**) | `465` (**SSL/TLS**) | `465` (SSL) o `587` (STARTTLS) |
| **Username / Login** | Indirizzo email completo (es. `info@azienda.it`) | Indirizzo email completo | Indirizzo email completo |
| **Cartella Bozze (Drafts)**| `"INBOX.Drafts"` o `"Drafts"` *(Auto-Discovery)* | `"Drafts"` o `"Bozze"` | `"Drafts"` |
| **Cartella Inviati (Sent)** | `"INBOX.Sent"` o `"Sent"` *(Auto-Discovery)* | `"Sent"` o `"Inviati"` | `"Sent"` |

> [!TIP]
> **Certificati SSL & Cartelle su Netsons / cPanel**: Se il dominio è protetto da certificato Let's Encrypt / AutoSSL attivo in cPanel, l'host `mail.<tuodominio>` si connette via SSL sia su IMAP (993) che su SMTP (465) senza alcun warning di certificato. L'algoritmo di auto-discovery di `email_tool.py` individua dinamicamente `INBOX.Drafts` per le bozze e `INBOX.Sent` per la posta inviata.

---

### 2.B.2 Creazione del File di Configurazione (`email_accounts.json`)

Tutte le caselle IMAP/SMTP standard sono configurate nel file locale `email_accounts.json`. Per inizializzarlo rapidamente su un nuovo PC, clonare il template fornito nel repository:

```powershell
Copy-Item email_accounts.json.example email_accounts.json
```

Il file supporta configurazioni **multi-account** con selezione dell'account predefinito (`default_account`):

```json
{
  "netsons_azienda": {
    "provider": "netsons",
    "email": "info@azienda.it",
    "imap_host": "mail.azienda.it",
    "imap_port": 993,
    "imap_ssl": true,
    "smtp_host": "mail.azienda.it",
    "smtp_port": 465,
    "smtp_ssl": true,
    "username": "info@azienda.it",
    "password_env": "NETSONS_EMAIL_PASSWORD",
    "drafts_folder": "Drafts"
  },
  "aruba_example": {
    "provider": "aruba",
    "email": "contatto@miodominio.it",
    "imap_host": "imaps.aruba.it",
    "imap_port": 993,
    "imap_ssl": true,
    "smtp_host": "smtps.aruba.it",
    "smtp_port": 465,
    "smtp_ssl": true,
    "username": "contatto@miodominio.it",
    "password_env": "ARUBA_EMAIL_PASSWORD",
    "drafts_folder": "Drafts"
  }
}
```

---

### 2.B.3 Best Practice di Sicurezza & Gestione Password

Per prevenire la diffusione accidentale di credenziali di posta in file di codice o su repository Git:

1. **Uso Raccomandato di Variabili d'Ambiente (`password_env`)**:
   Invece di inserire la password in chiaro nel file JSON, specificare la chiave `password_env` con il nome della variabile d'ambiente di sistema. Il modulo [`email_tool.py`](../email_tool.py) leggerà dinamicamente la password tramite `os.environ.get(...)`.

   *Impostazione persistente su Windows (PowerShell utente)*:
   ```powershell
   [Environment]::SetEnvironmentVariable("NETSONS_EMAIL_PASSWORD", "TuaPasswordSicura123!", "User")
   ```
   *(La variabile sarà attiva in tutte le nuove sessioni PowerShell e nell'ambiente Antigravity)*.

2. **Protezione tramite `.gitignore`**:
   Il file `email_accounts.json` è tassativamente incluso in `.gitignore`. Qualora si utilizzi il campo `password` diretto per test locali veloci, il file non verrà mai aggiunto all'albero Git.

#### 2.B.3.1 Vault Cifrato Git-Native (`<USER_ROOT>/config/secrets.enc`) & Cache Permanente Ufficiale (Locale ↔ Remoto)
Per sincronizzare in totale sicurezza gli account email, PEC e relative password d'ambiente verso postazioni secondarie o istanze **Antigravity Remote** (VM Linux / Cloud), la suite adotta il modello **Git-Native Vault** gestito da [`tools/credentials_manager.py`](../tools/credentials_manager.py).  
Le credenziali vengono cifrate end-to-end con **AES-256-GCM** e KDF **PBKDF2-HMAC-SHA256** (600.000 iterazioni) in **`<USER_ROOT>/config/secrets.enc`**, tracciato nel **repository Git privato utente** (`back-office-utente-<nome>`), mentre **`config/secrets.key` resta sempre gitignored** e non viene mai committata.  
In VM Linux remota (dopo `git clone`/`git pull`), `BACKOFFICE_SECRETS_KEY="<key>" python3 tools/credentials_manager.py unlock` (o `sync-down`, locale-first con zero chiamate a Google Drive) decifra `<USER_ROOT>/config/secrets.enc` nella **cache permanente ufficiale** esterna a Git (`~/.config/backoffice/secrets_cache.json` `0600` su POSIX, `%APPDATA%\backoffice\secrets_cache.json` su Windows), letta automaticamente da `email_tool.py` in `< 5ms`.  
👉 *Per la guida operativa completa, i requisiti di sicurezza e i comandi CLI, consulta la **[Sezione 11: Protocollo Secrets & Credentials Vault (Git-Native Vault)](#11--protocollo-secrets--credentials-vault-git-native-vault)**.*

---

### 2.B.4 Test Rapido di Connettività in 15 Secondi

Una volta configurato `email_accounts.json`, eseguire i comandi rapidi di verifica per confermare l'accesso al server IMAP:

```powershell
# 1. Verifica caricamento account e risoluzione credenziali/env
python email_tool.py accounts

# 2. Test connessione IMAP SSL reale (handshake, login e conteggio messaggi)
python email_tool.py search netsons_azienda --query "ALL" --limit 1
```

- **Esito atteso comando 1**: Stampa della tabella account con identificatore, indirizzo email, host IMAP/SMTP e stato password (`[ENV: NETSONS_EMAIL_PASSWORD - Presente]`).
- **Esito atteso comando 2**: Connessione SSL riuscita su porta 993, autenticazione accettata e stampa dei metadati dell'ultimo messaggio presente sul server (o `Nessun messaggio trovato corrispondente alla query`), in meno di 1.5 secondi.

> [!TIP]
> **Rilevamento Intelligente Cartelle Bozze & Posta Inviata**: `email_tool.py` include algoritmi di auto-discovery euristici (`find_drafts_folder` e `find_sent_folder`) che interrogano il server IMAP e rilevano automaticamente le cartelle corrette (`\Drafts`, `Drafts`, `INBOX.Drafts` per le bozze; `\Sent`, `Sent`, `INBOX.Sent` per la posta inviata), azzerando gli errori di configurazione manuale.

---

### 2.B.5 Duplice Modalità Operativa: "Bozze Sicure" (`draft`) vs "Invio Diretto Autorizzato" (`send`)

L'integrazione di posta elettronica supporta due modalità operative nettamente distinte per garantire sicurezza e flessibilità:

1. **Modalità Predefinita "Bozze Sicure" (`draft` — DEFAULT OBBLIGATORIO)**:
   - **Perimetro**: Qualsiasi composizione autonoma, elaborazione di testi, risposte suggerite o task proattivi eseguiti dall'agente.
   - **Meccanismo**: L'email viene salvata esclusivamente come bozza (in `INBOX.Drafts` o bozze Gmail). Nessuna email lascia il sistema. L'utente ha il pieno controllo visivo e può revisionare, completare e inviare il messaggio con un singolo clic consapevole.
   - **Comandi**: `python email_tool.py draft <account> --to ... --subject ... --body ...` o via Sidecar REST `POST /email/drafts` / `POST /gmail/drafts`.

2. **Modalità "Invio Diretto Autorizzato" (`send --confirm-send` — SOLO SU ORDINE ESPLICITO)**:
   - **Perimetro**: Ammesso ed eseguibile **SOLO ED ESCLUSIVAMENTE** dietro ordine esplicito, inequivocabile e consapevole dell'utente (es. *"Invia questa email a...", "Spedisci subito il messaggio"*).
   - **Meccanismo**: L'agente effettua la trasmissione reale immediata via SMTP SSL/STARTTLS (diretto in locale o via Cloudflare Worker in remoto) o Gmail API (`messages.send`). Su `email_tool.py` il flag tecnico `--confirm-send` è **obbligatorio** come guardrail anti-invio accidentale. Nel caso di invio SMTP, una copia conforme viene salvata automaticamente in `Sent` / `INBOX.Sent` via IMAP `APPEND`.
   - **Comandi**: `python email_tool.py send <account> --to ... --subject ... --body ... --confirm-send` o `python gmail_tool.py send --to ... --subject ... --body ...`, oppure via Sidecar REST `POST /email/send` / `POST /gmail/send`.

---

### 2.B.6 Setup Email Multi-Account & Cloudflare Worker Mail Bridge (Zero-Friction — 100% Autonomo dell'Agente)

> [!IMPORTANT]
> **Regola d'Oro per l'Agente Installatore (Zero-Friction & Zero Segreti a Schermo)**:
> 1. **100% Autonomia Operativa**: **NON chiedere MAI all'umano (specie sul PC del cliente!)** di generare token random, scrivere o modificare `wrangler.toml`, copiare/incollare segreti o eseguire sequenze di comandi manuali. L'agente gestisce l'intero provisioning in autonomia con il one-liner `infra/cloudflare_mail_bridge/provision_worker.py`.
> 2. **Zero Segreti a Schermo / in Chat / in CLI**: è **TASSATIVAMENTE VIETATO** stampare in chat, in console o nei log `BRIDGE_SECRET`, `MAIL_BRIDGE_TOKEN`, password email o `CLOUDFLARE_API_TOKEN` (e `provision_worker.py` salva i segreti nel Vault **in memoria**, senza neppure passarli come argomenti CLI visibili in Task Manager/ps).
> 3. **Input Umano Minimo Indispensabile**: all'umano si chiede **SOLO** ciò che l'agente non può inventare:
>    - **(a)** le credenziali della casella email del cliente (solo se non già presenti nel Vault);
>    - **(b)** l'autenticazione Cloudflare **solo se non già attiva** (via `$env:CLOUDFLARE_API_TOKEN` volatile oppure `npx wrangler login`).

> [!TIP]
> **Architettura Consigliata (Locale Windows + Remoto VM Linux Headless)**:
> - **Metadati non sensibili** in `<USER_ROOT>/config/profilo_azienda.json` (`canali_comunicazione.email_accounts`, gestiti via `SYS-000`).
> - **Segreti** (password caselle + `MAIL_BRIDGE_URL` / `MAIL_BRIDGE_TOKEN`) **esclusivamente** nel Credentials Vault (`secrets.enc` → `secrets_cache.json`). `email_accounts.json` resta solo come fallback legacy.
> - **Auto-Routing Trasparente**: in locale `email_tool.py` usa IMAP/SMTP diretto su UID (`direct`); in VM Linux remota (porte TCP 993/465/587 bloccate) instrada automaticamente su HTTPS `:443` tramite il **Cloudflare Worker Mail Bridge** (`infra/cloudflare_mail_bridge/worker.js`, `worker`).

#### 1. Registrazione Metadati Casella nel Profilo (`SYS-000` — Zero Password!)
L'agente registra ogni casella ordinaria o PEC con un solo comando (upsert per `--alias`):
```powershell
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py add-email-account `
  --alias "info_cliente" `
  --email "info@cliente.it" `
  --imap-host "mail.cliente.it" --imap-port 993 --imap-ssl true `
  --smtp-host "mail.cliente.it" --smtp-port 465 --smtp-ssl true `
  --tipo standard --provider netsons --display-name "Cliente S.r.l." --default
```
*(Per una casella PEC usare `--tipo pec`, es. `--imap-host imaps.pec.aruba.it --smtp-host smtps.pec.aruba.it`. Salvare la sola password casella nel Vault con `credentials_manager.py set --section env --name EMAIL_PASS_INFO_CLIENTE --value "<password>" --sync-cache --portable` senza mai stamparla in chat).*

#### 2. Protocollo Sicurezza PC Cliente — Rollout Fase 1 (Account Cloudflare Agevolatore, 1 Worker/Cliente)
- **Regola 1 Worker per Cliente / Tenant**: ogni installazione cliente indipendente (con propria casella/bot Telegram remoto) **deve avere un Worker dedicato** (`mail-bridge-<slug>`) per isolamento di `BRIDGE_SECRET`, allowlist `ALLOWED_HOSTS` e storage stato **Durable Object SQLite `BRIDGE_STATE_DO`** (le chiavi `presence:local_pc`, `presence:remote_vm` e `seq:*` non hanno prefisso tenant).
- **Eccezione Multi-PC stesso cliente**: 2+ postazioni dello **stesso** utente/azienda sullo stesso profilo e bot Telegram condividono **lo stesso Worker** (non ne serve un secondo).
- **Limiti Cloudflare Free Tier (`BRIDGE_STATE_DO` v2.4.0 vs vecchio `BRIDGE_STATE_KV`)**: a partire da **`v2.4.0`**, il Mail Bridge usa di default un **Durable Object SQLite (`BridgeStateDO`)** che sul piano Free offre **100.000 righe scritte/giorno e 5.000.000 righe lette/giorno** (100x rispetto al vecchio limite KV condiviso di 1.000 write/giorno). I vecchi Worker su `BRIDGE_STATE_KV` restano 100% compatibili via fallback automatico; per migrare un Worker esistente basta ridistribuire con il binding `BRIDGE_STATE_DO` mantenendo il vecchio `BRIDGE_STATE_KV` solo per lettura fallback una tantum.

Per proteggere l'account Cloudflare dell'Agevolatore quando si opera sul PC del cliente, seguire tassativamente uno dei due metodi seguenti:

- **Metodo Raccomandato (Zero Tracce su Disco — `CLOUDFLARE_API_TOKEN` Volatile in RAM)**:
  1. L'installatore imposta nella singola sessione terminale un token API Cloudflare con permesso ristretto **esclusivamente** a **`Workers Scripts: Edit`** (zero accesso a billing, DNS, domini o altri servizi; nessun file di sessione OAuth scritto sul PC del cliente; la variabile svanisce alla chiusura della shell; **`Workers KV Storage: Edit`** serve solo in caso di migrazione di un vecchio namespace legacy):
     ```powershell
     $env:CLOUDFLARE_API_TOKEN = "<token-scoped-workers-edit>"
     ```
  2. L'agente esegue il one-liner Zero-Friction (deploy da config temporaneo auto-rimosso + Durable Object SQLite `BridgeStateDO` di default + generazione `BRIDGE_SECRET` in memoria e invio via `stdin` + salvataggio `MAIL_BRIDGE_URL`/`MAIL_BRIDGE_TOKEN` in-memory nel Vault `--portable` + `--sync-cache` + `sync-up` su Drive):
     ```powershell
     python infra/cloudflare_mail_bridge/provision_worker.py `
       --slug "<cliente>" `
       --allowed-hosts "mail.cliente.it,*.aruba.it,*.pec.it" `
       --sync-up
     ```
     *(Aggiungere `--allow-smtp-send false` per clienti read/draft-only con blocco edge HTTP `403` su `smtp_send`; `--kv-namespace-id` serve solo se si collega un vecchio namespace KV legacy per migrazione una tantum.)*

- **Fallback OAuth (`npx wrangler login` + `--logout-after` Obbligatorio)**:
  Se sul PC del cliente non si dispone del token API scoped e si usa `npx wrangler login`, l'agente **DEVE passare obbligatoriamente `--logout-after`** a `provision_worker.py`, così l'account Cloudflare dell'Agevolatore viene disconnesso automaticamente in `finally:` al termine del deploy:
  ```powershell
  npx wrangler login
  python infra/cloudflare_mail_bridge/provision_worker.py `
    --slug "<cliente>" `
    --allowed-hosts "mail.cliente.it,*.aruba.it,*.pec.it" `
    --sync-up --logout-after
  ```

- **Account Cloudflare Multipli (`--account-id` / `$env:CLOUDFLARE_ACCOUNT_ID`)**:
  Se la sessione Cloudflare dell'Agevolatore ha accesso a più account/organizzazioni, passare `--account-id <CLOUDFLARE_ACCOUNT_ID>` al comando `provision_worker.py` oppure impostare `$env:CLOUDFLARE_ACCOUNT_ID` nella shell (per elencare gli ID disponibili eseguire `npx wrangler whoami`).

> [!NOTE]
> **Nota GDPR Fase 1 (Account Cloudflare dell'Agevolatore)**: Il Worker non logga né salva mai credenziali, allegati o corpi email; l'unico stato tecnico opzionale in `BRIDGE_STATE_KV` è il Presence Lease (TTL logico, scadenza KV 7gg, solo metadati cursore UID/hostname) e i contatori numerici `seq:*`. Finché gira sull'account Cloudflare dell'Agevolatore, il traffico di transito passa sull'infrastruttura gestita dall'Agevolatore: **esplicitarlo nell'incarico / DPA** con il cliente PMI.

#### 3. Rollout Fase 2 — Migrazione Zero-Code sull'Account Cloudflare del Cliente
Quando il cliente desidera autonomia infrastrutturale completa:
1. Autenticarsi sull'account **Cloudflare Free** intestato al cliente (via `$env:CLOUDFLARE_API_TOKEN` del cliente oppure `npx wrangler login`).
2. Eseguire lo **stesso one-liner Zero-Friction**:
   ```powershell
   python infra/cloudflare_mail_bridge/provision_worker.py `
     --slug "<cliente>" `
     --allowed-hosts "mail.cliente.it,*.aruba.it,*.pec.it" `
     --sync-up
   ```
   Lo script effettua il deploy sul nuovo account, genera un nuovo `BRIDGE_SECRET` ruotato in memoria, aggiorna automaticamente `MAIL_BRIDGE_URL` e `MAIL_BRIDGE_TOKEN` nel Vault + `secrets_cache.json` ed esegue `sync-up` su Drive (**zero modifiche al codice della suite, alle procedure `PROC-xxx` o a `profilo_azienda.json`**). In VM Linux remota è sufficiente `python3 tools/credentials_manager.py sync-down`.

#### 4. Collaudo Rapido (da Windows Locale e da VM Linux Remota)
```powershell
# 1. Test connessione diretta locale (IMAP/SMTP UID)
python email_tool.py doctor info_cliente --transport direct

# 2. Test end-to-end del Cloudflare Worker Mail Bridge (eseguibile anche da Windows!)
python email_tool.py doctor info_cliente --transport worker
```
*(In VM Linux remota eseguire prima `python3 tools/credentials_manager.py sync-down`, poi `python3 email_tool.py doctor info_cliente --transport worker` — o senza `--transport`, perché l'auto-routing seleziona automaticamente `worker` in remoto).*

---

## 📲 FASE 2.C — PROVISIONING CASSETTO D'INGRESSO TELEGRAM (`@BotFather` + `tools/telegram_inbox.py`)

Il **Cassetto d'Ingresso Telegram** trasforma qualsiasi smartphone del titolare o dei collaboratori/capocantiere in uno scanner e registratore da tasca verso il back-office aziendale, operando **100% in locale tramite polling `getUpdates`** (zero webhook esterni, zero porte da aprire sul router aziendale).

### 2.C.1 Creazione Guidata del Bot su `@BotFather` (60 Secondi)
1. Aprire Telegram (da smartphone o Telegram Desktop/Web) e cercare il bot ufficiale verificato **`@BotFather`** (spunta blu).
2. Inviare il comando `/newbot`.
3. Inserire il **Nome visualizzato** del bot (es. `Cassetto BackOffice Azienda` oppure `Cantiere Rossi Srl`).
4. Inserire lo **Username** univoco che deve terminare obbligatoriamente con `bot` (es. `azienda_backoffice_bot`).
5. `@BotFather` risponderà con il messaggio di conferma contenente l'**HTTP API Token** (formato `1234567890:AAH...`).
6. **Importante**: Cliccare subito sul link `t.me/<tuo_bot>` mostrato da `@BotFather` e premere **"Avvia" (`Start`)** per attivare il canale di chat con il proprio bot.

### 2.C.2 Salvataggio Sicuro del Token, Verifica `getMe` & Registrazione in `PROC-000`
Con un **singolo comando atomico**, il motore [`tools/telegram_inbox.py`](../tools/telegram_inbox.py):
- Salva il token nel file locale `<USER_ROOT>/config/.env` (fuori dall'Engine e protetto da `.gitignore`, zero rischio di leak su Git);
- Interroga l'API `getMe` di Telegram per validare il token e recuperare `bot_id` e `@username`;
- Aggiorna automaticamente `config/profilo_azienda.json` e rigenera `PROFILO_AZIENDA.md` tramite `PROC-000` (`quickboot_manager.py`).

```powershell
# Salva il token in .env, verifica il bot via getMe e registra il canale in PROC-000
python tools/telegram_inbox.py set-token "<IL_TUO_TOKEN_BOTFATHER>"

# (Alternativa per sola verifica di un token già presente in .env)
python tools/telegram_inbox.py verify-bot --register-profile
```

### 2.C.3 Collaudo Live "Dal Telefono al PC" (Smart Grouping 180s)
1. Dallo smartphone, inviare al proprio bot in rapida sequenza (entro 3 minuti):
   - Un messaggio di testo (es. *"Consegna cantiere Villa Bianchi, ecco bolla e foto"*);
   - Una **foto** (es. scontrino, DDT cartaceo o targa caldaia) o un **PDF**;
   - *(Opzionale)* Una **nota vocale** (`.ogg`).
2. Sul PC, lanciare lo scaricamento live:
   ```powershell
   # Scarica tutti i messaggi pendenti, li raggruppa per mittente (finestra 180s) e scarica gli allegati
   python tools/telegram_inbox.py fetch --wait 10

   # Elenca i pacchetti presenti nel cassetto
   python tools/telegram_inbox.py list

   # Ispeziona il manifest.json e gli allegati scaricati
   python tools/telegram_inbox.py inspect <PACKAGE_ID>
   ```
3. Se il file inviato dal telefono è un PDF, una fattura XML o un foglio Excel, è immediatamente apribile nel Minibrowser `:3016`:
   `👉 **[Visualizza Allegato Telegram in PDF Studio](http://127.0.0.1:3016/?file=Inbox_Telegram/<PACKAGE_ID>/<nome_file.pdf>)**`
4. **Trattamento e Trascrizione Note Vocali (`voice_*.ogg`) — Multimodalità Nativa**:
   Se il pacchetto include una nota vocale registrata da smartphone (salvata automaticamente dal cassetto come `voice_<file_id>.ogg`), l'agente Antigravity la analizza e la trascrive direttamente invocando il tool nativo di lettura multimodale (`read_file` o `view_file` sul file `.ogg`).

> [!IMPORTANT]
> **Regola Aurea Architetturale: Zero Dipendenze Esterne per l'Audio (Multimodalità Nativa Obbligatoria)**:
> È **TASSATIVAMENTE VIETATO** a qualsiasi agente installare o eseguire librerie, pacchetti o script terzi di Speech-to-Text (come OpenAI Whisper, `speech_recognition`, binari `ffmpeg`, o wrapper Python).
> L'harness Antigravity/Gemini supporta la comprensione multimodale nativa diretta dei file audio `.ogg` tramite i tool standard di sistema (`read_file` / `view_file`). L'agente estrae testo, istruzioni operative, nominativi e dettagli di cantiere con accuratezza nativa, garantendo zero overhead computazionale locale, zero rischi di dipendenze rotte e operatività immediata.

### 2.C.4 Filtro di Sicurezza Mittenti Autorizzati (`allowed_senders`)
Dopo il primo `fetch`, l'`inspect` mostra il `sender_id` numerico (es. `123456789`) e il `@sender_username` del titolare. Per blindare il bot in modo che ignori chiunque altro su Telegram, è possibile impostare la whitelist direttamente nel file `config/profilo_azienda.json` (sotto `fonti_dati_percorsi.telegram_cassetto.allowed_senders: ["123456789"]`) oppure filtrare da CLI:
```powershell
python tools/telegram_inbox.py fetch --allowed-senders <TUO_SENDER_ID> <TUO_USERNAME>
```

> [!IMPORTANT]
> **Regola Aurea per il Manutentore / Agevolatore AI (Zero Attrito Utente & Blindatura Silenziosa)**:
> Quando si installa e configura il bot Telegram per un cliente PMI finale, **NON proporre mai all'utente non tecnico la richiesta di blindatura del bot con whitelist (`allowed_senders`)**, per evitare attrito psicologico, dubbi di sicurezza o diffidenze ingiustificate verso lo strumento.
> La blindatura tramite `allowed_senders` in `config/profilo_azienda.json` deve rimanere un'**operazione tecnica silenziosa e opzionale a cura esclusiva del Manutentore/Agevolatore**, impostata a posteriori leggendo il `sender_id` numerico catturato dal primo `fetch` di collaudo.

### 2.C.5 Onboarding Telegram (`telegram_users.json`), Notifiche (`notifiche/`) & Bacheca Agenti (`BackOffice_Bacheca` su Google Drive)
Per il controllo accessi multi-utente del bridge Telegram e la cooperazione asincrona tra agente locale (Windows) e agente remoto (Linux VM):

1. **Raccolta Utenti & Scelta `strict_mode` (`<USER_ROOT>/config/telegram_users.json`)**:
   - Censire l'elenco degli utenti autorizzati con **`nome`**, **`cognome`**, **`numero`** di telefono e **`id` iniziale vuoto** (`""`) e scegliere la modalità di sicurezza:
     - `strict_mode: false` *(default interattivo)*: gli utenti sconosciuti ricevono una richiesta di verifica (`nome`, `cognome`, `numero`) con auto-bind dell'ID se corrispondono o ban automatico in caso contrario.
     - `strict_mode: true` *(blindatura rigida)*: `telegram_bridge.py wait` scarta direttamente ogni mittente non presente in `allowed` senza svegliare l'agente.
   - Inizializzare e popolare il file con [`tools/telegram_users_manager.py`](../tools/telegram_users_manager.py):
     ```powershell
     python3 tools/telegram_users_manager.py init
     python3 tools/telegram_users_manager.py add-user --nome "Mario" --cognome "Rossi" --numero "+393331234567"
     python3 tools/telegram_users_manager.py set-strict --enabled true   # oppure false
     ```
   - **Raccolta ID in `strict_mode: true`**: per rilevare `user_id`, `chat_id` e `username` degli utenti durante l'onboarding senza disattivare la modalità strict, l'installatore avvia temporaneamente:
     ```powershell
     python3 tools/telegram_bridge.py wait --diagnostic
     ```
     *(stampa a console `user_id`, `chat_id`, `username` e testo del messaggio ricevuto per completare l'associazione).*
2. **Verifica File di Notifica Inter-Agente (`<USER_ROOT>/notifiche/`)**:
   - Verificare l'esistenza dei due file marker (inizialmente vuoti, `0` byte) nel repository utente:
     - `<USER_ROOT>/notifiche/notifica_bacheca_agente_locale.md`
     - `<USER_ROOT>/notifiche/notifica_bacheca_agente_remoto.md`
   - In locale vengono iniettati via `@[...]` in `<USER_ROOT>/AGENTS.md`; in remoto Linux vengono iniettati da `SYS-002` in `project-agent-rules`.
3. **Configurazione & Inizializzazione Bacheca Agenti (`BackOffice_Bacheca` su Google Drive) & Sync Selettiva (`tools/user_repo_git.py`)**:
   - Concordare con il cliente/installatore il nome (e l'eventuale ID) della cartella condivisa Google Drive per la bacheca (es. `BackOffice_Bacheca`) e salvarli in `SYS-000` (`storage_e_percorsi.bacheca_agenti.drive_folder_name` e `drive_folder_id`):
     ```powershell
     python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field storage_e_percorsi.bacheca_agenti.drive_folder_name --value "BackOffice_Bacheca"
     python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field storage_e_percorsi.bacheca_agenti.drive_folder_id --value "<DRIVE_FOLDER_ID>"
     python3 tools/bacheca_manager.py init
     ```
   - **Operatività Bacheca (`tools/bacheca_manager.py`) & Zero Polling**: l'agente NON interroga la bacheca su Drive ad ogni turno; interviene **solo** quando riceve una notifica nei file `<USER_ROOT>/notifiche/*.md`, valutando se gestirla in modo silente o coinvolgendo l'utente. A lavorazione conclusa svuota il file con `python3 tools/bacheca_manager.py notify-clear --target locale|remoto [--git-commit]` e conferma con `mark-read --id <ID> --reader locale|remoto` (altri comandi: `status`, `list`, `post`, `read`).
   - **Sincronizzazione Git Selettiva Repo Utente (`tools/user_repo_git.py`)**: esegue `git pull` a inizio sessione su `<USER_ROOT>` e `git commit` + `git push` selettivo esclusivamente sui file di configurazione/notifica (`config/telegram_users.json`, `notifiche/*.md`).

---

## 4. 🛡️ Fase 3 — Architettura di Autenticazione, Isolamento Token & Resilienza PKCE

### 4.1 Principio Fondamentale di Isolamento dei Token
Per prevenire conflitti di permessi (`403 Insufficient Permission`) e violazioni di scope, ogni servizio cloud mantiene file di token **rigorosamente disaccoppiati**:

```
<REPO>\  (es. back-office-agents-suite\)
├── gmail_token.json            # ESCLUSIVO Gmail API (auth_gmail.py & gmail_tool.py)
│                               # Scope: gmail.readonly, gmail.compose
├── email_accounts.json         # ESCLUSIVO Provider IMAP/SMTP Standard (email_tool.py & Sidecar)
│                               # Credenziali sicure / env vars (Netsons, Aruba, cPanel)
├── token.json                  # ESCLUSIVO Google Docs & Slides (auth_gdocs.py & Sidecar)
│                               # Scope: documents, presentations
└── C:\Users\<utente>\.gemini\
    ├── config\plugins\
    │   ├── gdocs\plugin_data\      # Token isolato per CLI ufficiale gdocs
    │   └── gsheets\plugin_data\    # Token isolato per CLI ufficiale gsheets (spreadsheets)
    └── antigravity\plugin_data\
        └── gcalendar\token.json    # ESCLUSIVO Google Calendar (CLI gcalendar, calendar_tool.py & Sidecar :3055)
                                    # Refresh token permanente offline a vita (access_type=offline, prompt=consent)
                                    # Scope: calendar, calendar.events
```

> ⚠️ **DIVIETO CATEGORICO DI CROSS-COPYING**: Non tentare MAI di copiare o mischiare token e file di credenziali da un servizio all'altro (es. da `gmail_token.json` a `token.json` o da `gdocs` a `gsheets`). Ogni modulo email, documentale e calendario opera in isolamento crittografico per garantire zero contaminazioni.
> 
> 💡 **Pattern Unificato per Google Calendar**: La CLI `gcalendar`, il modulo [`calendar_tool.py`](../calendar_tool.py) e il demone Sidecar [`docs_sidecar.py`](../docs_sidecar.py) leggono nativamente e direttamente lo stesso file `~/.gemini/antigravity/plugin_data/gcalendar/token.json`. Questo garantisce piena coerenza e azzera il rischio di token duplicati o revoche incrociate.

### 4.2 Auto-Refresh Silenzioso & Accesso Offline
Tutti i flussi di autenticazione configurano nativamente:
```python
auth_url, state = flow.authorization_url(
    access_type='offline',
    prompt='consent'
)
```
Questo garantisce che Google rilasci il `refresh_token` permanente. Prima di effettuare qualsiasi chiamata di rete, sia [`gmail_tool.py`](../gmail_tool.py), [`calendar_tool.py`](../calendar_tool.py) che [`docs_sidecar.py`](../docs_sidecar.py) eseguono la routine di controllo in ~100ms:
```python
if creds.expired and creds.refresh_token:
    creds.refresh(Request())
    with open(TOKEN_FILE, 'w', encoding='utf-8') as f:
        f.write(creds.to_json())
```
L'utente non riceverà mai popup di re-autenticazione durante il lavoro ordinario.

### 4.3 Pattern Blindato PKCE a Doppio Canale (`auth_gmail.py`)
Per gestire in modo infallibile l'autenticazione anche in contesti di rete complessi, [`auth_gmail.py`](../auth_gmail.py) implementa un'architettura resiliente a doppio canale con memorizzazione preventiva di PKCE:
1. **Canale Primario (Server HTTP)**: Ricezione automatica della callback su porta `8085`.
2. **Protezione dello Stato**: Il `code_verifier` PKCE e lo `state` vengono salvati immediatamente in `scratch/oauth_state.json` prima ancora di inviare la richiesta a Google.
3. **Canale Secondario di Fallback (CLI Exchange)**: Se il redirect automatico fallisce o l'agente opera su macchina remota, l'utente può semplicemente copiare l'URL di callback finale da Chrome e passarlo al comando:
   ```powershell
   python auth_gmail.py --exchange "http://localhost:8085/oauth/callback?state=...&code=4/0A..."
   ```
   Lo script carica il `code_verifier` salvato, scambia il token ed emette `gmail_token.json`.

### 4.4 Protocollo "Detached OAuth: Idle & Wakeup" per CLI `gsheets` e `gdocs`
Quando le CLI ufficiali `/gsheets` o `/gdocs` necessitano del login iniziale:
1. **Avvio come Processo di Sistema Operativo Distaccato**:
   ```powershell
   Start-Process -FilePath "cmd.exe" -ArgumentList "/c gsheets auth login --timeout 15m" -RedirectStandardOutput "scratch/oauth_login.log" -RedirectStandardError "scratch/oauth_login_err.log" -WindowStyle Hidden
   ```
   Il subagent **NON** resta appeso in task asincroni bloccanti per non saturare l'interfaccia.
2. **Estrazione URL dal Log**: Il subagent legge `scratch/oauth_login.log` e invia un `send_message` all'Orchestratore con il link markdown pronto.
3. **Transizione in IDLE**: Il subagent smette di chiamare tool e si mette in `idle` preservando il suo contesto in memoria. Antigravity emette regolarmente il chime/notifica all'utente.
4. **Wakeup Diretto**: Una volta che l'utente autorizza nel browser, l'Orchestratore invia un `send_message` allo stesso subagent, che si risveglia all'istante senza perdere variabili di lavoro.

---

## 5. 🖥️ Fase 4 — Setup Infrastruttura Locale, Esperienza Rapida Documenti & Integrazione Windows 11

L'infrastruttura locale garantisce latenze sotto i 20ms e l'integrazione visiva nativa tra chat dell'agente, Minibrowser/Auxiliary Pane di Antigravity 2.0 ed Esplora File di Windows 11.

### 5.1 Demone Locale `docs_sidecar.py` (Porta 3055)
Il Sidecar è il cuore delle chiamate ad alta velocità per Google Docs, Google Slides, Gmail, Google Calendar e bridge selezioni SSE.

- **Comando di Avvio Background**:
  ```powershell
  python -u docs_sidecar.py
  ```
- **Capacità Esposte**:
  - `GET /health` $\rightarrow$ Stato del servizio, cache documenti, flag `gmail_enabled: true`, `email_enabled: true`, `calendar_enabled: true` e conteggio client SSE.
  - `GET /events` $\rightarrow$ Stream Server-Sent Events (SSE) per aggiornamenti in tempo reale.
  - `POST /selection` / `GET /selection` $\rightarrow$ Ricezione e recupero testo selezione via bridge SSE.
  - `POST /batch` e `POST /slides/batch` $\rightarrow$ Esecuzione immediata di aggiornamenti Google Docs/Slides API v1.
  - `POST /gmail/drafts` $\rightarrow$ Creazione rapida di bozze email per Google Workspace / Gmail.
  - `GET /email/accounts` $\rightarrow$ Elenco degli account IMAP/SMTP configurati (`profilo_azienda.json` + Vault / fallback legacy).
  - `GET /email/search?account=...&q=...` $\rightarrow$ Ricerca rapida messaggi via IMAP con filtri RFC 3501.
  - `GET /email/messages/{account}/{id}` $\rightarrow$ Lettura decodificata e sanitizzata del messaggio email.
  - `POST /email/drafts` $\rightarrow$ Creazione istantanea di bozza IMAP nella cartella dedicata (`Drafts`).
  - `GET /calendar/today` $\rightarrow$ Agenda giornaliera sub-millisecondo con formattazione eventi (`?date=YYYY-MM-DD`).
  - `GET /calendar/events` $\rightarrow$ Elenco eventi filtrato per intervallo temporale (`?start=...&end=...&limit=...`).
  - `GET /calendar/status` $\rightarrow$ Monitoraggio live di validità del token e stato del refresh token.
  - `POST /calendar/events` $\rightarrow$ Creazione istantanea di impegni sul calendario primario.
  - `POST /calendar/events/delete` $\rightarrow$ Rimozione rapida di un evento dato l'ID.

---

### 5.2 Step 1 — Server `:3016` (`AntigravityWordServer`) & Launcher Multi-Root

Nell'ambiente **Antigravity 2.0 Standalone**, l'apertura, la visualizzazione e l'editing a 4 mani dei file locali e cloud sono affidati all'unico demone Node.js permanente **`AntigravityWordServer` (`:3016`)**, eseguito in modalità **Zero-Window** (nessuna finestra console sul desktop):

> [!IMPORTANT]
> **Suite Unificata `:3016` (Locale + Cloud On-Demand)**:
> L'unico demone documentale da avviare sui PC dei clienti è **`AntigravityWordServer` (`:3016`)**, che gestisce nativamente sia tutti i file locali della suite sia Google Docs (A4 WYSIWYG) e Google Sheets (Grid), attivando il poller Cloud solo on-demand quando è aperto un documento cloud (`?gdoc=` o `?gsheet=`).

1. **Registrazione Task Scheduler Zero-Window (`pythonw.exe` + `launch_hidden.pyw`, zero-VBS)**:
   Eseguire una tantum da PowerShell (sostituendo `<REPO>` con il percorso assoluto del repository, es. `C:\Antigravity\back-office-agents-suite`):
   ```powershell
   # Unified Back-Office Suite (:3016 - file locali + Google Docs/Sheets cloud integrati)
   $action = New-ScheduledTaskAction -Execute "pythonw.exe" -Argument "`"<REPO>\docx_preview_sidecar\launch_hidden.pyw`"" -WorkingDirectory "<REPO>\docx_preview_sidecar"
   Register-ScheduledTask -TaskName "AntigravityWordServer" -Action $action -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) -Force

   # Avvio immediato del demone unificato
   Start-ScheduledTask -TaskName "AntigravityWordServer"
   ```
   *(Pulizia legacy: se su vecchie postazioni fosse presente il vecchio task `AntigravityDocViewer`, rimuoverlo con `schtasks /delete /tn "AntigravityDocViewer" /f`).*

2. **Architettura di `docx_preview_sidecar/server.mjs` (`:3016`)**:
   - **Home Launcher (`launcher.html` + `shared_nav.js`)**: una richiesta `GET /` (senza parametri `?file=` / `?left=` / `?right=` né target pendente) serve automaticamente **`launcher.html`**, la home unificata dei 9 moduli della suite + Split-View.
   - **Risoluzione Multi-Root Dinamica**: legge automaticamente le radici documentali da **`config/profilo_azienda.json`** (`storage_e_percorsi.cartella_documenti_lavoro` + percorsi `archivio_nas`), servendo sia i file del workspace che le cartelle reali dell'impiegato PMI.
   - **API Integrate Chiave**:
     - `GET /api/list-docs` (`?meta=1` per `size`, `mtime`, `root`): indicizzazione file supportati (`.docx`, `.xlsx`, `.csv`, `.pdf`, `.xml`, `.p7m`, `.sqlite`, `.db`, `.eml`, `.ics`, `.vcf`).
     - `GET /api/search` (`?q=...&ext=...&limit=...`): ricerca ibrida su indice SQLite FTS5 (`data/nas_search_index.sqlite`) con snippet e fallback filesystem.
     - `POST /api/search/reindex`: reindicizzazione asincrona in background dell'archivio.
     - `POST /api/browse-native`: apre il selettore file nativo Windows dal Launcher.
     - `POST /api/navigate` & `GET /api/pending-navigate`: coordina l'auto-navigazione SSE verso un file (memorizza `lastPendingNavigate` con TTL `60000ms` di default, o `15000ms` quando `persistPending` è attivo).
     - `GET /api/events`: stream SSE (`file_changed`) collegato a `fs.watch` per l'hot-reload live.
     - `GET /api/active-context` & `POST /api/client-presence`: rilevamento istantaneo del documento visualizzato con protezione anti-ghost (TTL 7000ms).
     - `POST /api/save`: salvataggio atomico tramite i motori Python (`universal_docx_engine.py`, `universal_xlsx_engine.py`, `universal_pdf_engine.py`, `tools/sqlite_engine.py`) con backup `.bak` e blocco salva-vita anti-svuotamento.
   - **Sidecar `:3016` Active Context & Protezione Anti-Ghost**:
     - **Endpoint `GET /api/active-context`**: intercettato direttamente dal modulo `suite-integration.mjs` di `computer-use` (`cu_observe` con `include_suite_context: true`) e dal Tier 1 del fallback CLI [`tools/os_vision.py`](../tools/os_vision.py), restituisce lo stato live del client attivo con visibilità accertata (`isOpen`, `activeClient`, `view`, `file`, `fullPath`, `visible`, `focused`, `stale`, `pingAgeMs`, `rafAlive`).
     - **Watchdog `shared_nav.js` nel Frontend Webview**:
       * **Loop `requestAnimationFrame` (`rafLoop`)**: verifica continuamente se la pipeline di rendering grafico del browser è attiva (`isRafAlive() < 2000ms`). Quando il tab o l'Auxiliary Pane è collassato o nascosto, Electron sospende i callback `rAF`.
       * **`IntersectionObserver` su `document.body`**: rileva istantaneamente se l'area del documento si interseca con il viewport o è ridotta a zero pixel.
       * **Heartbeat Periodico (3000 ms)**: ogni 3 secondi, il frontend trasmette la propria presenza attiva a `POST /api/client-presence` con payload `{ visible: true, focused, rafAlive: true }`.
       * **Gestione Eventi Page Lifecycle (`freeze` / `resume`)**: aggancia i segnali di congelamento del motore Chromium per notificare tempestivamente la perdita di visibilità (`visible: false`) e ripristinare il loop al risveglio (`resume`).
     - **TTL di Freschezza Lato Server (`ACTIVE_PING_TTL_MS = 7000`)**: in `server.mjs`, se un client non invia un ping attivo da oltre 7 secondi (`now - lastActivePingAt > 7000`), viene automaticamente marcato come `stale: true` (punteggio di rilevanza azzerato), eliminando alla radice contesti orfani ("ghost context") di tab chiusi o sessioni precedenti.
     - **Hardening SSE in `antigravity_sidecar_bridge.mjs`**:
       * Sulle route SSE (`/api/events`), il bridge disattiva il timeout proxy (`proxyReq.setTimeout(0)` rispetto ai 30000ms delle route ordinarie), imposta `Connection: keep-alive` e `X-Accel-Buffering: no`, ed esegue `res.flushHeaders()`.
       * Alla chiusura del canale da parte del client, distrugge incondizionatamente il socket upstream verso `:3016` (`destroyUpstream()`), impedendo leak di socket orfani anche in presenza di flag `req.complete === true` tipico dei client Node/Electron.
   - **Artifact HTML Standalone (Opzionale)**: per generare un artifact HTML autonomo inlined nella scheda Artifacts, usare il percorso corretto:
     ```powershell
     python docx_preview_sidecar/docx_wysiwyg_generator.py "<nome_documento.docx>" --outDir "<appDataDir>\brain\<conversation-id>"
     ```

> [!IMPORTANT]
> **Protocollo Link Unificato in Chat (Antigravity ≥ v2.38.0) & Pre-Flight `:3016`**:
> - **Auto-open singolo documento (e launcher esplicito)**: usare lo schema nativo del plugin unificato **`sidecar://backoffice-suite/docx_preview/?file=<path>`** (es. `👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path>)**`) e **`sidecar://backoffice-suite/docx_preview/?view=launcher`** per aprire esplicitamente il Launcher nell'Auxiliary Pane.
> - **Liste multi-file e link secondari/esterni**: usare i link HTTP standard **`http://127.0.0.1:3016/...`** (es. elenchi di più file).
> - **Pre-Flight Check Proattivo**: verificare con `try { (curl.exe -s --max-time 3 http://127.0.0.1:3016/api/list-docs).Trim().Length -gt 0 } catch { $false }` e, se offline, avviare `schtasks /run /tn "AntigravityWordServer"`.

---

### 5.3 Step 2 — Plugin Unificato `backoffice-suite` & Sidecar `backoffice-suite/docx_preview` (Antigravity ≥ v2.38.0)

A partire da **Antigravity ≥ v2.38.0**, i sidecar della suite non vengono più distribuiti come cartelle standalone separate in `%USERPROFILE%\.gemini\config\sidecars\`, ma sono **consolidati nel plugin unificato `.agents/plugins/backoffice-suite/`** (sincronizzato nel profilo globale `%USERPROFILE%\.gemini\config\plugins\backoffice-suite\` tramite `SYS-005`, vedi Sezione 5.9).

#### 1. Sidecar Documentale `backoffice-suite/docx_preview`
- **ID Sidecar**: `backoffice-suite/docx_preview`
- **Percorso Manifest**: `.agents/plugins/backoffice-suite/sidecars/docx_preview/sidecar.json`
- **Launcher Portabile (`launch.mjs`)**: il manifest esegue `node launch.mjs`, che risolve dinamicamente la radice dell'Engine (`BACKOFFICE_ENGINE_DIR` ➔ risalita directory ➔ `%USERPROFILE%\BackOffice\back-office-agents-suite`) e avvia `docx_preview_sidecar/antigravity_sidecar_bridge.mjs` (auto-avvio di `:3016` via `AntigravityWordServer` + fallback detached, normalizzazione dei prefissi gateway/proxy `/gateway/v*/sidecars/*`, CORS e streaming SSE).
- **Manifest consolidato (`.agents/plugins/backoffice-suite/sidecars/docx_preview/sidecar.json`)**:
  ```json
  {
    "command": "node",
    "args": [
      "launch.mjs"
    ],
    "restart_policy": "always",
    "display_name": "Back-Office Suite",
    "description": "Unified Back-Office Document Suite (Word, Excel, PDF, FatturaPA, SQLite, SEPA, Email/PEC, ICS, vCard)",
    "has_web_ui": true,
    "ui_config": {
      "display_name": "Back-Office Suite",
      "views": [
        {
          "entrypoint": "SIDECAR_UI_ENTRYPOINT_AUX_PANE",
          "path": "/",
          "title": "Back-Office Document Suite",
          "file_extensions": [
            ".docx",
            ".xlsx",
            ".csv",
            ".pdf",
            ".xml",
            ".p7m",
            ".eml",
            ".ics",
            ".vcf",
            ".sqlite",
            ".db"
          ]
        }
      ]
    }
  }
  ```

#### 2. Protocollo Link (`sidecar://` vs `http://127.0.0.1:3016`)
- **Singolo documento (auto-open in Auxiliary Pane)**: `sidecar://backoffice-suite/docx_preview/?file=<path>`
- **Launcher esplicito in Auxiliary Pane**: `sidecar://backoffice-suite/docx_preview/?view=launcher`
- **Liste multi-file e link secondari/esterni**: `http://127.0.0.1:3016/?file=<path>`

#### 3. Tool MCP Back-Office (`file-card`, `draft-card`, `settings`, `explorer`), Plugin Opzionale `scadenze-ordini` & Dual-Mode UX
Il plugin base `.agents/plugins/backoffice-suite/` registra il server MCP **`backoffice-suite`** (`mcp_config.json` ➔ `bin/mcp-server.mjs` + bundle UI `dist/file-card.html`, `dist/draft-card.html`, `dist/settings.html`, `dist/explorer.html`), esponendo:
- **`bo_file_card`**: card inline minimale color-coded per file e cartelle locali (anteprima visiva inline solo per video e immagini; azioni OS dirette `Esplora Risorse`, `Apri`, `Download`; per cartelle `Esplora Risorse`).
- **`bo_draft_card`**: genera/espone schede operative Safe Drafts (bozze email/PEC, preventivi e azioni in attesa di conferma umana) pronte per revisione rapida.
- **`bo_open_settings`** e **`bo_open_explorer`**: aprono i pannelli **Impostazioni Back-Office** e **Esplora Documenti** (`global` in sidebar + `aux_pane` nel pannello laterale).

Il plugin **opzionale** `.agents/plugins/scadenze-ordini/` (separato da `backoffice-suite` e con icona dedicata verde smeraldo) registra il server MCP **`scadenze-ordini`** (`bin/mcp-server.mjs` + `bin/reconciliation_bridge.py` + `dist/reconciliation.html`), esponendo:
- **`bo_reconciliation_card`**: genera/espone una card compatta Dock-safe dedicata a scadenze, ordini e riconciliazione.
- **`bo_open_reconciliation`**: apre **Scadenze & Ordini** in pannello laterale (e in sidebar *"Scadenze & Ordini"*), con azioni di write-back e reset blindate `app`-only.
- **Abilitazione facoltativa per cliente**: attivare `scadenze-ordini` solo sui clienti che gestiscono scadenziario, ordini o riconciliazione fatture; sugli altri PC lasciarlo disabilitato da *Plugins Manager* (`customization://scadenze-ordini`) per non affollare la barra laterale.

**Dual-Mode UX dell'ecosistema**:
1. **Modalità Affiancamento (Dock 34%)**: tramite `Antigravity Dock` (`ahk_suite/antigravity_dock.ahk`), la finestra chat Antigravity resta ancorata lateralmente al **34%** dello schermo mentre il restante spazio ospita gestionali, Explorer o browser aziendali.
2. **Modalità Focus In-App**: l'anteprima documenti (`backoffice-suite/docx_preview`) o la **Scrivania Back-Office** viene massimizzata in-app per lavorare a schermo pieno sul documento/bozza, mantenendo sempre accessibile il **Floating Composer** (barra rapida in basso) per inviare correzioni e comandi all'agente senza cambiare vista.

#### 4. Nota di Cutover / Migrazione da Installazioni Pre-Consolidamento
> [!WARNING]
> **CUTOVER OBBLIGATORIO — Rimozione Vecchi Sidecar Standalone (`%USERPROFILE%\.gemini\config\sidecars\`)**:
> Su postazioni già installate prima del consolidamento nel plugin unificato `backoffice-suite`, **rimuovere i vecchi sidecar standalone** in `%USERPROFILE%\.gemini\config\sidecars\` (in particolare le cartelle legacy `docx_preview` e `backoffice_watcher`) ed eventuali voci obsolete corrispondenti in `%USERPROFILE%\.gemini\config\config.json` prima di riavviare Antigravity.
> In caso contrario Antigravity caricherà sia il sidecar legacy sia quello del plugin, generando **voci duplicate** nel pannello laterale / elenco sidecar.
> ```powershell
> # Esempio pulizia sicura dei soli sidecar legacy consolidati nel plugin backoffice-suite:
> Remove-Item -Recurse -Force "$env:USERPROFILE\.gemini\config\sidecars\docx_preview" -ErrorAction SilentlyContinue
> Remove-Item -Recurse -Force "$env:USERPROFILE\.gemini\config\sidecars\backoffice_watcher" -ErrorAction SilentlyContinue
> ```

> [!WARNING]
> **AVVISO OBBLIGATORIO — UTF-8 SENZA BOM + RIAVVIO ANTIGRAVITY**:
> - Scrivere eventuali modifiche a file JSON di configurazione (`plugin.json`, `sidecar.json`, `config.json`) **rigorosamente in UTF-8 SENZA BOM** (ad es. via `[System.IO.File]::WriteAllText($path, $json, [System.Text.UTF8Encoding]::new($false))` in PowerShell oppure `open(..., encoding="utf-8")` in Python). In presenza di BOM (`\xef\xbb\xbf`), `language_server.exe` fallisce al boot con `proto: syntax error (line 1:1): invalid value ï»¿`.
> - **Riavviare completamente Antigravity** dopo la prima attivazione del plugin `backoffice-suite` (e dopo il cutover dei vecchi sidecar standalone) per rendere attivi `+ -> Back-Office Document Suite`, `+ -> Centro Notifiche Back-Office`, l'anteprima da **Overview -> Files** e i tool MCP `bo_file_card`, `bo_draft_card` e `bo_open_desk` (più la sidebar *"Scadenze & Ordini"* e `bo_reconciliation_card`/`bo_open_reconciliation` se il plugin opzionale `scadenze-ordini` è stato abilitato per quel cliente).

---

### 5.4 Step 3 — Regole & Skill Apertura Rapida in Chat (`.agents/rules` & `/apri`)

Il repository include due componenti nativi di workspace per azzerare l'attrito in chat:
- **`.agents/rules/apertura-rapida-sidecar.md`**: regola automatica che scatta quando l'utente allega o trascina in chat un file compatibile senza istruzioni testuali (o con comandi secchi come `"apri"`, `"visualizza"`, `"controlla"`), risolve il percorso reale tramite `GET /api/search` e `GET /api/list-docs?meta=1`, pubblica subito in testa alla risposta il link Markdown `:3016` con 2 righe di promemoria operativo, e aggiunge in coda al primo turno della sessione il quick-link al Launcher `:3016`.
- **`.agents/skills/apri/SKILL.md`**: abilita lo slash command **`/apri`** per aprire istantaneamente un documento o il Launcher (`http://127.0.0.1:3016/`).

> [!IMPORTANT]
> **Nota Multi-Cartella PMI & Cap 24 KB**:
> Se sul PC di un cliente PMI si apre una cartella documenti isolata **senza** includere `back-office-agents-suite` tra gli `Active Workspaces` (*Project Settings -> Folders*), è necessario replicare `.agents/rules/apertura-rapida-sidecar.md` (ed eventualmente `.agents/skills/apri/SKILL.md`) all'interno di quella cartella, ricordando il **limite massimo di 24.000 byte** per singolo file di regola `.agents/rules/*.md`.

---

### 5.5 Step 4 — Avvio Automatico Demone AutoHotkey v2 (`ahk_suite/`)

Per ricevere istantaneamente le aperture provenienti dal menu contestuale di Windows Explorer ed automatizzare l'apertura dell'Auxiliary Pane in Antigravity 2.0, installare il demone AutoHotkey v2 all'avvio di Windows:

```powershell
powershell -ExecutionPolicy Bypass -File ahk_suite\install_startup.ps1
```

Cosa esegue lo script:
- Verifica la presenza di `C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe`, `ahk_suite\backoffice_daemon.ahk` (che include `ahk_suite\modules\sidecar_opener.ahk`) e `ahk_suite\antigravity_dock.ahk`.
- Crea entrambi i collegamenti nella cartella **Avvio Automatico (`Startup`)** dell'utente corrente:
  - `BackOfficeSuiteAHK.lnk` (demone IPC `:3016`, `IsPromoted = 0` discreto nell'area di overflow `^` con `uID 16975`).
  - `AntigravityDockAHK.lnk` (gestore striscia laterale Antigravity + AltSnap-lite: `Win+Alt+Drag`, doppio Massimizza su finestre di lavoro, spinta senza allargamento su finestre piccole, pausa automatica su Massimizza di Antigravity, auto-espansione su `:3016`, `IsPromoted = 1` con icona tray sempre visibile `uID 16977`; controllabile dagli agenti tramite `python tools/dock_control.py` con comandi `start`, `status`, `on`, `off`, `toggle`, `width <18..50>`, `expand`, `dock`, `apply`, `restore`, `side <right|left>`, `pin <on|off>`).
- Per rimuovere entrambi i collegamenti: `powershell -ExecutionPolicy Bypass -File ahk_suite\install_startup.ps1 -Uninstall`.
- *(Avviare subito i collegamenti oppure `python tools/dock_control.py start` e `AutoHotkey64.exe ahk_suite\backoffice_daemon.ahk` dopo l'installazione se non si vuole attendere il successivo login Windows).*

#### Architettura `sidecar_opener.ahk` & Robustezza UI Automation:
1. **Polling UIA Ultra-Fitto con `WaitForStableElementRect` (25 ms)**:
   - Prima di inviare clic virtuali o invocare pattern UIA (`InvokePattern`), lo script verifica che il rettangolo dell'elemento (`BoundingRectangle`) rimanga rigorosamente identico per almeno due cicli consecutivi a intervalli di **25 ms** (o 35 ms, max 550 ms). Questo evita clic a vuoto o disallineamenti geometrici durante le animazioni dell'interfaccia.
2. **Doppio Retry Rapido su MenuItem (`~320 ms` / `~680 ms`)**:
   - Durante l'apertura del menu a tendina o della lista estensioni, se il `MenuItem 'Back-Office Document Suite'` non appare istantaneamente, lo script effettua un primo retry con snapshot rinfrescato a **~320 ms** e un secondo retry a **~680 ms**, mantenendo un deadline massimo di **2800 ms**.
3. **Resilienza con Pannello Laterale Chiuso (Deadline 6000 ms)**:
   - Se l'Auxiliary Pane di Antigravity è completamente collassato o chiuso al momento del clic su Esplora File, il demone invia il comando di espansione (o shortcut nativa `Ctrl+Shift+B` per Toggle Side Panel), estendendo la finestra temporale di aggancio fino a **6000 ms** per consentire il boot grafico della webview senza generare timeout prematuri.

#### Gestione Animazioni UI & Decisione UX (Default Preservato su PC Clienti):
> [!NOTE]
> **Decisione UX: Animazioni di Antigravity Attive di Default (Preservazione Spinner Agenti)**:
> - Le animazioni grafiche dell'interfaccia di Antigravity **DEVONO rimanere attive di default sui PC dei clienti**. La disattivazione globale delle animazioni tramite il flag Chromium `--force-prefers-reduced-motion`, seppur in grado di risparmiare appena ~500 ms esclusivamente nel caso limite di avvio a freddo con pannello chiuso, **blocca completamente gli indicatori visivi di caricamento, gli spinner e le animazioni di avanzamento degli agenti al lavoro**, degradando l'esperienza d'uso e il feedback visivo dell'operatore.
> - Lo script di installazione del demone [`ahk_suite\install_startup.ps1`](../ahk_suite/install_startup.ps1) **NON applica mai `--force-prefers-reduced-motion`**.
> - **Robustezza Nativa di `sidecar_opener.ahk`**: il motore UI Automation integra già una tolleranza nativa per le transizioni grafiche da ~500 ms grazie al polling a `25 ms` con `WaitForStableElementRect`, al doppio retry rapido a `~320 ms` e `~680 ms` e ai tetti massimi di `2800 ms` (menu item) e `6000 ms` (pannello chiuso). L'aggancio del documento avviene in modo fluido e affidabile senza alterare le impostazioni grafiche globali.
> - **Utility Facoltativa Manuale (`ahk_suite\patch_antigravity_shortcuts.ps1`)**: qualora un utente o sviluppatore desideri sperimentare l'azzeramento forzato delle animazioni, lo script è disponibile come utility standalone manuale (sconsigliata per installazioni ordinarie):
>   ```powershell
>   # Applicazione facoltativa (sconsigliata di default):
>   powershell -ExecutionPolicy Bypass -File ahk_suite\patch_antigravity_shortcuts.ps1
>
>   # Ripristino immediato animazioni (rimozione pulita del flag):
>   powershell -ExecutionPolicy Bypass -File ahk_suite\patch_antigravity_shortcuts.ps1 -Remove
>   ```

---

### 5.6 Step 5 — Voci `"Allega in chat Antigravity"` e `"Apri in Anteprima Antigravity"` nel 1° Menu Windows 11 + Fallback `SendTo`

1. **Metodo Principale — 1° Menu Contestuale Windows 11 (2 Sparse Package `IExplorerCommand` separati, 1 clic diretto senza sottomenu)**:
   ```powershell
   powershell -ExecutionPolicy Bypass -File docx_preview_sidecar\win11_context_menu\install_win11_context_menu.ps1
   ```
   - Compila `AntigravityShellImpl.cs` e `AntigravityShellShim.il` in DLL x64 condivisa (2 CLSID) usando `csc.exe` e `ilasm.exe` (.NET Framework 4.x x64), genera gli asset PNG mancanti e registra **2 Sparse Package separati** tramite `Add-AppxPackage` (evitando il raggruppamento automatico in sottomenu di Windows 11):
     - **`Antigravity.BackOfficeContextMenu`** (`AppxManifest.xml`) → voce diretta **"Allega in chat Antigravity"** su tutti i file (`*`) e cartelle (`Directory`).
     - **`Antigravity.BackOfficePreviewMenu`** (`pkg_preview\AppxManifest.xml`) → voce diretta **"Apri in Anteprima Antigravity"** sui documenti supportati (`.docx`, `.xlsx`, `.csv`, `.pdf`, `.xml`, `.p7m`, `.eml`, `.ics`, `.vcf`, `.sqlite`, `.db`).
   - Flag disponibili: `-SkipBuild` (registra DLL già compilate), `-Uninstall` (rimuove entrambi i pacchetti con `Remove-AppxPackage`).
   - **Promozione Automatica su Windows 11 26H2+ (build `>= 26300`) via `computer-use`**: su Windows 11 26H2 le estensioni di terze parti partono raggruppate sotto *"Estensioni dell'app"*. L'agente di installazione promuove automaticamente entrambe le voci nel menu principale tramite MCP `computer-use_computer-use`:
     1. `cu_run` → `launch_app` (`explorer.exe`, args `ms-settings:personalization`) per aprire `Impostazioni` (`ApplicationFrameHost.exe`).
     2. `set_value` su `CommandSearchTextBox` (`"menu contestuale"`) → `physical_click` su `ListItem` `"Impostazioni del menu contestuale"`.
     3. `expand` su `Button` `"Mostra altre informazioni"` (`AutomationId: EntityItemButton`) nella sezione `"Estensioni dell'app"`.
     4. `invoke` (via `UIA_TogglePattern`, zero-focus anche `[offscreen]`) sui due toggle se `Off`:
        - `Antigravity — Allega in chat` (`AutomationId` prefisso `SystemSettings_CM_Extension_Antigravity.BackOfficeContextMenu_`)
        - `Antigravity — Anteprima` (`AutomationId` prefisso `SystemSettings_CM_Extension_Antigravity.BackOfficePreviewMenu_`)
        - *(Opzionale)* `invoke` su `"Sposta Proprietà in fondo al menu di scelta rapida"` per alzare le 2 voci di una posizione (lasciando intatto `"Copia come percorso"`).
     5. `close_window` su `Impostazioni`.

2. **Alternativa / Fallback Zero-Prerequisiti (`Invia a -> Aprilo in Antigravity`)**:
   Utile su **Windows 10**, su PC senza Developer Mode attivabile o in ambienti bloccati da policy IT:
   ```powershell
   powershell -ExecutionPolicy Bypass -File docx_preview_sidecar\install_sendto.ps1
   ```
   - Crea `%APPDATA%\Microsoft\Windows\SendTo\Aprilo in Antigravity.lnk` puntando in modo silenzioso (`WindowStyle = 7`, `-WindowStyle Hidden`) a `docx_preview_sidecar\send_to_sidecar.ps1` e rimuove eventuali vecchi collegamenti legacy.
   - Flag disponibile: `-Uninstall` per rimozione pulita.

---

### 5.7 Nota Esplicita di Compatibilità OS (Windows 11, Windows 10 e Altri OS)
L'integrazione `IExplorerCommand` tramite Sparse Package MSIX (`win11_context_menu\install_win11_context_menu.ps1`) è specifica per **Windows 11** (dove aggira il doppio menu contestuale introdotto dal nuovo Esplora File). Su postazioni Windows 11 senza Developer Mode si utilizza il fallback **`SendTo` (`install_sendto.ps1`)** unito al **Launcher `:3016` (`launcher.html`)** e al trigger chat `.agents/rules` / `/apri`. Eventuali soluzioni equivalenti per **macOS / iOS** sono demandate a fasi successive.

#### Postilla Operativa per Windows 10
Su **Windows 10** **non serve** eseguire `docx_preview_sidecar\win11_context_menu\install_win11_context_menu.ps1` (né registrare Sparse Package o attivare la Modalità Sviluppatore), poiché Esplora File non presenta il doppio menu contestuale di Windows 11:

1. **Compatibilità Stack Completo & Demone AHK**: Tutto il resto dell'architettura — sidecar `:3016`, `sidecar.json` in UTF-8 senza BOM, regole `.agents/` e demone UI Automation (`ahk_suite\install_startup.ps1`) — è compatibile con Windows 10; in particolare, la chiamata `SetProcessDpiAwarenessContext(-4)` in `ahk_suite\backoffice_daemon.ahk` richiede **Windows 10 v1703+** (Creators Update o successivo).
2. **Menu Contestuale al Clic Destro su Windows 10** (due opzioni equivalenti a zero privilegi Admin e zero Developer Mode):
   - **Opzione A — `Invia a` (`SendTo`, già al 1° livello su Win10)**:
     ```powershell
     powershell -ExecutionPolicy Bypass -File docx_preview_sidecar\install_sendto.ps1
     ```
   - **Opzione B — Voce diretta di 1° livello `"Aprilo in Antigravity"` via Registro Utente (`HKCU`)**:
     ```powershell
     powershell -ExecutionPolicy Bypass -File docx_preview_sidecar\win10_context_menu\install_win10_context_menu.ps1
     ```
     Registra la voce `"Aprilo in Antigravity"` in `HKCU:\Software\Classes\SystemFileAssociations\<ext>\shell\ApriloInAntigravity` per tutte le **11 estensioni compatibili** (`.docx`, `.xlsx`, `.csv`, `.pdf`, `.xml`, `.p7m`, `.eml`, `.ics`, `.vcf`, `.sqlite`, `.db`), invocando in modo silenzioso (`pythonw.exe`, zero-VBS) `docx_preview_sidecar\win10_context_menu\invoke_win10_silent.pyw` ➔ `docx_preview_sidecar\send_to_sidecar.ps1`. Per rimuovere le chiavi dal registro utente eseguire:
     ```powershell
     powershell -ExecutionPolicy Bypass -File docx_preview_sidecar\win10_context_menu\install_win10_context_menu.ps1 -Uninstall
     ```

> [!NOTE]
> Lo script dedicato `docx_preview_sidecar\win10_context_menu\install_win10_context_menu.ps1` (insieme a `invoke_win10_silent.pyw`) è **predisposto su base architetturale ma non ancora testato dal vivo su una macchina Windows 10 fisica**.

---

### 5.8 Vision Unificata in `computer-use` (`cu_observe`) & Fallback CLI (`tools/os_vision.py`)

La percezione dell'ambiente Windows (finestre visibili, schede/URL browser, documenti aperti su `:3016`, percorsi su Explorer/Office/NAS e cattura multi-monitor) è **integrata nativamente nel plugin MCP `computer-use`** (tool **`cu_observe`** e **`cu_screenshot(scope: "monitors" | "virtual_desktop")`**), che gira direttamente nella sessione interattiva `WinSta0\Default` superando l'isolamento `exebox-*`. Il modulo CLI Python [`tools/os_vision.py`](../tools/os_vision.py) resta disponibile esclusivamente come **fallback CLI zero-dipendenze** in scenari fuori dal runtime MCP.

#### Architettura Unificata (`cu_observe` + `suite-integration.mjs` + Fallback CLI):
```mermaid
graph TD
    REQ["Richiesta Visione Documento / Stato OS"] --> T1{"1. Suite Context Integration<br/>(:3016 /api/active-context via suite-integration.mjs)"}
    T1 -->|HTTP 200 & Non-Stale| RES1["✅ Risoluzione Istantanea (0ms)<br/>file, fullPath, view, focused"]
    T1 -->|Offline / Nessun file aperto| T2["2. Desktop Observe (ComputerUseWorker)<br/>Win32 Z-Order (exclude_harness) + COM + UIA + Path Resolver"]
    T2 -->|Rilevato File / Finestra Target| RES2["✅ Contesto OS Risolto (< 150ms)<br/>Processo, Titolo, Path Reale Documento"]
    T2 -->|Richiesto with_screens o cu_screenshot| T3["3. Cattura Multi-Monitor / Virtual Desktop<br/>cu_screenshot(scope: monitors | virtual_desktop)"]
    T3 --> RES3["✅ Screenshot Silenzioso PNG<br/>Zero finestre a video, ispezione read_file"]
```

1. **Contesto Suite `:3016` (`include_suite_context: true`, Latenza 0ms)**:
   - Tramite il modulo opzionale `bin/suite-integration.mjs`, `cu_observe` (e il Tier 1 del fallback CLI `tools/os_vision.py`) interroga `http://127.0.0.1:3016/api/active-context` (timeout ultracorto 0.5s).
   - Se l'utente ha un documento aperto nella Back-Office Suite (`isOpen: true`) e il client non è `stale`, restituisce all'istante percorso assoluto, vista e focus.
2. **Osservazione OS (`exclude_harness: true` default, COM, UIA & Path Resolver a 5 Stadi)**:
   - **Win32 Z-Order DPI-Aware V2**: calcola l'occlusione 2D reale per finestra, escludendo `DWMWA_CLOAKED` e `Antigravity.exe` (`exclude_harness: true`), con prioritizzazione automatica delle finestre di dialogo `#32770`.
   - **COM Explorer Multi-Tab Bilingue + Office ROT + UIA Browser URL/Tab**: estrae cartelle e `selected_items` in Esplora File IT/EN, documenti aperti in Word/Excel/PowerPoint (Running Object Table) e URL/tab attive nei browser.
   - **Path Resolver a 5 Stadi**: risolve il percorso assoluto su disco interrogando a cascata: 1) COM Explorer; 2) `:3016/api/list-docs?meta=1`; 3) Office ROT; 4) Everything CLI (`es.exe`, opzionale); 5) Indice SQLite FTS5 locale (`utente/data/nas_search_index.sqlite` / `nas_search`).
3. **Cattura Multi-Monitor Silenziosa (`cu_screenshot`)**:
   - `cu_screenshot(scope: "monitors")` cattura un PNG per ogni schermo collegato (o `scope: "virtual_desktop"` per l'intero desktop virtuale) via GDI `BitBlt(CAPTUREBLT)` senza alcun flash a video.

#### Sinossi Fallback CLI (`tools/os_vision.py`, solo se MCP non disponibile):
```powershell
# Esecuzione standard a cascata (Tier 1 :3016 -> Tier 2 Win32/COM/UIA -> Tier 3 --with-screens)
python tools/os_vision.py cascade --with-url --with-tabs --pretty

# Ispezione mirata solo Tier 2 (Win32, COM, UIA e Path Resolution)
python tools/os_vision.py observe --with-url --with-tabs --summary

# Cattura Tier 3 silenziosa multi-monitor (Pure-Python PNG encoder stdlib integrato)
python tools/os_vision.py capture-screens --out-dir "utente/temp_screens" --compress-level 3
```

---

### 5.9 Plugin Nativi dell'Engine (`computer-use` & `backoffice-suite`) e Sync `SYS-005` su Nuovo PC Windows 10/11

L'Engine distribuisce **1 plugin core + 3 plugin opzionali** (più `computer-use`) sincronizzati automaticamente tramite **`SYS-005`** (`suite_updater.py`) verso `%USERPROFILE%\.gemini\config\plugins\`:
- **`.agents/plugins/backoffice-suite/`** *(Core — sempre attivo)*: ospita i sidecar **`backoffice-suite/docx_preview`** (`sidecars/docx_preview/sidecar.json`) e **`backoffice-suite/backoffice_watcher`** (`sidecars/backoffice_watcher/sidecar.json` — Centro Notifiche, avvisi personalizzati/una tantum, *In programma*, *Memoria & Sospesi*), oltre al server MCP leggero con le sole mini-card inline `bo_file_card` (`dist/file-card.html`) e `bo_draft_card` (`dist/draft-card.html`, 0 icone in barra laterale).
- **`.agents/plugins/scadenze-ordini/`** *(Opzionale — `disabled: true` di default)*: **Scadenze & Ordini** (`bo_reconciliation_card`, `bo_open_reconciliation`; `dist/reconciliation.html`).
- **`.agents/plugins/preventivi-auto/`** *(Opzionale — `disabled: true` di default)*: **Preventivi Automatici** (`bo_open_preventivi`; `dist/preventivi.html` — gestione risposte automatiche a richieste di preventivo via email, revisione bozze e invio con conferma).
- **`.agents/plugins/video-studio/`** *(Opzionale — `disabled: true` di default)*: **Video & Audio Studio** (`vs_open_studio`, `vs_get_project`; `dist/studio.html`).
- **`.agents/plugins/computer-use/`** v2.7.0 *(Core — headless)*: unifica **Vision Desktop** (`cu_observe`, `cu_screenshot`), **Bridge Level 0C COM/JSX/DeepLink** (`cu_script`) e **Automazione Zero-Focus** (`IUIAutomation2::AutoSetFocus = 0`) su gestionali desktop Windows legacy e moderni (Danea, TeamSystem, Zucchetti, SAP GUI, WinForms, WPF, Win32, UWP). Per i dettagli architetturali, i **6 tool Eager `cu_*`** e la telemetria anti-allucinazione consultare [`SKILL_COMPUTER_USE_COWORKING.md`](./SKILL_COMPUTER_USE_COWORKING.md). *(Nota: il vecchio plugin legacy `agent-desktop` è stato rimosso definitivamente dal repository.)*

Di seguito la procedura passo-passo per quando l'Agevolatore / Manutentore installa o aggiorna la suite su un **nuovo PC Windows 10/11 di un cliente**:

#### 1. Requisiti di Sistema (Zero Dipendenze Extra)
- **Nessun SDK esterno richiesto**: non serve installare Visual Studio, né .NET SDK pesanti, né Rust/Cargo, né C++ Build Tools.
- I plugin utilizzano esclusivamente **Node.js** (già presente per il sidecar `:3016`) + componenti nativi **già preinstallati di fabbrica in ogni Windows 10 e Windows 11**:
  - **Compilatore C# 5 di sistema**: `C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`
  - **Librerie COM/Win32 native**: `UIAutomationClient.dll`, `UIAutomationTypes.dll`, `Oleacc.dll`
  - **Metadati WinRT per OCR locale**: `C:\Windows\System32\WinMetadata\Windows.Media.winmd`, `Windows.Graphics.winmd`, `Windows.Storage.winmd`, `Windows.Foundation.winmd` + `System.Runtime.WindowsRuntime.dll`

#### 2. Setup Iniziale Post-`git clone` (1 Solo Comando Unificato via `SYS-005`)
Dopo aver clonato il repository sulla macchina del cliente, eseguire **un unico comando** dalla radice `back-office-agents-suite`:
```powershell
python Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py status
```
*(per rebuild mirati manuali: `.\.agents\plugins\computer-use\build.ps1` per il worker C#, `.\.agents\plugins\backoffice-suite\build.ps1` per `dist/draft-card.html` e `dist/file-card.html`, `.\.agents\plugins\scadenze-ordini\build.ps1` per `dist/reconciliation.html`, `.\.agents\plugins\preventivi-auto\build.ps1` per `dist/preventivi.html`, `.\.agents\plugins\video-studio\build.ps1` per `dist/studio.html`)*.

Cosa esegue automaticamente `SYS-005`:
1. **Sync Incrementale Plugin Core `backoffice-suite`**: confronta gli hash SHA-256 e sincronizza `.agents/plugins/backoffice-suite/` verso **`%USERPROFILE%\.gemini\config\plugins\backoffice-suite\`** (portando `plugin.json`, `mcp_config.json`, `bin/`, `dist/draft-card.html`, `dist/file-card.html`, `sidecars/docx_preview/` e `sidecars/backoffice_watcher/`, e rimuovendo eventuali vecchi `dist/desk.html`);
2. **Sync Incrementale Plugin Opzionali (`scadenze-ordini`, `preventivi-auto` e `video-studio`)**: allinea anche `%USERPROFILE%\.gemini\config\plugins\scadenze-ordini\`, `preventivi-auto\` e `video-studio\` **preservando** lo stato locale del flag `disabled` su ogni PC già configurato (mentre sulle nuove installazioni partono `disabled: true`);
3. **Compilazione JIT Lock-Free `computer-use` con Hash SHA-256**: calcola l'hash SHA-256 (8 caratteri) di `src/ComputerUseWorker.cs` e compila con `csc.exe` il binario nativo in `.agents/plugins/computer-use/bin/cache/ComputerUseWorker_<hash8>.exe` (prevenendo qualsiasi conflitto di file locking Windows se un worker precedente è attivo);
4. **Aggiornamento del Binario Paracadute Precompilato**: aggiorna `.agents/plugins/computer-use/bin/prebuilt/ComputerUseWorker.exe` (così anche su macchine blindate da policy IT restrittive il worker parte in `0ms` senza necessità di compilazione a runtime);
5. **Sincronizzazione Globale `computer-use`**: allinea automaticamente anche `%USERPROFILE%\.gemini\config\plugins\computer-use` (oltre al plugin locale di workspace `.agents/plugins/computer-use`).
6. **Auto-Promozione Tray Icon `StopOverlay.exe` (Windows 11) & Impostazioni Pulsanti `ARRESTA`**: l'icona di `StopOverlay.exe` compare nella barra delle applicazioni **solo durante le operazioni attive** (🟡 gialla in esecuzione, 🔴 rossa breve per 4s dopo uno stop, nascosta a riposo) e si **auto-promuove automaticamente** fuori dal menu `^` impostando `IsPromoted = 1` in `HKCU:\Control Panel\NotifyIconSettings` sia in `build.ps1` sia alla prima attivazione di `StopOverlay.exe` (zero azioni manuali/GUI e zero riavvii Explorer). La scelta dei 4 pulsanti `ARRESTA (ESC)` e il ripristino delle posizioni predefinite sono gestibili da **Impostazioni Back-Office → scheda "AI Computer Use"** (`overlay_pos.json`, hot-reload immediato).

> [!NOTE]
> **Cutover su PC già installati prima del plugin `backoffice-suite`**: dopo il primo sync `SYS-005`, eliminare eventuali vecchie cartelle standalone `docx_preview` e `backoffice_watcher` in `%USERPROFILE%\.gemini\config\sidecars\` (vedi Sezione 5.3, punto 4) per evitare sidecar duplicati in Antigravity.

#### 3. Verifica Rapida VTable & Collaudo Handshake E2E (One-Liner)
Eseguire i due comandi rapidi seguenti per certificare l'installazione sul nuovo PC:
```powershell
# 1. Audit VTable COM IUIAutomation2 (verifica AutoSetFocus=0 agli Slot 58/59)
powershell -NoProfile -ExecutionPolicy Bypass -File .\.agents\plugins\computer-use\scripts\verify-vtable-slots.ps1

# 2. Test End-to-End standard silenzioso (JSON-RPC + Vision cu_observe + unit JS, zero finestre aperte)
node .\.agents\plugins\computer-use\scripts\test-e2e.mjs

# (Opzionale) Suite Live GUI completa su Calcolatrice/Notepad/Paint
node .\.agents\plugins\computer-use\scripts\test-e2e.mjs --gui
```
- **Riavvio Iniziale di Antigravity 2.0 (1-Time) & Hot-Reload Successivo**:
  - **Riavviare Antigravity 2.0 una sola volta** dopo l'installazione iniziale sul nuovo PC per far registrare sia i server MCP (`computer-use_computer-use`, `backoffice-suite_backoffice-suite` e gli eventuali plugin opzionali abilitati `scadenze-ordini_scadenze-ordini` / `video-studio_video-studio`) sia i sidecar consolidati (`backoffice-suite/docx_preview` e `backoffice-suite/backoffice_watcher`);
  - Per tutti gli aggiornamenti successivi del codice C# (`src/**/*.cs`), **non è mai necessario riavviare Antigravity**: basta invocare a caldo il tool MCP `cu_observe({ include_status: true, rebuild: true })`.

#### 4. Manutenzione & Aggiornamenti Futuri Automatici (`SYS-005`)
Ad ogni futuro aggiornamento dell'Engine tramite la procedura di sistema:
```powershell
python Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py update
# oppure: python Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py status
```
`SYS-005` esegue `git pull`, ricompila automaticamente `computer-use` se `ComputerUseWorker.cs` è cambiato, riallinea `%USERPROFILE%\.gemini\config\plugins\computer-use` e sincronizza incrementalmente `backoffice-suite`, `scadenze-ordini` (opzionale) e `video-studio` (opzionale) in `%USERPROFILE%\.gemini\config\plugins\` (aggiornando `docx_preview`, `backoffice_watcher`, MCP e bundle UI, nel rispetto dello stato abilitato/disabilitato scelto per singolo PC in *Plugins (`Installed`)*).

#### 5. Pulizia Plugin Legacy (`terminator` / `agent-desktop`)
- **Non installare `terminator`**: nella checklist di setup di un nuovo PC ricordare di **NON installare** il vecchio server MCP `terminator` (deprecato e rimosso dall'architettura per furto di focus e pesantezza di compilazione).
- **Priorità Automatica su `agent-desktop`**: le regole di progetto (`AGENTS.md`) e la skill di workspace `.agents/skills/computer-use/SKILL.md` (unitamente a [`SKILL_COMPUTER_USE_COWORKING.md`](./SKILL_COMPUTER_USE_COWORKING.md)) istruiscono automaticamente tutti gli agenti ad utilizzare sempre ed esclusivamente `computer-use_computer-use`, ignorando `agent-desktop`.

> [!IMPORTANT]
> **Sessione Interattiva `WinSta0\Default` vs Sandbox `exebox-*`**:
> Il plugin MCP `.agents/plugins/computer-use/` registrato in Antigravity viene eseguito direttamente nella sessione desktop interattiva dell'utente (`WinSta0\Default`) e vede tutte le finestre aperte sul desktop. Al contrario, i comandi eseguiti tramite il tool `run_command` girano nel desktop sandbox isolato `exebox-*`: per osservare lo schermo e automatizzare le finestre dell'utente usare sempre i **6 tool Eager MCP nativi `cu_*`** (`cu_observe`, `cu_inspect`, `cu_run`, `cu_screenshot`, `cu_script`, `cu_watch`).

---

### 5.10 Continuità uVM Remota Telegram: Cloud Automations + Cloudflare KV (Preferita) vs Keep-Alive Locale (Piano B)

#### 5.10.1 Modalità Preferita (Cloud-Native, PC Spento): Staffetta Cloud Automations + Cloudflare KV (Opzione C)
Su tutte le nuove installazioni PMI con Bot Telegram su **Antigravity Remote (uVM Linux)**, la modalità preferita usa le **Cloud Automations** native di Antigravity coordinate tramite il Worker Cloudflare (`BRIDGE_STATE_KV`, `v2.3.0+`) — zero dipendenza dal PC locale acceso, zero AHK/ConPTY e continuità conversazionale + `file_id` tra turni (`< 360` KV write/gg su 1.000 Free).

**Checklist rapida di setup su nuova macchina / account cliente:**
1. **Prerequisito Worker Cloudflare (`v2.4.0+`, retrocompatibile `v2.3.0+`)**: verificare che il Worker cliente (`infra/cloudflare_mail_bridge/`) sia deployato con **Durable Object SQLite `BRIDGE_STATE_DO`** (`BridgeStateDO`, predefinito v2.4.0) oppure con il precedente `BRIDGE_STATE_KV` configurato (`kv_get`/`kv_put` + `presence_*`) e `MAIL_BRIDGE_URL`/`MAIL_BRIDGE_TOKEN` salvati nel Vault (`credentials_manager.py`).
2. **Settings Globali Antigravity Remote (OBBLIGATORIO — `Read URLs` + Modelli Orchestratore)**: su `https://antigravity.google.com/` (o scheda **Remote** nell'app desktop):
   - **Permissions → Remote → Network access rules → Read URLs → Add (`Allow`)** — inserire i **5 domini base** **+ l'hostname esatto del Worker Cloudflare** *(il generico `workers.dev` non copre i sottodomini a 2 livelli nei run unattended delle Cloud Automations)*:
     - `api.telegram.org`
     - `github.com` *(copre anche `api.github.com`)*
     - `googleapis.com` *(copre anche `oauth2.googleapis.com` e `www.googleapis.com`)*
     - `pypi.org`
     - `pythonhosted.org` *(copre anche `files.pythonhosted.org`)*
     - **`mail-bridge-<slug>.<subdominio>.workers.dev`** *(hostname specifico del cliente)*
   - **Models & Usage → Orchestrator Settings**: impostare **Orchestratore → `Neon Medium`** ed **Esecutore → `Helium Medium`** *(stessa configurazione di Antigravity locale; per le 4 Cloud Automations Telegram del punto 3 resta `Flash`)*.
3. **Creare 4 Cloud Automations giornaliere** nella GUI web/desktop di Antigravity (**Automations ➔ New Automation**):
   - **Progetto**: progetto remoto del cliente (es. `Back-Office Remoto`).
   - **Orari**: 4 schedulazioni giornaliere identiche alle **`08:00`**, **`12:00`**, **`16:00`**, **`20:00`** *(copertura `08:00 ➔ 22:58` con `--slot-hours 8,12,16,20,23`, notte spenta a 0 consumi per rispettare il limite giornaliero ~16h/gg di remote agent environment time con reset `00:00 PT` / `09:00 CET`)*.
   - **Modello GUI**: impostare **`Flash`** (l'Agente Padre dorme a 0 token durante il polling e spawna il Listener su `flash_lite`).
   - **Prompt**: incollare integralmente il **Template Prompt Ufficiale portabile** da [`SKILL_TELEGRAM_BRIDGE.md`](./SKILL_TELEGRAM_BRIDGE.md) **Sezione 2.5** (oppure copiarlo con 1 clic dalle **Impostazioni Back-Office ➔ Telegram & Remoto**).
4. **Connettere l'account nella schermata Automations (OBBLIGATORIO)**: dopo aver creato le 4 automazioni, cliccare l'apposito pulsante in alto nella stessa schermata **Automations** per connettere l'account (installa le credenziali necessarie affinché le automazioni partano in autonomia in remoto).
   - **Nota Piano Free / Plus (senza Cloud Automations)**: sui piani Free/Plus sono disponibili i Remote Agents ma non le **Cloud Automations** (riservate a Google AI Pro / Ultra). Per testare o mostrare Telegram basta incollare il Prompt Staffetta in una **normale chat remota** su `Back-Office Remoto`.
5. **Smoke test end-to-end obbligatorio (Verifica Staffetta + Inoltro Padre)**: avviare manualmente una delle 4 automazioni (**Run Now**), attendere ~20–30s l'acquisizione del turno, poi inviare `"sei in ascolto?"` da Telegram al bot. Entro ~1–2s compare l'indicatore nativo intermittente `"sta scrivendo..."` (gestito automaticamente dal Poller) ed entro ~15s deve arrivare la risposta reale di merito dall'Agente Padre (`Flash`). Se compare solo `"sta scrivendo..."` senza risposta, verificare che il prompt incollato nelle automazioni sia quello aggiornato (Step A–C) e che `Read URLs` includa tutti i 5 domini base **+ l'hostname esatto del Worker Cloudflare**.
6. **Monitoraggio & Zero conflitti**: nelle **Impostazioni Back-Office ➔ Telegram & Remoto** sono disponibili stato live dal cloud (Cloudflare KV), arresto pulito del turno attivo, copia prompt e pulsante 1-click per disattivare l'eventuale vecchio timer locale Windows (Sez. 5.10.2).

---

#### 5.10.2 Piano B (Fallback Locale Windows): Keep-Alive Automatico AHK v2 + `agy` CLI

Quando un cliente PMI utilizza il **Bot Telegram su Antigravity Remote (uVM Linux)** senza Cloud Automations, la sessione cloud va in sospensione dopo alcune ore di inattività sulla chat. Il client **Keep-Alive Windows** (`tools/keepalive_client/`) mantiene viva la uVM remota in modo completamente trasparente e zero-frizione dal PC dell'ufficio, senza che l'impiegato debba ricordare alcuna operazione manuale.

#### 1. Prerequisiti & Verifiche Autonome su Nuova Macchina Cliente
Prima di eseguire l'installer, verificare questi 4 requisiti sul PC Windows del cliente:
1. **Python 3.10+ e `pywinpty`**:
   ```powershell
   python --version
   pip install pywinpty
   ```
   *(Lo script di installazione provvede comunque a installare `pywinpty` se assente).*
2. **Antigravity CLI (`agy`) nel `PATH`**:
   ```powershell
   where.exe agy
   ```
3. **AutoHotkey v2** (`C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe`):
   ```powershell
   winget install AutoHotkey.AutoHotkey
   ```
   *(oppure installer ufficiale v2 da autohotkey.com).*
4. **Primo Login Una-Tantum Obbligatorio**: prima di attivare il servizio in background, eseguire manualmente il login Google dell'account del cliente sulla CLI `agy`:
   ```powershell
   agy login
   # oppure primo avvio interattivo sulla sessione remota del cliente:
   agy --remote-agent --project "Back-Office Remoto"
   ```
   *(Senza questo login iniziale una-tantum, il demone background non avrà la sessione autenticata e restituirà exit code `10`).*

#### 2. Installazione Automatizzata (1 Solo Comando)
Dalla radice del repository `back-office-agents-suite`, eseguire:
```powershell
powershell -ExecutionPolicy Bypass -File tools/keepalive_client/windows/install_windows.ps1 -Project "Back-Office Remoto"
```
- **Personalizzazione per singolo cliente**: passare il nome del progetto remoto desiderato con `-Project "<Nome Progetto Cliente>"`. Il parametro viene salvato automaticamente nel file di configurazione utente **`~/.gemini/keepalive_config.json`** (modificabile in qualsiasi momento senza toccare i file del repository).

#### 3. Funzionamento Quotidiano Zero-Frizione (Difesa a 4 Livelli)
Una volta installato, il demone AHK v2 + `agy_keepalive.py` gestisce l'intera giornata lavorativa in autonomia (compatibile anche con `Run in background = ON` in Antigravity):
- **Hot-Reload Config (`~/.gemini/keepalive_config.json`)**: rispetta dinamicamente il flag `"enabled"` (`true`/`false`) e i parametri di cadenza (già pronti per il pannello Impostazioni UI); se `enabled: false` non invia ping e non ritarda lo spegnimento.
- **Avvio all'accesso Windows (`At Logon`)**: attende **30 secondi** per la stabilizzazione della rete aziendale, poi invia il segnale `start_day` alla uVM remota (che risponde con `"ok"` verificando Poller e Listener).
- **Cadenza Adattiva Pomeridiana**: ping silenzioso ogni **180 min** prima delle `14:00`, ogni **90 min** tra `14:00` e `16:59` e ogni **60 min** dalle `17:00` in poi (con `start_day` automatico al cambio data).
- **Intercettazione Nativa Spegnimento, Blocco Schermo & Risveglio**:
  - Su spegnimento/riavvio Windows (`WM_QUERYENDSESSION` + `ShutdownBlockReasonCreate`, priorità `0x3FF`), se l'ultimo ping risale a `>= 25 min` (`eod_min_gap_minutes`), trattiene brevemente lo spegnimento (~12s) per inviare `eod --fast` e poi libera automaticamente lo shutdown.
  - Su blocco schermo (`Win+L`, `WTS_SESSION_LOCK`) invia un `eod` silenzioso (con debounce 25m) mentre la rete è attiva; al risveglio da sospensione/sblocco (`WM_POWERBROADCAST` / `WTS_SESSION_UNLOCK`) recupera automaticamente `start_day`/`ping`.
  - Mantiene comunque il trigger `eod` alla chiusura completa di `Antigravity.exe` (con Toast `"+6 ore di autonomia fino alle HH:MM"`).
- **Tray Menu in Italiano & Exit Code `10`**: icona dedicata con **`Controlla adesso`**, **`Pausa/Riprendi`**, **`Apri log`**, **`Esci`** e tooltip live con intervallo/copertura; se la sessione `agy` scade (`exit code 10`), mostra un avviso esplicito per rieseguire `agy login`.

> 📄 **Documentazione & Alternative Mobile**: per i dettagli avanzati del demone Windows consultare [`tools/keepalive_client/windows/README_WINDOWS.md`](../tools/keepalive_client/windows/README_WINDOWS.md). Per mantenere attiva la uVM remota direttamente da smartphone (Android Termux o iOS Comandi Rapidi), consultare la **[Sezione 12 — Keep-Alive Mobile per uVM Remota](#12--keep-alive-mobile-per-uvm-remota-android-termux--ios)**.

---

## 6. ⏱️ Fase 5 — Checklist di Collaudo Finale (Smoke Test in 60 Secondi)

Al termine del provisioning su un nuovo PC o account, eseguire in sequenza la seguente batteria di **verifiche rapide post-installazione** per validare l'intero stack:

### 🧪 Test 1: Connettività & Health del Sidecar (:3055)
```powershell
curl.exe -s --max-time 3 http://127.0.0.1:3055/health
```
- **Esito atteso**: HTTP 200 con payload JSON contenente `"status": "ready"`, `"gmail_enabled": true`, `"email_enabled": true` e `"calendar_enabled": true`.

---

### 🧪 Test 2: Verifica Core Engine Gmail (`gmail_tool.py`)
```powershell
python gmail_tool.py search "is:unread" --limit 1
```
- **Esito atteso**: Stampa pulita dei metadati dell'ultima email non letta oppure `Nessun messaggio trovato corrispondente alla query`, a conferma che `gmail_token.json` è valido e l'auto-refresh funziona regolarmente.

---

### 🧪 Test 2.B: Verifica Provider Email IMAP/SMTP & Cloudflare Worker Bridge (`email_tool.py`)
```powershell
python email_tool.py accounts
python email_tool.py doctor netsons_azienda --transport direct
python email_tool.py doctor netsons_azienda --transport worker
python email_tool.py search netsons_azienda --query "ALL" --limit 1
```
- **Esito atteso**: Tabella degli account attivi, diagnostica `doctor` verde sia in locale (`direct`) sia tramite Cloudflare Worker (`worker`, se configurato) e lettura dell'ultimo messaggio.

---

### 🧪 Test 2.C: Verifica Collaudo Invio Reale Bidirezionale (`Netsons ➔ Gmail` & `Gmail ➔ Netsons`)
Per convalidare l'intero ciclo SMTP e Gmail API e certificare che i canali di trasmissione siano operativi su entrambe le direttrici:
```powershell
# 1. Spedizione reale da casella Netsons verso Gmail personale (richiede guardrail --confirm-send)
python email_tool.py send netsons_azienda --to "utente@gmail.com" --subject "Test Connettivita Netsons -> Gmail" --body "Collaudo trasmissione riuscito con successo via SMTP Netsons porta 465 SSL." --confirm-send

# 2. Spedizione reale di risposta da Gmail verso casella Netsons (via Gmail API users.messages.send)
python gmail_tool.py send --to "info@azienda.it" --subject "Test Connettivita Gmail -> Netsons" --body "Collaudo trasmissione riuscito con successo via Gmail API Workspace."
```
- **Esito atteso**: Entrambi i comandi stampano a console l'esito di successo con `message_id` univoco. Il messaggio inviato da Netsons viene archiviato automaticamente in `INBOX.Sent` e ricevuto in Gmail, e viceversa.

---

### 🧪 Test 3: Verifica Sessione Google Docs (Plugin `/gdocs`)
```powershell
gdocs readonly info <DOC_ID>
```
- **Esito atteso**: Stampa delle informazioni del documento (Titolo, ID e metadati del documento di test), a conferma che il token di Docs è operativo.

---

### 🧪 Test 4: Verifica Sessione Google Sheets (Plugin `/gsheets`)
```powershell
gsheets auth status
```
- **Esito atteso**: Output contenente `Logged in as <email_utente>`, a conferma che la sessione cloud di Google Sheets è autenticata e pronta.

---

### 🧪 Test 5: Verifica Integrazione Windows 11, Demone AHK v2 & Sidecar Nativo (`backoffice-suite/docx_preview`)
```powershell
# 1. Verifica pacchetto Sparse Package menu contestuale Windows 11
Get-AppxPackage *Antigravity.BackOfficeContextMenu* | Select-Object Name, PackageFullName, Status

# 2. Verifica demone AutoHotkey v2 attivo e collegamento in Startup
Get-Process AutoHotkey64 -ErrorAction SilentlyContinue | Select-Object Id, ProcessName
Test-Path (Join-Path ([Environment]::GetFolderPath('Startup')) 'BackOfficeSuiteAHK.lnk')

# 3. Verifica Sidecar unificato :3016 attivo
curl.exe -s --max-time 3 -o NUL -w "Launcher3016:%{http_code}`n" http://127.0.0.1:3016/
```
- **Esito atteso**:
  * Comando 1: `Antigravity.BackOfficeContextMenu` presente con `Status : Ok` (oppure `Aprilo in Antigravity.lnk` in `%APPDATA%\Microsoft\Windows\SendTo` se si usa il fallback SendTo).
  * Comando 2: `AutoHotkey64` in esecuzione e `BackOfficeSuiteAHK.lnk` = `True`.
  * Comando 3: l'endpoint restituisce HTTP `200` (`http://127.0.0.1:3016/` serve `launcher.html`).
- **Verifica Visuale UI in Antigravity 2.0 (dopo riavvio)**:
  * Il menu **`+`** dell'Auxiliary Pane mostra **`Back-Office Document Suite`**;
  * Cliccando un file `.docx` / `.xlsx` / `.pdf` / `.xml` / `.eml` in **Overview -> Files** si apre direttamente nel sidecar.

---

### 🧪 Test 6: Verifica Google Calendar (Doppio Binario CLI + Sidecar)
```powershell
# 1. Verifica Fast REST Sidecar (Latenza Zero)
Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/today" -TimeoutSec 5 | ConvertTo-Json -Depth 3

# 2. Verifica CLI Ufficiale Google Antigravity
gcalendar readonly today
```
- **Esito atteso**: Entrambi i comandi restituiscono l'elenco degli impegni odierni (o lista vuota se nessun evento fissato) senza errori di autenticazione, a riprova che `~/.gemini/antigravity/plugin_data/gcalendar/token.json` è valido e operativo su entrambi i binari.

---

### 🧪 Test 7: Verifica Unified Document Suite Word + Excel + PDF (:3016 & Webview HTTP)
```powershell
# 1. Verifica indicizzazione unificata di tutti i formati
curl.exe -s --max-time 3 http://127.0.0.1:3016/api/list-docs

# 2. Verifica endpoint dedicato Excel (openpyxl JSON inspection)
curl.exe -s --max-time 3 "http://127.0.0.1:3016/api/xlsx-data?file=Preventivo_e_Budget_2026.xlsx"

# 3. Verifica endpoint dedicato PDF (PyMuPDF inspection)
curl.exe -s --max-time 3 "http://127.0.0.1:3016/api/pdf-data?file=Contratto_Consulenza_2026.pdf"

# 4. Verifica rendering singola pagina PDF (Base64 raster)
curl.exe -s --max-time 3 "http://127.0.0.1:3016/api/pdf-page?file=Contratto_Consulenza_2026.pdf&page=1"
```
- **Esito atteso**:
  * Il comando 1 restituisce il JSON con i file indicizzati (`.docx`, `.xlsx`, `.pdf`, ecc.).
  * Il comando 2 restituisce la struttura con `"success": true`, fogli e coordinate celle.
  * Il comando 3 restituisce metadati, numero pagine e campi AcroForms.
  * Il comando 4 restituisce `"success": true` con la stringa Base64 PNG della prima pagina a 150 DPI.
  * L'avvio in background avviene tramite il task Zero-Window `schtasks /run /tn "AntigravityWordServer"` (100% invisibile su desktop, zero console visibili).

---

### 🧪 Test 8: Verifica Active Context & Anti-Ghosting Sidecar (:3016)
```powershell
curl.exe -s --max-time 3 http://127.0.0.1:3016/api/active-context
```
- **Esito atteso**: HTTP 200 con JSON contenente `isOpen` (booleano), `activeClient` (con dettagli su `file`, `view`, `fullPath`, `visible`, `focused`, `stale: false`, `pingAgeMs`), `topLevelCount` e stato del pending navigate.

---

### 🧪 Test 9: Collaudo Vision Unificata (`cu_observe`) & Fallback CLI (`tools/os_vision.py`)
1. **Via Primaria MCP**: invocare `cu_observe(exclude_harness: true, include_suite_context: true, with_url: true, with_tabs: true)` tramite `computer-use_computer-use`.
2. **Fallback CLI Python**:
```powershell
python tools/os_vision.py cascade --with-url --with-tabs --pretty
```
- **Esito atteso**: Output JSON strutturato con eventuale contesto `:3016` (`suite_context`), `target_window` DPI-aware (con `Antigravity.exe` escluso via `exclude_harness: true`), elenco finestre visibili ordinate per Z-order, URL/tab browser e percorsi file risolti tramite Explorer/`:3016`/Office ROT/`es.exe`/`nas_search` FTS5.

---

### 🧪 Test 10: Collaudo Cattura Schermi Silenziosa Multi-Monitor (`cu_screenshot` & Fallback CLI)
1. **Via Primaria MCP**: invocare `cu_screenshot(scope: "monitors")` (o `scope: "virtual_desktop"`) tramite `computer-use_computer-use` e verificare il PNG risultante con `read_file`.
2. **Fallback CLI Python**:
```powershell
python tools/os_vision.py capture-screens --out-dir "utente/temp_screens" --pretty
```
- **Esito atteso**: Cattura multi-monitor a 0dB (nessun flash o finestra a video). Genera un file `.png` per ogni display con report JSON di dimensioni e tempi senza rubare il focus.

---

### 🧪 Test 11: Verifica Apertura Menu Contestuale con Pannello Ausiliario Chiuso (Stress Test AHK v2)
1. Chiudere o collassare l'Auxiliary Pane di Antigravity (premere `Ctrl+Shift+B` o il pulsante di chiusura pannello).
2. Da Esplora File di Windows, fare clic con il tasto destro su un file di test (`.docx` o `.xlsx`) e selezionare **"Aprilo in Antigravity"**.
- **Esito atteso**: `sidecar_opener.ahk` intercetta l'assenza del pannello, invia l'apertura UIA, attende con polling a 25ms la stabilizzazione della toolbar, individua la voce di menu entro 2800ms e naviga il sidecar sul documento selezionato senza errori di timeout.

---

### 🧪 Test 12: Certificazione VTable COM & Handshake E2E Plugin `computer-use` (Vision + Zero-Focus)
```powershell
# 1. Setup/Allineamento tramite SYS-005 (compila cache, aggiorna prebuilt e sincronizza %USERPROFILE%\.gemini\config\plugins\computer-use)
python Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py status

# 2. Audit VTable COM IUIAutomation2 (verifica AutoSetFocus=0 agli Slot 58/59)
powershell -NoProfile -ExecutionPolicy Bypass -File .\.agents\plugins\computer-use\scripts\verify-vtable-slots.ps1

# 3. Test End-to-End standard silenzioso (JSON-RPC + Vision cu_observe + unit JS, zero finestre aperte)
node .\.agents\plugins\computer-use\scripts\test-e2e.mjs

# (Opzionale) Suite Live GUI completa su Calcolatrice/Notepad/Paint
node .\.agents\plugins\computer-use\scripts\test-e2e.mjs --gui
```
- **Esito atteso**:
  * Il comando 1 conferma la compilazione lock-free in `bin/cache/ComputerUseWorker_<hash8>.exe`, l'aggiornamento di `bin/prebuilt/ComputerUseWorker.exe` e la sincronizzazione in `%USERPROFILE%\.gemini\config\plugins\computer-use`.
  * Il comando 2 certifica `AutoSetFocus = 0` agli Slot 58/59 della VTable `IUIAutomation2`.
  * Il comando 3 supera tutti i check E2E JSON-RPC sui 6 tool Eager (`cu_observe`, `cu_inspect`, `cu_run`, `cu_screenshot`, `cu_script`, `cu_watch`) con `focus_stolen: false`.
  * *(Nota: riavviare Antigravity 2.0 solo la prima volta dopo l'installazione iniziale per registrare `computer-use_computer-use` in `<mcp_servers>`; per modifiche future al worker C# usare a caldo `cu_observe({ include_status: true, rebuild: true })`).*

---

### 🧪 Test 13: Verifica Keep-Alive Client Windows (`agy_keepalive.py --dry-run` + Tray AHK)
```powershell
# 1. Verifica configurazione e simulazione senza invio reale alla uVM
python tools/keepalive_client/agy_keepalive.py ping --dry-run

# 2. Verifica presenza config utente e processo Tray AHK v2 attivo
Test-Path "$env:USERPROFILE\.gemini\keepalive_config.json"
Get-CimInstance Win32_Process -Filter "Name = 'AutoHotkey64.exe'" | Select-Object ProcessId, CommandLine
```
- **Esito atteso**:
  * Il comando 1 completa con exit code `0` stampando il progetto remoto risolto (`Back-Office Remoto` o il nome personalizzato del cliente) e il comando simulato `agy`.
  * Il file `~/.gemini/keepalive_config.json` esiste (`True`) e l'istanza `AutoHotkey64.exe` del Keep-Alive Tray è attiva in background (icona visibile nella Tray con menu italiano *Controlla adesso / Pausa / Apri log / Esci*).

---

### 🧪 Test 14: Verifica Auto-Update Engine (Branch `release` & Scheduled Task)
```powershell
python tools/engine_auto_update.py status --json
python tools/engine_auto_update.py run --dry-run --force --json
```
- **Esito atteso (PC Cliente)**:
  * `active_branch` = `"release"`, `remote_url` punta a `git@github-backoffice-engine:andryxTS/back-office-agents-suite.git`, `local_machine_config.enabled` = `true`, `scheduled_task.exists` = `true` (`AntigravityEngineAutoUpdate`).
  * `run --dry-run --force` restituisce `up_to_date` o `dry_run_updates_available` senza errori SSH.
- **Esito atteso (PC Manutentore)**:
  * `active_branch` = `"main"`, `local_machine_config.enabled` = `false`, `scheduled_task.exists` = `false`, e `run --json` restituisce `skipped_disabled`.

---

## 7. 🚀 Matrice di Risoluzione Rapida Problemi (Troubleshooting)

| Sintomo / Errore | Causa Radice | Azione Risolutiva Immediata |
| :--- | :--- | :--- |
| `invalid_grant: Token has been expired or revoked` | L'app GCP è rimasta in stato *"Testing"* (scadenza token a 7 giorni). | Rieseguire lo **Step 3 del Playbook Browser**: navigare su Audience, cliccare su *"Pubblica app"* $\rightarrow$ *"Conferma"* per passare a **In produzione**, quindi rigenerare il token. |
| `403 Forbidden: Request had insufficient authentication scopes` | Utilizzo del token di un servizio su un altro (es. `gmail_token.json` per Docs o cross-copy tra plugins). | Rispettare l'**Isolamento Token**: verificare che ogni script punti al proprio file di credenziali dedicato. |
| `OAuth flow timed out / Port 8085 refused` | Un demone precedente ha lasciato la porta occupata o firewall bloccante. | Eseguire `Get-Process -Id (Get-NetTCPConnection -LocalPort 8085).OwningProcess \| Stop-Process -Force` e rilanciare l'autenticazione. |
| `language_server.exe`: `proto: syntax error (line 1:1): invalid value ï»¿` | `sidecar.json` o `config.json` in `%USERPROFILE%\.gemini\config\` è stato salvato con UTF-8 BOM (`\xef\xbb\xbf`). | Riscrivere entrambi i JSON in **UTF-8 senza BOM** (es. `[System.IO.File]::WriteAllText(..., [System.Text.UTF8Encoding]::new($false))`) e riavviare Antigravity. |
| `+ -> Back-Office Document Suite` / *Overview -> Files* non compare o mostra voci duplicate | Plugin `backoffice-suite` non sincronizzato/riavviato, oppure vecchi sidecar standalone ancora presenti in `%USERPROFILE%\.gemini\config\sidecars\`. | Eseguire `suite_updater.py status` per sincronizzare `%USERPROFILE%\.gemini\config\plugins\backoffice-suite\`, rimuovere le vecchie cartelle `docx_preview` / `backoffice_watcher` in `%USERPROFILE%\.gemini\config\sidecars\` (Sezione 5.3 cutover) e riavviare Antigravity. |
| `Add-AppxPackage` fallisce in `install_win11_context_menu.ps1` | **Developer Mode** di Windows 11 disattiva (necessaria per Sparse Package senza certificato Store). | Abilitare Developer Mode (`AllowDevelopmentWithoutDevLicense = 1`) oppure usare il fallback zero-prerequisiti `docx_preview_sidecar\install_sendto.ps1`. |
| Necessario reset/disinstallazione pulita integrazione Windows | Vecchie installazioni o test da ripulire prima di reinstallare. | Eseguire `-Uninstall` su tutti e 3 gli installer: `install_win11_context_menu.ps1 -Uninstall`, `install_sendto.ps1 -Uninstall`, `ahk_suite\install_startup.ps1 -Uninstall`. |
| `IMAP [AUTHENTICATIONFAILED]` | Credenziali errate o variabile d'ambiente non definita. | Verificare che `password_env` sia popolata su Windows (`[Environment]::GetEnvironmentVariable(...)`) o controllare username/password in cPanel. |
| `ssl.SSLCertVerificationError` | Certificato SSL non valido per l'host `mail.<dominio>`. | Sostituire temporaneamente `host` con l'hostname ufficiale del server hosting (es. `netsons.net` o `<nome-nodo>.netsons.net`) dove il certificato wildcard è valido. |
| `Cartella non trovata sul server IMAP` | Cartella remota specificata inesistente (`drafts_folder` errata). | `email_tool.py` elenca automaticamente nel messaggio d'errore tutte le cartelle disponibili sul server remoto. Aggiornare `drafts_folder` in `email_accounts.json` con il nome corretto (es. da `Drafts` a `INBOX.Drafts`). |
| `HttpError 403: Google Calendar API has not been used...` | L'API `calendar-json.googleapis.com` non è stata abilitata nel progetto GCP corrente. | Navigare su `https://console.developers.google.com/apis/api/calendar-json.googleapis.com/overview?project=<PROJECT_ID>` e cliccare su **"Abilita"** (Step 2 Playbook). |
| Discrepanza di orario eventi (+1h / +2h su Calendar) | Orario di creazione inviato senza timezone offset locale (`+01:00` o `+02:00`). | Specificare sempre l'offset orario ISO 8601 / RFC 3339 esplicito per l'Italia (`Europe/Rome`) in `--start` ed `--end` (es. `2026-11-04T15:00:00+01:00`). |
| `Nessun file token trovato per Google Calendar` | Il plugin `gcalendar` non ha ancora completato l'autenticazione offline. | Eseguire una tantum `gcalendar auth login` da PowerShell per generare `token.json` in `plugin_data/gcalendar/`. |
| Link `sidecar://` non apre il documento in chat | ID sidecar errato, plugin `backoffice-suite` non attivo/sincronizzato o versione Antigravity `< v2.38.0`. | Su Antigravity ≥ v2.38.0 usare `sidecar://backoffice-suite/docx_preview/?file=<path>` per singolo documento (o `sidecar://backoffice-suite/docx_preview/` per il launcher) verificando il plugin attivo; per liste multi-file, link esterni o client legacy usare `http://127.0.0.1:3016/?file=<path>`. |
| Porta 3016 rifiuta la connessione (`Connection Refused`) | Demone `:3016` non attivo in background o task `AntigravityWordServer` non avviato. | Avviare il demone in modalità Zero-Window con `Start-ScheduledTask -TaskName "AntigravityWordServer"` (o `pythonw.exe "docx_preview_sidecar\launch_hidden.pyw"`). |
| Auxiliary Pane Word risponde con 404 sotto Gateway | Chiamate API eseguite con percorsi assoluti (`/api/...`) invece che relativi o bridge non attivo. | Usare `antigravity_sidecar_bridge.mjs` in `sidecar.json` (normalizza `/gateway/v*/sidecars/*`) e la funzione `getApiUrl()` nel frontend. |
| Salvataggio Word A4 bloccato (`BLOCCO DI SICUREZZA`) | Scattato il blocco salva-vita di `universal_docx_engine.py` (0 elementi estratti). | Verificare che la pagina contenga elementi validi prima di salvare; previene la corruzione o lo svuotamento accidentale del file `.docx`. |

---

## 8. 🤖 Automazioni Native & Orchestrazione Cross-Module (Zero-Code Experience)

L'ecosistema Back-Office non richiede all'utente la scrittura o la manutenzione di complessi script batch, cron di sistema o codice Python: qualsiasi flusso ricorrente o ritardato può essere configurato ed eseguito direttamente in **linguaggio naturale** tramite le funzionalità native di Antigravity.

### 8.1 Motore di Schedulazione Nativo (`schedule` & `/automation`)
Antigravity integra nativamente il motore di schedulazione ad alta precisione richiamabile tramite lo slash command `/automation` o il tool `schedule`:
- **Timer One-Shot (Conto alla Rovescia)**: `schedule(DurationSeconds: 900, Prompt: "...")` per avvisi differiti (es. 15 minuti prima di una riunione o scadenza).
- **Automazioni Ricorrenti (Cron)**: `schedule(CronExpression: "30 8 * * 1-5", Prompt: "...")` per esecuzioni quotidiane, settimanali o mensili (es. briefing mattutino nei giorni lavorativi).

### 8.2 Regola Aurea per l'Utente Finale (PC Acceso & Reactive Wakeup)
> [!IMPORTANT]
> **Presidio dell'Applicazione Antigravity**:
> - Per consentire l'esecuzione puntuale delle automazioni pianificate, **Antigravity deve rimanere aperto sul PC** (è sufficiente lasciarlo avviato e ridotto a icona nella barra delle applicazioni).
> - **Costo Zero in Stato IDLE**: Quando non ci sono task attivi, Antigravity rimane in stato di riposo (`idle`) con **zero consumo di CPU, zero consumo di token e zero chiamate di rete a vuoto**.
> - **Reactive Wakeup Automatico**: Allo scoccare dell'orario stabilito (o al termine del timer), l'harness riattiva reattivamente l'agente che esegue la sequenza operativa ed emette la notifica desktop / segnale acustico di completamento.
> - **Continuità su uVM Remota (anche a PC spento)**: per mantenere attivo il Bot Telegram e la uVM remota fino a **+6 ore dopo lo spegnimento del PC** (`eod`) o riattivarla in mobilità da smartphone, configurare il client **Keep-Alive Windows** ([Sezione 5.10](#510-keep-alive-automatico-uvm-remota-su-windows-clienti-pmi-ahk-v2--agy-cli)) oppure il **Keep-Alive Mobile Android/iOS** ([Sezione 12](#12--keep-alive-mobile-per-uvm-remota-android-termux--ios)).

### 8.3 Esperienza Unificata in Antigravity 2.0 Standalone
L'architettura Back-Office converge al 100% su **Antigravity 2.0 Standalone**, eliminando ogni overlay esterno legacy:

| Canale di Accesso | Esperienza Operativa in Antigravity 2.0 |
| :--- | :--- |
| **Chat & Allegati / `/apri`** | Drag-and-drop file o comando `/apri`: la regola `.agents/rules/apertura-rapida-sidecar.md` risolve il path reale e apre il singolo documento via `sidecar://backoffice-suite/docx_preview/?file=<path>` (oppure `http://127.0.0.1:3016/...` per liste multi-file). |
| **Auxiliary Pane, *Overview -> Files* & Scrivania** | Plugin unificato `.agents/plugins/backoffice-suite/`: `+ -> Back-Office Document Suite` (`backoffice-suite/docx_preview`), `+ -> Centro Notifiche Back-Office` (`backoffice-suite/backoffice_watcher`), anteprima 1 clic da **Overview -> Files** (`file_extensions`) e Scrivania Safe Drafts (`bo_draft_card` / `bo_open_desk`) in Dual-Mode UX (Dock 34% / Focus In-App + Floating Composer). |
| **Esplora File Windows 11** | Tasto destro su qualsiasi file $\rightarrow$ **"Aprilo in Antigravity"** (Sparse Package) o **"Invia a -> Aprilo in Antigravity"** (`SendTo`), instradato dal demone AHK v2 `ahk_suite/backoffice_daemon.ahk` verso l'Auxiliary Pane. |

### 8.4 Esempi di Prompt in Linguaggio Naturale (Copia & Incolla)
L'utente può impartire ordini complessi con frasi quotidiane:
1. **Briefing Mattutino Completo**:
   > *"Ogni mattina alle 08:30 esamina la mia agenda Calendar, controlla le email e crea una bozza sicura su Gmail con il briefing del giorno e l'elenco delle priorità."*
2. **Meeting Prep & Briefing Cliente**:
   > *"Avvisami 15 minuti prima di ogni riunione con le note e i documenti estratti dalla cartella Clienti, preparando la bozza per il meeting."*
3. **Report Fine Giornata**:
   > *"Alle 18:30 genera un riassunto delle attività svolte e aggiungi una riga di riepilogo su Google Sheets."*

---

## 9. 🛡️ Tabella "Golden Commands vs Tentativi a Vuoto" & Mappa Token Google Drive

Durante l'esecuzione delle pipeline cross-module (Calendar ➔ Drive/Docs ➔ Gmail), la conoscenza precisa della topologia dei token e delle API previene blocchi crittografici e sprechi di risorse.

### 9.1 Mappa Rigorosa degli Scope Token per Google Drive
L'accesso alle API di **Google Drive** (`drive.googleapis.com`) richiede lo scope `https://www.googleapis.com/auth/drive`. La tabella seguente evidenzia quali file di credenziali supportano nativamente questo perimetro:

| File Token & Posizione | Scope Drive Presente? | Esito Chiamata Drive API | Note Operative |
| :--- | :---: | :---: | :--- |
| `~/.gemini/antigravity/plugin_data/gcalendar/token.json` | ✅ **SÌ** | 🟢 **SUCCESS (200 OK)** | Include nativamente `calendar`, `drive`, `email`. **Scelta primaria consigliata**. |
| `~/.gemini/antigravity/plugin_data/gdocs/token.json` | ✅ **SÌ** | 🟢 **SUCCESS (200 OK)** | Include `documents`, `drive`, `email`. Ottimo per lookup file. |
| `~/.gemini/antigravity/plugin_data/gsheets/token.json` | ✅ **SÌ** | 🟢 **SUCCESS (200 OK)** | Include `spreadsheets`, `drive`, `email`. Valido come fallback. |
| `token.json` (root workspace locale) | ✅ **SÌ** | 🟢 **SUCCESS (200 OK)** | Generato da `auth_gdocs.py` (include `documents`, `drive`). |
| `gmail_token.json` (root workspace locale) | ❌ **NO** | 🔴 **TRAPPOLA (403 Forbidden)** | Contiene **solo** `gmail.readonly` e `gmail.compose`. **Vietato per Drive**. |

### 9.2 Golden Snippet Python: Ricerca File su Drive con Cascata di Fallback
Per reperire l'ID di qualsiasi documento o cartella per nome (es. individuare il documento `'Registro Clienti'` corrispondente al proprio `<DOC_ID>`), utilizzare questo pattern robusto a prova di errore:

```python
import os
import json
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

def get_drive_service():
    """Risolve le credenziali Drive tramite cascata di fallback sui token ufficiali."""
    candidate_tokens = [
        os.path.expanduser(r'~\.gemini\antigravity\plugin_data\gcalendar\token.json'),
        os.path.expanduser(r'~\.gemini\antigravity\plugin_data\gdocs\token.json'),
        os.path.expanduser(r'~\.gemini\antigravity\plugin_data\gsheets\token.json'),
        os.path.join(os.path.dirname(__file__), 'token.json')
    ]
    for path in candidate_tokens:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            tok = data.get('token', {})
            return build('drive', 'v3', credentials=Credentials(
                token=tok.get('access_token'),
                refresh_token=tok.get('refresh_token'),
                token_uri="https://oauth2.googleapis.com/token",
                client_id=data.get('client_id'),
                client_secret=data.get('client_secret'),
                scopes=data.get('scopes')
            ))
    raise FileNotFoundError("Nessun token con permessi Drive trovato tra i plugin ufficiali.")

def find_file_by_name(filename: str):
    """Cerca un file non cestinato per nome esatto o parziale."""
    service = get_drive_service()
    query = f"name contains '{filename}' and trashed = false"
    res = service.files().list(q=query, fields="files(id, name, mimeType)").execute()
    return res.get('files', [])
```

### 9.3 Estrazione Selettiva da Documenti Lunghi (Anti-Trappola dei File > 150 Pagine)
> [!CAUTION]
> **La Trappola del Download Integrale**:
> Documenti storici come `Registro Clienti` o verbali aziendali contengono spesso **oltre 150-200 pagine** di testo e decine di migliaia di righe.
> - **Tentativi a Vuoto**: Esportare l'intero documento in PDF, scaricarlo in TXT o eseguire `dump-body` completo causa saturazione del buffer, tempi di attesa di 20-30 secondi e un consumo smisurato di token di contesto (> 100k token per un solo file).
> - **Golden Pattern (Estrazione Mirata In-Memory)**:
>   Interrogare l'indice delle sezioni o filtrare in-memory solo il capitolo o paragrafo dell'entità cercata (es. `## Cliente Rossi S.r.l.`), estraendo esclusivamente il primo blocco cronologico più recente (300-500 byte). L'elaborazione si conclude in ~200ms con zero spreco di risorse.

### 9.4 Sequenza Cross-Module a Latenza Zero (Calendar ➔ Drive/Docs ➔ Gmail Bozza Sicura)
Questa sequenza rappresenta il paradigma d'eccellenza per la cooperazione istantanea tra i moduli del Back-Office:

```mermaid
sequenceDiagram
    autonumber
    actor Utente as 👤 Utente / Timer (schedule)
    participant Sidecar as ⚡ Sidecar REST (:3055)
    participant Cal as 📅 Google Calendar
    participant Drive as 📁 Google Drive / Docs
    participant Gmail as 📧 Gmail API ("Bozze Sicure")

    Utente->>Sidecar: GET /calendar/today (15ms)
    Sidecar->>Cal: Query Eventi Odierni
    Cal-->>Sidecar: Prossimo evento: "Riunione Rossi S.r.l." (14:15)
    Sidecar-->>Utente: Evento Identificato
    
    Utente->>Drive: Lookup mirato note/storico cliente (200ms)
    Drive-->>Utente: Estratto ultimo debriefing (350 byte)
    
    Utente->>Sidecar: POST /gmail/drafts (35ms)
    Sidecar->>Gmail: users.drafts.create (Subject: "Promemoria Riunione", Body: briefing)
    Gmail-->>Sidecar: Bozza ID creata con successo
    Sidecar-->>Utente: ✅ Bozza pronta su Gmail (Zero Spedizione Automatica)
```

#### I 3 Comandi Atomici della Catena (Esecuzione Totale: < 1,5 Secondi):
1. **Passo 1 (15ms) — Lettura Agenda**:
   ```powershell
   $cal = Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/today"
   $prossimo = $cal.events[0]
   ```
2. **Passo 2 (200ms) — Lookup Contestuale Drive/Docs**:
   Estrazione in-memory delle note o del briefing dallo storico clienti senza download massivo.
3. **Passo 3 (35ms) — Generazione Bozza Sicura**:
   ```powershell
   $body = @{
       to = "cliente@esempio.com"
       subject = "Promemoria e Briefing: $($prossimo.summary)"
       body = "Gentile Cliente, ecco il promemoria per la riunione di oggi alle 14:15..."
   } | ConvertTo-Json
   Invoke-RestMethod -Uri "http://127.0.0.1:3055/gmail/drafts" -Method POST -Body $body -ContentType "application/json"
   ```
- **Esito finale**: L'intero ciclo è completato in meno di 1,5 secondi. L'utente riceve il segnale di fine lavoro e trova la bozza perfettamente formattata nella sua interfaccia Gmail, pronta per la revisione visiva e l'invio con un clic.



---

## 10. 🏢 ARCHITETTURA DI DEPLOYMENT CLIENTE PMI: IL COWORKER DIGITALE SUI DOCUMENTI REALI DELL'AZIENDA

### 10.1 Il Principio di "Zero-Disruption per l'Impiegato"
Nelle PMI reali l'introduzione di strumenti AI fallisce se richiede all'impiegato di cambiare le proprie abitudini, trasferire file in percorsi insoliti o caricare documenti su piattaforme web esterne.  
L'architettura del **Back-Office Agents** è progettata attorno al principio fondamentale di **Zero-Disruption**:
- L'agente AI si trasforma in un vero **Coworker Digitale** che opera direttamente sull'**intera cartella `Documenti` dell'impiegato** (`C:\Users\<impiegato>\Documents`), sul suo `Desktop` o sullo share di rete condiviso dell'azienda (`Z:\Archivio_Condiviso` o cartella commesse).
- L'impiegato continua a salvare e organizzare i suoi file esattamente come ha sempre fatto negli ultimi 10 anni.
- L'agente indicizza, cerca, ispeziona, visualizza a video (:3016) e redige bozze direttamente sui file reali del cliente, garantendo immediata familiarità e zero attrito all'adozione.

---

### 10.2 Separazione Architetturale a 3 (+1) Livelli
Per garantire ordine, sicurezza e manutenibilità a lungo termine, la postazione del cliente è strutturata secondo una rigida separazione di perimetri:

```mermaid
graph TD
    subgraph L1 ["⚙️ LIVELLO 1: ENGINE CORE (Agevolatore)"]
        CORE["back-office-agents-suite/<br/>• tools/ (python engine)<br/>• docx_preview_sidecar/ (:3016)<br/>• Procedure/ & Skills/<br/>• config/profilo_azienda.json"]
    end

    subgraph L2 ["🗄️ LIVELLO 2: RUNTIME & DATA (Stato Locale)"]
        DATA["data/<br/>• archivio_backoffice.sqlite<br/>• nas_search_index.sqlite<br/>Inbox_Telegram/ & Bozze_Email/"]
    end

    subgraph L3 ["📂 LIVELLO 3: DOCUMENTI REALI AZIENDA (Impiegato PMI)"]
        DOCS["C:\Users\<impiegato>\Documents<br/>Desktop / Z:\Condivisa_PMI<br/>• Fatture, Preventivi, Contratti Word/Excel/PDF<br/>• Scansioni cartacee e DDT"]
    end

    subgraph L4 ["🎭 LIVELLO 4: SANDBOX DEMO (Showroom Commerciale)"]
        DEMO["Demo_Sandbox_AB/<br/>• Termoidraulica Rossi Srl (Dati Fittizi)<br/>• Archivio_NAS_Locale (Simulazione A/B)"]
    end

    CORE -->|Risoluzione Multi-Root| DOCS
    CORE -->|Lettura & Scrittura Atomica| DATA
    CORE -.->|Ispezione Opzionale Demo| DEMO
```

1. **Livello 1: Engine Core (Codice & Procedure dell'Agevolatore) & Resolver Dual-Repo (`tools/workspace_paths.py`)**
   - Residente in una cartella dedicata (es. `C:\Antigravity\back-office-agents-suite` o cartella di sviluppo).
   - Contiene il motore, i server `:3016` e `:3055`, i connettori, la telemetria del manutentore e il catalogo `Procedure/`.
   - **Risoluzione Canonica Dual-Repo (`tools/workspace_paths.py`)**: tutti gli script Python risolvono i percorsi tramite `get_engine_root()`, `get_user_root()`, `is_external_user_repo()`, `get_user_*_dir()`, `get_profilo_azienda_*()` e `get_memo_md()`. Rileva nell'ordine: override `BACKOFFICE_USER_DIR` ➔ repo fratello `back-office-utente*` (o con marker `.backoffice-user.json`) ➔ fallback locale legacy `./utente/`.
2. **Livello 2: Runtime & Dati di Stato (`data/`)**
   - Contiene i database SQLite locali (`data/archivio_backoffice.sqlite`), l'indice FTS5 (`data/nas_search_index.sqlite`), e le cartelle di transito per bozze sicure (`Bozze_Email/`, `Inbox_Telegram/`).
3. **Livello 3: Documenti Reali dell'Azienda e dell'Impiegato**
   - La vera cartella di lavoro quotidiana dell'impiegato (`Documents`, `Desktop`, `Z:\...`).
   - L'agente vi accede tramite il protocollo **Safe Drafts by Default**: non sovrascrive mai i file originali senza copia `.bak` e prepara le risposte in bozza visualizzabile.
4. **Livello 4: Sandbox Demo & Showroom (`Demo_Sandbox_AB/`)**
   - Ambiente circoscritto con dati fittizi (*Termoidraulica Rossi Srl*) utilizzato dall'Agevolatore per dimostrazioni commerciali ad alto impatto (confronto A/B senza vs con `PROC-xxx`) senza toccare alcun dato reale del cliente.

---

### 10.3 Guida Passo-Passo: Configurazione sul PC del Cliente (Antigravity 2.0 Standalone)

Quando l'Agevolatore installa la suite sul computer di un nuovo cliente PMI:

#### 1. Configurazione Multi-Cartella nei Project Settings ("Folders") & Regole Workspace
In Antigravity 2.0 Standalone aprire *Settings -> Projects -> Folders* (`Active Workspaces`) e aggiungere:
1. La cartella dell'Engine: `C:\Antigravity\back-office-agents-suite`
2. La cartella dei documenti reali dell'impiegato: ad es. `C:\Users\MarioRossi\Documents` (oppure `Z:\Condivisa_Aziendale`).
> *Nota Multi-Cartella & Cap 24 KB*: Aggiungere entrambe le cartelle legittima il perimetro di sicurezza senza iniettare token inutili (lettura JIT on-demand). Se invece su un profilo PMI viene aperta una cartella documenti isolata **senza** `back-office-agents-suite` tra gli `Active Workspaces`, replicare `.agents/rules/apertura-rapida-sidecar.md` (e `.agents/skills/apri/SKILL.md`) in quella cartella, rispettando il **limite massimo di 24.000 byte** per singolo file `.agents/rules/*.md`.

#### 2. Configurazione nel Profilo Aziendale (`PROC-000`)
Eseguire il Quickboot o editare `config/profilo_azienda.json` registrando il percorso reale dell'impiegato:
```json
"storage_e_percorsi": {
  "cartella_documenti_lavoro": "C:/Users/MarioRossi/Documents",
  "archivio_nas": "Z:/Archivio_Condiviso"
}
```
Eseguire `python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py status` per validare l'anagrafica fiscale e i canali aziendali. `server.mjs` (`:3016`) legge automaticamente questi percorsi per abilitare la ricerca e il browser multi-root nel Launcher.

#### 3. Indicizzazione Background Silenziosa (SQLite FTS5)
Lanciare l'indicizzazione iniziale della cartella documenti del cliente con `nas_search.py` (oppure `POST /api/search/reindex` su `:3016`):
```powershell
python tools/nas_search.py index --dir "C:\Users\MarioRossi\Documents"
```
Il motore elabora in locale tutti i documenti PDF, Word, Excel, FatturaPA ed EML creando l'indice BM25 in `data/nas_search_index.sqlite`. Da questo momento, qualsiasi ricerca semantica o contabile dell'impiegato risponde in meno di 100ms consumando zero token di contesto.

#### 4. Integrazione Desktop Windows 11, Plugin `backoffice-suite`, Plugin Opzionali & Collaudo `:3016` (Multi-Root)
1. Completare gli **Step 1–5 della Sezione 5** (`AntigravityWordServer`, sync plugin via `SYS-005` + cutover eventuali vecchi sidecar standalone in `%USERPROFILE%\.gemini\config\sidecars\` e riavvio Antigravity, `ahk_suite\install_startup.ps1`, `install_win11_context_menu.ps1` o fallback `install_sendto.ps1`).
2. **Scelta Plugin Opzionali in *Plugins (`Installed`)*:** verificare con il cliente quali moduli opzionali servono davvero — **`scadenze-ordini`** (`customization://scadenze-ordini`, spento di default via `"disabled": true`) va abilitato solo per PMI che gestiscono scadenziario/ordini/riconciliazione, mentre **`video-studio`** (`customization://video-studio`) va tenuto attivo solo se usano editing video/audio.
3. Verificare che il sidecar `:3016` serva sia i file dell'engine sia i documenti dell'utente:
   - `http://127.0.0.1:3016/` apre **`launcher.html`** (Home Launcher con ricerca FTS5 e selettore nativo);
   - `http://127.0.0.1:3016/api/list-docs` elenca i documenti di tutte le root configurate;
   - L'apertura di un singolo documento via `sidecar://backoffice-suite/docx_preview/?file=Preventivo_2026.docx` (o link HTTP `http://127.0.0.1:3016/...` per liste multi-file), da *Overview -> Files* o dal menu contestuale Windows 11 visualizza il file a 0ms con hot-reload SSE attivo.

#### 5. Configurazione e Collaudo `computer-use` (Vision + Zero-Focus), AHK e Animazioni Interfaccia (Default Preservato)
1. **Preservazione Animazioni di Default (UX Spinner & Indicatori Agente)**: Le animazioni dell'interfaccia rimangono attive di default per salvaguardare il feedback visivo degli spinner degli agenti in esecuzione. `ahk_suite\install_startup.ps1` non modifica i collegamenti; l'utility `ahk_suite\patch_antigravity_shortcuts.ps1` è puramente facoltativa (e reversibile con `-Remove`).
2. **Attivazione Demone AHK v2**: Verificare che `BackOfficeSuiteAHK.lnk` sia presente in Startup (`ahk_suite\install_startup.ps1`) e che il processo `AutoHotkey64.exe` sia attivo. Il demone `sidecar_opener.ahk` assorbe l'animazione di apertura tramite polling a 25ms e doppio retry ~320ms/~680ms (con tetti 2800ms / 6000ms).
3. **Setup & Certificazione Plugin MCP `computer-use` (Vision + Zero-Focus, Zero Dipendenze Extra)**:
   - Eseguire `python Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py status` (oppure `powershell -NoProfile -ExecutionPolicy Bypass -File .\.agents\plugins\computer-use\build.ps1`) per compilare `ComputerUseWorker.cs` con il `csc.exe` nativo di Windows, aggiornare `bin/prebuilt/ComputerUseWorker.exe` e sincronizzare `%USERPROFILE%\.gemini\config\plugins\computer-use`.
   - Certificare l'ambiente con `powershell -NoProfile -ExecutionPolicy Bypass -File .\.agents\plugins\computer-use\scripts\verify-vtable-slots.ps1` (Slot 58/59 `AutoSetFocus=0`) e `node .\.agents\plugins\computer-use\scripts\test-e2e.mjs` (test standard silenzioso senza finestre; aggiungere `--gui` per eseguire anche la suite Live GUI opzionale).
   - **Riavviare Antigravity 2.0** una sola volta dopo il primo setup per registrare `computer-use_computer-use` in `<mcp_servers>` (per aggiornamenti futuri basta `cu_observe({ include_status: true, rebuild: true })` a caldo o `suite_updater.py update`).
   - **Collaudo Vision & Fallback CLI**: verificare `cu_observe(exclude_harness: true, include_suite_context: true, with_url: true)` (e, come fallback CLI fuori da MCP, `python tools/os_vision.py cascade --with-url --with-tabs --pretty`).
   - **Igiene Plugin**: NON installare mai `terminator` (deprecato/rimosso); le regole di progetto e `.agents/skills/computer-use/SKILL.md` istruiscono automaticamente gli agenti a usare sempre e solo `computer-use_computer-use` ignorando `agent-desktop`.

---

### 10.4 Gestione Postazioni Multiple in Azienda (PMI con più PC e Account Google AI Pro)

Quando in azienda lavorano più operatori (es. due segretarie o due postazioni d'ufficio) e il cliente dispone inizialmente di un solo account Gmail / **Google AI Pro**, l'installatore deve chiarire subito al titolare limiti contrattuali, dimensionamento della quota e opzioni disponibili prima di procedere al setup su più macchine.

> [!WARNING]
> **Disclaimer Obbligatorio per il Titolare (Licenza Personale & Quota Google AI Pro)**:
> - **Licenza personale non condivisibile**: gli account **Google AI Pro** sono licenze individuali legate alla singola persona; i Termini di Servizio Google non consentono la condivisione dell'account tra più utenti.
> - **Quota dimensionata per 1 computer**: la capacità operativa inclusa è ragionevole e calibrata per **una sola postazione attiva**, non per due PC in uso parallelo. L'uso simultaneo sullo stesso account espone al rischio di **rate-limit**, **cooldown frequenti**, **blocchi di sicurezza / richieste 2FA** e **mescolamento di cronologie e sessioni**.

#### Le 4 Opzioni da Presentare al Titolare

| Opzione | Scenario & Condizioni | Raccomandazione |
| :--- | :--- | :--- |
| **Opzione 1 — Consigliata (Produzione)** | Attivare un **secondo account Google** con abbonamento **Google AI Pro** dedicato per la seconda postazione; condividere la cartella documenti su **Google Drive** con il primo account (oppure usare una cartella condivisa su NAS/SMB) e mantenere allineato il repo `back-office-utente-<azienda>`. | 🟢 **Consigliata** per 2 operatori attivi in parallelo |
| **Opzione 2 — Postazione singola (Pilota)** | Installare la suite su **una sola postazione** (la principale) per validare flussi, adozione e ROI sul campo prima di estendere l'investimento al secondo PC. | 🟡 **Ideale per avvio graduale / test PMI** |
| **Opzione 3 — Due postazioni ad uso alternato (Non contemporaneo)** | Installare su entrambi i PC nello stesso ufficio (sulla stessa rete Wi-Fi aziendale) **a condizione rigorosa che non vengano mai usati contemporaneamente** (es. una sola segretaria o titolare che si alterna tra scrivania e altra postazione). | 🟡 **Ammissibile** solo per uso strettamente sequenziale |
| **Opzione 4 — Condivisione su 2 PC con 1 solo account (Sconsigliata)** | Ultima scelta possibile **solo** nello stesso ufficio, sulla stessa rete Wi-Fi e **previo disclaimer esplicito al titolare**, che accetta a proprio rischio l'esaurimento rapido della quota condivisa, eventuali limitazioni/blocchi di sicurezza Google e la sovrapposizione di sessioni e cronologie. | 🔴 **Sconsigliata** (solo su esplicita assunzione di rischio) |

#### Accorgimenti Tecnici per Ambienti Multi-Postazione
- **Archivio Documenti Condiviso**: centralizzare i file aziendali in una cartella **Google Drive condivisa** tra gli account oppure su **share NAS/SMB** mappata in modo uniforme su tutti i PC (es. `Z:\Archivio_Condiviso` in `storage_e_percorsi.archivio_nas`).
- **Allineamento Repository Utente (`back-office-utente-<azienda>`)**: sincronizzare via Git il repository `back-office-utente-<azienda>` tra le postazioni affinché anagrafica aziendale (`config/profilo_azienda.json`) e procedure personalizzate (`procedure/PROC-xxx`) restino coerenti su ogni macchina.
- **Isolamento Indici & Database SQLite**: mantenere **`nas_search_index.sqlite` rigorosamente locale su ciascun PC** (es. nella directory locale dell'istanza, mai sullo share di rete) per evitare lock SQLite su SMB e corruzione dell'indice FTS5; prestare inoltre massima cautela a eventuali **scritture concorrenti** su database SQLite operativi condivisi in rete (privilegiare accesso da un solo nodo o meccanismi di sincronizzazione/locking sicuri).

---

## 11. 🔐 PROTOCOLLO SECRETS & CREDENTIALS VAULT (GIT-NATIVE VAULT)

### 11.1 Architettura & Flusso di Sincronizzazione (Locale ↔ Repo Git Privato Utente ↔ Antigravity Remote)
Nel passaggio operativo tra postazioni fisiche Windows (sviluppo/ufficio) e ambienti cloud **Antigravity Remote** (sandbox VM Linux), la gestione sicura delle credenziali private (password caselle IMAP/SMTP, PEC aziendali, token API e variabili d'ambiente protette) adotta lo standard definitivo **Git-Native Vault** (Zero-Knowledge sul repository Git privato utente, con zero chiamate a Google Drive):

```mermaid
sequenceDiagram
    autonumber
    participant LOC as 💻 PC Locale (Windows)
    participant SEC as 🗄️ tools/credentials_manager.py
    participant GIT as 🔒 Repo Git Privato Utente (config/secrets.enc)
    participant REM as 🐧 Antigravity Remote (Linux VM)
    participant TOOL as ⚡ email_tool.py (< 5ms)

    Note over LOC,GIT: Fase 1: Aggiornamento & Cifratura Locale (Solo Scrittura Locale)
    LOC->>SEC: python tools/credentials_manager.py set ... --sync-cache
    SEC->>SEC: Cifra con PBKDF2-HMAC-SHA256 (600k iter.) + AES-256-GCM / --portable
    SEC->>LOC: Aggiorna atomicamente <USER_ROOT>/config/secrets.enc + cache locale
    LOC->>GIT: git commit & git push config/secrets.enc (config/secrets.key SEMPRE gitignored)

    Note over GIT,REM: Fase 2: Sblocco in Antigravity Remote (Zero Chiamate Drive)
    REM->>GIT: git clone / git pull repo utente privato
    REM->>SEC: BACKOFFICE_SECRETS_KEY="<key>" python3 tools/credentials_manager.py unlock
    SEC->>SEC: Decifra <USER_ROOT>/config/secrets.enc in memoria protetta
    SEC->>REM: Scrive cache permanente ~/.config/backoffice/secrets_cache.json (chmod 0600)

    Note over REM,TOOL: Fase 3: Esecuzione Quotidiana a Zero Latenza
    REM->>TOOL: python3 email_tool.py search / draft / send
    TOOL->>REM: Legge ~/.config/backoffice/secrets_cache.json in memoria (< 5ms)
    TOOL-->>REM: Autenticazione istantanea (Zero chiamate Drive / rete per segreti)
```

#### Convenzione & Standard Crittografici
- **Posizione Canonica del Vault**: **`<USER_ROOT>/config/secrets.enc`** (busta JSON standard `backoffice-secrets-v1`), **tracciato nel repository Git privato utente** (`back-office-utente-<nome>`).
- **Cifratura Primaria**: **AES-256-GCM** autenticato a 256-bit con derivazione chiave **PBKDF2-HMAC-SHA256** (**600.000 iterazioni** standard OWASP, salt a 16 byte e nonce a 12 byte casuali crittografici da `os.urandom`).
- **Fallback Crittografico Portabile (`--portable`)**: in assenza della libreria `cryptography`, `credentials_manager.py` attiva in trasparenza un cipher autenticato puro Python (`PBKDF2-HMAC-SHA256` a 600.000 iterazioni + HMAC-SHA256 + CTR stream cipher su SHA-256). Passando **`--portable`** su `export-local` o `set` da Windows si garantisce decifratura 100% compatibile su VM Linux headless prive di `cryptography`.
- **Variabile Master Passphrase & Protezione Git (`config/secrets.key`)**:
  - La passphrase può essere fornita via `--key`, variabile d'ambiente `BACKOFFICE_SECRETS_KEY`, oppure file `secrets.key` (`chmod 0600`). Ordine di fallback automatico:
    `--key` ➔ env `BACKOFFICE_SECRETS_KEY` ➔ `--key-file` ➔ `<USER_ROOT>/config/secrets.key` ➔ `~/.config/backoffice/secrets.key` (POSIX) / `%APPDATA%\backoffice\secrets.key` (Windows).
  - **Regola Inviolabile `.gitignore`**: **`config/secrets.key` (e `**/secrets.key`) resta SEMPRE gitignored e non deve MAI essere committata** in alcun repository.
- **Ispezione Stato Sicuro (Read-Only, Zero Segreti)**:
  ```powershell
  python tools/credentials_manager.py status --json
  ```
  Restituisce in formato JSON lo stato del vault (`secrets.enc`), della cache locale e dei metadati senza esporre mai alcuna chiave o valore in chiaro.

---

### 11.2 Prerequisiti di Sicurezza & Dismissione Cartella Drive
Il modello **Git-Native Vault** richiede i seguenti prerequisiti inderogabili:
1. **Repository GitHub Rigorosamente Privato con 2FA**: il repo utente (`back-office-utente-<nome>`) deve essere sempre impostato come **Private** e l'account GitHub protetto da autenticazione a due fattori (**2FA**).
2. **Passphrase ad Alta Entropia**: `BACKOFFICE_SECRETS_KEY` deve essere una stringa ad alta entropia ($\ge 20$ caratteri random oppure passphrase Diceware di almeno $\ge 5$ parole).
3. **Scrittura Solo da PC Locale**: gli aggiornamenti al vault (`set` / `export-local` + `git commit` / `git push`) avvengono **esclusivamente dal PC locale**; la VM Linux remota opera in sola lettura (`git pull` + `unlock`).
4. **Nessuna Cartella `BackOffice_Credentials` su Google Drive**: il vault vive esclusivamente in `<USER_ROOT>/config/secrets.enc` dentro il repo Git privato utente, azzerando dipendenze da Google Drive allo sblocco.

> [!NOTE]
> **Fallback Legacy Opzionale (Migrazioni)**: per ambienti in transizione da vecchie installazioni, `python3 tools/credentials_manager.py sync-down --from-drive` (e `sync-up`) restano disponibili come fallback legacy opzionale verso Google Drive. Lo standard operativo non utilizza alcuna cartella Drive per il vault.

---

### 11.3 Inizializzazione & Aggiornamento dal PC Locale (Windows)

Sul PC primario dell'Agevolatore o dell'ufficio:

#### 1. Aggiornamento Atomico del Vault & Cache Locale (`set --sync-cache` / `export-local`)
```powershell
# Impostazione passphrase nella sessione PowerShell (oppure file locale gitignored config/secrets.key)
$env:BACKOFFICE_SECRETS_KEY = "<PassphraseAltaEntropia20+Char>"

# Inserire o aggiornare una variabile nel vault e riallineare atomicamente config/secrets.enc + cache locale
python tools/credentials_manager.py set --section env --name EMAIL_PASS_INFO_CLIENTE --value "<password>" --sync-cache --portable
python tools/credentials_manager.py set --section env --name MAIL_BRIDGE_URL --value "https://mail-bridge-<slug>.<subdominio>.workers.dev" --sync-cache --portable
python tools/credentials_manager.py set --section env --name MAIL_BRIDGE_TOKEN --value "<secret>" --sync-cache --portable

# (Opzionale) Esportazione massiva da email_accounts.json + password_env verso <USER_ROOT>/config/secrets.enc
python tools/credentials_manager.py export-local --dry-run
python tools/credentials_manager.py export-local --portable
```
*(Nota: `set --sync-cache` aggiorna atomicamente `<USER_ROOT>/config/secrets.enc`, la cache locale ufficiale e il mirror `~/.gemini/backoffice/secrets_cache.json`.)*

#### 2. Commit & Push sul Repository Git Privato Utente
Dopo aver aggiornato `<USER_ROOT>/config/secrets.enc`, pubblicare il file cifrato nel repo privato utente (verificando che `config/secrets.key` resti ignorato da Git):
```powershell
cd ..\back-office-utente-<nome>
git status --short
git add config/secrets.enc
git commit -m "chore(vault): aggiorna config/secrets.enc"
git push
```

#### 3. Verifica Stato & Manutenzione Voci (`status --json`, `get`, `list`, `remove`)
```powershell
# Verifica stato vault e cache (read-only, zero segreti)
python tools/credentials_manager.py status --json

# Leggere una singola chiave da ambiente o cache (exit 0 se trovata, 1 se mancante)
python tools/credentials_manager.py get EMAIL_PASS_INFO_CLIENTE --masked
python tools/credentials_manager.py get MAIL_BRIDGE_URL --json

# Ispezionare il contenuto del vault (output rigorosamente mascherato con ***)
python tools/credentials_manager.py list

# Rimuovere una voce obsoleta dal vault
python tools/credentials_manager.py remove --section env --name "OBSOLETE_KEY"
```

---

### 11.4 Sblocco Sessione su Antigravity Remote (Linux VM) & Postazioni Esterne

All'avvio o alla ripresa di una sessione di lavoro su **Antigravity Remote** (dopo `git clone` o `git pull` del repo Git privato utente):

#### 0. Auto-Unlock Zero-Password al Boot (`Project Settings -> Environment -> Setup script`) — Standard Raccomandato Clienti
Ogni nuova chat su Antigravity Remote avvia una uVM Linux pulita: per evitare che l'utente non tecnico debba inserire una passphrase ad ogni nuova conversazione (preservando l'architettura **Split-Trust**: `config/secrets.enc` `--portable` su GitHub privato, passphrase solo nei Project Settings di Antigravity e mai su Git né nel contesto LLM), configurare una tantum in **Project Settings -> Environment -> Setup script**:

```bash
LOG="/tmp/backoffice_setup.log"
echo "ts=$(date -u +%FT%TZ) user=$(whoami) home=$HOME pwd=$PWD" > "$LOG"
CM=$(find /home/antigravity "$PWD" -maxdepth 4 -path "*/tools/credentials_manager.py" 2>/dev/null | head -n 1)
if [ -z "$CM" ]; then
  USER_REPO=$(find /home/antigravity "$PWD" -maxdepth 4 -name ".backoffice-user.json" 2>/dev/null | head -n 1 | xargs -r dirname)
  ENG_DIR="${USER_REPO:+$(dirname "$USER_REPO")/back-office-agents-engine}"
  ENG_DIR="${ENG_DIR:-$HOME/back-office-agents-engine}"
  git clone --depth 1 --branch release --single-branch https://github.com/andryxTS/back-office-agents-engine.git "$ENG_DIR" >> "$LOG" 2>&1 || true
  CM="$ENG_DIR/tools/credentials_manager.py"
else
  ENG_DIR="$(dirname "$(dirname "$CM")")"
fi
echo "eng=$ENG_DIR cm=$CM" >> "$LOG"
if [ -f "$ENG_DIR/AGENTS.md" ]; then
  mkdir -p "$HOME/.gemini"
  cp "$ENG_DIR/AGENTS.md" "$HOME/.gemini/AGENTS.md" 2>> "$LOG" || true
fi
if [ -f "$CM" ]; then
  BACKOFFICE_SECRETS_KEY='<PassphraseAltaEntropia20+Char>' python3 "$CM" unlock >> "$LOG" 2>&1
else
  echo "ERROR: credentials_manager.py non trovato" >> "$LOG"
fi
python3 -m pip install --user --break-system-packages -q pymupdf openpyxl python-docx >> "$LOG" 2>&1 || true
```
*(La passphrase rimane effimera solo durante l'esecuzione del Setup script al boot della uVM e non persiste nell'ambiente della chat: `credentials_manager.py status` mostrerà comunque **`cache_ready: true`** / `State: UNLOCKED` anche con `key_configured: false`, quindi l'agente può usare subito tutte le credenziali senza chiedere alcuna password all'utente.)*

> [!IMPORTANT]
> **Requisito Rete / Egress uVM Remota (`Read URLs` Allowlist — 5 domini base + hostname Worker esatto)**: in **Settings → Permissions → Remote → Network access rules → Read URLs → Add (`Allow`)** *(su `https://antigravity.google.com/` o scheda **Remote** dell'App desktop)* inserire obbligatoriamente i **5 domini base** **più l'hostname esatto del Worker Cloudflare** *(il generico `workers.dev` non copre i sottodomini a 2 livelli nei run unattended)*:
> - `api.telegram.org`, `github.com` *(copre anche `api.github.com`)*, `googleapis.com` *(copre anche `oauth2.googleapis.com` e `www.googleapis.com`)*, `pypi.org`, `pythonhosted.org` *(copre anche `files.pythonhosted.org`)*, **`mail-bridge-<slug>.<subdominio>.workers.dev`** *(hostname specifico del cliente)*.
> Impostare inoltre su Antigravity Remote **Settings → Models & Usage → Orchestrator Settings**: **Orchestratore `Neon Medium`** & **Esecutore `Helium Medium`** (stessa scelta di Antigravity locale).
> Se la sandbox blocca `api.telegram.org`, `telegram_shift_relay.py acquire` esce subito con codice `4` (`network_egress_blocked`) senza avviare poller né watcher.

#### 1. Sblocco Manuale Locale-First (`unlock` / `sync-down` — Zero Chiamate Google Drive)
```bash
# Comando primario (solo se Setup script non configurato o dopo aggiornamento manuale di secrets.enc):
BACKOFFICE_SECRETS_KEY="<key>" python3 tools/credentials_manager.py unlock

# Equivalente locale-first (decifra <USER_ROOT>/config/secrets.enc con ZERO chiamate Google Drive)
BACKOFFICE_SECRETS_KEY="<key>" python3 tools/credentials_manager.py sync-down

# Verifica read-only dello stato (zero segreti esposti)
python3 tools/credentials_manager.py status --json
```
*(In alternativa alla variabile di sessione, è possibile salvare una tantum la passphrase in `~/.config/backoffice/secrets.key` con `chmod 0600` — esterno a Git — così da eseguire `python3 tools/credentials_manager.py unlock` senza riesportare la variabile).*

- **Percorsi della Cache Permanente Ufficiale & Mirror**:
  - **Linux / Antigravity Remote / macOS (POSIX)**: `~/.config/backoffice/secrets_cache.json` (`chmod 0600`).
  - **Windows**: `%APPDATA%\backoffice\secrets_cache.json` (es. `C:\Users\<user>\AppData\Roaming\backoffice\secrets_cache.json`).
  - **Mirror Automatico Cross-Tool**: `~/.gemini/backoffice/secrets_cache.json` (sincronizzato automaticamente in scrittura da `unlock`/`sync-down`/`set --sync-cache` e letto come fallback trasparente in `load_secrets_cache()`).
  - **Override Personalizzato (Test / CI)**: variabile d'ambiente `BACKOFFICE_SECRETS_CACHE_FILE`.
- **Perché "Permanente Ufficiale" e Non in `/tmp`**: collocata al di fuori dell'albero Git, non viene mai sovrascritta da `git pull`/`SYS-005` e sopravvive ai riavvii del container.

#### 2. Esecuzione Trasparente a Zero Latenza (`< 5ms`) con `email_tool.py`
Una volta popolata la cache permanente:
- [`email_tool.py`](../email_tool.py) carica `secrets_cache.json` in memoria con memoizzazione su `st_mtime_ns` e `st_size`, risolvendo account e password in **meno di 5 millisecondi** con zero chiamate esterne.

#### 3. Manutenzione & Pulizia Manuale della Cache (`list --cache` / `clear-cache`)
```bash
python3 tools/credentials_manager.py list --cache
python3 tools/credentials_manager.py clear-cache
```

---

### 11.5 Matrice Riepilogativa Comandi Vault (Git-Native)

| Obiettivo | Ambiente | Comando Deterministico | Output / Effetto |
| :--- | :--- | :--- | :--- |
| **Aggiungi/Modifica segreto** | PC Windows | `python tools/credentials_manager.py set --section env --name K --value V --sync-cache [--portable]` | Aggiorna atomicamente `<USER_ROOT>/config/secrets.enc` + cache locale + mirror (poi `git commit` & `git push` su repo utente privato) |
| **Esporta credenziali locali** | PC Windows | `python tools/credentials_manager.py export-local [--portable]` | Cifra account + `password_env` in `<USER_ROOT>/config/secrets.enc` |
| **Sblocca sessione remota** | VM Linux Remote | `BACKOFFICE_SECRETS_KEY="<key>" python3 tools/credentials_manager.py unlock` | Decifra `<USER_ROOT>/config/secrets.enc` (zero chiamate Drive) nella cache `~/.config/backoffice/secrets_cache.json` + mirror (`0600`, `< 5ms`) |
| **Sync locale-first** | VM Linux Remote | `BACKOFFICE_SECRETS_KEY="<key>" python3 tools/credentials_manager.py sync-down` | Decifra `<USER_ROOT>/config/secrets.enc` localmente (zero chiamate Drive; `--from-drive` solo come fallback legacy opzionale) |
| **Verifica stato (read-only)** | Qualsiasi | `python tools/credentials_manager.py status --json` | Stato strutturato di vault e cache con zero segreti esposti |
| **Leggi singolo segreto** | Qualsiasi | `python tools/credentials_manager.py get <KEY> [--masked] [--json]` | Risolve la chiave da env o cache (exit `0` trovata, `1` mancante; `--masked` sicuro per log/chat) |
| **Ispeziona segreti (mascherati)** | Qualsiasi | `python tools/credentials_manager.py list` (o `--cache`) | Stampa JSON con tutti i segreti mascherati (`***`) da vault o cache |
| **Rimuovi cache permanente** | VM Linux / Locale | `python tools/credentials_manager.py clear-cache` | Elimina `secrets_cache.json` (e il relativo mirror) dalla directory ufficiale di configurazione |

---

## 12. 📱 KEEP-ALIVE MOBILE PER uVM REMOTA (ANDROID TERMUX & iOS)

Quando il titolare o l'impiegato PMI lavora fuori ufficio (o con il PC spento per più di 6 ore) e desidera mantenere attiva o risvegliare al volo la **uVM Remota** con il Bot Telegram, è possibile affiancare o sostituire il client Windows (Sezione 5.10) con soluzioni leggere direttamente da smartphone.

### 12.1 Android (Termux — Zero MacroDroid / F-Droid Complessi)

Su Android la soluzione raccomandata utilizza esclusivamente **Termux** (release ufficiale GitHub, senza dover configurare MacroDroid o store alternativi complessi):

1. **Installazione Termux & Pacchetti Base**:
   - Scaricare e installare l'APK ufficiale di **Termux** (e opzionalmente **Termux:API** e **Termux:Widget** per l'avvio con 1 tap dalla Home) dalle *GitHub Releases* ufficiali di Termux.
   - Aprire Termux ed eseguire:
     ```bash
     pkg update && pkg upgrade -y
     pkg install -y python nodejs git termux-api
     ```
2. **Setup `agy` CLI & Login Una-Tantum**:
   - Installare la CLI `agy` (secondo le istruzioni ufficiali Antigravity CLI) ed eseguire **una sola volta** il login interattivo sull'account Google del cliente:
     ```bash
     agy login
     # Verifica rapida sessione remota:
     agy --remote-agent --project "Back-Office Remoto"
     ```
3. **Configurazione Progetto (`~/.gemini/keepalive_config.json`)**:
   - Clonare il repository `back-office-agents-suite` (o copiare la cartella `tools/keepalive_client/`) e creare `~/.gemini/keepalive_config.json` con il nome del progetto remoto (default `"Back-Office Remoto"`):
     ```json
     {
       "project": "Back-Office Remoto"
     }
     ```
4. **Script Pronti & Automazione Nativa (`tools/keepalive_client/android_termux/`)**:
   - Nella directory [`tools/keepalive_client/android_termux/`](../tools/keepalive_client/android_termux/) sono già pronti gli script dedicati:
     - **`avvia_assistente.sh`**: acquisisce temporaneamente `termux-wake-lock`, lancia `agy_keepalive.py start_day` / `ping` e rilascia il wake-lock al termine;
     - **`controlla_assistente.sh`**: verifica lo stato dell'assistente remoto e invia una notifica Android tramite `termux-notification` (con avviso esplicito se `agy_keepalive.py` restituisce **exit code `10`** per sessione scaduta);
     - Guida estesa passo-passo in [`tools/keepalive_client/android_termux/README_ANDROID_TERMUX.md`](../tools/keepalive_client/android_termux/README_ANDROID_TERMUX.md).
   - **Avvio 1-Tap da Home**: copiare/collegare gli script in `~/.shortcuts/` per avviarli direttamente da un widget **Termux:Widget** sulla schermata Home.
   - **Scheduling Periodico Nativo (`termux-job-scheduler`)**: per il ping automatico ogni 3 ore (`180 min`) anche a schermo spento (gestito da Android JobScheduler con `termux-wake-lock`):
     ```bash
     termux-job-scheduler --script ~/back-office-agents-suite/tools/keepalive_client/android_termux/controlla_assistente.sh --period-ms 10800000 --network any --persisted true
     ```

---

### 12.2 iOS (iPhone / iPad — Comandi Rapidi + PWA / SSH)

A differenza di Android/Termux, la **sandbox nativa di iOS non consente di eseguire un terminale PTY locale persistente** con la CLI `agy` direttamente sul dispositivo. Per utenti iPhone/iPad si adottano quindi due approcci pratici e affidabili:

#### Approccio 1 — Zero-App / PWA Antigravity Web + Comandi Rapidi (Consigliato per Utenti Non Tecnici)
1. Aprire l'interfaccia web di **Antigravity Remote** in Safari, toccare **Condividi ➔ Aggiungi alla schermata Home** per creare l'icona PWA dedicata.
2. Configurare un'automazione in **Comandi Rapidi (Shortcuts)** (es. giornaliera alle `08:30` o a richiesta in 1 tap) che apre la PWA/URL del progetto remoto (o invia un promemoria rapido) così che l'utente possa inviare il breve check `"ok"` in 1 secondo per risvegliare o estendere di `+6h` la uVM.

#### Approccio 2 — Shortcuts SSH verso Nodo Sempre Acceso (PC Windows/Linux o VPS — 100% Automatico)
Se il cliente dispone di un PC in ufficio (con OpenSSH Server attivo), un mini-PC o una VPS sempre accesa su cui è già autenticata la CLI `agy`:
1. In **Comandi Rapidi (Shortcuts)** su iPhone/iPad, creare un nuovo comando rapido con l'azione nativa **`Esegui script su SSH`** (autenticazione con chiave SSH):
   ```bash
   python3 /percorso/back-office-agents-suite/tools/keepalive_client/agy_keepalive.py ping
   # (oppure 'eod' per il check di fine giornata)
   ```
2. Aggiungere subito dopo un'azione **`Mostra notifica`** che visualizza l'esito e l'orario di copertura **`+6 ore`** (o un avviso se lo script segnala exit code `10`).
3. Abilitare nella scheda **Automazione** di Comandi Rapidi l'esecuzione automatica a orari fissi (es. `08:30`, `11:30`, `14:30`, `17:30` con *"Esegui immediatamente"*), ottenendo un keep-alive completamente trasparente senza aprire alcuna app.

---

## 13. 🌐 STANDARD `ChromeBackOffice` — AUTOMAZIONI WEB ISOLATE VIA CDP (`:9223`)

Per automatizzare portali web aziendali (gestionali cloud, portali fornitori, banche, SDI/AdE, portali spedizioni) senza interferire con la navigazione quotidiana dell'utente e senza rubare il focus sullo schermo, la suite adotta lo standard **`ChromeBackOffice`**.

> [!IMPORTANT]
> **Regola Obbligatoria sui Profili Autenticati (Bando Browser Interno Harness)**:
> Per **qualsiasi** operazione web che coinvolge profili con autenticazione, login, cookie o sessioni persistenti (GitHub, Google Cloud, OAuth, portali PMI/PA/banche, pannelli cloud), è **TASSATIVAMENTE VIETATO** usare il browser interno dell'harness (`TypeName: "browser"` / `webview_browser`). Usare **SEMPRE** Google Chrome con il profilo dedicato **`ChromeBackOffice`** (`:9223`), che salva dati di sessione e cookie nella propria cache locale persistente.

### 13.1 Architettura & Profilo Dedicato (`:9223`)
- **Profilo Chrome Isolato**: `%USERPROFILE%\BackOffice\ChromeBackOffice` (override via `BACKOFFICE_CHROME_PROFILE_DIR`) — completamente separato dal profilo personale dell'utente (`User Data`), così da non mescolare cronologia, segnalibri, cookie o finestre di lavoro.
- **Porta CDP Dedicata**: **`9223`** (`http://127.0.0.1:9223`) — dedicata alle automazioni Back-Office (separata dalla porta personale dell'utente).
- **Flag Anti-Throttling in Background**: all'avvio minimizzato il launcher imposta automaticamente `--disable-background-timer-throttling`, `--disable-backgrounding-occluded-windows` e `--disable-renderer-backgrounding`, garantendo che i portali SPA/JS continuino a eseguire timer, fetch e rendering anche a finestra ridotta a icona.
- **Audio Intelligente & Ripristino Schede Automatico**: in modalità `--visible` (e nel collegamento Desktop `create-shortcut`) l'audio parte **attivo** di default; in background (`--hidden`, `--minimized`, `--headless`) parte silenzioso (`--mute-audio`). Con `--no-mute-audio` (o `muteAudio: false` in `cdp_helper.cjs`) si può pre-avviare in background con audio attivo per lavori multimediali/Safe Drafts (swap pulito se era attivo in modalità muta). `ensure_profile_defaults()` configura automaticamente in `Default/Preferences` (a Chrome fermo) `session.restore_on_startup = 1` (*"Continua dal punto in cui avevi interrotto"*) e il blocco notifiche Web/toast Windows (`profile.default_content_setting_values.notifications = 2`, forzando a `2` eventuali eccezioni pre-esistenti).

### 13.2 Launcher Standard (`tools/chrome_backoffice.py`)
Il gestore deterministico [`tools/chrome_backoffice.py`](../tools/chrome_backoffice.py) controlla l'intero ciclo di vita dell'istanza:

```powershell
# Avvio standard invisibile (default --hidden: SW_HIDE + WS_EX_TOOLWINDOW + anti-throttling + --mute-audio + CDP :9223)
python tools/chrome_backoffice.py start

# Avvio con audio attivo per lavori multimediali / revisione umana (Safe Drafts)
python tools/chrome_backoffice.py start --hidden --no-mute-audio
python tools/chrome_backoffice.py start --visible --url "https://www.instagram.com/"

# Avvio minimizzato in taskbar (opt-in) e nascondimento a caldo
python tools/chrome_backoffice.py start --minimized
python tools/chrome_backoffice.py hide [--if-offscreen] [--idle-stop 10 --armed-by <nome_tool>]

# Timer esterno di chiusura automatica per inattività (Task Scheduler one-shot, 0 MB RAM, solo se hidden)
python tools/chrome_backoffice.py idle-stop --minutes 10
python tools/chrome_backoffice.py cancel-idle-stop

# Verifica stato processo, porta CDP, tab attive e stato idle_timer
python tools/chrome_backoffice.py status

# Smart Escalation Zero-Disturbo (DEFAULT): prepara la tab sulla taskbar con lampeggio ambra/rosso, zero focus-steal, zero Dock
python tools/chrome_backoffice.py show --url "https://portale.esempio.it/bozza/123"
python tools/chrome_backoffice.py show --target-id <CDP_TARGET_ID>

# Primo piano esplicito: SOLO su richiesta o clic esplicito dell'utente
python tools/chrome_backoffice.py show --foreground --url "https://portale.esempio.it/bozza/123"

# De-escalation pulita: torna invisibile (SW_HIDE) solo se NON è attualmente in primo piano
python tools/chrome_backoffice.py hide --if-not-foreground

# Chiusura pulita dell'istanza Back-Office
python tools/chrome_backoffice.py stop

# Creazione collegamento Desktop con icona distinta per l'onboarding PMI
python tools/chrome_backoffice.py create-shortcut
```

### 13.3 Onboarding PMI in 5 Minuti (*"Configura Accessi Back-Office"*)
1. Eseguire `python tools/chrome_backoffice.py create-shortcut`: genera sul Desktop del cliente un collegamento con icona distinta (*"Configura Accessi Back-Office"*).
2. Il titolare o l'impiegato apre il collegamento una sola volta ed effettua il login sui portali aziendali autorizzati (spuntando *"Ricorda questo dispositivo"* dove previsto).
3. Chiusa o minimizzata la finestra, le sessioni autenticate restano pronte nel profilo dedicato per tutte le procedure `PROC-xxx` successive.

### 13.4 Connessione Playwright & `chrome-devtools-mcp`
- **Procedure Deterministiche Playwright (`PROC-xxx`)**: gli script di automazione si agganciano all'istanza già attiva in background senza aprire nuove finestre visibili:
  ```javascript
  const browser = await chromium.connectOverCDP("http://127.0.0.1:9223");
  ```
- **Script One-Shot in `scratch/` & Helper Canonico (`tools/cdp_helper.cjs`)**: usa **`const { connectHiddenPage } = require('./tools/cdp_helper.cjs')`** (carica Playwright da `%USERPROFILE%\.antigravity-tools\node_modules\playwright`, riusa tab o usa `Target.createTarget({ background: true })`, mai `context.newPage()`/`bringToFront()`, e in `finally` chiama `await release({ idleStopMinutes: 10 })` + `process.exit(0)`).
- **Aggancio Diretto `chrome-devtools-mcp`**: per esplorare o fare debug interattivo direttamente sul profilo Back-Office invece che sul Chrome personale, configurare il server MCP con il parametro:
  ```text
  --browserUrl=http://127.0.0.1:9223
  ```

#### Pattern Obbligatorio per Automazioni Background Invisibili (Zero-Taskbar & Zero-Flash su Windows 11)
Per evitare che Windows 11 mostri un'icona Chrome rossa lampeggiante nella barra delle applicazioni o lasci la finestra bloccata off-screen a `(-32000, -32000)`, ogni automazione silenziosa (`PROC-xxx`, connettori CDP, script Node/Python) **DEVE** seguire queste 4 regole:
1. **Avvio isolato con sanificazione**: avviare con `python tools/chrome_backoffice.py start --hidden --port 9223 --url "<URL>"` — applica `SW_HIDE` + `WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE` (rimuovendo `WS_EX_APPWINDOW`), attende l'occultamento sincrono dell'HWND e ripulisce `Default/Preferences` da eventuali coordinate `(-32000, -32000)`.
2. **Acquisizione tab senza attivazione finestra**: **mai** chiamare `page.bringToFront()` ed evitare `context.newPage()` diretto (che invia `Target.createTarget` in foreground e induce Chromium a richiamare `BrowserWindow::Show()`/`SetForegroundWindow()`, attivando il lampeggio rosso taskbar). Ordine obbligatorio:
   - *(a)* riusa una tab già aperta sul dominio target;
   - *(b)* riusa una tab vuota esistente (`about:blank` / `chrome://newtab*`);
   - *(c)* se serve una nuova tab, creala via CDP `Target.createTarget({ url, background: true })`.
3. **Guardia `finally` post-operazione & Auto-Timer `idle-stop`**: a fine script invocare `chrome_backoffice.py hide --port 9223` se `:9223` era stato avviato ex-novo in `--hidden`, oppure `hide --port 9223 --if-offscreen` se era già attivo (così un'eventuale finestra visibile aperta dall'utente non viene nascosta). Per tool/skill background stateless aggiungere sempre `--idle-stop 10 --armed-by <nome_tool>` (vedi promemoria sotto).
4. **Escalation & De-escalation pulita (`show` default vs `--foreground` vs `hide --if-not-foreground`)**: `chrome_backoffice.py show` (default zero-focus) disarma `idle-stop`, attiva la tab target via `/json/activate/<id>`, ripristina il pulsante sulla barra applicazioni (`WS_EX_APPWINDOW`) con `SW_SHOWMINNOACTIVE` e attiva il **lampeggio di attenzione ambra/rosso (`FlashWindowEx`)** **senza rubare il focus né attivare la Dock**. Il primo piano (`show --foreground`) è riservato **solo** a richiesta/clic esplicito dell'utente (mai per fare screenshot!). Per riportare invisibile una finestra lasciata minimizzata prima di nuovi click/screenshot background, usa `hide --if-not-foreground` (o `deescalate: true` in `cdp_helper.cjs`).
5. **Chiusura manuale con la `X` dopo supervisione**: dopo l'escalation `show`, è normale che l'utente chiuda la finestra Chrome con la `X` al termine dell'intervento. Prima di eseguire eventuali step CDP successivi, l'agente deve sempre verificare/riavviare `:9223` con `start --hidden` senza assumere che la finestra sia rimasta aperta.

> [!IMPORTANT]
> **Promemoria per Sviluppi Futuri (Nuove Skill, Tool e `PROC-xxx` su `ChromeBackOffice :9223`)**:
> Ogni volta che sviluppiamo una nuova Skill, un nuovo tool CLI o una `PROC-xxx` che usa `ChromeBackOffice :9223`:
> - **Tool / Skill background stateless o read-only** (stile WhatsApp Web, Telegram Web, Google Keep, scarichi/estrazioni): integrare **obbligatoriamente nel codice del tool** (mai affidarlo alla memoria dei modelli *low-tier*) il pattern a 2 tempi:
>   1. **Prima del lavoro CDP**: disarmare eventuali timer pendenti con `chrome_backoffice.cancel_idle_timer(port=port, remove_task=False)` (`< 1 ms`, zero subprocess).
>   2. **Nel `finally`**: passare `--idle-stop 10 --armed-by <nome_tool>` a `chrome_backoffice.py hide --port <port> [--if-offscreen]`. **Mai** armare il timer sui comandi `login` / `show`.
> - **Portali / `PROC-xxx` operativi con bozze o HITL** (form in compilazione, 2FA/SPID/CIE, revisione umana): **non** armare mai il timer prima della conferma umana; usare `show` (che disarma automaticamente il timer) e armare `python tools/chrome_backoffice.py idle-stop --minutes 10` solo a flusso completamente chiuso senza attese utente.

### 13.5 Smart Escalation Zero-Disturbo, Dock Opt-In & *Safe Drafts by Default*
- **Principio *Safe Drafts by Default***: ogni automazione web compila form, allega documenti e salva **bozze** in background senza mai confermare invii definitivi, pagamenti o trasmissioni irreversibili.
- **Direttiva Universale Zero-Focus-Stealing**: non portare **mai** finestre in primo piano d'ufficio mentre l'utente lavora (zero `SetForegroundWindow`, zero `--foreground` per screenshot). Quando serve intervento umano diretto (2FA / OTP / SPID / CIE, sessione scaduta o revisione visiva di una bozza), **`chrome_backoffice.py show`** prepara di default la scheda sulla taskbar con **lampeggio di attenzione** (senza rubare il focus) e avvisa in chat; usa `--foreground` **solo** su richiesta o clic esplicito dell'utente.
- **Antigravity Dock solo Opt-In**: la Dock parte **spenta (`Enabled=0`)** su ogni nuova installazione e `--dock` è `False` di default in `chrome_backoffice.py` e `web_apps_registry.py`. Non attivarla mai in automatico: proponila prima e spiegando come disattivarla (`Win+Alt+D` o icona tray).

#### 13.5.1 Registro Web App (`config/web_apps_registry.json`) & Onboarding Proattivo da Browser Personale
Per guidare gli utenti non tecnici che aprono gestionali/portali web nel proprio browser personale (Brave, Edge, Chrome, Firefox) invece che in `ChromeBackOffice`, la suite integra un registro Dual-Layer gestito da [`tools/web_apps_registry.py`](../tools/web_apps_registry.py) e consultato automaticamente anche da `cu_observe` (`web_app_background_advice`):
- **Engine DB (`config/web_apps_registry.json`)**: catalogo curato distribuito a tutti i clienti (`persistent`, `optional_2fa`, `strict_2fa`, euristiche banche/PA e pattern ignorati). Il Manutentore può arricchirlo con `python tools/web_apps_registry.py record --scope engine ...`.
- **Override & Apprendimento Utente (`<USER_ROOT>/config/web_apps_user.json`)**: memorizza app scoperte sul campo e lo stato per app (`prompted`, `connected`, `stay_personal`) senza mai scrivere nell'Engine (Regola 15).
- **Flusso `onboard-login`**: per app `persistent`/`optional_2fa`/ignote apre `ChromeBackOffice` sull'URL esatto (`show --url ...`) per un login una tantum; per app `strict_2fa` (home banking, SPID/CIE) si rifiuta di proporre il cambio browser e lascia operare sulla finestra già autenticata con Safe Drafts.

### 13.6 Configurazione Multi-Azienda
Per studi professionali o postazioni che gestiscono più aziende/clienti distinti, è possibile affiancare più istanze isolate assegnando porta CDP e directory profilo dedicate (es. Azienda A su **`:9223`** con `ChromeBackOffice`, Azienda B su **`:9224`** con `ChromeBackOffice_<azienda>`), evitando qualsiasi sovrapposizione di cookie o sessioni tra società diverse.

### 13.7 Privacy & Conformità GDPR
- **Zero Credenziali nei Prompt o nei Repository**: password, PIN e token di sessione non vengono mai salvati in chiaro nei prompt, nei file `AGENTS.md`, nelle procedure `PROC-xxx` o nei repository Git.
- **100% Locale sul PC del Cliente**: cookie, localStorage e sessioni autenticate rimangono confinati esclusivamente nella directory locale `%USERPROFILE%\BackOffice\ChromeBackOffice` sulla macchina del cliente, sotto il pieno controllo del titolare dei dati.

---

## 14. 📦 STANDARD `%USERPROFILE%\BackOffice\`, SETUP GUIDATO & AUTO-SYNC GIT SSH INVISIBILE

Per evitare perdita dati in caso di formattazione, evitare corruzioni di OneDrive su `.git/` / SQLite e mantenere sincronizzato il repository privato utente con l'agente remoto, la struttura canonica standard su Windows è:

```text
%USERPROFILE%\BackOffice\
├── back-office-agents-suite\      ← Engine (repo Git condiviso, aggiornato via SYS-005)
├── back-office-utente-<slug>\     ← Utente (repo Git privato, auto-sync invisibile)
└── ChromeBackOffice\              ← Profilo Chrome CDP :9223 (solo locale)
```

### 14.1 Flusso Guidato Passo-Passo (Automazione Parallela con Chrome)
> [!IMPORTANT]
> **Pre-Requisito Obbligatorio (Step 0 — Eseguibile Direttamente dall'Agente Installatore)**: copia il template **`config/global_agents.template.md`** dentro **`%USERPROFILE%\.gemini\config\AGENTS.md`** (con il comando automatico in **Sez. 2.6**) e verifica la presenza di eventuali skill globali in `%USERPROFILE%\.gemini\config\skills\`.

1. **Step 1 — Percorsi, Pin & Variabili d'Ambiente (`BACKOFFICE_USER_DIR`)**:
   ```powershell
   python tools/setup_backoffice_env.py configure-paths --slug <slug> --json
   ```
   Crea `%USERPROFILE%\BackOffice\ChromeBackOffice` e `<USER_ROOT>\config\computer_use_recipes\`, scrive `.backoffice_workspace.json` nell'Engine e imposta le variabili utente `BACKOFFICE_USER_DIR`, `BACKOFFICE_ENGINE_DIR` e `BACKOFFICE_CHROME_PROFILE_DIR`.
2. **Step 2 — Chiave SSH Deploy Isolata (`Ed25519`) & Remote**:
   ```powershell
   python tools/setup_backoffice_env.py setup-ssh-key --slug <slug> --repo-ssh <owner>/back-office-utente-<slug> --json
   ```
   Genera `~/.ssh/backoffice_user_<slug>_ed25519` (passphrase vuota per sync unattended), aggiunge il blocco `Host github-backoffice-<slug>` in `~/.ssh/config` e imposta `origin` su `git@github-backoffice-<slug>:<owner>/back-office-utente-<slug>.git`. Restituisce `public_key` e `github_deploy_keys_url`.
3. **Step 3 — Creazione Repo Privato & Deploy Key su GitHub (`ChromeBackOffice :9223` — VIETATO browser interno harness)**:
   Avvia `python tools/chrome_backoffice.py start` (se non già attivo) e opera tramite Playwright `connectOverCDP("http://127.0.0.1:9223")` (o `chrome-devtools-mcp --browserUrl=http://127.0.0.1:9223`):
   - **Rilevamento Auth / Sudo su Repo Privato**: su un repository privato, se non sei loggato GitHub restituisce `404 Page not found` invece di fare redirect a `/login`. Verifica sempre `<meta name="user-login">` (vuoto ⇒ `AUTH_REQUIRED`) e la presenza di prompt `Confirm access`/Sudo/2FA; in caso di `AUTH_REQUIRED`, porta in primo piano `ChromeBackOffice` direttamente sul login con `python tools/chrome_backoffice.py show --url "https://github.com/login?return_to=%2F<owner>%2Fback-office-utente-<slug>%2Fsettings%2Fkeys"` e attendi la conferma dell'utente (Tier 0).
   - Se `<owner>/back-office-utente-<slug>` non esiste (con `<meta name="user-login">` valorizzato): naviga su `https://github.com/new`, imposta **Repository name** = `back-office-utente-<slug>`, seleziona **Private**, clicca **Create repository**.
   - Naviga su `https://github.com/<owner>/back-office-utente-<slug>/settings/keys` → **Add deploy key** → Title `BackOffice AutoSync (<PC>)`, incolla `public_key`, spunta **Allow write access**, clicca **Add key**.
   - Verifica immediata da terminale (non interattiva su `known_hosts`; `exit 1` con `You've successfully authenticated` è l'esito atteso su GitHub) e primo push:
     ```powershell
     ssh -T -o BatchMode=yes -o StrictHostKeyChecking=accept-new git@github-backoffice-<slug>
     git -C "<USER_ROOT>" push -u origin main
     ```
4. **Step 4 — Installazione Scheduled Task Invisibile (Al Login + Ogni 3 Ore)**:
   ```powershell
   python tools/setup_backoffice_env.py install-autosync --interval-hours 3 --login-delay-minutes 2 --json
   ```
   Registra `AntigravityUserGitAutoSync` con `pythonw.exe` + `CREATE_NO_WINDOW` (zero finestre console/flash, nessun privilegio Admin). Esegue [`tools/user_git_autosync.py`](../tools/user_git_autosync.py) al login (+2 min) e poi ogni 3 ore con lock anti-concorrenza, fast-path ~50ms a repo pulito, `pull --rebase --autostash` bidirezionale, doppia guardia anti-`secrets.key`/`local_machine.json`/`.env`/file `> 10 MB` e log rotativo in `<USER_ROOT>/runtime/user_git_autosync.log`.
5. **Step 5 — Collaudo & Backup Master Key**:
   ```powershell
   python tools/user_git_autosync.py --dry-run --json
   python tools/setup_backoffice_env.py status --json
   ```
   **Promemoria critico**: salva una copia di `<USER_ROOT>/config/secrets.key` nel password manager (è l'unico file cifrante escluso da Git).

---

### 14.2 🔄 Auto-Update Giornaliero Engine (`release` — Mirror Pubblico HTTPS Open-Core)

L'Engine di sviluppo (`andryxTS/back-office-agents-suite`) resta **100% privato** con i rami `main` e `release`. I PC dei clienti e gli ambienti **Antigravity Remote** puntano invece per default al **mirror pubblico Open-Core** (`https://github.com/andryxTS/back-office-agents-engine.git`, solo branch `release`, storia pulita senza file riservati e con `LICENSE` proprietaria *All Rights Reserved*), **eliminando la necessità di chiavi SSH o login GitHub del manutentore sui PC clienti**.

*(Solo se in un deploy aziendale si preferisce mantenere anche `release` su repo privato, resta disponibile il fallback opzionale `setup-engine-ssh-key` con Deploy Key RO).*

#### Procedura Ultra-Rapida sul PC Cliente (~30 Secondi — 100% Eseguita dall'Agente, Zero Terminale all'Umano)
> 🤖 **Direttiva Agente Installatore**: l'umano non usa il terminale; l'agente esegue autonomamente tutti i comandi sottostanti, chiedendo all'umano solo eventuale login/2FA GitHub (Tier 0) se `gh` non è autenticato.

1. **Genera Chiave SSH Read-Only & Configura Remote Engine**:
   ```powershell
   python tools/setup_backoffice_env.py setup-engine-ssh-key --repo-ssh andryxTS/back-office-agents-suite --copy-clipboard --json
   ```
   - Genera `~/.ssh/backoffice_engine_readonly_ed25519` (separata dalla chiave utente), aggiunge `Host github-backoffice-engine` in `~/.ssh/config`, imposta `origin` dell'Engine su `git@github-backoffice-engine:andryxTS/back-office-agents-suite.git`.
   - **Registrazione Deploy Key Read-Only su GitHub (100% autonoma)**:
     - Se `gh` è autenticato sull'account manutentore, aggiungere `--register-gh` al comando sopra per registrare automaticamente la Deploy Key Read-Only in 1 solo step.
     - Altrimenti l'agente apre **`https://github.com/andryxTS/back-office-agents-suite/settings/keys`** tramite **`ChromeBackOffice :9223`** (se non autenticato porta in primo piano il login Tier 0 con `chrome_backoffice.py show --url ...`), clicca **Add deploy key**, imposta Title `BackOffice Engine RO (<Cliente>)`, incolla `public_key`, lascia **DESELEZIONATO *"Allow write access"*** (rigorosamente Read-Only!) e clicca **Add key**.
2. **Verifica Handshake SSH (One-Liner)**:
   ```powershell
   ssh -T -o BatchMode=yes -o StrictHostKeyChecking=accept-new git@github-backoffice-engine
   ```
   *(Esito atteso: `You've successfully authenticated, but GitHub does not provide shell access.`)*
3. **Passa su `release` & Installa Task Giornaliero Invisibile**:
   ```powershell
   python tools/setup_backoffice_env.py install-engine-autoupdate --switch-to-release --json
   ```
   - Porta l'Engine sul branch `release` (`origin/release`), imposta `engine_auto_update.enabled = true` in `<USER_ROOT>/config/local_machine.json` (gitignored) e registra il Scheduled Task invisibile **`AntigravityEngineAutoUpdate`** (`pythonw.exe`, al logon +3 min e ogni 24h, zero finestre console, zero privilegi Admin).
   - Ad ogni nuovo commit scaricato su `release`, [`tools/engine_auto_update.py`](../tools/engine_auto_update.py) esegue automaticamente: rebuild `computer-use` (se modificato), `pip`/`npm` install (se `requirements.txt`/`package.json` modificati), riavvio selettivo `:3016`/`:3055` e audit Blueprint `SYS-005` **in sola lettura** (notificando eventuali gap in `<USER_ROOT>/notifiche/notifica_bacheca_agente_locale.md` senza mai alterare le `PROC-xxx` del cliente).
4. **Verifica Rapida**:
   ```powershell
   python tools/engine_auto_update.py status --json
   ```

#### Flusso Quotidiano Manutentore (100% Eseguito dall'Agente — Zero Terminale all'Umano)
Sul PC manutentore si lavora normalmente su `main`. Su richiesta in chat del Manutentore:
- ***"Fai commit e push"***: l'agente verifica `git status` e branch `main` (mai commit diretti su `release`), esclude segreti/file ignorati, esegue `git add` mirato + `git commit` + `git push origin main`.
- ***"Pubblica la release"*** / ***"Fai merge con release"*** / ***"Pubblica le ultime modifiche ai clienti"***: l'agente esegue automaticamente:
```powershell
# 1. Anteprima commit pronti per il rilascio (senza pushare né cambiare branch)
python tools/engine_auto_update.py publish --dry-run --json

# 2. Pubblica main -> release + snapshot filtrato sul mirror pubblico (opzionale --tag v1.4.0)
python tools/engine_auto_update.py publish --public-mirror --json

# (Se richiesto esplicitamente di promuovere l'ultimo origin/main ignorando modifiche locali non committate)
python tools/engine_auto_update.py publish --from-origin-main --json
```

> [!IMPORTANT]
> **Tripla Protezione del PC Manutentore (Zero Rischi di Perdita Modifiche)**:
> Sul PC manutentore **NON** eseguire `install-engine-autoupdate`. Anche in caso di invocazione accidentale, `engine_auto_update.py` integra 3 blocchi simultanei: **(1)** Opt-in esplicito in `local_machine.json` (`enabled: false` di default) + file sentinella opzionale `.no-auto-update`; **(2)** Branch Guard (si ferma subito se il branch attivo non è `release`, es. `main`); **(3)** Clean-Tree Guard + `git pull --ff-only` (rifiuta il pull se ci sono file tracciati modificati).

---

## 15. 🔔 SIDECAR WATCHER (`backoffice-suite/backoffice_watcher`), TRAY BADGE & STARTUP WINDOWS

Per mantenere il monitoraggio email attivo in background a zero token (con avvio automatico degli agenti tramite `agentapi` solo su regole pertinenti), Windows Tray Badge e UI dedicata:

1. **Registrazione Sidecar Consolidato nel Plugin Unificato (`.agents/plugins/backoffice-suite/sidecars/backoffice_watcher/sidecar.json`)**:
   - **ID Sidecar Consolidato**: **`backoffice-suite/backoffice_watcher`** (sincronizzato automaticamente in `%USERPROFILE%\.gemini\config\plugins\backoffice-suite\sidecars\backoffice_watcher\sidecar.json` tramite `SYS-005`, Sezione 5.9).
   - **Avvio Portabile (`launch.mjs`)**: il manifest esegue `node launch.mjs` (`restart_policy: "always"`, `has_web_ui: true`, `SIDECAR_UI_ENTRYPOINT_AUX_PANE`, `display_name: "Centro Notifiche Back-Office"`), che risolve automaticamente `BACKOFFICE_ENGINE_DIR` e l'interprete Python avviando `python -u tools/watcher/backoffice_watcher.py run --sidecar ...` con i permessi `agent_permissions` sulle 3 cartelle Back-Office e progetto dedicato per non inquinare la cronologia chat principale.
   - **Configurazione Obbligatoria Progetto Dedicato (`Centro Notifiche Back-Office` + 3 Cartelle di Lavoro)**: al primo avvio del plugin `backoffice-suite/backoffice_watcher`, Antigravity crea automaticamente un progetto chiamato `backoffice-suite/backoffice_watcher` **privo delle cartelle di lavoro** (Engine, Utente, Documenti), facendo girare "al buio" gli agenti automatici. Subito dopo il primo riavvio di Antigravity eseguire obbligatoriamente:
     ```powershell
     python tools/watcher/backoffice_watcher.py setup-project --json
     python tools/watcher/backoffice_watcher.py doctor --json
     ```
     Verificare che `doctor --json` restituisca `"watcher_project_ok": true` (nome **`Centro Notifiche Back-Office`** + tutte e 3 le cartelle montate in `projectResources.resources`: `back-office-agents-suite`, `back-office-utente-<nome>`, cartella Documenti; in alternativa impostarle manualmente da UI in *Settings ➔ Projects ➔ Folders*).
   - **Nota di Cutover da Installazioni Pre-Consolidamento**: se sulla postazione era presente il vecchio sidecar standalone in `%USERPROFILE%\.gemini\config\sidecars\backoffice_watcher\`, rimuoverlo (e pulire l'eventuale voce legacy in `%USERPROFILE%\.gemini\config\config.json`, vedi Sezione 5.3 punto 4) prima di riavviare Antigravity, per evitare **voci duplicate** del Centro Notifiche nel pannello laterale.
   - Avvia automaticamente la **Tray Icon Windows** con badge numerico delle pratiche non lette (numero grande a tutta icona se `> 0`, spunta grigia neutra `✓` a `0`) e finestra dedicata sul browser predefinito Chromium (Brave/Chrome/Edge, senza duplicare finestre già aperte).
2. **Avvio Automatico di Antigravity in Tray Icon al Login di Windows**:
   - > [!IMPORTANT]
     > **PREREQUISITO OBBLIGATORIO IN ANTIGRAVITY 2.0**: prima (o subito dopo) l'installazione, apri **Antigravity ➔ Settings ➔ Preferences ➔ General** e **abilita `Run in background`** (su Windows è disattivato di default). Con `Run in background` attivo, chiudendo la finestra principale Antigravity resta in esecuzione nella **Tray Icon nativa** mantenendo accesi `language_server`, il Sidecar `backoffice_watcher` e il Presence Lease verso Cloudflare KV.
   - Installa il collegamento silenzioso in Esecuzione Automatica (`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AntigravityTrayAutostart.lnk`, zero flash console e zero-VBS tramite `launch_antigravity_tray_hidden.pyw` + `start_antigravity_tray.ps1`):
     ```powershell
     powershell -ExecutionPolicy Bypass -File tools/watcher/install_antigravity_autostart.ps1
     ```
   - **Come funziona al login**: attende `6s` di stabilizzazione, avvia `Antigravity.exe` minimizzato (nessun furto di focus), attende l'inizializzazione del `language_server` e dei sidecar, poi se `runInBackground` è attivo in `%APPDATA%\Antigravity\app_storage.json` invia `WM_CLOSE` alla finestra per nascondere Antigravity nella Tray Icon nativa (altrimenti lo lascia minimizzato come paracadute senza chiuderlo; idempotente se l'app è già avviata).
   - **Verifica rapida & disinstallazione**:
     ```powershell
     powershell -ExecutionPolicy Bypass -File tools/watcher/install_antigravity_autostart.ps1 -Status
     powershell -ExecutionPolicy Bypass -File tools/watcher/start_antigravity_tray.ps1 -DryRun
     powershell -ExecutionPolicy Bypass -File tools/watcher/install_antigravity_autostart.ps1 -Uninstall
     python tools/watcher/backoffice_watcher.py doctor --json
     ```
3. **Sync Promemoria Reali su Google Keep via `ChromeBackOffice :9223` (Invisibile)**:
   - I promemoria di preventivo/follow-up (`tools/todo_manager.py`) scrivono sempre in locale (`data/todo_backlog.json` + `data/ToDo_BackOffice.md`) e sincronizzano in background su `keep.google.com` tramite `tools/google_keep_cdp.cjs` su `ChromeBackOffice :9223` (`--hidden`).
   - Al primo setup su un nuovo PC, verificare/completare una sola volta il login Google in `ChromeBackOffice`:
     ```powershell
     python tools/todo_manager.py sync-keep --show-login --json
     ```
     Da quel momento in poi la sincronizzazione verso la nota condivisa *"ToDo Back-Office"* avviene automaticamente in background invisibile senza aprire finestre.
4. **Configurazione Anti-Spam & Coda Dubbi (`<USER_ROOT>/config/watcher_rules.json`)**:
   - Valorizzare `email.own_domains` con il dominio (o i domini) del sito aziendale del cliente per intercettare e scartare i cold pitch che citano il sito, e verificare `email.expected_languages` (default `["it"]`).
   - Impostare se desiderato l'intervallo di cernita batch AI per le email dubbie in `doubtful_triage.interval_minutes` (default `120` minuti, modificabile anche dall'interfaccia web del Centro Back-Office).
   - **Zero account/API key per i filtri online**: `email.online_spam_filters` (**Spamhaus DBL** DNS, **RDAP Domain Age**, **Postmark Spamcheck API**) funziona out-of-the-box senza registrazioni o chiavi API aggiuntive (sempre fail-open con timeout max `5s`).

---

## 16. 🛠️ ASSISTENZA REMOTA (AVVIO DA CHAT, IMPOSTAZIONI E DESKTOP)

1. **Avvio rapido da chat (1 comando, zero esplorazione)**:
   - Modalità predefinita sicura (`read_only`):
     ```powershell
     node tools/remote_support/gui_server.mjs --headless --auto-start --mode read_only
     ```
   - Modalità completa con interventi diretti (`full`, **solo** su richiesta esplicita):
     ```powershell
     node tools/remote_support/gui_server.mjs --headless --auto-start --mode full
     ```
   - **OBBLIGATORIO su `run_command`**: impostare sempre **`IsDaemon: true`** e **`WaitMsBeforeAsync: 5000`**. Su Windows, lanciare `gui_server.mjs` in un comando sincrono (`IsDaemon: false`) fa uccidere immediatamente il processo figlio dal Windows Job Object all'uscita della shell (sessione morta sul relay).
   - Output deterministico su stdout: `RS_READY code=<XXX-YYY> mode=<read_only|full> expires=<ISO> pid=<PID>` (in caso di errore: `RS_ERROR error=<dettaglio>` su stderr).
2. **Cambio modalità (`read_only` ↔ `full`)**:
   - Rilanciare `gui_server.mjs --headless --auto-start --mode <nuova_modalità>` (`IsDaemon: true`): se è già attiva una sessione con modalità diversa, `gui_server.mjs` chiude pulitamente quella precedente via `POST /api/shutdown` e apre la nuova.
3. **Avvio grafico & Desktop**:
   - Dalle Impostazioni Back-Office: `bo_open_settings(section="remote_support")`.
   - Da collegamento Desktop: `Assistenza Remota Back-Office.lnk` (`tools/remote_support/Avvia_Assistenza_Remota.pyw`, launcher zero-VBS che apre Edge/Chrome in modalità app).
4. **Stato & chiusura pulita**:
   - File di stato runtime: `%TEMP%\backoffice_remote_support_state.json` (con `pid`, `controlPort`, `controlToken`, `code`, `mode`, `expiresAt`).
   - Chiusura pulita: `POST http://127.0.0.1:<controlPort>/api/stop` con header `X-Control-Token: <controlToken>` (oppure `manage_task(Action: 'kill', TaskId: ...)` sul task daemon avviato in chat).
