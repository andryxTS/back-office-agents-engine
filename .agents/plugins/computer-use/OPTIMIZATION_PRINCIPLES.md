# Principi di Ottimizzazione — Plugin `computer-use`

> **SOLO PER MANUTENTORI**: questo documento vincola chi modifica, ottimizza o estende `.agents/plugins/computer-use/`. **Vietato** caricarlo nel contesto degli agenti operativi a runtime.

## 1. Zero Benchmaxing / Over-fitting
- **Vietato** introdurre euristiche, filtri hard (`continue`), pause arbitrarie o feature cucite su un singolo benchmark o demo (es. Paint, Photoshop Demo Live).
- Ogni modifica deve restare **universale**: Office, Chrome/Electron, ERP/gestionali, CAD, WinUI/WPF, Win32.
- Usare sempre **scoring morbido** al posto di esclusioni hard; verificare l'assenza di regressioni su famiglie di app diverse.

## 2. Low-Tier First (Target Primario = Modelli `low` / `flash`)
- Il plugin è progettato per funzionare in modo affidabile e rapido **di default con modelli `low` / `flash`**.
- **Vietato** introdurre sintassi ridondanti, catene preliminari di 2–3 `read_file` o output JSON enormi che saturano gli output token.
- Se il flusso è solido con `flash`, un modello più potente sarà solo ancora più sicuro.

## 3. Contorno LLM Prima dei Millisecondi
- Il **75–86% della latenza end-to-end** deriva dal tempo LLM (turni, prefill, thinking, `read_file` ripetuti), non dal worker C#.
- Ridurre prima round-trip e payload di contesto (batch, diff-first, risposte compatte) anziché micro-ottimizzare millisecondi nel worker.

## 4. Budget Ferreo su `tools/list` e `SKILL.md`
- **`tools/list`**: restare rigorosamente nel budget Eager dei 6 tool, senza bloat negli schemi JSON.
- **`SKILL.md`**: mantenere `.agents/skills/computer-use/SKILL.md` ultra-snella (**`≤ 7 KB`**).
- Questo file (`OPTIMIZATION_PRINCIPLES.md`) è **solo per manutentori** e NON va mai caricato a runtime dagli agenti operativi.

## 5. Isolamento Stato, Sicurezza & Telemetria Reale
- Check popup/modali leggero sempre attivo nei batch.
- Scope isolati (`& { ... }`), corretta gestione `STA`/COM e auto-recycle contro leak nei runspace persistenti.
- Verifica reale prima di segnalare successo (`AsyncModal`, `visual_diff_pct`, `target_z_order_after`).
- Preservare sempre **Safe Drafts by Default** (3 Tier + `StopOverlay` + `InputLockGuard`).

## 6. No Regressioni / No "Fare e Disfare"
- Prima di modificare o rimuovere un meccanismo esistente (es. `ops`, `wrapperBudget`, `FindBlockingModalDialog`, `timeBeginPeriod(1)`), verificarne la motivazione storica.
- Preservare sempre la retrocompatibilità delle interfacce e delle salvaguardie esistenti.

## 7. Procedura Tassativa di Deploy, Pulizia RAM/Cache & Verifica Riavvio MCP
> **Sicurezza processi**: non terminare **mai** `language_server*` né l'IDE `Antigravity.exe` principale (privo di `mcp-server.mjs` in `CommandLine`).

1. **Compilazione & Cattura Hash** (in `.agents\plugins\computer-use\`):
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
   # Annotare il nuovo source_hash (8 char) in $NEW_HASH
   ```
2. **Kill Totale Processi Residui in RAM** (anche dopo riavvio Antigravity):
   ```powershell
   $flt = { $_.Name -notlike 'language_server*' -and ($_.Name -like 'ComputerUseWorker*' -or $_.Name -eq 'StopOverlay.exe' -or ($_.CommandLine -match 'computer-use|mcp-server\.mjs' -and ($_.Name -ne 'Antigravity.exe' -or $_.CommandLine -match 'mcp-server\.mjs'))) }
   Get-CimInstance Win32_Process | Where-Object $flt | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
   (Get-CimInstance Win32_Process | Where-Object $flt).Count  # DEVE essere 0
   ```
3. **Pulizia Cache Binari Obsoleti** (repo + runtime, tenendo solo `$NEW_HASH`):
   ```powershell
   $rt = "C:\Users\info\.gemini\config\plugins\computer-use"
   "bin\cache","$rt\bin\cache" | ? { Test-Path $_ } | % { Get-ChildItem $_ -Filter "ComputerUseWorker_*.exe" | ? { $_.Name -notlike "*$NEW_HASH*" } | Remove-Item -Force }
   ```
4. **Sync Completo sul Runtime Path** (preservando `mcp_config.json`):
   ```powershell
   robocopy . $rt /E /XF mcp_config.json /XD .git  # bin/, src/, overlay/, recipes/
   ```
5. **Gate di Verifica Obbligatorio (Prima di Qualsiasi Test/Benchmark)**:
   - Chiamare `cu_observe({ include_status: true })` (o smoke JSON-RPC): verificare `ok: true`, `worker_alive: true`, **`source_hash` == `$NEW_HASH`** e nuovi tool/parametri in `tools/list`.
   - **Blocco**: vietato lanciare test/benchmark finché `$NEW_HASH` non è confermato attivo; se appare un hash vecchio, ripetere gli step 2–4.

> [!CAUTION]
> **DIVIETO ASSOLUTO di chiedere all'utente "Refresh/Reload dal pannello MCP" per `computer-use`**: `computer-use` è un **Plugin** (non compare nel pannello *MCP Servers*), e nel *Plugins Manager* esistono solo `Disable` / `Enable` e `Remove`.
> - **Modifiche solo C# (`.cs`/`.exe`, stesso `tools/list`)**: bastano `build.ps1` + kill `ComputerUseWorker*` + pulizia `bin\cache\` + sync runtime ➔ `mcp-server.mjs` rilancia automaticamente il nuovo worker alla chiamata successiva (**zero azioni UI utente**).
> - **Modifiche a `bin/mcp-server.mjs` o `tools/list`**: dopo kill `node`/`cmd` + sync runtime, se Antigravity non riavvia automaticamente il bridge, l'unica azione UI da chiedere all'utente è **`Disable → Enable` del plugin `computer-use` nel *Plugins Manager*** (oppure il riavvio di Antigravity).
