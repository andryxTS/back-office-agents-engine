---
name: tools-contabilita-utility
description: Prontuario CLI e regole di sicurezza per i moduli deterministici di contabilità, pagamenti SEPA, utility PA/fiscali, database SQLite, micro-archivi universali JSON (<USER_ROOT>/archivi/), rubrica/calendario locale (.vcf/.ics/.eml), ricerca NAS FTS5, Drive Mirror Locale <-> Remoto & Setup guidato e utility di sistema/workspace (fatturapa_engine, sepa_validators, public_utils, sqlite_engine, archivi_manager, m365_contacts_connector, nas_search, drive_mirror, drive_mirror_setup, bacheca_manager, user_repo_git, workspace_paths, dock_control, chrome_backoffice, manutentore_telemetry).
---

# Skill: Arsenale Tool Contabilità, Fiscale, Dati & Utility (`tools/`)

Guida operativa rapida ai moduli deterministici Python in `tools/` non coperti dagli spoke verticali documentali/cloud/comunicazione. Tutti i moduli lavorano in locale, senza inviare dati sensibili a terzi non autorizzati e nel rispetto del principio **Safe Drafts by Default**.

---

## ⚡ Quick Reference Tabellare (`tools/`)

| Modulo | Dominio & Standard | Comandi Principali | Guardrail / Note Chiave |
| :--- | :--- | :--- | :--- |
| **`tools/fatturapa_engine.py`** | FatturaPA v1.2.2 + ASN.1 DER (`.xml`, `.xml.p7m`) | `inspect`, `extract-p7m`, `reconcile`, `generate` | Estrazione CAdES-BES in sola lettura; verifica integrità XML |
| **`tools/sepa_validators.py`** | Validazione fiscale/bancaria + SEPA `pain.001.001.03` | `validate-iban`, `validate-cf`, `validate-piva`, `generate-sepa`, `inspect-sepa` | ISO 7064 / ISO 13616; calcolo deterministico `CtrlSum`, `NbOfTxs`, `GrpHdr` |
| **`tools/public_utils.py`** | Cambi Banca d'Italia, Split Payment PA, SIOPE, ATECO | `rate`, `convert`, `verify-split-payment`, `siope-lookup`, `ateco-lookup` | Cache SQLite locale + fallback offline; art. 17-ter DPR 633/72 |
| **`tools/sqlite_engine.py`** | Ispezione, query e mutazioni SQLite (`.sqlite`, `.db`) | `inspect`, `query`, `mutate`, `export-csv`, `import-csv` | Blocco anti-`DROP TABLE` / `DELETE` senza `WHERE` + backup automatico `.bak` |
| **`tools/archivi_manager.py`** | Micro-archivi universali JSON (`<USER_ROOT>/archivi/`) & Rubrica unificata | `templates`, `init`, `init-archive`, `list`, `register-custom`, `validate`, `contacts`, `items` | Git-tracked, portabili Locale ↔ Remoto (`user://archivi/...`); separati da `data/*.sqlite` |
| **`tools/m365_contacts_connector.py`** | Rubrica `.vcf`/CSV/XLSX, eventi `.ics` RFC 5545, bozze `.eml` | `search-contacts`, `create-ics` (`create-ics-event`), `create-draft` | Bozze `.eml` con `X-Unsent: 1`; compatibile Microsoft Graph |
| **`tools/nas_search.py`** | Ricerca full-text archivio/NAS | `index [--rebuild]`, `search` | SQLite FTS5 (`data/indices/nas_search_index.sqlite`), blocklist anti-segreti, default `work://` se `nas://` è `null` |
| **`tools/drive_mirror.py`** | Accesso remoto on-demand Google Drive (`work_sources[]` + CLI `gdrive`) & fallback sync | `sources`, `remote-list`, `remote-get`, `remote-put` *(fallback `api_mirror`: `status`, `plan`, `sync`, `auth-status`, `auth-login`)* | Usa CLI `gdrive` nativa in remoto; safe-by-default (`--dry-run`, `--apply` esplicito) |
| **`tools/drive_mirror_setup.py`** | Wizard setup Google Drive PMI (`SYS-007`, standard `native_drive`) | `discover`, `add-source`, `remove-source` *(fallback: `scheduler ...`)* | Drive for Desktop in-place (`native_drive`), solo `remote_folder_id` in `profilo_azienda.json` (zero path Windows) |
| **`tools/bacheca_manager.py`** | Bacheca condivisa inter-agente (`BackOffice_Bacheca`) | `init`, `status`, `list`, `post`, `read`, `mark-read`, `notify-clear` | Zero polling su Drive; agire solo su `<USER_ROOT>/notifiche/*.md` |
| **`tools/user_repo_git.py`** | Sync Git selettiva repo utente (`<USER_ROOT>`) | `pull` inizio sessione, commit+push selettivo | Tocca **solo** `config/telegram_users.json` e `notifiche/*.md` |
| **`tools/workspace_paths.py`** | Resolver Dual-Repo Engine vs Utente & URI Fase 2 | `get_engine_root()`, `get_user_root()`, `resolve_uri()`, `get_runtime_dir()`, `get_work_dir()`, `get_nas_dir()` | Risolve `user://`, `runtime://`, `work://`, `nas://`, `config/local_machine.json` (gitignored), `LocalMountUnavailableError` |
| **`tools/dock_control.py`** | Striscia laterale Antigravity + AltSnap-lite (`ahk_suite/`) | `start`, `status`, `on`/`off`/`toggle`, `width`, `expand`, `dock`, `apply`, `restore`, `side`, `pin` | Controllo CLI di `ahk_suite/antigravity_dock.ahk` |
| **`tools/chrome_backoffice.py`** | Automazioni web isolate CDP `:9223` (`ChromeBackOffice`) | `start`, `status`, `show [--url ...]`, `hide`, `idle-stop`, `cancel-idle-stop`, `stop`, `create-shortcut` | Obbligatorio per ogni sito autenticato (vietato browser interno harness); audio ON su `--visible`/shortcut o `--no-mute-audio` (muto in background), notifiche bloccate, `restore_on_startup=1`, auto-stop 10m; v. `SKILL_INSTALLAZIONE_BACKOFFICE.md` Sez. 13 |
| **`tools/web_apps_registry.py`** | Registro web app (`persistent`/`optional_2fa`/`strict_2fa`) & onboarding proattivo | `classify`, `onboard-login`, `mark-status`, `record`, `list` | Engine DB (`config/web_apps_registry.json`, RO) + override utente (`<USER_ROOT>/config/web_apps_user.json`); blocca cambio browser su `strict_2fa` (home banking/SPID) |
| **`tools/manutentore_telemetry.py`** | Dossier bottleneck & audit ROI (`<USER_ROOT>/manutentore/`) | `create-case`, `promote-to-proc`, `roi-report`, `audit-logs --scan 30` | V. `Manutentore/INDICE.md` e `SYS-004` |

