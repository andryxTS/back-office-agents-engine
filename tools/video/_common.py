"""Shared helpers for tools/video/ CLI scripts."""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union


def get_video_intermediates_dir(base_dir: Union[str, Path], create: bool = False) -> Path:
    """Return the `_intermedi` subfolder for temporary/intermediate video steps."""
    p = Path(base_dir) / "_intermedi"
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


def ensure_utf8_stdout() -> None:
    """Force UTF-8 stdout/stderr on Windows consoles."""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def get_ffmpeg() -> str:
    """Return path to ffmpeg executable (PATH first, then imageio-ffmpeg)."""
    ff = shutil.which("ffmpeg")
    if ff:
        return ff
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise RuntimeError(
            "ffmpeg non trovato nel PATH e pacchetto 'imageio-ffmpeg' assente. "
            "Installa con: python -m pip install imageio-ffmpeg"
        ) from exc


def parse_timestamp(ts: str) -> float:
    """Parse 'SS', 'MM:SS', 'HH:MM:SS' (with optional decimals) into seconds."""
    s = ts.strip()
    parts = s.split(":")
    if len(parts) == 1:
        return float(parts[0])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"Timestamp non valido: {ts!r}")


def format_timestamp(sec: float) -> str:
    """Format seconds as HH:MM:SS.mmm."""
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec - h * 3600 - m * 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def slug_timestamp(ts: str) -> str:
    """Format a user timestamp like '0:55' into '00-55' for filenames."""
    sec = int(round(parse_timestamp(ts)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h:02d}-{m:02d}-{s:02d}"
    return f"{m:02d}-{s:02d}"


def parse_aspect(aspect: str) -> Tuple[int, int]:
    """Return target (width, height) for common Instagram/YouTube/social aspect ratios."""
    a = aspect.strip().lower()
    if a in ("9:16", "reels", "stories", "shorts"):
        return (1080, 1920)
    if a in ("4:5", "feed", "portrait"):
        return (1080, 1350)
    if a in ("1:1", "square"):
        return (1080, 1080)
    if a in ("16:9", "youtube", "landscape"):
        return (1920, 1080)
    if a in ("3:4", "grid"):
        return (1080, 1440)
    if "x" in a:
        w, h = a.split("x", 1)
        return (int(w), int(h))
    raise ValueError(f"Aspect ratio non supportato: {aspect!r} (usa 9:16, 4:5, 1:1, 16:9, 3:4 o WxH)")


def add_brand_args(parser: argparse.ArgumentParser) -> None:
    """Register standard --brand / --format / --user-root CLI flags on any video tool."""
    parser.add_argument("--brand", default=None, help="Slug del Brand utente (opzionale; ometti per modalita rapida).")
    parser.add_argument("--format", dest="format_id", default=None, help="ID Format video (es. ig_reel_9x16, yt_long_16x9).")
    parser.add_argument("--user-root", default=None, help="Override esplicito della cartella utente <USER_ROOT>.")


def add_preview_args(parser: argparse.ArgumentParser) -> None:
    """Register standard --preview / --preview-size / --start / --end CLI flags on video renderers."""
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Modalita anteprima veloce (bassa risoluzione, ultrafast, crf 28) per iterazione rapida a 4 mani.",
    )
    parser.add_argument(
        "--preview-size",
        type=int,
        default=480,
        help="Lato corto massimo in px per --preview (default: 480, es. 480x854 in 9:16; 0 = risoluzione nativa).",
    )
    parser.add_argument(
        "--start",
        default=None,
        help="Timestamp inizio spezzone opzionale (SS, SS.ms, MM:SS o HH:MM:SS) per anteprima mirata.",
    )
    parser.add_argument(
        "--end",
        default=None,
        help="Timestamp fine spezzone opzionale (SS, SS.ms, MM:SS o HH:MM:SS) per anteprima mirata.",
    )


