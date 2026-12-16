# 🎧 SKILL: Audio Editing, Montaggio Musicale WAV & Verifica Uditiva (Universale)

> 📍 **Spoke Engine**: `Skills/SKILL_AUDIO_COWORKING.md` | **Motore CLI/Lib**: [`tools/audio_studio_tool.py`](../tools/audio_studio_tool.py)  
> 🎯 **Ambito**: analisi armonica, sostituzione spezzoni/variazioni, tagli e giunzioni musicali invisibili su **qualsiasi file `.wav`** (pianoforte, strumenti acustici, basi musicali), senza DAW esterne e con verifica uditiva diretta via `read_file` multimodale.

---

## 1. ⚡ Quick Reference CLI (`tools/audio_studio_tool.py`)

```powershell
# 1) Ispezione formato, sample rate, durata, RMS e picco
python tools/audio_studio_tool.py inspect --file "<brano.wav>" --json

# 2) Allineamento armonico Chroma 12-bin + matching attacchi (IN o OUT)
python tools/audio_studio_tool.py align --base "<A.wav>" --donor "<B.wav>" --base-range "1:44-1:54" --donor-range "1:47-1:57" --json

# 3) Montaggio musicale pre-attacco equal-power + clip di verifica WAV (16s)
python tools/audio_studio_tool.py splice --base "<A.wav>" --donor "<B.wav>" --in-base "1:51.07" --in-donor "1:53.99" --out-base "2:25.36" --out-donor "2:37.46" --out "<output.wav>" --verify-dir "<scratch>" --json

# 4) Estrazione anteprima WAV mirata per ascolto read_file
python tools/audio_studio_tool.py preview --file "<output.wav>" --from "1:43" --to "1:59" --out "<scratch>/check.wav"
```

> **Libreria Python importabile**: script in `scratch/` o procedure utente (`PROC-xxx`) possono importare direttamente `inspect_audio`, `align_zone`, `refine_lag_and_attack`, `equal_power_splice`, `splice_audio`, `extract_preview`, `parse_time`, `fmt_time` da `tools.audio_studio_tool`.

---

## 2. 🎼 Principio Cardine: Ritaglio Musicale Armonico (Mai Taglio Cieco al Minutaggio)

Un montaggio audio musicale **non è mai** un taglio ai secondi approssimativi indicati dall'utente:

1. **Allineamento armonico reale (`dt = tB - tA`)**:
   - Calcola sempre la matrice di similarità **Chroma 12-bin** (`align`) nelle finestre di ingresso (IN) e uscita (OUT) per scoprire il vero offset temporale in cui i due brani suonano gli stessi accordi.
   - Se i minutaggi indicativi dell'utente hanno un offset diverso dal `dt` reale, **segui sempre il giro armonico reale** (evita di saltare o ripetere battute).
2. **Coerenza dinamica & rallentando**:
   - Confronta sempre il livello RMS locale di base e innesto (`delta_rms_db`): se al primo punto di ricongiungimento armonico l'innesto sta ancora eseguendo un *piano* o un *rallentando* (`|delta_rms_db| > 2.5 dB`), **lascia completare il fraseggio** e sposta la giunzione OUT al primo battere in cui sia l'armonia sia la dinamica coincidono.

---

## 3. ✂️ Protocollo delle Giunzioni Audio Invisibili

1. **Rifinitura sub-millisecondo**:
   - Usa sempre `refine_lag_and_attack()` (attivo di default in `splice`) per allineare l'inviluppo bandpass (150–3000 Hz) e la fase del transiente al campione esatto.
2. **Crossfade Equal-Power Pre-Attacco (Zero Flam / Zero Click)**:
   - Applica un crossfade equal-power (`cos`/`sin`) di **`30–60 ms`** (default `40 ms`) che **termina `5–10 ms` PRIMA dell'attacco** della nota/accordo (`--pre-ms 8`).
   - In questo modo l'attacco del martelletto/strumento arriva al 100% dalla traccia entrante (B in ingresso, A in uscita), eliminando doppi attacchi (*flam*), sdoppiamenti di fase e click.
3. **Integrità del formato**:
   - Verifica identità di sample rate e canali prima di montare; preserva il formato/bit-depth originale (es. 48 kHz stereo `PCM_16`) e controlla assenza di clipping (`peak < 0.99`).

---

## 4. 🎧 Verifica Obbligatoria in 2 Fasi (Tecnica + Uditiva)

Prima di consegnare qualsiasi file WAV montato:

1. **Fase 1 — Audit Tecnico**:
   - Controlla nel JSON di `splice`: `clipping: false`, `peak_dbfs`, `duration_fmt`, `samplerate` e `subtype` identici all'originale.
2. **Fase 2 — Ascolto Diretto Multimodale (OBBLIGATORIO su ogni giunzione)**:
   - Usa `--verify-dir "<appDataDir>/brain/<conversation-id>/scratch"` per generare `verify_in.wav` e `verify_out.wav` (±8s attorno a ciascuna giunzione).
   - **Ascolta davvero entrambi i WAV con `read_file` multimodale** per verificare a orecchio: continuità del tempo/pulsazione, assenza di doppi attacchi, pulizia armonica, continuità di volume e coda di riverbero. Se percepisci anche un minimo difetto, sposta la giunzione sul battere candidato successivo e riascolta.
   - Rimuovi i clip temporanei da `scratch/` dopo la verifica.

---

## 5. 📦 Consegna Non Distruttiva & Tono Utente

- **Mai sovrascrivere i file originali** (`splice_audio` blocca automaticamente qualsiasi sovrascrittura): salva sempre un nuovo file nella stessa cartella (es. `<nome> - con variazione.wav`).
- Consegna il file chiamando **`bo_file_card`** con il percorso assoluto locale.
- Spiega le giunzioni in **linguaggio musicale chiaro** (accordi, fraseggio, rallentando, dinamica, minutaggi `mm:ss`), senza gergo tecnico/informatico.
