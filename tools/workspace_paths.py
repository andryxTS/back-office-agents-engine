#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/workspace_paths.py
------------------------
Resolver canonico dei percorsi per l'architettura Engine + Utente
(monorepo `utente/` e Dual-Repo Fratelli `back-office-utente*`).

Utilizza esclusivamente la libreria standard Python.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional


class LocalMountUnavailableError(RuntimeError):
    """Sollevata quando uno schema URI locale (`work://`, `nas://`) non è configurato sulla macchina."""

    def __init__(self, mount: str, uri: str = "", message: str = ""):
        self.mount = mount
        self.uri = uri
        self.code = "unavailable_on_remote"
        detail = message or (
            f"Mount locale '{mount}://' non configurato su questa macchina "
            f"(imposta BACKOFFICE_{mount.upper()}_DIR o config/local_machine.json; unavailable_on_remote)."
        )
        super().__init__(detail)


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


_SIBLING_USER_PREFIX = "back-office-utente"
_USER_MARKERS_FIRST_PASS = (
    Path(".backoffice-user.json"),
    Path("procedure") / "INDICE_UTENTE.md",
    Path("config") / "profilo_azienda.json",
)
_USER_MARKER_SECOND_PASS = Path(".backoffice-user.json")
_WORKSPACE_PIN_FILENAME = ".backoffice_workspace.json"


def get_engine_root() -> Path:
    """
    Restituisce la root del repository Engine.

    Rispetta la variabile d'ambiente `BACKOFFICE_ENGINE_DIR` se impostata
    e corrispondente a una directory esistente; altrimenti usa la root del
    repository corrente (`Path(__file__).resolve().parent.parent`).
    """
    env_engine = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_engine:
        candidate = Path(env_engine).expanduser()
        if candidate.is_dir():
            return candidate.resolve()
    return Path(__file__).resolve().parent.parent


def _resolve_engine(engine_root: Path | str | None = None) -> Path:
    """Normalizza `engine_root` o risolve il default tramite `get_engine_root()`."""
    if engine_root is not None:
        return Path(engine_root).expanduser().resolve()
    return get_engine_root()


