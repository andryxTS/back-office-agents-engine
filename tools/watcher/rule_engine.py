#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/rule_engine.py
----------------------------
Motore di filtro deterministico a 3 livelli (0 token LLM):
- Livello 0: scarto spam/newsletter/auto-risposte/noreply/blocklist.
- Livello 1: regole modulari componibili + filtri custom utente (watcher_rules.json).
- Livello 2: policy quiet hours, circuit breaker orario e coalescing.
"""

from __future__ import annotations

import copy
import datetime
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sensors.base import RawSignal

try:
    import spam_filters
except ImportError:
    from . import spam_filters

try:
    import spam_blacklist
except ImportError:
    from . import spam_blacklist


DEFAULT_WATCHER_RULES: Dict[str, Any] = {
    "schema_version": "1.0",
    "poll_interval_seconds": 300,
    "max_wakeups_per_hour": 6,
    "coalesce_batch_wakeup": True,
    "doubtful_triage": {
        "enabled": True,
        "interval_minutes": 120,
    },
    "memory_digest": {
        "enabled": True,
        "run_on_startup": True,
        "daily_times": ["13:15"],
        "interval_minutes": 0,
        "min_idle_minutes": 20,
        "lookback_days": 7,
        "daily_rollup_hour": 19,
        "model": "flash",
        "max_sessions_per_batch": 10,
        "allowed_project_ids": [],
        "enabled_since": "",
        "max_consecutive_failures": 2,
        "failure_cooldown_minutes": 360,
        "git_autosync": False,
    },
    "auto_procedures": {
        "enabled": True,
        "trigger_threshold": 2,
        "builder_model": "pro",
        "max_builds_per_day": 2,
    },
    "auto_optimizer": {
        "enabled": True,
        "interval_hours": 72,
        "preferred_hour_start": 9,
        "preferred_hour_end": 20,
        "model": "orchestrator",
        "maintainer_model": "orchestrator",
        "client_model": "neon_medium",
        "scan_limit": 40,
        "min_friction_score": 5,
        "max_proposals_per_run": 3,
        "max_consecutive_failures": 2,
        "failure_cooldown_minutes": 720,
        "auto_publish_green_lane": True,
    },
    "quiet_hours": {
        "enabled": False,
        "start": "21:00",
        "end": "07:30",
    },
    "presence": {
        "ttl_sec": 600,
        "heartbeat_sec": 240,
        "local_email_paused": False,
    },
    "scadenziario": {
        "enabled": False,
        "sources_path": "",
        "rules_path": "",
        "out_dir": "",
        "sync_todo": False,
    },
    "proactive": {
        "preset": "assistant",
        "model": "flash",
        "catchup_max_hours": 48,
        "max_proactive_toasts_per_day": 20,
        "toast_snooze_minutes": 10,
        "time_slots": {
            "morning": "08:30",
            "afternoon": "14:30",
            "evening": "18:30",
        },
        "scheduled_tasks": {
            "enabled": True,
            "poll_seconds": 60,
            "remote_telegram_fallback": True,
        },
        "calendar": {
            "enabled": True,
            "calendar_ids": ["primary"],
            "poll_minutes": 15,
            "meeting_aware_dnd": True,
            "pre_meeting_briefing": False,
            "briefing_lead_minutes": 45,
            "briefing_only_known_context": True,
            "briefing_ignore_patterns": [],
            "conflict_alerts": True,
            "conflict_ignore_different_colors": True,
            "conflict_ignore_preexisting_aligned": True,
            "conflict_recent_hours": 4,
            "conflict_lookahead_days": 14,
            "ai_tag_enabled": True,
        },
        "daily_digest": {
            "enabled": False,
            "time": "08:45",
            "include_calendar": True,
            "include_todos": True,
            "include_open_loops": True,
        },
        "stale_followups": {
            "enabled": False,
            "stale_days": 5,
            "prepare_draft": True,
            "check_time": "10:00",
        },
    },
    "email": {
        "account": None,
        "accounts": [],
        "folder": "INBOX",
        "max_fetch_per_poll": 25,
        "check_imap_in_reply_to": True,
        "ignore_noreply": True,
        "ignore_auto_submitted": True,
        "ignore_list_unsubscribe": True,
        "block_cold_outreach": True,
        "discard_foreign_non_rubrica": True,
        "expected_languages": ["it"],
        "own_domains": [],
        "blacklist_senders": [],
        "check_server_spam_headers": True,
        "block_esp_bulk_headers": True,
        "block_failed_auth_headers": True,
        "suspicious_cold_tlds": [
            ".online",
            ".xyz",
            ".site",
            ".click",
            ".top",
            ".buzz",
            ".icu",
            ".work",
            ".digital",
            ".agency",
        ],
        "online_spam_filters": {
            "enabled": True,
            "spamhaus_dbl_enabled": True,
            "rdap_domain_age_enabled": True,
            "rdap_min_age_days": 45,
            "postmark_spamcheck_enabled": True,
            "postmark_score_threshold": 4.5,
            "timeout_seconds": 5.0,
        },
        "default_non_matching_action": "triage_queue",
    },
    "wakeup": {
        "preferred_backend": "auto",
        "model": "flash",
        "interactive_model": "gemini-4-neon-low",
        "project": "",
    },
    "rules": [
        {
            "id": "richiesta_preventivo",
            "name": "Richiesta di Preventivo / Offerta",
            "enabled": False,
            "priority": 10,
            "source": "email",
            "action": "notify_and_wakeup",
            "match": {
                "any_keywords": [
                    "preventivo",
                    "quotazione",
                    "offerta economica",
                    "stima costi",
                    "quanto costa",
                    "listino",
                    "pro-forma",
                    "proforma",
                ],
                "min_keyword_hits": 1,
            },
            "prompt_template": (
                "Leggi Skills/SKILL_PREVENTIVI_COWORKING.md e elabora la richiesta di preventivo "
                "rilevata dal watcher ({sender} — '{subject}', account={account}, uid={uid}, "
                "source_path={source_path}). Prepara specchietto, Pro-Forma PDF e bozza sicura "
                "(MAI inviare senza conferma)."
            ),
        },
        {
            "id": "vip_rubrica",
            "name": "Email da Contatto in Rubrica",
            "enabled": True,
            "priority": 20,
            "source": "email",
            "action": "notify_only",
            "match": {
                "in_rubrica": True,
            },
            "prompt_template": (
                "Leggi Skills/SKILL_EMAIL_COWORKING.md e riepiloga l'email ricevuta dal contatto "
                "in rubrica {sender} ('{subject}', uid={uid})."
            ),
        },
    ],
}

PROACTIVE_PRESETS: Dict[str, Dict[str, Any]] = {
    "silent": {
        "scheduled_tasks": {"enabled": False},
        "calendar": {
            "enabled": False,
            "meeting_aware_dnd": False,
            "pre_meeting_briefing": False,
            "conflict_alerts": False,
            "ai_tag_enabled": False,
        },
        "daily_digest": {"enabled": False},
        "stale_followups": {"enabled": False},
    },
    "essential": {
        "scheduled_tasks": {"enabled": True},
        "calendar": {
            "enabled": True,
            "meeting_aware_dnd": True,
            "pre_meeting_briefing": False,
            "conflict_alerts": True,
            "ai_tag_enabled": True,
        },
        "daily_digest": {"enabled": False},
        "stale_followups": {"enabled": False},
    },
    "assistant": {
        "scheduled_tasks": {"enabled": True},
        "calendar": {
            "enabled": True,
            "meeting_aware_dnd": True,
            "pre_meeting_briefing": False,
            "conflict_alerts": True,
            "ai_tag_enabled": True,
        },
        "daily_digest": {"enabled": False},
        "stale_followups": {"enabled": False},
    },
    "full": {
        "scheduled_tasks": {"enabled": True},
        "calendar": {
            "enabled": True,
            "meeting_aware_dnd": True,
            "pre_meeting_briefing": True,
            "conflict_alerts": True,
            "ai_tag_enabled": True,
        },
        "daily_digest": {"enabled": True},
        "stale_followups": {"enabled": True},
    },
}

_PROACTIVE_SUBDICTS = (
    "time_slots",
    "scheduled_tasks",
    "calendar",
    "daily_digest",
    "stale_followups",
)


def _deep_merge_proactive(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    res = copy.deepcopy(base)
    if not isinstance(override, dict):
        return res
    for pk, pv in override.items():
        if pk in _PROACTIVE_SUBDICTS and isinstance(pv, dict):
            sub = copy.deepcopy(res.get(pk) or {})
            sub.update({sk: sv for sk, sv in pv.items() if sv is not None})
            res[pk] = sub
        elif pv is not None:
            res[pk] = pv
    return res


def apply_proactive_preset(current_proactive: Dict[str, Any], preset_name: str) -> Dict[str, Any]:
    """Applica un preset proattivo preservando time_slots personalizzati e toast_snooze_minutes."""
    merged = _deep_merge_proactive(DEFAULT_WATCHER_RULES["proactive"], current_proactive)
    clean_preset = str(preset_name or "").strip().lower()
    if clean_preset not in PROACTIVE_PRESETS:
        return merged
    preserved_slots = copy.deepcopy(merged.get("time_slots") or DEFAULT_WATCHER_RULES["proactive"]["time_slots"])
    preserved_snooze = merged.get("toast_snooze_minutes", DEFAULT_WATCHER_RULES["proactive"]["toast_snooze_minutes"])
    applied = _deep_merge_proactive(merged, PROACTIVE_PRESETS[clean_preset])
    applied["preset"] = clean_preset
    applied["time_slots"] = preserved_slots
    applied["toast_snooze_minutes"] = preserved_snooze
    return applied


CUSTOM_RULES_FILENAME = "watcher_custom_rules.json"

_NOREPLY_RE = re.compile(
    r"(?:^|[.<_+-])(no-?reply|donotreply|mailer-daemon|postmaster|bounce|notifications?@)",
    re.IGNORECASE,
)

_BOUNCE_RE = re.compile(
    r"(?:^|[.<_+-])(mailer-daemon|postmaster|bounce)",
    re.IGNORECASE,
)

_NOREPLY_ONLY_RE = re.compile(
    r"(?:^|[.<_+-])(no-?reply|donotreply|notifications?@)",
    re.IGNORECASE,
)

_ESIGN_AUTOMATED_SENDERS_RE = re.compile(
    r"(?:^|[<\s])(?:service|info|sign|no-?reply|notifications?|documents?)@"
    r"(?:[a-z0-9-]+\.)*(?:betrsign\.com|docusign\.(?:net|com)|yousign\.com|hellosign\.com|dropboxsign\.com|pandadoc\.com|adobesign\.com|namirial\.com)\b",
    re.IGNORECASE,
)

_AUTOMATED_NOREPLY_BODY_RE = re.compile(
    r"(?:"
    r"questo\s+[eè]\s+un\s+messaggio\s+automatico|"
    r"messaggio\s+generato\s+automaticamente|"
    r"non\s+rispondere\s+a\s+questa\s+e-?mail|"
    r"si\s+prega\s+di\s+non\s+rispondere|"
    r"this\s+is\s+an\s+automated\s+(?:message|email)|"
    r"automatically\s+generated\s+(?:message|email)|"
    r"please\s+do\s+not\s+reply|"
    r"do\s+not\s+reply\s+to\s+this\s+(?:message|email)|"
    r"automatische\s+nachricht|"
    r"bitte\s+antworten\s+sie\s+nicht|"
    r"message\s+automatique|"
    r"ne\s+pas\s+r[eé]pondre|"
    r"mensaje\s+autom[aá]tico|"
    r"no\s+responda\s+a\s+este\s+(?:mensaje|correo)|"
    r"to\s+je\s+samodejno\s+sporo[cč]ilo|"
    r"zato\s+prosimo,\s+da\s+nanj\s+ne\s+odgovarjate"
    r")",
    re.IGNORECASE,
)

_CLEAR_QUOTE_KW_RE = re.compile(
    r"\b(preventivo|quotazione|offerta economica|stima costi|quanto costa|listino|pro-?forma)\b",
    re.IGNORECASE,
)

_COLD_OUTREACH_STRONG_RE = re.compile(
    r"(?:"
    r"facebook\s+(?:and|&)\s+instagram\s+ads|google\s+ads|meta\s+ads|tiktok\s+ads|"
    r"website\s+enquir(?:y|ies)|website\s+inquir(?:y|ies)|"
    r"marketing\s+question\s+for|digital\s+marketing|seo\s+services?|link\s+building|guest\s+post|backlinks?|"
    r"boost\s+your\s+traffic|first\s+page\s+of\s+google|redesign\s+your\s+website|lead\s+generation|"
    r"would\s+you\s+be\s+happy\s+to\s+talk|book\s+a\s+quick\s+call|hop\s+on\s+a\s+quick\s+call|"
    r"offshore\s+developers?|cold\s+outreach|increase\s+(?:your|more)\s+(?:sales|leads|traffic)"
    r")",
    re.IGNORECASE,
)

_COLD_OUTREACH_SOFT_RE = re.compile(
    r"\b(seo|marketing|ads|enquiries|inquiries|traffic|roi|outreach|opt-?out|unsubscribe|briefly|agency|ranking)\b",
    re.IGNORECASE,
)

_ITALIAN_COLD_OUTREACH_RE = re.compile(
    r"(?:"
    r"chiedo\s+(?:rispettosamente\s+)?(?:l['’])?autorizzazione\s+per\s+(?:poterle|potervi|poterti|poter)\s+inviare\s+(?:un\s+)?(?:preventivo|offerta|proposta|materiale|informazioni)|"
    r"se\s+ho\s+il\s+permesso\s+di\s+inviar(?:lo|la|le|vi)\s+mi\s+risponda\s+[\"'«]?\s*s[iì]\s*[\"'»]?|"
    r"mi\s+risponda\s+[\"'«]?\s*s[iì]\s*[\"'»]?\s+a\s+questo\s+messaggio|"
    r"elaborazione\s+buste\s+paga\s+a\s+\d+\s*(?:euro|€)\s*a\s+cedolino|"
    r"le\s+scriviamo\s+per\s+propor(?:le|vi)\s+(?:il\s+nostro|un\s+nostro)\s+servizio"
    r")",
    re.IGNORECASE,
)

_EN_STOP_RE = re.compile(
    r"\b(hi|hello|dear|team|we|our|with|for|the|and|your|over|next|months|would|you|happy|talk|briefly|"
    r"best|regards|kind|wanted|ask|more|if|so|working|grow|business|help|more|bring|bringing)\b",
    re.IGNORECASE,
)

_IT_STOP_RE = re.compile(
    r"\b(buongiorno|buonasera|salve|gentile|spettabile|egregio|grazie|vorrei|vorremmo|siamo|nostro|nostra|"
    r"vostro|vostra|per|con|della|delle|degli|preventivo|informazioni|richiesta|allegato|cordiali|saluti|"
    r"azienda|ufficio|prezzo|costi|offerta|chiamata|lavoro|servizi|collaborazione)\b",
    re.IGNORECASE,
)

_ESP_BULK_HEADERS = frozenset(
    {
        "feedback-id",
        "x-campaign",
        "x-campaign-id",
        "x-campaignid",
        "x-mc-user",
        "x-mailchimp-id",
        "x-mailgun-sid",
        "x-sg-eid",
        "x-sendgrid-id",
        "x-hubspot-mid",
        "x-sib-id",
        "x-brevo-id",
        "x-instantly-id",
        "x-smartlead-id",
        "x-lemlist-id",
        "x-ses-outgoing",
    }
)

_AUTH_FAIL_RE = re.compile(r"\b(?:spf|dkim|dmarc)\s*=\s*fail\b", re.IGNORECASE)
_SPAM_SCORE_RE = re.compile(r"\b(?:score|hits)\s*=\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)
_SPAM_STARS_RE = re.compile(r"\*{5,}")


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            shutil.copy2(path, Path(f"{path}.bak"))
        except OSError:
            pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _now_iso() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def get_custom_rules_path(rules_path: Path) -> Path:
    return Path(rules_path).parent / CUSTOM_RULES_FILENAME


def load_custom_rules_file(custom_path: Path) -> Dict[str, Any]:
    data: Dict[str, Any] = {"schema_version": "1.0", "rules": []}
    if custom_path.is_file():
        try:
            raw = json.loads(custom_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data["schema_version"] = str(raw.get("schema_version") or "1.0")
                if isinstance(raw.get("rules"), list):
                    data["rules"] = [r for r in raw["rules"] if isinstance(r, dict)]
            elif isinstance(raw, list):
                data["rules"] = [r for r in raw if isinstance(r, dict)]
        except Exception:
            pass
    return data


def _is_rule_expired(rule: Dict[str, Any], today: Optional[datetime.date] = None) -> bool:
    exp_raw = str(rule.get("expires_at") or "").strip()
    if not exp_raw:
        return False
    ref_day = today or datetime.date.today()
    try:
        exp_date = datetime.date.fromisoformat(exp_raw[:10])
        return ref_day > exp_date
    except ValueError:
        return False


def _normalize_rule(rule: Dict[str, Any], default_origin: str) -> Dict[str, Any]:
    r = copy.deepcopy(rule)
    origin = str(r.get("origin") or default_origin).strip().lower()
    mode = str(r.get("mode") or "recurring").strip().lower()
    if mode not in ("one_shot", "recurring"):
        mode = "recurring"
    r["origin"] = origin
    r["mode"] = mode
    if origin == "custom":
        r.setdefault("bypass_automated_filters", True)
        r.setdefault("on_match", "delete" if mode == "one_shot" else "keep")
        if mode == "one_shot" and not r.get("max_matches"):
            r["max_matches"] = 1
    else:
        r.setdefault("bypass_automated_filters", False)
    return r


def _load_raw_system_config(rules_path: Path) -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_WATCHER_RULES)
    if rules_path.is_file():
        try:
            raw = json.loads(rules_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k == "proactive" and isinstance(v, dict):
                        cfg["proactive"] = _deep_merge_proactive(cfg["proactive"], v)
                    elif k in ("quiet_hours", "email", "wakeup", "doubtful_triage", "memory_digest", "auto_procedures", "auto_optimizer", "presence", "scadenziario") and isinstance(v, dict):
                        if k == "email" and isinstance(v.get("online_spam_filters"), dict):
                            merged_online = dict(cfg["email"].get("online_spam_filters") or {})
                            merged_online.update(v["online_spam_filters"])
                            email_copy = dict(v)
                            email_copy["online_spam_filters"] = merged_online
                            cfg[k].update(email_copy)
                        else:
                            cfg[k].update(v)
                    elif v is not None:
                        cfg[k] = v
        except Exception:
            pass
    return cfg


def load_watcher_rules(rules_path: Path) -> Dict[str, Any]:
    cfg = _load_raw_system_config(rules_path)
    sys_rules = [_normalize_rule(r, "system") for r in (cfg.get("rules") or []) if isinstance(r, dict)]

    custom_path = get_custom_rules_path(rules_path)
    custom_data = load_custom_rules_file(custom_path)
    custom_rules = [_normalize_rule(r, "custom") for r in (custom_data.get("rules") or [])]

    by_id: Dict[str, Dict[str, Any]] = {}
    ordered_ids: List[str] = []
    for r in sys_rules:
        rid = str(r.get("id") or "")
        if rid not in by_id:
            ordered_ids.append(rid)
        by_id[rid] = r
    for r in custom_rules:
        rid = str(r.get("id") or "")
        if rid not in by_id:
            ordered_ids.append(rid)
        by_id[rid] = r

    cfg["rules"] = [by_id[rid] for rid in ordered_ids]
    cfg["custom_rules_path"] = str(custom_path)
    blk_path = Path(rules_path).parent / spam_blacklist.EMAIL_BLACKLIST_FILENAME
    cfg["email_blacklist_path"] = str(blk_path)
    cfg["email_blacklist"] = spam_blacklist.load_blacklist_data(blk_path)
    return cfg


def is_absolute_discard(
    signal: RawSignal,
    email_cfg: Dict[str, Any],
    blacklist_data: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Step A1: scarto assoluto (blocklist, già risposta, header spam server, bounce tecnici)."""
    headers_low = {str(k).lower(): str(v).strip() for k, v in (signal.headers or {}).items()}
    sender_low = (signal.sender or "").strip().lower()

    if email_cfg.get("ignore_noreply", True) and sender_low:
        if _BOUNCE_RE.search(sender_low):
            return "noreply-sender"

    is_wl = spam_blacklist.is_whitelisted(sender_low, blacklist_data) if blacklist_data else False
    if not is_wl and not signal.in_rubrica:
        blk_hit = spam_blacklist.match_blacklist(
            sender_low,
            blacklist_data,
            email_cfg.get("blacklist_senders") or [],
        )
        if blk_hit:
            return f"blacklist:{blk_hit.get('pattern') or ''}"

    if signal.already_handled_imap:
        return "already-replied-or-drafted-imap"

    if email_cfg.get("check_server_spam_headers", True) and not signal.in_rubrica and not is_wl:
        spam_flag = headers_low.get("x-spam-flag", "").strip().lower()
        if spam_flag in ("yes", "true", "1"):
            return "server-spam-flag"
        spam_status = headers_low.get("x-spam-status", "").strip()
        if spam_status:
            if spam_status.lower().startswith("yes"):
                return "server-spam-status"
            m_score = _SPAM_SCORE_RE.search(spam_status)
            if m_score and float(m_score.group(1)) >= 4.5:
                return f"server-spam-score:{m_score.group(1)}"
        spam_level = headers_low.get("x-spam-level", "").strip()
        if spam_level and _SPAM_STARS_RE.search(spam_level):
            return "server-spam-level"

    return None


