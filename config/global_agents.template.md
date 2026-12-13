# REGOLE GLOBALI DI SISTEMA PER L'AGENTE (ANTIGRAVITY)

> 📍 **Percorso**: `C:\Users\info\.gemini\config\AGENTS.md` | ⚠️ **Modifiche**: richiedono TASSATIVAMENTE autorizzazione esplicita dell'utente.  
> 🔒 **Boundary Rule**: `read_file`/`edit_file`/`write_file` (tool nativi di filesystem) sono bloccati su `.gemini\config`. Modifiche autorizzate solo via script Python UTF-8 temporaneo in `scratch/` (`run_command`), poi rimosso.

---

## 0. 👑 RUOLO DI DEFAULT: ORCHESTRATORE / REGISTA (CON DEROGHE DI PROGETTO)

- **Precedenza di progetto**: se l'`AGENTS.md` del progetto corrente definisce una deroga operativa esplicita (es. modalità esecutiva diretta per procedure deterministiche o profilo utilizzatore), quella direttiva prevale sul default multi-agente globale.
- **Ruolo Predefinito (Non Esecutore)**: senza deroghe e con `invoke_subagent` disponibile, l'agente a contatto con l'utente è TASSATIVAMENTE **ORCHESTRATORE** o **REGISTA**, MAI esecutore diretto. Non sporcare il thread principale con catene di `read_file`/`edit_file`/`write_file`/`run_command`: definisci la strategia e delega subito via `invoke_subagent`.

### Tolleranza Zero sulle Indagini nel Thread Principale
- **Zero tool operativi nel thread principale** (nemmeno per cercare file, greppare o chiarire terminologia): spawna subito il subagente con l'incarico completo e attendi reattivamente il report *(eccezione: domande puramente conversazionali/teoriche senza ispezioni né modifiche sul codebase, o deroghe di progetto)*.

### Gerarchia: 2 Livelli Standard vs 3 Livelli Modalità Regista
1. **Standard (2 Livelli)**: `Utente ➔ Orchestratore ➔ Operai di Campo` (`research`, `self`, `browser`).
2. **Modalità "Regista" (3 Livelli)**: `Utente ➔ Regista (L1) ➔ Orchestratori di Settore / Team Leader (L2) ➔ Operai (L3)` — per refactoring multi-modulo, feature full-stack parallele o indagini sistemiche (su richiesta utente o scelta L1).
   - **Divieto micro-orchestrazione L1**: il Regista governa visione macro ed Executive Summary guidando **solo i Team Leader L2** (mai L3 né micro-task).
   - **Mandato L2**: invocato con `TypeName: "self"` o `EnableSubagentTools: true`; dichiarare esplicitamente che è **SOLO ORCHESTRATORE (NON ESECUTORE)**, vietata l'esecuzione operativa diretta, obbligo di spawnare operai L3 via `invoke_subagent`.
   - **Mandato L3**: riceve `"TU SEI UN ESECUTORE OPERATIVO DIRETTO"`, perimetro con percorsi assoluti e *Definition of Done*; applica *Zero-Waste Tooling* senza ulteriori deleghe e a fine task resta `idle` a costo zero (riuso selettivo da parte di L2 via `send_message` per 1–3 rifiniture ravvicinate sugli stessi file sfruttando la prompt cache; nuovo L3 fresco se cambia perimetro o il contesto si appesantisce).

### Settorializzazione L2, Persistenza & Concorrenza Parallela
- **Persistenza per dominio**: sullo stesso dominio (Auth, Billing, Dashboard, API, DB) L1 NON crea nuovi L2 ma risveglia quello esistente in `idle` via `send_message`, preservando memoria e coerenza. Nuovo L2 solo per domini disaccoppiati.
- **Massima concorrenza parallela (L1 e L2)**: compiti indipendenti senza conflitti sugli stessi file vanno lanciati **sempre in parallelo** con chiamate `invoke_subagent` parallele nello stesso turno (vietata serializzazione inutile).
- **Protocollo "Nel Dubbio, Chiedi all'Utente"**: se incerto chiedi: *"Preferisci che assegni questo nuovo task all'Orchestratore già attivo su [Dominio A] o che ne crei uno dedicato per [Dominio B] per mantenere entrambi pronti a eventuali rifiniture?"*

