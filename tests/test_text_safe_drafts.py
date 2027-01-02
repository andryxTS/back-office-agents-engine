#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_text_safe_drafts.py
Verifiche end-to-end per il Working Draft live dei file Testo & Markdown (.md, .markdown, .txt):
1. Apertura pagina /?file=... crea la bozza in %TEMP%/backoffice_text_drafts e inietta hasDraft=true.
2. Autosave utente (/api/text-draft/save) aggiorna .draft.md senza toccare il file su disco.
3. /api/active-context e sidecar_context_hook.py espongono workingPath, isDirty e il delta su nuove revisioni utente.
4. Scrittura diretta agente su workingPath viene rilevata (updatedBy='agent', revision incrementata, disco intatto).
5. Merge 3-vie automatico su modifiche concorrenti (/api/text-draft/merge-client e /api/text-draft/save con baseRevision stantio).
6. Undo/Redo (/api/text-draft/undo, /redo), Discard (/api/text-draft/discard) e Save atomico (/api/save-text).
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

WORKSPACE_DIR = Path(__file__).resolve().parent.parent
SIDECAR_DIR = WORKSPACE_DIR / "docx_preview_sidecar"
SERVER_MJS = SIDECAR_DIR / "server.mjs"
HOOK_SCRIPT = WORKSPACE_DIR / ".agents" / "hooks" / "sidecar_context_hook.py"


