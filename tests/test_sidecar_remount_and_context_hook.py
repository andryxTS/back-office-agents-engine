#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_sidecar_remount_and_context_hook.py
Test di integrazione per:
1. Handoff trasparente su remount iframe GET / (Nuova Chat -> Conversazione)
2. Conservazione working draft (.draft.docx) durante il remount
3. Azzeramento sessione su GET /?view=launcher e POST /api/navigate { launcher: true }
4. Scadenza automatica della finestra di handoff (BACKOFFICE_HANDOFF_WINDOW_MS)
5. Esposizione lastActiveDocument in /api/active-context e fallback in tools/active_context.py
6. Fallback di POST /api/draft/ensure senza file durante la finestra di remount
7. Hook PreInvocation .agents/hooks/sidecar_context_hook.py (inject, dedup, change, launcher, offline, invocationNum != 0)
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
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from docx import Document

WORKSPACE_DIR = Path(__file__).resolve().parent.parent
SIDECAR_DIR = WORKSPACE_DIR / "docx_preview_sidecar"
SERVER_MJS = SIDECAR_DIR / "server.mjs"
HOOK_SCRIPT = WORKSPACE_DIR / ".agents" / "hooks" / "sidecar_context_hook.py"

if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))

from tools import active_context as active_context_mod


def find_free_port(start_port=3031, max_attempts=30):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 3031


