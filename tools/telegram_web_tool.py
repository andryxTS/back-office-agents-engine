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


def ensure_chrome_hidden(port: int) -> Optional[Dict[str, Any]]:
    if is_cdp_running(port):
        return None
    rc, res = run_chrome_tool(["start", "--hidden", "--port", str(port), "--url", TELEGRAM_URL], timeout=25)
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
    node_exe = shutil.which("node") or "node"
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


def format_transcript_markdown(messages: List[Dict[str, Any]], single_day: bool) -> List[str]:
    blocks: List[str] = []
    current_date: Optional[str] = None
    for raw_m in messages:
        m = sanitize_surrogates(raw_m)
        date_local = (m.get("dateLocal") or "").strip()
        if not single_day and date_local and date_local != current_date:
            blocks.append(f"### {date_local}")
            current_date = date_local

        time_local = (m.get("timeLocal") or "").strip()
        if not single_day and not date_local:
            ts_label = f"{m.get('dateLocal', '')} {time_local}".strip()
        else:
            ts_label = time_local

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

    since_sec, until_sec, range_label = parse_date_bounds(
        today=args.today,
        days=args.days,
        since=args.since,
        until=args.until,
        default_days=1,
    )
    export_audio_dir = os.path.abspath(args.export_audio) if args.export_audio else None

    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port)
    cancel_chrome_idle_stop(port)
    try:
        cdp_cfg: Dict[str, Any] = {
            "action": "transcript",
            "port": port,
            "chat": args.chat,
            "chatId": args.chat_id,
            "sinceSec": since_sec,
            "untilSec": until_sec,
            "limit": args.limit,
            "maxPages": args.max_pages,
        }
        if export_audio_dir:
            cdp_cfg["exportAudioDir"] = export_audio_dir
            cdp_cfg["audioLimit"] = args.audio_limit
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

    messages = res.get("messages") or []
    exported_audio = res.get("exportedAudio") or []
    distinct_dates = {m.get("dateLocal") for m in messages if m.get("dateLocal")}
    single_day = len(distinct_dates) <= 1

    if args.format == "json":
        json_payload: Dict[str, Any] = {
            "ok": True,
            "chat": res.get("chat"),
            "range": range_label,
            "messages_count": len(messages),
            "otherMatchedChats": res.get("otherMatchedChats", []),
            "timings_ms": res.get("timings_ms"),
            "messages": messages,
        }
        if export_audio_dir or exported_audio:
            json_payload["exported_audio"] = exported_audio
        output_text = json.dumps(sanitize_surrogates(json_payload), ensure_ascii=False, indent=2)
    elif args.format == "markdown":
        chat_info = res.get("chat") or {}
        header_text = "\n".join(
            [
                f"# Transcript Telegram: {chat_info.get('title', args.chat or args.chat_id)}",
                f"- Intervallo: {range_label}",
                f"- Messaggi: {len(messages)}",
            ]
        )
        blocks = format_transcript_markdown(messages, single_day=single_day)
        output_text = f"{header_text}\n\n" + "\n\n".join(blocks) if blocks else header_text
    else:
        lines = format_transcript_lines(messages, single_day=single_day)
        output_text = "\n".join(lines)

    output_text = sanitize_surrogates(output_text)

    if args.out:
        out_abs = os.path.abspath(args.out)
        os.makedirs(os.path.dirname(out_abs), exist_ok=True)
        with open(out_abs, "w", encoding="utf-8") as fh:
            fh.write(output_text)
        out_summary: Dict[str, Any] = {
            "ok": True,
            "chat": res.get("chat"),
            "range": range_label,
            "messages_count": len(messages),
            "total_in_range": res.get("totalInRange", len(messages)),
            "otherMatchedChats": res.get("otherMatchedChats", []),
            "out_path": out_abs,
            "bytes": len(output_text.encode("utf-8")),
            "timings_ms": res.get("timings_ms"),
        }
        if export_audio_dir or exported_audio:
            out_summary["exported_audio"] = exported_audio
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
    was_running = is_cdp_running(port)
    ensure_chrome_hidden(port)
    cancel_chrome_idle_stop(port)
    try:
        rc, res = run_node_cdp(
            {
                "action": "search",
                "port": port,
                "query": args.query,
                "chat": args.chat,
                "chatId": args.chat_id,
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
    p_tr.add_argument("--since", type=str, default=None, help="Data iniziale YYYY-MM-DD.")
    p_tr.add_argument("--until", type=str, default=None, help="Data finale YYYY-MM-DD.")
    p_tr.add_argument("--limit", type=int, default=500, help="Numero massimo di messaggi (0 = nessun limite).")
    p_tr.add_argument("--max-pages", type=int, default=40, help="Massimo blocchi getHistory (100 msg/pagina).")
    p_tr.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    p_tr.add_argument("--out", type=str, default=None, help="Salva il transcript su file UTF-8.")
    p_tr.add_argument(
        "--export-audio",
        type=str,
        default=None,
        help="Cartella in cui esportare i vocali/audio (.ogg) del range per trascrizione via read_file.",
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

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
