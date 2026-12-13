#!/usr/bin/env python3
"""
Motore Deterministico di Sincronizzazione Regole Globali e di Progetto (SYS-002)
Percorso: Procedure/_sistema/SYS-002-sincronizzazione-regole-globali/sincronizza_regole.py

Funzionamento:
1. Risolve in modo canonico la root Engine (<ENGINE_ROOT>) e la root Utente (<USER_ROOT>)
   tramite tools/workspace_paths.py (Dual-Repo Fratelli + fallback ./utente/).
2. Scarica AGENTS.md globale dalla cartella live di Google Drive e lo adatta per la Sandbox Linux
   salvandolo in remote_config/AGENTS_REMOTE_GLOBAL.md.
3. Legge AGENTS.md di progetto dalla radice del repository Engine e lo adatta per la Sandbox Linux
   salvandolo in remote_config/AGENTS_REMOTE_PROJECT.md, gestendo la configurazione Dual-Repo Fratelli
   (dove l'AGENTS.md del repo utente fratello è già caricato automaticamente da Antigravity) senza
   rompere il fallback ./utente/.
4. Genera i file SKILL.md per le due System Skills ('global-agent-rules' e 'project-agent-rules')
   inserendo l'intero contenuto delle regole direttamente nel campo 'description' del frontmatter YAML,
   così che vengano iniettate nativamente nel System Prompt (<skills>) di ogni nuovo agente a Turno 0.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

# Forza ANTIGRAVITY_APP_DATA_DIR su /tmp/antigravity per evitare errori chmod su mount 9p
os.environ["ANTIGRAVITY_APP_DATA_DIR"] = "/tmp/antigravity"

_FALLBACK_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../.."))
if _FALLBACK_REPO_ROOT not in sys.path:
    sys.path.insert(0, _FALLBACK_REPO_ROOT)

try:
    from tools.workspace_paths import (
        get_engine_root,
        get_user_root,
        is_external_user_repo,
    )
except ImportError:
    def get_engine_root() -> Path:
        return Path(_FALLBACK_REPO_ROOT)

    def get_user_root(engine_root: Path | None = None) -> Path:
        base = Path(engine_root) if engine_root is not None else Path(_FALLBACK_REPO_ROOT)
        return base / "utente"

    def is_external_user_repo(engine_root: Path | None = None) -> bool:
        return False

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config_sync.json")
TMP_DOWNLOAD_FILE = "/tmp/sys002_agents_master.md"


def resolve_repo_root() -> str:
    """Risolve la root canonica dell'Engine tramite tools.workspace_paths con fallback relativo."""
    try:
        return str(get_engine_root())
    except Exception:
        return _FALLBACK_REPO_ROOT


def apply_path_replacements(text: str, config: dict) -> str:
    """Applica le sostituzioni di percorsi configurate in config_sync.json e normalizza i separatori POSIX."""
    adaptations = config.get("adaptations", {})
    result = text
    for repl in adaptations.get("path_replacements", []):
        s = repl["search"]
        r = repl["replace"]
        if repl.get("is_regex", False):
            result = re.sub(s, r, result, flags=re.IGNORECASE)
        else:
            result = result.replace(s, r)
    # Normalizza eventuali backslash residui nei sottopercorsi convertiti in /home/antigravity/...
    result = re.sub(
        r"(/home/antigravity/[^\s`\"'<>|)\]]+)",
        lambda m: m.group(1).replace("\\", "/"),
        result,
    )
    return result


def run_command(cmd):
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return res.stdout.strip(), res.stderr.strip(), res.returncode


def load_config(config_path):
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"File di configurazione non trovato: {config_path}")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def find_master_file_id(config):
    live_id = config.get("drive_folders", {}).get("live_config_id")
    backup_id = config.get("drive_folders", {}).get("backup_suite_id")
    last_err = ""

    # 1. Cerca nella cartella live
    if live_id:
        out, err, code = run_command(f"gdrive readonly ls {live_id}")
        if code == 0:
            for line in out.splitlines():
                if "AGENTS" in line and ".md" in line:
                    parts = line.split()
                    if parts:
                        return parts[0], "Cartella Live (.gemini/config su Drive)"
        else:
            last_err = f"gdrive error su cartella live ({live_id}): {err}"

    # 2. Fallback su backup_id
    if backup_id:
        out, err, code = run_command(f"gdrive readonly ls {backup_id}")
        if code == 0:
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and ("global_config" in line or "file configurazione locali" in line):
                    sub_out, serr, scode = run_command(f"gdrive readonly ls {parts[0]}")
                    if scode == 0:
                        for sline in sub_out.splitlines():
                            if "AGENTS" in sline and ".md" in sline:
                                return sline.split()[0], f"Cartella Backup '{parts[1]}'"
                    else:
                        last_err = f"gdrive error su sottocartella ({parts[0]}): {serr}"
        else:
            last_err = f"gdrive error su backup_id ({backup_id}): {err}"

    return None, f"File AGENTS.md non individuato su Google Drive. {last_err}".strip()


