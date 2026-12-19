# 🛰️ QUICKBOOT: Controllo Aggiornamenti & Changelog Antigravity (`SYS-009`)

> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Sistema (`SYS-009`, Solo Manutentore)
> 📍 **Percorso**: `Procedure/_sistema/SYS-009-controllo-changelog-antigravity/PROCEDURA.md`
> 🛠️ **Motore CLI condiviso (Source of Truth)**: [`changelog_tracker.py`](../SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py) | **Config**: [`config.json`](../SYS-004-potenziamento-e-manutenzione-log/config.json) | **DB (gitignored)**: `Manutentore/antigravity_changelog.sqlite`

---

## 1. 🎯 Trigger & Smistamento Intento

| Trigger Principali | Comportamento |
| :--- | :--- |
| *"controlla gli aggiornamenti di Antigravity"*, *"controlla il changelog di Antigravity"*, *"novità Antigravity"*, *"update Antigravity"*, *"triggera il tracker del changelog"* | **Solo Manutentore** — esecuzione diretta e immediata tramite i comandi pronti in Sez. 2. |

> **Regola Zero-Esplorazione & 1-Chat**: deroga esplicita alla gerarchia 3 livelli del Manutentore. Esegui tutto **in 1 sola chat** senza creare subagenti L2/L3, **senza** leggere `changelog_tracker.py`, `optimizer_engine.py`, `backoffice_watcher.py` o `elaborazione-inbox-manutentore.md`, e **senza** avviare l'intero ciclo `optimizer_engine.py` (`prepare`/`fetch`/`publish`).

---

## 2. ⚡ Comandi CLI Pronti al Copia-Esecuzione

```powershell
# 1. Pre-check manuale forzato (0 token su releases.json + fetch changelog.md solo per pending)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" probe --force --json

# 2. Esporta solo il Markdown delle release non ancora analizzate
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" export-pending --json

# 3a. Marca una release senza azioni concrete (0 notifiche)
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" mark-analyzed --product "<product>" --version "<version>" --status analyzed_no_action --summary "<breve sintesi tecnica>" --json

# 3b. Crea proposta Corsia Gialla nel Centro Notifiche (SOLO se supera il Gate in Sez. 3)
#     Opzionale: --bundle-id "<id>" per raggruppare più proposte nella stessa run
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" create-proposal --product "<product>" --version "<version>" --category "<game_changer|risk_warning>" --title "<titolo>" --problem "<problema/opportunità concreta>" --fix "<modifica proposta>" --reason "<motivazione approvazione>" --target-files "<path1,path2>" --notify --json

# 4. Verifica finale stato tracker
python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py" status --json
```

*Flag opzionali utili*: `--products "hub,models,cli"` su `probe`, `--versions "hub:x.y.z,models:..."` su `mark-analyzed`, `--no-toast` / `--proposal-md-file "<path>"` su `create-proposal`.

---

## 3. 🔁 Flusso Operativo Deterministico (4 Step)

1. **Probe forzato**: lancia subito `probe --force --json`.
   - Se `ok: false`, riporta l'errore al Manutentore e fermati.
   - Se `pending_count == 0`, lancia `status --json` e chiudi con un riepilogo sintetico (`last_check_at`, `last_content_hash`, ultima release già analizzata).
2. **Export pending**: se `pending_count > 0`, esegui `export-pending --json`.
3. **Analisi col Gate Rigoroso di Azionabilità Concreta** (su ogni release in `releases[]`):
   - **Nuovi Modelli (`product == "models"`) — Notifica Obbligatoria**: qualsiasi nuovo modello o upgrade di famiglia **supera SEMPRE il Gate** e DEVE creare una card Corsia Gialla (`create-proposal --category game_changer --notify`, target `tools/watcher/wakeup_adapter.py,tools/watcher/backoffice_watcher.py,installer/ui/index.html`). **VIETATO** silenziarla con `analyzed_no_action`.
   - **Target reale verificato**: per `hub`/altri prodotti ispeziona *solo* i file reali impattati; notifica solo `game_changer` (rimuove workaround/migliora modulo) o `risk_warning` (breaking change verificato).
   - **Zero spunti generici**: migliorie UI/App interne o plugin di terze parti senza target immediato ➔ `mark-analyzed --status analyzed_no_action` (`0` notifiche). Mai edit diretti sull'Engine né commit/push.
4. **Chiusura & Report**: esegui `status --json` (verifica `pending` assente/`0`) e consegna al Manutentore una tabella tecnica con esito del `probe`, elenco release (`product`, `version`, `date`, sintesi, stato), eventuali `bundle_id`/`proposal_id` e stato finale del DB.

---

## 4. 🔔 Promemoria e Trigger di Procedura (Livello 2)

> [!IMPORTANT]
> Vincoli operativi attivi ad ogni esecuzione manuale di `SYS-009`.

| ID | Condizione | Regola Obbligatoria |
| :--- | :--- | :--- |
| **`TRIG-CHG-01`** | Richiesta utente finale (non Manutentore) | Procedura riservata al **Manutentore**: non esporla né eseguirla per utenti finali. |
| **`TRIG-CHG-02`** | Proposta rilevata dal changelog | **Solo Corsia Gialla** (`create-proposal --notify`). Vietati edit diretti su Engine, commit/push o avvio `optimizer_engine.py prepare/fetch/publish`. |
| **`TRIG-CHG-03`** | Valutazione `target_files` / novità | `product == "models"` **notifica sempre** (`game_changer`); per gli altri prodotti solo file reali ispezionati e `0` notifiche su feature generiche/UI. |
| **`TRIG-CHG-04`** | `ok: false` o `md_error` non vuoto | Riporta l'errore tecnico al Manutentore **senza** marcare le release come `analyzed_no_action`. |
