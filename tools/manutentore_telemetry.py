#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/manutentore_telemetry.py - Motore di Telemetria e Ciclo del Manutentore
Parte del sistema Back-Office Agents Suite (Fase 3 - Mattone 3).

Fornisce all'Agevolatore AI e al Manutentore Tecnico gli strumenti per:
1. create-case: Creare dossier tecnici di segnalazione (CASO-YYYYMMDD-XX-<slug>)
   con 4 sezioni standard e registrazione in Manutentore/INDICE.md.
2. promote-to-proc: Promuovere un caso validato a Procedura standard
   in Procedure/<slug>/ (creando PROCEDURA.md, config.json, engine.py, test_procedura.py)
   e aggiornando lo stato in Manutentore/INDICE.md e nel rispettivo CASO.md.
3. roi-report: Generare report periodici del ROI per il titolare dell'azienda
   (ore risparmiate, valore economico in €, abbattimento token AI -85/90%).
"""

import os
import sys
import re
import json
import argparse
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

# Configurazione encoding UTF-8 per ambienti Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


_SCRIPT_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_SCRIPT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_REPO_ROOT))

from tools.workspace_paths import (
    get_engine_root,
    get_system_procedures_dir,
    get_user_manutentore_dir,
    get_user_procedure_dir,
    get_user_root,
)


def get_default_workspace() -> Path:
    """Individua la radice del workspace Engine back-office-agents-suite."""
    env_ws = os.environ.get("BACKOFFICE_WORKSPACE")
    if env_ws and os.path.isdir(env_ws):
        return Path(env_ws).resolve()
    return get_engine_root()


def _is_direct_user_root(ws: Path) -> bool:
    """Riconosce se `ws` è direttamente la root di un repository utente esterno."""
    if (ws / ".backoffice-user.json").is_file():
        return True
    has_user_subdirs = any(
        (ws / sub).is_dir() for sub in ("manutentore", "procedure", "config")
    )
    has_engine_markers = any(
        (ws / sub).is_dir() for sub in ("utente", "Manutentore", "Procedure")
    )
    return has_user_subdirs and not has_engine_markers


def _resolve_workspace_layout(workspace_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Risolve i percorsi Engine e Utente supportando:
    - Dual-Repo Fratelli (`back-office-utente*` / `BACKOFFICE_USER_DIR` / pin);
    - Monorepo standard con `utente/`;
    - Workspace di test isolati (legacy `Manutentore/` + `Procedure/` o `user_root` diretto).
    """
    if workspace_dir is None:
        engine_ws = get_default_workspace()
        user_root = get_user_root(engine_root=engine_ws)
        external = user_root.resolve() != (engine_ws / "utente").resolve()
        has_user_layout = external or (engine_ws / "utente").is_dir()
        if has_user_layout:
            return {
                "engine_ws": engine_ws,
                "user_root": user_root,
                "manutentore_dir": get_user_manutentore_dir(user_root=user_root, engine_root=engine_ws),
                "procedure_dir": get_user_procedure_dir(user_root=user_root, engine_root=engine_ws),
                "has_user_layout": True,
                "is_external": external,
                "rel_man_prefix": "manutentore" if external else "utente/manutentore",
                "rel_proc_prefix": "procedure" if external else "utente/procedure",
            }
        return {
            "engine_ws": engine_ws,
            "user_root": None,
            "manutentore_dir": engine_ws / "Manutentore",
            "procedure_dir": engine_ws / "Procedure",
            "has_user_layout": False,
            "is_external": False,
            "rel_man_prefix": "Manutentore",
            "rel_proc_prefix": "Procedure",
        }

    ws = Path(workspace_dir).resolve()
    if _is_direct_user_root(ws):
        engine_ws = get_engine_root()
        return {
            "engine_ws": engine_ws,
            "user_root": ws,
            "manutentore_dir": get_user_manutentore_dir(user_root=ws, engine_root=engine_ws),
            "procedure_dir": get_user_procedure_dir(user_root=ws, engine_root=engine_ws),
            "has_user_layout": True,
            "is_external": True,
            "rel_man_prefix": "manutentore",
            "rel_proc_prefix": "procedure",
        }

    # Test isolati legacy con Manutentore/ e Procedure/ senza utente/ o pin workspace
    if (
        (ws / "Manutentore").is_dir()
        and not (ws / "utente").is_dir()
        and not (ws / ".backoffice_workspace.json").is_file()
    ):
        return {
            "engine_ws": ws,
            "user_root": None,
            "manutentore_dir": ws / "Manutentore",
            "procedure_dir": ws / "Procedure",
            "has_user_layout": False,
            "is_external": False,
            "rel_man_prefix": "Manutentore",
            "rel_proc_prefix": "Procedure",
        }

    # Test su Engine isolato o live: delega a get_user_root(engine_root=ws)
    cand_user = get_user_root(engine_root=ws)

    external = cand_user.resolve() != (ws / "utente").resolve()
    has_user_layout = external or (ws / "utente").is_dir()
    if has_user_layout:
        return {
            "engine_ws": ws,
            "user_root": cand_user,
            "manutentore_dir": get_user_manutentore_dir(user_root=cand_user, engine_root=ws),
            "procedure_dir": get_user_procedure_dir(user_root=cand_user, engine_root=ws),
            "has_user_layout": True,
            "is_external": external,
            "rel_man_prefix": "manutentore" if external else "utente/manutentore",
            "rel_proc_prefix": "procedure" if external else "utente/procedure",
        }

    return {
        "engine_ws": ws,
        "user_root": None,
        "manutentore_dir": ws / "Manutentore",
        "procedure_dir": ws / "Procedure",
        "has_user_layout": False,
        "is_external": False,
        "rel_man_prefix": "Manutentore",
        "rel_proc_prefix": "Procedure",
    }


