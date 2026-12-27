#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/sensors/calendar_sensor.py
----------------------------------------
Sensore deterministico (0 token LLM) per Google Calendar:
- Meeting-Aware DND (rilevamento riunione attiva)
- Pre-Meeting Briefing solo su contesto business noto (0 token lookup locale)
- Avvisi conflitti orari (>= 5 min nelle prossime 24h)
- Trigger espliciti [AI] / #ai nel titolo evento
"""

from __future__ import annotations

import datetime
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from sensors.base import BaseSensor, RawSignal
except ImportError:
    from .base import BaseSensor, RawSignal

_TOOLS_DIR = Path(__file__).resolve().parents[2]
_ENGINE_ROOT = Path(__file__).resolve().parents[3]
for _p in (str(_TOOLS_DIR), str(_ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_AI_TAG_RE = re.compile(r"(?:\[ai\]|#ai\b)", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-zA-ZÀ-ÿ0-9]{4,}")
_STOPWORDS = frozenset(
    {
        "call",
        "meet",
        "meeting",
        "riunione",
        "chiamata",
        "video",
        "zoom",
        "teams",
        "google",
        "sync",
        "check",
        "update",
        "aggiornamento",
        "appuntamento",
        "ufficio",
        "conferma",
        "pranzo",
        "cena",
        "pausa",
        "privato",
        "personale",
        "with",
        "from",
        "that",
        "this",
        "sono",
        "della",
        "dello",
        "delle",
        "degli",
        "nella",
        "sulla",
        "come",
        "fare",
        "dopo",
        "prima",
        "oggi",
        "domani",
        "incontro",
        "incontri",
        "lezione",
        "lezioni",
        "corso",
        "corsi",
        "visita",
        "controllo",
        "promemoria",
        "trascrizione",
        "cassetto",
        "backoffice",
        "email",
        "whatsapp",
        "telegram",
        "chat",
    }
)
_GENERIC_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "yahoo.it",
        "libero.it",
        "virgilio.it",
        "icloud.com",
        "pec.it",
        "aruba.it",
    }
)


def _extract_event_times(
    event: Dict[str, Any],
    ref_tz: Optional[datetime.tzinfo] = None,
) -> Optional[Tuple[datetime.datetime, datetime.datetime]]:
    start_obj = event.get("start")
    end_obj = event.get("end")
    start_raw = start_obj.get("dateTime") if isinstance(start_obj, dict) else str(start_obj or "")
    end_raw = end_obj.get("dateTime") if isinstance(end_obj, dict) else str(end_obj or "")
    if not start_raw or not end_raw or "T" not in str(start_raw) or "T" not in str(end_raw):
        return None
    s_txt = str(start_raw).strip()
    e_txt = str(end_raw).strip()
    if s_txt.endswith("Z"):
        s_txt = s_txt[:-1] + "+00:00"
    if e_txt.endswith("Z"):
        e_txt = e_txt[:-1] + "+00:00"
    try:
        s_dt = datetime.datetime.fromisoformat(s_txt)
        e_dt = datetime.datetime.fromisoformat(e_txt)
    except ValueError:
        return None
    if s_dt.tzinfo is not None and ref_tz is None:
        s_dt = s_dt.astimezone().replace(tzinfo=None)
    elif s_dt.tzinfo is None and ref_tz is not None:
        s_dt = s_dt.replace(tzinfo=ref_tz)
    if e_dt.tzinfo is not None and ref_tz is None:
        e_dt = e_dt.astimezone().replace(tzinfo=None)
    elif e_dt.tzinfo is None and ref_tz is not None:
        e_dt = e_dt.replace(tzinfo=ref_tz)
    return s_dt, e_dt


def _event_color_key(ev: Dict[str, Any]) -> str:
    """Chiave colore canonica per confrontare eventi calendario (colorId esplicito o default del calendario)."""
    cid = str(ev.get("colorId") or ev.get("color_id") or "").strip()
    if cid:
        return f"color:{cid}"
    cal_id = str(ev.get("calendarId") or ev.get("calendar_id") or "primary").strip() or "primary"
    return f"cal_default:{cal_id}"


def _parse_event_timestamp(raw: Any, ref_tz: Optional[datetime.tzinfo] = None) -> Optional[datetime.datetime]:
    """Parse sicuro di timestamp ISO created/updated provenienti da Google Calendar API."""
    txt = str(raw or "").strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(txt)
    except ValueError:
        return None
    if dt.tzinfo is not None and ref_tz is None:
        return dt.astimezone().replace(tzinfo=None)
    if dt.tzinfo is None and ref_tz is not None:
        return dt.replace(tzinfo=ref_tz)
    return dt


def detect_active_meeting(
    events: List[Dict[str, Any]],
    now_dt: Optional[datetime.datetime] = None,
) -> Optional[Dict[str, Any]]:
    """Restituisce l'evento timed attivo in questo istante (start <= now < end, non cancellato)."""
    ref_now = now_dt or datetime.datetime.now()
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        if str(ev.get("status") or "").strip().lower() == "cancelled":
            continue
        times = _extract_event_times(ev, ref_tz=ref_now.tzinfo)
        if times is None:
            continue
        start_dt, end_dt = times
        if start_dt <= ref_now < end_dt:
            return ev
    return None


