#!/usr/bin/env python3
"""
telegram_web_tool.py — CLI deterministica sola lettura per estrazione chat/transcript Telegram Web K
su ChromeBackOffice (:9223) via Playwright CDP (zero GUI, zero scroll, zero furto di focus).

Comandi CLI:
  status      Verifica stato ChromeBackOffice e sessione Telegram Web
  login       Apre/mostra ChromeBackOffice su web.telegram.org/k/ per scansione QR code (Tier 0)
  hide        Nasconde (SW_HIDE) la finestra di ChromeBackOffice mantenendo CDP attivo
  chats       Elenca le chat recenti o filtra per --query
  transcript  Estrae il transcript di una chat (--today | --days N | --since YYYY-MM-DD | --export-audio DIR)
  search      Cerca testo in una chat o globalmente su tutte le chat Telegram
"""

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TOOLS_DIR)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import workspace_paths  # noqa: E402
import preferred_contacts  # noqa: E402

_norm_contact_key = preferred_contacts.norm_contact_key
_extract_telegram_target_from_text = preferred_contacts.extract_telegram_target_from_text


def _resolve_preferred_telegram_contact(chat_query: Optional[str]) -> Optional[Dict[str, Any]]:
    return preferred_contacts.resolve_preferred_contact(chat_query, channel="telegram")

CHROME_TOOL = os.path.join(TOOLS_DIR, "chrome_backoffice.py")
CDP_SCRIPT = os.path.join(TOOLS_DIR, "telegram_web_cdp.cjs")
TELEGRAM_URL = "https://web.telegram.org/k/"
DEFAULT_PORT = 9223
IDLE_STOP_MINUTES = 10
NO_WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def sanitize_surrogates(value: Any) -> Any:
    if isinstance(value, str):
        return _SURROGATE_RE.sub("", value)
    if isinstance(value, list):
        return [sanitize_surrogates(v) for v in value]
    if isinstance(value, tuple):
        return tuple(sanitize_surrogates(v) for v in value)
    if isinstance(value, dict):
        return {sanitize_surrogates(k): sanitize_surrogates(v) for k, v in value.items()}
    return value


def print_json(payload: Dict[str, Any]) -> None:
    print(json.dumps(sanitize_surrogates(payload), ensure_ascii=False, indent=2))


def is_cdp_running(port: int) -> bool:
    url = f"http://127.0.0.1:{port}/json/version"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=1.5) as resp:
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def get_cdp_tabs(port: int) -> List[Dict[str, Any]]:
    url = f"http://127.0.0.1:{port}/json/list"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=2.0) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return data if isinstance(data, list) else []
    except Exception:
        pass
    return []


def run_chrome_tool(args: List[str], timeout: int = 20) -> Tuple[int, Dict[str, Any]]:
    cmd = [sys.executable, CHROME_TOOL, *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        creationflags=NO_WINDOW_FLAGS,
    )
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out) if out else {}
    except json.JSONDecodeError:
        data = {"raw_stdout": out, "raw_stderr": (proc.stderr or "").strip()}
    return proc.returncode, data


def ensure_chrome_hidden(port: int, prefer_headless: bool = True) -> Optional[Dict[str, Any]]:
    if is_cdp_running(port):
        return None
    mode_flag = "--headless" if prefer_headless else "--hidden"
    rc, res = run_chrome_tool(["start", mode_flag, "--port", str(port), "--url", TELEGRAM_URL], timeout=25)
    if rc != 0:
        raise RuntimeError(f"Impossibile avviare ChromeBackOffice su :{port}: {json.dumps(res, ensure_ascii=False)}")
    return res


def cancel_chrome_idle_stop(port: int) -> None:
    """Disarma istantaneamente (< 1ms) un eventuale timer di chiusura pendente prima del lavoro CDP."""
    try:
        if TOOLS_DIR not in sys.path:
            sys.path.insert(0, TOOLS_DIR)
        import chrome_backoffice  # type: ignore

        chrome_backoffice.cancel_idle_timer(port=int(port), remove_task=False)
    except Exception:
        pass


def enforce_chrome_hidden(
    port: int,
    only_if_offscreen: bool = False,
    idle_stop_minutes: Optional[float] = None,
    armed_by: str = "telegram_web_tool",
) -> None:
    args = ["hide", "--port", str(int(port))]
    if only_if_offscreen:
        args.append("--if-offscreen")
    if idle_stop_minutes is not None and float(idle_stop_minutes) > 0:
        args.extend(["--idle-stop", str(idle_stop_minutes), "--armed-by", armed_by])
    try:
        run_chrome_tool(args, timeout=12)
    except Exception:
        pass


def run_node_cdp(config: Dict[str, Any], timeout: int = 45) -> Tuple[int, Dict[str, Any]]:
    node_exe = workspace_paths.resolve_node_exe("node") or "node"
    cmd = [node_exe, CDP_SCRIPT, "--config-json", json.dumps(config, ensure_ascii=False)]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        creationflags=NO_WINDOW_FLAGS,
    )
    raw = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    try:
        data = json.loads(raw) if raw else {"ok": False, "error": "Output vuoto da telegram_web_cdp.cjs"}
    except json.JSONDecodeError:
        data = {
            "ok": False,
            "error": "Output non JSON da telegram_web_cdp.cjs",
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        }
    return proc.returncode, sanitize_surrogates(data)


