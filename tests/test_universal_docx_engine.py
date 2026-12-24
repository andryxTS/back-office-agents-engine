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

    def test_06_formatting_only_unbold_paragraph_and_table_cell(self):
        src = self.tmp_dir / "bold.docx"
        doc = Document()
        p = doc.add_paragraph()
        r = p.add_run("Paragrafo inizialmente in grassetto")
        r.bold = True
        tbl = doc.add_table(rows=1, cols=2)
        tc_p = tbl.cell(0, 0).paragraphs[0]
        tc_r = tc_p.add_run("Cella in grassetto")
        tc_r.bold = True
        tbl.cell(0, 1).text = "Valore"
        doc.save(str(src))

        # Simula HTML emesso da getNormalizedDocumentHtml() con data-bo-dirty="1" e data-bo-bold="0"
        html = """
        <div id="document-container">
          <section class="docx"><article>
            <p data-bo-dirty="1"><span data-bo-bold="0" data-bo-italic="0" data-bo-underline="0" data-bo-strike="0">Paragrafo inizialmente in grassetto</span></p>
            <table>
              <tr>
                <td data-bo-dirty="1"><p data-bo-dirty="1"><span data-bo-bold="0" data-bo-italic="0" data-bo-underline="0" data-bo-strike="0">Cella in grassetto</span></p></td>
                <td><p>Valore</p></td>
              </tr>
            </table>
          </article></section>
        </div>
        """
        ude.convert_html_to_docx(html, str(src), base_docx=str(src))

        out = Document(str(src))
        self.assertEqual(out.paragraphs[0].text, "Paragrafo inizialmente in grassetto")
        self.assertFalse(out.paragraphs[0].runs[0].bold, "Il grassetto sul paragrafo deve essere rimosso (w:b w:val=0)")
        b_el = out.paragraphs[0].runs[0]._r.rPr.find(qn("w:b"))
        self.assertIsNotNone(b_el)
        self.assertEqual(b_el.get(qn("w:val")), "0")

        cell_run = out.tables[0].cell(0, 0).paragraphs[0].runs[0]
        self.assertEqual(cell_run.text, "Cella in grassetto")
        self.assertFalse(cell_run.bold, "Il grassetto nella cella deve essere rimosso")

    def test_07_merge_3way_preserves_unbold_and_disjoint_edits(self):
        base = self.tmp_dir / "base.docx"
        ours = self.tmp_dir / "ours.docx"
        theirs = self.tmp_dir / "theirs.docx"
        out = self.tmp_dir / "merged.docx"

        def make_base(path):
            d = Document()
            d.add_paragraph("P1 originale da riscrivere")
            p2 = d.add_paragraph()
            r2 = p2.add_run("P2 con grassetto di troppo")
            r2.bold = True
            d.add_paragraph("P3 invariato in base")
            t = d.add_table(rows=1, cols=2)
            cr = t.cell(0, 0).paragraphs[0].add_run("Etichetta bold")
            cr.bold = True
            t.cell(0, 1).text = "100"
            d.save(str(path))

        make_base(base)
        # Ours (utente): toglie grassetto su P2, modifica P3, toglie grassetto cella (0,0)
        d_o = Document(str(base))
        d_o.paragraphs[1].runs[0].bold = False
        d_o.paragraphs[2].text = "P3 modificato dall'utente"
        d_o.tables[0].cell(0, 0).paragraphs[0].runs[0].bold = False
        d_o.save(str(ours))

        # Theirs (agente): modifica P1 e cella (0,1)
        d_t = Document(str(base))
        d_t.paragraphs[0].text = "P1 riscritto dall'agente"
        d_t.tables[0].cell(0, 1).text = "250"
        d_t.save(str(theirs))

        res = ude.merge_docx_3way(str(base), str(ours), str(theirs), str(out))
        self.assertTrue(res["success"])
        self.assertEqual(res["conflicts"], 0)
        self.assertGreaterEqual(res["ours_blocks_preserved"], 3)

        m = Document(str(out))
        self.assertEqual(m.paragraphs[0].text, "P1 riscritto dall'agente")
        self.assertEqual(m.paragraphs[1].text, "P2 con grassetto di troppo")
        self.assertFalse(m.paragraphs[1].runs[0].bold)
        self.assertEqual(m.paragraphs[2].text, "P3 modificato dall'utente")
        self.assertFalse(m.tables[0].cell(0, 0).paragraphs[0].runs[0].bold)
        self.assertEqual(m.tables[0].cell(0, 1).text, "250")

    def test_08_merge_3way_idempotent_same_edit_no_conflict(self):
        base = self.tmp_dir / "b2.docx"
        ours = self.tmp_dir / "o2.docx"
        theirs = self.tmp_dir / "t2.docx"
        out = self.tmp_dir / "m2.docx"

        d = Document()
        d.add_paragraph("P1")
        d.add_paragraph("P2")
        d.save(str(base))

        d_o = Document(str(base))
        d_o.paragraphs[1].text = "P2 uguale"
        d_o.save(str(ours))

        d_t = Document(str(base))
        d_t.paragraphs[0].text = "P1 agente"
        d_t.paragraphs[1].text = "P2 uguale"
        d_t.save(str(theirs))

        res = ude.merge_docx_3way(str(base), str(ours), str(theirs), str(out))
        self.assertEqual(res["conflicts"], 0)
        m = Document(str(out))
        self.assertEqual(m.paragraphs[0].text, "P1 agente")
        self.assertEqual(m.paragraphs[1].text, "P2 uguale")

    def test_09_merge_3way_insert_at_end_no_duplication(self):
        base = self.tmp_dir / "b9.docx"
        ours = self.tmp_dir / "o9.docx"
        theirs = self.tmp_dir / "t9.docx"
        out = self.tmp_dir / "m9.docx"

        d = Document()
        d.add_paragraph("P0 originale")
        d.add_paragraph("P1 invariato")
        d.add_paragraph("P2 finale base")
        d.save(str(base))

        # Ours: modifica P0 (disgiunta rispetto all'inserimento finale)
        d_o = Document(str(base))
        d_o.paragraphs[0].text = "P0 utente"
        d_o.save(str(ours))

        # Theirs: aggiunge 5. Conclusioni + corpo in fondo
        d_t = Document(str(base))
        d_t.add_paragraph("5. Conclusioni")
        d_t.add_paragraph("Corpo delle conclusioni di test.")
        d_t.save(str(theirs))

        res = ude.merge_docx_3way(str(base), str(ours), str(theirs), str(out))
        self.assertTrue(res["success"])
        self.assertEqual(res["conflicts"], 0)

        m = Document(str(out))
        texts = [p.text for p in m.paragraphs]
        self.assertEqual(texts, [
            "P0 utente",
            "P1 invariato",
            "P2 finale base",
            "5. Conclusioni",
            "Corpo delle conclusioni di test.",
        ])
        self.assertEqual(texts.count("5. Conclusioni"), 1)
        self.assertEqual(texts.count("Corpo delle conclusioni di test."), 1)

    def test_10_merge_3way_insert_at_start_and_middle_no_duplication(self):
        base = self.tmp_dir / "b10.docx"
        ours = self.tmp_dir / "o10.docx"
        theirs = self.tmp_dir / "t10.docx"
        out = self.tmp_dir / "m10.docx"

        d = Document()
        d.add_paragraph("A")
        d.add_paragraph("B")
        d.add_paragraph("C")
        d.save(str(base))

        # Ours: modifica B (adiacente all'insert di theirs tra A e B)
        d_o = Document(str(base))
        d_o.paragraphs[1].text = "B utente"
        d_o.save(str(ours))

        # Theirs: inserisce HEAD prima di A e MID tra A e B
        d_t = Document()
        d_t.add_paragraph("HEAD agente")
        d_t.add_paragraph("A")
        d_t.add_paragraph("MID agente")
        d_t.add_paragraph("B")
        d_t.add_paragraph("C")
        d_t.save(str(theirs))

        res = ude.merge_docx_3way(str(base), str(ours), str(theirs), str(out))
        self.assertTrue(res["success"])
        self.assertEqual(res["conflicts"], 0)

        m = Document(str(out))
        texts = [p.text for p in m.paragraphs]
        self.assertEqual(texts, [
            "HEAD agente",
            "A",
            "MID agente",
            "B utente",
            "C",
        ])

    def test_11_merge_3way_both_sides_insert_same_gap(self):
        base = self.tmp_dir / "b11.docx"
        ours = self.tmp_dir / "o11.docx"
        theirs = self.tmp_dir / "t11.docx"
        out = self.tmp_dir / "m11.docx"

        d = Document()
        d.add_paragraph("P0")
        d.add_paragraph("P1")
        d.save(str(base))

        d_o = Document(str(base))
        d_o.add_paragraph("INS utente")
        d_o.save(str(ours))

        d_t = Document(str(base))
        d_t.add_paragraph("INS agente")
        d_t.save(str(theirs))

        res = ude.merge_docx_3way(str(base), str(ours), str(theirs), str(out))
        self.assertTrue(res["success"])
        self.assertEqual(res["conflicts"], 0)

        m = Document(str(out))
        texts = [p.text for p in m.paragraphs]
        self.assertEqual(texts, ["P0", "P1", "INS utente", "INS agente"])

    def test_12_hyperlink_paragraph_untouched_and_edited_no_duplication(self):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT

        def _make_hyperlink_doc(path: Path):
            d = Document()
            d.add_paragraph("Paragrafo introduttivo")
            p = d.add_paragraph()
            p.add_run("Scrivere a ")
            r_email = d.part.relate_to("mailto:collaudo@alfa.it", RT.HYPERLINK, is_external=True)
            hl_email = parse_xml(
                f'<w:hyperlink {nsdecls("w", "r")} r:id="{r_email}">'
                '<w:r><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'
                '<w:t>collaudo@alfa.it</w:t></w:r>'
                '</w:hyperlink>'
            )
            p._p.append(hl_email)
            p.add_run(" oppure visitare ")
            r_url = d.part.relate_to("https://www.alfa.it/collaudi", RT.HYPERLINK, is_external=True)
            hl_url = parse_xml(
                f'<w:hyperlink {nsdecls("w", "r")} r:id="{r_url}">'
                '<w:r><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'
                '<w:t>https://www.alfa.it/collaudi</w:t></w:r>'
                '</w:hyperlink>'
            )
            p._p.append(hl_url)
            p.add_run(".")
            d.save(str(path))
            return r_email, r_url

        # Caso A: paragrafo con link NON modificato, altro paragrafo modificato
        src_a = self.tmp_dir / "hl_a.docx"
        r_email_a, r_url_a = _make_hyperlink_doc(src_a)
        html_a = """
        <div id="document-container">
          <section class="docx"><article>
            <p data-bo-dirty="1"><span data-bo-bold="0" data-bo-italic="0" data-bo-underline="0" data-bo-strike="0">Paragrafo introduttivo modificato</span></p>
            <p>Scrivere a <a href="mailto:collaudo@alfa.it"><u>collaudo@alfa.it</u></a> oppure visitare <a href="https://www.alfa.it/collaudi"><u>https://www.alfa.it/collaudi</u></a>.</p>
          </article></section>
        </div>
        """
        ude.convert_html_to_docx(html_a, str(src_a), base_docx=str(src_a))
        out_a = Document(str(src_a))
        self.assertEqual(out_a.paragraphs[0].text, "Paragrafo introduttivo modificato")
        p_link_a = out_a.paragraphs[1]._p
        full_a = "".join(t.text or "" for t in p_link_a.iter(qn("w:t")))
        self.assertEqual(full_a, "Scrivere a collaudo@alfa.it oppure visitare https://www.alfa.it/collaudi.")
        hls_a = [c for c in p_link_a if c.tag == qn("w:hyperlink")]
        self.assertEqual([h.get(qn("r:id")) for h in hls_a], [r_email_a, r_url_a])

        # Caso B: testo attorno ai link nello stesso paragrafo modificato
        src_b = self.tmp_dir / "hl_b.docx"
        r_email_b, r_url_b = _make_hyperlink_doc(src_b)
        html_b = """
        <div id="document-container">
          <section class="docx"><article>
            <p>Paragrafo introduttivo</p>
            <p data-bo-dirty="1">Contattare <a href="mailto:collaudo@alfa.it"><u>collaudo@alfa.it</u></a> oppure aprire <a href="https://www.alfa.it/collaudi"><u>https://www.alfa.it/collaudi</u></a> subito.</p>
          </article></section>
        </div>
        """
        ude.convert_html_to_docx(html_b, str(src_b), base_docx=str(src_b))
        out_b = Document(str(src_b))
        p_link_b = out_b.paragraphs[1]._p
        full_b = "".join(t.text or "" for t in p_link_b.iter(qn("w:t")))
        self.assertEqual(full_b, "Contattare collaudo@alfa.it oppure aprire https://www.alfa.it/collaudi subito.")
        hls_b = [c for c in p_link_b if c.tag == qn("w:hyperlink")]
        self.assertEqual([h.get(qn("r:id")) for h in hls_b], [r_email_b, r_url_b])


if __name__ == "__main__":
    unittest.main()
