"""Phase-accurate audio replacement (studio MP3 synced to room audio) + Color Grade.

Supports both single-take videos and 2-clip montages where Clip A and Clip B
may have different offsets within the same song (--seg2-at / --seg2-xfade).

Examples:
    python tools/video/video_audio_sync.py sync-render \
      --video "Video 2_Instagram_9x16_DYNAMIC.mp4" \
      --audio "El Mas Rico Beso.mp3" \
      --grade --fade-in 0.4 --fade-out 1.0 \
      --out "Video 2_Instagram_9x16_DYNAMIC_FINAL.mp4"
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy.signal import butter, correlate, filtfilt

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._common import (  # noqa: E402
    add_brand_args,
    add_preview_args,
    assert_safe_video_output_path,
    ensure_utf8_stdout,
    get_ffmpeg,
    load_effective_profile,
    parse_preview_range,
    preview_encode_args,
    preview_scale_filter,
    probe_video,
    resolve_portable_ref,
    resolve_user_root,
)


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows/POSIX path for FFmpeg lut3d='...' filter argument."""
    s = str(path.resolve()).replace("\\", "/")
    s = s.replace(":", r"\:").replace("'", r"'\\\''")
    return s


def _apply_brand_audio_grade_defaults(args: argparse.Namespace) -> None:
    vd = {}
    meta = {}
    if getattr(args, "brand", None) or getattr(args, "format_id", None):
        user_root = resolve_user_root(args.user_root) if getattr(args, "brand", None) or getattr(args, "user_root", None) else None
        profile = load_effective_profile(
            brand_id=getattr(args, "brand", None),
            format_id=getattr(args, "format_id", None),
            user_root=user_root,
        )
        vd = profile.get("videoDefaults") or {}
        meta = profile.get("_meta") or {}

    if args.fade_in is None:
        args.fade_in = float(vd.get("audioFadeInSec", 0.4))
    if args.fade_out is None:
        args.fade_out = float(vd.get("audioFadeOutSec", 1.0))

    if args.grade_vf is None:
        parts = []
        brand_vf = str(vd.get("colorGradeVf") or "").strip()
        if brand_vf:
            parts.append(brand_vf)
        lut_ref = str(vd.get("lutRef") or "").strip()
        if lut_ref and meta.get("brandDir"):
            lut_p = resolve_portable_ref(
                lut_ref,
                brand_dir=Path(meta["brandDir"]),
                user_root=Path(meta["userRoot"]) if meta.get("userRoot") else None,
            )
            if lut_p is not None and lut_p.is_file():
                parts.append(f"lut3d='{_escape_ffmpeg_filter_path(lut_p)}'")
        args.grade_vf = ",".join(parts)
        if args.grade_vf and not args.grade:
            args.grade = True

DEFAULT_GRADE_VF = (
    "curves=master='0/0 0.22/0.29 0.50/0.58 0.85/0.89 1/1',"
    "colorbalance=rs=0.015:bs=-0.015:rm=0.03:gm=0.008:bm=-0.03,"
    "eq=saturation=1.10:contrast=1.03,"
    "unsharp=5:5:0.35:3:3:0.0"
)


