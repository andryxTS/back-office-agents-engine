# SOTTO-SKILL 05: TESTI, GRAFICA, EFFETTI & STANDARD ESTETICI VIDEO

> **Parent Hub**: [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md) | **Ambito**: Titoli, scritte, lower-third, sottotitoli, watermark, annotazioni grafiche e transizioni/effetti luce (Pillow + FFmpeg).
> **Obbligo**: leggi e applica integralmente questa Sotto-Skill **prima** di generare qualsiasi testo, grafica o effetto visivo su un video.

---

## 1. Principio Zero Amatorialità (Regola Aurea)
- **Nulla deve MAI risultare amatoriale**: ogni titolo, scritta, lower-third o effetto visivo deve avere la cura estetica di un art director / motion designer professionista, pensato su misura per quel preciso fotogramma e per il tono del video.
- **Standard di riferimento**: videoclip musicali acustici/live session (*Tiny Desk*, *COLORS*, *Mahogany Sessions*), reel editoriali di brand e cinema documentario — **mai** sottotitoli YouTube, slide PowerPoint, WordArt o template generici da app mobile.

---

## 2. Anti-Pattern Vietati (Bando Assoluto)
1. **NO "trucchetti da sottotitolo" su sfondi puliti**: **VIETATO** racchiudere titoli o nomi dentro pillole, badge, rettangoli semi-trasparenti, cornici o bordini (`outline`) — specialmente sopra sfondi uniformi (pareti, cielo, sfocati).
2. **NO font da interfaccia UI**: **VIETATO** usare `Segoe UI`, `Arial`, `Calibri`, `Tahoma`, `Comic Sans` o `Impact` per titoli/scritte quando su Windows (`C:\Windows\Fonts`) sono disponibili font editoriali professionali (`ACaslonPro`, `AGaramondPro`, `MinionPro`, `MyriadPro`, `TrajanPro`, `OratorStd`, `Bahnschrift`, `Rubik`, `Georgia`).
3. **NO falso letter-spacing con spazi ASCII**: **VIETATO** scrivere `"E M I"` per allargare un titolo (sballa il kerning e la centratura ottica). Disegna sempre glifo-per-glifo con tracking reale in pixel (`draw_tracked_text`).
4. **NO colori piatti digitali & tipografia grezza**:
   - Evita nero assoluto `#000000` e bianco assoluto `#FFFFFF` puri: usa toni organici coerenti con la scena (es. espresso/antracite caldo `#26201B` o `#1F2226` al 90–94% opacità; avorio/bianco caldo `#FAF6F0` o `#F5EFE6`).
   - Evita drop-shadow duri con offset rigidi.
   - Nei titoli editoriali usa virgolette tipografiche curve `“...”` e apostrofo tipografico `’` al posto di `"..."` e `'`.
