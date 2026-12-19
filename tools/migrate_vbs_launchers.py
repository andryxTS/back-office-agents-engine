#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/migrate_vbs_launchers.py
------------------------------
Idempotent zero-VBS migration for existing Windows installations.

ONLY upgrades already-existing Windows Scheduled Tasks, Startup/Desktop/Start Menu
shortcuts, HKCU context-menu entries, and legacy Drive Mirror wrappers that
currently reference ``wscript.exe`` or ``.vbs``. Never installs components that
were not previously present.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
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
ENGINE_ROOT = SCRIPT_DIR.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _run_ps(script: str, timeout: int = 25) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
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


def _run_cmd(cmd: List[str], cwd: Optional[Path] = None, timeout: int = 30) -> Tuple[int, str, str]:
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


def _is_vbs_ref(text: str) -> bool:
    low = (text or "").lower()
    return ("wscript" in low) or (".vbs" in low)


def _resolve_pythonw() -> Optional[str]:
    exe = Path(sys.executable).resolve()
    if "microsoft\\windowsapps" not in str(exe).lower():
        if exe.name.lower() == "pythonw.exe" and exe.is_file():
            return str(exe)
        sib = exe.with_name("pythonw.exe")
        if sib.is_file():
            return str(sib)

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    prog_files = Path(os.environ.get("ProgramFiles", ""))
    for ver in ("Python312", "Python313", "Python311", "Python310"):
        for cand in (
            local_app / "Programs" / "Python" / ver / "pythonw.exe",
            prog_files / ver / "pythonw.exe",
        ):
            if str(cand) and cand.is_file() and "microsoft\\windowsapps" not in str(cand).lower():
                return str(cand)

    found = shutil.which("pythonw.exe")
    if found and "microsoft\\windowsapps" not in found.lower():
        return found
    return None


def _get_task_command(task_name: str) -> Optional[str]:
    tn = task_name.replace("'", "''")
    rc, out, _ = _run_ps(
        f"$t = Get-ScheduledTask -TaskName '{tn}' -ErrorAction SilentlyContinue; "
        "if ($null -eq $t -or $t.Actions.Count -eq 0) { Write-Output '__MISSING__' } "
        "else { Write-Output (([string]$t.Actions[0].Execute) + ' ' + ([string]$t.Actions[0].Arguments)) }"
    )
    if rc != 0 or not out or out == "__MISSING__":
        return None
    return out


def _get_shortcut_command(lnk_path: Path) -> Optional[str]:
    if not lnk_path.is_file():
        return None
    p = str(lnk_path).replace("'", "''")
    rc, out, _ = _run_ps(
        f"$w = New-Object -ComObject WScript.Shell; $sc = $w.CreateShortcut('{p}'); "
        "Write-Output (([string]$sc.TargetPath) + ' ' + ([string]$sc.Arguments))"
    )
    if rc != 0 or not out:
        return None
    return out


