# 🛠️ QUICKBOOT: Ottimizzazione Plugin `computer-use` (`ottimizzazione-computer-use`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Sistema (Riservata al Manutentore)
> 📍 **Percorso**: `Procedure/_sistema/SYS-006-ottimizzazione-computer-use/PROCEDURA.md` | **ID**: `SYS-006`
> 🔗 **Vincoli**: [`.agents/plugins/computer-use/OPTIMIZATION_PRINCIPLES.md`](../../../.agents/plugins/computer-use/OPTIMIZATION_PRINCIPLES.md) | [`.agents/skills/computer-use/SKILL.md`](../../../.agents/skills/computer-use/SKILL.md)

## 1. 🔒 Riservatezza, Trigger & Smistamento Intento
- **Attivazione Automatica (Modalità Manutentore Implicita)**: scatta automaticamente su qualsiasi richiesta di migliorare/ottimizzare il plugin `computer-use` o analizzarne un `transcript.jsonl` per velocizzarlo/correggerlo, anche senza che l'utente si qualifichi esplicitamente come Manutentore.
- **Trigger**: *"ottimizza computer-use"*, *"ottimizza il plugin computer-use"*, *"migliora computer-use dopo questa sessione"*, *"analizza la sessione computer-use e ottimizza"*, *"audit prestazioni computer-use"*.
- **Divieto**: mai caricare `OPTIMIZATION_PRINCIPLES.md` nel contesto di agenti operativi a runtime.

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **Regola SILENTE**: omettere se assenti. **Regola EVIDENZA ASSOLUTA**: se scatta un trigger, anteporre in cima alla risposta `> [!IMPORTANT]` con **Condizione rilevata** e **Azione Operativa Richiesta**.

| Trigger ID | Condizione / Criterio di Scatto | Azione Operativa Richiesta per il Manutentore |
| :--- | :--- | :--- |
| **`TRIG-006-01`** | **Rischio Benchmaxing / Over-fitting**: fix legato a singola app/demo (filtri hard, pause fisse, euristiche ad-hoc). | Bloccare il fix e riformularlo in chiave 100% universale (Office, Chrome/Electron, ERP, CAD, WinUI/WPF, Win32) con scoring morbido. |
| **`TRIG-006-02`** | **Superamento Budget Contesto**: `SKILL.md` > **`7 KB`** o `tools/list` fuori dal budget Eager dei 6 tool. | Snellire `.agents/skills/computer-use/SKILL.md` sotto `7 KB` e comprimere schemi JSON prima del deploy. |
| **`TRIG-006-03`** | **Hash Non Allineato (`source_hash`)**: dopo deploy, `cu_observe({ include_status: true })` non conferma `source_hash == $NEW_HASH`. | Ripetere kill processi residui + pulizia `bin\cache\` + sync runtime; vietato avviare test finché l'hash non coincide. |

## 3. ⚙️ Flusso Operativo Prescrittivo (5 Fasi)

### Fase 1 — Attivazione Orchestratore L2 & Lettura Obbligatoria Principi
1. L1 Regista **non esegue modifiche dirette**: spawna/riattiva via `send_message` un **Orchestratore L2** dedicato a `.agents/plugins/computer-use/`.
2. Nel prompt di L2 imporre la **lettura obbligatoria** di `.agents/plugins/computer-use/OPTIMIZATION_PRINCIPLES.md`:
   - **Modifiche 100% universali/generalizzate** (zero benchmaxing/over-fitting);
   - **Low-Tier First** (target primario modelli `low`/`flash`);
   - **Contorno LLM prima dei millisecondi** (ridurre turni, prefill, payload prima del worker C#);
   - **Budget ferreo**: `tools/list` nei 6 tool Eager e `SKILL.md ≤ 7 KB`.

### Fase 2 — Analisi Transcript & Feedback (Sola Lettura)
1. Analizzare in **sola lettura** `transcript.jsonl` / `transcript_full.jsonl` della sessione `computer-use`, i risultati ottenuti e il feedback utente.
2. Separare: **tempo LLM** (turni, prefill, thinking, letture ripetute) vs **worker C#/Node** vs **errori, retry e turni evitabili**.
3. Individuare tutti i colli di bottiglia risolvibili con ottimizzazioni **universali** di codice, script, hint e direttive.

### Fase 3 — Proposta & Gate di Approvazione Utente
1. Presentare i fix proposti con file coinvolti, impatto stimato e **verifica anti-benchmaxing**.
2. **Gate Bloccante**: attendere l'**ok esplicito** dell'utente prima di toccare qualsiasi file.

### Fase 4 — Implementazione, Ricarica Pulita in RAM & Verifica Silenziosa
1. Applicare solo le modifiche approvate e verificare `SKILL.md ≤ 7 KB`.
2. Eseguire tassativamente la **Sezione 7 di `OPTIMIZATION_PRINCIPLES.md`** (in `.agents\plugins\computer-use\`):
   - `build.ps1` e cattura nuovo `source_hash` (`$NEW_HASH`);
   - Kill totale processi residui in RAM (`ComputerUseWorker*`, `StopOverlay.exe`, bridge `mcp-server.mjs`; **mai** `language_server*` né `Antigravity.exe` principale) con verifica `.Count == 0`;
   - Pulizia cache binari obsoleti in `bin\cache\` (repo + runtime);
   - Sync completo su runtime preservando `mcp_config.json`;
   - Test silenzioso zero-finestre: `node .\scripts\test-e2e.mjs`;
   - **Gate bloccante**: `cu_observe({ include_status: true })` (`ok: true`, `worker_alive: true`, `source_hash == $NEW_HASH`).
3. **Regola UI Plugin (DIVIETO ASSOLUTO)**: mai chiedere *"Refresh/Reload dal pannello MCP"* (`computer-use` è un Plugin). Solo C#: il worker si rilancia da solo; modifiche a `bin/mcp-server.mjs` o `tools/list`: chiedere solo **`Disable → Enable` in *Plugins Manager*** (o riavvio Antigravity).

### Fase 5 — Proposta Re-Test su Modello `low` & Chiusura
1. Proporre di ripetere il test **invitando l'utente a selezionare prima il modello `low`** per validare velocità, riduzione turni e affidabilità.
2. Su conferma positiva, proporre **commit + push** selettivo su `main`.

## 4. ⚡ Comandi Rapidi di Deploy & Verifica (Fase 4)
```powershell
# In .agents\plugins\computer-use\
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
node .\scripts\test-e2e.mjs
```
*(Comandi completi di kill RAM, pulizia cache e `robocopy` sync in Sezione 7 di `OPTIMIZATION_PRINCIPLES.md`.)*
