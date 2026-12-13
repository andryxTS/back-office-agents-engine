#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adapter storico comunicazioni & promesse di pagamento da cartella file .eml."""

from __future__ import annotations

import email
import email.utils
import re
from email import policy
from pathlib import Path
from typing import List, Optional

from ..models import CommLog, parse_date

_DOC_REF_RE = re.compile(r"\b((?:FT|FP)-\d{4}/\d+)\b", flags=re.IGNORECASE)
_PROMISE_DATE_RE = re.compile(
    r"(?:entro|pagher[oò]|bonifico(?:\s+disposto)?\s+entro|saldo\s+entro)\s+"
    r"(?:il\s+|luned[iì]\s+|marted[iì]\s+|mercoled[iì]\s+|gioved[iì]\s+|venerd[iì]\s+|sabato\s+|domenica\s+)?"
    r"(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})",
    flags=re.IGNORECASE,
)


def _extract_plain_body(msg: email.message.EmailMessage) -> str:
    try:
        body = msg.get_body(preferencelist=("plain", "html"))
        if body is not None:
            return str(body.get_content() or "")
    except Exception:
        pass
    try:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            return payload.decode("utf-8", errors="replace")
    except Exception:
        pass
    return ""


def load_comm_history_from_eml_folder(
    folder_path: Path,
    own_email_hints: Optional[List[str]] = None,
) -> List[CommLog]:
    if not folder_path.is_dir():
        return []
    own_hints = [h.lower().strip() for h in (own_email_hints or []) if h]
    logs: List[CommLog] = []

    for idx, eml_path in enumerate(sorted(folder_path.glob("*.eml")), start=1):
        try:
            with open(eml_path, "rb") as fh:
                msg = email.message_from_binary_file(fh, policy=policy.default)
        except Exception:
            continue

        subject = str(msg.get("Subject") or "").strip()
        from_hdr = str(msg.get("From") or "").strip()
        to_hdr = str(msg.get("To") or "").strip()
        date_hdr = str(msg.get("Date") or "").strip()
        body_text = _extract_plain_body(msg)

        sent_at = None
        if date_hdr:
            try:
                dt = email.utils.parsedate_to_datetime(date_hdr)
                sent_at = dt.date()
            except Exception:
                sent_at = parse_date(date_hdr)

        direction_hdr = str(msg.get("X-BackOffice-Direction") or "").strip().lower()
        if direction_hdr in ("inbound", "outbound"):
            direction = direction_hdr
        else:
            is_outbound = any(h in from_hdr.lower() for h in own_hints)
            direction = "outbound" if is_outbound else "inbound"

        doc_ref = str(msg.get("X-BackOffice-Doc-Ref") or "").strip()
        if not doc_ref:
            m_doc = _DOC_REF_RE.search(f"{subject}\n{body_text}")
            if m_doc:
                doc_ref = m_doc.group(1).upper()

        counterparty = str(msg.get("X-BackOffice-Counterparty") or "").strip()
        if not counterparty:
            counterparty = to_hdr if direction == "outbound" else from_hdr

        esc_raw = str(msg.get("X-BackOffice-Escalation") or "0").strip()
        try:
            escalation_level = int(esc_raw)
        except ValueError:
            escalation_level = 0

        promise_date = parse_date(msg.get("X-BackOffice-Promise-Date"))
        if promise_date is None and direction == "inbound":
            m_prom = _PROMISE_DATE_RE.search(body_text)
            if m_prom:
                promise_date = parse_date(m_prom.group(1))

        channel = "pec" if ("pec" in from_hdr.lower() or "pec" in to_hdr.lower()) else "email"
        snippet = " ".join(body_text.split())[:220]

        logs.append(
            CommLog(
                comm_id=f"COMM-{idx:03d}",
                counterparty_name=counterparty,
                doc_ref=doc_ref,
                sent_at=sent_at,
                channel=channel,
                direction=direction,
                escalation_level=escalation_level,
                promise_date=promise_date,
                subject=subject,
                note=snippet,
                source_ref=str(eml_path),
            )
        )
    return logs