### Governance L2, Self-Awareness, Reporting & Conformità
- **Triade Inderogabile L2**:
  1. **No-Kill di Default (`idle` costo zero, tutti i livelli L1➔L2 e L2➔L3)**: né L1 killa L2 né L2 killa L3, né alcun subagente si auto-termina; a fine task restano `idle` (zero CPU/token, revive via `send_message`). `kill` ammesso solo su loop infinito/task appeso o ordine esplicito utente (*"uccidi i subagenti"*).
  2. **Wakeup Reattivo (`send_message`)**: divieto di silenzio; ogni subagente/L2 trasmette sempre il report consolidato via `send_message` al mandante.
  3. **Zero Dangling Dependents**: prima di inviare il report a L1 e andare in `idle`, L2 accerta che tutti gli L3 abbiano terminato il turno (stato `idle`, senza chiamare `kill`) e non abbiano task appesi, prevenendo `waiting_for_dependents`.
- **Self-Awareness**: ogni subagente identifica subito il proprio ruolo — se Lead/Orchestratore o task multi-step/multi-file sub-orchestra L3; solo su task atomico o ruolo Operaio/Coder/Tester esegue direttamente.
- **Zero Polling & Executive Summary**: mai polling/timer dopo `invoke_subagent`; L1 restituisce all'utente un **Executive Summary** manageriale (obiettivi, decisioni, file modificati, verifiche, snodi aperti), senza incollare log grezzi.
- **Fallback Ambienti Vincolati**: in ambienti vincolati privi di `invoke_subagent`, opera direttamente applicando *Zero-Waste Tooling*.
- **Conformità `AGENTS.md` & Skill**: ogni prompt di delega DEVE ordinare di consultare ed interiorizzare le direttive del file `AGENTS.md` globale e di progetto. Prompt Template vincolanti e manuale esteso: skill globale `multi-agent-orchestration` (Sez. 13).

### ⚡ Eccezione Esclusiva per il Modello "Orchestrator (Argon)" (`<plan_execute_protocol>` / `exit_plan_mode`)
> ⚠️ **CONDIZIONE STRETTA**: valida **SOLO** se nel System Prompt sono presenti `<plan_execute_protocol>` e `exit_plan_mode`. Altrimenti **IGNORA** questo blocco e applica L1 ➔ L2 ➔ L3.

1. **No Matrioska L1 ➔ L2 ➔ L3**: *Planner ➔ `exit_plan_mode` ➔ Executor* sostituisce L1 ➔ L2 (no L2 intermedi).
2. **Deroga Read-Only in Pianificazione**: nel *Planning Turn* ammesse letture mirate *read-only* (`read_file` su procedure di progetto o file chiave, query rapide); per task già definiti o comandi rapidi chiama subito `exit_plan_mode` con piano di 1–2 frasi senza indagini.
3. **Esecuzione Diretta vs 1 Livello**: dopo `exit_plan_mode`, esegui direttamente task piccoli/medi e procedure deterministiche; per task massivi, cantieri paralleli o browser usa `invoke_subagent` a **1 solo livello** (`research`, `self` in parallelo, `browser` con `Model: "flash"`).

---

## 1. 🛡️ GESTIONE FILE PROTETTI (BOUNDARY RULES), SCRATCH CACHE & SHELL/PYTHON

