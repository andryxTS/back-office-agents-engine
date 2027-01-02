#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/resolve_uploaded_attachment.py
------------------------------------
Risoluzione deterministica a 0-token degli allegati fisici trascinati dall'utente
in chat (`.user_uploaded/media_*.<ext>`).

Modulo condiviso (stdlib-only, fail-open, UTF-8):
- Importato da `.agents/hooks/sidecar_context_hook.py` nel `PreInvocation` hook.
- Eseguibile anche da CLI 1-shot (`--json`) come fallback rapido.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

DEFAULT_SIDECAR_URL = "http://127.0.0.1:3016"
SUITE_SUPPORTED_EXTS = frozenset({
    ".docx", ".xlsx", ".csv", ".pdf", ".xml", ".p7m",
    ".sqlite", ".db", ".eml", ".ics", ".vcf", ".md", ".markdown", ".txt", ".html", ".htm",
})
PENALIZED_DIR_SEGMENTS = frozenset({
    "_ref_renders", "backups", "temp", "tmp", ".user_uploaded",
    "demo_sandbox_riconciliazione", "demo_sandbox_ab", "demo_preventivi",
})
IGNORED_SCAN_DIRS = frozenset({
    "node_modules", ".git", ".gemini", ".vscode", ".venv", "venv",
    "__pycache__", "vendor", ".antigravity", ".system_generated",
    "dist", "build", "_legacy_archive", "scratch",
})
MAX_HASH_BYTES = 50 * 1024 * 1024
_X_UNSENT_RE = re.compile(r"^\s*x-unsent\s*:\s*1\b", re.IGNORECASE | re.MULTILINE)


def normalize_ext(path: Path) -> str:
    """Restituisce l'estensione lowercase (es. `.xml.p7m` -> `.p7m`, `.docx` -> `.docx`)."""
    return path.suffix.lower()


def is_suite_supported(path: Path) -> bool:
    """Indica se il file appartiene ai formati supportati dalla Suite Documenti."""
    return normalize_ext(path) in SUITE_SUPPORTED_EXTS


def _norm_key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _read_latest_user_input_from_transcript(transcript_path: str) -> Tuple[Optional[int], List[Path]]:
    """Legge la coda di transcript.jsonl e restituisce (step_index, [media_paths]) dell'ultimo USER_INPUT."""
    if not transcript_path:
        return None, []
    p = Path(transcript_path)
    if not p.is_file():
        return None, []

    try:
        size = p.stat().st_size
    except OSError:
        return None, []
    if size <= 0:
        return None, []

    for chunk_size in (65_536, 262_144):
        offset = max(0, size - chunk_size)
        try:
            with p.open("rb") as f:
                if offset > 0:
                    f.seek(offset)
                tail_bytes = f.read()
        except OSError:
            return None, []

        lines = tail_bytes.decode("utf-8", errors="replace").splitlines()
        for line in reversed(lines):
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                obj = json.loads(s)
            except Exception:
                continue
            if not isinstance(obj, dict) or obj.get("type") != "USER_INPUT":
                continue

            raw_step = obj.get("step_index")
            step_idx = raw_step if isinstance(raw_step, int) else None
            media_items = obj.get("media")
            paths: List[Path] = []
            if isinstance(media_items, list):
                for item in media_items:
                    if not isinstance(item, dict):
                        continue
                    uri = str(item.get("uri") or "").strip()
                    if not uri:
                        continue
                    cand = Path(uri)
                    if cand.is_file():
                        paths.append(cand)
            return step_idx, paths

        if offset == 0:
            break

    return None, []


def extract_latest_turn_uploads(
    transcript_path: str,
    artifact_dir: str,
    state: Dict[str, Any],
) -> Tuple[List[Path], Dict[str, Any]]:
    """
    Individua i nuovi allegati fisici del turno corrente combinando:
    1) ultimo record `USER_INPUT` in `transcript.jsonl` (`media[].uri`);
    2) diff di `<artifact_dir>/.user_uploaded/` rispetto a `state["seen_uploads"]`.
    """
    new_paths: List[Path] = []
    seen_keys: set[str] = set()
    state_patch: Dict[str, Any] = {}

    prev_step = state.get("last_media_step_index")
    if not isinstance(prev_step, int):
        prev_step = -1

    step_idx, media_paths = _read_latest_user_input_from_transcript(transcript_path)
    if step_idx is not None and step_idx > prev_step:
        state_patch["last_media_step_index"] = step_idx
        for mp in media_paths:
            key = _norm_key(mp)
            if key not in seen_keys:
                seen_keys.add(key)
                new_paths.append(mp)

    if artifact_dir:
        uploads_dir = Path(artifact_dir) / ".user_uploaded"
        if uploads_dir.is_dir():
            prev_seen = set(state.get("seen_uploads") or [])
            current_names: List[str] = []
            try:
                entries = sorted(uploads_dir.iterdir(), key=lambda e: e.name.lower())
            except OSError:
                entries = []
            for entry in entries:
                if not entry.is_file():
                    continue
                current_names.append(entry.name)
                if entry.name not in prev_seen:
                    key = _norm_key(entry)
                    if key not in seen_keys:
                        seen_keys.add(key)
                        new_paths.append(entry)
            sorted_current = sorted(current_names)
            if sorted_current != sorted(prev_seen):
                state_patch["seen_uploads"] = sorted_current

    filtered = [p for p in new_paths if is_suite_supported(p)]
    return filtered, state_patch


