#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_resolve_uploaded_attachment.py
-----------------------------------------
Test end-to-end per `tools/resolve_uploaded_attachment.py` e integrazione in
`.agents/hooks/sidecar_context_hook.py`.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

WORKSPACE_DIR = Path(__file__).resolve().parent.parent
HOOK_SCRIPT = WORKSPACE_DIR / ".agents" / "hooks" / "sidecar_context_hook.py"
CLI_SCRIPT = WORKSPACE_DIR / "tools" / "resolve_uploaded_attachment.py"
STRESS_DOCX = Path(r"D:\Documenti\Back-Office Documenti\stress_test_wysiwyg\stress_word.docx")

if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))

from tools import resolve_uploaded_attachment as resolver


def _run_hook(payload, base_url="http://127.0.0.1:3016"):
    env = os.environ.copy()
    env["BACKOFFICE_SIDECAR_URL"] = base_url
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=5.0,
    )
    elapsed = time.monotonic() - t0
    if proc.returncode != 0:
        raise AssertionError(f"Hook exited {proc.returncode}: stderr={proc.stderr}")
    raw = proc.stdout.strip()
    return (json.loads(raw) if raw else {}), elapsed


def _seed_state(art_dir: Path):
    sf = art_dir / "scratch" / ".sidecar_context_hook_state.json"
    sf.parent.mkdir(parents=True, exist_ok=True)
    sf.write_text(
        json.dumps(
            {
                "last_doc_key": None,
                "last_user_dirty": False,
                "last_sel_text": "",
                "last_mirror_sel_range": "",
                "last_cursor_key": "",
                "last_media_step_index": -1,
                "seen_uploads": [],
                "skip_service_chat": False,
            }
        ),
        encoding="utf-8",
    )
    return sf


def _write_transcript(path: Path, step_index: int, media_paths):
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "step_index": step_index,
        "type": "USER_INPUT",
        "content": "<USER_REQUEST>apri</USER_REQUEST>",
        "media": [
            {"mime_type": "application/octet-stream", "uri": str(p).replace("\\", "/")}
            for p in media_paths
        ],
    }
    path.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")


