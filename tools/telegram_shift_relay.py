#!/usr/bin/env python3
"""Standalone Telegram Shift Relay Coordinator (Cloud Automations + Cloudflare KV).

Modulo sperimentale completamente isolato (zero modifiche a `telegram_bridge.py`,
`telegram_poller.py`, `agy_keepalive.py` o al Cloudflare Worker `worker.js`).

Coordina la staffetta a turni (es. 08:00 / 12:00 / 16:00 / 20:00) tra uVM remote
separate sfruttando le azioni KV già attive sul Worker Cloudflare (`BRIDGE_STATE_KV`):
- `owner="tg_shift_relay"`: lease del turno attivo (`ttl_sec=420`, rinnovo ogni `300s`).
- `owner="tg_shift_handoff"`: segnale di richiesta cambio turno in caso di sovrapposizione.

Sottocomandi:
- `acquire`: verifica/negozia lo handover su Cloudflare KV, fa seeding locale dell'offset,
             acquisisce il lease, salva stato locale e avvia `telegram_poller.py`.
- `wait`:    polling su disco (`events_pending/`) identico a `telegram_bridge.py wait`,
             con scadenza oraria (`ends_at`), heartbeat KV periodico e rilevamento
             immediato di `tg_shift_handoff` -> emette `{"event": "shift_end", ...}`.
- `release`: arresta `telegram_poller.py`, invia conferma server-side `getUpdates(offset=N, timeout=0)`
             a Telegram, rilascia `tg_shift_relay` su Cloudflare KV salvando l'offset in `meta`.
- `status`:  diagnostica unificata (stato turno locale, poller, offset, Cloudflare KV).
"""

from __future__ import annotations

import argparse
import json
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.error
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any

# Assicura import puliti di `telegram_bridge` (tools/) e `email_tool` (<ENGINE_ROOT>)
_TOOLS_DIR = Path(__file__).resolve().parent
_ENGINE_ROOT = _TOOLS_DIR.parent
for _p in (str(_TOOLS_DIR), str(_ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import telegram_bridge as tb  # noqa: E402

try:
    import email_tool as _email_tool  # noqa: E402
except Exception:
    _email_tool = None  # type: ignore[assignment]

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except Exception:
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]

# Ensure UTF-8 stdout/stderr on Windows
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

DEFAULT_OWNER = "tg_shift_relay"
DEFAULT_HANDOFF_OWNER = "tg_shift_handoff"
DEFAULT_DURATION_MINUTES = 238.0
DEFAULT_MARGIN_SECONDS = 120.0
DEFAULT_MIN_SHIFT_MINUTES = 10.0
DEFAULT_ACQUIRE_TIMEOUT = 240.0
DEFAULT_ACQUIRE_POLL_INTERVAL = 5.0
DEFAULT_TTL_SEC = 600
DEFAULT_HEARTBEAT_SEC = 420.0
DEFAULT_HANDOFF_CHECK_INTERVAL = 15.0
DEFAULT_CONTEXT_KEY = "tg_session_context"
DEFAULT_CONTEXT_TTL_SEC = 172800  # 48h
DEFAULT_MAX_WAIT = 540.0
DEFAULT_WAIT_POLL_INTERVAL = 0.5
DEFAULT_COALESCE_MS = 1000
DEFAULT_HEALTH_STALE_SECONDS = 90.0
DEFAULT_REQUEUE_STALE_SECONDS = 600.0
DEFAULT_ACQUIRE_CF_RETRY_DELAYS: tuple[float, ...] = (1.5, 3.0)
DEFAULT_CF_PROMOTE_BACKOFF_STEPS: tuple[float, ...] = (30.0, 60.0, 120.0)
DEFAULT_PREFLIGHT_RETRY_DELAYS: tuple[float, ...] = (2.0,)
DEFAULT_NETWORK_DOWN_ABORT_SECONDS = 300.0
DEFAULT_NETWORK_DOWN_MIN_ERRORS = 10
_NETWORK_EGRESS_MARKERS = (
    "temporary failure in name resolution",
    "name or service not known",
    "nodename nor servname",
    "getaddrinfo failed",
    "network is unreachable",
    "connection refused",
    "connection reset",
    "timed out",
)
_NON_TRANSIENT_CF_ERRORS = frozenset({
    "email_tool_unavailable",
    "bridge_not_configured_or_disabled",
    "bridge_not_configured",
    "kv_not_configured",
})
DEFAULT_TZ = "Europe/Rome"
DEFAULT_SHIFT_SLOT_HOURS = "8,12,16,20,20:15"
DEFAULT_2H_SLOT_HOURS = "8,10,12,14,16,18,20,23"
DEFAULT_DAILY_END_TIME = "20:15"
DEFAULT_HARD_EVENING_END_TIME = "22:58"
DAILY_END_DISABLE_TOKENS = frozenset({"none", "off", "disabled", "false", "0"})
DEFAULT_QUOTA_BUDGET_KEY = "tg_quota_budget"
DEFAULT_QUOTA_BUDGET_TTL_SEC = 172800  # 48h
DEFAULT_DAILY_REMOTE_BUDGET_MINUTES = 735.0  # 12h 15m
DEFAULT_SHIFT_OVERHEAD_SECONDS = 240.0  # 4 min boot/idle tail per remote shift
DEFAULT_MORNING_RESERVE_MINUTES = 64.0  # reserves 08:00->09:00 + overhead for next morning

SHIFT_STATE_FILENAME = "shift_relay_state.json"
REMOTE_WATCHER_PID_FILENAME = "remote_watcher.pid"


# ---------------------------------------------------------------------------
# Shift Relay Official Cloud Automations Prompt (SSOT)
# ---------------------------------------------------------------------------

def build_shift_relay_prompt(slot_hours: str = DEFAULT_SHIFT_SLOT_HOURS) -> str:
    """Return the canonical Cloud Automations shift relay prompt (SSOT for Skill, Settings, Installer)."""
    clean_slots = str(slot_hours or DEFAULT_SHIFT_SLOT_HOURS).strip() or DEFAULT_SHIFT_SLOT_HOURS
    return (
        "Avvia il turno della staffetta Telegram Back-Office (Architettura Opzione C: tu sei l'Agente Padre su Flash; il Subagente Listener gira su flash_lite).\n"
        "\n"
        "1. Risolvi la root Engine (`<ENG_DIR>`): usa `.` se contiene `tools/telegram_shift_relay.py`, altrimenti `../back-office-agents-engine` (o `../back-office-agents-suite`). Esegui tutte le letture `Skills/` e tutti i comandi `python3 tools/...` da `<ENG_DIR>`. Leggi `<ENG_DIR>/Skills/SKILL_TELEGRAM_BRIDGE.md` (in particolare Sez. 2.5, 2.6, 6 e 7).\n"
        "2. Acquisisci il turno ed avvia poller + watcher remoto (`--remote-telegram` gestito automaticamente da `acquire`/`release`):\n"
        f"   `cd <ENG_DIR> && python3 tools/telegram_shift_relay.py acquire --slot-hours {clean_slots} --tz Europe/Rome --margin-seconds 120`\n"
        "   - Salva mentalmente `recent_context` restituito nel JSON di `acquire` (ultimi messaggi e `recent_media` con `file_id` del turno precedente).\n"
        "   - Se `acquire` esce con codice 3 (`previous_shift_still_active`, `outside_daily_window`, `local_pc_active` o `daily_budget_exhausted`), fermati e riporta l'esito.\n"
        "   - Se `acquire` esce con codice 4 (`network_egress_blocked`), NON spawnare il Listener: fermati subito e segnala il blocco DNS/egress verso `api.telegram.org` (verificare `Settings → Permissions → Remote → Network access rules → Read URLs`: `api.telegram.org`, `github.com`, `googleapis.com`, `pypi.org`, `pythonhosted.org` + l'hostname esatto del Worker Cloudflare `mail-bridge-<slug>.<subdominio>.workers.dev`, non il generico `workers.dev`).\n"
        "3. Spawna il Subagente Listener Ultra-Snello con `invoke_subagent(TypeName=\"self\", Model=\"flash_lite\", Role=\"Telegram Shift Listener\")` passando questo micro-prompt inline (sostituendo `<PARENT_CONV_ID>` con il tuo conversation ID e `<ENG_DIR>` con la root Engine risolta al punto 1):\n"
        "   \"Sei il Subagente Listener Ultra-Snello del turno Telegram. Agente Padre: <PARENT_CONV_ID>. Root Engine (`cwd`): <ENG_DIR>.\n"
        "   DIVIETO ASSOLUTO: NON leggere skill/AGENTS.md, NON elaborare richieste utente e NON chiamare mai send/send-document su Telegram (il feedback \"sta scrivendo...\" è gestito automaticamente dal Poller).\n"
        "   Lancia subito `cd <ENG_DIR> && python3 tools/telegram_shift_relay.py wait --max-wait 540` con `IsDaemon: false` e `WaitMsBeforeAsync: 500`.\n"
        "   Su uscita di `wait`:\n"
        "   - `idle`: rilancia subito `cd <ENG_DIR> && python3 tools/telegram_shift_relay.py wait --max-wait 540` senza testo superfluo.\n"
        "   - `telegram_message` / `telegram_batch` / `pending_events` (o qualsiasi evento con `must_forward_to_parent: true`): esegui SEMPRE tutti e 3 gli step seguenti IN ORDINE:\n"
        "     * Step A (SEMPRE OBBLIGATORIO PER OGNI EVENTO, SENZA ECCEZIONI): per TUTTI i `telegram_message`, `telegram_batch`, `pending_events` e `proactive_*` (inclusi saluti, test di presenza come 'sei in ascolto?'/'ci sei?', o brevi ack), inoltra SEMPRE l'intero payload JSON verbatim (senza riassumerlo né omettere campi) all'Agente Padre `<PARENT_CONV_ID>` via `send_message`. Per eventi `pending_events` / `proactive_*` (o con `do_not_execute_cli: true` / `listener_action: 'forward_verbatim_to_parent_only'`), DIVIETO ASSOLUTO di eseguire comandi CLI (`send`, `apply-triage`, ecc.), NON leggere `payload_path` e NON dichiarare mai che un'azione è stata eseguita. NON saltare mai `send_message` e NON decidere mai se un messaggio merita risposta.\n"
        "     * Step B (ack): esegui `cd <ENG_DIR> && python3 tools/telegram_bridge.py ack <id1> [id2 ...]`.\n"
        "     * Step C (loop): rilancia subito `cd <ENG_DIR> && python3 tools/telegram_shift_relay.py wait --max-wait 540` (`IsDaemon: false`, `WaitMsBeforeAsync: 500`).\n"
        "   - `poller_down`: 1 retry `cd <ENG_DIR> && python3 tools/telegram_bridge.py start-poller` (`IsDaemon: false`); se ok rilancia `wait`, altrimenti invia `POLLER_DOWN_ESCALATION` all'Agente Padre e fermati in `idle`.\n"
        "   - `shift_end`: invia `SHIFT_ENDED:<reason>` all'Agente Padre via `send_message` e fermati in `idle` (NON rilanciare `wait`).\n"
        "   - Errore quota/sandbox (`sandbox is stopped` / `today's allowance of remote agent environment time`): NON ritentare alcun comando, invia `SHIFT_QUOTA_EXHAUSTED` all'Agente Padre via `send_message` e fermati in `idle`.\"\n"
        "4. Regole operative per l'Agente Padre (Flash) quando ricevi messaggi dal Listener:\n"
        "   - **Continuità tra turni**: se l'utente fa riferimento a messaggi/foto/PDF precedenti, consulta `recent_context` e riscarica subito l'allegato con `python3 tools/telegram_shift_relay.py fetch-file --file-id <FILE_ID>`.\n"
        "   - **Google Drive (`SYS-007`)**: i documenti dell'utente vivono su Google Drive (`work_sources[]` e relativo `remote_folder_id` in `profilo_azienda.json`). Mai salvare documenti richiesti dall'utente solo sul disco effimero della VM dicendo di averli salvati su Drive.\n"
        "   - **Canale Telegram pulito**: VIETATO inviare `sidecar://`, `:3016`, path `/home/antigravity/...` o cornici `****`. Usa `send-document` per i file prodotti e `python3 tools/telegram_bridge.py send --chat-id <id> --text - <<'EOF'` per inviare risposte sicure senza perdita di backtick/ID.\n"
        "   - **Preavviso su lavori lunghi (> 30s)**: per risposte rapide (< 30s) rispondi direttamente senza preavviso (il Poller mostra già \"sta scrivendo...\"). Se invece stimi che la richiesta richiederà **più di 30 secondi** (ricerche multi-file/Drive, generazione documenti/PDF, procedure `PROC-xxx`, elaborazioni audio/video/MIDI o delega a Worker), **PRIMA** di avviare i tool pesanti invia subito 1 breve messaggio naturale e contestuale con `python3 tools/telegram_bridge.py send --chat-id <id> --text \"...\" --keep-typing` annunciando su cosa stai lavorando (evita frasi generiche tipo \"Ricevuto...\"). `--keep-typing` rinnova \"sta scrivendo...\" fino a 8 min e disattiva il fallback automatico del Poller a 35s.\n"
        "   - **Eventi proattivi (`proactive_*` / `payload_path`) & Silenziamento (`mute`/`unmute`)**: i `remind_only` arrivano già in invio diretto 0-token dal watcher (salvati in `recent_context`). Se il Listener inoltra un evento proattivo con `payload_path`, leggi prima quel file JSON (conservato 24h in `events_pending/assets/<event_id>/payload.json`) per ottenere `prompt`, `triage_context` e `target_chat_ids` completi. Rispondi su `--bot manager` in modo asciutto e conclusivo (senza proporre di *\"gestirlo qui\"* né *\"posticipare di 10 minuti\"*). Su brevi ack (`\"Ok\"`, `\"Grazie\"`) rispondi in modo minimale (`👍`). Se l'utente chiede di sospendere gli avvisi temporaneamente, usa `python3 tools/watcher/backoffice_watcher.py mute --until <afternoon|evening|+2h|HH:MM> --json` (o `unmute --json` per riattivarli).\n"
        "   - **Anti-Bluff**: se una fonte/foto/documento manca davvero anche dopo aver controllato `recent_context` e Google Drive, fermati subito al 1° messaggio e chiedilo esplicitamente — mai inventare dati, farmaci, dosaggi o risposte generiche.\n"
        "5. Chiusura turno: quando ricevi `SHIFT_ENDED:<reason>`, completa eventuali lavorazioni utente già avviate, arresta eventuali daemon in background (`manage_task(Action=\"kill\")`), esegui `python3 tools/telegram_shift_relay.py release --reason <reason>` e chiudi la chat senza rilanciare `wait` (se `<reason>` è `network_egress_blocked`, segnala chiaramente il blocco DNS/allowlist nel riepilogo finale). Se ricevi `SHIFT_QUOTA_EXHAUSTED` (sandbox già fermata per esaurimento quota giornaliera), NON eseguire `release` né altri comandi sulla VM (il lease KV scade automaticamente in 10 minuti) e chiudi la chat segnalando l'attesa del reset (`00:00 PT` / `09:00 CET`)."
    )


# ---------------------------------------------------------------------------
# Timezone (Pure Stdlib Fallback for Europe/Rome on Windows without tzdata)
# ---------------------------------------------------------------------------

def _last_sunday_of_month(year: int, month: int) -> int:
    """Return day-of-month (1..31) for the last Sunday of `month` in `year`."""
    if month == 12:
        next_month = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        next_month = datetime(year, month + 1, 1, tzinfo=timezone.utc)
    last_day = next_month - timedelta(days=1)
    # weekday(): Monday=0 ... Sunday=6
    offset_to_sunday = (last_day.weekday() + 1) % 7
    return last_day.day - offset_to_sunday


class _EuropeRomeFallbackTZ(tzinfo):
    """Pure-stdlib EU CET/CEST timezone (last Sunday Mar 01:00 UTC -> Oct 01:00 UTC)."""

    def _is_dst_local(self, dt: datetime | None) -> bool:
        if dt is None:
            return False
        local_naive = dt.replace(tzinfo=None)
        year = local_naive.year
        dst_start_local = datetime(year, 3, _last_sunday_of_month(year, 3), 2, 0)
        dst_end_ambig_start = datetime(year, 10, _last_sunday_of_month(year, 10), 2, 0)
        dst_end_local = datetime(year, 10, _last_sunday_of_month(year, 10), 3, 0)
        if local_naive < dst_start_local or local_naive >= dst_end_local:
            return False
        if dst_end_ambig_start <= local_naive < dst_end_local:
            return getattr(dt, "fold", 0) == 0
        return True

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=2 if self._is_dst_local(dt) else 1)

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=1 if self._is_dst_local(dt) else 0)

    def tzname(self, dt: datetime | None) -> str:
        return "CEST" if self._is_dst_local(dt) else "CET"

    def fromutc(self, dt: datetime) -> datetime:
        if dt.tzinfo is not self:
            raise ValueError("fromutc: dt.tzinfo is not self")
        utc_naive = dt.replace(tzinfo=None)
        year = utc_naive.year
        dst_start_utc = datetime(year, 3, _last_sunday_of_month(year, 3), 1, 0)
        dst_end_utc = datetime(year, 10, _last_sunday_of_month(year, 10), 1, 0)
        if dst_start_utc <= utc_naive < dst_end_utc:
            return (utc_naive + timedelta(hours=2)).replace(tzinfo=self, fold=0)
        fold = 1 if (dst_end_utc <= utc_naive < dst_end_utc + timedelta(hours=1)) else 0
        return (utc_naive + timedelta(hours=1)).replace(tzinfo=self, fold=fold)


