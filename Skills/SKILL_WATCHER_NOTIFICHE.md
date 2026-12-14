---
name: watcher-notifiche
description: Sidecar ufficiale Antigravity e demone Watcher deterministico modulare (0 token a riposo) per controllo email IMAP/mock, filtri a 3 livelli, preparazione automatica preventivi via agentapi in progetto dedicato (Modo 2), notifiche Windows Toast e Centro Back-Office UI adattivo chiaro/scuro.
---

# Skill: Back-Office Watcher Modulare, Sidecar Nativo & Centro Back-Office

> [!IMPORTANT]
> **Polling 0 Token + Sidecar Ufficiale Antigravity (Modo 2)**: `tools/watcher/backoffice_watcher.py` controlla IMAP/PEC in Python deterministico a **0 token**. Quando gira come Sidecar nativo (`run --sidecar` in progetto dedicato con workspace Back-Office montati) e rileva una richiesta preventivo (`notify_and_wakeup`), accoda in modo sequenziale l'elaborazione ufficiale tramite **`agentapi`** (zero terminali) e notifica l'utente solo a proposta e bozza già pronte; fuori da Antigravity conserva il fallback su terminale interattivo `agy -i`.

---

## ⚡ Quick Reference CLI

```powershell
# Scansione singola su Inbox live (read-only, mai \Seen) o su cartella .eml demo/test
python tools/watcher/backoffice_watcher.py poll-once [--account netsons_andrea] [--dry-run] [--json]
python tools/watcher/backoffice_watcher.py poll-once --mock-eml-dir "..\back-office-utente-sergon\demo_preventivi\emails" --dry-run --no-notify --json

# Stato, elenco eventi, cernita coda dubbi e azzeramento badge non lette
python tools/watcher/backoffice_watcher.py status --json
python tools/watcher/backoffice_watcher.py events --unread-only --json
python tools/watcher/backoffice_watcher.py apply-triage --promote <id1,id2> --discard <id3> [--spam <id4>] [--state-db <path>] --json
python tools/watcher/backoffice_watcher.py dismiss-event --event-id <id> --kind false_positive|commercial_spam --reason "<motivo>" --json
python tools/watcher/backoffice_watcher.py blacklist-list|blacklist-add|blacklist-remove|spam-log|spam-restore --json
python tools/watcher/backoffice_watcher.py ack --all --json

# Gestione regole modulari e avvisi personalizzati utente (<USER_ROOT>/config/watcher_custom_rules.json)
python tools/watcher/backoffice_watcher.py list-rules [--custom-only] --json
python tools/watcher/backoffice_watcher.py add-rule --id "esami_sangue" --name "Risultati Esami del Sangue" --mode one_shot --action notify_only --keywords "esami del sangue,referto,analisi cliniche" --exclude-keywords "newsletter,promozione" --intent "Avvisami appena arrivano i risultati degli esami del sangue" --notify-title "Risultati Esami del Sangue arrivati" --json
python tools/watcher/backoffice_watcher.py remove-rule esami_sangue --json
python tools/watcher/backoffice_watcher.py toggle-rule custom_esempio_procura --enabled true --json

# Diagnostica backend wakeup + verifica/setup progetto Centro Notifiche (nome e 3 cartelle Back-Office)
python tools/watcher/backoffice_watcher.py doctor --json
python tools/watcher/backoffice_watcher.py setup-project [--dry-run] --json

# Silenziamento temporaneo notifiche push cross-host (PC + Telegram -> solo Centro Notifiche)
python tools/watcher/backoffice_watcher.py mute --until "<afternoon|evening|tomorrow_morning|+2h|HH:MM|ISO>" [--reason "..."] --json
python tools/watcher/backoffice_watcher.py mute --minutes 120 --json
python tools/watcher/backoffice_watcher.py unmute --json

# Motore Proattivo: promemoria a orario, incarichi differiti AI, aggiornamento, vista "In programma", rinvio e chiusura
python tools/todo_manager.py add --title "<azione>" --trigger-at "<+1h|tomorrow_morning|YYYY-MM-DDTHH:MM:SS>" [--slot morning|afternoon|evening] --action-mode agent_task|remind_only [--action-prompt "<istruzione autocontenuta>"] [--notes "<testo/dettagli>"] [--user-request "<richiesta verbatim utente>"] [--expected-output email_draft|report_doc|summary] [--recurrence daily|weekdays|weekly|monthly] [--json]
python tools/todo_manager.py update <task_id> [--title "<azione>"] [--action-mode agent_task|remind_only] [--action-prompt "<istruzione>"] [--user-request "<richiesta verbatim>"] [--trigger-at "<preset|ISO>"] [--notes "<note>"] [--json]
python tools/todo_manager.py scheduled [--json]
python tools/todo_manager.py snooze <task_id> --until "<+1h|tomorrow_morning|ISO>" [--json]
python tools/todo_manager.py cancel-schedule <task_id> [--json]
python tools/watcher/backoffice_watcher.py complete-task --event-id <id> --summary "<esito>" [--artifact "<path>"] [--draft-eml "<path>"] [--json]

# Avvio come Sidecar Antigravity (UI web integrata + coda agentapi), Tray standalone o Demone Remoto Telegram
python tools/watcher/backoffice_watcher.py run --sidecar [--port 0]
python tools/watcher/backoffice_watcher.py run --tray
python3 tools/watcher/backoffice_watcher.py run --remote-telegram [--mock-eml-dir <dir>]

# Ciclo silenzioso di auto-ottimizzazione SYS-004 (ogni 72h a 0 token a riposo, modello pro)
python tools/watcher/backoffice_watcher.py auto-optimize [--dry-run] [--force] --json
```