def adapt_content(content, config):
    """Adatta il file AGENTS.md globale (proveniente da Windows/Drive) per la Sandbox Linux Remota."""
    adapted = content.replace("\r\n", "\n")
    adaptations = config.get("adaptations", {})

    # 1. Applica prima le sostituzioni di percorsi e comandi da config_sync.json sul testo grezzo
    adapted = apply_path_replacements(adapted, config)

    for repl in adaptations.get("command_replacements", []):
        adapted = adapted.replace(repl["search"], repl["replace"])

    # 2. Sostituisce l'intestazione iniziale con quella specifica per l'iniezione nel System Prompt Linux
    repo_root = resolve_repo_root()
    target_global_rel = config.get("local_paths", {}).get("target_global_agents", "remote_config/AGENTS_REMOTE_GLOBAL.md")
    if repo_root.startswith("/"):
        remote_global_display = f"{repo_root.rstrip('/')}/{target_global_rel}"
    else:
        remote_global_display = f"/home/antigravity/<owner>/back-office-agents-suite/{target_global_rel}"

    remote_header = (
        "# REGOLE GLOBALI DI SISTEMA PER L'AGENTE (ANTIGRAVITY — AMBIENTE SANDBOX LINUX REMOTO)\n\n"
        f"> 📍 **Percorso File**: `{remote_global_display}`  \n"
        "> 🐧 **Ambiente Operativo**: Sandbox Linux Debian 12 (Utente non-root `antigravity`, shell predefinita `/bin/bash`, architettura headless).  \n"
        "> 🧠 **INIEZIONE DIRETTA NEL SYSTEM PROMPT**: Queste regole sono GIÀ iniettate integralmente nel tuo System Prompt tramite la descrizione della skill `global-agent-rules`. **NON chiamare `lookup_skill` su `global-agent-rules` e NON leggere `AGENTS.md` o `GEMINI.md` da disco** per non duplicare i token nella finestra di contesto.\n\n"
        "---\n"
    )
    if "---" in adapted:
        adapted = remote_header + adapted.split("---", 1)[1].lstrip("\n")
    else:
        adapted = remote_header + adapted

    # 3. Adatta la Sezione 1 (rimuove Daily Scratch Cache Windows e regole PowerShell sostituendole con quelle Linux)
    linux_section_1 = (
        "## 1. 🛡️ INIEZIONE DIRETTA NEL SYSTEM PROMPT (ZERO FILE READS) & REGOLE SHELL/PYTHON LINUX\n\n"
        "### 1. Regole Già nel System Prompt (Divieto di Lettura Ridondante da Disco)\n"
        "- **Iniezione Nativa a Turno 0**: Nella Sandbox Linux Remota, l'intero contenuto delle Regole Globali (`global-agent-rules`) e delle Regole di Progetto (`project-agent-rules`) è **già iniettato integralmente nel System Prompt (`<skills>`)** di ogni agente e subagente (L1, L2, L3).\n"
        "- **Divieto di Duplicazione nel Contesto**: È **TASSATIVAMENTE VIETATO** leggere `AGENTS.md` o `GEMINI.md` da disco, chiamare `lookup_skill` su `global-agent-rules` / `project-agent-rules`, o creare file `AGENTS_GLOBAL_YYYY-MM-DD.md` in `scratch/`. Qualsiasi lettura da disco duplicherebbe inutilmente le regole nella finestra contestuale.\n\n"
        "### 2. Regole Comandi Bash e Python 3 su Debian Linux\n"
        "1. **Shell Predefinita `/bin/bash` (UTF-8 Nativo)**:\n"
        "   - Non invocare mai sintassi o cmdlet Windows PowerShell (`Get-CimInstance`, `Stop-Process`, `Start-Process`, `Copy-Item`, `Set-Content`, `Invoke-RestMethod`).\n"
        "2. **Script Python Temporanei in `scratch/`**:\n"
        "   - Per script Python non banali (più di 1-2 istruzioni), salvarli in `<appDataDir>/brain/<conversation-id>/scratch/script.py`, eseguirli con `python3` e rimuoverli al termine (`rm -f`).\n"
        "3. **Variabile Ambiente per CLI Google Workspace**:\n"
        "   - Per qualsiasi invocazione alle CLI dei plugin (`gdrive`, `gdocs`, `gsheets`, `gcalendar`), assicurarsi sempre che `ANTIGRAVITY_APP_DATA_DIR=/tmp/antigravity` per evitare errori POSIX `chmod` sul volume condiviso `/shared/user/.gemini`.\n\n"
    )
    adapted = re.sub(
        r"## 1\. 🛡️ GESTIONE FILE PROTETTI.*?(?=---\n+## 2\.)",
        linux_section_1,
        adapted,
        flags=re.DOTALL,
    )

    # 4. Inserisce l'Eccezione di Efficienza Deterministica in Sezione 0 se non già presente
    if "Eccezione di Efficienza Deterministica" not in adapted:
        efficiency_clause = (
            "\n### ⚡ Eccezione di Efficienza Deterministica: Task Atomici e Script di Procedura (Anti-Burocrazia L1)\n"
            "- **Task Deterministici / Procedurali (`Procedure/_sistema/` & `<USER_ROOT>/procedure/`)**: Quando la richiesta dell'utente attiva una procedura standard censita (es. `PROC-001` calendario chitarra, `SYS-002` sincronizzazione regole globali) o consiste in un comando atomico/deterministico, **è vietato creare catene gerarchiche L1 ➔ L2 ➔ L3**. L1 esegue direttamente lo script deterministico con *Zero-Waste Tooling* (oppure delega a un singolo sub-agente rapido `flash`/`inherit` senza intermediari L2).\n"
            "- **Ordine Esplicito dell'Utente**: Se l'utente chiede espressamente a L1 di agire direttamente senza delegare, L1 opera in prima persona.\n"
            "- **Task Complessi / Multi-Modulo**: Per tutti i compiti complessi, architetturali o multi-file, vige tassativamente la gerarchia strutturata L1 ➔ L2 ➔ L3.\n"
        )
        adapted = adapted.replace(
            "### Tolleranza Zero sulle Indagini nel Thread Principale",
            efficiency_clause.lstrip("\n") + "\n### Tolleranza Zero sulle Indagini nel Thread Principale",
            1,
        )

    # 5. Sostituisce tutti gli ordini di rileggere AGENTS.md da disco nei subagenti con il riferimento alle System Skills già iniettate
    no_disk_read_msg = "rispettare rigorosamente le direttive già iniettate nel proprio System Prompt (`global-agent-rules` e `project-agent-rules`, senza rileggere file `AGENTS.md` da disco)"
    adapted = adapted.replace(
        "consultare ed interiorizzare le direttive del file `AGENTS.md` globale (`/home/antigravity/andryxTS/back-office-agents-suite/remote_config/AGENTS_REMOTE_GLOBAL.md`) e del file `AGENTS.md` di progetto",
        no_disk_read_msg,
    )
    adapted = adapted.replace(
        "consultare ed interiorizzare `/home/antigravity/andryxTS/back-office-agents-suite/remote_config/AGENTS_REMOTE_GLOBAL.md` e l'`AGENTS.md` di progetto",
        no_disk_read_msg,
    )
    adapted = adapted.replace(
        "consultare ed interiorizzare /home/antigravity/andryxTS/back-office-agents-suite/remote_config/AGENTS_REMOTE_GLOBAL.md e l'`AGENTS.md` di progetto",
        no_disk_read_msg,
    )
    adapted = re.sub(
        r"consultare ed interiorizzare `?[^`\n]*AGENTS_REMOTE_GLOBAL\.md`? e (?:del file |l')?`?AGENTS\.md`? di progetto",
        no_disk_read_msg,
        adapted,
    )
    adapted = adapted.replace(
        "consultare ed interiorizzare le direttive del file `AGENTS.md` globale e di progetto",
        no_disk_read_msg,
    )
    adapted = adapted.replace(
        "consultare ed interiorizzare `AGENTS.md` globale e di progetto",
        no_disk_read_msg,
    )
    adapted = adapted.replace(
        "Consulta ed interiorizza rigorosamente le direttive contenute nel file AGENTS.md globale (/home/antigravity/andryxTS/back-office-agents-suite/remote_config/AGENTS_REMOTE_GLOBAL.md) e nel file AGENTS.md di progetto prima di procedere.",
        "Rispetta rigorosamente le direttive già iniettate nel tuo System Prompt (global-agent-rules e project-agent-rules, senza rileggere file AGENTS.md o GEMINI.md da disco) prima di procedere.",
    )
    adapted = adapted.replace(
        '(tramite `view_file` o tramite il pattern "Daily Scratch Cache" se protetto)',
        "(tramite `view_file`)",
    )

    return adapted


