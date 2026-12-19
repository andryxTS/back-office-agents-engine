# 📥 SOTTO-PROCEDURA: Elaborazione Autonoma Inbox & Rilascio Engine (PC Manutentore — `SYS-004` v2.2)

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

# 2b. Pre-flight cross-diff deterministico (0 token: commit recenti su HEAD, hunk anchor, simboli già presenti, lane atomica)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" analyze-bundle --json

# 3. Classifica il rischio dei file target (Corsia Verde vs Corsia Gialla)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" classify-risk --paths "tools/whatsapp_cdp.cjs,Skills/SKILL_WHATSAPP_COWORKING.md" --json

# 4. Registra l'esito nel diario cronologico Manutentore/OTTIMIZZAZIONI_APPLICATE.md
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" log-run --trigger manual --summary "..." --applied "..." --skipped "..." --bundles "OPT-..." --tests "OK" --commit "<sha>" --published --json

# 5. Marca un bundle come elaborato sul Worker
python tools/engine_proposals_inbox.py ack "<bundle_id>" --status processed --notes "Integrato in main (commit <sha>)" --json

# 6. Avviso proattivo al Manutentore (solo se Corsia Gialla / test fallito / repo sporco)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py" notify-blocked --title "Ottimizzazione: approvazione richiesta (PROP-XX)" --body "..." --problem "<qual è il problema in 1-2 frasi chiare>" --fix "<come è stato pensato il fix in 1-2 frasi chiare>" --reason "<perché serve approvazione: cambio architetturale / algoritmo / modifica distruttiva>" --bundle-id "<bundle_id>" --proposal-id "<PROP-XX>" --json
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
3. **Pre-Flight Cross-Diff Deterministico & Analisi Semantica Anti-Regressione (NO `git apply` cieco!)**:
   - Lancia subito `optimizer_engine.py analyze-bundle --json` (0 token): ti fornisce per ogni proposta `lane` atomica, `recommended_action`, `git_apply_clean`, `recent_head_commits_to_preserve`, `already_present_symbols`/`missing_symbols` e `hunk_anchors_in_head`.
   - Leggi `PROPOSAL.md`, `patch.diff` (o `files/`) e gli stralci pseudoanonimizzati in `excerpts/`.
   - **Anti-Regressione**: preserva sempre tutti i fix/commit recenti su `HEAD` elencati in `recent_head_commits_to_preserve`. Scarta proposte già risolte in `HEAD` (`LIKELY_ALREADY_RESOLVED`, documentandole in `--skipped`) o affette da overfitting su un singolo cliente.
4. **Classificazione 2 Corsie, Atomicità & Piramide 4 Livelli (`analyze-bundle` / `classify-risk`)**:
   - Verifica la `lane` calcolata da `analyze-bundle` (o `classify-risk --paths "..." --json`):
     - **Corsia Verde (`lane == "green"`, zero-HITL)**: bugfix, prevenzione errori, fallback difensivi, fix di quoting/path/encoding e capacità generali **additive/retrocompatibili** (anche con `clients_count == 1`) su `Skills/*.md`, sotto-spoke `Skills/<dominio>/*.md`, `Procedure/_sistema/`, `tools/*`, `.agents/plugins/*`, script root (`email_tool.py`, `calendar_tool.py`) e sidecar (`docs_sidecar.py`, `docx_preview_sidecar/server.mjs`, `tools/watcher/backoffice_watcher.py`), purché non distruttivi e con test verdi.
     - **Corsia Gialla (`lane == "yellow"`, approvazione Manutentore SOLO quando serve davvero)**:
       * **File strutturalmente protetti**: **`AGENTS.md` (mai modificato o sintetizzato in autonomia)**, `tools/credentials_manager.py` (Vault), `tools/engine_auto_update.py`, `Installa_BackOffice.cmd`, `installer/*`, `remote_support_worker/*`.
       * **Operazioni potenzialmente distruttive (`is_destructive_patch == true`)**: eliminazione file, rimozione consistente di codice/regole esistenti (`>= 40` righe rimosse con saldo fortemente negativo).
       * **Cambi architetturali, sostituzione di un algoritmo core o patch ampie (`is_large_patch == true`: `> 150` aggiunte o `> 200` totali)**, oppure qualsiasi proposta i cui test falliscano.
     - **Atomicità Proposte Miste**: se una singola `PROP-XX` tocca sia file Verdi sia file Gialli (`is_mixed_proposal == true`), **NON applicarla a metà**: l'intera `PROP-XX` va in Corsia Gialla (`--blocked` + `notify-blocked`), mentre le altre proposte 100% Verdi dello stesso bundle vengono applicate e pubblicate normalmente (lasciando il bundle `pending` fino alla chiusura delle proposte bloccate).
     - **De-saturazione Deterministica & Spoke Ramificati**: risolvi prima nel codice deterministico (+ `hint` su errore), poi nello Spoke `Skills/SKILL_*.md` (`<= 15 KB`); se supera ~15 KB, sposta i dettagli in un sotto-spoke `Skills/<dominio>/<argomento>.md` con 1 riga indice nello Spoke padre. **Mai gonfiare `AGENTS.md`.**