def _extract_pcm_f32(path: str, sr: int = 16000, start: float | None = None, dur: float | None = None) -> np.ndarray:
    ff = get_ffmpeg()
    cmd = [ff, "-hide_banner", "-loglevel", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", path, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def _bandpass(sig: np.ndarray, sr: int, lo: float = 250.0, hi: float = 4000.0) -> np.ndarray:
    b, a = butter(4, [lo / (sr * 0.5), hi / (sr * 0.5)], btype="band")
    return filtfilt(b, a, sig).astype(np.float32)


def find_audio_offset(video_path: str, audio_path: str, vid_start: float = 0.0, vid_dur: float | None = None) -> dict:
    """Find exact offset (seconds in audio_path corresponding to vid_start in video_path)."""
    sr = 16000
    v_sig = _extract_pcm_f32(video_path, sr=sr, start=vid_start, dur=vid_dur)
    a_sig = _extract_pcm_f32(audio_path, sr=sr)

    v_bp = _bandpass(v_sig, sr)
    a_bp = _bandpass(a_sig, sr)

    # 1. Coarse lock via 10ms RMS energy envelope (robust to room reverb & speaker EQ)
    hop = sr // 100  # 10 ms = 160 samples
    def env(x: np.ndarray) -> np.ndarray:
        n = len(x) // hop
        e = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1))
        e = e - np.mean(e)
        std = np.std(e)
        return (e / std) if std > 1e-9 else e

    v_env = env(v_bp)
    a_env = env(a_bp)
    c_env = correlate(a_env, v_env, mode="valid", method="fft")
    best_env_idx = int(np.argmax(c_env))
    z_score = float((c_env[best_env_idx] - np.mean(c_env)) / (np.std(c_env) + 1e-9))
    coarse_sec = best_env_idx * 0.01

    # 2. Fine lock via direct waveform cross-correlation in +-0.25s around coarse peak
    pad = int(0.25 * sr)
    center = int(round(coarse_sec * sr))
    a_lo = max(0, center - pad)
    a_hi = min(len(a_bp), center + len(v_bp) + pad)
    a_win = a_bp[a_lo:a_hi]
    if len(a_win) >= len(v_bp):
        c_fine = correlate(a_win, v_bp, mode="valid", method="fft")
        fine_idx = int(np.argmax(np.abs(c_fine)))
        fine_sample = a_lo + fine_idx
        offset_sec = fine_sample / float(sr)
    else:
        offset_sec = coarse_sec

    # Offset corresponding to t=0 of the video segment (i.e., subtracting vid_start if needed)
    return {
        "vid_start": vid_start,
        "offset_at_vid_start": round(offset_sec, 4),
        "offset_at_zero": round(offset_sec - vid_start, 4),
        "coarse_sec": round(coarse_sec, 3),
        "z_score": round(z_score, 2),
    }


def cmd_find_offset(args: argparse.Namespace) -> int:
    res = find_audio_offset(args.video, args.audio, vid_start=args.vid_start, vid_dur=args.vid_dur)
    print(json.dumps(res, indent=2))
    return 0


def cmd_sync_render(args: argparse.Namespace) -> int:
    _apply_brand_audio_grade_defaults(args)
    meta = probe_video(args.video)
    dur = meta["duration"]
    if dur <= 0:
        raise RuntimeError(f"Durata video non valida per {args.video}")

    ff = get_ffmpeg()
    out_p = Path(args.out)
    assert_safe_video_output_path(str(out_p), allow_cloud=bool(getattr(args, "allow_cloud", False)))
    out_p.parent.mkdir(parents=True, exist_ok=True)

    if args.seg2_at is not None:
        # 2-clip montage: compute independent offsets for Clip A and Clip B
        s2 = float(args.seg2_at)
        xf = float(args.seg2_xfade)
        res_a = find_audio_offset(args.video, args.audio, vid_start=min(4.0, s2 * 0.1), vid_dur=max(5.0, s2 - 8.0))
        res_b = find_audio_offset(args.video, args.audio, vid_start=s2 + 1.0, vid_dur=max(4.0, dur - s2 - 2.0))
        off_a = max(0.0, res_a["offset_at_zero"])
        # For Clip B, offset at t=s2 in video
        off_b = max(0.0, res_b["offset_at_vid_start"] - 1.0)
        print(json.dumps({"clip_a": res_a, "clip_b": res_b, "off_a_t0": off_a, "off_b_ts2": off_b}, indent=2))
        if res_a["z_score"] < 5.0 or res_b["z_score"] < 5.0:
            print("ATTENZIONE: z-score basso (<5.0), verificare la sincronizzazione!", file=sys.stderr)

        seg1_dur = s2 + xf
        seg2_dur = max(0.5, dur - s2)
        fade_out_st = max(0.0, dur - args.fade_out)
        a_fc = (
            f"[1:a]atrim=start={off_a:.4f}:duration={seg1_dur:.4f},asetpts=PTS-STARTPTS[a1];"
            f"[1:a]atrim=start={off_b:.4f}:duration={seg2_dur:.4f},asetpts=PTS-STARTPTS[a2];"
            f"[a1][a2]acrossfade=d={xf:.3f}:c1=tri:c2=tri,"
            f"afade=t=in:st=0:d={args.fade_in:.2f},afade=t=out:st={fade_out_st:.3f}:d={args.fade_out:.2f}[outa]"
        )
    else:
        probe_st = min(3.0, dur * 0.1)
        probe_dur = max(5.0, dur - 6.0)
        res = find_audio_offset(args.video, args.audio, vid_start=probe_st, vid_dur=probe_dur)
        off0 = max(0.0, res["offset_at_zero"])
        print(json.dumps({"sync": res, "off_t0": off0}, indent=2))
        if res["z_score"] < 5.0:
            print("ATTENZIONE: z-score basso (<5.0), verificare la sincronizzazione!", file=sys.stderr)
        fade_out_st = max(0.0, dur - args.fade_out)
        a_fc = (
            f"[1:a]atrim=start={off0:.4f}:duration={dur:.4f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d={args.fade_in:.2f},afade=t=out:st={fade_out_st:.3f}:d={args.fade_out:.2f}[outa]"
        )

    is_preview = bool(getattr(args, "preview", False))
    seg_start, seg_end, is_sliced = parse_preview_range(
        getattr(args, "start", None), getattr(args, "end", None), dur
    )
    seg_dur = max(0.1, seg_end - seg_start) if is_sliced else dur

    if is_sliced:
        a_fc = (
            a_fc.replace("[outa]", "[outa_full]")
            + f";[outa_full]atrim=start={seg_start:.3f}:end={seg_end:.3f},asetpts=PTS-STARTPTS[outa]"
        )

    cmd = [ff, "-y"]
    if is_sliced:
        cmd += ["-ss", f"{seg_start:.3f}", "-t", f"{seg_dur:.3f}"]
    cmd += ["-i", args.video, "-i", args.audio]

    vf_parts = []
    if args.grade:
        vf_parts.append(args.grade_vf or DEFAULT_GRADE_VF)
    if is_preview:
        sf = preview_scale_filter(int(getattr(args, "preview_size", 480)))
        if sf:
            vf_parts.append(sf)

    if vf_parts or is_preview or is_sliced:
        if vf_parts:
            fc = f"[0:v]{','.join(vf_parts)}[outv];{a_fc}"
            v_map = "[outv]"
        else:
            fc = a_fc
            v_map = "0:v:0"
        enc_args = (
            preview_encode_args()
            if is_preview
            else [
                "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
                "-crf", str(args.crf), "-preset", "medium", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
            ]
        )
        a_bitrate = "128k" if is_preview else "256k"
        cmd += [
            "-filter_complex", fc,
            "-map", v_map, "-map", "[outa]",
            *enc_args,
            "-c:a", "aac", "-b:a", a_bitrate,
            "-shortest", str(out_p),
        ]
    else:
        cmd += [
            "-filter_complex", a_fc,
            "-map", "0:v:0", "-map", "[outa]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "256k",
            "-movflags", "+faststart",
            "-shortest", str(out_p),
        ]

    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        print(f"Errore ffmpeg:\n{proc.stderr[-700:]}", file=sys.stderr)
        return proc.returncode

    size_mb = round(os.path.getsize(out_p) / (1024 * 1024), 2)
    print(f"[OK] Rendered FINAL: {out_p} ({size_mb} MB)")
    return 0