def parse_date_bounds(
    today: bool,
    days: Optional[int],
    since: Optional[str],
    until: Optional[str],
    default_days: int = 1,
) -> Tuple[int, int, str]:
    now = datetime.datetime.now()
    until_dt = now

    if until:
        d_u = datetime.datetime.strptime(until, "%Y-%m-%d")
        until_dt = d_u.replace(hour=23, minute=59, second=59, microsecond=0)

    if since:
        d_s = datetime.datetime.strptime(since, "%Y-%m-%d")
        since_dt = d_s.replace(hour=0, minute=0, second=0, microsecond=0)
        label = f"{since} -> {until or now.strftime('%Y-%m-%d')}"
    elif today:
        since_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        label = f"oggi ({now.strftime('%Y-%m-%d')})"
    else:
        n_days = days if days is not None else default_days
        since_dt = now - datetime.timedelta(days=max(1, n_days))
        label = f"ultimi {n_days} giorni"

    return int(since_dt.timestamp()), int(until_dt.timestamp()), label


def format_transcript_lines(messages: List[Dict[str, Any]], single_day: bool) -> List[str]:
    lines: List[str] = []
    for m in messages:
        ts_label = m.get("timeLocal", "") if single_day else f"{m.get('dateLocal', '')} {m.get('timeLocal', '')}".strip()
        sender = m.get("sender", "Contatto")
        text = m.get("text", "")
        quoted = m.get("quoted")
        if quoted:
            content = f'(risposta a "{quoted}") {text}'
        else:
            content = text
        if m.get("audioPath"):
            content = f"{content} (audio: {m['audioPath']})"
        elif m.get("audioError"):
            content = f"{content} (errore export audio: {m['audioError']})"
        lines.append(f"[{ts_label}] {sender}: {content}")
    return lines


def _format_audio_duration(duration: Any) -> Optional[str]:
    if duration is None or isinstance(duration, bool):
        return None
    try:
        secs = int(round(float(duration)))
    except (TypeError, ValueError):
        return None
    if secs <= 0:
        return None
    mins, rem = divmod(secs, 60)
    return f"{mins}:{rem:02d}"


def format_transcript_markdown(messages: List[Dict[str, Any]], single_day: bool = False) -> List[str]:
    blocks: List[str] = []
    current_date: Optional[str] = None
    for raw_m in messages:
        m = sanitize_surrogates(raw_m)
        date_local = (m.get("dateLocal") or "").strip()
        if date_local and date_local != current_date:
            blocks.append(f"### {date_local}")
            current_date = date_local

        time_local = (m.get("timeLocal") or "").strip()
        ts_label = time_local or f"{date_local}".strip()

        sender = m.get("sender", "Contatto")
        text = (m.get("text") or "").strip()

        audio_suffix = ""
        if m.get("audioPath"):
            dur_str = _format_audio_duration(m.get("audioDuration"))
            if dur_str:
                audio_suffix = f"(audio: {m['audioPath']}, durata: {dur_str})"
            else:
                audio_suffix = f"(audio: {m['audioPath']})"
        elif m.get("audioError"):
            audio_suffix = f"(errore export audio: {m['audioError']})"

        if text and audio_suffix:
            body = f"{text} {audio_suffix}"
        elif audio_suffix:
            body = audio_suffix
        else:
            body = text

        quoted = (m.get("quoted") or "").strip() if isinstance(m.get("quoted"), str) else m.get("quoted")
        if quoted:
            blocks.append(f'**[{ts_label}] {sender}:**\n> ↩️ *"{quoted}"*\n{body}')
        elif "\n" in body:
            blocks.append(f"**[{ts_label}] {sender}:**\n{body}")
        else:
            blocks.append(f"**[{ts_label}] {sender}:** {body}")
    return blocks


def _format_chat_label(chat_info: Dict[str, Any], fallback: str = "") -> str:
    title = str(chat_info.get("title") or fallback or "Chat").strip()
    username = str(chat_info.get("username") or "").strip()
    cid = str(chat_info.get("id") or chat_info.get("peerId") or "").strip()
    parts = [title]
    if username:
        parts.append(f"(@{username.lstrip('@')})")
    if cid:
        parts.append(f"[ID: {cid}]")
    return " ".join(parts)


def _format_candidate_line(idx: int, c: Dict[str, Any]) -> str:
    label = _format_chat_label(c)
    last_d = str(c.get("lastDateLocal") or "").strip()
    last_t = str(c.get("lastTimeLocal") or "").strip()
    when = f"{last_d} {last_t}".strip() or str(c.get("lastIso") or "n/d")
    sender = str(c.get("lastSender") or ("Tu" if c.get("lastFromMe") else c.get("title") or "Contatto"))
    preview = str(c.get("lastPreview") or "").replace("\n", " ").strip()
    detail = f"ultimo msg: {when} (da {sender}{': ' + preview if preview else ''})"
    if c.get("lastFromMe") and c.get("lastIncomingDateLocal"):
        inc_when = f"{c.get('lastIncomingDateLocal')} {c.get('lastIncomingTimeLocal') or ''}".strip()
        detail += f"; ultimo ricevuto: {inc_when}"
    return f"{idx}. **{label}** — {detail}"