def compute_sha256(path: Path, max_bytes: int = MAX_HASH_BYTES) -> Optional[str]:
    """Calcola SHA-256 a chunk (64 KB). Restituisce None se il file supera `max_bytes` o non è leggibile."""
    try:
        st = path.stat()
        if not path.is_file() or st.st_size > max_bytes:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as f:
            while True:
                chunk = f.read(65_536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def detect_subview(path: Path, ext: str) -> str:
    """Rileva la sottovista specifica per `.xml` (SEPA vs FatturaPA) e `.eml` (bozza X-Unsent)."""
    if ext not in (".xml", ".eml"):
        return ""
    try:
        with path.open("rb") as f:
            head = f.read(4096).decode("utf-8", errors="replace")
    except OSError:
        return "fatturapa" if ext == ".xml" else "eml"

    if ext == ".xml":
        if "pain.001" in head or "CstmrCdtTrfInitn" in head:
            return "sepa"
        return "fatturapa"

    if _X_UNSENT_RE.search(head):
        return "eml_draft"
    return "eml"


def encode_sidecar_file_param(path_str: str) -> str:
    """Normalizza `\\` -> `/` ed esegue URL-encoding compatibile con `sidecar://` e `:3016`."""
    norm = str(path_str or "").replace("\\", "/")
    return urllib.parse.quote(norm, safe="/:.-_()~")


def build_preview_link(
    resolved_path: Path,
    ext: str,
    *,
    is_primary: bool = True,
    subview: str = "",
) -> str:
    """Costruisce il link Markdown pronto all'uso secondo `apertura-rapida-sidecar.md`."""
    name = resolved_path.name
    encoded = encode_sidecar_file_param(str(resolved_path))
    extra = ""

    if ext == ".docx":
        label = f"Visualizza ed Edita {name} in Word A4"
    elif ext in (".xlsx", ".csv"):
        label = f"Visualizza ed Edita {name} in Excel Grid"
    elif ext == ".pdf":
        label = f"Visualizza {name}"
    elif ext == ".xml" and subview == "sepa":
        label = f"Verifica Distinta Bonifici SEPA {name}"
        extra = "&view=sepa"
    elif ext in (".xml", ".p7m"):
        label = f"Visualizza Fattura Elettronica {name}"
    elif ext in (".sqlite", ".db"):
        label = f"Apri Registro Live {name} in Data Grid"
    elif ext == ".eml" and subview == "eml_draft":
        label = f"Visualizza Bozza Email {name}"
    elif ext == ".eml":
        label = f"Visualizza Email/PEC {name}"
    elif ext == ".ics":
        label = f"Visualizza Evento Calendario {name}"
    elif ext == ".vcf":
        label = f"Esplora Rubrica {name}"
    elif ext in (".md", ".markdown", ".txt"):
        label = name
    else:
        label = f"Visualizza {name}"

    if is_primary:
        return f"👉 **[{label}](sidecar://backoffice-suite/docx_preview/?file={encoded}{extra})**"
    return f"[{label}](http://127.0.0.1:3016/?file={encoded}{extra})"


def fetch_sidecar_docs(
    base_url: str = DEFAULT_SIDECAR_URL,
    timeout_sec: float = 0.25,
) -> Optional[List[Dict[str, Any]]]:
    """Interroga `GET /api/list-docs?meta=1` (fail-open)."""
    url = f"{base_url.rstrip('/')}/api/list-docs?meta=1"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            if resp.status != 200:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            files = data.get("files") if isinstance(data, dict) else None
            return files if isinstance(files, list) else None
    except Exception:
        return None


def _query_nas_index_candidates(size: int, ext: str) -> List[Dict[str, Any]]:
    """Cerca candidati per (size, ext) in `nas_search_index.sqlite` in sola lettura."""
    try:
        from tools.workspace_paths import get_nas_search_index_db

        db_path = get_nas_search_index_db(engine_root=ENGINE_ROOT)
    except Exception:
        return []

    if not db_path.is_file():
        return []

    conn: Optional[sqlite3.Connection] = None
    out: List[Dict[str, Any]] = []
    try:
        uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.15)
        rows = conn.execute(
            "SELECT abspath, filename, ext, size, mtime FROM indexed_files "
            "WHERE size = ? AND lower(ext) = ? LIMIT 50",
            (int(size), ext.lower()),
        ).fetchall()
        for abspath, filename, row_ext, row_size, mtime in rows:
            if not abspath:
                continue
            cand_p = Path(str(abspath))
            if cand_p.is_file():
                out.append({
                    "fullPath": str(cand_p).replace("\\", "/"),
                    "name": str(filename or cand_p.name),
                    "ext": str(row_ext or ext).lower(),
                    "size": int(row_size or size),
                    "mtime": float(mtime or 0.0),
                    "source": "nas_index",
                })
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return out


