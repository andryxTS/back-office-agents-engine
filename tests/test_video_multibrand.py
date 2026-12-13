#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Automated test suite for Multi-Brand Video Identity, Brand GFX Engine & Social Packaging.

100% isolated inside tempfile.TemporaryDirectory(): never writes to <USER_ROOT> or <ENGINE_ROOT>.
Run with:
    python -m unittest tests/test_video_multibrand.py -v
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import workspace_paths as wp  # noqa: E402
from tools.video import _brand_store as bs  # noqa: E402
from tools.video import _common as vcommon  # noqa: E402
from tools.video import brand_analyzer  # noqa: E402
from tools.video import brand_manager  # noqa: E402
from tools.video import video_audio_sync  # noqa: E402
from tools.video import video_brand_gfx  # noqa: E402
from tools.video import video_dynamic_reframe  # noqa: E402
from tools.video import video_social_pack  # noqa: E402
from tools.video import video_studio_engine  # noqa: E402
from tools.video import video_vertical_outpaint  # noqa: E402


def _run_cli(script_rel: str, args: list[str], env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("BACKOFFICE_USER_DIR", None)
    env.pop("BO_USER_ROOT", None)
    if env_extra:
        env.update(env_extra)
    cmd = [sys.executable, str(ENGINE_ROOT / script_rel), *args]
    return subprocess.run(
        cmd,
        cwd=str(ENGINE_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
    )


def _make_synthetic_mp4(out_path: Path, width: int = 360, height: int = 640, duration: float = 2.0, color: str = "0x243447") -> Path:
    ff = vcommon.get_ffmpeg()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ff, "-y", "-hide_banner", "-v", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:d={duration}:r=24",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return out_path


def _make_identity_cube(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'TITLE "Test"\nLUT_3D_SIZE 2\n'
        "0 0 0\n1 0 0\n0 1 0\n1 1 0\n"
        "0 0 1\n1 0 1\n0 1 1\n1 1 1\n",
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# 1. Workspace & Brand Store
# ---------------------------------------------------------------------------

class TestWorkspaceAndBrandStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.user_root = self.root / "back-office-utente-test"
        self.user_root.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_workspace_paths_video_dir(self) -> None:
        vdir = wp.get_user_video_dir(user_root=self.user_root)
        self.assertEqual(vdir, (self.user_root / "video").resolve())
        collected = wp.collect_resolved_paths(user_root=self.user_root, engine_root=ENGINE_ROOT)
        self.assertEqual(collected["user_dirs"]["video"], str(vdir))

    def test_resolve_user_root_guards_and_siblings(self) -> None:
        # Explicit --user-root valid
        self.assertEqual(bs.resolve_user_root(self.user_root), self.user_root.resolve())

        # Rejects ENGINE_ROOT and subdirectory of ENGINE_ROOT
        with self.assertRaises(ValueError):
            bs.resolve_user_root(ENGINE_ROOT)
        with self.assertRaises(ValueError):
            bs.resolve_user_root(ENGINE_ROOT / "tools")

        # Env vars BACKOFFICE_USER_DIR and BO_USER_ROOT
        with mock.patch.dict(os.environ, {"BACKOFFICE_USER_DIR": str(self.user_root)}, clear=False):
            self.assertEqual(bs.resolve_user_root(None), self.user_root.resolve())
        with mock.patch.dict(os.environ, {"BACKOFFICE_USER_DIR": "", "BO_USER_ROOT": str(self.user_root)}, clear=False):
            self.assertEqual(bs.resolve_user_root(None), self.user_root.resolve())

        # Sibling auto-discovery with fake parent dir
        fake_parent = self.root / "sandbox_parent"
        fake_engine = fake_parent / "back-office-agents-suite"
        fake_engine.mkdir(parents=True)
        sib1 = fake_parent / "back-office-utente-alpha"
        sib1.mkdir()
        (fake_parent / "back-office-utente-BOILERPLATE").mkdir()
        (fake_parent / "back-office-utente-TEMPLATE").mkdir()

        with mock.patch.dict(os.environ, {"BACKOFFICE_USER_DIR": "", "BO_USER_ROOT": ""}, clear=False):
            # Single real sibling -> resolved
            self.assertEqual(bs.resolve_user_root(None, engine_root=fake_engine), sib1.resolve())

            # Two real siblings -> explicit ambiguity error
            (fake_parent / "back-office-utente-beta").mkdir()
            with self.assertRaises(RuntimeError):
                bs.resolve_user_root(None, engine_root=fake_engine)

    def test_ensure_user_video_workspace_idempotent(self) -> None:
        vdir = bs.ensure_user_video_workspace(self.user_root)
        cfg_path = vdir / "config.json"
        self.assertTrue(cfg_path.is_file())
        self.assertTrue((vdir / "custom_formats.json").is_file())
        self.assertTrue((vdir / "brands" / "_registry.json").is_file())

        # Modify config and re-run -> must not overwrite
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        cfg["defaultBrandId"] = "custom_brand"
        bs.atomic_write_json(cfg_path, cfg)
        bs.ensure_user_video_workspace(self.user_root)
        cfg2 = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        self.assertEqual(cfg2["defaultBrandId"], "custom_brand")

    def test_resolve_portable_ref_valid_and_security(self) -> None:
        bs.ensure_user_video_workspace(self.user_root)
        bdir = bs.get_brand_dir("demo_brand", self.user_root)
        bs.ensure_brand_dirs(bdir)

        # Valid portable refs
        self.assertIsNone(bs.resolve_portable_ref("", brand_dir=bdir, user_root=self.user_root))
        uf = bs.resolve_portable_ref("user_fonts:MyFont.ttf", brand_dir=bdir, user_root=self.user_root)
        self.assertTrue(str(uf).endswith(os.path.join("_fonts", "MyFont.ttf")))
        bf = bs.resolve_portable_ref("brand_fonts:Custom.otf", brand_dir=bdir, user_root=self.user_root)
        self.assertTrue(str(bf).endswith(os.path.join("assets", "fonts", "Custom.otf")))
        sf = bs.resolve_portable_ref("system_font:georgia.ttf", brand_dir=bdir, user_root=self.user_root)
        self.assertIsNotNone(sf)
        rel = bs.resolve_portable_ref("assets/logo_light.png", brand_dir=bdir, user_root=self.user_root)
        self.assertEqual(rel, (bdir / "assets" / "logo_light.png").resolve())

        # Forbidden absolute paths, UNC, drive-relative, traversal, and empty prefixes
        bad_refs = [
            r"C:\Windows\Fonts\arial.ttf",
            "C:relative.ttf",
            r"\\server\share\logo.png",
            "/etc/passwd",
            "../other_brand/brand.json",
            "assets/../../secret.txt",
            ".",
            "..",
            "user_fonts:",
            "user_fonts:.",
            "user_fonts:../secret.ttf",
            r"user_fonts:C:\Windows\Fonts\arial.ttf",
            "brand_fonts:",
            "brand_fonts:.",
            "brand_fonts:../../brand.json",
            "system_font:",
            "system_font:.",
            "system_font:../evil.ttf",
            "system_font:C:foo.ttf",
            "system_font:sub/font.ttf",
        ]
        for bad in bad_refs:
            with self.subTest(bad_ref=bad):
                with self.assertRaises(ValueError):
                    bs.resolve_portable_ref(bad, brand_dir=bdir, user_root=self.user_root)

    def test_resolve_format_chain_shadowing_and_cycles(self) -> None:
        sys_fmts = bs.load_system_formats()["formats"]
        custom_fmts = {
            "my_custom": {"extends": "ig_reel_9x16", "videoDefaults": {"audioFadeInSec": 0.77}},
            "ig_reel_9x16": {"extends": "ig_reel_9x16", "displayName": "Custom Shadowed Reel"},
        }
        brand_fmts = {
            "ig_reel_9x16": {"extends": "ig_reel_9x16", "coverEnabled": False},
            "brand_child": {"extends": "my_custom", "overrides": {"videoDefaults": {"audioFadeOutSec": 1.55}}},
            "brand_chain": {"extends": "brand_child"},
        }

        r1 = bs.resolve_format_chain("ig_reel_9x16", sys_fmts, custom_fmts, brand_fmts)
        self.assertEqual(r1["_formatChain"], ["system:ig_reel_9x16", "custom:ig_reel_9x16", "brand:ig_reel_9x16"])
        self.assertEqual(r1["displayName"], "Custom Shadowed Reel")
        self.assertFalse(r1["coverEnabled"])

        r2 = bs.resolve_format_chain("brand_chain", sys_fmts, custom_fmts, brand_fmts)
        self.assertEqual(r2["videoDefaults"]["audioFadeInSec"], 0.77)
        self.assertEqual(r2["videoDefaults"]["audioFadeOutSec"], 1.55)

        # Direct self-cycle on non-system format
        with self.assertRaises(ValueError):
            bs.resolve_format_chain("loop_self", sys_fmts, {"loop_self": {"extends": "loop_self"}})

        # Indirect cycle fmtA -> fmtB -> fmtA
        with self.assertRaises(ValueError):
            bs.resolve_format_chain(
                "fmtA",
                sys_fmts,
                {"fmtA": {"extends": "fmtB"}, "fmtB": {"extends": "fmtA"}},
            )

    def test_load_effective_profile_four_level_precedence(self) -> None:
        bs.ensure_user_video_workspace(self.user_root)
        # Register custom format extending ig_reel_9x16
        cf_path = self.user_root / "video" / "custom_formats.json"
        bs.atomic_write_json(
            cf_path,
            {
                "schemaVersion": "1.0",
                "formats": {
                    "custom_reel": {
                        "extends": "ig_reel_9x16",
                        "displayName": "Custom Reel",
                        "videoDefaults": {"audioFadeInSec": 0.65, "reframeOutpaint": {"blurSigma": 26.0}},
                    }
                },
            },
        )

        # Create luxury_minimal brand (has blurSigma=34.0, audioFadeInSec=0.5, maxZoom=1.38)
        bdir = bs.get_brand_dir("lux_test", self.user_root)
        bs.ensure_brand_dirs(bdir)
        arch = copy.deepcopy(bs.load_brand_archetypes()["archetypes"]["luxury_minimal"]["brand"])
        arch["brandId"] = "lux_test"
        arch["formats"]["custom_reel"] = {
            "extends": "custom_reel",
            "overrides": {"videoDefaults": {"audioFadeOutSec": 1.8}},
        }
        bs.atomic_write_json(bdir / "brand.json", arch)

        # 1. Brand defaults MUST override System Format (critical regression test!)
        p_sys = bs.load_effective_profile("lux_test", "ig_reel_9x16", user_root=self.user_root)
        self.assertAlmostEqual(p_sys["videoDefaults"]["audioFadeInSec"], 0.5)
        self.assertAlmostEqual(p_sys["videoDefaults"]["reframeOutpaint"]["blurSigma"], 34.0)
        self.assertAlmostEqual(p_sys["videoDefaults"]["dynamicTracking"]["maxZoom"], 1.38)

        # 2. Brand Format Overrides override Brand; CLI overrides everything
        p_cli = bs.load_effective_profile(
            "lux_test",
            "custom_reel",
            user_root=self.user_root,
            cli_overrides={"videoDefaults": {"audioFadeInSec": 0.25}},
        )
        self.assertAlmostEqual(p_cli["videoDefaults"]["audioFadeOutSec"], 1.8)
        self.assertAlmostEqual(p_cli["videoDefaults"]["audioFadeInSec"], 0.25)
        self.assertAlmostEqual(p_cli["videoDefaults"]["reframeOutpaint"]["blurSigma"], 34.0)

    def test_validate_brand_data_archetypes_and_errors(self) -> None:
        archs = bs.load_brand_archetypes()["archetypes"]
        for aid, obj in archs.items():
            with self.subTest(archetype=aid):
                res = bs.validate_brand_data(obj["brand"])
                self.assertTrue(res["valid"], f"Archetype {aid} failed: {res['errors']}")

        bdir = bs.get_brand_dir("val_brand", self.user_root)
        bs.ensure_brand_dirs(bdir)
        bad = copy.deepcopy(archs["editorial_warm"]["brand"])
        bad["brandId"] = "val_brand"
        bad["visualIdentity"]["palette"]["inkOnLight"] = "#EAEAEA"  # Low WCAG contrast vs #F4F1EC
        bad["visualIdentity"]["palette"]["inkOnLightAlpha"] = True  # bool rejected
        bad["visualIdentity"]["watermark"]["enabled"] = True
        bad["visualIdentity"]["watermark"]["assetLight"] = "../../evil.png"  # traversal caught cleanly
        bad["videoDefaults"]["lutRef"] = "../secret.cube"  # traversal caught cleanly
        bad["socialVoice"]["hashtags"]["minCount"] = 10
        bad["socialVoice"]["hashtags"]["maxCount"] = 5

        res = bs.validate_brand_data(bad, brand_dir=bdir, user_root=self.user_root)
        self.assertFalse(res["valid"])
        err_blob = "\n".join(res["errors"])
        self.assertIn("WCAG", err_blob)
        self.assertIn("Alpha", err_blob)
        self.assertIn("watermark.assetLight", err_blob)
        self.assertIn("lutRef", err_blob)
        self.assertIn("minCount", err_blob)


# ---------------------------------------------------------------------------
# 2. Brand Manager CLI
# ---------------------------------------------------------------------------

class TestBrandManagerCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.user_root = Path(self._tmp.name) / "back-office-utente-cli"
        self.user_root.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_cli_lifecycle(self) -> None:
        ur = str(self.user_root)

        # init-workspace & list
        p = _run_cli("tools/video/brand_manager.py", ["init-workspace", "--user-root", ur, "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout)["ok"])

        p = _run_cli("tools/video/brand_manager.py", ["list", "--user-root", ur, "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(len(data["systemFormats"]), 6)
        self.assertEqual(len(data["archetypes"]), 4)

        # Failed create MUST NOT wipe pre-existing brand assets
        pre_brand = self.user_root / "video" / "brands" / "pre_assets"
        (pre_brand / "assets").mkdir(parents=True)
        sentinel = pre_brand / "assets" / "keep_me.txt"
        sentinel.write_text("keep", encoding="utf-8")
        p_fail = _run_cli(
            "tools/video/brand_manager.py",
            [
                "create", "--brand", "pre_assets", "--user-root", ur,
                "--json-file", '{"visualIdentity":{"palette":{"inkOnLight":"#FFFFFF"}}}', "--json",
            ],
        )
        self.assertEqual(p_fail.returncode, 1)
        self.assertTrue(sentinel.is_file(), "Pre-existing asset was wiped on failed create!")

        # Valid create
        p = _run_cli(
            "tools/video/brand_manager.py",
            ["create", "--brand", "studio_alfa", "--from-archetype", "editorial_warm", "--display-name", "Studio Alfa", "--set-default", "--user-root", ur, "--json"],
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout)["ok"])

        # show raw & effective
        p = _run_cli("tools/video/brand_manager.py", ["show", "--brand", "studio_alfa", "--effective", "--format", "ig_reel_9x16", "--user-root", ur])
        self.assertEqual(p.returncode, 0, p.stderr)
        eff = json.loads(p.stdout)
        self.assertEqual(eff["displayName"], "Studio Alfa")
        self.assertEqual(eff["_meta"]["platform"], "instagram_reel")

        # validate
        p = _run_cli("tools/video/brand_manager.py", ["validate", "--brand", "studio_alfa", "--user-root", ur, "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout)["valid"])

        # update valid -> creates backup in brand_history/
        p = _run_cli(
            "tools/video/brand_manager.py",
            ["update", "--brand", "studio_alfa", "--patch-json", '{"description":"Nuova desc"}', "--user-root", ur, "--json"],
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        upd = json.loads(p.stdout)
        self.assertTrue(Path(upd["backupPath"]).is_file())

        # update invalid -> rejected, original untouched
        p = _run_cli(
            "tools/video/brand_manager.py",
            ["update", "--brand", "studio_alfa", "--patch-json", '{"visualIdentity":{"palette":{"inkOnLight":"nothex"}}}', "--user-root", ur, "--json"],
        )
        self.assertEqual(p.returncode, 1)

        # migrate --all and nonexistent --brand
        p = _run_cli("tools/video/brand_manager.py", ["migrate", "--all", "--user-root", ur, "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        p_missing = _run_cli("tools/video/brand_manager.py", ["migrate", "--brand", "nonexistent_brand", "--user-root", ur, "--json"])
        self.assertEqual(p_missing.returncode, 1)

        # list-fonts (no banned UI fonts)
        p = _run_cli("tools/video/brand_manager.py", ["list-fonts", "--category", "all", "--user-root", ur, "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        fonts = json.loads(p.stdout)["fonts"]
        self.assertGreater(len(fonts), 0)
        for f in fonts:
            self.assertFalse(any(b in f["name"].lower() for b in bs.BANNED_UI_FONT_TOKENS))

        # register-format valid & cycle
        p = _run_cli(
            "tools/video/brand_manager.py",
            ["register-format", "--format-id", "reel_custom", "--extends", "ig_reel_9x16", "--patch-json", '{"displayName":"Reel Custom"}', "--user-root", ur, "--json"],
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        p_cyc = _run_cli(
            "tools/video/brand_manager.py",
            ["register-format", "--format-id", "reel_custom", "--extends", "reel_custom", "--user-root", ur, "--json"],
        )
        self.assertEqual(p_cyc.returncode, 1)

        # add-reference (grid + captions + invalid ext)
        tmp_img = Path(self._tmp.name) / "grid.png"
        Image.new("RGB", (300, 400), (40, 35, 30)).save(tmp_img)
        p = _run_cli(
            "tools/video/brand_manager.py",
            ["add-reference", "--brand", "studio_alfa", "--file", str(tmp_img), "--kind", "grid", "--user-root", ur, "--json"],
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(Path(json.loads(p.stdout)["savedPath"]).is_file())

        p_bad_ext = _run_cli(
            "tools/video/brand_manager.py",
            ["add-reference", "--brand", "studio_alfa", "--file", str(tmp_img), "--kind", "captions", "--user-root", ur, "--json"],
        )
        self.assertEqual(p_bad_ext.returncode, 1)


# ---------------------------------------------------------------------------
# 3. Video Brand GFX Engine
# ---------------------------------------------------------------------------

class TestVideoBrandGfx(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.user_root = self.root / "back-office-utente-gfx"
        self.user_root.mkdir(parents=True)
        _run_cli(
            "tools/video/brand_manager.py",
            ["create", "--brand", "gfx_brand", "--from-archetype", "editorial_warm", "--user-root", str(self.user_root), "--json"],
        )
        self.video = _make_synthetic_mp4(self.root / "clip.mp4", width=360, height=640, duration=2.0)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_balanced_wrap_and_watermark_edge_cases(self) -> None:
        profile = bs.load_effective_profile("gfx_brand", "ig_reel_9x16", user_root=self.user_root)
        font = video_brand_gfx.load_role_font(profile, "display", 40)

        self.assertEqual(video_brand_gfx.balanced_wrap("", font, 300), [])
        self.assertEqual(video_brand_gfx.balanced_wrap("Ciao", font, 300), ["Ciao"])
        overlong = video_brand_gfx.balanced_wrap("SUPERCALIFRAGILISTICHESPIRALIDOSISSIMO", font, 160, max_lines=3)
        self.assertGreaterEqual(len(overlong), 2)

        # Watermark enabled but missing file / traversal -> no crash
        ov = Image.new("RGBA", (360, 640), (0, 0, 0, 0))
        bg_light = Image.new("RGB", (360, 640), (240, 240, 240))
        p_missing = copy.deepcopy(profile)
        p_missing["visualIdentity"]["watermark"]["enabled"] = True
        video_brand_gfx.apply_watermark(ov, bg_light, p_missing)

        p_trav = copy.deepcopy(p_missing)
        p_trav["visualIdentity"]["watermark"]["assetDark"] = "../../evil.png"
        video_brand_gfx.apply_watermark(ov, bg_light, p_trav)

        # Real watermark on light bg uses assetDark
        bdir = Path(profile["_meta"]["brandDir"])
        Image.new("RGBA", (80, 40), (20, 20, 20, 255)).save(bdir / "assets" / "logo_dark.png")
        video_brand_gfx.apply_watermark(ov, bg_light, p_missing)
        self.assertGreater(ov.getbbox()[2], 0)

    def test_style_tile_edl_preview_cover_and_render(self) -> None:
        ur = str(self.user_root)

        # 1. render-style-tile
        st_out = self.root / "style_tile.png"
        p = _run_cli("tools/video/video_brand_gfx.py", ["render-style-tile", "--brand", "gfx_brand", "--user-root", ur, "--out", str(st_out), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(Image.open(st_out).size, (1920, 1280))

        # 2. plan-from-edl
        edl_path = self.root / "clip_edl.json"
        edl_path.write_text(
            json.dumps(
                {
                    "schemaVersion": "1.0",
                    "source": {"sourcePath": str(self.video), "width": 360, "height": 640},
                    "markers": [
                        {"id": "M1", "timeSec": 0.2, "label": "[TITLE] Notturno | Live Session", "durationSec": 1.2},
                        {"id": "M2", "timeSec": 0.5, "label": "Fade-in"},
                        {"id": "M3", "timeSec": 1.0, "label": "[CHAPTER] Parte 2"},
                    ],
                    "annotations": [
                        {"id": "A1", "startSec": 0.6, "endSec": 1.4, "label": "Dettaglio", "x": 0.3, "y": 0.4, "w": 0.2, "h": 0.1},
                    ],
                }
            ),
            encoding="utf-8",
        )
        plan_path = self.root / "gfx_plan.json"
        p = _run_cli("tools/video/video_brand_gfx.py", ["plan-from-edl", "--brand", "gfx_brand", "--user-root", ur, "--edl", str(edl_path), "--video", str(self.video), "--out", str(plan_path), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(len(plan["items"]), 2)  # M1 + A1; M2 & M3 skipped
        self.assertEqual(len(plan["skippedMarkers"]), 2)

        # 3. preview-overlays
        ov_dir = self.root / "overlays"
        p = _run_cli("tools/video/video_brand_gfx.py", ["preview-overlays", "--brand", "gfx_brand", "--user-root", ur, "--video", str(self.video), "--plan", str(plan_path), "--out-dir", str(ov_dir), "--show-safe-zones", "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((ov_dir / "overlay_M1.png").is_file())
        self.assertTrue((ov_dir / "preview_M1_safezones.png").is_file())

        # 4. render-cover without and with profile_grid.png
        cover_src = self.root / "cover_src.png"
        Image.new("RGB", (600, 800), (50, 45, 42)).save(cover_src)
        cov_out = self.root / "cover_out.png"
        gc_2 = self.root / "grid_check_2.png"
        p = _run_cli("tools/video/video_brand_gfx.py", ["render-cover", "--brand", "gfx_brand", "--user-root", ur, "--image", str(cover_src), "--title", "Titolo Breve", "--kicker", "LIVE", "--out", str(cov_out), "--grid-check-out", str(gc_2), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        w2 = Image.open(gc_2).width

        # Add profile_grid.png -> 3-panel grid check must be wider
        pg_path = self.user_root / "video" / "brands" / "gfx_brand" / "references" / "profile_grid.png"
        Image.new("RGB", (600, 800), (220, 220, 220)).save(pg_path)
        gc_3 = self.root / "grid_check_3.png"
        p = _run_cli("tools/video/video_brand_gfx.py", ["render-cover", "--brand", "gfx_brand", "--user-root", ur, "--image", str(cover_src), "--title", "Titolo Breve", "--out", str(cov_out), "--grid-check-out", str(gc_3), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertGreater(Image.open(gc_3).width, w2)

        # 5. render-video with overlays + verify-dir
        vid_out = self.root / "clip_gfx.mp4"
        ver_dir = self.root / "verify"
        p = _run_cli("tools/video/video_brand_gfx.py", ["render-video", "--video", str(self.video), "--plan", str(plan_path), "--overlays-dir", str(ov_dir), "--out", str(vid_out), "--verify-dir", str(ver_dir), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(vid_out.is_file())
        self.assertTrue((ver_dir / "verify_M1.png").is_file())

        # 6. render-video with 0 overlays -> clean copy
        empty_plan = self.root / "empty_plan.json"
        empty_plan.write_text(json.dumps({"items": []}), encoding="utf-8")
        vid_copy = self.root / "clip_copy.mp4"
        p = _run_cli("tools/video/video_brand_gfx.py", ["render-video", "--video", str(self.video), "--plan", str(empty_plan), "--overlays-dir", str(ov_dir), "--out", str(vid_copy), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["overlaysApplied"], 0)

        # 7. Refuses overwriting source video
        p_ovw = _run_cli("tools/video/video_brand_gfx.py", ["render-video", "--video", str(self.video), "--plan", str(empty_plan), "--overlays-dir", str(ov_dir), "--out", str(self.video), "--json"])
        self.assertEqual(p_ovw.returncode, 1)


# ---------------------------------------------------------------------------
# 4. Brand Analyzer
# ---------------------------------------------------------------------------

class TestBrandAnalyzer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_download_samples_guardrails(self) -> None:
        urls = self.root / "urls.txt"
        urls.write_text("# comment only\n\n", encoding="utf-8")
        out_dir = self.root / "dl"

        for bad_max in ("0", "11"):
            p = _run_cli("tools/video/brand_analyzer.py", ["download-samples", "--urls-file", str(urls), "--out-dir", str(out_dir), "--max-items", bad_max, "--json"])
            self.assertEqual(p.returncode, 1)

        p_neg = _run_cli("tools/video/brand_analyzer.py", ["download-samples", "--urls-file", str(urls), "--out-dir", str(out_dir), "--delay-sec", "-1", "--json"])
        self.assertEqual(p_neg.returncode, 1)

        p_empty = _run_cli("tools/video/brand_analyzer.py", ["download-samples", "--urls-file", str(urls), "--out-dir", str(out_dir), "--json"])
        self.assertEqual(p_empty.returncode, 1)

    def test_extract_analyze_visuals_captions_and_font_compare(self) -> None:
        # Empty folder errors
        empty_dir = self.root / "empty"
        empty_dir.mkdir()
        self.assertEqual(_run_cli("tools/video/brand_analyzer.py", ["extract-key-frames", "--input-dir", str(empty_dir), "--out-dir", str(self.root / "kf"), "--json"]).returncode, 1)
        self.assertEqual(_run_cli("tools/video/brand_analyzer.py", ["analyze-visuals", "--frames-dir", str(empty_dir), "--out", str(self.root / "vis.json"), "--json"]).returncode, 1)

        # Extract key frames from synthetic video
        vdir = self.root / "vids"
        _make_synthetic_mp4(vdir / "sample.mp4", width=360, height=640, duration=1.5, color="0x8B5A2B")
        kf_dir = self.root / "kf_out"
        p = _run_cli("tools/video/brand_analyzer.py", ["extract-key-frames", "--input-dir", str(vdir), "--out-dir", str(kf_dir), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        kf_data = json.loads(p.stdout)
        self.assertEqual(kf_data["dominantAspect"], "9:16")

        # Analyze visuals on 1 single solid-color image + grid-img dedup
        single_dir = self.root / "single_img"
        single_dir.mkdir()
        img1 = single_dir / "solid.png"
        Image.new("RGB", (120, 120), (180, 120, 80)).save(img1)
        vis_out = self.root / "vis_single.json"
        p = _run_cli("tools/video/brand_analyzer.py", ["analyze-visuals", "--frames-dir", str(single_dir), "--grid-img", str(img1), "--out", str(vis_out), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        vrep = json.loads(p.stdout)
        self.assertEqual(vrep["imagesAnalyzed"], 1)  # deduplicated
        self.assertGreaterEqual(vrep["wcagChecks"]["inkOnLight_vs_F4F1EC"], 4.5)

        # Analyze captions: no hashtags & no emojis
        posts_plain = self.root / "posts_plain.json"
        posts_plain.write_text(json.dumps({"handle": "@test", "posts": [{"caption": "Prima riga breve.\n\nSeconda riga pulita."}]}), encoding="utf-8")
        cap_out = self.root / "cap_plain.json"
        p = _run_cli("tools/video/brand_analyzer.py", ["analyze-captions", "--posts-json", str(posts_plain), "--out", str(cap_out), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        crep_stdout = json.loads(p.stdout)
        crep_file = json.loads(cap_out.read_text(encoding="utf-8"))
        self.assertEqual(crep_stdout["emojiStats"]["emojiPolicy"], "none")
        self.assertEqual(crep_stdout["hashtagStats"]["coreAlwaysInclude"], [])
        self.assertIn("sampleCaptionsMd", crep_file)
        self.assertTrue(Path(crep_file["sampleCaptionsMd"]).is_file())

        # font-compare with valid + missing candidate
        fc_out = self.root / "font_compare.png"
        p = _run_cli(
            "tools/video/brand_analyzer.py",
            ["font-compare", "--crop-img", str(img1), "--sample-text", "Titolo Test", "--candidates", "georgia.ttf,NonExistentFont999.ttf", "--out", str(fc_out), "--json"],
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(fc_out.is_file())


# ---------------------------------------------------------------------------
# 5. Video Social Pack
# ---------------------------------------------------------------------------

class TestVideoSocialPack(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.user_root = self.root / "back-office-utente-sp"
        self.user_root.mkdir(parents=True)
        _run_cli(
            "tools/video/brand_manager.py",
            [
                "create", "--brand", "sp_brand", "--from-archetype", "editorial_warm",
                "--json-file", '{"socialVoice":{"hashtags":{"minCount":2,"maxCount":5,"coreAlwaysInclude":["#CoreTag"]},"youtubeMeta":{"defaultDescriptionFooter":"Iscriviti al canale."}}}',
                "--user-root", str(self.user_root), "--json",
            ],
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extract_chapters_edge_cases(self) -> None:
        # 1. With deletedSegments compensation + out-of-range marker
        edl = {
            "keptSegments": [
                {"startSec": 0.0, "endSec": 10.0, "durationSec": 10.0},
                {"startSec": 20.0, "endSec": 35.0, "durationSec": 15.0},
            ],
            "markers": [
                {"id": "M1", "timeSec": 2.0, "label": "[CHAPTER] Apertura"},
                {"id": "M2", "timeSec": 15.0, "label": "[CHAPTER] Eliminato"},
                {"id": "M3", "timeSec": 25.0, "label": "[CHAPTER] Ripresa"},
                {"id": "M4", "timeSec": 99.0, "label": "[CHAPTER] Fuori Range"},
            ],
        }
        res = video_social_pack.extract_chapters_from_edl(edl)
        self.assertEqual(len(res["droppedMarkers"]), 2)
        self.assertEqual(res["chapters"][0]["timestamp"], "00:00")  # synthetic Introduzione
        self.assertEqual(res["chapters"][1]["timestamp"], "00:02")
        self.assertEqual(res["chapters"][2]["timestamp"], "00:15")  # 25s - 10s deleted = 15s

        # 2. EDL without keptSegments
        res_no_kept = video_social_pack.extract_chapters_from_edl({"markers": [{"timeSec": 0.0, "label": "[CHAPTER] Start"}]})
        self.assertEqual(res_no_kept["chaptersCount"], 1)

        # 3. All markers in deletedSegments -> fallback to Parte 1 / Parte 2 (unsorted, no durationSec)
        res_fb = video_social_pack.extract_chapters_from_edl(
            {
                "keptSegments": [{"startSec": 20.0, "endSec": 30.0}, {"startSec": 0.0, "endSec": 10.0}],
                "markers": [{"timeSec": 15.0, "label": "[CHAPTER] Gone"}],
            }
        )
        self.assertEqual([c["title"] for c in res_fb["chapters"]], ["Parte 1", "Parte 2"])
        self.assertEqual(res_fb["chapters"][1]["timestamp"], "00:10")

    def test_validate_and_export_ig_tiktok_youtube(self) -> None:
        ur = str(self.user_root)
        # Hashtag deduplication & normalization
        self.assertEqual(video_social_pack._normalize_hashtags(["#CoreTag", "coretag", "##CoreTag", "#", "  tag 2 "]), ["#CoreTag", "#tag2"])

        # YouTube title > 65 warning vs > 100 error + forbidden word
        prof_yt = bs.load_effective_profile("sp_brand", "yt_long_16x9", user_root=self.user_root)
        v_yt = video_social_pack.validate_social_pack(
            {
                "youtubeTitles": ["A" * 70, "B" * 105],
                "youtubeDescription": "Testo con non crederai mai dentro.",
            },
            prof_yt,
        )
        self.assertFalse(v_yt["valid"])
        self.assertTrue(any("100 caratteri" in e for e in v_yt["errors"]))
        self.assertTrue(any("Espressione vietata" in e for e in v_yt["errors"]))
        self.assertTrue(any("65 caratteri" in w for w in v_yt["warnings"]))

        # YouTube Short with youtubeTags (no hashtags) -> valid
        prof_short = bs.load_effective_profile("sp_brand", "yt_short_9x16", user_root=self.user_root)
        v_short = video_social_pack.validate_social_pack({"youtubeTitles": ["Short Pulito"], "youtubeTags": ["musica"]}, prof_short)
        self.assertTrue(v_short["valid"], v_short["errors"])

        # Export IG Reel, TikTok, YouTube via CLI
        pack_ig = self.root / "pack_ig.json"
        pack_ig.write_text(
            json.dumps({"captions": [{"style": "Breve", "text": "Hook breve pulito."}], "hashtags": ["#CoreTag", "musica"]}),
            encoding="utf-8",
        )
        for fmt_id, tag in (("ig_reel_9x16", "ig"), ("tiktok_9x16", "tt")):
            out_md = self.root / f"{tag}_SOCIAL_PACK.md"
            out_js = self.root / f"{tag}_social_pack.json"
            p = _run_cli("tools/video/video_social_pack.py", ["export-pack", "--brand", "sp_brand", "--format", fmt_id, "--user-root", ur, "--pack-json", str(pack_ig), "--out-md", str(out_md), "--out-json", str(out_js), "--json"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("````text", out_md.read_text(encoding="utf-8"))

        pack_yt = self.root / "pack_yt.json"
        pack_yt.write_text(json.dumps({"youtubeTitles": ["Sessione Acustica"], "youtubeDescription": "Descrizione YT.", "youtubeTags": ["acustica"]}), encoding="utf-8")
        edl_yt = self.root / "yt_edl.json"
        edl_yt.write_text(json.dumps({"markers": [{"timeSec": 0.0, "label": "[CHAPTER] Intro"}]}), encoding="utf-8")
        yt_md = self.root / "yt_SOCIAL_PACK.md"
        yt_js = self.root / "yt_social_pack.json"
        p = _run_cli("tools/video/video_social_pack.py", ["export-pack", "--brand", "sp_brand", "--format", "yt_long_16x9", "--user-root", ur, "--pack-json", str(pack_yt), "--edl", str(edl_yt), "--out-md", str(yt_md), "--out-json", str(yt_js), "--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        md_txt = yt_md.read_text(encoding="utf-8")
        self.assertIn("00:00 Intro", md_txt)
        self.assertIn("Iscriviti al canale.", md_txt)


# ---------------------------------------------------------------------------
# 6. Integrated Tools & Video Studio EDL
# ---------------------------------------------------------------------------

class TestIntegratedToolsAndStudioEDL(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.user_root = self.root / "back-office-utente-int"
        self.user_root.mkdir(parents=True)
        _run_cli(
            "tools/video/brand_manager.py",
            ["create", "--brand", "int_brand", "--from-archetype", "luxury_minimal", "--user-root", str(self.user_root), "--json"],
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parse_aspect(self) -> None:
        self.assertEqual(vcommon.parse_aspect("16:9"), (1920, 1080))
        self.assertEqual(vcommon.parse_aspect("3:4"), (1080, 1440))
        self.assertEqual(vcommon.parse_aspect("9:16"), (1080, 1920))
        self.assertEqual(vcommon.parse_aspect("4:5"), (1080, 1350))
        self.assertEqual(vcommon.parse_aspect("1:1"), (1080, 1080))
        self.assertEqual(vcommon.parse_aspect("720x1280"), (720, 1280))
        with self.assertRaises(ValueError):
            vcommon.parse_aspect("invalid")

    def test_outpaint_reframe_and_audio_sync_brand_defaults(self) -> None:
        # video_vertical_outpaint defaults (luxury_minimal blurSigma=34.0 vs CLI override)
        ns = argparse.Namespace(brand="int_brand", format_id="ig_reel_9x16", user_root=str(self.user_root), aspect=None, blur_sigma=None, fade_in_dur=None, fade_out_dur=None, quality=None)
        video_vertical_outpaint._apply_brand_defaults(ns)
        self.assertEqual(ns.aspect, "9:16")
        self.assertAlmostEqual(ns.blur_sigma, 34.0)
        self.assertAlmostEqual(ns.fade_in_dur, 1.4)

        ns_cli = argparse.Namespace(brand="int_brand", format_id="ig_reel_9x16", user_root=str(self.user_root), aspect="4:5", blur_sigma=20.0, fade_in_dur=0.5, fade_out_dur=0.5, quality="master")
        video_vertical_outpaint._apply_brand_defaults(ns_cli)
        self.assertEqual(ns_cli.aspect, "4:5")
        self.assertAlmostEqual(ns_cli.blur_sigma, 20.0)
        self.assertEqual(ns_cli.quality, "master")

        # video_dynamic_reframe defaults (luxury_minimal maxZoom=1.38)
        ns_tr = argparse.Namespace(brand="int_brand", format_id="ig_reel_9x16", user_root=str(self.user_root), max_zoom=None, margin=None, env_sec=None, smooth_sec=None)
        video_dynamic_reframe._apply_brand_tracking_defaults(ns_tr)
        self.assertAlmostEqual(ns_tr.max_zoom, 1.38)

        # video_audio_sync lut3d escaping with Windows drive, spaces & apostrophe (REAL FFmpeg check!)
        lut_dir = self.user_root / "video" / "brands" / "int_brand" / "assets" / "luts" / "dir with spaces"
        lut_file = _make_identity_cube(lut_dir / "l'amore.cube")
        esc = video_audio_sync._escape_ffmpeg_filter_path(lut_file)
        ff = vcommon.get_ffmpeg()
        proc = subprocess.run(
            [ff, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=0.1", "-filter_complex", f"[0:v]lut3d='{esc}'[outv]", "-map", "[outv]", "-f", "null", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"FFmpeg lut3d failed: {proc.stderr}")

        # Update brand with lutRef + colorGradeVf and verify _apply_brand_audio_grade_defaults
        b_path = self.user_root / "video" / "brands" / "int_brand" / "brand.json"
        b_data = json.loads(b_path.read_text(encoding="utf-8-sig"))
        b_data["videoDefaults"]["colorGradeVf"] = "eq=contrast=1.02"
        b_data["videoDefaults"]["lutRef"] = "assets/luts/dir with spaces/l'amore.cube"
        bs.atomic_write_json(b_path, b_data)

        ns_au = argparse.Namespace(brand="int_brand", format_id="ig_reel_9x16", user_root=str(self.user_root), fade_in=None, fade_out=None, grade_vf=None, grade=False)
        video_audio_sync._apply_brand_audio_grade_defaults(ns_au)
        self.assertTrue(ns_au.grade)
        self.assertIn("eq=contrast=1.02", ns_au.grade_vf)
        self.assertIn("lut3d='", ns_au.grade_vf)

    def test_video_studio_edl_brand_and_roles(self) -> None:
        vid = _make_synthetic_mp4(self.root / "studio.mp4", width=320, height=240, duration=1.5)
        out_dir = self.root / "edl_out"
        res = video_studio_engine.action_export_edl_bundle(
            {
                "source_path": str(vid),
                "out_dir": str(out_dir),
                "edl": {
                    "brandId": "int_brand",
                    "formatId": "ig_reel_9x16",
                    "markers": [
                        {"id": "M1", "timeSec": 0.2, "label": "[TITLE] Apertura"},
                        {"id": "M2", "timeSec": 0.8, "label": "Senza prefisso", "role": "lower_third"},
                    ],
                    "annotations": [
                        {"id": "A1", "timeSec": 0.5, "label": "[CALLOUT] Nota", "x": 0.2, "y": 0.2, "w": 0.2, "h": 0.2},
                    ],
                },
            }
        )
        self.assertTrue(res["ok"])
        bundle = res["bundle"]
        self.assertEqual(bundle["schemaVersion"], "1.0")
        self.assertEqual(bundle["brandId"], "int_brand")
        self.assertEqual(bundle["formatId"], "ig_reel_9x16")
        self.assertEqual(bundle["markers"][0]["role"], "opening_title")
        self.assertEqual(bundle["markers"][1]["role"], "lower_third")
        self.assertEqual(bundle["annotations"][0]["role"], "callout")


# ---------------------------------------------------------------------------
# 7. Skills CLI Coherence
# ---------------------------------------------------------------------------

class TestSkillsCLICoherence(unittest.TestCase):
    def test_documented_cli_commands_parse_cleanly(self) -> None:
        parsers = {
            "tools/video/brand_manager.py": brand_manager.build_parser(),
            "tools/video/video_brand_gfx.py": video_brand_gfx.build_parser(),
            "tools/video/brand_analyzer.py": brand_analyzer.build_parser(),
            "tools/video/video_social_pack.py": video_social_pack.build_parser(),
        }
        skill_files = [
            ENGINE_ROOT / "Skills" / "video" / "05_TESTI_GRAFICA_SOTTOTITOLI.md",
            ENGINE_ROOT / "Skills" / "video" / "06_BRAND_IDENTITY.md",
            ENGINE_ROOT / "Skills" / "video" / "07_SOCIAL_PACKAGING.md",
        ]
        checked = 0
        for sf in skill_files:
            text = sf.read_text(encoding="utf-8")
            for line in text.splitlines():
                s = line.strip()
                if not s.startswith("python tools/video/"):
                    continue
                tokens = shlex.split(s)
                script = tokens[1]
                if script not in parsers:
                    continue
                cli_args = tokens[2:]
                with self.subTest(skill=sf.name, cmd=s):
                    parsed = parsers[script].parse_args(cli_args)
                    self.assertIsNotNone(parsed)
                    checked += 1
        self.assertGreaterEqual(checked, 18)


if __name__ == "__main__":
    unittest.main(verbosity=2)
