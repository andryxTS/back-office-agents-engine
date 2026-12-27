#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_spreadsheet_safe_drafts_and_ops.py
Verifiche complete per:
1. sheet_ops.mjs: formula shift, copy_paste, format_range chirurgico, computeWorkbookDiff, inspectWorkbookData
2. universal_xlsx_engine.py apply-ops su .xlsx reale multi-foglio
3. gcloud_sync_engine.py push_gsheet con baseline diff chirurgico (mock Sheets/Drive API)
4. Ciclo end-to-end Safe Drafts + Undo/Redo + Discard + /api/sheet/ops + /api/sheet/inspect + Hook context
   su un'istanza isolata di server.mjs (porta libera)
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import openpyxl
from openpyxl.styles import Font, PatternFill

WORKSPACE_DIR = Path(__file__).resolve().parent.parent
SIDECAR_DIR = WORKSPACE_DIR / "docx_preview_sidecar"
SERVER_MJS = SIDECAR_DIR / "server.mjs"
SHEET_OPS_MJS = SIDECAR_DIR / "sheet_ops.mjs"
HOOK_SCRIPT = WORKSPACE_DIR / ".agents" / "hooks" / "sidecar_context_hook.py"

if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

import universal_xlsx_engine as xlsx_eng
import gcloud_sync_engine as gcloud_eng


def find_free_port(start_port=3071, max_attempts=30):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 3071


