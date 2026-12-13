# 📘 PROGETTO & PLAYBOOK DEMO: Motore Universale di Riconciliazione, Scadenziario & Solleciti Multi-Sorgente

> **Stato**: ✅ **MVP Implementato & Collaudato** (`34/34` unit test PASS, Google Sheet LIVE attivo su Drive, `:3016` operativo)  
> **Moduli Implementati**: `tools/reconciliation/` (Engine Universale) + `Demo_Sandbox_Riconciliazione/` (Sandbox Demo + `reset_demo.py`) + `tools/watcher/sensors/scadenziario_sensor.py` (Sensore Sidecar) + `tests/test_reconciliation_engine.py`  
> **Formula Demo Scelta**: **Opzione A** — Stessa azienda demo (`Nordica Servizi & Forniture S.r.l.`) eseguita dal vivo su **2 sorgenti completamente diverse** (*Profilo 1: Excel Locale + Banca CSV* vs *Profilo 2: Google Sheets LIVE su Drive + FatturePA XML/.p7m*).

### ⚡ Quick-Start Demo (Regia Guidata — 1 Sola Frase in Chat!)

Tutto è collegato alla procedura **`PROC-005`** (`back-office-utente-sergon/procedure/PROC-005-riconciliazione-scadenziario-multisorgente/PROCEDURA.md`). Apri una nuova chat davanti al cliente e scrivi **una sola frase**:

> **"Attiviamo la demo sulle scadenze e pagamenti."**

Da quel momento **l'agente prende la regia passo-passo** (reset automatico a oggi + **Atto 0: link `:3016` a tutti i documenti grezzi di partenza**, Atto 1 notifica Sidecar Toast + analisi Excel/Banca, Atto 2 modifica live Veronesi, Atto 3 Google Sheets LIVE + FatturePA `.xml`/`.p7m`, Atto 4 chiusura commerciale): tu devi solo cliccare i link `:3016` quando vuoi mostrarli e scrivere **"avanti"** per passare all'atto successivo. *(Puoi comunque fare domande libere o saltare a qualsiasi atto in ogni momento.)*

