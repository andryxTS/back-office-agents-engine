#!/usr/bin/env python3
"""CLI utility to switch or restore the active AI model in Antigravity UI via atomic ComputerUseWorker cu_physical_click."""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Win32 constants for Fullscreen Guard
QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4
QUNS_LABELS = {
    QUNS_BUSY: "QUNS_BUSY",
    QUNS_RUNNING_D3D_FULL_SCREEN: "QUNS_RUNNING_D3D_FULL_SCREEN",
    QUNS_PRESENTATION_MODE: "QUNS_PRESENTATION_MODE",
}
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SHELL_IGNORED_CLASSES = {
    "Progman",
    "WorkerW",
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _query_process_name_by_hwnd(hwnd: int) -> str:
    """Return executable basename (e.g. 'chrome.exe') for a Win32 HWND, or ''."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(buf_len)):
            return Path(buf.value).name
    finally:
        kernel32.CloseHandle(hproc)
    return ""


def is_user_in_fullscreen(target_hwnd: int = 0) -> tuple[bool, str]:
    """Detect whether the user is currently in a fullscreen/presentation/D3D exclusive session."""
    try:
        shell32 = ctypes.windll.shell32
        state = ctypes.c_int(0)
        hr = shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr == 0 and state.value in QUNS_LABELS:
            return True, f"SHQueryUserNotificationState={QUNS_LABELS[state.value]} ({state.value})"
    except Exception:
        pass

    try:
        user32 = ctypes.windll.user32
        fg = user32.GetForegroundWindow()
        if not fg or not user32.IsWindow(fg) or not user32.IsWindowVisible(fg) or user32.IsIconic(fg):
            return False, ""
        if target_hwnd and int(fg) == int(target_hwnd):
            return False, ""

        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(fg, cls_buf, 256)
        cls_name = cls_buf.value.strip()
        if cls_name in SHELL_IGNORED_CLASSES:
            return False, ""

        proc_name = _query_process_name_by_hwnd(int(fg))
        if proc_name.casefold() == "antigravity.exe":
            return False, ""

        wrc = _RECT()
        if not user32.GetWindowRect(fg, ctypes.byref(wrc)):
            return False, ""

        hmon = user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return False, ""
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False, ""

        mrc = mi.rcMonitor
        mon_w = mrc.right - mrc.left
        mon_h = mrc.bottom - mrc.top
        if mon_w > 0 and mon_h > 0:
            if (
                wrc.left <= mrc.left
                and wrc.top <= mrc.top
                and wrc.right >= mrc.right
                and wrc.bottom >= mrc.bottom
            ):
                title_buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(fg, title_buf, 256)
                title = title_buf.value.strip()
                label = proc_name or cls_name or f"0x{int(fg):X}"
                return True, f"Foreground fullscreen ({label}: {title!r}, {mon_w}x{mon_h})"
    except Exception:
        pass

    return False, ""


def _plugin_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _default_config_path() -> Path:
    return _plugin_root() / "config" / "antigravity_model_map.json"


def _find_repo_root() -> Path:
    """Locate repository root from script location or CWD, falling back to plugin root."""
    candidates = [Path(__file__).resolve().parent, Path.cwd().resolve()]
    for base in candidates:
        for parent in (base, *base.parents):
            if (parent / "utente").is_dir() or (parent / ".git").exists():
                return parent
    return Path(__file__).resolve().parent.parent


def resolve_state_path(config: dict[str, Any], cli_state_file: str | None) -> Path:
    """Resolve state file path from CLI override or config.state_file."""
    if cli_state_file:
        p = Path(cli_state_file)
        return p if p.is_absolute() else (Path.cwd() / p).resolve()
    raw = str(config.get("state_file") or "utente/config/antigravity_model_state.json")
    p = Path(raw)
    if p.is_absolute():
        return p
    return (_find_repo_root() / p).resolve()


def load_config(config_path: Path) -> dict[str, Any]:
    """Load and validate the JSON model map."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Configurazione non trovata: {config_path}")
    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data.get("models"), dict) or not data["models"]:
        raise ValueError(f"Nessun modello definito in 'models' dentro {config_path}")
    return data


def _normalize_model_text(text: str) -> str:
    """Normalize case, parentheses and whitespace for model/alias matching."""
    cleaned = re.sub(r"[()]+", " ", text)
    return " ".join(cleaned.split()).casefold()


def _normalize_verify_token(text: str) -> str:
    """Normalize text for OCR-tolerant verify-code matching (uppercase, no spaces/hyphens)."""
    return re.sub(r"[\s\-]+", "", text.upper())


def _entry_cy(entry: dict[str, Any]) -> float | None:
    """Extract vertical center coordinate (cy) from an OCR line entry."""
    cy_raw = entry.get("cy")
    if isinstance(cy_raw, (int, float)):
        return float(cy_raw)
    y_raw, h_raw = entry.get("y"), entry.get("h")
    if isinstance(y_raw, (int, float)) and isinstance(h_raw, (int, float)):
        return float(y_raw) + (float(h_raw) / 2.0)
    return None


