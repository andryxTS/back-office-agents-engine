# SKILL: Archivio Studio, Pazienti & Agenda — MioDottore (Opt-in)

Modulo opzionale e **agnostico** per gestire in locale agenda appuntamenti, anagrafica pazienti, schede cliniche, allegati e prestazioni in `<USER_ROOT>/data/studio_agenda.sqlite` (con ricerca istantanea FTS5) e collegarsi a **MioDottore** (`pro.miodottore.it`) o ad altri gestionali tramite adapter pluggabili (`miodottore`, `import_files`, `local_only`, `mock`).

Quando l'utilizzatore chiede aiuto con **"Il mio dottore" / "MioDottore"**, gestione agenda studio/pazienti, backup/migrazione dei dati da un gestionale medico o trasferimento delle visite su Google Calendar, **informalo subito che il modulo Studio & Agenda è già predisposto e attivabile** e guidalo passo-passo in linguaggio semplice.

> ⚡ **Quick Reference CLI (esegui dalla root Engine `back-office-agents-suite/`)**
> ```powershell
> # 1. Stato configurazione, conteggi archivio e copertura Google Calendar
> python tools/studio_agenda_tool.py status
>
> # 2. Attivazione con MioDottore + creazione file mapping utente + apertura browser per login/2FA
> python tools/studio_agenda_tool.py setup --adapter miodottore --enable --init-adapter-override --login-browser
>
> # 3. Analisi in sola lettura degli endpoint live dopo il login (salva probe_report.json nel repo utente)
> python tools/studio_agenda_tool.py adapter-probe --adapter miodottore --wait-ms 6000
>
> # 4. Sincronizzazione in sola lettura dal portale oppure importazione di export CSV/XLSX/ICS/ZIP
> python tools/studio_agenda_tool.py sync --mode full
> python tools/studio_agenda_tool.py import --path "<percorso_file_o_cartella>" --adapter miodottore --copy-attachments
>
> # 5. Consultazione quotidiana (aggiungi --json per output compatto)
> python tools/studio_agenda_tool.py appointments --date today --days 7
> python tools/studio_agenda_tool.py patients --query "Rossi"
> python tools/studio_agenda_tool.py clinical --patient "Rossi"
> python tools/studio_agenda_tool.py search --query "controllo"
>
> # 6. Ponte Google Calendar (SEMPRE anteprima prima, poi --apply SOLO dopo conferma utente - Regola 8)
> python tools/studio_agenda_tool.py sync-gcal --future-only
> python tools/studio_agenda_tool.py sync-gcal --future-only --apply
>
> # 7. Esportazione soli recapiti nella Rubrica Suite (zero dati clinici)
> python tools/studio_agenda_tool.py sync-rubrica
> python tools/studio_agenda_tool.py sync-rubrica --apply
>
> # 8. Verifica integrità backup + passaggio definitivo a gestione locale nella Suite
> python tools/studio_agenda_tool.py verify-backup
> python tools/studio_agenda_tool.py switch-local
>
> # 9. Esportazione prospetti per la Finestra di anteprima
> python tools/studio_agenda_tool.py export-view --type appointments --format xlsx
> python tools/studio_agenda_tool.py export-view --format sqlite
>
> # 10. Gestione quotidiana in modalità locale (post-migrazione)
> python tools/studio_agenda_tool.py add-patient --name "Mario Rossi" --phone "+393331112233" --email "mario@esempio.it"
> python tools/studio_agenda_tool.py add-appointment --patient "Mario Rossi" --start "2026-12-20T10:00:00" --service "Controllo"
> ```

---

## 1. Protocollo di Calibrazione Live sul PC Cliente (Zero Modifiche all'Engine)

L'agente sul PC dell'utilizzatore **non deve mai modificare file in `<ENGINE_ROOT>`** (Regola 15). Tutto ciò che serve per adattarsi al piano MioDottore reale del cliente vive in **`<USER_ROOT>/config/studio_agenda_adapters/miodottore.json`**:

1. **Accesso iniziale (Tier 0)**: lancia `setup --adapter miodottore --enable --init-adapter-override --login-browser`. Fermati e chiedi all'utilizzatore di completare l'accesso (email, password ed eventuale codice 2FA) nella finestra aperta.
2. **Scoperta live read-only**: una volta dentro, esegui `adapter-probe --adapter miodottore --wait-ms 6000` (mentre l'utente naviga sull'agenda o sui pazienti). Il comando salva `probe_report.json` in `<USER_ROOT>/runtime/studio_agenda_exports/`.
3. **Calibrazione nel repo utente**: leggi `probe_report.json` e aggiorna `<USER_ROOT>/config/studio_agenda_adapters/miodottore.json`:
   - `capture_paths`: eventuali percorsi di sola lettura da visitare automaticamente (es. agenda/pazienti).
   - `json_capture_rules`: lista di regole `{ "url_contains", "entity", "items_path", "field_map" }` per estrarre esattamente pazienti, appuntamenti, schede cliniche e fatture.
   - `csv_column_aliases`: eventuali nomi colonna specifici dei file CSV/XLSX esportati dal piano del cliente.
4. **Backup & Verifica**: lancia `sync --mode full` (e/o `import --path ... --copy-attachments` su eventuali export scaricati dal portale), poi `verify-backup` e `export-view --type appointments --format xlsx` per il controllo visivo nella Finestra di anteprima.
5. **Passaggio su Google Calendar & modalità locale**:
   - Lancia `sync-gcal --future-only` (anteprima a 0 scritture), mostra il riepilogo all'utilizzatore e chiedi conferma esplicita (Regola 8) prima di eseguire `--apply`.
   - Quando l'utilizzatore lascia MioDottore, esegui `switch-local`: l'archivio storico rimane 100% vivo, ricercabile e aggiornabile nella Suite insieme a Google Calendar.

---

## 2. Regole di Sicurezza & Privacy

1. **100% READ-ONLY sul portale esterno**: lo script browser non modifica, non crea e non cancella mai nulla su MioDottore.
2. **Nessuna diagnosi o nota clinica su Google Calendar**: su Google Calendar vengono trasferiti solo titolo leggibile (`"Nome Cognome — Tipo visita"`), orario, sede ed eventuali note logistiche; le schede cliniche (`clinical_records`) restano esclusivamente nell'archivio locale sul PC.
3. **Conferma obbligatoria prima di scrivere su Google Calendar (Regola 8)**: esegui sempre prima `sync-gcal` senza `--apply`, mostra l'anteprima e applica solo dopo conferma. Gli inviti email automatici ai pazienti sono sempre disattivati (`sendUpdates="none"`).
4. **Dati locali fuori da Git**: database, export e allegati vivono in `<USER_ROOT>/data/` e `<USER_ROOT>/runtime/` (gitignored).

---

## 3. Tono & Regole Zero-Tech per l'Utilizzatore

Quando parli con l'utilizzatore in chat o nei riepiloghi:
- Usa linguaggio semplice da studio: **"archivio studio"**, **"agenda"**, **"scheda paziente"**, **"copia di sicurezza"**, **"MioDottore"**, **"Google Calendar"**.
- **Mai nominare** termini tecnici: `SQLite`, `FTS5`, `CDP`, `Playwright`, `XHR`, `JSON`, `adapter`, `probe`, `:9223`, `:3016`, `sidecar`, `CLI`, `SHA-256`, `override`.
