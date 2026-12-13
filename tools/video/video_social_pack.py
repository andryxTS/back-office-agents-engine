"""Social Packaging engine for tools/video/.

Subcommands:
    extract-chapters   Convert EDL markers/segments into YouTube chapters compensating deletedSegments.
    validate-pack      Validate draft social pack against Brand socialVoice rules & hashtag bounds.
    export-pack        Export validated social pack to ready-to-copy _SOCIAL_PACK.md and .json.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._brand_store import (  # noqa: E402
    SCHEMA_VERSION,
    atomic_write_json,
    load_effective_profile,
    resolve_user_root,
)
from tools.video._common import add_brand_args, ensure_utf8_stdout  # noqa: E402

_TECH_MARKER_TOKENS = ("fade-in", "fade in", "fade-out", "fade out", "copertina", "istantanea", "cover")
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


# ---------------------------------------------------------------------------
# Chapters Extraction (with deletedSegments compensation)
# ---------------------------------------------------------------------------

def _fmt_chapter_ts(sec: float, use_hours: bool = False) -> str:
    s = max(0, int(round(sec)))
    h = s // 3600
    m = (s % 3600) // 60
    rem = s % 60
    if use_hours or h > 0:
        return f"{h:02d}:{m:02d}:{rem:02d}"
    return f"{m:02d}:{rem:02d}"


def _map_source_to_net_time(source_sec: float, kept_segments: List[Dict[str, Any]]) -> Optional[float]:
    """Map a source-timeline timestamp onto the net post-cut timeline.

    Returns None if source_sec falls inside a deleted segment or outside keptSegments.
    """
    if not kept_segments:
        return max(0.0, source_sec)

    cum_net = 0.0
    for seg in sorted(kept_segments, key=lambda s: float(s.get("startSec", 0.0))):
        st = float(seg.get("startSec", 0.0))
        en = float(seg.get("endSec", st))
        dur = float(seg.get("durationSec", max(0.0, en - st)))
        if st - 0.02 <= source_sec <= en + 0.02:
            offset = max(0.0, min(dur, source_sec - st))
            return round(cum_net + offset, 3)
        cum_net += dur
    return None


def _resolve_optional_user_root(cli_user_root: Optional[str], brand_id: Optional[str]) -> Optional[Path]:
    """Resolve user_root strictly when --brand or --user-root is given; gracefully otherwise."""
    if cli_user_root or brand_id:
        return resolve_user_root(cli_user_root)
    try:
        return resolve_user_root(None)
    except (RuntimeError, FileNotFoundError):
        return None


def _seg_duration(seg: Dict[str, Any]) -> float:
    if "durationSec" in seg and seg["durationSec"] is not None:
        return max(0.0, float(seg["durationSec"]))
    return max(0.0, float(seg.get("endSec", 0.0)) - float(seg.get("startSec", 0.0)))


def extract_chapters_from_edl(edl: Dict[str, Any], include_all_markers: bool = False) -> Dict[str, Any]:
    kept = sorted(edl.get("keptSegments") or [], key=lambda s: float(s.get("startSec", 0.0)))
    markers = edl.get("markers") or []
    net_dur = float(edl.get("netDurationSec") or sum(_seg_duration(s) for s in kept))
    use_hours = net_dur >= 3600.0

    explicit_chapters: List[Dict[str, Any]] = []
    fallback_markers: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []

    for idx, mk in enumerate(markers, start=1):
        mk_id = str(mk.get("id") or f"M{idx}")
        raw_lbl = str(mk.get("label") or mk.get("text") or "").strip()
        role = str(mk.get("role") or "").strip().lower()
        t_src = max(0.0, float(mk.get("timeSec", mk.get("startSec", 0.0))))

        is_chapter_prefix = raw_lbl.upper().startswith("[CHAPTER]")
        clean_lbl = raw_lbl[len("[CHAPTER]"):].strip() if is_chapter_prefix else raw_lbl
        # Strip other optional bracket prefixes for fallback display
        clean_lbl = re.sub(r"^\[[A-Za-z0-9_-]+\]\s*", "", clean_lbl).strip()
        if not clean_lbl:
            continue

        is_chapter = role == "chapter" or is_chapter_prefix
        is_tech = any(tok in clean_lbl.lower() for tok in _TECH_MARKER_TOKENS)
        if not is_chapter and is_tech:
            continue

        net_t = _map_source_to_net_time(t_src, kept)
        if net_t is None:
            dropped.append({"id": mk_id, "sourceTimeSec": t_src, "label": clean_lbl, "reason": "in_deleted_segment"})
            continue

        entry = {"id": mk_id, "sourceTimeSec": round(t_src, 3), "netTimeSec": net_t, "title": clean_lbl}
        if is_chapter:
            explicit_chapters.append(entry)
        else:
            fallback_markers.append(entry)

    chosen = explicit_chapters if (explicit_chapters and not include_all_markers) else (explicit_chapters + fallback_markers)

    # Fallback to keptSegments if no markers produced chapters and >= 2 segments exist
    if not chosen and len(kept) >= 2:
        cum = 0.0
        for i, seg in enumerate(kept, start=1):
            chosen.append(
                {
                    "id": f"SEG{i}",
                    "sourceTimeSec": round(float(seg.get("startSec", 0.0)), 3),
                    "netTimeSec": round(cum, 3),
                    "title": f"Parte {i}",
                }
            )
            cum += _seg_duration(seg)

    chosen.sort(key=lambda c: c["netTimeSec"])

    # Deduplicate identical formatted timestamps & enforce YouTube 00:00 start rule
    final_chapters: List[Dict[str, Any]] = []
    seen_ts: set[str] = set()
    if chosen and chosen[0]["netTimeSec"] > 0.5:
        ts0 = _fmt_chapter_ts(0.0, use_hours=use_hours)
        final_chapters.append({"timestamp": ts0, "netTimeSec": 0.0, "title": "Introduzione", "synthetic": True})
        seen_ts.add(ts0)

    for ch in chosen:
        ts = _fmt_chapter_ts(ch["netTimeSec"], use_hours=use_hours)
        if ts in seen_ts:
            continue
        seen_ts.add(ts)
        final_chapters.append(
            {
                "timestamp": ts,
                "netTimeSec": ch["netTimeSec"],
                "sourceTimeSec": ch["sourceTimeSec"],
                "title": ch["title"],
            }
        )

    yt_lines = [f"{c['timestamp']} {c['title']}" for c in final_chapters]
    return {
        "ok": True,
        "chaptersCount": len(final_chapters),
        "chapters": final_chapters,
        "droppedMarkers": dropped,
        "youtubeText": "\n".join(yt_lines),
    }


def cmd_extract_chapters(args: argparse.Namespace) -> int:
    edl = json.loads(Path(args.edl).read_text(encoding="utf-8-sig"))
    res = extract_chapters_from_edl(edl, include_all_markers=args.include_all_markers)
    if args.as_json or args.output_format == "json":
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(res["youtubeText"] if res["youtubeText"] else "(Nessun capitolo estratto)")
    return 0


# ---------------------------------------------------------------------------
# Pack Validation
# ---------------------------------------------------------------------------

def _normalize_hashtags(raw_tags: List[str]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for t in raw_tags or []:
        s = str(t or "").strip()
        if not s:
            continue
        clean = re.sub(r"\s+", "", s).lstrip("#")
        if not clean:
            continue
        tag = f"#{clean}"
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            out.append(tag)
    return out


def validate_social_pack(pack: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    sv = profile.get("socialVoice") or {}
    ht_rules = sv.get("hashtags") or {}
    forbidden = [str(w).strip() for w in (sv.get("forbiddenWordsOrCliches") or []) if str(w).strip()]
    emoji_policy = str(sv.get("emojiPolicy") or "minimal").lower()
    platform = str((profile.get("_meta") or {}).get("platform") or "instagram_reel")

    errors: List[str] = []
    warnings: List[str] = []

    # Collect all text blocks for forbidden-word & emoji scanning
    text_blocks: List[Tuple[str, str]] = []
    captions = pack.get("captions") or []
    for idx, cap in enumerate(captions, start=1):
        txt = str(cap.get("text") if isinstance(cap, dict) else cap or "").strip()
        label = str(cap.get("style") or f"caption_{idx}") if isinstance(cap, dict) else f"caption_{idx}"
        if txt:
            text_blocks.append((label, txt))
            first_line = next((ln.strip() for ln in txt.splitlines() if ln.strip()), "")
            if len(first_line) > 110:
                warnings.append(f"Hook di '{label}' supera 110 caratteri ({len(first_line)} char).")

    yt_titles = [str(t).strip() for t in (pack.get("youtubeTitles") or []) if str(t).strip()]
    for idx, t in enumerate(yt_titles, start=1):
        text_blocks.append((f"youtube_title_{idx}", t))
        if len(t) > 100:
            errors.append(f"Titolo YouTube #{idx} supera il limite rigido di 100 caratteri ({len(t)}).")
        elif len(t) > 65:
            warnings.append(f"Titolo YouTube #{idx} supera i 65 caratteri consigliati ({len(t)}).")

    yt_desc = str(pack.get("youtubeDescription") or "").strip()
    if yt_desc:
        text_blocks.append(("youtube_description", yt_desc))

    # Forbidden words / cliches
    for blk_name, txt in text_blocks:
        low_txt = txt.lower()
        for bad in forbidden:
            if bad.lower() in low_txt:
                errors.append(f"Espressione vietata dal Brand trovata in '{blk_name}': {bad!r}.")
        if emoji_policy == "none" and _EMOJI_RE.search(txt):
            warnings.append(f"Emoji rilevata in '{blk_name}' ma emojiPolicy del Brand e 'none'.")

    # Hashtags check (relevant for social platforms; optional on YouTube where youtubeTags are used)
    norm_tags = _normalize_hashtags(pack.get("hashtags") or [])
    is_youtube = platform in ("youtube_video", "youtube_short")
    min_c = int(ht_rules.get("minCount", 0))
    max_c = int(ht_rules.get("maxCount", 30))
    core_required = _normalize_hashtags(ht_rules.get("coreAlwaysInclude") or [])

    if not is_youtube:
        if len(norm_tags) < min_c:
            errors.append(f"Hashtag insufficienti: {len(norm_tags)} < minCount ({min_c}).")
        if len(norm_tags) > max_c:
            errors.append(f"Troppi hashtag: {len(norm_tags)} > maxCount ({max_c}).")
        norm_lower = {t.lower() for t in norm_tags}
        missing_core = [c for c in core_required if c.lower() not in norm_lower]
        if missing_core:
            errors.append(f"Hashtag core obbligatori mancanti: {', '.join(missing_core)}.")
    elif platform == "youtube_short" and norm_tags and len(norm_tags) > max_c:
        errors.append(f"Troppi hashtag: {len(norm_tags)} > maxCount ({max_c}).")

    return {
        "ok": len(errors) == 0,
        "valid": len(errors) == 0,
        "platform": platform,
        "errors": errors,
        "warnings": warnings,
        "normalizedHashtags": norm_tags,
        "metrics": {
            "captionsCount": len(captions),
            "youtubeTitlesCount": len(yt_titles),
            "hashtagsCount": len(norm_tags),
        },
    }


def cmd_validate_pack(args: argparse.Namespace) -> int:
    user_root = _resolve_optional_user_root(args.user_root, args.brand)
    profile = load_effective_profile(args.brand, args.format_id, user_root=user_root)
    pack = json.loads(Path(args.pack_json).read_text(encoding="utf-8-sig"))
    res = validate_social_pack(pack, profile)
    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res["valid"]:
            print(f"[OK] Social pack valido (warning: {len(res['warnings'])}).")
        else:
            print("[ERRORE] Social pack non valido:\n- " + "\n- ".join(res["errors"]), file=sys.stderr)
    return 0 if res["valid"] else 1


# ---------------------------------------------------------------------------
# Export Pack (.md + .json)
# ---------------------------------------------------------------------------

def _render_pack_markdown(
    pack: Dict[str, Any],
    profile: Dict[str, Any],
    validation: Dict[str, Any],
    chapters_res: Optional[Dict[str, Any]],
) -> str:
    meta = profile.get("_meta") or {}
    platform = str(meta.get("platform") or "instagram_reel")
    brand_name = str(profile.get("displayName") or meta.get("brandId") or "Senza Brand")
    fmt_id = str(meta.get("formatId") or "")
    sv = profile.get("socialVoice") or {}
    yt_meta = sv.get("youtubeMeta") or {}

    lines: List[str] = [
        f"# Social Pack — {brand_name}",
        "",
        f"- **Brand**: `{meta.get('brandId') or 'rapido'}` ({brand_name})",
        f"- **Format / Piattaforma**: `{fmt_id}` (`{platform}`)",
    ]
    if pack.get("videoFile"):
        lines.append(f"- **Video**: `{pack['videoFile']}`")
    if pack.get("coverFile"):
        lines.append(f"- **Copertina**: `{pack['coverFile']}`")
    lines.append("")

    if platform in ("youtube_video", "youtube_short"):
        lines += ["## Proposte Titolo YouTube", ""]
        for i, title in enumerate(pack.get("youtubeTitles") or [], start=1):
            t_str = str(title).strip()
            lines.append(f"{i}. **{t_str}** *({len(t_str)} caratteri)*")
        lines.append("")

        lines += ["## Descrizione Completa (Pronta da Copiare)", "", "````text"]
        desc_parts: List[str] = []
        if pack.get("youtubeDescription"):
            desc_parts.append(str(pack["youtubeDescription"]).strip())
        if chapters_res and chapters_res.get("youtubeText"):
            desc_parts.append("Capitoli:\n" + chapters_res["youtubeText"])
        footer = str(yt_meta.get("defaultDescriptionFooter") or "").strip()
        if footer:
            desc_parts.append(footer)
        lines.append("\n\n".join(desc_parts))
        lines += ["````", ""]

        tags = pack.get("youtubeTags") or [t.lstrip("#") for t in validation.get("normalizedHashtags") or []]
        if tags:
            lines += ["## Tag / Keyword YouTube", "", "````text", ", ".join(tags), "````", ""]

        if pack.get("thumbnailBrief"):
            lines += ["## Brief Thumbnail", "", str(pack["thumbnailBrief"]).strip(), ""]
    else:
        lines += ["## Varianti Caption (Pronte da Copiare)", ""]
        captions = pack.get("captions") or []
        default_labels = ["Breve / Diretta", "Storytelling", "Coinvolgimento / CTA"]
        for i, cap in enumerate(captions):
            if isinstance(cap, dict):
                lbl = str(cap.get("style") or default_labels[min(i, len(default_labels) - 1)])
                txt = str(cap.get("text") or "").strip()
            else:
                lbl = default_labels[min(i, len(default_labels) - 1)]
                txt = str(cap).strip()
            lines += [f"### Variante {i + 1} — {lbl}", "", "````text", txt, "````", ""]

        norm_tags = validation.get("normalizedHashtags") or []
        if norm_tags:
            lines += ["## Hashtag (Pronti da Copiare)", "", "````text", " ".join(norm_tags), "````", ""]

        if pack.get("altText"):
            lines += ["## Alt-Text SEO / Accessibilità", "", str(pack["altText"]).strip(), ""]

        if pack.get("publishingNotes"):
            lines += ["## Note Pubblicazione", "", str(pack["publishingNotes"]).strip(), ""]

    if validation.get("warnings"):
        lines += ["---", "", "### Avvisi di Revisione", ""]
        for w in validation["warnings"]:
            lines.append(f"- {w}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def cmd_export_pack(args: argparse.Namespace) -> int:
    user_root = _resolve_optional_user_root(args.user_root, args.brand)
    profile = load_effective_profile(args.brand, args.format_id, user_root=user_root)
    pack = json.loads(Path(args.pack_json).read_text(encoding="utf-8-sig"))
    validation = validate_social_pack(pack, profile)

    chapters_res: Optional[Dict[str, Any]] = None
    if args.edl:
        edl = json.loads(Path(args.edl).read_text(encoding="utf-8-sig"))
        chapters_res = extract_chapters_from_edl(edl)
    elif pack.get("chapters"):
        yt_txt = "\n".join(f"{c['timestamp']} {c['title']}" for c in pack["chapters"] if isinstance(c, dict))
        chapters_res = {"ok": True, "chapters": pack["chapters"], "youtubeText": yt_txt}

    md_text = _render_pack_markdown(pack, profile, validation, chapters_res)
    out_md = Path(args.out_md)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md_text, encoding="utf-8")

    exported_json = {
        "schemaVersion": SCHEMA_VERSION,
        "brandId": args.brand,
        "formatId": (profile.get("_meta") or {}).get("formatId"),
        "platform": (profile.get("_meta") or {}).get("platform"),
        "pack": {**pack, "hashtags": validation["normalizedHashtags"]},
        "chapters": chapters_res.get("chapters") if chapters_res else [],
        "validation": validation,
        "outMd": str(out_md.resolve()),
    }
    out_json = atomic_write_json(Path(args.out_json), exported_json)

    payload = {
        "ok": True,
        "valid": validation["valid"],
        "outMd": str(out_md.resolve()),
        "outJson": str(out_json.resolve()),
        "errorsCount": len(validation["errors"]),
        "warningsCount": len(validation["warnings"]),
    }
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] Social Pack esportato: {out_md} (JSON: {out_json})")
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Social Packaging Engine (Capitoli YouTube, Validazione e Export Pack).")
    sub = p.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("extract-chapters", help="Estrae capitoli YouTube da EDL compensando gli spezzoni eliminati.")
    p1.add_argument("--edl", required=True, help="Percorso file *_edl.json.")
    p1.add_argument("--format", dest="output_format", choices=["youtube", "json"], default="youtube")
    p1.add_argument("--include-all-markers", action="store_true")
    p1.add_argument("--json", action="store_true", dest="as_json")
    p1.set_defaults(func=cmd_extract_chapters)

    p2 = sub.add_parser("validate-pack", help="Valida bozza social pack rispetto alle regole del Brand.")
    add_brand_args(p2)
    p2.add_argument("--pack-json", required=True)
    p2.add_argument("--json", action="store_true", dest="as_json")
    p2.set_defaults(func=cmd_validate_pack)

    p3 = sub.add_parser("export-pack", help="Esporta Social Pack in Markdown pronto al copia-incolla + JSON.")
    add_brand_args(p3)
    p3.add_argument("--pack-json", required=True)
    p3.add_argument("--edl", default="", help="Opzionale: EDL per estrarre capitoli YouTube automaticamente.")
    p3.add_argument("--out-md", required=True)
    p3.add_argument("--out-json", required=True)
    p3.add_argument("--json", action="store_true", dest="as_json")
    p3.set_defaults(func=cmd_export_pack)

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