def find_verify_code_in_ocr_lines(
    verify_code: str,
    lines: list[dict[str, Any]],
    model_cy: int,
) -> dict[str, Any] | None:
    """Search for verify_code in OCR lines strictly above the model bar (cy < model_cy)."""
    needle = _normalize_verify_token(verify_code)
    if not needle or not lines:
        return None
    for entry in lines:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        entry_cy = _entry_cy(entry)
        if entry_cy is None or entry_cy >= model_cy:
            continue
        if needle in _normalize_verify_token(text):
            return {
                "ocr_text": text,
                "cy": int(round(entry_cy)),
                "cx": entry.get("cx"),
            }
    return None


def resolve_model_name(models: dict[str, Any], raw_name: str) -> tuple[str, dict[str, Any]] | None:
    """Lookup against canonical model names and aliases (case/space/parentheses-insensitive)."""
    needle_exact = raw_name.strip().casefold()
    needle_norm = _normalize_model_text(raw_name)
    if not needle_norm:
        return None

    # 1. Exact canonical key
    for key, spec in models.items():
        if key.strip().casefold() == needle_exact:
            return key, spec

    # 2. Exact alias
    for key, spec in models.items():
        for alias in spec.get("aliases") or []:
            if isinstance(alias, str) and alias.strip().casefold() == needle_exact:
                return key, spec

    # 3. Normalized canonical key
    for key, spec in models.items():
        if _normalize_model_text(key) == needle_norm:
            return key, spec

    # 4. Normalized alias
    for key, spec in models.items():
        for alias in spec.get("aliases") or []:
            if isinstance(alias, str) and _normalize_model_text(alias) == needle_norm:
                return key, spec

    return None


