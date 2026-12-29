#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/sensors/scheduled_task_sensor.py
----------------------------------------------
Sensore deterministico (0 token LLM) per promemoria e task pianificati
salvati nel backlog ToDo (e opzionalmente sincronizzati da Telegram remoto).
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None  # type: ignore[assignment]

try:
    from sensors.base import BaseSensor, RawSignal
except ImportError:
    from .base import BaseSensor, RawSignal

_TOOLS_DIR = Path(__file__).resolve().parents[2]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

DEFAULT_PROACTIVE_TZ = "Europe/Rome"


def _last_sunday_of_month(year: int, month: int) -> int:
    if month == 12:
        next_month = datetime.datetime(year + 1, 1, 1, tzinfo=datetime.timezone.utc)
    else:
        next_month = datetime.datetime(year, month + 1, 1, tzinfo=datetime.timezone.utc)
    last_day = next_month - datetime.timedelta(days=1)
    offset_to_sunday = (last_day.weekday() + 1) % 7
    return last_day.day - offset_to_sunday


class _EuropeRomeFallbackTZ(datetime.tzinfo):
    """Pure-stdlib EU CET/CEST timezone (last Sunday Mar 01:00 UTC -> Oct 01:00 UTC)."""

    def _is_dst_local(self, dt: Optional[datetime.datetime]) -> bool:
        if dt is None:
            return False
        naive = dt.replace(tzinfo=None)
        year = naive.year
        dst_start = datetime.datetime(year, 3, _last_sunday_of_month(year, 3), 2, 0)
        dst_end_hour = 3 if getattr(dt, "fold", 0) == 0 else 2
        dst_end = datetime.datetime(year, 10, _last_sunday_of_month(year, 10), dst_end_hour, 0)
        return dst_start <= naive < dst_end

    def utcoffset(self, dt: Optional[datetime.datetime]) -> datetime.timedelta:
        return datetime.timedelta(hours=2 if self._is_dst_local(dt) else 1)

    def dst(self, dt: Optional[datetime.datetime]) -> datetime.timedelta:
        return datetime.timedelta(hours=1 if self._is_dst_local(dt) else 0)

    def tzname(self, dt: Optional[datetime.datetime]) -> str:
        return "CEST" if self._is_dst_local(dt) else "CET"

    def fromutc(self, dt: datetime.datetime) -> datetime.datetime:
        if not isinstance(dt, datetime.datetime):
            raise TypeError("fromutc() requires a datetime argument")
        if dt.tzinfo is not self:
            raise ValueError("dt.tzinfo is not self")
        naive_utc = dt.replace(tzinfo=None)
        year = naive_utc.year
        dst_start_utc = datetime.datetime(year, 3, _last_sunday_of_month(year, 3), 1, 0)
        dst_end_utc = datetime.datetime(year, 10, _last_sunday_of_month(year, 10), 1, 0)
        if dst_start_utc <= naive_utc < dst_end_utc:
            return (naive_utc + datetime.timedelta(hours=2)).replace(tzinfo=self, fold=0)
        fold = 1 if (dst_end_utc <= naive_utc < dst_end_utc + datetime.timedelta(hours=1)) else 0
        return (naive_utc + datetime.timedelta(hours=1)).replace(tzinfo=self, fold=fold)


def _resolve_proactive_tz(tz_name: Optional[str] = None) -> datetime.tzinfo:
    name = str(tz_name or DEFAULT_PROACTIVE_TZ).strip() or DEFAULT_PROACTIVE_TZ
    if name.upper() == "UTC":
        return datetime.timezone.utc
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    if name.lower() in ("europe/rome", "cet", "cest", "rome", "italy"):
        return _EuropeRomeFallbackTZ()
    return datetime.timezone.utc


def _resolve_proactive_now(
    tz_name: Optional[str] = None,
    utc_now: Optional[datetime.datetime] = None,
) -> datetime.datetime:
    """Restituisce l'ora locale naive nel fuso configurato (default Europe/Rome)."""
    tz = _resolve_proactive_tz(tz_name)
    if utc_now is None:
        ref_utc = datetime.datetime.now(datetime.timezone.utc)
    elif utc_now.tzinfo is None:
        ref_utc = utc_now.replace(tzinfo=datetime.timezone.utc)
    else:
        ref_utc = utc_now.astimezone(datetime.timezone.utc)
    return ref_utc.astimezone(tz).replace(tzinfo=None)


