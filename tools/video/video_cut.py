"""Lossless (or optional frame-accurate) multi-clip video extractor.

Examples:
    python tools/video/video_cut.py --input "D:\\Video\\clip.MOV" --clip 0:00-0:31 --clip 0:55-3:38
    python tools/video/video_cut.py --input "D:\\Video\\clip.MOV" --clip 0:10-0:25 --reencode --crf 16
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._common import (  # noqa: E402
    assert_safe_video_output_path,
    ensure_utf8_stdout,
    format_timestamp,
    get_ffmpeg,
    parse_timestamp,
    slug_timestamp,
)


def parse_clip_spec(spec: str) -> tuple[str, str, float, float]:
    if "-" not in spec:
        raise ValueError(f"Specifica clip non valida (atteso START-END): {spec!r}")
    start_s, end_s = spec.split("-", 1)
    t0 = parse_timestamp(start_s)
    t1 = parse_timestamp(end_s)
    if t1 <= t0:
        raise ValueError(f"Fine ({end_s}) deve essere maggiore dell'inizio ({start_s})")
    return start_s.strip(), end_s.strip(), t0, t1


def main() -> int:
    ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="Estrazione multi-spezzone lossless (-c copy) o frame-accurate.")
    parser.add_argument("--input", required=True, help="Percorso del file video sorgente.")
    parser.add_argument(
        "--clip",
        action="append",
        required=True,
        help="Intervallo START-END (es. 0:00-0:31). Ripetibile per estrarre piu spezzoni.",
    )
    parser.add_argument("--out-dir", default="", help="Cartella di output (default: stessa cartella del sorgente).")
    parser.add_argument("--prefix", default="", help="Prefisso nome file (default: stem del sorgente).")
    parser.add_argument("--reencode", action="store_true", help="Ricodifica H.264 per taglio al fotogramma esatto.")
    parser.add_argument("--crf", type=int, default=16, help="Qualita CRF se --reencode e attivo (default: 16).")
    parser.add_argument("--allow-cloud", action="store_true", help="Consenti esplicitamente output in cartella sincronizzata cloud.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output riepilogo in JSON.")
    args = parser.parse_args()

    src = Path(args.input)
    if not src.is_file():
        print(f"Errore: file non trovato: {src}", file=sys.stderr)
        return 1

    if args.out_dir:
        out_dir = Path(args.out_dir)
    else:
        out_dir = src.parent
        try:
            from tools import storage_guard
            from tools.workspace_paths import get_video_dir

            if not args.allow_cloud and storage_guard.is_cloud_synced_path(out_dir).get("is_cloud_synced"):
                vdir = get_video_dir()
                if vdir is not None:
                    out_dir = Path(vdir)
        except Exception:
            pass
    try:
        assert_safe_video_output_path(str(out_dir / f"{args.prefix or src.stem}.mp4"), allow_cloud=args.allow_cloud)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = args.prefix or src.stem
    ext = ".mp4" if args.reencode else src.suffix
    ff = get_ffmpeg()

    results = []
    for spec in args.clip:
        start_s, end_s, t0, t1 = parse_clip_spec(spec)
        dur = t1 - t0
        out_name = f"{prefix}_{slug_timestamp(start_s)}_{slug_timestamp(end_s)}{ext}"
        out_path = out_dir / out_name
        if out_path.resolve() == src.resolve():
            print(f"Errore: rifiutata sovrascrittura del sorgente {src}", file=sys.stderr)
            return 2

        if args.reencode:
            cmd = [
                ff, "-y",
                "-ss", format_timestamp(t0),
                "-i", str(src),
                "-t", format_timestamp(dur),
                "-c:v", "libx264", "-profile:v", "high", "-crf", str(args.crf),
                "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                "-c:a", "copy",
                str(out_path),
            ]
        else:
            cmd = [
                ff, "-y",
                "-ss", format_timestamp(t0),
                "-i", str(src),
                "-t", format_timestamp(dur),
                "-c", "copy",
                str(out_path),
            ]

        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            print(f"Errore ffmpeg su clip {spec}:\n{proc.stderr[-600:]}", file=sys.stderr)
            return proc.returncode

        size_mb = round(os.path.getsize(out_path) / (1024 * 1024), 2)
        results.append({
            "clip": spec,
            "start_sec": round(t0, 3),
            "duration_sec": round(dur, 3),
            "mode": "reencode" if args.reencode else "lossless_copy",
            "output": str(out_path),
            "size_mb": size_mb,
        })

    if args.as_json:
        print(json.dumps({"input": str(src), "clips": results}, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"[OK] {r['clip']} ({r['mode']}) -> {r['output']} ({r['size_mb']} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
