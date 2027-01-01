---
name: video-studio
description: Apri e leggi progetti di Video & Audio Studio (timeline frame-accurate con forma d'onda, trim In/Out, rimozione spezzoni X, crop visivo, marker testuali e annotazioni grafiche su fotogramma) per eseguire montaggi precisi al millisecondo e collegarli alle Sotto-Skill video.
---

# Video & Audio Studio (`video-studio`)

## 1. Quando Usare Questo Plugin
- Quando l'utente vuole selezionare visivamente e con precisione al millisecondo (su **forma d'onda** e **singolo fotogramma**) tagli, spezzoni da eliminare (`✕`), crop/canvas, marker testuali (`M1..Mn`) o annotazioni grafiche (`A1..An` — rettangoli, ellissi, frecce, disegno libero) su un file **video** o **solo audio**.
- Quando l'utente invia un progetto da Video & Audio Studio o chiede di leggere i marker/annotazioni appena preparati.

## 2. Aperture & Tool MCP Disponibili (`video-studio`)
- **Apertura Predefinita nel Pannello Laterale (Sidecar `video-studio/studio` — Prioritario)**:
  - Emetti sempre il link **`👉 **[Apri <nome.mp4> in Video & Audio Studio](sidecar://video-studio/studio/?file=<path>)**`** (normalizzando `\` -> `/`, spazi -> `%20`; supporta anche `&mode=annotate|crop|cut`; **vietati** link `file:///` nudi su video/audio).
  - Il sidecar registra `file_extensions` (`.mp4`, `.m4v`, `.mov`, `.webm`, `.mkv`, `.avi`, `.mp3`, `.wav`, `.m4a`, `.aac`, `.flac`, `.ogg`, `.opus`) come gestore predefinito in Antigravity per clic da chat e pannello Files, con auto-open deterministico.
- **`vs_open_studio({ path?, mode? })`**: apre Video & Audio Studio in modalità **sidebar full-page (`global`)** (o come vista diretta senza sidecar). **Risoluzione inversa automatica**: se `path` punta a un video finale già esportato presente in `output_index.json`, apre automaticamente il **sorgente pulito originale** con tutti i marker/annotazioni (mai ri-editing sopra testi bruciati!).
- **`vs_get_project({ path? })`**: legge il progetto EDL salvato (o il più recente se `path` è omesso) risolvendo automaticamente eventuali file finali al sorgente pulito e restituendo anche `manifest`, `recipePath` (`render_recipe.py`) e `lastSent`.
- **`vs_save_project_artifacts({ source_path, recipe_code?, recipe_from_path?, manifest_patch?, edl?, edl_patch?, update_last_sent? })`**: salva atomicamente in `<PLUGIN_DATA>/projects/<hash>/` la ricetta Python `render_recipe.py` (con backup automatico `render_recipe.prev.py`), `project_manifest.json` (`previewPath`, `outputPaths`, `latestOutputPath`, `replaceOutputs`, `timeMap`, `alignmentValid`, `alignmentReason`, `previewHasCustomAudio`, `coverPaths`, `audioAssets`, `brandId`) e aggiorna l'indice inverso `output_index.json`. Per modificare 1+ marker/annotazioni o la proposta di ritaglio inizio/fine senza riscrivere l'intero EDL, usa **sempre** `edl_patch` (es. `{ inSec?: 1.2, outSec?: 45.8, update_annotations: [{ id: "A1", textToInsert: "...", x: 0.03, y: 0.04, agentNote: "..." }] }` — sincronizza automaticamente `shapes[0]` e aggiorna l'editor in tempo reale; **mai** editare `project.edl.json` a mano). **Regola anti-drift**: ogni volta che sposti/aggiorni una scritta o un'area in chat, aggiorna via `edl_patch` anche `x`/`y`/`w`/`h` e `agentNote`.

## 2.1 Workflow "Bozza Modificabile in Timeline" + Anteprima Speculativa Parallela
> **Eccezione — Solo apertura senza modifiche** (*"apri il video"*, *"aprilo nell'editor"*, `/apri`): **0 analisi e 0 tagli** (non lanciare `video_inspect.py` né pre-popolare l'EDL); emetti subito il link `sidecar://video-studio/studio/?file=<path>`.

Quando l'utente chiede una **bozza di elementi grafici, testi o tempi da rifinire** in Video & Audio Studio (e **non** ancora il video finale renderizzato):
1. **Ispezione 1-Shot & Guardia Cartella Video (Zero Probing Manuale)**: esegui in 1 comando:
   `python tools/video/video_inspect.py --video "<path>" --out-dir "<scratch>" --frames 3 --json`
   (restituisce metadati + `storageGuard` + `inspect_audio.mp3` `64k` per `read_file` multimodale + `inspect_frame_01..03.jpg` <=1280px). **Mai** `read_file` diretto su `.mp4` pesanti! Prima di salvare output/intermedi video, verifica `storageGuard.videoDirConfigured` (o `python tools/storage_guard.py video-dir status --json`): se `false`, chiedi all'utente la cartella Video locale non-cloud con i suggerimenti locali (`storage_guard.py video-dir set --path ... --create --json`). Usa sempre `edit_file` incrementale su `render_recipe.py` esistente e `-hide_banner -v error -nostats` su FFmpeg.
2. **NON renderizzare subito un `.mp4` finale HD** *(SOLO per questa prima bozza iniziale di pin/annotazioni pre-popolati in `mode=annotate`; in tutte le iterazioni di render successive v2+ si applica sempre `SKILL_VIDEO_COWORKING.md` Sez. 2.1: anteprima veloce sincrona + master speculativo automatico in background su staging)*: lavora sul **video sorgente originale pulito**.
3. **Pre-popola l'EDL (Unico Punto in Timeline — Zero Duplicati)** tramite **`vs_save_project_artifacts`** (salvato nel layout v2 `<PLUGIN_DATA>/projects/<hash>/project.edl.json`):
   - **Schema JSON compatto `edl.annotations[]` (`textbox`)** (non serve ispezionare `src/app.js`):
     ```json
     {
       "id": "A1", "kind": "textbox", "shape": "textbox",
       "color": "#38bdf8", "strokeWidth": 3,
       "timeSec": 0.0, "startSec": 0.0, "endSec": 37.18, "frame": 0,
       "label": "Crediti brano in alto a sinistra",
       "textToInsert": "Tratto da: Gio Evan - Ulay",
       "agentNote": "Lockup editoriale in alto a sinistra.",
       "x": 0.03, "y": 0.04, "w": 0.28, "h": 0.09,
       "shapes": [{ "shape": "textbox", "color": "#38bdf8", "strokeWidth": 3, "x": 0.03, "y": 0.04, "w": 0.28, "h": 0.09 }]
     }
     ```
   - **Obbligo Unico Punto**: per ogni scritta o elemento grafico visivo crea **SOLO un'Annotazione (`A1..An`)**, **MAI** aggiungere anche un Marker duplicato per lo stesso elemento.
   - **Proposta Ritaglio Inizio/Fine (`edl.inSec` / `edl.outSec`)**: quando l'utente chiede di aprire nell'editor **e** preparare/aggiungere elementi senza aver già fissato i tagli, imposta anche `edl.inSec` e `edl.outSec` sulla base di `inspect_audio.mp3` + frame testa/coda (`~0,4–0,6 s` respiro iniziale, uscita dopo il decadimento naturale e prima del gesto di spegnimento) e segnalalo in chat come proposta spostabile liberamente; se invece l'utente ha già indicato timestamp o inviato tagli da timeline, rispettali fedelmente senza sovrascriverli.
   - **Safe Zone di Default**: posiziona sempre le annotazioni `textbox` dentro `x: 0.06..0.81, y: 0.075..0.65` sui verticali `9:16` (Reels/TikTok/Shorts) o `x: 0.05..0.92, y: 0.10..0.83` sugli orizzontali `16:9` (YouTube). In toolbar Studio è disponibile il pulsante **Guide Safe Zone Social** (attivo su **Originale** e **Anteprima vN**).
   - **Marker (`M1..Mn`)**: usali **solo** per eventi temporali puntuali senza area grafica (es. `Fade-In` / `Fade-Out` audio, `Copertina HQ`).
   - **Etichette naturali (Zero-Tech)**: sempre italiano chiaro; **vietati** prefissi tecnici come `[CALLOUT]`, `[TITLE]`, `[LT]`.
4. Emetti in testa alla risposta il link **`👉 **[Apri <nome.mp4> in Video & Audio Studio](sidecar://video-studio/studio/?file=<path>&mode=annotate)**`** così il pannello laterale si apre automaticamente direttamente con tutti i marker (`M1..Mn`) e le annotazioni (`A1..An`) pronti da trascinare con **Click & Drag** (`ESC` per annullare).
5. **Anteprima Speculativa Parallela (Non Bloccante)**: se la richiesta utente contiene già testi e posizioni sufficientemente chiari per una prima bozza visibile, lancia **in background (`WaitMsBeforeAsync: 500`, `IsDaemon: false`)** il rendering della prima anteprima veloce (`mode="preview"`, `480p @ 15fps`) usando i preset editoriali di `tools/video/reel_kit.py` (`render_editorial_credit`, `render_gradient_text_2x`, `MotionOverlay`) e **chiudi subito il turno**! Così l'utente riceve immediatamente la notifica coi pin pronti in timeline, e pochi secondi dopo (appena arriva la notifica del task background) registri `previewPath` in Studio attivando lo switch `[ Originale | Anteprima v1 ]`.
6. In chat guida l'utente in 2 righe chiare indicando sempre **dove guardare fisicamente**: *"Guarda nel **pannello laterale destro** (o clicca l'icona **Video & Audio Studio** nella barra a sinistra se il pannello è chiuso): trovi già caricati marker e aree grafiche sul video originale, pronti da trascinare con Click & Drag (`ESC` per annullare) prima di premere **Invia all'Agente**."*

## 2.2 Diff Incrementale, Anteprima `[ Originale | Anteprima vN ]` & Bailout Sicuro
- **Diff incrementale (v2+)**: dopo il 1° invio all'agente, Video & Audio Studio traccia le modifiche rispetto a `lastSent`, evidenzia i pin/card (`Modificato` / `Nuovo` / `Eliminati`), esporta solo i PNG degli elementi realmente variati (`0–N`) e invia un prompt compatto con `render_recipe.py`: applica **solo** il delta alla ricetta esistente senza riscriverla da zero.
- **Toggle `[ Originale | Anteprima vN ]` (tasto `V`)**: non appena salvi `previewPath` (con `timeMap` e `alignmentValid`) via `vs_save_project_artifacts`, Studio abilita lo switch in header con il nuovo audio renderizzato e la forma d'onda della preview. Se `alignmentValid === false`, Studio attiva automaticamente il **bailout sicuro** (preview in sola lettura con invito a modificare i punti sulla traccia Originale).

## 3. Interpretazione dell'EDL & Chaining con `Skills/video/`
Quando leggi l'EDL (da `vs_get_project` o dal file `*_edl.json` inviato dalla UI):
1. **Spezzoni (`keptSegments`, `deletedSegments`)**:
   - Per eseguire direttamente tagli + ricucitura precisa al millisecondo (con micro-fade anti-click su video o crossfade su audio) usa `python -u tools/video/video_studio_engine.py export_cut --stdin` (non distruttivo).
2. **Crop & Linea Specchio (`crop.px`, `mirrorLineY.px`)**:
   - Passa direttamente `crop.px.x` e `crop.px.w` alla **Sotto-Skill 02** (`video_vertical_outpaint.py`) al posto di `detect-red-lines`.
   - Passa `mirrorLineY.px` come `--mirror-bottom-y` alla **Sotto-Skill 03** (`video_dynamic_reframe.py`).
3. **Marker Testuali (`markers[]`)**:
   - `Fade-In` / `Fade-Out` ➔ usa i `timeSec` esatti in `video_vertical_outpaint.py --fade-in / --fade-out`.
   - `Copertina HQ` / `Istantanea` ➔ estrai il frame esatto (`extract_frame`) e applica il workflow upscale HQ della **Sotto-Skill 04**.
   - `Testo da inserire` / `Nota` ➔ leggi **obbligatoriamente** la **Sotto-Skill 05** (`Skills/video/05_TESTI_GRAFICA_SOTTOTITOLI.md`) e posiziona testi, titoli o effetti al timestamp `timeSec` indicato applicando gli standard estetici professionali (Visual-First Design Loop + anteprime Full-Res).
4. **Annotazioni Grafiche (`annotations[]` + `annotatedFrames[]`)**:
   - **Ispeziona SEMPRE** ogni `annotatedFrames[].annotatedPath` (e `rawPath`) con `read_file` multimodale per vedere esattamente dove l'utente ha disegnato rettangoli, ellissi, frecce o forme libere e analizzare lo sfondo reale.
   - **Leggi SEMPRE** `Skills/video/05_TESTI_GRAFICA_SOTTOTITOLI.md` prima di generare testi/grafiche: vieta box/pillole da sottotitolo su sfondi uniformi, impone tipografia editoriale e richiede anteprime Full-Res verificate con `read_file` prima del render finale.
   - Usa le coordinate reali in pixel (`annotations[].px` o `annotations[].shapes[].px`) e l'intervallo `[startSec, endSec]` insieme al campo `label` per posizionare con precisione testi, frecce, callout o maschere nel video finale.
   - **Casella di testo Smart (`shape: "textbox"` / `kind: "textbox"`)**: il riquadro tratteggiato sul fotogramma è una guida d'area non-WYSIWYG; leggi sempre i due campi strutturati distinti: `textToInsert` (testo esatto da inserire nel video) e `agentNote` (istruzioni operative/stilistiche per l'Agente AI).
5. **Iterazione Rapida a 4 Mani (Anteprima Veloce + Master Speculativo)**: quando esegui un render da EDL (specialmente dopo una modifica mirata su un singolo testo/effetto/porzione della timeline), applica sempre [`Skills/SKILL_VIDEO_COWORKING.md` Sez. 2.1](../../../../Skills/SKILL_VIDEO_COWORKING.md): sforna prima un'anteprima veloce (`--preview`, o solo dello spezzone modificato con `--start`/`--end`), poi avvia subito in background il render completo definitivo (pronto su OK, oppure killato subito su nuova iterazione).