def collect_user_notifications(user_root: Path) -> Dict[str, str]:
    """Legge i file `<USER_ROOT>/notifiche/*.md` ordinati alfabeticamente (solo se non vuoti)."""
    notifiche_dir = Path(user_root) / "notifiche"
    if not notifiche_dir.is_dir():
        return {}
    collected: Dict[str, str] = {}
    for md_file in sorted(notifiche_dir.glob("*.md"), key=lambda p: p.name.lower()):
        if not md_file.is_file():
            continue
        try:
            content = md_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if content:
            collected[md_file.name] = content
    return collected


def format_notifications_block(notifications: Dict[str, str]) -> str:
    """Formatta il blocco notifiche da iniettare nelle regole di progetto Linux."""
    clean = {
        name: body.strip()
        for name, body in (notifications or {}).items()
        if isinstance(body, str) and body.strip()
    }
    if not clean:
        return "> 🔔 **Notifiche (`notifiche/`)**: nessuna notifica attiva."

    lines = [
        "## 🔔 NOTIFICHE ATTIVE (notifiche/)",
        "",
        "> ⚡ **Istruzione Operativa**: esamina ogni notifica seguente. Se riguarda allineamenti tecnici/procedurali eseguibili in autonomia, gestiscila silenziosamente; se richiede decisioni o input dell'utente, informalo chiaramente. Al termine, svuota i file gestiti con `python3 tools/bacheca_manager.py notify-clear --target <remoto|locale|all>` (e verifica eventuali messaggi/assets sulla bacheca con `python3 tools/bacheca_manager.py list --unread-for remoto`).",
        "",
    ]
    for fname, body in clean.items():
        lines.append(f"### 📄 `notifiche/{fname}`")
        lines.append("")
        lines.append(body)
        lines.append("")
    return "\n".join(lines).rstrip()


