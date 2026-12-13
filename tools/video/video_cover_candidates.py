"""Extract 5 diverse, sharp, face-visible cover photo candidates from a video.

Scores sampled frames by frontal-face count (OpenCV Haar cascade) + sharpness
(Laplacian variance), selects 5 well-spaced moments, saves full-res PNGs and a
numbered 5-up contact sheet for user selection before AI HQ upscaling.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._common import ensure_utf8_stdout  # noqa: E402


def main() -> int:
    ensure_utf8_stdout()
    p = argparse.ArgumentParser(description="Estrae 5 fotogrammi candidati nitidi e ben visibili per copertina Reel.")
    p.add_argument("--input", required=True, help="Video sorgente (meglio se gia color-graded).")
    p.add_argument("--out-dir", required=True, help="Cartella output per i 5 PNG e la griglia 5-up.")
    p.add_argument("--count", type=int, default=5, help="Numero di alternative da estrarre (default: 5).")
    p.add_argument("--skip-start", type=float, default=4.5, help="Secondi iniziali da escludere (es. blur).")
    p.add_argument("--skip-end", type=float, default=3.5, help="Secondi finali da escludere (es. blur).")
    p.add_argument("--step-sec", type=float, default=0.5, help="Passo campionamento in secondi (default: 0.5).")
    args = p.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(args.input)
    if not cap.isOpened():
        print(f"Errore: impossibile aprire {args.input}", file=sys.stderr)
        return 1

    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    dur = total / fps
    t_start = min(args.skip_start, dur * 0.15)
    t_end = max(t_start + 1.0, dur - args.skip_end)

    cascade_cls = getattr(cv2, "CascadeClassifier", None)
    face_det = None
    if cascade_cls is not None and hasattr(cv2, "data"):
        cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
        if os.path.isfile(cascade_path):
            face_det = cascade_cls(cascade_path)

    scored = []
    t = t_start
    while t <= t_end:
        fi = min(int(round(t * fps)), total - 1)
        cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
        ok, frame = cap.read()
        if ok:
            small = cv2.resize(frame, (360, int(round(360 * frame.shape[0] / frame.shape[1]))), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            n_faces = 0
            if face_det is not None:
                faces = face_det.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(22, 22))
                n_faces = min(len(faces), 2)
            # Prioritize frames with frontal faces (if available) + high optical sharpness
            score = n_faces * 500.0 + sharp
            scored.append((score, t, fi, n_faces, round(sharp, 1)))
        t += args.step_sec

    # Greedy well-spaced selection across the timeline
    min_gap = max(2.0, (t_end - t_start) / (args.count * 1.8))
    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = []
    for item in scored:
        if all(abs(item[1] - c[1]) >= min_gap for c in chosen):
            chosen.append(item)
            if len(chosen) >= args.count:
                break
    # Fallback if timeline is very short
    if len(chosen) < args.count:
        for item in scored:
            if item not in chosen:
                chosen.append(item)
                if len(chosen) >= args.count:
                    break
    chosen.sort(key=lambda x: x[1])

    thumbs = []
    manifest = []
    for idx, (score, ts, fi, n_faces, sharp) in enumerate(chosen, start=1):
        cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
        ok, frame = cap.read()
        if not ok:
            continue
        png_path = out_dir / f"cover_cand_{idx}_{ts:.1f}s.png"
        cv2.imwrite(str(png_path), frame)
        th = cv2.resize(frame, (240, int(round(240 * frame.shape[0] / frame.shape[1]))), interpolation=cv2.INTER_AREA)
        cv2.rectangle(th, (0, 0), (145, 36), (0, 0, 0), -1)
        cv2.putText(th, f"#{idx} {ts:.1f}s", (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        thumbs.append(th)
        manifest.append({"index": idx, "time_sec": round(ts, 2), "faces": n_faces, "sharpness": sharp, "path": str(png_path)})
    cap.release()

    grid_path = out_dir / "candidates_5up.jpg"
    if thumbs:
        cv2.imwrite(str(grid_path), np.hstack(thumbs), [cv2.IMWRITE_JPEG_QUALITY, 92])

    print(json.dumps({"grid": str(grid_path), "candidates": manifest}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
