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

1. **Tool Deterministico YouTube Studio (`tools/video/youtube_studio_upload.cjs`) & Regola Auth (`ChromeBackOffice :9223`)**:
   - Per **YouTube Studio** usa il one-liner Engine pronto (zero script JS improvvisati, zero screenshot di default; salva uno screenshot in `%TEMP%` solo su errore imprevisto):
     ```powershell
     node tools/video/youtube_studio_upload.cjs list-recent --limit 5 --json
     node tools/video/youtube_studio_upload.cjs upload --file "<video.mp4>" --title "<titolo>" --description "<desc>" --schedule-date "YYYY-MM-DD" --schedule-time "18:00" --category "Musica" --lang "Italiano" --disable-auto-captions --json
     node tools/video/youtube_studio_upload.cjs clean-captions --video-id "<VIDEO_ID>" --json
     ```
   - Per **UI sconosciute, fortemente dinamiche o recovery su selettore fallito** (YouTube Studio o Instagram Web): assicurati che `:9223` sia attivo in `--hidden` e usa direttamente **`chrome-devtools-mcp`** (`list_pages`, `navigate_page`, `take_snapshot`, `click`, `fill`, `evaluate_script`, già collegato a `ChromeBackOffice :9223`) per navigare "a vista" sull'Accessibility Tree in background senza scrivere script diagnostici né fare screenshot; a fine lavoro esegui `python tools/chrome_backoffice.py hide --if-offscreen --idle-stop 10`.
   - Per upload custom `> 50 MB` usa **`connectHiddenPage(targetUrl, { urlMatch, deescalate: true })`** + **`setFileInputFilesLarge(page, selector, filePath)`** (da `tools/cdp_helper.cjs`, con auto-recovery su timeout CDP e protezione `safeGoto`). **VIETATO** `locator.setInputFiles()` (> 50 MB), **VIETATO** `DOM.getDocument({ depth: -1, pierce: true })` e **VIETATO** il subagent `browser` per siti autenticati.
   - Quando l'utente chiede di copiare i parametri da un video/post già programmato, **non eliminare mai** il contenuto vecchio: lascialo intatto per la rimozione manuale dell'utente.

2. **YouTube Studio — Campi Standard Contenuti Musicali & Disattivazione Sottotitoli Automatici**:
   - **Campi default upload/programmazione musicale**: imposta pubblico `No, non è destinato ai bambini` (`tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]`), categoria `Musica`, lingua `Italiano`, titolo/descrizione coerenti con gli ultimi video del canale e programmazione su data/ora richieste.
   - **Default obbligatorio** per contenuti musicali (categoria `Musica`, cover, esecuzioni strumentali piano/chitarra, o video con testo già impresso in sovraimpressione):
     1. Apri **`Lingue`** (`https://studio.youtube.com/video/<VIDEO_ID>/translations`).
     2. Nella sezione **`Lingua del video`** (es. `Italiano`), clicca l'**icona matita** / pulsante **`Modifica sottotitoli`** (`#m2-editor-button`) ed **elimina** l'eventuale traccia di sottotitoli automatici generata dal sistema.
     3. Controlla anche la tabella **`Traduzioni`** sottostante: se YouTube ha creato tracce automatiche tradotte (es. `Inglese` con `Sottotitoli: Pubblicato: 1`), segnalalo o rimuovile su conferma/richiesta dell'utente.
   - **Tempistica asincrona**: YouTube può generare i sottotitoli automatici **dopo** il completamento dell'elaborazione HD. Verifica subito in `Lingue` al termine del caricamento/programmazione; se la traccia automatica non è ancora comparsa, avvisa l'utente di ricontrollare (o offri un check rapido dopo l'elaborazione) prima della pubblicazione.

3. **Instagram Web (`/scheduled_content/`) — Safe Drafts & Scelta Frame di Copertina**:
   - L'URL diretto dei contenuti programmati è **`https://www.instagram.com/scheduled_content/`** (**MAI** `/accounts/scheduled_content/`, che dà 404). Su Instagram Web questa sezione è accessibile tramite **Altro → Contenuti programmati** **anche su profili personali**: **non** farsi trarre in inganno dalla voce *"Passa a un profilo professionale"* nelle impostazioni né da vecchie regole mobile.
   - Per controllare o leggere contenuti programmati, naviga direttamente a `https://www.instagram.com/scheduled_content/` (evita di fidarti del solo snapshot immediato dopo `click` su `Altro`, che è un portal React asincrono). Da lì è possibile leggere testo/hashtag/data/ora esatti di un post già programmato e creare un nuovo Reel programmato cliccando **`Programma contenuti`**.
   - Allega il `.mp4` verticale (`9:16`) con `setFileInputFilesLarge(page, 'input[type="file"]', filePath)`, seleziona **sempre** il ritaglio **`Originale` (`9:16`)** (mai `1:1`/`4:5`) e clicca `Avanti` fino alla schermata **`Modifica → Immagine di copertina`**.
   - **STOP prima della conferma (Zero-Focus-Stealing)**: non confermare mai la pubblicazione/programmazione; prepara la scheda sulla barra applicazioni con lampeggio di attenzione **senza rubare il focus** (`python tools/chrome_backoffice.py show --target-id <id>`, zero-focus di default; aggiungi `--foreground` solo se richiesto esplicitamente dall'utente) e fornisci in chat caption, hashtag, data e ora esatti in un blocco pronto al copia-incolla (4 backtick), così l'utente può aprirla dalla taskbar quando è comodo, scegliere il frame di copertina e confermare.
