#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SYS-008 — verify_and_complete_setup.py
--------------------------------------
Audit read-only e auto-riparazione idempotente dell'installazione Back-Office Agents
su un PC Windows (eseguibile direttamente dall'agente Antigravity senza dipendenze esterne).

Subcomandi:
  - audit  [--base-dir ...] [--slug ...] [--json]
  - repair [--base-dir ...] [--slug ...] [--dry-run] [--json]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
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

SCRIPT_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = SCRIPT_DIR.parent.parent.parent
SETUP_SCRIPT = ENGINE_ROOT / "tools" / "setup_backoffice_env.py"


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _run_cmd(cmd: List[str], cwd: Optional[Path] = None, timeout: int = 60) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


def _run_ps(script: str, timeout: int = 30) -> Tuple[int, str, str]:
    return _run_cmd(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        timeout=timeout,
    )


def _first_existing(candidates: List[Path]) -> Optional[str]:
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            pass
    return None


def _resolve_real_python() -> Optional[str]:
    exe = Path(sys.executable).resolve()
    if "microsoft\\windowsapps" not in str(exe).lower() and exe.is_file():
        return str(exe)
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog_files = Path(os.environ.get("ProgramFiles", ""))
    cands: List[Path] = []
    for ver in ("Python312", "Python313", "Python311", "Python310"):
        cands.append(local_app / "Programs" / "Python" / ver / "python.exe")
        cands.append(prog_files / ver / "python.exe")
    return _first_existing(cands)


def _find_windowsapps_python_stubs() -> List[Path]:
    if sys.platform != "win32":
        return []
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return []
    wa_dir = Path(local_app) / "Microsoft" / "WindowsApps"
    stubs: List[Path] = []
    for name in ("python.exe", "python3.exe"):
        cand = wa_dir / name
        try:
            st = os.lstat(cand)
            if st.st_size == 0:
                stubs.append(cand)
        except OSError:
            pass
    return stubs


def _get_user_env_var(name: str) -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val or "").strip()
    except OSError:
        return ""


def _resolve_node_npm() -> Tuple[Optional[str], Optional[str]]:
    prog_files = Path(os.environ.get("ProgramFiles", ""))
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    nvm = os.environ.get("NVM_SYMLINK", "")
    node_cands = [prog_files / "nodejs" / "node.exe", local_app / "Programs" / "nodejs" / "node.exe"]
    if nvm:
        node_cands.append(Path(nvm) / "node.exe")
    node = _first_existing(node_cands) or shutil.which("node.exe") or shutil.which("node")
    npm = None
    if node:
        sib = Path(node).parent / "npm.cmd"
        if sib.is_file():
            npm = str(sib)
    if not npm:
        npm = (
            _first_existing([prog_files / "nodejs" / "npm.cmd", local_app / "Programs" / "nodejs" / "npm.cmd"])
            or shutil.which("npm.cmd")
            or shutil.which("npm")
        )
    return node, npm


def _resolve_gdrive() -> Optional[str]:
    prog_files = os.environ.get("ProgramFiles", "")
    if not prog_files:
        return None
    root = Path(prog_files) / "Google" / "Drive File Stream"
    if not root.is_dir():
        return None
    for child in sorted(root.iterdir(), reverse=True):
        if child.is_dir():
            exe = child / "GoogleDriveFS.exe"
            if exe.is_file():
                return str(exe)
    lb = root / "launch.bat"
    return str(lb) if lb.is_file() else None


def _check_sidecar_3016() -> bool:
    try:
        req = urllib.request.Request("http://127.0.0.1:3016/api/list-docs")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def _check_scheduled_task(task_name: str) -> bool:
    if sys.platform != "win32":
        return False
    rc, out, _ = _run_ps(
        f"$t = Get-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue; "
        "if ($null -ne $t) { Write-Output 'YES' } else { Write-Output 'NO' }",
        timeout=12,
    )
    return rc == 0 and "YES" in out


def _resolve_real_pythonw() -> Optional[str]:
    py = _resolve_real_python()
    if py:
        sib = Path(py).with_name("pythonw.exe")
        if sib.is_file() and "microsoft\\windowsapps" not in str(sib).lower():
            return str(sib)
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog_files = Path(os.environ.get("ProgramFiles", ""))
    cands: List[Path] = []
    for ver in ("Python312", "Python313", "Python311", "Python310"):
        cands.append(local_app / "Programs" / "Python" / ver / "pythonw.exe")
        cands.append(prog_files / ver / "pythonw.exe")
    return _first_existing(cands)


