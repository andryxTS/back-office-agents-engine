"""Reverse-Engineering analyzer for Multi-Brand Identity onboarding (Flusso B).

Subcommands:
    download-samples    Safe yt-dlp wrapper with strict anti-ban limits (max_items <= 10).
    extract-key-frames  Extract full-res key frames + technical metadata + contact sheets.
    analyze-visuals     CIE Lab K-means dominant palette + warmth + WCAG-safe brand palette.
    analyze-captions    Extract hook/emoji/CTA metrics, core vs niche hashtags, sample_captions.md.
    font-compare        Render a side-by-side visual comparison sheet (real title crop vs candidates).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._brand_store import (  # noqa: E402
    atomic_write_json,
    get_brand_dir,
    resolve_portable_ref,
    resolve_user_root,
    wcag_contrast_ratio,
)
from tools.video._common import (  # noqa: E402
    ensure_utf8_stdout,
    format_timestamp,
    get_ffmpeg,
    probe_video,
)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_À-ÖØ-öø-ÿ]+)")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u27BF"
    "]",
    flags=re.UNICODE,
)
_CTA_CUES = (
    "?",
    "salva",
    "comment",
    "dimmi",
    "scrivi",
    "condivid",
    "segu",
    "prova",
    "link",
    "scopri",
    "fammi sapere",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _classify_aspect(w: float, h: float) -> str:
    if w <= 0 or h <= 0:
        return "unknown"
    r = w / h
    candidates = [
        ("9:16", 9.0 / 16.0),
        ("4:5", 4.0 / 5.0),
        ("3:4", 3.0 / 4.0),
        ("1:1", 1.0),
        ("16:9", 16.0 / 9.0),
    ]
    best_name, best_val = min(candidates, key=lambda c: abs(c[1] - r))
    if abs(best_val - r) <= 0.08:
        return best_name
    return f"{int(round(w))}x{int(round(h))}"


def _load_ui_font(size: int = 18) -> ImageFont.FreeTypeFont:
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for cand in ("bahnschrift.ttf", "Rubik-Regular.ttf", "MyriadPro-Regular.otf", "georgia.ttf"):
        p = win_fonts / cand
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except Exception:
                pass
    return ImageFont.load_default()


def _rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _build_contact_sheet(
    images_with_labels: List[Tuple[Path, str]],
    out_path: Path,
    thumb_w: int = 280,
    cols: int = 5,
) -> Optional[Path]:
    if not images_with_labels:
        return None
    thumbs: List[Tuple[Image.Image, str]] = []
    max_h = 0
    for p, lbl in images_with_labels:
        try:
            im = Image.open(p).convert("RGB")
            th_h = max(60, int(round(im.height * (thumb_w / max(1, im.width)))))
            im = im.resize((thumb_w, th_h), Image.Resampling.LANCZOS)
            max_h = max(max_h, th_h)
            thumbs.append((im, lbl))
        except Exception:
            continue
    if not thumbs:
        return None

    cols = max(1, min(cols, len(thumbs)))
    rows = (len(thumbs) + cols - 1) // cols
    gap = 14
    hdr_h = 30
    cell_w = thumb_w
    cell_h = hdr_h + max_h
    sheet_w = gap + cols * (cell_w + gap)
    sheet_h = gap + rows * (cell_h + gap)

    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 22, 20))
    draw = ImageDraw.Draw(sheet)
    font = _load_ui_font(15)

    for idx, (im, lbl) in enumerate(thumbs):
        r = idx // cols
        c = idx % cols
        x0 = gap + c * (cell_w + gap)
        y0 = gap + r * (cell_h + gap)
        draw.text((x0 + 4, y0 + 6), lbl[:34], fill=(242, 236, 228), font=font)
        sheet.paste(im, (x0, y0 + hdr_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "JPEG", quality=90)
    return out_path


# ---------------------------------------------------------------------------
# Subcommand 1: download-samples
# ---------------------------------------------------------------------------

def _find_ytdlp_cmd() -> Optional[List[str]]:
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    if importlib.util.find_spec("yt_dlp") is not None:
        return [sys.executable, "-m", "yt_dlp"]
    return None


def cmd_download_samples(args: argparse.Namespace) -> int:
    if args.max_items < 1 or args.max_items > 10:
        raise ValueError(
            f"Guardrail Anti-Ban: --max-items deve essere tra 1 e 10 (ricevuto: {args.max_items}). "
            "Non scaricare mai decine di video in blocco."
        )
    if args.delay_sec < 0:
        raise ValueError(f"--delay-sec non puo essere negativo (ricevuto: {args.delay_sec}).")

    urls_path = Path(args.urls_file)
    if not urls_path.is_file():
        raise FileNotFoundError(f"File URL non trovato: {urls_path}")

    raw_lines = urls_path.read_text(encoding="utf-8-sig").splitlines()
    urls = [ln.strip() for ln in raw_lines if ln.strip() and not ln.strip().startswith("#")]
    selected = urls[: args.max_items]
    if not selected:
        raise ValueError(f"Nessun URL valido trovato in {urls_path}")

    yt_cmd = _find_ytdlp_cmd()
    if yt_cmd is None:
        payload = {
            "ok": False,
            "error": "yt-dlp non installato nell'ambiente.",
            "fallback": "Chiedi all'utente 3-5 video locali in una cartella oppure usa screenshot full-res dal player.",
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 1

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    results: List[Dict[str, Any]] = []
    for idx, url in enumerate(selected, start=1):
        out_tpl = str(out_dir / f"sample_{idx:02d}_%(id)s.%(ext)s")
        cmd = [
            *yt_cmd,
            "--no-playlist",
            "--max-downloads", "1",
            "-f", "mp4/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
            "-o", out_tpl,
        ]
        if args.cookies_from_browser:
            cmd += ["--cookies-from-browser", args.cookies_from_browser]
        cmd.append(url)

        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
            )
            ok = proc.returncode == 0
            results.append(
                {
                    "index": idx,
                    "url": url,
                    "ok": ok,
                    "error": "" if ok else (proc.stderr or proc.stdout)[-400:].strip(),
                }
            )
        except subprocess.TimeoutExpired:
            results.append({"index": idx, "url": url, "ok": False, "error": "Timeout download (90s)"})

        if idx < len(selected) and args.delay_sec > 0:
            time.sleep(args.delay_sec)

    downloaded_files = sorted(
        str(p.resolve()) for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS
    )
    report = {
        "ok": len(downloaded_files) > 0,
        "requested": len(selected),
        "downloadedCount": len(downloaded_files),
        "files": downloaded_files,
        "items": results,
    }
    atomic_write_json(out_dir / "download_report.json", report)
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Scaricati {len(downloaded_files)}/{len(selected)} campioni in {out_dir}")
    return 0 if report["ok"] else 1


# ---------------------------------------------------------------------------
# Subcommand 2: extract-key-frames
# ---------------------------------------------------------------------------

def cmd_extract_key_frames(args: argparse.Namespace) -> int:
    in_dir = Path(args.input_dir)
    if not in_dir.is_dir():
        raise FileNotFoundError(f"Cartella video non trovata: {in_dir}")

    videos = sorted(p for p in in_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)
    if not videos:
        raise FileNotFoundError(f"Nessun file video trovato in {in_dir}")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ff = get_ffmpeg()

    video_reports: List[Dict[str, Any]] = []
    all_thumbs: List[Tuple[Path, str]] = []
    aspects: List[str] = []
    durations: List[float] = []
    resolutions: Counter[str] = Counter()

    for vid in videos:
        meta = probe_video(str(vid))
        dur = float(meta.get("duration") or 0.0)
        w = int(meta.get("width") or 0)
        h = int(meta.get("height") or 0)
        fps = round(float(meta.get("fps") or 30.0), 2)
        aspect = _classify_aspect(w, h)
        aspects.append(aspect)
        if dur > 0:
            durations.append(dur)
        if w > 0 and h > 0:
            resolutions[f"{w}x{h}"] += 1

        raw_ts = [
            ("cover", min(0.1, max(0.0, dur * 0.05))),
            ("t0_5s", 0.5),
            ("t1_5s", 1.5),
            ("t3_0s", 3.0),
            ("t50pct", dur * 0.50),
            ("t90pct", dur * 0.90),
        ]
        # Clamp and deduplicate timestamps closer than 0.15s
        chosen_ts: List[Tuple[str, float]] = []
        max_t = max(0.0, dur - 0.1) if dur > 0.2 else 0.0
        for tag, ts in raw_ts:
            t_clamped = round(max(0.0, min(max_t, ts)), 2)
            if all(abs(t_clamped - prev_t) >= 0.15 for _, prev_t in chosen_ts):
                chosen_ts.append((tag, t_clamped))

        extracted: List[Dict[str, Any]] = []
        vid_thumbs: List[Tuple[Path, str]] = []
        for tag, t_sec in chosen_ts:
            out_png = out_dir / f"{vid.stem}_{tag}_{t_sec:.2f}s.png"
            cmd = [
                ff, "-y", "-hide_banner", "-v", "error",
                "-ss", format_timestamp(t_sec),
                "-i", str(vid),
                "-frames:v", "1",
                str(out_png),
            ]
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if proc.returncode == 0 and out_png.is_file():
                extracted.append({"tag": tag, "timeSec": t_sec, "path": str(out_png.resolve())})
                lbl = f"{vid.stem[:14]} | {tag} ({t_sec:.1f}s)"
                vid_thumbs.append((out_png, lbl))
                all_thumbs.append((out_png, lbl))

        cs_path = _build_contact_sheet(vid_thumbs, out_dir / f"{vid.stem}_contact_sheet.jpg", cols=min(6, len(vid_thumbs)))
        video_reports.append(
            {
                "fileName": vid.name,
                "path": str(vid.resolve()),
                "width": w,
                "height": h,
                "fps": fps,
                "durationSec": round(dur, 2),
                "aspectRatio": aspect,
                "frames": extracted,
                "contactSheet": str(cs_path.resolve()) if cs_path else "",
            }
        )

    agg_cs = _build_contact_sheet(all_thumbs, out_dir / "all_samples_contact_sheet.jpg", cols=5)
    dom_aspect = Counter(aspects).most_common(1)[0][0] if aspects else "unknown"
    manifest = {
        "ok": True,
        "videoCount": len(video_reports),
        "dominantAspect": dom_aspect,
        "medianDurationSec": round(statistics.median(durations), 2) if durations else 0.0,
        "resolutions": dict(resolutions),
        "allContactSheet": str(agg_cs.resolve()) if agg_cs else "",
        "videos": video_reports,
    }
    atomic_write_json(out_dir / "key_frames_manifest.json", manifest)
    if args.as_json:
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Estratti frame chiave da {len(video_reports)} video (aspect dominante: {dom_aspect}) -> {out_dir}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 3: analyze-visuals
# ---------------------------------------------------------------------------

def cmd_analyze_visuals(args: argparse.Namespace) -> int:
    frames_dir = Path(args.frames_dir)
    if not frames_dir.is_dir():
        raise FileNotFoundError(f"Cartella frame non trovata: {frames_dir}")

    img_paths = [
        p for p in sorted(frames_dir.iterdir())
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS and "contact_sheet" not in p.stem.lower()
    ]
    if args.grid_img:
        gp = Path(args.grid_img)
        if gp.is_file():
            existing_resolved = {p.resolve() for p in img_paths}
            if gp.resolve() not in existing_resolved:
                img_paths.append(gp)

    if not img_paths:
        raise FileNotFoundError(f"Nessuna immagine valida trovata in {frames_dir}")

    sampled_rgb: List[np.ndarray] = []
    lums: List[float] = []
    warmths: List[float] = []
    stds: List[float] = []

    for p in img_paths:
        im = Image.open(p).convert("RGB")
        im.thumbnail((160, 160), Image.Resampling.BILINEAR)
        arr = np.asarray(im, dtype=np.uint8)
        sampled_rgb.append(arr.reshape(-1, 3))
        af = arr.astype(np.float32)
        lum = 0.2126 * af[:, :, 0] + 0.7152 * af[:, :, 1] + 0.0722 * af[:, :, 2]
        lums.append(float(np.mean(lum)))
        stds.append(float(np.std(lum)))
        warmths.append(float(np.mean(af[:, :, 0] - af[:, :, 2])))

    all_rgb = np.vstack(sampled_rgb)
    # Convert to CIE Lab for perceptually uniform K-means
    lab = cv2.cvtColor(all_rgb.reshape(-1, 1, 3), cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)

    k = min(6, len(lab))
    cv2.setRNGSeed(42)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 25, 1.0)
    _compactness, labels, centers_lab = cv2.kmeans(
        lab, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
    )
    counts = np.bincount(labels.flatten(), minlength=k)
    total_px = float(np.sum(counts)) or 1.0

    centers_u8 = np.clip(np.round(centers_lab), 0, 255).astype(np.uint8).reshape(-1, 1, 3)
    centers_rgb = cv2.cvtColor(centers_u8, cv2.COLOR_LAB2RGB).reshape(-1, 3)

    dominant: List[Dict[str, Any]] = []
    for idx in np.argsort(-counts):
        r, g, b = (int(centers_rgb[idx, 0]), int(centers_rgb[idx, 1]), int(centers_rgb[idx, 2]))
        lum_c = round(0.2126 * r + 0.7152 * g + 0.0722 * b, 1)
        mx, mn = max(r, g, b), min(r, g, b)
        sat = round((mx - mn) / float(mx) if mx > 0 else 0.0, 3)
        dominant.append(
            {
                "hex": _rgb_to_hex((r, g, b)),
                "rgb": [r, g, b],
                "share": round(float(counts[idx]) / total_px, 4),
                "luminance": lum_c,
                "saturation": sat,
            }
        )

    mean_lum = round(float(np.mean(lums)), 1)
    mean_std = round(float(np.mean(stds)), 1)
    mean_warmth = round(float(np.mean(warmths)), 2)

    if mean_warmth >= 8.0:
        temp_label = "warm"
        ink_light, ink_dark, scrim = "#26201B", "#FAF6F0", "#120E0B"
        fb_acc1, fb_acc2 = "#C89B6E", "#3E4C59"
    elif mean_warmth <= -8.0:
        temp_label = "cool"
        ink_light, ink_dark, scrim = "#1A2230", "#F7F8FA", "#0F1520"
        fb_acc1, fb_acc2 = "#4A7C9B", "#5B6B7C"
    else:
        temp_label = "neutral"
        ink_light, ink_dark, scrim = "#1F2022", "#F6F5F2", "#121316"
        fb_acc1, fb_acc2 = "#B88E68", "#4A5568"

    # Pick chromatic mid-luminance clusters as accentPrimary / accentSecondary
    chromatic = [c for c in dominant if c["saturation"] >= 0.18 and 35.0 <= c["luminance"] <= 215.0]
    chromatic.sort(key=lambda c: c["saturation"] * (0.5 + c["share"]), reverse=True)
    accent_primary = chromatic[0]["hex"] if len(chromatic) >= 1 else fb_acc1
    accent_secondary = chromatic[1]["hex"] if len(chromatic) >= 2 else fb_acc2

    contrast_profile = "high" if mean_std >= 55.0 else ("medium" if mean_std >= 32.0 else "low")

    suggested_palette = {
        "inkOnLight": ink_light,
        "inkOnLightAlpha": 0.92,
        "inkOnDark": ink_dark,
        "inkOnDarkAlpha": 0.96,
        "accentPrimary": accent_primary,
        "accentSecondary": accent_secondary,
        "scrimColor": scrim,
        "scrimMaxAlpha": 0.38,
    }
    report = {
        "ok": True,
        "imagesAnalyzed": len(img_paths),
        "meanLuminance": mean_lum,
        "meanStdLuminance": mean_std,
        "contrastProfile": contrast_profile,
        "warmthScore": mean_warmth,
        "temperature": temp_label,
        "dominantColors": dominant,
        "suggestedPalette": suggested_palette,
        "wcagChecks": {
            "inkOnLight_vs_F4F1EC": wcag_contrast_ratio(ink_light, "#F4F1EC"),
            "inkOnDark_vs_1A1816": wcag_contrast_ratio(ink_dark, "#1A1816"),
            "inkOnDark_vs_scrimColor": wcag_contrast_ratio(ink_dark, scrim),
        },
    }
    out_p = atomic_write_json(Path(args.out), report)
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Analisi visiva ({len(img_paths)} immagini, temp={temp_label}) -> {out_p}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 4: analyze-captions
# ---------------------------------------------------------------------------

def cmd_analyze_captions(args: argparse.Namespace) -> int:
    raw = json.loads(Path(args.posts_json).read_text(encoding="utf-8-sig"))
    if isinstance(raw, list):
        posts = raw
        bio = ""
        handle = ""
    elif isinstance(raw, dict):
        posts = raw.get("posts") or raw.get("items") or []
        bio = str(raw.get("bio") or "").strip()
        handle = str(raw.get("handle") or "").strip()
    else:
        raise ValueError("posts-json deve essere una lista di post o un oggetto con chiave 'posts'.")

    captions: List[str] = []
    for p in posts:
        if isinstance(p, str):
            txt = p.strip()
        elif isinstance(p, dict):
            txt = str(p.get("caption") or p.get("text") or "").strip()
        else:
            txt = ""
        if txt:
            captions.append(txt)

    if not captions:
        raise ValueError("Nessuna caption non vuota trovata in posts-json.")

    n = len(captions)
    hooks: List[str] = []
    caption_lens: List[int] = []
    para_counts: List[int] = []
    airy_count = 0
    emoji_counter: Counter[str] = Counter()
    emoji_per_post: List[int] = []
    tag_post_freq: Counter[str] = Counter()
    tag_canonical: Dict[str, str] = {}
    tags_per_post: List[int] = []
    ctas: List[str] = []
    first_sg_hits = 0
    first_pl_hits = 0

    for cap in captions:
        caption_lens.append(len(cap))
        if "\n\n" in cap:
            airy_count += 1
        paras = [b.strip() for b in re.split(r"\n\s*\n", cap) if b.strip()]
        para_counts.append(len(paras))

        lines = [ln.strip() for ln in cap.splitlines() if ln.strip()]
        if lines:
            hooks.append(lines[0])

        # Emojis
        ems = _EMOJI_RE.findall(cap)
        emoji_per_post.append(len(ems))
        for e in ems:
            emoji_counter[e] += 1

        # Hashtags (deduplicated per post for presence ratio)
        found_tags = _HASHTAG_RE.findall(cap)
        tags_per_post.append(len(found_tags))
        seen_in_post: set[str] = set()
        for t in found_tags:
            low = t.lower()
            if low not in tag_canonical:
                tag_canonical[low] = f"#{t}"
            seen_in_post.add(low)
        for low in seen_in_post:
            tag_post_freq[low] += 1

        # CTA lines
        for ln in lines:
            low_ln = ln.lower()
            if not ln.startswith("#") and any(cue in low_ln for cue in _CTA_CUES):
                if ln not in ctas and len(ctas) < 8:
                    ctas.append(ln)

        # Person heuristic (Italian)
        low_cap = cap.lower()
        if re.search(r"\b(io|mio|mia|miei|ho|sono|suono|credo|amo)\b", low_cap):
            first_sg_hits += 1
        if re.search(r"\b(noi|nostro|nostra|abbiamo|siamo|vi|nostri)\b", low_cap):
            first_pl_hits += 1

    hook_lens = [len(h) for h in hooks]
    avg_hook = round(sum(hook_lens) / max(1, len(hook_lens)), 1)
    pct_under_110 = round(100.0 * sum(1 for l in hook_lens if l <= 110) / max(1, len(hook_lens)), 1)

    avg_em = round(sum(emoji_per_post) / n, 2)
    if avg_em < 0.2:
        emoji_policy = "none"
    elif avg_em <= 2.5:
        emoji_policy = "minimal"
    elif avg_em <= 6.0:
        emoji_policy = "moderate"
    else:
        emoji_policy = "frequent"

    # Split hashtags: core (>= 50% presence & >= 2 posts if n >= 2) vs nichePool
    core_tags: List[str] = []
    niche_tags: List[str] = []
    min_core_posts = max(2, int(np.ceil(n * 0.5))) if n >= 2 else 1
    for low, freq in tag_post_freq.most_common():
        canon = tag_canonical[low]
        if freq >= min_core_posts:
            core_tags.append(canon)
        else:
            niche_tags.append(canon)

    person = "prima_persona_plurale" if first_pl_hits > first_sg_hits else "prima_persona_singolare"
    line_style = "arioso_con_righe_vuote" if airy_count >= (n / 2.0) else "compatto"

    non_zero_tags = [c for c in tags_per_post if c > 0]
    ht_min = min(non_zero_tags) if non_zero_tags else 5
    ht_max = max(non_zero_tags) if non_zero_tags else 12
    if ht_max < ht_min:
        ht_max = ht_min

    suggested_voice = {
        "person": person,
        "emojiPolicy": emoji_policy,
        "allowedEmojis": [e for e, _ in emoji_counter.most_common(6)],
        "captionStructure": {
            "hookStyle": f"frase breve entro {min(110, max(60, int(round(avg_hook))))} caratteri",
            "bodyMaxParagraphs": max(2, min(5, int(round(sum(para_counts) / n)))),
            "lineBreakStyle": line_style,
            "ctaExamples": ctas[:4],
        },
        "hashtags": {
            "placement": "end_of_caption",
            "minCount": ht_min,
            "maxCount": max(ht_max, len(core_tags)),
            "coreAlwaysInclude": core_tags,
            "nichePool": niche_tags[:25],
            "allowDynamicTopicTags": True,
        },
    }

    report = {
        "ok": True,
        "handle": handle,
        "bio": bio,
        "postCount": n,
        "avgCaptionChars": round(sum(caption_lens) / n, 1),
        "avgParagraphs": round(sum(para_counts) / n, 1),
        "lineBreakStyle": line_style,
        "hookStats": {
            "avgHookChars": avg_hook,
            "maxHookChars": max(hook_lens) if hook_lens else 0,
            "pctUnder110": pct_under_110,
            "sampleHooks": hooks[:6],
        },
        "emojiStats": {
            "avgPerPost": avg_em,
            "emojiPolicy": emoji_policy,
            "topEmojis": [{"emoji": e, "count": c} for e, c in emoji_counter.most_common(10)],
        },
        "hashtagStats": {
            "avgCount": round(sum(tags_per_post) / n, 1),
            "minCount": ht_min,
            "maxCount": ht_max,
            "coreAlwaysInclude": core_tags,
            "nichePool": niche_tags,
        },
        "ctaExamples": ctas,
        "suggestedSocialVoice": suggested_voice,
    }

    out_target = Path(args.out)
    md_out = Path(args.sample_md_out) if args.sample_md_out else (out_target.parent / "sample_captions.md")
    md_lines = [f"# Sample Captions di Riferimento{f' ({handle})' if handle else ''}", ""]
    if bio:
        md_lines += [f"> **Bio**: {bio}", ""]
    for i, cap in enumerate(captions[:10], start=1):
        md_lines += [f"## Esempio {i}", "", cap, "", "---", ""]
    md_out.parent.mkdir(parents=True, exist_ok=True)
    md_out.write_text("\n".join(md_lines), encoding="utf-8")
    report["sampleCaptionsMd"] = str(md_out.resolve())

    out_p = atomic_write_json(out_target, report)

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Analizzate {n} caption (core tags: {len(core_tags)}, niche: {len(niche_tags)}) -> {out_p}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand 5: font-compare
# ---------------------------------------------------------------------------

def cmd_font_compare(args: argparse.Namespace) -> int:
    crop_path = Path(args.crop_img)
    if not crop_path.is_file():
        raise FileNotFoundError(f"Immagine ritaglio titolo non trovata: {crop_path}")

    user_root = None
    brand_dir = None
    if args.user_root or args.brand:
        try:
            user_root = resolve_user_root(args.user_root)
            if args.brand:
                brand_dir = get_brand_dir(args.brand, user_root)
        except Exception:
            pass

    raw_cands = [c.strip() for c in args.candidates.split(",") if c.strip()]
    if not raw_cands:
        raise ValueError("Specifica almeno un font candidato in --candidates (separati da virgola).")

    resolved_cands: List[Dict[str, Any]] = []
    for raw_ref in raw_cands[:6]:
        ref = raw_ref if ":" in raw_ref else f"system_font:{raw_ref}"
        p = resolve_portable_ref(ref, brand_dir=brand_dir, user_root=user_root)
        resolved_cands.append({"ref": ref, "path": str(p) if p else "", "exists": bool(p and p.is_file())})

    crop_img = Image.open(crop_path).convert("RGB")
    crop_arr = np.asarray(crop_img, dtype=np.float32)
    mean_lum = float(np.mean(0.2126 * crop_arr[:, :, 0] + 0.7152 * crop_arr[:, :, 1] + 0.0722 * crop_arr[:, :, 2]))
    is_dark_bg = mean_lum < 128.0

    board_w = 1400
    pad = 36
    hdr_h = 54
    max_crop_w = board_w - pad * 2
    max_crop_h = 240
    scale = min(max_crop_w / max(1, crop_img.width), max_crop_h / max(1, crop_img.height), 2.5)
    cw = max(80, int(round(crop_img.width * scale)))
    ch = max(40, int(round(crop_img.height * scale)))
    crop_resized = crop_img.resize((cw, ch), Image.Resampling.LANCZOS)

    row_h = 150
    top_sec_h = hdr_h + ch + pad * 2
    total_h = top_sec_h + len(resolved_cands) * (row_h + 16) + pad

    board = Image.new("RGB", (board_w, total_h), (242, 239, 234))
    draw = ImageDraw.Draw(board)
    f_hdr = _load_ui_font(20)
    f_lbl = _load_ui_font(17)

    # Top reference banner
    draw.rectangle([0, 0, board_w, hdr_h], fill=(24, 22, 20))
    draw.text((pad, 16), "RIFERIMENTO REALE (CAMPIONE SOCIAL) — CONFRONTO FONT CANDIDATI", fill=(250, 246, 240), font=f_hdr)
    cx = (board_w - cw) // 2
    cy = hdr_h + pad
    draw.rectangle([cx - 3, cy - 3, cx + cw + 3, cy + ch + 3], outline=(180, 172, 162), width=2)
    board.paste(crop_resized, (cx, cy))

    # Candidate rows
    swatch_bg = (26, 24, 22) if is_dark_bg else (246, 243, 238)
    swatch_fg = (250, 246, 240) if is_dark_bg else (34, 30, 26)
    y_cur = top_sec_h

    for idx, cand in enumerate(resolved_cands, start=1):
        draw.rounded_rectangle([pad, y_cur, board_w - pad, y_cur + row_h], radius=10, fill=swatch_bg, outline=(190, 184, 176), width=1)
        lbl_col = (200, 155, 110) if is_dark_bg else (95, 84, 72)
        status_note = "" if cand["exists"] else "  [FILE NON TROVATO]"
        draw.text((pad + 20, y_cur + 14), f"#{idx}  {cand['ref']}{status_note}", fill=lbl_col, font=f_lbl)

        if cand["exists"]:
            # Fit sample text cleanly inside row width
            font_sz = 56
            while font_sz >= 24:
                try:
                    f_cand = ImageFont.truetype(cand["path"], font_sz)
                except Exception:
                    f_cand = _load_ui_font(font_sz)
                    break
                bb = draw.textbbox((0, 0), args.sample_text, font=f_cand)
                if (bb[2] - bb[0]) <= (board_w - pad * 2 - 48):
                    break
                font_sz -= 4
            bb = draw.textbbox((0, 0), args.sample_text, font=f_cand)
            tw = bb[2] - bb[0]
            th = bb[3] - bb[1]
            tx = (board_w - tw) / 2.0
            ty = y_cur + 42 + (row_h - 46 - th) / 2.0 - bb[1]
            draw.text((tx, ty), args.sample_text, fill=swatch_fg, font=f_cand)
        else:
            draw.text((pad + 20, y_cur + 68), "(Font non disponibile su questa macchina)", fill=(220, 80, 80), font=f_lbl)

        y_cur += row_h + 16

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    board.save(out_p, "PNG")

    payload = {"ok": True, "out": str(out_p.resolve()), "sampleText": args.sample_text, "candidates": resolved_cands}
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Provino confronto font salvato: {out_p}")
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Reverse-Engineering Brand Identity (video, palette, caption, font).")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("download-samples", help="Scarica max 10 video campione via yt-dlp con guardrail anti-ban.")
    p1.add_argument("--urls-file", required=True)
    p1.add_argument("--out-dir", required=True)
    p1.add_argument("--cookies-from-browser", default="")
    p1.add_argument("--max-items", type=int, default=6)
    p1.add_argument("--delay-sec", type=float, default=2.5)
    p1.add_argument("--json", action="store_true", dest="as_json")
    p1.set_defaults(func=cmd_download_samples)

    p2 = sub.add_parser("extract-key-frames", help="Estrae frame chiave, metadati tecnici e foglio di contatto.")
    p2.add_argument("--input-dir", required=True)
    p2.add_argument("--out-dir", required=True)
    p2.add_argument("--json", action="store_true", dest="as_json")
    p2.set_defaults(func=cmd_extract_key_frames)

    p3 = sub.add_parser("analyze-visuals", help="Estrae palette dominante CIE Lab K-means e token brand WCAG-safe.")
    p3.add_argument("--frames-dir", required=True)
    p3.add_argument("--grid-img", default="")
    p3.add_argument("--out", required=True)
    p3.add_argument("--json", action="store_true", dest="as_json")
    p3.set_defaults(func=cmd_analyze_visuals)

    p4 = sub.add_parser("analyze-captions", help="Analizza hook, emoji, CTA, hashtag core/nicchia e genera sample_captions.md.")
    p4.add_argument("--posts-json", required=True)
    p4.add_argument("--out", required=True)
    p4.add_argument("--sample-md-out", default="")
    p4.add_argument("--json", action="store_true", dest="as_json")
    p4.set_defaults(func=cmd_analyze_captions)

    p5 = sub.add_parser("font-compare", help="Genera provino visivo: ritaglio reale in alto + candidati font sotto.")
    p5.add_argument("--crop-img", required=True)
    p5.add_argument("--sample-text", required=True)
    p5.add_argument("--candidates", required=True, help="Lista font separati da virgola (es. AGaramondPro-Italic.otf,...).")
    p5.add_argument("--out", required=True)
    p5.add_argument("--user-root", default=None)
    p5.add_argument("--brand", default=None)
    p5.add_argument("--json", action="store_true", dest="as_json")
    p5.set_defaults(func=cmd_font_compare)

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
