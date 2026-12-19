# Guida Fisica di Installazione — PC Beta-Tester (Windows 10/11)

Questa guida descrive la sequenza esatta per installare **Back-Office Agents Suite** su un PC Windows di un beta-tester partendo da zero, usando l'Installer GUI (`Installa_BackOffice.cmd`) e la **Deploy Key SSH Read-Only** per gli aggiornamenti automatici dal branch `release`.

---

## A. Preparazione (una tantum sul PC del Manutentore — Zero Terminale)
1. **Commit, Push e Pubblica `release` (via Antigravity)**:
   - Chiedi direttamente in chat ad Antigravity sul tuo PC Manutentore: *"Fai commit e push su main, poi pubblica la release su GitHub per i PC beta-tester (SYS-005)."* (l'agente esegue dry-run e promozione `main -> release` in autonomia, senza aprire terminali).
2. **Prepara la chiavetta USB** (con o senza pacchetti offline pre-scaricati):
   - Copia in `BackOffice_Installer\` dalla root del repo `Installa_BackOffice.cmd` e la cartella `installer\`.
   - *(Consigliato per installazioni lampo senza attesa Wi-Fi)* Esegui una volta sul PC Manutentore:
     `powershell -ExecutionPolicy Bypass -File "installer\download_offline_packages.ps1" -TargetDir "E:\BackOffice_Installer\installer\packages"`
     e copia opzionalmente anche `Antigravity*.exe` in `installer\packages\antigravity\`. L'Installer GUI rileverà automaticamente i pacchetti offline (`Offline pronto`) e userà `winget` solo come fallback.

---

## B. Installazione su ogni PC Beta-Tester (6 passi fisici)

### Passo 1 — Installa Antigravity 2.0
1. Installa **Antigravity 2.0 Standalone** sul PC del beta-tester e fai login con il suo account.
2. In Antigravity apri **Settings -> Preferences -> General** e attiva **Run in background** (serve per l'avvio silenzioso in Tray Icon e il Centro Notifiche).

### Passo 2 — Avvia l'Installer GUI dalla chiavetta
1. Copia la cartella `BackOffice_Installer\` dalla chiavetta sul Desktop (o in `C:\Users\<utente>\BackOffice\`).
2. Fai **doppio clic** su `Installa_BackOffice.cmd`: avvia il server in background (senza `.vbs`) e apre automaticamente la finestra dell'Installer in Microsoft Edge (`--app`) senza finestre di terminale persistenti.

### Passo 3 — Step 1 GUI: Prerequisiti Windows
- Controlla i semafori di **Git**, **Python 3.12**, **Node.js LTS**, **AutoHotkey v2**, **Google Chrome**, **Google Drive for Desktop** e **Antigravity 2.0**.
- Clicca il pulsante unico **Installa Tutti i Prerequisiti Mancanti** (oppure i singoli bottoni **Installa** su ogni voce gialla *"Da configurare"*).
- Apri **Google Drive for Desktop** e fai login con l'account Google del beta-tester (così le cartelle sincronizzate saranno subito pronte per `SYS-007` nella prima chat). Al termine clicca **Aggiorna Stato**: tutti i prerequisiti diventano verdi.

### Passo 4 — Step 2 GUI: Chiave SSH (Deploy Key RO) + Test SSH + Clone Engine + Repo Utente
1. Clicca **Genera & Copia Chiave SSH Engine (RO)**: l'installer genera `~/.ssh/backoffice_engine_readonly_ed25519`, configura `~/.ssh/config` (`Host github-backoffice-engine`, con percorso quotato anche in presenza di spazi nel nome utente) e copia la chiave pubblica negli appunti.
2. Aggiungi la chiave pubblica come **Deploy Key Read-Only** su GitHub (dal tuo account Manutentore, anche dal telefono o cliccando **Apri GitHub Deploy Keys**):
   - URL: `https://github.com/andryxTS/back-office-agents-suite/settings/keys`
   - Clicca **Add deploy key** -> Titolo es. `Beta-Mario` -> incolla la chiave -> **lascia DESELEZIONATO** *"Allow write access"* -> **Add key**.
3. Clicca **Testa Connessione SSH** per verificare subito che GitHub accetti la chiave prima del clone.
4. Inserisci lo **Slug Azienda / Utente** dell'amico (es. `mario`, minuscolo senza spazi).
5. Verifica che *URL Repo Engine* sia `git@github-backoffice-engine:andryxTS/back-office-agents-suite.git` e *Branch Engine* sia `release`, quindi clicca **Clona Engine / Crea Repo Utente & Percorsi** (i log scorrono in tempo reale in modalità asincrona, senza blocchi né errori `Failed to fetch`).

### Passo 5 — Step 3 e Step 4 GUI: Dipendenze & Integrazioni Windows
1. Vai allo **Step 3** e clicca **Installa Dipendenze, Playwright & Modello Memoria** (installa `requirements.txt` con `--prefer-binary`, pre-scarica il modello ONNX della memoria, installa Playwright JS per `ChromeBackOffice :9223` e compila/verifica Computer Use; i log scorrono in diretta).
2. Vai allo **Step 4** e clicca:
   - **Configura Integrazioni Windows** (regole globali, **MCP `chrome-devtools-mcp` su `:9223`**, servizio anteprima documenti `:3016` con verifica online automatica, AHK Dock & Startup, Tray Autostart, Menu Contestuale Win11 / "Invia a").
   - **Attiva Auto-Update Engine (Solo PC Cliente)** (registra il task giornaliero di aggiornamento silente sul branch `release`).

### Passo 6 — Step 5 e Step 6 GUI: Configura Antigravity -> Prima Chat (`SYS-008` + Onboarding)
1. Vai allo **Step 5** (`Configura Antigravity`) e completa la checklist guidata:
   - Login in Antigravity, creazione Progetto sulla cartella `back-office-agents-suite`, aggiunta cartella `back-office-utente-<slug>` (e cartella Google Drive se pronta) in *Settings -> Projects -> Folders*.
   - **Settings**: in **Preferences -> General** attiva **Run in background**, **Keep computer awake** e imposta **Queued messages → Send Immediately**; in **Account** (profilo in basso a sinistra) **Disattiva telemetria**; in **Agent -> Permissions** (**IMPORTANTISSIMO**) attiva la modalità **Turbo** su entrambi (*This Computer / Locale* e *Remote / Remoto*); in **Agent -> Models & Usage** imposta Orchestratore **Neon Low** & Esecutore **Helium Low**; in **Preferences -> Appearance -> Advanced Settings** attiva l'indicatore quota.
   - **MCP & Plugin Google (`5f`–`5h`)**: verifica **MCP `chrome-devtools-mcp`** attivo in **Plugins → Installed → MCP Servers** (Refresh o riavvio Antigravity), attiva in **Plugins → Marketplace** i **plugin ufficiali Google Workspace** (`Gmail`, `Google Calendar`, `Google Drive`, `Google Docs`, `Google Sheets`) con *"Sign in with Google"* e (se usa `@gmail.com`) tieni pronto il telefono per la **Password per le app** (richiede 2FA attiva).
   - Clicca **Esegui Health Check Completo** per verificare `:3016` e gli stati verdi.
2. Vai allo **Step 6**, clicca **Copia Prompt Onboarding Prima Chat**, poi **Apri Antigravity** e incolla il prompt nella prima chat: l'agente eseguirà **`SYS-008`** (`verify_and_complete_setup.py audit/repair`, incluso `chrome-devtools-mcp`) e poi gestirà profilo azienda (`SYS-000`), **Google Drive Mirror (`SYS-007`)**, verifica plugin Google, eventuale **Password per le app Gmail** su `ChromeBackOffice :9223` (via MCP `chrome-devtools-mcp` / Playwright CDP, mai `computer-use`), Email/PEC nel Vault, eventuale Telegram e smoke test finale.