---

## 1. Architettura Modulare, Cascata Anti-Spam a 5 Stadi & Coda Dubbi

1. **Sensori (`tools/watcher/sensors/`)**:
   - `email_sensor.py` *(attivo)*: usa cursori persistenti **`(UIDVALIDITY, last_seen_uid)`** in `runtime/watcher_state.sqlite` (mai basato su timestamp instabili, mai imposta `\Seen`), supporta sia IMAP diretto locale (`direct`) sia `CloudflareWorkerTransport` in VM Linux remota (`worker`, HTTPS `:443`), verifica idempotenza `In-Reply-To` su `Drafts`/`Sent`, ed estrae oltre agli header base anche header server spam (`X-Spam-Flag`, `X-Spam-Status`, `X-Spam-Level`, `X-Spam-Score`), autenticazione (`Authentication-Results`, `Received-SPF`, `DKIM-Signature`, con join multi-valore) e header ESP/bulk (`Feedback-ID`, `X-SG-EID`, `X-Mailgun-Sid`, `X-Campaign*`, ecc.).
   - `pec_sensor.py`, `folder_sensor.py` *(stub estendibili)*.
2. **Motore Regole Deterministico & Cascata Anti-Spam (`rule_engine.py` + `spam_filters.py` + `<USER_ROOT>/config/watcher_rules.json`)**:
   - **Step A — Hard Discard (0ms)**: elimina `Auto-Submitted`, `Precedence: bulk/list/junk`, `List-Unsubscribe`, `noreply@`/`mailer-daemon`, `blacklist_senders`, email già risposte in IMAP e header server spam (`X-Spam-Flag: YES`, `X-Spam-Status` `Yes`/`score >= 4.5`, `X-Spam-Level >= *****`).
   - **Step B — Fast Path Regole Forti (`priority`)**: regole componibili (`richiesta_preventivo`, `vip_rubrica`, regole custom via `add-rule`) che instradano subito le richieste reali (`likely_request` ➔ `notify_and_wakeup` o `notify_only`) bypassando ogni controllo online.
   - **Step C — Euristica Soft Anti-Spam (0ms)**: per mittenti esterni non in rubrica senza keyword chiare di preventivo, scarta header ESP/outreach massivi, fallimenti `spf/dkim/dmarc=fail`, TLD tipici da cold-outreach (`.online`, `.xyz`, `.site`, `.click`, ecc.), cold pitch su `own_domains` e lingua estera non attesa (`expected_languages`).
   - **Step D — Cascata Online Zero-Account (`spam_filters.py`, timeout <= 5s, fail-open)**: per le residue verifica in ordine **Spamhaus DBL** (`127.0.1.*`), **RDAP Domain Age** (cache in-memory, esclude consumer/PEC, scarta domini `< 45` giorni) e **Postmark Spamcheck API** (`score >= 4.5`). Disattivabile via `email.online_spam_filters.enabled = false` o `BACKOFFICE_DISABLE_ONLINE_SPAMCHECK=1`.
   - **Step E — Coda Dubbi AI (`doubtful_triage`)**: le email residue entrano in `triage_queue` e vengono valutate in batch periodico (default `120` minuti, configurabile) tramite `agentapi` + `apply-triage`, promuovendo solo le richieste reali e scartando il resto.
   - **Guardrail anti-consumo**: coalescing multi-evento in 1 solo wakeup, `quiet_hours` configurabili e circuit breaker `max_wakeups_per_hour` (default 6/ora).
