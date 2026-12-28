---
name: gcalendar-coworking
description: Guida operativa SOTA per il coworking su Google Calendar nell'ecosistema Back-Office Agents. Copre la CLI ufficiale gcalendar, il modulo Python autonomo calendar_tool.py, l'integrazione REST ultraveloce nel demone Sidecar :3055, la gestione del refresh token permanente offline a vita, il Docked Overlay In-IDE e il catalogo rigoroso delle Anti-Trappole (Gotchas) per prevenire allucinazioni di comandi, conflitti di token ed errori di timezone.
---

# Skill Operativa: Google Calendar Coworking (Doppio Binario CLI + Fast REST)

Questa guida definisce l'architettura, le convenzioni operative, la sintassi verificata al 100% e i metodi di consultazione e gestione del calendario Google all'interno dell'ambiente di coworking **Back-Office Agents**.

---

## 1. 🏛️ Architettura a Doppio Binario Coordinato

Per combinare la massima velocità decisionale per l'agente e la potenza degli strumenti CLI avanzati, l'integrazione di Google Calendar adotta un'architettura a **Doppio Binario Coordinato**:

```mermaid
graph TD
    USER["👤 Utente / Prompt Chat"] -->|Richiesta Agenda o Appuntamenti| AGENT["🤖 Agente Antigravity"]
    
    subgraph BINARIO_1 ["⚡ Fast REST & Python Engine (Latenza Zero / Sub-Millisecondo)"]
        AGENT -->|GET /calendar/today<br/>POST /calendar/events| SIDECAR["docs_sidecar.py (:3055)"]
        SIDECAR -->|In-Process Python| CAL_TOOL["calendar_tool.py"]
        CAL_TOOL -->|Google API Client v3| GOOGLE_API_1["Google Calendar API v3<br/>calendar-json.googleapis.com"]
    end

    subgraph BINARIO_2 ["🛠️ Antigravity Official CLI Engine (Deep Query & Freebusy)"]
        AGENT -->|gcalendar readonly / mutate| GCAL_CLI["gcalendar.cmd (CLI Ufficiale)"]
        GCAL_CLI -->|Direct API Call| GOOGLE_API_2["Google Calendar API v3<br/>calendar-json.googleapis.com"]
    end

    subgraph STORAGE ["🔑 Token Permanente Offline Condiviso (A Vita)"]
        TOKEN_STORAGE["~\\.gemini\\antigravity\\plugin_data\\gcalendar\\token.json<br/>• access_type=offline<br/>• prompt=consent<br/>• refresh_token persistente a vita<br/>• Scopes: calendar, calendar.events"]
    end

    CAL_TOOL -.->|Legge nativamente & Refresh| TOKEN_STORAGE
    GCAL_CLI -.->|Gestisce nativamente & Refresh| TOKEN_STORAGE
```

### 1.1 Differenziazione dei Binari Operativi

| Dimensione | Binario 1: Fast REST / Python (`calendar_tool.py` + Sidecar `:3055`) | Binario 2: CLI Ufficiale Google Antigravity (`gcalendar`) |
| :--- | :--- | :--- |
| **Punto di Forza** | Esecuzione in-process, latenza sub-secondo, zero overhead di spawn processi esterni. | Strumenti specialistici di analisi calendario, calcolo conflitti, free/busy e gestione presenze. |
| **Casi d'Uso Tipici** | • Consultazione agenda di oggi (`GET /calendar/today`).<br/>• Creazione rapida impegni (`POST /calendar/events`).<br/>• Spostamento/aggiornamento rapido (`POST /calendar/events/update`).<br/>• Cancellazione rapida (`POST /calendar/events/delete`). | • Rilevamento conflitti (`gcalendar readonly conflicts`).<br/>• Finestre libere (`gcalendar readonly next-free`).<br/>• Analisi orari di lavoro (`gcalendar readonly working-hours`).<br/>• Risposta inviti (`gcalendar mutate rsvp`). |
| **Invocazione Agente** | `Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/today"` oppure `python calendar_tool.py today` | `gcalendar readonly today`<br/>`gcalendar readonly events --date <YYYY-MM-DD>` |

---

## 2. ⚠️ ANTI-TRAPPOLE (GOTCHAS) & ERRORI DA NON RIPETERE

