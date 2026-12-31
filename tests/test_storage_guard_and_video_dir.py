#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for universal storage_guard, video:// mount, quickboot_manager, and video QA defaults."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ENGINE_ROOT = Path(__file__).resolve().parent.parent
if str(ENGINE_ROOT) not in sys.path:
    sys.path.insert(0, str(ENGINE_ROOT))

from tools import storage_guard, workspace_paths as wp  # noqa: E402
from tools.video import _common as video_common  # noqa: E402


def _make_isolated_user(tmp_path: Path, cloud_dir: Path) -> Path:
    user_root = tmp_path / "user_repo"
    cfg_dir = user_root / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    local_cfg = {
        "schema_version": "1.0",
        "machine_name": "TestPC",
        "os": "windows",
        "paths": {
            "cartella_documenti_lavoro": str(cloud_dir),
            "cartella_video": None,
            "archivio_nas": None,
            "scansioni_inbox": None,
        },
        "drive_mirror": {
            "enabled": True,
            "mode": "multi_source",
            "sources": {
                "documenti_lavoro": {
                    "local_path": str(cloud_dir),
                    "mode": "native_drive",
                    "enabled": True,
                }
            },
        },
    }
    (cfg_dir / "local_machine.json").write_text(json.dumps(local_cfg, indent=2), encoding="utf-8")

    profilo = json.loads((ENGINE_ROOT / "config" / "profilo_azienda.template.json").read_text(encoding="utf-8"))
    profilo["meta"]["onboarding_status"] = "CONFIGURATO"
    profilo["meta"]["profile_slug"] = "test"
    (cfg_dir / "profilo_azienda.json").write_text(json.dumps(profilo, indent=2), encoding="utf-8")
    return user_root


