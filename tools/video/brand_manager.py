"""CLI manager for Multi-Brand Identity & Custom Video Formats (<USER_ROOT>/video/).

Subcommands:
    init-workspace   Auto-scaffold <USER_ROOT>/video/ idempotently.
    list             List user brands, custom formats, system formats, and archetypes.
    show             Show raw brand.json or 3-level merged effective profile (--effective).
    create           Create a new brand from an archetype and/or JSON file.
    update           Deep-merge a JSON patch into an existing brand with automatic backup.
    validate         Validate brand schema, portable refs, fonts, assets, and WCAG contrast.
    migrate          Upgrade brand.json to current schemaVersion with automatic backup.
    list-fonts       List usable editorial fonts (excluding banned UI fonts) with portable refs.
    register-format  Register or update a custom format in <USER_ROOT>/video/custom_formats.json.
    add-reference    Copy a reference image or captions markdown into <brand>/references/.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.video._brand_store import (  # noqa: E402
    BRAND_SLUG_RE,
    SCHEMA_VERSION,
    atomic_write_json,
    backup_brand_json,
    deep_merge,
    default_brand_skeleton,
    ensure_brand_dirs,
    ensure_user_video_workspace,
    get_brand_dir,
    list_available_fonts,
    load_brand,
    load_brand_archetypes,
    load_custom_formats,
    load_effective_profile,
    load_system_formats,
    load_user_video_config,
    resolve_format_chain,
    resolve_user_root,
    sync_registry,
    validate_brand_data,
)
from tools.video._common import ensure_utf8_stdout  # noqa: E402

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_TEXT_EXTS = {".md", ".txt"}


def _load_json_arg(raw: str) -> Dict[str, Any]:
    s = raw.strip()
    p = Path(s)
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    else:
        data = json.loads(s)
    if not isinstance(data, dict):
        raise ValueError("Il payload JSON deve essere un oggetto.")
    return data


def _emit(payload: Dict[str, Any], as_json: bool, human_text: str) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(human_text)


def cmd_init_workspace(args: argparse.Namespace) -> int:
    allow_create = bool(args.user_root)
    user_root = resolve_user_root(args.user_root, allow_create=allow_create)
    video_dir = ensure_user_video_workspace(user_root)
    registry = sync_registry(user_root)
    payload = {
        "ok": True,
        "userRoot": str(user_root),
        "videoDir": str(video_dir),
        "brandsCount": len(registry.get("brands") or {}),
    }
    _emit(payload, args.as_json, f"[OK] Workspace video inizializzato: {video_dir}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    user_root = resolve_user_root(args.user_root)
    ensure_user_video_workspace(user_root)
    registry = sync_registry(user_root)
    cfg = load_user_video_config(user_root)
    custom_fmts = load_custom_formats(user_root).get("formats") or {}
    sys_fmts = load_system_formats().get("formats") or {}
    archetypes = load_brand_archetypes().get("archetypes") or {}

    payload = {
        "ok": True,
        "userRoot": str(user_root),
        "defaultBrandId": cfg.get("defaultBrandId"),
        "defaultFormatId": cfg.get("defaultFormatId"),
        "brands": list((registry.get("brands") or {}).values()),
        "customFormats": sorted(custom_fmts.keys()),
        "systemFormats": sorted(sys_fmts.keys()),
        "archetypes": [
            {"id": aid, "label": a.get("label", aid), "summary": a.get("summary", "")}
            for aid, a in archetypes.items()
        ],
    }
    lines = [
        f"User Root: {user_root}",
        f"Default Brand: {cfg.get('defaultBrandId') or '(nessuno)'} | Default Format: {cfg.get('defaultFormatId')}",
        f"Brand ({len(payload['brands'])}): " + (
            ", ".join(f"{b['brandId']} ({b['displayName']})" for b in payload["brands"]) or "(nessuno)"
        ),
        f"Format Custom ({len(payload['customFormats'])}): " + (", ".join(payload["customFormats"]) or "(nessuno)"),
        f"Format Sistema ({len(payload['systemFormats'])}): " + ", ".join(payload["systemFormats"]),
        f"Archetipi ({len(payload['archetypes'])}): " + ", ".join(a["id"] for a in payload["archetypes"]),
    ]
    _emit(payload, args.as_json, "\n".join(lines))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    user_root = resolve_user_root(args.user_root)
    if args.effective:
        data = load_effective_profile(
            brand_id=args.brand,
            format_id=args.format_id,
            user_root=user_root,
        )
    else:
        data, _brand_dir = load_brand(args.brand, user_root)
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    brand_id = args.brand.strip()
    if not BRAND_SLUG_RE.match(brand_id):
        raise ValueError(f"Slug brand non valido: {brand_id!r}")

    user_root = resolve_user_root(args.user_root)
    ensure_user_video_workspace(user_root)
    brand_dir = get_brand_dir(brand_id, user_root)
    b_path = brand_dir / "brand.json"
    if b_path.is_file():
        raise FileExistsError(f"Il brand '{brand_id}' esiste gia in {b_path}. Usa 'update' per modificarlo.")

    archetypes = load_brand_archetypes().get("archetypes") or {}
    arch_id = args.from_archetype or "editorial_warm"
    if arch_id not in archetypes:
        raise ValueError(f"Archetipo sconosciuto: {arch_id!r}. Disponibili: {', '.join(sorted(archetypes.keys()))}")

    brand_data = copy.deepcopy(archetypes[arch_id]["brand"])
    brand_data["schemaVersion"] = SCHEMA_VERSION
    brand_data["brandId"] = brand_id
    brand_data["displayName"] = args.display_name or brand_id

    if args.json_file:
        overlay = _load_json_arg(args.json_file)
        brand_data = deep_merge(brand_data, overlay)
        brand_data["brandId"] = brand_id
        brand_data["schemaVersion"] = SCHEMA_VERSION

    existed_before = brand_dir.exists()
    ensure_brand_dirs(brand_dir)
    val = validate_brand_data(brand_data, brand_dir=brand_dir, user_root=user_root)
    if not val["valid"]:
        if not existed_before:
            shutil.rmtree(brand_dir, ignore_errors=True)
        payload = {"ok": False, "brandId": brand_id, "validation": val}
        _emit(payload, args.as_json, "Errore validazione brand:\n- " + "\n- ".join(val["errors"]))
        return 1

    atomic_write_json(b_path, brand_data)
    sync_registry(user_root)

    if args.set_default:
        cfg = load_user_video_config(user_root)
        cfg["defaultBrandId"] = brand_id
        atomic_write_json(user_root / "video" / "config.json", cfg)

    payload = {
        "ok": True,
        "brandId": brand_id,
        "archetype": arch_id,
        "brandPath": str(b_path),
        "validation": val,
    }
    _emit(payload, args.as_json, f"[OK] Brand '{brand_id}' creato ({arch_id}) -> {b_path}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    user_root = resolve_user_root(args.user_root)
    brand_data, brand_dir = load_brand(args.brand, user_root)
    patch = _load_json_arg(args.patch_json)
    merged = deep_merge(brand_data, patch)
    merged["brandId"] = brand_data["brandId"]
    merged["schemaVersion"] = SCHEMA_VERSION

    val = validate_brand_data(merged, brand_dir=brand_dir, user_root=user_root)
    if not val["valid"]:
        payload = {"ok": False, "brandId": args.brand, "validation": val}
        _emit(payload, args.as_json, "Aggiornamento rifiutato (validazione fallita):\n- " + "\n- ".join(val["errors"]))
        return 1

    backup_path = backup_brand_json(brand_dir, reason="update")
    atomic_write_json(brand_dir / "brand.json", merged)
    sync_registry(user_root)

    payload = {
        "ok": True,
        "brandId": args.brand,
        "brandPath": str(brand_dir / "brand.json"),
        "backupPath": str(backup_path),
        "validation": val,
    }
    _emit(payload, args.as_json, f"[OK] Brand '{args.brand}' aggiornato (backup: {backup_path.name})")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    user_root = resolve_user_root(args.user_root)
    brand_data, brand_dir = load_brand(args.brand, user_root)
    val = validate_brand_data(brand_data, brand_dir=brand_dir, user_root=user_root)
    payload = {"ok": val["valid"], "brandId": args.brand, **val}
    if val["valid"]:
        msg = f"[OK] Brand '{args.brand}' valido (warning: {len(val['warnings'])})."
    else:
        msg = f"[ERRORE] Brand '{args.brand}' non valido:\n- " + "\n- ".join(val["errors"])
    _emit(payload, args.as_json, msg)
    return 0 if val["valid"] else 1


def cmd_migrate(args: argparse.Namespace) -> int:
    user_root = resolve_user_root(args.user_root)
    ensure_user_video_workspace(user_root)
    registry = sync_registry(user_root)

    if args.all:
        targets = sorted((registry.get("brands") or {}).keys())
    elif args.brand:
        targets = [args.brand]
    else:
        raise ValueError("Specifica --brand <slug> oppure --all.")

    migrated = []
    for bid in targets:
        brand_dir = get_brand_dir(bid, user_root)
        b_path = brand_dir / "brand.json"
        if not b_path.is_file():
            if args.brand and not args.all:
                raise FileNotFoundError(f"Brand '{bid}' non trovato in {b_path}")
            continue
        raw = json.loads(b_path.read_text(encoding="utf-8-sig"))
        skeleton = default_brand_skeleton(brand_id=bid, display_name=str(raw.get("displayName") or bid))
        upgraded = deep_merge(skeleton, raw)
        upgraded["brandId"] = bid
        upgraded["schemaVersion"] = SCHEMA_VERSION

        changed = upgraded != raw
        backup_path = None
        if changed:
            backup_path = str(backup_brand_json(brand_dir, reason="migrate"))
            atomic_write_json(b_path, upgraded)
        migrated.append(
            {
                "brandId": bid,
                "changed": changed,
                "schemaVersion": SCHEMA_VERSION,
                "backupPath": backup_path,
            }
        )

    sync_registry(user_root)
    payload = {"ok": True, "schemaVersion": SCHEMA_VERSION, "results": migrated}
    _emit(payload, args.as_json, f"[OK] Migrazione completata su {len(migrated)} brand.")
    return 0


def cmd_list_fonts(args: argparse.Namespace) -> int:
    user_root = None
    try:
        user_root = resolve_user_root(args.user_root)
    except Exception:
        if args.user_root:
            raise
    fonts = list_available_fonts(user_root=user_root, brand_id=args.brand, category=args.category)
    payload = {"ok": True, "category": args.category, "count": len(fonts), "fonts": fonts}
    lines = [f"Font editoriali disponibili ({args.category}): {len(fonts)}"]
    for f in fonts[:40]:
        lines.append(f"  - {f['fontRef']}  [{f['category']}] ({f['source']})")
    if len(fonts) > 40:
        lines.append(f"  ... (+{len(fonts) - 40} altri; usa --json per l'elenco completo)")
    _emit(payload, args.as_json, "\n".join(lines))
    return 0


def cmd_register_format(args: argparse.Namespace) -> int:
    fid = args.format_id.strip()
    if not BRAND_SLUG_RE.match(fid):
        raise ValueError(f"format-id non valido: {fid!r}")

    user_root = resolve_user_root(args.user_root)
    video_dir = ensure_user_video_workspace(user_root)
    sys_fmts = load_system_formats().get("formats") or {}
    cf_doc = load_custom_formats(user_root)
    custom_fmts = dict(cf_doc.get("formats") or {})

    if args.extends not in sys_fmts and args.extends not in custom_fmts:
        raise ValueError(f"Format base --extends non trovato: {args.extends!r}")

    extra: Dict[str, Any] = {}
    if args.json_file:
        extra = deep_merge(extra, _load_json_arg(args.json_file))
    if args.patch_json:
        extra = deep_merge(extra, _load_json_arg(args.patch_json))

    entry = deep_merge({"extends": args.extends}, extra)
    entry["extends"] = args.extends
    if args.display_name:
        entry["displayName"] = args.display_name

    custom_fmts[fid] = entry
    # Validate chain (catches cycles immediately)
    resolved = resolve_format_chain(fid, system_formats=sys_fmts, custom_formats=custom_fmts)

    cf_doc["schemaVersion"] = SCHEMA_VERSION
    cf_doc["formats"] = custom_fmts
    out_path = atomic_write_json(video_dir / "custom_formats.json", cf_doc)

    payload = {
        "ok": True,
        "formatId": fid,
        "extends": args.extends,
        "customFormatsPath": str(out_path),
        "resolvedFormat": resolved,
    }
    _emit(payload, args.as_json, f"[OK] Format custom '{fid}' (extends {args.extends}) salvato in {out_path}")
    return 0


def cmd_add_reference(args: argparse.Namespace) -> int:
    user_root = resolve_user_root(args.user_root)
    _brand_data, brand_dir = load_brand(args.brand, user_root)
    ensure_brand_dirs(brand_dir)

    src = Path(args.file).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"File riferimento non trovato: {src}")

    ext = src.suffix.lower()
    kind = args.kind
    if kind in ("grid", "style_tile", "approved_frame") and ext not in _IMAGE_EXTS:
        raise ValueError(f"Per --kind {kind} e richiesta un'immagine ({', '.join(sorted(_IMAGE_EXTS))}), trovato {ext!r}")
    if kind == "captions" and ext not in _TEXT_EXTS:
        raise ValueError(f"Per --kind captions e richiesto un file .md o .txt, trovato {ext!r}")

    ref_dir = brand_dir / "references"
    if kind == "grid":
        dst = ref_dir / f"profile_grid{ext}"
    elif kind == "style_tile":
        dst = ref_dir / f"style_tile_approved{ext}"
    elif kind == "captions":
        dst = ref_dir / "sample_captions.md"
    else:
        clean_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", src.stem).strip("_") or "frame"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        dst = ref_dir / "approved_frames" / f"{ts}_{clean_stem}{ext}"

    shutil.copy2(src, dst)
    payload = {"ok": True, "brandId": args.brand, "kind": kind, "savedPath": str(dst)}
    _emit(payload, args.as_json, f"[OK] Riferimento '{kind}' salvato in {dst}")
    return 0


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--user-root", default=None, help="Override cartella utente <USER_ROOT>.")
    p.add_argument("--json", action="store_true", dest="as_json", help="Output JSON strutturato.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Gestione Multi-Brand Identity e Format Video (<USER_ROOT>/video/).")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init-workspace", help="Auto-scaffold idempotente di <USER_ROOT>/video/.")
    _add_common_flags(p_init)
    p_init.set_defaults(func=cmd_init_workspace)

    p_list = sub.add_parser("list", help="Elenca brand utente, format custom, format di sistema e archetipi.")
    _add_common_flags(p_list)
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="Mostra brand.json o il profilo effettivo post-merge.")
    p_show.add_argument("--brand", required=True, help="Slug del brand.")
    p_show.add_argument("--format", dest="format_id", default=None, help="Format da applicare con --effective.")
    p_show.add_argument("--effective", action="store_true", help="Mostra il profilo effettivo post-merge a 3 livelli.")
    _add_common_flags(p_show)
    p_show.set_defaults(func=cmd_show)

    p_create = sub.add_parser("create", help="Crea un nuovo brand da archetipo e/o JSON.")
    p_create.add_argument("--brand", required=True, help="Slug univoco del brand (es. ig_studio_pro).")
    p_create.add_argument("--from-archetype", default="editorial_warm", help="Archetipo base (default: editorial_warm).")
    p_create.add_argument("--display-name", default="", help="Nome leggibile del brand.")
    p_create.add_argument("--json-file", default="", help="File JSON o stringa JSON di override.")
    p_create.add_argument("--set-default", action="store_true", help="Imposta questo brand come defaultBrandId utente.")
    _add_common_flags(p_create)
    p_create.set_defaults(func=cmd_create)

    p_upd = sub.add_parser("update", help="Aggiorna un brand con backup automatico in brand_history/.")
    p_upd.add_argument("--brand", required=True, help="Slug del brand.")
    p_upd.add_argument("--patch-json", required=True, help="Percorso file JSON o stringa JSON di patch.")
    _add_common_flags(p_upd)
    p_upd.set_defaults(func=cmd_update)

    p_val = sub.add_parser("validate", help="Valida schema, font, asset e contrasti WCAG del brand.")
    p_val.add_argument("--brand", required=True, help="Slug del brand.")
    _add_common_flags(p_val)
    p_val.set_defaults(func=cmd_validate)

    p_mig = sub.add_parser("migrate", help="Aggiorna brand.json alla schemaVersion corrente con backup.")
    p_mig.add_argument("--brand", default="", help="Slug di un singolo brand.")
    p_mig.add_argument("--all", action="store_true", help="Migra tutti i brand presenti.")
    _add_common_flags(p_mig)
    p_mig.set_defaults(func=cmd_migrate)

    p_fonts = sub.add_parser("list-fonts", help="Elenca font editoriali disponibili (esclusi font UI vietati).")
    p_fonts.add_argument("--category", choices=["serif", "sans", "all"], default="all")
    p_fonts.add_argument("--brand", default=None, help="Opzionale: include i font esclusivi del brand.")
    _add_common_flags(p_fonts)
    p_fonts.set_defaults(func=cmd_list_fonts)

    p_reg = sub.add_parser("register-format", help="Salva un format personalizzato in custom_formats.json.")
    p_reg.add_argument("--format-id", required=True, help="ID del format custom (es. ig_reel_danza_master).")
    p_reg.add_argument("--extends", required=True, help="Format base da estendere (es. ig_reel_9x16).")
    p_reg.add_argument("--display-name", default="", help="Nome leggibile del format.")
    p_reg.add_argument("--json-file", default="", help="File JSON con parametri aggiuntivi.")
    p_reg.add_argument("--patch-json", default="", help="Stringa JSON con parametri aggiuntivi.")
    _add_common_flags(p_reg)
    p_reg.set_defaults(func=cmd_register_format)

    p_ref = sub.add_parser("add-reference", help="Copia un file di riferimento dentro <brand>/references/.")
    p_ref.add_argument("--brand", required=True, help="Slug del brand.")
    p_ref.add_argument("--file", required=True, help="Percorso del file sorgente.")
    p_ref.add_argument("--kind", choices=["grid", "style_tile", "approved_frame", "captions"], required=True)
    _add_common_flags(p_ref)
    p_ref.set_defaults(func=cmd_add_reference)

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