def _nth_sunday_of_month(year: int, month: int, nth: int) -> int:
    """Return day-of-month (1..31) for the `nth` Sunday (1-indexed) of `month` in `year`."""
    first_day = datetime(year, month, 1, tzinfo=timezone.utc)
    # weekday(): Monday=0 ... Sunday=6
    offset_to_first_sunday = (6 - first_day.weekday()) % 7
    return 1 + offset_to_first_sunday + (max(1, int(nth)) - 1) * 7


class _AmericaLosAngelesFallbackTZ(tzinfo):
    """Pure-stdlib US Pacific PST/PDT timezone (2nd Sunday Mar 02:00 -> 1st Sunday Nov 02:00)."""

    def _is_dst_local(self, dt: datetime | None) -> bool:
        if dt is None:
            return False
        local_naive = dt.replace(tzinfo=None)
        year = local_naive.year
        dst_start_local = datetime(year, 3, _nth_sunday_of_month(year, 3, 2), 2, 0)
        dst_end_ambig_start = datetime(year, 11, _nth_sunday_of_month(year, 11, 1), 1, 0)
        dst_end_local = datetime(year, 11, _nth_sunday_of_month(year, 11, 1), 2, 0)
        if local_naive < dst_start_local or local_naive >= dst_end_local:
            return False
        if dst_end_ambig_start <= local_naive < dst_end_local:
            return getattr(dt, "fold", 0) == 0
        return True

    def utcoffset(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=-7 if self._is_dst_local(dt) else -8)

    def dst(self, dt: datetime | None) -> timedelta:
        return timedelta(hours=1 if self._is_dst_local(dt) else 0)

    def tzname(self, dt: datetime | None) -> str:
        return "PDT" if self._is_dst_local(dt) else "PST"

    def fromutc(self, dt: datetime) -> datetime:
        if dt.tzinfo is not self:
            raise ValueError("fromutc: dt.tzinfo is not self")
        utc_naive = dt.replace(tzinfo=None)
        year = utc_naive.year
        dst_start_utc = datetime(year, 3, _nth_sunday_of_month(year, 3, 2), 10, 0)
        dst_end_utc = datetime(year, 11, _nth_sunday_of_month(year, 11, 1), 9, 0)
        if dst_start_utc <= utc_naive < dst_end_utc:
            return (utc_naive - timedelta(hours=7)).replace(tzinfo=self, fold=0)
        fold = 1 if (dst_end_utc <= utc_naive < dst_end_utc + timedelta(hours=1)) else 0
        return (utc_naive - timedelta(hours=8)).replace(tzinfo=self, fold=fold)


def _resolve_timezone(tz_name: str | None) -> tzinfo:
    name = (tz_name or DEFAULT_TZ).strip()
    if name.upper() == "UTC":
        return timezone.utc
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    low = name.lower()
    if low in ("europe/rome", "cet", "cest", "rome", "italy"):
        return _EuropeRomeFallbackTZ()
    if low in ("america/los_angeles", "us/pacific", "pt", "pst", "pdt"):
        return _AmericaLosAngelesFallbackTZ()
    return timezone.utc


def pt_billing_day_key(ts: float) -> str:
    """Return `YYYY-MM-DD` billing day key in `America/Los_Angeles` (Google reset `00:00 PT`)."""
    pt_tz = _resolve_timezone("America/Los_Angeles")
    return datetime.fromtimestamp(float(ts), tz=pt_tz).strftime("%Y-%m-%d")


def split_interval_by_pt_day(start_ts: float, end_ts: float) -> dict[str, float]:
    """Split `[start_ts, end_ts]` seconds accurately across `00:00 America/Los_Angeles` boundaries."""
    s = float(start_ts)
    e = float(end_ts)
    if e <= s:
        return {}
    pt_tz = _resolve_timezone("America/Los_Angeles")
    out: dict[str, float] = {}
    cur = s
    for _ in range(14):  # safety cap for multi-day intervals
        if cur >= e:
            break
        cur_dt = datetime.fromtimestamp(cur, tz=pt_tz)
        day_key = cur_dt.strftime("%Y-%m-%d")
        next_date = cur_dt.date() + timedelta(days=1)
        next_midnight = datetime(next_date.year, next_date.month, next_date.day, 0, 0, 0, tzinfo=pt_tz).timestamp()
        if next_midnight <= cur:
            next_midnight = cur + 86400.0
        chunk_end = min(e, next_midnight)
        delta = max(0.0, chunk_end - cur)
        if delta > 0:
            out[day_key] = out.get(day_key, 0.0) + delta
        cur = chunk_end
    return out


def parse_time_hhmm(raw: str | int | tuple[int, int] | None) -> tuple[int, int]:
    """Parse `'H'`, `'HH'`, `'H:MM'`, `'HH:MM'`, int hour, or `(h, m)` tuple into `(hour, minute)`."""
    if raw is None:
        raise ValueError("Orario mancante.")
    if isinstance(raw, tuple) and len(raw) == 2:
        h, m = int(raw[0]), int(raw[1])
    elif isinstance(raw, bool):
        raise ValueError(f"Orario non valido: {raw!r}")
    elif isinstance(raw, int):
        h, m = raw, 0
    else:
        text = str(raw).strip()
        if not text:
            raise ValueError("Orario vuoto.")
        if ":" in text:
            parts = text.split(":", 1)
            if not parts[0].strip().isdigit() or not parts[1].strip().isdigit():
                raise ValueError(f"Orario non valido: {raw!r}")
            h, m = int(parts[0].strip()), int(parts[1].strip())
        else:
            if not text.isdigit():
                raise ValueError(f"Orario non valido: {raw!r}")
            h, m = int(text), 0
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"Orario fuori intervallo (00:00..23:59): {raw!r}")
    return h, m


def parse_slot_times(raw: str | list[Any] | tuple[Any, ...] | None) -> list[tuple[int, int]]:
    """Parse comma-separated slots (e.g. `'8,12,16,20,20:15'`) into sorted unique `(hour, minute)` tuples."""
    if raw is None:
        return []
    items: list[Any]
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = [p.strip() for p in str(raw).split(",") if p.strip()]
    cleaned = sorted({parse_time_hhmm(item) for item in items})
    if not cleaned:
        raise ValueError("slot_hours deve contenere almeno un orario valido (00:00..23:59).")
    return cleaned


def parse_slot_hours(raw: str | list[int] | tuple[int, ...] | None) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        vals = [int(x) for x in raw]
    else:
        parts = [p.strip() for p in str(raw).split(",") if p.strip()]
        vals = [int(p) for p in parts]
    cleaned = sorted({h for h in vals if 0 <= h <= 23})
    if not cleaned:
        raise ValueError("slot_hours deve contenere almeno un'ora valida (0..23).")
    return cleaned


def _resolve_effective_daily_end_time(
    explicit_daily_end_time: str | None = None,
) -> tuple[str | None, str]:
    """Resolve effective daily end-time cap `(HH:MM | None, source)` with CLI > profile > engine default."""
    if explicit_daily_end_time is not None and str(explicit_daily_end_time).strip() != "":
        raw = str(explicit_daily_end_time).strip()
        if raw.lower() in DAILY_END_DISABLE_TOKENS:
            return None, "disabled"
        h, m = parse_time_hhmm(raw)
        return f"{h:02d}:{m:02d}", "cli"

    try:
        tg_cfg = tb.load_telegram_profile_config()
        sr_cfg = tg_cfg.get("shift_relay") if isinstance(tg_cfg, dict) else None
        if isinstance(sr_cfg, dict) and sr_cfg.get("daily_end_time") is not None:
            raw_prof = str(sr_cfg.get("daily_end_time")).strip()
            if raw_prof:
                if raw_prof.lower() in DAILY_END_DISABLE_TOKENS:
                    return None, "disabled"
                h, m = parse_time_hhmm(raw_prof)
                return f"{h:02d}:{m:02d}", "profile"
    except Exception:
        pass

    h, m = parse_time_hhmm(DEFAULT_DAILY_END_TIME)
    return f"{h:02d}:{m:02d}", "engine_default"


def _compute_daily_cap_ts(now_ts: float, daily_end_time: str | int | tuple[int, int], tz: tzinfo) -> float:
    cap_h, cap_m = parse_time_hhmm(daily_end_time)
    now_local = datetime.fromtimestamp(now_ts, tz=tz)
    cap_dt = datetime(now_local.year, now_local.month, now_local.day, cap_h, cap_m, 0, tzinfo=tz)
    return cap_dt.timestamp()


def compute_shift_ends_at(
    *,
    now_ts: float | None = None,
    duration_minutes: float | None = None,
    slot_hours: str | list[Any] | tuple[Any, ...] | None = None,
    tz_name: str = DEFAULT_TZ,
    margin_seconds: float = DEFAULT_MARGIN_SECONDS,
    min_shift_minutes: float = DEFAULT_MIN_SHIFT_MINUTES,
    daily_end_time: str | int | tuple[int, int] | None = None,
) -> float:
    """Compute Unix timestamp for shift end (`duration_minutes` or aligned `slot_hours`, optional `daily_end_time` cap)."""
    now = float(time.time() if now_ts is None else now_ts)

    if duration_minutes is not None:
        return now + max(1.0, float(duration_minutes) * 60.0)

    slots = parse_slot_times(slot_hours)
    if not slots:
        return now + DEFAULT_DURATION_MINUTES * 60.0

    tz = _resolve_timezone(tz_name)
    now_local = datetime.fromtimestamp(now, tz=tz)
    min_target_ts = now + max(0.0, float(min_shift_minutes) * 60.0)
    margin = max(0.0, float(margin_seconds))

    candidates: list[float] = []
    for day_offset in (0, 1, 2):
        day_date = (now_local + timedelta(days=day_offset)).date()
        for hour, minute in slots:
            slot_dt = datetime(day_date.year, day_date.month, day_date.day, hour, minute, 0, tzinfo=tz)
            slot_ts = slot_dt.timestamp()
            if slot_ts >= min_target_ts:
                candidates.append(slot_ts - margin)

    if not candidates:
        target = now + DEFAULT_DURATION_MINUTES * 60.0
    else:
        target = min(candidates)

    if daily_end_time is not None:
        cap_ts = _compute_daily_cap_ts(now, daily_end_time, tz)
        if now < cap_ts and target > cap_ts:
            target = cap_ts

    return max(target, now + 10.0)


# ---------------------------------------------------------------------------
# Cloudflare KV Presence Bridge Wrappers (Fail-Safe)
# ---------------------------------------------------------------------------

