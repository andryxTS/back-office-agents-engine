# ⚙️ SOTTO-PROCEDURA: Architettura System Skills `<skills>`, Adattamenti Semantici Linux & Sanitizzazione YAML (`SYS-002`)

> 📍 **Percorso**: `Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/sotto-procedure/architettura-adattamenti-linux.md` | **Quickboot**: [`../PROCEDURA.md`](../PROCEDURA.md)

---

## 1. 🧠 Iniezione Nativa a Turno 0 nel System Prompt (`<skills>`)

Nella Sandbox Linux Remota, i file `AGENTS.md` e `GEMINI.md` su disco **non vengono iniettati automaticamente** nel System Prompt a Turno 0. Al contrario, il campo `description` di ogni skill registrata con `save_skill` in Antigravity viene **iniettato integralmente nel blocco `<skills>` del System Prompt** fin dall'avvio di qualsiasi agente o subagente, a **zero chiamate tool** (`view_file` o `lookup_skill` non necessari) e **zero duplicazioni nel contesto**.

```mermaid
flowchart LR
    A["Google Drive Live\n(AGENTS.md Globale)"] -->|gdrive download| C["sincronizza_regole.py\n(tools/workspace_paths.py)"]
    B["Root Engine\n(AGENTS.md Progetto)"] -->|lettura locale| C
    U["Repo Fratello Utente\nback-office-utente-<nome>/AGENTS.md"] -->|auto-load Antigravity / fallback ./utente/| E["System Prompt <skills> & <user_rules>\n(Iniezione Nativa Turno 0)"]
    C -->|Adattamento Linux| D["remote_config/system_skills/\nglobal-agent-rules & project-agent-rules"]
    D -->|save_skill overwrite=True| E
```

---

## 2. 🔧 Regole di Adattamento Semantico Windows ➔ Linux (`sincronizza_regole.py`)

Lo script risolve `<ENGINE_ROOT>` e `<USER_ROOT>` tramite `tools/workspace_paths.py` (`get_engine_root()`, `get_user_root()`, `is_external_user_repo()`, con fallback al calcolo relativo), imposta `ANTIGRAVITY_APP_DATA_DIR=/tmp/antigravity` per evitare errori `chmod` sul mount condiviso `/shared/user/.gemini`, legge i dizionari da `config_sync.json` ed esegue:

1. **Su `AGENTS.md` Globale (da Drive `1lx5ijTZn2yzTqkSQEwDexn0LfDNBbRbX`) ➔ `remote_config/AGENTS_REMOTE_GLOBAL.md` ➔ `remote_config/system_skills/global-agent-rules/SKILL.md`**:
   - Converte i percorsi Windows (`C:\Users\info\...`, `d:\Documenti\Sviluppo\back-office-agents-suite\`, `D:\Documenti\Sviluppo\back-office\`) nei corrispondenti percorsi POSIX della sandbox (`/home/antigravity/...`, `/home/antigravity/back-office/...`);
   - Converte i cmdlet PowerShell (`powershell -Command`, `Get-CimInstance`, `Stop-Process`, `Start-Process`) negli equivalenti `/bin/bash` (`bash -c`, `ps aux`, `pkill`, `bash &`);
   - Rimuove la regola Windows "Daily Scratch Cache" e tutti gli ordini di rileggere `AGENTS.md` da disco, sostituendoli con il vincolo di **Zero File Reads** (poiché le regole sono già iniettate nel blocco `<skills>`);
   - Inserisce l'*Eccezione di Efficienza Deterministica* per l'esecuzione diretta dei task procedurali atomici (`Procedure/_sistema/` & `<USER_ROOT>/procedure/`).

2. **Su `AGENTS.md` di Progetto (`<ENGINE_ROOT>/AGENTS.md`) ➔ `remote_config/AGENTS_REMOTE_PROJECT.md` ➔ `remote_config/system_skills/project-agent-rules/SKILL.md`**:
   - Applica i `path_replacements` configurati in `config_sync.json`, rimuove l'avviso iniziale per agenti remoti e i blocchi esclusivi del desktop Windows GUI (demoni `:3016`, `:3055`, script AutoHotkey `.ahk`, finestre docked `open_doc.py` e task `schtasks`), sostituendoli con la direttiva di *Operatività Headless su Documenti e Cloud*;
   - **Gestione Dual-Repo Fratelli in Remoto Linux (`/home/antigravity/<owner>/back-office-agents-suite/` + `/home/antigravity/<owner>/back-office-utente-<nome>/`)**:
     - Se `is_external_user_repo()` è `True`, documenta nell'intestazione che il repository utente fratello (`back-office-utente-<nome>/`) è attivo e che il suo `AGENTS.md` viene **già caricato automaticamente da Antigravity** dal secondo repo / workspace utente; sostituisce il riferimento legacy `@[Profilo e Procedure Utente](utente/AGENTS.md)` con il puntamento informativo al repo utente attivo;
     - Se nessun repo fratello è presente (`is_external_user_repo()` è `False`), preserva integralmente il riferimento `@[Profilo e Procedure Utente](utente/AGENTS.md)` per mantenere operativo al 100% il fallback locale `./utente/`;
   - **Iniezione Automatica Notifiche Inter-Agente (`<USER_ROOT>/notifiche/*.md`)**: legge gli eventuali file non vuoti in `<USER_ROOT>/notifiche/` (`notifica_bacheca_agente_remoto.md`, `notifica_bacheca_agente_locale.md`) e li inietta automaticamente dentro `remote_config/AGENTS_REMOTE_PROJECT.md` e nella System Skill `project-agent-rules/SKILL.md`, rendendo visibili le notifiche pendenti al Turno 0 senza letture extra su disco.
   - **Supporto Flag `--pull-user`**: esegue automaticamente il `git pull` sul repository utente fratello (`<USER_ROOT>`) prima di rigenerare `AGENTS_REMOTE_PROJECT.md` e `project-agent-rules/SKILL.md`, assicurando che le ultime notifiche e configurazioni utente (es. `telegram_users.json`) siano già aggiornate.
   - Preserva integralmente l'architettura Hub & Spoke, il catalogo `Procedure/_sistema/` (`SYS-000`, `SYS-002`, `SYS-004`, `SYS-005`), le procedure utente in `<USER_ROOT>/procedure/` (`PROC-*`), le regole Email (*Bozze Sicure*), Google Calendar e la governance `Manutentore/` / `<USER_ROOT>/manutentore/`.

3. **Sanitizzazione Frontmatter YAML (`build_skill_markdown`)**:
   - Sostituisce i separatori orizzontali `---` con `===` e codifica le righe vuote come `  .` con indentazione costante a 2 spazi affinché il parser YAML di Antigravity carichi l'intero documento nel campo `description: |` senza troncamenti o errori di sintassi.