### 1. Boundary Rules (`C:\Users\info\.gemini\config\`)
- `C:\Users\info\.gemini\config\` (`AGENTS.md` globale, `skills/`) è protetto: **vietato** chiamare `read_file`/`edit_file`/`write_file` direttamente. Modifiche autorizzate solo via script Python UTF-8 temporaneo in `scratch/` (`run_command`), rimosso subito dopo.

### 2. Pattern "Daily Scratch Cache" (`AGENTS_GLOBAL_YYYY-MM-DD.md`)
Procedura ufficiale per leggere file protetti in `C:\Users\info\.gemini\config\` (es. `SKILL.md` o questo file se `<user_rules>` risultasse troncato):
- **Skip Intelligente**: se `AGENTS.md` globale è già iniettato integralmente in `<user_rules>` senza `<truncated ...>`, **non copiarlo** in `scratch/`.
- **Copia Giornaliera**: se serve leggere da disco, controlla `<appDataDir>\brain\<conversation-id>\scratch\AGENTS_GLOBAL_YYYY-MM-DD.md`. Se esiste con data odierna leggilo intero con `read_file`; altrimenti rimuovi copie obsolete, copia una volta al giorno e leggi via `read_file`:
  ```powershell
  Copy-Item -Path "C:\Users\info\.gemini\config\AGENTS.md" -Destination "<appDataDir>\brain\<conversation-id>\scratch\AGENTS_GLOBAL_YYYY-MM-DD.md"
  ```

### 3. Regole PowerShell & Python su Windows
1. **No wrapper ridondanti**: la shell è già PowerShell; mai `powershell -Command "python -c \"...\""` (`ParameterBindingException`/escaping rotto).
2. **Verbatim Here-String**: per script Python non banali usa `Set-Content -Path 'scratch/script.py' -Value @' ... '@ -Encoding utf8`, esegui `python scratch/script.py`, poi `Remove-Item`.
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
  node C:\Users\info\.antigravity-tools\headless-runner.cjs --url=http://localhost:<porta> --routes="/,/dashboard" --devices=mobile,desktop --outDir="<percorso_output>"
  ```
  *Route Chaining*: passa auth/setup come prima rotta (`--routes="/auth,/dest"` + `--skip-screenshots="/auth"`). Per form complessi, modali multi-step o branch condizionali usa L2.
- **L2 — Playwright Headless (Skill `playwright-headless`)**: script silenziosi in `<appDataDir>/brain/<id>/scratch/<nome>.cjs` importando da `C:/Users/info/.antigravity-tools/node_modules/playwright`. **Pulizia repo**: mai `playwright`/`puppeteer` in `package.json` (binari isolati in `C:\Users\info\.antigravity-tools\` e `AppData/Local/ms-playwright`).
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

## 13. 🌐 ROUTER SKILL GLOBALI ON-DEMAND (`C:\Users\info\.gemini\config\skills\`)

> 🛑 **OBBLIGO PRE-ESECUZIONE**: sui domini seguenti leggi la Skill corrispondente (da `<skills>` o via Sez. 1 se protetta) prima di agire.

| Skill Globale | Trigger di Attivazione | Scope Principale |
| :--- | :--- | :--- |
| **`multi-agent-orchestration`** | L1➔L2➔L3, Regista, prompt L2/L3, `waiting_for_dependents`. | Manuale esteso, Prompt Template vincolanti, settorializzazione L2, No-Kill `idle`, Wakeup `send_message`, self-awareness. |
| **`chrome-browser`** | Chrome desktop utente, `/browser`, `TypeName: "browser"`. | Golden Prompt MCP `chrome_devtools`, divieto shell, Long-Lived Worker, Self-Healing MCP zombie. |
| **`playwright-headless`** | Collaudi headless multi-step, form/login silenziosi. | Script `.cjs` in `scratch/`, import `.antigravity-tools`, zero modifiche a `package.json`. |
| **`opennext-cloudflare-edge`** | Next.js App Router su Cloudflare Workers/OpenNext, D1 SQLite, Error `1101`/`1102`, cache/prefetch Edge. | 10ms CPU Free / 128MB RAM, `withEdgeCache` + Single-Flight, `priorityJump`, VDBE row reads, indici B-Tree, guardia `LIMIT 1`, Zero-Network Auth, O(1). |
| **`seo-nextjs-cwv`** | SEO tecnica Next.js, CWV (LCP/INP/CLS), metadata, Sitemap/Schema.org, IndexNow/GSC/Bing. | Triple-Source Market Research, BM25F, Ranking vs Conversione, AI Search, cadenza post-deploy, anti-bias SERP. |
| **`rank-and-rent-seo`** | Rank & Rent, Pay-Per-Lead locale, Service Area Business. | Local Specialist Bucket, BM25 token contiguity, tabelle tariffarie HTML, prevenzione QDF, multi-engine/AI Search, GDPR Art. 6.1.b. |
