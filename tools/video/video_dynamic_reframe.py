"""Virtual Cameraman / Dynamic Reframe for static-tripod vertical videos.

Tracks moving subjects via temporal median background subtraction with optional
mirror-reflection filtering, computes an anticipation rolling envelope + zero-phase
Gaussian smoothed pan/zoom camera path, and renders sub-pixel 60fps output.

Subcommands:
    track   Analyze video, save camera_path.npz, and export 6-up diagnostic grid.
    render  Render smoothly panned & zoomed video piped to ffmpeg + optional 4-up verify.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, minimum_filter1d

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video import reel_kit as rk  # noqa: E402
from tools.video._common import (  # noqa: E402
    add_brand_args,
    add_preview_args,
    assert_safe_video_output_path,
    ensure_utf8_stdout,
    get_ffmpeg,
    load_effective_profile,
    parse_preview_range,
    preview_dims,
    preview_encode_args,
    resolve_user_root,
)


def _apply_brand_tracking_defaults(args: argparse.Namespace) -> None:
    dt = {}
    if getattr(args, "brand", None) or getattr(args, "format_id", None):
        user_root = resolve_user_root(args.user_root) if getattr(args, "brand", None) or getattr(args, "user_root", None) else None
        profile = load_effective_profile(
            brand_id=getattr(args, "brand", None),
            format_id=getattr(args, "format_id", None),
            user_root=user_root,
        )
        dt = ((profile.get("videoDefaults") or {}).get("dynamicTracking")) or {}
    if args.max_zoom is None:
        args.max_zoom = float(dt.get("maxZoom", 1.45))
    if args.margin is None:
        args.margin = float(dt.get("margin", 1.24))
    if args.env_sec is None:
        args.env_sec = float(dt.get("envSec", 0.6))
    if args.smooth_sec is None:
        args.smooth_sec = float(dt.get("smoothSec", 0.95))


def cmd_track(args: argparse.Namespace) -> int:
    _apply_brand_tracking_defaults(args)
    cap = cv2.VideoCapture(args.input)
    if not cap.isOpened():
        print(f"Errore: impossibile aprire {args.input}", file=sys.stderr)
        return 1

    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    roi_y0 = max(0, args.roi_y0)
    roi_y1 = min(H, args.roi_y1 if args.roi_y1 > 0 else H)
    roi_h = roi_y1 - roi_y0

    # Half-resolution ROI for fast background median & morphology
    hw, hh = W // 2, roi_h // 2
    bg_indices = np.linspace(0, max(0, total_frames - 1), min(45, max(5, total_frames)), dtype=int)
    bg_samples = []
    for idx in bg_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
        ok, frame = cap.read()
        if ok:
            bg_samples.append(cv2.resize(frame[roi_y0:roi_y1, 0:W], (hw, hh), interpolation=cv2.INTER_AREA))
    bg_med = np.median(np.stack(bg_samples, axis=0), axis=0).astype(np.uint8)

    step = max(1, int(round(fps / 30.0)))  # ~30 fps sampling
    sample_fps = fps / step
    sample_indices = list(range(0, total_frames, step))
    n_samples = len(sample_indices)
    x_mins = np.zeros(n_samples, dtype=np.float32)
    x_maxs = np.zeros(n_samples, dtype=np.float32)
    y_mins = np.zeros(n_samples, dtype=np.float32)
    y_maxs = np.zeros(n_samples, dtype=np.float32)

    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    k_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    min_area_half = args.min_area / 4.0
    mirror_y_half = args.mirror_bottom_y / 2.0

    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    last_box = (W * 0.08, W * 0.92, roi_h * 0.15, roi_h * 0.90)
    s_i = 0
    for f_i in range(total_frames):
        ok, frame = cap.read()
        if not ok:
            break
        if f_i % step != 0 or s_i >= n_samples:
            continue
        roi = cv2.resize(frame[roi_y0:roi_y1, 0:W], (hw, hh), interpolation=cv2.INTER_AREA)
        diff = np.max(cv2.absdiff(roi, bg_med), axis=2)
        mask = (diff > args.diff_thresh).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k_close)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k_open)

        num_lbl, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        valid = []
        for lbl in range(1, num_lbl):
            x, y, w, h, area = stats[lbl]
            if area >= min_area_half and (mirror_y_half <= 0 or (y + h) > mirror_y_half):
                valid.append((x * 2.0, (x + w) * 2.0, y * 2.0, (y + h) * 2.0))

        if valid:
            last_box = (
                min(b[0] for b in valid),
                max(b[1] for b in valid),
                min(b[2] for b in valid),
                max(b[3] for b in valid),
            )
        x_mins[s_i], x_maxs[s_i], y_mins[s_i], y_maxs[s_i] = last_box
        s_i += 1
    cap.release()

    x_mins, x_maxs = x_mins[:s_i], x_maxs[:s_i]
    y_mins, y_maxs = y_mins[:s_i], y_maxs[:s_i]
    sample_idx = np.array(sample_indices[:s_i], dtype=np.float32)

    env_win = max(1, int(round(args.env_sec * sample_fps)))
    x_min_env = minimum_filter1d(x_mins, size=env_win, mode="nearest")
    x_max_env = maximum_filter1d(x_maxs, size=env_win, mode="nearest")
    y_min_env = minimum_filter1d(y_mins, size=env_win, mode="nearest")
    y_max_env = maximum_filter1d(y_maxs, size=env_win, mode="nearest")

    min_w = float(W) / max(1.0, args.max_zoom)
    sz_name, sz_prof = rk.resolve_default_safe_zone(W, H, getattr(args, "safe_zone", "auto"))
    subj_box = (sz_prof.get("subjectSafeBox") or sz_prof.get("safeBox")) if sz_prof else None
    if subj_box:
        s_left = float(subj_box.get("left", 0.0))
        s_right = float(subj_box.get("right", 0.0))
        s_top = float(subj_box.get("top", 0.0))
        s_bottom = float(subj_box.get("bottom", 0.0))
        safe_cx_norm = 0.5 * (s_left + (1.0 - s_right))
        safe_cy_norm = 0.5 * (s_top + (1.0 - s_bottom))
        safe_w_frac = max(0.45, 1.0 - s_left - s_right)
        safe_h_frac = max(0.45, 1.0 - s_top - s_bottom)
        subj_w = np.maximum(1.0, x_max_env - x_min_env)
        subj_h = np.maximum(1.0, y_max_env - y_min_env)
        w_from_x = (subj_w * args.margin) / safe_w_frac
        w_from_y = ((subj_h * args.margin) / safe_h_frac) * (float(W) / float(H))
        w_target = np.clip(np.maximum(w_from_x, w_from_y * 0.85), min_w, float(W))
        h_target = w_target * (float(H) / float(W))
        subj_cx = (x_min_env + x_max_env) * 0.5
        subj_cy = roi_y0 + (y_min_env + y_max_env) * 0.5
        cx_target = subj_cx + (0.5 - safe_cx_norm) * w_target
        cy_target = (subj_cy + (0.5 - safe_cy_norm) * h_target) * 0.75 + (H * 0.5) * 0.25
    else:
        w_target = np.clip((x_max_env - x_min_env) * args.margin, min_w, float(W))
        cx_target = (x_min_env + x_max_env) * 0.5
        cy_target = (roi_y0 + (y_min_env + y_max_env) * 0.5) * 0.7 + (H * 0.5) * 0.3

    sigma = max(1.0, args.smooth_sec * sample_fps)
    w_sm = gaussian_filter1d(w_target, sigma=sigma, mode="nearest")
    cx_sm = gaussian_filter1d(cx_target, sigma=sigma, mode="nearest")
    cy_sm = gaussian_filter1d(cy_target, sigma=sigma, mode="nearest")

    all_f = np.arange(total_frames, dtype=np.float32)
    w_all = np.clip(np.interp(all_f, sample_idx, w_sm), min_w, float(W))
    h_all = w_all * (float(H) / float(W))
    cx_all = np.clip(np.interp(all_f, sample_idx, cx_sm), w_all * 0.5, W - w_all * 0.5)
    cy_all = np.clip(np.interp(all_f, sample_idx, cy_sm), h_all * 0.5, H - h_all * 0.5)

    out_npz = Path(args.out_path)
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out_npz, w=w_all, h=h_all, cx=cx_all, cy=cy_all, W=W, H=H, fps=fps, safe_zone=sz_name)

    zoom_all = float(W) / w_all
    print(f"[OK] Tracked {total_frames} frames -> {out_npz} (safe_zone={sz_name})")
    print(f"     Zoom range: min={zoom_all.min():.2f}x, max={zoom_all.max():.2f}x, mean={zoom_all.mean():.2f}x")

    if args.debug_out:
        cap = cv2.VideoCapture(args.input)
        dur = total_frames / fps
        diag_times = np.linspace(max(1.0, dur * 0.06), max(2.0, dur * 0.88), 6)
        thumbs = []
        for t in diag_times:
            fi = min(int(round(t * fps)), total_frames - 1)
            cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
            ok, frame = cap.read()
            if not ok:
                continue
            vis = frame.copy()
            si = min(fi // step, s_i - 1)
            cv2.rectangle(vis, (int(x_mins[si]), int(roi_y0 + y_mins[si])), (int(x_maxs[si]), int(roi_y0 + y_maxs[si])), (0, 255, 0), 6)
            rx0, ry0 = int(round(cx_all[fi] - w_all[fi] / 2)), int(round(cy_all[fi] - h_all[fi] / 2))
            rx1, ry1 = int(round(cx_all[fi] + w_all[fi] / 2)), int(round(cy_all[fi] + h_all[fi] / 2))
            cv2.rectangle(vis, (rx0, ry0), (rx1, ry1), (0, 0, 255), 8)
            if sz_name != "none":
                # Preview subject safe box mapped into the crop window
                sx0, sy0, sx1, sy1 = rk.get_safe_box_px(W, H, sz_name, for_subject=True)
                win_w = max(1.0, float(rx1 - rx0))
                win_h = max(1.0, float(ry1 - ry0))
                mapped_x0 = int(round(rx0 + (sx0 / W) * win_w))
                mapped_y0 = int(round(ry0 + (sy0 / H) * win_h))
                mapped_x1 = int(round(rx0 + (sx1 / W) * win_w))
                mapped_y1 = int(round(ry0 + (sy1 / H) * win_h))
                cv2.rectangle(vis, (mapped_x0, mapped_y0), (mapped_x1, mapped_y1), (34, 197, 94), 4)
            cv2.putText(vis, f"t={t:.0f}s z={zoom_all[fi]:.2f}x", (30, 80), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 255), 5)
            thumbs.append(cv2.resize(vis, (270, int(round(270 * H / W))), interpolation=cv2.INTER_AREA))
        cap.release()
        if len(thumbs) == 6:
            grid = np.vstack([np.hstack(thumbs[:3]), np.hstack(thumbs[3:6])])
            Path(args.debug_out).parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(args.debug_out, grid, [cv2.IMWRITE_JPEG_QUALITY, 90])
            print(f"[OK] Diagnostica 6-up: {args.debug_out}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    data = np.load(args.camera_path, allow_pickle=True)
    w_all, h_all, cx_all, cy_all = data["w"], data["h"], data["cx"], data["cy"]
    sz_name = str(data["safe_zone"].item()) if "safe_zone" in data.files else "auto"

    cap = cv2.VideoCapture(args.input)
    if not cap.isOpened():
        print(f"Errore: impossibile aprire {args.input}", file=sys.stderr)
        return 1
    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    dur = total_frames / fps if fps > 0 else 0.0

    is_preview = bool(getattr(args, "preview", False))
    seg_start, seg_end, is_sliced = parse_preview_range(
        getattr(args, "start", None), getattr(args, "end", None), dur
    )
    start_f = int(round(seg_start * fps)) if is_sliced else 0
    end_f = min(total_frames, int(round(seg_end * fps))) if is_sliced else total_frames
    out_W, out_H = preview_dims(W, H, int(getattr(args, "preview_size", 480))) if is_preview else (W, H)
    interp = cv2.INTER_LINEAR if is_preview else cv2.INTER_CUBIC

    out_p = Path(args.out)
    assert_safe_video_output_path(str(out_p), allow_cloud=bool(getattr(args, "allow_cloud", False)))
    out_p.parent.mkdir(parents=True, exist_ok=True)
    ff = get_ffmpeg()
    audio_in_args = (
        ["-ss", f"{seg_start:.3f}", "-t", f"{max(0.05, seg_end - seg_start):.3f}", "-i", args.input]
        if is_sliced
        else ["-i", args.input]
    )
    enc_args = (
        preview_encode_args()
        if is_preview
        else [
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-crf", str(args.crf), "-preset", "medium", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
        ]
    )
    audio_args = ["-c:a", "aac", "-b:a", "128k"] if is_sliced else ["-c:a", "copy"]
    cmd = [
        ff, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{out_W}x{out_H}", "-pix_fmt", "bgr24", "-r", f"{fps:.6f}",
        "-i", "-",
        *audio_in_args,
        "-map", "0:v:0", "-map", "1:a:0?",
        *enc_args,
        *audio_args,
        "-shortest",
        str(out_p),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    if start_f > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

    n_written = 0
    for fi in range(start_f, end_f):
        ok, frame = cap.read()
        if not ok:
            break
        idx = min(fi, len(w_all) - 1)
        w, h = float(w_all[idx]), float(h_all[idx])
        x0, y0 = float(cx_all[idx]) - w * 0.5, float(cy_all[idx]) - h * 0.5
        sx, sy = out_W / w, out_H / h
        M = np.array([[sx, 0.0, -x0 * sx], [0.0, sy, -y0 * sy]], dtype=np.float32)
        out_frame = cv2.warpAffine(frame, M, (out_W, out_H), flags=interp, borderMode=cv2.BORDER_REPLICATE)
        proc.stdin.write(out_frame.tobytes())
        n_written += 1

    cap.release()
    proc.stdin.close()
    err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    ret = proc.wait()
    if ret != 0:
        print(f"Errore ffmpeg dynamic render:\n{err[-600:]}", file=sys.stderr)
        return ret

    size_mb = round(os.path.getsize(out_p) / (1024 * 1024), 2)
    print(f"[OK] Rendered {n_written} frames ({out_W}x{out_H}) -> {out_p} ({size_mb} MB)")

    if args.verify_out:
        eff_dur = max(0.1, n_written / fps)
        v_times = [eff_dur * 0.07, eff_dur * 0.38, eff_dur * 0.70, eff_dur * 0.88]
        v_dir = Path(args.verify_out).parent
        v_dir.mkdir(parents=True, exist_ok=True)
        thumbs = []
        for i, t in enumerate(v_times):
            tp = v_dir / f"_vdyn_{i}.jpg"
            subprocess.run(
                [ff, "-y", "-ss", f"{t:.2f}", "-i", str(out_p), "-vf", "scale=270:-2", "-frames:v", "1", str(tp)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            im_v = Image.open(tp).convert("RGB")
            if sz_name and sz_name != "none":
                im_v = rk.draw_safe_zone_overlay(im_v, profile_name=sz_name, for_subject=True, show_labels=False)
            thumbs.append(im_v)
            tp.unlink(missing_ok=True)
        strip = Image.new("RGB", (270 * len(thumbs), thumbs[0].height))
        for i, im in enumerate(thumbs):
            strip.paste(im, (i * 270, 0))
        strip.save(args.verify_out, quality=92)
        print(f"[OK] Verifica 4-up: {args.verify_out}")
    return 0


def main() -> int:
    ensure_utf8_stdout()
    p = argparse.ArgumentParser(description="Virtual Cameraman (pan & zoom dinamico fluido) su camera fissa.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("track", help="Analizza i movimenti, salva traiettoria .npz e griglia diagnostica 6-up.")
    p1.add_argument("--input", required=True)
    p1.add_argument("--roi-y0", type=int, default=0, help="Top Y della fascia video reale (es. 420 per 9:16 esteso).")
    p1.add_argument("--roi-y1", type=int, default=0, help="Bottom Y della fascia video reale (0 = fondo frame).")
    p1.add_argument("--mirror-bottom-y", type=int, default=0, help="Bordo inferiore specchio in coord ROI (0 = disattivo).")
    p1.add_argument("--max-zoom", type=float, default=None, help="Zoom massimo consentito (default: 1.45 o Brand).")
    p1.add_argument("--margin", type=float, default=None, help="Moltiplicatore respiro laterale (default: 1.24 o Brand).")
    p1.add_argument("--env-sec", type=float, default=None, help="Finestra anticipo rolling in secondi (default: 0.6 o Brand).")
    p1.add_argument("--smooth-sec", type=float, default=None, help="Sigma smoothing gaussiano in secondi (default: 0.95 o Brand).")
    p1.add_argument("--safe-zone", default="auto", help="Profilo safe zone soggetto: auto (default), none, o chiave in safe_zones.json.")
    p1.add_argument("--diff-thresh", type=int, default=26, help="Soglia differenza RGB vs sfondo (default: 26).")
    p1.add_argument("--min-area", type=int, default=6000, help="Area minima componente valida in px full-res.")
    p1.add_argument("--out-path", required=True, help="File output .npz traiettoria camera.")
    p1.add_argument("--debug-out", default="", help="Opzionale: percorso griglia diagnostica 6-up (.jpg).")
    add_brand_args(p1)
    p1.set_defaults(func=cmd_track)

    p2 = sub.add_parser("render", help="Renderizza il video finale applicando la traiettoria .npz.")
    p2.add_argument("--input", required=True)
    p2.add_argument("--camera-path", required=True)
    p2.add_argument("--crf", type=int, default=14, help="Qualita H.264 CRF (default: 14, alto bitrate).")
    p2.add_argument("--out", required=True)
    p2.add_argument("--verify-out", default="")
    p2.add_argument("--allow-cloud", action="store_true", help="Consenti esplicitamente output in cartella sincronizzata cloud.")
    add_preview_args(p2)
    p2.set_defaults(func=cmd_render)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