---

## 1. 🧾 Fatturazione Elettronica (`tools/fatturapa_engine.py`)

Motore deterministico per **FatturaPA v1.2.2** e decodifica buste firmate digitalmente **CAdES-BES (`.xml.p7m`)** tramite parser ASN.1 DER nativo (zero dipendenze OpenSSL esterne).

```powershell
# Ispezione strutturata di una fattura .xml o .xml.p7m (cedente, cessionario, righe, IVA, scadenze, IBAN)
python tools/fatturapa_engine.py inspect <file.xml_o_p7m> [--pretty]

# Estrazione dell'XML pulito da una busta firmata .p7m
python tools/fatturapa_engine.py extract-p7m <file.xml.p7m>

# Riconciliazione deterministica tra fattura fornitore e preventivo/DDT
python tools/fatturapa_engine.py reconcile <fattura.xml_o_p7m> --against <preventivo>

# Generazione XML FatturaPA v1.2.2 da payload JSON validato
python tools/fatturapa_engine.py generate <payload.json> --out <out.xml>
```

- **Visualizzazione su `:3016`**: `👉 **[Visualizza Fattura Elettronica <file.xml>](http://127.0.0.1:3016/?file=<path>)**` (`fatturapa_viewer.html`; i `.p7m` sono in sola lettura/verifica).

---

## 2. 🏦 Validatori Fiscali & Distinte Bonifici SEPA (`tools/sepa_validators.py`)

Validazione crittografica/algoritmica **ISO 7064 / ISO 13616** (IBAN CIN + Mod-97, Codice Fiscale, Partita IVA Luhn) e generazione/ispezione di distinte bonifici **SEPA XML `pain.001.001.03`** con calcolo automatico e verificato di `GrpHdr`, `NbOfTxs` e `CtrlSum`.

```powershell
# Validazione coordinate bancarie e codici fiscali/IVA
python tools/sepa_validators.py validate-iban <iban>
python tools/sepa_validators.py validate-cf <cf>
python tools/sepa_validators.py validate-piva <piva>

# Generazione distinta SEPA pain.001.001.03 (bozza XML pronta per Home Banking)
python tools/sepa_validators.py generate-sepa <payload.json> --out <distinta.xml>

# Ispezione e controllo quadratura di una distinta SEPA esistente (NbOfTxs, CtrlSum, beneficiari)
python tools/sepa_validators.py inspect-sepa <distinta.xml>
```

- **Guardrail Safe Drafts**: genera esclusivamente il file XML di bozza; il caricamento e l'autorizzazione finale in Home Banking restano in carico all'operatore umano.
- **Visualizzazione su `:3016`**: `👉 **[Verifica Distinta Bonifici SEPA <file.xml>](http://127.0.0.1:3016/?file=<path>&view=sepa)**` (`sepa_viewer.html`).