def adapt_project_content(
    content,
    config,
    engine_root=None,
    user_root=None,
    external_user_repo=None,
    notifications: Optional[Dict[str, str]] = None,
):
    """
    Adatta il file AGENTS.md di progetto per la Sandbox Linux Remota,
    gestendo l'architettura Dual-Repo Fratelli, il fallback ./utente/
    e l'iniezione delle notifiche attive da `<USER_ROOT>/notifiche/*.md`.
    """
    text = content.replace("\r\n", "\n")

    resolved_engine = Path(engine_root).resolve() if engine_root is not None else get_engine_root()
    resolved_user = Path(user_root).resolve() if user_root is not None else get_user_root(engine_root=resolved_engine)
    if external_user_repo is None:
        is_external = resolved_user != (resolved_engine / "utente").resolve()
    else:
        is_external = bool(external_user_repo)
    user_repo_name = resolved_user.name if is_external else "back-office-utente-<nome>"

    active_notifications = (
        collect_user_notifications(resolved_user)
        if notifications is None
        else {k: v.strip() for k, v in notifications.items() if isinstance(v, str) and v.strip()}
    )
    notifications_block = format_notifications_block(active_notifications)

    # 1. Rimuove l'intestazione locale e il banner di stop fino a "## 🧭 BUSSOLA STRATEGICA" o "## 🌐 ARCHITETTURA HUB & SPOKE DELLE SKILL"
    for marker in ("## 🧭 BUSSOLA STRATEGICA E VISIONE DI PROGETTO", "## 🌐 ARCHITETTURA HUB & SPOKE DELLE SKILL"):
        if marker in text:
            text = text[text.index(marker):]
            break

    # 1b. Applica le sostituzioni di percorsi configurate in config_sync.json
    text = apply_path_replacements(text, config)

    if is_external:
        dual_repo_header_line = (
            f"> 📂 **DUAL-REPO FRATELLI ATTIVO (REMOTO LINUX)**: Repository Engine `{resolved_engine.name}/` "
            f"affiancato al repository utente fratello `{user_repo_name}/` (`<USER_ROOT>` risolto da `tools/workspace_paths.py`). "
            f"In remoto Linux, `{user_repo_name}/AGENTS.md` viene già caricato automaticamente da Antigravity dal secondo repo / workspace utente; "
            f"il fallback locale `./utente/` resta disattivato finché è presente il repo fratello.\n\n"
        )
    else:
        dual_repo_header_line = (
            "> 📂 **FALLBACK `./utente/` ATTIVO (Dual-Repo Fratelli Ready)**: Nessun repository fratello `back-office-utente-<nome>/` "
            "rilevato accanto all'Engine; `<USER_ROOT>` punta al fallback locale `./utente/`. "
            "Se in remoto Linux viene affiancato un repo utente fratello (`/home/antigravity/<owner>/back-office-utente-<nome>/`), "
            "il suo `AGENTS.md` viene caricato automaticamente da Antigravity dal secondo repo / workspace utente.\n\n"
        )

    remote_proj_header = (
        "# REGOLE DI PROGETTO: BACK-OFFICE AGENTS SUITE (AMBIENTE SANDBOX LINUX REMOTO)\n\n"
        "> 🧠 **INIEZIONE DIRETTA NEL SYSTEM PROMPT**: Queste regole di progetto (adattate da `AGENTS.md`) sono GIÀ iniettate integralmente nel tuo System Prompt tramite la descrizione della skill `project-agent-rules`. **NON chiamare `lookup_skill` su `project-agent-rules` e NON leggere `AGENTS.md` o `GEMINI.md` da disco.**  \n"
        "> 🐧 **MODALITÀ HEADLESS LINUX**: In questa sandbox remota sono disattivate tutte le meccaniche desktop GUI Windows (nessun demone locale `:3016`, `:3055`, nessuno script AutoHotkey `.ahk`, nessuna finestra docked `open_doc.py` / `open_doc_window.ahk`, nessun `schtasks` Windows e nessun link `http://127.0.0.1`). Opera esclusivamente tramite i motori Python 3 headless (`tools/*.py`, `python-docx`, `openpyxl`, `pymupdf`, `gmail_tool.py`, `email_tool.py`, `calendar_tool.py`), gli script deterministici in `Procedure/_sistema/` e `<USER_ROOT>/procedure/`, e le CLI Google pre-autenticate (`gdocs`, `gsheets`, `gcalendar`, `gdrive` con `ANTIGRAVITY_APP_DATA_DIR=/tmp/antigravity`).  \n"
        + dual_repo_header_line
    )
    if active_notifications:
        remote_proj_header += "---\n\n" + notifications_block + "\n\n---\n\n"
    else:
        remote_proj_header += notifications_block + "\n\n---\n\n"

    # 2. Rimuove eventuale Sezione 3 legacy puramente Windows AHK ("### 3. 🥉 Visualizzazione Google Docs In-IDE: Frameless Docked Overlay")
    text = re.sub(
        r"### 3\. 🥉 Visualizzazione Google Docs In-IDE.*?(?=### 4\.)",
        "",
        text,
        flags=re.DOTALL,
    )

    # 3. Nella sezione REGOLE OPERATIVE, sostituisce i punti specifici per demoni Windows (:3016/:3055) fino a Gestione Sicura Email con la regola unificata Linux Headless
    remote_rules_2_to_7 = (
        "2. 🐧 **Operatività Headless su Documenti e Cloud (Senza Demoni Windows `:3016` / `:3055`)**:\n"
        "   - **Documenti Office Locali (`.docx`, `.xlsx`, `.pdf`), FatturaPA (`.xml`, `.p7m`), SQLite (`.sqlite`) e SEPA (`pain.001`)**: manipolazione programmatica diretta tramite Python 3 (`tools/*.py` e `docx_preview_sidecar/universal_*_engine.py`). Non avviare server `:3016` né `schtasks`.\n"
        "   - **Google Docs, Sheets, Slides, Drive**: usa direttamente le CLI ufficiali pre-autenticate (`gdocs`, `gsheets`, `gslides`, `gdrive`) con `ANTIGRAVITY_APP_DATA_DIR=/tmp/antigravity`. Non avviare server `:3016` né `docs_sidecar.py` (`:3055`).\n"
        "   - **Presentazione Output all'Utente**: mostra i risultati direttamente in chat, tramite link diretti ai documenti Google Cloud o generando Artifacts dedicati (`.md` / `.html`).\n"
    )
    text = re.sub(
        r"2\. \*\*Priorità Unified Back-Office Suite.*?(?=\d+\. 📧 \*\*Gestione Sicura Email)",
        remote_rules_2_to_7,
        text,
        flags=re.DOTALL,
    )

    # 4. Gestisce il riferimento utente @[Profilo e Procedure Utente](utente/AGENTS.md) in base alla modalità Dual-Repo vs Fallback
    if is_external:
        dual_repo_user_note = (
            f"> 👤 **Profilo e Procedure Utente (Dual-Repo Fratelli — `{user_repo_name}/`)**: "
            f"il file `AGENTS.md` del repository utente fratello `{user_repo_name}/` è già caricato automaticamente da Antigravity "
            f"dal secondo repo / workspace utente; i riferimenti `<USER_ROOT>` puntano a `{user_repo_name}/` (fallback `./utente/` non attivo)."
        )
        text = text.replace("@[Profilo e Procedure Utente](utente/AGENTS.md)", dual_repo_user_note)

    # 5. Adatta i comandi python -> python3
    text = text.replace("python calendar_tool.py", "python3 calendar_tool.py")
    text = text.replace("python tools/", "python3 tools/")

    return remote_proj_header + text


