#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/live_bridge.py
----------------------------
Ponte deterministico in tempo reale tra il Centro Notifiche / Sidecar e la
sessione terminale interattiva `agy -i`:
1. Aggancia la conversazione CLI in `~/.gemini/antigravity-cli/brain/<id>` e
   legge i passaggi e le risposte da `transcript.jsonl`.
2. Interroga in sola lettura `data/preventivi.sqlite` per collegare preventivi,
   Pro-Forma PDF, Word e bozze `.eml` appena generati.
3. Invia comandi di follow-up alla console aperta via `WriteConsoleInputW`
   dentro un helper isolato (con fallback su clipboard Windows) e mette in
   primo piano la finestra terminale su richiesta.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import datetime as dt
import email
import email.header
import email.policy
import html as html_lib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional
import urllib.parse


def get_cli_brain_dir(override: Optional[Path] = None) -> Path:
    if override is not None:
        return Path(override)
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def get_app_brain_dir(override: Optional[Path] = None) -> Path:
    if override is not None:
        return Path(override)
    return Path.home() / ".gemini" / "antigravity" / "brain"


def list_cli_brain_ids(cli_brain_dir: Optional[Path] = None) -> List[str]:
    brain_dir = get_cli_brain_dir(cli_brain_dir)
    if not brain_dir.is_dir():
        return []
    return sorted(p.name for p in brain_dir.iterdir() if p.is_dir())


def is_pid_running(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_int)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            return bool(ok and exit_code.value == STILL_ACTIVE)
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_int, 0)
        return True
    except OSError:
        return False


def _strip_outer_quotes(val: Any) -> str:
    txt = str(val or "").strip()
    if len(txt) >= 2 and ((txt[0] == '"' and txt[-1] == '"') or (txt[0] == "'" and txt[-1] == "'")):
        txt = txt[1:-1].strip()
    return txt


def _read_first_user_prompt(transcript_path: Path) -> str:
    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(5):
                line = fh.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if obj.get("type") == "USER_INPUT" or obj.get("step_index") == 0:
                    return str(obj.get("content") or "")
    except Exception:
        return ""
    return ""


def _find_in_single_brain_dir(ev: Dict[str, Any], brain_dir: Path) -> Optional[str]:
    if not brain_dir.is_dir():
        return None

    payload = ev.get("payload") or {}
    stored_cid = str(payload.get("ai_conv_id") or "").strip()
    if stored_cid:
        candidate_log = brain_dir / stored_cid / ".system_generated" / "logs" / "transcript.jsonl"
        if candidate_log.is_file():
            return stored_cid

    candidates: List[tuple[float, str, Path]] = []
    for entry in brain_dir.iterdir():
        if not entry.is_dir():
            continue
        t_path = entry / ".system_generated" / "logs" / "transcript.jsonl"
        if not t_path.is_file():
            continue
        try:
            mtime = t_path.stat().st_mtime
        except OSError:
            continue
        candidates.append((mtime, entry.name, t_path))

    candidates.sort(key=lambda item: item[0], reverse=True)
    candidates = candidates[:20]
    if not candidates:
        return None

    ev_id = int(ev.get("id") or 0)
    sig = payload.get("signal") or {}
    sender = str(ev.get("sender") or sig.get("sender") or "").strip().lower()
    subject = str(sig.get("subject") or ev.get("title") or "").strip().lower()
    src_name = Path(str(sig.get("source_path") or "")).name.strip().lower() if sig.get("source_path") else ""
    known_convs = set(str(c) for c in (payload.get("ai_known_convs") or []))
    opened_at = float(payload.get("ai_opened_at") or 0.0)
    now_ts = time.time()
    ev_created_ts = 0.0
    if ev.get("created_at"):
        try:
            ev_created_ts = dt.datetime.fromisoformat(str(ev["created_at"])).timestamp()
        except Exception:
            ev_created_ts = 0.0

    marker = f"[Richiesta #{ev_id}]".lower() if ev_id > 0 else ""

    parsed_prompts: List[tuple[float, str, str]] = []
    for mtime, cid, t_path in candidates:
        first_txt = _read_first_user_prompt(t_path)
        parsed_prompts.append((mtime, cid, first_txt.lower()))

    if marker:
        for _mtime, cid, low in parsed_prompts:
            if marker in low:
                return cid

    if opened_at > 0:
        for mtime, cid, low in parsed_prompts:
            if cid in known_convs:
                continue
            if mtime >= opened_at - 5.0:
                if (sender and sender in low) or (subject and subject in low) or (src_name and src_name in low):
                    return cid

    for mtime, cid, low in parsed_prompts:
        if mtime < now_ts - 86400.0:
            continue
        if ev_created_ts > 0 and mtime < ev_created_ts - 5.0:
            continue
        if sender and sender in low:
            if (subject and subject in low) or (src_name and src_name in low):
                return cid

    return None


def find_conversation_for_event(
    ev: Dict[str, Any],
    cli_brain_dir: Optional[Path] = None,
    app_brain_dir: Optional[Path] = None,
) -> Optional[str]:
    payload = ev.get("payload") or {}
    ai_backend = str(payload.get("ai_backend") or "").strip().lower()
    stored_cid = str(payload.get("ai_conv_id") or "").strip()
    w_status = str(ev.get("wakeup_status") or "").strip().lower()
    if w_status in ("", "none", "ready_for_user", "skipped", "deferred_quiet_hours", "rate_limited"):
        return None
    app_dir = get_app_brain_dir(app_brain_dir)
    cli_dir = get_cli_brain_dir(cli_brain_dir)

    if stored_cid:
        search_order = [app_dir, cli_dir] if (ai_backend in ("agentapi", "conversation_service") or app_brain_dir is not None) else [app_dir, cli_dir]
        for bdir in search_order:
            if (bdir / stored_cid / ".system_generated" / "logs" / "transcript.jsonl").is_file():
                return stored_cid

    if ai_backend in ("agentapi", "conversation_service"):
        found = _find_in_single_brain_dir(ev, app_dir)
        if found:
            return found
        return _find_in_single_brain_dir(ev, cli_dir)

    found = _find_in_single_brain_dir(ev, cli_dir)
    if found:
        return found
    if app_brain_dir is not None:
        return _find_in_single_brain_dir(ev, app_dir)
    return None


