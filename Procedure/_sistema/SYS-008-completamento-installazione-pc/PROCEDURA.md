# 🛠️ SYS-008 — Completamento Installazione & Riparazione PC (`completamento-installazione-pc`)

> 📐 **Blueprint Standard**: v2.0 | **Scope**: ENGINE (`Procedure/_sistema/`)  
> 🎯 **Trigger di Attivazione**: *"completa l'installazione"*, *"finisci il setup"*, *"ripara installazione"*, *"onboarding prima chat"*, *"configura questo PC"*, oppure il prompt copiato dallo Step 5 dell'Installer GUI (`Installa_BackOffice.cmd`).

> [!IMPORTANT]
> **Trigger Livello 2**:
> - `TRIG-INST-01` (`missing_steps` non vuoto in `audit --json`): esegui subito `repair --json` prima di iniziare l'onboarding account.
> - `TRIG-INST-02` (`prereq_*` mancante in `missing_steps`): installa il prerequisito mancante via `winget install --id <ID> -e --source winget --accept-package-agreements --accept-source-agreements --disable-interactivity` (o avvisa l'utente per Antigravity / login Google Drive).
> - `TRIG-INST-03` (`engine_branch == "main"`): **NON** attivare `AntigravityEngineAutoUpdate` (PC Manutentore).
> - `TRIG-INST-04` (`ready_for_onboarding == true`): passa immediatamente a [`Skills/SKILL_ONBOARDING_PRIMA_CHAT.md`](../../../Skills/SKILL_ONBOARDING_PRIMA_CHAT.md) (profilo `SYS-000`, Drive Mirror `SYS-007`, OAuth `:9223`, Email/PEC Vault, smoke test).
> - `TRIG-INST-05` (`checks.channels.presence_bridge_missing == true` oppure `checks.channels.presence_kv_missing == true`): segnala subito che manca il Ponte Cloudflare / KV (`BRIDGE_STATE_KV`) o che il Worker non risponde con `kv_configured: true`, e completa/ripara lo Step `6 / 2-bis` in [`Skills/SKILL_ONBOARDING_PRIMA_CHAT.md`](../../../Skills/SKILL_ONBOARDING_PRIMA_CHAT.md) (provisioning `--auto-kv` + verifica `bridge_presence_heartbeat` con `ok: true` e `kv_configured: true`, rieseguendo `git push` del repo utente se già collegato a GitHub) prima di attivare le 4 Automazioni Telegram.
> - `TRIG-INST-06` (`checks.google_oauth.gcp_oauth_complete == false`): **Progetto Google Cloud (GCP "In Produzione") da completare** su `ChromeBackOffice :9223` — necessario per abilitare le anteprime live Google Docs/Sheets (`:3016`) e il Sensore Calendario del Watcher (DND riunioni, Pre-Meeting Briefing, conflitti orari, tag `[AI]`/`#ai`) con token permanente a vita (`auth_gdocs.py` + `auth_gcalendar.py`).
> - `TRIG-INST-07` (`checks.channels.telegram_whitelist_missing == true`): **Bot Telegram senza contatti autorizzati!** `TELEGRAM_BOT_TOKEN` è presente ma `config/telegram_users.json` ha **0 ID in whitelist** (il bot ignorerà tutti i messaggi). Chiedi all'utente di premere **Avvia** (`/start`) nella chat del bot, poi esegui `python tools/telegram_users_manager.py auto-add-from-bot --json` (o `add-user --nome ... --id <ID> --role titolare`) seguito da `python tools/user_repo_git.py sync` se GitHub è già collegato.

---

## 🎯 Obiettivo
Permettere all'agente **Antigravity sul PC del cliente/amico** di completare o riparare in autonomia qualunque passaggio che l'Installer GUI (`Installa_BackOffice.cmd`) non ha potuto portare a termine, evitando interventi manuali dell'installatore, e poi accompagnare l'utente nella configurazione dei propri account.

---

## ⚡ Sequenza Operativa (3 Fasi)

### Fase 1 — Audit Completo Read-Only (1 Comando)
Esegui sempre questo controllo iniziale (funziona anche se `requirements.txt` non è ancora stato installato):
```powershell
python "Procedure/_sistema/SYS-008-completamento-installazione-pc/verify_and_complete_setup.py" audit --json
```
Interpreta il JSON restituito:
- Se `ready_for_onboarding` è `true`: informa l'utente in 1 riga che l'ambiente Windows è completo e passa subito alla **Fase 3**.
- Se `missing_steps` non è vuoto: procedi alla **Fase 2**.

### Fase 2 — Riparazione / Completamento Automatico
1. Se tra `missing_steps` compare `user_repo`, chiedi all'utente lo **slug** breve (es. `mario`, `studio-bianchi`) oppure usa quello già indicato in chat.
2. Esegui la riparazione idempotente (aggiungi `--slug <slug>` solo se `user_repo` è mancante):
   ```powershell
   python "Procedure/_sistema/SYS-008-completamento-installazione-pc/verify_and_complete_setup.py" repair --json
   ```
3. Se tra `missing_steps` erano presenti prerequisiti di sistema (`prereq_git`, `prereq_node`, `prereq_ahk`, `prereq_chrome`, `prereq_gdrive`), installali via `winget` e poi rilancia `repair --json`.
4. Riesegui `audit --json` per confermare che tutti i componenti siano verdi (`ready_for_onboarding: true`, incluso `chrome_devtools_mcp` in `~/.gemini/config/mcp_config.json`; se è appena stato installato, avvisa l'utente che può ricaricare gli MCP da **Plugins → Installed → MCP Servers** o usare subito il fallback Playwright CDP `:9223`).
5. Se `windows.antigravity_run_in_bg` è `false`, ricorda gentilmente all'utente di attivare **Run in background**, **Keep computer awake** e **invio immediato dei messaggi (non in coda)** in **Settings → Preferences → General**, e la **Modalità Turbo** in **Settings → Agent → Permissions**.

### Fase 3 — Onboarding Account & Canali
Una volta completata la parte tecnica, leggi e segui [`Skills/SKILL_ONBOARDING_PRIMA_CHAT.md`](../../../Skills/SKILL_ONBOARDING_PRIMA_CHAT.md):
1. Profilo aziendale (`SYS-000`).
2. Google Drive Mirror & cartelle di lavoro (`SYS-007`).
3. **Account Google (Plugin Ufficiali + GCP "In Produzione" OBBLIGATORIO) & App Password Gmail su `ChromeBackOffice :9223`**: verifica che `chrome-devtools-mcp` sia attivo (o usa Playwright CDP `:9223` come fallback; **VIETATO `computer-use`** sul browser). Guida l'utente ad attivare i **plugin ufficiali Google Workspace** (`gmail`, `gcalendar`, `gdrive`, `gdocs`, `gsheets`) da **Plugins → Marketplace** / `<plugin-card>` con 1 clic *"Sign in with Google"*. Poi verifica `checks.google_oauth.gcp_oauth_complete`: se è `false`, esegui il **Playbook GCP "In Produzione"** su `ChromeBackOffice :9223` (salva `client_secret.json` in `%APPDATA%\backoffice\oauth\`, lancia `auth_gdocs.py` per anteprime live GDocs/GSheets/Drive `:3016` e `auth_gcalendar.py` per il Sensore Calendario del Watcher). Se usa una casella `@gmail.com` per l'Email Watcher a 0 token, apri `myaccount.google.com/apppasswords` per verificare la 2FA e generare la **Password per le app** a 16 caratteri (senza mai stamparla in chat).
4. Email aziendale / PEC nel Vault cifrato.
5. Opzionali: Bot Telegram + verifica live Ponte Cloudflare KV (`BRIDGE_STATE_KV`), WhatsApp/Telegram Web, backup GitHub repo utente, plugin opzionali.
6. Smoke test finale live.