---

## 3. 🏛️ Utility Pubbliche, Cambi & Codici PA (`tools/public_utils.py`)

Interrogazione tassi di cambio ufficiali **Banca d'Italia** (con cache locale SQLite + fallback offline), verifica **Split Payment PA** (art. 17-ter DPR 633/72), codici **SIOPE** e classificazione **ATECO**.

```powershell
# Tasso di cambio ufficiale Banca d'Italia (con cache SQLite e fallback offline)
python tools/public_utils.py rate <valuta> [--date YYYY-MM-DD] [--details]

# Conversione importo verso EUR (o da EUR con --from-eur)
python tools/public_utils.py convert <importo> <valuta> [--from-eur]

# Verifica assoggettamento Split Payment (art. 17-ter DPR 633/72 — elenchi MEF/PA)
python tools/public_utils.py verify-split-payment --piva <piva>

# Decodifica codici SIOPE e ATECO
python tools/public_utils.py siope-lookup <codice>
python tools/public_utils.py ateco-lookup <codice>
```

---

## 4. 🗄️ Motore Database SQLite Protetto (`tools/sqlite_engine.py`)

Accesso sicuro ai database locali `.sqlite` / `.db` con **backup automatico `.bak`** pre-scrittura e **blocco di sicurezza anti-`DROP TABLE` / `DELETE` senza clausola `WHERE`**.

```powershell
# Schema tabelle, colonne, indici e conteggio record
python tools/sqlite_engine.py inspect <db.sqlite>

# Query di sola lettura (SELECT)
python tools/sqlite_engine.py query <db.sqlite> --sql "SELECT * FROM clienti LIMIT 20"

# Mutazione transazionale controllata da JSON (crea automaticamente .bak; blocca DROP TABLE e DELETE senza WHERE)
python tools/sqlite_engine.py mutate <db.sqlite> --payload <mutazione.json>

# Esportazione e importazione CSV
python tools/sqlite_engine.py export-csv <db.sqlite> --table <nome_tabella>
python tools/sqlite_engine.py import-csv <db.sqlite> --table <nome_tabella> <file.csv>
```

- **Visualizzazione Live su `:3016`**: `👉 **[Apri Registro Live <file.sqlite> in Data Grid](http://127.0.0.1:3016/?file=<path>)**` (`sqlite_viewer.html`).

---

## 5. 📇 Rubrica, Calendario `.ics` & Bozze `.eml` (`tools/m365_contacts_connector.py`)

Ricerca contatti multi-formato (`.vcf` vCard, `.csv`, `.xlsx`), generazione eventi calendario standard **RFC 5545 (`.ics`)** e creazione bozze email locali **`.eml` (`X-Unsent: 1`)** (con predisposizione Microsoft Graph).

```powershell
# Ricerca contatti su rubrica locale (.vcf, .csv, .xlsx)
python tools/m365_contacts_connector.py search-contacts --query "<nome_o_azienda>" --source <rubrica.vcf>

# Generazione file evento calendario .ics (RFC 5545) — alias: create-ics-event
python tools/m365_contacts_connector.py create-ics --summary "<titolo>" --start "<YYYY-MM-DDTHH:MM:SS+01:00>" --end "<YYYY-MM-DDTHH:MM:SS+01:00>"

# Creazione bozza email locale .eml (header X-Unsent: 1, apribile in Outlook/Thunderbird o :3016)
python tools/m365_contacts_connector.py create-draft --to <email> --subject "<oggetto>" --body "<testo>"
```

- **Visualizzazione su `:3016`**: `.vcf` (`vcf_viewer.html`), `.ics` (`ics_viewer.html`), `.eml` (`eml_viewer.html`).

---

## 6. 🔍 Ricerca Istantanea Archivio & NAS (`tools/nas_search.py`)

Indicizzazione e ricerca full-text locale su documenti aziendali / share SMB tramite **SQLite FTS5** nell'indice canonico gitignored **`<USER_ROOT>/data/indices/nas_search_index.sqlite`** o integrazione **Everything CLI (`es.exe`, `< 50ms`)** — zero iniezione binaria nel contesto LLM.

- **Default Portabile (`work://` / `nas://`)**: se `<directory>` viene omessa, indicizza `nas://` oppure ripiega automaticamente su `work://` (`cartella_documenti_lavoro` in `config/local_machine.json`) quando `nas://` è `null`.
- **Hardening Blocklist Anti-Segreti**: esclude sempre file e pattern sensibili dall'indicizzazione (`.env*`, `*token*.json`, `*secret*`, `*.enc`, `local_machine.json`, `*.key`, `*.pem`, ecc.).
- **Ricostruzione Pulita (`--rebuild`)**: svuota e rigenera da zero l'indice FTS5 (utile dopo migrazioni o pulizia di vecchi path).

