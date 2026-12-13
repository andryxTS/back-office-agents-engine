#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI unificata del Motore Universale di Riconciliazione Multi-Sorgente."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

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

TOOLS_DIR = Path(__file__).resolve().parents[1]
ENGINE_ROOT = TOOLS_DIR.parent
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools.reconciliation.adapters.loader import (  # noqa: E402
    apply_status_update,
    load_dataset_from_config,
    validate_sources_config,
)
from tools.reconciliation.matcher import load_rules, reconcile_dataset  # noqa: E402
from tools.reconciliation.models import parse_date  # noqa: E402
from tools.reconciliation.outputs import generate_outputs, render_markdown_report  # noqa: E402


def cmd_run(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    sources_path = Path(args.sources).resolve()
    rules_path = Path(args.rules).resolve() if args.rules else (sources_path.parent / "rules.json")
    dataset = load_dataset_from_config(sources_path, phase=args.phase)
    rules = load_rules(rules_path if rules_path.is_file() else None)
    ref_date = parse_date(args.date) if args.date else None

    report = reconcile_dataset(dataset, rules=rules, reference_date=ref_date)

    if args.out_dir:
        out_dir = Path(args.out_dir).resolve()
    else:
        out_dir = sources_path.parent / f"Output_{dataset.profile_name}"

    outputs = generate_outputs(report, dataset, out_dir=out_dir, sync_todo=bool(args.sync_todo))
    elapsed = round(time.perf_counter() - t0, 3)

    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "elapsed_seconds": elapsed,
                    "report": report.to_dict(),
                    "outputs": outputs,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(render_markdown_report(report, outputs))
        print(f"⏱️ Completato in {elapsed:.3f}s | Output salvati in: {out_dir}")
    return 0


def cmd_apply_match(args: argparse.Namespace) -> int:
    sources_path = Path(args.sources).resolve()
    res = apply_status_update(
        sources_path=sources_path,
        doc_id=args.doc_id,
        new_status=args.new_status,
        notify_3016=not args.no_notify_3016,
        phase=args.phase,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"✅ Aggiornato '{res['doc_id']}' -> '{res['new_value']}' ({res['backend']})")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    sources_path = Path(args.sources).resolve()
    res = validate_sources_config(sources_path, phase=args.phase)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        status = "OK" if res["ok"] else "ERRORI"
        print(f"Validazione sorgenti ({res.get('profile_name')}): {status}")
        for c in res["checks"]:
            mark = "✅" if c["ok"] else "❌"
            print(f"  {mark} {c['source']} ({c['type']}): {c.get('path') or c.get('spreadsheet_id')}")
    return 0 if res["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="CLI Motore Universale di Riconciliazione Multi-Sorgente")
    sub = p.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Esegue riconciliazione, cashflow, SEPA e Safe Drafts")
    p_run.add_argument("--sources", required=True, help="Percorso file sources.json")
    p_run.add_argument("--phase", type=int, choices=[1, 2, 3], default=None, help="Fase progressiva opzionale (1, 2 o 3)")
    p_run.add_argument("--rules", default=None, help="Percorso file rules.json (default: rules.json adiacente)")
    p_run.add_argument("--out-dir", default=None, help="Cartella output bozze/SEPA/report")
    p_run.add_argument("--date", default=None, help="Data riferimento YYYY-MM-DD (default: oggi)")
    p_run.add_argument("--sync-todo", action="store_true", help="Sincronizza promemoria su Google Keep/ToDo")
    p_run.add_argument("--json", action="store_true", help="Output JSON strutturato")
    p_run.set_defaults(func=cmd_run)

    p_app = sub.add_parser("apply-match", help="Aggiorna stato fattura sulla sorgente (Excel o Google Sheet)")
    p_app.add_argument("--sources", required=True, help="Percorso file sources.json")
    p_app.add_argument("--phase", type=int, choices=[1, 2, 3], default=None, help="Fase progressiva opzionale (1, 2 o 3)")
    p_app.add_argument("--doc-id", required=True, help="Numero fattura (es. FT-2026/108)")
    p_app.add_argument("--new-status", default="Pagata", help="Nuovo stato (default: Pagata)")
    p_app.add_argument("--no-notify-3016", action="store_true", help="Non inviare ping SSE a :3016")
    p_app.add_argument("--json", action="store_true", help="Output JSON")
    p_app.set_defaults(func=cmd_apply_match)

    p_val = sub.add_parser("validate-sources", help="Verifica raggiungibilità sorgenti configurate")
    p_val.add_argument("--sources", required=True, help="Percorso file sources.json")
    p_val.add_argument("--phase", type=int, choices=[1, 2, 3], default=None, help="Fase progressiva opzionale (1, 2 o 3)")
    p_val.add_argument("--json", action="store_true", help="Output JSON")
    p_val.set_defaults(func=cmd_validate)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
