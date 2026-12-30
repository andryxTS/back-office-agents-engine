#!/usr/bin/env python3
"""Python CLI wrapper for `tools/cloud_automations_sync_browser.cjs`.

Inspects or synchronizes Cloud Automations on `https://antigravity.google.com/remote/sidecars`
via `ChromeBackOffice :9223` (default `--dry-run`, zero unintended edits).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import telegram_shift_relay as tsr  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

WORKER_JS = _TOOLS_DIR / "cloud_automations_sync_browser.cjs"
MANAGED_NAME_REGEX = r"\btelegram\b"

PRESET_SPECS: dict[str, dict[str, Any]] = {
    "2h": {
        "hours": [8, 10, 12, 14, 16, 18, 20],
        "slot_hours": tsr.DEFAULT_2H_SLOT_HOURS,
    },
    "4h": {
        "hours": [8, 12, 16, 20],
        "slot_hours": tsr.DEFAULT_SHIFT_SLOT_HOURS,
    },
}


def build_sync_spec(
    preset: str = "2h",
    *,
    model: str = "Gemini Flash",
    project: str = "Back-Office Remoto",
) -> dict[str, Any]:
    if preset not in PRESET_SPECS:
        raise ValueError(f"Preset non valido: {preset!r} (ammessi: {', '.join(PRESET_SPECS)})")
    p = PRESET_SPECS[preset]
    prompt = tsr.build_shift_relay_prompt(str(p["slot_hours"]))
    desired = [
        {
            "name": f"Back-Office Telegram {int(h):02d}:00",
            "hour_24": int(h),
            "model": model,
            "project": project,
            "prompt": prompt,
        }
        for h in p["hours"]
    ]
    return {
        "preset": preset,
        "slot_hours": p["slot_hours"],
        "managed_name_regex": MANAGED_NAME_REGEX,
        "refresh_credentials": True,
        "desired": desired,
    }


def _find_node() -> str:
    try:
        import runtime_env  # noqa: E402

        found = runtime_env.find_node_exe()
        if found:
            return found
    except Exception:
        pass
    return "node"


def run_browser_worker(
    *,
    mode: str,
    dry_run: bool = True,
    spec: dict[str, Any] | None = None,
    expected_email: str | None = None,
    port: int = 9223,
    timeout: int = 90,
) -> dict[str, Any]:
    tmp_path: str | None = None
    try:
        cmd = [_find_node(), str(WORKER_JS), "--mode", mode, "--port", str(port)]
        cmd.append("--dry-run" if dry_run else "--apply")
        if expected_email:
            cmd.extend(["--expected-email", expected_email])
        if spec is not None:
            fd, tmp_path = tempfile.mkstemp(prefix="ca_sync_spec_", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(spec, fh, ensure_ascii=False, indent=2)
            cmd.extend(["--spec-file", tmp_path])

        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
            "check": False,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        proc = subprocess.run(cmd, **kwargs)
        stdout = (proc.stdout or "").strip()
        if not stdout:
            return {"ok": False, "status": "empty_output", "stderr": (proc.stderr or "").strip()[:300]}
        return json.loads(stdout)
    except Exception as exc:
        return {"ok": False, "status": "wrapper_error", "error": str(exc)[:300]}
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect or sync Telegram Cloud Automations via CDP :9223.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="List existing Cloud Automations on Antigravity Web.")
    p_ins.add_argument("--expected-email", default=None)
    p_ins.add_argument("--port", type=int, default=9223)
    p_ins.add_argument("--json", action="store_true")

    p_sync = sub.add_parser("sync", help="Synchronize Cloud Automations to 2h or 4h preset (default --dry-run).")
    p_sync.add_argument("--preset", choices=["2h", "4h"], default="2h")
    p_sync.add_argument("--project", default="Back-Office Remoto")
    p_sync.add_argument("--dry-run", action="store_true", help="Only show diff without applying changes.")
    p_sync.add_argument("--apply", action="store_true", help="Apply create/update/delete changes on Antigravity Web.")
    p_sync.add_argument("--expected-email", default=None)
    p_sync.add_argument("--port", type=int, default=9223)
    p_sync.add_argument("--json", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "inspect":
        res = run_browser_worker(
            mode="inspect",
            dry_run=True,
            expected_email=args.expected_email,
            port=args.port,
        )
    else:
        spec = build_sync_spec(args.preset, project=args.project)
        dry_run = not bool(args.apply)
        res = run_browser_worker(
            mode="sync",
            dry_run=dry_run,
            spec=spec,
            expected_email=args.expected_email,
            port=args.port,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
