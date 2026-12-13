#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/recipe_tracker.py
-----------------------
Gestione deterministica dello stato delle ricette app (`computer-use`) tra
Engine (Tier 1/2, read-only a runtime) e override utente (Tier 3:
`<USER_ROOT>/config/computer_use_recipes/<name>.md`).

Subcomandi:
  - mark-used <name> --chat-id <CONVERSATION_ID> [--date YYYY-MM-DD] [--user-root <dir>] [--json]
  - start-upgrade <name> --current-chat-id <CURRENT_ID> [--stale-minutes 15] [--user-root <dir>] [--json]
  - complete-upgrade <name> (--content-file <path> | --reset-draft) [--chat-id <id>] [--user-root <dir>] [--json]
  - status [name] [--user-root <dir>] [--json]
  - new-draft <name> --interface "<str>" [--processes "p1,p2"] [--title "<Titolo>"] [--engine | --user-root <dir>] [--force] [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
ENGINE_ROOT = SCRIPT_DIR.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools.workspace_paths import get_engine_root, get_user_config_dir, get_user_root

RECIPE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
META_BLOCK_RE = re.compile(
    r"^\ufeff?\s*<!--\s*RECIPE_META\s*\r?\n(.*?)\r?\n\s*-->\s*(?:\r?\n)*",
    re.DOTALL,
)

MAX_VERIFIED_BYTES = 10000
EMPTY_CHAT_MARKERS = {"", "nessuno", "mai utilizzato", "none", "null", "n/a"}


def normalize_recipe_name(raw_name: str) -> str:
    """Valida e normalizza il nome ricetta evitando path traversal."""
    cleaned = (raw_name or "").strip()
    if not cleaned:
        raise ValueError("Nome ricetta mancante.")
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError(f"Nome ricetta non valido (separatori/traversal vietati): {raw_name!r}")
    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3]
    if not RECIPE_NAME_RE.match(cleaned):
        raise ValueError(
            f"Nome ricetta non valido {raw_name!r}: consentiti solo [a-zA-Z0-9_-] (1..64 caratteri)."
        )
    lowered = cleaned.lower()
    if lowered == "readme":
        raise ValueError("Il nome 'readme' è riservato e non può essere usato come ricetta.")
    return lowered


def resolve_dirs(user_root_arg: Optional[str] = None) -> Dict[str, Path]:
    """Risolve directory Engine (Tier 1/2) e directory utente Tier 3."""
    engine = get_engine_root().resolve()
    if user_root_arg:
        user_root = Path(user_root_arg).expanduser().resolve()
    else:
        user_root = get_user_root(engine_root=engine).resolve()

    tier1 = engine / ".agents" / "plugins" / "computer-use" / "recipes" / "com"
    tier2 = engine / ".agents" / "plugins" / "computer-use" / "recipes"
    tier3 = get_user_config_dir(user_root=user_root, engine_root=engine) / "computer_use_recipes"
    return {
        "engine_root": engine,
        "user_root": user_root,
        "tier1": tier1,
        "tier2": tier2,
        "tier3": tier3,
    }


def scan_tier_files(directory: Path) -> Dict[str, Path]:
    """Restituisce mappa {recipe_name: Path} per i .md validi di una directory."""
    found: Dict[str, Path] = {}
    if not directory.is_dir():
        return found
    for entry in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file() or entry.suffix.lower() != ".md":
            continue
        stem = entry.stem.strip().lower()
        if stem == "readme" or not RECIPE_NAME_RE.match(stem):
            continue
        found[stem] = entry
    return found


def find_recipe_tiers(name: str, dirs: Dict[str, Path]) -> Dict[str, Optional[Path]]:
    """Individua i file esistenti per `name` su Tier 1, Tier 2 e Tier 3."""
    t1 = dirs["tier1"] / f"{name}.md"
    t2 = dirs["tier2"] / f"{name}.md"
    t3 = dirs["tier3"] / f"{name}.md"
    return {
        "tier3": t3 if t3.is_file() else None,
        "tier2": t2 if t2.is_file() else None,
        "tier1": t1 if t1.is_file() else None,
    }


def resolve_effective_recipe(name: str, dirs: Dict[str, Path]) -> Tuple[Optional[str], Optional[Path], Dict[str, Optional[Path]]]:
    """Restituisce (tier_label, path, all_tiers) secondo precedenza Tier 3 > Tier 2 > Tier 1."""
    tiers = find_recipe_tiers(name, dirs)
    for label in ("tier3", "tier2", "tier1"):
        if tiers[label] is not None:
            return label, tiers[label], tiers
    return None, None, tiers