def cmd_status(args: argparse.Namespace) -> int:
    port = args.port
    running = is_cdp_running(port)
    if not running and not args.autostart:
        print_json(
            {
                "ok": True,
                "chrome_running": False,
                "port": port,
                "logged_in": False,
                "needs_login": False,
                "note": "ChromeBackOffice non avviato. Usa `login` o passa `--autostart`.",
            }
        )
        return 0

    was_running = running
    if not running and args.autostart:
        ensure_chrome_hidden(port)
    cancel_chrome_idle_stop(port)

    try:
        rc, res = run_node_cdp({"action": "status", "port": port, "waitMs": 12000})
    finally:
        enforce_chrome_hidden(
            port,
            only_if_offscreen=was_running,
            idle_stop_minutes=IDLE_STOP_MINUTES,
            armed_by="telegram_web_tool",
        )
    res["chrome_running"] = True
    res["port"] = port
    if res.get("needs_login"):
        res["action_required"] = f"Esegui `python tools/telegram_web_tool.py login --port {port}` e inquadra il QR code."
    print_json(res)
    return 0 if rc == 0 and res.get("ok") else 1


def cmd_login(args: argparse.Namespace) -> int:
    port = args.port
    if not is_cdp_running(port):
        rc, res = run_chrome_tool(["start", "--visible", "--port", str(port), "--url", TELEGRAM_URL], timeout=25)
        print_json(
            {
                "ok": rc == 0,
                "action": "started_visible",
                "port": port,
                "details": res,
                "next_step": "Inquadra il QR code su Telegram Web, poi esegui `python tools/telegram_web_tool.py hide`.",
            }
        )
        return rc

    tabs = get_cdp_tabs(port)
    has_tg = any("web.telegram.org" in str(t.get("url", "")) for t in tabs)
    rc, res = run_chrome_tool(["show", "--port", str(port), "--url", TELEGRAM_URL], timeout=15)
    print_json(
        {
            "ok": rc == 0,
            "action": "shown_existing",
            "port": port,
            "telegram_tab_already_open": has_tg,
            "details": res,
            "next_step": "Inquadra il QR code su Telegram Web, poi esegui `python tools/telegram_web_tool.py hide`.",
        }
    )
    return rc


def cmd_hide(args: argparse.Namespace) -> int:
    rc, res = run_chrome_tool(["hide", "--port", str(args.port)], timeout=15)
    print_json(res)
    return rc


def cmd_chats(args: argparse.Namespace) -> int:
    port = args.port
    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port)
    cancel_chrome_idle_stop(port)
    try:
        rc, res = run_node_cdp(
            {
                "action": "chats",
                "port": port,
                "query": args.query,
                "limit": args.limit,
            }
        )
    finally:
        enforce_chrome_hidden(
            port,
            only_if_offscreen=was_running,
            idle_stop_minutes=IDLE_STOP_MINUTES,
            armed_by="telegram_web_tool",
        )
    if not res.get("logged_in"):
        res["action_required"] = f"Sessione Telegram Web non collegata. Esegui `python tools/telegram_web_tool.py login --port {port}`."
        print_json(res)
        return 1
    print_json(res)
    return 0 if rc == 0 and res.get("ok") else 1


