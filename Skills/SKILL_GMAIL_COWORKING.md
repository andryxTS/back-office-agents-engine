---
name: gmail-coworking
description: Guida operativa completa per il coworking collaborativo su Gmail, consultazione email, download allegati, principio delle Bozze Sicure, integrazione REST nel demone Sidecar (:3055) e visualizzazione In-IDE docked al millimetro.
---

# Skill: Coworking Collaborativo su Gmail

> [!IMPORTANT]
> **Priorità Casella & Plugin Nativo `gmail`**:
> 1. **NON usare Gmail prima della casella primaria aziendale** se `email_ordinaria.indirizzo_primario` in `profilo_azienda.json` non è `@gmail.com` (interroga sempre prima `email_tool.py`; passa a Gmail solo se il primario dà 0 risultati o su richiesta esplicita).
> 2. **Plugin nativo `gmail` (Priorità 1 su `@gmail.com`)**: se `list_plugin_accounts` mostra `plugin gmail` connesso, usa direttamente la CLI Go nativa (`gmail readonly search "<query>"`, `gmail readonly read "<query>"`, `gmail mutate create-draft ...` — vedi skill `gmail`), evitando errori `invalid_grant` del vecchio `gmail_token.json`. Usa `gmail_tool.py` solo come fallback legacy.
> 3. **Setup Iniziale & Provisioning Multi-PC**: Per l'installazione su un nuovo PC, la configurazione iniziale del progetto Google Cloud, la generazione dei token permanenti e il setup dell'infrastruttura locale (Sidecar, Docking, Bridge AHK), fare riferimento alla Master Skill:
> 👉 [`SKILL_INSTALLAZIONE_BACKOFFICE.md`](./SKILL_INSTALLAZIONE_BACKOFFICE.md)

Questa skill definisce l'architettura tecnica e il flusso operativo per consentire all'agente di interagire in modo rapido, sicuro e trasparente con la casella email (**Gmail** — account `<utente>@gmail.com`), azzerando il rischio di invii accidentali e garantendo la massima continuità operativa senza interruzioni per l'utente.

---

## 1. 🎯 Obiettivo & Filosofia Coworking

### 1.1 Duplice Modalità Operativa: "Bozze Sicure" vs "Invio Diretto Autorizzato"
La gestione delle comunicazioni via posta elettronica adotta una rigida politica di sicurezza che separa la composizione autonoma dall'effettiva spedizione:

1. **Modalità Predefinita "Bozze Sicure" (`draft` — DEFAULT OBBLIGATORIO)**:
   - **Divieto Assoluto di Invio Diretto Autonomo**: L'agente non spedisce MAI email direttamente in autonomia quando elabora testi, sintesi o proposte.
   - **Flusso a Bozza**: Qualsiasi richiesta di stesura o risposta via email viene elaborata creando una **Bozza Gmail (`draft`)** tramite `users.drafts.create`.
   - **Controllo Umano Finale**: L'utente può aprire Gmail incastonato nell'IDE o nel proprio browser, verificare il testo, la formattazione, i destinatari e procedere all'invio con un singolo clic consapevole.

