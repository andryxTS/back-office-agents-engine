#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_docx_coworking_ux.py
Suite di integrazione per il coworking Word a 4 mani:
- Working Draft (.draft.docx) autosave, ensure, SSE draft_changed, preferDraft=1
- Commit atomico da bozza a file definitivo con .bak e pulizia file temporaneo
- Discard bozza
- Contesto live editorState (selection, cursor, viewport) in /api/active-context
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

from docx import Document

WORKSPACE_DIR = Path(__file__).resolve().parent.parent
SIDECAR_DIR = WORKSPACE_DIR / "docx_preview_sidecar"
SERVER_MJS = SIDECAR_DIR / "server.mjs"


def find_free_port(start_port=3021, max_attempts=20):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 3021


def http_json(url, method="GET", body=None, timeout=6.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return resp.status, json.loads(raw)


class TestDocxCoworkingUx(unittest.TestCase):
    server_process = None
    server_port = None
    base_url = None
    temp_dir = None
    sample_docx = None
    _log_file = None

    @classmethod
    def setUpClass(cls):
        cls.server_port = find_free_port(3021)
        cls.base_url = f"http://127.0.0.1:{cls.server_port}"
        cls.temp_dir = tempfile.mkdtemp(prefix="test_docx_ux_")
        cls.sample_docx = Path(cls.temp_dir) / "Prova_Coworking.docx"

        doc = Document()
        doc.add_heading("Titolo Principale", level=1)
        doc.add_paragraph("Prima frase originale del documento.")
        doc.add_paragraph("Seconda frase da modificare insieme.")
        doc.save(str(cls.sample_docx))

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
                with urllib.request.urlopen(f"{cls.base_url}/api/list-docs", timeout=0.8) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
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

    def _read_doc_texts(self, path):
        doc = Document(str(path))
        return [p.text for p in doc.paragraphs if p.text.strip()]

    def test_01_full_draft_lifecycle_and_context(self):
        client_id = "test_client_ux_1"
        file_str = str(self.sample_docx)

        # 1. Registra presenza con editorState (selezione + cursore + viewport)
        status, res = http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "editor_state",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
                "isDirty": False,
                "hasDraft": False,
                "editorState": {
                    "selection": {
                        "hasSelection": True,
                        "text": "Seconda frase",
                        "length": 13,
                        "blockIndex": 2,
                        "blockTag": "p",
                        "blockText": "Seconda frase da modificare insieme.",
                        "heading": "Titolo Principale",
                        "page": 1,
                        "inTable": False,
                    },
                    "cursor": {
                        "hasCursor": True,
                        "blockIndex": 2,
                        "blockTag": "p",
                        "blockText": "Seconda frase da modificare insieme.",
                        "offsetInBlock": 13,
                        "beforeCaret": "Seconda frase",
                        "afterCaret": " da modificare insieme.",
                        "heading": "Titolo Principale",
                        "page": 1,
                        "inTable": False,
                    },
                    "viewport": {
                        "scrollTop": 0,
                        "scrollPercent": 0,
                        "currentPage": 1,
                        "pageCount": 1,
                        "visibleHeadings": ["Titolo Principale"],
                        "visibleTextPreview": "Titolo Principale\nPrima frase originale del documento.",
                    },
                },
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(res.get("ok"))

        # 2. /api/active-context espone editorState
        _, ctx = http_json(f"{self.base_url}/api/active-context")
        ac = ctx.get("activeClient")
        self.assertIsNotNone(ac)
        self.assertEqual(ac["editorState"]["selection"]["text"], "Seconda frase")
        self.assertEqual(ac["editorState"]["cursor"]["offsetInBlock"], 13)
        self.assertEqual(ac["editorState"]["viewport"]["visibleHeadings"], ["Titolo Principale"])

        # 3. /api/save-draft crea .draft.docx senza toccare il file su disco
        html_user_edit = """
        <div id="document-container">
          <section class="docx"><article>
            <h1>Titolo Principale</h1>
            <p>Prima frase modificata dall'utente.</p>
            <p>Seconda frase da modificare insieme.</p>
          </article></section>
        </div>
        """
        status, draft_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={"file": file_str, "html": html_user_edit, "clientId": client_id},
            timeout=10.0,
        )
        self.assertEqual(status, 200)
        self.assertTrue(draft_res.get("success"))
        draft_path = Path(draft_res["draftPath"])
        self.assertTrue(draft_path.is_file())
        self.assertNotEqual(draft_path.resolve(), self.sample_docx.resolve())

        # File originale su disco ancora intatto!
        orig_texts = self._read_doc_texts(self.sample_docx)
        self.assertIn("Prima frase originale del documento.", orig_texts)
        self.assertNotIn("Prima frase modificata dall'utente.", orig_texts)

        # Draft contiene la modifica dell'utente
        draft_texts = self._read_doc_texts(draft_path)
        self.assertIn("Prima frase modificata dall'utente.", draft_texts)

        # 4. /api/draft/ensure restituisce workingPath == draftPath
        _, ens = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": file_str, "flush": False, "createIfMissing": True},
        )
        self.assertTrue(ens.get("ok"))
        self.assertTrue(ens.get("hasDraft"))
        self.assertEqual(Path(ens["workingPath"]).resolve(), draft_path.resolve())

        # 5. Listener SSE per verificare draft_changed quando l'agente modifica draft_path
        events_found = []
        stop_evt = threading.Event()

        def listen_sse():
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.settimeout(4.0)
                s.connect(("127.0.0.1", self.server_port))
                s.sendall(
                    f"GET /api/events?clientId=sse_probe&view=docx&file={urllib.parse.quote(file_str)} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.server_port}\r\nAccept: text/event-stream\r\n\r\n".encode("utf-8")
                )
                buf = ""
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not stop_evt.is_set():
                    try:
                        chunk = s.recv(4096).decode("utf-8", errors="ignore")
                        if not chunk:
                            break
                        buf += chunk
                        if '"event":"draft_changed"' in buf:
                            events_found.append(buf)
                            break
                    except socket.timeout:
                        continue
            finally:
                s.close()

        t = threading.Thread(target=listen_sse, daemon=True)
        t.start()
        time.sleep(0.35)

        # L'agente modifica il draft .docx su disco
        d_agent = Document(str(draft_path))
        for p in d_agent.paragraphs:
            if "Seconda frase" in p.text:
                p.text = "Seconda frase migliorata dall'agente."
        d_agent.save(str(draft_path))

        t.join(timeout=4.5)
        stop_evt.set()
        self.assertTrue(events_found, "Atteso evento SSE draft_changed dopo modifica agente su draftPath")

        # Regression check: draftRevision NON deve incrementare ad ogni tick di pollActiveLocalFiles (1.5s)
        _, ctx_rev1 = http_json(f"{self.base_url}/api/active-context")
        rev_after_agent = (ctx_rev1.get("activeClient") or {}).get("draftRevision")
        self.assertIsNotNone(rev_after_agent)
        time.sleep(3.3)
        _, ctx_rev2 = http_json(f"{self.base_url}/api/active-context")
        self.assertEqual(
            (ctx_rev2.get("activeClient") or {}).get("draftRevision"),
            rev_after_agent,
            "draftRevision non deve aumentare senza nuove modifiche su disco (evita loop hot-reload)",
        )

        # 6. GET /api/docx?preferDraft=1 serve la bozza con header X-Backoffice-Source: draft
        url_draft = f"{self.base_url}/api/docx?file={urllib.parse.quote(file_str)}&preferDraft=1"
        with urllib.request.urlopen(url_draft, timeout=4) as resp:
            self.assertEqual(resp.headers.get("X-Backoffice-Source"), "draft")
            served_bytes = resp.read()
        self.assertGreater(len(served_bytes), 500)

        # 7. POST /api/save con commitDraftDirectly=True promuove la bozza su disco, crea .bak ed elimina il draft
        status, save_res = http_json(
            f"{self.base_url}/api/save",
            method="POST",
            body={"file": file_str, "html": "", "clientId": client_id, "commitDraftDirectly": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(save_res.get("success"))
        self.assertTrue(save_res.get("committedFromDraft"))
        self.assertFalse(draft_path.exists(), "Il file bozza temporaneo deve essere eliminato dopo Ctrl+S")
        self.assertTrue(Path(f"{self.sample_docx}.bak").is_file(), "Deve essere creato il backup .bak")

        final_texts = self._read_doc_texts(self.sample_docx)
        self.assertIn("Prima frase modificata dall'utente.", final_texts)
        self.assertIn("Seconda frase migliorata dall'agente.", final_texts)

    def test_02_draft_discard(self):
        file_str = str(self.sample_docx)
        _, ens = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": file_str, "flush": False, "createIfMissing": True},
        )
        self.assertTrue(ens.get("hasDraft"))
        draft_path = Path(ens["draftPath"])
        self.assertTrue(draft_path.exists())

        status, disc = http_json(
            f"{self.base_url}/api/draft/discard",
            method="POST",
            body={"file": file_str, "clientId": "test_client_ux_1"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(disc.get("ok"))
        self.assertFalse(draft_path.exists())

    def test_04_concurrent_agent_stale_write_preserves_user_edits_and_unbold(self):
        doc_path = Path(self.temp_dir) / "Concurrent_Test.docx"
        d = Document()
        d.add_paragraph("P1 da migliorare")
        p2 = d.add_paragraph()
        r2 = p2.add_run("P2 con grassetto")
        r2.bold = True
        d.add_paragraph("P3 originale")
        d.save(str(doc_path))

        file_str = str(doc_path)
        client_id = "test_client_concurrent"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "editor_state",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
            },
        )

        # 1. Agente chiama /api/draft/ensure -> crea bozza rev 1 e anchor=1
        _, ens = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": file_str, "flush": False, "createIfMissing": True},
        )
        self.assertTrue(ens.get("hasDraft"))
        draft_path = Path(ens["draftPath"])
        # Agente legge una copia "stale" al tempo T0
        stale_copy = Path(self.temp_dir) / "agent_stale.docx"
        shutil.copy2(draft_path, stale_copy)

        # 2. Mentre l'agente lavora, l'utente toglie grassetto a P2 e modifica P3 -> autosave rev 2
        html_user = """
        <div id="document-container">
          <section class="docx"><article>
            <p>P1 da migliorare</p>
            <p data-bo-dirty="1"><span data-bo-bold="0" data-bo-italic="0" data-bo-underline="0" data-bo-strike="0">P2 con grassetto</span></p>
            <p data-bo-dirty="1">P3 editato dall'utente</p>
          </article></section>
        </div>
        """
        status, u_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={"file": file_str, "html": html_user, "baseRevision": 1, "clientId": client_id},
            timeout=10.0,
        )
        self.assertEqual(status, 200)
        self.assertTrue(u_res.get("success"))
        user_rev = u_res["revision"]

        # 3. Listener SSE per catturare draft_changed con mergedUserEdits=true
        events = []
        stop_evt = threading.Event()

        def listen_sse():
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.settimeout(4.0)
                s.connect(("127.0.0.1", self.server_port))
                s.sendall(
                    f"GET /api/events?clientId=sse_conc&view=docx&file={urllib.parse.quote(file_str)} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.server_port}\r\nAccept: text/event-stream\r\n\r\n".encode("utf-8")
                )
                buf = ""
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline and not stop_evt.is_set():
                    try:
                        chunk = s.recv(4096).decode("utf-8", errors="ignore")
                        if not chunk:
                            break
                        buf += chunk
                        if '"event":"draft_changed"' in buf:
                            events.append(buf)
                            break
                    except socket.timeout:
                        continue
            finally:
                s.close()

        t = threading.Thread(target=listen_sse, daemon=True)
        t.start()
        time.sleep(0.3)

        # 4. Agente finisce e sovrascrive draft_path partendo dalla copia stale (senza le modifiche di P2/P3!)
        d_ag = Document(str(stale_copy))
        d_ag.paragraphs[0].text = "P1 migliorato dall'agente"
        d_ag.save(str(draft_path))

        t.join(timeout=6.5)
        stop_evt.set()
        self.assertTrue(events, "Atteso evento draft_changed dopo scrittura agente")
        self.assertIn('"mergedUserEdits":true', events[0])

        # Verifica che la bozza finale contenga SIA P1 agente SIA P2 senza grassetto SIA P3 utente
        merged = Document(str(draft_path))
        self.assertEqual(merged.paragraphs[0].text, "P1 migliorato dall'agente")
        self.assertEqual(merged.paragraphs[1].text, "P2 con grassetto")
        self.assertFalse(merged.paragraphs[1].runs[0].bold)
        self.assertEqual(merged.paragraphs[2].text, "P3 editato dall'utente")

        # 5. Test /api/draft/merge-client (simula modifica pending DOM mentre l'agente ha già scritto)
        # Base è user_rev (dove P3 è già dell'utente e P1 è originale). Agente ha appena scritto P1.
        html_pending_p3 = """
        <div id="document-container">
          <section class="docx"><article>
            <p>P1 da migliorare</p>
            <p>P2 con grassetto</p>
            <p data-bo-dirty="1">P3 aggiornato ancora dall'utente</p>
          </article></section>
        </div>
        """
        m_status, m_res = http_json(
            f"{self.base_url}/api/draft/merge-client",
            method="POST",
            body={"file": file_str, "html": html_pending_p3, "baseRevision": user_rev, "clientId": client_id},
            timeout=10.0,
        )
        self.assertEqual(m_status, 200)
        self.assertTrue(m_res.get("merged"))
        merged2 = Document(str(draft_path))
        self.assertEqual(merged2.paragraphs[0].text, "P1 migliorato dall'agente")
        self.assertEqual(merged2.paragraphs[2].text, "P3 aggiornato ancora dall'utente")

        # 6. Test scrittura stale via /api/save-draft (baseRevision dietro lastAgentRevision)
        d_ag2 = Document(str(draft_path))
        d_ag2.paragraphs[0].text = "P1 secondo giro agente"
        d_ag2.save(str(draft_path))
        time.sleep(2.0)  # lascia che il poller rilevi e aggiorni lastAgentRevision

        s_status, s_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={
                "file": file_str,
                "html": """
                <div id="document-container"><section class="docx"><article>
                  <p>P1 migliorato dall'agente</p>
                  <p>P2 con grassetto</p>
                  <p data-bo-dirty="1">P3 terzo giro utente</p>
                </article></section></div>
                """,
                "baseRevision": m_res["revision"],
                "clientId": client_id,
            },
            timeout=10.0,
        )
        self.assertEqual(s_status, 200)
        self.assertTrue(s_res.get("mergedWithAgent"))
        self.assertTrue(s_res.get("needsReload"))
        merged3 = Document(str(draft_path))
        self.assertEqual(merged3.paragraphs[0].text, "P1 secondo giro agente")
        self.assertEqual(merged3.paragraphs[2].text, "P3 terzo giro utente")

        # 7. Cleanup draft
        http_json(f"{self.base_url}/api/draft/discard", method="POST", body={"file": file_str, "clientId": client_id})

    def test_05_direct_disk_write_merges_with_active_draft(self):
        doc_path = Path(self.temp_dir) / "Direct_Disk_Test.docx"
        d = Document()
        d.add_paragraph("P1 disco originale")
        d.add_paragraph("P2 disco originale")
        d.save(str(doc_path))

        file_str = str(doc_path)
        client_id = "test_client_disk_merge"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "editor_state",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
            },
        )
        # Utente modifica P2 nella bozza
        _, u_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={
                "file": file_str,
                "html": """
                <div id="document-container"><section class="docx"><article>
                  <p>P1 disco originale</p>
                  <p data-bo-dirty="1">P2 modificato in bozza</p>
                </article></section></div>
                """,
                "baseRevision": 0,
                "clientId": client_id,
            },
            timeout=10.0,
        )
        draft_path = Path(u_res["draftPath"])
        time.sleep(1.8)  # fa sì che targetStat.mtimeMs superi updatedAt+1500ms al passo successivo

        # Agente scrive direttamente sul file su disco (modificando solo P1)
        d_disk = Document(str(doc_path))
        d_disk.paragraphs[0].text = "P1 riscritto su disco"
        d_disk.save(str(doc_path))

        # Attende che il poller (1.5s) rilevi e fonda in draft_path
        deadline = time.monotonic() + 5.0
        merged_ok = False
        while time.monotonic() < deadline:
            if draft_path.exists():
                chk = Document(str(draft_path))
                texts = [p.text for p in chk.paragraphs]
                if "P1 riscritto su disco" in texts and "P2 modificato in bozza" in texts:
                    merged_ok = True
                    break
            time.sleep(0.3)

        self.assertTrue(merged_ok, "La scrittura diretta su disco deve essere fusa con la bozza attiva senza scartarla")
        http_json(f"{self.base_url}/api/draft/discard", method="POST", body={"file": file_str, "clientId": client_id})

    def test_06_no_false_positive_file_changed_on_spurious_touch(self):
        doc_path = Path(self.temp_dir) / "Spurious_Watch_Test.docx"
        d = Document()
        d.add_paragraph("Riga originale per test falso positivo.")
        d.save(str(doc_path))
        orig_mtime = doc_path.stat().st_mtime

        file_str = str(doc_path)
        client_id = "test_client_spurious"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "editor_state",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
            },
        )
        _, u_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={
                "file": file_str,
                "html": """
                <div id="document-container"><section class="docx"><article>
                  <p data-bo-dirty="1">Riga modificata in bozza.</p>
                </article></section></div>
                """,
                "baseRevision": 0,
                "clientId": client_id,
            },
            timeout=10.0,
        )
        self.assertTrue(u_res.get("success"))
        draft_path = Path(u_res["draftPath"])
        self.assertTrue(draft_path.exists())

        file_changed_events = []
        stop_evt = threading.Event()

        def listen_sse():
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.settimeout(0.5)
                s.connect(("127.0.0.1", self.server_port))
                s.sendall(
                    f"GET /api/events?clientId=sse_spurious&view=docx&file={urllib.parse.quote(file_str)} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.server_port}\r\nAccept: text/event-stream\r\n\r\n".encode("utf-8")
                )
                buf = ""
                while not stop_evt.is_set():
                    try:
                        chunk = s.recv(4096).decode("utf-8", errors="ignore")
                        if not chunk:
                            break
                        buf += chunk
                        while "\n\n" in buf:
                            frame, buf = buf.split("\n\n", 1)
                            if '"event":"file_changed"' in frame and "Spurious_Watch_Test.docx" in frame:
                                file_changed_events.append(frame)
                    except socket.timeout:
                        continue
            finally:
                s.close()

        t = threading.Thread(target=listen_sse, daemon=True)
        t.start()
        time.sleep(0.35)

        # 1. Tocco spurio: lettura + cambio atime con mtime identico
        _ = doc_path.read_bytes()
        os.utime(doc_path, (time.time() + 5, orig_mtime))
        time.sleep(0.8)

        # 2. Micro-jitter mtime <= 200ms con stessa size
        os.utime(doc_path, (time.time() + 6, orig_mtime + 0.05))
        time.sleep(1.5)

        self.assertEqual(
            len(file_changed_events),
            0,
            f"Attesi 0 eventi file_changed per tocchi spuri, ricevuti: {file_changed_events}",
        )

        # 3. Caso positivo: conflitto reale non mergiabile (rimuovo rev_0 e riscrivo con mtime +3s)
        stem_prefix = draft_path.name.replace(".draft.docx", "")
        rev0_matches = list(draft_path.parent.glob(f"{stem_prefix}.rev_0.docx"))
        self.assertTrue(rev0_matches, f"Atteso snapshot rev_0 per {stem_prefix}")
        for f in rev0_matches:
            f.unlink()
        d_real = Document(str(doc_path))
        d_real.add_paragraph("Nuova riga scritta esternamente su disco.")
        d_real.save(str(doc_path))
        os.utime(doc_path, (time.time() + 3, orig_mtime + 3.0))

        deadline = time.monotonic() + 4.5
        while time.monotonic() < deadline and not file_changed_events:
            time.sleep(0.2)

        stop_evt.set()
        t.join(timeout=2.0)

        self.assertGreaterEqual(
            len(file_changed_events),
            1,
            "Atteso almeno 1 evento file_changed per conflitto reale non mergiabile su disco",
        )
        http_json(f"{self.base_url}/api/draft/discard", method="POST", body={"file": file_str, "clientId": client_id})

    def test_07_server_backed_undo_redo_across_reload_and_agent_edits(self):
        import re

        doc_path = Path(self.temp_dir) / "History_Test.docx"
        d = Document()
        d.add_paragraph("Riga iniziale su disco.")
        d.add_paragraph("Seconda riga su disco.")
        d.save(str(doc_path))

        file_str = str(doc_path)
        client_id = "test_client_history"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "editor_state",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
            },
        )

        # 1. Edit utente -> rev_1
        _, u_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={
                "file": file_str,
                "html": """
                <div id="document-container"><section class="docx"><article>
                  <p data-bo-dirty="1">Riga iniziale editata utente.</p>
                  <p>Seconda riga su disco.</p>
                </article></section></div>
                """,
                "baseRevision": 0,
                "clientId": client_id,
            },
            timeout=10.0,
        )
        self.assertTrue(u_res.get("success"))
        draft_path = Path(u_res["draftPath"])
        self.assertTrue(u_res["history"]["canUndo"])
        self.assertFalse(u_res["history"]["canRedo"])
        self.assertEqual(u_res["history"]["historyLength"], 2)

        # 2. Edit agente sulla bozza -> rev_2
        d_ag = Document(str(draft_path))
        d_ag.paragraphs[1].text = "Seconda riga aggiornata agente."
        d_ag.save(str(draft_path))
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            _, ctx = http_json(f"{self.base_url}/api/active-context")
            ac = ctx.get("activeClient") or {}
            if ac.get("draftHistory", {}).get("historyLength") == 3:
                break
            time.sleep(0.25)

        # 3. GET /?file=... deve iniettare window.INITIAL_DOCX_DRAFT_HISTORY con canUndo=true
        page_url = f"{self.base_url}/?file={urllib.parse.quote(file_str)}"
        with urllib.request.urlopen(page_url, timeout=5) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        m = re.search(r"window\.INITIAL_DOCX_DRAFT_HISTORY\s*=\s*(\{.*?\});", html)
        self.assertIsNotNone(m, "Atteso window.INITIAL_DOCX_DRAFT_HISTORY iniettato da GET /")
        init_hist = json.loads(m.group(1))
        self.assertTrue(init_hist["canUndo"])
        self.assertFalse(init_hist["canRedo"])
        self.assertEqual(init_hist["historyLength"], 3)

        # 4. 1° Undo torna lossless a rev_1 (annulla modifica agente)
        _, undo1 = http_json(
            f"{self.base_url}/api/draft/undo",
            method="POST",
            body={"file": file_str, "clientId": client_id},
        )
        self.assertTrue(undo1["success"])
        self.assertFalse(undo1["noop"])
        self.assertEqual(undo1["undoneBy"], "agent")
        self.assertTrue(undo1["history"]["canUndo"])
        self.assertTrue(undo1["history"]["canRedo"])
        self.assertFalse(undo1["history"]["atDiskState"])
        texts_u1 = self._read_doc_texts(draft_path)
        self.assertEqual(texts_u1, ["Riga iniziale editata utente.", "Seconda riga su disco."])

        # 5. 2° Undo torna lossless a rev_0 (stato salvato su disco)
        _, undo2 = http_json(
            f"{self.base_url}/api/draft/undo",
            method="POST",
            body={"file": file_str, "clientId": client_id},
        )
        self.assertTrue(undo2["success"])
        self.assertFalse(undo2["noop"])
        self.assertFalse(undo2["history"]["canUndo"])
        self.assertTrue(undo2["history"]["canRedo"])
        self.assertTrue(undo2["history"]["atDiskState"])
        texts_u2 = self._read_doc_texts(draft_path)
        self.assertEqual(texts_u2, ["Riga iniziale su disco.", "Seconda riga su disco."])

        # 6. Redo x2 ripristina rev_1 poi rev_2 (modifica agente)
        _, redo1 = http_json(
            f"{self.base_url}/api/draft/redo",
            method="POST",
            body={"file": file_str, "clientId": client_id},
        )
        self.assertTrue(redo1["success"])
        self.assertEqual(self._read_doc_texts(draft_path), ["Riga iniziale editata utente.", "Seconda riga su disco."])

        _, redo2 = http_json(
            f"{self.base_url}/api/draft/redo",
            method="POST",
            body={"file": file_str, "clientId": client_id},
        )
        self.assertTrue(redo2["success"])
        self.assertEqual(redo2["restoredBy"], "agent")
        self.assertEqual(self._read_doc_texts(draft_path), ["Riga iniziale editata utente.", "Seconda riga aggiornata agente."])

        # 7. Branching: undo a rev_1 poi nuovo save-draft con baseRevision=1 -> tronca redo senza merge spurio
        _, undo_branch = http_json(
            f"{self.base_url}/api/draft/undo",
            method="POST",
            body={"file": file_str, "clientId": client_id},
        )
        branch_rev = undo_branch["revision"]
        _, br_res = http_json(
            f"{self.base_url}/api/save-draft",
            method="POST",
            body={
                "file": file_str,
                "html": """
                <div id="document-container"><section class="docx"><article>
                  <p data-bo-dirty="1">Riga iniziale editata utente.</p>
                  <p data-bo-dirty="1">Seconda riga ramo alternativo.</p>
                </article></section></div>
                """,
                "baseRevision": branch_rev,
                "clientId": client_id,
            },
            timeout=10.0,
        )
        self.assertTrue(br_res["success"])
        self.assertFalse(br_res.get("mergedWithAgent"))
        self.assertTrue(br_res["history"]["canUndo"])
        self.assertFalse(br_res["history"]["canRedo"])
        self.assertEqual(self._read_doc_texts(draft_path), ["Riga iniziale editata utente.", "Seconda riga ramo alternativo."])

        # 8. Backfill legacy: rimuovi history/historyIndex dal meta.json e verifica ricostruzione automatica
        meta_path = draft_path.with_name(draft_path.name.replace(".draft.docx", ".draft.meta.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for k in ("history", "historyIndex", "activeRev", "maxRevision"):
            meta.pop(k, None)
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

        # Forza rilettura tramite GET / (invalida? activeDrafts ha oggetto in RAM: rimuoviamo e verifichiamo via undo o nuova istanza meta)
        # Aggiorniamo solo verifica con endpoint undo su bozza fresca dopo header check:
        with urllib.request.urlopen(page_url, timeout=5) as resp:
            html_bf = resp.read().decode("utf-8", errors="replace")
        m_bf = re.search(r"window\.INITIAL_DOCX_DRAFT_HISTORY\s*=\s*(\{.*?\});", html_bf)
        self.assertIsNotNone(m_bf)
        self.assertTrue(json.loads(m_bf.group(1))["canUndo"])

        # 9. Save definitivo pulisce bozza e snapshot
        _, save_res = http_json(
            f"{self.base_url}/api/save",
            method="POST",
            body={"file": file_str, "html": "", "clientId": client_id, "commitDraftDirectly": True},
        )
        self.assertTrue(save_res["success"])
        self.assertFalse(draft_path.exists())
        self.assertEqual(self._read_doc_texts(doc_path), ["Riga iniziale editata utente.", "Seconda riga ramo alternativo."])


if __name__ == "__main__":
    unittest.main(verbosity=2)
