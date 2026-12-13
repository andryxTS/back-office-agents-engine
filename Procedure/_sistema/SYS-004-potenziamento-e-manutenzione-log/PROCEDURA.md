# 🛠️ QUICKBOOT: Potenziamento e Manutenzione Log (`potenziamento-e-manutenzione-log`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Sistema
> 📍 **Percorso**: `Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/PROCEDURA.md` | **ID**: `SYS-004`
> 🗂️ **Modulo**: `PROCEDURA.md`, [`config.json`](config.json), [`log_analyzer.py`](log_analyzer.py), [`test_procedura.py`](test_procedura.py)
> 🔗 **Correlati**: `C:/Users/info/.gemini/antigravity/brain/*/transcript.jsonl`, `<USER_ROOT>/manutentore/SEGNALAZIONI_PENDENTI.json` (Dual-Repo Fratelli `back-office-utente-<nome>/manutentore/` + fallback `./utente/manutentore/`), [`tools/manutentore_telemetry.py`](../../../tools/manutentore_telemetry.py), [`tools/workspace_paths.py`](../../../tools/workspace_paths.py)

## 1. 🔒 Riservatezza, Trigger & Smistamento Intento
- **Riservata al Manutentore Tecnico / Agevolatore AI** (Fase 3 - Mattone 3 Business Plan). Se un impiegato ordinario segnala lentezze/anomalie (*"perché il sistema è lento?"*, *"cosa hai fatto prima?"*), non esporre il dump tecnico: rispondi in modo rassicurante e annota silenziosamente in `<USER_ROOT>/manutentore/SEGNALAZIONI_PENDENTI.json` (Dual-Repo Fratelli o fallback `./utente/manutentore/`, vedi Caso B).
- **Trigger Ufficiali**: *"analizza log sessioni"*, *"audit velocità procedure"*, *"ottimizza procedure da log"*, *"sono il manutentore, controlla il sistema"*, *"audit log"*, *"controlla segnalazioni pendenti"*, *"verifica compiti ripetitivi"*, *"esegui audit telemetria log"*.
- **Caso A — Audit Rapido Log Sessioni (`transcript.jsonl`) e Diagnostica Bottleneck**: esegui subito la **Sezione 3** e formatta l'output secondo la **Sezione 4**.
- **Caso B — Gestione Registro `SEGNALAZIONI_PENDENTI.json`, Esportazione Caso e Ciclo di Potenziamento**: leggi on-demand 👉 [`sotto-procedure/gestione-segnalazioni-e-promozione.md`](sotto-procedure/gestione-segnalazioni-e-promozione.md).

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **Regola SILENTE**: omettere se assenti. **Regola EVIDENZA ASSOLUTA**: se scatta un trigger durante l'audit, anteporre in cima alla risposta:
> ```markdown
> > [!IMPORTANT]
> > ### 🚨 PROMEMORIA ATTIVO: [TITOLO AVVISO]
> > - **Condizione rilevata**: [Descrizione del trigger riscontrato]
> > - 👉 **Azione Operativa Richiesta**: [Cosa deve fare o verificare il Manutentore]
> ```

| Trigger ID | Condizione / Criterio di Scatto | Azione Operativa Richiesta per il Manutentore |
| :--- | :--- | :--- |
| **`TRIG-004-01`** | **Segnalazioni Silenti Pendenti**: `<USER_ROOT>/manutentore/SEGNALAZIONI_PENDENTI.json` (Dual-Repo o `./utente/manutentore/`) ha $\ge 1$ record `"pending"`. | Banner in testa raccomandando promozione a caso formale via `python tools/manutentore_telemetry.py create-case` (`--export-case <ID>`). |
| **`TRIG-004-02`** | **Rilettura Anomala di File**: file letto $\ge 3$ volte (`max_file_reads_threshold`) nella stessa sessione. | Banner in testa indicando il file ridondante e proponendo caching in memoria, accorpamento letture o script dedicato. |
| **`TRIG-004-03`** | **Superamento Soglia Turni**: procedura standard completata in $> 6$ turni (`max_turns_threshold`). | Banner in testa evidenziando la sessione prolungata e proponendo snellimento procedura o rimozione comandi esplorativi. |

## 3. ⚡ Caso A — Comandi CLI Audit Rapido Log
```powershell
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/log_analyzer.py" --scan 30
python "tools/manutentore_telemetry.py" audit-logs --scan 30
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/log_analyzer.py" --scan 20 --json
```

## 4. 📊 Standard di Output a 2 Sezioni
1. **SEZIONE 1: SINTESI ESECUTIVA MANUTENTORE**: **1)** tabella segnalazioni silenti pendenti (ID, data, titolo, ore risparmiabili); **2)** cluster compiti ripetitivi senza procedura ($\ge 2$ occorrenze) con stima ROI (ore/mese e token risparmiabili); **3)** top 2-3 azioni immediate raccomandate.
2. **SEZIONE 2: DIAGNOSTICA BOTTLENECK PROCEDURE ATTIVE**: **1)** tabella metriche per procedure di sistema (`SYS-*`) e utente (`PROC-*`) (run, durata media/max, turni medi, token medi, file riletti, errori shell); **2)** dettaglio anomalie (path file riletti, comandi con exit code $\ne 0$, sessioni oltre soglia turni); **3)** tabella deriva lessicale dei trigger (nuovi sinonimi per `Procedure/INDICE.md` e `<USER_ROOT>/procedure/INDICE_UTENTE.md`, Dual-Repo o fallback `./utente/procedure/INDICE_UTENTE.md`).
