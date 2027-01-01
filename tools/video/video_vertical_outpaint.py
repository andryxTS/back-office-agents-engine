"""Vertical Reframe (9:16 / 4:5) with AI Outpainting + Reflected Blur + Fade In/Out.

Subcommands:
    detect-red-lines  Measure two vertical red delimiter lines on a user screenshot.
    prep-template     Extract mid-video cropped frame and build vertical outpaint canvas.
    compose-preview   Stitch real mid-frame into AI outpaint with feathered seams (Phase 1).
    build-overlay     Geometrically remap an approved AI outpaint to a tighter/adjusted crop
                      without regenerating AI, producing RGBA overlay_bands.png.
    render            Render final vertical video with vflip+gblur bands, fade-in/out, and
                      optional 4-up verification strip (standard crf 17 or master crf 12).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._common import (  # noqa: E402
    add_brand_args,
    add_preview_args,
    assert_safe_video_output_path,
    ensure_utf8_stdout,
    get_ffmpeg,
    load_effective_profile,
    parse_aspect,
    parse_preview_range,
    preview_dims,
    preview_encode_args,
    probe_video,
    resolve_user_root,
)


def _apply_brand_defaults(args: argparse.Namespace) -> None:
    """Resolve Brand/Format defaults where explicit CLI flags were omitted (None)."""
    profile = None
    if getattr(args, "brand", None) or getattr(args, "format_id", None):
        user_root = resolve_user_root(args.user_root) if getattr(args, "brand", None) or getattr(args, "user_root", None) else None
        profile = load_effective_profile(
            brand_id=getattr(args, "brand", None),
            format_id=getattr(args, "format_id", None),
            user_root=user_root,
        )
    fmt = (profile or {}).get("format") or {}
    ro = ((profile or {}).get("videoDefaults") or {}).get("reframeOutpaint") or {}

    if hasattr(args, "aspect") and args.aspect is None:
        args.aspect = str(fmt.get("aspect") or "9:16")
    if hasattr(args, "blur_sigma") and args.blur_sigma is None:
        args.blur_sigma = float(ro.get("blurSigma", 32.0))
    if hasattr(args, "fade_in_dur") and args.fade_in_dur is None:
        args.fade_in_dur = float(ro.get("fadeInDurSec", 1.2))
    if hasattr(args, "fade_out_dur") and args.fade_out_dur is None:
        args.fade_out_dur = float(ro.get("fadeOutDurSec", 1.2))
    if hasattr(args, "quality") and args.quality is None:
        q = str(fmt.get("qualityDefault") or "standard")
        args.quality = q if q in ("standard", "master") else "standard"


def _even(n: int) -> int:
    return n - (n % 2)


def cmd_detect_red_lines(args: argparse.Namespace) -> int:
    img = Image.open(args.screenshot).convert("RGB")
    arr = np.array(img)
    h, w, _ = arr.shape
    red = (arr[:, :, 0] > 180) & (arr[:, :, 1] < 60) & (arr[:, :, 2] < 60)
    cols = np.where(red.sum(axis=0) > h * 0.45)[0]
    if len(cols) < 2:
        print("Errore: non sono state trovate due linee verticali rosse nello screenshot.", file=sys.stderr)
        return 1

    # Cluster contiguous columns into vertical lines
    splits = np.where(np.diff(cols) > 5)[0] + 1
    groups = np.split(cols, splits)
    if len(groups) < 2:
        print("Errore: trovata una sola linea verticale rossa.", file=sys.stderr)
        return 1

    left_c = float(groups[0].mean())
    right_c = float(groups[-1].mean())
    crop_x = _even(int(round(left_c / w * args.video_width)))
    crop_x2 = _even(int(round(right_c / w * args.video_width)))
    crop_w = _even(crop_x2 - crop_x)

    out = {
        "screenshot_size": [w, h],
        "red_centers_px": [round(left_c, 1), round(right_c, 1)],
        "video_width": args.video_width,
        "crop_x": crop_x,
        "crop_w": crop_w,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_prep_template(args: argparse.Namespace) -> int:
    _apply_brand_defaults(args)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = probe_video(args.input)
    vid_h = int(meta["height"]) or 1080
    tw, th = parse_aspect(args.aspect)

    raw_crop = out_dir / "frame_mid_cropped.png"
    ff = get_ffmpeg()
    subprocess.run(
        [
            ff, "-y", "-ss", str(args.time), "-i", args.input,
            "-vf", f"crop={args.crop_w}:{vid_h}:{args.crop_x}:0",
            "-frames:v", "1", str(raw_crop),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    h_mid = _even(int(round(tw * vid_h / args.crop_w)))
    if h_mid >= th:
        raise ValueError(f"Altezza centrale ({h_mid}) >= altezza target ({th}): nulla da estendere.")
    center_y_norm = float(getattr(args, "center_y_norm", 0.50))
    y0 = _even(max(0, min(th - h_mid, int(round(center_y_norm * th - h_mid * 0.5)))))
    y1 = y0 + h_mid

    mid_scaled = Image.open(raw_crop).convert("RGB").resize((tw, h_mid), Image.Resampling.LANCZOS)
    mid_scaled_path = out_dir / f"frame_mid_{tw}x{h_mid}.png"
    mid_scaled.save(mid_scaled_path)

    canvas = Image.new("RGB", (tw, th), (255, 255, 255))
    canvas.paste(mid_scaled, (0, y0))
    canvas_path = out_dir / f"canvas_{tw}x{th}_template.png"
    canvas.save(canvas_path)

    geom = {
        "input": args.input,
        "time_sec": args.time,
        "crop_x": args.crop_x,
        "crop_w": args.crop_w,
        "video_h": vid_h,
        "target_w": tw,
        "target_h": th,
        "h_mid": h_mid,
        "y0": y0,
        "y1": y1,
        "top_band_h": y0,
        "bottom_band_h": th - y1,
        "center_y_norm": round(center_y_norm, 3),
        "safe_zone_9x16_y_range": [int(round(0.075 * th)), int(round(0.65 * th))],
        "subject_safe_y_range": [int(round(0.075 * th)), int(round(0.72 * th))],
        "mid_scaled_path": str(mid_scaled_path),
        "canvas_template_path": str(canvas_path),
    }
    (out_dir / "geometry.json").write_text(json.dumps(geom, indent=2), encoding="utf-8")
    print(json.dumps(geom, ensure_ascii=False, indent=2))
    return 0


def cmd_compose_preview(args: argparse.Namespace) -> int:
    tw, th = parse_aspect(args.aspect)
    gen = Image.open(args.outpaint).convert("RGB")
    if gen.size != (tw, th):
        gen = gen.resize((tw, th), Image.Resampling.LANCZOS)

    mid = Image.open(args.mid_frame).convert("RGB")
    h_mid = args.y1 - args.y0
    if mid.size != (tw, h_mid):
        mid = mid.resize((tw, h_mid), Image.Resampling.LANCZOS)

    comp = np.array(gen, dtype=np.float32)
    mid_arr = np.array(mid, dtype=np.float32)
    f = max(0, int(args.feather))
    y0, y1 = args.y0, args.y1

    comp[y0 + f : y1 - f] = mid_arr[f : h_mid - f]
    for i in range(f):
        a = (i + 1) / (f + 1)
        comp[y0 + i] = mid_arr[i] * a + comp[y0 + i] * (1.0 - a)
        a_b = (f - i) / (f + 1)
        comp[y1 - f + i] = mid_arr[h_mid - f + i] * a_b + comp[y1 - f + i] * (1.0 - a_b)

    out_p = Path(args.out)
    assert_safe_video_output_path(str(out_p), allow_cloud=bool(getattr(args, "allow_cloud", False)))
    out_p.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8)).save(out_p)
    print(f"[OK] Anteprima composta: {out_p}")
    return 0


def cmd_build_overlay(args: argparse.Namespace) -> int:
    _apply_brand_defaults(args)
    tw, th = parse_aspect(args.aspect)
    gen = Image.open(args.outpaint).convert("RGB").resize((tw, th), Image.Resampling.LANCZOS)

    center_y_norm = float(getattr(args, "center_y_norm", 0.50))
    h_mid = _even(int(round(tw * args.video_h / args.new_crop_w)))
    y0 = _even(max(0, min(th - h_mid, int(round(center_y_norm * th - h_mid * 0.5)))))
    y1 = y0 + h_mid

    # Exact geometric remap from (old_crop_x, old_crop_w) to (new_crop_x, new_crop_w)
    scale_old = tw / float(args.old_crop_w)
    left_px = (args.new_crop_x - args.old_crop_x) * scale_old
    crop_w = args.new_crop_w * scale_old
    crop_h = crop_w * (th / float(tw))
    top_px = (y0 + h_mid * 0.5) - (crop_h / 2.0)

    remapped = gen.transform(
        (tw, th),
        Image.Transform.EXTENT,
        (left_px, top_px, left_px + crop_w, top_px + crop_h),
        resample=Image.Resampling.BICUBIC,
    )

    f = max(0, int(args.feather))

    alpha = np.zeros((th, tw), dtype=np.uint8)
    alpha[0:y0, :] = 255
    for i in range(f):
        alpha[y0 + i, :] = int(round(255 * (f - i) / (f + 1)))
        alpha[y1 - f + i, :] = int(round(255 * (i + 1) / (f + 1)))
    alpha[y1:th, :] = 255

    rgba = np.dstack([np.array(remapped, dtype=np.uint8), alpha])
    out_ov = Path(args.out)
    out_ov.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba, mode="RGBA").save(out_ov)

    res = {"overlay": str(out_ov), "h_mid": h_mid, "y0": y0, "y1": y1}
    if args.video and args.out_preview:
        ff = get_ffmpeg()
        tmp_mid = out_ov.parent / "_tmp_mid_zoom.png"
        subprocess.run(
            [
                ff, "-y", "-ss", str(args.time), "-i", args.video,
                "-vf", f"crop={args.new_crop_w}:{args.video_h}:{args.new_crop_x}:0,scale={tw}:{h_mid}:flags=lanczos",
                "-frames:v", "1", str(tmp_mid),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        base = Image.new("RGBA", (tw, th), (0, 0, 0, 255))
        base.paste(Image.open(tmp_mid).convert("RGBA"), (0, y0))
        Image.alpha_composite(base, Image.fromarray(rgba, mode="RGBA")).convert("RGB").save(args.out_preview)
        tmp_mid.unlink(missing_ok=True)
        res["preview"] = args.out_preview

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    _apply_brand_defaults(args)
    meta = probe_video(args.input)
    vid_h = int(meta["height"]) or 1080
    fps = meta["fps"] or 60.0
    dur = meta["duration"] or 32.0
    tw, th = parse_aspect(args.aspect)

    center_y_norm = float(getattr(args, "center_y_norm", 0.50))
    h_mid = _even(int(round(tw * vid_h / args.crop_w)))
    y0 = _even(max(0, min(th - h_mid, int(round(center_y_norm * th - h_mid * 0.5)))))
    bot_h = th - (y0 + h_mid)
    bot_crop_y = h_mid - bot_h
    is_preview = bool(getattr(args, "preview", False) or args.quality == "preview")
    seg_start, seg_end, is_sliced = parse_preview_range(
        getattr(args, "start", None), getattr(args, "end", None), dur
    )
    seg_dur = max(0.1, seg_end - seg_start) if is_sliced else dur
    crf = 28 if is_preview else (12 if args.quality == "master" else 17)

    scale_part = f",scale={tw}:{h_mid}:flags=lanczos" if (args.crop_w != tw or vid_h != h_mid) else ""
    fade_parts = ["format=rgba"]
    if args.fade_in is not None and args.fade_in_dur > 0:
        if is_sliced:
            if args.fade_in + args.fade_in_dur > seg_start:
                fi_st = max(0.0, args.fade_in - seg_start)
                fi_d = args.fade_in_dur if args.fade_in >= seg_start else max(0.05, args.fade_in + args.fade_in_dur - seg_start)
                fade_parts.append(f"fade=t=in:st={fi_st:.3f}:d={fi_d:.3f}:alpha=1")
        else:
            fade_parts.append(f"fade=t=in:st={args.fade_in}:d={args.fade_in_dur}:alpha=1")
    if args.fade_out is not None and args.fade_out_dur > 0:
        if is_sliced:
            if args.fade_out < seg_end:
                if args.fade_out + args.fade_out_dur <= seg_start:
                    fade_parts.append("fade=t=out:st=0:d=0.01:alpha=1")
                else:
                    fo_st = max(0.0, args.fade_out - seg_start)
                    fo_d = args.fade_out_dur if args.fade_out >= seg_start else max(0.05, args.fade_out + args.fade_out_dur - seg_start)
                    fade_parts.append(f"fade=t=out:st={fo_st:.3f}:d={fo_d:.3f}:alpha=1")
        else:
            fade_parts.append(f"fade=t=out:st={args.fade_out}:d={args.fade_out_dur}:alpha=1")
    fade_chain = ",".join(fade_parts)

    prev_scale_tail = ""
    if is_preview:
        pw, ph = preview_dims(tw, th, int(getattr(args, "preview_size", 480)))
        if (pw, ph) != (tw, th):
            prev_scale_tail = f",scale={pw}:{ph}:flags=fast_bilinear"

    fc = (
        f"[0:v]crop={args.crop_w}:{vid_h}:{args.crop_x}:0{scale_part},split=3[mid][for_top][for_bot];"
        f"[for_top]crop={tw}:{y0}:0:0,vflip,gblur=sigma={args.blur_sigma}[top_blur];"
        f"[for_bot]crop={tw}:{bot_h}:0:{bot_crop_y},vflip,gblur=sigma={args.blur_sigma}[bot_blur];"
        f"[top_blur][mid][bot_blur]vstack=inputs=3[base];"
        f"[1:v]{fade_chain}[ai_bands];"
        f"[base][ai_bands]overlay=0:0:shortest=1{prev_scale_tail},format=yuv420p[outv]"
    )

    out_p = Path(args.out)
    assert_safe_video_output_path(str(out_p), allow_cloud=bool(getattr(args, "allow_cloud", False)))
    out_p.parent.mkdir(parents=True, exist_ok=True)
    ff = get_ffmpeg()
    in0_args = ["-ss", f"{seg_start:.3f}", "-t", f"{seg_dur:.3f}", "-i", args.input] if is_sliced else ["-i", args.input]
    enc_args = (
        preview_encode_args()
        if is_preview
        else [
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-crf", str(crf), "-preset", "medium", "-movflags", "+faststart",
        ]
    )
    audio_args = ["-c:a", "aac", "-b:a", "128k"] if is_sliced else ["-c:a", "copy"]
    cmd = [
        ff, "-y",
        *in0_args,
        "-loop", "1", "-framerate", f"{fps:.6f}", "-t", f"{seg_dur + 1.0:.2f}", "-i", args.overlay,
        "-filter_complex", fc,
        "-map", "[outv]", "-map", "0:a?",
        *enc_args,
        *audio_args,
        str(out_p),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        print(f"Errore ffmpeg render:\n{proc.stderr[-800:]}", file=sys.stderr)
        return proc.returncode

    size_mb = round(os.path.getsize(out_p) / (1024 * 1024), 2)
    q_lbl = "preview" if is_preview else args.quality
    print(f"[OK] Rendered ({q_lbl}, crf={crf}): {out_p} ({size_mb} MB)")

    if args.verify_out:
        v_times = [min(1.5, seg_dur * 0.1), min((args.fade_in or 3.0) + 0.6, seg_dur * 0.25), seg_dur * 0.5, max(seg_dur - 2.0, seg_dur * 0.88)]
        thumbs = []
        v_dir = Path(args.verify_out).parent
        v_dir.mkdir(parents=True, exist_ok=True)
        for i, t in enumerate(v_times):
            tp = v_dir / f"_ver_{i}.jpg"
            subprocess.run(
                [ff, "-y", "-ss", f"{t:.2f}", "-i", str(out_p), "-vf", "scale=270:-2", "-frames:v", "1", str(tp)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            thumbs.append(Image.open(tp).convert("RGB"))
            tp.unlink(missing_ok=True)
        sh = thumbs[0].height
        strip = Image.new("RGB", (270 * len(thumbs), sh))
        for i, im in enumerate(thumbs):
            strip.paste(im, (i * 270, 0))
        strip.save(args.verify_out, quality=92)
        print(f"[OK] Verifica 4-up: {args.verify_out}")
    return 0


def main() -> int:
    ensure_utf8_stdout()
    p = argparse.ArgumentParser(description="Reframe verticale 9:16/4:5 con AI Outpainting + Blur riflesso + Fade.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("detect-red-lines", help="Rileva due delimitatori verticali rossi da screenshot.")
    p1.add_argument("--screenshot", required=True)
    p1.add_argument("--video-width", type=int, default=1920)
    p1.set_defaults(func=cmd_detect_red_lines)

    p2 = sub.add_parser("prep-template", help="Estrae frame centrale e prepara tela bianca per outpainting AI.")
    p2.add_argument("--input", required=True)
    p2.add_argument("--time", type=float, default=15.0)
    p2.add_argument("--crop-x", type=int, required=True)
    p2.add_argument("--crop-w", type=int, required=True)
    p2.add_argument("--aspect", default=None)
    p2.add_argument("--center-y-norm", type=float, default=0.50, help="Posizione verticale normalizzata del centro (0.50 default; es. 0.44 per liberare fascia bassa social).")
    p2.add_argument("--out-dir", required=True)
    add_brand_args(p2)
    p2.set_defaults(func=cmd_prep_template)

    p3 = sub.add_parser("compose-preview", help="Compone anteprima Fase 1 (frame reale + estensione AI con feather).")
    p3.add_argument("--mid-frame", required=True)
    p3.add_argument("--outpaint", required=True)
    p3.add_argument("--y0", type=int, required=True)
    p3.add_argument("--y1", type=int, required=True)
    p3.add_argument("--aspect", default="9:16")
    p3.add_argument("--feather", type=int, default=8)
    p3.add_argument("--out", required=True)
    p3.set_defaults(func=cmd_compose_preview)

    p4 = sub.add_parser("build-overlay", help="Adatta geometricamente l'outpaint AI a un nuovo crop e crea RGBA overlay.")
    p4.add_argument("--outpaint", required=True)
    p4.add_argument("--old-crop-x", type=int, required=True)
    p4.add_argument("--old-crop-w", type=int, required=True)
    p4.add_argument("--new-crop-x", type=int, required=True)
    p4.add_argument("--new-crop-w", type=int, required=True)
    p4.add_argument("--video-h", type=int, default=1080)
    p4.add_argument("--aspect", default=None)
    p4.add_argument("--center-y-norm", type=float, default=0.50, help="Posizione verticale normalizzata del centro (default: 0.50).")
    p4.add_argument("--feather", type=int, default=10)
    p4.add_argument("--out", required=True)
    p4.add_argument("--video", default="", help="Opzionale: video sorgente per generare anteprima zoomata.")
    p4.add_argument("--time", type=float, default=15.0)
    p4.add_argument("--out-preview", default="")
    add_brand_args(p4)
    p4.set_defaults(func=cmd_build_overlay)

    p5 = sub.add_parser("render", help="Renderizza il video verticale finale con blur riflesso e fade in/out.")
    p5.add_argument("--input", required=True)
    p5.add_argument("--overlay", required=True)
    p5.add_argument("--crop-x", type=int, required=True)
    p5.add_argument("--crop-w", type=int, required=True)
    p5.add_argument("--aspect", default=None)
    p5.add_argument("--center-y-norm", type=float, default=0.50, help="Posizione verticale normalizzata del centro (default: 0.50).")
    p5.add_argument("--fade-in", type=float, default=None, help="Secondi inizio fade-in bande AI (es. 3.0).")
    p5.add_argument("--fade-in-dur", type=float, default=None)
    p5.add_argument("--fade-out", type=float, default=None, help="Secondi inizio fade-out bande AI (es. 26.8).")
    p5.add_argument("--fade-out-dur", type=float, default=None)
    p5.add_argument("--blur-sigma", type=float, default=None)
    p5.add_argument("--quality", choices=["standard", "master", "preview"], default=None)
    p5.add_argument("--out", required=True)
    p5.add_argument("--verify-out", default="")
    p5.add_argument("--allow-cloud", action="store_true", help="Consenti esplicitamente output in cartella sincronizzata cloud.")
    add_preview_args(p5)
    add_brand_args(p5)
    p5.set_defaults(func=cmd_render)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
