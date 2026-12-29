# Guida Fisica di Installazione — PC Beta-Tester (Windows 10/11)

Questa guida descrive la sequenza esatta per installare **Back-Office Agents Suite** su un PC Windows di un beta-tester partendo da zero, usando l'Installer GUI (`Installa_BackOffice.cmd`) e la **Deploy Key SSH Read-Only** per gli aggiornamenti automatici dal branch `release`.

---

## A. Preparazione (una tantum sul PC del Manutentore — Zero Terminale)
1. **Commit, Push e Pubblica `release` (via Antigravity)**:
   - Chiedi direttamente in chat ad Antigravity sul tuo PC Manutentore: *"Fai commit e push su main, poi pubblica la release su GitHub per i PC beta-tester (SYS-005)."* (l'agente esegue dry-run e promozione `main -> release` in autonomia, senza aprire terminali).
2. **Prepara la chiavetta USB** (con o senza pacchetti offline pre-scaricati):
   - Copia in `BackOffice_Installer\` dalla root del repo `Installa_BackOffice.cmd`, `Avvia_Assistenza_Bootstrap.cmd` (assistenza remota pre-install + chat/appunti zero-dipendenze) e la cartella `installer\`.
   - *(Consigliato per installazioni lampo senza attesa Wi-Fi)* Esegui una volta sul PC Manutentore:
     `powershell -ExecutionPolicy Bypass -File "installer\download_offline_packages.ps1" -TargetDir "E:\BackOffice_Installer\installer\packages"`
     e copia opzionalmente anche `Antigravity*.exe` in `installer\packages\antigravity\`. L'Installer GUI rileverà automaticamente i pacchetti offline (`Offline pronto`) e userà `winget` solo come fallback.

---

## B. Installazione su ogni PC Beta-Tester (8 passi: Step 0 → Step 7)

### Step 0 — Panoramica & Consenso Cliente (Prima di Iniziare)
- Appena si apre l'Installer GUI (`Installa_BackOffice.cmd`), leggi insieme al cliente la schermata **0. Panoramica & Account**: riepiloga gli account/servizi che verranno creati o attivati a suo nome (**Progetto Google Cloud "In Produzione"**, **GitHub**, **Cloudflare**, eventuale **Bot Telegram**, **2FA/App Password Gmail** e **chiave Vault `secrets.key`**), i canali collegati in automatico e la differenza tra permessi tecnici R/W e modalità operativa ***Safe Drafts***.

### Passo 1 — Installa Antigravity 2.0
1. Installa **Antigravity 2.0 Standalone** sul PC del beta-tester e fai login con il suo account.
2. In Antigravity apri **Settings -> Preferences -> General** e attiva **Run in background** (serve per l'avvio silenzioso in Tray Icon e il Centro Notifiche).

### Passo 2 — Avvia l'Installer GUI dalla chiavetta
1. Copia la cartella `BackOffice_Installer\` dalla chiavetta sul Desktop (o in `C:\Users\<utente>\BackOffice\`).
2. Fai **doppio clic** su `Installa_BackOffice.cmd`: avvia il server in background (senza `.vbs`) e apre automaticamente la finestra dell'Installer in Microsoft Edge (`--app`) senza finestre di terminale persistenti.

### Passo 3 — Step 1 GUI: Prerequisiti Windows
- *(Consigliato se installi sul posto)* Nel riquadro **Controllo Account Utente (UAC)** in cima allo Step 1, puoi cliccare **Apri Impostazioni UAC Windows** per abbassare temporaneamente o disattivare l'UAC ed evitare blocchi sui prompt durante l'installazione dei prerequisiti (andrà poi ripristinato allo Step 7).
- *(Solo nuovi PC Windows 11 24H2/25H2)* Se compare l'avviso **Smart App Control (Controllo intelligente delle app) ATTIVO**, clicca **Apri Controllo intelligente delle app** (`windowsdefender://smartapp`) e seleziona **Disattiva** (conferma **Sì**) se vuoi il Menu Contestuale Windows 11 di 1° livello ed evitare blocchi su DLL/EXE locali (`0x800711C7`) e modalità limitata di PowerShell (*Constrained Language Mode*); altrimenti allo Step 4 verrà attivato automaticamente il fallback classico.
- Controlla i semafori di **Git**, **Python 3.12**, **Node.js LTS**, **AutoHotkey v2**, **Google Chrome**, **Google Drive for Desktop** e **Antigravity 2.0**.
- Clicca il pulsante unico **Installa Tutti i Prerequisiti Mancanti** (oppure i singoli bottoni **Installa** su ogni voce gialla *"Da configurare"*).
- Apri **Google Drive for Desktop** e fai login con l'account Google del beta-tester (così le cartelle sincronizzate saranno subito pronte per `SYS-007` nella prima chat). Al termine clicca **Aggiorna Stato**: tutti i prerequisiti diventano verdi.

### Passo 4 — Step 2 GUI: Repository Engine Pubblico (HTTPS) + Repo Utente
1. Inserisci lo **Slug Azienda / Utente** del cliente (es. `mario`, minuscolo senza spazi).
2. *(Opzionale / formativo)* Nel riquadro **Stile di comunicazione dell'assistente**, chiedi al cliente: *«Se avessi appena assunto un giovane dipendente come tuo impiegato, come vorresti che si rivolgesse a te?»*. Lascia su **Default** (del tu) oppure imposta **Lei** e/o una qualifica (es. `Ingegnere`, `Dottore`, `Avvocato`); resta sempre modificabile anche dopo in *Impostazioni Back-Office → Profilo Azienda*.
3. Verifica che *URL Repo Engine* sia `https://github.com/andryxTS/back-office-agents-engine.git` e *Branch Engine* sia `release` (nessuna chiave SSH richiesta per l'Engine pubblico; la sezione Deploy Key SSH è solo sotto *"Opzioni avanzate"*).
4. Clicca **Clona Engine / Crea Repo Utente & Percorsi** (i log scorrono in tempo reale in modalità asincrona).

### Passo 5 — Step 3 e Step 4 GUI: Dipendenze & Integrazioni Windows
1. Vai allo **Step 3** e clicca **Installa Dipendenze, Playwright & Modello Memoria** (installa `requirements.txt` con `--prefer-binary`, pre-scarica il modello ONNX della memoria, installa Playwright JS per `ChromeBackOffice :9223` e compila/verifica Computer Use; i log scorrono in diretta).
2. Vai allo **Step 4** e clicca:
   - **Configura Integrazioni Windows** (regole globali, **MCP `chrome-devtools-mcp` su `:9223`**, sync plugin e cutover eventuali sidecar legacy duplicati, servizio anteprima documenti `:3016` con verifica online automatica, AHK Dock & Startup, Tray Autostart, Menu Contestuale Windows coerente con lo stato attuale). **Non forza più** l'attivazione silenziosa della Modalità Sviluppatore.
   - **Sezione dedicata «Menu Contestuale Windows 11 & Modalità Sviluppatore»**: promemoria su quando conviene attivarla (PC autonomi di professionisti/PMI: menu al 1° clic destro, impatto nullo per l'utente) e quando evitarla (PC aziendali gestiti da IT/policy: usa il fallback classico *Mostra altre opzioni* + *Invia a* senza modifiche di sistema), con rilevamento automatico di **Smart App Control** (`windowsdefender://smartapp`, blocco `0x800711C7` su DLL locali e fallback classico automatico se lasciato attivo) e guida pratica 1-clic o manuale via *Impostazioni → Sistema → Per sviluppatori*.
   - **Attiva Auto-Update Engine (Solo PC Cliente)** (registra il task giornaliero di aggiornamento silente sul branch `release`).

### Passo 6 — Step 5 e Step 6 GUI: Configura Antigravity, GCP OAuth & Backup GitHub/Remoto
1. Vai allo **Step 5** (`Configura Antigravity`) e completa la checklist guidata:
   - Login in Antigravity, **pin di Antigravity sulla barra delle applicazioni Windows** (clic destro sull'icona attiva → *Aggiungi alla barra delle applicazioni*), creazione Progetto sulla cartella `back-office-agents-suite`, aggiunta cartella `back-office-utente-<slug>` (e cartella Google Drive se pronta) in *Settings -> Projects -> Folders*.
   - **Settings**: in **Preferences -> General** attiva **Run in background**, **Keep computer awake** e imposta **Queued messages → Send Immediately**; in **Account** (profilo in basso a sinistra) **Disattiva telemetria**; in **Agent -> Permissions** (**IMPORTANTISSIMO**) attiva la modalità **Turbo** su entrambi (*This Computer / Locale* e *Remote / Remoto*) e su **Remote** aggiungi in **Network access rules → Read URLs (`Allow`)** i **5 domini base** (`api.telegram.org`, `github.com`, `googleapis.com`, `pypi.org`, `pythonhosted.org`) **+ l'hostname esatto del Worker Cloudflare** (`mail-bridge-<slug>.<subdominio>.workers.dev`, **non** il generico `workers.dev`); in **Agent -> Models & Usage** imposta Orchestratore **Neon Medium** & Esecutore **Helium Medium**; in **Preferences -> Appearance -> Advanced Settings** attiva l'indicatore quota.
   - **MCP, Plugin & GCP (`5f`–`5g-ter`)**: verifica **MCP `chrome-devtools-mcp`** attivo, attiva il plugin **Back-Office Suite** (`5g`) e i **5 plugin ufficiali Google Workspace** (`5g-bis`). Nella sezione **`5g-ter` (OBBLIGATORIA)** crea il progetto Google Cloud con app pubblicata **"In Produzione"** (token permanente a vita), salva `client_secret.json` e autorizza sia **Anteprime Docs/Sheets/Drive** (`auth_gdocs.py`) sia **Sensore Calendario Watcher** (`auth_gcalendar.py`) — oppure lascia completare automaticamente all'agente in Prima Chat.
   - **Canali opzionali (`5h`–`5k`)**: eventuale Password per le app Gmail (`5h`), QR WhatsApp/Telegram Web (`5i`), Bot Telegram (`5j`) e Ponte Cloudflare Mail Bridge + KV (`5k`, obbligatorio se usa Telegram Remoto).
   - Clicca **Esegui Health Check Completo** per verificare `:3016` e gli stati verdi.
2. Vai allo **Step 6** (`Backup GitHub & Remoto`): crea il repo privato su GitHub del cliente (`6.1–6.2`), genera e incolla la Deploy Key RW (`6.3`), esegui primo push + Auto-Sync 3h (`6.4`), crea il progetto **`Back-Office Remoto`** su `antigravity.google.com` (`6.5`) e configura obbligatoriamente **Settings → Permissions → Remote → Network access rules → Read URLs (`Allow`)** con i 5 domini base (`api.telegram.org`, `github.com`, `googleapis.com`, `pypi.org`, `pythonhosted.org`) **+ l'hostname esatto del Worker Cloudflare** (`mail-bridge-<slug>.<subdominio>.workers.dev`, **non** il generico `workers.dev`) e **Settings → Models & Usage → Orchestrator Settings** (**Orchestratore `Neon Medium`** & **Esecutore `Helium Medium`**, stessa scelta di Antigravity locale), incolla il **Setup Script** (`6.6`) e, se usa Bot Telegram, crea le **4 Automazioni della Staffetta** (`6.7`) e clicca il pulsante in alto nella stessa schermata **Automations** per **connettere l'account** (installa le credenziali necessarie all'avvio autonomo in remoto).

### Passo 7 — Step 7 GUI: Prima Chat (`SYS-008` + Onboarding)
- Vai allo **Step 7**, verifica il cruscotto finale (se hai abbassato o disattivato l'UAC allo Step 1, comparirà il promemoria per **ripristinarlo** al livello predefinito prima della consegna del PC), clicca **Copia Prompt Onboarding Prima Chat**, poi **Apri Antigravity** e incolla il prompt nella prima chat: l'agente eseguirà **`SYS-008`** (`verify_and_complete_setup.py audit/repair`, incluso `chrome-devtools-mcp` e verifica `checks.google_oauth`) e completerà profilo azienda (`SYS-000`), **Google Drive Mirror (`SYS-007`)**, eventuale Playbook **GCP "In Produzione"** (`auth_gdocs.py` + `auth_gcalendar.py`), Email/PEC nel Vault, Telegram e smoke test finale.