def http_json(url, method="GET", body=None, timeout=6.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return resp.status, json.loads(raw)


def run_hook(payload, base_url):
    env = os.environ.copy()
    env["BACKOFFICE_SIDECAR_URL"] = base_url
    proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=5.0,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Hook exited {proc.returncode}: {proc.stderr}")
    raw = proc.stdout.strip()
    return json.loads(raw) if raw else {}


class TestSheetOpsUnit(unittest.TestCase):
    def test_sheet_ops_formula_shift_copy_paste_format_and_diff(self):
        script = f"""
import assert from 'node:assert/strict';
import {{ shiftFormulaRefs, applyOpsToWorkbookData, computeWorkbookDiff, inspectWorkbookData }} from {json.dumps(SHEET_OPS_MJS.as_uri())};

assert.equal(shiftFormulaRefs('=SUM(F3:F5)', 1, 0), '=SUM(G3:G5)');
assert.equal(shiftFormulaRefs('=$A2*B$1', 1, 1), '=$A3*C$1');
assert.equal(shiftFormulaRefs('=IF(A1>0,"B1:C3",B1)', 2, 0), '=IF(C1>0,"B1:C3",D1)');

const wb = {{
  title: 'Nordica Test',
  sheets: [
    {{
      name: 'Ordini',
      gid: 0,
      max_row: 11,
      max_col: 10,
      cells: {{
        A1: {{ v: 'Codice', t: 's', bold: true, color: 'FFFFFF', bg: '1A73E8', align: 'center' }},
        J1: {{ v: 'Note', t: 's', bold: true, color: 'FFFFFF', bg: '1A73E8', align: 'center' }},
        F3: {{ v: 3200, t: 'n' }},
        F4: {{ v: 3278.69, t: 'n' }},
        F5: {{ v: 2377.05, t: 'n' }},
        G3: {{ v: 3904, t: 'n' }},
        G4: {{ v: 4000, t: 'n' }},
        G5: {{ v: 2900, t: 'n' }},
        A11: {{ v: 8855.74, f: '=SUM(F3:F5)', t: 'n', num_format: '#,##0.00', align: 'right' }}
      }}
    }},
    {{
      name: 'Altro',
      gid: 123,
      max_row: 2,
      max_col: 2,
      cells: {{
        A1: {{ v: 'Intatto', t: 's', bold: true }}
      }}
    }}
  ]
}};

const res = applyOpsToWorkbookData(wb, [
  {{ op: 'copy_paste', from: 'A11', to: 'B11', mode: 'all' }},
  {{ op: 'format_range', range: 'A1:J1', italic: true }}
], 'Ordini');

assert.equal(res.ok, true);
assert.deepEqual(res.touchedSheets, ['Ordini']);
const ord = res.data.sheets[0];
assert.equal(ord.cells.B11.f, '=SUM(G3:G5)');
assert.equal(ord.cells.B11.v, 10804);
assert.equal(ord.cells.B11.num_format, '#,##0.00');
assert.equal(ord.cells.A1.italic, true);
assert.equal(ord.cells.A1.bold, true);
assert.equal(ord.cells.A1.bg, '1A73E8');
assert.equal(ord.cells.A1.color, 'FFFFFF');
assert.equal(ord.cells.J1.italic, true);
assert.equal(ord.cells.J1.bold, true);

const diff = computeWorkbookDiff(wb, res.data);
assert.deepEqual(diff.dirtySheets, ['Ordini']);
assert.equal(diff.identical, false);

const insp = inspectWorkbookData(res.data, {{ sheet: 'Ordini', range: 'A11:B11' }});
assert.equal(insp.ok, true);
assert.equal(insp.sheets[0].gid, 0);
assert.equal(insp.sheets[0].headerRange, 'A1:J1');
assert.equal(insp.inspected.cells.B11.v, 10804);
console.log('OK');
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10.0,
        )
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr}\nstdout={proc.stdout}")
        self.assertIn("OK", proc.stdout)


class TestUniversalXlsxApplyOps(unittest.TestCase):
    def test_apply_ops_preserves_styles_and_other_sheet(self):
        with tempfile.TemporaryDirectory(prefix="test_xlsx_ops_") as td:
            xlsx_path = Path(td) / "demo.xlsx"
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Ordini"
            blue_fill = PatternFill(start_color="1A73E8", end_color="1A73E8", fill_type="solid")
            white_bold = Font(name="Arial", size=10, bold=True, color="FFFFFF")
            for col_idx, label in enumerate(["Codice", "B", "C", "D", "E", "Imponibile", "Ivato", "H", "I", "Note"], start=1):
                c = ws.cell(row=1, column=col_idx, value=label)
                c.font = Font(name=white_bold.name, size=white_bold.size, bold=True, color="FFFFFF")
                c.fill = PatternFill(start_color=blue_fill.start_color, end_color=blue_fill.end_color, fill_type="solid")
            ws["F3"] = 3200
            ws["F4"] = 3278.69
            ws["F5"] = 2377.05
            ws["G3"] = 3904
            ws["G4"] = 4000
            ws["G5"] = 2900
            ws["A11"] = "=SUM(F3:F5)"
            ws["A11"].number_format = "#,##0.00"

            ws2 = wb.create_sheet("Altro")
            ws2["A1"] = "Non toccare"
            ws2["A1"].font = Font(bold=True, italic=False)
            wb.save(str(xlsx_path))

            res = xlsx_eng.apply_ops_xlsx(str(xlsx_path), {
                "sheet": "Ordini",
                "ops": [
                    {"op": "copy_paste", "from": "A11", "to": "B11", "mode": "all"},
                    {"op": "format_range", "range": "A1:J1", "italic": True},
                ],
            })
            self.assertTrue(res["ok"])
            self.assertEqual(res["touchedSheets"], ["Ordini"])

            wb_after = openpyxl.load_workbook(str(xlsx_path), data_only=False)
            ws_a = wb_after["Ordini"]
            self.assertEqual(ws_a["B11"].value, "=SUM(G3:G5)")
            self.assertEqual(ws_a["B11"].number_format, "#,##0.00")
            self.assertTrue(ws_a["A1"].font.italic)
            self.assertTrue(ws_a["A1"].font.bold)
            self.assertTrue(ws_a["J1"].font.italic)
            self.assertTrue(ws_a["J1"].font.bold)
            self.assertEqual(ws_a["A1"].fill.start_color.rgb[-6:].upper(), "1A73E8")

            ws2_a = wb_after["Altro"]
            self.assertEqual(ws2_a["A1"].value, "Non toccare")
            self.assertFalse(ws2_a["A1"].font.italic)


class TestGcloudSurgicalBaselinePush(unittest.TestCase):
    def test_push_gsheet_with_baseline_skips_untouched_sheet_and_uses_granular_fields(self):
        captured_values = []
        captured_batch = []

        class _Exec:
            def __init__(self, payload):
                self._payload = payload
            def execute(self):
                return self._payload

        class _Values:
            def batchUpdate(self, spreadsheetId, body):
                captured_values.append(body)
                return _Exec({"totalUpdatedCells": 1})

        class _Spreadsheets:
            def get(self, spreadsheetId, fields=None):
                return _Exec({
                    "properties": {"title": "Test Sheet"},
                    "sheets": [
                        {"properties": {"title": "Ordini", "sheetId": 0}},
                        {"properties": {"title": "Altro", "sheetId": 555}},
                    ],
                })
            def values(self):
                return _Values()
            def batchUpdate(self, spreadsheetId, body):
                captured_batch.append(body)
                return _Exec({"replies": []})

        class _SheetsSvc:
            def spreadsheets(self):
                return _Spreadsheets()

        class _Files:
            def get(self, fileId, fields=None):
                return _Exec({"id": fileId, "name": "Test Sheet", "modifiedTime": "2026-12-27T12:00:00Z", "version": "42"})

        class _DriveSvc:
            def files(self):
                return _Files()

        baseline = {
            "sheets": [
                {
                    "name": "Ordini",
                    "cells": {
                        "A1": {"v": "Codice", "bold": True, "italic": False, "color": "FFFFFF", "bg": "1A73E8"},
                        "A11": {"v": 8855.74, "f": "=SUM(F3:F5)", "num_format": "#,##0.00"},
                    },
                },
                {
                    "name": "Altro",
                    "cells": {
                        "A1": {"v": "Intatto", "bold": True},
                    },
                },
            ]
        }
        payload = {
            "sheets": [
                {
                    "name": "Ordini",
                    "cells": {
                        "A1": {"v": "Codice", "bold": True, "italic": True, "color": "FFFFFF", "bg": "1A73E8"},
                        "A11": {"v": 8855.74, "f": "=SUM(F3:F5)", "num_format": "#,##0.00"},
                        "B11": {"v": 10804, "f": "=SUM(G3:G5)", "num_format": "#,##0.00"},
                    },
                },
                {
                    "name": "Altro",
                    "cells": {
                        "A1": {"v": "Intatto", "bold": True},
                    },
                },
            ]
        }

        with mock.patch.object(gcloud_eng, "_require_google_deps", lambda: None), \
             mock.patch.object(gcloud_eng, "get_sheets_service", return_value=_SheetsSvc()), \
             mock.patch.object(gcloud_eng, "get_drive_service", return_value=_DriveSvc()):
            res = gcloud_eng.push_gsheet("sheet_123", payload, baseline=baseline)

        self.assertTrue(res["ok"])
        self.assertEqual(res["touchedSheets"], ["Ordini"])
        self.assertEqual(len(captured_values), 1)
        data_ranges = captured_values[0]["data"]
        self.assertEqual(len(data_ranges), 1)
        self.assertEqual(data_ranges[0]["range"], "'Ordini'!B11")
        self.assertEqual(data_ranges[0]["values"], [["=SUM(G3:G5)"]])

        self.assertEqual(len(captured_batch), 1)
        reqs = captured_batch[0]["requests"]
        # A1 only changed italic; B11 added num_format
        a1_reqs = [r for r in reqs if r["repeatCell"]["range"]["startRowIndex"] == 0 and r["repeatCell"]["range"]["startColumnIndex"] == 0]
        self.assertEqual(len(a1_reqs), 1)
        self.assertEqual(a1_reqs[0]["repeatCell"]["fields"], "userEnteredFormat.textFormat.italic")
        self.assertTrue(a1_reqs[0]["repeatCell"]["cell"]["userEnteredFormat"]["textFormat"]["italic"])
        b11_reqs = [r for r in reqs if r["repeatCell"]["range"]["startRowIndex"] == 10 and r["repeatCell"]["range"]["startColumnIndex"] == 1]
        self.assertEqual(len(b11_reqs), 1)
        self.assertEqual(b11_reqs[0]["repeatCell"]["fields"], "userEnteredFormat.numberFormat")
        self.assertEqual(b11_reqs[0]["repeatCell"]["cell"]["userEnteredFormat"]["numberFormat"]["pattern"], "#,##0.00")


class TestSpreadsheetSafeDraftsE2E(unittest.TestCase):
    server_process = None
    server_port = None
    base_url = None
    temp_dir = None
    sample_xlsx = None
    _log_file = None

    @classmethod
    def setUpClass(cls):
        cls.server_port = find_free_port(3071)
        cls.base_url = f"http://127.0.0.1:{cls.server_port}"
        cls.temp_dir = tempfile.mkdtemp(prefix="test_sheet_drafts_e2e_")
        cls.sample_xlsx = Path(cls.temp_dir) / "Nordica_Test.xlsx"

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Ordini"
        for col_idx, lbl in enumerate(["Codice", "Tipo", "Cliente", "D", "E", "Imponibile", "Ivato"], start=1):
            c = ws.cell(row=1, column=col_idx, value=lbl)
            c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill(start_color="1A73E8", end_color="1A73E8", fill_type="solid")
        ws["F3"] = 3200
        ws["F4"] = 3278.69
        ws["F5"] = 2377.05
        ws["G3"] = 3904
        ws["G4"] = 4000
        ws["G5"] = 2900
        ws["A11"] = "=SUM(F3:F5)"
        ws["A11"].number_format = "#,##0.00"
        ws2 = wb.create_sheet("Altro")
        ws2["A1"] = "Intatto"
        wb.save(str(cls.sample_xlsx))

        env = os.environ.copy()
        env["ANTIGRAVITY_SIDECAR_WEB_PORT"] = str(cls.server_port)
        env["BACKOFFICE_DOCS_DIR"] = str(cls.temp_dir)

        cls._log_file = open(os.path.join(cls.temp_dir, "server.log"), "w+", encoding="utf-8", errors="replace")
        cls.server_process = subprocess.Popen(
            ["node", str(SERVER_MJS)],
            env=env,
            cwd=str(WORKSPACE_DIR),
            stdout=cls._log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.time() + 8.0
        ready = False
        while time.time() < deadline:
            if cls.server_process.poll() is not None:
                cls._log_file.flush()
                cls._log_file.seek(0)
                raise RuntimeError("Server terminated early:\n" + cls._log_file.read())
            try:
                with urllib.request.urlopen(f"{cls.base_url}/api/active-context", timeout=0.8) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.15)
        if not ready:
            cls.server_process.terminate()
            raise RuntimeError("Server did not start in time")

    @classmethod
    def tearDownClass(cls):
        if cls.server_process:
            try:
                cls.server_process.terminate()
                cls.server_process.wait(timeout=3)
            except Exception:
                try:
                    cls.server_process.kill()
                except Exception:
                    pass
        if cls._log_file:
            try:
                cls._log_file.close()
            except Exception:
                pass
        if cls.temp_dir and os.path.exists(cls.temp_dir):
            shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_excel_editor_fetchfile_preserves_draft_source_param(self):
        html_path = SIDECAR_DIR / "excel_editor.html"
        html_text = html_path.read_text(encoding="utf-8")
        start = html_text.index("async function fetchFile(")
        end = html_text.index("async function handleExternalDiskUpdate(", start)
        fetch_body = html_text[start:end]
        self.assertIn("(opts && opts.forceDisk) ? '&source=disk' : ''", fetch_body)
        self.assertIn("${sourceParam}", fetch_body)
        self.assertNotIn("encodeURIComponent(targetPath)}&source=disk", fetch_body)

    def test_01_excel_safe_draft_ops_undo_redo_discard(self):
        fpath = str(self.sample_xlsx)
        # Apply ops -> touches ONLY draft, never original file on disk
        st, ops_res = http_json(f"{self.base_url}/api/sheet/ops", method="POST", body={
            "file": fpath,
            "sheet": "Ordini",
            "ops": [
                {"op": "copy_paste", "from": "A11", "to": "B11", "mode": "all"},
                {"op": "format_range", "range": "A1:G1", "italic": True},
            ],
        })
        self.assertEqual(st, 200)
        self.assertTrue(ops_res["ok"])
        self.assertEqual(ops_res["mode"], "xlsx_draft")
        self.assertTrue(ops_res["history"]["canUndo"])

        # Original on disk MUST be untouched
        wb_disk = openpyxl.load_workbook(fpath, data_only=False)
        self.assertIsNone(wb_disk["Ordini"]["B11"].value)
        self.assertFalse(wb_disk["Ordini"]["A1"].font.italic)

        # GET /api/xlsx-data?meta=1 returns lightweight draft metadata without sheets
        _, meta_after_ops = http_json(f"{self.base_url}/api/xlsx-data?file={urllib.request.quote(fpath)}&meta=1")
        self.assertTrue(meta_after_ops["ok"])
        self.assertTrue(meta_after_ops["fromDraft"])
        self.assertTrue(meta_after_ops["hasDraft"])
        self.assertGreaterEqual(meta_after_ops["draftRevision"], 1)
        self.assertNotIn("sheets", meta_after_ops)

        # GET /api/xlsx-data serves draft
        _, xdata = http_json(f"{self.base_url}/api/xlsx-data?file={urllib.request.quote(fpath)}")
        self.assertTrue(xdata["fromDraft"])
        ord_cells = xdata["sheets"][0]["cells"]
        self.assertEqual(ord_cells["B11"]["f"], "=SUM(G3:G5)")
        self.assertTrue(ord_cells["A1"]["italic"])
        self.assertTrue(ord_cells["A1"]["bold"])

        # Undo -> reverts to rev_0
        _, u_res = http_json(f"{self.base_url}/api/xlsx-draft/undo", method="POST", body={"file": fpath})
        self.assertTrue(u_res["success"])
        self.assertFalse(u_res["fromDraft"])
        self.assertTrue(u_res["history"]["atDiskState"])
        self.assertEqual(u_res["data"]["sheets"][0]["cells"].get("B11", {}).get("v", ""), "")
        self.assertNotIn("f", u_res["data"]["sheets"][0]["cells"].get("B11", {}))

        # Redo -> restores rev_1
        _, r_res = http_json(f"{self.base_url}/api/xlsx-draft/redo", method="POST", body={"file": fpath})
        self.assertTrue(r_res["success"])
        self.assertTrue(r_res["fromDraft"])
        self.assertEqual(r_res["data"]["sheets"][0]["cells"]["B11"]["f"], "=SUM(G3:G5)")

        # Discard
        _, d_res = http_json(f"{self.base_url}/api/xlsx-draft/discard", method="POST", body={"file": fpath})
        self.assertTrue(d_res["ok"])

        # GET /api/xlsx-data?meta=1 confirms clean baseline state after discard
        _, meta_after_discard = http_json(f"{self.base_url}/api/xlsx-data?file={urllib.request.quote(fpath)}&meta=1")
        self.assertTrue(meta_after_discard["ok"])
        self.assertFalse(meta_after_discard["fromDraft"])
        self.assertTrue(meta_after_discard["hasDraft"])
        self.assertEqual(meta_after_discard["draftRevision"], 0)
        self.assertTrue(meta_after_discard["draftHistory"]["atDiskState"])

    def test_02_gsheet_safe_draft_ops_undo_redo_inspect_and_hook(self):
        gid = f"test_gsheet_{int(time.time() * 1000)}"
        try:
            # Seed baseline draft (no real Google API call needed)
            st_init, init_res = http_json(f"{self.base_url}/api/gsheet-draft/sync", method="POST", body={
                "id": gid,
                "initBaseline": True,
                "title": "Nordica Cloud Demo",
                "baseRevisionId": "rev-100",
                "sheets": [
                    {
                        "name": "Ordini",
                        "gid": 0,
                        "max_row": 11,
                        "max_col": 10,
                        "cells": {
                            "A1": {"v": "Codice", "t": "s", "bold": True, "color": "FFFFFF", "bg": "1A73E8", "align": "center"},
                            "J1": {"v": "Note", "t": "s", "bold": True, "color": "FFFFFF", "bg": "1A73E8", "align": "center"},
                            "F3": {"v": 3200, "t": "n"},
                            "F4": {"v": 3278.69, "t": "n"},
                            "F5": {"v": 2377.05, "t": "n"},
                            "G3": {"v": 3904, "t": "n"},
                            "G4": {"v": 4000, "t": "n"},
                            "G5": {"v": 2900, "t": "n"},
                            "A11": {"v": 8855.74, "f": "=SUM(F3:F5)", "t": "n", "num_format": "#,##0.00"},
                        },
                    },
                    {
                        "name": "Stato_Fatture",
                        "gid": 542477772,
                        "max_row": 1,
                        "max_col": 1,
                        "cells": {"A1": {"v": "Intatto", "t": "s", "bold": True}},
                    },
                ],
            })
            self.assertEqual(st_init, 200)
            self.assertTrue(init_res["success"])
            self.assertTrue(init_res["history"]["atDiskState"])

            # Apply agent ops via /api/sheet/ops
            st_ops, ops_res = http_json(f"{self.base_url}/api/sheet/ops", method="POST", body={
                "sheetId": gid,
                "sheet": "Ordini",
                "ops": [
                    {"op": "copy_paste", "from": "A11", "to": "B11", "mode": "all"},
                    {"op": "format_range", "range": "A1:J1", "italic": True},
                ],
            })
            self.assertEqual(st_ops, 200)
            self.assertTrue(ops_res["ok"])
            self.assertEqual(ops_res["mode"], "gsheet_draft")
            self.assertEqual(ops_res["touchedSheets"], ["Ordini"])

            # Pull serves local draft instantaneously
            _, pull_res = http_json(f"{self.base_url}/api/gsheet/pull?id={gid}")
            self.assertTrue(pull_res["fromDraft"])
            ord_sh = pull_res["sheets"][0]
            self.assertEqual(ord_sh["cells"]["B11"]["f"], "=SUM(G3:G5)")
            self.assertEqual(ord_sh["cells"]["B11"]["v"], 10804)
            self.assertTrue(ord_sh["cells"]["A1"]["italic"])
            self.assertTrue(ord_sh["cells"]["A1"]["bold"])
            self.assertEqual(pull_res["sheets"][1]["cells"]["A1"]["v"], "Intatto")
            self.assertFalse(pull_res["sheets"][1]["cells"]["A1"].get("italic", False))

            # Inspect returns gid, usedRange, headerRange, headers
            _, insp = http_json(f"{self.base_url}/api/sheet/inspect?sheetId={gid}&sheet=Ordini&range=A11:B11")
            self.assertTrue(insp["ok"])
            self.assertEqual(insp["sheets"][0]["gid"], 0)
            self.assertEqual(insp["sheets"][0]["headerRange"], "A1:J1")
            self.assertEqual(insp["inspected"]["cells"]["B11"]["v"], 10804)

            # Undo -> rev 0
            _, u_res = http_json(f"{self.base_url}/api/gsheet-draft/undo", method="POST", body={"id": gid})
            self.assertTrue(u_res["success"])
            self.assertFalse(u_res["fromDraft"])
            self.assertEqual(u_res["undoneBy"], "agent")
            self.assertEqual(u_res["data"]["sheets"][0]["cells"].get("B11", {}).get("v", ""), "")
            self.assertNotIn("f", u_res["data"]["sheets"][0]["cells"].get("B11", {}))

            # Redo -> rev 1
            _, r_res = http_json(f"{self.base_url}/api/gsheet-draft/redo", method="POST", body={"id": gid})
            self.assertTrue(r_res["success"])
            self.assertTrue(r_res["fromDraft"])
            self.assertEqual(r_res["data"]["sheets"][0]["cells"]["B11"]["v"], 10804)

            # Hook injects gid, usedRange, headerRange, headers, and /api/sheet/ops guidance
            http_json(f"{self.base_url}/api/client-presence", method="POST", body={
                "clientId": "gs_hook_c1",
                "action": "update",
                "view": "gsheet",
                "sheetId": gid,
                "isCloud": True,
                "title": "Nordica Cloud Demo",
                "visible": True,
                "focused": True,
                "editorState": {
                    "spreadsheet": {
                        "sheetName": "Ordini",
                        "sheetGid": 0,
                        "sheetCount": 2,
                        "sheetNames": ["Ordini", "Stato_Fatture"],
                        "usedRange": "A1:J11",
                        "headerRow": 1,
                        "headerRange": "A1:J1",
                        "headers": ["Codice", "Tipo", "Cliente", "", "", "Imponibile", "Ivato", "", "", "Note"],
                        "activeCoord": "A11",
                        "value": "8.855,74",
                        "formula": "=SUM(F3:F5)",
                        "numFormat": "#,##0.00",
                        "format": {"bold": False, "italic": False, "underline": False},
                    }
                },
            })
            with tempfile.TemporaryDirectory(prefix="test_gs_hook_") as td:
                state_file = Path(td) / "scratch" / ".sidecar_context_hook_state.json"
                state_file.parent.mkdir(parents=True, exist_ok=True)
                state_file.write_text(json.dumps({"skip_service_chat": False}), encoding="utf-8")
                hook_out = run_hook({
                    "conversationId": "conv-gs-hook",
                    "artifactDirectoryPath": td,
                    "transcriptPath": "",
                    "invocationNum": 0,
                }, self.base_url)
                msg = hook_out["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("gid=0", msg)
                self.assertIn("range usato=A1:J11", msg)
                self.assertIn("Intestazione (A1:J1)", msg)
                self.assertIn("/api/sheet/ops", msg)
        finally:
            try:
                http_json(f"{self.base_url}/api/client-presence", method="POST", body={"clientId": "gs_hook_c1", "action": "leave"})
            except Exception:
                pass
            try:
                http_json(f"{self.base_url}/api/gsheet-draft/discard", method="POST", body={"id": gid})
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
