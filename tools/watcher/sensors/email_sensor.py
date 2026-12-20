#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/sensors/email_sensor.py
-------------------------------------
Sensore Email deterministico (0 token LLM):
- Modalità Live IMAP (read-only, mai \\Seen): tracking (UIDVALIDITY, last_seen_uid)
  + controllo idempotenza opzionale In-Reply-To su Drafts/Sent.
- Modalità Mock/Demo (--mock-eml-dir): legge file .eml locali applicando lo stesso parsing.
"""

from __future__ import annotations

import email
import email.header
import email.policy
import email.utils
import html as _html_mod
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

WATCHER_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = WATCHER_DIR.parent
ENGINE_ROOT = TOOLS_DIR.parent
for _p in (str(WATCHER_DIR), str(TOOLS_DIR), str(ENGINE_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sensors.base import BaseSensor, RawSignal  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402
import workspace_paths  # noqa: E402

try:
    import email_tool  # noqa: E402
except ImportError:
    email_tool = None


def _decode_hdr(val: Optional[str]) -> str:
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


def _sanitize_snippet(text: str, max_len: int = 1200) -> str:
    if email_tool is not None and hasattr(email_tool, "sanitize_email_text"):
        cleaned, _ = email_tool.sanitize_email_text(text)
    else:
        cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", text or "")
    return cleaned[:max_len].strip()


def _load_rubrica_index(user_root: Path) -> List[Dict[str, Any]]:
    rub_path = workspace_paths.get_rubrica_path(user_root=user_root)
    if not rub_path.is_file():
        return []
    try:
        data = json.loads(rub_path.read_text(encoding="utf-8"))
        return [it for it in (data.get("items") or []) if isinstance(it, dict) and it.get("attivo", True)]
    except Exception:
        return []


def _match_rubrica(sender_email: str, rubrica: List[Dict[str, Any]]) -> tuple[bool, List[str]]:
    em = (sender_email or "").strip().lower()
    if not em:
        return False, []
    for cnt in rubrica:
        emails = [str(e).strip().lower() for e in (cnt.get("email") or [])]
        pec = str(cnt.get("pec") or "").strip().lower()
        if em in emails or (pec and em == pec):
            return True, [str(r) for r in (cnt.get("ruoli") or [])]
    return False, []


_EMAIL_ADDR_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_RECEIVED_FOR_RE = re.compile(
    r"\bfor\s+<?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})>?",
    re.IGNORECASE,
)
_UNSUB_KW_RE = re.compile(
    r"(?:disiscriv|annulla.{0,18}iscriz|cancell.{0,18}(?:lista|iscriz|newsletter)|"
    r"rimuov.{0,18}(?:lista|iscriz|newsletter)|non\s+ricevere\s+pi[uù]|"
    r"unsubscribe|opt[-_]?out|manage.{0,18}preferen|gestisci.{0,18}preferen|"
    r"email.{0,18}preferen|remove.{0,15}list|stop.{0,15}receiving)",
    re.IGNORECASE,
)
_HTML_ANCHOR_RE = re.compile(
    r"<a\b[^>]*\bhref\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s>]+))[^>]*>(.*?)</a>",
    re.IGNORECASE | re.DOTALL,
)
_FOOTER_EMAIL_CTX_RE = re.compile(
    r"(?:inviat[ao]\s+a|destinat[ao]\s+a|recapitat[ao]\s+a|iscritt[oa]\s+con|"
    r"registrat[oa]\s+con|questo\s+messaggio\s+[eè]\s+stato\s+inviato\s+a|"
    r"sent\s+to|subscribed\s+(?:as|with)|intended\s+for|this\s+email\s+was\s+sent\s+to)"
    r"[^@\n]{0,80}?([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)


def _extract_mailing_list_probe(
    msg: email.message.EmailMessage,
    headers_dict: Dict[str, str],
    plain_parts: List[str],
    html_parts: List[str],
) -> Dict[str, Any]:
    """Estrae a 0 token link di disiscrizione (header + footer) ed email di instradamento/footer."""
    header_urls: List[str] = []
    header_mailto: List[str] = []
    raw_lu = str(headers_dict.get("List-Unsubscribe") or "")
    for m in re.finditer(r"<([^>]+)>", raw_lu):
        item = m.group(1).strip()
        low = item.lower()
        if low.startswith(("https://", "http://")):
            if item not in header_urls:
                header_urls.append(item)
        elif low.startswith("mailto:"):
            if item not in header_mailto:
                header_mailto.append(item)
    if not header_urls and not header_mailto and raw_lu:
        for tok in re.split(r"[\s,]+", raw_lu):
            t = tok.strip().strip("<>")
            tl = t.lower()
            if tl.startswith(("https://", "http://")) and t not in header_urls:
                header_urls.append(t)
            elif tl.startswith("mailto:") and t not in header_mailto:
                header_mailto.append(t)

    lu_post = str(headers_dict.get("List-Unsubscribe-Post") or "").lower()
    one_click_post = "list-unsubscribe=one-click" in lu_post
    list_id = _decode_hdr(headers_dict.get("List-ID"))

    footer_urls: List[str] = []
    if html_parts:
        full_html = "\n".join(html_parts)
        scan_html = full_html[-45000:] if len(full_html) > 45000 else full_html
        for m in _HTML_ANCHOR_RE.finditer(scan_html):
            href = _html_mod.unescape((m.group(1) or m.group(2) or m.group(3) or "").strip())
            if not href.lower().startswith(("https://", "http://")):
                continue
            anchor_txt = re.sub(r"<[^>]+>", " ", m.group(4) or "")
            anchor_txt = _html_mod.unescape(re.sub(r"\s+", " ", anchor_txt)).strip()
            if _UNSUB_KW_RE.search(anchor_txt) or _UNSUB_KW_RE.search(href):
                if href not in footer_urls:
                    footer_urls.append(href)
                if len(footer_urls) >= 8:
                    break

    if not footer_urls and plain_parts:
        full_plain = "\n".join(plain_parts)
        scan_plain = full_plain[-20000:] if len(full_plain) > 20000 else full_plain
        for line in scan_plain.splitlines():
            if _UNSUB_KW_RE.search(line):
                for um in re.finditer(r"https?://[^\s<>\"')\]]+", line, re.IGNORECASE):
                    u = um.group(0).rstrip(".,;:")
                    if u not in footer_urls:
                        footer_urls.append(u)

    routing_emails: List[str] = []
    for hk in ("Delivered-To", "X-Original-To", "X-Forwarded-To", "X-Forwarded-For", "Envelope-To", "To", "Resent-To"):
        raw_vals = msg.get_all(hk) or []
        for rv in raw_vals:
            for em_m in _EMAIL_ADDR_RE.finditer(str(rv)):
                addr = em_m.group(1).strip().lower()
                if addr and addr not in routing_emails:
                    routing_emails.append(addr)
    for rec_v in msg.get_all("Received") or []:
        for fm in _RECEIVED_FOR_RE.finditer(str(rec_v)):
            addr = fm.group(1).strip().lower()
            if addr and addr not in routing_emails:
                routing_emails.append(addr)

    footer_emails: List[str] = []
    text_sources: List[str] = []
    if plain_parts:
        fp = "\n".join(plain_parts)
        text_sources.append(fp[-15000:] if len(fp) > 15000 else fp)
    if html_parts:
        fh = "\n".join(html_parts)
        tail_h = fh[-30000:] if len(fh) > 30000 else fh
        text_sources.append(_html_mod.unescape(re.sub(r"<[^>]+>", " ", tail_h)))
    for blob in text_sources:
        for cm in _FOOTER_EMAIL_CTX_RE.finditer(blob):
            addr = cm.group(1).strip().lower()
            if addr and addr not in footer_emails:
                footer_emails.append(addr)

    return {
        "list_id": list_id,
        "one_click_post": one_click_post,
        "header_unsubscribe_urls": header_urls[:6],
        "header_unsubscribe_mailto": header_mailto[:3],
        "footer_unsubscribe_urls": footer_urls[:6],
        "routing_emails": routing_emails[:10],
        "footer_mentioned_emails": footer_emails[:10],
    }


def _parse_message_to_signal(
    msg: email.message.EmailMessage,
    account: str,
    external_id: str,
    uid: str,
    uidvalidity: str,
    source_path: str,
    rubrica: List[Dict[str, Any]],
    replied_ids: Set[str],
    *,
    is_pec_account: bool = False,
    account_email: str = "",
    account_display: str = "",
) -> RawSignal:
    from_raw = _decode_hdr(msg.get("From"))
    from_name, from_email = email.utils.parseaddr(from_raw)
    sender_low = from_email.lower()
    subject = _decode_hdr(msg.get("Subject"))
    message_id = str(msg.get("Message-ID") or "").strip()

    headers_dict: Dict[str, str] = {}
    _tracked_headers = (
        # Routing / base
        "To",
        "Delivered-To",
        "X-Original-To",
        "X-Forwarded-To",
        "X-Forwarded-For",
        "Envelope-To",
        "Resent-From",
        "Resent-To",
        "Received",
        "Reply-To",
        "Date",
        "MIME-Version",
        "Content-Type",
        "Return-Path",
        "Auto-Submitted",
        "Precedence",
        "List-Unsubscribe",
        "List-Unsubscribe-Post",
        "List-ID",
        "X-Auto-Response-Suppress",
        # Server spam
        "X-Spam-Flag",
        "X-Spam-Status",
        "X-Spam-Level",
        "X-Spam-Score",
        # Autenticazione (multi-valore possibile)
        "Authentication-Results",
        "Received-SPF",
        "DKIM-Signature",
        # ESP / Bulk outreach
        "Feedback-ID",
        "X-Campaign",
        "X-Campaign-ID",
        "X-CampaignId",
        "X-MC-User",
        "X-Mailchimp-ID",
        "X-Mailgun-Sid",
        "X-SG-EID",
        "X-Sendgrid-Id",
        "X-HubSpot-MID",
        "X-Sib-Id",
        "X-Brevo-Id",
        "X-Instantly-Id",
        "X-Smartlead-Id",
        "X-Lemlist-Id",
        "X-SES-Outgoing",
    )
    _multi_headers = {"Authentication-Results", "Received-SPF", "Delivered-To", "Received", "DKIM-Signature"}
    raw_items = list(msg.items())
    first_dkim_idx: Optional[int] = None
    for idx_h, (k_h, _) in enumerate(raw_items):
        if str(k_h).lower() == "dkim-signature":
            first_dkim_idx = idx_h
            break

    for hk in _tracked_headers:
        if hk in ("Authentication-Results", "Received-SPF") and first_dkim_idx is not None:
            hk_low = hk.lower()
            vals = [
                str(v_h).strip()
                for idx_h, (k_h, v_h) in enumerate(raw_items)
                if str(k_h).lower() == hk_low and idx_h < first_dkim_idx and str(v_h).strip()
            ]
            joined = " ; ".join(vals)
            if joined:
                headers_dict[hk] = joined[:1000]
        elif hk in _multi_headers:
            vals = msg.get_all(hk) or []
            joined = " ; ".join(str(v).strip() for v in vals if str(v).strip())
            if joined:
                limit_len = 3000 if hk == "Received" else 1000
                headers_dict[hk] = joined[:limit_len]
        else:
            val = msg.get(hk)
            if val:
                headers_dict[hk] = str(val).strip()[:1000]

    plain_parts: List[str] = []
    html_parts: List[str] = []
    attachments: List[Dict[str, Any]] = []

    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "").lower()
            ctype = str(part.get_content_type() or "").lower()
            fname = part.get_filename()
            if disp == "attachment" or fname:
                attachments.append({
                    "filename": _decode_hdr(fname) if fname else "allegato.bin",
                    "content_type": ctype,
                })
                continue
            if ctype == "text/plain":
                try:
                    plain_parts.append(str(part.get_content()))
                except Exception:
                    p = part.get_payload(decode=True) or b""
                    plain_parts.append(p.decode("utf-8", errors="replace"))
            elif ctype == "text/html":
                try:
                    html_parts.append(str(part.get_content()))
                except Exception:
                    p = part.get_payload(decode=True) or b""
                    html_parts.append(p.decode("utf-8", errors="replace"))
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
        snippet = _sanitize_snippet("\n".join(plain_parts))
    elif html_parts:
        raw_html = "\n".join(html_parts)
        if email_tool is not None and hasattr(email_tool, "html_to_plain_text"):
            snippet = _sanitize_snippet(email_tool.html_to_plain_text(raw_html))
        else:
            snippet = _sanitize_snippet(re.sub(r"<[^>]+>", " ", raw_html))
    else:
        snippet = ""

    pec_info: Dict[str, Any] = {}
    sig_source = "email"
    if is_pec_account:
        sig_source = "pec"
        try:
            import pec_engine as _pec_eng  # type: ignore
            inspected = _pec_eng.inspect_eml(msg)
            dcert = inspected.get("daticert") if isinstance(inspected.get("daticert"), dict) else {}
            pec_info = {
                "is_pec": bool(inspected.get("is_pec", True)),
                "pec_type": str(inspected.get("pec_type") or ""),
                "pec_type_desc": str(inspected.get("pec_type_desc") or ""),
                "is_receipt": bool(inspected.get("is_receipt", False)),
                "is_error": bool(dcert.get("is_error", False)),
                "identificativo": str(dcert.get("identificativo") or ""),
                "gestore_emittente": str(dcert.get("gestore_emittente") or ""),
            }
            orig = inspected.get("original_message") if isinstance(inspected.get("original_message"), dict) else {}
            if inspected.get("has_postacert_eml") and orig.get("present") and not pec_info["is_receipt"]:
                orig_from = str(orig.get("from") or "").strip()
                if orig_from:
                    o_name, o_email = email.utils.parseaddr(orig_from)
                    if o_email:
                        from_name = o_name or o_email
                        sender_low = o_email.lower()
                if orig.get("subject"):
                    subject = str(orig.get("subject")).strip()
                if orig.get("body_text"):
                    snippet = _sanitize_snippet(str(orig.get("body_text")))
                b_atts = inspected.get("business_attachments") or []
                attachments = [
                    {
                        "filename": str(a.get("filename") or "allegato.bin"),
                        "content_type": str(a.get("mimeType") or "application/octet-stream"),
                    }
                    for a in b_atts
                    if isinstance(a, dict)
                ]
        except Exception:
            pec_info = {"is_pec": True, "pec_type": "posta-certificata", "is_receipt": False, "is_error": False}

    in_rub, roles = _match_rubrica(sender_low, rubrica)
    already_imap = bool(message_id and message_id in replied_ids)
    ml_probe = _extract_mailing_list_probe(msg, headers_dict, plain_parts, html_parts)

    meta: Dict[str, Any] = {
        "mailing_list_probe": ml_probe,
        "account_email": account_email,
        "account_display": account_display,
        "account_tipo": "pec" if is_pec_account else "standard",
        "is_pec": bool(is_pec_account),
    }
    if pec_info:
        meta["pec_info"] = pec_info

    return RawSignal(
        source=sig_source,
        account=account,
        external_id=external_id,
        title=f"{from_name or sender_low}: {subject or '(Senza oggetto)'}",
        sender=sender_low,
        sender_name=from_name or sender_low,
        subject=subject,
        body_snippet=snippet,
        headers=headers_dict,
        attachments=attachments,
        uid=uid,
        uidvalidity=uidvalidity,
        message_id=message_id,
        source_path=source_path,
        in_rubrica=in_rub,
        rubrica_roles=roles,
        already_handled_imap=already_imap,
        metadata=meta,
    )


class EmailSensor(BaseSensor):
    sensor_name = "email"

    def __init__(
        self,
        user_root: Path,
        store: WatcherStateStore,
        email_cfg: Dict[str, Any],
        account: Optional[str] = None,
        mock_eml_dir: Optional[Path] = None,
    ) -> None:
        self.user_root = user_root
        self.store = store
        self.email_cfg = email_cfg
        self.account = account or email_cfg.get("account")
        self.folder = str(email_cfg.get("folder") or "INBOX")
        self.mock_eml_dir = Path(mock_eml_dir).resolve() if mock_eml_dir else None

    def poll(self) -> Dict[str, Any]:
        rubrica = _load_rubrica_index(self.user_root)
        if self.mock_eml_dir is not None:
            return self._poll_mock_dir(self.mock_eml_dir, rubrica)
        return self._poll_imap_live(rubrica)

    def _poll_mock_dir(self, eml_dir: Path, rubrica: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not eml_dir.is_dir():
            raise FileNotFoundError(f"Directory mock .eml non trovata: {eml_dir}")
        signals: List[RawSignal] = []
        acc_label = self.account or "mock_eml"
        for idx, p in enumerate(sorted(eml_dir.glob("*.eml")), 1):
            msg = email.message_from_bytes(p.read_bytes(), policy=email.policy.default)
            ext_id = f"mock:{p.name}"
            if self.store.has_event("email", acc_label, ext_id, str(msg.get("Message-ID") or "").strip()):
                continue
            sig = _parse_message_to_signal(
                msg=msg,
                account=acc_label,
                external_id=ext_id,
                uid=str(idx),
                uidvalidity="mock",
                source_path=str(p.resolve()),
                rubrica=rubrica,
                replied_ids=set(),
            )
            signals.append(sig)
        return {
            "signals": signals,
            "diagnostics": {"mode": "mock_eml", "dir": str(eml_dir), "new_signals": len(signals)},
        }

    def _collect_replied_message_ids(self, imap_conn: Any, cfg_acc: Dict[str, Any]) -> Set[str]:
        replied: Set[str] = set()
        if not self.email_cfg.get("check_imap_in_reply_to", True):
            return replied
        folders_to_check: List[str] = []
        for cand in (cfg_acc.get("drafts_folder"), "Drafts", "INBOX.Drafts", cfg_acc.get("sent_folder"), "Sent", "INBOX.Sent"):
            if cand and cand not in folders_to_check:
                folders_to_check.append(cand)
        for fld in folders_to_check:
            try:
                status, _ = imap_conn.select(f'"{fld}"', readonly=True)
                if status != "OK":
                    continue
                st_s, data = imap_conn.uid("SEARCH", None, "ALL")
                if st_s != "OK" or not data or not data[0]:
                    continue
                uids = data[0].split()[-30:]
                if not uids:
                    continue
                uid_range = b",".join(uids).decode("ascii")
                st_f, fetch_data = imap_conn.uid("FETCH", uid_range, "(BODY.PEEK[HEADER.FIELDS (IN-REPLY-TO)])")
                if st_f != "OK" or not fetch_data:
                    continue
                for item in fetch_data:
                    if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                        hdr_txt = item[1].decode("utf-8", errors="replace")
                        for m in re.finditer(r"In-Reply-To:\s*(<[^>]+>)", hdr_txt, re.IGNORECASE):
                            replied.add(m.group(1).strip())
            except Exception:
                continue
        return replied

    def _collect_replied_message_ids_worker(self, transport: Any, cfg_acc: Dict[str, Any]) -> Set[str]:
        replied: Set[str] = set()
        if not self.email_cfg.get("check_imap_in_reply_to", True):
            return replied
        folders_to_check: List[str] = []
        for cand in (cfg_acc.get("drafts_folder"), "Drafts", "INBOX.Drafts", cfg_acc.get("sent_folder"), "Sent", "INBOX.Sent"):
            if cand and cand not in folders_to_check:
                folders_to_check.append(cand)
        for fld in folders_to_check:
            try:
                _actual, msgs = transport.search(folder=fld, query="ALL", limit=30)
                for m in msgs or []:
                    irt = str(m.get("in_reply_to") or "")
                    for match in re.finditer(r"(<[^>]+>)", irt):
                        replied.add(match.group(1).strip())
            except Exception:
                continue
        return replied

    def _poll_worker_live(
        self,
        acc_name: str,
        cfg_acc: Dict[str, Any],
        transport: Any,
        rubrica: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        max_fetch = int(self.email_cfg.get("max_fetch_per_poll") or 25)
        is_pec_acc = bool(cfg_acc.get("is_pec"))
        acc_email = str(cfg_acc.get("email") or "")
        acc_disp = str(cfg_acc.get("display_name") or "")
        sig_source = "pec" if is_pec_acc else "email"
        replied_ids = self._collect_replied_message_ids_worker(transport, cfg_acc)

        cursor = self.store.get_cursor(acc_name, self.folder)
        if cursor is None:
            _, msgs = transport.search(folder=self.folder, query="ALL", limit=max_fetch)
            uidvalidity = str(getattr(transport, "last_search_uidvalidity", "") or "").strip() or "worker"
            int_uids = sorted(int(m["uid"]) for m in (msgs or []) if str(m.get("uid", "")).isdigit())
            max_uid = max(int_uids) if int_uids else 0
            self.store.set_cursor(acc_name, self.folder, uidvalidity, max_uid)
            return {
                "signals": [],
                "diagnostics": {
                    "mode": "imap_worker",
                    "account": acc_name,
                    "email": acc_email,
                    "is_pec": is_pec_acc,
                    "folder": self.folder,
                    "uidvalidity": uidvalidity,
                    "baseline_seeded": True,
                    "last_uid": max_uid,
                    "new_signals": 0,
                },
            }

        prev_uv, last_uid = cursor
        search_crit = f"UID {last_uid + 1}:*" if last_uid > 0 else "ALL"
        _, msgs = transport.search(folder=self.folder, query=search_crit, limit=max_fetch)
        uidvalidity = str(getattr(transport, "last_search_uidvalidity", "") or "").strip() or prev_uv or "worker"

        if uidvalidity not in ("worker", "0") and prev_uv not in ("worker", "0") and uidvalidity != prev_uv:
            last_uid = 0
            _, msgs = transport.search(folder=self.folder, query="ALL", limit=max_fetch)

        int_uids = sorted(int(m["uid"]) for m in (msgs or []) if str(m.get("uid", "")).isdigit() and int(m["uid"]) > last_uid)
        if not int_uids:
            return {
                "signals": [],
                "diagnostics": {
                    "mode": "imap_worker",
                    "account": acc_name,
                    "email": acc_email,
                    "is_pec": is_pec_acc,
                    "uidvalidity": uidvalidity,
                    "last_uid": last_uid,
                    "new_signals": 0,
                },
            }

        target_uids = int_uids[-max_fetch:]
        max_seen_uid = max(int_uids)
        signals: List[RawSignal] = []

        for uid_num in target_uids:
            try:
                _fld, raw_bytes, _meta = transport.fetch_raw(str(uid_num), folder=self.folder, mark_seen=False)
            except Exception:
                continue
            if not raw_bytes:
                continue
            msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
            msg_id = str(msg.get("Message-ID") or "").strip()
            ext_id = f"imap:{uidvalidity}:{uid_num}"
            if self.store.has_event(sig_source, acc_name, ext_id, msg_id):
                continue
            sig = _parse_message_to_signal(
                msg=msg,
                account=acc_name,
                external_id=ext_id,
                uid=str(uid_num),
                uidvalidity=uidvalidity,
                source_path="",
                rubrica=rubrica,
                replied_ids=replied_ids,
                is_pec_account=is_pec_acc,
                account_email=acc_email,
                account_display=acc_disp,
            )
            signals.append(sig)

        self.store.set_cursor(acc_name, self.folder, uidvalidity, max_seen_uid)
        return {
            "signals": signals,
            "diagnostics": {
                "mode": "imap_worker",
                "account": acc_name,
                "email": acc_email,
                "is_pec": is_pec_acc,
                "folder": self.folder,
                "uidvalidity": uidvalidity,
                "last_uid": max_seen_uid,
                "new_signals": len(signals),
            },
        }

    def _poll_imap_live(self, rubrica: List[Dict[str, Any]]) -> Dict[str, Any]:
        if email_tool is None:
            raise RuntimeError("email_tool.py non importabile.")
        transport = None
        acc_name = None
        cfg_acc: Dict[str, Any] = {}
        if hasattr(email_tool, "get_transport"):
            try:
                acc_name, cfg_acc, transport = email_tool.get_transport(self.account)
            except Exception:
                transport = None
        if transport is not None and getattr(transport, "mode", "direct") == "worker":
            return self._poll_worker_live(acc_name or "", cfg_acc, transport, rubrica)
        if acc_name is None:
            acc_name = email_tool.resolve_account_name(self.account)
            cfg_acc = email_tool.get_account_config(acc_name)
        max_fetch = int(self.email_cfg.get("max_fetch_per_poll") or 25)
        is_pec_acc = bool(cfg_acc.get("is_pec"))
        acc_email = str(cfg_acc.get("email") or "")
        acc_disp = str(cfg_acc.get("display_name") or "")
        sig_source = "pec" if is_pec_acc else "email"

        imap_conn, _ = email_tool.connect_imap(acc_name, timeout=20, _cfg_override=cfg_acc)
        signals: List[RawSignal] = []
        try:
            replied_ids = self._collect_replied_message_ids(imap_conn, cfg_acc)

            st_sel, _ = imap_conn.select(f'"{self.folder}"', readonly=True)
            if st_sel != "OK":
                raise RuntimeError(f"Impossibile selezionare cartella IMAP {self.folder}")

            typ_uv, uv_data = imap_conn.response("UIDVALIDITY")
            uidvalidity = ""
            if uv_data and uv_data[0]:
                uidvalidity = uv_data[0].decode("ascii", errors="ignore") if isinstance(uv_data[0], bytes) else str(uv_data[0])
            uidvalidity = uidvalidity or "0"

            cursor = self.store.get_cursor(acc_name, self.folder)
            if cursor is not None and cursor[0] == uidvalidity and cursor[1] > 0:
                last_uid = cursor[1]
                search_crit = f"UID {last_uid + 1}:*"
            else:
                last_uid = 0
                search_crit = "ALL"

            st_srch, srch_data = imap_conn.uid("SEARCH", None, search_crit)
            if st_srch != "OK":
                return {
                    "signals": [],
                    "diagnostics": {"mode": "imap_live", "account": acc_name, "email": acc_email, "is_pec": is_pec_acc, "uidvalidity": uidvalidity, "new_signals": 0},
                }

            raw_uids = srch_data[0].split() if (srch_data and srch_data[0]) else []
            int_uids = sorted(int(u) for u in raw_uids if u.isdigit() and int(u) > last_uid)

            # Baseline seeding al primo avvio IMAP: salva l'UID più recente senza elaborare il pregresso
            if cursor is None:
                max_uid = max(int_uids) if int_uids else 0
                self.store.set_cursor(acc_name, self.folder, uidvalidity, max_uid)
                return {
                    "signals": [],
                    "diagnostics": {
                        "mode": "imap_live",
                        "account": acc_name,
                        "email": acc_email,
                        "is_pec": is_pec_acc,
                        "folder": self.folder,
                        "uidvalidity": uidvalidity,
                        "baseline_seeded": True,
                        "last_uid": max_uid,
                        "new_signals": 0,
                    },
                }

            if not int_uids:
                return {
                    "signals": [],
                    "diagnostics": {"mode": "imap_live", "account": acc_name, "email": acc_email, "is_pec": is_pec_acc, "uidvalidity": uidvalidity, "last_uid": last_uid, "new_signals": 0},
                }

            target_uids = int_uids[-max_fetch:]
            max_seen_uid = max(int_uids)

            for uid_num in target_uids:
                st_f, msg_data = imap_conn.uid("FETCH", str(uid_num), "(BODY.PEEK[])")
                if st_f != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                        raw_bytes = bytes(part[1])
                        break
                if not raw_bytes:
                    continue
                msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
                msg_id = str(msg.get("Message-ID") or "").strip()
                ext_id = f"imap:{uidvalidity}:{uid_num}"
                if self.store.has_event(sig_source, acc_name, ext_id, msg_id):
                    continue
                sig = _parse_message_to_signal(
                    msg=msg,
                    account=acc_name,
                    external_id=ext_id,
                    uid=str(uid_num),
                    uidvalidity=uidvalidity,
                    source_path="",
                    rubrica=rubrica,
                    replied_ids=replied_ids,
                    is_pec_account=is_pec_acc,
                    account_email=acc_email,
                    account_display=acc_disp,
                )
                signals.append(sig)

            self.store.set_cursor(acc_name, self.folder, uidvalidity, max_seen_uid)
            return {
                "signals": signals,
                "diagnostics": {
                    "mode": "imap_live",
                    "account": acc_name,
                    "email": acc_email,
                    "is_pec": is_pec_acc,
                    "folder": self.folder,
                    "uidvalidity": uidvalidity,
                    "last_uid": max_seen_uid,
                    "new_signals": len(signals),
                },
            }
        finally:
            try:
                imap_conn.logout()
            except Exception:
                pass