5. **NO flash lavati con `eq=brightness` alto**: **VIETATO** simulare un lampo/glow con `eq=brightness=+0.4` (ingrigisce i neri e dà effetto video bruciato amatoriale). Usa modulazione di `gamma`/esposizione (`eq=gamma=...`) con eventuale micro-boost di `brightness` (<= `0.10`) e tinta calda/saturazione controllata che preservano la profondità dei neri.
6. **NO QA grafico su miniature o griglie coperte**: **VIETATO** valutare la qualità estetica di un titolo su una griglia ridotta `4-up` o con barre di etichetta sovrapposte sopra l'area grafica.
7. **NO crediti piatti uniformi, testi filiformi o fuori Safe Zone social**:
   - **Gerarchia Lockup a 2 Livelli**: crediti/etichette con prefisso (*"Tratto da:"*, *"Cover di:"*, *"Regia:"*) vanno **sempre** impaginati in **2 livelli** (`rk.render_editorial_credit`: occhiello piccolo maiuscoletto tracciato sopra + soggetto principale più grande con contrasto Roman/Italic sotto), **mai** su una singola riga piatta tutta uguale.
   - **Spessore Minimo Anti-Sparizione (Mobile / Non Full-Screen)**: **VIETATO** usare font `Regular`/`Light` sotto i `36px` (su `1920×1080`). Per occhielli/crediti piccoli usa sempre almeno **`Semibold`/`Medium`/`Bold`** e dimensione **`>= 26–28px`** su 1080p (aste `>= 2.5–3px`), così il testo non sparisce mai quando il video è ridotto in finestra o su smartphone (`25–30%`).
   - **Safe Zone di Default (`social_vertical_9x16` & `youtube_16x9`)**: **VIETATO** posizionare testi/crediti dentro la barra superiore Reels (`0–7.5%`), la colonna reaction destra (`81–100%`), la fascia inferiore Reels/TikTok/Shorts (`65–100%`, incl. pallini Repost/condivisioni) oppure su YouTube `16:9` dentro titolo top (`0–10%`), barra player/CC (`83–100%`) e watermark basso-destra (`88–100% × 76–100%`). Sui player web, i crediti persistenti stanno appena sotto il margine sicuro alto (`y >= 10%` su 16:9, `y >= 7.5%` su 9:16).
   - **Dimensioni Minime Leggibili (`16:9` 1080p)**: su `1080p`, versi/testi principali **`84–96px`** (`max_width ~640px` se in angolo, auto-fit su frasi lunghe), lockup album con cover **`136–144px`** (`r=8`, bordo hairline `2px`), autore **`28–32px`** `Semibold` tracciato `+4px`, titolo **`56–60px`** `BoldItalic` tra virgolette curve `“...”` (usa `rk.render_album_lockup`).
   - **Standard Versi Nitidi (Zero Bagliore Fisso)**: su sfondi domestici/misti usa **`BoldItalic` / `SemiboldItalic`** + **contorno scuro sottile calibrato** (`stroke_w=2` @1x in tinta con le ombre della scena, ~85% opacità) + ombra morbida + scrim ellittico smoothstep. **VIETATO un bagliore/glow fisso permanente dietro i caratteri** (sfoca la scritta). Eventuali lampi/pulse brevi sugli accordi vanno aggiunti solo se richiesti e verificati visivamente *before vs peak* (evita aloni deboli `alpha ~0.4` quasi invisibili a `15fps`).
   - **Armonia Palette & Testi Ufficiali**: deriva una micro-palette dalla copertina/scena (scuro armonizzato per scrim/bordo al posto di `#000`, avorio caldo `#FAF6F0` per testo base, accento caldo per filetto e verso clou/chiusura). Sui brani musicali usa **di default il testo ufficiale verificato** (segnalando in 1 riga eventuali varianti del cantato).

---

## 2.1 Safe Zones Social di Default (Source of Truth: `tools/video/presets/safe_zones.json`)

| Formato Default | Zona Sicura Testi/Grafiche (`safeBox`) | Zona Sicura Soggetto (`subjectSafeBox`) | Pixel `1080×1920` / `1920×1080` | Pixel `720×1280` |
| :--- | :--- | :--- | :--- | :--- |
| **`social_vertical_9x16`** *(IG Reels / TikTok / Shorts)* | `x: 6%..81%`, `y: 7.5%..65%` | `x: 5%..84%`, `y: 7.5%..72%` | `x: 65..875`, `y: 144..1248` | `x: 43..583`, `y: 96..832` |
| **`youtube_16x9`** *(YouTube / Player Web)* | `x: 5%..92%`, `y: 10%..83%` | `x: 5%..93%`, `y: 9%..85%` | `x: 96..1766`, `y: 108..896` | *(scala proporzionale)* |

> **Zone UI da evitare**:
> - **Verticale `9:16`**: barra top `0–7.5%` (Reels/profilo/camera/tab), colonna destra `81–100% × 38–85%` (like, commenti, condividi, ripubblica, salva), fascia bassa `65–100%` (account, caption, audio, pallini repost/mi piace).
> - **Orizzontale `16:9`**: titolo top `0–10%`, barra player/scorrimento/CC `83–100%`, watermark canale `88–100% × 76–100%`.
8. **NO zoom/motion animati con `cv2.resize` a dimensioni intere**: **VIETATO** animare zoom lenti o galleggiamenti ridimensionando e incollando su coordinate intere (`int(round(...))`), perché provoca scatti di `1px` e tremolio sui corsivi. Usa **sempre** `rk.render_gradient_text_2x` + `rk.MotionOverlay` (**2× SSAA + `cv2.warpAffine` sub-pixel su BGRA premoltiplicato**).