def _clean_user_prompt(raw: str) -> str:
    txt = str(raw or "").strip()
    m = re.search(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", txt, flags=re.IGNORECASE)
    if m:
        txt = m.group(1)
    else:
        txt = re.sub(r"^\s*<USER_REQUEST>\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*</USER_REQUEST>\s*$", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<ADDITIONAL_METADATA>[\s\S]*$", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"^\[Richiesta #\d+\]\s*", "", txt.strip())
    return txt.strip()


def _is_system_prompt_turn(clean_text: str) -> bool:
    txt = str(clean_text or "").strip()
    low = txt.lower()
    if low.startswith("leggi skills/") or low.startswith("analizza l'evento watcher:"):
        return True
    if "source_path=" in low and "account=" in low:
        return True
    if any(
        marker in low
        for marker in (
            "[incarico programmato]",
            "[briefing appuntamento]",
            "[follow-up]",
            "complete-task --event-id",
        )
    ):
        return True
    return False


def _format_tool_label(tc: Dict[str, Any]) -> str:
    name = str(tc.get("name") or "tool")
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    summary = _strip_outer_quotes(args.get("toolSummary") or "")
    target_path = _strip_outer_quotes(args.get("Path") or "")
    cmd_line = _strip_outer_quotes(args.get("CommandLine") or "")
    blob = " ".join([name, summary, target_path, cmd_line]).lower()

    if any(k in blob for k in ("3016", "sidecar", "list-docs", "/health", "antigravitywordserver")):
        return "Verifica servizi documenti"
    if "preventivi_engine" in blob or "pro-forma" in blob or "proforma" in blob:
        return "Calcolo preventivo e Pro-Forma PDF"
    if any(k in blob for k in ("catalogo", "listino", "rubrica", "modelli_testi", "profilo_azienda")):
        return "Consultazione listino e dati cliente"
    if any(k in blob for k in ("email_tool", "gmail_tool", ".eml", "bozz", "draft")):
        return "Preparazione bozza email"
    if "todo" in blob or "promemoria" in blob:
        return "Aggiornamento promemoria"
    if name == "read_file" or ".pdf" in blob or ".docx" in blob or "skill" in blob:
        return "Lettura richiesta e linee guida"
    if name in ("write_file", "edit_file"):
        return "Preparazione documento"
    _TECH_RE = re.compile(
        r"\b(sidecar|3016|3055|sqlite|curl|json|python|imap|smtp|http|https|api|cli|server|script|watcher|db|endpoint|skill|pre-flight|preflight|powershell|bash|cmd)\b|tools/|\.(py|json|sqlite|jsonl|bat|ps1)\b",
        flags=re.IGNORECASE,
    )
    if summary and not _TECH_RE.search(summary):
        return summary
    return "Elaborazione richiesta in corso"


def parse_transcript_live(transcript_path: Path) -> Dict[str, Any]:
    steps: List[Dict[str, str]] = []
    turns: List[Dict[str, Any]] = []
    last_significant: Optional[Dict[str, Any]] = None
    last_significant_idx = -1
    parsed_records: List[Dict[str, Any]] = []
    saw_human_followup = False
    pending_subagents = 0

    try:
        raw_lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        raw_lines = []

    for line in raw_lines:
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        idx = len(parsed_records)
        parsed_records.append(obj)
        rec_type = str(obj.get("type") or "")
        created_at = str(obj.get("created_at") or "")

        if rec_type in ("SYSTEM_MESSAGE", "SUBAGENT_MESSAGE", "AGENT_MESSAGE"):
            raw_sys = str(obj.get("content") or "")
            if pending_subagents > 0 and ("[Message]" in raw_sys or "sender=" in raw_sys or rec_type != "SYSTEM_MESSAGE"):
                pending_subagents = max(0, pending_subagents - 1)
        elif rec_type == "USER_INPUT":
            raw_user = str(obj.get("content") or "")
            if pending_subagents > 0 and "[Message]" in raw_user and "sender=" in raw_user:
                pending_subagents = max(0, pending_subagents - 1)
            clean = _clean_user_prompt(raw_user)
            if clean:
                is_sys = _is_system_prompt_turn(clean)
                if not is_sys:
                    saw_human_followup = True
                turns.append({
                    "role": "user",
                    "text": clean,
                    "created_at": created_at,
                    "is_system": is_sys,
                    "is_initial_report": False,
                })
            last_significant = obj
            last_significant_idx = idx
        elif rec_type == "PLANNER_RESPONSE":
            tool_calls = obj.get("tool_calls")
            if isinstance(tool_calls, list):
                for tc in tool_calls:
                    if isinstance(tc, dict):
                        tc_name = str(tc.get("name") or "")
                        if tc_name in ("invoke_subagent", "run_workflow"):
                            pending_subagents += 1
                        steps.append(
                            {
                                "name": tc_name,
                                "label": _format_tool_label(tc),
                                "created_at": created_at,
                            }
                        )
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                turns.append({
                    "role": "assistant",
                    "text": content.strip(),
                    "created_at": created_at,
                    "is_system": False,
                    "is_initial_report": not saw_human_followup,
                })
            last_significant = obj
            last_significant_idx = idx

    assistant_turns = [t for t in turns if t["role"] == "assistant"]
    last_reply = assistant_turns[-1]["text"] if assistant_turns else ""
    is_interim_reply = _is_interim_delegation_reply(last_reply)

    try:
        file_mtime = float(transcript_path.stat().st_mtime)
    except OSError:
        file_mtime = 0.0

    interim_still_fresh = is_interim_reply and (file_mtime == 0.0 or (time.time() - file_mtime) < 120.0)

    if not parsed_records:
        phase = "starting"
        phase_label = "Avvio assistente..."
        current_activity = "Inizializzazione assistente..."
    elif (
        last_significant is not None
        and last_significant.get("type") == "PLANNER_RESPONSE"
        and isinstance(last_significant.get("content"), str)
        and bool(last_significant.get("content", "").strip())
        and last_significant.get("status") == "DONE"
        and not last_significant.get("tool_calls")
        and last_significant_idx == len(parsed_records) - 1
        and pending_subagents == 0
        and not interim_still_fresh
    ):
        phase = "waiting_user"
        phase_label = "Proposta pronta per la revisione"
        current_activity = ""
    else:
        phase = "working"
        phase_label = "Elaborazione in corso..." if (pending_subagents > 0 or interim_still_fresh) else "Sto preparando la proposta..."
        current_activity = "Preparazione del riepilogo..." if (pending_subagents > 0 or interim_still_fresh) else (steps[-1]["label"] if steps else "Analisi della richiesta...")

    updated_at = str(parsed_records[-1].get("created_at") or "") if parsed_records else ""
    if not updated_at and file_mtime > 0:
        updated_at = dt.datetime.fromtimestamp(file_mtime).isoformat(timespec="seconds")

    pending_tool_call = bool(
        last_significant is not None
        and last_significant.get("type") == "PLANNER_RESPONSE"
        and bool(last_significant.get("tool_calls"))
        and last_significant_idx == len(parsed_records) - 1
    )

    return {
        "phase": phase,
        "phase_label": phase_label,
        "current_activity": current_activity,
        "steps": steps[-10:],
        "turns": turns[-12:],
        "last_reply": last_reply,
        "updated_at": updated_at,
        "pending_tool_call": pending_tool_call,
        "file_mtime": file_mtime,
    }


_INTERIM_DELEGATION_RE = re.compile(
    r"(?:"
    r"ho\s+delegato|"
    r"i\s+have\s+delegated|"
    r"attendo\s+il\s+(?:suo\s+)?report|"
    r"attendo\s+il\s+completamento|"
    r"in\s+attesa\s+del(?:lo|l'|la)?\s+subagent|"
    r"pres[ao]\s+in\s+carico.{0,80}(?:attendo|in\s+attesa)|"
    r"invoke_subagent"
    r")",
    re.IGNORECASE | re.DOTALL,
)

_FINAL_REPORT_MARKERS_RE = re.compile(
    r"(?:^|\n)\s*#{2,3}\s+|"
    r"\b(?:è\s+stata\s+elaborata|bozza\s+sicura|riepilogo\s+elaborazione|classificazione\s+e\s+skill)\b",
    re.IGNORECASE,
)


def _is_interim_delegation_reply(text: str) -> bool:
    """Riconosce risposte brevi intermedie di delega/presa in carico che non rappresentano un esito finale."""
    clean = str(text or "").strip()
    if not clean:
        return False
    if len(clean) > 500 or _FINAL_REPORT_MARKERS_RE.search(clean):
        return False
    return bool(_INTERIM_DELEGATION_RE.search(clean))


def _decode_eml_header(val: Optional[str]) -> str:
    if not val:
        return ""
    try:
        chunks = email.header.decode_header(str(val))
        out = []
        for part, enc in chunks:
            if isinstance(part, bytes):
                out.append(part.decode(enc or "utf-8", errors="replace"))
            else:
                out.append(str(part))
        return "".join(out).strip()
    except Exception:
        return str(val).strip()


def parse_eml_draft(eml_path: Optional[str]) -> Optional[Dict[str, Any]]:
    """Estrae destinatario, oggetto, testo pulito e nomi allegati da una bozza .eml."""
    if not eml_path:
        return None
    p = Path(str(eml_path))
    if not p.is_file():
        return None
    try:
        msg = email.message_from_bytes(p.read_bytes(), policy=email.policy.default)
    except Exception:
        return None

    to_addr = _decode_eml_header(msg.get("To"))
    subject = _decode_eml_header(msg.get("Subject"))
    plain_parts: List[str] = []
    html_parts: List[str] = []
    attachments: List[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "").lower()
            ctype = str(part.get_content_type() or "").lower()
            fname = part.get_filename()
            if disp == "attachment" or fname:
                attachments.append(_decode_eml_header(fname) if fname else "allegato")
                continue
            if ctype == "text/plain":
                try:
                    plain_parts.append(str(part.get_content()))
                except Exception:
                    raw_b = part.get_payload(decode=True) or b""
                    plain_parts.append(raw_b.decode("utf-8", errors="replace"))
            elif ctype == "text/html":
                try:
                    html_parts.append(str(part.get_content()))
                except Exception:
                    raw_b = part.get_payload(decode=True) or b""
                    html_parts.append(raw_b.decode("utf-8", errors="replace"))
    else:
        ctype = str(msg.get_content_type() or "").lower()
        try:
            content = str(msg.get_content())
        except Exception:
            content = (msg.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
        if ctype == "text/html":
            html_parts.append(content)
        else:
            plain_parts.append(content)

    if plain_parts:
        body_text = "\n\n".join(plain_parts).strip()
    elif html_parts:
        stripped = re.sub(r"<br\s*/?>", "\n", "\n".join(html_parts), flags=re.IGNORECASE)
        stripped = re.sub(r"</p>", "\n\n", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"<[^>]+>", " ", stripped)
        body_text = re.sub(r"[ \t]+", " ", html_lib.unescape(stripped)).strip()
    else:
        body_text = ""

    return {
        "to": to_addr,
        "subject": subject,
        "body": body_text,
        "attachments": attachments,
    }


def lookup_linked_quote(ev: Dict[str, Any], preventivi_db: Path) -> Optional[Dict[str, Any]]:
    if not preventivi_db.is_file():
        return None
    payload = ev.get("payload") or {}
    sig = payload.get("signal") or {}
    message_id = str(ev.get("message_id") or sig.get("message_id") or "").strip()
    sender = str(ev.get("sender") or sig.get("sender") or "").strip()
    subject = str(sig.get("subject") or ev.get("title") or "").strip()

    try:
        con = sqlite3.connect(f"file:{preventivi_db}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        try:
            con = sqlite3.connect(str(preventivi_db), timeout=2.0)
        except sqlite3.Error:
            return None

    try:
        con.row_factory = sqlite3.Row
        row = None
        if message_id:
            row = con.execute(
                "SELECT * FROM preventivi WHERE email_message_id = ? ORDER BY id DESC LIMIT 1",
                (message_id,),
            ).fetchone()
        if row is None and sender and subject:
            row = con.execute(
                "SELECT * FROM preventivi WHERE LOWER(cliente_email) = LOWER(?) AND LOWER(oggetto_richiesta) = LOWER(?) ORDER BY id DESC LIMIT 1",
                (sender, subject),
            ).fetchone()
        if row is None and sender:
            row = con.execute(
                "SELECT * FROM preventivi WHERE LOWER(cliente_email) = LOWER(?) ORDER BY id DESC LIMIT 1",
                (sender,),
            ).fetchone()
        if row is None:
            return None

        try:
            triggers = json.loads(row["triggers_json"] or "[]")
            if not isinstance(triggers, list):
                triggers = []
        except Exception:
            triggers = []

        return {
            "id": row["id"],
            "numero": row["numero"],
            "stato": row["stato"],
            "cliente_nome": row["cliente_nome"],
            "totale": float(row["totale"] or 0.0),
            "imponibile": float(row["imponibile"] or 0.0),
            "iva_totale": float(row["iva_totale"] or 0.0),
            "pdf_path": row["pdf_path"],
            "pdf_name": Path(str(row["pdf_path"])).name if row["pdf_path"] else "",
            "docx_path": row["docx_path"],
            "eml_draft_path": row["eml_draft_path"],
            "draft_email": parse_eml_draft(row["eml_draft_path"]),
            "triggers": triggers,
            "updated_at": row["updated_at"],
            "db_path": str(preventivi_db),
        }
    except sqlite3.Error:
        return None
    finally:
        con.close()


def _build_archive_file_url(file_path: Optional[str], archive_base_url: str) -> Optional[str]:
    if not file_path:
        return None
    p = Path(str(file_path))
    if not p.is_file():
        return None
    norm = str(p.resolve()).replace("\\", "/")
    base = archive_base_url.rstrip("/")
    return f"{base}/?file={urllib.parse.quote(norm, safe='/:')}"


def extract_clean_draft_fallback(reply_text: str) -> Optional[str]:
    """Estrae eventuale testo email pulito da una risposta AI senza specchietti, trigger o link tecnici."""
    txt = str(reply_text or "").strip()
    if not txt:
        return None
    # Rimuove link sidecar/locali e righe di servizio
    txt = re.sub(r"👉\s*\*\*\[[^\]]+\]\([^)]+\)\*\*", "", txt)
    txt = re.sub(r"\[[^\]]+\]\(http://127\.0\.0\.1:\d+[^)]*\)", "", txt)

    # Se contiene una sezione esplicita di anteprima bozza email, estrae solo quella parte
    m = re.search(
        r"###\s*(?:\d+\.\s*)?Anteprima\s+Bozza\s+Email[^\n]*\n([\s\S]*?)(?:\n###\s|\n---|\Z)",
        txt,
        flags=re.IGNORECASE,
    )
    if m:
        section = m.group(1).strip()
        # Rimuove eventuali prefissi markdown bullet/oggetto ridondanti
        lines = []
        for ln in section.splitlines():
            clean_ln = re.sub(r"^\s*[-*]\s*\*\*(?:Tono|Destinatario|Oggetto)\*\*:\s*", "", ln).strip()
            if clean_ln:
                lines.append(clean_ln)
        joined = "\n".join(lines).strip()
        if joined:
            return joined

    # Altrimenti scarta specchietti e blocchi trigger tecnici
    if re.search(r"###\s*1\.\s*Specchietto|Trigger\s+attivi|TRIG-PREV-", txt, flags=re.IGNORECASE):
        return None
    return txt.strip() or None


def _sanitize_human_text(text: str) -> str:
    txt = str(text or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"👉\s*\*\*\[[^\]]+\]\([^)]+\)\*\*", "", txt)
    txt = re.sub(r"\[([^\]]+)\]\(http://127\.0\.0\.1:\d+[^)]*\)", r"\1", txt)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"\bTRIG-[A-Z0-9-]+\b[:\s-]*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s{2,}", " ", txt)
    return txt.strip()


def build_human_alerts(quote: Optional[Dict[str, Any]], ev: Dict[str, Any]) -> List[Dict[str, str]]:
    """Motore euristico deterministico (0 token): estrae solo reali anomalie o blocchi utili all'operatore."""
    alerts: List[Dict[str, str]] = []
    seen = set()

    def _add(severity: str, title: str, message: str) -> None:
        clean_msg = _sanitize_human_text(message)
        clean_title = _sanitize_human_text(title)
        if not clean_msg:
            return
        key = (severity, clean_title, clean_msg)
        if key in seen:
            return
        seen.add(key)
        alerts.append({"severity": severity, "title": clean_title, "message": clean_msg})

    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    ai_err = str(payload.get("ai_error") or "").strip()
    if ai_err:
        _add("error", "Errore di elaborazione", ai_err)
    elif str(ev.get("wakeup_status") or "").strip().lower() == "failed":
        _add(
            "error",
            "Elaborazione non completata",
            "Non è stato possibile preparare automaticamente la bozza. Riprova oppure scrivi una richiesta qui sotto.",
        )

    if isinstance(quote, dict):
        triggers = quote.get("triggers") or []
        if isinstance(triggers, list):
            for trig in triggers:
                if not isinstance(trig, dict):
                    continue
                sev_raw = str(trig.get("severity") or "").strip().upper()
                if sev_raw not in ("CRITICO", "BLOCCANTE", "ERRORE", "ERROR", "ATTENZIONE", "WARNING"):
                    continue
                trig_id = str(trig.get("id") or "").strip().upper()
                raw_title = str(trig.get("title") or "").strip()
                raw_detail = str(trig.get("detail") or "").strip()
                blob = f"{trig_id} {raw_title} {raw_detail}".lower()

                sev = "error" if sev_raw in ("CRITICO", "BLOCCANTE", "ERRORE", "ERROR") else "warning"
                if "TRIG-PREV-02" in trig_id or any(k in blob for k in ("insolut", "moros", "blocco", "pagament")):
                    _add(
                        "error",
                        "Attenzione situazione cliente",
                        raw_detail or "Risultano insoluti o verifiche amministrative in sospeso per questo cliente.",
                    )
                elif "TRIG-PREV-01" in trig_id or "scad" in blob:
                    _add(
                        sev,
                        "Validità preventivo",
                        raw_detail or "Verifica la data di scadenza del preventivo prima di inviarlo.",
                    )
                elif "TRIG-PREV-03" in trig_id or any(k in blob for k in ("margine", "sconto")):
                    _add(
                        "warning",
                        "Verifica margine o sconto",
                        raw_detail or "Controlla lo sconto applicato prima dell'invio al cliente.",
                    )
                else:
                    _add(sev, raw_title or "Controllo richiesto", raw_detail or raw_title)

        if not quote.get("draft_email"):
            _add(
                "warning",
                "Bozza email incompleta",
                "Il file bozza dell'email non è ancora disponibile: puoi chiederne la rigenerazione qui sotto.",
            )
        pdf_path = quote.get("pdf_path")
        if pdf_path and not Path(str(pdf_path)).is_file():
            _add(
                "warning",
                "Allegato PDF non trovato",
                "Il preventivo PDF collegato non risulta sul disco: chiedi all'assistente di rigenerarlo.",
            )

    return alerts


_SCAD_SEVERITY_MAP = {
    "CRITICO": "critical",
    "CRITICAL": "critical",
    "BLOCCANTE": "critical",
    "ALTO": "high",
    "HIGH": "high",
    "MEDIO": "medium",
    "MEDIUM": "medium",
    "INFO": "info",
    "BASSO": "info",
    "LOW": "info",
}

_SCAD_SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "info": 3}

_SCAD_DRAFT_TYPE_LABELS = {
    "email_residuo_acconto": "Sollecito saldo residuo",
    "pec_diffida_blocco": "PEC diffida e blocco ordini",
    "pec_contestazione_fornitore": "PEC contestazione fattura",
}

_SCAD_DEFAULT_TITLES = {
    "TRIG-REC-01": "Falso insoluto intercettato — Sollecito bloccato",
    "TRIG-REC-02": "Ordine consegnato non ancora fatturato",
    "TRIG-REC-03": "Acconto ricevuto — Saldo residuo aperto",
    "TRIG-REC-04": "Bonifico cumulativo su più fatture",
    "TRIG-REC-05": "Promessa di pagamento in attesa di accredito",
    "TRIG-REC-06": "Nuovo ordine da cliente con insoluto — Blocco evasione",
    "TRIG-REC-07": "Fattura fornitore anomala — Esclusa da distinta SEPA",
}


def _map_scad_severity(raw: Any) -> str:
    return _SCAD_SEVERITY_MAP.get(str(raw or "").strip().upper(), "info")


def _clean_scad_text(text: Any) -> str:
    txt = str(text or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"\[?\bTRIG-[A-Z0-9-]+\b\]?\s*[:—–-]*\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(
        r"\(es\.\s*tramite\s+comando\s+apply-match\s+o\s+modifica\s+diretta\s+in\s*:3016\)",
        "(aggiornabile direttamente dal Registro Excel)",
        txt,
        flags=re.IGNORECASE,
    )
    txt = re.sub(r"\bin\s+Split-View\s*:3016\b", "nel confronto Banca vs Registro", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\bSplit-View\s*:3016\b", "confronto Banca vs Registro", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s*:3016\b", "", txt)
    txt = re.sub(r"\bpain\.001(?:\.\d+\.\d+)?\b", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\b(?:locale_excel|apply-match)\b", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", r"\3/\2/\1", txt)
    txt = re.sub(r"\bnon_pagata\b", "non pagata", txt, flags=re.IGNORECASE)
    txt = txt.replace("`", "")
    txt = re.sub(r"\*\*([^*]+)\*\*", r"\1", txt)
    txt = re.sub(r"\s+([.,;:])", r"\1", txt)
    txt = re.sub(r"\s{2,}", " ", txt)
    return txt.strip(" -—–")


def _parse_it_amount(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).replace("€", "").replace("*", "").strip()
    if not s:
        return None
    m = re.search(r"-?\d[\d.]*,\d{2}|-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    num = m.group(0)
    if "," in num:
        num = num.replace(".", "").replace(",", ".")
    try:
        return float(num)
    except ValueError:
        return None


def _normalize_scad_anomaly(item: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "trigger_id": str(item.get("trigger_id") or "").strip().upper(),
        "severity": _map_scad_severity(item.get("severity")),
        "counterparty": str(item.get("counterparty") or "").strip(),
        "title": _clean_scad_text(item.get("title")),
        "detail": _clean_scad_text(item.get("detail") or item.get("summary")),
        "amount": _parse_it_amount(item.get("amount")),
        "reference": str(item.get("reference") or item.get("doc_ref") or "").strip().strip("`"),
        "recommended_action": _clean_scad_text(item.get("recommended_action") or item.get("action_required")),
    }
    if isinstance(item.get("source_links"), list) and item["source_links"]:
        out["source_links"] = item["source_links"]
    if isinstance(item.get("draft"), dict) and item["draft"]:
        out["draft"] = item["draft"]
    if isinstance(item.get("preset_actions"), list) and item["preset_actions"]:
        out["preset_actions"] = item["preset_actions"]
    return out


def _make_3016_file_url(
    file_path: Optional[str],
    archive_base_url: str = "http://127.0.0.1:3016/",
    sheet: Optional[str] = None,
    find: Optional[str] = None,
    view: Optional[str] = None,
    must_exist: bool = True,
) -> Optional[str]:
    if not file_path:
        return None
    p = Path(str(file_path))
    if must_exist and not p.is_file():
        return None
    norm = str(p.resolve() if p.exists() else p).replace("\\", "/")
    base = archive_base_url.rstrip("/")
    url = f"{base}/?file={urllib.parse.quote(norm, safe='/:')}"
    if view:
        url += f"&view={urllib.parse.quote(str(view), safe='')}"
    if sheet:
        url += f"&sheet={urllib.parse.quote(str(sheet), safe='')}"
    if find:
        url += f"&find={urllib.parse.quote(str(find), safe='')}"
    return url


def _make_3016_split_url(
    left_path: Optional[str],
    right_path: Optional[str],
    archive_base_url: str = "http://127.0.0.1:3016/",
    right_sheet: Optional[str] = None,
    find: Optional[str] = None,
) -> Optional[str]:
    if not left_path or not right_path:
        return None
    lp = Path(str(left_path))
    rp = Path(str(right_path))
    if not (lp.is_file() and rp.is_file()):
        return None
    l_norm = str(lp.resolve()).replace("\\", "/")
    r_norm = str(rp.resolve()).replace("\\", "/")
    base = archive_base_url.rstrip("/")
    url = f"{base}/?left={urllib.parse.quote(l_norm, safe='/:')}&right={urllib.parse.quote(r_norm, safe='/:')}"
    if right_sheet:
        url += f"&rightSheet={urllib.parse.quote(str(right_sheet), safe='')}"
    if find:
        url += f"&find={urllib.parse.quote(str(find), safe='')}"
    return url


def _extract_query_param(url: Optional[str], param: str) -> str:
    if not url:
        return ""
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(str(url)).query)
        vals = qs.get(param) or []
        return urllib.parse.unquote(vals[0]) if vals else ""
    except Exception:
        return ""


def _norm_match_token(txt: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(txt or "").lower())


def _infer_scad_trigger_id(anom: Dict[str, Any]) -> str:
    tid = str(anom.get("trigger_id") or "").strip().upper()
    if tid:
        return tid
    blob = f"{anom.get('title', '')} {anom.get('detail', '')} {anom.get('reference', '')}".lower()
    if "falso insoluto" in blob or "sollecito bloccato" in blob:
        return "TRIG-REC-01"
    if "mai fatturato" in blob or "non ancora fatturato" in blob or "fatturazione dimenticata" in blob:
        return "TRIG-REC-02"
    if "acconto" in blob or "saldo residuo" in blob or "pagamento parziale" in blob:
        return "TRIG-REC-03"
    if "cumulativo" in blob or "+" in str(anom.get("reference") or ""):
        return "TRIG-REC-04"
    if "promessa di pagamento" in blob or "sollecito sospeso" in blob:
        return "TRIG-REC-05"
    if "moroso" in blob or "blocco evasione" in blob or "nuovo ordine da cliente" in blob:
        return "TRIG-REC-06"
    if "fattura fornitore anomala" in blob or "esclusa da distinta" in blob or "nota di credito" in blob:
        return "TRIG-REC-07"
    return ""


def _find_comm_eml(comm_folder: Optional[Path], preferred_name: str, counterparty: str) -> Optional[Path]:
    if not comm_folder or not comm_folder.is_dir():
        return None
    direct = comm_folder / preferred_name
    if direct.is_file():
        return direct
    cp_tokens = [w for w in re.split(r"[^a-z0-9]+", counterparty.lower()) if len(w) >= 4]
    for eml in sorted(comm_folder.glob("*.eml")):
        low = eml.name.lower()
        if any(tok in low for tok in cp_tokens):
            return eml
    return None


def _match_draft_for_anomaly(
    anom: Dict[str, Any],
    tid: str,
    drafts: List[Dict[str, Any]],
) -> Optional[Dict[str, str]]:
    if not drafts:
        return None
    ref_raw = str(anom.get("reference") or "")
    cp_raw = str(anom.get("counterparty") or "")
    ref_tokens = [t for t in re.findall(r"[A-Z]{2,5}-\d{4}[/-]\d+", ref_raw, flags=re.IGNORECASE)]
    ref_norms = [_norm_match_token(t) for t in ref_tokens if t]
    cp_norm = _norm_match_token(cp_raw)

    type_for_tid = {
        "TRIG-REC-03": ("email_residuo_acconto", "Apri bozza email sollecito residuo"),
        "TRIG-REC-06": ("pec_diffida_blocco", "Apri bozza PEC di diffida"),
        "TRIG-REC-07": ("pec_contestazione_fornitore", "Apri bozza PEC di contestazione"),
    }
    preferred_type, preferred_label = type_for_tid.get(tid, ("", "Apri bozza email pronta"))

    matched: Optional[Dict[str, Any]] = None
    for d in drafts:
        if not isinstance(d, dict):
            continue
        blob_norm = _norm_match_token(
            f"{d.get('doc_ref', '')} {d.get('filename', '')} {d.get('label', '')} {d.get('counterparty', '')}"
        )
        d_type = str(d.get("type") or "").strip().lower()
        if preferred_type and d_type == preferred_type:
            matched = d
            break
        if ref_norms and any(rn in blob_norm for rn in ref_norms):
            matched = d
            break
        if cp_norm and len(cp_norm) >= 6 and cp_norm[:10] in blob_norm:
            matched = d
            break

    if not matched:
        return None
    url = str(matched.get("url_3016") or "").strip()
    if not url:
        return None

    d_type = str(matched.get("type") or "").strip().lower()
    if d_type == "email_residuo_acconto" or tid == "TRIG-REC-03":
        btn_label = "Apri bozza email sollecito residuo"
    elif d_type == "pec_diffida_blocco" or tid == "TRIG-REC-06":
        btn_label = "Apri bozza PEC di diffida"
    elif d_type == "pec_contestazione_fornitore" or tid == "TRIG-REC-07":
        btn_label = "Apri bozza PEC di contestazione"
    else:
        btn_label = preferred_label

    return {
        "label": btn_label,
        "filename": str(matched.get("filename") or ""),
        "path": str(matched.get("path") or ""),
        "url_3016": url,
    }


def _build_preset_actions_for_anomaly(
    anom: Dict[str, Any],
    tid: str,
    draft_obj: Optional[Dict[str, str]],
) -> List[Dict[str, str]]:
    cp = str(anom.get("counterparty") or "la controparte").strip()
    ref = str(anom.get("reference") or "").strip()
    amt = anom.get("amount")
    amt_txt = ""
    if isinstance(amt, (int, float)):
        amt_txt = f"€ {amt:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    if tid == "TRIG-REC-01":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di aggiornare il registro",
                "prompt": f"Aggiorna lo stato della fattura {ref or 'indicata'} ({cp}{f', {amt_txt}' if amt_txt else ''}) a 'Pagata' nel Registro Excel confermando il bonifico già accreditato in banca.",
            }
        ]
    if tid == "TRIG-REC-02":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di preparare la fattura",
                "prompt": f"Prepara il riepilogo operativo per emettere subito la fattura dell'ordine {ref or 'consegnato'} ({cp}{f', {amt_txt}' if amt_txt else ''}) e imposta il promemoria urgente.",
            }
        ]
    if tid == "TRIG-REC-03":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di rivedere la bozza",
                "prompt": f"Revisiona la bozza email di sollecito sul saldo residuo{f' ({amt_txt})' if amt_txt else ''} per {cp} ({ref}) e suggerisci eventuali ritocchi prima dell'invio (NON inviare).",
            }
        ]
    if tid == "TRIG-REC-04":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di riconciliare il bonifico",
                "prompt": f"Conferma la riconciliazione del bonifico cumulativo{f' di {amt_txt}' if amt_txt else ''} di {cp} sulle fatture {ref} e aggiornale a 'Pagata' nel Registro Excel.",
            }
        ]
    if tid == "TRIG-REC-05":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di impostare il promemoria",
                "prompt": f"Imposta il promemoria di verifica accredito per la fattura {ref} di {cp}{f' ({amt_txt})' if amt_txt else ''} alla scadenza della promessa di pagamento.",
            }
        ]
    if tid == "TRIG-REC-06":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di rivedere la bozza",
                "prompt": f"Revisiona la bozza PEC di diffida e blocco ordini per {cp} ({ref}) e prepara una nota operativa di blocco evasione (NON inviare).",
            }
        ]
    if tid == "TRIG-REC-07":
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di rivedere la bozza",
                "prompt": f"Revisiona la bozza PEC di contestazione per {cp} ({ref}{f', {amt_txt}' if amt_txt else ''}) con richiesta Nota di Credito e verifica l'esclusione dalla distinta SEPA (NON inviare).",
            }
        ]
    if draft_obj:
        return [
            {
                "kind": "agent",
                "label": "Chiedi all'agente di rivedere la bozza",
                "prompt": f"Revisiona la bozza pronta per {cp} ({ref}) prima dell'invio (NON inviare).",
            }
        ]
    return [
        {
            "kind": "agent",
            "label": "Chiedi all'agente di procedere",
            "prompt": f"Aiutami a gestire l'anomalia su {cp} ({ref or anom.get('title', '')}): {anom.get('recommended_action') or anom.get('title') or ''}".strip(),
        }
    ]


