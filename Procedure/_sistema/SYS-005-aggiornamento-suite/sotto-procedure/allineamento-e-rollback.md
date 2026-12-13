# ⏪ SOTTO-PROCEDURA: Allineamento Strutturale & Rollback (`SYS-005`)

> 📍 **Percorso**: `Procedure/_sistema/SYS-005-aggiornamento-suite/sotto-procedure/allineamento-e-rollback.md` | **Quickboot**: [`../PROCEDURA.md`](../PROCEDURA.md)

---

## 1. ⏪ Comandi di Rollback da `<USER_ROOT>/backups/`

In caso di anomalie o modifiche indesiderate sulle procedure personalizzate post-aggiornamento, il rollback ripristina esclusivamente `procedure/`, `config/` e `AGENTS.md` dentro `<USER_ROOT>` (`back-office-utente-<nome>/` in Dual-Repo Fratelli oppure `./utente/` in monorepo fallback), **senza toccare il `.git` del repository utente**:

```powershell
# Ripristina l'ultimo backup creato (procedure/, config/, AGENTS.md) da <USER_ROOT>/backups/
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" rollback --backup latest

# Oppure ripristina uno snapshot specifico (specificando eventualmente --user-root)
python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" --user-root "..\back-office-utente-sergon" rollback --backup suite_update_20261114_214000
```

## 2. 🛠️ Gestione Gap Strutturali Manuali (`🔴 GAP STRUTTURALE`)

Quando l'audit rileva gap che richiedono logica applicativa (es. assenza di `--json`, `sys.stdout.reconfigure(encoding="utf-8")`, `test_procedura.py` mancante, `PROCEDURA.md > 6 KB`, oppure `MISSING_ENGINE_ROOT_RESOLVER` per script `.py` nel repo utente fratello che importano `tools` senza resolver dinamico `ENGINE_ROOT` / `BACKOFFICE_ENGINE_DIR`), il manutentore deve:
1. Aprire il riferimento canonico [`Procedure/_blueprint/esempio-riferimento/PROCEDURA.md`](../../../_blueprint/esempio-riferimento/PROCEDURA.md) e [`DIRETTIVE_PROCEDURE.md`](../../../_blueprint/DIRETTIVE_PROCEDURE.md);
2. Adeguare il file Python / test nella cartella `<USER_ROOT>/procedure/PROC-xxx-<slug>/` (in Dual-Repo usare il resolver dinamico `ENGINE_ROOT` / `BACKOFFICE_ENGINE_DIR` di `DIRETTIVE_PROCEDURE.md`, senza toccare il `.json` dei dati cliente);
3. Verificare con `python "<USER_ROOT>/procedure/PROC-xxx-<slug>/test_procedura.py"` e rilanciare `suite_updater.py audit`.