def _load_owner_stopwords(user_root: Path) -> Tuple[frozenset, frozenset, frozenset]:
    """Estrae token/email/domini del titolare da profilo_azienda.json per evitare falsi positivi da omonimia."""
    prof_path = Path(user_root).resolve() / "config" / "profilo_azienda.json"
    if not prof_path.is_file():
        return frozenset(), frozenset(), frozenset()
    try:
        prof = json.loads(prof_path.read_text(encoding="utf-8"))
    except Exception:
        return frozenset(), frozenset(), frozenset()
    if not isinstance(prof, dict):
        return frozenset(), frozenset(), frozenset()

    owner_words: set[str] = set()
    owner_emails: set[str] = set()
    owner_domains: set[str] = set()

    def _add_words(val: Any) -> None:
        s = str(val or "").strip()
        if not s or "[non configurato]" in s.lower():
            return
        for m in _WORD_RE.finditer(s.lower()):
            owner_words.add(m.group(0))

    def _add_email(val: Any) -> None:
        em = str(val or "").strip().lower()
        if "@" not in em or "[non configurato]" in em:
            return
        owner_emails.add(em)
        dom = em.split("@", 1)[1]
        if dom and dom not in _GENERIC_DOMAINS:
            owner_domains.add(dom)
            base_dom = dom.split(".", 1)[0]
            if len(base_dom) >= 4:
                owner_words.add(base_dom)

    meta = prof.get("meta") if isinstance(prof.get("meta"), dict) else {}
    _add_words(meta.get("profile_slug"))

    anag = prof.get("anagrafica") if isinstance(prof.get("anagrafica"), dict) else {}
    _add_words(anag.get("ragione_sociale"))
    _add_words(anag.get("rappresentante_legale"))

    canali = prof.get("canali_comunicazione") if isinstance(prof.get("canali_comunicazione"), dict) else {}
    em_ord = canali.get("email_ordinaria") if isinstance(canali.get("email_ordinaria"), dict) else {}
    _add_email(em_ord.get("indirizzo_primario"))
    _add_email(em_ord.get("indirizzo_secondario"))
    pec = canali.get("pec") if isinstance(canali.get("pec"), dict) else {}
    _add_email(pec.get("indirizzo"))
    cal_p = canali.get("calendario_primario") if isinstance(canali.get("calendario_primario"), dict) else {}
    _add_email(cal_p.get("account"))
    for acc in canali.get("email_accounts") or []:
        if isinstance(acc, dict):
            _add_words(acc.get("display_name"))
            _add_email(acc.get("email"))

    return frozenset(owner_words), frozenset(owner_emails), frozenset(owner_domains)


def _matches_ignore_patterns(summary: str, patterns: Any) -> bool:
    if not summary or not isinstance(patterns, list):
        return False
    low = summary.lower()
    for pat in patterns:
        p = str(pat or "").strip()
        if not p:
            continue
        try:
            if re.search(p, summary, re.IGNORECASE):
                return True
        except re.error:
            if p.lower() in low:
                return True
    return False


