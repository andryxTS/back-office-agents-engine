#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-VBS silent launcher to inject dropped files/folders (or active Explorer
selection when clicked with 0 args, e.g. pinned on Taskbar) into Antigravity chat.

Designed to be executed via pythonw.exe (no console window, stdout/stderr are None).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def run(argv: Optional[List[str]] = None) -> int:
    args = list(argv) if argv is not None else sys.argv[1:]
    try:
        from tools.inject_chat_path import inject_paths

        if not args:
            res = inject_paths([], explorer_selection=True, allow_autostart=True)
        else:
            res = inject_paths(args, explorer_selection=False, allow_autostart=True)
        return 0 if res.get("ok") else 1
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
