#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/sensors/proactive_digest_sensor.py
------------------------------------------------
Sensore deterministico (0 token LLM) per:
- Modulo 1: Daily Digest mattutino (calendar_today, todos_due, open_loops)
- Modulo 2: Stale Follow-ups (ToDo aperti/scaduti >= stale_days e preventivi fermi)
"""

from __future__ import annotations

import datetime
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from sensors.base import BaseSensor, RawSignal
except ImportError:
    from .base import BaseSensor, RawSignal


def _parse_hhmm(raw: Any, fallback: Tuple[int, int] = (8, 45)) -> Tuple[int, int]:
    txt = str(raw or "").strip()
    parts = txt.split(":")
    if len(parts) == 2:
        try:
            hh, mm = int(parts[0]), int(parts[1])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return hh, mm
        except ValueError:
            pass
    return fallback


def _parse_date_or_dt(raw: Any) -> Optional[datetime.datetime]:
    txt = str(raw or "").strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(txt)
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo is not None else dt
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(txt[:19], fmt)
        except ValueError:
            continue
    return None


class ProactiveDigestSensor(BaseSensor):
    sensor_name = "proactive_digest"

    def __init__(
        self,
        user_root: Path,
        store: Any,
        cfg: Optional[Dict[str, Any]] = None,
        *,
        dry_run: bool = False,
        now_dt: Optional[datetime.datetime] = None,
        calendar_events: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.user_root = Path(user_root).resolve()
        self.store = store
        self.cfg = dict(cfg or {})
        self.dry_run = bool(dry_run)
        self._now_override = now_dt
        self._calendar_events = list(calendar_events) if calendar_events is not None else []

    def _load_open_todos(self) -> List[Dict[str, Any]]:
        todo_path = self.user_root / "data" / "todo_backlog.json"
        if not todo_path.is_file():
            return []
        try:
            raw = json.loads(todo_path.read_text(encoding="utf-8"))
            return [
                it for it in (raw.get("items") or [])
                if isinstance(it, dict) and it.get("status") != "done"
            ]
        except Exception:
            return []

    def _poll_daily_digest(self, now_dt: datetime.datetime, open_todos: List[Dict[str, Any]]) -> Optional[RawSignal]:
        dd_cfg = self.cfg.get("daily_digest") or {}
        if not dd_cfg.get("enabled", False):
            return None

        hh, mm = _parse_hhmm(dd_cfg.get("time"), (8, 45))
        target_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        window_end = target_dt + datetime.timedelta(minutes=180)
        if not (target_dt <= now_dt <= window_end):
            return None

        today_iso = now_dt.strftime("%Y-%m-%d")
        ext_id = f"daily_digest:{today_iso}"
        if self.store is not None and self.store.has_event("proactive_digest", "local", ext_id):
            return None

        calendar_today: List[str] = []
        if dd_cfg.get("include_calendar", True):
            for ev in self._calendar_events:
                if not isinstance(ev, dict) or str(ev.get("status") or "").lower() == "cancelled":
                    continue
                s_obj = ev.get("start")
                s_raw = (s_obj.get("dateTime") or s_obj.get("date") or "") if isinstance(s_obj, dict) else str(s_obj or "")
                if str(s_raw).startswith(today_iso):
                    summary = str(ev.get("summary") or "Appuntamento").strip()
                    calendar_today.append(summary)

        todos_due: List[str] = []
        open_loops: List[str] = []
        if dd_cfg.get("include_todos", True) or dd_cfg.get("include_open_loops", True):
            for it in open_todos:
                origin = str(it.get("origin") or "").strip().lower()
                due_raw = str(it.get("due") or "").strip()
                title = str(it.get("title") or it.get("id") or "ToDo").strip()
                if origin == "auto_chat_loop":
                    if dd_cfg.get("include_open_loops", True):
                        open_loops.append(title)
                elif dd_cfg.get("include_todos", True) and due_raw and due_raw[:10] <= today_iso:
                    todos_due.append(title)

        if not calendar_today and not todos_due and not open_loops:
            return None

        parts: List[str] = []
        if calendar_today:
            parts.append(f"Agenda oggi ({len(calendar_today)}): " + ", ".join(calendar_today[:3]))
        if todos_due:
            parts.append(f"Scadenze/ToDo ({len(todos_due)}): " + ", ".join(todos_due[:3]))
        if open_loops:
            parts.append(f"Pratiche in sospeso ({len(open_loops)}): " + ", ".join(open_loops[:3]))

        return RawSignal(
            source="proactive_digest",
            account="local",
            external_id=ext_id,
            title=f"Riepilogo giornata ({today_iso})",
            subject=f"Daily Digest {today_iso}",
            body_snippet=" | ".join(parts),
            metadata={
                "action": "notify_only",
                "rule_id": "proactive_daily_digest",
                "rule_name": "Riepilogo mattutino",
                "notification_title": f"Riepilogo giornata ({today_iso})",
                "calendar_today": calendar_today,
                "todos_due": todos_due,
                "open_loops": open_loops,
            },
        )

    def _poll_stale_followups(self, now_dt: datetime.datetime, open_todos: List[Dict[str, Any]]) -> List[RawSignal]:
        sf_cfg = self.cfg.get("stale_followups") or {}
        if not sf_cfg.get("enabled", False):
            return []

        hh, mm = _parse_hhmm(sf_cfg.get("check_time"), (10, 0))
        check_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now_dt < check_dt:
            return []

        stale_days = max(1, int(sf_cfg.get("stale_days") or 5))
        prepare_draft = bool(sf_cfg.get("prepare_draft", True))
        cutoff_dt = now_dt.replace(tzinfo=None) - datetime.timedelta(days=stale_days)
        iso_year, iso_week, _ = now_dt.isocalendar()
        week_tag = f"{iso_year}-W{iso_week:02d}"
        action = "notify_and_wakeup" if prepare_draft else "notify_only"

        out: List[RawSignal] = []

        # 1. Stale ToDos
        for it in open_todos:
            tid = str(it.get("id") or "")
            if not tid:
                continue
            ref_dt = _parse_date_or_dt(it.get("due")) or _parse_date_or_dt(it.get("updated_at")) or _parse_date_or_dt(it.get("created_at"))
            if ref_dt is None or ref_dt > cutoff_dt:
                continue
            ext_id = f"stale:todo:{tid}:{week_tag}"
            if self.store is not None and self.store.has_event("stale_followup", "local", ext_id):
                continue
            title = str(it.get("title") or tid).strip()
            prompt = ""
            if prepare_draft:
                prompt = (
                    f"Follow-up attività ferma da oltre {stale_days} giorni (event_id={{event_id}}, task_id={tid}): '{title}'. "
                    "Prepara una breve bozza di sollecito/aggiornamento (MAI inviare senza conferma) e registra con: "
                    'python tools/watcher/backoffice_watcher.py complete-task --event-id {event_id} --summary "..." --json\n'
                    'SILENZIO NOTIFICA (OBBLIGATORIO): appena complete-task risponde "ok": true, NON scrivere alcuna '
                    "risposta testuale finale di chiusura (che farebbe suonare una doppia notifica desktop da Antigravity). "
                    "Chiama subito schedule(DurationSeconds=259200, Prompt='idle_cleanup') e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): "
                    "la notifica all'utente la invia già il Centro Notifiche e questa chat di servizio verrà rimossa automaticamente."
                )
            out.append(
                RawSignal(
                    source="stale_followup",
                    account="local",
                    external_id=ext_id,
                    title=f"Follow-up fermo: {title}",
                    subject=title,
                    body_snippet=f"Attività aperta da oltre {stale_days} giorni.",
                    metadata={
                        "action": action,
                        "kind": "todo",
                        "item_id": tid,
                        "stale_days": stale_days,
                        "rule_id": "proactive_stale_todo",
                        "rule_name": f"Follow-up ToDo: {title}",
                        "notification_title": f"Follow-up fermo: {title}",
                        "prompt": prompt,
                    },
                )
            )

        # 2. Stale Preventivi
        prev_db = self.user_root / "data" / "preventivi.sqlite"
        if prev_db.is_file():
            try:
                conn = sqlite3.connect(str(prev_db), timeout=3.0)
                conn.row_factory = sqlite3.Row
                try:
                    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                    if "preventivi" in tables:
                        rows = conn.execute("SELECT * FROM preventivi").fetchall()
                        for r in rows:
                            rd = dict(r)
                            stato = str(rd.get("stato") or rd.get("status") or "").strip().upper()
                            if stato not in ("INVIATO", "BOZZA"):
                                continue
                            upd_dt = _parse_date_or_dt(rd.get("updated_at") or rd.get("created_at"))
                            if upd_dt is None or upd_dt > cutoff_dt:
                                continue
                            pid = str(rd.get("numero") or rd.get("codice") or rd.get("id") or "")
                            if not pid:
                                continue
                            ext_id = f"stale:preventivo:{pid}:{week_tag}"
                            if self.store is not None and self.store.has_event("stale_followup", "local", ext_id):
                                continue
                            cliente = str(rd.get("cliente_nome") or rd.get("cliente") or rd.get("ragione_sociale") or pid).strip()
                            prompt = ""
                            if prepare_draft:
                                prompt = (
                                    f"Preventivo {pid} ({cliente}, stato={stato}) fermo da oltre {stale_days} giorni (event_id={{event_id}}). "
                                    "Prepara una bozza di follow-up cortese (MAI inviare senza conferma) e registra con: "
                                    'python tools/watcher/backoffice_watcher.py complete-task --event-id {event_id} --summary "..." --json\n'
                                    'SILENZIO NOTIFICA (OBBLIGATORIO): appena complete-task risponde "ok": true, NON scrivere alcuna '
                                    "risposta testuale finale di chiusura (che farebbe suonare una doppia notifica desktop da Antigravity). "
                                    "Chiama subito schedule(DurationSeconds=259200, Prompt='idle_cleanup') e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): "
                                    "la notifica all'utente la invia già il Centro Notifiche e questa chat di servizio verrà rimossa automaticamente."
                                )
                            out.append(
                                RawSignal(
                                    source="stale_followup",
                                    account="local",
                                    external_id=ext_id,
                                    title=f"Preventivo fermo: {cliente} ({pid})",
                                    subject=f"Follow-up preventivo {pid}",
                                    body_snippet=f"Stato {stato}, ultimo aggiornamento {upd_dt.strftime('%Y-%m-%d')}.",
                                    metadata={
                                        "action": action,
                                        "kind": "preventivo",
                                        "item_id": pid,
                                        "stato": stato,
                                        "stale_days": stale_days,
                                        "rule_id": "proactive_stale_preventivo",
                                        "rule_name": f"Follow-up Preventivo: {cliente}",
                                        "notification_title": f"Preventivo fermo: {cliente}",
                                        "prompt": prompt,
                                    },
                                )
                            )
                finally:
                    conn.close()
            except Exception:
                pass

        return out

    def poll(self) -> Dict[str, Any]:
        now_dt = self._now_override or datetime.datetime.now()
        open_todos = self._load_open_todos()
        signals: List[RawSignal] = []

        digest_sig = self._poll_daily_digest(now_dt, open_todos)
        if digest_sig is not None:
            signals.append(digest_sig)

        stale_sigs = self._poll_stale_followups(now_dt, open_todos)
        signals.extend(stale_sigs)

        return {
            "signals": signals,
            "diagnostics": {
                "daily_digest_emitted": 1 if digest_sig is not None else 0,
                "stale_followups_emitted": len(stale_sigs),
            },
        }