def _scan_dirs_for_candidates(
    dirs: List[Tuple[Path, int, str]],
    size: int,
    ext: str,
    deadline: float,
) -> List[Dict[str, Any]]:
    """Walk iterativo limitato per profondità e budget temporale."""
    results: List[Dict[str, Any]] = []
    seen_dirs: set[str] = set()

    for root_dir, max_depth, source_label in dirs:
        if time.monotonic() > deadline:
            break
        if not root_dir or not root_dir.is_dir():
            continue
        stack: List[Tuple[Path, int]] = [(root_dir, 0)]
        while stack:
            if time.monotonic() > deadline:
                return results
            cur_dir, depth = stack.pop()
            dir_key = _norm_key(cur_dir)
            if dir_key in seen_dirs:
                continue
            seen_dirs.add(dir_key)
            try:
                with os.scandir(cur_dir) as it:
                    for entry in it:
                        if time.monotonic() > deadline:
                            return results
                        name = entry.name
                        if not name or name.startswith("~$"):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if depth < max_depth and name.lower() not in IGNORED_SCAN_DIRS:
                                    stack.append((Path(entry.path), depth + 1))
                            elif entry.is_file(follow_symlinks=False):
                                entry_p = Path(entry.path)
                                if normalize_ext(entry_p) != ext:
                                    continue
                                st = entry.stat(follow_symlinks=False)
                                if st.st_size == size:
                                    results.append({
                                        "fullPath": str(entry_p).replace("\\", "/"),
                                        "name": name,
                                        "ext": ext,
                                        "size": int(st.st_size),
                                        "mtime": float(st.st_mtime),
                                        "source": source_label,
                                    })
                        except OSError:
                            continue
            except OSError:
                continue
    return results


def _score_candidate(cand: Dict[str, Any]) -> Tuple[int, int, float]:
    """Ordina i match esatti: non penalizzati prima, workspace prima di Desktop/Downloads, poi mtime più recente."""
    raw_path = str(cand.get("fullPath") or "")
    parts_lower = {p.lower() for p in Path(raw_path).parts}
    penalized = 1 if (parts_lower & PENALIZED_DIR_SEGMENTS) else 0
    src = str(cand.get("source") or "")
    source_rank = 1 if src == "desktop_downloads" else 0
    mtime = float(cand.get("mtime") or 0.0)
    return (penalized, source_rank, -mtime)


def _get_workspace_fallback_dirs() -> List[Tuple[Path, int, str]]:
    dirs: List[Tuple[Path, int, str]] = []
    try:
        from tools.workspace_paths import get_scansioni_dir, get_user_root, get_work_dir

        for fn in (get_work_dir, get_scansioni_dir, get_user_root):
            try:
                p = fn(engine_root=ENGINE_ROOT)
                if p and p.is_dir():
                    dirs.append((p, 4, "workspace_scan"))
            except Exception:
                continue
    except Exception:
        pass
    return dirs


def _get_desktop_downloads_dirs() -> List[Tuple[Path, int, str]]:
    home = Path.home()
    candidates = [
        home / "Desktop",
        home / "Downloads",
        home / "OneDrive" / "Desktop",
    ]
    return [(d, 1, "desktop_downloads") for d in candidates if d.is_dir()]