def _cf_presence_status(owner: str, timeout: int = 5) -> dict[str, Any]:
    if _email_tool is None or not hasattr(_email_tool, "bridge_presence_status"):
        return {"ok": False, "kv_configured": False, "active": False, "owner": owner, "error": "email_tool_unavailable"}
    try:
        res = _email_tool.bridge_presence_status(owner=owner, timeout=timeout)
        return res if isinstance(res, dict) else {"ok": False, "kv_configured": False, "active": False, "owner": owner}
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "active": False, "owner": owner, "error": str(exc)}


def _cf_presence_heartbeat(
    owner: str,
    ttl_sec: int,
    meta: dict[str, Any] | None = None,
    timeout: int = 5,
) -> dict[str, Any]:
    if _email_tool is None or not hasattr(_email_tool, "bridge_presence_heartbeat"):
        return {"ok": False, "kv_configured": False, "owner": owner, "error": "email_tool_unavailable"}
    try:
        res = _email_tool.bridge_presence_heartbeat(owner=owner, ttl_sec=ttl_sec, meta=meta, timeout=timeout)
        return res if isinstance(res, dict) else {"ok": False, "kv_configured": False, "owner": owner}
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "owner": owner, "error": str(exc)}


def _cf_presence_release(
    owner: str,
    meta: dict[str, Any] | None = None,
    timeout: int = 5,
) -> dict[str, Any]:
    if _email_tool is None or not hasattr(_email_tool, "bridge_presence_release"):
        return {"ok": False, "kv_configured": False, "released": False, "owner": owner, "error": "email_tool_unavailable"}
    try:
        res = _email_tool.bridge_presence_release(owner=owner, meta=meta, timeout=timeout)
        return res if isinstance(res, dict) else {"ok": False, "kv_configured": False, "released": False, "owner": owner}
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "released": False, "owner": owner, "error": str(exc)}


def _cf_kv_get(key: str, timeout: int = 5) -> dict[str, Any]:
    if _email_tool is None or not hasattr(_email_tool, "bridge_kv_get"):
        return {"ok": False, "kv_configured": False, "found": False, "key": key, "value": None, "error": "email_tool_unavailable"}
    try:
        res = _email_tool.bridge_kv_get(key=key, timeout=timeout)
        return res if isinstance(res, dict) else {"ok": False, "kv_configured": False, "found": False, "key": key, "value": None}
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "found": False, "key": key, "value": None, "error": str(exc)}


def _cf_kv_put(
    key: str,
    value: Any,
    ttl_sec: int = DEFAULT_CONTEXT_TTL_SEC,
    timeout: int = 5,
) -> dict[str, Any]:
    if _email_tool is None or not hasattr(_email_tool, "bridge_kv_put"):
        return {"ok": False, "kv_configured": False, "key": key, "error": "email_tool_unavailable"}
    try:
        res = _email_tool.bridge_kv_put(key=key, value=value, ttl_sec=ttl_sec, timeout=timeout)
        return res if isinstance(res, dict) else {"ok": False, "kv_configured": False, "key": key}
    except Exception as exc:
        return {"ok": False, "kv_configured": False, "key": key, "error": str(exc)}


def _is_cf_transient_error(res: dict[str, Any] | None) -> bool:
    """Return True if a Cloudflare KV response looks like a transient DNS/network/runtime failure."""
    if not isinstance(res, dict):
        return True
    if res.get("ok") and res.get("kv_configured"):
        return False
    # Worker reachable and explicitly reported no KV binding configured
    if res.get("ok") is True and res.get("kv_configured") is False:
        return False
    if res.get("configured") is False:
        return False
    err_low = str(res.get("error") or "").strip().lower()
    if err_low in _NON_TRANSIENT_CF_ERRORS:
        return False
    return True


def _cf_call_with_transient_retry(
    fn: Any,
    *,
    retry_delays: tuple[float, ...] = DEFAULT_ACQUIRE_CF_RETRY_DELAYS,
) -> tuple[dict[str, Any], int]:
    """Call a KV wrapper with brief retries on transient DNS/network errors."""
    res = fn()
    retries_used = 0
    for delay in retry_delays:
        if isinstance(res, dict) and res.get("ok") and res.get("kv_configured"):
            break
        if not _is_cf_transient_error(res):
            break
        if delay > 0:
            time.sleep(delay)
        retries_used += 1
        res = fn()
    return (res if isinstance(res, dict) else {"ok": False, "kv_configured": False}), retries_used


# ---------------------------------------------------------------------------
# Rolling Session Handover Sync (Local <-> Cloudflare KV)
# ---------------------------------------------------------------------------

def _sync_handover_to_cf(
    data_dir: Path,
    *,
    context_key: str = DEFAULT_CONTEXT_KEY,
    ttl_sec: int = DEFAULT_CONTEXT_TTL_SEC,
    force: bool = False,
) -> dict[str, Any]:
    """Push local `session_handover.json` to Cloudflare KV only when dirty (or `force=True`)."""
    state = tb.load_session_handover(data_dir)
    messages = state.get("messages") or []
    recent_media = state.get("recent_media") or []
    updated_at = float(state.get("updated_at") or 0.0)
    last_synced_at = float(state.get("last_synced_at") or 0.0)

    if not messages and not recent_media:
        return {"ok": True, "skipped": True, "reason": "empty"}
    if not force and updated_at <= last_synced_at:
        return {"ok": True, "skipped": True, "reason": "clean"}

    payload = {
        "messages": messages,
        "recent_media": recent_media,
        "updated_at": updated_at,
    }
    res = _cf_kv_put(context_key, payload, ttl_sec=ttl_sec)
    if res.get("ok") and res.get("kv_configured"):
        state["last_synced_at"] = updated_at
        try:
            tb._atomic_write_json(tb._session_handover_path(data_dir), state)
        except Exception:
            pass
    return res


def _load_handover_from_cf(
    data_dir: Path,
    *,
    context_key: str = DEFAULT_CONTEXT_KEY,
    use_cf: bool = True,
) -> dict[str, Any]:
    """Load rolling session handover from Cloudflare KV (or local file if `use_cf=False`) and seed local state."""
    local_state = tb.load_session_handover(data_dir)
    local_updated = float(local_state.get("updated_at") or 0.0)

    if use_cf:
        res = _cf_kv_get(context_key)
        if res.get("ok") and res.get("kv_configured") and res.get("found") and isinstance(res.get("value"), dict):
            val = res["value"]
            remote_msgs = val.get("messages") if isinstance(val.get("messages"), list) else []
            remote_media = val.get("recent_media") if isinstance(val.get("recent_media"), list) else []
            try:
                remote_updated = float(val.get("updated_at") or 0.0)
            except Exception:
                remote_updated = 0.0
            if (not local_state["messages"] and not local_state["recent_media"]) or remote_updated >= local_updated:
                seeded = {
                    "messages": [m for m in remote_msgs if isinstance(m, dict)][-tb.HANDOVER_MAX_MESSAGES:],
                    "recent_media": [m for m in remote_media if isinstance(m, dict)][-tb.HANDOVER_MAX_MEDIA:],
                    "updated_at": remote_updated,
                    "last_synced_at": remote_updated,
                }
                try:
                    tb._atomic_write_json(tb._session_handover_path(data_dir), seeded)
                except Exception:
                    pass
                return {
                    "loaded": True,
                    "source": "cloudflare_kv",
                    "messages_count": len(seeded["messages"]),
                    "recent_media_count": len(seeded["recent_media"]),
                    "messages": seeded["messages"],
                    "recent_media": seeded["recent_media"],
                    "updated_at": seeded["updated_at"],
                }

    has_local = bool(local_state["messages"] or local_state["recent_media"])
    return {
        "loaded": has_local,
        "source": "local" if has_local else "none",
        "messages_count": len(local_state["messages"]),
        "recent_media_count": len(local_state["recent_media"]),
        "messages": local_state["messages"],
        "recent_media": local_state["recent_media"],
        "updated_at": local_updated,
    }


def _merge_handover_with_cf(
    data_dir: Path,
    *,
    context_key: str = DEFAULT_CONTEXT_KEY,
    ttl_sec: int = DEFAULT_CONTEXT_TTL_SEC,
) -> dict[str, Any]:
    """Merge remote Cloudflare KV handover context with local state on late promotion."""
    local_state = tb.load_session_handover(data_dir)
    local_msgs = [m for m in (local_state.get("messages") or []) if isinstance(m, dict)]
    local_media = [m for m in (local_state.get("recent_media") or []) if isinstance(m, dict)]
    local_updated = float(local_state.get("updated_at") or 0.0)
    local_synced = float(local_state.get("last_synced_at") or 0.0)

    res = _cf_kv_get(context_key)
    if res.get("ok") and res.get("kv_configured") and res.get("found") and isinstance(res.get("value"), dict):
        val = res["value"]
        remote_msgs = [m for m in (val.get("messages") or []) if isinstance(m, dict)]
        remote_media = [m for m in (val.get("recent_media") or []) if isinstance(m, dict)]
        try:
            remote_updated = float(val.get("updated_at") or 0.0)
        except Exception:
            remote_updated = 0.0

        if not local_msgs and not local_media:
            seeded = {
                "messages": remote_msgs[-tb.HANDOVER_MAX_MESSAGES:],
                "recent_media": remote_media[-tb.HANDOVER_MAX_MEDIA:],
                "updated_at": remote_updated,
                "last_synced_at": remote_updated,
            }
            try:
                tb._atomic_write_json(tb._session_handover_path(data_dir), seeded)
            except Exception:
                pass
            return {
                "ok": True,
                "merged": False,
                "source": "cloudflare_kv",
                "messages_count": len(seeded["messages"]),
                "recent_media_count": len(seeded["recent_media"]),
            }

        seen_msg_keys: set[tuple[Any, ...]] = set()
        merged_msgs: list[dict[str, Any]] = []
        for m in remote_msgs + local_msgs:
            try:
                ts_val = round(float(m.get("ts") or 0.0), 3)
            except Exception:
                ts_val = 0.0
            key = (
                m.get("dir") or m.get("direction"),
                str(m.get("chat_id") or ""),
                str(m.get("bot_role") or ""),
                ts_val,
                str(m.get("text") or "")[:160],
            )
            if key in seen_msg_keys:
                continue
            seen_msg_keys.add(key)
            merged_msgs.append(m)
        merged_msgs.sort(key=lambda m: float(m.get("ts") or 0.0))
        merged_msgs = merged_msgs[-tb.HANDOVER_MAX_MESSAGES:]

        media_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
        media_order: list[tuple[Any, ...]] = []
        for m in remote_media + local_media:
            fid = str(m.get("file_id") or "").strip()
            if fid:
                mkey: tuple[Any, ...] = ("fid", fid)
            else:
                try:
                    mts = round(float(m.get("ts") or 0.0), 3)
                except Exception:
                    mts = 0.0
                mkey = ("ts", mts, str(m.get("filename") or ""))
            if mkey not in media_by_key:
                media_order.append(mkey)
            media_by_key[mkey] = m
        merged_media = [media_by_key[k] for k in media_order]
        merged_media.sort(key=lambda m: float(m.get("ts") or 0.0))
        merged_media = merged_media[-tb.HANDOVER_MAX_MEDIA:]

        merged_updated = max(local_updated, remote_updated)
        if merged_updated <= 0.0:
            merged_updated = time.time()
        merged_state = {
            "messages": merged_msgs,
            "recent_media": merged_media,
            "updated_at": merged_updated,
            "last_synced_at": local_synced,
        }
        try:
            tb._atomic_write_json(tb._session_handover_path(data_dir), merged_state)
        except Exception:
            pass
        return _sync_handover_to_cf(data_dir, context_key=context_key, ttl_sec=ttl_sec, force=True)

    if local_msgs or local_media:
        return _sync_handover_to_cf(data_dir, context_key=context_key, ttl_sec=ttl_sec, force=False)
    return {"ok": True, "skipped": True, "reason": "empty"}


def _is_network_egress_error(exc_or_msg: BaseException | str) -> bool:
    """Return True if an exception or message indicates a DNS/network egress failure (not HTTP 4xx/5xx)."""
    if isinstance(exc_or_msg, urllib.error.HTTPError):
        return False
    if isinstance(exc_or_msg, (urllib.error.URLError, socket.gaierror, TimeoutError, ConnectionError, OSError)):
        return True
    msg = str(exc_or_msg or "").strip().lower()
    return any(marker in msg for marker in _NETWORK_EGRESS_MARKERS)


def _preflight_telegram_api(
    *,
    timeout: int = 5,
    retry_delays: tuple[float, ...] = DEFAULT_PREFLIGHT_RETRY_DELAYS,
) -> dict[str, Any]:
    """Quick fail-fast Telegram `getMe` check before acquiring a shift lease or starting daemons."""
    try:
        bot_configs = tb.resolve_active_bot_configs()
    except Exception as exc:
        return {"ok": True, "skipped": True, "reason": f"resolve_active_bot_configs_error: {str(exc)[:160]}"}
    token = ""
    for cfg in (bot_configs or []):
        cand = str(cfg.get("token") or "").strip() if isinstance(cfg, dict) else ""
        if cand:
            token = cand
            break
    if not token:
        return {"ok": True, "skipped": True, "reason": "no_bot_token"}

    delays: tuple[float, ...] = (0.0,) + tuple(float(d) for d in (retry_delays or ()))
    attempts = 0
    last_err = ""
    for idx, delay in enumerate(delays):
        if idx > 0 and delay > 0:
            time.sleep(delay)
        attempts += 1
        try:
            resp = tb.telegram_api_call(token, "getMe", None, timeout=timeout)
            if isinstance(resp, dict) and resp.get("ok"):
                return {"ok": True, "skipped": False, "attempts": attempts}
            err_msg = str((resp or {}).get("description") or resp or "telegram_getme_failed")[:300]
            return {"ok": False, "network_error": False, "attempts": attempts, "error": err_msg}
        except Exception as exc:
            last_err = str(exc)[:300]
            if not _is_network_egress_error(exc):
                return {"ok": False, "network_error": False, "attempts": attempts, "error": last_err}
    return {"ok": False, "network_error": True, "attempts": attempts, "error": last_err}


