# Antigravity Keep-Alive — Profilo Windows

Client leggero e silenzioso (senza finestre console visibili) che mantiene attiva la uVM remota di **Antigravity Back-Office** durante tutta la giornata lavorativa e garantisce **+6 ore di autonomia** dopo la chiusura di Antigravity Desktop.

---

## Componenti

- [`../agy_keepalive.py`](../agy_keepalive.py): motore cross-platform (su Windows usa `pywinpty` / ConPTY invisibile, log rotanti 1 MB × 3, stato giornaliero atomico, flag `--fast` per shutdown rapido ~12s e `--force` / `enabled`).
- [`antigravity_keepalive.ahk`](./antigravity_keepalive.ahk): demone tray AutoHotkey v2 con difesa a 4 livelli:
  - **Hot-reload config (`~/.gemini/keepalive_config.json`)**: legge dinamicamente `enabled` e gli intervalli senza riavvio; se `enabled: false` non invia ping e non ritarda lo spegnimento;
  - **At Logon (+30s)**: esegue `start_day` all'avvio di Windows;
  - **Cadenza adattiva pomeridiana**: check ogni 60s con intervalli progressivi — **180 min** prima delle 14:00, **90 min** tra le 14:00 e le 16:59, **60 min** dalle 17:00 in poi (e `start_day` automatico al cambio data);
  - **Intercettazione spegnimento Windows (`WM_QUERYENDSESSION` + `ShutdownBlockReasonCreate`)**: prima di spegnere/riavviare Windows (con priorità `0x3FF`), se l'ultimo ping risale a più di `eod_min_gap_minutes` (25m), trattiene brevemente lo spegnimento (~12s) con messaggio chiaro su schermo per inviare `eod --fast`, poi libera il blocco lasciando completare automaticamente lo spegnimento;
  - **Blocco schermo & Risveglio (`WTS_SESSION_LOCK/UNLOCK`, `WM_POWERBROADCAST`) + chiusura `Antigravity.exe`**: su `Win+L` / blocco schermo invia `eod` silenzioso (con debounce 25m); al risveglio da sospensione/sblocco recupera automaticamente `start_day`/`ping`;
  - **Tray Menu in Italiano**: `Controlla adesso`, `Avvia giornata (start_day)`, `Chiudi turno (+6h eod)`, `Pausa / Riprendi`, `Apri log`, `Esci`.
- [`install_windows.ps1`](./install_windows.ps1): installer automatizzato per PC clienti PMI.

---

## Installazione Rapida (Nuovo PC Cliente)

Apri PowerShell nella cartella della suite ed esegui:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\keepalive_client\windows\install_windows.ps1 -Project "Back-Office Remoto"
```

### Parametri opzionali dell'installer

| Parametro | Default | Descrizione |
| :--- | :--- | :--- |
| `-Project` | `"Back-Office Remoto"` | Nome del progetto remoto Antigravity del cliente. |
| `-AgyBin` | `"agy"` | Comando o percorso completo di `agy` se non è nel `PATH`. |
| `-SkipTask` | `$false` | Salta la registrazione in Task Scheduler / Startup. |
| `-ForceConfig` | `$false` | Sovrascrive `~/.gemini/keepalive_config.json` se già presente. |

### Primo Login Una-Tantum

Al termine dell'installazione, autentica **una volta sola** l'account Google sul PC:

```powershell
agy login
```

Oppure testa direttamente il progetto remoto:

```powershell
agy --remote-agent --project "Back-Office Remoto"
```

---

## Configurazione per Cliente

Il file di configurazione viene salvato in:

```text
%USERPROFILE%\.gemini\keepalive_config.json
```

Esempio:

```json
{
  "enabled": true,
  "project": "Back-Office Remoto",
  "model": "gemini-4-hydrogen-low",
  "agy_bin": "agy",
  "wait_seconds": 25,
  "start_day_wait_seconds": 45,
  "exit_wait_seconds": 6,
  "fast_wait_seconds": 12,
  "fast_exit_wait_seconds": 2,
  "coverage_hours": 6,
  "adaptive_schedule": true,
  "morning_interval_minutes": 180,
  "afternoon_interval_minutes": 90,
  "evening_interval_minutes": 60,
  "eod_min_gap_minutes": 25,
  "log_file": "~/.gemini/logs/agy_keepalive.log"
}
```

Lo stato giornaliero (incluso l'UUID della conversazione del giorno) è salvato automaticamente in `%USERPROFILE%\.gemini\keepalive_state.json`.

---

## Comandi Manuali

```powershell
# Simulazione sicura (non invoca agy)
python tools\keepalive_client\agy_keepalive.py ping --dry-run

# Avvio giornata manuale
python tools\keepalive_client\agy_keepalive.py start_day

# Ping immediato
python tools\keepalive_client\agy_keepalive.py ping

# Chiusura giornata (+6h autonomia)
python tools\keepalive_client\agy_keepalive.py eod
```

---

## Codici di Uscita e Risoluzione Problemi

| Exit Code | Significato | Azione richiesta |
| :---: | :--- | :--- |
| **`0`** | Operazione completata con successo | Nessuna. |
| **`2`** | Dipendenza Python `pywinpty` mancante | Esegui `python -m pip install --upgrade pywinpty`. |
| **`10`** | **Auth Error** (sessione `agy` scaduta o non autenticata) | Apri PowerShell, esegui `agy login`, poi clicca **Controlla adesso** dall'icona nella tray. |
| **`1`** | Errore generico o comando `agy` non trovato | Apri il log da Tray Menu -> **Apri log** (`~/.gemini/logs/agy_keepalive.log`). |

---

## Disinstallazione

1. Fai clic destro sull'icona **Antigravity Back-Office Keep-Alive** nella barra di sistema e scegli **Esci**.
2. Rimuovi l'attività pianificata (se registrata):
   ```powershell
   Unregister-ScheduledTask -TaskName "AntigravityKeepAlive" -Confirm:$false
   ```
3. Se era stato usato il fallback in Avvio Automatico, elimina `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AntigravityKeepAlive.lnk`.
4. (Opzionale) Elimina `%USERPROFILE%\.gemini\keepalive_config.json` e `%USERPROFILE%\.gemini\keepalive_state.json`.
