# SOTTO-SKILL 03: DYNAMIC REFRAME / VIRTUAL CAMERAMAN (`video_dynamic_reframe.py`)

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Script**: `tools/video/video_dynamic_reframe.py`

## 1. Quando Usarla
- Trasformare un video verticale già pronto su **treppiede fisso** (idealmente il `_MASTER.mp4` della Sotto-Skill 02, oppure un qualsiasi video fisso) in un Reel dinamico stile **cameraman con gimbal**: pan orizzontale e zoom fluido per tenere soggetto o coppia sempre ben riempiti a piena larghezza, tagliando lo spazio laterale inutilizzato.
- **Come funziona**: ricostruisce lo sfondo vuoto tramite mediana temporale su ~45 fotogrammi, traccia la sagoma a ~30 fps, esclude eventuali riflessi nello specchio, applica un inviluppo di anticipo (`--env-sec`, così la camera si allarga un attimo prima che aprano le braccia) e smussa con filtro gaussiano a fase zero (`--smooth-sec`, zero lag e zero mal di mare).

## 2. Step 1 — Tracking & Diagnostica Visiva (Obbligatoria Prima del Render)
```powershell
python tools/video/video_dynamic_reframe.py track --input "<video_master.mp4>" --roi-y0 420 --roi-y1 1500 --mirror-bottom-y 680 --max-zoom 1.45 --margin 1.24 --env-sec 0.6 --smooth-sec 0.95 --safe-zone auto --out-path "<scratch>\camera_path.npz" --debug-out "<scratch>\track_debug_6up.jpg"
```
- **Parametri chiave da tarare**:
  - `--safe-zone`: profilo Safe Zone soggetto (`auto` default: `social_vertical_9x16` su verticali, `youtube_16x9` su orizzontali; oppure `none` / chiave in `safe_zones.json`). Mantiene il soggetto dentro `subjectSafeBox` evitando che pan/zoom lo spingano sotto barra superiore, colonna reaction o fascia inferiore UI.
  - `--roi-y0` / `--roi-y1`: fascia verticale del video reale dentro il canvas `1080×1920` (es. `420` e `1500` se viene da `1080×1080` centrale; `0` e `0` se tutto il frame è video reale).
  - `--mirror-bottom-y`: coordinata Y (relativa alla ROI) del bordo inferiore di un eventuale specchio a parete (es. `680` su `1080`). Tiene solo sagome che arrivano sul pavimento sotto lo specchio, annullando al 100% i riflessi. Se **non c'è specchio**, imposta `--mirror-bottom-y 0`.
  - `--max-zoom`: tetto massimo zoom (`1.45` default = ottimo equilibrio tra riempimento e nitidezza HD; `1.6` per effetto più spinto).
  - `--margin`: margine di respiro laterale (`1.24` = ~12% per lato; aumenta a `1.30` se i movimenti di braccia sono molto ampi).
  - `--smooth-sec`: inerzia della camera (`0.95` default = effetto gimbal morbido; `0.6` più reattivo, `1.3` più lento/cinematico).
- **Controllo obbligatorio**: apri `<scratch>\track_debug_6up.jpg` con `read_file` e verifica che in tutti e 6 i fotogrammi la box verde agganci solo i soggetti reali (non lo specchio), la finestra rossa non tagli mani o piedi e il soggetto resti dentro la cornice verde Safe Zone (fuori da barre/icone social).

## 3. Step 2 — Rendering Finale Sub-Pixel a 60 fps
```powershell
python tools/video/video_dynamic_reframe.py render --input "<video_master.mp4>" --camera-path "<scratch>\camera_path.npz" --crf 14 --out "<cartella_video>\_intermedi\<nome>_DYNAMIC.mp4" --verify-out "<scratch>\verify_dynamic_4up.jpg"
```
- Applica crop+scale sub-pixel con `cv2.warpAffine` (`INTER_CUBIC`) inviato via pipe a `ffmpeg` (`libx264 -crf 14`, copia audio originale `-c:a copy`).
- **Iterazione rapida a 4 mani** ([`SKILL_VIDEO_COWORKING.md` Sez. 2.1](../SKILL_VIDEO_COWORKING.md)): aggiungi `--preview` (e opzionalmente `--start <t1> --end <t2>`) per verificare subito la fluidità di pan/zoom in bassa risoluzione, avviando in background il render definitivo completo.
- Ispeziona `<scratch>\verify_dynamic_4up.jpg` con `read_file` prima di consegnare all'utente.
