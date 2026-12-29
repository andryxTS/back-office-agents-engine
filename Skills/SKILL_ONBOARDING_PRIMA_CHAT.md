---
name: onboarding-prima-chat
description: Guida operativa snella per la prima chat di onboarding in Antigravity 2.0 dopo l'esecuzione dell'Installer GUI Windows (Installa_BackOffice.cmd). Copre solo verifica rapida ambiente, profilo aziendale SYS-000, OAuth Google su ChromeBackOffice :9223, Email/PEC nel Vault cifrato, Bot Telegram, QR WhatsApp/Telegram Web e smoke test finale.
---

# Onboarding Prima Chat — Back-Office Agents (Post-Installer GUI)

> [!IMPORTANT]
> **Prerequisito**: questa guida presuppone che l'infrastruttura Windows (Git, Python, Node, AHK v2, repo Engine + Utente, dipendenze, Playwright JS, sidecar `:3016` e integrazioni Windows) sia già stata completata tramite **`Installa_BackOffice.cmd`** (`installer/setup_wizard.ps1`). Per dettagli infrastrutturali avanzati o troubleshooting profondo, consulta [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md).

## Obiettivo della Prima Chat
Accompagnare l'utente in modo conversazionale (tono chiaro, zero gergo tecnico) nella configurazione dei propri **account, identità aziendale e canali**, lasciando tutto pronto e verificato in pochi minuti.

