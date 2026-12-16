# 🎹 SKILL: MIDI Editing, Montaggio Musicale & Verifica Audio (Universale)

> 📍 **Spoke Engine**: `Skills/SKILL_MIDI_COWORKING.md` | **Motore CLI/Lib**: [`tools/midi_studio_tool.py`](../tools/midi_studio_tool.py)  
> 🎯 **Ambito**: analisi, taglio, innesto/variazioni, trasposizione, pulizia e controllo qualità di **qualsiasi file `.mid`** (qualsiasi strumento, DAW, PPQ, BPM o tempo map multipla, con pedale CC64 o sustain incorporato nelle durate), senza necessità di DAW esterne.

---

## 1. ⚡ Quick Reference CLI (`tools/midi_studio_tool.py`)

```powershell
# 1) Ispezione completa + mappa armonica (bassi/melodia) + finestra temporale
python tools/midi_studio_tool.py inspect --file "<brano.mid>" --chords --from 100 --to 155

# 2) Audit integrità SMF (0 note appese, tempo map reale, sustain CC64 vs baked, picchi 127)
python tools/midi_studio_tool.py audit --file "<brano_montato.mid>" --json

# 3) Anteprima audio WAV per verifica uditiva diretta via read_file multimodale
python tools/midi_studio_tool.py render-preview --file "<brano_montato.mid>" --from 105 --to 125 --out "<scratch>/j1.wav"
```

> **Libreria Python importabile**: script di montaggio ad-hoc (in `scratch/`) o procedure utente (`PROC-xxx`) possono importare direttamente `parse_midi`, `build_tempo_map`, `tick_to_sec`, `sec_to_tick`, `extract_notes_and_cc`, `write_midi_format1`, `render_piano_wav`, `audit_midi`, `note_name`, `fmt_time` da `tools.midi_studio_tool`.

---

## 2. 🎼 Principio Cardine: Zero Copia-Incolla Cieco & Tempo Map Dinamica

Un taglio/innesto MIDI musicale **non è mai** un copia-incolla di byte al secondo esatto:

1. **Mai assumere 120 BPM fissi**:
   - Leggi **sempre** la tempo map completa (`0x51`) tramite `build_tempo_map()` e converti sempre `tick <-> sec` con `tick_to_sec()` / `sec_to_tick()`.
   - Se un file ha cambi di tempo multipli o un BPM diverso (es. 84 BPM, 96 BPM, rubato registrato a 120 BPM), preserva l'intera tempo map nel file risultante.
2. **Allineamento tra due file diversi (PPQ & BPM)**:
   - Se `ppq_src != ppq_dst`, riscala i tick della sorgente con `tick * (ppq_dst / ppq_src)` prima dello shift.
   - Confronta sempre la **pulsazione reale** (durata media in secondi di una misura/accordo) tra file principale e innesto: se differiscono in modo udibile (>8–10%), valuta con l'utente un leggero time-stretch coerente o mantieni il respiro naturale se già compatibile.
3. **Analisi Musicale Preventiva**:
   - Identifica tonalità, progressione armonica (bassi), melodia, registro d'ottava e stile di pedale (`cc64` vs `baked`).

---

## 3. ✂️ Protocollo delle Giunzioni Musicali

1. **Taglio sul battere armonico/ritmico**:
   - Non tagliare al secondo arrotondato: individua l'attacco esatto del nuovo accordo/basso.
   - **Preserva sempre le anacrusi (levari)** del brano originale (es. *Mi–Fa–Sol* prima della caduta sul nuovo accordo), scartando l'eventuale rincorsa iniziale del file di variazione.
   - **Misure ponte**: se la variazione e il brano principale condividono una misura di raccordo (es. tonica che diventa dominante del nuovo centro tonale), allinea i due battere della misura ponte e salda la prima metà della variazione con la seconda metà del brano principale, verificando continuità di arpeggio e *voice leading* (discesa/salita d'ottava).
2. **Gestione del pedale alle giunzioni (CC64 vs Sustain Baked)**:
   - **Sustain CC64 reale**: inserisci un rilascio (`CC64 = 0`) appena prima del nuovo accordo (`-5..15ms`) o sincopato (`+25..40ms` dopo il nuovo basso) per evitare impastamenti armonici.
   - **Sustain "baked" (0 eventi CC64, durate lunghe)**:
     - Chiudi pulitamente le note dell'accordo precedente al cambio d'accordo (`-5ms` sul battere o `+25..40ms` in pedale sincopato).
     - Se una nota della prima metà viene ribattuta subito nella seconda metà, chiudi la precedente `~15ms` prima del nuovo `Note On`.
     - **DIVIETO di trimming globale**: non accorciare mai le sovrapposizioni sulla stessa altezza nelle sezioni intatte fuori dalle giunzioni (preserva al 100% il legato originale).
3. **Pulizia Anomalie Comuni**:
   - **Note "appese" (*stuck/zombie notes*)**: note che restano attive per decine di secondi attraverso cambi d'accordo dissonanti → chiudile al cambio d'accordo/pedale corretto.
   - **Strascichi armonici (bleed)**: singole note dell'accordo precedente rimaste giù che sporcano il nuovo accordo → chiudile al cambio d'accordo.
   - **Picchi di dinamica (`velocity == 127`)**: se isolati su accompagnamento o dovuti a sensore tastiera, riportali in linea con la dinamica delle note vicine (per utenti con procedura dedicata, es. `PROC-007`, segnalalo/applicala).
   - **Lavora sempre su oggetti Nota accoppiati (`Note On` + `Note Off`)**: evita Note-Off orfani e note mai chiuse.

---

## 4. 🎧 Verifica Obbligatoria in 2 Fasi (Tecnica + Uditiva)

Prima di consegnare qualsiasi file MIDI modificato:

1. **Fase 1 — Audit Tecnico SMF**:
   - Esegui `python tools/midi_studio_tool.py audit --file "<output.mid>" --json`.
   - Verifica `valid_smf: true`, `hanging_notes: {}`, durata attesa e assenza di picchi anomali indesiderati.
2. **Fase 2 — Ascolto Diretto Multimodale (OBBLIGATORIO su ogni giunzione)**:
   - Genera uno o più `.wav` di anteprima in `<appDataDir>/brain/<conversation-id>/scratch/` con `render-preview` attorno a ogni punto di taglio/innesto (±5–10 secondi).
   - **Ascolta davvero ogni `.wav` con `read_file` multimodale** per verificare a orecchio: fluidità ritmica, assenza di scalini di tempo, pulizia del pedale, equilibrio dinamico e coerenza melodica.

---

## 5. 📦 Consegna Non Distruttiva & Tono Utente

- **Mai sovrascrivere i file originali** (salva sempre un nuovo file, es. `<nome> - con variazione.mid`, nella stessa cartella dell'originale salvo diversa richiesta).
- Consegna il file chiamando **`bo_file_card`** con il percorso assoluto locale.
- Spiega le modifiche in **linguaggio musicale chiaro** (battute, accordi, melodia, ottave, pedale, dinamica, minutaggi `mm:ss.d`), senza gergo informatico superfluo.