def migrate_all(engine_root: Path, user_root: Optional[Path] = None, dry_run: bool = False) -> Dict[str, Any]:
    if sys.platform != "win32":
        return {"ok": True, "skipped": "non_windows", "dry_run": dry_run, "migrated": [], "errors": []}

    engine = engine_root.resolve()
    pythonw = _resolve_pythonw()
    migrated: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    def _record(item: str, status: str, detail: str = "") -> None:
        entry = {"item": item, "status": status}
        if detail:
            entry["detail"] = detail
        if status in ("migrated", "would_migrate"):
            migrated.append(entry)
        elif status == "error":
            errors.append(entry)
        else:
            skipped.append(entry)

    # 1. Scheduled Task: AntigravityWordServer
    word_cmd = _get_task_command("AntigravityWordServer")
    if word_cmd and _is_vbs_ref(word_cmd):
        pyw = engine / "docx_preview_sidecar" / "launch_hidden.pyw"
        if not pythonw or not pyw.is_file():
            _record("task:AntigravityWordServer", "error", f"Missing pythonw ({pythonw}) or {pyw}")
        elif dry_run:
            _record("task:AntigravityWordServer", "would_migrate", f"{word_cmd} -> {pythonw} \"{pyw}\"")
        else:
            runner_esc = pythonw.replace("'", "''")
            pyw_esc = str(pyw).replace("'", "''")
            wd_esc = str(pyw.parent).replace("'", "''")
            ps = (
                f"$a = New-ScheduledTaskAction -Execute '{runner_esc}' -Argument '\"{pyw_esc}\"' -WorkingDirectory '{wd_esc}'; "
                "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
                "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew; "
                "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited; "
                "Register-ScheduledTask -TaskName 'AntigravityWordServer' -Action $a -Trigger $t -Settings $s -Principal $p -Force | Out-Null"
            )
            rc, _, err = _run_ps(ps)
            _record("task:AntigravityWordServer", "migrated" if rc == 0 else "error", err if rc != 0 else f"{pythonw} \"{pyw}\"")
    else:
        _record("task:AntigravityWordServer", "not_needed")

    # 2. Scheduled Task: AntigravityBackOfficeWatcher
    watcher_cmd = _get_task_command("AntigravityBackOfficeWatcher")
    if watcher_cmd and _is_vbs_ref(watcher_cmd):
        w_script = engine / "tools" / "watcher" / "backoffice_watcher.py"
        if not pythonw or not w_script.is_file():
            _record("task:AntigravityBackOfficeWatcher", "error", f"Missing pythonw ({pythonw}) or {w_script}")
        elif dry_run:
            _record("task:AntigravityBackOfficeWatcher", "would_migrate", f"{watcher_cmd} -> {pythonw} \"{w_script}\" run --tray")
        else:
            runner_esc = pythonw.replace("'", "''")
            ws_esc = str(w_script).replace("'", "''")
            wd_esc = str(engine).replace("'", "''")
            ps = (
                f"$a = New-ScheduledTaskAction -Execute '{runner_esc}' -Argument '\"{ws_esc}\" run --tray' -WorkingDirectory '{wd_esc}'; "
                "$t = New-ScheduledTaskTrigger -AtLogOn; "
                "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 365); "
                "Register-ScheduledTask -TaskName 'AntigravityBackOfficeWatcher' -Action $a -Trigger $t -Settings $s -Force | Out-Null"
            )
            rc, _, err = _run_ps(ps)
            _record("task:AntigravityBackOfficeWatcher", "migrated" if rc == 0 else "error", err if rc != 0 else f"{pythonw} \"{w_script}\" run --tray")
    else:
        _record("task:AntigravityBackOfficeWatcher", "not_needed")

    # 3. Startup shortcut: AntigravityTrayAutostart.lnk
    appdata = Path(os.environ.get("APPDATA", ""))
    startup_lnk = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "AntigravityTrayAutostart.lnk"
    tray_cmd = _get_shortcut_command(startup_lnk)
    if tray_cmd and _is_vbs_ref(tray_cmd):
        ps_file = engine / "tools" / "watcher" / "install_antigravity_autostart.ps1"
        if not ps_file.is_file():
            _record("shortcut:AntigravityTrayAutostart.lnk", "error", f"Missing {ps_file}")
        elif dry_run:
            _record("shortcut:AntigravityTrayAutostart.lnk", "would_migrate", tray_cmd)
        else:
            rc, _, err = _run_cmd(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(ps_file)],
                cwd=ps_file.parent,
            )
            _record("shortcut:AntigravityTrayAutostart.lnk", "migrated" if rc == 0 else "error", err if rc != 0 else "reinstalled via zero-VBS script")
    else:
        _record("shortcut:AntigravityTrayAutostart.lnk", "not_needed")

    # 4. Desktop shortcut: Assistenza Remota Back-Office.lnk
    rc_desk, desk_dir_s, _ = _run_ps("[Environment]::GetFolderPath('Desktop')")
    desk_dir = Path(desk_dir_s.strip()) if rc_desk == 0 and desk_dir_s.strip() else (Path.home() / "Desktop")
    rs_lnk = desk_dir / "Assistenza Remota Back-Office.lnk"
    rs_cmd = _get_shortcut_command(rs_lnk)
    if rs_cmd and _is_vbs_ref(rs_cmd):
        rs_ps = engine / "tools" / "remote_support" / "crea_collegamento_desktop.ps1"
        if not rs_ps.is_file():
            _record("shortcut:Assistenza Remota Back-Office.lnk", "error", f"Missing {rs_ps}")
        elif dry_run:
            _record("shortcut:Assistenza Remota Back-Office.lnk", "would_migrate", rs_cmd)
        else:
            rc, _, err = _run_cmd(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(rs_ps), "-Json"],
                cwd=rs_ps.parent,
            )
            _record("shortcut:Assistenza Remota Back-Office.lnk", "migrated" if rc == 0 else "error", err if rc != 0 else "reinstalled via zero-VBS script")
    else:
        _record("shortcut:Assistenza Remota Back-Office.lnk", "not_needed")

    # 5. Start Menu / Desktop shortcut: Allega in Antigravity.lnk
    start_chat_lnk = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Allega in Antigravity.lnk"
    desk_chat_lnk = desk_dir / "Allega in Antigravity.lnk"
    chat_pyw = engine / "ahk_suite" / "send_to_chat.pyw"
    for label, lnk in (("start:Allega in Antigravity.lnk", start_chat_lnk), ("desktop:Allega in Antigravity.lnk", desk_chat_lnk)):
        cmd_s = _get_shortcut_command(lnk)
        if cmd_s and _is_vbs_ref(cmd_s):
            if not pythonw or not chat_pyw.is_file():
                _record(label, "error", f"Missing pythonw ({pythonw}) or {chat_pyw}")
            elif dry_run:
                _record(label, "would_migrate", f"{cmd_s} -> {pythonw} \"{chat_pyw}\"")
            else:
                p_esc = str(lnk).replace("'", "''")
                t_esc = pythonw.replace("'", "''")
                a_esc = str(chat_pyw).replace("'", "''")
                wd_esc = str(chat_pyw.parent).replace("'", "''")
                ps = (
                    f"$w = New-Object -ComObject WScript.Shell; $sc = $w.CreateShortcut('{p_esc}'); "
                    f"$sc.TargetPath = '{t_esc}'; $sc.Arguments = '\"{a_esc}\"'; "
                    f"$sc.WorkingDirectory = '{wd_esc}'; $sc.WindowStyle = 7; $sc.Save()"
                )
                rc, _, err = _run_ps(ps)
                _record(label, "migrated" if rc == 0 else "error", err if rc != 0 else f"{pythonw} \"{chat_pyw}\"")
        else:
            _record(label, "not_needed")

    # 6. HKCU Win10 context menu entries (ApriloInAntigravity / AllegaInChatAntigravity)
    ps_ctx = (
        "$hit = $false; "
        "$checks = @('HKCU:\\Software\\Classes\\*\\shell\\AllegaInChatAntigravity\\command', "
        "'HKCU:\\Software\\Classes\\Directory\\shell\\AllegaInChatAntigravity\\command', "
        "'HKCU:\\Software\\Classes\\SystemFileAssociations\\.docx\\shell\\ApriloInAntigravity\\command'); "
        "foreach ($k in $checks) { if (Test-Path -LiteralPath $k) { "
        "$v = [string](Get-ItemProperty -LiteralPath $k).'(default)'; "
        "if ($v.ToLowerInvariant() -match 'wscript|\\.vbs') { $hit = $true } } }; "
        "if ($hit) { Write-Output 'LEGACY_VBS' } else { Write-Output 'OK' }"
    )
    rc_ctx, out_ctx, _ = _run_ps(ps_ctx)
    if rc_ctx == 0 and out_ctx.strip() == "LEGACY_VBS":
        ctx_ps = engine / "docx_preview_sidecar" / "win10_context_menu" / "install_win10_context_menu.ps1"
        if not ctx_ps.is_file():
            _record("registry:win10_context_menu", "error", f"Missing {ctx_ps}")
        elif dry_run:
            _record("registry:win10_context_menu", "would_migrate", "HKCU context menu uses wscript/.vbs")
        else:
            rc, _, err = _run_cmd(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(ctx_ps)],
                cwd=ctx_ps.parent,
            )
            _record("registry:win10_context_menu", "migrated" if rc == 0 else "error", err if rc != 0 else "reinstalled via zero-VBS script")
    else:
        _record("registry:win10_context_menu", "not_needed")

    # 7. Legacy Drive Mirror runtime wrapper
    eff_user = user_root
    if eff_user is None:
        try:
            from tools.workspace_paths import get_user_root

            eff_user = get_user_root(engine_root=engine)
        except Exception:
            eff_user = None
    if eff_user is not None:
        legacy_dm_vbs = eff_user / "runtime" / "run_drive_mirror_hidden.vbs"
        if legacy_dm_vbs.is_file():
            if dry_run:
                _record("drive_mirror:legacy_vbs", "would_migrate", str(legacy_dm_vbs))
            else:
                dm_script = engine / "tools" / "drive_mirror_setup.py"
                if dm_script.is_file():
                    _run_cmd([sys.executable, str(dm_script), "scheduler", "install", "--apply", "--user-root", str(eff_user)], cwd=engine)
                try:
                    legacy_dm_vbs.unlink()
                    _record("drive_mirror:legacy_vbs", "migrated", f"Removed {legacy_dm_vbs}")
                except OSError as exc:
                    _record("drive_mirror:legacy_vbs", "error", str(exc))
        else:
            _record("drive_mirror:legacy_vbs", "not_needed")

    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "pythonw": pythonw,
        "migrated": migrated,
        "skipped_count": len(skipped),
        "errors": errors,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate existing Windows launchers from .vbs/wscript.exe to zero-VBS.")
    parser.add_argument("--engine-root", default=None)
    parser.add_argument("--user-root", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    engine = Path(args.engine_root).expanduser().resolve() if args.engine_root else ENGINE_ROOT
    user = Path(args.user_root).expanduser().resolve() if args.user_root else None
    res = migrate_all(engine_root=engine, user_root=user, dry_run=bool(args.dry_run))
    print(json.dumps(res, ensure_ascii=False, indent=None if args.json else 2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