---

## 3. Protocollo Obbligatorio: Visual-First Design Loop (4 Fasi)

### Fase 1 — Analisi del Frame Grezzo Full-Res (`read_file`)
Prima di aprire **Video & Audio Studio** o scrivere codice grafico, verifica se nella sottocartella `_master/` accanto al video esiste un **`<nome>_MASTER_CLEAN.mp4`** ([`SKILL_VIDEO_COWORKING.md` Sez. 2.2](../SKILL_VIDEO_COWORKING.md)): in caso affermativo usa sempre quello come sorgente di lavoro/render (mai un finale già esportato con grafiche o compresso a bitrate social).
Ispeziona quindi il fotogramma grezzo (`_raw.png` da Video Studio o frame estratto con FFmpeg) alla risoluzione nativa e classifica la zona target. Su riprese smartphone/live verifica subito anche **intro vuota** e **gesto di spegnimento finale** (`inspect_audio.mp3` + frame di coda): lascia solo `~0,4–0,6s` di respiro in ingresso (fade-in `0,25–0,30s`) e fai risuonare interamente l'ultimo accordo/frase prima di un **fade-out rapido (`0,6–0,8s`)**:
- **Caso A — Sfondo uniforme chiaro** *(parete, cielo, tenda, area sfocata luminosa)*:
  - **Scelta di default**: testo **puro e solido** in colore scuro armonizzato con le ombre della scena (es. `#26201B` espresso caldo, `#1F2226` antracite, `#1A2230` blu notte, opacità `90–94%`). **Zero box, zero badge, zero bordi, zero ombre artificiali.**
  - **Deroga Brand Esplicita**: se il Brand dell'utente impone **testo sempre bianco** come firma stilistica riconoscibile, su sfondi chiari è ammesso testo bianco caldo con **contorno nero sottile e calibrato + ombra leggera** (mai grezza/WordArt), privilegiando coerenza di brand e leggibilità immediata.
- **Caso B — Sfondo uniforme scuro** *(abiti scuri, fondale buio, interni notturni)*:
  - **Scelta obbligata**: testo **puro e solido** in avorio/bianco caldo (`#FAF6F0`, `#F5EFE6`), con eventuale micro-ombra diffusissima e quasi impercettibile (`blur >= 10px`, opacità bassa `90–120/255`) per pura profondità.
  - **Zero box, zero bordi.**
- **Caso C — Sfondo complesso / alto contrasto misto** *(luci forti miste a ombre, dettagli fitti)*:
  - **Mai** un rettangolo/box con bordi netti attorno al testo.
  - Usa un **edge/bottom gradient scrim cinematografico** ampio dal bordo più vicino (sfumatura smoothstep da `0%` a max `34–42%` di opacità in colore coerente con le ombre della scena, es. `#120E0B`, senza alcun bordo percepibile) + testo chiaro pulito.

### Fase 2 — Scelta Tipografica & Pairing (`C:\Windows\Fonts`)
Usa **al massimo 2 font coordinati** per l'intero video (1 Display/Titolo + 1 Sans/Maiuscoletto per sottotitoli) e rispetta la *Title Safe Area* (respiro dai bordi e distanza pulita dai volti):

| Tono / Genere Video | Titolo Principale (Display) | Sottotitolo / Credito |
| :--- | :--- | :--- |
| **Acustico / Cantautorale / Intimo / Editoriale** | `AGaramondPro-Italic.otf`, `ACaslonPro-Semibold.otf`, `TrajanPro-Bold.otf` *(fallback: `georgiai.ttf` / `georgiab.ttf`)* | `MyriadPro-Regular.otf` o `OratorStd.otf` (maiuscoletto tracciato `+4..+6px`) |
| **Moderno / Social / Ritmato / Reels** | `Rubik-Bold.ttf`, `MyriadPro-Bold.otf` *(fallback: `bahnschrift.ttf`)* | `MyriadPro-Regular.otf`, `Rubik-Regular.ttf` |
| **Corporate / Istituzionale / Presentazione** | `MinionPro-Semibold.otf`, `MyriadPro-Semibold.otf` | `MyriadPro-Regular.otf` |