def _iter_model_patterns(models: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """Build normalized (phrase, canonical_name, is_canonical) patterns sorted longest-first."""
    seen: dict[str, tuple[str, bool]] = {}
    for key, spec in models.items():
        norm_key = _normalize_model_text(key)
        if norm_key:
            seen[norm_key] = (key, True)
        for alias in spec.get("aliases") or []:
            if not isinstance(alias, str):
                continue
            norm_alias = _normalize_model_text(alias)
            if norm_alias and norm_alias not in seen:
                seen[norm_alias] = (key, False)
    patterns = [(phrase, canon, is_canon) for phrase, (canon, is_canon) in seen.items()]
    patterns.sort(key=lambda item: (-len(item[0]), 0 if item[2] else 1, item[1]))
    return patterns


@dataclass(frozen=True)
class WindowInfo:
    """Window metadata returned by ComputerUseWorker cu_list_windows."""

    hwnd: int
    hwnd_hex: str
    pid: int
    process_name: str
    title: str
    width: int
    height: int
    area: int
    z_index: int
    state: str
    flags: str


def find_worker_executable(plugin_root: Path | None = None) -> Path | None:
    """Locate ComputerUseWorker_*.exe in bin/cache (newest first) or bin/prebuilt/ComputerUseWorker.exe."""
    root = plugin_root or _plugin_root()
    cache_dir = root / "bin" / "cache"
    if cache_dir.is_dir():
        cached = [p for p in cache_dir.glob("ComputerUseWorker_*.exe") if p.is_file()]
        if cached:
            cached.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            return cached[0]
    prebuilt = root / "bin" / "prebuilt" / "ComputerUseWorker.exe"
    if prebuilt.is_file():
        return prebuilt
    return None


def _get_window_height(hwnd: int, ocr_result: dict[str, Any]) -> int:
    bounds = ocr_result.get("window_bounds")
    if isinstance(bounds, dict):
        h = bounds.get("h")
        if isinstance(h, (int, float)) and h > 0:
            return int(h)
    return 0


class WorkerSession:
    """Reusable NDJSON stdio client for ComputerUseWorker.exe (runs on WinSta0\\Default)."""

    def __init__(self, worker_exe: Path, timeout_s: float = 20.0) -> None:
        self.worker_exe = worker_exe
        self.timeout_s = timeout_s
        self._proc: subprocess.Popen[str] | None = None
        self._next_id = 1
        self._stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._stderr_chunks: list[str] = []

    def __enter__(self) -> WorkerSession:
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def start(self) -> None:
        if self._proc is not None:
            return
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        self._proc = subprocess.Popen(
            [str(self.worker_exe)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        assert self._proc.stdout is not None
        assert self._proc.stderr is not None

        def _read_stdout() -> None:
            assert self._proc is not None and self._proc.stdout is not None
            try:
                for line in self._proc.stdout:
                    self._stdout_queue.put(line)
            finally:
                self._stdout_queue.put(None)

        def _read_stderr() -> None:
            assert self._proc is not None and self._proc.stderr is not None
            for line in self._proc.stderr:
                if line.strip():
                    self._stderr_chunks.append(line.strip())

        self._reader_thread = threading.Thread(target=_read_stdout, daemon=True)
        self._reader_thread.start()
        threading.Thread(target=_read_stderr, daemon=True).start()

    def request(self, command: str, params: dict[str, Any] | None = None, timeout_s: float | None = None) -> dict[str, Any]:
        self.start()
        assert self._proc is not None and self._proc.stdin is not None
        if self._proc.poll() is not None:
            err_hint = "; ".join(self._stderr_chunks) or f"exit_code={self._proc.returncode}"
            raise RuntimeError(f"{self.worker_exe.name} terminato inattesamente ({err_hint})")

        req_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": req_id, "command": command, "params": params or {}}, ensure_ascii=False)
        self._proc.stdin.write(payload + "\n")
        self._proc.stdin.flush()

        deadline = time.monotonic() + (timeout_s if timeout_s is not None else self.timeout_s)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"Timeout worker ({self.timeout_s:.0f}s) su {command} ({self.worker_exe.name})")
            try:
                raw_line = self._stdout_queue.get(timeout=remaining)
            except queue.Empty as exc:
                raise RuntimeError(f"Timeout worker ({self.timeout_s:.0f}s) su {command} ({self.worker_exe.name})") from exc

            if raw_line is None:
                err_hint = "; ".join(self._stderr_chunks) or f"exit_code={self._proc.poll()}"
                raise RuntimeError(f"Pipe stdout chiuso da {self.worker_exe.name} durante {command} ({err_hint})")

            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("id") == req_id and isinstance(obj.get("result"), dict):
                return obj["result"]

    def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        self._proc = None
        try:
            if proc.poll() is None and proc.stdin is not None:
                shutdown_msg = json.dumps({"id": self._next_id, "command": "shutdown", "params": {}}, ensure_ascii=False)
                self._next_id += 1
                proc.stdin.write(shutdown_msg + "\n")
                proc.stdin.flush()
                proc.stdin.close()
                proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def list_windows(self, process_filter: str, title_filter: str) -> WindowInfo | None:
        """Query WinSta0\\Default windows via cu_list_windows and pick the primary main window."""
        rows: list[str] = []
        if process_filter.strip():
            res = self.request(
                "cu_list_windows",
                {
                    "process": process_filter.strip(),
                    "exclude_harness": False,
                    "include_untitled": True,
                    "include_minimized": True,
                },
            )
            if res.get("ok") and isinstance(res.get("windows"), list):
                rows = [r for r in res["windows"] if isinstance(r, str)]

        if not rows and title_filter.strip():
            res = self.request(
                "cu_list_windows",
                {
                    "title": title_filter.strip(),
                    "exclude_harness": False,
                    "include_untitled": True,
                    "include_minimized": True,
                },
            )
            if res.get("ok") and isinstance(res.get("windows"), list):
                rows = [r for r in res["windows"] if isinstance(r, str)]

        candidates: list[WindowInfo] = []
        for row in rows:
            parsed = _parse_window_row(row)
            if parsed is not None:
                candidates.append(parsed)

        if not candidates:
            return None

        candidates.sort(
            key=lambda w: (
                1 if w.title.strip() else 0,
                w.area,
                0 if w.state == "minimized" else 1,
                1 if "fg" in w.flags.split(",") else 0,
                -w.z_index,
            ),
            reverse=True,
        )
        return candidates[0]

    def ocr_window(self, hwnd: int, timeout_s: float = 20.0) -> dict[str, Any]:
        """Run zero-focus cu_ocr_window on hwnd via ComputerUseWorker."""
        res = self.request("cu_ocr_window", {"hwnd": f"0x{hwnd:X}"}, timeout_s=timeout_s)
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "cu_ocr_window ha restituito ok=false"))
        return res

    def physical_click(
        self,
        hwnd: int,
        x: int,
        y: int,
        is_screen_coords: bool = False,
        confirm_foreground_intrusion: bool = True,
        restore_z_order: bool = True,
        restore_cursor: bool = True,
        post_keys: list[str] | None = None,
        post_key_initial_delay_ms: int = 120,
        post_key_interval_ms: int = 35,
        reason: str = "ANTIGRAVITY_MODEL_SWITCH_ATOMIC",
    ) -> dict[str, Any]:
        """Invoke atomic cu_physical_click (with optional post_keys) on hwnd via ComputerUseWorker."""
        params: dict[str, Any] = {
            "hwnd": f"0x{hwnd:X}",
            "x": int(x),
            "y": int(y),
            "is_screen_coords": is_screen_coords,
            "confirm_foreground_intrusion": confirm_foreground_intrusion,
            "restore_z_order": restore_z_order,
            "restore_cursor": restore_cursor,
            "reason": reason,
        }
        if post_keys:
            params["post_keys"] = list(post_keys)
            params["post_key_initial_delay_ms"] = int(post_key_initial_delay_ms)
            params["post_key_interval_ms"] = int(post_key_interval_ms)
        res = self.request("cu_physical_click", params)
        if res.get("ok") is not True:
            detail = res.get("error") or res.get("reason") or res.get("message") or json.dumps(res, ensure_ascii=False)
            raise RuntimeError(f"cu_physical_click fallita (ok={res.get('ok')!r}): {detail}")
        return res


