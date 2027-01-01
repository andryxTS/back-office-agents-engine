---
name: memoria-operativa
description: Motore di Memoria Operativa Minimalista e Ricerca Ibrida Locale (SQLite FTS5 BM25 + Vettori ONNX fastembed) con cronologia piramidale (7g/4s/M), memoria permanente unificata (explicit/pinned vs inferred, alias, correzioni, specchio MEMO.md), accorpamento pratiche aperte in todo_manager.py e distillatore catch-up nel Watcher.
---

# Skill: Memoria Operativa Minimalista & Ricerca Ibrida Locale

> [!IMPORTANT]
> **Principio "Motore Locale Potente, Contesto LLM Leggero"**: tutta l'indicizzazione (SQLite FTS5 + embedding ONNX `paraphrase-multilingual-MiniLM-L12-v2` + RRF) gira in locale fuori dall'LLM. All'agente arriva solo un pacchetto compresso (`<= 2400` char, oppure `EMPTY`).
> **Zero-Tech verso l'utente**: non nominare mai all'utente finale termini tecnici (`memory_manager`, `SQLite`, `FTS5`, `vettori`, `JSON`, `knowledge`, `digest`). Comportati semplicemente come un collega che ricorda lavori, preferenze e pratiche in sospeso.

---

## ⚡ Quick Reference CLI

```powershell
# 1. Auto-Recall invisibile al Turno 1 (passa direttamente il messaggio naturale dell'utente)
python tools/memory_manager.py recall --prompt "<messaggio utente>" [--domain <dom>] [--entity "<nome>"] [--limit 6] [--json]

# 2. Panoramica rapida (piramide 7g/4s/M + chat di oggi 0-token + ToDo/pratiche aperte + preferenze core)
python tools/memory_manager.py briefing [--json]

# 3. Salvataggio esplicito ("ricordati che..." su fatti, preferenze, alias o correzioni)
#    (alias tolleranti supportati: --pin equivale a --source explicit/pinned; --category equivale a --domain)
python tools/memory_manager.py remember --text "<regola/fatto/target>" --kind preference|fact|alias|lesson --source explicit --scope global|domain|entity [--domain ...] [--entity ...] [--key ...] [--aliases "a,b"] [--pin] [--json]

# 4. Trasparenza e revoca ("cosa ricordi?" / "dimentica che...")
python tools/memory_manager.py list-knowledge [--kind preference|fact|alias|lesson] [--source explicit|inferred] [--json]
python tools/memory_manager.py forget --id <kn_id> [--json]
python tools/memory_manager.py forget --query "<testo>" [--all-matching] [--json]

# 5. Gestione pratiche aperte / ToDo unificata (accorpata in todo_manager.py)
python tools/todo_manager.py list --status open [--origin all|user_explicit|workflow|auto_chat_loop] [--json]
python tools/todo_manager.py add --title "<azione>" [--due YYYY-MM-DD] [--entity "<nome>"] [--json]
python tools/todo_manager.py update <task_id> [--title "<azione>"] [--action-mode remind_only|agent_task] [--action-prompt "<istruzione>"] [--trigger-at "<preset|ISO>"] [--json]
python tools/todo_manager.py promote-keep <task_id> --json

# 6. Manutenzione indice & distillazione Watcher
python tools/memory_manager.py status --json
python tools/memory_manager.py rebuild-index [--no-vectors] --json
python tools/watcher/backoffice_watcher.py memory-digest [--dry-run] [--force] [--conv-id <id>] --json
```

---

## 1. Protocollo «Memory-First Reflex» (Invisibile all'Utente)

1. **Quando eseguire `recall --prompt "<msg>"` silenziosamente al Turno 1**:
   - L'utente cita una **persona, cliente, fornitore, entità o file informale** (*"il commercialista"*, *"Rossi"*, *"il foglio spese"*).
   - L'utente usa **riferimenti al passato o continuità** (*"ieri"*, *"l'altra volta"*, *"riprendi"*, *"a che punto siamo"*, *"in sospeso"*, *"come sempre"*, *"il solito"*, *"novità su..."*).
   - L'utente avvia un **task operativo** su un dominio noto (`email`, `preventivi`, `excel`, `fatture`, `calendario`, `chitarra`).
2. **Quando saltare (`0` overhead)**:
   - Saluti semplici (*"ciao"*), domande puramente teoriche/generiche, utility secche isolate (*"apri questo PDF"*, *"calcola 22% di 100"*).
3. **Se `recall` restituisce `EMPTY`**: procedi normalmente senza menzionarlo.
4. **Drill-Down su dettaglio storico**: se un episodio in `[HISTORY]` cita `c:<conv_id>` e l'utente chiede un dettaglio puntuale (*"che prezzo avevamo messo alla riga 3?"*), apri direttamente `<appDataDir>/brain/<conv_id>/.system_generated/logs/transcript.jsonl`.

---