2. **Modalità "Invio Diretto Autorizzato" (`send` — Conferma configurabile per canale `email`)**:
   - **Controllo Policy (`tools/send_policy_manager.py`)**: prima di preparare o spedire su richiesta dell'utente, verifica `python tools/send_policy_manager.py check-send --channel email --json`.
     - Con `require_confirmation: true` (default): crea bozza e invia con `send` **solo** dopo conferma esplicita; subito dopo l'invio confermato, se `should_offer_auto_send` è `true` (max 1/settimana, max 5), aggiungi `suggested_hint` ed esegui `python tools/send_policy_manager.py record-prompt --channel email --json`. Se l'utente accetta, esegui `set --channel email --require-confirmation false --json`.
     - Con `require_confirmation: false` (invio diretto abilitato nelle Impostazioni Back-Office o via chat): su richiesta esplicita dell'utente di inviare un'email puoi spedire direttamente senza seconda conferma (solo se destinatario/indirizzo è inequivocabile: se l'utente indica solo un nome parziale o ambiguo e non è un invio ripetitivo sullo stesso contatto, chiedi prima conferma sul destinatario).
   - **Spedizione Reale**: L'agente invoca `users.messages.send` tramite `gmail_tool.send_message(...)`, trasmettendo il messaggio all'istante tramite i server Google Workspace.
   - **Nessuno Scope Aggiuntivo Richiesto**: Lo scope `https://www.googleapis.com/auth/gmail.compose` già presente e concesso in `gmail_token.json` abilita nativamente sia la composizione di bozze che la trasmissione finale (`send`), senza richiedere alcun consenso o autorizzazione supplementare.

### 1.2 Zero Interruzioni Utente (Offline Refresh Token)
L'autenticazione è configurata con `access_type='offline'` e `prompt='consent'`. Il file locale [`gmail_token.json`](../gmail_token.json) racchiude un `refresh_token` permanente:
- **Auto-Refresh Silenzioso**: Ogni operazione rinfresca automaticamente il token d'accesso in memoria in ~150ms tramite `google.auth.transport.requests.Request()`.
- **Nessun Pop-up Ripetitivo**: Una volta autorizzato, l'utente non viene mai disturbato da nuove richieste di consenso o finestre di login.

---

## 2. 🏛️ Architettura Tecnica

Il sistema si compone di quattro moduli disaccoppiati e complementari:

```
┌────────────────────────────────────────────────────────┐
│                   Antigravity Agent                    │
└────────┬──────────────────────┬──────────────────────┬─┘
         │                      │                      │
   CLI / Subprocess         REST HTTP              App Docking
         │                      │                      │
         ▼                      ▼                      ▼
┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐
│  gmail_tool.py   │   │ docs_sidecar.py  │   │   open_doc.py    │
│  (CLI & Libreria)│   │  (Porta 3055)    │   │  (Docking IDE)   │
└────────┬─────────┘   └────────┬─────────┘   └────────┬─────────┘
         │                      │                      │
         └──────────┬───────────┘                      ▼
                    ▼                          Finestra Brave/Chrome
         ┌─────────────────────┐               Docked al Millimetro
         │    auth_gmail.py    │               "https://mail.google.com"
         │ (gmail_token.json)  │
         └──────────┬──────────┘
                    ▼
          Google Gmail API v1
```

### 2.1 `auth_gmail.py` - Gestore Autenticazione & Token Isolato
- **Porta Dedicata**: Listener HTTP temporaneo su `http://localhost:8085/oauth/callback`.
- **Protezione PKCE**: Salvataggio preventivo del `code_verifier` in `scratch/oauth_state.json` per garantire lo scambio del codice anche in caso di redirect asincroni.
- **Isolamento Rigoroso**: Opera esclusivamente su `gmail_token.json` con gli scope minimali e mirati:
  - `https://www.googleapis.com/auth/gmail.readonly` (ricerca, lettura email e download allegati)
  - `https://www.googleapis.com/auth/gmail.compose` (creazione e gestione bozze, nonché invio diretto autorizzato via `users.messages.send`)

### 2.2 `gmail_tool.py` - Core Engine & CLI Standalone
Modulo Python ad alte prestazioni e strumento CLI autonomo:
- **Decodifica MIME Ricorsiva**: Visita ad albero delle parti `multipart/alternative`, `multipart/mixed` e `multipart/related`.
- **Sanitizzazione HTML**: Parser nativo (`HTMLTextExtractor`) che converte il markup in testo formattato markdown leggibile e compatto, preservando elenchi puntati e link.
- **Supporto Allegati**: Download binario resiliente basato su `attachmentId`.
- **Creazione Bozze & Invio Diretto**: Composizione conforme a RFC 2822 / MIME multipart (Plain text + HTML facoltativo) con supporto nativo sia per creazione bozze (`create_draft`) sia per invio diretto autorizzato (`send_message`).

### 2.3 `docs_sidecar.py` - Integrazione REST Demone (:3055)
Il demone locale Sidecar (già attivo per Google Docs su porta 3055) espone endpoint HTTP ad altissima velocità con pool di connessioni riutilizzabili:
- `GET /health` $\rightarrow$ verifica stato demone e presenza `gmail_enabled: true`.
- `GET /gmail/search?q={query}&limit={n}` $\rightarrow$ ricerca rapida messaggi con metadati.
- `GET /gmail/messages/{id}` $\rightarrow$ recupero istantaneo corpo decodificato e allegati.
- `POST /gmail/drafts` $\rightarrow$ creazione bozza via payload JSON `{ "to": "...", "subject": "...", "body": "...", "html": "..." }`.
- `POST /gmail/send` $\rightarrow$ invio diretto autorizzato via payload JSON `{ "to": "...", "subject": "...", "body": "...", "html": "..." }`.

### 2.4 `open_doc.py` - Visualizzazione In-IDE Docked al Millimetro
- Registrato in `DOCS_REGISTRY` con gli alias `gmail` e `mail`.
- Scansiona in 25ms la geometria dell'IDE (Explorer a sinistra, Chat a destra, eventuale Terminale in basso).
- Incastona `https://mail.google.com` nello spazio centrale dell'editor con `Always-On-Top` autenticato sul browser dell'utente.

---

## 3. ⚡ Guida ai Comandi Rapidi (Cheat Sheet)

### 3.1 Utilizzo da Riga di Comando (CLI `gmail_tool.py`)

#### 🔍 1. Ricerca Messaggi
Cerca email con filtri nativi di Gmail (output formattato o JSON puro):
```powershell
# Cerca le ultime email non lette (default: max 10)
python gmail_tool.py search "is:unread"

# Cerca email recenti di lavoro con limite personalizzato
python gmail_tool.py search "from:ordine newer_than:7d" --limit 5

# Output in JSON grezzo (per parsing programmatico)
python gmail_tool.py search "has:attachment filename:pdf" --json
```

#### 📖 2. Lettura Dettagliata di un'Email
Estrae mittente, destinatari, data, oggetto, etichette, allegati e corpo ripulito:
```powershell
python gmail_tool.py read 192f1b4c8a2b3c4d

# Con output JSON completo:
python gmail_tool.py read 192f1b4c8a2b3c4d --json
```

#### ✉️ 3. Creazione di una Bozza ("Bozze Sicure")
Compone una bozza pronta per l'ispezione su Gmail senza inviarla:
```powershell
python gmail_tool.py draft `
  --to "destinatario@esempio.com" `
  --subject "Invio Preventivo Revisionato" `
  --body "Gentile Cliente,\n\nin allegato trova il preventivo aggiornato.\n\nCordiali saluti,\nMario Rossi"
```

#### 📎 4. Download di un Allegato
Scarica un file allegato specificando l'ID del messaggio e l'ID dell'allegato:
```powershell
python gmail_tool.py attachment 192f1b4c8a2b3c4d "ANGjdJ8..." --out "./allegato_ricevuto.pdf"
```

#### 📤 5. Invio Diretto Autorizzato (Invio Reale via Gmail API)
Trasmette realmente l'email tramite Google Workspace (`users.messages.send`):
```powershell
python gmail_tool.py send `
  --to "destinatario@esempio.com" `
  --subject "Invio Preventivo Revisionato" `
  --body "Gentile Cliente,\n\nin allegato rimettiamo il preventivo aggiornato.\n\nCordiali saluti,\nMario Rossi" `
  --html "<p>Gentile Cliente,<br><br>in allegato rimettiamo il preventivo aggiornato.<br><br>Cordiali saluti,<br>Mario Rossi</p>"
```
> [!WARNING]
> **Vincolo Tassativo di Autorizzazione**: Il comando `send` deve essere utilizzato **SOLO ed ESCLUSIVAMENTE** quando l'utente impartisce un ordine esplicito e consapevole di spedizione (es. *"Invia questa email", "Spedisci subito"*). Non utilizzare mai `send` per composizioni o risposte autonome dell'agente.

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

### 3.3 Visualizzazione In-IDE Docked Overlay

Per aprire Gmail perfettamente incastonato al centro dell'IDE Antigravity:
```powershell
python open_doc.py gmail
# oppure
python open_doc.py mail
```
*Risultato*: La web app di Gmail si posiziona a filo tra la sidebar e la chat, consentendo all'utente di consultare la posta o verificare la bozza appena generata senza mai cambiare finestra o abbandonare l'IDE.

---

## 4. 🛠️ Troubleshooting & Best Practice

### 4.1 Abilitazione Gmail API su Google Cloud Console (Errore 403 `accessNotConfigured`)
Se l'esecuzione di un comando restituisce:
> `HttpError 403: "Gmail API has not been used in project <GCP_PROJECT_NUMBER> before or it is disabled..."`

- **Causa**: L'API Gmail non è ancora stata attivata nel progetto GCP (`<GCP_PROJECT_ID>`).
- **Risoluzione Immediata**:
  1. Apri con il browser il link diretto:  
     👉 [Abilita Gmail API su Google Cloud Console](https://console.developers.google.com/apis/api/gmail.googleapis.com/overview?project=<GCP_PROJECT_NUMBER>)
  2. Clicca sul pulsante blu **"Abilita"** (o "Enable").
  3. Il token esistente in `gmail_token.json` è già valido e **non richiede alcuna ri-autenticazione**: l'operazione successiva funzionerà immediatamente.

### 4.2 Isolamento Assoluto dei File Token
Nel workspace sono presenti più file di credenziali OAuth per servizi distinti:
- `gmail_token.json` $\rightarrow$ Esclusivo per Gmail (Scope: `gmail.readonly`, `gmail.compose`).
- `token.json` $\rightarrow$ Esclusivo per Google Docs e Google Slides Sidecar (Scope: `documents`, `presentations`).
- `plugin_data/gsheets/token.json` $\rightarrow$ Esclusivo per la CLI Google Sheets.

> ⚠️ **REGOLA AUREA**: Non tentare MAI di unificare o sovrascrivere questi token l'uno con l'altro. Gli scope sono rigidamente distinti per ciascun servizio; scambiare i token provocherà inevitabilmente errori `403 Insufficient Permission`.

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
