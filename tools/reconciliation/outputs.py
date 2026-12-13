#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generatore output Safe Drafts (.eml X-Unsent: 1), XML SEPA pain.001, ToDo Keep e Link :3016."""

from __future__ import annotations

import email.utils
import html
import json
import re
import sys
import urllib.parse
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import Counterparty, ReconciliationDataset, ReconciliationReport, fmt_eur, normalize_name, parse_decimal

TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import sepa_validators  # noqa: E402


def _slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text or "").strip("_")
    return s[:40] or "item"


def _url_3016_file(path_str: str, extra_query: str = "") -> str:
    norm = str(Path(path_str).resolve()).replace("\\", "/")
    q = urllib.parse.quote(norm, safe="/:")
    return f"http://127.0.0.1:3016/?file={q}{extra_query}"


def _url_3016_split(left_path: str, right_path: str) -> str:
    l_norm = urllib.parse.quote(str(Path(left_path).resolve()).replace("\\", "/"), safe="/:")
    r_norm = urllib.parse.quote(str(Path(right_path).resolve()).replace("\\", "/"), safe="/:")
    return f"http://127.0.0.1:3016/?left={l_norm}&right={r_norm}"


def _url_3016_gsheet(sheet_id: str) -> str:
    return f"http://127.0.0.1:3016/?gsheet={urllib.parse.quote(sheet_id, safe='')}"


def _find_cp(name: str, cps: List[Counterparty]) -> Optional[Counterparty]:
    n = normalize_name(name)
    for cp in cps:
        cn = normalize_name(cp.name)
        if cn == n or cn in n or n in cn:
            return cp
    return None


def _write_safe_draft_eml(
    out_path: Path,
    from_addr: str,
    to_addr: str,
    subject: str,
    plain_body: str,
) -> Path:
    """Scrive una bozza .eml RFC-compliant con header X-Unsent: 1 e multipart/alternative HTML+Text."""
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["X-Unsent"] = "1"
    msg.set_content(plain_body, subtype="plain", charset="utf-8")

    # Converte **grassetto** e righe in HTML pulito
    lines_html = []
    for line in plain_body.splitlines():
        esc = html.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        if esc.startswith("- "):
            lines_html.append(f"<li>{esc[2:]}</li>")
        elif esc == "":
            lines_html.append("<br/>")
        else:
            lines_html.append(f"<p style='margin:0 0 8px 0'>{esc}</p>")
    html_body = (
        "<html><body style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#1f2937;'>"
        + "\n".join(lines_html)
        + "</body></html>"
    )
    msg.add_alternative(html_body, subtype="html", charset="utf-8")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(msg.as_bytes())
    return out_path