### Fase 3 — Anteprima Statica, Contact Sheet QA & Validazione Copertina `3:4` (PRIMA del Render)
1. **Libreria Engine `tools/video/reel_kit.py` (Zero Boilerplate)**: per script Python per-video importa sempre `tools/video/reel_kit.py` (`draw_outlined_multiline`, `render_text_layer`, `render_thought_bubble`, `ClockOverlay`, `SweatDropOverlay`, `alpha_blend_crop`, `apply_bw_glitch`, `apply_fast_forward`, `prepare_mixed_audio_cached`, `render_video_stream`) mantenendo `render_recipe.py` compatto (~80–120 righe) e persistendolo subito nel progetto via **`vs_save_project_artifacts`** (mai solo in `scratch/`).
2. **Contact Sheet QA + Close-Up 1:1 (`render_qa_contact_sheet` + `save_qa_closeup`)**: invece di leggere 8–10 PNG separati nel contesto, genera **1–2 contact sheet JPG ad alta leggibilità (griglia 4×2, `q=82`, lato lungo max `1280px`)** con banda titolo **sopra** ogni fotogramma (mai sovrapposta all'area grafica) e **sempre 1 close-up 1:1 (`rk.save_qa_closeup`) sull'area testo principale** (per intercettare aste `d/i/h/l` tagliate o sfocature invisibili nelle miniature). Ispezionali con `read_file` (`MediaResolution: "medium"`, `"high"` solo per micro-dettagli tipografici). Evita PNG full-res multi-MB in contesto.
3. **Check Matematico Copertina `3:4` (`check_cover_headroom_3x4`)**: prima di consegnare qualsiasi bozza copertina, valida matematicamente e visivamente i margini dentro la griglia centrale `3:4` (`y=285..1635` su `1080×1920`, aria minima `4–6%`): se `ok == False`, correggi le coordinate **prima** di consegnare.
4. Applica la **Checklist di Auto-Critica (5 Domande)**:
   - [ ] *Sembra un titolo da videoclip/reel professionale e NON un sottotitolo o un template amatoriale?*
   - [ ] *Il testo è leggibile al 100% al primo sguardo senza box, pillole o trucchetti artificiali?*
   - [ ] *I colori dialogano in modo naturale con la luce e la palette della scena?*
   - [ ] *Dimensione, peso, tracking, gerarchia, allineamento e distanza da bordi/volti sono equilibrati?*
   - [ ] ***Headroom, Volti & Subject Clearance (Copertine e Titoli)***: *tra le scritte/icone e i **volti, sorrisi, mani in primo piano, teste/capelli o piedi** dei soggetti c'è sempre aria pulita visibile (minimo `4–6%` dell'altezza, mai testo sopra i visi o a sfioro)? Sugli hook ravvicinati posiziona il titolo nella fascia centro-bassa sotto i volti (entro safe area Reels `y <= 1480`). Se lo spazio nativo non basta, alza/scala leggermente il testo oppure estendi lo sfondo con AI outpaint (`image-generator`).*
   - [ ] *Zero overlap con Safe Zone UI (`rk.check_boxes_in_safe_zone` OK)*: *ogni testo, titolo o elemento grafico ricade interamente dentro la cornice verde dei contact sheet QA (`social_vertical_9x16` su `9:16`, `youtube_16x9` su `16:9`), lontano da barra superiore, colonna reaction destra, fascia inferiore/pallini repost e watermark?*
   - [ ] *C'è anche un solo elemento decorativo superfluo (linea, bordino, cornice, ombra dura) che posso rimuovere per renderlo più pulito?*
4. Se anche **una sola** risposta è negativa, ritocca lo script, rigenera il PNG Full-Res e ri-ispezionalo prima di passare al render.

