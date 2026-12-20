#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/nextcloud_tool.py
-----------------------
CLI unificata per Nextcloud (Files & Cartelle via WebDAV + OCS Share API).
Credenziali cifrate nel Vault (`secrets.enc` via `credentials_manager.py`) e
configurazione non sensibile in `<USER_ROOT>/config/nextcloud.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional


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
from tools.nextcloud import (  # noqa: E402
    NextcloudClient,
    NextcloudConfigError,
    normalize_remote_path,
)


DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "base_url": "",
    "username": "",
    "base_path": "/",
    "verify_ssl": True,
    "timeout_sec": 20,
    "default_download_dir": "",
}

NEXTCLOUD_SECRET_KEYS = (
    "NEXTCLOUD_APP_PASSWORD",
    "NEXTCLOUD_URL",
    "NEXTCLOUD_USERNAME",
)

_SHARE_PERMISSION_MAP = {
    "read": 1,
    "upload": 4,
    "edit": 15,
}

_PREVIEWABLE_EXTENSIONS = {
    ".docx",
    ".xlsx",
    ".csv",
    ".pdf",
    ".xml",
    ".p7m",
    ".sqlite",
    ".db",
    ".eml",
    ".ics",
    ".vcf",
    ".html",
    ".htm",
}


def _resolve_user_root(user_root: Optional[str | Path] = None) -> Path:
    if user_root:
        return Path(user_root).expanduser().resolve()
    return workspace_paths.get_user_root()


def load_nextcloud_config(user_root: Optional[str | Path] = None) -> Dict[str, Any]:
    cfg_path = workspace_paths.get_nextcloud_config_path(user_root=_resolve_user_root(user_root))
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    return cfg


def save_nextcloud_config(cfg: Dict[str, Any], user_root: Optional[str | Path] = None) -> Path:
    uroot = _resolve_user_root(user_root)
    cfg_path = workspace_paths.get_nextcloud_config_path(user_root=uroot)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    # Impedisce che chiavi sensibili finiscano mai in JSON in chiaro
    clean = {
        k: v
        for k, v in cfg.items()
        if k.upper() not in NEXTCLOUD_SECRET_KEYS
        and "password" not in k.lower()
        and "token" not in k.lower()
        and "secret" not in k.lower()
    }
    tmp = cfg_path.with_name(f"{cfg_path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_path)
    return cfg_path


def _load_nextcloud_secrets() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key in NEXTCLOUD_SECRET_KEYS:
        val = credentials_manager.get_secret(key)
        if val:
            out[key] = val
    return out


def _save_nextcloud_secrets(updates: Dict[str, str], user_root: Path) -> Dict[str, Any]:
    """Salva i segreti Nextcloud nel Vault cifrato (`secrets.enc`) e/o nella cache locale ufficiale."""
    clean_updates = {
        k: str(v)
        for k, v in updates.items()
        if k in NEXTCLOUD_SECRET_KEYS and v is not None and str(v) != ""
    }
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

    cache = credentials_manager.load_secrets_cache()
    cache.setdefault("env", {}).update(clean_updates)
    written = credentials_manager.save_secrets_cache(cache)
    return {
        "saved": True,
        "storage": "cache_only",
        "cache_paths": [str(p) for p in written],
        "note": (
            "Passphrase vault non configurata: segreti salvati nella cache locale OS. "
            "Configura secrets.key per cifrarli anche in config/secrets.enc."
        ),
    }


def _build_client(user_root: Optional[str | Path] = None) -> NextcloudClient:
    uroot = _resolve_user_root(user_root)
    cfg = load_nextcloud_config(uroot)
    sec = _load_nextcloud_secrets()
    base_url = str(cfg.get("base_url") or sec.get("NEXTCLOUD_URL") or "").strip()
    username = str(cfg.get("username") or sec.get("NEXTCLOUD_USERNAME") or "").strip()
    app_password = str(sec.get("NEXTCLOUD_APP_PASSWORD") or "")

    if not base_url:
        raise NextcloudConfigError("URL Nextcloud non configurato. Esegui prima `nextcloud_tool.py setup`.")
    if not username:
        raise NextcloudConfigError("Username Nextcloud non configurato. Esegui prima `nextcloud_tool.py setup`.")
    if not app_password:
        raise NextcloudConfigError(
            "App Password Nextcloud mancante nel Vault. Esegui `nextcloud_tool.py setup --app-password ...`."
        )

    return NextcloudClient(
        base_url=base_url,
        username=username,
        app_password=app_password,
        base_path=str(cfg.get("base_path") or "/"),
        verify_ssl=bool(cfg.get("verify_ssl", True)),
        timeout=int(cfg.get("timeout_sec") or 20),
    )


def _format_size(num: int) -> str:
    val = float(max(0, num or 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} TB"


def _sidecar_link(file_path: Path) -> Optional[str]:
    suffix = file_path.suffix.lower()
    if suffix not in _PREVIEWABLE_EXTENSIONS:
        return None
    norm = str(file_path.resolve()).replace("\\", "/")
    encoded = urllib.parse.quote(norm, safe="/:")
    return f"👉 **[Visualizza {file_path.name}](sidecar://backoffice-suite/docx_preview/?file={encoded})**"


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


def _emit(data: Any, markdown_text: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        print(markdown_text)
    return 0


# ---------------------------------------------------------------------------
# Sottocomandi CLI
# ---------------------------------------------------------------------------

def cmd_setup(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_nextcloud_config(uroot)

    if args.url:
        cfg["base_url"] = args.url.strip().rstrip("/")
    if args.username:
        cfg["username"] = args.username.strip()
    if args.base_path:
        cfg["base_path"] = normalize_remote_path(args.base_path, base_path="/")
    if args.verify_ssl is not None:
        cfg["verify_ssl"] = bool(args.verify_ssl)
    if args.timeout is not None:
        cfg["timeout_sec"] = max(1, int(args.timeout))
    if args.enable:
        cfg["enabled"] = True
    elif args.disable:
        cfg["enabled"] = False
    elif args.url or args.username:
        cfg["enabled"] = True

    app_password = args.app_password
    if args.app_password_stdin:
        app_password = sys.stdin.read().strip()

    cfg_path = save_nextcloud_config(cfg, uroot)

    sec_updates: Dict[str, str] = {}
    if args.url:
        sec_updates["NEXTCLOUD_URL"] = cfg["base_url"]
    if args.username:
        sec_updates["NEXTCLOUD_USERNAME"] = cfg["username"]
    if app_password:
        sec_updates["NEXTCLOUD_APP_PASSWORD"] = app_password

    sec_res = _save_nextcloud_secrets(sec_updates, uroot)

    verify_result: Optional[Dict[str, Any]] = None
    if args.verify:
        client = _build_client(uroot)
        verify_result = client.test_connection()

    out = {
        "ok": True,
        "config_path": str(cfg_path),
        "config": cfg,
        "secrets_storage": sec_res,
        "verify": verify_result,
    }
    md = (
        f"Configurazione Nextcloud aggiornata (`enabled={cfg['enabled']}`, `base_url={cfg['base_url'] or '-'}`, "
        f"`base_path={cfg['base_path']}`).\n"
        f"- File configurazione: `{cfg_path}`\n"
        f"- Credenziali salvate: `{sec_res.get('storage')}`"
    )
    if verify_result:
        md += f"\n- Connessione verificata: utente `{verify_result.get('user_id')}` (versione `{verify_result.get('version') or 'n/d'}`)"
    return _emit(out, md, args.json)


def cmd_status(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    cfg = load_nextcloud_config(uroot)
    sec = _load_nextcloud_secrets()
    check_res: Optional[Dict[str, Any]] = None
    check_error: Optional[str] = None

    if args.check:
        try:
            client = _build_client(uroot)
            check_res = client.test_connection()
        except Exception as exc:
            check_error = str(exc)

    out: Dict[str, Any] = {
        "ok": check_error is None,
        "enabled": bool(cfg.get("enabled")),
        "base_url": cfg.get("base_url") or "",
        "username": cfg.get("username") or "",
        "base_path": cfg.get("base_path") or "/",
        "verify_ssl": bool(cfg.get("verify_ssl", True)),
        "timeout_sec": int(cfg.get("timeout_sec") or 20),
        "credentials": {
            "url_set": bool(cfg.get("base_url") or sec.get("NEXTCLOUD_URL")),
            "username_set": bool(cfg.get("username") or sec.get("NEXTCLOUD_USERNAME")),
            "app_password_set": bool(sec.get("NEXTCLOUD_APP_PASSWORD")),
        },
        "connection_check": check_res,
    }
    if check_error:
        out["error"] = check_error

    creds = out["credentials"]
    md_lines = [
        "### Stato Nextcloud",
        f"- **Attivo**: {'Sì' if out['enabled'] else 'No'} | **URL**: `{out['base_url'] or 'non configurato'}` | **Percorso base**: `{out['base_path']}`",
        f"- **Credenziali**: url={'✓' if creds['url_set'] else '✗'}, "
        f"utente={'✓' if creds['username_set'] else '✗'}, "
        f"app_password={'✓' if creds['app_password_set'] else '✗'}",
    ]
    if check_res:
        quota = check_res.get("quota") or {}
        used_txt = _format_size(int(quota["used"])) if isinstance(quota.get("used"), (int, float)) else "-"
        free_txt = _format_size(int(quota["free"])) if isinstance(quota.get("free"), (int, float)) and quota["free"] >= 0 else "illimitato"
        md_lines.append(
            f"- **Connessione live**: OK — `{check_res.get('display_name') or check_res.get('user_id')}` "
            f"(usati {used_txt}, liberi {free_txt})"
        )
    elif check_error:
        md_lines.append(f"- **Connessione live**: ERRORE — {check_error}")

    _emit(out, "\n".join(md_lines), args.json)
    return 0 if check_error is None else 1


def cmd_ls(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    items = client.list_dir(args.path, depth=args.depth, limit=args.limit)
    norm_path = normalize_remote_path(args.path, base_path=client.base_path)
    table = _format_table(
        ["Tipo", "Nome", "Percorso", "Dimensione", "Ultima modifica"],
        [
            [
                "DIR" if it["is_dir"] else "FILE",
                it["name"],
                it["path"],
                "-" if it["is_dir"] else _format_size(it["size"]),
                it["last_modified"],
            ]
            for it in items
        ],
    )
    return _emit(
        {"ok": True, "path": norm_path, "count": len(items), "items": items},
        f"### Contenuto `{norm_path}` ({len(items)})\n{table}",
        args.json,
    )


def cmd_stat(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    info = client.stat(args.path)
    md = (
        f"### Dettagli `{info['path']}`\n"
        f"- **Tipo**: {'Cartella' if info['is_dir'] else 'File'} | **Nome**: `{info['name']}`\n"
        f"- **Dimensione**: {'-' if info['is_dir'] else _format_size(info['size'])} | **MIME**: `{info['content_type'] or '-'}`\n"
        f"- **Ultima modifica**: {info['last_modified'] or '-'} | **ETag**: `{info['etag'] or '-'}`"
    )
    return _emit({"ok": True, "item": info}, md, args.json)


def cmd_search(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    items = client.search(args.query, remote_path=args.path, limit=args.limit)
    table = _format_table(
        ["Tipo", "Nome", "Percorso", "Dimensione", "Ultima modifica"],
        [
            [
                "DIR" if it["is_dir"] else "FILE",
                it["name"],
                it["path"],
                "-" if it["is_dir"] else _format_size(it["size"]),
                it["last_modified"],
            ]
            for it in items
        ],
    )
    return _emit(
        {"ok": True, "query": args.query, "count": len(items), "items": items},
        f"### Risultati ricerca `{args.query}` ({len(items)})\n{table}",
        args.json,
    )


def cmd_download(args: argparse.Namespace) -> int:
    uroot = _resolve_user_root(args.user_root)
    client = _build_client(uroot)
    cfg = load_nextcloud_config(uroot)

    if args.out:
        dest = Path(args.out).expanduser()
        if dest.is_dir():
            dest = dest / posixpath.basename(args.remote_path.replace("\\", "/").rstrip("/"))
    else:
        default_dir = cfg.get("default_download_dir") or ""
        dl_dir = Path(default_dir).expanduser() if default_dir else workspace_paths.get_nextcloud_downloads_dir(user_root=uroot)
        name = posixpath.basename(args.remote_path.replace("\\", "/").rstrip("/")) or "download.bin"
        dest = dl_dir / name

    saved_path = client.download(args.remote_path, dest)
    size = saved_path.stat().st_size
    link = _sidecar_link(saved_path) if args.open_link else None
    out: Dict[str, Any] = {
        "ok": True,
        "remote_path": normalize_remote_path(args.remote_path, base_path=client.base_path),
        "local_path": str(saved_path),
        "size": size,
    }
    if link:
        out["link"] = link
    md = f"Scaricato `{out['remote_path']}` → `{saved_path}` ({_format_size(size)})."
    if link:
        md = f"{link}\n\n{md}"
    return _emit(out, md, args.json)


def cmd_upload(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    res = client.upload(args.local_path, args.remote_path, overwrite=bool(args.overwrite))
    md = f"Caricato `{res['local_path']}` → `{res['remote_path']}` ({_format_size(res['size'])})."
    return _emit(res, md, args.json)


def cmd_mkdir(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    res = client.mkdir(args.remote_path, parents=bool(args.parents))
    state = "creata" if res.get("created") else "già presente"
    return _emit(res, f"Cartella `{res['remote_path']}` {state}.", args.json)


def cmd_move(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    res = client.move(args.src_path, args.dst_path, overwrite=bool(args.overwrite))
    return _emit(res, f"Spostato `{res['src_path']}` → `{res['dst_path']}`.", args.json)


def cmd_copy(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    res = client.copy(args.src_path, args.dst_path, overwrite=bool(args.overwrite))
    return _emit(res, f"Copiato `{res['src_path']}` → `{res['dst_path']}`.", args.json)


def cmd_delete(args: argparse.Namespace) -> int:
    if not args.confirm:
        err = {
            "ok": False,
            "error": "Operazione distruttiva bloccata: aggiungi --confirm dopo conferma esplicita dell'utente.",
        }
        _emit(err, err["error"], args.json)
        return 2
    client = _build_client(args.user_root)
    res = client.delete(args.remote_path)
    return _emit(res, f"Eliminato `{res['remote_path']}` (spostato nel cestino Nextcloud se attivo).", args.json)


def cmd_share_list(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    shares = client.list_shares(remote_path=args.path, subfiles=bool(args.subfiles))
    table = _format_table(
        ["ID", "Percorso", "Tipo", "Permessi", "Scadenza", "URL"],
        [
            [
                s.get("id"),
                s.get("path"),
                s.get("share_type"),
                s.get("permissions"),
                s.get("expiration") or "-",
                s.get("url") or "-",
            ]
            for s in shares
        ],
    )
    return _emit(
        {"ok": True, "count": len(shares), "items": shares},
        f"### Condivisioni attive ({len(shares)})\n{table}",
        args.json,
    )


def cmd_share_create(args: argparse.Namespace) -> int:
    client = _build_client(args.user_root)
    perms = _SHARE_PERMISSION_MAP[args.permissions]
    res = client.create_public_link(
        args.remote_path,
        permissions=perms,
        password=args.password,
        expire_date=args.expire,
        label=args.label,
    )
    md = (
        f"Link di condivisione creato per `{res['path']}` (`id={res['id']}`, permessi=`{args.permissions}`):\n"
        f"- URL: {res['url']}"
    )
    if res.get("expiration"):
        md += f"\n- Scadenza: {res['expiration']}"
    return _emit(res, md, args.json)


def cmd_share_delete(args: argparse.Namespace) -> int:
    if not args.confirm:
        err = {
            "ok": False,
            "error": "Rimozione condivisione bloccata: aggiungi --confirm dopo conferma esplicita dell'utente.",
        }
        _emit(err, err["error"], args.json)
        return 2
    client = _build_client(args.user_root)
    res = client.delete_share(args.share_id)
    return _emit(res, f"Condivisione `{res['id']}` rimossa.", args.json)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Nextcloud Files & Cartelle CLI (WebDAV + OCS)")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="Output JSON compatto")
        p.add_argument("--user-root", default=None, help="Override <USER_ROOT> (per test isolati)")

    p_setup = sub.add_parser("setup", help="Configura istanza Nextcloud e salva App Password nel Vault")
    add_common(p_setup)
    p_setup.add_argument("--url", help="URL base Nextcloud (es. https://cloud.esempio.it)")
    p_setup.add_argument("--username", help="Username Nextcloud")
    p_setup.add_argument("--app-password", help="App Password generata da Sicurezza Nextcloud")
    p_setup.add_argument("--app-password-stdin", action="store_true", help="Legge la App Password da stdin")
    p_setup.add_argument("--base-path", help="Prefisso cartella remota di lavoro (default /)")
    p_setup.add_argument("--verify-ssl", dest="verify_ssl", action="store_true", default=None)
    p_setup.add_argument("--no-verify-ssl", dest="verify_ssl", action="store_false")
    p_setup.add_argument("--timeout", type=int, default=None)
    p_setup.add_argument("--enable", action="store_true")
    p_setup.add_argument("--disable", action="store_true")
    p_setup.add_argument("--verify", action="store_true", help="Esegue test connessione live dopo il salvataggio")
    p_setup.set_defaults(func=cmd_setup)

    p_st = sub.add_parser("status", help="Mostra stato configurazione, credenziali e (opz.) check live")
    add_common(p_st)
    p_st.add_argument("--check", action="store_true", help="Verifica live utente, quota e WebDAV")
    p_st.set_defaults(func=cmd_status)

    p_ls = sub.add_parser("ls", aliases=["list"], help="Elenca file e cartelle remote")
    add_common(p_ls)
    p_ls.add_argument("path", nargs="?", default="/")
    p_ls.add_argument("--depth", type=int, default=1)
    p_ls.add_argument("--limit", type=int, default=100)
    p_ls.set_defaults(func=cmd_ls)

    p_stat = sub.add_parser("stat", help="Metadati di un file o cartella remota")
    add_common(p_stat)
    p_stat.add_argument("path")
    p_stat.set_defaults(func=cmd_stat)

    p_sr = sub.add_parser("search", help="Ricerca file/cartelle per nome")
    add_common(p_sr)
    p_sr.add_argument("--query", required=True)
    p_sr.add_argument("--path", default="/")
    p_sr.add_argument("--limit", type=int, default=30)
    p_sr.set_defaults(func=cmd_search)

    p_dl = sub.add_parser("download", help="Scarica un file remoto in locale")
    add_common(p_dl)
    p_dl.add_argument("remote_path")
    p_dl.add_argument("--out", default=None)
    p_dl.add_argument("--open-link", action="store_true", help="Include link anteprima sidecar:// se supportato")
    p_dl.set_defaults(func=cmd_download)

    p_ul = sub.add_parser("upload", help="Carica un file locale su Nextcloud")
    add_common(p_ul)
    p_ul.add_argument("local_path")
    p_ul.add_argument("remote_path")
    p_ul.add_argument("--overwrite", action="store_true")
    p_ul.set_defaults(func=cmd_upload)

    p_mk = sub.add_parser("mkdir", help="Crea una cartella remota")
    add_common(p_mk)
    p_mk.add_argument("remote_path")
    p_mk.add_argument("--parents", action="store_true")
    p_mk.set_defaults(func=cmd_mkdir)

    p_mv = sub.add_parser("move", help="Sposta o rinomina un file/cartella remota")
    add_common(p_mv)
    p_mv.add_argument("src_path")
    p_mv.add_argument("dst_path")
    p_mv.add_argument("--overwrite", action="store_true")
    p_mv.set_defaults(func=cmd_move)

    p_cp = sub.add_parser("copy", help="Copia un file/cartella remota")
    add_common(p_cp)
    p_cp.add_argument("src_path")
    p_cp.add_argument("dst_path")
    p_cp.add_argument("--overwrite", action="store_true")
    p_cp.set_defaults(func=cmd_copy)

    p_del = sub.add_parser("delete", help="Elimina un file/cartella remota (richiede --confirm)")
    add_common(p_del)
    p_del.add_argument("remote_path")
    p_del.add_argument("--confirm", action="store_true")
    p_del.set_defaults(func=cmd_delete)

    p_sh_ls = sub.add_parser("share-list", help="Elenca condivisioni OCS attive")
    add_common(p_sh_ls)
    p_sh_ls.add_argument("--path", default=None)
    p_sh_ls.add_argument("--subfiles", action="store_true")
    p_sh_ls.set_defaults(func=cmd_share_list)

    p_sh_cr = sub.add_parser("share-create", help="Crea un link di condivisione pubblico")
    add_common(p_sh_cr)
    p_sh_cr.add_argument("remote_path")
    p_sh_cr.add_argument("--permissions", choices=("read", "upload", "edit"), default="read")
    p_sh_cr.add_argument("--password", default=None)
    p_sh_cr.add_argument("--expire", default=None, help="Scadenza YYYY-MM-DD")
    p_sh_cr.add_argument("--label", default=None)
    p_sh_cr.set_defaults(func=cmd_share_create)

    p_sh_del = sub.add_parser("share-delete", help="Rimuove una condivisione OCS (richiede --confirm)")
    add_common(p_sh_del)
    p_sh_del.add_argument("share_id")
    p_sh_del.add_argument("--confirm", action="store_true")
    p_sh_del.set_defaults(func=cmd_share_delete)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        err = {"ok": False, "error": str(exc)}
        _emit(err, f"Errore Nextcloud: {exc}", getattr(args, "json", False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
