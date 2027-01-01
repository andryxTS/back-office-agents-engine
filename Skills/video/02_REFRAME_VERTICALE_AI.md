# SOTTO-SKILL 02: REFRAME VERTICALE 9:16 / 4:5 CON AI OUTPAINTING + BLUR RIFLESSO (`video_vertical_outpaint.py`)

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Script**: `tools/video/video_vertical_outpaint.py`

## 1. Quando Usarla
- Video girato in orizzontale (es. `1920×1080`) su **treppiede fisso** da trasformare in formato verticale **Instagram Reels (`9:16`, `1080×1920`)** o **Feed (`4:5`, `1080×1350`)**.
- Estende sopra e sotto la scena (soffitto/pavimento/sfondo statico) usando `image-generator` su un fotogramma centrale, con **blur riflesso dinamico** all'inizio e sul finale e **fade-in / fade-out** ai delimitatori temporali in cui i soggetti entrano/escono dal riquadro.

## 2. Workflow Vincolante a 2 Fasi (Anteprima Prima del Render)

### FASE 1 — Anteprima Statica dell'Estensione AI (NESSUN rendering video)

1. **Rilevamento crop laterale (se l'utente invia uno screenshot con 2 delimitatori rossi)**:
   ```powershell
   python tools/video/video_vertical_outpaint.py detect-red-lines --screenshot "<path_screenshot.png>" --video-width 1920
   ```
   Restituisce `crop_x` e `crop_w` pronti all'uso.

2. **Estrazione fotogramma centrale e preparazione tela template**:
   ```powershell
   python tools/video/video_vertical_outpaint.py prep-template --input "<video>" --time 15 --crop-x 406 --crop-w 1188 --aspect 9:16 --out-dir "<scratch>"
   ```
   - Verifica `frame_mid_cropped.png` con `read_file` (i soggetti devono essere ben dentro il frame, non tagliati sui bordi superiore/inferiore; altrimenti varia `--time`).
   - Annota `y0`, `y1`, `mid_scaled_path` e `canvas_template_path` stampati in `geometry.json`.

3. **Estensione verticale AI via `invoke_subagent` (`TypeName: "image-generator"`)**:
   Passa `canvas_template_path` con questo **Prompt Template**:
   > Edit/outpaint the provided `<aspect>` vertical template image (`<canvas_template_path>`). Fill ONLY the empty white top band and empty white bottom band so the room/scene extends photorealistically to the top and bottom edges. Keep the central photograph 100% identical in position, scale, color, and lighting (do NOT zoom, shift, crop, or alter subjects). Match exact perspective, lighting, and textures of ceiling/walls (top) and floor/ground (bottom), adding NO extra people, objects, or text. Ensure completely seamless borders.

4. **Composizione fedele (frame reale al centro + bande AI con feathering)**:
   ```powershell
   python tools/video/video_vertical_outpaint.py compose-preview --mid-frame "<mid_scaled_path>" --outpaint "<path_ai_gen>" --y0 <y0> --y1 <y1> --aspect 9:16 --feather 8 --out "<cartella_video>\_intermedi\Anteprima_9x16.png"
   ```
   - Ispeziona `<cartella_video>\_intermedi\Anteprima_9x16.png` con `read_file` per accertarti che prospettiva e giunzioni siano invisibili.
   - **Fermati qui** e mostra l'anteprima all'utente chiedendo: (a) approvazione/eventuale ritaglio più stretto, (b) secondi di fade-in iniziale e fade-out finale.
   - *Safe Zone `9:16`*: `prep-template`/`build-overlay`/`render` accettano `--center-y-norm` (default `0.50`; es. `0.44` per alzare leggermente la fascia centrale sopra i controlli inferiori Reels/TikTok/Shorts). `geometry.json` riporta `safe_zone_9x16_y_range` e `subject_safe_y_range`.

---

### FASE 2 — Adattamento Geometrico & Rendering Video Finale

1. **Costruzione maschera RGBA `overlay_bands.png` (anche se l'utente stringe il crop!)**:
   > **Regola d'Oro**: se l'utente approva l'estensione AI ma chiede di stringere un po' il crop laterale per avere più zoom, **NON rigenerare l'immagine AI**! `build-overlay` rimappa geometricamente l'outpaint già approvato al sub-pixel con `Image.Transform.EXTENT` (se il crop non cambia, passa `--new-crop-x = --old-crop-x` e `--new-crop-w = --old-crop-w`).
   ```powershell
   python tools/video/video_vertical_outpaint.py build-overlay --outpaint "<path_ai_gen>" --old-crop-x 406 --old-crop-w 1188 --new-crop-x 514 --new-crop-w 1080 --aspect 9:16 --feather 10 --out "<scratch>\overlay_bands.png" --video "<video>" --time 15 --out-preview "<cartella_video>\Anteprima_9x16_zoom.png"
   ```
   *(Suggerimento qualità: su sorgenti `1920×1080`, un crop `new-crop-w = 1080` genera un centro `1080×1080` nativo senza alcun ricampionamento del video centrale, con bande da `420 px` sopra e sotto).*

2. **Rendering Video Finale (Standard o Master)**:
   - Calcolo tempi fade: se i soggetti entrano completamente nel canvas a `T_in` (es. `3.0s`) ed escono/sbordano a `T_out` (es. `28.0s`), usa `--fade-in 3.0 --fade-in-dur 1.2` e `--fade-out 26.8 --fade-out-dur 1.2` (così il ritorno al blur si completa **esattamente entro** `28.0s`).
   ```powershell
   python tools/video/video_vertical_outpaint.py render --input "<video>" --overlay "<scratch>\overlay_bands.png" --crop-x 514 --crop-w 1080 --aspect 9:16 --fade-in 3.0 --fade-in-dur 1.2 --fade-out 26.8 --fade-out-dur 1.2 --blur-sigma 32 --quality standard --out "<cartella_video>\Video_Instagram_9x16.mp4" --verify-out "<scratch>\verify_4up.jpg"
   ```
   - Per versione **Master ad alto bitrate** (editing successivo / aggiunta scritte / input per Sotto-Skill 03): sostituisci `--quality standard` con `--quality master` (`crf 12`, ~15 Mbps) e salva in `<cartella_video>\_intermedi\<nome>_MASTER.mp4` (così la root resta pulita per i file finali pubblicabili).
   - **Iterazione rapida a 4 mani** ([`SKILL_VIDEO_COWORKING.md` Sez. 2.1](../SKILL_VIDEO_COWORKING.md)): aggiungi `--preview` (e opzionalmente `--start <t1> --end <t2>` per un singolo spezzone, es. verifica fade-in/out) per generare subito l'anteprima veloce a bassa risoluzione, poi avvia in background il render definitivo completo.
   - Ispeziona sempre `<scratch>\verify_4up.jpg` con `read_file` prima di consegnare.
