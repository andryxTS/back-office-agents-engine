# 📘 Standard Architetturale delle Procedure (`Procedure/README.md`)

> 📍 **Percorso**: `Procedure/README.md` | **Indice Sistema**: [`Procedure/INDICE.md`](INDICE.md) | **Blueprint Canonico**: [`_blueprint/DIRETTIVE_PROCEDURE.md`](_blueprint/DIRETTIVE_PROCEDURE.md) | **Governance**: [`../AGENTS.md`](../AGENTS.md)

---

## 1. 🏛️ Architettura Dual-Repo Fratelli + Fallback `./utente/` (`Blueprint v2.0`)

Il sistema separa fisicamente l'**Engine** (aggiornabile via `git pull`) dai dati e dalle automazioni personalizzate dell'utilizzatore secondo il modello **Dual-Repo Fratelli** sotto una cartella padre unica (es. `D:\Documenti\Sviluppo\back-office\` su Windows, `/home/antigravity/<owner>/` in VM Linux remota), con **fallback locale `./utente/`** per retrocompatibilità totale:

1. **Repo 1 — ENGINE (`back-office-agents-suite/`)**:
   - **`Procedure/_sistema/SYS-xxx-<slug>/`**: procedure universali della suite (`SYS-000` quickboot, `SYS-002` sync regole, `SYS-004` log analyzer, `SYS-005` aggiornamento suite).
   - **`Procedure/_blueprint/`**: contratto canonico ([`blueprint_manifest.json`](_blueprint/blueprint_manifest.json) v2.0), [`DIRETTIVE_PROCEDURE.md`](_blueprint/DIRETTIVE_PROCEDURE.md) ed [`esempio-riferimento/`](_blueprint/esempio-riferimento/PROCEDURA.md).
   - **`tools/workspace_paths.py`**: resolver canonico cross-repo per `ENGINE_ROOT` e `USER_ROOT`.
2. **Repo 2 — UTENTE (`back-office-utente-<nome>/`, es. `back-office-utente-sergon/`)**:
   - Repository Git indipendente dedicato al cliente: contiene `AGENTS.md` (caricato automaticamente da Antigravity in `<user_rules>`), `config/`, `data/`, `manutentore/`, `backups/`, `procedure/` (`INDICE_UTENTE.md` + `PROC-xxx-<slug>/`) e il marker opzionale `.backoffice-user.json`.
3. **Fallback Locale Legacy (`back-office-agents-suite/utente/`, ignorato in `.gitignore`)**:
   - Utilizzato automaticamente quando non è impostata `BACKOFFICE_USER_DIR` e non esiste alcun repo fratello `back-office-utente*` (o con `.backoffice-user.json`).

### Risoluzione Canonica dei Percorsi (`tools/workspace_paths.py`)
- **`get_engine_root() -> Path`**: rispetta `BACKOFFICE_ENGINE_DIR` se impostata ed esistente, altrimenti individua la root dell'Engine.
- **`get_user_root(engine_root=None) -> Path`**:
  1. Variabile d'ambiente `BACKOFFICE_USER_DIR`;
  2. Repo fratello `back-office-utente*` oppure cartella sorella contenente `.backoffice-user.json`;
  3. Fallback `engine_root / "utente"`.
- **Helper esposti**: `is_external_user_repo()`, `get_user_config_dir()`, `get_user_procedure_dir()`, `get_user_manutentore_dir()`, `get_user_data_dir()`, `get_user_backups_dir()`, `get_profilo_azienda_json()`, `get_profilo_azienda_md()`, `get_memo_md()`.
- **Motori `PROC-xxx` disaccoppiati**: risolvono dinamicamente `ENGINE_ROOT` (via `BACKOFFICE_ENGINE_DIR`, `parents`, o cartelle sorelle `back-office-agents-suite/`) prima di importare `tools.workspace_paths` (vedi pattern canonico in [`_blueprint/DIRETTIVE_PROCEDURE.md`](_blueprint/DIRETTIVE_PROCEDURE.md)).

### Anatomia Interna di Ogni Procedura
- **`<dir>/PROCEDURA.md` (Quickboot <= 6 KB)**: contiene badge `> 📐 **Blueprint Standard**: v2.0`, smistamento rapido dell'intento e comandi one-liner diretti per i flussi standard.
- **`<dir>/sotto-procedure/*.md` (Guide On-Demand)**: guide specialistiche (es. mutazioni/scrittura `mutate` o regole di dominio estese) lette con `read_file` *esclusivamente* quando il ramo operativo scelto lo richiede.
- **Motori Python/CLI End-to-End & `.json` Fault-Tolerant**: risoluzione dinamica `ENGINE_ROOT`, raccolta fonti in parallelo (`ThreadPoolExecutor`), `sys.stdout.reconfigure(encoding="utf-8")`, flag `--json`, e configurazione/regole in file `.json` esterni.
- **Moduli Engine Condivisi (`tools/`) & Vision (`computer-use`)**: le procedure possono delegare l'osservazione schermo al canale MCP primario `computer-use` (`cu_observe` con `include_suite_context: true` per `:3016`, `exclude_harness: true` e `cu_screenshot(scope: "monitors" | "virtual_desktop")`) oppure, come fallback CLI Python, a [`tools/os_vision.py`](../tools/os_vision.py) (**Tier 1** Sidecar `:3016` ➔ **Tier 2** Win32 Z-order / COM Explorer+Office / UIA Browser URL+Tab + risoluzione path Explorer/`:3016`/`es.exe`/FTS5 ➔ **Tier 3** Piano C screenshot PNG multi-monitor zero-dipendenze stdlib).

---

## 2. ⚡ Protocollo di Attivazione Obbligatorio (in 3 Punti)

1. **Lettura Quickboot**: chiamare subito `read_file` sull'intero `PROCEDURA.md` della procedura attivata (**1 sola chiamata**, senza `StartLine`/`EndLine`). Ha valore di istruzione di sistema.
2. **Smistamento**:
   - *Flusso standard (Quickboot)*: eseguire subito il comando one-liner indicato.
   - *Flusso scrittura/avanzato*: leggere *on-demand* con `read_file` la sotto-procedura indicata in `sotto-procedure/*.md` ed eseguirla.
3. **Esecuzione Diretta**: lanciare i comandi esattamente come scritti (**vietato usare `--help`, esplorare il codice sorgente `.py` o fare chiamate esplorative intermedie**). In *Modalità Utilizzatore* esegue direttamente l'agente principale (o un singolo subagente rapido `flash`/`inherit`); in *Modalità Manutentore* si opera con la gerarchia a 3 livelli (`L1` ➔ `L2` ➔ `L3`).

---

## 3. 🔄 Struttura File, Naming & Ciclo di Vita

```text
back-office/                                # Cartella padre unica (Windows o VM Linux)
├── back-office-agents-suite/               # ENGINE (Git Tracked)
│   ├── tools/workspace_paths.py            # Resolver ENGINE_ROOT / USER_ROOT
│   ├── Procedure/
│   │   ├── README.md                       # Standard architetturale
│   │   ├── INDICE.md                       # Indice procedure di sistema (SYS-xxx) + _blueprint/
│   │   ├── _blueprint/                     # Traccia canonica v2.0 + esempio-riferimento/
│   │   └── _sistema/                       # SYS-000, SYS-002, SYS-004, SYS-005
│   └── utente/                             # Fallback locale legacy (solo se manca Repo Utente)
│
└── back-office-utente-<nome>/              # AMBIENTE CLIENTE (Repo Git dedicato)
    ├── .backoffice-user.json               # Marker opzionale di rilevamento repo utente
    ├── AGENTS.md                           # Profilo & procedure utente (auto-caricato in <user_rules>)
    ├── config/                             # profilo_azienda.json, PROFILO_AZIENDA.md, MEMO.md
    ├── data/                               # archivio_backoffice.sqlite, nas_search_index.sqlite
    ├── manutentore/                        # SEGNALAZIONI_PENDENTI.json, NOTE_MANUTENTORE.md, CASO-*
    ├── backups/                            # Snapshot pre-update creati da SYS-005
    └── procedure/                          # INDICE_UTENTE.md + PROC-xxx-<slug>/
        └── PROC-xxx-<kebab-case-nome>/
            ├── PROCEDURA.md                # Badge v2.0 + Quickboot <= 6 KB
            ├── sotto-procedure/            # Guide specialistiche on-demand
            ├── <config>.json               # Regole, orari, soglie
            ├── <script>.py                 # Engine CLI end-to-end (--json, UTF-8, resolver ENGINE_ROOT)
            └── test_procedura.py           # Unit test isolati
```

---

## 4. 📐 Contratti Standard di I/O, Livello 2 & Sicurezza Scrittura (`mutate`)

### 4.1 Contratto CLI & Output (Standard a 2 Sezioni o Zero-Junk)
- **UTF-8 & JSON**: `sys.stdout.reconfigure(encoding="utf-8")`, supporto `--json`, exit code `0` su successo / `!= 0` su `stderr`.
- **Output 2 Sezioni**: **1)** Sintesi Esecutiva / Comunicazione esterna (es. box ````); **2)** Diagnostica / Audit interno e link HTTP `:3016` *(omesso di default nelle procedure Zero-Junk salvo `--dettagli`)*.

### 4.2 Promemoria Livello 2 & Conferma Scrittura
- **Regola SILENTE / EVIDENZA ASSOLUTA**: se scatta un trigger L2, anteporre il blocco `> [!IMPORTANT]`; altrimenti omettere.
- **Scritture `mutate`**: **1)** verifica sola lettura per escludere conflitti; **2)** conferma esplicita utente prima della mutazione.

### 4.3 Osservazione Schermo & Risoluzione Contesto (`cu_observe` + Fallback CLI `tools/os_vision.py`)
- **Via Primaria MCP (`computer-use_computer-use`)**: invocare **`cu_observe`** (`exclude_harness: true`, `include_suite_context: true`, `with_url: true`) per interrogare in un solo passo `:3016` (`/api/active-context`), Win32 Z-order DPI-Aware V2 (escluso `Antigravity.exe`), COM Explorer/Office ROT, UIA Browser URL/Tab e risoluzione percorsi (`Explorer` ➔ `:3016` ➔ `es.exe` ➔ `nas_search` FTS5); per catture multi-monitor silenziose usare **`cu_screenshot(scope: "monitors" | "virtual_desktop")`** + `read_file` multimodale nativo (vietati OCR esterni).
- **Fallback CLI Python (`tools/os_vision.py`)**: in scenari CLI/script fuori da MCP, invocare `python "tools/os_vision.py" cascade [--with-url] [--with-tabs]` (output JSON UTF-8 su `stdout`):
  1. **Tier 1 (Sidecar Fast-Path)**: interroga `:3016` (`/api/active-context`, timeout `0.5s`).
  2. **Tier 2 (OS Observe)**: ispezione Win32 Z-order DPI-Aware V2 (escluso `Antigravity.exe`), COM Explorer/Office, UIA Browser URL/Tab e risoluzione automatica percorsi (Explorer ➔ `:3016` ➔ `es.exe` ➔ FTS5).
  3. **Tier 3 (Piano C — Zero-Dipendenze)**: cattura PNG multi-monitor GDI (`BitBlt`) in pure-Python stdlib (`zlib`/`struct`, opzionale Pillow) attivabile via `--with-screens` o sub-comando `capture-screens`; leggere i PNG tramite `read_file` multimodale nativo.
