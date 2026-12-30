# -*- coding: utf-8 -*-
"""
android_bridge.py — Bridge ADB unificato (USB / Wi-Fi / Hotspot) per la Back-Office Suite.

Solo Android. Richiede cavo USB per la prima connessione (enable-tcpip 5555)
quando si lavora in modalità Hotspot o senza Wi-Fi esterno.

Guardrail Safe Drafts a 3 Tier:
- Tier 0 (READ_ONLY): ensure-adb, status, connect, health-check, packages, settings-get,
  fs-ls, fs-du, list-media, pull, pull-latest, screenshot, ui-dump
- Tier 1 (SAFE_WRITE): push, push-gallery, share-media, open-url, input, enable-tcpip, pkg-restore
- Tier 2 (CONFIRM_REQUIRED, exit 2 senza --confirm): settings-put, pkg-uninstall-user, fs-rm, install-apk
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(_ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(_ENGINE_ROOT))

from tools import workspace_paths as wp

_QUICKBOOT_MODULE_CACHE: Any = None
DEFAULT_ANDROID_TOOL_HINT = "python tools/android_bridge.py status --json"
DEFAULT_ANDROID_SKILL_REF = "Skills/SKILL_ANDROID_COWORKING.md"
_SUBSTANTIAL_PROFILE_KEYS = (
    "stato",
    "brand",
    "model",
    "android_version",
    "usb_serial",
    "transport",
    "connection_mode",
    "tcpip_port",
    "last_endpoint",
    "is_samsung",
    "notes",
)

PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
STATE_CACHE_FILE = Path(tempfile.gettempdir()) / "backoffice_android_last.json"

MEDIA_SOURCES = {
    "camera": ["/sdcard/DCIM/Camera"],
    "whatsapp": [
        "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Video",
        "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images",
    ],
    "downloads": ["/sdcard/Download"],
    "backoffice": ["/sdcard/DCIM/BackOffice"],
}

PROTECTED_PATHS = {
    "/sdcard",
    "/sdcard/",
    "/storage/emulated/0",
    "/storage/emulated/0/",
    "/sdcard/dcim",
    "/sdcard/dcim/camera",
    "/sdcard/download",
    "/sdcard/documents",
    "/sdcard/android",
    "/sdcard/android/media",
    "/sdcard/music",
    "/sdcard/pictures",
    "/sdcard/movies",
    "/sdcard/recordings",
    "/storage/emulated/0/dcim",
    "/storage/emulated/0/dcim/camera",
    "/storage/emulated/0/download",
    "/storage/emulated/0/documents",
    "/storage/emulated/0/android",
    "/storage/emulated/0/android/media",
    "/storage/emulated/0/music",
    "/storage/emulated/0/pictures",
    "/storage/emulated/0/movies",
    "/storage/emulated/0/recordings",
}

BLOAT_KEYWORDS = (
    "facebook",
    "microsoft",
    "bixby",
    "samsung.android.app.spage",
    "ironsource",
    "aura",
    "netflix",
    "spotify",
    "linkedin",
    "onedrive",
)


def emit(data: dict[str, Any], as_json: bool = True, exit_code: int = 0) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        for k, v in data.items():
            print(f"{k}: {v}")
    sys.exit(exit_code)


def fail(error_code: str, message: str, hint: str = "", as_json: bool = True, exit_code: int = 1, extra: dict | None = None) -> None:
    payload: dict[str, Any] = {
        "ok": False,
        "error_code": error_code,
        "error": message,
    }
    if hint:
        payload["hint"] = hint
    if extra:
        payload.update(extra)
    emit(payload, as_json=as_json, exit_code=exit_code)


def find_adb() -> Path | None:
    user_profile = os.environ.get("USERPROFILE", "")
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        Path(user_profile) / ".antigravity-tools" / "platform-tools" / "adb.exe",
        Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe",
    ]
    for c in candidates:
        if user_profile and c.is_file():
            return c
    which = shutil.which("adb")
    if which:
        return Path(which)
    return None


def adb_run(adb: Path, args: list[str], timeout: int = 20, binary: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(adb)] + args,
        capture_output=True,
        text=not binary,
        encoding=None if binary else "utf-8",
        errors=None if binary else "replace",
        timeout=timeout,
    )


def shell_cmd(adb: Path, serial: str, command: str, timeout: int = 20) -> str:
    res = adb_run(adb, ["-s", serial, "shell", command], timeout=timeout, binary=False)
    return (res.stdout or "").strip()


def load_cache() -> dict[str, Any]:
    try:
        if STATE_CACHE_FILE.is_file():
            return json.loads(STATE_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def save_cache(data: dict[str, Any]) -> None:
    try:
        STATE_CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _resolve_effective_user_root(user_root: str | Path | None = None) -> Path:
    if user_root is not None and str(user_root).strip():
        return Path(user_root).expanduser().resolve()
    return wp.get_user_root(engine_root=_ENGINE_ROOT)


def _load_quickboot_module() -> Any:
    """Carica dinamicamente `quickboot_manager.py` dall'Engine (stesso pattern di drive_mirror_setup.py)."""
    global _QUICKBOOT_MODULE_CACHE
    if _QUICKBOOT_MODULE_CACHE is not None:
        return _QUICKBOOT_MODULE_CACHE

    qm_path = (
        wp.get_system_procedures_dir(engine_root=_ENGINE_ROOT)
        / "SYS-000-quickboot-azienda"
        / "quickboot_manager.py"
    )
    if not qm_path.is_file():
        raise FileNotFoundError(f"quickboot_manager.py non trovato: {qm_path}")

    spec = importlib.util.spec_from_file_location("bo_quickboot_manager_android", str(qm_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Impossibile caricare modulo quickboot_manager da: {qm_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _QUICKBOOT_MODULE_CACHE = module
    return module


def _load_profile_android_cfg(user_root: str | Path | None = None) -> tuple[Path, dict[str, Any] | None]:
    """Legge `archivi_e_integrazioni.smartphone_android` in sola lettura senza creare file."""
    eff_root = _resolve_effective_user_root(user_root)
    prof_path = wp.get_profilo_azienda_json(user_root=eff_root, engine_root=_ENGINE_ROOT)
    if not prof_path.is_file():
        return prof_path, None
    try:
        data = json.loads(prof_path.read_text(encoding="utf-8"))
        archivi = data.get("archivi_e_integrazioni") if isinstance(data, dict) else None
        cfg = archivi.get("smartphone_android") if isinstance(archivi, dict) else None
        if isinstance(cfg, dict) and cfg:
            return prof_path, cfg
    except Exception:
        pass
    return prof_path, None


def _parse_endpoint_port(endpoint: str | None, fallback: int = 5555) -> int:
    if endpoint and ":" in endpoint:
        _, port_str = endpoint.rsplit(":", 1)
        if port_str.isdigit():
            return int(port_str)
    return int(fallback)


def _infer_connection_mode(
    serial: str,
    transport: str,
    tcpip_port: int | None = None,
    gw_ip: str | None = None,
) -> tuple[str, int]:
    """Deduce `(connection_mode, tcpip_port)` da seriale/transport/gateway."""
    if transport == "usb":
        return "usb", int(tcpip_port or 5555)

    host = serial
    port = int(tcpip_port or 5555)
    if ":" in serial:
        h, p_str = serial.rsplit(":", 1)
        host = h
        if p_str.isdigit():
            port = int(p_str)

    if port != 5555 and (tcpip_port is None or port != int(tcpip_port)):
        return "mdns", port
    if gw_ip and host == gw_ip:
        return "hotspot_tcpip", port
    return "wifi_tcpip", port


def _probe_device_identity(adb: Path, serial: str) -> dict[str, Any]:
    """Legge brand/model/android_version con una singola shell_cmd leggera."""
    cmd = (
        "echo MFG=$(getprop ro.product.manufacturer); "
        "echo MODEL=$(getprop ro.product.model); "
        "echo ANDROID=$(getprop ro.build.version.release)"
    )
    raw = shell_cmd(adb, serial, cmd, timeout=10)
    vals: dict[str, str] = {}
    for line in raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip().lower()] = v.strip()
    brand = vals.get("mfg") or None
    model = vals.get("model") or None
    android_ver = vals.get("android") or None
    out: dict[str, Any] = {}
    if brand:
        out["brand"] = brand
        out["is_samsung"] = brand.strip().lower() == "samsung"
    if model:
        out["model"] = model
    if android_ver:
        out["android_version"] = android_ver
    return out


def _sync_profile_android(
    *,
    user_root: str | Path | None = None,
    no_profile_sync: bool = False,
    force: bool = False,
    brand: str | None = None,
    model: str | None = None,
    android_version: str | None = None,
    usb_serial: str | None = None,
    transport: str | None = None,
    connection_mode: str | None = None,
    tcpip_port: int | None = None,
    last_endpoint: str | None = None,
    is_samsung: bool | None = None,
    notes: str | None = None,
    best_effort: bool = True,
) -> dict[str, Any]:
    """
    Aggiorna `archivi_e_integrazioni.smartphone_android` nel profilo utente solo se assente
    o se almeno un campo sostanziale è cambiato (zero churn su Git).
    """
    if no_profile_sync:
        return {"synced": False, "skipped": "no_profile_sync"}

    eff_root = _resolve_effective_user_root(user_root)
    prof_path, existing = _load_profile_android_cfg(eff_root)
    if not prof_path.is_file():
        return {"synced": False, "skipped": "profile_missing", "profile_path": str(prof_path)}

    md_path = wp.get_profilo_azienda_md(user_root=eff_root, engine_root=_ENGINE_ROOT)

    eff_is_samsung = is_samsung
    if eff_is_samsung is None and brand:
        eff_is_samsung = brand.strip().lower() == "samsung"

    desired: dict[str, Any] = {
        "stato": "CONFIGURATO",
        "brand": brand,
        "model": model,
        "android_version": android_version,
        "usb_serial": usb_serial,
        "transport": transport,
        "connection_mode": connection_mode,
        "tcpip_port": int(tcpip_port) if tcpip_port is not None else None,
        "last_endpoint": last_endpoint,
        "is_samsung": eff_is_samsung,
        "notes": notes,
    }

    if not force and isinstance(existing, dict) and str(existing.get("stato") or "").upper() == "CONFIGURATO":
        changed = False
        for key in _SUBSTANTIAL_PROFILE_KEYS:
            new_val = desired.get(key)
            if new_val is None or new_val == "":
                continue
            if existing.get(key) != new_val:
                changed = True
                break
        if not changed:
            return {"synced": False, "unchanged": True, "profile_path": str(prof_path)}

    try:
        qm = _load_quickboot_module()
        res = qm.set_android_device(
            brand=brand,
            model=model,
            android_version=android_version,
            usb_serial=usb_serial,
            transport=transport,
            connection_mode=connection_mode,
            tcpip_port=tcpip_port,
            last_endpoint=last_endpoint,
            is_samsung=eff_is_samsung,
            stato="CONFIGURATO",
            notes=notes,
            tool_hint=DEFAULT_ANDROID_TOOL_HINT,
            skill_ref=DEFAULT_ANDROID_SKILL_REF,
            profile_path=prof_path,
            md_path=md_path,
            user_root=eff_root,
        )
        return {
            "synced": True,
            "action": res.get("action"),
            "profile_path": str(prof_path),
            "smartphone_android": res.get("smartphone_android"),
        }
    except Exception as exc:
        if best_effort:
            return {"synced": False, "warning": str(exc), "profile_path": str(prof_path)}
        raise


def detect_wifi_gateway() -> str | None:
    try:
        out = subprocess.check_output(
            ["ipconfig"], text=True, encoding="cp1252", errors="replace", timeout=5
        )
        in_wifi = False
        for line in out.splitlines():
            if re.search(r"Wi-Fi", line, re.I):
                in_wifi = True
            elif re.match(r"^\S", line) and in_wifi:
                in_wifi = False
            if in_wifi and re.search(r"Gateway", line, re.I):
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", line)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return None


def parse_devices(adb: Path) -> list[tuple[str, str]]:
    try:
        res = adb_run(adb, ["devices", "-l"], timeout=10)
        devs: list[tuple[str, str]] = []
        for line in (res.stdout or "").splitlines():
            line = line.strip()
            if not line or line.startswith("List of") or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                devs.append((parts[0], parts[1]))
        return devs
    except Exception:
        return []


def resolve_device(
    adb: Path,
    explicit_serial: str | None = None,
    user_root: str | Path | None = None,
) -> tuple[str | None, str, str, str]:
    """
    Returns (serial, transport, error_code, hint).
    transport is 'usb' or 'wireless'.
    """
    if explicit_serial:
        if ":" in explicit_serial:
            adb_run(adb, ["connect", explicit_serial], timeout=8)
        devs = parse_devices(adb)
        for s, st in devs:
            if s == explicit_serial:
                if st == "device":
                    return s, ("wireless" if ":" in s else "usb"), "", ""
                if st == "unauthorized":
                    return None, "", "unauthorized", "Sblocca lo smartphone, spunta 'Consenti sempre da questo computer' e tocca 'Consenti'."
        return None, "", "no_device", f"Endpoint '{explicit_serial}' non raggiungibile."

    devs = parse_devices(adb)
    # 1. Prefer USB device already attached
    for s, st in devs:
        if ":" not in s:
            if st == "device":
                return s, "usb", "", ""
            if st == "unauthorized":
                return None, "", "unauthorized", "Sblocca lo smartphone, spunta 'Consenti sempre da questo computer' e tocca 'Consenti'."

    # 2. Already connected wireless device
    for s, st in devs:
        if ":" in s and st == "device":
            return s, "wireless", "", ""

    # 3. Try endpoint from user profile -> cached endpoint -> detected Wi-Fi/Hotspot gateway:<saved_port>
    candidates: list[str] = []
    saved_port = 5555
    _, prof_android = _load_profile_android_cfg(user_root)
    if isinstance(prof_android, dict) and str(prof_android.get("stato") or "").upper() == "CONFIGURATO":
        if prof_android.get("tcpip_port"):
            try:
                saved_port = int(prof_android["tcpip_port"])
            except (TypeError, ValueError):
                saved_port = 5555
        prof_ep = str(prof_android.get("last_endpoint") or "").strip()
        if prof_ep and prof_ep not in candidates:
            candidates.append(prof_ep)
    cache = load_cache()
    if cache.get("last_endpoint"):
        cache_ep = str(cache["last_endpoint"]).strip()
        if cache_ep and cache_ep not in candidates:
            candidates.append(cache_ep)
    gw = detect_wifi_gateway()
    if gw:
        gw_ep = f"{gw}:{saved_port}"
        if gw_ep not in candidates:
            candidates.append(gw_ep)

    saw_refused = False
    for ep in candidates:
        try:
            r = adb_run(adb, ["connect", ep], timeout=6)
            out = ((r.stdout or "") + " " + (r.stderr or "")).lower()
            if "connected to" in out or "already connected" in out:
                devs_after = parse_devices(adb)
                for s, st in devs_after:
                    if s == ep and st == "device":
                        save_cache({"last_endpoint": ep, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                        return s, "wireless", "", ""
                    if s == ep and st == "unauthorized":
                        return None, "", "unauthorized", "Sblocca lo smartphone e tocca 'Consenti' sul popup di Debug USB."
            if "10061" in out or "refused" in out or "rifiuto" in out:
                saw_refused = True
        except Exception:
            pass

    # 4. Fallback: mDNS wireless debugging discovery
    try:
        m = adb_run(adb, ["mdns", "services"], timeout=6)
        for line in (m.stdout or "").splitlines():
            if "_adb-tls-connect._tcp" in line:
                match = re.search(r"(\d+\.\d+\.\d+\.\d+:\d+)", line)
                if match:
                    ep = match.group(1)
                    r = adb_run(adb, ["connect", ep], timeout=6)
                    if "connected to" in (r.stdout or "").lower():
                        save_cache({"last_endpoint": ep, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                        return ep, "wireless", "", ""
    except Exception:
        pass

    if saw_refused:
        return (
            None,
            "",
            "connection_refused_5555",
            "Il telefono rifiuta la connessione su :5555 (di solito dopo riavvio o riattivazione del Blocco automatico Samsung). "
            "Collega il cavo USB per 5-10 secondi ed esegui 'enable-tcpip' per riaprire la porta wireless.",
        )

    return (
        None,
        "",
        "no_device",
        "Nessuno smartphone Android rilevato. Verifica: (1) cavo USB collegato con Debug USB attivo per la prima connessione, "
        "oppure (2) PC collegato allo stesso Wi-Fi/Hotspot del telefono con porta 5555 già abilitata.",
    )


def require_ready(args: argparse.Namespace) -> tuple[Path, str, str]:
    adb = find_adb()
    if not adb:
        fail(
            "adb_missing",
            "adb.exe non trovato sul PC.",
            "Esegui 'python tools/android_bridge.py ensure-adb --json' per installare platform-tools in modo portabile.",
            as_json=args.json,
        )
    serial, transport, err_code, hint = resolve_device(
        adb,
        args.serial,
        user_root=getattr(args, "user_root", None),
    )
    if not serial:
        fail(err_code, f"Impossibile connettersi allo smartphone ({err_code}).", hint, as_json=args.json)
    return adb, serial, transport


def quote_sh(path: str) -> str:
    return "'" + path.replace("'", "'\"'\"'") + "'"


def parse_bounds_center(bounds: str) -> list[int] | None:
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    return [(x1 + x2) // 2, (y1 + y2) // 2]


def is_protected_or_invalid_rm_path(raw_path: str) -> tuple[bool, str]:
    p = (raw_path or "").strip().replace("\\", "/")
    if not p or ".." in p or "*" in p or "?" in p or ";" in p or "|" in p or "`" in p or "$" in p:
        return True, "Percorso non valido o contiene caratteri/wildcard non consentiti."
    if not (p.startswith("/sdcard/") or p.startswith("/storage/emulated/0/")):
        return True, "fs-rm è consentito solo sotto /sdcard/ o /storage/emulated/0/."
    norm = p.rstrip("/").lower()
    if norm in PROTECTED_PATHS:
        return True, f"Cartella protetta non eliminabile: {raw_path}"
    # Enforce minimum depth >= 2 segments below /sdcard/ or /storage/emulated/0/
    if p.startswith("/sdcard/"):
        rel = [seg for seg in p[len("/sdcard/"):].split("/") if seg]
    else:
        rel = [seg for seg in p[len("/storage/emulated/0/"):].split("/") if seg]
    if len(rel) < 2:
        return True, "fs-rm richiede almeno 2 livelli sotto /sdcard/ (es. /sdcard/Download/file.tmp o /sdcard/DCIM/BackOffice/file.mp4)."
    return False, ""


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def cmd_ensure_adb(args: argparse.Namespace) -> None:
    adb = find_adb()
    if adb:
        ver = (adb_run(adb, ["version"], timeout=10).stdout or "").strip()
        emit({"ok": True, "already_installed": True, "adb_path": str(adb), "version": ver.splitlines()[0] if ver else ""}, as_json=args.json)

    tools_dir = Path(os.environ["USERPROFILE"]) / ".antigravity-tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    zip_path = Path(tempfile.gettempdir()) / "platform-tools-latest-windows.zip"
    try:
        req = urllib.request.Request(PLATFORM_TOOLS_URL, headers={"User-Agent": "BackOffice-AndroidBridge/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp, open(zip_path, "wb") as out:
            shutil.copyfileobj(resp, out)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tools_dir)
    except Exception as exc:
        fail("download_failed", f"Download/estrazione platform-tools fallito: {exc}", as_json=args.json)
    finally:
        zip_path.unlink(missing_ok=True)

    adb_new = tools_dir / "platform-tools" / "adb.exe"
    if not adb_new.is_file():
        fail("extract_failed", "adb.exe non trovato dopo l'estrazione.", as_json=args.json)
    ver = (adb_run(adb_new, ["version"], timeout=10).stdout or "").strip()
    emit({"ok": True, "already_installed": False, "adb_path": str(adb_new), "version": ver.splitlines()[0] if ver else ""}, as_json=args.json)


def cmd_connect(args: argparse.Namespace) -> None:
    adb = find_adb()
    if not adb:
        fail("adb_missing", "adb.exe non trovato.", "Esegui 'ensure-adb'.", as_json=args.json)
    user_root = getattr(args, "user_root", None)
    no_sync = bool(getattr(args, "no_profile_sync", False))
    if args.host:
        ep = args.host if ":" in args.host else f"{args.host}:5555"
        res = adb_run(adb, ["connect", ep], timeout=8)
        out = ((res.stdout or "") + " " + (res.stderr or "")).strip()
        if "connected to" in out.lower() or "already connected" in out.lower():
            save_cache({"last_endpoint": ep, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            _, prof_cfg = _load_profile_android_cfg(user_root)
            ident = _probe_device_identity(adb, ep) if (not prof_cfg or not prof_cfg.get("model")) else {}
            gw = detect_wifi_gateway()
            saved_port = _parse_endpoint_port(ep, fallback=5555)
            mode, port_val = _infer_connection_mode(ep, "wireless", tcpip_port=saved_port, gw_ip=gw)
            sync_res = _sync_profile_android(
                user_root=user_root,
                no_profile_sync=no_sync,
                transport="wireless",
                connection_mode=mode,
                tcpip_port=port_val,
                last_endpoint=ep,
                **ident,
            )
            emit({"ok": True, "endpoint": ep, "output": out, "profile_sync": sync_res}, as_json=args.json)
        fail("connect_failed", f"Connessione fallita verso {ep}: {out}", as_json=args.json)
    serial, transport, err_code, hint = resolve_device(adb, args.serial, user_root=user_root)
    if not serial:
        fail(err_code, f"Connessione non riuscita ({err_code}).", hint, as_json=args.json)
    _, prof_cfg = _load_profile_android_cfg(user_root)
    ident = _probe_device_identity(adb, serial) if (not prof_cfg or not prof_cfg.get("model")) else {}
    gw = detect_wifi_gateway()
    port_hint = (prof_cfg or {}).get("tcpip_port") if isinstance(prof_cfg, dict) else None
    mode, port_val = _infer_connection_mode(serial, transport, tcpip_port=port_hint, gw_ip=gw)
    sync_res = _sync_profile_android(
        user_root=user_root,
        no_profile_sync=no_sync,
        usb_serial=serial if transport == "usb" else None,
        transport=transport,
        connection_mode=mode,
        tcpip_port=port_val,
        last_endpoint=serial if transport == "wireless" else None,
        **ident,
    )
    emit({"ok": True, "serial": serial, "transport": transport, "profile_sync": sync_res}, as_json=args.json)


def cmd_enable_tcpip(args: argparse.Namespace) -> None:
    adb = find_adb()
    if not adb:
        fail("adb_missing", "adb.exe non trovato.", "Esegui 'ensure-adb'.", as_json=args.json)
    devs = parse_devices(adb)
    usb = [s for s, st in devs if ":" not in s and st == "device"]
    if not usb:
        unauth = [s for s, st in devs if ":" not in s and st == "unauthorized"]
        if unauth:
            fail("unauthorized", "Dispositivo USB in attesa di autorizzazione.", "Spunta 'Consenti sempre da questo computer' e tocca 'Consenti'.", as_json=args.json)
        fail("no_usb_device", "Nessun dispositivo USB collegato per abilitare tcpip.", "Collega il cavo USB con Debug USB attivo per 5-10 secondi.", as_json=args.json)

    usb_serial = usb[0]
    port = int(args.port)
    res = adb_run(adb, ["-s", usb_serial, "tcpip", str(port)], timeout=10)
    time.sleep(2.5)

    # Detect candidate IP: Wi-Fi gateway on PC (Hotspot mode) and wlan0 IP on phone (shared Wi-Fi mode)
    candidates: list[str] = []
    gw = detect_wifi_gateway()
    if gw:
        candidates.append(f"{gw}:{port}")
    try:
        ip_out = shell_cmd(adb, usb_serial, "ip -4 addr show wlan0 2>/dev/null || ip -4 addr show ap0 2>/dev/null")
        for m in re.finditer(r"inet\s+(\d+\.\d+\.\d+\.\d+)/", ip_out):
            ep = f"{m.group(1)}:{port}"
            if ep not in candidates:
                candidates.append(ep)
    except Exception:
        pass

    connected_ep = None
    for ep in candidates:
        c = adb_run(adb, ["connect", ep], timeout=6)
        out = (c.stdout or "").lower()
        if "connected to" in out or "already connected" in out:
            connected_ep = ep
            save_cache({"last_endpoint": ep, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            break

    target_serial = connected_ep or usb_serial
    target_transport = "wireless" if connected_ep else "usb"
    ident = _probe_device_identity(adb, target_serial)
    mode, port_val = _infer_connection_mode(target_serial, target_transport, tcpip_port=port, gw_ip=gw)
    sync_res = _sync_profile_android(
        user_root=getattr(args, "user_root", None),
        no_profile_sync=bool(getattr(args, "no_profile_sync", False)),
        force=True,
        usb_serial=usb_serial,
        transport=target_transport,
        connection_mode=mode,
        tcpip_port=port_val,
        last_endpoint=connected_ep,
        **ident,
    )

    emit({
        "ok": True,
        "usb_serial": usb_serial,
        "tcpip_port": port,
        "tcpip_output": (res.stdout or "").strip(),
        "wireless_endpoint": connected_ep,
        "wireless_connected": bool(connected_ep),
        "candidates_tried": candidates,
        "can_unplug_usb": bool(connected_ep),
        "profile_sync": sync_res,
    }, as_json=args.json)


def cmd_status(args: argparse.Namespace) -> None:
    adb, serial, transport = require_ready(args)
    cmd = (
        "echo MFG=$(getprop ro.product.manufacturer); "
        "echo MODEL=$(getprop ro.product.model); "
        "echo ANDROID=$(getprop ro.build.version.release); "
        "echo PATCH=$(getprop ro.build.version.security_patch); "
        "echo WAKE=$(dumpsys power | grep -m1 'mWakefulness=' | cut -d= -f2); "
        "echo FOCUS=$(dumpsys window | grep -m1 'mCurrentFocus=' | sed 's/^ *//')"
    )
    raw = shell_cmd(adb, serial, cmd)
    info: dict[str, Any] = {}
    for line in raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip().lower()] = v.strip()

    batt_raw = shell_cmd(adb, serial, "dumpsys battery | head -n 20")
    batt: dict[str, Any] = {}
    for line in batt_raw.splitlines():
        m = re.match(r"\s*([a-zA-Z ]+):\s*(.+)", line)
        if m:
            k = m.group(1).strip().lower().replace(" ", "_")
            if k in ("level", "status", "temperature"):
                batt[k] = m.group(2).strip()
    if batt.get("temperature", "").isdigit():
        batt["temperature_c"] = round(int(batt["temperature"]) / 10.0, 1)

    user_root = getattr(args, "user_root", None)
    _, prof_cfg = _load_profile_android_cfg(user_root)
    gw = detect_wifi_gateway()
    port_hint = (prof_cfg or {}).get("tcpip_port") if isinstance(prof_cfg, dict) else None
    mode, port_val = _infer_connection_mode(serial, transport, tcpip_port=port_hint, gw_ip=gw)
    sync_res = _sync_profile_android(
        user_root=user_root,
        no_profile_sync=bool(getattr(args, "no_profile_sync", False)),
        brand=info.get("mfg") or None,
        model=info.get("model") or None,
        android_version=info.get("android") or None,
        usb_serial=serial if transport == "usb" else None,
        transport=transport,
        connection_mode=mode,
        tcpip_port=port_val,
        last_endpoint=serial if transport == "wireless" else None,
    )

    emit({
        "ok": True,
        "serial": serial,
        "transport": transport,
        "device": info,
        "battery": batt,
        "profile_sync": sync_res,
    }, as_json=args.json)


def cmd_profile_status(args: argparse.Namespace) -> None:
    """Tier 0: legge lo stato della connessione Android dal profilo utente senza chiamare ADB."""
    prof_path, cfg = _load_profile_android_cfg(getattr(args, "user_root", None))
    configured = bool(cfg and str(cfg.get("stato") or "").upper() == "CONFIGURATO")
    if configured and cfg is not None:
        reconnect_hint = (
            "Se la connessione wireless rifiuta :5555, verifica che 'Blocco automatico' Samsung sia disattivato, "
            "collega il cavo USB per 5-10s ed esegui enable-tcpip."
            if cfg.get("is_samsung")
            else "Se la connessione wireless non risponde, collega il cavo USB per 5-10s ed esegui enable-tcpip."
        )
        emit({
            "ok": True,
            "configured": True,
            "profile_path": str(prof_path),
            "smartphone_android": cfg,
            "usage_hint": cfg.get("tool_hint", DEFAULT_ANDROID_TOOL_HINT),
            "skill_ref": cfg.get("skill_ref", DEFAULT_ANDROID_SKILL_REF),
            "reconnect_hint": reconnect_hint,
        }, as_json=args.json)
    emit({
        "ok": True,
        "configured": False,
        "profile_path": str(prof_path),
        "smartphone_android": cfg,
        "onboarding_hint": (
            "Nessuno smartphone Android inizializzato nel profilo. "
            "Se l'utente desidera collegarlo, segui Skills/SKILL_ANDROID_COWORKING.md (cavo USB 5-10s + enable-tcpip)."
        ),
    }, as_json=args.json)


def cmd_profile_sync(args: argparse.Namespace) -> None:
    """Tier 1: legge il dispositivo connesso e forza l'aggiornamento nel profilo utente."""
    adb, serial, transport = require_ready(args)
    user_root = getattr(args, "user_root", None)
    _, prof_cfg = _load_profile_android_cfg(user_root)
    ident = _probe_device_identity(adb, serial)
    gw = detect_wifi_gateway()
    port_hint = (prof_cfg or {}).get("tcpip_port") if isinstance(prof_cfg, dict) else None
    mode, port_val = _infer_connection_mode(serial, transport, tcpip_port=port_hint, gw_ip=gw)
    sync_res = _sync_profile_android(
        user_root=user_root,
        no_profile_sync=False,
        force=True,
        usb_serial=serial if transport == "usb" else None,
        transport=transport,
        connection_mode=mode,
        tcpip_port=port_val,
        last_endpoint=serial if transport == "wireless" else None,
        notes=getattr(args, "notes", None),
        best_effort=False,
        **ident,
    )
    if not sync_res.get("synced"):
        fail(
            "profile_sync_failed",
            f"Impossibile sincronizzare il profilo ({sync_res.get('skipped', 'unknown')}).",
            as_json=args.json,
        )
    emit({
        "ok": True,
        "serial": serial,
        "transport": transport,
        "profile_sync": sync_res,
    }, as_json=args.json)


def cmd_profile_forget(args: argparse.Namespace) -> None:
    """Tier 1: rimuove la sezione smartphone_android dal profilo utente e pulisce la cache locale."""
    eff_root = _resolve_effective_user_root(getattr(args, "user_root", None))
    prof_path = wp.get_profilo_azienda_json(user_root=eff_root, engine_root=_ENGINE_ROOT)
    md_path = wp.get_profilo_azienda_md(user_root=eff_root, engine_root=_ENGINE_ROOT)
    removed = False
    if prof_path.is_file():
        qm = _load_quickboot_module()
        res = qm.remove_android_device(profile_path=prof_path, md_path=md_path, user_root=eff_root)
        removed = bool(res.get("removed"))
    cache_cleared = False
    if not getattr(args, "keep_cache", False) and STATE_CACHE_FILE.is_file():
        try:
            STATE_CACHE_FILE.unlink()
            cache_cleared = True
        except OSError:
            cache_cleared = False
    emit({
        "ok": True,
        "removed": removed,
        "cache_cleared": cache_cleared,
        "profile_path": str(prof_path),
    }, as_json=args.json)


def cmd_health_check(args: argparse.Namespace) -> None:
    adb, serial, transport = require_ready(args)
    report: dict[str, Any] = {"ok": True, "serial": serial, "transport": transport}

    info_raw = shell_cmd(
        adb,
        serial,
        "echo MFG=$(getprop ro.product.manufacturer); "
        "echo MODEL=$(getprop ro.product.model); "
        "echo ANDROID=$(getprop ro.build.version.release); "
        "echo PATCH=$(getprop ro.build.version.security_patch); "
        "echo UPTIME=$(uptime -p 2>/dev/null || uptime)",
    )
    info = {}
    for line in info_raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip().lower()] = v.strip()
    report["info"] = info

    report["wakefulness"] = shell_cmd(adb, serial, "dumpsys power | grep -m1 'mWakefulness='")
    batt_raw = shell_cmd(adb, serial, "dumpsys battery | head -n 25")
    batt: dict[str, Any] = {}
    for line in batt_raw.splitlines():
        m = re.match(r"\s*([a-zA-Z ]+):\s*(.+)", line)
        if m:
            k = m.group(1).strip().lower().replace(" ", "_")
            if k in ("level", "status", "temperature", "voltage", "health", "ac_powered", "usb_powered"):
                batt[k] = m.group(2).strip()
    if batt.get("temperature", "").isdigit():
        batt["temperature_c"] = round(int(batt["temperature"]) / 10.0, 1)
    report["battery"] = batt

    report["storage_df"] = shell_cmd(adb, serial, "df -h /sdcard")
    du_out = shell_cmd(adb, serial, "du -sk /sdcard/* 2>/dev/null; du -sk /sdcard/Android/media/com.whatsapp 2>/dev/null", timeout=25)
    folders = []
    for line in du_out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[0].strip().isdigit():
            folders.append((int(parts[0].strip()), parts[1].strip()))
    folders.sort(reverse=True)
    report["storage_top"] = [{"path": p, "mb": round(kb / 1024.0, 1), "gb": round(kb / (1024.0 * 1024.0), 2)} for kb, p in folders[:12]]

    mem_raw = shell_cmd(adb, serial, "grep -E '^(MemTotal|MemAvailable|SwapTotal|SwapFree):' /proc/meminfo")
    mem = {}
    for line in mem_raw.splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            mem[m.group(1) + "_mb"] = round(int(m.group(2)) / 1024.0, 1)
    report["ram"] = mem

    ps_raw = shell_cmd(adb, serial, "ps -A -o RSS,NAME 2>/dev/null | sort -rn | head -n 10")
    procs = []
    for line in ps_raw.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            procs.append({"name": parts[1], "rss_mb": round(int(parts[0]) / 1024.0, 1)})
    report["top_ram_procs"] = procs

    pkg_all = [p.replace("package:", "").strip() for p in shell_cmd(adb, serial, "pm list packages").splitlines() if p.startswith("package:")]
    pkg_user = [p for p in shell_cmd(adb, serial, "pm list packages -3").splitlines() if p.startswith("package:")]
    pkg_sys = [p for p in shell_cmd(adb, serial, "pm list packages -s").splitlines() if p.startswith("package:")]
    pkg_dis = [p for p in shell_cmd(adb, serial, "pm list packages -d").splitlines() if p.startswith("package:")]
    bloat_hits = sorted(p for p in pkg_all if any(kw in p.lower() for kw in BLOAT_KEYWORDS))
    report["packages"] = {
        "total": len(pkg_all),
        "user": len(pkg_user),
        "system": len(pkg_sys),
        "disabled": len(pkg_dis),
        "partner_bloat_hits": bloat_hits,
    }

    settings_keys = [
        ("global", "private_dns_mode"),
        ("global", "private_dns_specifier"),
        ("global", "window_animation_scale"),
        ("global", "transition_animation_scale"),
        ("global", "animator_duration_scale"),
        ("system", "screen_off_timeout"),
        ("secure", "ui_night_mode"),
    ]
    st_raw = shell_cmd(adb, serial, "; ".join(f"echo {ns}.{k}=$(settings get {ns} {k})" for ns, k in settings_keys))
    settings = {}
    for line in st_raw.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            settings[k.strip()] = v.strip()
    report["settings"] = settings

    notif_raw = shell_cmd(adb, serial, "dumpsys notification | grep 'pkg=' | head -n 120")
    notif_pkgs = [p for p in re.findall(r"pkg=([a-zA-Z0-9._]+)", notif_raw) if p != "String"]
    report["notifications_by_pkg"] = Counter(notif_pkgs).most_common(10)

    emit(report, as_json=args.json)


def cmd_packages(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    flt = args.filter
    flag = {"user": " -3", "system": " -s", "disabled": " -d"}.get(flt, "")
    raw = shell_cmd(adb, serial, f"pm list packages{flag}")
    pkgs = sorted(p.replace("package:", "").strip() for p in raw.splitlines() if p.startswith("package:"))
    if flt == "bloat":
        pkgs = [p for p in pkgs if any(kw in p.lower() for kw in BLOAT_KEYWORDS)]
    emit({"ok": True, "filter": flt, "count": len(pkgs), "packages": pkgs}, as_json=args.json)


def cmd_settings_get(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    val = shell_cmd(adb, serial, f"settings get {args.namespace} {quote_sh(args.key)}")
    emit({"ok": True, "namespace": args.namespace, "key": args.key, "value": val}, as_json=args.json)


def cmd_settings_put(args: argparse.Namespace) -> None:
    if not args.confirm:
        fail("confirmation_required", "settings-put è un'operazione Tier 2 (CONFIRM_REQUIRED).", "Ripeti con --confirm solo dopo conferma esplicita dell'utente.", as_json=args.json, exit_code=2)
    adb, serial, _ = require_ready(args)
    shell_cmd(adb, serial, f"settings put {args.namespace} {quote_sh(args.key)} {quote_sh(args.value)}")
    new_val = shell_cmd(adb, serial, f"settings get {args.namespace} {quote_sh(args.key)}")
    emit({"ok": True, "namespace": args.namespace, "key": args.key, "value": new_val}, as_json=args.json)


def cmd_pkg_uninstall_user(args: argparse.Namespace) -> None:
    if not args.confirm:
        fail("confirmation_required", "pkg-uninstall-user è un'operazione Tier 2 (CONFIRM_REQUIRED).", "Ripeti con --confirm solo dopo conferma esplicita dell'utente.", as_json=args.json, exit_code=2)
    adb, serial, _ = require_ready(args)
    out = shell_cmd(adb, serial, f"pm uninstall -k --user 0 {quote_sh(args.package)}")
    emit({"ok": "success" in out.lower(), "package": args.package, "output": out, "restore_cmd": f"python tools/android_bridge.py pkg-restore --package {args.package}"}, as_json=args.json)


def cmd_pkg_restore(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    out = shell_cmd(adb, serial, f"cmd package install-existing {quote_sh(args.package)}")
    emit({"ok": "installed" in out.lower() or "success" in out.lower(), "package": args.package, "output": out}, as_json=args.json)


def cmd_fs_ls(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    out = shell_cmd(adb, serial, f"ls -lht {quote_sh(args.path)} 2>&1 | head -n {int(args.limit) + 1}")
    emit({"ok": True, "path": args.path, "listing": out.splitlines()}, as_json=args.json)


def cmd_fs_du(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    p = args.path.rstrip("/")
    out = shell_cmd(adb, serial, f"du -sk {quote_sh(p)}/* 2>/dev/null", timeout=25)
    items = []
    for line in out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[0].strip().isdigit():
            kb = int(parts[0].strip())
            items.append({"path": parts[1].strip(), "mb": round(kb / 1024.0, 1), "gb": round(kb / (1024.0 * 1024.0), 2)})
    items.sort(key=lambda x: x["mb"], reverse=True)
    emit({"ok": True, "path": args.path, "items": items[: int(args.top)]}, as_json=args.json)


def cmd_fs_rm(args: argparse.Namespace) -> None:
    blocked, reason = is_protected_or_invalid_rm_path(args.remote)
    if blocked:
        fail("protected_path", reason, as_json=args.json, exit_code=2)
    if not args.confirm:
        fail("confirmation_required", "fs-rm è un'operazione distruttiva Tier 2 (CONFIRM_REQUIRED).", "Ripeti con --confirm solo dopo conferma esplicita dell'utente.", as_json=args.json, exit_code=2)
    adb, serial, _ = require_ready(args)
    out = shell_cmd(adb, serial, f"rm -rf {quote_sh(args.remote)} && echo DELETED_OK")
    emit({"ok": "DELETED_OK" in out, "remote": args.remote, "output": out}, as_json=args.json)


def _list_media_items(adb: Path, serial: str, source: str, exts: list[str], limit: int) -> list[dict[str, Any]]:
    dirs = []
    if source == "all":
        for v in MEDIA_SOURCES.values():
            dirs.extend(v)
    else:
        dirs = MEDIA_SOURCES.get(source, [])
    ext_set = {e.lower().lstrip(".") for e in exts if e.strip()}
    items: list[dict[str, Any]] = []
    for d in dirs:
        raw = shell_cmd(adb, serial, f"stat -c '%Y|%s|%n' {quote_sh(d)}/* 2>/dev/null || true", timeout=15)
        for line in raw.splitlines():
            parts = line.split("|", 2)
            if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
                continue
            mtime, size_b, fpath = int(parts[0]), int(parts[1]), parts[2].strip()
            ext = Path(fpath).suffix.lower().lstrip(".")
            if ext_set and ext not in ext_set:
                continue
            items.append({
                "path": fpath,
                "name": os.path.basename(fpath),
                "size_bytes": size_b,
                "size_mb": round(size_b / (1024.0 * 1024.0), 2),
                "mtime": mtime,
                "mtime_human": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
            })
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items[:limit]


def cmd_list_media(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    exts = [e for e in (args.ext or "").split(",") if e.strip()]
    items = _list_media_items(adb, serial, args.source, exts, int(args.limit))
    emit({"ok": True, "source": args.source, "count": len(items), "items": items}, as_json=args.json)


def _do_pull(adb: Path, serial: str, remote: str, local_path: Path) -> dict[str, Any]:
    local_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    res = adb_run(adb, ["-s", serial, "pull", remote, str(local_path)], timeout=180)
    elapsed = round(time.perf_counter() - t0, 2)
    if res.returncode != 0 or not local_path.is_file():
        fail("pull_failed", f"Download fallito: {(res.stdout or res.stderr or '').strip()}", as_json=True)
    size_b = local_path.stat().st_size
    size_mb = round(size_b / (1024.0 * 1024.0), 2)
    speed = round(size_mb / elapsed, 2) if elapsed > 0 else 0.0
    return {
        "ok": True,
        "remote": remote,
        "local": str(local_path),
        "size_bytes": size_b,
        "size_mb": size_mb,
        "elapsed_sec": elapsed,
        "mb_per_sec": speed,
    }


def cmd_pull(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    result = _do_pull(adb, serial, args.remote, Path(args.local))
    emit(result, as_json=args.json)


def cmd_pull_latest(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    exts = [e for e in (args.ext or "mp4").split(",") if e.strip()]
    items = _list_media_items(adb, serial, args.source, exts, 1)
    if not items:
        fail("not_found", f"Nessun file trovato in '{args.source}' con estensione {exts}.", as_json=args.json)
    latest = items[0]
    dest = Path(args.dest_dir) / latest["name"]
    result = _do_pull(adb, serial, latest["path"], dest)
    emit(result, as_json=args.json)


def _do_push(adb: Path, serial: str, local_path: Path, remote: str) -> dict[str, Any]:
    if not local_path.is_file():
        fail("local_not_found", f"File locale non trovato: {local_path}", as_json=True)
    remote_dir = os.path.dirname(remote.replace("\\", "/"))
    if remote_dir:
        shell_cmd(adb, serial, f"mkdir -p {quote_sh(remote_dir)}")
    t0 = time.perf_counter()
    res = adb_run(adb, ["-s", serial, "push", str(local_path), remote], timeout=180)
    elapsed = round(time.perf_counter() - t0, 2)
    if res.returncode != 0:
        fail("push_failed", f"Upload fallito: {(res.stdout or res.stderr or '').strip()}", as_json=True)
    size_b = local_path.stat().st_size
    size_mb = round(size_b / (1024.0 * 1024.0), 2)
    speed = round(size_mb / elapsed, 2) if elapsed > 0 else 0.0
    return {
        "ok": True,
        "local": str(local_path),
        "remote": remote,
        "size_bytes": size_b,
        "size_mb": size_mb,
        "elapsed_sec": elapsed,
        "mb_per_sec": speed,
    }


def cmd_push(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    emit(_do_push(adb, serial, Path(args.local), args.remote), as_json=args.json)


def cmd_push_gallery(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    local_path = Path(args.local)
    album = re.sub(r"[^a-zA-Z0-9_\- ]", "", args.album or "BackOffice").strip() or "BackOffice"
    remote = f"/sdcard/DCIM/{album}/{local_path.name}"
    result = _do_push(adb, serial, local_path, remote)

    # Trigger Android MediaStore indexing
    scan_cmd = (
        f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {quote_sh('file://' + remote)}; "
        "content call --uri content://media/external --method scan_volume --arg external_primary"
    )
    shell_cmd(adb, serial, scan_cmd, timeout=20)
    time.sleep(1.5)

    ext = local_path.suffix.lower().lstrip(".")
    media_uri = "content://media/external/video/media" if ext in ("mp4", "mov", "mkv", "webm", "avi") else "content://media/external/images/media"
    q_out = shell_cmd(adb, serial, f"content query --uri {media_uri} --projection _display_name:relative_path:_size", timeout=15)
    indexed = any(local_path.name in line for line in q_out.splitlines())
    result["album"] = album
    result["mediastore_indexed"] = indexed
    emit(result, as_json=args.json)


def cmd_share_media(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    mime = args.mime or ("video/mp4" if args.remote.lower().endswith(".mp4") else "image/*")
    pkg_arg = f" -p {quote_sh(args.package)}" if args.package else ""
    cmd = f"am start -a android.intent.action.SEND -t {quote_sh(mime)} --eu android.intent.extra.STREAM {quote_sh('file://' + args.remote)}{pkg_arg}"
    out = shell_cmd(adb, serial, cmd)
    emit({"ok": "error" not in out.lower(), "remote": args.remote, "mime": mime, "output": out}, as_json=args.json)


def cmd_open_url(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    out = shell_cmd(adb, serial, f"am start -a android.intent.action.VIEW -d {quote_sh(args.url)}")
    emit({"ok": "error" not in out.lower(), "url": args.url, "output": out}, as_json=args.json)


def cmd_screenshot(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    res = adb_run(adb, ["-s", serial, "exec-out", "screencap", "-p"], timeout=20, binary=True)
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    png = res.stdout or b""
    valid = png.startswith(b"\x89PNG\r\n\x1a\n")
    if not valid:
        fail("screencap_failed", "Lo stream ricevuto non è un PNG valido.", as_json=args.json)
    out_path.write_bytes(png)
    w = int.from_bytes(png[16:20], "big") if len(png) > 24 else 0
    h = int.from_bytes(png[20:24], "big") if len(png) > 24 else 0
    mean_luma = None
    flag_secure = False
    try:
        from PIL import Image
        import numpy as np
        arr = np.array(Image.open(out_path).convert("L"))
        mean_luma = round(float(arr.mean()), 2)
        flag_secure = mean_luma < 1.0
    except Exception:
        pass
    emit({
        "ok": True,
        "path": str(out_path),
        "ms": ms,
        "size_kb": round(len(png) / 1024.0, 1),
        "width": w,
        "height": h,
        "mean_luma": mean_luma,
        "flag_secure_suspected": flag_secure,
    }, as_json=args.json)


def cmd_ui_dump(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    t0 = time.perf_counter()
    ui_cmd = "uiautomator dump /data/local/tmp/ui_dump.xml >/dev/null 2>&1 && cat /data/local/tmp/ui_dump.xml; rm -f /data/local/tmp/ui_dump.xml"
    res = adb_run(adb, ["-s", serial, "shell", ui_cmd], timeout=20)
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    xml_text = (res.stdout or "").strip()
    if "<hierarchy" not in xml_text:
        fail("ui_dump_failed", "uiautomator dump non ha restituito XML valido (possibile schermata con animazione continua).", as_json=args.json)
    s_idx = xml_text.find("<?xml")
    if s_idx == -1:
        s_idx = xml_text.find("<hierarchy")
    root = ET.fromstring(xml_text[s_idx:])
    nodes = list(root.iter("node"))
    clickable = [n for n in nodes if n.attrib.get("clickable") == "true"]
    out_nodes = []
    for n in nodes:
        txt = n.attrib.get("text", "")
        desc = n.attrib.get("content-desc", "")
        is_click = n.attrib.get("clickable") == "true"
        if not (txt or desc or is_click):
            continue
        bounds = n.attrib.get("bounds", "")
        out_nodes.append({
            "class": n.attrib.get("class", "").split(".")[-1],
            "text": txt[:80],
            "desc": desc[:80],
            "res_id": n.attrib.get("resource-id", "").split("/")[-1],
            "clickable": is_click,
            "bounds": bounds,
            "center": parse_bounds_center(bounds),
        })
        if len(out_nodes) >= int(args.max_nodes):
            break
    focus = shell_cmd(adb, serial, "dumpsys window | grep -m1 'mCurrentFocus=' | sed 's/^ *//'")
    emit({
        "ok": True,
        "ms": ms,
        "focus": focus,
        "total_nodes": len(nodes),
        "clickable_nodes": len(clickable),
        "returned_nodes": len(out_nodes),
        "nodes": out_nodes,
    }, as_json=args.json)


def cmd_input(args: argparse.Namespace) -> None:
    adb, serial, _ = require_ready(args)
    if args.action == "tap":
        if args.x is None or args.y is None:
            fail("missing_args", "tap richiede --x e --y.", as_json=args.json)
        shell_cmd(adb, serial, f"input tap {int(args.x)} {int(args.y)}")
        emit({"ok": True, "action": "tap", "x": int(args.x), "y": int(args.y)}, as_json=args.json)
    elif args.action == "swipe":
        if None in (args.x, args.y, args.x2, args.y2):
            fail("missing_args", "swipe richiede --x --y --x2 --y2.", as_json=args.json)
        shell_cmd(adb, serial, f"input swipe {int(args.x)} {int(args.y)} {int(args.x2)} {int(args.y2)} {int(args.ms)}")
        emit({"ok": True, "action": "swipe", "from": [int(args.x), int(args.y)], "to": [int(args.x2), int(args.y2)], "ms": int(args.ms)}, as_json=args.json)
    elif args.action == "keyevent":
        if not args.key:
            fail("missing_args", "keyevent richiede --key.", as_json=args.json)
        shell_cmd(adb, serial, f"input keyevent {quote_sh(args.key)}")
        emit({"ok": True, "action": "keyevent", "key": args.key}, as_json=args.json)


def cmd_install_apk(args: argparse.Namespace) -> None:
    if not args.confirm:
        fail("confirmation_required", "install-apk è un'operazione Tier 2 (CONFIRM_REQUIRED).", "Ripeti con --confirm solo dopo conferma esplicita dell'utente.", as_json=args.json, exit_code=2)
    apk = Path(args.apk)
    if not apk.is_file():
        fail("apk_not_found", f"APK non trovato: {apk}", as_json=args.json)
    adb, serial, _ = require_ready(args)
    res = adb_run(adb, ["-s", serial, "install", "-r", str(apk)], timeout=120)
    out = ((res.stdout or "") + " " + (res.stderr or "")).strip()
    emit({"ok": "success" in out.lower(), "apk": str(apk), "output": out}, as_json=args.json)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--serial", default=argparse.SUPPRESS, help="Seriale USB o IP:porta esplicito")
    common.add_argument("--user-root", default=argparse.SUPPRESS, help="Override cartella utente (<USER_ROOT>)")
    common.add_argument("--no-profile-sync", action="store_true", default=argparse.SUPPRESS, help="Disabilita auto-sync su profilo_azienda.json")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output JSON (default)")

    p = argparse.ArgumentParser(description="Back-Office Android Bridge (ADB)")
    p.add_argument("--serial", default=None, help="Seriale USB o IP:porta esplicito")
    p.add_argument("--user-root", default=None, help="Override cartella utente (<USER_ROOT>)")
    p.add_argument("--no-profile-sync", action="store_true", default=False, help="Disabilita auto-sync su profilo_azienda.json")
    p.add_argument("--json", action="store_true", default=True, help="Output JSON (default)")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("profile-status", parents=[common])
    sp.set_defaults(func=cmd_profile_status)

    sp = sub.add_parser("profile-sync", parents=[common])
    sp.add_argument("--notes", default=None)
    sp.set_defaults(func=cmd_profile_sync)

    sp = sub.add_parser("profile-forget", parents=[common])
    sp.add_argument("--keep-cache", action="store_true")
    sp.set_defaults(func=cmd_profile_forget)

    sp = sub.add_parser("ensure-adb", parents=[common])
    sp.set_defaults(func=cmd_ensure_adb)

    sp = sub.add_parser("connect", parents=[common])
    sp.add_argument("--host", default=None)
    sp.set_defaults(func=cmd_connect)

    sp = sub.add_parser("enable-tcpip", parents=[common])
    sp.add_argument("--port", type=int, default=5555)
    sp.set_defaults(func=cmd_enable_tcpip)

    sp = sub.add_parser("status", parents=[common])
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("health-check", parents=[common])
    sp.set_defaults(func=cmd_health_check)

    sp = sub.add_parser("packages", parents=[common])
    sp.add_argument("--filter", choices=["all", "user", "system", "disabled", "bloat"], default="all")
    sp.set_defaults(func=cmd_packages)

    sp = sub.add_parser("settings-get", parents=[common])
    sp.add_argument("--namespace", choices=["system", "secure", "global"], required=True)
    sp.add_argument("--key", required=True)
    sp.set_defaults(func=cmd_settings_get)

    sp = sub.add_parser("settings-put", parents=[common])
    sp.add_argument("--namespace", choices=["system", "secure", "global"], required=True)
    sp.add_argument("--key", required=True)
    sp.add_argument("--value", required=True)
    sp.add_argument("--confirm", action="store_true")
    sp.set_defaults(func=cmd_settings_put)

    sp = sub.add_parser("pkg-uninstall-user", parents=[common])
    sp.add_argument("--package", required=True)
    sp.add_argument("--confirm", action="store_true")
    sp.set_defaults(func=cmd_pkg_uninstall_user)

    sp = sub.add_parser("pkg-restore", parents=[common])
    sp.add_argument("--package", required=True)
    sp.set_defaults(func=cmd_pkg_restore)

    sp = sub.add_parser("fs-ls", parents=[common])
    sp.add_argument("--path", default="/sdcard")
    sp.add_argument("--limit", type=int, default=50)
    sp.set_defaults(func=cmd_fs_ls)

    sp = sub.add_parser("fs-du", parents=[common])
    sp.add_argument("--path", default="/sdcard")
    sp.add_argument("--top", type=int, default=15)
    sp.set_defaults(func=cmd_fs_du)

    sp = sub.add_parser("fs-rm", parents=[common])
    sp.add_argument("--remote", required=True)
    sp.add_argument("--confirm", action="store_true")
    sp.set_defaults(func=cmd_fs_rm)

    sp = sub.add_parser("list-media", parents=[common])
    sp.add_argument("--source", choices=["camera", "whatsapp", "downloads", "backoffice", "all"], default="camera")
    sp.add_argument("--ext", default="")
    sp.add_argument("--limit", type=int, default=20)
    sp.set_defaults(func=cmd_list_media)

    sp = sub.add_parser("pull", parents=[common])
    sp.add_argument("--remote", required=True)
    sp.add_argument("--local", required=True)
    sp.set_defaults(func=cmd_pull)

    sp = sub.add_parser("pull-latest", parents=[common])
    sp.add_argument("--source", choices=["camera", "whatsapp", "downloads", "backoffice"], default="camera")
    sp.add_argument("--ext", default="mp4")
    sp.add_argument("--dest-dir", required=True)
    sp.set_defaults(func=cmd_pull_latest)

    sp = sub.add_parser("push", parents=[common])
    sp.add_argument("--local", required=True)
    sp.add_argument("--remote", required=True)
    sp.set_defaults(func=cmd_push)

    sp = sub.add_parser("push-gallery", parents=[common])
    sp.add_argument("--local", required=True)
    sp.add_argument("--album", default="BackOffice")
    sp.set_defaults(func=cmd_push_gallery)

    sp = sub.add_parser("share-media", parents=[common])
    sp.add_argument("--remote", required=True)
    sp.add_argument("--mime", default="")
    sp.add_argument("--package", default="")
    sp.set_defaults(func=cmd_share_media)

    sp = sub.add_parser("open-url", parents=[common])
    sp.add_argument("--url", required=True)
    sp.set_defaults(func=cmd_open_url)

    sp = sub.add_parser("screenshot", parents=[common])
    sp.add_argument("--out", required=True)
    sp.set_defaults(func=cmd_screenshot)

    sp = sub.add_parser("ui-dump", parents=[common])
    sp.add_argument("--max-nodes", type=int, default=40)
    sp.set_defaults(func=cmd_ui_dump)

    sp = sub.add_parser("input", parents=[common])
    sp.add_argument("--action", choices=["tap", "swipe", "keyevent"], required=True)
    sp.add_argument("--x", type=int, default=None)
    sp.add_argument("--y", type=int, default=None)
    sp.add_argument("--x2", type=int, default=None)
    sp.add_argument("--y2", type=int, default=None)
    sp.add_argument("--ms", type=int, default=300)
    sp.add_argument("--key", default=None)
    sp.set_defaults(func=cmd_input)

    sp = sub.add_parser("install-apk", parents=[common])
    sp.add_argument("--apk", required=True)
    sp.add_argument("--confirm", action="store_true")
    sp.set_defaults(func=cmd_install_apk)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