def _verify_candidates_sha256(
    candidates: List[Dict[str, Any]],
    up_sha: str,
    up_key: str,
    deadline: float,
    checked_keys: set[str],
) -> List[Dict[str, Any]]:
    matches: List[Dict[str, Any]] = []
    for cand in candidates:
        if time.monotonic() > deadline:
            break
        raw_fp = str(cand.get("fullPath") or "").strip()
        if not raw_fp:
            continue
        ck = _norm_key(raw_fp)
        if ck == up_key or ck in checked_keys:
            continue
        checked_keys.add(ck)
        cp = Path(raw_fp)
        if not cp.is_file():
            continue
        c_sha = compute_sha256(cp)
        if c_sha and c_sha == up_sha:
            matches.append(cand)
    return matches


def resolve_uploaded_files(
    uploaded_paths: List[Path],
    *,
    base_url: str = DEFAULT_SIDECAR_URL,
    sidecar_online: bool = True,
    budget_sec: float = 0.45,
) -> List[Dict[str, Any]]:
    """Risolve una lista di allegati fisici con matching esatto (size + ext + SHA-256)."""
    if not uploaded_paths:
        return []

    deadline = time.monotonic() + max(0.05, budget_sec)
    sidecar_docs: Optional[List[Dict[str, Any]]] = None
    if sidecar_online:
        sidecar_docs = fetch_sidecar_docs(base_url, timeout_sec=min(0.25, budget_sec))

    workspace_dirs: Optional[List[Tuple[Path, int, str]]] = None
    desktop_dirs: Optional[List[Tuple[Path, int, str]]] = None
    resolved_items: List[Dict[str, Any]] = []

    for idx, up_path in enumerate(uploaded_paths):
        up_p = Path(up_path)
        if not up_p.is_file():
            continue
        try:
            st = up_p.stat()
            size = int(st.st_size)
        except OSError:
            continue

        ext = normalize_ext(up_p)
        subview = detect_subview(up_p, ext)
        up_sha = compute_sha256(up_p)
        up_key = _norm_key(up_p)
        checked_keys: set[str] = set()
        exact_matches: List[Dict[str, Any]] = []

        if up_sha:
            # 1) Candidati da /api/list-docs?meta=1 (se sidecar online)
            if sidecar_docs is not None:
                sc_cands: List[Dict[str, Any]] = []
                for f in sidecar_docs:
                    if not isinstance(f, dict):
                        continue
                    fp = str(f.get("fullPath") or "").strip()
                    if not fp:
                        continue
                    f_ext = str(f.get("ext") or Path(fp).suffix).lower()
                    f_size = f.get("size")
                    if f_ext == ext and f_size == size:
                        sc_cands.append({
                            "fullPath": fp.replace("\\", "/"),
                            "name": str(f.get("name") or Path(fp).name),
                            "ext": f_ext,
                            "size": int(f_size),
                            "mtime": float(f.get("mtime") or 0.0),
                            "source": "sidecar_list_docs",
                        })
                exact_matches.extend(
                    _verify_candidates_sha256(sc_cands, up_sha, up_key, deadline, checked_keys)
                )

            # 2) Candidati da nas_search_index.sqlite
            if not exact_matches and time.monotonic() < deadline:
                idx_cands = _query_nas_index_candidates(size, ext)
                exact_matches.extend(
                    _verify_candidates_sha256(idx_cands, up_sha, up_key, deadline, checked_keys)
                )

            # 3) Fallback scan workspace se sidecar offline
            if not exact_matches and sidecar_docs is None and time.monotonic() < deadline:
                if workspace_dirs is None:
                    workspace_dirs = _get_workspace_fallback_dirs()
                ws_cands = _scan_dirs_for_candidates(workspace_dirs, size, ext, deadline)
                exact_matches.extend(
                    _verify_candidates_sha256(ws_cands, up_sha, up_key, deadline, checked_keys)
                )

            # 4) Fallback Desktop / Downloads (max depth 1) se ancora nessun match
            if not exact_matches and time.monotonic() < deadline:
                if desktop_dirs is None:
                    desktop_dirs = _get_desktop_downloads_dirs()
                dd_cands = _scan_dirs_for_candidates(desktop_dirs, size, ext, deadline)
                exact_matches.extend(
                    _verify_candidates_sha256(dd_cands, up_sha, up_key, deadline, checked_keys)
                )

        if exact_matches:
            exact_matches.sort(key=_score_candidate)
            best = exact_matches[0]
            resolved_path = Path(str(best["fullPath"]))
            match_kind = "exact_sha256"
            source_kind = str(best.get("source") or "workspace")
            duplicates = [str(c["fullPath"]).replace("\\", "/") for c in exact_matches[1:4]]
        else:
            resolved_path = up_p
            match_kind = "uploaded_only"
            source_kind = "uploaded_only"
            duplicates = []

        preview_link = build_preview_link(
            resolved_path,
            ext,
            is_primary=(idx == 0),
            subview=subview,
        )
        resolved_items.append({
            "uploaded_path": str(up_p).replace("\\", "/"),
            "resolved_path": str(resolved_path).replace("\\", "/"),
            "name": resolved_path.name,
            "ext": ext,
            "size": size,
            "subview": subview,
            "match": match_kind,
            "source": source_kind,
            "sha256": up_sha or "",
            "duplicates": duplicates,
            "preview_link": preview_link,
        })

    return resolved_items


