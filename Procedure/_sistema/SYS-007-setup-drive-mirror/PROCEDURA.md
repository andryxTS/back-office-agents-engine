# ☁️ SETUP GUIDATO GOOGLE DRIVE PMI (`setup-drive-mirror`)

> 📐 **Blueprint**: v2.0 | **Tipo**: Sistema | **ID**: `SYS-007` | **CLI**: [`drive_mirror_setup.py`](../../../tools/drive_mirror_setup.py) · [`drive_mirror.py`](../../../tools/drive_mirror.py)
> 🏛️ **File (`<USER_ROOT>`)**: `config/profilo_azienda.json` (`work_sources[]`, Git-tracked, **zero path Windows**) · `config/local_machine.json` (`drive_mirror.sources`, gitignored).

## 1. 🎯 Trigger & Smistamento Intento
Attiva `SYS-007` per collegare cartelle aziendali tra PC Windows e agente remoto via **Google Drive for Desktop** (`native_drive`), gestire `work_sources[]` o accedere ai documenti da VM Linux remota.
- **PC Windows Locale**: segui **Sez. 3** (Google Drive for Desktop in-place + `drive_mirror_setup.py`).
- **Agente Remoto Linux (VM Effimera)**: salta Sez. 3 e usa **solo Sez. 4** (accesso on-demand via plugin/CLI `gdrive` nativo).

## 2. 📌 Promemoria e Trigger di Procedura (Livello 2)
> **SILENTE** se inattivi; **EVIDENZA ASSOLUTA** (`> [!IMPORTANT]` in cima) se scattano.

| Trigger | Condizione | Azione Operativa Richiesta |
| :--- | :--- | :--- |
| **`TRIG-DM-01`** | **Google Drive for Desktop non rilevato** da `discover` su Windows. | Guidare il cliente all'installazione (login Google standard) e all'aggancio in-place (*"Il mio computer → Aggiungi cartella"*, zero spostamento file) prima di registrare le sorgenti. |
| **`TRIG-DM-02`** | **Path Windows in `profilo_azienda.json`** o `--apply` senza conferma. | Usare solo `drive_mirror_setup.py add-source` dopo conferma esplicita: in `profilo_azienda.json` vanno **solo** `remote_folder_id` portabili; i path Windows restano in `local_machine.json` (gitignored). |
| **`TRIG-DM-03`** | **VM Linux Effimera**: richiesta accesso documenti aziendali. | **Vietati** full-mirror/download massivi: leggere `work_sources[]` dal repo Git e operare **on-demand** sui singoli file via skill/CLI `gdrive` nativa o `drive_mirror.py` (`sources`, `remote-list`, `remote-get`, `remote-put`). |

> [!NOTE]
> **Confine Sicurezza — Vault Credenziali**: il Vault cifrato (`config/secrets.enc`) vive nel **repo Git privato utente** (gestito con `tools/credentials_manager.py` `unlock`/`status`/`set`, con `config/secrets.key` sempre gitignored), **NON** nelle cartelle documenti Google Drive.

## 3. 🧭 Guida Passo-Passo Locale (PC Windows — Standard PMI `native_drive`)

1. **Google Drive for Desktop In-Place**: login Google standard sul PC cliente e aggancio delle cartelle esistenti senza spostarle (**Preferenze → Il mio computer → Aggiungi cartella**, modalità **`native_drive`**).
2. **Ricognizione (`discover`)**:
   ```powershell
   python tools/drive_mirror_setup.py discover --json
   ```
   Presenta le cartelle trovate in **italiano semplice** e chiedi conferma su quali collegare (con etichetta leggibile, es. `"Amministrazione"`, `"Fatture"`).
3. **Registrazione Sorgente (`add-source`)**: recuperato il `remote_folder_id` su Drive (via `gdrive` o URL `.../folders/<ID>`), registra la sorgente:
   ```powershell
   python tools/drive_mirror_setup.py add-source --id <id> --label "<Etichetta>" --local-path "<C:\percorso>" --mode native_drive --remote-folder-id "<ID>" --apply --json
   ```
   Salva solo `work_sources[]` (`remote_folder_id` portabili) in `profilo_azienda.json` (Git-tracked) e il path locale in `local_machine.json` (gitignored). Rimozione sorgente: `python tools/drive_mirror_setup.py remove-source --id <id> --apply --json`.
4. **Verifica & Sync Git**: verifica con `python tools/drive_mirror.py sources --json` e sincronizza il repo utente su Git affinché la VM remota veda subito i `remote_folder_id`.

## 4. 🐧 Accesso Remoto On-Demand (VM Linux Effimera)
In VM Linux effimera l'agente legge i `remote_folder_id` da `work_sources[]` nel repo Git e accede **on-demand** ai singoli file via **plugin/CLI `gdrive` nativo di Antigravity**:
- **Direttamente via skill `gdrive`** usando il `remote_folder_id`; oppure
- **Via one-liner `drive_mirror.py`** (instradamento automatico su CLI `gdrive` nativa):
```bash
python tools/drive_mirror.py sources --json
python tools/drive_mirror.py remote-list --source <id> [--query "<testo>"] --json
python tools/drive_mirror.py remote-get --source <id> --remote-path "<path>" [--out <dest>] --json
python tools/drive_mirror.py remote-put --source <id> --local-file "<file>" [--remote-path "<path>"] --apply --json
```