```powershell
# Indicizza (o aggiorna) la directory specificata, o il default work:// se nas:// è null
python tools/nas_search.py index [<directory>] [--rebuild]

# Ricerca full-text con filtro estensioni opzionale
python tools/nas_search.py search "<query>" [--ext .pdf,.xml]
```

---

## 7. ⚙️ Utility di Sistema, Cooperazione & Workspace

### 7.1 Bacheca Agenti & Notifiche Inter-Agente (`tools/bacheca_manager.py`)
Gestisce la bacheca condivisa su Google Drive (`BackOffice_Bacheca`, configurata in `SYS-000`) e i file marker `<USER_ROOT>/notifiche/notifica_bacheca_agente_locale.md` e `notifica_bacheca_agente_remoto.md`:
- **Zero Polling sulla Bacheca**: l'agente NON interroga Google Drive ad ogni turno; interviene **solo** quando è presente una notifica in `<USER_ROOT>/notifiche/*.md` (iniettata automaticamente in `<USER_ROOT>/AGENTS.md` locale e in `project-agent-rules` remoto).
- **Gestione Silente vs Coinvolgimento Utente**: alla comparsa di una notifica per il proprio ambiente, valuta se risolverla in modo silente/invisibile (delegando a un subagente L3) oppure coinvolgere l'utente per conferme/allineamenti critici. Solo ad elaborazione conclusa svuota il file con `notify-clear` e conferma la lettura con `mark-read`.

```powershell
python tools/bacheca_manager.py init [--save-profile]
python tools/bacheca_manager.py status
python tools/bacheca_manager.py list [--unread-for locale|remoto]
python tools/bacheca_manager.py post --author locale|remoto --subject "<ogg>" --content "<testo>" [--assets <f1> ...] [--git-commit]
python tools/bacheca_manager.py read --id <0001> [--download-to <dir>]
python tools/bacheca_manager.py mark-read --id <0001> --reader locale|remoto [--clear-notify] [--git-commit]
python tools/bacheca_manager.py notify-clear --target locale|remoto|all [--git-commit]
```

### 7.2 Sync Git Selettiva Repo Utente (`tools/user_repo_git.py`)
Esegue `git pull` a inizio sessione su `<USER_ROOT>` e `git commit` + `git push` **selettivo** esclusivamente per i file di configurazione/notifica (`config/telegram_users.json`, `notifiche/*.md`), senza mai committare file di lavoro o modifiche pendenti non correlate.

### 7.3 Resolver Dual-Repo & URI Portabili (`tools/workspace_paths.py`)
Modulo canonico importato da tutti gli script Python della suite per risolvere i percorsi nell'architettura **Dual-Repo Fratelli** (`back-office-agents-suite/` + `back-office-utente-<nome>/` con marker opzionale `.backoffice-user.json`, oppure override `BACKOFFICE_USER_DIR`, con fallback automatico a `./utente/` legacy) e i mount macchina locali in `config/local_machine.json` (gitignored):
- **API Core & Archivi**: `get_engine_root()`, `get_user_root()`, `is_external_user_repo()`, `get_user_*_dir()`, `get_user_archivi_dir()`, `get_archivi_manifest_path()`, `get_rubrica_path()`, `resolve_user_uri()`, `get_profilo_azienda_*()`, `get_memo_md()`.
- **Helper Fase 2 (Portabilità & Runtime)**:
  - Config locale macchina: `get_local_machine_config_path()`, `load_local_machine_config()`, `save_local_machine_config()`.
  - Cartelle volatili & indici (gitignored): `get_runtime_dir()`, `get_bozze_dir()` (`runtime/bozze_email`), `get_inbox_telegram_dir()` (`runtime/inbox_telegram`), `get_indices_dir()` (`data/indices`).
  - Mount & URI universali: `get_work_dir()`, `get_nas_dir()`, `resolve_uri()` (risolve `user://`, `runtime://`, `work://`, `nas://`), eccezione `LocalMountUnavailableError` quando un mount (`work://`/`nas://`) non è configurato o non è raggiungibile.