def _find_windowsapps_python_stubs() -> List[Path]:
    if sys.platform != "win32":
        return []
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return []
    wa_dir = Path(local_app) / "Microsoft" / "WindowsApps"
    stubs: List[Path] = []
    for name in ("python.exe", "python3.exe"):
        cand = wa_dir / name
        try:
            st = os.lstat(cand)
            if st.st_size == 0:
                stubs.append(cand)
        except OSError:
            pass
    return stubs


def _get_user_env_var(name: str) -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val or "").strip()
    except OSError:
        return ""


def _check_word_server_task() -> bool:
    if sys.platform != "win32":
        return False
    rc, out, _ = _run_ps(
        "$t = Get-ScheduledTask -TaskName 'AntigravityWordServer' -ErrorAction SilentlyContinue; "
        "if ($null -eq $t -or $t.Actions.Count -eq 0) { Write-Output 'NO' } else { "
        "$cmd = ([string]$t.Actions[0].Execute + ' ' + [string]$t.Actions[0].Arguments).ToLowerInvariant(); "
        "if ($cmd -match 'wscript|\\.vbs') { Write-Output 'LEGACY_VBS' } else { Write-Output 'YES' } }",
        timeout=12,
    )
    return rc == 0 and out.strip() == "YES"


def _check_antigravity_tray_shortcut(shortcut_path: Path) -> bool:
    if not _safe_is_file(shortcut_path):
        return False
    if sys.platform != "win32":
        return True
    p_esc = str(shortcut_path).replace("'", "''")
    rc, out, _ = _run_ps(
        f"$p = '{p_esc}'; "
        "if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { Write-Output 'NO' } else { "
        "$w = New-Object -ComObject WScript.Shell; $sc = $w.CreateShortcut($p); "
        "$cmd = ([string]$sc.TargetPath + ' ' + [string]$sc.Arguments).ToLowerInvariant(); "
        "if ($cmd -match 'wscript|\\.vbs') { Write-Output 'LEGACY_VBS' } else { Write-Output 'YES' } }",
        timeout=12,
    )
    return rc == 0 and out.strip() == "YES"


def _get_windows_build() -> int:
    if sys.platform != "win32":
        return 0
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            raw, _ = winreg.QueryValueEx(key, "CurrentBuildNumber")
            parsed = int(str(raw).strip())
            if parsed > 0:
                return parsed
    except Exception:
        pass
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def _is_windows_11() -> bool:
    return _get_windows_build() >= 22000


def _check_dev_mode_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AllowDevelopmentWithoutDevLicense")
            return int(val) == 1
    except Exception:
        return False


def _check_win10_context_menu() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        required_keys = (
            r"Software\Classes\SystemFileAssociations\.docx\shell\ApriloInAntigravity\command",
            r"Software\Classes\SystemFileAssociations\.xlsx\shell\ApriloInAntigravity\command",
            r"Software\Classes\*\shell\AllegaInChatAntigravity\command",
        )
        for subkey in required_keys:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey):
                pass
        return True
    except Exception:
        return False


def _check_win11_context_menu() -> bool:
    if sys.platform != "win32":
        return False
    rc, out, _ = _run_ps(
        "$r = 'HKCU:\\Software\\Classes\\Local Settings\\Software\\Microsoft\\Windows\\CurrentVersion\\AppModel\\Repository\\Packages'; "
        "if (Test-Path -LiteralPath $r) { "
        "$items = @(Get-ChildItem -LiteralPath $r -ErrorAction SilentlyContinue); "
        "$hasChat = ($items | Where-Object { $_.PSChildName -like 'Antigravity.BackOfficeContextMenu*' } | Select-Object -First 1) -ne $null; "
        "$hasPrev = ($items | Where-Object { $_.PSChildName -like 'Antigravity.BackOfficePreviewMenu*' } | Select-Object -First 1) -ne $null; "
        "if ($hasChat -and $hasPrev) { Write-Output 'YES' } else { Write-Output 'NO' } "
        "} else { Write-Output 'NO' }",
        timeout=12,
    )
    return rc == 0 and "YES" in out


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _check_antigravity_run_in_bg() -> bool:
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return False
    p = Path(appdata) / "Antigravity" / "app_storage.json"
    if not _safe_is_file(p):
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        val = data.get("runInBackground")
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() == "true"
    except Exception:
        return False


