#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/todo_manager.py
---------------------
Motore ToDo Provider-Agnostico per la Back-Office Agents Suite.

Architettura a provider (Adapter pattern) progettata per integrare strumenti
esterni reali di qualità (Google Keep in testa, Google Tasks, Checklist Markdown
condivisa, oltre a fallback JSON locale) mantenendo un'unica interfaccia CLI/Python.
"""

from __future__ import annotations

import argparse
import calendar
import datetime
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional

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

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import workspace_paths  # noqa: E402

_NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_SUBPROCESS_KWARGS: Dict[str, Any] = {"creationflags": _NO_WINDOW_FLAG} if _NO_WINDOW_FLAG else {}


SUPPORTED_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "google_keep": {
        "id": "google_keep",
        "name": "Google Keep (Consigliato)",
        "quality_tier": "gold",
        "description": (
            "Nota condivisa 'ToDo Back-Office' sincronizzabile con Google Keep "
            "(account Google dell'utente) + specchio fisico Markdown locale/work."
        ),
        "live_sync_status": "pending_keep_connector",
    },
    "google_tasks": {
        "id": "google_tasks",
        "name": "Google Tasks",
        "quality_tier": "gold",
        "description": (
            "Task list Google Workspace integrata in Gmail/Calendar "
            "(connettore OAuth in predisposizione, fallback locale attivo)."
        ),
        "live_sync_status": "pending_tasks_connector",
    },
    "markdown_sync": {
        "id": "markdown_sync",
        "name": "Checklist Markdown Condivisa (ToDo_BackOffice.md)",
        "quality_tier": "silver",
        "description": (
            "File fisico .md con checkbox '- [ ]' leggibile su Drive/PC/mobile "
            "e modificabile a 4 mani."
        ),
        "live_sync_status": "active_file_sync",
    },
    "local_json": {
        "id": "local_json",
        "name": "Archivio Locale JSON (Fallback Deterministico)",
        "quality_tier": "baseline",
        "description": "Persistenza strutturata locale in <USER_ROOT>/data/todo_backlog.json.",
        "live_sync_status": "active_local",
    },
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "schema_version": "1.0",
    "active_provider": "google_keep",
    "keep_note_title": "ToDo Back-Office",
    "keep_live_sync": True,
    "keep_cdp_port": 9223,
    "markdown_filename": "ToDo_BackOffice.md",
    "mirror_to_work_dir": True,
    "preferred_providers": ["google_keep", "google_tasks", "markdown_sync", "local_json"],
}


DEFAULT_TIME_SLOTS: Dict[str, str] = {
    "morning": "08:30",
    "afternoon": "14:30",
    "evening": "18:30",
}

VALID_ACTION_MODES = ("none", "remind_only", "agent_task")
VALID_EXPECTED_OUTPUTS = ("reminder", "email_draft", "report_doc", "summary")
VALID_EXECUTION_STATES = (
    "none",
    "scheduled",
    "pending",
    "deferred_offline",
    "retry_pending",
    "running",
    "ready",
    "notified",
    "snoozed",
    "expired_notice",
    "failed",
    "done",
)
VALID_RECURRENCES = ("", "daily", "weekdays", "weekly", "monthly")


def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _parse_hhmm(hhmm: str, fallback: str = "08:30") -> tuple[int, int]:
    raw = str(hhmm or fallback).strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", raw)
    if not m:
        m = re.match(r"^(\d{1,2}):(\d{2})$", fallback)
    if not m:
        return 8, 30
    return max(0, min(23, int(m.group(1)))), max(0, min(59, int(m.group(2))))


def resolve_trigger_at(
    raw_trigger: str = "",
    slot: str = "",
    due: str = "",
    time_slots: Optional[Dict[str, str]] = None,
    now_dt: Optional[datetime.datetime] = None,
) -> str:
    """Risolve trigger_at in formato YYYY-MM-DDTHH:MM:SS oppure ''."""
    slots = dict(DEFAULT_TIME_SLOTS)
    if isinstance(time_slots, dict):
        for k, v in time_slots.items():
            if k in slots and str(v or "").strip():
                slots[k] = str(v).strip()

    now = now_dt or datetime.datetime.now()
    raw = str(raw_trigger or "").strip()
    clean_slot = str(slot or "").strip().lower()
    clean_due = str(due or "").strip()

    if raw:
        low = raw.lower()
        rel_m = re.match(r"^\+(\d+)\s*([mh])$", low)
        if rel_m:
            qty = int(rel_m.group(1))
            unit = rel_m.group(2)
            delta = datetime.timedelta(minutes=qty) if unit == "m" else datetime.timedelta(hours=qty)
            return (now + delta).strftime("%Y-%m-%dT%H:%M:%S")

        preset_m = re.match(r"^(today|tomorrow)_(morning|afternoon|evening)$", low)
        if preset_m:
            day_offset = 0 if preset_m.group(1) == "today" else 1
            hh, mm = _parse_hhmm(slots.get(preset_m.group(2), "08:30"))
            target_date = now.date() + datetime.timedelta(days=day_offset)
            return datetime.datetime(target_date.year, target_date.month, target_date.day, hh, mm, 0).strftime(
                "%Y-%m-%dT%H:%M:%S"
            )

        iso_full = re.match(r"^(\d{4}-\d{2}-\d{2})[T\s](\d{1,2}):(\d{2})(?::(\d{2}))?$", raw)
        if iso_full:
            try:
                d = datetime.date.fromisoformat(iso_full.group(1))
                hh = int(iso_full.group(2))
                mm = int(iso_full.group(3))
                ss = int(iso_full.group(4) or 0)
                return datetime.datetime(d.year, d.month, d.day, hh, mm, ss).strftime("%Y-%m-%dT%H:%M:%S")
            except ValueError:
                return ""

        date_only = re.match(r"^(\d{4}-\d{2}-\d{2})$", raw)
        if date_only:
            try:
                d = datetime.date.fromisoformat(date_only.group(1))
                hh, mm = _parse_hhmm(slots.get(clean_slot or "morning", slots["morning"]))
                return datetime.datetime(d.year, d.month, d.day, hh, mm, 0).strftime("%Y-%m-%dT%H:%M:%S")
            except ValueError:
                return ""

    if clean_due:
        date_only = re.match(r"^(\d{4}-\d{2}-\d{2})$", clean_due)
        if date_only:
            try:
                d = datetime.date.fromisoformat(date_only.group(1))
                hh, mm = _parse_hhmm(slots.get(clean_slot or "morning", slots["morning"]))
                return datetime.datetime(d.year, d.month, d.day, hh, mm, 0).strftime("%Y-%m-%dT%H:%M:%S")
            except ValueError:
                return ""

    if clean_slot in slots:
        hh, mm = _parse_hhmm(slots[clean_slot])
        candidate = datetime.datetime(now.year, now.month, now.day, hh, mm, 0)
        if candidate <= now:
            candidate += datetime.timedelta(days=1)
        return candidate.strftime("%Y-%m-%dT%H:%M:%S")

    return ""


def compute_next_recurrence(current_iso: str, recurrence: str) -> str:
    """Calcola la prossima occorrenza ISO (YYYY-MM-DDTHH:MM:SS) per daily/weekdays/weekly/monthly."""
    rec = str(recurrence or "").strip().lower()
    if rec not in ("daily", "weekdays", "weekly", "monthly"):
        return ""
    raw = str(current_iso or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.datetime.fromisoformat(raw.replace(" ", "T"))
    except ValueError:
        return ""

    if rec == "daily":
        nxt = dt + datetime.timedelta(days=1)
    elif rec == "weekdays":
        nxt = dt + datetime.timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += datetime.timedelta(days=1)
    elif rec == "weekly":
        nxt = dt + datetime.timedelta(days=7)
    else:  # monthly
        year = dt.year + (1 if dt.month == 12 else 0)
        month = 1 if dt.month == 12 else dt.month + 1
        last_day = calendar.monthrange(year, month)[1]
        day = min(dt.day, last_day)
        nxt = dt.replace(year=year, month=month, day=day)
    return nxt.strftime("%Y-%m-%dT%H:%M:%S")


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            shutil.copy2(path, Path(f"{path}.bak"))
        except OSError:
            pass
    tmp_path = Path(f"{path}.{os.getpid()}.tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def load_todo_config(user_root: Optional[Path] = None) -> Dict[str, Any]:
    u_root = Path(user_root).resolve() if user_root else workspace_paths.get_user_root()
    cfg_path = workspace_paths.get_user_config_dir(user_root=u_root) / "todo_config.json"
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update({k: v for k, v in raw.items() if v is not None})
        except Exception:
            pass
    if cfg.get("active_provider") not in SUPPORTED_PROVIDERS:
        cfg["active_provider"] = "google_keep"
    return cfg


def _default_backlog(provider_id: str) -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "provider": provider_id,
        "updated_at": now_iso(),
        "items": [],
    }


def _load_backlog(backlog_path: Path, provider_id: str) -> Dict[str, Any]:
    if not backlog_path.is_file():
        return _default_backlog(provider_id)
    try:
        data = json.loads(backlog_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except Exception as exc:
        print(
            f"[todo_manager] Warning: impossibile leggere {backlog_path} ({exc}); tento fallback .bak.",
            file=sys.stderr,
        )
        bak_path = Path(f"{backlog_path}.bak")
        if bak_path.is_file():
            try:
                bak_data = json.loads(bak_path.read_text(encoding="utf-8"))
                if isinstance(bak_data, dict) and isinstance(bak_data.get("items"), list):
                    return bak_data
            except Exception:
                pass
    return _default_backlog(provider_id)


def _render_markdown_checklist(
    items: List[Dict[str, Any]],
    title: str,
    provider_id: str,
    sync_note: str,
) -> str:
    open_items = [it for it in items if it.get("status") != "done"]
    regular_open = [it for it in open_items if str(it.get("origin") or "") != "auto_chat_loop"]
    auto_loops = [it for it in open_items if str(it.get("origin") or "") == "auto_chat_loop"]
    done_items = [it for it in items if it.get("status") == "done"]
    lines: List[str] = [
        f"# {title}",
        "",
        f"> Provider attivo: `{provider_id}` | Stato sync: `{sync_note}` | Aggiornato: `{now_iso()}`",
        "",
        f"## Da fare ({len(regular_open)})",
        "",
    ]

    def _append_open_item(it: Dict[str, Any]) -> None:
        ai_tag = "[AI] " if str(it.get("action_mode") or "") == "agent_task" else ""
        parts = [f"- [ ] **{ai_tag}{it.get('title', '')}**"]
        meta: List[str] = []
        if it.get("category"):
            meta.append(f"cat:{it['category']}")
        if it.get("ref"):
            meta.append(f"rif:{it['ref']}")
        if it.get("entity"):
            meta.append(f"ent:{it['entity']}")
        if it.get("trigger_at"):
            meta.append(f"trigger:{str(it['trigger_at'])[:16].replace('T', ' ')}")
        elif it.get("due"):
            meta.append(f"entro:{it['due']}")
        if it.get("priority"):
            meta.append(f"prio:{it['priority']}")
        meta.append(f"id:{it.get('id')}")
        parts.append(f" `({' | '.join(meta)})`")
        lines.append("".join(parts))
        if it.get("notes"):
            lines.append(f"  - Nota: {it['notes']}")
        if it.get("link"):
            lines.append(f"  - Link: {it['link']}")

    if not regular_open:
        lines.append("- *(Nessuna attività aperta)*")
    else:
        for it in regular_open:
            _append_open_item(it)

    if auto_loops:
        lines.extend(["", f"## Pratiche in sospeso (auto) ({len(auto_loops)})", ""])
        for it in auto_loops:
            _append_open_item(it)

    lines.extend(["", f"## Completate ({len(done_items)})", ""])
    if not done_items:
        lines.append("- *(Nessuna attività completata)*")
    else:
        for it in done_items[-20:]:
            ref_txt = f" [{it['ref']}]" if it.get("ref") else ""
            lines.append(f"- [x] ~~{it.get('title', '')}~~{ref_txt} `(id:{it.get('id')})`")
    lines.append("")
    return "\n".join(lines)


class BaseTodoProvider(ABC):
    provider_id: str = "base"

    def __init__(self, user_root: Path, config: Dict[str, Any]) -> None:
        self.user_root = user_root
        self.config = config
        self.data_dir = workspace_paths.get_user_data_dir(user_root=user_root)
        self.backlog_path = self.data_dir / "todo_backlog.json"
        md_name = str(config.get("markdown_filename") or "ToDo_BackOffice.md")
        self.markdown_path = self.data_dir / md_name

    def _mirror_markdown(self, md_text: str) -> Optional[Path]:
        atomic_write_text(self.markdown_path, md_text)
        if self.config.get("mirror_to_work_dir", True):
            try:
                work_dir = workspace_paths.get_work_dir(user_root=self.user_root)
                if work_dir is not None and work_dir.is_dir():
                    mirror_path = work_dir / self.markdown_path.name
                    atomic_write_text(mirror_path, md_text)
                    return mirror_path
            except Exception:
                pass
        return None

    @abstractmethod
    def status(self) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def add(
        self,
        title: str,
        category: str = "generale",
        ref: str = "",
        due: str = "",
        priority: str = "media",
        notes: str = "",
        link: str = "",
        origin: str = "user_explicit",
        sync_to_keep: Optional[bool] = None,
        conv_id: str = "",
        entity: str = "",
        files: Optional[List[str]] = None,
        trigger_at: str = "",
        slot: str = "",
        action_mode: str = "none",
        action_prompt: str = "",
        user_request: str = "",
        expected_output: str = "reminder",
        recurrence: str = "",
        time_slots: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def list_items(
        self,
        status_filter: str = "open",
        category: Optional[str] = None,
        origin: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    @abstractmethod
    def mark_done(self, task_id: str) -> Dict[str, Any]:
        raise NotImplementedError


class LocalJsonTodoProvider(BaseTodoProvider):
    provider_id = "local_json"

    def _sync_extra(self, backlog: Dict[str, Any]) -> Optional[Path]:
        return None

    def _connector_meta(self) -> Dict[str, Any]:
        info = SUPPORTED_PROVIDERS[self.provider_id]
        return {
            "provider": self.provider_id,
            "provider_name": info["name"],
            "sync_status": info["live_sync_status"],
        }

    def status(self) -> Dict[str, Any]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        items = backlog.get("items", [])
        open_count = sum(1 for it in items if it.get("status") != "done")
        done_count = sum(1 for it in items if it.get("status") == "done")
        meta = self._connector_meta()
        meta.update({
            "backlog_path": str(self.backlog_path),
            "physical_file": str(self.markdown_path) if self.markdown_path.exists() else None,
            "open_count": open_count,
            "done_count": done_count,
            "total_count": len(items),
        })
        return meta

    def add(
        self,
        title: str,
        category: str = "generale",
        ref: str = "",
        due: str = "",
        priority: str = "media",
        notes: str = "",
        link: str = "",
        origin: str = "user_explicit",
        sync_to_keep: Optional[bool] = None,
        conv_id: str = "",
        entity: str = "",
        files: Optional[List[str]] = None,
        trigger_at: str = "",
        slot: str = "",
        action_mode: str = "none",
        action_prompt: str = "",
        user_request: str = "",
        expected_output: str = "reminder",
        recurrence: str = "",
        time_slots: Optional[Dict[str, str]] = None,
        async_sync: bool = False,
    ) -> Dict[str, Any]:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Il titolo della task ToDo non può essere vuoto.")
        clean_origin = (origin or "user_explicit").strip().lower()
        if clean_origin not in ("user_explicit", "workflow", "auto_chat_loop", "remote", "keep_manual"):
            clean_origin = "user_explicit"
        resolved_sync_to_keep = (
            (clean_origin != "auto_chat_loop") if sync_to_keep is None else bool(sync_to_keep)
        )
        clean_files = [str(f).strip() for f in (files or []) if str(f).strip()]

        clean_due = (due or "").strip()
        clean_action_mode = (action_mode or "none").strip().lower()
        if clean_action_mode not in VALID_ACTION_MODES:
            clean_action_mode = "none"
        clean_action_prompt = (action_prompt or "").strip()
        clean_user_request = (user_request or "").strip()
        clean_expected_output = (expected_output or "reminder").strip().lower()
        if clean_expected_output not in VALID_EXPECTED_OUTPUTS:
            clean_expected_output = "reminder"
        clean_recurrence = (recurrence or "").strip().lower()
        if clean_recurrence not in VALID_RECURRENCES:
            clean_recurrence = ""

        resolved_trigger = resolve_trigger_at(
            trigger_at,
            slot,
            clean_due if (clean_action_mode != "none" or slot or trigger_at) else "",
            time_slots=time_slots,
        )
        if clean_action_prompt and clean_action_mode == "none":
            clean_action_mode = "agent_task"
        if resolved_trigger and clean_action_mode == "none":
            clean_action_mode = "remind_only"
        execution_state = "scheduled" if (clean_action_mode != "none" and resolved_trigger) else "none"
        clean_due = clean_due or (resolved_trigger[:10] if resolved_trigger else "")

        backlog = _load_backlog(self.backlog_path, self.provider_id)
        task_id = f"todo_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
        meta = self._connector_meta()
        item: Dict[str, Any] = {
            "id": task_id,
            "title": clean_title,
            "category": (category or "generale").strip().lower(),
            "ref": (ref or "").strip(),
            "due": clean_due,
            "priority": (priority or "media").strip().lower(),
            "notes": (notes or "").strip(),
            "link": (link or "").strip(),
            "origin": clean_origin,
            "sync_to_keep": resolved_sync_to_keep,
            "conv_id": (conv_id or "").strip(),
            "entity": (entity or "").strip(),
            "files": clean_files,
            "status": "open",
            "provider": self.provider_id,
            "sync_status": meta["sync_status"] if resolved_sync_to_keep else "local_only",
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "done_at": None,
            "trigger_at": resolved_trigger,
            "action_mode": clean_action_mode,
            "action_prompt": clean_action_prompt,
            "user_request": clean_user_request,
            "expected_output": clean_expected_output,
            "execution_state": execution_state,
            "recurrence": clean_recurrence,
            "last_triggered_at": None,
            "snoozed_until": None,
            "linked_event_id": None,
            "deliverable": {},
        }
        if self.provider_id == "google_keep":
            item["keep_note_title"] = str(self.config.get("keep_note_title") or "ToDo Back-Office")
        backlog["provider"] = self.provider_id
        backlog["updated_at"] = now_iso()
        backlog["items"].append(item)
        atomic_write_json(self.backlog_path, backlog)
        mirror_path = self._sync_extra(backlog)
        try:
            export_scheduled_tasks_snapshot(self.user_root)
        except Exception:
            pass
        return {
            "ok": True,
            "item": item,
            "backlog_path": str(self.backlog_path),
            "physical_file": str(self.markdown_path) if self.markdown_path.exists() else None,
            "mirror_path": str(mirror_path) if mirror_path else None,
            **meta,
            "sync_status": item["sync_status"],
        }

    def list_items(
        self,
        status_filter: str = "open",
        category: Optional[str] = None,
        origin: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        items = backlog.get("items", [])
        out: List[Dict[str, Any]] = []
        clean_origin = origin.strip().lower() if origin and origin.strip().lower() != "all" else None
        for it in items:
            st = it.get("status", "open")
            if status_filter == "open" and st == "done":
                continue
            if status_filter == "done" and st != "done":
                continue
            if category and (it.get("category") or "").lower() != category.strip().lower():
                continue
            if clean_origin and str(it.get("origin") or "user_explicit").lower() != clean_origin:
                continue
            out.append(it)
        return out

    def promote_to_keep(self, task_id: str, async_sync: bool = False) -> Dict[str, Any]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        target = None
        for it in backlog.get("items", []):
            if it.get("id") == task_id or (task_id and it.get("ref") == task_id):
                it["sync_to_keep"] = True
                it["sync_status"] = "pending_keep_connector"
                it["updated_at"] = now_iso()
                target = it
                break
        if target is None:
            raise KeyError(f"Task ToDo non trovata: {task_id}")
        backlog["updated_at"] = now_iso()
        atomic_write_json(self.backlog_path, backlog)
        mirror_path = self._sync_extra(backlog)
        return {
            "ok": True,
            "item": target,
            "backlog_path": str(self.backlog_path),
            "physical_file": str(self.markdown_path) if self.markdown_path.exists() else None,
            "mirror_path": str(mirror_path) if mirror_path else None,
            **self._connector_meta(),
        }

    def list_scheduled(self, include_done: bool = False) -> List[Dict[str, Any]]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        out: List[Dict[str, Any]] = []
        finished_states = {"ready", "notified", "expired_notice", "cancelled", "done"}
        for it in backlog.get("items", []):
            if not include_done and it.get("status") == "done":
                continue
            exec_state = str(it.get("execution_state") or "").strip().lower()
            if not include_done and exec_state in finished_states:
                continue
            has_mode = str(it.get("action_mode") or "none").lower() != "none"
            has_trigger = bool(str(it.get("trigger_at") or "").strip())
            if has_mode or has_trigger:
                out.append(it)
        out.sort(key=lambda x: str(x.get("trigger_at") or "9999-12-31T23:59:59"))
        return out

    def update_item(
        self,
        task_id: str,
        patch: Dict[str, Any],
        sync_remote_snapshot: bool = True,
    ) -> Dict[str, Any]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        target = None
        for it in backlog.get("items", []):
            if it.get("id") == task_id or (task_id and it.get("ref") == task_id):
                for k, v in (patch or {}).items():
                    if k != "id":
                        it[k] = v
                it["updated_at"] = now_iso()
                target = it
                break
        if target is None:
            raise KeyError(f"Task ToDo non trovata: {task_id}")
        backlog["updated_at"] = now_iso()
        atomic_write_json(self.backlog_path, backlog)
        mirror_path = self._sync_extra(backlog)
        if sync_remote_snapshot:
            try:
                export_scheduled_tasks_snapshot(self.user_root)
            except Exception:
                pass
        return {
            "ok": True,
            "item": target,
            "backlog_path": str(self.backlog_path),
            "physical_file": str(self.markdown_path) if self.markdown_path.exists() else None,
            "mirror_path": str(mirror_path) if mirror_path else None,
            **self._connector_meta(),
        }

    def snooze(
        self,
        task_id: str,
        preset_or_iso: str,
        time_slots: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        new_trigger = resolve_trigger_at(raw_trigger=preset_or_iso, time_slots=time_slots)
        if not new_trigger:
            raise ValueError(f"Valore snooze non valido: {preset_or_iso}")
        patch: Dict[str, Any] = {
            "trigger_at": new_trigger,
            "snoozed_until": new_trigger,
            "due": new_trigger[:10],
            "execution_state": "scheduled",
            "status": "open",
        }
        return self.update_item(task_id, patch, sync_remote_snapshot=True)

    def cancel_schedule(self, task_id: str) -> Dict[str, Any]:
        patch: Dict[str, Any] = {
            "action_mode": "none",
            "execution_state": "none",
            "trigger_at": "",
        }
        return self.update_item(task_id, patch, sync_remote_snapshot=True)

    def mark_done(self, task_id: str, async_sync: bool = False) -> Dict[str, Any]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        target = None
        for it in backlog.get("items", []):
            if it.get("id") == task_id or (task_id and it.get("ref") == task_id and it.get("status") != "done"):
                it["status"] = "done"
                it["execution_state"] = "done"
                it["done_at"] = now_iso()
                it["updated_at"] = now_iso()
                target = it
                break
        if target is None:
            raise KeyError(f"Task ToDo non trovata: {task_id}")
        backlog["updated_at"] = now_iso()
        atomic_write_json(self.backlog_path, backlog)
        mirror_path = self._sync_extra(backlog)
        try:
            export_scheduled_tasks_snapshot(self.user_root)
        except Exception:
            pass
        return {
            "ok": True,
            "item": target,
            "backlog_path": str(self.backlog_path),
            "physical_file": str(self.markdown_path) if self.markdown_path.exists() else None,
            "mirror_path": str(mirror_path) if mirror_path else None,
            **self._connector_meta(),
        }


class MarkdownSyncTodoProvider(LocalJsonTodoProvider):
    provider_id = "markdown_sync"

    def _sync_extra(self, backlog: Dict[str, Any]) -> Optional[Path]:
        title = str(self.config.get("keep_note_title") or "ToDo Back-Office")
        md_text = _render_markdown_checklist(
            backlog.get("items", []),
            title=title,
            provider_id=self.provider_id,
            sync_note="active_file_sync",
        )
        return self._mirror_markdown(md_text)


def _is_cdp_port_alive(port: int = 9223) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/version", timeout=1.5) as resp:
            return int(resp.status) == 200
    except Exception:
        return False


def _ensure_chrome_hidden(port: int = 9223, url: Optional[str] = "https://keep.google.com/") -> bool:
    if _is_cdp_port_alive(port):
        return True
    cb_script = TOOLS_DIR / "chrome_backoffice.py"
    if not cb_script.is_file():
        return False
    cmd = [sys.executable, str(cb_script), "start", "--hidden", "--port", str(int(port))]
    if url:
        cmd.extend(["--url", url])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            **_SUBPROCESS_KWARGS,
        )
        return proc.returncode == 0 and _is_cdp_port_alive(port)
    except Exception:
        return False


KEEP_IDLE_STOP_MINUTES = 10


def _cancel_chrome_idle_stop(port: int = 9223) -> None:
    try:
        import chrome_backoffice  # type: ignore

        chrome_backoffice.cancel_idle_timer(port=int(port), remove_task=False)
    except Exception:
        pass


def _enforce_chrome_hidden(
    port: int = 9223,
    only_if_offscreen: bool = False,
    idle_stop_minutes: Optional[float] = None,
    armed_by: str = "todo_manager",
) -> None:
    cb_script = TOOLS_DIR / "chrome_backoffice.py"
    if not cb_script.is_file():
        return
    cmd = [sys.executable, str(cb_script), "hide", "--port", str(int(port))]
    if only_if_offscreen:
        cmd.append("--if-offscreen")
    if idle_stop_minutes is not None and float(idle_stop_minutes) > 0:
        cmd.extend(["--idle-stop", str(idle_stop_minutes), "--armed-by", armed_by])
    try:
        subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            **_SUBPROCESS_KWARGS,
        )
    except Exception:
        pass


def _sync_google_keep_cdp(
    note_title: str,
    item_text: str = "",
    ref: str = "",
    done: bool = False,
    action: str = "sync_item",
    items: Optional[List[Dict[str, Any]]] = None,
    port: int = 9223,
) -> Dict[str, Any]:
    cdp_script = TOOLS_DIR / "google_keep_cdp.cjs"
    if not cdp_script.is_file():
        return {"ok": False, "status": "missing_keep_cdp_script"}
    was_running = _is_cdp_port_alive(port)
    if not _ensure_chrome_hidden(port=port):
        return {"ok": False, "status": "chrome_backoffice_offline"}
    _cancel_chrome_idle_stop(port=port)
    payload: Dict[str, Any] = {
        "action": action,
        "port": int(port),
        "noteTitle": note_title,
        "itemText": item_text,
        "ref": ref,
        "done": bool(done),
    }
    if items is not None:
        payload["items"] = items
    batch_len = len(items) if items else 1
    sub_timeout = max(35, min(120, 25 + 3 * batch_len))
    try:
        node_exe = workspace_paths.resolve_node_exe("node") or "node"
        proc = subprocess.run(
            [node_exe, str(cdp_script)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=sub_timeout,
            **_SUBPROCESS_KWARGS,
        )
        out = (proc.stdout or "").strip()
        if out:
            last_line = out.splitlines()[-1].strip()
            return json.loads(last_line)
        return {"ok": False, "status": "empty_output", "stderr": (proc.stderr or "").strip()[:300]}
    except Exception as exc:
        return {"ok": False, "status": "error", "error": str(exc)}
    finally:
        _enforce_chrome_hidden(
            port=port,
            only_if_offscreen=was_running,
            idle_stop_minutes=KEEP_IDLE_STOP_MINUTES,
            armed_by="todo_manager",
        )


def is_remote_todo_mode() -> bool:
    """True quando i promemoria vanno accodati su Git per Google Keep locale (VM Linux remota)."""
    raw = os.environ.get("BACKOFFICE_TODO_REMOTE_QUEUE", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    try:
        import runtime_env  # noqa: E402
        return runtime_env.is_remote_linux_vm()
    except Exception:
        return False


_REMOTE_QUEUE_SEQ = itertools.count(1)


def get_remote_todo_queue_dir(user_root: Path) -> Path:
    return Path(user_root).resolve() / "notifiche" / "todo_queue"


def enqueue_remote_todo_event(
    user_root: Path,
    action: str,
    item: Dict[str, Any],
    git_commit: bool = True,
    push: bool = True,
) -> Dict[str, Any]:
    """Scrive un evento append-only in `<USER_ROOT>/notifiche/todo_queue/` e lo committa su Git."""
    qdir = get_remote_todo_queue_dir(user_root)
    qdir.mkdir(parents=True, exist_ok=True)
    seq_n = next(_REMOTE_QUEUE_SEQ)
    ev_id = f"tq_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{seq_n:06d}_{uuid.uuid4().hex[:4]}"
    qfile = qdir / f"{ev_id}.json"
    payload = {
        "schema_version": "1.0",
        "event_id": ev_id,
        "action": str(action or "add").strip().lower(),
        "origin": "remote",
        "created_at": now_iso(),
        "item": dict(item),
    }
    atomic_write_json(qfile, payload)
    res: Dict[str, Any] = {
        "ok": True,
        "queued_locally": True,
        "git_pushed": False,
        "event_id": ev_id,
        "queue_file": str(qfile),
    }
    if git_commit:
        try:
            import user_repo_git  # noqa: E402
            ref_lbl = str(item.get("ref") or item.get("id") or ev_id)
            git_res = user_repo_git.commit_and_push_paths(
                user_root,
                [qfile],
                f"todo-queue: {payload['action']} {ref_lbl}",
                push=push,
            )
            res["git"] = git_res
            res["git_pushed"] = bool(git_res.get("pushed"))
            if push and not git_res.get("ok") and not git_res.get("skipped_push"):
                res["ok"] = False
                res["git_error"] = git_res.get("stderr") or git_res.get("error") or git_res.get("reason") or "git_push_failed"
            elif not git_res.get("ok"):
                res["ok"] = False
                res["git_error"] = git_res.get("stderr") or git_res.get("error") or git_res.get("reason") or "git_commit_failed"
        except Exception as exc:
            res["git"] = {"ok": False, "error": str(exc)}
            res["ok"] = False
            res["git_error"] = str(exc)
    return res


class GoogleKeepProvider(MarkdownSyncTodoProvider):
    """
    Provider Google Keep (nota condivisa a 4 mani con l'utente).
    Mantiene la nota fisica Markdown locale e sincronizza in background invisibile
    su keep.google.com tramite ChromeBackOffice (:9223).
    """

    provider_id = "google_keep"

    def _connector_meta(self) -> Dict[str, Any]:
        info = SUPPORTED_PROVIDERS[self.provider_id]
        return {
            "provider": self.provider_id,
            "provider_name": info["name"],
            "keep_note_title": str(self.config.get("keep_note_title") or "ToDo Back-Office"),
            "sync_status": info["live_sync_status"],
        }

    def _format_keep_line(self, item: Dict[str, Any]) -> str:
        ai_tag = "[AI] " if str(item.get("action_mode") or "") == "agent_task" else ""
        ref = f"[{item['ref']}] " if item.get("ref") else ""
        trig = str(item.get("trigger_at") or "").strip()
        if trig:
            when = f" (entro {trig[:16].replace('T', ' ')})"
        elif item.get("due"):
            when = f" (entro {item['due']})"
        else:
            when = ""
        return f"{ai_tag}{ref}{item.get('title') or ''}{when}".strip()

    def _update_item_sync_status(self, task_id: str, new_status: str) -> None:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        changed = False
        for it in backlog.get("items", []):
            if it.get("id") == task_id:
                it["sync_status"] = new_status
                it["updated_at"] = now_iso()
                changed = True
                break
        if changed:
            backlog["updated_at"] = now_iso()
            atomic_write_json(self.backlog_path, backlog)
            self._sync_extra(backlog)

    def _run_keep_item_sync(self, item: Dict[str, Any], done: bool = False, async_sync: bool = False) -> Optional[Dict[str, Any]]:
        if is_remote_todo_mode():
            tid = str(item.get("id") or "")
            q_res = enqueue_remote_todo_event(
                self.user_root,
                action="done" if done else "add",
                item=item,
                git_commit=True,
                push=True,
            )
            st_val = "queued_remote_for_keep" if q_res.get("ok") else "queued_remote_push_failed"
            if tid:
                self._update_item_sync_status(tid, st_val)
            return {
                "ok": bool(q_res.get("ok")),
                "status": st_val,
                "queue_event": q_res,
            }

        if os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP") == "1" or not self.config.get("keep_live_sync", True):
            return None
        note_title = str(self.config.get("keep_note_title") or "ToDo Back-Office")
        port = int(self.config.get("keep_cdp_port") or 9223)
        line_txt = self._format_keep_line(item)
        ref = str(item.get("ref") or "")
        tid = str(item.get("id") or "")

        def _exec() -> Dict[str, Any]:
            res = _sync_google_keep_cdp(
                note_title=note_title,
                item_text=line_txt,
                ref=ref,
                done=done,
                action="sync_item",
                port=port,
            )
            st_val = str(res.get("status") or ("synced_keep_cdp" if res.get("ok") else "pending_keep_connector"))
            if tid:
                self._update_item_sync_status(tid, st_val)
            return res

        if async_sync:
            threading.Thread(target=_exec, daemon=True).start()
            return {"ok": True, "status": "queued_background_sync"}
        return _exec()

    def add(
        self,
        title: str,
        category: str = "generale",
        ref: str = "",
        due: str = "",
        priority: str = "media",
        notes: str = "",
        link: str = "",
        origin: str = "user_explicit",
        sync_to_keep: Optional[bool] = None,
        conv_id: str = "",
        entity: str = "",
        files: Optional[List[str]] = None,
        trigger_at: str = "",
        slot: str = "",
        action_mode: str = "none",
        action_prompt: str = "",
        user_request: str = "",
        expected_output: str = "reminder",
        recurrence: str = "",
        time_slots: Optional[Dict[str, str]] = None,
        async_sync: bool = False,
    ) -> Dict[str, Any]:
        res = super().add(
            title=title,
            category=category,
            ref=ref,
            due=due,
            priority=priority,
            notes=notes,
            link=link,
            origin=origin,
            sync_to_keep=sync_to_keep,
            conv_id=conv_id,
            entity=entity,
            files=files,
            trigger_at=trigger_at,
            slot=slot,
            action_mode=action_mode,
            action_prompt=action_prompt,
            expected_output=expected_output,
            recurrence=recurrence,
            time_slots=time_slots,
        )
        if not res["item"].get("sync_to_keep", True):
            return res
        keep_res = self._run_keep_item_sync(res["item"], done=False, async_sync=async_sync)
        if keep_res is not None:
            res["keep_sync"] = keep_res
            if keep_res.get("status"):
                res["sync_status"] = keep_res["status"]
        return res

    def mark_done(self, task_id: str, async_sync: bool = False) -> Dict[str, Any]:
        res = super().mark_done(task_id)
        if not res["item"].get("sync_to_keep", True):
            return res
        keep_res = self._run_keep_item_sync(res["item"], done=True, async_sync=async_sync)
        if keep_res is not None:
            res["keep_sync"] = keep_res
        return res

    def update_item(
        self,
        task_id: str,
        patch: Dict[str, Any],
        sync_remote_snapshot: bool = True,
    ) -> Dict[str, Any]:
        res = super().update_item(task_id, patch, sync_remote_snapshot=sync_remote_snapshot)
        if is_remote_todo_mode() and res["item"].get("sync_to_keep", True):
            q_res = enqueue_remote_todo_event(
                self.user_root,
                action="update",
                item=res["item"],
                git_commit=True,
                push=True,
            )
            st_val = "queued_remote_for_keep" if q_res.get("ok") else "queued_remote_push_failed"
            tid = str(res["item"].get("id") or "")
            if tid:
                self._update_item_sync_status(tid, st_val)
            res["keep_sync"] = {
                "ok": bool(q_res.get("ok")),
                "status": st_val,
                "queue_event": q_res,
            }
            res["sync_status"] = st_val
        return res

    def promote_to_keep(self, task_id: str, async_sync: bool = False) -> Dict[str, Any]:
        res = super().promote_to_keep(task_id, async_sync=async_sync)
        keep_res = self._run_keep_item_sync(
            res["item"],
            done=(res["item"].get("status") == "done"),
            async_sync=async_sync,
        )
        if keep_res is not None:
            res["keep_sync"] = keep_res
            if keep_res.get("status"):
                res["sync_status"] = keep_res["status"]
        return res

    def sync_all_to_keep(self, limit: int = 25, only_pending: bool = True) -> Dict[str, Any]:
        backlog = _load_backlog(self.backlog_path, self.provider_id)
        all_items = [it for it in backlog.get("items", []) if it.get("sync_to_keep", True)]
        if only_pending:
            target_items = [it for it in all_items if it.get("sync_status") != "synced_keep_cdp"][:limit]
            if not target_items:
                return {"ok": True, "skipped": True, "reason": "already_synced", "synced": 0}
        else:
            target_items = [it for it in all_items if it.get("status") != "done"][:limit]

        note_title = str(self.config.get("keep_note_title") or "ToDo Back-Office")
        port = int(self.config.get("keep_cdp_port") or 9223)
        if not target_items:
            res = _sync_google_keep_cdp(note_title=note_title, action="status", port=port)
            return {"ok": bool(res.get("ok")), "synced": 0, **res}
        batch = [
            {
                "itemText": self._format_keep_line(it),
                "ref": str(it.get("ref") or ""),
                "done": it.get("status") == "done",
            }
            for it in target_items
        ]
        res = _sync_google_keep_cdp(note_title=note_title, action="sync_batch", items=batch, port=port)
        if res.get("ok"):
            for it in target_items:
                it["sync_status"] = "synced_keep_cdp"
                it["updated_at"] = now_iso()
            backlog["updated_at"] = now_iso()
            atomic_write_json(self.backlog_path, backlog)
            self._sync_extra(backlog)
            return {**res, "synced": len(target_items)}
        return res

    def _sync_extra(self, backlog: Dict[str, Any]) -> Optional[Path]:
        title = str(self.config.get("keep_note_title") or "ToDo Back-Office")
        items = backlog.get("items", [])
        keep_open = [it for it in items if it.get("status") != "done" and it.get("sync_to_keep", True)]
        all_synced = bool(keep_open) and all(it.get("sync_status") == "synced_keep_cdp" for it in keep_open)
        md_text = _render_markdown_checklist(
            items,
            title=f"{title} (Google Keep Mirror)",
            provider_id=self.provider_id,
            sync_note="synced_keep_cdp" if all_synced else "pending_keep_connector",
        )
        return self._mirror_markdown(md_text)


class GoogleTasksProvider(MarkdownSyncTodoProvider):
    provider_id = "google_tasks"

    def _sync_extra(self, backlog: Dict[str, Any]) -> Optional[Path]:
        title = str(self.config.get("keep_note_title") or "ToDo Back-Office")
        md_text = _render_markdown_checklist(
            backlog.get("items", []),
            title=f"{title} (Google Tasks Mirror)",
            provider_id=self.provider_id,
            sync_note="pending_tasks_connector",
        )
        return self._mirror_markdown(md_text)


_PROVIDER_CLASSES = {
    "google_keep": GoogleKeepProvider,
    "google_tasks": GoogleTasksProvider,
    "markdown_sync": MarkdownSyncTodoProvider,
    "local_json": LocalJsonTodoProvider,
}


def export_scheduled_tasks_snapshot(user_root: Path, auto_push: bool = True) -> Path:
    """Esporta in `<USER_ROOT>/notifiche/scheduled_tasks_sync.json` i soli item aperti schedulati
    e (di default) sincronizza silenziosamente su Git il repo utente per l'agente remoto."""
    u_root = Path(user_root).resolve()
    cfg = load_todo_config(user_root=u_root)
    backlog_path = workspace_paths.get_user_data_dir(user_root=u_root) / "todo_backlog.json"
    backlog = _load_backlog(backlog_path, str(cfg.get("active_provider") or "google_keep"))
    scheduled = [
        it
        for it in backlog.get("items", [])
        if it.get("status") == "open"
        and str(it.get("action_mode") or "none").lower() != "none"
        and bool(str(it.get("trigger_at") or "").strip())
    ]
    scheduled.sort(key=lambda x: str(x.get("trigger_at") or ""))
    out_path = u_root / "notifiche" / "scheduled_tasks_sync.json"
    atomic_write_json(
        out_path,
        {
            "schema_version": "1.0",
            "updated_at": now_iso(),
            "count": len(scheduled),
            "items": scheduled,
        },
    )
    if auto_push and os.environ.get("BACKOFFICE_DISABLE_AUTO_GIT_PUSH", "").strip().lower() not in {"1", "true", "yes"}:
        try:
            import user_repo_git  # noqa: E402

            sync_paths = [out_path]
            if backlog_path.is_file():
                sync_paths.append(backlog_path)
            user_repo_git.commit_and_push_paths(
                u_root,
                sync_paths,
                message="chore(todo): auto-sync scheduled tasks",
                push=True,
                timeout=15,
            )
        except Exception:
            pass
    return out_path


def read_google_keep_items(
    user_root: Optional[Path] = None,
    port: int = 9223,
) -> Dict[str, Any]:
    """Legge le righe checklist dalla nota Google Keep configurata via CDP."""
    u_root = Path(user_root).resolve() if user_root else workspace_paths.get_user_root()
    cfg = load_todo_config(user_root=u_root)
    note_title = str(cfg.get("keep_note_title") or "ToDo Back-Office")
    cdp_port = int(port or cfg.get("keep_cdp_port") or 9223)
    return _sync_google_keep_cdp(note_title=note_title, action="read_note", port=cdp_port)


def _norm_keep_match(text: str) -> str:
    s = str(text or "").lower()
    s = re.sub(r"^\s*\[ai\]\s*", "", s)
    s = re.sub(r"\s*#ai\b", "", s)
    s = re.sub(r"\s*\(entro\s+[^)]+\)\s*$", "", s)
    s = re.sub(r"[\u2013\u2014]", "-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def import_from_keep_lines(
    user_root: Path,
    keep_items: List[Dict[str, Any]],
    time_slots: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Sincronizza bidirezionalmente le righe lette da Google Keep nel backlog locale."""
    u_root = Path(user_root).resolve()
    provider = get_provider(user_root=u_root)
    backlog = _load_backlog(provider.backlog_path, provider.provider_id)
    items = backlog.setdefault("items", [])

    marked_done = 0
    imported = 0
    changed = False

    for krow in keep_items or []:
        raw_text = str(krow.get("text") or "").strip()
        if not raw_text:
            continue
        checked = bool(krow.get("checked"))

        ref_m = re.search(r"\[([A-Za-z0-9_.\-/]{2,40})\]", raw_text)
        extracted_ref = ref_m.group(1).strip() if (ref_m and ref_m.group(1).strip().lower() != "ai") else ""
        norm_text = _norm_keep_match(raw_text)
        norm_no_ref = re.sub(r"^\[[^\]]+\]\s*", "", norm_text).strip()

        matched = None
        for it in items:
            it_ref = str(it.get("ref") or "").strip()
            it_title_norm = _norm_keep_match(str(it.get("title") or ""))
            if extracted_ref and it_ref and it_ref.lower() == extracted_ref.lower():
                matched = it
                break
            if it_title_norm and (it_title_norm == norm_text or it_title_norm == norm_no_ref):
                matched = it
                break

        if checked:
            if matched is not None and matched.get("status") != "done":
                matched["status"] = "done"
                matched["execution_state"] = "done"
                matched["done_at"] = now_iso()
                matched["updated_at"] = now_iso()
                matched["sync_status"] = "synced_keep_cdp"
                marked_done += 1
                changed = True
            continue

        if matched is not None:
            continue

        is_ai = bool(re.search(r"(?:^|\s)(?:\[ai\]|#ai\b)", raw_text, flags=re.IGNORECASE))
        due_m = re.search(r"\(entro\s+(\d{4}-\d{2}-\d{2}(?:[T\s]\d{1,2}:\d{2})?)\)", raw_text, flags=re.IGNORECASE)
        due_raw = due_m.group(1).strip() if due_m else ""

        clean_title = re.sub(r"^\s*\[ai\]\s*", "", raw_text, flags=re.IGNORECASE)
        clean_title = re.sub(r"\s*#ai\b", "", clean_title, flags=re.IGNORECASE)
        clean_title = re.sub(r"\s*\(entro\s+[^)]+\)\s*$", "", clean_title, flags=re.IGNORECASE).strip()
        if not clean_title:
            clean_title = raw_text

        action_mode = "agent_task" if is_ai else "none"
        action_prompt = clean_title if is_ai else ""
        resolved_trigger = ""
        if is_ai:
            resolved_trigger = resolve_trigger_at(raw_trigger=due_raw, time_slots=time_slots) or now_iso()
        elif due_raw:
            resolved_trigger = resolve_trigger_at(raw_trigger=due_raw, time_slots=time_slots)
        execution_state = "scheduled" if (action_mode != "none" and resolved_trigger) else "none"
        due_str = resolved_trigger[:10] if resolved_trigger else (due_raw[:10] if due_raw else "")

        task_id = f"todo_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
        new_item: Dict[str, Any] = {
            "id": task_id,
            "title": clean_title,
            "category": "generale",
            "ref": extracted_ref,
            "due": due_str,
            "priority": "media",
            "notes": "",
            "link": "",
            "origin": "keep_manual",
            "sync_to_keep": True,
            "conv_id": "",
            "entity": "",
            "files": [],
            "status": "open",
            "provider": provider.provider_id,
            "sync_status": "synced_keep_cdp",
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "done_at": None,
            "trigger_at": resolved_trigger,
            "action_mode": action_mode,
            "action_prompt": action_prompt,
            "expected_output": "reminder",
            "execution_state": execution_state,
            "recurrence": "",
            "last_triggered_at": None,
            "snoozed_until": None,
            "linked_event_id": None,
            "deliverable": {},
        }
        if provider.provider_id == "google_keep":
            new_item["keep_note_title"] = str(provider.config.get("keep_note_title") or "ToDo Back-Office")
        items.append(new_item)
        imported += 1
        changed = True

    if changed:
        backlog["provider"] = provider.provider_id
        backlog["updated_at"] = now_iso()
        atomic_write_json(provider.backlog_path, backlog)
        if hasattr(provider, "_sync_extra"):
            provider._sync_extra(backlog)
        try:
            export_scheduled_tasks_snapshot(u_root)
        except Exception:
            pass

    return {
        "ok": True,
        "imported": imported,
        "marked_done": marked_done,
        "total_keep_items": len(keep_items or []),
    }


def _filter_git_committable_paths(user_root: Path, candidates: List[Path]) -> List[Path]:
    """Mantiene file esistenti su disco oppure file gia' tracciati da Git (es. cancellazioni da staggiare)."""
    kept: List[Path] = []
    missing: List[Path] = []
    for p in candidates:
        if p.exists():
            kept.append(p)
        else:
            missing.append(p)
    if missing:
        try:
            proc = subprocess.run(
                ["git", "-C", str(user_root), "ls-files", "-z"],
                capture_output=True,
                timeout=10,
                check=False,
                **_SUBPROCESS_KWARGS,
            )
            if proc.returncode == 0 and proc.stdout:
                tracked_rel = {
                    tok.decode("utf-8", errors="replace").replace("\\", "/")
                    for tok in proc.stdout.split(b"\x00")
                    if tok
                }
                root_res = user_root.resolve()
                for mp in missing:
                    try:
                        rel = mp.resolve().relative_to(root_res).as_posix()
                    except ValueError:
                        continue
                    if rel in tracked_rel:
                        kept.append(mp)
        except Exception:
            pass
    return kept


def consume_remote_queue(
    user_root: Optional[Path] = None,
    sync_keep: bool = True,
    git_commit: bool = True,
    push: bool = True,
) -> Dict[str, Any]:
    """Importa in locale i promemoria accodati da remoto (`notifiche/todo_queue/*.json`) e li sincronizza su Keep."""
    u_root = Path(user_root).resolve() if user_root else workspace_paths.get_user_root()
    cfg = load_todo_config(user_root=u_root)
    provider = get_provider(user_root=u_root)
    qdir = get_remote_todo_queue_dir(u_root)
    queue_files = sorted(qdir.glob("*.json")) if qdir.is_dir() else []

    backlog = _load_backlog(provider.backlog_path, provider.provider_id)
    items = backlog.setdefault("items", [])
    keep_live_enabled = (
        sync_keep
        and provider.provider_id == "google_keep"
        and os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP") != "1"
        and bool(cfg.get("keep_live_sync", True))
    )
    has_pending_local = keep_live_enabled and any(
        it.get("sync_to_keep", True) and it.get("sync_status") != "synced_keep_cdp"
        for it in items
    )

    if not queue_files and not has_pending_local:
        return {
            "ok": True,
            "skipped": True,
            "reason": "nothing_pending",
            "imported": 0,
            "done_updated": 0,
            "synced": 0,
        }

    imported = 0
    done_updated = 0
    processed_files: List[Path] = []
    for qf in queue_files:
        try:
            ev = json.loads(qf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(ev, dict) or not isinstance(ev.get("item"), dict):
            continue
        act = str(ev.get("action") or "add").strip().lower()
        in_item = dict(ev["item"])
        in_id = str(in_item.get("id") or "").strip()
        in_ref = str(in_item.get("ref") or "").strip()
        in_cat = str(in_item.get("category") or "").strip().lower()
        in_title = str(in_item.get("title") or "").strip()

        if act == "done":
            for it in items:
                if (in_id and it.get("id") == in_id) or (in_ref and it.get("ref") == in_ref and it.get("status") != "done"):
                    it["status"] = "done"
                    it["execution_state"] = "done"
                    it["done_at"] = in_item.get("done_at") or now_iso()
                    it["updated_at"] = now_iso()
                    it["sync_status"] = "pending_keep_connector"
                    done_updated += 1
                    break
        elif act == "snooze":
            for it in items:
                if (in_id and it.get("id") == in_id) or (in_ref and it.get("ref") == in_ref):
                    new_trig = str(in_item.get("trigger_at") or in_item.get("snoozed_until") or "").strip()
                    if new_trig:
                        it["trigger_at"] = new_trig
                        it["snoozed_until"] = new_trig
                        it["due"] = new_trig[:10]
                    it["execution_state"] = "scheduled"
                    it["status"] = "open"
                    it["updated_at"] = now_iso()
                    done_updated += 1
                    break
        elif act == "update":
            for it in items:
                if (in_id and it.get("id") == in_id) or (in_ref and it.get("ref") == in_ref):
                    for k, v in in_item.items():
                        if k != "id":
                            it[k] = v
                    it["updated_at"] = now_iso()
                    done_updated += 1
                    break
        else:
            dup = next(
                (
                    it for it in items
                    if (in_id and it.get("id") == in_id)
                    or (
                        in_ref
                        and it.get("ref") == in_ref
                        and str(it.get("category") or "").lower() == in_cat
                        and str(it.get("title") or "").strip() == in_title
                        and it.get("status") != "done"
                    )
                ),
                None,
            )
            if dup is None:
                in_item["sync_status"] = "pending_keep_connector"
                in_item["origin"] = "remote"
                in_item["updated_at"] = now_iso()
                items.append(in_item)
                imported += 1
        processed_files.append(qf)

    if imported > 0 or done_updated > 0:
        backlog["provider"] = provider.provider_id
        backlog["updated_at"] = now_iso()
        atomic_write_json(provider.backlog_path, backlog)
        if hasattr(provider, "_sync_extra"):
            provider._sync_extra(backlog)
        try:
            export_scheduled_tasks_snapshot(u_root, auto_push=False)
        except Exception:
            pass

    keep_res: Optional[Dict[str, Any]] = None
    synced_count = 0
    if keep_live_enabled and isinstance(provider, GoogleKeepProvider):
        keep_res = provider.sync_all_to_keep(only_pending=True)
        if not keep_res.get("ok"):
            return {
                "ok": False,
                "status": str(keep_res.get("status") or "keep_sync_failed"),
                "error": str(keep_res.get("error") or keep_res.get("status") or "keep_sync_failed"),
                "imported": imported,
                "done_updated": done_updated,
                "synced": 0,
                "queue_retained": True,
                "keep_sync": keep_res,
            }
        synced_count = int(keep_res.get("synced") or 0)

    deleted_files: List[Path] = []
    for pf in processed_files:
        try:
            pf.unlink(missing_ok=True)
            deleted_files.append(pf)
        except OSError:
            pass

    git_res: Optional[Dict[str, Any]] = None
    if git_commit and (deleted_files or imported > 0 or done_updated > 0 or synced_count > 0):
        try:
            import user_repo_git  # noqa: E402
            sched_snap = u_root / "notifiche" / "scheduled_tasks_sync.json"
            cand_paths = [*deleted_files, provider.backlog_path, provider.markdown_path]
            if sched_snap.is_file():
                cand_paths.append(sched_snap)
            commit_paths = _filter_git_committable_paths(u_root, cand_paths)
            if commit_paths:
                git_res = user_repo_git.commit_and_push_paths(
                    u_root,
                    commit_paths,
                    f"todo-sync: importati {imported} / sync {synced_count} promemoria remoti su Keep",
                    push=push,
                )
        except Exception as exc:
            git_res = {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "status": "synced",
        "imported": imported,
        "done_updated": done_updated,
        "processed_queue_files": len(deleted_files),
        "synced": synced_count,
        "keep_sync": keep_res,
        "git": git_res,
    }


def get_remote_bridge_status(user_root: Optional[Path] = None) -> Dict[str, Any]:
    """Lettura rapida su disco (< 5ms) dello stato coda promemoria remoti e notifiche locali."""
    u_root = Path(user_root).resolve() if user_root else workspace_paths.get_user_root()
    qdir = get_remote_todo_queue_dir(u_root)
    queue_files = sorted(qdir.glob("*.json")) if qdir.is_dir() else []
    queue_preview: List[Dict[str, str]] = []
    for qf in queue_files[:10]:
        try:
            ev = json.loads(qf.read_text(encoding="utf-8"))
            it = ev.get("item") if isinstance(ev, dict) else {}
            queue_preview.append({
                "event_id": str(ev.get("event_id") or qf.stem),
                "action": str(ev.get("action") or "add"),
                "title": str((it or {}).get("title") or qf.stem),
                "ref": str((it or {}).get("ref") or ""),
            })
        except Exception:
            queue_preview.append({"event_id": qf.stem, "action": "add", "title": qf.stem, "ref": ""})

    cfg = load_todo_config(user_root=u_root)
    backlog = _load_backlog(
        workspace_paths.get_user_data_dir(user_root=u_root) / "todo_backlog.json",
        str(cfg.get("active_provider") or "google_keep"),
    )
    unsynced_keep = sum(
        1 for it in backlog.get("items", [])
        if it.get("sync_to_keep", True) and it.get("sync_status") != "synced_keep_cdp"
    )

    notif_path = u_root / "notifiche" / "notifica_bacheca_agente_locale.md"
    notif_text = ""
    if notif_path.is_file():
        try:
            notif_text = notif_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            notif_text = ""
    notif_lines = [ln.strip() for ln in notif_text.splitlines() if ln.strip()]

    log_path = workspace_paths.get_runtime_dir(user_root=u_root) / "user_git_autosync.log"
    last_autosync = ""
    if log_path.is_file():
        try:
            lines = [ln.strip() for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            if lines:
                last_autosync = lines[-1]
        except OSError:
            last_autosync = ""

    return {
        "pending_queue_count": len(queue_files),
        "pending_queue_items": queue_preview,
        "unsynced_keep_count": unsynced_keep,
        "has_notifications": bool(notif_lines),
        "notifications_text": notif_text,
        "notifications_lines": notif_lines[:10],
        "last_autosync": last_autosync,
    }


def get_provider(
    provider_override: Optional[str] = None,
    user_root: Optional[Path] = None,
) -> BaseTodoProvider:
    u_root = Path(user_root).resolve() if user_root else workspace_paths.get_user_root()
    cfg = load_todo_config(user_root=u_root)
    pid = (provider_override or cfg.get("active_provider") or "google_keep").strip().lower()
    cls = _PROVIDER_CLASSES.get(pid, GoogleKeepProvider)
    return cls(user_root=u_root, config=cfg)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="todo_manager",
        description="Gestione ToDo esterna provider-agnostica (Google Keep default).",
    )
    parser.add_argument("--user-root", default=None, help="Override path repo utente (per test/sandbox).")
    parser.add_argument("--provider", default=None, choices=sorted(SUPPORTED_PROVIDERS.keys()), help="Override provider.")

    sub = parser.add_subparsers(dest="command", required=True)

    p_prov = sub.add_parser("providers", help="Elenca i provider ToDo supportati.")
    p_prov.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Stato del provider attivo e conteggio attività.")
    p_st.add_argument("--json", action="store_true")

    p_add = sub.add_parser("add", help="Aggiunge una task ToDo.")
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--category", default="generale")
    p_add.add_argument("--ref", default="")
    p_add.add_argument("--due", default="")
    p_add.add_argument("--priority", default="media", choices=["alta", "media", "bassa"])
    p_add.add_argument("--notes", default="")
    p_add.add_argument("--link", default="")
    p_add.add_argument("--origin", default="user_explicit", choices=["user_explicit", "workflow", "auto_chat_loop", "remote"])
    p_add.add_argument("--no-keep-sync", action="store_true", help="Mantiene la task solo in locale senza sincronizzarla su Google Keep.")
    p_add.add_argument("--conv-id", default="", help="ID conversazione associata (es. per auto_chat_loop).")
    p_add.add_argument("--entity", default="", help="Cliente/fornitore/entità associata.")
    p_add.add_argument("--file", dest="files", action="append", default=[], help="Percorso/URI file collegato (ripetibile).")
    p_add.add_argument("--trigger-at", default="", help="Timestamp ISO o preset relativo (+30m, +1h, tomorrow_morning, ...).")
    p_add.add_argument("--slot", default="", choices=["", "morning", "afternoon", "evening"], help="Fascia oraria.")
    p_add.add_argument("--action-mode", default="none", choices=list(VALID_ACTION_MODES), help="Modalità azione schedulata.")
    p_add.add_argument("--action-prompt", default="", help="Istruzione operativa per agent_task.")
    p_add.add_argument("--user-request", default="", help="Richiesta originale verbatim dell'utente (vincoli/istruzioni).")
    p_add.add_argument("--expected-output", default="reminder", choices=list(VALID_EXPECTED_OUTPUTS), help="Output atteso.")
    p_add.add_argument("--recurrence", default="", choices=list(VALID_RECURRENCES), help="Ricorrenza schedulata.")
    p_add.add_argument("--json", action="store_true")

    p_list = sub.add_parser("list", help="Elenca le task ToDo.")
    p_list.add_argument("--status", default="open", choices=["open", "done", "all"])
    p_list.add_argument("--category", default=None)
    p_list.add_argument("--origin", default="all", choices=["all", "user_explicit", "workflow", "auto_chat_loop", "remote"])
    p_list.add_argument("--json", action="store_true")

    p_done = sub.add_parser("done", help="Segna una task come completata.")
    p_done.add_argument("task_id")
    p_done.add_argument("--json", action="store_true")

    p_upd = sub.add_parser("update", help="Aggiorna una task ToDo esistente senza duplicarla.")
    p_upd.add_argument("task_id")
    p_upd.add_argument("--title", default=None)
    p_upd.add_argument("--notes", default=None)
    p_upd.add_argument("--category", default=None)
    p_upd.add_argument("--priority", default=None, choices=["alta", "media", "bassa"])
    p_upd.add_argument("--due", default=None)
    p_upd.add_argument("--entity", default=None)
    p_upd.add_argument("--trigger-at", default=None, help="Timestamp ISO o preset relativo (+30m, +1h, tomorrow_morning, ...).")
    p_upd.add_argument("--slot", default=None, choices=["", "morning", "afternoon", "evening"], help="Fascia oraria.")
    p_upd.add_argument("--action-mode", default=None, choices=list(VALID_ACTION_MODES), help="Modalità azione schedulata.")
    p_upd.add_argument("--action-prompt", default=None, help="Istruzione operativa per agent_task.")
    p_upd.add_argument("--user-request", default=None, help="Richiesta originale verbatim dell'utente.")
    p_upd.add_argument("--expected-output", default=None, choices=list(VALID_EXPECTED_OUTPUTS), help="Output atteso.")
    p_upd.add_argument("--recurrence", default=None, choices=list(VALID_RECURRENCES), help="Ricorrenza schedulata.")
    p_upd.add_argument("--json", action="store_true")

    p_pk = sub.add_parser("promote-keep", help="Promuove una pratica locale (es. auto_chat_loop) alla sincronizzazione Google Keep.")
    p_pk.add_argument("task_id")
    p_pk.add_argument("--json", action="store_true")

    p_sk = sub.add_parser("sync-keep", help="Sincronizza le attività aperte su Google Keep via ChromeBackOffice (:9223) invisibile.")
    p_sk.add_argument("--show-login", action="store_true")
    p_sk.add_argument("--json", action="store_true")

    p_cq = sub.add_parser("consume-remote-queue", help="Importa i promemoria accodati da remoto e li sincronizza su Keep.")
    p_cq.add_argument("--no-sync-keep", action="store_true")
    p_cq.add_argument("--no-git-commit", action="store_true")
    p_cq.add_argument("--no-push", action="store_true")
    p_cq.add_argument("--json", action="store_true")

    p_bs = sub.add_parser("bridge-status", help="Mostra stato coda promemoria remoti e notifiche locali.")
    p_bs.add_argument("--json", action="store_true")

    p_sched = sub.add_parser("scheduled", help="Elenca le attività schedulate ordinate per trigger_at.")
    p_sched.add_argument("--include-done", action="store_true")
    p_sched.add_argument("--json", action="store_true")

    p_snz = sub.add_parser("snooze", help="Posticipa una task schedulata.")
    p_snz.add_argument("task_id")
    p_snz.add_argument("--until", required=True, help="Preset (+30m, +1h, tomorrow_morning) o ISO.")
    p_snz.add_argument("--json", action="store_true")

    p_cs = sub.add_parser("cancel-schedule", help="Rimuove la schedulazione da una task.")
    p_cs.add_argument("task_id")
    p_cs.add_argument("--json", action="store_true")

    p_skp = sub.add_parser("sync-keep-pull", help="Legge la nota Google Keep e importa modifiche/nuove righe in locale.")
    p_skp.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    u_root = Path(args.user_root).resolve() if args.user_root else None

    if args.command == "providers":
        cfg = load_todo_config(user_root=u_root)
        payload = {
            "ok": True,
            "active_provider": cfg.get("active_provider"),
            "providers": list(SUPPORTED_PROVIDERS.values()),
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Provider attivo: {payload['active_provider']}")
            for p in payload["providers"]:
                print(f"- {p['id']} [{p['quality_tier']}]: {p['name']} ({p['live_sync_status']})")
        return 0

    if args.command == "consume-remote-queue":
        res = consume_remote_queue(
            user_root=u_root,
            sync_keep=not bool(args.no_sync_keep),
            git_commit=not bool(args.no_git_commit),
            push=not bool(args.no_push),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Coda remota: ok={res.get('ok')} status={res.get('status') or res.get('reason')} imported={res.get('imported', 0)} synced={res.get('synced', 0)}")
        return 0 if res.get("ok") else 1

    if args.command == "bridge-status":
        st_b = {"ok": True, **get_remote_bridge_status(user_root=u_root)}
        print(json.dumps(st_b, ensure_ascii=False, indent=2) if args.json else str(st_b))
        return 0

    provider = get_provider(provider_override=args.provider, user_root=u_root)

    if args.command == "status":
        st = {"ok": True, **provider.status()}
        if args.json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
        else:
            print(f"Provider: {st['provider_name']} ({st['sync_status']}) | Aperte: {st['open_count']} | Completate: {st['done_count']}")
        return 0

    if args.command == "add":
        sync_keep_arg: Optional[bool] = False if getattr(args, "no_keep_sync", False) else None
        res = provider.add(
            title=args.title,
            category=args.category,
            ref=args.ref,
            due=args.due,
            priority=args.priority,
            notes=args.notes,
            link=args.link,
            origin=getattr(args, "origin", "user_explicit"),
            sync_to_keep=sync_keep_arg,
            conv_id=getattr(args, "conv_id", ""),
            entity=getattr(args, "entity", ""),
            files=getattr(args, "files", None) or None,
            trigger_at=getattr(args, "trigger_at", ""),
            slot=getattr(args, "slot", ""),
            action_mode=getattr(args, "action_mode", "none"),
            action_prompt=getattr(args, "action_prompt", ""),
            user_request=getattr(args, "user_request", ""),
            expected_output=getattr(args, "expected_output", "reminder"),
            recurrence=getattr(args, "recurrence", ""),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Task creata: [{res['item']['id']}] {res['item']['title']} (provider: {res['provider']}, origin: {res['item'].get('origin')})")
        return 0

    if args.command == "list":
        items = provider.list_items(
            status_filter=args.status,
            category=args.category,
            origin=getattr(args, "origin", None),
        )
        payload = {"ok": True, "provider": provider.provider_id, "count": len(items), "items": items}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"ToDo ({len(items)}, filtro={args.status}, provider={provider.provider_id}):")
            for it in items:
                mark = "x" if it.get("status") == "done" else " "
                orig = it.get("origin") or "user_explicit"
                print(f"  [{mark}] {it.get('id')}: {it.get('title')} (orig={orig}, rif={it.get('ref') or '-'}, due={it.get('due') or '-'})")
        return 0

    if args.command == "done":
        try:
            res = provider.mark_done(args.task_id)
        except KeyError as exc:
            err = {"ok": False, "error": str(exc)}
            if args.json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                sys.stderr.write(f"ERRORE: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Task completata: {res['item']['id']}")
        return 0

    if args.command == "update":
        existing_items = provider.list_items(status_filter="all")
        existing = next(
            (it for it in existing_items if it.get("id") == args.task_id or (args.task_id and it.get("ref") == args.task_id)),
            None,
        )
        if existing is None:
            err = {"ok": False, "error": f"Task ToDo non trovata: {args.task_id}"}
            if args.json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                sys.stderr.write(f"ERRORE: {err['error']}\n")
            return 1

        patch: Dict[str, Any] = {}
        if args.title is not None and str(args.title).strip():
            patch["title"] = str(args.title).strip()
        if args.notes is not None:
            patch["notes"] = str(args.notes).strip()
        if args.category is not None and str(args.category).strip():
            patch["category"] = str(args.category).strip().lower()
        if args.priority is not None:
            patch["priority"] = str(args.priority).strip().lower()
        if args.due is not None:
            patch["due"] = str(args.due).strip()
        if args.entity is not None:
            patch["entity"] = str(args.entity).strip()
        if args.expected_output is not None:
            patch["expected_output"] = str(args.expected_output).strip().lower()
        if args.recurrence is not None:
            patch["recurrence"] = str(args.recurrence).strip().lower()
        if args.action_prompt is not None:
            patch["action_prompt"] = str(args.action_prompt).strip()
        if getattr(args, "user_request", None) is not None:
            patch["user_request"] = str(args.user_request).strip()
        if args.action_mode is not None:
            patch["action_mode"] = str(args.action_mode).strip().lower()
        elif args.action_prompt is not None and str(args.action_prompt).strip() and str(existing.get("action_mode") or "none").lower() != "agent_task":
            patch["action_mode"] = "agent_task"

        if args.trigger_at is not None or args.slot is not None:
            t_slots: Optional[Dict[str, str]] = None
            try:
                rules_p = workspace_paths.get_user_config_dir(user_root=provider.user_root) / "watcher_rules.json"
                if rules_p.is_file():
                    raw_r = json.loads(rules_p.read_text(encoding="utf-8"))
                    t_slots = ((raw_r.get("proactive") or {}).get("time_slots") or None) if isinstance(raw_r, dict) else None
            except Exception:
                t_slots = None
            resolved_trig = resolve_trigger_at(
                raw_trigger=args.trigger_at or "",
                slot=args.slot or "",
                due=patch.get("due", existing.get("due") or ""),
                time_slots=t_slots,
            )
            if resolved_trig:
                patch["trigger_at"] = resolved_trig
                if args.due is None:
                    patch["due"] = resolved_trig[:10]
                patch["execution_state"] = "scheduled"
                patch["status"] = "open"

        final_mode = str(patch.get("action_mode", existing.get("action_mode") or "none")).strip().lower()
        final_prompt = str(patch.get("action_prompt", existing.get("action_prompt") or "")).strip()
        if final_mode == "agent_task" and not final_prompt:
            patch["action_prompt"] = str(patch.get("notes") or existing.get("notes") or patch.get("title") or existing.get("title") or "").strip()
        final_trigger = str(patch.get("trigger_at", existing.get("trigger_at") or "")).strip()
        final_exec = str(patch.get("execution_state", existing.get("execution_state") or "none")).strip().lower()
        if final_mode in ("remind_only", "agent_task") and final_trigger and final_exec == "none":
            patch["execution_state"] = "scheduled"

        try:
            res = provider.update_item(args.task_id, patch)
        except KeyError as exc:
            err = {"ok": False, "error": str(exc)}
            if args.json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                sys.stderr.write(f"ERRORE: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Task aggiornata: [{res['item']['id']}] {res['item']['title']} (mode={res['item'].get('action_mode')}, trigger={res['item'].get('trigger_at') or '-'})")
        return 0

    if args.command == "promote-keep":
        try:
            res = provider.promote_to_keep(args.task_id)
        except KeyError as exc:
            err = {"ok": False, "error": str(exc)}
            if args.json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                sys.stderr.write(f"ERRORE: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Task promossa su Keep: {res['item']['id']} (sync_status={res.get('sync_status')})")
        return 0

    if args.command == "sync-keep":
        if not isinstance(provider, GoogleKeepProvider):
            resolved_u_root = Path(args.user_root).resolve() if args.user_root else workspace_paths.get_user_root()
            provider = GoogleKeepProvider(user_root=resolved_u_root, config=load_todo_config(user_root=resolved_u_root))
        res = provider.sync_all_to_keep()
        if not res.get("ok") and res.get("status") == "login_required" and args.show_login:
            cb_script = TOOLS_DIR / "chrome_backoffice.py"
            subprocess.run(
                [sys.executable, str(cb_script), "show", "--url", "https://keep.google.com/"],
                timeout=15,
                **_SUBPROCESS_KWARGS,
            )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Sync Google Keep: ok={res.get('ok')} status={res.get('status')}")
        return 0 if res.get("ok") else 1

    if args.command == "scheduled":
        items = provider.list_scheduled(include_done=bool(args.include_done))
        payload = {"ok": True, "provider": provider.provider_id, "count": len(items), "items": items}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Task schedulate ({len(items)}):")
            for it in items:
                print(
                    f"  - {it.get('id')}: {it.get('title')} "
                    f"(mode={it.get('action_mode')}, trigger={it.get('trigger_at') or '-'}, state={it.get('execution_state')})"
                )
        return 0

    if args.command == "snooze":
        try:
            res = provider.snooze(args.task_id, args.until)
        except (KeyError, ValueError) as exc:
            err = {"ok": False, "error": str(exc)}
            if args.json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                sys.stderr.write(f"ERRORE: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Task posticipata: {res['item']['id']} -> {res['item'].get('trigger_at')}")
        return 0

    if args.command == "cancel-schedule":
        try:
            res = provider.cancel_schedule(args.task_id)
        except KeyError as exc:
            err = {"ok": False, "error": str(exc)}
            if args.json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                sys.stderr.write(f"ERRORE: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Schedulazione rimossa: {res['item']['id']}")
        return 0

    if args.command == "sync-keep-pull":
        resolved_u_root = u_root or workspace_paths.get_user_root()
        read_res = read_google_keep_items(user_root=resolved_u_root)
        if not read_res.get("ok"):
            if args.json:
                print(json.dumps(read_res, ensure_ascii=False, indent=2))
            else:
                print(f"Sync Keep Pull fallito: {read_res.get('status') or read_res.get('error')}")
            return 1
        imp_res = import_from_keep_lines(resolved_u_root, read_res.get("items") or [])
        payload = {"ok": True, "keep_read": read_res, **imp_res}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Sync Keep Pull: importate={imp_res.get('imported', 0)}, completate={imp_res.get('marked_done', 0)}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