def _parse_window_row(row: str) -> WindowInfo | None:
    """Parse 'hwnd|pid|proc|title|rect|z|state[|flags]' emitted by cu_list_windows."""
    parts = row.split("|")
    if len(parts) < 7:
        return None
    hwnd_str = parts[0].strip()
    try:
        hwnd = int(hwnd_str, 16)
    except ValueError:
        return None
    try:
        pid = int(parts[1].strip())
    except ValueError:
        pid = 0
    proc_name = parts[2].strip()
    title = parts[3].strip()
    width = 0
    height = 0
    rect_parts = [p.strip() for p in parts[4].split(",")]
    if len(rect_parts) >= 4:
        try:
            width = max(0, int(rect_parts[2]))
            height = max(0, int(rect_parts[3]))
        except ValueError:
            width = 0
            height = 0
    try:
        z_index = int(parts[5].strip())
    except ValueError:
        z_index = 9999
    state = parts[6].strip().casefold()
    flags = parts[7].strip() if len(parts) >= 8 else ""
    return WindowInfo(
        hwnd=hwnd,
        hwnd_hex=f"0x{hwnd:X}",
        pid=pid,
        process_name=proc_name,
        title=title,
        width=width,
        height=height,
        area=width * height,
        z_index=z_index,
        state=state,
        flags=flags,
    )


def match_model_in_ocr_lines(
    models: dict[str, Any],
    lines: list[dict[str, Any]],
    window_height: int,
) -> dict[str, Any] | None:
    """Match the longest/most-specific model name or alias in OCR lines, prioritizing cy >= height * 0.65."""
    patterns = _iter_model_patterns(models)
    if not patterns or not lines:
        return None

    bottom_threshold = window_height * 0.65 if window_height > 0 else 0.0
    bottom_lines: list[dict[str, Any]] = []
    other_lines: list[dict[str, Any]] = []

    for entry in lines:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        cy_val = entry.get("cy")
        if isinstance(cy_val, (int, float)) and cy_val >= bottom_threshold:
            bottom_lines.append(entry)
        else:
            other_lines.append(entry)

    def _find_best(subset: list[dict[str, Any]], region_label: str) -> dict[str, Any] | None:
        if not subset:
            return None
        normalized_subset = [
            (entry, _normalize_model_text(str(entry.get("text") or "")))
            for entry in subset
        ]
        best_len = -1
        best_match: dict[str, Any] | None = None
        best_cy = -1.0
        best_is_canon = False

        for norm_phrase, canonical_name, is_canon in patterns:
            phrase_len = len(norm_phrase)
            if best_len > phrase_len:
                break
            regex = re.compile(rf"(?<![a-z0-9]){re.escape(norm_phrase)}(?![a-z0-9])")
            for entry, norm_line in normalized_subset:
                if not regex.search(norm_line):
                    continue
                cy_raw = entry.get("cy")
                cy_num = float(cy_raw) if isinstance(cy_raw, (int, float)) else -1.0
                better = False
                if phrase_len > best_len:
                    better = True
                elif phrase_len == best_len:
                    if cy_num > best_cy or (cy_num == best_cy and is_canon and not best_is_canon):
                        better = True
                if better:
                    best_len = phrase_len
                    best_cy = cy_num
                    best_is_canon = is_canon
                    cx_raw = entry.get("cx")
                    if not isinstance(cx_raw, (int, float)):
                        x_raw, w_raw = entry.get("x"), entry.get("w")
                        if isinstance(x_raw, (int, float)) and isinstance(w_raw, (int, float)):
                            cx_raw = x_raw + (w_raw / 2.0)
                    cy_center = cy_raw
                    if not isinstance(cy_center, (int, float)):
                        y_raw, h_raw = entry.get("y"), entry.get("h")
                        if isinstance(y_raw, (int, float)) and isinstance(h_raw, (int, float)):
                            cy_center = y_raw + (h_raw / 2.0)
                    best_match = {
                        "model": canonical_name,
                        "ocr_text": str(entry.get("text") or ""),
                        "cx": int(round(cx_raw)) if isinstance(cx_raw, (int, float)) else None,
                        "cy": int(round(cy_center)) if isinstance(cy_center, (int, float)) else None,
                        "region": region_label,
                        "matched_phrase": norm_phrase,
                    }
        return best_match

    return _find_best(bottom_lines, "bottom") or _find_best(other_lines, "fallback")


def find_antigravity_window(worker: WorkerSession, config: dict[str, Any]) -> WindowInfo:
    """Resolve the primary Antigravity window on WinSta0\\Default via ComputerUseWorker."""
    proc_name = str(config.get("process_name") or "Antigravity")
    title_hint = str(config.get("window_title_contains") or "Antigravity")
    win = worker.list_windows(proc_name, title_hint)
    if win is None:
        raise RuntimeError(
            f"Finestra Antigravity non trovata via ComputerUseWorker (process_name~={proc_name!r}, title~={title_hint!r})."
        )
    return win


