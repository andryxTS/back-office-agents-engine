#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test mirati per UX Download stile browser nel sidecar e coerenza setup remoto PDF."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SIDECAR_DIR = REPO_ROOT / "docx_preview_sidecar"


class TestSidecarDownloadUx(unittest.TestCase):
    def test_node_check_sidecar_and_shared_nav(self) -> None:
        for rel in ("docx_preview_sidecar/server.mjs", "docx_preview_sidecar/shared_nav.js"):
            proc = subprocess.run(
                ["node", "--check", str(REPO_ROOT / rel)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"node --check fallito per {rel}: {proc.stderr}")

    def test_shared_nav_exposes_download_helpers(self) -> None:
        txt = (SIDECAR_DIR / "shared_nav.js").read_text(encoding="utf-8")
        self.assertIn("downloadFile: downloadFile", txt)
        self.assertIn("openNativeFile: openNativeFile", txt)
        self.assertIn("revealFileInExplorer: revealFileInExplorer", txt)
        self.assertIn("showDownloadToast: showDownloadToast", txt)
        self.assertIn("api/open-native?file=", txt)
        self.assertIn("api/reveal?file=", txt)
        self.assertIn("Apri file", txt)
        self.assertIn("Apri cartella", txt)

    def test_viewers_have_unified_os_actions_and_no_broken_folder_buttons(self) -> None:
        excel_txt = (SIDECAR_DIR / "excel_editor.html").read_text(encoding="utf-8")
        self.assertIn('id="btnOpenNative"', excel_txt)
        self.assertIn('id="btnRevealFolder"', excel_txt)
        self.assertIn('id="btnDownload"', excel_txt)
        self.assertNotIn('id="btnBrowseNative"', excel_txt)
        self.assertIn("AntigravitySidecarNav.openNativeFile", excel_txt)
        self.assertIn("AntigravitySidecarNav.revealFileInExplorer", excel_txt)

        word_txt = (SIDECAR_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="btn-open-native"', word_txt)
        self.assertIn('id="btn-reveal-folder"', word_txt)
        self.assertIn('id="btn-download"', word_txt)
        self.assertNotIn('id="btn-open-local"', word_txt)
        self.assertNotIn("triggerFileInput()", word_txt)
        self.assertIn("AntigravitySidecarNav.openNativeFile", word_txt)
        self.assertIn("AntigravitySidecarNav.revealFileInExplorer", word_txt)

        pdf_txt = (SIDECAR_DIR / "pdf_editor.html").read_text(encoding="utf-8")
        self.assertIn('id="btnOpenNative"', pdf_txt)
        self.assertIn('id="btnRevealFolder"', pdf_txt)
        self.assertIn('id="btnDownloadTop"', pdf_txt)
        self.assertIn("AntigravitySidecarNav.openNativeFile", pdf_txt)
        self.assertIn("AntigravitySidecarNav.revealFileInExplorer", pdf_txt)

    def test_excel_live_reload_and_no_store_headers(self) -> None:
        excel_txt = (SIDECAR_DIR / "excel_editor.html").read_text(encoding="utf-8")
        self.assertIn("AntigravitySidecarNav.onSse('file_changed'", excel_txt)
        self.assertIn("cache: 'no-store'", excel_txt)
        self.assertIn("diskBaseline", excel_txt)
        self.assertIn("handleExternalDiskUpdate", excel_txt)
        self.assertIn("intervallo ${ssState.rangeRef}): ", excel_txt)
        self.assertIn("cella ${ssState.activeCoord}): ", excel_txt)
        self.assertNotIn("> ${quote}", excel_txt)

        server_txt = (SIDECAR_DIR / "server.mjs").read_text(encoding="utf-8")
        self.assertIn("'Cache-Control': 'no-store, no-cache, must-revalidate'", server_txt)
        self.assertIn("originClientId", server_txt)

        rule_txt = (REPO_ROOT / ".agents" / "rules" / "apertura-rapida-sidecar.md").read_text(encoding="utf-8")
        self.assertIn("DIVIETO di `bo_file_card`", rule_txt)

    def test_all_viewers_wired_to_download_helper(self) -> None:
        for name in (
            "pdf_editor.html",
            "index.html",
            "excel_editor.html",
            "eml_viewer.html",
            "ics_viewer.html",
            "vcf_viewer.html",
        ):
            txt = (SIDECAR_DIR / name).read_text(encoding="utf-8")
            self.assertIn(
                "AntigravitySidecarNav.downloadFile",
                txt,
                f"{name} non invoca AntigravitySidecarNav.downloadFile",
            )
        pdf_txt = (SIDECAR_DIR / "pdf_editor.html").read_text(encoding="utf-8")
        self.assertIn('id="btnStudioDownload"', pdf_txt)
        excel_txt = (SIDECAR_DIR / "excel_editor.html").read_text(encoding="utf-8")
        self.assertIn('id="btnDownload"', excel_txt)
        self.assertIn("btnDownload.style.display = 'none'", excel_txt)

    def test_reveal_file_copy_downloads_returns_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "__agy_dl_test_sample.txt"
            src.write_text("contenuto test download", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "tools" / "reveal_file.py"), "copy-downloads", str(src)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            data = json.loads(proc.stdout)
            dest_path = Path(data["dest_path"])
            try:
                self.assertTrue(data["ok"])
                self.assertTrue(dest_path.is_file())
                self.assertGreater(data["size"], 0)
                self.assertEqual(data["size"], src.stat().st_size)
                self.assertTrue(data["dest_name"])
                self.assertTrue(data["downloads_dir"])
            finally:
                if dest_path.exists():
                    dest_path.unlink()

    def test_remote_setup_wizard_installs_canonical_pdf_stack(self) -> None:
        ps1 = REPO_ROOT / "installer" / "setup_wizard.ps1"
        txt = ps1.read_text(encoding="utf-8")
        self.assertIn("pymupdf openpyxl python-docx", txt)
        self.assertNotIn("pypdf openpyxl", txt)

        if sys.platform == "win32":
            check_cmd = (
                "$errs = $null; "
                f"[System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errs) | Out-Null; "
                "if ($errs -and $errs.Count -gt 0) { $errs | ForEach-Object { Write-Error $_.Message }; exit 1 } "
                "else { Write-Output 'PS_OK' }"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", check_cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_agents_md_under_budget(self) -> None:
        size = (REPO_ROOT / "AGENTS.md").stat().st_size
        self.assertLess(size, 20480, f"AGENTS.md supera 20 KB: {size} byte")


if __name__ == "__main__":
    unittest.main()
