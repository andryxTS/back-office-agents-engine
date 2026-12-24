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
- **Step Obbligatori (in 1-2 comandi rapidi)**:
  1. **Pre-Flight Check `:3016`**: verifica se il sidecar è attivo (`try { (curl.exe -s --max-time 3 http://127.0.0.1:3016/api/list-docs).Trim().Length -gt 0 } catch { $false }`); se offline, avvia `Start-ScheduledTask -TaskName "AntigravityWordServer"` (fallback diretto: `pythonw.exe "docx_preview_sidecar\launch_hidden.pyw"`) e attendi 1-2s.
  2. **Risoluzione del `<path>` reale** (necessaria perché il drag-and-drop espone spesso solo `.user_uploaded/media_*.ext` e testo estratto, non il nome originale):
     - Se il nome/path originale è già esplicito nel messaggio, usalo direttamente.
     - Altrimenti cerca subito il file reale tramite le API di `:3016`:
       * `GET http://127.0.0.1:3016/api/search?q=<2-4_parole_distintive>&ext=<estensione>&limit=20` ➔ restituisce `{ query, source, results: [{ path, fullPath, name, ext, mtime, size, root, snippet }] }`.
       * E/o `GET http://127.0.0.1:3016/api/list-docs?meta=1` ➔ restituisce `{ files: [{ path, fullPath, name, ext, mtime, size, root }], roots }` (utile per confrontare `size` in byte con l'allegato in `.user_uploaded/` o filtrare i file recenti per estensione).
       * In caso di più match, disambigua confrontando `name`, `snippet` e `size` (preferendo il file nei workspace/root configurate, es. `Curriculum_Marco_Rossi.docx`). Solo se il file non esiste in nessuna root di `:3016`, usa il path assoluto del file in `.user_uploaded/`.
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
     - `.html` / `.htm`: `👉 **[Visualizza <nome.html>](sidecar://backoffice-suite/docx_preview/?file=<path>)**` *(per guide/presentazioni/report `.html` interattivi, abbina sempre anche `bo_file_card` così l'utente può aprirli con 1 clic anche nel browser esterno o in Esplora Risorse)*
     - **2+ allegati insieme (multi-file)**: usa `sidecar://backoffice-suite/docx_preview/...` **solo per il file principale** e `http://127.0.0.1:3016/...` per tutti gli altri, così da evitare sovrascritture ripetute della Finestra di anteprima.
  2. **Subito sotto il link**, aggiungi **2 righe brevi di promemoria operativo** (Zero-Tech: senza mai nominare `:3016`, `sidecar`, `browser interno`, `minibrowser` o `Floating Composer` all'utente):
     - *Cosa puoi fare*: modificare e salvare dal vivo nella Finestra di anteprima in Antigravity (`Ctrl+S`, con copia di sicurezza automatica), oppure massimizzarla e usare la barra rapida o la dettatura vocale in basso per chiedermi modifiche, compilazioni o controlli senza uscire dal documento.
     - *Cosa evitare*: non modificare contemporaneamente lo stesso file da Word/Excel desktop mentre è aperto in anteprima; i file firmati (`.p7m`) sono in sola lettura/verifica.
  3. **Solo dopo** il link e le 2 righe, se l'utente non ha scritto istruzioni, chiedi brevemente quale elaborazione desidera eseguire.

## 2. Launcher Documenti (`sidecar://` & `:3016` — Solo su Richiesta Esplicita)
- **MAI** inserire il link al Launcher Documenti (`http://127.0.0.1:3016/` o `sidecar://backoffice-suite/docx_preview/`) in automatico in coda al primo messaggio di sessione o in risposte che non riguardano l'apertura/gestione di documenti locali: un link estraneo confonde l'utente non tecnico.
- Mostra il link al Launcher (`👉 **[Apri Launcher Documenti](sidecar://backoffice-suite/docx_preview/?view=launcher)**`) **solo** quando l'utente chiede esplicitamente di aprire il launcher/scrivania documenti (es. `/apri` senza file, *"apri i documenti"*, *"mostrami la scrivania documenti"*).

## 3. Card Inline Minimali (`bo_file_card`) & Zero Doppio Passaggio
- **Documenti e guide `.html` da aprire in anteprima nel side pane (1 clic / auto-open a 0 clic)**: usa direttamente il link `sidecar://backoffice-suite/docx_preview/?file=<path>` (apre automaticamente il side pane su quel file senza passaggi intermedi; usa `http://127.0.0.1:3016/...` per liste multi-file o se non vuoi l'auto-apertura del pannello). **MAI** usare link `/api/reveal` per aprire documenti in anteprima (evita il doppio passaggio link → side pane → clic).
- **File locali o cartelle da consegnare / aprire in Esplora Risorse / aprire con app Windows / scaricare**: ogni volta che crei, aggiorni o converti uno o più file locali da consegnare all'utente (`.docx`, `.pdf`, `.xlsx`, `.csv`, immagini, video, ecc.), chiama **SEMPRE** la card inline minimale color-coded **`bo_file_card`** passando il parametro **`path`** (`{ "path": "<percorso_assoluto_locale>" }`) per ciascun file consegnato, in abbinamento al link `sidecar://` per l'anteprima. La card fornisce le azioni OS in 1 clic (**Esplora Risorse**, **Apri**, **Download** per i file; **Esplora Risorse** per le cartelle) e l'anteprima visiva inline **solo per immagini e video** (non sostituisce `sidecar://` per aprire il side pane). Nomina sempre chiaramente file e cartella anche nel testo visibile della risposta (le card MCP possono risultare collassate in *"Worked"*).

