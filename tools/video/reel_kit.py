"""Reusable high-speed Reels & Video Graphics Engine (`tools/video/reel_kit.py`).

Provides declarative primitives so per-video `render_recipe.py` scripts stay
compact (~80-120 lines) while delivering ultra-fast `--mode preview` renders
(< 12s on 60s 1080x1920@60fps Reels) via:
  - FFmpeg input-pipe downscale + FPS decimation (default 480px short side @ 20fps)
  - Tight-bbox ROI-only alpha compositing (`alpha_blend_crop`)
  - Pre-cached vector sprites (`SweatDropOverlay`, `ClockOverlay`)
  - Cached radial vignette in `apply_bw_glitch`
  - Deterministic SHA-256 audio remix caching (`prepare_mixed_audio_cached`)
  - Native `--range start-end` partial preview slicing (2-3s)
  - Automatic `timeMap` + `alignmentValid` export for Video & Audio Studio
  - High-readability QA contact sheets (`render_qa_contact_sheet`)
  - Mathematical + visual 3:4 Instagram cover headroom check (`check_cover_headroom_3x4`)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._common import (  # noqa: E402
    assert_safe_video_output_path,
    ensure_utf8_stdout,
    format_timestamp,
    get_ffmpeg,
    load_safe_zones,
    parse_timestamp,
    preview_dims,
    probe_video,
)

WHITE_WARM: Tuple[int, int, int, int] = (250, 246, 240, 255)
DARK_OUTLINE: Tuple[int, int, int, int] = (20, 20, 20, 255)
DARK_INK: Tuple[int, int, int, int] = (38, 32, 27, 255)

_VIGNETTE_CACHE: Dict[Tuple[int, int], np.ndarray] = {}
_CLOCK_DIAL_CACHE: Dict[Tuple[int, int], Image.Image] = {}


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - t) ** 3


def ease_in_quad(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return t * t


# ---------------------------------------------------------------------------
# Curated Editorial Gradient Palettes & 2x SSAA Typography Helpers
# ---------------------------------------------------------------------------
GRADIENT_PALETTES: Dict[str, List[Tuple[int, int, int]]] = {
    "sunset": [(255, 228, 158), (255, 166, 158), (245, 143, 184)],
    "aurora": [(166, 234, 255), (192, 168, 255), (255, 168, 214)],
    "horizon": [(255, 224, 138), (255, 158, 181), (155, 233, 255)],
    "champagne_warm": [(255, 236, 184), (249, 176, 156)],
    "gold_rose": [(255, 222, 145), (244, 152, 166)],
    "ocean_mist": [(158, 232, 255), (174, 198, 255)],
}

AUDIO_PRESETS: Dict[str, str] = {
    "acoustic_phone_warm": (
        "highpass=f=45:poles=2,"
        "afftdn=nf=-28:tn=1,"
        "lowshelf=f=135:g=4.5:w=0.8,"
        "equalizer=f=320:t=q:w=1.2:g=-2.0,"
        "equalizer=f=3200:t=q:w=1.4:g=2.0,"
        "highshelf=f=8500:g=2.5:w=0.7,"
        "acompressor=threshold=-18dB:ratio=2.2:attack=15:release=140:makeup=1.5,"
        "loudnorm=I=-14:TP=-1.2:LRA=9"
    ),
    "voice_clean": (
        "highpass=f=70:poles=2,"
        "afftdn=nf=-26:tn=1,"
        "equalizer=f=280:t=q:w=1.2:g=-2.0,"
        "equalizer=f=3000:t=q:w=1.3:g=2.5,"
        "acompressor=threshold=-18dB:ratio=2.5:attack=12:release=120:makeup=1.5,"
        "loudnorm=I=-14:TP=-1.2:LRA=9"
    ),
}


def build_audio_filter_chain(
    *,
    audio_preset: Optional[str] = None,
    audio_filter: Optional[str] = None,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    total_dur: Optional[float] = None,
) -> str:
    """Compose an FFmpeg `-af` chain from a named preset, custom filter, and optional fades."""
    parts: List[str] = []
    if audio_preset:
        key = str(audio_preset).strip()
        if key not in AUDIO_PRESETS:
            avail = ", ".join(sorted(AUDIO_PRESETS.keys()))
            raise ValueError(f"audio_preset non valido: {key!r} (disponibili: {avail})")
        parts.append(AUDIO_PRESETS[key])
    if audio_filter:
        cf = str(audio_filter).strip().strip(",")
        if cf:
            parts.append(cf)
    if fade_in and float(fade_in) > 0.0:
        parts.append(f"afade=t=in:st=0:d={float(fade_in):.3f}")
    if fade_out and float(fade_out) > 0.0 and total_dur and float(total_dur) > 0.0:
        st = max(0.0, float(total_dur) - float(fade_out))
        parts.append(f"afade=t=out:st={st:.3f}:d={float(fade_out):.3f}")
    return ",".join(parts)


def _resolve_font_path(candidates: Sequence[str]) -> str:
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return candidates[-1]


def _resolve_palette(
    palette: Union[str, Sequence[Tuple[int, int, int]]],
    default: str = "sunset",
) -> List[Tuple[int, int, int]]:
    if isinstance(palette, str):
        return list(GRADIENT_PALETTES.get(palette, GRADIENT_PALETTES[default]))
    stops = [tuple(int(v) for v in c[:3]) for c in palette]
    return stops if stops else list(GRADIENT_PALETTES[default])


def _make_gradient_rgb(
    width: int, height: int, stops: Sequence[Tuple[int, int, int]]
) -> np.ndarray:
    """Create smooth diagonal-horizontal multi-stop RGB gradient array (H, W, 3) uint8."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    xn = xx / max(1.0, float(width - 1))
    yn = yy / max(1.0, float(height - 1))
    t = np.clip(0.82 * xn + 0.18 * yn, 0.0, 1.0)

    if len(stops) <= 1:
        rgb = np.zeros((height, width, 3), dtype=np.float32)
        rgb[:, :] = stops[0] if stops else (250, 246, 240)
        return rgb.astype(np.uint8)

    n_seg = len(stops) - 1
    rgb = np.zeros((height, width, 3), dtype=np.float32)
    for i in range(n_seg):
        t0 = i / n_seg
        t1 = (i + 1) / n_seg
        mask = (t >= t0) & (t <= t1 if i == n_seg - 1 else t < t1)
        u = np.clip((t - t0) / max(1e-6, t1 - t0), 0.0, 1.0)
        c0 = np.array(stops[i], dtype=np.float32)
        c1 = np.array(stops[i + 1], dtype=np.float32)
        for ch in range(3):
            rgb[:, :, ch] = np.where(mask, c0[ch] * (1.0 - u) + c1[ch] * u, rgb[:, :, ch])
    return np.clip(rgb, 0, 255).astype(np.uint8)


def _apply_gradient_to_mask(
    mask_img: Image.Image,
    stops: Sequence[Tuple[int, int, int]],
    bbox: Optional[Tuple[int, int, int, int]] = None,
) -> Image.Image:
    """Fill an L-mode alpha mask with a multi-stop gradient across its bounding box."""
    w, h = mask_img.size
    if bbox is None:
        bbox = mask_img.getbbox()
    if not bbox:
        return Image.new("RGBA", (w, h), (0, 0, 0, 0))
    x0, y0, x1, y1 = bbox
    gw, gh = max(1, x1 - x0), max(1, y1 - y0)
    grad_patch = _make_gradient_rgb(gw, gh, stops)
    full_rgb = np.zeros((h, w, 3), dtype=np.uint8)
    full_rgb[y0:y1, x0:x1] = grad_patch
    out = Image.fromarray(full_rgb, mode="RGB").convert("RGBA")
    out.putalpha(mask_img)
    return out


def _rgba_to_premultiplied_bgra(img: Image.Image) -> np.ndarray:
    """Convert PIL RGBA image to float32 premultiplied BGRA (zero dark fringes on warp/blur)."""
    arr = np.array(img, dtype=np.float32)
    a = arr[:, :, 3:4] / 255.0
    bgr = arr[:, :, [2, 1, 0]] * a
    return np.concatenate([bgr, a], axis=2).astype(np.float32)


def render_gradient_text_2x(
    lines: Sequence[str],
    center_x: float,
    center_y: float,
    palette: Union[str, Sequence[Tuple[int, int, int]]] = "sunset",
    font_path: str = r"C:\Windows\Fonts\ACaslonPro-SemiboldItalic.otf",
    base_font_size: int = 112,
    max_width: int = 1620,
    line_gap: int = 16,
    stroke_w: int = 3,
    outline_color: Tuple[int, int, int, int] = (26, 16, 32, 185),
    glow_radius: int = 14,
    glow_alpha: float = 0.38,
    shadow_blur: int = 22,
    shadow_alpha: int = 170,
    supersample: int = 2,
) -> Tuple[Image.Image, float, float]:
    """Render tight local 2x-supersampled multicolor gradient text for jitter-free MotionOverlay.

    Returns `(img_rgba_2x, float(center_x), float(center_y))`.
    """
    S = max(1, int(supersample))
    stops = _resolve_palette(palette, default="sunset")
    fp = _resolve_font_path([
        font_path,
        r"C:\Windows\Fonts\AGaramondPro-Italic.otf",
        r"C:\Windows\Fonts\georgiai.ttf",
    ])
    tmp = ImageDraw.Draw(Image.new("L", (1, 1)))

    font_size = int(base_font_size)
    while font_size >= 56:
        font = ImageFont.truetype(fp, font_size * S)
        widths = [
            tmp.textbbox((0, 0), ln, font=font, stroke_width=stroke_w * S)[2]
            - tmp.textbbox((0, 0), ln, font=font, stroke_width=stroke_w * S)[0]
            for ln in lines
        ]
        if max(widths, default=0) <= max_width * S:
            break
        font_size -= 4
    font = ImageFont.truetype(fp, font_size * S)
    gap_s = int(line_gap) * S
    sw_s = int(stroke_w) * S

    bboxes = [tmp.textbbox((0, 0), ln, font=font, stroke_width=sw_s) for ln in lines]
    heights = [b[3] - b[1] for b in bboxes]
    max_w = max((b[2] - b[0] for b in bboxes), default=1)
    total_h = sum(heights) + gap_s * max(0, len(lines) - 1)

    pad = 64 * S
    cw = int(math.ceil(max_w + pad * 2))
    ch = int(math.ceil(total_h + pad * 2))
    local_cx = cw / 2.0
    y_cur = (ch - total_h) / 2.0

    sh_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh_img)
    out_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    od = ImageDraw.Draw(out_img)
    fill_mask = Image.new("L", (cw, ch), 0)
    fd = ImageDraw.Draw(fill_mask)

    for ln, b, lh in zip(lines, bboxes, heights):
        lw = b[2] - b[0]
        x0 = local_cx - lw / 2.0 - b[0]
        y0 = y_cur - b[1]
        if shadow_alpha > 0:
            sd.text(
                (x0, y0 + 5 * S),
                ln,
                font=font,
                fill=(14, 8, 18, shadow_alpha),
                stroke_width=sw_s + S,
                stroke_fill=(14, 8, 18, shadow_alpha),
            )
        if sw_s > 0:
            od.text((x0, y0), ln, font=font, fill=outline_color, stroke_width=sw_s, stroke_fill=outline_color)
        fd.text((x0, y0), ln, font=font, fill=255)
        y_cur += lh + gap_s

    grad_img = _apply_gradient_to_mask(fill_mask, stops)
    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    if shadow_alpha > 0:
        if shadow_blur > 0:
            sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=shadow_blur * S))
        canvas.alpha_composite(sh_img)
    if glow_alpha > 0 and glow_radius > 0:
        glow = grad_img.filter(ImageFilter.GaussianBlur(radius=glow_radius * S))
        glow_arr = np.array(glow, dtype=np.float32)
        glow_arr[:, :, 3] *= float(glow_alpha)
        canvas.alpha_composite(Image.fromarray(np.clip(glow_arr, 0, 255).astype(np.uint8), mode="RGBA"))
    if sw_s > 0:
        canvas.alpha_composite(out_img)
    canvas.alpha_composite(grad_img)
    return canvas, float(center_x), float(center_y)


