#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/studio_agenda/gcal_bridge.py
----------------------------------
Ponte idempotente tra `studio_agenda.sqlite` e Google Calendar (via `calendar_tool.py` alla root Engine).

Garanzie:
- Titoli leggibili di default (`standard`: "Nome Cognome — Tipo visita"), con opzione `minimal` (`"[P-xxxx] Visita"`).
- `clinical_records` (diagnosi, anamnesi, diari clinici) NON vengono MAI letti né inviati a Google Calendar.
- `sendUpdates="none"` sempre attivo su insert/patch/delete (nessuna email involontaria ai pazienti).
- Sincronizzazione idempotente tramite `gcal_event_id` + `gcal_sync_hash`.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from tools.studio_agenda.db import (
    query_appointments,
    update_appointment_gcal_link,
    upsert_sync_bundle,
)


_ENGINE_ROOT = Path(__file__).resolve().parent.parent.parent


def _get_default_calendar_service():
    if str(_ENGINE_ROOT) not in sys.path:
        sys.path.insert(0, str(_ENGINE_ROOT))
    import calendar_tool  # type: ignore

    return calendar_tool.get_calendar_service()


def _ensure_tz_iso(iso_str: str) -> str:
    s = (iso_str or "").strip()
    if not s or "T" not in s:
        return s
    # Se ha già offset (+HH:MM, -HH:MM o Z), lascialo intatto
    if s.endswith("Z") or ("+" in s[10:]) or ("-" in s[10:]):
        return s
    local_tz = datetime.now().astimezone().tzinfo
    try:
        dt = datetime.fromisoformat(s).replace(tzinfo=local_tz)
        return dt.isoformat()
    except ValueError:
        return s


def _compute_end_iso(start_iso: str, end_iso: str, duration_min: int) -> str:
    if end_iso:
        return _ensure_tz_iso(end_iso)
    if "T" not in start_iso:
        return start_iso
    try:
        dt_s = datetime.fromisoformat(_ensure_tz_iso(start_iso))
        return (dt_s + timedelta(minutes=max(5, int(duration_min or 30)))).isoformat()
    except ValueError:
        return start_iso


def build_gcal_event_payload(
    appointment: Dict[str, Any],
    privacy_mode: str = "standard",
) -> Dict[str, Any]:
    """
    Costruisce il payload evento Google Calendar a partire da una riga di `appointments`.
    Nota: NON riceve né legge mai `clinical_records`.
    """
    mode = (privacy_mode or "standard").strip().lower()
    patient_name = str(appointment.get("patient_name") or "").strip()
    service_type = str(appointment.get("service_type") or "").strip()
    location = str(appointment.get("location") or "").strip()
    logistics_notes = str(appointment.get("logistics_notes") or "").strip()
    phone = str(appointment.get("patient_phone") or "").strip()
    apt_id = str(appointment.get("id_appointment") or "")
    pat_id = str(appointment.get("id_patient") or "")

    if mode == "minimal":
        ref = pat_id[-6:] if pat_id else apt_id[-6:]
        summary = f"[{ref}] {service_type or 'Visita'}"
        desc_lines = [f"[studio_agenda:{apt_id}]"]
    else:
        if patient_name and service_type:
            summary = f"{patient_name} — {service_type}"
        elif patient_name:
            summary = f"{patient_name} — Visita"
        elif service_type:
            summary = service_type
        else:
            summary = "Appuntamento studio"

        desc_lines = []
        if service_type:
            desc_lines.append(f"Prestazione: {service_type}")
        if phone:
            desc_lines.append(f"Telefono: {phone}")
        if logistics_notes:
            desc_lines.append(f"Note logistiche: {logistics_notes}")
        desc_lines.append(f"[studio_agenda:{apt_id}]")

    start_iso = _ensure_tz_iso(str(appointment.get("start_at") or ""))
    end_iso = _compute_end_iso(
        start_iso,
        str(appointment.get("end_at") or ""),
        int(appointment.get("duration_min") or 30),
    )

    body: Dict[str, Any] = {
        "summary": summary,
        "description": "\n".join(desc_lines),
        "location": location,
    }
    if "T" in start_iso:
        body["start"] = {"dateTime": start_iso}
        body["end"] = {"dateTime": end_iso}
    else:
        body["start"] = {"date": start_iso}
        body["end"] = {"date": end_iso}
    return body


