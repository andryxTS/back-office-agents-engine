#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/backoffice_watcher.py
-----------------------------------
Demone Watcher Deterministico Modulare (0 token a riposo).
Coordina i sensori (Email + stub PEC/Folder), il motore di regole a 3 livelli,
le notifiche Windows Toast, la Tray Icon con badge e il Thin Wakeup Adapter.
"""

from __future__ import annotations

import argparse
import datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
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

WATCHER_DIR = Path(__file__).resolve().parent
TOOLS_DIR = WATCHER_DIR.parent
ENGINE_ROOT = TOOLS_DIR.parent
for _p in (str(WATCHER_DIR), str(TOOLS_DIR), str(ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import workspace_paths  # noqa: E402
import state_store  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402
from rule_engine import (  # noqa: E402
    add_or_update_user_rule,
    consume_rule_on_match,
    evaluate_signal,
    is_quiet_hours,
    list_active_custom_rules,
    load_watcher_rules,
    remove_user_rule,
    toggle_user_rule,
    update_presence_settings,
)
from sensors.email_sensor import EmailSensor  # noqa: E402
from sensors.pec_sensor import PecSensor  # noqa: E402
from sensors.folder_sensor import FolderSensor  # noqa: E402
from sensors.scadenziario_sensor import ScadenziarioSensor  # noqa: E402
from sensors.scheduled_task_sensor import ScheduledTaskSensor  # noqa: E402
from sensors.calendar_sensor import CalendarSensor, detect_active_meeting  # noqa: E402
from sensors.proactive_digest_sensor import ProactiveDigestSensor  # noqa: E402
from sensors.mailing_list_sensor import MailingListDigestSensor  # noqa: E402
import mailing_list_manager as _ml_manager  # noqa: E402
import spam_blacklist  # noqa: E402
from notifications_ui import NotificationsUIServer  # noqa: E402
import live_bridge  # noqa: E402
import wakeup_adapter  # noqa: E402
import win_notify  # noqa: E402
import device_activity  # noqa: E402


def resolve_user_root(user_root: Optional[str] = None) -> Path:
    if user_root:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def get_rules_path(user_root: Path) -> Path:
    return workspace_paths.get_user_config_dir(user_root=user_root) / "watcher_rules.json"


def _handle_discarded_email_signal(
    user_root: Path,
    store: WatcherStateStore,
    sig: Any,
    ev_result: Dict[str, Any],
    rules_cfg: Dict[str, Any],
    *,
    dry_run: bool = False,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """Gestisce a 0 token le email scartate: aggiorna contatori blacklist e sposta in Spam IMAP se spam certo."""
    if str(getattr(sig, "source", "") or "").strip().lower() != "email":
        return {"moved": False}
    reasons = [str(r or "") for r in (ev_result.get("reasons") or [])]
    blk_data = spam_blacklist.load_blacklist_data(user_root)
    blk_settings = blk_data.get("settings") or spam_blacklist.DEFAULT_BLACKLIST_SETTINGS
    email_cfg = rules_cfg.get("email") or {}

    blk_pattern = ""
    for r in reasons:
        if r.startswith("blacklist:"):
            blk_pattern = r.split(":", 1)[1].strip()
            break
    if blk_pattern and not dry_run:
        try:
            spam_blacklist.record_blacklist_hit(user_root, blk_pattern)
        except Exception:
            pass

    is_blk = bool(blk_pattern)
    is_det_spam = (not is_blk) and spam_blacklist.is_deterministic_spam_reason(reasons)
    should_move = (
        (is_blk and bool(blk_settings.get("auto_move_blacklisted_to_spam", True)))
        or (is_det_spam and bool(blk_settings.get("auto_move_deterministic_spam_to_spam", True)))
    )
    if not should_move or dry_run or not getattr(sig, "uid", ""):
        return {"moved": False, "blacklist_pattern": blk_pattern}

    prot = spam_blacklist.is_protected_sender(
        getattr(sig, "sender", "") or "",
        in_rubrica=bool(getattr(sig, "in_rubrica", False)),
        subject=str(getattr(sig, "subject", "") or ""),
        body=str(getattr(sig, "body_snippet", "") or ""),
        own_domains=email_cfg.get("own_domains") or [],
        blacklist_data=blk_data,
        user_root=user_root,
    )
    if prot:
        if logger:
            logger.info("Spostamento in Spam saltato (mittente protetto=%s): %s", prot, getattr(sig, "sender", ""))
        return {"moved": False, "protected": prot}

    mv_uid = str(sig.uid)
    mv_acc = sig.account or email_cfg.get("account")
    mv_folder = str(email_cfg.get("folder") or "INBOX")
    source_stage = "blacklist" if is_blk else "deterministic_spam"
    reason_str = ", ".join(reasons[:3]) or source_stage

    def _bg_move_spam() -> None:
        moved_ok = False
        target_folder = "Spam"
        err_txt = ""
        try:
            import email_tool as _et_sp  # type: ignore
            mv_res = _et_sp.move_messages_to_folder([mv_uid], kind="spam", account=mv_acc, source_folder=mv_folder)
            moved_ok = bool(mv_res.get("ok")) and int(mv_res.get("moved") or 0) > 0
            target_folder = str(mv_res.get("target_folder") or "Spam")
            if not moved_ok:
                err_txt = str(mv_res.get("error") or "")
        except Exception as exc:
            err_txt = str(exc)
        try:
            store.record_spam_quarantine(
                account=str(mv_acc or ""),
                folder=mv_folder,
                target_folder=target_folder,
                uid=mv_uid,
                message_id=str(getattr(sig, "message_id", "") or ""),
                sender=str(getattr(sig, "sender", "") or ""),
                sender_name=str(getattr(sig, "sender_name", "") or ""),
                subject=str(getattr(sig, "subject", "") or getattr(sig, "title", "") or ""),
                body_snippet=str(getattr(sig, "body_snippet", "") or ""),
                reason=reason_str,
                source_stage=source_stage,
                blacklist_pattern=blk_pattern,
                moved_ok=moved_ok,
                move_error=err_txt,
            )
        except Exception:
            pass
        if logger:
            logger.info(
                "Auto-move Spam (%s) uid=%s sender=%s ok=%s target=%s",
                source_stage,
                mv_uid,
                getattr(sig, "sender", ""),
                moved_ok,
                target_folder,
            )

    threading.Thread(target=_bg_move_spam, name=f"spam-move-{mv_uid}", daemon=True).start()
    return {"moved": True, "async": True, "source_stage": source_stage, "blacklist_pattern": blk_pattern}


def _apply_spam_block_to_event(
    user_root: Path,
    store: WatcherStateStore,
    ev: Dict[str, Any],
    *,
    source_stage: str = "ai_auto",
    reason: str = "",
    add_to_blacklist: bool = True,
    move_to_spam: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Applica blocco blacklist + spostamento in Spam IMAP + log quarantena per un evento email."""
    rules_cfg = load_watcher_rules(get_rules_path(user_root))
    email_cfg = rules_cfg.get("email") or {}
    blk_data = spam_blacklist.load_blacklist_data(user_root)
    blk_settings = blk_data.get("settings") or spam_blacklist.DEFAULT_BLACKLIST_SETTINGS

    pl = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    sig = pl.get("signal") if isinstance(pl.get("signal"), dict) else {}
    sender = str(sig.get("sender") or ev.get("sender") or "").strip()
    sender_name = str(sig.get("sender_name") or "").strip()
    subject = str(sig.get("subject") or ev.get("title") or "").strip()
    body_snippet = str(sig.get("body_snippet") or "").strip()
    in_rubrica = bool(sig.get("in_rubrica", False))
    uid = str(ev.get("uid") or sig.get("uid") or "").strip()
    message_id = str(ev.get("message_id") or sig.get("message_id") or "").strip()
    account = str(ev.get("account") or sig.get("account") or email_cfg.get("account") or "").strip() or None
    folder = str(email_cfg.get("folder") or "INBOX")

    blk_pattern = ""
    blk_res: Dict[str, Any] = {"ok": False, "skipped": True}
    if add_to_blacklist and sender:
        blk_res = spam_blacklist.add_blacklist_entry(
            user_root,
            sender,
            source=source_stage,
            reason=reason or "Spam commerciale rilevato",
            sample_sender=sender,
            sample_subject=subject,
            in_rubrica=in_rubrica,
            own_domains=email_cfg.get("own_domains") or [],
            subject=subject,
            body=body_snippet,
        )
        if blk_res.get("ok"):
            blk_pattern = str(blk_res.get("pattern") or "")

    moved_ok = False
    target_folder = "Spam"
    move_err = ""
    wants_move = bool(move_to_spam) and (
        source_stage == "manual" or bool(blk_settings.get("auto_move_ai_spam_to_spam", True))
    )
    if wants_move and not dry_run and uid:
        prot = None
        if source_stage != "manual":
            prot = spam_blacklist.is_protected_sender(
                sender,
                in_rubrica=in_rubrica,
                subject=subject,
                body=body_snippet,
                own_domains=email_cfg.get("own_domains") or [],
                blacklist_data=blk_data,
                user_root=user_root,
            )
        if prot:
            move_err = f"protected:{prot}"
        else:
            try:
                import email_tool as _et_sp  # type: ignore
                mv_res = _et_sp.move_messages_to_folder([uid], kind="spam", account=account, source_folder=folder)
                moved_ok = bool(mv_res.get("ok")) and int(mv_res.get("moved") or 0) > 0
                target_folder = str(mv_res.get("target_folder") or "Spam")
                if not moved_ok:
                    move_err = str(mv_res.get("error") or "")
            except Exception as exc:
                move_err = str(exc)
            store.record_spam_quarantine(
                account=str(account or ""),
                folder=folder,
                target_folder=target_folder,
                uid=uid,
                message_id=message_id,
                sender=sender,
                sender_name=sender_name,
                subject=subject,
                body_snippet=body_snippet,
                reason=reason or source_stage,
                source_stage=source_stage,
                blacklist_pattern=blk_pattern,
                moved_ok=moved_ok,
                move_error=move_err,
            )

    return {
        "blacklisted": bool(blk_res.get("ok")),
        "blacklist_pattern": blk_pattern,
        "blacklist_protected": bool(blk_res.get("protected")),
        "moved_to_spam": moved_ok,
        "target_folder": target_folder,
        "move_error": move_err,
    }


def get_default_state_db(user_root: Path) -> Path:
    return state_store.get_default_state_db(user_root)


def get_ui_url_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_ui.url"


def _load_kross_watcher_config(user_root: Path) -> Optional[Dict[str, Any]]:
    """
    Legge `<USER_ROOT>/config/kross_booking.json` in modo silente.
    Ritorna `None` (0 overhead, 0 log) se Kross Booking non è abilitato o `watcher_sync_minutes <= 0`.
    """
    cfg_path = workspace_paths.get_kross_config_path(user_root=user_root)
    if not cfg_path.is_file():
        return None
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw, dict) or not raw.get("enabled"):
        return None
    interval_min = int(raw.get("watcher_sync_minutes") or 0)
    if interval_min <= 0:
        return None
    return raw


def _run_kross_sync_job(user_root: Path, logger: logging.Logger) -> Dict[str, Any]:
    """Esegue un sync incrementale Kross Booking a 0 token in background."""
    try:
        import kross_booking_tool  # type: ignore

        res = kross_booking_tool.run_sync(user_root=user_root, mode="incremental")
        if res.get("ok"):
            logger.info("Kross Booking sync incrementale completato: %s", res.get("counts"))
        else:
            logger.warning("Kross Booking sync non completato: %s", res.get("error"))
        return res
    except Exception as exc:
        logger.warning("Errore sync periodico Kross Booking: %s", exc)
        return {"ok": False, "error": str(exc)}


def run_agy_login_gate_check(
    user_root: Path,
    store: WatcherStateStore,
    rules_cfg: Dict[str, Any],
    logger: logging.Logger,
    *,
    dry_run: bool = False,
    ui_base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Controlla il blocco obbligatorio login Google per Telegram e bombarda ogni 20 min finche' completato."""
    _ = rules_cfg
    try:
        from tools import agy_login_gate as _alg

        res = _alg.evaluate_for_watcher(user_root=user_root, engine_root=ENGINE_ROOT)
    except Exception as exc:
        logger.warning("Errore agy_login_gate: %s", exc)
        return {"ok": False, "error": str(exc)}

    clear_ev_id = res.get("should_clear_event_id")
    if clear_ev_id and not dry_run:
        try:
            store.mark_read(int(clear_ev_id))
            _alg.clear_watcher_notification(Path(res["state_path"]))
            logger.info("Blocco login Telegram risolto: notifica event_id=%s archiviata.", clear_ev_id)
        except Exception as exc:
            logger.warning("Errore rimozione notifica agy_login_gate: %s", exc)

    if not res.get("should_notify") or dry_run:
        return res

    title = str(res.get("title") or _alg.NOTIFY_TITLE)
    body = str(res.get("body") or _alg.NOTIFY_BODY)
    detail = str(res.get("detail") or _alg.NOTIFY_DETAIL)
    base_ui = (ui_base_url or resolve_active_ui_url(user_root) or "").rstrip("/")
    ev_id, created = store.record_event(
        source=_alg.EVENT_SOURCE,
        account="system",
        external_id=_alg.EVENT_EXTERNAL_ID,
        title=title,
        action="notify_only",
        rule_id=_alg.EVENT_RULE_ID,
        status="unread",
        wakeup_status="none",
        launch_url=base_ui,
        payload={
            "agy_login_gate": {
                "detail": detail,
                "mandatory": True,
            },
            "signal": {
                "subject": title,
                "body_snippet": body,
            },
        },
    )
    # Garantisce che resti sempre unread finche' il login non risulta completato.
    try:
        store.update_event(int(ev_id), status="unread")
    except Exception:
        pass

    should_toast = bool(res.get("should_toast"))
    try:
        _alg.mark_watcher_notified(Path(res["state_path"]), int(ev_id), toasted=should_toast)
    except Exception as exc:
        logger.warning("Errore persistenza agy_login_gate_state: %s", exc)

    res["event_id"] = ev_id
    res["created"] = created
    if should_toast:
        toast_uri = f"backoffice-toast://agy-login?event={ev_id}"
        try:
            _send_or_defer_toast(
                store,
                logger,
                event_id=ev_id,
                rule_id=_alg.EVENT_RULE_ID,
                title=title,
                body=body,
                launch_url=toast_uri,
                buttons=[{"label": "Accedi ora con Google (1 clic)", "url": toast_uri}],
                defer_in_meeting=False,
                meeting_active=False,
            )
        except Exception as exc:
            logger.warning("Errore toast agy_login_gate: %s", exc)
    return res


def run_antigravity_update_check(
    user_root: Path,
    store: WatcherStateStore,
    rules_cfg: Dict[str, Any],
    logger: logging.Logger,
    *,
    dry_run: bool = False,
    ui_base_url: Optional[str] = None,
    meeting_active: bool = False,
    snapshot_override: Optional[Dict[str, Any]] = None,
    remote_fetcher: Optional[Any] = None,
) -> Dict[str, Any]:
    """Controlla aggiornamenti di Antigravity App e notifica al massimo una volta per ciclo."""
    try:
        from tools import antigravity_update_reminder as _ag_upd

        res = _ag_upd.evaluate_for_watcher(
            engine_root=ENGINE_ROOT,
            user_root=user_root,
            snapshot_override=snapshot_override,
            remote_fetcher=remote_fetcher,
            dry_run=dry_run,
        )
    except Exception as exc:
        logger.warning("Errore antigravity_update_reminder: %s", exc)
        return {"ok": False, "error": str(exc)}

    reset_ev_id = res.get("reset_notification_event_id")
    if reset_ev_id and not dry_run:
        try:
            store.mark_read(int(reset_ev_id))
            logger.info("Notifica aggiornamento Antigravity precedente archiviata: event_id=%s", reset_ev_id)
        except Exception as exc:
            logger.warning("Errore reset notifica aggiornamento Antigravity: %s", exc)

    if not res.get("should_notify") or dry_run:
        return res

    title = str(res.get("notification_title") or "Aggiornamento di Antigravity disponibile")
    body = str(res.get("notification_body") or "")
    detail = str(res.get("notification_detail") or body)
    cycle_index = int(res.get("cycle_index") or 0)
    external_id = str(res.get("external_id") or f"ag_update:latest:c{cycle_index}")
    base_ui = (ui_base_url or resolve_active_ui_url(user_root) or "").rstrip("/")
    ev_id, created = store.record_event(
        source="antigravity_update",
        account="system",
        external_id=external_id,
        title=title,
        action="notify_only",
        rule_id="antigravity_update_reminder",
        status="unread",
        wakeup_status="none",
        launch_url=base_ui,
        payload={
            "antigravity_update": {
                "target_version": res.get("target_version") or "",
                "cta_mode": res.get("cta_mode") or "button",
                "urgent_bypass": bool(res.get("urgent_bypass")),
                "cycle_index": cycle_index,
                "detail": detail,
            },
            "signal": {
                "subject": title,
                "body_snippet": body,
            },
        },
    )
    try:
        _ag_upd.mark_watcher_notified(Path(res["state_path"]), cycle_index, ev_id)
    except Exception as exc:
        logger.warning("Errore persistenza last_notify_cycle: %s", exc)

    res["event_id"] = ev_id
    res["created"] = created
    ev_url = f"{base_ui}/?event={ev_id}" if base_ui else ""
    if created and not is_quiet_hours(rules_cfg or {}):
        try:
            _send_or_defer_toast(
                store,
                logger,
                event_id=ev_id,
                rule_id="antigravity_update_reminder",
                title=title,
                body=body,
                launch_url=ev_url or None,
                buttons=_build_event_toast_buttons("Apri avviso", ev_url or None, ev_id, rules_cfg=rules_cfg),
                defer_in_meeting=True,
                meeting_active=meeting_active,
            )
        except Exception as exc:
            logger.warning("Errore toast aggiornamento Antigravity: %s", exc)
    return res


def run_cloud_automations_refresh_check(
    user_root: Path,
    store: WatcherStateStore,
    rules_cfg: Dict[str, Any],
    logger: logging.Logger,
    *,
    dry_run: bool = False,
    ui_base_url: Optional[str] = None,
    meeting_active: bool = False,
    force: bool = False,
    browser_runner: Optional[Any] = None,
    kv_checker: Optional[Any] = None,
) -> Dict[str, Any]:
    """Rinnova automaticamente le credenziali Cloud Automations (0 token) e notifica solo in caso di errore persistente."""
    try:
        from tools import cloud_automations_refresher as _ca_ref

        res = _ca_ref.evaluate_for_watcher(
            user_root=user_root,
            rules_cfg=rules_cfg,
            dry_run=dry_run,
            force=force,
            browser_runner=browser_runner,
            kv_checker=kv_checker,
        )
    except Exception as exc:
        logger.warning("Errore cloud_automations_refresher: %s", exc)
        return {"ok": False, "error": str(exc)}

    reset_ev_id = res.get("reset_notification_event_id")
    if reset_ev_id and not dry_run:
        try:
            store.mark_read(int(reset_ev_id))
            logger.info("Notifica rinnovo credenziali Telegram archiviata: event_id=%s", reset_ev_id)
        except Exception as exc:
            logger.warning("Errore reset notifica rinnovo credenziali Telegram: %s", exc)

    if not res.get("should_notify") or dry_run:
        return res

    title = str(res.get("notification_title") or "Rinnovo accesso assistente Telegram richiesto")
    body = str(res.get("notification_body") or "")
    detail = str(res.get("notification_detail") or body)
    action_url = str(res.get("action_url") or _ca_ref.AUTOMATIONS_URL)
    steps = list(res.get("steps") or [])
    external_id = str(res.get("external_id") or f"cloud_auto_refresh:{int(time.time())}")
    base_ui = (ui_base_url or resolve_active_ui_url(user_root) or "").rstrip("/")
    ev_id, created = store.record_event(
        source="cloud_automations_refresh",
        account="system",
        external_id=external_id,
        title=title,
        action="notify_only",
        rule_id="cloud_automations_refresh",
        status="unread",
        wakeup_status="none",
        launch_url=base_ui or action_url,
        payload={
            "cloud_automations_refresh": {
                "status": res.get("status") or "unknown_error",
                "action_url": action_url,
                "detail": detail,
                "steps": steps,
                "consecutive_failures": int(res.get("consecutive_failures") or 0),
                "next_retry_at": res.get("next_retry_at") or "",
            },
            "signal": {
                "subject": title,
                "body_snippet": body,
            },
        },
    )
    try:
        _ca_ref.mark_watcher_notified(Path(res["state_path"]), ev_id)
    except Exception as exc:
        logger.warning("Errore persistenza last_notify_event_id refresh credenziali: %s", exc)

    res["event_id"] = ev_id
    res["created"] = created
    ev_url = f"{base_ui}/?event={ev_id}" if base_ui else action_url
    if created and not is_quiet_hours(rules_cfg or {}):
        try:
            _send_or_defer_toast(
                store,
                logger,
                event_id=ev_id,
                rule_id="cloud_automations_refresh",
                title=title,
                body=body,
                launch_url=ev_url or action_url,
                buttons=_build_event_toast_buttons("Apri avviso", ev_url or action_url, ev_id, rules_cfg=rules_cfg),
                defer_in_meeting=True,
                meeting_active=meeting_active,
            )
        except Exception as exc:
            logger.warning("Errore toast rinnovo credenziali Telegram: %s", exc)
    return res


def resolve_active_ui_url(user_root: Path) -> Optional[str]:
    runtime_dir = workspace_paths.get_runtime_dir(user_root=user_root)
    lock_path = runtime_dir / "watcher.lock"
    ui_url_path = get_ui_url_path(user_root)
    if not lock_path.is_file() or not ui_url_path.is_file():
        return None
    try:
        pid = int(lock_path.read_text(encoding="utf-8").strip())
        if not _pid_alive(pid):
            return None
        url = ui_url_path.read_text(encoding="utf-8").strip()
        return url if url.startswith("http://127.0.0.1:") else None
    except Exception:
        return None


def _enqueue_telegram_bridge_event(
    event_obj: Dict[str, Any],
    bridge_state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Scrive atomicamente un evento proattivo nella coda `events_pending/` di telegram_bridge."""
    import telegram_bridge as tb  # type: ignore

    state_dir = tb.get_state_dir(str(bridge_state_dir) if bridge_state_dir else None)
    data_dir = tb.get_data_dir(state_dir)
    ev_id = str(event_obj.get("event_id") or f"evt_{int(time.time() * 1000)}_{os.getpid()}")
    event_obj["event_id"] = ev_id
    src = str(event_obj.get("source") or "").strip().lower()
    evt_name = str(event_obj.get("event") or "").strip().lower()
    asset_payload_file: Optional[Path] = None
    if src == "backoffice_watcher" or evt_name.startswith("proactive_"):
        event_obj.setdefault("listener_action", "forward_verbatim_to_parent_only")
        asset_payload_file = data_dir / "events_pending" / "assets" / ev_id / "payload.json"
        event_obj["payload_path"] = str(asset_payload_file)
        tb._atomic_write_json(asset_payload_file, event_obj)
    event_file = data_dir / "events_pending" / f"{ev_id}.json"
    tb._atomic_write_json(event_file, event_obj)
    out: Dict[str, Any] = {"ok": True, "event_id": ev_id, "queued_file": str(event_file)}
    if asset_payload_file is not None:
        out["payload_path"] = str(asset_payload_file)
    return out


def _resolve_manager_chat_ids(user_root: Optional[Path] = None) -> List[str]:
    try:
        import telegram_users_manager as tum  # type: ignore
        return tum.get_authorized_chat_ids(user_root=user_root, bot_role="manager")
    except Exception:
        return []


KV_SNOOZED_NOTIFICATIONS_KEY = "snoozed_notifications"
KV_FIRED_SCHEDULED_KEY = "fired_scheduled_tasks"
KV_MUTE_STATE_KEY = "watcher_mute_until"
KV_EMAIL_CURSORS_KEY = "watcher_email_cursors"
KV_PROACTIVE_FIRED_KEY = "watcher_proactive_fired"
KV_MAINTENANCE_WATERMARKS_KEY = "watcher_maintenance_watermarks"
KV_LEGACY_LEADER_KEY = "local_pc_leader"
HANDOFF_HYSTERESIS_MS = 15000
HANDOFF_MIN_HOLD_MS = 20000
ACTIVE_IDLE_THRESHOLD_SEC = 30
INCUMBENT_IDLE_THRESHOLD_SEC = 45
_RETRY_BACKOFF_SECONDS = (30, 120, 300, 900, 1800)
_MAX_ONLINE_RETRY_ATTEMPTS = 5

_FIRED_SCHED_CACHE: Dict[str, Any] = {"ts": 0.0, "items": {}}
_FIRED_SCHED_LOCK = threading.Lock()
_PROACTIVE_FIRED_CACHE: Dict[str, Any] = {"ts": 0.0, "items": {}}
_PROACTIVE_FIRED_LOCK = threading.Lock()
_MAINT_WATERMARKS_CACHE: Dict[str, Any] = {"ts": 0.0, "data": {}}
_MAINT_WATERMARKS_LOCK = threading.Lock()
_MUTE_STATE_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_MUTE_STATE_LOCK = threading.Lock()
_RUNTIME_READY_CACHE: Dict[str, Any] = {"ts": 0.0, "res": None}
_RUNTIME_READY_LOCK = threading.Lock()


def _get_mute_file_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_mute.json"


def _parse_mute_until(
    raw_until: Optional[str],
    minutes: Optional[int],
    rules_cfg: Optional[Dict[str, Any]] = None,
    now_dt: Optional[datetime.datetime] = None,
) -> datetime.datetime:
    """Interpreta --until / --minutes nel fuso proattivo (default Europe/Rome)."""
    try:
        from sensors import scheduled_task_sensor  # type: ignore
    except ImportError:
        from .sensors import scheduled_task_sensor  # type: ignore
    pro_cfg = (rules_cfg or {}).get("proactive") if isinstance(rules_cfg, dict) else {}
    tz_name = str((pro_cfg or {}).get("timezone") or "Europe/Rome").strip() or "Europe/Rome"
    tz = scheduled_task_sensor._resolve_proactive_tz(tz_name)
    if now_dt is None:
        now_local = scheduled_task_sensor._resolve_proactive_now(tz_name)
    elif now_dt.tzinfo is not None:
        now_local = now_dt.astimezone(tz).replace(tzinfo=None)
    else:
        now_local = now_dt

    if minutes is not None:
        mins_i = int(minutes)
        if mins_i <= 0:
            raise ValueError("minutes deve essere > 0")
        return now_local + datetime.timedelta(minutes=mins_i)

    raw = str(raw_until or "").strip()
    if not raw:
        raise ValueError("Specificare --until o --minutes.")
    low = raw.lower()

    # Durate relative: +2h, +90m, +1h30m
    m_rel = re.fullmatch(r"\+?\s*(?:(\d+)\s*h(?:our|ours|ore|ora)?)?\s*(?:(\d+)\s*m(?:in|ins|inuti|inuto)?)?", low)
    if m_rel and (m_rel.group(1) or m_rel.group(2)) and (low.startswith("+") or any(u in low for u in ("h", "m"))):
        h_add = int(m_rel.group(1) or 0)
        m_add = int(m_rel.group(2) or 0)
        total_m = h_add * 60 + m_add
        if total_m <= 0:
            raise ValueError("Durata relativa non valida.")
        return now_local + datetime.timedelta(minutes=total_m)

    slots = (pro_cfg or {}).get("time_slots") if isinstance(pro_cfg, dict) else {}
    morning_hhmm = str((slots or {}).get("morning") or "08:30")
    afternoon_hhmm = str((slots or {}).get("afternoon") or "14:30")
    evening_hhmm = str((slots or {}).get("evening") or "18:30")

    def _slot_dt(hhmm: str, *, force_tomorrow: bool = False) -> datetime.datetime:
        hh, mm = [int(x) for x in hhmm.strip().split(":", 1)]
        cand = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if force_tomorrow or cand <= now_local:
            cand += datetime.timedelta(days=1)
        return cand

    if low in ("afternoon", "pomeriggio", "questo_pomeriggio"):
        return _slot_dt(afternoon_hhmm)
    if low in ("evening", "sera", "stasera"):
        return _slot_dt(evening_hhmm)
    if low in ("tomorrow_morning", "domani", "domani_mattina", "tomorrow"):
        return _slot_dt(morning_hhmm, force_tomorrow=True)
    if low in ("morning", "mattina"):
        return _slot_dt(morning_hhmm)

    m_hm = re.fullmatch(r"(\d{1,2}):(\d{2})", low)
    if m_hm:
        hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError(f"Orario non valido: {raw}")
        cand = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= now_local:
            cand += datetime.timedelta(days=1)
        return cand

    parsed = scheduled_task_sensor._parse_iso_dt(raw)
    if parsed is None:
        raise ValueError(f"Formato --until non riconosciuto: {raw}")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(tz).replace(tzinfo=None)
    if parsed <= now_local:
        raise ValueError(f"L'orario indicato ({raw}) è già passato.")
    return parsed


def _local_naive_to_epoch(dt_naive: datetime.datetime, tz_name: str = "Europe/Rome") -> float:
    try:
        from sensors import scheduled_task_sensor  # type: ignore
    except ImportError:
        from .sensors import scheduled_task_sensor  # type: ignore
    tz = scheduled_task_sensor._resolve_proactive_tz(tz_name)
    return dt_naive.replace(tzinfo=tz).timestamp()


def get_mute_state(
    user_root: Path,
    *,
    check_kv: bool = True,
    cache_ttl_sec: float = 30.0,
    now_epoch: Optional[float] = None,
) -> Dict[str, Any]:
    """Legge lo stato di silenziamento temporaneo (locale + Cloudflare KV, risolve per updated_at)."""
    now_ep = float(now_epoch) if now_epoch is not None else time.time()
    local_rec: Optional[Dict[str, Any]] = None
    m_path = _get_mute_file_path(user_root)
    if m_path.is_file():
        try:
            raw = json.loads(m_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                local_rec = dict(raw)
                local_rec.setdefault("source", "local")
        except Exception:
            local_rec = None

    kv_rec: Optional[Dict[str, Any]] = None
    if check_kv:
        use_cache = False
        with _MUTE_STATE_LOCK:
            cached_ts = float(_MUTE_STATE_CACHE.get("ts") or 0.0)
            if cache_ttl_sec > 0 and cached_ts > 0.0 and (now_ep - cached_ts) < cache_ttl_sec:
                cached = _MUTE_STATE_CACHE.get("data")
                if isinstance(cached, dict):
                    kv_rec = dict(cached)
                use_cache = True
        if not use_cache:
            try:
                import email_tool  # type: ignore

                if hasattr(email_tool, "bridge_kv_get"):
                    kv_res = email_tool.bridge_kv_get(key=KV_MUTE_STATE_KEY, timeout=4)
                    val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
                    if isinstance(val, dict):
                        kv_rec = dict(val)
                        kv_rec.setdefault("source", "kv")
                    with _MUTE_STATE_LOCK:
                        _MUTE_STATE_CACHE["ts"] = now_ep
                        _MUTE_STATE_CACHE["data"] = dict(kv_rec) if isinstance(kv_rec, dict) else None
            except Exception:
                pass

    candidates = [r for r in (local_rec, kv_rec) if isinstance(r, dict)]
    if not candidates:
        return {"muted": False, "until_iso": "", "until_epoch": 0.0, "reason": "", "updated_at": 0.0, "source": "none"}

    best = max(candidates, key=lambda r: float(r.get("updated_at") or 0.0))
    until_ep = float(best.get("until_epoch") or 0.0)
    is_muted = bool(best.get("muted")) and until_ep > now_ep
    return {
        "muted": is_muted,
        "until_iso": str(best.get("until_iso") or "") if is_muted else "",
        "until_epoch": until_ep if is_muted else 0.0,
        "reason": str(best.get("reason") or "") if is_muted else "",
        "updated_at": float(best.get("updated_at") or 0.0),
        "source": str(best.get("source") or "local"),
    }


def set_mute_state(
    user_root: Path,
    *,
    until_dt: datetime.datetime,
    reason: str = "",
    sync_kv: bool = True,
    tz_name: str = "Europe/Rome",
) -> Dict[str, Any]:
    """Attiva il silenziamento temporaneo fino a until_dt (locale + Cloudflare KV)."""
    now_ep = time.time()
    until_ep = _local_naive_to_epoch(until_dt, tz_name=tz_name)
    until_iso = until_dt.strftime("%Y-%m-%dT%H:%M:%S")
    rec: Dict[str, Any] = {
        "muted": True,
        "until_iso": until_iso,
        "until_epoch": round(until_ep, 3),
        "reason": str(reason or "").strip()[:200],
        "timezone": tz_name,
        "updated_at": round(now_ep, 3),
        "source": "local",
    }
    m_path = _get_mute_file_path(user_root)
    m_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = m_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(m_path)

    with _MUTE_STATE_LOCK:
        _MUTE_STATE_CACHE["ts"] = now_ep
        _MUTE_STATE_CACHE["data"] = dict(rec)

    kv_synced = False
    if sync_kv:
        try:
            import email_tool  # type: ignore

            if hasattr(email_tool, "bridge_kv_put"):
                rem_sec = max(60, int(until_ep - now_ep))
                ttl_sec = max(300, min(7 * 86400, rem_sec + 3600))
                kv_payload = {**rec, "source": "kv"}
                res = email_tool.bridge_kv_put(key=KV_MUTE_STATE_KEY, value=kv_payload, ttl_sec=ttl_sec, timeout=4)
                kv_synced = bool(isinstance(res, dict) and res.get("ok"))
        except Exception:
            kv_synced = False

    return {"ok": True, **rec, "kv_synced": kv_synced}


def clear_mute_state(user_root: Path, *, sync_kv: bool = True) -> Dict[str, Any]:
    """Disattiva il silenziamento temporaneo (locale + Cloudflare KV)."""
    now_ep = time.time()
    rec: Dict[str, Any] = {
        "muted": False,
        "until_iso": "",
        "until_epoch": 0.0,
        "reason": "",
        "updated_at": round(now_ep, 3),
        "source": "local",
    }
    m_path = _get_mute_file_path(user_root)
    m_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = m_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(m_path)

    with _MUTE_STATE_LOCK:
        _MUTE_STATE_CACHE["ts"] = now_ep
        _MUTE_STATE_CACHE["data"] = dict(rec)

    kv_synced = False
    if sync_kv:
        try:
            import email_tool  # type: ignore

            if hasattr(email_tool, "bridge_kv_put"):
                kv_payload = {**rec, "source": "kv"}
                res = email_tool.bridge_kv_put(key=KV_MUTE_STATE_KEY, value=kv_payload, ttl_sec=86400, timeout=4)
                kv_synced = bool(isinstance(res, dict) and res.get("ok"))
        except Exception:
            kv_synced = False

    return {"ok": True, **rec, "kv_synced": kv_synced}


def _load_remote_fired_scheduled_ids(cache_ttl_sec: float = 30.0) -> Dict[str, float]:
    """Legge (con cache breve, fail-open) gli external_id di scheduled_task già gestiti su KV."""
    now = time.time()
    with _FIRED_SCHED_LOCK:
        if cache_ttl_sec > 0 and (now - float(_FIRED_SCHED_CACHE.get("ts") or 0.0)) < cache_ttl_sec:
            return dict(_FIRED_SCHED_CACHE.get("items") or {})
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_get"):
            return {}
        kv_res = email_tool.bridge_kv_get(key=KV_FIRED_SCHEDULED_KEY, timeout=4)
        val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
        raw_items = (val or {}).get("items") if isinstance(val, dict) else None
        cleaned: Dict[str, float] = {}
        cutoff = now - 72.0 * 3600.0
        if isinstance(raw_items, dict):
            for k, v in raw_items.items():
                try:
                    ts_v = float(v.get("ts") if isinstance(v, dict) else v)
                except (TypeError, ValueError):
                    ts_v = now
                if k and ts_v >= cutoff:
                    cleaned[str(k)] = ts_v
        with _FIRED_SCHED_LOCK:
            _FIRED_SCHED_CACHE["ts"] = now
            _FIRED_SCHED_CACHE["items"] = dict(cleaned)
        return cleaned
    except Exception:
        return {}


def _mark_remote_fired_scheduled_id(external_id: str, owner: str = "local_pc") -> bool:
    """Registra su Cloudflare KV (TTL 72h, cap 200) un external_id scheduled_task già gestito."""
    clean_id = str(external_id or "").strip()
    if not clean_id:
        return False
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_put"):
            return False
        now = time.time()
        existing = _load_remote_fired_scheduled_ids(cache_ttl_sec=0.0)
        existing[clean_id] = now
        if len(existing) > 200:
            sorted_items = sorted(existing.items(), key=lambda kv: kv[1], reverse=True)[:200]
            existing = dict(sorted_items)
        res = email_tool.bridge_kv_put(
            key=KV_FIRED_SCHEDULED_KEY,
            value={"updated_at": now, "owner": str(owner or "local_pc"), "items": existing},
            ttl_sec=72 * 3600,
            timeout=4,
        )
        if isinstance(res, dict) and res.get("ok"):
            with _FIRED_SCHED_LOCK:
                _FIRED_SCHED_CACHE["ts"] = now
                _FIRED_SCHED_CACHE["items"] = dict(existing)
            return True
    except Exception:
        pass
    return False


def _parse_iso_to_epoch_ms(raw: Any) -> Optional[float]:
    txt = str(raw or "").strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp() * 1000.0
    except ValueError:
        return None


def evaluate_local_pc_arbitration(
    existing: Optional[Dict[str, Any]],
    challenger: Dict[str, Any],
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """Parity 1:1 con `evaluateLocalPcArbitration` del Cloudflare Worker v2.5.0."""
    now = int(now_ms) if now_ms is not None else int(time.time() * 1000)
    ch_device_id = str(challenger.get("device_id") or "").strip()
    ch_host = str(challenger.get("host") or (challenger.get("meta") or {}).get("host") or "").strip()[:120]
    try:
        ch_idle_sec = max(0, int(challenger.get("idle_sec") or 0))
    except (TypeError, ValueError):
        ch_idle_sec = 0
    ch_locked = bool(challenger.get("session_locked") is True)
    raw_last_act = challenger.get("last_active_ms")
    try:
        ch_last_active_ms = min(now, max(0, int(raw_last_act))) if raw_last_act is not None else max(0, now - ch_idle_sec * 1000)
    except (TypeError, ValueError):
        ch_last_active_ms = max(0, now - ch_idle_sec * 1000)
    ch_force = bool(challenger.get("force_takeover") is True)

    existing_active = False
    prev_fence = 0
    inc_device_id = ""
    inc_host = ""
    if isinstance(existing, dict):
        exp_ms = _parse_iso_to_epoch_ms(existing.get("expires_at"))
        existing_active = bool(existing.get("released") is not True and exp_ms is not None and exp_ms > now)
        raw_fence = existing.get("fencing_token")
        if isinstance(raw_fence, int) and not isinstance(raw_fence, bool) and raw_fence > 0:
            prev_fence = raw_fence
        inc_device_id = str(existing.get("device_id") or "").strip()
        inc_host = str(existing.get("host") or (existing.get("meta") or {}).get("host") or "").strip()[:120]

    if not existing_active or not inc_device_id:
        return {
            "is_leader": True,
            "leader_device_id": ch_device_id,
            "leader_host": ch_host,
            "fencing_token": prev_fence + 1,
            "leader_since_ms": now,
            "handoff_reason": "acquired_vacant",
            "challenger_idle_sec": ch_idle_sec,
            "challenger_session_locked": ch_locked,
            "challenger_last_active_ms": ch_last_active_ms,
        }

    if inc_device_id == ch_device_id:
        inc_since_raw = existing.get("leader_since_ms") if isinstance(existing, dict) else None
        try:
            inc_since = int(inc_since_raw) if inc_since_raw is not None else now
        except (TypeError, ValueError):
            inc_since = now
        return {
            "is_leader": True,
            "leader_device_id": ch_device_id,
            "leader_host": ch_host or inc_host,
            "fencing_token": prev_fence or 1,
            "leader_since_ms": inc_since,
            "handoff_reason": "renewed",
            "challenger_idle_sec": ch_idle_sec,
            "challenger_session_locked": ch_locked,
            "challenger_last_active_ms": ch_last_active_ms,
        }

    inc_updated_ms = _parse_iso_to_epoch_ms(existing.get("updated_at") if isinstance(existing, dict) else None)
    if inc_updated_ms is None:
        inc_updated_ms = float(now)
    elapsed_sec = max(0.0, (now - inc_updated_ms) / 1000.0)
    try:
        inc_idle_base = max(0.0, float(existing.get("idle_sec") or 0.0)) if isinstance(existing, dict) else 0.0
    except (TypeError, ValueError):
        inc_idle_base = 0.0
    inc_effective_idle_sec = inc_idle_base + elapsed_sec
    inc_last_raw = existing.get("last_active_ms") if isinstance(existing, dict) else None
    try:
        inc_last_active_ms = float(inc_last_raw) if inc_last_raw is not None else max(0.0, inc_updated_ms - inc_idle_base * 1000.0)
    except (TypeError, ValueError):
        inc_last_active_ms = max(0.0, inc_updated_ms - inc_idle_base * 1000.0)
    last_transfer_raw = existing.get("leader_since_ms") if isinstance(existing, dict) else None
    try:
        last_transfer_ms = float(last_transfer_raw) if last_transfer_raw is not None else inc_updated_ms
    except (TypeError, ValueError):
        last_transfer_ms = inc_updated_ms

    challenger_is_active = (not ch_locked) and (ch_idle_sec < ACTIVE_IDLE_THRESHOLD_SEC)
    hold_elapsed = (now - last_transfer_ms) >= HANDOFF_MIN_HOLD_MS

    takeover_reason = ""
    if ch_force:
        takeover_reason = "force_takeover"
    elif challenger_is_active and (
        bool(isinstance(existing, dict) and existing.get("session_locked") is True)
        or inc_effective_idle_sec >= INCUMBENT_IDLE_THRESHOLD_SEC
    ):
        takeover_reason = "incumbent_idle_or_locked"
    elif challenger_is_active and hold_elapsed and ch_last_active_ms > (inc_last_active_ms + HANDOFF_HYSTERESIS_MS):
        takeover_reason = "challenger_more_recent_activity"

    if takeover_reason:
        return {
            "is_leader": True,
            "leader_device_id": ch_device_id,
            "leader_host": ch_host,
            "fencing_token": prev_fence + 1,
            "leader_since_ms": now,
            "handoff_reason": takeover_reason,
            "challenger_idle_sec": ch_idle_sec,
            "challenger_session_locked": ch_locked,
            "challenger_last_active_ms": ch_last_active_ms,
        }

    return {
        "is_leader": False,
        "leader_device_id": inc_device_id,
        "leader_host": inc_host,
        "fencing_token": prev_fence or 1,
        "leader_since_ms": int(last_transfer_ms),
        "handoff_reason": "incumbent_retained",
        "challenger_idle_sec": ch_idle_sec,
        "challenger_session_locked": ch_locked,
        "challenger_last_active_ms": ch_last_active_ms,
    }


def _invalidate_shared_watcher_caches() -> None:
    with _FIRED_SCHED_LOCK:
        _FIRED_SCHED_CACHE["ts"] = 0.0
    with _PROACTIVE_FIRED_LOCK:
        _PROACTIVE_FIRED_CACHE["ts"] = 0.0
    with _MAINT_WATERMARKS_LOCK:
        _MAINT_WATERMARKS_CACHE["ts"] = 0.0


def _load_remote_proactive_fired_ids(cache_ttl_sec: float = 30.0) -> Dict[str, float]:
    """Legge (con cache breve, fail-open) gli ID eventi proattivi già gestiti su KV/DO."""
    now = time.time()
    with _PROACTIVE_FIRED_LOCK:
        if cache_ttl_sec > 0 and (now - float(_PROACTIVE_FIRED_CACHE.get("ts") or 0.0)) < cache_ttl_sec:
            return dict(_PROACTIVE_FIRED_CACHE.get("items") or {})
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_get"):
            return {}
        kv_res = email_tool.bridge_kv_get(key=KV_PROACTIVE_FIRED_KEY, timeout=4)
        val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
        raw_items = (val or {}).get("items") if isinstance(val, dict) else None
        cleaned: Dict[str, float] = {}
        cutoff = now - 7.0 * 86400.0
        if isinstance(raw_items, dict):
            for k, v in raw_items.items():
                try:
                    ts_v = float(v.get("ts") if isinstance(v, dict) else v)
                except (TypeError, ValueError):
                    ts_v = now
                if k and ts_v >= cutoff:
                    cleaned[str(k)] = ts_v
        with _PROACTIVE_FIRED_LOCK:
            _PROACTIVE_FIRED_CACHE["ts"] = now
            _PROACTIVE_FIRED_CACHE["items"] = dict(cleaned)
        return cleaned
    except Exception:
        return {}


def _mark_remote_proactive_fired_id(event_key: str, owner: str = "local_pc") -> bool:
    """Registra su KV/DO (TTL 7gg, cap 300) un evento proattivo già emesso."""
    clean_id = str(event_key or "").strip()
    if not clean_id:
        return False
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_put"):
            return False
        now = time.time()
        existing = _load_remote_proactive_fired_ids(cache_ttl_sec=0.0)
        existing[clean_id] = now
        if len(existing) > 300:
            sorted_items = sorted(existing.items(), key=lambda kv: kv[1], reverse=True)[:300]
            existing = dict(sorted_items)
        res = email_tool.bridge_kv_put(
            key=KV_PROACTIVE_FIRED_KEY,
            value={"updated_at": now, "owner": str(owner or "local_pc"), "items": existing},
            ttl_sec=7 * 86400,
            timeout=4,
        )
        if isinstance(res, dict) and res.get("ok"):
            with _PROACTIVE_FIRED_LOCK:
                _PROACTIVE_FIRED_CACHE["ts"] = now
                _PROACTIVE_FIRED_CACHE["items"] = dict(existing)
            return True
    except Exception:
        pass
    return False


def _load_maintenance_watermarks(cache_ttl_sec: float = 60.0) -> Dict[str, Any]:
    """Legge (fail-open) i watermark condivisi di memory_digest e auto_optimizer."""
    now = time.time()
    with _MAINT_WATERMARKS_LOCK:
        if cache_ttl_sec > 0 and (now - float(_MAINT_WATERMARKS_CACHE.get("ts") or 0.0)) < cache_ttl_sec:
            return dict(_MAINT_WATERMARKS_CACHE.get("data") or {})
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_get"):
            return {}
        kv_res = email_tool.bridge_kv_get(key=KV_MAINTENANCE_WATERMARKS_KEY, timeout=4)
        val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
        cleaned = dict(val) if isinstance(val, dict) else {}
        with _MAINT_WATERMARKS_LOCK:
            _MAINT_WATERMARKS_CACHE["ts"] = now
            _MAINT_WATERMARKS_CACHE["data"] = dict(cleaned)
        return cleaned
    except Exception:
        return {}


def _update_maintenance_watermarks(patch: Dict[str, Any]) -> bool:
    """Aggiorna (merge shallow, fail-open) i watermark condivisi su KV/DO."""
    if not isinstance(patch, dict) or not patch:
        return False
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_put"):
            return False
        cur = _load_maintenance_watermarks(cache_ttl_sec=0.0)
        cur.update(patch)
        cur["updated_at"] = round(time.time(), 3)
        res = email_tool.bridge_kv_put(
            key=KV_MAINTENANCE_WATERMARKS_KEY,
            value=cur,
            ttl_sec=7 * 86400,
            timeout=4,
        )
        if isinstance(res, dict) and res.get("ok"):
            with _MAINT_WATERMARKS_LOCK:
                _MAINT_WATERMARKS_CACHE["ts"] = time.time()
                _MAINT_WATERMARKS_CACHE["data"] = dict(cur)
            return True
    except Exception:
        pass
    return False


def _sync_shared_email_cursors_from_kv(store: WatcherStateStore) -> bool:
    """Sincronizza i cursori IMAP multi-account da KV/DO condiviso (`watcher_email_cursors`) in modo monotonico."""
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_get"):
            return False
        kv_res = email_tool.bridge_kv_get(key=KV_EMAIL_CURSORS_KEY, timeout=4)
        val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
        if not isinstance(val, dict):
            return False
        cursors = val.get("cursors")
        if not isinstance(cursors, list):
            return False
        updated = False
        for item in cursors:
            if not isinstance(item, dict):
                continue
            c_acc = str(item.get("account") or "").strip()
            c_fld = str(item.get("folder") or "INBOX").strip()
            c_uv = str(item.get("uidvalidity") or "").strip()
            c_uid = item.get("last_uid")
            if not (c_acc and c_fld and c_uv):
                continue
            if not isinstance(c_uid, int) or isinstance(c_uid, bool) or c_uid <= 0:
                continue
            cur = store.get_cursor(c_acc, c_fld)
            if cur is None or (str(cur[0]) == c_uv and int(c_uid) > int(cur[1])):
                store.set_cursor(c_acc, c_fld, c_uv, int(c_uid))
                updated = True
        return updated
    except Exception:
        return False


def _publish_shared_email_cursors_to_kv(store: WatcherStateStore, rules_cfg: Dict[str, Any]) -> bool:
    """Pubblica su KV/DO (`watcher_email_cursors`) i cursori IMAP multi-account con merge monotonico."""
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_get") or not hasattr(email_tool, "bridge_kv_put"):
            return False
        meta = _collect_local_cursor_meta(store, rules_cfg)
        local_list: List[Dict[str, Any]] = []
        raw_multi = meta.get("email_cursors")
        if isinstance(raw_multi, list) and raw_multi:
            local_list = [dict(x) for x in raw_multi if isinstance(x, dict)]
        elif meta.get("email_account") and meta.get("email_uidvalidity") and meta.get("email_last_uid"):
            local_list = [
                {
                    "account": str(meta["email_account"]),
                    "folder": str(meta.get("email_folder") or "INBOX"),
                    "uidvalidity": str(meta["email_uidvalidity"]),
                    "last_uid": int(meta["email_last_uid"]),
                }
            ]
        if not local_list:
            return False

        merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
        try:
            kv_res = email_tool.bridge_kv_get(key=KV_EMAIL_CURSORS_KEY, timeout=4)
            val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
            if isinstance(val, dict) and isinstance(val.get("cursors"), list):
                for item in val["cursors"]:
                    if not isinstance(item, dict):
                        continue
                    k_acc = str(item.get("account") or "").strip()
                    k_fld = str(item.get("folder") or "INBOX").strip()
                    k_uv = str(item.get("uidvalidity") or "").strip()
                    k_uid = item.get("last_uid")
                    if k_acc and k_uv and isinstance(k_uid, int) and not isinstance(k_uid, bool) and k_uid > 0:
                        merged[(k_acc, k_fld)] = {
                            "account": k_acc,
                            "folder": k_fld,
                            "uidvalidity": k_uv,
                            "last_uid": int(k_uid),
                        }
        except Exception:
            pass

        changed = False
        for item in local_list:
            k_acc = str(item.get("account") or "").strip()
            k_fld = str(item.get("folder") or "INBOX").strip()
            k_uv = str(item.get("uidvalidity") or "").strip()
            k_uid = item.get("last_uid")
            if not (k_acc and k_uv and isinstance(k_uid, int) and not isinstance(k_uid, bool) and k_uid > 0):
                continue
            prev = merged.get((k_acc, k_fld))
            if prev is None or str(prev["uidvalidity"]) != k_uv or int(k_uid) > int(prev["last_uid"]):
                merged[(k_acc, k_fld)] = {
                    "account": k_acc,
                    "folder": k_fld,
                    "uidvalidity": k_uv,
                    "last_uid": int(k_uid),
                }
                changed = True

        if not changed:
            return True

        res = email_tool.bridge_kv_put(
            key=KV_EMAIL_CURSORS_KEY,
            value={"updated_at": round(time.time(), 3), "cursors": list(merged.values())},
            ttl_sec=7 * 86400,
            timeout=4,
        )
        return bool(isinstance(res, dict) and res.get("ok"))
    except Exception:
        return False


def _negotiate_local_pc_leadership(
    machine_identity: Dict[str, str],
    activity: Dict[str, Any],
    ttl_sec: int,
    meta: Dict[str, Any],
    *,
    current_is_leader: bool = True,
    force_takeover: bool = False,
) -> Dict[str, Any]:
    """Negozia la leadership `local_pc` su Cloudflare Worker v2.5.0 (atomico) o fallback v2.4.0 (`local_pc_leader`)."""
    dev_id = str(machine_identity.get("device_id") or "").strip()
    host = str(machine_identity.get("hostname") or socket.gethostname() or "").strip()[:120]
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_presence_heartbeat"):
            return {"ok": True, "is_leader": True, "kv_configured": False, "mode": "standalone"}

        res = email_tool.bridge_presence_heartbeat(
            owner="local_pc",
            ttl_sec=ttl_sec,
            meta=meta,
            device_id=dev_id,
            idle_sec=int(activity.get("idle_sec") or 0),
            session_locked=bool(activity.get("session_locked") is True),
            last_active_ms=int(activity.get("last_active_ms") or int(time.time() * 1000)),
            force_takeover=bool(force_takeover),
        )
    except Exception as exc:
        return {
            "ok": False,
            "is_leader": bool(current_is_leader),
            "kept_previous": True,
            "error": str(exc),
        }

    if not isinstance(res, dict):
        return {
            "ok": False,
            "is_leader": bool(current_is_leader),
            "kept_previous": True,
            "error": "invalid_presence_response",
        }
    if res.get("configured") is False:
        return {
            "ok": True,
            "is_leader": True,
            "configured": False,
            "kv_configured": False,
            "mode": "standalone",
        }
    if not res.get("ok"):
        return {
            "ok": False,
            "is_leader": bool(current_is_leader),
            "kept_previous": True,
            "kv_configured": res.get("kv_configured"),
            "error": str(res.get("error") or "heartbeat_failed"),
        }
    if res.get("kv_configured") is False:
        return {
            "ok": True,
            "is_leader": True,
            "configured": bool(res.get("configured", True)),
            "kv_configured": False,
            "mode": "standalone",
        }

    # Worker v2.5.0+: arbitraggio atomico lato server (DO SQLite / KV)
    if int(res.get("protocol_version") or 0) >= 2:
        return {
            "ok": True,
            "kv_configured": True,
            "protocol_version": int(res.get("protocol_version") or 2),
            "mode": "worker_v2_atomic",
            "is_leader": bool(res.get("is_leader", True)),
            "leader_device_id": str(res.get("leader_device_id") or dev_id),
            "leader_host": str(res.get("leader_host") or host),
            "fencing_token": int(res.get("fencing_token") or 0),
            "handoff_reason": str(res.get("handoff_reason") or ""),
            "updated_at": res.get("updated_at"),
            "expires_at": res.get("expires_at"),
            "meta": res.get("meta") if isinstance(res.get("meta"), dict) else {},
        }

    # Fallback automatico per Worker v2.4.0 legacy via chiave dedicata `local_pc_leader`
    now_ms = int(time.time() * 1000)
    existing_leader: Optional[Dict[str, Any]] = None
    try:
        import email_tool  # type: ignore

        if hasattr(email_tool, "bridge_kv_get"):
            kv_res = email_tool.bridge_kv_get(key=KV_LEGACY_LEADER_KEY, timeout=4)
            val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
            if isinstance(val, dict):
                existing_leader = val
    except Exception:
        existing_leader = None

    challenger = {
        "device_id": dev_id,
        "host": host,
        "idle_sec": int(activity.get("idle_sec") or 0),
        "session_locked": bool(activity.get("session_locked") is True),
        "last_active_ms": int(activity.get("last_active_ms") or now_ms),
        "force_takeover": bool(force_takeover),
        "meta": meta,
    }
    arb = evaluate_local_pc_arbitration(existing_leader, challenger, now_ms=now_ms)
    updated_at_iso = datetime.datetime.fromtimestamp(now_ms / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    expires_at_iso = datetime.datetime.fromtimestamp((now_ms + ttl_sec * 1000) / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    if arb["is_leader"]:
        new_rec = {
            "device_id": dev_id,
            "host": host,
            "idle_sec": arb["challenger_idle_sec"],
            "session_locked": arb["challenger_session_locked"],
            "last_active_ms": arb["challenger_last_active_ms"],
            "fencing_token": arb["fencing_token"],
            "leader_since_ms": arb["leader_since_ms"],
            "updated_at": updated_at_iso,
            "expires_at": expires_at_iso,
            "released": False,
            "meta": meta,
        }
        try:
            import email_tool  # type: ignore

            if hasattr(email_tool, "bridge_kv_put"):
                email_tool.bridge_kv_put(
                    key=KV_LEGACY_LEADER_KEY,
                    value=new_rec,
                    ttl_sec=max(120, min(7 * 86400, ttl_sec + 3600)),
                    timeout=4,
                )
        except Exception:
            pass

    return {
        "ok": True,
        "kv_configured": True,
        "protocol_version": 1,
        "mode": "legacy_kv_fallback",
        "is_leader": bool(arb["is_leader"]),
        "leader_device_id": str(arb["leader_device_id"]),
        "leader_host": str(arb["leader_host"]),
        "fencing_token": int(arb["fencing_token"]),
        "handoff_reason": str(arb["handoff_reason"]),
        "updated_at": updated_at_iso if arb["is_leader"] else (existing_leader or {}).get("updated_at"),
        "expires_at": expires_at_iso if arb["is_leader"] else (existing_leader or {}).get("expires_at"),
        "meta": meta if arb["is_leader"] else ((existing_leader or {}).get("meta") if isinstance((existing_leader or {}).get("meta"), dict) else {}),
    }


def _release_local_pc_leadership(
    machine_identity: Dict[str, str],
    meta: Dict[str, Any],
    *,
    current_is_leader: bool = True,
    protocol_version: int = 0,
) -> Dict[str, Any]:
    """Rilascia `presence:local_pc` SOLO se questa macchina è il Leader corrente."""
    if not current_is_leader:
        return {"ok": True, "released": False, "skipped_standby": True}
    dev_id = str(machine_identity.get("device_id") or "").strip()
    try:
        import email_tool  # type: ignore

        if protocol_version < 2 and hasattr(email_tool, "bridge_kv_get"):
            try:
                kv_res = email_tool.bridge_kv_get(key=KV_LEGACY_LEADER_KEY, timeout=4)
                val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
                if isinstance(val, dict):
                    exp_ms = _parse_iso_to_epoch_ms(val.get("expires_at"))
                    now_ms = int(time.time() * 1000)
                    active_other = (
                        val.get("released") is not True
                        and exp_ms is not None
                        and exp_ms > now_ms
                        and str(val.get("device_id") or "").strip()
                        and str(val.get("device_id") or "").strip() != dev_id
                    )
                    if active_other:
                        return {
                            "ok": True,
                            "released": False,
                            "skipped_not_leader": True,
                            "leader_device_id": str(val.get("device_id") or ""),
                        }
                    if hasattr(email_tool, "bridge_kv_put"):
                        rel_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                        email_tool.bridge_kv_put(
                            key=KV_LEGACY_LEADER_KEY,
                            value={
                                **val,
                                "released": True,
                                "updated_at": rel_iso,
                                "expires_at": rel_iso,
                                "meta": meta,
                            },
                            ttl_sec=86400,
                            timeout=4,
                        )
            except Exception:
                pass

        return email_tool.bridge_presence_release(owner="local_pc", meta=meta, device_id=dev_id)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def check_agent_runtime_ready(force: bool = False, cache_ttl_sec: float = 15.0) -> Dict[str, Any]:
    """Verifica rapida (cached) che Antigravity LS/agentapi e la connettività internet siano pronti."""
    now = time.time()
    if not force and cache_ttl_sec > 0:
        with _RUNTIME_READY_LOCK:
            cached = _RUNTIME_READY_CACHE.get("res")
            if isinstance(cached, dict) and (now - float(_RUNTIME_READY_CACHE.get("ts") or 0.0)) < cache_ttl_sec:
                return dict(cached)

    ls_ready = False
    ls_reason = ""
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    if ls_addr:
        host_port = ls_addr.replace("http://", "").replace("https://", "").split("/", 1)[0]
        if ":" in host_port:
            h, p_str = host_port.rsplit(":", 1)
            try:
                with socket.create_connection((h, int(p_str)), timeout=1.5):
                    ls_ready = True
            except OSError as exc:
                ls_reason = f"ls_unreachable:{exc}"
        else:
            ls_ready = True
    elif wakeup_adapter.has_agentapi_runtime():
        ls_ready = True
    else:
        ls_reason = "no_ls_env"

    online = False
    net_reason = ""
    for target_host, target_port in (("1.1.1.1", 443), ("generativelanguage.googleapis.com", 443)):
        try:
            with socket.create_connection((target_host, target_port), timeout=2.0):
                online = True
                break
        except OSError as exc:
            net_reason = f"offline:{exc}"

    ok = bool(ls_ready and online)
    reason = "ok" if ok else (net_reason if not online else (ls_reason or "ls_not_ready"))
    res = {"ok": ok, "online": online, "ls_ready": ls_ready, "reason": reason}
    with _RUNTIME_READY_LOCK:
        _RUNTIME_READY_CACHE["ts"] = now
        _RUNTIME_READY_CACHE["res"] = dict(res)
    return res


def _update_todo_execution_state(user_root: Path, task_id: str, execution_state: str) -> bool:
    """Aggiorna solo execution_state su todo_backlog.json (best-effort, preserva ricorrenze scheduled)."""
    clean_tid = str(task_id or "").strip()
    if not clean_tid:
        return False
    try:
        import todo_manager  # type: ignore

        prov = todo_manager.get_provider(user_root=user_root)
        if not hasattr(prov, "update_item"):
            return False
        existing_items = prov.list_items(status_filter="all") if hasattr(prov, "list_items") else []
        existing = next((it for it in existing_items if it.get("id") == clean_tid or it.get("ref") == clean_tid), None)
        if isinstance(existing, dict) and str(existing.get("recurrence") or "").strip() and str(existing.get("execution_state") or "").strip().lower() == "scheduled":
            return False
        prov.update_item(clean_tid, {"execution_state": str(execution_state)}, sync_remote_snapshot=False)
        return True
    except Exception:
        return False


def _make_remote_telegram_callback(
    store: WatcherStateStore,
    user_root: Path,
    bridge_state_dir: Optional[Path] = None,
    dry_run: bool = False,
) -> Any:
    """Factory riutilizzabile per accodare su Telegram eventi notify_and_wakeup in modalità --remote-telegram."""
    def _remote_tg_cb(ev_id: int) -> None:
        ev_row = store.get_event(int(ev_id))
        if not ev_row:
            evs = store.recent_events(unread_only=False, limit=60)
            ev_row = next((it for it in evs if int(it.get("id") or 0) == int(ev_id)), None)
        if not ev_row:
            return
        if str(ev_row.get("source") or "").strip().lower() in (
            "scheduled_task",
            "calendar",
            "proactive_digest",
            "stale_followup",
            "mailing_list_digest",
        ):
            ev_obj = _build_proactive_telegram_event(ev_row, user_root=user_root)
        else:
            ev_obj = _build_proactive_email_event(ev_row, user_root=user_root)
        q_res = _enqueue_telegram_bridge_event(ev_obj, bridge_state_dir=bridge_state_dir)
        store.update_wakeup_status(ev_id, "queued_telegram")
        store.update_event_payload(
            ev_id,
            {"ai_backend": "telegram_bridge", "telegram_queue_event_id": q_res["event_id"]},
        )
        store.record_wakeup(
            "telegram_bridge",
            str(ev_row.get("rule_id") or ""),
            str(ev_row.get("title") or ""),
            ok=True,
            dry_run=dry_run,
            detail=str(q_res.get("event_id") or ""),
        )
        if str(ev_row.get("source") or "").strip().lower() == "scheduled_task" and not dry_run:
            ext_id = str(ev_row.get("external_id") or "").strip()
            if ext_id:
                threading.Thread(
                    target=_mark_remote_fired_scheduled_id,
                    args=(ext_id, "remote_vm"),
                    daemon=True,
                ).start()
    return _remote_tg_cb


def _get_toast_snooze_minutes(rules_cfg: Optional[Dict[str, Any]] = None) -> int:
    pro = (rules_cfg or {}).get("proactive") if isinstance(rules_cfg, dict) else {}
    raw = (pro or {}).get("toast_snooze_minutes") if isinstance(pro, dict) else 10
    try:
        return max(1, min(240, int(raw if raw is not None else 10)))
    except (TypeError, ValueError):
        return 10


def _build_event_toast_buttons(
    primary_label: str,
    event_url: Optional[str],
    event_id: Optional[int],
    rules_cfg: Optional[Dict[str, Any]] = None,
) -> Optional[List[Dict[str, str]]]:
    btns: List[Dict[str, str]] = []
    if event_url:
        btns.append({"label": primary_label, "url": event_url})
    if event_id is not None:
        try:
            ev_i = int(event_id)
            if ev_i > 0:
                mins = _get_toast_snooze_minutes(rules_cfg)
                btns.append({
                    "label": f"Postponi ({mins} min)",
                    "url": win_notify.build_toast_snooze_uri(ev_i, mins),
                })
                btns.append({
                    "label": "Letto",
                    "url": win_notify.build_toast_ack_uri(ev_i),
                })
        except (TypeError, ValueError):
            pass
    return btns or None


def _format_telegram_concise_style_hint(snooze_mins: int = 10) -> str:
    _ = snooze_mins
    return (
        " Invia un messaggio breve, asciutto e conclusivo: NON proporre di gestirlo qui "
        "né di posticiparlo di 10 minuti (su Telegram l'utente risponde solo se vuole)."
    )


_format_telegram_snooze_options_hint = _format_telegram_concise_style_hint


def _format_direct_telegram_reminder_text(ev_row: Dict[str, Any]) -> str:
    """Formatta un promemoria Telegram pulito e asciutto (0 token, zero footer superfluo)."""
    payload = ev_row.get("payload") or {}
    sig = payload.get("signal") or {}
    meta = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
    expired = bool(meta.get("expired_catchup"))
    trigger_raw = str(meta.get("trigger_at") or "").strip()
    hhmm = ""
    if trigger_raw:
        m_t = re.search(r"[T ](\d{2}:\d{2})", trigger_raw)
        if m_t:
            hhmm = m_t.group(1)

    if expired:
        header = f"🔔 **Promemoria scaduto ({hhmm})**" if hhmm else "🔔 **Promemoria scaduto**"
    elif hhmm:
        header = f"🔔 **Promemoria delle {hhmm}**"
    else:
        header = "🔔 **Promemoria**"

    raw_title = str(sig.get("subject") or ev_row.get("title") or "").strip()
    for pref in ("Promemoria scaduto:", "Promemoria:"):
        if raw_title.lower().startswith(pref.lower()):
            raw_title = raw_title[len(pref):].strip()

    body = str(sig.get("body_snippet") or "").strip()
    if body.lower().startswith("previsto per "):
        body = ""

    lines = [header]
    if raw_title:
        lines.append("")
        lines.append(raw_title)
    if body and body.lower() != raw_title.lower():
        if not raw_title:
            lines.append("")
        lines.append(body)
    return "\n".join(lines).strip()


_TG_NETWORK_ERROR_MARKERS = (
    "temporary failure in name resolution",
    "name or service not known",
    "nodename nor servname",
    "getaddrinfo failed",
    "network is unreachable",
    "connection refused",
    "connection reset",
    "timed out",
)


def _is_telegram_network_error(exc: BaseException) -> bool:
    import urllib.error as _ue

    if isinstance(exc, _ue.HTTPError):
        return False
    if isinstance(exc, (_ue.URLError, socket.gaierror, TimeoutError, ConnectionError, OSError)):
        return True
    msg = str(exc or "").strip().lower()
    return any(marker in msg for marker in _TG_NETWORK_ERROR_MARKERS)


def _send_direct_telegram_notify_only(
    ev_row: Dict[str, Any],
    user_root: Path,
    *,
    bridge_state_dir: Optional[Path] = None,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """Invia direttamente su Telegram (--bot manager) un remind_only a 0 token e lo registra in session_handover.json."""
    had_network_error = False
    try:
        import telegram_bridge as tb  # type: ignore

        chat_ids = _resolve_manager_chat_ids(user_root=user_root)
        if not chat_ids:
            return {"ok": False, "error": "no_manager_chat_ids", "network_error": False}
        token = tb.resolve_bot_token(bot_role="manager", user_root=user_root) or tb.resolve_bot_token(
            bot_role="assistant", user_root=user_root
        )
        if not token:
            return {"ok": False, "error": "no_bot_token", "network_error": False}

        raw_text = _format_direct_telegram_reminder_text(ev_row)
        html_text = tb._markdown_to_telegram_html(raw_text) if hasattr(tb, "_markdown_to_telegram_html") else raw_text
        state_dir = tb.get_state_dir(str(bridge_state_dir) if bridge_state_dir else None)
        data_dir = tb.get_data_dir(state_dir) if hasattr(tb, "get_data_dir") else state_dir
        sent = 0
        last_err = ""
        for cid in chat_ids:
            try:
                resp = tb.telegram_api_call(
                    token,
                    "sendMessage",
                    {"chat_id": str(cid), "text": html_text, "parse_mode": "HTML"},
                    timeout=10,
                )
                if resp.get("ok"):
                    sent += 1
                    try:
                        if hasattr(tb, "append_session_handover"):
                            tb.append_session_handover(
                                data_dir,
                                direction="out",
                                chat_id=str(cid),
                                bot_role="manager",
                                sender="BackOffice Manager",
                                text=raw_text,
                            )
                    except Exception:
                        pass
            except Exception as exc:
                last_err = str(exc)
                if _is_telegram_network_error(exc):
                    had_network_error = True
        return {
            "ok": sent > 0,
            "sent": sent,
            "text": raw_text,
            "error": last_err,
            "network_error": (sent == 0 and had_network_error),
        }
    except Exception as exc:
        if _is_telegram_network_error(exc):
            had_network_error = True
        if logger:
            logger.warning("Invio diretto Telegram remind_only fallito: %s", exc)
        return {"ok": False, "error": str(exc), "network_error": had_network_error}


def _retry_deferred_telegram_direct_events(
    user_root: Path,
    store: WatcherStateStore,
    *,
    remote_fired_ids: set[str],
    bridge_state_dir: Optional[Path] = None,
    logger: Optional[logging.Logger] = None,
    max_age_hours: float = 48.0,
) -> int:
    """Ritenta l'invio diretto 0-token dei `remind_only` rimandati per errore di rete/DNS."""
    cutoff_iso = (datetime.datetime.now() - datetime.timedelta(hours=max(1.0, float(max_age_hours)))).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    rows: List[Dict[str, Any]] = []
    try:
        with store._connect() as conn:
            raw_rows = conn.execute(
                """
                SELECT id FROM events
                WHERE source = 'scheduled_task'
                  AND wakeup_status = 'deferred_telegram_offline'
                  AND created_at >= ?
                ORDER BY id ASC
                LIMIT 20
                """,
                (cutoff_iso,),
            ).fetchall()
        for rr in raw_rows:
            ev_obj = store.get_event(int(rr["id"]))
            if ev_obj:
                rows.append(ev_obj)
    except Exception:
        return 0

    if not rows:
        return 0

    retried_ok = 0
    for ev_row in rows:
        ev_id = int(ev_row["id"])
        ext_id = str(ev_row.get("external_id") or "").strip()
        if ext_id and ext_id in remote_fired_ids:
            try:
                store.mark_read(ev_id)
                store.update_wakeup_status(ev_id, "handled_remote")
            except Exception:
                pass
            continue
        d_res = _send_direct_telegram_notify_only(
            ev_row,
            user_root=user_root,
            bridge_state_dir=bridge_state_dir,
            logger=logger,
        )
        if d_res.get("ok"):
            store.update_wakeup_status(ev_id, "sent_telegram_direct")
            store.update_event_payload(
                ev_id,
                {"ai_backend": "telegram_direct", "telegram_direct_sent": int(d_res.get("sent") or 1), "deferred_retried_at": time.time()},
            )
            if ext_id:
                threading.Thread(
                    target=_mark_remote_fired_scheduled_id,
                    args=(ext_id, "remote_vm"),
                    daemon=True,
                ).start()
            retried_ok += 1
        elif d_res.get("network_error"):
            break
    return retried_ok


def _sync_snoozed_toasts_to_kv(store: WatcherStateStore, logger: Optional[logging.Logger] = None) -> bool:
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_put"):
            return False
        pending = store.pending_snoozed_toasts()
        compact = [
            {
                "snooze_key": str(it.get("snooze_key") or ""),
                "event_id": it.get("event_id"),
                "title": str(it.get("title") or "")[:160],
                "body": str(it.get("body") or "")[:300],
                "body2": str(it.get("body2") or "")[:200],
                "rule_id": str(it.get("rule_id") or ""),
                "due_at": str(it.get("due_at") or ""),
                "due_epoch": float(it.get("due_epoch") or 0.0),
                "minutes": int(it.get("minutes") or 10),
            }
            for it in pending[:30]
        ]
        res = email_tool.bridge_kv_put(
            key=KV_SNOOZED_NOTIFICATIONS_KEY,
            value={"updated_at": time.time(), "items": compact},
            ttl_sec=86400,
            timeout=4,
        )
        return bool(isinstance(res, dict) and res.get("ok"))
    except Exception as exc:
        if logger:
            logger.debug("Sync KV snoozed_notifications saltato: %s", exc)
        return False


def _send_snoozed_notification_via_telegram(
    item: Dict[str, Any],
    user_root: Path,
    snooze_minutes: int = 10,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """Invia su Telegram (--bot manager) un avviso posticipato proponendo le due opzioni testuali."""
    try:
        import telegram_bridge as tb  # type: ignore

        chat_ids = _resolve_manager_chat_ids(user_root=user_root)
        if not chat_ids:
            return {"ok": False, "error": "no_manager_chat_ids"}
        token = tb.resolve_bot_token(bot_role="manager", user_root=user_root) or tb.resolve_bot_token(
            bot_role="assistant", user_root=user_root
        )
        if not token:
            return {"ok": False, "error": "no_bot_token"}
        title = str(item.get("title") or "Avviso Back-Office").strip()
        body = str(item.get("body") or "").strip()
        lines = [f"🔔 **Promemoria**: {title}"]
        if body:
            lines.append(body)
        raw_text = "\n".join(lines)
        html_text = tb._markdown_to_telegram_html(raw_text) if hasattr(tb, "_markdown_to_telegram_html") else raw_text
        sent = 0
        last_err = ""
        for cid in chat_ids:
            try:
                resp = tb.telegram_api_call(
                    token,
                    "sendMessage",
                    {"chat_id": str(cid), "text": html_text, "parse_mode": "HTML"},
                    timeout=10,
                )
                if resp.get("ok"):
                    sent += 1
                    try:
                        if hasattr(tb, "append_session_handover"):
                            tb.append_session_handover(
                                tb.get_state_dir(),
                                direction="out",
                                chat_id=str(cid),
                                bot_role="manager",
                                sender="BackOffice Manager",
                                text=raw_text,
                            )
                    except Exception:
                        pass
            except Exception as exc:
                last_err = str(exc)
        return {"ok": sent > 0, "sent": sent, "error": last_err}
    except Exception as exc:
        if logger:
            logger.warning("Invio snooze su Telegram fallito: %s", exc)
        return {"ok": False, "error": str(exc)}


def _snooze_event_toast(
    user_root: Path,
    store: WatcherStateStore,
    event_id: int,
    minutes: Optional[int] = None,
    logger: Optional[logging.Logger] = None,
    sync_kv: bool = True,
) -> Dict[str, Any]:
    """Posticipa un avviso Toast lasciando l'evento 'unread' ma nascondendolo dal badge attivo fino a scadenza."""
    ev = store.get_event(int(event_id))
    if not ev:
        return {"ok": False, "error": "evento_non_trovato"}
    if str(ev.get("status") or "").strip().lower() == "read" or str(ev.get("action") or "").strip().lower() in ("discard", "merged"):
        return {"ok": False, "error": "evento_gia_gestito"}
    cfg_now = load_watcher_rules(get_rules_path(user_root))
    mins = max(1, min(240, int(minutes))) if minutes is not None else _get_toast_snooze_minutes(cfg_now)
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    sig = payload.get("signal") if isinstance(payload.get("signal"), dict) else {}
    last_toast = payload.get("last_toast") if isinstance(payload.get("last_toast"), dict) else {}
    base_ui = resolve_active_ui_url(user_root) or str(ev.get("launch_url") or "")
    ev_url = str(last_toast.get("launch_url") or "").strip() or (f"{base_ui.rstrip('/')}/?event={int(event_id)}" if base_ui else "")
    title = str(last_toast.get("title") or payload.get("notification_title") or ev.get("title") or "Avviso Back-Office")
    body = str(last_toast.get("body") or sig.get("body_snippet") or sig.get("subject") or "")[:240]
    body2 = str(last_toast.get("body2") or "")
    orig_btns = last_toast.get("buttons") if isinstance(last_toast.get("buttons"), list) else []
    primary_lbl = str((orig_btns[0] if orig_btns and isinstance(orig_btns[0], dict) else {}).get("label") or "Apri avviso")
    buttons = _build_event_toast_buttons(primary_lbl, ev_url or None, int(event_id), rules_cfg={"proactive": {"toast_snooze_minutes": mins}}) or []
    rec = store.schedule_toast_snooze(
        event_id=int(event_id),
        title=title,
        body=body,
        body2=body2,
        launch_url=ev_url,
        buttons=buttons,
        rule_id=str(ev.get("rule_id") or ""),
        minutes=mins,
    )
    if sync_kv:
        _sync_snoozed_toasts_to_kv(store, logger=logger)
    if logger:
        logger.info("Toast posticipato: event_id=%s minutes=%s due_at=%s", event_id, mins, rec.get("due_at"))
    return {"ok": True, "snooze": rec, "unread_count": store.unread_count()}


def _ack_event_toast(
    user_root: Path,
    store: WatcherStateStore,
    event_id: int,
    logger: Optional[logging.Logger] = None,
    sync_kv: bool = True,
) -> Dict[str, Any]:
    """Segna come letto un avviso Toast senza aprirlo (cancella eventuali snooze e aggiorna il contatore)."""
    ev = store.get_event(int(event_id))
    if not ev:
        return {"ok": False, "error": "evento_non_trovato"}
    store.mark_read(int(event_id))
    if sync_kv:
        _sync_snoozed_toasts_to_kv(store, logger=logger)
    unread = store.unread_count()
    if logger:
        logger.info("Toast segnato come letto: event_id=%s unread_count=%s", event_id, unread)
    return {"ok": True, "event_id": int(event_id), "status": "read", "unread_count": unread}


def _process_due_snoozed_toasts(
    user_root: Path,
    store: WatcherStateStore,
    rules_cfg: Dict[str, Any],
    logger: logging.Logger,
    *,
    dry_run: bool = False,
    presence_paused: bool = False,
    remote_telegram: bool = False,
    bridge_state_dir: Optional[Path] = None,
    send_tg_fn: Optional[Any] = None,
    now_epoch: Optional[float] = None,
) -> Dict[str, Any]:
    """Elabora gli avvisi posticipati scaduti: ri-notifica su Windows oppure su Telegram se il ponte è su Telegram."""
    snooze_mins = _get_toast_snooze_minutes(rules_cfg)
    fired_win = 0
    fired_tg = 0
    cancelled = 0
    mute_state = get_mute_state(user_root, check_kv=not dry_run, now_epoch=now_epoch)
    muted_now = bool(mute_state.get("muted"))
    quiet_now = is_quiet_hours(rules_cfg)
    push_suppressed = bool(muted_now or quiet_now)

    if not remote_telegram:
        due_items = store.due_snoozed_toasts(now_epoch=now_epoch)
        if not due_items:
            return {"ok": True, "fired_windows": 0, "fired_telegram": 0, "cancelled": 0}
        for item in due_items:
            sid = int(item["id"])
            ev_id = item.get("event_id")
            if ev_id is not None:
                ev = store.get_event(int(ev_id))
                if not ev or str(ev.get("status") or "").strip().lower() == "read" or str(ev.get("action") or "").strip().lower() in ("discard", "merged"):
                    store.mark_snoozed_toast_status(sid, "cancelled")
                    cancelled += 1
                    continue
            if push_suppressed:
                store.mark_snoozed_toast_status(sid, "muted" if muted_now else "cancelled")
                cancelled += 1
                continue
            if presence_paused:
                if not dry_run:
                    if callable(send_tg_fn):
                        send_tg_fn(item, snooze_mins)
                    else:
                        _send_snoozed_notification_via_telegram(item, user_root=user_root, snooze_minutes=snooze_mins, logger=logger)
                store.mark_snoozed_toast_status(sid, "fired")
                fired_tg += 1
            else:
                if not dry_run:
                    btns = item.get("buttons") if isinstance(item.get("buttons"), list) else None
                    ev_url = str(item.get("launch_url") or "") or None
                    if ev_id is not None:
                        primary_lbl = str((btns[0] if btns and isinstance(btns[0], dict) else {}).get("label") or "Apri avviso")
                        btns = _build_event_toast_buttons(primary_lbl, ev_url, int(ev_id), rules_cfg=rules_cfg)
                    t_res = win_notify.send_windows_toast(
                        title=str(item.get("title") or "Avviso Back-Office"),
                        body=str(item.get("body") or ""),
                        body2=str(item.get("body2") or "") or None,
                        launch_url=ev_url,
                        buttons=btns,
                    )
                    _log_toast_result(logger, t_res, event_id=ev_id, rule_id=item.get("rule_id"), title=str(item.get("title") or ""))
                store.mark_snoozed_toast_status(sid, "fired")
                fired_win += 1
        if (fired_win or fired_tg or cancelled) and not dry_run:
            _sync_snoozed_toasts_to_kv(store, logger=logger)
        return {"ok": True, "fired_windows": fired_win, "fired_telegram": fired_tg, "cancelled": cancelled}

    # Modalità remota Telegram: controlla eventuali snooze sincronizzati su Cloudflare KV se il PC è spento/handoff
    try:
        import email_tool  # type: ignore

        if not hasattr(email_tool, "bridge_kv_get"):
            return {"ok": True, "fired_windows": 0, "fired_telegram": 0, "cancelled": 0}
        kv_res = email_tool.bridge_kv_get(key=KV_SNOOZED_NOTIFICATIONS_KEY, timeout=4)
        val = (kv_res or {}).get("value") if isinstance(kv_res, dict) else None
        items = (val or {}).get("items") if isinstance(val, dict) else None
        if not isinstance(items, list) or not items:
            return {"ok": True, "fired_windows": 0, "fired_telegram": 0, "cancelled": 0}
        now_ep = float(now_epoch) if now_epoch is not None else time.time()
        remaining = []
        changed = False
        for it in items:
            if not isinstance(it, dict):
                continue
            s_key = str(it.get("snooze_key") or "").strip()
            due_ep = float(it.get("due_epoch") or 0.0)
            if not s_key or due_ep > now_ep:
                remaining.append(it)
                continue
            changed = True
            if store.has_event("snoozed_toast", "remote_kv", s_key):
                continue
            if push_suppressed:
                cancelled += 1
                continue
            title = str(it.get("title") or "Avviso posticipato")
            body = str(it.get("body") or "")
            it_mins = int(it.get("minutes") or snooze_mins)
            ev_id_r, _ins = store.record_event(
                source="snoozed_toast",
                account="remote_kv",
                external_id=s_key,
                title=title,
                action="notify_only",
                rule_id=str(it.get("rule_id") or "snoozed_toast"),
                status="unread",
                wakeup_status="queued_telegram",
                payload={"snooze": it},
            )
            if not dry_run:
                tg_ev = {
                    "event_id": f"proactive_snoozed_toast_{ev_id_r}_{int(time.time() * 1000)}",
                    "event": "proactive_snoozed_toast",
                    "listener_action": "forward_verbatim_to_parent_only",
                    "source": "backoffice_watcher",
                    "proactive_source": "snoozed_toast",
                    "bot_role": "manager",
                    "reply_bot_flag": "--bot manager",
                    "target_chat_ids": _resolve_manager_chat_ids(user_root=user_root),
                    "watcher_event_id": ev_id_r,
                    "action": "notify_only",
                    "rule_id": str(it.get("rule_id") or "snoozed_toast"),
                    "notification_title": f"Promemoria posticipato: {title}",
                    "title": title,
                    "body_snippet": body,
                    "prompt": (
                        f"NOTIFICA POSTICIPATA: invia subito all'utente su Telegram (--bot manager) "
                        f"questo avviso posticipato: '{title}'. Dettaglio: {body}."
                        + _format_telegram_concise_style_hint(it_mins)
                    ),
                    "summary": f"🔔 Promemoria posticipato: {title}",
                    "ts": time.time(),
                }
                _enqueue_telegram_bridge_event(tg_ev, bridge_state_dir=bridge_state_dir)
            fired_tg += 1
        if changed and not dry_run and hasattr(email_tool, "bridge_kv_put"):
            email_tool.bridge_kv_put(
                key=KV_SNOOZED_NOTIFICATIONS_KEY,
                value={"updated_at": time.time(), "items": remaining},
                ttl_sec=86400,
                timeout=4,
            )
    except Exception as exc:
        logger.debug("Controllo KV snoozed_notifications remoto saltato: %s", exc)
    return {"ok": True, "fired_windows": fired_win, "fired_telegram": fired_tg, "cancelled": cancelled}


def _build_proactive_telegram_event(
    ev: Dict[str, Any],
    user_root: Optional[Path] = None,
    snooze_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    payload = ev.get("payload") or {}
    sig = payload.get("signal") or {}
    src = str(ev.get("source") or "scheduled_task").strip().lower()
    ev_id_num = int(ev["id"])
    action = str(ev.get("action") or "notify_only")
    rule_id = str(ev.get("rule_id") or "")
    rule_name = str(payload.get("rule_name") or rule_id or "Avviso Proattivo")
    notif_title = str(payload.get("notification_title") or ev.get("title") or rule_name)
    body_snip = str(sig.get("body_snippet") or "")
    if snooze_minutes is None and user_root is not None:
        try:
            snooze_minutes = _get_toast_snooze_minutes(load_watcher_rules(get_rules_path(user_root)))
        except Exception:
            snooze_minutes = 10
    s_mins = max(1, min(240, int(snooze_minutes or 10)))
    prompt_txt = str(payload.get("prompt") or "").replace("{event_id}", str(ev_id_num))
    if not prompt_txt and action == "notify_only":
        prompt_txt = (
            f"NOTIFICA PROATTIVA ({src}): invia subito all'utente su Telegram (--bot manager) "
            f"un messaggio breve e chiaro per '{notif_title}'. Dettaglio: {body_snip}"
            + _format_telegram_concise_style_hint(s_mins)
        )
    return {
        "event_id": f"proactive_{src}_{ev_id_num}_{int(time.time() * 1000)}",
        "event": f"proactive_{src}",
        "listener_action": "forward_verbatim_to_parent_only",
        "source": "backoffice_watcher",
        "proactive_source": src,
        "bot_role": "manager",
        "reply_bot_flag": "--bot manager",
        "target_chat_ids": _resolve_manager_chat_ids(user_root=user_root),
        "watcher_event_id": ev_id_num,
        "action": action,
        "rule_id": rule_id,
        "rule_name": rule_name,
        "notification_title": notif_title,
        "title": str(ev.get("title") or notif_title),
        "body_snippet": body_snip,
        "metadata": sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {},
        "prompt": prompt_txt,
        "summary": f"🔔 {notif_title}" + (f" — {body_snip[:160]}" if body_snip else ""),
        "ts": time.time(),
    }


def _send_or_defer_toast(
    store: WatcherStateStore,
    logger: logging.Logger,
    *,
    event_id: Any,
    rule_id: Any,
    title: str,
    body: str,
    body2: Optional[str] = None,
    launch_url: Optional[str] = None,
    buttons: Optional[List[Dict[str, str]]] = None,
    defer_in_meeting: bool = False,
    meeting_active: bool = False,
) -> Dict[str, Any]:
    if event_id is not None:
        try:
            store.update_event_payload(
                int(event_id),
                {
                    "last_toast": {
                        "title": title,
                        "body": body,
                        "body2": body2 or "",
                        "launch_url": launch_url or "",
                        "buttons": list(buttons or []),
                    }
                },
            )
        except Exception:
            pass
    if defer_in_meeting and meeting_active:
        store.enqueue_deferred_toast(
            event_id=event_id,
            title=title,
            body=body,
            body2=body2 or "",
            launch_url=launch_url or "",
            buttons=buttons,
            rule_id=str(rule_id or ""),
        )
        logger.info("Toast differito per riunione in corso: event_id=%s title=%r", event_id, title)
        return {"ok": True, "deferred": True}
    t_res = win_notify.send_windows_toast(
        title=title,
        body=body,
        body2=body2,
        launch_url=launch_url,
        buttons=buttons,
    )
    _log_toast_result(logger, t_res, event_id=event_id, rule_id=rule_id, title=title)
    return t_res


def _flush_deferred_toasts(
    store: WatcherStateStore,
    logger: logging.Logger,
    center_url: str,
) -> int:
    pending = store.pending_deferred_toasts()
    if not pending:
        return 0
    active: List[Dict[str, Any]] = []
    stale_ids: List[int] = []
    for p in pending:
        ev_id = p.get("event_id")
        if ev_id is not None:
            ev = store.get_event(int(ev_id))
            if (
                not ev
                or str(ev.get("status") or "").strip().lower() != "unread"
                or str(ev.get("action") or "").strip().lower() in ("discard", "merged", "triage_queue")
            ):
                stale_ids.append(int(p["id"]))
                continue
        active.append(p)
    if stale_ids:
        store.mark_deferred_toasts_flushed(stale_ids)
        logger.info("Toast differiti saltati perché già letti/archiviati: count=%d ids=%s", len(stale_ids), stale_ids)
    if not active:
        return 0
    # Deduplica per event_id tenendo l'ultimo record; preserva quelli con event_id is None
    last_idx_by_ev: Dict[int, int] = {}
    for idx, p in enumerate(active):
        ev_id = p.get("event_id")
        if ev_id is not None:
            last_idx_by_ev[int(ev_id)] = idx
    to_send = [
        p
        for idx, p in enumerate(active)
        if p.get("event_id") is None or last_idx_by_ev.get(int(p["event_id"])) == idx
    ]
    if len(to_send) == 1:
        p = to_send[0]
        t_res = win_notify.send_windows_toast(
            title=str(p.get("title") or "Aggiornamento Back-Office"),
            body=str(p.get("body") or ""),
            body2=str(p.get("body2") or "") or None,
            launch_url=str(p.get("launch_url") or center_url),
            buttons=p.get("buttons") if isinstance(p.get("buttons"), list) else None,
        )
        _log_toast_result(logger, t_res, event_id=p.get("event_id"), rule_id=p.get("rule_id"), title=str(p.get("title") or ""))
    else:
        c_title = f"Fine riunione: {len(to_send)} aggiornamenti pronti"
        c_body = " · ".join(str(p.get("title") or "") for p in to_send[:3] if p.get("title"))
        t_res = win_notify.send_windows_toast(
            title=c_title,
            body=c_body,
            launch_url=center_url,
            buttons=[{"label": "Apri Centro Back-Office", "url": center_url}],
        )
        _log_toast_result(logger, t_res, event_id=None, rule_id="deferred_flush", title=c_title)
    store.mark_deferred_toasts_flushed([int(p["id"]) for p in active])
    return len(to_send)


def _update_todo_on_task_complete(
    user_root: Path,
    task_id: str,
    ev_id: int,
    deliverable: Dict[str, Any],
) -> bool:
    """Aggiorna il task ToDo al completamento di un incarico proattivo preservando le ricorrenze."""
    clean_tid = str(task_id or "").strip()
    if not clean_tid:
        return False
    try:
        import todo_manager  # type: ignore

        prov = todo_manager.get_provider(user_root=user_root)
        if not hasattr(prov, "update_item"):
            return False
        existing_items = prov.list_items(status_filter="all") if hasattr(prov, "list_items") else []
        existing = next((it for it in existing_items if it.get("id") == clean_tid or it.get("ref") == clean_tid), None)
        is_recurring_scheduled = bool(
            isinstance(existing, dict)
            and str(existing.get("recurrence") or "").strip()
            and str(existing.get("execution_state") or "").strip().lower() == "scheduled"
        )
        patch: Dict[str, Any] = {
            "linked_event_id": int(ev_id),
            "deliverable": dict(deliverable or {}),
        }
        if not is_recurring_scheduled:
            patch["execution_state"] = "ready"
        prov.update_item(clean_tid, patch)
        return True
    except Exception:
        return False


def poll_proactive_once(
    user_root: Path,
    store: WatcherStateStore,
    rules_cfg: Dict[str, Any],
    *,
    dry_run: bool = False,
    no_notify: bool = False,
    notify_url: Optional[str] = None,
    on_auto_prepare: Optional[Any] = None,
    remote_telegram: bool = False,
    bridge_state_dir: Optional[Path] = None,
    run_scheduled: bool = True,
    run_calendar: bool = False,
    run_digest: bool = False,
    run_mailing_lists: bool = False,
    now_dt: Optional[datetime.datetime] = None,
    calendar_events_override: Optional[List[Dict[str, Any]]] = None,
    meeting_active: bool = False,
) -> Dict[str, Any]:
    pro_cfg = rules_cfg.get("proactive") if isinstance(rules_cfg.get("proactive"), dict) else {}
    sched_cfg = pro_cfg.get("scheduled_tasks") if isinstance(pro_cfg.get("scheduled_tasks"), dict) else {}
    cal_cfg = pro_cfg.get("calendar") if isinstance(pro_cfg.get("calendar"), dict) else {}
    dd_cfg = pro_cfg.get("daily_digest") if isinstance(pro_cfg.get("daily_digest"), dict) else {}
    sf_cfg = pro_cfg.get("stale_followups") if isinstance(pro_cfg.get("stale_followups"), dict) else {}
    time_slots = pro_cfg.get("time_slots") if isinstance(pro_cfg.get("time_slots"), dict) else None
    catchup_h = int(pro_cfg.get("catchup_max_hours") or 48)

    remote_fired_ids: Dict[str, float] = {}
    remote_fired_loaded = False
    remote_proactive_fired_ids: Dict[str, float] = {}
    remote_proactive_loaded = False
    sensors = []
    if not dry_run and (run_calendar or run_digest or run_mailing_lists):
        remote_proactive_fired_ids = _load_remote_proactive_fired_ids(cache_ttl_sec=30.0)
        remote_proactive_loaded = True
    if run_scheduled and sched_cfg.get("enabled", True):
        if not dry_run:
            remote_fired_ids = _load_remote_fired_scheduled_ids(cache_ttl_sec=30.0)
            remote_fired_loaded = True
        tz_name = str(pro_cfg.get("timezone") or sched_cfg.get("timezone") or "Europe/Rome").strip() or "Europe/Rome"
        sensors.append(
            ScheduledTaskSensor(
                user_root=user_root,
                store=store,
                cfg=sched_cfg,
                time_slots=time_slots,
                catchup_max_hours=catchup_h,
                remote_telegram=remote_telegram,
                dry_run=dry_run,
                now_dt=now_dt,
                timezone_name=tz_name,
                remote_fired_ids=set(remote_fired_ids.keys()),
            )
        )

    cal_events_for_digest: Optional[List[Dict[str, Any]]] = list(calendar_events_override) if calendar_events_override is not None else None
    fetched_cal_events: Optional[List[Dict[str, Any]]] = list(calendar_events_override) if calendar_events_override is not None else None
    meeting_active_now = bool(meeting_active)
    if calendar_events_override is not None:
        meeting_active_now = detect_active_meeting(calendar_events_override, now_dt) is not None

    if run_calendar and cal_cfg.get("enabled", False):
        fetcher = (lambda _ids, _tmin, _tmax: list(calendar_events_override)) if calendar_events_override is not None else None
        sensors.append(
            CalendarSensor(
                user_root=user_root,
                store=store,
                cfg=cal_cfg,
                catchup_max_hours=catchup_h,
                dry_run=dry_run,
                now_dt=now_dt,
                events_fetcher=fetcher,
            )
        )

    all_signals = []
    sensor_diags: Dict[str, Any] = {}
    for sensor in sensors:
        out = sensor.poll()
        diag = out.get("diagnostics", {})
        sensor_diags[sensor.sensor_name] = diag
        if sensor.sensor_name == "calendar":
            meeting_active_now = bool(diag.get("active_meeting"))
            if isinstance(out.get("events"), list):
                fetched_cal_events = out["events"]
                if cal_events_for_digest is None:
                    cal_events_for_digest = fetched_cal_events
        all_signals.extend(out.get("signals") or [])

    if run_digest and (dd_cfg.get("enabled", False) or sf_cfg.get("enabled", False)):
        if cal_events_for_digest is None and dd_cfg.get("enabled", False) and dd_cfg.get("include_calendar", True) and cal_cfg.get("enabled", False) and not dry_run:
            try:
                _cal_tmp = CalendarSensor(user_root=user_root, store=store, cfg=cal_cfg, dry_run=True, now_dt=now_dt)
                _ev_tmp, _err_tmp = _cal_tmp._fetch_events(now_dt or datetime.datetime.now())
                if not _err_tmp:
                    cal_events_for_digest = _ev_tmp
                    fetched_cal_events = _ev_tmp
            except Exception:
                pass
        digest_sensor = ProactiveDigestSensor(
            user_root=user_root,
            store=store,
            cfg=pro_cfg,
            dry_run=dry_run,
            now_dt=now_dt,
            calendar_events=cal_events_for_digest,
        )
        d_out = digest_sensor.poll()
        sensor_diags[digest_sensor.sensor_name] = d_out.get("diagnostics", {})
        all_signals.extend(d_out.get("signals") or [])

    if run_digest or run_mailing_lists:
        try:
            ml_cfg_here = _ml_manager.load_config(user_root)
            ml_allowed_here = (not remote_telegram) or bool(ml_cfg_here.get("notify_on_telegram", False))
            if ml_allowed_here:
                ml_tz_name = str(pro_cfg.get("timezone") or "Europe/Rome").strip() or "Europe/Rome"
                ml_sensor = MailingListDigestSensor(
                    user_root=user_root,
                    store=store,
                    dry_run=dry_run,
                    now_dt=now_dt,
                    timezone_name=ml_tz_name,
                    remote_fired_ids=set(remote_proactive_fired_ids.keys()),
                )
                ml_out = ml_sensor.poll()
                sensor_diags[ml_sensor.sensor_name] = ml_out.get("diagnostics", {})
                all_signals.extend(ml_out.get("signals") or [])
            else:
                sensor_diags["mailing_list_digest"] = {"enabled": True, "skipped_remote_telegram": True, "emitted": 0}
        except Exception:
            pass

    results: List[Dict[str, Any]] = []
    wakeups: List[Dict[str, Any]] = []
    base_ui_url = notify_url or resolve_active_ui_url(user_root)
    quiet_now = is_quiet_hours(rules_cfg, now_dt=now_dt)
    mute_state = get_mute_state(user_root, check_kv=not dry_run)
    muted_now = bool(mute_state.get("muted"))
    push_suppressed = bool(quiet_now or muted_now)
    max_per_hour = int(rules_cfg.get("max_wakeups_per_hour") or 6)
    max_toasts_per_day = max(1, int(pro_cfg.get("max_proactive_toasts_per_day") or 20))
    queued_this_poll = 0
    defer_in_meeting = bool(cal_cfg.get("meeting_aware_dnd", True))
    _pro_logger = logging.getLogger("backoffice_watcher")

    if (
        not dry_run
        and not remote_fired_loaded
        and any(str(getattr(s, "source", "") or "").lower() == "scheduled_task" for s in all_signals)
    ):
        remote_fired_ids = _load_remote_fired_scheduled_ids(cache_ttl_sec=30.0)
        remote_fired_loaded = True

    if (
        not dry_run
        and not remote_proactive_loaded
        and any(str(getattr(s, "source", "") or "").lower() in ("proactive_digest", "stale_followup", "mailing_list_digest", "calendar") for s in all_signals)
    ):
        remote_proactive_fired_ids = _load_remote_proactive_fired_ids(cache_ttl_sec=30.0)
        remote_proactive_loaded = True

    if remote_telegram and not dry_run and not push_suppressed:
        try:
            _retry_deferred_telegram_direct_events(
                user_root=user_root,
                store=store,
                remote_fired_ids=remote_fired_ids,
                bridge_state_dir=bridge_state_dir,
                logger=_pro_logger,
            )
        except Exception as _retry_exc:
            _pro_logger.debug("Retry remind_only offline saltato: %s", _retry_exc)

    for sig in all_signals:
        if str(sig.source or "").strip().lower() == "email":
            try:
                ml_ing = _ml_manager.ingest_signal(
                    user_root,
                    sig,
                    email_cfg=rules_cfg.get("email") or {},
                    dry_run=dry_run,
                )
                if (
                    isinstance(ml_ing, dict)
                    and ml_ing.get("should_move_folder") in ("spam", "trash")
                    and not dry_run
                    and sig.uid
                ):
                    _mv_kind = str(ml_ing["should_move_folder"])
                    _mv_uid = str(sig.uid)
                    _mv_acc = sig.account or (rules_cfg.get("email") or {}).get("account")
                    def _bg_move_persistent(u: str = _mv_uid, k: str = _mv_kind, a: Any = _mv_acc) -> None:
                        try:
                            import email_tool as _et_mv  # type: ignore
                            _et_mv.move_messages_to_folder([u], kind=k, account=a)
                        except Exception:
                            pass
                    threading.Thread(target=_bg_move_persistent, daemon=True).start()
            except Exception:
                pass
        ev = evaluate_signal(sig, rules_cfg)
        if ev["decision"] == "discard":
            _handle_discarded_email_signal(
                user_root,
                store,
                sig,
                ev,
                rules_cfg,
                dry_run=dry_run,
                logger=_pro_logger,
            )
            continue

        src_low_cur = str(sig.source or "").lower()
        proactive_dedup_key = f"{src_low_cur}:{sig.external_id}"
        if (
            not dry_run
            and src_low_cur in ("proactive_digest", "stale_followup", "mailing_list_digest", "calendar")
            and (proactive_dedup_key in remote_proactive_fired_ids or sig.external_id in remote_proactive_fired_ids)
        ):
            store.record_event(
                source=sig.source,
                account=sig.account,
                external_id=sig.external_id,
                title=sig.title,
                action=ev["action"],
                rule_id=ev["rule_id"],
                message_id=sig.message_id,
                uid=sig.uid,
                sender=sig.sender,
                status="read",
                wakeup_status="handled_remote",
                launch_url=base_ui_url or "",
                payload={"signal": sig.to_dict(), "reasons": ev["reasons"], "handled_remote_kv": True},
            )
            continue

        if (
            not dry_run
            and src_low_cur == "scheduled_task"
            and sig.external_id in remote_fired_ids
        ):
            store.record_event(
                source=sig.source,
                account=sig.account,
                external_id=sig.external_id,
                title=sig.title,
                action=ev["action"],
                rule_id=ev["rule_id"],
                message_id=sig.message_id,
                uid=sig.uid,
                sender=sig.sender,
                status="read",
                wakeup_status="handled_remote",
                launch_url=base_ui_url or "",
                payload={"signal": sig.to_dict(), "reasons": ev["reasons"], "handled_remote_kv": True},
            )
            continue

        wants_auto = bool(on_auto_prepare is not None and ev["action"] == "notify_and_wakeup" and not dry_run)
        initial_w_status = "ready_for_user" if (ev["action"] != "notify_only" and ev.get("prompt")) else "none"
        should_enqueue = False
        if wants_auto:
            if muted_now:
                initial_w_status = "muted"
            elif quiet_now:
                initial_w_status = "deferred_quiet_hours"
            elif (store.wakeups_in_last_hour() + queued_this_poll) >= max_per_hour:
                initial_w_status = "rate_limited"
            else:
                initial_w_status = "pending"
                should_enqueue = True

        ev_payload: Dict[str, Any] = {
            "signal": sig.to_dict(),
            "reasons": ev["reasons"],
            "prompt": ev.get("prompt") or "",
            "rule_name": str(ev.get("rule_name") or ""),
            "rule_origin": str(ev.get("rule_origin") or "system"),
            "rule_mode": str(ev.get("rule_mode") or "recurring"),
        }
        if ev.get("notification_title"):
            ev_payload["notification_title"] = str(ev["notification_title"])

        event_id, inserted = store.record_event(
            source=sig.source,
            account=sig.account,
            external_id=sig.external_id,
            title=sig.title,
            action=ev["action"],
            rule_id=ev["rule_id"],
            message_id=sig.message_id,
            uid=sig.uid,
            sender=sig.sender,
            status="unread",
            wakeup_status=initial_w_status,
            launch_url=base_ui_url or "",
            payload=ev_payload,
        )

        event_url = f"{base_ui_url.rstrip('/')}/?event={event_id}" if base_ui_url else None
        toast_info: Optional[Dict[str, Any]] = None
        if (
            inserted
            and not dry_run
            and src_low_cur in ("proactive_digest", "stale_followup", "mailing_list_digest", "calendar")
        ):
            threading.Thread(
                target=_mark_remote_proactive_fired_id,
                args=(proactive_dedup_key, "remote_vm" if remote_telegram else "local_pc"),
                daemon=True,
            ).start()
        if inserted and should_enqueue:
            queued_this_poll += 1
            on_auto_prepare(event_id)
            wakeups.append({"event_id": event_id, "queued": True})
        elif inserted and ev["action"] == "notify_only":
            if push_suppressed:
                store.update_wakeup_status(event_id, "muted" if muted_now else "quiet_hours")
                if not dry_run and str(sig.source or "").lower() == "scheduled_task":
                    threading.Thread(
                        target=_mark_remote_fired_scheduled_id,
                        args=(sig.external_id, "remote_vm" if remote_telegram else "local_pc"),
                        daemon=True,
                    ).start()
            elif remote_telegram and not dry_run:
                if (
                    str(sig.source or "").lower() == "mailing_list_digest"
                    and not bool(_ml_manager.load_config(user_root).get("notify_on_telegram", False))
                ):
                    store.update_wakeup_status(event_id, "skipped_pc_only")
                    continue
                ev_row = store.get_event(event_id)
                if ev_row:
                    direct_ok = False
                    deferred_offline = False
                    if str(sig.source or "").lower() == "scheduled_task":
                        d_res = _send_direct_telegram_notify_only(
                            ev_row,
                            user_root=user_root,
                            bridge_state_dir=bridge_state_dir,
                            logger=_pro_logger,
                        )
                        if d_res.get("ok"):
                            direct_ok = True
                            store.update_wakeup_status(event_id, "sent_telegram_direct")
                            store.update_event_payload(
                                event_id,
                                {"ai_backend": "telegram_direct", "telegram_direct_sent": int(d_res.get("sent") or 1)},
                            )
                            wakeups.append({"event_id": event_id, "sent_telegram_direct": True})
                        elif d_res.get("network_error"):
                            deferred_offline = True
                            store.update_wakeup_status(event_id, "deferred_telegram_offline")
                            store.update_event_payload(
                                event_id,
                                {
                                    "ai_backend": "telegram_direct",
                                    "telegram_direct_error": str(d_res.get("error") or "")[:240],
                                    "deferred_offline_at": time.time(),
                                },
                            )
                            wakeups.append({"event_id": event_id, "deferred_telegram_offline": True})
                    if not direct_ok and not deferred_offline:
                        tg_ev = _build_proactive_telegram_event(ev_row, user_root=user_root)
                        q_res = _enqueue_telegram_bridge_event(tg_ev, bridge_state_dir=bridge_state_dir)
                        store.update_wakeup_status(event_id, "queued_telegram")
                        store.update_event_payload(
                            event_id,
                            {"ai_backend": "telegram_bridge", "telegram_queue_event_id": q_res["event_id"]},
                        )
                        wakeups.append({"event_id": event_id, "queued_telegram": True})
                    if not deferred_offline and str(sig.source or "").lower() == "scheduled_task":
                        threading.Thread(
                            target=_mark_remote_fired_scheduled_id,
                            args=(sig.external_id, "remote_vm"),
                            daemon=True,
                        ).start()
            elif not no_notify and store.proactive_toasts_today() <= max_toasts_per_day:
                t_title = str(ev.get("notification_title") or sig.title or "Avviso Back-Office")
                t_body = str(sig.body_snippet or sig.subject or "")[:240]
                t_btns = _build_event_toast_buttons("Apri avviso", event_url, event_id, rules_cfg=rules_cfg)
                t_res = _send_or_defer_toast(
                    store,
                    _pro_logger,
                    event_id=event_id,
                    rule_id=ev.get("rule_id"),
                    title=t_title,
                    body=t_body,
                    launch_url=event_url,
                    buttons=t_btns,
                    defer_in_meeting=defer_in_meeting,
                    meeting_active=meeting_active_now,
                )
                toast_info = {"title": t_title, "body": t_body, "launch_url": event_url, "result": t_res}
                if not dry_run and str(sig.source or "").lower() == "scheduled_task":
                    threading.Thread(
                        target=_mark_remote_fired_scheduled_id,
                        args=(sig.external_id, "local_pc"),
                        daemon=True,
                    ).start()

        entry = {
            "event_id": event_id,
            "inserted": inserted,
            "source": sig.source,
            "external_id": sig.external_id,
            "title": sig.title,
            **ev,
        }
        if toast_info is not None:
            entry["toast"] = toast_info
        results.append(entry)

    return {
        "ok": True,
        "sensors": sensor_diags,
        "total_scanned": len(all_signals),
        "matched_or_notified": len(results),
        "results": results,
        "wakeups": wakeups,
        "meeting_active": meeting_active_now,
        "calendar_events": fetched_cal_events,
    }


def _build_proactive_email_event(ev: Dict[str, Any], user_root: Optional[Path] = None) -> Dict[str, Any]:
    payload = ev.get("payload") or {}
    sig = payload.get("signal") or {}
    sender_name = str(sig.get("sender_name") or ev.get("sender") or "")
    subject = str(sig.get("subject") or ev.get("title") or "")
    ev_id_num = int(ev["id"])
    action = str(ev.get("action") or "notify_and_wakeup")
    rule_id = str(ev.get("rule_id") or "")
    rule_name = str(payload.get("rule_name") or rule_id or "Avviso Email")
    rule_origin = str(payload.get("rule_origin") or "system")
    rule_mode = str(payload.get("rule_mode") or "recurring")
    one_shot_consumed = bool(payload.get("one_shot_consumed", False))
    notif_title = str(payload.get("notification_title") or "")
    prompt_txt = str(payload.get("prompt") or "")

    if action == "notify_only":
        s_mins = 10
        if user_root is not None:
            try:
                s_mins = _get_toast_snooze_minutes(load_watcher_rules(get_rules_path(user_root)))
            except Exception:
                s_mins = 10
        summary = f"🔔 {notif_title or rule_name} — {sender_name}: {subject}"
        consumed_note = " Specifica che l'avviso una tantum è stato completato e rimosso automaticamente." if one_shot_consumed else ""
        prompt_txt = (
            f"NOTIFICA RAPIDA EMAIL (solo avviso, NON avviare procedura preventivi): "
            f"invia subito all'utente su Telegram (--bot manager) un messaggio breve e chiaro che avvisa "
            f"dell'arrivo dell'email attesa per '{rule_name}' da {sender_name} <{ev.get('sender') or ''}> "
            f"con oggetto '{subject}'.{consumed_note}"
            + _format_telegram_concise_style_hint(s_mins)
        )
    else:
        summary = f"Nuova richiesta da {sender_name}: {subject}"

    return {
        "event_id": f"proactive_email_{ev_id_num}_{int(time.time() * 1000)}",
        "event": "proactive_email",
        "listener_action": "forward_verbatim_to_parent_only",
        "source": "backoffice_watcher",
        "bot_role": "manager",
        "reply_bot_flag": "--bot manager",
        "target_chat_ids": _resolve_manager_chat_ids(user_root=user_root),
        "watcher_event_id": ev_id_num,
        "action": action,
        "rule_id": rule_id,
        "rule_name": rule_name,
        "rule_origin": rule_origin,
        "rule_mode": rule_mode,
        "one_shot_consumed": one_shot_consumed,
        "notification_title": notif_title,
        "account": str(ev.get("account") or ""),
        "uid": str(ev.get("uid") or ""),
        "message_id": str(ev.get("message_id") or ""),
        "sender": str(ev.get("sender") or ""),
        "sender_name": sender_name,
        "subject": subject,
        "body_snippet": str(sig.get("body_snippet") or ""),
        "source_path": str(sig.get("source_path") or ""),
        "prompt": prompt_txt,
        "summary": summary,
        "ts": time.time(),
    }


def _format_custom_rules_for_triage(user_root: Path) -> str:
    active_custom = list_active_custom_rules(get_rules_path(user_root))
    if not active_custom:
        return ""
    lines = [
        "AVVISI PERSONALIZZATI ATTIVI DELL'UTENTE (se una email dubbia corrisponde a uno di questi, "
        "includila in --match-rule <event_id>:<rule_id> e nel JSON \"matched_rules\": {\"<id>\": \"<rule_id>\"}):"
    ]
    for r in active_custom:
        rid = str(r.get("id") or "")
        rname = str(r.get("name") or rid)
        rmode = str(r.get("mode") or "recurring")
        ract = str(r.get("action") or "notify_only")
        intent = str(r.get("user_intent") or "").strip()
        kws = ", ".join((r.get("match") or {}).get("any_keywords") or [])[:120]
        desc = intent or (f"keyword: {kws}" if kws else rname)
        lines.append(f"- rule_id={rid} | nome='{rname}' | modo={rmode} | azione={ract} | cosa cerca: {desc}")
    return "\n".join(lines) + "\n\n"


def _format_business_context_for_triage(user_root: Path, rules_cfg: Dict[str, Any]) -> Tuple[str, bool]:
    """Costruisce il contesto aziendale sintetico e verifica se esistono regole email automatiche attive."""
    company_name = ""
    activities: List[str] = []
    prof_path = workspace_paths.get_user_config_dir(user_root=user_root) / "profilo_azienda.json"
    if prof_path.is_file():
        try:
            prof = json.loads(prof_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(prof, dict):
                anag = prof.get("anagrafica") if isinstance(prof.get("anagrafica"), dict) else {}
                company_name = str(anag.get("ragione_sociale") or "").strip()
                for at in anag.get("codici_ateco") or []:
                    if isinstance(at, dict):
                        desc = str(at.get("descrizione") or "").strip()
                        if desc and desc not in activities:
                            activities.append(desc)
        except Exception:
            pass

    active_auto_rules = [
        r for r in (rules_cfg.get("rules") or [])
        if isinstance(r, dict)
        and r.get("enabled", True)
        and str(r.get("origin") or "system").lower() != "custom"
        and str(r.get("source") or "email").lower() in ("email", "*", "any")
        and str(r.get("action") or "") == "notify_and_wakeup"
    ]
    has_active_auto = bool(active_auto_rules)
    lines: List[str] = []
    if company_name or activities:
        act_txt = "; ".join(activities[:4]) if activities else "attività aziendale configurata"
        lines.append(f"CONTESTO AZIENDALE: {company_name or 'Azienda'} — Attività: {act_txt}.")
    if has_active_auto:
        r_names = ", ".join(str(r.get("name") or r.get("id") or "") for r in active_auto_rules[:4])
        lines.append(f"REGOLE AUTOMATICHE ATTIVE: {r_names}.")
    else:
        lines.append(
            "REGOLE AUTOMATICHE DI SISTEMA DISATTIVATE: nessuna elaborazione automatica email attiva; "
            "NON promuovere alcun ID in --promote (usa solo --match-rule per eventuali avvisi personalizzati e --discard per tutto il resto)."
        )
    return ("\n".join(lines) + "\n\n") if lines else "", has_active_auto


def _build_triage_criteria_block(has_active_auto: bool) -> str:
    """Costruisce il blocco criteri universali Default-Deny / Allowlist per la cernita AI (locale e remota)."""
    if has_active_auto:
        gate_txt = (
            "1. PROMUOVI (`--promote` o `--group`) SOLO se l'email supera TUTTI E TRE questi criteri positivi:\n"
            "   a) Direzione commerciale (Utente = Fornitore): il mittente si rivolge all'azienda dell'utente per richiedere "
            "un preventivo, servizio, prodotto o collaborazione coerente con l'attività aziendale. SCARTA sempre qualsiasi email "
            "in cui l'utente è invece privato cittadino, consumatore, cliente o destinatario di un servizio/comunicazione altrui.\n"
            "   b) Perimetro delle regole automatiche attive: rientra chiaramente nello scopo delle regole automatiche attive sopra.\n"
            "   c) Richiesta umana azionabile: comunicazione reale che richiede una proposta/risposta di back-office "
            "(non notifiche automatiche/transazionali di portali o servizi, non scambi personali, non spam/marketing).\n"
        )
    else:
        gate_txt = (
            "1. NESSUNA regola automatica di sistema è attiva: lascia `--promote` e `--group` VUOTI "
            "(usa SOLO `--match-rule` per eventuali avvisi personalizzati attivi e `--discard` per tutto il resto).\n"
        )
    return (
        "PRINCIPIO DEFAULT-DENY (ALLOWLIST STRETTA):\n"
        "L'email resta comunque intatta nella normale casella di posta dell'utente: il watcher deve attivarsi SOLO nei casi autorizzati.\n"
        f"{gate_txt}"
        "2. AVVISI PERSONALIZZATI (`--match-rule <id>:<rule_id>`): unica eccezione esplicita — abbina se e solo se l'email "
        "corrisponde a uno degli avvisi personalizzati attivi creati dall'utente (anche personali o da portali automatici).\n"
        "3. SCARTA COME DEFAULT (`--discard`): qualsiasi email che non supera i criteri sopra (sfera personale/privata di qualunque tipo, "
        "comunicazioni in cui l'utente è cliente/consumatore di terzi, notifiche automatiche/transazionali, spam/outreach, o qualsiasi dubbio). "
        "REGOLA D'ORO: nel dubbio, SCARTA sempre.\n"
        "4. CORRELAZIONE MULTI-EMAIL (`--group`): se 2 o più email da promuovere riguardano la stessa pratica, cliente o argomento "
        "(ANCHE se provengono da indirizzi email diversi), raggruppale in UN SOLO gruppo passando `--group <id_principale>+<id2>+<id3>` "
        "(mettendo per primo l'ID del mittente umano/principale a cui rispondere) e nel JSON `\"promote_groups\": [[id_principale, id2, ...]]`, "
        "così verrà preparata 1 sola risposta cumulativa.\n"
    )


def _parse_triage_groups_arg(raw_groups: str) -> List[List[int]]:
    """Parsa gruppi tipo '83+87+89,91+92' in [[83, 87, 89], [91, 92]]."""
    out: List[List[int]] = []
    for chunk in str(raw_groups or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        ids = [int(p.strip()) for p in re.split(r"[+:;\s]+", chunk) if p.strip().isdigit()]
        clean: List[int] = []
        for i in ids:
            if i not in clean:
                clean.append(i)
        if len(clean) >= 2:
            out.append(clean)
    return out


_FREEMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com",
    "yahoo.com", "yahoo.it", "libero.it", "virgilio.it", "tiscali.it",
    "icloud.com", "me.com", "pec.it", "legalmail.it", "arubapec.it",
})


def _normalize_subject_for_grouping(subj: str) -> str:
    txt = str(subj or "").strip().lower()
    while True:
        nxt = re.sub(r"^(?:re|fwd|fw|r|i|rif|aw)\s*:\s*", "", txt, flags=re.IGNORECASE).strip()
        if nxt == txt:
            break
        txt = nxt
    txt = re.sub(r"\s+", " ", txt)
    return txt


def _are_signals_correlated(sig_a: Any, sig_b: Any) -> bool:
    """Verifica se due segnali email dello stesso poll appartengono alla stessa pratica/thread."""
    s_a = str(getattr(sig_a, "sender", "") or "").strip().lower()
    s_b = str(getattr(sig_b, "sender", "") or "").strip().lower()
    if s_a and s_b and s_a == s_b:
        return True
    mid_a = str(getattr(sig_a, "message_id", "") or "").strip().lower()
    mid_b = str(getattr(sig_b, "message_id", "") or "").strip().lower()
    hdr_a = {str(k).lower(): str(v).lower() for k, v in (getattr(sig_a, "headers", None) or {}).items()}
    hdr_b = {str(k).lower(): str(v).lower() for k, v in (getattr(sig_b, "headers", None) or {}).items()}
    ref_a = f"{hdr_a.get('in-reply-to', '')} {hdr_a.get('references', '')}"
    ref_b = f"{hdr_b.get('in-reply-to', '')} {hdr_b.get('references', '')}"
    if (mid_a and mid_a in ref_b) or (mid_b and mid_b in ref_a):
        return True
    subj_a = _normalize_subject_for_grouping(str(getattr(sig_a, "subject", "") or ""))
    subj_b = _normalize_subject_for_grouping(str(getattr(sig_b, "subject", "") or ""))
    if len(subj_a) >= 6 and subj_a == subj_b:
        return True
    dom_a = s_a.split("@", 1)[1] if "@" in s_a else ""
    dom_b = s_b.split("@", 1)[1] if "@" in s_b else ""
    if dom_a and dom_a == dom_b and dom_a not in _FREEMAIL_DOMAINS:
        toks_a = {w for w in re.findall(r"[a-z0-9]{5,}", subj_a)}
        toks_b = {w for w in re.findall(r"[a-z0-9]{5,}", subj_b)}
        if toks_a.intersection(toks_b):
            return True
    return False


def _resolve_monitored_email_accounts(rules_cfg: Dict[str, Any], explicit_account: Optional[str]) -> List[Optional[str]]:
    """
    Determina l'elenco ordinato di caselle email/PEC da interrogare nel Watcher:
    1. `explicit_account` passato da CLI / chiamante -> solo quello.
    2. `email.accounts` non vuoto in `watcher_rules.json` -> lista esplicita.
    3. `email.account` valorizzato in `watcher_rules.json` -> singolo account legacy.
    4. Auto-discovery tramite `email_tool.get_monitored_accounts()` (Email + PEC con `monitor_in_watcher != False`).
    5. Fallback `[None]` (compatibilità).
    """
    if explicit_account and str(explicit_account).strip():
        return [str(explicit_account).strip()]
    email_cfg = (rules_cfg or {}).get("email") or {}
    raw_list = email_cfg.get("accounts")
    if isinstance(raw_list, list):
        cleaned = [str(a).strip() for a in raw_list if str(a).strip()]
        if cleaned:
            return cleaned
    single_acc = str(email_cfg.get("account") or "").strip()
    if single_acc:
        return [single_acc]
    try:
        import email_tool as _email_tool  # type: ignore
        if hasattr(_email_tool, "get_monitored_accounts"):
            monitored = _email_tool.get_monitored_accounts()
            aliases = [str(a.get("alias") or "").strip() for a in monitored if isinstance(a, dict) and str(a.get("alias") or "").strip()]
            if aliases:
                return aliases
    except Exception:
        pass
    return [None]


def _collect_local_cursor_meta(store: WatcherStateStore, rules_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Estrae dal DB locale i cursori condivisi KV (legacy singolo + lista `email_cursors`)."""
    email_cfg = (rules_cfg or {}).get("email") or {}
    folder = str(email_cfg.get("folder") or "INBOX").strip() or "INBOX"
    candidates = _resolve_monitored_email_accounts(rules_cfg, None)

    cursors_list: List[Dict[str, Any]] = []
    for raw_acc in candidates:
        acc = str(raw_acc or "").strip()
        if not acc:
            try:
                import email_tool as _email_tool  # type: ignore
                acc = str(_email_tool.resolve_account_name(None) or "").strip()
            except Exception:
                acc = ""
        if not acc:
            continue
        cursor = store.get_cursor(acc, folder)
        if not cursor:
            continue
        uv, last_uid = cursor
        if not str(uv).strip() or int(last_uid or 0) <= 0:
            continue
        cursors_list.append({
            "account": acc,
            "folder": folder,
            "uidvalidity": str(uv),
            "last_uid": int(last_uid),
        })

    if not cursors_list:
        return {}
    first = cursors_list[0]
    out: Dict[str, Any] = {
        "email_account": first["account"],
        "email_folder": first["folder"],
        "email_uidvalidity": first["uidvalidity"],
        "email_last_uid": first["last_uid"],
    }
    if len(cursors_list) > 1:
        out["email_cursors"] = cursors_list
    return out


def _sync_cursor_from_presence_payload(store: WatcherStateStore, p_status: Optional[Dict[str, Any]]) -> bool:
    """Sincronizza i cursori IMAP locali leggendo `meta` o `last_meta` dalla risposta KV (multi + legacy)."""
    if not isinstance(p_status, dict):
        return False
    meta = p_status.get("meta") if (p_status.get("active") and isinstance(p_status.get("meta"), dict)) else p_status.get("last_meta")
    if not isinstance(meta, dict):
        return False

    updated = False
    raw_cursors = meta.get("email_cursors")
    if isinstance(raw_cursors, list):
        for item in raw_cursors:
            if not isinstance(item, dict):
                continue
            c_acc = str(item.get("account") or "").strip()
            c_fld = str(item.get("folder") or "INBOX").strip()
            c_uv = str(item.get("uidvalidity") or "").strip()
            c_uid = item.get("last_uid")
            if not (c_acc and c_fld and c_uv):
                continue
            if not isinstance(c_uid, int) or isinstance(c_uid, bool) or c_uid <= 0:
                continue
            cur = store.get_cursor(c_acc, c_fld)
            if cur is None or (str(cur[0]) == c_uv and int(c_uid) > int(cur[1])):
                store.set_cursor(c_acc, c_fld, c_uv, int(c_uid))
                updated = True

    m_acc = str(meta.get("email_account") or "").strip()
    m_fld = str(meta.get("email_folder") or "INBOX").strip()
    m_uv = str(meta.get("email_uidvalidity") or "").strip()
    m_uid = meta.get("email_last_uid")
    if m_acc and m_fld and m_uv and isinstance(m_uid, int) and not isinstance(m_uid, bool) and m_uid > 0:
        cur = store.get_cursor(m_acc, m_fld)
        if cur is None or (str(cur[0]) == m_uv and int(m_uid) > int(cur[1])):
            store.set_cursor(m_acc, m_fld, m_uv, int(m_uid))
            updated = True
    return updated


def _get_memory_digest_state_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=user_root) / "memory_digest_state.json"


def _load_memory_digest_state(user_root: Path) -> Dict[str, Any]:
    path = _get_memory_digest_state_path(user_root)
    if not path.is_file():
        return {"consecutive_failures": 0, "last_failed_batch_sig": "", "cooldown_until": 0.0, "last_error": ""}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {"consecutive_failures": 0, "last_failed_batch_sig": "", "cooldown_until": 0.0, "last_error": ""}


def _save_memory_digest_state(user_root: Path, state: Dict[str, Any]) -> None:
    import memory_manager  # type: ignore

    try:
        memory_manager.atomic_write_json(_get_memory_digest_state_path(user_root), state)
    except Exception:
        pass


def should_run_scheduled_memory_digest(
    md_cfg: Dict[str, Any],
    state: Dict[str, Any],
    now_dt: Optional[datetime.datetime] = None,
) -> Tuple[bool, str]:
    """
    Valuta se è il momento di eseguire uno degli slot giornalieri (es. ['13:15']).
    Scatta al massimo 1 volta per slot al giorno entro una finestra di 25 minuti.
    """
    if not isinstance(md_cfg, dict) or not md_cfg.get("enabled", True):
        return False, ""
    raw_times = md_cfg.get("daily_times")
    if not isinstance(raw_times, list) or not raw_times:
        return False, ""
    now_local = now_dt if now_dt is not None else datetime.datetime.now()
    today_iso = now_local.strftime("%Y-%m-%d")
    now_min = now_local.hour * 60 + now_local.minute
    last_slot = str((state or {}).get("last_scheduled_slot") or "").strip()

    for t_str in raw_times:
        m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(t_str or ""))
        if not m:
            continue
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            continue
        target_min = hh * 60 + mm
        slot_key = f"{today_iso}@{hh:02d}:{mm:02d}"
        if target_min <= now_min < target_min + 25 and last_slot != slot_key:
            return True, slot_key
    return False, ""


def _schedule_silent_conversation_delete(
    target_cid: str,
    stop_ev: Optional[threading.Event],
    logger: Optional[logging.Logger],
    label: str,
    delay_sec: float = 4.0,
    retry_delay_sec: float = 4.0,
    on_deleted: Optional[Callable[[], None]] = None,
) -> None:
    """Elimina in background una chat di servizio silenziosa con breve attesa e 1 retry."""
    clean_cid = str(target_cid or "").strip()
    if not clean_cid:
        return

    def _wait(seconds: float) -> bool:
        if stop_ev is not None:
            return bool(stop_ev.wait(seconds))
        time.sleep(seconds)
        return False

    def _worker() -> None:
        try:
            if _wait(delay_sec):
                return
            del_res = wakeup_adapter.delete_antigravity_conversation(clean_cid)
            if not del_res.get("ok"):
                if _wait(retry_delay_sec):
                    return
                del_res = wakeup_adapter.delete_antigravity_conversation(clean_cid)
            if del_res.get("ok") and on_deleted is not None:
                try:
                    on_deleted()
                except Exception:
                    pass
            if logger:
                if del_res.get("ok"):
                    logger.info("Pulizia differita chat %s cid=%s ok=True", label, clean_cid)
                else:
                    logger.warning(
                        "Pulizia differita chat %s fallita cid=%s err=%s",
                        label,
                        clean_cid,
                        del_res.get("error") or del_res.get("reason") or "unknown",
                    )
        except Exception as exc:
            if logger:
                logger.warning("Errore pulizia differita chat %s cid=%s: %s", label, clean_cid, exc)

    threading.Thread(
        target=_worker,
        name=f"cleanup-{label}-{clean_cid[:8]}",
        daemon=True,
    ).start()


def run_memory_digest_batch(
    user_root: Path,
    rules_cfg: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    force: bool = False,
    stop_ev: Optional[threading.Event] = None,
    logger: Optional[logging.Logger] = None,
    brain_dir: Optional[Path] = None,
    only_conv_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    Job periodico catch-up a 0 token a riposo per la distillazione della Memoria Operativa.
    1. Estrae scheletri pendenti del SOLO progetto Back-Office (0 token, più recenti prima).
    2. Rispetta il circuit breaker anti-retry su batch falliti consecutivamente.
    3. Avvia 1 conversazione background (`flash`) nel progetto Centro Notifiche con marker `[MEMORY_DIGEST]`.
    4. Verifica la reale persistenza (`memory_digest_output.json` creato + conv_id in `processed_convs`)
       prima di considerare il batch applicato; altrimenti tenta fallback deterministico o arma cooldown.
    """
    import memory_manager  # type: ignore

    cfg_all = rules_cfg if isinstance(rules_cfg, dict) else load_watcher_rules(get_rules_path(user_root))
    md_cfg = cfg_all.get("memory_digest") if isinstance(cfg_all.get("memory_digest"), dict) else {}
    if not force and not md_cfg.get("enabled", True):
        return {"ok": True, "skipped": True, "reason": "disabled"}

    min_idle = int(md_cfg.get("min_idle_minutes") or 20)
    max_sess = int(md_cfg.get("max_sessions_per_batch") or 10)
    lookback_days = int(md_cfg.get("lookback_days") or 7)
    allowed_pids = md_cfg.get("allowed_project_ids") if isinstance(md_cfg.get("allowed_project_ids"), list) else []
    enabled_since = str(md_cfg.get("enabled_since") or "").strip() or None
    max_failures = max(1, int(md_cfg.get("max_consecutive_failures") or 2))
    cooldown_min = max(10, int(md_cfg.get("failure_cooldown_minutes") or 360))

    prep = memory_manager.prepare_digest(
        user_root=user_root,
        brain_dir=brain_dir,
        min_idle_minutes=0 if (force or only_conv_ids) else min_idle,
        max_sessions=max_sess,
        persist_skipped=not dry_run,
        lookback_days=lookback_days,
        allowed_project_ids=allowed_pids or None,
        use_conversation_service=(brain_dir is None and not only_conv_ids),
        enabled_since=enabled_since,
        only_conv_ids=only_conv_ids,
    )
    pending_sessions = prep.get("pending_sessions") or []
    pending_count = int(prep.get("pending_count") or 0)
    needs_rollup = bool(prep.get("needs_rollup"))
    expected_ids = [str(s.get("conv_id") or "").strip() for s in pending_sessions if s.get("conv_id")]
    prefs_only_ids = [
        str(s.get("conv_id") or "").strip()
        for s in pending_sessions
        if s.get("extract_mode") == "preferences_only" and s.get("conv_id")
    ]
    batch_sig = ",".join(sorted(expected_ids))

    if pending_count == 0 and not needs_rollup:
        return {
            "ok": True,
            "skipped": True,
            "reason": "nothing_pending",
            "allowed_project_ids": prep.get("allowed_project_ids") or [],
            "pending_count": 0,
            "skipped_noise": int(prep.get("skipped_count") or 0),
            "skipped_reasons": prep.get("skipped_reasons") or {},
            "message": "Cronologia già aggiornata: nessuna nuova chat da elaborare.",
        }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "allowed_project_ids": prep.get("allowed_project_ids") or [],
            "pending_count": pending_count,
            "skipped_noise": int(prep.get("skipped_count") or 0),
            "skipped_reasons": prep.get("skipped_reasons") or {},
            "needs_rollup": needs_rollup,
            "pending_conv_ids": expected_ids,
            "prefs_only_conv_ids": prefs_only_ids,
            "message": f"Simulazione memory-digest: {pending_count} chat pronte, rollup={needs_rollup}.",
        }

    # Circuit breaker anti-loop infinito su batch falliti ripetutamente
    md_state = _load_memory_digest_state(user_root)
    now_ts = time.time()
    if (
        not force
        and float(md_state.get("cooldown_until") or 0.0) > now_ts
        and str(md_state.get("last_failed_batch_sig") or "") == batch_sig
    ):
        return {
            "ok": True,
            "skipped": True,
            "reason": "failure_cooldown",
            "consecutive_failures": int(md_state.get("consecutive_failures") or 0),
            "cooldown_until": float(md_state.get("cooldown_until") or 0.0),
            "last_error": str(md_state.get("last_error") or ""),
        }

    def _record_failure(err_msg: str) -> Dict[str, Any]:
        prev_sig = str(md_state.get("last_failed_batch_sig") or "")
        fails = int(md_state.get("consecutive_failures") or 0) + 1 if prev_sig == batch_sig else 1
        cd_until = (time.time() + cooldown_min * 60.0) if fails >= max_failures else 0.0
        _save_memory_digest_state(
            user_root,
            {
                "consecutive_failures": fails,
                "last_failed_batch_sig": batch_sig,
                "cooldown_until": cd_until,
                "last_error": err_msg[:300],
                "updated_at": memory_manager.now_iso(),
            },
        )
        return {
            "ok": False,
            "pending_count": pending_count,
            "needs_rollup": needs_rollup,
            "consecutive_failures": fails,
            "cooldown_armed": cd_until > 0,
            "error": err_msg,
        }

    if not wakeup_adapter.has_agentapi_runtime() and not wakeup_adapter._has_ls_env():
        return _record_failure("agentapi_non_disponibile")

    runtime_dir = workspace_paths.get_runtime_dir(user_root=user_root)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    in_path = runtime_dir / "memory_digest_input.json"
    out_path = runtime_dir / "memory_digest_output.json"
    if out_path.is_file():
        try:
            out_path.unlink()
        except OSError:
            pass
    memory_manager.atomic_write_json(in_path, prep)

    expect_flag = f'--expect-convs "{",".join(expected_ids)}" ' if expected_ids else ""
    prefs_only_flag = f'--prefs-only-convs "{",".join(prefs_only_ids)}" ' if prefs_only_ids else ""
    ap_cfg_md = cfg_all.get("auto_procedures") if isinstance(cfg_all.get("auto_procedures"), dict) else {}
    ap_thresh = max(2, int(ap_cfg_md.get("trigger_threshold") or 2))
    prompt = (
        f"{memory_manager.MEMORY_DIGEST_MARKER} Distillazione silenziosa Memoria Operativa Back-Office.\n"
        f"1. Leggi `{in_path}` con `read_file` (contiene pending_sessions, rollup_candidates, existing_knowledge, open_todos, tracking_procedure_clusters).\n"
        "2. Per ogni conversazione in pending_sessions con `extract_mode` != `\"preferences_only\"` produci un episodio sintetico e chiaro "
        "(conv_id, date, title <=68 char leggibile da un umano es. 'Preventivo Meta Caraibica (PREV-2026-0008)' MAI 'Riepilogo del <data>', "
        "status: DONE|DRAFT|PENDING|BLOCKED, domain, entities[], files[] SOLO documenti utente .pdf/.docx/.xlsx/.eml MAI Skills/*.md o tools/*.py, "
        "summary <=240 char in italiano naturale senza gergo tecnico come UID/\\Seen/INBOX.Drafts/X-Unsent, notes eventuali gotcha). "
        "Se una chat è di test/irrilevante, inserisci comunque il suo conv_id in `processed_convs` con `{\"conv_id\":\"...\",\"skipped\":true,\"reason\":\"irrelevant\"}`. "
        "Per ogni conversazione con `extract_mode: \"preferences_only\"`: NON creare voci in `episodes`, `todo_ops`, `procedure_candidates` o `repetitive_task_signals`; "
        "estrai SOLO eventuali `preference` personali dell'utente in `knowledge_ops` (con `conv_id` valorizzato; MAI `lesson` o `fact` tecnici/dev) e inserisci comunque il suo `conv_id` in `processed_convs` con `{\"conv_id\":\"...\",\"skipped\":false,\"reason\":\"preferences_only\"}`. "
        "MAI includere password, token, API key, OTP o IBAN.\n"
        "3. Estrai eventuali knowledge_ops solo se chiaramente utili (kind: preference|fact|alias|lesson, "
        "scope: global|domain|entity, domain, entity, key, value, aliases[], confidence: tentative|confirmed). "
        "Compila sempre `aliases[]` con 2-4 parole chiave o sinonimi brevi di attivazione che l'utente potrebbe usare in futuro (es. [\"PDF\",\"stampa\",\"impaginazione\"] per una regola sui PDF) così il recall la intercetta sempre. "
        "Usa `confidence: \"tentative\"` di default alla 1ª osservazione; imposta `\"confirmed\"` solo se l'utente enuncia una regola/preferenza stabile ed esplicita o conferma una voce già in `existing_knowledge`. "
        "Confina sempre le eccezioni specifiche a scope='entity' o 'domain'.\n"
        "4. Estrai eventuali todo_ops (action: open_loop se pratica lasciata a metà / bozza non inviata, "
        "oppure close_loop con task_id se una chat chiude un open_todo esistente).\n"
        "5. Se rollup_candidates ha settimane/mesi, produci rollup_ops.weekly_summaries / monthly_summaries compatti.\n"
        "6. Se noti lavori multi-step ricorrenti (>=2 turni/tool, non già coperti da PROC-*/APROC-*/SYS-*) che trarrebbero beneficio da una procedura dedicata, segnalali in procedure_candidates[] (riutilizzando cluster_id da tracking_procedure_clusters se simile, con title, keywords[], friction_notes). Segnala anche eventuali repetitive_task_signals[] per SYS-004.\n"
        f"7. OBBLIGATORIO: scrivi il JSON finale di OUTPUT in `{out_path}` con `write_file` (DIVIETO ASSOLUTO di passare `{in_path}` ad apply-digest!) e poi lancia:\n"
        f"python tools/memory_manager.py --user-root \"{user_root}\" apply-digest --input \"{out_path}\" {expect_flag}{prefs_only_flag}--auto-proc-threshold {ap_thresh} --json\n"
        "8. SILENZIO NOTIFICA (OBBLIGATORIO): appena `apply-digest` risponde `\"ok\": true`, NON scrivere una risposta testuale finale di chiusura (che farebbe suonare la notifica desktop). Chiama subito `schedule(DurationSeconds=259200, Prompt='idle_cleanup')` e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): la chat resterà silenziosa e verrà eliminata automaticamente dopo pochi secondi dal completamento. Se in seguito ricevi un `<SYSTEM_MESSAGE>` di sistema (es. background task interrotti al riavvio di Antigravity), NON richiamare mai `schedule`: rispondi semplicemente `ok` e termina subito.\n"
        "Schema output JSON: "
        "{\"episodes\":[...],\"knowledge_ops\":[...],\"todo_ops\":[...],\"rollup_ops\":{\"weekly_summaries\":[],\"monthly_summaries\":[]},\"procedure_candidates\":[],\"repetitive_task_signals\":[],\"processed_convs\":[]}"
    )

    model = str(md_cfg.get("model") or "flash")
    title = f"Aggiornamento memoria operativa ({pending_count} chat)"
    res = wakeup_adapter.create_antigravity_conversation(
        prompt=prompt,
        title=title,
        model=model,
        tags=["watcher", "memory_digest"],
        timeout=15,
    )
    if not res.get("ok"):
        return _record_failure(str(res.get("error") or "Avvio distillatore fallito."))

    cid = str(res.get("conversation_id") or "").strip()
    app_dir = live_bridge.get_app_brain_dir()
    t_path = app_dir / cid / ".system_generated" / "logs" / "transcript.jsonl" if cid else None
    deadline = time.time() + 120.0
    last_reply = ""
    applied_by_agent = False
    tl_before_obj = memory_manager.load_timeline(user_root)
    tl_before = tl_before_obj.get("meta", {}).get("last_digest_at")
    exp_set = set(expected_ids)

    def _check_real_persistence() -> bool:
        tl_cur = memory_manager.load_timeline(user_root)
        tl_now = tl_cur.get("meta", {}).get("last_digest_at")
        if not tl_now or tl_now == tl_before:
            return False
        if not out_path.is_file() or out_path.stat().st_size < 10:
            return False
        if exp_set:
            proc_now = (tl_cur.get("meta") or {}).get("processed_convs") or {}
            handled = sum(1 for eid in exp_set if eid in proc_now)
            if handled == 0:
                return False
        return True

    while time.time() < deadline:
        if stop_ev is not None and stop_ev.wait(2.0):
            break
        elif stop_ev is None:
            time.sleep(2.0)
        if _check_real_persistence():
            applied_by_agent = True
            break
        if t_path is not None and t_path.is_file():
            parsed = live_bridge.parse_transcript_live(t_path)
            if parsed.get("phase") == "waiting_user" and parsed.get("last_reply"):
                last_reply = str(parsed["last_reply"])
                if _check_real_persistence():
                    applied_by_agent = True
                break

    apply_res: Optional[Dict[str, Any]] = None
    if not applied_by_agent:
        parsed_obj: Optional[Dict[str, Any]] = None
        if out_path.is_file():
            try:
                parsed_obj = json.loads(out_path.read_text(encoding="utf-8"))
            except Exception:
                parsed_obj = None
        if parsed_obj is None and last_reply:
            m_json = re.search(r"\{[\s\S]*\"episodes\"[\s\S]*\}", last_reply)
            if m_json:
                try:
                    parsed_obj = json.loads(m_json.group(0))
                except Exception:
                    parsed_obj = None
        if isinstance(parsed_obj, dict):
            try:
                apply_res = memory_manager.apply_digest(
                    parsed_obj,
                    user_root=user_root,
                    expected_conv_ids=expected_ids or None,
                    prefs_only_conv_ids=prefs_only_ids or None,
                    brain_dir=brain_dir,
                    auto_proc_threshold=ap_thresh,
                )
            except Exception as exc:
                if logger:
                    logger.warning("Errore apply_digest fallback: %s", exc)
                return _record_failure(f"fallback_exception: {exc}")

    succeeded = applied_by_agent or bool(apply_res and apply_res.get("ok"))
    if not succeeded:
        err_detail = str((apply_res or {}).get("error") or "digest_not_applied_by_agent")
        if logger:
            logger.warning("Memory digest fallito: cid=%s err=%s", cid, err_detail)
        fail_res = _record_failure(err_detail)
        fail_res["conversation_id"] = cid
        return fail_res

    # Successo reale -> reset circuit breaker (preservando last_scheduled_slot) + pulizia vecchie chat digest
    prev_slot = str(md_state.get("last_scheduled_slot") or "")
    _save_memory_digest_state(
        user_root,
        {
            "consecutive_failures": 0,
            "last_failed_batch_sig": "",
            "cooldown_until": 0.0,
            "last_error": "",
            "last_scheduled_slot": prev_slot,
            "last_success_at": memory_manager.now_iso(),
        },
    )
    try:
        cleanup_res = wakeup_adapter.cleanup_memory_digest_conversations(keep_id=cid)
        if logger and cleanup_res.get("deleted_count"):
            logger.info("Pulite %s vecchie chat 'Aggiornamento memoria operativa'.", cleanup_res.get("deleted_count"))
        if logger and cleanup_res.get("errors"):
            logger.warning("Errori pulizia vecchie chat memory_digest: %s", cleanup_res.get("errors"))
    except Exception:
        pass

    if cid:
        _schedule_silent_conversation_delete(
            target_cid=cid,
            stop_ev=stop_ev,
            logger=logger,
            label="memory_digest",
            delay_sec=4.0,
            retry_delay_sec=4.0,
        )

    if md_cfg.get("git_autosync", False):
        try:
            import user_repo_git  # type: ignore

            mem_dir = workspace_paths.get_user_memory_dir(user_root=user_root)
            mem_files = [p for p in (mem_dir / "timeline.json", mem_dir / "knowledge.json", mem_dir / "episodes_archive.jsonl") if p.is_file()]
            if mem_files:
                user_repo_git.commit_and_push_paths(user_root, mem_files, "memory-digest: aggiornamento memoria operativa", push=True)
        except Exception as exc:
            if logger:
                logger.warning("Errore git_autosync memory_digest: %s", exc)

    if logger:
        logger.info("Memory digest completato: pending=%s cid=%s applied_by_agent=%s", pending_count, cid, applied_by_agent)
    return {
        "ok": True,
        "pending_count": pending_count,
        "needs_rollup": needs_rollup,
        "conversation_id": cid,
        "applied_by_agent": applied_by_agent,
        "apply_result": apply_res,
    }


# ---------------------------------------------------------------------------
# Auto-Optimizer Silenzioso ogni 3 Giorni (SYS-004 v2.1)
# ---------------------------------------------------------------------------

def _get_auto_optimizer_state_path(user_root: Path) -> Path:
    return workspace_paths.get_runtime_dir(user_root=user_root) / "auto_optimizer_state.json"


def _load_auto_optimizer_state(user_root: Path) -> Dict[str, Any]:
    path = _get_auto_optimizer_state_path(user_root)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_auto_optimizer_state(user_root: Path, state: Dict[str, Any]) -> None:
    try:
        path = _get_auto_optimizer_state_path(user_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def _load_optimizer_engine_module(engine_root: Optional[Path] = None) -> Optional[Any]:
    import importlib.util
    eng = engine_root or workspace_paths.get_engine_root()
    script_path = eng / "Procedure" / "_sistema" / "SYS-004-potenziamento-e-manutenzione-log" / "optimizer_engine.py"
    if not script_path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_backoffice_sys004_optimizer_engine", str(script_path))
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _parse_iso_ts(raw: Any) -> Optional[float]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def should_run_scheduled_auto_optimizer(
    opt_cfg: Dict[str, Any],
    state: Dict[str, Any],
    now_dt: Optional[datetime.datetime] = None,
    optimizer_last_run_iso: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Valuta se è il momento di eseguire il ciclo silenzioso SYS-004 (default ogni 72h).
    Non scrive su disco; il chiamante inizializza `first_seen_at` se necessario.
    """
    if not isinstance(opt_cfg, dict) or not opt_cfg.get("enabled", True):
        return False, "disabled"

    now_local = now_dt if now_dt is not None else datetime.datetime.now()
    now_utc_ts = (
        now_local.astimezone(datetime.timezone.utc).timestamp()
        if now_local.tzinfo is not None
        else time.time()
    )

    if float((state or {}).get("cooldown_until") or 0.0) > now_utc_ts:
        return False, "failure_cooldown"

    h_start = int(opt_cfg.get("preferred_hour_start", 9))
    h_end = int(opt_cfg.get("preferred_hour_end", 20))
    if h_start < h_end and not (h_start <= now_local.hour < h_end):
        return False, "outside_preferred_hours"

    interval_hours = max(1.0, float(opt_cfg.get("interval_hours") or 72.0))
    baseline_candidates = [
        _parse_iso_ts((state or {}).get("last_success_at")),
        _parse_iso_ts((state or {}).get("last_check_noop_at")),
        _parse_iso_ts(optimizer_last_run_iso),
    ]
    valid_baselines = [ts for ts in baseline_candidates if ts is not None]
    if valid_baselines:
        latest_ts = max(valid_baselines)
        elapsed_h = (now_utc_ts - latest_ts) / 3600.0
        if elapsed_h >= interval_hours:
            return True, "due"
        return False, f"waiting_interval ({elapsed_h:.1f}h/{interval_hours:.0f}h)"

    first_seen_ts = _parse_iso_ts((state or {}).get("first_seen_at"))
    if first_seen_ts is None:
        return False, "init_first_seen"
    elapsed_first_h = (now_utc_ts - first_seen_ts) / 3600.0
    if elapsed_first_h >= min(24.0, interval_hours):
        return True, "due_first_run"
    return False, f"first_run_grace ({elapsed_first_h:.1f}h/24h)"


def _resolve_auto_optimizer_model(opt_cfg: Dict[str, Any], role: str) -> str:
    """Seleziona il modello per il loop SYS-004 garantendo che non scenda mai su helium-* (né legacy hydrogen-*)."""
    is_maint = str(role or "").strip().lower() == "maintainer"
    default_alias = "orchestrator" if is_maint else "neon_medium"
    raw = str(
        opt_cfg.get("maintainer_model" if is_maint else "client_model")
        or opt_cfg.get("model")
        or default_alias
    ).strip()
    low = raw.lower()
    resolved = wakeup_adapter.resolve_agy_model(raw).lower()
    if low in ("", "pro", "flash", "flash_lite") or "helium" in low or "helium" in resolved or "hydrogen" in low or "hydrogen" in resolved:
        return default_alias
    return raw


def run_auto_optimizer_batch(
    user_root: Path,
    rules_cfg: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    force: bool = False,
    stop_ev: Optional[threading.Event] = None,
    logger: Optional[logging.Logger] = None,
    brain_dir: Optional[Path] = None,
    check_inbox: bool = True,
) -> Dict[str, Any]:
    """
    Job periodico silenzioso ogni 3 giorni (72h) per SYS-004 v2.1:
    1. Pre-check deterministico a 0 token (`probe_pending_work`).
    2. Su PC Manutentore con repo sporco o branch != main: 0 token sprecati + notifica proattiva (throttled 24h).
    3. Altrimenti avvia 1 conversazione silenziosa (`pro`) nel progetto Centro Notifiche con marker `[AUTO_OPTIMIZER]`,
       monitora completamento e pulisce automaticamente la chat di servizio.
    """
    engine_root = workspace_paths.get_engine_root()
    cfg_all = rules_cfg if isinstance(rules_cfg, dict) else load_watcher_rules(get_rules_path(user_root))
    opt_cfg = cfg_all.get("auto_optimizer") if isinstance(cfg_all.get("auto_optimizer"), dict) else {}
    if not force and not opt_cfg.get("enabled", True):
        return {"ok": True, "skipped": True, "reason": "disabled"}

    opt_state = _load_auto_optimizer_state(user_root)
    now_ts = time.time()
    if not force and float(opt_state.get("cooldown_until") or 0.0) > now_ts:
        return {
            "ok": True,
            "skipped": True,
            "reason": "failure_cooldown",
            "cooldown_until": float(opt_state.get("cooldown_until") or 0.0),
        }

    opt_mod = _load_optimizer_engine_module(engine_root)
    if opt_mod is None:
        return {"ok": False, "error": "optimizer_engine_not_found"}

    scan_limit = max(5, int(opt_cfg.get("scan_limit") or 40))
    min_friction = max(1, int(opt_cfg.get("min_friction_score") or 5))
    max_proposals = max(1, int(opt_cfg.get("max_proposals_per_run") or 3))
    probe = opt_mod.probe_pending_work(
        engine_root=engine_root,
        user_root=user_root,
        limit=scan_limit,
        brain_dir=brain_dir,
        check_inbox=check_inbox,
        min_friction=min_friction,
        check_changelog=bool(check_inbox),
        increment_changelog_cycle=bool(check_inbox) and (not dry_run),
    )
    if not probe.get("should_run"):
        if not dry_run:
            opt_state["last_check_noop_at"] = opt_mod.now_iso()
            opt_state.setdefault("first_seen_at", opt_mod.now_iso())
            _save_auto_optimizer_state(user_root, opt_state)
        return {"ok": True, "skipped": True, "reason": "nothing_pending", "probe": probe}

    if dry_run:
        return {"ok": True, "dry_run": True, "probe": probe}

    env_info = probe.get("environment") or {}
    if env_info.get("is_maintainer") and not env_info.get("can_auto_publish"):
        last_dirty_ts = _parse_iso_ts(opt_state.get("last_dirty_alert_at"))
        should_notify = force or (last_dirty_ts is None) or ((now_ts - last_dirty_ts) >= 86400.0)
        notified = False
        if should_notify:
            branch = env_info.get("branch") or "?"
            dirty_cnt = int(env_info.get("dirty_tracked_count") or 0)
            inbox_cnt = int(probe.get("inbox_pending_count") or 0)
            local_cnt = int(probe.get("actionable_local_count") or 0)
            nb_res = opt_mod.notify_maintainer_blocked(
                engine_root=engine_root,
                user_root=user_root,
                title="Ottimizzazione automatica rimandata (repo non pulito)",
                body=f"Branch '{branch}', {dirty_cnt} file modificati non committati. In attesa: {inbox_cnt} bundle inbox, {local_cnt} chat locali.",
                details="Committa o pulisci il repo su main, poi scrivi 'Fai partire l'ottimizzazione' oppure attendi il prossimo ciclo.",
                send_toast=True,
                state_db=get_default_state_db(user_root),
            )
            if logger:
                logger.info(
                    "Auto-optimizer rimandato (repo non pulito): branch=%s dirty=%d inbox=%d local=%d notified=True event_id=%s",
                    branch,
                    dirty_cnt,
                    inbox_cnt,
                    local_cnt,
                    nb_res.get("event_id") if isinstance(nb_res, dict) else None,
                )
                if isinstance(nb_res, dict) and nb_res.get("event_error"):
                    logger.warning("SYS-004 notify_maintainer_blocked event_error: %s", nb_res["event_error"])
                if isinstance(nb_res, dict) and nb_res.get("bacheca_error"):
                    logger.warning("SYS-004 notify_maintainer_blocked bacheca_error: %s", nb_res["bacheca_error"])
            opt_state["last_dirty_alert_at"] = opt_mod.now_iso()
            _save_auto_optimizer_state(user_root, opt_state)
            notified = True
            return {
                "ok": True,
                "skipped": True,
                "reason": "maintainer_tree_dirty_or_wrong_branch",
                "notified": notified,
                "notify_result": nb_res,
                "environment": env_info,
            }
        return {
            "ok": True,
            "skipped": True,
            "reason": "maintainer_tree_dirty_or_wrong_branch",
            "notified": notified,
            "environment": env_info,
        }

    max_failures = max(1, int(opt_cfg.get("max_consecutive_failures") or 2))
    cooldown_min = max(30, int(opt_cfg.get("failure_cooldown_minutes") or 720))

    def _record_opt_failure(err_msg: str) -> Dict[str, Any]:
        fails = int(opt_state.get("consecutive_failures") or 0) + 1
        cd_until = (time.time() + cooldown_min * 60.0) if fails >= max_failures else 0.0
        opt_state.update({
            "consecutive_failures": fails,
            "cooldown_until": cd_until,
            "last_error": err_msg[:300],
            "updated_at": opt_mod.now_iso(),
        })
        _save_auto_optimizer_state(user_root, opt_state)
        return {"ok": False, "error": err_msg, "consecutive_failures": fails, "cooldown_armed": cd_until > 0}

    if not wakeup_adapter.has_agentapi_runtime() and not wakeup_adapter._has_ls_env():
        return _record_opt_failure("agentapi_non_disponibile")

    role = str(env_info.get("role") or "client")
    silence_rule = (
        "SILENZIO NOTIFICA (OBBLIGATORIO): al termine dell'esecuzione NON scrivere una risposta testuale finale di chiusura "
        "(che farebbe suonare la notifica desktop). Chiama subito `schedule(DurationSeconds=259200, Prompt='idle_cleanup')` "
        "e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni). Se in seguito ricevi un `<SYSTEM_MESSAGE>` di sistema, rispondi solo `ok` e termina subito."
    )
    single_chat_rule = (
        "ESECUZIONE SNELLA IN 1 SOLA CHAT (OBBLIGATORIO): "
        "opera direttamente in questa singola conversazione con Zero-Waste Tooling (niente subagenti a cascata)."
    )
    if role == "maintainer":
        changelog_cnt = int(probe.get("changelog_pending_count") or 0)
        changelog_step = ""
        if changelog_cnt > 0:
            changelog_step = (
                f"3b. Monitoraggio Changelog Antigravity ({changelog_cnt} release non ancora analizzate): "
                "esegui `python \"Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/changelog_tracker.py\" export-pending --json` e applica il "
                "**Filtro Rigoroso di Azionabilità Concreta**: per ogni nuova release con `product == \"models\"` (nuovo modello o upgrade di famiglia) crea **SEMPRE** una card Corsia Gialla (`create-proposal --category game_changer --notify` sui file di configurazione modelli della suite, es. `tools/watcher/wakeup_adapter.py,tools/watcher/backoffice_watcher.py,installer/ui/index.html`) — VIETATO silenziarla con `analyzed_no_action`. "
                "Per gli altri prodotti (`hub`, ecc.), proponi una card in Corsia Gialla (`changelog_tracker.py create-proposal --product <p> --version <v> --category <game_changer|risk_warning> --title \"...\" --problem \"...\" --fix \"...\" --reason \"...\" --target-files \"...\" --notify --json`) "
                "SOLO se una novità o breaking change di Antigravity ha un'applicazione concreta, verificata sul codice reale della suite e immediatamente implementabile su file esistenti (o risolve un rischio/workaround reale verificato). "
                "VIETATO notificare spunti generici o idee future senza target reale nella suite: marca le release senza azioni concrete con "
                "`changelog_tracker.py mark-analyzed --product <p> --version <v> --status analyzed_no_action --summary \"...\" --json` (0 notifiche).\n"
            )
        prompt = (
            f"{opt_mod.AUTO_OPTIMIZER_MARKER} Ciclo automatico silenzioso SYS-004 v2.5 (trigger=watcher_auto, role=maintainer).\n"
            f"0. {single_chat_rule}\n"
            "1. Leggi `Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/PROCEDURA.md` e "
            "`Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/sotto-procedure/elaborazione-inbox-manutentore.md`.\n"
            f"2. Esegui `optimizer_engine.py prepare --limit {scan_limit} --min-friction {min_friction} --json` (ispeziona con `inspect --top 5 --min-friction {min_friction}`), "
            "scarica i bundle pendenti con `python tools/engine_proposals_inbox.py fetch --all-pending --json` e lancia subito "
            "`python \"Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py\" analyze-bundle --json` per il cross-diff deterministico.\n"
            f"3. Budget per ciclo (OBBLIGATORIO): elabora e auto-applica in Corsia Verde AL MASSIMO {max_proposals} fix/miglioramenti per giro "
            "(ordinati per `clients_count` desc, `severity` desc; eventuali proposte eccedenti restano `pending` per il ciclo successivo):\n"
            "   - Piramide conoscenza: NON toccare `AGENTS.md` (sempre Corsia Gialla); risolvi prima nel codice deterministico (+ `hint` su errore), poi nella Skill (`<= 15 KB`) o in sotto-spoke `Skills/<dominio>/*.md`.\n"
            "   - Corsia Verde (zero-HITL — auto-applica, testa e pubblica): bugfix, prevenzione errori, fallback difensivi, fix di quoting/path/encoding, aggiornamenti Skills/sotto-spoke e `Procedure/_sistema/` — "
            "anche su `docs_sidecar.py`, `backoffice_watcher.py`, `server.mjs`, `tools/*`, `.agents/plugins/*` — purché non distruttivi e con test verdi. "
            "Verifica con `py_compile`/`node --check` e SOLO gli unit test pertinenti ai file toccati (VIETATO lanciare l'intera test suite del repo), "
            "registra con `optimizer_engine.py log-run --trigger watcher_auto ...`, fai `ack` solo dei bundle senza proposte bloccate, "
            "fai commit atomico `chore(auto-opt): ...` (includendo `Manutentore/OTTIMIZZAZIONI_APPLICATE.md`) + `git push origin main` "
            "+ `python tools/engine_auto_update.py publish --dry-run --json` -> `publish --json`.\n"
            "   - Corsia Gialla (chiedi approvazione nel Centro Notifiche SOLO quando serve davvero): cambio architetturale, sostituzione di un algoritmo core, "
            "operazione potenzialmente distruttiva (es. modifica/sintesi di `AGENTS.md`, eliminazione file o rimozione consistente di codice/regole, modifiche a Vault `tools/credentials_manager.py`, "
            "`tools/engine_auto_update.py`, `installer/`, `remote_support_worker/`), `is_large_patch` / `is_destructive_patch`, oppure test fallito. "
            "NON auto-applicare; annota in `log-run --blocked ...`, lascia il bundle `pending` e avvisa il Manutentore con "
            "`optimizer_engine.py notify-blocked --title \"...\" --body \"...\" --problem \"<qual è il problema in 1-2 frasi chiare>\" --fix \"<come è stato pensato il fix in 1-2 frasi chiare>\" --reason \"<perché serve approvazione>\" --bundle-id \"<bundle_id>\" --proposal-id \"<PROP-XX>\" --json`.\n"
            f"{changelog_step}"
            "4. COME ULTIMISSIMO COMANDO (SOLO dopo aver completato `git push origin main` + `publish --json` e/o eventuali `notify-blocked`): "
            "esegui `python \"Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py\" mark-analyzed --json` "
            "(è il segnale finale che il ciclo è concluso per il watcher).\n"
            f"5. {silence_rule}"
        )
    else:
        prompt = (
            f"{opt_mod.AUTO_OPTIMIZER_MARKER} Ciclo automatico silenzioso SYS-004 v2.3 (trigger=watcher_auto, role=client).\n"
            f"0. {single_chat_rule}\n"
            "1. Leggi `Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/PROCEDURA.md`.\n"
            f"2. Esegui `optimizer_engine.py prepare --limit {scan_limit} --min-friction {min_friction} --json`, ispeziona solo le chat con attrito reale (`inspect --top 5 --min-friction {min_friction}`), "
            "gestisci eventuali `APROC-*` locali (soglia 2; per attriti iper-specifici utente alla 1a occorrenza salva anche una breve lezione locale via "
            "`memory_manager.py remember --kind lesson --source inferred`), impacchetta/sanitizza e invia eventuali proposte Engine al Drop-Box "
            "(`pack --sanitize` + `upload`), e aggiorna sempre il cursore con `mark-analyzed`.\n"
            f"3. {silence_rule}"
        )

    model = _resolve_auto_optimizer_model(opt_cfg, role)
    title = "Ottimizzazione automatica sistema (SYS-004)"
    res = wakeup_adapter.create_antigravity_conversation(
        prompt=prompt,
        title=title,
        model=model,
        tags=["watcher", "auto_optimizer"],
        timeout=20,
    )
    if not res.get("ok"):
        return _record_opt_failure(str(res.get("error") or "Avvio auto_optimizer fallito."))

    cid = str(res.get("conversation_id") or "").strip()
    before_state = opt_mod.load_optimizer_state(user_root, engine_root=engine_root)
    before_last_run = before_state.get("last_run_at")
    changelog_db_file = engine_root / "Manutentore" / "antigravity_changelog.sqlite"
    before_cl_mtime = changelog_db_file.stat().st_mtime if changelog_db_file.is_file() else 0.0

    deadline = time.time() + 900.0
    completed = False
    while time.time() < deadline:
        if stop_ev is not None and stop_ev.is_set():
            break
        cur_state = opt_mod.load_optimizer_state(user_root, engine_root=engine_root)
        cur_last_run = cur_state.get("last_run_at")
        cur_cl_mtime = changelog_db_file.stat().st_mtime if changelog_db_file.is_file() else 0.0
        if (cur_last_run and cur_last_run != before_last_run) or (cur_cl_mtime > before_cl_mtime):
            completed = True
            break
        if stop_ev is not None:
            if stop_ev.wait(5.0):
                break
        else:
            time.sleep(5.0)

    if not completed:
        if logger:
            logger.warning("Auto-optimizer timeout/non completato: cid=%s role=%s", cid, role)
        fail_res = _record_opt_failure("auto_optimizer_timeout_or_no_state_change")
        fail_res["conversation_id"] = cid
        return fail_res

    opt_state.update({
        "consecutive_failures": 0,
        "cooldown_until": 0.0,
        "last_error": "",
        "last_success_at": opt_mod.now_iso(),
        "last_role": role,
        "last_conversation_id": cid,
    })
    _save_auto_optimizer_state(user_root, opt_state)

    try:
        wakeup_adapter.cleanup_memory_digest_conversations(
            keep_id=cid,
            title_prefix="Ottimizzazione automatica sistema",
            tag="auto_optimizer",
        )
    except Exception:
        pass

    if cid:
        _schedule_silent_conversation_delete(
            target_cid=cid,
            stop_ev=stop_ev,
            logger=logger,
            label="auto_optimizer",
            delay_sec=10.0,
            retry_delay_sec=5.0,
        )

    if logger:
        logger.info("Auto-optimizer completato: role=%s cid=%s", role, cid)
    return {"ok": True, "role": role, "conversation_id": cid}


def handle_optimizer_decision(
    user_root: Path,
    store: WatcherStateStore,
    data: Dict[str, Any],
    *,
    rules_cfg: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    stop_ev: Optional[threading.Event] = None,
    sync_badge_cb: Optional[Callable[[], None]] = None,
    logger: Optional[logging.Logger] = None,
    engine_root_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Gestisce la decisione del Manutentore dal Centro Notifiche su una proposta Corsia Gialla:
    - `reject`: 100% deterministico, 0 token, aggiorna manifest.json, ack bundle se chiuso,
      diario OTTIMIZZAZIONI_APPLICATE.md, bacheca locale e stato evento.
    - `approve`: verifica clean tree su main, poi avvia 1 singola chat silenziosa con
      modello `_resolve_auto_optimizer_model(opt_cfg, "maintainer")` (Orchestrator, MAI helium/hydrogen)
      e monitora l'esito fino a completamento/cleanup silenzioso.
    """
    ev_id_raw = data.get("event_id") if data.get("event_id") is not None else data.get("id")
    if ev_id_raw is None or not str(ev_id_raw).isdigit():
        return {"ok": False, "error": "event_id_mancante", "message": "Identificativo notifica non valido."}
    ev_id = int(str(ev_id_raw))
    decision = str(data.get("decision") or "").strip().lower()
    if decision not in ("approve", "reject"):
        return {"ok": False, "error": "decisione_non_valida", "message": "Decisione non valida (usa approve o reject)."}
    note = str(data.get("note") or "").strip()

    evs = store.recent_events(unread_only=False, limit=150)
    ev = next((item for item in evs if int(item.get("id") or 0) == ev_id), None)
    if not ev:
        return {"ok": False, "error": "evento_non_trovato", "message": "Notifica non trovata."}

    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    existing_dec = payload.get("opt_decision") if isinstance(payload.get("opt_decision"), dict) else {}
    existing_st = str(existing_dec.get("status") or "").strip().lower()
    if existing_st in ("running", "approved"):
        return {
            "ok": False,
            "error": "already_in_progress_or_applied",
            "message": "Decisione già in corso o già applicata.",
        }

    engine_root = Path(engine_root_override).resolve() if engine_root_override else workspace_paths.get_engine_root()
    opt_mod = _load_optimizer_engine_module(engine_root) or _load_optimizer_engine_module(ENGINE_ROOT)
    if opt_mod is None:
        return {"ok": False, "error": "optimizer_engine_not_found", "message": "Motore SYS-004 non disponibile."}

    stored_rev = payload.get("optimizer_review") if isinstance(payload.get("optimizer_review"), dict) else {}
    review_ctx = opt_mod.resolve_proposal_review_context(
        engine_root=engine_root,
        bundle_id=str(stored_rev.get("bundle_id") or ""),
        proposal_id=str(stored_rev.get("proposal_id") or ""),
        title=str(ev.get("title") or ""),
        summary=str(payload.get("summary") or ""),
        details=str(payload.get("details") or ""),
        kind=str(stored_rev.get("kind") or ""),
        reason=str(stored_rev.get("block_reason") or ""),
    )
    bundle_id = str(review_ctx.get("bundle_id") or "").strip()
    proposal_id = str(review_ctx.get("proposal_id") or "").strip()
    proposal_folder = str(review_ctx.get("proposal_folder") or "").strip()
    now_iso_str = opt_mod.now_iso()

    def _call_sync_badge() -> None:
        if sync_badge_cb:
            try:
                sync_badge_cb()
            except Exception:
                pass

    if decision == "reject":
        if bundle_id and proposal_id:
            try:
                opt_mod.record_proposal_decision_in_manifest(
                    engine_root=engine_root,
                    bundle_id=bundle_id,
                    proposal_id=proposal_id,
                    status="rejected",
                    note=note,
                    event_id=ev_id,
                )
            except Exception as exc_m:
                if logger:
                    logger.warning("Errore aggiornamento manifest su reject %s/%s: %s", bundle_id, proposal_id, exc_m)

        # Verifica se restano altre notifiche Corsia Gialla pendenti sullo stesso bundle
        other_pending_same_bundle = False
        if bundle_id:
            for other in evs:
                if int(other.get("id") or 0) == ev_id:
                    continue
                if str(other.get("source") or "").lower() != "auto_optimizer":
                    continue
                o_pl = other.get("payload") if isinstance(other.get("payload"), dict) else {}
                if o_pl.get("dismissed_at"):
                    continue
                o_dec = o_pl.get("opt_decision") if isinstance(o_pl.get("opt_decision"), dict) else {}
                if str(o_dec.get("status") or "").lower() in ("approved", "rejected"):
                    continue
                o_rev = o_pl.get("optimizer_review") if isinstance(o_pl.get("optimizer_review"), dict) else {}
                o_bid = str(o_rev.get("bundle_id") or "")
                if not o_bid:
                    o_txt = f"{other.get('title') or ''} {o_pl.get('summary') or ''} {o_pl.get('details') or ''}"
                    if bundle_id in o_txt:
                        o_bid = bundle_id
                if o_bid == bundle_id:
                    other_pending_same_bundle = True
                    break

        if bundle_id and not other_pending_same_bundle:
            inbox_dir = workspace_paths.get_maintainer_proposals_inbox_dir(engine_root=engine_root)
            mf_path = inbox_dir / bundle_id / "manifest.json"
            if mf_path.is_file():
                try:
                    m_obj = json.loads(mf_path.read_text(encoding="utf-8-sig"))
                    if isinstance(m_obj, dict):
                        m_obj["maintainer_status"] = "processed"
                        m_obj["maintainer_notes"] = f"Scartata {proposal_id or 'proposta'} da Centro Notifiche" + (f": {note}" if note else "")
                        opt_mod._atomic_write_json(mf_path, m_obj)
                except Exception:
                    pass
            is_local_changelog = bundle_id.startswith("AGY-CHANGELOG-")
            if not is_local_changelog:
                try:
                    from tools import engine_proposals_inbox as epi

                    if inbox_dir.is_dir():
                        epi.build_aggregated_summary(inbox_dir)
                    if not dry_run:
                        relay_url, m_key = epi.load_maintainer_config()
                        if m_key:
                            epi.ack_proposal(
                                relay_url,
                                m_key,
                                bundle_id,
                                status="processed",
                                notes=f"Scartata {proposal_id or 'proposta'} da Centro Notifiche" + (f": {note}" if note else ""),
                                out_dir=inbox_dir,
                            )
                except Exception as exc_ack:
                    if logger:
                        logger.warning("Ack remoto bundle %s su reject non riuscito (locale aggiornato): %s", bundle_id, exc_ack)

        label_prop = proposal_id or str(ev.get("title") or "proposta")
        try:
            opt_mod.append_optimization_log(
                engine_root=engine_root,
                trigger="manual",
                summary=f"Decisione Centro Notifiche: scartata {label_prop}",
                skipped=[f"{label_prop} (scartata dal Manutentore" + (f": {note})" if note else ")")],
                bundles=[bundle_id] if bundle_id else [],
            )
        except Exception as exc_log:
            if logger:
                logger.warning("Errore scrittura diario su reject: %s", exc_log)

        try:
            opt_mod.remove_sys004_bacheca_entries(
                user_root,
                [proposal_id, bundle_id, str(ev.get("title") or "")[:40]],
            )
        except Exception:
            pass

        opt_decision = {
            "status": "rejected",
            "decision": "reject",
            "bundle_id": bundle_id,
            "proposal_id": proposal_id,
            "note": note,
            "decided_at": now_iso_str,
            "updated_at": now_iso_str,
            "completed_at": now_iso_str,
            "message": f"Proposta {proposal_id} scartata e archiviata.".replace("  ", " ").strip(),
        }
        store.update_event_payload(ev_id, {"opt_decision": opt_decision})
        store.mark_read(ev_id)
        _call_sync_badge()
        return {
            "ok": True,
            "decision": "reject",
            "opt_decision": opt_decision,
            "message": opt_decision["message"],
        }

    # --- Branch APPROVE ---
    if not dry_run:
        env_info = opt_mod.detect_environment_role(engine_root, user_root)
        if not env_info.get("can_auto_publish"):
            br = env_info.get("branch") or "?"
            dirty_cnt = int(env_info.get("dirty_tracked_count") or 0)
            return {
                "ok": False,
                "error": "dirty_tree",
                "message": f"Repository Engine non pronto (branch={br}, file modificati={dirty_cnt}). Committa o pulisci prima di applicare.",
            }
        if not wakeup_adapter.has_agentapi_runtime() and not wakeup_adapter._has_ls_env():
            return {
                "ok": False,
                "error": "agentapi_non_disponibile",
                "message": "Antigravity non raggiungibile in questo momento. Apri Antigravity e riprova.",
            }

    cfg_all = rules_cfg if isinstance(rules_cfg, dict) else load_watcher_rules(get_rules_path(user_root))
    opt_cfg = cfg_all.get("auto_optimizer") if isinstance(cfg_all.get("auto_optimizer"), dict) else {}
    model = _resolve_auto_optimizer_model(opt_cfg, "maintainer")

    opt_decision = {
        "status": "running",
        "decision": "approve",
        "bundle_id": bundle_id,
        "proposal_id": proposal_id,
        "note": note,
        "model": model,
        "started_at": now_iso_str,
        "updated_at": now_iso_str,
        "completed_at": None,
        "message": f"Applicazione di {proposal_id or 'proposta'} in corso in background...",
    }
    store.update_event_payload(ev_id, {"opt_decision": opt_decision})
    store.mark_read(ev_id)
    _call_sync_badge()

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "decision": "approve",
            "model": model,
            "opt_decision": opt_decision,
            "message": "Simulazione: approvazione registrata.",
        }

    def _bg_apply() -> None:
        silence_rule = (
            "SILENZIO NOTIFICA (OBBLIGATORIO): al termine dell'esecuzione NON scrivere una risposta testuale finale di chiusura "
            "(che farebbe suonare la notifica desktop). Chiama subito `schedule(DurationSeconds=259200, Prompt='idle_cleanup')` "
            "e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni)."
        )
        single_chat_rule = (
            "ESECUZIONE SNELLA IN 1 SOLA CHAT (OBBLIGATORIO): "
            "opera direttamente in questa singola conversazione con Zero-Waste Tooling."
        )
        prop_md_p = str(review_ctx.get("proposal_md_path") or "")
        patch_p = str(review_ctx.get("patch_diff_path") or "")
        note_line = f"\n- Nota aggiuntiva del Manutentore: {note}" if note else ""
        opt_cli = 'python "Procedure/_sistema/SYS-004-potenziamento-e-manutenzione-log/optimizer_engine.py"'
        is_local_changelog = bundle_id.startswith("AGY-CHANGELOG-")
        apply_step = (
            "2. Leggi PROPOSAL.md (specifica concreta basata su un aggiornamento di Antigravity; `patch.diff` può essere `N/D`). "
            "Se utile consulta la doc ufficiale `.md` citata in PROPOSAL.md, poi implementa la modifica sui file target su `main` preservando i commit recenti su HEAD.\n"
            if is_local_changelog
            else "2. Leggi PROPOSAL.md e patch.diff, applica la modifica su `main` in modo semantico preservando eventuali commit recenti su HEAD.\n"
        )
        ack_step = (
            ""
            if is_local_changelog
            else f"   b) Se non restano altre proposte bloccate nel bundle `{bundle_id}`, marca il bundle con `python tools/engine_proposals_inbox.py ack \"{bundle_id}\" --status processed --notes \"Approvata {proposal_id} da Centro Notifiche\" --json`.\n"
        )
        prompt = (
            f"{opt_mod.AUTO_OPTIMIZER_MARKER} Approvazione esplicita Manutentore dal Centro Notifiche (event_id={ev_id}).\n"
            f"0. {single_chat_rule}\n"
            f"1. Il Manutentore ha APPROVATO l'applicazione della proposta Corsia Gialla:\n"
            f"   - Bundle: {bundle_id or 'N/D'}\n"
            f"   - Proposta: {proposal_id or ev.get('title')} ({proposal_folder or 'N/D'})\n"
            f"   - PROPOSAL.md: {prop_md_p or 'vedi summary/details'}\n"
            f"   - patch.diff: {patch_p or 'N/D'}{note_line}\n"
            f"   - Riepilogo: {str(payload.get('summary') or '')[:500]}\n"
            f"{apply_step}"
            f"3. Verifica con `python -m py_compile` / `node --check` sui file toccati e lancia SOLO gli unit test pertinenti ai file modificati (VIETATO lanciare l'intera test suite del repo).\n"
            f"4. Se un test fallisce: annulla le modifiche (`git checkout -- <file>`) e registra l'errore con:\n"
            f"   `{opt_cli} record-decision-result --event-id {ev_id} --status error --bundle-id \"{bundle_id}\" --proposal-id \"{proposal_id}\" --message \"<motivo breve>\" --json`\n"
            f"5. Se i test passano, esegui IN QUESTO ORDINE ESATTO:\n"
            f"   a) Aggiorna il diario con `{opt_cli} log-run --trigger manual --summary \"Approvata {proposal_id or 'proposta'} da Centro Notifiche\" --applied \"{proposal_id or ev.get('title')}\" --bundles \"{bundle_id}\" --tests \"OK\" --published --json`.\n"
            f"{ack_step}"
            f"   c) Commit atomico su `main` (`git add <file_toccati> Manutentore/OTTIMIZZAZIONI_APPLICATE.md`, `git commit -m \"chore(auto-opt): approvata {proposal_id or 'proposta'}\"`, `git push origin main`), ricava `<sha>` con `git rev-parse --short HEAD` e pubblica la release `SYS-005` (`python tools/engine_auto_update.py publish --dry-run --json` -> `publish --json`).\n"
            f"   d) COME ULTIMISSIMO COMANDO (SOLO dopo che `git push` e `publish` sono andati a buon fine; è il segnale di completamento per il watcher), registra l'esito nel Centro Notifiche:\n"
            f"      `{opt_cli} record-decision-result --event-id {ev_id} --status approved --commit \"<sha>\" --published --bundle-id \"{bundle_id}\" --proposal-id \"{proposal_id}\" --message \"Approvata, testata e pubblicata su main/release.\" --json`\n"
            f"6. {silence_rule}"
        )
        res = wakeup_adapter.create_antigravity_conversation(
            prompt=prompt,
            title=f"Approvazione {proposal_id or 'proposta'} (SYS-004)",
            model=model,
            tags=["watcher", "auto_optimizer"],
            timeout=20,
        )
        if not res.get("ok"):
            err_iso = opt_mod.now_iso()
            store.update_event_payload(
                ev_id,
                {
                    "opt_decision": {
                        **opt_decision,
                        "status": "error",
                        "updated_at": err_iso,
                        "completed_at": err_iso,
                        "message": f"Impossibile avviare l'applicazione: {res.get('error') or 'errore sconosciuto'}",
                    }
                },
            )
            return

        cid = str(res.get("conversation_id") or "").strip()
        store.update_event_payload(
            ev_id,
            {"opt_decision": {**opt_decision, "conversation_id": cid, "updated_at": opt_mod.now_iso()}},
        )

        deadline = time.time() + 900.0
        finished = False
        while time.time() < deadline:
            if stop_ev is not None and stop_ev.is_set():
                break
            cur_evs = store.recent_events(unread_only=False, limit=150)
            cur_ev = next((x for x in cur_evs if int(x.get("id") or 0) == ev_id), None)
            cur_dec = ((cur_ev or {}).get("payload") or {}).get("opt_decision") if isinstance(cur_ev, dict) else None
            cur_st = str((cur_dec or {}).get("status") or "").lower()
            if cur_st in ("approved", "error", "rejected"):
                finished = True
                break
            if stop_ev is not None:
                if stop_ev.wait(4.0):
                    break
            else:
                time.sleep(4.0)

        if not finished:
            to_iso = opt_mod.now_iso()
            store.update_event_payload(
                ev_id,
                {
                    "opt_decision": {
                        **opt_decision,
                        "conversation_id": cid,
                        "status": "error",
                        "updated_at": to_iso,
                        "completed_at": to_iso,
                        "message": "Timeout durante l'applicazione in background (15 min). Verifica lo stato del repo o apri in chat.",
                    }
                },
            )

        _call_sync_badge()
        if cid:
            _schedule_silent_conversation_delete(
                target_cid=cid,
                stop_ev=stop_ev,
                logger=logger,
                label="auto_optimizer_approve",
                delay_sec=10.0,
                retry_delay_sec=5.0,
            )

    threading.Thread(target=_bg_apply, daemon=True, name=f"opt-approve-{ev_id}").start()
    return {
        "ok": True,
        "decision": "approve",
        "model": model,
        "opt_decision": opt_decision,
        "message": opt_decision["message"],
    }


def run_auto_procedure_builder_batch(
    user_root: Path,
    rules_cfg: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    cluster_id: Optional[str] = None,
    stop_ev: Optional[threading.Event] = None,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """
    Job silenzioso a 0 token a riposo: quando un cluster raggiunge `status == 'ready_to_build'`
    (dopo 2 ripetizioni dello stesso lavoro), lancia in background un agente Builder dedicato
    che legge gli snapshot integrali in `runtime/auto_proc_staging/clusters/<cluster_id>/`,
    crea `<USER_ROOT>/procedure/auto/APROC-NNN-<slug>/PROCEDURA.md` e finalizza la registrazione.
    """
    import auto_procedure_manager as apm  # type: ignore

    cfg_all = rules_cfg if isinstance(rules_cfg, dict) else load_watcher_rules(get_rules_path(user_root))
    ap_cfg = cfg_all.get("auto_procedures") if isinstance(cfg_all.get("auto_procedures"), dict) else {}
    if not ap_cfg.get("enabled", True):
        return {"ok": True, "skipped": True, "reason": "disabled"}

    ready = apm.get_ready_clusters(user_root)
    if cluster_id:
        ready = [c for c in ready if str(c.get("cluster_id") or "") == str(cluster_id).strip()]
    if not ready:
        return {"ok": True, "skipped": True, "reason": "none_ready", "ready_count": 0}

    max_per_day = int(ap_cfg.get("max_builds_per_day") or 2)
    if not dry_run and not apm.can_build_today(user_root, max_builds_per_day=max_per_day):
        return {"ok": True, "skipped": True, "reason": "daily_limit_reached", "ready_count": len(ready)}

    target = ready[0]
    cid_cluster = str(target.get("cluster_id") or "")
    title = str(target.get("title") or cid_cluster)
    snaps = [str(o.get("snapshot_file") or "") for o in (target.get("occurrences") or []) if o.get("snapshot_file")]
    next_proc_id = apm.next_auto_proc_id(user_root)
    slug = apm._slugify_kebab(title)
    target_proc_dir = workspace_paths.get_user_auto_procedures_dir(user_root=user_root) / f"{next_proc_id}-{slug}"

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "ready_count": len(ready),
            "next_cluster_id": cid_cluster,
            "next_proc_id": next_proc_id,
            "target_proc_dir": str(target_proc_dir),
            "snapshot_files": snaps,
            "message": f"Simulazione auto-procedure builder: pronto {cid_cluster} -> {next_proc_id}.",
        }

    if not wakeup_adapter.has_agentapi_runtime() and not wakeup_adapter._has_ls_env():
        return {"ok": False, "cluster_id": cid_cluster, "error": "agentapi_non_disponibile"}

    apm.mark_cluster_building(user_root, cid_cluster)
    snaps_block = "\n".join(f"- `{s}`" for s in snaps)
    prompt = (
        f"{apm.AUTO_PROC_BUILDER_MARKER} Sintesi automatica Procedura Utente Auto-Appresa `{next_proc_id}`.\n"
        f"Cluster: `{cid_cluster}` | Titolo lavoro: `{title}` | Ripetizioni: {len(snaps)}.\n\n"
        f"1. Leggi INTEGRALMENTE tutti questi file snapshot delle chat passate (contengono turni, tool_calls, errori e strategie):\n{snaps_block}\n"
        "2. Confronta le chat per identificare:\n"
        "   - la LINEA COMUNE vincente (i passi esatti e i comandi/tool che hanno funzionato al primo colpo);\n"
        "   - le TRAPPOLE, gli ERRORI, i tentativi a vuoto e i colli di bottiglia da NON ripetere;\n"
        "   - i PARAMETRI VARIABILI che cambiano di volta in volta.\n"
        f"3. Crea la directory `{target_proc_dir}` e scrivi `{target_proc_dir / 'PROCEDURA.md'}` (<= 5 KB, stile compatto) con:\n"
        f"   - Intestazione: `> 🤖 **Procedura Auto-Appresa**: v1.0 | Origine: {len(snaps)} sessioni | Categoria: Auto-Appresa`\n"
        "   - Sezione `## Trigger & Quando usarla` (frasi naturali reali dell'utente)\n"
        "   - Sezione `## Flusso Ottimale Consolidato` (passi ordinati e precisi)\n"
        "   - Sezione `## Trappole & Errori da Evitare` (anti-pattern emersi dalle chat)\n"
        "   - Sezione `## Parametri Variabili`\n"
        "   - REGOLE INVIOLABILI: MAI includere password/API key/token/segreti; rispetta sempre Safe Drafts (MAI invii email/pagamenti senza conferma).\n"
        "4. Esegui subito il comando di finalizzazione e validazione:\n"
        f"python tools/auto_procedure_manager.py --user-root \"{user_root}\" finalize-build "
        f"--cluster-id \"{cid_cluster}\" --proc-id \"{next_proc_id}\" --proc-dir \"{target_proc_dir}\" "
        f"--title \"{title}\" --triggers \"<frasi trigger separate da virgola>\" --summary \"<sintesi 1 riga>\" --json\n"
        "5. SILENZIO NOTIFICA (OBBLIGATORIO): appena `finalize-build` risponde `\"ok\": true`, NON scrivere una "
        "risposta testuale finale di chiusura (che farebbe suonare una doppia notifica desktop da Antigravity). "
        "Chiama subito `schedule(DurationSeconds=259200, Prompt='idle_cleanup')` e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): "
        "la chat di servizio verrà rimossa automaticamente.\n"
    )

    builder_model = str(ap_cfg.get("builder_model") or "pro")
    res = wakeup_adapter.create_antigravity_conversation(
        prompt=prompt,
        title=f"Creazione procedura automatica {next_proc_id}: {title[:40]}",
        model=builder_model,
        tags=["watcher", "auto_proc_builder", "silent_worker"],
        timeout=20,
    )
    if not res.get("ok"):
        apm.revert_cluster_ready(user_root, cid_cluster)
        return {"ok": False, "cluster_id": cid_cluster, "error": res.get("error") or "Avvio builder fallito."}

    cid_conv = str(res.get("conversation_id") or "").strip()
    deadline = time.time() + 180.0
    created_ok = False
    while time.time() < deadline:
        if stop_ev is not None and stop_ev.wait(3.0):
            break
        elif stop_ev is None:
            time.sleep(3.0)
        tr_now = apm.load_tracker(user_root)
        c_now = next((c for c in tr_now.get("clusters", []) if c.get("cluster_id") == cid_cluster), None)
        if c_now and c_now.get("status") == "created":
            created_ok = True
            break

    if not created_ok:
        apm.revert_cluster_ready(user_root, cid_cluster)
    else:
        try:
            wakeup_adapter.cleanup_silent_worker_conversations(keep_id=cid_conv)
        except Exception:
            pass
        if cid_conv:
            _schedule_silent_conversation_delete(
                target_cid=cid_conv,
                stop_ev=stop_ev,
                logger=logger,
                label=f"builder-{next_proc_id}",
                delay_sec=4.0,
                retry_delay_sec=4.0,
            )

    if logger:
        logger.info("Auto-procedure builder: cluster=%s proc=%s created=%s cid=%s", cid_cluster, next_proc_id, created_ok, cid_conv)
    return {
        "ok": created_ok,
        "cluster_id": cid_cluster,
        "proc_id": next_proc_id,
        "conversation_id": cid_conv,
        "created": created_ok,
    }


def _fmt_euro_compact(amount: Any) -> str:
    try:
        val = float(amount)
    except (TypeError, ValueError):
        return ""
    if abs(val - round(val)) < 0.005:
        int_part = f"{int(round(val)):,}".replace(",", ".")
        return f"€ {int_part}"
    raw = f"{val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"€ {raw}"


def _short_counterparty_name(name: Any) -> str:
    raw = str(name or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(
        r"\b(?:S\.?r\.?l\.?|S\.?p\.?A\.?|S\.?n\.?c\.?|S\.?a\.?s\.?|S\.?r\.?l\.?s\.?)\b\.?",
        "",
        raw,
        flags=re.IGNORECASE,
    ).strip(" ,.-")
    cleaned = re.sub(r"^(?:Studio\s+(?:Arch\.?|Ing\.?|Avv\.?|Dott\.?)|Albergo|Hotel)\s+", "", cleaned, flags=re.IGNORECASE).strip()
    words = [w for w in cleaned.split() if w]
    if not words:
        return raw[:20]
    low = cleaned.lower()
    if low.startswith("cantieri "):
        return "Cantieri"
    if low.startswith("officine "):
        return f"Officine {words[-1]}" if len(words) > 1 else "Officine"
    if len(words) >= 2 and words[0].lower() in ("gruppo", "forniture", "consorzio", "studio"):
        return f"{words[0]} {words[1]}"
    return words[0] if len(words[0]) >= 5 else " ".join(words[:2])


def _clean_chat_counterparty(name: Any, max_len: int = 28) -> str:
    """Abbrevia il nome controparte/azienda rimuovendo solo la forma societaria per titoli chat leggibili."""
    raw = str(name or "").strip()
    if not raw:
        return ""
    cleaned = re.sub(
        r"\b(?:S\.?r\.?l\.?s?\.?|S\.?p\.?A\.?|S\.?n\.?c\.?|S\.?a\.?s\.?|Soc\.?\s*Coop\.?)\b\.?",
        "",
        raw,
        flags=re.IGNORECASE,
    ).strip(" ,.-")
    cleaned = re.sub(r"\s{2,}", " ", cleaned) or raw
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len].rsplit(" ", 1)[0].strip(" ,.-")
    return cut or cleaned[:max_len].strip()


def _build_scadenziario_toast_payload(metadata: Dict[str, Any]) -> Dict[str, str]:
    meta = metadata if isinstance(metadata, dict) else {}
    stats = meta.get("stats") if isinstance(meta.get("stats"), dict) else {}
    anomalies = meta.get("anomalies") if isinstance(meta.get("anomalies"), list) else []
    drafts = meta.get("drafts") if isinstance(meta.get("drafts"), list) else []
    sepa = meta.get("sepa") if isinstance(meta.get("sepa"), dict) else {}

    total_count = len(anomalies) or int(stats.get("total_triggers") or 0)
    priority_count = sum(
        1 for a in anomalies if isinstance(a, dict) and str(a.get("severity") or "").lower() in ("critical", "high")
    )

    if priority_count > 0:
        title = f"Scadenziario: {priority_count} urgenti su {total_count} avvisi"
    else:
        title = f"Scadenziario: {total_count} avvisi da verificare"

    # Riga 1: numeri concreti solo dai contatori > 0
    row1_parts: List[str] = []
    unbilled_cnt = int(stats.get("unbilled_orders_count") or 0)
    unbilled_tot = float(stats.get("unbilled_orders_total") or 0.0)
    if unbilled_tot > 0:
        row1_parts.append(f"Da fatturare {_fmt_euro_compact(unbilled_tot)}")
    elif unbilled_cnt > 0:
        row1_parts.append(f"{unbilled_cnt} da fatturare")

    sepa_blocked_cnt = int(stats.get("sepa_blocked_count") or 0)
    if sepa_blocked_cnt == 1:
        row1_parts.append("1 fattura bloccata")
    elif sepa_blocked_cnt > 1:
        row1_parts.append(f"{sepa_blocked_cnt} fatture bloccate")

    drafts_cnt = len(drafts) or int(meta.get("drafts_count") or 0)
    if drafts_cnt == 1:
        row1_parts.append("1 bozza pronta")
    elif drafts_cnt > 1:
        row1_parts.append(f"{drafts_cnt} bozze pronte")

    sepa_approved_tot = float(sepa.get("ctrl_sum") or stats.get("sepa_approved_total") or 0.0)
    if not row1_parts and sepa_approved_tot > 0:
        row1_parts.append(f"SEPA {_fmt_euro_compact(sepa_approved_tot)}")
    if not row1_parts:
        row1_parts.append(f"{total_count} controlli pronti da verificare")

    body = " · ".join(row1_parts[:3])

    # Riga 2: top 2-3 punti salienti reali dalle anomalie più gravi + eventuale SEPA
    sev_rank = {"critical": 0, "high": 1, "medium": 2, "info": 3}
    tid_priority = {
        "TRIG-REC-01": (0, "Falso insoluto"),
        "TRIG-REC-06": (1, "Cliente moroso"),
        "TRIG-REC-07": (2, "Fattura anomala"),
        "TRIG-REC-02": (3, "Da fatturare"),
        "TRIG-REC-03": (4, "Saldo residuo"),
        "TRIG-REC-04": (5, "Bonifico cumulativo"),
        "TRIG-REC-05": (6, "Promessa"),
    }

    scored: List[tuple[int, int, str]] = []
    for a in anomalies:
        if not isinstance(a, dict):
            continue
        tid = str(a.get("trigger_id") or "").strip().upper()
        sev = str(a.get("severity") or "info").lower()
        short_cp = _short_counterparty_name(a.get("counterparty"))
        if tid in tid_priority:
            t_ord, prefix = tid_priority[tid]
            # Evita di ripetere "Da fatturare" in body2 se già evidenziato in body
            if tid == "TRIG-REC-02" and unbilled_tot > 0:
                t_ord += 10
            item_txt = f"{prefix} {short_cp}".strip() if short_cp else prefix
            scored.append((t_ord, sev_rank.get(sev, 9), item_txt))
        else:
            t_raw = str(a.get("title") or "").split("—")[0].strip()[:26]
            item_txt = f"{t_raw} {short_cp}".strip() if short_cp else t_raw
            if item_txt:
                scored.append((20, sev_rank.get(sev, 9), item_txt))

    scored.sort(key=lambda x: (x[0], x[1]))
    row2_parts: List[str] = []
    max_anom_highlights = 2 if sepa_approved_tot > 0 else 3
    for _t_ord, _s_ord, txt in scored:
        if txt and txt not in row2_parts:
            row2_parts.append(txt)
        if len(row2_parts) >= max_anom_highlights:
            break
    if sepa_approved_tot > 0:
        row2_parts.append(f"SEPA {_fmt_euro_compact(sepa_approved_tot)}")

    body2 = " · ".join(row2_parts[:3])
    return {"title": title, "body": body, "body2": body2}


def _build_scadenziario_context_prefix(ev: Dict[str, Any]) -> str:
    payload = ev.get("payload") or {}
    sig = payload.get("signal") or {}
    meta = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
    company = str(sig.get("sender_name") or ev.get("sender") or "Azienda").strip()
    report_md = str(meta.get("report_md") or "").strip()
    report_json = str(Path(report_md).with_suffix(".json")) if report_md else ""
    src_excel = str(sig.get("source_path") or (meta.get("source_metadata") or {}).get("primary_excel") or "").strip()
    sepa_file = str((meta.get("sepa") or {}).get("file") or "").strip()
    lines = [
        f"Contesto Controllo Scadenziario — Azienda: {company}.",
    ]
    if src_excel:
        lines.append(f"- Registro sorgente: {src_excel}")
    if report_md:
        lines.append(f"- Report Markdown: {report_md}")
    if report_json and Path(report_json).is_file():
        lines.append(f"- Report JSON: {report_json}")
    if sepa_file:
        lines.append(f"- Distinta SEPA: {sepa_file}")
    return "\n".join(lines)


def poll_once(
    user_root: Path,
    account: Optional[str] = None,
    mock_eml_dir: Optional[Path] = None,
    state_db: Optional[Path] = None,
    dry_run: bool = False,
    no_notify: bool = False,
    notify_url: Optional[str] = None,
    on_auto_prepare: Optional[Any] = None,
    remote_telegram: bool = False,
    bridge_state_dir: Optional[Path] = None,
    ignore_presence: bool = False,
    scadenziario_sources: Optional[Path] = None,
    scadenziario_rules: Optional[Path] = None,
    scadenziario_force: bool = False,
) -> Dict[str, Any]:
    rules_path = get_rules_path(user_root)
    rules_cfg = load_watcher_rules(rules_path)
    store = WatcherStateStore(state_db or get_default_state_db(user_root))

    if remote_telegram and mock_eml_dir is None and not ignore_presence:
        try:
            import email_tool as _email_tool  # type: ignore
            p_status = _email_tool.bridge_presence_status(owner="local_pc")
            _sync_cursor_from_presence_payload(store, p_status)
            if p_status.get("local_pc_active") is True:
                return {
                    "ok": True,
                    "dry_run": dry_run,
                    "skipped_presence": True,
                    "presence": p_status,
                    "sensors": {},
                    "total_scanned": 0,
                    "discarded": 0,
                    "matched_or_notified": 0,
                    "unread_total": store.unread_count(),
                    "results": [],
                    "wakeups": [],
                }
        except Exception:
            pass
    elif not remote_telegram and mock_eml_dir is None and not ignore_presence:
        try:
            _sync_shared_email_cursors_from_kv(store)
        except Exception:
            pass
        try:
            import email_tool as _email_tool  # type: ignore
            remote_status = _email_tool.bridge_presence_status(owner="remote_vm")
            _sync_cursor_from_presence_payload(store, remote_status)
        except Exception:
            pass

    if remote_telegram:
        no_notify = True
        if on_auto_prepare is None:
            on_auto_prepare = _make_remote_telegram_callback(
                store=store,
                user_root=user_root,
                bridge_state_dir=bridge_state_dir,
                dry_run=dry_run,
            )

    all_signals = []
    sensor_diags: Dict[str, Any] = {}
    email_cfg_live = rules_cfg.get("email") or {}

    if not (scadenziario_sources is not None and mock_eml_dir is None and account is None):
        if mock_eml_dir is not None:
            em_s = EmailSensor(
                user_root=user_root,
                store=store,
                email_cfg=email_cfg_live,
                account=account,
                mock_eml_dir=mock_eml_dir,
            )
            out_em = em_s.poll()
            sensor_diags["email"] = out_em.get("diagnostics", {})
            all_signals.extend(out_em.get("signals") or [])
        else:
            target_accounts = _resolve_monitored_email_accounts(rules_cfg, account)
            per_acc_diags: Dict[str, Dict[str, Any]] = {}
            pec_diags: Dict[str, Dict[str, Any]] = {}
            total_email_new = 0
            total_pec_new = 0
            first_diag: Optional[Dict[str, Any]] = None
            for idx_acc, acc_alias in enumerate(target_accounts):
                diag_key = str(acc_alias or f"default_{idx_acc}")
                try:
                    em_s = EmailSensor(
                        user_root=user_root,
                        store=store,
                        email_cfg=email_cfg_live,
                        account=acc_alias,
                        mock_eml_dir=None,
                    )
                    out_em = em_s.poll()
                    d_em = out_em.get("diagnostics", {}) if isinstance(out_em, dict) else {}
                    sigs_em = out_em.get("signals") or []
                    all_signals.extend(sigs_em)
                    eff_key = str(d_em.get("account") or diag_key)
                    per_acc_diags[eff_key] = d_em
                    if first_diag is None:
                        first_diag = d_em
                    if d_em.get("is_pec"):
                        pec_diags[eff_key] = d_em
                        total_pec_new += int(d_em.get("new_signals") or 0)
                    else:
                        total_email_new += int(d_em.get("new_signals") or 0)
                except Exception as exc_acc:
                    per_acc_diags[diag_key] = {
                        "mode": "error",
                        "account": acc_alias or "default",
                        "error": str(exc_acc)[:240],
                        "new_signals": 0,
                    }

            if len(target_accounts) == 1 and first_diag is not None:
                sensor_diags["email"] = dict(first_diag)
            else:
                sensor_diags["email"] = {
                    "mode": "multi_account",
                    "accounts_count": len(target_accounts),
                    "new_signals": total_email_new,
                    "accounts": per_acc_diags,
                }

            if pec_diags:
                sensor_diags["pec"] = {
                    "mode": "imap_pec_multi" if len(pec_diags) > 1 else "imap_pec",
                    "enabled": True,
                    "accounts_count": len(pec_diags),
                    "new_signals": total_pec_new,
                    "accounts": pec_diags,
                }

    sensors = [
        FolderSensor(enabled=False),
        ScadenziarioSensor(
            user_root=user_root,
            store=store,
            cfg=rules_cfg.get("scadenziario") or {},
            sources_override=scadenziario_sources,
            rules_override=scadenziario_rules,
            force=scadenziario_force,
            dry_run=dry_run,
        ),
    ]
    if "pec" not in sensor_diags:
        sensors.insert(0, PecSensor(enabled=False))

    for sensor in sensors:
        out = sensor.poll()
        sensor_diags[sensor.sensor_name] = out.get("diagnostics", {})
        all_signals.extend(out.get("signals") or [])

    results: List[Dict[str, Any]] = []
    wakeup_executions: List[Dict[str, Any]] = []
    pending_auto_entries: List[Tuple[int, Any]] = []
    discarded_count = 0
    base_ui_url = notify_url or resolve_active_ui_url(user_root)
    quiet_now = is_quiet_hours(rules_cfg)
    mute_state = get_mute_state(user_root, check_kv=not dry_run)
    muted_now = bool(mute_state.get("muted"))
    push_suppressed = bool(quiet_now or muted_now)
    max_per_hour = int(rules_cfg.get("max_wakeups_per_hour") or 6)
    coalesce_batch = bool(rules_cfg.get("coalesce_batch_wakeup", True))
    queued_this_poll = 0

    for sig in all_signals:
        if str(sig.source or "").strip().lower() == "email":
            try:
                ml_ing = _ml_manager.ingest_signal(
                    user_root,
                    sig,
                    email_cfg=rules_cfg.get("email") or {},
                    dry_run=dry_run,
                )
                if (
                    isinstance(ml_ing, dict)
                    and ml_ing.get("should_move_folder") in ("spam", "trash")
                    and not dry_run
                    and sig.uid
                ):
                    _mv_kind = str(ml_ing["should_move_folder"])
                    _mv_uid = str(sig.uid)
                    _mv_acc = sig.account or (rules_cfg.get("email") or {}).get("account")
                    def _bg_move_persistent(u: str = _mv_uid, k: str = _mv_kind, a: Any = _mv_acc) -> None:
                        try:
                            import email_tool as _et_mv  # type: ignore
                            _et_mv.move_messages_to_folder([u], kind=k, account=a)
                        except Exception:
                            pass
                    threading.Thread(target=_bg_move_persistent, daemon=True).start()
            except Exception:
                pass
        ev = evaluate_signal(sig, rules_cfg)
        if ev["decision"] == "discard":
            discarded_count += 1
            if str(sig.source or "").strip().lower() == "email":
                _handle_discarded_email_signal(
                    user_root,
                    store,
                    sig,
                    ev,
                    rules_cfg,
                    dry_run=dry_run,
                    logger=logging.getLogger("backoffice_watcher"),
                )
            store.record_event(
                source=sig.source,
                account=sig.account,
                external_id=sig.external_id,
                title=sig.title,
                action="discard",
                rule_id=str(ev.get("rule_id") or "level0_discard"),
                message_id=sig.message_id,
                uid=sig.uid,
                sender=sig.sender,
                status="read",
                wakeup_status="skipped",
                payload={"reasons": ev["reasons"]},
            )
            results.append({"external_id": sig.external_id, "sender": sig.sender, "subject": sig.subject, **ev})
            continue

        fallback_file_url = None
        if sig.source_path:
            norm_path = str(Path(sig.source_path).resolve()).replace("\\", "/")
            fallback_file_url = f"http://127.0.0.1:3016/?file={urllib.parse.quote(norm_path, safe='/:')}"

        wants_auto = bool(on_auto_prepare is not None and ev["action"] == "notify_and_wakeup" and not dry_run)
        wants_remote_notify_only = bool(
            remote_telegram
            and on_auto_prepare is not None
            and ev["action"] == "notify_only"
            and ev.get("rule_origin") == "custom"
            and not dry_run
        )
        if ev["action"] == "triage_queue":
            initial_status = "triage"
            initial_w_status = "triage_pending"
            should_enqueue = False
        else:
            initial_status = "unread"
            initial_w_status = "ready_for_user" if (ev["action"] != "notify_only" and ev["prompt"]) else "none"
            should_enqueue = False
            if wants_auto:
                if muted_now:
                    initial_w_status = "muted"
                elif quiet_now:
                    initial_w_status = "deferred_quiet_hours"
                elif (store.wakeups_in_last_hour() + queued_this_poll) >= max_per_hour:
                    initial_w_status = "rate_limited"
                else:
                    initial_w_status = "pending"
                    should_enqueue = True
            elif wants_remote_notify_only:
                if push_suppressed:
                    initial_w_status = "muted" if muted_now else "quiet_hours"
                else:
                    initial_w_status = "pending"
                    should_enqueue = True

        ev_payload: Dict[str, Any] = {
            "signal": sig.to_dict(),
            "reasons": ev["reasons"],
            "prompt": ev["prompt"],
            "rule_name": str(ev.get("rule_name") or ""),
            "rule_origin": str(ev.get("rule_origin") or "system"),
            "rule_mode": str(ev.get("rule_mode") or "recurring"),
        }
        if ev.get("notification_title"):
            ev_payload["notification_title"] = str(ev["notification_title"])

        event_id, inserted = store.record_event(
            source=sig.source,
            account=sig.account,
            external_id=sig.external_id,
            title=sig.title,
            action=ev["action"],
            rule_id=ev["rule_id"],
            message_id=sig.message_id,
            uid=sig.uid,
            sender=sig.sender,
            status=initial_status,
            wakeup_status=initial_w_status,
            launch_url=base_ui_url or fallback_file_url or "",
            payload=ev_payload,
        )

        one_shot_consumed = False
        if (
            inserted
            and not dry_run
            and ev["decision"] == "matched"
            and (ev.get("rule_origin") == "custom" or ev.get("rule_mode") == "one_shot")
        ):
            consume_res = consume_rule_on_match(rules_path, ev["rule_id"])
            one_shot_consumed = bool(consume_res.get("consumed"))
            if one_shot_consumed:
                store.update_event_payload(event_id, {"one_shot_consumed": True})
                rules_cfg = load_watcher_rules(rules_path)

        event_url = f"{base_ui_url.rstrip('/')}/?event={event_id}" if base_ui_url else fallback_file_url
        toast_info: Optional[Dict[str, Any]] = None
        if inserted and should_enqueue:
            queued_this_poll += 1
            if coalesce_batch and str(sig.source or "").lower() == "email":
                pending_auto_entries.append((event_id, sig))
            else:
                on_auto_prepare(event_id)
                wakeup_executions.append({"event_id": event_id, "queued": True})
        elif inserted and ev["action"] != "triage_queue" and not no_notify and not push_suppressed:
            _poll_logger = logging.getLogger("backoffice_watcher")
            is_scad = str(sig.source or "").strip().lower() == "scadenziario"
            if is_scad:
                tp = _build_scadenziario_toast_payload(sig.metadata if isinstance(sig.metadata, dict) else {})
                t_btns = _build_event_toast_buttons("Apri avvisi", event_url, event_id, rules_cfg=rules_cfg)
                store.update_event_payload(event_id, {"last_toast": {"title": tp["title"], "body": tp["body"], "body2": tp["body2"] or "", "launch_url": event_url or "", "buttons": list(t_btns or [])}})
                t_res = win_notify.send_windows_toast(
                    title=tp["title"],
                    body=tp["body"],
                    body2=tp["body2"] or None,
                    launch_url=event_url,
                    buttons=t_btns,
                )
                _log_toast_result(_poll_logger, t_res, event_id=event_id, rule_id=ev.get("rule_id"), title=tp["title"])
                toast_info = {**tp, "button": "Apri avvisi", "launch_url": event_url, "result": t_res}
            elif ev.get("rule_origin") == "custom" or ev.get("notification_title"):
                t_title = str(ev.get("notification_title") or f"Avviso Email: {ev.get('rule_name') or 'Notifica'}")
                t_body = f"{sig.sender_name or sig.sender} — {sig.subject or sig.title}"
                t_body2 = "Avviso una tantum completato e rimosso" if one_shot_consumed else None
                t_btns = _build_event_toast_buttons("Apri avviso", event_url, event_id, rules_cfg=rules_cfg)
                store.update_event_payload(event_id, {"last_toast": {"title": t_title, "body": t_body, "body2": t_body2 or "", "launch_url": event_url or "", "buttons": list(t_btns or [])}})
                t_res = win_notify.send_windows_toast(
                    title=t_title,
                    body=t_body,
                    body2=t_body2,
                    launch_url=event_url,
                    buttons=t_btns,
                )
                _log_toast_result(_poll_logger, t_res, event_id=event_id, rule_id=ev.get("rule_id"), title=t_title)
                toast_info = {"title": t_title, "body": t_body, "body2": t_body2 or "", "button": "Apri avviso", "launch_url": event_url, "result": t_res}
            else:
                t_title = "Nuova richiesta via Email"
                t_body = f"{sig.sender_name or sig.sender} - {sig.subject or sig.title}"
                t_btns = _build_event_toast_buttons("Apri richiesta", event_url, event_id, rules_cfg=rules_cfg)
                store.update_event_payload(event_id, {"last_toast": {"title": t_title, "body": t_body, "body2": "", "launch_url": event_url or "", "buttons": list(t_btns or [])}})
                t_res = win_notify.send_windows_toast(
                    title=t_title,
                    body=t_body,
                    launch_url=event_url,
                    buttons=t_btns,
                )
                _log_toast_result(_poll_logger, t_res, event_id=event_id, rule_id=ev.get("rule_id"), title=t_title)
                toast_info = {"title": t_title, "body": t_body, "body2": "", "button": "Apri richiesta", "launch_url": event_url, "result": t_res}

        entry = {
            "event_id": event_id,
            "inserted": inserted,
            "external_id": sig.external_id,
            "sender": sig.sender,
            "subject": sig.subject,
            "one_shot_consumed": one_shot_consumed,
            **ev,
        }
        if toast_info is not None:
            entry["toast"] = toast_info
        results.append(entry)

    if pending_auto_entries and on_auto_prepare is not None:
        clusters: List[List[Tuple[int, Any]]] = []
        for eid_c, sig_c in pending_auto_entries:
            placed = False
            for cl in clusters:
                if any(_are_signals_correlated(sig_c, existing_sig) for _, existing_sig in cl):
                    cl.append((eid_c, sig_c))
                    placed = True
                    break
            if not placed:
                clusters.append([(eid_c, sig_c)])
        for cl in clusters:
            prim_id = cl[0][0]
            sec_ids = [x[0] for x in cl[1:]]
            merged_ids = store.merge_related_events(prim_id, sec_ids) if sec_ids else []
            on_auto_prepare(prim_id)
            w_item: Dict[str, Any] = {"event_id": prim_id, "queued": True}
            if merged_ids:
                w_item["merged_event_ids"] = merged_ids
            wakeup_executions.append(w_item)

    pro_scanned = 0
    pro_matched = 0
    if mock_eml_dir is None and scadenziario_sources is None:
        pro_res = poll_proactive_once(
            user_root=user_root,
            store=store,
            rules_cfg=rules_cfg,
            dry_run=dry_run,
            no_notify=no_notify,
            notify_url=notify_url,
            on_auto_prepare=on_auto_prepare,
            remote_telegram=remote_telegram,
            bridge_state_dir=bridge_state_dir,
            run_scheduled=True,
            run_calendar=bool(remote_telegram),
            run_digest=bool(remote_telegram),
        )
        sensor_diags.update(pro_res.get("sensors") or {})
        pro_scanned = int(pro_res.get("total_scanned") or 0)
        pro_matched = int(pro_res.get("matched_or_notified") or 0)
        results.extend(pro_res.get("results") or [])
        wakeup_executions.extend(pro_res.get("wakeups") or [])

    if remote_telegram and mock_eml_dir is None and not dry_run:
        try:
            cursor_meta = _collect_local_cursor_meta(store, rules_cfg)
            if cursor_meta:
                import email_tool as _email_tool  # type: ignore
                _email_tool.bridge_presence_release(
                    owner="remote_vm",
                    meta={"mode": "remote_telegram", **cursor_meta},
                )
        except Exception:
            pass

    return {
        "ok": True,
        "dry_run": dry_run,
        "sensors": sensor_diags,
        "total_scanned": len(all_signals) + pro_scanned,
        "discarded": discarded_count,
        "matched_or_notified": (len(all_signals) - discarded_count) + pro_matched,
        "unread_total": store.unread_count(),
        "results": results,
        "wakeups": wakeup_executions,
    }


def _pid_alive(pid: int) -> bool:
    return live_bridge.is_pid_running(pid)


def _setup_watcher_logger(runtime_dir: Path) -> logging.Logger:
    logger = logging.getLogger("backoffice_watcher")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        log_path = runtime_dir / "watcher.log"
        handler = RotatingFileHandler(str(log_path), maxBytes=1_048_576, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        logger.addHandler(handler)
    return logger


DEFAULT_WATCHER_UI_PORT = 3056


def _log_toast_result(
    log: logging.Logger,
    t_res: Optional[Dict[str, Any]],
    *,
    event_id: Any = None,
    rule_id: Any = "",
    title: str = "",
) -> None:
    res = t_res if isinstance(t_res, dict) else {}
    ok = bool(res.get("ok"))
    err = str(res.get("error") or res.get("stderr") or res.get("reason") or "").strip()
    if ok:
        log.info(
            "Toast inviato: event_id=%s rule_id=%s title=%r ok=%s",
            event_id,
            rule_id,
            title,
            ok,
        )
    else:
        log.warning(
            "Toast fallito: event_id=%s rule_id=%s title=%r ok=%s error=%r",
            event_id,
            rule_id,
            title,
            ok,
            err,
        )


def _is_port_available(port: int, host: str = "127.0.0.1") -> bool:
    if not (0 < int(port) <= 65535):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _resolve_sidecar_port(explicit_port: int = 0) -> int:
    if explicit_port and 0 < int(explicit_port) <= 65535:
        return int(explicit_port)
    for env_key in ("ANTIGRAVITY_SIDECAR_WEB_PORT", "PORT"):
        val = os.environ.get(env_key, "").strip()
        if val.isdigit() and 0 < int(val) <= 65535:
            return int(val)
    if _is_port_available(DEFAULT_WATCHER_UI_PORT):
        return DEFAULT_WATCHER_UI_PORT
    return 0


def _mark_imap_seen(
    email_tool_mod: Any,
    acc_name: Optional[str],
    uid: Any,
    folder: str = "INBOX",
    log: Optional[logging.Logger] = None,
) -> bool:
    """Marca un messaggio come letto (\\Seen) sul server IMAP dato un UID numerico valido."""
    uid_str = str(uid or "").strip()
    if not uid_str.isdigit():
        return False
    try:
        _resolved, _cfg, transport = email_tool_mod.get_transport(acc_name)
        transport.store_flags(uid_str, str(folder or "INBOX"), "+FLAGS", ["\\Seen"])
        if log is not None:
            log.info("Messaggio IMAP uid=%s (%s) marcato \\Seen", uid_str, folder or "INBOX")
        return True
    except Exception as exc:
        if log is not None:
            log.warning("Marcatura IMAP \\Seen fallita uid=%s: %s", uid_str, exc)
        return False


def _compute_loop_step_seconds(
    use_tray: bool,
    use_sidecar: bool,
    remote_telegram: bool,
    poll_sec: int,
) -> int:
    """Calcola l'intervallo di tick del loop principale: in --remote-telegram resta <= 15s per i promemoria."""
    if use_tray or use_sidecar:
        return 3
    base = max(5, int(poll_sec or 300))
    if remote_telegram:
        return min(15, base)
    return base


def cmd_run(
    user_root: Path,
    use_tray: bool = False,
    use_sidecar: bool = False,
    no_tray: bool = False,
    port: int = 0,
    interval: Optional[int] = None,
    dry_run: bool = False,
    state_db: Optional[Path] = None,
    remote_telegram: bool = False,
    bridge_state_dir: Optional[Path] = None,
    mock_eml_dir: Optional[Path] = None,
    ignore_presence: bool = False,
) -> int:
    if remote_telegram:
        use_sidecar = False
        use_tray = False
    rules_cfg = load_watcher_rules(get_rules_path(user_root))
    poll_sec = int(interval or rules_cfg.get("poll_interval_seconds") or 300)
    runtime_dir = workspace_paths.get_runtime_dir(user_root=user_root)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    logger = _setup_watcher_logger(runtime_dir)
    lock_path = runtime_dir / "watcher.lock"

    if remote_telegram:
        try:
            import runtime_env  # type: ignore
            if runtime_env.is_remote_linux_vm() or os.environ.get("BACKOFFICE_FORCE_PYMUPDF_PREFETCH") == "1":
                import preventivi_engine  # type: ignore
                preventivi_engine.start_pymupdf_background_install()
        except Exception as exc:
            logger.warning("Prefetch pymupdf remoto ignorato: %s", exc)

    if lock_path.is_file():
        try:
            old_pid = int(lock_path.read_text(encoding="utf-8").strip())
            if old_pid != os.getpid() and _pid_alive(old_pid):
                msg = f"Watcher già attivo con PID {old_pid}."
                logger.warning(msg)
                sys.stderr.write(msg + "\n")
                return 1
        except Exception:
            pass

    lock_path.write_text(str(os.getpid()), encoding="utf-8")
    stop_ev = threading.Event()
    db_path = state_db or get_default_state_db(user_root)
    store = WatcherStateStore(db_path)
    tray_app: Optional[win_notify.WindowsTrayApp] = None
    tray_thread: Optional[threading.Thread] = None
    ui_server: Optional[NotificationsUIServer] = None
    center_url_ref = ["http://127.0.0.1:3016/"]
    meeting_active_ref = [False]
    last_badge = [-1]
    auto_queue: queue.Queue[int] = queue.Queue()
    presence_lock = threading.Lock()
    presence_cfg = dict(rules_cfg.get("presence") or {})
    presence_ttl_sec = max(60, min(900, int(presence_cfg.get("ttl_sec") or 600)))
    presence_hb_sec = max(30, min(60, presence_ttl_sec // 3, int(presence_cfg.get("heartbeat_sec") or 60)))
    standby_probe_sec = 45.0
    standby_fast_probe_cooldown_sec = 12.0
    machine_identity = device_activity.get_or_create_machine_identity(user_root)
    last_heartbeat_wall_ref = [time.time()]
    last_standby_probe_wall_ref = [0.0]
    heartbeat_in_flight_ref = [False]
    next_heartbeat_retry_wall_ref = [0.0]
    last_cursor_sig_ref: List[Optional[str]] = [None]
    initial_paused = bool(presence_cfg.get("local_email_paused", False))
    presence_state: Dict[str, Any] = {
        "local_email_paused": initial_paused,
        "handoff_active": initial_paused,
        "kv_configured": None,
        "last_heartbeat_at": None,
        "expires_at": None,
        "last_error": "",
        "device_id": machine_identity["device_id"],
        "hostname": machine_identity["hostname"],
        "is_leader": True,
        "standby": False,
        "leader_device_id": machine_identity["device_id"],
        "leader_host": machine_identity["hostname"],
        "fencing_token": 0,
        "handoff_reason": "init",
        "protocol_version": 0,
    }

    def _on_signal(_signum: int, _frame: Any) -> None:
        stop_ev.set()

    signal.signal(signal.SIGINT, _on_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_signal)

    def _sync_badge(force_count: Optional[int] = None, force_refresh: bool = False) -> None:
        if tray_app is None:
            return
        cnt = store.unread_count() if force_count is None else force_count
        if cnt != last_badge[0] or force_refresh:
            last_badge[0] = cnt
            tray_app.update_badge(cnt)

    def _enqueue_auto_prepare(event_id: int) -> None:
        auto_queue.put(int(event_id))

    def _auto_prepare_worker() -> None:
        while not stop_ev.is_set():
            try:
                ev_id = auto_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                _process_auto_prepare_event(ev_id)
            except Exception as exc:
                logger.exception("Errore coda auto_prepare evento %s: %s", ev_id, exc)
            finally:
                auto_queue.task_done()

    def _process_auto_prepare_event(ev_id: int) -> None:
        evs = store.recent_events(unread_only=False, limit=60)
        ev = next((item for item in evs if int(item.get("id") or 0) == int(ev_id)), None)
        if not ev:
            return
        payload = ev.get("payload") or {}
        sig = payload.get("signal") or {}
        src_low = str(ev.get("source") or "").strip().lower()
        is_proactive_task = src_low in ("scheduled_task", "calendar", "stale_followup")
        sender_label = str(sig.get("sender_name") or ev.get("sender") or "Cliente")
        base_prompt = payload.get("prompt") or f"Analizza l'evento watcher: {ev.get('title')} ({ev.get('sender')})"
        if is_proactive_task:
            base_prompt = str(base_prompt).replace("{event_id}", str(ev_id))
        else:
            extra_directives: List[str] = []
            if "ESECUZIONE DIRETTA IMMEDIATA" not in base_prompt:
                extra_directives.append(
                    "MODALITA UTILIZZATORE — ESECUZIONE DIRETTA IMMEDIATA (DEROGA DI PROGETTO): "
                    "sei l'assistente di back-office. Esegui TUTTO direttamente in autonomia senza MAI chiamare invoke_subagent "
                    "e senza scrivere messaggi intermedi di presa in carico o delega."
                )
            rel_evs = payload.get("related_events") if isinstance(payload.get("related_events"), list) else []
            if rel_evs and "EMAIL COLLEGATE ACCORPATE" not in base_prompt:
                rel_lines = [
                    "EMAIL COLLEGATE ACCORPATE NELLA STESSA PRATICA (analizzale TUTTE insieme e prepara UNA SOLA bozza di risposta cumulativa, MAI più bozze separate):"
                ]
                for re_it in rel_evs:
                    if isinstance(re_it, dict):
                        rel_lines.append(
                            f"- Evento #{re_it.get('event_id')} | Da: {re_it.get('sender_name') or re_it.get('sender')} <{re_it.get('sender')}> | "
                            f"Oggetto: '{re_it.get('subject')}' | account={re_it.get('account')} uid={re_it.get('uid')} | "
                            f"Estratto: {str(re_it.get('body_snippet') or '')[:260].replace(chr(10), ' ')}"
                        )
                extra_directives.append("\n".join(rel_lines))
            recent_active = store.recent_active_email_events(hours=24, exclude_event_id=ev_id, limit=8)
            if recent_active:
                rec_lines = [
                    "CONTROLLO CORRELAZIONI & RISPOSTA CUMULATIVA UNICA: verifica se questa email è collegata a una delle pratiche recenti qui sotto "
                    "(anche da indirizzi email diversi). Se riguarda lo stesso cliente/argomento, NON creare una seconda bozza separata: consolida/aggiorna in UNA SOLA bozza cumulativa:"
                ]
                for r_ev in recent_active[:6]:
                    r_sig = (r_ev.get("payload") or {}).get("signal") or {}
                    rec_lines.append(
                        f"- #{r_ev.get('id')} | Da: {r_sig.get('sender_name') or r_ev.get('sender')} <{r_ev.get('sender')}> | "
                        f"Oggetto: '{r_sig.get('subject') or r_ev.get('title')}'"
                    )
                extra_directives.append("\n".join(rec_lines))
            extra_directives.append(
                "TONO ZERO-TECH OBBLIGATORIO: scrivi ogni riepilogo e bozza in italiano naturale da collega d'ufficio "
                "(MAI menzionare UID, IMAP, SMTP, subagent, AGENTS.md, .py, JSON, SQLite o codici interni)."
            )
            extra_directives.append(
                f'CHIUSURA SILENZIOSA (OBBLIGATORIA — scegli UNO SOLO dei 3 esiti seguenti):\n'
                f'1) SE È UNA RICHIESTA REALE / EMAIL PERTINENTE: prepara la bozza/deliverable e registra il risultato con:\n'
                f'   python tools/watcher/backoffice_watcher.py complete-task --event-id {ev_id} '
                f'--summary "<riepilogo chiaro in italiano>" [--detail "<dettaglio>"] [--draft-eml "<percorso_bozza.eml>"] [--artifact "<percorso_pdf>"] --json\n'
                f'2) SE È UN FALSO POSITIVO LEGITTIMO (email reale di contatto/fornitore/ente che NON è una richiesta di preventivo e non richiede bozza): '
                f'NON chiamare complete-task e NON creare bozze; scarta silenziosamente (l\'email resta intatta in Posta in Arrivo) con:\n'
                f'   python tools/watcher/backoffice_watcher.py dismiss-event --event-id {ev_id} --kind false_positive --reason "<motivo breve>" --json\n'
                f'3) SE È SPAM COMMERCIALE / PROPOSTA NON RICHIESTA / COLD-OUTREACH (es. agenzie, offerte buste paga, SEO, telemarketing che propongono di inviare un loro preventivo): '
                f'NON chiamare complete-task e NON creare bozze; scarta, blocca il mittente in blacklist e sposta in Spam silenziosamente con:\n'
                f'   python tools/watcher/backoffice_watcher.py dismiss-event --event-id {ev_id} --kind commercial_spam --reason "<motivo breve>" --json\n'
                f'Appena il comando risponde "ok": true, NON scrivere alcuna risposta testuale finale di chiusura '
                f'(che farebbe suonare una doppia notifica desktop da Antigravity). Chiama subito '
                f"schedule(DurationSeconds=259200, Prompt='idle_cleanup') e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): la notifica all'utente (se dovuta) la gestisce già il Centro Notifiche."
            )
            base_prompt = base_prompt + "\n\n" + "\n\n".join(extra_directives)
        marker = f"[Richiesta #{ev_id}]"
        prompt = base_prompt if marker in base_prompt else f"{marker} {base_prompt}"

        is_scad = src_low == "scadenziario"
        is_quote = "preventiv" in str(ev.get("rule_id") or "").lower()
        r_name = str(payload.get("rule_name") or "").strip()
        short_subj = str(sig.get("subject") or ev.get("title") or "Attività")[:48]
        if src_low == "scheduled_task":
            conv_title = f"Incarico #{ev_id} — {short_subj}"
        elif src_low == "calendar":
            conv_title = f"Briefing #{ev_id} — {short_subj}"
        elif src_low == "stale_followup":
            conv_title = f"Follow-up #{ev_id} — {short_subj}"
        elif is_scad:
            conv_title = f"Scadenziario #{ev_id} — {sender_label}"
        elif is_quote:
            conv_title = f"Preventivo #{ev_id} — {sender_label}"
        else:
            conv_title = f"{r_name or 'Avviso Email'} #{ev_id} — {sender_label}"
        cfg_now = load_watcher_rules(get_rules_path(user_root))
        w_cfg = cfg_now.get("wakeup") or {}
        meta_s_ev = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
        task_id_ev = str(meta_s_ev.get("task_id") or meta_s_ev.get("item_id") or "").strip()
        prev_retry = payload.get("retry_state") if isinstance(payload.get("retry_state"), dict) else {}
        prev_attempts = int(prev_retry.get("attempts") or 0)

        # Gate di connettività + prontezza Language Server (evita fallimenti a freddo quando il PC è offline)
        rt_ready = check_agent_runtime_ready()
        if not rt_ready.get("ok"):
            store.update_wakeup_status(ev_id, "deferred_offline")
            store.update_event_payload(
                ev_id,
                {
                    "ai_error": "",
                    "retry_state": {
                        "reason": str(rt_ready.get("reason") or "offline_or_ls_not_ready"),
                        "attempts": prev_attempts,
                        "next_retry_at": time.time() + 30.0,
                        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                    },
                },
            )
            if task_id_ev:
                _update_todo_execution_state(user_root, task_id_ev, "deferred_offline")
            logger.info(
                "Auto-prepare rimandato (offline/runtime non pronto) evento=%s reason=%s",
                ev_id,
                rt_ready.get("reason"),
            )
            return

        if task_id_ev:
            _update_todo_execution_state(user_root, task_id_ev, "running")

        used_silent_worker = False
        if is_proactive_task:
            model_name = str((cfg_now.get("proactive") or {}).get("model") or "flash")
            if wakeup_adapter._has_ls_env():
                used_silent_worker = True
                res = wakeup_adapter.create_antigravity_conversation(
                    prompt=prompt,
                    title=conv_title,
                    model=model_name,
                    tags=["watcher", "proactive_task", "silent_worker"],
                    timeout=15,
                )
            else:
                res = wakeup_adapter.start_agentapi_conversation(
                    prompt=prompt,
                    title=conv_title,
                    model=model_name,
                )
        else:
            model_name = str(w_cfg.get("model") or "flash")
            if wakeup_adapter._has_ls_env():
                used_silent_worker = True
                res = wakeup_adapter.create_antigravity_conversation(
                    prompt=prompt,
                    title=conv_title,
                    model=model_name,
                    tags=["watcher", "email_auto_prepare", "silent_worker"],
                    timeout=15,
                )
            else:
                res = wakeup_adapter.start_agentapi_conversation(
                    prompt=prompt,
                    title=conv_title,
                    model=model_name,
                )
        ok_flag = bool(res.get("ok"))
        cid = str(res.get("conversation_id") or "").strip()
        if not ok_flag:
            err_msg = str(res.get("error") or "Errore avvio elaborazione")
            is_auth_err = any(p.search(err_msg) for p in wakeup_adapter.AUTH_ERROR_PATTERNS)
            if not is_auth_err and prev_attempts < _MAX_ONLINE_RETRY_ATTEMPTS:
                delay_s = _RETRY_BACKOFF_SECONDS[min(prev_attempts, len(_RETRY_BACKOFF_SECONDS) - 1)]
                store.update_wakeup_status(ev_id, "retry_pending")
                store.update_event_payload(
                    ev_id,
                    {
                        "ai_backend": "agentapi",
                        "ai_conv_id": cid,
                        "ai_opened_at": time.time(),
                        "ai_error": "",
                        "retry_state": {
                            "reason": err_msg[:200],
                            "attempts": prev_attempts + 1,
                            "next_retry_at": time.time() + delay_s,
                            "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                        },
                    },
                )
                if task_id_ev:
                    _update_todo_execution_state(user_root, task_id_ev, "retry_pending")
                logger.warning(
                    "Auto-prepare fallito (transitorio) evento=%s (tentativo %s/%s, retry tra %ss): %s",
                    ev_id,
                    prev_attempts + 1,
                    _MAX_ONLINE_RETRY_ATTEMPTS,
                    delay_s,
                    err_msg,
                )
                return
            store.update_wakeup_status(ev_id, "failed")
            store.update_event_payload(
                ev_id,
                {
                    "ai_backend": "agentapi",
                    "ai_conv_id": cid,
                    "ai_opened_at": time.time(),
                    "ai_error": err_msg,
                },
            )
            if task_id_ev:
                _update_todo_execution_state(user_root, task_id_ev, "failed")
            logger.warning("Auto-prepare agentapi fallito definitivamente per evento %s: %s", ev_id, err_msg)
            return

        store.update_wakeup_status(ev_id, "running")
        store.update_event_payload(
            ev_id,
            {
                "ai_backend": "agentapi",
                "ai_conv_id": cid,
                "ai_opened_at": time.time(),
                "ai_error": "",
            },
        )

        # Attende fino a 180s che la proposta, il preventivo o il deliverable siano pronti prima di notificare l'utente
        deadline = time.time() + (180.0 if is_proactive_task else 120.0)
        final_live: Dict[str, Any] = {}
        ev_latest = ev
        waiting_user_ticks = 0
        while time.time() < deadline and not stop_ev.wait(1.5):
            evs_now = store.recent_events(unread_only=False, limit=60)
            ev_latest = next((item for item in evs_now if int(item.get("id") or 0) == int(ev_id)), ev)
            final_live = live_bridge.build_event_live_state(ev_latest, user_root=user_root)
            if is_proactive_task:
                cur_deliv = (ev_latest.get("payload") or {}).get("deliverable")
                if isinstance(cur_deliv, dict) and str(cur_deliv.get("summary") or "").strip():
                    break
                if final_live.get("phase") == "waiting_user":
                    cand_txt = str(final_live.get("last_reply") or "").strip()
                    if cand_txt and not live_bridge._is_interim_delegation_reply(cand_txt):
                        waiting_user_ticks += 1
                        if waiting_user_ticks >= 4:
                            break
                    else:
                        waiting_user_ticks = 0
                else:
                    waiting_user_ticks = 0
            elif (
                str(ev_latest.get("action") or "").strip().lower() == "discard"
                or str(ev_latest.get("wakeup_status") or "").strip().lower() in ("ai_discarded", "ai_spam_blocked")
                or (
                    isinstance((ev_latest.get("payload") or {}).get("deliverable"), dict)
                    and (
                        str(((ev_latest.get("payload") or {}).get("deliverable") or {}).get("summary") or "").strip()
                        or str(((ev_latest.get("payload") or {}).get("deliverable") or {}).get("draft_eml_path") or "").strip()
                    )
                )
                or final_live.get("phase") == "waiting_user"
                or final_live.get("quote") is not None
            ):
                break

        ev_latest = store.get_event(ev_id) or ev_latest
        event_url = f"{center_url_ref[0].rstrip('/')}/?event={ev_id}"
        if is_proactive_task:
            latest_pl = ev_latest.get("payload") or {}
            deliv = latest_pl.get("deliverable")
            if not isinstance(deliv, dict) or not str(deliv.get("summary") or "").strip():
                cand_reply = str(final_live.get("last_reply") or "").strip()
                if not cand_reply or live_bridge._is_interim_delegation_reply(cand_reply):
                    if prev_attempts < _MAX_ONLINE_RETRY_ATTEMPTS:
                        delay_s = _RETRY_BACKOFF_SECONDS[min(prev_attempts, len(_RETRY_BACKOFF_SECONDS) - 1)]
                        store.update_wakeup_status(ev_id, "retry_pending")
                        store.update_event_payload(
                            ev_id,
                            {
                                "ai_error": "",
                                "retry_state": {
                                    "reason": "no_deliverable_timeout",
                                    "attempts": prev_attempts + 1,
                                    "next_retry_at": time.time() + delay_s,
                                    "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                                },
                            },
                        )
                        if task_id_ev:
                            _update_todo_execution_state(user_root, task_id_ev, "retry_pending")
                    logger.warning(
                        "Auto-prepare proattivo evento=%s cid=%s senza deliverable finale (risposta intermedia/vuota); nessuna notifica prematura.",
                        ev_id,
                        cid,
                    )
                    return
                fallback_deliv = {
                    "summary": cand_reply[:1200],
                    "detail": "",
                    "artifacts": [],
                    "draft_eml_path": "",
                    "completed_at": datetime.datetime.now().isoformat(timespec="seconds"),
                }
                store.update_event_payload(ev_id, {"deliverable": fallback_deliv})
                deliv = fallback_deliv
                meta_s = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
                t_id = str(meta_s.get("task_id") or meta_s.get("item_id") or "").strip()
                if t_id:
                    _update_todo_on_task_complete(user_root, t_id, ev_id, deliv)
            store.update_wakeup_status(ev_id, "triggered")
            if src_low == "scheduled_task" and not dry_run:
                ext_id_done = str(ev.get("external_id") or "").strip()
                if ext_id_done:
                    threading.Thread(
                        target=_mark_remote_fired_scheduled_id,
                        args=(ext_id_done, "local_pc"),
                        daemon=True,
                    ).start()
            cal_cfg = (cfg_now.get("proactive") or {}).get("calendar") or {}
            t_title = str(payload.get("notification_title") or ev.get("title") or "Risultato pronto")
            t_body = str((deliv or {}).get("summary") or sig.get("subject") or "Risultato pronto per revisione")[:220]
            _send_or_defer_toast(
                store,
                logger,
                event_id=ev_id,
                rule_id=ev.get("rule_id"),
                title=t_title,
                body=t_body,
                launch_url=event_url,
                buttons=_build_event_toast_buttons("Apri risultato", event_url, ev_id, rules_cfg=cfg_now),
                defer_in_meeting=bool(cal_cfg.get("meeting_aware_dnd", True)),
                meeting_active=meeting_active_ref[0],
            )
            _sync_badge()
            try:
                cleanup_res = wakeup_adapter.cleanup_silent_worker_conversations(keep_id=cid)
                if cleanup_res.get("deleted_count"):
                    logger.info(
                        "Pulite %s chat di servizio silent_worker precedenti.",
                        cleanup_res.get("deleted_count"),
                    )
            except Exception:
                pass
            if cid:
                _schedule_silent_conversation_delete(
                    target_cid=cid,
                    stop_ev=stop_ev,
                    logger=logger,
                    label=f"silent_worker-{ev_id}",
                    delay_sec=4.0,
                    retry_delay_sec=4.0,
                )
            logger.info("Auto-prepare proattivo completato evento=%s cid=%s", ev_id, cid)
            return

        ev_ai_dismissed = (
            str(ev_latest.get("action") or "").strip().lower() == "discard"
            or str(ev_latest.get("wakeup_status") or "").strip().lower() in ("ai_discarded", "ai_spam_blocked")
        )
        if not ev_ai_dismissed:
            store.update_wakeup_status(ev_id, "triggered")

        latest_pl_em = ev_latest.get("payload") or {}
        if used_silent_worker:
            if not ev_ai_dismissed and not isinstance(latest_pl_em.get("deliverable"), dict) and final_live.get("quote") is None:
                cand_em_reply = str(final_live.get("last_reply") or "").strip()
                if cand_em_reply and not live_bridge._is_interim_delegation_reply(cand_em_reply):
                    store.update_event_payload(
                        ev_id,
                        {
                            "deliverable": {
                                "summary": cand_em_reply[:1600],
                                "detail": "",
                                "artifacts": [],
                                "draft_eml_path": "",
                                "completed_at": datetime.datetime.now().isoformat(timespec="seconds"),
                            }
                        },
                    )
            try:
                cleanup_res = wakeup_adapter.cleanup_silent_worker_conversations(keep_id=cid)
                if cleanup_res.get("deleted_count"):
                    logger.info("Pulite %s chat di servizio silent_worker precedenti.", cleanup_res.get("deleted_count"))
            except Exception:
                pass
            if cid:
                _schedule_silent_conversation_delete(
                    target_cid=cid,
                    stop_ev=stop_ev,
                    logger=logger,
                    label=f"email_worker-{ev_id}",
                    delay_sec=4.0,
                    retry_delay_sec=4.0,
                    on_deleted=lambda _eid=ev_id: store.update_event_payload(_eid, {"ai_conv_id": ""}),
                )

        if ev_ai_dismissed:
            _sync_badge()
            logger.info(
                "Auto-prepare scartato silenziosamente dall'AI evento=%s status=%s cid=%s",
                ev_id,
                ev_latest.get("wakeup_status"),
                cid,
            )
            return

        # Salta il Toast se l'utente ha già letto o scartato la notifica durante l'elaborazione
        ev_already_handled = (
            str(ev_latest.get("status") or "").strip().lower() == "read"
            or str(ev_latest.get("action") or "").strip().lower() in ("discard", "merged")
        )
        cal_cfg_em = (cfg_now.get("proactive") or {}).get("calendar") or {}
        defer_em = bool(cal_cfg_em.get("meeting_aware_dnd", True))
        if not ev_already_handled:
            quote = final_live.get("quote") or {}
            cliente_nome = str(quote.get("cliente_nome") or sender_label)
            tot_val = float(quote.get("totale") or 0.0)
            tot_txt = f" (€ {tot_val:.2f})" if tot_val > 0 else ""
            subj_txt = str(sig.get("subject") or ev.get("title") or "Proposta pronta")
            rel_cnt = len(latest_pl_em.get("related_events") or [])
            if rel_cnt > 0:
                subj_txt = f"{subj_txt} (+{rel_cnt} collegate)"
            is_scad = str(ev.get("source") or "").strip().lower() == "scadenziario"
            if is_scad:
                tp = _build_scadenziario_toast_payload(sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {})
                _send_or_defer_toast(
                    store,
                    logger,
                    event_id=ev_id,
                    rule_id=ev.get("rule_id"),
                    title=tp["title"],
                    body=tp["body"],
                    body2=tp["body2"] or None,
                    launch_url=event_url,
                    buttons=_build_event_toast_buttons("Apri avvisi", event_url, ev_id, rules_cfg=cfg_now),
                    defer_in_meeting=defer_em,
                    meeting_active=meeting_active_ref[0],
                )
            else:
                is_custom = payload.get("rule_origin") == "custom" or bool(payload.get("notification_title"))
                toast_t = (
                    str(payload.get("notification_title") or f"Avviso Email: {payload.get('rule_name') or 'Notifica'}")
                    if is_custom
                    else "Proposta pronta via Email"
                )
                _send_or_defer_toast(
                    store,
                    logger,
                    event_id=ev_id,
                    rule_id=ev.get("rule_id"),
                    title=toast_t,
                    body=f"{cliente_nome} - {subj_txt}{tot_txt}",
                    body2="Avviso una tantum completato e rimosso" if payload.get("one_shot_consumed") else None,
                    launch_url=event_url,
                    buttons=_build_event_toast_buttons("Apri avviso" if is_custom else "Apri richiesta", event_url, ev_id, rules_cfg=cfg_now),
                    defer_in_meeting=defer_em,
                    meeting_active=meeting_active_ref[0],
                )
        _sync_badge()
        logger.info("Auto-prepare completato evento=%s cid=%s", ev_id, cid)

    def _get_presence_state() -> Dict[str, Any]:
        with presence_lock:
            return dict(presence_state)

    def _get_presence_paused() -> bool:
        with presence_lock:
            return bool(presence_state["local_email_paused"])

    def _is_active_local_leader() -> bool:
        if remote_telegram or not use_sidecar:
            return True
        with presence_lock:
            return bool(presence_state["is_leader"]) and not bool(presence_state["local_email_paused"])

    def _on_become_leader() -> None:
        _invalidate_shared_watcher_caches()
        try:
            _sync_shared_email_cursors_from_kv(store)
        except Exception:
            pass
        try:
            import email_tool as _et_ld  # type: ignore

            _sync_cursor_from_presence_payload(store, _et_ld.bridge_presence_status(owner="remote_vm"))
        except Exception:
            pass
        try:
            import user_repo_git as _urg_ld  # type: ignore

            _urg_ld.ensure_git_pull_once(user_root, force=True, timeout=10)
        except Exception:
            pass
        logger.info("Ruolo attivo acquisito su questo PC (%s): sincronizzati cursori e stato.", machine_identity["hostname"])

    def _on_step_down_to_standby(new_leader_host: str) -> None:
        try:
            cfg_sd = load_watcher_rules(get_rules_path(user_root))
            _publish_shared_email_cursors_to_kv(store, cfg_sd)
        except Exception:
            pass
        logger.info("Passaggio silenzioso in Standby: sta operando %s.", new_leader_host or "un altro PC")

    def _build_presence_meta() -> Dict[str, Any]:
        meta: Dict[str, Any] = {"host": machine_identity["hostname"], "mode": "sidecar"}
        try:
            cfg_now = load_watcher_rules(get_rules_path(user_root))
            meta.update(_collect_local_cursor_meta(store, cfg_now))
        except Exception:
            pass
        return meta

    def _release_presence_lease() -> Dict[str, Any]:
        if dry_run or remote_telegram or not use_sidecar:
            return {"ok": True, "skipped": True}
        with presence_lock:
            cur_is_leader = bool(presence_state["is_leader"])
            proto_ver = int(presence_state.get("protocol_version") or 0)
        try:
            res = _release_local_pc_leadership(
                machine_identity,
                _build_presence_meta(),
                current_is_leader=cur_is_leader,
                protocol_version=proto_ver,
            )
            with presence_lock:
                if res.get("kv_configured") is not None:
                    presence_state["kv_configured"] = bool(res.get("kv_configured"))
                if res.get("released"):
                    presence_state["expires_at"] = None
                presence_state["last_error"] = "" if res.get("ok") else str(res.get("error") or "")
            return res
        except Exception as exc:
            with presence_lock:
                presence_state["last_error"] = str(exc)
            return {"ok": False, "error": str(exc)}

    def _send_presence_heartbeat(
        *,
        force_active_hint: bool = False,
        trigger_poll_on_promote: bool = True,
    ) -> Dict[str, Any]:
        if dry_run or remote_telegram or not use_sidecar:
            return {"ok": True, "skipped": True}
        with presence_lock:
            heartbeat_in_flight_ref[0] = True
            paused_now = bool(presence_state["local_email_paused"])
            prev_is_leader = bool(presence_state["is_leader"])
        try:
            if paused_now:
                res_rel = _release_presence_lease()
                with presence_lock:
                    next_heartbeat_retry_wall_ref[0] = 0.0
                return res_rel
            try:
                meta = _build_presence_meta()
                act = device_activity.get_os_activity_snapshot()
                if force_active_hint:
                    now_ms_hint = int(time.time() * 1000)
                    act = {
                        **act,
                        "idle_sec": 0,
                        "session_locked": False,
                        "last_active_ms": now_ms_hint,
                        "active": True,
                    }
                res = _negotiate_local_pc_leadership(
                    machine_identity,
                    act,
                    presence_ttl_sec,
                    meta,
                    current_is_leader=prev_is_leader,
                )
                became_leader = False
                stepped_down = False
                new_leader_host = ""
                with presence_lock:
                    if res.get("kv_configured") is not None:
                        presence_state["kv_configured"] = bool(res.get("kv_configured"))
                    if res.get("ok"):
                        new_is_leader = bool(res.get("is_leader", True))
                        new_leader_host = str(res.get("leader_host") or "")
                        presence_state["is_leader"] = new_is_leader
                        presence_state["standby"] = not new_is_leader
                        presence_state["leader_device_id"] = str(res.get("leader_device_id") or machine_identity["device_id"])
                        presence_state["leader_host"] = new_leader_host or machine_identity["hostname"]
                        presence_state["fencing_token"] = int(res.get("fencing_token") or 0)
                        presence_state["handoff_reason"] = str(res.get("handoff_reason") or "")
                        presence_state["protocol_version"] = int(res.get("protocol_version") or presence_state.get("protocol_version") or 0)
                        presence_state["last_heartbeat_at"] = res.get("updated_at")
                        presence_state["expires_at"] = res.get("expires_at")
                        presence_state["last_error"] = ""
                        now_w = time.time()
                        last_heartbeat_wall_ref[0] = now_w
                        last_standby_probe_wall_ref[0] = now_w
                        next_heartbeat_retry_wall_ref[0] = 0.0
                        if new_is_leader:
                            last_cursor_sig_ref[0] = json.dumps(
                                {
                                    "email_account": meta.get("email_account"),
                                    "email_folder": meta.get("email_folder"),
                                    "email_uidvalidity": meta.get("email_uidvalidity"),
                                    "email_last_uid": meta.get("email_last_uid"),
                                },
                                sort_keys=True,
                            )
                        became_leader = (not prev_is_leader) and new_is_leader
                        stepped_down = prev_is_leader and (not new_is_leader)
                    else:
                        err_msg = str(res.get("error") or "heartbeat_failed")
                        presence_state["last_error"] = err_msg
                        next_heartbeat_retry_wall_ref[0] = time.time() + 30.0
                        logger.warning("Presence heartbeat fallito: %s (retry in 30s)", err_msg)
                if became_leader:
                    _on_become_leader()
                    if trigger_poll_on_promote:
                        threading.Thread(target=_safe_poll, daemon=True).start()
                elif stepped_down:
                    _on_step_down_to_standby(new_leader_host)
                return res
            except Exception as exc:
                with presence_lock:
                    presence_state["last_error"] = str(exc)
                    next_heartbeat_retry_wall_ref[0] = time.time() + 30.0
                logger.warning("Presence heartbeat eccezione: %s (retry in 30s)", exc)
                return {"ok": False, "error": str(exc)}
        finally:
            with presence_lock:
                heartbeat_in_flight_ref[0] = False

    def _toggle_presence_handoff(paused: bool) -> Dict[str, Any]:
        target_paused = bool(paused)
        update_presence_settings(get_rules_path(user_root), local_email_paused=target_paused)
        with presence_lock:
            presence_state["local_email_paused"] = target_paused
            presence_state["handoff_active"] = target_paused
        if not dry_run and use_sidecar and not remote_telegram:
            if target_paused:
                _release_presence_lease()
                logger.info("Handoff manuale: monitoraggio email ceduto a Telegram.")
            else:
                try:
                    import email_tool  # type: ignore
                    _sync_cursor_from_presence_payload(store, email_tool.bridge_presence_status(owner="remote_vm"))
                except Exception:
                    pass
                _send_presence_heartbeat()
                logger.info("Handoff manuale: monitoraggio email ripreso su PC locale.")
                threading.Thread(target=_safe_poll, daemon=True).start()
        _sync_badge(force_count=store.unread_count(), force_refresh=True)
        return {
            "ok": True,
            "local_email_paused": target_paused,
            "handoff_active": target_paused,
            "presence": _get_presence_state(),
            "message": (
                "Monitoraggio email passato a Telegram."
                if target_paused
                else "Monitoraggio email ripreso su questo PC."
            ),
        }

    def _tray_toggle_presence(paused: bool) -> None:
        res = _toggle_presence_handoff(paused)
        if not dry_run:
            body_txt = (
                "Monitoraggio email passato a Telegram: le nuove notifiche arrivano sul bot Manager."
                if res.get("local_email_paused")
                else "Monitoraggio email ripreso su questo PC: le nuove notifiche vengono gestite qui."
            )
            t_res = win_notify.send_windows_toast(
                title="Monitoraggio Email",
                body=body_txt,
                launch_url=center_url_ref[0],
            )
            _log_toast_result(logger, t_res, event_id=None, rule_id="presence_toggle", title="Monitoraggio Email")

    def _safe_poll() -> Dict[str, Any]:
        try:
            if use_sidecar and not remote_telegram:
                with presence_lock:
                    local_paused = bool(presence_state["local_email_paused"])
                    is_leader_now = bool(presence_state["is_leader"])
                if local_paused:
                    if not dry_run:
                        _release_presence_lease()
                    logger.info("Polling email locale saltato: handoff attivo su Telegram.")
                    return {
                        "ok": True,
                        "skipped_local_paused": True,
                        "total_scanned": 0,
                        "discarded": 0,
                        "matched_or_notified": 0,
                        "unread_total": store.unread_count(),
                    }
                if not is_leader_now:
                    return {
                        "ok": True,
                        "skipped_standby": True,
                        "total_scanned": 0,
                        "discarded": 0,
                        "matched_or_notified": 0,
                        "unread_total": store.unread_count(),
                    }
            auto_cb = _enqueue_auto_prepare if (use_sidecar and wakeup_adapter.has_agentapi_runtime()) else None
            res = poll_once(
                user_root=user_root,
                mock_eml_dir=mock_eml_dir,
                state_db=db_path,
                dry_run=dry_run,
                notify_url=center_url_ref[0],
                on_auto_prepare=auto_cb,
                remote_telegram=remote_telegram,
                bridge_state_dir=bridge_state_dir,
                ignore_presence=ignore_presence,
            )
            if res.get("skipped_presence"):
                exp = str((res.get("presence") or {}).get("expires_at") or "N/D")
                logger.info("PC locale attivo (lease valido fino a %s): salto polling email", exp)
            else:
                logger.info(
                    "Poll completato: scanned=%s discarded=%s matched=%s unread=%s diags=%s",
                    res.get("total_scanned"),
                    res.get("discarded"),
                    res.get("matched_or_notified"),
                    res.get("unread_total"),
                    res.get("sensors"),
                )
                if use_sidecar and not remote_telegram and not dry_run:
                    new_sig_cnt = int(((res.get("sensors") or {}).get("email") or {}).get("new_signals") or 0)
                    cursor_changed = False
                    try:
                        cfg_c = load_watcher_rules(get_rules_path(user_root))
                        cur_m = _collect_local_cursor_meta(store, cfg_c)
                        cur_sig = json.dumps(
                            {
                                "email_account": cur_m.get("email_account"),
                                "email_folder": cur_m.get("email_folder"),
                                "email_uidvalidity": cur_m.get("email_uidvalidity"),
                                "email_last_uid": cur_m.get("email_last_uid"),
                            },
                            sort_keys=True,
                        )
                        with presence_lock:
                            cursor_changed = last_cursor_sig_ref[0] is not None and cur_sig != last_cursor_sig_ref[0]
                    except Exception:
                        pass
                    if new_sig_cnt > 0 or cursor_changed:
                        try:
                            cfg_pub = load_watcher_rules(get_rules_path(user_root))
                            threading.Thread(target=_publish_shared_email_cursors_to_kv, args=(store, cfg_pub), daemon=True).start()
                        except Exception:
                            pass
                        threading.Thread(target=_send_presence_heartbeat, daemon=True).start()
            _sync_badge(int(res.get("unread_total") or 0))
            return res
        except Exception as exc:
            logger.exception("Errore poll: %s", exc)
            sys.stderr.write(
                f"{datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} [watcher] errore poll: {exc}\n"
            )
            return {"ok": False, "error": str(exc)}

    def _wakeup_event(event_id: Optional[int] = None, custom_prompt: Optional[str] = None) -> Dict[str, Any]:
        evs = store.recent_events(unread_only=False, limit=50)
        ev = None
        if event_id is not None:
            ev = next((item for item in evs if int(item.get("id") or 0) == int(event_id)), None)
        elif evs:
            ev = evs[0]
        if not ev:
            return {"ok": False, "error": "evento_non_trovato", "message": "Notifica non trovata."}

        ev_id = int(ev["id"])
        if dry_run:
            logger.info("Wakeup manuale evento %s (dry_run=True)", ev_id)
            return {
                "ok": True,
                "dry_run": True,
                "backend": "dry_run",
                "event_id": ev_id,
                "message": "Modalità simulazione attiva: elaborazione solo simulata.",
            }

        payload = ev.get("payload") or {}
        sig = payload.get("signal") or {}
        is_scad = str(ev.get("source") or "").strip().lower() == "scadenziario"
        is_quote = "preventiv" in str(ev.get("rule_id") or "").lower()
        r_name = str(payload.get("rule_name") or "").strip()
        sender_label = str(sig.get("sender_name") or ev.get("sender") or "Cliente")
        if is_scad:
            conv_title = f"Scadenziario #{ev_id} — {sender_label}"
        elif is_quote:
            conv_title = f"Preventivo #{ev_id} — {sender_label}"
        else:
            conv_title = f"{r_name or 'Avviso Email'} #{ev_id} — {sender_label}"
        custom_clean = str(custom_prompt or "").strip()
        if custom_clean:
            base_prompt = f"{_build_scadenziario_context_prefix(ev)}\n\nRichiesta utente: {custom_clean}" if is_scad else custom_clean
        else:
            raw_base = payload.get("prompt") or f"Analizza l'evento watcher: {ev.get('title')} ({ev.get('sender')})"
            base_prompt = f"{_build_scadenziario_context_prefix(ev)}\n\n{raw_base}" if is_scad else raw_base
        marker = f"[Richiesta #{ev_id}]"
        prompt = base_prompt if marker in base_prompt else f"{marker} {base_prompt}"
        w_cfg = load_watcher_rules(get_rules_path(user_root)).get("wakeup") or {}

        if wakeup_adapter.has_agentapi_runtime():
            opened_at = time.time()
            res = wakeup_adapter.start_agentapi_conversation(
                prompt=prompt,
                title=conv_title,
                model=str(w_cfg.get("model") or "flash"),
            )
            ok_flag = bool(res.get("ok"))
            cid = str(res.get("conversation_id") or "").strip()
            store.update_wakeup_status(ev_id, "running" if ok_flag else "failed")
            store.update_event_payload(
                ev_id,
                {
                    "ai_backend": "agentapi",
                    "ai_conv_id": cid,
                    "ai_opened_at": opened_at,
                    "ai_error": res.get("error") or "",
                },
            )
            logger.info("Avvio agentapi evento %s -> ok=%s cid=%s", ev_id, ok_flag, cid)
            return {
                "ok": ok_flag,
                "event_id": ev_id,
                "conversation_id": cid,
                "message": "Elaborazione avviata." if ok_flag else (res.get("error") or "Impossibile avviare elaborazione."),
                "error": "" if ok_flag else (res.get("error") or "Errore avvio elaborazione"),
            }

        known_convs = live_bridge.list_cli_brain_ids()
        opened_at = time.time()
        w_res = wakeup_adapter.launch_interactive_agy_terminal(
            prompt=prompt,
            project=str(w_cfg.get("project") or ""),
            model=str(w_cfg.get("model") or "gemini-helium-low"),
            cwd=str(ENGINE_ROOT),
            dry_run=False,
            mode=str(w_cfg.get("mode") or "auto"),
            skip_permissions=bool(w_cfg.get("skip_permissions", True)),
            add_dirs=[str(user_root)],
        )
        ok_flag = bool(w_res.get("ok"))
        store.update_wakeup_status(ev_id, "opened_terminal" if ok_flag else "failed")
        store.update_event_payload(
            ev_id,
            {
                "ai_backend": w_res.get("backend") or "agy_interactive_terminal",
                "ai_pid": w_res.get("pid"),
                "ai_known_convs": known_convs,
                "ai_opened_at": opened_at,
                "ai_conv_id": "",
                "ai_error": w_res.get("error") or "",
            },
        )
        logger.info("Apertura sessione AI evento %s -> ok=%s pid=%s", ev_id, ok_flag, w_res.get("pid"))
        if ok_flag:
            return {
                "ok": True,
                "opened": True,
                "event_id": ev_id,
                "pid": w_res.get("pid"),
                "message": "Elaborazione avviata.",
            }
        return {
            "ok": False,
            "opened": False,
            "event_id": ev_id,
            "error": w_res.get("error") or "Impossibile avviare l'elaborazione.",
        }

    def _followup_event(event_id: Optional[int], prompt: str, focus_terminal: bool = False) -> Dict[str, Any]:
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            return {"ok": False, "error": "prompt_vuoto", "message": "Scrivi un'istruzione prima di inviare."}
        evs = store.recent_events(unread_only=False, limit=60)
        ev = next((item for item in evs if int(item.get("id") or 0) == int(event_id or 0)), None)
        if not ev:
            return {"ok": False, "error": "evento_non_trovato", "message": "Notifica non trovata."}

        ev_id = int(ev["id"])
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "event_id": ev_id,
                "message": "Modalità simulazione: invio solo simulato.",
            }

        payload = ev.get("payload") or {}
        ai_backend = str(payload.get("ai_backend") or "").strip().lower()
        ai_pid = payload.get("ai_pid")
        conv_id = str(payload.get("ai_conv_id") or "").strip()
        if not conv_id:
            found_cid = live_bridge.find_conversation_for_event(ev) or ""
            if found_cid:
                conv_id = found_cid
                store.update_event_payload(ev_id, {"ai_conv_id": conv_id})

        if (ai_backend == "agentapi" or wakeup_adapter.has_agentapi_runtime()) and conv_id:
            res = wakeup_adapter.send_agentapi_message(conv_id, clean_prompt)
            if res.get("ok"):
                logger.info("Follow-up agentapi inviato cid=%s evento=%s", conv_id, ev_id)
                return {"ok": True, "event_id": ev_id, "conv_id": conv_id, "message": "Istruzione inviata all'assistente."}
            # Se la chat silent_worker è stata rimossa, azzera conv_id e fai cold-start pulito
            conv_id = ""
            store.update_event_payload(ev_id, {"ai_conv_id": ""})

        is_scad = str(ev.get("source") or "").strip().lower() == "scadenziario"
        is_quote = "preventiv" in str(ev.get("rule_id") or "").lower()
        r_name = str(payload.get("rule_name") or "").strip()
        sig = payload.get("signal") or {}
        sender_label = str(sig.get("sender_name") or ev.get("sender") or "Cliente")
        if is_scad:
            conv_title = f"Scadenziario #{ev_id} — {sender_label}"
        elif is_quote:
            conv_title = f"Preventivo #{ev_id} — {sender_label}"
        else:
            conv_title = f"{r_name or 'Avviso Email'} #{ev_id} — {sender_label}"

        if wakeup_adapter.has_agentapi_runtime() and not conv_id:
            w_cfg = load_watcher_rules(get_rules_path(user_root)).get("wakeup") or {}
            opened_at = time.time()
            first_turn_prompt = (
                f"[Richiesta #{ev_id}] {_build_scadenziario_context_prefix(ev)}\n\nRichiesta utente: {clean_prompt}"
                if is_scad
                else f"[Richiesta #{ev_id}] {clean_prompt}"
            )
            res = wakeup_adapter.start_agentapi_conversation(
                prompt=first_turn_prompt,
                title=conv_title,
                model=str(w_cfg.get("model") or "flash"),
            )
            ok_flag = bool(res.get("ok"))
            new_cid = str(res.get("conversation_id") or "").strip()
            store.update_wakeup_status(ev_id, "running" if ok_flag else "failed")
            store.update_event_payload(
                ev_id,
                {
                    "ai_backend": "agentapi",
                    "ai_conv_id": new_cid,
                    "ai_opened_at": opened_at,
                    "ai_error": res.get("error") or "",
                },
            )
            logger.info("Follow-up cold-start agentapi evento=%s ok=%s cid=%s", ev_id, ok_flag, new_cid)
            return {
                "ok": ok_flag,
                "event_id": ev_id,
                "conv_id": new_cid,
                "message": "Istruzione inviata all'assistente." if ok_flag else (res.get("error") or "Invio non riuscito."),
                "error": "" if ok_flag else (res.get("error") or "Invio non riuscito."),
            }

        if ai_pid and live_bridge.is_pid_running(ai_pid):
            inj = live_bridge.send_prompt_to_console_pid(int(ai_pid), clean_prompt, focus_window=focus_terminal)
            if inj.get("ok"):
                logger.info("Follow-up inviato a console attiva PID=%s evento=%s", ai_pid, ev_id)
            else:
                logger.warning("Fallback follow-up PID=%s evento=%s: %s", ai_pid, ev_id, inj.get("error"))
            return {"event_id": ev_id, "pid": ai_pid, "conv_id": conv_id, **inj}

        w_cfg = load_watcher_rules(get_rules_path(user_root)).get("wakeup") or {}
        if not conv_id:
            term_prompt = (
                f"[Richiesta #{ev_id}] {_build_scadenziario_context_prefix(ev)}\n\nRichiesta utente: {clean_prompt}"
                if is_scad
                else f"[Richiesta #{ev_id}] {clean_prompt}"
            )
        else:
            term_prompt = clean_prompt
        w_res = wakeup_adapter.launch_interactive_agy_terminal(
            prompt=term_prompt,
            project=str(w_cfg.get("project") or ""),
            model=str(w_cfg.get("model") or "gemini-helium-low"),
            cwd=str(ENGINE_ROOT),
            dry_run=False,
            resume_conv_id=conv_id,
            mode=str(w_cfg.get("mode") or "auto"),
            skip_permissions=bool(w_cfg.get("skip_permissions", True)),
            add_dirs=[str(user_root)],
        )
        ok_flag = bool(w_res.get("ok"))
        store.update_wakeup_status(ev_id, "opened_terminal" if ok_flag else "failed")
        store.update_event_payload(
            ev_id,
            {
                "ai_backend": w_res.get("backend") or "agy_interactive_terminal",
                "ai_pid": w_res.get("pid"),
                "ai_conv_id": conv_id,
                "ai_error": w_res.get("error") or "",
            },
        )
        if ok_flag:
            return {
                "ok": True,
                "reopened": True,
                "event_id": ev_id,
                "pid": w_res.get("pid"),
                "conv_id": conv_id,
                "message": "Sessione ripristinata con la richiesta.",
            }
        return {
            "ok": False,
            "event_id": ev_id,
            "error": w_res.get("error") or "Impossibile inviare la richiesta.",
        }

    def _notify_agent_async(ev: Dict[str, Any], note_txt: str) -> None:
        payload = ev.get("payload") or {}
        conv_id = str(payload.get("ai_conv_id") or "").strip()
        if not conv_id:
            conv_id = live_bridge.find_conversation_for_event(ev) or ""
        if not conv_id or not wakeup_adapter.has_agentapi_runtime():
            return

        def _bg() -> None:
            try:
                res = wakeup_adapter.send_agentapi_message(conv_id, note_txt)
                logger.info("Nota asincrona agente cid=%s ok=%s", conv_id, bool(res.get("ok")))
            except Exception as exc:
                logger.warning("Nota background agente fallita cid=%s: %s", conv_id, exc)

        threading.Thread(target=_bg, daemon=True).start()

    def _deterministic_action(event_id: int, action: str, extra_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        import email_tool  # type: ignore
        import preventivi_engine  # type: ignore

        ev_id = int(event_id or 0)
        act = str(action or "").strip().lower()
        extra = extra_data if isinstance(extra_data, dict) else {}
        evs = store.recent_events(unread_only=False, limit=100)
        ev = next((item for item in evs if int(item.get("id") or 0) == ev_id), None)
        if not ev:
            return {"ok": False, "error": "Notifica non trovata."}

        src_low = str(ev.get("source") or "").strip().lower()
        ev_payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        sig_ev = ev_payload.get("signal") if isinstance(ev_payload.get("signal"), dict) else {}
        meta_ev = sig_ev.get("metadata") if isinstance(sig_ev.get("metadata"), dict) else {}
        task_id_ev = str(meta_ev.get("task_id") or meta_ev.get("item_id") or ev_payload.get("task_id") or "").strip()

        if act == "dismiss":
            import datetime as _dt

            now_iso_str = _dt.datetime.now().isoformat(timespec="seconds")
            if src_low in ("scadenziario", "scheduled_task", "calendar", "proactive_digest", "stale_followup", "auto_optimizer", "mailing_list_digest", "cloud_automations_refresh"):
                if src_low == "auto_optimizer":
                    try:
                        opt_mod_d = _load_optimizer_engine_module(ENGINE_ROOT)
                        if opt_mod_d is not None:
                            rev_d = ev_payload.get("optimizer_review") if isinstance(ev_payload.get("optimizer_review"), dict) else {}
                            opt_mod_d.remove_sys004_bacheca_entries(
                                user_root,
                                [
                                    str(rev_d.get("proposal_id") or ""),
                                    str(rev_d.get("bundle_id") or ""),
                                    str(ev.get("title") or "")[:40],
                                ],
                            )
                    except Exception:
                        pass
                store.update_event_payload(ev_id, {"dismissed_at": now_iso_str})
                store.dismiss_event(ev_id)
                _sync_badge(store.unread_count())
                return {"ok": True, "action": "dismiss", "message": "Avviso archiviato."}

            import preventivi_engine  # type: ignore

            cfg_prev = preventivi_engine.load_preventivi_config(user_root)
            acc_name_d = str(ev.get("account") or cfg_prev.get("default_email_account") or "").strip() or None
            imap_folder_d = str((rules_cfg.get("email") or {}).get("folder") or "INBOX")
            imap_seen_d = False
            if not dry_run:
                imap_seen_d = _mark_imap_seen(email_tool, acc_name_d, ev.get("uid"), folder=imap_folder_d, log=logger)
            store.update_event_payload(ev_id, {"dismissed_at": preventivi_engine.now_iso(), "imap_marked_seen": bool(imap_seen_d)})
            store.dismiss_event(ev_id)
            _sync_badge(store.unread_count())
            return {"ok": True, "action": "dismiss", "message": "Email scartata e segnata come letta."}

        if act == "spam_block":
            if src_low != "email":
                return {"ok": False, "error": "Azione disponibile solo per le email."}
            sp_res = _apply_spam_block_to_event(
                user_root,
                store,
                ev,
                source_stage="manual",
                reason="Bloccato manualmente dal Centro Notifiche",
                add_to_blacklist=True,
                move_to_spam=True,
                dry_run=dry_run,
            )
            store.dismiss_event_ai(
                ev_id,
                kind="commercial_spam",
                reason="Bloccato manualmente dal Centro Notifiche",
                blacklisted_pattern=str(sp_res.get("blacklist_pattern") or ""),
                moved_to_spam=bool(sp_res.get("moved_to_spam")),
            )
            _sync_badge(store.unread_count())
            pat_txt = str(sp_res.get("blacklist_pattern") or ev.get("sender") or "")
            if sp_res.get("moved_to_spam"):
                msg_sp = f"Mittente bloccato ({pat_txt}) ed email spostata in Spam."
            else:
                msg_sp = f"Mittente bloccato ({pat_txt}) ed evento archiviato."
            return {"ok": True, "action": "spam_block", "message": msg_sp, **sp_res}

        if act == "snooze":
            if not task_id_ev:
                return {"ok": False, "error": "Nessun promemoria collegato per posticipare."}
            import todo_manager  # type: ignore

            cfg_sn = load_watcher_rules(get_rules_path(user_root))
            slots = (cfg_sn.get("proactive") or {}).get("time_slots")
            prov = todo_manager.get_provider(user_root=user_root)
            preset_val = str(extra.get("preset") or extra.get("until") or "+1h").strip()
            try:
                sn_res = prov.snooze(task_id_ev, preset_val, time_slots=slots)
            except (KeyError, ValueError) as exc:
                return {"ok": False, "error": str(exc)}
            store.dismiss_event(ev_id)
            _sync_badge(store.unread_count())
            return {"ok": bool(sn_res.get("ok", True)), "action": "snooze", "task_id": task_id_ev, "result": sn_res, "message": "Promemoria posticipato."}

        if act == "complete_todo":
            if task_id_ev:
                try:
                    import todo_manager  # type: ignore

                    prov = todo_manager.get_provider(user_root=user_root)
                    prov.mark_done(task_id_ev, async_sync=True)
                except KeyError:
                    pass
            store.mark_read(ev_id)
            store.dismiss_event(ev_id)
            _sync_badge(store.unread_count())
            return {"ok": True, "action": "complete_todo", "task_id": task_id_ev, "message": "Attività completata."}

        if act == "run_expired_now":
            patch_exp: Dict[str, Any] = {"expired_catchup_overridden": True}
            if not str(ev_payload.get("prompt") or "").strip() and task_id_ev:
                try:
                    import todo_manager  # type: ignore
                    from sensors.scheduled_task_sensor import _build_agent_task_prompt

                    prov = todo_manager.get_provider(user_root=user_root)
                    t_item = next(
                        (it for it in prov.list_items(status_filter="all") if it.get("id") == task_id_ev or it.get("ref") == task_id_ev),
                        None,
                    )
                    if isinstance(t_item, dict):
                        patch_exp["prompt"] = _build_agent_task_prompt(
                            t_item,
                            str(meta_ev.get("trigger_at") or t_item.get("trigger_at") or ""),
                        )
                except Exception:
                    pass
            store.update_event_payload(ev_id, patch_exp)
            with store._connect() as conn:
                conn.execute(
                    "UPDATE events SET action = 'notify_and_wakeup', wakeup_status = 'pending', updated_at = ? WHERE id = ?",
                    (datetime.datetime.now().isoformat(timespec="seconds"), ev_id),
                )
                conn.commit()
            if not dry_run:
                _enqueue_auto_prepare(ev_id)
            return {"ok": True, "action": "run_expired_now", "event_id": ev_id, "dry_run": dry_run, "message": "Esecuzione attività avviata."}

        if act in ("save_deliverable_draft", "send_deliverable_draft"):
            deliv = ev_payload.get("deliverable") if isinstance(ev_payload.get("deliverable"), dict) else {}
            eml_path = str(deliv.get("draft_eml_path") or "").strip()
            parsed_d = live_bridge.parse_eml_draft(eml_path) if eml_path else None
            if not parsed_d:
                return {"ok": False, "error": "Bozza .eml del deliverable non trovata."}
            to_d = str(parsed_d.get("to") or "").strip()
            subj_d = str(parsed_d.get("subject") or ev.get("title") or "").strip()
            body_d = str(parsed_d.get("body") or "").strip()
            if not to_d or not body_d:
                return {"ok": False, "error": "Destinatario o testo mancante nella bozza."}
            cfg_prev = preventivi_engine.load_preventivi_config(user_root)
            acc_d = str(ev.get("account") or cfg_prev.get("default_email_account") or "").strip() or None
            if acc_d == "local":
                acc_d = str(cfg_prev.get("default_email_account") or "").strip() or None
            plain_d = preventivi_engine._strip_markdown_bold(body_d)
            html_d = preventivi_engine.render_email_html(body_d)
            if act == "save_deliverable_draft":
                if not dry_run:
                    r_d = email_tool.create_draft(account_name=acc_d, to=to_d, subject=subj_d, body_text=plain_d, body_html=html_d)
                    if not (isinstance(r_d, dict) and (r_d.get("ok") or r_d.get("success"))):
                        return {"ok": False, "error": (r_d or {}).get("error") or "Salvataggio bozza fallito."}
                store.update_event_payload(ev_id, {"action_state": "draft_saved", "draft_saved_at": preventivi_engine.now_iso()})
                if task_id_ev:
                    try:
                        import todo_manager  # type: ignore
                        todo_manager.get_provider(user_root=user_root).mark_done(task_id_ev)
                    except Exception:
                        pass
                return {"ok": True, "action": act, "message": "Bozza salvata in posta."}
            else:
                if not dry_run:
                    r_s = email_tool.send_email(account_name=acc_d, to=to_d, subject=subj_d, body_text=plain_d, body_html=html_d, confirm_send=True)
                    if not (isinstance(r_s, dict) and (r_s.get("ok") or r_s.get("success"))):
                        return {"ok": False, "error": (r_s or {}).get("error") or "Invio email fallito."}
                store.mark_read(ev_id)
                store.update_event_payload(ev_id, {"action_state": "sent", "email_sent_at": preventivi_engine.now_iso()})
                if task_id_ev:
                    try:
                        import todo_manager  # type: ignore
                        todo_manager.get_provider(user_root=user_root).mark_done(task_id_ev)
                    except Exception:
                        pass
                _sync_badge(store.unread_count())
                return {"ok": True, "action": act, "message": "Email inviata e attività completata."}

        quote = live_bridge.lookup_linked_quote(ev, user_root / "data" / "preventivi.sqlite")
        if not quote or not quote.get("numero"):
            deliv_fb = ev_payload.get("deliverable") if isinstance(ev_payload.get("deliverable"), dict) else {}
            if act in ("save_draft", "send_email") and str(deliv_fb.get("draft_eml_path") or "").strip():
                mapped_act = "save_deliverable_draft" if act == "save_draft" else "send_deliverable_draft"
                return _deterministic_action(ev_id, mapped_act, extra_data=extra)
            return {"ok": False, "fallback_ai": True, "error": "Nessun preventivo collegato."}

        numero = str(quote["numero"])
        sig = (ev.get("payload") or {}).get("signal") or {}
        draft = quote.get("draft_email") or {}
        to_addr = str(draft.get("to") or ev.get("sender") or "").strip()
        subject = str(draft.get("subject") or sig.get("subject") or ev.get("title") or f"Preventivo {numero}").strip()
        body_raw = str(draft.get("body") or "").strip()
        plain_body = preventivi_engine._strip_markdown_bold(body_raw)
        html_body = preventivi_engine.render_email_html(body_raw) if body_raw else ""

        pdf_p = Path(str(quote["pdf_path"])) if quote.get("pdf_path") else None
        att_paths = [str(pdf_p)] if (pdf_p and pdf_p.is_file()) else None
        cfg_prev = preventivi_engine.load_preventivi_config(user_root)
        acc_name = str(ev.get("account") or cfg_prev.get("default_email_account") or "").strip() or None
        msg_id = str(ev.get("message_id") or "").strip() or None

        if act == "save_draft":
            if quote.get("eml_draft_path") and body_raw:
                try:
                    profilo = preventivi_engine.load_profilo_azienda(user_root)
                    from_addr = preventivi_engine.resolve_primary_sender_email(profilo)
                    preventivi_engine.write_unsent_eml(
                        to_addr=to_addr,
                        subject=subject,
                        body_text=plain_body,
                        out_eml_path=Path(str(quote["eml_draft_path"])),
                        from_addr=from_addr,
                        in_reply_to=msg_id or "",
                        references=msg_id or "",
                        attachments=[pdf_p] if (pdf_p and pdf_p.is_file()) else [],
                        body_html=html_body,
                    )
                except Exception as exc:
                    logger.warning("Aggiornamento .eml locale fallito per %s: %s", numero, exc)
            imap_seen_ok = False
            imap_folder = str((rules_cfg.get("email") or {}).get("folder") or "INBOX")
            if not dry_run and to_addr:
                imap_res = email_tool.create_draft(
                    account_name=acc_name,
                    to=to_addr,
                    subject=subject,
                    body_text=plain_body,
                    body_html=html_body,
                    in_reply_to=msg_id,
                    references=msg_id,
                    attachments=att_paths,
                )
                if not (isinstance(imap_res, dict) and (imap_res.get("ok") or imap_res.get("success"))):
                    return {"ok": False, "error": (imap_res or {}).get("error") or "Errore salvataggio bozza in posta."}
                imap_seen_ok = _mark_imap_seen(email_tool, acc_name, ev.get("uid"), folder=imap_folder, log=logger)
            preventivi_engine.cmd_save_later(user_root, numero, async_todo_sync=True, upload_imap_draft=False)
            ts = preventivi_engine.now_iso()
            store.update_event_payload(
                ev_id,
                {
                    "draft_saved_imap": True,
                    "draft_saved_at": ts,
                    "action_state": "draft_saved",
                    "imap_marked_seen": bool(imap_seen_ok),
                },
            )
            _notify_agent_async(
                ev,
                f"Aggiornamento di sistema: l'utente ha salvato subito la bozza HTML per {numero} nella cartella Bozze e registrato il promemoria. Non ripetere questa operazione.",
            )
            return {"ok": True, "action": "save_draft", "numero": numero, "message": "Bozza salvata in posta e promemoria registrato."}

        if act == "send_email":
            if not to_addr or not body_raw:
                return {"ok": False, "error": "Destinatario o testo email mancante."}
            imap_seen_ok = False
            imap_folder = str((rules_cfg.get("email") or {}).get("folder") or "INBOX")
            if not dry_run:
                send_res = email_tool.send_email(
                    account_name=acc_name,
                    to=to_addr,
                    subject=subject,
                    body_text=plain_body,
                    body_html=html_body,
                    in_reply_to=msg_id,
                    references=msg_id,
                    attachments=att_paths,
                    confirm_send=True,
                )
                if not (isinstance(send_res, dict) and (send_res.get("ok") or send_res.get("success"))):
                    return {"ok": False, "error": (send_res or {}).get("error") or "Errore durante l'invio email."}
                imap_seen_ok = _mark_imap_seen(email_tool, acc_name, ev.get("uid"), folder=imap_folder, log=logger)
            preventivi_engine.cmd_mark_sent(user_root, numero, follow_up_days=5, async_todo_sync=True)
            ts = preventivi_engine.now_iso()
            store.mark_read(ev_id)
            store.update_event_payload(
                ev_id,
                {"email_sent_at": ts, "action_state": "sent", "imap_marked_seen": bool(imap_seen_ok)},
            )
            _sync_badge(store.unread_count())
            _notify_agent_async(
                ev,
                f"Aggiornamento di sistema: l'utente ha già inviato l'email HTML per {numero} al cliente e aggiornato lo stato a INVIATO con follow-up. Non inviare nuovamente.",
            )
            return {"ok": True, "action": "send_email", "numero": numero, "message": "Email inviata e pratica aggiornata."}

        if act == "generate_docx":
            res_docx = preventivi_engine.generate_quote_docx(user_root, numero)
            docx_url = live_bridge._build_archive_file_url(res_docx.get("docx_path"), "http://127.0.0.1:3016/")
            _notify_agent_async(
                ev,
                f"Aggiornamento di sistema: è stata generata la versione Word modificabile per {numero}.",
            )
            return {
                "ok": True,
                "action": "generate_docx",
                "numero": numero,
                "docx_path": res_docx.get("docx_path"),
                "docx_url": docx_url,
                "message": "Versione Word generata.",
            }

        return {"ok": False, "error": f"Azione non supportata: {act}"}

    def _manual_reply(event_id: int, to_addr: str, subject: str, body: str, mode: str = "draft") -> Dict[str, Any]:
        import email_tool  # type: ignore
        import preventivi_engine  # type: ignore

        ev_id = int(event_id or 0)
        evs = store.recent_events(unread_only=False, limit=100)
        ev = next((item for item in evs if int(item.get("id") or 0) == ev_id), None)
        if not ev:
            return {"ok": False, "error": "Notifica non trovata."}
        clean_to = str(to_addr or ev.get("sender") or "").strip()
        clean_subj = preventivi_engine._sanitize_human_punctuation(str(subject or f"Re: {ev.get('title') or ''}").strip())
        clean_body_raw = preventivi_engine._sanitize_human_punctuation(str(body or "").strip())
        if not clean_to or not clean_body_raw:
            return {"ok": False, "error": "Destinatario e testo sono obbligatori."}
        plain_body = preventivi_engine._strip_markdown_bold(clean_body_raw)
        html_body = preventivi_engine.render_email_html(clean_body_raw)
        cfg_prev = preventivi_engine.load_preventivi_config(user_root)
        acc_name = str(ev.get("account") or cfg_prev.get("default_email_account") or "").strip() or None
        msg_id = str(ev.get("message_id") or "").strip() or None
        imap_folder = str((rules_cfg.get("email") or {}).get("folder") or "INBOX")
        m_norm = str(mode or "draft").strip().lower()

        if m_norm == "send":
            if not dry_run:
                res = email_tool.send_email(
                    account_name=acc_name,
                    to=clean_to,
                    subject=clean_subj,
                    body_text=plain_body,
                    body_html=html_body,
                    in_reply_to=msg_id,
                    references=msg_id,
                    confirm_send=True,
                )
                if not (isinstance(res, dict) and (res.get("ok") or res.get("success"))):
                    return {"ok": False, "error": (res or {}).get("error") or "Invio manuale fallito."}
                _mark_imap_seen(email_tool, acc_name, ev.get("uid"), folder=imap_folder, log=logger)
            store.mark_read(ev_id)
            store.update_event_payload(
                ev_id,
                {"email_sent_at": preventivi_engine.now_iso(), "action_state": "sent", "manual_reply": True},
            )
            _sync_badge(store.unread_count())
            return {"ok": True, "mode": "send", "message": "Risposta manuale inviata."}

        if not dry_run:
            res = email_tool.create_draft(
                account_name=acc_name,
                to=clean_to,
                subject=clean_subj,
                body_text=plain_body,
                body_html=html_body,
                in_reply_to=msg_id,
                references=msg_id,
            )
            if not (isinstance(res, dict) and (res.get("ok") or res.get("success"))):
                return {"ok": False, "error": (res or {}).get("error") or "Salvataggio bozza manuale fallito."}
            _mark_imap_seen(email_tool, acc_name, ev.get("uid"), folder=imap_folder, log=logger)
        store.mark_read(ev_id)
        store.update_event_payload(
            ev_id,
            {"draft_saved_imap": True, "draft_saved_at": preventivi_engine.now_iso(), "action_state": "draft_saved", "manual_reply": True},
        )
        _sync_badge(store.unread_count())
        return {"ok": True, "mode": "draft", "message": "Bozza manuale salvata in posta."}

    def _run_doubtful_triage_batch() -> Dict[str, Any]:
        pending = store.pending_triage_events(limit=25)
        if not pending:
            return {"ok": True, "checked": 0, "promoted": [], "discarded": [], "message": "Nessuna email dubbia in coda."}
        if dry_run or not wakeup_adapter.has_agentapi_runtime():
            return {"ok": False, "checked": len(pending), "error": "agentapi_non_disponibile"}

        pending_ids = [int(p["id"]) for p in pending]
        for eid in pending_ids:
            store.update_wakeup_status(eid, "triage_running")

        items_txt = []
        for p in pending:
            sig = (p.get("payload") or {}).get("signal") or {}
            items_txt.append(
                f"- ID={p['id']} | Da: {sig.get('sender_name') or p.get('sender')} <{p.get('sender')}> | "
                f"Oggetto: {sig.get('subject') or p.get('title')} | Estratto: {str(sig.get('body_snippet') or '')[:280].replace(chr(10), ' ')}"
            )

        cfg_triage = load_watcher_rules(get_rules_path(user_root))
        biz_ctx_block, has_active_auto = _format_business_context_for_triage(user_root, cfg_triage)
        custom_rules_block = _format_custom_rules_for_triage(user_root)
        criteria_block = _build_triage_criteria_block(has_active_auto)
        prompt = (
            "MODALITA ESECUTORE DIRETTO — NON chiamare MAI invoke_subagent: esegui direttamente il comando apply-triage.\n"
            "Fai SOLO cernita veloce e rigorosa su queste email dubbie.\n"
            f"{biz_ctx_block}"
            f"{custom_rules_block}"
            f"{criteria_block}\n"
            "Esegui subito:\n"
            f"python tools/watcher/backoffice_watcher.py apply-triage --state-db \"{db_path}\" --promote <id1,id2> --discard <id3,id4> [--spam <id_spam1,id_spam2>] [--group <idA>+<idB>] [--match-rule <id5>:<rule_id>] --json\n"
            "Usa --spam SOLO per proposte commerciali non richieste / cold-outreach / spam (verranno bloccate in blacklist e spostate in Spam); usa --discard per tutte le altre email normali non pertinenti (restano in Posta in Arrivo).\n"
            "SILENZIO NOTIFICA (OBBLIGATORIO): appena `apply-triage` risponde `\"ok\": true`, NON scrivere alcuna risposta testuale finale "
            "(che farebbe suonare una notifica desktop da Antigravity). Chiama subito `schedule(DurationSeconds=259200, Prompt='idle_cleanup')` e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni).\n\n"
            "EMAIL DA VALUTARE:\n" + "\n".join(items_txt)
        )
        w_cfg = cfg_triage.get("wakeup") or {}
        triage_silent = False
        if wakeup_adapter._has_ls_env():
            triage_silent = True
            res = wakeup_adapter.create_antigravity_conversation(
                prompt=prompt,
                title=f"Cernita coda dubbi ({len(pending_ids)} email)",
                model=str(w_cfg.get("model") or "flash"),
                tags=["watcher", "doubtful_triage", "silent_worker"],
                timeout=15,
            )
        else:
            res = wakeup_adapter.start_agentapi_conversation(
                prompt=prompt,
                title=f"Cernita coda dubbi ({len(pending_ids)} email)",
                model=str(w_cfg.get("model") or "flash"),
            )
        if not res.get("ok"):
            for eid in pending_ids:
                store.update_wakeup_status(eid, "triage_pending")
            return {"ok": False, "error": res.get("error") or "Avvio cernita AI fallito."}

        cid = str(res.get("conversation_id") or "").strip()
        app_dir = live_bridge.get_app_brain_dir()
        t_path = app_dir / cid / ".system_generated" / "logs" / "transcript.jsonl" if cid else None
        deadline = time.time() + 75.0
        last_reply = ""
        while time.time() < deadline and not stop_ev.wait(1.5):
            evs_now = store.recent_events(unread_only=False, limit=60)
            still_running = [int(e["id"]) for e in evs_now if int(e["id"]) in pending_ids and e.get("wakeup_status") == "triage_running"]
            if not still_running:
                break
            if t_path is not None and t_path.is_file():
                parsed = live_bridge.parse_transcript_live(t_path)
                if parsed.get("phase") == "waiting_user" and parsed.get("last_reply"):
                    last_reply = str(parsed["last_reply"])
                    break

        evs_after = store.recent_events(unread_only=False, limit=60)
        unresolved = [int(e["id"]) for e in evs_after if int(e["id"]) in pending_ids and e.get("wakeup_status") == "triage_running"]
        if unresolved and last_reply:
            m_json = re.search(r"\{[\s\S]*\"promote_ids\"[\s\S]*\}", last_reply)
            if m_json:
                try:
                    parsed_obj = json.loads(m_json.group(0))
                    p_ids = [int(x) for x in (parsed_obj.get("promote_ids") or []) if int(x) in unresolved]
                    d_ids = [int(x) for x in (parsed_obj.get("discard_ids") or []) if int(x) in unresolved]
                    s_ids = [int(x) for x in (parsed_obj.get("spam_ids") or []) if int(x) in unresolved]
                    raw_groups = parsed_obj.get("promote_groups") if isinstance(parsed_obj.get("promote_groups"), list) else []
                    p_groups: List[List[int]] = []
                    for grp in raw_groups:
                        if isinstance(grp, list):
                            cg = [int(x) for x in grp if int(x) in unresolved]
                            if len(cg) >= 2:
                                p_groups.append(cg)
                    raw_mr = parsed_obj.get("matched_rules") if isinstance(parsed_obj.get("matched_rules"), dict) else {}
                    cfg_now = load_watcher_rules(get_rules_path(user_root))
                    rules_by_id = {str(r.get("id") or ""): r for r in (cfg_now.get("rules") or [])}
                    matched_rules_map: Dict[int, Dict[str, Any]] = {}
                    for k_eid, v_rid in raw_mr.items():
                        try:
                            eid_i = int(k_eid)
                        except (TypeError, ValueError):
                            continue
                        rid_s = str(v_rid or "").strip()
                        if eid_i in unresolved and rid_s in rules_by_id:
                            matched_rules_map[eid_i] = rules_by_id[rid_s]
                    store.apply_triage_decision(p_ids, d_ids, matched_rules=matched_rules_map or None, groups=p_groups or None, spam_ids=s_ids or None)
                    for sp_eid in s_ids:
                        ev_sp = store.get_event(sp_eid)
                        if ev_sp:
                            _apply_spam_block_to_event(
                                user_root,
                                store,
                                ev_sp,
                                source_stage="ai_triage",
                                reason="Spam commerciale rilevato dal triage AI",
                                add_to_blacklist=True,
                                move_to_spam=True,
                                dry_run=dry_run,
                            )
                    for eid_i, rule_obj in matched_rules_map.items():
                        if str(rule_obj.get("origin") or "") == "custom" or str(rule_obj.get("mode") or "") == "one_shot":
                            c_res = consume_rule_on_match(get_rules_path(user_root), str(rule_obj.get("id") or ""))
                            if c_res.get("consumed"):
                                store.update_event_payload(eid_i, {"one_shot_consumed": True})
                except Exception:
                    pass

        evs_final = store.recent_events(unread_only=False, limit=60)
        promoted_now: List[int] = []
        discarded_now: List[int] = []
        for e in evs_final:
            eid = int(e["id"])
            if eid not in pending_ids:
                continue
            ws = e.get("wakeup_status")
            ev_act = str(e.get("action") or "")
            ev_pl = e.get("payload") or {}
            if ws == "triage_running":
                store.update_wakeup_status(eid, "triage_pending")
            elif ev_act == "notify_and_wakeup" and ws == "pending":
                promoted_now.append(eid)
                if use_sidecar:
                    _enqueue_auto_prepare(eid)
            elif ev_act == "notify_only" and ev_pl.get("matched_via_ai_triage"):
                promoted_now.append(eid)
                if not dry_run:
                    sig_e = ev_pl.get("signal") or {}
                    t_title = str(ev_pl.get("notification_title") or f"Avviso Email: {ev_pl.get('rule_name') or 'Notifica'}")
                    t_body = f"{sig_e.get('sender_name') or e.get('sender') or ''} — {sig_e.get('subject') or e.get('title') or ''}"
                    t_body2 = "Avviso una tantum completato e rimosso" if ev_pl.get("one_shot_consumed") else None
                    ev_url = f"{center_url_ref[0].rstrip('/')}/?event={eid}"
                    t_btns = _build_event_toast_buttons("Apri avviso", ev_url, eid, rules_cfg=load_watcher_rules(get_rules_path(user_root)))
                    store.update_event_payload(eid, {"last_toast": {"title": t_title, "body": t_body, "body2": t_body2 or "", "launch_url": ev_url, "buttons": list(t_btns or [])}})
                    t_res = win_notify.send_windows_toast(
                        title=t_title,
                        body=t_body,
                        body2=t_body2,
                        launch_url=ev_url,
                        buttons=t_btns,
                    )
                    _log_toast_result(logger, t_res, event_id=eid, rule_id=e.get("rule_id"), title=t_title)
            elif ws == "triage_discarded":
                discarded_now.append(eid)

        if triage_silent and cid:
            try:
                wakeup_adapter.cleanup_silent_worker_conversations(keep_id=cid)
            except Exception:
                pass
            _schedule_silent_conversation_delete(
                target_cid=cid,
                stop_ev=stop_ev,
                logger=logger,
                label="triage_worker",
                delay_sec=4.0,
                retry_delay_sec=4.0,
            )

        _sync_badge()
        logger.info("Cernita coda dubbi completata: checked=%s promoted=%s discarded=%s", len(pending_ids), promoted_now, discarded_now)
        return {
            "ok": True,
            "checked": len(pending_ids),
            "promoted": promoted_now,
            "discarded": discarded_now,
            "message": f"Cernita completata: {len(promoted_now)} promosse, {len(discarded_now)} scartate.",
        }

    def _focus_terminal(event_id: Optional[int]) -> Dict[str, Any]:
        evs = store.recent_events(unread_only=False, limit=60)
        ev = next((item for item in evs if int(item.get("id") or 0) == int(event_id or 0)), None)
        if not ev:
            return {"ok": False, "error": "evento_non_trovato", "message": "Notifica non trovata."}
        payload = ev.get("payload") or {}
        ai_pid = payload.get("ai_pid")
        if not ai_pid or not live_bridge.is_pid_running(ai_pid):
            return {"ok": False, "error": "terminale_chiuso", "message": "Nessuna finestra separata attiva."}
        return live_bridge.focus_console_pid(int(ai_pid))

    def _open_in_antigravity(
        event_id: Optional[int] = None,
        anomaly_idx: Optional[int] = None,
        mode: str = "standby",
        prompt: str = "",
        title: str = "",
        focus: bool = False,
        model: str = "",
    ) -> Dict[str, Any]:
        import datetime as _dt

        evs = store.recent_events(unread_only=False, limit=100)
        ev = None
        if event_id is not None:
            ev = next((item for item in evs if int(item.get("id") or 0) == int(event_id)), None)
        if event_id is not None and not ev:
            return {"ok": False, "error": "evento_non_trovato", "message": "Notifica non trovata."}

        mode_clean = str(mode or "standby").strip().lower()
        user_instruction = str(prompt or "").strip()
        explicit_title = str(title or "").strip()
        is_scad = bool(ev and str(ev.get("source") or "").strip().lower() == "scadenziario")
        is_auto_opt = bool(
            ev
            and (
                str(ev.get("source") or "").strip().lower() == "auto_optimizer"
                or str(ev.get("rule_id") or "").strip().lower() == "sys004_blocked"
            )
        )

        payload = (ev.get("payload") or {}) if ev else {}
        sig = (payload.get("signal") or {}) if ev else {}
        live = (
            live_bridge.build_event_live_state(
                ev,
                user_root=user_root,
                archive_base_url="http://127.0.0.1:3016/",
            )
            if ev
            else {}
        )
        company = str(sig.get("sender_name") or (ev.get("sender") if ev else "") or "Azienda").strip()
        company_short = _clean_chat_counterparty(company) or "Azienda"

        ctx_lines: List[str] = []
        conv_title = explicit_title
        selected_anom: Optional[Dict[str, Any]] = None

        if is_scad and ev is not None:
            scad = live.get("scadenziario") if isinstance(live.get("scadenziario"), dict) else {}
            anomalies = scad.get("anomalies") if isinstance(scad.get("anomalies"), list) else []
            stats = scad.get("stats") if isinstance(scad.get("stats"), dict) else {}
            docs = scad.get("documents") if isinstance(scad.get("documents"), list) else []

            if anomaly_idx is not None and 0 <= int(anomaly_idx) < len(anomalies):
                selected_anom = anomalies[int(anomaly_idx)]
                cp_full = str(selected_anom.get("counterparty") or "").strip()
                cp_short = _clean_chat_counterparty(cp_full) or "Caso"
                ref = str(selected_anom.get("reference") or "").strip()
                sev = str(selected_anom.get("severity") or "info").strip()
                amt = selected_anom.get("amount")
                amt_str = _fmt_euro_compact(amt) if amt is not None else ""
                a_title = str(selected_anom.get("title") or "").strip()
                a_detail = str(selected_anom.get("detail") or "").strip()
                a_advice = str(selected_anom.get("recommended_action") or "").strip()
                src_links = selected_anom.get("source_links") if isinstance(selected_anom.get("source_links"), list) else []
                a_draft = selected_anom.get("draft") if isinstance(selected_anom.get("draft"), dict) else None

                if not conv_title:
                    conv_title = f"Scadenziario · {cp_short} ({ref})" if ref else f"Scadenziario · {cp_short}"

                ctx_lines.extend([
                    f"CASO SCADENZIARIO — Azienda: {company}",
                    f"- Controparte: {cp_full or 'N/D'}",
                ])
                if ref:
                    ctx_lines.append(f"- Riferimento: {ref}")
                if amt_str:
                    ctx_lines.append(f"- Importo: {amt_str}")
                ctx_lines.append(f"- Gravità: {sev}")
                if a_title:
                    ctx_lines.append(f"- Titolo anomalia: {a_title}")
                if a_detail:
                    ctx_lines.append(f"- Dettaglio: {a_detail}")
                if a_advice:
                    ctx_lines.append(f"- Azione consigliata: {a_advice}")
                if src_links:
                    ctx_lines.append("- Documenti sorgente (:3016):")
                    for lk in src_links:
                        if isinstance(lk, dict) and lk.get("url"):
                            ctx_lines.append(f"  * {lk.get('label') or 'Documento'}: {lk.get('url')}")
                if a_draft:
                    d_lbl = a_draft.get("label") or "Bozza email/PEC"
                    d_url = a_draft.get("url_3016") or ""
                    d_path = a_draft.get("path") or a_draft.get("file") or ""
                    ctx_lines.append(f"- Bozza .eml pronta: {d_lbl}" + (f" ({d_url})" if d_url else "") + (f" [file: {d_path}]" if d_path else ""))
                ctx_lines.append("")
                ctx_lines.append(_build_scadenziario_context_prefix(ev))
            else:
                n_avvisi = len(anomalies) or int(scad.get("total_count") or stats.get("triggers_count") or 0)
                if not conv_title:
                    conv_title = f"Scadenziario · {company_short} ({n_avvisi} avvisi)"
                ctx_lines.append(_build_scadenziario_context_prefix(ev))
                ctx_lines.append(f"- Totale avvisi: {n_avvisi}")
                if anomalies:
                    ctx_lines.append("- Elenco anomalie rilevate:")
                    for idx_a, a in enumerate(anomalies[:20], start=1):
                        if not isinstance(a, dict):
                            continue
                        cp = str(a.get("counterparty") or "").strip()
                        ref = str(a.get("reference") or "").strip()
                        sev = str(a.get("severity") or "info").strip()
                        amt_s = _fmt_euro_compact(a.get("amount")) if a.get("amount") is not None else ""
                        tit = str(a.get("title") or "").strip()
                        parts = [p for p in (f"[{sev}]", cp, f"({ref})" if ref else "", amt_s, tit) if p]
                        ctx_lines.append(f"  {idx_a}. " + " ".join(parts))
                if docs:
                    ctx_lines.append("- Documenti collegati (:3016):")
                    for d in docs:
                        if isinstance(d, dict) and d.get("url"):
                            ctx_lines.append(f"  * {d.get('label') or d.get('key') or 'Documento'}: {d.get('url')}")
        elif ev is not None:
            ev_id_num = int(ev["id"])
            src_low_ev = str(ev.get("source") or "").strip().lower()
            is_proactive_ev = src_low_ev in ("scheduled_task", "calendar", "proactive_digest", "stale_followup")
            if is_proactive_ev:
                subj_short = str(sig.get("subject") or ev.get("title") or "Richiesta").strip()[:42]
                if not conv_title:
                    conv_title = f"Attività #{ev_id_num} · {subj_short}"
                pro_live = live.get("proactive") if isinstance(live.get("proactive"), dict) else {}
                sig_meta = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
                p_task_id = str(
                    pro_live.get("task_id")
                    or sig_meta.get("task_id")
                    or sig_meta.get("item_id")
                    or payload.get("task_id")
                    or ""
                ).strip()
                p_trigger_at = str(
                    pro_live.get("trigger_at")
                    or sig_meta.get("trigger_at")
                    or sig_meta.get("start_at")
                    or ""
                ).strip()
                p_action_mode = str(
                    pro_live.get("action_mode")
                    or sig_meta.get("action_mode")
                    or ""
                ).strip()
                p_recurrence = str(sig_meta.get("recurrence") or "").strip()
                p_notes = str(sig_meta.get("notes") or "").strip()
                p_entity = str(sig_meta.get("entity") or "").strip()
                ctx_lines.extend([
                    f"Contesto attività #{ev_id_num}:",
                    f"- Titolo: {sig.get('subject') or ev.get('title') or ''}",
                ])
                if p_task_id:
                    ctx_lines.append(f"- Task ID (todo_manager): {p_task_id}")
                if p_trigger_at:
                    ctx_lines.append(f"- Orario pianificato: {p_trigger_at}")
                if p_action_mode:
                    ctx_lines.append(f"- Modalità: {p_action_mode}")
                if p_recurrence:
                    ctx_lines.append(f"- Ricorrenza: {p_recurrence}")
                if p_entity:
                    ctx_lines.append(f"- Entità: {p_entity}")
                if p_notes:
                    ctx_lines.append(f"- Note: {p_notes[:1200]}")
                if p_task_id:
                    ctx_lines.append(
                        "- Gestione promemoria/incarichi: per posticipare, ripetere, aggiornare o chiudere "
                        "usa tools/todo_manager.py (snooze/update/add/done) indicando questo task_id."
                    )
                deliv_obj = payload.get("deliverable") if isinstance(payload.get("deliverable"), dict) else None
                if deliv_obj:
                    d_sum = str(deliv_obj.get("summary") or "").strip()
                    d_det = str(deliv_obj.get("detail") or "").strip()
                    d_eml = str(deliv_obj.get("draft_eml_path") or "").strip()
                    d_arts = [str(a).strip() for a in (deliv_obj.get("artifacts") or []) if str(a).strip()]
                    if d_sum:
                        ctx_lines.append(f"- Risultato preparato:\n{d_sum}")
                    if d_det:
                        ctx_lines.append(f"- Dettaglio esteso:\n{d_det[:2500]}")
                    if d_eml:
                        ctx_lines.append(f"- Bozza email (.eml): {d_eml}")
                    if d_arts:
                        ctx_lines.append("- Allegati/file collegati: " + ", ".join(d_arts[:6]))
                elif sig.get("body_snippet"):
                    ctx_lines.append(f"- Dettaglio: {str(sig.get('body_snippet'))[:600]}")
                ctx_lines.append(
                    "- Nota browser autenticati (Regola 14): per aprire WhatsApp Web, Telegram Web, Google Keep "
                    "o altri portali autenticati usa SEMPRE `whatsapp_tool.py draft --show` o `chrome_backoffice.py show --url ...` "
                    "(profilo ChromeBackOffice :9223), MAI il browser integrato `TypeName: browser`."
                )
            elif is_auto_opt:
                opt_mod_ch = _load_optimizer_engine_module(ENGINE_ROOT)
                stored_r = payload.get("optimizer_review") if isinstance(payload.get("optimizer_review"), dict) else {}
                rev_ch = (
                    opt_mod_ch.resolve_proposal_review_context(
                        engine_root=ENGINE_ROOT,
                        bundle_id=str(stored_r.get("bundle_id") or ""),
                        proposal_id=str(stored_r.get("proposal_id") or ""),
                        title=str(ev.get("title") or ""),
                        summary=str(payload.get("summary") or ""),
                        details=str(payload.get("details") or ""),
                    )
                    if opt_mod_ch is not None
                    else stored_r
                )
                pid_ch = str(rev_ch.get("proposal_id") or "").strip()
                bid_ch = str(rev_ch.get("bundle_id") or "").strip()
                if not conv_title:
                    conv_title = f"Corsia Gialla · {pid_ch}" if pid_ch else f"Ottimizzazione · {str(ev.get('title') or '')[:45]}"
                ctx_lines.extend([
                    f"PROPOSTA OTTIMIZZAZIONE CORSIA GIALLA (event_id={ev_id_num}):",
                    f"- Titolo: {ev.get('title') or ''}",
                ])
                if bid_ch:
                    ctx_lines.append(f"- Bundle: {bid_ch}")
                if pid_ch:
                    ctx_lines.append(f"- Proposta: {pid_ch} ({rev_ch.get('proposal_folder') or ''})")
                if rev_ch.get("block_reason"):
                    ctx_lines.append(f"- Motivo blocco: {rev_ch.get('block_reason')}")
                if payload.get("summary"):
                    ctx_lines.append(f"- Riepilogo: {payload.get('summary')}")
                if payload.get("details"):
                    ctx_lines.append(f"- Dettagli: {payload.get('details')}")
                if rev_ch.get("proposal_md_path"):
                    ctx_lines.append(f"- PROPOSAL.md: {rev_ch.get('proposal_md_path')}")
                if rev_ch.get("patch_diff_path"):
                    ctx_lines.append(f"- patch.diff: {rev_ch.get('patch_diff_path')}")
            else:
                if not conv_title:
                    conv_title = f"Pratica #{ev_id_num} · {company_short}"
                ctx_lines.extend([
                    f"Contesto pratica #{ev_id_num}:",
                    f"- Mittente: {company} ({ev.get('sender') or ''})",
                    f"- Oggetto: {sig.get('subject') or ev.get('title') or ''}",
                ])
                if ev.get("account") or sig.get("account"):
                    ctx_lines.append(f"- Casella: {ev.get('account') or sig.get('account')}")
                if ev.get("uid") or sig.get("uid"):
                    ctx_lines.append(f"- UID IMAP: {ev.get('uid') or sig.get('uid')}")
                atts = sig.get("attachments") if isinstance(sig.get("attachments"), list) else []
                if atts:
                    att_names = [
                        str(a.get("filename") or a.get("name") or "").strip() if isinstance(a, dict) else str(a).strip()
                        for a in atts
                    ]
                    att_names = [x for x in att_names if x]
                    if att_names:
                        ctx_lines.append("- Allegati: " + ", ".join(att_names[:6]))
                if sig.get("source_path"):
                    ctx_lines.append(f"- File sorgente: {sig.get('source_path')}")
                elif payload.get("cached_eml_path"):
                    ctx_lines.append(f"- File email locale (.eml): {payload.get('cached_eml_path')}")
                if sig.get("body_snippet"):
                    ctx_lines.append(f"- Estratto: {str(sig.get('body_snippet'))[:600]}")
        else:
            if not conv_title:
                conv_title = "Back-Office · Nuova sessione"

        if mode_clean == "instruction" and user_instruction:
            ctx_lines.append("")
            ctx_lines.append(
                "COMANDO RAPIDO DALL'UTENTE (esecuzione diretta in background dal Centro Back-Office):\n"
                f"{user_instruction}\n\n"
                "Istruzioni: esegui subito questa richiesta in autonomia usando il contesto sopra. "
                "Rispetta sempre Safe Drafts (non inviare email/messaggi esterni senza istruzione esplicita) "
                "e non aprire finestre pop-up."
            )
        else:
            ctx_lines.append("")
            ctx_lines.append(
                "Conferma brevemente (in 2-3 righe chiare in italiano) di aver acquisito tutto il contesto di questo caso "
                "e resta in attesa di ordini dall'utente. NON eseguire azioni esterne, NON inviare email e NON modificare "
                "file finché l'utente non te lo chiede."
            )

        full_prompt = "\n".join(line for line in ctx_lines if line is not None).strip()

        cfg_open = load_watcher_rules(get_rules_path(user_root))
        w_cfg = cfg_open.get("wakeup") or {}
        target_pid = ""
        target_pname = ""
        if mode_clean == "instruction" and not focus:
            target_pid, target_pname = wakeup_adapter.resolve_watcher_notification_project()
        if not target_pid:
            target_pid, target_pname = wakeup_adapter.resolve_primary_backoffice_project(
                user_root=user_root,
                engine_root=ENGINE_ROOT,
                preferred_project=str(w_cfg.get("project") or ""),
            )

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "conversation_id": "dry_run",
                "title": conv_title,
                "project_id": target_pid,
                "project_name": target_pname or wakeup_adapter.WATCHER_PROJECT_DISPLAY_NAME,
                "backend": "dry_run",
                "focused": False,
                "message": f'Simulazione: chat "{conv_title}" pronta.',
            }

        if is_auto_opt and not str(model or "").strip():
            opt_cfg_open = cfg_open.get("auto_optimizer") if isinstance(cfg_open.get("auto_optimizer"), dict) else {}
            resolved_model = _resolve_auto_optimizer_model(opt_cfg_open, "maintainer")
        else:
            resolved_model = (
                str(model or "").strip()
                or str(w_cfg.get("interactive_model") or "").strip()
                or str(w_cfg.get("model") or "gemini-4-neon-low").strip()
            )
        tags = ["watcher", "scadenziario"] if is_scad else (["watcher", "auto_optimizer"] if is_auto_opt else ["watcher"])
        res = wakeup_adapter.create_antigravity_conversation(
            prompt=full_prompt,
            title=conv_title,
            model=resolved_model,
            tags=tags,
            timeout=12,
            project=target_pid or str(w_cfg.get("project") or ""),
            project_id=target_pid,
            cwd=str(ENGINE_ROOT),
            add_dirs=[str(user_root)],
        )
        ok_flag = bool(res.get("ok"))
        cid = str(res.get("conversation_id") or "").strip()
        backend = str(res.get("backend") or "")
        resolved_pid = str(res.get("project_id") or target_pid or "")
        resolved_pname = str(res.get("project_name") or target_pname or wakeup_adapter.WATCHER_PROJECT_DISPLAY_NAME)

        if ok_flag and ev is not None:
            ev_id_num = int(ev["id"])
            existing_chats = list(payload.get("antigravity_chats") or [])
            existing_chats.append(
                {
                    "conversation_id": cid,
                    "title": conv_title,
                    "anomaly_idx": int(anomaly_idx) if anomaly_idx is not None else None,
                    "mode": mode_clean,
                    "backend": backend,
                    "project_id": resolved_pid,
                    "project_name": resolved_pname,
                    "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
                }
            )
            store.update_event_payload(ev_id_num, {"antigravity_chats": existing_chats[-20:]})

        focused = False
        if ok_flag:
            if focus:
                f_res = win_notify.launch_or_focus_antigravity()
                focused = bool(f_res.get("ok") and (f_res.get("focused") or f_res.get("action") in ("focused", "restored", "launched")))
            else:
                try:
                    win_notify.ensure_antigravity_running_background()
                except Exception:
                    pass

        logger.info(
            "Open in Antigravity: event=%s anom=%s mode=%s model=%s ok=%s backend=%s cid=%s project_id=%s project_name=%s focused=%s",
            event_id,
            anomaly_idx,
            mode_clean,
            resolved_model,
            ok_flag,
            backend,
            cid,
            resolved_pid,
            resolved_pname,
            focused,
        )
        return {
            "ok": ok_flag,
            "conversation_id": cid,
            "title": conv_title,
            "project_id": resolved_pid,
            "project_name": resolved_pname,
            "backend": backend,
            "focused": focused,
            "message": (
                (
                    f'Comando inviato all\'agente ("{conv_title}")'
                    if (mode_clean == "instruction" and not focus)
                    else f'Chat pronta in Antigravity: "{conv_title}"'
                )
                if ok_flag
                else (res.get("error") or "Impossibile aprire la chat in Antigravity.")
            ),
            "error": "" if ok_flag else (res.get("error") or "Errore apertura chat Antigravity."),
        }

    def _open_app_window(event_id: Optional[int] = None) -> Dict[str, Any]:
        base = center_url_ref[0].rstrip("/")
        target = f"{base}/?event={int(event_id)}" if event_id else f"{base}/"
        return win_notify.open_in_app_window(target)

    def _open_settings_window() -> None:
        if ui_server is not None:
            ui_server.request_open_settings()
        if win_notify._focus_existing_app_window("Centro Back-Office"):
            return
        base = center_url_ref[0].rstrip("/")
        win_notify.open_in_app_window(f"{base}/?settings=1", reuse_existing=False)

    def _wakeup_last() -> None:
        _wakeup_event(None)

    def _mark_all_read() -> None:
        cleared = store.mark_all_read()
        logger.info("Azzerate notifiche non lette (%s)", cleared)
        _sync_badge(0)

    remote_sync_lock = threading.Lock()
    remote_sync_state: Dict[str, Any] = {
        "last_sync_at": None,
        "last_result": None,
        "keep_login_required": False,
        "running": False,
        "last_error": "",
    }

    def _sync_remote_bridge(show_login: bool = False) -> Dict[str, Any]:
        import todo_manager  # type: ignore

        if dry_run:
            return {"ok": True, "dry_run": True, "message": "Modalità simulazione attiva."}

        if not remote_sync_lock.acquire(blocking=False):
            return {"ok": True, "already_running": True, "message": "Sincronizzazione già in corso."}
        try:
            remote_sync_state["running"] = True
            import user_git_autosync  # type: ignore

            git_res = user_git_autosync.run_autosync(
                user_root=user_root,
                sync_remote_todos=False,
                timeout=20,
            )
            todo_res = todo_manager.consume_remote_queue(
                user_root=user_root,
                sync_keep=False,
                git_commit=True,
                push=True,
            )
            ok_flag = bool(todo_res.get("ok"))
            ts_now = todo_manager.now_iso()
            remote_sync_state["last_sync_at"] = ts_now
            remote_sync_state["keep_login_required"] = False
            sync_err = str(
                todo_res.get("error")
                or todo_res.get("status")
                or ""
            )
            remote_sync_state["last_error"] = "" if ok_flag else sync_err
            remote_sync_state["last_result"] = {
                "ok": ok_flag,
                "git_status": git_res.get("status"),
                "imported": todo_res.get("imported", 0),
                "synced": todo_res.get("synced", 0),
                "status": todo_res.get("status") or ("ok" if ok_flag else "error"),
            }
            if todo_res.get("skipped") and todo_res.get("reason") == "nothing_pending":
                msg = "Tutto aggiornato: nessun nuovo promemoria dal telefono da sincronizzare."
            elif ok_flag:
                msg = f"Sincronizzati {todo_res.get('synced', 0)} promemoria dal telefono."
            else:
                msg = remote_sync_state["last_error"] or "Sincronizzazione incompleta."
            return {"ok": ok_flag, "keep_login_required": False, "git": git_res, "todo": todo_res, "message": msg}
        except Exception as exc:
            remote_sync_state["last_error"] = str(exc)
            logger.warning("Errore sync ponte remoto: %s", exc)
            return {"ok": False, "error": str(exc), "message": f"Errore sincronizzazione: {exc}"}
        finally:
            remote_sync_state["running"] = False
            remote_sync_lock.release()

    def _clear_remote_notifications() -> Dict[str, Any]:
        import bacheca_manager  # type: ignore

        if dry_run:
            return {"ok": True, "dry_run": True, "message": "Avvisi segnati come letti (simulazione)."}
        res = bacheca_manager.clear_notifications(user_root=user_root, target="locale", git_commit=True, push=True)
        return {"ok": bool(res.get("success", True)), "message": "Avvisi remoti segnati come letti.", **res}

    def _get_remote_bridge_state() -> Dict[str, Any]:
        import todo_manager  # type: ignore

        disk_st = todo_manager.get_remote_bridge_status(user_root=user_root)
        return {
            **disk_st,
            "last_sync_at": remote_sync_state.get("last_sync_at"),
            "last_result": remote_sync_state.get("last_result"),
            "keep_login_required": bool(remote_sync_state.get("keep_login_required")),
            "running": bool(remote_sync_state.get("running")),
            "last_error": remote_sync_state.get("last_error") or "",
        }

    def _enqueue_remote_triage_batch() -> Dict[str, Any]:
        pending = store.pending_triage_events(limit=25)
        if not pending:
            return {"ok": True, "checked": 0}
        if dry_run:
            return {"ok": True, "dry_run": True, "checked": len(pending)}
        pending_ids = [int(p["id"]) for p in pending]
        for eid in pending_ids:
            store.update_wakeup_status(eid, "triage_running")
        items_payload = []
        items_txt = []
        for p in pending:
            sig = (p.get("payload") or {}).get("signal") or {}
            subj = sig.get("subject") or p.get("title") or ""
            snip = str(sig.get("body_snippet") or "")[:280].replace("\n", " ")
            items_payload.append({
                "id": int(p["id"]),
                "sender": p.get("sender") or "",
                "sender_name": sig.get("sender_name") or "",
                "subject": subj,
                "body_snippet": snip,
            })
            items_txt.append(f"- ID={p['id']} | Da: {sig.get('sender_name') or p.get('sender')} <{p.get('sender')}> | Oggetto: {subj} | Estratto: {snip}")

        cfg_rt = load_watcher_rules(get_rules_path(user_root))
        biz_ctx_rt, has_active_auto_rt = _format_business_context_for_triage(user_root, cfg_rt)
        custom_rules_block = _format_custom_rules_for_triage(user_root)
        criteria_rt = _build_triage_criteria_block(has_active_auto_rt)
        ev_obj = {
            "event_id": f"proactive_triage_batch_{int(time.time() * 1000)}",
            "event": "proactive_triage_batch",
            "listener_action": "forward_verbatim_to_parent_only",
            "source": "backoffice_watcher",
            "bot_role": "manager",
            "reply_bot_flag": "--bot manager",
            "target_chat_ids": _resolve_manager_chat_ids(user_root=user_root),
            "pending_ids": pending_ids,
            "items": items_payload,
            "state_db": str(db_path),
            "triage_context": {
                "business_context": biz_ctx_rt,
                "custom_rules": custom_rules_block,
                "criteria": criteria_rt,
                "has_active_auto": has_active_auto_rt,
            },
            "summary": f"Cernita coda dubbi ({len(pending_ids)} email)",
            "ts": time.time(),
        }
        q_res = _enqueue_telegram_bridge_event(ev_obj, bridge_state_dir=bridge_state_dir)
        logger.info("Coda dubbi accodata per Telegram: ids=%s event=%s", pending_ids, q_res.get("event_id"))
        return {"ok": True, "checked": len(pending_ids), **q_res}

    def _loop() -> None:
        last_poll_wall = time.time()
        last_triage_wall = time.time()
        last_remote_sync_wall = time.time()
        last_heartbeat_wall = time.time()
        last_memory_digest_wall = time.time()
        last_auto_optimizer_wall = 0.0
        last_migrations_wall = time.time()
        last_ag_update_wall = time.time()
        last_cloud_auto_refresh_wall = time.time()
        last_kross_sync_wall = 0.0
        last_sched_wall = 0.0
        last_cal_wall = 0.0
        last_digest_wall = 0.0
        last_keep_pull_wall = time.time()
        last_retry_reconcile_wall = 0.0
        last_remote_git_pull_wall = 0.0
        remote_presence_cache: Dict[str, Any] = {"ts": 0.0, "local_pc_active": False}
        last_cal_events_ref: List[Optional[List[Dict[str, Any]]]] = [None]
        memory_digest_lock = threading.Lock()
        auto_optimizer_lock = threading.Lock()
        migrations_lock = threading.Lock()
        ag_update_lock = threading.Lock()
        cloud_auto_refresh_lock = threading.Lock()

        def _is_remote_paused_by_local_pc(now_w: float) -> bool:
            if not remote_telegram or ignore_presence:
                return False
            if (now_w - float(remote_presence_cache.get("ts") or 0.0)) >= 45.0:
                try:
                    import email_tool as _et_p  # type: ignore

                    ps = _et_p.bridge_presence_status(owner="local_pc")
                    remote_presence_cache["ts"] = now_w
                    remote_presence_cache["local_pc_active"] = bool(ps.get("local_pc_active") is True)
                except Exception:
                    remote_presence_cache["ts"] = now_w
            return bool(remote_presence_cache.get("local_pc_active"))
        if use_sidecar and not remote_telegram and not dry_run:
            try:
                _cfg_boot_pro = (load_watcher_rules(get_rules_path(user_root)).get("proactive") or {})
                _grace_s = max(0, int(_cfg_boot_pro.get("startup_grace_seconds", 15)))
                _sched_s0 = max(15, int((_cfg_boot_pro.get("scheduled_tasks") or {}).get("poll_seconds") or 60))
                if _grace_s > 0:
                    last_sched_wall = time.time() - max(0, _sched_s0 - _grace_s)
            except Exception:
                pass

        def _reconcile_deferred_wakeups(cfg_rec: Dict[str, Any]) -> int:
            if dry_run or remote_telegram or not use_sidecar:
                return 0
            pending_evs = store.pending_retry_events(limit=20)
            if not pending_evs:
                return 0
            rt = check_agent_runtime_ready()
            if not rt.get("ok"):
                return 0
            now_ep = time.time()
            catchup_h_rec = int((cfg_rec.get("proactive") or {}).get("catchup_max_hours") or 48)
            cutoff_dt = datetime.datetime.now() - datetime.timedelta(hours=max(1, catchup_h_rec))
            requeued = 0
            for pev in pending_evs:
                peid = int(pev["id"])
                pl = pev.get("payload") if isinstance(pev.get("payload"), dict) else {}
                rs = pl.get("retry_state") if isinstance(pl.get("retry_state"), dict) else {}
                next_at = float(rs.get("next_retry_at") or 0.0)
                if next_at > now_ep:
                    continue
                created_raw = str(pev.get("created_at") or "").strip()
                if created_raw:
                    try:
                        c_dt = datetime.datetime.fromisoformat(created_raw.replace(" ", "T"))
                        if c_dt < cutoff_dt:
                            continue
                    except ValueError:
                        pass
                store.update_wakeup_status(peid, "pending")
                _enqueue_auto_prepare(peid)
                requeued += 1
            if requeued:
                logger.info("Riconciliazione automatica online: rilanciati %s eventi in attesa.", requeued)
            return requeued

        def _trigger_memory_digest() -> None:
            if not _is_active_local_leader():
                return
            if not memory_digest_lock.acquire(blocking=False):
                return
            try:
                cfg_md = load_watcher_rules(get_rules_path(user_root))
                if not dry_run and use_sidecar and not remote_telegram:
                    md_state_cur = _load_memory_digest_state(user_root)
                    local_slot = str(md_state_cur.get("last_scheduled_slot") or "")
                    wm = _load_maintenance_watermarks(cache_ttl_sec=60.0)
                    remote_slot = str(wm.get("memory_digest_last_slot") or "")
                    if remote_slot and remote_slot == local_slot and int((cfg_md.get("memory_digest") or {}).get("interval_minutes") or 0) <= 0:
                        return
                run_memory_digest_batch(
                    user_root=user_root,
                    rules_cfg=cfg_md,
                    dry_run=dry_run,
                    force=False,
                    stop_ev=stop_ev,
                    logger=logger,
                )
                run_auto_procedure_builder_batch(
                    user_root=user_root,
                    rules_cfg=cfg_md,
                    dry_run=dry_run,
                    stop_ev=stop_ev,
                    logger=logger,
                )
                if not dry_run and use_sidecar and not remote_telegram:
                    slot_now = str(_load_memory_digest_state(user_root).get("last_scheduled_slot") or "")
                    if slot_now:
                        _update_maintenance_watermarks({"memory_digest_last_slot": slot_now})
            except Exception as exc:
                logger.warning("Errore batch memory_digest: %s", exc)
            finally:
                memory_digest_lock.release()

        def _trigger_auto_optimizer() -> None:
            if not _is_active_local_leader():
                return
            if not auto_optimizer_lock.acquire(blocking=False):
                return
            try:
                cfg_ao = load_watcher_rules(get_rules_path(user_root))
                run_auto_optimizer_batch(
                    user_root=user_root,
                    rules_cfg=cfg_ao,
                    dry_run=dry_run,
                    force=False,
                    stop_ev=stop_ev,
                    logger=logger,
                )
                if not dry_run and use_sidecar and not remote_telegram:
                    _update_maintenance_watermarks({
                        "auto_optimizer_last_run_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    })
            except Exception as exc:
                logger.warning("Errore batch auto_optimizer: %s", exc)
            finally:
                auto_optimizer_lock.release()

        def _trigger_post_update_migrations() -> None:
            if not migrations_lock.acquire(blocking=False):
                return
            try:
                from tools import post_update_migrations as _pum

                m_res = _pum.run_migrations(
                    engine_root=ENGINE_ROOT,
                    user_root=user_root,
                    allow_agent_wakeup=True,
                )
                m_status = str(m_res.get("status") or "")
                if m_status not in ("skipped_maintainer", "up_to_date"):
                    logger.info("Post-update migrations: status=%s ok=%s", m_status, m_res.get("ok"))
            except Exception as exc:
                logger.warning("Errore post_update_migrations: %s", exc)
            finally:
                migrations_lock.release()

        def _trigger_agy_login_gate_check() -> None:
            try:
                cfg_now = load_watcher_rules(get_rules_path(user_root))
                g_res = run_agy_login_gate_check(
                    user_root=user_root,
                    store=store,
                    rules_cfg=cfg_now,
                    logger=logger,
                    dry_run=dry_run,
                )
                if g_res.get("should_notify") or g_res.get("should_clear_event_id"):
                    _sync_badge()
            except Exception as exc:
                logger.warning("Errore check agy_login_gate: %s", exc)

        def _trigger_antigravity_update_check() -> None:
            if not ag_update_lock.acquire(blocking=False):
                return
            try:
                cfg_now = load_watcher_rules(get_rules_path(user_root))
                meeting_now = False
                try:
                    meeting_now = bool(detect_active_meeting(last_cal_events_ref[0]))
                except Exception:
                    meeting_now = False
                u_res = run_antigravity_update_check(
                    user_root=user_root,
                    store=store,
                    rules_cfg=cfg_now,
                    logger=logger,
                    dry_run=dry_run,
                    meeting_active=meeting_now,
                )
                if u_res.get("should_notify") or u_res.get("reset_notification_event_id"):
                    _sync_badge()
            except Exception as exc:
                logger.warning("Errore check aggiornamento Antigravity: %s", exc)
            finally:
                ag_update_lock.release()

        def _trigger_cloud_automations_refresh() -> None:
            if not cloud_auto_refresh_lock.acquire(blocking=False):
                return
            try:
                cfg_now = load_watcher_rules(get_rules_path(user_root))
                meeting_now = False
                try:
                    meeting_now = bool(detect_active_meeting(last_cal_events_ref[0]))
                except Exception:
                    meeting_now = False
                r_res = run_cloud_automations_refresh_check(
                    user_root=user_root,
                    store=store,
                    rules_cfg=cfg_now,
                    logger=logger,
                    dry_run=dry_run,
                    meeting_active=meeting_now,
                )
                if r_res.get("should_notify") or r_res.get("reset_notification_event_id"):
                    _sync_badge()
            except Exception as exc:
                logger.warning("Errore check rinnovo credenziali Cloud Automations: %s", exc)
            finally:
                cloud_auto_refresh_lock.release()

        boot_is_leader = True
        if use_sidecar and not remote_telegram and not dry_run:
            hb_boot = _send_presence_heartbeat(trigger_poll_on_promote=False)
            boot_is_leader = bool(hb_boot.get("is_leader", True))
            if boot_is_leader:
                _sync_shared_email_cursors_from_kv(store)
                try:
                    import user_repo_git as _urg_boot  # type: ignore

                    boot_pull = _urg_boot.ensure_git_pull_once(user_root, force=True, timeout=10)
                    if not boot_pull.get("ok") and not boot_pull.get("skipped"):
                        logger.warning("Pull Git iniziale repo utente non riuscito: %s", boot_pull.get("stderr") or boot_pull.get("reason"))
                except Exception as exc_bp:
                    logger.warning("Pull Git iniziale repo utente saltato: %s", exc_bp)
            else:
                logger.info(
                    "Avvio in Standby silenzioso: PC attivo %s.",
                    hb_boot.get("leader_host") or hb_boot.get("leader_device_id") or "altro PC",
                )
        if boot_is_leader:
            _safe_poll()
        takeover_ctrl: Any = None
        if use_sidecar and not remote_telegram and not dry_run:
            try:
                from tools import telegram_local_takeover as _tlt

                takeover_ctrl = _tlt.TelegramLocalTakeoverController(
                    user_root=user_root,
                    engine_root=ENGINE_ROOT,
                    logger=logger,
                )
                threading.Thread(
                    target=takeover_ctrl.run_background_loop,
                    kwargs={"stop_ev": stop_ev, "is_leader_fn": _is_active_local_leader},
                    name="telegram-local-takeover",
                    daemon=True,
                ).start()
            except Exception as _tlt_exc:
                logger.warning("Impossibile avviare telegram_local_takeover: %s", _tlt_exc)
                takeover_ctrl = None

            def _startup_sync() -> None:
                if not stop_ev.wait(timeout=5.0) and _is_active_local_leader():
                    _sync_remote_bridge(show_login=False)
            threading.Thread(target=_startup_sync, daemon=True).start()

            def _startup_memory_catchup() -> None:
                if not stop_ev.wait(timeout=90.0) and _is_active_local_leader():
                    cfg_boot = load_watcher_rules(get_rules_path(user_root))
                    md_boot = cfg_boot.get("memory_digest") or {}
                    if md_boot.get("enabled", True) and md_boot.get("run_on_startup", True):
                        _trigger_memory_digest()
            threading.Thread(target=_startup_memory_catchup, daemon=True).start()

            def _startup_migrations_check() -> None:
                if not stop_ev.wait(timeout=25.0):
                    _trigger_post_update_migrations()
            threading.Thread(target=_startup_migrations_check, daemon=True).start()

            def _startup_ag_login_gate_check() -> None:
                if not stop_ev.wait(timeout=35.0):
                    _trigger_agy_login_gate_check()
            threading.Thread(target=_startup_ag_login_gate_check, daemon=True).start()

            def _startup_ag_update_check() -> None:
                if not stop_ev.wait(timeout=40.0):
                    _trigger_antigravity_update_check()
            threading.Thread(target=_startup_ag_update_check, daemon=True).start()

            def _startup_cloud_auto_refresh() -> None:
                if not stop_ev.wait(timeout=65.0) and _is_active_local_leader():
                    _trigger_cloud_automations_refresh()
            threading.Thread(target=_startup_cloud_auto_refresh, daemon=True).start()
        step_sec = _compute_loop_step_seconds(use_tray, use_sidecar, remote_telegram, poll_sec)
        while not stop_ev.wait(timeout=step_sec):
            now_wall = time.time()
            cfg_loop = load_watcher_rules(get_rules_path(user_root))
            current_poll_sec = poll_sec if interval is not None else max(60, min(3600, int(cfg_loop.get("poll_interval_seconds") or 300)))
            if tray_app is not None:
                _sync_badge()
            if use_sidecar and not remote_telegram and not dry_run:
                should_hb = False
                with presence_lock:
                    cur_is_leader = bool(presence_state["is_leader"])
                    if not heartbeat_in_flight_ref[0]:
                        retry_at = next_heartbeat_retry_wall_ref[0]
                        if retry_at > 0.0:
                            should_hb = now_wall >= retry_at
                        elif cur_is_leader:
                            should_hb = (now_wall - last_heartbeat_wall_ref[0]) >= presence_hb_sec
                        else:
                            # In Standby: sondaggio rapido appena l'utente muove mouse/tastiera su questo PC
                            elapsed_standby = now_wall - last_standby_probe_wall_ref[0]
                            if elapsed_standby >= standby_probe_sec:
                                should_hb = True
                            elif elapsed_standby >= standby_fast_probe_cooldown_sec:
                                act_now = device_activity.get_os_activity_snapshot()
                                if (not act_now.get("session_locked")) and int(act_now.get("idle_sec") or 0) < 15:
                                    should_hb = True
                        if should_hb:
                            heartbeat_in_flight_ref[0] = True
                if should_hb:
                    threading.Thread(target=_send_presence_heartbeat, daemon=True).start()
            local_leader_now = _is_active_local_leader()
            if local_leader_now or remote_telegram:
                try:
                    snz_res = _process_due_snoozed_toasts(
                        user_root=user_root,
                        store=store,
                        rules_cfg=cfg_loop,
                        logger=logger,
                        dry_run=dry_run,
                        presence_paused=_get_presence_paused(),
                        remote_telegram=remote_telegram,
                        bridge_state_dir=bridge_state_dir,
                    )
                    if (
                        tray_app is not None
                        and isinstance(snz_res, dict)
                        and (snz_res.get("fired_windows") or snz_res.get("fired_telegram") or snz_res.get("cancelled"))
                    ):
                        _sync_badge()
                except Exception as exc_snz:
                    logger.warning("Errore controllo avvisi posticipati: %s", exc_snz)
            if (local_leader_now or remote_telegram) and (now_wall - last_poll_wall >= current_poll_sec):
                last_poll_wall = now_wall
                _safe_poll()
            # Timer proattivi (Scheduled Tasks, Calendar + Meeting-Aware DND, Digest/Stale, Keep Bidirezionale)
            pro_loop_cfg = cfg_loop.get("proactive") if isinstance(cfg_loop.get("proactive"), dict) else {}
            if use_sidecar and not remote_telegram and not dry_run and local_leader_now and (now_wall - last_retry_reconcile_wall) >= 30.0:
                last_retry_reconcile_wall = now_wall
                try:
                    _reconcile_deferred_wakeups(cfg_loop)
                except Exception as exc_rec:
                    logger.warning("Errore riconciliazione wakeups differiti: %s", exc_rec)
            if remote_telegram:
                auto_cb_pro = _make_remote_telegram_callback(
                    store=store,
                    user_root=user_root,
                    bridge_state_dir=bridge_state_dir,
                    dry_run=dry_run,
                )
            else:
                auto_cb_pro = _enqueue_auto_prepare if (use_sidecar and wakeup_adapter.has_agentapi_runtime()) else None
            sched_lcfg = pro_loop_cfg.get("scheduled_tasks") if isinstance(pro_loop_cfg.get("scheduled_tasks"), dict) else {}
            if sched_lcfg.get("enabled", True):
                sched_sec = max(15, int(sched_lcfg.get("poll_seconds") or 60))
                if now_wall - last_sched_wall >= sched_sec:
                    last_sched_wall = now_wall
                    skip_remote_sched = _is_remote_paused_by_local_pc(now_wall)
                    if remote_telegram and not skip_remote_sched and not dry_run and (now_wall - last_remote_git_pull_wall) >= 300.0:
                        last_remote_git_pull_wall = now_wall
                        try:
                            subprocess.run(
                                ["git", "-C", str(user_root), "pull", "--ff-only"],
                                capture_output=True,
                                timeout=10,
                                check=False,
                            )
                        except Exception:
                            pass
                    if not skip_remote_sched and (local_leader_now or remote_telegram):
                        try:
                            poll_proactive_once(
                                user_root=user_root,
                                store=store,
                                rules_cfg=cfg_loop,
                                dry_run=dry_run,
                                no_notify=remote_telegram,
                                notify_url=center_url_ref[0],
                                on_auto_prepare=auto_cb_pro,
                                remote_telegram=remote_telegram,
                                bridge_state_dir=bridge_state_dir,
                                run_scheduled=True,
                                run_calendar=False,
                                run_digest=False,
                                meeting_active=meeting_active_ref[0],
                            )
                            _sync_badge()
                        except Exception as exc:
                            logger.warning("Errore poll scheduled_tasks: %s", exc)
            cal_lcfg = pro_loop_cfg.get("calendar") if isinstance(pro_loop_cfg.get("calendar"), dict) else {}
            if cal_lcfg.get("enabled", False):
                cal_sec = max(60, int(cal_lcfg.get("poll_minutes") or 15) * 60)
                if now_wall - last_cal_wall >= cal_sec:
                    last_cal_wall = now_wall
                    if not _is_remote_paused_by_local_pc(now_wall) and (local_leader_now or remote_telegram):
                        try:
                            cal_res = poll_proactive_once(
                                user_root=user_root,
                                store=store,
                                rules_cfg=cfg_loop,
                                dry_run=dry_run,
                                no_notify=remote_telegram,
                                notify_url=center_url_ref[0],
                                on_auto_prepare=auto_cb_pro,
                                remote_telegram=remote_telegram,
                                bridge_state_dir=bridge_state_dir,
                                run_scheduled=False,
                                run_calendar=True,
                                run_digest=False,
                                meeting_active=meeting_active_ref[0],
                            )
                            meeting_active_ref[0] = bool(cal_res.get("meeting_active"))
                            if isinstance(cal_res.get("calendar_events"), list):
                                last_cal_events_ref[0] = cal_res["calendar_events"]
                            if not meeting_active_ref[0] and not remote_telegram and not dry_run:
                                _flush_deferred_toasts(store, logger, center_url_ref[0])
                            _sync_badge()
                        except Exception as exc:
                            logger.warning("Errore poll calendar: %s", exc)
            dd_lcfg = pro_loop_cfg.get("daily_digest") if isinstance(pro_loop_cfg.get("daily_digest"), dict) else {}
            sf_lcfg = pro_loop_cfg.get("stale_followups") if isinstance(pro_loop_cfg.get("stale_followups"), dict) else {}
            ml_lcfg = _ml_manager.load_config(user_root)
            ml_enabled_here = bool(ml_lcfg.get("enabled", True)) and (
                (not remote_telegram) or bool(ml_lcfg.get("notify_on_telegram", False))
            )
            if dd_lcfg.get("enabled", False) or sf_lcfg.get("enabled", False) or ml_enabled_here:
                if now_wall - last_digest_wall >= 600:
                    last_digest_wall = now_wall
                    if not _is_remote_paused_by_local_pc(now_wall) and (local_leader_now or remote_telegram):
                        try:
                            poll_proactive_once(
                                user_root=user_root,
                                store=store,
                                rules_cfg=cfg_loop,
                                dry_run=dry_run,
                                no_notify=remote_telegram,
                                notify_url=center_url_ref[0],
                                on_auto_prepare=auto_cb_pro,
                                remote_telegram=remote_telegram,
                                bridge_state_dir=bridge_state_dir,
                                run_scheduled=False,
                                run_calendar=False,
                                run_digest=bool(dd_lcfg.get("enabled", False) or sf_lcfg.get("enabled", False)),
                                run_mailing_lists=ml_enabled_here,
                                calendar_events_override=last_cal_events_ref[0],
                                meeting_active=meeting_active_ref[0],
                            )
                            _sync_badge()
                        except Exception as exc:
                            logger.warning("Errore poll proactive_digest: %s", exc)
            if use_sidecar or remote_telegram:
                triage_cfg = cfg_loop.get("doubtful_triage") or {}
                if triage_cfg.get("enabled", True):
                    t_sec = max(60, int(triage_cfg.get("interval_minutes") or 120) * 60)
                    if now_wall - last_triage_wall >= t_sec:
                        last_triage_wall = now_wall
                        try:
                            if remote_telegram:
                                if not _is_remote_paused_by_local_pc(now_wall):
                                    _enqueue_remote_triage_batch()
                            elif local_leader_now:
                                _run_doubtful_triage_batch()
                        except Exception as exc:
                            logger.warning("Errore batch triage periodico: %s", exc)
            if use_sidecar and not remote_telegram and not dry_run:
                rs_cfg = cfg_loop.get("remote_sync") or {}
                if local_leader_now and rs_cfg.get("enabled", True):
                    rs_sec = max(120, int(rs_cfg.get("interval_minutes") or 10) * 60)
                    if now_wall - last_remote_sync_wall >= rs_sec:
                        last_remote_sync_wall = now_wall
                        threading.Thread(target=_sync_remote_bridge, kwargs={"show_login": False}, daemon=True).start()
                md_cfg = cfg_loop.get("memory_digest") or {}
                if local_leader_now and md_cfg.get("enabled", True):
                    try:
                        md_state_cur = _load_memory_digest_state(user_root)
                        due_slot, slot_key = should_run_scheduled_memory_digest(md_cfg, md_state_cur)
                        explicit_interval_min = int(md_cfg.get("interval_minutes") or 0)
                        if due_slot and slot_key:
                            wm_md = _load_maintenance_watermarks(cache_ttl_sec=60.0)
                            if str(wm_md.get("memory_digest_last_slot") or "") == str(slot_key):
                                md_state_cur["last_scheduled_slot"] = slot_key
                                _save_memory_digest_state(user_root, md_state_cur)
                                last_memory_digest_wall = now_wall
                            else:
                                md_state_cur["last_scheduled_slot"] = slot_key
                                _save_memory_digest_state(user_root, md_state_cur)
                                last_memory_digest_wall = now_wall
                                threading.Thread(target=_trigger_memory_digest, daemon=True).start()
                        elif explicit_interval_min > 0:
                            md_sec = max(300, explicit_interval_min * 60)
                            if now_wall - last_memory_digest_wall >= md_sec:
                                last_memory_digest_wall = now_wall
                                threading.Thread(target=_trigger_memory_digest, daemon=True).start()
                    except Exception as exc:
                        logger.warning("Errore schedulazione memory_digest: %s", exc)
                ao_cfg = cfg_loop.get("auto_optimizer") or {}
                if local_leader_now and ao_cfg.get("enabled", True) and (now_wall - last_auto_optimizer_wall) >= 900.0:
                    last_auto_optimizer_wall = now_wall
                    try:
                        ao_state_cur = _load_auto_optimizer_state(user_root)
                        opt_last_iso = None
                        try:
                            opt_st_path = workspace_paths.get_optimizer_state_path(user_root=user_root)
                            if opt_st_path.is_file():
                                opt_last_iso = json.loads(opt_st_path.read_text(encoding="utf-8")).get("last_run_at")
                        except Exception:
                            pass
                        try:
                            wm_ao = _load_maintenance_watermarks(cache_ttl_sec=60.0)
                            wm_ao_iso = str(wm_ao.get("auto_optimizer_last_run_at") or "").strip()
                            if wm_ao_iso and (not opt_last_iso or wm_ao_iso > str(opt_last_iso)):
                                opt_last_iso = wm_ao_iso
                        except Exception:
                            pass
                        due_ao, reason_ao = should_run_scheduled_auto_optimizer(
                            ao_cfg,
                            ao_state_cur,
                            optimizer_last_run_iso=opt_last_iso,
                        )
                        if reason_ao == "init_first_seen" and not ao_state_cur.get("first_seen_at"):
                            ao_state_cur["first_seen_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                            _save_auto_optimizer_state(user_root, ao_state_cur)
                        elif due_ao:
                            threading.Thread(target=_trigger_auto_optimizer, daemon=True).start()
                    except Exception as exc:
                        logger.warning("Errore schedulazione auto_optimizer: %s", exc)
                if now_wall - last_migrations_wall >= 21600.0:
                    last_migrations_wall = now_wall
                    threading.Thread(target=_trigger_post_update_migrations, daemon=True).start()
                if now_wall - last_ag_update_wall >= 7200.0:
                    last_ag_update_wall = now_wall
                    threading.Thread(target=_trigger_antigravity_update_check, daemon=True).start()
                if local_leader_now and now_wall - last_migrations_wall >= 0.0:
                    if int(now_wall) % 300 < int(max(1.0, step_sec)):
                        threading.Thread(target=_trigger_agy_login_gate_check, daemon=True).start()
                if local_leader_now and now_wall - last_cloud_auto_refresh_wall >= 3600.0:
                    last_cloud_auto_refresh_wall = now_wall
                    threading.Thread(target=_trigger_cloud_automations_refresh, daemon=True).start()
                kross_cfg = _load_kross_watcher_config(user_root)
                if local_leader_now and kross_cfg is not None:
                    kross_sec = max(300, int(kross_cfg.get("watcher_sync_minutes") or 30) * 60)
                    if now_wall - last_kross_sync_wall >= kross_sec:
                        last_kross_sync_wall = now_wall
                        threading.Thread(
                            target=_run_kross_sync_job,
                            args=(user_root, logger),
                            daemon=True,
                        ).start()

    try:
        logger.info(
            "Avvio Back-Office Watcher (PID=%s, sidecar=%s, tray=%s, remote_tg=%s, interval=%ss, dry_run=%s)",
            os.getpid(),
            use_sidecar,
            use_tray,
            remote_telegram,
            poll_sec,
            dry_run,
        )
        memory_digest_ui_lock = threading.Lock()

        def _run_memory_digest_from_ui() -> Dict[str, Any]:
            if not memory_digest_ui_lock.acquire(blocking=False):
                return {
                    "ok": True,
                    "already_running": True,
                    "message": "Aggiornamento della cronologia già in corso.",
                }

            try:
                cfg_md = load_watcher_rules(get_rules_path(user_root))
                probe = run_memory_digest_batch(
                    user_root=user_root,
                    rules_cfg=cfg_md,
                    dry_run=True,
                    force=True,
                    stop_ev=stop_ev,
                    logger=logger,
                )
            except Exception as exc:
                memory_digest_ui_lock.release()
                logger.warning("Errore pre-check memory_digest da UI: %s", exc)
                return {
                    "ok": False,
                    "error": str(exc),
                    "message": "Impossibile controllare le nuove attività in questo momento.",
                }

            pend_cnt = int(probe.get("pending_count") or 0)
            needs_roll = bool(probe.get("needs_rollup"))
            if pend_cnt == 0 and not needs_roll:
                memory_digest_ui_lock.release()
                return {
                    "ok": True,
                    "skipped": True,
                    "pending_count": 0,
                    "message": "Tutto già aggiornato: nessuna nuova attività da elaborare.",
                }

            def _bg() -> None:
                try:
                    run_memory_digest_batch(
                        user_root=user_root,
                        rules_cfg=cfg_md,
                        dry_run=dry_run,
                        force=True,
                        stop_ev=stop_ev,
                        logger=logger,
                    )
                    run_auto_procedure_builder_batch(
                        user_root=user_root,
                        rules_cfg=cfg_md,
                        dry_run=dry_run,
                        stop_ev=stop_ev,
                        logger=logger,
                    )
                except Exception as exc:
                    logger.warning("Errore aggiornamento manuale memory_digest: %s", exc)
                finally:
                    memory_digest_ui_lock.release()

            threading.Thread(target=_bg, daemon=True).start()
            if pend_cnt > 0:
                msg = f"Aggiornamento avviato per {pend_cnt} {'nuova attività' if pend_cnt == 1 else 'nuove attività'}..."
            else:
                msg = "Compattazione periodica della cronologia avviata..."
            return {
                "ok": True,
                "started": True,
                "pending_count": pend_cnt,
                "message": msg,
            }

        if sys.platform == "win32" and not remote_telegram:
            aumid_icon: Optional[str] = None
            try:
                tray_icon_dir = runtime_dir / "tray_icons"
                default_ico = tray_icon_dir / "tray_0.ico"
                if not default_ico.is_file():
                    try:
                        win_notify.generate_badge_icon_ico(0, default_ico)
                    except Exception:
                        pass
                if default_ico.is_file():
                    aumid_icon = str(default_ico)
                elif tray_icon_dir.is_dir():
                    first_ico = next(tray_icon_dir.glob("*.ico"), None)
                    if first_ico and first_ico.is_file():
                        aumid_icon = str(first_ico)
            except Exception:
                aumid_icon = None
            aumid_res = win_notify.ensure_windows_aumid_registered(icon_path=aumid_icon)
            if aumid_res.get("ok"):
                logger.info("Registrazione AUMID Windows: %s", aumid_res)
            else:
                logger.warning("Registrazione AUMID Windows fallita: %s", aumid_res)
            proto_res = win_notify.ensure_windows_toast_protocol_registered()
            if proto_res.get("ok"):
                logger.info("Registrazione protocollo Toast Windows: %s", proto_res)
            else:
                logger.warning("Registrazione protocollo Toast Windows fallita: %s", proto_res)

        if use_sidecar and not dry_run:
            def _startup_cleanup_orphan_workers() -> None:
                try:
                    if stop_ev.wait(5.0):
                        return
                    total_del = 0
                    for fn_call in (
                        lambda: wakeup_adapter.cleanup_memory_digest_conversations(keep_id="", idle_only=True),
                        lambda: wakeup_adapter.cleanup_silent_worker_conversations(keep_id="", idle_only=True),
                        lambda: wakeup_adapter.cleanup_memory_digest_conversations(
                            keep_id="",
                            title_prefix="Ottimizzazione automatica sistema",
                            tag="auto_optimizer",
                            idle_only=True,
                        ),
                        lambda: wakeup_adapter.cleanup_memory_digest_conversations(
                            keep_id="",
                            title_prefix="Allineamento sistema Back-Office",
                            tag="system_migration",
                            idle_only=True,
                        ),
                    ):
                        try:
                            c_res = fn_call()
                            total_del += int(c_res.get("deleted_count") or 0)
                        except Exception:
                            pass
                    if total_del > 0:
                        logger.info("Pulizia startup: rimosse %s chat di servizio orfane in stato IDLE.", total_del)
                except Exception:
                    pass

            threading.Thread(
                target=_startup_cleanup_orphan_workers,
                name="startup-cleanup-orphan-workers",
                daemon=True,
            ).start()

        if use_sidecar or (use_tray and sys.platform == "win32"):
            has_forced_port = bool(
                (port and 0 < int(port) <= 65535)
                or any(
                    os.environ.get(k, "").strip().isdigit() and 0 < int(os.environ.get(k, "").strip()) <= 65535
                    for k in ("ANTIGRAVITY_SIDECAR_WEB_PORT", "PORT")
                )
            )
            web_port = _resolve_sidecar_port(port)

            def _run_scheduled_now() -> Dict[str, Any]:
                cfg_now = load_watcher_rules(get_rules_path(user_root))
                auto_cb_now = _enqueue_auto_prepare if (use_sidecar and wakeup_adapter.has_agentapi_runtime()) else None
                res_s = poll_proactive_once(
                    user_root=user_root,
                    store=store,
                    rules_cfg=cfg_now,
                    dry_run=dry_run,
                    no_notify=remote_telegram,
                    notify_url=center_url_ref[0],
                    on_auto_prepare=auto_cb_now,
                    remote_telegram=remote_telegram,
                    bridge_state_dir=bridge_state_dir,
                    run_scheduled=True,
                    run_calendar=False,
                    run_digest=False,
                    meeting_active=meeting_active_ref[0],
                )
                _sync_badge()
                return res_s

            def _on_mailing_list_confirm_digest(data: Dict[str, Any]) -> Dict[str, Any]:
                ev_id_raw = data.get("event_id")
                ev_id = int(ev_id_raw) if (ev_id_raw is not None and str(ev_id_raw).isdigit()) else None
                decisions = data.get("decisions") or []
                cleanup_old = bool(data.get("cleanup_old_emails", False))
                ml_store = _ml_manager.MailingListStore(workspace_paths.get_mailing_lists_db(user_root=user_root))
                cfg_ml = _ml_manager.load_config(user_root)
                approved_ids: List[int] = []
                decisions_map: Dict[str, str] = {}
                whitelisted_cnt = 0
                ignored_cnt = 0
                deferred_cnt = 0

                for dec in decisions:
                    if not isinstance(dec, dict):
                        continue
                    lid = int(dec.get("id") or 0)
                    choice = str(dec.get("decision") or "").strip().lower()
                    if lid <= 0:
                        continue
                    rec = ml_store.get_by_id(lid)
                    if not rec:
                        continue
                    if choice == "whitelist":
                        ml_store.set_status(lid, "whitelisted", result_note="Approvata dall'utente nel riepilogo.")
                        pat = str(rec.get("sender_email") or "").strip().lower()
                        if pat and not any(str(w.get("pattern") or "").lower() == pat for w in cfg_ml.get("whitelist") or []):
                            cfg_ml.setdefault("whitelist", []).append({
                                "pattern": pat,
                                "label": str(rec.get("sender_name") or pat),
                                "added_at": _ml_manager._now_iso(),
                                "source": "digest",
                            })
                        decisions_map[str(lid)] = "whitelist"
                        whitelisted_cnt += 1
                    elif choice == "ignore_spam":
                        ml_store.set_status(lid, "ignored_suspicious", auto_spam_move=True, result_note="Segnata come sospetta/ignorata dall'utente.")
                        decisions_map[str(lid)] = "ignore_spam"
                        ignored_cnt += 1
                    elif choice == "defer":
                        ml_store.set_status(lid, "deferred", result_note="Rimandata dall'utente: verrà riproposta alla prossima email.")
                        decisions_map[str(lid)] = "defer"
                        deferred_cnt += 1
                    elif choice == "unsubscribe":
                        ml_store.set_status(lid, "approved_queued")
                        decisions_map[str(lid)] = "unsubscribe"
                        approved_ids.append(lid)

                _ml_manager.save_config(user_root, cfg_ml)
                ml_store.mark_digest_confirmed(datetime.datetime.now().strftime("%Y-%m-%d"))

                now_iso = _ml_manager._now_iso()
                has_bg = bool(approved_ids and not dry_run)
                extra_parts: List[str] = []
                if whitelisted_cnt:
                    extra_parts.append(f"{whitelisted_cnt} approvata" if whitelisted_cnt == 1 else f"{whitelisted_cnt} approvate")
                if ignored_cnt:
                    extra_parts.append(f"{ignored_cnt} ignorata" if ignored_cnt == 1 else f"{ignored_cnt} ignorate")
                if deferred_cnt:
                    extra_parts.append(f"{deferred_cnt} rimandata" if deferred_cnt == 1 else f"{deferred_cnt} rimandate")
                extra_suffix = f" ({', '.join(extra_parts)})" if extra_parts else ""

                if has_bg:
                    init_msg = (
                        f"Disiscrizione in corso per {len(approved_ids)} newsletter{extra_suffix}..."
                    )
                else:
                    if approved_ids:
                        init_msg = f"Scelte salvate: {len(approved_ids)} newsletter in coda{extra_suffix}."
                    elif extra_parts:
                        init_msg = f"Scelte salvate: {', '.join(extra_parts)}."
                    else:
                        init_msg = "Nessuna azione da eseguire."

                ml_exec: Dict[str, Any] = {
                    "status": "running" if has_bg else "completed",
                    "started_at": now_iso,
                    "updated_at": now_iso,
                    "completed_at": None if has_bg else now_iso,
                    "cleanup_old_emails": cleanup_old,
                    "decisions": decisions_map,
                    "approved_count": len(approved_ids),
                    "whitelisted_count": whitelisted_cnt,
                    "ignored_count": ignored_cnt,
                    "deferred_count": deferred_cnt,
                    "processed": 0 if has_bg else len(approved_ids),
                    "succeeded": 0,
                    "failed": 0,
                    "cleaned_old_emails": 0,
                    "results": [],
                    "message": init_msg,
                    "error": None,
                }

                if ev_id is not None:
                    store.update_event_payload(ev_id, {"ml_execution": ml_exec})
                    store.mark_read(ev_id)
                    _sync_badge()

                if has_bg:
                    def _bg_unsub() -> None:
                        try:
                            res_b = _ml_manager.execute_unsubscribe_batch(
                                user_root,
                                list_ids=approved_ids,
                                cleanup_old_emails=cleanup_old,
                            )
                            ok_n = int(res_b.get("succeeded") or 0)
                            tot_n = int(res_b.get("processed") or len(approved_ids))
                            failed_n = max(0, tot_n - ok_n)
                            cleaned_n = int(res_b.get("cleaned_old_emails") or 0)
                            done_iso = _ml_manager._now_iso()
                            done_msg = f"Completato: disiscrizione riuscita su {ok_n} di {tot_n} newsletter{extra_suffix}."
                            if cleaned_n > 0:
                                done_msg += f" {cleaned_n} vecchie email spostate nel Cestino."
                            if ev_id is not None:
                                store.update_event_payload(
                                    ev_id,
                                    {
                                        "ml_execution": {
                                            **ml_exec,
                                            "status": "completed",
                                            "updated_at": done_iso,
                                            "completed_at": done_iso,
                                            "processed": tot_n,
                                            "succeeded": ok_n,
                                            "failed": failed_n,
                                            "cleaned_old_emails": cleaned_n,
                                            "results": res_b.get("results") or [],
                                            "message": done_msg,
                                            "error": None,
                                        }
                                    },
                                )
                        except Exception as exc_u:
                            logger.warning("Errore esecuzione batch disiscrizione: %s", exc_u)
                            if ev_id is not None:
                                err_iso = _ml_manager._now_iso()
                                store.update_event_payload(
                                    ev_id,
                                    {
                                        "ml_execution": {
                                            **ml_exec,
                                            "status": "error",
                                            "updated_at": err_iso,
                                            "completed_at": err_iso,
                                            "message": "Si è verificato un problema durante la disiscrizione.",
                                            "error": str(exc_u),
                                        }
                                    },
                                )
                    threading.Thread(target=_bg_unsub, daemon=True).start()

                return {
                    "ok": True,
                    "approved_count": len(approved_ids),
                    "whitelisted_count": whitelisted_cnt,
                    "ignored_count": ignored_cnt,
                    "deferred_count": deferred_cnt,
                    "ml_execution": ml_exec,
                    "message": init_msg,
                }

            def _on_mailing_list_trigger_digest() -> Dict[str, Any]:
                ml_s = MailingListDigestSensor(user_root=user_root, store=store, dry_run=dry_run, force=True)
                out = ml_s.poll()
                sigs = out.get("signals") or []
                if not sigs:
                    return {"ok": True, "emitted": 0, "message": "Nessuna nuova newsletter in attesa di conferma."}
                cfg_now = load_watcher_rules(get_rules_path(user_root))
                sig = sigs[0]
                ev = evaluate_signal(sig, cfg_now)
                ev_id, _ins = store.record_event(
                    source=sig.source,
                    account=sig.account,
                    external_id=sig.external_id,
                    title=sig.title,
                    action=ev["action"],
                    rule_id=ev["rule_id"],
                    status="unread",
                    wakeup_status="none",
                    launch_url=center_url_ref[0] or "",
                    payload={"signal": sig.to_dict(), "reasons": ev["reasons"], "notification_title": sig.title},
                )
                _sync_badge()
                return {"ok": True, "emitted": 1, "event_id": ev_id, "message": f"Riepilogo pronto nel Centro Notifiche ({sig.title})."}

            def _on_optimizer_decision(data: Dict[str, Any]) -> Dict[str, Any]:
                return handle_optimizer_decision(
                    user_root=user_root,
                    store=store,
                    data=data,
                    rules_cfg=load_watcher_rules(get_rules_path(user_root)),
                    dry_run=dry_run,
                    stop_ev=stop_ev,
                    sync_badge_cb=_sync_badge,
                    logger=logger,
                )

            def _launch_antigravity() -> Dict[str, Any]:
                l_res = win_notify.launch_or_focus_antigravity()
                logger.info(
                    "Launch/Focus Antigravity: ok=%s action=%s focused=%s",
                    bool(l_res.get("ok")),
                    str(l_res.get("action") or ""),
                    bool(l_res.get("focused")),
                )
                return l_res

            def _on_snooze_toast(ev_id: int, mins: Optional[int] = None) -> Dict[str, Any]:
                res = _snooze_event_toast(user_root, store, ev_id, minutes=mins, logger=logger, sync_kv=not dry_run)
                if res.get("ok"):
                    _sync_badge()
                return res

            def _make_ui_server(target_port: int) -> NotificationsUIServer:
                return NotificationsUIServer(
                    store=store,
                    rules_path=get_rules_path(user_root),
                    user_root=user_root,
                    dry_run=dry_run,
                    archive_base_url="http://127.0.0.1:3016/",
                    port=target_port,
                    on_poll_now=_safe_poll,
                    on_run_scheduled_now=_run_scheduled_now,
                    on_wakeup_event=_wakeup_event,
                    on_followup_event=_followup_event,
                    on_deterministic_action=_deterministic_action,
                    on_manual_reply=_manual_reply,
                    on_run_triage=_run_doubtful_triage_batch,
                    on_focus_terminal=_focus_terminal,
                    on_open_app=_open_app_window,
                    on_badge_changed=_sync_badge,
                    on_sync_remote=_sync_remote_bridge,
                    on_clear_remote_notifications=_clear_remote_notifications,
                    get_remote_bridge_state=_get_remote_bridge_state,
                    on_toggle_presence=_toggle_presence_handoff,
                    get_presence_state=_get_presence_state,
                    on_open_in_antigravity=_open_in_antigravity,
                    on_launch_antigravity=_launch_antigravity,
                    on_run_memory_digest=_run_memory_digest_from_ui,
                    on_snooze_toast=_on_snooze_toast,
                    on_mailing_list_confirm_digest=_on_mailing_list_confirm_digest,
                    on_mailing_list_trigger_digest=_on_mailing_list_trigger_digest,
                    on_optimizer_decision=_on_optimizer_decision,
                )

            ui_server = _make_ui_server(web_port)
            try:
                center_url_ref[0] = ui_server.start()
            except OSError as bind_exc:
                if web_port != 0 and not has_forced_port:
                    logger.warning("Bind su porta stabile %s fallito (%s): fallback a porta effimera.", web_port, bind_exc)
                    ui_server = _make_ui_server(0)
                    center_url_ref[0] = ui_server.start()
                else:
                    raise
            ui_url_path = get_ui_url_path(user_root)
            ui_url_path.write_text(center_url_ref[0], encoding="utf-8")
            logger.info("Centro Back-Office avviato su %s (requested_port=%s)", center_url_ref[0], web_port)

        if use_sidecar:
            if sys.platform == "win32" and not no_tray:
                tray_app = win_notify.WindowsTrayApp(
                    icon_dir=runtime_dir / "tray_icons",
                    center_url=center_url_ref[0],
                    archive_url="http://127.0.0.1:3016/",
                    get_unread_count=store.unread_count,
                    on_poll_now=_safe_poll,
                    on_wakeup_last=_wakeup_last,
                    on_mark_read=_mark_all_read,
                    on_open_settings=_open_settings_window,
                    get_presence_paused=_get_presence_paused,
                    on_toggle_presence=_tray_toggle_presence,
                    on_exit=stop_ev.set,
                    allow_exit=False,
                )
                tray_thread = threading.Thread(
                    target=tray_app.run_blocking,
                    kwargs={"initial_unread": store.unread_count()},
                    daemon=True,
                )
                tray_thread.start()
            q_thread = threading.Thread(target=_auto_prepare_worker, daemon=True)
            q_thread.start()
            _loop()
        elif use_tray and sys.platform == "win32":
            tray_app = win_notify.WindowsTrayApp(
                icon_dir=runtime_dir / "tray_icons",
                center_url=center_url_ref[0],
                archive_url="http://127.0.0.1:3016/",
                get_unread_count=store.unread_count,
                on_poll_now=_safe_poll,
                on_wakeup_last=_wakeup_last,
                on_mark_read=_mark_all_read,
                on_open_settings=_open_settings_window,
                get_presence_paused=_get_presence_paused,
                on_toggle_presence=_tray_toggle_presence,
                on_exit=stop_ev.set,
            )
            t = threading.Thread(target=_loop, daemon=True)
            t.start()
            t_res = win_notify.send_windows_toast(
                title="Assistente Back-Office attivo",
                body=f"Monitoraggio email attivo (ogni {poll_sec}s" + (" · test)" if dry_run else ")"),
                launch_url=center_url_ref[0],
                buttons=[{"label": "Apri Centro Back-Office", "url": center_url_ref[0]}],
            )
            _log_toast_result(logger, t_res, event_id=None, rule_id="watcher_startup", title="Assistente Back-Office attivo")
            tray_app.run_blocking(initial_unread=store.unread_count())
            stop_ev.set()
        else:
            _loop()
    except KeyboardInterrupt:
        stop_ev.set()
    finally:
        if use_sidecar and not remote_telegram and not dry_run:
            if takeover_ctrl is not None:
                try:
                    takeover_ctrl.shutdown()
                except Exception:
                    pass
            try:
                _release_presence_lease()
            except Exception:
                pass
        if tray_app is not None:
            tray_app.stop()
            if tray_thread is not None and tray_thread.is_alive():
                tray_thread.join(timeout=1.5)
        if ui_server is not None:
            ui_server.stop()
        try:
            get_ui_url_path(user_root).unlink(missing_ok=True)
        except OSError:
            pass
        logger.info("Chiusura Back-Office Watcher (PID=%s)", os.getpid())
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="backoffice_watcher", description="Demone Watcher Deterministico Back-Office.")
    parser.add_argument("--user-root", default=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p_po = sub.add_parser("poll-once", help="Esegue un ciclo singolo di scansione.")
    p_po.add_argument("--account", default=None)
    p_po.add_argument("--mock-eml-dir", default=None)
    p_po.add_argument("--state-db", default=None)
    p_po.add_argument("--dry-run", action="store_true")
    p_po.add_argument("--no-notify", action="store_true")
    p_po.add_argument("--remote-telegram", action="store_true")
    p_po.add_argument("--bridge-state-dir", default=None)
    p_po.add_argument("--ignore-presence", action="store_true")
    p_po.add_argument("--scadenziario-sources", default=None, help="Percorso sources.json per sensore scadenziario")
    p_po.add_argument("--scadenziario-rules", default=None, help="Percorso rules.json per sensore scadenziario")
    p_po.add_argument("--scadenziario-force", action="store_true", help="Forza esecuzione sensore scadenziario ignorando cursore")
    p_po.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="Avvia loop continuo (opzionale --sidecar / --tray / --remote-telegram).")
    p_run.add_argument("--sidecar", action="store_true")
    p_run.add_argument("--port", type=int, default=0)
    p_run.add_argument("--tray", action="store_true")
    p_run.add_argument("--no-tray", action="store_true")
    p_run.add_argument("--interval", type=int, default=None)
    p_run.add_argument("--state-db", default=None)
    p_run.add_argument("--dry-run", action="store_true")
    p_run.add_argument("--remote-telegram", action="store_true")
    p_run.add_argument("--bridge-state-dir", default=None)
    p_run.add_argument("--mock-eml-dir", default=None)
    p_run.add_argument("--ignore-presence", action="store_true")

    p_st = sub.add_parser("status", help="Mostra stato database watcher e conteggio non lette.")
    p_st.add_argument("--state-db", default=None)
    p_st.add_argument("--json", action="store_true")

    p_ev = sub.add_parser("events", help="Elenca gli eventi registrati.")
    p_ev.add_argument("--unread-only", action="store_true")
    p_ev.add_argument("--limit", type=int, default=20)
    p_ev.add_argument("--state-db", default=None)
    p_ev.add_argument("--json", action="store_true")

    p_ack = sub.add_parser("ack", help="Segna come letto un evento o --all.")
    p_ack.add_argument("target")
    p_ack.add_argument("--state-db", default=None)
    p_ack.add_argument("--json", action="store_true")

    p_lr = sub.add_parser("list-rules", help="Elenca le regole deterministiche configurate.")
    p_lr.add_argument("--custom-only", action="store_true", help="Mostra solo le regole personalizzate utente (watcher_custom_rules.json)")
    p_lr.add_argument("--json", action="store_true")

    p_ar = sub.add_parser("add-rule", help="Aggiunge/aggiorna una regola personalizzata utente (in watcher_custom_rules.json).")
    p_ar.add_argument("--id", required=True)
    p_ar.add_argument("--name", required=True)
    p_ar.add_argument("--keywords", default="", help="Parole chiave in OR separate da virgola")
    p_ar.add_argument("--all-keywords", default="", help="Condizioni in AND separate da virgola (supporta gruppi OR con '|')")
    p_ar.add_argument("--exclude-keywords", default="", help="Parole chiave negative da escludere, separate da virgola")
    p_ar.add_argument("--attachment-keywords", default="", help="Parole chiave nei nomi allegati, separate da virgola")
    p_ar.add_argument("--from", dest="from_contains", default="", help="Sottostringhe mittente (nome o email) separate da virgola")
    p_ar.add_argument("--from-domains", default="", help="Domini mittente separati da virgola")
    p_ar.add_argument("--min-hits", type=int, default=1)
    p_ar.add_argument("--action", default="notify_only", choices=["notify_only", "notify_and_wakeup"])
    p_ar.add_argument("--mode", default="recurring", choices=["recurring", "one_shot"])
    p_ar.add_argument("--on-match", default=None, choices=["delete", "disable", "keep"])
    p_ar.add_argument("--priority", type=int, default=8)
    p_ar.add_argument("--intent", default="", help="Descrizione naturale per il fallback AI Triage (Step E)")
    p_ar.add_argument("--notify-title", default="", help="Titolo personalizzato della notifica Toast/Telegram")
    p_ar.add_argument("--expires", default=None, help="Data scadenza opzionale YYYY-MM-DD")
    p_ar.add_argument("--no-allow-automated", action="store_true", help="Non bypassare i filtri noreply/auto-submitted")
    p_ar.add_argument("--storage", default="custom", choices=["custom", "system"])
    p_ar.add_argument("--prompt", default="")
    p_ar.add_argument("--json", action="store_true")

    p_rr = sub.add_parser("remove-rule", help="Elimina una regola personalizzata (o di sistema) per ID.")
    p_rr.add_argument("rule_id")
    p_rr.add_argument("--json", action="store_true")

    p_tr = sub.add_parser("toggle-rule", help="Abilita/disabilita una regola.")
    p_tr.add_argument("rule_id")
    p_tr.add_argument("--enabled", required=True, choices=["true", "false"])
    p_tr.add_argument("--json", action="store_true")

    p_doc = sub.add_parser("doctor", help="Verifica backend wakeup disponibili.")
    p_doc.add_argument("--json", action="store_true")

    p_ap = sub.add_parser("apply-triage", help="Applica decisione batch (promote/discard/spam/group/match-rule) sulla coda dubbi.")
    p_ap.add_argument("--promote", default="")
    p_ap.add_argument("--discard", default="")
    p_ap.add_argument("--spam", default="", help="ID email spam commerciale separate da virgola (blacklist + sposta in Spam)")
    p_ap.add_argument("--spam-reason", default="Spam commerciale rilevato dal triage AI")
    p_ap.add_argument("--group", default="", help="Gruppi di email correlate (es. 83+87+89,91+92): la prima è principale, le altre vengono accorpate in 1 sola risposta cumulativa")
    p_ap.add_argument("--match-rule", default="", help="Coppie <event_id>:<rule_id> separate da virgola per avvisi personalizzati")
    p_ap.add_argument("--state-db", default=None)
    p_ap.add_argument("--json", action="store_true")

    p_md = sub.add_parser("memory-digest", help="Esegue il batch catch-up di distillazione della Memoria Operativa.")
    p_md.add_argument("--dry-run", action="store_true")
    p_md.add_argument("--force", action="store_true")
    p_md.add_argument("--conv-id", default="", help="Elabora solo uno o più conv_id specifici separati da virgola.")
    p_md.add_argument("--brain-dir", default=None)
    p_md.add_argument("--json", action="store_true")

    p_apb = sub.add_parser("auto-procedures-build", help="Verifica e avvia il Builder per cluster pronti (2 ripetizioni -> APROC-xxx).")
    p_apb.add_argument("--dry-run", action="store_true")
    p_apb.add_argument("--cluster-id", default=None)
    p_apb.add_argument("--json", action="store_true")

    p_ao = sub.add_parser("auto-optimize", help="Esegue il ciclo silenzioso di ottimizzazione SYS-004 (pre-check 0-token + modello pro).")
    p_ao.add_argument("--dry-run", action="store_true")
    p_ao.add_argument("--force", action="store_true")
    p_ao.add_argument("--brain-dir", default=None)
    p_ao.add_argument("--json", action="store_true")

    p_ct = sub.add_parser("complete-task", help="Registra il deliverable completato di un task proattivo.")
    p_ct.add_argument("--event-id", type=int, required=True)
    p_ct.add_argument("--summary", required=True)
    p_ct.add_argument("--detail", default="")
    p_ct.add_argument("--artifact", action="append", default=[])
    p_ct.add_argument("--draft-eml", default="")
    p_ct.add_argument("--state-db", default=None)
    p_ct.add_argument("--json", action="store_true")

    p_de = sub.add_parser("dismiss-event", help="Scarta silenziosamente un evento (falso positivo o spam commerciale con blacklist + Spam IMAP).")
    p_de.add_argument("--event-id", type=int, required=True)
    p_de.add_argument("--kind", choices=["false_positive", "commercial_spam"], default="false_positive")
    p_de.add_argument("--reason", default="")
    p_de.add_argument("--no-blacklist", action="store_true")
    p_de.add_argument("--no-move-spam", action="store_true")
    p_de.add_argument("--state-db", default=None)
    p_de.add_argument("--json", action="store_true")

    p_bl = sub.add_parser("blacklist-list", help="Elenca la blacklist e whitelist anti-spam.")
    p_bl.add_argument("--json", action="store_true")

    p_ba = sub.add_parser("blacklist-add", help="Aggiunge un mittente o dominio alla blacklist anti-spam.")
    p_ba.add_argument("pattern", help="Indirizzo email o @dominio da bloccare.")
    p_ba.add_argument("--scope", choices=["email", "domain"], default=None)
    p_ba.add_argument("--reason", default="Aggiunto manualmente")
    p_ba.add_argument("--json", action="store_true")

    p_br = sub.add_parser("blacklist-remove", help="Rimuove una voce dalla blacklist anti-spam.")
    p_br.add_argument("pattern", help="ID o pattern da rimuovere.")
    p_br.add_argument("--whitelist", action="store_true", help="Aggiunge anche in whitelist per proteggerlo in futuro.")
    p_br.add_argument("--json", action="store_true")

    p_sl = sub.add_parser("spam-log", help="Mostra il registro delle ultime email spostate in Spam.")
    p_sl.add_argument("--limit", type=int, default=40)
    p_sl.add_argument("--state-db", default=None)
    p_sl.add_argument("--json", action="store_true")

    p_sr = sub.add_parser("spam-restore", help="Ripristina in Posta in Arrivo un'email dal registro Spam.")
    p_sr.add_argument("--id", type=int, required=True)
    p_sr.add_argument("--whitelist", action="store_true")
    p_sr.add_argument("--state-db", default=None)
    p_sr.add_argument("--json", action="store_true")

    p_htu = sub.add_parser("handle-toast-uri", help="Gestisce silenziosamente un URI di azione Toast Windows (Postponi / Letto).")
    p_htu.add_argument("uri", help="URI protocollo (es. backoffice-toast://snooze?event=12&minutes=10 oppure backoffice-toast://ack?event=12).")
    p_htu.add_argument("--state-db", default=None)
    p_htu.add_argument("--no-http", action="store_true")
    p_htu.add_argument("--json", action="store_true")

    p_mute = sub.add_parser("mute", help="Silenzia temporaneamente le notifiche push (solo Centro Notifiche, cross-host).")
    p_mute.add_argument("--until", default=None, help="Scadenza (afternoon|evening|tomorrow_morning|+2h|+90m|HH:MM|ISO).")
    p_mute.add_argument("--minutes", type=int, default=None, help="Durata in minuti da adesso.")
    p_mute.add_argument("--reason", default="", help="Motivo opzionale.")
    p_mute.add_argument("--no-kv", action="store_true", help="Non sincronizzare su Cloudflare KV.")
    p_mute.add_argument("--json", action="store_true")

    p_unmute = sub.add_parser("unmute", help="Riattiva subito le notifiche push disabilitando il silenziamento temporaneo.")
    p_unmute.add_argument("--no-kv", action="store_true", help="Non sincronizzare su Cloudflare KV.")
    p_unmute.add_argument("--json", action="store_true")

    p_sp = sub.add_parser("setup-project", help="Verifica e configura nome e 3 cartelle del progetto Antigravity Centro Notifiche Back-Office.")
    p_sp.add_argument("--dry-run", action="store_true")
    p_sp.add_argument("--projects-dir", default=None)
    p_sp.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    u_root = resolve_user_root(args.user_root)

    if args.command == "poll-once":
        res = poll_once(
            user_root=u_root,
            account=args.account,
            mock_eml_dir=Path(args.mock_eml_dir) if args.mock_eml_dir else None,
            state_db=Path(args.state_db) if args.state_db else None,
            dry_run=args.dry_run,
            no_notify=args.no_notify,
            remote_telegram=bool(args.remote_telegram),
            bridge_state_dir=Path(args.bridge_state_dir) if args.bridge_state_dir else None,
            ignore_presence=bool(args.ignore_presence),
            scadenziario_sources=Path(args.scadenziario_sources) if args.scadenziario_sources else None,
            scadenziario_rules=Path(args.scadenziario_rules) if args.scadenziario_rules else None,
            scadenziario_force=bool(args.scadenziario_force),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Scansionati: {res['total_scanned']} | Scartati L0: {res['discarded']} | Rilevati: {res['matched_or_notified']} | Non lette: {res['unread_total']}")
            for item in res.get("results") or []:
                t_inf = item.get("toast")
                if isinstance(t_inf, dict):
                    print(
                        f"Toast [event={item.get('event_id')}]: title={t_inf.get('title')!r} | "
                        f"body={t_inf.get('body')!r} | body2={t_inf.get('body2')!r} | ok={bool((t_inf.get('result') or {}).get('ok'))}"
                    )
        return 0

    if args.command == "run":
        if not args.dry_run:
            try:
                wakeup_adapter.ensure_watcher_project_config(user_root=u_root, dry_run=False)
            except Exception:
                pass
        return cmd_run(
            user_root=u_root,
            use_tray=args.tray,
            use_sidecar=args.sidecar,
            no_tray=args.no_tray,
            port=args.port,
            interval=args.interval,
            dry_run=args.dry_run,
            state_db=Path(args.state_db) if args.state_db else None,
            remote_telegram=bool(args.remote_telegram),
            bridge_state_dir=Path(args.bridge_state_dir) if args.bridge_state_dir else None,
            mock_eml_dir=Path(args.mock_eml_dir) if args.mock_eml_dir else None,
            ignore_presence=bool(args.ignore_presence),
        )

    if args.command == "status":
        db_p = Path(args.state_db) if args.state_db else get_default_state_db(u_root)
        store = WatcherStateStore(db_p)
        cfg = load_watcher_rules(get_rules_path(u_root))
        payload = {
            "ok": True,
            "user_root": str(u_root),
            "state_db": str(db_p),
            "unread_count": store.unread_count(),
            "wakeups_last_hour": store.wakeups_in_last_hour(),
            "max_wakeups_per_hour": cfg.get("max_wakeups_per_hour"),
            "rules_count": len(cfg.get("rules") or []),
            "enabled_rules": [r.get("id") for r in (cfg.get("rules") or []) if r.get("enabled", True)],
            "mute": get_mute_state(u_root, check_kv=True),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else str(payload))
        return 0

    if args.command == "events":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        evs = store.recent_events(unread_only=args.unread_only, limit=args.limit)
        payload = {"ok": True, "count": len(evs), "events": evs}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else str(payload))
        return 0

    if args.command == "ack":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        if args.target == "--all":
            cnt = store.mark_all_read()
            payload = {"ok": True, "marked_read": cnt, "unread_count": store.unread_count()}
        else:
            ok = store.mark_read(int(args.target))
            payload = {"ok": ok, "event_id": int(args.target), "unread_count": store.unread_count()}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else str(payload))
        return 0

    if args.command == "list-rules":
        cfg = load_watcher_rules(get_rules_path(u_root))
        rules_list = list(cfg.get("rules") or [])
        if args.custom_only:
            rules_list = [r for r in rules_list if str(r.get("origin") or "") == "custom"]
        payload = {
            "ok": True,
            "custom_rules_path": cfg.get("custom_rules_path"),
            "count": len(rules_list),
            "rules": rules_list,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else str(payload))
        return 0

    if args.command == "add-rule":
        def _csv(raw: str) -> Optional[List[str]]:
            items = [x.strip() for x in str(raw or "").split(",") if x.strip()]
            return items or None

        res = add_or_update_user_rule(
            rules_path=get_rules_path(u_root),
            rule_id=args.id,
            name=args.name,
            any_keywords=_csv(args.keywords),
            all_keywords=_csv(args.all_keywords),
            exclude_keywords=_csv(args.exclude_keywords),
            attachment_keywords=_csv(args.attachment_keywords),
            from_contains=_csv(args.from_contains),
            from_domains=_csv(args.from_domains),
            min_keyword_hits=args.min_hits,
            action=args.action,
            mode=args.mode,
            on_match=args.on_match,
            priority=args.priority,
            user_intent=args.intent,
            notification_title=args.notify_title,
            expires_at=args.expires,
            bypass_automated_filters=not bool(args.no_allow_automated),
            storage=args.storage,
            prompt_template=args.prompt,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Regola salvata ({res['storage']}): {args.id}")
        return 0

    if args.command == "remove-rule":
        res = remove_user_rule(get_rules_path(u_root), args.rule_id)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else f"Regola rimossa: {args.rule_id}")
        return 0

    if args.command == "toggle-rule":
        res = toggle_user_rule(get_rules_path(u_root), args.rule_id, enabled=(args.enabled == "true"))
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0

    if args.command == "doctor":
        res = wakeup_adapter.doctor()
        proj_info = wakeup_adapter.inspect_watcher_project(user_root=u_root)
        res["watcher_project"] = proj_info
        res["watcher_project_ok"] = bool(proj_info.get("ok"))
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0

    if args.command == "mute":
        cfg_now = load_watcher_rules(get_rules_path(u_root))
        tz_name = str(((cfg_now.get("proactive") or {}).get("timezone")) or "Europe/Rome")
        try:
            until_dt = _parse_mute_until(args.until, args.minutes, cfg_now)
        except ValueError as exc:
            err_out = {"ok": False, "error": str(exc)}
            print(json.dumps(err_out, ensure_ascii=False, indent=2) if args.json else str(err_out))
            return 1
        out = set_mute_state(
            u_root,
            until_dt=until_dt,
            reason=str(args.reason or ""),
            sync_kv=not bool(args.no_kv),
            tz_name=tz_name,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else f"Notifiche silenziate fino a {out['until_iso']}")
        return 0

    if args.command == "unmute":
        out = clear_mute_state(u_root, sync_kv=not bool(args.no_kv))
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else "Silenziamento disattivato.")
        return 0

    if args.command == "setup-project":
        pdir = Path(args.projects_dir).expanduser().resolve() if args.projects_dir else None
        out = wakeup_adapter.ensure_watcher_project_config(
            user_root=u_root,
            projects_dir=pdir,
            dry_run=bool(args.dry_run),
        )
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0 if out.get("ok") else 1

    if args.command == "apply-triage":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        p_ids = [int(x.strip()) for x in str(args.promote or "").split(",") if x.strip().isdigit()]
        d_ids = [int(x.strip()) for x in str(args.discard or "").split(",") if x.strip().isdigit()]
        s_ids = [int(x.strip()) for x in str(getattr(args, "spam", "") or "").split(",") if x.strip().isdigit()]
        g_lists = _parse_triage_groups_arg(str(getattr(args, "group", "") or ""))
        rules_path = get_rules_path(u_root)
        matched_rules_map: Dict[int, Dict[str, Any]] = {}
        if str(args.match_rule or "").strip():
            cfg_now = load_watcher_rules(rules_path)
            rules_by_id = {str(r.get("id") or ""): r for r in (cfg_now.get("rules") or [])}
            for pair in str(args.match_rule).split(","):
                pair = pair.strip()
                if ":" not in pair:
                    continue
                eid_s, rid_s = pair.split(":", 1)
                if eid_s.strip().isdigit() and rid_s.strip() in rules_by_id:
                    matched_rules_map[int(eid_s.strip())] = rules_by_id[rid_s.strip()]
        res = store.apply_triage_decision(
            p_ids,
            d_ids,
            matched_rules=matched_rules_map or None,
            groups=g_lists or None,
            spam_ids=s_ids or None,
        )
        spam_details: List[Dict[str, Any]] = []
        spam_reason_txt = str(getattr(args, "spam_reason", "") or "Spam commerciale rilevato dal triage AI")
        for sp_eid in s_ids:
            ev_sp = store.get_event(sp_eid)
            if ev_sp:
                sp_out = _apply_spam_block_to_event(
                    u_root,
                    store,
                    ev_sp,
                    source_stage="ai_triage",
                    reason=spam_reason_txt,
                    add_to_blacklist=True,
                    move_to_spam=True,
                    dry_run=False,
                )
                spam_details.append({"event_id": sp_eid, **sp_out})
        if spam_details:
            res["spam_details"] = spam_details
        consumed_rules: List[str] = []
        for eid_i, rule_obj in matched_rules_map.items():
            rid_s = str(rule_obj.get("id") or "")
            if str(rule_obj.get("origin") or "") == "custom" or str(rule_obj.get("mode") or "") == "one_shot":
                c_res = consume_rule_on_match(rules_path, rid_s)
                if c_res.get("consumed"):
                    consumed_rules.append(rid_s)
                    store.update_event_payload(eid_i, {"one_shot_consumed": True})
        if consumed_rules:
            res["consumed_rules"] = consumed_rules
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0

    if args.command == "memory-digest":
        only_ids = [x.strip() for x in str(getattr(args, "conv_id", "") or "").split(",") if x.strip()]
        res = run_memory_digest_batch(
            user_root=u_root,
            dry_run=bool(args.dry_run),
            force=bool(args.force),
            brain_dir=Path(args.brain_dir).expanduser().resolve() if args.brain_dir else None,
            only_conv_ids=only_ids or None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0 if res.get("ok") else 1

    if args.command == "auto-procedures-build":
        res = run_auto_procedure_builder_batch(
            user_root=u_root,
            dry_run=bool(args.dry_run),
            cluster_id=args.cluster_id,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0 if res.get("ok") else 1

    if args.command == "auto-optimize":
        res = run_auto_optimizer_batch(
            user_root=u_root,
            dry_run=bool(args.dry_run),
            force=bool(args.force),
            brain_dir=Path(args.brain_dir).expanduser().resolve() if args.brain_dir else None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else str(res))
        return 0 if res.get("ok") else 1

    if args.command == "complete-task":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        ev_id = int(args.event_id)
        ev = store.get_event(ev_id)
        deliverable = {
            "summary": str(args.summary or "").strip(),
            "detail": str(getattr(args, "detail", "") or "").strip(),
            "artifacts": [str(a).strip() for a in (args.artifact or []) if str(a).strip()],
            "draft_eml_path": str(args.draft_eml or "").strip(),
            "completed_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        store.update_event_payload(ev_id, {"deliverable": deliverable})
        store.update_wakeup_status(ev_id, "triggered")
        todo_updated = False
        if ev:
            pl = ev.get("payload") or {}
            sig = pl.get("signal") or {}
            meta = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
            t_id = str(meta.get("task_id") or meta.get("item_id") or pl.get("task_id") or "").strip()
            if t_id:
                todo_updated = _update_todo_on_task_complete(u_root, t_id, ev_id, deliverable)
        out = {"ok": True, "event_id": ev_id, "deliverable": deliverable, "todo_updated": todo_updated}
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0

    if args.command == "dismiss-event":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        ev_id = int(args.event_id)
        ev = store.get_event(ev_id)
        if not ev:
            out = {"ok": False, "error": f"Evento {ev_id} non trovato."}
            print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
            return 1
        kind = str(args.kind or "false_positive").strip().lower()
        reason = str(args.reason or "").strip()
        sp_info: Dict[str, Any] = {"blacklisted": False, "blacklist_pattern": "", "moved_to_spam": False}
        if kind == "commercial_spam":
            sp_info = _apply_spam_block_to_event(
                u_root,
                store,
                ev,
                source_stage="ai_auto",
                reason=reason or "Proposta commerciale / spam rilevato dall'AI",
                add_to_blacklist=not bool(args.no_blacklist),
                move_to_spam=not bool(args.no_move_spam),
                dry_run=False,
            )
        store.dismiss_event_ai(
            ev_id,
            kind=kind,
            reason=reason,
            blacklisted_pattern=str(sp_info.get("blacklist_pattern") or ""),
            moved_to_spam=bool(sp_info.get("moved_to_spam")),
        )
        out = {"ok": True, "event_id": ev_id, "kind": kind, "reason": reason, **sp_info}
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0

    if args.command == "blacklist-list":
        out = {"ok": True, **spam_blacklist.load_blacklist_data(u_root)}
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0

    if args.command == "blacklist-add":
        cfg_now = load_watcher_rules(get_rules_path(u_root))
        out = spam_blacklist.add_blacklist_entry(
            u_root,
            args.pattern,
            source="manual",
            reason=args.reason,
            scope=args.scope,
            own_domains=(cfg_now.get("email") or {}).get("own_domains") or [],
        )
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0 if out.get("ok") else 1

    if args.command == "blacklist-remove":
        out = spam_blacklist.remove_blacklist_entry(u_root, args.pattern, also_whitelist=bool(args.whitelist))
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0 if out.get("ok") else 1

    if args.command == "spam-log":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        rows = store.list_spam_quarantine(limit=int(args.limit or 40))
        out = {"ok": True, "count": len(rows), "items": rows}
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0

    if args.command == "spam-restore":
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        row = store.get_spam_quarantine(int(args.id))
        if not row:
            out = {"ok": False, "error": "Voce registro Spam non trovata."}
            print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
            return 1
        import email_tool as _et_rs  # type: ignore
        rs_res = _et_rs.restore_message_from_spam(
            message_id=str(row.get("message_id") or ""),
            uid=str(row.get("uid") or ""),
            source_folder=str(row.get("target_folder") or ""),
            target_folder=str(row.get("folder") or "INBOX"),
            account=str(row.get("account") or "").strip() or None,
            subject=str(row.get("subject") or ""),
            sender=str(row.get("sender") or ""),
        )
        if rs_res.get("ok"):
            store.mark_spam_quarantine_restored(int(args.id))
        else:
            store.mark_spam_quarantine_restored(int(args.id), error=str(rs_res.get("error") or ""))
        if args.whitelist:
            if row.get("blacklist_pattern"):
                spam_blacklist.remove_blacklist_entry(u_root, str(row["blacklist_pattern"]), also_whitelist=True)
            elif row.get("sender"):
                spam_blacklist.add_whitelist_entry(u_root, str(row["sender"]), note="Ripristinato da Spam")
        out = {"ok": bool(rs_res.get("ok")), "entry_id": int(args.id), **rs_res}
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0 if out.get("ok") else 1

    if args.command == "handle-toast-uri":
        import urllib.parse
        import urllib.request

        raw_uri = str(args.uri or "").strip()
        parsed = urllib.parse.urlsplit(raw_uri)
        action_host = str(parsed.netloc or parsed.path or "").strip("/").lower()
        qs = urllib.parse.parse_qs(parsed.query)
        raw_ev = (qs.get("event") or qs.get("event_id") or qs.get("id") or [""])[0]
        raw_mins = (qs.get("minutes") or [""])[0]
        if action_host == "agy-login":
            try:
                from tools import agy_login_gate as _alg

                out = _alg.launch_login_flow()
            except Exception as exc:
                out = {"ok": False, "error": str(exc)[:240]}
            print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
            return 0 if out.get("ok") else 1
        if action_host not in ("snooze", "ack", "read", "done") or not str(raw_ev).isdigit():
            out = {"ok": False, "error": "uri_non_valido", "uri": raw_uri}
            print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
            return 1
        ev_id_i = int(raw_ev)
        if action_host in ("ack", "read", "done"):
            if not args.no_http:
                ui_url = resolve_active_ui_url(u_root)
                if ui_url:
                    try:
                        req_body = json.dumps({"id": ev_id_i, "source": "toast"}).encode("utf-8")
                        req = urllib.request.Request(
                            f"{ui_url.rstrip('/')}/api/ack",
                            data=req_body,
                            headers={"Content-Type": "application/json; charset=utf-8"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=2.5) as resp:
                            resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
                            if isinstance(resp_data, dict) and resp_data.get("ok"):
                                print(json.dumps(resp_data, ensure_ascii=False, indent=2) if args.json else str(resp_data))
                                return 0
                    except Exception:
                        pass
            store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
            out = _ack_event_toast(
                u_root,
                store,
                ev_id_i,
                sync_kv=not args.no_http,
            )
            print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
            return 0 if out.get("ok") else 1
        mins_i = int(raw_mins) if str(raw_mins).isdigit() else None
        if not args.no_http:
            ui_url = resolve_active_ui_url(u_root)
            if ui_url:
                try:
                    req_body = json.dumps({"event_id": ev_id_i, "minutes": mins_i}).encode("utf-8")
                    req = urllib.request.Request(
                        f"{ui_url.rstrip('/')}/api/toast-snooze",
                        data=req_body,
                        headers={"Content-Type": "application/json; charset=utf-8"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=2.5) as resp:
                        resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
                        if isinstance(resp_data, dict) and resp_data.get("ok"):
                            print(json.dumps(resp_data, ensure_ascii=False, indent=2) if args.json else str(resp_data))
                            return 0
                except Exception:
                    pass
        store = WatcherStateStore(Path(args.state_db) if args.state_db else get_default_state_db(u_root))
        out = _snooze_event_toast(
            u_root,
            store,
            ev_id_i,
            minutes=mins_i,
            sync_kv=not args.no_http,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else str(out))
        return 0 if out.get("ok") else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
