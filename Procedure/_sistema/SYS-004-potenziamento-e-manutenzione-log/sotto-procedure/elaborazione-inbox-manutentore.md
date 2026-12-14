# 📥 SOTTO-PROCEDURA: Elaborazione Autonoma Inbox & Rilascio Engine (PC Manutentore — `SYS-004` v2.1)

> 📍 **Percorso**: `Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/sotto-procedure/elaborazione-inbox-manutentore.md` | **Quickboot**: [`../PROCEDURA.md`](../PROCEDURA.md)
> 🛠️ **CLI**: [`tools/engine_proposals_inbox.py`](../../../../tools/engine_proposals_inbox.py) · [`../optimizer_engine.py`](../optimizer_engine.py) · [`tools/engine_auto_update.py`](../../../../tools/engine_auto_update.py)
> 📓 **Diario Cronologico**: `Manutentore/OTTIMIZZAZIONI_APPLICATE.md` *(escluso dal mirror pubblico `public-release`)*
> 📂 **Inbox Locale (gitignored)**: `<ENGINE_ROOT>/Manutentore/engine_proposals_inbox/`

---

## 1. ⚡ Comandi CLI Manutentore

```powershell
# 1. Pre-check 0-token (ruolo, Clean-Tree Guard, bundle pendenti)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" probe --json

# 2. Scarica tutti i bundle pendenti e genera inbox_summary.json aggregato
python tools/engine_proposals_inbox.py fetch --all-pending --json

# 3. Classifica il rischio dei file target (Corsia Verde vs Corsia Gialla)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" classify-risk --paths "tools/whatsapp_cdp.cjs,Skills/SKILL_WHATSAPP_COWORKING.md" --json

# 4. Registra l'esito nel diario cronologico Manutentore/OTTIMIZZAZIONI_APPLICATE.md
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" log-run --trigger manual --summary "..." --applied "..." --skipped "..." --bundles "OPT-..." --tests "OK" --commit "<sha>" --published --json

# 5. Marca un bundle come elaborato sul Worker
python tools/engine_proposals_inbox.py ack "<bundle_id>" --status processed --notes "Integrato in main (commit <sha>)" --json

# 6. Avviso proattivo al Manutentore (solo se Corsia Gialla / test fallito / repo sporco)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" notify-blocked --title "Ottimizzazione: azione richiesta" --body "..." --details "..." --json
```

---

## 2. 🧠 Flusso Autonomo End-to-End (Default su PC Manutentore)

> **Override Conferma**: se il prompt dell'utente chiede esplicitamente *"prima fammi il triage"*, *"chiedi conferma"*, *"aspetta il mio ok"* o *"solo analisi"*, fermati dopo lo Step 3 e presenta il piano prima di modificare file, fare `ack`, committare o pubblicare. **In tutti gli altri casi** (inclusi i cicli automatici 3gg del Watcher), procedi in piena autonomia fino allo Step 6.

1. **Clean-Tree & Branch Guard**:
   - Controlla `environment.can_auto_publish` (dal JSON di `prepare` o `probe`): deve essere `branch == "main"` e `clean_tracked_tree == true`.
   - Se il repo ha modifiche non committate o è su un branch diverso: **NON modificare file né pushare**. Chiama `notify-blocked` spiegando il motivo e fermati.
2. **Raccolta & Fusione (Locale + Inbox)**:
   - Esegui `python tools/engine_proposals_inbox.py fetch --all-pending --json`.
   - Unisci le proposte emerse dalle tue chat locali (Step 2 di `PROCEDURA.md`) con quelle in `Manutentore/engine_proposals_inbox/inbox_summary.json`, dando precedenza ai gruppi con **`clients_count >= 2`** e `severity: high`.
   - Se non ci sono proposte né locali né in inbox: aggiorna solo `mark-analyzed` se necessario e chiudi.
3. **Analisi Semantica Critica (NO `git apply` cieco!)**:
   - Confronta `base_engine_commit` del bundle con `HEAD` su `main`.
   - Leggi `PROPOSAL.md`, `patch.diff` (o `files/`) e gli stralci pseudoanonimizzati in `excerpts/`.
   - Scarta proposte già risolte in `HEAD` (documentandole in `--skipped`) o affette da overfitting su un singolo cliente.
4. **Classificazione 2 Corsie (`classify-risk`)**:
   - Passa tutti i `target_path` delle proposte valide a `optimizer_engine.py classify-risk --paths "..." --json`:
     - **Corsia Verde (`lane == "green"`)**: `Skills/*.md`, `Procedure/_sistema/`, fix chirurgici su `tools/*.py|*.cjs|*.mjs`, `AGENTS.md` (solo se `<= 22.000` byte).
     - **Corsia Gialla (`lane == "yellow"`)**: `tools/engine_auto_update.py`, `tools/watcher/backoffice_watcher.py`, `tools/credentials_manager.py`, `installer/*`, `.agents/plugins/*`, `tools/remote_support/*`, `remote_support_worker/*`, `docs_sidecar.py`, `docx_preview_sidecar/server.mjs`, oppure qualsiasi proposta i cui test falliscano.
5. **Applicazione Corsia Verde, Test & Gestione Blocchi**:
   - Applica su `main` **solo** le proposte in **Corsia Verde**.
   - Verifica sempre: `python -m py_compile` sui `.py` toccati, `node --check` sui `.js/.cjs/.mjs` toccati, unit test pertinenti (`python -m unittest ...`), e `(Get-Item "AGENTS.md").Length -le 22000` se `AGENTS.md` è stato toccato.
   - Se un test fallisce: annulla quella singola patch (`git checkout -- <file>`) e spostala tra i **bloccati**.
   - Per ogni proposta in **Corsia Gialla** o fallita: **NON auto-pubblicare**; lasciala in lista `--blocked` e chiama **`optimizer_engine.py notify-blocked`** per avvisare proattivamente il Manutentore (Centro Notifiche + Windows Toast + bacheca locale).
6. **Diario, Ack, Commit, Push & Release (`SYS-005`)**:
   - Aggiorna il cursore locale con `optimizer_engine.py mark-analyzed --conv-ids "..." --json` (se ci sono chat locali analizzate).
   - Marca con `engine_proposals_inbox.py ack "<bundle_id>" --status processed --notes "..." --json` i bundle le cui proposte sono state tutte applicate o scartate/già risolte (lascia `pending` i bundle che contengono ancora proposte bloccate in Corsia Gialla).
   - Se ci sono modifiche applicate in Corsia Verde:
     1. Scrivi il riepilogo nel diario con `optimizer_engine.py log-run --trigger <manual|watcher_auto> ...` (includendo `Manutentore/OTTIMIZZAZIONI_APPLICATE.md` nel commit!).
     2. Commit atomico mirato su `main`: `git add <file_modificati> Manutentore/OTTIMIZZAZIONI_APPLICATE.md` → `git commit -m "chore(auto-opt): <sintesi>"` → `git push origin main`.
     3. Pubblica su `release` (`SYS-005`): `python tools/engine_auto_update.py publish --dry-run --json` → `python tools/engine_auto_update.py publish --json`.
   - Se invece **nessuna** modifica è stata applicata (es. tutto già risolto o tutto bloccato): chiama comunque `log-run` per lasciare traccia nel diario e (se tutto risolto) chiudi i bundle con `ack`.
