#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/studio_agenda_tool.py
---------------------------
CLI unificata opt-in per l'archivio agnostico Studio/Pazienti & Agenda con adapter pluggabili
(`miodottore`, `import_files`, `local_only`, `mock`).

- Archivio locale SQLite + FTS5 in `<USER_ROOT>/data/studio_agenda.sqlite`.
- Configurazione utente in `<USER_ROOT>/config/studio_agenda.json`.
- Override adapter data-driven in `<USER_ROOT>/config/studio_agenda_adapters/<adapter>.json`
  (calibrabile sul PC cliente senza modificare `<ENGINE_ROOT>`).
- Ponte idempotente verso Google Calendar (mai diagnosi/note cliniche, `sendUpdates="none"`).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import urllib.parse
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from tools import workspace_paths  # noqa: E402
from tools.studio_agenda import (  # noqa: E402
    CdpReadOnlyAdapter,
    StudioAdapterError,
    StudioAuthRequiredError,
    add_clinical_record,
    create_or_update_appointment,
    create_or_update_patient,
    get_adapter,
    get_adapter_override_path,
    import_events_from_gcal,
    import_paths_to_bundle,
    init_db,
    load_adapter_config,
    query_appointments,
    query_billing,
    query_clinical_records,
    query_db_stats,
    query_patients,
    query_search,
    record_sync_error,
    sync_appointments_to_gcal,
    sync_patients_to_rubrica,
    upsert_sync_bundle,
    verify_backup_integrity,
    write_starter_adapter_override,
)


DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "adapter": "miodottore",
    "portal_url": "https://pro.miodottore.it",
    "gcal_calendar_id": "primary",
    "gcal_privacy_mode": "standard",
}


def _resolve_user_root(user_root: Optional[str | Path] = None) -> Path:
    if user_root:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def load_studio_config(user_root: Optional[str | Path] = None) -> Dict[str, Any]:
    cfg_path = workspace_paths.get_studio_agenda_config_path(user_root=_resolve_user_root(user_root))
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    return cfg