## 2. Routing Invisibile in Scrittura (*«Ricordati che...»* / *«Segnati...»* / *«Preparami domani...»*)

L'utente usa linguaggio naturale senza distinguere contenitori ("Works Like Magic"). L'agente si identifica come **collega assistente PROATTIVO**, NON come una sveglia passiva o un sostituto di Google Calendar. Instrada automaticamente sui 3 intenti:
1. **Fatto / preferenza / regola stabile / alias** (*"ricordati che Rossi vuole la fattura entro il 25"*, *"il foglio spese è questo file"*):
   ➔ `python tools/memory_manager.py remember --text "..." --kind preference|fact|alias|lesson --source explicit --scope entity|domain|global [--entity "..."] [--domain "..."] --json` *(stato `pinned`, intoccabile dal distillatore automatico, specchiato in `config/MEMO.md`)*.
2. **DEFAULT su ogni richiesta a orario/data — Incarico Proattivo AI (`agent_task`)**:
   - Su qualsiasi richiesta *"ricordami di [scrivere / mandare / preparare / controllare / cercare / verificare / aprire...]"* o attività dove l'agente può predisporre qualcosa digitalmente, parti **di default** con l'intento di creare un **`--action-mode agent_task`**:
     ➔ `python tools/todo_manager.py add --title "..." --trigger-at "..." [--slot morning|afternoon|evening] --action-mode agent_task --expected-output email_draft|report_doc|summary --entity "..." --file "<path_assoluto>" --conv-id "<id>" --action-prompt "<istruzione 100% autocontenuta con destinatario, canale, testo integrale e vincoli>" --notes "<eventuale testo/dettaglio>" --user-request "<richiesta verbatim utente>" --json` *(per promuovere/correggere un task esistente senza duplicarlo usa sempre `todo_manager.py update <task_id> ...`)*.
   - **Contratto Zero-Loss & Safe Drafts (Opzione B Zero Pop-up)**: mai parafrasare le istruzioni con *"con il testo concordato"* o *"o prepara"*; conserva sempre testo integrale e vincoli. Negli `agent_task` in background l'agente prepara sempre bozze sicure **senza aprire finestre in primo piano di colpo** (`--show` vietato in background) e **MAI** invii o azioni irreversibili automatiche.
   - **Regola del dubbio**: se è ambiguo se l'utente desideri un'azione preparatoria automatica o un semplice promemoria (oppure se l'azione ha impatto esterno incerto), chiedi una breve conferma prima di schedulare o agire.
3. **Fallback — Promemoria semplice a orario/data (`remind_only`, 0 token)**:
   - Usa `--action-mode remind_only` **solo** quando non esiste alcuna azione proattiva preparabile dall'agente (es. attività puramente fisiche/umane: *"prendere la medicina"*, *"mettere il ghiaccio"*, *"comprare il latte"*, *"uscire di casa"*):
     ➔ `python tools/todo_manager.py add --title "..." --trigger-at "..." [--slot morning|afternoon|evening] --action-mode remind_only --json` *(eseguito dal Watcher a **0 token**, con notifica Windows/Telegram all'orario previsto)*.

> [!WARNING]
> **MAI usare il tool `schedule` effimero della singola chat** per promemoria o incarichi differiti dell'utente Back-Office: usa sempre `todo_manager.py`, così il Watcher li esegue anche a chat chiusa con catch-up 48h, sync remoto e vista **"In programma"**.

---

## 3. Architettura Dati (`<USER_ROOT>/memory/` vs `data/indices/`)

- **Tracciati su Git (`<USER_ROOT>/memory/`, sincronizzati Locale ↔ VM Remota)**:
  - `timeline.json`: piramide temporale (`daily` ultimi 7gg ➔ `weekly` 4 settimane precedenti ➔ `monthly` oltre) + cursori `processed_convs`.
  - `episodes_archive.jsonl`: archivio append-only di tutti gli episodi giornalieri completi (ricercabili anche dopo la compattazione).
  - `knowledge.json`: memoria permanente unificata (`preference`, `fact`, `alias`, `lesson`). I record `inferred` entrano `tentative` e passano `confirmed` a `occurrences >= 2`; su conflitto il vecchio viene marcato `superseded_by`; i record `explicit` (`pinned`) non vengono mai sovrascritti dal distillatore.
- **Indice rigenerabile locale (`<USER_ROOT>/data/indices/memory_index.sqlite`, gitignored)**:
  - Indicizza insieme `knowledge.json`, `episodes_archive.jsonl`, `timeline.json`, `config/MEMO.md` (sola lettura), `data/todo_backlog.json` (open) e `archivi/rubrica_contatti.json`.
  - **Hybrid Search**: FTS5 BM25 + embeddings ONNX (`fastembed`) + Reciprocal Rank Fusion + caching incrementale `content_hash`. In VM Linux remota degrada automaticamente a FTS5 se `fastembed` non è presente (o con `BACKOFFICE_MEMORY_DISABLE_VECTORS=1`).
- **Pratiche Aperte (Accorpamento ToDo)**: i sospesi rilevati automaticamente dal distillatore entrano in `data/todo_backlog.json` tramite `todo_manager.py` con `origin="auto_chat_loop"` (visibili nella sezione Pratiche in sospeso del Centro Notifiche).

---

## 4. Distillazione Automatica Watcher (`[MEMORY_DIGEST]`)

- Schedulata da `tools/watcher/backoffice_watcher.py` (sezione `memory_digest` in `watcher_rules.json`, default: modello **`flash`**, check 0-token ogni 30 min + catch-up 90s dopo lo startup del sidecar, `lookback_days: 7`, `min_idle_minutes: 20`, ordine **più recenti prima**, watermark opzionale `enabled_since`, circuit breaker anti-retry dopo `max_consecutive_failures: 2` con cooldown `360` min).
- **Isolamento Progetto / Workspace (Fail-Closed)**: auto-discovery dei `projectId` Back-Office da `~/.gemini/config/projects/*.json` (esclusi progetti sidecar ed esterni, overridabile con `allowed_project_ids`), cache locale `<USER_ROOT>/runtime/conv_project_cache.json` popolata via `ConversationService/ListConversations(parentConversationId="")` e fallback fail-closed su path workspace.
- **Anti-inquinamento (3 fasce)**: esclude automaticamente chat `[MEMORY_DIGEST]`, `[AUTO_PROC_BUILDER]`, triage coda dubbi, subagenti (step 0 `SYSTEM_MESSAGE` / `parentConversationId` / firme `send_message`), orchestrazione multi-agente e sessioni *puramente* tecniche/Manutentore senza documenti utente. Le chat ibride/Manutentore che lavorano su documenti utente reali (`.md`, `.pdf`, `.docx`, `.xlsx`, `.html`, ecc. fuori da `tools/`/`Skills/`/`.agents/`/`Procedure/`) passano in modalità **`preferences_only`**: `apply-digest` blocca `episodes`, `todo_ops`, `procedure_candidates`, `lesson` e `fact` tecnici, salvando solo eventuali `preference` personali. I messaggi utente nello scheletro non vengono più troncati a 300 caratteri né limitati a 8.
- **Validazione Hard `apply-digest`**: rifiuta payload contenenti `pending_sessions` o il file `memory_digest_input.json`, rifiuta no-op vuoti e verifica che `memory_digest_output.json` e gli ID attesi siano realmente persistiti prima di aggiornare `last_digest_at`.
- **Anti-PII/Segreti**: `sanitize_text_for_memory` redatta sempre API key, password, token, JWT, OTP/PIN e (su episodi/inferred) IBAN e carte.
- **Nudge anti-chat-infinita**: a chiusura di una pratica articolata o oltre ~15 turni, suggerisci gentilmente di aprire una nuova chat (`+`) rassicurando l'utente che ricorderai comunque tutto il contesto.

---

## 5. Scoperta & Sintesi Automatica Procedure Utente (`APROC-xxx`, Soglia = 2)

- **Modulo separato**: `tools/auto_procedure_manager.py` (unico gestore `APROC-xxx`, completamente disaccoppiato da `memory/` e mai iniettato nei contesti ordinari).
- **Staging temporaneo isolato**: `<USER_ROOT>/runtime/auto_proc_staging/` (gitignored, **mai indicizzato** in `memory_index.sqlite`):
  - `tracker.json`: traccia i lavori ricorrenti multi-step non banali (`turns >= 2` o `tool_calls >= 2` o errori, non già coperti da `PROC-*`/`APROC-*`/`SYS-*`).
  - `clusters/<cluster_id>/conv_*.json`: snapshot completi sanitizzati delle 2+ chat distinte (turni, `tool_calls`, errori, vicoli ciechi, strategie vincenti).
- **Trigger automatico alla 2ª ripetizione (`auto_procedures.trigger_threshold: 2`)**:
  - Il Watcher (`backoffice_watcher.py auto-procedures-build` / loop sidecar) lancia silenziosamente un agente Builder (`[AUTO_PROC_BUILDER]`, modello `pro`) nel progetto isolato del Centro Notifiche che analizza tutti gli snapshot del cluster e crea `<USER_ROOT>/procedure/auto/APROC-NNN-<slug>/PROCEDURA.md` (`<= 6 KB`, categoria separata dalle `PROC-xxx` del Manutentore).
  - `auto_procedure_manager.py finalize-build` valida `PROCEDURA.md`, registra la procedura in `<USER_ROOT>/procedure/auto/INDICE_AUTO.md` e nella sezione `## 🤖 Procedure Auto-Apprese` di `<USER_ROOT>/AGENTS.md` (guardia `<= 18.5 KB`), archivia gli snapshot in `runtime/auto_proc_staging/archive/` e aggiorna `memory_index.sqlite` (`[AUTO_PROC]`) per doppio trigger lessicale + semantico.

