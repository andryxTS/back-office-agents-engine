#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
infra/cloudflare_mail_bridge/provision_worker.py
------------------------------------------------
Provisioner 1-comando Zero-Friction (100% Python stdlib) per il Cloudflare Worker
Mail Bridge:

1. Normalizza `--slug` (o `--name`) e valida `--allowed-hosts` (anti-SSRF/anti-injection).
2. Verifica autenticazione Cloudflare (`CLOUDFLARE_API_TOKEN` volatile in RAM oppure
   sessione `npx wrangler whoami`; exit code 2 con istruzioni actionable se non attivo).
3. Genera un file TOML temporaneo dedicato passato con `-c` (mai `wrangler.toml`) e lo
   elimina automaticamente in `finally:` salvo `--keep-toml`.
4. Genera `BRIDGE_SECRET` in memoria (`secrets.token_urlsafe(36)`), mai stampato a video.
5. Esegue `npx wrangler deploy -c <tmp>` e parsifica l'URL live `*.workers.dev`.
6. Imposta `BRIDGE_SECRET` via stdin (`npx wrangler secret put BRIDGE_SECRET -c <tmp>`).
7. Salva `MAIL_BRIDGE_URL` e `MAIL_BRIDGE_TOKEN` nel Credentials Vault **in memoria**
   importando `tools.credentials_manager` (`portable=True` + `--sync-cache`, opzionale
   `--sync-up` su Google Drive), evitando di esporre segreti in argv/Task Manager.
8. Con `--logout-after` disconnette automaticamente `wrangler` a fine deploy se si è usata
   sessione OAuth su PC cliente.
"""

from __future__ import annotations

import argparse
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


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


BRIDGE_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = BRIDGE_DIR.parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import credentials_manager


DEFAULT_COMPATIBILITY_DATE = "2025-05-01"
DEFAULT_WAIT_TLS_SEC = 90
DEFAULT_TLS_POLL_INTERVAL_SEC = 3.0
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_WORKER_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$")
_FORBIDDEN_HOST_SUFFIXES = (".localhost", ".local", ".internal")


def parse_bool_flag(raw: str) -> bool:
    val = str(raw).strip().lower()
    if val in ("1", "true", "yes", "y", "on"):
        return True
    if val in ("0", "false", "no", "n", "off"):
        return False
    raise ValueError(f"Valore booleano non valido: '{raw}' (usa 'true' o 'false').")


def normalize_slug(raw_slug: str) -> str:
    """Normalizza lo slug cliente in `[a-z0-9-]` pulito."""
    if not isinstance(raw_slug, str):
        raise ValueError("Lo slug cliente deve essere una stringa.")
    cleaned = re.sub(r"[^a-z0-9-]+", "-", raw_slug.strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("Slug cliente vuoto o non valido (usa caratteri alfanumerici a-z, 0-9, '-').")
    return cleaned


def resolve_worker_name(slug: Optional[str] = None, explicit_name: Optional[str] = None) -> str:
    """Risolve e valida il nome del Worker Cloudflare (`<= 63` caratteri `[a-z0-9-]`)."""
    if explicit_name and explicit_name.strip():
        candidate = re.sub(r"[^a-z0-9-]+", "-", explicit_name.strip().lower())
        candidate = re.sub(r"-{2,}", "-", candidate).strip("-")
        if not candidate or not _WORKER_NAME_RE.match(candidate):
            raise ValueError(
                f"Nome Worker non valido: '{explicit_name}' (ammessi solo [a-z0-9-], 3-63 char)."
            )
        return candidate

    if not slug or not slug.strip():
        raise ValueError("Specifica --slug <cliente> oppure --name <worker-name>.")

    norm_slug = normalize_slug(slug)
    worker_name = f"mail-bridge-{norm_slug}"
    if len(worker_name) > 63 or not _WORKER_NAME_RE.match(worker_name):
        raise ValueError(
            f"Nome Worker risultante non valido o troppo lungo (>63 char): '{worker_name}'."
        )
    return worker_name


def _is_ip_literal(host: str) -> bool:
    candidate = host.strip()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    try:
        ipaddress.ip_address(candidate)
        return True
    except ValueError:
        pass
    # Blocca anche pattern numerici tipo IPv4 con wildcard (es. 192.168.* o 10.0.0.1)
    if ":" in candidate:
        return True
    parts = candidate.split(".")
    if parts and all(p == "*" or p.isdigit() for p in parts):
        return True
    return False


def validate_allowed_hosts(raw_hosts: Optional[str]) -> str:
    """
    Valida la allowlist CSV di host IMAP/SMTP consentiti (`ALLOWED_HOSTS`).
    Blocca CR/LF, tab, spazi interni, quote/backslash (TOML injection),
    IP letterali, localhost e suffissi privati (`.local`, `.internal`, `.localhost`).
    """
    if raw_hosts is None:
        return ""
    if not isinstance(raw_hosts, str):
        raise ValueError("--allowed-hosts deve essere una stringa CSV.")

    if any(ch in raw_hosts for ch in ("\r", "\n", "\t", '"', "'", "\\")):
        raise ValueError("--allowed-hosts contiene caratteri di controllo o virgolette non ammessi.")

    stripped = raw_hosts.strip()
    if not stripped:
        return ""

    cleaned_hosts: List[str] = []
    seen: set[str] = set()
    for raw_item in stripped.split(","):
        item = raw_item.strip().lower()
        if not item:
            raise ValueError("--allowed-hosts contiene una voce vuota (controlla le virgole).")
        if any(ch.isspace() for ch in item):
            raise ValueError(f"Host non valido (contiene spazi): '{raw_item}'.")

        is_wildcard = item.startswith("*.")
        domain_part = item[2:] if is_wildcard else item

        if "*" in domain_part:
            raise ValueError(f"Wildcard non valido in '{item}' (ammesso solo prefisso '*.dominio.tld').")
        if _is_ip_literal(domain_part):
            raise ValueError(f"IP letterale non consentito in --allowed-hosts: '{item}'.")
        if domain_part == "localhost" or any(domain_part.endswith(sfx) for sfx in _FORBIDDEN_HOST_SUFFIXES):
            raise ValueError(f"Host locale/interno non consentito in --allowed-hosts: '{item}'.")

        labels = domain_part.split(".")
        if len(labels) < 2:
            raise ValueError(f"Host non valido (richiesto FQDN con dominio e TLD): '{item}'.")
        if labels[-1].isdigit():
            raise ValueError(f"Host non valido (TLD numerico / IP-like): '{item}'.")
        for label in labels:
            if not _DNS_LABEL_RE.match(label):
                raise ValueError(f"Etichetta DNS non valida '{label}' in '{item}'.")

        if item not in seen:
            seen.add(item)
            cleaned_hosts.append(item)

    return ",".join(cleaned_hosts)


def validate_account_id(raw_account_id: Optional[str]) -> Optional[str]:
    """Valida il Cloudflare Account ID rifiutando spazi e caratteri CR/LF."""
    if raw_account_id is None or raw_account_id == "":
        return None
    if not isinstance(raw_account_id, str):
        raise ValueError("--account-id deve essere una stringa.")
    if any(ch in raw_account_id for ch in ("\r", "\n", "\t")) or any(
        ch.isspace() for ch in raw_account_id
    ):
        raise ValueError(
            "--account-id non valido: non sono ammessi spazi o caratteri CR/LF."
        )
    return raw_account_id


_KV_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,128}$")


def validate_kv_namespace_id(raw_kv_id: Optional[str]) -> Optional[str]:
    """Valida l'ID del KV Namespace Cloudflare rifiutando injection TOML/spazi."""
    if raw_kv_id is None or raw_kv_id == "":
        return None
    if not isinstance(raw_kv_id, str):
        raise ValueError("--kv-namespace-id deve essere una stringa.")
    if any(ch in raw_kv_id for ch in ("\r", "\n", "\t", '"', "'", "\\")) or any(
        ch.isspace() for ch in raw_kv_id
    ):
        raise ValueError(
            "--kv-namespace-id non valido: caratteri non ammessi o spazi."
        )
    cleaned = raw_kv_id.strip()
    if not _KV_ID_RE.match(cleaned):
        raise ValueError(
            "--kv-namespace-id non valido: ammessi solo [a-zA-Z0-9_-] (8-128 caratteri)."
        )
    return cleaned


