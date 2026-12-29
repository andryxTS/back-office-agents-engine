#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for Cloudflare Durable Object universal user_repo outbox."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import user_git_autosync, user_repo_git  # noqa: E402
from tools.watcher.sensors.scheduled_task_sensor import ScheduledTaskSensor  # noqa: E402


class FakeKvStore:
    """Minimal in-memory mock for bridge_kv_get / bridge_kv_put."""

    def __init__(self) -> None:
        self.data: dict[str, object] = {}

    def get(self, key: str, timeout: int = 5) -> dict:
        if key not in self.data:
            return {"ok": True, "kv_configured": True, "found": False, "key": key, "value": None}
        return {"ok": True, "kv_configured": True, "found": True, "key": key, "value": self.data[key]}

    def put(self, key: str, value: object, ttl_sec: int = 600, timeout: int = 5) -> dict:
        self.data[key] = json.loads(json.dumps(value))
        return {"ok": True, "kv_configured": True, "key": key, "ttl_sec": ttl_sec}


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test User"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@local"], check=True, capture_output=True)
    (path / "README.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "init"], check=True, capture_output=True)


class TestUserRepoCfOutbox(unittest.TestCase):
    def test_enqueue_blocks_forbidden_secret_paths(self) -> None:
        store = FakeKvStore()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (
                "config/secrets.key",
                "config/local_machine.json",
                ".env",
                ".env.local",
                "config/my.pem",
                "runtime/tmp.json",
                "../escape.txt",
            ):
                res = user_repo_git.enqueue_cf_outbox_op(
                    root,
                    [rel],
                    "test",
                    kv_get=store.get,
                    kv_put=store.put,
                )
                self.assertFalse(res["ok"], f"Expected block for {rel}")
                self.assertIn(res["reason"], ("forbidden_path", "invalid_path"))
        self.assertEqual(store.data, {})

    def test_enqueue_gzip_large_text_and_hydrate_roundtrip(self) -> None:
        store = FakeKvStore()
        with tempfile.TemporaryDirectory() as tmp_src, tempfile.TemporaryDirectory() as tmp_dst:
            src = Path(tmp_src)
            dst = Path(tmp_dst)
            large_text = ("riga ripetuta di test per compressione gzip\n" * 400)
            rel = "notifiche/todo_queue/large_event.json"
            target = src / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(large_text, encoding="utf-8")

            enq = user_repo_git.enqueue_cf_outbox_op(
                src, [rel], "todo-queue: large", kv_get=store.get, kv_put=store.put
            )
            self.assertTrue(enq["ok"], enq)
            self.assertEqual(enq["transport"], "cf_outbox")
            op_key = f"{user_repo_git.CF_OUTBOX_OP_PREFIX}{enq['op_id']}"
            self.assertEqual(store.data[op_key]["files"][0]["encoding"], "gzip+base64")

            # Hydrate into destination without removing from index
            hyd = user_repo_git.hydrate_cf_outbox(dst, kv_get=store.get)
            self.assertTrue(hyd["ok"], hyd)
            self.assertEqual(hyd["applied_op_ids"], [enq["op_id"]])
            self.assertEqual((dst / rel).read_text(encoding="utf-8"), large_text)
            self.assertIn(enq["op_id"], store.data[user_repo_git.CF_OUTBOX_INDEX_KEY]["ops"])

    def test_telegram_users_safe_union_merge(self) -> None:
        store = FakeKvStore()
        with tempfile.TemporaryDirectory() as tmp_remote, tempfile.TemporaryDirectory() as tmp_local:
            rem = Path(tmp_remote)
            loc = Path(tmp_local)
            (rem / "config").mkdir(parents=True)
            (loc / "config").mkdir(parents=True)

            # Local has titolare + another allowed user added locally
            (loc / "config" / "telegram_users.json").write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "strict_mode": False,
                        "updated_at": "2026-12-29T09:00:00Z",
                        "allowed": [
                            {"nome": "Andrea", "cognome": "Sergon", "numero": "340", "id": "100"},
                            {"nome": "Mario", "cognome": "Rossi", "numero": "333", "id": "200"},
                        ],
                        "banned": [],
                    }
                ),
                encoding="utf-8",
            )
            # Remote banned 999 while only knowing Andrea
            (rem / "config" / "telegram_users.json").write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "strict_mode": False,
                        "updated_at": "2026-12-29T09:10:00Z",
                        "allowed": [
                            {"nome": "Andrea", "cognome": "Sergon", "numero": "340", "id": "100"},
                        ],
                        "banned": [
                            {"id": "999", "username": "spammer", "reason": "non_autorizzato"},
                        ],
                    }
                ),
                encoding="utf-8",
            )

            enq = user_repo_git.enqueue_cf_outbox_op(
                rem, ["config/telegram_users.json"], "ban 999", kv_get=store.get, kv_put=store.put
            )
            self.assertTrue(enq["ok"])

            hyd = user_repo_git.hydrate_cf_outbox(loc, kv_get=store.get)
            self.assertTrue(hyd["ok"])
            merged = json.loads((loc / "config" / "telegram_users.json").read_text(encoding="utf-8"))
            self.assertEqual([u["id"] for u in merged["allowed"]], ["100", "200"])
            self.assertEqual([u["id"] for u in merged["banned"]], ["999"])

    def test_commit_and_push_paths_falls_back_to_cf_outbox_on_remote_403(self) -> None:
        store = FakeKvStore()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _init_git_repo(root)
            subprocess.run(
                ["git", "-C", str(root), "remote", "add", "origin", "https://example.invalid/repo.git"],
                check=True,
                capture_output=True,
            )
            ev_path = root / "notifiche" / "todo_queue" / "tq_1.json"
            ev_path.parent.mkdir(parents=True, exist_ok=True)
            ev_path.write_text(json.dumps({"action": "add", "item": {"id": "t1"}}), encoding="utf-8")

            orig_run_git = user_repo_git._run_git

            def fake_run_git(u_root, args, timeout=20):
                if list(args) == ["push"]:
                    return {
                        "ok": False,
                        "returncode": 1,
                        "stdout": "",
                        "stderr": "error: RPC failed; HTTP 403 curl 22",
                        "timed_out": False,
                    }
                return orig_run_git(u_root, args, timeout=timeout)

            with (
                mock.patch.dict(os.environ, {"BACKOFFICE_FORCE_CF_OUTBOX": "1"}, clear=False),
                mock.patch.object(user_repo_git, "_run_git", side_effect=fake_run_git),
                mock.patch.object(user_repo_git, "_default_cf_kv_get", side_effect=store.get),
                mock.patch.object(user_repo_git, "_default_cf_kv_put", side_effect=store.put),
            ):
                res = user_repo_git.commit_and_push_paths(root, [ev_path], "todo-queue: add t1", push=True)

            self.assertTrue(res["ok"], res)
            self.assertTrue(res["committed"])
            self.assertFalse(res["pushed"])
            self.assertTrue(res["outbox_synced"])
            self.assertEqual(res["transport"], "cf_outbox")
            self.assertIn(res["op_id"], store.data[user_repo_git.CF_OUTBOX_INDEX_KEY]["ops"])

    def test_user_git_autosync_hydrates_commits_pushes_and_acks_only_on_success(self) -> None:
        store = FakeKvStore()
        with tempfile.TemporaryDirectory() as tmp_bare, tempfile.TemporaryDirectory() as tmp_local, tempfile.TemporaryDirectory() as tmp_rem:
            bare = Path(tmp_bare)
            local = Path(tmp_local)
            remote = Path(tmp_rem)
            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
            _init_git_repo(local)
            subprocess.run(["git", "-C", str(local), "remote", "add", "origin", str(bare)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(local), "push", "-u", "origin", "main"], check=True, capture_output=True)

            # Enqueue remote op into fake CF store
            ev_rel = "notifiche/todo_queue/tq_remote_1.json"
            (remote / ev_rel).parent.mkdir(parents=True, exist_ok=True)
            (remote / ev_rel).write_text(json.dumps({"action": "add", "item": {"id": "rem1"}}), encoding="utf-8")
            enq = user_repo_git.enqueue_cf_outbox_op(remote, [ev_rel], "todo-queue: add rem1", kv_get=store.get, kv_put=store.put)
            self.assertTrue(enq["ok"])

            # 1) Simulate push failure -> MUST NOT ACK op
            orig_autosync_git = user_git_autosync._run_git

            def failing_push(u_root, args, timeout=25):
                if list(args) and args[0] == "push":
                    return {"ok": False, "returncode": 1, "stdout": "", "stderr": "offline", "timed_out": False}
                return orig_autosync_git(u_root, args, timeout=timeout)

            with (
                mock.patch("tools.runtime_env.is_remote_linux_vm", return_value=False),
                mock.patch.object(user_repo_git, "_default_cf_kv_get", side_effect=store.get),
                mock.patch.object(user_repo_git, "_default_cf_kv_put", side_effect=store.put),
                mock.patch.object(user_git_autosync, "_run_git", side_effect=failing_push),
            ):
                res_fail = user_git_autosync.run_autosync(local, sync_remote_todos=False)
            self.assertFalse(res_fail["ok"])
            self.assertIn(enq["op_id"], store.data[user_repo_git.CF_OUTBOX_INDEX_KEY]["ops"])

            # 2) Normal run -> pushes committed op AND acks index
            with (
                mock.patch("tools.runtime_env.is_remote_linux_vm", return_value=False),
                mock.patch.object(user_repo_git, "_default_cf_kv_get", side_effect=store.get),
                mock.patch.object(user_repo_git, "_default_cf_kv_put", side_effect=store.put),
            ):
                res_ok = user_git_autosync.run_autosync(local, sync_remote_todos=False)
            self.assertTrue(res_ok["ok"], res_ok)
            self.assertTrue(res_ok["pushed"])
            self.assertEqual(store.data[user_repo_git.CF_OUTBOX_INDEX_KEY]["ops"], [])

    def test_scheduled_task_sensor_replays_hydrated_todo_queue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync_p = root / "notifiche" / "scheduled_tasks_sync.json"
            sync_p.parent.mkdir(parents=True, exist_ok=True)
            sync_p.write_text(
                json.dumps(
                    {
                        "items": [
                            {"id": "t_base", "title": "Base", "status": "open", "trigger_at": "2026-12-29T10:00:00"},
                            {"id": "t_done", "title": "ToClose", "status": "open", "trigger_at": "2026-12-29T11:00:00"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            qdir = root / "notifiche" / "todo_queue"
            qdir.mkdir(parents=True, exist_ok=True)
            (qdir / "001_add.json").write_text(
                json.dumps({"action": "add", "item": {"id": "t_rem", "title": "Remoto", "status": "open", "trigger_at": "2026-12-29T14:30:00"}}),
                encoding="utf-8",
            )
            (qdir / "002_done.json").write_text(
                json.dumps({"action": "done", "item": {"id": "t_done"}}),
                encoding="utf-8",
            )
            (qdir / "003_upd.json").write_text(
                json.dumps({"action": "update", "item": {"id": "t_rem", "title": "Remoto Aggiornato"}}),
                encoding="utf-8",
            )

            sensor = ScheduledTaskSensor(user_root=root, store=mock.MagicMock(), remote_telegram=True)
            items = {it["id"]: it for it in sensor._load_remote_sync_items()}
            self.assertIn("t_base", items)
            self.assertEqual(items["t_done"]["status"], "done")
            self.assertEqual(items["t_rem"]["title"], "Remoto Aggiornato")


if __name__ == "__main__":
    unittest.main()
