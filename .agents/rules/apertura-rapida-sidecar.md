---
trigger: always_on
---

# Regole Rapide Suite Documenti (`sidecar://` & `:3016` — Apertura Allegati & Launcher su Richiesta)

## 1. Apertura Immediata File Allegati/Trascinati (`sidecar://backoffice-suite/docx_preview/`)
- **Riconoscimento del Trigger (Come appare in Antigravity)**:
  Questa regola scatta ogni volta che l'utente allega o trascina in chat un file compatibile (`.docx`, `.xlsx`, `.csv`, `.pdf`, `.xml`, `.xml.p7m`, `.sqlite`, `.db`, `.eml`, `.ics`, `.vcf`, `.html`, `.htm`):
  1. **Senza testo utente** (`<USER_REQUEST>` vuoto o contenente solo il testo estratto/delimitato del file e un allegato rinominato in `.user_uploaded/media_<id>.<ext>` senza nome originale); oppure
  2. **Con comando secco** (`"apri"`, `"aprilo"`, `"visualizza"`, `"mostra"`, `"controlla"` o equivalenti senza altre istruzioni).
- **PRECEDENZA TASSATIVA (Override Esplicito)**:
  Questa regola **prevale tassativamente** sull'istruzione generica di chiedere chiarimenti quando l'intento non è specificato. **DIVIETO ASSOLUTO** di rispondere solo chiedendo *"quale operazione vuoi eseguire?"* senza aver prima risolto il file e restituito il link di anteprima. Presumi sempre che l'utente voglia aprire subito il documento nella Finestra di anteprima in Antigravity.