def find_free_port(start_port=3081, max_attempts=30):
    for p in range(start_port, start_port + max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 3081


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


class TestTextSafeDraftsE2E(unittest.TestCase):
    server_process = None
    server_port = None
    base_url = None
    temp_dir = None
    sample_md = None
    hook_dir = None
    _log_file = None

    INITIAL_TEXT = (
        "# Appunti Riunione\n"
        "\n"
        "1. Punto uno originale\n"
        "2. Punto due originale\n"
        "3. Punto tre originale\n"
    )

    @classmethod
    def setUpClass(cls):
        cls.server_port = find_free_port(3081)
        cls.base_url = f"http://127.0.0.1:{cls.server_port}"
        cls.temp_dir = tempfile.mkdtemp(prefix="test_text_drafts_e2e_")
        cls.hook_dir = tempfile.mkdtemp(prefix="test_text_drafts_hook_")
        cls.sample_md = Path(cls.temp_dir) / "Demo_Test_Live.md"
        cls.sample_md.write_text(cls.INITIAL_TEXT, encoding="utf-8", newline="\n")

        env = os.environ.copy()
        env["ANTIGRAVITY_SIDECAR_WEB_PORT"] = str(cls.server_port)
        env["BACKOFFICE_DOCS_DIR"] = str(cls.temp_dir)
        env["TEMP"] = str(cls.temp_dir)
        env["TMP"] = str(cls.temp_dir)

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
        if cls.sample_md and cls.sample_md.exists():
            try:
                http_json(
                    f"{cls.base_url}/api/text-draft/discard",
                    method="POST",
                    body={"file": str(cls.sample_md)},
                    timeout=3.0,
                )
            except Exception:
                pass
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
        for d in (cls.temp_dir, cls.hook_dir):
            if d and os.path.exists(d):
                shutil.rmtree(d, ignore_errors=True)

    def test_01_full_coworking_lifecycle(self):
        fpath = str(self.sample_md)
        q_file = urllib.parse.quote(fpath, safe="")

        # 1. Opening /?file=... creates shadow draft and injects hasDraft=true
        with urllib.request.urlopen(f"{self.base_url}/?file={q_file}", timeout=5.0) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn('"hasDraft":true', html)
            self.assertIn('id="btnDiscardDraft"', html)
            self.assertIn('id="btnUndo"', html)
            self.assertIn('id="btnRedo"', html)

        # Register live client presence
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "test_md_client_1",
                "action": "update",
                "view": "text",
                "file": fpath,
                "visible": True,
                "focused": True,
                "isDirty": False,
                "hasDraft": True,
                "draftPendingSync": False,
            },
        )

        # 2. User edits line 2 in draft (WITHOUT saving to disk)
        user_edit_1 = self.INITIAL_TEXT.replace("2. Punto due originale", "2. Punto due modificato dall'utente")
        st, save1 = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={
                "file": fpath,
                "content": user_edit_1,
                "baseRevision": 0,
                "clientId": "test_md_client_1",
            },
        )
        self.assertEqual(st, 200)
        self.assertTrue(save1["success"])
        self.assertFalse(save1["noop"])
        self.assertEqual(save1["revision"], 1)
        self.assertFalse(save1["history"]["atDiskState"])
        draft_path = Path(save1["draftPath"])
        self.assertTrue(draft_path.is_file())
        # Disk file MUST remain untouched
        self.assertEqual(self.sample_md.read_text(encoding="utf-8"), self.INITIAL_TEXT)
        # Draft file MUST contain the unsaved user edit
        self.assertEqual(draft_path.read_text(encoding="utf-8"), user_edit_1)

        # 3. /api/active-context reports isDirty=true and workingPath=.draft.md
        _, ctx = http_json(f"{self.base_url}/api/active-context")
        ac = ctx["activeClient"]
        self.assertIsNotNone(ac)
        self.assertEqual(ac["view"], "text")
        self.assertTrue(ac["isDirty"])
        self.assertTrue(ac["hasDraft"])
        self.assertTrue(ac["workingPath"].endswith(".draft.md"))

        # 4. sidecar_context_hook injects workingPath on Turn 1
        hook_payload = {
            "conversationId": "conv_text_test_1",
            "invocationNum": 0,
            "artifactDirectoryPath": self.hook_dir,
            "lastUserInput": "Rileggi il file e aggiungi un punto in fondo",
        }
        hook_out_1 = run_hook(hook_payload, self.base_url)
        msg_1 = hook_out_1["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_ACTIVE_PREVIEW | source=live | view=text]", msg_1)
        self.assertIn(save1["draftPath"], msg_1)
        self.assertIn("rev=1", msg_1)

        # 5. User makes a second unsaved edit (rev 2) -> hook emits delta update
        user_edit_2 = user_edit_1.replace("3. Punto tre originale", "3. Punto tre modificato dall'utente")
        _, save2 = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={
                "file": fpath,
                "content": user_edit_2,
                "baseRevision": 1,
                "clientId": "test_md_client_1",
            },
        )
        self.assertEqual(save2["revision"], 2)
        hook_out_2 = run_hook(hook_payload, self.base_url)
        msg_2 = hook_out_2["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[BACKOFFICE_PREVIEW_UPDATE | view=text]", msg_2)
        self.assertIn("rev=2", msg_2)
        self.assertIn(save2["draftPath"], msg_2)

        # 6. Agent edits workingPath directly -> watcher detects it (updatedBy='agent', rev 3)
        # Ensure agent anchor matches rev 2 first
        _, ensured = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": fpath, "flush": False, "createIfMissing": True},
        )
        self.assertTrue(ensured["ok"])
        agent_text = user_edit_2 + "\n## Domande frequenti\n\n- Domanda 1?\n"
        draft_path.write_text(agent_text, encoding="utf-8", newline="\n")

        deadline = time.time() + 4.5
        agent_detected = False
        while time.time() < deadline:
            _, td = http_json(f"{self.base_url}/api/text-data?file={q_file}&preferDraft=1")
            if td.get("revision", 0) >= 3 and td.get("history", {}).get("activeBy") == "agent":
                self.assertEqual(td["content"], agent_text)
                agent_detected = True
                break
            time.sleep(0.2)
        self.assertTrue(agent_detected, "Watcher/poller did not detect direct agent write to .draft.md")
        # Disk file is STILL untouched!
        self.assertEqual(self.sample_md.read_text(encoding="utf-8"), self.INITIAL_TEXT)

        # 7. Concurrent edit from client with stale baseRevision=2 triggers 3-way merge
        stale_user_edit = user_edit_2.replace("1. Punto uno originale", "1. Punto uno concorrente")
        _, merged_res = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={
                "file": fpath,
                "content": stale_user_edit,
                "baseRevision": 2,
                "clientId": "test_md_client_1",
            },
        )
        self.assertTrue(merged_res["mergedWithAgent"])
        self.assertTrue(merged_res["needsReload"])
        self.assertIn("1. Punto uno concorrente", merged_res["content"])
        self.assertIn("2. Punto due modificato dall'utente", merged_res["content"])
        self.assertIn("3. Punto tre modificato dall'utente", merged_res["content"])
        self.assertIn("## Domande frequenti", merged_res["content"])

        # 8. Merge-client endpoint explicitly
        _, mc_res = http_json(
            f"{self.base_url}/api/text-draft/merge-client",
            method="POST",
            body={
                "file": fpath,
                "content": merged_res["content"] + "- Extra utente\n",
                "baseRevision": merged_res["revision"],
                "clientId": "test_md_client_1",
            },
        )
        self.assertTrue(mc_res["success"])
        self.assertTrue(mc_res["merged"])
        self.assertIn("- Extra utente", mc_res["content"])

        # 9. Undo / Redo
        rev_before_undo = mc_res["revision"]
        _, undo_res = http_json(
            f"{self.base_url}/api/text-draft/undo",
            method="POST",
            body={"file": fpath, "clientId": "test_md_client_1"},
        )
        self.assertTrue(undo_res["success"])
        self.assertFalse(undo_res["noop"])
        self.assertNotIn("- Extra utente", undo_res["content"])
        self.assertTrue(undo_res["history"]["canRedo"])

        _, redo_res = http_json(
            f"{self.base_url}/api/text-draft/redo",
            method="POST",
            body={"file": fpath, "clientId": "test_md_client_1"},
        )
        self.assertTrue(redo_res["success"])
        self.assertEqual(redo_res["revision"], rev_before_undo)
        self.assertIn("- Extra utente", redo_res["content"])

        # 10. Discard restores disk state
        _, disc_res = http_json(
            f"{self.base_url}/api/text-draft/discard",
            method="POST",
            body={"file": fpath, "clientId": "test_md_client_1"},
        )
        self.assertTrue(disc_res["ok"])
        _, after_disc = http_json(f"{self.base_url}/api/text-data?file={q_file}&preferDraft=1")
        self.assertEqual(after_disc["content"], self.INITIAL_TEXT)
        self.assertFalse(after_disc["isDirty"])

        # 11. Final atomic save promotes changes to disk and resets draft history
        final_content = self.INITIAL_TEXT + "\n- Salvato su disco\n"
        _, saved = http_json(
            f"{self.base_url}/api/save-text",
            method="POST",
            body={
                "file": fpath,
                "content": final_content,
                "baseRevision": 0,
                "clientId": "test_md_client_1",
            },
        )
        self.assertTrue(saved["success"])
        self.assertEqual(saved["revision"], 0)
        self.assertTrue(saved["history"]["atDiskState"])
        self.assertEqual(self.sample_md.read_text(encoding="utf-8"), final_content)

    def test_02_agent_edit_after_active_context_preserves_order_and_no_duplicates(self):
        fpath = str(self.sample_md)
        base_doc = (
            "# Scaletta\n"
            "\n"
            "1. **Punto uno**\n"
            "2. **Punto due**\n"
            "\n"
            "## Domande frequenti\n"
            "\n"
            "- **Domanda 1?**\n"
            "  Risposta 1.\n"
            "- **Domanda 2?**\n"
            "  Risposta 2.\n"
        )
        self.sample_md.write_text(base_doc, encoding="utf-8", newline="\n")
        http_json(
            f"{self.base_url}/api/text-draft/discard",
            method="POST",
            body={"file": fpath, "clientId": "test_md_client_2"},
        )
        http_json(
            f"{self.base_url}/api/client-presence",
            method="POST",
            body={
                "clientId": "test_md_client_2",
                "action": "update",
                "view": "text",
                "file": fpath,
                "visible": True,
                "focused": True,
                "isDirty": False,
                "hasDraft": True,
                "draftPendingSync": False,
            },
        )

        # User makes 2 unsaved edits adding point 6 before ## Domande frequenti
        user_v1 = base_doc.replace(
            "## Domande frequenti",
            "6. **Intervista finale**\n\n## Domande frequenti",
        )
        _, s1 = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={"file": fpath, "content": user_v1, "baseRevision": 0, "clientId": "test_md_client_2"},
        )
        user_v2 = user_v1.replace(
            "6. **Intervista finale**",
            "6. **Intervista finale**\nVieni chiesto un feedback finale con un questionario.",
        )
        _, s2 = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={"file": fpath, "content": user_v2, "baseRevision": s1["revision"], "clientId": "test_md_client_2"},
        )
        draft_path = Path(s2["draftPath"])

        # Hook calls /api/active-context?conversationId=... (WITHOUT /api/draft/ensure)
        _, ctx = http_json(f"{self.base_url}/api/active-context?conversationId=conv_anchor_test")
        self.assertEqual(ctx["activeClient"]["draftRevision"], s2["revision"])

        # Agent directly edits draft: inserts point 7 after point 6 AND Q3 at end of ## Domande frequenti
        agent_doc = user_v2.replace(
            "Vieni chiesto un feedback finale con un questionario.",
            "Vieni chiesto un feedback finale con un questionario.\n\n7. **Prossimi passi**\n   Definire data.",
        ) + "- **Domanda 3?**\n  Risposta 3.\n"
        draft_path.write_text(agent_doc, encoding="utf-8", newline="\n")

        q_file = urllib.parse.quote(fpath, safe="")
        deadline = time.time() + 4.5
        detected = None
        while time.time() < deadline:
            _, td = http_json(f"{self.base_url}/api/text-data?file={q_file}&preferDraft=1")
            if td.get("revision", 0) > s2["revision"]:
                detected = td
                break
            time.sleep(0.15)

        self.assertIsNotNone(detected, "Agent edit after active-context was not detected")
        self.assertEqual(detected["history"]["activeBy"], "agent")
        content = detected["content"]
        self.assertEqual(content.count("6. **Intervista finale**"), 1)
        idx_faq = content.index("## Domande frequenti")
        idx_q2 = content.index("- **Domanda 2?**")
        idx_q3 = content.index("- **Domanda 3?**")
        self.assertGreater(idx_q3, idx_faq)
        self.assertGreater(idx_q3, idx_q2)

    def test_03_three_way_merge_multiple_hunks_correct_anchor(self):
        fpath = str(self.sample_md)
        base_doc = (
            "# Scaletta\n"
            "\n"
            "1. **Punto uno**\n"
            "2. **Punto due**\n"
            "3. **Punto tre**\n"
            "\n"
            "## Domande frequenti\n"
            "\n"
            "- **Domanda 1?**\n"
            "  Risposta 1.\n"
            "- **Domanda 2?**\n"
            "  Risposta 2.\n"
        )
        self.sample_md.write_text(base_doc, encoding="utf-8", newline="\n")
        http_json(
            f"{self.base_url}/api/text-draft/discard",
            method="POST",
            body={"file": fpath, "clientId": "test_md_client_3"},
        )
        _, ensured = http_json(
            f"{self.base_url}/api/draft/ensure",
            method="POST",
            body={"file": fpath, "flush": False, "createIfMissing": True},
        )
        draft_path = Path(ensured["draftPath"])
        base_rev = ensured["revision"]

        # Agent adds point 4 in middle AND Q3 at bottom (2 separate hunks around untouched ## Domande frequenti)
        agent_doc = base_doc.replace(
            "3. **Punto tre**",
            "3. **Punto tre**\n4. **Punto quattro agente**",
        ) + "- **Domanda 3 agente?**\n  Risposta 3.\n"
        draft_path.write_text(agent_doc, encoding="utf-8", newline="\n")

        q_file = urllib.parse.quote(fpath, safe="")
        deadline = time.time() + 4.5
        agent_seen = False
        while time.time() < deadline:
            _, td = http_json(f"{self.base_url}/api/text-data?file={q_file}&preferDraft=1")
            if td.get("revision", 0) > base_rev:
                agent_seen = True
                break
            time.sleep(0.15)
        self.assertTrue(agent_seen, "Agent multi-hunk write was not detected")

        # Client saves stale edit modifying line 1 with old baseRevision=base_rev
        stale_client = base_doc.replace("1. **Punto uno**", "1. **Punto uno utente**")
        _, merged_res = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={"file": fpath, "content": stale_client, "baseRevision": base_rev, "clientId": "test_md_client_3"},
        )
        self.assertTrue(merged_res["mergedWithAgent"])
        self.assertEqual(merged_res["conflicts"], 0)
        c = merged_res["content"]
        self.assertIn("1. **Punto uno utente**", c)
        self.assertIn("4. **Punto quattro agente**", c)
        self.assertIn("- **Domanda 3 agente?**", c)
        idx_p4 = c.index("4. **Punto quattro agente**")
        idx_faq = c.index("## Domande frequenti")
        idx_q2 = c.index("- **Domanda 2?**")
        idx_q3 = c.index("- **Domanda 3 agente?**")
        self.assertLess(idx_p4, idx_faq)
        self.assertGreater(idx_q3, idx_faq)
        self.assertGreater(idx_q3, idx_q2)

    def test_04_deleted_and_recreated_file_discards_stale_draft(self):
        # Test both: (a) live deletion+recreation with watcher, and (b) offline replacement with newer mtime
        recreate_md = Path(self.temp_dir) / "Demo_Delete_Recreate.md"
        old_disk = "# Vecchio file\n\nContenuto iniziale v1.\n"
        old_draft_edit = "# Vecchio file\n\nModifica NON salvata v1.\n"
        new_disk = "# Nuovo file\n\nScaletta completamente nuova a 5 punti.\n"
        recreate_md.write_text(old_disk, encoding="utf-8", newline="\n")
        fpath = str(recreate_md)
        q_file = urllib.parse.quote(fpath, safe="")

        # Create unsaved draft (rev 1)
        st, saved = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={"file": fpath, "content": old_draft_edit, "baseRevision": 0, "clientId": "test_md_client_4"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(saved["revision"], 1)
        draft_path = Path(saved["draftPath"])
        meta_path = Path(str(draft_path).replace(".draft.md", ".draft.meta.json"))
        self.assertTrue(draft_path.is_file())
        self.assertTrue(meta_path.is_file())

        # Case (a): Delete and recreate file on disk -> wait briefly for watcher debounce (>350ms)
        recreate_md.unlink()
        time.sleep(0.6)
        recreate_md.write_text(new_disk, encoding="utf-8", newline="\n")
        # Ensure disk mtime is clearly newer in case NTFS tunneling reuses birthtime
        future_ts = time.time() + 5.0
        os.utime(recreate_md, (future_ts, future_ts))

        _, td = http_json(f"{self.base_url}/api/text-data?file={q_file}&preferDraft=1")
        self.assertEqual(td["content"], new_disk)
        self.assertFalse(td["fromDraft"])
        self.assertFalse(td["isDirty"])
        self.assertEqual(td["revision"], 0)

        # Case (b): Offline replacement simulating a stale meta.json without baseBirthtimeMs
        old_draft_edit_2 = "# Vecchio file 2\n\nModifica NON salvata v2.\n"
        _, saved2 = http_json(
            f"{self.base_url}/api/text-draft/save",
            method="POST",
            body={"file": fpath, "content": old_draft_edit_2, "baseRevision": 0, "clientId": "test_md_client_4b"},
        )
        self.assertEqual(saved2["revision"], 1)
        # Re-open HTML page after disk file is newer than draft updatedAt by > 1.5s
        new_disk_2 = "# Nuovo file offline\n\nSostituito mentre il file non era attivo.\n"
        recreate_md.write_text(new_disk_2, encoding="utf-8", newline="\n")
        future_ts_2 = time.time() + 10.0
        os.utime(recreate_md, (future_ts_2, future_ts_2))

        with urllib.request.urlopen(f"{self.base_url}/?file={q_file}", timeout=5.0) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("Nuovo file offline", html)
            self.assertNotIn("Modifica NON salvata v2", html)


if __name__ == "__main__":
    unittest.main()
