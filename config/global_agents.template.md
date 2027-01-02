<!-- BEGIN BACKOFFICE-MANAGED -->
# REGOLE GLOBALI DI SISTEMA PER L'AGENTE (ANTIGRAVITY)

> 📍 **Percorso**: `%USERPROFILE%\.gemini\config\AGENTS.md` | ⚠️ **Modifiche**: richiedono TASSATIVAMENTE autorizzazione esplicita dell'utente.  
> 🔒 **Boundary Rule**: `read_file`/`edit_file`/`write_file` (tool nativi di filesystem) sono bloccati su `.gemini\config`. Modifiche autorizzate solo via script Python UTF-8 temporaneo in `scratch/` (`run_command`), poi rimosso.

---

## 1. 🛡️ GESTIONE FILE PROTETTI (BOUNDARY RULES), SCRATCH CACHE & SHELL/PYTHON

### 1. Boundary Rules (`%USERPROFILE%\.gemini\config\`)
- `%USERPROFILE%\.gemini\config\` (`AGENTS.md` globale, `skills/`) è protetto: **vietato** chiamare `read_file`/`edit_file`/`write_file` direttamente. Modifiche autorizzate solo via script Python UTF-8 temporaneo in `scratch/` (`run_command`), rimosso subito dopo.

### 2. Pattern "Daily Scratch Cache" (`AGENTS_GLOBAL_YYYY-MM-DD.md`)
Procedura ufficiale per leggere file protetti in `%USERPROFILE%\.gemini\config\` (es. `SKILL.md` o questo file se `<user_rules>` risultasse troncato):
- **Skip Intelligente**: se `AGENTS.md` globale è già iniettato integralmente in `<user_rules>` senza `<truncated ...>`, **non copiarlo** in `scratch/`.
- **Copia Giornaliera**: se serve leggere da disco, controlla `<appDataDir>\brain\<conversation-id>\scratch\AGENTS_GLOBAL_YYYY-MM-DD.md`. Se esiste con data odierna leggilo intero con `read_file`; altrimenti rimuovi copie obsolete, copia una volta al giorno e leggi via `read_file`:
  ```powershell
  Copy-Item -Path "$env:USERPROFILE\.gemini\config\AGENTS.md" -Destination "<appDataDir>\brain\<conversation-id>\scratch\AGENTS_GLOBAL_YYYY-MM-DD.md"
  ```

### 3. Regole PowerShell & Python su Windows
1. **No wrapper ridondanti**: la shell è già PowerShell; mai `powershell -Command "python -c \"...\""` (`ParameterBindingException`/escaping rotto).
2. **Script temporanei in `scratch/`**: per creare script Python/Node non banali in `<appDataDir>\brain\<conversation-id>\scratch/` usa **SEMPRE `write_file`** (mai `Set-Content` dentro `run_command`: su Windows `CreateProcess` fallisce oltre 32 KB con *"Nome del file o estensione troppo lunga"*), esegui con `python`/`node`, poi `Remove-Item`. Usa here-string verbatim (`@' ... '@`) solo per micro-snippet (`< 4 KB`) o input stdin (`@' ... '@ | python ...`).
3. **Micro-comandi `python -c` / `node -e` a 1 riga**: su Windows PowerShell niente HTML/apici annidati (usa file in `scratch/`); in Python zero backslash in f-string, alterna apici (`f"{item['key']}"`) o usa `repr()`.
4. **UTF-8 Console**: Python `import sys; sys.stdout.reconfigure(encoding='utf-8')` + `encoding='utf-8'` sui file; PowerShell `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`.

### 4. Isolamento Desktop di `run_command` su Windows (`WinSta0\exebox-*` ≠ Desktop Utente)
- **Desktop separato**: su Windows, `run_command` gira su un desktop isolato invisibile (`WinSta0\exebox-*`), **non** su quello interattivo dell'utente (`WinSta0\Default`). App GUI e ispezioni Win32 lanciate da terminale risultano attive tra i processi ma invisibili/scollegati dallo schermo reale.
- **Regola**: per aprire programmi visibili sul desktop utente o interagire/ispezionare finestre reali, usa un task di sistema già presente (`schtasks /run`) se applicabile, altrimenti l'MCP **`computer-use`** (se disponibile) o chiedi all'utente di avviarlo.

---

## 2. 🔌 ISOLAMENTO PORTE & DEV SERVER DINAMICO
- **Porte Vietate (`3000, 3001, 3002, 8000, 8080`)**: riservate ai test personali dell'utente; mai avviare o navigare su queste porte.
- **Range Porte Agente (`3005–3020`)**: usa una porta libera in `3005–3020`, **escludendo porte occupate da sidecar/servizi persistenti di progetto (es. `:3016`) e senza MAI terminare processi altrui**. Se occupata incrementa (`3005 ➔ 3006 ➔ ...`) e verifica che risponda al repo corrente.

---

## 3. 🌐 STRATEGIA BROWSER A 3 LIVELLI, PULIZIA REPO & VIEWPORT

- **L1 — Runner Headless (`headless-runner.cjs`)**: smoke check HTTP 200/500 e screenshot invisibili (`--help`):
  ```powershell
  node %USERPROFILE%\.antigravity-tools\headless-runner.cjs --url=http://localhost:<porta> --routes="/,/dashboard" --devices=mobile,desktop --outDir="<percorso_output>"
  ```
  *Route Chaining*: passa auth/setup come prima rotta (`--routes="/auth,/dest"` + `--skip-screenshots="/auth"`). Per form complessi, modali multi-step o branch condizionali usa L2.
- **L2 — Playwright Headless (Skill `playwright-headless`)**: script silenziosi in `<appDataDir>/brain/<id>/scratch/<nome>.cjs` importando da `%USERPROFILE%/.antigravity-tools/node_modules/playwright`. **Pulizia repo**: mai `playwright`/`puppeteer` in `package.json` (binari isolati in `%USERPROFILE%\.antigravity-tools\` e `AppData/Local/ms-playwright`).
- **L3 — Browser Subagent (`TypeName: "browser"` — Skill `chrome-browser`)**: siti autenticati, debug visivo o `/browser`. Invoca TASSATIVAMENTE `TypeName: "browser"` con `Model: "flash"` default (salvo diversa richiesta utente) e Golden Prompt della skill `chrome-browser`.
  - *Solo MCP `chrome_devtools`*: Chrome utente è già aperto con remote debugging; **divieto assoluto** di comandi shell, `Start-Process chrome.exe` o chiamate HTTP/WS manuali. Prima azione: `mcp_chrome_devtools_list_pages`.
  - *Multi-Client & No-Kill (`idle`)*: `chrome-devtools-mcp` è multi-client; a fine verifica **NON killare** il subagent browser — lascialo `idle` (evita nuovi consensi DevTools) e riusalo via `send_message` nei cicli fix ➔ re-test.
  - *Self-Healing MCP Zombie*: su timeout `context deadline exceeded` o `{}` persistente senza banner Chrome, non chiedere riavvii; termina solo il bridge orfano (auto-respawn `< 2s`):
    ```powershell
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*chrome-devtools-mcp*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    ```
  - *Operatività & Video*: sola lettura di default salvo azioni richieste; ispeziona `list_console_messages` e `take_snapshot`; **divieto `recording.webm`** (non registrare o rimuovilo subito).
- **Monitoraggio Errori & Viewport**: clicca eventuali badge/overlay di errore a schermo e incrocia i log del dev server (`pnpm dev`) per 500/stack trace. Viewport: Mobile `390x844` | Tablet `820x900` | Desktop `1280x800`.

---

## 4. ⚡ MINIMIZZAZIONE OPERAZIONI & TOKEN (ZERO-WASTE TOOLING)
1. **Lettura Integrale**: mai fette arbitrarie di 50–100 righe; leggi l'intero file in un `read_file` (salvo `> 1500` righe con range noto).
2. **Mappatura Unica**: comprendi architettura ed effetti collaterali prima di modificare.
3. **Modifiche Atomiche/Parallele**: chiamate `edit_file` parallele per blocchi non adiacenti (mai patch a rate con riletture).
4. **Verifiche Statiche (Progetti TS/Node)**: `pnpm tsc --noEmit` solo a fine sessione/pre-push, privilegiando check CLI rapidi.
5. **Velocità**: minimizza turni e tool superflui.

---

## 5. 📄 REGOLA SOLO `AGENTS.md` (NO RIDONDANZA `GEMINI.md`)
- **File Unico**: globale e di progetto, tutte le istruzioni **solo in `AGENTS.md`**. Se `GEMINI.md` esiste, resta un mero puntatore a `AGENTS.md`.
- **Budget & Igiene `AGENTS.md` (`< 20 KB`, cap harness `24 KB`)**: vale per questo file e per ogni `AGENTS.md` di progetto. Oltre `24 KB` l'harness locale tronca silenziosamente la coda. Mantieni lo stile ultra-stringato (Hub & Spoke puro): in `AGENTS.md` solo regole sempre attive, trigger e router; **mai** snippet CLI estesi, esempi lunghi, duplicazioni o PII/dati cliente (spostali nelle Skill on-demand). Dopo ogni modifica verifica sempre la dimensione in byte.

---

## 6. 👁️ VISIONE & LETTURA MULTIMODALE NATIVA (`read_file`)
Per immagini, screenshot, PDF e audio (es. `.ogg`), usa SEMPRE `read_file` multimodale nativo. **Vietati** OCR/trascrittori Python esterni (EasyOCR, Tesseract, PyTorch, Whisper).

---

## 7. 🔄 GESTIONE CONTESTO & HANDOVER PRE-COMPATTAZIONE
Superati `40–50` turni (o latenza in crescita, prima della compattazione): avvisa l'utente, scrivi `handover.md` in `scratch/` (stato, task completati, file modificati, punto di ripresa) e fornisci il prompt di avvio includendo il **percorso assoluto** di `handover.md` (così il nuovo agente trova ed elimina il file esatto) con l'ordine di leggerlo, eliminarlo subito e proseguire.

---

## 8. 🎯 ZERO SCOPE CREEP & FEDELTÀ DEI RIPRISTINI
Calibra ogni modifica al macro-obiettivo senza derive né refactoring non richiesti. Sui ripristini richiesti dall'utente copia al 100% l'originale senza semplificazioni.

---

## 9. ⚖️ PREVENZIONE BIAS DI RECENCY
Non sovra-enfatizzare l'ultimo dettaglio discusso: nel **codice** evita astrazioni sproporzionate sul flusso principale; in **testi e layout** evita risalto eccessivo sull'ultimo punto, mantenendo equilibrio olistico.

---

## 10. ⏱️ TIMEOUT, `IsDaemon`, PULIZIA TASK & CHIUSURA TURNO
1. **`IsDaemon: true`**: obbligatorio su `run_command` per dev server, watcher, DB locali o tunnel in background.
2. **Timeout Rigidi (5–10s)**: obbligatori su probe HTTP, `curl` (`--max-time 10`), Node (`AbortSignal.timeout(5000)`), Python (`timeout=10`); PowerShell `Invoke-WebRequest`/`Invoke-RestMethod` SEMPRE con `-TimeoutSec 5 -UseBasicParsing`.
3. **Chiusura Script & Task**: ogni script `scratch/` termina con `process.exit(0)`/`sys.exit(0)`; killa subito task temporanei appesi con `manage_task(Action: 'kill', TaskId: ...)`.
4. **Chiusura Turno**: verificata assenza di task pendenti, invia Executive Summary e **interrompi ogni tool** (zero polling) per notificare l'utente.

---

## 11. 🚀 PROTOCOLLO PRE/POST-PUSH & CI/CD GITHUB ACTIONS
Sui progetti con build/CI (es. TypeScript/Node/Web/OpenNext/Cloudflare/Vercel):
- **Pre-Push**: mai push ciechi; esegui `pnpm tsc --noEmit` e (su modifiche a config, import dinamici o Client/Server a dev server fermo) `pnpm build` (exit `0`).
- **Post-Push CI**: token locale via `echo url=https://github.com/<owner>/<repo> | git credential fill`, monitora `https://api.github.com/repos/<owner>/<repo>/actions/runs` sull'HEAD commit (ogni 30–40s con timeout fino a `completed`); su `failure` ispeziona `/runs/<id>/jobs`, patcha e ripeti fino a `success`.

