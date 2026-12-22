---
name: gmail-coworking
description: Guida operativa completa per il coworking collaborativo su Gmail, consultazione email, download allegati, principio delle Bozze Sicure, integrazione REST nel demone Sidecar (:3055) e visualizzazione In-IDE docked al millimetro.
---

# Skill: Coworking Collaborativo su Gmail

> [!IMPORTANT]
> **Priorità Casella & Plugin Nativo `gmail`**:
> 1. **NON usare Gmail prima della casella primaria aziendale** se `email_ordinaria.indirizzo_primario` in `profilo_azienda.json` non è `@gmail.com` (interroga sempre prima `email_tool.py`; passa a Gmail solo se il primario dà 0 risultati o su richiesta esplicita).
> 2. **Plugin nativo `gmail` (Priorità 1 su `@gmail.com`)**: se `list_plugin_accounts` mostra `plugin gmail` connesso, usa la Go CLI nativa (`gmail readonly search "<query>" --max N`, `gmail readonly read "<query>" --max N`, `gmail readonly get <id>`, `gmail mutate create-draft ...` — vedi Sez. 3.0 e skill `gmail`), evitando errori `invalid_grant` del vecchio `gmail_token.json`. Usa `gmail_tool.py` solo come fallback legacy.
> 3. **Setup Iniziale & Multi-PC**: vedi [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md).

Questa skill definisce l'architettura e il flusso operativo per interagire con caselle `@gmail.com` azzerando il rischio di invii accidentali.

---

## 1. 🎯 Obiettivo & Filosofia Coworking

### 1.1 Bozze Sicure vs Invio Diretto Autorizzato
1. **Default Obbligatorio — Bozze Sicure (`draft`)**: mai spedire email in autonomia; elabora sempre una **bozza Gmail** (`gmail mutate create-draft` o `users.drafts.create`) così l'utente verifica e invia manualmente.
2. **Invio Diretto Autorizzato (`send` — Policy canale `email`)**:
   - Prima di preparare o spedire su richiesta dell'utente, esegui `python tools/send_policy_manager.py check-send --channel email --json`:
     - `require_confirmation: true` (default): crea bozza e invia con `send` **solo** dopo conferma esplicita. Subito dopo, se `should_offer_auto_send` è `true` (max 1/sett., max 5), aggiungi `suggested_hint` e chiama `python tools/send_policy_manager.py record-prompt --channel email --json`; se accetta, `set --channel email --require-confirmation false --json`.
     - `require_confirmation: false`: su ordine esplicito dell'utente puoi inviare direttamente senza seconda conferma **solo se il destinatario è inequivocabile** (altrimenti chiedi conferma).
   - **Spedizione & Scope**: `gmail mutate send` o `gmail_tool.send_message(...)` (`users.messages.send`). Lo scope `https://www.googleapis.com/auth/gmail.compose` già presente in `gmail_token.json` copre sia `draft` sia `send`.

### 1.2 Offline Refresh Token (`gmail_token.json`)
Il token [`gmail_token.json`](../gmail_token.json) (`access_type='offline'`, `prompt='consent'`) include un `refresh_token` permanente: `google.auth.transport.requests.Request()` aggiorna l'access token in memoria (~150ms) senza nuovi pop-up.

---

## 2. 🏛️ Architettura Tecnica (Fallback Python & Sidecar)

- **`auth_gmail.py`**: callback `http://localhost:8085/oauth/callback`, PKCE in `scratch/oauth_state.json`, scrive `gmail_token.json` con scope `https://www.googleapis.com/auth/gmail.readonly` e `https://www.googleapis.com/auth/gmail.compose`.
- **`gmail_tool.py`**: CLI/libreria standalone; decodifica MIME ricorsiva (`multipart/*`), `HTMLTextExtractor` ➔ testo pulito, download allegati (`attachmentId`), bozze (`create_draft`) e invio autorizzato (`send_message`).
- **`docs_sidecar.py` (`:3055`)**: endpoint REST veloci senza spawn Python:
  - `GET /health` (`gmail_enabled: true`)
  - `GET /gmail/search?q={query}&limit={n}` | `GET /gmail/messages/{id}`
  - `POST /gmail/drafts` | `POST /gmail/send` (JSON: `{ "to", "subject", "body", "html" }`)