def cmd_transcript(args: argparse.Namespace) -> int:
    port = args.port
    if not args.chat and not args.chat_id:
        print_json({"ok": False, "error": "Specifica --chat oppure --chat-id."})
        return 1

    last_n = getattr(args, "last", None)
    explicit_date_filter = bool(args.today or args.days is not None or args.since or args.until)
    if last_n and not explicit_date_filter:
        since_sec = 0
        until_sec = int(datetime.datetime.now().timestamp()) + 86400
        range_label = f"ultimi {int(last_n)} messaggi"
    else:
        since_sec, until_sec, range_label = parse_date_bounds(
            today=args.today,
            days=args.days,
            since=args.since,
            until=args.until,
            default_days=1,
        )
    export_audio_dir = os.path.abspath(args.export_audio) if args.export_audio else None

    preferred_contact: Optional[Dict[str, Any]] = None
    eff_chat_id = args.chat_id
    eff_chat = args.chat
    if args.chat and not args.chat_id:
        preferred_contact = _resolve_preferred_telegram_contact(args.chat)
        if preferred_contact:
            if preferred_contact.get("chat_id"):
                eff_chat_id = preferred_contact["chat_id"]
            elif preferred_contact.get("username"):
                eff_chat = f"@{preferred_contact['username']}"

    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port, prefer_headless=True)
    cancel_chrome_idle_stop(port)
    try:
        cdp_cfg: Dict[str, Any] = {
            "action": "transcript",
            "port": port,
            "chat": eff_chat,
            "chatId": eff_chat_id,
            "sinceSec": since_sec,
            "untilSec": until_sec,
            "limit": args.limit,
            "maxPages": args.max_pages,
            "onAmbiguous": getattr(args, "on_ambiguous", "auto"),
            "explicitDateFilter": explicit_date_filter,
        }
        if last_n and int(last_n) > 0:
            cdp_cfg["last"] = int(last_n)
        if export_audio_dir:
            cdp_cfg["exportAudioDir"] = export_audio_dir
            cdp_cfg["audioLimit"] = args.audio_limit
            cdp_cfg["includeAudioFiles"] = bool(getattr(args, "include_audio_files", False))
        rc, res = run_node_cdp(cdp_cfg, timeout=90 if export_audio_dir else 60)
    finally:
        enforce_chrome_hidden(
            port,
            only_if_offscreen=was_running,
            idle_stop_minutes=IDLE_STOP_MINUTES,
            armed_by="telegram_web_tool",
        )

    if not res.get("logged_in"):
        res["action_required"] = f"Sessione Telegram Web non collegata. Esegui `python tools/telegram_web_tool.py login --port {port}`."
        print_json(res)
        return 1

    if rc != 0 or not res.get("ok"):
        print_json(res)
        return 1

    ambiguous_mode = res.get("ambiguous_mode", "single")
    messages = res.get("messages") or []
    exported_audio = res.get("exportedAudio") or []
    other_chats = res.get("otherMatchedChats") or []

    if args.format == "json":
        json_payload: Dict[str, Any] = {
            "ok": True,
            "ambiguous": bool(res.get("ambiguous", False)),
            "ambiguous_mode": ambiguous_mode,
            "chat": res.get("chat"),
            "range": range_label,
            "messages_count": res.get("messages_count", len(messages)),
            "otherMatchedChats": other_chats,
            "timings_ms": res.get("timings_ms"),
            "messages": messages,
        }
        if ambiguous_mode == "multi" and res.get("chats"):
            json_payload["chats"] = res.get("chats")
        if ambiguous_mode == "ask" and res.get("candidates"):
            json_payload["candidates"] = res.get("candidates")
            json_payload["action_required"] = "choose_chat"
        if export_audio_dir or exported_audio:
            json_payload["exported_audio"] = exported_audio
        if preferred_contact:
            json_payload["resolved_from_preference"] = preferred_contact
        output_text = json.dumps(sanitize_surrogates(json_payload), ensure_ascii=False, indent=2)
    elif ambiguous_mode == "ask":
        cands = res.get("candidates") or []
        lines_out = [
            f'> ⚠️ **Trovate {len(cands)} chat compatibili per "{args.chat}" — Scegli quale leggere con `--chat-id <ID>`:**',
            "",
        ]
        for idx, c in enumerate(cands, start=1):
            lines_out.append(_format_candidate_line(idx, c))
        output_text = "\n".join(lines_out)
    elif ambiguous_mode == "multi":
        chats_list = res.get("chats") or []
        banner = [
            f'> ⚠️ **Trovate {len(chats_list)} chat compatibili per "{args.chat}" — Estratte tutte (dalla più recente):**'
        ]
        for idx, sub in enumerate(chats_list, start=1):
            banner.append(f"> {_format_candidate_line(idx, sub.get('chat') or {})}")
        sections: List[str] = ["\n".join(banner)]
        for idx, sub in enumerate(chats_list, start=1):
            c_info = sub.get("chat") or {}
            c_msgs = sub.get("messages") or []
            label = _format_chat_label(c_info, fallback=str(args.chat or ""))
            if args.format == "markdown":
                sec_hdr = "\n".join(
                    [
                        f"# Transcript Telegram ({idx}/{len(chats_list)}): {label}",
                        f"- Intervallo: {range_label}",
                        f"- Messaggi: {len(c_msgs)}",
                    ]
                )
                blocks = format_transcript_markdown(c_msgs, single_day=False)
                sections.append(f"{sec_hdr}\n\n" + "\n\n".join(blocks) if blocks else sec_hdr)
            else:
                sec_hdr = f"=== ({idx}/{len(chats_list)}) {label} [{range_label}, {len(c_msgs)} msg] ==="
                tlines = format_transcript_lines(c_msgs, single_day=False)
                sections.append(sec_hdr + ("\n" + "\n".join(tlines) if tlines else ""))
        output_text = "\n\n---\n\n".join(sections)
    elif args.format == "markdown":
        chat_info = res.get("chat") or {}
        label = _format_chat_label(chat_info, fallback=str(args.chat or args.chat_id or ""))
        hdr_lines = [
            f"# Transcript Telegram: {label}",
            f"- Intervallo: {range_label}",
            f"- Messaggi: {len(messages)}",
        ]
        if other_chats:
            hdr_lines.append("")
            hdr_lines.append(f"> ⚠️ **Altre chat compatibili trovate ({len(other_chats)}):**")
            for idx, oc in enumerate(other_chats, start=1):
                hdr_lines.append(f"> {_format_candidate_line(idx, oc)}")
        header_text = "\n".join(hdr_lines)
        blocks = format_transcript_markdown(messages, single_day=False)
        output_text = f"{header_text}\n\n" + "\n\n".join(blocks) if blocks else header_text
    else:
        lines = format_transcript_lines(messages, single_day=False)
        output_text = "\n".join(lines)

    output_text = sanitize_surrogates(output_text)

    if args.out:
        out_abs = os.path.abspath(args.out)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            fh.write(output_text)
        out_summary: Dict[str, Any] = {
            "ok": True,
            "ambiguous": bool(res.get("ambiguous", False)),
            "ambiguous_mode": ambiguous_mode,
            "chat": res.get("chat"),
            "range": range_label,
            "messages_count": res.get("messages_count", len(messages)),
            "total_in_range": res.get("totalInRange", len(messages)),
            "otherMatchedChats": other_chats,
            "out_path": out_abs,
            "bytes": len(output_text.encode("utf-8")),
            "timings_ms": res.get("timings_ms"),
        }
        if export_audio_dir or exported_audio:
            out_summary["exported_audio"] = exported_audio
        if preferred_contact:
            out_summary["resolved_from_preference"] = preferred_contact
        print_json(out_summary)
    else:
        print(output_text)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    port = args.port
    since_sec, until_sec, range_label = parse_date_bounds(
        today=False,
        days=args.days,
        since=args.since,
        until=args.until,
        default_days=7,
    )
    preferred_contact: Optional[Dict[str, Any]] = None
    eff_chat_id = args.chat_id
    eff_chat = args.chat
    if args.chat and not args.chat_id:
        preferred_contact = _resolve_preferred_telegram_contact(args.chat)
        if preferred_contact:
            if preferred_contact.get("chat_id"):
                eff_chat_id = preferred_contact["chat_id"]
            elif preferred_contact.get("username"):
                eff_chat = f"@{preferred_contact['username']}"

    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port)
    cancel_chrome_idle_stop(port)
    try:
        rc, res = run_node_cdp(
            {
                "action": "search",
                "port": port,
                "query": args.query,
                "chat": eff_chat,
                "chatId": eff_chat_id,
                "sinceSec": since_sec,
                "untilSec": until_sec,
                "limit": args.limit,
            },
            timeout=60,
        )
    finally:
        enforce_chrome_hidden(
            port,
            only_if_offscreen=was_running,
            idle_stop_minutes=IDLE_STOP_MINUTES,
            armed_by="telegram_web_tool",
        )
    if not res.get("logged_in"):
        res["action_required"] = f"Sessione Telegram Web non collegata. Esegui `python tools/telegram_web_tool.py login --port {port}`."
        print_json(res)
        return 1
    res["range"] = range_label
    if preferred_contact:
        res["resolved_from_preference"] = preferred_contact
    print_json(res)
    return 0 if rc == 0 and res.get("ok") else 1


