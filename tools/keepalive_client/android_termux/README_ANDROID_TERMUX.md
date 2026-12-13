# Antigravity Keep-Alive — Profilo Android Termux

Permette di avviare e mantenere viva la sessione remota **Antigravity Back-Office** direttamente da smartphone Android usando **solo Termux** (senza MacroDroid o automazioni complesse). Su Android/Linux il client Python usa esclusivamente la libreria standard (`pty`, `select`, `subprocess`): **zero dipendenze pip esterne**.

---

## 1. Prerequisiti su Android

1. Installa **Termux** (consigliato da GitHub Releases ufficiali o F-Droid).
2. *(Opzionale ma consigliato per notifiche e wake-lock)* Installa **Termux:API** e, dentro Termux:
   ```bash
   pkg update && pkg upgrade -y
   pkg install -y python git termux-api
   ```
3. *(Opzionale per pulsanti 1-tap sulla Home)* Installa **Termux:Widget**.

---

## 2. Installazione `agy` CLI e Primo Login

1. Installa la CLI `agy` nell'ambiente Termux secondo le istruzioni della tua distribuzione Antigravity e verifica che sia nel `PATH`:
   ```bash
   which agy
   ```
2. Esegui il **primo login una-tantum**:
   ```bash
   agy login
   ```
3. Crea la configurazione `~/.gemini/keepalive_config.json` (personalizzando il nome del progetto se necessario):
   ```bash
   mkdir -p ~/.gemini/logs
   cat <<'EOF' > ~/.gemini/keepalive_config.json
   {
     "project": "Back-Office Remoto",
     "agy_bin": "agy",
     "wait_seconds": 25,
     "exit_wait_seconds": 6,
     "coverage_hours": 6,
     "log_file": "~/.gemini/logs/agy_keepalive.log"
   }
   EOF
   ```

---

## 3. Configurazione degli Script

1. Rendi eseguibili gli script:
   ```bash
   chmod +x ~/back-office-agents-suite/tools/keepalive_client/agy_keepalive.py
   chmod +x ~/back-office-agents-suite/tools/keepalive_client/android_termux/avvia_assistente.sh
   chmod +x ~/back-office-agents-suite/tools/keepalive_client/android_termux/controlla_assistente.sh
   ```
2. Esegui uno smoke test a vuoto (`--dry-run`):
   ```bash
   python3 ~/back-office-agents-suite/tools/keepalive_client/agy_keepalive.py ping --dry-run
   ```

---

## 4. Utilizzo Rapido

### A. Da Terminale Termux

```bash
# Avvio giornata (verifica anche il listener Telegram)
~/back-office-agents-suite/tools/keepalive_client/android_termux/avvia_assistente.sh

# Ping manuale (+6h di autonomia)
~/back-office-agents-suite/tools/keepalive_client/android_termux/controlla_assistente.sh ping

# Chiusura turno / fine giornata (+6h di autonomia)
~/back-office-agents-suite/tools/keepalive_client/android_termux/controlla_assistente.sh eod
```

### B. Pulsanti 1-Tap sulla Home con Termux:Widget (Opzionale)

Collega gli script nella cartella `~/.shortcuts/`:

```bash
mkdir -p ~/.shortcuts
ln -sf ~/back-office-agents-suite/tools/keepalive_client/android_termux/avvia_assistente.sh ~/.shortcuts/avvia_assistente.sh
ln -sf ~/back-office-agents-suite/tools/keepalive_client/android_termux/controlla_assistente.sh ~/.shortcuts/controlla_assistente.sh
```

Aggiungi poi il widget **Termux:Widget** alla schermata Home di Android.

### C. Ping Automatico Ogni 3 Ore con `termux-job-scheduler` (Opzionale)

Con `termux-api` installato puoi schedulare il ping automatico senza tenere aperto il terminale:

```bash
termux-job-scheduler \
  --script ~/back-office-agents-suite/tools/keepalive_client/android_termux/controlla_assistente.sh \
  --period-ms 10800000 \
  --network any \
  --persisted true
```

Per disattivare lo scheduler in futuro:

```bash
termux-job-scheduler --cancel-all
```

---

## 5. Log e Risoluzione Problemi

- **Log rotante**: `~/.gemini/logs/agy_keepalive.log`
- **Stato giornaliero**: `~/.gemini/keepalive_state.json`
- **Notifica "Login Richiesto" (Exit Code `10`)**: la sessione `agy` è scaduta. Apri Termux, esegui `agy login` e rilancia `./controlla_assistente.sh`.
- Se sposti la cartella della suite altrove, imposta `export AGY_KEEPALIVE_PY="/percorso/agy_keepalive.py"`.
