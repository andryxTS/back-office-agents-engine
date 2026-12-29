#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for invisible multi-PC watcher coordination."""

from __future__ import annotations

import datetime
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
WATCHER_DIR = ENGINE_ROOT / "tools" / "watcher"
for _p in (str(ENGINE_ROOT), str(WATCHER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import backoffice_watcher as bw  # noqa: E402
import device_activity  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402


def _iso_from_ms(ms: float) -> str:
    return datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def test_machine_identity_persistence() -> None:
    with tempfile.TemporaryDirectory() as td:
        ur = Path(td)
        id1 = device_activity.get_or_create_machine_identity(ur)
        id2 = device_activity.get_or_create_machine_identity(ur)
        assert id1["device_id"] == id2["device_id"]
        assert (ur / "runtime" / "machine_id.json").is_file()


def test_os_activity_snapshot_shape() -> None:
    snap = device_activity.get_os_activity_snapshot()
    assert isinstance(snap["idle_sec"], int) and snap["idle_sec"] >= 0
    assert isinstance(snap["session_locked"], bool)
    assert isinstance(snap["last_active_ms"], int) and snap["last_active_ms"] > 0
    assert isinstance(snap["active"], bool)


def test_evaluate_local_pc_arbitration_parity() -> None:
    t0 = 1_700_000_000_000

    # Vacant acquire
    r1 = bw.evaluate_local_pc_arbitration(
        None,
        {"device_id": "pc_a", "host": "PC-A", "idle_sec": 2, "session_locked": False, "last_active_ms": t0 - 2000},
        now_ms=t0,
    )
    assert r1["is_leader"] is True and r1["fencing_token"] == 1 and r1["handoff_reason"] == "acquired_vacant"

    inc_rec = {
        "device_id": "pc_a",
        "host": "PC-A",
        "idle_sec": 2,
        "session_locked": False,
        "last_active_ms": t0 - 2000,
        "fencing_token": 1,
        "leader_since_ms": t0,
        "updated_at": _iso_from_ms(t0),
        "expires_at": _iso_from_ms(t0 + 600_000),
        "released": False,
    }

    # Same device renew
    r_ren = bw.evaluate_local_pc_arbitration(
        inc_rec,
        {"device_id": "pc_a", "host": "PC-A", "idle_sec": 1, "session_locked": False, "last_active_ms": t0 + 4000},
        now_ms=t0 + 5000,
    )
    assert r_ren["is_leader"] is True and r_ren["fencing_token"] == 1 and r_ren["handoff_reason"] == "renewed"

    # Anti-flapping inside min-hold (20s)
    r_hold = bw.evaluate_local_pc_arbitration(
        inc_rec,
        {"device_id": "pc_b", "host": "PC-B", "idle_sec": 0, "session_locked": False, "last_active_ms": t0 + 10_000},
        now_ms=t0 + 10_000,
    )
    assert r_hold["is_leader"] is False and r_hold["leader_device_id"] == "pc_a"

    # After min-hold with >15s hysteresis -> takeover
    r_take = bw.evaluate_local_pc_arbitration(
        inc_rec,
        {"device_id": "pc_b", "host": "PC-B", "idle_sec": 0, "session_locked": False, "last_active_ms": t0 + 25_000},
        now_ms=t0 + 25_000,
    )
    assert r_take["is_leader"] is True and r_take["fencing_token"] == 2 and r_take["handoff_reason"] == "challenger_more_recent_activity"

    # Overnight both idle -> retain incumbent
    r_idle = bw.evaluate_local_pc_arbitration(
        inc_rec,
        {"device_id": "pc_b", "host": "PC-B", "idle_sec": 600, "session_locked": False, "last_active_ms": t0 - 500_000},
        now_ms=t0 + 120_000,
    )
    assert r_idle["is_leader"] is False and r_idle["leader_device_id"] == "pc_a"

    # Locked incumbent -> active challenger steals immediately
    locked_inc = {**inc_rec, "session_locked": True}
    r_lock = bw.evaluate_local_pc_arbitration(
        locked_inc,
        {"device_id": "pc_b", "host": "PC-B", "idle_sec": 0, "session_locked": False, "last_active_ms": t0 + 1000},
        now_ms=t0 + 1000,
    )
    assert r_lock["is_leader"] is True and r_lock["handoff_reason"] == "incumbent_idle_or_locked"


def test_negotiate_leadership_v2_and_standalone_and_error() -> None:
    ident = {"device_id": "pc_a", "hostname": "PC-A"}
    act = {"idle_sec": 1, "session_locked": False, "last_active_ms": 1_700_000_000_000}

    # Standalone (no bridge) -> always leader
    with mock.patch("email_tool.bridge_presence_heartbeat", return_value={"ok": False, "configured": False, "kv_configured": False}):
        res = bw._negotiate_local_pc_leadership(ident, act, 600, {"host": "PC-A"}, current_is_leader=True)
        assert res["ok"] is True and res["is_leader"] is True and res["mode"] == "standalone"

    # Network error retains previous leadership state
    with mock.patch("email_tool.bridge_presence_heartbeat", return_value={"ok": False, "configured": True, "kv_configured": False, "error": "timeout"}):
        res_err = bw._negotiate_local_pc_leadership(ident, act, 600, {"host": "PC-A"}, current_is_leader=False)
        assert res_err["ok"] is False and res_err["is_leader"] is False
    with mock.patch("email_tool.bridge_presence_heartbeat", return_value={"ok": False, "configured": True, "kv_configured": True, "error": "timeout"}):
        res_err2 = bw._negotiate_local_pc_leadership(ident, act, 600, {"host": "PC-A"}, current_is_leader=True)
        assert res_err2["ok"] is False and res_err2["is_leader"] is True and res_err2["kept_previous"] is True

    # Worker v2.5.0 atomic standby verdict
    with mock.patch(
        "email_tool.bridge_presence_heartbeat",
        return_value={
            "ok": True,
            "configured": True,
            "kv_configured": True,
            "protocol_version": 2,
            "is_leader": False,
            "leader_device_id": "pc_b",
            "leader_host": "PC-B",
            "fencing_token": 7,
            "handoff_reason": "incumbent_retained",
        },
    ):
        res_v2 = bw._negotiate_local_pc_leadership(ident, act, 600, {"host": "PC-A"}, current_is_leader=True)
        assert res_v2["is_leader"] is False and res_v2["leader_device_id"] == "pc_b" and res_v2["mode"] == "worker_v2_atomic"


def test_legacy_worker_kv_fallback_and_release_protection() -> None:
    kv_store: dict = {}

    def _kv_get(key: str, timeout: int = 5):
        return {"ok": True, "found": key in kv_store, "value": kv_store.get(key)}

    def _kv_put(key: str, value, ttl_sec: int = 3600, timeout: int = 5):
        kv_store[key] = value
        return {"ok": True}

    legacy_hb = {"ok": True, "configured": True, "kv_configured": True, "owner": "local_pc"}
    with mock.patch("email_tool.bridge_presence_heartbeat", return_value=legacy_hb), \
         mock.patch("email_tool.bridge_kv_get", side_effect=_kv_get), \
         mock.patch("email_tool.bridge_kv_put", side_effect=_kv_put):
        now_ms = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)
        res_a = bw._negotiate_local_pc_leadership(
            {"device_id": "pc_a", "hostname": "PC-A"},
            {"idle_sec": 1, "session_locked": False, "last_active_ms": now_ms - 1000},
            600,
            {"host": "PC-A"},
        )
        assert res_a["is_leader"] is True and res_a["mode"] == "legacy_kv_fallback"

        # Second PC slightly active inside min-hold stays standby
        res_b = bw._negotiate_local_pc_leadership(
            {"device_id": "pc_b", "hostname": "PC-B"},
            {"idle_sec": 0, "session_locked": False, "last_active_ms": now_ms},
            600,
            {"host": "PC-B"},
        )
        assert res_b["is_leader"] is False and res_b["leader_device_id"] == "pc_a"

    # Cross-PC release protection in legacy mode
    with mock.patch("email_tool.bridge_kv_get", side_effect=_kv_get), \
         mock.patch("email_tool.bridge_kv_put", side_effect=_kv_put), \
         mock.patch("email_tool.bridge_presence_release") as m_rel:
        rel_standby = bw._release_local_pc_leadership(
            {"device_id": "pc_b", "hostname": "PC-B"},
            {"host": "PC-B"},
            current_is_leader=False,
            protocol_version=1,
        )
        assert rel_standby["skipped_standby"] is True
        m_rel.assert_not_called()

        rel_wrong_owner = bw._release_local_pc_leadership(
            {"device_id": "pc_b", "hostname": "PC-B"},
            {"host": "PC-B"},
            current_is_leader=True,
            protocol_version=1,
        )
        assert rel_wrong_owner["skipped_not_leader"] is True
        m_rel.assert_not_called()

        rel_leader = bw._release_local_pc_leadership(
            {"device_id": "pc_a", "hostname": "PC-A"},
            {"host": "PC-A"},
            current_is_leader=True,
            protocol_version=1,
        )
        assert m_rel.called


def test_shared_multi_account_cursor_sync_monotonic() -> None:
    kv_store: dict = {}

    def _kv_get(key: str, timeout: int = 5):
        return {"ok": True, "found": key in kv_store, "value": kv_store.get(key)}

    def _kv_put(key: str, value, ttl_sec: int = 3600, timeout: int = 5):
        kv_store[key] = value
        return {"ok": True}

    with tempfile.TemporaryDirectory() as td:
        store_a = WatcherStateStore(Path(td) / "a.sqlite")
        store_b = WatcherStateStore(Path(td) / "b.sqlite")
        store_a.set_cursor("info@studio.it", "INBOX", "101", 500)
        store_a.set_cursor("pec@studio.it", "INBOX", "202", 80)

        rules_cfg = {
            "email": {
                "folder": "INBOX",
                "accounts": ["info@studio.it", "pec@studio.it"],
            }
        }

        with mock.patch("email_tool.bridge_kv_get", side_effect=_kv_get), \
             mock.patch("email_tool.bridge_kv_put", side_effect=_kv_put):
            assert bw._publish_shared_email_cursors_to_kv(store_a, rules_cfg) is True

            # PC-B has older UID on info@studio.it and no cursor on pec@studio.it
            store_b.set_cursor("info@studio.it", "INBOX", "101", 400)
            assert bw._sync_shared_email_cursors_from_kv(store_b) is True
            assert store_b.get_cursor("info@studio.it", "INBOX") == ("101", 500)
            assert store_b.get_cursor("pec@studio.it", "INBOX") == ("202", 80)

            # Publishing older PC-B cursor must NOT rewind PC-A's newer UID
            store_b.set_cursor("info@studio.it", "INBOX", "101", 450)
            assert bw._publish_shared_email_cursors_to_kv(store_b, rules_cfg) is True
            saved = {c["account"]: c["last_uid"] for c in kv_store[bw.KV_EMAIL_CURSORS_KEY]["cursors"]}
            assert saved["info@studio.it"] == 500
            assert saved["pec@studio.it"] == 80


def test_proactive_watermark_deduplication() -> None:
    with tempfile.TemporaryDirectory() as td:
        ur = Path(td)
        (ur / "config").mkdir(parents=True)
        (ur / "data").mkdir(parents=True)
        (ur / "config" / "watcher_rules.json").write_text(
            json.dumps({
                "proactive": {
                    "daily_digest": {"enabled": True, "time": "08:45", "include_todos": True},
                    "scheduled_tasks": {"enabled": False},
                    "calendar": {"enabled": False},
                }
            }),
            encoding="utf-8",
        )
        (ur / "data" / "todo_backlog.json").write_text(
            json.dumps({"items": [{"id": "t1", "title": "Chiamare Rossi", "due": "2026-12-29", "status": "open"}]}),
            encoding="utf-8",
        )
        store = WatcherStateStore(ur / "runtime" / "watcher_state.sqlite")
        rules_cfg = bw.load_watcher_rules(ur / "config" / "watcher_rules.json")
        now_dt = datetime.datetime(2026, 12, 29, 9, 0, 0)
        remote_key = "proactive_digest:daily_digest:2026-12-29"
        bw._invalidate_shared_watcher_caches()

        with mock.patch("email_tool.bridge_kv_get", return_value={"ok": True, "found": True, "value": {"items": {remote_key: now_dt.timestamp()}}}):
            out = bw.poll_proactive_once(
                user_root=ur,
                store=store,
                rules_cfg=rules_cfg,
                dry_run=False,
                no_notify=True,
                run_scheduled=False,
                run_calendar=False,
                run_digest=True,
                now_dt=now_dt,
            )
        assert out["results"] == []
        ev = store.recent_events(unread_only=False, limit=5)
        assert len(ev) == 1
        assert ev[0]["status"] == "read"
        assert ev[0]["wakeup_status"] == "handled_remote"
