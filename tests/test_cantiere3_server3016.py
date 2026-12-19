#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_cantiere3_server3016.py
Suite di collaudo e certificazione per il Cantiere L2-3:
Evoluzione Minibrowser :3016, Router Dinamico, Nuovi Viewer e API Endpoints.

Verifica:
1. Esistenza e integrità dei 4 viewer HTML:
   - fatturapa_viewer.html
   - sepa_viewer.html
   - sqlite_viewer.html
   - split_viewer.html
2. Validità sintattica di docx_preview_sidecar/server.mjs (node --check)
3. Router HTTP dinamico su porta isolata:
   - /api/list-docs (.docx, .xlsx, .pdf, .xml, .p7m, .sqlite, .db)
   - /api/events (SSE Stream)
   - GET /?file=test.docx -> index.html (Word)
   - GET /?file=test.xlsx -> excel_editor.html (Excel)
   - GET /?file=test.pdf -> pdf_editor.html (PDF)
   - GET /?file=IT01234567890_FPR01.xml -> fatturapa_viewer.html
   - GET /?file=Distinta.xml&view=sepa -> sepa_viewer.html
   - GET /?file=termoidraulica.sqlite -> sqlite_viewer.html
   - GET /split?left=...&right=... -> split_viewer.html
4. Nuovi Endpoint API REST:
   - GET /api/fatturapa-data
   - GET /api/sepa-data
   - GET /api/sqlite-data
   - POST /api/sqlite-save
