#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/sqlite_engine.py - Motore Universale di Ispezione, Query e Mutazione SQLite
Progetto: Back-Office Agents Suite (Coworking Documentale & Dati)

Funzionalità principali:
- 'inspect': Ispezione completa DB (schema tabelle, colonne, indici, foreign keys, row_count, prime 200 righe).
- 'query': Esecuzione query SELECT sicura (sola lettura, PRAGMA query_only = ON, validazione keyword).
- 'mutate': Mutazione transazionale atomica (INSERT/UPDATE/DELETE/CREATE/save_table_rows).
  * Blocco Salvavita Anti-Svuotamento: backup automatico .bak, divieto svuotamento tabelle popolate,
    divieto DELETE/DROP non condizionali (salvo flag --force-destructive), rollback e restore in caso di errore.
- 'init-dogfood': Inizializza o ripristina archivio_backoffice.sqlite con 4 tabelle di dogfooding e dati realistici.

Supporta interazione CLI e integrazione con webview HTTP :3016 (sqlite_viewer.html) e agenti L1/L2.
"""

import sys
import os
import re
import json
import shutil
import sqlite3
import argparse
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Union

_SCRIPT_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_SCRIPT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_REPO_ROOT))

from tools.workspace_paths import (
    get_archivio_backoffice_db,
    get_engine_root,
    get_user_data_dir,
    get_user_root,
    is_external_user_repo,
)

# Configurazione encoding UTF-8 per console Windows
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

if sys.stderr.encoding and sys.stderr.encoding.lower() != 'utf-8':
    try:
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

DEFAULT_DB_NAME = "archivio_backoffice.sqlite"


def get_default_db_path() -> str:
    """Restituisce il percorso predefinito del database di archivio (priorità a user_root/data/ con fallback data/)."""
    engine_root = get_engine_root()
    user_root = get_user_root(engine_root=engine_root)
    external_user = is_external_user_repo(engine_root=engine_root)
    is_isolated_cwd = Path.cwd().resolve() != engine_root.resolve()

    # 1. Se siamo in una cwd isolata (es. test temporaneo), controlla prima utente/data/ o data/ nella cwd
    if is_isolated_cwd:
        for rel in (os.path.join("utente", "data", DEFAULT_DB_NAME), os.path.join("data", DEFAULT_DB_NAME)):
            if os.path.exists(rel):
                return os.path.abspath(rel)

    # 2. Controlla nel user_root risolto (dual-repo o utente/data/) e fallback engine data/
    user_data_candidate = str(get_archivio_backoffice_db(user_root=user_root, engine_root=engine_root))
    if os.path.exists(user_data_candidate):
        return user_data_candidate

    legacy_user_candidate = str(engine_root / "utente" / "data" / DEFAULT_DB_NAME)
    if not external_user and os.path.exists(legacy_user_candidate):
        return legacy_user_candidate

    data_candidate = str(engine_root / "data" / DEFAULT_DB_NAME)
    if os.path.exists(data_candidate):
        return data_candidate

    # 3. Controlla nella cartella corrente (fallback)
    if os.path.exists(DEFAULT_DB_NAME):
        return os.path.abspath(DEFAULT_DB_NAME)

    # 4. Controlla nella root dell'engine (fallback)
    root_candidate = str(engine_root / DEFAULT_DB_NAME)
    if os.path.exists(root_candidate):
        return root_candidate

    # Default di destinazione per nuova creazione: user_root/data/ (se repo esterno o utente/ esiste)
    user_data_dir = get_user_data_dir(user_root=user_root, engine_root=engine_root)
    if external_user or user_data_dir.is_dir() or user_root.is_dir():
        return user_data_candidate
    return data_candidate


def safe_value(val: Any) -> Any:
    """Converte in modo sicuro tipi non direttamente serializzabili in JSON come bytes."""
    if isinstance(val, bytes):
        try:
            return val.decode("utf-8")
        except Exception:
            return f"<BLOB {len(val)} bytes: 0x{val[:16].hex()}...>"
    return val


def dict_factory(cursor: sqlite3.Cursor, row: tuple) -> Dict[str, Any]:
    """Factory per convertire ogni riga restituita da sqlite3 in un dizionario con chiavi colonna."""
    d = {}
    for idx, col in enumerate(cursor.description):
        d[col[0]] = safe_value(row[idx])
    return d


def safe_json_default(obj: Any) -> Any:
    if isinstance(obj, bytes):
        try:
            return obj.decode("utf-8")
        except Exception:
            return f"<BLOB {len(obj)} bytes: 0x{obj[:16].hex()}...>"
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return str(obj)


def safe_json_dumps(data: Any, indent: Optional[int] = None) -> str:
    return json.dumps(data, ensure_ascii=False, indent=indent, default=safe_json_default)


# ---------------------------------------------------------------------------
# 1. ISPEZIONE (INSPECT)
# ---------------------------------------------------------------------------

def inspect_db(db_path: str, table_filter: Optional[str] = None, limit: int = 200) -> Dict[str, Any]:
    """
    Ispeziona un database SQLite restituendo lo schema di tutte le tabelle,
    il numero di righe e un'anteprima delle prime N righe per ciascuna.
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Database SQLite non trovato al percorso: {db_path}")

    abs_path = os.path.abspath(db_path)
    file_size_bytes = os.path.getsize(abs_path)

    conn = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
    conn.row_factory = dict_factory
    cursor = conn.cursor()

    try:
        # Elenco tabelle e viste utente (escluse tabelle di sistema sqlite_*)
        if table_filter:
            cursor.execute(
                "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table', 'view') AND name = ? ORDER BY name",
                (table_filter,)
            )
        else:
            cursor.execute(
                "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        
        objects = cursor.fetchall()
        tables_data: Dict[str, Any] = {}

        for obj in objects:
            tbl_name = obj["name"]
            tbl_type = obj["type"]
            tbl_sql = obj.get("sql") or ""

            # Colonne (PRAGMA table_info)
            cursor.execute(f'PRAGMA table_info("{tbl_name}")')
            raw_columns = cursor.fetchall()
            columns = []
            for col in raw_columns:
                columns.append({
                    "cid": col.get("cid"),
                    "name": col.get("name"),
                    "type": col.get("type"),
                    "notnull": bool(col.get("notnull")),
                    "dflt_value": col.get("dflt_value"),
                    "pk": bool(col.get("pk"))
                })

            # Indici (PRAGMA index_list)
            indices = []
            try:
                cursor.execute(f'PRAGMA index_list("{tbl_name}")')
                raw_indices = cursor.fetchall()
                for idx in raw_indices:
                    indices.append({
                        "name": idx.get("name"),
                        "unique": bool(idx.get("unique")),
                        "origin": idx.get("origin"),
                        "partial": bool(idx.get("partial"))
                    })
            except Exception:
                pass

            # Foreign Keys (PRAGMA foreign_key_list)
            foreign_keys = []
            try:
                cursor.execute(f'PRAGMA foreign_key_list("{tbl_name}")')
                raw_fks = cursor.fetchall()
                for fk in raw_fks:
                    foreign_keys.append({
                        "id": fk.get("id"),
                        "seq": fk.get("seq"),
                        "table": fk.get("table"),
                        "from": fk.get("from"),
                        "to": fk.get("to"),
                        "on_update": fk.get("on_update"),
                        "on_delete": fk.get("on_delete")
                    })
            except Exception:
                pass

            # Conteggio totale record
            count = 0
            try:
                cursor.execute(f'SELECT COUNT(*) as cnt FROM "{tbl_name}"')
                row_cnt = cursor.fetchone()
                count = row_cnt["cnt"] if row_cnt else 0
            except Exception:
                pass

            # Anteprima prime N righe
            sample_rows = []
            try:
                cursor.execute(f'SELECT * FROM "{tbl_name}" LIMIT ?', (max(0, limit),))
                sample_rows = cursor.fetchall()
            except Exception:
                pass

            tables_data[tbl_name] = {
                "type": tbl_type,
                "sql": tbl_sql,
                "columns": columns,
                "indices": indices,
                "foreign_keys": foreign_keys,
                "count": count,
                "rows_sample_count": len(sample_rows),
                "rows": sample_rows
            }

        return {
            "success": True,
            "database": abs_path,
            "size_bytes": file_size_bytes,
            "tables_count": len(tables_data),
            "tables": tables_data
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. QUERY SICURA (READ-ONLY)
# ---------------------------------------------------------------------------

FORBIDDEN_QUERY_KEYWORDS = [
    r"\bINSERT\b", r"\bUPDATE\b", r"\bDELETE\b", r"\bDROP\b",
    r"\bCREATE\b", r"\bALTER\b", r"\bREPLACE\b", r"\bTRUNCATE\b",
    r"\bATTACH\b", r"\bDETACH\b", r"\bVACUUM\b", r"\bREINDEX\b",
    r"\bGRANT\b", r"\bREVOKE\b"
]

def execute_query(db_path: str, sql: str, params: Optional[Union[List[Any], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Esegue una query SELECT in modalità sicura di sola lettura.
    Rifiuta qualsiasi istruzione di mutazione e attiva PRAGMA query_only = ON.
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Database SQLite non trovato: {db_path}")

    # Pulizia preliminare commenti per validazione keyword
    cleaned_sql = re.sub(r"--.*?$", "", sql, flags=re.MULTILINE)
    cleaned_sql = re.sub(r"/\*.*?\*/", "", cleaned_sql, flags=re.DOTALL).strip()

    if not cleaned_sql:
        raise ValueError("Query SQL vuota.")

    # Controllo che la query non contenga comandi di mutazione
    for pattern in FORBIDDEN_QUERY_KEYWORDS:
        if re.search(pattern, cleaned_sql, re.IGNORECASE):
            raise PermissionError(
                f"BLOCCO DI SICUREZZA READ-ONLY: La keyword '{pattern.replace(r'\b', '')}' "
                "non è ammessa nel comando 'query'. Usa il comando 'mutate' per operazioni di scrittura."
            )

    abs_path = os.path.abspath(db_path)
    conn = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
    conn.row_factory = dict_factory
    cursor = conn.cursor()

    try:
        # Attiva blocco query_only a livello di motore SQLite
        cursor.execute("PRAGMA query_only = ON;")

        if params:
            cursor.execute(cleaned_sql, params)
        else:
            cursor.execute(cleaned_sql)

        rows = cursor.fetchall()
        columns = [col[0] for col in cursor.description] if cursor.description else []

        return {
            "success": True,
            "database": abs_path,
            "query": cleaned_sql,
            "columns": columns,
            "row_count": len(rows),
            "rows": rows
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. MUTAZIONE TRANSAZIONALE CON BLOCCO SALVAVITA (MUTATE)
# ---------------------------------------------------------------------------

def create_db_backup(db_path: str) -> str:
    """Crea una copia di backup .bak prima di qualsiasi mutazione."""
    abs_path = os.path.abspath(db_path)
    backup_path = abs_path + ".bak"
    shutil.copy2(abs_path, backup_path)
    return backup_path


def restore_db_backup(backup_path: str, target_db_path: str) -> None:
    """Ripristina il file database dal backup in caso di fallimento."""
    if os.path.exists(backup_path):
        shutil.copy2(backup_path, target_db_path)


def check_destructive_safety(sql: str, force_destructive: bool = False) -> None:
    """
    Blocco Salvavita: Rifiuta DROP TABLE, TRUNCATE, DELETE o UPDATE senza clausola WHERE,
    salvo che non sia esplicitamente fornito force_destructive=True.
    """
    if force_destructive:
        return

    cleaned_sql = re.sub(r"--.*?$", "", sql, flags=re.MULTILINE)
    cleaned_sql = re.sub(r"/\*.*?\*/", "", cleaned_sql, flags=re.DOTALL).strip()

    # Rifiuta DROP TABLE non autorizzato
    if re.search(r"\bDROP\s+TABLE\b", cleaned_sql, re.IGNORECASE):
        raise ValueError(
            "BLOCCO SALVAVITA SQLITE: Rifiutata query 'DROP TABLE' distruttiva. "
            "Specificare --force-destructive se l'operazione è intenzionale."
        )

    # Rifiuta DELETE FROM senza clausola WHERE
    if re.search(r"\bDELETE\s+FROM\s+[\"']?\w+[\"']?\s*(?:;|\Z)", cleaned_sql, re.IGNORECASE):
        raise ValueError(
            "BLOCCO SALVAVITA SQLITE: Rifiutata query 'DELETE FROM' priva di clausola WHERE. "
            "Specificare --force-destructive se si intende cancellare l'intera tabella."
        )

    # Rifiuta UPDATE senza clausola WHERE
    # pattern: UPDATE table SET col=val (senza WHERE successivo prima del ; o end)
    if re.search(r"\bUPDATE\s+[\"']?\w+[\"']?\s+SET\b", cleaned_sql, re.IGNORECASE):
        if not re.search(r"\bWHERE\b", cleaned_sql, re.IGNORECASE):
            raise ValueError(
                "BLOCCO SALVAVITA SQLITE: Rifiutata query 'UPDATE' priva di clausola WHERE. "
                "Specificare --force-destructive se si intende aggiornare indiscriminatamente tutte le righe."
            )


def execute_mutate_sql(db_path: str, sql: str, params: Optional[Union[List[Any], Dict[str, Any]]] = None,
                       force_destructive: bool = False) -> Dict[str, Any]:
    """Esegue una query SQL di mutazione all'interno di una transazione protetta con backup preventivo."""
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Database SQLite non trovato: {db_path}")

    check_destructive_safety(sql, force_destructive=force_destructive)
    backup_file = create_db_backup(db_path)

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    try:
        cursor.execute("BEGIN IMMEDIATE")
        if params:
            cursor.execute(sql, params)
        else:
            # Suddivide eventuali statement multipli preservando la transazione atomica
            statements = [s.strip() for s in sql.split(";") if s.strip()]
            for stmt in statements:
                cursor.execute(stmt)
        
        rows_affected = cursor.rowcount
        conn.commit()

        return {
            "success": True,
            "action": "sql_mutate",
            "database": os.path.abspath(db_path),
            "rows_affected": rows_affected,
            "backup_created": backup_file
        }
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        conn.close()
        # Ripristino da backup immediato
        restore_db_backup(backup_file, db_path)
        raise RuntimeError(f"BLOCCO SALVAVITA: Mutazione fallita e database ripristinato da .bak: {str(e)}") from e
    finally:
        try:
            conn.close()
        except Exception:
            pass


def save_table_rows_from_grid(db_path: str, table_name: str, rows: List[Dict[str, Any]],
                              force_destructive: bool = False) -> Dict[str, Any]:
    """
    Aggiorna l'intero set di righe di una tabella a partire dal payload inviato da Data Grid (sqlite_viewer.html).
    Integra il Blocco Salvavita Anti-Svuotamento: rifiuta categoricamente payload vuoti se la tabella conteneva record.
    """
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Database SQLite non trovato: {db_path}")

    abs_path = os.path.abspath(db_path)

    # 1. Verifica conteggio originale e schema
    conn_check = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
    conn_check.row_factory = dict_factory
    cur_check = conn_check.cursor()
    try:
        cur_check.execute(f'PRAGMA table_info("{table_name}")')
        cols_info = cur_check.fetchall()
        if not cols_info:
            raise ValueError(f"La tabella '{table_name}' non esiste nel database {abs_path}.")

        cur_check.execute(f'SELECT COUNT(*) as cnt FROM "{table_name}"')
        existing_count = cur_check.fetchone()["cnt"]
    finally:
        conn_check.close()

    # 2. Blocco Salvavita Anti-Svuotamento
    if existing_count > 0 and len(rows) == 0 and not force_destructive:
        raise ValueError(
            f"BLOCCO SALVAVITA ANTI-SVUOTAMENTO: Rifiutato salvataggio con 0 righe per la tabella '{table_name}' "
            f"che contiene attualmente {existing_count} record. (Passa force_destructive=True per confermare lo svuotamento)."
        )

    # 3. Backup preventivo
    backup_file = create_db_backup(db_path)

    # 4. Transazione atomica
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    try:
        cursor.execute("PRAGMA foreign_keys = OFF;")
        cursor.execute("BEGIN IMMEDIATE")

        # Se ci sono righe nel payload, svuota e reinserisce preservando lo schema
        cursor.execute(f'DELETE FROM "{table_name}"')

        if rows:
            valid_col_names = [col["name"] for col in cols_info]
            # Determina le colonne presenti nel primo record o in valid_col_names
            sample_keys = set().union(*(r.keys() for r in rows))
            insert_cols = [c for c in valid_col_names if c in sample_keys]

            if not insert_cols:
                raise ValueError(f"Nessuna colonna valida trovata nelle righe fornite per la tabella '{table_name}'.")

            placeholders = ", ".join(["?"] * len(insert_cols))
            cols_clause = ", ".join([f'"{c}"' for c in insert_cols])
            insert_sql = f'INSERT INTO "{table_name}" ({cols_clause}) VALUES ({placeholders})'

            data_tuples = []
            for r in rows:
                data_tuples.append(tuple(r.get(c) for c in insert_cols))

            cursor.executemany(insert_sql, data_tuples)

        cursor.execute("PRAGMA foreign_keys = ON;")
        conn.commit()

        return {
            "success": True,
            "action": "save_table_rows",
            "table": table_name,
            "previous_count": existing_count,
            "new_count": len(rows),
            "rows_saved": len(rows),
            "backup_created": backup_file
        }
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        conn.close()
        restore_db_backup(backup_file, db_path)
        raise RuntimeError(f"BLOCCO SALVAVITA: Salvataggio griglia fallito e database ripristinato: {str(e)}") from e
    finally:
        try:
            conn.close()
        except Exception:
            pass


def execute_mutate_payload(db_path: str, payload_data: Dict[str, Any], force_destructive: bool = False) -> Dict[str, Any]:
    """Interpreta ed esegue un payload di mutazione JSON."""
    action = payload_data.get("action", "")
    
    if action == "save_table_rows" or "table" in payload_data and "rows" in payload_data:
        table_name = payload_data.get("table") or payload_data.get("table_name")
        rows = payload_data.get("rows", [])
        return save_table_rows_from_grid(db_path, table_name, rows, force_destructive=force_destructive)
    
    elif "sql" in payload_data or "query" in payload_data:
        sql = payload_data.get("sql") or payload_data.get("query")
        params = payload_data.get("params")
        return execute_mutate_sql(db_path, sql, params=params, force_destructive=force_destructive)
    
    else:
        raise ValueError(f"Payload di mutazione non riconosciuto o privo di 'action'/'table'/'sql': {payload_data.keys()}")


# ---------------------------------------------------------------------------
# 4. INIZIALIZZAZIONE DATABASE DOGFOODING (INIT-DOGFOOD)
# ---------------------------------------------------------------------------

def init_dogfood_db(db_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Inizializza o ripristina il database di Dogfooding archivio_backoffice.sqlite
    con 4 tabelle realistiche contestualizzate per PMI/Studio:
    1. allievi_chitarra
    2. pagamenti_lezioni
    3. scadenziario_fornitori
    4. commesse_lavori
    """
    target_path = db_path or get_default_db_path()
    target_dir = os.path.dirname(os.path.abspath(target_path))
    if not os.path.exists(target_dir):
        os.makedirs(target_dir, exist_ok=True)

    # Se esiste già, crea un backup prima di re-inizializzare
    if os.path.exists(target_path):
        create_db_backup(target_path)

    conn = sqlite3.connect(target_path)
    cursor = conn.cursor()

    try:
        cursor.execute("PRAGMA foreign_keys = ON;")

        # 1. Tabella allievi_chitarra
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS allievi_chitarra (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome_allievo TEXT NOT NULL,
            nome TEXT,
            cognome TEXT,
            telefono TEXT,
            email TEXT,
            livello TEXT DEFAULT 'Intermedio',
            tariffa_oraria REAL DEFAULT 35.0,
            tariffa_lezione_eur REAL DEFAULT 35.0,
            pacchetto_lezioni INTEGER DEFAULT 0,
            attivo INTEGER DEFAULT 1,
            note TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # 2. Tabella pagamenti_lezioni
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS pagamenti_lezioni (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            allievo_id INTEGER NOT NULL,
            data_lezione TEXT NOT NULL,
            data_pagamento TEXT,
            ore REAL DEFAULT 1.0,
            importo REAL NOT NULL,
            importo_eur REAL NOT NULL,
            pagato INTEGER DEFAULT 1,
            metodo TEXT DEFAULT 'Bonifico',
            metodo_pagamento TEXT DEFAULT 'Bonifico',
            fattura_emessa INTEGER DEFAULT 0,
            stato_riconciliazione TEXT DEFAULT 'riconciliato',
            note TEXT,
            FOREIGN KEY (allievo_id) REFERENCES allievi_chitarra (id) ON DELETE CASCADE
        );
        """)

        # 3. Tabella scadenziario_fornitori
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS scadenziario_fornitori (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fornitore TEXT NOT NULL,
            piva TEXT,
            numero_fattura TEXT,
            descrizione TEXT,
            data_fattura TEXT,
            data_scadenza TEXT NOT NULL,
            importo REAL NOT NULL,
            importo_eur REAL NOT NULL,
            pagato INTEGER DEFAULT 0,
            iban TEXT,
            categoria TEXT DEFAULT 'Utenze',
            stato_pagamento TEXT DEFAULT 'in_scadenza',
            note_contestazione TEXT
        );
        """)

        # 4. Tabella commesse_lavori
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS commesse_lavori (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            codice TEXT NOT NULL UNIQUE,
            codice_commessa TEXT,
            cliente TEXT NOT NULL,
            titolo TEXT NOT NULL,
            data_inizio TEXT,
            data_apertura TEXT,
            data_consegna TEXT,
            stato TEXT DEFAULT 'in_corso',
            budget REAL DEFAULT 0.0,
            importo_preventivato REAL DEFAULT 0.0,
            ore_preventivate REAL DEFAULT 0.0,
            ore_effettive REAL DEFAULT 0.0,
            materiale_mancante TEXT
        );
        """)

        # Disabilita temporaneamente i controlli FK durante il re-seed pulito
        cursor.execute("PRAGMA foreign_keys = OFF;")

        # Svuota tabelle per re-seed pulito
        cursor.execute("DELETE FROM pagamenti_lezioni")
        cursor.execute("DELETE FROM allievi_chitarra")
        cursor.execute("DELETE FROM scadenziario_fornitori")
        cursor.execute("DELETE FROM commesse_lavori")
        try:
            cursor.execute("DELETE FROM sqlite_sequence WHERE name IN ('allievi_chitarra', 'pagamenti_lezioni', 'scadenziario_fornitori', 'commesse_lavori')")
        except Exception:
            pass

        # Dati 1: allievi_chitarra (8 record)
        allievi = [
            ("Marco Rossi", "Marco", "Rossi", "+39 340 1234567", "marco.rossi@email.it", "Avanzato", 40.0, 40.0, 10, 1, "Preparazione ammissione conservatorio pop-rock"),
            ("Sofia Bianchi", "Sofia", "Bianchi", "+39 338 9876543", "sofia.b@gmail.com", "Intermedio", 35.0, 35.0, 5, 1, "Fingerpicking e ritmica acustica"),
            ("Anthony V.", "Anthony", "V.", "+39 347 5551234", "anthony.music@libero.it", "Principiante", 30.0, 30.0, 10, 1, "Lezioni bisettimanali, preferenza mercoledì 17:30"),
            ("Matteo Ferrari", "Matteo", "Ferrari", "+39 329 4443322", "matteo.ferrari@outlook.com", "Avanzato", 45.0, 45.0, 0, 1, "Tecnica lead guitar, sweep picking ed effettistica"),
            ("Laura Neri", "Laura", "Neri", "+39 349 1122334", "laura.neri88@virgilio.it", "Intermedio", 35.0, 35.0, 5, 1, "Canzoni d'autore e accordi aperti"),
            ("Luca Moretti", "Luca", "Moretti", "+39 333 7788990", "luca.moretti.guitar@gmail.com", "Principiante", 30.0, 30.0, 0, 1, "Primo acquisto chitarra classica completato"),
            ("Elena Rinaldi", "Elena", "Rinaldi", "+39 348 6677889", "elena.rinaldi@studio.it", "Intermedio", 35.0, 35.0, 10, 1, "Teoria e armonia modale applicata"),
            ("Davide Costa", "Davide", "Costa", "+39 320 9988776", "d.costa@techcompany.it", "Intermedio", 35.0, 35.0, 0, 0, "In pausa per trasferta lavorativa fino a fine mese")
        ]
        cursor.executemany("""
            INSERT INTO allievi_chitarra 
            (nome_allievo, nome, cognome, telefono, email, livello, tariffa_oraria, tariffa_lezione_eur, pacchetto_lezioni, attivo, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, allievi)

        # Dati 2: pagamenti_lezioni (10 record)
        pagamenti = [
            (1, "2026-11-02", "2026-11-02", 1.0, 40.0, 40.0, 1, "Bonifico", "Bonifico", 1, "riconciliato", "Quota pacchetto novembre"),
            (1, "2026-11-09", "2026-11-09", 1.0, 40.0, 40.0, 1, "Bonifico", "Bonifico", 1, "riconciliato", "Lezione lead guitar"),
            (2, "2026-11-03", "2026-11-03", 1.0, 35.0, 35.0, 1, "Satispay", "Satispay", 1, "riconciliato", "Satispay ID #8841"),
            (2, "2026-11-10", "2026-11-10", 1.0, 35.0, 35.0, 1, "Satispay", "Satispay", 1, "riconciliato", "Lezione acustica"),
            (3, "2026-11-04", "2026-11-04", 1.0, 30.0, 30.0, 1, "Contanti", "Contanti", 0, "da_fatturare", "Incassato a fine lezione studio"),
            (3, "2026-11-11", None, 1.0, 30.0, 30.0, 0, "Bonifico", "Bonifico", 0, "in_attesa", "In attesa bonifico concordato"),
            (4, "2026-10-28", "2026-10-29", 1.5, 67.5, 67.5, 1, "Bonifico", "Bonifico", 1, "riconciliato", "Sessione estesa teoria e tecnica"),
            (5, "2026-11-05", "2026-11-05", 1.0, 35.0, 35.0, 1, "Carta di Credito", "Carta di Credito", 1, "riconciliato", "POS studio transazione #3992"),
            (6, "2026-11-06", "2026-11-06", 1.0, 30.0, 30.0, 1, "Satispay", "Satispay", 1, "riconciliato", "Prima lezione pacchetto"),
            (7, "2026-11-07", "2026-11-07", 1.0, 35.0, 35.0, 1, "Bonifico", "Bonifico", 1, "riconciliato", "Bonifico istantaneo")
        ]
        cursor.executemany("""
            INSERT INTO pagamenti_lezioni 
            (allievo_id, data_lezione, data_pagamento, ore, importo, importo_eur, pagato, metodo, metodo_pagamento, fattura_emessa, stato_riconciliazione, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, pagamenti)

        # Dati 3: scadenziario_fornitori (8 record)
        fornitori = [
            ("Enel Energia S.p.A.", "IT00934061003", "FT-2026/9021", "Fornitura elettrica studio mese ottobre", "2026-10-20", "2026-11-20", 184.50, 184.50, 0, "IT60X0542811101000000123456", "Utenze", "in_scadenza", None),
            ("TIM Business", "IT00488410010", "FT-883921", "Connessione Fibra FTTH e linea telefonica", "2026-10-25", "2026-11-25", 65.00, 65.00, 0, "IT44Y020080110000000789012", "Telecomunicazioni", "in_scadenza", None),
            ("Netsons Hosting", "IT01838660684", "NET-2026-00412", "Rinnovo server VPS cloud e certificati SSL", "2026-11-01", "2026-12-01", 144.00, 144.00, 0, "IT12A030150320000000345678", "Software & Cloud", "in_scadenza", None),
            ("Studio Commercialista Dott. Bruni", "IT04512390371", "PARC-2026/18", "Consulenza contabile e adempimenti trimestrali", "2026-10-31", "2026-11-15", 350.00, 350.00, 1, "IT90B010300160000000901234", "Consulenze", "pagato", "Pagato con bonifico il 05/11"),
            ("Musical Box Strumenti Srl", "IT02394850231", "FATT-1102", "Set corde D'Addario e cavi jack Klotz per studio", "2026-11-04", "2026-11-30", 98.70, 98.70, 0, "IT33C083270160000000456789", "Materiale Studio", "in_scadenza", None),
            ("Amazon Web Services EMEA", "LU26375245", "AWS-INV-99210", "Servizi storage S3 backup e calcolo", "2026-11-02", "2026-11-12", 42.15, 42.15, 1, "IT88D050340170000000123987", "Software & Cloud", "pagato", "Addebito automatico carta aziendale"),
            ("Cancelleria & Stampati Treviso", "IT03847290264", "FT-341", "Toner stampante laser, raccoglitori e carta A4", "2026-10-15", "2026-11-15", 78.90, 78.90, 0, "IT77E020080110000000654321", "Materiale Studio", "in_scadenza", None),
            ("Software Licenze Audio VST", "DE304958210", "INV-VST-774", "Licenza plugin mastering e simulatore ampli", "2026-10-22", "2026-11-22", 129.00, 129.00, 0, "DE89370400440532013000", "Software & Cloud", "in_scadenza", "Verifica sconti promozionali applicati")
        ]
        cursor.executemany("""
            INSERT INTO scadenziario_fornitori
            (fornitore, piva, numero_fattura, descrizione, data_fattura, data_scadenza, importo, importo_eur, pagato, iban, categoria, stato_pagamento, note_contestazione)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, fornitori)

        # Dati 4: commesse_lavori (6 record)
        commesse = [
            ("COMM-2026-01", "COMM-2026-01", "Studio Associato Moretti", "Automazione Documentale e Dashboard Fogli", "2026-10-01", "2026-10-01", "2026-11-30", "in_corso", 2400.0, 2400.0, 40.0, 28.5, None),
            ("COMM-2026-02", "COMM-2026-02", "Meccanica Veneta Srl", "Integrazione Flussi Posta IMAP e Riconciliazione PEC", "2026-10-15", "2026-10-15", "2026-12-15", "in_corso", 3500.0, 3500.0, 50.0, 22.0, "Attesa credenziali casella secondaria"),
            ("COMM-2026-03", "COMM-2026-03", "Associazione Culturale Musica & Arte", "Piattaforma Iscrizioni e Calendario Corsi 2026", "2026-09-10", "2026-09-10", "2026-10-31", "completata", 1800.0, 1800.0, 30.0, 31.0, None),
            ("COMM-2026-04", "COMM-2026-04", "Edilizia Moderna Spa", "Archivio Digitale Cantieri e Notifiche Telegram", "2026-11-01", "2026-11-01", "2026-12-20", "in_corso", 4200.0, 4200.0, 60.0, 12.0, "In attesa autorizzazioni token Bot"),
            ("COMM-2026-05", "COMM-2026-05", "Ristorante Al Faro", "Digitalizzazione Menu Dinamico e Ordini Fornitori", "2026-10-20", "2026-10-20", "2026-11-25", "in_corso", 1200.0, 1200.0, 20.0, 15.0, None),
            ("COMM-2026-06", "COMM-2026-06", "Logistica Nord-Est Srl", "Audit Sicurezza e Ottimizzazione Storage NAS", "2026-11-05", "2026-11-05", "2026-11-18", "aperta", 950.0, 950.0, 15.0, 4.0, None)
        ]
        cursor.executemany("""
            INSERT INTO commesse_lavori
            (codice, codice_commessa, cliente, titolo, data_inizio, data_apertura, data_consegna, stato, budget, importo_preventivato, ore_preventivate, ore_effettive, materiale_mancante)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, commesse)

        cursor.execute("PRAGMA foreign_keys = ON;")
        conn.commit()

        return {
            "success": True,
            "database": os.path.abspath(target_path),
            "action": "init_dogfood",
            "tables_initialized": [
                {"table": "allievi_chitarra", "count": len(allievi)},
                {"table": "pagamenti_lezioni", "count": len(pagamenti)},
                {"table": "scadenziario_fornitori", "count": len(fornitori)},
                {"table": "commesse_lavori", "count": len(commesse)}
            ]
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. CLI & DISPATCHER ARGPARSE
# ---------------------------------------------------------------------------

def parse_json_or_file(arg_val: Optional[str]) -> Optional[Any]:
    """
    Interpreta un parametro stringa come JSON inline, percorso file JSON o stdin.
    Resiliente alle peculiarità di PowerShell che rimuove i doppi apici.
    """
    if not arg_val:
        return None
    val = arg_val.strip()
    if val == "-":
        return json.loads(sys.stdin.read())
    if os.path.exists(val):
        for enc in ["utf-8", "utf-8-sig", "utf-16", "cp1252"]:
            try:
                with open(val, "r", encoding=enc) as f:
                    return json.load(f)
            except Exception:
                continue
        with open(val, "r", encoding="utf-8", errors="replace") as f:
            return json.load(f)
    
    # 1. Tentativo JSON standard
    try:
        return json.loads(val)
    except Exception:
        pass

    # 2. Tentativo ast.literal_eval (es. chiavi/valori con apici singoli {'livello': 'Avanzato'})
    import ast
    try:
        evaluated = ast.literal_eval(val)
        if isinstance(evaluated, (dict, list)):
            return evaluated
    except Exception:
        pass

    # 3. Normalizzazione per shell Windows dove i doppi apici possono essere stati rimossi
    # es: {livello: Avanzato} -> {"livello": "Avanzato"}
    if (val.startswith("{") and val.endswith("}")) or (val.startswith("[") and val.endswith("]")):
        try:
            # Aggiunge doppi apici a chiavi e valori non quotati
            normalized = re.sub(r'([{,]\s*)([a-zA-Z0-9_]+)\s*:', r'\1"\2":', val)
            normalized = re.sub(r':\s*([a-zA-Z0-9_+\-]+)(\s*[,}])', r': "\1"\2', normalized)
            return json.loads(normalized)
        except Exception:
            pass

    # Se non è convertibile in struttura dict/list, solleva errore chiaro
    raise ValueError(
        f"Parametro non valido: previsto file JSON esistente o stringa JSON/dict valida, ricevuto: '{val}'"
    )


def main():
    parser = argparse.ArgumentParser(
        description="sqlite_engine.py - Motore Universale di Ispezione, Query e Mutazione SQLite"
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # 1. Comando 'inspect'
    inspect_parser = subparsers.add_parser("inspect", help="Ispeziona database (schema, indici, conteggi, righe)")
    inspect_parser.add_argument("db_pos", nargs="?", default=None, help="Percorso file .sqlite (opzionale, default: archivio_backoffice.sqlite)")
    inspect_parser.add_argument("--db", dest="db_opt", default=None, help="Percorso alternativo opzionale file .sqlite")
    inspect_parser.add_argument("--table", dest="table", default=None, help="Filtra solo su una specifica tabella")
    inspect_parser.add_argument("--limit", dest="limit", type=int, default=200, help="Limite righe di anteprima (default: 200)")
    inspect_parser.add_argument("--pretty", action="store_true", help="Formatta l'output JSON con indentazione a 2 spazi")

    # 2. Comando 'query'
    query_parser = subparsers.add_parser("query", help="Esegue query SELECT sicura in sola lettura")
    query_parser.add_argument("db_pos", nargs="?", default=None, help="Percorso file .sqlite")
    query_parser.add_argument("sql_pos", nargs="?", default=None, help="Query SQL SELECT")
    query_parser.add_argument("--db", dest="db_opt", default=None, help="Percorso database alternativo")
    query_parser.add_argument("--sql", dest="sql_opt", default=None, help="Stringa SQL SELECT alternativa")
    query_parser.add_argument("--params", dest="params", default=None, help="Parametri di binding in formato JSON (array o dict)")
    query_parser.add_argument("--pretty", action="store_true", help="Formatta l'output JSON")

    # 3. Comando 'mutate'
    mutate_parser = subparsers.add_parser("mutate", help="Esegue mutazione transazionale (SQL o salvataggio da griglia)")
    mutate_parser.add_argument("db_pos", nargs="?", default=None, help="Percorso file .sqlite")
    mutate_parser.add_argument("--db", dest="db_opt", default=None, help="Percorso database alternativo")
    mutate_parser.add_argument("--sql", dest="sql", default=None, help="Query SQL di mutazione (INSERT/UPDATE/DELETE/CREATE)")
    mutate_parser.add_argument("--payload", dest="payload", default=None, help="Payload JSON o percorso file (per Data Grid o query batch)")
    mutate_parser.add_argument("--params", dest="params", default=None, help="Parametri di binding in formato JSON")
    mutate_parser.add_argument("--force-destructive", action="store_true", help="Autorizza operazioni distruttive senza clausola WHERE o DROP")
    mutate_parser.add_argument("--pretty", action="store_true", help="Formatta l'output JSON")

    # 4. Comando 'init-dogfood'
    dogfood_parser = subparsers.add_parser("init-dogfood", help="Inizializza o ripristina archivio_backoffice.sqlite con 4 tabelle di prova")
    dogfood_parser.add_argument("db_pos", nargs="?", default=None, help="Percorso file .sqlite (opzionale)")
    dogfood_parser.add_argument("--db", dest="db_opt", default=None, help="Percorso file alternativo")
    dogfood_parser.add_argument("--pretty", action="store_true", help="Formatta l'output JSON")

    args = parser.parse_args()

    # Se invocato senza comando ma con un file come primo argomento
    if not args.command:
        if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
            target_candidate = sys.argv[1]
            if target_candidate.endswith(".sqlite") or target_candidate.endswith(".db"):
                try:
                    res = inspect_db(target_candidate)
                    print(safe_json_dumps(res, indent=2))
                    sys.exit(0)
                except Exception as e:
                    print(safe_json_dumps({"success": False, "error": str(e)}))
                    sys.exit(1)
        parser.print_help()
        sys.exit(1)

    indent = 2 if getattr(args, "pretty", False) else None

    # Determinazione percorso DB
    db_path = getattr(args, "db_opt", None) or getattr(args, "db_pos", None)
    if not db_path:
        db_path = get_default_db_path()

    try:
        if args.command == "inspect":
            res = inspect_db(db_path, table_filter=args.table, limit=args.limit)
            print(safe_json_dumps(res, indent=indent))

        elif args.command == "query":
            sql = getattr(args, "sql_opt", None) or getattr(args, "sql_pos", None)
            if not sql:
                raise ValueError("Nessuna query SQL specificata per il comando 'query'.")
            params = parse_json_or_file(args.params)
            res = execute_query(db_path, sql, params=params)
            print(safe_json_dumps(res, indent=indent))

        elif args.command == "mutate":
            force_destructive = getattr(args, "force_destructive", False)
            if args.payload:
                payload_data = parse_json_or_file(args.payload)
                if not isinstance(payload_data, dict):
                    raise ValueError("Il payload deve essere un oggetto JSON valido.")
                res = execute_mutate_payload(db_path, payload_data, force_destructive=force_destructive)
            elif args.sql:
                params = parse_json_or_file(args.params)
                res = execute_mutate_sql(db_path, args.sql, params=params, force_destructive=force_destructive)
            else:
                raise ValueError("Specificare --sql oppure --payload per il comando 'mutate'.")
            print(safe_json_dumps(res, indent=indent))

        elif args.command == "init-dogfood":
            res = init_dogfood_db(db_path)
            print(safe_json_dumps(res, indent=indent))

        sys.exit(0)

    except Exception as exc:
        err_res = {
            "success": False,
            "error": str(exc),
            "command": args.command,
            "database": db_path
        }
        print(safe_json_dumps(err_res, indent=indent))
        sys.exit(1)


if __name__ == "__main__":
    main()