def parse_preview_range(
    start_str: Optional[str],
    end_str: Optional[str],
    duration: float,
) -> Tuple[float, float, bool]:
    """Parse optional --start/--end range clamped to [0, duration]. Returns (start_sec, end_sec, is_sliced)."""
    dur = max(0.0, float(duration or 0.0))
    if start_str is None and end_str is None:
        return (0.0, dur, False)
    seg_start = parse_timestamp(str(start_str)) if start_str is not None else 0.0
    if dur > 0.0:
        seg_start = max(0.0, min(seg_start, max(0.0, dur - 0.1)))
    else:
        seg_start = max(0.0, seg_start)
    seg_end = parse_timestamp(str(end_str)) if end_str is not None else dur
    if dur > 0.0:
        seg_end = min(dur, seg_end)
    if seg_end <= seg_start + 0.05:
        raise ValueError(
            f"Intervallo non valido: start={seg_start:.3f}s, end={seg_end:.3f}s (durata video={dur:.3f}s)."
        )
    return (seg_start, seg_end, True)


def preview_dims(w: int, h: int, short_side: int = 480) -> Tuple[int, int]:
    """Compute even (pw, ph) scaling the short side down to short_side while preserving aspect ratio."""
    w = max(2, int(w))
    h = max(2, int(h))
    if short_side <= 0 or min(w, h) <= short_side:
        return (w - (w % 2), h - (h % 2))
    scale = float(short_side) / float(min(w, h))
    pw = max(2, int(round(w * scale)))
    ph = max(2, int(round(h * scale)))
    return (pw - (pw % 2), ph - (ph % 2))


def preview_scale_filter(short_side: int = 480) -> str:
    """Return FFmpeg scale filter string for fast low-res preview (even dimensions)."""
    if short_side <= 0:
        return ""
    return f"scale='if(gt(iw,ih),-2,min({short_side},iw))':'if(gt(iw,ih),min({short_side},ih),-2)':flags=fast_bilinear"


def preview_encode_args() -> List[str]:
    """Return fast H.264 encoding flags for --preview renders."""
    return [
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "28",
        "-tune", "fastdecode",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]


def probe_video(video_path: str) -> Dict[str, Any]:
    """Probe basic video metadata (width, height, fps, duration, has_audio) using ffmpeg."""
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"File video non trovato: {video_path}")
    ff = get_ffmpeg()
    proc = subprocess.run(
        [ff, "-hide_banner", "-i", video_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    info = proc.stderr
    res: Dict[str, Any] = {"width": 0.0, "height": 0.0, "fps": 30.0, "duration": 0.0, "has_audio": False}

    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if m_dur:
        res["duration"] = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    m_vid = re.search(r"Stream #.*Video:.*?,\s*(\d{3,5})x(\d{3,5})", info)
    if m_vid:
        res["width"] = float(m_vid.group(1))
        res["height"] = float(m_vid.group(2))

    m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", info)
    if m_fps:
        res["fps"] = float(m_fps.group(1))

    res["has_audio"] = bool(re.search(r"Stream #.*Audio:", info))

    return res


def assert_safe_video_output_path(
    out_path: str,
    allow_cloud: bool = False,
    user_root: Optional[str] = None,
) -> None:
    """Block saving video files inside cloud-synced folders unless explicitly allowed."""
    if allow_cloud or os.environ.get("BACKOFFICE_ALLOW_CLOUD_VIDEO") == "1":
        return
    from tools import storage_guard

    res = storage_guard.check_large_file_destination(
        out_path,
        kind="video",
        user_root=user_root,
    )
    if res.get("allowed", True):
        return

    hints = []
    if res.get("configured_video_dir"):
        hints.append(f"Cartella Video locale configurata: '{res['configured_video_dir']}'.")
    else:
        sugg = [str(s.get("path")) for s in (res.get("suggestions") or [])[:3] if s.get("path")]
        if sugg:
            hints.append(f"Cartelle locali suggerite (no cloud): {', '.join(sugg)}.")
        hints.append("Esegui: python tools/storage_guard.py video-dir status --json")

    raise RuntimeError(
        f"[CLOUD_SYNCED_VIDEO_DEST] {res.get('reason', 'Destinazione sincronizzata con cloud.')} "
        f"{' '.join(hints)} (Override esplicito: --allow-cloud o BACKOFFICE_ALLOW_CLOUD_VIDEO=1)"
    )


# Re-export brand & dual-workspace helpers for convenience across tools/video/*
from tools.video._brand_store import (  # noqa: E402, F401
    atomic_write_json,
    ensure_user_video_workspace,
    load_effective_profile,
    load_safe_zones,
    resolve_portable_ref,
    resolve_user_root,
)
