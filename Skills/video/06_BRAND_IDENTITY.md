# SOTTO-SKILL 06: MULTI-BRAND IDENTITY & ONBOARDING VIDEO

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Ambito**: Creazione, gestione, validazione ed evoluzione di identità Brand e Format video riutilizzabili (`tools/video/brand_manager.py`).
> **Obbligo**: leggi questa Sotto-Skill prima di creare, modificare o selezionare un'identità di brand per video, copertine o social pack.

---

## 1. Architettura Dual-Workspace & Regole di Storage

1. **Engine (`<ENGINE_ROOT>`) — Solo Lettura**: gli script (`tools/video/`) e i preset di sistema (`tools/video/presets/`: `safe_zones.json`, `system_formats.json`, `brand_archetypes.json`) vivono nell'Engine. **MAI** salvare dati utente, brand o file temporanei nell'Engine.
2. **Dati Utente (`<USER_ROOT>/video/`) — Persistente**: tutti i brand (`brands/<slug>/brand.json`, loghi, font, riferimenti visivi) e i format personalizzati (`custom_formats.json`) vivono nel repository utente e vengono inizializzati automaticamente da `brand_manager.py`.
3. **Ereditarietà Deterministica (4 Livelli)**:
   `System Format (Engine)` → `User Custom Format` → `Brand (+ Format Overrides)` → `Flag CLI espliciti`.
4. **Portabilità**: dentro `brand.json` sono vietati percorsi assoluti; si usano solo riferimenti portabili (`system_font:...`, `user_fonts:...`, `brand_fonts:...`, `assets/...`).
5. **UX Zero-Tech verso l'Utilizzatore**: non citare mai `brand.json`, `schemaVersion`, `CLI`, `scratch/`, `system_font:` o percorsi tecnici. Parla di *stile del canale/profilo*, *tavola di stile*, *palette*, *font* e *formato*.

---

## 2. Quick Reference CLI (`tools/video/brand_manager.py`)

```powershell
# Inizializza workspace video utente (idempotente)
python tools/video/brand_manager.py init-workspace --json

# Elenca brand, format custom, format di sistema e archetipi
python tools/video/brand_manager.py list --json

# Elenca font editoriali disponibili (esclusi font UI vietati da Sotto-Skill 05)
python tools/video/brand_manager.py list-fonts --category serif --json

# Crea nuovo brand da archetipo (editorial_warm | modern_social | corporate_clean | luxury_minimal)
python tools/video/brand_manager.py create --brand <slug> --from-archetype editorial_warm --display-name "Nome Brand" --set-default --json

# Ispeziona profilo effettivo post-merge a 3 livelli
python tools/video/brand_manager.py show --brand <slug> --format ig_reel_9x16 --effective --json

# Valida schema, font, asset e contrasti WCAG 2.1
python tools/video/brand_manager.py validate --brand <slug> --json

# Aggiorna incrementalmente (backup automatico in brand_history/)
python tools/video/brand_manager.py update --brand <slug> --patch-json '<json_o_path>' --json

# Registra un format personalizzato estendendo un preset di sistema
python tools/video/brand_manager.py register-format --format-id <id> --extends ig_reel_9x16 --patch-json '<json>' --json

# Salva un riferimento visivo/testuale (grid | style_tile | approved_frame | captions)
python tools/video/brand_manager.py add-reference --brand <slug> --file <path> --kind approved_frame --json
```

---

## 3. Flusso A — Creazione Brand da Zero

Usa questo flusso quando l'utente vuole definire un nuovo stile per un profilo o canale partendo da zero:

1. **Intervista sintetica (max 5–6 domande, tono colloquiale)**:
   - Nome del profilo/canale e piattaforma principale (Instagram Reel, YouTube, TikTok, Feed).
   - Atmosfera visiva desiderata (es. *caldo/editoriale*, *moderno/ritmato*, *istituzionale/pulito*, *minimalista/cinema*).
   - Eventuali colori o logo già esistenti.
   - Tono di voce per testi e descrizioni (es. prima persona, diretto, poetico, professionale; uso emoji sì/no).
   - Eventuali hashtag fissi o parole/cliché da evitare assolutamente.
2. **Scelta Archetipo & Font**:
   - Mappa le risposte su uno dei 4 archetipi (`editorial_warm`, `modern_social`, `corporate_clean`, `luxury_minimal`).
   - Verifica i font editoriali disponibili con `brand_manager.py list-fonts` (rispettando il bando dei font UI della Sotto-Skill `05`).