def main() -> int:
    ensure_utf8_stdout()
    p = argparse.ArgumentParser(description="Sincronizzazione audio MP3 in fase + Color Grade opzionale.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("find-offset", help="Calcola solo l'offset audio in secondi e lo z-score.")
    p1.add_argument("--video", required=True)
    p1.add_argument("--audio", required=True)
    p1.add_argument("--vid-start", type=float, default=2.0)
    p1.add_argument("--vid-dur", type=float, default=None)
    p1.set_defaults(func=cmd_find_offset)

    p2 = sub.add_parser("sync-render", help="Sincronizza MP3 in fase, applica fade e color grade opzionale.")
    p2.add_argument("--video", required=True)
    p2.add_argument("--audio", required=True)
    p2.add_argument("--out", required=True)
    p2.add_argument("--grade", action="store_true", help="Applica il color grade morbido approvato.")
    p2.add_argument("--grade-vf", default=None, help="Filtergraph color grade personalizzato (default: Brand o DEFAULT_GRADE_VF).")
    p2.add_argument("--crf", type=int, default=12, help="CRF H.264 se --grade e attivo (default: 12).")
    p2.add_argument("--fade-in", type=float, default=None, help="Fade-in audio iniziale in secondi (default: 0.4 o Brand).")
    p2.add_argument("--fade-out", type=float, default=None, help="Fade-out audio finale in secondi (default: 1.0 o Brand).")
    p2.add_argument("--seg2-at", type=float, default=None, help="Timestamp (s) inizio Clip B in montaggi a 2 clip.")
    p2.add_argument("--seg2-xfade", type=float, default=0.5, help="Durata crossfade audio tra Clip A e Clip B.")
    p2.add_argument("--allow-cloud", action="store_true", help="Consenti esplicitamente output in cartella sincronizzata cloud.")
    add_preview_args(p2)
    add_brand_args(p2)
    p2.set_defaults(func=cmd_sync_render)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