def _check_telegram_send_policy() -> Dict[str, Any]:
    try:
        try:
            import send_policy_manager as spm  # type: ignore
        except ImportError:
            from tools import send_policy_manager as spm  # type: ignore
        return spm.get_channel_policy("telegram")
    except Exception as exc:
        return {
            "channel": "telegram",
            "label": "Telegram",
            "require_confirmation": True,
            "auto_send_allowed": False,
            "prompt_count": 0,
            "max_prompts": 5,
            "should_offer_auto_send": False,
            "suggested_hint": None,
            "policy_error": str(exc),
        }


def _format_send_policy_payload(pol: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "channel": "telegram",
        "require_confirmation": bool(pol.get("require_confirmation", True)),
        "should_offer_auto_send": bool(pol.get("should_offer_auto_send", False)),
        "prompt_count": int(pol.get("prompt_count") or 0),
        "max_prompts": int(pol.get("max_prompts") or 5),
        "suggested_hint": pol.get("suggested_hint"),
    }
    if pol.get("policy_error"):
        out["policy_error"] = pol["policy_error"]
    return out


def _maybe_record_telegram_prompt(pol: Dict[str, Any], no_record_prompt: bool = False) -> Dict[str, Any]:
    out = _format_send_policy_payload(pol)
    if pol.get("should_offer_auto_send") and not no_record_prompt:
        try:
            try:
                import send_policy_manager as spm  # type: ignore
            except ImportError:
                from tools import send_policy_manager as spm  # type: ignore
            spm.record_auto_send_prompt("telegram")
            out["prompt_recorded"] = True
        except Exception as exc:
            out["prompt_record_error"] = str(exc)
    return out


def _collect_files(args: argparse.Namespace) -> Tuple[List[str], Optional[str]]:
    raw_list: List[str] = []
    if getattr(args, "file", None):
        raw_list.extend(args.file)
    if getattr(args, "files", None):
        raw_list.extend(args.files)
    resolved: List[str] = []
    for raw in raw_list:
        s = str(raw or "").strip()
        if not s:
            continue
        p: str
        try:
            import workspace_paths as wp  # type: ignore
            p = str(wp.resolve_uri(s).resolve())
        except Exception:
            p = os.path.abspath(os.path.expanduser(s))
        if not os.path.isfile(p):
            return [], f"File allegato non trovato: {p}"
        resolved.append(p)
    return resolved, None


def _read_text_arg(args: argparse.Namespace) -> Tuple[str, Optional[str]]:
    text_val = getattr(args, "text", None) or ""
    text_file = getattr(args, "text_file", None)
    if text_file:
        try:
            with open(text_file, "r", encoding="utf-8") as fh:
                text_val = fh.read()
        except OSError as exc:
            return "", f"Impossibile leggere --text-file: {exc}"
    return str(text_val), None


def cmd_draft(args: argparse.Namespace) -> int:
    port = args.port
    if not args.chat and not args.chat_id:
        print_json({"ok": False, "sent": False, "error": "Specifica --chat oppure --chat-id."})
        return 1
    text_val, text_err = _read_text_arg(args)
    if text_err:
        print_json({"ok": False, "sent": False, "error": text_err})
        return 1
    files, file_err = _collect_files(args)
    if file_err:
        print_json({"ok": False, "sent": False, "error": file_err})
        return 1
    if not text_val.strip() and not files:
        print_json({"ok": False, "sent": False, "error": "Specifica --text/--text-file oppure almeno un --file."})
        return 1

    preferred_contact: Optional[Dict[str, Any]] = None
    eff_chat_id = args.chat_id
    eff_chat = args.chat
    if args.chat and not args.chat_id:
        preferred_contact = _resolve_preferred_telegram_contact(args.chat)
        if preferred_contact:
            if preferred_contact.get("chat_id"):
                eff_chat_id = preferred_contact["chat_id"]
            elif preferred_contact.get("username"):
                eff_chat = f"@{preferred_contact['username']}"

    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port, prefer_headless=not bool(args.show))
    cancel_chrome_idle_stop(port)
    rc = 1
    res: Dict[str, Any] = {}
    try:
        rc, res = run_node_cdp(
            {
                "action": "draft",
                "port": port,
                "chat": eff_chat,
                "chatId": eff_chat_id,
                "text": text_val,
                "files": files,
                "openChat": bool(args.show),
            },
            timeout=45,
        )
        if args.show:
            show_args = ["show", "--port", str(port), "--url", TELEGRAM_URL]
            if getattr(args, "dock", False):
                show_args.append("--dock")
            show_rc, show_res = run_chrome_tool(show_args, timeout=15)
            res["window_shown"] = show_rc == 0
            res["show_details"] = show_res
        else:
            res["window_shown"] = False
    finally:
        if not args.show:
            enforce_chrome_hidden(
                port,
                only_if_offscreen=was_running,
                idle_stop_minutes=IDLE_STOP_MINUTES,
                armed_by="telegram_web_tool",
            )

    if preferred_contact:
        res["resolved_from_preference"] = preferred_contact
    res["sent"] = False
    pol = _check_telegram_send_policy()
    res["send_policy"] = _format_send_policy_payload(pol)
    if not res.get("logged_in"):
        res["action_required"] = f"Sessione Telegram Web non collegata. Esegui `python tools/telegram_web_tool.py login --port {port}`."
        print_json(res)
        return 1
    print_json(res)
    return 0 if rc == 0 and res.get("ok") else 1


