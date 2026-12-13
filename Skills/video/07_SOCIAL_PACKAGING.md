# SOTTO-SKILL 07: COPERTINE BRANDIZZATE & SOCIAL PACKAGING

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Ambito**: Copertine brandizzate con verifica griglia `3:4`, capitoli YouTube da EDL, caption/hashtag coerenti col Tone of Voice e deliverable `_SOCIAL_PACK.md` (`tools/video/video_social_pack.py`).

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