> [!CAUTION]
> Questa sezione documenta le trappole critiche riscontrate durante lo sviluppo e l'integrazione di Google Calendar nell'ecosistema Back-Office. Ogni agente deve memorizzare ed evitare rigorosamente questi pattern errati.

### 🚫 Trappola 1: Subcomandi CLI Reali vs Allucinazioni di Sintassi
- **Errore Comune**: Improvvisare flag o sottocomandi inesistenti nella CLI binaria (es. tentare `gcalendar today` senza il prefisso di namespace `readonly`, o assumere parametri inesistenti come `--filter` o `--day`).
- **Verità Tecnica Verificata sul Binario**:
  - Nella CLI ufficiale `gcalendar`, i comandi sono rigorosamente suddivisi nei namespace **`readonly`** e **`mutate`**:
    * `gcalendar readonly today` $\rightarrow$ Mostra l'agenda odierna in formato orario compatto (`HH:MM-HH:MM Summary`). Supporta solo `--cal <id>` e `--json`.
    * `gcalendar readonly events --date YYYY-MM-DD` $\rightarrow$ Mostra gli eventi di una data specifica in tabella dettagliata con `ID`, `Summary`, `Start`, `Visibility`.
    * `gcalendar readonly search "<query>"` $\rightarrow$ Cerca eventi per parola chiave.
    * `gcalendar readonly conflicts` $\rightarrow$ Rileva automaticamente sovrapposizioni per oggi.
    * `gcalendar readonly next-free` $\rightarrow$ Cerca il prossimo slot orario disponibile.
  - Per interrogazioni tramite **Sidecar REST**:
    * L'endpoint è `GET http://127.0.0.1:3055/calendar/today` (supporta il parametro di query opzionale `?date=YYYY-MM-DD`).
    * L'endpoint eventi generali è `GET http://127.0.0.1:3055/calendar/events?start=...&end=...&limit=...`.

### 🚫 Trappola 2: Token Isolato vs Credenziali GCP (Scope & Archiviazione)
- **Errore Comune**: Pensare che il file `token.json` (Google Docs/Slides) o `gmail_token.json` (Gmail API) potessero servire anche per Google Calendar.
- **Perché Non Funziona**:
  - `token.json` include esclusivamente gli scope per Docs e Slides (`documents`, `presentations`).
  - `gmail_token.json` include esclusivamente gli scope per Gmail (`gmail.readonly`, `gmail.compose`).
  - L'invocazione delle API Calendar con questi token genera sistematicamente:  
    `403 Insufficient Permission / Request had insufficient authentication scopes`.