def _extract_event_tokens(
    event: Dict[str, Any],
    owner_words: frozenset = frozenset(),
    owner_emails: frozenset = frozenset(),
    owner_domains: frozenset = frozenset(),
) -> Tuple[List[str], List[str], List[str]]:
    text = f"{event.get('summary') or ''} {event.get('description') or ''}"
    words: List[str] = []
    seen_w = set()
    for m in _WORD_RE.finditer(text.lower()):
        w = m.group(0)
        if w not in _STOPWORDS and w not in owner_words and w not in seen_w:
            seen_w.add(w)
            words.append(w)

    emails: List[str] = []
    domains: List[str] = []
    for att in event.get("attendees") or []:
        em = ""
        if isinstance(att, dict):
            if att.get("self"):
                continue
            em = str(att.get("email") or "").strip().lower()
        elif isinstance(att, str):
            em = att.strip().lower()
        if "@" in em and em not in owner_emails:
            if em not in emails:
                emails.append(em)
            dom = em.split("@", 1)[1]
            if dom and dom not in _GENERIC_DOMAINS and dom not in owner_domains and dom not in domains:
                domains.append(dom)
    return words, emails, domains


def _flatten_values(obj: Any) -> str:
    if obj is None or isinstance(obj, bool):
        return ""
    if isinstance(obj, (str, int, float)):
        return str(obj)
    if isinstance(obj, (list, tuple)):
        return " ".join(_flatten_values(x) for x in obj if x is not None)
    if isinstance(obj, dict):
        return " ".join(_flatten_values(v) for v in obj.values() if v is not None)
    return str(obj)


def _blob_matches(blob_low: str, words: List[str], emails: List[str], domains: List[str]) -> bool:
    if not blob_low:
        return False
    for em in emails:
        if em in blob_low:
            return True
    for dom in domains:
        if dom in blob_low:
            return True
    if not words:
        return False
    hits = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", blob_low))
    required = 2 if len(words) >= 2 else 1
    return hits >= required