def generate_outputs(
    report: ReconciliationReport,
    dataset: ReconciliationDataset,
    out_dir: Path,
    sync_todo: bool = False,
) -> Dict[str, Any]:
    """Genera bozze .eml, distinta XML SEPA pain.001, promemoria ToDo opzionali e link :3016."""
    out_dir = Path(out_dir).resolve()
    drafts_dir = out_dir / "Bozze_Email"
    drafts_dir.mkdir(parents=True, exist_ok=True)

    comp = report.company
    from_email = comp.email or "amministrazione@nordicaservizi.it"
    from_pec = comp.pec or "amministrazione@pec.nordicaservizi.it"
    signature = f"Ufficio Amministrazione - {comp.name}"

    generated_drafts: List[Dict[str, str]] = []
    whatsapp_boxes: List[Dict[str, str]] = []
    todo_suggestions: List[Dict[str, str]] = []

    # 1. Bozze per Fatture Attive
    for rec in report.active_invoices:
        cp = _find_cp(rec.invoice.counterparty_name, dataset.counterparties)
        to_mail = (cp.email if cp and cp.email else "amministrazione@cliente-demo.it")
        to_pec = (cp.pec if cp and cp.pec else to_mail)

        if rec.escalation_action == "SOLLECITO_RESIDUO_ACCONTO":
            subj = f"Promemoria saldo residuo Fattura n. {rec.invoice.doc_id} - {comp.name}"
            body = (
                f"Gentile {rec.invoice.counterparty_name},\n\n"
                f"Vi ringraziamo innanzitutto per l'acconto di **{fmt_eur(rec.paid_amount)}** "
                f"già regolarmente accreditato relativo alla **Fattura n. {rec.invoice.doc_id}** "
                f"(importo complessivo {fmt_eur(rec.invoice.amount_gross)}).\n\n"
                f"Dai nostri riscontri contabili risulta ancora aperto il solo saldo residuo:\n"
                f"- **Importo totale fattura**: {fmt_eur(rec.invoice.amount_gross)}\n"
                f"- **Acconto già versato**: {fmt_eur(rec.paid_amount)}\n"
                f"- **Saldo residuo da versare**: **{fmt_eur(rec.residual_amount)}** "
                f"(scaduto da {rec.days_overdue} giorni)\n\n"
                f"Vi chiediamo cortesemente di provvedere al bonifico del residuo sulle nostre coordinate:\n"
                f"- **IBAN**: {comp.iban}\n"
                f"- **Causale**: Saldo residuo Fattura {rec.invoice.doc_id}\n\n"
                f"Restiamo a disposizione per qualsiasi chiarimento.\n\n"
                f"Cordiali saluti,\n{signature}\n"
            )
            p = _write_safe_draft_eml(
                drafts_dir / f"Bozza_Sollecito_Residuo_{_slug(rec.invoice.counterparty_name)}_{_slug(rec.invoice.doc_id)}.eml",
                from_email,
                to_mail,
                subj,
                body,
            )
            generated_drafts.append(
                {
                    "type": "email_residuo_acconto",
                    "counterparty": rec.invoice.counterparty_name,
                    "doc_ref": rec.invoice.doc_id,
                    "file": str(p),
                    "url_3016": _url_3016_file(str(p)),
                }
            )

        elif rec.escalation_action == "PEC_DIFFIDA":
            blocked_ord = next(
                (b for b in report.blocked_new_orders if normalize_name(b["order"]["counterparty_name"]) == normalize_name(rec.invoice.counterparty_name)),
                None,
            )
            extra_blk = ""
            if blocked_ord:
                ord_id = blocked_ord["order"]["order_id"]
                ord_amt = fmt_eur(parse_decimal(blocked_ord["order"]["amount_gross"]))
                extra_blk = (
                    f"\nIn conseguenza di tale esposizione, comunichiamo inoltre la **sospensione immediata "
                    f"dell'evasione del nuovo ordine {ord_id} ({ord_amt})**, che potrà essere riattivato "
                    f"esclusivamente previo saldo integrale dell'insoluto e pagamento anticipato.\n"
                )
            subj = f"PEC: Formale messa in mora Fattura {rec.invoice.doc_id} e sospensione forniture - {comp.name}"
            body = (
                f"Spett.le {rec.invoice.counterparty_name},\n\n"
                f"Con la presente comunichiamo che risulta tuttora insoluta la **Fattura n. {rec.invoice.doc_id}** "
                f"dell'importo di **{fmt_eur(rec.residual_amount)}**, scaduta da **{rec.days_overdue} giorni**.\n"
                f"{extra_blk}\n"
                f"Vi intimiamo formalmente di provvedere al saldo entro e non oltre **15 giorni** "
                f"dal ricevimento della presente PEC:\n"
                f"- **Importo dovuto**: **{fmt_eur(rec.residual_amount)}**\n"
                f"- **IBAN**: {comp.iban}\n"
                f"- **Causale**: Saldo messa in mora Fattura {rec.invoice.doc_id}\n\n"
                f"Decorso inutilmente tale termine, la pratica sarà trasmessa al nostro ufficio legale.\n\n"
                f"Distinti saluti,\n{signature}\n"
            )
            p = _write_safe_draft_eml(
                drafts_dir / f"Bozza_PEC_Diffida_{_slug(rec.invoice.counterparty_name)}_{_slug(rec.invoice.doc_id)}.eml",
                from_pec,
                to_pec,
                subj,
                body,
            )
            generated_drafts.append(
                {
                    "type": "pec_diffida_blocco",
                    "counterparty": rec.invoice.counterparty_name,
                    "doc_ref": rec.invoice.doc_id,
                    "file": str(p),
                    "url_3016": _url_3016_file(str(p)),
                }
            )

        elif rec.escalation_action == "WHATSAPP_CORTESE":
            contact = cp.contact_name if (cp and cp.contact_name) else rec.invoice.counterparty_name
            whatsapp_boxes.append(
                {
                    "counterparty": rec.invoice.counterparty_name,
                    "doc_ref": rec.invoice.doc_id,
                    "text": (
                        f"Buongiorno {contact}, un veloce promemoria di cortesia per la fattura "
                        f"{rec.invoice.doc_id} di {fmt_eur(rec.residual_amount)}. "
                        f"Ci faccia sapere se serve copia del documento. Grazie mille! — {comp.name}"
                    ),
                }
            )

    # 2. Bozze Contestazione Fornitori (TRIG-REC-07)
    for blk in report.sepa_blocked:
        cp = _find_cp(blk["supplier"], dataset.counterparties)
        to_pec = (cp.pec if cp and cp.pec else "amministrazione@pec.fornitore-demo.it")
        subj = f"PEC: Contestazione Fattura {blk['doc_id']} — Differenza importo vs Ordine {blk['order_ref']}"
        body = (
            f"Spett.le {blk['supplier']},\n\n"
            f"In fase di controllo amministrativo sulla **Fattura n. {blk['doc_id']}**, abbiamo riscontrato "
            f"una discrepanza rispetto all'ordine confermato **{blk['order_ref']}**:\n"
            f"- **Importo pattuito su ordine**: {fmt_eur(parse_decimal(blk.get('ordered_amount') or 0))}\n"
            f"- **Importo fatturato**: {fmt_eur(parse_decimal(blk['invoiced_amount']))}\n"
            f"- **Differenza non pattuita**: **+{fmt_eur(parse_decimal(blk['discrepancy']))}**\n\n"
            f"La fattura è stata momentaneamente **esclusa dalla distinta bonifici SEPA**.\n"
            f"Vi chiediamo di emettere regolare **Nota di Credito** a storno della differenza per poter "
            f"procedere immediatamente alla liquidazione.\n\n"
            f"Distinti saluti,\n{signature}\n"
        )
        p = _write_safe_draft_eml(
            drafts_dir / f"Bozza_PEC_Contestazione_{_slug(blk['supplier'])}_{_slug(blk['doc_id'])}.eml",
            from_pec,
            to_pec,
            subj,
            body,
        )
        generated_drafts.append(
            {
                "type": "pec_contestazione_fornitore",
                "counterparty": blk["supplier"],
                "doc_ref": blk["doc_id"],
                "file": str(p),
                "url_3016": _url_3016_file(str(p)),
            }
        )

    # 3. Distinta SEPA XML pain.001.001.03 (solo fatture approvate con IBAN valido)
    sepa_result: Optional[Dict[str, Any]] = None
    valid_sepa_txs = [s for s in report.sepa_approved if s.get("iban_valid")]
    if valid_sepa_txs and comp.iban:
        sepa_path = out_dir / "Distinta_SEPA_Fornitori_Approvati.xml"
        payload = {
            "debtor_name": comp.name,
            "debtor_iban": comp.iban,
            "debtor_bic": comp.bic or "UNCRITM1XXX",
            "transactions": [
                {
                    "creditor_name": s["supplier"],
                    "creditor_iban": s["iban"],
                    "creditor_bic": s.get("bic") or "UNCRITM1XXX",
                    "amount": s["amount"],
                    "remittance_info": f"Saldo Fattura Fornitore {s['doc_id']} - {comp.name}",
                    "end_to_end_id": f"FATT-{re.sub(r'[^A-Za-z0-9]', '-', s['doc_id'])}",
                }
                for s in valid_sepa_txs
            ],
        }
        sepa_validators.generate_sepa_pain001(payload, out_xml_path=str(sepa_path))
        insp = sepa_validators.inspect_sepa_pain001(str(sepa_path))
        quad = insp.get("quadratura") or {}
        sepa_result = {
            "file": str(sepa_path),
            "nb_txs": quad.get("calculated_nb_of_txs") or insp.get("transactions_count") or len(valid_sepa_txs),
            "ctrl_sum": quad.get("calculated_ctrl_sum") or sum(s["amount"] for s in valid_sepa_txs),
            "valid": bool(quad.get("all_checks_passed", False)),
            "url_3016": _url_3016_file(str(sepa_path), "&view=sepa"),
        }

    # 4. Promemoria ToDo / Google Keep (TRIG-REC-02 e TRIG-REC-05)
    for t in report.triggers:
        if t.trigger_id == "TRIG-REC-02":
            todo_suggestions.append(
                {
                    "title": f"Emettere fattura {t.counterparty} ({t.doc_ref} — {fmt_eur(t.amount)})",
                    "due_date": report.reference_date.isoformat(),
                    "priority": "high",
                    "source_trigger": t.trigger_id,
                }
            )
        elif t.trigger_id == "TRIG-REC-05" and t.details.get("followup_date"):
            todo_suggestions.append(
                {
                    "title": f"Verificare bonifico promesso da {t.counterparty} ({t.doc_ref} — {fmt_eur(t.amount)})",
                    "due_date": str(t.details["followup_date"]),
                    "priority": "normal",
                    "source_trigger": t.trigger_id,
                }
            )

    synced_todos: List[Dict[str, Any]] = []
    if sync_todo and todo_suggestions:
        try:
            import todo_manager  # type: ignore

            for item in todo_suggestions:
                res = todo_manager.add_todo_item(
                    title=item["title"],
                    due_date=item["due_date"],
                    priority=item["priority"],
                    source="reconciliation_engine",
                )
                synced_todos.append(res)
        except Exception as exc:
            synced_todos.append({"ok": False, "error": str(exc)})

    # 5. Link Minibrowser :3016
    links_3016: Dict[str, str] = {}
    meta = report.source_metadata or {}
    if meta.get("primary_excel"):
        links_3016["excel_grid"] = _url_3016_file(meta["primary_excel"])
    if meta.get("gsheet_id"):
        links_3016["google_sheets_grid"] = _url_3016_gsheet(meta["gsheet_id"])
    if meta.get("bank_csv") and meta.get("primary_excel"):
        links_3016["split_view_banca_excel"] = _url_3016_split(meta["bank_csv"], meta["primary_excel"])
    if meta.get("fatturapa_folder"):
        fdir = Path(meta["fatturapa_folder"])
        if fdir.is_dir():
            p7m_files = sorted(fdir.glob("*.xml.p7m"))
            if p7m_files:
                links_3016["fatturapa_p7m"] = _url_3016_file(str(p7m_files[0]))
                if meta.get("bank_csv"):
                    links_3016["split_view_banca_xml"] = _url_3016_split(meta["bank_csv"], str(p7m_files[0]))
            else:
                xml_files = sorted(fdir.glob("*.xml"))
                if xml_files:
                    links_3016["fatturapa_xml"] = _url_3016_file(str(xml_files[0]))
                    if meta.get("bank_csv"):
                        links_3016["split_view_banca_xml"] = _url_3016_split(meta["bank_csv"], str(xml_files[0]))
    if sepa_result:
        links_3016["sepa_viewer"] = sepa_result["url_3016"]

    # 6. Salva Report Markdown & JSON in out_dir
    out_bundle = {
        "out_dir": str(out_dir),
        "drafts": generated_drafts,
        "whatsapp_boxes": whatsapp_boxes,
        "sepa": sepa_result,
        "todo_suggestions": todo_suggestions,
        "synced_todos": synced_todos,
        "links_3016": links_3016,
    }
    md_text = render_markdown_report(report, out_bundle)
    md_path = out_dir / f"Report_Riconciliazione_{report.profile_name}.md"
    json_path = out_dir / f"Report_Riconciliazione_{report.profile_name}.json"
    md_path.write_text(md_text, encoding="utf-8")
    json_path.write_text(
        json.dumps({"report": report.to_dict(), "outputs": out_bundle}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    out_bundle["report_md"] = str(md_path)
    out_bundle["report_json"] = str(json_path)
    return out_bundle


def render_markdown_report(report: ReconciliationReport, outputs: Dict[str, Any]) -> str:
    """Genera il Report Direzionale + Audit a 2 Sezioni con link cliccabili :3016."""
    lines: List[str] = []
    crit_triggers = [t for t in report.triggers if t.severity in ("CRITICO", "ALTO")]

    if crit_triggers:
        lines.append("> [!IMPORTANT]")
        lines.append(f"> ### 🚨 ALLARMI PRIORITARI ATTIVI ({len(crit_triggers)} critici / {len(report.triggers)} totali)")
        for t in crit_triggers:
            lines.append(f"> - **`{t.trigger_id}` — {t.title}** (`{t.counterparty}`, `{t.doc_ref}`, **{fmt_eur(t.amount)}**): {t.summary}")
            lines.append(f">   👉 *{t.action_required}*")
        lines.append("")

    lines.append(f"# 📊 Report Riconciliazione & Scadenziario — {report.company.name}")
    lines.append(
        f"> **Profilo Sorgente**: `{report.profile_name}` | **Data Riferimento**: `{report.reference_date.isoformat()}` | "
        f"**Trigger Rilevati**: `{len(report.triggers)}`"
    )
    lines.append("")

    lines.append("## 🟢 Sezione 1 — Sintesi Direzionale & Casi Rilevati")
    lines.append("")
    lines.append("| Trigger | Severità | Controparte | Rif. | Importo | Azione Operativa |")
    lines.append("| :--- | :---: | :--- | :--- | ---: | :--- |")
    for t in report.triggers:
        lines.append(
            f"| `{t.trigger_id}` | **{t.severity}** | {t.counterparty} | `{t.doc_ref}` | **{fmt_eur(t.amount)}** | {t.action_required} |"
        )
    lines.append("")

    # Cashflow
    lines.append("### 💶 Previsione Cashflow (7 / 15 / 30 Giorni)")
    lines.append("")
    lines.append("| Orizzonte | Entrate Attese | Uscite Fornitori (SEPA) | Scadenze Fisse | Saldo Netto | Esito |")
    lines.append("| :---: | ---: | ---: | ---: | ---: | :---: |")
    for key in ("7gg", "15gg", "30gg"):
        cf = report.cashflow.get(key)
        if not cf:
            continue
        lines.append(
            f"| **{key}** | {fmt_eur(cf.expected_inflows)} | -{fmt_eur(cf.expected_outflows_suppliers)} | "
            f"-{fmt_eur(cf.expected_outflows_fixed)} | **{fmt_eur(cf.net_cashflow)}** | `{cf.status}` |"
        )
    lines.append("")

    # SEPA
    sepa = outputs.get("sepa")
    lines.append("### 🏦 Ciclo Passivo & Distinta SEPA `pain.001.001.03`")
    if sepa:
        lines.append(
            f"- **Approvati in Distinta SEPA**: `{sepa['nb_txs']}` bonifici regolari per **{fmt_eur(parse_decimal(sepa['ctrl_sum']))}** (IBAN verificati CIN+Mod97)."
        )
    if report.sepa_blocked:
        for b in report.sepa_blocked:
            lines.append(
                f"- **ESCLUSO da SEPA**: `{b['supplier']}` (`{b['doc_id']}`, {fmt_eur(parse_decimal(b['invoiced_amount']))}) — {b['reason']}"
            )
    lines.append("")

    # Promemoria ToDo/Keep
    todos = outputs.get("todo_suggestions") or []
    if todos:
        lines.append("### 📌 Promemoria Google Keep / ToDo Predisposti")
        for td in todos:
            lines.append(f"- `{td['due_date']}` — {td['title']} *(da `{td['source_trigger']}`)*")
        lines.append("")

    # Sezione 2: Link :3016 & Safe Drafts
    lines.append("## 🔵 Sezione 2 — Audit, Bozze Sicure (`X-Unsent: 1`) & Link Minibrowser `:3016`")
    lines.append("")
    links = outputs.get("links_3016") or {}
    if links.get("excel_grid"):
        lines.append(f"- 👉 **[Visualizza ed Edita Registro Excel in Excel Grid]({links['excel_grid']})**")
    if links.get("google_sheets_grid"):
        lines.append(f"- 👉 **[Apri su Google Sheets Cloud Grid]({links['google_sheets_grid']})**")
    if links.get("split_view_banca_excel"):
        lines.append(f"- 👉 **[Confronto Split-View: Estratto Conto CSV vs Registro Excel]({links['split_view_banca_excel']})**")
    if links.get("fatturapa_p7m"):
        lines.append(f"- 👉 **[Visualizza Fattura Elettronica Contestata (.p7m)]({links['fatturapa_p7m']})**")
    elif links.get("fatturapa_xml"):
        lines.append(f"- 👉 **[Visualizza Fattura Elettronica (.xml)]({links['fatturapa_xml']})**")
    if links.get("split_view_banca_xml"):
        xml_label = "FatturaPA .p7m" if links.get("fatturapa_p7m") else "FatturaPA .xml"
        lines.append(f"- 👉 **[Confronto Split-View: Estratto Conto CSV vs {xml_label}]({links['split_view_banca_xml']})**")
    if links.get("sepa_viewer"):
        lines.append(f"- 👉 **[Verifica Distinta Bonifici SEPA (pain.001)]({links['sepa_viewer']})**")

    drafts = outputs.get("drafts") or []
    if drafts:
        lines.append("")
        lines.append("### 📧 Bozze Email/PEC Pronte (Safe Drafts — Nessun Invio Autonomo)")
        for d in drafts:
            fname = Path(d["file"]).name
            lines.append(f"- 👉 **[Visualizza Bozza Email {fname}]({d['url_3016']})** *({d['counterparty']} — `{d['doc_ref']}`)*")

    lines.append("")
    return "\n".join(lines)