---

## 12. 📋 FORMATTAZIONE OUTPUT — 4 BACKTICK PROATTIVI
Racchiudi **proattivamente tra 4 backtick** (`` ```` ``) ogni blocco pronto da copiare (trascrizioni, bozze, riassunti riutilizzabili, prompt) con o a rischio Markdown/tripli backtick.

---

## 13. 🌐 ROUTER SKILL GLOBALI ON-DEMAND (`%USERPROFILE%\.gemini\config\skills\`)

> 🛑 **OBBLIGO PRE-ESECUZIONE**: sui domini seguenti leggi la Skill corrispondente (da `<skills>` o via Sez. 1 se protetta) prima di agire.

| Skill Globale | Trigger di Attivazione | Scope Principale |
| :--- | :--- | :--- |
| **`chrome-browser`** | Chrome desktop utente, `/browser`, `TypeName: "browser"`. | Golden Prompt MCP `chrome_devtools`, divieto shell, Long-Lived Worker, Self-Healing MCP zombie. |
| **`playwright-headless`** | Collaudi headless multi-step, form/login silenziosi. | Script `.cjs` in `scratch/`, import `.antigravity-tools`, zero modifiche a `package.json`. |
| **`opennext-cloudflare-edge`** | Next.js App Router su Cloudflare Workers/OpenNext, D1 SQLite, Error `1101`/`1102`, cache/prefetch Edge. | 10ms CPU Free / 128MB RAM, `withEdgeCache` + Single-Flight, `priorityJump`, VDBE row reads, indici B-Tree, guardia `LIMIT 1`, Zero-Network Auth, O(1). |
| **`seo-nextjs-cwv`** | SEO tecnica Next.js, CWV (LCP/INP/CLS), metadata, Sitemap/Schema.org, IndexNow/GSC/Bing. | Triple-Source Market Research, BM25F, Ranking vs Conversione, AI Search, cadenza post-deploy, anti-bias SERP. |
| **`rank-and-rent-seo`** | Rank & Rent, Pay-Per-Lead locale, Service Area Business. | Local Specialist Bucket, BM25 token contiguity, tabelle tariffarie HTML, prevenzione QDF, multi-engine/AI Search, GDPR Art. 6.1.b. |
<!-- END BACKOFFICE-MANAGED -->

<!-- Eventuali regole personali utente possono essere aggiunte qui sotto e verranno preservate durante gli aggiornamenti. -->