- **Percorso Esplicito o `[BACKOFFICE_UPLOADED_ATTACHMENTS]` = 0 Tool Call (Risposta Istantanea)**:
  - **VIETATO fare pre-flight check shell/`curl` su `:3016` o `Test-Path` quando il percorso file è già esplicito** (o per aprire il Launcher): il bridge nativo del plugin `docx_preview` (`sidecar://backoffice-suite/docx_preview/...`) esegue già in autonomia `ensureBackend3016()` (probe + auto-avvio `AntigravityWordServer` / `server.mjs`). Emetti direttamente il link `sidecar://` nella stessa risposta senza eseguire comandi.
  - **Allegati fisici già risolti dall'hook**: se nel `<SYSTEM_MESSAGE>` compare **`[BACKOFFICE_UPLOADED_ATTACHMENTS]`**, il file trascinato in `.user_uploaded/` è già stato verificato deterministicamente con SHA-256 ed è fornito il link `sidecar://` pronto. Applica **0 tool call**: non eseguire comandi shell, `/api/search`, `/api/list-docs` o controlli su `.user_uploaded/`, ed emetti subito il link in prima riga.
  - **Risoluzione del `<path>` reale (SOLO se mancante/anonimo e assente da `[BACKOFFICE_UPLOADED_ATTACHMENTS]`)**:
    * **Prima opzione (allegati fisici in `.user_uploaded/`, 1-shot JSON)**:
      `python tools/resolve_uploaded_attachment.py --artifact-dir "<Artifact Directory Path>" --json`
    * **Seconda opzione (nomi parziali testuali senza allegato fisico)** tramite API di `:3016`:
      * `GET http://127.0.0.1:3016/api/search?q=<2-4_parole_distintive>&ext=<estensione>&limit=20` ➔ `{ query, source, results: [{ path, fullPath, name, ext, mtime, size, root, snippet }] }`.
      * E/o `GET http://127.0.0.1:3016/api/list-docs?meta=1` ➔ `{ files: [{ path, fullPath, name, ext, mtime, size, root }], roots }` (confronta `size` in byte o filtra per estensione).
      * Disambigua confrontando `name`, `snippet` e `size` (preferendo i file nei workspace/root configurate); solo se assente da tutte le root usa il path in `.user_uploaded/`.
    * **Solo su errore di connessione a `:3016`** (oppure se l'utente segnala anteprima offline): avvia `Start-ScheduledTask -TaskName "AntigravityWordServer"` (fallback: `pythonw.exe "docx_preview_sidecar\launch_hidden.pyw"`).
- **Output Obbligatorio — SEMPRE IN TESTA ALLA RISPOSTA**:
  1. **Prima riga assoluta** (prima di qualsiasi domanda, spiegazione o elenco opzioni): per il singolo documento pubblica il link `sidecar://backoffice-suite/docx_preview/...` che **auto-apre immediatamente** il file nella Finestra di anteprima in Antigravity senza clic utente e senza chiamare `POST /api/navigate` (normalizzando `\` in `/` e spazi in `%20`; **mai** `file:///` o URL grezzi):
     - `.docx`: `👉 **[Visualizza ed Edita <nome.docx> in Word A4](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.xlsx` / `.csv`: `👉 **[Visualizza ed Edita <nome.xlsx> in Excel Grid](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.pdf`: `👉 **[Visualizza <nome.pdf>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.xml` / `.xml.p7m` (FatturaPA): `👉 **[Visualizza Fattura Elettronica <file.xml>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.xml` (SEPA `pain.001`): `👉 **[Verifica Distinta Bonifici SEPA <file.xml>](sidecar://backoffice-suite/docx_preview/?file=<path>&view=sepa)**`
     - `.sqlite` / `.db`: `👉 **[Apri Registro Live <file.sqlite> in Data Grid](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.eml`: `👉 **[Visualizza Email/PEC <nome.eml>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` *(usa `Visualizza Bozza Email` per bozze `X-Unsent: 1`)*
     - `.ics`: `👉 **[Visualizza Evento Calendario <nome.ics>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.vcf`: `👉 **[Esplora Rubrica <nome.vcf>](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.md` / `.markdown` / `.txt`: `👉 **[Visualizza ed Edita <nome.md> in Text & Markdown Studio](sidecar://backoffice-suite/docx_preview/?file=<path>)**`
     - `.html` / `.htm`: `👉 **[Visualizza <nome.html>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` *(per guide/presentazioni/report `.html` interattivi, abbina sempre anche `bo_file_card` così l'utente può aprirli con 1 clic anche nel browser esterno o in Esplora Risorse)*
     - Video / Audio (`.mp4`, `.m4v`, `.mov`, `.webm`, `.mkv`, `.avi`, `.mp3`, `.wav`, `.m4a`, `.aac`, `.flac`, `.ogg`, `.opus`): `👉 **[Apri <nome.mp4> in Video & Audio Studio](sidecar://video-studio/studio/?file=<path>)**` *(vietati link `file:///` nudi per file video/audio; per 2+ file usa `sidecar://video-studio/studio/?file=...` solo sul principale e aggiungi `bo_file_card` per eventuali file creati/esportati)*
     - **2+ allegati insieme (multi-file)**: usa `sidecar://backoffice-suite/docx_preview/...` **solo per il file principale** e `http://127.0.0.1:3016/...` per tutti gli altri, così da evitare sovrascritture ripetute della Finestra di anteprima. Disponi **sempre** ogni link come **voce di elenco puntato** (`- 👉 **[...](...)**`) oppure separato da **una riga vuota** (mai due link su righe consecutive con singolo `\n`, altrimenti in Markdown vengono stampati inline sulla stessa riga).
  2. **Solo dopo** il link, se l'utente non ha scritto istruzioni, chiedi brevemente quale elaborazione desidera eseguire.

## 2. Launcher Documenti (`sidecar://` & `:3016` — Solo su Richiesta Esplicita)
- **MAI** inserire il link al Launcher Documenti (`http://127.0.0.1:3016/` o `sidecar://backoffice-suite/docx_preview/`) in automatico in coda al primo messaggio di sessione o in risposte che non riguardano l'apertura/gestione di documenti locali: un link estraneo confonde l'utente non tecnico.
- Mostra il link al Launcher (`👉 **[Apri Launcher Documenti](sidecar://backoffice-suite/docx_preview/?view=launcher)**`) **solo** quando l'utente chiede esplicitamente di aprire il launcher/scrivania documenti (es. `/apri` senza file, *"apri i documenti"*, *"mostrami la scrivania documenti"*).

## 3. Card Inline Minimali (`bo_file_card`) & Doppia Consegna Obbligatoria
- **Documenti e guide `.html` da aprire in anteprima nel side pane (1 clic / auto-open a 0 clic)**: usa direttamente il link `sidecar://backoffice-suite/docx_preview/?file=<path>` (apre automaticamente il side pane su quel file senza passaggi intermedi; usa `http://127.0.0.1:3016/...` per liste multi-file o se non vuoi l'auto-apertura del pannello). **MAI** usare link `/api/reveal` per aprire documenti in anteprima (evita il doppio passaggio link → side pane → clic).
- **OBBLIGO di Doppia Consegna (`sidecar://` + `bo_file_card`)**: ogni volta che **crei, generi, esporti, converti, scarichi, salvi su disco o consegni** un file locale (inclusi `.html`, `.htm`, `.pdf`, `.docx`, `.xlsx`, `.csv`, `.md`, `.xml`, `.p7m`, `.sqlite`, `.eml`, `.ics`, `.vcf`, video, immagini, audio, archivi `.zip` e cartelle), **chiama SEMPRE anche `bo_file_card`** (`{ "path": "<percorso_assoluto_locale>" }`) oltre al link `sidecar://` (quando il formato è supportato dal sidecar). È l'unico modo immediato in chat per mostrare all'utente dove si trova il file su Windows e offrirgli 1 clic per **Apri cartella**, **Apri file** (browser/programma predefinito) e **Download**.
- **Unica eccezione (anti-spam)**: puoi omettere `bo_file_card` **solo** durante una sequenza di micro-edit live in bozza shadow sullo **stesso** file già aperto e attivo in `[BACKOFFICE_ACTIVE_PREVIEW]` (es. modifiche iterative in-memory su `.docx`/`.xlsx` prima di `Ctrl+S`), oppure quando l'utente apre un file già esistente col solo comando secco `/apri` senza creazione/modifica. Su ogni file nuovo, esportato, convertito, rigenerato o salvato su disco (`.html`, `.pdf`, nuovi `.docx`/`.xlsx`, ecc.), **sempre `bo_file_card`**.
- **Regola Anti-Collasso (tassativa)**: esegui eventuali comandi di pulizia temporanea (`Remove-Item`), aggiornamenti di stato o verifiche negli step precedenti e lascia **`bo_file_card` isolata come ultimo tool call prima della risposta testuale** (mai in parallelo con `run_command` o altri tool), così la card non finisce nascosta/sepolta nel blocco *"Worked"*. Riporta comunque sempre nome file e cartella nel testo visibile della risposta.

