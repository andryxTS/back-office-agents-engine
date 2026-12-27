#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import unittest
from datetime import datetime, date

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIDECAR_DIR = os.path.join(ROOT, "docx_preview_sidecar")
if SIDECAR_DIR not in sys.path:
    sys.path.insert(0, SIDECAR_DIR)

import universal_xlsx_engine as engine


class TestUniversalXlsxDates(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.xlsx_path = os.path.join(self.tmpdir.name, "dates_test.xlsx")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_roundtrip_native_dates_and_legacy_repair(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Riepilogo"

        ws["A1"] = "Descrizione"
        ws["B1"] = "Data"
        ws["C1"] = "Importo"

        # 1. datetime midnight nativo
        ws["A2"] = "Voce 1"
        ws["B2"] = datetime(2026, 10, 25, 0, 0, 0)
        ws["B2"].number_format = "DD/MM/YYYY"
        ws["C2"] = -1500
        ws["C2"].number_format = "€ #,##0.00;[Red]-€ #,##0.00"

        # 2. date nativo
        ws["A3"] = "Voce 2"
        ws["B3"] = date(2026, 11, 4)
        ws["B3"].number_format = "DD/MM/YYYY"

        # 3. stringa legacy T00:00:00
        ws["A4"] = "Voce 3"
        ws["B4"] = "2026-10-05T00:00:00"
        ws["B4"].number_format = "DD/MM/YYYY"

        wb.save(self.xlsx_path)

        # Lettura / inspect
        inspected = engine.inspect_or_read(self.xlsx_path)
        self.assertTrue(inspected["success"])
        cells = inspected["sheets"][0]["cells"]

        self.assertEqual(cells["B2"]["t"], "d")
        self.assertEqual(cells["B2"]["v"], "2026-10-25")
        self.assertNotIn("T00:00:00", str(cells["B2"]["v"]))

        self.assertEqual(cells["B3"]["t"], "d")
        self.assertEqual(cells["B3"]["v"], "2026-11-04")

        self.assertEqual(cells["B4"]["t"], "d")
        self.assertEqual(cells["B4"]["v"], "2026-10-05")
        self.assertNotIn("T00:00:00", str(cells["B4"]["v"]))

        # Salvataggio con date italiane, ISO, legacy T00:00:00, valuta negativa e testo normale
        payload = {
            "sheets": [
                {
                    "name": "Riepilogo",
                    "cells": {
                        "A1": {"v": "Descrizione", "t": "s"},
                        "B1": {"v": "Data", "t": "s"},
                        "C1": {"v": "Importo", "t": "s"},
                        "A2": {"v": "Voce 1", "t": "s"},
                        "B2": {"v": "28/10/2026", "t": "d"},
                        "C2": {"v": -1500, "t": "n", "num_format": "€ #,##0.00;[Red]-€ #,##0.00"},
                        "A3": {"v": "Voce 2", "t": "s"},
                        "B3": {"v": "2026-11-09", "t": "d"},
                        "A4": {"v": "Voce 3", "t": "s"},
                        "B4": {"v": "2026-10-14T00:00:00", "t": "s"},
                        "B5": {"v": "15/12/2026", "t": "s"},
                    },
                }
            ]
        }

        res = engine.save_xlsx_file(self.xlsx_path, payload)
        self.assertTrue(res["success"])

        wb_after = openpyxl.load_workbook(self.xlsx_path, data_only=False)
        ws_after = wb_after["Riepilogo"]

        for coord, exp in [
            ("B2", (2026, 10, 28)),
            ("B3", (2026, 11, 9)),
            ("B4", (2026, 10, 14)),
            ("B5", (2026, 12, 15)),
        ]:
            val = ws_after[coord].value
            self.assertIsInstance(val, (datetime, date), f"{coord} deve essere date/datetime nativo, non {type(val)}")
            self.assertEqual((val.year, val.month, val.day), exp)
            self.assertEqual(ws_after[coord].number_format, "DD/MM/YYYY")

        self.assertEqual(ws_after["C2"].value, -1500)
        self.assertIsInstance(ws_after["C2"].value, (int, float))
        self.assertEqual(ws_after["A2"].value, "Voce 1")

        # Verifica rilettura con datetime con orario non-zero
        ws_after["B6"] = datetime(2026, 10, 25, 14, 30, 0)
        wb_after.save(self.xlsx_path)
        inspected2 = engine.inspect_or_read(self.xlsx_path)
        self.assertEqual(inspected2["sheets"][0]["cells"]["B6"]["t"], "d")
        self.assertEqual(inspected2["sheets"][0]["cells"]["B6"]["v"], "2026-10-25 14:30:00")


if __name__ == "__main__":
    unittest.main()