def _check_chrome_devtools_mcp() -> bool:
    p = Path.home() / ".gemini" / "config" / "mcp_config.json"
    if not _safe_is_file(p):
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            return False
        entry = servers.get("chrome-devtools-mcp")
        if not isinstance(entry, dict):
            return False
        args = entry.get("args") or []
        joined = " ".join(str(a) for a in args) if isinstance(args, list) else str(args)
        return ("127.0.0.1:9223" in joined) or ("chrome-devtools-mcp" in joined)
    except Exception:
        return False


def _check_google_oauth() -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "client_secret_present": False,
        "client_secret_path": "",
        "gdocs_sheets_token_present": False,
        "gdocs_sheets_scopes_ok": False,
        "gdocs_sheets_missing_scopes": [],
        "gcalendar_token_present": False,
        "gcp_oauth_complete": False,
    }
    try:
        if str(ENGINE_ROOT) not in sys.path:
            sys.path.insert(0, str(ENGINE_ROOT))
        from tools.workspace_paths import resolve_oauth_file  # type: ignore

        cs = resolve_oauth_file("client_secret.json", engine_root=ENGINE_ROOT, for_write=False)
        cs_ok = cs.is_file() or (ENGINE_ROOT / "client_secret.json").is_file()
        out["client_secret_present"] = cs_ok
        out["client_secret_path"] = str(cs)

        req = ("documents", "spreadsheets", "drive")
        tok = resolve_oauth_file("token.json", engine_root=ENGINE_ROOT, for_write=False)
        p_docs = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gdocs" / "token.json"
        p_sheets = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gsheets" / "token.json"
        tok_p = tok if tok.is_file() else (p_docs if p_docs.is_file() else (p_sheets if p_sheets.is_file() else None))
        if tok_p is not None:
            out["gdocs_sheets_token_present"] = True
            try:
                data = json.loads(tok_p.read_text(encoding="utf-8", errors="replace"))
                sc = data.get("scopes") or data.get("scope") or []
                sc_txt = " ".join(str(x) for x in sc) if isinstance(sc, list) else str(sc)
                missing = [s for s in req if s not in sc_txt]
                out["gdocs_sheets_missing_scopes"] = missing
                out["gdocs_sheets_scopes_ok"] = len(missing) == 0
            except Exception:
                out["gdocs_sheets_missing_scopes"] = list(req)
                out["gdocs_sheets_scopes_ok"] = False

        cal = resolve_oauth_file("calendar_token.json", engine_root=ENGINE_ROOT, for_write=False)
        p_cal = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "gcalendar" / "token.json"
        out["gcalendar_token_present"] = cal.is_file() or p_cal.is_file()
        out["gcp_oauth_complete"] = bool(
            out["client_secret_present"] and out["gdocs_sheets_scopes_ok"] and out["gcalendar_token_present"]
        )
    except Exception:
        pass
    return out


def _check_vault_channels(skip_live_probe: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "telegram_bot_configured": False,
        "telegram_whitelist_count": 0,
        "telegram_whitelist_missing": False,
        "mail_bridge_configured": False,
        "mail_bridge_url": "",
        "mail_bridge_live_ok": False,
        "mail_bridge_kv_configured": False,
        "mail_bridge_error": "",
        "presence_bridge_missing": False,
        "presence_kv_missing": False,
    }
    try:
        if str(ENGINE_ROOT) not in sys.path:
            sys.path.insert(0, str(ENGINE_ROOT))
        from tools import credentials_manager as cm  # type: ignore

        cache = cm.load_secrets_cache() or {}
        env_map = cache.get("env") if isinstance(cache, dict) else {}
        if isinstance(env_map, dict):
            tg_ok = bool(str(env_map.get("TELEGRAM_BOT_TOKEN") or "").strip())
            b_url = str(env_map.get("MAIL_BRIDGE_URL") or "").strip()
            b_tok = str(env_map.get("MAIL_BRIDGE_TOKEN") or "").strip()
            bridge_ok = bool(b_url and b_tok)
            out["telegram_bot_configured"] = tg_ok
            out["mail_bridge_configured"] = bridge_ok
            out["mail_bridge_url"] = b_url
            out["presence_bridge_missing"] = bool(tg_ok and not bridge_ok)

            try:
                from tools import workspace_paths as wp  # type: ignore

                tu_path = wp.get_user_config_dir() / "telegram_users.json"
                if tu_path.is_file():
                    tu_data = json.loads(tu_path.read_text(encoding="utf-8"))
                    allowed = tu_data.get("allowed") if isinstance(tu_data, dict) else []
                    wl_count = sum(
                        1
                        for u in (allowed or [])
                        if isinstance(u, dict) and str(u.get("id") or "").strip()
                    )
                    out["telegram_whitelist_count"] = wl_count
            except Exception:
                pass
            out["telegram_whitelist_missing"] = bool(tg_ok and out["telegram_whitelist_count"] == 0)

            if bridge_ok and not skip_live_probe:
                try:
                    import email_tool  # type: ignore

                    res = email_tool.bridge_presence_status(owner="local_pc", timeout=5)
                    if not isinstance(res, dict):
                        res = {}
                    live_ok = bool(res.get("ok"))
                    kv_ok = bool(live_ok and res.get("kv_configured"))
                    out["mail_bridge_live_ok"] = live_ok
                    out["mail_bridge_kv_configured"] = kv_ok
                    if not kv_ok:
                        out["presence_kv_missing"] = True
                        out["mail_bridge_error"] = str(
                            res.get("error")
                            or ("BRIDGE_STATE_KV non collegato" if live_ok else "Worker non raggiungibile")
                        )
                except Exception as exc:
                    out["presence_kv_missing"] = True
                    out["mail_bridge_error"] = str(exc)
    except Exception:
        pass
    return out