def save_studio_config(cfg: Dict[str, Any], user_root: Optional[str | Path] = None) -> Path:
    uroot = _resolve_user_root(user_root)
    cfg_path = workspace_paths.get_studio_agenda_config_path(user_root=uroot)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in cfg.items() if "password" not in k.lower() and "token" not in k.lower()}
    tmp = cfg_path.with_name(f"{cfg_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_path)
    return cfg_path


def _emit(payload: Dict[str, Any], markdown_text: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        print(markdown_text)
    return 0


def _format_table(headers: List[str], rows: List[List[Any]]) -> str:
    if not rows:
        return "_Nessun elemento trovato._"
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for r in rows:
        lines.append("| " + " | ".join(str(x if x is not None else "") for x in r) + " |")
    return "\n".join(lines)


def _parse_date_token(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    t = token.strip().lower()
    if t == "today":
        return date.today().isoformat()
    if t == "tomorrow":
        return (date.today() + timedelta(days=1)).isoformat()
    if t == "yesterday":
        return (date.today() - timedelta(days=1)).isoformat()
    return token.strip()[:10]


def _build_sidecar_link(file_path: Path) -> str:
    norm = file_path.resolve().as_posix()
    encoded = urllib.parse.quote(norm, safe="/:")
    return f"sidecar://backoffice-suite/docx_preview/?file={encoded}"


# ---------------------------------------------------------------------------
# Comandi CLI
# ---------------------------------------------------------------------------

def cmd_status(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    stats = query_db_stats(db_path)
    adapter_name = str(cfg.get("adapter") or "miodottore")
    override_path = get_adapter_override_path(adapter_name, user_root=uroot)

    out = {
        "ok": True,
        "enabled": bool(cfg.get("enabled")),
        "adapter": adapter_name,
        "portal_url": cfg.get("portal_url"),
        "gcal_calendar_id": cfg.get("gcal_calendar_id", "primary"),
        "gcal_privacy_mode": cfg.get("gcal_privacy_mode", "standard"),
        "adapter_override_exists": override_path.is_file(),
        "adapter_override_path": str(override_path),
        "database": stats,
    }
    c = stats.get("counts") or {}
    last_s = stats.get("last_sync") or {}
    md = (
        f"### Stato Archivio Studio & Agenda\n"
        f"- **Attivo**: {'Sì' if out['enabled'] else 'No'} | **Modalità/Adapter**: `{adapter_name}` | "
        f"**Calendario Google**: `{out['gcal_calendar_id']}`\n"
        f"- **Archivio locale**: {c.get('patients', 0)} pazienti, {c.get('appointments', 0)} appuntamenti "
        f"({c.get('appointments_future', 0)} futuri, {c.get('appointments_gcal_linked', 0)} collegati a Google Calendar), "
        f"{c.get('clinical_records', 0)} schede cliniche, {c.get('attachments', 0)} allegati, {c.get('billing_records', 0)} documenti contabili\n"
        f"- **Configurazione adapter personalizzata**: {'presente' if out['adapter_override_exists'] else 'non ancora creata'}\n"
        f"- **Ultima sincronizzazione**: {last_s.get('finished_at') or 'mai eseguita'} ({last_s.get('status') or '-'})"
    )
    return _emit(out, md, args.json)


def cmd_setup(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    if args.adapter:
        cfg["adapter"] = args.adapter.strip().lower()
    if args.portal_url:
        cfg["portal_url"] = args.portal_url.strip()
    if args.gcal_id:
        cfg["gcal_calendar_id"] = args.gcal_id.strip()
    if args.privacy_mode:
        cfg["gcal_privacy_mode"] = args.privacy_mode.strip().lower()
    if args.enable:
        cfg["enabled"] = True
    elif args.disable:
        cfg["enabled"] = False
    elif args.adapter:
        cfg["enabled"] = True

    cfg_path = save_studio_config(cfg, uroot)
    init_db(workspace_paths.get_studio_agenda_db(user_root=uroot))

    override_path: Optional[Path] = None
    if args.init_adapter_override:
        override_path = write_starter_adapter_override(cfg["adapter"], user_root=uroot, overwrite=False)

    browser_opened = False
    if args.login_browser:
        chrome_tool = _ENGINE_ROOT / "tools" / "chrome_backoffice.py"
        if chrome_tool.is_file():
            subprocess.run(
                [sys.executable, str(chrome_tool), "show", "--url", str(cfg.get("portal_url") or "https://pro.miodottore.it")],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            browser_opened = True

    out = {
        "ok": True,
        "config_path": str(cfg_path),
        "config": cfg,
        "adapter_override_path": str(override_path) if override_path else "",
        "browser_opened": browser_opened,
    }
    md = (
        f"Configurazione Studio & Agenda aggiornata (`adapter={cfg['adapter']}`, `enabled={cfg['enabled']}`).\n"
        f"- Configurazione: `{cfg_path}`"
    )
    if override_path:
        md += f"\n- File mapping adapter utente: `{override_path}`"
    if browser_opened:
        md += "\n- Finestra browser aperta sul portale per completare l'accesso."
    return _emit(out, md, args.json)


def cmd_adapter_probe(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    adapter_name = (args.adapter or cfg.get("adapter") or "miodottore").strip().lower()
    adapter_cfg = load_adapter_config(adapter_name, user_root=uroot)
    adapter = get_adapter(adapter_name, user_root=uroot, adapter_config=adapter_cfg)
    if not isinstance(adapter, CdpReadOnlyAdapter):
        out = {"ok": False, "error": f"L'adapter '{adapter_name}' non supporta adapter-probe."}
        _emit(out, out["error"], args.json)
        return 1
    try:
        res = adapter.probe(url_override=args.url, wait_ms=args.wait_ms)
        md = (
            f"Analisi portale `{adapter_name}` completata: intercettate {res.get('captured_responses', 0)} risposte.\n"
            f"- Report strutturale: `{res.get('probe_report')}`"
        )
        return _emit(res, md, args.json)
    except StudioAuthRequiredError as exc:
        out = {"ok": False, "needs_login": True, "url": exc.url, "error": str(exc)}
        _emit(out, f"Accesso richiesto sul portale ({exc.url}): {exc}", args.json)
        return 2
    except StudioAdapterError as exc:
        out = {"ok": False, "error": str(exc)}
        _emit(out, f"Errore durante l'analisi del portale: {exc}", args.json)
        return 1


def cmd_sync(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    adapter_name = (args.adapter or cfg.get("adapter") or "miodottore").strip().lower()
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    adapter_cfg = load_adapter_config(adapter_name, user_root=uroot)
    adapter = get_adapter(adapter_name, user_root=uroot, adapter_config=adapter_cfg)

    try:
        bundle = adapter.fetch_bundle(
            mode=args.mode,
            exports_dir=args.exports_dir,
            offline_parse_only=bool(args.offline_parse_only),
        )
        counts = upsert_sync_bundle(db_path, bundle, adapter=adapter_name, mode=args.mode)
        out = {
            "ok": True,
            "adapter": adapter_name,
            "mode": args.mode,
            "database": str(db_path),
            "counts": counts,
        }
        md = (
            f"Sincronizzazione completata (`{adapter_name}`, `{args.mode}`): "
            f"{counts['patients']} pazienti, {counts['appointments']} appuntamenti, "
            f"{counts['clinical_records']} schede cliniche, {counts['attachments']} allegati, "
            f"{counts['billing_records']} documenti contabili."
        )
        return _emit(out, md, args.json)
    except StudioAuthRequiredError as exc:
        record_sync_error(db_path, adapter_name, args.mode, str(exc))
        out = {"ok": False, "needs_login": True, "url": exc.url, "error": str(exc)}
        _emit(out, f"Accesso richiesto sul portale: {exc}", args.json)
        return 2
    except Exception as exc:
        record_sync_error(db_path, adapter_name, args.mode, str(exc))
        out = {"ok": False, "error": str(exc)}
        _emit(out, f"Errore sincronizzazione: {exc}", args.json)
        return 1


def cmd_import(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    adapter_name = (args.adapter or cfg.get("adapter") or "import_files").strip().lower()
    adapter_cfg = load_adapter_config(adapter_name, user_root=uroot)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    att_dir = workspace_paths.get_studio_agenda_attachments_dir(user_root=uroot)

    res = import_paths_to_bundle(
        args.path,
        entity_hint=args.entity,
        adapter_config=adapter_cfg,
        attachments_dir=att_dir,
        copy_attachments=bool(args.copy_attachments),
    )
    counts = upsert_sync_bundle(db_path, res["bundle"], adapter=adapter_name, mode="import")
    out = {
        "ok": True,
        "adapter": adapter_name,
        "database": str(db_path),
        "processed_files": res["processed_files"],
        "warnings": res["warnings"],
        "counts": counts,
    }
    md = (
        f"Importazione completata ({len(res['processed_files'])} file): "
        f"{counts['patients']} pazienti, {counts['appointments']} appuntamenti, "
        f"{counts['clinical_records']} schede cliniche, {counts['attachments']} allegati, "
        f"{counts['billing_records']} documenti contabili."
    )
    return _emit(out, md, args.json)


def cmd_appointments(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    d_from = _parse_date_token(args.date_from)
    d_to = _parse_date_token(args.date_to)
    if args.date:
        d_from = _parse_date_token(args.date)
        if d_from:
            end_d = date.fromisoformat(d_from) + timedelta(days=max(0, int(args.days) - 1))
            d_to = end_d.isoformat()

    items = query_appointments(
        db_path,
        date_from=d_from,
        date_to=d_to,
        status=args.status,
        patient_query=args.patient,
        future_only=bool(args.future_only),
        limit=args.limit,
    )
    rows = [
        [
            it["start_at"],
            it["patient_name"],
            it["service_type"],
            it["location"],
            it["status"],
            "Sì" if it.get("gcal_event_id") else "No",
        ]
        for it in items
    ]
    md = _format_table(["Data/Ora", "Paziente", "Prestazione", "Sede", "Stato", "Google Cal"], rows)
    return _emit({"ok": True, "count": len(items), "items": items}, md, args.json)


def cmd_patients(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    items = query_patients(db_path, query=args.query, fiscal_code=args.fiscal_code, limit=args.limit)
    rows = [[it["id_patient"], it["full_name"], it["fiscal_code"], it["phone"], it["email"]] for it in items]
    md = _format_table(["ID", "Paziente", "Codice Fiscale", "Telefono", "Email"], rows)
    return _emit({"ok": True, "count": len(items), "items": items}, md, args.json)


def cmd_clinical(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    data = query_clinical_records(
        db_path,
        id_patient=args.patient_id,
        patient_query=args.patient,
        limit=args.limit,
    )
    recs = data["records"]
    atts = data["attachments"]
    rows = [[r["record_date"], r.get("patient_name") or r["id_patient"], r["category"], r["title"]] for r in recs]
    md = _format_table(["Data", "Paziente", "Categoria", "Titolo"], rows)
    if atts:
        md += f"\n\nAllegati collegati: {len(atts)}"
    return _emit({"ok": True, "records_count": len(recs), "attachments_count": len(atts), **data}, md, args.json)


def cmd_billing(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    items = query_billing(db_path, id_patient=args.patient_id, unpaid_only=bool(args.unpaid_only), limit=args.limit)
    rows = [[b["doc_date"], b["doc_number"], b.get("patient_name") or "", b["description"], b["amount"], b["status"]] for b in items]
    md = _format_table(["Data", "Numero", "Paziente", "Descrizione", "Importo", "Stato"], rows)
    return _emit({"ok": True, "count": len(items), "items": items}, md, args.json)


def cmd_search(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    items = query_search(db_path, query=args.query, entity_type=args.type, limit=args.limit)
    rows = [[it["entity_type"], it["entity_id"], it["title"], it["body"][:80]] for it in items]
    md = _format_table(["Tipo", "ID", "Titolo", "Dettagli"], rows)
    return _emit({"ok": True, "count": len(items), "items": items}, md, args.json)


def cmd_add_patient(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    rec = create_or_update_patient(
        db_path,
        {
            "source_adapter": "local_only",
            "full_name": args.name,
            "fiscal_code": args.fiscal_code or "",
            "birth_date": args.birth_date or "",
            "phone": args.phone or "",
            "email": args.email or "",
            "address": args.address or "",
            "notes": args.notes or "",
        },
    )
    return _emit({"ok": True, "patient": rec}, f"Paziente salvato: **{rec.get('full_name')}** (`{rec.get('id_patient')}`).", args.json)


def cmd_add_appointment(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    rec = create_or_update_appointment(
        db_path,
        {
            "source_adapter": "local_only",
            "id_patient": args.patient_id or "",
            "patient_name": args.patient or "",
            "start_at": args.start,
            "end_at": args.end or "",
            "duration_min": args.duration,
            "service_type": args.service or "Visita",
            "location": args.location or "",
            "status": args.status or "booked",
            "logistics_notes": args.notes or "",
        },
    )
    return _emit(
        {"ok": True, "appointment": rec},
        f"Appuntamento salvato: **{rec.get('patient_name')}** — {rec.get('start_at')} (`{rec.get('id_appointment')}`).",
        args.json,
    )


def cmd_add_clinical(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    res = add_clinical_record(
        db_path,
        {
            "source_adapter": "local_only",
            "id_patient": args.patient_id or "",
            "patient_name": args.patient or "",
            "record_date": args.date or date.today().isoformat(),
            "category": args.category or "episode",
            "title": args.title,
            "content": args.content,
        },
    )
    return _emit(res, f"Scheda clinica salvata (`{res['id_record']}`).", args.json)


def cmd_sync_gcal(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    cal_id = args.calendar_id or cfg.get("gcal_calendar_id") or "primary"
    privacy_mode = args.privacy_mode or cfg.get("gcal_privacy_mode") or "standard"
    dry_run = not bool(args.apply)

    res = sync_appointments_to_gcal(
        db_path,
        calendar_id=cal_id,
        date_from=_parse_date_token(args.date_from),
        date_to=_parse_date_token(args.date_to),
        future_only=bool(args.future_only),
        privacy_mode=privacy_mode,
        dry_run=dry_run,
        sync_cancellations=bool(args.sync_cancellations),
    )
    prefix = "Anteprima sincronizzazione Google Calendar (nessuna modifica applicata)" if dry_run else "Sincronizzazione Google Calendar completata"
    md = (
        f"### {prefix}\n"
        f"- Calendario: `{cal_id}` | Modalità: `{privacy_mode}`\n"
        f"- Da creare: {res['created']} | Da aggiornare: {res['updated']} | Da rimuovere: {res['cancelled']} | Invariati: {res['skipped']}"
    )
    return _emit(res, md, args.json)


def cmd_import_gcal(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_studio_config(uroot)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    cal_id = args.calendar_id or cfg.get("gcal_calendar_id") or "primary"
    res = import_events_from_gcal(
        db_path,
        calendar_id=cal_id,
        date_from=_parse_date_token(args.date_from),
        date_to=_parse_date_token(args.date_to),
    )
    md = f"Importati {res['counts']['appointments']} appuntamenti da Google Calendar (`{cal_id}`)."
    return _emit(res, md, args.json)


def cmd_sync_rubrica(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    dry_run = not bool(args.apply)
    res = sync_patients_to_rubrica(db_path, user_root=uroot, dry_run=dry_run)
    prefix = "Anteprima sincronizzazione Rubrica" if dry_run else "Rubrica aggiornata"
    md = f"{prefix}: {res['created']} nuovi contatti, {res['updated']} aggiornati, {res['skipped']} invariati."
    return _emit(res, md, args.json)


def cmd_verify_backup(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    res = verify_backup_integrity(db_path)
    c = res.get("counts") or {}
    md = (
        f"### Verifica Integrità Backup Studio\n"
        f"- **Esito**: {'OK' if res['ok'] else 'ATTENZIONE'} (integrità archivio: `{res['integrity_check']}`)\n"
        f"- **Conteggi**: {c.get('patients', 0)} pazienti, {c.get('appointments', 0)} appuntamenti, "
        f"{c.get('clinical_records', 0)} schede cliniche, {c.get('billing_records', 0)} documenti contabili\n"
        f"- **Allegati verificati**: {res['attachments_ok']}/{res['attachments_checked']} "
        f"(mancanti: {len(res['attachments_missing'])}, alterati: {len(res['attachments_corrupted'])})\n"
        f"- **Appuntamenti futuri su Google Calendar**: {res['future_appointments_gcal_linked']}/{res['future_appointments_total']}"
    )
    _emit(res, md, args.json)
    return 0 if res["ok"] else 1


def cmd_switch_local(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    audit = verify_backup_integrity(db_path)
    if not audit["ok"] and not args.force:
        out = {
            "ok": False,
            "error": "Verifica backup non superata. Correggi gli allegati mancanti/alterati o usa --force.",
            "audit": audit,
        }
        _emit(out, out["error"], args.json)
        return 1

    cfg = load_studio_config(uroot)
    prev = cfg.get("adapter")
    cfg["enabled"] = True
    cfg["adapter"] = "local_only"
    cfg_path = save_studio_config(cfg, uroot)
    out = {
        "ok": True,
        "previous_adapter": prev,
        "adapter": "local_only",
        "config_path": str(cfg_path),
        "audit": audit,
    }
    md = (
        f"Passaggio completato: modalità cambiata da `{prev}` a **`local_only`**.\n"
        f"- Tutti i dati storici restano consultabili e aggiornabili direttamente nella Suite."
    )
    return _emit(out, md, args.json)


def cmd_export_view(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_studio_agenda_db(user_root=uroot)
    exp_dir = workspace_paths.get_studio_agenda_exports_dir(user_root=uroot)
    exp_dir.mkdir(parents=True, exist_ok=True)
    fmt = args.format.lower()
    view_type = args.type.lower()

    if fmt == "sqlite":
        init_db(db_path)
        link = _build_sidecar_link(db_path)
        out = {"ok": True, "format": "sqlite", "path": str(db_path), "sidecar_link": link}
        return _emit(out, f"👉 **[Apri Archivio Studio in Data Grid]({link})**", args.json)

    if view_type == "patients":
        items = query_patients(db_path, limit=5000)
        headers = ["ID", "Nome completo", "Codice Fiscale", "Data nascita", "Telefono", "Email", "Indirizzo"]
        rows = [[i["id_patient"], i["full_name"], i["fiscal_code"], i["birth_date"], i["phone"], i["email"], i["address"]] for i in items]
    elif view_type == "backup-summary":
        audit = verify_backup_integrity(db_path)
        c = audit.get("counts") or {}
        headers = ["Metrica", "Valore"]
        rows = [
            ["Integrità archivio", audit["integrity_check"]],
            ["Pazienti", c.get("patients", 0)],
            ["Appuntamenti totali", c.get("appointments", 0)],
            ["Appuntamenti futuri", audit["future_appointments_total"]],
            ["Futuri collegati a Google Calendar", audit["future_appointments_gcal_linked"]],
            ["Schede cliniche", c.get("clinical_records", 0)],
            ["Allegati verificati", f"{audit['attachments_ok']}/{audit['attachments_checked']}"],
            ["Documenti contabili", c.get("billing_records", 0)],
        ]
    else:
        items = query_appointments(
            db_path,
            date_from=_parse_date_token(args.date_from),
            date_to=_parse_date_token(args.date_to),
            limit=5000,
        )
        headers = ["Data/Ora inizio", "Data/Ora fine", "Paziente", "Telefono", "Prestazione", "Sede", "Stato", "Google Calendar"]
        rows = [
            [
                i["start_at"],
                i["end_at"],
                i["patient_name"],
                i["patient_phone"],
                i["service_type"],
                i["location"],
                i["status"],
                "Sì" if i.get("gcal_event_id") else "No",
            ]
            for i in items
        ]

    stamp = date.today().isoformat()
    if fmt == "xlsx":
        try:
            import openpyxl  # type: ignore

            out_file = exp_dir / f"studio_{view_type}_{stamp}.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = view_type[:31]
            ws.append(headers)
            for r in rows:
                ws.append(r)
            wb.save(str(out_file))
        except ImportError:
            fmt = "csv"
            out_file = exp_dir / f"studio_{view_type}_{stamp}.csv"
            with out_file.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh, delimiter=";")
                w.writerow(headers)
                w.writerows(rows)
    else:
        out_file = exp_dir / f"studio_{view_type}_{stamp}.csv"
        with out_file.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(headers)
            w.writerows(rows)

    link = _build_sidecar_link(out_file)
    out = {"ok": True, "format": fmt, "type": view_type, "path": str(out_file), "rows": len(rows), "sidecar_link": link}
    md = f"👉 **[Visualizza ed Edita {out_file.name} in Excel Grid]({link})**"
    return _emit(out, md, args.json)


# ---------------------------------------------------------------------------
# Parser CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Studio Agenda & Pazienti CLI (agnostico + adapter MioDottore)")
    p.add_argument("--user-root", default=None, help="Override cartella utente (test/multi-profilo)")
    p.add_argument("--json", action="store_true", help="Output strutturato JSON")
    sub = p.add_subparsers(dest="command")

    # status
    s_st = sub.add_parser("status", help="Stato configurazione e conteggi archivio")
    s_st.add_argument("--json", action="store_true")

    # setup
    s_set = sub.add_parser("setup", help="Configura o abilita il modulo Studio & Agenda")
    s_set.add_argument("--adapter", choices=["miodottore", "import_files", "local_only", "mock"])
    s_set.add_argument("--portal-url")
    s_set.add_argument("--gcal-id")
    s_set.add_argument("--privacy-mode", choices=["standard", "minimal"])
    s_set.add_argument("--enable", action="store_true")
    s_set.add_argument("--disable", action="store_true")
    s_set.add_argument("--init-adapter-override", action="store_true")
    s_set.add_argument("--login-browser", action="store_true")
    s_set.add_argument("--json", action="store_true")

    # adapter-probe
    s_pr = sub.add_parser("adapter-probe", help="Analizza gli endpoint JSON di un portale in sola lettura via ChromeBackOffice")
    s_pr.add_argument("--adapter")
    s_pr.add_argument("--url")
    s_pr.add_argument("--wait-ms", type=int, default=5000)
    s_pr.add_argument("--json", action="store_true")

    # sync
    s_sy = sub.add_parser("sync", help="Sincronizza dati dall'adapter attivo")
    s_sy.add_argument("--adapter")
    s_sy.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    s_sy.add_argument("--exports-dir")
    s_sy.add_argument("--offline-parse-only", action="store_true")
    s_sy.add_argument("--json", action="store_true")

    # import
    s_im = sub.add_parser("import", help="Importa file/cartelle CSV, XLSX, ICS, JSON, ZIP")
    s_im.add_argument("--path", action="append", required=True, help="Percorso file o cartella (ripetibile)")
    s_im.add_argument("--adapter", default=None)
    s_im.add_argument("--entity", choices=["auto", "patients", "appointments", "clinical", "billing"], default="auto")
    s_im.add_argument("--copy-attachments", action="store_true")
    s_im.add_argument("--json", action="store_true")

    # appointments
    s_ap = sub.add_parser("appointments", help="Consulta gli appuntamenti")
    s_ap.add_argument("--date", default=None)
    s_ap.add_argument("--days", type=int, default=1)
    s_ap.add_argument("--from", dest="date_from", default=None)
    s_ap.add_argument("--to", dest="date_to", default=None)
    s_ap.add_argument("--status", default=None)
    s_ap.add_argument("--patient", default=None)
    s_ap.add_argument("--future-only", action="store_true")
    s_ap.add_argument("--limit", type=int, default=200)
    s_ap.add_argument("--json", action="store_true")

    # patients
    s_pa = sub.add_parser("patients", help="Consulta anagrafica pazienti")
    s_pa.add_argument("--query", default=None)
    s_pa.add_argument("--fiscal-code", default=None)
    s_pa.add_argument("--limit", type=int, default=200)
    s_pa.add_argument("--json", action="store_true")

    # clinical
    s_cl = sub.add_parser("clinical", help="Consulta schede cliniche e allegati di un paziente")
    s_cl.add_argument("--patient-id", default=None)
    s_cl.add_argument("--patient", default=None)
    s_cl.add_argument("--limit", type=int, default=200)
    s_cl.add_argument("--json", action="store_true")

    # billing
    s_bi = sub.add_parser("billing", help="Consulta documenti contabili/prestazioni")
    s_bi.add_argument("--patient-id", default=None)
    s_bi.add_argument("--unpaid-only", action="store_true")
    s_bi.add_argument("--limit", type=int, default=200)
    s_bi.add_argument("--json", action="store_true")

    # search
    s_se = sub.add_parser("search", help="Ricerca full-text FTS5 su tutto l'archivio")
    s_se.add_argument("--query", required=True)
    s_se.add_argument("--type", choices=["patient", "appointment", "clinical_record", "billing"], default=None)
    s_se.add_argument("--limit", type=int, default=50)
    s_se.add_argument("--json", action="store_true")

    # add-patient
    s_ap2 = sub.add_parser("add-patient", help="Aggiunge o aggiorna un paziente in locale")
    s_ap2.add_argument("--name", required=True)
    s_ap2.add_argument("--fiscal-code", default="")
    s_ap2.add_argument("--birth-date", default="")
    s_ap2.add_argument("--phone", default="")
    s_ap2.add_argument("--email", default="")
    s_ap2.add_argument("--address", default="")
    s_ap2.add_argument("--notes", default="")
    s_ap2.add_argument("--json", action="store_true")

    # add-appointment
    s_aa = sub.add_parser("add-appointment", help="Aggiunge un appuntamento in locale")
    s_aa.add_argument("--patient-id", default="")
    s_aa.add_argument("--patient", default="")
    s_aa.add_argument("--start", required=True)
    s_aa.add_argument("--end", default="")
    s_aa.add_argument("--duration", type=int, default=30)
    s_aa.add_argument("--service", default="Visita")
    s_aa.add_argument("--location", default="")
    s_aa.add_argument("--status", default="booked")
    s_aa.add_argument("--notes", default="")
    s_aa.add_argument("--json", action="store_true")

    # add-clinical
    s_ac = sub.add_parser("add-clinical", help="Aggiunge una scheda clinica in locale")
    s_ac.add_argument("--patient-id", default="")
    s_ac.add_argument("--patient", default="")
    s_ac.add_argument("--date", default=None)
    s_ac.add_argument("--category", default="episode")
    s_ac.add_argument("--title", required=True)
    s_ac.add_argument("--content", required=True)
    s_ac.add_argument("--json", action="store_true")

    # sync-gcal
    s_gc = sub.add_parser("sync-gcal", help="Sincronizza appuntamenti su Google Calendar (anteprima di default, --apply per scrivere)")
    s_gc.add_argument("--calendar-id", default=None)
    s_gc.add_argument("--from", dest="date_from", default=None)
    s_gc.add_argument("--to", dest="date_to", default=None)
    s_gc.add_argument("--future-only", action="store_true")
    s_gc.add_argument("--privacy-mode", choices=["standard", "minimal"], default=None)
    s_gc.add_argument("--sync-cancellations", action="store_true")
    s_gc.add_argument("--apply", action="store_true")
    s_gc.add_argument("--json", action="store_true")

    # import-gcal
    s_ig = sub.add_parser("import-gcal", help="Importa eventi da Google Calendar nell'archivio locale")
    s_ig.add_argument("--calendar-id", default=None)
    s_ig.add_argument("--from", dest="date_from", default=None)
    s_ig.add_argument("--to", dest="date_to", default=None)
    s_ig.add_argument("--json", action="store_true")

    # sync-rubrica
    s_sr = sub.add_parser("sync-rubrica", help="Esporta i soli recapiti pazienti nella Rubrica Suite")
    s_sr.add_argument("--apply", action="store_true")
    s_sr.add_argument("--json", action="store_true")

    # verify-backup
    s_vb = sub.add_parser("verify-backup", help="Verifica integrità archivio, SHA-256 allegati e copertura agenda futura")
    s_vb.add_argument("--json", action="store_true")

    # switch-local
    s_sl = sub.add_parser("switch-local", help="Passa in modalità 100% locale post-migrazione preservando tutto lo storico")
    s_sl.add_argument("--force", action="store_true")
    s_sl.add_argument("--json", action="store_true")

    # export-view
    s_ex = sub.add_parser("export-view", help="Esporta prospetti per la Finestra di anteprima")
    s_ex.add_argument("--type", choices=["appointments", "patients", "backup-summary"], default="appointments")
    s_ex.add_argument("--format", choices=["xlsx", "csv", "sqlite"], default="xlsx")
    s_ex.add_argument("--from", dest="date_from", default=None)
    s_ex.add_argument("--to", dest="date_to", default=None)
    s_ex.add_argument("--json", action="store_true")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        args.command = "status"

    dispatch = {
        "status": cmd_status,
        "setup": cmd_setup,
        "adapter-probe": cmd_adapter_probe,
        "sync": cmd_sync,
        "import": cmd_import,
        "appointments": cmd_appointments,
        "patients": cmd_patients,
        "clinical": cmd_clinical,
        "billing": cmd_billing,
        "search": cmd_search,
        "add-patient": cmd_add_patient,
        "add-appointment": cmd_add_appointment,
        "add-clinical": cmd_add_clinical,
        "sync-gcal": cmd_sync_gcal,
        "import-gcal": cmd_import_gcal,
        "sync-rubrica": cmd_sync_rubrica,
        "verify-backup": cmd_verify_backup,
        "switch-local": cmd_switch_local,
        "export-view": cmd_export_view,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