3. **Notifiche Windows & Finestra App (`win_notify.py`)**:
   - **Windows Toast** via PowerShell WinRT con intestazione `"Nuova richiesta via Email"` e deep-link diretto `?event=<id>` a proposta pronta.
   - **Finestra App Dedicata (`--app=`)**: `open_in_app_window()` apre il browser predefinito Chromium (Brave/Chrome/Edge, evitando duplicati di finestre già aperte).
   - **Tray Icon Windows** 100% `ctypes` + icona `.ico` generata con `PIL`: mostra il numero pieno delle non lette se `> 0` e una spunta grigia neutra a `0`.

---

## 2. Centro Back-Office UI & Sync Live (`wakeup_adapter.py` + `live_bridge.py` + `notifications_ui.py`)

1. **Modalità Sidecar Antigravity (Modo 2 consigliato)**: eseguito dal plugin consolidato `backoffice-suite/backoffice_watcher` in un progetto dedicato con le 3 cartelle Back-Office montate (Engine, Utente, Documenti), così la cronologia delle chat automatiche non sporca il progetto principale dell'utente. **Verifica & Setup Automatico (`Centro Notifiche Back-Office`)**: Antigravity crea inizialmente il progetto con nome tecnico `backoffice-suite/backoffice_watcher` e senza cartelle di lavoro; eseguire `python tools/watcher/backoffice_watcher.py setup-project --json` + `doctor --json` (verifica `"watcher_project_ok": true`) per rinominarlo in **`Centro Notifiche Back-Office`** e montare automaticamente le 3 cartelle in `projectResources.resources`.
2. **UI "Zero-Tech" adattiva chiaro/scuro**: segue automaticamente il tema di sistema (`color-scheme: light dark`, `prefers-color-scheme`) con selettore manuale in *Impostazioni* + pannello intervallo **Controllo email dubbie (AI)**, vista singola su 1 pratica o Master-Detail compatto su 2+ pratiche, tabelle formattate, azioni 1-clic (**Salva bozza**, **Invia**, **Rispondi manualmente**, **Scarta** che archivia l'evento e marca `\Seen` su IMAP) e chat integrata.
3. **Sync trasparente (`live_bridge.py` + `agentapi`) & Ponte Remoto Google Keep**: legge lo stato reale da `~/.gemini/antigravity/brain/` (o fallback CLI) e `data/preventivi.sqlite` traducendo ogni passaggio in linguaggio da ufficio; i pulsanti rapidi e la chat inviano comandi via `agentapi send-message` (o console `agy -i` in modalità standalone). Inoltre, in locale il Sidecar controlla all'avvio e ogni 10 minuti il ponte Git remoto (`notifiche/todo_queue/*.json` + `notifiche/notifica_bacheca_agente_locale.md`), sincronizzando i promemoria remoti su Google Keep e mostrando un banner/stato dedicato con pulsanti 1-clic (**Sincronizza ora**, **Accedi a Google Keep** su `login_required`, **Segna letti**).
4. **Modalità Headless Remota (`--remote-telegram`) & Presence Lease + Cursore Condiviso Bidirezionale (`PC <-> Remoto`)**:
   - In locale `--sidecar` invia `presence_heartbeat` su Cloudflare KV (`ttl_sec=180`, `heartbeat_sec=120`) includendo `email_last_uid`/`email_uidvalidity` e `presence_release` con `meta` allo spegnimento (`finally:`), oltre a sincronizzare `presence_meta:remote_vm` al rientro/poll per evitare rielaborazioni duplicate; include switch manuale Zero-Tech in topbar, *Impostazioni* e menu click destro Tray Icon (`Impostazioni...`, switch PC/Telegram).
   - In VM Linux remota `--remote-telegram` verifica `bridge_presence_status(owner="local_pc")`, sincronizza il cursore IMAP da `presence_meta:local_pc`, salta il polling IMAP finché `local_pc_active` è `true` (salvo `--ignore-presence`), e al subentro pubblica il nuovo `last_uid` su `presence_meta:remote_vm` depositando gli eventi `proactive_email_*.json` / `proactive_triage_batch_*.json` con `bot_role: "manager"` e `target_chat_ids` filtrati via ACL (`get_authorized_chat_ids(..., bot_role="manager")`).

---

## 3. Avvisi Email Personalizzati su Richiesta Utente (`<USER_ROOT>/config/watcher_custom_rules.json`)

Quando l'utente chiede in linguaggio naturale *"avvisami quando arriva l'email su..."* / *"controllami quando arrivano i risultati di..."* / *"aggiungi un listener per..."*:

1. **Separazione Engine vs Cartella Utente (OBBLIGATORIA)**:
   - Le regole personalizzate vivono **esclusivamente** in `<USER_ROOT>/config/watcher_custom_rules.json` (creato/aggiornato via `add-rule`, default `--storage custom`). **MAI** salvare keyword o regole personali dentro il repo Engine (`back-office-agents-suite/`), così i `git pull` / auto-pull dell'Engine non sovrascrivono né perdono mai i listener utente.
   - `load_watcher_rules()` fonde automaticamente `watcher_custom_rules.json` con `watcher_rules.json` a ogni ciclo di polling (hot-reload istantaneo senza riavvio).
2. **Classificazione `one_shot` (una tantum) vs `recurring` (permanente)**:
   - **`--mode one_shot`**: eventi singoli/a consumo (es. risultati di un esame medico/analisi, esito di una specifica ispezione/bando, consegna di un singolo pacco, risposta attesa a una pratica specifica). Dopo il primo match reale (non `--dry-run`) la regola viene **rimossa automaticamente** da `watcher_custom_rules.json` (default `--on-match delete`).
   - **`--mode recurring`**: monitoraggio continuo (*"ogni volta che..."*, *"tutte le email da..."*, fatture/fornitori/clienti ricorrenti).
   - **Regola del dubbio**: se l'intento dell'utente è ambiguo, chiedi brevemente prima di salvare: *"Vuoi che questo avviso sia **permanente** oppure **una tantum** (si elimina automaticamente appena arriva questa email)?"*.
3. **Generazione Euristica + Fallback AI Triage (Step E)**:
   - Genera sempre un set mirato di parole chiave in `--keywords` (sinonimi reali italiani, varianti singolare/plurale, nomi portali/enti tipici; il matching controlla oggetto, corpo e nomi file allegati), opzionalmente `--all-keywords` (gruppi AND con OR interno via `|`), `--attachment-keywords`, `--from` / `--from-domains`, e `--exclude-keywords` (es. `newsletter,promozione,coupon,webinar`) per evitare falsi positivi.
   - Valorizza sempre `--intent "<descrizione chiara>"`: il motore inietta gli avvisi custom attivi anche nel prompt del batch **AI Triage (Step E)** (`--match-rule <event_id>:<rule_id>`), così anche email parafrasate che sfuggono alle keyword vengono riconosciute dall'IA.
   - `bypass_automated_filters` è **`true` di default** sulle regole custom: le email da `noreply@`, `notifications@`, `Auto-Submitted` o `List-Unsubscribe` (tipiche di laboratori analisi, ASL, corrieri, banche, PA) vengono valutate contro le regole custom prima dello scarto Step A2.
4. **Scelta Azione (`--action`)**:
   - Semplice notifica (*"avvisami e basta"*) ➔ `--action notify_only` + `--notify-title "<Titolo breve>"` (Toast Windows locale + avviso conciso Telegram in modalità remota, senza avviare la procedura preventivi).
   - Elaborazione/sintesi/bozza automatica (*"appena arriva estrai i dati / prepara risposta"*) ➔ `--action notify_and_wakeup` + `--prompt "<istruzioni mirate>"`.

---

## 4. Motore Proattivo: Promemoria a Orario, Incarichi Differiti AI, Calendario & Keep

1. **Policy "Proactive-First" & Preset Default `"Assistente"` (Zero Rumore)**:
   - **Default Proattivo (`agent_task`)**: l'agente è un collega assistente proattivo, non una sveglia passiva. Su ogni richiesta a orario/data in cui può predisporre qualcosa digitalmente (bozze email/messaggi, documenti, verifiche, chat pronte) schedula di default un **`agent_task`** (rispettando sempre **Safe Drafts** salvo istruzione esplicita contraria, e chiedendo conferma nei casi dubbi). Ripiega su **`remind_only`** (0 token) **solo** per attività fisiche/umane non preparabili. Usa `todo_manager.py update <task_id>` per aggiornare/promuovere un task esistente senza duplicarlo.
   - **Attivi di default**: incarichi differiti AI (`agent_task`) e promemoria a orario (`remind_only`, 0 token) richiesti dall'utente, **Meeting-Aware DND** (silenziamento notifiche durante riunioni in corso su Google Calendar), **Pre-Meeting Briefing** solo quando esiste contesto noto in memoria/email/pratiche, e rilevazione **conflitti calendario / tag `[AI]`**.
   - **Opt-in (spenti di default)**: Daily Digest mattutino, Stale Follow-up automatici e sincronizzazione Google Keep bidirezionale (attivabili da *Impostazioni* o `watcher_rules.json`).
2. **Esecuzione, Catch-up 48h, Resilienza Offline, Zero-Loss Prompt & Policy Zero Pop-up**:
   - **Contratto Zero-Loss (`--action-prompt` + `--notes` + `--user-request`)**: quando scheduli un `agent_task`, scrivi sempre un `--action-prompt` **100% auto-contenuto** con canale, destinatario, contenuto/testo integrale, modalità di consegna e tutti i vincoli dell'utente (vietato parafrasare con *"con il testo concordato"* o *"o prepara"*); salva eventuali vincoli verbatim anche in `--user-request` e usa `update` invece di creare doppioni. `_build_agent_task_prompt()` inietta sempre tutti i campi (`action_prompt`, `notes`, `user_request`, `link`).
   - **Timezone `Europe/Rome` & Deduplica Cross-Host (`PC <-> Remoto`)**: `ScheduledTaskSensor` valuta sempre l'orario nel fuso configurato (`proactive.timezone`, default `Europe/Rome`, immune all'orologio UTC delle uVM Linux) e sincronizza gli `external_id` già gestiti su Cloudflare KV (`fired_scheduled_tasks`, TTL 72h) per evitare doppie notifiche al rientro del PC.
   - **Offline Gate & Auto-Retry**: al boot (dopo ~15s di grace delay) e prima di ogni `agent_task`, il Watcher verifica connettività e Language Server; se offline marca `deferred_offline` (in UI: *"In attesa di connessione"*) e rilancia automaticamente appena il PC torna online. Errori transitori vanno in `retry_pending` con backoff esponenziale (max 5 tentativi).
   - **Policy Zero Pop-up (Opzione B) & Routing `ChromeBackOffice :9223`**: gli `agent_task` in background non aprono mai finestre in primo piano (`--show` vietato in background); nel Centro Notifiche i link verso domini autenticati (`web.whatsapp.com`, `web.telegram.org`, `keep.google.com`, ecc.) vengono instradati automaticamente via `POST /api/open-chrome-backoffice` al clic dell'utente.
   - **Catch-up intelligente 48h**: se il PC era spento all'orario previsto, il Watcher recupera automaticamente i promemoria e gli incarichi scaduti nelle ultime **48 ore** (scartando quelli più vecchi per evitare raffiche obsolete).
   - **Modello `flash` di default**: gli `agent_task` girano in background su `flash` (Safe Drafts obbligatorio, zero invii automatici) e chiudono il ciclo con `complete-task`.
   - **Toast Windows con "Postponi" e "Letto" vs Telegram essenziale (0-token `remind_only` + `mute` cross-host)**: per gli incarichi AI nessuna notifica intermedia — Windows Toast appare solo a risultato pronto con i pulsanti **"Postponi (N min)"** (default `10` min, personalizzabile via `proactive.toast_snooze_minutes`) e **"Letto"** (segna come letto e azzera il badge senza aprire finestre). Su **Telegram**, invece, i promemoria `remind_only` vengono recapitati in **invio diretto 0-token** dal watcher (con salvataggio automatico in `session_handover.json` per continuità L1) in formato pulito e conclusivo **senza** footer su posticipo o *"gestirlo qui"*. Con `mute` / `unmute` (sincronizzato via Cloudflare KV `watcher_mute_until`), l'utente può silenziare temporaneamente tutti i push (PC + Telegram): gli eventi restano visibili solo nel Centro Notifiche.