def is_automated_discard(signal: RawSignal, email_cfg: Dict[str, Any]) -> Optional[str]:
    """Step A2: mittenti automatici/newsletter (auto-submitted, list-unsubscribe, noreply)."""
    headers_low = {str(k).lower(): str(v).strip() for k, v in (signal.headers or {}).items()}
    sender_low = (signal.sender or "").strip().lower()

    if email_cfg.get("ignore_auto_submitted", True):
        auto_sub = headers_low.get("auto-submitted", "").lower()
        if auto_sub and auto_sub != "no":
            return f"auto-submitted:{auto_sub}"
        prec = headers_low.get("precedence", "").lower()
        if prec in ("bulk", "list", "junk", "auto_reply"):
            return f"precedence:{prec}"

    if email_cfg.get("ignore_list_unsubscribe", True):
        if headers_low.get("list-unsubscribe"):
            return "list-unsubscribe"

    if email_cfg.get("ignore_noreply", True) and sender_low:
        if _NOREPLY_ONLY_RE.search(sender_low):
            return "noreply-sender"

    if (email_cfg.get("ignore_auto_submitted", True) or email_cfg.get("ignore_noreply", True)) and not signal.in_rubrica:
        combined_quote_check = f"{signal.subject or ''}\n{signal.body_snippet or ''}"
        if not _CLEAR_QUOTE_KW_RE.search(combined_quote_check):
            if sender_low and _ESIGN_AUTOMATED_SENDERS_RE.search(sender_low):
                return "automated-esign-portal"
            if _AUTOMATED_NOREPLY_BODY_RE.search(str(signal.body_snippet or "")):
                return "automated-noreply-body"

    return None