adapt_project_agents_for_linux = adapt_project_content


def build_skill_markdown(skill_name, rules_content, title):
    """
    Costruisce il file SKILL.md inserendo l'intero contenuto di rules_content
    nella proprietà 'description: |' del frontmatter YAML, sanitizzando i separatori '---'
    e le righe vuote affinché il parser di Antigravity inietti il 100% del testo nel System Prompt (<skills>).
    """
    lines = []
    for line in rules_content.splitlines():
        cleaned = line.replace("---", "===")
        if cleaned.strip() == "":
            lines.append("  .")
        else:
            lines.append("  " + cleaned)

    indented_desc = "\n".join(lines)
    return (
        f"---\n"
        f"name: {skill_name}\n"
        f"description: |\n"
        f"{indented_desc}\n"
        f"---\n\n"
        f"# {title}\n\n"
        f"Tutte le regole di `{skill_name}` sono già iniettate integralmente nel campo `description` "
        f"di questa skill all'interno del System Prompt (`<skills>`). Non è necessario eseguire `lookup_skill`.\n"
    )


def write_skill_files(repo_root, config, skill_name, skill_md_content):
    """Salva SKILL.md sia in remote_config/system_skills/<skill_name> sia (se già registrata) in /shared/user/.gemini/skills/<skill_name>."""
    sys_skills_rel = config.get("local_paths", {}).get("system_skills_dir", "remote_config/system_skills")
    local_skill_dir = os.path.join(repo_root, sys_skills_rel, skill_name)
    os.makedirs(local_skill_dir, exist_ok=True)
    local_skill_file = os.path.join(local_skill_dir, "SKILL.md")
    with open(local_skill_file, "w", encoding="utf-8") as f:
        f.write(skill_md_content)

    shared_base = config.get("local_paths", {}).get("shared_skills_dir", "/shared/user/.gemini/skills")
    shared_skill_file = os.path.join(shared_base, skill_name, "SKILL.md")
    if os.path.exists(shared_skill_file):
        try:
            with open(shared_skill_file, "w", encoding="utf-8") as f:
                f.write(skill_md_content)
        except OSError:
            pass

    return local_skill_dir


