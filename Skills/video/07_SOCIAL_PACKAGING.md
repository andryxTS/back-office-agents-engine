# SOTTO-SKILL 07: COPERTINE BRANDIZZATE & SOCIAL PACKAGING

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Ambito**: Copertine brandizzate con verifica griglia `3:4`, capitoli YouTube da EDL, caption/hashtag coerenti col Tone of Voice, deliverable `_SOCIAL_PACK.md` (`tools/video/video_social_pack.py`) e caricamento/programmazione via browser (YouTube Studio & Instagram Web su `ChromeBackOffice :9223`).

---

## 1. Workflow Copertina Brandizzata (Instagram / TikTok / YouTube)

1. **Estrazione & Upscale HQ**:
   - Estrai i 5 candidati nitidi con `tools/video/video_cover_candidates.py` (Sotto-Skill `04`) e, una volta scelto lo scatto con l'utente, esegui l'upscale HQ AI usando `gfxTemplates.cover_overlay.aiUpscalePromptStyle` del Brand.
2. **Composizione Brandizzata + Verifica Griglia `3:4`**:
   ```powershell
   python tools/video/video_brand_gfx.py render-cover --brand <slug> --format <fmt> --image "<cover_hq.png>" --title "Titolo Breve" --kicker "OCCHIELLO" --out "<Copertina_Final.png>" --grid-check-out "<scratch>/cover_grid_check.png" --show-safe-zones --json
   ```
3. **Controllo Visivo Obbligatorio (`read_file`)**:
   - Apri `cover_grid_check.png` con `read_file` per verificare che titolo, occhiello e volti ricadano **interamente dentro la fascia `3:4` della griglia profilo** senza tagli né sovrapposizioni.

---

## 2. Workflow Social Pack (`tools/video/video_social_pack.py`)

1. **Estrazione Capitoli da EDL (YouTube)**:
   - Se esiste un EDL con `deletedSegments`, estrai i capitoli già compensati sulla timeline netta del video finale:
     ```powershell
     python tools/video/video_social_pack.py extract-chapters --edl "<edl.json>" --format youtube
     ```
2. **Redazione Bozza (`<scratch>/pack_draft.json`)**:
   - Leggi `socialVoice` dal profilo effettivo (`brand_manager.py show --brand <slug> --effective`) e, se presente, `<USER_ROOT>/video/brands/<slug>/references/sample_captions.md`.
   - Prepara il JSON con:
     - **Instagram / TikTok**: 3 varianti in `captions[]` (*Breve / Diretta*, *Storytelling*, *Coinvolgimento / CTA*), `hashtags[]`, `altText`, `publishingNotes`, `videoFile`, `coverFile`.
     - **YouTube**: 3 proposte in `youtubeTitles[]` (`<= 65` caratteri), `youtubeDescription`, `youtubeTags[]`, `thumbnailBrief`.
3. **Validazione Rigorosa**:
   ```powershell
   python tools/video/video_social_pack.py validate-pack --brand <slug> --format <fmt> --pack-json "<scratch>/pack_draft.json" --json
   ```
   - Verifica `minCount`/`maxCount` hashtag, inclusione di tutti i `coreAlwaysInclude`, assenza di `forbiddenWordsOrCliches`, lunghezza hook (`<= 110` char) e titoli YouTube (`<= 65` char). Correggi eventuali errori prima di esportare.
