#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/state_store.py
----------------------------
Persistenza SQLite deterministica per cursori IMAP (UIDVALIDITY, last_seen_uid),
eventi rilevati, stato lettura/badge tray e rate-limit dei wakeup AI.
"""

from __future__ import annotations

from contextlib import contextmanager
import datetime
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple


def now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def get_default_state_db(user_root: Path) -> Path:
    """Ritorna il percorso predefinito del database SQLite di stato del watcher."""
    try:
        import sys
        tools_dir = str(Path(__file__).resolve().parent.parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import workspace_paths  # type: ignore
        return workspace_paths.get_runtime_dir(user_root=user_root) / "watcher_state.sqlite"
    except Exception:
        return Path(user_root).expanduser().resolve() / "runtime" / "watcher_state.sqlite"


class WatcherStateStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS imap_cursors (
                    account TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    uidvalidity TEXT NOT NULL,
                    last_seen_uid INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (account, folder)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    account TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    message_id TEXT,
                    uid TEXT,
                    sender TEXT,
                    title TEXT NOT NULL,
                    rule_id TEXT,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'unread',
                    wakeup_status TEXT NOT NULL DEFAULT 'none',
                    launch_url TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source, account, external_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wakeup_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    backend TEXT NOT NULL,
                    rule_id TEXT,
                    title TEXT,
                    ok INTEGER NOT NULL,
                    dry_run INTEGER NOT NULL DEFAULT 0,
                    detail TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deferred_toasts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id INTEGER,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    body2 TEXT NOT NULL DEFAULT '',
                    launch_url TEXT NOT NULL DEFAULT '',
                    buttons_json TEXT NOT NULL DEFAULT '[]',
                    rule_id TEXT NOT NULL DEFAULT '',
                    flushed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    flushed_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS snoozed_toasts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    snooze_key TEXT NOT NULL UNIQUE,
                    event_id INTEGER,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL DEFAULT '',
                    body2 TEXT NOT NULL DEFAULT '',
                    launch_url TEXT NOT NULL DEFAULT '',
                    buttons_json TEXT NOT NULL DEFAULT '[]',
                    rule_id TEXT NOT NULL DEFAULT '',
                    due_at TEXT NOT NULL,
                    due_epoch REAL NOT NULL DEFAULT 0,
                    minutes INTEGER NOT NULL DEFAULT 10,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    fired_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS spam_quarantine (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account TEXT NOT NULL DEFAULT '',
                    folder TEXT NOT NULL DEFAULT 'INBOX',
                    target_folder TEXT NOT NULL DEFAULT 'Spam',
                    uid TEXT NOT NULL DEFAULT '',
                    message_id TEXT NOT NULL DEFAULT '',
                    sender TEXT NOT NULL DEFAULT '',
                    sender_name TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL DEFAULT '',
                    body_snippet TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    source_stage TEXT NOT NULL DEFAULT '',
                    blacklist_pattern TEXT NOT NULL DEFAULT '',
                    moved_ok INTEGER NOT NULL DEFAULT 1,
                    move_error TEXT NOT NULL DEFAULT '',
                    moved_at TEXT NOT NULL,
                    restored_at TEXT,
                    restore_error TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS calendar_seen_events (
                    event_id TEXT PRIMARY KEY,
                    start_iso TEXT NOT NULL,
                    end_iso TEXT NOT NULL,
                    color_key TEXT NOT NULL DEFAULT '',
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_events_status ON events(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_events_msgid ON events(message_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deferred_flushed ON deferred_toasts(flushed)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_snoozed_status_due ON snoozed_toasts(status, due_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_snoozed_event_status ON snoozed_toasts(event_id, status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_spam_quarantine_moved_at ON spam_quarantine(moved_at DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_spam_quarantine_msgid ON spam_quarantine(message_id)")
            conn.commit()

    def get_cursor(self, account: str, folder: str = "INBOX") -> Optional[Tuple[str, int]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT uidvalidity, last_seen_uid FROM imap_cursors WHERE account = ? AND folder = ?",
                (account, folder),
            ).fetchone()
            if not row:
                return None
            return str(row["uidvalidity"]), int(row["last_seen_uid"])

    def set_cursor(self, account: str, folder: str, uidvalidity: str, last_seen_uid: int) -> None:
        ts = now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO imap_cursors (account, folder, uidvalidity, last_seen_uid, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account, folder) DO UPDATE SET
                    uidvalidity = excluded.uidvalidity,
                    last_seen_uid = excluded.last_seen_uid,
                    updated_at = excluded.updated_at
                """,
                (account, folder, str(uidvalidity), int(last_seen_uid), ts),
            )
            conn.commit()

    def has_event(self, source: str, account: str, external_id: str, message_id: str = "") -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM events WHERE source = ? AND account = ? AND external_id = ?",
                (source, account, external_id),
            ).fetchone()
            if row:
                return True
            if message_id:
                row2 = conn.execute(
                    "SELECT 1 FROM events WHERE source = ? AND account = ? AND message_id = ?",
                    (source, account, message_id),
                ).fetchone()
                if row2:
                    return True
        return False

    def record_event(
        self,
        source: str,
        account: str,
        external_id: str,
        title: str,
        action: str,
        rule_id: str = "",
        message_id: str = "",
        uid: str = "",
        sender: str = "",
        status: str = "unread",
        wakeup_status: str = "none",
        launch_url: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, bool]:
        ts = now_iso()
        payload_str = json.dumps(payload or {}, ensure_ascii=False)
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM events WHERE source = ? AND account = ? AND external_id = ?",
                (source, account, external_id),
            ).fetchone()
            if existing:
                return int(existing["id"]), False
            if message_id:
                existing_mid = conn.execute(
                    "SELECT id FROM events WHERE source = ? AND account = ? AND message_id = ?",
                    (source, account, message_id),
                ).fetchone()
                if existing_mid:
                    return int(existing_mid["id"]), False

            cur = conn.execute(
                """
                INSERT INTO events (
                    source, account, external_id, message_id, uid, sender, title,
                    rule_id, action, status, wakeup_status, launch_url, payload_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source,
                    account,
                    external_id,
                    message_id,
                    uid,
                    sender,
                    title,
                    rule_id,
                    action,
                    status,
                    wakeup_status,
                    launch_url,
                    payload_str,
                    ts,
                    ts,
                ),
            )
            conn.commit()
            return int(cur.lastrowid), True

    def update_wakeup_status(self, event_id: int, wakeup_status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE events SET wakeup_status = ?, updated_at = ? WHERE id = ?",
                (wakeup_status, now_iso(), event_id),
            )
            conn.commit()

    def update_event_payload(self, event_id: int, patch: Dict[str, Any]) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM events WHERE id = ?",
                (event_id,),
            ).fetchone()
            if not row:
                return
            try:
                current = json.loads(row["payload_json"] or "{}")
                if not isinstance(current, dict):
                    current = {}
            except Exception:
                current = {}
            current.update(patch or {})
            conn.execute(
                "UPDATE events SET payload_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(current, ensure_ascii=False), now_iso(), event_id),
            )
            conn.commit()

    def mark_read(self, event_id: int) -> bool:
        ts = now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE events SET status = 'read', updated_at = ? WHERE id = ?",
                (ts, event_id),
            )
            conn.execute(
                "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE event_id = ? AND status = 'pending'",
                (ts, int(event_id)),
            )
            conn.execute(
                "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE event_id = ? AND flushed = 0",
                (ts, int(event_id)),
            )
            conn.commit()
            return cur.rowcount > 0

    def mark_all_read(self) -> int:
        ts = now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE events SET status = 'read', updated_at = ? WHERE status = 'unread'",
                (ts,),
            )
            conn.execute(
                "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE status = 'pending'",
                (ts,),
            )
            conn.execute(
                "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE flushed = 0",
                (ts,),
            )
            conn.commit()
            return int(cur.rowcount)

    def unread_count(self, include_snoozed: bool = False) -> int:
        with self._connect() as conn:
            if include_snoozed:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM events WHERE status = 'unread' AND action NOT IN ('discard', 'triage_queue', 'merged')"
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM events e
                    WHERE e.status = 'unread'
                      AND e.action NOT IN ('discard', 'triage_queue', 'merged')
                      AND NOT EXISTS (
                          SELECT 1 FROM snoozed_toasts s
                          WHERE s.event_id = e.id AND s.status = 'pending'
                      )
                    """
                ).fetchone()
            return int(row["c"]) if row else 0

    def recent_active_email_events(
        self,
        hours: int = 24,
        exclude_event_id: Optional[int] = None,
        limit: int = 12,
    ) -> List[Dict[str, Any]]:
        cutoff = (datetime.datetime.now() - datetime.timedelta(hours=max(1, int(hours)))).strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            if exclude_event_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE source = 'email'
                      AND action NOT IN ('discard', 'triage_queue', 'merged')
                      AND created_at >= ?
                      AND id != ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (cutoff, int(exclude_event_id), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE source = 'email'
                      AND action NOT IN ('discard', 'triage_queue', 'merged')
                      AND created_at >= ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (cutoff, int(limit)),
                ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json", "{}"))
                except Exception:
                    d["payload"] = {}
                out.append(d)
            return out

    def merge_related_events(self, primary_id: int, secondary_ids: List[int]) -> List[int]:
        """Accorpa 1+ eventi secondari nell'evento principale (payload.related_events) marcandoli 'merged'/'read'."""
        p_id = int(primary_id)
        sec_clean: List[int] = []
        for s in secondary_ids or []:
            try:
                si = int(s)
            except (TypeError, ValueError):
                continue
            if si != p_id and si not in sec_clean:
                sec_clean.append(si)
        if not sec_clean:
            return []
        ts = now_iso()
        merged_ids: List[int] = []
        with self._connect() as conn:
            p_row = conn.execute("SELECT id, payload_json FROM events WHERE id = ?", (p_id,)).fetchone()
            if not p_row:
                return []
            try:
                p_payload = json.loads(p_row["payload_json"] or "{}")
                if not isinstance(p_payload, dict):
                    p_payload = {}
            except Exception:
                p_payload = {}
            existing_rel = p_payload.get("related_events")
            related_list: List[Dict[str, Any]] = list(existing_rel) if isinstance(existing_rel, list) else []
            existing_rel_ids = {int(item.get("event_id") or 0) for item in related_list if isinstance(item, dict)}

            for sid in sec_clean:
                s_row = conn.execute(
                    "SELECT id, account, uid, sender, title, message_id, created_at, payload_json FROM events WHERE id = ?",
                    (sid,),
                ).fetchone()
                if not s_row:
                    continue
                try:
                    s_payload = json.loads(s_row["payload_json"] or "{}")
                    if not isinstance(s_payload, dict):
                        s_payload = {}
                except Exception:
                    s_payload = {}
                s_sig = s_payload.get("signal") if isinstance(s_payload.get("signal"), dict) else {}
                if sid not in existing_rel_ids:
                    related_list.append(
                        {
                            "event_id": sid,
                            "uid": str(s_row["uid"] or s_sig.get("uid") or ""),
                            "account": str(s_row["account"] or s_sig.get("account") or ""),
                            "sender": str(s_row["sender"] or s_sig.get("sender") or ""),
                            "sender_name": str(s_sig.get("sender_name") or s_row["sender"] or ""),
                            "subject": str(s_sig.get("subject") or s_row["title"] or ""),
                            "body_snippet": str(s_sig.get("body_snippet") or "")[:600],
                            "message_id": str(s_row["message_id"] or s_sig.get("message_id") or ""),
                            "source_path": str(s_sig.get("source_path") or ""),
                            "created_at": str(s_row["created_at"] or ""),
                        }
                    )
                    existing_rel_ids.add(sid)
                s_payload["merged_into_event_id"] = p_id
                conn.execute(
                    "UPDATE events SET action = 'merged', status = 'read', wakeup_status = 'merged', payload_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(s_payload, ensure_ascii=False), ts, sid),
                )
                conn.execute(
                    "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE event_id = ? AND flushed = 0",
                    (ts, sid),
                )
                conn.execute(
                    "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE event_id = ? AND status = 'pending'",
                    (ts, sid),
                )
                merged_ids.append(sid)

            if merged_ids:
                p_payload["related_events"] = related_list
                grouped_ids = [p_id] + [int(item.get("event_id") or 0) for item in related_list if int(item.get("event_id") or 0) > 0]
                p_payload["grouped_event_ids"] = grouped_ids
                conn.execute(
                    "UPDATE events SET payload_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(p_payload, ensure_ascii=False), ts, p_id),
                )
            conn.commit()
        return merged_ids

    def dismiss_event(self, event_id: int) -> bool:
        ts = now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE events SET action = 'discard', status = 'read', wakeup_status = 'dismissed', updated_at = ? WHERE id = ?",
                (ts, int(event_id)),
            )
            conn.execute(
                "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE event_id = ? AND status = 'pending'",
                (ts, int(event_id)),
            )
            conn.execute(
                "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE event_id = ? AND flushed = 0",
                (ts, int(event_id)),
            )
            conn.commit()
            return cur.rowcount > 0

    def triage_pending_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM events WHERE action = 'triage_queue' AND wakeup_status = 'triage_pending'"
            ).fetchone()
            return int(row["c"]) if row else 0

    def pending_triage_events(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE action = 'triage_queue' AND wakeup_status = 'triage_pending' ORDER BY id ASC LIMIT ?",
                (int(limit),),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json", "{}"))
                except Exception:
                    d["payload"] = {}
                out.append(d)
            return out

    def apply_triage_decision(
        self,
        promote_ids: List[int],
        discard_ids: List[int],
        matched_rules: Optional[Dict[int, Dict[str, Any]]] = None,
        groups: Optional[List[List[int]]] = None,
        spam_ids: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        ts = now_iso()
        promoted: List[int] = []
        discarded: List[int] = []
        spam_blocked: List[int] = []
        matched_out: Dict[str, str] = {}
        merged_map: Dict[str, List[int]] = {}
        matched_map: Dict[int, Dict[str, Any]] = {}
        if isinstance(matched_rules, dict):
            for k, v in matched_rules.items():
                try:
                    eid_k = int(k)
                except (TypeError, ValueError):
                    continue
                if isinstance(v, dict):
                    matched_map[eid_k] = v

        # Normalizza gruppi multi-email: [primary_id, sec1, sec2, ...]
        group_secondaries: Dict[int, List[int]] = {}
        all_secondary_set = set()
        for grp in groups or []:
            if not isinstance(grp, (list, tuple)):
                continue
            clean_g: List[int] = []
            for item in grp:
                try:
                    gi = int(item)
                except (TypeError, ValueError):
                    continue
                if gi not in clean_g:
                    clean_g.append(gi)
            if len(clean_g) >= 2:
                prim = clean_g[0]
                secs = [x for x in clean_g[1:] if x != prim and x not in all_secondary_set]
                if secs:
                    group_secondaries.setdefault(prim, []).extend(secs)
                    all_secondary_set.update(secs)

        all_promote: List[int] = []
        for eid in list(group_secondaries.keys()) + list(promote_ids or []) + list(matched_map.keys()):
            eid_i = int(eid)
            if eid_i in all_secondary_set:
                continue
            if eid_i not in all_promote:
                all_promote.append(eid_i)

        # Prima accorpa eventuali email secondarie nei rispettivi eventi principali
        for prim_id, sec_ids in group_secondaries.items():
            actually_merged = self.merge_related_events(prim_id, sec_ids)
            if actually_merged:
                merged_map[str(prim_id)] = actually_merged

        spam_set = {int(x) for x in (spam_ids or [])}
        with self._connect() as conn:
            for eid in spam_ids or []:
                if int(eid) in all_secondary_set:
                    continue
                cur = conn.execute(
                    "UPDATE events SET action = 'discard', status = 'read', wakeup_status = 'triage_spam_blocked', updated_at = ? WHERE id = ?",
                    (ts, int(eid)),
                )
                if cur.rowcount > 0:
                    spam_blocked.append(int(eid))

            for eid in discard_ids or []:
                if int(eid) in all_secondary_set or int(eid) in spam_set:
                    continue
                cur = conn.execute(
                    "UPDATE events SET action = 'discard', status = 'read', wakeup_status = 'triage_discarded', updated_at = ? WHERE id = ?",
                    (ts, int(eid)),
                )
                if cur.rowcount > 0:
                    discarded.append(int(eid))

            for eid in all_promote:
                row = conn.execute("SELECT id, sender, title, account, uid, payload_json FROM events WHERE id = ?", (int(eid),)).fetchone()
                if not row:
                    continue
                try:
                    payload = json.loads(row["payload_json"] or "{}")
                    if not isinstance(payload, dict):
                        payload = {}
                except Exception:
                    payload = {}
                sig = payload.get("signal") or {}
                src_path = str(sig.get("source_path") or "")
                subj = str(sig.get("subject") or row["title"] or "")
                sender = str(sig.get("sender") or row["sender"] or "")
                sender_name = str(sig.get("sender_name") or sender)
                rel_events = payload.get("related_events") if isinstance(payload.get("related_events"), list) else []

                rule = matched_map.get(int(eid))
                if rule:
                    r_id = str(rule.get("id") or "custom_triage")
                    r_name = str(rule.get("name") or r_id)
                    r_action = str(rule.get("action") or "notify_only")
                    r_origin = str(rule.get("origin") or "custom")
                    r_mode = str(rule.get("mode") or "recurring")
                    r_notif_title = str(rule.get("notification_title") or "")
                    tpl = str(rule.get("prompt_template") or "")
                    if tpl:
                        try:
                            rendered_prompt = tpl.format(
                                sender=sender,
                                sender_name=sender_name,
                                subject=subj,
                                account=str(row["account"] or ""),
                                uid=str(row["uid"] or ""),
                                source_path=src_path,
                                title=str(row["title"] or subj),
                            )
                        except Exception:
                            rendered_prompt = tpl
                        payload["prompt"] = rendered_prompt
                    payload["rule_name"] = r_name
                    payload["rule_origin"] = r_origin
                    payload["rule_mode"] = r_mode
                    if r_notif_title:
                        payload["notification_title"] = r_notif_title
                    payload["matched_via_ai_triage"] = True
                    w_status = "pending" if r_action == "notify_and_wakeup" else "none"
                    conn.execute(
                        "UPDATE events SET action = ?, rule_id = ?, status = 'unread', wakeup_status = ?, payload_json = ?, updated_at = ? WHERE id = ?",
                        (r_action, r_id, w_status, json.dumps(payload, ensure_ascii=False), ts, int(eid)),
                    )
                    matched_out[str(eid)] = r_id
                else:
                    if not payload.get("prompt"):
                        rel_block = ""
                        if rel_events:
                            rel_lines = [
                                "\nEMAIL COLLEGATE ACCORPATE NELLA STESSA PRATICA (anche da indirizzi diversi — "
                                "analizzale TUTTE insieme e prepara UNA SOLA bozza di risposta cumulativa unificata, MAI più bozze separate):"
                            ]
                            for re_it in rel_events:
                                if not isinstance(re_it, dict):
                                    continue
                                rel_lines.append(
                                    f"- Evento #{re_it.get('event_id')} | Da: {re_it.get('sender_name') or re_it.get('sender')} <{re_it.get('sender')}> | "
                                    f"Oggetto: '{re_it.get('subject')}' | account={re_it.get('account')} uid={re_it.get('uid')} | "
                                    f"Estratto: {str(re_it.get('body_snippet') or '')[:260].replace(chr(10), ' ')}"
                                )
                            rel_block = "\n".join(rel_lines)
                        payload["prompt"] = (
                            "MODALITA UTILIZZATORE — ESECUZIONE DIRETTA IMMEDIATA (DEROGA DI PROGETTO): "
                            "esegui TUTTO direttamente senza MAI chiamare invoke_subagent e senza messaggi intermedi.\n"
                            "Leggi Skills/SKILL_PREVENTIVI_COWORKING.md (o SKILL_EMAIL_COWORKING.md se non e' un preventivo) "
                            f"e elabora la richiesta promossa dalla cernita periodica ({sender} - '{subj}', account={row['account']}, "
                            f"uid={row['uid']}, source_path={src_path}). Prepara bozza sicura (MAI inviare senza conferma)."
                            f"{rel_block}"
                        )
                    conn.execute(
                        "UPDATE events SET action = 'notify_and_wakeup', rule_id = 'triage_promoted', status = 'unread', wakeup_status = 'pending', payload_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(payload, ensure_ascii=False), ts, int(eid)),
                    )
                promoted.append(int(eid))
            conn.commit()
        return {
            "ok": True,
            "promoted": promoted,
            "discarded": discarded,
            "spam_blocked": spam_blocked,
            "matched_rules": matched_out,
            "merged": merged_map,
        }

    def dismiss_event_ai(
        self,
        event_id: int,
        kind: str = "false_positive",
        reason: str = "",
        *,
        blacklisted_pattern: str = "",
        moved_to_spam: bool = False,
    ) -> bool:
        ts = now_iso()
        clean_kind = str(kind or "false_positive").strip().lower()
        w_status = "ai_spam_blocked" if clean_kind == "commercial_spam" else "ai_discarded"
        with self._connect() as conn:
            row = conn.execute("SELECT payload_json FROM events WHERE id = ?", (int(event_id),)).fetchone()
            if not row:
                return False
            try:
                payload = json.loads(row["payload_json"] or "{}")
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                payload = {}
            payload.update(
                {
                    "dismissed_at": ts,
                    "ai_discard_kind": clean_kind,
                    "ai_discard_reason": str(reason or "").strip()[:400],
                    "blacklisted_pattern": str(blacklisted_pattern or "").strip(),
                    "moved_to_spam": bool(moved_to_spam),
                }
            )
            cur = conn.execute(
                "UPDATE events SET action = 'discard', status = 'read', wakeup_status = ?, payload_json = ?, updated_at = ? WHERE id = ?",
                (w_status, json.dumps(payload, ensure_ascii=False), ts, int(event_id)),
            )
            conn.execute(
                "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE event_id = ? AND status = 'pending'",
                (ts, int(event_id)),
            )
            conn.execute(
                "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE event_id = ? AND flushed = 0",
                (ts, int(event_id)),
            )
            conn.commit()
            return cur.rowcount > 0

    def record_spam_quarantine(
        self,
        *,
        account: str = "",
        folder: str = "INBOX",
        target_folder: str = "Spam",
        uid: str = "",
        message_id: str = "",
        sender: str = "",
        sender_name: str = "",
        subject: str = "",
        body_snippet: str = "",
        reason: str = "",
        source_stage: str = "",
        blacklist_pattern: str = "",
        moved_ok: bool = True,
        move_error: str = "",
    ) -> int:
        ts = now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO spam_quarantine (
                    account, folder, target_folder, uid, message_id, sender, sender_name,
                    subject, body_snippet, reason, source_stage, blacklist_pattern,
                    moved_ok, move_error, moved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(account or ""),
                    str(folder or "INBOX"),
                    str(target_folder or "Spam"),
                    str(uid or ""),
                    str(message_id or ""),
                    str(sender or ""),
                    str(sender_name or ""),
                    str(subject or "")[:240],
                    str(body_snippet or "")[:400],
                    str(reason or "")[:240],
                    str(source_stage or ""),
                    str(blacklist_pattern or ""),
                    1 if moved_ok else 0,
                    str(move_error or "")[:240],
                    ts,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def list_spam_quarantine(self, limit: int = 80, include_restored: bool = True) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if include_restored:
                rows = conn.execute(
                    "SELECT * FROM spam_quarantine ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM spam_quarantine WHERE restored_at IS NULL ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["moved_ok"] = bool(d.get("moved_ok"))
                out.append(d)
            return out

    def get_spam_quarantine(self, entry_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM spam_quarantine WHERE id = ?", (int(entry_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["moved_ok"] = bool(d.get("moved_ok"))
            return d

    def mark_spam_quarantine_restored(self, entry_id: int, error: str = "") -> bool:
        ts = now_iso()
        with self._connect() as conn:
            if error:
                cur = conn.execute(
                    "UPDATE spam_quarantine SET restore_error = ? WHERE id = ?",
                    (str(error)[:240], int(entry_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE spam_quarantine SET restored_at = ?, restore_error = '' WHERE id = ?",
                    (ts, int(entry_id)),
                )
            conn.commit()
            return cur.rowcount > 0

    def pending_retry_events(self, limit: int = 30) -> List[Dict[str, Any]]:
        """Eventi notify_and_wakeup in attesa di connessione, retry o ripresa dopo riavvio."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE action = 'notify_and_wakeup'
                  AND wakeup_status IN ('deferred_offline', 'retry_pending', 'pending')
                ORDER BY id ASC LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json", "{}"))
                except Exception:
                    d["payload"] = {}
                out.append(d)
            return out

    def recent_events(self, unread_only: bool = False, limit: int = 20) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if unread_only:
                rows = conn.execute(
                    "SELECT * FROM events WHERE status = 'unread' ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM events ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json", "{}"))
                except Exception:
                    d["payload"] = {}
                out.append(d)
            return out

    def wakeups_in_last_hour(self) -> int:
        cutoff = (datetime.datetime.now() - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM wakeup_log WHERE created_at >= ? AND dry_run = 0 AND ok = 1",
                (cutoff,),
            ).fetchone()
            return int(row["c"]) if row else 0

    def record_wakeup(self, backend: str, rule_id: str, title: str, ok: bool, dry_run: bool, detail: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO wakeup_log (backend, rule_id, title, ok, dry_run, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (backend, rule_id, title, 1 if ok else 0, 1 if dry_run else 0, detail[:1000], now_iso()),
            )
            conn.commit()

    def get_event(self, event_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM events WHERE id = ?", (int(event_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["payload"] = json.loads(d.pop("payload_json", "{}"))
            except Exception:
                d["payload"] = {}
            return d

    def enqueue_deferred_toast(
        self,
        event_id: Optional[int],
        title: str,
        body: str = "",
        body2: str = "",
        launch_url: str = "",
        buttons: Optional[List[Dict[str, Any]]] = None,
        rule_id: str = "",
    ) -> int:
        buttons_str = json.dumps(buttons or [], ensure_ascii=False)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO deferred_toasts (
                    event_id, title, body, body2, launch_url, buttons_json, rule_id, flushed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    int(event_id) if event_id is not None else None,
                    str(title or ""),
                    str(body or ""),
                    str(body2 or ""),
                    str(launch_url or ""),
                    buttons_str,
                    str(rule_id or ""),
                    now_iso(),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def pending_deferred_toasts(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM deferred_toasts WHERE flushed = 0 ORDER BY id ASC"
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["buttons"] = json.loads(d.pop("buttons_json", "[]"))
                except Exception:
                    d["buttons"] = []
                out.append(d)
            return out

    def mark_deferred_toasts_flushed(self, ids: List[int]) -> int:
        clean_ids = [int(x) for x in (ids or [])]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        ts = now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE id IN ({placeholders}) AND flushed = 0",
                [ts] + clean_ids,
            )
            conn.commit()
            return int(cur.rowcount)

    def cancel_deferred_toasts_for_event(self, event_id: int) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE event_id = ? AND flushed = 0",
                (now_iso(), int(event_id)),
            )
            conn.commit()
            return int(cur.rowcount)

    def cancel_all_pending_deferred_toasts(self) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE deferred_toasts SET flushed = 1, flushed_at = ? WHERE flushed = 0",
                (now_iso(),),
            )
            conn.commit()
            return int(cur.rowcount)

    def proactive_toasts_today(self) -> int:
        today_start = datetime.date.today().strftime("%Y-%m-%dT00:00:00")
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS c FROM events
                WHERE source IN ('scheduled_task', 'calendar', 'proactive_digest', 'stale_followup')
                  AND action != 'discard'
                  AND created_at >= ?
                """,
                (today_start,),
            ).fetchone()
            return int(row["c"]) if row else 0

    def schedule_toast_snooze(
        self,
        event_id: Optional[int],
        title: str,
        body: str = "",
        body2: str = "",
        launch_url: str = "",
        buttons: Optional[List[Dict[str, Any]]] = None,
        rule_id: str = "",
        minutes: int = 10,
        due_at: Optional[str] = None,
        due_epoch: Optional[float] = None,
        snooze_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Registra uno snooze per una notifica Toast lasciando l'evento 'unread' ma nascondendolo dal badge attivo fino a scadenza."""
        clean_mins = max(1, min(240, int(minutes or 10)))
        now_dt = datetime.datetime.now()
        now_ep = time.time()
        resolved_due_at = str(due_at or "").strip() or (now_dt + datetime.timedelta(minutes=clean_mins)).strftime("%Y-%m-%dT%H:%M:%S")
        resolved_due_ep = float(due_epoch) if due_epoch is not None else (now_ep + clean_mins * 60.0)
        ts = now_dt.strftime("%Y-%m-%dT%H:%M:%S")
        ev_id_i = int(event_id) if event_id is not None else None
        key = str(snooze_key or "").strip() or f"ev_{ev_id_i or 0}_{int(resolved_due_ep * 1000)}"
        buttons_str = json.dumps(buttons or [], ensure_ascii=False)
        with self._connect() as conn:
            if ev_id_i is not None:
                conn.execute(
                    "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE event_id = ? AND status = 'pending'",
                    (ts, ev_id_i),
                )
            cur = conn.execute(
                """
                INSERT INTO snoozed_toasts (
                    snooze_key, event_id, title, body, body2, launch_url, buttons_json,
                    rule_id, due_at, due_epoch, minutes, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                ON CONFLICT(snooze_key) DO UPDATE SET
                    title = excluded.title,
                    body = excluded.body,
                    body2 = excluded.body2,
                    launch_url = excluded.launch_url,
                    buttons_json = excluded.buttons_json,
                    rule_id = excluded.rule_id,
                    due_at = excluded.due_at,
                    due_epoch = excluded.due_epoch,
                    minutes = excluded.minutes,
                    status = 'pending',
                    fired_at = NULL
                """,
                (
                    key,
                    ev_id_i,
                    str(title or "Avviso Back-Office"),
                    str(body or ""),
                    str(body2 or ""),
                    str(launch_url or ""),
                    buttons_str,
                    str(rule_id or ""),
                    resolved_due_at,
                    resolved_due_ep,
                    clean_mins,
                    ts,
                ),
            )
            conn.commit()
            sid = int(cur.lastrowid or 0)
        return {
            "id": sid,
            "snooze_key": key,
            "event_id": ev_id_i,
            "title": str(title or "Avviso Back-Office"),
            "body": str(body or ""),
            "body2": str(body2 or ""),
            "launch_url": str(launch_url or ""),
            "buttons": list(buttons or []),
            "rule_id": str(rule_id or ""),
            "due_at": resolved_due_at,
            "due_epoch": resolved_due_ep,
            "minutes": clean_mins,
            "status": "pending",
        }

    def due_snoozed_toasts(
        self,
        now_iso_str: Optional[str] = None,
        now_epoch: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        iso_lim = str(now_iso_str or now_iso())
        ep_lim = float(now_epoch) if now_epoch is not None else time.time()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM snoozed_toasts
                WHERE status = 'pending'
                  AND ((due_epoch > 0 AND due_epoch <= ?) OR (due_epoch <= 0 AND due_at <= ?))
                ORDER BY due_epoch ASC, due_at ASC, id ASC
                """,
                (ep_lim, iso_lim),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["buttons"] = json.loads(d.pop("buttons_json", "[]"))
                except Exception:
                    d["buttons"] = []
                out.append(d)
            return out

    def pending_snoozed_toasts(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM snoozed_toasts WHERE status = 'pending' ORDER BY due_epoch ASC, due_at ASC, id ASC"
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["buttons"] = json.loads(d.pop("buttons_json", "[]"))
                except Exception:
                    d["buttons"] = []
                out.append(d)
            return out

    def mark_snoozed_toast_status(self, snooze_id: int, status: str) -> bool:
        clean_st = str(status or "fired").strip().lower()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE snoozed_toasts SET status = ?, fired_at = ? WHERE id = ?",
                (clean_st, now_iso(), int(snooze_id)),
            )
            conn.commit()
            return cur.rowcount > 0

    def cancel_snoozed_toasts_for_event(self, event_id: int) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE event_id = ? AND status = 'pending'",
                (now_iso(), int(event_id)),
            )
            conn.commit()
            return int(cur.rowcount)

    def cancel_all_pending_snoozed_toasts(self) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE snoozed_toasts SET status = 'cancelled', fired_at = ? WHERE status = 'pending'",
                (now_iso(),),
            )
            conn.commit()
            return int(cur.rowcount)

    def get_seen_calendar_events(self) -> Dict[str, Tuple[str, str]]:
        """Restituisce mappa event_id -> (start_iso, end_iso) degli eventi calendario già osservati."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT event_id, start_iso, end_iso FROM calendar_seen_events"
            ).fetchall()
            return {
                str(r["event_id"]): (str(r["start_iso"]), str(r["end_iso"]))
                for r in rows
            }

    def upsert_seen_calendar_events(
        self,
        rows: List[Tuple[str, str, str, str]],
        prune_days: int = 21,
    ) -> None:
        """Aggiorna la baseline degli eventi calendario osservati (event_id, start_iso, end_iso, color_key)."""
        ts = now_iso()
        cutoff = (datetime.datetime.now() - datetime.timedelta(days=max(1, int(prune_days or 21)))).strftime("%Y-%m-%dT%H:%M:%S")
        with self._connect() as conn:
            for ev_id, start_iso, end_iso, color_key in rows or []:
                conn.execute(
                    """
                    INSERT INTO calendar_seen_events (event_id, start_iso, end_iso, color_key, first_seen_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(event_id) DO UPDATE SET
                        start_iso = excluded.start_iso,
                        end_iso = excluded.end_iso,
                        color_key = excluded.color_key,
                        last_seen_at = excluded.last_seen_at
                    """,
                    (str(ev_id), str(start_iso), str(end_iso), str(color_key), ts, ts),
                )
            conn.execute(
                "DELETE FROM calendar_seen_events WHERE last_seen_at < ?",
                (cutoff,),
            )
            conn.commit()