def _read_pin_user_root(engine: Path) -> Optional[Path]:
    """Legge l'eventuale file locale `.backoffice_workspace.json` dentro `engine`."""
    pin_file = engine / _WORKSPACE_PIN_FILENAME
    if not pin_file.is_file():
        return None
    try:
        data = json.loads(pin_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None

    raw_val = data.get("user_root") or data.get("user_dir")
    if not isinstance(raw_val, str) or not raw_val.strip():
        return None

    candidate = Path(raw_val.strip()).expanduser()
    if not candidate.is_absolute():
        candidate = engine / candidate
    if candidate.is_dir():
        return candidate.resolve()
    return None


def _has_any_marker(directory: Path, markers: tuple[Path, ...]) -> bool:
    """Verifica se la directory contiene almeno uno dei file marker indicati."""
    return any((directory / marker).is_file() for marker in markers)


def get_user_root(engine_root: Path | None = None) -> Path:
    """
    Risolve la root dei dati e delle procedure utente secondo l'ordine canonico:
    1. Variabile d'ambiente `BACKOFFICE_USER_DIR` (se impostata e `.is_dir()`).
    2. Pin locale non tracciato `.backoffice_workspace.json` dentro `engine_root`
       (`"user_root"` o `"user_dir"`, relativo a `engine_root` o assoluto).
    3. Cartelle sorelle di `engine_root` (`engine.parent`), ordinate
       deterministicamente per nome lowercase:
       - prima passa: nome che inizia con `back-office-utente` e contiene almeno
         uno dei marker (`.backoffice-user.json`, `procedure/INDICE_UTENTE.md`,
         `config/profilo_azienda.json`);
       - seconda passa: prima cartella sorella diversa da `engine` che contiene
         `.backoffice-user.json`.
    4. Fallback retrocompatibile: `engine / "utente"`.
    """
    env_user = os.environ.get("BACKOFFICE_USER_DIR", "").strip()
    if env_user:
        candidate = Path(env_user).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

    engine = _resolve_engine(engine_root)

    pinned = _read_pin_user_root(engine)
    if pinned is not None:
        return pinned

    parent_dir = engine.parent
    if parent_dir != engine and parent_dir.is_dir():
        try:
            siblings = sorted(
                (p for p in parent_dir.iterdir() if p.is_dir() and p.resolve() != engine),
                key=lambda p: p.name.lower(),
            )
        except OSError:
            siblings = []

        for sibling in siblings:
            if sibling.name.lower().startswith(_SIBLING_USER_PREFIX) and _has_any_marker(
                sibling, _USER_MARKERS_FIRST_PASS
            ):
                return sibling.resolve()

        for sibling in siblings:
            if (sibling / _USER_MARKER_SECOND_PASS).is_file():
                return sibling.resolve()

    grandparent = engine.parent.parent
    if (
        grandparent != engine.parent
        and grandparent.is_dir()
        and (
            grandparent.as_posix() == "/home/antigravity"
            or os.environ.get("BACKOFFICE_SCAN_COUSINS", "").strip() == "1"
        )
    ):
        try:
            owner_dirs = sorted(
                (p for p in grandparent.iterdir() if p.is_dir() and p.resolve() != engine.parent.resolve()),
                key=lambda p: p.name.lower(),
            )
        except OSError:
            owner_dirs = []

        for owner_dir in owner_dirs:
            try:
                children = sorted(
                    (p for p in owner_dir.iterdir() if p.is_dir()),
                    key=lambda p: p.name.lower(),
                )
            except OSError:
                children = []

            for child in children:
                if child.name.lower().startswith(_SIBLING_USER_PREFIX) and _has_any_marker(
                    child, _USER_MARKERS_FIRST_PASS
                ):
                    return child.resolve()

            for child in children:
                if (child / _USER_MARKER_SECOND_PASS).is_file():
                    return child.resolve()

    return (engine / "utente").resolve()


def is_external_user_repo(engine_root: Path | None = None) -> bool:
    """Restituisce `True` se la root utente risolta è esterna a `engine_root / "utente"`."""
    engine = _resolve_engine(engine_root)
    return get_user_root(engine_root=engine).resolve() != (engine / "utente").resolve()


def _resolve_user_base(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Normalizza `user_root` se esplicito, altrimenti usa `get_user_root(engine_root)`."""
    if user_root is not None:
        return Path(user_root).expanduser().resolve()
    return get_user_root(engine_root=engine_root)


# ---------------------------------------------------------------------------
# Helper sottodirectory utente
# ---------------------------------------------------------------------------

def get_user_config_dir(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce la directory `config/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "config"


def get_user_procedure_dir(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce la directory `procedure/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "procedure"


def get_user_auto_procedures_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `procedure/auto/` (procedure auto-apprese APROC-xxx) della root utente."""
    return get_user_procedure_dir(user_root=user_root, engine_root=engine_root) / "auto"


def get_indice_auto_md(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `procedure/auto/INDICE_AUTO.md`."""
    return get_user_auto_procedures_dir(user_root=user_root, engine_root=engine_root) / "INDICE_AUTO.md"


def get_auto_proc_staging_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory isolata e temporanea `runtime/auto_proc_staging/` (gitignored, mai in contesto LLM)."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "auto_proc_staging"


def get_optimizer_state_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso del cursore incrementale `runtime/optimizer_state.json` (gitignored)."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "optimizer_state.json"


def get_optimizer_workpack_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso del workpack temporaneo `runtime/optimizer_workpack.json` (gitignored)."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "optimizer_workpack.json"


def get_antigravity_update_state_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso dello stato del promemoria aggiornamenti `runtime/antigravity_update_state.json` (gitignored)."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "antigravity_update_state.json"


def get_engine_proposals_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la cartella locale dei bundle di proposte Engine `<USER_ROOT>/manutentore/engine_proposals/`."""
    return get_user_manutentore_dir(user_root=user_root, engine_root=engine_root) / "engine_proposals"


def get_maintainer_proposals_inbox_dir(
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la cartella inbox lato manutentore `<ENGINE_ROOT>/Manutentore/engine_proposals_inbox/` (gitignored)."""
    return _resolve_engine(engine_root=engine_root) / "Manutentore" / "engine_proposals_inbox"


def get_user_manutentore_dir(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce la directory `manutentore/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "manutentore"


def get_user_data_dir(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce la directory `data/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "data"


def get_user_backups_dir(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce la directory `backups/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "backups"


def get_notifiche_dir(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce la directory `notifiche/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "notifiche"


def get_user_archivi_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `archivi/` della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "archivi"


def get_runtime_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `runtime/` (non tracciata su Git) della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "runtime"


def get_bozze_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `runtime/bozze_email/` della root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "bozze_email"


def get_inbox_telegram_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `runtime/inbox_telegram/` della root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "inbox_telegram"


def get_indices_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `data/indices/` (indici rigenerabili, non tracciati) della root utente."""
    return get_user_data_dir(user_root=user_root, engine_root=engine_root) / "indices"


def get_user_memory_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `memory/` (tracciata su Git nel repo utente) della root utente."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "memory"


def get_user_video_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce la directory `video/` (brand identity e custom format, tracciata su Git nel repo utente)."""
    return _resolve_user_base(user_root=user_root, engine_root=engine_root) / "video"


# ---------------------------------------------------------------------------
# Resolver file specifici utente
# ---------------------------------------------------------------------------

def get_profilo_azienda_json(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `config/profilo_azienda.json`."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "profilo_azienda.json"


def get_profilo_azienda_md(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `config/PROFILO_AZIENDA.md`."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "PROFILO_AZIENDA.md"


def get_memo_md(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `config/MEMO.md`."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "MEMO.md"


def get_telegram_users_json(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `config/telegram_users.json`."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "telegram_users.json"


def get_notifica_locale_md(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `notifiche/notifica_bacheca_agente_locale.md`."""
    return (
        get_notifiche_dir(user_root=user_root, engine_root=engine_root)
        / "notifica_bacheca_agente_locale.md"
    )


def get_notifica_remoto_md(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `notifiche/notifica_bacheca_agente_remoto.md`."""
    return (
        get_notifiche_dir(user_root=user_root, engine_root=engine_root)
        / "notifica_bacheca_agente_remoto.md"
    )


def get_segnalazioni_pendenti_json(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `manutentore/SEGNALAZIONI_PENDENTI.json`."""
    return get_user_manutentore_dir(user_root=user_root, engine_root=engine_root) / "SEGNALAZIONI_PENDENTI.json"


def get_nas_search_index_db(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso canonico di `data/indices/nas_search_index.sqlite`."""
    return get_indices_dir(user_root=user_root, engine_root=engine_root) / "nas_search_index.sqlite"


def get_memory_timeline_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso canonico di `memory/timeline.json`."""
    return get_user_memory_dir(user_root=user_root, engine_root=engine_root) / "timeline.json"


def get_memory_knowledge_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso canonico di `memory/knowledge.json`."""
    return get_user_memory_dir(user_root=user_root, engine_root=engine_root) / "knowledge.json"


def get_memory_episodes_archive_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso canonico di `memory/episodes_archive.jsonl`."""
    return get_user_memory_dir(user_root=user_root, engine_root=engine_root) / "episodes_archive.jsonl"


def get_memory_index_db(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso canonico di `data/indices/memory_index.sqlite`."""
    return get_indices_dir(user_root=user_root, engine_root=engine_root) / "memory_index.sqlite"


def get_archivio_backoffice_db(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `data/archivio_backoffice.sqlite`."""
    return get_user_data_dir(user_root=user_root, engine_root=engine_root) / "archivio_backoffice.sqlite"


def get_kross_booking_db(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `data/kross_booking.sqlite` nella root utente."""
    return get_user_data_dir(user_root=user_root, engine_root=engine_root) / "kross_booking.sqlite"


def get_kross_config_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/kross_booking.json` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "kross_booking.json"


def get_kross_exports_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `runtime/kross_exports/` nella root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "kross_exports"


def get_nextcloud_config_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/nextcloud.json` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "nextcloud.json"


def get_nextcloud_downloads_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `runtime/nextcloud_downloads/` nella root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "nextcloud_downloads"


def get_studio_agenda_db(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `data/studio_agenda.sqlite` nella root utente."""
    return get_user_data_dir(user_root=user_root, engine_root=engine_root) / "studio_agenda.sqlite"


def get_studio_agenda_config_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/studio_agenda.json` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "studio_agenda.json"


def get_studio_agenda_adapters_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/studio_agenda_adapters/` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "studio_agenda_adapters"


def get_studio_agenda_exports_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `runtime/studio_agenda_exports/` nella root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "studio_agenda_exports"


def get_studio_agenda_attachments_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `data/studio_agenda_attachments/` nella root utente."""
    return get_user_data_dir(user_root=user_root, engine_root=engine_root) / "studio_agenda_attachments"


def get_mailing_lists_db(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `data/mailing_lists.sqlite` nella root utente."""
    return get_user_data_dir(user_root=user_root, engine_root=engine_root) / "mailing_lists.sqlite"


def get_mailing_lists_config_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/mailing_list_config.json` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "mailing_list_config.json"


def get_email_blacklist_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/email_blacklist.json` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "email_blacklist.json"


def get_indice_utente_md(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Path:
    """Restituisce il percorso di `procedure/INDICE_UTENTE.md`."""
    return get_user_procedure_dir(user_root=user_root, engine_root=engine_root) / "INDICE_UTENTE.md"


def get_archivi_manifest_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `archivi/manifest.json`."""
    return get_user_archivi_dir(user_root=user_root, engine_root=engine_root) / "manifest.json"


def get_rubrica_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `archivi/rubrica_contatti.json`."""
    return get_user_archivi_dir(user_root=user_root, engine_root=engine_root) / "rubrica_contatti.json"


def get_drive_mirror_health_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `runtime/drive_mirror_health.json` nella root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "drive_mirror_health.json"


def get_drive_mirror_log_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `runtime/drive_mirror.log` nella root utente."""
    return get_runtime_dir(user_root=user_root, engine_root=engine_root) / "drive_mirror.log"


def get_oauth_dir() -> Path:
    """
    Restituisce la directory esterna a Git per file OAuth (client_secret.json, token.json,
    gmail_token.json, calendar_token.json), accanto a `secrets_cache.json`:
    - Override via `BACKOFFICE_OAUTH_DIR`;
    - Windows: `%APPDATA%\\backoffice\\oauth`;
    - POSIX: `~/.config/backoffice/oauth`.
    """
    env_dir = os.environ.get("BACKOFFICE_OAUTH_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata).expanduser() if appdata else (Path.home() / "AppData" / "Roaming")
        return (base / "backoffice" / "oauth").resolve()
    return (Path.home() / ".config" / "backoffice" / "oauth").resolve()


def resolve_oauth_file(
    filename: str,
    engine_root: Path | str | None = None,
    user_root: Path | str | None = None,
    for_write: bool = False,
) -> Path:
    """
    Risolve un file OAuth rigorosamente fuori dall'Engine (zero fallback su `<ENGINE_ROOT>`):
    - `for_write=False`: cerca in `get_oauth_dir()`, poi `<USER_ROOT>/config/`, altrimenti ritorna `get_oauth_dir() / filename`.
    - `for_write=True`: crea `get_oauth_dir()` se mancante e ritorna sempre `get_oauth_dir() / filename`.
    """
    oauth_cand = get_oauth_dir() / filename
    if not for_write:
        if oauth_cand.is_file():
            return oauth_cand
        user_cfg_cand = get_user_config_dir(user_root=user_root, engine_root=engine_root) / filename
        if user_cfg_cand.is_file():
            return user_cfg_cand
        return oauth_cand

    oauth_cand.parent.mkdir(parents=True, exist_ok=True)
    return oauth_cand


def _default_local_machine_config() -> Dict[str, Any]:
    """Restituisce la struttura default di `config/local_machine.json` (zero PII)."""
    return {
        "schema_version": "1.0",
        "machine_name": "",
        "os": "",
        "paths": {
            "cartella_documenti_lavoro": "",
            "cartella_video": None,
            "archivio_nas": None,
            "scansioni_inbox": None,
        },
        "drive_mirror": {
            "enabled": False,
            "mode": "none",
            "remote_folder_name": "",
            "remote_folder_id": "",
            "sync_sqlite": False,
            "scheduler_enabled": False,
            "interval_minutes": 10,
            "task_name": "AntigravityDriveMirror",
            "sources": {},
        },
        "engine_auto_update": {
            "enabled": False,
            "branch": "release",
            "remote": "origin",
            "interval_hours": 24,
            "task_name": "AntigravityEngineAutoUpdate",
            "restart_services": True,
            "install_deps_on_change": True,
            "rebuild_computer_use_on_change": True,
            "notify_on_issues": True,
        },
        "optimizer": {
            "relay_url": "https://backoffice-remote-support.sgaia.workers.dev",
            "drop_key": "",
            "client_alias": "",
        },
    }


def _merge_local_machine_config(raw: Any) -> Dict[str, Any]:
    """Esegue un merge non distruttivo di `raw` sopra la struttura default di `local_machine.json`."""
    merged = _default_local_machine_config()
    if not isinstance(raw, dict):
        return merged

    for key, val in raw.items():
        if key in ("paths", "drive_mirror", "engine_auto_update", "optimizer") and isinstance(val, dict):
            section = dict(merged[key])
            section.update(val)
            if key == "drive_mirror":
                sources = section.get("sources")
                section["sources"] = dict(sources) if isinstance(sources, dict) else {}
            merged[key] = section
        else:
            merged[key] = val
    return merged


def get_local_machine_config_path(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """Restituisce il percorso di `config/local_machine.json` nella root utente."""
    return get_user_config_dir(user_root=user_root, engine_root=engine_root) / "local_machine.json"


def load_local_machine_config(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Dict[str, Any]:
    """
    Carica `config/local_machine.json` facendo merge leggero con la struttura default.
    Se il file non esiste o non è leggibile, restituisce i default senza errori né scritture.
    """
    cfg_path = get_local_machine_config_path(user_root=user_root, engine_root=engine_root)
    if not cfg_path.is_file():
        return _default_local_machine_config()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return _default_local_machine_config()
    return _merge_local_machine_config(raw)


def save_local_machine_config(
    data: Dict[str, Any],
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """
    Salva `config/local_machine.json` in modo atomico (`.tmp` + `os.replace`),
    creando `config/` se mancante e un backup `.bak` se il file esiste già.
    """
    target = get_local_machine_config_path(user_root=user_root, engine_root=engine_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        bak_path = target.with_name(target.name + ".bak")
        shutil.copy2(target, bak_path)

    payload = _merge_local_machine_config(data)
    tmp_path = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_path, target)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return target


def _extract_mount_path_str(value: Any, allow_dict: bool = False) -> Optional[str]:
    """Estrae una stringa di percorso valida ignorando None, stringhe vuote e placeholder `[NON CONFIGURATO]`."""
    if value is None:
        return None
    if allow_dict and isinstance(value, dict):
        for key in ("percorso", "percorso_radice", "path", "dir"):
            candidate = _extract_mount_path_str(value.get(key), allow_dict=False)
            if candidate is not None:
                return candidate
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.upper() == "[NON CONFIGURATO]" or (
        cleaned.startswith("[") and cleaned.endswith("]") and "NON CONFIGURATO" in cleaned.upper()
    ):
        return None
    return cleaned


def _load_profilo_azienda_safe(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Dict[str, Any]:
    """Legge `config/profilo_azienda.json` senza mai sollevare eccezioni."""
    prof_path = get_profilo_azienda_json(user_root=user_root, engine_root=engine_root)
    if not prof_path.is_file():
        return {}
    try:
        data = json.loads(prof_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_work_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Optional[Path]:
    """
    Risolve la cartella locale dei documenti di lavoro (`work://`):
    1. `BACKOFFICE_WORK_DIR`
    2. `config/local_machine.json` -> `paths.cartella_documenti_lavoro`
    3. Fallback legacy `config/profilo_azienda.json` (`percorsi_locali` / `storage_e_percorsi`)
    4. `None` (silenzioso).
    """
    env_val = _extract_mount_path_str(os.environ.get("BACKOFFICE_WORK_DIR"))
    if env_val:
        return Path(env_val).expanduser()

    local_cfg = load_local_machine_config(user_root=user_root, engine_root=engine_root)
    paths_sec = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}
    local_val = _extract_mount_path_str(paths_sec.get("cartella_documenti_lavoro"))
    if local_val:
        return Path(local_val).expanduser()

    profilo = _load_profilo_azienda_safe(user_root=user_root, engine_root=engine_root)
    for section_key in ("percorsi_locali", "storage_e_percorsi"):
        sec = profilo.get(section_key)
        if isinstance(sec, dict):
            legacy_val = _extract_mount_path_str(sec.get("cartella_documenti_lavoro"))
            if legacy_val:
                return Path(legacy_val).expanduser()

    return None


def get_video_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Optional[Path]:
    """
    Risolve la cartella locale dedicata ai video (`video://`, mai sincronizzata con cloud):
    1. `BACKOFFICE_VIDEO_DIR`
    2. `config/local_machine.json` -> `paths.cartella_video`
    3. Fallback legacy `config/profilo_azienda.json` (`percorsi_locali` / `storage_e_percorsi`)
    4. `None` (silenzioso).
    """
    env_val = _extract_mount_path_str(os.environ.get("BACKOFFICE_VIDEO_DIR"))
    if env_val:
        return Path(env_val).expanduser()

    local_cfg = load_local_machine_config(user_root=user_root, engine_root=engine_root)
    paths_sec = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}
    local_val = _extract_mount_path_str(paths_sec.get("cartella_video"))
    if local_val:
        return Path(local_val).expanduser()

    profilo = _load_profilo_azienda_safe(user_root=user_root, engine_root=engine_root)
    for section_key in ("percorsi_locali", "storage_e_percorsi"):
        sec = profilo.get(section_key)
        if isinstance(sec, dict):
            legacy_val = _extract_mount_path_str(sec.get("cartella_video"))
            if legacy_val:
                return Path(legacy_val).expanduser()

    return None


def get_nas_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Optional[Path]:
    """
    Risolve la cartella locale dell'archivio NAS (`nas://`, opzionale):
    1. `BACKOFFICE_NAS_DIR`
    2. `config/local_machine.json` -> `paths.archivio_nas` (stringa o dict `percorso`/`percorso_radice`)
    3. Fallback legacy `config/profilo_azienda.json`
    4. `None` (silenzioso, MAI errore quando `null`).
    """
    env_val = _extract_mount_path_str(os.environ.get("BACKOFFICE_NAS_DIR"))
    if env_val:
        return Path(env_val).expanduser()

    local_cfg = load_local_machine_config(user_root=user_root, engine_root=engine_root)
    paths_sec = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}
    local_val = _extract_mount_path_str(paths_sec.get("archivio_nas"), allow_dict=True)
    if local_val:
        return Path(local_val).expanduser()

    profilo = _load_profilo_azienda_safe(user_root=user_root, engine_root=engine_root)
    for section_key in ("percorsi_locali", "storage_e_percorsi"):
        sec = profilo.get(section_key)
        if isinstance(sec, dict):
            legacy_val = _extract_mount_path_str(sec.get("archivio_nas"), allow_dict=True)
            if legacy_val:
                return Path(legacy_val).expanduser()

    fonti = profilo.get("fonti_dati_percorsi")
    if isinstance(fonti, dict):
        for field_key in ("archivio_nas", "nas_archivio", "archivio_nas_aziendale"):
            legacy_val = _extract_mount_path_str(fonti.get(field_key), allow_dict=True)
            if legacy_val:
                return Path(legacy_val).expanduser()

    return None


def get_scansioni_dir(
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Optional[Path]:
    """
    Risolve la cartella locale scansioni inbox (opzionale):
    1. `BACKOFFICE_SCANSIONI_DIR`
    2. `config/local_machine.json` -> `paths.scansioni_inbox`
    3. Fallback legacy `config/profilo_azienda.json` (`percorsi_locali` / `fonti_dati_percorsi`)
    4. `None` (silenzioso).
    """
    env_val = _extract_mount_path_str(os.environ.get("BACKOFFICE_SCANSIONI_DIR"))
    if env_val:
        return Path(env_val).expanduser()

    local_cfg = load_local_machine_config(user_root=user_root, engine_root=engine_root)
    paths_sec = local_cfg.get("paths") if isinstance(local_cfg.get("paths"), dict) else {}
    local_val = _extract_mount_path_str(paths_sec.get("scansioni_inbox"), allow_dict=True)
    if local_val:
        return Path(local_val).expanduser()

    profilo = _load_profilo_azienda_safe(user_root=user_root, engine_root=engine_root)
    for section_key in ("percorsi_locali", "fonti_dati_percorsi"):
        sec = profilo.get(section_key)
        if isinstance(sec, dict):
            legacy_val = _extract_mount_path_str(sec.get("scansioni_inbox"), allow_dict=True)
            if legacy_val:
                return Path(legacy_val).expanduser()

    return None


def _resolve_under_base(scheme: str, raw_uri: str, base_dir: Path) -> Path:
    """Risolve un URI `<scheme>://rel` dentro `base_dir` con guardia anti-traversal."""
    prefix = f"{scheme}://"
    raw_rel = raw_uri[len(prefix):].replace("\\", "/")
    rel_path = Path(raw_rel)
    if raw_rel.startswith("/") or rel_path.is_absolute() or rel_path.drive:
        raise ValueError(
            f"URI {prefix} non valido (percorso assoluto non consentito): {raw_uri!r}"
        )
    base = base_dir.expanduser().resolve()
    candidate = (base / rel_path).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ValueError(
            f"Path traversal non consentito fuori da {prefix} ({base}): {raw_uri!r}"
        ) from exc
    return candidate


def resolve_user_uri(
    uri_or_path: str | Path,
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """
    Risolve un URI canonico `user://...` relativo a `<USER_ROOT>` con protezione
    contro path traversal. Se `uri_or_path` non inizia con `user://`, restituisce
    `Path(uri_or_path).expanduser()` senza alterare percorsi assoluti o relativi.
    """
    if isinstance(uri_or_path, str) and uri_or_path.startswith("user://"):
        base = _resolve_user_base(user_root=user_root, engine_root=engine_root)
        return _resolve_under_base("user", uri_or_path, base)

    return Path(uri_or_path).expanduser()


def resolve_uri(
    uri_or_path: str | Path,
    user_root: Path | str | None = None,
    engine_root: Path | str | None = None,
) -> Path:
    """
    Resolver URI universale per `user://`, `runtime://`, `work://`, `nas://` con
    guardia anti-traversal. Solleva `LocalMountUnavailableError` se `work://` o `nas://`
    non sono configurati sulla macchina. Per percorsi standard senza schema noto,
    restituisce `Path(uri_or_path).expanduser()` inalterato.
    """
    if isinstance(uri_or_path, str):
        if uri_or_path.startswith("user://"):
            return resolve_user_uri(uri_or_path, user_root=user_root, engine_root=engine_root)
        if uri_or_path.startswith("runtime://"):
            base = get_runtime_dir(user_root=user_root, engine_root=engine_root)
            return _resolve_under_base("runtime", uri_or_path, base)
        if uri_or_path.startswith("work://"):
            work_base = get_work_dir(user_root=user_root, engine_root=engine_root)
            if work_base is None:
                raise LocalMountUnavailableError("work", uri_or_path)
            return _resolve_under_base("work", uri_or_path, work_base)
        if uri_or_path.startswith("video://"):
            video_base = get_video_dir(user_root=user_root, engine_root=engine_root)
            if video_base is None:
                raise LocalMountUnavailableError("video", uri_or_path)
            return _resolve_under_base("video", uri_or_path, video_base)
        if uri_or_path.startswith("nas://"):
            nas_base = get_nas_dir(user_root=user_root, engine_root=engine_root)
            if nas_base is None:
                raise LocalMountUnavailableError("nas", uri_or_path)
            return _resolve_under_base("nas", uri_or_path, nas_base)

    return Path(uri_or_path).expanduser()


# ---------------------------------------------------------------------------
# Resolver Engine
# ---------------------------------------------------------------------------

def get_engine_profile_template(engine_root: Path | None = None) -> Path:
    """Restituisce il percorso di `config/profilo_azienda.template.json` nell'Engine."""
    return _resolve_engine(engine_root) / "config" / "profilo_azienda.template.json"


def get_engine_local_machine_template(engine_root: Path | str | None = None) -> Path:
    """Restituisce il percorso di `config/local_machine.template.json` nell'Engine."""
    return _resolve_engine(engine_root) / "config" / "local_machine.template.json"


def get_engine_archivi_templates_dir(engine_root: Path | str | None = None) -> Path:
    """Restituisce il percorso di `config/archivi_templates` nell'Engine."""
    return _resolve_engine(engine_root) / "config" / "archivi_templates"


def get_system_procedures_dir(engine_root: Path | None = None) -> Path:
    """Restituisce il percorso di `Procedure/_sistema` nell'Engine."""
    return _resolve_engine(engine_root) / "Procedure" / "_sistema"


def get_blueprint_dir(engine_root: Path | None = None) -> Path:
    """Restituisce il percorso di `Procedure/_blueprint` nell'Engine."""
    return _resolve_engine(engine_root) / "Procedure" / "_blueprint"


# ---------------------------------------------------------------------------
# Helper per script esterni / procedure nel repo utente
# ---------------------------------------------------------------------------

def _is_engine_candidate(directory: Path) -> bool:
    """Verifica se una directory presenta i marker strutturali dell'Engine."""
    return (
        (directory / "Procedure" / "_sistema").is_dir()
        or (
            (directory / "tools" / "workspace_paths.py").is_file()
            and (directory / "Procedure").is_dir()
        )
    )


def resolve_engine_root_from_script(script_path: str | Path) -> Path:
    """
    Risolve la root dell'Engine partendo dal percorso di uno script qualsiasi
    (residente nell'Engine oppure in una procedura del repo utente esterno).
    """
    env_engine = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_engine:
        candidate = Path(env_engine).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

    raw_path = Path(script_path).expanduser().resolve()
    start_dir = raw_path if raw_path.is_dir() else raw_path.parent

    # 1. Risali gli antenati cercando direttamente l'Engine o un pin in .backoffice-user.json
    for anc in (start_dir, *start_dir.parents):
        if _is_engine_candidate(anc):
            return anc.resolve()

        user_marker = anc / _USER_MARKER_SECOND_PASS
        if user_marker.is_file():
            try:
                meta = json.loads(user_marker.read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    pinned_engine = meta.get("engine_root") or meta.get("engine_dir")
                    if isinstance(pinned_engine, str) and pinned_engine.strip():
                        eng_p = Path(pinned_engine.strip()).expanduser()
                        if not eng_p.is_absolute():
                            eng_p = anc / eng_p
                        if eng_p.is_dir():
                            return eng_p.resolve()
            except Exception:
                pass

    # 2. Cerca nelle cartelle sorelle dei possibili root lungo la catena degli antenati
    for anc in (start_dir, *start_dir.parents):
        parent_dir = anc.parent
        if parent_dir == anc or not parent_dir.is_dir():
            continue
        try:
            siblings = sorted(
                (p for p in parent_dir.iterdir() if p.is_dir() and p.resolve() != anc),
                key=lambda p: (0 if p.name.lower() == "back-office-agents-suite" else 1, p.name.lower()),
            )
        except OSError:
            continue
        for sibling in siblings:
            if _is_engine_candidate(sibling):
                return sibling.resolve()

    # 3. Cerca nelle cartelle cugine (cross-owner sotto /home/antigravity/<owner>/<repo>)
    for anc in (start_dir, *start_dir.parents):
        parent_dir = anc.parent
        grandparent = parent_dir.parent
        if (
            grandparent == parent_dir
            or not grandparent.is_dir()
            or (
                grandparent.as_posix() != "/home/antigravity"
                and os.environ.get("BACKOFFICE_SCAN_COUSINS", "").strip() != "1"
            )
        ):
            continue
        try:
            owner_dirs = sorted(
                (p for p in grandparent.iterdir() if p.is_dir() and p.resolve() != parent_dir.resolve()),
                key=lambda p: p.name.lower(),
            )
        except OSError:
            owner_dirs = []
        for owner_dir in owner_dirs:
            try:
                children = sorted(
                    (p for p in owner_dir.iterdir() if p.is_dir()),
                    key=lambda p: (
                        0 if p.name.lower() in ("back-office-agents-suite", "back-office-agents-engine") else 1,
                        p.name.lower(),
                    ),
                )
            except OSError:
                continue
            for child in children:
                if _is_engine_candidate(child):
                    return child.resolve()

    return get_engine_root()


def _parse_semver_key(name: str) -> tuple[int, ...]:
    """Converte un nome cartella versione (es. 'v20.20.2') in tupla numerica ordinabile."""
    cleaned = str(name or "").strip()
    if cleaned.lower().startswith("v"):
        cleaned = cleaned[1:]
    parts = []
    for seg in cleaned.split("."):
        num_str = ""
        for ch in seg:
            if ch.isdigit():
                num_str += ch
            else:
                break
        parts.append(int(num_str) if num_str else 0)
    return tuple(parts) if parts else (0,)


def resolve_node_exe(tool: str = "node") -> Optional[str]:
    """
    Risolve in modo deterministico l'eseguibile di Node.js (`node`, `npm`, `npx`),
    anche da processi background/sidecar su Windows dove `fnm` o `nvm` non sono nel PATH statico.

    Ordine di ricerca:
    1. Variabile d'ambiente `BACKOFFICE_NODE_EXE` (o fratello nella stessa cartella per npm/npx).
    2. `shutil.which(...)` sul PATH corrente.
    3. Su Windows: alias/versioni `fnm`, `nvm-windows`, `Program Files\\nodejs`,
       `LOCALAPPDATA\\Programs\\nodejs`, Volta e Scoop.
    """
    norm_tool = str(tool or "node").strip().lower()
    if norm_tool.endswith((".exe", ".cmd")):
        norm_tool = norm_tool.rsplit(".", 1)[0]

    if sys.platform == "win32":
        if norm_tool == "node":
            filenames: tuple[str, ...] = ("node.exe",)
        elif norm_tool == "npm":
            filenames = ("npm.cmd", "npm.exe", "npm")
        elif norm_tool == "npx":
            filenames = ("npx.cmd", "npx.exe", "npx")
        else:
            filenames = (f"{norm_tool}.exe", f"{norm_tool}.cmd", norm_tool)
    else:
        filenames = (norm_tool,)

    # 1. Override esplicito via BACKOFFICE_NODE_EXE (ignora wrapper Electron/Antigravity.exe)
    env_node = os.environ.get("BACKOFFICE_NODE_EXE", "").strip()
    if env_node:
        env_path = Path(env_node).expanduser()
        if env_path.is_file() and env_path.name.lower() in ("node", "node.exe"):
            if norm_tool == "node":
                return str(env_path)
            for fname in filenames:
                sib = env_path.parent / fname
                if sib.is_file():
                    return str(sib)

    # 2. Ricerca standard nel PATH corrente
    for fname in filenames:
        found = shutil.which(fname)
        if found:
            return found

    if sys.platform != "win32":
        unix_static = [
            Path("/opt/homebrew/bin"),
            Path("/usr/local/bin"),
            Path.home() / ".volta" / "bin",
            Path.home() / ".local" / "share" / "fnm" / "aliases" / "default",
        ]
        for d in unix_static:
            hit = _pick_in_dir(d)
            if hit:
                return hit
        nvm_versions = Path.home() / ".nvm" / "versions" / "node"
        if nvm_versions.is_dir():
            try:
                subdirs = [d for d in nvm_versions.iterdir() if d.is_dir() and not d.name.startswith(".")]
                subdirs.sort(key=lambda d: _parse_semver_key(d.name), reverse=True)
                for sub in subdirs:
                    hit = _pick_in_dir(sub / "bin")
                    if hit:
                        return hit
            except OSError:
                pass
        return None

    def _pick_in_dir(directory: Path) -> Optional[str]:
        if not directory.is_dir():
            return None
        for fname in filenames:
            cand = directory / fname
            if cand.is_file():
                return str(cand)
        return None

    appdata = os.environ.get("APPDATA", "").strip()
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    fnm_dir = os.environ.get("FNM_DIR", "").strip()
    nvm_symlink = os.environ.get("NVM_SYMLINK", "").strip()
    nvm_home = os.environ.get("NVM_HOME", "").strip()
    program_files = os.environ.get("ProgramFiles", "").strip()
    user_profile = os.environ.get("USERPROFILE", "").strip() or str(Path.home())

    # 3a. fnm default alias
    fnm_roots = [
        Path(p) for p in (fnm_dir, str(Path(appdata) / "fnm") if appdata else "", str(Path(local_appdata) / "fnm") if local_appdata else "")
        if p
    ]
    for root in fnm_roots:
        hit = _pick_in_dir(root / "aliases" / "default")
        if hit:
            return hit

    # 3b. fnm node-versions (ordinati per semver decrescente)
    for root in fnm_roots:
        versions_dir = root / "node-versions"
        if versions_dir.is_dir():
            try:
                subdirs = [d for d in versions_dir.iterdir() if d.is_dir() and not d.name.startswith(".")]
                subdirs.sort(key=lambda d: _parse_semver_key(d.name), reverse=True)
                for sub in subdirs:
                    hit = _pick_in_dir(sub / "installation") or _pick_in_dir(sub)
                    if hit:
                        return hit
            except OSError:
                pass

    # 3c. nvm-windows (symlink + cartelle versioni)
    if nvm_symlink:
        hit = _pick_in_dir(Path(nvm_symlink))
        if hit:
            return hit
    nvm_roots = [Path(p) for p in (nvm_home, str(Path(appdata) / "nvm") if appdata else "") if p]
    for root in nvm_roots:
        if root.is_dir():
            try:
                subdirs = [d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")]
                subdirs.sort(key=lambda d: _parse_semver_key(d.name), reverse=True)
                for sub in subdirs:
                    hit = _pick_in_dir(sub)
                    if hit:
                        return hit
            except OSError:
                pass

    # 3d. Installazioni standard MSI / winget / Volta / Scoop / Chocolatey / node_portable
    static_dirs = []
    if program_files:
        static_dirs.append(Path(program_files) / "nodejs")
    default_pf_node = Path(r"C:\Program Files\nodejs")
    if default_pf_node not in static_dirs:
        static_dirs.append(default_pf_node)
    program_files_x86 = os.environ.get("ProgramFiles(x86)", "").strip()
    if program_files_x86:
        static_dirs.append(Path(program_files_x86) / "nodejs")
    if local_appdata:
        static_dirs.append(Path(local_appdata) / "Programs" / "nodejs")
        static_dirs.append(Path(local_appdata) / "Volta" / "bin")
    if user_profile:
        static_dirs.append(Path(user_profile) / "scoop" / "apps" / "nodejs" / "current")
        static_dirs.append(Path(user_profile) / "scoop" / "apps" / "nodejs-lts" / "current")
    program_data = os.environ.get("ProgramData", "").strip() or r"C:\ProgramData"
    static_dirs.append(Path(program_data) / "chocolatey" / "bin")
    if norm_tool == "node":
        try:
            static_dirs.append(get_engine_root() / "installer" / "packages" / "node_portable")
        except Exception:
            pass

    for d in static_dirs:
        hit = _pick_in_dir(d)
        if hit:
            return hit

    return None


def collect_resolved_paths(
    user_root: Path | None = None,
    engine_root: Path | None = None,
) -> Dict[str, Any]:
    """Raccoglie in un dizionario JSON-serializzabile tutti i percorsi canonici risolti."""
    engine = _resolve_engine(engine_root)
    user = _resolve_user_base(user_root=user_root, engine_root=engine)
    work_dir = get_work_dir(user_root=user, engine_root=engine)
    video_dir = get_video_dir(user_root=user, engine_root=engine)
    nas_dir = get_nas_dir(user_root=user, engine_root=engine)
    scansioni_dir = get_scansioni_dir(user_root=user, engine_root=engine)
    return {
        "engine_root": str(engine),
        "user_root": str(user),
        "is_external_user_repo": user.resolve() != (engine / "utente").resolve(),
        "user_dirs": {
            "config": str(get_user_config_dir(user_root=user, engine_root=engine)),
            "archivi": str(get_user_archivi_dir(user_root=user, engine_root=engine)),
            "procedure": str(get_user_procedure_dir(user_root=user, engine_root=engine)),
            "manutentore": str(get_user_manutentore_dir(user_root=user, engine_root=engine)),
            "data": str(get_user_data_dir(user_root=user, engine_root=engine)),
            "indices": str(get_indices_dir(user_root=user, engine_root=engine)),
            "runtime": str(get_runtime_dir(user_root=user, engine_root=engine)),
            "bozze_email": str(get_bozze_dir(user_root=user, engine_root=engine)),
            "inbox_telegram": str(get_inbox_telegram_dir(user_root=user, engine_root=engine)),
            "backups": str(get_user_backups_dir(user_root=user, engine_root=engine)),
            "notifiche": str(get_notifiche_dir(user_root=user, engine_root=engine)),
            "video": str(get_user_video_dir(user_root=user, engine_root=engine)),
        },
        "local_mounts": {
            "work_dir": str(work_dir) if work_dir is not None else None,
            "video_dir": str(video_dir) if video_dir is not None else None,
            "nas_dir": str(nas_dir) if nas_dir is not None else None,
            "scansioni_dir": str(scansioni_dir) if scansioni_dir is not None else None,
        },
        "user_files": {
            "profilo_azienda_json": str(get_profilo_azienda_json(user_root=user, engine_root=engine)),
            "profilo_azienda_md": str(get_profilo_azienda_md(user_root=user, engine_root=engine)),
            "local_machine_json": str(get_local_machine_config_path(user_root=user, engine_root=engine)),
            "memo_md": str(get_memo_md(user_root=user, engine_root=engine)),
            "telegram_users_json": str(get_telegram_users_json(user_root=user, engine_root=engine)),
            "notifica_locale_md": str(get_notifica_locale_md(user_root=user, engine_root=engine)),
            "notifica_remoto_md": str(get_notifica_remoto_md(user_root=user, engine_root=engine)),
            "segnalazioni_pendenti_json": str(
                get_segnalazioni_pendenti_json(user_root=user, engine_root=engine)
            ),
            "nas_search_index_db": str(get_nas_search_index_db(user_root=user, engine_root=engine)),
            "archivio_backoffice_db": str(get_archivio_backoffice_db(user_root=user, engine_root=engine)),
            "indice_utente_md": str(get_indice_utente_md(user_root=user, engine_root=engine)),
            "archivi_manifest": str(get_archivi_manifest_path(user_root=user, engine_root=engine)),
            "rubrica_contatti": str(get_rubrica_path(user_root=user, engine_root=engine)),
            "drive_mirror_health_json": str(get_drive_mirror_health_path(user_root=user, engine_root=engine)),
            "drive_mirror_log": str(get_drive_mirror_log_path(user_root=user, engine_root=engine)),
        },
        "engine_paths": {
            "profile_template": str(get_engine_profile_template(engine_root=engine)),
            "local_machine_template": str(get_engine_local_machine_template(engine_root=engine)),
            "archivi_templates_dir": str(get_engine_archivi_templates_dir(engine_root=engine)),
            "system_procedures_dir": str(get_system_procedures_dir(engine_root=engine)),
            "blueprint_dir": str(get_blueprint_dir(engine_root=engine)),
        },
    }


def main() -> None:
    print(json.dumps(collect_resolved_paths(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