5. **Applicazione Corsia Verde, Test & Gestione Blocchi**:
   - Applica su `main` **solo** le proposte 100% in **Corsia Verde** (micro-fix / Skill sicuri; in modalità `watcher_auto` massimo `3` proposte top-ranked per giro, eseguendo tutto in **1 sola chat** senza gerarchie L2/L3).
   - Verifica sempre: `python -m py_compile` sui `.py` toccati, `node --check` sui `.js/.cjs/.mjs` toccati, e **solo** gli unit test pertinenti ai file modificati (`python -m unittest ...`, evitando di rilanciare l'intera test suite del repo).
   - Se un test fallisce: annulla quella singola patch (`git checkout -- <file>`) e spostala tra i **bloccati**.
   - Per ogni proposta in **Corsia Gialla** o fallita: **NON auto-pubblicare**; lasciala in lista `--blocked` e chiama **`optimizer_engine.py notify-blocked`** per avvisare proattivamente il Manutentore (Centro Notifiche + Windows Toast + bacheca locale).
6. **Diario, Ack, Commit, Push, Release (`SYS-005`) & Chiusura Cursore**:
   - Marca con `engine_proposals_inbox.py ack "<bundle_id>" --status processed --notes "..." --json` i bundle le cui proposte sono state tutte applicate o scartate/già risolte (lascia `pending` i bundle che contengono ancora proposte bloccate in Corsia Gialla).
   - Se ci sono modifiche applicate in Corsia Verde:
     1. Scrivi il riepilogo nel diario con `optimizer_engine.py log-run --trigger <manual|watcher_auto> ...` (includendo `Manutentore/OTTIMIZZAZIONI_APPLICATE.md` nel commit!).
     2. Commit atomico mirato su `main`: `git add <file_modificati> Manutentore/OTTIMIZZAZIONI_APPLICATE.md` → `git commit -m "chore(auto-opt): <sintesi>"` → `git push origin main`.
     3. Pubblica su `release` (`SYS-005`): `python tools/engine_auto_update.py publish --dry-run --json` → `python tools/engine_auto_update.py publish --json`.
   - Se invece **nessuna** modifica è stata applicata (es. tutto già risolto o tutto bloccato): chiama comunque `log-run` per lasciare traccia nel diario e (se tutto risolto) chiudi i bundle con `ack`.

---

## 3. 🛰️ Monitoraggio Changelog Antigravity (ogni 2 cicli, solo Manutentore)

- **Database locale (gitignored & escluso da `public-release`)**: `Manutentore/antigravity_changelog.sqlite`.
- **Pre-check 0-token**: ogni 2 cicli del Watcher (~6 giorni) `probe_pending_work(..., check_changelog=True)` interroga `https://antigravity.google/api/releases.json` (prodotti di default: `hub`, `models`). Se non ci sono versioni nuove, **0 token spesi**.
- **Comandi CLI (`changelog_tracker.py`)**:
  ```powershell
  # Pre-check manuale forzato
  python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" probe --force --json

  # Esporta solo il Markdown delle release non ancora analizzate
  python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" export-pending --json

  # Crea proposta Corsia Gialla nel Centro Notifiche (SOLO se supera il Gate di Azionabilità Concreta)
  python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" create-proposal --product hub --version "2.41.1" --category game_changer --title "..." --problem "..." --fix "..." --reason "..." --target-files "path/reale.py" --notify --json

  # Marca release senza azioni concrete (0 notifiche)
  python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" mark-analyzed --product hub --version "2.41.2" --status analyzed_no_action --summary "..." --json

  # Stato tracker
  python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" status --json
  ```
- **Gate Rigoroso di Azionabilità Concreta (OBBLIGATORIO)**:
  0. **Nuovi Modelli (`product == "models"`) — Notifica Obbligatoria**: qualsiasi nuovo modello o upgrade di famiglia **supera SEMPRE il Gate** e DEVE generare una card Corsia Gialla (`create-proposal --category game_changer --notify`, target es. `tools/watcher/wakeup_adapter.py,tools/watcher/backoffice_watcher.py,installer/ui/index.html`) — **VIETATO** silenziarla con `analyzed_no_action`.
  1. **Target reale verificato**: deve esistere un file/componente concreto già presente nella suite, ispezionato prima di proporre.
  2. **Impatto immediato**: `game_changer` (rimuove un workaround reale o migliora concretamente un modulo esistente) oppure `risk_warning` (breaking change / conflitto reale verificato sul codice).
  3. **Zero spunti generici**: mai notificare novità "da tenere a mente per il futuro" senza applicazione immediata; marca la release `analyzed_no_action` senza disturbare il Centro Notifiche.
  4. **Approva / Scarta**: le proposte generate (`AGY-CHANGELOG-*` / `PROP-XX`) usano la stessa UX Corsia Gialla del Centro Notifiche (`handle_optimizer_decision`, senza `ack` remoto Cloudflare).
   - **COME ULTIMISSIMO COMANDO** (solo dopo `git push` + `publish` e/o eventuali `notify-blocked`): aggiorna il cursore locale con `optimizer_engine.py mark-analyzed --json` (eventualmente con `--conv-ids "..."`), che funge da segnale finale di completamento per il Watcher.