### Fase 4 — Anteprima Veloce + Master Speculativo in Background + Verifica Post-Render
- Dopo l'approvazione visiva della Fase 3, applica il workflow di [`SKILL_VIDEO_COWORKING.md` Sez. 2.1](../SKILL_VIDEO_COWORKING.md):
  1. Genera prima un'**anteprima veloce** (`--preview`, o solo dello spezzone modificato con `--preview --start <t1> --end <t2>`) e consegnala subito con `bo_file_card`.
  2. Avvia **automaticamente in background** il render completo definitivo (`standard` o `master`): se l'utente conferma è già pronto, altrimenti killa subito il task master (`manage_task`) e ripeti l'iterazione con anteprime veloci.
- Sul render finale, estrai singoli fotogrammi **JPG leggeri** (`q=82`, lato lungo max `1280px`, `-hide_banner -v error -nostats`, senza barre nere sopra i testi) nei momenti chiave (ogni titolo + picco effetti) e ispezionali con `read_file` (`MediaResolution: "medium"`) prima di consegnare, **verificando sempre che `hasAudio: true`** su preview e master (salvo video intenzionalmente muti). **Mai** chiamare `read_file` direttamente sul master `.mp4` finale.
- **Aggiornamento Ricetta Pipeline**: se è presente `_master/<nome>.pipeline.json` (o hai creato un `_master/`), aggiorna la sezione `phase2` con il percorso EDL, i parametri dei testi/overlay, l'eventuale curva Fast-Forward, l'anticipo audio e i punti di trim/fade, così eventuali ritocchi futuri ripartiranno subito dal `MASTER_CLEAN` con zero degrado.

---

## 4. Modalità Brand-Aware (`tools/video/video_brand_gfx.py`)

Quando è attivo un **Brand** (`Skills/video/06_BRAND_IDENTITY.md`), **usa obbligatoriamente `tools/video/video_brand_gfx.py`** invece di scrivere script Pillow/FFmpeg ad hoc. Lo script applica automaticamente palette, pairing tipografico, tracking reale, virgolette tipografiche, word-wrap bilanciato, classificazione automatica sfondo (Caso A/B/C), smoothstep scrim e controllo Safe Zones per piattaforma:

```powershell
# 1. Style Tile del Brand (1920x1280: palette, Casi A/B/C, Lower-Third, cover 3:4)
python tools/video/video_brand_gfx.py render-style-tile --brand <slug> --out "<scratch>/style_tile.png" --json

# 2. Piano grafico da EDL di Video Studio (riconosce role o [TITLE]/[LT]/[CALLOUT], salta [CHAPTER]/Fade)
python tools/video/video_brand_gfx.py plan-from-edl --brand <slug> --edl "<edl.json>" --video "<video.mp4>" --out "<scratch>/gfx_plan.json" --json

# 3. Overlay RGBA + Anteprime Full-Res (pulite + safe-zone) per Auto-Critica Visiva (Fase 3)
python tools/video/video_brand_gfx.py preview-overlays --brand <slug> --video "<video.mp4>" --plan "<scratch>/gfx_plan.json" --out-dir "<scratch>" --show-safe-zones --json

# 4. Copertina Brandizzata + Verifica Griglia IG 3:4 affiancata
python tools/video/video_brand_gfx.py render-cover --brand <slug> --image "<cover_hq.png>" --title "Titolo" --kicker "Occhiello" --out "<Copertina_Final.png>" --grid-check-out "<scratch>/cover_grid_check.png" --json

# 5a. Anteprima veloce (intera o solo spezzone modificato --start/--end) per iterazione rapida a 4 mani
python tools/video/video_brand_gfx.py render-video --video "<video.mp4>" --plan "<scratch>/gfx_plan.json" --overlays-dir "<scratch>" --out "<scratch>/out_PREVIEW.mp4" --preview --start 0:12 --end 0:20 --json

# 5b. Render finale in singolo passaggio FFmpeg (-c:a copy) + frame di verifica Full-Res puliti (avviato in background speculativo dopo 5a)
python tools/video/video_brand_gfx.py render-video --video "<video.mp4>" --plan "<scratch>/gfx_plan.json" --overlays-dir "<scratch>" --out "<out.mp4>" --quality standard --verify-dir "<scratch>/verify" --json
```