- 👉 **[Apri Google Sheet LIVE Demo su `:3016`](http://127.0.0.1:3016/?gsheet=1j0xBItVDY4cEar4cFwvHB0mF-BdyV2O8vOb-ajQqBTc)** *(ID: `1j0xBItVDY4cEar4cFwvHB0mF-BdyV2O8vOb-ajQqBTc`)*
- 👉 **[Apri Registro Excel Demo su `:3016`](http://127.0.0.1:3016/?file=C:/Users/info/BackOffice/back-office-agents-suite/Demo_Sandbox_Riconciliazione/Profilo_1_Excel/Registro_Ordini_Fatture_2026.xlsx)**
- 👉 **[Confronto Split-View: Estratto Conto CSV vs Registro Excel](http://127.0.0.1:3016/?left=C:/Users/info/BackOffice/back-office-agents-suite/Demo_Sandbox_Riconciliazione/Condivisi/Estratto_Conto_Banca.csv&right=C:/Users/info/BackOffice/back-office-agents-suite/Demo_Sandbox_Riconciliazione/Profilo_1_Excel/Registro_Ordini_Fatture_2026.xlsx)**
- 👉 **[Visualizza FatturaPA Contestata (.p7m) Forniture Delta](http://127.0.0.1:3016/?file=C:/Users/info/BackOffice/back-office-agents-suite/Demo_Sandbox_Riconciliazione/Profilo_2_Cloud_XML/Fatture_XML/IT04455667788_FP-2026_303.xml.p7m)**

---

## 1. 🎯 Visione d'Insieme & Confronto con la Vecchia `PROC-003`

### 1.1 Doppio Obiettivo
1. **Costruire Componenti Comuni nell'Engine (`tools/reconciliation/`)**: invece di scrivere uno script chiuso per una singola azienda, creiamo un motore disaccoppiato basato su **Adapter Pluggabili** (sullo stesso principio già usato in `tools/todo_manager.py`). Tutta la logica di matching (`Decimal`), gestione acconti, bonifici cumulativi, cooldown solleciti e generazione output diventa riutilizzabile al 100% su qualsiasi cliente reale (PMI o professionista).
2. **Disporre di una Demo Commerciale Moderna ("Opzione A")**: mostrare al cliente prima un ufficio classico (*Excel + estratto conto bancario*) e subito dopo **lo stesso identico motore** collegato a un ecosistema completamente diverso (*Google Sheets LIVE su Drive + cartella Fatture Elettroniche `.xml`/`.p7m`*), pilotato in automatico dal **Sidecar Watcher** con Antigravity minimizzato in tray.

### 1.2 Perché Superiamo `PROC-003` (Eredità vs Evoluzione)
La precedente `PROC-003` (`Termoidraulica Rossi S.r.l.`) era stata pensata come demo statica A/B: funzionava bene su carta, ma non era progettata per l'ecosistema attuale con Sidecar permanente, Google Sheets Cloud Grid e sorgenti variabili.

| Aspetto | Vecchia `PROC-003` (Legacy) | Nuovo Motore Multi-Sorgente (Progetto Attuale) |
| :--- | :--- | :--- |
| **Fonti dati** | Dati semi-cablati in Python (`esegui_controllo_pmi.py`) + singolo SQLite | **Adapter pluggabili** + `sources.json`: Excel/CSV, Google Sheets LIVE, `.xml`/`.p7m` FatturaPA, Estratto Conto CSV, `.eml` |
| **Attivazione** | Solo lancio manuale CLI / prompt in chat | **Automatica a 0 token** tramite **Sidecar Watcher** (avvio/orario mattutino o arrivo nuovo CSV/XML), Toast Windows, Badge Tray, Centro Back-Office |
| **Date della demo** | Date fisse storiche (invecchiano col tempo) | **`reset_demo.py`**: rigenera tutte le date rispetto a **oggi** (`ieri`, `-12gg`, `+6gg`) prima di ogni appuntamento |
| **Prova dal vivo** | Statico (fallback hardcoded se modificavi poco) | **100% reattivo**: modifichi una cella in `:3016` (Excel o Google Sheets) e al rilancio in `< 2s` cambia il report |
| **Casi coperti** | 3 insoluti base + 1 fattura fornitore + 1 PEC | **7 trappole reali**: falso insoluto, ordine non fatturato, acconto parziale, bonifico cumulativo, promessa di pagamento, cliente moroso che riordina, cashflow 15gg + SEPA |
| **Eredità mantenuta** | ✅ Safe Drafts `.eml` (`X-Unsent: 1`), SEPA `pain.001`, toni differenziati VIP/Standard/Grave, Split-View `:3016` | ✅ **Tutto mantenuto** e potenziato con promemoria **Google Keep** (`todo_manager.py`) e notifiche Sidecar |

---

## 2. 🏗️ Architettura Tecnica a 3 Strati (Componenti Comuni nell'Engine)

Il principio guida da spiegare al cliente è: **"Non cambiate gestionale né abitudini: colleghiamo i vostri file o esportazioni attuali tramite un adattatore leggero, mentre il cervello contabile e i controlli restano identici e blindati."**

```mermaid
flowchart LR
    subgraph SORGENTI["1. Sorgenti Dati Cliente"]
        S1["Excel / CSV Locali"]
        S2["Google Sheets LIVE (Drive)"]
        S3["Cartella FatturaPA (.xml / .p7m)"]
        S4["Estratto Conto Banca (CSV)"]
        S5["Storico Email (.eml)"]
    end

    subgraph ADAPTER["2. Adapter + sources.json"]
        A1["ExcelCsvAdapter"]
        A2["GoogleSheetsAdapter"]
        A3["FatturaPAFolderAdapter"]
        A4["BankCsvAdapter"]
        A5["EmlCommHistoryAdapter"]
        MC["Modello Canonico (5 Entità)"]
    end

    subgraph ENGINE["3. Motore Deterministico"]
        M["Matcher 3-Way (Decimal)"]
        R["Regole (rules.json) & Trigger"]
    end

    subgraph OUTPUT["4. Output, Sidecar & Safe Drafts"]
        O1["Sidecar Watcher: Toast + Tray + UI"]
        O2["Bozze Email/PEC (.eml / IMAP) + Box WhatsApp"]
        O3["Distinta SEPA (pain.001.001.03)"]
        O4["Promemoria Google Keep (todo_manager)"]
        O5["Minibrowser :3016 + Split-View"]
    end

    S1 --> A1 --> MC
    S2 --> A2 --> MC
    S3 --> A3 --> MC
    S4 --> A4 --> MC
    S5 --> A5 --> MC
    MC --> M --> R
    R --> O1
    R --> O2
    R --> O3
    R --> O4
    R --> O5
```

### 2.1 Strato 1 — Modello Canonico Minimale (5 Entità Universali)
Ogni adapter traduce i dati grezzi del cliente in 5 strutture dati standardizzate in memoria (valide sia per un'azienda manifatturiera/commerciale che per uno studio professionale):

1. **`Order` (Ordini / Commesse / Incarichi)**:
   - `order_id`, `customer_id`, `customer_name`, `order_date`, `delivery_date`, `amount_net`, `amount_gross`, `deposit_pct` / `payment_terms`, `status` (`aperto`, `in_lavorazione`, `consegnato`, `completato`, `annullato`), `invoice_ref` (opzionale).
2. **`Invoice` (Documenti Fiscali Attivi e Passivi)**:
   - `doc_id`, `direction` (`attiva` | `passiva`), `doc_type` (`fattura`, `proforma`, `nota_credito`), `counterparty_id`, `counterparty_name`, `issue_date`, `due_date`, `amount_net`, `vat_amount`, `amount_gross`, `withholding_tax` (ritenuta d'acconto opzionale), `order_ref`, `declared_status` (`pagata`, `parziale`, `non_pagata`, `contestata`), `iban`, `source_ref` (file o riga).
3. **`Payment` (Movimenti Bancari / Incassi & Uscite)**:
   - `payment_id`, `value_date`, `direction` (`entrata` | `uscita`), `amount` (`Decimal`), `counterparty_hint`, `description` (causale bancaria), `matched_doc_refs` (eventuali).
4. **`RecurringDue` (Scadenze Ricorrenti & Fisse)**:
   - `due_id`, `title` (es. *F24 IVA/Contributi*, *Affitto Ufficio*, *Leasing Furgone*, *Polizza RC*), `due_date`, `amount`, `category`, `status` (`da_pagare`, `pagato`), compatibile col template `scadenze_ricorrenti` di `tools/archivi_manager.py`.
5. **`CommLog` (Storico Solleciti & Promesse di Pagamento)**:
   - `comm_id`, `counterparty_id`, `doc_ref`, `sent_at`, `channel` (`email`, `pec`, `whatsapp`), `escalation_level` (`0=preavviso`, `1=cortese`, `2=formale`, `3=pec`), `promise_date` (se rilevata risposta cliente con data impegno), `note`.

---

### 2.2 Strato 2 — Adapter Pluggabili (`tools/reconciliation/adapters/`) + `sources.json`

| Adapter | Cosa legge (e scrive) | Strumenti Suite Riutilizzati | Note per Clienti Reali |
| :--- | :--- | :--- | :--- |
| **`ExcelCsvAdapter`** | Fogli `.xlsx` e `.csv` con colonne arbitrarie mappate in `sources.json`; parser automatico date (`GG/MM/AAAA`, ISO) e valute IT (`1.250,50 €`). | `openpyxl` / `csv` + backup `.bak` prima di eventuali write-back | Copre subito l'80% delle PMI che tengono scadenze e ordini su Excel. |
| **`GoogleSheetsAdapter`** | Legge in tempo reale range multi-tab da un Google Sheet su Drive; supporta write-back mirato (es. segnare `"Pagata"` su conferma) + notifica SSE live a `:3016`. | CLI ufficiale `gsheets` + `POST http://127.0.0.1:3016/api/notify-change` | Ideale per uffici con commerciali/tecnici che aggiornano i fogli in cloud. |
| **`FatturaPAFolderAdapter`** | Scansiona una cartella di `.xml` e `.xml.p7m` (attive e passive), estraendo numero, data, scadenza, totale, P.IVA, IBAN e righe. | `tools/fatturapa_engine.py` | Funziona con gli export standard di *Fatture in Cloud*, *Aruba*, *AdE Cassetto Fiscale*, *Danea*. |
| **`BankCsvAdapter`** | Normalizza gli estratti conto CSV scaricati dall'Home Banking (supporto separatori `;`/`,`, colonne Dare/Avere o importo con segno). | Parser Python puro con profili banca | Zero integrazioni PSD2 costose: basta il CSV esportato dalla banca. |
| **`EmlCommHistoryAdapter`** | Legge intestazioni/testi `.eml` (e log JSON locale) per ricostruire data ultimo sollecito ed eventuali promesse di pagamento. | `email` stdlib + regex/regole date | Evita solleciti duplicati ravvicinati e interroga lo storico reale. |

> **Estendibilità su Misura per Clienti Futuri**:
> - *Gestionali con export* (*Danea Easyfatt*, *TeamSystem*, *Zucchetti*, *Fatture in Cloud*): basta configurare un nuovo mapping o un mini-adapter CSV/XML in poche decine di righe.
> - *Portali web senza export comodo*: si affianca un connettore di estrazione silenzioso tramite **`ChromeBackOffice :9223`** (`tools/chrome_backoffice.py`), mantenendo intatto tutto il motore di calcolo a valle.

#### Esempio Leggibile di `sources.json` (Quello che Mostri per 15 Secondi al Cliente)
Questo è il file dichiarativo che spiega visivamente come il motore si adatti a fonti diversissime senza toccare il codice di riconciliazione:

```json
{
  "profile_name": "cloud_gsheets_xml",
  "company": {
    "name": "Nordica Servizi & Forniture S.r.l.",
    "vat": "IT02468135790",
    "iban": "IT60X0542811101000000123456"
  },
  "sources": {
    "orders": {
      "type": "google_sheets",
      "spreadsheet_id": "<DEMO_GSHEET_ID>",
      "range": "Ordini!A1:I50",
      "columns": {
        "order_id": "Codice Ordine",
        "customer_name": "Cliente",
        "order_date": "Data Ordine",
        "delivery_date": "Data Consegna",
        "amount_gross": "Totale Ivato",
        "status": "Stato Lavoro"
      }
    },
    "invoices": {
      "type": "fatturapa_folder",
      "path": "Demo_Sandbox_Riconciliazione/Profilo_2_Cloud_XML/Fatture_XML",
      "direction_rules": { "my_vat": "IT02468135790" }
    },
    "payments": {
      "type": "bank_csv",
      "path": "Demo_Sandbox_Riconciliazione/Condivisi/Estratto_Conto_Banca.csv",
      "delimiter": ";",
      "columns": {
        "value_date": "Data Valuta",
        "amount": "Importo",
        "description": "Causale"
      }
    },
    "recurring_dues": {
      "type": "google_sheets",
      "spreadsheet_id": "<DEMO_GSHEET_ID>",
      "range": "Scadenze_Fisse!A1:E30"
    },
    "comm_history": {
      "type": "eml_folder",
      "path": "Demo_Sandbox_Riconciliazione/Condivisi/Storico_Comunicazioni"
    }
  }
}
```

---

### 2.3 Strato 3 — Motore di Incrocio (`matcher.py`), Regole (`rules.json`) & Trigger

Tutti i calcoli monetari usano esclusivamente **`Decimal`** (arrotondamento `ROUND_HALF_UP` al centesimo) — **zero calcoli affidati all'LLM**.

#### Logica del Motore (`matcher.py`)
1. **Riconciliazione Pagamenti (`Invoice ↔ Payment`)**:
   - **Match 1-a-1 esatto o con riferimento**: trova numero fattura nella causale bancaria e/o corrispondenza controparte + importo entro tolleranza configurabile (es. `± 2,00 €` per spese/arrotondamenti o ritenuta d'acconto).
   - **Rilevazione Falso Insoluto**: se `Invoice.declared_status == "non_pagata"` ma esiste un `Payment` corrispondente in banca, **annulla il sollecito** e propone l'aggiornamento stato (write-back su Excel o Google Sheet).
   - **Pagamenti Parziali / Acconti**: somma tutti i `Payment` riconducibili alla stessa fattura/ordine e calcola il `residuo_aperto = amount_gross - sum(payments)`.
   - **Bonifici Cumulativi (Subset-Sum per Cliente)**: per movimenti non abbinati 1-a-1 di un cliente con più fatture aperte, cerca combinazioni di 2–4 fatture la cui somma coincide col bonifico (entro tolleranza) e le propone come *"Match Cumulativo da Confermare"*.
   - **Movimenti Orfani**: segnala bonifici in entrata non riconducibili a nessuna fattura aperta.
2. **Incrocio Ordini (`Order ↔ Invoice`)**:
   - **Ordini Completati Non Fatturati**: ordini in stato `consegnato` o `completato` da più di `N` giorni (es. `> 10gg`) senza alcuna `Invoice` collegata.
   - **Blocco Rischio Nuovi Ordini**: ordini `aperti` o appena inseriti intestati a clienti che hanno già fatture scadute oltre la soglia critica (es. `> 60gg` o importo scaduto `> 2.000 €`).
3. **Escalation Intelligente & Rispetto Cooldown (`CommLog`)**:
   - Livelli configurabili in `rules.json`:
     - *Livello 0 (Pre-avviso)*: `3` giorni prima della scadenza (opzionale per importi rilevanti).
     - *Livello 1 (Cortese)*: `1–15` giorni di ritardo (tono amichevole / WhatsApp per VIP).
     - *Livello 2 (Formale)*: `16–60` giorni di ritardo (email formale con eventuale mora D.Lgs. 231/02).
     - *Livello 3 (Diffida PEC)*: `> 60` giorni di ritardo (bozza PEC formale + blocco nuovi ordini).
   - **Filtro Cooldown**: se esiste un sollecito inviato negli ultimi `cooldown_giorni` (es. `7` giorni), salta l'invio oggi.
   - **Filtro Promessa di Pagamento**: se esiste una `promise_date >= oggi` (o `oggi - 1gg`), **sospende il sollecito** e crea/aggiorna un promemoria su **Google Keep** per il giorno successivo alla promessa.
4. **Previsione Cashflow (7 / 15 / 30 giorni) & Ciclo Fornitori SEPA**:
   - Calcola `Saldo Atteso = Entrate da Fatture Attive non contestate - (Fatture Passive Approvate + Scadenze Fisse nel periodo)`.
   - Esclude eventuali fatture fornitore con discrepanze rispetto all'ordine/listino e genera la distinta **XML SEPA `pain.001.001.03`** tramite `tools/sepa_validators.py` per le sole fatture regolari.

#### Tabella dei 7 Trigger Automatici (`TRIG-REC-01..07`)

| Trigger ID | Condizione Rilevata | Azione Automatica Deterministica |
| :--- | :--- | :--- |
| **`TRIG-REC-01`** | **Falso Insoluto**: fattura segnata *Non pagata* su Excel/Sheet, ma incasso presente su Estratto Conto CSV. | **Blocca il sollecito**; segnala il match con data valuta e propone aggiornamento stato (`Pagata`). |
| **`TRIG-REC-02`** | **Ordine Consegnato Non Fatturato**: lavoro/ordine completato da `> soglia_gg` (default 10gg) privo di fattura collegata. | Banner prioritario *"Fatturazione Dimenticata"* + promemoria su Google Keep / bozza notifica amministrativa. |
| **`TRIG-REC-03`** | **Pagamento Parziale / Acconto**: somma incassi `< totale fattura` e residuo scaduto. | Calcola residuo esatto in `Decimal` e genera bozza sollecito ringraziando per l'acconto sul **solo saldo residuo**. |
| **`TRIG-REC-04`** | **Bonifico Cumulativo / Causale Ambigua**: incasso bancario abbinabile alla somma di 2+ fatture dello stesso cliente. | Propone l'abbinamento multiplo con elenco fatture e link **Split-View `:3016`** per verifica umana a 1 clic. |
| **`TRIG-REC-05`** | **Promessa di Pagamento o Cooldown Attivo**: impegno scritto del cliente non ancora scaduto oppure sollecito inviato `< 7gg` fa. | **Sospende il sollecito oggi** e schedula promemoria verifica accredito su **Google Keep** (`todo_manager.py`). |
| **`TRIG-REC-06`** | **Nuovo Ordine da Cliente Moroso**: ordine aperto per un cliente con insoluti gravi (`> 60gg`). | **Alert Rosso Operativo**: propone blocco evasione/consegna e bozza email richiesta pagamento anticipato/rientro. |
| **`TRIG-REC-07`** | **Fattura Fornitore Anomala vs Ordine / Cashflow Critico**: discrepanza importo vs ordine oppure picco uscite (F24/affitto + fornitori) nei prossimi 15gg. | Esclude la fattura fornitore anomala dalla distinta **SEPA `pain.001`**, genera bozza contestazione e evidenzia il fabbisogno di cassa a 15gg. |

---

## 3. ⚙️ Integrazione Nativa con Sidecar, Watcher, Tray & Automazione a 0 Token

Questa è la grande differenza rispetto al vecchio sistema: il cliente non deve ricordarsi ogni mattina di aprire una chat e scrivere *"controlla le fatture"*.

### 3.1 Come Lavora in Background (Architettura `tools/watcher/`)
1. **Avvio con Windows a 0 Token**: Antigravity parte minimizzato nella Tray di Windows (`install_antigravity_autostart.ps1`), e il demone **`backoffice_watcher.py --sidecar`** esegue i sensori deterministici in Python puro senza consumare token AI finché non c'è nulla da segnalare.
2. **Nuovo Sensore `tools/watcher/sensors/scadenziario_sensor.py`**:
   - Affianca `email_sensor.py` e `folder_sensor.py` dentro la pipeline modulare del Watcher.
   - **Doppio Innesco**:
     - *Pianificato (es. ogni mattina alle 08:30)*: controlla scadenze del giorno, promesse scadute, ordini non fatturati e cashflow 15gg.
     - *Reattivo su Evento (Event-Driven)*: quando l'impiegato salva un nuovo estratto conto `Estratto_Conto*.csv` o scarica nuove fatture `.xml`/`.p7m` nella cartella monitorata (o cambia `mtime`/hash del foglio Excel/Sheet), il sensore riesegue l'incrocio in `< 0.5s`.
3. **Filtro Intelligente Silenzioso vs Notifica**:
   - Se `anomalie == 0` e nessuna scadenza è maturata: **silenzio assoluto** (nessun disturbo, 0 token consumati).
   - Se scatta almeno un trigger (`TRIG-REC-01..07`) o ci sono solleciti/SEPA da preparare:
     1. Incrementa il **contatore rosso sulla Tray Icon** di Windows (`win_notify.py`).
     2. Mostra un **Windows Toast** mirato (es. *"Riconciliazione: 1 ordine non fatturato, 1 falso insoluto bloccato, 3 bozze pronte"*).
     3. Pubblica la scheda riepilogativa nel **Centro Back-Office UI** (`notifications_ui.py`), con pulsanti 1-clic (*Apri Split-View :3016*, *Approva Match*, *Genera Bozze / Keep*).
     4. *(Opzionale per bozze complesse o modalità remota)*: accoda il wakeup tramite **`agentapi`** (`wakeup_adapter.py`) nel progetto dedicato (zero finestre terminale) oppure invia il riepilogo al titolare via **Telegram (`bot_role: "manager"`)** se il PC è spento.
4. **Ponte Promemoria Google Keep (`tools/todo_manager.py`)**:
   - Le promesse di pagamento (`TRIG-REC-05`) e gli ordini da fatturare (`TRIG-REC-02`) vengono salvati automaticamente nella nota **Google Keep** condivisa (in background invisibile su Windows o tramite coda Git in remoto).

---

## 4. 🧪 I Dati Demo & Le 7 "Trappole Reali" (`Demo_Sandbox_Riconciliazione/`)

### 4.1 Azienda Demo Trasversale
Per parlare bene sia a una **PMI commerciale/impiantistica** che a un **artigiano strutturato** o **studio di servizi**, usiamo un'azienda realistica e subito comprensibile:  
**`Nordica Servizi & Forniture S.r.l.`** (fornitura attrezzature tecniche + servizi di installazione/manutenzione B2B).

### 4.2 Le 7 Trappole Reali nei Dati (Tutte con Date Relative a `oggi`)

| # | Cliente / Fornitore Demo | Situazione nei Dati (relativa a `oggi`) | Cosa Scopre la Demo (Effetto *"Succede anche da noi!"*) |
| :-: | :--- | :--- | :--- |
| **1** | **Studio Arch. Veronesi** *(Falso Insoluto)* | Fattura `FT-2026/108` (€ 1.464,00) scaduta da `oggi - 9gg`, segnata *"Non pagata"* su Excel/Sheet, **ma** in `Estratto_Conto_Banca.csv` c'è un bonifico di € 1.464,00 con valuta `oggi - 1gg`. | **`TRIG-REC-01`**: **Blocca il sollecito** evitando la figuraccia con il cliente; mostra il confronto fianco a fianco su `:3016` e propone di marcare *"Pagata"*. |
| **2** | **Albergo Dolomiti S.r.l.** *(Ordine Mai Fatturato)* | Ordine `ORD-2026-041` (€ 3.200,00 + IVA) segnato *"Completato / Consegnato"* in data `oggi - 22gg`, senza nessuna fattura collegata. | **`TRIG-REC-02`**: Scova **€ 3.904,00 mai fatturati** dimenticati tra le consegne! Crea promemoria urgente in Keep. |
| **3** | **Officine Meccaniche Friuli S.r.l.** *(Acconto Parziale)* | Ordine `ORD-2026-036` / Fattura `FT-2026/099` (€ 4.000,00) scaduta da `oggi - 14gg`. In banca risultano versati **€ 1.200,00** di acconto (`oggi - 30gg`). | **`TRIG-REC-03`**: Non chiede € 4.000,00! Prepara la bozza email ringraziando per l'acconto di € 1.200,00 e sollecitando il **solo residuo di € 2.800,00**. |
| **4** | **Gruppo Beta Impianti S.r.l.** *(Bonifico Cumulativo)* | In banca entra un bonifico di **€ 1.850,00** (`oggi - 2gg`) con causale generica `"Saldo ns dare"`. Nessuna fattura vale 1.850 €, ma `FT-2026/104 (1.100 €) + FT-2026/111 (750 €) = 1.850 €`. | **`TRIG-REC-04`**: Riconosce la somma esatta delle 2 fatture e propone il match combinato a 1 clic prima di far partire solleciti inutili. |
| **5** | **Consorzio Verde Nord** *(Promessa di Pagamento)* | Fattura `FT-2026/095` (€ 2.100,00) scaduta da `oggi - 19gg`. In `Storico_Comunicazioni/` c'è una email di risposta del cliente (`oggi - 3gg`): *"Confermo bonifico entro venerdì `oggi + 2gg`"*. | **`TRIG-REC-05`**: **Non invia un altro sollecito** che irriterebbe il cliente; crea automaticamente un promemoria su **Google Keep** per `oggi + 3gg` per verificare l'accredito. |
| **6** | **Cantieri Nord-Est S.n.c.** *(Nuovo Ordine da Moroso)* | Fattura `FT-2026/052` (€ 5.400,00) scaduta da `oggi - 74gg` (nessun pagamento). Nel tab Ordini compare però il nuovo ordine `ORD-2026-049` (€ 2.900,00) inserito `oggi - 1gg` in stato *"Aperto"*. | **`TRIG-REC-06`**: **Allarme rosso operativo** prima di spedire merce o aprire il cantiere! Genera bozza PEC di diffida sul vecchio + bozza richiesta anticipo 100% sul nuovo. |
| **7** | **Fornitori + Scadenze Fisse + Cashflow** | **3 fatture fornitori**: *ElettroNord* (€ 980, ok), *Logistica Alpe* (€ 1.220, ok), *Forniture Delta* (€ 1.650, ma l'ordine associato era € 1.400 → **+250 € non pattuiti**). Più **F24 IVA** (€ 2.400) e **Affitto Sede** (€ 1.100) in scadenza a `oggi + 6gg`. | **`TRIG-REC-07`**: Mostra il **Cashflow netto a 15 giorni**, **esclude Forniture Delta** dalla distinta **SEPA `pain.001`** (generata per soli € 2.200,00 regolari con IBAN verificati) e prepara la bozza PEC di contestazione per Forniture Delta. |

### 4.3 I 2 Profili Gemelli (Opzione A — Confronto Multi-Sorgente)

Entrambi i profili contengono **esattamente gli stessi 7 casi di business** sopra descritti, così il cliente vede che il risultato finale è identico pur cambiando radicalmente i software e i formati sottostanti:

| Elemento | 📁 Profilo 1: `locale_excel` ("PMI Classica PC") | ☁️ Profilo 2: `cloud_gsheets_xml` ("Azienda Cloud + FatturaPA") |
| :--- | :--- | :--- |
| **Ordini & Commesse** | Tab `Ordini` dentro `Registro_Ordini_Fatture_2026.xlsx` | Tab `Ordini` su **Google Sheet LIVE** (`docs.google.com/...`) apribile su `:3016/?gsheet=<ID>` |
| **Fatture Attive & Passive** | Tab `Fatture_Attive` e `Fatture_Passive` nel file `.xlsx` | Cartella `Fatture_XML/` con **vere Fatture Elettroniche `.xml` e `.xml.p7m`** conformi FatturaPA v1.2.2 |
| **Scadenze Fisse** | Tab `Scadenze_Fisse` nel file `.xlsx` | Tab `Scadenze_Fisse` sul **Google Sheet LIVE** |
| **Movimenti Bancari** | `Estratto_Conto_Banca.csv` (condiviso, formato export Home Banking) | `Estratto_Conto_Banca.csv` (stesso formato standard bancario) |
| **Storico Comunicazioni** | Cartella `Storico_Comunicazioni/*.eml` | Cartella `Storico_Comunicazioni/*.eml` |
| **Visualizzazione Live `:3016`** | **Excel Grid** (`?file=...xlsx`) + **Split-View** (`?left=...csv&right=...xlsx`) | **Google Sheets Cloud Grid** (`?gsheet=<ID>`) + **FatturaPA Viewer** (`?file=...xml.p7m`) + **Split-View** |

### 4.4 Script di Reset 1-Clic (`reset_demo.py`)
Prima di ogni incontro commerciale lanci `python Demo_Sandbox_Riconciliazione/reset_demo.py`:
- Ricalcola automaticamente tutte le date relative a `date.today()` (così *"ieri"* è davvero ieri e *"tra 6 giorni"* è davvero tra 6 giorni);
- Rigenera da zero il file Excel formattato (`Registro_Ordini_Fatture_2026.xlsx`), il CSV banca, le FatturePA `.xml`/`.p7m`, le `.eml` storiche e svuota le vecchie bozze generate;
- Aggiorna con un batch atomico il **Google Sheet LIVE** su Drive (via `gsheets mutate batch`) e notifica `:3016` per il refresh immediato;
- Verifica in uscita che `:3016` e `gsheets` rispondano regolarmente (`PRE-FLIGHT OK`).

---

## 5. 🎭 Guida & Regia della Demo Live (15–20 Minuti — Cosa Dimostrare)

### 5.0 Checklist Pre-Appuntamento (2 Minuti Prima di Entrare)
1. Eseguire `python Demo_Sandbox_Riconciliazione/reset_demo.py` (aggiorna file locali + Google Sheet live alla data odierna).
2. Verificare che la Unified Suite `:3016` sia attiva (`AntigravityWordServer`) e che il **Sidecar Watcher** (`tray icon`) sia visibile in basso a destra.
3. Tenere aperto solo Antigravity 2.0 con il pannello laterale pronto su `:3016` e la cartella `Demo_Sandbox_Riconciliazione` pulita.

### 5.1 Scaletta Consigliata in 5 Atti

#### ⏱️ Atto 0 (Minuti 0–2) — L'Automazione Silenziosa in Tray (*"Non dovete nemmeno aprire la chat"*)
- **Cosa mostri**: Spieghi al titolare che il sistema non è un chatbot da interrogare a mano quando ci si ricorda. Antigravity parte minimizzato in tray e il sensore controlla in autonomia (a 0 token) scadenze e nuovi file scaricati dalla banca o dal gestionale.
- **Azione live**: Simuli (o triggeri al volo) l'arrivo di `Estratto_Conto_Banca.csv` nella cartella monitorata → in 1 secondo compare la **notifica Windows Toast**, il badge sulla **Tray Icon** si accende e nel **Centro Back-Office** appare il riepilogo delle anomalie trovate.
- **Messaggio chiave**: *"Vi avvisa lui solo quando c'è un problema o un'opportunità di incasso; se è tutto in regola non vi disturba mai."*

#### ⏱️ Atto 1 (Minuti 2–7) — Il Controllo Incrociato su Excel + Banca (Profilo 1)
- **Cosa mostri**: Lanci l'analisi completa sul **Profilo 1 (`locale_excel`)**. In `< 1 secondo` appare il cruscotto pulito con i 7 risultati:
  1. **Il momento "Soldi Salvati"**: `Albergo Dolomiti` — lavoro completato 22 giorni fa e **mai fatturato (€ 3.904,00)**.
  2. **Il momento "Figuraccia Evitata"**: `Studio Arch. Veronesi` — risultava insoluto su Excel, ma l'incrocio col CSV banca ha visto il bonifico arrivato ieri e ha **bloccato il sollecito**. Clicchi sul link **Split-View `:3016`** (`Estratto_Conto_Banca.csv` a sinistra vs `Registro_Ordini_Fatture_2026.xlsx` a destra) per farlo verificare a occhio nudo.
  3. **La finezza commerciale**: `Officine Friuli` (sollecito solo sul residuo dopo l'acconto del 30%) + `Consorzio Verde` (sospeso grazie alla promessa via email, con promemoria già messo su **Google Keep**).
  4. **La protezione cantieri & banca**: `Cantieri Nord-Est` (blocco nuovo ordine per morosità pregressa) + **Distinta SEPA `pain.001`** (aperta su `:3016/?view=sepa`) da cui è stata esclusa automaticamente la fattura gonfiata di `Forniture Delta`.
- **Messaggio chiave**: *"Tutte le email/PEC sono pronte in bozza (`X-Unsent: 1`) e i bonifici sono in bozza XML per la banca: voi controllate e premete Invia."*

#### ⏱️ Atto 2 (Minuti 7–10) — La Prova del Vivo (Coworking a 4 Mani)
- **Cosa mostri**: Apri `Registro_Ordini_Fatture_2026.xlsx` direttamente in **:3016 Excel Grid**. Davanti al cliente cambi manualmente una riga (es. approvi il match di `Studio Veronesi` o segni pagato un saldo / inserisci un nuovo importo) e premi `Ctrl+S`.
- **Azione live**: Rilanci il controllo → in `< 2 secondi` la riga sparisce dagli insoluti e il cashflow a 15 giorni si ricalcola istantaneamente.
- **Messaggio chiave**: *"Non è una presentazione finta né un software chiuso: lavora in diretta sui vostri veri file."*

#### ⏱️ Atto 3 (Minuti 10–15) — Il Cambio Sorgente Live (*Google Sheets + Fatture Elettroniche `.xml`*)
- **Cosa mostri**: Dici al cliente: *"Fin qui abbiamo visto un'azienda che usa Excel. Ma se voi lavorate in cloud con Google Drive e scaricate le fatture elettroniche XML dal vostro portale di fatturazione?"*
- **Azione live**:
  1. Apri il link **Google Sheets Cloud Grid (`:3016/?gsheet=<ID>`)** sul tuo Drive demo e mostri un file `.xml.p7m` nel **FatturaPA Viewer (`:3016/?file=...p7m`)**.
  2. Esegui il motore sul **Profilo 2 (`cloud_gsheets_xml`)**.
  3. A schermo compare **esattamente lo stesso cruscotto, gli stessi 7 casi, la stessa distinta SEPA e le stesse bozze**.
  4. Apri per 15 secondi `sources.json` e mostri le ~20 righe di mappatura: *"Ecco tutto quello che devo personalizzare per collegare il sistema al vostro gestionale, ai vostri Excel o a Drive."*

#### ⏱️ Atto 4 (Minuti 15–18) — Risposte alle 4 Obiezioni Classiche del Cliente
- **"Ma noi usiamo *Fatture in Cloud / Danea / TeamSystem / Aruba*..."**  
  ➔ *"Perfetto: esportano tutti in Excel/CSV o XML FatturaPA. Se il gestionale non ha un export comodo o ha solo una pagina web, il nostro connettore Chrome isolato può persino estrarre i dati al posto vostro, mentre tutto il motore di controllo sotto resta identico."*
- **"E se sbaglia e manda un sollecito a un cliente che ha pagato?"**  
  ➔ *"Primo: incrocia anche l'estratto conto prima di preparare il sollecito (come abbiamo appena visto con Veronesi). Secondo: vige la regola ferrea Safe Drafts — non parte MAI nessuna email, PEC o bonifico senza il vostro clic finale."*
- **"I nostri dati contabili e bancari finiscono su qualche server vostro?"**  
  ➔ *"No. Tutto gira e resta sul vostro computer e sui vostri account aziendali. Io intervengo come manutentore tecnico sulla vostra postazione."*
- **"La nostra impiegata non sa usare cose complicate da informatici."**  
  ➔ *"Non deve scrivere codice né imparare un gestionale nuovo: riceve una notifica in basso a destra, apre le tabelle e le bozze con un clic nel pannello laterale e decide cosa approvare."*

---

## 6. 🛠️ Piano di Implementazione (Cosa Costruiremo Dopo il Tuo OK)

Se l'architettura e la regia ti convincono, il lavoro di implementazione sarà organizzato in **4 lotti ordinati**:

1. **Lotto 1 — Motore Comune nell'Engine (`tools/reconciliation/`)**:
   - `models.py` (5 entità canoniche + serializzazione JSON deterministica),
   - `adapters/` (`excel_csv.py`, `google_sheets.py`, `fatturapa_folder.py`, `bank_csv.py`, `eml_history.py`, registry `loader.py`),
   - `matcher.py` (calcoli `Decimal`, 3-way match, falsi insoluti, acconti, subset-sum bonifici cumulativi, cooldown, promesse, cashflow 7/15/30gg, trigger `TRIG-REC-01..07`),
   - `outputs.py` (generazione bozze `.eml` `X-Unsent: 1`, testi WhatsApp, distinta SEPA via `sepa_validators.py`, promemoria Keep via `todo_manager.py`, link `:3016` e Split-View),
   - `reconcile_cli.py` (CLI unificata `run`, `apply-match`, `validate-sources`, `--json`).
2. **Lotto 2 — Dataset Demo Dual-Source & `reset_demo.py` (`Demo_Sandbox_Riconciliazione/`)**:
   - Creazione del **Google Sheet Demo LIVE** sul tuo Drive (con tuo OK/verifica OAuth `gsheets auth status`),
   - `reset_demo.py` per generare con date sempre relative a `oggi`: `Profilo_1_Excel/`, `Profilo_2_Cloud_XML/` (vere FatturePA `.xml`/`.p7m`), `Condivisi/` (`Estratto_Conto_Banca.csv`, `Storico_Comunicazioni/*.eml`), `sources_excel.json`, `sources_cloud.json` e `rules.json`.
3. **Lotto 3 — Integrazione Sidecar Watcher & Centro Back-Office**:
   - Nuovo sensore `tools/watcher/sensors/scadenziario_sensor.py` collegato a `backoffice_watcher.py` (controllo schedulato + trigger su nuovi CSV/XML a 0 token, notifica Windows Toast + badge Tray + scheda Centro Back-Office).
4. **Lotto 4 — Test Automatici & Collaudo Live End-to-End**:
   - Suite di unit/integration test (`tests/test_reconciliation_engine.py`) sui 7 trigger + parità perfetta tra Profilo 1 e Profilo 2,
   - Verifica reale su `:3016` (Excel Grid, Google Sheets Grid, FatturaPA Viewer, Split-View) e simulazione notifica Sidecar.

---

### ❓ Punti da Confermare Prima di Partire con il Codice
1. **Regole aziendali demo (`rules.json`)**: ti vanno bene le soglie proposte (es. ordine non fatturato `> 10gg`, cooldown solleciti `7gg`, morosità grave `> 60gg`, tolleranza arrotondamento `± 2,00 €`, mora opzionale D.Lgs 231/02)?
2. **Google Sheet LIVE**: al momento dell'implementazione useremo la CLI `gsheets` già configurata sul tuo PC per creare e popolare il foglio demo su Drive — preferisci che stia in una cartella Drive dedicata (es. `Demo_BackOffice_Riconciliazione`)?
3. **Nomi ed esempi**: l'azienda fittizia `Nordica Servizi & Forniture S.r.l.` (o preferisci un taglio più vicino a un settore specifico dei tuoi prossimi clienti?) ti torna comoda?