def enrich_scadenziario_anomalies(
    anomalies: List[Dict[str, Any]],
    *,
    drafts: Optional[List[Dict[str, Any]]] = None,
    links_3016: Optional[Dict[str, Any]] = None,
    sepa: Optional[Dict[str, Any]] = None,
    source_metadata: Optional[Dict[str, Any]] = None,
    report_md_path: Optional[Path] = None,
    raw_triggers: Optional[List[Dict[str, Any]]] = None,
    archive_base_url: str = "http://127.0.0.1:3016/",
) -> List[Dict[str, Any]]:
    """Arricchisce ogni anomalia scadenziario con `trigger_id`, `source_links`, `draft` e `preset_actions`."""
    links = links_3016 if isinstance(links_3016, dict) else {}
    sepa_obj = sepa if isinstance(sepa, dict) else {}
    src_meta = source_metadata if isinstance(source_metadata, dict) else {}
    drafts_list = drafts if isinstance(drafts, list) else []

    primary_excel = str(src_meta.get("primary_excel") or _extract_query_param(links.get("excel_grid"), "file") or "").strip()
    if not primary_excel and links.get("split_view_banca_excel"):
        primary_excel = _extract_query_param(links.get("split_view_banca_excel"), "right")
    bank_csv = str(src_meta.get("bank_csv") or _extract_query_param(links.get("split_view_banca_excel"), "left") or "").strip()
    comm_folder_str = str(src_meta.get("comm_folder") or "").strip()
    comm_folder: Optional[Path] = Path(comm_folder_str) if comm_folder_str else None
    if (comm_folder is None or not comm_folder.is_dir()) and bank_csv:
        cand = Path(bank_csv).parent / "Storico_Comunicazioni"
        if cand.is_dir():
            comm_folder = cand
    if (comm_folder is None or not comm_folder.is_dir()) and report_md_path is not None:
        cand = report_md_path.parent.parent / "Condivisi" / "Storico_Comunicazioni"
        if cand.is_dir():
            comm_folder = cand

    sepa_url = str(links.get("sepa_viewer") or sepa_obj.get("url_3016") or "").strip()
    if not sepa_url and sepa_obj.get("file"):
        sepa_url = _make_3016_file_url(str(sepa_obj["file"]), archive_base_url, view="sepa") or ""

    raw_by_tid: Dict[str, Dict[str, Any]] = {}
    raw_by_ref: Dict[str, Dict[str, Any]] = {}
    raw_by_cp: Dict[str, Dict[str, Any]] = {}
    for rt in (raw_triggers or []):
        if not isinstance(rt, dict):
            continue
        r_tid = str(rt.get("trigger_id") or "").strip().upper()
        if r_tid:
            raw_by_tid[r_tid] = rt
        r_ref = _norm_match_token(rt.get("doc_ref") or rt.get("reference") or "")
        if r_ref:
            raw_by_ref[r_ref] = rt
        r_cp = _norm_match_token(rt.get("counterparty") or "")
        if r_cp:
            raw_by_cp[r_cp] = rt

    enriched: List[Dict[str, Any]] = []
    for item in anomalies:
        anom = dict(item)
        tid = _infer_scad_trigger_id(anom)
        raw_t = (
            raw_by_tid.get(tid)
            or raw_by_ref.get(_norm_match_token(anom.get("reference") or ""))
            or raw_by_cp.get(_norm_match_token(anom.get("counterparty") or ""))
            or {}
        )
        if not tid and raw_t.get("trigger_id"):
            tid = str(raw_t["trigger_id"]).strip().upper()
        anom["trigger_id"] = tid
        details = raw_t.get("details") if isinstance(raw_t.get("details"), dict) else {}

        ref = str(anom.get("reference") or "").strip()
        cp = str(anom.get("counterparty") or "").strip()
        source_links: List[Dict[str, str]] = []
        seen_urls = set()

        def _add_link(label: str, url: Optional[str], kind: str) -> None:
            u = str(url or "").strip()
            if not u or u in seen_urls:
                return
            seen_urls.add(u)
            source_links.append({"label": label, "url": u, "kind": kind})

        if tid == "TRIG-REC-01":
            find_ref = ref or "FT-2026/108"
            _add_link("Confronta Banca e Registro", _make_3016_split_url(bank_csv, primary_excel, archive_base_url, right_sheet="Fatture_Attive", find=find_ref), "split")
            _add_link("Registro Excel (Fatture Attive)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Fatture_Attive", find=find_ref), "excel")
            _add_link("Estratto Conto Banca", _make_3016_file_url(bank_csv, archive_base_url, find=find_ref), "bank")
        elif tid == "TRIG-REC-02":
            find_ref = ref or "ORD-2026-041"
            _add_link("Registro Excel (Ordini)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Ordini", find=find_ref), "excel")
        elif tid == "TRIG-REC-03":
            find_ref = ref or "FT-2026/099"
            _add_link("Confronta Banca e Registro", _make_3016_split_url(bank_csv, primary_excel, archive_base_url, right_sheet="Fatture_Attive", find=find_ref), "split")
            _add_link("Registro Excel (Fatture Attive)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Fatture_Attive", find=find_ref), "excel")
            _add_link("Estratto Conto Banca", _make_3016_file_url(bank_csv, archive_base_url, find=find_ref), "bank")
        elif tid == "TRIG-REC-04":
            cp_words = [w for w in cp.split() if w]
            find_tok = "Gruppo Beta" if "gruppo beta" in cp.lower() else (" ".join(cp_words[:2]) if cp_words else ref)
            _add_link("Confronta Banca e Registro", _make_3016_split_url(bank_csv, primary_excel, archive_base_url, right_sheet="Fatture_Attive", find=find_tok), "split")
            _add_link("Registro Excel (Fatture Attive)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Fatture_Attive", find=find_tok), "excel")
            _add_link("Estratto Conto Banca", _make_3016_file_url(bank_csv, archive_base_url, find=find_tok), "bank")
        elif tid == "TRIG-REC-05":
            find_ref = ref or "FT-2026/095"
            comm_src = str(details.get("comm_source") or "").strip()
            comm_p = Path(comm_src) if comm_src and Path(comm_src).is_file() else _find_comm_eml(comm_folder, "01_Risposta_Promessa_Consorzio_Verde.eml", cp)
            if comm_p:
                _add_link("Email promessa di pagamento", _make_3016_file_url(str(comm_p), archive_base_url), "email")
            _add_link("Registro Excel (Fatture Attive)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Fatture_Attive", find=find_ref), "excel")
        elif tid == "TRIG-REC-06":
            ord_id = str((details.get("order") or {}).get("order_id") or "").strip()
            if not ord_id:
                m_ord = re.search(r"(ORD-[A-Z0-9-]+)", ref, flags=re.IGNORECASE)
                ord_id = m_ord.group(1) if m_ord else "ORD-2026-049"
            overdue_docs = details.get("overdue_docs") if isinstance(details.get("overdue_docs"), list) else []
            inv_id = str(overdue_docs[0]) if overdue_docs else ""
            if not inv_id:
                m_ft = re.search(r"(FT-\d{4}/\d+)", ref, flags=re.IGNORECASE)
                inv_id = m_ft.group(1) if m_ft else "FT-2026/052"
            _add_link("Registro Excel (Ordini)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Ordini", find=ord_id), "excel")
            _add_link("Fattura insoluta (Fatture Attive)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Fatture_Attive", find=inv_id), "excel")
            soll_p = _find_comm_eml(comm_folder, "02_Sollecito_Precedente_Cantieri_NordEst.eml", cp)
            if soll_p:
                _add_link("Sollecito precedente", _make_3016_file_url(str(soll_p), archive_base_url), "email")
        elif tid == "TRIG-REC-07":
            find_ref = ref or "FP-2026/303"
            ord_ref = str(details.get("order_ref") or "").strip()
            if not ord_ref:
                m_ordp = re.search(r"(ORDP-[A-Z0-9-]+)", str(anom.get("detail") or ""), flags=re.IGNORECASE)
                ord_ref = m_ordp.group(1) if m_ordp else "ORDP-2026-12"
            _add_link("Registro Excel (Fatture Passive)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Fatture_Passive", find=find_ref), "excel")
            _add_link("Ordine originale (Ordini)", _make_3016_file_url(primary_excel, archive_base_url, sheet="Ordini", find=ord_ref), "excel")
            if sepa_url:
                _add_link("Distinta Bonifici SEPA", sepa_url, "sepa")
        else:
            comm_src = str(details.get("comm_source") or "").strip()
            if comm_src and Path(comm_src).is_file():
                _add_link("Comunicazione originale", _make_3016_file_url(comm_src, archive_base_url), "email")
            src_ref = str(details.get("source_ref") or "").strip()
            if src_ref and Path(src_ref).is_file():
                _add_link("Documento di origine", _make_3016_file_url(src_ref, archive_base_url, find=ref or None), "excel")
            elif primary_excel:
                _add_link("Registro Excel", _make_3016_file_url(primary_excel, archive_base_url, find=ref or None), "excel")
            elif links.get("google_sheets_grid"):
                _add_link("Registro Google Sheets", str(links["google_sheets_grid"]), "excel")
            if bank_csv and ref:
                _add_link("Estratto Conto Banca", _make_3016_file_url(bank_csv, archive_base_url, find=ref), "bank")
            if sepa_url and "sepa" in f"{anom.get('title', '')} {anom.get('detail', '')}".lower():
                _add_link("Distinta Bonifici SEPA", sepa_url, "sepa")

        if source_links or not anom.get("source_links"):
            anom["source_links"] = source_links

        draft_obj = _match_draft_for_anomaly(anom, tid, drafts_list)
        if draft_obj:
            anom["draft"] = draft_obj
        elif "draft" not in anom:
            anom["draft"] = None

        if not anom.get("preset_actions"):
            anom["preset_actions"] = _build_preset_actions_for_anomaly(anom, tid, anom.get("draft"))

        enriched.append(anom)

    return enriched


