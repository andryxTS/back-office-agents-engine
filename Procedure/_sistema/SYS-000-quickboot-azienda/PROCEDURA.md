# 🚀 QUICKBOOT: Onboarding & Quickboot Azienda (`quickboot-azienda`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Sistema
> 📍 **Percorso**: `Procedure/_sistema/SYS-000-quickboot-azienda/PROCEDURA.md` | **ID**: `SYS-000`
> 🗂️ **Modulo**: `PROCEDURA.md`, [`config_schema.json`](config_schema.json) (Draft 7), [`quickboot_manager.py`](quickboot_manager.py), [`test_procedura.py`](test_procedura.py)
> 🏛️ **Workspace (`<USER_ROOT>`)**: `<USER_ROOT>/config/profilo_azienda.json` (**schema v2.0**, source of truth), `PROFILO_AZIENDA.md`, `config/local_machine.json` (gitignored: mount macchina `work://` e opzionale `nas://` = `null`) e `<USER_ROOT>/archivi/` (`manifest.json` + `rubrica_contatti.json`). Risolto da [`tools/workspace_paths.py`](../../../tools/workspace_paths.py) (Dual-Repo `back-office-utente-<nome>/`, `BACKOFFICE_USER_DIR`, `--user-root` o fallback `./utente/`).
> 🧩 **Schema `profilo_azienda` v2.0** *(zero alias duplicati)*: `meta`, `anagrafica`, `coordinate_bancarie`, `canali_comunicazione`, `ecosistema_software`, `archivi_e_integrazioni`, `percorsi_locali`.

## 1. 🎯 Trigger & Smistamento Intento
Attivare `SYS-000` per: onboarding PMI (Mattone 1, incl. bootstrap `<USER_ROOT>/archivi/`), diagnostica canali (PEC, Email, Calendario, Rubrica, NAS, Cassetto Telegram), modifica dati fiscali/bancari (IBAN, P.IVA, CF, Sede, SDI, Ragione Sociale), migrazione profilo a v2.0 o Lazy-Discovery Just-in-Time.
- **Caso A — Diagnostica (`status`), Lettura (`show`), Migrazioni (`migrate-v2`, `migrate-local-paths`), Mount Locali (`local-paths show|set`), Email (`list-email-accounts`), Archivi (`archivi_manager.py init`) e Lazy-Discovery (`check-domain`)**: esegui subito le **Sezioni 3 e 4**.
- **Caso B — Modifica Dati Anagrafici/Canali (`set`), Gestione Caselle Email/PEC Multi-Account (`add-email-account` / `remove-email-account`, solo metadati; segreti nel Vault `secrets.enc`), Setup Telegram, Validazioni Matematiche e Integrazioni**: leggi on-demand 👉 [`sotto-procedure/modifica-profilo-e-validazioni.md`](sotto-procedure/modifica-profilo-e-validazioni.md).

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **Regola SILENTE**: omettere se le condizioni non scattano. **Regola EVIDENZA ASSOLUTA**: se scatta un trigger, anteporre in cima alla risposta:
> ```markdown
> > [!IMPORTANT]
> > ### 🚨 PROMEMORIA ATTIVO: [TITOLO AVVISO]
> > - **Condizione rilevata**: [Descrizione del trigger riscontrato]
> > - 👉 **Azione Operativa Richiesta**: [Cosa deve fare o verificare l'utente/operatore]
> ```

| Trigger ID | Condizione / Criterio di Scatto | Azione Operativa Richiesta |
| :--- | :--- | :--- |
| **`TRIG-BOOT-01`** | **Anagrafica Fiscale Incompleta/Invalida**: P.IVA, CF o IBAN `[NON CONFIGURATO]` o check matematico fallito. | Banner in testa: vietato emettere FatturaPA, Preventivi o SEPA con dati invalidi; indicare il campo da rettificare. |
| **`TRIG-BOOT-02`** | **Canale PEC Non Configurato**: richiesta PEC ma `canali_comunicazione.pec.indirizzo` o `stato` non configurato. | Banner in testa: generabili solo bozze locali; proporre registrazione PEC aziendale. |
| **`TRIG-BOOT-03`** | **Percorso Risorsa Non Raggiungibile**: path `nas_archivio`, `rubrica` o `scansioni_inbox` inesistente su disco/rete. | Banner in testa: specificare il path mancante e invitare a verificare mount SMB o cartella locale. |
| **`TRIG-BOOT-04`** | **Modifica Dati Critici Senza Conferma**: richiesta di sovrascrivere IBAN principale o P.IVA già validati. | Bloccare modifica, mostrare vecchio vs nuovo valore (con esito validazione) e attendere conferma esplicita prima di `set`. |

## 3. ⚡ Caso A — Comandi Diagnostica, Migrazione v2.0, Onboarding Archivi & Check Dominio
```powershell
# 1. STATO, PROFILO, MIGRAZIONI & MOUNT LOCALI (config/local_machine.json)
#    Opzionale: --user-root "<percorso>" (o env BACKOFFICE_USER_DIR) per target esplicito
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py status [--json]
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py show [--json]
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py migrate-v2
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py migrate-local-paths
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py local-paths show|set

# 2. ONBOARDING NUCLEO ARCHIVI UNIVERSALI (<USER_ROOT>/archivi/: manifest.json + rubrica_contatti.json)
python tools/archivi_manager.py init [--json]

# 3. CHECK RAPIDO DOMINIO (pec, rubrica, nas, iban, email, calendario, scansioni)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py check-domain pec
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py check-domain rubrica
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py check-domain nas
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py check-domain iban

# 4. ELENCO CASELLE EMAIL/PEC MULTI-ACCOUNT (solo metadati, zero password)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py list-email-accounts
```

## 4. 🔍 Protocollo di Lazy-Discovery Discreto (Just-in-Time)
Quando un task richiede una risorsa esterna: **1)** esegui `check-domain <dominio>`; **2)** se `"configured": true` procedi; se `"configured": false` opera in **Best-Effort** sui dati locali disponibili senza blocchi sterili, spiega cosa manca se indispensabile e accoda in calce `lazy_footer_note`:
```markdown
> 💡 **Nota di Setup (SYS-000)**: Se vuoi, possiamo collegare la casella PEC aziendale (tramite la procedura di configurazione SYS-000) così in futuro troverò i dati in automatico.
```