def render_wrangler_toml(
    worker_name: str,
    allowed_hosts: str,
    allow_smtp_send: bool,
    compatibility_date: str = DEFAULT_COMPATIBILITY_DATE,
    kv_namespace_id: Optional[str] = None,
    use_durable_object: bool = True,
) -> str:
    """Genera il contenuto TOML per il Worker senza mai includere segreti."""
    smtp_str = "true" if allow_smtp_send else "false"
    validated_kv = validate_kv_namespace_id(kv_namespace_id)
    lines = [
        f'name = "{worker_name}"',
        'main = "worker.js"',
        f'compatibility_date = "{compatibility_date}"',
        "",
        "[vars]",
        f'ALLOWED_HOSTS = "{allowed_hosts}"',
        f'ALLOW_SMTP_SEND = "{smtp_str}"',
        "",
        "[placement]",
        'region = "gcp:europe-west8"',
        "",
    ]
    if use_durable_object:
        lines.extend(
            [
                "[[durable_objects.bindings]]",
                'name = "BRIDGE_STATE_DO"',
                'class_name = "BridgeStateDO"',
                "",
                "[[migrations]]",
                'tag = "v1"',
                'new_sqlite_classes = ["BridgeStateDO"]',
                "",
            ]
        )
    if validated_kv:
        lines.extend(
            [
                "[[kv_namespaces]]",
                'binding = "BRIDGE_STATE_KV"',
                f'id = "{validated_kv}"',
                "",
            ]
        )
    return "\n".join(lines)


def extract_worker_url(output: str, worker_name: str) -> Optional[str]:
    """
    Estrae l'URL live `https://<worker_name>.<subdominio>.workers.dev`
    dall'output di `npx wrangler deploy`.
    """
    if not output or not worker_name:
        return None
    clean_output = _ANSI_RE.sub("", output)
    pattern = re.compile(
        rf"https://{re.escape(worker_name)}\.[a-z0-9-]+\.workers\.dev",
        re.IGNORECASE,
    )
    match = pattern.search(clean_output)
    if not match:
        return None
    return match.group(0).lower().rstrip("/")


def sanitize_text(text: str, secrets_to_redact: Optional[List[str]] = None) -> str:
    """Rimuove eventuali segreti da messaggi di errore o log prima di stamparli."""
    out = text or ""
    for secret_val in (secrets_to_redact or []):
        if secret_val and len(secret_val) >= 4:
            out = out.replace(secret_val, "[REDACTED]")
    return out


