"""Deterministic Brand-Aware GFX Engine for tools/video/.

Implements Sotto-Skill 05 ("Principio Zero Amatorialita" + Visual-First Design Loop)
parameterized by <USER_ROOT>/video/brands/<slug>/brand.json and interfaced with
video-studio EDL bundles.

Subcommands:
    render-style-tile   Generate a 1920x1280 brand Style Tile (palette, Cases A/B/C, LT, 3:4 cover).
    plan-from-edl       Build a brand-aware GFX plan from a video-studio *_edl.json.
    preview-overlays    Render full-res RGBA overlays + clean & safe-zone previews on real frames.
    render-cover        Compose a branded cover respecting grid safe-zones + side-by-side grid check.
    render-video        Apply all RGBA overlays in a single FFmpeg pass (-c:a copy) + clean verify frames.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._brand_store import (  # noqa: E402
    SCHEMA_VERSION,
    atomic_write_json,
    load_effective_profile,
    resolve_portable_ref,
    resolve_user_root,
    wcag_contrast_ratio,
)
from tools.video._common import (  # noqa: E402
    add_brand_args,
    add_preview_args,
    assert_safe_video_output_path,
    ensure_utf8_stdout,
    format_timestamp,
    get_ffmpeg,
    parse_preview_range,
    preview_encode_args,
    preview_scale_filter,
    probe_video,
)

_SKIP_MARKER_PATTERNS = (
    "fade-in",
    "fade in",
    "fade-out",
    "fade out",
    "copertina",
    "istantanea",
    "cover",
)

_ROLE_PREFIX_MAP = {
    "[TITLE]": "opening_title",
    "[OPENING]": "opening_title",
    "[LT]": "lower_third",
    "[LOWER]": "lower_third",
    "[CALLOUT]": "callout",
    "[CHAPTER]": "chapter",
}


# ---------------------------------------------------------------------------
# Color, Typography & Layout Primitives
# ---------------------------------------------------------------------------

def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = (hex_color or "#26201B").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (38, 32, 27)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def hex_to_rgba(hex_color: str, alpha_01: float = 1.0) -> Tuple[int, int, int, int]:
    r, g, b = hex_to_rgb(hex_color)
    a = int(round(max(0.0, min(1.0, float(alpha_01))) * 255))
    return (r, g, b, a)


def apply_typographic_quotes(text: str) -> str:
    """Convert straight ASCII quotes/apostrophes into editorial curly quotes."""
    if not text:
        return text
    out: List[str] = []
    open_q = True
    for ch in text:
        if ch == '"':
            out.append("\u201c" if open_q else "\u201d")
            open_q = not open_q
        elif ch == "'":
            out.append("\u2019")
        else:
            out.append(ch)
    return "".join(out)


def load_role_font(profile: Dict[str, Any], role: str, size_px: int) -> ImageFont.FreeTypeFont:
    size_px = max(10, int(round(size_px)))
    rf = ((profile.get("_meta") or {}).get("resolvedFonts") or {}).get(role) or {}
    fpath = rf.get("resolvedPath")
    if fpath and os.path.isfile(fpath):
        try:
            return ImageFont.truetype(fpath, size_px)
        except Exception:
            pass
    # Fallback to Georgia / Bahnschrift if available
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for cand in ("georgia.ttf", "bahnschrift.ttf"):
        p = win_fonts / cand
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size_px)
            except Exception:
                pass
    return ImageFont.load_default()


def _format_text_for_role(text: str, typo_spec: Dict[str, Any]) -> str:
    s = (text or "").strip()
    if typo_spec.get("useTypographicQuotes", False):
        s = apply_typographic_quotes(s)
    if typo_spec.get("uppercase", False):
        s = s.upper()
    return s


def measure_tracked_text(
    text: str,
    font: ImageFont.FreeTypeFont,
    tracking: float = 0.0,
) -> Tuple[float, float, Tuple[int, int, int, int]]:
    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    if not text:
        return 0.0, 0.0, (0, 0, 0, 0)
    advances = [tmp.textlength(ch, font=font) for ch in text]
    total_w = float(sum(advances) + tracking * max(0, len(text) - 1))
    bbox = tmp.textbbox((0, 0), text, font=font)
    text_h = float(bbox[3] - bbox[1])
    return total_w, text_h, bbox


def _resolve_optional_user_root(cli_user_root: Optional[str], brand_id: Optional[str]) -> Optional[Path]:
    """Resolve user_root strictly when --brand or --user-root is given; gracefully otherwise."""
    if cli_user_root or brand_id:
        return resolve_user_root(cli_user_root)
    try:
        return resolve_user_root(None)
    except (RuntimeError, FileNotFoundError):
        return None


def balanced_wrap(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: float,
    tracking: float = 0.0,
    max_lines: int = 3,
) -> List[str]:
    """Wrap text into <= max_lines while balancing line widths to avoid orphan words."""
    words = (text or "").strip().split()
    if not words:
        return []
    full = " ".join(words)
    w_full, _, _ = measure_tracked_text(full, font, tracking)
    if w_full <= max_width:
        return [full]
    if len(words) == 1:
        if max_lines <= 1 or len(full) <= 1:
            return [full]
        # Character-level hard-wrap fallback for a single overlong token
        chunks: List[str] = []
        curr_chars = ""
        for ch in full:
            cand = curr_chars + ch
            cw, _, _ = measure_tracked_text(cand, font, tracking)
            if curr_chars and cw > max_width and len(chunks) < max_lines - 1:
                chunks.append(curr_chars)
                curr_chars = ch
            else:
                curr_chars = cand
        if curr_chars:
            chunks.append(curr_chars)
        return chunks

    # Greedy pass to find minimal required line count
    greedy: List[str] = []
    curr: List[str] = []
    for wd in words:
        cand = " ".join(curr + [wd])
        cw, _, _ = measure_tracked_text(cand, font, tracking)
        if curr and cw > max_width:
            greedy.append(" ".join(curr))
            curr = [wd]
        else:
            curr.append(wd)
    if curr:
        greedy.append(" ".join(curr))

    n_lines = min(max_lines, len(greedy))
    if n_lines <= 1:
        return [full]

    if n_lines == 2:
        best_split = None
        best_score = float("inf")
        for i in range(1, len(words)):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:])
            w1, _, _ = measure_tracked_text(l1, font, tracking)
            w2, _, _ = measure_tracked_text(l2, font, tracking)
            overflow = max(0.0, w1 - max_width) + max(0.0, w2 - max_width)
            score = overflow * 100.0 + abs(w1 - w2)
            if score < best_score:
                best_score = score
                best_split = [l1, l2]
        return best_split or greedy[:2]

    # For 3 lines, search balanced 2-cut split
    best_split3 = None
    best_score3 = float("inf")
    n = len(words)
    for i in range(1, n - 1):
        l1 = " ".join(words[:i])
        w1, _, _ = measure_tracked_text(l1, font, tracking)
        for j in range(i + 1, n):
            l2 = " ".join(words[i:j])
            l3 = " ".join(words[j:])
            w2, _, _ = measure_tracked_text(l2, font, tracking)
            w3, _, _ = measure_tracked_text(l3, font, tracking)
            overflow = max(0.0, w1 - max_width) + max(0.0, w2 - max_width) + max(0.0, w3 - max_width)
            mean_w = (w1 + w2 + w3) / 3.0
            var_w = (w1 - mean_w) ** 2 + (w2 - mean_w) ** 2 + (w3 - mean_w) ** 2
            score = overflow * 10000.0 + var_w
            if score < best_score3:
                best_score3 = score
                best_split3 = [l1, l2, l3]
    return best_split3 or greedy[:max_lines]


def draw_tracked_text(
    img: Image.Image,
    anchor: Tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: Tuple[int, int, int, int],
    tracking: float = 0.0,
    align: str = "center",
    shadow: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[int, int, int, int]:
    """Draw text glyph-by-glyph with real pixel tracking and optional soft diffuse shadow."""
    if not text:
        x, y = int(round(anchor[0])), int(round(anchor[1]))
        return (x, y, x, y)

    tmp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    advances = [tmp.textlength(ch, font=font) for ch in text]
    total_w = float(sum(advances) + tracking * max(0, len(text) - 1))
    bbox = tmp.textbbox((0, 0), text, font=font)
    text_h = float(bbox[3] - bbox[1])

    if align == "left":
        x0 = float(anchor[0])
    elif align == "right":
        x0 = float(anchor[0]) - total_w
    else:
        x0 = float(anchor[0]) - total_w / 2.0
    y0 = float(anchor[1]) - text_h / 2.0 - bbox[1]

    if shadow:
        dx, dy, blur, alpha = shadow
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        cx = x0
        for ch, adv in zip(text, advances):
            sd.text((cx + dx, y0 + dy), ch, font=font, fill=(10, 8, 6, alpha))
            cx += adv + tracking
        sh = sh.filter(ImageFilter.GaussianBlur(radius=blur))
        img.alpha_composite(sh)

    fg = Image.new("RGBA", img.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    cx = x0
    for ch, adv in zip(text, advances):
        fd.text((cx, y0), ch, font=font, fill=fill)
        cx += adv + tracking
    img.alpha_composite(fg)

    return (
        int(round(x0)),
        int(round(anchor[1] - text_h / 2.0)),
        int(round(x0 + total_w)),
        int(round(anchor[1] + text_h / 2.0)),
    )


def apply_edge_scrim(
    img: Image.Image,
    edge: str = "bottom",
    span_ratio: float = 0.40,
    max_alpha_01: float = 0.38,
    color_hex: str = "#120E0B",
) -> None:
    """Apply a vectorized cubic-smoothstep cinematic edge gradient scrim (Case C only)."""
    w, h = img.size
    span = max(2, int(round(h * max(0.05, min(0.85, span_ratio)))))
    max_a = int(round(max(0.0, min(0.65, max_alpha_01)) * 255))
    r, g, b = hex_to_rgb(color_hex)

    t = np.linspace(0.0, 1.0, span, dtype=np.float32)
    smooth = t * t * (3.0 - 2.0 * t)
    alpha_col = np.clip(np.round(smooth * max_a), 0, 255).astype(np.uint8)
    if edge == "top":
        alpha_col = alpha_col[::-1]

    arr = np.zeros((h, w, 4), dtype=np.uint8)
    if edge == "top":
        arr[0:span, :, 0] = r
        arr[0:span, :, 1] = g
        arr[0:span, :, 2] = b
        arr[0:span, :, 3] = alpha_col[:, None]
    else:
        y_start = h - span
        arr[y_start:h, :, 0] = r
        arr[y_start:h, :, 1] = g
        arr[y_start:h, :, 2] = b
        arr[y_start:h, :, 3] = alpha_col[:, None]

    img.alpha_composite(Image.fromarray(arr, mode="RGBA"))


# ---------------------------------------------------------------------------
# Background Analysis (Case A / B / C), Safe Zones & Watermark
# ---------------------------------------------------------------------------

def analyze_frame_region(
    frame_img: Image.Image,
    norm_rect: Tuple[float, float, float, float],
) -> Dict[str, Any]:
    """Classify a normalized region (x0, y0, x1, y1) into Case A (light), B (dark), or C (complex)."""
    w, h = frame_img.size
    x0 = max(0, min(w - 2, int(round(norm_rect[0] * w))))
    y0 = max(0, min(h - 2, int(round(norm_rect[1] * h))))
    x1 = max(x0 + 2, min(w, int(round(norm_rect[2] * w))))
    y1 = max(y0 + 2, min(h, int(round(norm_rect[3] * h))))

    roi = np.asarray(frame_img.convert("RGB").crop((x0, y0, x1, y1)), dtype=np.float32)
    lum = 0.2126 * roi[:, :, 0] + 0.7152 * roi[:, :, 1] + 0.0722 * roi[:, :, 2]
    mean_lum = float(np.mean(lum))
    std_lum = float(np.std(lum))

    if lum.shape[0] >= 3 and lum.shape[1] >= 3:
        gx = np.abs(np.diff(lum, axis=1))
        gy = np.abs(np.diff(lum, axis=0))
        edge_density = float(0.5 * (np.mean(gx) + np.mean(gy)))
    else:
        edge_density = 0.0

    if std_lum > 42.0 or edge_density > 18.0 or (75.0 <= mean_lum <= 175.0 and std_lum > 26.0):
        bg_case = "C"
    elif mean_lum >= 140.0:
        bg_case = "A"
    else:
        bg_case = "B"

    return {
        "bgCase": bg_case,
        "meanLum": round(mean_lum, 1),
        "stdLum": round(std_lum, 1),
        "edgeDensity": round(edge_density, 2),
    }


def check_safe_zone(
    bbox_px: Tuple[int, int, int, int],
    W: int,
    H: int,
    safe_zone_profile: Optional[Dict[str, Any]],
) -> List[str]:
    if not safe_zone_profile or not isinstance(safe_zone_profile.get("safeBox"), dict):
        return []
    sb = safe_zone_profile["safeBox"]
    sx0 = int(round(float(sb.get("left", 0.0)) * W))
    sy0 = int(round(float(sb.get("top", 0.0)) * H))
    sx1 = int(round((1.0 - float(sb.get("right", 0.0))) * W))
    sy1 = int(round((1.0 - float(sb.get("bottom", 0.0))) * H))

    x0, y0, x1, y1 = bbox_px
    warnings: List[str] = []
    if x0 < sx0:
        warnings.append(f"Margine sinistro fuori safe zone di {sx0 - x0}px")
    if x1 > sx1:
        warnings.append(f"Margine destro fuori safe zone di {x1 - sx1}px (rischio pulsanti UI)")
    if y0 < sy0:
        warnings.append(f"Margine superiore fuori safe zone di {sy0 - y0}px")
    if y1 > sy1:
        warnings.append(f"Margine inferiore fuori safe zone di {y1 - sy1}px (rischio caption/UI)")
    return warnings


def draw_safe_zone_guides(
    img: Image.Image,
    safe_zone_profile: Optional[Dict[str, Any]],
) -> Image.Image:
    out = img.convert("RGBA").copy()
    if not safe_zone_profile:
        return out.convert("RGB")
    W, H = out.size
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ov, "RGBA")

    # Tinted UI overlays
    for uz in safe_zone_profile.get("uiZones") or []:
        r = uz.get("rect") or {}
        ux0 = int(round(float(r.get("x", 0.0)) * W))
        uy0 = int(round(float(r.get("y", 0.0)) * H))
        ux1 = int(round((float(r.get("x", 0.0)) + float(r.get("w", 0.0))) * W))
        uy1 = int(round((float(r.get("y", 0.0)) + float(r.get("h", 0.0))) * H))
        draw.rectangle([ux0, uy0, ux1, uy1], fill=(239, 68, 68, 46), outline=(239, 68, 68, 130), width=2)

    # Safe box (green)
    sb = safe_zone_profile.get("safeBox") or {}
    if sb:
        sx0 = int(round(float(sb.get("left", 0.0)) * W))
        sy0 = int(round(float(sb.get("top", 0.0)) * H))
        sx1 = int(round((1.0 - float(sb.get("right", 0.0))) * W))
        sy1 = int(round((1.0 - float(sb.get("bottom", 0.0))) * H))
        draw.rectangle([sx0, sy0, sx1, sy1], outline=(34, 197, 94, 230), width=4)

    # Optional 3:4 grid crop box (amber)
    gb = safe_zone_profile.get("gridCropBox") or {}
    if gb:
        gx0 = int(round(float(gb.get("left", 0.0)) * W))
        gy0 = int(round(float(gb.get("top", 0.0)) * H))
        gx1 = int(round((1.0 - float(gb.get("right", 0.0))) * W))
        gy1 = int(round((1.0 - float(gb.get("bottom", 0.0))) * H))
        draw.rectangle([gx0, gy0, gx1, gy1], outline=(245, 158, 11, 235), width=4)

    # Optional 1:1 inner square box (cyan)
    sq = safe_zone_profile.get("innerSquareBox") or {}
    if sq:
        qx0 = int(round(float(sq.get("left", 0.0)) * W))
        qy0 = int(round(float(sq.get("top", 0.0)) * H))
        qx1 = int(round((1.0 - float(sq.get("right", 0.0))) * W))
        qy1 = int(round((1.0 - float(sq.get("bottom", 0.0))) * H))
        draw.rectangle([qx0, qy0, qx1, qy1], outline=(56, 189, 248, 180), width=2)

    return Image.alpha_composite(out, ov).convert("RGB")


def apply_watermark(
    overlay_img: Image.Image,
    frame_bg: Image.Image,
    profile: Dict[str, Any],
) -> None:
    wm = ((profile.get("visualIdentity") or {}).get("watermark")) or {}
    if not wm.get("enabled"):
        return
    meta = profile.get("_meta") or {}
    brand_dir = Path(meta["brandDir"]) if meta.get("brandDir") else None
    user_root = Path(meta["userRoot"]) if meta.get("userRoot") else None
    if brand_dir is None:
        return

    W, H = overlay_img.size
    pos = str(wm.get("position") or "top_right")
    width_ratio = float(wm.get("widthRatio") or 0.11)
    opacity = max(0.0, min(1.0, float(wm.get("opacity") or 0.65)))
    margin = int(wm.get("marginPx") or 48)

    # Sample target corner luminance to pick dark vs light logo
    if "right" in pos:
        rx0, rx1 = 0.75, 0.98
    else:
        rx0, rx1 = 0.02, 0.25
    if "bottom" in pos:
        ry0, ry1 = 0.80, 0.98
    else:
        ry0, ry1 = 0.02, 0.20

    corner_info = analyze_frame_region(frame_bg, (rx0, ry0, rx1, ry1))
    ref_key = "assetDark" if corner_info["meanLum"] >= 140.0 else "assetLight"
    logo_ref = str(wm.get(ref_key) or "")
    try:
        logo_path = resolve_portable_ref(logo_ref, brand_dir=brand_dir, user_root=user_root)
    except ValueError:
        return
    if logo_path is None or not logo_path.is_file():
        return

    logo = Image.open(logo_path).convert("RGBA")
    target_w = max(24, int(round(W * width_ratio)))
    target_h = max(12, int(round(logo.height * (target_w / max(1, logo.width)))))
    max_h = max(12, int(round(H * 0.25)))
    if target_h > max_h:
        scale = max_h / float(target_h)
        target_h = max_h
        target_w = max(12, int(round(target_w * scale)))
    logo = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)

    arr = np.array(logo, dtype=np.float32)
    arr[:, :, 3] = np.clip(arr[:, :, 3] * opacity, 0, 255)
    logo = Image.fromarray(arr.astype(np.uint8), mode="RGBA")

    x = (W - target_w - margin) if "right" in pos else margin
    y = (H - target_h - margin) if "bottom" in pos else margin
    overlay_img.alpha_composite(logo, dest=(max(0, x), max(0, y)))


def _extract_single_frame(video_path: str, time_sec: float, tmp_png: Path) -> Image.Image:
    ff = get_ffmpeg()
    tmp_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ff, "-y", "-hide_banner", "-v", "error",
        "-ss", format_timestamp(max(0.0, time_sec)),
        "-i", video_path,
        "-frames:v", "1",
        str(tmp_png),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    img = Image.open(tmp_png).convert("RGB")
    img.load()
    return img


# ---------------------------------------------------------------------------
# Item Overlay Renderer (opening_title, lower_third, callout)
# ---------------------------------------------------------------------------

def _fit_wrapped_font(
    profile: Dict[str, Any],
    role: str,
    text: str,
    initial_px: int,
    max_w: float,
    tracking: float = 0.0,
    max_lines: int = 3,
) -> Tuple[ImageFont.FreeTypeFont, int, List[str]]:
    """Step font size down cleanly if wrapped lines still exceed max_w."""
    min_px = max(20, int(round(initial_px * 0.55)))
    px = max(min_px, int(round(initial_px)))
    font = load_role_font(profile, role, px)
    lines = balanced_wrap(text, font, max_w, tracking=tracking, max_lines=max_lines)
    while lines and px > min_px:
        widest = max(measure_tracked_text(ln, font, tracking)[0] for ln in lines)
        if widest <= max_w:
            break
        px = max(min_px, px - 2)
        font = load_role_font(profile, role, px)
        lines = balanced_wrap(text, font, max_w, tracking=tracking, max_lines=max_lines)
    return font, px, lines


def _render_gfx_item_overlay(
    item: Dict[str, Any],
    frame_bg: Image.Image,
    profile: Dict[str, Any],
) -> Tuple[Image.Image, Tuple[int, int, int, int], Dict[str, Any]]:
    W, H = frame_bg.size
    vi = profile.get("visualIdentity") or {}
    pal = vi.get("palette") or {}
    typo = vi.get("typography") or {}
    motion = vi.get("motionAndTransitions") or {}
    templates = profile.get("gfxTemplates") or {}

    kind = item.get("kind", "opening_title")
    tpl = templates.get(kind) or {}
    title_raw = str(item.get("title") or "").strip()
    subtitle_raw = str(item.get("subtitle") or "").strip()

    disp_spec = typo.get("display") or {}
    sec_spec = typo.get("secondary") or {}
    sub_spec = typo.get("subtitle") or {}

    title_text = _format_text_for_role(title_raw, disp_spec)
    sec_role = "secondary" if kind == "opening_title" else "subtitle"
    sec_used_spec = sec_spec if sec_role == "secondary" else sub_spec
    subtitle_text = _format_text_for_role(subtitle_raw, sec_used_spec)

    ref_dim = min(W, H)
    title_px = max(24, int(round(ref_dim * float(tpl.get("titleSizeRatio", 0.062)))))
    sub_px = max(16, int(round(ref_dim * float(tpl.get("subtitleSizeRatio", 0.025)))))
    title_font = load_role_font(profile, "display", title_px)
    sub_font = load_role_font(profile, sec_role, sub_px)
    t_track = float(disp_spec.get("defaultTrackingPx", 0.0))
    s_track = float(sec_used_spec.get("defaultTrackingPx", 0.5))

    # Determine anchor and region
    if kind == "lower_third":
        x_ratio = float(item.get("xRatio", tpl.get("xRatio", 0.08)))
        y_ratio = float(item.get("yRatio", tpl.get("yRatio", 0.72)))
        align = "left"
        max_w = W * 0.72
        roi_rect = (max(0.0, x_ratio - 0.02), max(0.0, y_ratio - 0.08), min(1.0, x_ratio + 0.74), min(1.0, y_ratio + 0.10))
    elif kind == "callout":
        x_ratio = float(item.get("xRatio", 0.50))
        y_ratio = float(item.get("yRatio", 0.30))
        align = "center"
        max_w = W * 0.74
        roi_rect = (max(0.0, x_ratio - 0.35), max(0.0, y_ratio - 0.08), min(1.0, x_ratio + 0.35), min(1.0, y_ratio + 0.08))
    else:  # opening_title
        x_ratio = float(item.get("xRatio", 0.50))
        y_ratio = float(item.get("yRatio", tpl.get("yRatio", 0.18)))
        align = "center"
        max_w = W * 0.80
        roi_rect = (0.08, max(0.0, y_ratio - 0.09), 0.92, min(1.0, y_ratio + 0.11))

    bg_info = analyze_frame_region(frame_bg, roi_rect)
    bg_case = item.get("bgCaseOverride") or bg_info["bgCase"]

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Case C: smoothstep edge scrim from nearest edge (zero hard boxes!)
    if bg_case == "C":
        edge = "top" if y_ratio < 0.45 else "bottom"
        span_ratio = min(0.50, max(0.28, (y_ratio + 0.16) if edge == "top" else (1.0 - y_ratio + 0.16)))
        apply_edge_scrim(
            overlay,
            edge=edge,
            span_ratio=span_ratio,
            max_alpha_01=float(pal.get("scrimMaxAlpha", 0.38)),
            color_hex=str(pal.get("scrimColor", "#120E0B")),
        )

    if bg_case == "A":
        fill = hex_to_rgba(str(pal.get("inkOnLight", "#26201B")), float(pal.get("inkOnLightAlpha", 0.92)))
        shadow = None
    elif bg_case == "B":
        fill = hex_to_rgba(str(pal.get("inkOnDark", "#FAF6F0")), float(pal.get("inkOnDarkAlpha", 0.96)))
        shadow = None if motion.get("allowHardShadows") else (0, 2, 12, 95)
    else:
        fill = hex_to_rgba(str(pal.get("inkOnDark", "#FAF6F0")), float(pal.get("inkOnDarkAlpha", 0.96)))
        shadow = (0, 2, 10, 80)

    title_font, title_px, lines = _fit_wrapped_font(
        profile, "display", title_text, title_px, max_w, tracking=t_track, max_lines=3
    )
    line_gap = int(tpl.get("lineGapPx", 18))
    _, single_h, _ = measure_tracked_text(lines[0] if lines else "Ag", title_font, t_track)
    line_step = single_h + max(8, int(round(title_px * 0.22)))

    ax = W * x_ratio
    ay = H * y_ratio
    bboxes: List[Tuple[int, int, int, int]] = []

    total_title_h = line_step * max(0, len(lines) - 1)
    curr_y = ay - total_title_h / 2.0
    for ln in lines:
        bb = draw_tracked_text(overlay, (ax, curr_y), ln, title_font, fill, tracking=t_track, align=align, shadow=shadow)
        bboxes.append(bb)
        curr_y += line_step

    if subtitle_text:
        sub_y = (bboxes[-1][3] if bboxes else ay) + line_gap + sub_px * 0.45
        sub_fill = (fill[0], fill[1], fill[2], int(round(fill[3] * 0.86)))
        sub_bb = draw_tracked_text(
            overlay,
            (ax, sub_y),
            subtitle_text,
            sub_font,
            sub_fill,
            tracking=s_track,
            align=align,
            shadow=shadow,
        )
        bboxes.append(sub_bb)

    if bboxes:
        union_bb = (
            min(b[0] for b in bboxes),
            min(b[1] for b in bboxes),
            max(b[2] for b in bboxes),
            max(b[3] for b in bboxes),
        )
    else:
        union_bb = (int(ax), int(ay), int(ax), int(ay))

    apply_watermark(overlay, frame_bg, profile)
    return overlay, union_bb, {**bg_info, "bgCaseUsed": bg_case}


# ---------------------------------------------------------------------------
# Subcommand 1: render-style-tile
# ---------------------------------------------------------------------------

def cmd_render_style_tile(args: argparse.Namespace) -> int:
    user_root = _resolve_optional_user_root(args.user_root, args.brand)
    profile = load_effective_profile(args.brand, args.format_id, user_root=user_root)
    vi = profile.get("visualIdentity") or {}
    pal = vi.get("palette") or {}
    typo = vi.get("typography") or {}
    meta = profile.get("_meta") or {}

    W, H = 1920, 1280
    board = Image.new("RGBA", (W, H), (244, 241, 236, 255))
    draw = ImageDraw.Draw(board, "RGBA")

    f_disp_lg = load_role_font(profile, "display", 54)
    f_disp_md = load_role_font(profile, "display", 42)
    f_sec_sm = load_role_font(profile, "secondary", 20)
    f_sub_sm = load_role_font(profile, "subtitle", 20)
    f_ui = load_role_font(profile, "subtitle", 16)

    ink_dark = hex_to_rgba(pal.get("inkOnLight", "#26201B"), 0.94)
    ink_light = hex_to_rgba(pal.get("inkOnDark", "#FAF6F0"), 0.96)
    accent = hex_to_rgba(pal.get("accentPrimary", "#C89B6E"), 1.0)

    # Header
    draw.rectangle([0, 0, W, 118], fill=(24, 22, 20, 255))
    draw_tracked_text(
        board,
        (56, 46),
        f"{profile.get('displayName', args.brand)}  —  STYLE TILE",
        f_disp_md,
        ink_light,
        tracking=1.0,
        align="left",
    )
    mood_line = f"{vi.get('aestheticMood', '')}  |  Format: {meta.get('formatId')} ({meta.get('platform')})"
    draw_tracked_text(board, (56, 92), mood_line.upper(), f_ui, accent, tracking=2.0, align="left")

    # Left column (x=56..1320): Palette Swatches + Cases A/B/C + Lower Third
    swatches = [
        ("Ink Light Bg", pal.get("inkOnLight", "#26201B")),
        ("Ink Dark Bg", pal.get("inkOnDark", "#FAF6F0")),
        ("Accent Primary", pal.get("accentPrimary", "#C89B6E")),
        ("Accent Secondary", pal.get("accentSecondary", "#3E4C59")),
        ("Scrim", pal.get("scrimColor", "#120E0B")),
    ]
    sw_x = 56
    sw_y = 148
    sw_w, sw_h = 236, 96
    for label, hx in swatches:
        draw.rounded_rectangle([sw_x, sw_y, sw_x + sw_w, sw_y + sw_h], radius=10, fill=hex_to_rgba(hx, 1.0), outline=(180, 175, 168, 180), width=1)
        lum_bg = 0.2126 * hex_to_rgb(hx)[0] + 0.7152 * hex_to_rgb(hx)[1] + 0.0722 * hex_to_rgb(hx)[2]
        lbl_col = (24, 22, 20, 235) if lum_bg > 135 else (250, 246, 240, 240)
        draw_tracked_text(board, (sw_x + 16, sw_y + 34), label.upper(), f_ui, lbl_col, tracking=1.5, align="left")
        draw_tracked_text(board, (sw_x + 16, sw_y + 64), hx.upper(), f_sub_sm, lbl_col, tracking=1.0, align="left")
        sw_x += sw_w + 18

    # Case A / B / C panels
    panel_w, panel_h = 406, 360
    py = 278
    disp_spec = typo.get("display") or {}
    sec_spec = typo.get("secondary") or {}
    sample_t = _format_text_for_role('"Titolo Editoriale"', disp_spec)
    sample_s = _format_text_for_role("Sottotitolo · Live Session", sec_spec)
    t_tr = float(disp_spec.get("defaultTrackingPx", 0.0))
    s_tr = float(sec_spec.get("defaultTrackingPx", 4.0))

    # Panel A (uniform light)
    pa = Image.new("RGBA", (panel_w, panel_h), (236, 230, 220, 255))
    draw_tracked_text(pa, (24, 28), "CASO A — SFONDO CHIARO", f_ui, (90, 82, 74, 220), tracking=2.0, align="left")
    draw_tracked_text(pa, (panel_w / 2, 165), sample_t, f_disp_md, ink_dark, tracking=t_tr, align="center")
    draw_tracked_text(pa, (panel_w / 2, 222), sample_s, f_sec_sm, ink_dark, tracking=s_tr, align="center")
    board.alpha_composite(pa, dest=(56, py))

    # Panel B (uniform dark)
    pb = Image.new("RGBA", (panel_w, panel_h), (28, 25, 23, 255))
    draw_tracked_text(pb, (24, 28), "CASO B — SFONDO SCURO", f_ui, (195, 185, 175, 220), tracking=2.0, align="left")
    draw_tracked_text(pb, (panel_w / 2, 165), sample_t, f_disp_md, ink_light, tracking=t_tr, align="center", shadow=(0, 2, 12, 95))
    draw_tracked_text(pb, (panel_w / 2, 222), sample_s, f_sec_sm, ink_light, tracking=s_tr, align="center", shadow=(0, 2, 10, 85))
    board.alpha_composite(pb, dest=(56 + panel_w + 18, py))

    # Panel C (complex background + smoothstep bottom scrim)
    pc_arr = np.zeros((panel_h, panel_w, 4), dtype=np.uint8)
    xs = np.linspace(0, 6 * np.pi, panel_w, dtype=np.float32)
    ys = np.linspace(0, 4 * np.pi, panel_h, dtype=np.float32)
    grid = (np.sin(xs)[None, :] * np.cos(ys)[:, None] * 0.5 + 0.5)
    pc_arr[:, :, 0] = np.clip(95 + grid * 135, 0, 255).astype(np.uint8)
    pc_arr[:, :, 1] = np.clip(85 + (1.0 - grid) * 125, 0, 255).astype(np.uint8)
    pc_arr[:, :, 2] = np.clip(70 + grid * 110, 0, 255).astype(np.uint8)
    pc_arr[:, :, 3] = 255
    pc = Image.fromarray(pc_arr, mode="RGBA")
    apply_edge_scrim(pc, edge="bottom", span_ratio=0.58, max_alpha_01=float(pal.get("scrimMaxAlpha", 0.38)), color_hex=str(pal.get("scrimColor", "#120E0B")))
    draw_tracked_text(pc, (24, 28), "CASO C — SCRIM SMOOTHSTEP", f_ui, ink_light, tracking=2.0, align="left", shadow=(0, 1, 6, 120))
    draw_tracked_text(pc, (panel_w / 2, 232), sample_t, f_disp_md, ink_light, tracking=t_tr, align="center", shadow=(0, 2, 10, 80))
    draw_tracked_text(pc, (panel_w / 2, 284), sample_s, f_sec_sm, ink_light, tracking=s_tr, align="center", shadow=(0, 2, 8, 70))
    board.alpha_composite(pc, dest=(56 + (panel_w + 18) * 2, py))

    # Lower-Third specimen + WCAG / Font info box
    lt_y = 668
    lt_w, lt_h = 1254, 250
    plt = Image.new("RGBA", (lt_w, lt_h), (36, 33, 30, 255))
    draw_tracked_text(plt, (36, 34), "LOWER-THIRD SPECIMEN (ALLINEATO A SINISTRA)", f_ui, accent, tracking=2.0, align="left")
    draw_tracked_text(plt, (36, 118), _format_text_for_role("Nome Relatore o Brano", disp_spec), f_disp_lg, ink_light, tracking=t_tr, align="left", shadow=(0, 2, 10, 85))
    draw_tracked_text(plt, (36, 178), _format_text_for_role("Ruolo · Contesto · Dettaglio", typo.get("subtitle") or {}), f_sub_sm, (ink_light[0], ink_light[1], ink_light[2], 215), tracking=1.0, align="left")
    board.alpha_composite(plt, dest=(56, lt_y))

    # Font & WCAG summary footer on left
    wcag_l = wcag_contrast_ratio(pal.get("inkOnLight", "#26201B"), "#F4F1EC")
    wcag_d = wcag_contrast_ratio(pal.get("inkOnDark", "#FAF6F0"), "#1A1816")
    rf = meta.get("resolvedFonts") or {}
    info_lines = [
        f"Display Font: {(rf.get('display') or {}).get('matchedRef')}  |  Secondary: {(rf.get('secondary') or {}).get('matchedRef')}  |  Subtitle: {(rf.get('subtitle') or {}).get('matchedRef')}",
        f"WCAG Contrast — Light Bg: {wcag_l}:1  |  Dark Bg: {wcag_d}:1  |  Scrim Max Alpha: {pal.get('scrimMaxAlpha')}",
        f"Tone of Voice: {(profile.get('socialVoice') or {}).get('toneOfVoice', '')}",
    ]
    iy = 960
    for ln in info_lines:
        draw_tracked_text(board, (56, iy), ln, f_ui, (60, 54, 48, 230), tracking=0.5, align="left")
        iy += 34

    # Right column: 9:16 Cover Mockup with 3:4 IG Grid Safe Zone guides
    mock_w, mock_h = 520, 924
    mx, my = 1348, 148
    mock = Image.new("RGBA", (mock_w, mock_h), (44, 38, 34, 255))
    apply_edge_scrim(mock, edge="bottom", span_ratio=0.52, max_alpha_01=float(pal.get("scrimMaxAlpha", 0.38)), color_hex=str(pal.get("scrimColor", "#120E0B")))
    draw_tracked_text(mock, (mock_w / 2, mock_h * 0.64), _format_text_for_role("KICKER EDITORIALE", sec_spec), f_sec_sm, accent, tracking=3.5, align="center")
    draw_tracked_text(mock, (mock_w / 2, mock_h * 0.72), _format_text_for_role("Titolo Copertina", disp_spec), f_disp_md, ink_light, tracking=t_tr, align="center", shadow=(0, 2, 10, 90))
    mock_with_guides = draw_safe_zone_guides(mock, meta.get("coverSafeZone"))
    board.paste(mock_with_guides, (mx, my))
    draw_tracked_text(board, (mx + mock_w / 2, my + mock_h + 26), "COVER 9:16 + SAFE ZONE GRIGLIA 3:4", f_ui, (60, 54, 48, 230), tracking=1.5, align="center")

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    board.convert("RGB").save(out_p, "PNG")
    payload = {"ok": True, "brandId": args.brand, "formatId": meta.get("formatId"), "out": str(out_p.resolve()), "size": [W, H]}
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Style Tile salvata: {out_p}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 2: plan-from-edl
# ---------------------------------------------------------------------------

def _split_title_subtitle(raw_text: str) -> Tuple[str, str]:
    s = (raw_text or "").strip()
    if "|" in s:
        a, b = s.split("|", 1)
        return a.strip(), b.strip()
    if "\n" in s:
        a, b = s.split("\n", 1)
        return a.strip(), b.strip()
    return s, ""


def _parse_role_and_clean_label(label: str, explicit_role: Optional[str]) -> Tuple[Optional[str], str]:
    txt = (label or "").strip()
    if explicit_role:
        return str(explicit_role).strip().lower(), txt
    upper = txt.upper()
    for pref, role in _ROLE_PREFIX_MAP.items():
        if upper.startswith(pref):
            return role, txt[len(pref):].strip()
    return None, txt


def cmd_plan_from_edl(args: argparse.Namespace) -> int:
    user_root = _resolve_optional_user_root(args.user_root, args.brand)
    profile = load_effective_profile(args.brand, args.format_id, user_root=user_root)
    edl = json.loads(Path(args.edl).read_text(encoding="utf-8-sig"))

    src_video = args.video or ((edl.get("source") or {}).get("sourcePath") or "")
    has_video = bool(src_video and os.path.isfile(src_video))
    meta_vid = probe_video(src_video) if has_video else {}
    W = int(meta_vid.get("width") or (edl.get("source") or {}).get("width") or profile["format"].get("width", 1080))
    H = int(meta_vid.get("height") or (edl.get("source") or {}).get("height") or profile["format"].get("height", 1920))

    templates = profile.get("gfxTemplates") or {}
    motion = (profile.get("visualIdentity") or {}).get("motionAndTransitions") or {}
    fade_in = float(motion.get("textFadeInSec", 0.45))
    fade_out = float(motion.get("textFadeOutSec", 0.45))
    safe_zone = (profile.get("_meta") or {}).get("safeZone")

    items: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    tmp_frame_path = Path(args.out).parent / "_tmp_plan_frame.png"

    # 1. Process markers
    markers = edl.get("markers") or []
    text_marker_count = 0
    for idx, mk in enumerate(markers, start=1):
        mk_id = str(mk.get("id") or f"M{idx}")
        raw_lbl = str(mk.get("label") or mk.get("text") or "").strip()
        low_lbl = raw_lbl.lower()
        t_sec = max(0.0, float(mk.get("timeSec", mk.get("startSec", 0.0))))

        role, clean_lbl = _parse_role_and_clean_label(raw_lbl, mk.get("role"))
        if role == "chapter" or any(tok in low_lbl for tok in _SKIP_MARKER_PATTERNS):
            skipped.append({"id": mk_id, "reason": role or "technical_marker", "label": raw_lbl, "timeSec": t_sec})
            continue
        if not clean_lbl:
            skipped.append({"id": mk_id, "reason": "empty_label", "timeSec": t_sec})
            continue

        if role is None:
            role = "opening_title" if (text_marker_count == 0 and t_sec <= 4.0) else "lower_third"
        text_marker_count += 1

        tpl = templates.get(role) or {}
        dur = float(mk.get("durationSec") or tpl.get("defaultDurationSec", 3.5))
        end_sec = float(mk.get("endSec") or (t_sec + dur))
        title, subtitle = _split_title_subtitle(clean_lbl)

        x_ratio = float(tpl.get("xRatio", 0.50 if role == "opening_title" else 0.08))
        y_ratio = float(tpl.get("yRatio", 0.18 if role == "opening_title" else 0.72))
        bg_info: Dict[str, Any] = {"bgCase": "B"}
        if has_video:
            try:
                frame = _extract_single_frame(src_video, min(t_sec + 0.4, end_sec), tmp_frame_path)
                roi = (0.08, max(0.0, y_ratio - 0.09), 0.92, min(1.0, y_ratio + 0.11))
                bg_info = analyze_frame_region(frame, roi)
            except Exception:
                pass

        est_bb = (
            int(round((0.10 if role == "opening_title" else x_ratio) * W)),
            int(round(max(0.0, y_ratio - 0.05) * H)),
            int(round((0.90 if role == "opening_title" else min(0.85, x_ratio + 0.65)) * W)),
            int(round(min(1.0, y_ratio + 0.06) * H)),
        )
        sz_warn = check_safe_zone(est_bb, W, H, safe_zone)

        items.append(
            {
                "id": mk_id,
                "sourceType": "marker",
                "kind": role,
                "title": title,
                "subtitle": subtitle,
                "startSec": round(t_sec, 3),
                "endSec": round(end_sec, 3),
                "fadeInSec": fade_in,
                "fadeOutSec": fade_out,
                "xRatio": x_ratio,
                "yRatio": y_ratio,
                "bgAnalysis": bg_info,
                "safeZoneWarnings": sz_warn,
            }
        )

    # 2. Process annotations -> callout
    annotations = edl.get("annotations") or []
    for idx, ann in enumerate(annotations, start=1):
        ann_id = str(ann.get("id") or f"A{idx}")
        raw_lbl = str(ann.get("label") or ann.get("text") or "").strip()
        role, clean_lbl = _parse_role_and_clean_label(raw_lbl, ann.get("role"))
        if not clean_lbl:
            skipped.append({"id": ann_id, "reason": "empty_annotation_label"})
            continue
        role = role or "callout"
        tpl = templates.get(role) or {}
        t_sec = max(0.0, float(ann.get("startSec", ann.get("timeSec", 0.0))))
        end_sec = float(ann.get("endSec") or (t_sec + float(tpl.get("defaultDurationSec", 3.0))))

        # Anchor from normalized shape coords if available
        shapes = ann.get("shapes") if isinstance(ann.get("shapes"), list) and ann.get("shapes") else [ann]
        sh0 = shapes[0] if isinstance(shapes[0], dict) else {}
        if "x" in sh0 and "y" in sh0:
            x_ratio = float(sh0.get("x", 0.5)) + float(sh0.get("w", 0.0)) * 0.5
            y_ratio = float(sh0.get("y", 0.3)) + float(sh0.get("h", 0.0)) * 0.5
        elif "x1" in sh0 and "y1" in sh0:
            x_ratio = 0.5 * (float(sh0.get("x1", 0.5)) + float(sh0.get("x2", 0.5)))
            y_ratio = 0.5 * (float(sh0.get("y1", 0.3)) + float(sh0.get("y2", 0.3)))
        else:
            x_ratio, y_ratio = 0.50, 0.30

        x_ratio = max(0.12, min(0.88, round(x_ratio, 4)))
        y_ratio = max(0.10, min(0.85, round(y_ratio, 4)))
        title, subtitle = _split_title_subtitle(clean_lbl)

        bg_info = {"bgCase": "B"}
        if has_video:
            try:
                frame = _extract_single_frame(src_video, min(t_sec + 0.4, end_sec), tmp_frame_path)
                roi = (max(0.0, x_ratio - 0.30), max(0.0, y_ratio - 0.07), min(1.0, x_ratio + 0.30), min(1.0, y_ratio + 0.07))
                bg_info = analyze_frame_region(frame, roi)
            except Exception:
                pass

        est_bb = (
            int(round(max(0.0, x_ratio - 0.30) * W)),
            int(round(max(0.0, y_ratio - 0.04) * H)),
            int(round(min(1.0, x_ratio + 0.30) * W)),
            int(round(min(1.0, y_ratio + 0.04) * H)),
        )
        sz_warn = check_safe_zone(est_bb, W, H, safe_zone)

        items.append(
            {
                "id": ann_id,
                "sourceType": "annotation",
                "kind": role,
                "title": title,
                "subtitle": subtitle,
                "startSec": round(t_sec, 3),
                "endSec": round(end_sec, 3),
                "fadeInSec": fade_in,
                "fadeOutSec": fade_out,
                "xRatio": x_ratio,
                "yRatio": y_ratio,
                "bgAnalysis": bg_info,
                "safeZoneWarnings": sz_warn,
            }
        )

    tmp_frame_path.unlink(missing_ok=True)

    plan = {
        "schemaVersion": SCHEMA_VERSION,
        "brandId": args.brand,
        "formatId": (profile.get("_meta") or {}).get("formatId"),
        "sourceVideo": src_video,
        "videoSize": [W, H],
        "items": items,
        "skippedMarkers": skipped,
        "safeZoneWarningsCount": sum(len(it.get("safeZoneWarnings") or []) for it in items),
    }
    out_p = atomic_write_json(Path(args.out), plan)
    if args.as_json:
        print(json.dumps({"ok": True, "planPath": str(out_p.resolve()), "itemsCount": len(items), "safeZoneWarningsCount": plan["safeZoneWarningsCount"]}, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Piano GFX generato ({len(items)} elementi, {plan['safeZoneWarningsCount']} warning safe-zone): {out_p}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 3: preview-overlays
# ---------------------------------------------------------------------------

def cmd_preview_overlays(args: argparse.Namespace) -> int:
    user_root = _resolve_optional_user_root(args.user_root, args.brand)
    profile = load_effective_profile(args.brand, args.format_id, user_root=user_root)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_zone = (profile.get("_meta") or {}).get("safeZone")

    manifest_items: List[Dict[str, Any]] = []
    tmp_frame = out_dir / "_tmp_preview_frame.png"

    for item in plan.get("items") or []:
        iid = str(item["id"])
        st = float(item["startSec"])
        en = float(item["endSec"])
        fi = float(item.get("fadeInSec", 0.45))
        t_peak = st + min(fi + 0.25, max(0.05, (en - st) * 0.5))

        frame = _extract_single_frame(args.video, t_peak, tmp_frame)
        W, H = frame.size
        overlay, bbox, bg_used = _render_gfx_item_overlay(item, frame, profile)
        sz_warn = check_safe_zone(bbox, W, H, safe_zone)

        ov_path = out_dir / f"overlay_{iid}.png"
        overlay.save(ov_path, "PNG")

        comp = Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")
        prev_path = out_dir / f"preview_{iid}_fullres.png"
        comp.save(prev_path, "PNG")

        sz_path_str = ""
        if args.show_safe_zones:
            sz_img = draw_safe_zone_guides(comp, safe_zone)
            sz_path = out_dir / f"preview_{iid}_safezones.png"
            sz_img.save(sz_path, "PNG")
            sz_path_str = str(sz_path.resolve())

        manifest_items.append(
            {
                "id": iid,
                "kind": item.get("kind"),
                "peakTimeSec": round(t_peak, 3),
                "bgAnalysis": bg_used,
                "bboxPx": list(bbox),
                "safeZoneWarnings": sz_warn,
                "overlayPath": str(ov_path.resolve()),
                "previewFullResPath": str(prev_path.resolve()),
                "previewSafeZonesPath": sz_path_str,
            }
        )

    tmp_frame.unlink(missing_ok=True)
    manifest = {
        "ok": True,
        "brandId": args.brand,
        "formatId": (profile.get("_meta") or {}).get("formatId"),
        "items": manifest_items,
    }
    atomic_write_json(out_dir / "preview_manifest.json", manifest)
    if args.as_json:
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Generate {len(manifest_items)} anteprime Full-Res in {out_dir}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 4: render-cover
# ---------------------------------------------------------------------------

def _fit_cover_image(img: Image.Image, tw: int, th: int) -> Image.Image:
    """Center-crop and resize image to (tw, th) without aspect distortion."""
    sw, sh = img.size
    target_ar = tw / float(th)
    src_ar = sw / float(sh)
    if src_ar > target_ar:
        new_w = int(round(sh * target_ar))
        x0 = (sw - new_w) // 2
        img = img.crop((x0, 0, x0 + new_w, sh))
    elif src_ar < target_ar:
        new_h = int(round(sw / target_ar))
        y0 = (sh - new_h) // 2
        img = img.crop((0, y0, sw, y0 + new_h))
    return img.resize((tw, th), Image.Resampling.LANCZOS)


def cmd_render_cover(args: argparse.Namespace) -> int:
    user_root = _resolve_optional_user_root(args.user_root, args.brand)
    profile = load_effective_profile(args.brand, args.format_id, user_root=user_root)
    meta = profile.get("_meta") or {}
    vi = profile.get("visualIdentity") or {}
    pal = vi.get("palette") or {}
    typo = vi.get("typography") or {}
    cov_tpl = (profile.get("gfxTemplates") or {}).get("cover_overlay") or {}
    cover_sz = meta.get("coverSafeZone") or meta.get("safeZone")

    tw = int(profile["format"].get("width", 1080))
    th = int(profile["format"].get("height", 1920))

    base = _fit_cover_image(Image.open(args.image).convert("RGB"), tw, th)
    overlay = Image.new("RGBA", (tw, th), (0, 0, 0, 0))

    disp_spec = typo.get("display") or {}
    sec_spec = typo.get("secondary") or {}
    title_text = _format_text_for_role(args.title, disp_spec)
    kicker_text = _format_text_for_role(args.kicker or "", sec_spec) if cov_tpl.get("kickerEnabled", True) else ""

    max_words = int(cov_tpl.get("maxWordsTitle", 6))
    warnings: List[str] = []
    if len((args.title or "").split()) > max_words:
        warnings.append(f"Titolo copertina supera maxWordsTitle ({len(args.title.split())} > {max_words}).")

    # Position safely inside coverSafeZone (e.g., instagram_grid_3x4 center 1080x1440)
    sb = (cover_sz or {}).get("safeBox") or {"top": 0.125, "bottom": 0.125, "left": 0.05, "right": 0.05}
    safe_left = float(sb.get("left", 0.05))
    safe_right = float(sb.get("right", 0.05))
    safe_bottom = float(sb.get("bottom", 0.125))

    max_w = tw * (1.0 - safe_left - safe_right - 0.04)
    title_px = max(32, int(round(min(tw, th) * float(cov_tpl.get("titleSizeRatio", 0.072)))))
    kicker_px = max(18, int(round(min(tw, th) * float(cov_tpl.get("kickerSizeRatio", 0.025)))))
    t_font = load_role_font(profile, "display", title_px)
    k_font = load_role_font(profile, "secondary", kicker_px)
    t_track = float(disp_spec.get("defaultTrackingPx", 0.0))
    k_track = float(sec_spec.get("defaultTrackingPx", 5.0))

    t_font, title_px, lines = _fit_wrapped_font(
        profile, "display", title_text, title_px, max_w, tracking=t_track, max_lines=3
    )
    _, single_h, _ = measure_tracked_text(lines[0] if lines else "Ag", t_font, t_track)
    line_step = single_h + int(round(title_px * 0.24))
    block_h = line_step * max(0, len(lines) - 1) + single_h

    # Anchor bottom of title safely above safe_bottom margin
    title_bottom_y = th * (1.0 - safe_bottom - 0.045)
    first_line_y = title_bottom_y - block_h + single_h * 0.5

    roi_y0 = max(0.0, (first_line_y - single_h) / th)
    roi_y1 = min(1.0, (title_bottom_y + 20) / th)
    bg_info = analyze_frame_region(base, (safe_left, roi_y0, 1.0 - safe_right, roi_y1))
    bg_case = bg_info["bgCase"]

    if bg_case == "C" or (cov_tpl.get("style") == "editorial_bottom_scrim" and bg_case != "A"):
        apply_edge_scrim(
            overlay,
            edge="bottom",
            span_ratio=max(0.42, 1.0 - roi_y0 + 0.14),
            max_alpha_01=float(pal.get("scrimMaxAlpha", 0.38)),
            color_hex=str(pal.get("scrimColor", "#120E0B")),
        )

    if bg_case == "A":
        fill = hex_to_rgba(pal.get("inkOnLight", "#26201B"), float(pal.get("inkOnLightAlpha", 0.92)))
        k_fill = hex_to_rgba(pal.get("accentSecondary", "#3E4C59"), 0.92)
        shadow = None
    else:
        fill = hex_to_rgba(pal.get("inkOnDark", "#FAF6F0"), float(pal.get("inkOnDarkAlpha", 0.96)))
        k_fill = hex_to_rgba(pal.get("accentPrimary", "#C89B6E"), 0.98)
        shadow = (0, 2, 12, 95)

    bboxes: List[Tuple[int, int, int, int]] = []
    if kicker_text:
        ky = first_line_y - single_h * 0.65 - kicker_px * 0.9
        bboxes.append(draw_tracked_text(overlay, (tw / 2.0, ky), kicker_text, k_font, k_fill, tracking=k_track, align="center", shadow=shadow))

    cy = first_line_y
    for ln in lines:
        bboxes.append(draw_tracked_text(overlay, (tw / 2.0, cy), ln, t_font, fill, tracking=t_track, align="center", shadow=shadow))
        cy += line_step

    apply_watermark(overlay, base, profile)
    final_cover = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    final_cover.save(out_p, "PNG")

    union_bb = (
        min(b[0] for b in bboxes),
        min(b[1] for b in bboxes),
        max(b[2] for b in bboxes),
        max(b[3] for b in bboxes),
    ) if bboxes else (0, 0, 0, 0)
    sz_warnings = check_safe_zone(union_bb, tw, th, cover_sz)
    warnings.extend(sz_warnings)

    # Build side-by-side grid-check diagnostic image
    grid_check_out = Path(args.grid_check_out)
    grid_check_out.parent.mkdir(parents=True, exist_ok=True)

    gb = (cover_sz or {}).get("gridCropBox") or {"top": 0.125, "bottom": 0.125, "left": 0.0, "right": 0.0}
    cy0 = int(round(float(gb.get("top", 0.125)) * th))
    cy1 = int(round((1.0 - float(gb.get("bottom", 0.125))) * th))
    crop_3x4 = final_cover.crop((0, cy0, tw, cy1))

    right_full = draw_safe_zone_guides(final_cover, cover_sz)

    # Scale panels to uniform display height (960px) with clean external header
    panel_h = 960
    left_w = int(round(crop_3x4.width * (panel_h / max(1, crop_3x4.height))))
    right_w = int(round(right_full.width * (panel_h / max(1, right_full.height))))
    left_res = crop_3x4.resize((left_w, panel_h), Image.Resampling.LANCZOS)
    right_res = right_full.resize((right_w, panel_h), Image.Resampling.LANCZOS)

    # Optional 3rd panel if references/profile_grid.png exists
    third_res = None
    brand_dir = Path(meta["brandDir"]) if meta.get("brandDir") else None
    if brand_dir:
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            pg = brand_dir / "references" / f"profile_grid{ext}"
            if pg.is_file():
                pg_img = Image.open(pg).convert("RGB")
                # Insert new 3:4 cover into top-left 1/3 slot
                slot_w = max(60, pg_img.width // 3)
                slot_h = int(round(slot_w * (4.0 / 3.0)))
                pg_img.paste(crop_3x4.resize((slot_w, slot_h), Image.Resampling.LANCZOS), (0, 0))
                tw3 = max(1, int(round(pg_img.width * (panel_h / max(1, pg_img.height)))))
                third_res = pg_img.resize((tw3, panel_h), Image.Resampling.LANCZOS)
                break

    gap = 28
    hdr_h = 56
    total_w = gap + left_w + gap + right_w + gap + ((third_res.width + gap) if third_res else 0)
    canvas = Image.new("RGB", (total_w, hdr_h + panel_h + gap), (24, 22, 20))
    f_hdr = load_role_font(profile, "subtitle", 20)
    c_rgba = canvas.convert("RGBA")

    x_cur = gap
    c_rgba.paste(left_res, (x_cur, hdr_h))
    draw_tracked_text(c_rgba, (x_cur + left_w / 2, hdr_h / 2), "GRIGLIA PROFILO 3:4", f_hdr, (245, 240, 232, 240), tracking=1.5)
    x_cur += left_w + gap

    c_rgba.paste(right_res, (x_cur, hdr_h))
    draw_tracked_text(c_rgba, (x_cur + right_w / 2, hdr_h / 2), "COPERTINA 9:16 + SAFE ZONE", f_hdr, (245, 240, 232, 240), tracking=1.5)
    x_cur += right_w + gap

    if third_res is not None:
        c_rgba.paste(third_res, (x_cur, hdr_h))
        draw_tracked_text(c_rgba, (x_cur + third_res.width / 2, hdr_h / 2), "ANTEPRIMA IN GRIGLIA", f_hdr, (245, 240, 232, 240), tracking=1.5)

    c_rgba.convert("RGB").save(grid_check_out, "PNG")

    payload = {
        "ok": True,
        "out": str(out_p.resolve()),
        "gridCheckOut": str(grid_check_out.resolve()),
        "bgAnalysis": bg_info,
        "warnings": warnings,
    }
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Copertina salvata: {out_p} | Grid-check: {grid_check_out} (warning: {len(warnings)})")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 5: render-video
# ---------------------------------------------------------------------------

def cmd_render_video(args: argparse.Namespace) -> int:
    src = Path(args.video).resolve()
    out_p = Path(args.out).resolve()
    if src == out_p:
        raise ValueError("Rifiutata sovrascrittura del file video sorgente.")
    if not src.is_file():
        raise FileNotFoundError(f"Video sorgente non trovato: {src}")

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    items = plan.get("items") or []
    ov_dir = Path(args.overlays_dir)

    meta = probe_video(str(src))
    fps = meta.get("fps") or 30.0
    vid_dur = float(meta.get("duration") or 0.0)
    ff = get_ffmpeg()
    is_preview = bool(getattr(args, "preview", False) or args.quality == "preview")
    seg_start, seg_end, is_sliced = parse_preview_range(
        getattr(args, "start", None), getattr(args, "end", None), vid_dur
    )
    seg_dur = max(0.05, seg_end - seg_start) if is_sliced else vid_dur
    crf = 28 if is_preview else (12 if args.quality == "master" else 17)
    assert_safe_video_output_path(str(out_p), allow_cloud=bool(getattr(args, "allow_cloud", False)))
    out_p.parent.mkdir(parents=True, exist_ok=True)

    cmd: List[str] = [ff, "-y", "-hide_banner", "-v", "error"]
    if is_sliced:
        cmd += ["-ss", f"{seg_start:.3f}", "-t", f"{seg_dur:.3f}"]
    cmd += ["-i", str(src)]

    active_items: List[Tuple[int, Dict[str, Any], float, float, float, float]] = []
    for it in items:
        ov_file = ov_dir / f"overlay_{it['id']}.png"
        if not ov_file.is_file():
            raise FileNotFoundError(f"Overlay mancante: {ov_file} (esegui prima preview-overlays).")
        st = max(0.0, float(it["startSec"]))
        en = max(st + 0.1, float(it["endSec"]))
        if is_sliced:
            if en <= seg_start or st >= seg_end:
                continue
            rel_st = st - seg_start
            vis_st = max(0.0, rel_st)
            rel_en = min(seg_dur, en - seg_start)
            vis_dur = max(0.05, rel_en - vis_st)
        else:
            rel_st = st
            vis_st = st
            rel_en = en
            vis_dur = en - st
        input_idx = len(active_items) + 1
        cmd += ["-loop", "1", "-framerate", f"{fps:.6f}", "-t", f"{vis_dur + 0.25:.3f}", "-i", str(ov_file)]
        active_items.append((input_idx, it, rel_st, vis_st, rel_en, vis_dur))

    audio_args = ["-c:a", "aac", "-b:a", "128k"] if is_sliced else ["-c:a", "copy"]
    scale_vf = preview_scale_filter(int(getattr(args, "preview_size", 480))) if is_preview else ""

    if not active_items:
        if is_preview or is_sliced:
            if scale_vf:
                cmd += ["-vf", scale_vf]
            if is_preview:
                cmd += preview_encode_args()
            else:
                cmd += [
                    "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
                    "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart",
                ]
            cmd += ["-map", "0:v:0", "-map", "0:a?", *audio_args, str(out_p)]
        else:
            # No overlays: clean copy
            cmd += ["-c", "copy", str(out_p)]
    else:
        fc_parts: List[str] = []
        prev_v = "[0:v]"
        for step_i, (in_idx, it, rel_st, vis_st, rel_en, vis_dur) in enumerate(active_items):
            fi_raw = float(it.get("fadeInSec", 0.45))
            fo_raw = float(it.get("fadeOutSec", 0.45))
            fi = min(fi_raw, vis_dur * 0.45) if (not is_sliced or rel_st >= 0.0) else 0.0
            en_orig = max(float(it["startSec"]) + 0.1, float(it["endSec"]))
            fo = min(fo_raw, vis_dur * 0.45) if (not is_sliced or en_orig <= seg_end + 0.01) else 0.0
            fo_st = max(0.0, vis_dur - fo)

            ov_lbl = f"[ov{step_i}]"
            out_lbl = f"[v{step_i}]" if step_i < len(active_items) - 1 else "[outv]"
            chain = [f"[{in_idx}:v]format=rgba"]
            if fi > 0.001:
                chain.append(f"fade=t=in:st=0:d={fi:.3f}:alpha=1")
            if fo > 0.001:
                chain.append(f"fade=t=out:st={fo_st:.3f}:d={fo:.3f}:alpha=1")
            chain.append(f"setpts=PTS-STARTPTS+{vis_st:.3f}/TB{ov_lbl}")
            fc_parts.append(",".join(chain))
            fc_parts.append(
                f"{prev_v}{ov_lbl}overlay=0:0:enable='between(t,{vis_st:.3f},{rel_en:.3f})':eof_action=pass{out_lbl}"
            )
            prev_v = out_lbl

        final_map = "[outv]"
        if scale_vf:
            fc_parts.append(f"[outv]{scale_vf}[outv_prev]")
            final_map = "[outv_prev]"

        enc_args = (
            preview_encode_args()
            if is_preview
            else [
                "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
                "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
            ]
        )
        cmd += [
            "-filter_complex", ";".join(fc_parts),
            "-map", final_map,
            "-map", "0:a?",
            *enc_args,
            *audio_args,
            str(out_p),
        ]

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_p.is_file():
        raise RuntimeError(f"Errore FFmpeg render-video:\n{proc.stderr[-800:]}")

    verify_files: List[str] = []
    if args.verify_dir:
        vdir = Path(args.verify_dir)
        vdir.mkdir(parents=True, exist_ok=True)
        for _idx, it, _rel_st, _vis_st, _rel_en, _vis_dur in active_items:
            st = float(it["startSec"])
            en = float(it["endSec"])
            fi = float(it.get("fadeInSec", 0.45))
            t_peak = st + min(fi + 0.25, max(0.05, (en - st) * 0.5))
            if is_sliced:
                t_peak = max(0.0, min(seg_dur - 0.05, t_peak - seg_start))
            vp = vdir / f"verify_{it['id']}.png"
            _extract_single_frame(str(out_p), t_peak, vp)
            verify_files.append(str(vp.resolve()))

    size_mb = round(out_p.stat().st_size / (1024 * 1024), 2)
    payload = {
        "ok": True,
        "out": str(out_p),
        "quality": "preview" if is_preview else args.quality,
        "preview": is_preview,
        "sliced": is_sliced,
        "rangeSec": [round(seg_start, 3), round(seg_end, 3)],
        "crf": crf,
        "sizeMb": size_mb,
        "overlaysApplied": len(active_items),
        "verifyFrames": verify_files,
    }
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Video renderizzato ({args.quality}, crf={crf}): {out_p} ({size_mb} MB)")
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Motore Grafico Deterministico Brand-Aware (Pillow + FFmpeg).")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("render-style-tile", help="Genera Style Tile 1920x1280 completa del Brand.")
    add_brand_args(p1)
    p1.add_argument("--out", required=True, help="Percorso PNG di output.")
    p1.add_argument("--json", action="store_true", dest="as_json")
    p1.set_defaults(func=cmd_render_style_tile)

    p2 = sub.add_parser("plan-from-edl", help="Crea gfx_plan.json da un EDL di Video Studio.")
    add_brand_args(p2)
    p2.add_argument("--edl", required=True, help="Percorso file *_edl.json.")
    p2.add_argument("--video", default="", help="Opzionale: video target su cui campionare gli sfondi.")
    p2.add_argument("--out", required=True, help="Percorso gfx_plan.json di output.")
    p2.add_argument("--json", action="store_true", dest="as_json")
    p2.set_defaults(func=cmd_plan_from_edl)

    p3 = sub.add_parser("preview-overlays", help="Renderizza overlay RGBA e anteprime Full-Res sul video reale.")
    add_brand_args(p3)
    p3.add_argument("--video", required=True)
    p3.add_argument("--plan", required=True)
    p3.add_argument("--out-dir", required=True)
    p3.add_argument("--show-safe-zones", action="store_true")
    p3.add_argument("--json", action="store_true", dest="as_json")
    p3.set_defaults(func=cmd_preview_overlays)

    p4 = sub.add_parser("render-cover", help="Compone copertina brandizzata + griglia diagnostica 3:4.")
    add_brand_args(p4)
    p4.add_argument("--image", required=True, help="Immagine copertina HQ sorgente.")
    p4.add_argument("--title", required=True, help="Titolo copertina.")
    p4.add_argument("--kicker", default="", help="Occhiello opzionale sopra il titolo.")
    p4.add_argument("--out", required=True, help="Percorso PNG copertina finale.")
    p4.add_argument("--grid-check-out", required=True, help="Percorso PNG diagnostica affiancata 3:4 + 9:16.")
    p4.add_argument("--show-safe-zones", action="store_true")
    p4.add_argument("--json", action="store_true", dest="as_json")
    p4.set_defaults(func=cmd_render_cover)

    p5 = sub.add_parser("render-video", help="Applica gli overlay RGBA in un singolo passaggio FFmpeg (-c:a copy).")
    p5.add_argument("--video", required=True)
    p5.add_argument("--plan", required=True)
    p5.add_argument("--overlays-dir", required=True)
    p5.add_argument("--out", required=True)
    p5.add_argument("--quality", choices=["standard", "master", "preview"], default="standard")
    p5.add_argument("--verify-dir", default="", help="Opzionale: cartella dove salvare frame Full-Res puliti di verifica.")
    p5.add_argument("--allow-cloud", action="store_true", help="Consenti esplicitamente output in cartella sincronizzata cloud.")
    add_preview_args(p5)
    p5.add_argument("--json", action="store_true", dest="as_json")
    p5.set_defaults(func=cmd_render_video)

    return p


def main() -> int:
    ensure_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        if getattr(args, "as_json", False):
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2, ensure_ascii=False))
        else:
            print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
