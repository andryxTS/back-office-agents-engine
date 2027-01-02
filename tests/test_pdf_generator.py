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

    def _vertical_table_xs(self, pdf_path: Path) -> list[float]:
        doc = pymupdf.open(str(pdf_path))
        try:
            page = doc[0]
            # Filtra solo i bordi verticali sottili della tabella (width <= 2pt, escludendo glifi font come clip/fill)
            raw_xs = sorted(
                set(
                    round(d["rect"].x0, 2)
                    for d in page.get_drawings()
                    if d["rect"].height > 5.0 and d["rect"].width <= 2.0
                )
            )
            merged: list[float] = []
            for x in raw_xs:
                if not merged or (x - merged[-1]) > 3.0:
                    merged.append(x)
            return merged
        finally:
            doc.close()

    def test_html_table_percentage_and_colgroup_widths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # 1) th con width:25% / 75%
            out1 = tdir / "pct.pdf"
            html1 = (
                "<table><tr><th style='width:25%'>Voce</th><th style='width:75%'>Dettaglio</th></tr>"
                "<tr><td>A</td><td>Descrizione lunga che occupa tre quarti dello spazio utile</td></tr></table>"
            )
            r1 = _run_cli("render", "--html", html1, "--out", str(out1), "--json")
            self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)
            xs1 = self._vertical_table_xs(out1)
            self.assertEqual(len(xs1), 3, f"Bordi attesi 3, trovati: {xs1}")
            w1 = xs1[2] - xs1[0]
            ratio1 = (xs1[1] - xs1[0]) / w1
            self.assertAlmostEqual(ratio1, 0.25, delta=0.02, msg=f"Ratio 25% atteso, ottenuto {ratio1:.3f} (xs={xs1})")
            self.assertLessEqual(xs1[2], 595.0 - 36.0 + 1.5, f"Overflow destro rilevato: {xs1}")

            # 2) colgroup con col width:22% / 78%
            out2 = tdir / "colgroup.pdf"
            html2 = (
                "<table><colgroup><col style='width:22%'/><col style='width:78%'/></colgroup>"
                "<tr><th>Ambito</th><th>Descrizione</th></tr>"
                "<tr><td>Email</td><td>Testo descrittivo molto lungo sulla seconda colonna</td></tr></table>"
            )
            r2 = _run_cli("render", "--html", html2, "--out", str(out2), "--json")
            self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)
            xs2 = self._vertical_table_xs(out2)
            self.assertEqual(len(xs2), 3, f"Bordi attesi 3, trovati: {xs2}")
            w2 = xs2[2] - xs2[0]
            ratio2 = (xs2[1] - xs2[0]) / w2
            self.assertAlmostEqual(ratio2, 0.22, delta=0.02, msg=f"Ratio 22% atteso, ottenuto {ratio2:.3f} (xs={xs2})")
            self.assertLessEqual(xs2[2], 595.0 - 36.0 + 1.5, f"Overflow destro rilevato: {xs2}")

    def test_markdown_table_auto_column_widths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "md_tbl.pdf"
            md = (
                "| Ambito | Descrizione operativa |\n"
                "| --- | --- |\n"
                "| Documenti | Redige, compila e modifica Word, Excel/CSV, PDF, fatture elettroniche e Google Docs/Sheets |\n"
                "| Email | Collega caselle aziendali, PEC, Gmail, agenda e chat preparando bozze di risposta sicure |\n"
            )
            r = _run_cli("render", "--md", md, "--out", str(out_pdf), "--json")
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            xs = self._vertical_table_xs(out_pdf)
            self.assertEqual(len(xs), 3, f"Bordi attesi 3, trovati: {xs}")
            ratio = (xs[1] - xs[0]) / (xs[2] - xs[0])
            self.assertLess(ratio, 0.35, f"Prima colonna troppo larga (attesa <35%): {ratio:.3f} (xs={xs})")
            self.assertLessEqual(xs[2], 595.0 - 36.0 + 1.5, f"Overflow destro rilevato: {xs}")

    def test_explicit_pt_table_widths_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            html_file = tdir / "pt_tbl.html"
            out_pdf = tdir / "pt_tbl.pdf"
            html_file.write_text(
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                "<style>body{margin:0;padding:0;}table{border-collapse:collapse;width:100%;}"
                "td{padding:4pt 6pt;border:0.6pt solid #999;}</style></head><body>"
                "<table><tr><td style='width:107pt;'>Etichetta</td>"
                "<td style='width:398pt;'>Valore con larghezza esplicita in punti PDF</td></tr></table>"
                "</body></html>",
                encoding="utf-8",
            )
            r = _run_cli(
                "render", "--html-file", str(html_file), "--out", str(out_pdf),
                "--margin", "34,30,34,30", "--no-default-css", "--json",
            )
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            xs = self._vertical_table_xs(out_pdf)
            self.assertEqual(len(xs), 3, f"Bordi attesi 3, trovati: {xs}")
            # 107pt content + 12pt padding + bordo = ~120-122pt (non viene ricalcolato in 50/50 = ~267pt)
            col1_w = xs[1] - xs[0]
            self.assertAlmostEqual(col1_w, 120.5, delta=3.0, msg=f"Colonna pt non preservata: {col1_w:.2f}pt")

    def test_long_footer_with_page_numbers_single_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "ftr.pdf"
            footer_txt = "Andrea Sergon · Consulenza AI · Tel/WhatsApp +39 340 938 2750 · sergon.andrea@gmail.com"
            r = _run_cli(
                "render",
                "--html", "<p>Corpo documento di prova.</p>",
                "--footer", footer_txt,
                "--page-numbers",
                "--out", str(out_pdf),
                "--json",
            )
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            doc = pymupdf.open(str(out_pdf))
            try:
                page = doc[0]
                words = page.get_text("words")
                ftr_words = [w for w in words if w[1] > page.rect.height - 45.0]
                ys = sorted(set(round(w[1], 1) for w in ftr_words))
                self.assertTrue(ftr_words, "Parole footer non trovate")
                self.assertEqual(len(ys), 1, f"Footer spezzato su più righe: y={ys}, words={[w[4] for w in ftr_words]}")
            finally:
                doc.close()

    def test_pdf_compact_size_with_subset_fonts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "compact.pdf"
            r = _run_cli(
                "render",
                "--html", "<h1>Titolo</h1><p>Testo <strong>grassetto</strong> e <em>corsivo</em> € 100.</p>",
                "--out", str(out_pdf),
                "--json",
            )
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            self.assertLess(out_pdf.stat().st_size, 250_000)

    def test_background_none_does_not_render_black_fill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            html_file = tdir / "bg_none.html"
            out_pdf = tdir / "bg_none.pdf"
            html_file.write_text(
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                "<style>.empty { background: none; border: none; }</style></head>"
                "<body><table><tr>"
                "<td class='empty' style='width:120pt;height:30pt;'>Vuota</td>"
                "<td style='background-color: none; border: none; width:120pt; height:30pt;'>Altra</td>"
                "</tr></table></body></html>",
                encoding="utf-8",
            )
            r = _run_cli(
                "render", "--html-file", str(html_file), "--out", str(out_pdf),
                "--no-default-css", "--json",
            )
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            doc = pymupdf.open(str(out_pdf))
            try:
                black_fills = [
                    d for d in doc[0].get_drawings()
                    if d.get("fill") == (0.0, 0.0, 0.0)
                ]
                self.assertEqual(black_fills, [], f"Trovati fill neri inattesi: {black_fills}")
            finally:
                doc.close()

    def test_descendant_selector_padding_isolation_no_right_clip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            html_file = tdir / "desc_sel.html"
            out_pdf = tdir / "desc_sel.pdf"
            html_file.write_text(
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                "<style>"
                "table { border-collapse: collapse; width: 100%; }"
                ".header-table td { vertical-align: top; padding-bottom: 10pt; border-bottom: 2pt solid #1B365D; }"
                ".cond-table td { padding: 4pt 4pt; }"
                ".doc-title { font-size: 20pt; font-weight: bold; text-align: right; }"
                "</style></head><body>"
                "<table class='header-table'><tr>"
                "<td style='width:60%;'><b>STUDIO DEMO</b></td>"
                "<td style='width:40%;'><div class='doc-title'>PREVENTIVO</div></td>"
                "</tr></table>"
                "<table class='cond-table'><tr><td style='width:30%;'>Condizione</td><td style='width:70%;'>Valore</td></tr></table>"
                "</body></html>",
                encoding="utf-8",
            )
            r = _run_cli("render", "--html-file", str(html_file), "--out", str(out_pdf), "--json")
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            doc = pymupdf.open(str(out_pdf))
            try:
                page = doc[0]
                words = page.get_text("words")
                self.assertTrue(any(w[4] == "PREVENTIVO" for w in words), f"PREVENTIVO non integro: {[w[4] for w in words]}")
                max_x1 = max(w[2] for w in words)
                self.assertLessEqual(
                    max_x1,
                    page.rect.width - 36.0 + 1.5,
                    f"Overflow destro rilevato: max_x1={max_x1:.2f}, limit={page.rect.width - 36.0 + 1.5:.2f}",
                )
            finally:
                doc.close()

    def test_rowspan_table_preserves_column_alignment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            html_file = tdir / "rowspan.html"
            out_pdf = tdir / "rowspan.pdf"
            html_file.write_text(
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                "<style>table { border-collapse: collapse; width: 100%; } td { padding: 4pt 6pt; }</style>"
                "</head><body><table>"
                "<tr><td rowspan='3' style='width:50%;'>Note</td><td style='width:30%;'>Imponibile</td><td style='width:20%;'>930,00</td></tr>"
                "<tr><td>IVA</td><td>204,60</td></tr>"
                "<tr><td>TOTALE</td><td>1134,60</td></tr>"
                "</table></body></html>",
                encoding="utf-8",
            )
            r = _run_cli(
                "render", "--html-file", str(html_file), "--out", str(out_pdf),
                "--no-default-css", "--json",
            )
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            doc = pymupdf.open(str(out_pdf))
            try:
                words = doc[0].get_text("words")
                pos = {w[4]: w[0] for w in words}
                for key in ("Imponibile", "IVA", "TOTALE", "930,00", "204,60", "1134,60"):
                    self.assertIn(key, pos, f"Parola mancante: {key} (trovate: {list(pos)})")
                self.assertAlmostEqual(pos["Imponibile"], pos["IVA"], delta=2.0, msg=f"Allineamento col 1 rotto: {pos}")
                self.assertAlmostEqual(pos["Imponibile"], pos["TOTALE"], delta=2.0, msg=f"Allineamento col 1 rotto: {pos}")
                for amt in ("930,00", "204,60", "1134,60"):
                    self.assertGreater(pos[amt], pos["Imponibile"] + 80.0, msg=f"Importo {amt} fuori col 2: {pos}")
            finally:
                doc.close()


if __name__ == "__main__":
    unittest.main()
