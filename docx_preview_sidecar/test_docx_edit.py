#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test suite end-to-end auto-contenuta per tools/docx_edit.py e POST /api/docx/ops
(Optimistic Refresh). Genera una fixture .docx temporanea in %TEMP% senza dipendere
da documenti utente reali.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCX_EDIT = REPO_ROOT / "tools" / "docx_edit.py"
ACTIVE_CTX = REPO_ROOT / "tools" / "active_context.py"
SIDECAR_URL = "http://127.0.0.1:3016"


def _create_fixture_docx(path: Path) -> None:
    """Crea un .docx di test completo con heading, lista, tabella, apostrofi curvi e 2 hyperlink."""
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()

    def _add_hyperlink(paragraph, text: str, url: str) -> None:
        r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
        hl = OxmlElement("w:hyperlink")
        hl.set(qn("r:id"), r_id)
        new_run = OxmlElement("w:r")
        r_pr = OxmlElement("w:rPr")
        color = OxmlElement("w:color")
        color.set(qn("w:val"), "0563C1")
        r_pr.append(color)
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single")
        r_pr.append(u)
        new_run.append(r_pr)
        t = OxmlElement("w:t")
        t.text = text
        new_run.append(t)
        hl.append(new_run)
        paragraph._p.append(hl)

    doc.add_heading("1. Premessa", level=1)
    doc.add_paragraph("Documento di prova per verifiche operative.")

    doc.add_heading("1.2 Attività Principali", level=2)
    for line in (
        "Verificare documentazione tecnica",
        "Controllo conformità impianto",
        "Test finale di collaudo",
    ):
        p = doc.add_paragraph()
        p.add_run(line)

    doc.add_heading("2. Riepilogo", level=1)
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Voce"
    tbl.cell(0, 1).text = "Esito"
    tbl.cell(1, 0).text = "Sicurezza"
    tbl.cell(1, 1).text = "Conforme"

    doc.add_heading("4. Contatti", level=1)
    p_c = doc.add_paragraph()
    p_c.add_run("Referente: Studio Bianchi S.r.l., scrivere all\u2019indirizzo ")
    _add_hyperlink(p_c, "info@studiobianchi.example", "mailto:info@studiobianchi.example")
    p_c.add_run(" oppure visitare ")
    _add_hyperlink(p_c, "studiobianchi.example", "https://studiobianchi.example")
    p_c.add_run(".")

    doc.add_heading("5. Conclusioni", level=1)
    doc.add_paragraph("Tutte le verifiche documentali hanno dato esito positivo.")

    doc.save(str(path))


def run_cli(args):
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        timeout=20,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip(), round(elapsed_ms, 1)


def _listen_sse(events_out: list, stop_event: threading.Event, ready_event: threading.Event):
    url = f"{SIDECAR_URL}/api/events?clientId=test_sse_{int(time.time()*1000)}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            ready_event.set()
            while not stop_event.is_set():
                line = resp.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace").strip()
                if decoded.startswith("data:"):
                    raw_json = decoded[5:].strip()
                    try:
                        evt = json.loads(raw_json)
                        evt["_recv_ts"] = time.perf_counter()
                        events_out.append(evt)
                    except Exception:
                        pass
    except Exception:
        ready_event.set()