def http_get_text(url, timeout=5.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def http_json(url, method="GET", body=None, timeout=5.0):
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
        raise AssertionError(f"Hook exited {proc.returncode}: stderr={proc.stderr}")
    raw = proc.stdout.strip()
    return json.loads(raw) if raw else {}


class TestSidecarRemountAndContextHook(unittest.TestCase):
    server_process = None
    server_port = None
    base_url = None
    temp_dir = None
    sample_docx = None
    second_docx = None
    _log_file = None

    @classmethod
    def setUpClass(cls):
        cls.server_port = find_free_port(3031)
        cls.base_url = f"http://127.0.0.1:{cls.server_port}"
        cls.temp_dir = tempfile.mkdtemp(prefix="test_remount_handoff_")
        cls.sample_docx = Path(cls.temp_dir) / "Relazione_Alfa.docx"
        cls.second_docx = Path(cls.temp_dir) / "Contratto_Beta.docx"

        for p, title, body in (
            (cls.sample_docx, "ALFA IMPIANTI", "Testo iniziale Alfa Impianti S.r.l."),
            (cls.second_docx, "BETA SERVIZI", "Testo iniziale Beta Servizi S.r.l."),
        ):
            doc = Document()
            doc.add_heading(title, level=1)
            doc.add_paragraph(body)
            doc.save(str(p))

        env = os.environ.copy()
        env["ANTIGRAVITY_SIDECAR_WEB_PORT"] = str(cls.server_port)
        env["BACKOFFICE_DOCS_DIR"] = str(cls.temp_dir)
        env["BACKOFFICE_HANDOFF_WINDOW_MS"] = "1800"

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
                time.sleep(0.2)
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

    def _clear_session(self):
        http_get_text(f"{self.base_url}/?view=launcher")

    def test_01_remount_restores_docx_viewer_and_preserves_draft(self):
        self._clear_session()
        file_str = str(self.sample_docx)

        # 1. Context menu flow: POST /api/navigate with persistPending=true
        st, nav_resp = http_json(
            f"{self.base_url}/api/navigate",
            method="POST",
            body={"path": file_str, "persistPending": True},
        )
        self.assertEqual(st, 200)
        self.assertTrue(nav_resp.get("ok"))

        # 2. First GET / (New Chat opens Aux Pane) consumes pendingNavigate and serves Word viewer
        st1, html1 = http_get_text(f"{self.base_url}/")
        self.assertEqual(st1, 200)
        self.assertIn("INITIAL_DOCX_FILENAME", html1)
        self.assertIn("Relazione_Alfa.docx", html1)

        # 3. Client connects & registers presence + creates working draft
        client_id = "remount_client_1"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "update",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
                "editorState": {
                    "selection": {
                        "hasSelection": True,
                        "text": "Alfa Impianti",
                        "heading": "ALFA IMPIANTI",
                        "page": 1,
                    }
                },
            },
        )
        st_dr, draft_resp = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": file_str, "flush": False, "createIfMissing": True},
        )
        self.assertEqual(st_dr, 200)
        self.assertTrue(draft_resp.get("ok"))
        self.assertTrue(draft_resp.get("workingPath", "").endswith(".draft.docx"))

        # 4. User submits first message in New Chat -> Antigravity unmounts old iframe (leave)
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={"clientId": client_id, "action": "leave"},
        )

        # 5. Antigravity remounts fresh Aux Pane iframe at bare GET / (no query params)
        st2, html2 = http_get_text(f"{self.base_url}/")
        self.assertEqual(st2, 200)
        self.assertIn("INITIAL_DOCX_FILENAME", html2)
        self.assertIn("Relazione_Alfa.docx", html2)
        self.assertIn("window.INITIAL_DOCX_FROM_DRAFT = true;", html2)

        # Clean up draft
        http_json(
            f"{self.base_url}/api/draft/discard",
            method="POST",
            body={"file": file_str},
        )

    def test_02_explicit_view_launcher_clears_session(self):
        file_str = str(self.sample_docx)
        http_json(
            f"{self.base_url}/api/navigate",
            method="POST",
            body={"path": file_str, "persistPending": True},
        )
        _, html_doc = http_get_text(f"{self.base_url}/")
        self.assertIn("INITIAL_DOCX_FILENAME", html_doc)

        # Explicit launcher request must clear handoff session
        _, html_launch = http_get_text(f"{self.base_url}/?view=launcher")
        self.assertNotIn("INITIAL_DOCX_FILENAME", html_launch)
        self.assertIn('"view":"launcher"', html_launch)

        # Subsequent bare GET / must stay on launcher
        _, html_after = http_get_text(f"{self.base_url}/")
        self.assertNotIn("INITIAL_DOCX_FILENAME", html_after)
        self.assertIn('"view":"launcher"', html_after)

    def test_03_navigate_launcher_clears_session(self):
        file_str = str(self.sample_docx)
        http_json(
            f"{self.base_url}/api/navigate",
            method="POST",
            body={"path": file_str, "persistPending": True},
        )
        _, html_doc = http_get_text(f"{self.base_url}/")
        self.assertIn("INITIAL_DOCX_FILENAME", html_doc)

        http_json(
            f"{self.base_url}/api/navigate",
            method="POST",
            body={"launcher": True},
        )
        _, html_after = http_get_text(f"{self.base_url}/")
        self.assertNotIn("INITIAL_DOCX_FILENAME", html_after)
        self.assertIn('"view":"launcher"', html_after)

    def test_04_handoff_window_expires(self):
        self._clear_session()
        file_str = str(self.sample_docx)
        http_json(
            f"{self.base_url}/api/navigate",
            method="POST",
            body={"path": file_str, "persistPending": True},
        )
        _, html_doc = http_get_text(f"{self.base_url}/")
        self.assertIn("INITIAL_DOCX_FILENAME", html_doc)

        # Wait past BACKOFFICE_HANDOFF_WINDOW_MS (1800ms)
        time.sleep(2.1)

        _, html_expired = http_get_text(f"{self.base_url}/")
        self.assertNotIn("INITIAL_DOCX_FILENAME", html_expired)
        self.assertIn('"view":"launcher"', html_expired)

    def test_05_active_context_exposes_last_active_document_and_python_helper(self):
        self._clear_session()
        file_str = str(self.sample_docx)
        client_id = "remount_ctx_client"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "update",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
            },
        )
        # Simulate unmount gap
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={"clientId": client_id, "action": "leave"},
        )

        _, ctx = http_json(f"{self.base_url}/api/active-context")
        self.assertIsNone(ctx.get("activeClient"))
        lad = ctx.get("lastActiveDocument")
        self.assertIsNotNone(lad)
        self.assertEqual(lad.get("view"), "docx")
        self.assertTrue(lad.get("fullPath", "").endswith("Relazione_Alfa.docx"))

        # Test tools/active_context.py fallback resolution
        sidecar_dict = {
            "online": True,
            "is_open": False,
            "active_client": None,
            "last_active_document": {
                "view": "docx",
                "full_path": lad.get("fullPath"),
                "resolved_path": lad.get("resolvedPath"),
                "working_path": lad.get("workingPath"),
                "has_draft": False,
            },
        }
        suggestions = active_context_mod.build_suggested_active_files({}, sidecar_dict, [], [], [])
        self.assertTrue(suggestions)
        self.assertEqual(suggestions[0]["reason"], "sidecar_3016_recent:docx")
        self.assertEqual(suggestions[0]["path"], lad.get("fullPath"))

    def test_06_draft_ensure_falls_back_to_last_active_document(self):
        self._clear_session()
        file_str = str(self.sample_docx)
        client_id = "remount_draft_fallback"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": client_id,
                "action": "update",
                "view": "docx",
                "file": file_str,
                "visible": True,
                "focused": True,
            },
        )
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={"clientId": client_id, "action": "leave"},
        )

        st, res = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"flush": False, "createIfMissing": True},
        )
        self.assertEqual(st, 200)
        self.assertTrue(res.get("ok"))
        self.assertTrue(res.get("workingPath", "").endswith(".draft.docx"))

        http_json(
            f"{self.base_url}/api/draft/discard",
            method="POST",
            body={"file": file_str},
        )

    def test_07_sidecar_context_hook_lifecycle(self):
        self._clear_session()
        art_dir = Path(self.temp_dir) / "hook_artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        # Pre-seed skip_service_chat=False so unit test never probes local LS
        state_file = art_dir / "scratch" / ".sidecar_context_hook_state.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(
            json.dumps(
                {
                    "last_doc_key": None,
                    "last_user_dirty": False,
                    "last_sel_text": "",
                    "skip_service_chat": False,
                }
            ),
            encoding="utf-8",
        )

        base_payload = {
            "conversationId": "conv-hook-test",
            "artifactDirectoryPath": str(art_dir),
            "transcriptPath": "",
            "invocationNum": 0,
        }

        # A) No active document (launcher) -> {}
        self.assertEqual(run_hook(base_payload, self.base_url), {})

        # B) Open document via client-presence, then leave (remount gap -> source=recent)
        file1 = str(self.sample_docx)
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "hook_c1",
                "action": "update",
                "view": "docx",
                "file": file1,
                "visible": True,
                "focused": True,
                "editorState": {"selection": {"hasSelection": True, "text": "Alfa Impianti", "page": 1}},
            },
        )
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={"clientId": "hook_c1", "action": "leave"},
        )

        res1 = run_hook(base_payload, self.base_url)
        self.assertIn("injectSteps", res1)
        self.assertEqual(list(res1.keys()), ["injectSteps"])
        msg1 = res1["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW | source=recent | view=docx]", msg1)
        self.assertIn("Relazione_Alfa.docx", msg1)
        self.assertIn("Alfa Impianti", msg1)
        self.assertIn("NON eseguire `--flush-draft`", msg1)
        self.assertIn("read_file", msg1)

        # C) Identical second call -> deduplicated {}
        self.assertEqual(run_hook(base_payload, self.base_url), {})

        # D) invocationNum == 1 -> {}
        p_inv1 = dict(base_payload, invocationNum=1)
        self.assertEqual(run_hook(p_inv1, self.base_url), {})

        # E) Switch to second document -> re-injects (clean doc guidance)
        file2 = str(self.second_docx)
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "hook_c2",
                "action": "update",
                "view": "docx",
                "file": file2,
                "visible": True,
                "focused": True,
            },
        )
        res2 = run_hook(base_payload, self.base_url)
        self.assertIn("injectSteps", res2)
        msg2 = res2["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW | source=live | view=docx]", msg2)
        self.assertIn("Contratto_Beta.docx", msg2)
        self.assertIn("NON eseguire `--flush-draft`", msg2)

        # E2) Untouched init draft with clientDirty=False on same doc -> no noisy re-injection
        http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": file2, "flush": False, "createIfMissing": True},
        )
        self.assertEqual(run_hook(base_payload, self.base_url), {})

        # E3) Client reports real unsaved edits (clientDirty=True) -> compact delta message with --flush-draft
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "hook_c2",
                "action": "update",
                "view": "docx",
                "file": file2,
                "visible": True,
                "focused": True,
                "isDirty": True,
            },
        )
        res2d = run_hook(base_payload, self.base_url)
        self.assertIn("injectSteps", res2d)
        msg2d = res2d["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_PREVIEW_UPDATE | view=docx]", msg2d)
        self.assertIn("python tools/active_context.py --json --flush-draft", msg2d)
        self.assertIn("draft_ensure.workingPath", msg2d)
        self.assertNotIn("[BACKOFFICE_ACTIVE_PREVIEW", msg2d)

        # Clean up clientDirty and discard draft -> no noise on save/clean transition
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "hook_c2",
                "action": "update",
                "view": "docx",
                "file": file2,
                "visible": True,
                "focused": True,
                "isDirty": False,
            },
        )
        http_json(
            f"{self.base_url}/api/draft/discard",
            method="POST",
            body={"file": file2},
        )
        self.assertEqual(run_hook(base_payload, self.base_url), {})

        # F) Clean up to launcher -> returns {}
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={"clientId": "hook_c2", "action": "leave"},
        )
        self._clear_session()
        self.assertEqual(run_hook(base_payload, self.base_url), {})

        # G) Offline sidecar -> fails open returning {}
        self.assertEqual(run_hook(base_payload, "http://127.0.0.1:39999"), {})

    def test_07b_active_context_top_level_paths(self):
        fake_ctx = {
            "ok": True,
            "sidecar_3016": {
                "online": True,
                "is_open": True,
                "active_client": {
                    "view": "docx",
                    "visible": True,
                    "full_path": "C:/tmp/doc.docx",
                    "resolved_path": "doc.docx",
                    "working_path": "C:/tmp/doc.draft.docx",
                },
                "last_active_document": None,
            },
        }
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        fake_ctx["sidecar_3016"]["active_client"]["mirror_path"] = "C:/tmp/doc.mirror.html"
        with mock.patch.object(active_context_mod, "collect_active_context", return_value=dict(fake_ctx)):
            with redirect_stdout(buf):
                rc = active_context_mod.main(["--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed.get("file_path"), "C:/tmp/doc.docx")
        self.assertEqual(parsed.get("working_path"), "C:/tmp/doc.draft.docx")
        self.assertEqual(parsed.get("mirror_path"), "C:/tmp/doc.mirror.html")

        buf2 = io.StringIO()
        fake_draft = {
            "ok": True,
            "targetPath": "C:/tmp/doc2.docx",
            "workingPath": "C:/tmp/doc2.draft.docx",
            "mirrorPath": "C:/tmp/doc2.mirror.html",
        }
        with mock.patch.object(active_context_mod, "collect_active_context", return_value=dict(fake_ctx)):
            with mock.patch.object(active_context_mod, "ensure_sidecar_draft", return_value=fake_draft):
                with redirect_stdout(buf2):
                    rc2 = active_context_mod.main(["--json", "--flush-draft"])
        self.assertEqual(rc2, 0)
        parsed2 = json.loads(buf2.getvalue())
        self.assertEqual(parsed2.get("file_path"), "C:/tmp/doc2.docx")
        self.assertEqual(parsed2.get("working_path"), "C:/tmp/doc2.draft.docx")
        self.assertEqual(parsed2.get("mirror_path"), "C:/tmp/doc2.mirror.html")

    def test_07c_sidecar_context_hook_delta_and_noise_suppression(self):
        import importlib.util
        import io

        spec = importlib.util.spec_from_file_location("sidecar_context_hook_mod", str(HOOK_SCRIPT))
        hook_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook_mod)

        def invoke(ctx_data, art_dir, last_user_input=""):
            payload = {
                "conversationId": "conv-delta-test",
                "artifactDirectoryPath": str(art_dir),
                "transcriptPath": "",
                "invocationNum": 0,
                "lastUserInput": last_user_input,
            }
            out_buf = io.StringIO()
            with mock.patch.object(hook_mod, "_fetch_active_context", return_value=ctx_data), \
                 mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                 mock.patch.object(sys, "stdout", out_buf):
                hook_mod.main()
            raw = out_buf.getvalue().strip()
            return json.loads(raw) if raw else {}

        def make_ctx(path, *, client_dirty=False, has_draft=False, draft_updated_by=None, sel_text=""):
            ac = {
                "view": "docx",
                "visible": True,
                "fullPath": path,
                "resolvedPath": Path(path).name,
                "file": Path(path).name,
                "clientDirty": client_dirty,
                "isDirty": client_dirty or has_draft,
                "hasDraft": has_draft,
                "draftUpdatedBy": draft_updated_by,
                "workingPath": f"C:/tmp/{Path(path).stem}.draft.docx" if has_draft else path,
                "editorState": {
                    "selection": {"hasSelection": bool(sel_text), "text": sel_text, "page": 2}
                },
            }
            return {"activeClient": ac, "lastActiveDocument": None, "pendingNavigate": None}

        with tempfile.TemporaryDirectory(prefix="test_hook_delta_") as td:
            art_dir = Path(td)
            state_file = art_dir / "scratch" / ".sidecar_context_hook_state.json"
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(
                json.dumps(
                    {
                        "last_doc_key": None,
                        "last_user_dirty": False,
                        "last_sel_text": "",
                        "skip_service_chat": False,
                    }
                ),
                encoding="utf-8",
            )

            doc_a = "D:/docs/Relazione_Alfa.docx"
            doc_b = "D:/docs/Contratto_Beta.docx"

            # 1. First turn (clean) -> full [BACKOFFICE_ACTIVE_PREVIEW]
            r1 = invoke(make_ctx(doc_a), art_dir)
            self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW", r1["injectSteps"][0]["systemMessage"]["systemMessage"])

            # 2. Same doc unchanged -> {}
            self.assertEqual(invoke(make_ctx(doc_a), art_dir), {})

            # 3. Agent edits draft (clientDirty=True, draftUpdatedBy='agent') -> {} (no noise)
            self.assertEqual(
                invoke(make_ctx(doc_a, client_dirty=True, has_draft=True, draft_updated_by="agent"), art_dir),
                {},
            )

            # 4. User manual edits (clientDirty=True, draftUpdatedBy='user') -> compact delta
            r4 = invoke(make_ctx(doc_a, client_dirty=True, has_draft=True, draft_updated_by="user"), art_dir)
            msg4 = r4["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[BACKOFFICE_PREVIEW_UPDATE | view=docx]", msg4)
            self.assertIn("--flush-draft", msg4)
            self.assertNotIn("[BACKOFFICE_ACTIVE_PREVIEW", msg4)

            # 5. Back to clean (saved) -> {}
            self.assertEqual(invoke(make_ctx(doc_a, client_dirty=False, has_draft=False), art_dir), {})

            # 6. Selection already quoted in lastUserInput -> {}
            self.assertEqual(
                invoke(
                    make_ctx(doc_a, sel_text="Direttore Lavori"),
                    art_dir,
                    last_user_input="Metti acronimo per 'Direttore Lavori'",
                ),
                {},
            )

            # 7. New selection NOT in lastUserInput -> compact delta
            r7 = invoke(make_ctx(doc_a, sel_text="Articolo 4"), art_dir, last_user_input="Riscrivi questo punto")
            msg7 = r7["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[BACKOFFICE_PREVIEW_UPDATE | view=docx]", msg7)
            self.assertIn("'Articolo 4'", msg7)
            self.assertNotIn("[BACKOFFICE_ACTIVE_PREVIEW", msg7)

            # 8. Selection cleared -> {}
            self.assertEqual(invoke(make_ctx(doc_a, sel_text=""), art_dir), {})

            # 9. Switch to another document -> full [BACKOFFICE_ACTIVE_PREVIEW]
            r9 = invoke(make_ctx(doc_b), art_dir)
            msg9 = r9["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW", msg9)
            self.assertIn("Contratto_Beta.docx", msg9)

    def test_07d_cursor_context_mirror_and_hook_delta(self):
        # 1. End-to-end server.mjs: POST editorState.cursor -> GET /api/active-context returns format & mirror.cursorRange
        file1 = str(self.sample_docx)
        http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": file1, "flush": False, "createIfMissing": True},
        )
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "hook_cursor_c1",
                "action": "update",
                "view": "docx",
                "file": file1,
                "visible": True,
                "focused": False,
                "editorState": {
                    "selection": {"hasSelection": False, "text": "", "length": 0},
                    "cursor": {
                        "hasCursor": True,
                        "blockIndex": 1,
                        "blockTag": "p",
                        "blockText": "Alfa Impianti",
                        "offsetInBlock": 4,
                        "beforeCaret": "Alfa",
                        "afterCaret": " Impianti",
                        "wordAtCaret": "Alfa",
                        "format": {"bold": True, "italic": True, "underline": False, "strike": False, "inLink": False},
                        "heading": "",
                        "page": 1,
                        "inTable": False,
                        "tableCell": None,
                    },
                },
            },
        )
        try:
            _, ctx = http_json(f"{self.base_url}/api/active-context")
            ac = ctx.get("activeClient") or {}
            cur = ((ac.get("editorState") or {}).get("cursor") or {})
            self.assertTrue(cur.get("hasCursor"))
            self.assertTrue((cur.get("format") or {}).get("bold"))
            self.assertTrue((cur.get("format") or {}).get("italic"))
            self.assertEqual(cur.get("wordAtCaret"), "Alfa")
            mirror = ac.get("mirror") or {}
            if mirror.get("mirrorPath"):
                cr = mirror.get("cursorRange") or {}
                self.assertIsInstance(cr.get("line"), int)
                self.assertGreaterEqual(cr.get("line"), 1)
                self.assertIn("alfa", cr.get("snippet", "").lower())

            # 2. Hook: initial injection, dedup, cursor move delta, selection priority
            with tempfile.TemporaryDirectory(prefix="test_hook_cursor_") as td:
                art_dir = Path(td)
                payload = {
                    "conversationId": "conv-cursor-test",
                    "artifactDirectoryPath": str(art_dir),
                    "transcriptPath": "",
                    "invocationNum": 0,
                }
                r1 = run_hook(payload, self.base_url)
                self.assertIn("injectSteps", r1)
                msg1 = r1["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW", msg1)
                self.assertIn("Cursore utente posizionato", msg1)
                self.assertIn("|", msg1)
                self.assertIn("stile=[grassetto, corsivo]", msg1)
                if mirror.get("mirrorPath"):
                    self.assertIn("Riga del cursore nel mirror: L", msg1)

                # Same cursor -> {}
                self.assertEqual(run_hook(payload, self.base_url), {})

                # Move cursor -> [BACKOFFICE_PREVIEW_UPDATE]
                http_json(
                    f"{self.base_url}/api/client-presence",
                    method="POST",
                    body={
                        "clientId": "hook_cursor_c1",
                        "action": "update",
                        "view": "docx",
                        "file": file1,
                        "visible": True,
                        "focused": False,
                        "editorState": {
                            "selection": {"hasSelection": False, "text": "", "length": 0},
                            "cursor": {
                                "hasCursor": True,
                                "blockIndex": 2,
                                "blockTag": "p",
                                "blockText": "Contratto manutenzione",
                                "offsetInBlock": 9,
                                "beforeCaret": "Contratto",
                                "afterCaret": " manutenzione",
                                "wordAtCaret": "Contratto",
                                "format": {"bold": False, "italic": False, "underline": False, "strike": False, "inLink": False},
                                "heading": "",
                                "page": 1,
                                "inTable": False,
                                "tableCell": None,
                            },
                        },
                    },
                )
                r2 = run_hook(payload, self.base_url)
                self.assertIn("injectSteps", r2)
                msg2 = r2["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[BACKOFFICE_PREVIEW_UPDATE | view=docx]", msg2)
                self.assertIn("Cursore utente posizionato", msg2)
                self.assertIn("stile=[normale]", msg2)

                # Active text selection takes priority (no cursor noise)
                http_json(
                    f"{self.base_url}/api/client-presence",
                    method="POST",
                    body={
                        "clientId": "hook_cursor_c1",
                        "action": "update",
                        "view": "docx",
                        "file": file1,
                        "visible": True,
                        "focused": False,
                        "editorState": {
                            "selection": {"hasSelection": True, "text": "Alfa Impianti", "length": 13, "page": 1},
                            "cursor": {
                                "hasCursor": True,
                                "blockIndex": 1,
                                "blockTag": "p",
                                "blockText": "Alfa Impianti",
                                "offsetInBlock": 13,
                                "beforeCaret": "Alfa Impianti",
                                "afterCaret": "",
                                "wordAtCaret": "Impianti",
                                "format": {"bold": False, "italic": False},
                                "heading": "",
                                "page": 1,
                                "inTable": False,
                                "tableCell": None,
                            },
                        },
                    },
                )
                r3 = run_hook(payload, self.base_url)
                self.assertIn("injectSteps", r3)
                msg3 = r3["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Selezione utente attiva", msg3)
                self.assertNotIn("Cursore utente posizionato", msg3)
        finally:
            http_json(
                f"{self.base_url}/api/client-presence",
                method="POST",
                body={"clientId": "hook_cursor_c1", "action": "leave"},
            )
            self._clear_session()

    def test_07e_excel_spreadsheet_cursor_and_hook_delta(self):
        file_xlsx = "D:/docs/budget_test.xlsx"
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "hook_excel_c1",
                "action": "update",
                "view": "excel",
                "file": file_xlsx,
                "visible": True,
                "focused": False,
                "editorState": {
                    "spreadsheet": {
                        "sheetName": "Riepilogo",
                        "sheetIndex": 0,
                        "sheetCount": 2,
                        "sheetNames": ["Riepilogo", "Dettaglio"],
                        "activeCoord": "D4",
                        "activeCol": 4,
                        "activeRow": 4,
                        "value": "€ 550,00",
                        "formula": "=B4-C4",
                        "numFormat": "€ #,##0.00",
                        "format": {"bold": True, "italic": False, "underline": False, "align": "right", "color": "107C41", "bg": ""},
                        "rowHeader": "Infrastruttura",
                        "colHeader": "Scostamento",
                        "rangeRef": "D4",
                        "isMultiCell": False,
                        "rangeRows": 1,
                        "rangeCols": 1,
                        "selectedPreview": [],
                    }
                },
            },
        )
        try:
            _, ctx = http_json(f"{self.base_url}/api/active-context")
            ac = ctx.get("activeClient") or {}
            sp = ((ac.get("editorState") or {}).get("spreadsheet") or {})
            self.assertEqual(sp.get("sheetName"), "Riepilogo")
            self.assertEqual(sp.get("activeCoord"), "D4")
            self.assertEqual(sp.get("formula"), "=B4-C4")
            self.assertTrue((sp.get("format") or {}).get("bold"))

            with tempfile.TemporaryDirectory(prefix="test_hook_excel_") as td:
                art_dir = Path(td)
                payload = {
                    "conversationId": "conv-excel-test",
                    "artifactDirectoryPath": str(art_dir),
                    "transcriptPath": "",
                    "invocationNum": 0,
                }
                r1 = run_hook(payload, self.base_url)
                self.assertIn("injectSteps", r1)
                msg1 = r1["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW | source=live | view=excel]", msg1)
                self.assertIn("Foglio attivo: 'Riepilogo'", msg1)
                self.assertIn("Cella attiva D4", msg1)
                self.assertIn("formula='=B4-C4'", msg1)
                self.assertIn("stile=[grassetto]", msg1)

                # Dedup
                self.assertEqual(run_hook(payload, self.base_url), {})

                # Multi-cell selection delta
                http_json(
                    f"{self.base_url}/api/client-presence",
                    method="POST",
                    body={
                        "clientId": "hook_excel_c1",
                        "action": "update",
                        "view": "excel",
                        "file": file_xlsx,
                        "visible": True,
                        "focused": False,
                        "editorState": {
                            "spreadsheet": {
                                "sheetName": "Riepilogo",
                                "sheetIndex": 0,
                                "sheetCount": 2,
                                "sheetNames": ["Riepilogo", "Dettaglio"],
                                "activeCoord": "B4",
                                "activeCol": 2,
                                "activeRow": 4,
                                "value": "4500",
                                "formula": "",
                                "numFormat": "€ #,##0.00",
                                "format": {"bold": False, "italic": False, "underline": False, "align": "right", "color": "", "bg": ""},
                                "rowHeader": "Infrastruttura",
                                "colHeader": "Budget",
                                "rangeRef": "B4:C5",
                                "isMultiCell": True,
                                "rangeRows": 2,
                                "rangeCols": 2,
                                "selectedPreview": [["4500", "3950"], ["2200", "2150"]],
                            }
                        },
                    },
                )
                r2 = run_hook(payload, self.base_url)
                self.assertIn("injectSteps", r2)
                msg2 = r2["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("[BACKOFFICE_PREVIEW_UPDATE | view=excel]", msg2)
                self.assertIn("Intervallo selezionato: B4:C5 (2x2, cella attiva=B4)", msg2)
                self.assertIn("Anteprima intervallo:", msg2)
                self.assertIn("4500 | 3950", msg2)
        finally:
            http_json(
                f"{self.base_url}/api/client-presence",
                method="POST",
                body={"clientId": "hook_excel_c1", "action": "leave"},
            )
            self._clear_session()

    def test_07f_multi_client_heartbeat_does_not_steal_active_client(self):
        file_xlsx = "D:/docs/multi_tab_test.xlsx"
        try:
            # 1. User interacts on c_real (cell B6)
            http_json(
                f"{self.base_url}/api/client-presence",
                method="POST",
                body={
                    "clientId": "c_real",
                    "action": "editor_state",
                    "view": "excel",
                    "file": file_xlsx,
                    "visible": True,
                    "focused": False,
                    "userAction": True,
                    "editorState": {
                        "spreadsheet": {
                            "sheetName": "Riepilogo",
                            "activeCoord": "B6",
                            "rangeRef": "B6",
                            "value": "Manodopera",
                        }
                    },
                },
            )
            time.sleep(0.05)

            # 2. Secondary/background tab mounts later at A1 (no userAction)
            http_json(
                f"{self.base_url}/api/client-presence",
                method="POST",
                body={
                    "clientId": "c_bg",
                    "action": "update",
                    "view": "excel",
                    "file": file_xlsx,
                    "visible": True,
                    "focused": False,
                    "editorState": {
                        "spreadsheet": {
                            "sheetName": "Riepilogo",
                            "activeCoord": "A1",
                            "rangeRef": "A1",
                            "value": "Titolo",
                        }
                    },
                },
            )
            time.sleep(0.05)

            # 3. Multiple passive heartbeats from c_bg must NOT steal activeClient
            for _ in range(3):
                http_json(
                    f"{self.base_url}/api/client-presence",
                    method="POST",
                    body={
                        "clientId": "c_bg",
                        "action": "heartbeat",
                        "view": "excel",
                        "file": file_xlsx,
                        "visible": True,
                        "focused": False,
                        "editorState": {
                            "spreadsheet": {
                                "sheetName": "Riepilogo",
                                "activeCoord": "A1",
                                "rangeRef": "A1",
                                "value": "Titolo",
                            }
                        },
                    },
                )
            _, ctx1 = http_json(f"{self.base_url}/api/active-context")
            ac1 = ctx1.get("activeClient") or {}
            self.assertEqual(ac1.get("clientId"), "c_real")
            self.assertEqual(((ac1.get("editorState") or {}).get("spreadsheet") or {}).get("activeCoord"), "B6")

            # 4. Real user interaction on c_bg switches activeClient immediately to c_bg (C9)
            time.sleep(0.05)
            http_json(
                f"{self.base_url}/api/client-presence",
                method="POST",
                body={
                    "clientId": "c_bg",
                    "action": "editor_state",
                    "view": "excel",
                    "file": file_xlsx,
                    "visible": True,
                    "focused": False,
                    "userAction": True,
                    "editorState": {
                        "spreadsheet": {
                            "sheetName": "Riepilogo",
                            "activeCoord": "C9",
                            "rangeRef": "C9",
                            "value": "Totale",
                        }
                    },
                },
            )
            _, ctx2 = http_json(f"{self.base_url}/api/active-context")
            ac2 = ctx2.get("activeClient") or {}
            self.assertEqual(ac2.get("clientId"), "c_bg")
            self.assertEqual(((ac2.get("editorState") or {}).get("spreadsheet") or {}).get("activeCoord"), "C9")
        finally:
            http_json(f"{self.base_url}/api/client-presence", method="POST", body={"clientId": "c_real", "action": "leave"})
            http_json(f"{self.base_url}/api/client-presence", method="POST", body={"clientId": "c_bg", "action": "leave"})
            self._clear_session()

    def test_08_sidecar_opener_launch_or_wake_support(self):
        opener_ahk = WORKSPACE_DIR / "ahk_suite" / "modules" / "sidecar_opener.ahk"
        content = opener_ahk.read_text(encoding="utf-8")
        self.assertIn("ResolveAntigravityExePath()", content)
        self.assertIn("LaunchOrWakeAntigravityAndWait(", content)
        self.assertIn("alwaysKeepPendingMs", content)
        self.assertIn("wake_background", content)
        self.assertIn("cold_start", content)
        self.assertIn("FindAuxExtButton(", content)
        self.assertIn("IsRightSideAuxRect(", content)
        self.assertIn("WaitForStableAuxExtBtn(", content)
        self.assertIn("Aux Pane closed during MenuItem wait", content)

    def test_09_docx_edit_powershell_quoting_hint_and_no_active_doc_hint(self):
        self._clear_session()
        docx_edit_script = WORKSPACE_DIR / "tools" / "docx_edit.py"

        # 1. PowerShell-stripped --ops-json -> exit 2 + actionable hint (--ops-stdin / --ops-file)
        proc_bad = subprocess.run(
            [sys.executable, str(docx_edit_script), "--ops-json", "[{op:format_text,italic:true}]"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc_bad.returncode, 2)
        err_bad = json.loads(proc_bad.stdout)
        self.assertFalse(err_bad.get("ok"))
        self.assertIn("--ops-stdin", err_bad.get("hint", ""))
        self.assertIn("--ops-file", err_bad.get("hint", ""))

        # 2. Python single-quoted literal fallback + @file support on local copy
        tmp_copy = Path(self.temp_dir) / "quote_test.docx"
        shutil.copy2(self.sample_docx, tmp_copy)
        proc_lit = subprocess.run(
            [
                sys.executable,
                str(docx_edit_script),
                "--file",
                str(tmp_copy),
                "--ops-json",
                "[{'op': 'replace_text', 'find': 'Alfa Impianti', 'replace': 'Alfa Test'}]",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc_lit.returncode, 0, proc_lit.stdout + proc_lit.stderr)
        res_lit = json.loads(proc_lit.stdout)
        self.assertTrue(res_lit.get("ok"))
        self.assertEqual(res_lit.get("applied_count"), 1)

        # 3. Live /api/docx/ops without active docx -> 404 with explicit --file hint
        proc_no_doc = subprocess.run(
            [
                sys.executable,
                str(docx_edit_script),
                "--live",
                "--sidecar-url",
                self.base_url,
                "--op",
                "replace_text",
                "--find",
                "Alfa",
                "--replace",
                "Beta",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        self.assertEqual(proc_no_doc.returncode, 1)
        res_no_doc = json.loads(proc_no_doc.stdout)
        self.assertFalse(res_no_doc.get("ok"))
        self.assertIn("Nessun documento Word attivo", res_no_doc.get("error", ""))
        self.assertIn("--file", res_no_doc.get("hint", ""))


if __name__ == "__main__":
    unittest.main()