def cmd_send(args: argparse.Namespace) -> int:
    port = args.port
    if not args.chat and not args.chat_id:
        print_json({"ok": False, "sent": False, "error": "Specifica --chat oppure --chat-id."})
        return 1
    text_val, text_err = _read_text_arg(args)
    if text_err:
        print_json({"ok": False, "sent": False, "error": text_err})
        return 1
    files, file_err = _collect_files(args)
    if file_err:
        print_json({"ok": False, "sent": False, "error": file_err})
        return 1
    if not text_val.strip() and not files:
        print_json({"ok": False, "sent": False, "error": "Specifica --text/--text-file oppure almeno un --file."})
        return 1

    confirm_send = bool(getattr(args, "confirm_send", False))
    pol = _check_telegram_send_policy()
    if pol.get("require_confirmation", True) and not confirm_send:
        print_json(
            {
                "ok": False,
                "sent": False,
                "blocked_by": "send_policy_guardrail",
                "require_confirmation": True,
                "error": (
                    "Conferma invio richiesta per Telegram (Safe Drafts attivo). "
                    "Prepara prima una bozza con `draft` oppure passa `--confirm-send` dopo conferma esplicita dell'utente."
                ),
            }
        )
        return 2

    preferred_contact: Optional[Dict[str, Any]] = None
    eff_chat_id = args.chat_id
    eff_chat = args.chat
    if args.chat and not args.chat_id:
        preferred_contact = _resolve_preferred_telegram_contact(args.chat)
        if preferred_contact:
            if preferred_contact.get("chat_id"):
                eff_chat_id = preferred_contact["chat_id"]
            elif preferred_contact.get("username"):
                eff_chat = f"@{preferred_contact['username']}"

    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port)
    cancel_chrome_idle_stop(port)
    guard_ambiguous = bool(not confirm_send and not args.chat_id and not preferred_contact)
    cdp_timeout = max(60, 45 + 30 * len(files))
    rc = 1
    res: Dict[str, Any] = {}
    try:
        rc, res = run_node_cdp(
            {
                "action": "send",
                "port": port,
                "chat": eff_chat,
                "chatId": eff_chat_id,
                "text": text_val,
                "files": files,
                "asPhoto": bool(getattr(args, "as_photo", False)),
                "guardAmbiguousRecipient": guard_ambiguous,
            },
            timeout=cdp_timeout,
        )
    finally:
        enforce_chrome_hidden(
            port,
            only_if_offscreen=was_running,
            idle_stop_minutes=IDLE_STOP_MINUTES,
            armed_by="telegram_web_tool",
        )

    if preferred_contact:
        res["resolved_from_preference"] = preferred_contact

    if res.get("blocked_reason") == "ambiguous_recipient":
        res["sent"] = False
        res["needs_confirmation"] = True
        res["confirmation_reason"] = "ambiguous_recipient"
        res["send_policy"] = _format_send_policy_payload(pol)
        print_json(res)
        return 0

    if rc == 0 and res.get("ok") and res.get("sent") and confirm_send:
        res["send_policy"] = _maybe_record_telegram_prompt(
            pol,
            no_record_prompt=bool(getattr(args, "no_record_prompt", False)),
        )
    else:
        res["send_policy"] = _format_send_policy_payload(pol)

    if not res.get("logged_in"):
        res["action_required"] = f"Sessione Telegram Web non collegata. Esegui `python tools/telegram_web_tool.py login --port {port}`."
        print_json(res)
        return 1
    print_json(res)
    return 0 if rc == 0 and res.get("ok") else 1


