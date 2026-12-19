#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for docx_preview_sidecar/universal_docx_engine.py (F-02 surgical OOXML patching)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from docx import Document
from docx.shared import RGBColor, Pt
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

ENGINE_ROOT = Path(__file__).resolve().parents[1]
SIDECAR_DIR = ENGINE_ROOT / "docx_preview_sidecar"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import universal_docx_engine as ude


def _build_styled_docx(path: Path) -> None:
    doc = Document()
    # Header & Footer
    doc.sections[0].header.paragraphs[0].text = "INTESTAZIONE AZIENDALE TEST"
    doc.sections[0].footer.paragraphs[0].text = "Piè di pagina riservato"

    # Blue bold title
    p_title = doc.add_paragraph()
    r = p_title.add_run("TITOLO ORIGINALE BLU")
    r.bold = True
    r.font.size = Pt(16)
    r.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)

    doc.add_paragraph("Paragrafo invariato")

    # Table with custom dotted border
    tbl = doc.add_table(rows=2, cols=2)
    tblPr = tbl._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="dotted" w:sz="4" w:space="0" w:color="94A3B8"/>'
        '<w:left w:val="dotted" w:sz="4" w:space="0" w:color="94A3B8"/>'
        '<w:bottom w:val="dotted" w:sz="4" w:space="0" w:color="94A3B8"/>'
        '<w:right w:val="dotted" w:sz="4" w:space="0" w:color="94A3B8"/>'
        '<w:insideH w:val="dotted" w:sz="4" w:space="0" w:color="94A3B8"/>'
        '<w:insideV w:val="dotted" w:sz="4" w:space="0" w:color="94A3B8"/>'
        '</w:tblBorders>'
    )
    tblPr.append(borders)
    tbl.cell(0, 0).text = "Voce"
    tbl.cell(0, 1).text = "Importo"
    tbl.cell(1, 0).text = "Caldaia"
    tbl.cell(1, 1).text = "1000"

    doc.save(str(path))


class TestUniversalDocxEngine(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_01_surgical_preserves_header_footer_color_bold_and_borders(self):
        src = self.tmp_dir / "styled.docx"
        _build_styled_docx(src)

        # Simulate docx-preview DOM with <header>/<footer> siblings inside <section class="docx">
        html = """
        <div id="document-container">
          <div class="docx-wrapper">
            <section class="docx">
              <header><p>INTESTAZIONE AZIENDALE TEST</p></header>
              <article>
                <p class="docx_heading1">TITOLO ORIGINALE BLU [EDITATO]</p>
                <p>Paragrafo invariato</p>
                <table>
                  <tr><td>Voce</td><td>Importo</td></tr>
                  <tr><td>Caldaia</td><td>1250</td></tr>
                </table>
              </article>
              <footer><p>Piè di pagina riservato</p></footer>
            </section>
          </div>
        </div>
        """
        ude.convert_html_to_docx(html, str(src), base_docx=str(src))

        out = Document(str(src))
        # Header & footer preserved and NOT duplicated into body
        self.assertEqual(out.sections[0].header.paragraphs[0].text, "INTESTAZIONE AZIENDALE TEST")
        self.assertEqual(out.sections[0].footer.paragraphs[0].text, "Piè di pagina riservato")
        body_texts = [p.text for p in out.paragraphs]
        self.assertNotIn("INTESTAZIONE AZIENDALE TEST", body_texts)
        self.assertNotIn("Piè di pagina riservato", body_texts)

        # Title text updated AND original blue bold styling preserved
        self.assertEqual(out.paragraphs[0].text, "TITOLO ORIGINALE BLU [EDITATO]")
        r0 = out.paragraphs[0].runs[0]
        self.assertTrue(r0.bold)
        self.assertEqual(str(r0.font.color.rgb), "1E3A8A")

        # Table cell updated AND custom dotted border XML preserved
        self.assertEqual(out.tables[0].cell(1, 1).text, "1250")
        top_border = out.tables[0]._tbl.tblPr.find(qn("w:tblBorders")).find(qn("w:top"))
        self.assertEqual(top_border.get(qn("w:val")), "dotted")

    def test_02_nested_inline_formatting_preserved(self):
        out_path = self.tmp_dir / "nested.docx"
        html = """
        <div id="document-container">
          <p>Normale <b><i><u>Evidenziato</u></i></b> fine</p>
        </div>
        """
        ude.convert_html_to_docx(html, str(out_path), base_docx=None)
        doc = Document(str(out_path))
        matched = [r for r in doc.paragraphs[0].runs if "Evidenziato" in r.text]
        self.assertTrue(matched, "Run 'Evidenziato' non trovato")
        r = matched[0]
        self.assertTrue(r.bold)
        self.assertTrue(r.italic)
        self.assertTrue(r.underline)

    def test_03_insert_and_delete_paragraph_keeps_table(self):
        src = self.tmp_dir / "insdel.docx"
        _build_styled_docx(src)
        html = """
        <div id="document-container">
          <section class="docx"><article>
            <p>TITOLO ORIGINALE BLU</p>
            <table>
              <tr><td>Voce</td><td>Importo</td></tr>
              <tr><td>Caldaia</td><td>1000</td></tr>
            </table>
            <p>Nuova clausola finale</p>
          </article></section>
        </div>
        """
        ude.convert_html_to_docx(html, str(src), base_docx=str(src))
        out = Document(str(src))
        texts = [p.text for p in out.paragraphs]
        self.assertIn("TITOLO ORIGINALE BLU", texts)
        self.assertNotIn("Paragrafo invariato", texts)
        self.assertIn("Nuova clausola finale", texts)
        self.assertEqual(len(out.tables), 1)
        top_border = out.tables[0]._tbl.tblPr.find(qn("w:tblBorders")).find(qn("w:top"))
        self.assertEqual(top_border.get(qn("w:val")), "dotted")

    def test_04_empty_html_safety_guard(self):
        src = self.tmp_dir / "guard.docx"
        _build_styled_docx(src)
        before_size = src.stat().st_size
        with self.assertRaises(ValueError):
            ude.convert_html_to_docx("<div id='document-container'></div>", str(src), base_docx=str(src))
        self.assertEqual(src.stat().st_size, before_size)

    def test_05_fallback_without_base_docx(self):
        out_path = self.tmp_dir / "fresh.docx"
        html = "<div id='document-container'><h1>Titolo</h1><div><p>Corpo testo</p></div></div>"
        ude.convert_html_to_docx(html, str(out_path), base_docx=None)
        doc = Document(str(out_path))
        self.assertEqual(len(doc.paragraphs), 2)
        self.assertEqual(doc.paragraphs[0].text, "Titolo")
        self.assertEqual(doc.paragraphs[1].text, "Corpo testo")


if __name__ == "__main__":
    unittest.main()
