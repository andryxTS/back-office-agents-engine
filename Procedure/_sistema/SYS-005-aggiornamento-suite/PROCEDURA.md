# 🔄 QUICKBOOT: Aggiornamento & Allineamento Suite (`aggiornamento-suite`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Sistema  
> 📍 **Percorso**: `Procedure/_sistema/SYS-005-aggiornamento-suite/PROCEDURA.md` | **ID**: `SYS-005`  
> 🗂️ **Modulo**: `PROCEDURA.md`, [`config_update.json`](config_update.json), [`suite_updater.py`](suite_updater.py), [`test_procedura.py`](test_procedura.py)  
> 🏛️ **Riferimenti**: [`Procedure/_blueprint/blueprint_manifest.json`](../../_blueprint/blueprint_manifest.json), [`DIRETTIVE_PROCEDURE.md`](../../_blueprint/DIRETTIVE_PROCEDURE.md), `tools/workspace_paths.py`, `<USER_ROOT>/backups/`

---

## 1. 🎯 Trigger & Smistamento Intento
Riservata al **Manutentore / Agevolatore AI**. Attivare quando si chiede: *"aggiorna la suite"*, *"aggiornamento della suite"*, *"verifica allineamento procedure"*, *"esegui pull e allinea procedure"*, *"audit blueprint procedure"*, *"ripristina backup aggiornamento"*, *"fai commit e push"*, *"pubblica la release"*, *"fai merge con release"*, *"pubblica le ultime modifiche"*.
- **Architettura Dual-Repo Fratelli + Fallback `./utente/`**: `tools/workspace_paths.py` risolve separatamente **`engine_root`** (`back-office-agents-suite/`) e **`user_root`** (`back-office-utente-<nome>/`, `BACKOFFICE_USER_DIR`, `--user-root`, oppure fallback `./utente/`).
  - **`git pull --ff-only` opera SOLO su `engine_root`** sul **branch attivo locale** (`main` sul PC manutentore, `release` sui PC clienti): non tocca mai il `.git` del repository utente. Per l'auto-pull giornaliero invisibile su `release` e la pubblicazione da `main` ➔ `release` usare `tools/engine_auto_update.py`.
  - **Audit, backup (`<USER_ROOT>/backups/`), allineamento e rollback operano su `<USER_ROOT>`** (`procedure/PROC-xxx-*`, `AGENTS.md`, `procedure/INDICE_UTENTE.md`, con verifica risoluzione dinamica `ENGINE_ROOT` / `BACKOFFICE_ENGINE_DIR` nei `.py` esterni).
- **Caso A — Audit / Aggiornamento Engine + Backup + Allineamento Utente**: esegui subito la **Sezione 3**.
- **Caso B — Dettagli Allineamento Avanzato, Gap Strutturali Manuali o Rollback**: leggi on-demand 👉 [`sotto-procedure/allineamento-e-rollback.md`](sotto-procedure/allineamento-e-rollback.md).
- **Caso C — Commit/Push su `main` e Pubblicazione `main` ➔ `release` (Zero Terminale all'Umano)**: l'agente esegue tutto autonomamente. Per *"fai commit e push"*: verifica `git status` e branch `main`, fa `git add` mirato + `git commit` + `git push origin main`. Per *"pubblica la release"* / *"fai merge con release"*: esegue `python tools/engine_auto_update.py publish --dry-run --json` e poi `python tools/engine_auto_update.py publish --json` (**mai `git checkout release` sul PC manutentore**).

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **Regola SILENTE**: omettere se le procedure sono già conformi e il pull è pulito. **Regola EVIDENZA ASSOLUTA**: se scatta un trigger, anteporre in cima alla risposta:
> ```markdown
> > [!IMPORTANT]
> > ### 🚨 PROMEMORIA ATTIVO: [TITOLO AVVISO]
> > - **Condizione rilevata**: [Descrizione trigger]
> > - 👉 **Azione Operativa Richiesta**: [Azione]
> ```

| Trigger ID | Condizione / Criterio di Scatto | Azione Operativa Richiesta per il Manutentore |
| :--- | :--- | :--- |
| **`TRIG-UPD-01`** | **Disallineamento Rilevato vs Blueprint**: `total_auto_fixable > 0` o `total_manual > 0`. | Backup automatico in `<USER_ROOT>/backups/` prima di toccare i file utente; applica auto-fix (path `procedure/` in Dual-Repo o `utente/procedure/` in fallback) e segnala eventuali gap manuali. |
| **`TRIG-UPD-02`** | **Pull Git Non Riuscito / Conflitto Engine**: `WARN_PULL_FAILED`. | Banner in testa prima di procedere; verificare file tracciati locali modificati in `engine_root` (`user_root` resta intatto). |
| **`TRIG-UPD-03`** | **Warning Compilazione `computer-use`**: `WARN_BUILD_FAILED_USING_PREBUILT`. | Non bloccante: il plugin utilizza automaticamente il binario paracadute precompilato `.agents/plugins/computer-use/bin/prebuilt/ComputerUseWorker.exe`. |

## 3. ⚡ Comandi CLI Quickboot (`suite_updater.py`)
```powershell
# 1. SOLO AUDIT (risolve ENGINE_ROOT e USER_ROOT; confronta <USER_ROOT>/procedure/ con Blueprint v2.0 senza modificare nulla)
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" audit

# 2. STATO + AUTO-BUILD & SYNC PLUGIN (verifica Blueprint, compila `computer-use` C#, rimuove `bg-desktop`, sincronizza `.agents/plugins/backoffice-suite/` -> `~/.gemini/config/plugins/backoffice-suite/`; usa `--dry-run` per sola simulazione)
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" status

# 3. AGGIORNAMENTO COMPLETO (git pull SOLO su Engine -> build `computer-use` -> sync plugin `backoffice-suite` -> backup in <USER_ROOT>/backups/ -> allineamento <USER_ROOT>; supporta `--dry-run`)
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" update

# 4. AGGIORNAMENTO SOLO LOCALE / DRY-RUN / TARGET UTENTE ESPLICITO (--skip-pull, --dry-run, --user-root o BACKOFFICE_USER_DIR)
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" update --skip-pull
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" update --dry-run --json
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" --user-root "..\back-office-utente-sergon" audit --json

# 5. AUTO-UPDATE ENGINE (stato protezione/task & pubblicazione manutentore main -> release senza git checkout)
python tools/engine_auto_update.py status --json
python tools/engine_auto_update.py publish --dry-run --json
```