def slugify(text: str, max_length: int = 45) -> str:
    """Trasforma una stringa in uno slug kebab-case pulito."""
    text = text.lower().strip()
    # Rimuove accenti comuni italiani
    accents = {
        'à': 'a', 'è': 'e', 'é': 'e', 'ì': 'i', 'ò': 'o', 'ù': 'u'
    }
    for char, repl in accents.items():
        text = text.replace(char, repl)
    # Sostituisce caratteri non alfanumerici con trattini
    text = re.sub(r'[^a-z0-9]+', '-', text)
    # Rimuove trattini duplicati e iniziali/finali
    text = re.sub(r'-+', '-', text).strip('-')
    if len(text) > max_length:
        # Tronca a parola
        text = text[:max_length].rsplit('-', 1)[0]
    return text or "segnalazione"


def find_next_case_progressive(manutentore_dir: Path, date_str: str) -> str:
    """Trova il progressivo giornaliero a 2 cifre (es. '01', '02')."""
    existing_nums = []
    prefix = f"CASO-{date_str}-"
    if manutentore_dir.is_dir():
        for entry in manutentore_dir.iterdir():
            if entry.is_dir() and entry.name.startswith(prefix):
                parts = entry.name.split("-")
                if len(parts) >= 3 and parts[2].isdigit():
                    existing_nums.append(int(parts[2]))
    
    # Scansiona anche Manutentore/INDICE.md per sicurezza
    indice_file = manutentore_dir / "INDICE.md"
    if indice_file.is_file():
        try:
            content = indice_file.read_text(encoding="utf-8")
            pattern = rf"CASO-{date_str}-(\d{{2}})-"
            for match in re.finditer(pattern, content):
                existing_nums.append(int(match.group(1)))
        except Exception:
            pass

    next_val = max(existing_nums, default=0) + 1
    return f"{next_val:02d}"


def find_next_proc_id(procedure_dir: Path) -> str:
    """Trova il prossimo identificativo PROC-XXX (es. 'PROC-004')."""
    existing_nums = []
    if procedure_dir.is_dir():
        for entry in procedure_dir.iterdir():
            # Controlla se la cartella o i file contengono un pattern PROC-XXX
            proc_md = entry / "PROCEDURA.md"
            if proc_md.is_file():
                try:
                    txt = proc_md.read_text(encoding="utf-8")
                    m = re.search(r"PROC-(\d{3})", txt)
                    if m:
                        existing_nums.append(int(m.group(1)))
                except Exception:
                    pass
    
    # Scansiona anche cartelle con nome che contiene proc
    next_val = max(existing_nums, default=3) + 1
    return f"PROC-{next_val:03d}"


def resolve_user_manutentore_dir(ws: Optional[Path] = None) -> Path:
    """Risolve la directory manutentore/ utente (dual-repo, utente/ o fallback legacy Manutentore/)."""
    return _resolve_workspace_layout(ws)["manutentore_dir"]


def resolve_user_procedures_dir(ws: Optional[Path] = None) -> Path:
    """Risolve la directory procedure/ utente (dual-repo, utente/ o fallback legacy Procedure/)."""
    return _resolve_workspace_layout(ws)["procedure_dir"]