def try_detect_current_model_ocr(
    config: dict[str, Any],
    worker: WorkerSession | None = None,
    win: WindowInfo | None = None,
) -> tuple[str | None, dict[str, Any] | None, str | None]:
    """Zero-focus OCR auto-detection of active model and (cx, cy) button coordinates from Antigravity window."""
    own_worker: WorkerSession | None = None
    active_worker = worker
    if active_worker is None:
        worker_exe = find_worker_executable()
        if worker_exe is None:
            return None, None, "ComputerUseWorker non trovato in bin/cache/ né in bin/prebuilt/"
        own_worker = WorkerSession(worker_exe)
        active_worker = own_worker

    try:
        if own_worker is not None:
            own_worker.start()
        target_win = win
        if target_win is None:
            try:
                target_win = find_antigravity_window(active_worker, config)
            except Exception as exc:
                return None, None, str(exc)

        try:
            ocr_res = active_worker.ocr_window(target_win.hwnd)
        except Exception as exc:
            return None, None, f"esecuzione OCR fallita ({exc})"

        lines = ocr_res.get("lines")
        if not isinstance(lines, list) or not lines:
            return None, None, "OCR non ha restituito righe di testo dalla finestra Antigravity"

        win_height = _get_window_height(target_win.hwnd, ocr_res) or target_win.height
        match = match_model_in_ocr_lines(config["models"], lines, win_height)
        if match is None:
            return None, None, f"nessun modello o alias riconosciuto nelle {len(lines)} righe OCR"

        if match.get("cx") is None or match.get("cy") is None:
            return None, None, f"riga OCR per '{match['model']}' priva di coordinate window-relative (cx, cy)"

        match["hwnd"] = target_win.hwnd
        match["hwnd_hex"] = target_win.hwnd_hex
        match["process_name"] = target_win.process_name
        match["window_title"] = target_win.title
        match["window_height"] = win_height
        match["worker_exe"] = str(active_worker.worker_exe)
        match["lines"] = lines
        return match["model"], match, None
    finally:
        if own_worker is not None:
            own_worker.close()


def try_detect_current_model_uia(config: dict[str, Any]) -> str | None:
    """Best-effort read-only check; returns None when UIA cannot read Electron canvas."""
    # Passive UIA inspection confirmed Antigravity Electron exposes an opaque canvas
    # (only the window frame and 3 caption buttons). Hook left for future UIA support.
    if not config.get("uia_autodetect_supported", False):
        return None
    return None


def format_sequence(cx: int, cy: int, down: int, right: int, sub_down: int = 0) -> str:
    """Format the exact click + keyboard navigation sequence for display."""
    parts = [f"Click({cx}, {cy})"]
    if down > 0:
        parts.append(f"Down x{down}")
    if right > 0:
        parts.append(f"Right x{right}")
    if sub_down > 0:
        parts.append(f"Down x{sub_down}")
    parts.append("Enter")
    return " -> ".join(parts)


def build_execution_plan(
    win: WindowInfo,
    config: dict[str, Any],
    cx: int,
    cy: int,
    down: int,
    right: int,
    sub_down: int = 0,
) -> list[dict[str, Any]]:
    """Build the single atomic cu_physical_click + post_keys execution plan (< 450ms)."""
    delays = config.get("delays_ms") or {}
    initial_delay_ms = max(0, int(delays.get("post_key_initial_delay_ms", 120)))
    interval_ms = max(0, int(delays.get("post_key_interval_ms", 35)))

    post_keys: list[str] = []
    post_keys.extend(["DOWN"] * max(0, down))
    post_keys.extend(["RIGHT"] * max(0, right))
    post_keys.extend(["DOWN"] * max(0, sub_down))
    post_keys.append("ENTER")

    return [
        {
            "transport": "cu_physical_click",
            "label": f"Switch atomico modello via click OCR ({cx}, {cy}) + post_keys ({len(post_keys)} tasti)",
            "params": {
                "hwnd": win.hwnd_hex,
                "x": int(cx),
                "y": int(cy),
                "is_screen_coords": False,
                "confirm_foreground_intrusion": True,
                "restore_z_order": True,
                "restore_cursor": True,
                "post_keys": post_keys,
                "post_key_initial_delay_ms": initial_delay_ms,
                "post_key_interval_ms": interval_ms,
                "reason": "ANTIGRAVITY_MODEL_SWITCH_ATOMIC",
            },
        }
    ]


def print_dry_run_plan(win: WindowInfo, plan: list[dict[str, Any]]) -> None:
    """Print resolved target window and atomic cu_physical_click(post_keys) command."""
    print(
        f"[DRY-RUN] Finestra rilevata via ComputerUseWorker: {win.hwnd_hex} "
        f"({win.process_name} | {win.title!r} | {win.width}x{win.height} | state={win.state})"
    )
    print(
        "[DRY-RUN] Modalita' atomica: 1 sola chiamata cu_physical_click su (cx, cy) OCR con post_keys, "
        "InputLockGuard Stato 2, Micro-Idle 400ms e restore_z_order=true + restore_cursor=true."
    )
    print(f"[DRY-RUN] Comandi preparati ({len(plan)} step):")
    for idx, step in enumerate(plan, start=1):
        payload_json = json.dumps(step["params"], ensure_ascii=False)
        print(f"  {idx:02d}. {step['transport']} {payload_json}  # {step['label']}")