def _human_draft_label_from_file(eml_path: Path) -> str:
    parsed = parse_eml_draft(str(eml_path))
    if parsed and parsed.get("subject"):
        subj = re.sub(r"\s*-\s*Nordica.*$", "", str(parsed["subject"]), flags=re.IGNORECASE).strip()
        if subj:
            return _clean_scad_text(subj)
    stem = re.sub(r"^Bozza_", "", eml_path.stem, flags=re.IGNORECASE).replace("_", " ").strip()
    return stem or eml_path.name


def _extract_scad_from_report_files(report_md_path: Path, archive_base_url: str) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    anomalies: List[Dict[str, Any]] = []
    drafts: List[Dict[str, Any]] = []

    json_sibling = report_md_path.with_suffix(".json")
    if json_sibling.is_file():
        try:
            raw_obj = json.loads(json_sibling.read_text(encoding="utf-8"))
            rep = raw_obj.get("report") if isinstance(raw_obj, dict) else None
            outs = raw_obj.get("outputs") if isinstance(raw_obj, dict) else None
            if isinstance(rep, dict) and isinstance(rep.get("triggers"), list):
                for t in rep["triggers"]:
                    if isinstance(t, dict):
                        anomalies.append(_normalize_scad_anomaly(t))
            if isinstance(outs, dict) and isinstance(outs.get("drafts"), list):
                for d in outs["drafts"]:
                    if not isinstance(d, dict):
                        continue
                    fpath = str(d.get("file") or "").strip()
                    d_type = str(d.get("type") or "").strip().lower()
                    cp = str(d.get("counterparty") or "").strip()
                    doc_ref = str(d.get("doc_ref") or "").strip()
                    base_lbl = _SCAD_DRAFT_TYPE_LABELS.get(d_type) or (
                        _human_draft_label_from_file(Path(fpath)) if fpath else "Bozza email"
                    )
                    lbl = f"{base_lbl} — {cp}" if cp and cp.lower() not in base_lbl.lower() else base_lbl
                    if doc_ref and doc_ref not in lbl:
                        lbl = f"{lbl} ({doc_ref})"
                    url_3016 = str(d.get("url_3016") or "").strip() or _build_archive_file_url(fpath, archive_base_url) or ""
                    drafts.append(
                        {
                            "type": d_type,
                            "counterparty": cp,
                            "doc_ref": doc_ref,
                            "label": lbl,
                            "filename": Path(fpath).name if fpath else "",
                            "path": fpath,
                            "url_3016": url_3016,
                        }
                    )
            if anomalies:
                return anomalies, drafts
        except Exception:
            pass

    if not report_md_path.is_file():
        return anomalies, drafts

    try:
        md_text = report_md_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return anomalies, drafts

    # Estrae titoli e dettagli dal blocco IMPORTANT (es. > - **`TRIG-REC-01` — Titolo** (`Controparte`, `Rif`, **1.464,00 €**): Dettaglio)
    important_map: Dict[str, Dict[str, str]] = {}
    imp_re = re.compile(
        r"^>\s*-\s*\*\*`?(TRIG-[A-Z0-9-]+)`?\s*[—–-]\s*([^*]+)\*\*\s*\([^)]*\)\s*:\s*(.+)$",
        flags=re.IGNORECASE,
    )
    for ln in md_text.splitlines():
        m = imp_re.match(ln.strip())
        if m:
            tid = m.group(1).upper()
            important_map[tid] = {
                "title": _clean_scad_text(m.group(2)),
                "detail": _clean_scad_text(m.group(3)),
            }

    # Estrae tutte le righe dalla tabella Markdown Sezione 1
    row_re = re.compile(
        r"^\|\s*`?(TRIG-[A-Z0-9-]+)`?\s*\|\s*\*\*([^*|]+)\*\*\s*\|\s*([^|]+)\|\s*`?([^`|]+)`?\s*\|\s*([^|]+)\|\s*([^|]+)\|",
        flags=re.IGNORECASE,
    )
    for ln in md_text.splitlines():
        m = row_re.match(ln.strip())
        if not m:
            continue
        tid = m.group(1).upper()
        sev = _map_scad_severity(m.group(2))
        cp = m.group(3).strip()
        ref = m.group(4).strip()
        amt = _parse_it_amount(m.group(5))
        action = _clean_scad_text(m.group(6))
        imp_info = important_map.get(tid) or {}
        title = imp_info.get("title") or _SCAD_DEFAULT_TITLES.get(tid) or "Anomalia scadenziario"
        detail = imp_info.get("detail") or ""
        anomalies.append(
            {
                "trigger_id": tid,
                "severity": sev,
                "counterparty": cp,
                "title": title,
                "detail": detail,
                "amount": amt,
                "reference": ref,
                "recommended_action": action,
            }
        )

    return anomalies, drafts


