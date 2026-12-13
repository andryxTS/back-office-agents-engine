# SOTTO-SKILL 01: ESTRAZIONE & TAGLIO LOSSLESS (`video_cut.py`)

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Script**: `tools/video/video_cut.py`

## 1. Quando Usarla
- L'utente chiede di estrarre uno o più spezzoni da un video (`.MOV`, `.mp4`, `.mkv`) in modalità **lossless** (copia diretta dei flussi video/audio, zero ricodifica, velocità ~200–300×).
- Supporta estrazione multipla in un solo comando ripetendo `--clip START-END`.

## 2. Comando Standard (Multi-Spezzone Lossless)
```powershell
python tools/video/video_cut.py --input "D:\Video\file.MOV" --clip 0:00-0:31 --clip 0:55-3:38
```
- **Output predefinito**: salva nella stessa cartella del sorgente come `<nome>_00-00_00-31.MOV` e `<nome>_00-55_03-38.MOV` (non sovrascrive mai il sorgente).
- **Opzioni utili**:
  - `--out-dir "<cartella>"`: salva in una cartella diversa.
  - `--prefix "<prefisso>"`: personalizza il prefisso del nome file.
  - `--json`: restituisce il riepilogo strutturato in JSON.
  - `--reencode --crf 16`: solo se l'utente richiede esplicitamente un taglio al singolo fotogramma esatto (ricodifica H.264, output `.mp4`).

## 3. Note Tecniche & Comunicazione all'Utente
- In modalità lossless (`-c copy`), il taglio si aggancia al **fotogramma chiave (keyframe)** più vicino: la durata effettiva può quindi variare di una frazione di secondo (~0,1–0,3 s) rispetto al timestamp richiesto. Informare brevemente l'utente con una nota discreta.
- Lo script usa `-ss` prima di `-i` insieme a `-t` (durata calcolata `end - start`) per evitare ambiguità tra `-ss` e `-to` e per evitare errori di muxing sui flussi ausiliari `tmcd`/`mebx` dei `.MOV` di iPhone.
