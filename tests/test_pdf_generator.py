#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test automatici per tools/pdf_generator.py (PyMuPDF Story canonico)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "tools" / "pdf_generator.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        check=False,
    )


class TestPdfGenerator(unittest.TestCase):
    def test_check_json(self) -> None:
        proc = _run_cli("check", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["engine"], "pymupdf")
        self.assertTrue(data["story_supported"])

    def test_render_html_italian_unicode_and_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            html_file = tdir / "doc.html"
            out_pdf = tdir / "out.pdf"
            html_file.write_text(
                "<h1>Preventivo Società &amp; Qualità</h1>"
                "<p>Accenti: àèéìòù — Prezzo netto: € 1.250,00</p>"
                "<table><thead><tr><th>Voce</th><th>Importo</th></tr></thead>"
                "<tbody><tr><td>Consulenza</td><td>€ 1.000,00</td></tr>"
                "<tr><td>Setup</td><td>€ 250,00</td></tr></tbody></table>",
                encoding="utf-8",
            )
            proc = _run_cli("render", "--html-file", str(html_file), "--out", str(out_pdf), "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["pages"], 1)
            self.assertTrue(out_pdf.is_file())

            doc = pymupdf.open(str(out_pdf))
            try:
                txt = "\n".join(p.get_text() for p in doc)
            finally:
                doc.close()
            self.assertIn("àèéìòù", txt)
            self.assertIn("€", txt)
            self.assertIn("Consulenza", txt)
            self.assertIn("1.250,00", txt)

    def test_render_markdown_header_footer_page_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            md_file = tdir / "report.md"
            out_pdf = tdir / "report.pdf"
            sections = [
                "# Report Mensile",
                "Riepilogo con **grassetto**, *corsivo* e `codice`.",
                "| Mese | Totale |",
                "| --- | ---: |",
                "| Gennaio | € 500,00 |",
                "| Febbraio | € 750,00 |",
                "",
            ]
            # Forza almeno 2 pagine per verificare numerazione
            for idx in range(1, 55):
                sections.append(f"- Punto elenco numero {idx} con verifica impaginazione àèéìòù.")
            md_file.write_text("\n".join(sections), encoding="utf-8")

            proc = _run_cli(
                "render",
                "--md-file", str(md_file),
                "--out", str(out_pdf),
                "--title", "Report Mensile Test",
                "--header", "Azienda Demo S.r.l.",
                "--footer", "Documento riservato €",
                "--page-numbers",
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertGreaterEqual(data["pages"], 2)

            doc = pymupdf.open(str(out_pdf))
            try:
                self.assertEqual((doc.metadata or {}).get("title"), "Report Mensile Test")
                p1_txt = doc[0].get_text()
                p2_txt = doc[1].get_text()
            finally:
                doc.close()
            self.assertIn("Azienda Demo S.r.l.", p1_txt)
            self.assertIn("Documento riservato €", p1_txt)
            self.assertIn(f"Pagina 1 di {data['pages']}", p1_txt)
            self.assertIn(f"Pagina 2 di {data['pages']}", p2_txt)

    def test_render_landscape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "land.pdf"
            proc = _run_cli(
                "render",
                "--html", "<h1>Tabella Orizzontale</h1><p>Contenuto</p>",
                "--orientation", "landscape",
                "--out", str(out_pdf),
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            doc = pymupdf.open(str(out_pdf))
            try:
                rect = doc[0].rect
                self.assertGreater(rect.width, rect.height)
            finally:
                doc.close()

    def test_render_with_base_dir_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            img_path = tdir / "logo.png"
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
            pix.set_rect(pix.irect, (27, 54, 93))
            pix.save(str(img_path))

            html_file = tdir / "with_img.html"
            out_pdf = tdir / "with_img.pdf"
            html_file.write_text(
                '<h1>Logo</h1><p><img src="logo.png" width="40" height="40" /></p>',
                encoding="utf-8",
            )
            proc = _run_cli(
                "render",
                "--html-file", str(html_file),
                "--base-dir", str(tdir),
                "--out", str(out_pdf),
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            doc = pymupdf.open(str(out_pdf))
            try:
                self.assertGreaterEqual(len(doc[0].get_images()), 1)
            finally:
                doc.close()

    def test_backup_on_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "dup.pdf"
            bak_pdf = Path(tmp) / "dup.pdf.bak"
            r1 = _run_cli("render", "--html", "<p>Versione 1</p>", "--out", str(out_pdf), "--json")
            self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)
            self.assertFalse(bak_pdf.exists())
            r2 = _run_cli("render", "--html", "<p>Versione 2</p>", "--out", str(out_pdf), "--json")
            self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)
            self.assertTrue(bak_pdf.is_file())
            data = json.loads(r2.stdout)
            self.assertEqual(Path(data["backup_path"]), bak_pdf.resolve())


if __name__ == "__main__":
    unittest.main()