def ensure_kv_namespace(
    worker_name: str,
    *,
    bridge_dir: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> str:
    """Crea o riusa un KV Namespace dedicato `BRIDGE_STATE_KV_<SLUG>` su Cloudflare."""
    active_bridge_dir = bridge_dir if bridge_dir is not None else BRIDGE_DIR
    active_runner = runner if runner is not None else subprocess.run
    active_env = env if env is not None else os.environ
    npx_bin = _resolve_npx_executable()

    raw_slug = worker_name[len("mail-bridge-"):] if worker_name.startswith("mail-bridge-") else worker_name
    slug_token = re.sub(r"[^A-Z0-9]+", "_", raw_slug.upper()).strip("_") or "DEFAULT"
    kv_title = f"BRIDGE_STATE_KV_{slug_token}"[:64]

    list_proc = active_runner(
        [npx_bin, "--yes", "wrangler", "kv", "namespace", "list"],
        cwd=str(active_bridge_dir),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
        env=active_env,
    )
    if list_proc.returncode == 0 and list_proc.stdout:
        clean_list = _ANSI_RE.sub("", list_proc.stdout).strip()
        m_arr = re.search(r"\[.*\]", clean_list, re.DOTALL)
        if m_arr:
            try:
                items = json.loads(m_arr.group(0))
                if isinstance(items, list):
                    for it in items:
                        if isinstance(it, dict) and str(it.get("title") or "").strip() == kv_title:
                            found_id = validate_kv_namespace_id(str(it.get("id") or "").strip())
                            if found_id:
                                return found_id
            except Exception:
                pass

    create_proc = active_runner(
        [npx_bin, "--yes", "wrangler", "kv", "namespace", "create", kv_title],
        cwd=str(active_bridge_dir),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
        env=active_env,
    )
    combined = _ANSI_RE.sub("", f"{create_proc.stdout or ''}\n{create_proc.stderr or ''}")
    if create_proc.returncode != 0:
        low_comb = combined.lower()
        if "more than one account available" in low_comb:
            raise RuntimeError(
                "Account Cloudflare multipli rilevati: rilancia passando --account-id <ID> "
                "oppure imposta $env:CLOUDFLARE_ACCOUNT_ID (vedi l'elenco ID con 'npx wrangler whoami'). "
                f"Dettaglio wrangler kv namespace create {kv_title} (exit {create_proc.returncode}): {combined.strip()}"
            )
        if "verify your email" in low_comb or "email address is not verified" in low_comb:
            raise RuntimeError(
                "Email Cloudflare non ancora verificata: apri la casella email del cliente, "
                "clicca sul link di verifica inviato da Cloudflare e riprova. "
                f"Dettaglio wrangler kv namespace create {kv_title} (exit {create_proc.returncode}): {combined.strip()}"
            )
        raise RuntimeError(
            f"wrangler kv namespace create {kv_title} fallito (exit {create_proc.returncode}): {combined.strip()}"
        )
    m_id = re.search(r'"id"\s*:\s*"([a-zA-Z0-9_-]{8,128})"', combined) or re.search(
        r'\bid\s*=\s*"([a-zA-Z0-9_-]{8,128})"', combined
    )
    if not m_id:
        raise RuntimeError(
            f"KV Namespace '{kv_title}' creato ma impossibile estrarre l'ID dall'output di Wrangler: {combined.strip()}"
        )
    return validate_kv_namespace_id(m_id.group(1)) or m_id.group(1)


def _resolve_node_executable() -> str:
    return shutil.which("node.exe") or shutil.which("node") or "node"


def run_wrangler_login_cdp(
    *,
    bridge_dir: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    cdp_port: int = 9223,
    timeout_sec: int = 120,
) -> Dict[str, Any]:
    """
    Esegue `npx --yes wrangler login --browser=false` leggendo lo stdout in streaming,
    intercetta subito l'URL OAuth Cloudflare e lo approva via `tools/cloudflare_bootstrap.cjs`.
    Zero polling, zero file temporanei, zero Start-Sleep.
    """
    active_bridge_dir = bridge_dir if bridge_dir is not None else BRIDGE_DIR
    active_env = dict(env if env is not None else os.environ)
    npx_bin = _resolve_npx_executable()
    node_bin = _resolve_node_executable()
    helper_js = ENGINE_ROOT / "tools" / "cloudflare_bootstrap.cjs"
    if not helper_js.is_file():
        return {"ok": False, "error": f"Helper CDP mancante: {helper_js}"}

    oauth_re = re.compile(r"(https://dash\.cloudflare\.com/oauth2/auth\S+)")
    proc = subprocess.Popen(
        [npx_bin, "--yes", "wrangler", "login", "--browser=false"],
        cwd=str(active_bridge_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=active_env,
    )
    approved_res: Dict[str, Any] = {}
    auth_url: Optional[str] = None
    lines_buf: List[str] = []
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            clean = _ANSI_RE.sub("", raw_line).strip()
            if clean:
                lines_buf.append(clean)
            m = oauth_re.search(clean)
            if m and not auth_url:
                auth_url = m.group(1).strip()
                cdp_proc = subprocess.run(
                    [
                        node_bin,
                        str(helper_js),
                        "approve-oauth",
                        "--url",
                        auth_url,
                        "--port",
                        str(cdp_port),
                        "--json",
                    ],
                    cwd=str(ENGINE_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=min(timeout_sec, 75),
                    check=False,
                    env=active_env,
                )
                try:
                    approved_res = json.loads((cdp_proc.stdout or "").strip() or "{}")
                except Exception:
                    approved_res = {"ok": cdp_proc.returncode == 0}
                if not approved_res.get("ok"):
                    proc.terminate()
                    return {
                        "ok": False,
                        "needs_user_action": approved_res.get("needs_user_action"),
                        "error": approved_res.get("message") or approved_res.get("error") or "Approvazione OAuth Cloudflare fallita.",
                    }
                break
        rc = proc.wait(timeout=timeout_sec)
        return {
            "ok": rc == 0,
            "exit_code": rc,
            "auth_url_found": bool(auth_url),
            "detail": "\n".join(lines_buf[-6:]),
        }
    except subprocess.TimeoutExpired:
        proc.kill()
        return {"ok": False, "error": f"Timeout ({timeout_sec}s) durante wrangler login --browser=false."}
    except Exception as exc:
        try:
            proc.kill()
        except Exception:
            pass
        return {"ok": False, "error": str(exc)}
    finally:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass


def ensure_workers_subdomain_cdp(
    subdomain: str,
    *,
    cdp_port: int = 9223,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Attiva il sottodominio gratuito `<subdomain>.workers.dev` via `tools/cloudflare_bootstrap.cjs`."""
    node_bin = _resolve_node_executable()
    helper_js = ENGINE_ROOT / "tools" / "cloudflare_bootstrap.cjs"
    if not helper_js.is_file():
        return {"ok": False, "error": f"Helper CDP mancante: {helper_js}"}
    active_env = dict(env if env is not None else os.environ)
    proc = subprocess.run(
        [
            node_bin,
            str(helper_js),
            "ensure-subdomain",
            "--subdomain",
            subdomain,
            "--port",
            str(cdp_port),
            "--json",
        ],
        cwd=str(ENGINE_ROOT),
        capture_output=True,
        text=True,
        timeout=75,
        check=False,
        env=active_env,
    )
    try:
        data = json.loads((proc.stdout or "").strip() or "{}")
    except Exception:
        data = {"ok": proc.returncode == 0, "raw": (proc.stdout or proc.stderr or "").strip()[:300]}
    return data


def _resolve_npx_executable() -> str:
    if os.name == "nt":
        return shutil.which("npx.cmd") or shutil.which("npx") or "npx.cmd"
    return shutil.which("npx") or "npx"


def check_cloudflare_auth(
    bridge_dir: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> Dict[str, Any]:
    """
    Verifica l'autenticazione Cloudflare:
    1. Se `CLOUDFLARE_API_TOKEN` è presente in ambiente, usa quella (zero file OAuth su disco).
    2. Altrimenti esegue `npx wrangler whoami`.
    """
    active_bridge_dir = bridge_dir if bridge_dir is not None else BRIDGE_DIR
    active_runner = runner if runner is not None else subprocess.run
    active_env = env if env is not None else os.environ
    api_token = (active_env.get("CLOUDFLARE_API_TOKEN") or "").strip()
    if api_token:
        return {
            "authenticated": True,
            "method": "api_token",
            "detail": "CLOUDFLARE_API_TOKEN rilevato in ambiente (sessione volatile in RAM).",
        }

    npx_bin = _resolve_npx_executable()
    try:
        proc = active_runner(
            [npx_bin, "--yes", "wrangler", "whoami"],
            cwd=str(active_bridge_dir),
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
            env=dict(active_env),
        )
    except FileNotFoundError:
        return {
            "authenticated": False,
            "method": "none",
            "detail": "Eseguibile 'npx' non trovato nel PATH (installa Node.js LTS).",
        }
    except subprocess.TimeoutExpired:
        return {
            "authenticated": False,
            "method": "none",
            "detail": "Timeout durante la verifica 'npx wrangler whoami'.",
        }

    combined = _ANSI_RE.sub("", f"{proc.stdout or ''}\n{proc.stderr or ''}").strip()
    lowered = combined.lower()
    not_auth_markers = (
        "you are not authenticated",
        "not logged in",
        "please run `wrangler login`",
        "please run 'wrangler login'",
    )
    if proc.returncode == 0 and combined and not any(m in lowered for m in not_auth_markers):
        return {
            "authenticated": True,
            "method": "wrangler_oauth",
            "detail": "Sessione OAuth Wrangler attiva.",
        }

    return {
        "authenticated": False,
        "method": "none",
        "detail": (
            "Autenticazione Cloudflare non attiva. Imposta $env:CLOUDFLARE_API_TOKEN "
            "(consigliato su PC cliente: token volatile scoped 'Workers Scripts: Edit', zero tracce) "
            "oppure esegui 'npx wrangler login' (usando --logout-after su PC cliente)."
        ),
    }


def _save_bridge_credentials_to_vault(
    bridge_url: str,
    bridge_secret: str,
    *,
    vault_file: Optional[str] = None,
    key: Optional[str] = None,
    key_file: Optional[str] = None,
    sync_up: bool = False,
    drive_folder: str = credentials_manager.DEFAULT_DRIVE_FOLDER,
) -> Dict[str, Any]:
    """
    Salva `MAIL_BRIDGE_URL` e `MAIL_BRIDGE_TOKEN` nel Vault cifrato **in memoria**
    (mai passati su riga di comando), sempre con cipher `--portable` + `--sync-cache`.
    """
    passphrase = credentials_manager.resolve_passphrase(key=key, key_file=key_file)
    vault_path = Path(vault_file).expanduser() if vault_file else credentials_manager.get_default_vault_path()

    if vault_path.is_file():
        payload = credentials_manager.load_vault(vault_path, passphrase)
    else:
        payload = credentials_manager._empty_payload()

    payload["env"]["MAIL_BRIDGE_URL"] = bridge_url
    payload["env"]["MAIL_BRIDGE_TOKEN"] = bridge_secret
    payload["updated_at"] = credentials_manager._now_iso()

    credentials_manager.save_vault(vault_path, payload, passphrase, portable=True)
    synced_caches = credentials_manager._sync_local_cache_if_needed(
        payload,
        vault_path=vault_path,
        explicit_file=vault_file,
        force=True,
    )

    synced_to_drive = False
    sync_error: Optional[str] = None
    if sync_up:
        buf_out = io.StringIO()
        buf_err = io.StringIO()
        sync_ns = argparse.Namespace(
            key=passphrase,
            key_file=None,
            file=str(vault_path),
            folder=drive_folder,
            portable=True,
        )
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            rc = credentials_manager.cmd_sync_up(sync_ns)
        if rc == 0:
            synced_to_drive = True
        else:
            raw_err = (buf_err.getvalue() or buf_out.getvalue()).strip()
            sync_error = sanitize_text(raw_err, [bridge_secret, passphrase]) or "sync-up Drive fallito."

    return {
        "vault_path": str(vault_path),
        "cache_paths": [str(p) for p in synced_caches],
        "vault_updated": True,
        "synced_to_drive": synced_to_drive,
        "sync_error": sync_error,
    }


def _wait_for_tls_ready(
    bridge_url: str,
    timeout_sec: float = DEFAULT_WAIT_TLS_SEC,
    interval_sec: float = DEFAULT_TLS_POLL_INTERVAL_SEC,
    *,
    per_attempt_timeout_sec: float = 5.0,
    urlopen_fn: Optional[Callable[..., Any]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
    monotonic_fn: Optional[Callable[[], float]] = None,
) -> Dict[str, Any]:
    """
    Attende la propagazione del certificato TLS edge Cloudflare sul nuovo hostname `*.workers.dev`.
    Qualsiasi risposta HTTP (inclusi 401/403/404 tramite HTTPError) conferma che l'handshake TLS
    è riuscito e interrompe immediatamente l'attesa. Non solleva errori fatali su timeout.
    """
    if not bridge_url or float(timeout_sec) <= 0:
        return {
            "tls_ready": False,
            "tls_wait_sec": 0.0,
            "attempts": 0,
            "http_status": None,
            "last_error": None,
        }

    active_urlopen = urlopen_fn if urlopen_fn is not None else urllib.request.urlopen
    active_sleep = sleep_fn if sleep_fn is not None else time.sleep
    active_monotonic = monotonic_fn if monotonic_fn is not None else time.monotonic

    started = active_monotonic()
    deadline = started + float(timeout_sec)
    attempts = 0
    last_error: Optional[str] = None

    while True:
        attempts += 1
        req = urllib.request.Request(
            bridge_url,
            method="GET",
            headers={"User-Agent": "BackOffice-Provisioner/1.0"},
        )
        try:
            with active_urlopen(req, timeout=per_attempt_timeout_sec) as resp:
                status = getattr(resp, "status", 200)
            elapsed = max(0.0, active_monotonic() - started)
            return {
                "tls_ready": True,
                "tls_wait_sec": round(elapsed, 2),
                "attempts": attempts,
                "http_status": int(status) if status is not None else 200,
                "last_error": None,
            }
        except urllib.error.HTTPError as exc:
            status = getattr(exc, "code", None)
            try:
                exc.close()
            except Exception:
                pass
            elapsed = max(0.0, active_monotonic() - started)
            return {
                "tls_ready": True,
                "tls_wait_sec": round(elapsed, 2),
                "attempts": attempts,
                "http_status": int(status) if status is not None else None,
                "last_error": None,
            }
        except (ssl.SSLError, urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            remaining = deadline - active_monotonic()
            if remaining <= 0:
                break
            sleep_step = min(max(0.0, float(interval_sec)), remaining)
            if sleep_step > 0:
                active_sleep(sleep_step)

    elapsed = max(0.0, active_monotonic() - started)
    return {
        "tls_ready": False,
        "tls_wait_sec": round(elapsed, 2),
        "attempts": attempts,
        "http_status": None,
        "last_error": last_error,
    }


def provision_worker(
    *,
    slug: Optional[str] = None,
    name: Optional[str] = None,
    account_id: Optional[str] = None,
    allowed_hosts: str = "",
    allow_smtp_send: bool = True,
    compatibility_date: str = DEFAULT_COMPATIBILITY_DATE,
    kv_namespace_id: Optional[str] = None,
    auto_kv: bool = False,
    use_durable_object: bool = True,
    skip_vault: bool = False,
    secret_out_file: Optional[str] = None,
    sync_up: bool = False,
    logout_after: bool = False,
    keep_toml: bool = False,
    dry_run: bool = False,
    skip_auth_check: bool = False,
    wait_tls_sec: int = DEFAULT_WAIT_TLS_SEC,
    tls_poll_interval_sec: float = DEFAULT_TLS_POLL_INTERVAL_SEC,
    cdp_auth: bool = False,
    cdp_port: int = 9223,
    subdomain: Optional[str] = None,
    vault_file: Optional[str] = None,
    key: Optional[str] = None,
    key_file: Optional[str] = None,
    drive_folder: str = credentials_manager.DEFAULT_DRIVE_FOLDER,
    bridge_dir: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    runner: Optional[Callable[..., subprocess.CompletedProcess]] = None,
) -> Dict[str, Any]:
    """Esegue il provisioning completo (o dry-run) del Cloudflare Mail Bridge."""
    active_bridge_dir = bridge_dir if bridge_dir is not None else BRIDGE_DIR
    active_runner = runner if runner is not None else subprocess.run
    worker_name = resolve_worker_name(slug=slug, explicit_name=name)
    validated_hosts = validate_allowed_hosts(allowed_hosts)
    validated_kv_id = validate_kv_namespace_id(kv_namespace_id)
    toml_kv_preview = validated_kv_id or ("AUTO_KV_PENDING" if (auto_kv and dry_run) else None)
    toml_content = render_wrangler_toml(
        worker_name=worker_name,
        allowed_hosts=validated_hosts,
        allow_smtp_send=allow_smtp_send,
        compatibility_date=compatibility_date,
        kv_namespace_id=toml_kv_preview,
        use_durable_object=use_durable_object,
    )

    active_env = dict(env if env is not None else os.environ)
    raw_account_id = (
        account_id
        if (account_id is not None and account_id != "")
        else active_env.get("CLOUDFLARE_ACCOUNT_ID")
    )
    validated_account_id = validate_account_id(raw_account_id)
    if validated_account_id:
        active_env["CLOUDFLARE_ACCOUNT_ID"] = validated_account_id
    account_id_configured = bool(validated_account_id)

    redaction_list: List[str] = []
    if active_env.get("CLOUDFLARE_API_TOKEN"):
        redaction_list.append(active_env["CLOUDFLARE_API_TOKEN"])
    if key:
        redaction_list.append(key)

    if skip_auth_check:
        auth_info = {
            "authenticated": True,
            "method": "skipped",
            "detail": "Verifica autenticazione saltata (--skip-auth-check).",
        }
    else:
        auth_info = check_cloudflare_auth(
            bridge_dir=active_bridge_dir,
            env=active_env,
            runner=active_runner,
        )
        if not auth_info["authenticated"] and cdp_auth and not dry_run:
            cdp_res = run_wrangler_login_cdp(
                bridge_dir=active_bridge_dir,
                env=active_env,
                cdp_port=cdp_port,
            )
            if cdp_res.get("ok"):
                auth_info = check_cloudflare_auth(
                    bridge_dir=active_bridge_dir,
                    env=active_env,
                    runner=active_runner,
                )
            else:
                return {
                    "ok": False,
                    "exit_code": 2 if cdp_res.get("needs_user_action") else 1,
                    "needs_user_action": cdp_res.get("needs_user_action"),
                    "error": cdp_res.get("error") or auth_info["detail"],
                    "worker_name": worker_name,
                    "bridge_url": None,
                    "allowed_hosts": validated_hosts,
                    "allow_smtp_send": allow_smtp_send,
                    "auth_method": "cdp_failed",
                    "account_id_configured": account_id_configured,
                    "vault_updated": False,
                    "synced_to_drive": False,
                    "logged_out": False,
                    "dry_run": dry_run,
                }
        if not auth_info["authenticated"]:
            return {
                "ok": False,
                "exit_code": 2,
                "error": auth_info["detail"],
                "worker_name": worker_name,
                "bridge_url": None,
                "allowed_hosts": validated_hosts,
                "allow_smtp_send": allow_smtp_send,
                "auth_method": auth_info["method"],
                "account_id_configured": account_id_configured,
                "vault_updated": False,
                "synced_to_drive": False,
                "logged_out": False,
                "dry_run": dry_run,
            }

    if dry_run:
        return {
            "ok": True,
            "exit_code": 0,
            "worker_name": worker_name,
            "bridge_url": None,
            "allowed_hosts": validated_hosts,
            "allow_smtp_send": allow_smtp_send,
            "kv_namespace_id": validated_kv_id,
            "auto_kv": bool(auto_kv),
            "storage_backend": "durable_object" if use_durable_object else ("kv" if (validated_kv_id or auto_kv) else "none"),
            "subdomain": (subdomain or "").strip() or None,
            "cdp_auth": bool(cdp_auth),
            "auth_method": auth_info["method"],
            "account_id_configured": account_id_configured,
            "vault_updated": False,
            "synced_to_drive": False,
            "logged_out": False,
            "tls_ready": False,
            "tls_wait_sec": 0.0,
            "dry_run": True,
            "toml_preview": toml_content,
        }

    if subdomain and subdomain.strip() and (cdp_auth or not skip_auth_check):
        ensure_workers_subdomain_cdp(subdomain.strip(), cdp_port=cdp_port, env=active_env)

    if auto_kv and not validated_kv_id:
        validated_kv_id = ensure_kv_namespace(
            worker_name,
            bridge_dir=active_bridge_dir,
            env=active_env,
            runner=active_runner,
        )
        toml_content = render_wrangler_toml(
            worker_name=worker_name,
            allowed_hosts=validated_hosts,
            allow_smtp_send=allow_smtp_send,
            compatibility_date=compatibility_date,
            kv_namespace_id=validated_kv_id,
            use_durable_object=use_durable_object,
        )

    npx_bin = _resolve_npx_executable()
    bridge_secret = secrets.token_urlsafe(36)
    redaction_list.append(bridge_secret)

    config_path: Optional[Path] = None
    logged_out = False
    bridge_url: Optional[str] = None
    vault_updated = False
    synced_to_drive = False
    sync_error: Optional[str] = None

    try:
        if keep_toml:
            config_path = active_bridge_dir / f"wrangler.{worker_name}.toml"
            config_path.write_text(toml_content, encoding="utf-8")
        else:
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".tmp_wrangler_{worker_name}_",
                suffix=".toml",
                dir=str(active_bridge_dir),
            )
            config_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(toml_content)

        # 1. Deploy del Worker
        deploy_proc = active_runner(
            [npx_bin, "--yes", "wrangler", "deploy", "-c", str(config_path)],
            cwd=str(active_bridge_dir),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=active_env,
        )
        deploy_combined = f"{deploy_proc.stdout or ''}\n{deploy_proc.stderr or ''}"
        if deploy_proc.returncode != 0:
            sanitized_deploy = sanitize_text(deploy_combined.strip(), redaction_list)
            if "more than one account available" in deploy_combined.lower():
                raise RuntimeError(
                    "Account Cloudflare multipli rilevati: rilancia passando --account-id <ID> "
                    "oppure imposta $env:CLOUDFLARE_ACCOUNT_ID (vedi l'elenco ID con 'npx wrangler whoami'). "
                    f"Dettaglio wrangler deploy (exit {deploy_proc.returncode}): {sanitized_deploy}"
                )
            if "workers.dev" in deploy_combined.lower() and "subdomain" in deploy_combined.lower():
                raise RuntimeError(
                    "Sottodominio gratuito *.workers.dev non ancora attivato su questo account Cloudflare: "
                    "apri una volta l'onboarding Workers su https://dash.cloudflare.com/?to=/:account/workers/onboarding "
                    "per confermare il sottodominio gratuito proposto, poi riprova. "
                    f"Dettaglio wrangler deploy (exit {deploy_proc.returncode}): {sanitized_deploy}"
                )
            if "verify your email" in deploy_combined.lower() or "email address is not verified" in deploy_combined.lower():
                raise RuntimeError(
                    "Email Cloudflare non ancora verificata: apri la casella email del cliente, "
                    "clicca sul link di verifica inviato da Cloudflare e riprova. "
                    f"Dettaglio wrangler deploy (exit {deploy_proc.returncode}): {sanitized_deploy}"
                )
            raise RuntimeError(
                f"wrangler deploy fallito (exit {deploy_proc.returncode}): "
                f"{sanitized_deploy}"
            )

        bridge_url = extract_worker_url(deploy_combined, worker_name)
        if not bridge_url:
            raise RuntimeError(
                f"Deploy completato ma URL live 'https://{worker_name}.<subdominio>.workers.dev' "
                "non rilevato nell'output di Wrangler."
            )

        # 2. Imposta BRIDGE_SECRET via stdin (zero esposizione su CLI / stdout)
        secret_proc = active_runner(
            [npx_bin, "--yes", "wrangler", "secret", "put", "BRIDGE_SECRET", "-c", str(config_path)],
            cwd=str(active_bridge_dir),
            input=bridge_secret,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env=active_env,
        )
        if secret_proc.returncode != 0:
            sec_out = f"{secret_proc.stdout or ''}\n{secret_proc.stderr or ''}"
            raise RuntimeError(
                f"wrangler secret put BRIDGE_SECRET fallito (exit {secret_proc.returncode}): "
                f"{sanitize_text(sec_out.strip(), redaction_list)}"
            )

        # 3. Salva nel Vault cifrato in memoria (--portable + --sync-cache + opzionale --sync-up)
        if not skip_vault:
            vault_res = _save_bridge_credentials_to_vault(
                bridge_url=bridge_url,
                bridge_secret=bridge_secret,
                vault_file=vault_file,
                key=key,
                key_file=key_file,
                sync_up=sync_up,
                drive_folder=drive_folder,
            )
            vault_updated = bool(vault_res["vault_updated"])
            synced_to_drive = bool(vault_res["synced_to_drive"])
            sync_error = vault_res.get("sync_error")

        if secret_out_file:
            out_p = Path(secret_out_file).expanduser().resolve()
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(
                json.dumps(
                    {
                        "worker_name": worker_name,
                        "bridge_url": bridge_url,
                        "bridge_token": bridge_secret,
                        "kv_namespace_id": validated_kv_id,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

    finally:
        # Pulizia file TOML temporaneo (salvo --keep-toml)
        if config_path is not None and not keep_toml:
            try:
                config_path.unlink(missing_ok=True)
            except OSError:
                pass

        # Disconnessione automatica OAuth su PC cliente se --logout-after e non API Token
        if logout_after and auth_info.get("method") != "api_token":
            try:
                lo_proc = active_runner(
                    [npx_bin, "--yes", "wrangler", "logout"],
                    cwd=str(active_bridge_dir),
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                    env=active_env,
                )
                logged_out = lo_proc.returncode == 0
            except Exception:
                logged_out = False

    tls_info = _wait_for_tls_ready(
        bridge_url or "",
        timeout_sec=max(0, int(wait_tls_sec)),
        interval_sec=float(tls_poll_interval_sec),
    )

    ok = not bool(sync_error)
    result: Dict[str, Any] = {
        "ok": ok,
        "exit_code": 0 if ok else 1,
        "worker_name": worker_name,
        "bridge_url": bridge_url,
        "kv_namespace_id": validated_kv_id,
        "storage_backend": "durable_object" if use_durable_object else ("kv" if validated_kv_id else "none"),
        "allowed_hosts": validated_hosts,
        "allow_smtp_send": allow_smtp_send,
        "auth_method": auth_info["method"],
        "account_id_configured": account_id_configured,
        "vault_updated": vault_updated,
        "synced_to_drive": synced_to_drive,
        "logged_out": logged_out,
        "tls_ready": bool(tls_info["tls_ready"]),
        "tls_wait_sec": float(tls_info["tls_wait_sec"]),
        "dry_run": False,
    }
    if keep_toml and config_path is not None:
        result["config_path"] = str(config_path)
    if sync_error:
        result["error"] = sync_error
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Provisioning Zero-Friction 1-comando per Cloudflare Worker Mail Bridge "
            "(deploy, BRIDGE_SECRET via stdin, salvataggio in-memory nel Vault e pulizia)."
        )
    )
    parser.add_argument("--slug", help="Slug cliente (es. 'rossi' -> worker 'mail-bridge-rossi')")
    parser.add_argument("--name", help="Nome esplicito del Worker (alternativa a --slug)")
    parser.add_argument(
        "--account-id",
        help="Cloudflare Account ID (opzionale; fallback automatico a env CLOUDFLARE_ACCOUNT_ID)",
    )
    parser.add_argument(
        "--allowed-hosts",
        default="",
        help="CSV di host IMAP/SMTP consentiti (es. 'mail.cliente.it,*.aruba.it,*.pec.it')",
    )
    parser.add_argument(
        "--allow-smtp-send",
        default="true",
        help="Abilita smtp_send a livello edge: true|false (default: true)",
    )
    parser.add_argument(
        "--compatibility-date",
        default=DEFAULT_COMPATIBILITY_DATE,
        help=f"Cloudflare Workers compatibility_date (default: {DEFAULT_COMPATIBILITY_DATE})",
    )
    parser.add_argument(
        "--kv-namespace-id",
        default=None,
        help="ID del KV Namespace Cloudflare per binding BRIDGE_STATE_KV (opzionale)",
    )
    parser.add_argument(
        "--auto-kv",
        action="store_true",
        help="Legacy/migrazione: crea o riusa anche un KV Namespace dedicato BRIDGE_STATE_KV_<SLUG>",
    )
    parser.add_argument(
        "--no-durable-object",
        action="store_true",
        help="Disabilita il Durable Object SQLite predefinito (BridgeStateDO) per fallback legacy su KV",
    )
    parser.add_argument(
        "--no-vault",
        action="store_true",
        help="Non aggiorna il Vault locale (utile per provisioning remoto di un cliente dal PC manutentore)",
    )
    parser.add_argument(
        "--secret-out-file",
        default=None,
        help="Salva URL e token generati in un file JSON temporaneo (mai stampati su stdout)",
    )
    parser.add_argument(
        "--sync-up",
        action="store_true",
        help="Esegue anche sync-up di secrets.enc su Google Drive dopo l'aggiornamento del Vault",
    )
    parser.add_argument(
        "--logout-after",
        action="store_true",
        help="Esegue 'npx wrangler logout' a fine deploy se autenticato via OAuth (sicurezza PC cliente)",
    )
    parser.add_argument(
        "--keep-toml",
        action="store_true",
        help="Conserva il file 'wrangler.<worker_name>.toml' generato invece di rimuoverlo",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida argomenti, verifica auth e mostra la configurazione TOML senza deploy né scritture Vault",
    )
    parser.add_argument(
        "--skip-auth-check",
        action="store_true",
        help="Salta la verifica auth Cloudflare (utile per dry-run / test offline)",
    )
    parser.add_argument(
        "--wait-tls-sec",
        type=int,
        default=DEFAULT_WAIT_TLS_SEC,
        help=f"Secondi max di attesa propagazione certificato TLS edge post-deploy (default: {DEFAULT_WAIT_TLS_SEC}, 0 per disabilitare)",
    )
    parser.add_argument(
        "--cdp-auth",
        action="store_true",
        help="Esegue automaticamente wrangler login --browser=false e approvazione OAuth su ChromeBackOffice (:9223)",
    )
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=9223,
        help="Porta CDP ChromeBackOffice per --cdp-auth / --subdomain (default: 9223)",
    )
    parser.add_argument(
        "--subdomain",
        default=None,
        help="Attiva automaticamente il sottodominio gratuito <nome>.workers.dev su ChromeBackOffice (:9223) se necessario",
    )
    parser.add_argument("--vault-file", help="Percorso alternativo del file secrets.enc")
    parser.add_argument("--key", help="Passphrase del Vault (opzionale; preferire env/secrets.key)")
    parser.add_argument("--key-file", help="Percorso file passphrase del Vault")
    parser.add_argument(
        "--drive-folder",
        default=credentials_manager.DEFAULT_DRIVE_FOLDER,
        help=f"Cartella Google Drive per --sync-up (default: {credentials_manager.DEFAULT_DRIVE_FOLDER})",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output JSON strutturato")
    return parser


def _print_human_summary(res: Dict[str, Any]) -> None:
    if not res.get("ok"):
        print(f"[ERRORE] {res.get('error', 'Provisioning fallito.')}", file=sys.stderr)
        return

    mode = "DRY-RUN" if res.get("dry_run") else "OK"
    print(f"[{mode}] Cloudflare Mail Bridge provisioning completato:")
    print(f"  - Worker          : {res['worker_name']}")
    if res.get("bridge_url"):
        print(f"  - Bridge URL      : {res['bridge_url']}")
    print(f"  - Allowed Hosts   : {res['allowed_hosts'] or '(qualsiasi host pubblico non-SSRF)'}")
    print(f"  - Allow SMTP Send : {str(res['allow_smtp_send']).lower()}")
    print(f"  - Auth Cloudflare : {res.get('auth_method')}")
    print(f"  - Vault aggiornato: {'SI' if res['vault_updated'] else 'NO'} (MAIL_BRIDGE_URL + MAIL_BRIDGE_TOKEN)")
    print(f"  - Sync GoogleDrive: {'SI' if res['synced_to_drive'] else 'NO'}")
    print(f"  - Wrangler Logout : {'SI' if res['logged_out'] else 'NO'}")
    if not res.get("dry_run"):
        tls_label = "SI" if res.get("tls_ready") else "NO"
        tls_wait = res.get("tls_wait_sec")
        wait_suffix = f" ({tls_wait:.1f}s)" if isinstance(tls_wait, (int, float)) and tls_wait > 0 else ""
        print(f"  - TLS Ready       : {tls_label}{wait_suffix}")
    if res.get("config_path"):
        print(f"  - Config salvata  : {res['config_path']}")
    if res.get("dry_run") and res.get("toml_preview"):
        print("\n--- Anteprima configurazione TOML ---")
        print(res["toml_preview"].rstrip())


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        allow_smtp = parse_bool_flag(args.allow_smtp_send)
        res = provision_worker(
            slug=args.slug,
            name=args.name,
            account_id=args.account_id,
            allowed_hosts=args.allowed_hosts,
            allow_smtp_send=allow_smtp,
            compatibility_date=args.compatibility_date,
            kv_namespace_id=args.kv_namespace_id,
            auto_kv=bool(args.auto_kv),
            use_durable_object=not bool(args.no_durable_object),
            skip_vault=bool(args.no_vault),
            secret_out_file=args.secret_out_file,
            sync_up=bool(args.sync_up),
            logout_after=bool(args.logout_after),
            keep_toml=bool(args.keep_toml),
            dry_run=bool(args.dry_run),
            skip_auth_check=bool(args.skip_auth_check),
            wait_tls_sec=max(0, int(args.wait_tls_sec)),
            cdp_auth=bool(args.cdp_auth),
            cdp_port=int(args.cdp_port),
            subdomain=args.subdomain,
            vault_file=args.vault_file,
            key=args.key,
            key_file=args.key_file,
            drive_folder=args.drive_folder,
        )
    except Exception as exc:
        err_msg = sanitize_text(str(exc), [os.environ.get("CLOUDFLARE_API_TOKEN", "")])
        try:
            raw_acc = (
                args.account_id
                if (args.account_id is not None and args.account_id != "")
                else os.environ.get("CLOUDFLARE_ACCOUNT_ID")
            )
            acc_ok = bool(validate_account_id(raw_acc))
        except Exception:
            acc_ok = False
        res = {
            "ok": False,
            "exit_code": 1,
            "error": err_msg,
            "worker_name": None,
            "bridge_url": None,
            "allowed_hosts": "",
            "allow_smtp_send": True,
            "account_id_configured": acc_ok,
            "vault_updated": False,
            "synced_to_drive": False,
            "logged_out": False,
            "dry_run": bool(args.dry_run),
        }

    exit_code = int(res.pop("exit_code", 0 if res.get("ok") else 1))
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_human_summary(res)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