def _parse_iso_dt(raw: Any, ref_tz: Optional[datetime.tzinfo] = None) -> Optional[datetime.datetime]:
    txt = str(raw or "").strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(txt)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.datetime.strptime(txt, fmt)
                break
            except ValueError:
                dt = None  # type: ignore[assignment]
        if dt is None:
            return None
    if dt.tzinfo is not None and ref_tz is None:
        return dt.astimezone().replace(tzinfo=None)
    if dt.tzinfo is None and ref_tz is not None:
        return dt.replace(tzinfo=ref_tz)
    return dt


def _compute_next_trigger(trigger_dt: datetime.datetime, recurrence: Any) -> Optional[datetime.datetime]:
    if not recurrence:
        return None
    rec = str(recurrence).strip().lower()
    if rec in ("daily", "giornaliera", "ogni_giorno"):
        return trigger_dt + datetime.timedelta(days=1)
    if rec in ("weekdays", "feriali", "lun_ven"):
        nxt = trigger_dt + datetime.timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += datetime.timedelta(days=1)
        return nxt
    if rec in ("weekly", "settimanale"):
        return trigger_dt + datetime.timedelta(days=7)
    if rec in ("monthly", "mensile"):
        year = trigger_dt.year + (1 if trigger_dt.month == 12 else 0)
        month = 1 if trigger_dt.month == 12 else trigger_dt.month + 1
        day = min(trigger_dt.day, 28)
        return trigger_dt.replace(year=year, month=month, day=day)
    return None


def _build_agent_task_prompt(item: Dict[str, Any], trigger_iso: str) -> str:
    task_id = str(item.get("id") or "")
    title = str(item.get("title") or "Task pianificato")
    entity = str(item.get("entity") or "")
    conv_id = str(item.get("conv_id") or "")
    files = item.get("files") or []
    files_str = ", ".join(str(f) for f in files if str(f).strip()) or "nessuno"
    raw_action_prompt = str(item.get("action_prompt") or "").strip()
    raw_notes = str(item.get("notes") or "").strip()
    raw_user_request = str(item.get("user_request") or "").strip()
    raw_link = str(item.get("link") or "").strip()
    action_prompt = raw_action_prompt or raw_notes or title
    expected_output = str(item.get("expected_output") or "Riepilogo operativo e bozza/artefatto pronto per revisione umana.").strip()

    lines = [
        "MODALITA UTILIZZATORE — ESECUZIONE DIRETTA IMMEDIATA (DEROGA DI PROGETTO): "
        "sei l'assistente di back-office. Esegui TUTTO direttamente in autonomia senza MAI chiamare invoke_subagent "
        "e senza scrivere messaggi intermedi di presa in carico o delega.",
        f"Esegui il task pianificato (event_id={{event_id}}, task_id={task_id}, trigger_at={trigger_iso}).",
        f"Titolo: {title}",
    ]
    if entity:
        lines.append(f"Entità/Cliente: {entity}")
    if conv_id:
        lines.append(f"Conversazione di origine (conv_id): {conv_id}")
    lines.append(f"File correlati: {files_str}")
    if raw_link:
        lines.append(f"Link correlato: {raw_link}")
    lines.append(f"Istruzione operativa (action_prompt): {action_prompt}")
    if raw_notes and raw_notes != action_prompt and raw_notes not in action_prompt:
        lines.append(f"Note / Testo / Contenuto esatto (notes): {raw_notes}")
    if raw_user_request and raw_user_request != action_prompt and raw_user_request != raw_notes and raw_user_request not in action_prompt:
        lines.append(f"Richiesta originale utente (user_request): {raw_user_request}")
    lines.append(f"Output atteso (expected_output): {expected_output}")
    lines.append(
        "TONO ZERO-TECH OBBLIGATORIO (UTENTE NON TECNICO): scrivi --summary, --detail e ogni testo rivolto all'utente "
        "in italiano naturale, chiaro e da collega d'ufficio. VIETATO qualsiasi gergo tecnico o di sviluppo: "
        "non menzionare MAI INBOX, IMAP, SMTP, OAuth, token, invalid_grant, indirizzi IP, fusi CET/UTC, "
        "date ISO YYYY-MM-DD (usa date italiane come '6 dicembre'), UID, \\Seen, JSON, SQLite, .py, watcher, "
        "subagent, event_id, task_id, Safe Drafts o L0. Se un account o servizio non è accessibile (es. Gmail), "
        "spiegalo in modo semplice (es. 'Non sono riuscito a controllare Gmail perché serve ricollegare l'accesso')."
    )
    lines.append(
        "OUTPUT DIRETTO IN CARD (NO ALLEGATI .md INUTILI): per riepiloghi, reminder o testi brevi, inserisci il risultato "
        "completo e leggibile direttamente in --summary (e usa --detail per eventuale dettaglio esteso in accordion), "
        "senza creare allegati .md superflui. Passa --artifact solo per documenti reali (.docx, .pdf, .xlsx, .eml) "
        "o report molto lunghi."
    )
    lines.append(
        "VINCOLO DI SICUREZZA BOZZE: NON inviare MAI email, PEC, messaggi o eseguire azioni irreversibili "
        "senza conferma umana esplicita. Prepara solo bozze (.eml con X-Unsent: 1) o documenti/riepiloghi pronti."
    )
    lines.append(
        "POLICY ZERO POP-UP (OPZIONE B): durante gli incarichi in background NON portare MAI finestre in primo piano "
        "sul desktop dell'utente (--show vietato in background). Per messaggi WhatsApp usa "
        'python tools/whatsapp_tool.py draft --chat "<contatto>" --text "<testo>" (silenzioso, 0 invii) '
        "e riporta nel --summary il testo pronto + il link https://web.whatsapp.com/send?phone=<numero>&text=<testo_urlenc> "
        "(che il Centro Notifiche aprirà automaticamente nel profilo Chrome dedicato al clic dell'utente)."
    )
    lines.append(
        "REGOLA 14 WEB APP AUTENTICATE: VIETATO usare TypeName: 'browser' o webview_browser per WhatsApp Web, "
        "Telegram Web, Google Keep o qualsiasi portale autenticato; usa sempre i tool dedicati su ChromeBackOffice (:9223)."
    )
    lines.append(
        'Al termine registra il completamento eseguendo: '
        'python tools/watcher/backoffice_watcher.py complete-task --event-id {event_id} '
        '--summary "..." [--detail "..."] [--artifact "PERCORSO_FILE"] [--draft-eml "PERCORSO_EML"] --json'
    )
    lines.append(
        'SILENZIO NOTIFICA (OBBLIGATORIO): appena complete-task risponde "ok": true, NON scrivere alcuna risposta '
        'testuale finale di chiusura (che farebbe suonare una doppia notifica desktop da Antigravity). Chiama subito '
        "schedule(DurationSeconds=259200, Prompt='idle_cleanup') e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): la notifica all'utente "
        'la invia già il Centro Notifiche e questa chat di servizio verrà rimossa automaticamente.'
    )
    return "\n".join(lines)