def render_lyric_cue_2x(
    lines: Sequence[str],
    anchor_x: float,
    anchor_y: float,
    *,
    align: str = "right",
    max_width: float = 340.0,
    base_font_size: int = 54,
    font_path: str = r"C:\Windows\Fonts\AGaramondPro-BoldItalic.otf",
    fill: Tuple[int, int, int, int] = (250, 246, 240, 244),
    scrim_alpha: int = 55,
    scrim_rgb: Tuple[int, int, int] = (18, 12, 8),
    shadow_rgb: Tuple[int, int, int] = (14, 10, 7),
    stroke_w: float = 2.0,
    stroke_color: Optional[Tuple[int, int, int, int]] = None,
    shadow_alpha: int = 145,
    line_gap_factor: float = 1.16,
    design_w: int = 720,
    out_w: Optional[int] = None,
    zoom_check: float = 1.22,
    supersample: int = 2,
) -> Dict[str, Any]:
    """Render an editorial song-lyric cue at 2x SSAA with exact `anchor='ls'` metrics.

    Returns a dict with:
      - `image_2x`: tight local RGBA PIL Image (pass directly to `make_lyric_overlay`)
      - `center_x`, `center_y`: placement center in 1x design/output coords
      - `bbox_1x`: tight text bbox at 1.0x
      - `bbox_zoomed`: expanded bbox at `zoom_check` (default 1.22x) for `check_boxes_in_safe_zone`
      - `zoom_check`: float
    """
    ss = max(1, int(supersample))
    scale = (float(out_w) / float(design_w)) if out_w else 1.0
    ax = float(anchor_x) * scale
    ay = float(anchor_y) * scale
    max_w_s = float(max_width) * scale * ss
    sw_px = max(0, int(round(float(stroke_w) * scale * ss)))
    eff_stroke_col = stroke_color if stroke_color is not None else (*shadow_rgb, 215)
    fp = _resolve_font_path([
        font_path,
        r"C:\Windows\Fonts\ACaslonPro-SemiboldItalic.otf",
        r"C:\Windows\Fonts\AGaramondPro-Italic.otf",
        r"C:\Windows\Fonts\georgiai.ttf",
    ])
    tmp_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    fs = max(16, int(round(float(base_font_size) * scale * ss)))
    font = ImageFont.truetype(fp, fs)
    longest = max((tmp_draw.textlength(ln, font=font) for ln in lines), default=0.0)
    if longest > max_w_s and longest > 0:
        fs = max(16, int(round(fs * (max_w_s / longest))))
        font = ImageFont.truetype(fp, fs)

    line_widths: List[float] = []
    line_bboxes: List[Tuple[int, int, int, int]] = []
    for ln in lines:
        bb = tmp_draw.textbbox((0, 0), ln, font=font, anchor="ls", stroke_width=sw_px)
        line_widths.append(max(float(tmp_draw.textlength(ln, font=font)), float(bb[2] - bb[0])))
        line_bboxes.append(bb)

    block_w = max(line_widths, default=1.0)
    line_step = int(round(fs * float(line_gap_factor)))
    asc_top = max(int(round(fs * 0.90)), -min((bb[1] for bb in line_bboxes), default=-fs)) + sw_px
    last_desc = max(int(round(fs * 0.25)), max((bb[3] for bb in line_bboxes), default=0)) + sw_px
    block_h = max(1, (len(lines) - 1) * line_step + asc_top + last_desc)

    pad_x = max(int(round(68 * scale * ss)), int(round(fs * 0.45)))
    pad_y = max(int(round(60 * scale * ss)), int(round(fs * 0.45)))
    cw = int(math.ceil(block_w)) + 2 * pad_x
    ch = int(math.ceil(block_h)) + 2 * pad_y

    block_x0_1x = ax if align == "left" else (ax - block_w / ss)
    block_y0_1x = ay - (block_h / ss) * 0.5
    center_x = block_x0_1x + (block_w / ss) * 0.5
    center_y = block_y0_1x + (block_h / ss) * 0.5

    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    if scrim_alpha > 0:
        yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
        ecx, ecy = cw * 0.5, ch * 0.5
        rx = max(1.0, block_w * 0.5 + pad_x * 0.88)
        ry = max(1.0, block_h * 0.5 + pad_y * 0.88)
        d = np.sqrt(((xx - ecx) / rx) ** 2 + ((yy - ecy) / ry) ** 2)
        t = np.clip(1.0 - d, 0.0, 1.0)
        smooth = t * t * (3.0 - 2.0 * t)
        scrim_arr = np.zeros((ch, cw, 4), dtype=np.uint8)
        scrim_arr[:, :, 0] = scrim_rgb[0]
        scrim_arr[:, :, 1] = scrim_rgb[1]
        scrim_arr[:, :, 2] = scrim_rgb[2]
        scrim_arr[:, :, 3] = np.clip(float(scrim_alpha) * smooth, 0, 255).astype(np.uint8)
        canvas.alpha_composite(Image.fromarray(scrim_arr, mode="RGBA"))

    sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    fg = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    sh_dy = 2.0 * scale * ss
    sh_blur = max(2.0, 8.0 * scale * ss)
    for i, (ln, lw, bb) in enumerate(zip(lines, line_widths, line_bboxes)):
        lx = (pad_x - min(0, bb[0])) if align == "left" else (pad_x + block_w - lw - max(0, bb[0]))
        baseline_y = pad_y + asc_top + i * line_step
        if shadow_alpha > 0:
            sd.text(
                (lx, baseline_y + sh_dy),
                ln,
                font=font,
                fill=(*shadow_rgb, int(shadow_alpha)),
                stroke_width=sw_px,
                stroke_fill=(*shadow_rgb, int(shadow_alpha)),
                anchor="ls",
            )
        fd.text(
            (lx, baseline_y),
            ln,
            font=font,
            fill=fill,
            stroke_width=sw_px,
            stroke_fill=eff_stroke_col,
            anchor="ls",
        )
    if shadow_alpha > 0:
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(radius=sh_blur)))
    canvas.alpha_composite(fg)

    half_w = (block_w / ss) * 0.5
    half_h = (block_h / ss) * 0.5
    zc = float(zoom_check)
    bbox_1x = (
        int(round(center_x - half_w)),
        int(round(center_y - half_h)),
        int(round(center_x + half_w)),
        int(round(center_y + half_h)),
    )
    bbox_zoomed = (
        int(round(center_x - half_w * zc)),
        int(round(center_y - half_h * zc)),
        int(round(center_x + half_w * zc)),
        int(round(center_y + half_h * zc)),
    )
    return {
        "image_2x": canvas,
        "center_x": float(center_x),
        "center_y": float(center_y),
        "bbox_1x": bbox_1x,
        "bbox_zoomed": bbox_zoomed,
        "zoom_check": zc,
    }


def make_lyric_overlay(
    start: float,
    end: float,
    lyric_spec: Dict[str, Any],
    *,
    is_last: bool = False,
    fade_in: float = 0.45,
    fade_out: Optional[float] = None,
    zoom_enter: float = 0.90,
    zoom_start: float = 0.98,
    zoom_end: float = 1.24,
    zoom_exit: float = 1.32,
    slide_in_px: float = 8.0,
    blur_out: float = 1.8,
) -> MotionOverlay:
    """Build the default song-lyric MotionOverlay (continuous zoom + soft-focus fade out)."""
    return MotionOverlay(
        start=float(start),
        end=float(end),
        image_2x=lyric_spec["image_2x"],
        center_x=float(lyric_spec["center_x"]),
        center_y=float(lyric_spec["center_y"]),
        fade_in=float(fade_in),
        fade_out=float((1.35 if is_last else 0.78) if fade_out is None else fade_out),
        zoom_enter=float(zoom_enter),
        zoom_start=float(zoom_start),
        zoom_end=float(zoom_end),
        zoom_exit=float(zoom_exit),
        slide_in_px=float(slide_in_px),
        slide_out_px=0.0,
        float_amp_px=0.0,
        blur_in=0.0,
        blur_out=float(blur_out),
        supersample=2,
    )