class TestResolveUploadedAttachment(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="test_upload_resolver_"))
        self.art_dir = self.tmp / "artifacts"
        self.uploads_dir = self.art_dir / ".user_uploaded"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.transcript = self.art_dir / ".system_generated" / "logs" / "transcript.jsonl"
        _seed_state(self.art_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_real_docx_hook_end_to_end_and_dedup(self):
        if not STRESS_DOCX.is_file():
            self.skipTest(f"File fixture assente: {STRESS_DOCX}")

        uploaded = self.uploads_dir / "media_test_1234.docx"
        shutil.copy2(STRESS_DOCX, uploaded)
        _write_transcript(self.transcript, 0, [uploaded])

        payload = {
            "conversationId": "conv-upload-test-1",
            "artifactDirectoryPath": str(self.art_dir),
            "transcriptPath": str(self.transcript),
            "invocationNum": 0,
        }

        res1, elapsed1 = _run_hook(payload, base_url="http://127.0.0.1:3016")
        self.assertLess(elapsed1, 1.5, f"Hook troppo lento: {elapsed1:.3f}s")
        self.assertIn("injectSteps", res1)
        msg1 = res1["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_UPLOADED_ATTACHMENTS]", msg1)
        self.assertIn("match=exact_sha256", msg1)
        self.assertIn("D:/Documenti/Back-Office Documenti/stress_test_wysiwyg/stress_word.docx", msg1)
        self.assertNotIn("_ref_renders/stress_word.pdf", msg1)
        self.assertIn(
            "sidecar://backoffice-suite/docx_preview/?file=D:/Documenti/Back-Office%20Documenti/stress_test_wysiwyg/stress_word.docx",
            msg1,
        )

        # Test 2: stessa invocazione / nessun nuovo allegato -> nessuna re-iniezione di [BACKOFFICE_UPLOADED_ATTACHMENTS]
        res2, elapsed2 = _run_hook(payload, base_url="http://127.0.0.1:3016")
        self.assertLess(elapsed2, 1.0)
        msg2 = ""
        if "injectSteps" in res2:
            msg2 = res2["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("[BACKOFFICE_UPLOADED_ATTACHMENTS]", msg2)

    def test_03_sidecar_offline_fallback(self):
        if not STRESS_DOCX.is_file():
            self.skipTest(f"File fixture assente: {STRESS_DOCX}")

        uploaded = self.uploads_dir / "media_offline_999.docx"
        shutil.copy2(STRESS_DOCX, uploaded)
        _write_transcript(self.transcript, 0, [uploaded])

        payload = {
            "conversationId": "conv-upload-offline",
            "artifactDirectoryPath": str(self.art_dir),
            "transcriptPath": str(self.transcript),
            "invocationNum": 0,
        }

        res, elapsed = _run_hook(payload, base_url="http://127.0.0.1:59999")
        self.assertLess(elapsed, 3.5, f"Hook offline troppo lento: {elapsed:.3f}s")
        self.assertIn("injectSteps", res)
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_UPLOADED_ATTACHMENTS]", msg)
        self.assertIn("stress_word.docx", msg)
        self.assertIn("match=exact_sha256", msg)

    def test_04_external_uploaded_only(self):
        unique_file = self.uploads_dir / "media_unique_only.docx"
        unique_file.write_bytes(b"UNIQUE_CONTENT_NON_EXISTING_IN_WORKSPACE_" + os.urandom(32))

        items = resolver.resolve_uploaded_files([unique_file], sidecar_online=False, budget_sec=0.5)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["match"], "uploaded_only")
        self.assertEqual(item["source"], "uploaded_only")
        self.assertIn("sidecar://backoffice-suite/docx_preview/?file=", item["preview_link"])
        self.assertIn("media_unique_only.docx", item["preview_link"])

    def test_05_multi_attachment_primary_vs_secondary(self):
        f1 = self.uploads_dir / "media_one.docx"
        f2 = self.uploads_dir / "media_two.xlsx"
        f1.write_bytes(b"DOCX_MULTI_1_" + os.urandom(16))
        f2.write_bytes(b"XLSX_MULTI_2_" + os.urandom(16))

        items = resolver.resolve_uploaded_files([f1, f2], sidecar_online=False, budget_sec=0.5)
        self.assertEqual(len(items), 2)
        self.assertIn("sidecar://backoffice-suite/docx_preview/?file=", items[0]["preview_link"])
        self.assertIn("http://127.0.0.1:3016/?file=", items[1]["preview_link"])

    def test_06_xml_sepa_fatturapa_eml_draft_and_media_filter(self):
        sepa_xml = self.uploads_dir / "media_sepa.xml"
        sepa_xml.write_text(
            '<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.03">'
            "<CstmrCdtTrfInitn></CstmrCdtTrfInitn></Document>",
            encoding="utf-8",
        )
        fp_xml = self.uploads_dir / "media_fattura.xml"
        fp_xml.write_text(
            '<?xml version="1.0"?><p:FatturaElettronica versione="FPR12"></p:FatturaElettronica>',
            encoding="utf-8",
        )
        draft_eml = self.uploads_dir / "media_draft.eml"
        draft_eml.write_text(
            "From: a@b.it\nTo: c@d.it\nSubject: Prova\nX-Unsent: 1\n\nCiao",
            encoding="utf-8",
        )
        normal_eml = self.uploads_dir / "media_normal.eml"
        normal_eml.write_text(
            "From: a@b.it\nTo: c@d.it\nSubject: Ricevuta\n\nCiao",
            encoding="utf-8",
        )
        img_png = self.uploads_dir / "media_shot.png"
        img_png.write_bytes(b"\x89PNG\r\n\x1a\n")
        aud_ogg = self.uploads_dir / "media_voice.ogg"
        aud_ogg.write_bytes(b"OggS")

        _write_transcript(self.transcript, 0, [img_png, aud_ogg])
        filtered, _ = resolver.extract_latest_turn_uploads(
            str(self.transcript), str(self.art_dir), {"last_media_step_index": -1, "seen_uploads": []}
        )
        filtered_names = {p.name for p in filtered}
        self.assertNotIn("media_shot.png", filtered_names)
        self.assertNotIn("media_voice.ogg", filtered_names)

        # Verifica subview e link
        items = resolver.resolve_uploaded_files(
            [sepa_xml, fp_xml, draft_eml, normal_eml], sidecar_online=False, budget_sec=0.5
        )
        by_name = {i["name"]: i for i in items}
        self.assertEqual(by_name["media_sepa.xml"]["subview"], "sepa")
        self.assertIn("&view=sepa", by_name["media_sepa.xml"]["preview_link"])
        self.assertIn("Verifica Distinta Bonifici SEPA", by_name["media_sepa.xml"]["preview_link"])

        self.assertEqual(by_name["media_fattura.xml"]["subview"], "fatturapa")
        self.assertIn("Visualizza Fattura Elettronica", by_name["media_fattura.xml"]["preview_link"])

        self.assertEqual(by_name["media_draft.eml"]["subview"], "eml_draft")
        self.assertIn("Visualizza Bozza Email", by_name["media_draft.eml"]["preview_link"])

        self.assertEqual(by_name["media_normal.eml"]["subview"], "eml")
        self.assertIn("Visualizza Email/PEC", by_name["media_normal.eml"]["preview_link"])

    def test_07_cli_one_shot_json(self):
        if not STRESS_DOCX.is_file():
            self.skipTest(f"File fixture assente: {STRESS_DOCX}")

        uploaded = self.uploads_dir / "media_cli.docx"
        shutil.copy2(STRESS_DOCX, uploaded)

        proc = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "--artifact-dir", str(self.art_dir), "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5.0,
        )
        self.assertEqual(proc.returncode, 0, f"CLI stderr={proc.stderr}")
        data = json.loads(proc.stdout)
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("count"), 1)
        self.assertEqual(data["items"][0]["match"], "exact_sha256")
        self.assertIn("stress_word.docx", data["items"][0]["resolved_path"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