4. **Export Finale & Consegna (`bo_file_card`)**:
   ```powershell
   python tools/video/video_social_pack.py export-pack --brand <slug> --format <fmt> --pack-json "<scratch>/pack_draft.json" --edl "<edl.json>" --out-md "<dir_utente>/<nome>_SOCIAL_PACK.md" --out-json "<dir_utente>/<nome>_social_pack.json" --json
   ```
   - Chiama sempre **`bo_file_card`** sul video finale, sulla copertina finale e su `<nome>_SOCIAL_PACK.md` (senza gergo tecnico verso l'utente).

---

## 3. Pubblicazione & Programmazione Browser (YouTube Studio & Instagram Web — `ChromeBackOffice :9223`)

1. **Regola Auth & Upload `> 50 MB` (`tools/cdp_helper.cjs`)**:
   - Per **qualsiasi** caricamento su YouTube Studio o Instagram Web usa **sempre** `ChromeBackOffice :9223` via `connectHiddenPage(targetUrl, { urlMatch, deescalate: true })` (Regola 14; supporta anche l'oggetto `{ url, ... }`, vietato il subagent `browser` per siti autenticati).
   - Per allegare file video `> 50 MB` usa **`setFileInputFilesLarge(page, selector, filePath)`** (da `tools/cdp_helper.cjs`: `Runtime.evaluate` -> `DOM.setFileInputFiles({ objectId })`). **VIETATO** `locator.setInputFiles()` (fallisce oltre 50 MB via CDP) e **VIETATO** `DOM.getDocument({ depth: -1, pierce: true })` (congela il Polymer Shadow DOM di YouTube Studio).
   - Se una modale pesante (es. upload/editor sottotitoli YouTube) dovesse rendere non responsivo il tab, evita `connectOverCDP` ripetuti: riavvia `chrome_backoffice.py stop && start --hidden --no-mute-audio` (YouTube salva automaticamente il video caricato come `Bozza`).
   - Quando l'utente chiede di copiare i parametri da un video/post già programmato, **non eliminare mai** il contenuto vecchio: lascialo intatto per la rimozione manuale dell'utente.

2. **YouTube Studio — Campi Standard Contenuti Musicali & Disattivazione Sottotitoli Automatici**:
   - **Campi default upload/programmazione musicale**: imposta pubblico `No, non è destinato ai bambini` (`tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]`), categoria `Musica`, lingua `Italiano`, titolo/descrizione coerenti con gli ultimi video del canale e programmazione su data/ora richieste.
   - **Default obbligatorio** per contenuti musicali (categoria `Musica`, cover, esecuzioni strumentali piano/chitarra, o video con testo già impresso in sovraimpressione):
     1. Apri **`Lingue`** (`https://studio.youtube.com/video/<VIDEO_ID>/translations`).
     2. Nella sezione **`Lingua del video`** (es. `Italiano`), clicca l'**icona matita** / pulsante **`Modifica sottotitoli`** (`#m2-editor-button`) ed **elimina** l'eventuale traccia di sottotitoli automatici generata dal sistema.
     3. Controlla anche la tabella **`Traduzioni`** sottostante: se YouTube ha creato tracce automatiche tradotte (es. `Inglese` con `Sottotitoli: Pubblicato: 1`), segnalalo o rimuovile su conferma/richiesta dell'utente.
   - **Tempistica asincrona**: YouTube può generare i sottotitoli automatici **dopo** il completamento dell'elaborazione HD. Verifica subito in `Lingue` al termine del caricamento/programmazione; se la traccia automatica non è ancora comparsa, avvisa l'utente di ricontrollare (o offri un check rapido dopo l'elaborazione) prima della pubblicazione.

3. **Instagram Web (`/scheduled_content/`) — Safe Drafts & Scelta Frame di Copertina**:
   - I Reel programmati sono accessibili **direttamente da Instagram Web** tramite **Altro → Contenuti programmati** (`https://www.instagram.com/scheduled_content/`), dove è possibile leggere testo/hashtag/data/ora esatti di un post già programmato e creare un nuovo Reel programmato cliccando **`Programma contenuti`**.
   - Allega il `.mp4` verticale (`9:16`) con `setFileInputFilesLarge(page, 'input[type="file"]', filePath)`, seleziona **sempre** il ritaglio **`Originale` (`9:16`)** (mai `1:1`/`4:5`) e clicca `Avanti` fino alla schermata **`Modifica → Immagine di copertina`**.
   - **STOP prima della conferma (Zero-Focus-Stealing)**: non confermare mai la pubblicazione/programmazione; prepara la scheda sulla barra applicazioni con lampeggio di attenzione **senza rubare il focus** (`python tools/chrome_backoffice.py show --target-id <id>`, zero-focus di default; aggiungi `--foreground` solo se richiesto esplicitamente dall'utente) e fornisci in chat caption, hashtag, data e ora esatti in un blocco pronto al copia-incolla (4 backtick), così l'utente può aprirla dalla taskbar quando è comodo, scegliere il frame di copertina e confermare.
