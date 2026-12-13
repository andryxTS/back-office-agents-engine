#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Helper comuni per gli adapter di tools/reconciliation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

ENGINE_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_GSHEETS_FALLBACK = (
    Path.home() / ".gemini" / "config" / "plugins" / "gsheets" / "skills" / "gsheets" / "scripts" / "gsheets.cmd"
)


def resolve_path(raw_path: str, base_dir: Path) -> Path:
    """Risolve un percorso relativo rispetto a base_dir (o ENGINE_ROOT se non trovato)."""
    p = Path(raw_path).expanduser()
    if p.is_absolute():
        return p.resolve()
    cand = (base_dir / p).resolve()
    if cand.exists():
        return cand
    cand_engine = (ENGINE_ROOT / p).resolve()
    if cand_engine.exists():
        return cand_engine
    return cand


def find_gsheets_cmd() -> str:
    """Individua la CLI gsheets su Windows/Linux (preferendo lo script locale autenticato se presente)."""
    env_override = os.environ.get("GSHEETS_CMD", "").strip()
    if env_override and Path(env_override).exists():
        return env_override
    if DEFAULT_GSHEETS_FALLBACK.is_file():
        return str(DEFAULT_GSHEETS_FALLBACK)
    found = shutil.which("gsheets")
    if found:
        return found
    raise FileNotFoundError(
        "CLI 'gsheets' non trovata nel PATH né in "
        f"{DEFAULT_GSHEETS_FALLBACK}. Verificare plugin gsheets."
    )


def run_gsheets_cmd(args: List[str], timeout: int = 35) -> Any:
    """Esegue un comando gsheets CLI e restituisce JSON (se '--json' nei flag) o testo."""
    cmd_bin = find_gsheets_cmd()
    full_cmd = [cmd_bin, *args]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        full_cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Errore gsheets ({proc.returncode}): {err_msg}")
    out = (proc.stdout or "").strip()
    if "--json" in args:
        if not out:
            return {}
        idx_obj = out.find("{")
        idx_arr = out.find("[")
        candidates = [i for i in (idx_obj, idx_arr) if i != -1]
        if candidates:
            try:
                return json.loads(out[min(candidates):])
            except json.JSONDecodeError:
                pass
        return {"raw_output": out}
    return out


def extract_mapped_row(
    row: Dict[str, Any],
    column_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Estrae i campi canonici da una riga usando column_map (con fallback case-insensitive)."""
    norm_row = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    if not column_map:
        return dict(norm_row)
    out: Dict[str, Any] = {}
    for canonical_key, source_col in column_map.items():
        if source_col in row:
            out[canonical_key] = row[source_col]
        else:
            out[canonical_key] = norm_row.get(str(source_col).strip().lower())
    return out


def rows_from_matrix(matrix: List[List[Any]]) -> List[Dict[str, Any]]:
    """Converte una matrice [header, row1, row2...] in lista di dict con '_row_index' (1-based)."""
    if not matrix or len(matrix) < 2:
        return []
    headers = [str(h).strip() if h is not None else "" for h in matrix[0]]
    records: List[Dict[str, Any]] = []
    for idx, raw_row in enumerate(matrix[1:], start=2):
        if not any(cell is not None and str(cell).strip() != "" for cell in raw_row):
            continue
        rec: Dict[str, Any] = {"_row_index": idx}
        for col_i, h in enumerate(headers):
            if not h:
                continue
            rec[h] = raw_row[col_i] if col_i < len(raw_row) else ""
        records.append(rec)
    return records