- **`open_doc.py`**: alias `gmail` / `mail` per aprire `https://mail.google.com` in finestra dedicata.

---

## 3. ⚡ Guida ai Comandi Rapidi (Cheat Sheet)

### 3.0 Go CLI Nativa `gmail` (Priorità 1 se plugin connesso)
Usa sempre i namespace espliciti **`readonly`** e **`mutate`** (`--legacy-mode` è `deprecated` di default):
```powershell
# Ricerca (default --max 10) e lettura completa per query (default --max 5)
gmail readonly search "is:unread" --max 10 --json
gmail readonly read "from:ordine newer_than:7d" --max 3 --json

# Dettaglio singolo messaggio per ID, bozze e allegati
gmail readonly get 192f1b4c8a2b3c4d --json
gmail readonly drafts --max 10
gmail readonly download-attachment 192f1b4c8a2b3c4d "ANGjdJ8..." "./allegato.pdf"

# Bozze sicure e invio diretto autorizzato (aggiungi --file <path> o --html/--md se serve)
gmail mutate create-draft --to "dest@esempio.com" --subject "Preventivo" --body "Testo..."
gmail mutate send --to "dest@esempio.com" --subject "Conferma" --body "Testo..."
```
> [!CAUTION]
> **Anti-Errore Go CLI `gmail`**:
> - **NO comandi inventati**: non esistono `gmail messages list`, `gmail messages get`, né `gmail search` senza `readonly`.
> - **NO flag errati**: sulla Go CLI usa `--max N` (**MAI** `--max-results` o `--limit`; `--limit` vale solo per `gmail_tool.py`).
> - **Query come 1 solo argomento quotato**: racchiudi sempre le query multi-parola tra virgolette (`gmail readonly search "parola1 parola2"`), altrimenti la CLI fallisce con `accepts 1 arg(s), received N`.
> - **Fallback immediato su `no credentials found`**: se `gmail` risponde `no credentials found: run 'gmail auth login'`, il plugin Go non è autenticato su questo PC ➔ passa subito a `python gmail_tool.py` (o `python email_tool.py` per caselle IMAP/PEC) senza ritentare `gmail` e senza chiedere all'utente `gmail auth login`.
> - **`read` vs `get`**: `gmail readonly read "<query>"` cerca per query; per leggere un messaggio noto per ID usa `gmail readonly get <messageID>`.

### 3.1 Fallback Legacy da Riga di Comando (`gmail_tool.py`)

#### 🔍 1. Ricerca Messaggi (`--limit` / `-n`)
```powershell
python gmail_tool.py search "is:unread"
python gmail_tool.py search "from:ordine newer_than:7d" --limit 5 --json
```

#### 📖 2. Lettura Dettagliata per ID
```powershell
python gmail_tool.py read 192f1b4c8a2b3c4d
python gmail_tool.py read 192f1b4c8a2b3c4d --json
```

#### ✉️ 3. Creazione Bozza ("Bozze Sicure")
```powershell
python gmail_tool.py draft `
  --to "destinatario@esempio.com" `
  --subject "Invio Preventivo Revisionato" `
  --body "Gentile Cliente,\n\nin allegato trova il preventivo aggiornato.\n\nCordiali saluti,\nMario Rossi"
```

#### 📎 4. Download Allegato
```powershell
python gmail_tool.py attachment 192f1b4c8a2b3c4d "ANGjdJ8..." --out "./allegato_ricevuto.pdf"
```

#### 📤 5. Invio Diretto Autorizzato (`users.messages.send`)
```powershell
python gmail_tool.py send `
  --to "destinatario@esempio.com" `
  --subject "Invio Preventivo Revisionato" `
  --body "Gentile Cliente,\n\nin allegato rimettiamo il preventivo aggiornato." `
  --html "<p>Gentile Cliente,<br><br>in allegato rimettiamo il preventivo aggiornato.</p>"