def format_uploaded_attachments_block(
    items: List[Dict[str, Any]],
    *,
    has_recent_preview: bool = False,
) -> str:
    """Formatta il blocco `systemMessage` per `[BACKOFFICE_UPLOADED_ATTACHMENTS]`."""
    if not items:
        return ""

    lines = [
        "[BACKOFFICE_UPLOADED_ATTACHMENTS]",
        "Allegati fisici trascinati dall'utente in questo turno (risoluzione deterministica a 0-token):",
    ]
    for item in items:
        r_path = item["resolved_path"]
        name = item["name"]
        ext = item["ext"]
        size = item["size"]
        match = item["match"]
        source = item["source"]
        preview_link = item["preview_link"]
        if match == "exact_sha256":
            lines.append(
                f"- File reale: {r_path} (nome={name}, ext={ext}, {size} byte, "
                f"match=exact_sha256, source={source})"
            )
            dups = item.get("duplicates") or []
            if dups:
                lines.append("  Altre copie identiche: " + ", ".join(str(d) for d in dups))
        else:
            lines.append(
                f"- File allegato (non trovato nei workspace locali): {r_path} "
                f"(ext={ext}, {size} byte, match=uploaded_only)"
            )
        lines.append(f"  Link anteprima pronto: {preview_link}")

    if has_recent_preview:
        lines.append(
            "Priorita: l'allegato fisico appena trascinato in questo turno ha precedenza "
            "rispetto all'eventuale anteprima precedente (source=recent)."
        )

    lines.append(
        "Istruzione: il percorso e il link sono gia verificati al 100%. NON eseguire comandi shell, "
        "/api/search, /api/list-docs o controlli su .user_uploaded/. Se l'utente chiede di aprire "
        "o non ha dato altre istruzioni, emetti subito il link anteprima pronto in prima riga (0 tool call)."
    )
    return "\n".join(lines)


def _collect_cli_targets(args: argparse.Namespace) -> List[Path]:
    targets: List[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        if p.is_file() and is_suite_supported(p):
            k = _norm_key(p)
            if k not in seen:
                seen.add(k)
                targets.append(p)

    if args.file:
        for raw in args.file:
            _add(Path(raw))
        return targets

    if args.transcript:
        _, media_paths = _read_latest_user_input_from_transcript(args.transcript)
        for mp in media_paths:
            _add(mp)

    if args.artifact_dir:
        uploads_dir = Path(args.artifact_dir) / ".user_uploaded"
        if uploads_dir.is_dir():
            try:
                for entry in sorted(uploads_dir.iterdir(), key=lambda e: e.name.lower()):
                    if entry.is_file():
                        _add(entry)
            except OSError:
                pass

    return targets


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    t0 = time.monotonic()
    parser = argparse.ArgumentParser(
        description="Risolve in 1-shot gli allegati fisici in .user_uploaded/ tramite SHA-256."
    )
    parser.add_argument("--artifact-dir", default="", help="Artifact Directory Path della conversazione")
    parser.add_argument("--transcript", default="", help="Percorso di transcript.jsonl")
    parser.add_argument("--file", action="append", default=[], help="Percorso specifico da risolvere (ripetibile)")
    parser.add_argument("--sidecar-url", default=DEFAULT_SIDECAR_URL, help="URL base del sidecar :3016")
    parser.add_argument("--no-sidecar", action="store_true", help="Salta la query a /api/list-docs")
    parser.add_argument("--budget-sec", type=float, default=1.0, help="Budget temporale massimo in secondi")
    parser.add_argument("--json", action="store_true", help="Output JSON (default)")
    args = parser.parse_args()

    targets = _collect_cli_targets(args)
    items = resolve_uploaded_files(
        targets,
        base_url=args.sidecar_url,
        sidecar_online=not args.no_sidecar,
        budget_sec=args.budget_sec,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    payload = {
        "ok": True,
        "count": len(items),
        "items": items,
        "elapsed_ms": elapsed_ms,
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc), "items": []}, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    sys.exit(0)