3. **Vista `"In programma"` & Sync Telegram Remoto**:
   - La tab **"In programma"** del Centro Back-Office mostra tutti i promemoria e gli incarichi pianificati (`todo_manager.py scheduled`) con azioni rapide (**Posticipa** `snooze`, **Esegui ora**, **Completa/Annulla**).
   - Quando il PC locale è spento (`--remote-telegram`), i promemoria e gli incarichi vengono sincronizzati e notificati via Telegram con la stessa logica di presence lease e catch-up.

---

## 5. Disiscrizione Automatica Mailing List (`tools/mailing_list_manager.py`)

- **Attiva di default** (solo su PC / Centro Notifiche; `notify_on_telegram: false` di default, nessun avviso su Telegram) e gestibile dalla sezione dedicata **Newsletter & Disiscrizioni** in *Impostazioni Back-Office* (`bo_open_settings(section="mailing_lists")`).
- **Separazione Engine vs Utente**: configurazione in `<USER_ROOT>/config/mailing_list_config.json`, database persistente in `<USER_ROOT>/data/mailing_lists.sqlite` (ispezionabile nella Data Grid).
- **Rilevamento 0-token + Email Inoltranti**: `email_sensor.py` estrae link di disiscrizione da header (`List-Unsubscribe`, `List-Unsubscribe-Post`, `List-ID`) e footer HTML completo, più eventuali email alternative inoltranti (`Delivered-To`, `X-Original-To`, `X-Forwarded-To`, `Received`, footer), proteggendo automaticamente Rubrica, PEC, banche, OTP e FatturaPA/SDI.
- **Anti-Phishing & Cascata a 3 Livelli**: le liste sospette (`auth_fail`, Spamhaus DBL, dominio `< 45gg`, shortener, IP nudi) non vengono mai cliccate. Per le liste approvate nel riepilogo giornaliero (1 volta al giorno, default `18:00`): Tier 1 **One-Click POST RFC 8058** (0 token) ➔ Tier 2 **`mailto:`** allineato ➔ Tier 3 **`tools/mailing_list_browser.cjs`** su `ChromeBackOffice :9223` in contesto incognito isolato (Zero Pop-up, doppia disiscrizione su email principale + inoltrante associata, stop immediato su login/CAPTCHA).
- **3 Tentativi + Periodo di Grazia + Irriducibili**: finestra di grazia configurabile (default `4` giorni) tra tentativi; dopo `3` tentativi senza effetto la lista passa tra le **Irriducibili / Ignorate** (con azione configurabile: ignora / sposta in Spam / sposta nel Cestino, più opzione disattiva di default per bozza Safe Draft GDPR Art. 21).
- **CLI rapida**: `python tools/mailing_list_manager.py status|scan-recent|digest-preview|run-approved|prepare-gdpr-draft --json`.