def _fallback_anomalies_from_snippet(snippet: str) -> List[Dict[str, Any]]:
    raw = str(snippet or "").strip()
    if not raw:
        return []
    parts = [p.strip(" •-*") for p in re.split(r"[\r\n;]+", raw) if p.strip(" •-*")]
    out: List[Dict[str, Any]] = []
    for p in parts:
        cleaned = _clean_scad_text(p)
        if not cleaned:
            continue
        cp = ""
        title = cleaned
        if " — " in cleaned:
            cp, title = [x.strip() for x in cleaned.split(" — ", 1)]
        elif ": " in cleaned:
            cp, title = [x.strip() for x in cleaned.split(": ", 1)]
        out.append(
            {
                "severity": "medium",
                "counterparty": cp,
                "title": title,
                "detail": "",
                "amount": None,
                "reference": "",
                "recommended_action": "",
            }
        )
    return out


def _scan_scad_drafts_dir(report_md_path: Optional[Path], archive_base_url: str) -> List[Dict[str, str]]:
    if report_md_path is None:
        return []
    drafts_dir = report_md_path.parent / "Bozze_Email"
    if not drafts_dir.is_dir():
        return []
    out: List[Dict[str, str]] = []
    for eml in sorted(drafts_dir.glob("*.eml")):
        url = _build_archive_file_url(str(eml), archive_base_url) or ""
        out.append(
            {
                "label": _human_draft_label_from_file(eml),
                "filename": eml.name,
                "path": str(eml),
                "url_3016": url,
            }
        )
    return out


