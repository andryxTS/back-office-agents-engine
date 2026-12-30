#!/usr/bin/env python3
"""Opportunistic Local-PC Telegram Takeover Controller (100% invisible, zero UI).

When the user's Windows workstation is online, active, and powered safely beyond
the anti-bounce hysteresis (`min_uptime_sec`), this controller silently takes over
the Telegram shift lease (`presence:tg_shift_relay`, `host="local_pc"`) from the
active Remote uVM via `tg_shift_handoff`, runs `telegram_poller.py` locally, and
dispatches incoming messages to headless `agy.exe -p --output-format stream-json`
(`CREATE_NO_WINDOW`, zero remote uVM quota).

Before the PC locks/idles/powers down, it proactively triggers an invisible
ConPTY handback (`agy_keepalive.trigger_remote_handback`), waits until the
incoming Remote uVM sends `tg_shift_handoff`, records saved seconds in
Cloudflare KV (`state:tg_quota_budget`), and releases `tg_shift_relay` cleanly.

Zero external dependencies (Python 3.11+ stdlib only).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

_TOOLS_DIR = Path(__file__).resolve().parent
_ENGINE_ROOT = _TOOLS_DIR.parent
_WATCHER_DIR = _TOOLS_DIR / "watcher"
_KEEPALIVE_DIR = _TOOLS_DIR / "keepalive_client"
for _p in (str(_TOOLS_DIR), str(_ENGINE_ROOT), str(_WATCHER_DIR), str(_KEEPALIVE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_cli_setup  # noqa: E402
import agy_keepalive as ka  # noqa: E402
import device_activity  # noqa: E402
import telegram_bridge as tb  # noqa: E402
import telegram_shift_relay as tsr  # noqa: E402
import workspace_paths  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

DEFAULT_TAKEOVER_CONFIG: dict[str, Any] = {
    "enabled": True,
    "min_uptime_sec": 900.0,  # 15 min anti-5-minute hysteresis
    "max_takeover_idle_sec": 300.0,  # user active within last 5 min
    "min_battery_percent": 30,
    "low_battery_handback_percent": 20,
    "min_remaining_shift_sec": 1800.0,  # 30 min minimum remaining on remote shift
    "handback_idle_sec": 600.0,  # 10 min idle -> proactive handback
    "handback_lock_grace_sec": 60.0,  # 60s locked -> proactive handback
    "handback_wait_timeout_sec": 90.0,
    "handback_cooldown_sec": 300.0,
    "active_start_hour": 8,
    "hard_evening_end_time": tsr.DEFAULT_HARD_EVENING_END_TIME,
    "tz": tsr.DEFAULT_TZ,
    "local_model": "gemini-4-hydrogen-low",
    "remote_project": "Back-Office Remoto",
    "remote_model": "flash",
    "remote_slot_hours": tsr.DEFAULT_2H_SLOT_HOURS,
    "agy_bin": "agy",
    "agy_auth_cache_ttl_sec": 1800.0,
    "local_dispatch_timeout_sec": 240.0,
    "session_context_ttl_sec": 1200.0,  # 20 min Smart Context Routing
    "tick_interval_sec": 10.0,
    "ttl_sec": tsr.DEFAULT_TTL_SEC,
    "heartbeat_sec": 240.0,
}


def load_takeover_config(user_root: Path | str | None = None) -> dict[str, Any]:
    """Load merged takeover config from `profilo_azienda.json` -> `canali_comunicazione.telegram.local_takeover`."""
    cfg = dict(DEFAULT_TAKEOVER_CONFIG)
    try:
        tg_cfg = tb.load_telegram_profile_config(user_root=user_root)
        raw = tg_cfg.get("local_takeover") if isinstance(tg_cfg, dict) else None
        if isinstance(raw, dict):
            for k, v in raw.items():
                if v is not None:
                    cfg[k] = v
    except Exception:
        pass
    return cfg


def _windows_creation_flags() -> int:
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _parse_stream_json_output(raw_stdout: str) -> dict[str, Any]:
    """Extract `session_id`/`conversation_id`, `status`, and `response` from `agy --output-format stream-json`."""
    conv_id: str | None = None
    status: str | None = None
    response_text = ""
    for line in (raw_stdout or "").splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        candidates: list[dict[str, Any]] = [obj]
        for nested_key in ("result", "init", "step_update"):
            nested = obj.get(nested_key)
            if isinstance(nested, dict):
                candidates.append(nested)
        for cand in candidates:
            for key in ("conversation_id", "session_id", "conversationId", "sessionId"):
                val = cand.get(key)
                if isinstance(val, str) and len(val) >= 8 and not conv_id:
                    conv_id = val
            if (cand.get("type") == "result" or obj.get("event") == "result" or "status" in cand) and isinstance(
                cand.get("status"), str
            ):
                status = cand["status"]
            if isinstance(cand.get("response"), str) and cand["response"]:
                response_text = cand["response"]
    return {
        "conversation_id": conv_id,
        "status": status,
        "response": response_text,
    }


def _collect_event_ids(event: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    if isinstance(event.get("event_ids"), list):
        ids.extend(str(x) for x in event["event_ids"] if x)
    single = event.get("event_id")
    if single and str(single) not in ids:
        ids.append(str(single))
    for key in ("events", "other_events"):
        items = event.get(key)
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and it.get("event_id"):
                    eid = str(it["event_id"])
                    if eid not in ids:
                        ids.append(eid)
    return ids


def _extract_primary_chat_id(event: dict[str, Any]) -> str | None:
    if event.get("chat_id"):
        return str(event["chat_id"])
    groups = event.get("user_groups")
    if isinstance(groups, list) and groups and isinstance(groups[0], dict) and groups[0].get("chat_id"):
        return str(groups[0]["chat_id"])
    return None


class TelegramLocalTakeoverController:
    """Invisible background controller managing opportunistic local-PC Telegram listening."""

    def __init__(
        self,
        *,
        user_root: Path,
        engine_root: Path | None = None,
        state_dir: Path | None = None,
        data_dir: Path | None = None,
        config: dict[str, Any] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.user_root = Path(user_root).expanduser().resolve()
        self.engine_root = Path(engine_root or _ENGINE_ROOT).expanduser().resolve()
        self.state_dir = tb.get_state_dir(str(state_dir) if state_dir else None)
        self.data_dir = tb.get_data_dir(self.state_dir, str(data_dir) if data_dir else None)
        self.cfg = dict(DEFAULT_TAKEOVER_CONFIG)
        if config is not None:
            self.cfg.update({k: v for k, v in config.items() if v is not None})
        else:
            self.cfg.update(load_takeover_config(self.user_root))
        self.logger = logger if logger is not None else logging.getLogger("telegram_local_takeover")

        self._lock = threading.Lock()
        self.boot_wall_ts = time.time()
        self.local_active = False
        self.shift_id: str | None = None
        self.shift_started_at = 0.0
        self.last_hb_ts = 0.0
        self.last_budget_sync_ts = 0.0
        self.locked_since_ts: float | None = None
        self.handback_cooldown_until = 0.0
        self._auth_cache_ok: bool | None = None
        self._auth_cache_ts = 0.0
        self._chat_sessions: dict[str, tuple[str, float]] = {}

    def _get_system_uptime_sec(self, now_ts: float) -> float:
        """Return OS uptime on Windows (so watcher restarts resume promptly on warm PCs)."""
        if sys.platform == "win32":
            try:
                tick_ms = ctypes.windll.kernel32.GetTickCount64()
                if tick_ms >= 0:
                    return float(tick_ms) / 1000.0
            except Exception:
                pass
        return max(0.0, float(now_ts) - self.boot_wall_ts)

    def _is_within_active_hours(self, now_ts: float, *, margin_before_end_sec: float = 0.0) -> bool:
        tz = tsr._resolve_timezone(str(self.cfg.get("tz") or tsr.DEFAULT_TZ))
        local_dt = datetime.fromtimestamp(float(now_ts), tz=tz)
        start_h = int(self.cfg.get("active_start_hour", 8))
        start_ts = datetime(local_dt.year, local_dt.month, local_dt.day, start_h, 0, 0, tzinfo=tz).timestamp()
        hard_cap_ts = tsr._compute_daily_cap_ts(
            now_ts,
            str(self.cfg.get("hard_evening_end_time") or tsr.DEFAULT_HARD_EVENING_END_TIME),
            tz,
        )
        return start_ts <= now_ts < (hard_cap_ts - max(0.0, float(margin_before_end_sec)))

    def check_agy_auth(self, *, force: bool = False) -> bool:
        """Check whether standalone `agy` CLI is available and authenticated (cached)."""
        now = time.time()
        ttl = max(30.0, float(self.cfg.get("agy_auth_cache_ttl_sec", 1800.0)))
        if not force and self._auth_cache_ok is not None and (now - self._auth_cache_ts) < ttl:
            return self._auth_cache_ok

        agy_bin = agy_cli_setup.find_agy_binary(str(self.cfg.get("agy_bin") or "agy"))
        if not agy_bin:
            self._auth_cache_ok = False
            self._auth_cache_ts = now
            return False
        try:
            proc = subprocess.run(
                [agy_bin, "models"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=_windows_creation_flags(),
                check=False,
            )
            combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
            ok = proc.returncode == 0 and not ka.detect_auth_error(combined)
        except Exception:
            ok = False

        self._auth_cache_ok = ok
        self._auth_cache_ts = now
        return ok

    def evaluate_takeover_eligibility(
        self,
        *,
        is_local_leader: bool,
        now_ts: float,
        uptime_sec: float,
        activity: dict[str, Any],
        power: dict[str, Any],
        cf_primary: dict[str, Any],
        agy_auth_ok: bool | None = None,
    ) -> tuple[bool, str]:
        """Pure deterministic hysteresis check deciding whether this PC should take over Telegram."""
        if not bool(self.cfg.get("enabled", True)):
            return False, "disabled"
        if not is_local_leader:
            return False, "not_local_leader"
        if now_ts < self.handback_cooldown_until:
            return False, "handback_cooldown"
        if not self._is_within_active_hours(now_ts, margin_before_end_sec=900.0):
            return False, "outside_active_hours"
        if float(uptime_sec) < float(self.cfg.get("min_uptime_sec", 900.0)):
            return False, "uptime_below_threshold"
        if bool(activity.get("session_locked", False)):
            return False, "session_locked"
        if float(activity.get("idle_sec", 0.0)) > float(self.cfg.get("max_takeover_idle_sec", 300.0)):
            return False, "user_idle"

        if bool(power.get("has_battery", False)) and not bool(power.get("ac_online", True)):
            bat = power.get("battery_percent")
            if bat is not None and int(bat) < int(self.cfg.get("min_battery_percent", 30)):
                return False, "battery_low"

        if not isinstance(cf_primary, dict) or not cf_primary.get("ok") or not cf_primary.get("kv_configured"):
            return False, "kv_unavailable"

        # If another host already owns local_pc lease, do not steal it.
        if cf_primary.get("active"):
            meta = cf_primary.get("meta") if isinstance(cf_primary.get("meta"), dict) else {}
            owner_host = str(meta.get("host") or "").strip().lower()
            if owner_host == "local_pc":
                return False, "already_local_pc"
            ends_at = meta.get("ends_at")
            if isinstance(ends_at, (int, float)) and ends_at > 0:
                rem = float(ends_at) - float(now_ts)
                if rem < float(self.cfg.get("min_remaining_shift_sec", 1800.0)):
                    return False, "remote_shift_ending_soon"

        if agy_auth_ok is None:
            agy_auth_ok = self.check_agy_auth()
        if not agy_auth_ok:
            return False, "agy_not_authenticated"

        return True, "eligible"

    def evaluate_handback_trigger(
        self,
        *,
        is_local_leader: bool,
        stopping: bool,
        now_ts: float,
        activity: dict[str, Any],
        power: dict[str, Any],
        locked_since_ts: float | None = None,
    ) -> tuple[bool, str, bool]:
        """Return `(should_handback, reason, should_wake_remote)`."""
        in_hours = self._is_within_active_hours(now_ts, margin_before_end_sec=120.0)
        if stopping:
            return True, "watcher_stopping", in_hours
        if not is_local_leader:
            return True, "lost_leadership", in_hours
        if not self._is_within_active_hours(now_ts, margin_before_end_sec=0.0):
            return True, "evening_cap_reached", False

        if bool(power.get("has_battery", False)) and not bool(power.get("ac_online", True)):
            bat = power.get("battery_percent")
            if bat is not None and int(bat) <= int(self.cfg.get("low_battery_handback_percent", 20)):
                return True, "battery_critical", in_hours

        if bool(activity.get("session_locked", False)):
            grace = float(self.cfg.get("handback_lock_grace_sec", 60.0))
            if locked_since_ts is not None and (now_ts - locked_since_ts) >= grace:
                return True, "session_locked", in_hours

        if float(activity.get("idle_sec", 0.0)) >= float(self.cfg.get("handback_idle_sec", 600.0)):
            return True, "user_idle_timeout", in_hours

        return False, "", False

    def acquire_local_shift(self, *, now_ts: float | None = None) -> dict[str, Any]:
        """Negotiate handoff from Remote uVM, acquire `local_pc` KV lease, and start local poller."""
        now = float(time.time() if now_ts is None else now_ts)
        ts_tag = datetime.fromtimestamp(now, tz=datetime.now().astimezone().tzinfo).strftime("%Y%m%d_%H%M%S")
        shift_id = f"local_{ts_tag}_{secrets.token_hex(2)}"

        status_res = tsr._cf_presence_status(owner=tsr.DEFAULT_OWNER)
        if not status_res.get("ok") or not status_res.get("kv_configured"):
            return {"ok": False, "reason": "kv_unavailable"}

        if status_res.get("active"):
            cur_meta = status_res.get("meta") if isinstance(status_res.get("meta"), dict) else {}
            if str(cur_meta.get("host") or "").lower() != "local_pc":
                tsr._cf_presence_heartbeat(
                    owner=tsr.DEFAULT_HANDOFF_OWNER,
                    ttl_sec=180,
                    meta={"requester_shift_id": shift_id, "requested_at": int(time.time())},
                )
                deadline = time.monotonic() + 45.0
                while time.monotonic() < deadline:
                    time.sleep(3.0)
                    status_res = tsr._cf_presence_status(owner=tsr.DEFAULT_OWNER)
                    if not status_res.get("ok") or not status_res.get("kv_configured"):
                        return {"ok": False, "reason": "kv_lost_during_handoff"}
                    if not status_res.get("active"):
                        break
                if status_res.get("active"):
                    return {"ok": False, "reason": "remote_did_not_release"}

        source_meta = (
            status_res.get("last_meta")
            if isinstance(status_res.get("last_meta"), dict) and status_res.get("last_meta")
            else (status_res.get("meta") if isinstance(status_res.get("meta"), dict) else {})
        )
        raw_off = source_meta.get("offset")
        raw_off_mgr = source_meta.get("offset_mgr")
        tsr.seed_local_offsets(
            self.data_dir,
            remote_offset=raw_off if isinstance(raw_off, int) and raw_off > 0 else None,
            remote_offset_mgr=raw_off_mgr if isinstance(raw_off_mgr, int) and raw_off_mgr > 0 else None,
        )
        local_off, local_off_mgr = tsr.read_local_offsets(self.data_dir)
        tsr._load_handover_from_cf(self.data_dir, use_cf=True)

        tsr._cf_presence_release(owner=tsr.DEFAULT_HANDOFF_OWNER)
        hb_meta = tsr._build_kv_meta(
            shift_id=shift_id,
            state="active",
            host="local_pc",
            started_at=now,
            offset=local_off,
            offset_mgr=local_off_mgr,
        )
        hb_res = tsr._cf_presence_heartbeat(
            owner=tsr.DEFAULT_OWNER,
            ttl_sec=int(self.cfg.get("ttl_sec", tsr.DEFAULT_TTL_SEC)),
            meta=hb_meta,
        )
        if not hb_res.get("ok") or not hb_res.get("kv_configured"):
            return {"ok": False, "reason": "lease_acquire_failed"}

        poller_res = tsr._run_bridge_subcommand("start-poller", state_dir=self.state_dir, data_dir=self.data_dir)
        if not poller_res.get("ok"):
            tsr._cf_presence_release(
                owner=tsr.DEFAULT_OWNER,
                meta=tsr._build_kv_meta(
                    shift_id=shift_id,
                    state="released",
                    host="local_pc",
                    reason="local_poller_start_failed",
                    released_at=time.time(),
                ),
            )
            return {"ok": False, "reason": "local_poller_start_failed", "poller": poller_res}

        with self._lock:
            self.local_active = True
            self.shift_id = shift_id
            self.shift_started_at = now
            self.last_hb_ts = time.time()
            self.last_budget_sync_ts = time.time()
            self.locked_since_ts = None

        self.logger.info("Presa in carico Telegram locale attiva (shift_id=%s, offset=%s).", shift_id, local_off)
        return {"ok": True, "shift_id": shift_id, "local_offset": local_off}

    def _collect_workspace_dirs(self) -> list[str]:
        """Collect Engine, User, `work://`, optional `nas://`, and local `drive_mirror.sources` dirs."""
        dirs: list[str] = []
        seen: set[str] = set()

        def _add(raw_path: Path | str | None, *, require_exists: bool = True) -> None:
            if not raw_path:
                return
            try:
                p = Path(raw_path).expanduser()
                if require_exists and not p.is_dir():
                    return
                resolved = str(p.resolve()) if p.exists() else str(p)
            except Exception:
                return
            key = os.path.normcase(resolved)
            if key not in seen:
                seen.add(key)
                dirs.append(resolved)

        _add(self.engine_root, require_exists=False)
        _add(self.user_root, require_exists=False)
        try:
            _add(workspace_paths.get_work_dir(user_root=self.user_root, engine_root=self.engine_root))
        except Exception:
            pass
        try:
            _add(workspace_paths.get_nas_dir(user_root=self.user_root, engine_root=self.engine_root))
        except Exception:
            pass
        try:
            local_cfg = workspace_paths.load_local_machine_config(
                user_root=self.user_root,
                engine_root=self.engine_root,
            )
            sources = (
                local_cfg.get("drive_mirror", {}).get("sources", {})
                if isinstance(local_cfg.get("drive_mirror"), dict)
                else {}
            )
            if isinstance(sources, dict):
                for src in sources.values():
                    if isinstance(src, dict):
                        for key in ("local_dir", "local_path", "path"):
                            if isinstance(src.get(key), str) and src[key].strip():
                                _add(src[key].strip())
                                break
        except Exception:
            pass
        return dirs

    def _build_local_dispatch_prompt(self, event: dict[str, Any]) -> str:
        payload_json = json.dumps(event, ensure_ascii=False)
        return (
            "Messaggio Telegram in ingresso gestito sul PC locale (zero quota uVM remota). "
            f"Root Engine: `{self.engine_root}`. "
            "Segui `Skills/SKILL_TELEGRAM_BRIDGE.md` (Sez. 2.6, 6 e 7), elabora la richiesta "
            "e rispondi direttamente su Telegram usando "
            "`python tools/telegram_bridge.py send --chat-id <id> --bot <assistant|manager> --text \"...\"` "
            "(oppure `--text-file <file>` / `send-document` per file). "
            "NON eseguire `ack` (gestito automaticamente dal controller al termine). "
            "Rispondi qui in modo sintetico con solo l'esito.\n\n"
            f"Payload JSON evento:\n```json\n{payload_json}\n```"
        )

    def dispatch_local_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a drained Telegram event to headless `agy.exe -p --output-format stream-json`."""
        tsr._record_incoming_event_to_handover(self.data_dir, event)
        event_ids = _collect_event_ids(event)
        chat_id = _extract_primary_chat_id(event)
        prompt = self._build_local_dispatch_prompt(event)

        agy_bin = agy_cli_setup.find_agy_binary(str(self.cfg.get("agy_bin") or "agy")) or str(
            self.cfg.get("agy_bin") or "agy"
        )
        model = str(self.cfg.get("local_model") or "gemini-4-hydrogen-low")
        timeout_sec = max(30.0, float(self.cfg.get("local_dispatch_timeout_sec", 240.0)))
        ctx_ttl = float(self.cfg.get("session_context_ttl_sec", 1200.0))

        conv_to_resume: str | None = None
        if chat_id:
            prev = self._chat_sessions.get(chat_id)
            if prev and (time.time() - prev[1]) < ctx_ttl:
                conv_to_resume = prev[0]

        cmd = [
            agy_bin,
            "--model",
            model,
            "--mode",
            "auto",
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
        ]
        for ws_dir in self._collect_workspace_dirs():
            cmd.extend(["--add-dir", ws_dir])
        if conv_to_resume:
            cmd.append(f"--conversation={conv_to_resume}")
        cmd.extend(["-p", prompt])

        started = time.monotonic()
        self.logger.info(
            "Dispatch Telegram locale avviato (event_ids=%s, chat_id=%s, resume_conv=%s).",
            event_ids,
            chat_id,
            conv_to_resume,
        )
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                cwd=str(self.engine_root),
                creationflags=_windows_creation_flags(),
                check=False,
            )
            elapsed = time.monotonic() - started
            parsed = _parse_stream_json_output(proc.stdout or "")
            new_cid = parsed.get("conversation_id") or conv_to_resume
            if chat_id and new_cid and proc.returncode == 0:
                self._chat_sessions[chat_id] = (str(new_cid), time.time())
            ok = proc.returncode == 0
            out: dict[str, Any] = {
                "ok": ok,
                "returncode": proc.returncode,
                "conversation_id": new_cid,
                "status": parsed.get("status") or ("SUCCESS" if ok else "ERROR"),
                "event_ids": event_ids,
            }
            if ok:
                self.logger.info(
                    "Dispatch Telegram locale completato (ok=%s, rc=%s, conv=%s, status=%s, elapsed=%.1fs).",
                    ok,
                    proc.returncode,
                    new_cid,
                    out["status"],
                    elapsed,
                )
            else:
                self.logger.warning(
                    "Dispatch Telegram locale fallito (rc=%s, elapsed=%.1fs, stderr=%s, response=%s).",
                    proc.returncode,
                    elapsed,
                    (proc.stderr or "")[:300],
                    (parsed.get("response") or "")[:200],
                )
        except Exception as exc:
            elapsed = time.monotonic() - started
            out = {"ok": False, "error": str(exc)[:240], "event_ids": event_ids}
            self.logger.warning(
                "Dispatch Telegram locale eccezione (elapsed=%.1fs, error=%s).",
                elapsed,
                str(exc)[:240],
            )

        if event_ids:
            tsr._run_bridge_subcommand(
                "ack",
                state_dir=self.state_dir,
                data_dir=self.data_dir,
                extra_args=event_ids,
            )
        return out

    def drain_pending_events_once(self) -> int:
        """Consume and dispatch any pending local Telegram events once."""
        if not tb._list_pending_json_files(self.data_dir):
            return 0
        event = tb._consume_pending_events(self.data_dir, bot_profile="all")
        if not event:
            return 0
        self.dispatch_local_event(event)
        return 1

    def handback_to_remote(self, reason: str, *, wake_remote: bool = True) -> dict[str, Any]:
        """Gracefully hand Telegram back to Remote uVM (0s gap when possible) and record saved quota."""
        with self._lock:
            if not self.local_active:
                return {"ok": True, "skipped": True, "reason": "not_local_active"}
            shift_id = self.shift_id or f"local_{int(time.time())}"
            started_at = self.shift_started_at or time.time()

        local_off, local_off_mgr = tsr.read_local_offsets(self.data_dir)
        wake_res: dict[str, Any] | None = None
        remote_accepted = False

        if wake_remote:
            hb_req_meta = tsr._build_kv_meta(
                shift_id=shift_id,
                state="handback_requested",
                host="local_pc",
                started_at=started_at,
                offset=local_off,
                offset_mgr=local_off_mgr,
                reason=reason,
            )
            tsr._cf_presence_heartbeat(
                owner=tsr.DEFAULT_OWNER,
                ttl_sec=int(self.cfg.get("ttl_sec", tsr.DEFAULT_TTL_SEC)),
                meta=hb_req_meta,
            )
            prompt = tsr.build_shift_relay_prompt(str(self.cfg.get("remote_slot_hours") or tsr.DEFAULT_2H_SLOT_HOURS))
            wake_res = ka.trigger_remote_handback(
                prompt,
                project=str(self.cfg.get("remote_project") or "Back-Office Remoto"),
                model=str(self.cfg.get("remote_model") or "flash"),
                agy_bin=agy_cli_setup.find_agy_binary(str(self.cfg.get("agy_bin") or "agy"))
                or str(self.cfg.get("agy_bin") or "agy"),
                logger=self.logger,
            )
            if wake_res.get("ok"):
                deadline = time.monotonic() + float(self.cfg.get("handback_wait_timeout_sec", 90.0))
                while time.monotonic() < deadline:
                    self.drain_pending_events_once()
                    ho = tsr._cf_presence_status(owner=tsr.DEFAULT_HANDOFF_OWNER)
                    if ho.get("ok") and ho.get("kv_configured") and ho.get("active"):
                        remote_accepted = True
                        break
                    time.sleep(3.0)

            # If remote wake failed/timed out and this PC is NOT shutting down or critically low on battery,
            # stay active locally to avoid dropping Telegram messages.
            if not remote_accepted and reason not in ("watcher_stopping", "lost_leadership", "battery_critical"):
                revert_meta = tsr._build_kv_meta(
                    shift_id=shift_id,
                    state="active",
                    host="local_pc",
                    started_at=started_at,
                    offset=local_off,
                    offset_mgr=local_off_mgr,
                )
                tsr._cf_presence_heartbeat(
                    owner=tsr.DEFAULT_OWNER,
                    ttl_sec=int(self.cfg.get("ttl_sec", tsr.DEFAULT_TTL_SEC)),
                    meta=revert_meta,
                )
                with self._lock:
                    self.handback_cooldown_until = time.time() + float(self.cfg.get("handback_cooldown_sec", 300.0))
                self.logger.warning(
                    "Handback remoto non confermato (reason=%s, wake=%s): resto attivo localmente.",
                    reason,
                    wake_res,
                )
                return {
                    "ok": False,
                    "kept_local": True,
                    "reason": "remote_handback_not_accepted",
                    "wake_result": wake_res,
                }

        # Stop local poller, confirm offsets server-side, flush handover context, record saved quota & release KV
        tsr._run_bridge_subcommand("stop-poller", state_dir=self.state_dir, data_dir=self.data_dir)
        local_off, local_off_mgr = tsr.read_local_offsets(self.data_dir)
        tsr._ack_telegram_offsets_server_side(self.data_dir)
        tsr._sync_handover_to_cf(self.data_dir, force=False)
        ended_at = time.time()
        try:
            tsr.record_local_pc_saved_to_cf(shift_id, started_at, ended_at)
        except Exception:
            pass
        rel_meta = tsr._build_kv_meta(
            shift_id=shift_id,
            state="released",
            host="local_pc",
            reason=reason,
            offset=local_off,
            offset_mgr=local_off_mgr,
            released_at=ended_at,
        )
        tsr._cf_presence_release(owner=tsr.DEFAULT_OWNER, meta=rel_meta)

        with self._lock:
            self.local_active = False
            self.shift_id = None
            self.shift_started_at = 0.0
            self.locked_since_ts = None
            self.handback_cooldown_until = time.time() + float(self.cfg.get("handback_cooldown_sec", 300.0))

        self.logger.info(
            "Handback Telegram completato (shift_id=%s, reason=%s, remote_accepted=%s, saved_sec=%.0f).",
            shift_id,
            reason,
            remote_accepted,
            max(0.0, ended_at - started_at),
        )
        return {
            "ok": True,
            "handed_back": True,
            "shift_id": shift_id,
            "reason": reason,
            "remote_accepted": remote_accepted,
            "saved_sec": round(max(0.0, ended_at - started_at), 1),
            "wake_result": wake_res,
        }

    def tick(self, *, is_local_leader: bool = True, stopping: bool = False) -> dict[str, Any]:
        """Execute one silent state-machine tick."""
        now_ts = time.time()
        activity = device_activity.get_os_activity_snapshot()
        power = device_activity.get_power_status_snapshot()

        if bool(activity.get("session_locked", False)):
            if self.locked_since_ts is None:
                self.locked_since_ts = now_ts
        else:
            self.locked_since_ts = None

        if self.local_active:
            should_hb_back, hb_reason, should_wake = self.evaluate_handback_trigger(
                is_local_leader=is_local_leader,
                stopping=stopping,
                now_ts=now_ts,
                activity=activity,
                power=power,
                locked_since_ts=self.locked_since_ts,
            )
            if should_hb_back:
                return self.handback_to_remote(hb_reason, wake_remote=should_wake)

            # Check incoming external handoff (e.g. manual stop from settings)
            ho = tsr._cf_presence_status(owner=tsr.DEFAULT_HANDOFF_OWNER)
            if ho.get("ok") and ho.get("kv_configured") and ho.get("active"):
                ho_meta = ho.get("meta") if isinstance(ho.get("meta"), dict) else {}
                req_id = str(ho_meta.get("requester_shift_id") or "")
                if req_id and req_id != self.shift_id:
                    return self.handback_to_remote("external_handoff_requested", wake_remote=False)

            # Periodic lease renewal & saved-quota checkpoint
            if (now_ts - self.last_hb_ts) >= float(self.cfg.get("heartbeat_sec", 240.0)):
                self.last_hb_ts = now_ts
                local_off, local_off_mgr = tsr.read_local_offsets(self.data_dir)
                meta = tsr._build_kv_meta(
                    shift_id=self.shift_id or "local_pc",
                    state="active",
                    host="local_pc",
                    started_at=self.shift_started_at,
                    offset=local_off,
                    offset_mgr=local_off_mgr,
                )
                tsr._cf_presence_heartbeat(
                    owner=tsr.DEFAULT_OWNER,
                    ttl_sec=int(self.cfg.get("ttl_sec", tsr.DEFAULT_TTL_SEC)),
                    meta=meta,
                )
                tsr._sync_handover_to_cf(self.data_dir, force=False)
                if self.shift_id and self.shift_started_at > 0 and (now_ts - self.last_budget_sync_ts) >= 300.0:
                    self.last_budget_sync_ts = now_ts
                    try:
                        tsr.record_local_pc_saved_to_cf(self.shift_id, self.shift_started_at, now_ts)
                    except Exception:
                        pass

            handled = self.drain_pending_events_once()
            return {"ok": True, "state": "local_active", "handled": handled}

        # Not local active: evaluate opportunistic takeover eligibility
        if stopping:
            return {"ok": True, "state": "stopped"}
        if not bool(self.cfg.get("enabled", True)) or not is_local_leader:
            return {"ok": True, "state": "idle", "reason": "disabled_or_standby"}

        uptime_sec = self._get_system_uptime_sec(now_ts)
        if uptime_sec < float(self.cfg.get("min_uptime_sec", 900.0)):
            return {"ok": True, "state": "idle", "reason": "uptime_below_threshold"}

        cf_primary = tsr._cf_presence_status(owner=tsr.DEFAULT_OWNER)
        eligible, reason = self.evaluate_takeover_eligibility(
            is_local_leader=is_local_leader,
            now_ts=now_ts,
            uptime_sec=uptime_sec,
            activity=activity,
            power=power,
            cf_primary=cf_primary,
        )
        if not eligible:
            return {"ok": True, "state": "idle", "reason": reason}
        return self.acquire_local_shift(now_ts=now_ts)

    def run_background_loop(
        self,
        *,
        stop_ev: threading.Event,
        is_leader_fn: Callable[[], bool],
    ) -> None:
        step = max(2.0, float(self.cfg.get("tick_interval_sec", 10.0)))
        while not stop_ev.is_set():
            try:
                self.tick(is_local_leader=bool(is_leader_fn()), stopping=False)
            except Exception as exc:
                self.logger.warning("Errore ciclo telegram_local_takeover: %s", exc)
            stop_ev.wait(timeout=step)

    def shutdown(self) -> dict[str, Any]:
        if self.local_active:
            return self.tick(is_local_leader=True, stopping=True)
        return {"ok": True, "skipped": True, "reason": "not_local_active"}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Opportunistic Local-PC Telegram Takeover Controller.")
    p.add_argument("command", choices=["status", "check-eligibility", "run-once"])
    p.add_argument("--user-root", default=None)
    p.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    import workspace_paths

    args = build_parser().parse_args(argv)
    user_root = Path(args.user_root).expanduser().resolve() if args.user_root else workspace_paths.get_user_root()
    ctrl = TelegramLocalTakeoverController(user_root=user_root)
    if args.command == "status":
        out = {
            "ok": True,
            "local_active": ctrl.local_active,
            "shift_id": ctrl.shift_id,
            "config": ctrl.cfg,
            "activity": device_activity.get_os_activity_snapshot(),
            "power": device_activity.get_power_status_snapshot(),
            "agy_auth_ok": ctrl.check_agy_auth(force=True),
        }
    elif args.command == "check-eligibility":
        now_ts = time.time()
        cf_primary = tsr._cf_presence_status(owner=tsr.DEFAULT_OWNER)
        eligible, reason = ctrl.evaluate_takeover_eligibility(
            is_local_leader=True,
            now_ts=now_ts,
            uptime_sec=float(ctrl.cfg.get("min_uptime_sec", 900.0)),
            activity=device_activity.get_os_activity_snapshot(),
            power=device_activity.get_power_status_snapshot(),
            cf_primary=cf_primary,
        )
        out = {"ok": True, "eligible": eligible, "reason": reason, "cf_primary": cf_primary}
    else:
        out = ctrl.tick(is_local_leader=True, stopping=False)
    print(json.dumps(out, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