def _payload_hash(payload: Dict[str, Any], status: str) -> str:
    canonical = json.dumps({"payload": payload, "status": status}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sync_appointments_to_gcal(
    db_path: Path | str,
    calendar_id: str = "primary",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    future_only: bool = True,
    privacy_mode: str = "standard",
    dry_run: bool = True,
    sync_cancellations: bool = False,
    calendar_service: Any = None,
) -> Dict[str, Any]:
    """Sincronizza in modo idempotente gli appuntamenti dal DB locale a Google Calendar."""
    appts = query_appointments(
        db_path,
        date_from=date_from,
        date_to=date_to,
        future_only=future_only,
        limit=500,
    )

    service = None
    if not dry_run:
        service = calendar_service if calendar_service is not None else _get_default_calendar_service()

    created = 0
    updated = 0
    cancelled = 0
    skipped = 0
    errors: List[Dict[str, str]] = []
    preview_items: List[Dict[str, Any]] = []

    for apt in appts:
        aid = str(apt["id_appointment"])
        status = str(apt.get("status") or "booked").lower()
        existing_eid = str(apt.get("gcal_event_id") or "").strip()
        existing_hash = str(apt.get("gcal_sync_hash") or "").strip()

        if status in ("cancelled", "no_show"):
            if existing_eid and sync_cancellations:
                preview_items.append({"action": "delete", "id_appointment": aid, "gcal_event_id": existing_eid, "start_at": apt["start_at"]})
                if not dry_run:
                    try:
                        service.events().delete(calendarId=calendar_id, eventId=existing_eid, sendUpdates="none").execute()
                        update_appointment_gcal_link(db_path, aid, "", "", "")
                        cancelled += 1
                    except Exception as exc:
                        errors.append({"id_appointment": aid, "error": str(exc)})
                else:
                    cancelled += 1
            else:
                skipped += 1
            continue

        payload = build_gcal_event_payload(apt, privacy_mode=privacy_mode)
        h = _payload_hash(payload, status)

        if existing_eid and existing_hash == h:
            skipped += 1
            continue

        if existing_eid:
            preview_items.append(
                {
                    "action": "update",
                    "id_appointment": aid,
                    "gcal_event_id": existing_eid,
                    "summary": payload["summary"],
                    "start": payload["start"],
                }
            )
            if not dry_run:
                try:
                    service.events().patch(
                        calendarId=calendar_id,
                        eventId=existing_eid,
                        body=payload,
                        sendUpdates="none",
                    ).execute()
                    update_appointment_gcal_link(db_path, aid, existing_eid, calendar_id, h)
                    updated += 1
                except Exception as exc:
                    errors.append({"id_appointment": aid, "error": str(exc)})
            else:
                updated += 1
        else:
            preview_items.append(
                {
                    "action": "create",
                    "id_appointment": aid,
                    "summary": payload["summary"],
                    "start": payload["start"],
                }
            )
            if not dry_run:
                try:
                    res = (
                        service.events()
                        .insert(calendarId=calendar_id, body=payload, sendUpdates="none")
                        .execute()
                    )
                    new_eid = str(res.get("id") or "")
                    update_appointment_gcal_link(db_path, aid, new_eid, calendar_id, h)
                    created += 1
                except Exception as exc:
                    errors.append({"id_appointment": aid, "error": str(exc)})
            else:
                created += 1

    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "calendar_id": calendar_id,
        "privacy_mode": privacy_mode,
        "total_considered": len(appts),
        "created": created,
        "updated": updated,
        "cancelled": cancelled,
        "skipped": skipped,
        "errors": errors,
        "preview_items": preview_items[:50],
    }


def import_events_from_gcal(
    db_path: Path | str,
    calendar_id: str = "primary",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    calendar_service: Any = None,
) -> Dict[str, Any]:
    """Importa eventi da Google Calendar dentro `studio_agenda.sqlite` (`source_adapter='gcal'`)."""
    service = calendar_service if calendar_service is not None else _get_default_calendar_service()
    kwargs: Dict[str, Any] = {
        "calendarId": calendar_id,
        "maxResults": 250,
        "singleEvents": True,
        "orderBy": "startTime",
    }
    if date_from:
        kwargs["timeMin"] = f"{date_from[:10]}T00:00:00Z"
    if date_to:
        kwargs["timeMax"] = f"{date_to[:10]}T23:59:59Z"

    res = service.events().list(**kwargs).execute()
    items = res.get("items") or []
    appts: List[Dict[str, Any]] = []
    for ev in items:
        start_obj = ev.get("start") or {}
        end_obj = ev.get("end") or {}
        start_val = start_obj.get("dateTime") or start_obj.get("date") or ""
        if not start_val:
            continue
        end_val = end_obj.get("dateTime") or end_obj.get("date") or ""
        summary = str(ev.get("summary") or "Appuntamento").strip()
        patient_name = summary
        service_type = "Visita"
        for sep in (" — ", " - ", " | "):
            if sep in summary:
                p, s = summary.split(sep, 1)
                patient_name, service_type = p.strip(), s.strip()
                break
        appts.append(
            {
                "external_id": str(ev.get("id") or ""),
                "patient_name": patient_name,
                "service_type": service_type,
                "start_at": start_val[:19],
                "end_at": end_val[:19] if end_val else "",
                "location": str(ev.get("location") or ""),
                "logistics_notes": str(ev.get("description") or ""),
                "status": "cancelled" if ev.get("status") == "cancelled" else "booked",
                "gcal_event_id": str(ev.get("id") or ""),
                "gcal_calendar_id": calendar_id,
                "raw_json": ev,
            }
        )

    counts = upsert_sync_bundle(
        db_path,
        {"appointments": appts},
        adapter="gcal",
        mode="import",
    )
    return {"ok": True, "calendar_id": calendar_id, "fetched": len(items), "counts": counts}