def _extract_scad_documents(meta: Dict[str, Any], archive_base_url: str) -> List[Dict[str, str]]:
    links = meta.get("links_3016") if isinstance(meta.get("links_3016"), dict) else {}
    sepa = meta.get("sepa") if isinstance(meta.get("sepa"), dict) else {}
    docs: List[Dict[str, str]] = []
    seen_urls = set()

    def _add_doc(key: str, label: str, url: Optional[str]) -> None:
        u = str(url or "").strip()
        if not u or u in seen_urls:
            return
        seen_urls.add(u)
        docs.append({"key": key, "label": label, "url": u})

    _add_doc("excel_grid", "Apri Registro Excel", links.get("excel_grid"))
    _add_doc("google_sheets_grid", "Apri Registro Google Sheets", links.get("google_sheets_grid"))
    _add_doc("split_view_banca_excel", "Confronta Banca e Registro", links.get("split_view_banca_excel"))
    _add_doc("split_view_banca_xml", "Confronta Banca e FatturaPA", links.get("split_view_banca_xml"))
    _add_doc("fatturapa_p7m", "Apri Fattura Elettronica (.p7m)", links.get("fatturapa_p7m"))
    sepa_url = links.get("sepa_viewer") or sepa.get("url_3016")
    if not sepa_url and sepa.get("file"):
        base_sepa = _build_archive_file_url(sepa.get("file"), archive_base_url)
        if base_sepa:
            sepa_url = f"{base_sepa}&view=sepa"
    _add_doc("sepa_viewer", "Verifica Distinta Bonifici SEPA", sepa_url)
    return docs


def build_scadenziario_live_state(ev: Dict[str, Any], archive_base_url: str) -> Dict[str, Any]:
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    sig = payload.get("signal") if isinstance(payload.get("signal"), dict) else {}
    meta = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}

    report_md_raw = str(meta.get("report_md") or "").strip()
    report_md_path = Path(report_md_raw) if report_md_raw else None

    anomalies: List[Dict[str, Any]] = []
    drafts: List[Dict[str, Any]] = []

    raw_anomalies = meta.get("anomalies")
    if isinstance(raw_anomalies, list) and raw_anomalies:
        anomalies = [_normalize_scad_anomaly(it) for it in raw_anomalies if isinstance(it, dict)]

    raw_drafts = meta.get("drafts")
    if isinstance(raw_drafts, list) and raw_drafts:
        for d in raw_drafts:
            if not isinstance(d, dict):
                continue
            fpath = str(d.get("path") or d.get("file") or "").strip()
            url_3016 = str(d.get("url_3016") or "").strip() or (_build_archive_file_url(fpath, archive_base_url) or "")
            drafts.append(
                {
                    "type": str(d.get("type") or "").strip().lower(),
                    "counterparty": str(d.get("counterparty") or "").strip(),
                    "doc_ref": str(d.get("doc_ref") or "").strip(),
                    "label": _clean_scad_text(d.get("label")) or (Path(fpath).stem.replace("_", " ") if fpath else "Bozza email"),
                    "filename": str(d.get("filename") or (Path(fpath).name if fpath else "")),
                    "path": fpath,
                    "url_3016": url_3016,
                }
            )

    raw_triggers_json: List[Dict[str, Any]] = []
    source_metadata_json: Dict[str, Any] = {}
    if report_md_path is not None:
        json_sibling = report_md_path.with_suffix(".json")
        if json_sibling.is_file():
            try:
                raw_obj = json.loads(json_sibling.read_text(encoding="utf-8"))
                rep_obj = raw_obj.get("report") if isinstance(raw_obj, dict) else None
                if isinstance(rep_obj, dict):
                    if isinstance(rep_obj.get("triggers"), list):
                        raw_triggers_json = [t for t in rep_obj["triggers"] if isinstance(t, dict)]
                    if isinstance(rep_obj.get("source_metadata"), dict):
                        source_metadata_json = rep_obj["source_metadata"]
            except Exception:
                pass

    if (not anomalies or not drafts) and report_md_path is not None:
        rep_anoms, rep_drafts = _extract_scad_from_report_files(report_md_path, archive_base_url)
        if not anomalies and rep_anoms:
            anomalies = rep_anoms
        if not drafts and rep_drafts:
            drafts = rep_drafts

    if not drafts and report_md_path is not None:
        drafts = _scan_scad_drafts_dir(report_md_path, archive_base_url)

    if not anomalies:
        anomalies = _fallback_anomalies_from_snippet(str(sig.get("body_snippet") or ""))

    meta_tids = meta.get("trigger_ids") if isinstance(meta.get("trigger_ids"), list) else []
    if len(meta_tids) == len(anomalies):
        for a, tid_val in zip(anomalies, meta_tids):
            if not a.get("trigger_id") and tid_val:
                a["trigger_id"] = str(tid_val).strip().upper()

    sepa = meta.get("sepa") if isinstance(meta.get("sepa"), dict) else None
    anomalies = enrich_scadenziario_anomalies(
        anomalies,
        drafts=drafts,
        links_3016=meta.get("links_3016") if isinstance(meta.get("links_3016"), dict) else {},
        sepa=sepa,
        source_metadata=source_metadata_json or (meta.get("source_metadata") if isinstance(meta.get("source_metadata"), dict) else {}),
        report_md_path=report_md_path,
        raw_triggers=raw_triggers_json,
        archive_base_url=archive_base_url,
    )

    anomalies.sort(key=lambda a: _SCAD_SEVERITY_ORDER.get(str(a.get("severity") or "info"), 9))

    documents = _extract_scad_documents(meta, archive_base_url)
    stats = meta.get("stats") if isinstance(meta.get("stats"), dict) else {}
    priority_count = sum(1 for a in anomalies if a.get("severity") in ("critical", "high"))

    return {
        "anomalies": anomalies,
        "drafts": drafts,
        "documents": documents,
        "stats": stats,
        "sepa": sepa,
        "total_count": len(anomalies),
        "priority_count": priority_count,
    }