---

## 5. Ricette Tecniche Pronte (Modalità Rapida Senza Brand — Pillow + FFmpeg)

### A. Tracking Reale Glifo-per-Glifo (`draw_tracked_text`)
```python
def draw_tracked_text(
    img: Image.Image,
    center: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    tracking: float = 0.0,
    shadow: tuple[int, int, int, int] | None = None,  # (dx, dy, blur, alpha)
) -> None:
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    advances = [tmp.textlength(ch, font=font) for ch in text]
    total_w = sum(advances) + tracking * max(0, len(text) - 1)
    bbox = tmp.textbbox((0, 0), text, font=font)
    text_h = bbox[3] - bbox[1]
    x0 = center[0] - total_w / 2.0
    y0 = center[1] - text_h / 2.0 - bbox[1]

    if shadow:
        dx, dy, blur, alpha = shadow
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        cx = x0
        for ch, adv in zip(text, advances):
            sd.text((cx + dx, y0 + dy), ch, font=font, fill=(10, 8, 6, alpha))
            cx += adv + tracking
        sh = sh.filter(ImageFilter.GaussianBlur(radius=blur))
        img.alpha_composite(sh)

    fg = Image.new("RGBA", img.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    cx = x0
    for ch, adv in zip(text, advances):
        fd.text((cx, y0), ch, font=font, fill=fill)
        cx += adv + tracking
    img.alpha_composite(fg)
```

### B. Bottom Gradient Scrim Cinematografico (Solo Caso C — Zero Bordi)
```python
def apply_bottom_scrim(
    img: Image.Image, y_start: int, max_alpha: int = 92, color: tuple[int, int, int] = (18, 14, 11)
) -> None:
    w, h = img.size
    scrim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = scrim.load()
    span = max(1, h - y_start)
    for y in range(max(0, y_start), h):
        t = (y - y_start) / span
        # Smoothstep morbido: nessun gradino percepibile
        a = int(max_alpha * (t * t * (3.0 - 2.0 * t)))
        for x in range(w):
            px[x, y] = (*color, a)
    img.alpha_composite(scrim)
```

### C. Effetti Luce / Roll-In / Flash Cinematografici (FFmpeg)
- Preferisci `eq=gamma=...:gamma_r=...:contrast=...:saturation=...:eval=frame` (con eventuale micro-lift `brightness` `<= 0.10` sul solo picco d'impatto) per ottenere bagliori caldi e pulsazioni che mantengono neri profondi e tridimensionalità.
- Usa sempre fade-in/out morbidi (`0.40s–0.50s`) sugli overlay RGBA (`fade=t=in:st=0:d=0.45:alpha=1`).

### D. Preset Fast-Forward Fluido (Speed-Ramp) & Sincronia Audio Post-FF
Quando si taglia un tempo morto tra due marker `M_start → M_end` (`dt_src = M_end - M_start`) mantenendo intatta la sincronia musicale dal ballo/azione dopo `M_end`:
- **Curva di velocità dolce (`C²`, `1.0x → ~2.0x → 1.0x`)**: comprimi `dt_src` in `dt_out ≈ dt_src / 1.5` con `t_src(u) = M_start + dt_src*u - (dt_src - dt_out)*sin(2πu)/(2π)` + linear frame blending (ingresso e uscita esattamente a `1.0x`, zero scatti).
- **Sincronia Audio Post-FF**: taglia l'inizio della traccia audio esattamente di `AUDIO_START = (dt_src - dt_out) + eventuale_anticipo_audio` (es. `+0.06s..0.12s` se il video anticipa leggermente l'audio), aggiungi micro `afade=t=in:st=0:d=0.05` anti-click, e trasla tutti gli overlay e fade successivi a `M_end` di `-saved` (`saved = dt_src - dt_out`).
- **Effetto Visivo FF (Opzionale/Brand)**: icona vettoriale pulita `▶▶` in trasparenza (`~62%`) in zona libera sopra le teste che svanisce con **zoom + fade-out** finale, abbinata a un sottile disturbo nastro accelerato modulato da `sin(πu)^1.4` (leggera aberrazione cromatica `±4px`, 2–3 linee di tracking scorrevoli, grana fine).
- **Ritmo numeri & gag brevi**: su reel dinamici mantieni i numeri di lista brevi (`~1,3–1,5s`); per eventuali suffissi/gag (es. `3 → (bis)`) fai entrare il suffisso dopo `~0,45s` a fianco a destra (lontano dalle teste). Quando numero e nome della figura coesistono, **sfasa gli ingressi** (`numero` a `t0` per `~2,4s`, `nome figura` a `t0 + 0,35s` per `~2,85s`, hook iniziale anticipato a `~0,20s` per `~3,2s`) per massima leggibilità.