def sync_skills(config, repo_root=None):
    updated = []
    live_id = config.get("drive_folders", {}).get("live_config_id")
    repo_root = repo_root or resolve_repo_root()
    skills_rel = config.get("local_paths", {}).get("skills_dir", "remote_config/skills")
    skills_base = os.path.join(repo_root, skills_rel)

    out, _, code = run_command(f"gdrive readonly ls {live_id}")
    if code != 0:
        return updated

    skills_folder_id = None
    for line in out.splitlines():
        if "skills" in line and "folder" in line:
            parts = line.split()
            if parts:
                skills_folder_id = parts[0]
                break

    if not skills_folder_id:
        return updated

    out, _, code = run_command(f"gdrive readonly ls {skills_folder_id}")
    if code != 0:
        return updated

    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and "folder" in line:
            sf_id = parts[0]
            sf_name = parts[1]
            target_sub = os.path.join(skills_base, sf_name)
            os.makedirs(target_sub, exist_ok=True)
            target_md = os.path.join(target_sub, "SKILL.md")

            sub_out, _, scode = run_command(f"gdrive readonly ls {sf_id}")
            if scode == 0:
                for s_line in sub_out.splitlines():
                    if "SKILL" in s_line and ".md" in s_line:
                        skill_file_id = s_line.split()[0]
                        tmp_skill = f"/tmp/sys002_skill_{sf_name}.md"
                        run_command(f"gdrive readonly download {skill_file_id} --out {tmp_skill}")
                        if os.path.exists(tmp_skill):
                            with open(tmp_skill, "r", encoding="utf-8", errors="replace") as f:
                                new_s = f.read()
                            old_s = ""
                            if os.path.exists(target_md):
                                with open(target_md, "r", encoding="utf-8", errors="replace") as f:
                                    old_s = f.read()
                            if new_s != old_s:
                                with open(target_md, "w", encoding="utf-8") as f:
                                    f.write(new_s)
                                updated.append(sf_name)
                            os.remove(tmp_skill)
    return updated


