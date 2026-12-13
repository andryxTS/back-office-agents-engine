# SKILL: Kross Booking (PMS / Affitti Brevi — Consultazione READ-ONLY)

Integrazione opzionale e **100% in sola lettura** con **Kross Booking** (PMS / Channel Manager extralberghiero). Sincronizza prenotazioni, unità/appartamenti, ospiti, addebiti/pagamenti, checklist e contratti in un archivio locale veloce (`<USER_ROOT>/data/kross_booking.sqlite` con indice FTS5) per incrociarli con Email/PEC, WhatsApp, FatturaPA, preventivi e rendiconti proprietari — **zero export manuali** e **zero impatto** sugli utenti che non usano Kross Booking.

> ⚡ **Quick Reference CLI (esegui dalla root Engine `back-office-agents-suite/`)**
> ```powershell
> # 1. Stato configurazione, ultima sincronizzazione e conteggi archivio
> python tools/kross_booking_tool.py status
>
> # 2. Primo setup credenziali nel Vault cifrato (o attivazione sync periodico Watcher)
> python tools/kross_booking_tool.py auth-setup --provider api_v5 --hotel-id "<ID>" --username "<USER>" --password "<PASS>" --verify-login --enable
> python tools/kross_booking_tool.py auth-setup --otp "<CODICE_2FA>" --id-otp "<ID_OTP>" --verify-login
> python tools/kross_booking_tool.py auth-setup --watcher-sync-minutes 30
>
> # 3. Sincronizzazione manuale (incrementale o completa; --provider mock per collaudi offline)
> python tools/kross_booking_tool.py sync --mode incremental
> python tools/kross_booking_tool.py sync --mode full --days-back 60 --days-forward 180
>
> # 4. Consultazione rapida quotidiana (aggiungi --json per output strutturato compatto)
> python tools/kross_booking_tool.py arrivals --date today --days 2
> python tools/kross_booking_tool.py departures --date today --days 2
> python tools/kross_booking_tool.py reservations --from 2026-12-01 --to 2026-12-31 --channel Booking
> python tools/kross_booking_tool.py property-summary --month 2026-12
> python tools/kross_booking_tool.py charges --unpaid-only
> python tools/kross_booking_tool.py search --query "Weber"
>
> # 5. Esportazione prospetti per coworking nella Finestra di anteprima
> python tools/kross_booking_tool.py export-view --type property-summary --month 2026-12 --format xlsx
> python tools/kross_booking_tool.py export-view --format sqlite
> ```

---

## 1. Architettura, Sicurezza & Vincoli

1. **100% READ-ONLY (Kross Booking resta master in scrittura)**:
   - Il connettore non espone **alcun metodo di modifica, cancellazione o inserimento** su Kross Booking (whitelist rigida di soli endpoint di lettura in `ApiV5ReadOnlyProvider`).
   - Se l'utente chiede di modificare prezzi, calendario o prenotazioni su Kross Booking, spiega chiaramente che per sicurezza la gestione è in sola lettura e le modifiche vanno fatte direttamente sul gestionale.
2. **Provider intercambiabili (`<USER_ROOT>/config/kross_booking.json`)**:
   - **`api_v5`** *(primario)*: client Python leggero verso `https://apiapp.krossbooking.com/v5` con `device_id` stabile e rinnovo automatico token su `401`.
   - **`cdp_fallback`** *(secondario / report extra)*: usa `ChromeBackOffice :9223` (Regola 14 + `REM-003`, `show` solo per accesso iniziale Tier 0, poi `hidden` + `idle-stop` 10m) e importa automaticamente eventuali CSV/JSON esportati in `<USER_ROOT>/runtime/kross_exports/`.
   - **`mock`**: dataset sintetico realistico per collaudi automatici offline.
3. **Credenziali & Immutabilità Engine**:
   - `KROSS_HOTEL_ID`, `KROSS_USERNAME`, `KROSS_PASSWORD`, `KROSS_AUTH_TOKEN`, `KROSS_DEVICE_ID` vivono **esclusivamente** nel Vault cifrato `<USER_ROOT>/config/secrets.enc` (via `credentials_manager.py`). Mai salvare credenziali o DB in `<ENGINE_ROOT>`.
4. **Sync Periodico 0-Token nel Watcher (Opt-in)**:
   - Spento di default (`watcher_sync_minutes: 0`). Quando impostato (es. `30`), `backoffice_watcher.py` esegue `sync --mode incremental` in background senza consumare token LLM.

---

## 2. Flussi Operativi "Collante" con le Altre Skill

1. **Arrivi, Partenze & Pulizie del Giorno**:
   - Lancia `arrivals --date today --days 2` e `departures --date today --days 2`.
   - Evidenzia cambi rapidi (stessa unità con partenza e arrivo lo stesso giorno), saldi aperti e checklist pulizie pendenti.
   - Incrocia con le chat/vocali della squadra pulizie tramite [`SKILL_WHATSAPP_COWORKING.md`](./SKILL_WHATSAPP_COWORKING.md) per segnalare ritardi, richieste culla o check-in anticipati.
2. **Rendiconto Mensile Proprietari**:
   - Lancia `property-summary --month YYYY-MM` e `charges --from ... --to ...`.
   - Incrocia eventuali fatture fornitori/manutenzioni (`SKILL_TOOLS_CONTABILITA_UTILITY.md` / FatturaPA).
   - Esporta il prospetto con `export-view --type property-summary --month YYYY-MM --format xlsx` e aprilo nella Finestra di anteprima per revisione congiunta.
   - Prepara la bozza email al proprietario in Safe Drafts (`SKILL_EMAIL_COWORKING.md`, mai invio automatico).
3. **Verifica Disponibilità per Preventivi su Misura**:
   - Prima di preparare una proposta (`SKILL_PREVENTIVI_COWORKING.md`), controlla `reservations --from <arrivo> --to <partenza> --property "<unità>"` per verificare che l'appartamento sia libero.
4. **Controllo Incassi, Imposta di Soggiorno & Contratti**:
   - Usa `charges --unpaid-only` per individuare caparre o saldi mancanti e `arrivals` per controllare contratti di locazione non ancora firmati.

---

## 3. Tono & Regole Zero-Tech per l'Utilizzatore

Quando parli con l'utente in chat o nei riepiloghi:
- Usa sempre linguaggio da ufficio: **"gestionale prenotazioni"** o **"Kross Booking"**, **"archivio aggiornato"**, **"prospetto Excel"**.
- **Mai nominare** termini tecnici: `SQLite`, `FTS5`, `API`, `v5`, `JSON`, `CDP`, `Playwright`, `Vault`, `token`, `Watcher`, `:9223`, `:3016`, `sidecar`, `CLI`, `provider`.

---

## 4. Gestione Errori & Verifica 2FA

- **Richiesta codice 2FA (`needs_2fa: true` o `needs_auth: true`)**:
  1. Avvisa l'utente in modo semplice: *"Kross Booking richiede un codice di sicurezza temporaneo inviato via email o WhatsApp per rinnovare l'accesso in lettura. Appena lo ricevi, scrivimelo qui."*
  2. Alla risposta, esegui `python tools/kross_booking_tool.py auth-setup --otp "<codice>" --id-otp "<id_otp>" --verify-login` e poi rilancia `sync`.
- **Fallback browser (`cdp_fallback`) con `needs_login: true`**:
  1. Esegui `python tools/kross_booking_tool.py auth-setup --provider cdp_fallback --login-browser`.
  2. Fermati e chiedi all'utente di completare l'accesso nella finestra aperta, poi rilancia `sync`.