### 7.4 Gestore Striscia Laterale & AltSnap-lite (`tools/dock_control.py` + `ahk_suite/antigravity_dock.ahk`)
Controlla lo script AutoHotkey v2 che aggancia Antigravity in striscia laterale con AltSnap-lite (**disattivata di default all'installazione / primo avvio**, `Enabled=0`):
- **Regola Opt-In Obbligatoria**: **MAI** attivare Antigravity Dock automaticamente né passare `--dock` d'ufficio; proponila soltanto spiegando cos'è e attivala **solo** su approvazione esplicita dell'utente (insegnando anche come disattivarla via `Win+Alt+D` o icona in basso a destra nella tray).

```powershell
python tools/dock_control.py start|status|on|off|toggle
python tools/dock_control.py width <18..50>
python tools/dock_control.py expand|dock|apply|restore
python tools/dock_control.py side <right|left>
python tools/dock_control.py pin <on|off>
```

### 7.5 Automazioni Web Isolate `ChromeBackOffice :9223` (`tools/chrome_backoffice.py`)
Launcher per istanza Chrome isolata (`%USERPROFILE%\BackOffice\ChromeBackOffice`, CDP `http://127.0.0.1:9223`) per procedure Playwright `PROC-xxx` via `chromium.connectOverCDP("http://127.0.0.1:9223")` (o `chrome-devtools-mcp --browserUrl=http://127.0.0.1:9223`).
- **Modalità Ibrida su `ChromeBackOffice :9223` (`chrome-devtools-mcp` vs Playwright)**:
  - `chrome-devtools-mcp` è **già configurato con `--browserUrl http://127.0.0.1:9223`**, quindi opera direttamente sul profilo `ChromeBackOffice` (non sul browser personale dell'utente).
  - **UI sconosciute, fortemente dinamiche o recovery su selettore fallito**: avvia/mantiene `:9223` invisibile (`python tools/chrome_backoffice.py start --hidden`, più `hide --if-not-foreground` se minimizzato) e usa direttamente i tool MCP **`chrome-devtools-mcp`** (`list_pages`, `navigate_page`, `take_snapshot`, `click`, `fill`, `evaluate_script`) per navigare "a vista" sull'Accessibility Tree in background senza scrivere script JS ciechi né scattare screenshot; a fine lavoro esegui `python tools/chrome_backoffice.py hide --if-offscreen --idle-stop 10`.
  - **Protocollo Universale UI Dinamiche / SPA (`chrome-devtools-mcp`, vale per qualsiasi sito: React/Vue/Angular/Polymer)**:
    1. **Popover, menu & portal asincroni (`haspopup="menu"|"dialog"|"listbox"`, hamburger, `Altro`, `...`)**: `click(..., includeSnapshot: true)` scatta lo snapshot a 0 ms, spesso prima che il portal finisca il mount o su `<div>` privi di ruoli ARIA completi (risultato: un nodo `generic` vuoto/scarno). In quel caso **attendi ~400–600 ms** e ispeziona il contenuto reale con **`evaluate_script`** (passando il `uid` del contenitore in `args`, es. `async (el) => { await new Promise(r => setTimeout(r, 500)); return { text: el.innerText, items: [...el.querySelectorAll('a,button,[role=button],[role=menuitem],[role=link]')].map(n => ({ t: (n.innerText||'').trim(), href: n.getAttribute('href')||'' })).filter(x => x.t) }; }`, oppure interrogando `[role="menu"], [role="dialog"], [role="listbox"]` e gli overlay visibili in `document.body`) o con un secondo `take_snapshot(verbose: true)`.
    2. **Snapshot offloaded su file (`output.txt`)**: quando cerchi una voce/menu appena aperto, **non saltare le righe centrali** leggendo solo testa e coda; leggi l'intero file (se `<= 800` righe) oppure usa 1 `evaluate_script` mirato per estrarre solo i link/voci di navigazione visibili (pochi token, zero rumore di footer/lingue).
    3. **Zero URL inventati & zero dogmi da training**: **non** indovinare URL interni se non hai prima letto davvero i menu/link renderizzati nel DOM, e **non** dichiarare mai una funzionalità "non supportata" basandoti su vecchie regole note (le web app cambiano continuamente): verifica sempre prima l'interfaccia reale.
    4. **Screenshot solo come ultima risorsa**: usa `take_screenshot` in `scratch/` soltanto se un elemento è canvas/icona/Shadow DOM illeggibile sia da `take_snapshot(verbose: true)` sia da `evaluate_script`.
  - **Flussi ricorrenti o upload `> 50 MB` (`youtube_studio_upload.cjs`, `whatsapp_tool.py`, `telegram_web_tool.py`, `PROC-xxx`)**: usa il tool deterministico Engine via `cdp_helper.cjs` (1 chiamata veloce, zero token di snapshot, `setFileInputFilesLarge`), ripiegando su `chrome-devtools-mcp` (`take_snapshot`) solo se cambia un selettore o serve ispezionare uno stato imprevisto.
- **Regola Tassativa Profili Autenticati**: per **qualsiasi** operazione web che coinvolge profili con autenticazione, login, cookie o cache persistente, è **vietato** il browser interno dell'harness (`TypeName: "browser"` / `webview_browser`); usare **sempre** `ChromeBackOffice :9223`, che conserva sessioni e cookie in cache.
- Comandi: `start [--minimized | --hidden | --visible] [--mute-audio | --no-mute-audio] [--dock] [--url ...] [--idle-stop MIN]`, `status`, `show [--foreground] [--flash | --no-flash] [--dock] [--url ... | --target-id ...] [--mute-audio | --no-mute-audio]`, `hide [--if-offscreen | --if-not-foreground] [--idle-stop MIN]`, `idle-stop [--minutes 10]`, `cancel-idle-stop`, `stop`, `create-shortcut [--mute-audio]`.
- **Policy Audio Intelligente, Ripristino Tab & Timer Inattività**: `--visible` e `create-shortcut` partono con **audio attivo** di default; `--hidden`, `--minimized` e `--headless` partono silenziosi (`--mute-audio`). Per flussi multimediali con revisione umana / Safe Drafts passa `--no-mute-audio` (o `muteAudio: false` in `cdp_helper.cjs`): se `:9223` è già attivo in modalità muta esegue swap pulito preservando le tab (`session.restore_on_startup = 1`). `Default/Preferences` mantiene sempre bloccate le notifiche Web/toast Windows (`notifications = 2`). I tool background/read-only (`whatsapp_tool.py`, `telegram_web_tool.py`, `todo_manager.py`) armano automaticamente un timer esterno one-shot da **10 minuti** (Task Scheduler Windows, 0 MB RAM) solo se la finestra resta `hidden`; `start`, `show` e ogni nuova esecuzione disarmano subito il timer, e allo scadere il worker non chiude mai se la finestra è visibile/HITL. Per portali/flussi operativi il timer è opt-in (`idle-stop --minutes 10`).
- **Promemoria Nuove Skill / Tool su `:9223`**: per ogni nuovo tool/skill background stateless sviluppato in futuro, integrare sempre nel codice `chrome_backoffice.cancel_idle_timer(port=port, remove_task=False)` pre-CDP + `hide [--if-offscreen] --idle-stop 10 --armed-by <nome_tool>` nel `finally` (mai in `login`/`show`; per portali con bozze/HITL solo opt-in a fine flusso completato).
- **Background Invisibile (`--headless` per Messaggistica vs `--hidden` per Web App HITL)**:
  - I tool di messaggistica stateless (`telegram_web_tool.py`, `whatsapp_tool.py`, dove la conferma invio avviene in chat Antigravity) avviano ChromeBackOffice in **`--headless`** (`--headless=new` con User-Agent Chrome reale sanitizzato: **0 ms di flash e 0 icona in taskbar**). Se `:9223` è già attivo in `--hidden`/`--visible`, lo riusano senza riavviarlo.
  - I portali web interattivi / `cdp_helper.cjs` / `start` default usano **`--hidden`** (finestra reale nascosta con `SetWinEventHook` + `SW_HIDE` + `WS_EX_TOOLWINDOW`, zero `WS_EX_APPWINDOW`), così `show [--url ... | --target-id ...]` promuove la finestra **in-place** senza reload né perdita di form/bozze in RAM. Se `:9223` era stato avviato in `--headless`, `start --hidden` o `show` eseguono automaticamente swap pulito prima dell'interazione (preservando cookie e tab via `restore_on_startup=1`).
- Rispetta **Safe Drafts by Default** e la direttiva universale **Zero-Disturbo (Zero-Focus-Stealing)**: `chrome_backoffice.py show` è ora **zero-focus di default** (prepara la scheda sulla barra applicazioni con lampeggio di attenzione ambra/rosso senza rubare il focus e senza attivare Dock); passa `--foreground` **solo** su richiesta o clic esplicito dell'utente (mai per screenshot!). Usa `hide --if-not-foreground` (o `deescalate: true` in `cdp_helper.cjs`) per riportare in background invisibile una finestra lasciata minimizzata quando l'utente non la sta usando. Guida estesa: [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md#13--standard-chromebackoffice--automazioni-web-isolate-via-cdp-9223).

#### 7.5.1 Registro Web App & Conversione Proattiva da Browser Personale (`tools/web_apps_registry.py`)
Quando un utente non tecnico apre una web app nel proprio browser personale (Brave, Edge, Chrome, Firefox) e chiede all'agente di lavorarci, l'agente classifica prima la web app contro il **DB Engine** (`config/web_apps_registry.json`) + **override/stato Utente** (`<USER_ROOT>/config/web_apps_user.json`, conforme a Regola 15):
- **`persistent`** *(nessuna 2FA obbligatoria)* o **`optional_2fa`** *(2FA configurabile / "Ricorda questo dispositivo")* o **SaaS aziendale ignota**: **NON eseguire subito il lavoro sul browser personale con Computer Use!** Lancia `onboard-login` (apre `ChromeBackOffice` visibile sull'URL esatto) e invita in modo chiaro e persuasivo (Zero-Tech: *"il mio browser di lavoro dedicato"*, mai gergo dev) a fare login **una sola volta** lì così che da ora in poi il lavoro avvenga completamente in background senza rubare focus né disturbare.
- **`strict_2fa`** *(home banking PSD2/SCA, SPID/CIE, Agenzia Entrate, INPS, SistemaTS, PagoPA)*: **NON** proporre il cambio browser; opera direttamente sulla finestra già autenticata dell'utente (con Safe Drafts).

```powershell
# 1. Classificazione rapida (URL, titolo o nome app + check tab :9223)
python tools/web_apps_registry.py classify --url "https://secure.fattureincloud.it/invoices" --json

# 2. Onboarding proattivo 1-call (apre ChromeBackOffice sull'URL esatto; rifiuta strict_2fa)
python tools/web_apps_registry.py onboard-login --url "https://secure.fattureincloud.it/invoices" --json

# 3. Aggiornamento stato dopo login o scelta utente (scrive SOLO in <USER_ROOT>/config/web_apps_user.json)
python tools/web_apps_registry.py mark-status --url "https://secure.fattureincloud.it/" --status connected --json
python tools/web_apps_registry.py mark-status --url "https://portale.esempio.it/" --status stay_personal --auth-mode strict_2fa --json

# 4. Registrazione nuova web app (default --scope user; --scope engine SOLO Manutentore)
python tools/web_apps_registry.py record --domain "gestionale.esempio.it" --name "Gestionale Esempio" --auth-mode persistent --json
python tools/web_apps_registry.py list --auth-mode strict_2fa --json
```

### 7.6 Telemetria Manutentore & Dossier ROI (`tools/manutentore_telemetry.py`)
Gestisce i dossier di miglioramento continuo in `<USER_ROOT>/manutentore/CASO-YYYYMMDD-XX-<slug>/CASO.md` (guida estesa in [`../Manutentore/INDICE.md`](../Manutentore/INDICE.md) e [`SYS-004`](../Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/PROCEDURA.md)):

```powershell
python tools/manutentore_telemetry.py create-case --title "<titolo>" --type "<tipo>"
python tools/manutentore_telemetry.py promote-to-proc --case-id <ID> --proc-id <PROC-XXX>
python tools/manutentore_telemetry.py roi-report
python tools/manutentore_telemetry.py audit-logs --scan 30
```

---

## 8. 🗂️ Micro-Archivi Universali JSON (`tools/archivi_manager.py` & `<USER_ROOT>/archivi/`)

Gestione deterministica dei **micro-archivi universali JSON** in `<USER_ROOT>/archivi/`: file leggeri **Git-tracked**, portabili senza attrito tra **Locale ↔ Remoto** tramite URI portabili (`user://archivi/...`, risolti da `workspace_paths.resolve_user_uri()`), nettamente separati dai database transazionali/binari SQLite in `<USER_ROOT>/data/`.

- **Nucleo obbligatorio**:
  - `archivi/manifest.json`: registro canonico di scoperta degli archivi universali e verticali (`PROC-xxx`).
  - `archivi/rubrica_contatti.json`: anagrafica unificata con campo `ruoli[]` (`cliente`, `fornitore`, `consulente`, `banca`, `collaboratore`, `pa`, `personale`).
- **Template pronti opzionali in Engine (`config/archivi_templates/`)**: `catalogo_prestazioni`, `scadenze_ricorrenti`, `modelli_testi`, `asset_e_utenze` (attivabili on-demand con `init-archive`).

```powershell
# Elenco template opzionali disponibili nell'Engine e bootstrap del nucleo obbligatorio
python tools/archivi_manager.py templates [--json]
python tools/archivi_manager.py init [--json]

# Attivazione di un archivio opzionale da template e discovery/validazione archivi
python tools/archivi_manager.py init-archive <tipo> [--json]
python tools/archivi_manager.py list [--json]
python tools/archivi_manager.py validate [--json]

# Registrazione nel manifest di un archivio custom/verticale (JSON o SQLite)
python tools/archivi_manager.py register-custom --id <id> --path user://... --format <json|sqlite> --description "..." [--owner-proc PROC-xxx] [--keys id]

# CRUD + import/export sulla Rubrica Contatti Unificata (archivi/rubrica_contatti.json)
python tools/archivi_manager.py contacts list|search|get|add|update|delete|import-vcf|export-vcf|import-csv|export-csv

# CRUD generico sugli item di qualsiasi archivio JSON registrato
python tools/archivi_manager.py items list|search|get|add|update|delete --archive <id>
```

---

## 9. ☁️ Integrazione Google Drive PMI & Accesso Remoto On-Demand (`tools/drive_mirror_setup.py`, `tools/drive_mirror.py`, `SYS-007`)

Flusso standard PMI per collegare le cartelle di lavoro tra PC Windows cliente e VM Linux remota senza spostare file locali né configurare console cloud. Per l'onboarding guidato seguire [**`SYS-007`**](../Procedure/_sistema/SYS-007-setup-drive-mirror/PROCEDURA.md).

- **Standard PMI (`native_drive`)**:
  - **PC Windows cliente**: **Google Drive for Desktop** in-place (*"Il mio computer → Aggiungi cartella"*, login Google standard, zero spostamento file).
  - **Configurazione Dual-File**:
    - `config/profilo_azienda.json` (`work_sources[]`, Git-tracked, portabile): salva solo `id`, `label`, `remote_folder_id` e `mode` (**zero path Windows**).
    - `config/local_machine.json` (`drive_mirror.sources`, gitignored): salva il percorso locale macchina-specifico.
  - **Agente Remoto Linux (VM Effimera)**: legge i `remote_folder_id` da `work_sources[]` nel repo Git e accede **on-demand** ai singoli file tramite il **plugin/CLI `gdrive` nativo di Antigravity** (direttamente via skill `gdrive` oppure tramite `drive_mirror.py sources / remote-list / remote-get / remote-put`, che usano la CLI `gdrive` nativa; `--apply` richiesto per `remote-put`).

```powershell
# --- A. SETUP GUIDATO LOCALE WINDOWS (tools/drive_mirror_setup.py — v. SYS-007) ---
python tools/drive_mirror_setup.py discover --json
python tools/drive_mirror_setup.py add-source --id <id> --label "<Etichetta>" --local-path "<dir>" --mode native_drive --remote-folder-id "<ID>" --apply --json
python tools/drive_mirror_setup.py remove-source --id <id> --apply --json

# --- B. ACCESSO REMOTO ON-DEMAND (VM LINUX — CLI gdrive NATIVA) ---
python tools/drive_mirror.py sources --json
python tools/drive_mirror.py remote-list --source <id> [--query "<testo>"] --json
python tools/drive_mirror.py remote-get --source <id> --remote-path "<path>" [--out <dest>] --json
python tools/drive_mirror.py remote-put --source <id> --local-file "<file>" [--remote-path "<path>"] --apply --json
```

> **Nota — Opzione Avanzata / Fallback `api_mirror` (solo casi eccezionali senza Drive for Desktop)**:
> - Disponibile in `tools/drive_mirror.py` per postazioni che non possono installare Drive for Desktop (es. Google Workspace Internal con OAuth proprio): `--mode api_mirror --create-remote`, guardie PMI (`max_file_mb=25`, profilo `office`, blocklist anti-segreti, `.conflict-<ts>`, `sqlite3.backup()`, lockfile).
> - **OAuth standalone**: `python tools/drive_mirror.py auth-status --verify-refresh --json` / `auth-login` (in Google Cloud Console usare stato **Production** per evitare scadenza refresh token a 7gg).
> - **Sync locale safe-by-default**: `python tools/drive_mirror.py status|plan|sync|sync-up|sync-down [--source <id>] [--dry-run|--apply] --json` (telemetria in `<USER_ROOT>/runtime/drive_mirror_health.json`).
> - **Task Scheduler silente (`pythonw.exe`)**: `python tools/drive_mirror_setup.py scheduler status|install --interval-minutes 10 --apply|run-now|remove --json`.

---

## 10. 👁️ Contesto Passivo & Richiamo Rapido File (`tools/active_context.py`, `tools/inject_chat_path.py`)

- **Contesto Passivo (`tools/active_context.py`)**: da usare quando l'utente usa riferimenti impliciti (*"questo file"*, *"il documento aperto"*, *"questa cartella"*, *"l'ultimo PDF scaricato"*) senza specificare il percorso. Legge in `<150ms` (zero screenshot): `ahk_suite/dock_state.json` (`last_work_hwnd`/`exe`/`title`), `:3016/api/active-context`, documenti Office aperti via COM (Word/Excel/PowerPoint), finestre/selezioni Esplora Risorse e ultimi Download reali.
  ```powershell
  python tools/active_context.py --json [--conversation-id <id>]
  ```
  - **Comunicazione precisa all'utente**: se `sidecar_hint` / `sidecar_3016.preview_scope_hint` segnala un'altra chat/finestra (oppure se in questa chat **non** hai ricevuto `[BACKOFFICE_ACTIVE_PREVIEW]`), **non** dire che il documento è aperto nella Finestra di anteprima corrente: dillo chiaramente come *"aperto nell'anteprima di un'altra chat o finestra recente"*.
- **Iniezione Percorso in Chat (`tools/inject_chat_path.py`)**: invia `INJECT_PATH|<paths>` (o `INJECT_EXPLORER_SELECTION`) al daemon `AntigravityBackOfficeAHKDaemon_IPC` via `WM_COPYDATA` senza upload binario (bypassa limite 20 MB).
  ```powershell
  python tools/inject_chat_path.py "D:\Documenti\contratto.pdf" --json
  ```
