# -*- coding: utf-8 -*-
"""One-shot video inspection helper (`tools/video/video_inspect.py`).

Extracts metadata JSON, lightweight mono MP3 audio track (for native multimodal
`read_file` listening), and N keyframe JPGs (plus optional contact sheet) in one call.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video import reel_kit as rk  # noqa: E402
from tools.video._common import ensure_utf8_stdout, get_ffmpeg, probe_video  # noqa: E402


def _parse_times(raw: str, duration: float, count: int) -> List[float]:
    if raw and raw.strip():
        out: List[float] = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            val = float(part)
            out.append(max(0.0, min(max(0.0, duration - 0.1), val)))
        if out:
            return out
    n = max(1, int(count))
    if duration <= 0.2:
        return [0.0]
    if n == 1:
        return [round(duration * 0.5, 3)]
    if n == 3:
        return [round(duration * f, 3) for f in (0.12, 0.50, 0.85)]
    return [round(duration * (0.08 + 0.84 * (i / float(n - 1))), 3) for i in range(n)]


def main() -> None:
    ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="Estrae metadati, audio MP3 e frame chiave da un video in 1 comando.")
    parser.add_argument("--video", required=True, help="Percorso del file video.")
    parser.add_argument("--out-dir", required=True, help="Cartella di output (es. scratch/).")
    parser.add_argument("--frames", type=int, default=3, help="Numero di frame chiave (default: 3).")
    parser.add_argument("--times", default="", help="Secondi esatti separati da virgola (es. 3,15,28).")
    parser.add_argument("--no-audio", action="store_true", help="Non estrarre la traccia audio.")
    parser.add_argument("--max-dim", type=int, default=1280, help="Lato lungo massimo dei frame estratti in px (default: 1280).")
    parser.add_argument("--contact-sheet", action="store_true", help="Genera anche un contact sheet JPG.")
    parser.add_argument("--json", action="store_true", help="Output JSON compatto.")
    args = parser.parse_args()

    video_path = str(Path(args.video).resolve())
    if not os.path.isfile(video_path):
        print(json.dumps({"ok": False, "error": f"File non trovato: {video_path}"}, ensure_ascii=False))
        sys.exit(1)

    out_dir = str(Path(args.out_dir).resolve())
    os.makedirs(out_dir, exist_ok=True)
    ff = get_ffmpeg()
    meta = probe_video(video_path)
    duration = float(meta.get("duration") or 0.0)
    size_mb = round(os.path.getsize(video_path) / (1024 * 1024), 2)
    fps = float(meta.get("fps") or 0.0)
    has_audio = None if args.no_audio else False

    audio_path = ""
    if not args.no_audio:
        target_mp3 = os.path.join(out_dir, "inspect_audio.mp3")
        cmd = [
            ff, "-y", "-hide_banner", "-v", "error", "-nostats",
            "-i", video_path,
            "-vn", "-ac", "1", "-ar", "24000", "-b:a", "64k",
            target_mp3,
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode == 0 and os.path.isfile(target_mp3) and os.path.getsize(target_mp3) > 0:
            audio_path = target_mp3
            has_audio = True

    times = _parse_times(args.times, duration, args.frames)
    frame_paths: List[str] = []
    sheet_items = []
    max_dim = max(0, int(args.max_dim))
    for idx, sec in enumerate(times, start=1):
        out_jpg = os.path.join(out_dir, f"inspect_frame_{idx:02d}.jpg")
        cmd = [
            ff, "-y", "-hide_banner", "-v", "error", "-nostats",
            "-ss", f"{sec:.3f}",
            "-i", video_path,
            "-frames:v", "1",
        ]
        if max_dim > 0:
            cmd += ["-vf", f"scale='min({max_dim},iw)':'min({max_dim},ih)':force_original_aspect_ratio=decrease"]
        cmd += ["-q:v", "4", out_jpg]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode == 0 and os.path.isfile(out_jpg):
            frame_paths.append(out_jpg)
            if args.contact_sheet:
                fr = cv2.imread(out_jpg)
                if fr is not None:
                    sheet_items.append((f"{sec:05.2f}s", fr))

    sheet_paths: List[str] = []
    if args.contact_sheet and sheet_items:
        cols = min(4, len(sheet_items))
        rows = 1 if len(sheet_items) <= 4 else 2
        sheet_paths = rk.render_qa_contact_sheet(
            sheet_items, out_dir=out_dir, prefix="inspect_sheet", cols=cols, rows=rows
        )

    storage_info = {
        "sourceIsCloudSynced": False,
        "sourceCloudProvider": "",
        "videoDirConfigured": False,
        "videoDir": None,
        "suggestedVideoDirs": [],
    }
    try:
        from tools import storage_guard

        src_chk = storage_guard.is_cloud_synced_path(video_path)
        vd_st = storage_guard.get_video_dir_status()
        storage_info = {
            "sourceIsCloudSynced": bool(src_chk.get("is_cloud_synced")),
            "sourceCloudProvider": str(src_chk.get("provider") or ""),
            "videoDirConfigured": bool(vd_st.get("configured")),
            "videoDir": vd_st.get("video_dir"),
            "suggestedVideoDirs": (
                [str(s.get("path")) for s in (vd_st.get("suggestions") or [])[:2] if s.get("path")]
                if not vd_st.get("configured")
                else []
            ),
        }
    except Exception:
        pass

    payload = {
        "ok": True,
        "video": video_path,
        "meta": {
            "width": int(meta.get("width") or 0),
            "height": int(meta.get("height") or 0),
            "fps": round(fps, 3),
            "duration": round(duration, 3),
            "frames": int(meta.get("nb_frames") or round(duration * fps)),
            "sizeMb": size_mb,
            "hasAudio": has_audio,
        },
        "storageGuard": storage_info,
        "audioPath": audio_path,
        "frameTimes": times,
        "framePaths": frame_paths,
        "contactSheets": sheet_paths,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2 if not args.json else None))
    sys.exit(0)


if __name__ == "__main__":
    main()