def main():
    parser = argparse.ArgumentParser(description="SYS-002: Sincronizzazione Regole Globali e di Progetto -> System Skills")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Percorso al file config_sync.json")
    parser.add_argument("--json", action="store_true", help="Emette il report in formato JSON su stdout")
    parser.add_argument("--skills", action="store_true", help="Sincronizza anche la cartella skills/ da Drive")
    parser.add_argument("--project-only", action="store_true", help="Sincronizza esclusivamente le regole di progetto da AGENTS.md locale senza interrogare Google Drive")
    parser.add_argument("--pull-user", action="store_true", help="Esegue best-effort git pull --ff-only sul repo utente fratello prima di generare project-agent-rules")
    parser.add_argument("--force", action="store_true", help="Forza la riscrittura anche se gli hash coincidono")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except Exception as e:
        sys.stderr.write(f"Errore caricamento configurazione: {e}\n")
        sys.exit(1)

    repo_root = resolve_repo_root()
    engine_path = Path(repo_root)
    user_path = get_user_root(engine_root=engine_path)
    external_user = is_external_user_repo(engine_root=engine_path)

    pull_user_status = {"requested": bool(args.pull_user), "executed": False, "detail": "skipped"}
    if args.pull_user and external_user and (user_path / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(user_path), "pull", "--ff-only"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            pull_user_status = {
                "requested": True,
                "executed": proc.returncode == 0,
                "returncode": proc.returncode,
                "detail": (proc.stdout or proc.stderr or "").strip(),
            }
        except Exception as exc:
            pull_user_status = {"requested": True, "executed": False, "detail": str(exc)}

    # --- PARTE 1: REGOLE GLOBALI DA GOOGLE DRIVE ---
    global_modified = False
    global_hash = ""
    file_id = ""
    source_name = "skipped (--project-only)"
    target_global_rel = config.get("local_paths", {}).get("target_global_agents", "remote_config/AGENTS_REMOTE_GLOBAL.md")
    target_global_abs = os.path.join(repo_root, target_global_rel)
    global_skill_name = config.get("skill_names", {}).get("global_rules", "global-agent-rules")
    sys_skills_rel = config.get("local_paths", {}).get("system_skills_dir", "remote_config/system_skills")
    global_skill_dir = os.path.join(repo_root, sys_skills_rel, global_skill_name)

    if not args.project_only:
        file_id, source_name = find_master_file_id(config)
        if not file_id:
            sys.stderr.write(f"Errore ricerca file: {source_name}\n")
            sys.exit(1)

        _, err, code = run_command(f"gdrive readonly download {file_id} --out {TMP_DOWNLOAD_FILE}")
        if code != 0 or not os.path.exists(TMP_DOWNLOAD_FILE):
            sys.stderr.write(f"Errore durante il download da Google Drive: {err}\n")
            sys.exit(1)

        with open(TMP_DOWNLOAD_FILE, "r", encoding="utf-8", errors="replace") as f:
            source_raw = f.read()
        if os.path.exists(TMP_DOWNLOAD_FILE):
            os.remove(TMP_DOWNLOAD_FILE)

        adapted_global = adapt_content(source_raw, config)
        global_hash = hashlib.sha256(adapted_global.encode("utf-8")).hexdigest()

        os.makedirs(os.path.dirname(target_global_abs), exist_ok=True)

        current_global_hash = ""
        if os.path.exists(target_global_abs):
            with open(target_global_abs, "r", encoding="utf-8", errors="replace") as f:
                current_global_hash = hashlib.sha256(f.read().encode("utf-8")).hexdigest()

        if args.force or global_hash != current_global_hash:
            with open(target_global_abs, "w", encoding="utf-8") as f:
                f.write(adapted_global)
            global_modified = True

        global_skill_md = build_skill_markdown(global_skill_name, adapted_global, "Global Agent Rules (Sandbox Linux)")
        global_skill_dir = write_skill_files(repo_root, config, global_skill_name, global_skill_md)
    elif os.path.exists(target_global_abs):
        with open(target_global_abs, "r", encoding="utf-8", errors="replace") as f:
            global_hash = hashlib.sha256(f.read().encode("utf-8")).hexdigest()

    # --- PARTE 2: REGOLE DI PROGETTO DA AGENTS.md LOCALE ---
    source_proj_rel = config.get("local_paths", {}).get("source_project_agents", "AGENTS.md")
    source_proj_abs = os.path.join(repo_root, source_proj_rel)
    if not os.path.exists(source_proj_abs):
        sys.stderr.write(f"Errore: file di progetto {source_proj_abs} non trovato.\n")
        sys.exit(1)

    with open(source_proj_abs, "r", encoding="utf-8", errors="replace") as f:
        proj_raw = f.read()

    active_notifications = collect_user_notifications(user_path)
    adapted_proj = adapt_project_content(
        proj_raw,
        config,
        engine_root=engine_path,
        user_root=user_path,
        external_user_repo=external_user,
        notifications=active_notifications,
    )
    proj_hash = hashlib.sha256(adapted_proj.encode("utf-8")).hexdigest()

    target_proj_rel = config.get("local_paths", {}).get("target_project_agents", "remote_config/AGENTS_REMOTE_PROJECT.md")
    target_proj_abs = os.path.join(repo_root, target_proj_rel)
    os.makedirs(os.path.dirname(target_proj_abs), exist_ok=True)

    current_proj_hash = ""
    if os.path.exists(target_proj_abs):
        with open(target_proj_abs, "r", encoding="utf-8", errors="replace") as f:
            current_proj_hash = hashlib.sha256(f.read().encode("utf-8")).hexdigest()

    proj_modified = False
    if args.force or proj_hash != current_proj_hash:
        with open(target_proj_abs, "w", encoding="utf-8") as f:
            f.write(adapted_proj)
        proj_modified = True

    proj_skill_name = config.get("skill_names", {}).get("project_rules", "project-agent-rules")
    proj_skill_md = build_skill_markdown(proj_skill_name, adapted_proj, "Project Agent Rules — Back-Office Suite (Sandbox Linux)")
    proj_skill_dir = write_skill_files(repo_root, config, proj_skill_name, proj_skill_md)

    # --- PARTE 3: SKILL AUSILIARIE DA DRIVE (OPZIONALE) ---
    updated_skills = []
    if args.skills:
        updated_skills = sync_skills(config, repo_root=repo_root)

    any_modified = global_modified or proj_modified

    if args.json:
        result = {
            "status": "success",
            "modified": any_modified,
            "global_modified": global_modified,
            "project_modified": proj_modified,
            "engine_root": str(engine_path),
            "user_root": str(user_path),
            "is_external_user_repo": external_user,
            "pull_user": pull_user_status,
            "active_notifications": list(active_notifications.keys()),
            "source_drive": source_name,
            "file_id": file_id,
            "global_hash": global_hash,
            "project_hash": proj_hash,
            "target_global_file": target_global_abs,
            "target_project_file": target_proj_abs,
            "global_skill_dir": global_skill_dir,
            "project_skill_dir": proj_skill_dir,
            "updated_skills": updated_skills,
        }
        print(json.dumps(result, indent=2, ensure_ascii=False))
        sys.exit(0)

    status_label = "MODIFICHE APPLICATE" if any_modified else "GIÀ ALLINEATO"

    print("```text")
    print("🔄 SINCRONIZZAZIONE REGOLE GLOBALI & DI PROGETTO (SYS-002)")
    print(f"Stato Complessivo: {status_label}")
    print(f"1. Regole Globali ({global_skill_name}): {'AGGIORNATE' if global_modified else 'GIÀ ALLINEATE'} (da {source_name})")
    print(f"2. Regole Progetto ({proj_skill_name}): {'AGGIORNATE' if proj_modified else 'GIÀ ALLINEATE'} (da {source_proj_rel})")
    if updated_skills:
        print(f"Skill ausiliarie aggiornate: {', '.join(updated_skills)}")
    elif args.skills:
        print("Skill ausiliarie verificate: tutte allineate.")
    print("```\n")

    print("### 📌 Note Interne e Dettagli di Iniezione System Prompt:")
    print(f"- **Skill Global Rules (`{global_skill_name}`)**: pronta in `{global_skill_dir}` (SHA-256: `{global_hash[:12]}...`)")
    print(f"- **Skill Project Rules (`{proj_skill_name}`)**: pronta in `{proj_skill_dir}` (SHA-256: `{proj_hash[:12]}...`)")
    print(f"- **AZIONE AGENTE OBBLIGATORIA**: Invoca ora `save_skill(skill_dir=\"{global_skill_dir}\", overwrite=True)` e `save_skill(skill_dir=\"{proj_skill_dir}\", overwrite=True)` per registrare le descrizioni aggiornate nel System Prompt dei prossimi agenti.")
    sys.exit(0)


if __name__ == "__main__":
    main()
