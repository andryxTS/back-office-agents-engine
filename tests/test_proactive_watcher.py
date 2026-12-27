#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_proactive_watcher.py
-------------------------------
Suite deterministica (0 rete, temp user_root) per il Motore Proattivo Back-Office (Fasi 1+2+3):
- todo_manager: scheduling, fasce orarie, snooze, ricorrenze, snapshot remoto, Keep bidirezionale
- rule_engine: Preset Assistente default, switching preset, update_watcher_settings, evaluate_signal
- ScheduledTaskSensor: trigger puntuale, catch-up <= 48h, expired_notice > 48h, dedup, ricorrenze
- CalendarSensor: Meeting-Aware DND, pre-meeting briefing (match cliente vs Dentista), conflitti, tag [AI]
- ProactiveDigestSensor: Daily Digest (silenzioso se vuoto vs popolato), Stale Follow-up
- backoffice_watcher + state_store + live_bridge + notifications_ui: complete-task, DND defer/flush,
  endpoint /api/scheduled, /api/scheduled/action, /api/update-settings, remote_telegram queue.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
import urllib.request

ENGINE_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
WATCHER_DIR = TOOLS_DIR / "watcher"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR), str(WATCHER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import todo_manager  # noqa: E402
import rule_engine  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402
from sensors.base import RawSignal  # noqa: E402
from sensors.scheduled_task_sensor import ScheduledTaskSensor  # noqa: E402
from sensors.calendar_sensor import CalendarSensor, detect_active_meeting  # noqa: E402
from sensors.proactive_digest_sensor import ProactiveDigestSensor  # noqa: E402
import backoffice_watcher as bw  # noqa: E402
import live_bridge  # noqa: E402
from notifications_ui import NotificationsUIServer  # noqa: E402


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


class TestProactiveWatcherSuite(unittest.TestCase):
    def setUp(self) -> None:
        self._old_disable_keep = os.environ.get("BACKOFFICE_DISABLE_LIVE_KEEP")
        os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self.tmp.name) / "user_root"
        (self.user_root / "config").mkdir(parents=True, exist_ok=True)
        (self.user_root / "data").mkdir(parents=True, exist_ok=True)
        (self.user_root / "runtime").mkdir(parents=True, exist_ok=True)
        (self.user_root / "notifiche").mkdir(parents=True, exist_ok=True)
        (self.user_root / "archivi").mkdir(parents=True, exist_ok=True)
        (self.user_root / "memory").mkdir(parents=True, exist_ok=True)
        self.rules_path = self.user_root / "config" / "watcher_rules.json"
        self.state_db = self.user_root / "runtime" / "watcher_state.sqlite"
        self.store = WatcherStateStore(self.state_db)

    def tearDown(self) -> None:
        if self._old_disable_keep is None:
            os.environ.pop("BACKOFFICE_DISABLE_LIVE_KEEP", None)
        else:
            os.environ["BACKOFFICE_DISABLE_LIVE_KEEP"] = self._old_disable_keep
        self.tmp.cleanup()

    # 1. todo_manager: scheduling, fasce, snooze, ricorrenze, snapshot remoto, Keep bidirezionale
    def test_todo_manager_scheduling_snooze_recurrence_and_keep_import(self) -> None:
        now = datetime.datetime(2026, 12, 6, 10, 0, 0)
        ts_tm = todo_manager.resolve_trigger_at("tomorrow_morning", now_dt=now)
        self.assertEqual(ts_tm, "2026-12-07T08:30:00")
        ts_ta = todo_manager.resolve_trigger_at("", slot="afternoon", due="2026-12-07", now_dt=now)
        self.assertEqual(ts_ta, "2026-12-07T14:30:00")
        ts_plus = todo_manager.resolve_trigger_at("+1h", now_dt=now)
        self.assertEqual(ts_plus, "2026-12-06T11:00:00")

        next_w = todo_manager.compute_next_recurrence("2026-12-07T08:30:00", "weekly")
        self.assertEqual(next_w, "2026-12-14T08:30:00")

        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        r1 = provider.add(
            title="Chiamare Marco",
            trigger_at="2026-12-07T09:00:00",
            action_mode="remind_only",
        )
        self.assertEqual(r1["item"]["action_mode"], "remind_only")
        self.assertEqual(r1["item"]["execution_state"], "scheduled")

        r2 = provider.add(
            title="Email per Giorgio Rossi",
            trigger_at="2026-12-07T08:30:00",
            action_mode="agent_task",
            action_prompt="Prepara bozza email per Giorgio Rossi sul preventivo #12.",
            expected_output="email_draft",
            entity="Giorgio Rossi",
            recurrence="weekly",
        )
        self.assertEqual(r2["item"]["action_mode"], "agent_task")
        self.assertEqual(r2["item"]["expected_output"], "email_draft")

        # Snapshot remoto generato
        snap_path = self.user_root / "notifiche" / "scheduled_tasks_sync.json"
        self.assertTrue(snap_path.is_file())
        snap_data = json.loads(snap_path.read_text(encoding="utf-8"))
        self.assertEqual(len(snap_data.get("items") or []), 2)

        # list_scheduled ordinata per trigger_at
        sched = provider.list_scheduled()
        self.assertEqual(len(sched), 2)
        self.assertEqual(sched[0]["id"], r2["item"]["id"])

        # snooze
        sn = provider.snooze(r1["item"]["id"], "2026-12-08T10:00:00")
        self.assertEqual(sn["item"]["trigger_at"], "2026-12-08T10:00:00")
        self.assertEqual(sn["item"]["execution_state"], "scheduled")

    # 2. rule_engine: Preset Assistente default, preset switching, settings, evaluate_signal
    def test_rule_engine_proactive_defaults_presets_and_evaluate(self) -> None:
        cfg = rule_engine.load_watcher_rules(self.rules_path)
        pro = cfg["proactive"]
        self.assertEqual(pro["preset"], "assistant")
        self.assertEqual(pro["model"], "flash")
        self.assertEqual(pro["catchup_max_hours"], 48)
        self.assertTrue(pro["scheduled_tasks"]["enabled"])
        self.assertTrue(pro["calendar"]["enabled"])
        self.assertTrue(pro["calendar"]["meeting_aware_dnd"])
        self.assertFalse(pro["calendar"]["pre_meeting_briefing"])
        self.assertFalse(pro["daily_digest"]["enabled"])
        self.assertFalse(pro["stale_followups"]["enabled"])
        self.assertNotIn("keep_bidirectional", pro)

        # Switch preset -> silent e poi full
        silent_pro = rule_engine.apply_proactive_preset(pro, "silent")
        self.assertFalse(silent_pro["scheduled_tasks"]["enabled"])
        self.assertFalse(silent_pro["calendar"]["enabled"])

        upd = rule_engine.update_watcher_settings(
            self.rules_path,
            {
                "proactive": {
                    "time_slots": {"morning": "09:00", "afternoon": "15:00", "evening": "19:00"},
                    "daily_digest": {"enabled": True, "time": "08:50"},
                    "model": "pro",
                }
            },
        )
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["proactive"]["time_slots"]["morning"], "09:00")
        self.assertTrue(upd["proactive"]["daily_digest"]["enabled"])
        self.assertEqual(upd["proactive"]["model"], "pro")

        # evaluate_signal per sorgenti proattive
        sig = RawSignal(
            source="scheduled_task",
            account="local",
            external_id="sched:t1:2026-12-07T08:30:00",
            title="Email Rossi",
            metadata={
                "action": "notify_and_wakeup",
                "rule_id": "scheduled_agent_task",
                "rule_name": "Incarico programmato",
                "prompt": "Prepara bozza email",
            },
        )
        ev = rule_engine.evaluate_signal(sig, cfg)
        self.assertEqual(ev["decision"], "matched")
        self.assertEqual(ev["action"], "notify_and_wakeup")
        self.assertEqual(ev["rule_origin"], "proactive")

    # 3. ScheduledTaskSensor: puntuale, catch-up <= 48h, expired > 48h, dedup
    def test_scheduled_task_sensor_catchup_and_expiry(self) -> None:
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        t_due = provider.add(
            title="Prepara bozza Rossi",
            trigger_at="2026-12-06T09:00:00",
            action_mode="agent_task",
            action_prompt="Prepara bozza email per Rossi",
            expected_output="email_draft",
        )["item"]
        t_old = provider.add(
            title="Report vecchio di 4 giorni",
            trigger_at="2026-12-02T09:00:00",
            action_mode="agent_task",
            action_prompt="Prepara report vecchio",
            expected_output="report_doc",
        )["item"]
        t_future = provider.add(
            title="Promemoria futuro",
            trigger_at="2026-12-07T09:00:00",
            action_mode="remind_only",
        )["item"]

        now = datetime.datetime(2026, 12, 6, 12, 0, 0)
        sensor = ScheduledTaskSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={"enabled": True},
            catchup_max_hours=48,
            now_dt=now,
        )
        out = sensor.poll()
        sigs = out["signals"]
        self.assertEqual(len(sigs), 2)

        sig_due = next(s for s in sigs if s.metadata.get("task_id") == t_due["id"])
        sig_old = next(s for s in sigs if s.metadata.get("task_id") == t_old["id"])
        self.assertEqual(sig_due.metadata["action"], "notify_and_wakeup")
        self.assertFalse(sig_due.metadata.get("expired_catchup", False))
        self.assertEqual(sig_old.metadata["action"], "notify_only")
        self.assertTrue(sig_old.metadata.get("expired_catchup", False))
        self.assertNotIn(t_future["id"], [s.metadata.get("task_id") for s in sigs])

    # 4. CalendarSensor: Meeting-Aware DND, Pre-Meeting Briefing (Rossi sì, Dentista no), Conflitti, [AI]
    def test_calendar_sensor_dnd_briefing_conflicts_and_ai_tag(self) -> None:
        # Popola rubrica con cliente Rossi
        (self.user_root / "archivi" / "rubrica_contatti.json").write_text(
            json.dumps({"contatti": [{"nome": "Giorgio Rossi", "azienda": "Rossi Srl", "email": "giorgio@rossi.it"}]}),
            encoding="utf-8",
        )
        now = datetime.datetime(2026, 12, 6, 10, 0, 0)
        mock_events = [
            # Riunione in corso adesso (per DND)
            {
                "id": "ev_now",
                "summary": "Standup interno",
                "start": "2026-12-06T09:30:00+01:00",
                "end": "2026-12-06T10:30:00+01:00",
                "status": "confirmed",
                "attendees": [],
            },
            # Appuntamento cliente noto tra 30 min -> DEVE generare briefing
            {
                "id": "ev_rossi",
                "summary": "Call con Giorgio Rossi",
                "start": "2026-12-06T10:30:00+01:00",
                "end": "2026-12-06T11:15:00+01:00",
                "status": "confirmed",
                "attendees": ["giorgio@rossi.it"],
            },
            # Appuntamento personale tra 35 min -> NON deve generare briefing
            {
                "id": "ev_dentista",
                "summary": "Dentista",
                "start": "2026-12-06T10:35:00+01:00",
                "end": "2026-12-06T11:00:00+01:00",
                "status": "confirmed",
                "attendees": [],
            },
            # Evento con tag [AI] imminente
            {
                "id": "ev_ai",
                "summary": "[AI] Prepara riepilogo spese settimanali",
                "start": "2026-12-06T10:05:00+01:00",
                "end": "2026-12-06T10:15:00+01:00",
                "status": "confirmed",
                "attendees": [],
            },
        ]

        active_m = detect_active_meeting(mock_events, now)
        self.assertIsNotNone(active_m)
        self.assertEqual(active_m["id"], "ev_now")

        cal_sensor = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={
                "enabled": True,
                "pre_meeting_briefing": True,
                "briefing_lead_minutes": 45,
                "briefing_only_known_context": True,
                "conflict_alerts": True,
                "ai_tag_enabled": True,
            },
            now_dt=now,
            events_fetcher=lambda _cals, _tmin, _tmax: mock_events,
        )
        out = cal_sensor.poll()
        sigs = out["signals"]
        rule_ids = [s.metadata.get("rule_id") for s in sigs]
        self.assertIn("calendar_pre_meeting_briefing", rule_ids)
        self.assertIn("calendar_conflict", rule_ids)
        self.assertIn("calendar_ai_tag", rule_ids)
        # Dentista non deve avere briefing
        briefings = [s for s in sigs if s.metadata.get("rule_id") == "calendar_pre_meeting_briefing"]
        self.assertEqual(len(briefings), 1)
        self.assertIn("Rossi", briefings[0].title)

    # 4b. CalendarSensor: filtri intelligenti sui conflitti (colori diversi, già presenti allineati, nuovo impegno, toggle separato da [AI])
    def test_calendar_sensor_conflict_filters_and_independent_ai_tag(self) -> None:
        now = datetime.datetime(2026, 12, 6, 10, 0, 0)
        base_cfg = {
            "enabled": True,
            "pre_meeting_briefing": False,
            "conflict_alerts": True,
            "conflict_ignore_different_colors": True,
            "conflict_ignore_preexisting_aligned": True,
            "conflict_recent_hours": 4,
            "conflict_lookahead_days": 14,
            "ai_tag_enabled": True,
        }

        # Caso 1: Colori diversi (colorId 1 vs 2, e default vs colorId 3) -> 0 notifiche anche se appena creati
        diff_color_events = [
            {
                "id": "dc_1",
                "summary": "Impegno Blu",
                "start": "2026-12-06T14:00:00+01:00",
                "end": "2026-12-06T15:00:00+01:00",
                "status": "confirmed",
                "colorId": "1",
                "created": "2026-12-06T09:50:00+01:00",
            },
            {
                "id": "dc_2",
                "summary": "Impegno Rosso",
                "start": "2026-12-06T14:00:00+01:00",
                "end": "2026-12-06T15:00:00+01:00",
                "status": "confirmed",
                "colorId": "2",
                "created": "2026-12-06T09:55:00+01:00",
            },
            {
                "id": "dc_3",
                "summary": "Impegno Default",
                "start": "2026-12-06T16:00:00+01:00",
                "end": "2026-12-06T17:00:00+01:00",
                "status": "confirmed",
                "created": "2026-12-06T09:50:00+01:00",
            },
            {
                "id": "dc_4",
                "summary": "Impegno Verde",
                "start": "2026-12-06T16:15:00+01:00",
                "end": "2026-12-06T17:00:00+01:00",
                "status": "confirmed",
                "colorId": "3",
                "created": "2026-12-06T09:55:00+01:00",
            },
        ]
        s_dc = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg=base_cfg,
            now_dt=now,
            events_fetcher=lambda _c, _tmin, _tmax: diff_color_events,
        )
        dc_conflicts = [s for s in s_dc.poll()["signals"] if s.metadata.get("rule_id") == "calendar_conflict"]
        self.assertEqual(len(dc_conflicts), 0)

        # Caso 2: Impegni già presenti con orario di inizio perfettamente allineato (stesso colore) -> 0 notifiche
        aligned_old_events = [
            {
                "id": "al_1",
                "summary": "Riunione ricorrente A",
                "start": "2026-12-06T15:00:00+01:00",
                "end": "2026-12-06T16:00:00+01:00",
                "status": "confirmed",
                "created": "2026-11-01T09:00:00+01:00",
                "updated": "2026-11-01T09:00:00+01:00",
            },
            {
                "id": "al_2",
                "summary": "Riunione ricorrente B",
                "start": "2026-12-06T15:00:00+01:00",
                "end": "2026-12-06T15:45:00+01:00",
                "status": "confirmed",
                "created": "2026-11-02T09:00:00+01:00",
                "updated": "2026-11-02T09:00:00+01:00",
            },
        ]
        s_al = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg=base_cfg,
            now_dt=now,
            events_fetcher=lambda _c, _tmin, _tmax: aligned_old_events,
        )
        al_conflicts = [s for s in s_al.poll()["signals"] if s.metadata.get("rule_id") == "calendar_conflict"]
        self.assertEqual(len(al_conflicts), 0)

        # Caso 3: Nuovo impegno appena inserito (stesso colore, anche s1 == s2 e tra 3 giorni) -> 1 notifica, poi 0
        future_base = {
            "id": "fut_old",
            "summary": "Appuntamento esistente",
            "start": "2026-12-09T11:00:00+01:00",
            "end": "2026-12-09T12:00:00+01:00",
            "status": "confirmed",
            "created": "2026-11-15T09:00:00+01:00",
            "updated": "2026-11-15T09:00:00+01:00",
        }
        future_new = {
            "id": "fut_new",
            "summary": "Nuovo appuntamento",
            "start": "2026-12-09T11:00:00+01:00",
            "end": "2026-12-09T11:30:00+01:00",
            "status": "confirmed",
            "created": "2026-12-06T09:45:00+01:00",
            "updated": "2026-12-06T09:45:00+01:00",
        }
        s_new = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg=base_cfg,
            now_dt=now,
            events_fetcher=lambda _c, _tmin, _tmax: [future_base, future_new],
        )
        new_sigs = [s for s in s_new.poll()["signals"] if s.metadata.get("rule_id") == "calendar_conflict"]
        self.assertEqual(len(new_sigs), 1)
        self.assertIn("09/12", new_sigs[0].body_snippet)
        # Simula registrazione evento e riesegui poll -> 0 duplicati
        self.store.record_event(
            source="calendar",
            account="local",
            external_id=new_sigs[0].external_id,
            title=new_sigs[0].title,
            action="notify_only",
            rule_id="calendar_conflict",
        )
        new_sigs_2 = [s for s in s_new.poll()["signals"] if s.metadata.get("rule_id") == "calendar_conflict"]
        self.assertEqual(len(new_sigs_2), 0)

        # Caso 4: conflict_alerts=False con ai_tag_enabled=True -> 0 conflitti, ma [AI] attivo
        off_cfg = dict(base_cfg, conflict_alerts=False, ai_tag_enabled=True)
        ai_ev = {
            "id": "ev_ai_only",
            "summary": "[AI] Report settimanale",
            "start": "2026-12-06T10:05:00+01:00",
            "end": "2026-12-06T10:15:00+01:00",
            "status": "confirmed",
        }
        fut_new_2 = dict(future_new, id="fut_new_2")
        s_off = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg=off_cfg,
            now_dt=now,
            events_fetcher=lambda _c, _tmin, _tmax: [future_base, fut_new_2, ai_ev],
        )
        off_rids = [s.metadata.get("rule_id") for s in s_off.poll()["signals"]]
        self.assertNotIn("calendar_conflict", off_rids)
        self.assertIn("calendar_ai_tag", off_rids)

    # 5. ProactiveDigestSensor: Daily Digest (vuoto -> 0, popolato -> 1) e Stale Follow-up
    def test_proactive_digest_and_stale_followups(self) -> None:
        now = datetime.datetime(2026, 12, 6, 9, 0, 0)
        # Vuoto -> 0 segnali
        s_empty = ProactiveDigestSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={"daily_digest": {"enabled": True, "time": "08:45"}, "stale_followups": {"enabled": False}},
            now_dt=now,
            calendar_events=[],
        )
        self.assertEqual(len(s_empty.poll()["signals"]), 0)

        # Aggiungi ToDo in scadenza oggi + preventivo vecchio di 8 giorni
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        provider.add(title="Pagare F24", due="2026-12-06")

        prev_db = self.user_root / "data" / "preventivi.sqlite"
        con = sqlite3.connect(str(prev_db))
        con.execute(
            "CREATE TABLE preventivi (id INTEGER PRIMARY KEY, numero TEXT, cliente_nome TEXT, cliente_email TEXT, stato TEXT, totale REAL, updated_at TEXT)"
        )
        con.execute(
            "INSERT INTO preventivi VALUES (1, 'PREV-2026-009', 'Rossi Srl', 'info@rossi.it', 'INVIATO', 1200.0, '2026-11-25T10:00:00')"
        )
        con.commit()
        con.close()

        s_full = ProactiveDigestSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={
                "daily_digest": {"enabled": True, "time": "08:45", "include_calendar": True, "include_todos": True, "include_open_loops": True},
                "stale_followups": {"enabled": True, "stale_days": 5, "prepare_draft": True, "check_time": "08:30"},
            },
            now_dt=now,
            calendar_events=[],
        )
        sigs = s_full.poll()["signals"]
        sources = [s.source for s in sigs]
        self.assertIn("proactive_digest", sources)
        self.assertIn("stale_followup", sources)

    # 6. Watcher complete-task, DND defer/flush, UI endpoints (/api/scheduled, /api/scheduled/action, /api/update-settings) e remote_telegram
    def test_watcher_complete_task_dnd_ui_and_remote_telegram(self) -> None:
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        task = provider.add(
            title="Bozza email Rossi",
            trigger_at="2026-12-06T08:30:00",
            action_mode="agent_task",
            action_prompt="Prepara bozza",
            expected_output="email_draft",
        )["item"]

        ev_id, inserted = self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id=f"sched:{task['id']}:2026-12-06T08:30:00",
            title=task["title"],
            action="notify_and_wakeup",
            rule_id="scheduled_agent_task",
            payload={"task_id": task["id"], "signal": {"metadata": {"task_id": task["id"], "action_mode": "agent_task"}}},
        )
        self.assertTrue(inserted)

        # CLI complete-task
        rc = bw.main([
            "--user-root", str(self.user_root),
            "complete-task",
            "--event-id", str(ev_id),
            "--summary", "Bozza pronta per Giorgio Rossi",
            "--state-db", str(self.state_db),
            "--json",
        ])
        self.assertEqual(rc, 0)
        ev_after = self.store.get_event(ev_id)
        self.assertIsNotNone(ev_after)
        self.assertEqual(ev_after["payload"]["deliverable"]["summary"], "Bozza pronta per Giorgio Rossi")

        # live_bridge costruisce proactive deliverable
        live = live_bridge.build_event_live_state(ev_after, user_root=self.user_root)
        self.assertIsNotNone(live.get("proactive"))
        self.assertEqual(live["proactive"]["deliverable"]["summary"], "Bozza pronta per Giorgio Rossi")

        # Meeting-Aware DND defer + flush
        logger = logging.getLogger("test_proactive")
        res_def = bw._send_or_defer_toast(
            self.store,
            logger,
            event_id=ev_id,
            rule_id="scheduled_agent_task",
            title="Bozza pronta",
            body="Giorgio Rossi",
            defer_in_meeting=True,
            meeting_active=True,
        )
        self.assertTrue(res_def.get("deferred"))
        self.assertEqual(len(self.store.pending_deferred_toasts()), 1)

        # UI Server: GET /api/scheduled, POST /api/scheduled/action (snooze), POST /api/update-settings (proactive)
        ui = NotificationsUIServer(
            store=self.store,
            rules_path=self.rules_path,
            user_root=self.user_root,
            dry_run=True,
            port=0,
        )
        base_url = ui.start().rstrip("/")
        try:
            sched_res = _http_json(f"{base_url}/api/scheduled")
            self.assertTrue(sched_res["ok"])
            # Dopo complete-task l'azione one-shot (execution_state='ready') esce da 'In programma'
            self.assertEqual(sched_res["count"], 0)
            st_res = _http_json(f"{base_url}/api/state")
            self.assertEqual(st_res["scheduled_count"], 0)

            sn_res = _http_json(
                f"{base_url}/api/scheduled/action",
                method="POST",
                body={"id": task["id"], "action": "snooze", "preset": "tomorrow_morning"},
            )
            self.assertTrue(sn_res["ok"])
            self.assertEqual(sn_res["scheduled"]["count"], 1)

            upd_res = _http_json(
                f"{base_url}/api/update-settings",
                method="POST",
                body={"proactive": {"preset": "essential", "daily_digest": {"enabled": True, "time": "09:00"}}},
            )
            self.assertTrue(upd_res["ok"])
            self.assertTrue(upd_res["proactive"]["daily_digest"]["enabled"])
        finally:
            ui.stop()

        # Remote Telegram: _build_proactive_telegram_event
        tg_ev = bw._build_proactive_telegram_event(ev_after, user_root=self.user_root)
        self.assertEqual(tg_ev["bot_role"], "manager")
        self.assertEqual(tg_ev["reply_bot_flag"], "--bot manager")
        self.assertEqual(tg_ev["watcher_event_id"], ev_id)

    # 7. Persistenza reale ScheduledTaskSensor su backlog, ricorrenza multi-giorno e complete-task recurring vs one-shot
    def test_scheduled_sensor_persists_state_recurrence_and_complete_task(self) -> None:
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        t_rem = provider.add(
            title="Chiama fornitore",
            trigger_at="2026-12-06T09:00:00",
            action_mode="remind_only",
        )["item"]
        t_agent = provider.add(
            title="Prepara bozza one-shot",
            trigger_at="2026-12-06T09:30:00",
            action_mode="agent_task",
            action_prompt="Prepara bozza email per Bianchi",
            expected_output="email_draft",
        )["item"]
        t_rec = provider.add(
            title="Report giornaliero ricorrente",
            trigger_at="2026-12-04T08:30:00",
            action_mode="agent_task",
            action_prompt="Prepara report giornaliero",
            expected_output="report_doc",
            recurrence="daily",
        )["item"]
        t_exp = provider.add(
            title="Incarico scaduto 72h",
            trigger_at="2026-12-03T08:00:00",
            action_mode="agent_task",
            action_prompt="Prepara analisi vecchia",
            expected_output="summary",
        )["item"]

        now = datetime.datetime(2026, 12, 6, 12, 0, 0)
        sensor = ScheduledTaskSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={"enabled": True},
            catchup_max_hours=48,
            now_dt=now,
        )
        out = sensor.poll()
        sigs = out["signals"]
        self.assertEqual(len(sigs), 4)

        # Verifica che expired_notice per agent_task mantenga il prompt per run_expired_now
        sig_exp = next(s for s in sigs if s.metadata.get("task_id") == t_exp["id"])
        self.assertTrue(sig_exp.metadata.get("expired_catchup"))
        self.assertIn("Prepara analisi vecchia", sig_exp.metadata.get("prompt", ""))

        # Verifica persistenza reale in todo_backlog.json
        by_id = {it["id"]: it for it in provider.list_items(status_filter="all")}
        self.assertEqual(by_id[t_rem["id"]]["execution_state"], "notified")
        self.assertEqual(by_id[t_agent["id"]]["execution_state"], "pending")
        self.assertEqual(by_id[t_exp["id"]]["execution_state"], "expired_notice")
        # Ricorrenza multi-giorno deve avanzare strettamente oltre now (2026-12-06T12:00:00 -> 2026-12-07T08:30:00)
        self.assertEqual(by_id[t_rec["id"]]["execution_state"], "scheduled")
        self.assertEqual(by_id[t_rec["id"]]["trigger_at"], "2026-12-07T08:30:00")

        # complete-task su one-shot -> todo_updated=True, execution_state='ready'
        ev1, _ = self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id="sched:complete:oneshot",
            title=t_agent["title"],
            action="notify_and_wakeup",
            rule_id="scheduled_task_agent",
            payload={"signal": {"metadata": {"task_id": t_agent["id"]}}},
        )
        rc1 = bw.main([
            "--user-root", str(self.user_root),
            "complete-task", "--event-id", str(ev1),
            "--summary", "Fatto one-shot", "--state-db", str(self.state_db), "--json",
        ])
        self.assertEqual(rc1, 0)
        by_id2 = {it["id"]: it for it in provider.list_items(status_filter="all")}
        self.assertEqual(by_id2[t_agent["id"]]["execution_state"], "ready")
        self.assertEqual(by_id2[t_agent["id"]]["linked_event_id"], ev1)

        # complete-task su ricorrente -> preserva execution_state='scheduled'!
        ev2, _ = self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id="sched:complete:rec",
            title=t_rec["title"],
            action="notify_and_wakeup",
            rule_id="scheduled_task_agent",
            payload={"signal": {"metadata": {"task_id": t_rec["id"]}}},
        )
        rc2 = bw.main([
            "--user-root", str(self.user_root),
            "complete-task", "--event-id", str(ev2),
            "--summary", "Fatto ricorrente", "--state-db", str(self.state_db), "--json",
        ])
        self.assertEqual(rc2, 0)
        by_id3 = {it["id"]: it for it in provider.list_items(status_filter="all")}
        self.assertEqual(by_id3[t_rec["id"]]["execution_state"], "scheduled")
        self.assertEqual(by_id3[t_rec["id"]]["deliverable"]["summary"], "Fatto ricorrente")

    # 8. CalendarSensor: timeline daily, knowledge active-only, rubrica nome_display, anti-falsi-positivi JSON keys, RFC3339
    def test_calendar_sensor_context_matching_no_false_positives_and_rfc3339(self) -> None:
        from unittest import mock
        from sensors.calendar_sensor import match_known_business_context

        (self.user_root / "archivi" / "rubrica_contatti.json").write_text(
            json.dumps({
                "items": [
                    {"nome_display": "Studio Trea — Dott.ssa Elisa Predonzani", "nome": "Elisa", "email": ["e.predonzani@studiotrea.net"], "attivo": True},
                    {"nome_display": "Contatto Inattivo Srl", "nome": "Inattivo", "email": ["old@inattivo.it"], "attivo": False},
                ]
            }),
            encoding="utf-8",
        )
        (self.user_root / "memory" / "knowledge.json").write_text(
            json.dumps({
                "items": [
                    {"entity": "Meta Caraibica", "key": "listino", "value": "Sconto 10% clienti storici", "status": "active"},
                    {"entity": "VecchioCliente", "key": "nota", "value": "Obsoleto", "status": "superseded"},
                ]
            }),
            encoding="utf-8",
        )
        (self.user_root / "memory" / "timeline.json").write_text(
            json.dumps({
                "daily": [
                    {"title": "Preventivo Officina Furlan", "summary": "Inviata bozza preventivo revisione", "entities": ["Officina Furlan"]},
                ]
            }),
            encoding="utf-8",
        )

        # Match positivo su rubrica (nome_display)
        ctx_rub = match_known_business_context({"summary": "Incontro Predonzani", "attendees": []}, self.user_root)
        self.assertTrue(ctx_rub["matched"])
        self.assertIn("Studio Trea — Dott.ssa Elisa Predonzani", ctx_rub["contacts"])

        # Match positivo su timeline.daily
        ctx_tl = match_known_business_context({"summary": "Call Officina Furlan", "attendees": []}, self.user_root)
        self.assertTrue(ctx_tl["matched"])
        self.assertTrue(any("Furlan" in x for x in ctx_tl["timeline"]))

        # Match positivo su knowledge active, ignorato superseded e contatto inattivo
        ctx_kn = match_known_business_context({"summary": "Riunione Meta Caraibica", "attendees": []}, self.user_root)
        self.assertTrue(ctx_kn["matched"])
        ctx_old = match_known_business_context({"summary": "VecchioCliente Inattivo", "attendees": []}, self.user_root)
        self.assertFalse(ctx_old["matched"])

        # Anti falsi positivi: parole che sono chiavi JSON ("email", "note", "nome", "status", "azienda") NON devono fare match
        ctx_fp = match_known_business_context({"summary": "Controllo email note nome status azienda", "attendees": []}, self.user_root)
        self.assertFalse(ctx_fp["matched"])

        # Anti falsi positivi: identità del titolare in profilo_azienda.json esclusa dal matching (es. "Lez Andrea Biondo")
        (self.user_root / "config" / "profilo_azienda.json").write_text(
            json.dumps({
                "meta": {"profile_slug": "sergon"},
                "anagrafica": {"ragione_sociale": "Andrea Sergon", "rappresentante_legale": "Andrea Sergon"},
                "canali_comunicazione": {
                    "email_ordinaria": {"indirizzo_primario": "sergon.andrea@gmail.com", "indirizzo_secondario": "info@andreasergon.com"},
                    "email_accounts": [{"display_name": "Andrea Sergon", "email": "info@andreasergon.com"}],
                },
            }),
            encoding="utf-8",
        )
        prev_db = self.user_root / "data" / "preventivi.sqlite"
        con_p = sqlite3.connect(str(prev_db))
        con_p.execute(
            "CREATE TABLE IF NOT EXISTS preventivi (id INTEGER PRIMARY KEY, numero TEXT, cliente_nome TEXT, cliente_email TEXT, oggetto_richiesta TEXT)"
        )
        con_p.execute(
            "INSERT INTO preventivi VALUES (1, 'PREV-2026-0007', 'Andrea', 'info@metacaraibica.it', 'Soluzione Back-Office AI')"
        )
        con_p.commit()
        con_p.close()
        ctx_owner = match_known_business_context({"summary": "Lez Andrea Biondo", "attendees": []}, self.user_root)
        self.assertFalse(ctx_owner["matched"])

        # Anti falsi positivi: omonimia su singolo nome di battesimo quando il titolo ha nome+cognome
        (self.user_root / "archivi" / "rubrica_contatti.json").write_text(
            json.dumps({
                "items": [
                    {"nome_display": "Mario Rossi", "nome": "Mario", "cognome": "Rossi", "email": ["mario@rossi.it"], "attivo": True},
                ]
            }),
            encoding="utf-8",
        )
        ctx_hom = match_known_business_context({"summary": "Incontro Mario Biondo", "attendees": []}, self.user_root)
        self.assertFalse(ctx_hom["matched"])

        # CalendarSensor: default pre_meeting_briefing=False quando omesso, e briefing_ignore_patterns blocca il briefing
        now_t = datetime.datetime(2026, 12, 6, 10, 0, 0)
        ev_mario = [{
            "id": "ev_mario_rossi",
            "summary": "Lez Mario Rossi",
            "start": "2026-12-06T10:30:00+01:00",
            "end": "2026-12-06T11:00:00+01:00",
            "status": "confirmed",
            "attendees": [],
        }]
        cal_def_off = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={"enabled": True},
            now_dt=now_t,
            events_fetcher=lambda _cals, _tmin, _tmax: ev_mario,
        )
        self.assertEqual(cal_def_off.poll()["diagnostics"]["briefings"], 0)

        cal_ign = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={
                "enabled": True,
                "pre_meeting_briefing": True,
                "briefing_lead_minutes": 45,
                "briefing_only_known_context": True,
                "briefing_ignore_patterns": [r"^lez\b"],
            },
            now_dt=now_t,
            events_fetcher=lambda _cals, _tmin, _tmax: ev_mario,
        )
        self.assertEqual(cal_ign.poll()["diagnostics"]["briefings"], 0)

        # Verifica RFC3339 con timezone passato a calendar_tool.list_events
        captured_calls = []

        def _fake_list_events(calendar_id="primary", time_min=None, time_max=None):
            captured_calls.append((calendar_id, time_min, time_max))
            return []

        fake_mod = type(sys)("calendar_tool")
        fake_mod.list_events = _fake_list_events  # type: ignore[attr-defined]
        with mock.patch.dict(sys.modules, {"calendar_tool": fake_mod}):
            cal = CalendarSensor(user_root=self.user_root, store=self.store, cfg={"calendar_ids": ["primary"]}, now_dt=datetime.datetime(2026, 12, 6, 10, 0, 0))
            cal.poll()
        self.assertEqual(len(captured_calls), 1)
        _cid, tmin, tmax = captured_calls[0]
        self.assertTrue("+" in tmin or "-" in tmin[10:] or tmin.endswith("Z"), f"time_min privo di tz: {tmin}")
        self.assertTrue("+" in tmax or "-" in tmax[10:] or tmax.endswith("Z"), f"time_max privo di tz: {tmax}")

    # 9. Daily Digest riceve eventi da CalendarSensor, Stale Preventivi usa cliente_nome/numero, cap toasts & quiet_hours
    def test_poll_proactive_once_calendar_to_digest_stale_names_and_toast_cap(self) -> None:
        from unittest import mock

        prev_db = self.user_root / "data" / "preventivi.sqlite"
        con = sqlite3.connect(str(prev_db))
        con.execute(
            "CREATE TABLE preventivi (id INTEGER PRIMARY KEY, numero TEXT, cliente_nome TEXT, cliente_email TEXT, stato TEXT, totale REAL, updated_at TEXT)"
        )
        con.execute(
            "INSERT INTO preventivi VALUES (1, 'PREV-2026-009', 'Rossi Srl', 'info@rossi.it', 'INVIATO', 1200.0, '2026-11-25T10:00:00')"
        )
        con.commit()
        con.close()

        now = datetime.datetime(2026, 12, 6, 9, 0, 0)
        cal_events = [
            {
                "id": "ev_today_1",
                "summary": "Riunione Bilancio",
                "start": "2026-12-06T11:00:00+01:00",
                "end": "2026-12-06T12:00:00+01:00",
                "status": "confirmed",
            }
        ]
        cfg = rule_engine.load_watcher_rules(self.rules_path)
        cfg["proactive"]["daily_digest"]["enabled"] = True
        cfg["proactive"]["daily_digest"]["time"] = "08:45"
        cfg["proactive"]["stale_followups"]["enabled"] = True
        cfg["proactive"]["stale_followups"]["check_time"] = "08:30"
        cfg["proactive"]["max_proactive_toasts_per_day"] = 1

        with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            res = bw.poll_proactive_once(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=cfg,
                dry_run=False,
                no_notify=False,
                run_scheduled=False,
                run_calendar=True,
                run_digest=True,
                now_dt=now,
                calendar_events_override=cal_events,
            )
        self.assertTrue(res["ok"])
        digest_ev = next((r for r in res["results"] if r.get("source") == "proactive_digest"), None)
        stale_ev = next((r for r in res["results"] if r.get("source") == "stale_followup"), None)
        self.assertIsNotNone(digest_ev)
        self.assertIsNotNone(stale_ev)
        self.assertIn("Rossi Srl", stale_ev["title"])
        self.assertIn("PREV-2026-009", stale_ev["title"])
        self.assertLessEqual(m_toast.call_count, 1)

    # 10. UI roundtrip completo: settings proattive, /api/scheduled/create, /api/scheduled/action, HTML/JS contract & syntax
    def test_ui_proactive_settings_scheduled_create_and_html_js_contract(self) -> None:
        import re as _re
        import subprocess as _sp

        run_now_called = []
        ui = NotificationsUIServer(
            store=self.store,
            rules_path=self.rules_path,
            user_root=self.user_root,
            dry_run=True,
            port=0,
            on_run_scheduled_now=lambda: (run_now_called.append(True) or {"ok": True}),
        )
        base_url = ui.start().rstrip("/")
        try:
            # 1. Payload esatto di saveProactiveSettings() in notifications_ui.py
            pro_payload = {
                "preset": "full",
                "time_slots": {"morning": "08:15", "afternoon": "14:45", "evening": "18:45"},
                "scheduled_tasks": {"enabled": True},
                "calendar": {
                    "enabled": True,
                    "meeting_aware_dnd": True,
                    "pre_meeting_briefing": True,
                    "briefing_lead_minutes": 30,
                    "conflict_alerts": True,
                    "ai_tag_enabled": True,
                },
                "daily_digest": {"enabled": True, "time": "08:40"},
                "stale_followups": {"enabled": True, "stale_days": 7, "prepare_draft": True},
                "model": "pro",
                "catchup_max_hours": 72,
            }
            upd = _http_json(f"{base_url}/api/update-settings", method="POST", body={"proactive": pro_payload})
            self.assertTrue(upd["ok"])
            st = _http_json(f"{base_url}/api/state")
            pro_st = st["proactive"]
            self.assertEqual(pro_st["preset"], "full")
            self.assertEqual(pro_st["time_slots"]["morning"], "08:15")
            self.assertEqual(pro_st["calendar"]["briefing_lead_minutes"], 30)
            self.assertTrue(pro_st["daily_digest"]["enabled"])
            self.assertEqual(pro_st["stale_followups"]["stale_days"], 7)
            self.assertEqual(pro_st["catchup_max_hours"], 72)

            # 2. /api/scheduled/create (remind_only con trigger vuoto -> default tomorrow_morning con slot 08:15; agent_task)
            c1 = _http_json(
                f"{base_url}/api/scheduled/create",
                method="POST",
                body={"title": "Chiamare commercialista", "trigger_at": "", "action_mode": "remind_only"},
            )
            self.assertTrue(c1["ok"])
            it1 = c1["item"]["item"]
            self.assertEqual(it1["action_mode"], "remind_only")
            self.assertEqual(it1["execution_state"], "scheduled")
            self.assertTrue(it1["trigger_at"].endswith("T08:15:00"))

            c2 = _http_json(
                f"{base_url}/api/scheduled/create",
                method="POST",
                body={"title": "Prepara email Rossi", "trigger_at": "2026-12-08T09:00", "action_mode": "agent_task"},
            )
            self.assertTrue(c2["ok"])
            it2 = c2["item"]["item"]
            self.assertEqual(it2["action_mode"], "agent_task")
            self.assertEqual(it2["action_prompt"], "Prepara email Rossi")

            # 3. /api/scheduled/action: run_now usa on_run_scheduled_now, cancel, done
            rn = _http_json(f"{base_url}/api/scheduled/action", method="POST", body={"id": it2["id"], "action": "run_now"})
            self.assertTrue(rn["ok"])
            dn = _http_json(f"{base_url}/api/scheduled/action", method="POST", body={"id": it1["id"], "action": "done"})
            self.assertTrue(dn["ok"])

            # 4. Verifica HTML/JS contract + sintassi JS con node --check
            with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
            for broken_key in (
                "catchup_max_age_hours",
                "dnd_during_meetings",
                "meeting_prep_enabled",
                "stale_followup:",
                "keep_sync",
                "prepare_draft\"",
            ):
                self.assertNotIn(broken_key, html_txt)
            self.assertIn("save_deliverable_draft", html_txt)
            self.assertIn("send_deliverable_draft", html_txt)
            self.assertIn("Risultato dell'assistente", html_txt)
            self.assertIn("Riprova ora", html_txt)
            self.assertIn("In elaborazione...", html_txt)
            self.assertIn("renderMarkdownSafe(resultText)", html_txt)

            m_script = _re.search(r"<script>([\s\S]*?)</script>", html_txt)
            self.assertIsNotNone(m_script)
            js_tmp = self.user_root / "runtime" / "_check_ui.js"
            js_tmp.write_text(m_script.group(1), encoding="utf-8")
            chk = _sp.run(["node", "--check", str(js_tmp)], capture_output=True, text=True, timeout=10)
            self.assertEqual(chk.returncode, 0, f"Errore sintassi JS in notifications_ui.py:\n{chk.stderr}")
        finally:
            ui.stop()

    def test_resolve_agentapi_cmd_bypasses_bat_wrapper(self):
        import wakeup_adapter  # type: ignore

        fake_bat = self.user_root / "runtime" / "agentapi.BAT"
        fake_bat.parent.mkdir(parents=True, exist_ok=True)
        fake_bat.write_text(f'@echo off\n"{sys.executable}" agentapi %*\n', encoding="utf-8")

        resolved = wakeup_adapter._resolve_agentapi_cmd(str(fake_bat))
        if os.name == "nt":
            self.assertEqual(resolved, [sys.executable, "agentapi"])
        else:
            self.assertEqual(resolved, [str(fake_bat)])

    def test_agent_task_prompt_enforces_direct_execution_and_zero_tech_tone(self) -> None:
        from sensors.scheduled_task_sensor import _build_agent_task_prompt  # type: ignore

        prompt = _build_agent_task_prompt(
            {
                "id": "todo_test_1",
                "title": "Fai riassunto delle email ricevute oggi",
                "action_prompt": "Fai riassunto delle email ricevute oggi",
                "expected_output": "reminder",
            },
            "2026-12-06T13:29:00",
        )
        self.assertIn("ESECUZIONE DIRETTA IMMEDIATA", prompt)
        self.assertIn("invoke_subagent", prompt)
        self.assertIn("TONO ZERO-TECH OBBLIGATORIO", prompt)
        self.assertIn("OUTPUT DIRETTO IN CARD", prompt)
        self.assertIn("--detail", prompt)

    def test_live_bridge_keeps_working_while_subagent_pending_or_interim_reply(self) -> None:
        import live_bridge  # type: ignore

        t_path = self.user_root / "runtime" / "transcript_subagent.jsonl"
        t_path.parent.mkdir(parents=True, exist_ok=True)
        records = [
            {"type": "USER_INPUT", "content": "[Richiesta #77] Fai riassunto delle email ricevute oggi"},
            {
                "type": "PLANNER_RESPONSE",
                "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Backoffice Task Executor"}}],
                "status": "DONE",
            },
            {
                "type": "PLANNER_RESPONSE",
                "content": "Ho delegato l'esecuzione del task pianificato #77 a un subagente esecutivo dedicato. Attendo il suo report.",
                "status": "DONE",
            },
        ]
        t_path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
        parsed = live_bridge.parse_transcript_live(t_path)
        self.assertEqual(parsed["phase"], "working")
        self.assertTrue(live_bridge._is_interim_delegation_reply(parsed["last_reply"]))

        # Dopo la risposta del subagente e la risposta finale umana -> waiting_user
        records.append({"type": "SYSTEM_MESSAGE", "content": "[Message] sender=abc content=Fatto"})
        records.append(
            {
                "type": "PLANNER_RESPONSE",
                "content": "Ecco il riepilogo delle email di oggi: hai ricevuto due messaggi.",
                "status": "DONE",
            }
        )
        t_path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
        parsed2 = live_bridge.parse_transcript_live(t_path)
        self.assertEqual(parsed2["phase"], "waiting_user")

    def test_live_bridge_inlines_markdown_reports_and_filters_3016_links(self) -> None:
        import live_bridge  # type: ignore

        md_file = self.user_root / "runtime" / "riassunto_email_2026-12-06.md"
        pdf_file = self.user_root / "runtime" / "preventivo_test.pdf"
        md_file.parent.mkdir(parents=True, exist_ok=True)
        md_file.write_text("# Riepilogo di oggi\n\n- Messaggio importante da Rossi", encoding="utf-8")
        pdf_file.write_bytes(b"%PDF-1.4\n")

        ev = {
            "id": 76,
            "source": "scheduled_task",
            "status": "unread",
            "wakeup_status": "triggered",
            "payload": {
                "signal": {"metadata": {"task_id": "todo_1", "action_mode": "agent_task"}},
                "deliverable": {
                    "summary": "Hai ricevuto 2 email oggi.",
                    "detail": "Dettaglio esteso opzionale",
                    "artifacts": [str(md_file), str(pdf_file)],
                    "draft_eml_path": "",
                    "completed_at": "2026-12-06T13:31:40",
                },
            },
        }
        state = live_bridge.build_event_live_state(ev, user_root=self.user_root)
        deliv = state["proactive"]["deliverable"]
        self.assertEqual(len(deliv["inline_reports"]), 1)
        self.assertIn("Messaggio importante da Rossi", deliv["inline_reports"][0]["content"])
        self.assertEqual([a["name"] for a in deliv["artifact_links"]], ["preventivo_test.pdf"])
        self.assertEqual(deliv["detail"], "Dettaglio esteso opzionale")

    def test_scheduled_create_uses_async_sync_and_ui_has_button_spinner(self) -> None:
        import todo_manager  # type: ignore

        ui = NotificationsUIServer(
            store=self.store,
            rules_path=self.rules_path,
            user_root=self.user_root,
            dry_run=True,
            port=0,
        )
        base_url = ui.start().rstrip("/")
        captured_kwargs: Dict[str, Any] = {}
        orig_add = todo_manager.LocalJsonTodoProvider.add

        def _spy_add(prov_self, *args, **kwargs):
            captured_kwargs.update(kwargs)
            return orig_add(prov_self, *args, **kwargs)

        try:
            with unittest.mock.patch.object(todo_manager.LocalJsonTodoProvider, "add", new=_spy_add):
                res = _http_json(
                    f"{base_url}/api/scheduled/create",
                    method="POST",
                    body={
                        "title": "Prepara riepilogo email serale",
                        "trigger_at": "2026-12-06T18:30",
                        "action_mode": "agent_task",
                    },
                )
            self.assertTrue(res["ok"])
            self.assertTrue(captured_kwargs.get("async_sync"))
            self.assertEqual(res["item"]["item"]["action_mode"], "agent_task")

            with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
            self.assertIn("btn-spinner", html_txt)
            self.assertIn("withButtonBusy", html_txt)
            self.assertIn("SPINNER_DELAY_MS", html_txt)
            self.assertIn("createScheduledItem(this)", html_txt)
            self.assertIn("scheduleAutoAckIfViewed", html_txt)
            self.assertIn("source: 'auto_view'", html_txt)
        finally:
            ui.stop()

    def test_list_scheduled_excludes_triggered_and_completed_one_shot_items(self) -> None:
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        t_sched = provider.add(title="Futuro", trigger_at="2026-12-07T09:00:00", action_mode="remind_only")["item"]
        t_ready = provider.add(title="Eseguito", trigger_at="2026-12-06T10:00:00", action_mode="agent_task")["item"]
        t_notif = provider.add(title="Triggerato", trigger_at="2026-12-06T10:05:00", action_mode="remind_only")["item"]
        t_exp = provider.add(title="Scaduto", trigger_at="2026-12-01T10:00:00", action_mode="remind_only")["item"]
        provider.update_item(t_ready["id"], {"execution_state": "ready"})
        provider.update_item(t_notif["id"], {"execution_state": "notified"})
        provider.update_item(t_exp["id"], {"execution_state": "expired_notice"})

        active_ids = [it["id"] for it in provider.list_scheduled(include_done=False)]
        self.assertEqual(active_ids, [t_sched["id"]])
        all_ids = {it["id"] for it in provider.list_scheduled(include_done=True)}
        self.assertTrue({t_sched["id"], t_ready["id"], t_notif["id"], t_exp["id"]}.issubset(all_ids))

    def test_silent_notification_directive_in_proactive_prompts(self) -> None:
        from sensors.scheduled_task_sensor import _build_agent_task_prompt  # type: ignore
        from sensors.calendar_sensor import CalendarSensor  # type: ignore
        from sensors.proactive_digest_sensor import ProactiveDigestSensor  # type: ignore

        p_task = _build_agent_task_prompt(
            {"id": "t1", "title": "Controlla email", "action_prompt": "Controlla email"},
            "2026-12-06T16:00:00",
        )
        self.assertIn("SILENZIO NOTIFICA", p_task)
        self.assertIn("schedule(DurationSeconds=259200", p_task)

        now = datetime.datetime(2026, 12, 6, 9, 0, 0)
        cal_events = [
            {
                "id": "ev_brief_1",
                "summary": "Riunione Cliente Rossi",
                "start": "2026-12-06T09:15:00+01:00",
                "end": "2026-12-06T10:00:00+01:00",
                "status": "confirmed",
            },
            {
                "id": "ev_ai_1",
                "summary": "[AI] Prepara sintesi settimana",
                "start": "2026-12-06T09:05:00+01:00",
                "end": "2026-12-06T09:30:00+01:00",
                "status": "confirmed",
            },
        ]
        cal_sensor = CalendarSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={
                "enabled": True,
                "pre_meeting_briefing": True,
                "briefing_only_known_context": False,
                "briefing_lead_minutes": 30,
                "ai_tag_enabled": True,
            },
            now_dt=now,
            events_fetcher=lambda _ids, _tmin, _tmax: cal_events,
        )
        cal_res = cal_sensor.poll()
        cal_prompts = [
            str(s.metadata.get("prompt") or "")
            for s in cal_res["signals"]
            if s.metadata.get("trigger_type") in ("pre_meeting_briefing", "ai_tag")
        ]
        self.assertGreaterEqual(len(cal_prompts), 2)
        for cp in cal_prompts:
            self.assertIn("SILENZIO NOTIFICA", cp)
            self.assertIn("schedule(DurationSeconds=259200", cp)

        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        old_item = provider.add(title="Sollecito fermo", due="2026-11-01")["item"]
        dig_sensor = ProactiveDigestSensor(
            user_root=self.user_root,
            store=self.store,
            cfg={"stale_followups": {"enabled": True, "stale_days": 5, "prepare_draft": True, "check_time": "08:00"}},
            now_dt=now,
        )
        dig_res = dig_sensor.poll()
        stale_prompts = [
            str(s.metadata.get("prompt") or "")
            for s in dig_res["signals"]
            if s.source == "stale_followup"
        ]
        self.assertTrue(stale_prompts)
        for sp in stale_prompts:
            self.assertIn("SILENZIO NOTIFICA", sp)
            self.assertIn("schedule(DurationSeconds=259200", sp)

    def test_wakeup_adapter_silent_worker_delete_and_cleanup(self) -> None:
        import unittest.mock
        import wakeup_adapter  # type: ignore

        calls: List[Tuple[str, Dict[str, Any]]] = []

        class _FakeResp:
            def __init__(self, payload: Dict[str, Any]) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=10):
            url = req.full_url
            body = json.loads(req.data.decode("utf-8")) if req.data else {}
            calls.append((url, body))
            if url.endswith("/ListConversations"):
                return _FakeResp(
                    {
                        "conversations": [
                            {"id": "cid_keep", "metadata": {"tags": ["watcher", "silent_worker"]}},
                            {"id": "cid_old_1", "metadata": {"tags": ["watcher", "silent_worker"]}},
                            {"id": "cid_normal", "metadata": {"tags": ["watcher"]}},
                        ]
                    }
                )
            return _FakeResp({})

        env_patch = {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:49999", "ANTIGRAVITY_CSRF_TOKEN": "tok_test"}
        with unittest.mock.patch.dict(os.environ, env_patch, clear=False), unittest.mock.patch.object(
            wakeup_adapter.urllib.request, "urlopen", side_effect=_fake_urlopen
        ):
            d_res = wakeup_adapter.delete_antigravity_conversation("cid_single")
            self.assertTrue(d_res["ok"])
            self.assertEqual(d_res["conversation_id"], "cid_single")

            c_res = wakeup_adapter.cleanup_silent_worker_conversations(keep_id="cid_keep")
            self.assertTrue(c_res["ok"])
            self.assertEqual(c_res["deleted_ids"], ["cid_old_1"])
            self.assertEqual(c_res["deleted_count"], 1)

        del_bodies = [b for u, b in calls if u.endswith("/DeleteConversation")]
        self.assertIn({"conversationId": "cid_single"}, del_bodies)
        self.assertIn({"conversationId": "cid_old_1"}, del_bodies)
        self.assertNotIn({"conversationId": "cid_keep"}, del_bodies)
        self.assertNotIn({"conversationId": "cid_normal"}, del_bodies)

    def test_cleanup_idle_only_skips_running_and_silence_prompt_avoids_empty_turn(self) -> None:
        import unittest.mock
        import wakeup_adapter  # type: ignore
        from sensors.scheduled_task_sensor import _build_agent_task_prompt  # type: ignore

        calls: List[Tuple[str, Dict[str, Any]]] = []

        class _FakeResp:
            def __init__(self, payload: Dict[str, Any]) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=10):
            url = req.full_url
            body = json.loads(req.data.decode("utf-8")) if req.data else {}
            calls.append((url, body))
            if url.endswith("/ListConversations"):
                return _FakeResp(
                    {
                        "conversations": [
                            {
                                "id": "cid_running",
                                "metadata": {"tags": ["watcher", "silent_worker", "memory_digest"]},
                                "state": {"runState": "RUN_STATE_RUNNING"},
                            },
                            {
                                "id": "cid_idle",
                                "metadata": {"tags": ["watcher", "silent_worker", "memory_digest"]},
                                "state": {"runState": "RUN_STATE_IDLE"},
                            },
                        ]
                    }
                )
            return _FakeResp({})

        env_patch = {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:49999", "ANTIGRAVITY_CSRF_TOKEN": "tok_test"}
        with unittest.mock.patch.dict(os.environ, env_patch, clear=False), unittest.mock.patch.object(
            wakeup_adapter.urllib.request, "urlopen", side_effect=_fake_urlopen
        ):
            r1 = wakeup_adapter.cleanup_silent_worker_conversations(keep_id="", idle_only=True)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["deleted_ids"], ["cid_idle"])

            r2 = wakeup_adapter.cleanup_memory_digest_conversations(keep_id="", idle_only=True)
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["deleted_ids"], ["cid_idle"])

        p_task = _build_agent_task_prompt(
            {"id": "t2", "title": "Verifica", "action_prompt": "Verifica"},
            "2026-12-17T16:00:00",
        )
        self.assertIn("schedule(DurationSeconds=259200, Prompt='idle_cleanup')", p_task)
        self.assertIn("solo carattere", p_task)
        self.assertNotIn("termina senza altro testo", p_task)

    def test_wakeup_adapter_model_resolution_and_auto_optimizer_no_hydrogen(self) -> None:
        import unittest.mock
        import backoffice_watcher as bw  # type: ignore
        import wakeup_adapter  # type: ignore

        self.assertEqual(wakeup_adapter.resolve_agy_model("orchestrator"), "gemini-pro-orchestrator-neon")
        self.assertEqual(wakeup_adapter.resolve_agy_model("neon_high"), "gemini-4-neon-high")
        self.assertEqual(wakeup_adapter.resolve_agy_model("neon_medium"), "gemini-4-neon-medium")
        self.assertEqual(wakeup_adapter.resolve_agy_model("pro"), "gemini-4-neon-medium")
        self.assertEqual(wakeup_adapter.resolve_agy_model("flash"), "gemini-helium-low")
        self.assertEqual(wakeup_adapter.resolve_agy_model("helium_low"), "gemini-helium-low")
        self.assertEqual(wakeup_adapter.resolve_agy_model("gemini-4-hydrogen-low"), "gemini-helium-low")

        captured_bodies: List[Dict[str, Any]] = []

        class _FakeResp:
            def read(self) -> bytes:
                return json.dumps({"conversation": {"id": "cid_mod_1"}}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=10):
            if req.full_url.endswith("/CreateConversation"):
                captured_bodies.append(json.loads(req.data.decode("utf-8")))
            return _FakeResp()

        env_patch = {
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:49999",
            "ANTIGRAVITY_CSRF_TOKEN": "tok_test",
            "ANTIGRAVITY_PROJECT_ID": "proj_test",
        }
        with unittest.mock.patch.dict(os.environ, env_patch, clear=False), unittest.mock.patch.object(
            wakeup_adapter.urllib.request, "urlopen", side_effect=_fake_urlopen
        ):
            r = wakeup_adapter._try_conversation_service("prompt", "title", "orchestrator", tags=["watcher"])
            self.assertTrue(r["ok"])
        self.assertEqual(captured_bodies[0]["model"], "gemini-pro-orchestrator-neon")

        # Guardia anti-helium/anti-hydrogen su auto_optimizer (sia maintainer sia client, anche con config legacy)
        for legacy in ({}, {"model": "pro"}, {"model": "flash"}, {"model": "gemini-helium-low"}, {"model": "gemini-4-hydrogen-low"}):
            m_maint = bw._resolve_auto_optimizer_model(legacy, "maintainer")
            m_cli = bw._resolve_auto_optimizer_model(legacy, "client")
            self.assertEqual(wakeup_adapter.resolve_agy_model(m_maint), "gemini-pro-orchestrator-neon")
            self.assertEqual(wakeup_adapter.resolve_agy_model(m_cli), "gemini-4-neon-medium")
            self.assertNotIn("helium", wakeup_adapter.resolve_agy_model(m_maint).lower())
            self.assertNotIn("helium", wakeup_adapter.resolve_agy_model(m_cli).lower())
            self.assertNotIn("hydrogen", wakeup_adapter.resolve_agy_model(m_maint).lower())
            self.assertNotIn("hydrogen", wakeup_adapter.resolve_agy_model(m_cli).lower())

    def test_yellow_lane_ui_card_and_handle_optimizer_decision(self) -> None:
        import urllib.request
        import unittest.mock
        import backoffice_watcher as bw  # type: ignore
        from notifications_ui import NotificationsUIServer  # type: ignore
        import wakeup_adapter  # type: ignore

        fake_engine = self.user_root / "_fake_engine_opt"
        inbox_dir = fake_engine / "Manutentore" / "engine_proposals_inbox"
        bdir = inbox_dir / "OPT-20261217-120000-zz99"
        pdir = bdir / "proposals" / "PROP-03-sidecar-fix"
        pdir.mkdir(parents=True, exist_ok=True)
        (bdir / "manifest.json").write_text(
            json.dumps({
                "bundle_id": "OPT-20261217-120000-zz99",
                "client_alias": "cli-test",
                "maintainer_status": "pending",
                "proposals": [{
                    "id": "PROP-03",
                    "folder": "PROP-03-sidecar-fix",
                    "title": "PROP-03: Sidecar fix",
                    "kind": "tool_patch",
                    "target_path": "docs_sidecar.py",
                    "severity": "medium",
                    "occurrences": 1,
                }],
            }),
            encoding="utf-8",
        )
        (pdir / "PROPOSAL.md").write_text("# PROP-03: Sidecar fix\n\n## Diagnosi\nDettaglio test.\n", encoding="utf-8")
        (pdir / "patch.diff").write_text("--- a/docs_sidecar.py\n+++ b/docs_sidecar.py\n@@ -1,1 +1,2 @@\n+# test\n", encoding="utf-8")

        ev_id, _ = self.store.record_event(
            source="auto_optimizer",
            account="maintainer",
            external_id="sys004_blocked_ui_test_1",
            title="Ottimizzazione: azione richiesta (PROP-03 Corsia Gialla)",
            action="notify_only",
            rule_id="sys004_blocked",
            status="unread",
            wakeup_status="completed",
            payload={
                "summary": "Nel bundle OPT-20261217-120000-zz99 PROP-03 bloccata in Corsia Gialla.",
                "details": "Target PROP-03-sidecar-fix: docs_sidecar.py.",
            },
        )

        # 1. UI Server: HTML contiene renderAutoOptimizerDetail e /api/optimizer/decision instrada al callback
        captured_dec: List[Dict[str, Any]] = []
        ui = NotificationsUIServer(
            store=self.store,
            rules_path=self.rules_path,
            user_root=self.user_root,
            dry_run=True,
            port=0,
            on_optimizer_decision=lambda d: (captured_dec.append(d) or {"ok": True, "message": "ok"}),
        )
        url = ui.start()
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                html_txt = resp.read().decode("utf-8")
            self.assertIn("renderAutoOptimizerDetail", html_txt)
            self.assertIn("submitOptimizerDecision", html_txt)
            self.assertIn("api/optimizer/decision", html_txt)
            self.assertIn("Il problema", html_txt)
            self.assertIn("Il fix proposto", html_txt)
            self.assertNotIn("renderDiffHtml", html_txt)
            self.assertNotIn("Anteprima codice (patch.diff)", html_txt)

            req = urllib.request.Request(
                f"{url.rstrip('/')}/api/optimizer/decision",
                data=json.dumps({"event_id": ev_id, "decision": "reject", "note": "test"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp2:
                out_dec = json.loads(resp2.read().decode("utf-8"))
            self.assertTrue(out_dec["ok"])
            self.assertEqual(captured_dec[0]["decision"], "reject")
        finally:
            ui.stop()

        # 2. handle_optimizer_decision(reject): 0 token, aggiorna manifest, diario, bacheca e store
        bacheca_f = self.user_root / "notifiche" / "notifica_bacheca_agente_locale.md"
        bacheca_f.parent.mkdir(parents=True, exist_ok=True)
        bacheca_f.write_text(
            "- **[2026-12-17 12:00 UTC]** [SYS-004 Ottimizzazione] PROP-03 bloccata OPT-20261217-120000-zz99\n"
            "- **[2026-12-17 12:01 UTC]** Nota diversa da preservare\n",
            encoding="utf-8",
        )
        res_rej = bw.handle_optimizer_decision(
            user_root=self.user_root,
            store=self.store,
            data={"event_id": ev_id, "decision": "reject", "note": "Non necessaria"},
            dry_run=True,
            engine_root_override=fake_engine,
        )
        self.assertTrue(res_rej["ok"])
        self.assertEqual(res_rej["opt_decision"]["status"], "rejected")
        mf_after = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(mf_after["maintainer_status"], "processed")
        self.assertEqual(mf_after["proposal_decisions"]["PROP-03"]["status"], "rejected")
        self.assertTrue((fake_engine / "Manutentore" / "OTTIMIZZAZIONI_APPLICATE.md").is_file())
        b_after = bacheca_f.read_text(encoding="utf-8")
        self.assertIn("Nota diversa da preservare", b_after)
        self.assertNotIn("OPT-20261217-120000-zz99", b_after)

        # 3. handle_optimizer_decision(approve): dirty tree fallisce subito a 0 token
        ev_id2, _ = self.store.record_event(
            source="auto_optimizer",
            account="maintainer",
            external_id="sys004_blocked_ui_test_2",
            title="Ottimizzazione: azione richiesta (PROP-03 Corsia Gialla)",
            action="notify_only",
            rule_id="sys004_blocked",
            status="unread",
            wakeup_status="completed",
            payload={"summary": "OPT-20261217-120000-zz99 PROP-03"},
        )
        opt_m = bw._load_optimizer_engine_module(bw.ENGINE_ROOT)
        with unittest.mock.patch.object(
            opt_m,
            "detect_environment_role",
            return_value={"can_auto_publish": False, "branch": "main", "dirty_tracked_count": 2},
        ), unittest.mock.patch.object(wakeup_adapter, "create_antigravity_conversation") as mock_create:
            res_dirty = bw.handle_optimizer_decision(
                user_root=self.user_root,
                store=self.store,
                data={"event_id": ev_id2, "decision": "approve"},
                dry_run=False,
                engine_root_override=fake_engine,
            )
            self.assertFalse(res_dirty["ok"])
            self.assertEqual(res_dirty["error"], "dirty_tree")
            mock_create.assert_not_called()

        # 4. handle_optimizer_decision(approve, dry_run=True): risolve modello orchestrator (mai helium/hydrogen)
        res_ok = bw.handle_optimizer_decision(
            user_root=self.user_root,
            store=self.store,
            data={"event_id": ev_id2, "decision": "approve", "note": "ok procedi"},
            rules_cfg={"auto_optimizer": {"model": "gemini-helium-low"}},
            dry_run=True,
            engine_root_override=fake_engine,
        )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(wakeup_adapter.resolve_agy_model(res_ok["model"]), "gemini-pro-orchestrator-neon")
        self.assertNotIn("helium", wakeup_adapter.resolve_agy_model(res_ok["model"]).lower())
        self.assertNotIn("hydrogen", wakeup_adapter.resolve_agy_model(res_ok["model"]).lower())

    def test_live_bridge_keeps_proactive_deliverable_ready_after_chat_deleted(self) -> None:
        import live_bridge  # type: ignore

        ev = {
            "id": 99,
            "source": "scheduled_task",
            "wakeup_status": "triggered",
            "payload": {
                "ai_backend": "conversation_service",
                "ai_conv_id": "deleted-conv-id-0001",
                "deliverable": {
                    "summary": "Riepilogo completato senza errori.",
                    "detail": "Dettaglio completo delle email di oggi.",
                    "artifacts": [],
                    "draft_eml_path": "",
                    "completed_at": "2026-12-06T15:55:00",
                },
                "signal": {"subject": "Riassunto email", "metadata": {"action_mode": "agent_task"}},
            },
        }
        live = live_bridge.build_event_live_state(
            ev,
            user_root=self.user_root,
            app_brain_dir=self.user_root / "nonexistent_brain",
            cli_brain_dir=self.user_root / "nonexistent_cli_brain",
        )
        self.assertEqual(live["phase"], "waiting_user")
        self.assertEqual(live["phase_label"], "Risultato pronto")
        self.assertEqual(live["proactive"]["deliverable"]["summary"], "Riepilogo completato senza errori.")

    def test_todo_manager_update_cli_and_remote_queue_roundtrip(self) -> None:
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        created = provider.add(
            title="Scrivi a Eva",
            notes="Ciao Eva, saltiamo questa settimana?",
            trigger_at="2026-12-10T09:00:00",
            action_mode="remind_only",
        )["item"]
        tid = created["id"]

        rc = todo_manager.main([
            "--user-root", str(self.user_root),
            "--provider", "local_json",
            "update", tid,
            "--action-mode", "agent_task",
            "--action-prompt", "Prepara messaggio WhatsApp per Eva Moschion",
            "--json",
        ])
        self.assertEqual(rc, 0)
        items_after = provider.list_items(status_filter="open")
        self.assertEqual(len(items_after), 1)
        self.assertEqual(items_after[0]["id"], tid)
        self.assertEqual(items_after[0]["action_mode"], "agent_task")
        self.assertIn("Eva Moschion", items_after[0]["action_prompt"])

        # Roundtrip coda remota action="update"
        updated_item = dict(items_after[0])
        updated_item["title"] = "Scrivi a Eva (aggiornato)"
        todo_manager.enqueue_remote_todo_event(
            self.user_root,
            action="update",
            item=updated_item,
            git_commit=False,
            push=False,
        )
        c_res = todo_manager.consume_remote_queue(
            user_root=self.user_root,
            sync_keep=False,
            git_commit=False,
            push=False,
        )
        self.assertTrue(c_res["ok"])
        self.assertEqual(c_res["done_updated"], 1)
        items_final = provider.list_items(status_filter="open")
        self.assertEqual(len(items_final), 1)
        self.assertEqual(items_final[0]["title"], "Scrivi a Eva (aggiornato)")

    def test_toast_snooze_settings_buttons_xml_and_handoff(self) -> None:
        import time
        from unittest import mock

        # 1. Configurazione toast_snooze_minutes + preservazione al cambio preset
        cfg0 = rule_engine.load_watcher_rules(self.rules_path)
        self.assertEqual(cfg0["proactive"]["toast_snooze_minutes"], 10)
        upd = rule_engine.update_watcher_settings(self.rules_path, {"proactive": {"toast_snooze_minutes": 15}})
        self.assertTrue(upd["ok"])
        self.assertEqual(upd["proactive"]["toast_snooze_minutes"], 15)
        upd_preset = rule_engine.update_watcher_settings(self.rules_path, {"proactive": {"preset": "essential"}})
        self.assertEqual(upd_preset["proactive"]["toast_snooze_minutes"], 15)

        # 2. Pulsanti toast (3 pulsanti: Apri + Postponi + Letto) & XML escaping valido
        btns = bw._build_event_toast_buttons("Apri avviso", "http://127.0.0.1:4567/?event=42", 42, rules_cfg=upd_preset)
        self.assertIsNotNone(btns)
        self.assertEqual(len(btns), 3)
        self.assertEqual(btns[1]["label"], "Postponi (15 min)")
        self.assertEqual(btns[1]["url"], "backoffice-toast://snooze?event=42&minutes=15")
        self.assertEqual(btns[2]["label"], "Letto")
        self.assertEqual(btns[2]["url"], "backoffice-toast://ack?event=42")
        xml_str = bw.win_notify.build_toast_xml(
            title="Promemoria: Test",
            body="Corpo",
            launch_url="http://127.0.0.1:4567/?event=42",
            buttons=btns,
        )
        self.assertIn("Postponi (15 min)", xml_str)
        self.assertIn("backoffice-toast://snooze?event=42&amp;minutes=15", xml_str)
        self.assertIn("Letto", xml_str)
        self.assertIn("backoffice-toast://ack?event=42", xml_str)

        # 3. Snooze preserva badge unread_count e ripresenta su PC o su Telegram in base a presence_paused
        ev_id, _ = self.store.record_event(
            source="scheduled_task",
            account="local",
            external_id="sched:snooze_test:1",
            title="Promemoria: Test Snooze",
            action="notify_only",
            rule_id="scheduled_task_remind",
            status="unread",
            payload={"signal": {"body_snippet": "Ricordati di fare test"}},
        )
        self.assertEqual(self.store.unread_count(), 1)

        # CLI handle-toast-uri (--no-http)
        rc = bw.main([
            "--user-root", str(self.user_root),
            "handle-toast-uri",
            f"backoffice-toast://snooze?event={ev_id}&minutes=12",
            "--state-db", str(self.store.db_path),
            "--no-http",
            "--json",
        ])
        self.assertEqual(rc, 0)
        # Durante lo snooze il badge unread_count deve essere 0 (include_snoozed=True resta 1)!
        self.assertEqual(self.store.unread_count(), 0)
        self.assertEqual(self.store.unread_count(include_snoozed=True), 1)
        self.assertEqual(len(self.store.pending_snoozed_toasts()), 1)

        # 3a. Scadenza con ponte su PC (presence_paused=False) -> ri-invia Windows Toast con 2 pulsanti
        future_ep = time.time() + 3600
        with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}) as m_win:
            p_res = bw._process_due_snoozed_toasts(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=upd_preset,
                logger=bw.logging.getLogger("test"),
                dry_run=False,
                presence_paused=False,
                remote_telegram=False,
                now_epoch=future_ep,
            )
        self.assertEqual(p_res["fired_windows"], 1)
        self.assertEqual(p_res["fired_telegram"], 0)
        self.assertEqual(m_win.call_count, 1)
        self.assertEqual(self.store.unread_count(), 1)

        # 3b. Nuovo snooze -> scadenza con ponte su Telegram (presence_paused=True) -> invia su Telegram, NO Windows Toast
        bw._snooze_event_toast(self.user_root, self.store, ev_id, minutes=10, sync_kv=False)
        self.assertEqual(self.store.unread_count(), 0)
        tg_sent = []
        with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}) as m_win2:
            p_res2 = bw._process_due_snoozed_toasts(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=upd_preset,
                logger=bw.logging.getLogger("test"),
                dry_run=False,
                presence_paused=True,
                remote_telegram=False,
                send_tg_fn=lambda item, mins: tg_sent.append((item["title"], mins)),
                now_epoch=future_ep,
            )
        self.assertEqual(p_res2["fired_telegram"], 1)
        self.assertEqual(p_res2["fired_windows"], 0)
        self.assertEqual(m_win2.call_count, 0)
        self.assertEqual(len(tg_sent), 1)
        self.assertEqual(self.store.unread_count(), 1)

        # 3b-bis. Verifica HTTP /api/toast-snooze -> on_badge_changed(0), /api/state con ev.snoozed e ripristino a scadenza
        badge_calls: list[int] = []
        ui_snz = NotificationsUIServer(
            store=self.store,
            rules_path=self.rules_path,
            user_root=self.user_root,
            dry_run=True,
            port=0,
            on_badge_changed=lambda cnt=None: badge_calls.append(int(cnt)),
            on_snooze_toast=lambda e_id, mins=None: bw._snooze_event_toast(
                self.user_root, self.store, e_id, minutes=mins, sync_kv=False
            ),
        )
        ui_base = ui_snz.start().rstrip("/")
        try:
            snz_http = _http_json(
                f"{ui_base}/api/toast-snooze",
                method="POST",
                body={"event_id": ev_id, "minutes": 10},
            )
            self.assertTrue(snz_http["ok"])
            self.assertEqual(snz_http["unread_count"], 0)
            self.assertIn(0, badge_calls)

            st_during = _http_json(f"{ui_base}/api/state")
            self.assertEqual(st_during["unread_count"], 0)
            ev_during = next(e for e in st_during["events"] if int(e["id"]) == ev_id)
            self.assertIn("snoozed", ev_during)
            self.assertEqual(ev_during["snoozed"]["minutes"], 10)
            self.assertTrue(ev_during["snoozed"]["due_at"])

            with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}):
                bw._process_due_snoozed_toasts(
                    user_root=self.user_root,
                    store=self.store,
                    rules_cfg=upd_preset,
                    logger=bw.logging.getLogger("test"),
                    dry_run=False,
                    presence_paused=False,
                    remote_telegram=False,
                    now_epoch=future_ep,
                )

            st_after = _http_json(f"{ui_base}/api/state")
            self.assertEqual(st_after["unread_count"], 1)
            ev_after = next(e for e in st_after["events"] if int(e["id"]) == ev_id)
            self.assertNotIn("snoozed", ev_after)
        finally:
            ui_snz.stop()

        # 3c. Pulsante "Letto" (handle-toast-uri ack) segna letto, azzera badge e cancella eventuali snooze pendenti
        bw._snooze_event_toast(self.user_root, self.store, ev_id, minutes=10, sync_kv=False)
        self.assertEqual(len(self.store.pending_snoozed_toasts()), 1)
        rc_ack = bw.main([
            "--user-root", str(self.user_root),
            "handle-toast-uri",
            f"backoffice-toast://ack?event={ev_id}",
            "--state-db", str(self.store.db_path),
            "--no-http",
            "--json",
        ])
        self.assertEqual(rc_ack, 0)
        ev_after_ack = self.store.get_event(ev_id)
        self.assertIsNotNone(ev_after_ack)
        self.assertEqual(ev_after_ack["status"], "read")
        self.assertEqual(self.store.unread_count(), 0)
        self.assertEqual(len(self.store.pending_snoozed_toasts()), 0)

        # 4. Prompt Telegram proattivo è asciutto e NON propone più di posticipare / gestire qui
        ev_row = self.store.get_event(ev_id)
        tg_ev = bw._build_proactive_telegram_event(ev_row, user_root=self.user_root)
        self.assertIn("non proporre", tg_ev["prompt"].lower())
        self.assertNotIn("15 minuti", tg_ev["prompt"])

    # 13. Invio diretto 0-token remind_only + handover + fallback, fix step_sec, mute/unmute cross-host, quiet_hours remoto e setup-project
    def test_direct_telegram_remind_only_step_sec_mute_and_setup_project(self) -> None:
        from unittest import mock

        # A. Fix step_sec in --remote-telegram
        self.assertEqual(bw._compute_loop_step_seconds(False, False, True, 300), 15)
        self.assertEqual(bw._compute_loop_step_seconds(False, True, False, 300), 3)
        self.assertEqual(bw._compute_loop_step_seconds(False, False, False, 300), 300)

        # B. Invio diretto 0-token per remind_only su remote_telegram=True + scrittura session_handover.json
        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        provider.add(
            title="Ghiaccio ginocchio (sessione 1 di 5)",
            notes="20 minuti, sempre protetto da un panno.",
            trigger_at="2026-12-11T10:30:00",
            action_mode="remind_only",
        )
        bridge_dir = self.user_root.parent / "tg_bridge_state"
        bridge_dir.mkdir(parents=True, exist_ok=True)
        sent_calls: list[dict] = []

        def _fake_api(token, method, payload, timeout=10):
            sent_calls.append({"token": token, "method": method, "payload": payload})
            return {"ok": True, "result": {"message_id": 101}}

        import telegram_bridge as tb  # type: ignore

        rules_cfg = bw.load_watcher_rules(self.rules_path)
        now_dt = datetime.datetime(2026, 12, 11, 10, 31, 0)
        with (
            mock.patch.object(bw, "_resolve_manager_chat_ids", return_value=["123456"]),
            mock.patch.object(tb, "resolve_bot_token", autospec=True, return_value="fake-token") as m_tok,
            mock.patch.object(tb, "telegram_api_call", side_effect=_fake_api),
            mock.patch.object(bw, "_mark_remote_fired_scheduled_id", return_value=True),
            mock.patch.object(bw, "get_mute_state", return_value={"muted": False}),
        ):
            res = bw.poll_proactive_once(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=rules_cfg,
                dry_run=False,
                no_notify=True,
                remote_telegram=True,
                bridge_state_dir=bridge_dir,
                run_scheduled=True,
                run_calendar=False,
                run_digest=False,
                now_dt=now_dt,
            )
            snz_res = bw._send_snoozed_notification_via_telegram(
                {"title": "Snooze test", "body": "Dettaglio"},
                user_root=self.user_root,
            )
            self.assertTrue(snz_res["ok"])
            self.assertGreaterEqual(m_tok.call_count, 2)
            for c in m_tok.call_args_list:
                self.assertEqual(c.kwargs.get("bot_role"), "manager")
        self.assertEqual(len(sent_calls), 2)
        sent_txt = sent_calls[0]["payload"]["text"]
        self.assertIn("Promemoria delle 10:30", sent_txt)
        self.assertIn("Ghiaccio ginocchio", sent_txt)
        self.assertNotIn("posticip", sent_txt.lower())
        self.assertNotIn("gestirlo subito qui", sent_txt.lower())
        self.assertTrue(any(w.get("sent_telegram_direct") for w in res["wakeups"]))
        # Zero file in events_pending/ (0-token direct send)
        data_dir = tb.get_data_dir(bridge_dir)
        pending_dir = data_dir / "events_pending"
        self.assertEqual(list(pending_dir.glob("*.json")) if pending_dir.exists() else [], [])
        # Registrato in session_handover.json
        handover = tb.load_session_handover(data_dir)
        self.assertTrue(any("Ghiaccio ginocchio" in m.get("text", "") for m in handover.get("messages", [])))

        # B2. Fallback su events_pending/ se l'invio diretto fallisce
        provider.add(
            title="Fallback test",
            trigger_at="2026-12-11T10:35:00",
            action_mode="remind_only",
        )
        with (
            mock.patch.object(bw, "_resolve_manager_chat_ids", return_value=[]),
            mock.patch.object(bw, "_mark_remote_fired_scheduled_id", return_value=True),
            mock.patch.object(bw, "get_mute_state", return_value={"muted": False}),
        ):
            res_fb = bw.poll_proactive_once(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=rules_cfg,
                dry_run=False,
                no_notify=True,
                remote_telegram=True,
                bridge_state_dir=bridge_dir,
                run_scheduled=True,
                run_calendar=False,
                run_digest=False,
                now_dt=datetime.datetime(2026, 12, 11, 10, 36, 0),
            )
        self.assertTrue(any(w.get("queued_telegram") for w in res_fb["wakeups"]))
        self.assertTrue(len(list((data_dir / "events_pending").glob("*.json"))) >= 1)

        # C. Mute / Unmute cross-host (locale + KV mockato) e soppressione push (solo Centro Notifiche)
        ref_now = datetime.datetime(2026, 12, 11, 11, 0, 0)
        dt_aft = bw._parse_mute_until("afternoon", None, rules_cfg, now_dt=ref_now)
        self.assertEqual((dt_aft.hour, dt_aft.minute), (14, 30))
        dt_rel = bw._parse_mute_until("+2h", None, rules_cfg, now_dt=ref_now)
        self.assertEqual((dt_rel.hour, dt_rel.minute), (13, 0))
        dt_min = bw._parse_mute_until(None, 90, rules_cfg, now_dt=ref_now)
        self.assertEqual((dt_min.hour, dt_min.minute), (12, 30))

        kv_store: dict[str, dict] = {}
        import email_tool as et  # type: ignore

        def _fake_kv_put(key, value, ttl_sec=3600, timeout=4):
            kv_store[key] = value
            return {"ok": True}

        def _fake_kv_get(key, timeout=4):
            return {"ok": True, "value": kv_store.get(key)}

        future_dt = datetime.datetime.now() + datetime.timedelta(hours=2)
        with (
            mock.patch.object(et, "bridge_kv_put", side_effect=_fake_kv_put),
            mock.patch.object(et, "bridge_kv_get", side_effect=_fake_kv_get),
        ):
            m_res = bw.set_mute_state(self.user_root, until_dt=future_dt, reason="Riposo", sync_kv=True)
            self.assertTrue(m_res["ok"] and m_res["kv_synced"])
            st_muted = bw.get_mute_state(self.user_root, check_kv=True, cache_ttl_sec=0.0)
            self.assertTrue(st_muted["muted"])

            # Con mute attivo: promemoria registrato in DB (status='unread', wakeup_status='muted'), 0 push Telegram/Windows
            provider.add(
                title="Promemoria durante pausa",
                trigger_at="2026-12-11T11:30:00",
                action_mode="remind_only",
            )
            sent_muted: list = []
            with (
                mock.patch.object(tb, "telegram_api_call", side_effect=lambda *a, **k: sent_muted.append(a) or {"ok": True}),
                mock.patch.object(bw.win_notify, "send_windows_toast", side_effect=lambda *a, **k: sent_muted.append(a) or {"ok": True}),
                mock.patch.object(bw, "_mark_remote_fired_scheduled_id", return_value=True),
            ):
                res_m = bw.poll_proactive_once(
                    user_root=self.user_root,
                    store=self.store,
                    rules_cfg=rules_cfg,
                    dry_run=False,
                    no_notify=False,
                    remote_telegram=True,
                    bridge_state_dir=bridge_dir,
                    run_scheduled=True,
                    run_calendar=False,
                    run_digest=False,
                    now_dt=datetime.datetime(2026, 12, 11, 11, 31, 0),
                )
            self.assertEqual(sent_muted, [])
            self.assertEqual(res_m["wakeups"], [])
            ev_muted = self.store.get_event(res_m["results"][0]["event_id"])
            self.assertEqual(ev_muted["status"], "unread")
            self.assertEqual(ev_muted["wakeup_status"], "muted")

            # Unmute propaga su KV e disattiva il silenziamento
            u_res = bw.clear_mute_state(self.user_root, sync_kv=True)
            self.assertTrue(u_res["ok"] and u_res["kv_synced"])
            st_unmuted = bw.get_mute_state(self.user_root, check_kv=True, cache_ttl_sec=0.0)
            self.assertFalse(st_unmuted["muted"])

        # D. inspect_watcher_project & ensure_watcher_project_config su projects_dir temporaneo
        pdir = self.user_root.parent / "ag_projects"
        pdir.mkdir(parents=True, exist_ok=True)
        fake_eng = self.user_root.parent / "fake_engine"
        fake_usr = self.user_root.parent / "fake_user"
        (fake_eng / ".git").mkdir(parents=True, exist_ok=True)
        (fake_usr / ".git").mkdir(parents=True, exist_ok=True)
        proj_json = pdir / "test-watcher-proj.json"
        proj_json.write_text(
            json.dumps(
                {
                    "id": "test-watcher-proj",
                    "name": "backoffice-suite/backoffice_watcher",
                    "sidecar": {"sidecarId": "backoffice-suite/backoffice_watcher"},
                    "projectResources": {"resources": []},
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        import wakeup_adapter as wa  # type: ignore

        insp1 = wa.inspect_watcher_project(user_root=fake_usr, engine_root=fake_eng, projects_dir=pdir)
        self.assertFalse(insp1["ok"])
        self.assertFalse(insp1["name_ok"])
        self.assertEqual(len(insp1["missing_folders"]), 2)

        fix1 = wa.ensure_watcher_project_config(user_root=fake_usr, engine_root=fake_eng, projects_dir=pdir, dry_run=False)
        self.assertTrue(fix1["ok"] and fix1["changed"])
        self.assertTrue(fix1["after"]["ok"])
        self.assertTrue(proj_json.with_suffix(".json.bak").is_file())
        saved_proj = json.loads(proj_json.read_text(encoding="utf-8"))
        self.assertEqual(saved_proj["name"], wa.WATCHER_PROJECT_DISPLAY_NAME)
        self.assertTrue(all("gitFolder" in r for r in saved_proj["projectResources"]["resources"]))

        # Idempotente al secondo passaggio
        fix2 = wa.ensure_watcher_project_config(user_root=fake_usr, engine_root=fake_eng, projects_dir=pdir, dry_run=False)
        self.assertTrue(fix2["ok"] and not fix2["changed"])

    def test_auto_optimizer_no_premature_delete_on_log_mtime(self):
        """Writing OTTIMIZZAZIONI_APPLICATE.md must NOT trigger premature completion/delete before push/publish."""
        import threading as _th
        import time as _tm
        from unittest import mock

        fake_engine = self.user_root.parent / "fake_engine_race"
        log_file = fake_engine / "Manutentore" / "OTTIMIZZAZIONI_APPLICATE.md"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text("# Diario\n", encoding="utf-8")

        ev_id, _ = self.store.record_event(
            source="auto_optimizer",
            account="maintainer",
            external_id="sys004_blocked:race_test_prop",
            title="Ottimizzazione: approvazione richiesta (PROP-99)",
            action="notify_only",
            rule_id="sys004_blocked",
            status="unread",
            wakeup_status="completed",
            payload={
                "source": "auto_optimizer",
                "bundle_id": "OPT-RACE-001",
                "proposal_id": "PROP-99",
                "summary": "Test race condition",
            },
        )

        deleted_cids: list[str] = []
        stop_ev = _th.Event()
        prompts_seen: list[str] = []

        def _fake_create_conv(prompt, title, model, tags=None, timeout=20):
            prompts_seen.append(prompt)
            return {"ok": True, "conversation_id": "cid-race-approve-1"}

        def _fake_sched_delete(**kwargs):
            deleted_cids.append(str(kwargs.get("target_cid") or ""))

        opt_mod = bw._load_optimizer_engine_module(bw.ENGINE_ROOT)
        with (
            mock.patch.object(bw.wakeup_adapter, "has_agentapi_runtime", return_value=True),
            mock.patch.object(bw.wakeup_adapter, "create_antigravity_conversation", side_effect=_fake_create_conv),
            mock.patch.object(bw, "_schedule_silent_conversation_delete", side_effect=_fake_sched_delete),
            mock.patch.object(bw, "_load_optimizer_engine_module", return_value=opt_mod),
            mock.patch.object(
                opt_mod,
                "detect_environment_role",
                return_value={"role": "maintainer", "can_auto_publish": True, "branch": "main", "clean_tracked_tree": True},
            ),
        ):
            res = bw.handle_optimizer_decision(
                user_root=self.user_root,
                store=self.store,
                data={"event_id": ev_id, "decision": "approve"},
                stop_ev=stop_ev,
                engine_root_override=fake_engine,
            )
            self.assertTrue(res["ok"], res)
            # Wait briefly for background thread to enter polling loop
            _tm.sleep(0.25)
            # Touch OTTIMIZZAZIONI_APPLICATE.md (simulating log-run BEFORE git commit/push/publish)
            log_file.write_text("# Diario\n## 2026-12-18 — PROP-99\n", encoding="utf-8")
            _tm.sleep(0.35)
            # Must STILL be running and NOT deleted!
            ev_mid = self.store.get_event(ev_id)
            self.assertEqual(ev_mid["payload"]["opt_decision"]["status"], "running")
            self.assertEqual(deleted_cids, [])

            # Now simulate final record-decision-result after push/publish
            self.store.update_event_payload(
                ev_id,
                {
                    "opt_decision": {
                        **ev_mid["payload"]["opt_decision"],
                        "status": "approved",
                        "commit_sha": "abc1234",
                        "published": True,
                    }
                },
            )
            stop_ev.set()
            _tm.sleep(0.2)

        # Verify prompt ordering: record-decision-result strictly AFTER git push & publish
        self.assertEqual(len(prompts_seen), 1)
        p_txt = prompts_seen[0]
        self.assertGreater(p_txt.rfind("record-decision-result"), p_txt.find("git push origin main"))
        self.assertGreater(p_txt.rfind("record-decision-result"), p_txt.find("engine_auto_update.py publish"))

        # Also verify scheduled Maintainer prompt puts mark-analyzed strictly AFTER git push & publish
        sched_prompts: list[str] = []
        state_calls = {"n": 0}

        def _fake_load_state(*_a, **_k):
            state_calls["n"] += 1
            if state_calls["n"] == 1:
                return {"last_run_at": "2026-12-15T00:00:00Z"}
            # Touch log_file on 2nd poll — must NOT complete until last_run_at changes on 3rd poll
            if state_calls["n"] == 2:
                log_file.write_text("# Diario\n## scheduled\n", encoding="utf-8")
                return {"last_run_at": "2026-12-15T00:00:00Z"}
            return {"last_run_at": "2026-12-18T00:15:00Z"}

        with (
            mock.patch.object(bw.wakeup_adapter, "has_agentapi_runtime", return_value=True),
            mock.patch.object(
                bw.wakeup_adapter,
                "create_antigravity_conversation",
                side_effect=lambda prompt, **kw: sched_prompts.append(prompt) or {"ok": True, "conversation_id": "cid-race-sched-1"},
            ),
            mock.patch.object(bw.wakeup_adapter, "cleanup_memory_digest_conversations", return_value={"ok": True}),
            mock.patch.object(bw, "_schedule_silent_conversation_delete"),
            mock.patch.object(bw, "_load_optimizer_engine_module", return_value=opt_mod),
            mock.patch.object(
                opt_mod,
                "probe_pending_work",
                return_value={
                    "should_run": True,
                    "environment": {"role": "maintainer", "can_auto_publish": True, "branch": "main", "clean_tracked_tree": True},
                },
            ),
            mock.patch.object(opt_mod, "load_optimizer_state", side_effect=_fake_load_state),
            mock.patch.object(bw.time, "sleep", return_value=None),
        ):
            r_sched = bw.run_auto_optimizer_batch(
                user_root=self.user_root,
                rules_cfg={"auto_optimizer": {"enabled": True, "interval_days": 3}},
                dry_run=False,
                force=True,
                check_inbox=False,
            )
            self.assertTrue(r_sched["ok"], r_sched)
            self.assertGreaterEqual(state_calls["n"], 3)
            self.assertEqual(len(sched_prompts), 1)
            sp_txt = sched_prompts[0]
            self.assertGreater(sp_txt.rfind("mark-analyzed"), sp_txt.find("git push origin main"))
            self.assertGreater(sp_txt.rfind("mark-analyzed"), sp_txt.find("engine_auto_update.py publish"))

    def test_deferred_toasts_cancelled_on_read_dismiss_and_filtered_on_flush(self) -> None:
        from unittest import mock

        logger = logging.getLogger("test_deferred_toasts_fix")

        def _mk_event(ext_id: str, title: str, action: str = "notify_only") -> int:
            eid, _ = self.store.record_event(
                source="mailing_list_digest",
                account="local",
                external_id=ext_id,
                title=title,
                action=action,
                rule_id="proactive_mailing_list_digest",
            )
            return eid

        # 1. mark_read cancella deferred_toast e _flush_deferred_toasts non invia nulla
        ev_read = _mk_event("def:read", "Newsletter letta")
        self.store.enqueue_deferred_toast(event_id=ev_read, title="Newsletter letta", body="body")
        self.assertEqual(len(self.store.pending_deferred_toasts()), 1)
        self.assertTrue(self.store.mark_read(ev_read))
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)
        with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            flushed = bw._flush_deferred_toasts(self.store, logger, "http://127.0.0.1:1234/")
        self.assertEqual(flushed, 0)
        m_toast.assert_not_called()

        # 2. dismiss_event, dismiss_event_ai, merge_related_events e mark_all_read puliscono deferred_toasts
        ev_dis = _mk_event("def:dis", "Da scartare")
        self.store.enqueue_deferred_toast(event_id=ev_dis, title="Da scartare")
        self.assertTrue(self.store.dismiss_event(ev_dis))
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)

        ev_ai = _mk_event("def:ai", "Falso positivo AI")
        self.store.enqueue_deferred_toast(event_id=ev_ai, title="Falso positivo AI")
        self.assertTrue(self.store.dismiss_event_ai(ev_ai, kind="false_positive", reason="test"))
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)

        ev_prim = _mk_event("def:prim", "Principale")
        ev_sec = _mk_event("def:sec", "Secondario")
        self.store.enqueue_deferred_toast(event_id=ev_sec, title="Secondario")
        self.assertEqual(self.store.merge_related_events(ev_prim, [ev_sec]), [ev_sec])
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)

        ev_all1 = _mk_event("def:all1", "All 1")
        ev_all2 = _mk_event("def:all2", "All 2")
        self.store.enqueue_deferred_toast(event_id=ev_all1, title="All 1")
        self.store.enqueue_deferred_toast(event_id=ev_all2, title="All 2")
        self.assertEqual(self.store.mark_all_read(), 3)  # ev_prim, ev_all1, ev_all2
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)

        # 3. Difesa in profondità: righe flushed=0 per eventi già read/discard/inesistenti vengono saltate
        ev_stale_read = _mk_event("def:stale_read", "Già letto legacy")
        ev_stale_disc = _mk_event("def:stale_disc", "Già scartato legacy")
        ev_active = _mk_event("def:active", "Unico attivo")
        self.store.enqueue_deferred_toast(event_id=ev_stale_read, title="Già letto legacy")
        self.store.enqueue_deferred_toast(event_id=ev_stale_disc, title="Già scartato legacy")
        self.store.enqueue_deferred_toast(event_id=999999, title="Evento inesistente")
        self.store.enqueue_deferred_toast(event_id=ev_active, title="Unico attivo", body="Dettaglio attivo")
        self.store.enqueue_deferred_toast(event_id=ev_active, title="Unico attivo aggiornato", body="Dettaglio nuovo")
        # Simula update diretto legacy senza pulizia della coda
        conn = sqlite3.connect(str(self.state_db))
        try:
            conn.execute("UPDATE events SET status = 'read' WHERE id = ?", (ev_stale_read,))
            conn.execute("UPDATE events SET action = 'discard' WHERE id = ?", (ev_stale_disc,))
            conn.commit()
        finally:
            conn.close()
        with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            flushed = bw._flush_deferred_toasts(self.store, logger, "http://127.0.0.1:1234/")
        self.assertEqual(flushed, 1)
        m_toast.assert_called_once()
        self.assertEqual(m_toast.call_args.kwargs["title"], "Unico attivo aggiornato")
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)

        # 4. Se tutte le righe residue sono stale, nessun Toast viene inviato
        ev_only_stale = _mk_event("def:only_stale", "Solo stale")
        self.store.enqueue_deferred_toast(event_id=ev_only_stale, title="Solo stale")
        conn = sqlite3.connect(str(self.state_db))
        try:
            conn.execute("UPDATE events SET status = 'read' WHERE id = ?", (ev_only_stale,))
            conn.commit()
        finally:
            conn.close()
        with mock.patch.object(bw.win_notify, "send_windows_toast", return_value={"ok": True}) as m_toast:
            flushed = bw._flush_deferred_toasts(self.store, logger, "http://127.0.0.1:1234/")
        self.assertEqual(flushed, 0)
        m_toast.assert_not_called()
        self.assertEqual(len(self.store.pending_deferred_toasts()), 0)

    def test_remote_remind_only_network_error_defers_without_fallback_or_fired_kv_and_retries_when_online(self) -> None:
        import socket
        import urllib.error
        from unittest import mock

        import telegram_bridge as tb  # type: ignore

        provider = todo_manager.get_provider(provider_override="local_json", user_root=self.user_root)
        provider.add(
            title="Sentire Gabriella test offline",
            trigger_at="2026-12-22T09:45:00",
            action_mode="remind_only",
        )
        bridge_dir = self.user_root.parent / "tg_bridge_offline_test"
        bridge_dir.mkdir(parents=True, exist_ok=True)
        data_dir = tb.get_data_dir(bridge_dir)
        pending_dir = data_dir / "events_pending"
        rules_cfg = bw.load_watcher_rules(self.rules_path)
        dns_exc = urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))

        # Phase 1: DNS offline -> deferred_telegram_offline, zero events_pending/, zero _mark_remote_fired_scheduled_id
        with (
            mock.patch.object(bw, "_resolve_manager_chat_ids", return_value=["743500749"]),
            mock.patch.object(tb, "resolve_bot_token", return_value="fake-token"),
            mock.patch.object(tb, "telegram_api_call", side_effect=dns_exc),
            mock.patch.object(bw, "_mark_remote_fired_scheduled_id") as m_fired,
            mock.patch.object(bw, "get_mute_state", return_value={"muted": False}),
            mock.patch.object(bw, "_load_remote_fired_scheduled_ids", return_value={}),
        ):
            res_off = bw.poll_proactive_once(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=rules_cfg,
                dry_run=False,
                no_notify=True,
                remote_telegram=True,
                bridge_state_dir=bridge_dir,
                run_scheduled=True,
                run_calendar=False,
                run_digest=False,
                now_dt=datetime.datetime(2026, 12, 22, 9, 46, 0),
            )

        self.assertTrue(any(w.get("deferred_telegram_offline") for w in res_off["wakeups"]))
        self.assertEqual(list(pending_dir.glob("*.json")) if pending_dir.exists() else [], [])
        m_fired.assert_not_called()
        ev_id = res_off["results"][0]["event_id"]
        self.assertEqual(self.store.get_event(ev_id)["wakeup_status"], "deferred_telegram_offline")

        # Phase 2: Network returns -> deferred event retried directly and marked fired
        with (
            mock.patch.object(bw, "_resolve_manager_chat_ids", return_value=["743500749"]),
            mock.patch.object(tb, "resolve_bot_token", return_value="fake-token"),
            mock.patch.object(tb, "telegram_api_call", return_value={"ok": True, "result": {"message_id": 202}}) as m_api,
            mock.patch.object(bw, "_mark_remote_fired_scheduled_id", return_value=True) as m_fired_ok,
            mock.patch.object(bw, "get_mute_state", return_value={"muted": False}),
            mock.patch.object(bw, "_load_remote_fired_scheduled_ids", return_value={}),
            mock.patch.object(bw.threading, "Thread", side_effect=lambda target, args=(), daemon=True: mock.Mock(start=lambda: target(*args))),
        ):
            bw.poll_proactive_once(
                user_root=self.user_root,
                store=self.store,
                rules_cfg=rules_cfg,
                dry_run=False,
                no_notify=True,
                remote_telegram=True,
                bridge_state_dir=bridge_dir,
                run_scheduled=True,
                run_calendar=False,
                run_digest=False,
                now_dt=datetime.datetime(2026, 12, 22, 9, 50, 0),
            )

        self.assertEqual(m_api.call_count, 1)
        self.assertEqual(self.store.get_event(ev_id)["wakeup_status"], "sent_telegram_direct")
        m_fired_ok.assert_called_once()

    def test_proactive_builders_set_listener_action_and_enqueue_writes_asset_payload(self) -> None:
        import telegram_bridge as tb  # type: ignore

        ev_id, _ = self.store.record_event(
            source="email",
            account="netsons_andrea",
            external_id="email:listener_action:1",
            title="Test Email Proattiva",
            action="notify_only",
            rule_id="custom_test",
            sender="sender@example.com",
            payload={"signal": {"sender_name": "Mario", "subject": "Test", "body_snippet": "Ciao"}},
        )
        ev_row = self.store.get_event(ev_id)
        tg_sched = bw._build_proactive_telegram_event(ev_row, user_root=self.user_root)
        tg_email = bw._build_proactive_email_event(ev_row, user_root=self.user_root)
        self.assertEqual(tg_sched["listener_action"], "forward_verbatim_to_parent_only")
        self.assertEqual(tg_email["listener_action"], "forward_verbatim_to_parent_only")

        bridge_dir = self.user_root.parent / "tg_bridge_asset_test"
        bridge_dir.mkdir(parents=True, exist_ok=True)
        q_res = bw._enqueue_telegram_bridge_event(dict(tg_email), bridge_state_dir=bridge_dir)
        self.assertTrue(q_res["ok"])
        self.assertIn("payload_path", q_res)
        p_path = Path(q_res["payload_path"])
        self.assertTrue(p_path.is_file())
        self.assertIn("assets", p_path.parts)
        saved = json.loads(p_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["event_id"], q_res["event_id"])
        self.assertEqual(saved["listener_action"], "forward_verbatim_to_parent_only")


if __name__ == "__main__":
    unittest.main()