---

## 6. Scarto Silenzioso AI, Anti-Spam, Blacklist & Spostamento Automatico in Spam (`tools/watcher/spam_blacklist.py`)

- **Esito esplicito per il `silent_worker` (`dismiss-event`)**: quando l'AI verifica un'email e scopre che non è una richiesta reale, non deve più chiamare `complete-task`:
  - `--kind false_positive`: marca `action="discard"`, `status="read"`, `wakeup_status="ai_discarded"` → **0 Toast, 0 badge Tray, email intatta in INBOX**.
  - `--kind commercial_spam`: marca `ai_spam_blocked` → **0 Toast, 0 badge**, aggiunge il mittente/dominio alla Blacklist (`<USER_ROOT>/config/email_blacklist.json`) e sposta l'email nella cartella Spam IMAP (`email_tool.move_messages_to_folder(..., kind="spam")`).
  - Stessa distinzione nel batch AI Triage (`apply-triage --spam <ids>` vs `--discard <ids>`).
- **Granularità & Scudo Anti-Falso-Positivo**: blocca l'intero `@dominio` registrabile per domini aziendali dedicati (es. `@pagheonline.info`), ma **sempre solo l'indirizzo esatto** per provider consumer/condivisi/PEC (`gmail.com`, `libero.it`, `outlook.com`, `pec.it`, ecc.). **Mai** bloccare o spostare in Spam contatti in Rubrica, PEC, banche/SDI/FatturaPA, `own_domains` o mittenti in Whitelist.
- **Spostamento a 0 token & Cold-Outreach Italiano**: Step A1 intercetta la Blacklist a 0 token e sposta automaticamente in Spam; inoltre `_ITALIAN_COLD_OUTREACH_RE` blocca proposte commerciali B2B italiane (*"chiedo autorizzazione per poterle inviare un preventivo... risponda SI"*) prima di Step B.
- **Controllo & Ripristino 1-Clic**: sezione **Anti-Spam & Blacklist** in *Impostazioni Back-Office* (`bo_open_settings(section="antispam")`) con elenco Blacklist, Whitelist e registro `spam_quarantine` (con pulsante **Ripristina in Posta in Arrivo** via `email_tool.restore_message_from_spam`), più pulsante rapido **Spam & Blocca** nel Centro Notifiche.