def render_editorial_credit(
    kicker: str,
    primary: str,
    secondary: str = "",
    *,
    x: int = 64,
    y: int = 46,
    separator: str = " · ",
    kicker_font: str = r"C:\Windows\Fonts\MyriadPro-Semibold.otf",
    kicker_size: int = 26,
    kicker_tracking: float = 4.5,
    primary_font: str = r"C:\Windows\Fonts\ACaslonPro-Semibold.otf",
    primary_size: int = 50,
    secondary_font: str = r"C:\Windows\Fonts\ACaslonPro-SemiboldItalic.otf",
    secondary_size: int = 56,
    secondary_palette: Union[str, Sequence[Tuple[int, int, int]]] = "champagne_warm",
    canvas_size: Tuple[int, int] = (1920, 1080),
) -> Image.Image:
    """Broadcast-grade 2-tier editorial credit lockup (2x supersampled, zero heavy outline).

    Enforces minimum stroke weight on small kickers (`Semibold`/`Bold` >= 24px on 1080p)
    so labels never disappear when videos are scaled down on mobile or non-fullscreen players.
    """
    S = 2
    cw, ch = int(canvas_size[0]), int(canvas_size[1])
    eff_k_size = max(24, int(kicker_size))
    fp_k = _resolve_font_path([
        kicker_font,
        r"C:\Windows\Fonts\MyriadPro-Bold.otf",
        r"C:\Windows\Fonts\Rubik-Bold.ttf",
        r"C:\Windows\Fonts\bahnschrift.ttf",
    ])
    fp_p = _resolve_font_path([
        primary_font,
        r"C:\Windows\Fonts\ACaslonPro-Regular.otf",
        r"C:\Windows\Fonts\georgiab.ttf",
    ])
    fp_s = _resolve_font_path([
        secondary_font,
        r"C:\Windows\Fonts\AGaramondPro-Italic.otf",
        r"C:\Windows\Fonts\georgiai.ttf",
    ])

    f_kicker = ImageFont.truetype(fp_k, eff_k_size * S)
    f_primary = ImageFont.truetype(fp_p, int(primary_size) * S)
    f_secondary = ImageFont.truetype(fp_s, int(secondary_size) * S)

    kicker_txt = str(kicker or "").strip().upper()
    primary_txt = str(primary or "").strip()
    secondary_txt = str(secondary or "").strip()
    has_sec = bool(secondary_txt)
    sep_txt = str(separator) if (primary_txt and has_sec) else ""
    trk_k = float(kicker_tracking) * S

    tmp = ImageDraw.Draw(Image.new("L", (1, 1)))
    k_advs = [tmp.textlength(c, font=f_kicker) for c in kicker_txt]
    k_w = sum(k_advs) + trk_k * max(0, len(kicker_txt) - 1)
    p_w = tmp.textlength(primary_txt, font=f_primary) if primary_txt else 0.0
    sep_w = tmp.textlength(sep_txt, font=f_primary) if sep_txt else 0.0
    sec_w = tmp.textlength(secondary_txt, font=f_secondary) if has_sec else 0.0

    pad = 40 * S
    row2_w = p_w + sep_w + sec_w
    lw = int(math.ceil(max(k_w, row2_w) + pad * 2 + 24 * S))
    lh = int(math.ceil((eff_k_size + int(secondary_size if has_sec else primary_size) + 60) * S + pad * 2))

    ox = float(pad)
    k_bb = tmp.textbbox((0, 0), kicker_txt or "A", font=f_kicker)
    ky = float(pad - k_bb[1])
    k_visual_h = max(1, k_bb[3] - k_bb[1])
    baseline_y = float(pad + k_visual_h + int(max(primary_size, secondary_size if has_sec else 0) * 1.05) * S)

    local = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))

    if kicker_txt:
        k_sh = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
        ksd = ImageDraw.Draw(k_sh)
        cx = ox
        for c, adv in zip(kicker_txt, k_advs):
            ksd.text((cx, ky + 2 * S), c, font=f_kicker, fill=(12, 8, 14, 155))
            cx += adv + trk_k
        local.alpha_composite(k_sh.filter(ImageFilter.GaussianBlur(radius=8 * S)))

        k_fg = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
        kfd = ImageDraw.Draw(k_fg)
        cx = ox
        for c, adv in zip(kicker_txt, k_advs):
            kfd.text((cx, ky), c, font=f_kicker, fill=(250, 238, 218, 228))
            cx += adv + trk_k
        local.alpha_composite(k_fg)

    r2_sh = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    rsd = ImageDraw.Draw(r2_sh)
    r2_fg = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    rfd = ImageDraw.Draw(r2_fg)

    px = ox
    if primary_txt:
        rsd.text((px, baseline_y + 3 * S), primary_txt, font=f_primary, fill=(12, 8, 14, 170), anchor="ls")
        rfd.text((px, baseline_y), primary_txt, font=f_primary, fill=(251, 246, 238, 248), anchor="ls")
    sx_pos = px + p_w
    if sep_txt:
        rsd.text((sx_pos, baseline_y + 3 * S), sep_txt, font=f_primary, fill=(12, 8, 14, 170), anchor="ls")
        rfd.text((sx_pos, baseline_y), sep_txt, font=f_primary, fill=(245, 206, 142, 228), anchor="ls")
    tx_pos = sx_pos + sep_w

    t_grad: Optional[Image.Image] = None
    t_glow: Optional[Image.Image] = None
    if has_sec:
        rsd.text((tx_pos, baseline_y + 3 * S), secondary_txt, font=f_secondary, fill=(12, 8, 14, 170), anchor="ls")
        t_mask = Image.new("L", (lw, lh), 0)
        ImageDraw.Draw(t_mask).text((tx_pos, baseline_y), secondary_txt, font=f_secondary, fill=255, anchor="ls")
        t_grad = _apply_gradient_to_mask(t_mask, _resolve_palette(secondary_palette, default="champagne_warm"))
        tg = t_grad.filter(ImageFilter.GaussianBlur(radius=10 * S))
        tg_arr = np.array(tg, dtype=np.float32)
        tg_arr[:, :, 3] *= 0.34
        t_glow = Image.fromarray(np.clip(tg_arr, 0, 255).astype(np.uint8), mode="RGBA")

    local.alpha_composite(r2_sh.filter(ImageFilter.GaussianBlur(radius=14 * S)))
    if t_glow is not None:
        local.alpha_composite(t_glow)
    local.alpha_composite(r2_fg)
    if t_grad is not None:
        local.alpha_composite(t_grad)

    down = local.resize((max(1, lw // S), max(1, lh // S)), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    canvas.paste(down, (int(round(x - pad // S)), int(round(y - pad // S))), down)
    return canvas


def render_album_lockup(
    cover_path: str,
    author: str,
    title: str,
    *,
    year: Optional[Union[str, int]] = None,
    x: int = 108,
    y: int = 120,
    cover_size: int = 138,
    corner_radius: int = 8,
    author_size: int = 30,
    title_size: int = 58,
    author_tracking: float = 4.0,
    quote_title: bool = True,
    author_color: Tuple[int, int, int] = (232, 240, 250),
    title_color: Tuple[int, int, int] = (247, 220, 111),
    accent_color: Optional[Tuple[int, int, int]] = None,
    scrim_rgb: Tuple[int, int, int] = (20, 11, 31),
    scrim_alpha: int = 195,
    author_font: str = r"C:\Windows\Fonts\MyriadPro-Semibold.otf",
    title_font: str = r"C:\Windows\Fonts\AGaramondPro-BoldItalic.otf",
    canvas_size: Tuple[int, int] = (1920, 1080),
    auto_square_crop: bool = True,
) -> Tuple[Image.Image, Tuple[int, int, int, int]]:
    """Render rounded album artwork + tracked author kicker + editorial title lockup.

    Auto center-crops non-square covers to 1:1 (removes side letterboxing/logos) and returns
    `(canvas_rgba, (x0, y0, x1, y1))` for direct use in `StaticOverlay` and `check_boxes_in_safe_zone`.
    """
    if not os.path.isfile(cover_path):
        raise FileNotFoundError(f"Copertina album non trovata: {cover_path}")

    cw, ch = int(canvas_size[0]), int(canvas_size[1])
    cov_x, cov_y, cov_sz = int(x), int(y), max(32, int(cover_size))
    txt_x = cov_x + cov_sz + 28
    eff_accent = tuple(int(v) for v in (accent_color if accent_color is not None else title_color)[:3])

    fp_author = _resolve_font_path([
        author_font,
        r"C:\Windows\Fonts\MyriadPro-Bold.otf",
        r"C:\Windows\Fonts\Rubik-Bold.ttf",
        r"C:\Windows\Fonts\bahnschrift.ttf",
    ])
    fp_title = _resolve_font_path([
        title_font,
        r"C:\Windows\Fonts\ACaslonPro-SemiboldItalic.otf",
        r"C:\Windows\Fonts\AGaramondPro-Italic.otf",
        r"C:\Windows\Fonts\georgiai.ttf",
    ])
    eff_author_size = max(24, int(author_size))
    f_author = ImageFont.truetype(fp_author, eff_author_size)
    f_title = ImageFont.truetype(fp_title, int(title_size))

    year_str = str(year).strip() if year is not None and str(year).strip() else ""
    author_clean = str(author or "").strip().upper()
    kicker_txt = f"{author_clean} · {year_str}" if (author_clean and year_str) else (author_clean or year_str)

    title_raw = str(title or "").strip()
    if quote_title and title_raw and not (title_raw.startswith("“") or title_raw.startswith('"')):
        title_txt = f"“{title_raw}”"
    else:
        title_txt = title_raw

    # Pre-measure text to size smoothstep scrim dynamically
    tmp = ImageDraw.Draw(Image.new("L", (1, 1)))
    k_advs = [tmp.textlength(c, font=f_author) for c in kicker_txt]
    k_w = sum(k_advs) + float(author_tracking) * max(0, len(kicker_txt) - 1)
    author_y = cov_y + max(8, int(round(cov_sz * 0.115)))
    rule_y = author_y + eff_author_size + 9
    title_y = rule_y + 13
    tb = tmp.textbbox((txt_x, title_y), title_txt, font=f_title) if title_txt else (txt_x, title_y, txt_x, title_y)

    max_x = max(txt_x + int(math.ceil(k_w)), int(tb[2]))
    max_y = max(cov_y + cov_sz, int(tb[3]))

    canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))

    # Dynamic soft elliptical scrim covering full lockup
    if scrim_alpha > 0:
        yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
        ecx = 0.5 * (cov_x + max_x)
        ecy = 0.5 * (cov_y + max_y)
        rx = max(1.0, 0.5 * (max_x - cov_x) + 80.0)
        ry = max(1.0, 0.5 * (max_y - cov_y) + 55.0)
        d = np.sqrt(((xx - ecx) / rx) ** 2 + ((yy - ecy) / ry) ** 2)
        t = np.clip(1.0 - d, 0.0, 1.0)
        smooth = t * t * (3.0 - 2.0 * t)
        scrim = np.zeros((ch, cw, 4), dtype=np.uint8)
        scrim[:, :, 0], scrim[:, :, 1], scrim[:, :, 2] = scrim_rgb
        scrim[:, :, 3] = np.clip(float(scrim_alpha) * smooth, 0, 255).astype(np.uint8)
        canvas.alpha_composite(Image.fromarray(scrim, mode="RGBA"))

    # Cover artwork (optional auto 1:1 center crop) + rounded mask + soft shadow + hairline border
    cover = Image.open(cover_path).convert("RGBA")
    if auto_square_crop and cover.width != cover.height:
        side = min(cover.width, cover.height)
        left = (cover.width - side) // 2
        top = (cover.height - side) // 2
        cover = cover.crop((left, top, left + side, top + side))
    cover = cover.resize((cov_sz, cov_sz), Image.Resampling.LANCZOS)

    mask = Image.new("L", (cov_sz, cov_sz), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, cov_sz - 1, cov_sz - 1], radius=int(corner_radius), fill=255)

    sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        [cov_x + 3, cov_y + 5, cov_x + cov_sz + 3, cov_y + cov_sz + 5],
        radius=int(corner_radius),
        fill=(*scrim_rgb, 200),
    )
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(radius=11)))

    rounded = Image.new("RGBA", (cov_sz, cov_sz), (0, 0, 0, 0))
    rounded.paste(cover, (0, 0), mask)
    canvas.alpha_composite(rounded, (cov_x, cov_y))

    border = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        [cov_x, cov_y, cov_x + cov_sz - 1, cov_y + cov_sz - 1],
        radius=int(corner_radius),
        outline=(*eff_accent, 125),
        width=2,
    )
    canvas.alpha_composite(border)

    # Line 1: tracked uppercase kicker
    if kicker_txt:
        ksh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ksd = ImageDraw.Draw(ksh)
        kfg = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        kfd = ImageDraw.Draw(kfg)
        cx_k = float(txt_x)
        for ch_g, adv in zip(kicker_txt, k_advs):
            ksd.text((cx_k + 1.5, author_y + 2.5), ch_g, font=f_author, fill=(*scrim_rgb, 195))
            kfd.text((cx_k, author_y), ch_g, font=f_author, fill=(*author_color, 250))
            cx_k += adv + float(author_tracking)
        canvas.alpha_composite(ksh.filter(ImageFilter.GaussianBlur(radius=6)))
        canvas.alpha_composite(kfg)

    # Subtle accent rule
    rule = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(rule).rectangle([txt_x, rule_y, txt_x + 68, rule_y + 3], fill=(*eff_accent, 230))
    canvas.alpha_composite(rule)

    # Line 2: editorial title
    if title_txt:
        tsh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ImageDraw.Draw(tsh).text((txt_x + 2, title_y + 3), title_txt, font=f_title, fill=(*scrim_rgb, 225))
        canvas.alpha_composite(tsh.filter(ImageFilter.GaussianBlur(radius=10)))
        tfg = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ImageDraw.Draw(tfg).text((txt_x, title_y), title_txt, font=f_title, fill=(*title_color, 252))
        canvas.alpha_composite(tfg)

    return canvas, (cov_x, cov_y, max_x, max_y)


def parse_range_spec(
    range_str: Optional[str] = None,
    start_str: Optional[str] = None,
    end_str: Optional[str] = None,
    total_dur: float = 0.0,
) -> Tuple[float, float, bool]:
    """Parse `--range start-end` or `--start`/`--end` into `(out_start, out_end, is_sliced)`."""
    if range_str and not start_str and not end_str:
        parts = [p.strip() for p in str(range_str).split("-", 1)]
        if len(parts) == 2:
            start_str, end_str = parts[0] or None, parts[1] or None
        elif len(parts) == 1 and parts[0]:
            start_str = parts[0]
    if start_str is None and end_str is None:
        return (0.0, max(0.0, float(total_dur)), False)
    s = parse_timestamp(str(start_str)) if start_str is not None else 0.0
    e = parse_timestamp(str(end_str)) if end_str is not None else float(total_dur)
    s = max(0.0, s)
    if total_dur > 0:
        s = min(s, max(0.0, total_dur - 0.1))
        e = min(float(total_dur), e)
    if e <= s + 0.05:
        raise ValueError(f"Intervallo non valido: {s:.3f}s - {e:.3f}s (durata={total_dur:.3f}s)")
    return (s, e, True)


# ---------------------------------------------------------------------------
# Typography & Static Layer Primitives
# ---------------------------------------------------------------------------
def draw_outlined_multiline(
    canvas: Image.Image,
    lines: Sequence[Tuple[str, str, int]],
    center_x: int,
    center_y: int,
    line_gaps: Optional[Sequence[int]] = None,
    fill: Tuple[int, int, int, int] = WHITE_WARM,
    outline_color: Tuple[int, int, int, int] = DARK_OUTLINE,
    stroke_w: int = 5,
    shadow_offset: Tuple[int, int] = (0, 4),
    shadow_blur: int = 10,
    shadow_alpha: int = 115,
) -> Tuple[int, int, int, int]:
    """Draw centered multiline text with calibrated dark outline + soft shadow.

    Returns tight `(x0, y0, x1, y1)` bounding box in canvas coordinates.
    """
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    fonts = [ImageFont.truetype(fp, sz) for (_, fp, sz) in lines]
    bboxes = [tmp.textbbox((0, 0), txt, font=f, stroke_width=stroke_w) for (txt, _, _), f in zip(lines, fonts)]
    heights = [b[3] - b[1] for b in bboxes]
    widths = [b[2] - b[0] for b in bboxes]
    gaps = list(line_gaps) if line_gaps is not None else [int(h * 0.22) for h in heights[:-1]]
    total_h = sum(heights) + sum(gaps)
    y_cur = center_y - total_h / 2.0

    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    fg = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)

    top_y = int(round(y_cur))
    max_w = max(widths) if widths else 0
    for idx, ((txt, _, _), f, b, lh) in enumerate(zip(lines, fonts, bboxes, heights)):
        lw = b[2] - b[0]
        x0 = center_x - lw / 2.0 - b[0]
        y0 = y_cur - b[1]
        if shadow_alpha > 0:
            sd.text(
                (x0 + shadow_offset[0], y0 + shadow_offset[1]),
                txt,
                font=f,
                fill=(0, 0, 0, shadow_alpha),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, shadow_alpha),
            )
        fd.text(
            (x0, y0),
            txt,
            font=f,
            fill=fill,
            stroke_width=stroke_w,
            stroke_fill=outline_color,
        )
        y_cur += lh + (gaps[idx] if idx < len(gaps) else 0)

    if shadow_alpha > 0:
        if shadow_blur > 0:
            sh = sh.filter(ImageFilter.GaussianBlur(radius=shadow_blur))
        canvas.alpha_composite(sh)
    canvas.alpha_composite(fg)
    return (
        int(round(center_x - max_w / 2.0)),
        top_y,
        int(round(center_x + max_w / 2.0)),
        int(round(top_y + total_h)),
    )