def _check_poller_network_circuit_breaker(
    health: dict[str, Any] | None,
    *,
    now_wall: float,
    abort_seconds: float,
    min_errors: int,
) -> dict[str, Any] | None:
    """Return diagnostic dict when poller reports sustained network/DNS outage beyond threshold."""
    if abort_seconds <= 0 or not isinstance(health, dict):
        return None
    if str(health.get("network_status") or "").strip().lower() != "degraded":
        return None
    consecutive = int(health.get("consecutive_errors") or 0)
    if consecutive < max(1, int(min_errors)):
        return None
    down_since = health.get("network_down_since_ts")
    if not isinstance(down_since, (int, float)):
        return None
    down_seconds = float(now_wall) - float(down_since)
    if down_seconds < float(abort_seconds):
        return None
    return {
        "down_seconds": round(down_seconds, 1),
        "consecutive_errors": consecutive,
        "last_error": health.get("last_error"),
        "last_poll_ok_ts": health.get("last_poll_ok_ts"),
    }


def _is_proactive_watcher_event(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    src = str(item.get("source") or "").strip().lower()
    evt = str(item.get("event") or "").strip().lower()
    return src == "backoffice_watcher" or evt.startswith("proactive_")


def _build_inert_proactive_envelope(data_dir: Path, item: dict[str, Any]) -> dict[str, Any]:
    """Strip imperative fields (`prompt`, `triage_context`, `target_chat_ids`) before returning to `flash_lite`."""
    event_id = str(item.get("event_id") or f"proactive_{int(time.time() * 1000)}")
    raw_payload_path = str(item.get("payload_path") or "").strip()
    payload_path: Path | None = None
    if raw_payload_path:
        cand = Path(raw_payload_path)
        if cand.is_file():
            payload_path = cand
    if payload_path is None:
        payload_path = data_dir / "events_pending" / "assets" / event_id / "payload.json"
        try:
            full_item = dict(item)
            full_item["event_id"] = event_id
            full_item["payload_path"] = str(payload_path)
            tb._atomic_write_json(payload_path, full_item)
        except Exception:
            pass

    env: dict[str, Any] = {
        "event_id": event_id,
        "event": str(item.get("event") or "proactive_event"),
        "source": str(item.get("source") or "backoffice_watcher"),
        "must_forward_to_parent": True,
        "listener_action": "forward_verbatim_to_parent_only",
        "do_not_execute_cli": True,
        "summary": str(item.get("summary") or item.get("notification_title") or item.get("title") or ""),
        "payload_path": str(payload_path),
        "ts": item.get("ts") or time.time(),
    }
    for opt_k in ("proactive_source", "action", "rule_id", "watcher_event_id"):
        if item.get(opt_k) is not None and item.get(opt_k) != "":
            env[opt_k] = item[opt_k]
    return env


def _sanitize_event_for_listener(data_dir: Path, event: dict[str, Any]) -> dict[str, Any]:
    """Attach symmetric forward markers and replace proactive watcher payloads with inert envelopes."""
    if not isinstance(event, dict):
        return event
    evt_type = str(event.get("event") or "")
    if evt_type == "pending_events" and isinstance(event.get("events"), list):
        sanitized_items: list[Any] = []
        proactive_count = 0
        for it in event["events"]:
            if _is_proactive_watcher_event(it):
                sanitized_items.append(_build_inert_proactive_envelope(data_dir, it))
                proactive_count += 1
            else:
                sanitized_items.append(it)
        out = dict(event)
        out["events"] = sanitized_items
        out["must_forward_to_parent"] = True
        if sanitized_items and proactive_count == len(sanitized_items):
            out["listener_action"] = "forward_verbatim_to_parent_only"
            out["do_not_execute_cli"] = True
        else:
            out["listener_action"] = "forward_to_parent"
        return out
    if evt_type == "telegram_batch":
        out = dict(event)
        if isinstance(event.get("other_events"), list):
            out["other_events"] = [
                _build_inert_proactive_envelope(data_dir, it) if _is_proactive_watcher_event(it) else it
                for it in event["other_events"]
            ]
        out["must_forward_to_parent"] = True
        out["listener_action"] = "forward_to_parent"
        return out
    if _is_proactive_watcher_event(event):
        return _build_inert_proactive_envelope(data_dir, event)
    out = dict(event)
    out["must_forward_to_parent"] = True
    out["listener_action"] = "forward_to_parent"
    return out


def _record_incoming_event_to_handover(data_dir: Path, event: dict[str, Any]) -> None:
    """Best-effort record authorized incoming Telegram message(s) and media file_ids into local handover."""
    try:
        evt_type = str(event.get("event") or "")
        if evt_type == "telegram_message":
            auth = event.get("auth")
            if isinstance(auth, dict) and auth.get("status") == "unknown_unverified":
                return
            sender = str(event.get("sender") or event.get("username") or event.get("from_name") or "").strip()
            tb.append_session_handover(
                data_dir,
                direction="in",
                chat_id=str(event.get("chat_id") or ""),
                bot_role=str(event.get("bot_role") or "assistant"),
                sender=sender,
                text=str(event.get("text") or ""),
                media=event.get("media") if isinstance(event.get("media"), list) else None,
                ts=event.get("ts") if isinstance(event.get("ts"), (int, float)) else None,
            )
        elif evt_type == "telegram_batch":
            groups = event.get("user_groups")
            if not isinstance(groups, list):
                return
            for grp in groups:
                if not isinstance(grp, dict):
                    continue
                if str(grp.get("auth_status") or "") == "unknown_unverified":
                    continue
                sender = str(grp.get("sender") or grp.get("username") or "").strip()
                text = str(grp.get("combined_text") or "").strip()
                if not text and isinstance(grp.get("messages"), list):
                    text = "\n".join(str(m.get("text") or "").strip() for m in grp["messages"] if isinstance(m, dict) and m.get("text"))
                tb.append_session_handover(
                    data_dir,
                    direction="in",
                    chat_id=str(grp.get("chat_id") or ""),
                    bot_role=str(grp.get("bot_role") or "assistant"),
                    sender=sender,
                    text=text,
                    media=grp.get("media") if isinstance(grp.get("media"), list) else None,
                )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Dynamic KV Quota Budget (`state:tg_quota_budget`)
# ---------------------------------------------------------------------------

def _normalize_budget_doc(raw: Any, *, now_ts: float | None = None) -> dict[str, Any]:
    now = float(time.time() if now_ts is None else now_ts)
    doc: dict[str, Any] = {"days": {}, "updated_at": round(now, 1)}
    if isinstance(raw, dict):
        raw_days = raw.get("days")
        if isinstance(raw_days, dict):
            pt_tz = _resolve_timezone("America/Los_Angeles")
            cutoff_key = (datetime.fromtimestamp(now, tz=pt_tz).date() - timedelta(days=3)).strftime("%Y-%m-%d")
            cleaned_days: dict[str, Any] = {}
            for day_k, day_v in raw_days.items():
                if not isinstance(day_k, str) or day_k < cutoff_key or not isinstance(day_v, dict):
                    continue
                shifts = day_v.get("shifts") if isinstance(day_v.get("shifts"), dict) else {}
                local_shifts = day_v.get("local_shifts") if isinstance(day_v.get("local_shifts"), dict) else {}
                cleaned_days[day_k] = {
                    "shifts": dict(shifts),
                    "local_shifts": dict(local_shifts),
                }
            doc["days"] = cleaned_days
        try:
            if raw.get("updated_at"):
                doc["updated_at"] = round(float(raw["updated_at"]), 1)
        except Exception:
            pass
    return doc


def load_quota_budget_from_cf(
    *,
    budget_key: str = DEFAULT_QUOTA_BUDGET_KEY,
    timeout: int = 5,
) -> dict[str, Any]:
    """Load and normalize `state:tg_quota_budget` from Cloudflare KV (fail-safe empty doc)."""
    res = _cf_kv_get(budget_key, timeout=timeout)
    if res.get("ok") and res.get("kv_configured") and res.get("found"):
        return _normalize_budget_doc(res.get("value"))
    return _normalize_budget_doc(None)


def record_remote_shift_usage_to_cf(
    shift_id: str,
    started_at: float,
    ended_at: float,
    *,
    overhead_sec: float = DEFAULT_SHIFT_OVERHEAD_SECONDS,
    budget_key: str = DEFAULT_QUOTA_BUDGET_KEY,
    ttl_sec: int = DEFAULT_QUOTA_BUDGET_TTL_SEC,
) -> dict[str, Any]:
    """Idempotently record remote uVM shift duration split across `America/Los_Angeles` billing days."""
    if not shift_id or float(ended_at) <= float(started_at):
        return {"ok": True, "skipped": True, "reason": "empty_interval"}
    chunks = split_interval_by_pt_day(started_at, ended_at)
    if not chunks:
        return {"ok": True, "skipped": True, "reason": "empty_chunks"}
    doc = load_quota_budget_from_cf(budget_key=budget_key)
    days = doc.setdefault("days", {})
    last_day = max(chunks.keys())
    for day_k, sec in chunks.items():
        day_entry = days.setdefault(day_k, {"shifts": {}, "local_shifts": {}})
        shifts = day_entry.setdefault("shifts", {})
        ov = int(round(overhead_sec)) if day_k == last_day else 0
        shifts[str(shift_id)[:80]] = {"sec": int(round(sec)), "overhead": ov}
    doc["updated_at"] = round(time.time(), 1)
    return _cf_kv_put(budget_key, doc, ttl_sec=ttl_sec)


def record_local_pc_saved_to_cf(
    shift_id: str,
    started_at: float,
    ended_at: float,
    *,
    budget_key: str = DEFAULT_QUOTA_BUDGET_KEY,
    ttl_sec: int = DEFAULT_QUOTA_BUDGET_TTL_SEC,
) -> dict[str, Any]:
    """Idempotently record local-PC covered seconds split across `America/Los_Angeles` billing days."""
    if not shift_id or float(ended_at) <= float(started_at):
        return {"ok": True, "skipped": True, "reason": "empty_interval"}
    chunks = split_interval_by_pt_day(started_at, ended_at)
    if not chunks:
        return {"ok": True, "skipped": True, "reason": "empty_chunks"}
    doc = load_quota_budget_from_cf(budget_key=budget_key)
    days = doc.setdefault("days", {})
    for day_k, sec in chunks.items():
        day_entry = days.setdefault(day_k, {"shifts": {}, "local_shifts": {}})
        local_shifts = day_entry.setdefault("local_shifts", {})
        local_shifts[str(shift_id)[:80]] = int(round(sec))
    doc["updated_at"] = round(time.time(), 1)
    return _cf_kv_put(budget_key, doc, ttl_sec=ttl_sec)


def summarize_pt_day_budget(budget_doc: dict[str, Any] | None, now_ts: float) -> dict[str, Any]:
    """Summarize remote seconds used and local-PC seconds saved for the PT billing day of `now_ts`."""
    day_key = pt_billing_day_key(now_ts)
    days = (budget_doc or {}).get("days") if isinstance(budget_doc, dict) else {}
    day_entry = days.get(day_key) if isinstance(days, dict) and isinstance(days.get(day_key), dict) else {}
    shifts = day_entry.get("shifts") if isinstance(day_entry.get("shifts"), dict) else {}
    local_shifts = day_entry.get("local_shifts") if isinstance(day_entry.get("local_shifts"), dict) else {}

    used_remote_sec = 0.0
    remote_shift_count = 0
    for rec in shifts.values():
        if isinstance(rec, dict):
            used_remote_sec += max(0.0, float(rec.get("sec") or 0.0)) + max(0.0, float(rec.get("overhead") or 0.0))
            remote_shift_count += 1
        elif isinstance(rec, (int, float)):
            used_remote_sec += max(0.0, float(rec))
            remote_shift_count += 1

    local_saved_sec = 0.0
    for val in local_shifts.values():
        if isinstance(val, (int, float)):
            local_saved_sec += max(0.0, float(val))

    return {
        "pt_day": day_key,
        "used_remote_sec": round(used_remote_sec, 1),
        "local_saved_sec": round(local_saved_sec, 1),
        "remote_shift_count": remote_shift_count,
    }


def _build_kv_meta(
    *,
    shift_id: str,
    state: str,
    started_at: float | None = None,
    ends_at: float | None = None,
    offset: int | None = None,
    offset_mgr: int | None = None,
    reason: str | None = None,
    released_at: float | None = None,
    host: str | None = None,
) -> dict[str, Any]:
    """Build a compact KV meta dict adhering strictly to `bridge_core.js` limits (<= 8 keys, no None)."""
    meta: dict[str, Any] = {
        "shift_id": str(shift_id)[:120],
        "state": str(state)[:32],
    }
    if host:
        meta["host"] = str(host)[:24]
    if started_at is not None:
        meta["started_at"] = int(started_at)
    if ends_at is not None:
        meta["ends_at"] = int(ends_at)
    if released_at is not None:
        meta["released_at"] = int(released_at)
    if reason:
        meta["reason"] = str(reason)[:64]
    if isinstance(offset, int) and offset > 0:
        meta["offset"] = offset
    if isinstance(offset_mgr, int) and offset_mgr > 0:
        meta["offset_mgr"] = offset_mgr
    return meta


# ---------------------------------------------------------------------------
# Local Offset & State Helpers
# ---------------------------------------------------------------------------

def _shift_state_path(state_dir: Path) -> Path:
    return state_dir / SHIFT_STATE_FILENAME


def _read_offset_file(path: Path) -> int | None:
    data = tb._read_json(path, default=None)
    if isinstance(data, dict):
        val = data.get("offset")
        if isinstance(val, int) and val > 0:
            return val
    return None


def read_local_offsets(data_dir: Path) -> tuple[int | None, int | None]:
    """Return `(primary_offset, manager_offset)` from local `.offset*.json` files."""
    asst_off = _read_offset_file(data_dir / ".offset_assistant.json")
    default_off = _read_offset_file(data_dir / ".offset.json")
    primary_candidates = [v for v in (asst_off, default_off) if isinstance(v, int) and v > 0]
    primary = max(primary_candidates) if primary_candidates else None
    mgr = _read_offset_file(data_dir / ".offset_manager.json")
    return primary, mgr


def seed_local_offsets(
    data_dir: Path,
    *,
    remote_offset: int | None = None,
    remote_offset_mgr: int | None = None,
) -> dict[str, Any]:
    """Seed local `.offset*.json` files only when remote offset is strictly higher."""
    seeded: dict[str, Any] = {"offset_seeded": False, "offset_mgr_seeded": False}
    now = time.time()

    if isinstance(remote_offset, int) and remote_offset > 0:
        for fname in (".offset.json", ".offset_assistant.json"):
            fpath = data_dir / fname
            if fname == ".offset_assistant.json" and not fpath.exists():
                continue
            cur = _read_offset_file(fpath)
            if cur is None or remote_offset > cur:
                tb._atomic_write_json(fpath, {"offset": remote_offset, "ts": now, "seeded_by": "telegram_shift_relay"})
                seeded["offset_seeded"] = True
                seeded["offset"] = remote_offset

    if isinstance(remote_offset_mgr, int) and remote_offset_mgr > 0:
        mgr_path = data_dir / ".offset_manager.json"
        cur_mgr = _read_offset_file(mgr_path)
        if cur_mgr is None or remote_offset_mgr > cur_mgr:
            tb._atomic_write_json(mgr_path, {"offset": remote_offset_mgr, "ts": now, "seeded_by": "telegram_shift_relay"})
            seeded["offset_mgr_seeded"] = True
            seeded["offset_mgr"] = remote_offset_mgr

    return seeded


def _run_bridge_subcommand(
    subcommand: str,
    *,
    state_dir: Path | None = None,
    data_dir: Path | None = None,
    extra_args: list[str] | None = None,
    timeout: int = 25,
) -> dict[str, Any]:
    cmd = [sys.executable, str(_TOOLS_DIR / "telegram_bridge.py")]
    if state_dir is not None:
        cmd.extend(["--state-dir", str(state_dir)])
    if data_dir is not None:
        cmd.extend(["--data-dir", str(data_dir)])
    cmd.append(subcommand)
    if extra_args:
        cmd.extend(extra_args)

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        stdout_text = (proc.stdout or "").strip()
        parsed: Any = None
        if stdout_text:
            try:
                parsed = json.loads(stdout_text)
            except Exception:
                parsed = {"raw_stdout": stdout_text[:500]}
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "result": parsed,
            "stderr": (proc.stderr or "").strip()[:300] or None,
        }
    except Exception as exc:
        return {"ok": False, "returncode": -1, "error": str(exc)}


