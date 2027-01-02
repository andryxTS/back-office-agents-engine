#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test automatici per tools/doc_builder.py (builder universale DOCX + PDF)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from docx import Document

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "tools" / "doc_builder.py"


def _run_cli(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        check=False,
    )


class TestDocBuilder(unittest.TestCase):
    def test_schema_json(self) -> None:
        proc = _run_cli("schema", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        for theme in ("corporate", "modern", "classic", "warm", "emerald"):
            self.assertIn(theme, data["themes"])
        for blk in ("info_grid", "heading", "paragraph", "bullets", "numbered", "callout", "kpi_row", "table", "summary_split", "key_value", "signatures", "divider", "spacer", "page_break"):
            self.assertIn(blk, data["blocks"])
            self.assertIn(blk, data["block_schemas"])
        self.assertIn("header_meta_format", data)

    def test_build_preventivo_docx_and_pdf_single_page_with_vision(self) -> None:
        spec = {
            "title": "Preventivo Studio Beta S.r.l.",
            "theme": {"style": "corporate", "compact": True},
            "header": {
                "brand": "STUDIO ANDREA SERGON",
                "subtitle": "Consulenza e Tecnologie AI per PMI",
                "details": [
                    "Via Andrea Rapicio 5, Trieste (TS) · P.IVA 01212270324",
                    "C.F. SRGNDR86S02L424Y · info@andreasergon.com",
                ],
                "badge_title": "PREVENTIVO",
                "meta": ["N. PREV-2027-001", "Data: 02/01/2027", "Validità: fino al 01/02/2027"],
            },
            "footer": {
                "text": "Studio Andrea Sergon · Via Andrea Rapicio 5, Trieste (TS) · P.IVA 01212270324",
                "page_numbers": True,
            },
            "blocks": [
                {
                    "type": "info_grid",
                    "cards": [
                        {
                            "label": "Destinatario",
                            "title": "Spett.le Studio Beta S.r.l.",
                            "lines": ["Preventivo di esempio — Servizi AI 2026"],
                        },
                        {
                            "label": "Oggetto della proposta",
                            "title": "Configurazione postazione e automazione",
                            "lines": ["Installazione postazione AI d'ufficio e un flusso operativo su misura."],
                        },
                    ],
                },
                {
                    "type": "paragraph",
                    "text": "Gentili Signori, siamo lieti di sottoporVi la nostra migliore offerta economica per i servizi richiesti, redatta sulla base del **Listino Servizi AI 2026**.",
                },
                {
                    "type": "table",
                    "columns": [
                        {"label": "Codice", "width": "14%", "align": "left"},
                        {"label": "Servizio e descrizione", "width": "44%", "align": "left"},
                        {"label": "Q.tà", "width": "7%", "align": "center"},
                        {"label": "Prezzo unit.", "width": "13%", "align": "right"},
                        {"label": "IVA", "width": "8%", "align": "center"},
                        {"label": "Totale netto", "width": "14%", "align": "right"},
                    ],
                    "rows": [
                        [
                            "**AI-SETUP**",
                            {
                                "title": "Installazione e Configurazione Postazione AI Ufficio",
                                "subtitle": "Setup completo su PC d'ufficio con collegamento a Word, Excel, PDF, Email/PEC e 2 ore di affiancamento pratico.",
                            },
                            "1",
                            "€ 550,00",
                            "22%",
                            "**€ 550,00**",
                        ],
                        [
                            "**AI-PROC-STD**",
                            {
                                "title": "Automazione Flusso Operativo Standard",
                                "subtitle": "Analisi e realizzazione di una procedura automatica su misura con test su file reali.",
                            },
                            "1",
                            "€ 380,00",
                            "22%",
                            "**€ 380,00**",
                        ],
                    ],
                    "footnote": "Tutti gli importi unitari e di riga sono espressi in Euro (€) al netto dell'IVA (22%).",
                },
                {
                    "type": "summary_split",
                    "left": {
                        "title": "Coordinate bancarie per il pagamento",
                        "lines": [
                            "**Intestatario:** Andrea Sergon",
                            "**Banca:** Poste Italiane Spa (Conto BancoPosta)",
                            "**IBAN:** IT23G0760102200000067386565",
                        ],
                    },
                    "totals": [
                        {"label": "Imponibile (totale netto)", "value": "€ 930,00"},
                        {"label": "IVA (22%)", "value": "€ 204,60"},
                        {"label": "TOTALE IVA INCLUSA", "value": "€ 1.134,60", "emphasis": True},
                    ],
                },
                {"type": "heading", "text": "CONDIZIONI COMMERCIALI E DI FORNITURA", "level": 2},
                {
                    "type": "key_value",
                    "label_width": "30%",
                    "rows": [
                        {"label": "Validità dell'offerta", "value": "30 giorni dalla data di emissione (fino al 01/02/2027)."},
                        {"label": "Modalità di pagamento", "value": "Nuovo cliente: 30% all'accettazione, saldo 70% a consegna e collaudo."},
                        {"label": "Tempi medi di attivazione", "value": "3–5 giorni lavorativi per il setup standard."},
                        {"label": "Sicurezza e privacy", "value": "I documenti restano sui PC del cliente; nessun invio email senza conferma."},
                    ],
                },
                {
                    "type": "signatures",
                    "intro": "Per accettazione del presente preventivo, restituire copia firmata a info@andreasergon.com:",
                    "columns": ["Luogo e data", "Timbro e firma per accettazione — Studio Beta S.r.l."],
                },
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            spec_file = tdir / "spec.json"
            docx_out = tdir / "Demo_Preventivo.docx"
            pdf_out = tdir / "Demo_Preventivo.pdf"
            vis_dir = tdir / "vision"
            spec_file.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

            proc = _run_cli(
                "build",
                "--spec", str(spec_file),
                "--docx", str(docx_out),
                "--pdf", str(pdf_out),
                "--vision-dir", str(vis_dir),
                "--no-backup",
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            res = json.loads(proc.stdout)
            self.assertTrue(res["ok"])
            self.assertEqual(res["pdf"]["pages"], 1, "Il preventivo demo deve stare su 1 pagina A4.")
            self.assertEqual(res["vision"]["exported_count"], 1)
            self.assertTrue((vis_dir / "Demo_Preventivo_p001.png").is_file())

            # Verifica PDF
            pdf_doc = pymupdf.open(str(pdf_out))
            try:
                page = pdf_doc[0]
                txt = page.get_text().replace("\u2010", "-")
                for token in ("PREVENTIVO", "AI-SETUP", "AI-PROC-STD", "1.134,60", "€", "Pagina 1 di 1"):
                    self.assertIn(token, txt)
                black_fills = [d for d in page.get_drawings() if d.get("fill") == (0.0, 0.0, 0.0)]
                self.assertEqual(black_fills, [], f"Fill neri inattesi: {black_fills}")
                words = page.get_text("words")
                max_x1 = max(w[2] for w in words)
                self.assertLessEqual(max_x1, page.rect.width - 30.0, f"Overflow destro rilevato: {max_x1:.2f}")
            finally:
                pdf_doc.close()

            # Verifica DOCX
            docx_doc = Document(str(docx_out))
            self.assertGreaterEqual(len(docx_doc.tables), 4)
            def _collect_table_text(tbl) -> list[str]:
                out: list[str] = []
                for row in tbl.rows:
                    for cell in row.cells:
                        out.append(cell.text)
                        for nt in cell.tables:
                            out.extend(_collect_table_text(nt))
                return out

            all_text = "\n".join(p.text for p in docx_doc.paragraphs)
            for t in docx_doc.tables:
                all_text += "\n" + "\n".join(_collect_table_text(t))
            for token in ("STUDIO ANDREA SERGON", "AI-SETUP", "1.134,60", "€"):
                self.assertIn(token, all_text)
            footer_xml = docx_doc.sections[0].footer._element.xml
            self.assertIn("PAGE", footer_xml)
            self.assertIn("NUMPAGES", footer_xml)

    def test_build_multipage_report_all_blocks(self) -> None:
        spec = {
            "title": "Relazione Trimestrale",
            "theme": {"style": "modern", "compact": False},
            "running_header": "Relazione Trimestrale — Uso Interno",
            "header": {
                "brand": "Azienda Demo S.r.l.",
                "subtitle": "Relazione Operativa Q4",
                "badge_title": "REPORT",
                "badge_style": "plain",
                "meta": ["Periodo: Q4 2026", "Stato: Definitivo"],
            },
            "footer": {"text": "Riservato", "page_numbers": True},
            "blocks": [
                {
                    "type": "kpi_row",
                    "items": [
                        {"label": "Fatturato", "value": "€ 48.200", "sub": "+12% vs Q3"},
                        {"label": "Pratiche chiuse", "value": "134", "sub": "Tempo medio 2,1 gg"},
                        {"label": "Soddisfazione", "value": "98%", "sub": "Su 62 risposte"},
                    ],
                },
                {
                    "type": "callout",
                    "tone": "info",
                    "title": "Sintesi esecutiva",
                    "lines": ["Andamento **positivo** su tutte le linee di servizio."],
                },
                {"type": "heading", "text": "Punti principali", "level": 1},
                {
                    "type": "bullets",
                    "items": [
                        {"label": "Documenti", "text": "Tempi di preparazione dimezzati."},
                        "Riduzione degli errori manuali di trascrizione.",
                    ],
                },
                {"type": "divider"},
                {"type": "spacer", "pt": 6},
                {"type": "numbered", "items": ["Conferma piano Q1", "Aggiornamento listino"]},
                {"type": "page_break"},
                {"type": "heading", "text": "Dettaglio pagina 2", "level": 2},
                {
                    "type": "table",
                    "columns": [
                        {"label": "Area", "width": "40%"},
                        {"label": "Esito", "width": "60%"},
                    ],
                    "rows": [["Commerciale", "Obiettivi superati"], ["Operativa", "In linea"]],
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            spec_file = tdir / "report.json"
            docx_out = tdir / "report.docx"
            pdf_out = tdir / "report.pdf"
            spec_file.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

            proc = _run_cli(
                "build",
                "--spec", str(spec_file),
                "--docx", str(docx_out),
                "--pdf", str(pdf_out),
                "--no-backup",
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            res = json.loads(proc.stdout)
            self.assertEqual(res["pdf"]["pages"], 2)

            pdf_doc = pymupdf.open(str(pdf_out))
            try:
                self.assertIn("€ 48.200", pdf_doc[0].get_text())
                self.assertIn("Pagina 1 di 2", pdf_doc[0].get_text())
                self.assertIn("Dettaglio pagina 2", pdf_doc[1].get_text())
                self.assertIn("Pagina 2 di 2", pdf_doc[1].get_text())
            finally:
                pdf_doc.close()

            docx_doc = Document(str(docx_out))
            self.assertTrue(docx_out.is_file())
            self.assertIn("Relazione Trimestrale", docx_doc.sections[0].header.paragraphs[0].text)

    def test_build_stdin_and_no_backup(self) -> None:
        spec = {
            "title": "Lettera Formale",
            "theme": {"style": "classic"},
            "header": {"brand": "Studio Rossi", "meta": ["Trieste, 02/01/2027"], "badge_style": "plain"},
            "blocks": [{"type": "paragraph", "text": "Gentile Cliente, confermiamo la ricezione."}],
        }
        payload = json.dumps(spec, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            pdf_out = Path(tmp) / "lettera.pdf"
            bak_out = Path(tmp) / "lettera.pdf.bak"
            r1 = _run_cli("build", "--spec-stdin", "--pdf", str(pdf_out), "--no-backup", "--json", input_text=payload)
            self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)
            r2 = _run_cli("build", "--spec-stdin", "--pdf", str(pdf_out), "--no-backup", "--json", input_text=payload)
            self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)
            self.assertTrue(pdf_out.is_file())
            self.assertFalse(bak_out.exists(), "Con --no-backup non deve essere creato alcun .pdf.bak.")

    def test_alias_normalization_and_warnings(self) -> None:
        spec = {
            "title": "Alias Test",
            "header": {
                "brand": "Studio Alias",
                "badge_title": "PREVENTIVO",
                "meta": [["Numero", "1"]],
            },
            "blocks": [
                {
                    "type": "info_grid",
                    "left": {"label": "DESTINATARIO", "title": "Cliente Alias", "lines": ["Via Roma 1"]},
                    "right": {"label": "OGGETTO", "title": "Offerta", "lines": ["Test alias"]},
                },
                {
                    "type": "table",
                    "headers": ["Voce", "Importo"],
                    "align": ["left", "right"],
                    "rows": [["Setup", "€ 500,00"]],
                },
                {
                    "type": "summary_split",
                    "left": "Note pagamento standard",
                    "right": [{"label": "Totale", "value": "€ 500,00", "emphasis": True}],
                },
                {
                    "type": "signatures",
                    "items": ["Firma cliente"],
                },
                {"type": "unknown_block"},
            ],
        }
        payload = json.dumps(spec, ensure_ascii=False)
        with tempfile.TemporaryDirectory() as tmp:
            docx_out = Path(tmp) / "alias.docx"
            pdf_out = Path(tmp) / "alias.pdf"
            r = _run_cli(
                "build", "--spec-stdin",
                "--docx", str(docx_out),
                "--pdf", str(pdf_out),
                "--no-backup", "--json",
                input_text=payload,
            )
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
            res = json.loads(r.stdout)
            self.assertTrue(res["ok"])
            self.assertIn("warnings", res)
            self.assertTrue(any("unknown_block" in w for w in res["warnings"]))

            pdf_doc = pymupdf.open(str(pdf_out))
            try:
                txt = pdf_doc[0].get_text()
                self.assertNotIn("['Numero', '1']", txt)
                for expected in ("Numero: 1", "Cliente Alias", "Voce", "Importo", "Setup", "Note pagamento standard", "€ 500,00", "Firma cliente"):
                    self.assertIn(expected, txt)
            finally:
                pdf_doc.close()

            docx_doc = Document(str(docx_out))
            self.assertTrue(docx_out.is_file())
            self.assertGreaterEqual(len(docx_doc.tables), 4)


if __name__ == "__main__":
    unittest.main()