> [!IMPORTANT]
> **REGOLA D'ORO SUL BROWSER DURANTE L'ONBOARDING (ZERO OPERAZIONI MANUALI & NO `computer-use`)**:
> 1. **Agisci tu di default su `ChromeBackOffice :9223`**: NON chiedere mai all'utente di eseguire a mano click, navigazioni, consensi OAuth, selezioni account o apertura di portali/console web. L'utente interviene **SOLO** per inserire password/credenziali, approvare 2FA/Passkey sullo smartphone o scansionare QR Code.
> 2. **Gerarchia tecnica obbligatoria su `ChromeBackOffice :9223`**:
>    - Avvia il profilo dedicato con `python tools/chrome_backoffice.py start` (usa `show` solo quando serve login/2FA/QR dell'utente).
>    - **SPA pesanti (Google Cloud Console, Cloudflare Dash)**: **NON** eseguire cicli manuali di decine di `navigate_page` / `evaluate_script` via MCP (il timeout default `10s` di `navigate_page` esplode su Angular/React SPA). Usa **sempre** gli script deterministici Playwright CDP `tools/gcp_oauth_bootstrap.cjs` e `infra/cloudflare_mail_bridge/provision_worker.py --cdp-auth --subdomain <nome>`. Se devi comunque usare `navigate_page` su SPA pesanti, passa **sempre** `timeout: 30000`.
>    - **Priorità 1 — MCP nativo `chrome-devtools-mcp`** (già configurato su `--browserUrl=http://127.0.0.1:9223` in `~/.gemini/config/mcp_config.json`): usa `list_pages`, `navigate_page`, `take_snapshot`, `click`, `fill` per pagine leggere/ispezioni rapide.
>    - **Priorità 2 (Fallback se l'MCP non è ancora carico nella sessione) — Playwright CDP**: script Node rapido in `scratch/` con `chromium.connectOverCDP("http://127.0.0.1:9223")`.
> 3. **VIETATO `computer-use` (`cu_*`)** per interagire con `ChromeBackOffice` (lento, invasivo, ruba focus) e **VIETATO** il browser harness `TypeName: "browser"`.
> 4. **Checklist di Avanzamento Obbligatoria**: mantieni sempre visibile in 3-4 righe lo stato dei blocchi (`[x]`/`[ ]`: Ambiente, Profilo Aziendale, Cartelle/Drive, Google/Email, Extra, Verifica Finale) così da **non dimenticare mai** uno step iniziato a metà (es. `G:\` Google Drive Mirror).
> 5. **Avvio Anteprima Documenti (`:3016`)**: se `:3016` risulta offline, usa **sempre** `Start-ScheduledTask -TaskName "AntigravityWordServer"` (fallback `pythonw.exe "docx_preview_sidecar\launch_hidden.pyw"`), **MAI** `schtasks /run` (fallisce su alcuni Windows 10/11).

---

## Step 1 — Verifica Rapida & Auto-Riparazione Ambiente (`SYS-008`)
Esegui prima l'audit completo di [`SYS-008`](../Procedure/_sistema/SYS-008-completamento-installazione-pc/PROCEDURA.md) (funziona anche se qualche step dell'Installer GUI non è andato a buon fine):
```powershell
python "Procedure/_sistema/SYS-008-completamento-installazione-pc/verify_and_complete_setup.py" audit --json
```
- Se `missing_steps` non è vuoto, completa automaticamente i pezzi mancanti con:
  ```powershell
  python "Procedure/_sistema/SYS-008-completamento-installazione-pc/verify_and_complete_setup.py" repair --json
  ```
  (aggiungendo `--slug <slug>` se manca il repo utente) e riesegui `audit --json`.
- **Verifica MCP `chrome-devtools-mcp`**: controlla che `windows.chrome_devtools_mcp` sia `true`. Se è appena stato aggiunto da `repair --json`, ricorda all'utente di cliccare **Refresh** in **Plugins → Installed → MCP Servers** (o riavviare Antigravity) per attivare i tool MCP; nella chat corrente usa intanto il fallback Playwright CDP `:9223` senza bloccarti.
- Conferma all'utente in 1 riga che l'ambiente è pronto e chiedi da quale blocco vuole partire (o procedi in ordine).

---

## Step 2 — Profilo Aziendale (`SYS-000`)
Leggi [`Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md`](../Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md) e raccogli i dati minimi in modo conversazionale (puoi anche importarli da una visura/fattura PDF allegata dall'utente):
- Ragione sociale, forma giuridica, P.IVA, Codice Fiscale, Codice SDI, sede legale, rappresentante legale.
- IBAN principale (opzionale) e cartelle di lavoro locali (`work://`, eventuali cartelle condivise).
- Salva con `tools/quickboot_manager.py` (valida automaticamente P.IVA/CF/IBAN e genera `profilo_azienda.json` + `PROFILO_AZIENDA.md`).

---

## Step 3 — Google Drive Mirror & Cartelle di Lavoro (`SYS-007`) [OBBLIGATORIO]
La sincronizzazione locale tramite **Google Drive for Desktop** è fondamentale per lavorare sui documenti aziendali a 0ms senza upload manuali:
1. Verifica che l'utente abbia effettuato l'accesso a **Google Drive for Desktop** sul PC (installato nello Step 1 dell'Installer GUI).
2. Leggi [`Procedure/_sistema/SYS-007-setup-drive-mirror/PROCEDURA.md`](../Procedure/_sistema/SYS-007-setup-drive-mirror/PROCEDURA.md) ed esegui la scoperta automatica:
   ```powershell
   python tools/drive_mirror_setup.py discover
   ```
3. Registra le cartelle di lavoro sincronizzate (`work_sources[]` in modalità `native_drive`) tramite `drive_mirror_setup.py add-source`. *(Se `G:\Il mio Drive` o un'altra cartella Drive è già presente nel workspace del progetto, segnalalo chiaramente all'utente spiegando che la vedi già nel progetto e va solo registrata nel profilo locale con `add-source`.)*

---

## Step 4 — Account Google (Plugin Ufficiali + Progetto GCP "In Produzione" OBBLIGATORIO)
> **Regola Invariante**: per qualsiasi login/portale Google è **vietato** il browser interno harness (`TypeName: "browser"`) ed è **vietato `computer-use` (`cu_*`)** sul browser. Usa sempre **`ChromeBackOffice`** (`:9223`) tramite `tools/chrome_backoffice.py show` (fa auto-start se chiuso) controllandolo con **MCP `chrome-devtools-mcp` (Priorità 1)** o **Playwright CDP `:9223` (Priorità 2)**.

1. **Plugin Ufficiali Google Workspace (Chat & Antigravity Remote)**:
   - Verifica quali plugin ufficiali Google Workspace (`gmail`, `gcalendar`, `gdrive`, `gdocs`, `gsheets`) sono già installati/attivi. Per quelli mancanti, usa `search_marketplace` e mostra direttamente in chat le `<plugin-card>` (oppure guida l'utente in **Plugins → Marketplace** di Antigravity) così può attivarli con 1 clic e collegare il proprio account con *"Sign in with Google"*.
2. **Progetto Google Cloud (GCP "In Produzione") — OBBLIGATORIO per Anteprime GDocs/GSheets (`:3016`) & Sensore Calendario Watcher**:
   - **Controllo preliminare**: leggi `checks.google_oauth.gcp_oauth_complete` dall'output `audit --json` di `SYS-008`. Se è già `true` (completato allo Step `5g-ter` dell'Installer GUI), **salta subito** questo blocco!
   - **Percorso rapido 1-step (RACCOMANDATO — ~90s invece di 15+ min)**: lancia lo script deterministico Playwright CDP su `ChromeBackOffice :9223`:
     ```powershell
     node tools/gcp_oauth_bootstrap.cjs --project-name "Back-Office Agents" --run-oauth --json
     ```
     - Se restituisce `"needs_user_action": "google_login"`, chiedi all'utente di accedere a Google nella finestra `ChromeBackOffice` appena mostrata, poi rilancia lo stesso comando.
     - Lo script crea/riusa il progetto GCP, abilita le 5 API (Docs, Sheets, Drive, Slides, Calendar), pubblica l'app **"In produzione"** (token permanenti a vita), salva `client_secret.json` direttamente in `%APPDATA%\backoffice\oauth\client_secret.json` (zero dipendenza dalla cartella `Downloads`) e lancia `auth_gdocs.py` + `auth_gcalendar.py`.
   - **Fallback manuale guidato** (solo se cambia la UI di Google Cloud Console): segui [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md), Fase 2 (usando `timeout: 30000` su `navigate_page`).
3. **Per l'Email Watcher a 0 token su `@gmail.com`**: prosegui allo **Step 5** (App Password IMAP, senza scadenza).

---

## Step 5 — Email, PEC & Email Watcher a 0 Token (IMAP/SMTP nel Vault Cifrato)
L'Email Watcher a 0 token (`tools/watcher/sensors/email_sensor.py`) monitora in sola lettura tutte le caselle censite via IMAP in `profilo_azienda.json` + Vault cifrato (`config/secrets.enc`, chiave `config/secrets.key` gitignored).

### A) Caselle Aziendali & PEC (Netsons, Aruba, Register, cPanel, Microsoft 365, PEC)
1. Raccogli indirizzo, server IMAP/SMTP, porte e password/app-password.
2. Comandi rapidi inline *(non serve aprire `SKILL_INSTALLAZIONE_BACKOFFICE.md`)*:
   ```powershell
   # Solo se config/secrets.key non esiste ancora:
   python tools/credentials_manager.py init --generate-key --portable
   # Registra account in profilo_azienda.json:
   python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py add-email-account --alias <alias> --email <email> --imap-host <host> --imap-port 993 --imap-ssl true --smtp-host <host> --smtp-port 465 --smtp-ssl true --tipo <standard|pec>
   # Salva password nel Vault cifrato:
   python tools/credentials_manager.py set --section env --name EMAIL_PASS_<ALIAS_UPPER> --value "<pass>" --sync-cache
   ```
3. Verifica la connessione in **sola lettura** con `python email_tool.py doctor <alias> --transport direct`.

### B) Caselle `@gmail.com` per Email Watcher a 0 Token (App Password IMAP — Zero-GCP, Zero Scadenza)
> **Nota importante**: la password normale dell'account Gmail **non funziona** per l'accesso IMAP/SMTP; serve obbligatoriamente una **Password per le app** a 16 caratteri (richiede la **Verifica in 2 passaggi** attiva sull'account Google).

0. **Controllo preliminare (già fatta in Step 5h dell'Installer?)**: esegui prima `python email_tool.py doctor gmail_principale --transport direct`. Se risulta già configurata e connessa (salvata dall'utente nel form dello Step 5h dell'Installer GUI), **salta subito** il resto di questo blocco!
1. **Tempismo anti-attrito**: se manca, esegui questo passaggio **subito dopo** il primo login Google del cliente su `ChromeBackOffice :9223` (entro 5–10 minuti, mentre il cliente è già davanti allo schermo col telefono per l'eventuale conferma 2FA).
2. **Creazione App Password su `ChromeBackOffice :9223`** (via `chrome-devtools-mcp` o fallback Playwright CDP `connectOverCDP("http://127.0.0.1:9223")`):
   - Apri direttamente `https://myaccount.google.com/apppasswords` (se ci sono più account Google nel browser, verifica dall'icona profilo in alto a destra di essere sull'account giusto — su `ChromeBackOffice` c'è solo quello di lavoro). Se Google chiede conferma password/2FA, fermati e lascia completare solo quella al cliente nella finestra visibile.
   - **Solo se Google mostra *"L'impostazione che stai cercando non è disponibile per il tuo account"***: significa che la **Verifica in 2 passaggi (2FA)** non è ancora attiva. Apri `https://myaccount.google.com/signinoptions/two-step-verification`, guida il cliente ad attivarla in 1 minuto col telefono, poi torna su `https://myaccount.google.com/apppasswords`.
   - Digita `BackOffice IMAP` nel campo nome app, clicca `Crea`/`Create`, leggi la password a 16 caratteri dal modale (rimuovendo gli spazi, **senza mai stamparla in chat**) e clicca `Fine`/`Done`.
3. **Registrazione & Collaudo**:
   ```powershell
   python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py add-email-account `
     --alias gmail_principale --email "<utente>@gmail.com" `
     --imap-host imap.gmail.com --imap-port 993 --imap-ssl true `
     --smtp-host smtp.gmail.com --smtp-port 465 --smtp-ssl true `
     --tipo standard --provider gmail
   python tools/credentials_manager.py set --section env --name EMAIL_PASS_GMAIL_PRINCIPALE --value "<16char>" --sync-cache
   python email_tool.py doctor gmail_principale --transport direct
   ```
   *(Gmail espone i flag RFC `\Drafts` e `\Sent`, quindi `email_tool.py` rileva automaticamente `[Gmail]/Bozze` e `[Gmail]/Posta inviata`.)*
4. **Fallback se il titolare non è presente o non ha 2FA attiva**: attiva intanto il **plugin ufficiale `gmail`** (Step 4) per lavorare in chat e rimanda la App Password del Watcher a quando ha 30 secondi col telefono in mano.

---

## Step 6 — Bot Telegram & Staffetta Remota (4 Automazioni) (Opzionale)
> [!IMPORTANT]
> **DIVIETO DI CHIUSURA PREMATURA**: NON marcare `[x] Bot Telegram` come verde/completato se: (1) `config/telegram_users.json` ha **0 ID autorizzati** (`allowed_ids` vuoto — il bot ignorerebbe ogni messaggio!), oppure (2) non sono ancora state create le **4 Automazioni della Staffetta**. Segna `[x]` solo quando **sia** almeno 1 ID utente è in whitelist (sincronizzato su GitHub) **sia** le 4 Automazioni sono state create e l'account è stato connesso dal pulsante in alto nella schermata Automations (oppure indica esplicitamente cosa resta pendente).

Se l'utente vuole usare il Back-Office anche da smartphone (e ricevere avvisi/risposte a PC spento):
1. **Controllo preliminare Vault**: esegui `python tools/telegram_inbox.py verify-bot --json` (legge automaticamente `TELEGRAM_BOT_TOKEN` anche dal Vault salvato allo Step 5j dell'Installer GUI). Se il bot risulta già verificato, **salta** la creazione su `@BotFather`.
2. **Whitelist utente [OBBLIGATORIO — altrimenti il bot ignora i messaggi]**: controlla `python tools/telegram_users_manager.py status --json`. Se `allowed_ids` è vuoto, fai premere **Avvia** (`/start`) all'utente nella chat del bot e poi esegui:
   ```powershell
   python tools/telegram_users_manager.py auto-add-from-bot --json
   ```
   *(Fallback manuale se l'utente conosce il proprio ID: `python tools/telegram_users_manager.py add-user --nome "<Nome>" --id <ID_NUMERICO> --role titolare --json`.)* Se il repo utente ha già `origin` su GitHub, sincronizza subito con `python tools/user_repo_git.py sync`.
2-bis. **Ponte Cloud & Presence Lease (`MAIL_BRIDGE_URL` + `MAIL_BRIDGE_TOKEN` + Durable Object SQLite `BRIDGE_STATE_DO`) [OBBLIGATORIO con Telegram Remoto]**:
   - Verifica prima con un test live reale (NON basta controllare solo che le chiavi esistano nel Vault) se il Ponte è già attivo allo Step `5k` dell'Installer GUI **e** se lo storage stato (`BRIDGE_STATE_DO` o legacy `BRIDGE_STATE_KV`) è effettivamente collegato:
     ```powershell
     python -c "import email_tool, json; r=email_tool.bridge_presence_heartbeat(owner='local_pc', timeout=8); print(json.dumps({'ok': bool(r.get('ok')), 'kv_configured': bool(r.get('kv_configured')), 'storage_backend': r.get('storage_backend'), 'error': r.get('error')}))"
     ```
     Il controllo è **VERDE SOLO** se restituisce sia `"ok": true` **sia** `"kv_configured": true`.
   - Se manca oppure `ok: false` / `kv_configured: false` (es. Worker senza binding `BRIDGE_STATE_DO`/`BRIDGE_STATE_KV` o token non valido), **prima** di eseguire il push GitHub (Step 8), assicurati che il cliente abbia creato/loggato l'account **Cloudflare gratuito** in `ChromeBackOffice :9223` (`https://dash.cloudflare.com/sign-up` → **Continue with Google**), poi esegui **un solo comando deterministico** (streaming OAuth + attivazione sottodominio `*.workers.dev` + Durable Object SQLite `BridgeStateDO` + deploy + Vault):
     ```powershell
     python infra/cloudflare_mail_bridge/provision_worker.py --slug <slug> --subdomain <subdominio> --cdp-auth --logout-after
     ```
     *(Se il Worker segnala email non verificata, fai cliccare il link di conferma arrivato in Gmail. Aggiungi opzionalmente `--allowed-hosts "imap.gmail.com,smtp.gmail.com,*.aruba.it,*.pec.it"`.)*
     Ripeti poi la verifica `bridge_presence_heartbeat` fino a ottenere `ok: true` e `kv_configured: true`.
   - **Sincronizzazione Vault su GitHub**: se il repository utente ha già `origin` su GitHub (`git -C "<USER_ROOT>" remote get-url origin`) ed era già stato pushato prima di questo step, esegui subito `python tools/user_repo_git.py sync` così `config/secrets.enc` aggiornato arriva subito anche alla VM remota.
     *(Senza `MAIL_BRIDGE_URL` + `MAIL_BRIDGE_TOKEN` + storage stato `BRIDGE_STATE_DO` nel Vault condiviso, il PC acceso non può inviare il Presence Heartbeat e la VM remota invierebbe notifiche duplicate su Telegram anche mentre l'utente è al PC.)*
3. **Prerequisito Obbligatorio PRIMA del Remoto — Backup GitHub del repo utente (Step 8)**:
   - Completa **prima** lo **Step 8** (creazione repo privato GitHub `back-office-utente-<slug>`, Deploy Key RW e primo `git push` inclusi `config/secrets.enc` e `config/telegram_users.json`), e verifica Cloudflare KV. Senza il repo utente già su GitHub non è possibile creare il progetto remoto.
4. **Connessione Remota, Progetto `Back-Office Remoto` & Setup Script (`https://antigravity.google.com/`)**:
   - Apri **`https://antigravity.google.com/`** con l'account Google del cliente *(richiede Google AI Pro / Ultra)* oppure usa l'app desktop (**New Project → Remote**).
   - Nella barra laterale sinistra clicca **`+`** accanto a **Projects**, poi collega **2 risorse obbligatorie**:
     - **`+ Add Resource → GitHub`**: alla prima volta clicca **Connect / Authorize GitHub** accedendo con l'**account GitHub del cliente** (Step 8 / Step 6.1 dell'Installer), poi seleziona **solo** `<utente>/back-office-utente-<slug>` *(il picker mostra solo i repo dell'account cliente; il `Setup script` qui sotto clona automaticamente l'Engine pubblico `andryxTS/back-office-agents-engine` in 2–3 secondi)*.
     - **`+ Add Resource → Google Drive` (Facoltativo — solo singole cartelle)**: il picker Google consente di scegliere solo singole cartelle (non l'intero *Il mio Drive*); utile per pinnare 1–2 cartelle di lavoro dedicate. L'accesso completo a **tutto Google Drive** (lettura e scrittura) è garantito dal **plugin ufficiale `Google Drive`** nel Marketplace.
   - Clicca **Next**, assegna **obbligatoriamente e testualmente** il nome **`Back-Office Remoto`** *(rispetta maiuscole, trattino e spazio)* e clicca **Create**.
   - In **Plugins → Installed / Marketplace** verifica che siano installati e connessi (*Signed in with Google*) i **5 plugin ufficiali Google Workspace** (**Gmail**, **Google Calendar**, **Google Drive**, **Google Docs**, **Google Sheets**): in remoto Gmail opera nativamente via plugin OAuth, mentre i plugin locali della suite (`backoffice-suite`, `computer-use`, ecc.) esistono solo su desktop Windows.
   - Verifica in **Settings → Agent → Permissions** (voce *Remote*) che sia attivo **Always proceed (Turbo)**.
   - **OBBLIGATORIO — Allowlist Rete (`Read URLs`)**: nella stessa schermata **Settings → Permissions → Remote → Network access rules → Read URLs → Add (`Allow`)** aggiungi i **5 domini base** (`api.telegram.org`, `github.com`, `googleapis.com`, `pypi.org`, `pythonhosted.org`) **+ l'hostname esatto del Worker Cloudflare** (`mail-bridge-<slug>.<subdominio>.workers.dev`, **non** il generico `workers.dev` perché nei run unattended i sottodomini a 2 livelli vanno autorizzati esplicitamente).
   - **Modelli Orchestratore su Remote (`Models & Usage`)**: su `https://antigravity.google.com/` apri **Settings → Models & Usage → Orchestrator Settings** e imposta **Orchestratore → `Neon Medium`** ed **Esecutore → `Helium Medium`** (stessa scelta di Antigravity locale).
   - Infine apri **Settings → Projects → Back-Office Remoto → Environment → Setup script**, incolla lo script di boot automatico (clona l'Engine pubblico se assente, sblocca il Vault con `BACKOFFICE_SECRETS_KEY` e installa `pymupdf`/`openpyxl`/`python-docx`) e clicca **Save**:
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
     fi
     python3 -m pip install --user --break-system-packages -q pymupdf openpyxl python-docx >> "$LOG" 2>&1 || true
     ```
5. **Creazione delle 4 Automazioni della Staffetta del Listener Telegram (`08:00 / 12:00 / 16:00 / 20:00 → 22:58`, Opzione C — OBBLIGATORIO perché il bot risponda)**:
   - *(Controllo preliminare: se le 4 Automazioni sono già state create allo Step `6.7` dell'Installer GUI, verifica solo che risultino attive su `Remote` / `Back-Office Remoto` / `Flash` senza duplicarle.)*
   - **SPECIFICAZIONE IMPORTANTISSIMA**: tutte e 4 le automazioni vanno impostate su **`Remote`** (MAI in locale / *This Computer*), agganciate al progetto remoto **`Back-Office Remoto`** e con modello **`Flash`**.
   - Crea le **4 automazioni giornaliere** alle **`08:00`**, **`12:00`**, **`16:00`** e **`20:00`** (fuso `Europe/Rome`).
   - Leggi [`SKILL_TELEGRAM_BRIDGE.md`](./SKILL_TELEGRAM_BRIDGE.md) (Sez. 2.5) e **fornisci direttamente in chat il Template Prompt Ufficiale pronto da copiare** (in blocco da 4 backtick) da inserire nelle 4 automazioni (o per generarle tramite prompt in *Automations*).
   - **OBBLIGATORIO — Connetti l'account nella schermata Automations**: subito dopo aver creato le 4 automazioni, fai cliccare all'installatore/utente l'apposito pulsante in alto nella stessa schermata **Automations** per connettere l'account (installa le credenziali necessarie affinché le automazioni possano partire in autonomia da remoto).

---

## Step 7 — WhatsApp Web & Telegram Web (Opzionale)
Se l'utente desidera leggere chat, trascrivere vocali o preparare bozze sicure su WhatsApp/Telegram:
0. **Controllo preliminare (già configurati allo Step 5i?)**: prima di dire all'utente che WhatsApp Web o Telegram Web sono da configurare, verifica silenziosamente se le sessioni risultano già autenticate su **`ChromeBackOffice :9223`** (es. con `whatsapp_tool.py status` / `telegram_web_tool.py status` o ispezionando le tab su `:9223`). Se risultano già connessi, confermalo subito senza chiedere una nuova scansione QR!
1. Solo se non sono ancora autenticati, apri la sessione isolata **`ChromeBackOffice`** (`python tools/chrome_backoffice.py show`) su WhatsApp Web / Telegram Web per la scansione QR (una tantum).
2. Verifica il funzionamento in sola lettura secondo [`SKILL_WHATSAPP_COWORKING.md`](./SKILL_WHATSAPP_COWORKING.md) / [`SKILL_TELEGRAM_WEB_COWORKING.md`](./SKILL_TELEGRAM_WEB_COWORKING.md).

---

## Step 8 — Backup Cloud GitHub Privato & Auto-Sync [OBBLIGATORIO — Prerequisito Antigravity Remote / Telegram]
> [!WARNING]
> **Anti-Bot GitHub (INTERVENTO MANUALE NEL BROWSER ABITUALE)**: **NON** automatizzare login, signup, verifica email o creazione repository su `github.com` tramite `chrome-devtools-mcp` o Playwright CDP. GitHub attiva blocchi anti-bot / verifiche account sui browser automatizzati. Fai completare login e creazione repo direttamente all'utente/manutentore nel suo **browser abituale**.

0. **Controllo preliminare (già configurato allo Step 6 dell'Installer GUI?)**: verifica prima `git -C "<USER_ROOT>" remote get-url origin` e la presenza dello Scheduled Task `AntigravityUserGitAutoSync`. Se entrambi risultano già attivi e configurati, **salta subito** lo Step 8 e procedi direttamente allo Step 6!
L'Installer GUI crea il repository utente `back-office-utente-<slug>` in locale (`git init`). Se non è ancora stato collegato allo Step 6 dell'Installer:
1. Chiedi all'utente/manutentore di aprire nel proprio browser abituale **`https://github.com/login`** (*"Continue with Google"* o credenziali esistenti; mai fare guessing su `/signup`) e creare il repository **privato** `<utente>/back-office-utente-<slug>`.
2. L'agente esegue in autonomia la parte locale — genera la Deploy Key RW isolata e aggiorna il remote `origin`:
   ```powershell
   python tools/setup_backoffice_env.py setup-ssh-key --slug <slug> --repo-ssh <owner>/<repo> --json
   ```
   Aggiungi la chiave pubblica restituita in *Settings -> Deploy keys* del repo utente spuntando **Allow write access**.
3. Attiva lo Scheduled Task silenzioso di backup ogni 3 ore:
   ```powershell
   python tools/setup_backoffice_env.py install-autosync --json
   ```
4. **Accesso Remoto / Mobile Antigravity (`SYS-002`)**: se l'utente desidera usare Antigravity anche da remoto/smartphone, attiva *Remote Control* nelle impostazioni di Antigravity e segui [`Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/PROCEDURA.md`](../Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/PROCEDURA.md) per sincronizzare le regole.

---

## Step 9 — Moduli Opzionali & Extra (Opzionale)
- **Plugin Opzionali** (`disabled: true` di default): se utili all'utente, guidalo ad abilitare in **Plugins → Installed** di Antigravity **`preventivi-auto`** (risposte automatiche a preventivi), **`scadenze-ordini`** (riconciliazione fatture/banca) o **`video-studio`**.
- **Cloudflare Mail Bridge**: già coperto allo Step `5k` dell'Installer GUI e allo Step 6 quando si attiva Telegram Remoto (`provision_worker.py`, predefinito su Durable Object SQLite `BridgeStateDO`); in assenza di Telegram Remoto serve solo se si vuole accedere a caselle IMAP/SMTP da VM remota.

---

## Step 10 — Smoke Test Finale Live
Prima di chiudere l'onboarding, esegui 3 verifiche rapide:
1. **Anteprima Documenti**: apri un documento di prova (o il profilo aziendale) nella Finestra di anteprima in Antigravity (`sidecar://backoffice-suite/docx_preview/`).
2. **Memoria Operativa**: testa `python tools/memory_manager.py recall --prompt "profilo azienda"`.
3. **Bozza Email Sicura (Safe Drafts)**: se configurata la posta, crea una bozza di prova (senza mai inviarla) per mostrare il flusso di supervisione umana.
4. **Bot Telegram & Ponte Cloud (se Telegram attivo)**: conferma che `python tools/telegram_users_manager.py status --json` mostri **almeno 1 ID in `allowed_ids`**, che `bridge_presence_heartbeat(owner='local_pc')` restituisca `ok: true` e `kv_configured: true`, e che `config/secrets.enc` e `config/telegram_users.json` risultino sincronizzati sul repo GitHub utente.

Concludi con un riepilogo semplice dei canali attivi e suggerisci di aprire una **nuova chat (`+ New Conversation`)** per iniziare il lavoro quotidiano.
