# 🔄 SOTTO-PROCEDURA: Gestione Segnalazioni Silenti e Ciclo di Promozione a Procedura (`SYS-004`)

> 📍 **Percorso**: `Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/sotto-procedure/gestione-segnalazioni-e-promozione.md` | **Quickboot**: [`../PROCEDURA.md`](../PROCEDURA.md)
> 🗂️ **Registro**: `<USER_ROOT>/manutentore/SEGNALAZIONI_PENDENTI.json` *(Dual-Repo Fratelli `back-office-utente-<nome>/manutentore/` o fallback `./utente/manutentore/`)* | **Telemetria**: [`../../../../tools/manutentore_telemetry.py`](../../../../tools/manutentore_telemetry.py)

---

## 1. 📝 Comandi CLI Gestione Segnalazioni Silenti (`SEGNALAZIONI_PENDENTI.json`)

```powershell
# 1. Visualizza tutte le segnalazioni silenti in stato "pending"
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/log_analyzer.py" --pending

# 2. Registra silenziosamente una nuova segnalazione (es. su anomalia o task ripetitivo rilevato con impiegato ordinario)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/log_analyzer.py" --add-pending `
    --title "Estrazione bolle di carico PDF" `
    --desc "L'impiegato inserisce a mano le bolle cartacee scannerizzate" `
    --prompt "Estrai le bolle del fornitore IdroTermica"

# 3. Esporta il payload strutturato di una segnalazione pronto per create-case
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/log_analyzer.py" --export-case "SIG-20261112-01"
```

---

## 2. 🚀 Protocollo di Debriefing e Ciclo di Potenziamento a Colpo Sicuro

```mermaid
flowchart TD
    A["Esecuzione audit-logs (SYS-004)"] --> B{"Rilevate anomalie o task ripetuti?"}
    B -->|"Task ripetuto >= 2 volte o Segnalazione Pending"| C["Esporta payload (--export-case) e crea Caso (create-case)"]
    B -->|"Bottleneck su PROC/SYS esistente"| D["Ottimizza script dedicato o aggiungi cache"]
    B -->|"Deriva lessicale trigger"| E["Aggiungi sinonimo in INDICE_UTENTE.md / INDICE.md"]
    C --> F["Collaudo ed eventuale promozione (promote-to-proc)"]
    D --> G["Verifica test unitari procedura (test_procedura.py)"]
    E --> H["Allineamento documentale"]
    F & G & H --> I["Check-up completato con successo"]
```

### Azioni Operative Post-Audit per il Manutentore:
1. **Promozione Compiti Ripetitivi ($\ge 2$ occorrenze) o Segnalazioni Pendenti (`TRIG-004-01`)**:
   - Esporta il payload con `--export-case "<ID>"`;
   - Registra formalmente il caso tramite `python tools/manutentore_telemetry.py create-case`;
   - Sviluppa/collauda lo script deterministico e promuovilo a procedura ufficiale utente (`<USER_ROOT>/procedure/PROC-xxx-*`, Dual-Repo Fratelli o fallback `./utente/procedure/`) con `promote-to-proc`.
2. **Risoluzione Bottleneck su Procedure Consolidate (`TRIG-004-02`, `TRIG-004-03`)**:
   - Se un file viene riletto $\ge 3$ volte (`max_file_reads_threshold`), introduci caching in memoria, accorpa le letture o sposta l'estrazione nello script Python dedicato;
   - Se una procedura supera i 6 turni (`max_turns_threshold`), snellisci il Quickboot `PROCEDURA.md` eliminando comandi esplorativi intermedi e verifica la tenuta con `test_procedura.py`.
3. **Allineamento Deriva Lessicale**:
   - Aggiungi i nuovi sinonimi/espressioni reali rilevati nei prompt degli impiegati nella colonna Trigger di `<USER_ROOT>/procedure/INDICE_UTENTE.md` (Dual-Repo o fallback `./utente/procedure/INDICE_UTENTE.md`) oppure `Procedure/INDICE.md` per le procedure di sistema.
