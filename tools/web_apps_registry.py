#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/web_apps_registry.py
--------------------------
Registro deterministico delle web app (Engine DB + override/apprendimento Utente)
per distinguere automaticamente:
  - `persistent`   : nessuna 2FA obbligatoria -> ideale per lavoro silenzioso in background
  - `optional_2fa` : 2FA configurabile o 'Ricorda questo dispositivo' -> ottimo in background dopo login una tantum
  - `strict_2fa`   : 2FA/SCA/SPID/CIE obbligatoria a ogni sessione (home banking, PA) -> opera sul browser personale aperto

Comandi CLI:
  classify       Classifica URL/titolo/nome app e restituisce raccomandazione + pitch Zero-Tech
  onboard-login  Classifica e, se idonea, apre ChromeBackOffice sull'URL esatto per login una tantum
  record         Registra o aggiorna una web app (default: <USER_ROOT>/config/web_apps_user.json; --scope engine per Manutentore)
  mark-status    Aggiorna stato utente (connected | stay_personal | prompted | none) per un'app
  list           Elenca le web app nel registro (merged | engine | user)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import workspace_paths  # noqa: E402

SCHEMA_VERSION = 1
DEFAULT_CDP_PORT = 9223
ENGINE_REGISTRY_REL = Path("config") / "web_apps_registry.json"
USER_REGISTRY_FILENAME = "web_apps_user.json"

VALID_AUTH_MODES = ("persistent", "optional_2fa", "strict_2fa")
VALID_USER_STATUSES = ("connected", "stay_personal", "prompted", "none")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")
    return s or "web_app"


def get_engine_registry_path(engine_root: Optional[Path | str] = None) -> Path:
    root = Path(engine_root).resolve() if engine_root else REPO_ROOT
    return root / ENGINE_REGISTRY_REL


def get_user_registry_path(user_root: Optional[Path | str] = None) -> Path:
    cfg_dir = workspace_paths.get_user_config_dir(
        engine_root=REPO_ROOT,
        user_root=user_root,
    )
    return cfg_dir / USER_REGISTRY_FILENAME


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, path)
    return path


def load_engine_registry(engine_root: Optional[Path | str] = None) -> Dict[str, Any]:
    path = get_engine_registry_path(engine_root=engine_root)
    if not path.is_file():
        return {
            "version": SCHEMA_VERSION,
            "ignored_patterns": {},
            "strict_2fa_heuristics": {},
            "apps": [],
        }
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        return {"version": SCHEMA_VERSION, "ignored_patterns": {}, "strict_2fa_heuristics": {}, "apps": []}
    return data


def _default_user_registry() -> Dict[str, Any]:
    return {
        "version": SCHEMA_VERSION,
        "overrides": {},
        "user_states": {},
    }


def load_user_registry(user_root: Optional[Path | str] = None) -> Dict[str, Any]:
    path = get_user_registry_path(user_root=user_root)
    if not path.is_file():
        return _default_user_registry()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return _default_user_registry()
        overrides = raw.get("overrides") if isinstance(raw.get("overrides"), dict) else {}
        states = raw.get("user_states") if isinstance(raw.get("user_states"), dict) else {}
        return {
            "version": int(raw.get("version") or SCHEMA_VERSION),
            "overrides": overrides,
            "user_states": states,
        }
    except Exception:
        return _default_user_registry()


def save_user_registry(data: Dict[str, Any], user_root: Optional[Path | str] = None) -> Path:
    path = get_user_registry_path(user_root=user_root)
    payload = {
        "version": SCHEMA_VERSION,
        "overrides": data.get("overrides") if isinstance(data.get("overrides"), dict) else {},
        "user_states": data.get("user_states") if isinstance(data.get("user_states"), dict) else {},
    }
    return _atomic_write_json(path, payload)


