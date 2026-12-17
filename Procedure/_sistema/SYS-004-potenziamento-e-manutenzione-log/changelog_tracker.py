#!/usr/bin/env python3
"""
Monitoraggio incrementale del changelog ufficiale di Google Antigravity per SYS-004.

- Solo PC Manutentore: pre-check deterministico a 0 token su `releases.json`
  ogni `every_n_cycles` cicli del Watcher (default: 2 cicli = ~6 giorni).
- Database SQLite locale gitignored: `<ENGINE_ROOT>/Manutentore/antigravity_changelog.sqlite`.
- Estrae da `changelog.md` solo il Markdown delle release non ancora analizzate.
- Genera proposte in Corsia Gialla (`AGY-CHANGELOG-*` / `PROP-XX`) compatibili
  al 100% con il Centro Notifiche (`Approva` / `Scarta`).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import secrets
import sqlite3
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT_DEFAULT = SCRIPT_DIR.parents[2]
CONFIG_PATH_DEFAULT = SCRIPT_DIR / "config.json"

if str(ENGINE_ROOT_DEFAULT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT_DEFAULT))

from tools import workspace_paths  # noqa: E402

DEFAULT_CHANGELOG_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "every_n_cycles": 2,
    "products": ["hub", "models"],
    "initial_analyze_count": 5,
    "releases_url": "https://antigravity.google/api/releases.json",
    "changelog_md_url": "https://antigravity.google/docs/changelog.md",
    "http_timeout_sec": 10,
}

PRODUCT_TO_H2: Dict[str, str] = {
    "hub": "Antigravity App",
    "cli": "Antigravity CLI",
    "sdk": "Antigravity SDK",
    "ide": "Antigravity IDE",
    "vscode": "IDE extensions",
    "jetbrains": "IDE extensions",
    "eclipse": "IDE extensions",
    "visual-studio": "IDE extensions",
    "xcode": "IDE extensions",
    "zed": "IDE extensions",
}

USER_AGENT = "BackOffice-SYS004/1.0"
ALLOWED_RELEASE_STATUSES = ("seeded", "pending", "analyzed_no_action", "proposed")
ALLOWED_CATEGORIES = ("game_changer", "risk_warning")
ALLOWED_PROPOSAL_STATUSES = ("pending", "approved", "rejected", "error")


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_changelog_config(config_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CHANGELOG_CONFIG)
    if CONFIG_PATH_DEFAULT.is_file():
        try:
            raw = json.loads(CONFIG_PATH_DEFAULT.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict) and isinstance(raw.get("changelog_monitor"), dict):
                cfg.update(raw["changelog_monitor"])
        except Exception:
            pass
    if isinstance(config_override, dict):
        cfg.update(config_override)
    return cfg


def get_default_db_path(engine_root: Optional[Path] = None) -> Path:
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    return eng / "Manutentore" / "antigravity_changelog.sqlite"


def _connect_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(db_path: Path) -> Path:
    conn = _connect_db(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tracker_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS releases (
                product TEXT NOT NULL,
                version TEXT NOT NULL,
                release_date TEXT DEFAULT '',
                description TEXT DEFAULT '',
                url TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                summary TEXT DEFAULT '',
                raw_markdown TEXT DEFAULT '',
                first_seen_at TEXT NOT NULL,
                analyzed_at TEXT DEFAULT '',
                PRIMARY KEY (product, version)
            );

            CREATE TABLE IF NOT EXISTS proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bundle_id TEXT NOT NULL,
                proposal_id TEXT NOT NULL,
                product TEXT NOT NULL,
                version TEXT NOT NULL,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                target_files TEXT DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                decided_at TEXT DEFAULT '',
                decision_note TEXT DEFAULT '',
                commit_sha TEXT DEFAULT '',
                UNIQUE(bundle_id, proposal_id)
            );
            """
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM tracker_meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO tracker_meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def fetch_releases_json(url: str, timeout: int = 10) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=max(2, int(timeout))) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("releases.json non è un oggetto JSON valido")
    return data