def parse_recipe_text(raw_text: str) -> Tuple[bool, Dict[str, str], str]:
    """Estrae blocco <!-- RECIPE_META ... --> e corpo Markdown residuo."""
    text = raw_text.lstrip("\ufeff")
    match = META_BLOCK_RE.match(text)
    if not match:
        return False, {}, text

    meta: Dict[str, str] = {}
    for line in match.group(1).splitlines():
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        k_norm = key.strip().upper()
        v_norm = val.strip()
        if k_norm:
            meta[k_norm] = v_norm
    body = text[match.end():]
    return True, meta, body


def render_recipe_text(meta: Dict[str, str], body: str) -> str:
    """Serializza blocco <!-- RECIPE_META ... --> ordinato + corpo Markdown."""
    ordered_keys = [
        "STATO",
        "INTERFACCIA",
        "PROCESSI",
        "ENGINE_REV",
        "ULTIMO_UTILIZZO",
        "CHAT_ID",
        "AGGIORNAMENTO_AVVIATO",
    ]
    lines = ["<!-- RECIPE_META"]
    emitted = set()
    for key in ordered_keys:
        val = meta.get(key)
        if val is not None and str(val).strip() != "":
            lines.append(f"{key}: {str(val).strip()}")
            emitted.add(key)
    for key, val in meta.items():
        if key not in emitted and val is not None and str(val).strip() != "":
            lines.append(f"{key}: {str(val).strip()}")
    lines.append("-->")
    clean_body = body.lstrip("\r\n")
    if clean_body:
        return "\n".join(lines) + "\n\n" + clean_body.rstrip() + "\n"
    return "\n".join(lines) + "\n"