class ScheduledTaskSensor(BaseSensor):
    sensor_name = "scheduled_task"

    def __init__(
        self,
        user_root: Path,
        store: Any,
        cfg: Optional[Dict[str, Any]] = None,
        *,
        time_slots: Optional[Dict[str, str]] = None,
        catchup_max_hours: int = 48,
        remote_telegram: bool = False,
        dry_run: bool = False,
        now_dt: Optional[datetime.datetime] = None,
        timezone_name: Optional[str] = None,
        remote_fired_ids: Optional[set[str]] = None,
    ) -> None:
        self.user_root = Path(user_root).resolve()
        self.store = store
        self.cfg = dict(cfg or {})
        self.time_slots = dict(time_slots or {"morning": "08:30", "afternoon": "14:30", "evening": "18:30"})
        self.catchup_max_hours = max(1, int(catchup_max_hours or 48))
        self.remote_telegram = bool(remote_telegram)
        self.dry_run = bool(dry_run)
        self._now_override = now_dt
        self.timezone_name = str(timezone_name or self.cfg.get("timezone") or DEFAULT_PROACTIVE_TZ).strip() or DEFAULT_PROACTIVE_TZ
        self.remote_fired_ids: set[str] = set(remote_fired_ids or ())

    def _load_remote_sync_items(self) -> List[Dict[str, Any]]:
        by_id: Dict[str, Dict[str, Any]] = {}
        anon_items: List[Dict[str, Any]] = []
        sync_path = self.user_root / "notifiche" / "scheduled_tasks_sync.json"
        if sync_path.is_file():
            try:
                raw = json.loads(sync_path.read_text(encoding="utf-8"))
                base_list: List[Dict[str, Any]] = []
                if isinstance(raw, list):
                    base_list = [x for x in raw if isinstance(x, dict)]
                elif isinstance(raw, dict) and isinstance(raw.get("items"), list):
                    base_list = [x for x in raw["items"] if isinstance(x, dict)]
                for it in base_list:
                    iid = str(it.get("id") or "").strip()
                    if iid:
                        by_id[iid] = dict(it)
                    else:
                        anon_items.append(dict(it))
            except Exception:
                pass

        qdir = self.user_root / "notifiche" / "todo_queue"
        if qdir.is_dir():
            for qfile in sorted(qdir.glob("*.json"), key=lambda p: p.name):
                try:
                    ev = json.loads(qfile.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(ev, dict):
                    continue
                action = str(ev.get("action") or "add").strip().lower()
                item = ev.get("item")
                if not isinstance(item, dict):
                    continue
                iid = str(item.get("id") or "").strip()
                if not iid:
                    continue
                if action in ("delete", "cancel"):
                    by_id.pop(iid, None)
                elif action in ("done", "complete"):
                    if iid in by_id:
                        by_id[iid]["status"] = "done"
                        by_id[iid]["execution_state"] = "done"
                    else:
                        done_it = dict(item)
                        done_it["status"] = "done"
                        by_id[iid] = done_it
                elif action == "update":
                    if iid in by_id:
                        merged = dict(by_id[iid])
                        merged.update(item)
                        by_id[iid] = merged
                    else:
                        by_id[iid] = dict(item)
                else:  # "add" or unknown
                    by_id[iid] = dict(item)

        return list(by_id.values()) + anon_items

    def _safe_update_item(self, provider: Any, task_id: str, **kwargs: Any) -> None:
        if self.dry_run or provider is None or not kwargs:
            return
        upd = getattr(provider, "update_item", None)
        if not callable(upd):
            return
        try:
            upd(task_id, dict(kwargs))
        except TypeError:
            try:
                upd(task_id, **kwargs)
            except Exception:
                pass
        except Exception:
            pass

    def poll(self) -> Dict[str, Any]:
        now_dt = self._now_override or _resolve_proactive_now(self.timezone_name)
        signals: List[RawSignal] = []
        diagnostics: Dict[str, Any] = {
            "checked": 0,
            "emitted": 0,
            "expired": 0,
            "skipped_dedup": 0,
            "remote_merged": 0,
            "skipped_remote_kv_mutation": 0,
        }

        provider = None
        items: List[Dict[str, Any]] = []
        try:
            import todo_manager  # type: ignore

            provider = todo_manager.get_provider(user_root=self.user_root)
            items = list(provider.list_items(status_filter="open") or [])
        except Exception as exc:
            diagnostics["provider_error"] = str(exc)
            backlog_path = self.user_root / "data" / "todo_backlog.json"
            if backlog_path.is_file():
                try:
                    raw = json.loads(backlog_path.read_text(encoding="utf-8"))
                    items = [
                        it for it in (raw.get("items") or [])
                        if isinstance(it, dict) and it.get("status") != "done"
                    ]
                except Exception:
                    items = []

        if self.remote_telegram:
            seen_ids = {str(it.get("id") or "") for it in items if it.get("id")}
            for r_it in self._load_remote_sync_items():
                rid = str(r_it.get("id") or "")
                if r_it.get("status") == "done":
                    continue
                if rid and rid not in seen_ids:
                    items.append(r_it)
                    seen_ids.add(rid)
                    diagnostics["remote_merged"] += 1

        for item in items:
            action_mode = str(item.get("action_mode") or "").strip().lower()
            exec_state = str(item.get("execution_state") or "").strip().lower()
            if action_mode not in ("remind_only", "agent_task"):
                continue
            if exec_state not in ("scheduled", "snoozed"):
                continue

            trigger_raw = item.get("trigger_at") or ""
            trigger_dt = _parse_iso_dt(trigger_raw, ref_tz=now_dt.tzinfo)
            if trigger_dt is None or trigger_dt > now_dt:
                continue

            diagnostics["checked"] += 1
            task_id = str(item.get("id") or "")
            trigger_iso = trigger_dt.strftime("%Y-%m-%dT%H:%M:%S")
            external_id = f"sched:{task_id}:{trigger_iso}"

            if self.store is not None and self.store.has_event("scheduled_task", "local", external_id):
                diagnostics["skipped_dedup"] += 1
                continue

            already_remote = external_id in self.remote_fired_ids
            if already_remote:
                diagnostics["skipped_remote_kv_mutation"] += 1

            title = str(item.get("title") or "Attività pianificata").strip()
            notes = str(item.get("notes") or "").strip()
            entity = str(item.get("entity") or "").strip()
            conv_id = str(item.get("conv_id") or "").strip()
            files = [str(f) for f in (item.get("files") or []) if str(f).strip()]
            recurrence = item.get("recurrence")
            expected_output = str(item.get("expected_output") or "")
            delay_hours = max(0.0, (now_dt - trigger_dt).total_seconds() / 3600.0)
            now_iso_str = now_dt.strftime("%Y-%m-%dT%H:%M:%S")

            next_dt = _compute_next_trigger(trigger_dt, recurrence)
            if next_dt is not None:
                _guard = 0
                while next_dt <= now_dt and _guard < 1000:
                    nxt_adv = _compute_next_trigger(next_dt, recurrence)
                    if nxt_adv is None or nxt_adv <= next_dt:
                        break
                    next_dt = nxt_adv
                    _guard += 1

            if delay_hours > float(self.catchup_max_hours):
                diagnostics["expired"] += 1
                exp_meta: Dict[str, Any] = {
                    "action": "notify_only",
                    "expired_catchup": True,
                    "task_id": task_id,
                    "action_mode": action_mode,
                    "expected_output": expected_output,
                    "trigger_at": trigger_iso,
                    "delay_hours": round(delay_hours, 2),
                    "entity": entity,
                    "files": files,
                    "conv_id": conv_id,
                    "rule_id": "scheduled_task_expired",
                    "rule_name": f"Attività scaduta (>{self.catchup_max_hours}h): {title}",
                    "notification_title": f"Promemoria scaduto: {title}",
                }
                if action_mode == "agent_task":
                    exp_meta["prompt"] = _build_agent_task_prompt(item, trigger_iso)
                signals.append(
                    RawSignal(
                        source="scheduled_task",
                        account="local",
                        external_id=external_id,
                        title=f"Promemoria scaduto: {title}",
                        subject=title,
                        body_snippet=notes or f"Previsto per {trigger_iso} (ritardo {delay_hours:.1f}h).",
                        metadata=exp_meta,
                    )
                )
                if not already_remote:
                    if next_dt is not None:
                        self._safe_update_item(
                            provider,
                            task_id,
                            trigger_at=next_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                            execution_state="scheduled",
                            last_triggered_at=now_iso_str,
                        )
                    else:
                        self._safe_update_item(
                            provider,
                            task_id,
                            execution_state="expired_notice",
                            last_triggered_at=now_iso_str,
                        )
                diagnostics["emitted"] += 1
                continue

            if action_mode == "remind_only":
                signals.append(
                    RawSignal(
                        source="scheduled_task",
                        account="local",
                        external_id=external_id,
                        title=f"Promemoria: {title}",
                        subject=title,
                        body_snippet=notes or f"Previsto per {trigger_iso}.",
                        metadata={
                            "action": "notify_only",
                            "expired_catchup": False,
                            "task_id": task_id,
                            "action_mode": "remind_only",
                            "expected_output": expected_output,
                            "trigger_at": trigger_iso,
                            "entity": entity,
                            "files": files,
                            "conv_id": conv_id,
                            "rule_id": "scheduled_task_remind",
                            "rule_name": f"Promemoria: {title}",
                            "notification_title": f"Promemoria: {title}",
                        },
                    )
                )
                if not already_remote:
                    if next_dt is not None:
                        self._safe_update_item(
                            provider,
                            task_id,
                            trigger_at=next_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                            execution_state="scheduled",
                            last_triggered_at=now_iso_str,
                        )
                    else:
                        self._safe_update_item(
                            provider,
                            task_id,
                            execution_state="notified",
                            last_triggered_at=now_iso_str,
                        )
                diagnostics["emitted"] += 1
            else:
                prompt = _build_agent_task_prompt(item, trigger_iso)
                signals.append(
                    RawSignal(
                        source="scheduled_task",
                        account="local",
                        external_id=external_id,
                        title=f"Task pianificato: {title}",
                        subject=title,
                        body_snippet=notes or str(item.get("action_prompt") or title),
                        metadata={
                            "action": "notify_and_wakeup",
                            "expired_catchup": False,
                            "task_id": task_id,
                            "action_mode": "agent_task",
                            "expected_output": expected_output,
                            "trigger_at": trigger_iso,
                            "entity": entity,
                            "files": files,
                            "conv_id": conv_id,
                            "rule_id": "scheduled_task_agent",
                            "rule_name": f"Task pianificato: {title}",
                            "notification_title": f"Avvio attività: {title}",
                            "prompt": prompt,
                        },
                    )
                )
                if not already_remote:
                    if next_dt is not None:
                        self._safe_update_item(
                            provider,
                            task_id,
                            trigger_at=next_dt.strftime("%Y-%m-%dT%H:%M:%S"),
                            execution_state="scheduled",
                            last_triggered_at=now_iso_str,
                        )
                    else:
                        self._safe_update_item(
                            provider,
                            task_id,
                            execution_state="pending",
                            last_triggered_at=now_iso_str,
                        )
                diagnostics["emitted"] += 1

        return {"signals": signals, "diagnostics": diagnostics}