def _ack_telegram_offsets_server_side(data_dir: Path, timeout: int = 5) -> list[dict[str, Any]]:
    """Send `getUpdates(offset=cur_offset, timeout=0, limit=1)` per bot to confirm `< cur_offset` on Telegram."""
    results: list[dict[str, Any]] = []
    primary_off, mgr_off = read_local_offsets(data_dir)

    try:
        bot_configs = tb.resolve_active_bot_configs()
    except Exception as exc:
        return [{"ok": False, "error": f"resolve_active_bot_configs failed: {exc}"}]

    if not bot_configs:
        return results

    for cfg in bot_configs:
        token = str(cfg.get("token") or "").strip()
        role = str(cfg.get("bot_role") or "assistant").strip().lower()
        target_offset = mgr_off if role == "manager" else primary_off
        if not token or not isinstance(target_offset, int) or target_offset <= 0:
            results.append({"bot_role": role, "skipped": True, "offset": target_offset})
            continue
        try:
            resp = tb.telegram_api_call(
                token,
                "getUpdates",
                {"offset": target_offset, "timeout": 0, "limit": 1},
                timeout=timeout,
            )
            ok = isinstance(resp, dict) and bool(resp.get("ok"))
            results.append({"bot_role": role, "ok": ok, "offset": target_offset})
        except Exception as exc:
            results.append({"bot_role": role, "ok": False, "offset": target_offset, "error": str(exc)[:200]})

    return results


def _remote_watcher_pid_path(state_dir: Path) -> Path:
    return state_dir / REMOTE_WATCHER_PID_FILENAME


def _is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        import os as _os
        if _os.name == "nt":
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        _os.kill(pid, 0)
        return True
    except Exception:
        return False


def _check_remote_watcher_health(state_dir: Path) -> dict[str, Any]:
    pid_path = _remote_watcher_pid_path(state_dir)
    info = tb._read_json(pid_path, default=None)
    if not isinstance(info, dict):
        return {"alive": False, "pid": None, "reason": "not_running"}
    pid = info.get("pid")
    if isinstance(pid, int) and _is_pid_alive(pid):
        return {
            "alive": True,
            "pid": pid,
            "started_at": info.get("started_at"),
            "log_file": info.get("log_file"),
        }
    return {"alive": False, "pid": pid, "reason": "stale_pid"}


def _start_remote_watcher(state_dir: Path, data_dir: Path) -> dict[str, Any]:
    """Avvia in modo idempotente e detached `backoffice_watcher.py run --remote-telegram`."""
    health = _check_remote_watcher_health(state_dir)
    if health.get("alive"):
        return {"ok": True, "already_running": True, "pid": health.get("pid")}

    watcher_script = _TOOLS_DIR / "watcher" / "backoffice_watcher.py"
    if not watcher_script.is_file():
        return {"ok": False, "skipped": True, "reason": "watcher_script_not_found"}

    logs_dir = state_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "remote_watcher.log"
    cmd = [
        sys.executable,
        "-u",
        str(watcher_script),
        "run",
        "--remote-telegram",
        "--bridge-state-dir",
        str(state_dir),
    ]
    try:
        import os as _os
        log_fh = open(log_path, "a", encoding="utf-8")
        try:
            popen_kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": log_fh,
                "stderr": log_fh,
                "cwd": str(_ENGINE_ROOT),
            }
            if _os.name == "nt":
                popen_kwargs["creationflags"] = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
        finally:
            log_fh.close()
        rec = {
            "pid": int(proc.pid),
            "started_at": time.time(),
            "log_file": str(log_path),
            "bridge_state_dir": str(state_dir),
        }
        tb._atomic_write_json(_remote_watcher_pid_path(state_dir), rec)
        return {"ok": True, "started": True, "pid": int(proc.pid), "log_file": str(log_path)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}


def _stop_remote_watcher(state_dir: Path, timeout: float = 4.0) -> dict[str, Any]:
    """Arresta pulitamente il watcher remoto avviato da `acquire` e rimuove il PID file."""
    pid_path = _remote_watcher_pid_path(state_dir)
    info = tb._read_json(pid_path, default=None)
    if not isinstance(info, dict) or not isinstance(info.get("pid"), int):
        try:
            pid_path.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": True, "stopped": False, "reason": "not_running"}

    pid = int(info["pid"])
    was_alive = _is_pid_alive(pid)
    if was_alive:
        try:
            import os as _os
            _os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        deadline = time.monotonic() + max(0.5, float(timeout))
        while time.monotonic() < deadline and _is_pid_alive(pid):
            time.sleep(0.15)
        if _is_pid_alive(pid):
            try:
                import os as _os
                sig_kill = getattr(signal, "SIGKILL", signal.SIGTERM)
                _os.kill(pid, sig_kill)
            except Exception:
                pass
    try:
        pid_path.unlink(missing_ok=True)
    except OSError:
        pass
    return {"ok": True, "stopped": was_alive, "pid": pid}


# ---------------------------------------------------------------------------
# Core Operations (`run_acquire`, `run_wait`, `run_release`, `run_status`)
# ---------------------------------------------------------------------------

