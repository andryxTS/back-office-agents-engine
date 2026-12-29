#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/sensors/mailing_list_sensor.py
--------------------------------------------
Sensore deterministico (0 token LLM) per il Riepilogo Giornaliero Mailing List:
- Si attiva 1 sola volta al giorno all'orario configurato (`daily_digest_time`, default 18:00)
  se `mailing_list_config.json -> enabled == True` e ci sono liste in `pending_review`.
- Zero rumore quando non ci sono nuove liste in attesa.
"""

from __future__ import annotations

import datetime
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

WATCHER_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = WATCHER_DIR.parent
for _p in (str(WATCHER_DIR), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from sensors.base import BaseSensor, RawSignal
    from sensors.scheduled_task_sensor import DEFAULT_PROACTIVE_TZ, _resolve_proactive_now
except ImportError:
    from .base import BaseSensor, RawSignal
    from .scheduled_task_sensor import DEFAULT_PROACTIVE_TZ, _resolve_proactive_now

import mailing_list_manager as mlm  # noqa: E402
import workspace_paths  # noqa: E402


def _parse_hhmm(raw: Any, fallback: Tuple[int, int] = (18, 0)) -> Tuple[int, int]:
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


class MailingListDigestSensor(BaseSensor):
    sensor_name = "mailing_list_digest"

    def __init__(
        self,
        user_root: Path,
        store: Any = None,
        *,
        dry_run: bool = False,
        force: bool = False,
        now_dt: Optional[datetime.datetime] = None,
        timezone_name: str = DEFAULT_PROACTIVE_TZ,
        remote_fired_ids: Optional[set] = None,
    ) -> None:
        self.user_root = Path(user_root).resolve()
        self.store = store
        self.dry_run = bool(dry_run)
        self.force = bool(force)
        self._now_override = now_dt
        self.timezone_name = str(timezone_name or DEFAULT_PROACTIVE_TZ).strip() or DEFAULT_PROACTIVE_TZ
        self.remote_fired_ids = {str(x) for x in (remote_fired_ids or set())}

    def poll(self) -> Dict[str, Any]:
        cfg = mlm.load_config(self.user_root)
        if not cfg.get("enabled", True):
            return {"signals": [], "diagnostics": {"enabled": False, "emitted": 0}}

        now_dt = self._now_override or _resolve_proactive_now(self.timezone_name)
        today_iso = now_dt.strftime("%Y-%m-%d")
        hh, mm = _parse_hhmm(cfg.get("daily_digest_time"), (18, 0))
        target_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)

        if not self.force and now_dt < target_dt:
            return {
                "signals": [],
                "diagnostics": {"enabled": True, "before_schedule": True, "emitted": 0},
            }

        ml_store = mlm.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=self.user_root))
        if not self.force and ml_store.has_digest_run_today(today_iso):
            return {
                "signals": [],
                "diagnostics": {"enabled": True, "already_sent_today": True, "emitted": 0},
            }

        pending = ml_store.get_pending_for_digest(limit=80)
        if not pending:
            return {
                "signals": [],
                "diagnostics": {"enabled": True, "pending_count": 0, "emitted": 0},
            }

        ext_id = f"mailing_list_digest:{today_iso}" if not self.force else f"mailing_list_digest:{today_iso}:{int(now_dt.timestamp())}"
        if (
            not self.force
            and (
                ext_id in self.remote_fired_ids
                or f"mailing_list_digest:{ext_id}" in self.remote_fired_ids
            )
        ):
            return {
                "signals": [],
                "diagnostics": {"enabled": True, "handled_remote_kv": True, "emitted": 0},
            }
        if not self.force and self.store is not None and self.store.has_event("mailing_list_digest", "local", ext_id):
            return {
                "signals": [],
                "diagnostics": {"enabled": True, "already_in_watcher_store": True, "emitted": 0},
            }

        suspicious_cnt = sum(1 for it in pending if str(it.get("safety_level") or "") == "suspicious")
        compact_items: List[Dict[str, Any]] = []
        for it in pending:
            compact_items.append({
                "id": int(it["id"]),
                "sender_email": str(it.get("sender_email") or ""),
                "sender_name": str(it.get("sender_name") or it.get("sender_email") or ""),
                "sender_domain": str(it.get("sender_domain") or ""),
                "last_subject": str(it.get("last_subject") or ""),
                "seen_count": int(it.get("seen_count") or 1),
                "attempt_count": int(it.get("attempt_count") or 0),
                "one_click_post": bool(it.get("one_click_post")),
                "safety_level": str(it.get("safety_level") or "safe"),
                "safety_reasons": list(it.get("safety_reasons") or []),
                "associated_alt_emails": list(it.get("associated_alt_emails") or []),
                "unsubscribe_url": str(it.get("unsubscribe_url") or ""),
            })

        n = len(compact_items)
        preview_names = ", ".join(it["sender_name"] for it in compact_items[:3])
        if n > 3:
            preview_names += f" e altre {n - 3}"
        title = f"Newsletter da gestire ({n})"
        body = f"Trovate {n} mailing list in attesa di conferma: {preview_names}."
        if suspicious_cnt:
            body += f" ({suspicious_cnt} sospette da ignorare senza cliccare)."

        if not self.dry_run:
            ml_store.record_digest_run(today_iso, [it["id"] for it in compact_items])

        sig = RawSignal(
            source="mailing_list_digest",
            account="local",
            external_id=ext_id,
            title=title,
            subject=title,
            body_snippet=body,
            metadata={
                "action": "notify_only",
                "rule_id": "proactive_mailing_list_digest",
                "rule_name": "Riepilogo Newsletter",
                "notification_title": title,
                "digest_date": today_iso,
                "pending_count": n,
                "suspicious_count": suspicious_cnt,
                "cleanup_old_emails_default": bool(cfg.get("cleanup_old_emails_default", False)),
                "list_ids": [it["id"] for it in compact_items],
                "items": compact_items,
            },
        )
        return {
            "signals": [sig],
            "diagnostics": {
                "enabled": True,
                "pending_count": n,
                "suspicious_count": suspicious_cnt,
                "emitted": 1,
            },
        }