def atomic_write_text(target: Path, content: str) -> None:
    """Scrive atomicamente su file (`.tmp` + `os.replace`) creando le directory parent."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _parse_int_rev(val: Optional[str]) -> Optional[int]:
    if not val:
        return None
    try:
        return int(str(val).strip())
    except ValueError:
        return None


def _parse_iso_utc(raw_ts: Optional[str]) -> Optional[datetime]:
    if not raw_ts:
        return None
    txt = raw_ts.strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _is_empty_chat(chat_id: Optional[str]) -> bool:
    return (chat_id or "").strip().lower() in EMPTY_CHAT_MARKERS


def _read_engine_rev(tiers: Dict[str, Optional[Path]]) -> Optional[str]:
    for label in ("tier2", "tier1"):
        p = tiers.get(label)
        if p and p.is_file():
            _, eng_meta, _ = parse_recipe_text(p.read_text(encoding="utf-8", errors="replace"))
            rev = eng_meta.get("ENGINE_REV")
            if rev:
                return rev
    return None


def _ensure_base_meta(meta: Dict[str, str], tiers: Dict[str, Optional[Path]]) -> Dict[str, str]:
    merged = dict(meta)
    if not merged.get("STATO"):
        merged["STATO"] = "BOZZA"
    if not merged.get("INTERFACCIA"):
        merged["INTERFACCIA"] = "NON SPECIFICATA"
    if not merged.get("ENGINE_REV"):
        eng_rev = _read_engine_rev(tiers)
        merged["ENGINE_REV"] = eng_rev or "1"
    if not merged.get("ULTIMO_UTILIZZO"):
        merged["ULTIMO_UTILIZZO"] = "Mai utilizzato"
    if not merged.get("CHAT_ID"):
        merged["CHAT_ID"] = "nessuno"
    return merged


def cmd_mark_used(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    name = normalize_recipe_name(args.name)
    chat_id = (args.chat_id or "").strip()
    if _is_empty_chat(chat_id):
        return 1, {"ok": False, "error_code": "INVALID_CHAT_ID", "error": "--chat-id non può essere vuoto."}

    used_date = (args.date or date.today().isoformat()).strip()
    dirs = resolve_dirs(args.user_root)
    effective_tier, effective_path, tiers = resolve_effective_recipe(name, dirs)
    if effective_path is None:
        return 1, {
            "ok": False,
            "error_code": "RECIPE_NOT_FOUND",
            "recipe": name,
            "error": f"Ricetta '{name}' non trovata in Tier 3, Tier 2 o Tier 1.",
        }

    raw_text = effective_path.read_text(encoding="utf-8", errors="replace")
    _, parsed_meta, body = parse_recipe_text(raw_text)
    meta = _ensure_base_meta(parsed_meta, tiers)
    tier3_path = dirs["tier3"] / f"{name}.md"
    status = meta["STATO"].strip().upper()

    if status == "VERIFICATA":
        return 0, {
            "ok": True,
            "action": "noop_already_verified",
            "recipe": name,
            "status": "VERIFICATA",
            "source_tier": effective_tier,
            "tier3_path": str(tier3_path),
        }

    if status == "IN_AGGIORNAMENTO":
        return 0, {
            "ok": True,
            "action": "noop_upgrade_in_progress",
            "recipe": name,
            "status": "IN_AGGIORNAMENTO",
            "source_tier": effective_tier,
            "tier3_path": str(tier3_path),
            "chat_id": meta.get("CHAT_ID", ""),
        }

    existing_chat = meta.get("CHAT_ID", "").strip()
    if not _is_empty_chat(existing_chat) and existing_chat != chat_id:
        return 0, {
            "ok": True,
            "action": "already_marked_other_chat",
            "recipe": name,
            "status": status,
            "existing_chat_id": existing_chat,
            "tier3_path": str(tier3_path),
            "written": False,
        }

    meta["STATO"] = "BOZZA"
    meta["ULTIMO_UTILIZZO"] = used_date
    meta["CHAT_ID"] = chat_id
    meta.pop("AGGIORNAMENTO_AVVIATO", None)

    atomic_write_text(tier3_path, render_recipe_text(meta, body))
    return 0, {
        "ok": True,
        "action": "marked_used",
        "recipe": name,
        "status": "BOZZA",
        "last_used": used_date,
        "chat_id": chat_id,
        "copied_from": effective_tier,
        "tier3_path": str(tier3_path),
        "written": True,
    }


def cmd_start_upgrade(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    name = normalize_recipe_name(args.name)
    current_chat_id = (args.current_chat_id or "").strip()
    if _is_empty_chat(current_chat_id):
        return 1, {"ok": False, "error_code": "INVALID_CHAT_ID", "error": "--current-chat-id non può essere vuoto."}

    dirs = resolve_dirs(args.user_root)
    effective_tier, effective_path, tiers = resolve_effective_recipe(name, dirs)
    if effective_path is None:
        return 1, {
            "ok": False,
            "error_code": "RECIPE_NOT_FOUND",
            "recipe": name,
            "error": f"Ricetta '{name}' non trovata.",
        }

    raw_text = effective_path.read_text(encoding="utf-8", errors="replace")
    _, parsed_meta, body = parse_recipe_text(raw_text)
    meta = _ensure_base_meta(parsed_meta, tiers)
    status = meta["STATO"].strip().upper()
    prev_chat_id = meta.get("CHAT_ID", "").strip()
    tier3_path = dirs["tier3"] / f"{name}.md"

    if status == "VERIFICATA":
        return 0, {
            "ok": True,
            "should_upgrade": False,
            "reason": "ALREADY_VERIFIED",
            "recipe": name,
            "status": status,
            "tier3_path": str(tier3_path),
        }

    if status == "IN_AGGIORNAMENTO":
        started_dt = _parse_iso_utc(meta.get("AGGIORNAMENTO_AVVIATO"))
        stale_minutes = max(1, int(args.stale_minutes))
        if started_dt is not None:
            age_seconds = (datetime.now(timezone.utc) - started_dt).total_seconds()
            if age_seconds < stale_minutes * 60:
                return 0, {
                    "ok": True,
                    "should_upgrade": False,
                    "reason": "UPGRADE_IN_PROGRESS",
                    "recipe": name,
                    "status": status,
                    "started_at": meta.get("AGGIORNAMENTO_AVVIATO", ""),
                    "tier3_path": str(tier3_path),
                }

    if _is_empty_chat(prev_chat_id):
        return 0, {
            "ok": True,
            "should_upgrade": False,
            "reason": "NO_PREVIOUS_CHAT",
            "recipe": name,
            "status": status,
            "tier3_path": str(tier3_path),
        }

    if prev_chat_id == current_chat_id:
        return 0, {
            "ok": True,
            "should_upgrade": False,
            "reason": "SAME_CHAT",
            "recipe": name,
            "status": status,
            "source_chat_id": prev_chat_id,
            "tier3_path": str(tier3_path),
        }

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta["STATO"] = "IN_AGGIORNAMENTO"
    meta["AGGIORNAMENTO_AVVIATO"] = now_iso
    atomic_write_text(tier3_path, render_recipe_text(meta, body))

    logs_dir = Path.home() / ".gemini" / "antigravity" / "brain" / prev_chat_id / ".system_generated" / "logs"
    transcript_path = logs_dir / "transcript.jsonl"
    transcript_full_path = logs_dir / "transcript_full.jsonl"

    return 0, {
        "ok": True,
        "should_upgrade": True,
        "recipe": name,
        "status": "IN_AGGIORNAMENTO",
        "source_tier": effective_tier,
        "tier3_path": str(tier3_path),
        "source_chat_id": prev_chat_id,
        "started_at": now_iso,
        "transcript_path": str(transcript_path),
        "transcript_exists": transcript_path.is_file(),
        "transcript_full_path": str(transcript_full_path),
        "transcript_full_exists": transcript_full_path.is_file(),
    }


def cmd_complete_upgrade(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    name = normalize_recipe_name(args.name)
    dirs = resolve_dirs(args.user_root)
    effective_tier, effective_path, tiers = resolve_effective_recipe(name, dirs)
    tier3_path = dirs["tier3"] / f"{name}.md"
    today_str = date.today().isoformat()

    if args.reset_draft:
        if effective_path is None:
            return 1, {
                "ok": False,
                "error_code": "RECIPE_NOT_FOUND",
                "recipe": name,
                "error": f"Ricetta '{name}' non trovata per reset-draft.",
            }
        raw_text = effective_path.read_text(encoding="utf-8", errors="replace")
        _, parsed_meta, body = parse_recipe_text(raw_text)
        meta = _ensure_base_meta(parsed_meta, tiers)
        meta["STATO"] = "BOZZA"
        meta["ULTIMO_UTILIZZO"] = today_str
        if args.chat_id and not _is_empty_chat(args.chat_id):
            meta["CHAT_ID"] = args.chat_id.strip()
        else:
            meta["CHAT_ID"] = "nessuno"
        meta.pop("AGGIORNAMENTO_AVVIATO", None)
        atomic_write_text(tier3_path, render_recipe_text(meta, body))
        return 0, {
            "ok": True,
            "action": "reset_draft",
            "recipe": name,
            "status": "BOZZA",
            "chat_id": meta["CHAT_ID"],
            "last_used": meta["ULTIMO_UTILIZZO"],
            "tier3_path": str(tier3_path),
        }

    if not args.content_file:
        return 1, {
            "ok": False,
            "error_code": "MISSING_CONTENT",
            "error": "Specificare --content-file <path|-> oppure --reset-draft.",
        }

    if args.content_file == "-":
        new_raw = sys.stdin.read()
    else:
        src_path = Path(args.content_file).expanduser()
        if not src_path.is_file():
            return 1, {
                "ok": False,
                "error_code": "CONTENT_FILE_NOT_FOUND",
                "error": f"File contenuto non trovato: {src_path}",
            }
        new_raw = src_path.read_text(encoding="utf-8")

    if len(new_raw.encode("utf-8")) > MAX_VERIFIED_BYTES:
        return 1, {
            "ok": False,
            "error_code": "CONTENT_TOO_LARGE",
            "error": f"Il contenuto supera il limite massimo di {MAX_VERIFIED_BYTES} byte.",
        }

    existing_meta: Dict[str, str] = {}
    if effective_path is not None:
        _, existing_meta, _ = parse_recipe_text(effective_path.read_text(encoding="utf-8", errors="replace"))

    _, new_meta, new_body = parse_recipe_text(new_raw)
    if not new_body.strip():
        return 1, {
            "ok": False,
            "error_code": "EMPTY_RECIPE_BODY",
            "error": "Il corpo Markdown della ricetta verificata non può essere vuoto.",
        }

    merged_meta = dict(existing_meta)
    merged_meta.update(new_meta)
    merged_meta = _ensure_base_meta(merged_meta, tiers)
    eng_rev = _read_engine_rev(tiers)
    if eng_rev:
        merged_meta["ENGINE_REV"] = eng_rev
    merged_meta["STATO"] = "VERIFICATA"
    merged_meta["ULTIMO_UTILIZZO"] = today_str
    if args.chat_id and not _is_empty_chat(args.chat_id):
        merged_meta["CHAT_ID"] = args.chat_id.strip()
    merged_meta.pop("AGGIORNAMENTO_AVVIATO", None)

    final_text = render_recipe_text(merged_meta, new_body)
    if len(final_text.encode("utf-8")) > MAX_VERIFIED_BYTES:
        return 1, {
            "ok": False,
            "error_code": "CONTENT_TOO_LARGE",
            "error": f"Il file finale supera il limite massimo di {MAX_VERIFIED_BYTES} byte.",
        }

    atomic_write_text(tier3_path, final_text)
    return 0, {
        "ok": True,
        "action": "completed_upgrade",
        "recipe": name,
        "status": "VERIFICATA",
        "engine_rev": merged_meta.get("ENGINE_REV", "1"),
        "last_used": merged_meta["ULTIMO_UTILIZZO"],
        "chat_id": merged_meta.get("CHAT_ID", ""),
        "bytes": len(final_text.encode("utf-8")),
        "tier3_path": str(tier3_path),
    }


def _describe_recipe(name: str, dirs: Dict[str, Path]) -> Dict[str, Any]:
    tier_label, eff_path, tiers = resolve_effective_recipe(name, dirs)
    eff_meta: Dict[str, str] = {}
    has_meta = False
    if eff_path and eff_path.is_file():
        has_meta, eff_meta, _ = parse_recipe_text(eff_path.read_text(encoding="utf-8", errors="replace"))

    eng_rev_str = _read_engine_rev(tiers)
    eng_rev_int = _parse_int_rev(eng_rev_str)
    tier3_rev_str: Optional[str] = None
    tier3_rev_int: Optional[int] = None
    if tiers["tier3"] is not None:
        _, t3_meta, _ = parse_recipe_text(tiers["tier3"].read_text(encoding="utf-8", errors="replace"))
        tier3_rev_str = t3_meta.get("ENGINE_REV")
        tier3_rev_int = _parse_int_rev(tier3_rev_str)

    engine_newer = bool(
        tiers["tier3"] is not None
        and eng_rev_int is not None
        and (tier3_rev_int is None or eng_rev_int > tier3_rev_int)
    )

    return {
        "name": name,
        "tier": tier_label,
        "path": str(eff_path) if eff_path else None,
        "has_meta": has_meta,
        "status": eff_meta.get("STATO", "") if has_meta else "",
        "interface": eff_meta.get("INTERFACCIA", "") if has_meta else "",
        "processes": eff_meta.get("PROCESSI", "") if has_meta else "",
        "engine_rev": eng_rev_str,
        "tier3_engine_rev": tier3_rev_str,
        "engine_newer": engine_newer,
        "last_used": eff_meta.get("ULTIMO_UTILIZZO", "") if has_meta else "",
        "chat_id": eff_meta.get("CHAT_ID", "") if has_meta else "",
        "has_tier3_override": tiers["tier3"] is not None,
    }


def cmd_status(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    dirs = resolve_dirs(args.user_root)
    if args.name:
        name = normalize_recipe_name(args.name)
        info = _describe_recipe(name, dirs)
        if info["tier"] is None:
            return 1, {"ok": False, "error_code": "RECIPE_NOT_FOUND", "recipe": name, "error": f"Ricetta '{name}' non trovata."}
        return 0, {"ok": True, "user_root": str(dirs["user_root"]), "tier3_dir": str(dirs["tier3"]), "recipe": info}

    names = set()
    for key in ("tier1", "tier2", "tier3"):
        names.update(scan_tier_files(dirs[key]).keys())

    recipes = [_describe_recipe(n, dirs) for n in sorted(names)]
    return 0, {
        "ok": True,
        "user_root": str(dirs["user_root"]),
        "tier3_dir": str(dirs["tier3"]),
        "count": len(recipes),
        "recipes": recipes,
    }


def cmd_new_draft(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    name = normalize_recipe_name(args.name)
    dirs = resolve_dirs(args.user_root)
    target_dir = dirs["tier2"] if args.engine else dirs["tier3"]
    target_path = target_dir / f"{name}.md"
    if target_path.exists() and not args.force:
        return 1, {
            "ok": False,
            "error_code": "ALREADY_EXISTS",
            "error": f"Esiste già '{target_path}'. Usa --force per sovrascrivere.",
        }

    title = (args.title or name.replace("_", " ").replace("-", " ").title()).strip()
    processes = ",".join(p.strip().lower() for p in (args.processes or "").split(",") if p.strip())
    meta: Dict[str, str] = {
        "STATO": "BOZZA",
        "INTERFACCIA": args.interface.strip(),
        "ENGINE_REV": "1",
        "ULTIMO_UTILIZZO": "Mai utilizzato",
        "CHAT_ID": "nessuno",
    }
    if processes:
        meta["PROCESSI"] = processes

    body = (
        f"# Ricetta App: {title}\n\n"
        f"- **Interfaccia**: {args.interface.strip()}\n"
        f"- **Nota**: Istruzioni iniziali in stato BOZZA — verificare con `cu_inspect` / `com_inspect` al primo utilizzo.\n\n"
        f"## Flusso Operativo Iniziale\n"
        f"1. Verifica la finestra con `cu_observe` e ispeziona i controlli (`cu_inspect(mode:\"snapshot\", interactive_only:true)`).\n"
        f"2. Se l'app espone COM in `com_discover`, verifica i membri reali con `cu_script(mode:\"com_inspect\")` prima di usare `com_eval`.\n"
        f"3. Applica Safe Drafts by Default: fermati prima di invii, conferme irreversibili o eliminazioni.\n"
    )
    rendered = render_recipe_text(meta, body)
    if len(rendered.encode("utf-8")) > 3500:
        return 1, {"ok": False, "error_code": "DRAFT_TOO_LARGE", "error": "Scaffold bozza supera 3500 byte."}

    atomic_write_text(target_path, rendered)
    return 0, {
        "ok": True,
        "action": "created_draft",
        "recipe": name,
        "tier": "tier2" if args.engine else "tier3",
        "path": str(target_path),
        "bytes": len(rendered.encode("utf-8")),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Tracker deterministico per ricette computer-use (BOZZA -> VERIFICATA).")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_mark = sub.add_parser("mark-used", help="Registra il primo utilizzo di una BOZZA in Tier 3.")
    p_mark.add_argument("name")
    p_mark.add_argument("--chat-id", required=True)
    p_mark.add_argument("--date", default=None)
    p_mark.add_argument("--user-root", default=None)
    p_mark.add_argument("--json", action="store_true")

    p_start = sub.add_parser("start-upgrade", help="Valuta le guardie e avvia l'upgrade asincrono in Tier 3.")
    p_start.add_argument("name")
    p_start.add_argument("--current-chat-id", required=True)
    p_start.add_argument("--stale-minutes", type=int, default=15)
    p_start.add_argument("--user-root", default=None)
    p_start.add_argument("--json", action="store_true")

    p_comp = sub.add_parser("complete-upgrade", help="Finalizza la ricetta VERIFICATA in Tier 3 o esegue --reset-draft.")
    p_comp.add_argument("name")
    grp = p_comp.add_mutually_exclusive_group(required=True)
    grp.add_argument("--content-file", default=None)
    grp.add_argument("--reset-draft", action="store_true")
    p_comp.add_argument("--chat-id", default=None)
    p_comp.add_argument("--user-root", default=None)
    p_comp.add_argument("--json", action="store_true")

    p_stat = sub.add_parser("status", help="Stato ricette Engine + Tier 3.")
    p_stat.add_argument("name", nargs="?", default=None)
    p_stat.add_argument("--user-root", default=None)
    p_stat.add_argument("--json", action="store_true")

    p_new = sub.add_parser("new-draft", help="Genera uno scaffold BOZZA canonico.")
    p_new.add_argument("name")
    p_new.add_argument("--interface", required=True)
    p_new.add_argument("--processes", default="")
    p_new.add_argument("--title", default="")
    p_new.add_argument("--engine", action="store_true")
    p_new.add_argument("--user-root", default=None)
    p_new.add_argument("--force", action="store_true")
    p_new.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.subcommand == "mark-used":
            code, res = cmd_mark_used(args)
        elif args.subcommand == "start-upgrade":
            code, res = cmd_start_upgrade(args)
        elif args.subcommand == "complete-upgrade":
            code, res = cmd_complete_upgrade(args)
        elif args.subcommand == "status":
            code, res = cmd_status(args)
        elif args.subcommand == "new-draft":
            code, res = cmd_new_draft(args)
        else:
            code, res = 1, {"ok": False, "error": f"Subcomando sconosciuto: {args.subcommand}"}
    except ValueError as exc:
        code, res = 1, {"ok": False, "error_code": "INVALID_INPUT", "error": str(exc)}

    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