def run_acquire(
    *,
    state_dir: Path,
    data_dir: Path,
    duration_minutes: float | None = None,
    slot_hours: str | list[Any] | tuple[Any, ...] | None = None,
    tz_name: str = DEFAULT_TZ,
    margin_seconds: float = DEFAULT_MARGIN_SECONDS,
    min_shift_minutes: float = DEFAULT_MIN_SHIFT_MINUTES,
    daily_end_time: str | None = None,
    hard_evening_end_time: str = DEFAULT_HARD_EVENING_END_TIME,
    daily_remote_budget_minutes: float = DEFAULT_DAILY_REMOTE_BUDGET_MINUTES,
    host: str = "remote_uvm",
    acquire_timeout: float = DEFAULT_ACQUIRE_TIMEOUT,
    poll_interval: float = DEFAULT_ACQUIRE_POLL_INTERVAL,
    ttl_sec: int = DEFAULT_TTL_SEC,
    heartbeat_sec: float = DEFAULT_HEARTBEAT_SEC,
    owner: str = DEFAULT_OWNER,
    handoff_owner: str = DEFAULT_HANDOFF_OWNER,
    no_cf: bool = False,
    no_start_poller: bool = False,
    no_start_watcher: bool | None = None,
    force_on_timeout: bool = False,
    skip_net_check: bool = False,
    preflight_retry_delays: tuple[float, ...] = DEFAULT_PREFLIGHT_RETRY_DELAYS,
    cf_retry_delays: tuple[float, ...] = DEFAULT_ACQUIRE_CF_RETRY_DELAYS,
    now_ts: float | None = None,
) -> tuple[int, dict[str, Any]]:
    """Acquire shift lease (with Cloudflare KV handover), seed offset, and start poller."""
    init_ts = float(time.time() if now_ts is None else now_ts)
    ts_tag = datetime.fromtimestamp(init_ts, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    shift_id = f"shift_{ts_tag}_{secrets.token_hex(2)}"

    tz = _resolve_timezone(tz_name)
    if (duration_minutes is None and slot_hours is not None) or (
        daily_end_time is not None and str(daily_end_time).strip() != ""
    ):
        eff_daily_end_time, daily_end_source = _resolve_effective_daily_end_time(daily_end_time)
    else:
        eff_daily_end_time, daily_end_source = None, "not_applicable"

    eff_host = str(host or "remote_uvm").strip() or "remote_uvm"
    daily_cap_ts: float | None = None
    if eff_daily_end_time is not None:
        daily_cap_ts = _compute_daily_cap_ts(init_ts, eff_daily_end_time, tz)
        hard_cap_ts = _compute_daily_cap_ts(init_ts, hard_evening_end_time, tz)
        # Fast pre-check: only exit immediately if past the HARD evening ceiling (or static cap when CF disabled).
        fast_guard_cap = daily_cap_ts if no_cf else max(daily_cap_ts, hard_cap_ts)
        if init_ts >= fast_guard_cap - 60.0:
            return 3, {
                "ok": False,
                "acquired": False,
                "reason": "outside_daily_window",
                "daily_end_time": eff_daily_end_time,
                "daily_end_source": daily_end_source,
                "shift_id": shift_id,
                "message": (
                    f"Orario oltre il cap giornaliero ({eff_daily_end_time}): "
                    "turno saltato per preservare la quota remota."
                ),
                "ts": time.time(),
            }

    preflight_res: dict[str, Any] | None = None
    if not skip_net_check and not no_start_poller:
        preflight_res = _preflight_telegram_api(retry_delays=preflight_retry_delays)
        if not preflight_res.get("ok") and preflight_res.get("network_error"):
            return 4, {
                "ok": False,
                "acquired": False,
                "reason": "network_egress_blocked",
                "shift_id": shift_id,
                "telegram_preflight": preflight_res,
                "ts": time.time(),
            }

    cf_mode = "disabled" if no_cf else "active"
    cf_warning: str | None = None
    cf_retry_eligible = False
    handoff_requested = False
    waited_seconds = 0.0
    remote_offset: int | None = None
    remote_offset_mgr: int | None = None

    if not no_cf:
        status_res, _ = _cf_call_with_transient_retry(
            lambda: _cf_presence_status(owner=owner),
            retry_delays=cf_retry_delays,
        )
        if not status_res.get("ok") or not status_res.get("kv_configured"):
            cf_mode = "fallback_timer_only"
            cf_warning = str(status_res.get("error") or "kv_not_configured")
            cf_retry_eligible = _is_cf_transient_error(status_res)
        else:
            # Check if another shift is currently active
            cur_meta = status_res.get("meta") if isinstance(status_res.get("meta"), dict) else {}
            prev_shift_id = str(cur_meta.get("shift_id") or "")
            if status_res.get("active") and prev_shift_id != shift_id:
                # If a local PC is actively covering Telegram (and did NOT request handback), yield immediately.
                if (
                    eff_host != "local_pc"
                    and str(cur_meta.get("host") or "").strip().lower() == "local_pc"
                    and str(cur_meta.get("state") or "").strip().lower() != "handback_requested"
                ):
                    return 3, {
                        "ok": False,
                        "acquired": False,
                        "reason": "local_pc_active",
                        "active_owner_meta": cur_meta,
                        "shift_id": shift_id,
                        "message": "PC locale attivo in gestione Telegram: turno cloud saltato per risparmiare quota remota.",
                        "ts": time.time(),
                    }
                handoff_requested = True
                _cf_presence_heartbeat(
                    owner=handoff_owner,
                    ttl_sec=180,
                    meta={"requester_shift_id": shift_id, "requested_at": int(time.time())},
                )
                wait_start = time.monotonic()
                deadline = wait_start + max(0.0, float(acquire_timeout))
                consecutive_wait_cf_errors = 0
                while time.monotonic() < deadline:
                    sleep_s = min(max(0.2, float(poll_interval)), max(0.0, deadline - time.monotonic()))
                    if sleep_s > 0:
                        time.sleep(sleep_s)
                    status_res = _cf_presence_status(owner=owner)
                    if not status_res.get("ok") or not status_res.get("kv_configured"):
                        if _is_cf_transient_error(status_res) and consecutive_wait_cf_errors < 2:
                            consecutive_wait_cf_errors += 1
                            continue
                        cf_mode = "fallback_timer_only"
                        cf_warning = str(status_res.get("error") or "kv_lost_during_wait")
                        cf_retry_eligible = _is_cf_transient_error(status_res)
                        break
                    consecutive_wait_cf_errors = 0
                    if not status_res.get("active"):
                        break
                waited_seconds = round(time.monotonic() - wait_start, 2)

                if cf_mode == "active" and status_res.get("active") and not force_on_timeout:
                    return 3, {
                        "ok": False,
                        "acquired": False,
                        "reason": "previous_shift_still_active",
                        "shift_id": shift_id,
                        "active_owner_meta": status_res.get("meta"),
                        "waited_seconds": waited_seconds,
                        "ts": time.time(),
                    }

            # Extract last known offsets from KV (`last_meta` if released, else `meta`)
            source_meta = (
                status_res.get("last_meta")
                if isinstance(status_res.get("last_meta"), dict) and status_res.get("last_meta")
                else (status_res.get("meta") if isinstance(status_res.get("meta"), dict) else {})
            )
            raw_off = source_meta.get("offset")
            raw_off_mgr = source_meta.get("offset_mgr")
            if isinstance(raw_off, int) and raw_off > 0:
                remote_offset = raw_off
            if isinstance(raw_off_mgr, int) and raw_off_mgr > 0:
                remote_offset_mgr = raw_off_mgr

    # Dynamic evening cap extension based on `state:tg_quota_budget` (fail-safe: static 20:15 if local_saved_sec == 0)
    quota_budget_info: dict[str, Any] | None = None
    effective_daily_end_str = eff_daily_end_time
    if eff_daily_end_time is not None and daily_cap_ts is not None:
        effective_cap_ts = daily_cap_ts
        if cf_mode == "active" and eff_host == "remote_uvm":
            try:
                budget_doc = load_quota_budget_from_cf()
                summary = summarize_pt_day_budget(budget_doc, init_ts)
                used_remote_sec = float(summary["used_remote_sec"])
                local_saved_sec = float(summary["local_saved_sec"])
                hard_cap_ts = _compute_daily_cap_ts(init_ts, hard_evening_end_time, tz)
                if local_saved_sec > 0.0:
                    extended_cap_ts = min(hard_cap_ts, daily_cap_ts + local_saved_sec)
                    if used_remote_sec > 0.0:
                        now_local = datetime.fromtimestamp(init_ts, tz=tz)
                        morning_reserve_sec = (DEFAULT_MORNING_RESERVE_MINUTES * 60.0) if now_local.hour >= 9 else 0.0
                        remaining_budget_sec = (
                            (float(daily_remote_budget_minutes) * 60.0)
                            - used_remote_sec
                            - DEFAULT_SHIFT_OVERHEAD_SECONDS
                            - morning_reserve_sec
                        )
                        if remaining_budget_sec < 180.0:
                            return 3, {
                                "ok": False,
                                "acquired": False,
                                "reason": "daily_budget_exhausted",
                                "shift_id": shift_id,
                                "quota_budget": summary,
                                "message": "Budget giornaliero remoto esaurito: turno saltato per preservare la quota.",
                                "ts": time.time(),
                            }
                        effective_cap_ts = min(extended_cap_ts, init_ts + remaining_budget_sec)
                    else:
                        effective_cap_ts = extended_cap_ts
                summary["effective_cap_iso"] = datetime.fromtimestamp(effective_cap_ts, tz=tz).isoformat()
                quota_budget_info = summary
                daily_cap_ts = effective_cap_ts
                effective_daily_end_str = datetime.fromtimestamp(effective_cap_ts, tz=tz).strftime("%H:%M")
            except Exception:
                pass
        if init_ts >= daily_cap_ts - 60.0:
            return 3, {
                "ok": False,
                "acquired": False,
                "reason": "outside_daily_window",
                "daily_end_time": effective_daily_end_str,
                "daily_end_source": daily_end_source,
                "shift_id": shift_id,
                "quota_budget": quota_budget_info,
                "message": (
                    f"Orario oltre il cap giornaliero ({effective_daily_end_str}): "
                    "turno saltato per preservare la quota remota."
                ),
                "ts": time.time(),
            }

    seed_info = seed_local_offsets(
        data_dir,
        remote_offset=remote_offset,
        remote_offset_mgr=remote_offset_mgr,
    )
    local_off, local_off_mgr = read_local_offsets(data_dir)

    # Compute effective shift start/end AFTER any handover wait so the acquired shift gets its full duration
    started_at = float(time.time() if now_ts is None else now_ts)
    if eff_daily_end_time is not None and daily_cap_ts is not None and started_at >= daily_cap_ts - 30.0:
        return 3, {
            "ok": False,
            "acquired": False,
            "reason": "outside_daily_window",
            "daily_end_time": effective_daily_end_str,
            "daily_end_source": daily_end_source,
            "shift_id": shift_id,
            "quota_budget": quota_budget_info,
            "message": (
                f"Orario oltre il cap giornaliero ({effective_daily_end_str}): "
                "turno saltato per preservare la quota remota."
            ),
            "ts": time.time(),
        }
    unclamped_ends_at = compute_shift_ends_at(
        now_ts=started_at,
        duration_minutes=duration_minutes,
        slot_hours=slot_hours,
        tz_name=tz_name,
        margin_seconds=margin_seconds,
        min_shift_minutes=min_shift_minutes,
    )
    ends_at = compute_shift_ends_at(
        now_ts=started_at,
        duration_minutes=duration_minutes,
        slot_hours=slot_hours,
        tz_name=tz_name,
        margin_seconds=margin_seconds,
        min_shift_minutes=min_shift_minutes,
        daily_end_time=effective_daily_end_str,
    )
    daily_end_clamped = bool(effective_daily_end_str and ends_at < unclamped_ends_at - 1.0)

    if cf_mode == "active":
        # Clear any pending handoff signal and acquire primary shift lease
        _cf_presence_release(owner=handoff_owner)
        hb_meta = _build_kv_meta(
            shift_id=shift_id,
            state="active",
            host=eff_host,
            started_at=started_at,
            ends_at=ends_at,
            offset=local_off,
            offset_mgr=local_off_mgr,
        )
        hb_res, _ = _cf_call_with_transient_retry(
            lambda: _cf_presence_heartbeat(owner=owner, ttl_sec=int(ttl_sec), meta=hb_meta),
            retry_delays=cf_retry_delays,
        )
        if not hb_res.get("ok") or not hb_res.get("kv_configured"):
            cf_mode = "fallback_timer_only"
            cf_warning = str(hb_res.get("error") or "heartbeat_failed")
            cf_retry_eligible = _is_cf_transient_error(hb_res)

    shift_state: dict[str, Any] = {
        "shift_id": shift_id,
        "owner": owner,
        "handoff_owner": handoff_owner,
        "host": eff_host,
        "started_at": started_at,
        "ends_at": ends_at,
        "ttl_sec": int(ttl_sec),
        "heartbeat_sec": float(heartbeat_sec),
        "cf_enabled": cf_mode == "active",
        "cf_mode": cf_mode,
        "cf_retry_eligible": cf_retry_eligible if cf_mode == "fallback_timer_only" else False,
        "cf_warning": cf_warning,
        "cf_promote_attempts": 0,
        "daily_end_time": effective_daily_end_str,
        "daily_end_source": daily_end_source,
        "daily_end_clamped": daily_end_clamped,
        "released": False,
        "updated_at": time.time(),
    }
    if cf_mode == "fallback_timer_only" and cf_retry_eligible:
        shift_state["cf_next_promote_ts"] = started_at + DEFAULT_CF_PROMOTE_BACKOFF_STEPS[0]
    tb._atomic_write_json(_shift_state_path(state_dir), shift_state)

    poller_res: dict[str, Any] | None = None
    if not no_start_poller:
        poller_res = _run_bridge_subcommand("start-poller", state_dir=state_dir, data_dir=data_dir)
        if not poller_res.get("ok"):
            # Rollback lease & local shift state so no orphaned shift stays active without a poller
            if cf_mode == "active":
                _cf_presence_release(
                    owner=owner,
                    meta=_build_kv_meta(
                        shift_id=shift_id,
                        state="released",
                        reason="poller_start_failed",
                        offset=local_off,
                        offset_mgr=local_off_mgr,
                        released_at=time.time(),
                    ),
                )
            shift_state["released"] = True
            shift_state["release_reason"] = "poller_start_failed"
            shift_state["updated_at"] = time.time()
            tb._atomic_write_json(_shift_state_path(state_dir), shift_state)
            return 2, {
                "ok": False,
                "acquired": False,
                "reason": "poller_start_failed",
                "shift_id": shift_id,
                "cf_mode": cf_mode,
                "poller_start": poller_res,
                "ts": time.time(),
            }

    effective_no_watcher = bool(no_start_poller) if no_start_watcher is None else bool(no_start_watcher)
    remote_watcher_res: dict[str, Any] | None = None
    if not effective_no_watcher:
        remote_watcher_res = _start_remote_watcher(state_dir, data_dir)

    recent_context = _load_handover_from_cf(data_dir, use_cf=(cf_mode == "active"))

    payload: dict[str, Any] = {
        "ok": True,
        "acquired": True,
        "shift_id": shift_id,
        "started_at": started_at,
        "ends_at": ends_at,
        "started_at_iso": datetime.fromtimestamp(started_at, tz=tz).isoformat(),
        "ends_at_iso": datetime.fromtimestamp(ends_at, tz=tz).isoformat(),
        "remaining_seconds": round(max(0.0, ends_at - time.time()), 1),
        "daily_end_time": effective_daily_end_str,
        "daily_end_source": daily_end_source,
        "daily_end_clamped": daily_end_clamped,
        "quota_budget": quota_budget_info,
        "host": eff_host,
        "cf_mode": cf_mode,
        "cf_warning": cf_warning,
        "handoff_requested": handoff_requested,
        "waited_seconds": waited_seconds,
        "seeded_offset": seed_info,
        "local_offset": local_off,
        "poller_start": poller_res,
        "remote_watcher": remote_watcher_res,
        "telegram_preflight": preflight_res,
        "recent_context": recent_context,
        "ts": time.time(),
    }
    return 0, payload


def run_wait(
    *,
    state_dir: Path,
    data_dir: Path,
    max_wait: float = DEFAULT_MAX_WAIT,
    poll_interval: float = DEFAULT_WAIT_POLL_INTERVAL,
    coalesce_ms: int = DEFAULT_COALESCE_MS,
    handoff_check_interval: float = DEFAULT_HANDOFF_CHECK_INTERVAL,
    health_stale_seconds: float = DEFAULT_HEALTH_STALE_SECONDS,
    requeue_stale_seconds: float = DEFAULT_REQUEUE_STALE_SECONDS,
    skip_poller_check: bool = False,
    force_unlock: bool = False,
    bot_profile: str = "all",
    cf_promote_backoff_steps: tuple[float, ...] = DEFAULT_CF_PROMOTE_BACKOFF_STEPS,
    network_down_abort_seconds: float = DEFAULT_NETWORK_DOWN_ABORT_SECONDS,
    network_down_min_errors: int = DEFAULT_NETWORK_DOWN_MIN_ERRORS,
) -> tuple[int, dict[str, Any]]:
    """Shift-aware disk waiter: drains `events_pending/`, renews KV lease, watches handoff & deadline."""
    shift_state = tb._read_json(_shift_state_path(state_dir), default=None)
    if not isinstance(shift_state, dict) or shift_state.get("released") is True:
        return 0, {
            "event": "shift_end",
            "reason": "no_active_shift",
            "shift_id": shift_state.get("shift_id") if isinstance(shift_state, dict) else None,
            "ts": time.time(),
        }

    shift_id = str(shift_state.get("shift_id") or "")
    ends_at = float(shift_state.get("ends_at") or 0.0)
    owner = str(shift_state.get("owner") or DEFAULT_OWNER)
    handoff_owner = str(shift_state.get("handoff_owner") or DEFAULT_HANDOFF_OWNER)
    ttl_sec = int(shift_state.get("ttl_sec") or DEFAULT_TTL_SEC)
    heartbeat_sec = max(30.0, float(shift_state.get("heartbeat_sec") or DEFAULT_HEARTBEAT_SEC))
    cf_enabled = bool(shift_state.get("cf_enabled", False))
    cf_mode = str(shift_state.get("cf_mode") or ("active" if cf_enabled else "disabled"))
    cf_retry_eligible = bool(shift_state.get("cf_retry_eligible", True)) if cf_mode == "fallback_timer_only" else False
    cf_promote_steps = tuple(max(0.01, float(s)) for s in (cf_promote_backoff_steps or DEFAULT_CF_PROMOTE_BACKOFF_STEPS))
    cf_promote_attempts = max(0, int(shift_state.get("cf_promote_attempts") or 0))
    started_at = float(shift_state.get("started_at") or 0.0)

    step_now = cf_promote_steps[min(cf_promote_attempts, len(cf_promote_steps) - 1)]
    persisted_next = shift_state.get("cf_next_promote_ts")
    if isinstance(persisted_next, (int, float)) and persisted_next > 0:
        next_cf_promote_wall = min(float(persisted_next), time.time() + step_now)
    else:
        now_init = time.time()
        next_cf_promote_wall = now_init if (now_init - started_at) >= step_now else (started_at + step_now)

    if ends_at > 0 and time.time() >= ends_at:
        return 0, {
            "event": "shift_end",
            "reason": "duration_reached",
            "shift_id": shift_id,
            "ts": time.time(),
        }

    lock = tb.SingleInstanceLock(state_dir, force_unlock=force_unlock)
    try:
        lock.acquire()
    except RuntimeError as exc:
        return 1, {"event": "error", "error": str(exc), "shift_id": shift_id, "ts": time.time()}

    prev_handlers: dict[int, Any] = {}

    def _handle_sig(signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt(f"signal {signum}")

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                prev_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_sig)
            except Exception:
                pass

    try:
        if requeue_stale_seconds > 0:
            tb.requeue_stale_processing_events(data_dir, stale_seconds=requeue_stale_seconds)

        if not skip_poller_check:
            poller_status = tb.check_poller_health(state_dir, stale_seconds=health_stale_seconds)
            if not poller_status["alive"]:
                return 0, {
                    "event": "poller_down",
                    "reason": poller_status["reason"],
                    "health": poller_status["health"],
                    "shift_id": shift_id,
                    "ts": time.time(),
                }
            net_trip = _check_poller_network_circuit_breaker(
                poller_status.get("health"),
                now_wall=time.time(),
                abort_seconds=network_down_abort_seconds,
                min_errors=network_down_min_errors,
            )
            if net_trip is not None:
                return 0, {
                    "event": "shift_end",
                    "reason": "network_egress_blocked",
                    "shift_id": shift_id,
                    "network_diag": net_trip,
                    "ts": time.time(),
                }

        wait_deadline = time.monotonic() + max(0.0, float(max_wait))
        last_health_check = time.monotonic()
        last_hb_mono = time.monotonic()
        last_handoff_check = 0.0  # check handoff immediately on first iteration if cf_enabled
        health_check_period = 5.0
        eff_poll_interval = max(0.05, float(poll_interval))
        eff_handoff_interval = max(1.0, float(handoff_check_interval))

        while True:
            # 1. Drain pending events immediately if present
            if tb._list_pending_json_files(data_dir):
                if coalesce_ms > 0:
                    coalesce_sec = coalesce_ms / 1000.0
                    remaining = wait_deadline - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(coalesce_sec, remaining))
                event = tb._consume_pending_events(data_dir, bot_profile=bot_profile)
                if event is not None:
                    _record_incoming_event_to_handover(data_dir, event)
                    return 0, _sanitize_event_for_listener(data_dir, event)

            now_wall = time.time()
            now_mono = time.monotonic()

            # 2. Check shift wall-clock deadline
            if ends_at > 0 and now_wall >= ends_at:
                return 0, {
                    "event": "shift_end",
                    "reason": "duration_reached",
                    "shift_id": shift_id,
                    "ts": now_wall,
                }

            # 2.5 Lazy periodic Cloudflare KV promotion when in fallback_timer_only (0 writes while offline)
            if not cf_enabled and cf_mode == "fallback_timer_only" and cf_retry_eligible and now_wall >= next_cf_promote_wall:
                st_res = _cf_presence_status(owner=owner)
                if not st_res.get("ok") or not st_res.get("kv_configured"):
                    if not _is_cf_transient_error(st_res):
                        cf_retry_eligible = False
                        shift_state["cf_retry_eligible"] = False
                        shift_state["cf_warning"] = str(st_res.get("error") or "kv_not_configured")
                        shift_state["updated_at"] = now_wall
                    else:
                        cf_promote_attempts += 1
                        delay = cf_promote_steps[min(cf_promote_attempts - 1, len(cf_promote_steps) - 1)]
                        next_cf_promote_wall = now_wall + delay
                        shift_state["cf_promote_attempts"] = cf_promote_attempts
                        shift_state["cf_next_promote_ts"] = next_cf_promote_wall
                        shift_state["cf_warning"] = str(st_res.get("error") or "kv_unreachable")
                        shift_state["updated_at"] = now_wall
                    try:
                        tb._atomic_write_json(_shift_state_path(state_dir), shift_state)
                    except Exception:
                        pass
                else:
                    cur_meta = st_res.get("meta") if isinstance(st_res.get("meta"), dict) else {}
                    active_sid = str(cur_meta.get("shift_id") or "").strip()
                    if st_res.get("active") and active_sid and active_sid != shift_id:
                        # Race condition: another shift took ownership while we were offline.
                        # Do NOT overwrite KV; exit cleanly to avoid 409 Conflict on Telegram.
                        shift_state["cf_superseded_by"] = active_sid
                        shift_state["updated_at"] = time.time()
                        try:
                            tb._atomic_write_json(_shift_state_path(state_dir), shift_state)
                        except Exception:
                            pass
                        return 0, {
                            "event": "shift_end",
                            "reason": "superseded_by_active_shift",
                            "active_shift_id": active_sid,
                            "active_owner_meta": cur_meta,
                            "shift_id": shift_id,
                            "ts": time.time(),
                        }

                    # Free, expired, or already owned by same shift_id -> acquire lease & promote
                    source_meta = (
                        st_res.get("last_meta")
                        if isinstance(st_res.get("last_meta"), dict) and st_res.get("last_meta")
                        else cur_meta
                    )
                    raw_off = source_meta.get("offset")
                    raw_off_mgr = source_meta.get("offset_mgr")
                    seed_local_offsets(
                        data_dir,
                        remote_offset=raw_off if isinstance(raw_off, int) and raw_off > 0 else None,
                        remote_offset_mgr=raw_off_mgr if isinstance(raw_off_mgr, int) and raw_off_mgr > 0 else None,
                    )
                    local_off, local_off_mgr = read_local_offsets(data_dir)
                    hb_meta = _build_kv_meta(
                        shift_id=shift_id,
                        state="active",
                        started_at=started_at,
                        ends_at=ends_at,
                        offset=local_off,
                        offset_mgr=local_off_mgr,
                    )
                    hb_res = _cf_presence_heartbeat(owner=owner, ttl_sec=ttl_sec, meta=hb_meta)
                    if hb_res.get("ok") and hb_res.get("kv_configured"):
                        _merge_handover_with_cf(data_dir)
                        promoted_at = time.time()
                        shift_state["cf_mode"] = "active"
                        shift_state["cf_enabled"] = True
                        shift_state["cf_retry_eligible"] = False
                        shift_state["cf_promoted_at"] = promoted_at
                        shift_state["cf_warning"] = None
                        shift_state["cf_next_promote_ts"] = None
                        shift_state["updated_at"] = promoted_at
                        try:
                            tb._atomic_write_json(_shift_state_path(state_dir), shift_state)
                        except Exception:
                            pass
                        cf_enabled = True
                        cf_mode = "active"
                        cf_retry_eligible = False
                        last_hb_mono = now_mono
                        last_handoff_check = 0.0
                    else:
                        cf_promote_attempts += 1
                        delay = cf_promote_steps[min(cf_promote_attempts - 1, len(cf_promote_steps) - 1)]
                        next_cf_promote_wall = now_wall + delay
                        shift_state["cf_promote_attempts"] = cf_promote_attempts
                        shift_state["cf_next_promote_ts"] = next_cf_promote_wall
                        shift_state["cf_warning"] = str(hb_res.get("error") or "heartbeat_failed")
                        shift_state["updated_at"] = now_wall
                        try:
                            tb._atomic_write_json(_shift_state_path(state_dir), shift_state)
                        except Exception:
                            pass

            # 3. Check Cloudflare KV handoff request (pure KV read)
            if cf_enabled and (now_mono - last_handoff_check) >= eff_handoff_interval:
                last_handoff_check = now_mono
                ho_res = _cf_presence_status(owner=handoff_owner)
                if ho_res.get("ok") and ho_res.get("kv_configured") and ho_res.get("active"):
                    ho_meta = ho_res.get("meta") if isinstance(ho_res.get("meta"), dict) else {}
                    req_id = str(ho_meta.get("requester_shift_id") or "")
                    if req_id and req_id != shift_id:
                        return 0, {
                            "event": "shift_end",
                            "reason": "handoff_requested",
                            "requester_shift_id": req_id,
                            "shift_id": shift_id,
                            "ts": time.time(),
                        }

            # 4. Periodic Cloudflare KV heartbeat renewal
            if cf_enabled and (now_mono - last_hb_mono) >= heartbeat_sec:
                last_hb_mono = now_mono
                local_off, local_off_mgr = read_local_offsets(data_dir)
                cur_host = str(shift_state.get("host") or "remote_uvm")
                hb_meta = _build_kv_meta(
                    shift_id=shift_id,
                    state="active",
                    host=cur_host,
                    started_at=started_at,
                    ends_at=ends_at,
                    offset=local_off,
                    offset_mgr=local_off_mgr,
                )
                _cf_presence_heartbeat(owner=owner, ttl_sec=ttl_sec, meta=hb_meta)
                _sync_handover_to_cf(data_dir, force=False)
                if cur_host == "remote_uvm" and started_at > 0:
                    try:
                        record_remote_shift_usage_to_cf(shift_id, started_at, time.time())
                    except Exception:
                        pass

            # 5. Check `max_wait` idle timeout
            if now_mono >= wait_deadline:
                return 0, {
                    "event": "idle",
                    "max_wait": max_wait,
                    "shift_id": shift_id,
                    "remaining_shift_seconds": round(max(0.0, ends_at - time.time()), 1) if ends_at > 0 else None,
                    "ts": time.time(),
                }

            # 6. Periodic poller health check
            if not skip_poller_check and (now_mono - last_health_check) >= health_check_period:
                last_health_check = now_mono
                poller_status = tb.check_poller_health(state_dir, stale_seconds=health_stale_seconds)
                if not poller_status["alive"]:
                    return 0, {
                        "event": "poller_down",
                        "reason": poller_status["reason"],
                        "health": poller_status["health"],
                        "shift_id": shift_id,
                        "ts": time.time(),
                    }
                net_trip = _check_poller_network_circuit_breaker(
                    poller_status.get("health"),
                    now_wall=time.time(),
                    abort_seconds=network_down_abort_seconds,
                    min_errors=network_down_min_errors,
                )
                if net_trip is not None:
                    return 0, {
                        "event": "shift_end",
                        "reason": "network_egress_blocked",
                        "shift_id": shift_id,
                        "network_diag": net_trip,
                        "ts": time.time(),
                    }

            rem_wait = max(0.0, wait_deadline - time.monotonic())
            rem_shift = max(0.0, ends_at - time.time()) if ends_at > 0 else rem_wait
            sleep_for = min(eff_poll_interval, rem_wait, rem_shift)
            if sleep_for > 0:
                time.sleep(sleep_for)
    except KeyboardInterrupt:
        return 130, {"event": "interrupted", "shift_id": shift_id, "ts": time.time()}
    finally:
        lock.release()
        for sig, prev in prev_handlers.items():
            try:
                signal.signal(sig, prev)
            except Exception:
                pass


