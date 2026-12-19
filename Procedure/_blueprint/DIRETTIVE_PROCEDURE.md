# 📐 DIRETTIVE CANONICHE DELLE PROCEDURE (BLUEPRINT STANDARD v2.0)

> 📍 **Percorso**: `Procedure/_blueprint/DIRETTIVE_PROCEDURE.md` | **Versione**: `v2.0` (`2026-11-16` — Dual-Repo Fratelli + Fallback `./utente/`)  
> 🏛️ **Riferimenti**: [`blueprint_manifest.json`](blueprint_manifest.json) | Esempio vivo: [`esempio-riferimento/PROCEDURA.md`](esempio-riferimento/PROCEDURA.md) | Resolver canonico: `tools/workspace_paths.py`

---

## 1. 🧭 Principio Architetturale: Dual-Repo Fratelli + Fallback `./utente/`

Dalla versione **v2.0**, l'Engine e l'Ambiente Utente sono nettamente disaccoppiati secondo il modello **Dual-Repo Fratelli** sotto una cartella padre comune (es. `D:\Documenti\Sviluppo\back-office\` su Windows, `/home/antigravity/<owner>/` in VM Linux remota), con **fallback locale `./utente/`** per retrocompatibilità totale:

```text
back-office/                                  # Cartella padre unica (Windows o VM Linux)
├── back-office-agents-suite/                 # REPO 1: ENGINE (Git Tracked)
│   ├── AGENTS.md
│   ├── tools/workspace_paths.py              # Resolver canonico ENGINE_ROOT & USER_ROOT
│   ├── Procedure/_sistema/                   # SYS-xxx-<slug>
│   ├── Procedure/_blueprint/                 # Contratto v2.0 + esempio-riferimento/
│   └── utente/                               # Fallback locale legacy (solo se manca Repo 2)
│
└── back-office-utente-<nome>/                # REPO 2: UTENTE (es. back-office-utente-sergon/, Git proprio)
    ├── .backoffice-user.json                 # Marker opzionale di riconoscimento
    ├── AGENTS.md                             # Caricato automaticamente da Antigravity in <user_rules>
    ├── config/                               # profilo_azienda.json, PROFILO_AZIENDA.md, MEMO.md
    ├── data/                                 # archivio_backoffice.sqlite, nas_search_index.sqlite
    ├── manutentore/                          # SEGNALAZIONI_PENDENTI.json, NOTE_MANUTENTORE.md, CASO-*
    ├── backups/                              # Snapshot pre-update creati da SYS-005
    └── procedure/                            # INDICE_UTENTE.md + PROC-xxx-<slug>/
```

| Livello | Directory | Prefisso ID | Git Tracking | Ruolo |
| :--- | :--- | :--- | :--- | :--- |
| **Sistema (ENGINE)** | `Procedure/_sistema/` | `SYS-xxx-<slug>` | ✅ Repo Engine | Procedure universali della suite (`SYS-000`, `SYS-002`, `SYS-004`, `SYS-005`). |
| **Blueprint (ENGINE)** | `Procedure/_blueprint/` | `_blueprint` | ✅ Repo Engine | Schema macchina, direttive canoniche ed esempio completo per nuove procedure e audit `SYS-005`. |
| **Utente (CLIENTE)** | `back-office-utente-<nome>/procedure/` *(oppure fallback `utente/procedure/`)* | `PROC-xxx-<slug>` | 🔒 Repo Utente dedicato *(o `.gitignore` in fallback)* | Procedure di business specifiche dell'azienda/professionista (`PROC-001`, `PROC-003`, ecc.). |

### Risoluzione Canonica dei Percorsi (`tools/workspace_paths.py`)
- **`get_engine_root() -> Path`**: rispetta `BACKOFFICE_ENGINE_DIR` se impostata ed esistente, altrimenti restituisce la root del repository Engine.
- **`get_user_root(engine_root=None) -> Path`** (ordine di precedenza):
  1. Variabile d'ambiente `BACKOFFICE_USER_DIR` (se impostata ed esistente);
  2. Cartella sorella `back-office-utente*` o repository fratello contenente `.backoffice-user.json`;
  3. Fallback `engine_root / "utente"`.
- **Helper dedicati**: `is_external_user_repo()`, `get_user_config_dir()`, `get_user_procedure_dir()`, `get_user_manutentore_dir()`, `get_user_data_dir()`, `get_user_backups_dir()`, `get_profilo_azienda_json()`, `get_profilo_azienda_md()`, `get_memo_md()`.

---

## 2. 📂 Anatomia Obbligatoria di una Procedura (`v2.0`)

Ogni cartella `procedure/PROC-xxx-<slug>/` nel repo utente (o nel fallback `utente/procedure/PROC-xxx-<slug>/`) e ogni `SYS-xxx-<slug>/` deve contenere:

```text
PROC-xxx-<slug>/
├── PROCEDURA.md                     # Quickboot ultra-compatto (< 6 KB)
├── sotto-procedure/                 # Guide specialistiche lette on-demand (scrittura/regole estese)
│   └── <flusso-avanzato>.md
├── <config_dominio>.json            # Regole variabili, soglie, mappature esterne al codice
├── <motore_deterministico>.py       # Engine CLI end-to-end (con --json, UTF-8 e resolver ENGINE_ROOT)
└── test_procedura.py                # Suite unittest autonoma della procedura
```

### Requisiti di `PROCEDURA.md` (Quickboot)
1. **Intestazione Canonica**:
   - Deve contenere il badge esatto: `> 📐 **Blueprint Standard**: v2.0`
   - Deve indicare il percorso reale nel repo utente (es. `procedure/PROC-xxx-<slug>/PROCEDURA.md` o `back-office-utente-<nome>/procedure/PROC-xxx-<slug>/PROCEDURA.md`, oppure `utente/procedure/PROC-xxx-<slug>/PROCEDURA.md` in modalità fallback) e **mai** vecchi path legacy `Procedure/<slug>/`.
2. **Dimensione Compatta**: $\le 6144$ byte (6 KB) affinché l'agente lo legga in 1 chiamata `read_file` senza troncamenti o spreco di token.
3. **Sezioni Canoniche Obbligatorie**:
   - **Sezione `Trigger & Smistamento Intento`**: frasi naturali che attivano la procedura e smistamento tra flusso rapido (`Quickboot`) e flusso avanzato (`sotto-procedure/`).
   - **Sezione `Promemoria e Trigger di Procedura (Livello 2)`**: tabella condizioni critiche con regola SILENTE / EVIDENZA ASSOLUTA (`> [!IMPORTANT]`).
   - **Sezione `Comandi`**: comandi CLI one-liner esatti, pronti al copia-esecuzione.

### Requisiti del Motore Python (`*.py`) & Pattern Canonico Resolver `ENGINE_ROOT`
1. **Encoding Windows Sicuro**: impostare sempre `sys.stdout.reconfigure(encoding="utf-8")` (e `stderr`) all'avvio.
2. **Interfaccia `--json`**: ogni motore deve esporre il flag `--json` tramite `argparse` per garantire testabilità ed interoperabilità cross-modulo.
3. **Esternalizzazione Dati**: regole, orari, tariffe o parametri cliente devono risiedere in file `.json` dedicati (mai hardcodati dentro la logica `.py`), caricati con gestione errori chiara.
4. **Risoluzione Dinamica `ENGINE_ROOT` e `tools.workspace_paths`**: poiché una `PROC-xxx` può risiedere nel secondo repo fratello `back-office-utente-<nome>/procedure/PROC-xxx/` (al di fuori dell'albero di `back-office-agents-suite/`), lo script **non deve mai assumere** percorsi relativi fissi `../../tools/` né hardcodare `utente/`. Deve risolvere `ENGINE_ROOT` dinamicamente e importare `tools.workspace_paths`:

```python
import os
import sys
from pathlib import Path

def resolve_engine_root(start_file: Path = Path(__file__)) -> Path:
    """Risolve ENGINE_ROOT (back-office-agents-suite) sia da Dual-Repo Fratelli sia da fallback ./utente/."""
    env_engine = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_engine:
        candidate = Path(env_engine).expanduser().resolve()
        if (candidate / "tools" / "workspace_paths.py").is_file():
            return candidate

    resolved = start_file.resolve()
    # 1. Risali nei parents (funziona dentro Engine, _sistema/, _blueprint/ o fallback ./utente/)
    for parent in resolved.parents:
        if (parent / "tools" / "workspace_paths.py").is_file():
            return parent

    # 2. Cerca nelle cartelle sorelle (Dual-Repo Fratelli: back-office-utente-<nome>/ -> back-office-agents-suite/)
    for parent in resolved.parents:
        preferred = parent / "back-office-agents-suite"
        if (preferred / "tools" / "workspace_paths.py").is_file():
            return preferred
        if parent.is_dir():
            for sibling in sorted(parent.iterdir()):
                if sibling.is_dir() and (sibling / "tools" / "workspace_paths.py").is_file():
                    return sibling

    raise RuntimeError("Impossibile individuare ENGINE_ROOT con tools/workspace_paths.py")

ENGINE_ROOT = resolve_engine_root()
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools.workspace_paths import get_user_root, get_user_config_dir, get_user_data_dir
```

5. **Concorrenza I/O**: fonti indipendenti (es. API + calendario + file locali) devono essere interrogate in parallelo tramite `concurrent.futures.ThreadPoolExecutor`.
6. **Output Standard a 2 Sezioni (Zero-Junk)**:
   - *Sezione 1*: Sintesi esecutiva / output immediato pronto per l'utente.
   - *Sezione 2*: Diagnostica tecnica / dettagli operativi.
7. **Automazioni Web su `ChromeBackOffice` (`:9223`) — Obbligo Timer `idle-stop`**:
   - Per ogni `PROC-xxx` / tool background stateless o read-only che usa `ChromeBackOffice :9223`, integrare **sempre nel codice** `chrome_backoffice.cancel_idle_timer(port=port, remove_task=False)` prima del lavoro CDP e `chrome_backoffice.py hide [--if-offscreen] --idle-stop 10 --armed-by <PROC-xxx>` nel `finally` (mai in `login`/`show`).
   - Per portali con bozze/HITL (2FA/SPID/CIE o conferme umane pendenti), **non** armare il timer prima dell'approvazione: usare `show` (disarma automaticamente) e armare `idle-stop --minutes 10` solo a flusso completamente chiuso (v. `Skills/SKILL_INSTALLAZIONE_BACKOFFICE.md` Sez. 13.4).
8. **Principio "Zero-Forgetfulness" (Azioni Deterministiche & Post-Hook di Scrittura)**:
   - Ogni procedura che prevede mutazioni (creazioni, spostamenti, aggiornamenti, cancellazioni) con possibili effetti collaterali su regole di dominio, soglie o promemoria Livello 2 **non** deve affidare i controlli post-azione a raccomandazioni testuali per l'agente né a chiamate CLI/API grezze.
   - Tutte le scritture vanno incapsulate in uno script deterministico dedicato della procedura, dotato di: **(a)** modalità anteprima/verifica predefinita (`--dry-run` finché manca `--confirm`), **(b)** esecuzione atomica su conferma umana esplicita (`--confirm`), e **(c)** **post-hook deterministico obbligatorio** che rivaluta automaticamente i trigger/promemoria su tutte le entità o date impattate (sia origine sia destinazione) emettendo gli eventuali box `> [!IMPORTANT]` direttamente in `stdout` e nel JSON.

### Requisiti della Suite di Collaudo (`test_procedura.py`)
- Utilizzare `unittest` della standard library.
- Non alterare file live durante i test (usare `tempfile.mkdtemp()` o fixture dedicate).
- Verificare: exit code `0`, flag `--json`, coerenza delle 2 sezioni, risoluzione Dual-Repo/fallback e principali casi limite del dominio.

### ✅ Checklist Obbligatoria di Chiusura (Nuova Procedura / Modifica Strutturale)
Prima di dichiarare conclusa la creazione o la modifica strutturale di una `PROC-xxx`, l'agente DEVE completare tutti e 3 i punti:
1. **Doppia registrazione obbligatoria**: censire la procedura sia in `<USER_ROOT>/AGENTS.md` sia in `<USER_ROOT>/procedure/INDICE_UTENTE.md`.
2. **Cartella `sotto-procedure/` tracciata in Git**: includere almeno una guida `.md` oppure un file vuoto `.gitkeep` (Git non traccia cartelle vuote).
3. **Gate finale deterministico (`SYS-005 audit`)**: eseguire `python "Procedure/_sistema/SYS-005-aggiornamento-suite/suite_updater.py" audit --json` e verificare `total_auto_fixable == 0` (e, per nuove procedure standard, `compliant == true` sulla procedura creata) prima di chiudere il task.

---

## 3. 🛡️ Regole di Audit & Allineamento Automatico (`SYS-005`)

Quando il manutentore esegue **`SYS-005`** (`suite_updater.py update`), il sistema individua il `USER_ROOT` attivo tramite `tools/workspace_paths.py` (`back-office-utente-<nome>/` oppure fallback `utente/`) e confronta ogni `<USER_ROOT>/procedure/PROC-*` contro [`blueprint_manifest.json`](blueprint_manifest.json):
1. Verifica presenza file/cartelle obbligatorie (`PROCEDURA.md`, `sotto-procedure/`, `.json`, `.py`, `test_procedura.py`).
2. Controlla badge `> 📐 **Blueprint Standard**: v2.0`, dimensione $\le 6144$ byte, presenza sezioni `Trigger`, `Promemoria`, `Comandi`, ed assenza di riferimenti legacy (`Procedure/<slug>` invece del percorso nel repo utente / `utente/procedure/PROC-xxx-<slug>`).
3. Verifica che gli script `.py` espongano `--json` e configurino UTF-8 su `stdout`.
4. Controlla la registrazione in `<USER_ROOT>/AGENTS.md` (in Dual-Repo caricato automaticamente da Antigravity in `<user_rules>`; in fallback `./utente/AGENTS.md` incluso via `@[...]`) e `<USER_ROOT>/procedure/INDICE_UTENTE.md`.
5. In caso di disallineamenti non distruttivi (es. badge mancante, percorsi legacy nei comandi/intestazioni, cartella `sotto-procedure/` mancante, righe mancanti in indice), `SYS-005` crea automaticamente un **backup completo** in `<USER_ROOT>/backups/suite_update_YYYYMMDD_HHMMSS/` prima di allineare i file.
6. Eventuali gap strutturali complessi (es. motore Python privo di `--json` o `test_procedura.py` assente) vengono segnalati con chiarezza nel report come *azione manuale guidata* verso questo Blueprint.
