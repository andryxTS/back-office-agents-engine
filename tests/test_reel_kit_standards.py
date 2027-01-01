# -*- coding: utf-8 -*-
"""Unit tests for universal video standards and fixes in tools/video/reel_kit.py."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.video import reel_kit as rk  # noqa: E402
from tools.video._common import get_ffmpeg, probe_video  # noqa: E402


class TestReelKitStandards(unittest.TestCase):
    def test_build_audio_filter_chain(self) -> None:
        chain = rk.build_audio_filter_chain(
            audio_preset="acoustic_phone_warm",
            fade_in=0.1,
            fade_out=0.3,
            total_dur=10.0,
        )
        self.assertIn("lowshelf=f=135", chain)
        self.assertIn("loudnorm=I=-14", chain)
        self.assertIn("afade=t=in:st=0:d=0.100", chain)
        self.assertIn("afade=t=out:st=9.700:d=0.300", chain)

        voice = rk.build_audio_filter_chain(audio_preset="voice_clean")
        self.assertIn("highpass=f=70", voice)

        with self.assertRaises(ValueError):
            rk.build_audio_filter_chain(audio_preset="non_existent_preset")

    def test_render_lyric_cue_no_clipping_and_stroke(self) -> None:
        spec = rk.render_lyric_cue_2x(
            ["che mi guardi", "e mi dici dai, l'h"],
            anchor_x=1665,
            anchor_y=265,
            align="right",
            max_width=640,
            base_font_size=88,
            stroke_w=2.0,
            scrim_alpha=155,
            design_w=1920,
        )
        img = spec["image_2x"]
        arr = np.array(img, dtype=np.uint8)
        alpha = arr[:, :, 3]
        # Top and bottom edges must remain fully transparent (zero ascender/descender clipping)
        self.assertEqual(int(alpha[0, :].max()), 0)
        self.assertEqual(int(alpha[-1, :].max()), 0)
        self.assertGreater(int(alpha.max()), 200)

        sz = rk.check_boxes_in_safe_zone(1920, 1080, [("V1", spec["bbox_zoomed"])], profile_name="auto")
        self.assertTrue(sz["ok"], sz["warnings"])

    def test_render_album_lockup_auto_square_and_safe_zone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cover_path = os.path.join(tmp, "rect_cover.jpg")
            # Rectangular 320x180 cover (should auto center-crop to 1:1)
            rect = Image.new("RGB", (320, 180), (40, 20, 60))
            rect.save(cover_path, "JPEG")

            canvas, bbox = rk.render_album_lockup(
                cover_path=cover_path,
                author="Gio Evan",
                title="Regali fatti a mano",
                year=2020,
                x=108,
                y=120,
                cover_size=138,
                author_size=30,
                title_size=58,
                canvas_size=(1920, 1080),
            )
            self.assertEqual(canvas.size, (1920, 1080))
            self.assertEqual(bbox[0], 108)
            self.assertEqual(bbox[1], 120)
            self.assertGreater(bbox[2], 300)
            self.assertGreater(bbox[3], 240)

            sz = rk.check_boxes_in_safe_zone(1920, 1080, [("Lockup", bbox)], profile_name="youtube_16x9")
            self.assertTrue(sz["ok"], sz["warnings"])

    def test_save_qa_closeup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
            frame[200:350, 1100:1600] = (80, 120, 200)
            out_jpg = os.path.join(tmp, "qa_closeup.jpg")
            saved = rk.save_qa_closeup(frame, (1100, 200, 1600, 350), out_jpg, margin_px=40)
            self.assertTrue(os.path.isfile(saved))
            with Image.open(saved) as im:
                self.assertEqual(im.size, (580, 230))

    def test_render_video_stream_audio_defaults_and_presets(self) -> None:
        ff = get_ffmpeg()
        with tempfile.TemporaryDirectory() as tmp:
            src_video = os.path.join(tmp, "src_with_audio.mp4")
            subprocess.check_call([
                ff, "-y", "-hide_banner", "-v", "error", "-nostats",
                "-f", "lavfi", "-i", "color=c=#1c2331:s=640x360:r=25:d=1.5",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                "-shortest", src_video,
            ])
            meta_src = probe_video(src_video)
            self.assertTrue(meta_src["has_audio"])

            lyr = rk.render_lyric_cue_2x(
                ["Test di prova"],
                anchor_x=560,
                anchor_y=120,
                align="right",
                max_width=320,
                base_font_size=36,
                stroke_w=1.5,
                design_w=640,
            )
            overlays = [rk.make_lyric_overlay(0.1, 1.3, lyr, is_last=True)]

            # 1) Default audio_path=None preserves source audio
            out_default = os.path.join(tmp, "out_default.mp4")
            res1 = rk.render_video_stream(
                src_video, out_default, overlays,
                mode="preview", preview_short_side=360, allow_cloud=True,
            )
            self.assertTrue(res1["hasAudio"])
            self.assertTrue(probe_video(out_default)["has_audio"])

            # 2) Single-pass audio_preset + audio/video fades
            out_fx = os.path.join(tmp, "out_fx.mp4")
            res2 = rk.render_video_stream(
                src_video, out_fx, overlays,
                mode="preview", preview_short_side=360,
                audio_preset="acoustic_phone_warm",
                audio_fade_in=0.1, audio_fade_out=0.3,
                video_fade_in=0.1, video_fade_out=0.3,
                allow_cloud=True,
            )
            self.assertTrue(res2["hasAudio"])
            self.assertTrue(probe_video(out_fx)["has_audio"])

            # 3) Explicit mute_audio=True removes audio
            out_mute = os.path.join(tmp, "out_mute.mp4")
            res3 = rk.render_video_stream(
                src_video, out_mute, overlays,
                mode="preview", preview_short_side=360,
                mute_audio=True, allow_cloud=True,
            )
            self.assertFalse(res3["hasAudio"])
            self.assertFalse(probe_video(out_mute)["has_audio"])

            # 4) Explicit missing audio_path fails fast
            with self.assertRaises(FileNotFoundError):
                rk.render_video_stream(
                    src_video, os.path.join(tmp, "out_err.mp4"), overlays,
                    mode="preview", audio_path=os.path.join(tmp, "missing.m4a"),
                    allow_cloud=True,
                )


if __name__ == "__main__":
    unittest.main()