def build_event_live_state(
    ev: Dict[str, Any],
    user_root: Optional[Path],
    archive_base_url: str = "http://127.0.0.1:3016/",
    cli_brain_dir: Optional[Path] = None,
    app_brain_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    payload = ev.get("payload") or {}
    ai_backend = str(payload.get("ai_backend") or "").strip().lower()
    is_agentapi = ai_backend in ("agentapi", "conversation_service")
    ai_pid = payload.get("ai_pid")
    alive = is_pid_running(ai_pid)
    conv_id = find_conversation_for_event(ev, cli_brain_dir=cli_brain_dir, app_brain_dir=app_brain_dir)
    app_dir = get_app_brain_dir(app_brain_dir)
    cli_dir = get_cli_brain_dir(cli_brain_dir)

    t_path: Optional[Path] = None
    if conv_id:
        for cand_dir in ([app_dir, cli_dir] if is_agentapi else [cli_dir, app_dir]):
            cand_t = cand_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
            if cand_t.is_file():
                t_path = cand_t
                break

    active_bg = alive or (is_agentapi and (ev.get("wakeup_status") in ("running", "triggered") or bool(conv_id)))
    parsed: Dict[str, Any] = {
        "phase": "starting" if active_bg else "idle",
        "phase_label": "Avvio assistente..." if active_bg else "",
        "current_activity": "Inizializzazione assistente..." if active_bg else "",
        "steps": [],
        "turns": [],
        "last_reply": "",
        "updated_at": "",
    }
    if t_path is not None:
        parsed = parse_transcript_live(t_path)

    if (
        alive
        and not is_agentapi
        and parsed["phase"] == "working"
        and parsed.get("pending_tool_call")
        and float(parsed.get("file_mtime") or 0) > 0
        and (time.time() - float(parsed.get("file_mtime") or 0)) >= 25.0
    ):
        parsed["phase"] = "waiting_approval"
        parsed["phase_label"] = "In attesa di conferma"

    if not alive and not is_agentapi and conv_id and parsed["phase"] in ("starting", "working"):
        parsed["phase"] = "closed"
        parsed["phase_label"] = "Sessione conclusa"

    src_low = str(ev.get("source") or "").strip().lower()
    is_scadenziario = src_low == "scadenziario"
    is_proactive = src_low in ("scheduled_task", "calendar", "proactive_digest", "stale_followup")
    quote: Optional[Dict[str, Any]] = None
    scadenziario_data: Optional[Dict[str, Any]] = None
    proactive_data: Optional[Dict[str, Any]] = None
    email_deliv_out: Optional[Dict[str, Any]] = None
    links: Dict[str, Optional[str]] = {
        "pdf_url": None,
        "docx_url": None,
        "eml_draft_url": None,
        "registry_url": None,
    }

    def _build_deliverable_view(raw_d: Dict[str, Any]) -> Dict[str, Any]:
        d_eml = str(raw_d.get("draft_eml_path") or "").strip()
        d_arts = [str(a).strip() for a in (raw_d.get("artifacts") or []) if str(a).strip()]
        viewable_exts = {".docx", ".xlsx", ".csv", ".pdf", ".xml", ".p7m", ".sqlite", ".db", ".eml", ".ics", ".vcf"}
        inline_exts = {".md", ".markdown", ".txt"}
        art_links: List[Dict[str, Any]] = []
        inline_reports: List[Dict[str, Any]] = []
        for ap in d_arts:
            ap_path = Path(ap)
            ext_low = ap_path.suffix.lower()
            low_name = ap_path.name.lower()
            if ext_low in inline_exts:
                if ap_path.is_file():
                    try:
                        raw_txt = ap_path.read_text(encoding="utf-8", errors="replace").strip()
                        if raw_txt:
                            inline_reports.append(
                                {
                                    "name": ap_path.name,
                                    "title": ap_path.stem.replace("_", " ").strip() or "Riepilogo completo",
                                    "content": raw_txt[:24000],
                                }
                            )
                    except OSError:
                        pass
                continue
            if ext_low in viewable_exts or low_name.endswith(".xml.p7m"):
                art_links.append(
                    {
                        "path": ap,
                        "name": ap_path.name,
                        "url": _build_archive_file_url(ap, archive_base_url),
                    }
                )
        if d_eml and not links.get("eml_draft_url"):
            links["eml_draft_url"] = _build_archive_file_url(d_eml, archive_base_url)
        return {
            "summary": str(raw_d.get("summary") or ""),
            "detail": str(raw_d.get("detail") or ""),
            "draft_eml_path": d_eml,
            "draft_email": parse_eml_draft(d_eml) if d_eml else None,
            "artifacts": d_arts,
            "artifact_links": art_links,
            "inline_reports": inline_reports,
            "completed_at": str(raw_d.get("completed_at") or ""),
        }

    if is_scadenziario:
        scadenziario_data = build_scadenziario_live_state(ev, archive_base_url)
    elif is_proactive:
        sig = payload.get("signal") if isinstance(payload.get("signal"), dict) else {}
        meta = sig.get("metadata") if isinstance(sig.get("metadata"), dict) else {}
        raw_deliv = payload.get("deliverable") if isinstance(payload.get("deliverable"), dict) else None
        deliv_out: Optional[Dict[str, Any]] = None
        if raw_deliv is not None:
            deliv_out = _build_deliverable_view(raw_deliv)
            if (t_path is None or ev.get("wakeup_status") == "triggered") and (
                deliv_out["summary"]
                or deliv_out["draft_eml_path"]
                or deliv_out["artifacts"]
            ) and not parsed.get("pending_tool_call"):
                parsed["phase"] = "waiting_user"
                parsed["phase_label"] = "Risultato pronto"
                parsed["current_activity"] = ""
        cal_ev_data = None
        if src_low == "calendar":
            cal_ev_data = meta.get("calendar_event") if isinstance(meta.get("calendar_event"), dict) else {
                "event_id": str(meta.get("event_id") or ""),
                "start_at": str(meta.get("start_at") or ""),
                "trigger_type": str(meta.get("trigger_type") or ""),
                "overlap_minutes": meta.get("overlap_minutes"),
                "context": meta.get("context") if isinstance(meta.get("context"), dict) else None,
            }
        digest_data = None
        if src_low == "proactive_digest":
            digest_data = {
                "calendar_today": list(meta.get("calendar_today") or []),
                "todos_due": list(meta.get("todos_due") or []),
                "open_loops": list(meta.get("open_loops") or []),
            }
        proactive_data = {
            "kind": src_low,
            "task_id": str(meta.get("task_id") or meta.get("item_id") or payload.get("task_id") or ""),
            "trigger_at": str(meta.get("trigger_at") or meta.get("start_at") or ""),
            "action_mode": str(meta.get("action_mode") or meta.get("trigger_type") or ""),
            "expected_output": str(meta.get("expected_output") or ""),
            "expired_catchup": bool(meta.get("expired_catchup", False)),
            "deliverable": deliv_out,
            "calendar_event": cal_ev_data,
            "digest_data": digest_data,
        }
    else:
        if user_root is not None:
            preventivi_db = Path(user_root) / "data" / "preventivi.sqlite"
            quote = lookup_linked_quote(ev, preventivi_db)
            if quote is not None:
                links["pdf_url"] = _build_archive_file_url(quote.get("pdf_path"), archive_base_url)
                links["docx_url"] = _build_archive_file_url(quote.get("docx_path"), archive_base_url)
                links["eml_draft_url"] = _build_archive_file_url(quote.get("eml_draft_path"), archive_base_url)
                links["registry_url"] = _build_archive_file_url(str(preventivi_db), archive_base_url)
        raw_email_deliv = payload.get("deliverable") if isinstance(payload.get("deliverable"), dict) else None
        if raw_email_deliv is not None:
            email_deliv_out = _build_deliverable_view(raw_email_deliv)
            if (t_path is None or ev.get("wakeup_status") == "triggered") and (
                email_deliv_out["summary"]
                or email_deliv_out["draft_eml_path"]
                or email_deliv_out["artifacts"]
            ) and not parsed.get("pending_tool_call"):
                parsed["phase"] = "waiting_user"
                parsed["phase_label"] = "Proposta pronta per la revisione"
                parsed["current_activity"] = ""
        if quote is not None and ev.get("wakeup_status") == "triggered" and parsed["phase"] in ("starting", "working") and not parsed.get("pending_tool_call"):
            parsed["phase"] = "waiting_user"
            parsed["phase_label"] = "Proposta pronta per la revisione"
            parsed["current_activity"] = ""

    has_session = bool(
        conv_id
        or alive
        or quote is not None
        or email_deliv_out is not None
        or ev.get("wakeup_status") in ("opened_terminal", "triggered", "running", "pending")
    )

    return {
        "has_session": has_session,
        "terminal_alive": alive,
        "ai_backend": ai_backend,
        "pid": ai_pid,
        "conv_id": conv_id,
        "phase": parsed["phase"],
        "phase_label": parsed["phase_label"],
        "current_activity": parsed["current_activity"],
        "steps": parsed["steps"],
        "turns": parsed["turns"],
        "last_reply": parsed["last_reply"],
        "clean_reply_fallback": extract_clean_draft_fallback(parsed["last_reply"]),
        "updated_at": parsed["updated_at"],
        "quote": quote,
        "deliverable": email_deliv_out,
        "related_events": payload.get("related_events") if isinstance(payload.get("related_events"), list) else [],
        "scadenziario": scadenziario_data,
        "proactive": proactive_data,
        "alerts": build_human_alerts(quote, ev),
        "links": links,
    }


if sys.platform == "win32":
    class _KEY_EVENT_RECORD(ctypes.Structure):
        _fields_ = [
            ("bKeyDown", wintypes.BOOL),
            ("wRepeatCount", wintypes.WORD),
            ("wVirtualKeyCode", wintypes.WORD),
            ("wVirtualScanCode", wintypes.WORD),
            ("uChar", wintypes.WCHAR),
            ("dwControlKeyState", wintypes.DWORD),
        ]

    class _EVENT_UNION(ctypes.Union):
        _fields_ = [
            ("KeyEvent", _KEY_EVENT_RECORD),
            ("_padding", ctypes.c_byte * 16),
        ]

    class INPUT_RECORD(ctypes.Structure):
        _fields_ = [
            ("EventType", wintypes.WORD),
            ("Event", _EVENT_UNION),
        ]
else:
    INPUT_RECORD = None  # type: ignore[assignment]


def _copy_text_to_clipboard_win32(text: str) -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002

    encoded = (text + "\x00").encode("utf-16-le")
    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
    if not h_mem:
        return False
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        return False
    try:
        ctypes.memmove(ptr, encoded, len(encoded))
    finally:
        kernel32.GlobalUnlock(h_mem)

    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        res = user32.SetClipboardData(CF_UNICODETEXT, h_mem)
        return bool(res)
    finally:
        user32.CloseClipboard()


def _focus_console_in_process(pid: int) -> Dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": False, "error": "Disponibile solo su Windows."}
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.FreeConsole.argtypes = []
    kernel32.FreeConsole.restype = wintypes.BOOL
    kernel32.AttachConsole.argtypes = [wintypes.DWORD]
    kernel32.AttachConsole.restype = wintypes.BOOL
    kernel32.GetConsoleWindow.argtypes = []
    kernel32.GetConsoleWindow.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    kernel32.FreeConsole()
    if not kernel32.AttachConsole(int(pid)):
        return {"ok": False, "error": "Terminale non più raggiungibile."}
    try:
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return {"ok": False, "error": "Finestra console non trovata."}
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return {"ok": True, "message": "Finestra terminale portata in primo piano."}
    finally:
        kernel32.FreeConsole()


def _inject_console_input_in_process(pid: int, prompt: str, focus_window: bool = False) -> Dict[str, Any]:
    clean_prompt = " ".join(str(prompt or "").split())
    if not clean_prompt:
        return {"ok": False, "error": "Prompt vuoto."}
    if sys.platform != "win32":
        return {"ok": False, "error": "Iniezione console supportata solo su Windows."}

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32.FreeConsole.argtypes = []
    kernel32.FreeConsole.restype = wintypes.BOOL
    kernel32.AttachConsole.argtypes = [wintypes.DWORD]
    kernel32.AttachConsole.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.WriteConsoleInputW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(INPUT_RECORD),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.WriteConsoleInputW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetConsoleWindow.argtypes = []
    kernel32.GetConsoleWindow.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    GENERIC_READ_WRITE = 0xC0000000
    FILE_SHARE_READ_WRITE = 0x3
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    KEY_EVENT = 0x0001

    kernel32.FreeConsole()
    if not kernel32.AttachConsole(int(pid)):
        copied = _copy_text_to_clipboard_win32(clean_prompt)
        return {
            "ok": False,
            "copied_to_clipboard": copied,
            "method": "clipboard_fallback",
            "error": "Impossibile inviare direttamente al terminale: prompt copiato negli appunti (premi Ctrl+V e Invio nel terminale).",
        }

    h_conin = None
    attached = True
    try:
        h_conin = kernel32.CreateFileW(
            "CONIN$",
            GENERIC_READ_WRITE,
            FILE_SHARE_READ_WRITE,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if not h_conin or h_conin == INVALID_HANDLE_VALUE:
            copied = _copy_text_to_clipboard_win32(clean_prompt)
            return {
                "ok": False,
                "copied_to_clipboard": copied,
                "method": "clipboard_fallback",
                "error": "Impossibile aprire il canale di input del terminale: prompt copiato negli appunti (premi Ctrl+V e Invio nel terminale).",
            }

        records: List[INPUT_RECORD] = []
        for ch in clean_prompt:
            for down in (True, False):
                rec = INPUT_RECORD()
                rec.EventType = KEY_EVENT
                rec.Event.KeyEvent.bKeyDown = 1 if down else 0
                rec.Event.KeyEvent.wRepeatCount = 1
                rec.Event.KeyEvent.wVirtualKeyCode = 0
                rec.Event.KeyEvent.wVirtualScanCode = 0
                rec.Event.KeyEvent.uChar = ch
                rec.Event.KeyEvent.dwControlKeyState = 0
                records.append(rec)

        chunk_size = 32
        written = wintypes.DWORD(0)
        for start in range(0, len(records), chunk_size):
            chunk = records[start : start + chunk_size]
            arr = (INPUT_RECORD * len(chunk))(*chunk)
            ok_w = kernel32.WriteConsoleInputW(h_conin, arr, len(chunk), ctypes.byref(written))
            if not ok_w:
                copied = _copy_text_to_clipboard_win32(clean_prompt)
                return {
                    "ok": False,
                    "copied_to_clipboard": copied,
                    "method": "clipboard_fallback",
                    "error": "Scrittura nel terminale non riuscita: prompt copiato negli appunti (premi Ctrl+V e Invio).",
                }
            time.sleep(0.005)

        time.sleep(0.15)
        enter_recs = []
        for down in (True, False):
            rec = INPUT_RECORD()
            rec.EventType = KEY_EVENT
            rec.Event.KeyEvent.bKeyDown = 1 if down else 0
            rec.Event.KeyEvent.wRepeatCount = 1
            rec.Event.KeyEvent.wVirtualKeyCode = 0x0D
            rec.Event.KeyEvent.wVirtualScanCode = 0x1C
            rec.Event.KeyEvent.uChar = "\r"
            rec.Event.KeyEvent.dwControlKeyState = 0
            enter_recs.append(rec)
        enter_arr = (INPUT_RECORD * 2)(*enter_recs)
        kernel32.WriteConsoleInputW(h_conin, enter_arr, 2, ctypes.byref(written))

        if focus_window:
            hwnd = kernel32.GetConsoleWindow()
            if hwnd:
                user32.ShowWindow(hwnd, 9)
                user32.SetForegroundWindow(hwnd)

        return {"ok": True, "method": "console_input", "message": "Istruzione inviata al terminale AI."}
    finally:
        if h_conin and h_conin != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(h_conin)
        if attached:
            kernel32.FreeConsole()


def send_prompt_to_console_pid(pid: int, prompt: str, focus_window: bool = False) -> Dict[str, Any]:
    cmd = [sys.executable, str(Path(__file__).resolve()), "--inject-pid", str(int(pid))]
    if focus_window:
        cmd.append("--focus")
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            input=str(prompt or ""),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=creationflags,
        )
        out = (proc.stdout or "").strip()
        if out:
            return json.loads(out)
        return {"ok": False, "error": (proc.stderr or "").strip() or "Nessuna risposta dall'helper console."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def focus_console_pid(pid: int) -> Dict[str, Any]:
    cmd = [sys.executable, str(Path(__file__).resolve()), "--focus-pid", str(int(pid))]
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=creationflags,
        )
        out = (proc.stdout or "").strip()
        if out:
            return json.loads(out)
        return {"ok": False, "error": (proc.stderr or "").strip() or "Impossibile attivare la finestra terminale."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Helper isolamento console per Back-Office Watcher")
    parser.add_argument("--inject-pid", type=int, default=0)
    parser.add_argument("--focus-pid", type=int, default=0)
    parser.add_argument("--focus", action="store_true")
    args = parser.parse_args()

    if args.inject_pid > 0:
        prompt_txt = sys.stdin.read()
        res = _inject_console_input_in_process(args.inject_pid, prompt_txt, focus_window=args.focus)
        sys.stdout.write(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.focus_pid > 0:
        res = _focus_console_in_process(args.focus_pid)
        sys.stdout.write(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    sys.stdout.write(json.dumps({"ok": False, "error": "Parametri mancanti"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
