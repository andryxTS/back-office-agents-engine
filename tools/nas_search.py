#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/nas_search.py
-------------------
Motore di ricerca ultrarapido su percorsi locali o share di rete SMB / NAS.

Doppio binario di ricerca:
1. Binario A (Integrazione Everything CLI es.exe):
   Se es.exe è disponibile, esegue ricerche istantanee per nome file in pochi millisecondi.
2. Binario B (Motore SQLite FTS5 autonomo nas_search_index.sqlite):
   - Indicizzatore leggero per documenti e file: .docx, .xlsx, .pdf, .xml, .eml, .txt, .csv, .json, .md.
   - Estrae metadati e testo integrale con librerie native (python-docx, openpyxl, pymupdf, email).
   - Crea tabella FTS5 con tokenizzazione unicode61 e ranking BM25 + evidenziazione snippet.
   - Supporto indicizzazione incrementale (--incremental) per saltare file non modificati.
"""

import os
import re
import sys
import time
import json
import fnmatch
import shutil
import sqlite3
import subprocess
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional, Generator, Tuple

# Moduli di estrazione documenti
try:
    import docx
    HAS_DOCX = True
except ImportError:
    HAS_DOCX = False

try:
    import openpyxl
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

try:
    import pymupdf  # fitz
    HAS_PYMUPDF = True
except ImportError:
    try:
        import fitz as pymupdf
        HAS_PYMUPDF = True
    except ImportError:
        HAS_PYMUPDF = False

import email
from email import policy
import xml.etree.ElementTree as ET

# Console UTF-8 su Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_SCRIPT_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_SCRIPT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_REPO_ROOT))

from tools.workspace_paths import (
    get_engine_root,
    get_nas_dir,
    get_nas_search_index_db,
    get_user_data_dir,
    get_work_dir,
    is_external_user_repo,
    resolve_uri,
)

REPO_ROOT = get_engine_root()


def resolve_default_index_db(
    user_root: Optional[Path] = None,
    read_only: bool = False,
) -> Path:
    """
    Risolve dinamicamente il DB canonico `<USER_ROOT>/data/indices/nas_search_index.sqlite`.
    In sola lettura (`read_only=True`), se il DB nuovo non esiste ancora, esegue fallback
    trasparente al vecchio `<USER_ROOT>/data/nas_search_index.sqlite` (o percorsi legacy).
    """
    primary = get_nas_search_index_db(user_root=user_root, engine_root=REPO_ROOT)
    if primary.exists() or not read_only:
        return primary

    legacy_user_db = get_user_data_dir(user_root=user_root, engine_root=REPO_ROOT) / "nas_search_index.sqlite"
    if legacy_user_db.exists():
        return legacy_user_db

    if user_root is None and not is_external_user_repo(engine_root=REPO_ROOT):
        for candidate in (
            REPO_ROOT / "data" / "nas_search_index.sqlite",
            REPO_ROOT / "nas_search_index.sqlite",
        ):
            if candidate.exists():
                return candidate

    return primary


DEFAULT_INDEX_DB = resolve_default_index_db(read_only=False)

SUPPORTED_EXTENSIONS = {
    ".docx", ".xlsx", ".pdf", ".xml", ".eml", ".txt", ".csv", ".json", ".md", ".log", ".sql", ".p7m"
}

# ============================================================================
# BLOCKLIST DI SICUREZZA (ANTI-SEGRETI & RUNTIME)
# ============================================================================

BLOCKED_DIR_NAMES = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    "backups",
    "runtime",
    "backoffice_credentials",
})

BLOCKED_EXACT_FILENAMES = frozenset({
    "email_accounts.json",
    "local_machine.json",
})

BLOCKED_EXTENSIONS = frozenset({
    ".enc",
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".bak",
    ".tmp",
})


def is_blocked_path(path: Path) -> Tuple[bool, str]:
    """
    Verifica se un percorso (cartella o file) appartiene alla blocklist di sicurezza.
    Restituisce `(True, motivo)` se bloccato, `(False, "")` altrimenti.
    """
    p = Path(path)
    parts_lower = [part.lower() for part in p.parts if part not in ("", "/", "\\")]

    # 1. Cartelle vietate su qualsiasi segmento del percorso
    for seg in parts_lower:
        if seg in BLOCKED_DIR_NAMES:
            return True, f"blocked_dir:{seg}"

    name_lower = p.name.lower()
    if not name_lower:
        return False, ""

    # 2. File esatti vietati
    if name_lower in BLOCKED_EXACT_FILENAMES:
        return True, f"blocked_file:{name_lower}"

    # 3. File .env e .env.*
    if name_lower == ".env" or name_lower.startswith(".env."):
        return True, "blocked_pattern:.env*"

    # 4. Prefissi / file di sistema o temporanei Office / indice stesso
    if name_lower.startswith("~$"):
        return True, "blocked_prefix:~$*"
    if name_lower.startswith("nas_search_index.sqlite"):
        return True, "blocked_file:nas_search_index.sqlite*"

    # 5. Pattern sensibili su nome file
    if fnmatch.fnmatch(name_lower, "*token*.json"):
        return True, "blocked_pattern:*token*.json"
    if "secret" in name_lower:
        return True, "blocked_pattern:*secret*"
    if "credential" in name_lower:
        return True, "blocked_pattern:*credential*"

    # 6. Estensioni sensibili / temporanee / backup
    ext_lower = p.suffix.lower()
    if ext_lower in BLOCKED_EXTENSIONS:
        return True, f"blocked_ext:{ext_lower}"

    return False, ""


# ============================================================================
# ESTRAZIONE TESTO DA VARI FORMATI
# ============================================================================

def extract_text_from_file(file_path: Path, max_chars: int = 200_000) -> str:
    """Estrae testo leggibile da un file in base alla sua estensione."""
    ext = file_path.suffix.lower()
    text_chunks: List[str] = []

    try:
        if ext in (".txt", ".csv", ".json", ".md", ".log", ".sql"):
            try:
                content = file_path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                content = file_path.read_text(encoding="latin-1", errors="replace")
            return content[:max_chars]

        elif ext == ".pdf":
            if HAS_PYMUPDF:
                with pymupdf.open(str(file_path)) as doc:
                    for page in doc:
                        text_chunks.append(page.get_text())
                        if sum(len(c) for c in text_chunks) >= max_chars:
                            break
            else:
                text_chunks.append(f"[PDF parser non disponibile: {file_path.name}]")

        elif ext == ".docx":
            if HAS_DOCX:
                doc = docx.Document(str(file_path))
                for p in doc.paragraphs:
                    if p.text:
                        text_chunks.append(p.text)
                for tbl in doc.tables:
                    for row in tbl.rows:
                        row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                        if row_txt:
                            text_chunks.append(row_txt)
                        if sum(len(c) for c in text_chunks) >= max_chars:
                            break
            else:
                text_chunks.append(f"[DOCX parser non disponibile: {file_path.name}]")

        elif ext == ".xlsx":
            if HAS_OPENPYXL:
                wb = openpyxl.load_workbook(str(file_path), read_only=True, data_only=True)
                for sheet in wb.sheetnames:
                    ws = wb[sheet]
                    for row in ws.iter_rows(values_only=True):
                        vals = [str(v) for v in row if v is not None]
                        if vals:
                            text_chunks.append(" ".join(vals))
                        if sum(len(c) for c in text_chunks) >= max_chars:
                            break
                wb.close()
            else:
                text_chunks.append(f"[XLSX parser non disponibile: {file_path.name}]")

        elif ext == ".eml":
            with open(file_path, "rb") as f:
                msg = email.message_from_binary_file(f, policy=policy.default)
            subj = msg.get("subject", "")
            from_addr = msg.get("from", "")
            to_addr = msg.get("to", "")
            text_chunks.append(f"Subject: {subj}\nFrom: {from_addr}\nTo: {to_addr}\n")

            body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    ctype = part.get_content_type()
                    if ctype == "text/plain":
                        payload = part.get_payload(decode=True)
                        if payload:
                            body += payload.decode("utf-8", errors="replace") + "\n"
                    elif ctype == "text/html" and not body:
                        payload = part.get_payload(decode=True)
                        if payload:
                            raw_html = payload.decode("utf-8", errors="replace")
                            # Rimuovi tag html base
                            clean_txt = "".join(re.sub(r"<[^>]+>", " ", raw_html))
                            body += clean_txt + "\n"
            else:
                payload = msg.get_payload(decode=True)
                if payload:
                    body = payload.decode("utf-8", errors="replace")

            text_chunks.append(body)

        elif ext == ".xml":
            try:
                tree = ET.parse(str(file_path))
                root = tree.getroot()
                text_chunks.append(" ".join(root.itertext()))
            except Exception:
                # Fallback testo
                text_chunks.append(file_path.read_text(encoding="utf-8", errors="replace")[:max_chars])

        elif ext == ".p7m" or file_path.name.lower().endswith(".xml.p7m"):
            try:
                # Sbustamento busta ASN.1 DER / CAdES-BES
                try:
                    from tools.fatturapa_engine import extract_p7m
                except ImportError:
                    if str(REPO_ROOT) not in sys.path:
                        sys.path.insert(0, str(REPO_ROOT))
                    from tools.fatturapa_engine import extract_p7m

                raw_bytes = extract_p7m(str(file_path))
                if raw_bytes:
                    try:
                        tree = ET.fromstring(raw_bytes)
                        text_chunks.append(" ".join(tree.itertext()))
                    except Exception:
                        text_chunks.append(raw_bytes.decode("utf-8", errors="replace"))
                else:
                    text_chunks.append(f"[Payload p7m non estratto: {file_path.name}]")
            except Exception as e:
                text_chunks.append(f"[Errore estrazione p7m {file_path.name}: {e}]")

    except Exception as err:
        return f"[Errore lettura {file_path.name}: {err}]"

    extracted = "\n".join(text_chunks)
    return extracted[:max_chars]


# ============================================================================
# MOTORE SQLITE FTS5
# ============================================================================

class NasSearchIndex:
    def __init__(self, db_path: Optional[Path] = None, create_if_missing: bool = True):
        self.db_path = Path(db_path) if db_path else resolve_default_index_db(read_only=not create_if_missing)
        if create_if_missing:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        """Inizializza le tabelle relazionali e virtuali FTS5."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._get_connection()
        try:
            with conn:
                # Tabella metadati file
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS indexed_files (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        abspath TEXT UNIQUE,
                        relpath TEXT,
                        filename TEXT,
                        ext TEXT,
                        size INTEGER,
                        mtime REAL,
                        indexed_at TEXT
                    );
                """)
                # Indice FTS5 con tokenizzatore unicode61
                conn.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
                        doc_id UNINDEXED,
                        filename,
                        ext,
                        content,
                        tokenize='unicode61'
                    );
                """)
        finally:
            conn.close()

    def reset_index(self) -> None:
        """Svuota completamente `docs_fts` e `indexed_files` eliminando ogni record obsoleto/orfano."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        conn = self._get_connection()
        try:
            with conn:
                conn.execute("DELETE FROM docs_fts")
                conn.execute("DELETE FROM indexed_files")
                try:
                    conn.execute("DELETE FROM sqlite_sequence WHERE name = 'indexed_files'")
                except sqlite3.OperationalError:
                    pass
            conn.execute("VACUUM")
        finally:
            conn.close()

    def index_directory(self,
                        directory_path: Path,
                        incremental: bool = True,
                        verbose: bool = True,
                        rebuild: bool = False) -> Dict[str, Any]:
        """
        Indicizza ricorsivamente la cartella specificata applicando la blocklist di sicurezza.
        Se rebuild=True, svuota completamente l'indice prima di scansionare.
        Se incremental=True, salta i file con mtime e size invariati.
        """
        dir_p = Path(directory_path).resolve()
        if not dir_p.exists() or not dir_p.is_dir():
            raise NotADirectoryError(f"Directory non valida o inesistente: {dir_p}")

        if rebuild:
            self.reset_index()
            incremental = False
        else:
            self._init_db()

        start_time = time.time()
        scanned_count = 0
        indexed_count = 0
        skipped_count = 0
        skipped_security = 0
        errors_count = 0

        conn = self._get_connection()
        try:
            # Mappa percorsi già presenti per verifica rapida incrementale
            existing_map = {}
            for row in conn.execute("SELECT id, abspath, mtime, size FROM indexed_files").fetchall():
                existing_map[row["abspath"]] = (row["id"], row["mtime"], row["size"])

            for root, dirs, files in os.walk(dir_p):
                root_path = Path(root)
                # Pota in-place le sottocartelle bloccate senza mai entrarci
                allowed_dirs = []
                for dname in dirs:
                    d_path = root_path / dname
                    blocked_dir, _reason = is_blocked_path(d_path)
                    if blocked_dir:
                        skipped_security += 1
                    else:
                        allowed_dirs.append(dname)
                dirs[:] = allowed_dirs

                for fname in files:
                    file_p = root_path / fname
                    # Controllo sicurezza PRIMA del filtro estensioni
                    blocked_file, _reason = is_blocked_path(file_p)
                    if blocked_file:
                        skipped_security += 1
                        continue

                    ext = file_p.suffix.lower()
                    if ext not in SUPPORTED_EXTENSIONS:
                        continue

                    scanned_count += 1
                    try:
                        st = file_p.stat()
                        abs_str = str(file_p)
                        rel_str = str(file_p.relative_to(dir_p))
                        f_mtime = st.st_mtime
                        f_size = st.st_size

                        # Controllo incrementale
                        if incremental and abs_str in existing_map:
                            old_id, old_mtime, old_size = existing_map[abs_str]
                            if abs(old_mtime - f_mtime) < 1e-4 and old_size == f_size:
                                skipped_count += 1
                                continue
                            else:
                                # File modificato: rimuovi vecchio indice FTS
                                with conn:
                                    conn.execute("DELETE FROM docs_fts WHERE doc_id = ?", (str(old_id),))
                                    conn.execute("DELETE FROM indexed_files WHERE id = ?", (old_id,))
                        elif abs_str in existing_map:
                            # Modalità --full senza --rebuild: sostituisci record esistente
                            old_id = existing_map[abs_str][0]
                            with conn:
                                conn.execute("DELETE FROM docs_fts WHERE doc_id = ?", (str(old_id),))
                                conn.execute("DELETE FROM indexed_files WHERE id = ?", (old_id,))

                        # Estrazione testo
                        text_content = extract_text_from_file(file_p)
                        now_iso = datetime.now().isoformat()

                        with conn:
                            # Inserimento metadati
                            cur = conn.execute(
                                """
                                INSERT INTO indexed_files (abspath, relpath, filename, ext, size, mtime, indexed_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (abs_str, rel_str, fname, ext, f_size, f_mtime, now_iso)
                            )
                            doc_id = cur.lastrowid

                            # Inserimento FTS5
                            conn.execute(
                                """
                                INSERT INTO docs_fts (doc_id, filename, ext, content)
                                VALUES (?, ?, ?, ?)
                                """,
                                (str(doc_id), fname, ext, text_content)
                            )
                        indexed_count += 1

                    except Exception as err:
                        errors_count += 1
                        if verbose:
                            print(f"[WARN] Errore indicizzazione {file_p}: {err}", file=sys.stderr)
        finally:
            conn.close()

        elapsed = time.time() - start_time
        return {
            "directory": str(dir_p),
            "scanned": scanned_count,
            "indexed": indexed_count,
            "skipped_incremental": skipped_count,
            "skipped_security": skipped_security,
            "errors": errors_count,
            "rebuilt": bool(rebuild),
            "elapsed_seconds": round(elapsed, 3),
            "db_path": str(self.db_path)
        }

    def index_directories(self,
                          directories: List[Path],
                          incremental: bool = True,
                          verbose: bool = True,
                          rebuild: bool = False) -> Dict[str, Any]:
        """Indicizza una o più directory; con rebuild=True resetta l'indice una sola volta all'inizio."""
        if not directories:
            raise ValueError("Nessuna directory specificata per l'indicizzazione.")
        if len(directories) == 1:
            return self.index_directory(
                directories[0],
                incremental=incremental,
                verbose=verbose,
                rebuild=rebuild,
            )

        if rebuild:
            self.reset_index()
            incremental = False

        start_time = time.time()
        per_dir: List[Dict[str, Any]] = []
        for d in directories:
            per_dir.append(
                self.index_directory(d, incremental=incremental, verbose=verbose, rebuild=False)
            )
        elapsed = time.time() - start_time
        return {
            "directory": per_dir[0]["directory"],
            "directories": [item["directory"] for item in per_dir],
            "scanned": sum(item["scanned"] for item in per_dir),
            "indexed": sum(item["indexed"] for item in per_dir),
            "skipped_incremental": sum(item["skipped_incremental"] for item in per_dir),
            "skipped_security": sum(item["skipped_security"] for item in per_dir),
            "errors": sum(item["errors"] for item in per_dir),
            "rebuilt": bool(rebuild),
            "elapsed_seconds": round(elapsed, 3),
            "db_path": str(self.db_path),
            "details": per_dir,
        }

    def search(self,
               query: str,
               limit: int = 50,
               ext_filter: Optional[List[str]] = None,
               dir_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Esegue ricerca Full-Text su SQLite FTS5 con ranking BM25 e snippet contestuale.
        Supporta anche fallback LIKE su filename.
        """
        if not query.strip() or not self.db_path.exists():
            return []

        # Sanificazione query per FTS5
        clean_tokens = [t.strip().replace('"', '""') for t in query.split() if t.strip()]
        if not clean_tokens:
            return []

        # Costruisce query FTS con token quotati
        fts_query = " ".join(f'"{token}"' for token in clean_tokens)

        conn = self._get_connection()
        try:
            results = []
            try:
                # Tentativo query FTS5 MATCH
                sql = """
                    SELECT 
                        f.id,
                        f.abspath,
                        f.relpath,
                        f.filename,
                        f.ext,
                        f.size,
                        f.mtime,
                        snippet(docs_fts, 3, '«', '»', '...', 15) as snippet,
                        bm25(docs_fts) as rank
                    FROM docs_fts
                    JOIN indexed_files f ON f.id = CAST(docs_fts.doc_id AS INTEGER)
                    WHERE docs_fts MATCH ?
                """
                params: List[Any] = [fts_query]

                if ext_filter:
                    placeholders = ",".join("?" for _ in ext_filter)
                    sql += f" AND f.ext IN ({placeholders})"
                    params.extend([e.lower() if e.startswith(".") else f".{e.lower()}" for e in ext_filter])

                if dir_filter:
                    sql += " AND (f.abspath LIKE ? OR f.relpath LIKE ?)"
                    params.extend([f"{dir_filter}%", f"{dir_filter}%"])

                sql += " ORDER BY rank ASC LIMIT ?"
                params.append(limit)

                rows = conn.execute(sql, params).fetchall()
                for r in rows:
                    results.append({
                        "path": r["abspath"],
                        "relpath": r["relpath"],
                        "filename": r["filename"],
                        "ext": r["ext"],
                        "size_bytes": r["size"],
                        "mtime": datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M:%S") if r["mtime"] else "",
                        "snippet": r["snippet"] or "",
                        "rank": round(float(r["rank"]), 4)
                    })

            except sqlite3.OperationalError:
                # Fallback LIKE su filename e content
                like_sql = """
                    SELECT 
                        f.id,
                        f.abspath,
                        f.relpath,
                        f.filename,
                        f.ext,
                        f.size,
                        f.mtime,
                        '' as snippet,
                        1.0 as rank
                    FROM indexed_files f
                    WHERE f.filename LIKE ?
                """
                like_params = [f"%{query}%"]
                if ext_filter:
                    placeholders = ",".join("?" for _ in ext_filter)
                    like_sql += f" AND f.ext IN ({placeholders})"
                    like_params.extend([e.lower() if e.startswith(".") else f".{e.lower()}" for e in ext_filter])
                like_sql += " LIMIT ?"
                like_params.append(limit)

                rows = conn.execute(like_sql, like_params).fetchall()
                for r in rows:
                    results.append({
                        "path": r["abspath"],
                        "relpath": r["relpath"],
                        "filename": r["filename"],
                        "ext": r["ext"],
                        "size_bytes": r["size"],
                        "mtime": datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M:%S") if r["mtime"] else "",
                        "snippet": "",
                        "rank": 1.0
                    })

            return results
        finally:
            conn.close()

    def get_stats(self) -> Dict[str, Any]:
        """Restituisce le statistiche dell'indice FTS5."""
        if not self.db_path.exists():
            return {
                "exists": False,
                "db_path": str(self.db_path),
                "total_files": 0,
                "total_documents": 0,
                "db_size_bytes": 0,
                "db_size_mb": 0.0,
                "last_indexed_at": None,
                "by_extension": {},
            }

        conn = self._get_connection()
        try:
            tot_row = conn.execute("SELECT count(*) as cnt FROM indexed_files").fetchone()
            tot_files = tot_row["cnt"] if tot_row else 0

            ext_rows = conn.execute(
                "SELECT ext, count(*) as cnt, sum(size) as total_size FROM indexed_files GROUP BY ext ORDER BY cnt DESC"
            ).fetchall()
            ext_stats = {r["ext"]: {"count": r["cnt"], "total_bytes": r["total_size"]} for r in ext_rows}

            last_row = conn.execute("SELECT max(indexed_at) as last_indexed FROM indexed_files").fetchone()
            last_indexed = last_row["last_indexed"] if last_row else None
        finally:
            conn.close()

        db_size = self.db_path.stat().st_size if self.db_path.exists() else 0

        return {
            "db_path": str(self.db_path),
            "db_size_bytes": db_size,
            "db_size_mb": round(db_size / (1024 * 1024), 2),
            "total_documents": tot_files,
            "last_indexed_at": last_indexed,
            "by_extension": ext_stats
        }


# ============================================================================
# BINARIO A: INTEGRAZIONE EVERYTHING CLI (es.exe)
# ============================================================================

def find_es_executable(custom_path: Optional[str] = None) -> Optional[str]:
    """Cerca l'eseguibile es.exe nel PATH o in percorsi standard di Windows."""
    if custom_path and Path(custom_path).exists():
        return custom_path

    which_es = shutil.which("es.exe")
    if which_es:
        return which_es

    candidates = [
        r"C:\Program Files\Everything\es.exe",
        r"C:\Program Files (x86)\Everything\es.exe",
        r"C:\Tools\Everything\es.exe"
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def search_with_everything(query: str,
                           es_path: Optional[str] = None,
                           limit: int = 50,
                           ext_filter: Optional[List[str]] = None,
                           dir_filter: Optional[str] = None) -> List[Dict[str, Any]]:
    """Esegue ricerca istantanea tramite Everything CLI (es.exe)."""
    exe = find_es_executable(es_path)
    if not exe:
        raise FileNotFoundError("Everything CLI (es.exe) non trovato.")

    args = [exe, "-n", str(limit)]
    if dir_filter:
        args.append(f"-path {dir_filter}")
    if ext_filter:
        ext_query = " | ".join(f"*.{e.lstrip('.')}" for e in ext_filter)
        query = f"({query}) ({ext_query})"

    args.append(query)

    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 and proc.stderr:
        raise RuntimeError(f"Errore es.exe: {proc.stderr}")

    results = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        p = Path(line)
        results.append({
            "path": str(p),
            "filename": p.name,
            "ext": p.suffix.lower(),
            "source": "everything_cli"
        })
    return results


# ============================================================================
# CLI
# ============================================================================

def resolve_default_index_roots(user_root: Optional[Path] = None) -> List[Path]:
    """
    Risolve automaticamente le directory di default da indicizzare da `workspace_paths`:
    - `work_dir` (`cartella_documenti_lavoro`) e/o `nas_dir` (`archivio_nas`).
    - Se entrambi configurati e distinti, li restituisce entrambi; se `archivio_nas` è None,
      usa `cartella_documenti_lavoro`.
    """
    work_dir = get_work_dir(user_root=user_root, engine_root=REPO_ROOT)
    nas_dir = get_nas_dir(user_root=user_root, engine_root=REPO_ROOT)
    roots: List[Path] = []
    seen: set[str] = set()
    for candidate in (work_dir, nas_dir):
        if candidate is None:
            continue
        try:
            key = str(candidate.expanduser().resolve()).lower()
        except OSError:
            key = str(candidate).lower()
        if key not in seen:
            seen.add(key)
            roots.append(candidate.expanduser())
    return roots


def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="tools/nas_search.py - Motore di ricerca rapido NAS / Directory locali (SQLite FTS5 + Everything)"
    )
    parser.add_argument("--user-root", dest="user_root", default=None, help="Root utente esplicita (override)")
    parser.add_argument("--json", action="store_true", default=False, help="Output formattato in JSON")
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # index
    p_idx = subparsers.add_parser("index", help="Indicizza ricorsivamente una directory locale o share SMB")
    p_idx.add_argument("directory", nargs="?", default=None, help="Percorso della directory da indicizzare (opzionale: supporta work://, nas:// o auto-risoluzione)")
    p_idx.add_argument("--root", dest="root_dir", default=None, help="Percorso della directory da indicizzare (alternativo al posizionale)")
    p_idx.add_argument("--db", help="Percorso del database SQLite FTS5 (default: <USER_ROOT>/data/indices/nas_search_index.sqlite)")
    p_idx.add_argument("--user-root", dest="user_root", default=argparse.SUPPRESS, help="Root utente esplicita (override)")
    p_idx.add_argument("--incremental", action="store_true", default=True, help="Salta file con mtime invariato (default: True)")
    p_idx.add_argument("--full", action="store_false", dest="incremental", help="Forza re-indicizzazione completa di tutti i file")
    p_idx.add_argument("--rebuild", action="store_true", default=False, help="Svuota completamente l'indice prima di indicizzare, rimuovendo record obsoleti/orfani")
    p_idx.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output formattato in JSON")

    # search
    p_srch = subparsers.add_parser("search", help="Cerca file per nome o full-text")
    p_srch.add_argument("query", nargs="?", default=None, help="Query di ricerca (es. 'caldaia condensazione', 'fattura 441', 'Rossi')")
    p_srch.add_argument("--query", "-q", dest="query_opt", default=None, help="Query di ricerca (alternativa a posizionale)")
    p_srch.add_argument("--db", help="Percorso del database SQLite FTS5")
    p_srch.add_argument("--user-root", dest="user_root", default=argparse.SUPPRESS, help="Root utente esplicita (override)")
    p_srch.add_argument("--dir", help="Filtra per sottocartella specifica")
    p_srch.add_argument("--ext", help="Filtra per estensioni separate da virgola (es. '.pdf,.docx,.xlsx')")
    p_srch.add_argument("--limit", type=int, default=50, help="Numero massimo di risultati (default: 50)")
    p_srch.add_argument("--use-everything", action="store_true", help="Forza l'uso di Everything CLI (es.exe) se disponibile")
    p_srch.add_argument("--es-path", help="Percorso custom di es.exe")
    p_srch.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output formattato in JSON")

    # stats
    p_st = subparsers.add_parser("stats", help="Mostra statistiche sull'indice FTS5")
    p_st.add_argument("--db", help="Percorso del database SQLite FTS5")
    p_st.add_argument("--user-root", dest="user_root", default=argparse.SUPPRESS, help="Root utente esplicita (override)")
    p_st.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output formattato in JSON")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    user_root = Path(args.user_root).expanduser().resolve() if getattr(args, "user_root", None) else None
    is_read_only = args.command in ("search", "stats")
    if getattr(args, "db", None):
        db_path = Path(args.db).expanduser()
    else:
        db_path = resolve_default_index_db(user_root=user_root, read_only=is_read_only)

    idx = NasSearchIndex(db_path, create_if_missing=not is_read_only)

    try:
        if args.command == "index":
            target_dir_str = args.root_dir or args.directory
            if target_dir_str:
                resolved_target = resolve_uri(target_dir_str, user_root=user_root, engine_root=REPO_ROOT)
                target_dirs = [resolved_target]
            else:
                target_dirs = resolve_default_index_roots(user_root=user_root)
                if not target_dirs:
                    raise ValueError(
                        "Nessuna directory di default configurata (cartella_documenti_lavoro / archivio_nas). "
                        "Passa una directory esplicita oppure configura config/local_machine.json."
                    )

            res = idx.index_directories(
                target_dirs,
                incremental=args.incremental,
                verbose=not args.json,
                rebuild=bool(args.rebuild),
            )
            if args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"[OK] Indicizzazione completata in {res['elapsed_seconds']}s")
                if res.get("directories"):
                    print(f"     Directory        : {', '.join(res['directories'])}")
                else:
                    print(f"     Directory        : {res['directory']}")
                print(f"     Rebuild          : {res.get('rebuilt', False)}")
                print(f"     File scansionati : {res['scanned']}")
                print(f"     Nuovi/aggiornati : {res['indexed']}")
                print(f"     Saltati (inc.)   : {res['skipped_incremental']}")
                print(f"     Saltati (sicur.) : {res['skipped_security']}")
                print(f"     Errori           : {res['errors']}")

        elif args.command == "search":
            query_str = args.query_opt or args.query
            if not query_str:
                parser.error("Specificare la query di ricerca (posizionale o tramite --query)")

            ext_list = [e.strip() for e in args.ext.split(",")] if args.ext else None

            start_t = time.perf_counter()
            # Controllo Everything
            if args.use_everything:
                exe = find_es_executable(args.es_path)
                if not exe:
                    print("[WARN] es.exe non trovato. Fallback automatico su motore SQLite FTS5.", file=sys.stderr)
                    matches = idx.search(query_str, limit=args.limit, ext_filter=ext_list, dir_filter=args.dir)
                else:
                    matches = search_with_everything(
                        query=query_str,
                        es_path=exe,
                        limit=args.limit,
                        ext_filter=ext_list,
                        dir_filter=args.dir
                    )
            else:
                matches = idx.search(query_str, limit=args.limit, ext_filter=ext_list, dir_filter=args.dir)

            elapsed_ms = round((time.perf_counter() - start_t) * 1000, 2)

            if args.json:
                print(json.dumps(matches, indent=2, ensure_ascii=False))
            else:
                print(f"=== RISULTATI RICERCA ({len(matches)} TROVATI in {elapsed_ms} ms) ===")
                for m in matches:
                    fname = m.get("filename")
                    rank_str = f" [BM25: {m.get('rank')}]" if m.get("rank") is not None else ""
                    print(f"• {fname}{rank_str}")
                    print(f"  Percorso : {m.get('path')}")
                    if m.get("snippet"):
                        print(f"  Snippet  : {m.get('snippet')}")

        elif args.command == "stats":
            stats = idx.get_stats()
            if args.json:
                print(json.dumps(stats, indent=2, ensure_ascii=False))
            else:
                print("=== STATISTICHE INDICE NAS SEARCH FTS5 ===")
                print(f"File database     : {stats.get('db_path')}")
                print(f"Dimensione indice : {stats.get('db_size_mb')} MB ({stats.get('db_size_bytes')} bytes)")
                print(f"Totale documenti  : {stats.get('total_documents')}")
                print(f"Ultimo agg.       : {stats.get('last_indexed_at') or 'N/D'}")
                print("Dettaglio estensioni:")
                for ext, data in stats.get("by_extension", {}).items():
                    print(f"  {ext:<6} : {data['count']} file ({round(data['total_bytes'] / 1024, 1)} KB)")

    except Exception as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        else:
            print(f"[ERRORE] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