def fetch_changelog_markdown(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/markdown, text/plain, */*"})
    with urllib.request.urlopen(req, timeout=max(2, int(timeout))) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _build_fallback_markdown(product: str, version: str, release_obj: Optional[Dict[str, Any]] = None) -> str:
    obj = release_obj if isinstance(release_obj, dict) else {}
    desc = str(obj.get("description") or "").strip()
    date = str(obj.get("date") or "").strip()
    summary = str(obj.get("summary") or "").strip()
    url = str(obj.get("url") or "").strip()
    link = str(obj.get("link") or "").strip()
    surfaces = obj.get("surfaces") if isinstance(obj.get("surfaces"), list) else []
    highlights = obj.get("highlights") if isinstance(obj.get("highlights"), list) else []

    lines: List[str] = [f"### {product} {version}"]
    if date:
        lines.append(f"Date: {date}")
    if desc:
        lines.append(f"\n**{desc}**")
    if summary:
        lines.append(f"\n{summary}")
    if surfaces:
        lines.append(f"\nSurfaces: {', '.join(str(s) for s in surfaces)}")
    if highlights:
        lines.append("\n**Highlights:**")
        for h in highlights:
            lines.append(f"* {str(h).strip()}")
    if link:
        full_link = f"https://antigravity.google{link}" if link.startswith("/") else link
        lines.append(f"\nLink: {full_link}")
    if url:
        full_url = f"https://antigravity.google{url}" if url.startswith("/") else url
        lines.append(f"Changelog URL: {full_url}")
    return "\n".join(lines).strip()


def extract_release_markdown(
    changelog_md: str,
    product: str,
    version: str,
    release_obj: Optional[Dict[str, Any]] = None,
) -> str:
    prod = str(product or "").strip().lower()
    ver = str(version or "").strip()
    if not ver:
        return _build_fallback_markdown(prod, ver, release_obj)

    if prod == "models" or not changelog_md:
        return _build_fallback_markdown(prod, ver, release_obj)

    h2_title = PRODUCT_TO_H2.get(prod)
    if not h2_title:
        return _build_fallback_markdown(prod, ver, release_obj)

    # Trova la sezione H2 corrispondente (case-insensitive)
    h2_pat = re.compile(rf"^##\s+{re.escape(h2_title)}\s*$", re.MULTILINE | re.IGNORECASE)
    m_h2 = h2_pat.search(changelog_md)
    if not m_h2:
        return _build_fallback_markdown(prod, ver, release_obj)

    sec_start = m_h2.end()
    m_next_h2 = re.search(r"^##\s+", changelog_md[sec_start:], re.MULTILINE)
    section = changelog_md[sec_start : sec_start + m_next_h2.start()] if m_next_h2 else changelog_md[sec_start:]

    ver_clean = ver.lstrip("vV")
    h3_pat = re.compile(
        rf"^###\s+\[v?{re.escape(ver_clean)}\]\([^\n]*\)\s*$|^###\s+v?{re.escape(ver_clean)}\s*$",
        re.MULTILINE | re.IGNORECASE,
    )
    m_h3 = h3_pat.search(section)
    if not m_h3:
        return _build_fallback_markdown(prod, ver, release_obj)

    block_start = m_h3.start()
    rest = section[m_h3.end() :]
    m_end = re.search(r"^\s*---\s*$|^###\s+\[v?[0-9]", rest, re.MULTILINE)
    block = section[block_start : m_h3.end() + m_end.start()] if m_end else section[block_start:]
    return block.strip()


def _list_pending_rows(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT product, version, release_date, description, url, status, summary, raw_markdown, first_seen_at, analyzed_at
        FROM releases
        WHERE status = 'pending'
        ORDER BY release_date DESC, first_seen_at DESC, version DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def probe_changelog(
    engine_root: Optional[Path] = None,
    *,
    db_path: Optional[Path | str] = None,
    force: bool = False,
    increment_cycle: bool = False,
    products: Optional[Sequence[str]] = None,
    initial_analyze_count: Optional[int] = None,
    releases_data: Optional[Dict[str, Any]] = None,
    changelog_md: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Pre-check deterministico a 0 token del changelog ufficiale Antigravity."""
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    cfg = load_changelog_config(config)
    if not force and not cfg.get("enabled", True):
        return {"ok": True, "due": False, "has_pending": False, "pending_count": 0, "reason": "disabled"}

    eff_db = Path(db_path).expanduser().resolve() if db_path else get_default_db_path(eng)
    init_db(eff_db)

    every_n = max(1, int(cfg.get("every_n_cycles") or 2))
    eff_products = [
        str(p).strip().lower()
        for p in (products if products is not None else (cfg.get("products") or ["hub", "models"]))
        if str(p).strip()
    ]
    eff_initial = max(0, int(initial_analyze_count if initial_analyze_count is not None else (cfg.get("initial_analyze_count") or 5)))
    timeout_sec = max(2, int(cfg.get("http_timeout_sec") or 10))
    releases_url = str(cfg.get("releases_url") or DEFAULT_CHANGELOG_CONFIG["releases_url"])
    changelog_md_url = str(cfg.get("changelog_md_url") or DEFAULT_CHANGELOG_CONFIG["changelog_md_url"])

    conn = _connect_db(eff_db)
    try:
        cycle_counter = int(_get_meta(conn, "cycle_counter", "0") or 0)
        if increment_cycle:
            cycle_counter += 1
            _set_meta(conn, "cycle_counter", str(cycle_counter))
            conn.commit()

        existing_pending = _list_pending_rows(conn)
        if (
            not force
            and increment_cycle
            and (cycle_counter % every_n) != 0
            and len(existing_pending) == 0
        ):
            return {
                "ok": True,
                "due": False,
                "has_pending": False,
                "pending_count": 0,
                "pending_releases": [],
                "cycle_counter": cycle_counter,
                "every_n_cycles": every_n,
                "db_path": str(eff_db),
                "reason": "waiting_cycle",
            }

        # Fetch releases.json (o usa fixture di test)
        try:
            data = releases_data if releases_data is not None else fetch_releases_json(releases_url, timeout=timeout_sec)
        except Exception as exc:
            return {
                "ok": False,
                "due": True,
                "error": f"releases_fetch_failed: {exc}",
                "has_pending": len(existing_pending) > 0,
                "pending_count": len(existing_pending),
                "pending_releases": [
                    {
                        "product": r["product"],
                        "version": r["version"],
                        "date": r["release_date"],
                        "description": r["description"],
                        "url": r["url"],
                    }
                    for r in existing_pending
                ],
                "cycle_counter": cycle_counter,
                "every_n_cycles": every_n,
                "db_path": str(eff_db),
            }

        raw_releases = data.get("releases") if isinstance(data.get("releases"), list) else []
        filtered: List[Dict[str, Any]] = [
            r for r in raw_releases
            if isinstance(r, dict)
            and str(r.get("product") or "").strip().lower() in eff_products
            and str(r.get("version") or "").strip()
        ]
        latest_map = data.get("latest") if isinstance(data.get("latest"), dict) else {}

        seeded_at = _get_meta(conn, "seeded_at", "")
        ts_now = now_iso()
        release_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in filtered:
            p_k = str(r.get("product") or "").strip().lower()
            v_k = str(r.get("version") or "").strip()
            # Arricchisci con highlights da `latest` se presenti
            enriched = dict(r)
            lat = latest_map.get(p_k)
            if isinstance(lat, dict) and str(lat.get("version") or "").strip() == v_k and lat.get("highlights"):
                enriched.setdefault("highlights", lat.get("highlights"))
            release_lookup[(p_k, v_k)] = enriched

        newly_inserted = 0
        if not seeded_at:
            # Bootstrap iniziale: per 'hub' lascia le ultime `eff_initial` in pending, il resto seeded;
            # per 'models' e altri prodotti lascia lo storico in seeded così rileverà solo i futuri.
            hub_seen = 0
            for r in filtered:
                p_k = str(r.get("product") or "").strip().lower()
                v_k = str(r.get("version") or "").strip()
                r_date = str(r.get("date") or "").strip()
                r_desc = str(r.get("description") or "").strip()
                r_url = str(r.get("url") or "").strip()
                if p_k == "hub" and hub_seen < eff_initial:
                    st = "pending"
                    hub_seen += 1
                else:
                    st = "seeded"
                    if p_k == "hub":
                        hub_seen += 1
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO releases
                    (product, version, release_date, description, url, status, first_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (p_k, v_k, r_date, r_desc, r_url, st, ts_now),
                )
                if cur.rowcount > 0:
                    newly_inserted += 1
            _set_meta(conn, "seeded_at", ts_now)
        else:
            for r in filtered:
                p_k = str(r.get("product") or "").strip().lower()
                v_k = str(r.get("version") or "").strip()
                r_date = str(r.get("date") or "").strip()
                r_desc = str(r.get("description") or "").strip()
                r_url = str(r.get("url") or "").strip()
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO releases
                    (product, version, release_date, description, url, status, first_seen_at)
                    VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (p_k, v_k, r_date, r_desc, r_url, ts_now),
                )
                if cur.rowcount > 0:
                    newly_inserted += 1

        _set_meta(conn, "last_check_at", ts_now)
        if data.get("contentHash"):
            _set_meta(conn, "last_content_hash", str(data.get("contentHash")))
        conn.commit()

        # Popola raw_markdown per eventuali pending che non ce l'hanno ancora
        pending_rows = _list_pending_rows(conn)
        need_md = [r for r in pending_rows if not str(r.get("raw_markdown") or "").strip()]
        md_error = ""
        if need_md:
            md_text = ""
            need_remote_md = any(str(r.get("product") or "").lower() != "models" for r in need_md)
            if changelog_md is not None:
                md_text = changelog_md
            elif need_remote_md:
                try:
                    md_text = fetch_changelog_markdown(changelog_md_url, timeout=timeout_sec)
                except Exception as exc:
                    md_error = f"changelog_md_fetch_failed: {exc}"
            for r in need_md:
                p_k = str(r["product"]).lower()
                v_k = str(r["version"])
                extracted = extract_release_markdown(
                    md_text,
                    p_k,
                    v_k,
                    release_obj=release_lookup.get((p_k, v_k)),
                )
                conn.execute(
                    "UPDATE releases SET raw_markdown = ? WHERE product = ? AND version = ?",
                    (extracted, p_k, v_k),
                )
            conn.commit()
            pending_rows = _list_pending_rows(conn)

        return {
            "ok": True,
            "due": True,
            "has_pending": len(pending_rows) > 0,
            "pending_count": len(pending_rows),
            "newly_inserted": newly_inserted,
            "pending_releases": [
                {
                    "product": r["product"],
                    "version": r["version"],
                    "date": r["release_date"],
                    "description": r["description"],
                    "url": r["url"],
                }
                for r in pending_rows
            ],
            "cycle_counter": cycle_counter,
            "every_n_cycles": every_n,
            "md_error": md_error,
            "db_path": str(eff_db),
        }
    finally:
        conn.close()


def export_pending(
    engine_root: Optional[Path] = None,
    *,
    db_path: Optional[Path | str] = None,
    out_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    eff_db = Path(db_path).expanduser().resolve() if db_path else get_default_db_path(eng)
    init_db(eff_db)
    conn = _connect_db(eff_db)
    try:
        rows = _list_pending_rows(conn)
        payload = {
            "ok": True,
            "exported_at": now_iso(),
            "db_path": str(eff_db),
            "pending_count": len(rows),
            "releases": [
                {
                    "product": r["product"],
                    "version": r["version"],
                    "date": r["release_date"],
                    "description": r["description"],
                    "url": f"https://antigravity.google{r['url']}" if str(r["url"]).startswith("/") else r["url"],
                    "markdown": r["raw_markdown"],
                }
                for r in rows
            ],
        }
    finally:
        conn.close()

    if out_path:
        out_p = Path(out_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        payload["out_path"] = str(out_p)
    return payload


def mark_analyzed(
    engine_root: Optional[Path] = None,
    *,
    db_path: Optional[Path | str] = None,
    items: Sequence[Tuple[str, str]] = (),
    status: str = "analyzed_no_action",
    summary: str = "",
) -> Dict[str, Any]:
    st = str(status or "analyzed_no_action").strip().lower()
    if st not in ALLOWED_RELEASE_STATUSES:
        return {"ok": False, "error": f"invalid_status: {st}"}
    if not items:
        return {"ok": False, "error": "no_items_specified"}

    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    eff_db = Path(db_path).expanduser().resolve() if db_path else get_default_db_path(eng)
    init_db(eff_db)
    ts = now_iso()
    updated = 0
    conn = _connect_db(eff_db)
    try:
        for prod, ver in items:
            cur = conn.execute(
                """
                UPDATE releases
                SET status = ?, summary = ?, analyzed_at = ?
                WHERE product = ? AND version = ?
                """,
                (st, str(summary or "").strip(), ts, str(prod).strip().lower(), str(ver).strip()),
            )
            updated += cur.rowcount
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "updated": updated, "status": st, "db_path": str(eff_db)}


def _slugify(text: str, max_len: int = 36) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (s[:max_len].strip("-") or "proposta")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _load_optimizer_engine(engine_root: Path) -> Any:
    import importlib.util

    script = engine_root / "Procedure" / "_sistema" / "SYS-004-potenziamento-e-manutenzione-log" / "optimizer_engine.py"
    spec = importlib.util.spec_from_file_location("_sys004_optimizer_engine_from_changelog", str(script))
    if not spec or not spec.loader:
        raise RuntimeError(f"Impossibile caricare optimizer_engine.py da {script}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def create_changelog_proposal(
    engine_root: Optional[Path] = None,
    user_root: Optional[Path] = None,
    *,
    db_path: Optional[Path | str] = None,
    product: str,
    version: str,
    category: str,
    title: str,
    problem: str,
    fix: str,
    reason: str,
    target_files: Sequence[str],
    proposal_md: str = "",
    allow_new_file: bool = False,
    bundle_id: str = "",
    notify: bool = False,
    send_toast: bool = True,
    state_db: Optional[Path] = None,
) -> Dict[str, Any]:
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    usr = Path(user_root).expanduser().resolve() if user_root else workspace_paths.get_user_root(engine_root=eng)
    cat = str(category or "").strip().lower()
    if cat not in ALLOWED_CATEGORIES:
        return {"ok": False, "error": f"invalid_category: {cat} (usa game_changer o risk_warning)"}

    clean_files = [
        str(f or "").strip().replace("\\", "/").lstrip("./")
        for f in (target_files or ())
        if str(f or "").strip()
    ]
    if not clean_files:
        return {
            "ok": False,
            "error": "missing_target_files",
            "detail": "Specificare almeno un file reale della suite in --target-files.",
        }

    existing_files = [f for f in clean_files if (eng / f).exists()]
    if not allow_new_file and not existing_files:
        return {
            "ok": False,
            "error": "target_files_not_found",
            "detail": f"Nessuno dei file target esiste in {eng}: {clean_files}",
            "target_files": clean_files,
        }

    prod = str(product or "hub").strip().lower()
    ver = str(version or "").strip()
    eff_db = Path(db_path).expanduser().resolve() if db_path else get_default_db_path(eng)
    init_db(eff_db)

    inbox_dir = workspace_paths.get_maintainer_proposals_inbox_dir(engine_root=eng)
    ts_compact = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    eff_bundle_id = str(bundle_id or "").strip() or f"AGY-CHANGELOG-{ts_compact}-{secrets.token_hex(2)}"
    bdir = inbox_dir / eff_bundle_id
    props_dir = bdir / "proposals"
    props_dir.mkdir(parents=True, exist_ok=True)

    mf_path = bdir / "manifest.json"
    if mf_path.is_file():
        manifest = json.loads(mf_path.read_text(encoding="utf-8-sig"))
        if not isinstance(manifest, dict):
            manifest = {}
    else:
        manifest = {
            "bundle_id": eff_bundle_id,
            "source": "antigravity_changelog",
            "client_alias": "antigravity-changelog",
            "created_at": now_iso(),
            "maintainer_status": "awaiting_approval",
            "proposals": [],
        }

    proposals_list = manifest.setdefault("proposals", [])
    next_num = len(proposals_list) + 1
    prop_id = f"PROP-{next_num:02d}"
    folder_name = f"{prop_id}-{_slugify(title)}"
    pdir = props_dir / folder_name
    pdir.mkdir(parents=True, exist_ok=True)

    # Recupera eventuale URL release dal DB
    rel_url = ""
    conn = _connect_db(eff_db)
    try:
        row = conn.execute(
            "SELECT url FROM releases WHERE product = ? AND version = ?",
            (prod, ver),
        ).fetchone()
        if row and row["url"]:
            rel_url = f"https://antigravity.google{row['url']}" if str(row["url"]).startswith("/") else str(row["url"])
    finally:
        conn.close()

    kind_str = "changelog_game_changer" if cat == "game_changer" else "changelog_risk_warning"
    severity_str = "high" if cat == "risk_warning" else "medium"
    body_md = str(proposal_md or "").strip()
    if not body_md:
        body_md = (
            f"## Problema / Opportunità concreta\n{problem.strip()}\n\n"
            f"## Modifica proposta\n{fix.strip()}\n\n"
            f"## Motivazione approvazione\n{reason.strip()}\n\n"
            f"## File target\n" + "\n".join(f"- `{f}`" for f in clean_files) + "\n"
        )

    full_prop_md = (
        f"# {title.strip()}\n\n"
        f"- kind: `{kind_str}`\n"
        f"- target_path: `{clean_files[0]}`\n"
        f"- target_files: `{', '.join(clean_files)}`\n"
        f"- severity: `{severity_str}`\n"
        f"- antigravity_release: `{prod} {ver}`\n"
        f"- category: `{cat}`\n"
        + (f"- changelog_url: {rel_url}\n" if rel_url else "")
        + f"\n{body_md}\n"
    )
    prop_md_path = pdir / "PROPOSAL.md"
    prop_md_path.write_text(full_prop_md, encoding="utf-8")

    proposals_list.append(
        {
            "id": prop_id,
            "folder": folder_name,
            "title": title.strip(),
            "kind": kind_str,
            "target_path": clean_files[0],
            "target_files": clean_files,
            "severity": severity_str,
            "occurrences": 1,
            "antigravity_product": prod,
            "antigravity_version": ver,
            "category": cat,
        }
    )
    _atomic_write_json(mf_path, manifest)

    ts = now_iso()
    conn = _connect_db(eff_db)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO proposals
            (bundle_id, proposal_id, product, version, category, title, target_files, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (eff_bundle_id, prop_id, prod, ver, cat, title.strip(), json.dumps(clean_files, ensure_ascii=False), ts),
        )
        conn.execute(
            """
            UPDATE releases
            SET status = 'proposed', analyzed_at = ?,
                summary = CASE WHEN summary = '' THEN ? ELSE summary || ' | ' || ? END
            WHERE product = ? AND version = ?
            """,
            (ts, title.strip(), title.strip(), prod, ver),
        )
        conn.commit()
    finally:
        conn.close()

    notify_res: Optional[Dict[str, Any]] = None
    if notify:
        opt_mod = _load_optimizer_engine(eng)
        cat_label = "Game Changer" if cat == "game_changer" else "Rischio/Breaking"
        notif_title = f"[Antigravity {ver} — {cat_label}] {title.strip()}"
        notify_res = opt_mod.notify_maintainer_blocked(
            engine_root=eng,
            user_root=usr,
            title=notif_title,
            body=problem.strip(),
            details=f"Target: {', '.join(clean_files)}" + (f" | {rel_url}" if rel_url else ""),
            send_toast=send_toast,
            bundle_id=eff_bundle_id,
            proposal_id=prop_id,
            kind="yellow_proposal",
            reason=reason.strip(),
            problem=problem.strip(),
            fix=fix.strip(),
            files=clean_files,
            state_db=state_db,
        )

    return {
        "ok": True,
        "bundle_id": eff_bundle_id,
        "proposal_id": prop_id,
        "proposal_folder": folder_name,
        "proposal_md_path": str(prop_md_path),
        "manifest_path": str(mf_path),
        "target_files": clean_files,
        "db_path": str(eff_db),
        "notify": notify_res,
    }


def record_proposal_decision(
    engine_root: Optional[Path] = None,
    *,
    db_path: Optional[Path | str] = None,
    bundle_id: str,
    proposal_id: str,
    status: str,
    note: str = "",
    commit_sha: str = "",
) -> Dict[str, Any]:
    st = str(status or "").strip().lower()
    if st not in ALLOWED_PROPOSAL_STATUSES:
        return {"ok": False, "error": f"invalid_status: {st}"}
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    eff_db = Path(db_path).expanduser().resolve() if db_path else get_default_db_path(eng)
    if not eff_db.is_file():
        return {"ok": False, "error": "db_not_found", "db_path": str(eff_db)}

    conn = _connect_db(eff_db)
    try:
        cur = conn.execute(
            """
            UPDATE proposals
            SET status = ?, decided_at = ?, decision_note = ?, commit_sha = ?
            WHERE bundle_id = ? AND proposal_id = ?
            """,
            (st, now_iso(), str(note or "").strip(), str(commit_sha or "").strip(), str(bundle_id).strip(), str(proposal_id).strip()),
        )
        conn.commit()
        return {"ok": True, "updated": cur.rowcount, "bundle_id": bundle_id, "proposal_id": proposal_id, "status": st}
    finally:
        conn.close()


def get_status(
    engine_root: Optional[Path] = None,
    *,
    db_path: Optional[Path | str] = None,
) -> Dict[str, Any]:
    eng = Path(engine_root).expanduser().resolve() if engine_root else workspace_paths.get_engine_root()
    eff_db = Path(db_path).expanduser().resolve() if db_path else get_default_db_path(eng)
    init_db(eff_db)
    conn = _connect_db(eff_db)
    try:
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM tracker_meta").fetchall()}
        counts_rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM releases GROUP BY status").fetchall()
        release_counts = {r["status"]: int(r["cnt"]) for r in counts_rows}
        recent_analyzed = [
            dict(r)
            for r in conn.execute(
                """
                SELECT product, version, release_date, status, summary, analyzed_at
                FROM releases
                WHERE status IN ('pending', 'analyzed_no_action', 'proposed')
                ORDER BY release_date DESC, version DESC
                LIMIT 15
                """
            ).fetchall()
        ]
        proposals = [
            dict(r)
            for r in conn.execute(
                """
                SELECT bundle_id, proposal_id, product, version, category, title, status, created_at, decided_at
                FROM proposals
                ORDER BY id DESC
                LIMIT 20
                """
            ).fetchall()
        ]
        return {
            "ok": True,
            "db_path": str(eff_db),
            "meta": meta,
            "release_counts": release_counts,
            "recent_releases": recent_analyzed,
            "proposals": proposals,
        }
    finally:
        conn.close()


def _parse_versions_arg(product: str, version: str, versions: str) -> List[Tuple[str, str]]:
    items: List[Tuple[str, str]] = []
    if versions:
        for chunk in versions.split(","):
            c = chunk.strip()
            if not c:
                continue
            if ":" in c:
                p, v = c.split(":", 1)
                items.append((p.strip().lower(), v.strip()))
            elif product:
                items.append((product.strip().lower(), c))
    elif product and version:
        items.append((product.strip().lower(), version.strip()))
    return items


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Antigravity Changelog Tracker (SYS-004)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Pre-check 0-token del changelog Antigravity.")
    p_probe.add_argument("--force", action="store_true")
    p_probe.add_argument("--increment-cycle", action="store_true")
    p_probe.add_argument("--products", default="")
    p_probe.add_argument("--initial-analyze", type=int, default=None)
    p_probe.add_argument("--db", default="")
    p_probe.add_argument("--json", action="store_true")

    p_exp = sub.add_parser("export-pending", help="Esporta le release pending con Markdown completo.")
    p_exp.add_argument("--out", default="")
    p_exp.add_argument("--db", default="")
    p_exp.add_argument("--json", action="store_true")

    p_mark = sub.add_parser("mark-analyzed", help="Marca una o più release come analizzate.")
    p_mark.add_argument("--product", default="")
    p_mark.add_argument("--version", default="")
    p_mark.add_argument("--versions", default="", help="Lista separata da virgola nel formato product:version")
    p_mark.add_argument("--status", default="analyzed_no_action")
    p_mark.add_argument("--summary", default="")
    p_mark.add_argument("--db", default="")
    p_mark.add_argument("--json", action="store_true")

    p_prop = sub.add_parser("create-proposal", help="Crea una proposta Corsia Gialla da changelog.")
    p_prop.add_argument("--product", required=True)
    p_prop.add_argument("--version", required=True)
    p_prop.add_argument("--category", required=True, choices=list(ALLOWED_CATEGORIES))
    p_prop.add_argument("--title", required=True)
    p_prop.add_argument("--problem", required=True)
    p_prop.add_argument("--fix", required=True)
    p_prop.add_argument("--reason", required=True)
    p_prop.add_argument("--target-files", required=True)
    p_prop.add_argument("--allow-new-file", action="store_true")
    p_prop.add_argument("--proposal-md", default="")
    p_prop.add_argument("--proposal-md-file", default="")
    p_prop.add_argument("--bundle-id", default="")
    p_prop.add_argument("--notify", action="store_true")
    p_prop.add_argument("--no-toast", action="store_true")
    p_prop.add_argument("--db", default="")
    p_prop.add_argument("--json", action="store_true")

    p_dec = sub.add_parser("record-decision", help="Registra decisione Approva/Scarta nel DB changelog.")
    p_dec.add_argument("--bundle-id", required=True)
    p_dec.add_argument("--proposal-id", required=True)
    p_dec.add_argument("--status", required=True, choices=list(ALLOWED_PROPOSAL_STATUSES))
    p_dec.add_argument("--note", default="")
    p_dec.add_argument("--commit", default="")
    p_dec.add_argument("--db", default="")
    p_dec.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Stato sintetico del tracker changelog.")
    p_st.add_argument("--db", default="")
    p_st.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    eng = workspace_paths.get_engine_root()
    usr = workspace_paths.get_user_root(engine_root=eng)
    db_opt = args.db or None

    if args.command == "probe":
        prods = [p.strip() for p in args.products.split(",") if p.strip()] if args.products else None
        res = probe_changelog(
            eng,
            db_path=db_opt,
            force=bool(args.force),
            increment_cycle=bool(args.increment_cycle),
            products=prods,
            initial_analyze_count=args.initial_analyze,
        )
    elif args.command == "export-pending":
        res = export_pending(eng, db_path=db_opt, out_path=args.out or None)
    elif args.command == "mark-analyzed":
        items = _parse_versions_arg(args.product, args.version, args.versions)
        res = mark_analyzed(eng, db_path=db_opt, items=items, status=args.status, summary=args.summary)
    elif args.command == "create-proposal":
        prop_md = args.proposal_md
        if args.proposal_md_file:
            prop_md = Path(args.proposal_md_file).expanduser().read_text(encoding="utf-8")
        tfiles = [x.strip() for x in args.target_files.split(",") if x.strip()]
        res = create_changelog_proposal(
            eng,
            usr,
            db_path=db_opt,
            product=args.product,
            version=args.version,
            category=args.category,
            title=args.title,
            problem=args.problem,
            fix=args.fix,
            reason=args.reason,
            target_files=tfiles,
            proposal_md=prop_md,
            allow_new_file=bool(args.allow_new_file),
            bundle_id=args.bundle_id,
            notify=bool(args.notify),
            send_toast=not bool(args.no_toast),
        )
    elif args.command == "record-decision":
        res = record_proposal_decision(
            eng,
            db_path=db_opt,
            bundle_id=args.bundle_id,
            proposal_id=args.proposal_id,
            status=args.status,
            note=args.note,
            commit_sha=args.commit,
        )
    elif args.command == "status":
        res = get_status(eng, db_path=db_opt)
    else:
        res = {"ok": False, "error": f"unknown_command: {args.command}"}

    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
