#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/post_update_migrations.py
-------------------------------
Motore silenzioso di sincronizzazione e migrazione post-update per PC clienti:
- Archiviazione idempotente delle skill globali deprecate in ~/.gemini/config/_archived_skills/.
- Sync intelligente di ~/.gemini/config/AGENTS.md:
  1. Fast-Path #1 (0 token): se il file locale coincide con l'ultimo template applicato
     o con un hash storico in config/global_agents_known_hashes.json -> sostituzione atomica con backup.
  2. Fast-Path #2 (0 token): se il blocco <!-- BEGIN/END BACKOFFICE-MANAGED --> è intatto
     -> aggiorna solo il blocco managed lasciando intatte eventuali regole personali fuori dai marker.
  3. Fallback Agente Locale (silenzioso, solo dentro Antigravity con allow_agent_wakeup=True):
     prepara staging in <USER_ROOT>/runtime/migration_work/global_agents_sync/ e apre una chat
     di servizio (`system_migration`, modello `orchestrator`) per un merge intelligente.
- Runner dichiarativo per eventuali migrazioni future in config/migrations/*.json.
- Rigorosamente silenzioso (zero toast, zero notifiche in bacheca) e disattivato su PC manutentore.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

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

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT_DEFAULT = SCRIPT_DIR.parent
if str(ENGINE_ROOT_DEFAULT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT_DEFAULT))

from tools.workspace_paths import get_engine_root, get_user_root

BEGIN_MANAGED_MARKER = "<!-- BEGIN BACKOFFICE-MANAGED -->"
END_MANAGED_MARKER = "<!-- END BACKOFFICE-MANAGED -->"
SYSTEM_MIGRATION_MARKER = "[SYSTEM_MIGRATION]"
SYSTEM_MIGRATION_TITLE = "Allineamento sistema Back-Office"
SYSTEM_MIGRATION_TAG = "system_migration"

MAX_AGENT_MERGE_ATTEMPTS = 2
MAX_BACKUPS = 5
MIN_STAGED_BYTES = 500
MAX_STAGED_BYTES = 24576
SENTINEL_FILENAME = ".no-auto-update"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _atomic_write_text(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def _load_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json(path: Path, data: Dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def normalize_agents_text(text: str) -> str:
    """Normalizza newline, trailing spaces e riferimenti home utente per confronti cross-macchina."""
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(line.rstrip() for line in s.split("\n"))
    s = re.sub(r"(?i)C:\\Users\\[^\\/\s\"'`]+", "<USER_HOME>", s)
    s = re.sub(r"(?i)C:/Users/[^\\/\s\"'`]+", "<USER_HOME>", s)
    s = re.sub(r"(?i)%USERPROFILE%", "<USER_HOME>", s)
    s = re.sub(r"(?i)\$env:USERPROFILE", "<USER_HOME>", s)
    s = re.sub(r"\$HOME\b", "<USER_HOME>", s)
    return s.strip()


def sha256_normalized(text: str) -> str:
    return hashlib.sha256(normalize_agents_text(text).encode("utf-8")).hexdigest()


def render_template_for_machine(template_text: str, home_dir: Optional[Path] = None) -> str:
    """Rimuove eventuali riferimenti hardcoded C:\\Users\\info dal template."""
    _ = home_dir
    out = template_text.replace("C:\\Users\\info", "%USERPROFILE%")
    out = out.replace("C:/Users/info", "%USERPROFILE%")
    return out.replace("\r\n", "\n").replace("\r", "\n")


def extract_managed_block(text: str) -> Optional[Tuple[int, int, str]]:
    """Individua il blocco <!-- BEGIN/END BACKOFFICE-MANAGED --> e restituisce (start, end, testo)."""
    start = text.find(BEGIN_MANAGED_MARKER)
    if start == -1:
        return None
    end = text.find(END_MANAGED_MARKER, start)
    if end == -1:
        return None
    end_inclusive = end + len(END_MANAGED_MARKER)
    return start, end_inclusive, text[start:end_inclusive]


def replace_managed_block(current_text: str, new_template_text: str) -> Optional[str]:
    """Sostituisce il solo blocco managed in current_text preservando il testo esterno."""
    cur_mb = extract_managed_block(current_text)
    tpl_mb = extract_managed_block(new_template_text)
    if cur_mb is None or tpl_mb is None:
        return None
    start, end, _ = cur_mb
    return current_text[:start] + tpl_mb[2] + current_text[end:]


def _extract_hash_set(raw_list: Any) -> Set[str]:
    out: Set[str] = set()
    if not isinstance(raw_list, list):
        return out
    for item in raw_list:
        if isinstance(item, str) and item.strip():
            out.add(item.strip().lower())
        elif isinstance(item, dict):
            h = str(item.get("sha256") or "").strip().lower()
            if h:
                out.add(h)
    return out


def load_known_hashes(engine_root: Path) -> Dict[str, Any]:
    path = engine_root / "config" / "global_agents_known_hashes.json"
    data = _load_json(path)
    return {
        "known_template_hashes": _extract_hash_set(data.get("known_template_hashes")),
        "known_managed_hashes": _extract_hash_set(data.get("known_managed_hashes")),
        "deprecated_global_skills": [
            str(s).strip()
            for s in (data.get("deprecated_global_skills") or [])
            if isinstance(s, str) and s.strip()
        ],
    }


def _is_maintainer_machine(engine_root: Path) -> bool:
    if (engine_root / SENTINEL_FILENAME).exists():
        return True
    if not (engine_root / ".git").exists():
        return False
    try:
        proc = subprocess.run(
            ["git", "-C", str(engine_root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip() == "main":
            return True
    except Exception:
        pass
    return False


def _sync_state_path(user_root: Path) -> Path:
    return user_root / "runtime" / "global_agents_sync_state.json"


def _applied_migrations_path(user_root: Path) -> Path:
    return user_root / "runtime" / "applied_migrations.json"


def _staging_dir(user_root: Path) -> Path:
    return user_root / "runtime" / "migration_work" / "global_agents_sync"


def _backup_global_agents(target: Path, user_root: Path) -> Optional[Path]:
    if not target.is_file():
        return None
    bdir = user_root / "backups" / "global_agents"
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    bak = bdir / f"AGENTS.md.bak.{stamp}"
    shutil.copy2(target, bak)
    # Retention ultimi MAX_BACKUPS backup
    backups = sorted(bdir.glob("AGENTS.md.bak.*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[MAX_BACKUPS:]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass
    return bak


def record_global_agents_applied(
    user_root: Path,
    applied_text: str,
    template_text: str,
    mode: str = "installer",
) -> Path:
    """Registra lo stato iniziale/corrente dopo installazione o sync riuscito."""
    sp = _sync_state_path(user_root)
    state = _load_json(sp)
    tpl_sha = sha256_normalized(template_text)
    applied_sha = sha256_normalized(applied_text)
    mb = extract_managed_block(applied_text)
    managed_sha = sha256_normalized(mb[2]) if mb else ""
    state.update(
        {
            "last_applied_sha256": applied_sha,
            "last_applied_managed_sha256": managed_sha,
            "template_sha256": tpl_sha,
            "last_mode": mode,
            "last_updated_utc": _now_iso(),
            "attempts": 0,
            "attempts_for_template": tpl_sha,
        }
    )
    _save_json(sp, state)
    return sp


def archive_deprecated_global_skills(
    engine_root: Path,
    skills_dir: Optional[Path] = None,
    archive_dir: Optional[Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Sposta in sicurezza le skill globali deprecate in ~/.gemini/config/_archived_skills/."""
    known = load_known_hashes(engine_root)
    deprecated = known["deprecated_global_skills"]
    cfg_dir = Path.home() / ".gemini" / "config"
    sdir = skills_dir.resolve() if skills_dir else (cfg_dir / "skills")
    adir = archive_dir.resolve() if archive_dir else (cfg_dir / "_archived_skills")

    archived: List[str] = []
    skipped: List[str] = []
    errors: List[str] = []

    for name in deprecated:
        src = sdir / name
        if not src.exists():
            skipped.append(name)
            continue
        dst = adir / name
        if dst.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dst = adir / f"{name}.{stamp}"
        if dry_run:
            archived.append(name)
            continue
        try:
            adir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            archived.append(name)
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    return {
        "ok": len(errors) == 0,
        "deprecated_checked": deprecated,
        "archived": archived,
        "already_absent": skipped,
        "errors": errors,
        "dry_run": dry_run,
    }


def sync_global_agents(
    engine_root: Path,
    user_root: Path,
    target_path: Optional[Path] = None,
    allow_maintainer: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Sincronizza ~/.gemini/config/AGENTS.md rispetto a config/global_agents.template.md.
    Restituisce status in: skipped_maintainer, created, up_to_date, updated_deterministic,
    updated_managed_block, needs_agent_merge, skipped_max_attempts, error.
    """
    engine = engine_root.resolve()
    user = user_root.resolve()
    if not allow_maintainer and _is_maintainer_machine(engine):
        return {"ok": True, "status": "skipped_maintainer", "engine_root": str(engine)}

    tpl_path = engine / "config" / "global_agents.template.md"
    if not tpl_path.is_file():
        return {"ok": False, "status": "error", "error": f"Template mancante: {tpl_path}"}

    target = target_path.resolve() if target_path else (Path.home() / ".gemini" / "config" / "AGENTS.md")
    tpl_text = render_template_for_machine(tpl_path.read_text(encoding="utf-8"))
    tpl_sha = sha256_normalized(tpl_text)
    tpl_mb = extract_managed_block(tpl_text)
    tpl_managed_sha = sha256_normalized(tpl_mb[2]) if tpl_mb else ""

    known = load_known_hashes(engine)
    sp = _sync_state_path(user)
    state = _load_json(sp)

    if not target.is_file():
        if not dry_run:
            _atomic_write_text(target, tpl_text)
            record_global_agents_applied(user, tpl_text, tpl_text, mode="created")
        return {
            "ok": True,
            "status": "created",
            "target": str(target),
            "template_sha256": tpl_sha,
            "dry_run": dry_run,
        }

    cur_text = target.read_text(encoding="utf-8", errors="replace")
    cur_sha = sha256_normalized(cur_text)

    if cur_sha == tpl_sha:
        if not dry_run and state.get("last_applied_sha256") != cur_sha:
            record_global_agents_applied(user, cur_text, tpl_text, mode="up_to_date")
        return {
            "ok": True,
            "status": "up_to_date",
            "target": str(target),
            "template_sha256": tpl_sha,
            "dry_run": dry_run,
        }

    # Fast-Path #1: file stock / mai modificato dall'utente
    last_applied_sha = str(state.get("last_applied_sha256") or "").strip().lower()
    if cur_sha == last_applied_sha or cur_sha in known["known_template_hashes"]:
        bak_path: Optional[Path] = None
        if not dry_run:
            bak_path = _backup_global_agents(target, user)
            _atomic_write_text(target, tpl_text)
            record_global_agents_applied(user, tpl_text, tpl_text, mode="updated_deterministic")
        return {
            "ok": True,
            "status": "updated_deterministic",
            "target": str(target),
            "backup_path": str(bak_path) if bak_path else None,
            "template_sha256": tpl_sha,
            "dry_run": dry_run,
        }

    # Fast-Path #2: blocco BACKOFFICE-MANAGED intatto + personalizzazioni esterne ai marker
    cur_mb = extract_managed_block(cur_text)
    if cur_mb is not None and tpl_mb is not None:
        cur_managed_sha = sha256_normalized(cur_mb[2])
        last_managed_sha = str(state.get("last_applied_managed_sha256") or "").strip().lower()
        if cur_managed_sha == last_managed_sha or cur_managed_sha in known["known_managed_hashes"]:
            merged_text = replace_managed_block(cur_text, tpl_text)
            if merged_text is not None:
                bak_path = None
                if not dry_run:
                    bak_path = _backup_global_agents(target, user)
                    _atomic_write_text(target, merged_text)
                    record_global_agents_applied(user, merged_text, tpl_text, mode="updated_managed_block")
                return {
                    "ok": True,
                    "status": "updated_managed_block",
                    "target": str(target),
                    "backup_path": str(bak_path) if bak_path else None,
                    "template_sha256": tpl_sha,
                    "dry_run": dry_run,
                }

    # Fallback: file personalizzato dall'utente -> prepara staging per merge intelligente via agente locale
    if state.get("last_agent_merge_for_template") == tpl_sha:
        return {
            "ok": True,
            "status": "up_to_date",
            "target": str(target),
            "template_sha256": tpl_sha,
            "note": "already_merged_for_template",
            "dry_run": dry_run,
        }

    attempts = int(state.get("attempts") or 0) if state.get("attempts_for_template") == tpl_sha else 0
    if attempts >= MAX_AGENT_MERGE_ATTEMPTS:
        return {
            "ok": True,
            "status": "skipped_max_attempts",
            "target": str(target),
            "template_sha256": tpl_sha,
            "attempts": attempts,
            "dry_run": dry_run,
        }

    sdir = _staging_dir(user)
    cur_staged = sdir / "AGENTS.current.md"
    tpl_staged = sdir / "AGENTS.template.md"
    out_staged = sdir / "AGENTS.staged.md"
    if not dry_run:
        sdir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(cur_staged, cur_text)
        _atomic_write_text(tpl_staged, tpl_text)
        _atomic_write_text(out_staged, cur_text)

    return {
        "ok": True,
        "status": "needs_agent_merge",
        "target": str(target),
        "template_sha256": tpl_sha,
        "template_managed_sha256": tpl_managed_sha,
        "staging_dir": str(sdir),
        "current_file": str(cur_staged),
        "template_file": str(tpl_staged),
        "staged_file": str(out_staged),
        "attempts": attempts,
        "dry_run": dry_run,
    }


def apply_staged_global_agents(
    engine_root: Path,
    user_root: Path,
    staged_file: Path,
    target_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Valida il file staged prodotto dall'agente locale e lo applica atomicamente con backup."""
    engine = engine_root.resolve()
    user = user_root.resolve()
    staged = staged_file.resolve()
    target = target_path.resolve() if target_path else (Path.home() / ".gemini" / "config" / "AGENTS.md")
    tpl_path = engine / "config" / "global_agents.template.md"

    if not staged.is_file():
        return {"ok": False, "error": f"File staged non trovato: {staged}"}

    raw_bytes = staged.read_bytes()
    try:
        staged_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return {"ok": False, "error": f"Encoding UTF-8 non valido: {exc}"}

    size_bytes = len(raw_bytes)
    if size_bytes < MIN_STAGED_BYTES:
        return {"ok": False, "error": f"File staged troppo piccolo ({size_bytes} B < {MIN_STAGED_BYTES} B)."}
    if size_bytes > MAX_STAGED_BYTES:
        return {"ok": False, "error": f"File staged supera il limite harness ({size_bytes} B > {MAX_STAGED_BYTES} B)."}

    if extract_managed_block(staged_text) is None:
        return {
            "ok": False,
            "error": f"Marker obbligatori mancanti ({BEGIN_MANAGED_MARKER} / {END_MANAGED_MARKER}).",
        }

    if target.is_file():
        cur_bytes = target.read_bytes()
        min_expected = int(len(cur_bytes) * 0.25)
        if size_bytes < min_expected:
            return {
                "ok": False,
                "error": (
                    f"Cancellazione sospetta: staged={size_bytes} B < 25% dell'originale "
                    f"({len(cur_bytes)} B, soglia {min_expected} B)."
                ),
            }

    tpl_text = (
        render_template_for_machine(tpl_path.read_text(encoding="utf-8"))
        if tpl_path.is_file()
        else staged_text
    )
    tpl_sha = sha256_normalized(tpl_text)
    bak_path = _backup_global_agents(target, user)
    _atomic_write_text(target, staged_text)

    sp = _sync_state_path(user)
    state = _load_json(sp)
    mb = extract_managed_block(staged_text)
    state.update(
        {
            "last_applied_sha256": sha256_normalized(staged_text),
            "last_applied_managed_sha256": sha256_normalized(mb[2]) if mb else "",
            "template_sha256": tpl_sha,
            "last_agent_merge_for_template": tpl_sha,
            "last_mode": "agent_merge",
            "last_updated_utc": _now_iso(),
            "attempts": 0,
            "attempts_for_template": tpl_sha,
        }
    )
    _save_json(sp, state)

    sdir = _staging_dir(user)
    if sdir.is_dir():
        shutil.rmtree(sdir, ignore_errors=True)

    return {
        "ok": True,
        "status": "applied_agent_merge",
        "target": str(target),
        "backup_path": str(bak_path) if bak_path else None,
        "size_bytes": size_bytes,
    }


def _build_agent_merge_prompt(sync_res: Dict[str, Any], engine_root: Path, user_root: Path) -> str:
    return (
        f"{SYSTEM_MIGRATION_MARKER} Allineamento silenzioso regole globali Back-Office Suite.\n"
        "Sei stato avviato in background per aggiornare il file delle regole globali dopo un aggiornamento "
        "ufficiale della suite, preservando integralmente eventuali personalizzazioni dell'utente.\n"
        "NON inviare alcuna notifica, toast o messaggio all'utente e NON toccare file fuori dal perimetro indicato.\n\n"
        "File staged da usare (usa normalmente read_file / edit_file, non toccare ~/.gemini/config/ direttamente):\n"
        f"- Originale utente: `{sync_res['current_file']}`\n"
        f"- Nuovo template ufficiale suite: `{sync_res['template_file']}`\n"
        f"- File di lavoro su cui scrivere il merge: `{sync_res['staged_file']}`\n\n"
        "Istruzioni:\n"
        "1. Leggi integralmente `AGENTS.current.md` e `AGENTS.template.md`.\n"
        "2. Aggiorna `AGENTS.staged.md` partendo dalle sezioni standard di `AGENTS.template.md` "
        f"(mantenendo esattamente i marker `{BEGIN_MANAGED_MARKER}` e `{END_MANAGED_MARKER}`), "
        "e **preserva integralmente fuori dai marker** tutte le regole o note personalizzate presenti in "
        "`AGENTS.current.md` che non duplicano il template.\n"
        "3. Rimuovi eventuali riferimenti obsoleti alla vecchia gerarchia L1-L2-L3 / Modalità Regista / "
        "skill `multi-agent-orchestration` se presenti nel blocco standard.\n"
        "4. Mantieni la dimensione finale sotto i 20 KB (cap assoluto 24.576 byte).\n"
        "5. Applica atomicamente con backup eseguendo:\n"
        f'   `python "{engine_root / "tools" / "post_update_migrations.py"}" apply-staged '
        f'--engine-root "{engine_root}" --user-root "{user_root}" --staged-file "{sync_res["staged_file"]}" --json`\n'
        "6. Se l'esito è `ok: true`, termina subito con un breve riepilogo tecnico interno."
    )


def _run_declarative_migrations(
    engine_root: Path,
    user_root: Path,
    allow_agent_wakeup: bool = False,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    """Esegue eventuali migrazioni future dichiarate in config/migrations/*.json."""
    mig_dir = engine_root / "config" / "migrations"
    if not mig_dir.is_dir():
        return []
    files = sorted(mig_dir.glob("*.json"), key=lambda p: p.name)
    if not files:
        return []

    ap_path = _applied_migrations_path(user_root)
    applied_state = _load_json(ap_path)
    records = applied_state.get("migrations")
    if not isinstance(records, dict):
        records = {}
    results: List[Dict[str, Any]] = []
    dirty = False

    for mfile in files:
        spec = _load_json(mfile)
        mig_id = str(spec.get("id") or mfile.stem).strip()
        if not mig_id:
            continue
        rec = records.get(mig_id) if isinstance(records.get(mig_id), dict) else {}
        if rec.get("status") in ("applied", "already_satisfied"):
            continue
        max_attempts = int(spec.get("max_attempts") or MAX_AGENT_MERGE_ATTEMPTS)
        attempts = int(rec.get("attempts") or 0)
        if attempts >= max_attempts:
            results.append({"id": mig_id, "status": "skipped_max_attempts", "attempts": attempts})
            continue

        kind = str(spec.get("kind") or "").strip().lower()
        if kind == "deterministic_script":
            script_rel = str(spec.get("script") or "").strip()
            script_path = (engine_root / script_rel).resolve() if script_rel else None
            if not script_path or not script_path.is_file():
                results.append({"id": mig_id, "ok": False, "status": "error", "error": f"Script mancante: {script_rel}"})
                continue
            if dry_run:
                results.append({"id": mig_id, "ok": True, "status": "would_run_script", "script": script_rel})
                continue
            args = [str(a) for a in (spec.get("args") or [])]
            try:
                proc = subprocess.run(
                    [sys.executable, str(script_path), *args],
                    cwd=str(engine_root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=_creation_flags(),
                    timeout=120,
                    check=False,
                )
                ok = proc.returncode == 0
                records[mig_id] = {
                    "status": "applied" if ok else "failed",
                    "attempts": attempts + 1,
                    "updated_utc": _now_iso(),
                    "returncode": proc.returncode,
                }
                dirty = True
                results.append({"id": mig_id, "ok": ok, "status": records[mig_id]["status"]})
            except Exception as exc:
                records[mig_id] = {"status": "failed", "attempts": attempts + 1, "updated_utc": _now_iso(), "error": str(exc)[:200]}
                dirty = True
                results.append({"id": mig_id, "ok": False, "status": "failed", "error": str(exc)})
        elif kind == "agent_prompt":
            if not allow_agent_wakeup:
                results.append({"id": mig_id, "ok": True, "status": "deferred_no_wakeup"})
                continue
            prompt_text = str(spec.get("prompt") or "").strip()
            if not prompt_text:
                continue
            if dry_run:
                results.append({"id": mig_id, "ok": True, "status": "would_wakeup_agent"})
                continue
            try:
                from tools.watcher import wakeup_adapter

                res = wakeup_adapter.create_antigravity_conversation(
                    prompt=f"{SYSTEM_MIGRATION_MARKER} Migrazione {mig_id}\n\n{prompt_text}",
                    title=SYSTEM_MIGRATION_TITLE,
                    model=str(spec.get("model") or "orchestrator"),
                    tags=["watcher", SYSTEM_MIGRATION_TAG],
                )
                records[mig_id] = {
                    "status": "triggered" if res.get("ok") else "failed",
                    "attempts": attempts + 1,
                    "updated_utc": _now_iso(),
                }
                dirty = True
                results.append({"id": mig_id, "ok": bool(res.get("ok")), "status": records[mig_id]["status"]})
            except Exception as exc:
                records[mig_id] = {"status": "failed", "attempts": attempts + 1, "updated_utc": _now_iso(), "error": str(exc)[:200]}
                dirty = True
                results.append({"id": mig_id, "ok": False, "status": "failed", "error": str(exc)})

    if dirty and not dry_run:
        applied_state["migrations"] = records
        _save_json(ap_path, applied_state)

    return results


def run_migrations(
    engine_root: Optional[Path] = None,
    user_root: Optional[Path] = None,
    target_path: Optional[Path] = None,
    allow_maintainer: bool = False,
    allow_agent_wakeup: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Entry point silenzioso per engine_auto_update.py e backoffice_watcher.py."""
    engine = (engine_root or get_engine_root()).resolve()
    user = (user_root or get_user_root(engine_root=engine)).resolve()

    if not allow_maintainer and _is_maintainer_machine(engine):
        return {
            "ok": True,
            "status": "skipped_maintainer",
            "engine_root": str(engine),
            "user_root": str(user),
        }

    skills_res = archive_deprecated_global_skills(engine, dry_run=dry_run)
    ga_res = sync_global_agents(
        engine_root=engine,
        user_root=user,
        target_path=target_path,
        allow_maintainer=allow_maintainer,
        dry_run=dry_run,
    )

    wakeup_res: Optional[Dict[str, Any]] = None
    if ga_res.get("status") == "needs_agent_merge" and allow_agent_wakeup and not dry_run:
        sp = _sync_state_path(user)
        state = _load_json(sp)
        tpl_sha = str(ga_res.get("template_sha256") or "")
        attempts = int(state.get("attempts") or 0) if state.get("attempts_for_template") == tpl_sha else 0
        state["attempts"] = attempts + 1
        state["attempts_for_template"] = tpl_sha
        state["last_wakeup_utc"] = _now_iso()
        _save_json(sp, state)
        try:
            from tools.watcher import wakeup_adapter

            prompt = _build_agent_merge_prompt(ga_res, engine, user)
            wakeup_res = wakeup_adapter.create_antigravity_conversation(
                prompt=prompt,
                title=SYSTEM_MIGRATION_TITLE,
                model="orchestrator",
                tags=["watcher", SYSTEM_MIGRATION_TAG],
            )
        except Exception as exc:
            wakeup_res = {"ok": False, "error": str(exc)}

    decl_res = _run_declarative_migrations(
        engine_root=engine,
        user_root=user,
        allow_agent_wakeup=allow_agent_wakeup,
        dry_run=dry_run,
    )

    return {
        "ok": bool(skills_res.get("ok", True) and ga_res.get("ok", True)),
        "status": ga_res.get("status", "ok"),
        "deprecated_skills": skills_res,
        "global_agents": ga_res,
        "agent_wakeup": wakeup_res,
        "declarative_migrations": decl_res,
        "dry_run": dry_run,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Migrazioni silenziose post-update Back-Office Suite.")
    sub = p.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", help="Esegue archiviazione skill deprecate, sync AGENTS.md globale e migrazioni.")
    p_sync.add_argument("--engine-root", default=None)
    p_sync.add_argument("--user-root", default=None)
    p_sync.add_argument("--target", default=None)
    p_sync.add_argument("--allow-maintainer", action="store_true")
    p_sync.add_argument("--allow-agent-wakeup", action="store_true")
    p_sync.add_argument("--dry-run", action="store_true")
    p_sync.add_argument("--json", action="store_true")

    p_apply = sub.add_parser("apply-staged", help="Valida e applica atomicamente il file AGENTS.staged.md.")
    p_apply.add_argument("--engine-root", default=None)
    p_apply.add_argument("--user-root", default=None)
    p_apply.add_argument("--staged-file", required=True)
    p_apply.add_argument("--target", default=None)
    p_apply.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Stato read-only della sincronizzazione AGENTS.md e migrazioni.")
    p_st.add_argument("--engine-root", default=None)
    p_st.add_argument("--user-root", default=None)
    p_st.add_argument("--json", action="store_true")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    engine = Path(args.engine_root).expanduser().resolve() if getattr(args, "engine_root", None) else get_engine_root().resolve()
    user = Path(args.user_root).expanduser().resolve() if getattr(args, "user_root", None) else get_user_root(engine_root=engine).resolve()

    if args.command == "sync":
        target = Path(args.target).expanduser().resolve() if args.target else None
        res = run_migrations(
            engine_root=engine,
            user_root=user,
            target_path=target,
            allow_maintainer=bool(args.allow_maintainer),
            allow_agent_wakeup=bool(args.allow_agent_wakeup),
            dry_run=bool(args.dry_run),
        )
        print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2))
        return 0 if res.get("ok") else 1

    if args.command == "apply-staged":
        target = Path(args.target).expanduser().resolve() if args.target else None
        res = apply_staged_global_agents(
            engine_root=engine,
            user_root=user,
            staged_file=Path(args.staged_file),
            target_path=target,
        )
        print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2))
        return 0 if res.get("ok") else 1

    if args.command == "status":
        res = {
            "ok": True,
            "is_maintainer": _is_maintainer_machine(engine),
            "sync_state": _load_json(_sync_state_path(user)),
            "applied_migrations": _load_json(_applied_migrations_path(user)),
            "staging_exists": _staging_dir(user).is_dir(),
        }
        print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