def _cleanup_draft_for(target_path: Path):
    try:
        req = urllib.request.Request(
            f"{SIDECAR_URL}/api/draft/discard",
            data=json.dumps({"file": str(target_path)}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as _:
            pass
    except Exception:
        pass


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bo_docx_edit_test_") as tmp_dir:
        fixture_docx = Path(tmp_dir) / "fixture.docx"
        _create_fixture_docx(fixture_docx)

        tmp_docx = Path(tmp_dir) / "test_copy.docx"
        shutil.copy2(fixture_docx, tmp_docx)

        print("=== 1. TEST LOCALE OOXML (tools/docx_edit.py --file) ===")
        ops = [
            {
                "op": "format_text",
                "section": "4. Contatti",
                "find": "Studio Bianchi S.r.l.",
                "italic": True,
                "color": "#1E3A8A",
            },
            # Toggle off & back on (verifica gestione w:val="0")
            {
                "op": "format_text",
                "section": "4. Contatti",
                "find": "Studio Bianchi S.r.l.",
                "italic": False,
            },
            {
                "op": "format_text",
                "section": "4. Contatti",
                "find": "Studio Bianchi S.r.l.",
                "italic": True,
                "bold": True,
                "highlight": "yellow",
            },
            {
                "op": "replace_paragraph",
                "section": "5. Conclusioni",
                "contains": "verifiche",
                "text": "Verifiche completate con esito positivo.",
            },
            {
                "op": "insert_paragraph",
                "section": "5. Conclusioni",
                "contains": "Verifiche completate",
                "text": "Nota aggiuntiva di prova.",
                "position": "after",
            },
            {
                "op": "replace_text",
                "find": "Nota aggiuntiva di prova.",
                "replace": "Nota aggiornata di prova.",
            },
            {
                "op": "delete_paragraph",
                "contains": "Nota aggiornata di prova.",
            },
            {
                "op": "edit_table_cell",
                "table_index": 0,
                "row": 0,
                "col": 0,
                "bold": True,
            },
            # Matching apostrofo tipografico (ASCII ' -> U+2019)
            {
                "op": "format_text",
                "section": "4. Contatti",
                "find": "all'indirizzo",
                "underline": True,
            },
        ]
        rc, out, err, ms = run_cli([str(DOCX_EDIT), "--file", str(tmp_docx), "--ops-json", json.dumps(ops), "--json"])
        print(f"Batch local rc={rc}, cli_ms={ms}")
        assert rc == 0, f"Local batch failed: out={out} err={err}"
        res = json.loads(out)
        assert res["ok"] is True, res
        assert res["hyperlinks_before"] == res["hyperlinks_after"] == 2, res
        assert res["paragraphs_before"] == res["paragraphs_after"], res
        print(f"  OK: applied={res['applied_count']}, hyperlinks={res['hyperlinks_after']}, engine_ms={res['elapsed_ms']}")

        from docx import Document
        from docx.oxml.ns import qn
        d = Document(str(tmp_docx))
        p_texts = [p.text for p in d.paragraphs]
        assert any("Verifiche completate con esito positivo." == t.strip() for t in p_texts), p_texts
        assert not any("Nota aggiornata di prova" in t for t in p_texts), p_texts
        found_italic_bold = False
        found_underline_quote = False
        for p in d.paragraphs:
            for r in p._p.findall(qn("w:r")):
                txt = "".join(t.text or "" for t in r.findall(qn("w:t")))
                rpr = r.find(qn("w:rPr"))
                if rpr is not None and txt == "Studio Bianchi S.r.l.":
                    b_el = rpr.find(qn("w:b"))
                    i_el = rpr.find(qn("w:i"))
                    hl_el = rpr.find(qn("w:highlight"))
                    if b_el is not None and i_el is not None and hl_el is not None:
                        found_italic_bold = True
                if rpr is not None and "all\u2019indirizzo" in txt:
                    u_el = rpr.find(qn("w:u"))
                    if u_el is not None and u_el.get(qn("w:val")) == "single":
                        found_underline_quote = True
        assert found_italic_bold, "Expected italic+bold+highlight on Studio Bianchi S.r.l."
        assert found_underline_quote, "Expected underline on curly-quote 'all’indirizzo'"
        print("  OK: XML verified (italic+bold+highlight, curly quotes, hyperlinks, delete)")

        print("\n=== 2. TEST LIVE HTTP /api/docx/ops + SSE OPTIMISTIC REFRESH ===")
        tmp_live = Path(tmp_dir) / "test_live.docx"
        shutil.copy2(fixture_docx, tmp_live)
        events = []
        stop_ev = threading.Event()
        ready_ev = threading.Event()
        sse_thread = threading.Thread(target=_listen_sse, args=(events, stop_ev, ready_ev), daemon=True)
        sse_thread.start()
        ready_ev.wait(timeout=3)
        time.sleep(0.15)

        t_send = time.perf_counter()
        rc, out, err, cli_ms = run_cli([
            str(DOCX_EDIT), "--live", "--file", str(tmp_live),
            "--op", "format_text", "--section", "4. Contatti",
            "--find", "Studio Bianchi S.r.l.", "--italic", "--json"
        ])
        time.sleep(0.25)
        stop_ev.set()
        sse_thread.join(timeout=2)

        assert rc == 0, f"Live CLI failed: out={out} err={err}"
        live_res = json.loads(out)
        assert live_res["ok"] is True, live_res
        op_id = live_res["opId"]
        opt_ev = next((e for e in events if e.get("event") == "optimistic_ops" and e.get("opId") == op_id), None)
        chg_ev = next((e for e in events if e.get("event") == "draft_changed" and e.get("opId") == op_id), None)
        assert opt_ev is not None, f"Missing optimistic_ops SSE for {op_id}, got {[e.get('event') for e in events]}"
        assert chg_ev is not None, f"Missing draft_changed SSE for {op_id}, got {[e.get('event') for e in events]}"
        assert chg_ev.get("optimisticReconcile") is True, chg_ev
        assert opt_ev["_recv_ts"] < chg_ev["_recv_ts"], "optimistic_ops must arrive BEFORE draft_changed!"
        opt_ms = round((opt_ev["_recv_ts"] - t_send) * 1000, 1)
        reconcile_ms = round((chg_ev["_recv_ts"] - t_send) * 1000, 1)
        print(f"  OK: live cli_ms={cli_ms}, server_total_ms={live_res.get('elapsed_total_ms')}, sse_optimistic_ms={opt_ms}, sse_reconcile_ms={reconcile_ms}")

        # 2b. Test rollback su target inesistente
        events_rb = []
        stop_rb = threading.Event()
        ready_rb = threading.Event()
        t_rb = threading.Thread(target=_listen_sse, args=(events_rb, stop_rb, ready_rb), daemon=True)
        t_rb.start()
        ready_rb.wait(timeout=3)
        time.sleep(0.1)
        rc_rb, out_rb, _, _ = run_cli([
            str(DOCX_EDIT), "--live", "--file", str(tmp_live),
            "--op", "format_text", "--find", "TESTO_INESISTENTE_XYZ_999", "--italic", "--json"
        ])
        time.sleep(0.2)
        stop_rb.set()
        t_rb.join(timeout=2)
        assert rc_rb != 0, f"Expected non-zero exit for missing target, got {out_rb}"
        rb_res = json.loads(out_rb)
        rb_ev = next((e for e in events_rb if e.get("event") == "optimistic_rollback" and e.get("opId") == rb_res.get("opId")), None)
        assert rb_ev is not None, f"Missing optimistic_rollback SSE, got {[e.get('event') for e in events_rb]}"
        print(f"  OK: optimistic_rollback emitted for missing target (opId={rb_res.get('opId')})")

        _cleanup_draft_for(tmp_live)

        print("\n=== 3. TEST active_context.py --json --flush-draft FAST PATH ===")
        rc_ac, out_ac, err_ac, ms_ac = run_cli([str(ACTIVE_CTX), "--json", "--flush-draft"])
        assert rc_ac == 0, f"active_context failed: {err_ac}"
        ac_data = json.loads(out_ac)
        assert ac_data["ok"] is True
        assert ac_data["office_documents"] == [] and ac_data["explorer_windows"] == [] and ac_data["recent_downloads"] == []
        print(f"  OK: active_context --flush-draft ms={ms_ac}, payload_bytes={len(out_ac.encode('utf-8'))}")

        print("\n=== 4. TEST SSE bootId & sidecar_context_hook.py clientDirty=True ===")
        boot_events = []
        stop_b = threading.Event()
        ready_b = threading.Event()
        tb = threading.Thread(target=_listen_sse, args=(boot_events, stop_b, ready_b), daemon=True)
        tb.start()
        ready_b.wait(timeout=3)
        time.sleep(0.15)
        stop_b.set()
        tb.join(timeout=2)
        conn_ev = next((e for e in boot_events if e.get("event") == "connected"), None)
        assert conn_ev is not None and conn_ev.get("bootId"), f"Missing bootId in SSE connected event: {boot_events}"
        print(f"  OK: SSE connected bootId={conn_ev['bootId']}")

        sys.path.insert(0, str(REPO_ROOT / ".agents" / "hooks"))
        import sidecar_context_hook as sch
        msg_dirty = sch._build_system_message(
            {
                "view": "docx",
                "fullPath": "D:/Documenti/demo.docx",
                "workingPath": "C:/Temp/demo.draft.docx",
                "clientDirty": True,
                "hasDraft": True,
            },
            "live",
        )
        assert "tools/docx_edit.py --live" in msg_dirty, f"Hook clientDirty message missing docx_edit.py: {msg_dirty}"
        assert "non leggere" not in msg_dirty.lower(), f"Hook should not tell agent to ignore skills: {msg_dirty}"
        print("  OK: sidecar_context_hook.py clientDirty=True mentions tools/docx_edit.py --live")

        print("\n=== 5. TEST GUARDIE SCOPE, --selection MULTI-PARAGRAFO E --all-document ===")
        tmp_guard = Path(tmp_dir) / "test_guard.docx"
        shutil.copy2(fixture_docx, tmp_guard)

        # 5a. --selection senza selezione attiva -> errore 400 + ZERO optimistic_ops SSE
        events_5a = []
        stop_5a = threading.Event()
        ready_5a = threading.Event()
        t_5a = threading.Thread(target=_listen_sse, args=(events_5a, stop_5a, ready_5a), daemon=True)
        t_5a.start()
        ready_5a.wait(timeout=3)
        time.sleep(0.1)
        rc_5a, out_5a, _, _ = run_cli([
            str(DOCX_EDIT), "--live", "--file", str(tmp_guard),
            "--op", "format_text", "--selection", "--italic", "--json"
        ])
        time.sleep(0.2)
        stop_5a.set()
        t_5a.join(timeout=2)
        assert rc_5a != 0, f"5a expected non-zero exit when selection missing, got {out_5a}"
        assert not any(e.get("event") == "optimistic_ops" for e in events_5a), f"5a must NOT emit optimistic_ops: {events_5a}"
        print("  OK 5a: --selection senza selezione bloccato con 0 optimistic_ops SSE")

        # 5b. format_text senza scope e senza --all-document -> errore 400 + ZERO optimistic_ops SSE
        events_5b = []
        stop_5b = threading.Event()
        ready_5b = threading.Event()
        t_5b = threading.Thread(target=_listen_sse, args=(events_5b, stop_5b, ready_5b), daemon=True)
        t_5b.start()
        ready_5b.wait(timeout=3)
        time.sleep(0.1)
        rc_5b, out_5b, _, _ = run_cli([
            str(DOCX_EDIT), "--live", "--file", str(tmp_guard),
            "--op", "format_text", "--italic", "--json"
        ])
        time.sleep(0.2)
        stop_5b.set()
        t_5b.join(timeout=2)
        assert rc_5b != 0, f"5b expected non-zero exit when scope missing, got {out_5b}"
        assert not any(e.get("event") == "optimistic_ops" for e in events_5b), f"5b must NOT emit optimistic_ops: {events_5b}"
        print("  OK 5b: format_text senza scope bloccato con 0 optimistic_ops SSE")

        # 5c. Live POST /api/docx/ops con selezione multi-paragrafo esplicita -> SOLO i 3 paragrafi selezionati
        selected_lines = [
            "Verificare documentazione tecnica",
            "Controllo conformità impianto",
            "Test finale di collaudo",
        ]
        payload_5c = {
            "file": str(tmp_guard),
            "optimistic": True,
            "selection": {
                "hasSelection": True,
                "heading": "1.2 Attività Principali",
                "text": "\n\n".join(selected_lines),
            },
            "ops": [
                {"op": "format_text", "use_selection": True, "italic": True}
            ],
        }
        req_5c = urllib.request.Request(
            f"{SIDECAR_URL}/api/docx/ops",
            data=json.dumps(payload_5c, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_5c, timeout=15) as resp_5c:
            res_5c = json.loads(resp_5c.read().decode("utf-8"))
        assert res_5c["ok"] is True, res_5c
        assert res_5c["applied_count"] == 3, f"5c expected applied_count=3, got {res_5c}"
        draft_5c = Path(res_5c["workingPath"])
        d_5c = Document(str(draft_5c))
        for p in d_5c.paragraphs:
            txt = p.text.strip()
            for r in p._p.findall(qn("w:r")):
                rt = "".join(t.text or "" for t in r.findall(qn("w:t")))
                if not rt:
                    continue
                rpr = r.find(qn("w:rPr"))
                i_el = rpr.find(qn("w:i")) if rpr is not None else None
                is_i = i_el is not None and (i_el.get(qn("w:val")) or "1").lower() not in ("0", "false", "off")
                if txt in selected_lines:
                    assert is_i, f"5c selected line should be italic: {txt!r}"
                else:
                    assert not is_i, f"5c line outside selection became italic: {txt!r} / {rt!r}"
        print(f"  OK 5c: selezione multi-paragrafo precisa (applied={res_5c['applied_count']}, altri paragrafi intatti)")
        _cleanup_draft_for(tmp_guard)

        # 5d. --all-document consente esplicitamente la modifica globale su copia temporanea
        tmp_all = Path(tmp_dir) / "test_all_doc.docx"
        shutil.copy2(fixture_docx, tmp_all)
        rc_5d, out_5d, err_5d, _ = run_cli([
            str(DOCX_EDIT), "--file", str(tmp_all),
            "--op", "format_text", "--all-document", "--italic", "--json"
        ])
        assert rc_5d == 0, f"5d --all-document failed: out={out_5d} err={err_5d}"
        res_5d = json.loads(out_5d)
        assert res_5d["ok"] is True and res_5d["applied_count"] > 3, res_5d
        print(f"  OK 5d: --all-document esplicito applicato (applied={res_5d['applied_count']})")

    print("\nALL TESTS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
