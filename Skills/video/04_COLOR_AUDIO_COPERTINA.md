# SOTTO-SKILL 04: COLOR GRADING, AUDIO STUDIO IN FASE & FOTO COPERTINA HQ

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Script**: `tools/video/video_audio_sync.py`, `tools/video/video_cover_candidates.py`

## 1. Color Grading Morbido + Sostituzione Audio Studio in Fase (`video_audio_sync.py`)
Migliora l'esposizione di riprese in sala (apre ombre/mezzitoni senza bruciare i faretti, scalda leggermente gli incarnati, aggiunge +10% colore e micro-nitidezza, esportando in Master `crf 12` visivamente lossless) e sostituisce l'audio della sala con la traccia MP3 originale **agganciata in fase al millisecondo** (inviluppo RMS 10ms + cross-correlazione forma d'onda) con rapidi fade-in (`0.4 s`) e fade-out (`1.0 s`).

- **Video singolo**:
  ```powershell
  python tools/video/video_audio_sync.py sync-render --video "<video_dynamic.mp4>" --audio "<brano.mp3>" --grade --fade-in 0.4 --fade-out 1.0 --out "<video_FINAL.mp4>"
  ```
- **Montaggio a 2 clip con riprese distinte** (es. `IMG_2676` + `IMG_2678`, transizione a `47.5s` durata `0.5s`):
  ```powershell
  python tools/video/video_audio_sync.py sync-render --video "<video_dynamic.mp4>" --audio "<brano.mp3>" --grade --seg2-at 47.5 --seg2-xfade 0.5 --fade-in 0.4 --fade-out 1.0 --out "<video_FINAL.mp4>"
  ```
- **Regola di sicurezza**: verifica sempre lo `z_score` stampato dallo script (deve essere `>= 8` per un aggancio sicuro; sotto `5` avvisare l'utente).
- **Master Clean per Fase 2** ([`SKILL_VIDEO_COWORKING.md` Sez. 2.2](../SKILL_VIDEO_COWORKING.md)): se il video passerà poi a testi, grafiche, speed-ramp o rifiniture in **Video & Audio Studio**, salva l'output `crf 12` come `_master/<nome>_MASTER_CLEAN.mp4` (accanto al progetto) e scrivi/aggiorna `_master/<nome>.pipeline.json` con sorgente e parametri di Fase 1, così la Fase 2 ripartirà sempre dal master pulito senza perdita di generazione.
- **Iterazione rapida a 4 mani** ([`SKILL_VIDEO_COWORKING.md` Sez. 2.1](../SKILL_VIDEO_COWORKING.md)): aggiungi `--preview` (e opzionalmente `--start <t1> --end <t2>`) a `sync-render` per verificare subito sync audio e color grade su un'anteprima leggera mentre il master definitivo gira in background.

## 1.1 Mastering Audio Rapido per Riprese Smartphone (Voce / Strumento Acustico)
Quando non si sostituisce la traccia con un MP3 studio ma si vuole migliorare l'audio originale registrato da telefono (piano/chitarra/voce o parlato), usa i preset pronti in `rk.AUDIO_PRESETS` direttamente dentro `rk.render_video_stream` in **singolo passaggio** (nessuna doppia ricodifica H.264):
- **`acoustic_phone_warm`**: pulizia fondo + bassi caldi (`lowshelf 135Hz +4.5dB`), controllo mud (`320Hz -2dB`), presenza (`3.2kHz +2dB`), aria (`8.5kHz +2.5dB`), compressione gentile (`2.2:1`) e `loudnorm -14 LUFS / -1.2 TP`. Ideale per esecuzioni acustiche piano/voce.
- **`voice_clean`**: taglio sub (`highpass 70Hz`), riduzione rumore, pulizia medi-bassi (`280Hz -2dB`), intelligibilità (`3kHz +2.5dB`), compressione `2.5:1` e `loudnorm -14 LUFS`. Ideale per reel parlati/tutorial.
```python
res = rk.render_video_stream(
    src_video, out_path, overlays, mode="standard",
    audio_preset="acoustic_phone_warm",
    audio_fade_in=0.08, audio_fade_out=0.70,
    video_fade_in=0.30, video_fade_out=0.70,
)
```

## 2. Procedura Foto Copertina Reel (5 Alternative -> Scelta -> Upscale HQ)
1. **Estrazione automatica di 5 alternative ben visibili** (`video_cover_candidates.py`):
   ```powershell
   python tools/video/video_cover_candidates.py --input "<video_FINAL.mp4>" --out-dir "<scratch>\covers" --count 5 --skip-start 4.5 --skip-end 3.5
   ```
   - Lo script seleziona automaticamente **5 momenti diversi e distanziati** privilegiando i fotogrammi in cui **entrambi i volti sono rivolti verso la camera e più nitidi** (Haar face detection + varianza Laplaciano) e genera una griglia numerata `1..5` (`candidates_5up.jpg`).
2. **Presentazione all'utente**: salva la griglia numerata `1..5` in `<cartella_video>\_intermedi\` (o in `scratch/`) e mostrala così l'utente può scegliere il momento migliore senza sporcare la cartella principale.
3. **Generazione Copertina HQ via `invoke_subagent` (`TypeName: "image-generator"`)**:
   - Passa il PNG full-res scelto (`cover_cand_<N>_*.png`) con questo **Prompt Template**:
     > Professional DSLR photo enhancement and high-resolution upscaling of this 9:16 dance reel still (`<path>`). CRITICAL: Preserve 100% of both dancers' exact facial features, expressions, hairstyles, outfits, poses, and the dance studio background identically — do NOT alter faces or invent details. Upgrade only optical sharpness, natural skin texture, clean low-noise clarity, balanced soft studio lighting, and rich natural colors so it looks like a crisp full-frame DSLR cover photo.
   - Ispeziona sempre la copertina generata con `read_file` prima di consegnarla per verificare che i volti siano fedeli al 100%.
