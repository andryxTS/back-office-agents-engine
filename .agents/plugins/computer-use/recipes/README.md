# Guida Rapida Ricette App (`recipes/`)

Le ricette sono caricate **in modo lazy** solo via `cu_script({ mode: "recipe_help", name })` e segnalate automaticamente in `cu_observe.matched_recipes`.

## Regole File
- **1 programma = 1 file** (regola d'oro per ciclo `BOZZA → VERIFICATA` e auto-match `cu_observe`; unica eccezione i playbook generici di fallback come `gestionali_pmi_italia.md`).
- Colloca tutte le nuove ricette in `recipes/` (Tier 2); evita nuovi file in `recipes/com/`.
- Nome file: `^[a-zA-Z0-9_-]{1,64}\.md$` (es. `danea_easyfatt.md`), mai `readme.md`.
- Dimensione massima consigliata: **`<= 3500 B`** (limite test suite: `<= 3800 B`).
- **Precedenza**: `recipes/com/` (Tier 1) < `recipes/` (Tier 2, Engine) < `<USER_ROOT>/config/computer_use_recipes/` (Tier 3, `user_override`).
- A runtime gli agenti **non** modificano mai `recipes/`: ogni aggiornamento viene scritto in Tier 3 tramite `tools/recipe_tracker.py`.

## Generazione Rapida Bozza (Manutentore)
```powershell
python tools/recipe_tracker.py new-draft nome_app --interface "NO-COM (UIA)" --processes "proc1,proc2" --engine --json
```

## Template `BOZZA` Copia-Incolla
```markdown
<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: NO-COM (UIA)
PROCESSI: proc1, proc2
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta App: Nome Programma

- **Interfaccia**: NO-COM (UIA) | *oppure* `COM (NomeApp.Application)`
- **Nota**: Bozza iniziale — verificare al primo utilizzo reale.

## Flusso Operativo
1. Verifica finestra con `cu_observe` e mappa i controlli con `cu_inspect(mode:"snapshot", interactive_only:true)`.
2. Annotare qui `AutomationId`, shortcut tastiera affidabili, dialoghi `#32770` o membri `com_inspect` verificati.
3. Applica **Safe Drafts by Default**: fermati prima di invii, conferme irreversibili o eliminazioni.
```
