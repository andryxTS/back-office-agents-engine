#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/engine_proposals_inbox.py
-------------------------------
CLI dedicata al Manutentore per scaricare, aggregare, confermare (`ack`) ed
eliminare i bundle di proposte di ottimizzazione Engine depositati dai PC
clienti sul Drop-Box Cloudflare Worker (`backoffice-remote-support`).

Usa la stessa configurazione `~/.backoffice_remote_support.json` (`relayUrl`,
`maintainerKey`) del plugin MCP `remote-support`, con override tramite env:
- `REMOTE_SUPPORT_RELAY_URL`
- `REMOTE_SUPPORT_MAINTAINER_KEY`

100% Python stdlib, UTF-8 safe su Windows.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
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

_TOOLS_DIR = Path(__file__).resolve().parent
_ENGINE_ROOT = _TOOLS_DIR.parent
for _p in (str(_ENGINE_ROOT), str(_TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import workspace_paths  # noqa: E402

DEFAULT_RELAY_URL = "https://backoffice-remote-support.sgaia.workers.dev"
SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def load_maintainer_config(
    relay_url_override: Optional[str] = None,
    maintainer_key_override: Optional[str] = None,
) -> Tuple[str, str]:
    cfg_path = Path.home() / ".backoffice_remote_support.json"
    file_cfg: Dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                file_cfg = raw
        except Exception:
            pass

    relay = (
        (relay_url_override or "").strip()
        or os.environ.get("REMOTE_SUPPORT_RELAY_URL", "").strip()
        or str(file_cfg.get("relayUrl") or "").strip()
        or DEFAULT_RELAY_URL
    ).rstrip("/")

    key = (
        (maintainer_key_override or "").strip()
        or os.environ.get("REMOTE_SUPPORT_MAINTAINER_KEY", "").strip()
        or str(file_cfg.get("maintainerKey") or "").strip()
    )
    return relay, key


def _api_request(
    relay_url: str,
    maintainer_key: str,
    method: str,
    endpoint: str,
    body: Optional[Dict[str, Any]] = None,
    timeout: int = 15,
    require_auth: bool = True,
) -> Dict[str, Any]:
    if require_auth and not maintainer_key:
        return {
            "ok": False,
            "error": "missing_maintainer_key",
            "detail": "Configura maintainerKey in ~/.backoffice_remote_support.json o REMOTE_SUPPORT_MAINTAINER_KEY.",
        }
    url = f"{relay_url.rstrip('/')}{endpoint}"
    headers: Dict[str, str] = {"User-Agent": "BackOfficeSuite/2.0"}
    if maintainer_key:
        headers["X-Maintainer-Key"] = maintainer_key
    data_bytes = None
    if body is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            txt = resp.read().decode("utf-8", errors="replace")
            return json.loads(txt) if txt.strip() else {"ok": True}
    except urllib.error.HTTPError as exc:
        err_txt = exc.read().decode("utf-8", errors="replace")[:400]
        try:
            parsed = json.loads(err_txt)
            if isinstance(parsed, dict):
                parsed.setdefault("ok", False)
                parsed.setdefault("http_status", exc.code)
                return parsed
        except Exception:
            pass
        return {"ok": False, "error": f"http_{exc.code}", "detail": err_txt}
    except Exception as exc:
        return {"ok": False, "error": "network_error", "detail": str(exc)}


def test_connection(relay_url: str, maintainer_key: str) -> Dict[str, Any]:
    health = _api_request(relay_url, maintainer_key, "GET", "/health", require_auth=False)
    auth_check = _api_request(relay_url, maintainer_key, "GET", "/api/proposals/list?status=all&limit=1", require_auth=True)
    return {
        "ok": bool(health.get("ok") and auth_check.get("ok")),
        "relay_url": relay_url,
        "health": health,
        "auth_ok": bool(auth_check.get("ok")),
        "auth_error": None if auth_check.get("ok") else auth_check.get("error"),
    }


def list_proposals(
    relay_url: str,
    maintainer_key: str,
    status: str = "pending",
    limit: int = 50,
) -> Dict[str, Any]:
    qs = urllib.parse.urlencode({"status": status, "limit": max(1, min(200, int(limit)))})
    return _api_request(relay_url, maintainer_key, "GET", f"/api/proposals/list?{qs}")


def _safe_write_bundle_files(bundle_dir: Path, manifest: Dict[str, Any], files_map: Dict[str, str]) -> List[str]:
    bundle_root = bundle_dir.resolve()
    bundle_root.mkdir(parents=True, exist_ok=True)
    written: List[str] = []

    manifest_path = bundle_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    written.append("manifest.json")

    for rel_raw, content in (files_map or {}).items():
        rel_clean = str(rel_raw or "").replace("\\", "/").lstrip("/")
        if not rel_clean or ".." in Path(rel_clean).parts:
            continue
        target = (bundle_root / rel_clean).resolve()
        try:
            target.relative_to(bundle_root)
        except ValueError:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")
        written.append(rel_clean)
    return written


def build_aggregated_summary(inbox_dir: Path) -> Dict[str, Any]:
    groups: Dict[str, Dict[str, Any]] = {}
    bundles_seen = 0
    for entry in sorted(inbox_dir.iterdir()):
        if not entry.is_dir():
            continue
        mf = entry / "manifest.json"
        if not mf.is_file():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if m.get("maintainer_status") in ("processed", "archived"):
            continue
        if str(m.get("source") or "").strip().lower() == "antigravity_changelog" or entry.name.startswith("AGY-CHANGELOG-"):
            continue
        bundles_seen += 1
        bid = str(m.get("bundle_id") or entry.name)
        calias = str(m.get("client_alias") or "unknown")
        for p in (m.get("proposals") or []):
            if not isinstance(p, dict):
                continue
            fp = str(p.get("fingerprint") or p.get("target_path") or p.get("slug") or bid)
            g = groups.get(fp)
            if g is None:
                g = {
                    "fingerprint": fp,
                    "kind": str(p.get("kind") or ""),
                    "target_path": str(p.get("target_path") or ""),
                    "title": str(p.get("title") or p.get("slug") or ""),
                    "max_severity": str(p.get("severity") or "medium"),
                    "total_occurrences": 0,
                    "clients": [],
                    "bundles": [],
                }
                groups[fp] = g
            sev = str(p.get("severity") or "medium").lower()
            if SEVERITY_RANK.get(sev, 0) > SEVERITY_RANK.get(g["max_severity"].lower(), 0):
                g["max_severity"] = sev
            g["total_occurrences"] += int(p.get("occurrences") or 1)
            if calias not in g["clients"]:
                g["clients"].append(calias)
            g["bundles"].append({"bundle_id": bid, "folder": p.get("folder") or p.get("slug")})

    ranked = sorted(
        groups.values(),
        key=lambda x: (len(x["clients"]), SEVERITY_RANK.get(x["max_severity"].lower(), 0), x["total_occurrences"]),
        reverse=True,
    )
    for item in ranked:
        item["clients_count"] = len(item["clients"])

    summary = {
        "bundles_pending_local": bundles_seen,
        "unique_proposals": len(ranked),
        "ranked_proposals": ranked,
    }
    (inbox_dir / "inbox_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def fetch_proposals(
    relay_url: str,
    maintainer_key: str,
    bundle_id: Optional[str] = None,
    all_pending: bool = False,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    inbox_dir = (out_dir or workspace_paths.get_maintainer_proposals_inbox_dir()).expanduser().resolve()
    inbox_dir.mkdir(parents=True, exist_ok=True)

    target_ids: List[str] = []
    if bundle_id:
        target_ids = [bundle_id.strip()]
    elif all_pending:
        ls = list_proposals(relay_url, maintainer_key, status="pending", limit=100)
        if not ls.get("ok"):
            return ls
        target_ids = [str(it.get("bundle_id") or "") for it in (ls.get("items") or []) if it.get("bundle_id")]
    else:
        return {"ok": False, "error": "missing_target", "detail": "Specifica --bundle-id <id> oppure --all-pending."}

    fetched: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for bid in target_ids:
        res = _api_request(relay_url, maintainer_key, "GET", f"/api/proposals/{urllib.parse.quote(bid, safe='')}")
        if not res.get("ok"):
            errors.append({"bundle_id": bid, "error": res.get("error"), "detail": res.get("detail")})
            continue
        bundle_obj = res.get("bundle") if isinstance(res.get("bundle"), dict) else {}
        manifest = bundle_obj.get("manifest") if isinstance(bundle_obj.get("manifest"), dict) else {}
        manifest["received_at"] = res.get("received_at")
        manifest["maintainer_status"] = res.get("status", "pending")
        files_map = bundle_obj.get("files") if isinstance(bundle_obj.get("files"), dict) else {}
        bdir = inbox_dir / bid
        written = _safe_write_bundle_files(bdir, manifest, files_map)
        fetched.append({"bundle_id": bid, "dir": str(bdir), "files_written": len(written)})

    summary = build_aggregated_summary(inbox_dir)
    return {
        "ok": len(errors) == 0,
        "inbox_dir": str(inbox_dir),
        "fetched_count": len(fetched),
        "fetched": fetched,
        "errors": errors,
        "summary": summary,
    }


def ack_proposal(
    relay_url: str,
    maintainer_key: str,
    bundle_id: str,
    status: str = "processed",
    notes: str = "",
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    res = _api_request(
        relay_url,
        maintainer_key,
        "POST",
        f"/api/proposals/{urllib.parse.quote(bundle_id, safe='')}/ack",
        body={"status": status, "notes": notes},
    )
    if res.get("ok"):
        inbox_dir = (out_dir or workspace_paths.get_maintainer_proposals_inbox_dir()).expanduser().resolve()
        mf = inbox_dir / bundle_id / "manifest.json"
        if mf.is_file():
            try:
                m = json.loads(mf.read_text(encoding="utf-8"))
                m["maintainer_status"] = status
                m["maintainer_notes"] = notes
                mf.write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                build_aggregated_summary(inbox_dir)
            except Exception:
                pass
    return res


def delete_proposal(
    relay_url: str,
    maintainer_key: str,
    bundle_id: str,
    remove_local: bool = False,
    out_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    res = _api_request(
        relay_url,
        maintainer_key,
        "DELETE",
        f"/api/proposals/{urllib.parse.quote(bundle_id, safe='')}",
    )
    if res.get("ok") and remove_local:
        inbox_dir = (out_dir or workspace_paths.get_maintainer_proposals_inbox_dir()).expanduser().resolve()
        bdir = inbox_dir / bundle_id
        if bdir.is_dir():
            shutil.rmtree(bdir, ignore_errors=True)
        if inbox_dir.is_dir():
            build_aggregated_summary(inbox_dir)
    return res


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="engine_proposals_inbox", description="Inbox Manutentore per proposte ottimizzazione Engine (SYS-004 v2)")
    p.add_argument("--relay-url", default=None)
    p.add_argument("--maintainer-key", default=None)
    sub = p.add_subparsers(dest="command", required=True)

    p_tc = sub.add_parser("test-connection", help="Verifica /health e autenticazione X-Maintainer-Key.")
    p_tc.add_argument("--json", action="store_true")

    p_ls = sub.add_parser("list", help="Elenca i bundle sul Drop-Box Cloudflare.")
    p_ls.add_argument("--status", choices=["pending", "processed", "archived", "all"], default="pending")
    p_ls.add_argument("--limit", type=int, default=50)
    p_ls.add_argument("--json", action="store_true")

    p_ft = sub.add_parser("fetch", help="Scarica i bundle in Manutentore/engine_proposals_inbox/ e genera riepilogo aggregato.")
    p_ft.add_argument("--bundle-id", default=None)
    p_ft.add_argument("--all-pending", action="store_true")
    p_ft.add_argument("--out-dir", default=None)
    p_ft.add_argument("--json", action="store_true")

    p_ak = sub.add_parser("ack", help="Aggiorna lo stato di un bundle sul Worker (processed|archived).")
    p_ak.add_argument("bundle_id")
    p_ak.add_argument("--status", choices=["processed", "archived", "pending"], default="processed")
    p_ak.add_argument("--notes", default="")
    p_ak.add_argument("--out-dir", default=None)
    p_ak.add_argument("--json", action="store_true")

    p_dl = sub.add_parser("delete", help="Elimina definitivamente un bundle dal Worker.")
    p_dl.add_argument("bundle_id")
    p_dl.add_argument("--local", action="store_true", help="Elimina anche la cartella locale scaricata.")
    p_dl.add_argument("--out-dir", default=None)
    p_dl.add_argument("--json", action="store_true")

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    relay_url, maintainer_key = load_maintainer_config(args.relay_url, args.maintainer_key)

    if args.command == "test-connection":
        res = test_connection(relay_url, maintainer_key)
    elif args.command == "list":
        res = list_proposals(relay_url, maintainer_key, status=args.status, limit=args.limit)
    elif args.command == "fetch":
        out_p = Path(args.out_dir) if args.out_dir else None
        res = fetch_proposals(relay_url, maintainer_key, bundle_id=args.bundle_id, all_pending=bool(args.all_pending), out_dir=out_p)
    elif args.command == "ack":
        out_p = Path(args.out_dir) if args.out_dir else None
        res = ack_proposal(relay_url, maintainer_key, args.bundle_id, status=args.status, notes=args.notes, out_dir=out_p)
    elif args.command == "delete":
        out_p = Path(args.out_dir) if args.out_dir else None
        res = delete_proposal(relay_url, maintainer_key, args.bundle_id, remove_local=bool(args.local), out_dir=out_p)
    else:
        return 1

    print(json.dumps(res, ensure_ascii=False, indent=2) if getattr(args, "json", False) else json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