def cmd_dispatch(args: argparse.Namespace) -> int:
    port = args.port
    if not args.chat and not args.chat_id:
        print_json({"ok": False, "sent": False, "error": "Specifica --chat oppure --chat-id."})
        return 1
    text_val, text_err = _read_text_arg(args)
    if text_err:
        print_json({"ok": False, "sent": False, "error": text_err})
        return 1
    files, file_err = _collect_files(args)
    if file_err:
        print_json({"ok": False, "sent": False, "error": file_err})
        return 1
    if not text_val.strip() and not files:
        print_json({"ok": False, "sent": False, "error": "Specifica --text/--text-file oppure almeno un --file."})
        return 1

    preferred_contact: Optional[Dict[str, Any]] = None
    eff_chat_id = args.chat_id
    eff_chat = args.chat
    if args.chat and not args.chat_id:
        preferred_contact = _resolve_preferred_telegram_contact(args.chat)
        if preferred_contact:
            if preferred_contact.get("chat_id"):
                eff_chat_id = preferred_contact["chat_id"]
            elif preferred_contact.get("username"):
                eff_chat = f"@{preferred_contact['username']}"

    confirm_send = bool(getattr(args, "confirm_send", False))
    show_win = bool(getattr(args, "show", False))
    pol = _check_telegram_send_policy()
    if confirm_send:
        cdp_action = "send"
        guard_ambiguous = False
    elif pol.get("require_confirmation", True):
        cdp_action = "draft"
        guard_ambiguous = False
    else:
        cdp_action = "send"
        guard_ambiguous = bool(not args.chat_id and not preferred_contact)

    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port, prefer_headless=not (cdp_action == "draft" and show_win))
    cancel_chrome_idle_stop(port)
    cdp_timeout = max(60, 45 + 30 * len(files))
    rc = 1
    res: Dict[str, Any] = {}
    try:
        rc, res = run_node_cdp(
            {
                "action": cdp_action,
                "port": port,
                "chat": eff_chat,
                "chatId": eff_chat_id,
                "text": text_val,
                "files": files,
                "asPhoto": bool(getattr(args, "as_photo", False)),
                "openChat": bool(cdp_action == "draft" and show_win),
                "guardAmbiguousRecipient": guard_ambiguous,
            },
            timeout=cdp_timeout,
        )
        if cdp_action == "draft" and show_win:
            show_args = ["show", "--port", str(port), "--url", TELEGRAM_URL]
            if getattr(args, "dock", False):
                show_args.append("--dock")
            show_rc, show_res = run_chrome_tool(show_args, timeout=15)
            res["window_shown"] = show_rc == 0
            res["show_details"] = show_res
        elif cdp_action == "draft":
            res["window_shown"] = False
    finally:
        if not (cdp_action == "draft" and show_win):
            enforce_chrome_hidden(
                port,
                only_if_offscreen=was_running,
                idle_stop_minutes=IDLE_STOP_MINUTES,
                armed_by="telegram_web_tool",
            )

    if preferred_contact:
        res["resolved_from_preference"] = preferred_contact

    if not res.get("logged_in"):
        res["send_policy"] = _format_send_policy_payload(pol)
        res["action_required"] = f"Sessione Telegram Web non collegata. Esegui `python tools/telegram_web_tool.py login --port {port}`."
        print_json(res)
        return 1

    if cdp_action == "draft":
        res["sent"] = False
        res["needs_confirmation"] = True
        res["confirmation_reason"] = "require_confirmation"
        res["send_policy"] = _format_send_policy_payload(pol)
        print_json(res)
        return 0 if rc == 0 and res.get("ok") else 1

    if res.get("blocked_reason") == "ambiguous_recipient":
        res["sent"] = False
        res["needs_confirmation"] = True
        res["confirmation_reason"] = "ambiguous_recipient"
        res["send_policy"] = _format_send_policy_payload(pol)
        print_json(res)
        return 0

    res["needs_confirmation"] = False
    if rc == 0 and res.get("ok") and res.get("sent") and confirm_send:
        res["send_policy"] = _maybe_record_telegram_prompt(
            pol,
            no_record_prompt=bool(getattr(args, "no_record_prompt", False)),
        )
    else:
        res["send_policy"] = _format_send_policy_payload(pol)
    print_json(res)
    return 0 if rc == 0 and res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="telegram_web_tool.py",
        description="Estrazione sola lettura di chat e transcript da Telegram Web K su ChromeBackOffice (:9223).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Verifica stato ChromeBackOffice e login Telegram Web.")
    p_st.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_st.add_argument("--autostart", action="store_true", help="Avvia ChromeBackOffice --hidden se spento.")
    p_st.set_defaults(func=cmd_status)

    p_lg = sub.add_parser("login", help="Mostra ChromeBackOffice su Telegram Web per scansione QR code.")
    p_lg.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_lg.set_defaults(func=cmd_login)

    p_hd = sub.add_parser("hide", help="Nasconde la finestra di ChromeBackOffice (SW_HIDE).")
    p_hd.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_hd.set_defaults(func=cmd_hide)

    p_ch = sub.add_parser("chats", help="Elenca o cerca le chat recenti.")
    p_ch.add_argument("--query", type=str, default=None)
    p_ch.add_argument("--limit", type=int, default=20)
    p_ch.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_ch.set_defaults(func=cmd_chats)

    p_tr = sub.add_parser("transcript", help="Estrae il transcript di una chat.")
    p_tr.add_argument("--chat", type=str, default=None, help="Nome, @username o parte del titolo chat.")
    p_tr.add_argument("--chat-id", type=str, default=None, help="peerId esatto (es. 5743306554 o -100...).")
    p_tr.add_argument("--today", action="store_true", help="Solo messaggi dalle 00:00 di oggi.")
    p_tr.add_argument("--days", type=int, default=None, help="Messaggi degli ultimi N giorni (default: 1).")
    p_tr.add_argument("--last", type=int, default=None, help="Estrae gli ultimi N messaggi della chat (es. --last 5) senza dover specificare --days.")
    p_tr.add_argument("--since", type=str, default=None, help="Data iniziale YYYY-MM-DD.")
    p_tr.add_argument("--until", type=str, default=None, help="Data finale YYYY-MM-DD.")
    p_tr.add_argument("--limit", type=int, default=500, help="Numero massimo di messaggi (0 = nessun limite).")
    p_tr.add_argument("--max-pages", type=int, default=40, help="Massimo blocchi getHistory (100 msg/pagina).")
    p_tr.add_argument(
        "--on-ambiguous",
        choices=("auto", "both", "ask", "first"),
        default="auto",
        help="Gestione omonimie: auto (estrae 2-3 chat, chiede su 4+), both, ask, first.",
    )
    p_tr.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    p_tr.add_argument("--out", type=str, default=None, help="Salva il transcript su file UTF-8.")
    p_tr.add_argument(
        "--export-audio",
        type=str,
        default=None,
        help="Cartella in cui esportare i messaggi vocali (.ogg) del range per trascrizione via read_file.",
    )
    p_tr.add_argument(
        "--include-audio-files",
        action="store_true",
        help="Con --export-audio, esporta anche file audio/MP3 (type=audio), non solo vocali (ptt).",
    )
    p_tr.add_argument(
        "--audio-limit",
        type=int,
        default=20,
        help="Numero massimo di vocali/audio da esportare (0 = nessun limite, default: 20).",
    )
    p_tr.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_tr.set_defaults(func=cmd_transcript)

    p_se = sub.add_parser("search", help="Cerca una parola in una chat o globalmente su Telegram.")
    p_se.add_argument("--query", type=str, required=True)
    p_se.add_argument("--chat", type=str, default=None)
    p_se.add_argument("--chat-id", type=str, default=None)
    p_se.add_argument("--days", type=int, default=None, help="Ultimi N giorni (default: 7).")
    p_se.add_argument("--since", type=str, default=None, help="Data iniziale YYYY-MM-DD.")
    p_se.add_argument("--until", type=str, default=None, help="Data finale YYYY-MM-DD.")
    p_se.add_argument("--limit", type=int, default=50)
    p_se.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_se.set_defaults(func=cmd_search)

    p_dr = sub.add_parser("draft", help="Prepara una bozza Telegram Web su ChromeBackOffice (:9223) senza inviarla.")
    p_dr.add_argument("--chat", type=str, default=None, help="Nome, @username o parte del titolo chat.")
    p_dr.add_argument("--chat-id", type=str, default=None, help="peerId esatto.")
    p_dr.add_argument("--text", type=str, default=None, help="Testo della bozza.")
    p_dr.add_argument("--text-file", type=str, default=None, help="Percorso file UTF-8 contenente il testo.")
    p_dr.add_argument("--file", action="append", default=None, help="Percorso file da allegare (ripetibile).")
    p_dr.add_argument("--files", nargs="+", default=None, help="Elenco percorsi file da allegare.")
    p_dr.add_argument("--show", action="store_true", help="Mostra ChromeBackOffice (solo su richiesta utente).")
    p_dr.add_argument("--dock", action="store_true", help="Affianca con Antigravity Dock (con --show).")
    p_dr.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_dr.set_defaults(func=cmd_draft)

    p_sd = sub.add_parser("send", help="Invia testo e/o uno o più file via Telegram Web (rispetta send_policy.json).")
    p_sd.add_argument("--chat", type=str, default=None, help="Nome, @username o parte del titolo chat.")
    p_sd.add_argument("--chat-id", type=str, default=None, help="peerId esatto.")
    p_sd.add_argument("--text", type=str, default=None, help="Testo o didascalia del messaggio.")
    p_sd.add_argument("--text-file", type=str, default=None, help="Percorso file UTF-8 contenente il testo.")
    p_sd.add_argument("--file", action="append", default=None, help="Percorso file da inviare come documento (ripetibile).")
    p_sd.add_argument("--files", nargs="+", default=None, help="Elenco percorsi file da inviare.")
    p_sd.add_argument("--as-photo", action="store_true", help="Invia immagini compresse come media invece che come documento.")
    p_sd.add_argument("--confirm-send", action="store_true", help="Conferma esplicita dell'utente per invio reale.")
    p_sd.add_argument("--no-record-prompt", action="store_true", help="Non registrare il promemoria invio diretto.")
    p_sd.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_sd.set_defaults(func=cmd_send)

    p_dp = sub.add_parser("dispatch", help="Comando unico 1-call: rispetta send_policy.json e invia testo/allegati multipli o prepara bozza.")
    p_dp.add_argument("--chat", type=str, default=None, help="Nome, @username o parte del titolo chat.")
    p_dp.add_argument("--chat-id", type=str, default=None, help="peerId esatto.")
    p_dp.add_argument("--text", type=str, default=None, help="Testo o didascalia.")
    p_dp.add_argument("--text-file", type=str, default=None, help="Percorso file UTF-8 contenente il testo.")
    p_dp.add_argument("--file", action="append", default=None, help="Percorso file da allegare (ripetibile).")
    p_dp.add_argument("--files", nargs="+", default=None, help="Elenco percorsi file da allegare.")
    p_dp.add_argument("--as-photo", action="store_true", help="Invia immagini compresse come media invece che come documento.")
    p_dp.add_argument("--confirm-send", action="store_true", help="Conferma esplicita dell'utente per invio reale.")
    p_dp.add_argument("--show", action="store_true", help="Mostra finestra se viene preparata una bozza.")
    p_dp.add_argument("--dock", action="store_true", help="Affianca con Antigravity Dock (con --show).")
    p_dp.add_argument("--no-record-prompt", action="store_true", help="Non registrare il promemoria invio diretto.")
    p_dp.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_dp.set_defaults(func=cmd_dispatch)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if sys.platform != "win32" and os.environ.get("BACKOFFICE_ALLOW_LINUX_CDP") != "1":
        print_json({
            "ok": False,
            "error": "unsupported_in_remote_linux",
            "message": "Telegram Web (ChromeBackOffice :9223) è disponibile solo sul PC locale Windows, non nella sandbox remota Linux.",
        })
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