```
> [!WARNING]
> **Vincolo Tassativo**: usa `send` **SOLO** su ordine esplicito dell'utente (o con `require_confirmation: false` e destinatario inequivocabile). Mai inviare in autonomia.

---

### 3.2 Utilizzo via API REST Sidecar (Porta 3055)

Se il demone `docs_sidecar.py` è già in esecuzione, l'agente o qualsiasi client locale possono effettuare chiamate HTTP ad altissima velocità senza spawnare processi Python:

#### Verifica Stato:
```powershell
(Invoke-RestMethod -Uri "http://127.0.0.1:3055/health").gmail_enabled
```

#### Ricerca Email via REST:
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:3055/gmail/search?q=is:unread&limit=5"
```

#### Lettura Dettaglio via REST:
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:3055/gmail/messages/192f1b4c8a2b3c4d"
```

#### Creazione Bozza via REST:
```powershell
$body = @{
    to = "cliente@dominio.it"
    subject = "Riepilogo incontro"
    body = "Ciao, ecco i punti discussi..."
} | ConvertTo-Json

Invoke-RestMethod -Uri "http://127.0.0.1:3055/gmail/drafts" -Method Post -Body $body -ContentType "application/json"
```

#### Invio Diretto Autorizzato via REST:
```powershell
$sendBody = @{
    to = "cliente@dominio.it"
    subject = "Conferma Incontro e Documentazione"
    body = "Gentile Cliente, confermiamo la ricezione del materiale e l'appuntamento concordato."
} | ConvertTo-Json

Invoke-RestMethod -Uri "http://127.0.0.1:3055/gmail/send" -Method Post -Body $sendBody -ContentType "application/json"
```

---

### 3.3 Apertura Web App (`open_doc.py`)
```powershell
python open_doc.py gmail   # alias: mail
```

---

## 4. 🛠️ Troubleshooting & Best Practice

### 4.1 Errore 403 `accessNotConfigured`
Se `gmail_tool.py` restituisce `Gmail API has not been used in project ...`, attiva `gmail.googleapis.com` su Google Cloud Console (`https://console.developers.google.com/apis/api/gmail.googleapis.com/overview?project=<GCP_PROJECT_NUMBER>`); il token in `gmail_token.json` resta valido senza ri-autenticazione.

### 4.2 Isolamento Token OAuth
- `gmail_token.json`: Gmail fallback (`gmail.readonly`, `gmail.compose`)
- `token.json`: Docs/Slides (`documents`, `presentations`)
- `plugin_data/gsheets/token.json`: CLI `gsheets`

> ⚠️ **MAI** scambiare o sovrascrivere questi file: generano `403 Insufficient Permission`.

### 4.3 Prontuario Filtri di Ricerca Avanzati Gmail
La funzione di ricerca accetta tutta la sintassi ufficiale dei filtri Gmail:

| Filtro | Esempio | Descrizione |
|---|---|---|
| **Non lette** | `is:unread` | Mostra solo i messaggi non ancora aperti |
| **Data relativa** | `newer_than:2d` / `older_than:1m` | Messaggi degli ultimi 2 giorni o più vecchi di un mese |
| **Mittente** | `from:mario.rossi@pec.it` | Filtra per mittente esatto o dominio (`from:@google.com`) |
| **Destinatario** | `to:utente@gmail.com` | Filtra per destinatario |
| **Oggetto** | `subject:"fattura"` | Ricerca parole chiave nell'oggetto |
| **Allegati** | `has:attachment` | Solo email con allegati presenti |
| **Tipo File** | `filename:pdf` o `filename:xlsx` | Solo email con allegati del formato specificato |
| **Etichette** | `label:INBOX`, `label:SPAM`, `label:TRASH` | Filtra per specifica etichetta o cartella di sistema |
| **Bozze** | `is:draft` | Mostra le bozze salvate |
| **Combinazioni** | `from:commercialista has:attachment newer_than:14d` | Combina più criteri in logica AND |
