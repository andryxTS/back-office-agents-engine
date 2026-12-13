# ✏️ SOTTO-PROCEDURA: Modifiche, Scrittura e Validazioni (`esempio-riferimento`)

> 📍 **Percorso**: `Procedure/_blueprint/esempio-riferimento/sotto-procedure/modifiche-e-scrittura.md` | **Quickboot**: [`../PROCEDURA.md`](../PROCEDURA.md)

---

## 1. 🔒 Protocollo Scritture Deterministiche a 2 Fasi (Preview ➔ Conferma ➔ Mutate)

Tutte le procedure che alterano database, profili o documenti devono seguire questo schema:
1. Risolvere dinamicamente `ENGINE_ROOT` e usare `tools.workspace_paths` (`get_user_config_dir()`, `get_user_data_dir()`, `get_user_backups_dir()`) per operare sul repo utente attivo (`back-office-utente-<nome>/` o fallback `./utente/`).
2. Eseguire lo script in sola lettura (`dry-run` / `status`) e mostrare l'anteprima delle modifiche all'utente.
3. Attendere la conferma esplicita (oppure procedere solo su operazioni non distruttive autorizzate).
4. Creare sempre un backup `.bak` del file modificato prima della scrittura atomica `.tmp` + `os.replace`.

```powershell
# Esempio di esecuzione mutazione sicura
python "Procedure/_blueprint/esempio-riferimento/esegui_esempio.py" --dry-run
```
