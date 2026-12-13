# 🔄 QUICKBOOT: Sincronizzazione Regole Globali e di Progetto (`sincronizzazione-regole-globali`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Sistema
> 📍 **Percorso**: `Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/PROCEDURA.md` | **ID**: `SYS-002`  
> ☁️ **Drive Live**: `https://drive.google.com/drive/folders/1lx5ijTZn2yzTqkSQEwDexn0LfDNBbRbX` (`1lx5ijTZn2yzTqkSQEwDexn0LfDNBbRbX`)  
> 🗂️ **Modulo**: `PROCEDURA.md`, [`config_sync.json`](config_sync.json), [`sincronizza_regole.py`](sincronizza_regole.py), [`test_procedura.py`](test_procedura.py)

## 1. 🎯 Trigger & Smistamento Intento
- **Trigger Espliciti**: *"aggiorna il file agents globale"*, *"sincronizza le regole globali"*, *"aggiorna regole da drive"*, *"allinea agents globale"*, *"sincronizza le regole di progetto"*, *"verifica se ci sono novità nelle regole globali"*.
- 🐧 **Trigger Automatico Obbligatorio su `git pull` (Sandbox Linux Remota)**: dopo ogni `git pull` (o `pull`) in remoto Linux, eseguire **automaticamente e senza chiedere conferma** `sincronizza_regole.py` + `save_skill` su `project-agent-rules`.
- **Caso A — Esecuzione Sincronizzazione Standard o Post-`git pull`**: esegui subito la **Sezione 3**.
- **Caso B — Architettura System Skills `<skills>`, Adattamenti Semantici Windows ➔ Linux e Sanitizzazione YAML**: leggi on-demand 👉 [`sotto-procedure/architettura-adattamenti-linux.md`](sotto-procedure/architettura-adattamenti-linux.md).

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **Regola SILENTE**: nessun banner se già allineato. **Regola EVIDENZA ASSOLUTA**: se scatta un trigger, anteporre in cima alla risposta:
> ```markdown
> > [!IMPORTANT]
> > ### 🚨 PROMEMORIA ATTIVO: [TITOLO AVVISO]
> > - **Condizione rilevata**: [Descrizione del trigger riscontrato]
> > - 👉 **Azione Operativa Richiesta**: [Cosa deve fare o verificare l'utente/operatore]
> ```

| Trigger ID | Condizione / Criterio di Scatto | Azione Operativa Richiesta |
| :--- | :--- | :--- |
| **`TRIG-SYNC-01`** | **Modifiche Applicate (`MODIFICHE APPLICATE`)**: differenza SHA-256 rilevata. | Banner in testa + invocazione immediata di `save_skill(skill_dir=..., overwrite=True)` prima di chiudere il turno. |
| **`TRIG-SYNC-02`** | **Errore Connettività / Auth Google Drive**: fallimento `gdrive readonly`. | Banner in testa indicando blocco Drive e verifica credenziali. |
| **`TRIG-SYNC-03`** | **Post-Pull Remoto Eseguito**: completato `git pull` in Sandbox Linux. | Banner in testa confermando riallineamento automatico di `project-agent-rules`. |

## 3. ⚡ Esecuzione in 2 Step Atomici

> ℹ️ **Risoluzione Canonica & Dual-Repo Fratelli (Remoto Linux)**: i comandi sotto vanno eseguiti dalla root dell'Engine (`<ENGINE_ROOT>`, risolta dinamicamente da `tools/workspace_paths.py` tramite `get_engine_root()`, tipicamente `/home/antigravity/<owner>/back-office-agents-suite/`). In configurazione **Dual-Repo Fratelli** (`/home/antigravity/<owner>/back-office-agents-suite/` + `/home/antigravity/<owner>/back-office-utente-<nome>/`), il file `AGENTS.md` del repository utente fratello è già caricato automaticamente da Antigravity dal secondo repo / workspace utente; `SYS-002` adatta l'`AGENTS.md` dell'Engine senza rompere il fallback locale `./utente/`.

### Flusso 1 — Sincronizzazione Completa (Standard)
1. **Step 1 — Script Deterministico** (zero script in `scratch/`, zero gerarchia L1 ➔ L2 ➔ L3):
   ```bash
   python3 Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/sincronizza_regole.py
   ```
   *(Flag: `--force` rigenera anche a parità di SHA-256; `--skills` sincronizza `skills/` da Drive; `--project-only` aggiorna solo regole progetto da `AGENTS.md` locale; `--json`).*
2. **Step 2 — Registrazione System Skills (`save_skill`)** (in parallelo se `MODIFICHE APPLICATE` o `--force`):
   - `save_skill(skill_dir="remote_config/system_skills/global-agent-rules", overwrite=True)`
   - `save_skill(skill_dir="remote_config/system_skills/project-agent-rules", overwrite=True)`
3. **Step 3 — Report**: mostra il box di stato (Sezione 1 stato sync + Sezione 2 SHA-256) e conferma la registrazione.

### Flusso 2 — Post-`git pull` Automatico in Remoto Linux
1. Esegui `git pull`.
2. Esegui `python3 Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/sincronizza_regole.py`.
3. Invoca `save_skill(skill_dir="remote_config/system_skills/project-agent-rules", overwrite=True)` e conferma nel report.
