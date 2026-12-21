# Cloudflare Mail Bridge (`v2.4.0`)

Bridge HTTPS ➔ IMAP/SMTP su **Cloudflare Workers (`cloudflare:sockets`)** con storage stato predefinito su **Durable Object SQLite `BridgeStateDO` (`BRIDGE_STATE_DO`)** (Piano Free: `100.000` righe scritte/giorno, `5.000.000` righe lette/giorno, zero limite KV `1.000` write/giorno) e fallback automatico retrocompatibile per eventuali Worker legacy su **KV `BRIDGE_STATE_KV`**. Consente alla Back-Office Agents Suite (anche da sandbox remote con porte TCP 993/465/587 bloccate) di operare in sicurezza su caselle email ordinarie e PEC.

## Setup Rapido 1-Comando (Zero-Friction — Consigliato)

Lo script [`provision_worker.py`](./provision_worker.py) (100% Python stdlib) esegue in un solo comando tutto il ciclo senza mai toccare `wrangler.toml` e senza mai stampare segreti a schermo o nella riga di comando:
- genera un file TOML temporaneo (rimosso automaticamente a fine deploy, salvo `--keep-toml`);
- genera `BRIDGE_SECRET` in memoria (`secrets.token_urlsafe(36)`) e lo inietta via `stdin` su Cloudflare;
- esegue il deploy, estrae l'URL live `*.workers.dev` e salva `MAIL_BRIDGE_URL` + `MAIL_BRIDGE_TOKEN` nel Credentials Vault **in memoria** (`--portable` + `--sync-cache`, più `--sync-up` opzionale su Google Drive).

```powershell
# Metodo Raccomandato su PC Cliente (Zero Tracce OAuth su disco):
# L'installatore imposta in RAM un token Cloudflare scoped SOLO a "Workers Scripts: Edit"
$env:CLOUDFLARE_API_TOKEN = "<token-scoped-workers-edit>"

# 1 comando atomico (deploy + secret via stdin + Vault + sync-up Google Drive)
python infra/cloudflare_mail_bridge/provision_worker.py `
  --slug "<cliente>" `
  --allowed-hosts "mail.cliente.it,*.aruba.it,*.pec.it" `
  --sync-up
```

```powershell
# Alternativa Fallback OAuth sul PC del cliente (disconnette automaticamente Wrangler a fine deploy!)
npx wrangler login
python infra/cloudflare_mail_bridge/provision_worker.py `
  --slug "<cliente>" `
  --allowed-hosts "mail.cliente.it,*.aruba.it,*.pec.it" `
  --sync-up --logout-after

# Simulazione senza deploy né scritture Vault (verifica slug, allowlist, TOML e auth)
python infra/cloudflare_mail_bridge/provision_worker.py `
  --slug "<cliente>" --allowed-hosts "mail.cliente.it" --dry-run --json
```

*(Opzioni utili: `--allow-smtp-send false` per clienti read/draft-only con HTTP `403` su `smtp_send`, `--name <nome-esplicito>`, `--account-id <ID>`, `--keep-toml`, `--json`.)*

> **Account Cloudflare multipli**: se la sessione Cloudflare dell'Agevolatore ha accesso a più account/organizzazioni, passare `--account-id <CLOUDFLARE_ACCOUNT_ID>` oppure impostare `$env:CLOUDFLARE_ACCOUNT_ID` prima del lancio (l'elenco degli ID è visibile con `npx wrangler whoami`).

## Architettura (Opzione 1A: 1 Worker per Cliente)

- **Zero segreti in codice**: `BRIDGE_SECRET` vive esclusivamente nei Cloudflare Secrets (`wrangler secret put`).
- **Anti-SSRF & Allowlist**:
  - Porte fisse consentite: IMAP `993, 143` | SMTP `465, 587`.
  - Blocco categorico di IP letterali (IPv4/IPv6), `localhost`, `*.local`, `*.internal`, `*.localhost`.
  - `ALLOWED_HOSTS` opzionale in `wrangler.toml` (es. `mail.azienda.it,*.aruba.it,*.pec.it`).
- **Safe Drafts Edge Guard**: `ALLOW_SMTP_SEND = "false"` blocca `smtp_send` con HTTP `403`.
- **Cloudflare Free Friendly (`10 ms` CPU / `128 MB` RAM)**:
  - `ByteStream` a coda di chunk $O(N)$ (zero ricopie quadratiche).
  - `dotStuffAndTerminateSmtp` 2-pass su `Uint8Array` (singola allocazione).
  - Parsing leggero `BODYSTRUCTURE` + download selettivo parti (`imap_fetch_part`) per evitare download di allegati pesanti non richiesti.

## Deploy Rapido (Fase 1A — Account CF Agevolatore / Fase 2 — Account Cliente)

```powershell
cd infra/cloudflare_mail_bridge

# 1. Crea configurazione locale (ignorata da Git)
Copy-Item wrangler.toml.example wrangler.toml
# Modifica `name = "mail-bridge-<slug-cliente>"` e opzionalmente `ALLOWED_HOSTS`

# 2. Login Cloudflare (account Agevolatore in Fase 1A, account Cliente in Fase 2)
npx wrangler login

# 3. Deploy del Worker
npx wrangler deploy

# 4. Imposta il secret di autenticazione (>= 16 char, es. 48 hex random)
npx wrangler secret put BRIDGE_SECRET
```

## Verifica `ping`

```powershell
curl.exe -s --max-time 10 -X POST "https://mail-bridge-<slug-cliente>.<subdominio>.workers.dev" `
  -H "Authorization: Bearer <BRIDGE_SECRET>" `
  -H "Content-Type: application/json" `
  -d '{"action":"ping"}'
```

Risposta attesa:
```json
{"ok":true,"service":"ag-cf-mail-bridge","version":"2.4.0","smtp_enabled":true,"kv_configured":true,"storage_backend":"durable_object","ts":"..."}
```

## Rotazione `BRIDGE_SECRET`

1. Genera un nuovo token random (>= 32 char).
2. Aggiorna il secret sul Worker: `npx wrangler secret put BRIDGE_SECRET`.
3. Aggiorna il valore nel vault credenziali della suite (`tools/credentials_manager.py`) o nella configurazione account locale.

## Test Unitari (Node.js)

```powershell
npm test
# oppure:
node test_worker_unit.mjs
```
