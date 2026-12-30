# 🛠️ SOTTO-PROCEDURA: Modifica Profilo (`set`), Setup Telegram, Validazioni Matematiche e Integrazioni (`SYS-000`)

> 📍 **Percorso**: `Procedure/_sistema/SYS-000-quickboot-azienda/sotto-procedure/modifica-profilo-e-validazioni.md` | **Quickboot**: [`../PROCEDURA.md`](../PROCEDURA.md)

---

## 1. ✏️ Comandi di Scrittura (`set`), Setup Telegram e Rigenerazione Markdown

> [!WARNING]
> Prima di sovrascrivere un IBAN principale o una Partita IVA già validati in precedenza, applicare obbligatoriamente **`TRIG-BOOT-04`** (mostrare vecchio vs nuovo valore e attendere conferma esplicita dell'utente).

```powershell
# 1. AGGIORNAMENTO ATOMICO CAMPO (dot.path: valida IBAN/P.IVA/CF, crea .bak, scrive .tmp -> os.replace e rigenera PROFILO_AZIENDA.md)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field anagrafica.iban_principale --value "IT60X0542811101000000123456"
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field anagrafica.partita_iva --value "02468135799"
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field anagrafica.codice_fiscale --value "RSSMRA80A01H501U"
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field canali_comunicazione.pec.indirizzo --value "amm@pec.termoidraulicarossi.it"
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field fonti_dati_percorsi.rubrica.percorso_file_vcf_o_csv --value "D:\Archivio\Rubrica_PMI.vcf"
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field fonti_dati_percorsi.nas_archivio.percorso_radice --value "Z:\Condivisa_Azienda"

# 2. CONFIGURAZIONE E REGISTRAZIONE CASSETTO TELEGRAM IN SYS-000
python tools/telegram_inbox.py set-token "<TOKEN_BOTFATHER>"
python tools/telegram_inbox.py verify-bot --register-profile

# 3. RIGENERAZIONE MANUALE FORZATA DI PROFILO_AZIENDA.md
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py regenerate-md

# 4. OVERRIDE OPZIONALE USER_ROOT (Dual-Repo Fratelli / directory isolata; alternativo a BACKOFFICE_USER_DIR)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py status --user-root "..\back-office-utente-demo"

# 5. SMARTPHONE ANDROID (opzionale, assente di default — gestito automaticamente da tools/android_bridge.py)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set-android-device --brand samsung --model SM-A256B --transport wireless --connection-mode hotspot_tcpip --last-endpoint 10.166.217.192:5555 --json
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py remove-android-device --json
```

---

## 1.B 📧 Gestione Caselle Email/PEC Multi-Account (Principio KISS — Zero Segreti)

> [!IMPORTANT]
> **Regola Aurea — Separazione Metadati vs Segreti**:
> - In `<USER_ROOT>/config/profilo_azienda.json` (`canali_comunicazione.email_accounts`) si salvano **ESCLUSIVAMENTE metadati non sensibili** (alias, indirizzo email, host/porte IMAP/SMTP, SSL, cartelle, tipo `standard`/`pec`, trasporto `auto`/`direct`/`worker`).
> - **Password (`EMAIL_PASS_<ALIAS>`) e credenziali del Cloudflare Worker Mail Bridge (`MAIL_BRIDGE_URL`, `MAIL_BRIDGE_TOKEN`)** vanno salvate **ESCLUSIVAMENTE nel Credentials Vault cifrato (`secrets.enc`)** tramite `tools/credentials_manager.py` — **MAI** nel profilo aziendale né in file tracciati da Git.

```powershell
# 1. ELENCA LE CASELLE EMAIL/PEC REGISTRATE NEL PROFILO
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py list-email-accounts
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py list-email-accounts --json

# 2. AGGIUNGI O AGGIORNA (UPSERT PER ALIAS) UNA CASELLA EMAIL ORDINARIA O PEC
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py add-email-account `
  --alias "info_azienda" `
  --email "info@azienda.it" `
  --imap-host "mail.azienda.it" --imap-port 993 --imap-ssl true `
  --smtp-host "mail.azienda.it" --smtp-port 465 --smtp-ssl true `
  --tipo standard --provider netsons --display-name "Azienda S.r.l." --default

# Esempio casella PEC (con auto-routing transport: auto|direct|worker)
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py add-email-account `
  --alias "aruba_pec" `
  --email "amministrazione@pec.azienda.it" `
  --imap-host "imaps.pec.aruba.it" --imap-port 993 --imap-ssl true `
  --smtp-host "smtps.pec.aruba.it" --smtp-port 465 --smtp-ssl true `
  --tipo pec --provider aruba_pec --transport auto

# 3. RIMUOVI UNA CASELLA PER ALIAS
python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py remove-email-account --alias "vecchia_casella"

# 4. SALVA LA PASSWORD (E I TOKEN WORKER PER REMOTO) NEL VAULT CIFRATO (MAI NEL PROFILO!)
python tools/credentials_manager.py set --section env --name EMAIL_PASS_INFO_AZIENDA --value "<password>" --sync-cache
python tools/credentials_manager.py set --section env --name MAIL_BRIDGE_URL --value "https://mail-bridge-<slug>.<subdominio>.workers.dev" --sync-cache
python tools/credentials_manager.py set --section env --name MAIL_BRIDGE_TOKEN --value "<secret>" --sync-cache
python tools/credentials_manager.py sync-up
```

---

## 2. 🛡️ Regole di Validazione Matematica & Blocco Salvavita Anti-Svuotamento

1. **Validazione IBAN Italiano**:
   - Lunghezza esatta di **27 caratteri**;
   - Verifica carattere di controllo **CIN** secondo la tabella ufficiale dei pesi ABI (posizioni pari e dispari su ABI + CAB + Conto);
   - Calcolo **Modulo 97 (ISO 7064)** sull'intero codice normalizzato; rifiuto categorico di `set` se matematicamente corrotto.
2. **Validazione Partita IVA**:
   - **11 cifre numeriche** + verifica dell'11ª cifra di controllo tramite algoritmo di Luhn ministeriale (somma cifre dispari + doppio cifre pari).
3. **Validazione Codice Fiscale**:
   - **16 caratteri alfanumerici** (persone fisiche) con verifica del carattere di controllo CIN Agenzia delle Entrate, oppure **11 cifre numeriche** (enti e persone giuridiche).
4. **Blocco Salvavita Anti-Svuotamento**:
   - Creazione automatica di `<USER_ROOT>/config/profilo_azienda.json.bak` prima di ogni scrittura (con `<USER_ROOT>` risolto da `tools/workspace_paths.py`: repo fratello `back-office-utente-<nome>/`, `BACKOFFICE_USER_DIR`, `--user-root` o fallback `./utente/`);
   - Abort immediato con eccezione se il payload è vuoto o privo delle sezioni obbligatorie (`config_schema.json` Draft 7);
   - Scrittura transazionale su file `.tmp` seguita da sostituzione atomica `os.replace` (zero corruzione su crash o blackout).

---

## 3. 🔗 Integrazioni con i Moduli dell'Arsenale & Regola Aurea Note Vocali `.ogg`

- **`tools/fatturapa_engine.py`**: legge `anagrafica` per verificare se la fattura appartiene all'azienda corrente (`cessionario` vs `cedente prestatore`).
- **`tools/pec_engine.py`**: legge `canali_comunicazione.pec` per selezionare l'account PEC predefinito o la cartella locale dei file `.eml`.
- **`tools/sepa_validators.py`**: legge `anagrafica.iban_principale` e `anagrafica.ragione_sociale` per popolare il nodo `<Dbtr>` (Ordinante) nelle distinte XML `pain.001.001.03`.
- **`PROC-003` (`gestione-insoluti-e-fornitori`)**: incrocia scadenze e pagamenti verificando l'IBAN aziendale e le coordinate bancarie dei fornitori.
- **`tools/telegram_inbox.py`**: gestisce `fonti_dati_percorsi.telegram_cassetto` e `TELEGRAM_BOT_TOKEN`, scaricando e raggruppando in `Inbox_Telegram/` i pacchetti cantiere (testi, foto e note vocali).
- **`Manutentore/` & `<USER_ROOT>/manutentore/`**: monitora la percentuale di completamento onboarding per il dimensionamento di quote e ore risparmiate nell'assistenza periodica (risolto via `tools/workspace_paths.py`: repo fratello `back-office-utente-<nome>/` o fallback `./utente/`).

> [!IMPORTANT]
> **Regola Aurea Note Vocali Telegram (`voice_*.ogg`) — Multimodalità Nativa**:
> I file vocali `voice_*.ogg` scaricati in `Inbox_Telegram/` devono essere elaborati e trascritti **tassativamente** tramite il tool nativo di lettura multimodale (`read_file` / `view_file`). È **vietato** installare o invocare librerie/script terzi di Speech-to-Text (`Whisper`, `speech_recognition`, `ffmpeg` o script Python esterni).

---

## 4. 📲 Onboarding Telegram (`telegram_users.json`), Notifiche (`notifiche/`) & Bacheca Agenti (`BackOffice_Bacheca`)

1. **Whitelist/Blacklist Utenti Telegram (`<USER_ROOT>/config/telegram_users.json`)**:
   - Raccogliere i nominativi autorizzati (`nome`, `cognome`, `numero`, `id` vuoto iniziale) e scegliere `strict_mode` (`true` = scarto silenzioso non autorizzati; `false` = verifica interattiva con auto-bind o ban):
     ```powershell
     python3 tools/telegram_users_manager.py init
     python3 tools/telegram_users_manager.py add-user --nome "<Nome>" --cognome "<Cognome>" --numero "<+39...>"
     python3 tools/telegram_users_manager.py set-strict --enabled false
     ```
   - Per raccogliere `user_id`, `chat_id` e `username` durante l'onboarding in `strict_mode: true`, usare la modalità diagnostica:
     ```powershell
     python3 tools/telegram_bridge.py wait --diagnostic
     ```
2. **Verifica File Notifiche (`<USER_ROOT>/notifiche/`)**:
   - Accertarsi che esistano `<USER_ROOT>/notifiche/notifica_bacheca_agente_locale.md` e `<USER_ROOT>/notifiche/notifica_bacheca_agente_remoto.md` (entrambi inizializzati vuoti a `0` byte).
3. **Cartella Google Drive & Init Bacheca Agenti (`BackOffice_Bacheca`)**:
   - Salvare nome/ID della cartella Drive condivisa nel profilo `SYS-000` e inizializzare la bacheca:
     ```powershell
     python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field storage_e_percorsi.bacheca_agenti.drive_folder_name --value "BackOffice_Bacheca"
     python Procedure/_sistema/SYS-000-quickboot-azienda/quickboot_manager.py set --field storage_e_percorsi.bacheca_agenti.drive_folder_id --value "<DRIVE_FOLDER_ID>"
     python3 tools/bacheca_manager.py init
     ```