def run_audit(base_dir: Path, slug: Optional[str] = None) -> Dict[str, Any]:
    prog_files = Path(os.environ.get("ProgramFiles", ""))
    prog_x86 = Path(os.environ.get("ProgramFiles(x86)", ""))
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    appdata = Path(os.environ.get("APPDATA", ""))
    home = Path.home()

    git_exe = _first_existing([prog_files / "Git" / "cmd" / "git.exe"]) or shutil.which("git.exe") or shutil.which("git")
    py_exe = _resolve_real_python()
    node_exe, npm_exe = _resolve_node_npm()
    ahk_exe = _first_existing(
        [prog_files / "AutoHotkey" / "v2" / "AutoHotkey64.exe", local_app / "Programs" / "AutoHotkey" / "v2" / "AutoHotkey64.exe"]
    ) or shutil.which("AutoHotkey64.exe")
    chrome_exe = _first_existing(
        [
            prog_files / "Google" / "Chrome" / "Application" / "chrome.exe",
            prog_x86 / "Google" / "Chrome" / "Application" / "chrome.exe",
            local_app / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
    )
    gdrive_exe = _resolve_gdrive()
    agy_exe = _first_existing(
        [
            local_app / "Programs" / "antigravity" / "Antigravity.exe",
            local_app / "Programs" / "Antigravity" / "Antigravity.exe",
            prog_files / "Antigravity" / "Antigravity.exe",
        ]
    )
    agy_cli_info: Dict[str, Any] = {"installed": False, "authenticated": False, "path": None, "version": ""}
    try:
        from tools import agy_cli_setup

        agy_cli_info = agy_cli_setup.get_agy_status()
    except Exception:
        pass

    engine_branch = ""
    if git_exe and (ENGINE_ROOT / ".git").exists():
        rc_b, out_b, _ = _run_cmd([git_exe, "-C", str(ENGINE_ROOT), "rev-parse", "--abbrev-ref", "HEAD"], timeout=8)
        if rc_b == 0:
            engine_branch = out_b.strip()

    user_repos = sorted([str(p) for p in base_dir.glob("back-office-utente-*") if p.is_dir()]) if base_dir.is_dir() else []
    pin_ok = (ENGINE_ROOT / ".backoffice_workspace.json").is_file()
    global_agents_ok = (home / ".gemini" / "config" / "AGENTS.md").is_file()
    chrome_mcp_ok = _check_chrome_devtools_mcp()

    required_mods = ("cryptography", "openpyxl", "fitz", "fastembed")
    missing_mods = [m for m in required_mods if importlib.util.find_spec(m) is None]
    py_deps_ok = len(missing_mods) == 0

    pw_ok = (home / ".antigravity-tools" / "node_modules" / "playwright" / "package.json").is_file()
    cu_prebuilt = ENGINE_ROOT / ".agents" / "plugins" / "computer-use" / "bin" / "prebuilt" / "ComputerUseWorker.exe"
    cu_cache_dir = ENGINE_ROOT / ".agents" / "plugins" / "computer-use" / "bin" / "cache"
    cu_ok = cu_prebuilt.is_file() or (cu_cache_dir.is_dir() and any(cu_cache_dir.glob("ComputerUseWorker_*.exe")))

    def _safe_is_file(p: Path) -> bool:
        try:
            return p.is_file()
        except OSError:
            return False

    startup_dir = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    ahk_startup_ok = _safe_is_file(startup_dir / "BackOfficeSuiteAHK.lnk")
    agy_tray_ok = _check_antigravity_tray_shortcut(startup_dir / "AntigravityTrayAutostart.lnk")
    agy_run_bg = _check_antigravity_run_in_bg()
    is_win11 = _is_windows_11()
    dev_mode_enabled = _check_dev_mode_enabled()
    win11_ctx_ok = _check_win11_context_menu()
    win10_ctx_ok = _check_win10_context_menu()
    sendto_ok = _safe_is_file(appdata / "Microsoft" / "Windows" / "SendTo" / "Aprilo in Antigravity.lnk")
    if is_win11:
        context_menu_ok = win11_ctx_ok if dev_mode_enabled else (win11_ctx_ok or win10_ctx_ok)
    else:
        context_menu_ok = win10_ctx_ok

    global_plugins_dir = home / ".gemini" / "config" / "plugins"
    suite_plugins_src = ENGINE_ROOT / ".agents" / "plugins"
    if (suite_plugins_src / "backoffice-suite" / "plugin.json").is_file():
        suite_plugins_synced = (
            _safe_is_file(global_plugins_dir / "backoffice-suite" / "plugin.json")
            and _safe_is_file(global_plugins_dir / "computer-use" / "plugin.json")
        )
    else:
        suite_plugins_synced = True

    word_task_ok = _check_word_server_task()
    autoupdate_task_ok = _check_scheduled_task("AntigravityEngineAutoUpdate")
    sidecar_online = _check_sidecar_3016()
    py_stubs = _find_windowsapps_python_stubs() if sys.platform == "win32" else []
    python_alias_clean = len(py_stubs) == 0
    backoffice_python_env = bool(_get_user_env_var("BACKOFFICE_PYTHON")) if sys.platform == "win32" else True

    missing_steps: List[str] = []
    if not git_exe:
        missing_steps.append("prereq_git")
    if not py_exe:
        missing_steps.append("prereq_python")
    if not node_exe or not npm_exe:
        missing_steps.append("prereq_node")
    if not ahk_exe:
        missing_steps.append("prereq_ahk")
    if not chrome_exe:
        missing_steps.append("prereq_chrome")
    if not gdrive_exe:
        missing_steps.append("prereq_gdrive")
    if not agy_cli_info.get("installed"):
        missing_steps.append("prereq_agy_cli")
    if not user_repos:
        missing_steps.append("user_repo")
    if not pin_ok:
        missing_steps.append("workspace_pin")
    if not py_deps_ok:
        missing_steps.append("python_packages")
    if not pw_ok:
        missing_steps.append("playwright_js")
    if not cu_ok:
        missing_steps.append("computer_use_binaries")
    if not global_agents_ok:
        missing_steps.append("global_agents")
    if not chrome_mcp_ok:
        missing_steps.append("chrome_devtools_mcp")
    if not suite_plugins_synced:
        missing_steps.append("suite_plugins")
    if not word_task_ok:
        missing_steps.append("word_server_task")
    if not sidecar_online:
        missing_steps.append("sidecar_3016_offline")
    if not ahk_startup_ok:
        missing_steps.append("ahk_startup")
    if not agy_tray_ok:
        missing_steps.append("antigravity_tray")
    if not context_menu_ok:
        missing_steps.append("context_menu")
    if engine_branch and engine_branch != "main" and not autoupdate_task_ok:
        missing_steps.append("engine_autoupdate_task")
    if sys.platform == "win32" and py_exe and (not python_alias_clean or not backoffice_python_env):
        missing_steps.append("python_env_hardening")

    channels_info = _check_vault_channels()
    recommended_commands: List[str] = []
    if missing_steps:
        slug_part = f" --slug {slug}" if slug else ""
        recommended_commands.append(
            f'python "Procedure/_sistema/SYS-008-completamento-installazione-pc/verify_and_complete_setup.py" repair{slug_part} --json'
        )
    if channels_info.get("telegram_whitelist_missing"):
        recommended_commands.append(
            'python tools/telegram_users_manager.py auto-add-from-bot --json'
        )

    return {
        "ok": True,
        "ready_for_onboarding": len(missing_steps) == 0,
        "engine_root": str(ENGINE_ROOT),
        "engine_branch": engine_branch,
        "base_dir": str(base_dir),
        "user_repos": user_repos,
        "missing_steps": missing_steps,
        "checks": {
            "prereqs": {
                "git": bool(git_exe),
                "python": bool(py_exe),
                "node": bool(node_exe),
                "npm": bool(npm_exe),
                "ahk": bool(ahk_exe),
                "chrome": bool(chrome_exe),
                "gdrive": bool(gdrive_exe),
                "antigravity": bool(agy_exe),
                "agy_cli": bool(agy_cli_info.get("installed")),
                "agy_cli_authenticated": bool(agy_cli_info.get("authenticated")),
            },
            "deps": {
                "python_packages": py_deps_ok,
                "missing_python_modules": missing_mods,
                "playwright_js": pw_ok,
                "computer_use_ready": cu_ok,
            },
            "windows": {
                "workspace_pin": pin_ok,
                "global_agents": global_agents_ok,
                "chrome_devtools_mcp": chrome_mcp_ok,
                "suite_plugins_synced": suite_plugins_synced,
                "word_server_task": word_task_ok,
                "engine_autoupdate_task": autoupdate_task_ok,
                "ahk_startup": ahk_startup_ok,
                "antigravity_tray": agy_tray_ok,
                "antigravity_run_in_bg": agy_run_bg,
                "is_win11": is_win11,
                "dev_mode_enabled": dev_mode_enabled,
                "win10_context_menu": win10_ctx_ok,
                "win11_context_menu": win11_ctx_ok,
                "sendto_shortcut": sendto_ok,
                "context_menu_ok": context_menu_ok,
                "python_alias_clean": python_alias_clean,
                "backoffice_python_env": backoffice_python_env,
            },
            "health": {
                "sidecar_3016_online": sidecar_online,
            },
            "channels": channels_info,
            "google_oauth": _check_google_oauth(),
        },
        "recommended_commands": recommended_commands,
    }


def run_repair(base_dir: Path, slug: Optional[str], dry_run: bool) -> Dict[str, Any]:
    before = run_audit(base_dir=base_dir, slug=slug)
    missing = set(before["missing_steps"])
    actions: List[Dict[str, Any]] = []
    all_ok = True

    def _exec(name: str, cmd: List[str], cwd: Optional[Path] = None, timeout: int = 180) -> bool:
        nonlocal all_ok
        if dry_run:
            actions.append({"action": name, "dry_run": True, "command": cmd, "ok": True})
            return True
        rc, out, err = _run_cmd(cmd, cwd=cwd or ENGINE_ROOT, timeout=timeout)
        ok = rc == 0
        if not ok:
            all_ok = False
        actions.append(
            {
                "action": name,
                "dry_run": False,
                "ok": ok,
                "returncode": rc,
                "stdout": out[:500],
                "stderr": err[:500],
            }
        )
        return ok

    py = _resolve_real_python() or sys.executable

    if "user_repo" in missing:
        if slug:
            _exec(
                "scaffold_user_repo",
                [py, str(SETUP_SCRIPT), "scaffold-user-repo", "--slug", slug, "--base-dir", str(base_dir), "--git-init", "--json"],
                timeout=60,
            )
        else:
            actions.append(
                {
                    "action": "scaffold_user_repo",
                    "ok": False,
                    "skipped": True,
                    "note": "Specificare --slug <nome> per creare il repository utente mancante.",
                }
            )
            all_ok = False

    if "prereq_agy_cli" in missing:
        try:
            from tools import agy_cli_setup

            r_agy = agy_cli_setup.install_agy_cli(dry_run=dry_run)
            actions.append({"action": "install_agy_cli", **r_agy})
            if not r_agy.get("ok"):
                all_ok = False
        except Exception as exc:
            actions.append({"action": "install_agy_cli", "ok": False, "error": str(exc)[:300]})
            all_ok = False

    if "workspace_pin" in missing or ("user_repo" in missing and slug):
        cfg_cmd = [py, str(SETUP_SCRIPT), "configure-paths", "--base-dir", str(base_dir), "--json"]
        if slug:
            cfg_cmd.extend(["--slug", slug])
        _exec("configure_paths", cfg_cmd, timeout=60)

    if "python_packages" in missing:
        _exec("install_deps", [py, str(SETUP_SCRIPT), "install-deps", "--warmup-memory-model", "--json"], timeout=720)

    if "playwright_js" in missing:
        _exec("install_playwright", [py, str(SETUP_SCRIPT), "install-playwright", "--json"], timeout=300)

    if "computer_use_binaries" in missing:
        cu_build = ENGINE_ROOT / ".agents" / "plugins" / "computer-use" / "build.ps1"
        if cu_build.is_file():
            _exec(
                "build_computer_use",
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(cu_build)],
                cwd=cu_build.parent,
                timeout=240,
            )

    if "global_agents" in missing:
        _exec("install_global_agents", [py, str(SETUP_SCRIPT), "install-global-agents", "--json"], timeout=30)

    if "chrome_devtools_mcp" in missing:
        _exec("install_mcp_config", [py, str(SETUP_SCRIPT), "install-mcp-config", "--json"], timeout=30)

    if "suite_plugins" in missing:
        plugins_to_sync = ["backoffice-suite", "computer-use", "preventivi-auto", "scadenze-ordini", "video-studio"]
        if dry_run:
            actions.append({"action": "sync_suite_plugins", "dry_run": True, "plugins": plugins_to_sync, "ok": True})
        else:
            synced: List[str] = []
            try:
                src_root = ENGINE_ROOT / ".agents" / "plugins"
                dst_root = Path.home() / ".gemini" / "config" / "plugins"
                dst_root.mkdir(parents=True, exist_ok=True)
                for pname in plugins_to_sync:
                    psrc = src_root / pname
                    if not psrc.is_dir():
                        continue
                    pdst = dst_root / pname
                    if pdst.is_symlink():
                        continue
                    shutil.copytree(
                        psrc,
                        pdst,
                        dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"),
                    )
                    synced.append(pname)
                actions.append({"action": "sync_suite_plugins", "dry_run": False, "ok": True, "synced": synced})
            except Exception as exc:
                all_ok = False
                actions.append({"action": "sync_suite_plugins", "dry_run": False, "ok": False, "error": str(exc)})

    if sys.platform == "win32":
        if "python_env_hardening" in missing:
            if dry_run:
                actions.append(
                    {
                        "action": "python_env_hardening",
                        "dry_run": True,
                        "ok": True,
                        "stubs_found": [str(p) for p in _find_windowsapps_python_stubs()],
                        "target_python": py,
                    }
                )
            else:
                removed_stubs: List[str] = []
                for stub in _find_windowsapps_python_stubs():
                    try:
                        stub.unlink()
                        removed_stubs.append(str(stub))
                    except OSError:
                        _run_cmd(["cmd.exe", "/c", "del", "/f", "/q", str(stub)], timeout=10)
                        if not stub.exists():
                            removed_stubs.append(str(stub))
                py_esc = str(py).replace("'", "''")
                rc_env, out_env, err_env = _run_ps(
                    f"[Environment]::SetEnvironmentVariable('BACKOFFICE_PYTHON', '{py_esc}', 'User')",
                    timeout=15,
                )
                ok_env = rc_env == 0
                if not ok_env:
                    all_ok = False
                actions.append(
                    {
                        "action": "python_env_hardening",
                        "dry_run": False,
                        "ok": ok_env and len(_find_windowsapps_python_stubs()) == 0,
                        "removed_stubs": removed_stubs,
                        "backoffice_python": py,
                        "stderr": err_env[:300],
                    }
                )

        if "word_server_task" in missing or "sidecar_3016_offline" in missing:
            pyw_path = ENGINE_ROOT / "docx_preview_sidecar" / "launch_hidden.pyw"
            runner_exe = _resolve_real_pythonw() or _resolve_real_python() or sys.executable
            pyw_esc = str(pyw_path).replace("'", "''")
            runner_esc = str(runner_exe).replace("'", "''")
            ps_word = (
                f"$pyw = '{pyw_esc}'; "
                f"$runner = '{runner_esc}'; "
                "$a = New-ScheduledTaskAction -Execute $runner -Argument \"`\"$pyw`\"\" -WorkingDirectory (Split-Path -Parent $pyw); "
                "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
                "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew; "
                "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited; "
                "Register-ScheduledTask -TaskName 'AntigravityWordServer' -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null; "
                "Start-ScheduledTask -TaskName 'AntigravityWordServer' -ErrorAction SilentlyContinue"
            )
            _exec("register_and_start_word_server", ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_word], timeout=30)

        if "ahk_startup" in missing:
            ahk_ps = ENGINE_ROOT / "ahk_suite" / "install_startup.ps1"
            if ahk_ps.is_file():
                _exec("install_ahk_startup", ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ahk_ps)], timeout=30)

        # Avvia subito i demoni AHK (Dock + BackOfficeSuite) separatamente se non già attivi, senza attendere il riavvio di Windows
        if not dry_run:
            ps_start_ahk = (
                "$cmds = @(Get-CimInstance Win32_Process -Filter \"Name LIKE 'AutoHotkey%'\" -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.CommandLine }); "
                "$sd = [Environment]::GetFolderPath('Startup'); "
                "if (-not ($cmds | Where-Object { $_ -like '*backoffice_daemon.ahk*' })) { "
                "$p = Join-Path $sd 'BackOfficeSuiteAHK.lnk'; if (Test-Path -LiteralPath $p) { Start-Process -FilePath $p } }; "
                "if (-not ($cmds | Where-Object { $_ -like '*antigravity_dock.ahk*' })) { "
                "$p = Join-Path $sd 'AntigravityDockAHK.lnk'; if (Test-Path -LiteralPath $p) { Start-Process -FilePath $p } }"
            )
            _exec("start_ahk_daemons", ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_start_ahk], timeout=20)

        if "antigravity_tray" in missing:
            agy_ps = ENGINE_ROOT / "tools" / "watcher" / "install_antigravity_autostart.ps1"
            if agy_ps.is_file():
                _exec("install_antigravity_tray", ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(agy_ps)], timeout=30)

        if "context_menu" in missing:
            w11_dir = ENGINE_ROOT / "docx_preview_sidecar" / "win11_context_menu"
            w11_ps = w11_dir / "install_win11_context_menu.ps1"
            w10_ps = ENGINE_ROOT / "docx_preview_sidecar" / "win10_context_menu" / "install_win10_context_menu.ps1"
            snd_ps = ENGINE_ROOT / "docx_preview_sidecar" / "install_sendto.ps1"
            is_w11 = _is_windows_11()
            dev_on = _check_dev_mode_enabled()

            if not is_w11:
                ok_w10 = False
                if w10_ps.is_file():
                    ok_w10 = _exec(
                        "install_win10_context_menu",
                        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(w10_ps)],
                        timeout=30,
                    )
                if not ok_w10 and snd_ps.is_file():
                    _exec(
                        "install_sendto_fallback",
                        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(snd_ps)],
                        timeout=30,
                    )
            else:
                ok_w11 = False
                if dev_on and w11_ps.is_file():
                    has_prebuilt = (w11_dir / "AntigravityShellImpl.dll").is_file() and (
                        w11_dir / "AntigravityShellShim.dll"
                    ).is_file()
                    w11_cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(w11_ps)]
                    if has_prebuilt:
                        w11_cmd.append("-SkipBuild")
                    ok_w11 = _exec("install_win11_context_menu", w11_cmd, timeout=60)
                    if not ok_w11 and has_prebuilt:
                        ok_w11 = _exec(
                            "install_win11_context_menu_rebuild",
                            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(w11_ps)],
                            timeout=60,
                        )
                if not ok_w11:
                    if w10_ps.is_file():
                        _exec(
                            "install_win10_context_menu_fallback",
                            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(w10_ps)],
                            timeout=30,
                        )
                    if snd_ps.is_file():
                        _exec(
                            "install_sendto_fallback",
                            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(snd_ps)],
                            timeout=30,
                        )

        if "engine_autoupdate_task" in missing and before.get("engine_branch") != "main":
            _exec(
                "install_engine_autoupdate",
                [py, str(SETUP_SCRIPT), "install-engine-autoupdate", "--switch-to-release", "--json"],
                timeout=45,
            )

    after = before if dry_run else run_audit(base_dir=base_dir, slug=slug)
    return {
        "ok": all_ok,
        "dry_run": dry_run,
        "actions_executed": actions,
        "missing_before": before["missing_steps"],
        "missing_after": after["missing_steps"],
        "ready_for_onboarding": after["ready_for_onboarding"],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="SYS-008: Audit e completamento installazione Back-Office su PC Windows.")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_aud = sub.add_parser("audit", help="Verifica read-only di tutti i componenti installati.")
    p_aud.add_argument("--base-dir", default=str(Path.home() / "BackOffice"))
    p_aud.add_argument("--slug", default=None)
    p_aud.add_argument("--json", action="store_true")

    p_rep = sub.add_parser("repair", help="Completa/ripara in modo idempotente tutti i componenti mancanti.")
    p_rep.add_argument("--base-dir", default=str(Path.home() / "BackOffice"))
    p_rep.add_argument("--slug", default=None)
    p_rep.add_argument("--dry-run", action="store_true")
    p_rep.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    base_dir = Path(args.base_dir).expanduser().resolve()

    if args.subcommand == "audit":
        res = run_audit(base_dir=base_dir, slug=args.slug)
        code = 0
    else:
        res = run_repair(base_dir=base_dir, slug=args.slug, dry_run=bool(args.dry_run))
        code = 0 if res.get("ok") else 1

    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