def match_known_business_context(event: Dict[str, Any], user_root: Path) -> Dict[str, Any]:
    """Lookup 0-token del contesto business locale (rubrica, memory, todo, preventivi)."""
    u_root = Path(user_root).resolve()
    owner_words, owner_emails, owner_domains = _load_owner_stopwords(u_root)
    words, emails, domains = _extract_event_tokens(
        event,
        owner_words=owner_words,
        owner_emails=owner_emails,
        owner_domains=owner_domains,
    )
    result: Dict[str, Any] = {
        "matched": False,
        "contacts": [],
        "knowledge": [],
        "timeline": [],
        "todos": [],
        "preventivi": [],
        "summary_lines": [],
    }
    if not words and not emails and not domains:
        return result

    # 1. Rubrica contatti
    rubrica_path = u_root / "archivi" / "rubrica_contatti.json"
    if rubrica_path.is_file():
        try:
            raw = json.loads(rubrica_path.read_text(encoding="utf-8"))
            entries = raw if isinstance(raw, list) else (raw.get("contatti") or raw.get("items") or raw.get("records") or [])
            for c in entries:
                if not isinstance(c, dict):
                    continue
                if c.get("attivo") is False:
                    continue
                blob = " ".join(
                    _flatten_values(c.get(k))
                    for k in ("nome_display", "ragione_sociale", "azienda", "nome", "cognome", "name", "email", "pec", "tag", "note")
                ).lower()
                if _blob_matches(blob, words, emails, domains):
                    em_val = c.get("email")
                    em_first = em_val[0] if isinstance(em_val, list) and em_val else (em_val if isinstance(em_val, str) else "")
                    label = str(c.get("nome_display") or c.get("ragione_sociale") or c.get("nome") or c.get("name") or em_first or "Contatto")
                    result["contacts"].append(label)
                    if len(result["contacts"]) >= 5:
                        break
        except Exception:
            pass

    # 2. Memory knowledge
    know_path = u_root / "memory" / "knowledge.json"
    if know_path.is_file():
        try:
            raw = json.loads(know_path.read_text(encoding="utf-8"))
            facts = raw if isinstance(raw, list) else (raw.get("facts") or raw.get("items") or [])
            for f in facts:
                if isinstance(f, dict):
                    st = str(f.get("status") or "active").strip().lower()
                    if st and st != "active":
                        continue
                    blob = " ".join(
                        _flatten_values(f.get(k))
                        for k in ("entity", "domain", "key", "value", "aliases", "fact", "text")
                    ).lower()
                    if _blob_matches(blob, words, emails, domains):
                        ent = str(f.get("entity") or "").strip()
                        key = str(f.get("key") or "").strip()
                        val = str(f.get("value") or "").strip()
                        base_txt = str(f.get("fact") or f.get("text") or "").strip()
                        if not base_txt:
                            base_txt = f"{ent or key}: {val}" if (ent or key) and val else (val or ent or key)
                        result["knowledge"].append(base_txt[:140])
                        if len(result["knowledge"]) >= 5:
                            break
                else:
                    blob = str(f).lower()
                    if _blob_matches(blob, words, emails, domains):
                        result["knowledge"].append(str(f)[:140])
                        if len(result["knowledge"]) >= 5:
                            break
        except Exception:
            pass

    # 3. Memory timeline
    tl_path = u_root / "memory" / "timeline.json"
    if tl_path.is_file():
        try:
            raw = json.loads(tl_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                entries = raw
            elif isinstance(raw, dict):
                entries = list(raw.get("daily") or raw.get("entries") or raw.get("items") or [])
                if isinstance(raw.get("weekly"), list):
                    entries.extend(raw["weekly"])
            else:
                entries = []
            for e in entries[-80:]:
                if isinstance(e, dict):
                    blob = " ".join(
                        _flatten_values(e.get(k))
                        for k in ("title", "summary", "entities", "domain", "notes")
                    ).lower()
                    if _blob_matches(blob, words, emails, domains):
                        txt = str(e.get("title") or e.get("summary") or "")[:140]
                        result["timeline"].append(txt)
                        if len(result["timeline"]) >= 5:
                            break
                else:
                    blob = str(e).lower()
                    if _blob_matches(blob, words, emails, domains):
                        result["timeline"].append(str(e)[:140])
                        if len(result["timeline"]) >= 5:
                            break
        except Exception:
            pass

    # 4. ToDo backlog
    todo_path = u_root / "data" / "todo_backlog.json"
    if todo_path.is_file():
        try:
            raw = json.loads(todo_path.read_text(encoding="utf-8"))
            for it in raw.get("items") or []:
                if not isinstance(it, dict) or it.get("status") == "done":
                    continue
                blob = f"{it.get('title', '')} {it.get('entity', '')} {it.get('notes', '')} {it.get('ref', '')}".lower()
                if _blob_matches(blob, words, emails, domains):
                    result["todos"].append(str(it.get("title") or it.get("id") or "ToDo")[:120])
                    if len(result["todos"]) >= 5:
                        break
        except Exception:
            pass

    # 5. Preventivi SQLite
    prev_db = u_root / "data" / "preventivi.sqlite"
    if prev_db.is_file():
        try:
            conn = sqlite3.connect(str(prev_db), timeout=3.0)
            conn.row_factory = sqlite3.Row
            try:
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                if "preventivi" in tables:
                    rows = conn.execute("SELECT * FROM preventivi ORDER BY rowid DESC LIMIT 100").fetchall()
                    for r in rows:
                        rd = dict(r)
                        blob = " ".join(
                            _flatten_values(rd.get(k))
                            for k in ("numero", "codice", "cliente_nome", "cliente", "cliente_email", "oggetto_richiesta")
                        ).lower()
                        if _blob_matches(blob, words, emails, domains):
                            lbl = str(rd.get("numero") or rd.get("codice") or rd.get("cliente_nome") or rd.get("cliente") or rd.get("id") or "Preventivo")
                            result["preventivi"].append(lbl)
                            if len(result["preventivi"]) >= 5:
                                break
            finally:
                conn.close()
        except Exception:
            pass

    summary_lines: List[str] = []
    if result["contacts"]:
        summary_lines.append("Rubrica: " + ", ".join(result["contacts"]))
    if result["todos"]:
        summary_lines.append("ToDo aperti: " + ", ".join(result["todos"]))
    if result["preventivi"]:
        summary_lines.append("Preventivi: " + ", ".join(result["preventivi"]))
    if result["knowledge"]:
        summary_lines.append("Memoria: " + " | ".join(result["knowledge"][:2]))
    if result["timeline"]:
        summary_lines.append("Cronologia recente: " + " | ".join(result["timeline"][:2]))

    result["summary_lines"] = summary_lines
    result["matched"] = bool(summary_lines)
    return result


class CalendarSensor(BaseSensor):
    sensor_name = "calendar"

    def __init__(
        self,
        user_root: Path,
        store: Any,
        cfg: Optional[Dict[str, Any]] = None,
        *,
        catchup_max_hours: int = 48,
        dry_run: bool = False,
        now_dt: Optional[datetime.datetime] = None,
        events_fetcher: Optional[Callable[[List[str], datetime.datetime, datetime.datetime], List[Dict[str, Any]]]] = None,
    ) -> None:
        self.user_root = Path(user_root).resolve()
        self.store = store
        self.cfg = dict(cfg or {})
        self.catchup_max_hours = max(1, int(catchup_max_hours or 48))
        self.dry_run = bool(dry_run)
        self._now_override = now_dt
        self._events_fetcher = events_fetcher

    def _fetch_events(self, now_dt: datetime.datetime) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        cal_ids = [str(c).strip() for c in (self.cfg.get("calendar_ids") or ["primary"]) if str(c).strip()]
        if not cal_ids:
            cal_ids = ["primary"]
        lookahead_days = max(2, int(self.cfg.get("conflict_lookahead_days") or 14))
        time_min = now_dt - datetime.timedelta(hours=2)
        time_max = now_dt + datetime.timedelta(days=lookahead_days)

        if self._events_fetcher is not None:
            try:
                return list(self._events_fetcher(cal_ids, time_min, time_max) or []), None
            except Exception as exc:
                return [], str(exc)

        try:
            import calendar_tool  # type: ignore
        except Exception as exc:
            return [], f"calendar_tool_unavailable: {exc}"

        list_fn = getattr(calendar_tool, "list_events", None)
        if not callable(list_fn):
            return [], "calendar_tool.list_events_missing"

        all_events: List[Dict[str, Any]] = []
        t_min_iso = (time_min if time_min.tzinfo else time_min.astimezone()).isoformat()
        t_max_iso = (time_max if time_max.tzinfo else time_max.astimezone()).isoformat()
        for cid in cal_ids:
            try:
                try:
                    res = list_fn(calendar_id=cid, time_min=t_min_iso, time_max=t_max_iso, max_results=200)
                except TypeError:
                    res = list_fn(calendar_id=cid, time_min=t_min_iso, time_max=t_max_iso)
                if isinstance(res, list):
                    all_events.extend(x for x in res if isinstance(x, dict))
                elif isinstance(res, dict) and isinstance(res.get("items"), list):
                    all_events.extend(x for x in res["items"] if isinstance(x, dict))
            except Exception as exc:
                return all_events, str(exc)
        return all_events, None

    def poll(self) -> Dict[str, Any]:
        now_dt = self._now_override or datetime.datetime.now()
        signals: List[RawSignal] = []
        events, fetch_err = self._fetch_events(now_dt)
        active_meeting = detect_active_meeting(events, now_dt)

        diagnostics: Dict[str, Any] = {
            "events_count": len(events),
            "active_meeting": active_meeting.get("summary") if isinstance(active_meeting, dict) else None,
            "fetch_error": fetch_err,
            "briefings": 0,
            "conflicts": 0,
            "ai_tags": 0,
        }

        pre_brief_enabled = bool(self.cfg.get("pre_meeting_briefing", False))
        lead_min = max(5, int(self.cfg.get("briefing_lead_minutes") or 45))
        only_known = bool(self.cfg.get("briefing_only_known_context", True))
        ignore_patterns = self.cfg.get("briefing_ignore_patterns") or []
        conflict_enabled = bool(self.cfg.get("conflict_alerts", True))
        ignore_diff_colors = bool(self.cfg.get("conflict_ignore_different_colors", True))
        ignore_preexisting_aligned = bool(self.cfg.get("conflict_ignore_preexisting_aligned", True))
        recent_hours = max(1, int(self.cfg.get("conflict_recent_hours") or 4))
        lookahead_days = max(2, int(self.cfg.get("conflict_lookahead_days") or 14))
        ai_tag_enabled = bool(self.cfg.get("ai_tag_enabled", True))

        seen_map: Dict[str, Tuple[str, str]] = {}
        if self.store is not None and hasattr(self.store, "get_seen_calendar_events"):
            try:
                seen_map = dict(self.store.get_seen_calendar_events() or {})
            except Exception:
                seen_map = {}
        has_baseline = bool(seen_map)

        timed_future: List[Tuple[datetime.datetime, datetime.datetime, Dict[str, Any], str, str, str, str]] = []

        for ev in events:
            if str(ev.get("status") or "").strip().lower() == "cancelled":
                continue
            times = _extract_event_times(ev, ref_tz=now_dt.tzinfo)
            if times is None:
                continue
            start_dt, end_dt = times
            ev_id = str(ev.get("id") or f"{ev.get('summary', '')}_{start_dt.isoformat()}")
            summary = str(ev.get("summary") or "Appuntamento").strip()
            start_iso = start_dt.strftime("%Y-%m-%dT%H:%M:%S")
            end_iso = end_dt.strftime("%Y-%m-%dT%H:%M:%S")
            color_key = _event_color_key(ev)

            if start_dt <= now_dt + datetime.timedelta(days=lookahead_days) and end_dt >= now_dt:
                timed_future.append((start_dt, end_dt, ev, ev_id, start_iso, end_iso, color_key))

            # 1. Pre-meeting briefing
            if pre_brief_enabled and not _matches_ignore_patterns(summary, ignore_patterns):
                win_start = now_dt - datetime.timedelta(minutes=5)
                win_end = now_dt + datetime.timedelta(minutes=lead_min)
                if win_start <= start_dt <= win_end:
                    ext_id = f"cal:brief:{ev_id}:{start_iso}"
                    if self.store is None or not self.store.has_event("calendar", "local", ext_id):
                        ctx = match_known_business_context(ev, self.user_root)
                        if not only_known or ctx.get("matched"):
                            ctx_text = "\n".join(ctx.get("summary_lines") or []) or "Nessun match locale specifico."
                            prompt = (
                                "MODALITA UTILIZZATORE — ESECUZIONE DIRETTA IMMEDIATA: esegui tutto direttamente senza "
                                "chiamare invoke_subagent e scrivi in italiano naturale senza gergo tecnico.\n"
                                f"Prepara un briefing pre-meeting conciso (event_id={{event_id}}) per "
                                f"'{summary}' alle {start_dt.strftime('%H:%M')}.\n"
                                f"Contesto business rilevato:\n{ctx_text}\n"
                                "Registra il risultato con: "
                                'python tools/watcher/backoffice_watcher.py complete-task --event-id {event_id} --summary "..." --json\n'
                                'SILENZIO NOTIFICA (OBBLIGATORIO): appena complete-task risponde "ok": true, NON scrivere '
                                "alcuna risposta testuale finale di chiusura (che farebbe suonare una doppia notifica "
                                "desktop da Antigravity). Chiama subito schedule(DurationSeconds=259200, Prompt='idle_cleanup') "
                                "e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): la notifica all'utente la invia già il Centro Notifiche e "
                                "questa chat di servizio verrà rimossa automaticamente."
                            )
                            signals.append(
                                RawSignal(
                                    source="calendar",
                                    account="local",
                                    external_id=ext_id,
                                    title=f"Briefing riunione: {summary}",
                                    subject=summary,
                                    body_snippet=ctx_text[:280],
                                    metadata={
                                        "action": "notify_and_wakeup",
                                        "trigger_type": "pre_meeting_briefing",
                                        "event_id": ev_id,
                                        "start_at": start_iso,
                                        "context": ctx,
                                        "rule_id": "calendar_pre_meeting_briefing",
                                        "rule_name": f"Briefing: {summary}",
                                        "notification_title": f"Briefing: {summary}",
                                        "prompt": prompt,
                                    },
                                )
                            )
                            diagnostics["briefings"] += 1

            # 3. [AI] / #ai tag
            if ai_tag_enabled and _AI_TAG_RE.search(summary):
                if start_dt <= now_dt + datetime.timedelta(minutes=10):
                    ext_id = f"cal:ai:{ev_id}:{start_iso}"
                    if self.store is None or not self.store.has_event("calendar", "local", ext_id):
                        delay_hours = max(0.0, (now_dt - start_dt).total_seconds() / 3600.0)
                        desc = str(ev.get("description") or "").strip()
                        ai_prompt = (
                            "MODALITA UTILIZZATORE — ESECUZIONE DIRETTA IMMEDIATA: esegui tutto direttamente senza "
                            "chiamare invoke_subagent e scrivi in italiano naturale senza gergo tecnico.\n"
                            f"Esegui l'attività taggata [AI] da Google Calendar (event_id={{event_id}}): "
                            f"'{summary}' ({start_iso}).\n"
                            f"Descrizione: {desc or 'nessuna'}\n"
                            "VINCOLO SAFE DRAFTS: mai inviare email/PEC o eseguire azioni irreversibili senza conferma.\n"
                            "Al termine esegui: "
                            'python tools/watcher/backoffice_watcher.py complete-task --event-id {event_id} --summary "..." --json\n'
                            'SILENZIO NOTIFICA (OBBLIGATORIO): appena complete-task risponde "ok": true, NON scrivere '
                            "alcuna risposta testuale finale di chiusura (che farebbe suonare una doppia notifica "
                            "desktop da Antigravity). Chiama subito schedule(DurationSeconds=259200, Prompt='idle_cleanup') "
                            "e, alla conferma del timer, chiudi il turno con il solo carattere `.` (senza spiegazioni): la notifica all'utente la invia già il Centro Notifiche e "
                            "questa chat di servizio verrà rimossa automaticamente."
                        )
                        if delay_hours > float(self.catchup_max_hours):
                            signals.append(
                                RawSignal(
                                    source="calendar",
                                    account="local",
                                    external_id=ext_id,
                                    title=f"Evento [AI] scaduto: {summary}",
                                    subject=summary,
                                    body_snippet=f"Previsto per {start_iso} (ritardo {delay_hours:.1f}h).",
                                    metadata={
                                        "action": "notify_only",
                                        "expired_catchup": True,
                                        "trigger_type": "ai_tag_expired",
                                        "event_id": ev_id,
                                        "start_at": start_iso,
                                        "rule_id": "calendar_ai_tag_expired",
                                        "rule_name": f"Evento [AI] scaduto: {summary}",
                                        "notification_title": f"Evento [AI] scaduto: {summary}",
                                        "prompt": ai_prompt,
                                    },
                                )
                            )
                        else:
                            signals.append(
                                RawSignal(
                                    source="calendar",
                                    account="local",
                                    external_id=ext_id,
                                    title=f"Attività Calendar [AI]: {summary}",
                                    subject=summary,
                                    body_snippet=desc[:240] or summary,
                                    metadata={
                                        "action": "notify_and_wakeup",
                                        "expired_catchup": False,
                                        "trigger_type": "ai_tag",
                                        "event_id": ev_id,
                                        "start_at": start_iso,
                                        "rule_id": "calendar_ai_tag",
                                        "rule_name": f"Attività [AI]: {summary}",
                                        "notification_title": f"Attività [AI]: {summary}",
                                        "prompt": ai_prompt,
                                    },
                                )
                            )
                        diagnostics["ai_tags"] += 1

        # 2. Conflict alerts (>= 5 min overlap, focus on newly inserted/moved same-color events)
        if conflict_enabled and len(timed_future) >= 2:
            recent_cutoff = now_dt - datetime.timedelta(hours=recent_hours)
            horizon_24h = now_dt + datetime.timedelta(hours=24)
            timed_future.sort(key=lambda x: x[0])

            def _event_change_flags(
                ev_obj: Dict[str, Any],
                ev_key: str,
                s_iso: str,
                e_iso: str,
                other_in_seen: bool,
            ) -> Tuple[bool, bool, bool, bool]:
                c_dt = _parse_event_timestamp(ev_obj.get("created"), ref_tz=now_dt.tzinfo)
                u_dt = _parse_event_timestamp(ev_obj.get("updated"), ref_tz=now_dt.tzinfo)
                has_ts = (c_dt is not None or u_dt is not None)
                ts_recent = (
                    (c_dt is not None and c_dt >= recent_cutoff)
                    or (u_dt is not None and u_dt >= recent_cutoff)
                )
                prev_span = seen_map.get(ev_key)
                in_seen = prev_span is not None
                moved = in_seen and prev_span != (s_iso, e_iso)
                is_new_or_moved = (
                    moved
                    or (has_ts and ts_recent)
                    or ((not has_ts) and has_baseline and (not in_seen) and other_in_seen)
                )
                return is_new_or_moved, has_ts, in_seen, moved

            for i in range(len(timed_future)):
                s1, e1, ev1, id1, s1_iso, e1_iso, ck1 = timed_future[i]
                for j in range(i + 1, len(timed_future)):
                    s2, e2, ev2, id2, s2_iso, e2_iso, ck2 = timed_future[j]
                    if s2 >= e1:
                        break
                    overlap_min = (min(e1, e2) - max(s1, s2)).total_seconds() / 60.0
                    if overlap_min < 5.0:
                        continue

                    # Regola 1: ignora sovrapposizioni tra eventi con colori diversi
                    if ignore_diff_colors and ck1 != ck2:
                        continue

                    in_seen_1 = id1 in seen_map
                    in_seen_2 = id2 in seen_map
                    new1, has_ts1, _, moved1 = _event_change_flags(ev1, id1, s1_iso, e1_iso, in_seen_2)
                    new2, has_ts2, _, moved2 = _event_change_flags(ev2, id2, s2_iso, e2_iso, in_seen_1)
                    either_new = new1 or new2
                    both_known_old = (
                        (has_ts1 and has_ts2 and not new1 and not new2)
                        or (in_seen_1 and in_seen_2 and not moved1 and not moved2)
                    )

                    # Regola 2: ignora impegni già presenti con inizio perfettamente allineato
                    if ignore_preexisting_aligned and s1 == s2 and not either_new:
                        continue

                    # Oltre le 24h notifica solo conflitti introdotti da un nuovo/spostato impegno
                    if s2 > horizon_24h and not either_new:
                        continue

                    # Se entrambi erano già presenti/vecchi e non spostati, non disturbare
                    if s1 != s2 and both_known_old and has_baseline:
                        continue

                    pair = sorted([id1, id2])
                    ext_id = f"cal:conflict:{pair[0]}:{pair[1]}:{s2.strftime('%Y-%m-%dT%H:%M')}"
                    if self.store is not None and self.store.has_event("calendar", "local", ext_id):
                        continue
                    sum1 = str(ev1.get("summary") or "Evento 1").strip()
                    sum2 = str(ev2.get("summary") or "Evento 2").strip()
                    when_txt = (
                        f"alle {s2.strftime('%H:%M')}"
                        if s2.date() == now_dt.date()
                        else f"il {s2.strftime('%d/%m')} alle {s2.strftime('%H:%M')}"
                    )
                    signals.append(
                        RawSignal(
                            source="calendar",
                            account="local",
                            external_id=ext_id,
                            title=f"Conflitto agenda: {sum1} / {sum2}",
                            subject=f"Conflitto {sum1} e {sum2}",
                            body_snippet=f"Sovrapposizione di {int(overlap_min)} min {when_txt}.",
                            metadata={
                                "action": "notify_only",
                                "trigger_type": "conflict_alert",
                                "overlap_minutes": int(overlap_min),
                                "rule_id": "calendar_conflict",
                                "rule_name": f"Conflitto agenda: {sum1} / {sum2}",
                                "notification_title": f"Conflitto agenda ({int(overlap_min)} min)",
                            },
                        )
                    )
                    diagnostics["conflicts"] += 1

        if (
            self.store is not None
            and not self.dry_run
            and fetch_err is None
            and hasattr(self.store, "upsert_seen_calendar_events")
            and timed_future
        ):
            try:
                self.store.upsert_seen_calendar_events(
                    [(ev_id, s_iso, e_iso, ck) for _, _, _, ev_id, s_iso, e_iso, ck in timed_future]
                )
            except Exception:
                pass

        return {"signals": signals, "diagnostics": diagnostics, "events": events}
