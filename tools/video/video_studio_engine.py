"""Backend engine for the Video & Audio Studio MCP App plugin.

CLI protocol:
    python -u tools/video/video_studio_engine.py <action> --stdin

Reads a JSON object from stdin and prints a single JSON object to stdout (UTF-8).
Actions:
    - probe_and_waveform
    - extract_frame
    - export_edl_bundle
    - export_cut
    - list_media_files
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._common import (  # noqa: E402
    ensure_utf8_stdout,
    format_timestamp,
    get_ffmpeg,
)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
ALL_MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

BROWSER_SAFE_VIDEO_CODECS = {"h264", "avc1", "vp8", "vp9", "av1"}
BROWSER_SAFE_AUDIO_CODECS = {"aac", "mp3", "opus", "vorbis", "flac", "pcm_s16le", ""}


def _fmt_mmss_ms(sec: float) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:06.3f}"


def _slug_ms(sec: float) -> str:
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms >= 1000:
        ms = 999
    return f"{m:02d}-{s:02d}-{ms:03d}"


def _parse_hex_color(hex_color: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    c = (hex_color or "#ef4444").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (239, 68, 68, alpha)
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)
    except ValueError:
        return (239, 68, 68, alpha)


def _probe_media_full(path: str) -> Dict[str, Any]:
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File non trovato: {path}")

    ff = get_ffmpeg()
    proc = subprocess.run(
        [ff, "-hide_banner", "-i", path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    info = proc.stderr or ""
    stat = os.stat(path)
    ext = Path(path).suffix.lower()

    duration = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if m_dur:
        duration = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    has_video = False
    width = 0
    height = 0
    fps = 30.0
    video_codec = ""
    # Skip attached cover art / mjpeg thumbnails on audio files
    for line in info.splitlines():
        if "Stream #" in line and "Video:" in line and "attached pic" not in line.lower():
            m_vc = re.search(r"Video:\s*([a-zA-Z0-9_]+)", line)
            vc = m_vc.group(1).lower() if m_vc else ""
            if ext in AUDIO_EXTS and vc in ("mjpeg", "png", "bmp"):
                continue
            has_video = True
            video_codec = vc
            m_dim = re.search(r",\s*(\d{2,5})x(\d{2,5})", line)
            if m_dim:
                width = int(m_dim.group(1))
                height = int(m_dim.group(2))
            m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", line)
            if m_fps:
                fps = float(m_fps.group(1))
            break

    has_audio = False
    audio_codec = ""
    sample_rate = 0
    for line in info.splitlines():
        if "Stream #" in line and "Audio:" in line:
            has_audio = True
            m_ac = re.search(r"Audio:\s*([a-zA-Z0-9_]+)", line)
            if m_ac:
                audio_codec = m_ac.group(1).lower()
            m_sr = re.search(r"(\d{4,6})\s*Hz", line)
            if m_sr:
                sample_rate = int(m_sr.group(1))
            break

    media_type = "video" if has_video and ext not in AUDIO_EXTS else "audio"
    total_frames = int(round(duration * fps)) if media_type == "video" and fps > 0 else 0

    return {
        "sourcePath": str(Path(path).resolve()),
        "fileName": Path(path).name,
        "ext": ext,
        "mediaType": media_type,
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": round(fps, 3) if media_type == "video" else 0.0,
        "totalFrames": total_frames,
        "videoCodec": video_codec,
        "audioCodec": audio_codec,
        "hasAudio": has_audio,
        "sampleRate": sample_rate,
        "fileSizeBytes": int(stat.st_size),
        "mtimeMs": int(round(stat.st_mtime * 1000)),
    }


def _needs_browser_proxy(meta: Dict[str, Any]) -> bool:
    if meta["mediaType"] != "video":
        return False
    ext = meta["ext"]
    vc = (meta["videoCodec"] or "").lower()
    ac = (meta["audioCodec"] or "").lower()
    if ext in (".mkv", ".avi"):
        return True
    if vc and vc not in BROWSER_SAFE_VIDEO_CODECS:
        return True
    if ext == ".mov" and (vc != "h264" or (ac and ac not in ("aac", "mp3"))):
        return True
    return False


def _ensure_preview_proxy(meta: Dict[str, Any], proxy_dir: str) -> Tuple[str, bool]:
    if not _needs_browser_proxy(meta):
        return meta["sourcePath"], False

    os.makedirs(proxy_dir, exist_ok=True)
    key = f"{meta['sourcePath']}|{meta['fileSizeBytes']}|{meta['mtimeMs']}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    proxy_path = os.path.join(proxy_dir, f"{digest}_preview.mp4")
    if os.path.isfile(proxy_path) and os.path.getsize(proxy_path) > 1024:
        return proxy_path, True

    ff = get_ffmpeg()
    cmd = [
        ff, "-y", "-hide_banner", "-v", "error",
        "-i", meta["sourcePath"],
        "-vf", "scale=-2:'min(720,ih)'",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
        "-pix_fmt", "yuv420p",
    ]
    if meta["hasAudio"]:
        cmd += ["-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", proxy_path]

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not os.path.isfile(proxy_path):
        # Fallback to original if proxy fails
        return meta["sourcePath"], False
    return proxy_path, True


def _extract_waveform(path: str, duration: float, max_peaks: int = 6000) -> Dict[str, Any]:
    ff = get_ffmpeg()
    sr = 8000
    cmd = [
        ff, "-hide_banner", "-v", "error",
        "-i", path,
        "-vn", "-ac", "1", "-ar", str(sr),
        "-f", "s16le", "-",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    raw = proc.stdout or b""
    if len(raw) < 4:
        return {"peaks": [], "peaksPerSec": 0.0, "binDurationSec": 0.0}

    num_samples = len(raw) // 2
    eff_dur = duration if duration > 0 else (num_samples / float(sr))
    num_bins = min(max(400, int(round(eff_dur * 100))), max(400, int(max_peaks)))
    num_bins = min(num_bins, max(1, num_samples))

    try:
        import numpy as np  # type: ignore

        samples = np.frombuffer(raw[: num_samples * 2], dtype=np.int16).astype(np.float32)
        samples = np.abs(samples)
        # Split into num_bins chunks
        edges = np.linspace(0, num_samples, num_bins + 1, dtype=np.int64)
        peaks_f = np.zeros(num_bins, dtype=np.float32)
        for i in range(num_bins):
            a, b = int(edges[i]), int(edges[i + 1])
            if b > a:
                peaks_f[i] = float(samples[a:b].max())
        max_val = float(peaks_f.max()) if num_bins > 0 else 1.0
        if max_val <= 1e-6:
            max_val = 1.0
        peaks_u8 = np.clip(np.round((peaks_f / max_val) * 255.0), 0, 255).astype(np.int32).tolist()
    except Exception:
        import struct

        total = num_samples
        step = max(1, total // num_bins)
        peaks_raw: List[int] = []
        max_v = 1
        for i in range(0, total, step):
            chunk = raw[i * 2 : min(total, i + step) * 2]
            if not chunk:
                continue
            vals = struct.unpack(f"<{len(chunk)//2}h", chunk)
            pk = max(abs(v) for v in vals) if vals else 0
            peaks_raw.append(pk)
            if pk > max_v:
                max_v = pk
        peaks_u8 = [min(255, int(round((p / max_v) * 255))) for p in peaks_raw]
        num_bins = len(peaks_u8)

    bin_dur = eff_dur / float(max(1, num_bins))
    return {
        "peaks": peaks_u8,
        "peaksPerSec": round(num_bins / max(0.001, eff_dur), 3),
        "binDurationSec": round(bin_dur, 5),
    }


def action_probe_and_waveform(payload: Dict[str, Any]) -> Dict[str, Any]:
    path = str(payload.get("path") or "").strip()
    if not path:
        return {"ok": False, "error": "Percorso file mancante."}
    proxy_dir = str(payload.get("proxy_dir") or "").strip() or os.path.join(os.path.dirname(path), ".vs_proxies")
    max_peaks = int(payload.get("max_peaks") or 6000)

    meta = _probe_media_full(path)
    playback_path, is_proxy = _ensure_preview_proxy(meta, proxy_dir)
    meta["playbackPath"] = playback_path
    meta["isProxy"] = is_proxy

    if meta["hasAudio"]:
        waveform = _extract_waveform(meta["sourcePath"], meta["duration"], max_peaks=max_peaks)
    else:
        waveform = {"peaks": [], "peaksPerSec": 0.0, "binDurationSec": 0.0}

    return {"ok": True, "meta": meta, "waveform": waveform}


def _get_annotation_shapes(ann: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw_shapes = ann.get("shapes")
    if isinstance(raw_shapes, list) and len(raw_shapes) > 0:
        return [s for s in raw_shapes if isinstance(s, dict)]
    return [ann]


def _enrich_shape_px(shape_obj: Dict[str, Any], W: int, H: int) -> Optional[Dict[str, Any]]:
    if W <= 0 or H <= 0:
        return None
    shape = str(shape_obj.get("shape") or "rect").lower()
    if shape in ("rect", "ellipse", "textbox"):
        return {
            "x": int(round(float(shape_obj.get("x", 0)) * W)),
            "y": int(round(float(shape_obj.get("y", 0)) * H)),
            "w": int(round(float(shape_obj.get("w", 0)) * W)),
            "h": int(round(float(shape_obj.get("h", 0)) * H)),
        }
    if shape in ("arrow", "line"):
        return {
            "x1": int(round(float(shape_obj.get("x1", 0)) * W)),
            "y1": int(round(float(shape_obj.get("y1", 0)) * H)),
            "x2": int(round(float(shape_obj.get("x2", 0)) * W)),
            "y2": int(round(float(shape_obj.get("y2", 0)) * H)),
        }
    if shape == "freehand":
        pts = shape_obj.get("points") or []
        return {"points": [[int(round(p[0] * W)), int(round(p[1] * H))] for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]}
    return None


def _draw_dashed_rect(
    draw: Any,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color: Tuple[int, int, int, int],
    width: int,
    dash: int = 12,
    gap: int = 8,
) -> None:
    step = max(4, dash + gap)
    # Top & bottom horizontal edges
    cx = x0
    while cx < x1:
        nx = min(x1, cx + dash)
        draw.line([(cx, y0), (nx, y0)], fill=color, width=width)
        draw.line([(cx, y1), (nx, y1)], fill=color, width=width)
        cx += step
    # Left & right vertical edges
    cy = y0
    while cy < y1:
        ny = min(y1, cy + dash)
        draw.line([(x0, cy), (x0, ny)], fill=color, width=width)
        draw.line([(x1, cy), (x1, ny)], fill=color, width=width)
        cy += step


def _render_annotations_on_image(src_png: str, annotations: List[Dict[str, Any]], out_png: str) -> str:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    base = Image.open(src_png).convert("RGBA")
    W, H = base.size
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    font_size = max(14, int(round(min(W, H) * 0.028)))
    try:
        font = ImageFont.truetype("arial.ttf", font_size)
    except Exception:
        font = ImageFont.load_default()

    for idx, ann in enumerate(annotations, start=1):
        shapes = _get_annotation_shapes(ann)
        primary_color = str(ann.get("color") or (shapes[0].get("color") if shapes else "#ef4444") or "#ef4444")
        badge_bg = _parse_hex_color(primary_color, 235)
        ann_id = str(ann.get("id") or f"A{idx}")
        label = str(ann.get("label") or ann.get("text") or "").strip()

        anchor_x: Optional[int] = None
        anchor_y: Optional[int] = None

        def _consider_anchor(cx: float, cy: float) -> None:
            nonlocal anchor_x, anchor_y
            ix, iy = int(cx), max(4, int(cy) - font_size - 10)
            if anchor_y is None or iy < anchor_y or (iy == anchor_y and (anchor_x is None or ix < anchor_x)):
                anchor_x, anchor_y = ix, iy

        for sh in shapes:
            shape = str(sh.get("shape") or "rect").lower()
            color_hex = str(sh.get("color") or primary_color)
            sw_val = float(sh.get("strokeWidth") or ann.get("strokeWidth") or 2)
            stroke_px = max(2, int(round(sw_val * (W / 960.0))))
            stroke_rgba = _parse_hex_color(color_hex, 245)
            fill_rgba = _parse_hex_color(color_hex, 42)

            if shape in ("rect", "ellipse", "textbox"):
                x = float(sh.get("x", 0.1)) * W
                y = float(sh.get("y", 0.1)) * H
                w = float(sh.get("w", 0.2)) * W
                h = float(sh.get("h", 0.2)) * H
                x0, y0 = min(x, x + w), min(y, y + h)
                x1, y1 = max(x, x + w), max(y, y + h)
                _consider_anchor(x0, y0)
                if shape == "textbox":
                    draw.rectangle([x0, y0, x1, y1], fill=fill_rgba)
                    _draw_dashed_rect(draw, x0, y0, x1, y1, stroke_rgba, stroke_px)
                    ch = max(4, stroke_px * 2)
                    for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                        draw.rectangle([hx - ch, hy - ch, hx + ch, hy + ch], fill=stroke_rgba)
                elif shape == "rect":
                    draw.rectangle([x0, y0, x1, y1], fill=fill_rgba, outline=stroke_rgba, width=stroke_px)
                else:
                    draw.ellipse([x0, y0, x1, y1], fill=fill_rgba, outline=stroke_rgba, width=stroke_px)

            elif shape == "line":
                x1 = float(sh.get("x1", sh.get("x", 0.2))) * W
                y1 = float(sh.get("y1", sh.get("y", 0.2))) * H
                x2 = float(sh.get("x2", 0.5)) * W
                y2 = float(sh.get("y2", 0.5)) * H
                _consider_anchor(min(x1, x2), min(y1, y2))
                draw.line([x1, y1, x2, y2], fill=stroke_rgba, width=stroke_px)

            elif shape == "arrow":
                x1 = float(sh.get("x1", sh.get("x", 0.2))) * W
                y1 = float(sh.get("y1", sh.get("y", 0.2))) * H
                x2 = float(sh.get("x2", 0.5)) * W
                y2 = float(sh.get("y2", 0.5)) * H
                _consider_anchor(min(x1, x2), min(y1, y2))
                draw.line([x1, y1, x2, y2], fill=stroke_rgba, width=stroke_px)
                angle = math.atan2(y2 - y1, x2 - x1)
                head_len = max(10.0, stroke_px * 4.5)
                p1 = (x2, y2)
                p2 = (x2 - head_len * math.cos(angle - math.pi / 6), y2 - head_len * math.sin(angle - math.pi / 6))
                p3 = (x2 - head_len * math.cos(angle + math.pi / 6), y2 - head_len * math.sin(angle + math.pi / 6))
                draw.polygon([p1, p2, p3], fill=stroke_rgba)

            elif shape == "freehand":
                pts = sh.get("points") or []
                px_pts = [(float(p[0]) * W, float(p[1]) * H) for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
                if len(px_pts) >= 2:
                    draw.line(px_pts, fill=stroke_rgba, width=stroke_px, joint="curve")
                    min_x = min(p[0] for p in px_pts)
                    min_y = min(p[1] for p in px_pts)
                    _consider_anchor(min_x, min_y)

        ax = 16 if anchor_x is None else anchor_x
        ay = 16 if anchor_y is None else anchor_y

        is_textbox = (
            str(ann.get("kind") or "").lower() == "textbox"
            or str(ann.get("shape") or "").lower() == "textbox"
            or any(str(s.get("shape") or "").lower() == "textbox" for s in shapes)
        )
        if is_textbox:
            tag_text = f"{ann_id} [TESTO]"
        else:
            tag_text = f"{ann_id}: {label[:42]}" if label else ann_id
        bbox = draw.textbbox((0, 0), tag_text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pad_x, pad_y = 8, 4
        bx0 = max(4, min(W - tw - pad_x * 2 - 4, ax))
        by0 = max(4, min(H - th - pad_y * 2 - 4, ay))
        bx1 = bx0 + tw + pad_x * 2
        by1 = by0 + th + pad_y * 2
        draw.rounded_rectangle([bx0, by0, bx1, by1], radius=6, fill=badge_bg)
        # Contrasting text color (dark on bright yellow/white, white otherwise)
        lum = 0.299 * badge_bg[0] + 0.587 * badge_bg[1] + 0.114 * badge_bg[2]
        txt_col = (17, 24, 39, 255) if lum > 175 else (255, 255, 255, 255)
        draw.text((bx0 + pad_x, by0 + pad_y - 1), tag_text, fill=txt_col, font=font)

    composed = Image.alpha_composite(base, overlay).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    composed.save(out_png, "PNG")
    return out_png


def action_extract_frame(payload: Dict[str, Any]) -> Dict[str, Any]:
    path = str(payload.get("path") or "").strip()
    time_sec = max(0.0, float(payload.get("time_sec") or 0.0))
    out_path = str(payload.get("out_path") or "").strip()
    annotations = payload.get("annotations") or []
    annotated_out_path = str(payload.get("annotated_out_path") or "").strip()

    if not path or not os.path.isfile(path):
        return {"ok": False, "error": f"File sorgente non trovato: {path}"}
    if not out_path:
        src = Path(path)
        out_path = str(src.parent / f"{src.stem}_frame_{_slug_ms(time_sec)}.png")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ff = get_ffmpeg()
    cmd = [
        ff, "-y", "-hide_banner", "-v", "error",
        "-ss", format_timestamp(time_sec),
        "-i", path,
        "-frames:v", "1",
        "-q:v", "2",
        out_path,
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not os.path.isfile(out_path):
        return {"ok": False, "error": f"Estrazione fotogramma fallita: {proc.stderr[-300:]}"}

    ann_path = ""
    if annotations and annotated_out_path:
        ann_path = _render_annotations_on_image(out_path, annotations, annotated_out_path)

    return {
        "ok": True,
        "framePath": str(Path(out_path).resolve()),
        "annotatedPath": str(Path(ann_path).resolve()) if ann_path else "",
        "timeSec": round(time_sec, 3),
        "timecode": _fmt_mmss_ms(time_sec),
    }


def _compute_segments_from_edl(edl: Dict[str, Any], duration: float) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    in_sec = max(0.0, float(edl.get("inSec", 0.0)))
    out_sec = float(edl.get("outSec", duration))
    if out_sec <= 0 or out_sec > duration:
        out_sec = duration
    if out_sec <= in_sec:
        out_sec = duration
        in_sec = 0.0

    raw_splits = edl.get("splits") or []
    splits = sorted({round(float(s), 3) for s in raw_splits if in_sec + 0.02 < float(s) < out_sec - 0.02})
    bounds = [round(in_sec, 3)] + splits + [round(out_sec, 3)]
    deleted_set = {int(i) for i in (edl.get("deletedSegments") or [])}

    kept: List[Dict[str, Any]] = []
    deleted: List[Dict[str, Any]] = []
    for idx in range(len(bounds) - 1):
        s, e = bounds[idx], bounds[idx + 1]
        if e - s < 0.01:
            continue
        item = {
            "index": idx,
            "startSec": s,
            "endSec": e,
            "durationSec": round(e - s, 3),
            "startTimecode": _fmt_mmss_ms(s),
            "endTimecode": _fmt_mmss_ms(e),
        }
        if idx in deleted_set:
            deleted.append(item)
        else:
            kept.append(item)
    return kept, deleted


_EDL_ROLE_PREFIXES = {
    "[TITLE]": "opening_title",
    "[OPENING]": "opening_title",
    "[LT]": "lower_third",
    "[LOWER]": "lower_third",
    "[CALLOUT]": "callout",
    "[CHAPTER]": "chapter",
}


def _normalize_edl_role(item: Dict[str, Any]) -> Optional[str]:
    explicit = item.get("role")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    lbl = str(item.get("agentNote") or item.get("label") or item.get("text") or "").strip().upper()
    for pref, role in _EDL_ROLE_PREFIXES.items():
        if lbl.startswith(pref):
            return role
    return None


def action_export_edl_bundle(payload: Dict[str, Any]) -> Dict[str, Any]:
    source_path = str(payload.get("source_path") or "").strip()
    edl = payload.get("edl") or {}
    out_dir = str(payload.get("out_dir") or "").strip()
    if not source_path or not os.path.isfile(source_path):
        return {"ok": False, "error": f"File sorgente non trovato: {source_path}"}

    meta = _probe_media_full(source_path)
    os.makedirs(out_dir, exist_ok=True)
    stem = Path(source_path).stem

    kept, deleted = _compute_segments_from_edl(edl, meta["duration"])
    W = meta["width"]
    H = meta["height"]

    # Enrich crop with real pixel coords
    crop = edl.get("crop") or {}
    crop_out = None
    if crop and crop.get("enabled") and W > 0 and H > 0:
        cx = int(round(float(crop.get("x", 0.0)) * W))
        cy = int(round(float(crop.get("y", 0.0)) * H))
        cw = int(round(float(crop.get("w", 1.0)) * W))
        ch = int(round(float(crop.get("h", 1.0)) * H))
        cx = max(0, min(W - 2, cx))
        cy = max(0, min(H - 2, cy))
        cw = max(2, min(W - cx, cw - (cw % 2)))
        ch = max(2, min(H - cy, ch - (ch % 2)))
        crop_out = {
            "enabled": True,
            "preset": crop.get("preset", "free"),
            "norm": {"x": crop.get("x", 0), "y": crop.get("y", 0), "w": crop.get("w", 1), "h": crop.get("h", 1)},
            "px": {"x": cx, "y": cy, "w": cw, "h": ch},
        }

    mirror_y_norm = edl.get("mirrorLineY")
    mirror_y_px = int(round(float(mirror_y_norm) * H)) if (mirror_y_norm is not None and H > 0) else None

    # Enrich annotations with pixel coords
    annotations = edl.get("annotations") or []
    enriched_annotations: List[Dict[str, Any]] = []
    for ann in annotations:
        item = dict(ann)
        if W > 0 and H > 0:
            raw_shapes = ann.get("shapes")
            if isinstance(raw_shapes, list) and len(raw_shapes) > 0:
                enriched_shapes: List[Dict[str, Any]] = []
                for sh in raw_shapes:
                    if not isinstance(sh, dict):
                        continue
                    sh_copy = dict(sh)
                    px_data = _enrich_shape_px(sh, W, H)
                    if px_data is not None:
                        sh_copy["px"] = px_data
                    enriched_shapes.append(sh_copy)
                item["shapes"] = enriched_shapes
            else:
                px_data = _enrich_shape_px(ann, W, H)
                if px_data is not None:
                    item["px"] = px_data
        role = _normalize_edl_role(ann)
        if role is not None:
            item["role"] = role
        enriched_annotations.append(item)

    # Render annotated frames grouped by timestamp (rounded to 10ms)
    # Selective PNG export: if changed_annotation_ids is a list and not force_full,
    # only regenerate timestamp groups containing at least one changed annotation ID.
    raw_changed_ids = payload.get("changed_annotation_ids")
    force_full = bool(payload.get("force_full", False))
    selective_mode = isinstance(raw_changed_ids, list) and not force_full
    changed_id_set = {str(x) for x in raw_changed_ids} if selective_mode else None

    annotated_frames: List[Dict[str, Any]] = []
    if meta["mediaType"] == "video" and enriched_annotations:
        groups: Dict[float, List[Dict[str, Any]]] = {}
        for ann in enriched_annotations:
            t_key = round(float(ann.get("timeSec", ann.get("startSec", 0.0))), 2)
            groups.setdefault(t_key, []).append(ann)

        for idx, (t_sec, group_anns) in enumerate(sorted(groups.items()), start=1):
            group_ids = [str(a.get("id") or "") for a in group_anns]
            if changed_id_set is not None and not any(gid in changed_id_set for gid in group_ids):
                continue
            slug = _slug_ms(t_sec)
            raw_png = os.path.join(out_dir, f"{stem}_ann_{idx:02d}_{slug}_raw.png")
            ann_png = os.path.join(out_dir, f"{stem}_ann_{idx:02d}_{slug}.png")
            res = action_extract_frame({
                "path": source_path,
                "time_sec": t_sec,
                "out_path": raw_png,
                "annotations": group_anns,
                "annotated_out_path": ann_png,
            })
            if res.get("ok"):
                annotated_frames.append({
                    "timeSec": t_sec,
                    "timecode": _fmt_mmss_ms(t_sec),
                    "annotationIds": group_ids,
                    "rawPath": res["framePath"],
                    "annotatedPath": res["annotatedPath"],
                })

    raw_markers = edl.get("markers") or []
    enriched_markers: List[Dict[str, Any]] = []
    for mk in raw_markers:
        if not isinstance(mk, dict):
            continue
        mk_copy = dict(mk)
        role = _normalize_edl_role(mk_copy)
        if role is not None:
            mk_copy["role"] = role
        enriched_markers.append(mk_copy)

    brand_id = edl.get("brandId") or payload.get("brandId") or None
    format_id = edl.get("formatId") or payload.get("formatId") or None

    net_dur = round(sum(s["durationSec"] for s in kept), 3)
    bundle = {
        "schemaVersion": "1.0",
        "brandId": brand_id,
        "formatId": format_id,
        "source": meta,
        "inSec": round(float(edl.get("inSec", 0.0)), 3),
        "outSec": round(float(edl.get("outSec", meta["duration"])), 3),
        "netDurationSec": net_dur,
        "keptSegments": kept,
        "deletedSegments": deleted,
        "markers": enriched_markers,
        "annotations": enriched_annotations,
        "crop": crop_out,
        "mirrorLineY": {"norm": mirror_y_norm, "px": mirror_y_px} if mirror_y_norm is not None else None,
        "annotatedFrames": annotated_frames,
        "notes": str(edl.get("notes") or ""),
    }

    edl_path = os.path.join(out_dir, f"{stem}_edl.json")
    with open(edl_path, "w", encoding="utf-8") as f:
        json.dump(bundle, f, ensure_ascii=False, indent=2)

    summary = (
        f"Progetto '{meta['fileName']}' ({meta['mediaType']}): "
        f"{len(kept)} spezzoni mantenuti ({_fmt_mmss_ms(net_dur)}), "
        f"{len(deleted)} eliminati, {len(bundle['markers'])} marker, "
        f"{len(enriched_annotations)} annotazioni grafiche."
    )
    return {
        "ok": True,
        "edlPath": str(Path(edl_path).resolve()),
        "annotatedFrames": annotated_frames,
        "summary": summary,
        "bundle": bundle,
    }


def _next_non_destructive_path(src: Path, ext: str, suffix: str = "_EDIT") -> Path:
    candidate = src.parent / f"{src.stem}{suffix}{ext}"
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        cand = src.parent / f"{src.stem}{suffix}_{idx}{ext}"
        if not cand.exists():
            return cand
        idx += 1


def action_export_cut(payload: Dict[str, Any]) -> Dict[str, Any]:
    source_path = str(payload.get("source_path") or "").strip()
    if not source_path or not os.path.isfile(source_path):
        return {"ok": False, "error": f"File sorgente non trovato: {source_path}"}

    edl = payload.get("edl") or {}
    mode = str(payload.get("mode") or "accurate").lower()
    quality = str(payload.get("quality") or "standard").lower()
    audio_xfade_ms = max(0, int(payload.get("audio_xfade_ms") if payload.get("audio_xfade_ms") is not None else 15))
    apply_crop = bool(payload.get("apply_crop", False))

    meta = _probe_media_full(source_path)
    kept, _deleted = _compute_segments_from_edl(edl, meta["duration"])
    if not kept:
        return {"ok": False, "error": "Nessuno spezzone mantenuto: ripristina almeno uno spezzone prima di esportare."}

    src = Path(source_path)
    out_path_raw = str(payload.get("out_path") or "").strip()
    is_audio_only = meta["mediaType"] == "audio"
    if out_path_raw:
        out_path = Path(out_path_raw)
    else:
        if is_audio_only:
            out_ext = src.suffix.lower() if src.suffix.lower() in AUDIO_EXTS else ".mp3"
            out_path = _next_non_destructive_path(src, out_ext)
        else:
            out_ext = src.suffix if (mode == "lossless" and len(kept) == 1 and not apply_crop) else ".mp4"
            out_path = _next_non_destructive_path(src, out_ext)
            try:
                from tools import storage_guard
                from tools.workspace_paths import get_video_dir

                if storage_guard.is_cloud_synced_path(out_path).get("is_cloud_synced"):
                    vdir = get_video_dir()
                    if vdir is not None:
                        vdir_p = Path(vdir)
                        vdir_p.mkdir(parents=True, exist_ok=True)
                        out_path = _next_non_destructive_path(vdir_p / src.name, out_ext)
            except Exception:
                pass

    if out_path.resolve() == src.resolve():
        return {"ok": False, "error": "Rifiutata sovrascrittura del file sorgente."}
    if not is_audio_only:
        try:
            from tools.video._common import assert_safe_video_output_path

            assert_safe_video_output_path(str(out_path), allow_cloud=bool(payload.get("allow_cloud", False)))
        except RuntimeError as exc:
            return {"ok": False, "error": str(exc)}
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ff = get_ffmpeg()

    # Case A: Single segment lossless copy (no crop)
    if len(kept) == 1 and mode == "lossless" and not apply_crop:
        seg = kept[0]
        cmd = [
            ff, "-y", "-hide_banner", "-v", "error",
            "-ss", format_timestamp(seg["startSec"]),
            "-i", str(src),
            "-t", format_timestamp(seg["durationSec"]),
            "-c", "copy",
            str(out_path),
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0 or not out_path.is_file():
            return {"ok": False, "error": f"Export lossless fallito: {proc.stderr[-400:]}"}
        out_meta = _probe_media_full(str(out_path))
        return {
            "ok": True,
            "outputPath": str(out_path.resolve()),
            "durationSec": out_meta["duration"],
            "sizeMb": round(out_path.stat().st_size / (1024 * 1024), 2),
            "keptSegmentsCount": 1,
            "mode": "lossless",
            "appliedCrop": False,
        }

    # Case B: Audio-only export
    if meta["mediaType"] == "audio":
        filters: List[str] = []
        for i, seg in enumerate(kept):
            filters.append(f"[0:a]atrim=start={seg['startSec']:.3f}:end={seg['endSec']:.3f},asetpts=PTS-STARTPTS[a{i}]")

        if len(kept) == 1:
            out_label = "[a0]"
        elif audio_xfade_ms > 0:
            min_dur = min(s["durationSec"] for s in kept)
            xf = min(audio_xfade_ms / 1000.0, max(0.002, min_dur / 3.0))
            prev = "[a0]"
            for i in range(1, len(kept)):
                nxt = f"[ax{i}]" if i < len(kept) - 1 else "[aout]"
                filters.append(f"{prev}[a{i}]acrossfade=d={xf:.4f}:c1=tri:c2=tri{nxt}")
                prev = nxt
            out_label = "[aout]"
        else:
            ins = "".join(f"[a{i}]" for i in range(len(kept)))
            filters.append(f"{ins}concat=n={len(kept)}:v=0:a=1[aout]")
            out_label = "[aout]"

        ext = out_path.suffix.lower()
        if ext == ".mp3":
            acodec = ["-c:a", "libmp3lame", "-b:a", "320k"]
        elif ext == ".wav":
            acodec = ["-c:a", "pcm_s16le"]
        elif ext == ".flac":
            acodec = ["-c:a", "flac"]
        elif ext == ".ogg":
            acodec = ["-c:a", "libvorbis", "-q:a", "6"]
        else:
            acodec = ["-c:a", "aac", "-b:a", "256k"]

        cmd = [
            ff, "-y", "-hide_banner", "-v", "error",
            "-i", str(src),
            "-filter_complex", ";".join(filters),
            "-map", out_label,
            *acodec,
            str(out_path),
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0 or not out_path.is_file():
            return {"ok": False, "error": f"Export audio fallito: {proc.stderr[-400:]}"}
        out_meta = _probe_media_full(str(out_path))
        return {
            "ok": True,
            "outputPath": str(out_path.resolve()),
            "durationSec": out_meta["duration"],
            "sizeMb": round(out_path.stat().st_size / (1024 * 1024), 2),
            "keptSegmentsCount": len(kept),
            "mode": "accurate_audio",
            "appliedCrop": False,
        }

    # Case C: Video accurate export (multi-segment ripple delete + optional crop, 0ms A/V drift)
    crop_filter = ""
    applied_crop = False
    crop = edl.get("crop") or {}
    if apply_crop and crop.get("enabled") and meta["width"] > 0 and meta["height"] > 0:
        W, H = meta["width"], meta["height"]
        cx = int(round(float(crop.get("x", 0.0)) * W))
        cy = int(round(float(crop.get("y", 0.0)) * H))
        cw = int(round(float(crop.get("w", 1.0)) * W))
        ch = int(round(float(crop.get("h", 1.0)) * H))
        cx = max(0, min(W - 2, cx))
        cy = max(0, min(H - 2, cy))
        cw = max(2, min(W - cx, cw - (cw % 2)))
        ch = max(2, min(H - cy, ch - (ch % 2)))
        crop_filter = f",crop={cw}:{ch}:{cx}:{cy}"
        applied_crop = True

    filters = []
    has_audio = meta["hasAudio"]
    k = len(kept)
    for i, seg in enumerate(kept):
        s, e, d = seg["startSec"], seg["endSec"], seg["durationSec"]
        filters.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS{crop_filter}[v{i}]")
        if has_audio:
            af_parts = [f"atrim=start={s:.3f}:end={e:.3f}", "asetpts=PTS-STARTPTS"]
            if k > 1 and d > 0.04:
                if i > 0:
                    af_parts.append("afade=t=in:st=0:d=0.008")
                if i < k - 1:
                    af_parts.append(f"afade=t=out:st={max(0.0, d - 0.008):.3f}:d=0.008")
            filters.append(f"[0:a]{','.join(af_parts)}[a{i}]")

    if k == 1:
        v_map = "[v0]"
        a_map = "[a0]" if has_audio else None
    else:
        v_ins = "".join(f"[v{i}]" for i in range(k))
        filters.append(f"{v_ins}concat=n={k}:v=1:a=0[vout]")
        v_map = "[vout]"
        if has_audio:
            a_ins = "".join(f"[a{i}]" for i in range(k))
            filters.append(f"{a_ins}concat=n={k}:v=0:a=1[aout]")
            a_map = "[aout]"
        else:
            a_map = None

    crf = "12" if quality == "master" else "17"
    cmd = [
        ff, "-y", "-hide_banner", "-v", "error",
        "-i", str(src),
        "-filter_complex", ";".join(filters),
        "-map", v_map,
    ]
    if a_map:
        cmd += ["-map", a_map, "-c:a", "aac", "-b:a", "256k"]
    else:
        cmd += ["-an"]
    cmd += [
        "-c:v", "libx264", "-profile:v", "high", "-crf", crf,
        "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out_path),
    ]

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_path.is_file():
        return {"ok": False, "error": f"Export video fallito: {proc.stderr[-500:]}"}

    out_meta = _probe_media_full(str(out_path))
    return {
        "ok": True,
        "outputPath": str(out_path.resolve()),
        "durationSec": out_meta["duration"],
        "width": out_meta["width"],
        "height": out_meta["height"],
        "sizeMb": round(out_path.stat().st_size / (1024 * 1024), 2),
        "keptSegmentsCount": k,
        "mode": "accurate_video",
        "quality": quality,
        "appliedCrop": applied_crop,
    }


def action_list_media_files(payload: Dict[str, Any]) -> Dict[str, Any]:
    req_dir = str(payload.get("dir") or "").strip().strip('"').strip("'")
    query = str(payload.get("query") or "").strip().lower()

    dirs: List[Path] = []
    if req_dir:
        if not os.path.isdir(req_dir):
            return {"ok": False, "error": f"Cartella non trovata: {req_dir}", "currentDir": req_dir, "files": []}
        dirs.append(Path(req_dir))
    else:
        candidates = []
        try:
            from tools.workspace_paths import get_video_dir, get_work_dir
            from tools import storage_guard

            _vdir = get_video_dir()
            if _vdir:
                candidates.append(Path(_vdir))
            for cand_info in storage_guard.discover_local_video_dir_candidates():
                if cand_info.get("exists"):
                    candidates.append(Path(cand_info["path"]))
            _wdir = get_work_dir()
            if _wdir:
                candidates.append(Path(_wdir))
        except Exception:
            pass
        candidates.extend([
            Path.home() / "Documents",
            Path.home() / "Videos",
            Path.home() / "Desktop",
            Path.home() / "Downloads",
            Path.home() / "Music",
        ])
        for c in candidates:
            if c.is_dir():
                dirs.append(c)

    items: List[Dict[str, Any]] = []
    seen = set()
    for d in dirs:
        try:
            for entry in d.iterdir():
                if not entry.is_file():
                    continue
                ext = entry.suffix.lower()
                if ext not in ALL_MEDIA_EXTS:
                    continue
                if query and query not in entry.name.lower():
                    continue
                rp = str(entry.resolve())
                if rp in seen:
                    continue
                seen.add(rp)
                st = entry.stat()
                items.append({
                    "path": rp,
                    "name": entry.name,
                    "ext": ext,
                    "mediaType": "video" if ext in VIDEO_EXTS else "audio",
                    "sizeMb": round(st.st_size / (1024 * 1024), 2),
                    "mtimeMs": int(round(st.st_mtime * 1000)),
                    "dir": str(entry.parent),
                })
        except OSError:
            continue

    items.sort(key=lambda x: x["mtimeMs"], reverse=True)
    return {
        "ok": True,
        "currentDir": req_dir or (str(dirs[0]) if dirs else ""),
        "files": items[:60],
    }


def _resolve_initial_dialog_dir(initial_dir: str) -> str:
    clean = str(initial_dir or "").strip().strip('"').strip("'")
    if clean:
        if os.path.isdir(clean):
            return clean
        parent = os.path.dirname(clean)
        if parent and os.path.isdir(parent):
            return parent
    cands = []
    try:
        from tools.workspace_paths import get_video_dir, get_work_dir
        vd = get_video_dir()
        if vd:
            cands.append(Path(vd))
        wd = get_work_dir()
        if wd:
            cands.append(Path(wd))
    except Exception:
        pass
    cands.append(Path.home())
    for cand in cands:
        if cand.is_dir():
            return str(cand)
    return str(Path.home())


def _pick_path_powershell_fallback(kind: str, initial_dir: str) -> str:
    safe_dir = initial_dir.replace("'", "''")
    if kind == "folder":
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$owner = New-Object System.Windows.Forms.Form; $owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$dlg.Description = 'Seleziona la cartella media'; "
            f"$dlg.SelectedPath = '{safe_dir}'; "
            "if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }; "
            "$owner.Dispose()"
        )
    else:
        media_glob = ";".join(f"*{ext}" for ext in sorted(ALL_MEDIA_EXTS))
        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$owner = New-Object System.Windows.Forms.Form; $owner.TopMost = $true; $owner.StartPosition = 'CenterScreen'; "
            "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
            "$dlg.Title = 'Apri file video o audio'; "
            f"$dlg.InitialDirectory = '{safe_dir}'; "
            f"$dlg.Filter = 'File Video e Audio ({media_glob})|{media_glob}|Tutti i file (*.*)|*.*'; "
            "if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.FileName }; "
            "$owner.Dispose()"
        )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return (proc.stdout or "").strip()


def action_pick_path(payload: Dict[str, Any]) -> Dict[str, Any]:
    kind = "folder" if str(payload.get("kind") or "file").strip().lower() == "folder" else "file"
    initial_dir = _resolve_initial_dialog_dir(str(payload.get("initial_dir") or ""))

    selected = ""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        try:
            root.withdraw()
            root.attributes("-topmost", True)
            root.update()
            if kind == "folder":
                selected = filedialog.askdirectory(
                    parent=root,
                    title="Seleziona cartella media",
                    initialdir=initial_dir,
                    mustexist=True,
                ) or ""
            else:
                media_patterns = " ".join(f"*{ext}" for ext in sorted(ALL_MEDIA_EXTS))
                video_patterns = " ".join(f"*{ext}" for ext in sorted(VIDEO_EXTS))
                audio_patterns = " ".join(f"*{ext}" for ext in sorted(AUDIO_EXTS))
                selected = filedialog.askopenfilename(
                    parent=root,
                    title="Apri file video o audio",
                    initialdir=initial_dir,
                    filetypes=[
                        ("Video e Audio", media_patterns),
                        ("Video", video_patterns),
                        ("Audio", audio_patterns),
                        ("Tutti i file", "*.*"),
                    ],
                ) or ""
        finally:
            try:
                root.destroy()
            except Exception:
                pass
    except Exception:
        if os.name == "nt":
            selected = _pick_path_powershell_fallback(kind, initial_dir)
        else:
            return {"ok": False, "error": "Finestra di selezione file non disponibile su questo sistema."}

    selected = str(selected or "").strip()
    if selected:
        selected = os.path.normpath(selected)
    return {"ok": True, "path": selected, "cancelled": not bool(selected)}


def main() -> int:
    ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="Video & Audio Studio Engine")
    parser.add_argument(
        "action",
        choices=["probe_and_waveform", "extract_frame", "export_edl_bundle", "export_cut", "list_media_files", "pick_path"],
    )
    parser.add_argument("--stdin", action="store_true", help="Read JSON payload from stdin")
    args = parser.parse_args()

    payload: Dict[str, Any] = {}
    if args.stdin:
        raw = sys.stdin.read().strip()
        if raw:
            payload = json.loads(raw)

    dispatch = {
        "probe_and_waveform": action_probe_and_waveform,
        "extract_frame": action_extract_frame,
        "export_edl_bundle": action_export_edl_bundle,
        "export_cut": action_export_cut,
        "list_media_files": action_list_media_files,
        "pick_path": action_pick_path,
    }
    try:
        result = dispatch[args.action](payload)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}

    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