def render_text_layer(
    lines: Sequence[Tuple[str, str, int]],
    center_x: int,
    center_y: int,
    canvas_size: Tuple[int, int] = (1080, 1920),
    line_gaps: Optional[Sequence[int]] = None,
    stroke_w: int = 5,
    **kwargs: Any,
) -> Image.Image:
    """Render an RGBA transparent canvas with centered outlined multiline text."""
    cw, ch = int(round(canvas_size[0])), int(round(canvas_size[1]))
    cx, cy = int(round(center_x)), int(round(center_y))
    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    draw_outlined_multiline(img, lines, cx, cy, line_gaps=line_gaps, stroke_w=stroke_w, **kwargs)
    return img


def render_thought_bubble(
    text: str,
    box_cx: int,
    box_cy: int,
    box_w: int,
    box_h: int,
    tail_target: Tuple[int, int],
    font_path: str = r"C:\Windows\Fonts\Rubik-Italic.ttf",
    font_size: int = 34,
    canvas_size: Tuple[int, int] = (1080, 1920),
    supersample: int = 4,
) -> Image.Image:
    """Clean supersampled minimal thought bubble with trailing dots toward subject.

    Optimized: supersamples only the tight padded region around bubble + tail
    instead of allocating a full 4x 1080x1920 canvas (~12x faster, pixel-identical).
    """
    S = max(1, int(supersample))
    cw, ch = int(round(canvas_size[0])), int(round(canvas_size[1]))
    box_cx, box_cy = int(round(box_cx)), int(round(box_cy))
    box_w, box_h = int(round(box_w)), int(round(box_h))
    tail_target = (int(round(tail_target[0])), int(round(tail_target[1])))
    pad = 36
    x_min = max(0, min(box_cx - box_w // 2, tail_target[0]) - pad)
    y_min = max(0, min(box_cy - box_h // 2, tail_target[1]) - pad)
    x_max = min(cw, max(box_cx + box_w // 2, tail_target[0]) + pad)
    y_max = min(ch, max(box_cy + box_h // 2, tail_target[1]) + pad)
    rw = max(16, x_max - x_min)
    rh = max(16, y_max - y_min)

    local = Image.new("RGBA", (rw * S, rh * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(local)

    cx = (box_cx - x_min) * S
    cy = (box_cy - y_min) * S
    bw = box_w * S
    bh = box_h * S
    tx = (tail_target[0] - x_min) * S
    ty = (tail_target[1] - y_min) * S

    sh = Image.new("RGBA", local.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    r = int(min(bw, bh) * 0.44)
    sd.rounded_rectangle(
        [cx - bw // 2, cy - bh // 2 + 4 * S, cx + bw // 2, cy + bh // 2 + 4 * S],
        radius=r,
        fill=(0, 0, 0, 65),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(radius=8 * S))
    local.alpha_composite(sh)

    start_x = cx + int((tx - cx) * 0.35)
    start_y = cy + bh // 2 + 6 * S
    for frac, rad in [(0.15, 11 * S), (0.50, 7 * S), (0.82, 4 * S)]:
        px = int(start_x + (tx - start_x) * frac)
        py = int(start_y + (ty - start_y) * frac)
        d.ellipse(
            [px - rad, py - rad, px + rad, py + rad],
            fill=(250, 246, 240, 232),
            outline=(38, 32, 27, 215),
            width=3 * S,
        )

    d.rounded_rectangle(
        [cx - bw // 2, cy - bh // 2, cx + bw // 2, cy + bh // 2],
        radius=r,
        fill=(250, 246, 240, 235),
        outline=(38, 32, 27, 220),
        width=3 * S,
    )

    f = ImageFont.truetype(font_path, font_size * S)
    bb = d.textbbox((0, 0), text, font=f)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.text((cx - tw / 2 - bb[0], cy - th / 2 - bb[1]), text, font=f, fill=DARK_INK)

    down = local.resize((rw, rh), Image.Resampling.LANCZOS)
    full = Image.new("RGBA", canvas_size, (0, 0, 0, 0))
    full.paste(down, (x_min, y_min), down)
    return full


# ---------------------------------------------------------------------------
# Pre-Cached Animated Vector Sprites
# ---------------------------------------------------------------------------
def render_sweat_drop_sprite(w_box: int = 90, h_box: int = 120, supersample: int = 4) -> Image.Image:
    """Rasterize minimal vector sweat drop sprite ONCE (tight RGBA image)."""
    S = max(1, int(supersample))
    img = Image.new("RGBA", (w_box * S, h_box * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    mx = (w_box * S) // 2
    top_y = 14 * S
    bot_y = 92 * S
    rx = 22 * S
    cy_bot = 68 * S
    pts = [(mx, top_y)]
    for deg in range(-15, 196, 8):
        rad = math.radians(deg)
        pts.append((mx + rx * math.cos(rad), cy_bot + (bot_y - cy_bot) * math.sin(rad)))
    d.polygon(pts, fill=(174, 226, 255, 235), outline=(38, 32, 27, 225))
    d.line(pts + [pts[0]], fill=(38, 32, 27, 225), width=3 * S, joint="curve")
    d.ellipse([mx - 10 * S, cy_bot - 10 * S, mx - 2 * S, cy_bot + 6 * S], fill=(255, 255, 255, 220))
    return img.resize((w_box, h_box), Image.Resampling.LANCZOS)


def _get_clock_dial(radius: int, supersample: int) -> Image.Image:
    key = (radius, supersample)
    if key in _CLOCK_DIAL_CACHE:
        return _CLOCK_DIAL_CACHE[key]
    S = max(1, int(supersample))
    pad = 24
    sz = (radius + pad) * 2
    img = Image.new("RGBA", (sz * S, sz * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = (sz * S) // 2
    r = radius * S

    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.ellipse([c - r, c - r + 4 * S, c + r, c + r + 4 * S], fill=(0, 0, 0, 75))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=6 * S))
    img.alpha_composite(sh)

    d.ellipse([c - r, c - r, c + r, c + r], fill=(250, 246, 240, 230), outline=(38, 32, 27, 235), width=4 * S)
    for i in range(12):
        ang = math.radians(i * 30 - 90)
        r_in = r * (0.76 if i % 3 == 0 else 0.84)
        r_out = r * 0.91
        w = 3 * S if i % 3 == 0 else 2 * S
        d.line(
            [c + r_in * math.cos(ang), c + r_in * math.sin(ang), c + r_out * math.cos(ang), c + r_out * math.sin(ang)],
            fill=(38, 32, 27, 200),
            width=w,
        )
    _CLOCK_DIAL_CACHE[key] = img
    return img


def render_clock_sprite(progress: float, radius: int = 62, supersample: int = 4) -> Image.Image:
    """Render tight RGBA clock sprite using cached dial + spinning hands."""
    S = max(1, int(supersample))
    pad = 24
    sz = (radius + pad) * 2
    dial = _get_clock_dial(radius, S).copy()
    d = ImageDraw.Draw(dial)
    c = (sz * S) // 2
    r = radius * S

    ang_min = math.radians(-90 + progress * 360 * 2.2)
    ang_hr = math.radians(-90 + progress * 360 * 0.35 + 45)
    d.line([c, c, c + r * 0.68 * math.cos(ang_min), c + r * 0.68 * math.sin(ang_min)], fill=(38, 32, 27, 245), width=4 * S)
    d.line([c, c, c + r * 0.45 * math.cos(ang_hr), c + r * 0.45 * math.sin(ang_hr)], fill=(38, 32, 27, 245), width=5 * S)
    d.ellipse([c - 5 * S, c - 5 * S, c + 5 * S, c + 5 * S], fill=(38, 32, 27, 255))
    return dial.resize((sz, sz), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------------------
# Declarative Overlay Objects & ROI-Only Compositing
# ---------------------------------------------------------------------------
@dataclass
class StaticOverlay:
    start: float
    end: float
    image: Image.Image
    anim: str = "slide_up"  # 'slide_up' | 'pop' | 'fade' | 'none'
    fade_in: float = 0.22
    fade_out: float = 0.20
    slide_px: int = 24


@dataclass
class MotionOverlay:
    """Sub-pixel jitter-free zoom/float/soft-focus overlay backed by 2x supersampled BGRA."""

    start: float
    end: float
    image_2x: Image.Image
    center_x: float
    center_y: float
    fade_in: float = 0.50
    fade_out: float = 0.50
    zoom_enter: float = 0.88
    zoom_start: float = 1.00
    zoom_end: float = 1.06
    zoom_exit: float = 1.11
    slide_in_px: float = 20.0
    slide_out_px: float = -10.0
    float_amp_px: float = 4.0
    blur_in: float = 4.5
    blur_out: float = 5.0
    supersample: int = 2


@dataclass
class SweatDropOverlay:
    start: float
    end: float
    cx: int = 835
    y_start: int = 300
    y_end: int = 360
    fade_in: float = 0.18
    fade_out: float = 0.22
    w_box: int = 90
    h_box: int = 120


@dataclass
class ClockOverlay:
    start: float
    end: float
    cx: int = 895
    cy: int = 310
    radius: int = 62
    fade_in: float = 0.18
    fade_out: float = 0.18


def alpha_blend_crop(
    frame_bgr: np.ndarray,
    crop_bgr: np.ndarray,
    crop_a: np.ndarray,
    bbox: Tuple[int, int, int, int],
    alpha_scale: float = 1.0,
    dy: int = 0,
    dx: int = 0,
) -> None:
    """Fast resolution-independent ROI-only alpha blend onto `frame_bgr` in-place."""
    if alpha_scale <= 0.005:
        return
    fh, fw = frame_bgr.shape[:2]
    y0, y1, x0, x1 = bbox
    ny0, ny1 = y0 + dy, y1 + dy
    nx0, nx1 = x0 + dx, x1 + dx

    sy0 = max(0, -ny0)
    sy1 = (y1 - y0) - max(0, ny1 - fh)
    sx0 = max(0, -nx0)
    sx1 = (x1 - x0) - max(0, nx1 - fw)

    dy0, dy1 = max(0, ny0), min(fh, ny1)
    dx0, dx1 = max(0, nx0), min(fw, nx1)
    if dy1 <= dy0 or dx1 <= dx0 or sy1 <= sy0 or sx1 <= sx0:
        return

    a = crop_a[sy0:sy1, sx0:sx1] * float(alpha_scale)
    dst = frame_bgr[dy0:dy1, dx0:dx1]
    blended = crop_bgr[sy0:sy1, sx0:sx1] * a + dst.astype(np.float32) * (1.0 - a)
    dst[:] = np.clip(blended, 0, 255).astype(np.uint8)


def _rgba_pil_to_crop(img: Image.Image) -> Tuple[np.ndarray, np.ndarray]:
    arr = np.array(img, dtype=np.uint8)
    bgr = arr[:, :, [2, 1, 0]].astype(np.float32)
    a = (arr[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
    return bgr, a


class CompiledOverlaySet:
    """Pre-scaled overlays & sprite caches bound to a specific `(target_w, target_h)`."""

    def __init__(
        self,
        overlays: Sequence[Union[StaticOverlay, MotionOverlay, SweatDropOverlay, ClockOverlay]],
        target_w: int,
        target_h: int,
        design_w: int = 1080,
        design_h: int = 1920,
        fast_mode: bool = False,
    ) -> None:
        self.target_w = int(target_w)
        self.target_h = int(target_h)
        self.sx = self.target_w / float(design_w)
        self.sy = self.target_h / float(design_h)
        self.scale_avg = 0.5 * (self.sx + self.sy)
        self.fast_mode = fast_mode
        resample = Image.Resampling.BILINEAR if fast_mode else Image.Resampling.LANCZOS

        self.statics: List[Dict[str, Any]] = []
        self.motions: List[Dict[str, Any]] = []
        self.sweats: List[Dict[str, Any]] = []
        self.clocks: List[Dict[str, Any]] = []

        for ov in overlays:
            if isinstance(ov, StaticOverlay):
                arr = np.array(ov.image, dtype=np.uint8)
                nz = np.nonzero(arr[:, :, 3] > 0)
                if len(nz[0]) == 0:
                    continue
                y0, y1 = int(nz[0].min()), int(nz[0].max()) + 1
                x0, x1 = int(nz[1].min()), int(nz[1].max()) + 1
                tight = ov.image.crop((x0, y0, x1, y1))
                tx0 = int(round(x0 * self.sx))
                ty0 = int(round(y0 * self.sy))
                tw = max(1, int(round((x1 - x0) * self.sx)))
                th = max(1, int(round((y1 - y0) * self.sy)))
                if (tw, th) != tight.size:
                    tight = tight.resize((tw, th), resample)
                crop_bgr, crop_a = _rgba_pil_to_crop(tight)
                self.statics.append({
                    "start": float(ov.start),
                    "end": float(ov.end),
                    "crop_bgr": crop_bgr,
                    "crop_a": crop_a,
                    "bbox": (ty0, ty0 + th, tx0, tx0 + tw),
                    "anim": ov.anim,
                    "fade_in": float(ov.fade_in),
                    "fade_out": float(ov.fade_out),
                    "slide_px": max(1, int(round(ov.slide_px * self.sy))),
                })
            elif isinstance(ov, MotionOverlay):
                ss = max(1, int(ov.supersample))
                sw = max(4, int(round(ov.image_2x.width * self.sx)))
                sh = max(4, int(round(ov.image_2x.height * self.sy)))
                scaled = ov.image_2x.resize((sw, sh), resample) if (sw, sh) != ov.image_2x.size else ov.image_2x
                src_pm = _rgba_to_premultiplied_bgra(scaled)
                max_z = max(float(ov.zoom_enter), float(ov.zoom_start), float(ov.zoom_end), float(ov.zoom_exit), 1.0)
                max_slide = max(abs(float(ov.slide_in_px)), abs(float(ov.slide_out_px))) + abs(float(ov.float_amp_px))
                max_blur = max(float(ov.blur_in), float(ov.blur_out))
                cx_out = float(ov.center_x) * self.sx
                cy_out = float(ov.center_y) * self.sy
                inv_ss = 1.0 / float(ss)
                max_half_w = int(math.ceil((sw * 0.5) * inv_ss * (max_z + 0.04) + (max_blur * 3.0 + 12.0) * self.sx))
                max_half_h = int(math.ceil((sh * 0.5) * inv_ss * (max_z + 0.04) + (max_slide + max_blur * 3.0 + 12.0) * self.sy))
                rx0 = max(0, int(math.floor(cx_out - max_half_w)))
                ry0 = max(0, int(math.floor(cy_out - max_half_h)))
                rx1 = min(self.target_w, int(math.ceil(cx_out + max_half_w)))
                ry1 = min(self.target_h, int(math.ceil(cy_out + max_half_h)))
                if rx1 > rx0 + 1 and ry1 > ry0 + 1:
                    self.motions.append({
                        "start": float(ov.start),
                        "end": float(ov.end),
                        "src_pm": src_pm,
                        "sw": sw,
                        "sh": sh,
                        "inv_ss": inv_ss,
                        "rx0": rx0,
                        "ry0": ry0,
                        "rx1": rx1,
                        "ry1": ry1,
                        "rw": rx1 - rx0,
                        "rh": ry1 - ry0,
                        "roi_cx": cx_out - rx0,
                        "roi_cy": cy_out - ry0,
                        "fade_in": float(ov.fade_in),
                        "fade_out": float(ov.fade_out),
                        "zoom_enter": float(ov.zoom_enter),
                        "zoom_start": float(ov.zoom_start),
                        "zoom_end": float(ov.zoom_end),
                        "zoom_exit": float(ov.zoom_exit),
                        "slide_in_px": float(ov.slide_in_px) * self.sy,
                        "slide_out_px": float(ov.slide_out_px) * self.sy,
                        "float_amp_px": float(ov.float_amp_px) * self.sy,
                        "blur_in": float(ov.blur_in),
                        "blur_out": float(ov.blur_out),
                    })
            elif isinstance(ov, SweatDropOverlay):
                sp = render_sweat_drop_sprite(ov.w_box, ov.h_box, supersample=2 if fast_mode else 4)
                tw = max(2, int(round(sp.width * self.sx)))
                th = max(2, int(round(sp.height * self.sy)))
                if (tw, th) != sp.size:
                    sp = sp.resize((tw, th), resample)
                crop_bgr, crop_a = _rgba_pil_to_crop(sp)
                self.sweats.append({
                    "start": float(ov.start),
                    "end": float(ov.end),
                    "cx": int(round(ov.cx * self.sx)),
                    "y_start": float(ov.y_start * self.sy),
                    "y_end": float(ov.y_end * self.sy),
                    "fade_in": float(ov.fade_in),
                    "fade_out": float(ov.fade_out),
                    "w": tw,
                    "h": th,
                    "crop_bgr": crop_bgr,
                    "crop_a": crop_a,
                })
            elif isinstance(ov, ClockOverlay):
                self.clocks.append({
                    "start": float(ov.start),
                    "end": float(ov.end),
                    "cx": int(round(ov.cx * self.sx)),
                    "cy": int(round(ov.cy * self.sy)),
                    "radius": ov.radius,
                    "fade_in": float(ov.fade_in),
                    "fade_out": float(ov.fade_out),
                    "cache": {},
                })

    def composite(self, frame_bgr: np.ndarray, t: float) -> None:
        for item in self.statics:
            st, en = item["start"], item["end"]
            if st <= t <= en:
                dt_in = t - st
                dt_out = en - t
                alpha = 1.0
                dy = 0
                if item["fade_in"] > 0 and dt_in < item["fade_in"]:
                    u = ease_out_cubic(dt_in / item["fade_in"])
                    alpha = u
                    if item["anim"] == "slide_up":
                        dy = int(round(item["slide_px"] * (1.0 - u)))
                elif item["fade_out"] > 0 and dt_out < item["fade_out"]:
                    alpha = max(0.0, dt_out / item["fade_out"])
                alpha_blend_crop(frame_bgr, item["crop_bgr"], item["crop_a"], item["bbox"], alpha_scale=alpha, dy=dy)

        for m in self.motions:
            st, en = m["start"], m["end"]
            if st <= t <= en:
                dur = max(0.05, en - st)
                dt_in = t - st
                dt_out = en - t
                u_life = (t - st) / dur

                zoom = m["zoom_start"] + (m["zoom_end"] - m["zoom_start"]) * u_life
                dy = math.sin(u_life * math.pi * 2.0) * m["float_amp_px"]
                blur_sigma = 0.0
                alpha_scale = 1.0

                if m["fade_in"] > 0 and dt_in < m["fade_in"]:
                    p = ease_out_cubic(dt_in / m["fade_in"])
                    zoom = m["zoom_enter"] + (m["zoom_start"] - m["zoom_enter"]) * p
                    dy += m["slide_in_px"] * (1.0 - p)
                    blur_sigma = m["blur_in"] * (1.0 - p) * self.scale_avg
                    alpha_scale = p
                elif m["fade_out"] > 0 and dt_out < m["fade_out"]:
                    p = ease_in_quad(1.0 - dt_out / m["fade_out"])
                    zoom = m["zoom_end"] + (m["zoom_exit"] - m["zoom_end"]) * p
                    dy += m["slide_out_px"] * p
                    blur_sigma = m["blur_out"] * p * self.scale_avg
                    alpha_scale = 1.0 - p

                if alpha_scale <= 0.004:
                    continue

                eff_s = m["inv_ss"] * zoom
                mat = np.array(
                    [
                        [eff_s, 0.0, m["roi_cx"] - eff_s * (m["sw"] * 0.5)],
                        [0.0, eff_s, (m["roi_cy"] + dy) - eff_s * (m["sh"] * 0.5)],
                    ],
                    dtype=np.float32,
                )
                warped = cv2.warpAffine(
                    m["src_pm"],
                    mat,
                    (m["rw"], m["rh"]),
                    flags=cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT,
                    borderValue=(0.0, 0.0, 0.0, 0.0),
                )
                if blur_sigma > 0.35:
                    warped = cv2.GaussianBlur(warped, (0, 0), sigmaX=blur_sigma, sigmaY=blur_sigma)

                dst = frame_bgr[m["ry0"] : m["ry1"], m["rx0"] : m["rx1"]].astype(np.float32)
                a = warped[:, :, 3:4] * alpha_scale
                frame_bgr[m["ry0"] : m["ry1"], m["rx0"] : m["rx1"]] = np.clip(
                    warped[:, :, :3] * alpha_scale + dst * (1.0 - a), 0, 255
                ).astype(np.uint8)

        for sw in self.sweats:
            st, en = sw["start"], sw["end"]
            if st <= t <= en:
                dur = max(1e-4, en - st)
                prog = (t - st) / dur
                alpha = min(
                    1.0,
                    (t - st) / max(1e-4, sw["fade_in"]),
                    (en - t) / max(1e-4, sw["fade_out"]),
                )
                cy = int(round(sw["y_start"] + (sw["y_end"] - sw["y_start"]) * ease_out_cubic(prog)))
                x0 = sw["cx"] - sw["w"] // 2
                y0 = cy - sw["h"] // 2
                alpha_blend_crop(
                    frame_bgr,
                    sw["crop_bgr"],
                    sw["crop_a"],
                    (y0, y0 + sw["h"], x0, x0 + sw["w"]),
                    alpha_scale=alpha,
                )

        for ck in self.clocks:
            st, en = ck["start"], ck["end"]
            if st <= t <= en:
                dur = max(1e-4, en - st)
                prog = (t - st) / dur
                alpha = min(
                    1.0,
                    (t - st) / max(1e-4, ck["fade_in"]),
                    (en - t) / max(1e-4, ck["fade_out"]),
                )
                # Quantize hand angle in preview mode (24 steps) for near-zero CPU cost
                q_key = int(round(prog * 24)) if self.fast_mode else int(round(prog * 120))
                cached = ck["cache"].get(q_key)
                if cached is None:
                    q_prog = q_key / (24.0 if self.fast_mode else 120.0)
                    sp = render_clock_sprite(q_prog, radius=ck["radius"], supersample=2 if self.fast_mode else 4)
                    tw = max(4, int(round(sp.width * self.sx)))
                    th = max(4, int(round(sp.height * self.sy)))
                    if (tw, th) != sp.size:
                        sp = sp.resize((tw, th), Image.Resampling.BILINEAR if self.fast_mode else Image.Resampling.LANCZOS)
                    crop_bgr, crop_a = _rgba_pil_to_crop(sp)
                    cached = (crop_bgr, crop_a, tw, th)
                    ck["cache"][q_key] = cached
                crop_bgr, crop_a, tw, th = cached
                x0 = ck["cx"] - tw // 2
                y0 = ck["cy"] - th // 2
                alpha_blend_crop(frame_bgr, crop_bgr, crop_a, (y0, y0 + th, x0, x0 + tw), alpha_scale=alpha)


# ---------------------------------------------------------------------------
# Effects: Dramatic Drop B&W Glitch & C2 Fast-Forward
# ---------------------------------------------------------------------------
def _get_vignette(h: int, w: int) -> np.ndarray:
    key = (h, w)
    vig = _VIGNETTE_CACHE.get(key)
    if vig is None:
        yy, xx = np.ogrid[:h, :w]
        dist2 = ((xx - w / 2.0) / (w * 0.65)) ** 2 + ((yy - h / 2.0) / (h * 0.65)) ** 2
        vig = np.clip(1.0 - 0.35 * dist2, 0.55, 1.0).astype(np.float32)
        _VIGNETTE_CACHE[key] = vig
    return vig


def apply_bw_glitch(frame_bgr: np.ndarray, tail_t: float, frame_idx: int) -> np.ndarray:
    """Resolution-independent high-contrast B&W + tape glitch effect (Preset Dramatic Drop)."""
    h, w = frame_bgr.shape[:2]
    sy = h / 1920.0
    sx = w / 1080.0

    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray = np.clip((gray - 128.0) * 1.28 + 120.0, 0, 255)
    gray = (gray * _get_vignette(h, w)).astype(np.uint8)
    out = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    burst = 1.0 if tail_t < 0.45 else (0.75 if (frame_idx % 19) < 3 else 0.18)
    rng = np.random.default_rng(frame_idx * 131 + 7)
    n_slices = int(4 + 8 * burst)
    max_y = max(1, h - max(8, int(round(40 * sy))))
    min_sh = max(2, int(round(6 * sy)))
    max_sh = max(min_sh + 1, int(round((18 + 38 * burst) * sy)))
    max_shift = max(2, int(round((12 + 34 * burst) * sx)))

    for _ in range(n_slices):
        y0 = int(rng.integers(0, max_y))
        sh = int(rng.integers(min_sh, max_sh))
        shift = int(rng.integers(-max_shift, max_shift + 1))
        if shift != 0:
            out[y0 : y0 + sh] = np.roll(out[y0 : y0 + sh], shift, axis=1)

    if burst > 0.5:
        c_shift = max(1, int(round((4 + 6 * burst) * sx)))
        out[:, :, 2] = np.roll(out[:, :, 2], c_shift, axis=1)
        out[:, :, 0] = np.roll(out[:, :, 0], -c_shift, axis=1)

    step = max(2, int(round(4 * sy)))
    out[::step, :, :] = (out[::step, :, :].astype(np.float32) * 0.88).astype(np.uint8)
    return out


def apply_fast_forward(
    src_frames: Sequence[np.ndarray],
    dt_src: float,
    dt_out: float,
    fps: float,
    with_tape_fx: bool = True,
) -> List[np.ndarray]:
    """Generate C2 smooth speed-ramp frames (1x -> ~2x -> 1x) with optional subtle tape fx."""
    n_src = len(src_frames)
    if n_src == 0:
        return []
    n_out = max(1, int(round(dt_out * fps)))
    out_frames: List[np.ndarray] = []
    for j in range(n_out):
        u = j / float(max(1, n_out - 1)) if n_out > 1 else 0.0
        # C2 curve: t_rel(u) = dt_src*u - (dt_src - dt_out)*sin(2*pi*u)/(2*pi)
        t_rel = dt_src * u - (dt_src - dt_out) * math.sin(2.0 * math.pi * u) / (2.0 * math.pi)
        pos = max(0.0, min(n_src - 1.0, (t_rel / max(1e-4, dt_src)) * (n_src - 1)))
        i0 = int(math.floor(pos))
        i1 = min(n_src - 1, i0 + 1)
        frac = pos - i0
        if frac <= 0.01 or i0 == i1:
            fr = src_frames[i0].copy()
        else:
            fr = cv2.addWeighted(src_frames[i0], 1.0 - frac, src_frames[i1], frac, 0.0)
        if with_tape_fx:
            env = math.sin(math.pi * u) ** 1.4
            if env > 0.08:
                c_shift = max(1, int(round(4 * env * (fr.shape[1] / 1080.0))))
                fr[:, :, 2] = np.roll(fr[:, :, 2], c_shift, axis=1)
                fr[:, :, 0] = np.roll(fr[:, :, 0], -c_shift, axis=1)
        out_frames.append(fr)
    return out_frames


# ---------------------------------------------------------------------------
# Cached Audio Mixing
# ---------------------------------------------------------------------------
def _file_sig(path: str) -> Dict[str, Any]:
    st = os.stat(path)
    return {"path": str(Path(path).resolve()).lower(), "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)}


def prepare_mixed_audio_cached(
    src_video: str,
    cache_dir: str,
    total_out_dur: float,
    *,
    drop_mp3: Optional[str] = None,
    switch_sec: Optional[float] = None,
    crossfade_out: float = 0.08,
    crossfade_in: float = 0.04,
    fade_out: float = 0.50,
    output_name: str = "mixed_audio",
    bitrate: str = "192k",
    sample_rate: int = 48000,
) -> Tuple[str, bool]:
    """Mix original audio (+ optional drop MP3) with deterministic SHA-256 disk caching.

    Returns `(audio_path, was_cached)`.
    """
    os.makedirs(cache_dir, exist_ok=True)
    sig_payload: Dict[str, Any] = {
        "src_video": _file_sig(src_video),
        "drop_mp3": _file_sig(drop_mp3) if drop_mp3 else None,
        "switch_sec": round(float(switch_sec), 4) if switch_sec is not None else None,
        "total_out_dur": round(float(total_out_dur), 4),
        "crossfade_out": round(float(crossfade_out), 4),
        "crossfade_in": round(float(crossfade_in), 4),
        "fade_out": round(float(fade_out), 4),
        "bitrate": bitrate,
        "sample_rate": sample_rate,
    }
    digest = hashlib.sha256(json.dumps(sig_payload, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    out_audio = os.path.join(cache_dir, f"{output_name}_{digest}.m4a")
    if os.path.isfile(out_audio) and os.path.getsize(out_audio) > 1024:
        return out_audio, True

    ff = get_ffmpeg()
    fade_start = max(0.0, float(total_out_dur) - float(fade_out))

    if drop_mp3 and switch_sec is not None:
        tail_audio_dur = max(0.1, float(total_out_dur) - float(switch_sec))
        fc = (
            f"[0:a]atrim=0:{switch_sec:.4f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={max(0.0, switch_sec - crossfade_out):.4f}:d={crossfade_out:.4f}[a0];"
            f"[1:a]atrim=0:{tail_audio_dur:.4f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={crossfade_in:.4f}[a1];"
            f"[a0][a1]concat=n=2:v=0:a=1,"
            f"afade=t=out:st={fade_start:.4f}:d={fade_out:.4f}[aout]"
        )
        cmd = [
            ff, "-y", "-hide_banner", "-v", "error",
            "-i", src_video,
            "-i", drop_mp3,
            "-filter_complex", fc,
            "-map", "[aout]",
            "-c:a", "aac", "-b:a", bitrate, "-ar", str(sample_rate),
            out_audio,
        ]
    else:
        af = f"atrim=0:{total_out_dur:.4f},asetpts=PTS-STARTPTS,afade=t=out:st={fade_start:.4f}:d={fade_out:.4f}"
        cmd = [
            ff, "-y", "-hide_banner", "-v", "error",
            "-i", src_video,
            "-vn", "-af", af,
            "-c:a", "aac", "-b:a", bitrate, "-ar", str(sample_rate),
            out_audio,
        ]

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not os.path.isfile(out_audio):
        raise RuntimeError(f"Audio mix fallito:\n{proc.stderr[-800:]}")
    return out_audio, False


# ---------------------------------------------------------------------------
# TimeMap & High-Speed Video Stream Renderer
# ---------------------------------------------------------------------------
@dataclass
class TimelineSegment:
    src_start: float
    src_end: float
    speed: float = 1.0  # < 1.0 = slow-mo, > 1.0 = fast-forward
    effect: Optional[str] = None  # None | 'bw_glitch' | 'fast_forward'
    lag_fps: Optional[float] = None  # e.g. 15.0 for choppy stutter in dramatic drop


def build_time_map(segments: Sequence[TimelineSegment]) -> Tuple[List[Dict[str, List[float]]], float, bool, str]:
    """Compute piecewise linear `timeMap`, total output duration, and `alignmentValid`."""
    t_map: List[Dict[str, List[float]]] = []
    out_cursor = 0.0
    prev_src_end = -1.0
    valid = True
    reason = ""

    for seg in segments:
        src_dur = max(0.0, float(seg.src_end) - float(seg.src_start))
        if src_dur <= 1e-4:
            continue
        spd = max(0.05, float(seg.speed))
        out_dur = src_dur / spd
        if seg.src_start < prev_src_end - 1e-3:
            valid = False
            reason = "Segmenti non monotonici o sovrapposti."
        if seg.effect == "fast_forward":
            # Non-linear C2 curve: still monotonic, mark as valid unless complex
            pass
        t_map.append({
            "src": [round(float(seg.src_start), 4), round(float(seg.src_end), 4)],
            "out": [round(out_cursor, 4), round(out_cursor + out_dur, 4)],
        })
        out_cursor += out_dur
        prev_src_end = float(seg.src_end)

    return t_map, round(out_cursor, 4), valid, reason


def map_out_to_src(out_sec: float, time_map: Sequence[Dict[str, List[float]]]) -> float:
    if not time_map:
        return max(0.0, float(out_sec))
    for seg in time_map:
        o0, o1 = seg["out"]
        s0, s1 = seg["src"]
        if out_sec <= o1 or seg is time_map[-1]:
            if o1 <= o0 + 1e-6:
                return s0
            u = max(0.0, min(1.0, (out_sec - o0) / (o1 - o0)))
            return s0 + u * (s1 - s0)
    return time_map[-1]["src"][1]


def _read_ffmpeg_frames(
    src_video: str,
    out_w: int,
    out_h: int,
    out_fps: float,
    src_start: float = 0.0,
    src_dur: Optional[float] = None,
    fast_scale: bool = True,
) -> subprocess.Popen:
    ff = get_ffmpeg()
    cmd = [ff, "-hide_banner", "-v", "error"]
    if src_start > 0.01:
        cmd += ["-ss", format_timestamp(src_start)]
    cmd += ["-i", src_video]
    if src_dur is not None and src_dur > 0.01:
        cmd += ["-t", format_timestamp(src_dur)]
    flags = "fast_bilinear" if fast_scale else "lanczos"
    vf = f"fps={out_fps:.4f},scale={out_w}:{out_h}:flags={flags}"
    cmd += ["-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def render_video_stream(
    src_video: str,
    out_path: str,
    overlays: Sequence[Union[StaticOverlay, MotionOverlay, SweatDropOverlay, ClockOverlay]],
    *,
    mode: str = "preview",
    audio_path: Optional[str] = None,
    mute_audio: bool = False,
    audio_preset: Optional[str] = None,
    audio_filter: Optional[str] = None,
    audio_fade_in: float = 0.0,
    audio_fade_out: float = 0.0,
    audio_bitrate: Optional[str] = None,
    video_fade_in: float = 0.0,
    video_fade_out: float = 0.0,
    segments: Optional[Sequence[TimelineSegment]] = None,
    preview_short_side: int = 480,
    preview_fps: float = 15.0,
    range_start: Optional[float] = None,
    range_end: Optional[float] = None,
    design_size: Optional[Tuple[int, int]] = None,
    audio_cached: bool = False,
    allow_cloud: bool = False,
    preset: Optional[str] = None,
    crf: Optional[int] = None,
) -> Dict[str, Any]:
    """Render full or ranged video in `preview` (ultra-fast 480p/15fps) or `final` (full-res slow crf 14).

    Preserves source video audio by default when `audio_path` is omitted and `mute_audio=False`.
    Supports single-pass video fades (`video_fade_in`/`video_fade_out`) and audio mastering/fades.
    """
    t0 = time.perf_counter()
    assert_safe_video_output_path(out_path, allow_cloud=allow_cloud)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    meta = probe_video(src_video)
    src_w = int(meta["width"] or 1080)
    src_h = int(meta["height"] or 1920)
    src_fps = float(meta["fps"] or 30.0)
    src_dur = float(meta["duration"] or 0.0)
    src_has_audio = bool(meta.get("has_audio", False))
    dw, dh = design_size if design_size else (src_w, src_h)

    if mute_audio:
        effective_audio_path: Optional[str] = None
    elif audio_path is not None:
        if not os.path.isfile(audio_path):
            raise FileNotFoundError(f"Traccia audio non trovata: {audio_path}")
        effective_audio_path = audio_path
    elif src_has_audio:
        effective_audio_path = src_video
    else:
        effective_audio_path = None

    if not segments:
        segments = [TimelineSegment(0.0, src_dur, speed=1.0)]
    time_map, total_out_dur, alignment_valid, alignment_reason = build_time_map(segments)

    is_preview = mode == "preview"
    if is_preview:
        out_w, out_h = preview_dims(src_w, src_h, short_side=preview_short_side)
        out_fps = min(src_fps, float(preview_fps)) if preview_fps > 0 else src_fps
    else:
        out_w, out_h = src_w - (src_w % 2), src_h - (src_h % 2)
        out_fps = src_fps

    # Range clamping
    r_start = max(0.0, float(range_start)) if range_start is not None else 0.0
    r_end = min(total_out_dur, float(range_end)) if range_end is not None else total_out_dur
    is_sliced = (r_start > 0.01) or (r_end < total_out_dur - 0.01)
    out_dur = max(0.05, r_end - r_start)

    compiled = CompiledOverlaySet(overlays, out_w, out_h, design_w=dw, design_h=dh, fast_mode=is_preview)

    # Writer FFmpeg process
    ff = get_ffmpeg()
    final_preset = str(preset) if preset else "slow"
    final_crf = str(crf if crf is not None else 14)
    enc_args = (
        ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-tune", "fastdecode", "-pix_fmt", "yuv420p"]
        if is_preview
        else ["-c:v", "libx264", "-preset", final_preset, "-crf", final_crf, "-pix_fmt", "yuv420p"]
    )
    w_cmd = [
        ff, "-y", "-hide_banner", "-v", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", "bgr24", "-s", f"{out_w}x{out_h}", "-r", f"{out_fps:.4f}",
        "-i", "-",
    ]

    af_chain = build_audio_filter_chain(
        audio_preset=audio_preset,
        audio_filter=audio_filter,
        fade_in=audio_fade_in,
        fade_out=audio_fade_out,
        total_dur=out_dur,
    )
    if effective_audio_path:
        audio_seek = (
            float(segments[0].src_start) if (effective_audio_path == src_video and len(segments) == 1) else 0.0
        ) + r_start
        need_audio_trim = (
            is_sliced
            or (audio_seek > 0.01)
            or (effective_audio_path == src_video and len(segments) == 1 and segments[0].src_end < src_dur - 0.05)
        )
        if need_audio_trim:
            w_cmd += ["-ss", format_timestamp(audio_seek), "-t", format_timestamp(out_dur), "-i", effective_audio_path]
        else:
            w_cmd += ["-i", effective_audio_path]

        if af_chain:
            eff_ab = audio_bitrate or ("192k" if is_preview else "256k")
            a_args = ["-map", "0:v:0", "-map", "1:a:0", "-af", af_chain, "-c:a", "aac", "-b:a", eff_ab]
        elif need_audio_trim:
            a_args = ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", audio_bitrate or "192k"]
        else:
            a_args = ["-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"]
    else:
        a_args = ["-map", "0:v:0", "-an"]

    vf_parts: List[str] = []
    if video_fade_in and float(video_fade_in) > 0.0:
        vf_parts.append(f"fade=t=in:st=0:d={float(video_fade_in):.3f}")
    if video_fade_out and float(video_fade_out) > 0.0:
        vf_st = max(0.0, out_dur - float(video_fade_out))
        vf_parts.append(f"fade=t=out:st={vf_st:.3f}:d={float(video_fade_out):.3f}")
    if vf_parts:
        w_cmd += ["-vf", ",".join(vf_parts)]

    w_cmd += [*a_args, *enc_args, "-movflags", "+faststart", "-shortest", out_path]
    writer = subprocess.Popen(w_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert writer.stdin is not None

    frame_bytes = out_w * out_h * 3
    out_cursor = 0.0

    for seg in segments:
        seg_src_dur = max(0.0, seg.src_end - seg.src_start)
        if seg_src_dur <= 1e-4:
            continue
        seg_out_dur = seg_src_dur / max(0.05, seg.speed)
        seg_out_start = out_cursor
        seg_out_end = out_cursor + seg_out_dur
        out_cursor = seg_out_end

        # Skip segments completely outside requested range
        if seg_out_end <= r_start or seg_out_start >= r_end:
            continue

        clip_out_start = max(seg_out_start, r_start)
        clip_out_end = min(seg_out_end, r_end)
        local_out_start = clip_out_start - seg_out_start
        local_out_end = clip_out_end - seg_out_start
        local_src_start = seg.src_start + local_out_start * seg.speed
        local_src_dur = (local_out_end - local_out_start) * seg.speed

        if abs(seg.speed - 1.0) < 1e-3 and seg.effect is None:
            # Fast streaming 1:1 pass directly from FFmpeg reader -> overlay -> FFmpeg writer
            reader = _read_ffmpeg_frames(
                src_video, out_w, out_h, out_fps,
                src_start=local_src_start, src_dur=local_src_dur, fast_scale=is_preview,
            )
            assert reader.stdout is not None
            idx = 0
            n_expected = int(round((local_out_end - local_out_start) * out_fps))
            while idx < n_expected:
                raw = reader.stdout.read(frame_bytes)
                if len(raw) < frame_bytes:
                    break
                fr = np.frombuffer(raw, dtype=np.uint8).reshape((out_h, out_w, 3)).copy()
                t_out = clip_out_start + idx / out_fps
                compiled.composite(fr, t_out)
                writer.stdin.write(fr.tobytes())
                idx += 1
            reader.stdout.close()
            reader.wait()
        else:
            # Buffered segment (slow-mo / dramatic drop / fast-forward)
            reader = _read_ffmpeg_frames(
                src_video, out_w, out_h, out_fps,
                src_start=local_src_start, src_dur=local_src_dur + 0.15, fast_scale=is_preview,
            )
            assert reader.stdout is not None
            buf: List[np.ndarray] = []
            while True:
                raw = reader.stdout.read(frame_bytes)
                if len(raw) < frame_bytes:
                    break
                buf.append(np.frombuffer(raw, dtype=np.uint8).reshape((out_h, out_w, 3)).copy())
            reader.stdout.close()
            reader.wait()
            if not buf:
                continue

            if seg.effect == "fast_forward":
                ff_frames = apply_fast_forward(buf, local_src_dur, local_out_end - local_out_start, out_fps)
                for j, fr in enumerate(ff_frames):
                    t_out = clip_out_start + j / out_fps
                    compiled.composite(fr, t_out)
                    writer.stdin.write(fr.tobytes())
            else:
                n_out = max(1, int(round((local_out_end - local_out_start) * out_fps)))
                hold_step = max(1, int(round(out_fps / seg.lag_fps))) if (seg.lag_fps and seg.lag_fps > 0) else 1
                last_held: Optional[np.ndarray] = None
                for j in range(n_out):
                    t_out = clip_out_start + j / out_fps
                    tail_t = t_out - seg_out_start
                    if j % hold_step == 0 or last_held is None:
                        src_idx = min(len(buf) - 1, int(round((j / float(max(1, n_out - 1))) * (len(buf) - 1)))) if n_out > 1 else 0
                        base = buf[src_idx]
                        last_held = apply_bw_glitch(base, tail_t, j) if seg.effect == "bw_glitch" else base.copy()
                    fr_out = last_held.copy()
                    compiled.composite(fr_out, t_out)
                    writer.stdin.write(fr_out.tobytes())

    writer.stdin.close()
    stderr_txt = writer.stderr.read().decode("utf-8", errors="replace") if writer.stderr else ""
    rc = writer.wait()
    if rc != 0 or not os.path.isfile(out_path):
        raise RuntimeError(f"FFmpeg encode fallito ({rc}):\n{stderr_txt[-1000:]}")

    out_meta = probe_video(out_path)
    out_has_audio = bool(out_meta.get("has_audio", False))
    if effective_audio_path is not None and not out_has_audio:
        raise RuntimeError(f"Output video privo di traccia audio inatteso: {out_path}")

    elapsed = round(time.perf_counter() - t0, 2)
    size_mb = round(os.path.getsize(out_path) / (1024 * 1024), 2)
    return {
        "ok": True,
        "mode": mode,
        "outputPath": str(Path(out_path).resolve()),
        "durationSec": round(out_dur, 3),
        "totalOutDurationSec": round(total_out_dur, 3),
        "width": out_w,
        "height": out_h,
        "fps": round(out_fps, 2),
        "elapsedSec": elapsed,
        "sizeMb": size_mb,
        "hasAudio": out_has_audio,
        "audioSource": effective_audio_path or "",
        "audioCached": audio_cached,
        "timeMap": time_map,
        "alignmentValid": alignment_valid,
        "alignmentReason": alignment_reason,
        "isSliced": is_sliced,
    }


# ---------------------------------------------------------------------------
# Social Platform Safe Zones (9:16 Reels/TikTok/Shorts & 16:9 YouTube)
# ---------------------------------------------------------------------------
_SAFE_ZONES_CACHE: Optional[Dict[str, Any]] = None


def _get_safe_zones_profiles() -> Dict[str, Any]:
    global _SAFE_ZONES_CACHE
    if _SAFE_ZONES_CACHE is None:
        try:
            _SAFE_ZONES_CACHE = (load_safe_zones() or {}).get("profiles") or {}
        except Exception:
            _SAFE_ZONES_CACHE = {}
    return _SAFE_ZONES_CACHE


def resolve_default_safe_zone(
    width: int,
    height: int,
    profile_name: Optional[str] = "auto",
) -> Tuple[str, Dict[str, Any]]:
    """Resolve safe-zone profile name and definition from dimensions or explicit name.

    When `profile_name == "auto"` (default):
      - vertical (`h > w * 1.25`)  -> `social_vertical_9x16`
      - portrait (`h > w * 1.05`)  -> `instagram_feed_4x5`
      - horizontal (`w > h * 1.25`) -> `youtube_16x9`
      - square otherwise            -> `generic_1x1`
    """
    req = str(profile_name or "").strip().lower()
    if not req or req == "none":
        return ("none", {})

    w = max(1, int(width))
    h = max(1, int(height))
    if req == "auto":
        if h > w * 1.25:
            resolved = "social_vertical_9x16"
        elif h > w * 1.05:
            resolved = "instagram_feed_4x5"
        elif w > h * 1.25:
            resolved = "youtube_16x9"
        else:
            resolved = "generic_1x1"
    else:
        resolved = req

    profiles = _get_safe_zones_profiles()
    prof = profiles.get(resolved) or {}
    if not prof and req == "auto" and resolved == "social_vertical_9x16":
        resolved = "instagram_reels_9x16"
        prof = profiles.get(resolved) or {}
    return (resolved, prof)


def get_safe_box_px(
    width: int,
    height: int,
    profile_name: Optional[str] = "auto",
    for_subject: bool = False,
) -> Tuple[int, int, int, int]:
    """Return `(x0, y0, x1, y1)` pixel bounds of `safeBox` (or `subjectSafeBox`)."""
    W, H = int(width), int(height)
    _, prof = resolve_default_safe_zone(W, H, profile_name)
    if not prof:
        return (0, 0, W, H)
    sb = (prof.get("subjectSafeBox") if for_subject else None) or prof.get("safeBox") or {}
    x0 = int(round(float(sb.get("left", 0.0)) * W))
    y0 = int(round(float(sb.get("top", 0.0)) * H))
    x1 = int(round((1.0 - float(sb.get("right", 0.0))) * W))
    y1 = int(round((1.0 - float(sb.get("bottom", 0.0))) * H))
    return (x0, y0, x1, y1)


def check_boxes_in_safe_zone(
    width: int,
    height: int,
    boxes: Sequence[Tuple[str, Tuple[int, int, int, int]]],
    profile_name: Optional[str] = "auto",
    for_subject: bool = False,
) -> Dict[str, Any]:
    """Check whether `(label, (x0, y0, x1, y1))` boxes stay inside the platform safe zone."""
    W, H = int(width), int(height)
    resolved_name, prof = resolve_default_safe_zone(W, H, profile_name)
    if not prof:
        return {
            "ok": True,
            "profile": "none",
            "safeBoxPx": [0, 0, W, H],
            "warnings": [],
            "details": [],
        }

    sx0, sy0, sx1, sy1 = get_safe_box_px(W, H, resolved_name, for_subject=for_subject)
    ui_zones = prof.get("uiZones") or []

    warnings: List[str] = []
    details: List[Dict[str, Any]] = []
    all_ok = True

    for label, bbox in boxes:
        x0, y0, x1, y1 = (int(round(v)) for v in bbox)
        item_warns: List[str] = []
        if x0 < sx0:
            item_warns.append(f"sx fuori di {sx0 - x0}px (x0={x0} < {sx0})")
        if x1 > sx1:
            item_warns.append(f"dx fuori di {x1 - sx1}px (x1={x1} > {sx1})")
        if y0 < sy0:
            item_warns.append(f"alto fuori di {sy0 - y0}px (y0={y0} < {sy0})")
        if y1 > sy1:
            item_warns.append(f"basso fuori di {y1 - sy1}px (y1={y1} > {sy1})")

        overlapped_zones: List[str] = []
        if not for_subject:
            for uz in ui_zones:
                r = uz.get("rect") or {}
                ux0 = int(round(float(r.get("x", 0.0)) * W))
                uy0 = int(round(float(r.get("y", 0.0)) * H))
                ux1 = int(round((float(r.get("x", 0.0)) + float(r.get("w", 0.0))) * W))
                uy1 = int(round((float(r.get("y", 0.0)) + float(r.get("h", 0.0))) * H))
                if x0 < ux1 and x1 > ux0 and y0 < uy1 and y1 > uy0:
                    zname = str(uz.get("name") or uz.get("label") or "ui_zone")
                    overlapped_zones.append(zname)

        ok = len(item_warns) == 0
        if not ok:
            all_ok = False
            warnings.append(f"[{label}] " + "; ".join(item_warns))

        details.append({
            "label": label,
            "bbox": [x0, y0, x1, y1],
            "ok": ok,
            "warnings": item_warns,
            "overlappedUiZones": overlapped_zones,
        })

    return {
        "ok": all_ok,
        "profile": resolved_name,
        "safeBoxPx": [sx0, sy0, sx1, sy1],
        "warnings": warnings,
        "details": details,
    }


def draw_safe_zone_overlay(
    frame: Union[np.ndarray, Image.Image],
    profile_name: Optional[str] = "auto",
    *,
    for_subject: bool = False,
    show_labels: bool = True,
) -> Union[np.ndarray, Image.Image]:
    """Draw semi-transparent red UI zones and green safe box on a BGR ndarray or PIL Image."""
    is_np = isinstance(frame, np.ndarray)
    base = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).convert("RGBA") if is_np else frame.convert("RGBA")
    W, H = base.size
    resolved_name, prof = resolve_default_safe_zone(W, H, profile_name)
    if not prof:
        return frame.copy() if is_np else frame

    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov, "RGBA")
    lw = max(2, int(round(min(W, H) * 0.004)))

    for uz in prof.get("uiZones") or []:
        r = uz.get("rect") or {}
        ux0 = int(round(float(r.get("x", 0.0)) * W))
        uy0 = int(round(float(r.get("y", 0.0)) * H))
        ux1 = int(round((float(r.get("x", 0.0)) + float(r.get("w", 0.0))) * W))
        uy1 = int(round((float(r.get("y", 0.0)) + float(r.get("h", 0.0))) * H))
        draw.rectangle([ux0, uy0, ux1, uy1], fill=(239, 68, 68, 44), outline=(239, 68, 68, 150), width=max(1, lw // 2))

    sx0, sy0, sx1, sy1 = get_safe_box_px(W, H, resolved_name, for_subject=for_subject)
    draw.rectangle([sx0, sy0, sx1, sy1], outline=(34, 197, 94, 210), width=lw)

    if show_labels:
        try:
            fs = max(12, int(round(min(W, H) * 0.024)))
            font = ImageFont.truetype(r"C:\Windows\Fonts\Rubik-Bold.ttf", fs)
        except Exception:
            font = ImageFont.load_default()
        tag = f"SAFE {'SUBJ ' if for_subject else ''}{resolved_name}"
        tb = draw.textbbox((0, 0), tag, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        draw.rectangle([sx0, max(0, sy0 - th - 10), sx0 + tw + 14, sy0], fill=(22, 163, 74, 215))
        draw.text((sx0 + 7, max(0, sy0 - th - 6) - tb[1]), tag, fill=(255, 255, 255, 255), font=font)

    comp = Image.alpha_composite(base, ov).convert("RGB")
    if is_np:
        return cv2.cvtColor(np.array(comp), cv2.COLOR_RGB2BGR)
    return comp


# ---------------------------------------------------------------------------
# QA Contact Sheet & 3:4 Cover Headroom Validator
# ---------------------------------------------------------------------------
def render_qa_contact_sheet(
    frames: Sequence[Tuple[str, Union[np.ndarray, Image.Image]]],
    out_dir: str,
    prefix: str = "qa_sheet",
    cols: int = 4,
    rows: int = 2,
    cell_short_side: int = 420,
    img_format: str = "jpg",
    jpeg_quality: int = 82,
    safe_zone: Optional[str] = "auto",
) -> List[str]:
    """Generate 1-2 high-readability 4x2 QA contact sheets with header labels ABOVE each frame.

    Never overlaps any label onto the frame itself (respects Sotto-Skill 05 Anti-Pattern #6).
    When `safe_zone` is not None/"none", draws platform UI danger zones & green safe box on each tile.
    """
    os.makedirs(out_dir, exist_ok=True)
    if not frames:
        return []

    per_sheet = max(1, int(cols) * int(rows))
    pad = 12
    header_h = 34
    saved_paths: List[str] = []

    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\Rubik-Bold.ttf", 18)
    except Exception:
        try:
            font = ImageFont.truetype("arial.ttf", 18)
        except Exception:
            font = ImageFont.load_default()

    for sheet_idx in range(0, len(frames), per_sheet):
        batch = frames[sheet_idx : sheet_idx + per_sheet]
        pil_items: List[Tuple[str, Image.Image]] = []
        for lbl, fr in batch:
            if isinstance(fr, np.ndarray):
                im = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
            else:
                im = fr.convert("RGB")
            if safe_zone and str(safe_zone).strip().lower() != "none":
                im = draw_safe_zone_overlay(im, profile_name=safe_zone, show_labels=False)
            cw, ch = preview_dims(im.width, im.height, short_side=cell_short_side)
            if (cw, ch) != im.size:
                im = im.resize((cw, ch), Image.Resampling.LANCZOS)
            pil_items.append((lbl, im))

        cell_w = max(im.width for _, im in pil_items)
        cell_h = max(im.height for _, im in pil_items)
        actual_rows = int(math.ceil(len(pil_items) / float(cols)))
        sheet_w = cols * cell_w + (cols + 1) * pad
        sheet_h = actual_rows * (cell_h + header_h) + (actual_rows + 1) * pad

        sheet = Image.new("RGB", (sheet_w, sheet_h), (15, 23, 42))
        draw = ImageDraw.Draw(sheet)

        for i, (lbl, im) in enumerate(pil_items):
            r = i // cols
            c = i % cols
            x0 = pad + c * (cell_w + pad)
            y0 = pad + r * (cell_h + header_h + pad)
            draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h - 2], fill=(30, 41, 59))
            draw.text((x0 + 8, y0 + 7), str(lbl)[:46], fill=(248, 250, 252), font=font)
            sheet.paste(im, (x0, y0 + header_h))

        num = (sheet_idx // per_sheet) + 1
        fmt_norm = str(img_format or "jpg").strip().lower().lstrip(".")
        if fmt_norm == "png":
            out_p = os.path.join(out_dir, f"{prefix}_{num}.png")
            sheet.save(out_p, "PNG")
        else:
            out_p = os.path.join(out_dir, f"{prefix}_{num}.jpg")
            sheet.save(out_p, "JPEG", quality=int(jpeg_quality), optimize=True)
        saved_paths.append(str(Path(out_p).resolve()))

    return saved_paths


def save_qa_closeup(
    frame: Union[np.ndarray, Image.Image],
    bbox: Tuple[int, int, int, int],
    out_path: str,
    *,
    margin_px: int = 64,
    jpeg_quality: int = 92,
) -> str:
    """Save a 1:1 close-up JPEG crop around a text/graphic bbox to catch clipping or blur."""
    if isinstance(frame, np.ndarray):
        im = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    else:
        im = frame.convert("RGB")
    w, h = im.size
    m = max(0, int(margin_px))
    x0 = max(0, int(round(bbox[0])) - m)
    y0 = max(0, int(round(bbox[1])) - m)
    x1 = min(w, int(round(bbox[2])) + m)
    y1 = min(h, int(round(bbox[3])) + m)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"Bounding box close-up non valida: {bbox!r} per immagine {w}x{h}")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    im.crop((x0, y0, x1, y1)).save(out_path, "JPEG", quality=int(jpeg_quality), optimize=True)
    return str(Path(out_path).resolve())


def check_cover_headroom_3x4(
    image_size: Tuple[int, int],
    text_boxes: Sequence[Tuple[str, Tuple[int, int, int, int]]],
    *,
    subject_top_y: Optional[int] = None,
    min_margin_pct: float = 4.0,
    grid_y_range: Tuple[int, int] = (285, 1635),
    cover_image: Optional[Image.Image] = None,
    grid_check_out: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate that all cover text blocks fit cleanly inside the 3:4 Instagram grid (y=285..1635)
    with >= `min_margin_pct` (default 4%) headroom from grid edges and optional subject top.
    """
    W, H = int(image_size[0]), int(image_size[1])
    g_top = int(round(grid_y_range[0] * (H / 1920.0)))
    g_bot = int(round(grid_y_range[1] * (H / 1920.0)))
    grid_h = max(1, g_bot - g_top)

    warnings: List[str] = []
    details: List[Dict[str, Any]] = []
    all_ok = True

    for label, (x0, y0, x1, y1) in text_boxes:
        top_margin_px = y0 - g_top
        bot_margin_px = g_bot - y1
        top_margin_pct = round((top_margin_px / float(grid_h)) * 100.0, 2)
        bot_margin_pct = round((bot_margin_px / float(grid_h)) * 100.0, 2)
        inside = (y0 >= g_top) and (y1 <= g_bot)
        block_ok = inside

        if not inside:
            all_ok = False
            if y0 < g_top:
                warnings.append(f"[{label}] tagliato in alto fuori griglia 3:4 (y0={y0} < {g_top}, fuori di {g_top - y0}px).")
            if y1 > g_bot:
                warnings.append(f"[{label}] tagliato in basso fuori griglia 3:4 (y1={y1} > {g_bot}, fuori di {y1 - g_bot}px).")
        else:
            if top_margin_pct < min_margin_pct and bot_margin_pct >= min_margin_pct and y0 < (g_top + grid_h * 0.35):
                all_ok = False
                block_ok = False
                warnings.append(f"[{label}] margine superiore troppo stretto ({top_margin_pct}% < {min_margin_pct}%).")
            if bot_margin_pct < min_margin_pct and top_margin_pct >= min_margin_pct and y1 > (g_bot - grid_h * 0.35):
                all_ok = False
                block_ok = False
                warnings.append(f"[{label}] margine inferiore troppo stretto ({bot_margin_pct}% < {min_margin_pct}%).")

        subj_clearance_pct: Optional[float] = None
        if subject_top_y is not None and y1 <= subject_top_y + 40 and y0 < subject_top_y:
            clearance_px = subject_top_y - y1
            subj_clearance_pct = round((clearance_px / float(grid_h)) * 100.0, 2)
            if subj_clearance_pct < min_margin_pct:
                all_ok = False
                block_ok = False
                warnings.append(f"[{label}] troppo vicino alla testa/soggetto ({subj_clearance_pct}% < {min_margin_pct}%).")

        details.append({
            "label": label,
            "bbox": [x0, y0, x1, y1],
            "insideGrid": inside,
            "topMarginPct": top_margin_pct,
            "bottomMarginPct": bot_margin_pct,
            "subjectClearancePct": subj_clearance_pct,
            "ok": block_ok,
        })

    if cover_image is not None and grid_check_out:
        os.makedirs(os.path.dirname(os.path.abspath(grid_check_out)), exist_ok=True)
        grid = cover_image.convert("RGBA").copy()
        ov = Image.new("RGBA", grid.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(ov)
        gd.rectangle([0, 0, W, g_top], fill=(0, 0, 0, 125))
        gd.rectangle([0, g_bot, W, H], fill=(0, 0, 0, 125))
        line_col = (34, 197, 94, 255) if all_ok else (239, 68, 68, 255)
        gd.line([(0, g_top), (W, g_top)], fill=line_col, width=5)
        gd.line([(0, g_bot), (W, g_bot)], fill=line_col, width=5)
        for d_item in details:
            bx0, by0, bx1, by1 = d_item["bbox"]
            bcol = (34, 197, 94, 220) if d_item["ok"] else (239, 68, 68, 240)
            gd.rectangle([bx0, by0, bx1, by1], outline=bcol, width=3)
        status_txt = "3:4 GRID OK" if all_ok else f"3:4 GRID WARN ({len(warnings)})"
        gd.rectangle([24, 24, 380, 74], fill=line_col)
        try:
            f = ImageFont.truetype(r"C:\Windows\Fonts\Rubik-Bold.ttf", 26)
        except Exception:
            f = ImageFont.load_default()
        gd.text((40, 34), status_txt, fill=(15, 23, 42, 255), font=f)
        Image.alpha_composite(grid, ov).convert("RGB").save(grid_check_out, "PNG")

    return {
        "ok": all_ok,
        "gridYRange": [g_top, g_bot],
        "minMarginPct": min_margin_pct,
        "warnings": warnings,
        "details": details,
        "gridCheckPath": str(Path(grid_check_out).resolve()) if (cover_image is not None and grid_check_out) else "",
    }