def parse_url_parts(raw_url: Optional[str]) -> Dict[str, str]:
    raw = str(raw_url or "").strip()
    if not raw:
        return {"raw": "", "normalized_url": "", "scheme": "", "host": "", "path": ""}

    low = raw.lower()
    if re.match(r"^[a-z][a-z0-9+.-]*://", low) or low.startswith(("about:", "javascript:", "data:")):
        candidate = raw
    else:
        candidate = f"https://{raw}"

    try:
        parsed = urllib.parse.urlsplit(candidate)
    except Exception:
        return {"raw": raw, "normalized_url": raw, "scheme": "", "host": "", "path": ""}

    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().strip(".")
    if host.startswith("www.") and len(host) > 4:
        host_no_www = host[4:]
    else:
        host_no_www = host
    path = (parsed.path or "").lower()
    norm_url = candidate if scheme in ("http", "https") and host else raw
    return {
        "raw": raw,
        "normalized_url": norm_url,
        "scheme": scheme,
        "host": host,
        "host_no_www": host_no_www,
        "path": path,
    }


def normalize_domain(raw_domain_or_url: Optional[str]) -> str:
    raw = str(raw_domain_or_url or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw or "/" in raw:
        parts = parse_url_parts(raw)
        return parts.get("host_no_www") or parts.get("host") or ""
    dom = raw.strip(".")
    if dom.startswith("www.") and len(dom) > 4:
        dom = dom[4:]
    return dom


def _domain_matches(host: str, host_no_www: str, path: str, pattern: str) -> bool:
    pat = (pattern or "").strip().lower()
    if not pat:
        return False
    # Path token match (es. "wp-admin")
    if "." not in pat and "/" not in pat:
        return f"/{pat}" in (path or "")
    pat_clean = pat[4:] if pat.startswith("www.") and len(pat) > 4 else pat
    for h in (host, host_no_www):
        if not h:
            continue
        if h == pat_clean or h.endswith(f".{pat_clean}"):
            return True
    return False


def _is_ignored(parts: Dict[str, str], title: str, engine_data: Dict[str, Any]) -> bool:
    raw = parts.get("raw", "").strip().lower()
    host = parts.get("host", "")
    host_no_www = parts.get("host_no_www", "")
    path = parts.get("path", "")
    title_low = (title or "").strip().lower()

    ign = engine_data.get("ignored_patterns") if isinstance(engine_data.get("ignored_patterns"), dict) else {}
    for sch in ign.get("schemes") or []:
        if raw.startswith(str(sch).lower()):
            return True
    for h in ign.get("hosts") or []:
        if host == str(h).lower() or host_no_www == str(h).lower():
            return True
    for suf in ign.get("host_suffixes") or []:
        if host.endswith(str(suf).lower()):
            return True

    full_no_scheme = f"{host}{path}"
    for pat in ign.get("url_patterns") or []:
        p = str(pat).lower()
        if "*" in p:
            rx = "^.*" + re.escape(p).replace(r"\*", "[^/]*") + ".*$"
            if re.match(rx, full_no_scheme) or re.match(rx, raw):
                return True
        else:
            if p in full_no_scheme or p in raw:
                return True

    if not raw and title_low in ("", "new tab", "nuova scheda", "untitled", "senza titolo"):
        return True
    return False


def _match_app_list_by_domain(
    apps: List[Dict[str, Any]], host: str, host_no_www: str, path: str
) -> Optional[Dict[str, Any]]:
    if not host and not path:
        return None
    best: Optional[Tuple[int, Dict[str, Any]]] = None
    for app in apps:
        if not isinstance(app, dict):
            continue
        for dom in app.get("domains") or []:
            if _domain_matches(host, host_no_www, path, str(dom)):
                score = len(str(dom))
                if best is None or score > best[0]:
                    best = (score, app)
    return best[1] if best else None


def _match_app_list_by_alias(
    apps: List[Dict[str, Any]], query: str, title: str
) -> Optional[Dict[str, Any]]:
    haystacks = [s.strip().lower() for s in (query, title) if s and s.strip()]
    if not haystacks:
        return None
    best: Optional[Tuple[int, Dict[str, Any]]] = None
    for app in apps:
        if not isinstance(app, dict):
            continue
        candidates = [str(app.get("id") or ""), str(app.get("name") or "")] + [
            str(a) for a in (app.get("aliases") or [])
        ]
        for cand in candidates:
            c = cand.strip().lower()
            if len(c) < 3:
                continue
            rx = re.compile(r"(?<![a-z0-9])" + re.escape(c) + r"(?![a-z0-9])")
            for h in haystacks:
                if h == c or rx.search(h):
                    score = len(c) + (100 if h == c else 0)
                    if best is None or score > best[0]:
                        best = (score, app)
    return best[1] if best else None


def _matches_strict_2fa_heuristic(
    host: str, path: str, title: str, query: str, engine_data: Dict[str, Any]
) -> Optional[str]:
    heur = engine_data.get("strict_2fa_heuristics") if isinstance(engine_data.get("strict_2fa_heuristics"), dict) else {}
    dom_text = f"{host}{path}".lower()
    for kw in heur.get("domain_keywords") or []:
        k = str(kw).strip().lower()
        if k and k in dom_text:
            return f"domain:{k}"
    txt = f"{title or ''} {query or ''}".lower()
    for kw in heur.get("title_keywords") or []:
        k = str(kw).strip().lower()
        if k and k in txt:
            return f"title:{k}"
    return None


def probe_chrome_backoffice_tabs(port: int = DEFAULT_CDP_PORT, timeout: float = 0.25) -> Tuple[bool, List[Dict[str, str]]]:
    url = f"http://127.0.0.1:{int(port)}/json/list"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False, []
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not isinstance(data, list):
                return True, []
            tabs: List[Dict[str, str]] = []
            for item in data:
                if isinstance(item, dict) and item.get("type") == "page" and item.get("url"):
                    tabs.append({
                        "id": str(item.get("id") or ""),
                        "url": str(item.get("url") or ""),
                        "title": str(item.get("title") or ""),
                    })
            return True, tabs
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return False, []


def _find_matching_cdp_tabs(
    tabs: List[Dict[str, str]],
    target_host: str,
    target_host_no_www: str,
    app_domains: List[str],
) -> List[Dict[str, str]]:
    if not tabs:
        return []
    patterns: List[str] = []
    if target_host_no_www:
        patterns.append(target_host_no_www)
    for d in app_domains:
        if d and "." in d:
            patterns.append(d)
    if not patterns:
        return []

    matched: List[Dict[str, str]] = []
    for tab in tabs:
        tp = parse_url_parts(tab.get("url"))
        th = tp.get("host", "")
        th_nw = tp.get("host_no_www", "")
        tpath = tp.get("path", "")
        if any(_domain_matches(th, th_nw, tpath, pat) for pat in patterns):
            matched.append(tab)
    return matched


def build_zero_tech_pitch(app_name: str, auth_mode: str, target_url: str) -> str:
    label = app_name or "questa applicazione web"
    if auth_mode == "optional_2fa":
        return (
            f"Ti ho aperto **{label}** nel mio browser di lavoro dedicato proprio alla pagina giusta. "
            f"Se fai l'accesso qui **una sola volta** (e, se ti chiede un codice di sicurezza, spunti "
            f"*\"Ricorda questo dispositivo\"*), da questo momento in poi potrò svolgere questi lavori "
            f"su {label} **completamente in background**, senza rubarti il mouse né portare finestre in primo piano "
            f"mentre continui a lavorare. Appena hai effettuato l'accesso, dimmelo qui e procedo subito! "
            f"(Se invece preferisci che intervenga subito sulla tua finestra attuale, dimmelo pure.)"
        )
    if auth_mode == "persistent":
        return (
            f"Ti ho aperto **{label}** nel mio browser di lavoro dedicato proprio alla pagina giusta. "
            f"Se fai l'accesso qui **una sola volta**, da questo momento in poi potrò gestire {label} "
            f"**completamente in background** senza disturbarti né rubarti mouse o finestre mentre lavori ad altro. "
            f"Appena sei dentro, avvisami qui e completo subito l'operazione! "
            f"(Se invece preferisci che intervenga subito sulla tua finestra attuale, dimmelo pure.)"
        )
    return (
        f"Ti ho aperto **{label}** nel mio browser di lavoro dedicato proprio alla pagina giusta. "
        f"Se fai l'accesso qui **una sola volta** (spuntando *\"Ricorda questo dispositivo\"* se previsto), "
        f"da ora in poi potrò lavorare su {label} **completamente in background** senza disturbarti né portare "
        f"finestre in primo piano. Appena hai fatto l'accesso, dimmelo qui e procedo! "
        f"(Se invece questo portale richiede sempre la conferma dal telefono a ogni accesso, o preferisci che "
        f"intervenga subito sulla tua finestra attuale, dimmelo pure e me lo segno.)"
    )


def classify_web_app(
    url: Optional[str] = None,
    title: Optional[str] = None,
    query: Optional[str] = None,
    browser: Optional[str] = None,
    check_cdp: bool = True,
    port: int = DEFAULT_CDP_PORT,
    engine_root: Optional[Path | str] = None,
    user_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    engine_data = load_engine_registry(engine_root=engine_root)
    user_data = load_user_registry(user_root=user_root)
    parts = parse_url_parts(url)
    host = parts.get("host", "")
    host_no_www = parts.get("host_no_www", "")
    path = parts.get("path", "")
    title_str = str(title or "").strip()
    query_str = str(query or "").strip()

    if _is_ignored(parts, title_str, engine_data):
        return {
            "ok": True,
            "matched": False,
            "match_source": "ignored",
            "app_id": None,
            "name": title_str or host or parts.get("raw") or "Ignorato",
            "category": "ignored",
            "auth_mode": "ignored",
            "user_status": "none",
            "recommendation": "ignore",
            "target_url": parts.get("normalized_url") or "",
            "host": host,
            "browser": browser or None,
            "chrome_backoffice_online": None,
            "chrome_backoffice_has_tab": False,
            "chrome_backoffice_matching_tabs": [],
            "zero_tech_pitch": None,
            "suggested_command": None,
            "reason": "URL locale, pagina interna del browser o motore di ricerca: nessun intervento richiesto.",
        }

    engine_apps: List[Dict[str, Any]] = [
        a for a in (engine_data.get("apps") or []) if isinstance(a, dict)
    ]
    user_overrides_list: List[Dict[str, Any]] = [
        v for v in (user_data.get("overrides") or {}).values() if isinstance(v, dict)
    ]
    user_states: Dict[str, Any] = user_data.get("user_states") or {}

    matched_app: Optional[Dict[str, Any]] = None
    match_source = "unknown_web_app"
    heuristic_hit: Optional[str] = None

    # 1. User overrides (domain -> alias)
    matched_app = _match_app_list_by_domain(user_overrides_list, host, host_no_www, path)
    if matched_app:
        match_source = "user_override"
    else:
        matched_app = _match_app_list_by_alias(user_overrides_list, query_str, title_str)
        if matched_app:
            match_source = "user_override"

    # 2. Engine DB (domain -> alias)
    if not matched_app:
        matched_app = _match_app_list_by_domain(engine_apps, host, host_no_www, path)
        if matched_app:
            match_source = "engine_domain"
        else:
            matched_app = _match_app_list_by_alias(engine_apps, query_str, title_str)
            if matched_app:
                match_source = "engine_alias"

    # 3. Heuristic strict_2fa
    if not matched_app:
        heuristic_hit = _matches_strict_2fa_heuristic(host, path, title_str, query_str, engine_data)
        if heuristic_hit:
            match_source = "heuristic_strict_2fa"

    if matched_app:
        app_id = str(matched_app.get("id") or _slugify(matched_app.get("name") or host_no_www))
        app_name = str(matched_app.get("name") or host_no_www or query_str or title_str)
        category = str(matched_app.get("category") or "web_app")
        auth_mode = str(matched_app.get("auth_mode") or "unknown")
        app_domains = [str(d) for d in (matched_app.get("domains") or []) if d]
        login_url = str(matched_app.get("login_url") or "")
        notes = str(matched_app.get("notes") or "")
    elif heuristic_hit:
        app_id = _slugify(host_no_www or query_str or title_str or "strict_2fa_app")
        app_name = host_no_www or query_str or title_str or "Portale protetto 2FA"
        category = "banking_or_pa"
        auth_mode = "strict_2fa"
        app_domains = [host_no_www] if host_no_www else []
        login_url = parts.get("normalized_url") or ""
        notes = f"Classificato automaticamente come 2FA obbligatoria ({heuristic_hit})."
    else:
        app_id = _slugify(host_no_www or query_str or title_str or "web_app")
        app_name = query_str or host_no_www or title_str or "Applicazione web"
        category = "web_app"
        auth_mode = "unknown"
        app_domains = [host_no_www] if host_no_www else []
        login_url = parts.get("normalized_url") or ""
        notes = "Applicazione web non ancora in catalogo: idonea al login una tantum salvo 2FA obbligatoria."

    target_url = parts.get("normalized_url") or login_url or ""

    # User state lookup (by app_id, host_no_www, or legacy slugified host key e.g. instagram_com)
    host_slug = _slugify(host_no_www) if host_no_www else ""
    state_entry = (
        user_states.get(app_id)
        or (user_states.get(host_no_www) if host_no_www else None)
        or (user_states.get(host_slug) if host_slug else None)
        or {}
    )
    user_status = str(state_entry.get("status") or "none")

    cdp_online: Optional[bool] = None
    matching_tabs: List[Dict[str, str]] = []
    if check_cdp:
        cdp_online, all_tabs = probe_chrome_backoffice_tabs(port=port)
        matching_tabs = _find_matching_cdp_tabs(all_tabs, host, host_no_www, app_domains)
    has_cdp_tab = len(matching_tabs) > 0

    if auth_mode == "strict_2fa" or user_status == "stay_personal":
        recommendation = "stay_in_personal_browser"
        reason = (
            "L'app richiede autenticazione forte 2FA/SCA/SPID a ogni sessione: NON proporre il cambio browser, "
            "opera sulla finestra già autenticata dell'utente (con Safe Drafts)."
            if auth_mode == "strict_2fa"
            else "L'utente ha scelto di mantenere questa app sul proprio browser personale."
        )
    elif user_status == "connected" or has_cdp_tab:
        recommendation = "use_chrome_backoffice"
        reason = "Sessione già disponibile sul browser dedicato in background: usa ChromeBackOffice (:9223) — tool deterministico se esiste, altrimenti MCP chrome-devtools-mcp (take_snapshot + evaluate_script con settle ~500ms su menu/popover SPA asincroni) — invece di Computer Use."
    else:
        recommendation = "recommend_background_login"
        reason = (
            "Web app idonea al lavoro silenzioso in background: fermati prima di usare Computer Use sul browser personale, "
            "apri il browser dedicato sull'URL esatto e invita l'utente al login una tantum."
        )

    zero_tech_pitch = (
        build_zero_tech_pitch(app_name, auth_mode, target_url)
        if recommendation == "recommend_background_login"
        else None
    )
    suggested_command = (
        f'python tools/web_apps_registry.py onboard-login --url "{target_url}" --json'
        if recommendation == "recommend_background_login" and target_url
        else None
    )

    return {
        "ok": True,
        "matched": bool(matched_app or heuristic_hit),
        "match_source": match_source,
        "app_id": app_id,
        "name": app_name,
        "category": category,
        "auth_mode": auth_mode,
        "user_status": user_status,
        "prompt_count": int(state_entry.get("prompt_count") or 0),
        "last_prompted_at": state_entry.get("last_prompted_at"),
        "recommendation": recommendation,
        "target_url": target_url,
        "host": host,
        "browser": browser or None,
        "notes": notes,
        "chrome_backoffice_online": cdp_online,
        "chrome_backoffice_has_tab": has_cdp_tab,
        "chrome_backoffice_matching_tabs": matching_tabs,
        "zero_tech_pitch": zero_tech_pitch,
        "suggested_command": suggested_command,
        "reason": reason,
    }


def _launch_chrome_backoffice_show(
    target_url: str,
    port: int = DEFAULT_CDP_PORT,
    dock: bool = False,
) -> Dict[str, Any]:
    script = REPO_ROOT / "tools" / "chrome_backoffice.py"
    cmd = [
        sys.executable,
        str(script),
        "show",
        "--url",
        target_url,
        "--port",
        str(int(port)),
        "--dock" if dock else "--no-dock",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
        creationflags=creationflags,
    )
    out_raw = (proc.stdout or "").strip()
    try:
        parsed = json.loads(out_raw) if out_raw else {"ok": proc.returncode == 0}
    except Exception:
        parsed = {"ok": proc.returncode == 0, "stdout": out_raw, "stderr": (proc.stderr or "").strip()}
    parsed["returncode"] = proc.returncode
    return parsed


def onboard_login(
    url: Optional[str] = None,
    title: Optional[str] = None,
    query: Optional[str] = None,
    port: int = DEFAULT_CDP_PORT,
    dock: bool = False,
    force: bool = False,
    engine_root: Optional[Path | str] = None,
    user_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    info = classify_web_app(
        url=url,
        title=title,
        query=query,
        check_cdp=True,
        port=port,
        engine_root=engine_root,
        user_root=user_root,
    )

    if info["recommendation"] in ("stay_in_personal_browser", "ignore") and not force:
        return {
            "ok": True,
            "opened": False,
            "skipped_reason": info["reason"],
            **info,
        }

    target_url = info.get("target_url") or ""
    if not target_url:
        return {
            "ok": False,
            "opened": False,
            "error": "Nessun URL disponibile per aprire il browser dedicato (passa --url).",
            **info,
        }

    chrome_res = _launch_chrome_backoffice_show(target_url=target_url, port=port, dock=dock)

    # Aggiorna stato prompted in <USER_ROOT>/config/web_apps_user.json
    user_data = load_user_registry(user_root=user_root)
    app_key = info.get("app_id") or normalize_domain(target_url) or "web_app"
    now_iso = _utc_now_iso()
    st = user_data["user_states"].get(app_key) or {}
    if st.get("status") not in ("connected", "stay_personal"):
        st["status"] = "prompted"
    st["prompt_count"] = max(0, int(st.get("prompt_count") or 0)) + 1
    st["last_prompted_at"] = now_iso
    st["updated_at"] = now_iso
    st["last_url"] = target_url
    user_data["user_states"][app_key] = st
    save_user_registry(user_data, user_root=user_root)

    pitch = info.get("zero_tech_pitch") or build_zero_tech_pitch(
        info.get("name") or "", info.get("auth_mode") or "unknown", target_url
    )

    return {
        "ok": bool(chrome_res.get("ok", True)),
        "opened": bool(chrome_res.get("ok", True)),
        "target_url": target_url,
        "app_id": app_key,
        "app_name": info.get("name"),
        "auth_mode": info.get("auth_mode"),
        "recommendation": info.get("recommendation"),
        "prompt_count": st["prompt_count"],
        "zero_tech_pitch": pitch,
        "chrome_result": chrome_res,
    }


def record_web_app(
    name: str,
    auth_mode: str,
    domain: Optional[str] = None,
    url: Optional[str] = None,
    category: str = "web_app",
    login_url: Optional[str] = None,
    notes: str = "",
    status: Optional[str] = None,
    scope: str = "user",
    app_id: Optional[str] = None,
    engine_root: Optional[Path | str] = None,
    user_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    if auth_mode not in VALID_AUTH_MODES:
        raise ValueError(f"auth_mode non valido: '{auth_mode}'. Validi: {', '.join(VALID_AUTH_MODES)}.")
    if status is not None and status not in VALID_USER_STATUSES:
        raise ValueError(f"status non valido: '{status}'. Validi: {', '.join(VALID_USER_STATUSES)}.")
    if scope not in ("user", "engine"):
        raise ValueError("scope deve essere 'user' oppure 'engine'.")

    dom = normalize_domain(domain or url)
    if not dom:
        raise ValueError("Specifica almeno --domain oppure --url valido.")

    resolved_login = str(login_url or "").strip() or (parse_url_parts(url).get("normalized_url") if url else f"https://{dom}/")
    resolved_id = _slugify(app_id or name or dom)
    entry = {
        "id": resolved_id,
        "name": name.strip() or dom,
        "category": (category or "web_app").strip(),
        "auth_mode": auth_mode,
        "domains": [dom],
        "aliases": [name.strip().lower()] if name.strip() else [],
        "login_url": resolved_login,
        "notes": notes.strip(),
        "updated_at": _utc_now_iso(),
    }

    if scope == "engine":
        eng_path = get_engine_registry_path(engine_root=engine_root)
        eng_data = load_engine_registry(engine_root=engine_root)
        apps = [a for a in (eng_data.get("apps") or []) if isinstance(a, dict)]
        updated = False
        for i, existing in enumerate(apps):
            if existing.get("id") == resolved_id or dom in (existing.get("domains") or []):
                apps[i] = {**existing, **entry, "domains": sorted(set(list(existing.get("domains") or []) + [dom]))}
                updated = True
                break
        if not updated:
            apps.append(entry)
        eng_data["apps"] = apps
        _atomic_write_json(eng_path, eng_data)
        target_path = eng_path
    else:
        user_data = load_user_registry(user_root=user_root)
        user_data["overrides"][resolved_id] = entry
        if status is not None:
            st = user_data["user_states"].get(resolved_id) or {}
            st["status"] = status
            st["updated_at"] = _utc_now_iso()
            user_data["user_states"][resolved_id] = st
        target_path = save_user_registry(user_data, user_root=user_root)

    return {
        "ok": True,
        "scope": scope,
        "path": str(target_path),
        "entry": entry,
        "status": status,
    }


def mark_app_status(
    status: str,
    url: Optional[str] = None,
    domain: Optional[str] = None,
    app_id: Optional[str] = None,
    auth_mode: Optional[str] = None,
    notes: Optional[str] = None,
    engine_root: Optional[Path | str] = None,
    user_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    if status not in VALID_USER_STATUSES:
        raise ValueError(f"status non valido: '{status}'. Validi: {', '.join(VALID_USER_STATUSES)}.")
    if auth_mode is not None and auth_mode not in VALID_AUTH_MODES:
        raise ValueError(f"auth_mode non valido: '{auth_mode}'. Validi: {', '.join(VALID_AUTH_MODES)}.")

    info = classify_web_app(
        url=url or domain,
        query=app_id,
        check_cdp=False,
        engine_root=engine_root,
        user_root=user_root,
    )
    resolved_id = _slugify(app_id or info.get("app_id") or normalize_domain(domain or url))
    dom = normalize_domain(domain or url or info.get("target_url"))

    user_data = load_user_registry(user_root=user_root)
    now_iso = _utc_now_iso()
    st = user_data["user_states"].get(resolved_id) or {}
    st["status"] = status
    st["updated_at"] = now_iso
    if notes:
        st["notes"] = notes.strip()
    user_data["user_states"][resolved_id] = st

    if auth_mode is not None and dom:
        existing_ov = user_data["overrides"].get(resolved_id) or {}
        user_data["overrides"][resolved_id] = {
            "id": resolved_id,
            "name": existing_ov.get("name") or info.get("name") or dom,
            "category": existing_ov.get("category") or info.get("category") or "web_app",
            "auth_mode": auth_mode,
            "domains": sorted(set(list(existing_ov.get("domains") or []) + [dom])),
            "aliases": existing_ov.get("aliases") or [],
            "login_url": existing_ov.get("login_url") or info.get("target_url") or f"https://{dom}/",
            "notes": (notes or existing_ov.get("notes") or "").strip(),
            "updated_at": now_iso,
        }

    path = save_user_registry(user_data, user_root=user_root)
    return {
        "ok": True,
        "app_id": resolved_id,
        "status": status,
        "auth_mode": auth_mode or info.get("auth_mode"),
        "path": str(path),
    }


def list_web_apps(
    auth_mode: Optional[str] = None,
    category: Optional[str] = None,
    scope: str = "merged",
    engine_root: Optional[Path | str] = None,
    user_root: Optional[Path | str] = None,
) -> Dict[str, Any]:
    eng_data = load_engine_registry(engine_root=engine_root)
    usr_data = load_user_registry(user_root=user_root)
    states = usr_data.get("user_states") or {}

    merged: Dict[str, Dict[str, Any]] = {}
    if scope in ("merged", "engine"):
        for a in eng_data.get("apps") or []:
            if isinstance(a, dict) and a.get("id"):
                merged[str(a["id"])] = {**a, "source": "engine"}
    if scope in ("merged", "user"):
        for k, a in (usr_data.get("overrides") or {}).items():
            if isinstance(a, dict):
                aid = str(a.get("id") or k)
                merged[aid] = {**a, "source": "user"}

    items: List[Dict[str, Any]] = []
    for aid, item in merged.items():
        if auth_mode and item.get("auth_mode") != auth_mode:
            continue
        if category and item.get("category") != category:
            continue
        st = states.get(aid) or {}
        items.append({**item, "user_status": st.get("status", "none")})

    items.sort(key=lambda x: (str(x.get("auth_mode") or ""), str(x.get("name") or "").lower()))
    return {
        "ok": True,
        "scope": scope,
        "count": len(items),
        "engine_path": str(get_engine_registry_path(engine_root=engine_root)),
        "user_path": str(get_user_registry_path(user_root=user_root)),
        "apps": items,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_apps_registry.py",
        description="Classificazione web app (persistent / optional_2fa / strict_2fa) e onboarding proattivo ChromeBackOffice.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_cl = sub.add_parser("classify", help="Classifica una web app da URL, titolo o nome.")
    p_cl.add_argument("--url", default=None)
    p_cl.add_argument("--title", default=None)
    p_cl.add_argument("--query", default=None)
    p_cl.add_argument("--browser", default=None)
    p_cl.add_argument("--check-cdp", action=argparse.BooleanOptionalAction, default=True)
    p_cl.add_argument("--port", type=int, default=DEFAULT_CDP_PORT)
    p_cl.add_argument("--user-root", default=None)
    p_cl.add_argument("--json", action="store_true")

    p_ob = sub.add_parser("onboard-login", help="Apre ChromeBackOffice sull'URL esatto per il login una tantum (rifiuta strict_2fa).")
    p_ob.add_argument("--url", default=None)
    p_ob.add_argument("--title", default=None)
    p_ob.add_argument("--query", default=None)
    p_ob.add_argument("--port", type=int, default=DEFAULT_CDP_PORT)
    p_ob.add_argument("--dock", action=argparse.BooleanOptionalAction, default=False)
    p_ob.add_argument("--force", action="store_true")
    p_ob.add_argument("--user-root", default=None)
    p_ob.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("record", help="Registra/aggiorna una web app nel registro utente (o Engine con --scope engine).")
    p_rec.add_argument("--url", default=None)
    p_rec.add_argument("--domain", default=None)
    p_rec.add_argument("--name", required=True)
    p_rec.add_argument("--auth-mode", required=True, choices=VALID_AUTH_MODES)
    p_rec.add_argument("--category", default="web_app")
    p_rec.add_argument("--login-url", default=None)
    p_rec.add_argument("--notes", default="")
    p_rec.add_argument("--status", default=None, choices=VALID_USER_STATUSES)
    p_rec.add_argument("--scope", default="user", choices=("user", "engine"))
    p_rec.add_argument("--app-id", default=None)
    p_rec.add_argument("--user-root", default=None)
    p_rec.add_argument("--json", action="store_true")

    p_ms = sub.add_parser("mark-status", help="Aggiorna stato utente (connected | stay_personal | prompted | none).")
    p_ms.add_argument("--url", default=None)
    p_ms.add_argument("--domain", default=None)
    p_ms.add_argument("--app-id", default=None)
    p_ms.add_argument("--status", required=True, choices=VALID_USER_STATUSES)
    p_ms.add_argument("--auth-mode", default=None, choices=VALID_AUTH_MODES)
    p_ms.add_argument("--notes", default=None)
    p_ms.add_argument("--user-root", default=None)
    p_ms.add_argument("--json", action="store_true")

    p_ls = sub.add_parser("list", help="Elenca le web app registrate.")
    p_ls.add_argument("--auth-mode", default=None, choices=VALID_AUTH_MODES)
    p_ls.add_argument("--category", default=None)
    p_ls.add_argument("--scope", default="merged", choices=("merged", "engine", "user"))
    p_ls.add_argument("--user-root", default=None)
    p_ls.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    user_root = getattr(args, "user_root", None)
    try:
        if args.command == "classify":
            res = classify_web_app(
                url=args.url,
                title=args.title,
                query=args.query,
                browser=args.browser,
                check_cdp=bool(args.check_cdp),
                port=args.port,
                user_root=user_root,
            )
        elif args.command == "onboard-login":
            res = onboard_login(
                url=args.url,
                title=args.title,
                query=args.query,
                port=args.port,
                dock=bool(args.dock),
                force=bool(args.force),
                user_root=user_root,
            )
        elif args.command == "record":
            res = record_web_app(
                name=args.name,
                auth_mode=args.auth_mode,
                domain=args.domain,
                url=args.url,
                category=args.category,
                login_url=args.login_url,
                notes=args.notes,
                status=args.status,
                scope=args.scope,
                app_id=args.app_id,
                user_root=user_root,
            )
        elif args.command == "mark-status":
            res = mark_app_status(
                status=args.status,
                url=args.url,
                domain=args.domain,
                app_id=args.app_id,
                auth_mode=args.auth_mode,
                notes=args.notes,
                user_root=user_root,
            )
        elif args.command == "list":
            res = list_web_apps(
                auth_mode=args.auth_mode,
                category=args.category,
                scope=args.scope,
                user_root=user_root,
            )
        else:
            res = {"ok": False, "error": f"Comando non riconosciuto: {args.command}"}
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