"""

import os
import sys
import json
import time
import socket
import sqlite3
import tempfile
import unittest
import subprocess
import urllib.request
import urllib.parse
from pathlib import Path

# Percorsi principali del workspace
WORKSPACE_DIR = Path(__file__).resolve().parent.parent
SIDECAR_DIR = WORKSPACE_DIR / "docx_preview_sidecar"
SERVER_MJS = SIDECAR_DIR / "server.mjs"

# Trova una porta libera dinamica per i test (default 3019 o prima libera)
def find_free_port(start_port=3019, max_attempts=20):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(('127.0.0.1', p))
                return p
            except OSError:
                continue
    return 3019


class TestCantiere3HtmlViewers(unittest.TestCase):
    """Verifica presenza e segnaposto essenziali dei 4 template HTML creati in L2-3."""

    def test_fatturapa_viewer_exists(self):
        p = SIDECAR_DIR / "fatturapa_viewer.html"
        self.assertTrue(p.exists(), f"File non trovato: {p}")
        self.assertGreater(p.stat().st_size, 5000, "Dimensioni insufficienti per fatturapa_viewer.html")
        content = p.read_text(encoding="utf-8")
        self.assertIn("/*__FATTURAPA_INLINE_DATA__*/", content)
        self.assertIn("FatturaPA Studio", content)

    def test_sepa_viewer_exists(self):
        p = SIDECAR_DIR / "sepa_viewer.html"
        self.assertTrue(p.exists(), f"File non trovato: {p}")
        self.assertGreater(p.stat().st_size, 5000, "Dimensioni insufficienti per sepa_viewer.html")
        content = p.read_text(encoding="utf-8")
        self.assertIn("/*__SEPA_INLINE_DATA__*/", content)
        self.assertIn("SEPA", content)

    def test_sqlite_viewer_exists(self):
        p = SIDECAR_DIR / "sqlite_viewer.html"
        self.assertTrue(p.exists(), f"File non trovato: {p}")
        self.assertGreater(p.stat().st_size, 5000, "Dimensioni insufficienti per sqlite_viewer.html")
        content = p.read_text(encoding="utf-8")
        self.assertIn("/*__SQLITE_INLINE_DATA__*/", content)
        self.assertIn("sqlite", content.lower())

    def test_split_viewer_exists(self):
        p = SIDECAR_DIR / "split_viewer.html"
        self.assertTrue(p.exists(), f"File non trovato: {p}")
        self.assertGreater(p.stat().st_size, 5000, "Dimensioni insufficienti per split_viewer.html")
        content = p.read_text(encoding="utf-8")
        self.assertIn("/*__SPLIT_INLINE_DATA__*/", content)
        self.assertIn("Split-View", content)


class TestCantiere3ServerSyntax(unittest.TestCase):
    """Verifica la validità sintattica Node.js di server.mjs."""

    def test_node_check_server_mjs(self):
        cmd = ["node", "--check", str(SERVER_MJS)]
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(
            res.returncode, 0,
            f"Errore di sintassi in server.mjs:\nStdout: {res.stdout}\nStderr: {res.stderr}"
        )


class TestCantiere3ServerHttpRoutes(unittest.TestCase):
    """Avvia il server in un sottoprocesso isolato ed esegue i test su rotte e API."""

    server_process = None
    server_port = None
    base_url = None
    temp_dir = None
    temp_db_path = None
    _server_log_path = None
    _server_log_file = None

    @classmethod
    def setUpClass(cls):
        cls.server_port = find_free_port(3019)
        cls.base_url = f"http://127.0.0.1:{cls.server_port}"
        cls.temp_dir = tempfile.mkdtemp(prefix="test_server3016_")

        # Crea un database SQLite temporaneo per testare /api/sqlite-save e /api/sqlite-data
        cls.temp_db_path = os.path.join(cls.temp_dir, "test_sidecar.sqlite")
        conn = sqlite3.connect(cls.temp_db_path)
        cur = conn.cursor()
        cur.execute("CREATE TABLE test_items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, val REAL);")
        cur.execute("INSERT INTO test_items (name, val) VALUES ('Valvola A', 45.5);")
        cur.execute("INSERT INTO test_items (name, val) VALUES ('Caldaia B', 1200.0);")
        conn.commit()
        conn.close()

        # Avvia server.mjs come sottoprocesso con variabili d'ambiente dedicate.
        # Redirect su file temporaneo per evitare deadlock del buffer pipe (4KB) su Windows.
        env = os.environ.copy()
        env["ANTIGRAVITY_SIDECAR_WEB_PORT"] = str(cls.server_port)
        env["BACKOFFICE_DOCS_DIR"] = str(WORKSPACE_DIR)

        cls._server_log_path = os.path.join(cls.temp_dir, "server.log")
        cls._server_log_file = open(cls._server_log_path, "w+", encoding="utf-8", errors="replace")

        cls.server_process = subprocess.Popen(
            ["node", str(SERVER_MJS)],
            env=env,
            cwd=str(WORKSPACE_DIR),
            stdout=cls._server_log_file,
            stderr=subprocess.STDOUT,
            text=True
        )

        # Attendi che il server sia attivo interrogando /api/list-docs
        start_time = time.time()
        server_ready = False
        while time.time() - start_time < 8.0:
            if cls.server_process.poll() is not None:
                cls._server_log_file.flush()
                cls._server_log_file.seek(0)
                log_out = cls._server_log_file.read()
                raise RuntimeError(f"Il server si è arrestato precocemente:\nOutput: {log_out}")
            try:
                with urllib.request.urlopen(f"{cls.base_url}/api/list-docs", timeout=0.8) as resp:
                    if resp.status == 200:
                        server_ready = True
                        break
            except Exception:
                time.sleep(0.3)

        if not server_ready:
            cls.server_process.terminate()
            raise RuntimeError(f"Server non risponde su {cls.base_url} entro il timeout stabilito.")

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
        if cls._server_log_file:
            try:
                cls._server_log_file.close()
            except Exception:
                pass
        if cls.temp_dir and os.path.exists(cls.temp_dir):
            import shutil
            try:
                shutil.rmtree(cls.temp_dir, ignore_errors=True)
            except Exception:
                pass

    def test_01_api_list_docs(self):
        """Verifica che /api/list-docs restituisca un array JSON valido con le estensioni supportate."""
        url = f"{self.base_url}/api/list-docs"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertIsInstance(data, list)
            self.assertGreater(len(data), 0)
            # Verifica presenza di estensioni supportate
            exts = {os.path.splitext(f)[1].lower() for f in data}
            self.assertTrue(any(e in exts for e in ['.xml', '.sqlite', '.docx', '.xlsx', '.pdf']))

    def test_02_api_events_sse(self):
        """Verifica che l'endpoint SSE /api/events risponda e invii l'evento 'connected'."""
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(3.0)
            s.connect(('127.0.0.1', self.server_port))
            req = f"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:{self.server_port}\r\nAccept: text/event-stream\r\n\r\n"
            s.sendall(req.encode('utf-8'))
            raw_resp = ""
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                chunk = s.recv(1024).decode('utf-8', errors='ignore')
                if not chunk:
                    break
                raw_resp += chunk
                if '"event":"connected"' in raw_resp:
                    break
            self.assertIn("200 OK", raw_resp)
            self.assertIn("text/event-stream", raw_resp)
            self.assertIn('"event":"connected"', raw_resp)
        finally:
            s.close()

    def test_03_route_word_viewer(self):
        """Verifica che un file .docx serva index.html (Word A4)."""
        url = f"{self.base_url}/?file=documento.docx"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_DOCX_FILENAME", html)

    def test_04_route_excel_viewer(self):
        """Verifica che un file .xlsx serva excel_editor.html."""
        url = f"{self.base_url}/?file=Preventivo_e_Budget_2026.xlsx"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_XLSX_FILENAME", html)

    def test_05_route_pdf_viewer(self):
        """Verifica che un file .pdf serva pdf_editor.html."""
        url = f"{self.base_url}/?file=Contratto_Consulenza_2026.pdf"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_PDF_FILENAME", html)

    def test_06_route_fatturapa_viewer(self):
        """Verifica che un file .xml FatturaPA serva fatturapa_viewer.html."""
        url = f"{self.base_url}/?file=Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Fatture_Ricevute/IT01234567890_FPR01.xml"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_FATTURAPA_FILENAME", html)
            self.assertIn("FatturaPA Studio", html)

    def test_07_route_sepa_viewer(self):
        """Verifica che un file XML con view=sepa serva sepa_viewer.html."""
        url = f"{self.base_url}/?file=Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Distinta_Bonifici_Fornitori_Regolari.xml&view=sepa"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_SEPA_FILENAME", html)
            self.assertIn("SEPA Payment Order Studio", html)

    def test_08_route_sqlite_viewer(self):
        """Verifica che un file .sqlite serva sqlite_viewer.html."""
        url = f"{self.base_url}/?file=Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/termoidraulica.sqlite"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_SQLITE_FILENAME", html)
            self.assertIn("SQLite Studio", html)

    def test_09_route_split_viewer(self):
        """Verifica che /split (o parametri left e right) serva split_viewer.html."""
        left = "Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Fatture_Ricevute/IT01234567890_FPR01.xml"
        right = "Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/termoidraulica.sqlite"
        url = f"{self.base_url}/split?left={urllib.parse.quote(left)}&right={urllib.parse.quote(right)}"
        with urllib.request.urlopen(url, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("INITIAL_LEFT_FILE", html)
            self.assertIn("INITIAL_RIGHT_FILE", html)
            self.assertIn("Split-View Comparativa", html)

    def test_10_api_fatturapa_data(self):
        """Verifica l'endpoint GET /api/fatturapa-data con ispezione reale del file XML."""
        xml_rel = "Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Fatture_Ricevute/IT01234567890_FPR01.xml"
        url = f"{self.base_url}/api/fatturapa-data?file={urllib.parse.quote(xml_rel)}"
        with urllib.request.urlopen(url, timeout=4) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success", False))
            self.assertIn("header", data)
            self.assertIn("documento", data)
            self.assertIn("linee", data)

    def test_11_api_sepa_data(self):
        """Verifica l'endpoint GET /api/sepa-data con ispezione reale del file SEPA pain.001."""
        sepa_rel = "Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/Distinta_Bonifici_Fornitori_Regolari.xml"
        url = f"{self.base_url}/api/sepa-data?file={urllib.parse.quote(sepa_rel)}"
        with urllib.request.urlopen(url, timeout=4) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success", False))
            self.assertIn("header", data)
            self.assertIn("transactions", data)
            self.assertIn("quadratura", data)

    def test_12_api_sqlite_data(self):
        """Verifica l'endpoint GET /api/sqlite-data con lettura schema e righe."""
        db_rel = "Demo_Sandbox_AB/Termoidraulica_Rossi_Srl/termoidraulica.sqlite"
        url = f"{self.base_url}/api/sqlite-data?file={urllib.parse.quote(db_rel)}&table=fatture_emesse_clienti"
        with urllib.request.urlopen(url, timeout=4) as resp:
            self.assertEqual(resp.status, 200)
            data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(data.get("success", False))
            self.assertIn("tables", data)
            self.assertIn("fatture_emesse_clienti", data["tables"])
            table_info = data["tables"]["fatture_emesse_clienti"]
            self.assertGreater(table_info.get("count", 0), 0)

    def test_13_api_sqlite_save(self):
        """Verifica l'endpoint POST /api/sqlite-save con mutazione reale su database temporaneo."""
        url = f"{self.base_url}/api/sqlite-save"
        payload = {
            "file": self.temp_db_path,
            "table": "test_items",
            "rows": [
                {"id": 1, "name": "Valvola Smart C", "val": 52.0},
                {"id": 2, "name": "Caldaia Modificata", "val": 1350.0}
            ],
            "changes": {
                "updated": [{"id": 1, "name": "Valvola Smart C", "val": 52.0}],
                "inserted": [],
                "deleted": []
            }
        }
        body_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body_bytes,
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            self.assertEqual(resp.status, 200)
            res_data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(res_data.get("success", False))

        # Verifica su SQLite che la riga sia stata aggiornata
        conn = sqlite3.connect(self.temp_db_path)
        cur = conn.cursor()
        cur.execute("SELECT name, val FROM test_items WHERE id = 1;")
        row = cur.fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "Valvola Smart C")
        self.assertEqual(row[1], 52.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