def execute_model_switch(
    worker: WorkerSession,
    win: WindowInfo,
    config: dict[str, Any],
    cx: int,
    cy: int,
    down: int,
    right: int,
    sub_down: int = 0,
) -> WindowInfo:
    """Execute atomic Antigravity model switch via single cu_physical_click(post_keys) call."""
    plan = build_execution_plan(win, config, cx, cy, down, right, sub_down)
    params = plan[0]["params"]
    res = worker.physical_click(
        hwnd=win.hwnd,
        x=int(params["x"]),
        y=int(params["y"]),
        is_screen_coords=bool(params.get("is_screen_coords", False)),
        confirm_foreground_intrusion=bool(params.get("confirm_foreground_intrusion", True)),
        restore_z_order=bool(params.get("restore_z_order", True)),
        restore_cursor=bool(params.get("restore_cursor", True)),
        post_keys=list(params.get("post_keys") or []),
        post_key_initial_delay_ms=int(params.get("post_key_initial_delay_ms", 120)),
        post_key_interval_ms=int(params.get("post_key_interval_ms", 35)),
        reason=str(params.get("reason", "ANTIGRAVITY_MODEL_SWITCH_ATOMIC")),
    )
    if res.get("ok") is not True:
        detail = res.get("error") or res.get("reason") or res.get("message") or json.dumps(res, ensure_ascii=False)
        raise RuntimeError(f"cu_physical_click fallita (ok={res.get('ok')!r}): {detail}")
    return win


def cmd_list(config: dict[str, Any]) -> int:
    models: dict[str, Any] = config["models"]
    print(f"Modelli configurati ({len(models)}) — apertura menu: click OCR (cx, cy)")
    for name, spec in models.items():
        down = int(spec.get("down", 0))
        right = int(spec.get("right", 0))
        sub_down = int(spec.get("sub_down", 0))
        calibrated = spec.get("calibrated", True)
        tag = "calibrato" if calibrated else "segnaposto"
        aliases = [a for a in (spec.get("aliases") or []) if isinstance(a, str) and a.strip()]
        alias_str = f" | alias: {', '.join(aliases)}" if aliases else ""
        note = f" | {spec['notes']}" if spec.get("notes") else ""
        print(f"  - {name} [{tag}]: Down x{down}, Right x{right}, SubDown x{sub_down}{alias_str}{note}")
    return 0