def is_hard_discard(signal: RawSignal, email_cfg: Dict[str, Any]) -> Optional[str]:
    """Step A: scarto istantaneo deterministico (newsletter, noreply, blocklist, header spam server)."""
    return is_automated_discard(signal, email_cfg) or is_absolute_discard(signal, email_cfg)


def is_soft_spam_discard(signal: RawSignal, email_cfg: Dict[str, Any]) -> Optional[str]:
    """Step C (0ms): euristiche su header ESP/bulk, auth fail, TLD sospetti e cold-outreach.

    Eseguito DOPO il matching delle regole forti (Step B) e solo per mittenti esterni
    non in rubrica senza keyword chiare di richiesta preventivo.
    """
    if signal.in_rubrica:
        return None

    headers_low = {str(k).lower(): str(v).strip() for k, v in (signal.headers or {}).items()}
    sender_low = (signal.sender or "").strip().lower()
    subj = str(signal.subject or "")
    body = str(signal.body_snippet or "")
    combined = f"{subj}\n{body}"

    if _CLEAR_QUOTE_KW_RE.search(combined):
        return None

    if email_cfg.get("block_esp_bulk_headers", True):
        for hdr in headers_low:
            if hdr in _ESP_BULK_HEADERS and headers_low.get(hdr):
                return f"esp-bulk-header:{hdr}"

    if email_cfg.get("block_failed_auth_headers", True):
        auth_val = f"{headers_low.get('authentication-results', '')} {headers_low.get('received-spf', '')}"
        if auth_val.strip() and _AUTH_FAIL_RE.search(auth_val):
            return "auth-failed-header"

    sender_dom = spam_filters.extract_sender_domain(sender_low)
    suspicious_tlds = [
        str(t).strip().lower()
        for t in (email_cfg.get("suspicious_cold_tlds") or [])
        if str(t).strip()
    ]
    if sender_dom and suspicious_tlds:
        for tld in suspicious_tlds:
            norm_tld = tld if tld.startswith(".") else f".{tld}"
            if sender_dom.endswith(norm_tld):
                return f"suspicious-cold-tld:{norm_tld}"

    if email_cfg.get("block_cold_outreach", True):
        if _COLD_OUTREACH_STRONG_RE.search(combined):
            return "cold_outreach_spam"
        soft_hits = {m.group(1).lower() for m in _COLD_OUTREACH_SOFT_RE.finditer(combined)}
        if len(soft_hits) >= 2:
            return "cold_outreach_spam"

    own_domains = [str(d).strip().lower().lstrip("@") for d in (email_cfg.get("own_domains") or []) if str(d).strip()]
    to_hdr = headers_low.get("to", "") + " " + headers_low.get("delivered-to", "")
    for m_dom in re.finditer(r"@([a-z0-9.-]+\.[a-z]{2,})", to_hdr.lower()):
        dom = m_dom.group(1)
        if dom not in ("gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "libero.it", "virgilio.it", "pec.it"):
            if dom not in own_domains:
                own_domains.append(dom)

    combined_low = combined.lower()
    references_own_site = any(d in combined_low and sender_dom != d for d in own_domains)

    en_hits = len(set(m.group(1).lower() for m in _EN_STOP_RE.finditer(combined)))
    it_hits = len(set(m.group(1).lower() for m in _IT_STOP_RE.finditer(combined)))

    if references_own_site and (en_hits >= 2 or _COLD_OUTREACH_SOFT_RE.search(combined) or "question" in combined_low):
        return "own_domain_cold_pitch"

    expected_langs = [str(x).strip().lower() for x in (email_cfg.get("expected_languages") or ["it"])]
    if email_cfg.get("discard_foreign_non_rubrica", True) and "it" in expected_langs:
        if (en_hits >= 4 and it_hits == 0) or (en_hits >= 6 and en_hits >= it_hits * 3):
            return "foreign_language_spam"

    return None


def is_level0_discard(signal: RawSignal, email_cfg: Dict[str, Any]) -> Optional[str]:
    """Compatibilita': esegue sia lo scarto hard (Step A) sia le euristiche soft (Step C)."""
    return is_hard_discard(signal, email_cfg) or is_soft_spam_discard(signal, email_cfg)


def _match_rule_scored(signal: RawSignal, rule: Dict[str, Any]) -> Tuple[bool, List[str], int, int]:
    """Valuta una regola e restituisce (matched, reasons, specificity_score, hit_count)."""
    if not rule.get("enabled", True):
        return False, [], 0, 0
    if _is_rule_expired(rule):
        return False, [], 0, 0
    rule_source = str(rule.get("source") or "email").lower()
    sig_source = str(signal.source or "").lower()
    if rule_source not in ("*", "any", sig_source):
        if not (rule_source == "email" and sig_source == "pec"):
            return False, [], 0, 0

    cond = rule.get("match") or {}
    if not cond:
        return False, [], 0, 0

    match_accounts = [str(a).strip().lower() for a in (cond.get("accounts") or []) if str(a).strip()]
    if match_accounts:
        sig_acc = str(signal.account or "").strip().lower()
        sig_acc_email = str((signal.metadata or {}).get("account_email") or "").strip().lower()
        if sig_acc not in match_accounts and sig_acc_email not in match_accounts:
            return False, [], 0, 0

    sender_low = (signal.sender or "").lower()
    sender_blob = f"{(signal.sender_name or '').lower()} {sender_low}".strip()
    subj_low = (signal.subject or "").lower()
    body_low = (signal.body_snippet or "").lower()
    att_names = [
        str(a.get("filename") or "").lower()
        for a in (signal.attachments or [])
        if isinstance(a, dict) and str(a.get("filename") or "").strip()
    ]
    att_names_low = " ".join(att_names)
    combined = f"{subj_low}\n{body_low}\n{att_names_low}"
    text_no_att = f"{subj_low}\n{body_low}"
    reasons: List[str] = []
    specificity_score = 0
    hit_count = 0
    matched_cond_types = 0

    excl_kws = [str(k).strip().lower() for k in (cond.get("exclude_keywords") or []) if str(k).strip()]
    if excl_kws:
        if any(k in combined for k in excl_kws):
            return False, [], 0, 0

    from_contains = [str(x).strip().lower() for x in (cond.get("from_contains") or []) if str(x).strip()]
    if from_contains:
        from_hits = [x for x in from_contains if x in sender_blob]
        if not from_hits:
            return False, [], 0, 0
        reasons.append(f"from:{from_hits[0]}")
        specificity_score += 40 * len(from_hits)
        hit_count += len(from_hits)
        matched_cond_types += 1

    from_domains = [str(x).strip().lower().lstrip("@") for x in (cond.get("from_domains") or []) if str(x).strip()]
    if from_domains:
        domain = sender_low.split("@", 1)[1] if "@" in sender_low else ""
        if not any(domain == d or domain.endswith("." + d) for d in from_domains):
            return False, [], 0, 0
        reasons.append(f"domain:{domain}")
        specificity_score += 35
        hit_count += 1
        matched_cond_types += 1

    if cond.get("in_rubrica") is True and not signal.in_rubrica:
        return False, [], 0, 0
    if cond.get("in_rubrica") is True:
        reasons.append("in_rubrica")
        specificity_score += 5
        hit_count += 1
        matched_cond_types += 1

    req_roles = [str(r).strip().lower() for r in (cond.get("in_rubrica_roles") or []) if str(r).strip()]
    if req_roles:
        sig_roles = {r.lower() for r in (signal.rubrica_roles or [])}
        if not sig_roles.intersection(req_roles):
            return False, [], 0, 0
        reasons.append("rubrica_role")
        specificity_score += 15
        hit_count += 1
        matched_cond_types += 1

    if cond.get("has_attachments") is True and not signal.attachments:
        return False, [], 0, 0
    if cond.get("has_attachments") is True:
        reasons.append("has_attachments")
        specificity_score += 10
        hit_count += 1
        matched_cond_types += 1

    att_kws = [str(k).strip().lower() for k in (cond.get("attachment_keywords") or []) if str(k).strip()]
    if att_kws:
        att_hits = [k for k in att_kws if any(k in fn for fn in att_names)]
        if not att_hits:
            return False, [], 0, 0
        reasons.extend(f"att:{h}" for h in att_hits[:3])
        specificity_score += 30 * len(att_hits)
        hit_count += len(att_hits)
        matched_cond_types += 1

    subj_kws = [str(k).strip().lower() for k in (cond.get("subject_keywords") or []) if str(k).strip()]
    if subj_kws:
        hits = [k for k in subj_kws if k in subj_low]
        if not hits:
            return False, [], 0, 0
        reasons.extend(f"subj:{h}" for h in hits[:3])
        specificity_score += 25 * len(hits)
        hit_count += len(hits)
        matched_cond_types += 1

    body_kws = [str(k).strip().lower() for k in (cond.get("body_keywords") or []) if str(k).strip()]
    if body_kws:
        hits = [k for k in body_kws if k in body_low]
        if not hits:
            return False, [], 0, 0
        reasons.extend(f"body:{h}" for h in hits[:3])
        specificity_score += 15 * len(hits)
        hit_count += len(hits)
        matched_cond_types += 1

    all_kws = [x for x in (cond.get("all_keywords") or []) if str(x).strip()]
    if all_kws:
        matched_groups = 0
        for group_raw in all_kws:
            if isinstance(group_raw, (list, tuple)):
                alts = [str(a).strip().lower() for a in group_raw if str(a).strip()]
            else:
                alts = [a.strip().lower() for a in str(group_raw).split("|") if a.strip()]
            if not alts:
                continue
            hit = next((a for a in alts if a in combined), None)
            if not hit:
                return False, [], 0, 0
            reasons.append(f"all:{hit}")
            matched_groups += 1
        if matched_groups:
            specificity_score += 25 * matched_groups
            hit_count += matched_groups
            matched_cond_types += 1

    any_kws = [str(k).strip().lower() for k in (cond.get("any_keywords") or []) if str(k).strip()]
    if any_kws:
        min_hits = int(cond.get("min_keyword_hits") or 1)
        hits = [k for k in any_kws if k in combined]
        if len(hits) < min_hits:
            return False, [], 0, 0
        reasons.extend(f"kw:{h}" for h in hits[:4])
        for k in hits:
            kw_score = 10 + min(len(k), 25)
            kw_score += 15 * max(0, len(k.split()) - 1)
            if k in subj_low:
                kw_score += 20
            if k in att_names_low:
                kw_score += 15
            if k in body_low:
                kw_score += 5
            if re.search(rf"\b{re.escape(k)}\b", text_no_att):
                kw_score += 8
            specificity_score += kw_score
        hit_count += len(hits)
        matched_cond_types += 1

    regex_list = [str(r) for r in (cond.get("regex_any") or []) if str(r).strip()]
    if regex_list:
        matched_rx = False
        for rx in regex_list:
            if re.search(rx, combined, re.IGNORECASE):
                matched_rx = True
                reasons.append(f"regex:{rx[:24]}")
                break
        if not matched_rx:
            return False, [], 0, 0
        specificity_score += 20
        hit_count += 1
        matched_cond_types += 1

    if not reasons:
        return False, [], 0, 0

    if matched_cond_types > 1:
        specificity_score += 10 * (matched_cond_types - 1)
    if str(rule.get("mode") or "").strip().lower() == "one_shot":
        specificity_score += 5

    return True, reasons, specificity_score, hit_count


def _match_rule(signal: RawSignal, rule: Dict[str, Any]) -> Tuple[bool, List[str]]:
    matched, reasons, _, _ = _match_rule_scored(signal, rule)
    return matched, reasons


def _select_best_matching_rule(
    signal: RawSignal,
    rules: List[Dict[str, Any]],
    require_bypass_automated: bool = False,
) -> Optional[Tuple[Dict[str, Any], List[str], int, int]]:
    """Seleziona la regola migliore tra tutte quelle che fanno match su (priority, -specificity, -hits, orig_index)."""
    best_key: Optional[Tuple[int, int, int, int]] = None
    best_match: Optional[Tuple[Dict[str, Any], List[str], int, int]] = None

    for orig_index, rule in enumerate(rules):
        if require_bypass_automated and not bool(rule.get("bypass_automated_filters", False)):
            continue
        matched, reasons, specificity_score, hit_count = _match_rule_scored(signal, rule)
        if not matched:
            continue
        key = (int(rule.get("priority", 100)), -specificity_score, -hit_count, orig_index)
        if best_key is None or key < best_key:
            best_key = key
            best_match = (rule, reasons, specificity_score, hit_count)

    return best_match


def _build_matched_result(signal: RawSignal, rule: Dict[str, Any], reasons: List[str]) -> Dict[str, Any]:
    action = str(rule.get("action") or "notify_only")
    tpl = str(rule.get("prompt_template") or "")
    if tpl:
        try:
            prompt = tpl.format(
                sender=signal.sender,
                sender_name=signal.sender_name or signal.sender,
                subject=signal.subject,
                account=signal.account,
                uid=signal.uid or signal.external_id,
                source_path=signal.source_path,
                title=signal.title,
            )
        except Exception:
            prompt = tpl
    else:
        prompt = ""
    cat = "likely_request" if action == "notify_and_wakeup" else ("doubtful" if action == "triage_queue" else "likely_request")
    return {
        "category": cat,
        "decision": "matched",
        "action": action,
        "rule_id": str(rule.get("id") or ""),
        "rule_name": str(rule.get("name") or rule.get("id") or ""),
        "rule_origin": str(rule.get("origin") or "system"),
        "rule_mode": str(rule.get("mode") or "recurring"),
        "notification_title": str(rule.get("notification_title") or ""),
        "user_intent": str(rule.get("user_intent") or ""),
        "reasons": reasons,
        "prompt": prompt,
    }


def evaluate_signal(signal: RawSignal, rules_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Cascata a 5 stadi: Step A (Hard) -> Step B (Fast Path) -> Step C (Soft) -> Step D (Online) -> Step E (AI Triage)."""
    if (signal.source or "").lower() == "scadenziario":
        all_scad_rules = [
            r for r in (rules_cfg.get("rules") or [])
            if str(r.get("source") or "").lower() == "scadenziario"
        ]
        scad_rules = [r for r in all_scad_rules if r.get("enabled", True)]
        if all_scad_rules and not scad_rules:
            first_disabled = all_scad_rules[0]
            return {
                "category": "scadenziario",
                "decision": "discard",
                "action": "discard",
                "rule_id": str(first_disabled.get("id") or "scadenziario_anomalie"),
                "rule_name": str(first_disabled.get("name") or "Anomalie Scadenziario e Riconciliazione"),
                "reasons": ["scadenziario_rule_disabled"],
                "prompt": "",
            }
        rule = scad_rules[0] if scad_rules else {
            "id": "scadenziario_anomalie",
            "name": "Anomalie Scadenziario e Riconciliazione",
            "action": "notify_only",
            "prompt_template": (
                "Prepara un riepilogo chiaro e operativo delle anomalie rilevate nello scadenziario "
                "({title}), indicando le priorità urgenti, gli importi principali e le prossime azioni "
                "consigliate per l'ufficio amministrazione."
            ),
        }
        prompt_tpl = str(rule.get("prompt_template") or "")
        prompt_rendered = prompt_tpl.format(
            title=signal.title,
            sender=signal.sender,
            subject=signal.subject,
            account=signal.account,
            source_path=signal.source_path,
        ) if prompt_tpl else ""
        return {
            "category": "scadenziario",
            "decision": "match",
            "action": str(rule.get("action") or "notify_only"),
            "rule_id": str(rule.get("id") or "scadenziario_anomalie"),
            "rule_name": str(rule.get("name") or "Anomalie Scadenziario e Riconciliazione"),
            "reasons": ["scadenziario_triggers"],
            "prompt": prompt_rendered,
        }

    src_low = (signal.source or "").lower()
    if src_low in ("scheduled_task", "calendar", "proactive_digest", "stale_followup", "mailing_list_digest"):
        meta = signal.metadata if isinstance(signal.metadata, dict) else {}
        action = str(meta.get("action") or "notify_only")
        rule_id = str(meta.get("rule_id") or src_low)
        rule_name = str(meta.get("rule_name") or signal.title or src_low)
        prompt = str(meta.get("prompt") or "")
        notif_title = str(meta.get("notification_title") or signal.title or rule_name)
        return {
            "category": src_low,
            "decision": "matched",
            "action": action,
            "rule_id": rule_id,
            "rule_name": rule_name,
            "rule_origin": "proactive",
            "rule_mode": "one_shot",
            "notification_title": notif_title,
            "reasons": [f"proactive:{src_low}"],
            "prompt": prompt,
        }

    if src_low == "pec":
        if signal.already_handled_imap:
            return {
                "category": "pec",
                "decision": "discard",
                "action": "discard",
                "rule_id": "pec_already_handled",
                "rule_name": "PEC già gestita",
                "reasons": ["already_handled_imap"],
                "prompt": "",
            }
        pec_info = (signal.metadata or {}).get("pec_info") if isinstance(signal.metadata, dict) else {}
        pec_info = pec_info if isinstance(pec_info, dict) else {}
        pec_type = str(pec_info.get("pec_type") or "").strip().lower()

        if pec_info.get("is_error") or pec_type in (
            "errore-consegna",
            "non-accettazione",
            "rilevazione-virus",
            "preavviso-errore-consegna",
        ):
            return {
                "category": "pec",
                "decision": "matched",
                "action": "notify_only",
                "priority": "alta",
                "rule_id": "pec_errore_consegna",
                "rule_name": "Errore consegna PEC",
                "notification_title": f"Errore consegna PEC: {signal.subject or '(senza oggetto)'}",
                "reasons": [f"pec_error:{pec_type or 'errore'}"],
                "prompt": "",
            }

        if pec_type in ("accettazione", "avvenuta-consegna", "presa-in-carico"):
            return {
                "category": "pec",
                "decision": "discard",
                "action": "discard",
                "rule_id": "pec_receipt_ok",
                "rule_name": "Ricevuta PEC regolare",
                "reasons": [f"pec_receipt:{pec_type}"],
                "prompt": "",
            }

        pec_rules = list(rules_cfg.get("rules") or [])
        best_pec = _select_best_matching_rule(signal, pec_rules, require_bypass_automated=False)
        if best_pec is not None:
            best_rule, best_reasons, _, _ = best_pec
            res = _build_matched_result(signal, best_rule, best_reasons + ["pec_priority"])
            res["category"] = "pec"
            res.setdefault("priority", "alta")
            return res

        return {
            "category": "pec",
            "decision": "matched",
            "action": "notify_only",
            "priority": "alta",
            "rule_id": "pec_ricevuta",
            "rule_name": "Nuova PEC ricevuta",
            "notification_title": f"PEC da {signal.sender_name or signal.sender}: {signal.subject or '(senza oggetto)'}",
            "reasons": [f"pec_message:{pec_type or 'posta-certificata'}"],
            "prompt": "",
        }

    email_cfg = rules_cfg.get("email") or {}
    blacklist_data = rules_cfg.get("email_blacklist") if isinstance(rules_cfg.get("email_blacklist"), dict) else None
    is_wl = spam_blacklist.is_whitelisted(signal.sender or "", blacklist_data) if blacklist_data else False

    # Step A1: Scarto assoluto deterministico (blocklist, già risposta, spam server, bounce)
    abs_reason = is_absolute_discard(signal, email_cfg, blacklist_data=blacklist_data)
    if abs_reason:
        return {
            "category": "spam_or_ignore",
            "decision": "discard",
            "action": "discard",
            "rule_id": "",
            "rule_name": "Filtro Livello 0 (Hard)",
            "reasons": [abs_reason],
            "prompt": "",
        }

    rules = list(rules_cfg.get("rules") or [])

    # Step A2: Mittenti automatici (noreply, auto-submitted, list-unsubscribe)
    # Prima di scartare, verifica regole custom con bypass_automated_filters=True (es. referti medici, PA, corrieri)
    auto_reason = is_automated_discard(signal, email_cfg)
    if auto_reason:
        best_bypass = _select_best_matching_rule(signal, rules, require_bypass_automated=True)
        if best_bypass is not None:
            best_rule, best_reasons, _, _ = best_bypass
            return _build_matched_result(signal, best_rule, best_reasons + [f"bypass_automated:{auto_reason}"])
        return {
            "category": "spam_or_ignore",
            "decision": "discard",
            "action": "discard",
            "rule_id": "",
            "rule_name": "Filtro Livello 0 (Hard)",
            "reasons": [auto_reason],
            "prompt": "",
        }

    # Pre-check cold-outreach B2B italiano (es. "chiedo autorizzazione per inviare un preventivo... risponda SI")
    # Eseguito PRIMA di Step B per evitare falsi positivi su `kw:preventivo`
    if email_cfg.get("block_cold_outreach", True) and not signal.in_rubrica and not is_wl:
        combined_it_cold = f"{signal.subject or ''}\n{signal.body_snippet or ''}"
        if _ITALIAN_COLD_OUTREACH_RE.search(combined_it_cold):
            return {
                "category": "spam_or_ignore",
                "decision": "discard",
                "action": "discard",
                "rule_id": "",
                "rule_name": "Filtro Anti-Spam Cold-Outreach",
                "reasons": ["italian_cold_outreach_spam"],
                "prompt": "",
            }

    # Step B: Fast Path regole forti (custom + richiesta_preventivo + vip_rubrica) - zero chiamate esterne
    best_std = _select_best_matching_rule(signal, rules, require_bypass_automated=False)
    if best_std is not None:
        best_rule, best_reasons, _, _ = best_std
        return _build_matched_result(signal, best_rule, best_reasons)

    # Step C: Scarto euristiche soft (ESP/auth/TLD/outreach/lingua estera) a 0ms
    if not is_wl:
        soft_reason = is_soft_spam_discard(signal, email_cfg)
        if soft_reason:
            return {
                "category": "spam_or_ignore",
                "decision": "discard",
                "action": "discard",
                "rule_id": "",
                "rule_name": "Filtro Anti-Spam Euristico",
                "reasons": [soft_reason],
                "prompt": "",
            }

        # Step D: Cascata online zero-account (Spamhaus DBL -> RDAP Age -> Postmark Spamcheck)
        online_spam, online_reason, online_meta = spam_filters.evaluate_online_spam_filters(signal, email_cfg)
        if online_spam:
            return {
                "category": "spam_or_ignore",
                "decision": "discard",
                "action": "discard",
                "rule_id": "",
                "rule_name": "Filtro Anti-Spam Online",
                "reasons": [online_reason or "online_spam"],
                "filter_meta": online_meta,
                "prompt": "",
            }

    # Step E: Coda dubbi periodica AI (ogni N minuti, default 120)
    default_act = str(email_cfg.get("default_non_matching_action") or "triage_queue")
    is_triage = default_act == "triage_queue"
    return {
        "category": "doubtful" if is_triage else "likely_request",
        "decision": "triage_doubtful" if is_triage else "default",
        "action": default_act,
        "rule_id": "doubtful_triage" if is_triage else "default",
        "rule_name": "Verifica periodica (coda dubbi)" if is_triage else "Segnale standard",
        "reasons": ["no_specific_rule"],
        "prompt": "",
    }


def is_quiet_hours(rules_cfg: Dict[str, Any], now_dt: Optional[datetime.datetime] = None) -> bool:
    qh = rules_cfg.get("quiet_hours") or {}
    if not qh.get("enabled", False):
        return False
    now_t = (now_dt or datetime.datetime.now()).time()
    try:
        sh, sm = [int(x) for x in str(qh.get("start", "21:00")).split(":")]
        eh, em = [int(x) for x in str(qh.get("end", "07:30")).split(":")]
        start_t = datetime.time(sh, sm)
        end_t = datetime.time(eh, em)
    except Exception:
        return False
    if start_t <= end_t:
        return start_t <= now_t <= end_t
    return now_t >= start_t or now_t <= end_t


def add_or_update_user_rule(
    rules_path: Path,
    rule_id: str,
    name: str,
    any_keywords: Optional[List[str]] = None,
    from_contains: Optional[List[str]] = None,
    action: str = "notify_only",
    priority: int = 8,
    prompt_template: str = "",
    enabled: bool = True,
    all_keywords: Optional[List[str]] = None,
    exclude_keywords: Optional[List[str]] = None,
    attachment_keywords: Optional[List[str]] = None,
    from_domains: Optional[List[str]] = None,
    min_keyword_hits: int = 1,
    mode: str = "recurring",
    on_match: Optional[str] = None,
    bypass_automated_filters: bool = True,
    user_intent: str = "",
    notification_title: str = "",
    expires_at: Optional[str] = None,
    max_matches: Optional[int] = None,
    storage: str = "custom",
) -> Dict[str, Any]:
    match_block: Dict[str, Any] = {}
    if any_keywords:
        match_block["any_keywords"] = [str(k).strip() for k in any_keywords if str(k).strip()]
        match_block["min_keyword_hits"] = max(1, int(min_keyword_hits or 1))
    if all_keywords:
        match_block["all_keywords"] = [str(k).strip() for k in all_keywords if str(k).strip()]
    if exclude_keywords:
        match_block["exclude_keywords"] = [str(k).strip() for k in exclude_keywords if str(k).strip()]
    if attachment_keywords:
        match_block["attachment_keywords"] = [str(k).strip() for k in attachment_keywords if str(k).strip()]
    if from_contains:
        match_block["from_contains"] = [str(f).strip() for f in from_contains if str(f).strip()]
    if from_domains:
        match_block["from_domains"] = [str(d).strip().lstrip("@") for d in from_domains if str(d).strip()]

    has_positive = any(
        match_block.get(k)
        for k in ("any_keywords", "all_keywords", "from_contains", "from_domains", "attachment_keywords")
    )
    if not has_positive:
        raise ValueError("Specificare almeno una condizione (--keywords, --all-keywords, --from, --from-domains o --attachment-keywords).")

    mode_clean = "one_shot" if str(mode or "").strip().lower() == "one_shot" else "recurring"
    on_match_clean = str(on_match or ("delete" if mode_clean == "one_shot" else "keep")).strip().lower()
    if on_match_clean not in ("delete", "disable", "keep"):
        on_match_clean = "delete" if mode_clean == "one_shot" else "keep"
    max_m = int(max_matches) if max_matches is not None else (1 if mode_clean == "one_shot" else None)
    storage_clean = "system" if str(storage or "").strip().lower() == "system" else "custom"

    new_rule: Dict[str, Any] = {
        "id": rule_id.strip(),
        "name": name.strip(),
        "origin": storage_clean,
        "enabled": bool(enabled),
        "priority": int(priority),
        "source": "email",
        "action": action,
        "mode": mode_clean,
        "on_match": on_match_clean,
        "max_matches": max_m,
        "match_count": 0,
        "bypass_automated_filters": bool(bypass_automated_filters),
        "user_intent": str(user_intent or "").strip(),
        "notification_title": str(notification_title or "").strip(),
        "expires_at": str(expires_at).strip() if expires_at else None,
        "created_at": _now_iso(),
        "match": match_block,
        "prompt_template": prompt_template or (
            "Analizza l'email da {sender} con oggetto '{subject}' (account={account}, uid={uid}, "
            "source_path={source_path}) secondo la regola personalizzata '" + name.strip() + "'."
        ),
    }

    if storage_clean == "custom":
        target_path = get_custom_rules_path(rules_path)
        container = load_custom_rules_file(target_path)
        rules = list(container.get("rules") or [])
    else:
        target_path = rules_path
        container = _load_raw_system_config(rules_path)
        rules = list(container.get("rules") or [])

    updated = False
    for idx, r in enumerate(rules):
        if r.get("id") == new_rule["id"]:
            if r.get("created_at"):
                new_rule["created_at"] = r["created_at"]
            rules[idx] = new_rule
            updated = True
            break
    if not updated:
        rules.append(new_rule)

    container["rules"] = rules
    atomic_write_json(target_path, container)
    return {
        "ok": True,
        "updated": updated,
        "storage": storage_clean,
        "rule": new_rule,
        "rules_path": str(target_path),
    }


def toggle_user_rule(rules_path: Path, rule_id: str, enabled: bool) -> Dict[str, Any]:
    custom_path = get_custom_rules_path(rules_path)
    if custom_path.is_file():
        custom_data = load_custom_rules_file(custom_path)
        custom_rules = list(custom_data.get("rules") or [])
        for r in custom_rules:
            if r.get("id") == rule_id:
                r["enabled"] = bool(enabled)
                custom_data["rules"] = custom_rules
                atomic_write_json(custom_path, custom_data)
                return {"ok": True, "storage": "custom", "rule": r, "rules_path": str(custom_path)}

    cfg = _load_raw_system_config(rules_path)
    rules = list(cfg.get("rules") or [])
    found = None
    for r in rules:
        if r.get("id") == rule_id:
            r["enabled"] = bool(enabled)
            found = r
            break
    if not found:
        raise KeyError(f"Regola non trovata: {rule_id}")
    cfg["rules"] = rules
    atomic_write_json(rules_path, cfg)
    return {"ok": True, "storage": "system", "rule": found, "rules_path": str(rules_path)}


def remove_user_rule(rules_path: Path, rule_id: str) -> Dict[str, Any]:
    custom_path = get_custom_rules_path(rules_path)
    if custom_path.is_file():
        custom_data = load_custom_rules_file(custom_path)
        custom_rules = list(custom_data.get("rules") or [])
        kept = [r for r in custom_rules if r.get("id") != rule_id]
        if len(kept) < len(custom_rules):
            custom_data["rules"] = kept
            atomic_write_json(custom_path, custom_data)
            return {
                "ok": True,
                "removed": True,
                "rule_id": rule_id,
                "storage": "custom",
                "rules_path": str(custom_path),
            }

    cfg = _load_raw_system_config(rules_path)
    rules = list(cfg.get("rules") or [])
    kept = [r for r in rules if r.get("id") != rule_id]
    if len(kept) < len(rules):
        cfg["rules"] = kept
        atomic_write_json(rules_path, cfg)
        return {
            "ok": True,
            "removed": True,
            "rule_id": rule_id,
            "storage": "system",
            "rules_path": str(rules_path),
        }

    raise KeyError(f"Regola non trovata: {rule_id}")


def consume_rule_on_match(rules_path: Path, rule_id: str) -> Dict[str, Any]:
    """Aggiorna match_count e rimuove/disabilita automaticamente le regole one_shot dopo il match."""
    custom_path = get_custom_rules_path(rules_path)
    if custom_path.is_file():
        custom_data = load_custom_rules_file(custom_path)
        custom_rules = list(custom_data.get("rules") or [])
        for idx, r in enumerate(custom_rules):
            if r.get("id") != rule_id:
                continue
            r["match_count"] = int(r.get("match_count") or 0) + 1
            r["last_matched_at"] = _now_iso()
            mode = str(r.get("mode") or "recurring").strip().lower()
            max_m = r.get("max_matches")
            reached = (mode == "one_shot") or (isinstance(max_m, int) and max_m > 0 and r["match_count"] >= max_m)
            if reached:
                on_match = str(r.get("on_match") or "delete").strip().lower()
                rule_name = str(r.get("name") or rule_id)
                if on_match == "disable":
                    r["enabled"] = False
                    custom_data["rules"] = custom_rules
                    atomic_write_json(custom_path, custom_data)
                    return {
                        "ok": True,
                        "consumed": True,
                        "action_taken": "disabled",
                        "rule_id": rule_id,
                        "rule_name": rule_name,
                        "rules_path": str(custom_path),
                    }
                custom_rules.pop(idx)
                custom_data["rules"] = custom_rules
                atomic_write_json(custom_path, custom_data)
                return {
                    "ok": True,
                    "consumed": True,
                    "action_taken": "deleted",
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "rules_path": str(custom_path),
                }
            custom_data["rules"] = custom_rules
            atomic_write_json(custom_path, custom_data)
            return {
                "ok": True,
                "consumed": False,
                "action_taken": "kept",
                "rule_id": rule_id,
                "match_count": r["match_count"],
                "rules_path": str(custom_path),
            }

    # Fallback se una regola one_shot fosse salvata in watcher_rules.json
    cfg = _load_raw_system_config(rules_path)
    sys_rules = list(cfg.get("rules") or [])
    for idx, r in enumerate(sys_rules):
        if r.get("id") != rule_id:
            continue
        mode = str(r.get("mode") or "recurring").strip().lower()
        if mode != "one_shot":
            return {"ok": True, "consumed": False, "action_taken": "kept", "rule_id": rule_id}
        rule_name = str(r.get("name") or rule_id)
        on_match = str(r.get("on_match") or "delete").strip().lower()
        if on_match == "disable":
            r["enabled"] = False
            cfg["rules"] = sys_rules
            atomic_write_json(rules_path, cfg)
            return {"ok": True, "consumed": True, "action_taken": "disabled", "rule_id": rule_id, "rule_name": rule_name}
        sys_rules.pop(idx)
        cfg["rules"] = sys_rules
        atomic_write_json(rules_path, cfg)
        return {"ok": True, "consumed": True, "action_taken": "deleted", "rule_id": rule_id, "rule_name": rule_name}

    return {"ok": True, "consumed": False, "action_taken": "not_found", "rule_id": rule_id}


def list_active_custom_rules(rules_path: Path) -> List[Dict[str, Any]]:
    """Restituisce le regole custom abilitate e non scadute (per AI Triage Step E)."""
    custom_data = load_custom_rules_file(get_custom_rules_path(rules_path))
    out: List[Dict[str, Any]] = []
    for r in custom_data.get("rules") or []:
        norm = _normalize_rule(r, "custom")
        if norm.get("enabled", True) and not _is_rule_expired(norm):
            out.append(norm)
    return sorted(out, key=lambda item: int(item.get("priority", 100)))


def update_triage_settings(
    rules_path: Path,
    enabled: bool = True,
    interval_minutes: int = 120,
) -> Dict[str, Any]:
    return update_watcher_settings(
        rules_path,
        {"doubtful_triage": {"enabled": bool(enabled), "interval_minutes": interval_minutes}},
    )


def _normalize_hhmm(raw: Any, fallback: str) -> str:
    txt = str(raw or "").strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", txt)
    if not m:
        return fallback
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}:{mm:02d}"
    return fallback


def update_watcher_settings(
    rules_path: Path,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Aggiornamento atomico multi-modulo delle impostazioni watcher (retrocompatibile con payload flat triage)."""
    cfg = _load_raw_system_config(rules_path)
    data = payload if isinstance(payload, dict) else {}

    # Retrocompatibilità payload flat: {enabled, interval_minutes} -> doubtful_triage
    triage_in = data.get("doubtful_triage")
    if isinstance(triage_in, dict):
        cur_t = dict(cfg.get("doubtful_triage") or {"enabled": True, "interval_minutes": 120})
        if "enabled" in triage_in:
            cur_t["enabled"] = bool(triage_in["enabled"])
        if "interval_minutes" in triage_in:
            cur_t["interval_minutes"] = max(15, min(1440, int(triage_in.get("interval_minutes") or 120)))
        cfg["doubtful_triage"] = cur_t
    elif "enabled" in data or "interval_minutes" in data:
        cur_t = dict(cfg.get("doubtful_triage") or {"enabled": True, "interval_minutes": 120})
        if "enabled" in data:
            cur_t["enabled"] = bool(data["enabled"])
        if "interval_minutes" in data:
            cur_t["interval_minutes"] = max(15, min(1440, int(data.get("interval_minutes") or 120)))
        cfg["doubtful_triage"] = cur_t

    scad_in = data.get("scadenziario")
    if isinstance(scad_in, dict):
        cur_s = dict(cfg.get("scadenziario") or {})
        if "enabled" in scad_in:
            cur_s["enabled"] = bool(scad_in["enabled"])
        if "sync_todo" in scad_in:
            cur_s["sync_todo"] = bool(scad_in["sync_todo"])
        cfg["scadenziario"] = cur_s

    if "poll_interval_seconds" in data and data.get("poll_interval_seconds") is not None:
        try:
            clean_poll = max(60, min(3600, int(data["poll_interval_seconds"])))
            cfg["poll_interval_seconds"] = clean_poll
        except (TypeError, ValueError):
            pass

    qh_in = data.get("quiet_hours")
    if isinstance(qh_in, dict):
        cur_qh = dict(cfg.get("quiet_hours") or {"enabled": False, "start": "21:00", "end": "07:30"})
        if "enabled" in qh_in:
            cur_qh["enabled"] = bool(qh_in["enabled"])
        if "start" in qh_in:
            cur_qh["start"] = _normalize_hhmm(qh_in.get("start"), str(cur_qh.get("start") or "21:00"))
        if "end" in qh_in:
            cur_qh["end"] = _normalize_hhmm(qh_in.get("end"), str(cur_qh.get("end") or "07:30"))
        cfg["quiet_hours"] = cur_qh

    pro_in = data.get("proactive")
    if isinstance(pro_in, dict):
        cur_p = _deep_merge_proactive(DEFAULT_WATCHER_RULES["proactive"], cfg.get("proactive"))
        if "preset" in pro_in:
            p_name = str(pro_in.get("preset") or "").strip().lower()
            if p_name in PROACTIVE_PRESETS:
                cur_p = apply_proactive_preset(cur_p, p_name)
        if "model" in pro_in:
            m_val = str(pro_in.get("model") or "").strip()
            if m_val:
                cur_p["model"] = m_val
        if "catchup_max_hours" in pro_in and pro_in.get("catchup_max_hours") is not None:
            try:
                cur_p["catchup_max_hours"] = max(1, min(168, int(pro_in["catchup_max_hours"])))
            except (TypeError, ValueError):
                pass
        if "max_proactive_toasts_per_day" in pro_in and pro_in.get("max_proactive_toasts_per_day") is not None:
            try:
                cur_p["max_proactive_toasts_per_day"] = max(1, min(50, int(pro_in["max_proactive_toasts_per_day"])))
            except (TypeError, ValueError):
                pass
        if "toast_snooze_minutes" in pro_in and pro_in.get("toast_snooze_minutes") is not None:
            try:
                cur_p["toast_snooze_minutes"] = max(1, min(240, int(pro_in["toast_snooze_minutes"])))
            except (TypeError, ValueError):
                pass

        ts_in = pro_in.get("time_slots")
        if isinstance(ts_in, dict):
            slots = dict(cur_p.get("time_slots") or {})
            for sk in ("morning", "afternoon", "evening"):
                if sk in ts_in:
                    slots[sk] = _normalize_hhmm(ts_in.get(sk), str(slots.get(sk) or DEFAULT_WATCHER_RULES["proactive"]["time_slots"][sk]))
            cur_p["time_slots"] = slots

        st_in = pro_in.get("scheduled_tasks")
        if isinstance(st_in, dict):
            st = dict(cur_p.get("scheduled_tasks") or {})
            if "enabled" in st_in:
                st["enabled"] = bool(st_in["enabled"])
            if "poll_seconds" in st_in and st_in.get("poll_seconds") is not None:
                try:
                    st["poll_seconds"] = max(15, min(600, int(st_in["poll_seconds"])))
                except (TypeError, ValueError):
                    pass
            if "remote_telegram_fallback" in st_in:
                st["remote_telegram_fallback"] = bool(st_in["remote_telegram_fallback"])
            cur_p["scheduled_tasks"] = st

        cal_in = pro_in.get("calendar")
        if isinstance(cal_in, dict):
            cal = dict(cur_p.get("calendar") or {})
            for bk in (
                "enabled",
                "meeting_aware_dnd",
                "pre_meeting_briefing",
                "briefing_only_known_context",
                "conflict_alerts",
                "conflict_ignore_different_colors",
                "conflict_ignore_preexisting_aligned",
                "ai_tag_enabled",
            ):
                if bk in cal_in:
                    cal[bk] = bool(cal_in[bk])
            if "conflict_recent_hours" in cal_in and cal_in.get("conflict_recent_hours") is not None:
                try:
                    cal["conflict_recent_hours"] = max(1, min(72, int(cal_in["conflict_recent_hours"])))
                except (TypeError, ValueError):
                    pass
            if "conflict_lookahead_days" in cal_in and cal_in.get("conflict_lookahead_days") is not None:
                try:
                    cal["conflict_lookahead_days"] = max(1, min(30, int(cal_in["conflict_lookahead_days"])))
                except (TypeError, ValueError):
                    pass
            if "calendar_ids" in cal_in and isinstance(cal_in["calendar_ids"], list):
                cids = [str(c).strip() for c in cal_in["calendar_ids"] if str(c).strip()]
                if cids:
                    cal["calendar_ids"] = cids
            if "poll_minutes" in cal_in and cal_in.get("poll_minutes") is not None:
                try:
                    cal["poll_minutes"] = max(5, min(120, int(cal_in["poll_minutes"])))
                except (TypeError, ValueError):
                    pass
            if "briefing_lead_minutes" in cal_in and cal_in.get("briefing_lead_minutes") is not None:
                try:
                    cal["briefing_lead_minutes"] = max(5, min(180, int(cal_in["briefing_lead_minutes"])))
                except (TypeError, ValueError):
                    pass
            if "briefing_ignore_patterns" in cal_in and isinstance(cal_in["briefing_ignore_patterns"], list):
                cal["briefing_ignore_patterns"] = [
                    str(p).strip() for p in cal_in["briefing_ignore_patterns"] if str(p).strip()
                ]
            cur_p["calendar"] = cal

        dd_in = pro_in.get("daily_digest")
        if isinstance(dd_in, dict):
            dd = dict(cur_p.get("daily_digest") or {})
            for bk in ("enabled", "include_calendar", "include_todos", "include_open_loops"):
                if bk in dd_in:
                    dd[bk] = bool(dd_in[bk])
            if "time" in dd_in:
                dd["time"] = _normalize_hhmm(dd_in.get("time"), str(dd.get("time") or "08:45"))
            cur_p["daily_digest"] = dd

        sf_in = pro_in.get("stale_followups")
        if isinstance(sf_in, dict):
            sf = dict(cur_p.get("stale_followups") or {})
            for bk in ("enabled", "prepare_draft"):
                if bk in sf_in:
                    sf[bk] = bool(sf_in[bk])
            if "stale_days" in sf_in and sf_in.get("stale_days") is not None:
                try:
                    sf["stale_days"] = max(1, min(60, int(sf_in["stale_days"])))
                except (TypeError, ValueError):
                    pass
            if "check_time" in sf_in:
                sf["check_time"] = _normalize_hhmm(sf_in.get("check_time"), str(sf.get("check_time") or "10:00"))
            cur_p["stale_followups"] = sf

        cfg["proactive"] = cur_p

    atomic_write_json(rules_path, cfg)
    return {
        "ok": True,
        "doubtful_triage": cfg.get("doubtful_triage") or {"enabled": True, "interval_minutes": 120},
        "scadenziario": cfg.get("scadenziario") or {"enabled": False, "sync_todo": False},
        "poll_interval_seconds": int(cfg.get("poll_interval_seconds") or 300),
        "quiet_hours": cfg.get("quiet_hours") or {"enabled": False, "start": "21:00", "end": "07:30"},
        "proactive": cfg.get("proactive") or copy.deepcopy(DEFAULT_WATCHER_RULES["proactive"]),
        "rules_path": str(rules_path),
    }


def update_presence_settings(
    rules_path: Path,
    local_email_paused: bool,
) -> Dict[str, Any]:
    cfg = _load_raw_system_config(rules_path)
    pres = dict(cfg.get("presence") or {})
    pres.setdefault("ttl_sec", 600)
    pres.setdefault("heartbeat_sec", 240)
    pres["local_email_paused"] = bool(local_email_paused)
    cfg["presence"] = pres
    atomic_write_json(rules_path, cfg)
    return {
        "ok": True,
        "presence": pres,
        "local_email_paused": pres["local_email_paused"],
        "rules_path": str(rules_path),
    }
