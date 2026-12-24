#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test suite end-to-end auto-contenuta per tools/docx_mirror.py e l'integrazione
Mirror HTML live nella sidecar :3016.
Non tocca alcun documento utente reale (usa solo %TEMP%).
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
DOCX_MIRROR = REPO_ROOT / "tools" / "docx_mirror.py"
SIDECAR_URL = "http://127.0.0.1:3016"


def _add_hyperlink(paragraph, text: str, url: str) -> str:
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hl = OxmlElement("w:hyperlink")
    hl.set(qn("r:id"), r_id)
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    c = OxmlElement("w:color")
    c.set(qn("w:val"), "0563C1")
    rpr.append(c)
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    rpr.append(u)
    r.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    hl.append(r)
    paragraph._p.append(hl)
    return r_id


def _create_fixture_docx(path: Path) -> None:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    doc.add_heading("1. Relazione Tecnica", level=1)
    doc.add_paragraph("Paragrafo introduttivo intatto per verifica byte-level.")

    doc.add_heading("1.2 Verifiche Principali", level=2)
    items = [
        ("Verificare ", "isolamento dielettrico quadri BT/MT"),
        ("Controllo ", "continuità conduttori di protezione (PE)"),
    ]
    for bold_part, rest_part in items:
        p = doc.add_paragraph()
        ppr = p._p.get_or_add_pPr()
        num_pr = OxmlElement("w:numPr")
        ilvl = OxmlElement("w:ilvl")
        ilvl.set(qn("w:val"), "0")
        num_id = OxmlElement("w:numId")
        num_id.set(qn("w:val"), "1")
        num_pr.append(ilvl)
        num_pr.append(num_id)
        ppr.append(num_pr)
        r1 = p.add_run(bold_part)
        r1.bold = True
        r1.italic = True
        r2 = p.add_run(rest_part)
        r2.italic = True

    p_del = doc.add_paragraph("Paragrafo temporaneo da eliminare.")
    _ = p_del

    doc.add_heading("2. Tabella Esiti", level=1)
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Voce"
    tbl.cell(0, 1).text = "Esito"
    tbl.cell(1, 0).text = "Sicurezza"
    tbl.cell(1, 1).text = "Da verificare"

    doc.add_heading("3. Contatti", level=1)
    pc = doc.add_paragraph()
    pc.add_run("Referente: Studio Bianchi S.r.l., scrivere a ")
    _add_hyperlink(pc, "info@studiobianchi.example", "mailto:info@studiobianchi.example")
    pc.add_run(".")

    doc.save(str(path))


def _create_long_docx(path: Path, sections: int = 30, paras_per_sec: int = 10) -> None:
    from docx import Document

    doc = Document()
    for s in range(1, sections + 1):
        doc.add_heading(f"{s}. Sezione di prova numero {s}", level=1)
        for p in range(1, paras_per_sec + 1):
            doc.add_paragraph(f"Contenuto sezione {s}, paragrafo {p}.")
    doc.save(str(path))


