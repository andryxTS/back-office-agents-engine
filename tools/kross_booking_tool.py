#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/kross_booking_tool.py
---------------------------
CLI unificata 100% READ-ONLY per Kross Booking (PMS / Channel Manager).
Sincronizza in `<USER_ROOT>/data/kross_booking.sqlite` e fornisce query compatte
(Markdown o `--json`) + export verso la Finestra di anteprima (`sidecar://` / `:3016`).
"""

from __future__ import annotations

import argparse
import calendar
import csv
import json
import os
import subprocess
import sys
import urllib.parse
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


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

from tools import credentials_manager, workspace_paths  # noqa: E402
from tools.kross_booking import (  # noqa: E402
    ApiV5ReadOnlyProvider,
    KrossAuthRequiredError,
    KrossProviderError,
    get_provider,
    init_db,
    query_arrivals,
    query_charges,
    query_db_stats,
    query_departures,
    query_property_summary,
    query_reservations,
    query_search,
    upsert_sync_bundle,
)
from tools.kross_booking.db import record_sync_error  # noqa: E402
from tools.kross_booking.providers import DEFAULT_V5_BASE_URL  # noqa: E402


DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "provider": "api_v5",
    "base_url": DEFAULT_V5_BASE_URL,
    "portal_url": "https://app.krossbooking.com",
    "days_back": 30,
    "days_forward": 90,
    "watcher_sync_minutes": 0,
}

KROSS_SECRET_KEYS = (
    "KROSS_HOTEL_ID",
    "KROSS_USERNAME",
    "KROSS_PASSWORD",
    "KROSS_AUTH_TOKEN",
    "KROSS_DEVICE_ID",
    "KROSS_API_KEY",
)


def _resolve_user_root(user_root: Optional[str | Path] = None) -> Path:
    if user_root:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def load_kross_config(user_root: Optional[str | Path] = None) -> Dict[str, Any]:
    cfg_path = workspace_paths.get_kross_config_path(user_root=_resolve_user_root(user_root))
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    return cfg


def save_kross_config(cfg: Dict[str, Any], user_root: Optional[str | Path] = None) -> Path:
    uroot = _resolve_user_root(user_root)
    cfg_path = workspace_paths.get_kross_config_path(user_root=uroot)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    # Rimuove per sicurezza qualsiasi chiave sensibile che non deve mai finire in JSON chiaro
    clean = {k: v for k, v in cfg.items() if k.upper() not in KROSS_SECRET_KEYS and "password" not in k.lower() and "token" not in k.lower()}
    tmp = cfg_path.with_name(f"{cfg_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_path)
    return cfg_path


def _load_kross_secrets() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key in KROSS_SECRET_KEYS:
        val = credentials_manager.get_secret(key)
        if val:
            out[key] = val
    return out


def _save_kross_secrets(updates: Dict[str, str], user_root: Path) -> Dict[str, Any]:
    """Salva i segreti Kross nel Vault cifrato (`secrets.enc`) e/o nella cache locale ufficiale."""
    clean_updates = {k: str(v) for k, v in updates.items() if k in KROSS_SECRET_KEYS and v is not None and str(v) != ""}
    if not clean_updates:
        return {"saved": False, "storage": "none"}

    vault_path = credentials_manager.get_default_vault_path(user_root=user_root)
    passphrase = credentials_manager.resolve_passphrase(user_root=user_root, required=False)

    if passphrase:
        if vault_path.is_file():
            payload = credentials_manager.load_vault(vault_path, passphrase)
        else:
            payload = credentials_manager._empty_payload()
        payload.setdefault("env", {}).update(clean_updates)
        credentials_manager.save_vault(vault_path, payload, passphrase)
        credentials_manager.save_secrets_cache(payload)
        return {"saved": True, "storage": "vault+cache", "vault_path": str(vault_path)}

    # Fallback cache locale cifrata a permessi 0600 se la passphrase vault non è ancora impostata
    cache = credentials_manager.load_secrets_cache()
    cache.setdefault("env", {}).update(clean_updates)
    written = credentials_manager.save_secrets_cache(cache)
    return {
        "saved": True,
        "storage": "cache_only",
        "cache_paths": [str(p) for p in written],
        "note": "Passphrase vault non configurata: segreti salvati nella cache locale OS. Configura secrets.key per cifrarli anche in config/secrets.enc.",
    }


def _parse_date_token(token: Optional[str]) -> str:
    if not token or token.strip().lower() == "today":
        return date.today().isoformat()
    low = token.strip().lower()
    if low == "tomorrow":
        return (date.today() + timedelta(days=1)).isoformat()
    if low == "yesterday":
        return (date.today() - timedelta(days=1)).isoformat()
    return date.fromisoformat(low[:10]).isoformat()


def _month_bounds(month_str: Optional[str]) -> Tuple[str, str]:
    if not month_str:
        today = date.today()
        y, m = today.year, today.month
    else:
        parts = month_str.strip().split("-")
        y, m = int(parts[0]), int(parts[1])
    last_day = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last_day:02d}"


def _sidecar_link(file_path: Path, label: str) -> str:
    norm = str(file_path.resolve()).replace("\\", "/")
    encoded = urllib.parse.quote(norm, safe="/:")
    return f"👉 **[{label}](sidecar://backoffice-suite/docx_preview/?file={encoded})**"


def _emit(data: Any, markdown_text: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        print(markdown_text)
    return 0


def run_sync(
    *,
    user_root: Optional[str | Path] = None,
    mode: str = "incremental",
    days_back: Optional[int] = None,
    days_forward: Optional[int] = None,
    provider_override: Optional[str] = None,
    exports_dir: Optional[str | Path] = None,
    offline_parse_only: bool = False,
) -> Dict[str, Any]:
    """Funzione Python richiamabile sia da CLI sia dal gancio 0-token del Watcher."""
    uroot = _resolve_user_root(user_root)
    cfg = load_kross_config(uroot)
    provider_name = str(provider_override or cfg.get("provider") or "api_v5").strip().lower()
    d_back = int(days_back if days_back is not None else cfg.get("days_back") or 30)
    d_fwd = int(days_forward if days_forward is not None else cfg.get("days_forward") or 90)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    exp_dir = Path(exports_dir).expanduser().resolve() if exports_dir else workspace_paths.get_kross_exports_dir(user_root=uroot)
    started_at = datetime.now(timezone.utc).isoformat()

    secrets = _load_kross_secrets()

    def _on_token_refresh(new_token: str) -> None:
        _save_kross_secrets({"KROSS_AUTH_TOKEN": new_token}, uroot)

    try:
        provider = get_provider(
            provider_name,
            config=cfg,
            secrets=secrets,
            exports_dir=exp_dir,
            on_token_refresh=_on_token_refresh,
            offline_parse_only=offline_parse_only,
        )
        bundle = provider.fetch_bundle(days_back=d_back, days_forward=d_fwd, mode=mode)
        return upsert_sync_bundle(
            db_path=db_path,
            bundle=bundle,
            provider=provider.name,
            mode=mode,
            started_at=started_at,
        )
    except KrossAuthRequiredError as exc:
        record_sync_error(db_path, provider_name, mode, str(exc), started_at=started_at)
        return {
            "ok": False,
            "needs_auth": True,
            "provider": provider_name,
            "error": str(exc),
            "challenge": exc.challenge,
        }
    except Exception as exc:
        record_sync_error(db_path, provider_name, mode, str(exc), started_at=started_at)
        return {
            "ok": False,
            "provider": provider_name,
            "error": str(exc),
        }


# ---------------------------------------------------------------------------
# Sottocomandi CLI
# ---------------------------------------------------------------------------

def cmd_auth_setup(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_kross_config(uroot)

    if args.provider:
        cfg["provider"] = args.provider
    if args.base_url:
        cfg["base_url"] = args.base_url
    if args.portal_url:
        cfg["portal_url"] = args.portal_url
    if args.watcher_sync_minutes is not None:
        cfg["watcher_sync_minutes"] = max(0, int(args.watcher_sync_minutes))
    if args.enable:
        cfg["enabled"] = True
    elif args.disable:
        cfg["enabled"] = False
    elif args.hotel_id or args.provider:
        cfg["enabled"] = True

    cfg_path = save_kross_config(cfg, uroot)

    sec_updates: Dict[str, str] = {}
    if args.hotel_id:
        sec_updates["KROSS_HOTEL_ID"] = args.hotel_id.strip()
    if args.username:
        sec_updates["KROSS_USERNAME"] = args.username.strip()
    if args.password:
        sec_updates["KROSS_PASSWORD"] = args.password
    if args.api_key:
        sec_updates["KROSS_API_KEY"] = args.api_key.strip()

    existing_sec = _load_kross_secrets()
    if not existing_sec.get("KROSS_DEVICE_ID"):
        sec_updates["KROSS_DEVICE_ID"] = str(uuid.uuid4())

    sec_res = _save_kross_secrets(sec_updates, uroot)
    auth_result: Optional[Dict[str, Any]] = None

    if args.login_browser or (cfg["provider"] == "cdp_fallback" and args.login_browser):
        chrome_tool = _ENGINE_ROOT / "tools" / "chrome_backoffice.py"
        if chrome_tool.is_file():
            subprocess.run(
                [sys.executable, str(chrome_tool), "show", "--url", cfg["portal_url"]],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
        auth_result = {
            "ok": True,
            "mode": "cdp_browser_show",
            "message": "Finestra browser aperta sul portale Kross Booking per l'accesso iniziale.",
        }
    elif cfg["provider"] == "api_v5" and (args.verify_login or args.otp or args.id_otp):
        merged_sec = {**existing_sec, **sec_updates}
        prov = ApiV5ReadOnlyProvider(
            hotel_id=merged_sec.get("KROSS_HOTEL_ID", ""),
            username=merged_sec.get("KROSS_USERNAME", ""),
            password=merged_sec.get("KROSS_PASSWORD", ""),
            device_id=merged_sec.get("KROSS_DEVICE_ID", ""),
            api_key=merged_sec.get("KROSS_API_KEY", ""),
            base_url=cfg["base_url"],
            on_token_refresh=lambda tok: _save_kross_secrets({"KROSS_AUTH_TOKEN": tok}, uroot),
        )
        try:
            auth_result = prov.authenticate(
                otp=args.otp,
                id_otp=args.id_otp,
                otp_channel=args.otp_channel,
            )
            if "auth_token" in auth_result:
                auth_result = {**auth_result, "auth_token": "***saved***"}
        except Exception as exc:
            auth_result = {"ok": False, "error": str(exc)}

    out = {
        "ok": True,
        "config_path": str(cfg_path),
        "config": cfg,
        "secrets_storage": sec_res,
        "auth": auth_result,
    }
    md = (
        f"Configurazione Kross Booking aggiornata (`provider={cfg['provider']}`, `enabled={cfg['enabled']}`).\n"
        f"- File configurazione: `{cfg_path}`\n"
        f"- Credenziali salvate: `{sec_res.get('storage')}`"
    )
    if auth_result:
        md += f"\n- Esito autenticazione: `{auth_result.get('message') or ('OK' if auth_result.get('ok') else auth_result.get('error'))}`"
    return _emit(out, md, args.json)


def cmd_status(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_kross_config(uroot)
    sec = _load_kross_secrets()
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    db_stats = query_db_stats(db_path)

    out = {
        "ok": True,
        "enabled": bool(cfg.get("enabled")),
        "provider": cfg.get("provider"),
        "watcher_sync_minutes": int(cfg.get("watcher_sync_minutes") or 0),
        "credentials": {
            "hotel_id_set": bool(sec.get("KROSS_HOTEL_ID")),
            "username_set": bool(sec.get("KROSS_USERNAME")),
            "password_set": bool(sec.get("KROSS_PASSWORD")),
            "auth_token_set": bool(sec.get("KROSS_AUTH_TOKEN")),
            "device_id_set": bool(sec.get("KROSS_DEVICE_ID")),
        },
        "database": db_stats,
    }
    counts = db_stats.get("counts") or {}
    last_s = db_stats.get("last_sync") or {}
    md = (
        f"### Stato Kross Booking\n"
        f"- **Attivo**: {'Sì' if out['enabled'] else 'No'} | **Provider**: `{out['provider']}` | **Sync Watcher**: {out['watcher_sync_minutes']} min\n"
        f"- **Credenziali**: hotel_id={'✓' if out['credentials']['hotel_id_set'] else '✗'}, "
        f"utente={'✓' if out['credentials']['username_set'] else '✗'}, "
        f"sessione={'✓' if out['credentials']['auth_token_set'] else '✗'}\n"
        f"- **Archivio locale**: {counts.get('properties', 0)} unità, {counts.get('reservations', 0)} prenotazioni, "
        f"{counts.get('charges_payments', 0)} movimenti\n"
        f"- **Ultima sincronizzazione**: {last_s.get('finished_at') or 'mai eseguita'} ({last_s.get('status') or '-'})"
    )
    return _emit(out, md, args.json)


def cmd_sync(args: argparse.Namespace) -> int:
    res = run_sync(
        user_root=args.user_root,
        mode=args.mode,
        days_back=args.days_back,
        days_forward=args.days_forward,
        provider_override=args.provider,
        exports_dir=args.exports_dir,
        offline_parse_only=bool(args.offline_parse_only),
    )
    if res.get("ok"):
        c = res.get("counts") or {}
        md = (
            f"Sincronizzazione Kross Booking completata (`{res['provider']}`, `{res['mode']}`): "
            f"{c.get('properties', 0)} unità, {c.get('reservations', 0)} prenotazioni, "
            f"{c.get('guests', 0)} ospiti, {c.get('charges_payments', 0)} addebiti/pagamenti, "
            f"{c.get('checklists_contracts', 0)} checklist/contratti."
        )
    else:
        md = f"Sincronizzazione Kross Booking non completata: {res.get('error')}"
    _emit(res, md, args.json)
    return 0 if res.get("ok") else 1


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


def cmd_arrivals(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    d_from = _parse_date_token(args.date)
    d_to = (date.fromisoformat(d_from) + timedelta(days=max(0, int(args.days) - 1))).isoformat()
    rows = query_arrivals(db_path, d_from, d_to, property_filter=args.property)
    table = _format_table(
        ["Arrivo", "Unità", "Ospite", "Canale", "Notti", "Saldo", "Pendenti", "Note"],
        [
            [
                r["arrival"],
                r["property_name"],
                r["guest_name"],
                r["channel"],
                r["nights"],
                f"€ {r['balance_due']:.2f}",
                r.get("pending_items", 0),
                (r.get("notes") or "")[:40],
            ]
            for r in rows
        ],
    )
    return _emit({"ok": True, "date_from": d_from, "date_to": d_to, "count": len(rows), "items": rows}, f"### Arrivi ({d_from} → {d_to})\n{table}", args.json)


def cmd_departures(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    d_from = _parse_date_token(args.date)
    d_to = (date.fromisoformat(d_from) + timedelta(days=max(0, int(args.days) - 1))).isoformat()
    rows = query_departures(db_path, d_from, d_to, property_filter=args.property)
    table = _format_table(
        ["Partenza", "Unità", "Ospite", "Canale", "Saldo", "Checklist aperte", "Note"],
        [
            [
                r["departure"],
                r["property_name"],
                r["guest_name"],
                r["channel"],
                f"€ {r['balance_due']:.2f}",
                r.get("open_checklists", 0),
                (r.get("notes") or "")[:40],
            ]
            for r in rows
        ],
    )
    return _emit({"ok": True, "date_from": d_from, "date_to": d_to, "count": len(rows), "items": rows}, f"### Partenze ({d_from} → {d_to})\n{table}", args.json)


def cmd_reservations(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    rows = query_reservations(
        db_path,
        date_from=args.date_from,
        date_to=args.date_to,
        status=args.status,
        channel=args.channel,
        property_filter=args.property,
        reservation_id=args.id,
        limit=args.limit,
    )
    table = _format_table(
        ["ID", "Codice", "Arrivo", "Partenza", "Unità", "Ospite", "Canale", "Stato", "Totale", "Saldo"],
        [
            [
                r["id_reservation"],
                r["cod_reservation"],
                r["arrival"],
                r["departure"],
                r["property_name"],
                r["guest_name"],
                r["channel"],
                r["status"],
                f"€ {r['total_amount']:.2f}",
                f"€ {r['balance_due']:.2f}",
            ]
            for r in rows
        ],
    )
    return _emit({"ok": True, "count": len(rows), "items": rows}, f"### Prenotazioni ({len(rows)})\n{table}", args.json)


def cmd_property_summary(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    if args.date_from and args.date_to:
        d_from, d_to = args.date_from, args.date_to
    else:
        d_from, d_to = _month_bounds(args.month)
    rows = query_property_summary(db_path, d_from, d_to, property_filter=args.property)
    table = _format_table(
        ["Unità", "Proprietario", "Pren.", "Notti", "Lordo", "Incassato", "Saldo", "Tassa Sogg."],
        [
            [
                r["property_name"],
                r["owner_name"],
                r["reservations_count"],
                r["total_nights"],
                f"€ {r['gross_total']:.2f}",
                f"€ {r['paid_total']:.2f}",
                f"€ {r['balance_total']:.2f}",
                f"€ {r['city_tax_total']:.2f}",
            ]
            for r in rows
        ],
    )
    return _emit(
        {"ok": True, "date_from": d_from, "date_to": d_to, "count": len(rows), "items": rows},
        f"### Riepilogo Unità ({d_from} → {d_to})\n{table}",
        args.json,
    )


def cmd_charges(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    rows = query_charges(
        db_path,
        reservation_id=args.reservation,
        date_from=args.date_from,
        date_to=args.date_to,
        unpaid_only=bool(args.unpaid_only),
        limit=args.limit,
    )
    table = _format_table(
        ["Data", "Prenotazione", "Ospite", "Tipo", "Descrizione", "Importo", "Stato"],
        [
            [
                r["entry_date"],
                r["cod_reservation"] or r["id_reservation"],
                r["guest_name"],
                r["entry_type"],
                r["description"],
                f"€ {r['amount']:.2f}",
                r["status"],
            ]
            for r in rows
        ],
    )
    return _emit({"ok": True, "count": len(rows), "items": rows}, f"### Addebiti & Pagamenti ({len(rows)})\n{table}", args.json)


def cmd_search(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)
    rows = query_search(db_path, args.query, limit=args.limit)
    table = _format_table(
        ["ID", "Codice", "Arrivo", "Partenza", "Unità", "Ospite", "Canale", "Saldo"],
        [
            [
                r["id_reservation"],
                r["cod_reservation"],
                r["arrival"],
                r["departure"],
                r["property_name"],
                r["guest_name"],
                r["channel"],
                f"€ {r['balance_due']:.2f}",
            ]
            for r in rows
        ],
    )
    return _emit({"ok": True, "query": args.query, "count": len(rows), "items": rows}, f"### Risultati ricerca `{args.query}` ({len(rows)})\n{table}", args.json)


def cmd_export_view(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    db_path = workspace_paths.get_kross_booking_db(user_root=uroot)

    if args.format == "sqlite":
        init_db(db_path)
        link = _sidecar_link(db_path, f"Apri Registro Live {db_path.name} in Data Grid")
        out = {"ok": True, "format": "sqlite", "file": str(db_path), "link": link}
        return _emit(out, link, args.json)

    # Estrae righe in base al tipo di vista
    if args.type == "property-summary":
        d_from, d_to = (args.date_from, args.date_to) if (args.date_from and args.date_to) else _month_bounds(args.month)
        rows = query_property_summary(db_path, d_from, d_to, property_filter=args.property)
    elif args.type == "arrivals":
        d_from = _parse_date_token(args.date_from or "today")
        d_to = _parse_date_token(args.date_to) if args.date_to else d_from
        rows = query_arrivals(db_path, d_from, d_to, property_filter=args.property)
    elif args.type == "departures":
        d_from = _parse_date_token(args.date_from or "today")
        d_to = _parse_date_token(args.date_to) if args.date_to else d_from
        rows = query_departures(db_path, d_from, d_to, property_filter=args.property)
    elif args.type == "charges":
        rows = query_charges(db_path, date_from=args.date_from, date_to=args.date_to, unpaid_only=bool(args.unpaid_only), limit=500)
    else:
        rows = query_reservations(db_path, date_from=args.date_from, date_to=args.date_to, property_filter=args.property, limit=500)

    exp_dir = workspace_paths.get_kross_exports_dir(user_root=uroot)
    exp_dir.mkdir(parents=True, exist_ok=True)
    stamp = date.today().isoformat()
    base_name = f"kross_{args.type.replace('-', '_')}_{stamp}"

    headers = list(rows[0].keys()) if rows else ["info"]
    target_path: Path
    actual_format = "xlsx"
    try:
        import openpyxl  # type: ignore

        target_path = exp_dir / f"{base_name}.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = args.type[:31]
        ws.append(headers)
        for r in rows:
            ws.append([r.get(h, "") for h in headers])
        wb.save(str(target_path))
    except ImportError:
        actual_format = "csv"
        target_path = exp_dir / f"{base_name}.csv"
        with target_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers, delimiter=";")
            writer.writeheader()
            for r in rows:
                writer.writerow(r)

    link = _sidecar_link(target_path, f"Visualizza ed Edita {target_path.name} in Excel Grid")
    out = {
        "ok": True,
        "type": args.type,
        "format": actual_format,
        "rows_exported": len(rows),
        "file": str(target_path),
        "link": link,
    }
    return _emit(out, f"{link}\n\nEsportate **{len(rows)}** righe ({args.type}).", args.json)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Kross Booking READ-ONLY CLI (Back-Office Suite)")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="Output JSON compatto")
        p.add_argument("--user-root", default=None, help="Override <USER_ROOT> (per test isolati)")

    p_auth = sub.add_parser("auth-setup", help="Configura provider e salva credenziali nel Vault")
    add_common(p_auth)
    p_auth.add_argument("--provider", choices=("api_v5", "cdp_fallback", "mock"))
    p_auth.add_argument("--hotel-id")
    p_auth.add_argument("--username")
    p_auth.add_argument("--password")
    p_auth.add_argument("--api-key")
    p_auth.add_argument("--base-url")
    p_auth.add_argument("--portal-url")
    p_auth.add_argument("--otp")
    p_auth.add_argument("--id-otp")
    p_auth.add_argument("--otp-channel")
    p_auth.add_argument("--watcher-sync-minutes", type=int)
    p_auth.add_argument("--verify-login", action="store_true")
    p_auth.add_argument("--login-browser", action="store_true")
    p_auth.add_argument("--enable", action="store_true")
    p_auth.add_argument("--disable", action="store_true")
    p_auth.set_defaults(func=cmd_auth_setup)

    p_st = sub.add_parser("status", help="Mostra stato configurazione, credenziali e archivio locale")
    add_common(p_st)
    p_st.set_defaults(func=cmd_status)

    p_sy = sub.add_parser("sync", help="Sincronizza i dati Kross Booking nel DB SQLite locale")
    add_common(p_sy)
    p_sy.add_argument("--mode", choices=("incremental", "full"), default="incremental")
    p_sy.add_argument("--days-back", type=int, default=None)
    p_sy.add_argument("--days-forward", type=int, default=None)
    p_sy.add_argument("--provider", choices=("api_v5", "cdp_fallback", "mock"), default=None)
    p_sy.add_argument("--exports-dir", default=None)
    p_sy.add_argument("--offline-parse-only", action="store_true")
    p_sy.set_defaults(func=cmd_sync)

    p_arr = sub.add_parser("arrivals", help="Elenco arrivi previsti")
    add_common(p_arr)
    p_arr.add_argument("--date", default="today")
    p_arr.add_argument("--days", type=int, default=1)
    p_arr.add_argument("--property", default=None)
    p_arr.set_defaults(func=cmd_arrivals)

    p_dep = sub.add_parser("departures", help="Elenco partenze previste")
    add_common(p_dep)
    p_dep.add_argument("--date", default="today")
    p_dep.add_argument("--days", type=int, default=1)
    p_dep.add_argument("--property", default=None)
    p_dep.set_defaults(func=cmd_departures)

    p_res = sub.add_parser("reservations", help="Elenco prenotazioni filtrate")
    add_common(p_res)
    p_res.add_argument("--from", dest="date_from", default=None)
    p_res.add_argument("--to", dest="date_to", default=None)
    p_res.add_argument("--status", default=None)
    p_res.add_argument("--channel", default=None)
    p_res.add_argument("--property", default=None)
    p_res.add_argument("--id", type=int, default=None)
    p_res.add_argument("--limit", type=int, default=50)
    p_res.set_defaults(func=cmd_reservations)

    p_sum = sub.add_parser("property-summary", help="Riepilogo mensile/periodo per unità (rendiconti proprietari)")
    add_common(p_sum)
    p_sum.add_argument("--month", default=None, help="Formato YYYY-MM")
    p_sum.add_argument("--from", dest="date_from", default=None)
    p_sum.add_argument("--to", dest="date_to", default=None)
    p_sum.add_argument("--property", default=None)
    p_sum.set_defaults(func=cmd_property_summary)

    p_ch = sub.add_parser("charges", help="Addebiti, pagamenti e saldi aperti")
    add_common(p_ch)
    p_ch.add_argument("--reservation", type=int, default=None)
    p_ch.add_argument("--from", dest="date_from", default=None)
    p_ch.add_argument("--to", dest="date_to", default=None)
    p_ch.add_argument("--unpaid-only", action="store_true")
    p_ch.add_argument("--limit", type=int, default=100)
    p_ch.set_defaults(func=cmd_charges)

    p_sr = sub.add_parser("search", help="Ricerca FTS5 istantanea su prenotazioni e ospiti")
    add_common(p_sr)
    p_sr.add_argument("--query", required=True)
    p_sr.add_argument("--limit", type=int, default=20)
    p_sr.set_defaults(func=cmd_search)

    p_ex = sub.add_parser("export-view", help="Esporta vista in Excel o apre il DB in Data Grid (:3016)")
    add_common(p_ex)
    p_ex.add_argument("--type", choices=("reservations", "arrivals", "departures", "property-summary", "charges"), default="reservations")
    p_ex.add_argument("--format", choices=("xlsx", "sqlite"), default="xlsx")
    p_ex.add_argument("--month", default=None)
    p_ex.add_argument("--from", dest="date_from", default=None)
    p_ex.add_argument("--to", dest="date_to", default=None)
    p_ex.add_argument("--property", default=None)
    p_ex.add_argument("--unpaid-only", action="store_true")
    p_ex.set_defaults(func=cmd_export_view)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        err = {"ok": False, "error": str(exc), "hint": "Esegui prima `python tools/kross_booking_tool.py sync`."}
        _emit(err, f"Archivio Kross Booking non ancora sincronizzato: {exc}", getattr(args, "json", False))
        return 1
    except Exception as exc:
        err = {"ok": False, "error": str(exc)}
        _emit(err, f"Errore Kross Booking: {exc}", getattr(args, "json", False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