### E. Preset "Dramatic Drop" (Stacco Musicale con Drop + Slow-Mo B&W / Nastro Rovinato / Lag — Formato Reels)
Effetto speciale ad alto impatto ideale per **Instagram Reels** (punchline comica/epica, colpo di scena o chiusura memorabile con cambio traccia musicale su un drop potente, es. *Believer Drop* / bass drop):
- **Sincronia Audio Millimetrica (`M_drop`)**:
  - Misura via profilo RMS il picco esatto del drop nella traccia sostitutiva (`MP3_DROP_OFFSET`, es. `0.67s` per *Believer Drop*).
  - Avvia lo switch audio esattamente a `AUDIO_SWITCH_SEC = M_drop - MP3_DROP_OFFSET` con crossfade ultra-rapido (`0.08s` fade-out sull'audio originale + `0.04s` fade-in sulla traccia drop), così il colpo del drop esplode **esattamente al millisecondo su `M_drop`**. Prosegui l'audio drop fino a fine coda con `afade=t=out` morbido negli ultimi `0.50s`.
- **Trattamento Video da `M_drop` in poi**:
  - **Slow-Mo + Lag/Stutter**: rallenty `SLOW_FACTOR ≈ 0.50–0.55x` abbinato a **frame-hold** ogni `3–4` frame di output (`~15 fps` su timeline `60 fps`) per un effetto lag/blocco ritmico marcato.
  - **Bianco e Nero Cinematografico ad Alto Contrasto**: conversione in scala di grigi con contrasto spinto (`~1.28x`) + vignettatura radiale morbida (`0.35`) che preserva i neri profondi (mai effetto slavato).
  - **Disturbi Nastro Rovinato / Glitch Modulati**: intensità massima all'impatto del drop (`tail_t < 0.45s`), poi burst periodici (`(frame_idx % 19) < 3`) + base leggera: strappi orizzontali (`np.roll` su `4–12` fasce), split cromatico RGB (`±4..10px`) sui picchi e scanline sottili ogni `4px` (`* 0.88`).
  - **Rimappatura Overlay / CTA Finali**: trasla i timestamp degli overlay successivi a `M_drop` sulla nuova timeline rallentata (`t_out = M_drop + (t_src - M_drop) / SLOW_FACTOR`), assicurando `~2,5–2,7s` di lettura comoda prima della chiusura.

### F. API Rapida Motore Reels & Inspection (`tools/video/reel_kit.py`, `tools/video/video_inspect.py`)
Usa sempre queste firme esatte (senza indovinarle né lanciare `dir()`/`inspect`) per scrivere `render_recipe.py` al primo tentativo:
```powershell
# 0. Ispezione video 1-shot (metadati JSON + audio MP3 + N frame chiave JPG in scratch/)
python tools/video/video_inspect.py --video "<video.mp4>" --out-dir "<scratch>" --frames 3 --contact-sheet --json
```
```python
import sys; sys.path.insert(0, "tools/video")
import reel_kit as rk

# 1a. Preset editoriali broadcast-grade 2x SSAA (consigliati di default)
# Palette pronte: "sunset", "aurora", "horizon", "champagne_warm", "gold_rose", "ocean_mist"
credit = rk.render_editorial_credit(
    kicker="Tratto da", primary="Gio Evan", secondary="Ulay",
    x=64, y=46, kicker_size=26, primary_size=50, secondary_size=56,
    secondary_palette="champagne_warm", canvas_size=(1920, 1080),
)
# Lockup copertina album + autore + titolo (auto-crop 1:1, scrim dinamico, ritorna bbox per safe-zone)
lockup_img, lockup_bbox = rk.render_album_lockup(
    cover_path=cover_jpg, author="Gio Evan", title="Regali fatti a mano", year=2020,
    x=108, y=120, cover_size=138, author_size=30, title_size=58, canvas_size=(1920, 1080),
)
img_2x, cx, cy = rk.render_gradient_text_2x(
    lines=["Scusa se ti vedo", "solo come un amore"],
    center_x=960, center_y=385, palette="sunset",
    base_font_size=112, max_width=1620, line_gap=16, stroke_w=3,
)

# 1b. Layer classici Reels comici/veloci
img = rk.render_text_layer(lines=[("TESTO", r"C:\Windows\Fonts\Rubik-Bold.ttf", 72)], center_x=540, center_y=960, canvas_size=(1080, 1920), line_gaps=None, stroke_w=5)
bub = rk.render_thought_bubble(text="Woh...", box_cx=780, box_cy=260, box_w=260, box_h=120, tail_target=(660, 420), font_size=34, canvas_size=(1080, 1920))

# 1c. Standard Versi di Brani / Lyrics (BoldItalic + bordo sottile nitido + anchor="ls" zero clipping)
lyr = rk.render_lyric_cue_2x(["Come te", "che mi guardi"], anchor_x=1665, anchor_y=265, align="right", max_width=640, base_font_size=88, stroke_w=2.0, scrim_alpha=155, design_w=1920)
sz_lyr = rk.check_boxes_in_safe_zone(1920, 1080, [("Lockup", lockup_bbox), ("V1", lyr["bbox_zoomed"])], profile_name="auto")
overlays = [
    rk.StaticOverlay(start=0.25, end=24.75, image=lockup_img, anim="fade", fade_in=0.75, fade_out=2.10),
    rk.make_lyric_overlay(start=0.55, end=2.15, lyric_spec=lyr, is_last=False),
    rk.MotionOverlay(start=0.8, end=4.2, image_2x=img_2x, center_x=cx, center_y=cy, fade_in=0.5, fade_out=0.5),
]

# 2. Segmenti timeline & audio cached (SHA-256)
segs = [
    rk.TimelineSegment(src_start=0.0, src_end=55.236, speed=1.0),
    rk.TimelineSegment(src_start=55.236, src_end=58.5, speed=0.52, effect="bw_glitch", lag_fps=15.0),
]
time_map, total_dur, align_ok, align_reason = rk.build_time_map(segs)
audio_path, audio_cached = rk.prepare_mixed_audio_cached(src_video, cache_dir, total_dur, drop_mp3=drop_mp3, switch_sec=54.642)

# 3. Render single-pass (preserva audio di default + hard-guard hasAudio + fade + preset EQ)
res = rk.render_video_stream(
    src_video, out_path, overlays, mode="preview",
    video_fade_in=0.30, video_fade_out=0.70,
    audio_preset="acoustic_phone_warm", audio_fade_in=0.08, audio_fade_out=0.70,
    design_size=(1920, 1080),
)
assert res["hasAudio"] is True
sheets = rk.render_qa_contact_sheet([("00:01 Hook", frame_bgr), ...], out_dir=scratch_dir, prefix="qa_sheet", safe_zone="auto")
closeup = rk.save_qa_closeup(frame_bgr, lyr["bbox_zoomed"], f"{scratch_dir}/qa_closeup.jpg")
chk = rk.check_cover_headroom_3x4(image_size=(1080, 1920), text_boxes=[("Titolo", (x0, y0, x1, y1))])
```
> Quando salvi con `vs_save_project_artifacts`, passa sempre `previewHasCustomAudio: true` in `manifest_patch` se l'anteprima usa audio remixato/drop (così Studio ricarica la waveform audio dell'anteprima).
