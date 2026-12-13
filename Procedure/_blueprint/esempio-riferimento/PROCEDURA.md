# 📘 QUICKBOOT: Procedura Esempio di Riferimento (`esempio-riferimento`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Blueprint Esempio (Dual-Repo Fratelli + Fallback `./utente/`)  
> 📍 **Percorso**: `Procedure/_blueprint/esempio-riferimento/PROCEDURA.md` | **ID**: `PROC-EX`  
> 🗂️ **Modulo**: `PROCEDURA.md`, [`config_esempio.json`](config_esempio.json), [`esegui_esempio.py`](esegui_esempio.py), [`test_procedura.py`](test_procedura.py)

---

## 1. 🎯 Trigger & Smistamento Intento
Modello canonico conforme al **Blueprint Standard v2.0** per la creazione e l'allineamento di nuove `PROC-xxx-*` utente (sia nel repo fratello `back-office-utente-<nome>/procedure/PROC-xxx-<slug>/` sia nel fallback locale `utente/procedure/PROC-xxx-<slug>/`), con risoluzione dinamica di `ENGINE_ROOT` e `tools/workspace_paths.py`.
- **Caso A — Esecuzione Analisi / Report Standard**: esegui subito i comandi della **Sezione 3**.
- **Caso B — Operazioni di Scrittura (`mutate`) o Regole Estese**: leggi on-demand 👉 [`sotto-procedure/modifiche-e-scrittura.md`](sotto-procedure/modifiche-e-scrittura.md).

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **Regola SILENTE**: omettere se le condizioni non scattano. **Regola EVIDENZA ASSOLUTA**: anteporre in cima alla risposta se attivo:
> ```markdown
> > [!IMPORTANT]
> > ### 🚨 PROMEMORIA ATTIVO: [TITOLO AVVISO]
> > - **Condizione rilevata**: [Descrizione trigger]
> > - 👉 **Azione Operativa Richiesta**: [Azione]
> ```

| Trigger ID | Condizione / Criterio di Scatto | Azione Operativa Richiesta |
| :--- | :--- | :--- |
| **`TRIG-EX-01`** | **Soglia Valori Critici**: record oltre `soglia_alert` definita in `config_esempio.json`. | Banner in testa segnalando gli elementi critici rilevati prima di qualsiasi scrittura. |

## 3. ⚡ Comandi CLI Quickboot
```powershell
# Report standard a 2 sezioni
python "Procedure/_blueprint/esempio-riferimento/esegui_esempio.py"

# Output strutturato JSON per pipeline/test (include risoluzione workspace Dual-Repo/fallback)
python "Procedure/_blueprint/esempio-riferimento/esegui_esempio.py" --json
```