- **Risoluzione & Unificazione a Zero Duplicazioni**:
  - La CLI `gcalendar` archivia le proprie credenziali in:  
    `C:\Users\<utente>\.gemini\antigravity\plugin_data\gcalendar\token.json`
  - Il modulo [`calendar_tool.py`](../calendar_tool.py) e il Sidecar [`docs_sidecar.py`](../docs_sidecar.py) **leggono nativamente e direttamente questo file di token**, estraendone `access_token`, `refresh_token`, `client_id` e `client_secret`.
  - In questo modo, **CLI e Sidecar REST condividono lo stesso token**, azzerando il rischio di collisioni di token o duplicazioni di autenticazione.
  - **Eccezione `delivery: env` (OAuth gestito dal plugin Antigravity)**: se il plugin `gcalendar` autentica via ambiente (`GCLI_ACCESS_TOKEN` / `list_plugin_accounts`) senza salvare `token.json` su disco, [`calendar_tool.py`](../calendar_tool.py) e [`docs_sidecar.py`](../docs_sidecar.py) applicano il fallback su `GCLI_ACCESS_TOKEN` / `GOOGLE_OAUTH_ACCESS_TOKEN` (se valorizzati nell'ambiente); se il Sidecar è fuori dal contesto plugin e `token.json` manca, usa direttamente `gcalendar readonly ...`.

### 🚫 Trappola 3: Abilitazione Obbligatoria dell'API su Google Cloud Platform
- **Errore Comune**: Eseguire il login OAuth su un progetto GCP dove l'API Google Calendar non è stata abilitata.
- **Sintomo**: L'autenticazione ha successo a video, ma qualsiasi chiamata successiva restituisce l'errore:  
  `HttpError 403: Google Calendar API has not been used in project XXXXXXXXXXXX before or it is disabled. Enable it by visiting https://console.developers.google.com/apis/api/calendar-json.googleapis.com/overview...`
- **Azione Preventiva**:
  - L'identificatore tecnico esatto su GCP è **`calendar-json.googleapis.com`**.
  - Prima di iniziare a operare su un nuovo progetto o account, l'API DEVE essere attivata tramite URL parametrico:  
    `https://console.developers.google.com/apis/api/calendar-json.googleapis.com/overview?project=<PROJECT_ID>`

### 🚫 Trappola 4: Parametri di Sicurezza per la Creazione Eventi (`--send-updates none` & Timezone)
- **Errore Comune 1 (Notifiche Indesiderate)**: Creare un evento con partecipanti senza specificare la gestione degli aggiornamenti, inviando email automatiche di invito non concordate con l'utente.
  * **Regola Vincolante**: Nei comandi CLI `mutate create` o `mutate update`, utilizzare sempre o lasciare attivo il flag di sicurezza predefinito:  
    `--send-updates none`
  * Inviare notifiche ai partecipanti (`--send-updates all` o `externalOnly`) SOLO ED ESCLUSIVAMENTE se l'utente richiede espressamente di notificare gli invitati via email.
- **Errore Comune 2 (Slittamento Timezone / Discrepanza Orari)**: Specificare orari privi di fuso o in formato UTC `Z` credendo che coincida con l'ora locale italiana.
  * **Regola Vincolante**: In Italia (`Europe/Rome`), specificare sempre l'offset orario esplicito in formato ISO 8601 / RFC 3339:
    - **Ora Solare (Inverno)**: `+01:00` (es. `2026-11-04T15:00:00+01:00`)
    - **Ora Legale (Estate)**: `+02:00` (es. `2026-06-15T15:00:00+02:00`)
  * Senza l'offset esplicito, le API interpretano l'orario come UTC, provocando lo slittamento di 1 o 2 ore sul calendario dell'utente.

### 🚫 Trappola 5: Sidecar First — Regola Aurea di Latenza Zero
- **Errore Comune**: Lanciare comandi lenti da terminale binario (`gcalendar readonly today`) per veloci consultazioni all'interno della conversazione chat.
- **Regola Aurea**:
  - Per consultare l'agenda di oggi o verificare la disponibilità durante la chat, eseguire **SEMPRE come prima scelta**:  
    `Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/today"` oppure `python calendar_tool.py today`
  - Il demone Sidecar `:3055` mantiene le librerie Python caricate in memoria: la risposta viene elaborata in poche decine di millisecondi senza attendere lo spawn di processi esterni.
  - Riservare la CLI `gcalendar` per operazioni specialistiche (`conflicts`, `freebusy`, `next-free`, `colors`, `acl`), in assenza del Sidecar, oppure quando `token.json` locale non è presente e il plugin Antigravity autentica via `delivery: env` (`GCLI_ACCESS_TOKEN` / `list_plugin_accounts`, senza file su disco).

---

## 3. 🔑 Gestione Autenticazione Offline Permanente (A Vita)

A differenza dei token effimeri che scadono dopo 7 giorni quando l'app GCP si trova in stato *"Testing"*, l'ecosistema Back-Office richiede che l'app sia pubblicata in stato **"In produzione"** (Publish App su Google Cloud Console). In questo modo il `refresh_token` non scade mai.

### 3.1 Flusso di Autenticazione Iniziale
Se il plugin `gcalendar` non è ancora autenticato:
```powershell
# 1. Avvio autenticazione tramite la CLI ufficiale
gcalendar auth login
```
La CLI avvia un server di callback locale, apre il browser (o stampa l'URL OAuth). L'utente concede i permessi e il token viene salvato automaticamente in:
`C:\Users\<utente>\.gemini\antigravity\plugin_data\gcalendar\token.json`

### 3.2 Verifica dello Stato di Connessione
```powershell
# Verifica 1: Tramite CLI ufficiale
gcalendar auth status

# Verifica 2: Tramite modulo Python autonomo
python calendar_tool.py status

# Verifica 3: Tramite Sidecar REST
Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/status"
```

Output atteso dal Sidecar (`/calendar/status`):
```json
{
  "status": "connected",
  "valid": true,
  "expired": false,
  "has_refresh_token": true
}
```

---

## 4. 🚀 Sinossi Completa dei Comandi Verificati

### 4.1 Consultazione Agenda & Eventi

#### 📅 Agenda di Oggi
- **Via Fast REST Sidecar (Metodo Raccomandato)**:
  ```powershell
  Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/today" | ConvertTo-Json -Depth 4
  ```
- **Via Python Tool**:
  ```powershell
  python calendar_tool.py today
  python calendar_tool.py today --json
  ```
- **Via CLI Ufficiale (Output Compatto)**:
  ```powershell
  gcalendar readonly today
  # Con output strutturato JSON:
  gcalendar readonly today --json
  ```

#### 📆 Eventi per Data Specifica o Intervallo
- **Via CLI Ufficiale (Tabella Dettagliata)**:
  ```powershell
  gcalendar readonly events --date 2026-11-04
  gcalendar readonly events --date 2026-11-04 --json
  gcalendar readonly events --start 2026-11-04T08:00:00+01:00 --end 2026-11-04T20:00:00+01:00 --max 10
  ```
- **Via Fast REST Sidecar**:
  ```powershell
  Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/events?start=2026-11-04T00:00:00%2B01:00&end=2026-11-04T23:59:59%2B01:00&limit=10"
  ```
- **Via Python Tool**:
  ```powershell
  python calendar_tool.py list --start 2026-11-04T00:00:00+01:00 --end 2026-11-04T23:59:59+01:00
  ```

#### 🔍 Ricerca Eventi per Parola Chiave
```powershell
# CLI Ufficiale:
gcalendar readonly search "Riunione"
gcalendar readonly search "Allineamento" --json

# Python Tool:
python calendar_tool.py search "Riunione"
```

#### ⚡ Analisi Conflitti & Disponibilità Libera (Solo CLI Ufficiale)
```powershell
# Rilevamento sovrapposizioni e conflitti per la giornata odierna
gcalendar readonly conflicts

# Individuazione automatica del prossimo blocco orario libero
gcalendar readonly next-free

# Verifica stato free/busy
gcalendar readonly freebusy
```

---

### 4.2 Creazione, Modifica ed Eliminazione Eventi

> [!IMPORTANT]
> **Esecuzione Diretta in 1 Prompt (Default su comando esplicito pulito)**:
> Su ordine diretto dell'utente (`crea`, `sposta`, `modifica`), dopo verifica preventiva che l'evento sia univoco e lo slot di destinazione libero (zero sovrapposizioni/conflitti) e con `sendUpdates="none"`, **eseguire subito** la modifica senza chiedere conferma e restituire il riepilogo *a modifica avvenuta*.
>
> **Quando fermarsi e chiedere conferma (obbligatoria)**:
> 1. Conflitto/sovrapposizione oraria, giorno festivo o blocco giornata;
> 2. Ambiguità su quale evento modificare o tra singola istanza e serie ricorrente;
> 3. Cancellazione o scrittura massiva/bulk (es. `sync-gcal`);
> 4. Notifiche email agli invitati (`sendUpdates != none`);
> 5. Proposta proattiva non ordinata esplicitamente dall'utente.

#### ➕ Creazione di un Evento
- **Via Fast REST Sidecar**:
  ```powershell
  $body = @{
      summary = "Riunione di Coordinamento"
      start = "2026-11-04T16:00:00+01:00"
      end = "2026-11-04T17:00:00+01:00"
      description = "Punto settimanale sullo stato avanzamento progetti."
      location = "Google Meet"
  } | ConvertTo-Json
  Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/events" -Method POST -Body $body -ContentType "application/json"
  ```

- **Via Python Tool**:
  ```powershell
  python calendar_tool.py create --summary "Riunione di Coordinamento" --start "2026-11-04T16:00:00+01:00" --end "2026-11-04T17:00:00+01:00" --desc "Punto settimanale" --loc "Google Meet"
  ```

- **Via CLI Ufficiale**:
  ```powershell
  gcalendar mutate create --summary "Riunione di Coordinamento" --start 2026-11-04T16:00:00+01:00 --end 2026-11-04T17:00:00+01:00 --description "Punto settimanale" --send-updates none
  ```

#### ✏️ Spostamento / Modifica di un Evento
- **Via Fast REST Sidecar**:
  ```powershell
  $body = @{
      id = "<EVENT_ID>"
      start = "2026-11-04T15:00:00+01:00"
      end = "2026-11-04T15:45:00+01:00"
      send_updates = "none"
  } | ConvertTo-Json
  Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/events/update" -Method POST -Body $body -ContentType "application/json"
  ```

- **Via Python Tool**:
  ```powershell
  python calendar_tool.py update "<EVENT_ID>" --start "2026-11-04T15:00:00+01:00" --end "2026-11-04T15:45:00+01:00" --send-updates none
  ```

- **Via CLI Ufficiale**:
  ```powershell
  gcalendar mutate update "<EVENT_ID>" --start 2026-11-04T15:00:00+01:00 --end 2026-11-04T15:45:00+01:00 --send-updates none
  ```

#### ❌ Eliminazione di un Evento
- **Via Fast REST Sidecar**:
  ```powershell
  $body = @{ id = "<EVENT_ID>" } | ConvertTo-Json
  Invoke-RestMethod -Uri "http://127.0.0.1:3055/calendar/events/delete" -Method POST -Body $body -ContentType "application/json"
  ```

- **Via Python Tool**:
  ```powershell
  python calendar_tool.py delete "<EVENT_ID>"
  ```

- **Via CLI Ufficiale**:
  ```powershell
  gcalendar mutate delete "<EVENT_ID>" --send-updates none
  ```

---

## 5. 🖥️ Visualizzazione In-IDE: Frameless Docked Overlay

Quando l'utente richiede di visualizzare o aprire il calendario a schermo intero durante la sessione di coworking:

```powershell
# Apertura con Docking automatico a filo tra Explorer e Chat
python open_doc.py calendar
# oppure tramite gli alias registrati:
python open_doc.py cal
python open_doc.py agenda
```

### 5.1 Meccanismo di Incastonatura Geometrica
1. `open_doc.py` scansiona i pixel a `Y=50` del monitor tramite Windows GDI (`BitBlt`).
2. Rileva se la **Primary Sidebar** è aperta (X: 0 $\rightarrow$ 382) o chiusa (X: 0 $\rightarrow$ 50).
3. Rileva il bordo della **Secondary Sidebar** (Chat con l'Agente fissa a destra a X: 1481).
4. Calcola lo spazio esatto (es. 1099x997 px) e attiva il task interattivo `AntigravityDocViewer`.
5. Apre Google Calendar in modalità browser `--app="https://calendar.google.com"` con `Always-On-Top`.
6. L'utente ottiene la visuale completa del calendario al centro dell'IDE, mantenendo la chat dell'agente sempre accessibile e operativa sulla destra.

---

## 6. 📋 Protocollo Operativo Standard per l'Agente

Quando l'utente richiede qualsiasi interazione con il calendario:
1. **Fase di Lettura Preventiva**: Consultare sempre l'agenda con `GET /calendar/today` o `calendar_tool.py today` per comprendere impegni preesistenti prima di proporre fasce orarie.
2. **Formattazione Sintetica**: Rispondere con una lista compatta e leggibile:
   `• 14:15 - 15:00: Riunione Cliente Rossi S.r.l.`  
   `• 15:05 - 15:50: Allineamento Commercialista`  
   `• 17:30 - 18:15: Call Fornitore Bianchi`
3. **Verifica Preventiva & Azione Diretta**: verificare sempre sovrapposizioni e univocità dell'evento. Se l'ordine è esplicito, lo slot è libero e `sendUpdates="none"`, eseguire subito la creazione/spostamento e riepilogare l'esito; se invece c'è conflitto, ambiguità, cancellazione, scrittura massiva o inviti email a terzi, fermarsi e chiedere conferma.
4. **Offset Temporale Obbligatorio**: Impostare sempre `+01:00` (inverno) o `+02:00` (estate).
5. **Zero Spam Partecipanti**: Assicurarsi che `--send-updates none` sia sempre garantito salvo esplicita richiesta contraria.
6. **Pipeline Cross-Module Atomica (`< 1,5s`) & Procedure Dedicate**: per flussi cross-modulo (es. agenda giornaliera ➔ lettura DB/Docs ➔ preparazione bozza email), concatenare gli endpoint REST di `:3055` (`GET :3055/calendar/today` ➔ DB/Docs ➔ `POST :3055/*/drafts`). Per agende con regole aziendali/orari fissi (es. `PROC-xxx`), attivare sempre la procedura dedicata invece di query manuali.