def cmd_switch(
    config: dict[str, Any],
    target_raw: str,
    current_raw: str | None,
    state_path: Path,
    dry_run: bool,
    verify_code: str | None = None,
    strict: bool = False,
    allow_fullscreen: bool = False,
) -> int:
    models: dict[str, Any] = config["models"]
    resolved_target = resolve_model_name(models, target_raw)
    if resolved_target is None:
        available = ", ".join(models.keys())
        print(f"[ERRORE] Modello target sconosciuto: {target_raw!r}. Disponibili: {available}", file=sys.stderr)
        return 2
    target_name, target_spec = resolved_target

    if not allow_fullscreen and not dry_run:
        fs_active, fs_reason = is_user_in_fullscreen()
        if fs_active:
            print(f"[SKIP] Utente in fullscreen ({fs_reason}): switch modello saltato per sicurezza.")
            return 0

    worker_exe = find_worker_executable()
    if worker_exe is None:
        print("[ERRORE] ComputerUseWorker non trovato in bin/cache/ né in bin/prebuilt/", file=sys.stderr)
        return 2

    with WorkerSession(worker_exe) as worker:
        try:
            win = find_antigravity_window(worker, config)
        except Exception as exc:
            print(f"[ERRORE] {exc}", file=sys.stderr)
            return 2

        detected, ocr_info, ocr_err = try_detect_current_model_ocr(config, worker=worker, win=win)
        if detected is None or ocr_info is None:
            reason = ocr_err or "rilevamento OCR non riuscito"
            print(
                f"[ERRORE] Scansione OCR fallita su finestra {win.hwnd_hex}: impossibile ricavare "
                f"le coordinate (cx, cy) del pulsante modello ({reason}).",
                file=sys.stderr,
            )
            return 2

        cx = int(ocr_info["cx"])
        cy = int(ocr_info["cy"])

        if current_raw is None:
            print(
                f"[OCR] Modello attuale rilevato: '{detected}' "
                f"(testo OCR: {ocr_info['ocr_text']!r}, fascia={ocr_info['region']}, "
                f"cx={cx}, cy={cy}/{ocr_info['window_height']}, finestra={win.hwnd_hex})"
            )
            current_raw = detected
        else:
            print(
                f"[OCR] Pulsante modello localizzato per click: cx={cx}, cy={cy}/{ocr_info['window_height']} "
                f"(testo OCR: {ocr_info['ocr_text']!r} -> '{detected}', fascia={ocr_info['region']}, finestra={win.hwnd_hex})"
            )

        resolved_current = resolve_model_name(models, current_raw)
        if resolved_current is None:
            available = ", ".join(models.keys())
            print(f"[ERRORE] Modello --current sconosciuto: {current_raw!r}. Disponibili: {available}", file=sys.stderr)
            return 2
        current_name, _ = resolved_current

        if not target_spec.get("calibrated", True):
            print(f"[AVVISO] '{target_name}' è marcato calibrated=false (segnaposto): verifica down/right/sub_down nel menu modello.", file=sys.stderr)

        down = int(target_spec.get("down", 0))
        right = int(target_spec.get("right", 0))
        sub_down = int(target_spec.get("sub_down", 0))
        seq_str = format_sequence(cx, cy, down, right, sub_down)

        if current_name == target_name:
            print(f"[NO-OP] Finestra: {win.hwnd_hex} ({win.process_name} | {win.title!r})")
            print(f"[NO-OP] Il modello corrente è già '{target_name}'. Nessun click/tasto da inviare.")
            return 0

        verify_token = verify_code.strip() if isinstance(verify_code, str) and verify_code.strip() else None
        if verify_token is not None:
            verify_match = find_verify_code_in_ocr_lines(verify_token, ocr_info.get("lines") or [], cy)
            if verify_match is None:
                print(
                    f"[SKIP] Codice di controllo '{verify_token}' non visibile nella chat attiva: "
                    "switch saltato per sicurezza."
                )
                return 3 if strict else 0
            print(
                f"[VERIFY] Codice di controllo '{verify_token}' confermato sopra la barra modello "
                f"(testo OCR: {verify_match['ocr_text']!r}, cy={verify_match['cy']} < model_cy={cy})."
            )

        payload: dict[str, Any] = {
            "previous_model": current_name,
            "target_model": target_name,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if verify_token is not None:
            payload["verify_code"] = verify_token

        if dry_run:
            if not allow_fullscreen:
                fs_active, fs_reason = is_user_in_fullscreen(target_hwnd=win.hwnd)
                fs_status = f"ATTIVO ({fs_reason})" if fs_active else "libero"
                print(f"[DRY-RUN] Fullscreen Guard: {fs_status}")
            plan = build_execution_plan(win, config, cx, cy, down, right, sub_down)
            print(f"[DRY-RUN] Cambio modello: '{current_name}' -> '{target_name}'")
            print(f"[DRY-RUN] Sequenza azioni: {seq_str}")
            print_dry_run_plan(win, plan)
            print(f"[DRY-RUN] State file (NON scritto): {state_path}")
            print(f"[DRY-RUN] Contenuto stato previsto: {json.dumps(payload, ensure_ascii=False)}")
            return 0

        if not allow_fullscreen:
            fs_active, fs_reason = is_user_in_fullscreen(target_hwnd=win.hwnd)
            if fs_active:
                print(f"[SKIP] Utente in fullscreen ({fs_reason}): switch modello saltato per sicurezza.")
                return 0

        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        try:
            execute_model_switch(worker, win, config, cx, cy, down, right, sub_down)
        except Exception as exc:
            print(f"[ERRORE] {exc}", file=sys.stderr)
            return 2
        print(f"[OK] Modello cambiato: '{current_name}' -> '{target_name}' | Sequenza: {seq_str}")
        print(f"[OK] Finestra: {win.hwnd_hex} ({win.process_name} | {win.title}) | Stato salvato in: {state_path}")
        return 0


def cmd_restore(
    config: dict[str, Any],
    state_path: Path,
    dry_run: bool,
    verify_code: str | None = None,
    strict: bool = False,
    allow_fullscreen: bool = False,
) -> int:
    if not state_path.is_file():
        print(f"[ERRORE] State file non trovato per --restore: {state_path}", file=sys.stderr)
        return 2

    if not allow_fullscreen and not dry_run:
        fs_active, fs_reason = is_user_in_fullscreen()
        if fs_active:
            print(
                f"[SKIP] Utente in fullscreen ({fs_reason}): ripristino modello saltato per sicurezza. "
                f"State file NON rimosso: {state_path}"
            )
            return 0

    try:
        state_data = json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"[ERRORE] State file JSON non valido ({state_path}): {exc}", file=sys.stderr)
        return 2

    prev_raw = state_data.get("previous_model")
    if not isinstance(prev_raw, str) or not prev_raw.strip():
        print(f"[ERRORE] Campo 'previous_model' mancante nello state file: {state_path}", file=sys.stderr)
        return 2

    models: dict[str, Any] = config["models"]
    resolved_prev = resolve_model_name(models, prev_raw)
    if resolved_prev is None:
        available = ", ".join(models.keys())
        print(
            f"[ERRORE] Modello 'previous_model' ({prev_raw!r}) non presente nella mappa. Disponibili: {available}",
            file=sys.stderr,
        )
        return 2

    prev_name, prev_spec = resolved_prev
    down = int(prev_spec.get("down", 0))
    right = int(prev_spec.get("right", 0))
    sub_down = int(prev_spec.get("sub_down", 0))

    worker_exe = find_worker_executable()
    if worker_exe is None:
        print("[ERRORE] ComputerUseWorker non trovato in bin/cache/ né in bin/prebuilt/", file=sys.stderr)
        return 2

    with WorkerSession(worker_exe) as worker:
        try:
            win = find_antigravity_window(worker, config)
        except Exception as exc:
            print(f"[ERRORE] {exc}", file=sys.stderr)
            return 2

        detected, ocr_info, ocr_err = try_detect_current_model_ocr(config, worker=worker, win=win)
        if detected is None or ocr_info is None:
            reason = ocr_err or "rilevamento OCR non riuscito"
            print(
                f"[ERRORE] Scansione OCR fallita su finestra {win.hwnd_hex} durante --restore: "
                f"impossibile ricavare le coordinate (cx, cy) del pulsante modello ({reason}).",
                file=sys.stderr,
            )
            return 2

        cx = int(ocr_info["cx"])
        cy = int(ocr_info["cy"])
        seq_str = format_sequence(cx, cy, down, right, sub_down)
        print(
            f"[OCR] Pulsante modello localizzato per ripristino: cx={cx}, cy={cy}/{ocr_info['window_height']} "
            f"(testo OCR: {ocr_info['ocr_text']!r} -> '{detected}', fascia={ocr_info['region']}, finestra={win.hwnd_hex})"
        )

        effective_verify_code: str | None = None
        if verify_code is not None:
            effective_verify_code = verify_code.strip() or None
        else:
            saved_code = state_data.get("verify_code")
            if isinstance(saved_code, str) and saved_code.strip():
                effective_verify_code = saved_code.strip()

        if effective_verify_code is not None:
            verify_match = find_verify_code_in_ocr_lines(effective_verify_code, ocr_info.get("lines") or [], cy)
            if verify_match is None:
                print(
                    f"[SKIP] Codice di controllo '{effective_verify_code}' non visibile nella chat attiva: "
                    f"ripristino saltato per sicurezza. State file NON rimosso: {state_path}"
                )
                return 3 if strict else 0
            print(
                f"[VERIFY] Codice di controllo '{effective_verify_code}' confermato sopra la barra modello "
                f"(testo OCR: {verify_match['ocr_text']!r}, cy={verify_match['cy']} < model_cy={cy})."
            )

        if dry_run:
            if not allow_fullscreen:
                fs_active, fs_reason = is_user_in_fullscreen(target_hwnd=win.hwnd)
                fs_status = f"ATTIVO ({fs_reason})" if fs_active else "libero"
                print(f"[DRY-RUN] Fullscreen Guard: {fs_status}")
            plan = build_execution_plan(win, config, cx, cy, down, right, sub_down)
            print(f"[DRY-RUN] Ripristino modello precedente: '{prev_name}' (da {state_path})")
            print(f"[DRY-RUN] Sequenza azioni: {seq_str}")
            print_dry_run_plan(win, plan)
            print(f"[DRY-RUN] Azione su state file (NON eseguita): rimozione di {state_path}")
            return 0

        if not allow_fullscreen:
            fs_active, fs_reason = is_user_in_fullscreen(target_hwnd=win.hwnd)
            if fs_active:
                print(
                    f"[SKIP] Utente in fullscreen ({fs_reason}): ripristino modello saltato per sicurezza. "
                    f"State file NON rimosso: {state_path}"
                )
                return 0

        try:
            execute_model_switch(worker, win, config, cx, cy, down, right, sub_down)
        except Exception as exc:
            print(f"[ERRORE] {exc}", file=sys.stderr)
            return 2
        state_path.unlink(missing_ok=True)
        print(f"[OK] Modello ripristinato a '{prev_name}' | Sequenza: {seq_str}")
        print(f"[OK] Finestra: {win.hwnd_hex} ({win.process_name} | {win.title}) | State file rimosso: {state_path}")
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cambia o ripristina il modello AI nella UI di Antigravity tramite ComputerUseWorker + WinSta0\\Default."
    )
    parser.add_argument("--to", dest="target", help="Modello target da selezionare (es. 'Hydrogen Low').")
    parser.add_argument("--current", dest="current", help="Modello attuale da salvare nello state file per --restore.")
    parser.add_argument("--restore", action="store_true", help="Ripristina previous_model dallo state file.")
    parser.add_argument("--list", action="store_true", help="Elenca i modelli configurati nella mappa.")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza toccare UI né state file.")
    parser.add_argument(
        "--verify-code",
        dest="verify_code",
        help="Codice di sicurezza atteso nell'OCR sopra la barra modello (accettato con --to e --restore).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Esce con codice 3 anziché 0 quando --verify-code non viene trovato.",
    )
    parser.add_argument(
        "--allow-fullscreen",
        "--no-fullscreen-guard",
        dest="allow_fullscreen",
        action="store_true",
        help="Disabilita la Fullscreen Guard (esegue lo switch/ripristino anche se una finestra e' a schermo intero).",
    )
    parser.add_argument("--config", help="Percorso alternativo per antigravity_model_map.json.")
    parser.add_argument("--state-file", help="Percorso alternativo per antigravity_model_state.json.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    config_path = Path(args.config).resolve() if args.config else _default_config_path()
    try:
        config = load_config(config_path)
    except Exception as exc:
        print(f"[ERRORE] Impossibile caricare la configurazione: {exc}", file=sys.stderr)
        return 2

    if args.list:
        return cmd_list(config)

    if args.restore and args.target:
        print("[ERRORE] Usa --restore oppure --to, non entrambi insieme.", file=sys.stderr)
        return 2

    state_path = resolve_state_path(config, args.state_file)

    if args.restore:
        return cmd_restore(
            config,
            state_path,
            args.dry_run,
            verify_code=args.verify_code,
            strict=args.strict,
            allow_fullscreen=args.allow_fullscreen,
        )

    if args.target:
        return cmd_switch(
            config,
            args.target,
            args.current,
            state_path,
            args.dry_run,
            verify_code=args.verify_code,
            strict=args.strict,
            allow_fullscreen=args.allow_fullscreen,
        )

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