---

## 9. Gestione Mailing List & Diffida GDPR Art. 21 (`mailing_list_manager.py`)

- **Motore & Sensore**: `tools/mailing_list_manager.py` (DB `<USER_ROOT>/data/mailing_lists.sqlite`, config `<USER_ROOT>/config/mailing_list_config.json`) + `tools/watcher/sensors/mailing_list_sensor.py` (riepilogo giornaliero 0-token) + `tools/mailing_list_browser.cjs` (disiscrizione Tier 3 incognito su `ChromeBackOffice :9223`).
- **Cascata 3 Tier**: `Tier 1` RFC 8058 One-Click POST -> `Tier 2` `mailto:` allineato al dominio -> `Tier 3` browser isolato incognito (stop immediato su CAPTCHA/login wall).
- **Diffida GDPR Art. 21 (Disattiva di default)**: `gdpr_notice_enabled: false` di default (attivabile in *Impostazioni Back-Office*). Quando abilitata, `python tools/mailing_list_manager.py prepare-gdpr-draft --id <ID>` (o azione UI `prepare_gdpr_draft`) genera una bozza sicura `.eml` (`X-Unsent: 1`) in `<USER_ROOT>/runtime/bozze_email/` senza mai inviare automaticamente.
- **CLI rapida**: `status`, `scan-recent --days 30`, `digest-preview`, `run-approved`, `prepare-gdpr-draft --id <ID>`.