class TestStorageGuardAndVideoDir(unittest.TestCase):
    def setUp(self) -> None:
        self._old_video_env = os.environ.pop("BACKOFFICE_VIDEO_DIR", None)
        self._old_allow_env = os.environ.pop("BACKOFFICE_ALLOW_CLOUD_VIDEO", None)

    def tearDown(self) -> None:
        if self._old_video_env is not None:
            os.environ["BACKOFFICE_VIDEO_DIR"] = self._old_video_env
        else:
            os.environ.pop("BACKOFFICE_VIDEO_DIR", None)
        if self._old_allow_env is not None:
            os.environ["BACKOFFICE_ALLOW_CLOUD_VIDEO"] = self._old_allow_env
        else:
            os.environ.pop("BACKOFFICE_ALLOW_CLOUD_VIDEO", None)

    def test_video_dir_mount_and_uri_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cloud_dir = tmp_path / "Back-Office Documenti"
            cloud_dir.mkdir()
            user_root = _make_isolated_user(tmp_path, cloud_dir)

            self.assertIsNone(wp.get_video_dir(user_root=user_root))
            with self.assertRaises(wp.LocalMountUnavailableError) as ctx:
                wp.resolve_uri("video://clip.mp4", user_root=user_root)
            self.assertEqual(ctx.exception.mount, "video")

            local_video = tmp_path / "LocalVideo"
            res = storage_guard.set_video_dir(
                local_video,
                create=True,
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(local_video.is_dir())
            self.assertTrue(res["profilo_md_updated"])

            self.assertEqual(wp.get_video_dir(user_root=user_root), local_video)
            self.assertEqual(
                wp.resolve_uri("video://sub/clip.mp4", user_root=user_root),
                (local_video / "sub" / "clip.mp4").resolve(),
            )

            resolved_paths = wp.collect_resolved_paths(user_root=user_root)
            self.assertEqual(resolved_paths["local_mounts"]["video_dir"], str(local_video))

            md_text = (user_root / "config" / "PROFILO_AZIENDA.md").read_text(encoding="utf-8")
            self.assertIn("`video://`", md_text)
            self.assertIn("CONFIGURATO", md_text)

    def test_check_large_file_destination_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cloud_dir = tmp_path / "SyncedDocs"
            cloud_dir.mkdir()
            local_dir = tmp_path / "LocalOnly"
            local_dir.mkdir()
            user_root = _make_isolated_user(tmp_path, cloud_dir)

            # 1. Video inside cloud-synced folder -> BLOCKED
            r_vid_cloud = storage_guard.check_large_file_destination(
                cloud_dir / "Video_Telefono" / "test.mp4",
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertFalse(r_vid_cloud["allowed"])
            self.assertEqual(r_vid_cloud["error_code"], "CLOUD_SYNCED_DESTINATION")
            self.assertTrue(r_vid_cloud["is_video"])

            # 2. Heuristic OneDrive path -> BLOCKED
            r_onedrive = storage_guard.check_large_file_destination(
                tmp_path / "OneDrive" / "clip.mov",
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertFalse(r_onedrive["allowed"])
            self.assertEqual(r_onedrive["provider"], "cloud_heuristic")

            # 3. Large non-video file (>15 MB) in cloud -> BLOCKED
            r_big = storage_guard.check_large_file_destination(
                cloud_dir / "backup.zip",
                size_mb=42.5,
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertFalse(r_big["allowed"])
            self.assertTrue(r_big["is_large"])

            # 4. Normal MP3 song (<=15 MB) in cloud -> ALLOWED
            r_mp3 = storage_guard.check_large_file_destination(
                cloud_dir / "brano.mp3",
                size_mb=6.2,
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertTrue(r_mp3["allowed"])

            # 5. Office document in cloud -> ALLOWED
            r_docx = storage_guard.check_large_file_destination(
                cloud_dir / "preventivo.docx",
                size_mb=1.4,
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertTrue(r_docx["allowed"])

            # 6. Video and large file in local non-cloud folder -> ALLOWED
            r_vid_local = storage_guard.check_large_file_destination(
                local_dir / "master.mp4",
                size_mb=120.0,
                user_root=user_root,
                include_system_probes=False,
            )
            self.assertTrue(r_vid_local["allowed"])

    def test_cli_blocks_cloud_video_dir_and_accepts_local(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cloud_dir = tmp_path / "SyncedDrive"
            cloud_dir.mkdir()
            local_dir = tmp_path / "LocalVideo"
            user_root = _make_isolated_user(tmp_path, cloud_dir)

            script = str(ENGINE_ROOT / "tools" / "storage_guard.py")
            p_bad = subprocess.run(
                [sys.executable, script, "video-dir", "set", "--path", str(cloud_dir / "videos"), "--user-root", str(user_root), "--no-system-probes", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_bad.returncode, 2)
            self.assertFalse(json.loads(p_bad.stdout)["ok"])

            p_ok = subprocess.run(
                [sys.executable, script, "video-dir", "set", "--path", str(local_dir), "--create", "--user-root", str(user_root), "--no-system-probes", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_ok.returncode, 0)
            self.assertTrue(json.loads(p_ok.stdout)["ok"])
            self.assertTrue(local_dir.is_dir())

            p_chk_mp3 = subprocess.run(
                [sys.executable, script, "check-dest", "--path", str(cloud_dir / "song.mp3"), "--size-mb", "5", "--user-root", str(user_root), "--no-system-probes", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_chk_mp3.returncode, 0)

            p_chk_mp4 = subprocess.run(
                [sys.executable, script, "check-dest", "--path", str(cloud_dir / "reel.mp4"), "--user-root", str(user_root), "--no-system-probes", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_chk_mp4.returncode, 2)

    def test_quickboot_manager_cartella_video_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cloud_dir = tmp_path / "CloudWork"
            cloud_dir.mkdir()
            local_dir = tmp_path / "MyVideos"
            local_dir.mkdir()
            user_root = _make_isolated_user(tmp_path, cloud_dir)

            qm_path = ENGINE_ROOT / "Procedure" / "_sistema" / "SYS-000-quickboot-azienda" / "quickboot_manager.py"
            spec = importlib.util.spec_from_file_location("bo_qm_test", str(qm_path))
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.loader)
            qm = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(qm)

            with self.assertRaisesRegex(ValueError, "sincronizzata su cloud"):
                qm.set_local_path_field("cartella_video", str(cloud_dir / "sub"), user_root=user_root)

            res = qm.set_local_path_field("cartella_video", str(local_dir), user_root=user_root)
            self.assertTrue(res["success"])
            self.assertEqual(res["field"], "paths.cartella_video")

            st = qm.get_local_paths_status(user_root=user_root)
            self.assertEqual(st["video_dir"], str(local_dir))
            self.assertIn("video://", qm.format_local_paths_show(st))

    def test_assert_safe_video_output_path_and_allow_cloud(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cloud_dir = tmp_path / "CloudWork"
            cloud_dir.mkdir()
            user_root = _make_isolated_user(tmp_path, cloud_dir)

            with self.assertRaisesRegex(RuntimeError, r"\[CLOUD_SYNCED_VIDEO_DEST\]"):
                video_common.assert_safe_video_output_path(str(cloud_dir / "out.mp4"), user_root=str(user_root))

            # Override via allow_cloud
            video_common.assert_safe_video_output_path(
                str(cloud_dir / "out.mp4"),
                allow_cloud=True,
                user_root=str(user_root),
            )

    def test_reel_kit_contact_sheet_defaults_to_jpg(self) -> None:
        from tools.video import reel_kit as rk

        with tempfile.TemporaryDirectory() as td:
            dummy = np.full((320, 180, 3), 64, dtype=np.uint8)
            jpg_sheets = rk.render_qa_contact_sheet([("00:01 A", dummy), ("00:02 B", dummy)], td, prefix="qa_def")
            self.assertEqual(len(jpg_sheets), 1)
            self.assertTrue(jpg_sheets[0].endswith(".jpg"))
            self.assertTrue(os.path.isfile(jpg_sheets[0]))

            png_sheets = rk.render_qa_contact_sheet(
                [("00:01 A", dummy)], td, prefix="qa_png", img_format="png"
            )
            self.assertEqual(len(png_sheets), 1)
            self.assertTrue(png_sheets[0].endswith(".png"))
            self.assertTrue(os.path.isfile(png_sheets[0]))


if __name__ == "__main__":
    unittest.main()