3. **Creazione & Validazione**:
   - Esegui `brand_manager.py create --brand <slug> --from-archetype <id> --display-name "<Nome>"` (eventualmente passando `--json-file` con gli override emersi dall'intervista).
   - Esegui `brand_manager.py validate --brand <slug> --json` per confermare font e contrasti WCAG.
4. **Style Tile & Approvazione Visiva** *(con `video_brand_gfx.py render-style-tile`)*:
   - Genera la tavola di stile in `scratch/`, ispezionala con `read_file`, mostrala all'utente per conferma e salvala come riferimento con `add-reference --kind style_tile`.

---

## 4. Flusso B — Reverse-Engineering da Profilo Social / Asset Locali (`tools/video/brand_analyzer.py`)

Usa questo flusso quando l'utente ha già un profilo Instagram/YouTube/TikTok o una cartella di video/asset e vuole estrarre automaticamente il proprio stile coerente.
- **Esplorazione Live / Indicazioni in Chat**: anche quando l'analisi avviene live su Chrome (`ChromeBackOffice :9223`) o da screenshot/indicazioni dell'utente (senza `download-samples`), registra **subito** il brand con `brand_manager.py create` + `validate` (mai salvare solo un `.md` sparso) e annota subito eventuali vincoli di copertina (primo piano vs figura intera, consenso AI outpaint).

### Guardrail Anti-Ban Obbligatorio
- Su browser autenticato (`ChromeBackOffice :9223`, Regola 14 — **mai** `TypeName: "browser"` per account autenticati): campiona **massimo 6–12 post recenti** o URL indicati dall'utente; **vietato** scrolling massivo o scraping automatizzato.
- `brand_analyzer.py download-samples` impone un tetto rigido `--max-items <= 10` con pausa tra richieste; se un profilo è privato o bloccato, passa subito al fallback su **cartella locale di video/asset** o screenshot Full-Res dal player.

### Sequenza Operativa (6 Step)
1. **Raccolta campioni social (o cartella locale)**:
   - Cattura 1–2 screenshot della griglia profilo (`scratch/profile_grid.png`) ed estrai bio + 6–10 caption/hashtag reali in `scratch/raw_social_posts.json`.
   - Salva 3–5 URL di post recenti in `scratch/urls.txt` e scarica i video campione (oppure punta direttamente alla cartella video locale dell'utente):
     ```powershell
     python tools/video/brand_analyzer.py download-samples --urls-file "<scratch>/urls.txt" --out-dir "<scratch>/samples" --max-items 5 --json
     ```
2. **Estrazione frame chiave & metadati tecnici**:
   ```powershell
   python tools/video/brand_analyzer.py extract-key-frames --input-dir "<scratch>/samples" --out-dir "<scratch>/frames" --json
   ```
3. **Analisi visiva (CIE Lab K-means) & analisi caption/hashtag**:
   ```powershell
   python tools/video/brand_analyzer.py analyze-visuals --frames-dir "<scratch>/frames" --grid-img "<scratch>/profile_grid.png" --out "<scratch>/visual_report.json" --json
   python tools/video/brand_analyzer.py analyze-captions --posts-json "<scratch>/raw_social_posts.json" --out "<scratch>/captions_report.json" --sample-md-out "<scratch>/sample_captions.md" --json
   ```
4. **Ispezione visiva & conferma font (`read_file` + `font-compare`)**:
   - Apri `all_samples_contact_sheet.jpg` e i frame chiave con `read_file` nativo.
   - Se nei video è presente un titolo reale, ritaglialo in `scratch/title_crop.png` e genera il provino visivo con 4 font editoriali locali così l'utente può scegliere il più fedele con un solo sguardo:
     ```powershell
     python tools/video/brand_analyzer.py font-compare --crop-img "<scratch>/title_crop.png" --sample-text "Titolo di Esempio" --candidates "AGaramondPro-Italic.otf,ACaslonPro-Semibold.otf,MinionPro-Semibold.otf,Rubik-Bold.ttf" --out "<scratch>/font_compare.png" --json
     ```
5. **Style Tile & Approvazione Utente**:
   - Crea la bozza del brand unendo `suggestedPalette`, `suggestedSocialVoice` e il font scelto, genera la Style Tile (`video_brand_gfx.py render-style-tile`), ispezionala con `read_file` e chiedi conferma all'utente.
6. **Salvataggio Definitivo & Golden References**:
   - Salva il brand con `brand_manager.py create` (o `update`) e archivia i riferimenti con `brand_manager.py add-reference` (`grid`, `style_tile`, `captions`, `approved_frame`).

---

## 5. Flusso C — Brand Evolution Loop (Aggiornamenti Incrementali)

Quando l'utente chiede di ritoccare lo stile di un brand già esistente (es. *"rendi i titoli un filo più piccoli"*, *"aggiungi questi 3 hashtag fissi"*, *"usa questo frame come riferimento approvato"*):

1. Prepara una patch JSON minimale con i soli campi da modificare.
2. Esegui `brand_manager.py update --brand <slug> --patch-json '<patch>' --json`:
   - lo script valida la configurazione **prima** di scrivere, salva automaticamente una copia timestampata in `brand_history/` e aggiorna `_registry.json`.
3. Se l'utente approva un frame/copertina particolarmente riuscito, salvalo come Golden Reference con:
   `brand_manager.py add-reference --brand <slug> --file <png> --kind approved_frame --json`.