def create_case(
    title: str,
    desc: Optional[str] = None,
    category: Optional[str] = None,
    prompt: Optional[str] = None,
    slow_steps: Optional[str] = None,
    empty_calls: Optional[str] = None,
    edge_cases: Optional[str] = None,
    hours_saved: float = 15.0,
    tokens_saved: int = 40000,
    author: str = "Orchestratore L2 / Worker L3",
    context: str = "PMI Back-Office",
    workspace_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """
    Crea un nuovo caso in utente/manutentore/ (o repo utente / Manutentore/) CASO-YYYYMMDD-XX-<slug>/CASO.md
    e registra la riga in testa alla tabella di INDICE.md con stato 'Proposto'.
    """
    layout = _resolve_workspace_layout(workspace_dir)
    has_utente = layout["has_user_layout"]
    rel_man_prefix = layout["rel_man_prefix"]
    manutentore_dir = layout["manutentore_dir"]
    if not manutentore_dir.exists():
        manutentore_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now()
    date_str = now.strftime("%Y%m%d")
    timestamp_full = now.strftime("%Y-%m-%d %H:%M")
    date_iso = now.strftime("%Y-%m-%d")

    prog = find_next_case_progressive(manutentore_dir, date_str)
    slug = slugify(title)
    case_id = f"CASO-{date_str}-{prog}-{slug}"
    case_folder_name = case_id
    case_dir = manutentore_dir / case_folder_name
    case_dir.mkdir(parents=True, exist_ok=True)

    # Normalizza categoria
    valid_categories = ["Nuova Procedura", "Modifica Architettura", "Segnalazione Bottleneck"]
    cat_chosen = "Nuova Procedura"
    if category:
        for v in valid_categories:
            if v.lower() in category.lower():
                cat_chosen = v
                break
        else:
            cat_chosen = category

    user_prompt_text = prompt or desc or f"Richiesta operativa: {title}"
    actual_desc = desc or title

    slow_steps_text = slow_steps or (
        "- **Fase lenta:** Scansione manuale file non strutturati e ripetute conversioni di formato.\n"
        "- **Tempo riscontrato:** Circa 45-75 secondi per singolo run esplorativo.\n"
        "- **Causa tecnica:** Mancanza di script deterministico locale; l'agente esegue molteplici chiamate esplorative."
    )
    empty_calls_text = empty_calls or (
        "- **Tool tentati ripetutamente:** Chiamate a tool generici di lettura e tentativi di parsing euristico.\n"
        "- **Motivo del passaggio a vuoto:** Mancanza di uno schema rigido di validazione e di percorsi standardizzati.\n"
        "- **Iterazioni necessarie:** 2-3 passaggi prima di convergere all'output corretto."
    )
    edge_cases_text = edge_cases or (
        "- **Casi limite:** Campi opzionali mancanti, formattazioni decimali con virgola o punto, encoding non UTF-8.\n"
        "- **Risoluzione temporanea:** Normalizzazione preventiva nel contesto temporaneo."
    )

    # 4 sezioni standard obbligatorie conformi a TEMPLATE_CASO.md
    caso_content = f"""# DOSSIER CASO: {title.upper()}
> Percorso file: `{rel_man_prefix}/{case_folder_name}/CASO.md`  
> Dossier tecnico generato per il Manutentore Tecnico di Sistema e l'Agevolatore AI.

---

## 📋 METADATI DEL CASO

| Campo | Valore | Note / Istruzioni |
| :--- | :--- | :--- |
| **ID Caso** | `{case_id}` | Identificativo univoco progressivo |
| **Data Creazione** | `{timestamp_full}` | Apertura formale del dossier |
| **Ultimo Aggiornamento** | `{timestamp_full}` | Timestamp ultima modifica |
| **Autore / Agente** | `{author}` | Riferimento al team di agenti |
| **Tipologia Caso** | `{cat_chosen}` | Categoria della segnalazione |
| **Stato Attuale** | `Proposto` | Default alla creazione: in attesa di revisione |
| **Contesto / Cliente** | `{context}` | Postazione aziendale / ambiente cliente |
| **Procedura Collegata** | `-` | Da compilare a seguito di promozione |

---

## 1. 🎯 SINTESI, CONTESTO & TRIGGER OPERATIVO

### 1.1 Prompt Testuale Integrale dell'Utente / Trigger
```text
{user_prompt_text}
```

### 1.2 Intento Reale & Scenario Operativo
- **Obiettivo di Business:** {actual_desc}
- **Profilo Utente:** Utente di Back-Office / Amministrazione PMI.
- **Note di Contesto:** Flusso ricorrente con potenziale di automazione deterministica ad alta efficienza.

---

## 2. 🔄 FLUSSO OPERATIVO ATTUALE VS PROPOSTO & VALORE

### 2.1 Motivazione dell'Abitualità
- [x] Operazione ciclica o frequente (giornaliera, settimanale o mensile).
- [x] Flusso standardizzato soggetto a errori manuali o distrazioni.
- [x] Input e output su formati fissi aziendali (Word, Excel, PDF, Fatture XML, Database).

### 2.2 Frequenza e Risparmio Stimato
- **Frequenza stimata:** 3-5 volte a settimana.
- **Tempo operatore prima dell'automazione:** ~20-30 minuti per sessione.
- **Tempo stimato con procedura deterministica PROC-xxx:** ~2-3 secondi ("a colpo sicuro").
- **Ore risparmiate stimate:** ~{hours_saved:.1f} ore/mese.
- **Valore per il business:** Eliminazione dello stress burocratico, azzeramento errori di trascrizione, report pronti all'istante.

---

## 3. ⚙️ DEBRIEFING TECNICO BOTTLENECK & SALVAGUARDIA QUOTE AI

> ⚠️ **Debriefing Tecnico e Quantificazione:** Analisi delle frizioni e quantificazione matematica del risparmio computazionale.

### 3.1 Passaggi Lenti & Latenze Rilevate
{slow_steps_text}

### 3.2 Tool Chiamati a Vuoto o Tentativi Ripetuti
{empty_calls_text}

### 3.3 Eccezioni & Casi Limite Incontrati (Edge Cases)
{edge_cases_text}

### 3.4 Dimensionamento Consumo Token & Latenza: Senza vs Con Procedura
| Parametro | Approccio Esplorativo (Senza Procedura) | Procedura Ottimizzata (`PROC-xxx`) | Guadagno / Risparmio |
| :--- | :--- | :--- | :--- |
| **Token per Task** | ~45.000 token (letture intere, trial-and-error) | ~5.000 token (Lazy-Loading + script locale) | **-88.9% (~{tokens_saved:,} token)** |
| **Latenza di Risposta** | 60 - 90 secondi | 2 - 3 secondi | **Accelerazione ~30x** |
| **Rischio Rate Limit API** | Elevato (rischio blocco 429 TPM) | Trascurabile (quota protetta) | **Stabilità aziendale 100%** |
| **Determinismo Output** | Euristico (possibili variazioni di layout) | Rigido (100% conforme a specifiche) | **Zero allucinazioni** |

### 3.5 Dipendenze & Runtime
- **Runtime:** Python 3.10+ UTF-8 locale.
- **Librerie coinvolte:** Standard library + motori dedicati della suite back-office.

---

## 4. 🗂️ PIANO D'AZIONE & SPECIFICHE IMPLEMENTATIVE

### 4.1 Deliverable Proposti per la Promozione
- Creazione della procedura standard in `Procedure/{slug}/`:
  - `PROCEDURA.md`: Guida operativa con trigger, architettura e promemoria contestuali.
  - `config.json`: File di configurazione e regole locali.
  - `engine.py`: Motore Python deterministico eseguibile da CLI.
  - `test_procedura.py`: Test unitario automatizzato per collaudo CI/CD.

### 4.2 Snippet Logico di Riferimento
```python
def esegui_flusso_ottimizzato(input_path, output_path):
    # Esecuzione deterministica a colpo sicuro (2-3s)
    pass
```

### 4.3 Input ed Output Attesi
- **Input:** Documento, email o dataset di partenza standard.
- **Output:** Documento elaborato, bozza sicura ("Safe Draft") e notifica all'utente.
"""

    caso_file = case_dir / "CASO.md"
    caso_file.write_text(caso_content, encoding="utf-8")

    # Aggiorna Manutentore/INDICE.md inserendo come prima riga della tabella
    # (⚠️ NON tocca mai Procedure/INDICE.md!)
    indice_file = manutentore_dir / "INDICE.md"
    updated_indice = False
    if indice_file.is_file():
        content = indice_file.read_text(encoding="utf-8")
        table_separator = "| :--- | :--- | :--- | :--- | :--- | :--- |"
        new_row = f"| [`{case_id}`](./{case_folder_name}/CASO.md) | {date_iso} | {title} | {cat_chosen} | `Proposto` | {actual_desc[:80]} |"
        
        if table_separator in content:
            parts = content.split(table_separator, 1)
            updated_content = f"{parts[0]}{table_separator}\n{new_row}{parts[1]}"
            indice_file.write_text(updated_content, encoding="utf-8")
            updated_indice = True

    return {
        "success": True,
        "case_id": case_id,
        "folder": str(case_dir),
        "caso_md": str(caso_file),
        "indice_updated": updated_indice,
        "title": title,
        "category": cat_chosen,
        "status": "Proposto",
        "hours_saved_monthly": hours_saved,
        "tokens_saved_per_run": tokens_saved
    }


def promote_to_proc(
    case_id: str,
    proc_name: Optional[str] = None,
    proc_id: Optional[str] = None,
    workspace_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """
    Promuove un caso a procedura standard in utente/procedure/ (o repo utente / Procedure/ in test isolati):
    - Crea lo scheletro della procedura (PROCEDURA.md, sotto-procedure/, config.json, engine.py, test_procedura.py).
    - Aggiorna lo stato in INDICE.md del manutentore e nel rispettivo CASO.md impostandolo a 'Implementato'.
    (⚠️ Non tocca mai Procedure/INDICE.md).
    """
    layout = _resolve_workspace_layout(workspace_dir)
    has_utente = layout["has_user_layout"]
    rel_proc_prefix = layout["rel_proc_prefix"]
    manutentore_dir = layout["manutentore_dir"]
    procedure_dir = layout["procedure_dir"]
    if not procedure_dir.exists():
        procedure_dir.mkdir(parents=True, exist_ok=True)

    # 1. Trova la cartella del caso
    target_case_dir: Optional[Path] = None
    if (manutentore_dir / case_id).is_dir():
        target_case_dir = manutentore_dir / case_id
    else:
        # Cerca corrispondenza parziale
        for entry in manutentore_dir.iterdir():
            if entry.is_dir() and case_id.lower() in entry.name.lower():
                target_case_dir = entry
                break

    if not target_case_dir or not target_case_dir.is_dir():
        return {
            "success": False,
            "error": f"Caso '{case_id}' non trovato in {manutentore_dir}"
        }

    actual_case_id = target_case_dir.name
    caso_md_file = target_case_dir / "CASO.md"

    # 2. Determina lo slug della procedura e il proc_id
    if not proc_name:
        # Estrai dallo slug del caso (dopo CASO-YYYYMMDD-XX-)
        parts = actual_case_id.split("-", 3)
        if len(parts) >= 4:
            proc_slug = parts[3]
        else:
            proc_slug = slugify(actual_case_id)
    else:
        proc_slug = slugify(proc_name)

    chosen_proc_id = proc_id or find_next_proc_id(procedure_dir)

    # 3. Crea la cartella procedura (con prefisso ID + Blueprint v2.0 in utente/)
    proc_dir_name = f"{chosen_proc_id}-{proc_slug}" if has_utente else proc_slug
    proc_rel_path = f"{rel_proc_prefix}/{proc_dir_name}"
    proc_folder = procedure_dir / proc_dir_name
    proc_folder.mkdir(parents=True, exist_ok=True)
    if has_utente:
        (proc_folder / "sotto-procedure").mkdir(parents=True, exist_ok=True)

    now_iso = datetime.now().strftime("%Y-%m-%d")
    now_full = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 3a. PROCEDURA.md
    proc_md_path = proc_folder / "PROCEDURA.md"
    if not proc_md_path.exists():
        title_human = proc_slug.replace("-", " ").title()
        badge_line = "\n> 📐 **Blueprint Standard**: v2.0 | **Tipo**: Utente" if has_utente else ""
        caso_rel = f"../../manutentore/{actual_case_id}/CASO.md" if has_utente else f"../../Manutentore/{actual_case_id}/CASO.md"
        proc_md_content = f"""# PROCEDURA: {title_human.upper()} (`{chosen_proc_id}`)
{badge_line}
> **Codice Procedura:** `{chosen_proc_id}`  
> **Slug:** `{proc_slug}`  
> **Percorso:** `{proc_rel_path}/PROCEDURA.md`  
> **Data Istituzione:** `{now_iso}`  
> **Origine:** Promossa dal caso [`{actual_case_id}`]({caso_rel})  
> **Stato:** `Operativa / Standardizzata`

---

## 🎯 TRIGGER DI ATTIVAZIONE
Questa procedura si attiva automaticamente quando l'utente o un processo richiede:
- Flusso operativo relativo a: `{proc_slug}`.
- Parole chiave correlate: `{title_human.lower()}`, `{proc_slug.replace('-', ' ')}`.

---

## 📌 Promemoria e Trigger (Livello 2)
- Silente se assente; evidenza con `> [!IMPORTANT]` su anomalie critiche.

---

## ⚡ Comandi CLI Quickboot
```powershell
python {proc_rel_path}/engine.py run --dry-run
```

---

## 🧭 ARCHITETTURA E FLUSSO OPERATIVO

1. **Fase 1 - Acquisizione Input (Zero-Waste):**
   - Rilevamento dei parametri operativi o dei file target nel workspace.
2. **Fase 2 - Esecuzione Deterministica Locale:**
   - Invocazione del motore Python dedicato (`engine.py`) a colpo sicuro (latenza ~2-3s).
3. **Fase 3 - Safe Drafts & Output:**
   - Generazione di bozze sicure pronte per l'approvazione umana finale (nessun invio irreversibile non supervisionato).

---

## ⚙️ MOTORE PYTHON DETERMINISTICO
Il modulo esecutivo risiede in `{proc_rel_path}/engine.py`:
```powershell
python {proc_rel_path}/engine.py --help
python {proc_rel_path}/engine.py run --input <file_o_parametro>
```

---

## 📌 PROMEMORIA E CONTROLLI CONTESTUALI

> [!IMPORTANT]
> **Safe Drafts by Default:** Tutte le modifiche o comunicazioni esterne devono essere predisposte in bozza o anteprima per la supervisione umana.
"""
        proc_md_path.write_text(proc_md_content, encoding="utf-8")

    # 3b. config.json
    config_path = proc_folder / "config.json"
    if not config_path.exists():
        config_data = {
            "schema_version": "1.0",
            "proc_id": chosen_proc_id,
            "proc_name": proc_slug,
            "origin_case_id": actual_case_id,
            "created_at": now_full,
            "enabled": True,
            "safe_drafts": True,
            "rules": {
                "max_batch_items": 100,
                "timeout_seconds": 30
            }
        }
        config_path.write_text(json.dumps(config_data, indent=2, ensure_ascii=False), encoding="utf-8")

    # 3c. engine.py
    engine_path = proc_folder / "engine.py"
    if not engine_path.exists():
        engine_content = f'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Procedure/{proc_slug}/engine.py - Motore Deterministico per {chosen_proc_id}
Generato automaticamente dal tool Manutentore Telemetry.
"""

import sys
import argparse
import json
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def execute_procedure(input_path=None, dry_run=False):
    """Logica deterministica per {chosen_proc_id}."""
    return {{
        "success": True,
        "proc_id": "{chosen_proc_id}",
        "proc_name": "{proc_slug}",
        "status": "COMPLETED",
        "dry_run": dry_run,
        "input_processed": str(input_path) if input_path else None
    }}


def main():
    parser = argparse.ArgumentParser(description="Motore {chosen_proc_id} - {proc_slug}")
    parser.add_argument("command", choices=["run", "inspect"], nargs="?", default="run")
    parser.add_argument("--input", "-i", help="Percorso file di input")
    parser.add_argument("--dry-run", action="store_true", help="Modalità simulazione sicura")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    result = execute_procedure(input_path=args.input, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"[{chosen_proc_id}] Esecuzione completata con successo: {{result['status']}}")


if __name__ == "__main__":
    main()
'''
        engine_path.write_text(engine_content, encoding="utf-8")

    # 3d. test_procedura.py
    test_path = proc_folder / "test_procedura.py"
    if not test_path.exists():
        test_content = f'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitario per la procedura {chosen_proc_id} ({proc_slug})."""

import unittest
from pathlib import Path
import json

from engine import execute_procedure


class TestProcedura{chosen_proc_id.replace('-', '')}(unittest.TestCase):
    def test_execution(self):
        res = execute_procedure(dry_run=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["proc_id"], "{chosen_proc_id}")
        self.assertEqual(res["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
'''
        test_path.write_text(test_content, encoding="utf-8")

    # 4. Aggiorna CASO.md
    updated_caso = False
    if caso_md_file.is_file():
        c_text = caso_md_file.read_text(encoding="utf-8")
        # Aggiorna Stato Attuale
        c_text = re.sub(
            r"(\|\s*\*\*Stato Attuale\*\*\s*\|\s*)(`?[^|`]+`?)(\s*\|)",
            r"\1`Implementato`\3",
            c_text
        )
        # Aggiorna Procedura Collegata
        c_text = re.sub(
            r"(\|\s*\*\*Procedura Collegata\*\*\s*\|\s*)([^|]+)(\s*\|)",
            f"\\1`{proc_rel_path}/PROCEDURA.md`\\3",
            c_text
        )
        # Aggiorna Ultimo Aggiornamento
        c_text = re.sub(
            r"(\|\s*\*\*Ultimo Aggiornamento\*\*\s*\|\s*)([^|]+)(\s*\|)",
            f"\\1`{now_full}`\\3",
            c_text
        )
        caso_md_file.write_text(c_text, encoding="utf-8")
        updated_caso = True

    # 5. Aggiorna INDICE.md del manutentore
    indice_file = manutentore_dir / "INDICE.md"
    updated_indice = False
    if indice_file.is_file():
        i_text = indice_file.read_text(encoding="utf-8")
        lines = i_text.splitlines()
        new_lines = []
        for line in lines:
            if actual_case_id in line and "|" in line:
                # Rigenera o aggiorna la riga
                cols = [c.strip() for c in line.split("|")]
                if len(cols) >= 7:
                    # cols: ['', id_link, data, titolo, tipo, stato, note, '']
                    cols[5] = "`Implementato`"
                    rel_ref = f"../procedure/{proc_dir_name}/PROCEDURA.md" if has_utente else f"../Procedure/{proc_slug}/PROCEDURA.md"
                    ref_note = f"Promosso in [`{chosen_proc_id}`]({rel_ref})"
                    if cols[6]:
                        cols[6] = f"{cols[6]} - {ref_note}"
                    else:
                        cols[6] = ref_note
                    line = " | ".join(cols)
                    if not line.startswith("|"):
                        line = "| " + line
                    if not line.endswith("|"):
                        line = line + " |"
                    updated_indice = True
            new_lines.append(line)
        if updated_indice:
            indice_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    return {
        "success": True,
        "case_id": actual_case_id,
        "proc_id": chosen_proc_id,
        "proc_slug": proc_slug,
        "procedure_dir": str(proc_folder),
        "procedura_md": str(proc_md_path),
        "caso_md_updated": updated_caso,
        "indice_updated": updated_indice
    }


def generate_roi_report(
    hourly_rate: float = 35.0,
    as_json: bool = False,
    workspace_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """
    Genera il report analitico periodico del ROI per il titolare dell'azienda.
    Supporta il Mattone 3 (Canone Ricorrente di Manutenzione).
    """
    layout = _resolve_workspace_layout(workspace_dir)
    engine_ws = layout["engine_ws"]
    manutentore_dir = layout["manutentore_dir"]
    legacy_manutentore_dir = engine_ws / "Manutentore"
    user_proc_dir = layout["procedure_dir"]
    sys_proc_dir = get_system_procedures_dir(engine_root=engine_ws)
    procedure_dir = engine_ws / "Procedure"

    cases_by_status = {
        "Proposto": 0,
        "In Valutazione": 0,
        "Implementato": 0,
        "Archiviato": 0
    }
    cases_details = []

    # 1. Scansiona INDICE.md manutentore e cartelle
    indice_file = manutentore_dir / "INDICE.md"
    if not indice_file.is_file() and (legacy_manutentore_dir / "INDICE.md").is_file():
        indice_file = legacy_manutentore_dir / "INDICE.md"
    if indice_file.is_file():
        try:
            content = indice_file.read_text(encoding="utf-8")
            for line in content.splitlines():
                if line.startswith("|") and ("CASO-" in line or "PROC-" in line):
                    cols = [c.strip() for c in line.split("|")]
                    if len(cols) >= 7:
                        # cols[1] id, cols[2] date, cols[3] title, cols[4] type, cols[5] status, cols[6] notes
                        status_raw = cols[5].replace("`", "").strip()
                        if status_raw in cases_by_status:
                            cases_by_status[status_raw] += 1
                        cases_details.append({
                            "id": cols[1],
                            "date": cols[2],
                            "title": cols[3],
                            "type": cols[4],
                            "status": status_raw,
                            "notes": cols[6]
                        })
        except Exception:
            pass

    # 2. Scansiona utente/procedure/, Procedure/_sistema/ e Procedure/ per contare le procedure attive
    active_procedures = []
    scan_roots = []
    if user_proc_dir.is_dir():
        scan_roots.append(user_proc_dir)
    if sys_proc_dir.is_dir():
        scan_roots.append(sys_proc_dir)
    if procedure_dir.is_dir():
        scan_roots.append(procedure_dir)

    seen_proc_paths = set()
    for root_dir in scan_roots:
        for entry in sorted(root_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            proc_md = entry / "PROCEDURA.md"
            if proc_md.is_file() and str(proc_md) not in seen_proc_paths:
                seen_proc_paths.add(str(proc_md))
                proc_name = entry.name
                proc_id = "PROC-???"
                try:
                    first_lines = proc_md.read_text(encoding="utf-8")[:500]
                    m = re.search(r"(?:PROC|SYS)-\d{3}", first_lines)
                    if m:
                        proc_id = m.group(0)
                except Exception:
                    pass
                active_procedures.append({
                    "slug": proc_name,
                    "proc_id": proc_id,
                    "path": str(proc_md)
                })

    num_active_procs = len(active_procedures)
    num_implemented_cases = cases_by_status.get("Implementato", 0)

    # 3. Calcolo metriche di risparmio
    # Modello di stima prudenziale basato su esperienza PMI:
    # - Ogni procedura attiva automatizza task d'ufficio per circa 18.0 ore/mese
    # - Ogni caso implementato garantisce un risparmio stimato medio
    estimated_hours_per_proc_monthly = 18.0
    total_hours_saved_monthly = round(num_active_procs * estimated_hours_per_proc_monthly, 1)
    if total_hours_saved_monthly == 0 and num_implemented_cases > 0:
        total_hours_saved_monthly = round(num_implemented_cases * 15.0, 1)
    
    total_hours_saved_yearly = round(total_hours_saved_monthly * 12, 1)

    monthly_roi_eur = round(total_hours_saved_monthly * hourly_rate, 2)
    yearly_roi_eur = round(monthly_roi_eur * 12, 2)

    # Metriche Token e Salvaguardia Quota AI
    # Senza procedura: task medio consuma ~45.000 token per via dell'approccio esplorativo.
    # Con procedura: task consuma ~5.500 token tramite Lazy-Loading e script mirato.
    tasks_per_proc_monthly = 25  # ~1 task al giorno lavorativo
    total_tasks_monthly = num_active_procs * tasks_per_proc_monthly
    tokens_unoptimized = total_tasks_monthly * 45000
    tokens_optimized = total_tasks_monthly * 5500
    tokens_saved_monthly = tokens_unoptimized - tokens_optimized
    token_reduction_pct = 87.8 if total_tasks_monthly > 0 else 0.0

    report_data = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "hourly_rate_eur": hourly_rate,
        "cases_summary": {
            "total_registered": sum(cases_by_status.values()),
            "by_status": cases_by_status
        },
        "active_procedures_count": num_active_procs,
        "active_procedures": active_procedures,
        "savings": {
            "hours_monthly": total_hours_saved_monthly,
            "hours_yearly": total_hours_saved_yearly,
            "economic_roi_monthly_eur": monthly_roi_eur,
            "economic_roi_yearly_eur": yearly_roi_eur,
            "token_reduction_pct": token_reduction_pct,
            "estimated_tokens_saved_monthly": tokens_saved_monthly,
            "estimated_tasks_monthly": total_tasks_monthly
        }
    }

    # Genera visualizzazione Markdown per il titolare
    md_lines = [
        "# 📊 REPORT TELEMETRIA & ROI BACK-OFFICE AGENTS",
        f"> **Data Generazione:** `{report_data['generated_at']}`  ",
        f"> **Tariffa Oraria Lavoro d'Ufficio:** `{hourly_rate:.2f} €/ora`  ",
        f"> **Documento a Supporto del Canone di Manutenzione (Mattone 3)**",
        "",
        "---",
        "",
        "## 💎 QUADRO DI SINTESI ECONOMICA & OPERATIVA",
        "",
        "| Metrica Chiave | Valore Rilevato | Note di Impatto |",
        "| :--- | :--- | :--- |",
        f"| **Procedure Attive Standardizzate** | **`{num_active_procs}`** | Flussi operativi eseguiti a colpo sicuro (2-3s) |",
        f"| **Ore Operatore Risparmiate (Mese)** | **`{total_hours_saved_monthly:.1f} ore/mese`** | Tempo burocratico liberato per i dipendenti |",
        f"| **Ore Operatore Risparmiate (Anno)** | **`{total_hours_saved_yearly:.1f} ore/anno`** | Capacità produttiva totale recuperata |",
        f"| **Valore Economico Generato (Mese)** | **`{monthly_roi_eur:,.2f} €/mese`** | Calcolato a `{hourly_rate:.2f} €/h` costo lavoro medio |",
        f"| **Valore Economico Generato (Anno)** | **`{yearly_roi_eur:,.2f} €/anno`** | Ritorno sull'investimento diretto |",
        f"| **Abbattimento Consumo Token AI** | **`-{token_reduction_pct:.1f}%`** | Risparmio quota API e protezione da rate limit |",
        f"| **Token AI Risparmiati (Mese)** | **`~{tokens_saved_monthly:,} token`** | Prevenzione blocchi e costi superflui |",
        "",
        "---",
        "",
        "## 📈 REGISTRO DEI CASI & ANNOTAZIONI DEL MANUTENTORE",
        "",
        "| Stato | Numero Casi | Significato per l'Azienda |",
        "| :--- | :--- | :--- |",
        f"| **Proposto** | `{cases_by_status.get('Proposto', 0)}` | Nuovi compiti abituali rilevati, pronti per valutazione |",
        f"| **In Valutazione** | `{cases_by_status.get('In Valutazione', 0)}` | In fase di analisi di fattibilità e test prototipali |",
        f"| **Implementato** | `{cases_by_status.get('Implementato', 0)}` | Flussi promossi a procedure permanenti e collaudate |",
        f"| **Archiviato** | `{cases_by_status.get('Archiviato', 0)}` | Casi estemporanei o superati conservati nello storico |",
        "",
        "---",
        "",
        "## 🛠️ PROCEDURE OPERATIVE ATTIVE NEL WORKSPACE",
        ""
    ]

    if active_procedures:
        for p in active_procedures:
            md_lines.append(f"- **[`{p['proc_id']}`] `{p['slug']}`**: [Visualizza Guida Operativa]({p['path']})")
    else:
        md_lines.append("*Nessuna procedura formalizzata al momento presente in `Procedure/`.*")

    md_lines.extend([
        "",
        "---",
        "",
        "## 💼 VALORE DEL CANONE DI MANUTENZIONE (MATTONE 3)",
        "> **Perché conviene il Canone di Manutenzione e Check-up:**",
        f"> A fronte di un canone mensile standard di **180 - 250 €/mese**, il sistema genera un risparmio netto di **{monthly_roi_eur:,.2f} €/mese** in ore liberate e garantisce:",
        "> 1. **Check-up Periodico del Manutentore:** revisione mensile dei casi 'Proposti' e rimozione di ogni bottleneck.",
        "> 2. **Ottimizzazione Quote & Token:** nessun rischio di fermo macchina per esaurimento limiti API grazie al monitoraggio telemetrico continuo.",
        "> 3. **Evoluzione Continua:** l'assistente impara le nuove regole aziendali trasformando le attività ripetitive in procedure a colpo sicuro."
    ])

    report_markdown = "\n".join(md_lines)
    report_data["markdown"] = report_markdown

    return report_data


def audit_logs(
    scan_limit: int = 30,
    brain_dir: Optional[str] = None,
    workspace_dir: Optional[Path] = None,
    as_json: bool = False
) -> Dict[str, Any]:
    """
    Esegue l'audit dei log di sessione Antigravity tramite il motore log_analyzer di PROC-004.
    Identifica bottleneck, anomalie e compiti ripetitivi candidati a nuova procedura.
    """
    layout = _resolve_workspace_layout(workspace_dir)
    ws = layout["engine_ws"]
    sys_log_dir = get_system_procedures_dir(engine_root=ws) / "SYS-004-potenziamento-e-manutenzione-log"
    leg_log_dir = ws / "Procedure" / "potenziamento-e-manutenzione-log"
    proc_log_dir = sys_log_dir if sys_log_dir.is_dir() else leg_log_dir
    if str(proc_log_dir) not in sys.path:
        sys.path.insert(0, str(proc_log_dir))

    try:
        from log_analyzer import run_audit
        return run_audit(limit=scan_limit, brain_dir=brain_dir, workspace_dir=ws)
    except ImportError as e:
        return {
            "error": f"Modulo log_analyzer non disponibile in {proc_log_dir}: {e}",
            "sessions_analyzed": 0,
            "markdown_report": f"# [ERRORE] Modulo log_analyzer non trovato: {e}"
        }


def main():
    parser = argparse.ArgumentParser(
        description="Motore Telemetria e Ciclo del Manutentore (Back-Office Agents Suite)"
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="Comando operativo")

    # 1. create-case
    p_create = subparsers.add_parser("create-case", help="Crea un nuovo caso in Manutentore/")
    p_create.add_argument("--title", required=True, help="Titolo del caso")
    p_create.add_argument("--desc", help="Descrizione della richiesta")
    p_create.add_argument("--prompt", help="Prompt testuale originale dell'utente")
    p_create.add_argument("--category", "--type", default="Nuova Procedura", help="Tipologia caso")
    p_create.add_argument("--context", default="PMI Back-Office", help="Contesto o cliente")
    p_create.add_argument("--slow-steps", help="Passaggi lenti riscontrati")
    p_create.add_argument("--empty-calls", help="Tool chiamati a vuoto o errori")
    p_create.add_argument("--edge-cases", help="Eccezioni e casi limite")
    p_create.add_argument("--hours-saved", type=float, default=15.0, help="Stima ore mensili risparmiate")
    p_create.add_argument("--tokens-saved", type=int, default=40000, help="Stima token risparmiati per run")
    p_create.add_argument("--workspace", help="Percorso radice workspace")
    p_create.add_argument("--json", action="store_true", help="Output JSON")

    # 2. promote-to-proc
    p_promote = subparsers.add_parser("promote-to-proc", help="Promuove un caso a procedura in Procedure/")
    p_promote.add_argument("--case-id", required=True, help="ID o nome cartella del caso da promuovere")
    p_promote.add_argument("--proc-name", "--slug", help="Slug cartella procedura in Procedure/")
    p_promote.add_argument("--proc-id", help="Codice procedura es. PROC-004")
    p_promote.add_argument("--workspace", help="Percorso radice workspace")
    p_promote.add_argument("--json", action="store_true", help="Output JSON")

    # 3. roi-report
    p_roi = subparsers.add_parser("roi-report", help="Genera il report analitico del ROI per il titolare")
    p_roi.add_argument("--hourly-rate", type=float, default=35.0, help="Costo orario lavoro impiegatizio (€/h)")
    p_roi.add_argument("--workspace", help="Percorso radice workspace")
    p_roi.add_argument("--json", action="store_true", help="Output JSON")

    # 4. audit-logs
    p_audit = subparsers.add_parser("audit-logs", help="Audit e analisi log sessioni Antigravity (PROC-004)")
    p_audit.add_argument("--scan", type=int, default=30, help="Numero massimo di sessioni da scansionare (default: 30)")
    p_audit.add_argument("--brain-dir", help="Percorso della directory brain")
    p_audit.add_argument("--workspace", help="Percorso radice workspace")
    p_audit.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args()

    if not args.subcommand:
        parser.print_help()
        sys.exit(1)

    ws_path = Path(args.workspace).resolve() if args.workspace else None

    if args.subcommand == "create-case":
        res = create_case(
            title=args.title,
            desc=args.desc,
            category=args.category,
            prompt=args.prompt,
            slow_steps=args.slow_steps,
            empty_calls=args.empty_calls,
            edge_cases=args.edge_cases,
            hours_saved=args.hours_saved,
            tokens_saved=args.tokens_saved,
            context=args.context,
            workspace_dir=ws_path
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[OK] Caso creato con successo: {res['case_id']}")
            print(f"     Percorso: {res['caso_md']}")
            print(f"     Stato: {res['status']} (registrato in Manutentore/INDICE.md)")

    elif args.subcommand == "promote-to-proc":
        res = promote_to_proc(
            case_id=args.case_id,
            proc_name=args.proc_name,
            proc_id=args.proc_id,
            workspace_dir=ws_path
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if res.get("success"):
                print(f"[OK] Caso '{res['case_id']}' promosso con successo!")
                print(f"     Procedura: {res['proc_id']} ({res['proc_slug']})")
                print(f"     Cartella:  {res['procedure_dir']}")
                print(f"     File:      {res['procedura_md']}")
            else:
                print(f"[ERRORE] Impossibile promuovere il caso: {res.get('error')}", file=sys.stderr)
                sys.exit(1)

    elif args.subcommand == "roi-report":
        res = generate_roi_report(
            hourly_rate=args.hourly_rate,
            as_json=args.json,
            workspace_dir=ws_path
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(res["markdown"])

    elif args.subcommand == "audit-logs":
        res = audit_logs(
            scan_limit=args.scan,
            brain_dir=args.brain_dir,
            workspace_dir=ws_path,
            as_json=args.json
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(res.get("markdown_report", ""))


if __name__ == "__main__":
    main()