def run_release(
    *,
    state_dir: Path,
    data_dir: Path,
    reason: str = "shift_end",
    no_stop_poller: bool = False,
    no_stop_watcher: bool = False,
    skip_telegram_ack: bool = False,
    no_cf: bool = False,
    owner: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Stop poller & remote watcher, ACK latest Telegram offset server-side, and release Cloudflare KV lease."""
    state_path = _shift_state_path(state_dir)
    shift_state = tb._read_json(state_path, default={})
    if not isinstance(shift_state, dict):
        shift_state = {}

    shift_id = str(shift_state.get("shift_id") or "unknown_shift")
    eff_owner = owner or str(shift_state.get("owner") or DEFAULT_OWNER)
    eff_host = str(shift_state.get("host") or "remote_uvm")
    started_at_rel = float(shift_state.get("started_at") or 0.0)

    remote_watcher_stop_res: dict[str, Any] | None = None
    if not no_stop_watcher:
        remote_watcher_stop_res = _stop_remote_watcher(state_dir)

    poller_stop_res: dict[str, Any] | None = None
    if not no_stop_poller:
        poller_stop_res = _run_bridge_subcommand("stop-poller", state_dir=state_dir, data_dir=data_dir)

    local_off, local_off_mgr = read_local_offsets(data_dir)

    superseded_by = str(shift_state.get("cf_superseded_by") or "").strip() or (
        "unknown" if reason == "superseded_by_active_shift" else ""
    )

    tg_ack_res: list[dict[str, Any]] = []
    if superseded_by:
        tg_ack_res = [{"skipped": True, "reason": "superseded_by_active_shift"}]
    elif not skip_telegram_ack:
        tg_ack_res = _ack_telegram_offsets_server_side(data_dir)

    cf_context_sync: dict[str, Any] | None = None
    cf_release_res: dict[str, Any] | None = None
    if not no_cf:
        if superseded_by:
            cf_release_res = {
                "ok": True,
                "skipped": True,
                "reason": "superseded_by_active_shift",
                "active_shift_id": superseded_by,
            }
        elif not shift_state.get("cf_enabled") and shift_state.get("cf_mode") == "fallback_timer_only":
            chk_res = _cf_presence_status(owner=eff_owner)
            chk_meta = chk_res.get("meta") if isinstance(chk_res.get("meta"), dict) else {}
            active_sid = str(chk_meta.get("shift_id") or "").strip()
            if chk_res.get("ok") and chk_res.get("kv_configured") and chk_res.get("active") and active_sid and active_sid != shift_id:
                cf_release_res = {
                    "ok": True,
                    "skipped": True,
                    "reason": "owned_by_other_shift",
                    "active_shift_id": active_sid,
                }
            else:
                cf_context_sync = _sync_handover_to_cf(data_dir, force=False)
                if eff_host == "remote_uvm" and started_at_rel > 0:
                    try:
                        record_remote_shift_usage_to_cf(shift_id, started_at_rel, time.time())
                    except Exception:
                        pass
                rel_meta = _build_kv_meta(
                    shift_id=shift_id,
                    state="released",
                    host=eff_host,
                    reason=reason,
                    offset=local_off,
                    offset_mgr=local_off_mgr,
                    released_at=time.time(),
                )
                cf_release_res = _cf_presence_release(owner=eff_owner, meta=rel_meta)
        else:
            cf_context_sync = _sync_handover_to_cf(data_dir, force=False)
            if eff_host == "remote_uvm" and started_at_rel > 0:
                try:
                    record_remote_shift_usage_to_cf(shift_id, started_at_rel, time.time())
                except Exception:
                    pass
            rel_meta = _build_kv_meta(
                shift_id=shift_id,
                state="released",
                host=eff_host,
                reason=reason,
                offset=local_off,
                offset_mgr=local_off_mgr,
                released_at=time.time(),
            )
            cf_release_res = _cf_presence_release(owner=eff_owner, meta=rel_meta)

    shift_state["released"] = True
    shift_state["released_at"] = time.time()
    shift_state["release_reason"] = reason
    tb._atomic_write_json(state_path, shift_state)

    return 0, {
        "ok": True,
        "released": True,
        "shift_id": shift_id,
        "reason": reason,
        "local_offset": local_off,
        "local_offset_mgr": local_off_mgr,
        "poller_stop": poller_stop_res,
        "remote_watcher_stop": remote_watcher_stop_res,
        "telegram_offset_ack": tg_ack_res,
        "cf_context_sync": cf_context_sync,
        "cf_release": cf_release_res,
        "ts": time.time(),
    }


def run_status(
    *,
    state_dir: Path,
    data_dir: Path,
    owner: str = DEFAULT_OWNER,
    handoff_owner: str = DEFAULT_HANDOFF_OWNER,
    no_cf: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Return consolidated status for local shift state, poller, offsets, and Cloudflare KV."""
    shift_state = tb._read_json(_shift_state_path(state_dir), default=None)
    poller_status = tb.check_poller_health(state_dir)
    local_off, local_off_mgr = read_local_offsets(data_dir)

    remaining_sec: float | None = None
    if isinstance(shift_state, dict) and not shift_state.get("released"):
        ends_at = shift_state.get("ends_at")
        if isinstance(ends_at, (int, float)) and ends_at > 0:
            remaining_sec = round(max(0.0, float(ends_at) - time.time()), 1)

    cf_primary = None if no_cf else _cf_presence_status(owner=owner)
    cf_handoff = None if no_cf else _cf_presence_status(owner=handoff_owner)

    return 0, {
        "ok": True,
        "local_shift": shift_state,
        "remaining_shift_seconds": remaining_sec,
        "poller": poller_status,
        "remote_watcher": _check_remote_watcher_health(state_dir),
        "local_offset": local_off,
        "local_offset_mgr": local_off_mgr,
        "cf_shift_relay": cf_primary,
        "cf_shift_handoff": cf_handoff,
        "state_dir": str(state_dir),
        "data_dir": str(data_dir),
        "ts": time.time(),
    }


def run_fetch_file(
    *,
    data_dir: Path,
    file_id: str,
    filename: str | None = None,
    out_path: str | None = None,
    bot: str = "auto",
) -> tuple[int, dict[str, Any]]:
    """Download a Telegram media file by `file_id` (e.g. from previous shift `recent_context`)."""
    clean_fid = str(file_id or "").strip()
    if not clean_fid:
        return 1, {"ok": False, "error": "file_id obbligatorio"}

    bot_arg = str(bot or "auto").strip().lower()
    if bot_arg in ("assistant", "manager"):
        token = tb.resolve_bot_token(bot_role=bot_arg)
    else:
        token = tb.resolve_bot_token()
    if not token:
        return 1, {"ok": False, "error": "TELEGRAM_BOT_TOKEN not found"}

    resolved_name = str(filename or "").strip()
    if not resolved_name:
        handover = tb.load_session_handover(data_dir)
        for item in reversed(handover.get("recent_media") or []):
            if isinstance(item, dict) and item.get("file_id") == clean_fid and item.get("filename"):
                resolved_name = str(item["filename"]).strip()
                break
    if not resolved_name:
        safe_prefix = "".join(c for c in clean_fid[:12] if c.isalnum() or c in ("-", "_")) or "file"
        resolved_name = f"tg_{safe_prefix}.bin"

    safe_name = Path(resolved_name).name.replace("..", "_").strip() or "restored_file.bin"
    dest = Path(out_path).expanduser().resolve() if out_path else (data_dir / "restored_media" / safe_name)
    dest.parent.mkdir(parents=True, exist_ok=True)

    saved = tb.download_telegram_file(token, clean_fid, dest)
    if saved is None or not saved.is_file():
        return 1, {"ok": False, "file_id": clean_fid, "error": "download_telegram_file failed"}

    return 0, {
        "ok": True,
        "file_id": clean_fid,
        "local_path": str(saved),
        "filename": saved.name,
        "size": saved.stat().st_size,
        "ts": time.time(),
    }


# ---------------------------------------------------------------------------
# CLI Argument Parser & Entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Standalone Telegram Shift Relay Coordinator (Cloud Automations + Cloudflare KV)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # acquire
    p_acq = sub.add_parser("acquire", help="Acquire shift lease via Cloudflare KV, seed offset, start poller.")
    p_acq.add_argument("--duration-minutes", type=float, default=None, help="Fixed shift duration in minutes (e.g. 5 or 238).")
    p_acq.add_argument("--slot-hours", default=None, help="Comma-separated slot times in --tz (e.g. '8,12,16,20,20:15').")
    p_acq.add_argument("--daily-end-time", default=None, help=f"Daily end-time cap HH:MM in --tz (default: {DEFAULT_DAILY_END_TIME}; 'none' to disable).")
    p_acq.add_argument("--host", default="remote_uvm", help="Lease host identifier ('remote_uvm' or 'local_pc').")
    p_acq.add_argument("--tz", default=DEFAULT_TZ, help=f"IANA timezone for --slot-hours (default: {DEFAULT_TZ}).")
    p_acq.add_argument("--margin-seconds", type=float, default=DEFAULT_MARGIN_SECONDS, help="Seconds before next slot to end shift (default: 120).")
    p_acq.add_argument("--min-shift-minutes", type=float, default=DEFAULT_MIN_SHIFT_MINUTES, help="Minimum minutes ahead when picking next slot (default: 10).")
    p_acq.add_argument("--acquire-timeout", type=float, default=DEFAULT_ACQUIRE_TIMEOUT, help="Max seconds to wait for previous shift release (default: 240).")
    p_acq.add_argument("--poll-interval", type=float, default=DEFAULT_ACQUIRE_POLL_INTERVAL, help="Polling interval in seconds while waiting for handover (default: 5).")
    p_acq.add_argument("--ttl-sec", type=int, default=DEFAULT_TTL_SEC, help="Cloudflare KV lease TTL in seconds (default: 420).")
    p_acq.add_argument("--heartbeat-sec", type=float, default=DEFAULT_HEARTBEAT_SEC, help="Cloudflare KV heartbeat renewal period in seconds (default: 300).")
    p_acq.add_argument("--owner", default=DEFAULT_OWNER, help=f"Primary KV owner key (default: {DEFAULT_OWNER}).")
    p_acq.add_argument("--handoff-owner", default=DEFAULT_HANDOFF_OWNER, help=f"Handoff signal KV owner key (default: {DEFAULT_HANDOFF_OWNER}).")
    p_acq.add_argument("--no-cf", action="store_true", help="Disable Cloudflare KV coordination (pure timer mode).")
    p_acq.add_argument("--no-start-poller", action="store_true", help="Do not invoke telegram_bridge.py start-poller.")
    p_acq.add_argument("--no-watcher", action="store_true", help="Do not start backoffice_watcher.py --remote-telegram.")
    p_acq.add_argument("--force-on-timeout", action="store_true", help="Acquire anyway if previous shift does not release within --acquire-timeout.")
    p_acq.add_argument("--skip-net-check", action="store_true", help="Skip pre-flight Telegram getMe network check.")
    p_acq.add_argument("--state-dir", default=None, help="Override state directory.")
    p_acq.add_argument("--data-dir", default=None, help="Override data directory.")

    # wait
    p_wait = sub.add_parser("wait", help="Shift-aware disk waiter on events_pending/ with KV heartbeat & handoff detection.")
    p_wait.add_argument("--max-wait", type=float, default=DEFAULT_MAX_WAIT, help="Max idle wait in seconds per cycle (default: 540).")
    p_wait.add_argument("--poll-interval", type=float, default=DEFAULT_WAIT_POLL_INTERVAL, help="Disk polling interval in seconds (default: 0.5).")
    p_wait.add_argument("--coalesce-ms", type=int, default=DEFAULT_COALESCE_MS, help="Coalescing window in ms for burst messages (default: 1000).")
    p_wait.add_argument("--handoff-check-interval", type=float, default=DEFAULT_HANDOFF_CHECK_INTERVAL, help="Cloudflare KV handoff read interval in seconds (default: 15).")
    p_wait.add_argument("--health-stale-seconds", type=float, default=DEFAULT_HEALTH_STALE_SECONDS, help="Poller health staleness threshold in seconds (default: 90).")
    p_wait.add_argument("--requeue-stale-seconds", type=float, default=DEFAULT_REQUEUE_STALE_SECONDS, help="Requeue orphaned processing events after N seconds (default: 600).")
    p_wait.add_argument("--skip-poller-check", action="store_true", help="Skip poller health check.")
    p_wait.add_argument("--network-down-abort-seconds", type=float, default=DEFAULT_NETWORK_DOWN_ABORT_SECONDS, help=f"Emit shift_end(network_egress_blocked) after N seconds of sustained poller network failure (0 disables, default: {int(DEFAULT_NETWORK_DOWN_ABORT_SECONDS)}).")
    p_wait.add_argument("--force-unlock", action="store_true", help="Force-remove stale wait.lock.")
    p_wait.add_argument("--bot-profile", choices=["all", "assistant", "manager"], default="all", help="Bot profile filter (default: all).")
    p_wait.add_argument("--state-dir", default=None, help="Override state directory.")
    p_wait.add_argument("--data-dir", default=None, help="Override data directory.")

    # release
    p_rel = sub.add_parser("release", help="Stop poller, ACK Telegram offset server-side, and release Cloudflare KV lease.")
    p_rel.add_argument("--reason", default="shift_end", help="Release reason recorded in KV meta (default: shift_end).")
    p_rel.add_argument("--owner", default=None, help="Override primary KV owner key.")
    p_rel.add_argument("--no-stop-poller", action="store_true", help="Do not invoke telegram_bridge.py stop-poller.")
    p_rel.add_argument("--no-stop-watcher", action="store_true", help="Do not stop backoffice_watcher.py --remote-telegram.")
    p_rel.add_argument("--skip-telegram-ack", action="store_true", help="Skip server-side Telegram getUpdates(offset=N, timeout=0) ACK.")
    p_rel.add_argument("--no-cf", action="store_true", help="Skip Cloudflare KV release.")
    p_rel.add_argument("--state-dir", default=None, help="Override state directory.")
    p_rel.add_argument("--data-dir", default=None, help="Override data directory.")

    # status
    p_st = sub.add_parser("status", help="Show local shift state, poller health, offsets, and Cloudflare KV status.")
    p_st.add_argument("--owner", default=DEFAULT_OWNER, help=f"Primary KV owner key (default: {DEFAULT_OWNER}).")
    p_st.add_argument("--handoff-owner", default=DEFAULT_HANDOFF_OWNER, help=f"Handoff signal KV owner key (default: {DEFAULT_HANDOFF_OWNER}).")
    p_st.add_argument("--no-cf", action="store_true", help="Skip Cloudflare KV queries.")
    p_st.add_argument("--state-dir", default=None, help="Override state directory.")
    p_st.add_argument("--data-dir", default=None, help="Override data directory.")

    # fetch-file
    p_ff = sub.add_parser("fetch-file", help="Download a Telegram media file by file_id (e.g. from previous shift handover).")
    p_ff.add_argument("--file-id", required=True, help="Telegram file_id to download via getFile.")
    p_ff.add_argument("--filename", default=None, help="Optional target filename (auto-resolved from session_handover.json if omitted).")
    p_ff.add_argument("--out", default=None, help="Optional explicit destination file path.")
    p_ff.add_argument("--bot", choices=["auto", "assistant", "manager"], default="auto", help="Bot profile token to use (default: auto).")
    p_ff.add_argument("--state-dir", default=None, help="Override state directory.")
    p_ff.add_argument("--data-dir", default=None, help="Override data directory.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    state_dir = tb.get_state_dir(args.state_dir)
    data_dir = tb.get_data_dir(state_dir, args.data_dir)

    if args.command == "acquire":
        rc, payload = run_acquire(
            state_dir=state_dir,
            data_dir=data_dir,
            duration_minutes=args.duration_minutes,
            slot_hours=args.slot_hours,
            tz_name=args.tz,
            margin_seconds=args.margin_seconds,
            min_shift_minutes=args.min_shift_minutes,
            daily_end_time=args.daily_end_time,
            host=args.host,
            acquire_timeout=args.acquire_timeout,
            poll_interval=args.poll_interval,
            ttl_sec=args.ttl_sec,
            heartbeat_sec=args.heartbeat_sec,
            owner=args.owner,
            handoff_owner=args.handoff_owner,
            no_cf=args.no_cf,
            no_start_poller=args.no_start_poller,
            no_start_watcher=True if args.no_watcher else None,
            force_on_timeout=args.force_on_timeout,
            skip_net_check=args.skip_net_check,
        )
    elif args.command == "wait":
        rc, payload = run_wait(
            state_dir=state_dir,
            data_dir=data_dir,
            max_wait=args.max_wait,
            poll_interval=args.poll_interval,
            coalesce_ms=args.coalesce_ms,
            handoff_check_interval=args.handoff_check_interval,
            health_stale_seconds=args.health_stale_seconds,
            requeue_stale_seconds=args.requeue_stale_seconds,
            skip_poller_check=args.skip_poller_check,
            force_unlock=args.force_unlock,
            bot_profile=args.bot_profile,
            network_down_abort_seconds=args.network_down_abort_seconds,
        )
    elif args.command == "release":
        rc, payload = run_release(
            state_dir=state_dir,
            data_dir=data_dir,
            reason=args.reason,
            no_stop_poller=args.no_stop_poller,
            no_stop_watcher=args.no_stop_watcher,
            skip_telegram_ack=args.skip_telegram_ack,
            no_cf=args.no_cf,
            owner=args.owner,
        )
    elif args.command == "status":
        rc, payload = run_status(
            state_dir=state_dir,
            data_dir=data_dir,
            owner=args.owner,
            handoff_owner=args.handoff_owner,
            no_cf=args.no_cf,
        )
    elif args.command == "fetch-file":
        rc, payload = run_fetch_file(
            data_dir=data_dir,
            file_id=args.file_id,
            filename=args.filename,
            out_path=args.out,
            bot=args.bot,
        )
    else:
        return 2

    print(json.dumps(payload, ensure_ascii=False, indent=2 if args.command == "status" else None), flush=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
