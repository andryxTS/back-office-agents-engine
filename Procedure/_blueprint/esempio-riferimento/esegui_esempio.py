#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
esegui_esempio.py - Motore CLI di riferimento conforme al Blueprint Standard v2.0.
Dimostra: encoding UTF-8 Windows, risoluzione dinamica ENGINE_ROOT/tools.workspace_paths
(modello Dual-Repo Fratelli + fallback ./utente/), caricamento JSON esterno,
flag --json, --dry-run e output a 2 sezioni.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPT_DIR / "config_esempio.json"


def resolve_engine_root(start_file: Optional[Path] = None) -> Optional[Path]:
    """
    Risolve dinamicamente la root dell'Engine (back-office-agents-suite) sia quando
    la procedura risiede in un repo fratello (back-office-utente-<nome>/procedure/PROC-xxx/)
    sia nel fallback locale (./utente/procedure/PROC-xxx/) o dentro _blueprint/.
    """
    env_engine = os.environ.get("BACKOFFICE_ENGINE_DIR", "").strip()
    if env_engine:
        candidate = Path(env_engine).expanduser().resolve()
        if (candidate / "tools" / "workspace_paths.py").is_file() or (candidate / "Procedure" / "_blueprint").is_dir():
            return candidate

    resolved = (start_file or Path(__file__)).resolve()
    # 1. Risale nei parents (Engine, _sistema/, _blueprint/, fallback ./utente/)
    for parent in resolved.parents:
        if (parent / "tools" / "workspace_paths.py").is_file():
            return parent

    # 2. Cerca nelle cartelle sorelle (Dual-Repo Fratelli: back-office-utente-<nome>/ -> back-office-agents-suite/)
    for parent in resolved.parents:
        preferred = parent / "back-office-agents-suite"
        if (preferred / "tools" / "workspace_paths.py").is_file():
            return preferred
        if parent.is_dir():
            for sibling in sorted(parent.iterdir()):
                if sibling.is_dir() and (sibling / "tools" / "workspace_paths.py").is_file():
                    return sibling

    # Fallback strutturale se tools/workspace_paths.py non è presente (es. test isolato)
    for parent in resolved.parents:
        if (parent / "Procedure" / "_blueprint").is_dir():
            return parent
    return None


def resolve_workspace_context() -> Dict[str, Any]:
    """Carica il contesto ENGINE_ROOT / USER_ROOT tramite tools.workspace_paths se disponibile."""
    engine_root = resolve_engine_root()
    ctx: Dict[str, Any] = {
        "engine_root": str(engine_root) if engine_root else None,
        "user_root": None,
        "is_external_user_repo": False,
        "resolver": "fallback",
    }
    if engine_root and (engine_root / "tools" / "workspace_paths.py").is_file():
        if str(engine_root) not in sys.path:
            sys.path.insert(0, str(engine_root))
        from tools.workspace_paths import get_engine_root, get_user_root, is_external_user_repo

        resolved_engine = get_engine_root()
        resolved_user = get_user_root(resolved_engine)
        ctx.update({
            "engine_root": str(resolved_engine),
            "user_root": str(resolved_user),
            "is_external_user_repo": bool(is_external_user_repo(resolved_engine)),
            "resolver": "tools.workspace_paths",
        })
    return ctx


def load_config(config_path: Path = DEFAULT_CONFIG) -> Dict[str, Any]:
    """Carica le regole esterne da JSON con gestione esplicita errori."""
    if not config_path.is_file():
        raise FileNotFoundError(f"File configurazione non trovato: {config_path}")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def evaluate_items(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Valuta le voci applicando le soglie configurate."""
    threshold = float(cfg.get("soglia_alert", 100.0))
    items = cfg.get("voci_esempio", [])
    alerts = [item for item in items if float(item.get("valore", 0)) > threshold]
    return {
        "blueprint_version": cfg.get("versione_blueprint", "2.0"),
        "soglia_alert": threshold,
        "totale_voci": len(items),
        "alert_rilevati": len(alerts),
        "alerts": alerts,
        "voci": items,
    }


def format_report(summary: Dict[str, Any], dry_run: bool = False) -> str:
    """Genera il report canonico a 2 sezioni."""
    lines = []
    if summary["alert_rilevati"] > 0:
        lines.append("> [!IMPORTANT]")
        lines.append(f"> ### 🚨 PROMEMORIA ATTIVO: Soglia Alert Superata ({summary['alert_rilevati']} voci)")
        lines.append(f"> - **Condizione rilevata**: Rilevati elementi oltre soglia {summary['soglia_alert']}")
        lines.append("> - 👉 **Azione Operativa Richiesta**: Verificare le voci segnalate in Sezione 2.")
        lines.append("")

    lines.append(f"## 📋 SEZIONE 1: SINTESI ESECUTIVA ({'DRY-RUN' if dry_run else 'LIVE'})")
    lines.append(f"- **Blueprint Standard**: v{summary['blueprint_version']}")
    lines.append(f"- **Voci elaborate**: {summary['totale_voci']} | **Alert**: {summary['alert_rilevati']}")
    lines.append("")
    lines.append("## 🔍 SEZIONE 2: DETTAGLIO TECNICO & VERIFICHE")
    ws = summary.get("workspace", {})
    if ws.get("engine_root"):
        lines.append(f"- **Resolver**: `{ws.get('resolver')}` | **Engine**: `{ws.get('engine_root')}`")
    for v in summary["voci"]:
        flag = "⚠️ ALERT" if float(v.get("valore", 0)) > summary["soglia_alert"] else "✅ OK"
        lines.append(f"- `{v['codice']}` — {v['descrizione']}: {v['valore']} ({flag})")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Motore esempio Blueprint Standard v2.0")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="Percorso config JSON")
    parser.add_argument("--json", action="store_true", help="Restituisce output JSON strutturato")
    parser.add_argument("--dry-run", action="store_true", help="Esegue in sola simulazione")
    args = parser.parse_args()

    cfg = load_config(Path(args.config))
    summary = evaluate_items(cfg)
    summary["dry_run"] = args.dry_run
    summary["workspace"] = resolve_workspace_context()

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(format_report(summary, dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
