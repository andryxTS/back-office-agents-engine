#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/studio_agenda/rubrica_bridge.py
-------------------------------------
Esporta i SOLI recapiti anagrafici (nome, telefono, email, CF, indirizzo — ZERO dati clinici)
da `studio_agenda.sqlite` verso `<USER_ROOT>/archivi/rubrica_contatti.json`.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from tools import workspace_paths
from tools.studio_agenda.db import query_patients


def _norm(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip().lower())


def _norm_cf(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").upper())


def _norm_phone(val: Any) -> str:
    return re.sub(r"[^\d+]", "", str(val or ""))


def sync_patients_to_rubrica(
    db_path: Path | str,
    user_root: Path | str,
    dry_run: bool = True,
) -> Dict[str, Any]:
    uroot = Path(user_root).expanduser().resolve()
    rubrica_path = workspace_paths.get_rubrica_path(user_root=uroot)
    patients = query_patients(db_path, limit=5000)

    if rubrica_path.is_file():
        try:
            data = json.loads(rubrica_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    else:
        data = {}

    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        data = {
            "schema_version": "1.0",
            "archive_type": "rubrica_contatti",
            "updated_at": "",
            "items": [],
        }

    items: List[Dict[str, Any]] = data["items"]
    now_iso = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    created = 0
    updated = 0
    skipped = 0

    for p in patients:
        full_name = str(p.get("full_name") or "").strip()
        if not full_name:
            skipped += 1
            continue
        cf = _norm_cf(p.get("fiscal_code"))
        email = _norm(p.get("email"))
        phone = _norm_phone(p.get("phone"))

        match = None
        for c in items:
            if not isinstance(c, dict):
                continue
            if cf and _norm_cf(c.get("codice_fiscale")) == cf:
                match = c
                break
            if email and _norm(c.get("email")) == email:
                match = c
                break
            if phone and _norm_phone(c.get("telefono")) == phone and _norm(c.get("denominazione")) == _norm(full_name):
                match = c
                break

        if match is not None:
            changed = False
            if cf and not match.get("codice_fiscale"):
                match["codice_fiscale"] = cf
                changed = True
            if p.get("phone") and not match.get("telefono"):
                match["telefono"] = str(p["phone"]).strip()
                changed = True
            if p.get("email") and not match.get("email"):
                match["email"] = str(p["email"]).strip()
                changed = True
            if p.get("address") and not match.get("indirizzo"):
                match["indirizzo"] = str(p["address"]).strip()
                changed = True
            tags = list(match.get("tag") or [])
            for t in ("paziente", "studio_agenda"):
                if t not in tags:
                    tags.append(t)
                    changed = True
            if changed:
                match["tag"] = tags
                match["updated_at"] = now_iso
                updated += 1
            else:
                skipped += 1
        else:
            new_contact: Dict[str, Any] = {
                "id": f"cnt_{uuid.uuid4().hex[:10]}",
                "denominazione": full_name,
                "ruoli": ["cliente"],
                "tag": ["paziente", "studio_agenda"],
                "attivo": True,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            if cf:
                new_contact["codice_fiscale"] = cf
            if p.get("phone"):
                new_contact["telefono"] = str(p["phone"]).strip()
            if p.get("email"):
                new_contact["email"] = str(p["email"]).strip()
            if p.get("address"):
                new_contact["indirizzo"] = str(p["address"]).strip()
            items.append(new_contact)
            created += 1

    if not dry_run and (created > 0 or updated > 0 or not rubrica_path.is_file()):
        data["updated_at"] = now_iso
        rubrica_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = rubrica_path.with_name(f"{rubrica_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, rubrica_path)

    return {
        "ok": True,
        "dry_run": dry_run,
        "rubrica_path": str(rubrica_path),
        "total_patients": len(patients),
        "created": created,
        "updated": updated,
        "skipped": skipped,
    }
