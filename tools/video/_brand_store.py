"""Dual-workspace Brand Identity & Format store for tools/video/.

Handles:
- Deterministic <USER_ROOT> resolution (integrating tools/workspace_paths.py with
  anti-ambiguity and engine-immutability guards)
- Idempotent auto-scaffolding of <USER_ROOT>/video/
- Portable asset/font reference resolution (no absolute paths inside brand.json)
- 3+1 level deterministic profile inheritance:
  Engine System Format -> User Custom Format -> Brand (+ Format Overrides) -> CLI Flags
- Schema validation, WCAG 2.1 contrast checks, and timestamped brand_history backups
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools import workspace_paths as _wp  # noqa: E402

SCHEMA_VERSION = "1.0"
PRESETS_DIR = Path(__file__).resolve().parent / "presets"
BRAND_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

BANNED_UI_FONT_TOKENS = (
    "segoe",
    "arial",
    "calibri",
    "tahoma",
    "comic",
    "impact",
)

_SERIF_HINTS = (
    "garamond",
    "caslon",
    "minion",
    "georgia",
    "trajan",
    "times",
    "playfair",
    "cormorant",
    "serif",
    "baskerville",
    "bodoni",
    "cambria",
    "palatino",
    "davidlibre",
    "constantia",
    "didot",
)

_SANS_HINTS = (
    "myriad",
    "rubik",
    "bahnschrift",
    "orator",
    "inter",
    "montserrat",
    "roboto",
    "sans",
    "verdana",
    "helvetica",
    "futura",
    "avenir",
    "gotham",
    "lato",
    "poppins",
    "source",
    "miriamlibre",
    "trebuchet",
    "candara",
    "corbel",
    "franklin",
)

_FONT_EXTS = {".ttf", ".otf", ".ttc"}
_SIBLING_EXCLUDED_TOKENS = ("boilerplate", "template")


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.expanduser().resolve().relative_to(parent.expanduser().resolve())
        return True
    except ValueError:
        return False


def atomic_write_json(path: Path, data: Any) -> Path:
    """Write JSON atomically via a PID-scoped .tmp file + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_path, target)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
    return target


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Pure recursive dict merge (dicts merge; lists and scalars replace)."""
    result = copy.deepcopy(base)
    for key, val in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(val, dict):
            result[key] = deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def _read_json_file(path: Path) -> Dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError(f"Atteso oggetto JSON in {path}")
    return raw


# ---------------------------------------------------------------------------
# Dual-Workspace <USER_ROOT> resolution
# ---------------------------------------------------------------------------

def resolve_user_root(
    cli_user_root: str | Path | None = None,
    engine_root: Path | None = None,
    allow_create: bool = False,
) -> Path:
    """Resolve <USER_ROOT> deterministically without ever writing inside <ENGINE_ROOT>.

    Priority:
    1. Explicit CLI --user-root
    2. Environment variable BACKOFFICE_USER_DIR (canonical suite) or BO_USER_ROOT (PRD alias)
    3. Local pin file .backoffice_workspace.json inside <ENGINE_ROOT>
    4. Prudent sibling auto-discovery in <ENGINE_ROOT>.parent for `back-office-utente-*`
       (excluding BOILERPLATE/TEMPLATE):
       - exactly 1 match -> selected
       - >1 matches -> raises explicit RuntimeError (never guesses)
       - 0 matches -> checks workspace_paths.get_user_root() if external, else raises RuntimeError
    """
    engine = _wp._resolve_engine(engine_root)

    # 1. Explicit CLI argument
    if cli_user_root is not None and str(cli_user_root).strip():
        cand = Path(str(cli_user_root).strip()).expanduser().resolve()
        if _is_inside(cand, engine):
            raise ValueError(
                f"--user-root non puo puntare dentro l'Engine ({engine}): {cand}"
            )
        if not cand.exists():
            if allow_create:
                cand.mkdir(parents=True, exist_ok=True)
            else:
                raise FileNotFoundError(
                    f"Cartella utente non trovata: {cand} (usa init-workspace o verifica --user-root)."
                )
        elif not cand.is_dir():
            raise NotADirectoryError(f"--user-root non e una directory: {cand}")
        return cand

    # 2. Environment variables
    for env_name in ("BACKOFFICE_USER_DIR", "BO_USER_ROOT"):
        raw_env = os.environ.get(env_name, "").strip()
        if raw_env:
            cand = Path(raw_env).expanduser().resolve()
            if _is_inside(cand, engine):
                raise ValueError(
                    f"Variabile {env_name} non puo puntare dentro l'Engine ({engine}): {cand}"
                )
            if cand.is_dir():
                return cand
            raise FileNotFoundError(f"Directory indicata da {env_name} non trovata: {cand}")

    # 3. Local pin inside engine
    pinned = _wp._read_pin_user_root(engine)
    if pinned is not None and not _is_inside(pinned, engine):
        return pinned.resolve()

    # 4. Prudent sibling auto-discovery
    parent_dir = engine.parent
    candidates: List[Path] = []
    if parent_dir != engine and parent_dir.is_dir():
        try:
            for entry in sorted(parent_dir.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or entry.resolve() == engine:
                    continue
                low = entry.name.lower()
                if not low.startswith("back-office-utente-"):
                    continue
                if any(tok in low for tok in _SIBLING_EXCLUDED_TOKENS):
                    continue
                candidates.append(entry.resolve())
        except OSError:
            candidates = []

    if len(candidates) == 1:
        return candidates[0]

    if len(candidates) > 1:
        listed = ", ".join(p.name for p in candidates)
        raise RuntimeError(
            f"Trovate piu cartelle utente sorelle ({listed}): impossibile scegliere automaticamente. "
            f"Passa --user-root oppure imposta BACKOFFICE_USER_DIR."
        )

    # Fallback check: external repo discovered by workspace_paths (e.g., via .backoffice-user.json)
    wp_root = _wp.get_user_root(engine_root=engine)
    if not _is_inside(wp_root, engine) and wp_root.is_dir():
        return wp_root.resolve()

    raise RuntimeError(
        "Nessuna cartella utente esterna (back-office-utente-<NOME>) trovata. "
        "Passa --user-root oppure imposta BACKOFFICE_USER_DIR (vietato scrivere dati utente dentro l'Engine)."
    )


# ---------------------------------------------------------------------------
# Auto-scaffolding & Registry
# ---------------------------------------------------------------------------

def ensure_user_video_workspace(user_root: Path) -> Path:
    """Idempotently scaffold <USER_ROOT>/video/ without overwriting existing files."""
    video_dir = _wp.get_user_video_dir(user_root=user_root)
    brands_dir = video_dir / "brands"
    fonts_dir = brands_dir / "_fonts"

    video_dir.mkdir(parents=True, exist_ok=True)
    brands_dir.mkdir(parents=True, exist_ok=True)
    fonts_dir.mkdir(parents=True, exist_ok=True)

    config_path = video_dir / "config.json"
    if not config_path.is_file():
        atomic_write_json(
            config_path,
            {
                "schemaVersion": SCHEMA_VERSION,
                "defaultBrandId": None,
                "defaultFormatId": "ig_reel_9x16",
                "preferredMediaDirs": [],
            },
        )

    custom_formats_path = video_dir / "custom_formats.json"
    if not custom_formats_path.is_file():
        atomic_write_json(
            custom_formats_path,
            {
                "schemaVersion": SCHEMA_VERSION,
                "formats": {},
            },
        )

    registry_path = brands_dir / "_registry.json"
    if not registry_path.is_file():
        atomic_write_json(
            registry_path,
            {
                "schemaVersion": SCHEMA_VERSION,
                "updatedAt": _utc_now_iso(),
                "brands": {},
            },
        )

    return video_dir


def ensure_brand_dirs(brand_dir: Path) -> None:
    """Create the canonical subdirectory tree for a brand."""
    for rel in (
        "brand_history",
        "assets",
        "assets/fonts",
        "assets/luts",
        "assets/audio",
        "references",
        "references/approved_frames",
    ):
        (brand_dir / rel).mkdir(parents=True, exist_ok=True)


def get_brand_dir(brand_id: str, user_root: Path) -> Path:
    if not BRAND_SLUG_RE.match(brand_id):
        raise ValueError(
            f"Slug brand non valido: {brand_id!r} (ammessi lowercase a-z, 0-9, '-', '_', lunghezza 2-64)."
        )
    return _wp.get_user_video_dir(user_root=user_root) / "brands" / brand_id


def sync_registry(user_root: Path) -> Dict[str, Any]:
    """Scan <USER_ROOT>/video/brands/*/brand.json and atomically update _registry.json."""
    video_dir = ensure_user_video_workspace(user_root)
    brands_dir = video_dir / "brands"
    entries: Dict[str, Any] = {}

    for child in sorted(brands_dir.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith(("_", ".")):
            continue
        b_json = child / "brand.json"
        if not b_json.is_file():
            continue
        try:
            data = _read_json_file(b_json)
        except Exception:
            continue
        bid = str(data.get("brandId") or child.name)
        entries[bid] = {
            "brandId": bid,
            "slug": child.name,
            "displayName": str(data.get("displayName") or bid),
            "defaultFormatId": str(data.get("defaultFormatId") or "ig_reel_9x16"),
            "formats": sorted(list((data.get("formats") or {}).keys())),
            "schemaVersion": str(data.get("schemaVersion") or SCHEMA_VERSION),
        }

    registry = {
        "schemaVersion": SCHEMA_VERSION,
        "updatedAt": _utc_now_iso(),
        "brands": entries,
    }
    atomic_write_json(brands_dir / "_registry.json", registry)
    return registry


# ---------------------------------------------------------------------------
# Engine Presets & User Config Loaders
# ---------------------------------------------------------------------------

def load_safe_zones() -> Dict[str, Any]:
    return _read_json_file(PRESETS_DIR / "safe_zones.json")


def load_system_formats() -> Dict[str, Any]:
    return _read_json_file(PRESETS_DIR / "system_formats.json")


def load_brand_archetypes() -> Dict[str, Any]:
    return _read_json_file(PRESETS_DIR / "brand_archetypes.json")


def load_user_video_config(user_root: Path) -> Dict[str, Any]:
    cfg_path = _wp.get_user_video_dir(user_root=user_root) / "config.json"
    if not cfg_path.is_file():
        return {
            "schemaVersion": SCHEMA_VERSION,
            "defaultBrandId": None,
            "defaultFormatId": "ig_reel_9x16",
            "preferredMediaDirs": [],
        }
    return _read_json_file(cfg_path)


def load_custom_formats(user_root: Path) -> Dict[str, Any]:
    cf_path = _wp.get_user_video_dir(user_root=user_root) / "custom_formats.json"
    if not cf_path.is_file():
        return {"schemaVersion": SCHEMA_VERSION, "formats": {}}
    return _read_json_file(cf_path)


def default_brand_skeleton(brand_id: str, display_name: str = "") -> Dict[str, Any]:
    archetypes = load_brand_archetypes().get("archetypes") or {}
    base = copy.deepcopy(archetypes["editorial_warm"]["brand"])
    base["schemaVersion"] = SCHEMA_VERSION
    base["brandId"] = brand_id
    base["displayName"] = display_name or brand_id
    return base


# ---------------------------------------------------------------------------
# Portable references & Fonts
# ---------------------------------------------------------------------------

def _is_raw_absolute_ref(ref: str) -> bool:
    s = ref.strip()
    if not s:
        return False
    if s.startswith(("user_fonts:", "brand_fonts:", "system_font:")):
        return False
    p = Path(s)
    return p.is_absolute() or bool(p.drive) or s.startswith(("/", "\\"))


def _system_font_dirs() -> List[Path]:
    dirs: List[Path] = []
    if os.name == "nt":
        win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        dirs.append(win_dir / "Fonts")
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app:
            dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    else:
        dirs.extend([Path("/usr/share/fonts"), Path("/Library/Fonts"), Path.home() / ".local" / "share" / "fonts"])
    return [d for d in dirs if d.is_dir()]


def resolve_portable_ref(
    ref: str,
    brand_dir: Path | None = None,
    user_root: Path | None = None,
) -> Optional[Path]:
    """Resolve a portable brand reference to a local Path.

    Supported formats:
    - "" -> None
    - "user_fonts:<rel>" -> <USER_ROOT>/video/brands/_fonts/<rel>
    - "brand_fonts:<rel>" -> <brand_dir>/assets/fonts/<rel>
    - "system_font:<name>" -> searched in OS font dirs (C:\\Windows\\Fonts, etc.)
    - "<rel_path>" -> <brand_dir>/<rel_path> (e.g. "assets/logo_light.png")

    Raises ValueError on raw absolute paths or path traversal.
    """
    s = (ref or "").strip()
    if not s:
        return None
    if _is_raw_absolute_ref(s):
        raise ValueError(f"Percorso assoluto vietato nei riferimenti portabili: {ref!r}")

    if s.startswith("user_fonts:"):
        rel = s[len("user_fonts:"):].strip().replace("\\", "/")
        if not rel or rel in (".", "..") or rel.startswith("/") or Path(rel).is_absolute() or bool(Path(rel).drive):
            raise ValueError(f"Riferimento user_fonts non valido: {ref!r}")
        if user_root is None:
            raise ValueError(f"user_root richiesto per risolvere {ref!r}")
        base = (_wp.get_user_video_dir(user_root=user_root) / "brands" / "_fonts").resolve()
        cand = (base / rel).resolve()
        if cand == base or not _is_inside(cand, base):
            raise ValueError(f"Path traversal non consentito in {ref!r}")
        return cand

    if s.startswith("brand_fonts:"):
        rel = s[len("brand_fonts:"):].strip().replace("\\", "/")
        if not rel or rel in (".", "..") or rel.startswith("/") or Path(rel).is_absolute() or bool(Path(rel).drive):
            raise ValueError(f"Riferimento brand_fonts non valido: {ref!r}")
        if brand_dir is None:
            raise ValueError(f"brand_dir richiesto per risolvere {ref!r}")
        base = (brand_dir / "assets" / "fonts").resolve()
        cand = (base / rel).resolve()
        if cand == base or not _is_inside(cand, base):
            raise ValueError(f"Path traversal non consentito in {ref!r}")
        return cand

    if s.startswith("system_font:"):
        fname = s[len("system_font:"):].strip()
        if not fname or fname in (".", "..") or "/" in fname or "\\" in fname or ".." in fname or ":" in fname:
            raise ValueError(f"Nome system_font non valido: {ref!r}")
        font_dirs = _system_font_dirs()
        for fdir in font_dirs:
            direct = fdir / fname
            if direct.is_file():
                return direct.resolve()
        # Case-insensitive fallback lookup
        low_target = fname.lower()
        for fdir in font_dirs:
            try:
                for entry in fdir.iterdir():
                    if entry.is_file() and entry.name.lower() == low_target:
                        return entry.resolve()
            except OSError:
                continue
        fallback_dir = font_dirs[0] if font_dirs else Path(r"C:\Windows\Fonts")
        return fallback_dir / fname

    # Relative asset path inside brand_dir
    if s in (".", ".."):
        raise ValueError(f"Riferimento relativo non valido: {ref!r}")
    if brand_dir is None:
        raise ValueError(f"brand_dir richiesto per risolvere riferimento relativo: {ref!r}")
    base = brand_dir.resolve()
    cand = (base / s.replace("\\", "/")).resolve()
    if cand == base or not _is_inside(cand, base):
        raise ValueError(f"Path traversal non consentito in {ref!r}")
    return cand


def resolve_font_with_fallback(
    typo_spec: Dict[str, Any],
    brand_dir: Path | None = None,
    user_root: Path | None = None,
) -> Dict[str, Any]:
    """Resolve primary fontRef or the first existing entry in fallbackFonts."""
    primary = str(typo_spec.get("fontRef") or "").strip()
    fallbacks = [str(f).strip() for f in (typo_spec.get("fallbackFonts") or []) if str(f).strip()]
    chain = ([primary] if primary else []) + fallbacks

    for idx, ref in enumerate(chain):
        try:
            p = resolve_portable_ref(ref, brand_dir=brand_dir, user_root=user_root)
        except ValueError:
            continue
        if p is not None and p.is_file():
            return {
                "resolvedPath": str(p),
                "matchedRef": ref,
                "usedFallback": idx > 0,
                "exists": True,
            }

    return {
        "resolvedPath": None,
        "matchedRef": primary or None,
        "usedFallback": False,
        "exists": False,
    }


def _is_banned_font_name(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in BANNED_UI_FONT_TOKENS)


def _classify_font_category(name: str) -> str:
    low = name.lower()
    if any(h in low for h in _SERIF_HINTS):
        return "serif"
    if any(h in low for h in _SANS_HINTS):
        return "sans"
    return "other"


def list_available_fonts(
    user_root: Path | None = None,
    brand_id: str | None = None,
    category: str = "all",
) -> List[Dict[str, Any]]:
    """Scan user shared fonts, optional brand fonts, and OS fonts (filtering banned UI fonts)."""
    cat_filter = (category or "all").strip().lower()
    results: List[Dict[str, Any]] = []
    seen_refs: set[str] = set()

    def _scan_dir(directory: Path, prefix: str, source_label: str) -> None:
        if not directory.is_dir():
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            if not entry.is_file() or entry.suffix.lower() not in _FONT_EXTS:
                continue
            if _is_banned_font_name(entry.stem):
                continue
            cat = _classify_font_category(entry.stem)
            if cat_filter != "all" and cat != cat_filter:
                continue
            ref = f"{prefix}{entry.name}"
            if ref in seen_refs:
                continue
            seen_refs.add(ref)
            results.append(
                {
                    "fontRef": ref,
                    "name": entry.stem,
                    "fileName": entry.name,
                    "source": source_label,
                    "category": cat,
                    "path": str(entry.resolve()),
                }
            )

    if user_root is not None:
        _scan_dir(
            _wp.get_user_video_dir(user_root=user_root) / "brands" / "_fonts",
            "user_fonts:",
            "user_shared",
        )
        if brand_id:
            _scan_dir(
                get_brand_dir(brand_id, user_root) / "assets" / "fonts",
                "brand_fonts:",
                f"brand:{brand_id}",
            )

    for sdir in _system_font_dirs():
        _scan_dir(sdir, "system_font:", "system")

    return results


# ---------------------------------------------------------------------------
# Format inheritance & Effective Profile (Engine -> User -> Brand -> CLI)
# ---------------------------------------------------------------------------

_PROFILE_SECTIONS = ("visualIdentity", "videoDefaults", "gfxTemplates", "socialVoice")


def _resolve_format_layers(
    format_id: str,
    system_formats: Dict[str, Any],
    custom_formats: Dict[str, Any],
    brand_formats: Optional[Dict[str, Any]] = None,
) -> List[Tuple[str, str, Dict[str, Any]]]:
    """Return base-to-top list of (layer_kind, fid, raw_def) following `extends`."""
    brand_fmts = brand_formats or {}
    chain_top_down: List[Tuple[str, str, Dict[str, Any]]] = []
    visited: set[Tuple[str, str]] = set()

    def _lookup(fid: str, min_rank: int) -> Tuple[str, Dict[str, Any]]:
        if min_rank <= 0 and fid in brand_fmts:
            return ("brand", brand_fmts[fid])
        if min_rank <= 1 and fid in custom_formats:
            return ("custom", custom_formats[fid])
        if min_rank <= 2 and fid in system_formats:
            return ("system", system_formats[fid])
        raise KeyError(f"Format non trovato: {fid!r}")

    curr_id = format_id
    min_rank = 0
    for _ in range(12):
        layer_kind, raw_def = _lookup(curr_id, min_rank=min_rank)
        visit_key = (layer_kind, curr_id)
        if visit_key in visited:
            raise ValueError(f"Ciclo rilevato nella catena extends del format {format_id!r}")
        visited.add(visit_key)
        chain_top_down.append((layer_kind, curr_id, raw_def))

        parent_id = raw_def.get("extends")
        if not parent_id:
            break
        parent_str = str(parent_id)
        if parent_str == curr_id:
            if layer_kind == "brand" and (curr_id in custom_formats or curr_id in system_formats):
                min_rank = 1
                continue
            if layer_kind == "custom" and curr_id in system_formats:
                min_rank = 2
                continue
            raise ValueError(f"Ciclo rilevato nella catena extends del format {format_id!r}")

        if layer_kind == "custom":
            min_rank = max(min_rank, 1)
        elif layer_kind == "system":
            min_rank = 2
        curr_id = parent_str
    else:
        raise ValueError(f"Catena extends troppo profonda per format {format_id!r}")

    return list(reversed(chain_top_down))


def resolve_format_chain(
    format_id: str,
    system_formats: Dict[str, Any],
    custom_formats: Dict[str, Any],
    brand_formats: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve a format by following `extends` across brand -> custom -> system formats."""
    layers = _resolve_format_layers(
        format_id,
        system_formats=system_formats,
        custom_formats=custom_formats,
        brand_formats=brand_formats,
    )
    merged: Dict[str, Any] = {}
    for _kind, _fid, layer in layers:
        layer_clean = {k: v for k, v in layer.items() if k != "overrides"}
        merged = deep_merge(merged, layer_clean)
        if isinstance(layer.get("overrides"), dict):
            merged = deep_merge(merged, layer["overrides"])

    merged["formatId"] = format_id
    merged["_formatChain"] = [f"{kind}:{fid}" for kind, fid, _ in layers]
    return merged


def load_brand(brand_id: str, user_root: Path) -> Tuple[Dict[str, Any], Path]:
    """Load brand.json merged non-destructively over the current schema defaults."""
    brand_dir = get_brand_dir(brand_id, user_root)
    b_path = brand_dir / "brand.json"
    if not b_path.is_file():
        raise FileNotFoundError(f"Brand '{brand_id}' non trovato in {b_path}")
    raw = _read_json_file(b_path)
    skeleton = default_brand_skeleton(brand_id=brand_id, display_name=str(raw.get("displayName") or brand_id))
    merged = deep_merge(skeleton, raw)
    merged["brandId"] = str(raw.get("brandId") or brand_id)
    return merged, brand_dir


def load_effective_profile(
    brand_id: str | None = None,
    format_id: str | None = None,
    user_root: Path | None = None,
    cli_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build deterministic merged profile: System Format -> User Custom Format -> Brand -> Brand Overrides -> CLI."""
    sys_formats = load_system_formats().get("formats") or {}
    safe_zones_all = load_safe_zones().get("profiles") or {}

    custom_formats: Dict[str, Any] = {}
    user_cfg: Dict[str, Any] = {"defaultBrandId": None, "defaultFormatId": "ig_reel_9x16"}
    if user_root is not None:
        custom_formats = load_custom_formats(user_root).get("formats") or {}
        user_cfg = load_user_video_config(user_root)

    brand_data: Optional[Dict[str, Any]] = None
    brand_dir: Optional[Path] = None
    brand_formats: Dict[str, Any] = {}

    if brand_id:
        if user_root is None:
            user_root = resolve_user_root()
            custom_formats = load_custom_formats(user_root).get("formats") or {}
            user_cfg = load_user_video_config(user_root)
        brand_data, brand_dir = load_brand(brand_id, user_root)
        brand_formats = brand_data.get("formats") or {}

    eff_format_id = (
        format_id
        or (brand_data.get("defaultFormatId") if brand_data else None)
        or user_cfg.get("defaultFormatId")
        or "ig_reel_9x16"
    )

    layers = _resolve_format_layers(
        eff_format_id,
        system_formats=sys_formats,
        custom_formats=custom_formats,
        brand_formats=brand_formats,
    )

    # Layer 1+2: System Format -> User Custom Format (kept separate from brand format overrides)
    base_fmt: Dict[str, Any] = {}
    brand_fmt_layers: List[Dict[str, Any]] = []
    for layer_kind, _fid, layer in layers:
        if layer_kind == "brand":
            brand_fmt_layers.append(layer)
        else:
            layer_clean = {k: v for k, v in layer.items() if k != "overrides"}
            base_fmt = deep_merge(base_fmt, layer_clean)
            if isinstance(layer.get("overrides"), dict):
                base_fmt = deep_merge(base_fmt, layer["overrides"])

    profile: Dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "brandId": brand_id,
        "formatId": eff_format_id,
        "format": {
            k: v
            for k, v in base_fmt.items()
            if k not in (*_PROFILE_SECTIONS, "_formatChain")
        },
        "videoDefaults": copy.deepcopy(base_fmt.get("videoDefaults") or {}),
    }
    for sec in ("visualIdentity", "gfxTemplates", "socialVoice"):
        if isinstance(base_fmt.get(sec), dict):
            profile[sec] = copy.deepcopy(base_fmt[sec])

    # Layer 3a: Brand top-level identity & defaults (overrides System + User Custom Format)
    if brand_data is not None:
        profile["displayName"] = brand_data.get("displayName", brand_id)
        profile["description"] = brand_data.get("description", "")
        profile["language"] = brand_data.get("language", "it")
        for sec in _PROFILE_SECTIONS:
            brand_sec = brand_data.get(sec)
            if isinstance(brand_sec, dict):
                profile[sec] = deep_merge(profile.get(sec) or {}, brand_sec)
            elif sec not in profile:
                profile[sec] = {}

        # Layer 3b: Brand-specific format entries & overrides
        for blayer in brand_fmt_layers:
            fmt_meta = {
                k: v
                for k, v in blayer.items()
                if k not in (*_PROFILE_SECTIONS, "extends", "overrides")
            }
            if fmt_meta:
                profile["format"] = deep_merge(profile["format"], fmt_meta)
            for sec in _PROFILE_SECTIONS:
                if isinstance(blayer.get(sec), dict):
                    profile[sec] = deep_merge(profile.get(sec) or {}, blayer[sec])
            if isinstance(blayer.get("overrides"), dict):
                profile = deep_merge(profile, blayer["overrides"])

    profile["format"]["formatId"] = eff_format_id

    # Layer 4: CLI overrides
    if cli_overrides:
        profile = deep_merge(profile, cli_overrides)

    # Resolve safe zones and fonts into _meta
    sz_name = profile["format"].get("safeZoneProfile", "instagram_reels_9x16")
    cover_sz_name = (
        (profile.get("gfxTemplates") or {}).get("cover_overlay", {}).get("safeZoneTarget")
        or profile["format"].get("coverSafeZoneProfile")
        or sz_name
    )

    resolved_fonts: Dict[str, Any] = {}
    typo = (profile.get("visualIdentity") or {}).get("typography") or {}
    for role in ("display", "secondary", "subtitle"):
        if isinstance(typo.get(role), dict):
            resolved_fonts[role] = resolve_font_with_fallback(
                typo[role], brand_dir=brand_dir, user_root=user_root
            )

    profile["_meta"] = {
        "userRoot": str(user_root) if user_root is not None else None,
        "brandDir": str(brand_dir) if brand_dir is not None else None,
        "brandId": brand_id,
        "formatId": eff_format_id,
        "platform": profile["format"].get("platform"),
        "formatChain": [f"{kind}:{fid}" for kind, fid, _ in layers],
        "safeZone": safe_zones_all.get(sz_name),
        "coverSafeZone": safe_zones_all.get(cover_sz_name),
        "resolvedFonts": resolved_fonts,
    }
    return profile


# ---------------------------------------------------------------------------
# Backup, WCAG contrast & Schema Validation
# ---------------------------------------------------------------------------

def backup_brand_json(brand_dir: Path, reason: str = "update") -> Path:
    src = brand_dir / "brand.json"
    if not src.is_file():
        raise FileNotFoundError(f"brand.json non trovato per backup: {src}")
    hist_dir = brand_dir / "brand_history"
    hist_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_reason = re.sub(r"[^a-zA-Z0-9_-]+", "_", reason).strip("_") or "backup"
    dst = hist_dir / f"brand_{ts}_{safe_reason}.json"
    idx = 2
    while dst.exists():
        dst = hist_dir / f"brand_{ts}_{safe_reason}_{idx}.json"
        idx += 1
    shutil.copy2(src, dst)
    return dst


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rel_luminance(rgb: Tuple[int, int, int]) -> float:
    def _chan(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _chan(r) + 0.7152 * _chan(g) + 0.0722 * _chan(b)


def wcag_contrast_ratio(hex1: str, hex2: str) -> float:
    l1 = _rel_luminance(_hex_to_rgb(hex1))
    l2 = _rel_luminance(_hex_to_rgb(hex2))
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def validate_brand_data(
    brand_data: Dict[str, Any],
    brand_dir: Path | None = None,
    user_root: Path | None = None,
) -> Dict[str, Any]:
    """Validate brand.json structure, portable refs, fonts, assets, and WCAG contrast."""
    errors: List[str] = []
    warnings: List[str] = []
    checks: Dict[str, Any] = {}

    if not isinstance(brand_data, dict):
        return {"valid": False, "errors": ["brand.json deve essere un oggetto JSON."], "warnings": [], "checks": {}}

    # Required top-level keys
    for req in ("schemaVersion", "brandId", "displayName", "visualIdentity", "videoDefaults", "gfxTemplates", "socialVoice"):
        if req not in brand_data:
            errors.append(f"Campo obbligatorio mancante: '{req}'.")

    bid = str(brand_data.get("brandId") or "")
    if not BRAND_SLUG_RE.match(bid):
        errors.append(f"brandId non valido: {bid!r}.")

    # Palette & WCAG checks
    vi = brand_data.get("visualIdentity") if isinstance(brand_data.get("visualIdentity"), dict) else {}
    pal = vi.get("palette") if isinstance(vi.get("palette"), dict) else {}
    for color_key in ("inkOnLight", "inkOnDark", "accentPrimary", "accentSecondary", "scrimColor"):
        val = str(pal.get(color_key) or "")
        if not HEX_COLOR_RE.match(val):
            errors.append(f"Colore non valido in visualIdentity.palette.{color_key}: {val!r} (atteso #RRGGBB).")

    for alpha_key in ("inkOnLightAlpha", "inkOnDarkAlpha", "scrimMaxAlpha"):
        val = pal.get(alpha_key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not (0.0 <= float(val) <= 1.0):
            errors.append(f"Alpha fuori range [0,1] in visualIdentity.palette.{alpha_key}: {val!r}.")
    if not isinstance(pal.get("scrimMaxAlpha"), bool) and isinstance(pal.get("scrimMaxAlpha"), (int, float)) and float(pal["scrimMaxAlpha"]) > 0.55:
        warnings.append(f"scrimMaxAlpha ({pal['scrimMaxAlpha']}) > 0.55 potrebbe risultare troppo coprente.")

    if all(HEX_COLOR_RE.match(str(pal.get(k) or "")) for k in ("inkOnLight", "inkOnDark", "scrimColor")):
        c_light = wcag_contrast_ratio(pal["inkOnLight"], "#F4F1EC")
        c_dark = wcag_contrast_ratio(pal["inkOnDark"], "#1A1816")
        c_scrim = wcag_contrast_ratio(pal["inkOnDark"], pal["scrimColor"])
        checks["wcag"] = {
            "inkOnLight_vs_F4F1EC": c_light,
            "inkOnDark_vs_1A1816": c_dark,
            "inkOnDark_vs_scrimColor": c_scrim,
        }
        if c_light < 4.5:
            errors.append(f"Contrasto WCAG insufficiente per inkOnLight ({pal['inkOnLight']} su #F4F1EC = {c_light}:1 < 4.5:1).")
        if c_dark < 4.5:
            errors.append(f"Contrasto WCAG insufficiente per inkOnDark ({pal['inkOnDark']} su #1A1816 = {c_dark}:1 < 4.5:1).")
        if c_scrim < 4.5:
            errors.append(f"Contrasto WCAG insufficiente per inkOnDark su scrimColor ({c_scrim}:1 < 4.5:1).")

    # Typography & portable font checks
    typo = vi.get("typography") if isinstance(vi.get("typography"), dict) else {}
    font_checks: Dict[str, Any] = {}
    for role in ("display", "secondary", "subtitle"):
        spec = typo.get(role)
        if not isinstance(spec, dict):
            errors.append(f"Sezione tipografica mancante: visualIdentity.typography.{role}.")
            continue
        fref = str(spec.get("fontRef") or "")
        if _is_raw_absolute_ref(fref):
            errors.append(f"Path assoluto vietato in typography.{role}.fontRef: {fref!r}.")
        elif fref:
            try:
                resolve_portable_ref(fref, brand_dir=brand_dir, user_root=user_root)
            except ValueError as exc:
                if "richiesto per risolvere" not in str(exc):
                    errors.append(f"Riferimento non valido in typography.{role}.fontRef: {exc}")
        if _is_banned_font_name(fref):
            warnings.append(f"Font UI vietato dalla Sotto-Skill 05 in typography.{role}.fontRef: {fref!r}.")
        for fb in spec.get("fallbackFonts") or []:
            fb_str = str(fb)
            if _is_raw_absolute_ref(fb_str):
                errors.append(f"Path assoluto vietato in typography.{role}.fallbackFonts: {fb!r}.")
            elif fb_str:
                try:
                    resolve_portable_ref(fb_str, brand_dir=brand_dir, user_root=user_root)
                except ValueError as exc:
                    if "richiesto per risolvere" not in str(exc):
                        errors.append(f"Riferimento non valido in typography.{role}.fallbackFonts: {exc}")
        res = resolve_font_with_fallback(spec, brand_dir=brand_dir, user_root=user_root)
        font_checks[role] = res
        if not res["exists"]:
            errors.append(f"Nessun font trovato (ne primario ne fallback) per typography.{role}: {fref!r}.")
        elif res["usedFallback"]:
            warnings.append(f"typography.{role}: font primario {fref!r} non trovato, in uso fallback {res['matchedRef']!r}.")
    checks["fonts"] = font_checks

    # Watermark & LUT portable refs
    wm = vi.get("watermark") if isinstance(vi.get("watermark"), dict) else {}
    for wkey in ("assetLight", "assetDark"):
        wval = str(wm.get(wkey) or "")
        if not wval:
            continue
        if _is_raw_absolute_ref(wval):
            errors.append(f"Path assoluto vietato in watermark.{wkey}: {wval!r}.")
        elif ".." in Path(wval.replace("\\", "/")).parts:
            errors.append(f"Path traversal non consentito in watermark.{wkey}: {wval!r}.")
        elif brand_dir is not None:
            try:
                wp = resolve_portable_ref(wval, brand_dir=brand_dir, user_root=user_root)
            except ValueError as exc:
                errors.append(f"Riferimento non valido in watermark.{wkey}: {exc}")
            else:
                if wm.get("enabled") and (wp is None or not wp.is_file()):
                    errors.append(f"Watermark abilitato ma file mancante ({wkey}): {wval!r}.")

    vd = brand_data.get("videoDefaults") if isinstance(brand_data.get("videoDefaults"), dict) else {}
    lut_ref = str(vd.get("lutRef") or "")
    if lut_ref:
        if _is_raw_absolute_ref(lut_ref):
            errors.append(f"Path assoluto vietato in videoDefaults.lutRef: {lut_ref!r}.")
        elif ".." in Path(lut_ref.replace("\\", "/")).parts:
            errors.append(f"Path traversal non consentito in videoDefaults.lutRef: {lut_ref!r}.")
        elif brand_dir is not None:
            try:
                lp = resolve_portable_ref(lut_ref, brand_dir=brand_dir, user_root=user_root)
            except ValueError as exc:
                errors.append(f"Riferimento non valido in videoDefaults.lutRef: {exc}")
            else:
                if lp is None or not lp.is_file():
                    errors.append(f"LUT configurata ma file mancante: {lut_ref!r}.")

    # Hashtag bounds
    sv = brand_data.get("socialVoice") if isinstance(brand_data.get("socialVoice"), dict) else {}
    ht = sv.get("hashtags") if isinstance(sv.get("hashtags"), dict) else {}
    min_c = ht.get("minCount", 0)
    max_c = ht.get("maxCount", 0)
    if isinstance(min_c, bool) or not isinstance(min_c, int) or min_c < 0:
        errors.append(f"socialVoice.hashtags.minCount non valido: {min_c!r}.")
    if isinstance(max_c, bool) or not isinstance(max_c, int) or max_c < 0:
        errors.append(f"socialVoice.hashtags.maxCount non valido: {max_c!r}.")
    if (
        not isinstance(min_c, bool)
        and not isinstance(max_c, bool)
        and isinstance(min_c, int)
        and isinstance(max_c, int)
        and min_c > max_c
    ):
        errors.append(f"socialVoice.hashtags.minCount ({min_c}) > maxCount ({max_c}).")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }
