#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
========================================================================================
TEST SUITE: UNIVERSAL PDF ENGINE & PDF STUDIO
========================================================================================
Test automatizzati per la validazione di:
  - Estrazione e ispezione completa (inspect)
  - AcroForms (Text, Checkbox)
  - Rendering Base64 Hi-Res (render-page)
  - Mutazioni round-trip (AcroForms, Text Edits, Highlights, Stamps, GDPR Redactions)
  - Blocco Salvavita Anti-Corruzione
  - Validità e integrità HTML/JS del frontend Studio
========================================================================================
"""

import unittest
import os
import sys
import shutil
import json

# Percorsi assoluti
SUITE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_DIR = os.path.abspath(os.path.join(SUITE_DIR, ".."))
sys.path.insert(0, SUITE_DIR)

from universal_pdf_engine import inspect_pdf, render_page_base64, mutate_pdf
import pymupdf as fitz


class TestUniversalPdfEngine(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls._tmp_dir = tempfile.TemporaryDirectory(prefix="test_pdf_engine_")
        existing_pdf = os.path.join(WORKSPACE_DIR, "Contratto_Consulenza_2026.pdf")
        if os.path.exists(existing_pdf):
            cls.test_pdf = existing_pdf
        else:
            cls.test_pdf = os.path.join(cls._tmp_dir.name, "Contratto_Consulenza_2026.pdf")
            doc = fitz.open()
            p1 = doc.new_page(width=595, height=842)
            p1.insert_text((50, 80), "CONTRATTO DI CONSULENZA 2026", fontsize=16)
            p1.insert_text((50, 118), "TRA LE PARTI:", fontsize=10)
            p1.insert_text((50, 150), "Art. 1 - Oggetto del contratto di consulenza.", fontsize=10)
            p1.insert_text((50, 175), "Art. 2 - Durata e corrispettivi economici.", fontsize=10)
            p1.insert_text((50, 200), "Art. 3 - Riservatezza e protezione dei dati.", fontsize=10)
            p1.insert_text((50, 225), "Art. 4 - Foro competente e disposizioni finali.", fontsize=10)
            p2 = doc.new_page(width=595, height=842)
            p2.insert_text((50, 80), "DATI DEL CONTRAENTE E FIRMA", fontsize=14)
            p2.insert_text((150, 150), "Dato sensibile da redigere", fontsize=10)
            for fname, fval, y in (
                ("Ragione_Sociale", "InnovaCorp Solutions S.p.A.", 200),
                ("Partita_IVA", "IT01234567890", 240),
                ("Data_Sottoscrizione", "01/01/2026", 280),
            ):
                w = fitz.Widget()
                w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
                w.field_name = fname
                w.field_value = fval
                w.rect = fitz.Rect(180, y, 420, y + 22)
                p2.add_widget(w)
            cb = fitz.Widget()
            cb.field_type = fitz.PDF_WIDGET_TYPE_CHECKBOX
            cb.field_name = "Accettazione_Clausole"
            cb.field_value = "Off"
            cb.rect = fitz.Rect(180, 320, 200, 340)
            p2.add_widget(cb)
            doc.save(cls.test_pdf)
            doc.close()

        cls.scratch_pdf = os.path.join(cls._tmp_dir.name, "scratch_test_roundtrip.pdf")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "_tmp_dir", None):
            try:
                cls._tmp_dir.cleanup()
            except Exception:
                pass

    def tearDown(self):
        # Pulisce eventuali file scratch creati durante i test
        for p in [self.scratch_pdf, self.scratch_pdf + ".bak"]:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass

    def test_01_inspect_structure(self):
        """Verifica estrazione metadati, pagine, testi e AcroForms."""
        data = inspect_pdf(self.test_pdf, dpi=150, include_images=True)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["page_count"], 2)
        self.assertEqual(len(data["pages"]), 2)

        # Pagina 1
        p1 = data["pages"][0]
        self.assertEqual(p1["page_number"], 1)
        self.assertAlmostEqual(p1["width"], 595.0, places=1)
        self.assertAlmostEqual(p1["height"], 842.0, places=1)
        self.assertTrue(p1["image_base64"].startswith("data:image/png;base64,"))
        self.assertGreater(len(p1["text_blocks"]), 5)

        # Pagina 2 con AcroForms
        p2 = data["pages"][1]
        self.assertEqual(p2["page_number"], 2)
        fields = {f["field_name"]: f for f in p2["form_fields"]}
        
        self.assertIn("Ragione_Sociale", fields)
        self.assertEqual(fields["Ragione_Sociale"]["field_type"], "text")
        self.assertEqual(fields["Ragione_Sociale"]["field_value"], "InnovaCorp Solutions S.p.A.")

        self.assertIn("Partita_IVA", fields)
        self.assertEqual(fields["Partita_IVA"]["field_type"], "text")

        self.assertIn("Data_Sottoscrizione", fields)
        self.assertEqual(fields["Data_Sottoscrizione"]["field_type"], "text")

        self.assertIn("Accettazione_Clausole", fields)
        self.assertEqual(fields["Accettazione_Clausole"]["field_type"], "checkbox")

    def test_02_render_page_base64(self):
        """Verifica rendering ad alta fedelta di una singola pagina."""
        res = render_page_base64(self.test_pdf, page_number=1, dpi=150)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["page_number"], 1)
        self.assertGreater(res["render_width"], 1000)
        self.assertGreater(res["render_height"], 1500)
        self.assertTrue(res["image_base64"].startswith("data:image/png;base64,"))

    def test_03_roundtrip_mutation(self):
        """Verifica mutazione combinata: AcroForm, Testo, Highlight, Timbro e Redazione."""
        shutil.copy2(self.test_pdf, self.scratch_pdf)

        payload = {
            "form_fields": [
                {"field_name": "Ragione_Sociale", "field_value": "Omega Dynamics S.r.l."},
                {"field_name": "Partita_IVA", "field_value": "IT99988877766"},
                {"field_name": "Data_Sottoscrizione", "field_value": "10/11/2026"},
                {"field_name": "Accettazione_Clausole", "field_value": True}
            ],
            "text_edits": [
                {
                    "page": 0,
                    "bbox": [50.0, 109.25, 120.02, 122.99],
                    "new_text": "CONVENZIONE TRA LE PARTI:",
                    "fontsize": 10.0,
                    "color": [0.15, 0.15, 0.15]
                }
            ],
            "annotations": [
                {
                    "page": 0,
                    "type": "highlight",
                    "rect": [50.0, 72.0, 450.0, 90.0],
                    "color": "yellow"
                }
            ],
            "stamps": [
                {
                    "page": 0,
                    "text": "APPROVATO",
                    "color": "green",
                    "subtext": "FIRMATO DIGITALMENTE"
                }
            ],
            "redactions": [
                {
                    "page": 1,
                    "rect": [150.0, 140.0, 450.0, 155.0],
                    "fill": [0.0, 0.0, 0.0]
                }
            ]
        }

        res = mutate_pdf(self.scratch_pdf, payload)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["mutations"]["form_fields"], 4)
        self.assertEqual(res["mutations"]["text_edits"], 1)
        self.assertEqual(res["mutations"]["annotations"], 1)
        self.assertEqual(res["mutations"]["stamps"], 1)
        self.assertEqual(res["mutations"]["redactions"], 1)

        # Riapertura documento con PyMuPDF e verifica assertiva
        doc = fitz.open(self.scratch_pdf)
        self.assertEqual(len(doc), 2)

        # Verifica campi aggiornati
        w_map = {w.field_name: w for w in doc[1].widgets()}
        self.assertEqual(w_map["Ragione_Sociale"].field_value, "Omega Dynamics S.r.l.")
        self.assertEqual(w_map["Partita_IVA"].field_value, "IT99988877766")
        self.assertEqual(w_map["Data_Sottoscrizione"].field_value, "10/11/2026")
        self.assertEqual(w_map["Accettazione_Clausole"].field_value, "Yes")

        # Verifica testo modificato presente
        p1_text = doc[0].get_text()
        self.assertIn("CONVENZIONE TRA LE PARTI:", p1_text)

        # Verifica annotazioni highlight
        annots_p1 = [a for a in doc[0].annots() if a.type[1] == "Highlight"]
        self.assertGreaterEqual(len(annots_p1), 1)

        doc.close()

    def test_04_safeguard_corruption_block(self):
        """Verifica che un errore di corruzione impedisca la distruzione del PDF originale."""
        shutil.copy2(self.test_pdf, self.scratch_pdf)
        initial_size = os.path.getsize(self.scratch_pdf)

        # Test che forza una simulazione o apertura errata
        invalid_payload = {
            "page_ops": {
                "delete_pages": [0, 1]  # Cancellare tutte le pagine rende il PDF illegale (0 pagine)
            }
        }

        with self.assertRaises(RuntimeError) as ctx:
            mutate_pdf(self.scratch_pdf, invalid_payload)

        self.assertIn("Blocco Salvavita", str(ctx.exception))
        # Verifica che il file scratch sia ancora valido e identico
        self.assertTrue(os.path.exists(self.scratch_pdf))
        self.assertEqual(os.path.getsize(self.scratch_pdf), initial_size)

        # Verifica che si apra regolarmente
        doc = fitz.open(self.scratch_pdf)
        self.assertEqual(len(doc), 2)
        doc.close()

    def test_05_frontend_html_integrity(self):
        """Verifica la sintassi e la completezza di pdf_editor.html."""
        html_file = os.path.join(SUITE_DIR, "pdf_editor.html")
        self.assertTrue(os.path.exists(html_file), "pdf_editor.html non trovato")

        with open(html_file, "r", encoding="utf-8") as f:
            content = f.read()

        # Verifica elementi strutturali essenziali
        self.assertIn("<!DOCTYPE html>", content)
        self.assertIn("pdf-titlebar", content)
        self.assertIn("pdf-ribbon", content)
        self.assertIn("docSelector", content)
        self.assertIn("saveStatus", content)
        self.assertIn("toolPan", content)
        self.assertIn("toolTextEdit", content)
        self.assertIn("toolFormFill", content)
        self.assertIn("toolHighlight", content)
        self.assertIn("toolRedact", content)
        self.assertIn("toolStamp", content)
        self.assertIn("toolRotate", content)
        self.assertIn("pdfjsToolPan", content)
        self.assertIn("pdfjsToolSelect", content)
        self.assertIn("stampIncludeDate", content)
        self.assertIn("stampSubtextInput", content)
        self.assertIn("⬛ Oscura", content)
        self.assertIn("activeTool: 'text_edit'", content)
        self.assertIn("existing-annot-stamp", content)
        self.assertIn("z-index: 40", content)
        self.assertNotIn("GDPR REDACTED", content)
        self.assertNotIn("⬛ GDPR", content)
        self.assertIn("pdfDesk", content)
        self.assertIn("/*__PDF_INLINE_DATA__*/", content)
        self.assertIn("api/events", content)
        self.assertIn("EventSource", content)

    def test_06_stamp_wysiwyg_and_optional_subtext(self):
        """Verifica resa timbro bold, sottotesto opzionale e dimensioni proporzionate."""
        import time
        shutil.copy2(self.test_pdf, self.scratch_pdf)
        today = time.strftime("%d/%m/%Y")

        payload = {
            "stamps": [
                {
                    "page": 0,
                    "text": "APPROVATO",
                    "color": "green",
                    "rect": [40.0, 40.0, 180.0, 80.0],
                    "subtext": ""
                },
                {
                    "page": 0,
                    "text": "BOZZA",
                    "color": "amber",
                    "rect": [200.0, 40.0, 340.0, 90.0],
                    "subtext": "01/02/2025"
                }
            ]
        }

        res = mutate_pdf(self.scratch_pdf, payload)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["mutations"]["stamps"], 2)

        doc = fitz.open(self.scratch_pdf)
        page = doc[0]
        full_text = page.get_text()
        self.assertIn("APPROVATO", full_text)
        self.assertIn("BOZZA", full_text)
        self.assertIn("01/02/2025", full_text)
        # Nessuna data automatica iniettata per il timbro senza subtext
        self.assertNotIn(today, full_text)

        spans = []
        for blk in page.get_text("dict").get("blocks", []):
            for line in blk.get("lines", []):
                for sp in line.get("spans", []):
                    t = sp.get("text", "").strip()
                    if t:
                        spans.append((t, sp.get("font", ""), float(sp.get("size", 0.0)), sp.get("bbox", [])))
        doc.close()

        approvato_span = next((s for s in spans if s[0] == "APPROVATO"), None)
        bozza_span = next((s for s in spans if s[0] == "BOZZA"), None)
        date_span = next((s for s in spans if s[0] == "01/02/2025"), None)

        self.assertIsNotNone(approvato_span)
        self.assertIsNotNone(bozza_span)
        self.assertIsNotNone(date_span)

        # Titoli in Bold ~13pt
        self.assertTrue("bold" in approvato_span[1].lower() or "hebo" in approvato_span[1].lower())
        self.assertAlmostEqual(approvato_span[2], 13.0, delta=0.5)
        self.assertTrue("bold" in bozza_span[1].lower() or "hebo" in bozza_span[1].lower())
        self.assertAlmostEqual(bozza_span[2], 13.0, delta=0.5)

        # Sottotesto/data in Regular ~8.5pt, più piccolo del titolo
        self.assertAlmostEqual(date_span[2], 8.5, delta=0.5)
        self.assertLess(date_span[2], bozza_span[2])

        # Verifica contenimento nei rispettivi rect
        ax0, ay0, ax1, ay1 = approvato_span[3]
        self.assertGreaterEqual(ax0, 40.0)
        self.assertGreaterEqual(ay0, 40.0)
        self.assertLessEqual(ax1, 180.0)
        self.assertLessEqual(ay1, 80.0)

        bx0, by0, bx1, by1 = bozza_span[3]
        self.assertGreaterEqual(bx0, 200.0)
        self.assertGreaterEqual(by0, 40.0)
        self.assertLessEqual(bx1, 340.0)
        self.assertLessEqual(by1, 90.0)

        dx0, dy0, dx1, dy1 = date_span[3]
        self.assertGreaterEqual(dx0, 200.0)
        self.assertGreaterEqual(dy0, 40.0)
        self.assertLessEqual(dx1, 340.0)
        self.assertLessEqual(dy1, 90.0)

    def test_07_stamp_above_acroform_widgets(self):
        """Verifica che il timbro salvato resti sopra eventuali campi AcroForm."""
        import re
        shutil.copy2(self.test_pdf, self.scratch_pdf)

        payload = {
            "stamps": [
                {
                    "page": 1,
                    "text": "APPROVATO",
                    "color": "green",
                    "rect": [180.0, 195.0, 320.0, 235.0],
                    "subtext": ""
                }
            ]
        }
        res = mutate_pdf(self.scratch_pdf, payload)
        self.assertEqual(res["status"], "ok")

        doc = fitz.open(self.scratch_pdf)
        p2 = doc[1]

        # 1. Verifica esistenza widget timbro read-only __bo_stamp_* DOPO Ragione_Sociale in /Annots
        widget_rag = next((w for w in p2.widgets() if w.field_name == "Ragione_Sociale"), None)
        stamp_widget = next((w for w in p2.widgets() if (w.field_name or "").startswith("__bo_stamp_")), None)
        self.assertIsNotNone(widget_rag)
        self.assertIsNotNone(stamp_widget)

        annots_raw = doc.xref_get_key(p2.xref, "Annots")[1]
        xrefs_order = [int(m) for m in re.findall(r"(\d+)\s+\d+\s+R", annots_raw)]
        self.assertIn(widget_rag.xref, xrefs_order)
        self.assertIn(stamp_widget.xref, xrefs_order)
        self.assertGreater(xrefs_order.index(stamp_widget.xref), xrefs_order.index(widget_rag.xref))

        # 2. Verifica pixel PROPRIO dentro la banda verticale del campo Ragione_Sociale (y=200..222)
        pix = p2.get_pixmap(dpi=150, annots=True)
        scale = 150.0 / 72.0
        pr, pg, pb = pix.pixel(int(190 * scale), int(211 * scale))[:3]
        doc.close()
        self.assertAlmostEqual(pr, 236, delta=6, msg=f"Atteso sfondo timbro verde #ecfdf5 sopra input, trovato {(pr, pg, pb)}")
        self.assertAlmostEqual(pg, 253, delta=6, msg=f"Atteso sfondo timbro verde #ecfdf5 sopra input, trovato {(pr, pg, pb)}")
        self.assertAlmostEqual(pb, 245, delta=6, msg=f"Atteso sfondo timbro verde #ecfdf5 sopra input, trovato {(pr, pg, pb)}")

        # 3. Verifica che inspect_pdf classifichi il widget timbro come Stamp annotation (non form_field)
        inspected = inspect_pdf(self.scratch_pdf, include_images=False)
        p2_data = inspected["pages"][1]
        form_names = [f["field_name"] for f in p2_data["form_fields"]]
        self.assertFalse(any(n.startswith("__bo_stamp_") for n in form_names))
        stamp_annots = [a for a in p2_data["annotations"] if a["type"] == "Stamp" and a["title"] == "backoffice_stamp"]
        self.assertEqual(len(stamp_annots), 1)
        meta = json.loads(stamp_annots[0]["content"])
        self.assertEqual(meta["text"], "APPROVATO")


if __name__ == "__main__":
    unittest.main()