def run_mirror_cli(args):
    proc = subprocess.run(
        [sys.executable, str(DOCX_MIRROR), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        timeout=20,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _http_json(url: str, method: str = "GET", body=None, timeout: float = 10.0):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _listen_sse(events_out: list, stop_event: threading.Event, ready_event: threading.Event):
    url = f"{SIDECAR_URL}/api/events?clientId=test_mirror_sse_{int(time.time()*1000)}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            ready_event.set()
            while not stop_event.is_set():
                line = resp.readline()
                if not line:
                    break
                decoded = line.decode("utf-8", errors="replace").strip()
                if decoded.startswith("data:"):
                    try:
                        events_out.append(json.loads(decoded[5:].strip()))
                    except Exception:
                        pass
    except Exception:
        ready_event.set()


def main() -> int:
    from docx import Document
    from docx.oxml.ns import qn
    from lxml import etree

    with tempfile.TemporaryDirectory(prefix="bo_docx_mirror_test_") as td:
        tmp = Path(td)

        print("=== 1. TEST LOCALE EXPORT + SYNC CHIRURGICO ===")
        src_docx = tmp / "fixture.docx"
        work_docx = tmp / "work.docx"
        mirror_html = tmp / "work.mirror.html"
        mirror_meta = tmp / "work.mirror.meta.json"
        _create_fixture_docx(src_docx)
        shutil.copy2(src_docx, work_docx)

        # Snapshot XML raw del paragrafo p1 (che non toccheremo)
        d_before = Document(str(work_docx))
        p1_xml_before = etree.tostring(d_before.paragraphs[1]._p)

        rc, out, err = run_mirror_cli([
            "export", "--docx", str(work_docx),
            "--out", str(mirror_html), "--meta", str(mirror_meta),
            "--target-path", str(work_docx), "--rev", "0", "--json"
        ])
        assert rc == 0, f"export failed: out={out} err={err}"
        exp = json.loads(out)
        assert exp["ok"] is True and exp["outlineCount"] == 4, exp

        raw_html = mirror_html.read_text(encoding="utf-8")
        assert 'id="p3" data-list="1"' in raw_html, raw_html
        assert 'data-rid="rId' in raw_html, raw_html

        # 1a. Noop sync (zero modifiche)
        rc_n, out_n, _ = run_mirror_cli([
            "sync", "--base-docx", str(work_docx), "--mirror", str(mirror_html), "--out", str(work_docx), "--json"
        ])
        assert rc_n == 0, out_n
        res_n = json.loads(out_n)
        assert res_n["ok"] is True and res_n["noop"] is True and res_n["total_changes"] == 0, res_n
        print("  OK 1a: noop sync senza riscritture")

        # 1b. Modifiche miste:
        #   - toglie corsivo SOLO dal testo non-bold in p3
        #   - inserisce un nuovo punto elenco senza id dopo p4
        #   - elimina p5 ("Paragrafo temporaneo da eliminare.")
        #   - aggiorna cella t0_r1_c1 e inserisce una nuova riga <tr>
        #   - aggiunge un nuovo <a href="https://example.com"> nella sezione Contatti preservando data-rid originale
        edited_lines = []
        for line in raw_html.splitlines():
            if 'id="p3"' in line:
                line = '<p id="p3" data-list="1"><b><i>Verificare </i></b>isolamento dielettrico quadri BT/MT</p>'
                edited_lines.append(line)
            elif 'id="p4"' in line:
                edited_lines.append(line)
                edited_lines.append('<p data-list="1">Test interruttori differenziali tipo A e B</p>')
            elif 'id="p5"' in line:
                continue  # elimina
            elif 'id="t0_r1"' in line:
                edited_lines.append('<tr id="t0_r1"><td id="t0_r1_c0">Sicurezza</td><td id="t0_r1_c1"><b>Conforme</b></td></tr>')
                edited_lines.append('<tr><td>Documentazione</td><td>Completa</td></tr>')
            elif 'Studio Bianchi S.r.l.' in line:
                edited_lines.append(line.replace('.</p>', ' oppure <a href="https://example.com">portale</a>.</p>'))
            else:
                edited_lines.append(line)
        mirror_html.write_text("\n".join(edited_lines) + "\n", encoding="utf-8")

        rc_s, out_s, err_s = run_mirror_cli([
            "sync", "--base-docx", str(work_docx), "--mirror", str(mirror_html), "--out", str(work_docx), "--json"
        ])
        assert rc_s == 0, f"sync failed: out={out_s} err={err_s}"
        res_s = json.loads(out_s)
        assert res_s["ok"] is True and res_s["noop"] is False, res_s
        assert res_s["changed_paragraphs"] == 2, res_s  # p3 + contatti
        assert res_s["inserted_paragraphs"] == 1, res_s
        assert res_s["deleted_paragraphs"] == 1, res_s
        assert res_s["changed_cells"] == 1, res_s
        assert res_s["inserted_rows"] == 1, res_s
        assert res_s["hyperlinks_before"] == 1 and res_s["hyperlinks_after"] == 2, res_s

        d_after = Document(str(work_docx))
        # Verifica byte-identity del paragrafo p1 non toccato
        assert etree.tostring(d_after.paragraphs[1]._p) == p1_xml_before, "Untouched p1 XML changed!"
        # Verifica p3 bold+italic vs non-bold non-italic
        p3 = d_after.paragraphs[3]
        p3_runs = []
        for r in p3._p.findall(qn("w:r")):
            txt = "".join(t.text or "" for t in r.findall(qn("w:t")))
            rpr = r.find(qn("w:rPr"))
            b = rpr is not None and rpr.find(qn("w:b")) is not None and (rpr.find(qn("w:b")).get(qn("w:val")) or "1") not in ("0", "false")
            it = rpr is not None and rpr.find(qn("w:i")) is not None and (rpr.find(qn("w:i")).get(qn("w:val")) or "1") not in ("0", "false")
            p3_runs.append((txt, b, it))
        assert p3_runs == [
            ("Verificare ", True, True),
            ("isolamento dielettrico quadri BT/MT", False, False),
        ], f"Unexpected p3 runs: {p3_runs}"
        # Verifica nuovo punto elenco ha w:numPr clonato
        p_new = next((p for p in d_after.paragraphs if "differenziali" in p.text), None)
        assert p_new is not None and p_new._p.find(qn("w:pPr")) is not None and p_new._p.find(qn("w:pPr")).find(qn("w:numPr")) is not None, "Inserted list item missing w:numPr"
        # Verifica paragrafo eliminato
        assert not any("da eliminare" in p.text for p in d_after.paragraphs)
        # Verifica tabella 3 righe x 2 colonne
        assert len(d_after.tables[0].rows) == 3 and len(d_after.tables[0].columns) == 2
        assert d_after.tables[0].cell(1, 1).text == "Conforme"
        assert d_after.tables[0].cell(2, 0).text == "Documentazione"
        assert d_after.tables[0].cell(2, 1).text == "Completa"
        print(f"  OK 1b: diff chirurgico verificato ({res_s['elapsed_ms']}ms, hyperlinks 1->2, p1 byte-identical)")

        # 1c. Fail-safe: mirror vuoto o <table> non chiuso rifiutato senza toccare il .docx
        docx_bytes_before = work_docx.read_bytes()
        bad_empty = tmp / "bad_empty.mirror.html"
        bad_empty.write_text("   \n", encoding="utf-8")
        rc_b1, out_b1, _ = run_mirror_cli(["sync", "--base-docx", str(work_docx), "--mirror", str(bad_empty), "--out", str(work_docx), "--json"])
        assert rc_b1 != 0 and json.loads(out_b1)["ok"] is False
        bad_tbl = tmp / "bad_tbl.mirror.html"
        bad_tbl.write_text('<table id="t0"><tr id="t0_r0"><td>X</td></tr>\n', encoding="utf-8")
        rc_b2, out_b2, _ = run_mirror_cli(["sync", "--base-docx", str(work_docx), "--mirror", str(bad_tbl), "--out", str(work_docx), "--json"])
        assert rc_b2 != 0 and json.loads(out_b2)["ok"] is False
        assert work_docx.read_bytes() == docx_bytes_before, "Fail-safe violated: docx modified!"
        print("  OK 1c: fail-safe HTML vuoto / malformato blocca la scrittura")

        print("\n=== 2. TEST DOCUMENTO LUNGO (OUTLINE + RANGE RIGHE) ===")
        long_docx = tmp / "long_30sec.docx"
        long_html = tmp / "long_30sec.mirror.html"
        long_meta = tmp / "long_30sec.mirror.meta.json"
        _create_long_docx(long_docx, sections=30, paras_per_sec=10)
        rc_l, out_l, err_l = run_mirror_cli([
            "export", "--docx", str(long_docx), "--out", str(long_html), "--meta", str(long_meta), "--json"
        ])
        assert rc_l == 0, f"long export failed: {err_l}"
        meta_l = json.loads(long_meta.read_text(encoding="utf-8"))
        lines_l = long_html.read_text(encoding="utf-8").splitlines()
        assert len(meta_l["outline"]) == 30, len(meta_l["outline"])
        for i, item in enumerate(meta_l["outline"]):
            s_ln, e_ln = item["startLine"], item["endLine"]
            assert item["title"] in lines_l[s_ln - 1], f"Heading mismatch at L{s_ln}: {lines_l[s_ln-1]}"
            if i < len(meta_l["outline"]) - 1:
                assert e_ln == meta_l["outline"][i + 1]["startLine"] - 1, (item, meta_l["outline"][i + 1])
            else:
                assert e_ln == len(lines_l), (item, len(lines_l))
        print(f"  OK 2: 30 sezioni, {meta_l['totalLines']} righe, tutti i range Lstart-Lend esatti")

        print("\n=== 3. TEST LIVE SIDECAR :3016 (fs.watch .mirror.html + active-context + undo) ===")
        live_docx = tmp / "live_mirror.docx"
        shutil.copy2(src_docx, live_docx)
        client_id = f"mirror_test_client_{int(time.time()*1000)}"
        try:
            # Registra client fittizio + selezione attiva
            _http_json(f"{SIDECAR_URL}/api/client-presence", method="POST", body={
                "clientId": client_id,
                "action": "update",
                "view": "docx",
                "file": str(live_docx),
                "visible": True,
                "focused": True,
                "editorState": {
                    "selection": {
                        "hasSelection": True,
                        "heading": "1.2 Verifiche Principali",
                        "text": "Verificare isolamento dielettrico quadri BT/MT\nControllo continuità conduttori di protezione (PE)",
                    },
                    "viewport": {"currentPage": 1, "totalPages": 1},
                },
            })
            st_e, ens = _http_json(f"{SIDECAR_URL}/api/draft/ensure", method="POST", body={
                "file": str(live_docx), "flush": False, "createIfMissing": True
            })
            assert st_e == 200 and ens.get("ok") and ens.get("mirrorPath"), ens
            live_mirror = Path(ens["mirrorPath"])
            live_draft = Path(ens["workingPath"])
            assert live_mirror.is_file(), f"Missing exported mirror: {live_mirror}"

            # Verifica /api/active-context espone mirror + outline + selectionRange + snippet
            _, ctx = _http_json(f"{SIDECAR_URL}/api/active-context")
            cl = next((c for c in ctx.get("clients", []) if c.get("clientId") == client_id), None)
            assert cl and cl.get("mirror"), f"Missing mirror in active-context: {cl}"
            m_info = cl["mirror"]
            assert m_info.get("outline") and m_info.get("selectionRange"), m_info
            sr = m_info["selectionRange"]
            assert sr["startLine"] <= sr["endLine"] and "Verificare" in (sr.get("snippet") or ""), sr
            print(f"  OK 3a: active-context mirror L{sr['startLine']}-L{sr['endLine']} con snippet verbatim")

            # Avvia listener SSE e modifica il .mirror.html direttamente su disco
            events = []
            stop_ev = threading.Event()
            ready_ev = threading.Event()
            t_sse = threading.Thread(target=_listen_sse, args=(events, stop_ev, ready_ev), daemon=True)
            t_sse.start()
            ready_ev.wait(timeout=3)
            time.sleep(0.15)

            m_lines = live_mirror.read_text(encoding="utf-8").splitlines()
            new_m_lines = []
            for ln in m_lines:
                if 'id="p3"' in ln:
                    new_m_lines.append('<p id="p3" data-list="1"><b><i>Verificare </i></b>isolamento dielettrico quadri BT/MT</p>')
                    new_m_lines.append('<p data-list="1">Nuova voce inserita da mirror live</p>')
                else:
                    new_m_lines.append(ln)
            live_mirror.write_text("\n".join(new_m_lines) + "\n", encoding="utf-8")

            # Attendi evento SSE draft_changed con fromMirror=True
            deadline = time.time() + 6.0
            mirror_ev = None
            while time.time() < deadline:
                mirror_ev = next(
                    (e for e in events if e.get("event") == "draft_changed" and e.get("fromMirror") is True and e.get("updatedBy") == "agent"),
                    None,
                )
                if mirror_ev:
                    break
                time.sleep(0.1)
            stop_ev.set()
            t_sse.join(timeout=2)
            assert mirror_ev is not None, f"Missing fromMirror draft_changed SSE. Got: {[e.get('event') for e in events]}"

            # Verifica draft.docx aggiornato e nuovo <p> ri-esportato con id canonico
            d_live = Document(str(live_draft))
            assert any("Nuova voce inserita da mirror live" in p.text for p in d_live.paragraphs)
            m_after = live_mirror.read_text(encoding="utf-8")
            assert 'id="p4"' in m_after and "Nuova voce inserita da mirror live" in m_after, m_after
            print(f"  OK 3b: fs.watch live sync + SSE fromMirror=True + re-export id canonico (rev={mirror_ev.get('revision')})")

            # Verifica undo ripristina sia draft.docx sia .mirror.html
            st_u, u_res = _http_json(f"{SIDECAR_URL}/api/draft/undo", method="POST", body={
                "file": str(live_docx), "clientId": client_id
            })
            assert st_u == 200 and u_res.get("success") is True and u_res.get("noop") is False, u_res
            d_undone = Document(str(live_draft))
            assert not any("Nuova voce inserita da mirror live" in p.text for p in d_undone.paragraphs)
            assert "Nuova voce inserita da mirror live" not in live_mirror.read_text(encoding="utf-8")
            print("  OK 3c: undo ripristina sia draft.docx sia .mirror.html")
        finally:
            try:
                _http_json(f"{SIDECAR_URL}/api/client-presence", method="POST", body={"clientId": client_id, "action": "leave"})
            except Exception:
                pass
            try:
                _http_json(f"{SIDECAR_URL}/api/draft/discard", method="POST", body={"file": str(live_docx)})
            except Exception:
                pass

        print("\n=== 4. TEST REGRESSIONI: HYPERLINK BOLD INLINE, PARAGRAFO LUNGO >300 CHAR, SCROLL ANTI-CLOBBER ===")
        # 4a. Hyperlink bold inline (non deve spostarsi all'inizio ne duplicarsi)
        hl_docx = tmp / "hl_inline.docx"
        hl_mirror = tmp / "hl_inline.mirror.html"
        d_hl = Document()
        p_hl = d_hl.add_paragraph()
        p_hl.add_run("Testo iniziale ")
        rid_email = _add_hyperlink(p_hl, "test@esempio.example", "mailto:test@esempio.example")
        p_hl.add_run(" oppure visitare ")
        rid_url = _add_hyperlink(p_hl, "https://esempio.example/portale", "https://esempio.example/portale")
        p_hl.add_run(" per dettagli.")
        d_hl.save(str(hl_docx))

        rc_h1, out_h1, err_h1 = run_mirror_cli([
            "export", "--docx", str(hl_docx), "--out", str(hl_mirror), "--json"
        ])
        assert rc_h1 == 0, f"hl export failed: {err_h1}"
        hl_raw = hl_mirror.read_text(encoding="utf-8")
        hl_edited = hl_raw.replace(
            f'<a data-rid="{rid_email}">test@esempio.example</a>',
            f'<a data-rid="{rid_email}"><b>test@esempio.example</b></a>',
        ).replace(
            f'<a data-rid="{rid_url}">https://esempio.example/portale</a>',
            f'<a data-rid="{rid_url}"><b>https://esempio.example/portale</b></a>',
        )
        assert hl_edited != hl_raw, f"Hyperlink markup not found in mirror: {hl_raw}"
        hl_mirror.write_text(hl_edited, encoding="utf-8")
        rc_h2, out_h2, err_h2 = run_mirror_cli([
            "sync", "--base-docx", str(hl_docx), "--mirror", str(hl_mirror), "--out", str(hl_docx), "--json"
        ])
        assert rc_h2 == 0, f"hl sync failed: {err_h2}"
        res_h2 = json.loads(out_h2)
        assert res_h2["ok"] is True and res_h2["hyperlinks_before"] == 2 and res_h2["hyperlinks_after"] == 2, res_h2

        d_hl_after = Document(str(hl_docx))
        p_el = d_hl_after.paragraphs[0]._p
        children_seq = []
        for ch in p_el:
            tag = ch.tag.rsplit("}", 1)[-1]
            if tag == "r":
                children_seq.append(("r", "".join(t.text or "" for t in ch.findall(qn("w:t")))))
            elif tag == "hyperlink":
                r_sub = ch.find(qn("w:r"))
                rpr = r_sub.find(qn("w:rPr")) if r_sub is not None else None
                b_el = rpr.find(qn("w:b")) if rpr is not None else None
                is_bold = b_el is not None and (b_el.get(qn("w:val")) or "1") not in ("0", "false")
                children_seq.append(("hyperlink", "".join(t.text or "" for t in ch.iter(qn("w:t"))), is_bold))
        assert children_seq == [
            ("r", "Testo iniziale "),
            ("hyperlink", "test@esempio.example", True),
            ("r", " oppure visitare "),
            ("hyperlink", "https://esempio.example/portale", True),
            ("r", " per dettagli."),
        ], f"Unexpected hyperlink order/style: {children_seq}"
        print("  OK 4a: hyperlink bold in-place senza spostamenti o duplicati")

        # 4b. Selezione nella coda di un paragrafo lungo (> 300 char) + viewportRange con pageCount
        long_p_docx = tmp / "long_para.docx"
        d_lp = Document()
        d_lp.add_heading("1. Sezione Lunga", level=1)
        tail_phrase = "contattare il portale finale dedicato https://esempio.example/coda-lunga."
        full_long_p = ("Premessa tecnica iniziale molto dettagliata per superare facilmente i trecento caratteri nel paragrafo. " * 3) + tail_phrase
        assert len(full_long_p) > 300
        d_lp.add_paragraph(full_long_p)
        d_lp.save(str(long_p_docx))

        lp_client_id = f"mirror_lp_client_{int(time.time()*1000)}"
        try:
            _http_json(f"{SIDECAR_URL}/api/client-presence", method="POST", body={
                "clientId": lp_client_id,
                "action": "update",
                "view": "docx",
                "file": str(long_p_docx),
                "visible": True,
                "focused": True,
                "editorState": {
                    "selection": {
                        "hasSelection": True,
                        "heading": "1. Sezione Lunga",
                        "text": tail_phrase,
                    },
                    "viewport": {
                        "scrollTop": 950,
                        "scrollLeft": 0,
                        "currentPage": 2,
                        "pageCount": 2,
                        "firstVisibleBlockIndex": 1,
                        "visibleTextPreview": "Premessa tecnica",
                    },
                },
            })
            _http_json(f"{SIDECAR_URL}/api/draft/ensure", method="POST", body={
                "file": str(long_p_docx), "flush": False, "createIfMissing": True
            })
            _, ctx_lp = _http_json(f"{SIDECAR_URL}/api/active-context")
            cl_lp = next((c for c in ctx_lp.get("clients", []) if c.get("clientId") == lp_client_id), None)
            assert cl_lp and cl_lp.get("mirror"), f"Missing mirror for long_para: {cl_lp}"
            sr_lp = cl_lp["mirror"].get("selectionRange")
            vp_lp = cl_lp["mirror"].get("viewportRange")
            assert sr_lp and tail_phrase in (sr_lp.get("snippet") or ""), f"Tail selection not found in mirror: {cl_lp['mirror']}"
            assert vp_lp and vp_lp.get("startLine") and vp_lp.get("endLine"), f"viewportRange missing with pageCount: {cl_lp['mirror']}"
            print(f"  OK 4b: selezione >300 char trovata (L{sr_lp['startLine']}) e viewportRange={vp_lp}")

            # 4c. Scroll persistence anti-clobber su report da iframe collassato (scrollTop=0, firstVisibleBlockIndex=null)
            _http_json(f"{SIDECAR_URL}/api/client-presence", method="POST", body={
                "clientId": lp_client_id,
                "action": "update",
                "view": "docx",
                "file": str(long_p_docx),
                "visible": True,
                "focused": False,
                "editorState": {
                    "selection": {"hasSelection": False, "text": ""},
                    "viewport": {
                        "scrollTop": 0,
                        "scrollLeft": 0,
                        "currentPage": 1,
                        "pageCount": 1,
                        "firstVisibleBlockIndex": None,
                        "visibleTextPreview": "",
                    },
                },
            })
            import urllib.parse
            qs_file = urllib.parse.quote(str(long_p_docx).replace("\\", "/"), safe="")
            with urllib.request.urlopen(f"{SIDECAR_URL}/?file={qs_file}", timeout=5.0) as resp:
                html_lp = resp.read().decode("utf-8", errors="replace")
            assert '"scrollTop":950' in html_lp, "Expected INITIAL_DOCX_UI_STATE to preserve scrollTop=950 against collapsed 0 report"
            print("  OK 4c: scrollTop=950 preservato contro report collassato scrollTop=0")
        finally:
            try:
                _http_json(f"{SIDECAR_URL}/api/client-presence", method="POST", body={"clientId": lp_client_id, "action": "leave"})
            except Exception:
                pass
            try:
                _http_json(f"{SIDECAR_URL}/api/draft/discard", method="POST", body={"file": str(long_p_docx)})
            except Exception:
                pass

    print("\nALL MIRROR TESTS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
