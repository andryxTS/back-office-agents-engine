#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Motore deterministico di riconciliazione 3-way (Decimal), cashflow e trigger TRIG-REC-01..07."""

from __future__ import annotations

import datetime
import itertools
import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import (
    CashflowSummary,
    CommLog,
    Counterparty,
    Invoice,
    InvoiceReconciliation,
    Order,
    Payment,
    ReconciliationDataset,
    ReconciliationReport,
    TriggerItem,
    ZERO,
    dec_to_float,
    fmt_eur,
    normalize_name,
    parse_decimal,
    q2,
)

TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import sepa_validators  # noqa: E402

DEFAULT_RULES: Dict[str, Any] = {
    "tolerance_eur": 2.00,
    "unbilled_order_days": 10,
    "vip_grace_days": 15,
    "mora_after_days": 30,
    "mora_pct": 2.0,
    "grave_overdue_days": 60,
    "cooldown_days": 7,
    "supplier_price_tolerance_eur": 5.00,
    "cashflow_horizons_days": [7, 15, 30],
}


def load_rules(rules_path: Optional[Path] = None) -> Dict[str, Any]:
    rules = dict(DEFAULT_RULES)
    if rules_path and Path(rules_path).is_file():
        raw = json.loads(Path(rules_path).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            src = raw.get("rules") if isinstance(raw.get("rules"), dict) else raw
            rules.update(src)
    return rules


def _names_match(name_a: str, name_b: str) -> bool:
    na = normalize_name(name_a)
    nb = normalize_name(name_b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    ta = set(t for t in na.split() if len(t) >= 3)
    tb = set(t for t in nb.split() if len(t) >= 3)
    if not ta or not tb:
        return False
    overlap = len(ta.intersection(tb))
    return overlap >= min(2, len(ta), len(tb)) and (overlap / min(len(ta), len(tb))) >= 0.6


def _doc_id_in_text(doc_id: str, text: str) -> bool:
    if not doc_id or not text:
        return False
    t_low = text.lower()
    d_low = doc_id.lower().strip()
    if d_low in t_low:
        return True
    # Variante senza prefisso FT-/FP- (es. "2026/108" o "108/2026")
    stripped = re.sub(r"^(?:ft|fp|fatt)[-_\s]*", "", d_low)
    if stripped and len(stripped) >= 5 and stripped in t_low:
        return True
    parts = re.split(r"[/\-]", stripped)
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        rev = f"{parts[1]}/{parts[0]}"
        if rev in t_low:
            return True
    return False


def _find_counterparty(name: str, counterparties: List[Counterparty]) -> Optional[Counterparty]:
    for cp in counterparties:
        if _names_match(name, cp.name):
            return cp
    return None


def _payment_matches_counterparty(payment: Payment, counterparty_name: str) -> bool:
    if payment.counterparty_hint and _names_match(payment.counterparty_hint, counterparty_name):
        return True
    return _names_match(payment.description, counterparty_name)


def reconcile_dataset(
    dataset: ReconciliationDataset,
    rules: Optional[Dict[str, Any]] = None,
    reference_date: Optional[datetime.date] = None,
) -> ReconciliationReport:
    """Esegue il motore completo di riconciliazione 3-way, cashflow e trigger TRIG-REC-01..07."""
    cfg = dict(DEFAULT_RULES)
    if rules:
        cfg.update(rules)

    ref_date = reference_date or datetime.date.today()
    tol = parse_decimal(cfg["tolerance_eur"])
    unbilled_days = int(cfg["unbilled_order_days"])
    vip_grace = int(cfg["vip_grace_days"])
    mora_after = int(cfg["mora_after_days"])
    mora_pct = parse_decimal(cfg["mora_pct"])
    grave_days = int(cfg["grave_overdue_days"])
    cooldown_days = int(cfg["cooldown_days"])
    supp_tol = parse_decimal(cfg["supplier_price_tolerance_eur"])
    horizons = [int(h) for h in cfg.get("cashflow_horizons_days", [7, 15, 30])]

    triggers: List[TriggerItem] = []

    active_invs = [inv for inv in dataset.invoices if inv.direction == "attiva"]
    passive_invs = [inv for inv in dataset.invoices if inv.direction == "passiva"]
    inflow_payments = [p for p in dataset.payments if p.direction == "entrata"]

    orders_by_id: Dict[str, Order] = {o.order_id.upper(): o for o in dataset.orders}
    invoiced_order_ids: Set[str] = {
        inv.order_ref.upper() for inv in active_invs if inv.order_ref
    }

    # ------------------------------------------------------------------
    # 1. MATCH 1-A-1 PAGAMENTI IN ENTRATA -> FATTURE ATTIVE
    # ------------------------------------------------------------------
    matched_by_invoice: Dict[str, List[Payment]] = {inv.doc_id: [] for inv in active_invs}
    used_payment_ids: Set[str] = set()

    # Pass A: match esplicito per doc_id nella causale
    for pay in inflow_payments:
        for inv in active_invs:
            if _doc_id_in_text(inv.doc_id, pay.description):
                matched_by_invoice[inv.doc_id].append(pay)
                used_payment_ids.add(pay.payment_id)
                break

    # Pass B: match per controparte + importo esatto (o acconto esplicito)
    for pay in inflow_payments:
        if pay.payment_id in used_payment_ids:
            continue
        desc_low = pay.description.lower()
        is_deposit_hint = any(k in desc_low for k in ("acconto", "anticipo", "parziale", "rata"))

        # Prima tenta match importo esatto su fatture ancora non coperte
        exact_candidates = [
            inv
            for inv in active_invs
            if _payment_matches_counterparty(pay, inv.counterparty_name)
            and abs(
                (inv.amount_gross - sum((p.amount for p in matched_by_invoice[inv.doc_id]), ZERO))
                - pay.amount
            )
            <= tol
        ]
        if len(exact_candidates) == 1:
            matched_by_invoice[exact_candidates[0].doc_id].append(pay)
            used_payment_ids.add(pay.payment_id)
            continue

        # Se esplicitamente acconto/parziale e c'è 1 fattura aperta dello stesso cliente con totale > importo
        if is_deposit_hint:
            dep_candidates = [
                inv
                for inv in active_invs
                if _payment_matches_counterparty(pay, inv.counterparty_name)
                and inv.amount_gross > pay.amount
                and (inv.amount_gross - sum((p.amount for p in matched_by_invoice[inv.doc_id]), ZERO)) >= pay.amount
            ]
            if len(dep_candidates) == 1:
                matched_by_invoice[dep_candidates[0].doc_id].append(pay)
                used_payment_ids.add(pay.payment_id)

    # ------------------------------------------------------------------
    # 2. BONIFICI CUMULATIVI (SUBSET-SUM PER CLIENTE — TRIG-REC-04)
    # ------------------------------------------------------------------
    cumulative_proposals: List[Dict[str, Any]] = []
    cumulative_invoice_ids: Set[str] = set()
    orphan_payments: List[Payment] = []

    for pay in inflow_payments:
        if pay.payment_id in used_payment_ids:
            continue
        open_for_client = [
            inv
            for inv in active_invs
            if inv.doc_id not in cumulative_invoice_ids
            and _payment_matches_counterparty(pay, inv.counterparty_name)
            and (inv.amount_gross - sum((p.amount for p in matched_by_invoice[inv.doc_id]), ZERO)) > tol
            and inv.declared_status != "pagata"
        ]
        found_combo: Optional[Tuple[Invoice, ...]] = None
        for k in range(2, min(5, len(open_for_client) + 1)):
            for combo in itertools.combinations(open_for_client, k):
                combo_sum = sum(
                    (c.amount_gross - sum((p.amount for p in matched_by_invoice[c.doc_id]), ZERO) for c in combo),
                    ZERO,
                )
                if abs(combo_sum - pay.amount) <= tol:
                    found_combo = combo
                    break
            if found_combo is not None:
                break

        if found_combo is not None:
            used_payment_ids.add(pay.payment_id)
            doc_ids = [c.doc_id for c in found_combo]
            for d_id in doc_ids:
                cumulative_invoice_ids.add(d_id)
            cp_name = found_combo[0].counterparty_name
            proposal = {
                "payment": pay.to_dict(),
                "counterparty": cp_name,
                "matched_invoices": [
                    {"doc_id": c.doc_id, "amount_gross": dec_to_float(c.amount_gross)}
                    for c in found_combo
                ],
                "total_matched": dec_to_float(pay.amount),
            }
            cumulative_proposals.append(proposal)
            triggers.append(
                TriggerItem(
                    trigger_id="TRIG-REC-04",
                    severity="MEDIO",
                    title="Bonifico Cumulativo Riconosciuto (Causale Generica)",
                    counterparty=cp_name,
                    doc_ref=" + ".join(doc_ids),
                    amount=pay.amount,
                    summary=(
                        f"Bonifico del {pay.value_date.isoformat() if pay.value_date else 'N/D'} "
                        f"di {fmt_eur(pay.amount)} ('{pay.description}') corrisponde esattamente "
                        f"alla somma di {' + '.join(doc_ids)}."
                    ),
                    action_required=(
                        "Confermare la riconciliazione combinata in Split-View :3016 "
                        "e marcare le fatture come Pagate."
                    ),
                    details=proposal,
                )
            )
        else:
            orphan_payments.append(pay)

    # ------------------------------------------------------------------
    # 3. VALUTAZIONE FATTURE ATTIVE (TRIG-REC-01, TRIG-REC-03, TRIG-REC-05)
    # ------------------------------------------------------------------
    active_results: List[InvoiceReconciliation] = []
    grave_overdue_clients: Dict[str, List[InvoiceReconciliation]] = {}

    for inv in active_invs:
        matched_pays = matched_by_invoice[inv.doc_id]
        paid_amt = q2(sum((p.amount for p in matched_pays), ZERO))
        residual = q2(max(ZERO, inv.amount_gross - paid_amt))
        days_over = (ref_date - inv.due_date).days if inv.due_date else 0
        cp = _find_counterparty(inv.counterparty_name, dataset.counterparties)
        inv_triggers: List[str] = []

        # Caso A: già pagata correttamente
        if inv.declared_status == "pagata":
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt if paid_amt > ZERO else inv.amount_gross,
                    residual_amount=ZERO,
                    matched_payments=matched_pays,
                    computed_status="PAGATA",
                    days_overdue=0,
                    escalation_action="NESSUNA",
                    mora_amount=ZERO,
                    total_due=ZERO,
                    reason="Fattura saldata e regolarmente chiusa.",
                )
            )
            continue

        # Caso B: Falso insoluto (TRIG-REC-01)
        if paid_amt >= (inv.amount_gross - tol):
            inv_triggers.append("TRIG-REC-01")
            last_pay = matched_pays[-1]
            triggers.append(
                TriggerItem(
                    trigger_id="TRIG-REC-01",
                    severity="ALTO",
                    title="Falso Insoluto Intercettato — Sollecito BLOCCATO",
                    counterparty=inv.counterparty_name,
                    doc_ref=inv.doc_id,
                    amount=inv.amount_gross,
                    summary=(
                        f"La fattura {inv.doc_id} ({fmt_eur(inv.amount_gross)}) risulta ancora "
                        f"'{inv.declared_status}' sul registro, ma il bonifico di {fmt_eur(paid_amt)} "
                        f"è arrivato in banca il {last_pay.value_date.isoformat() if last_pay.value_date else 'N/D'}."
                    ),
                    action_required=(
                        f"Nessun sollecito inviato. Aggiornare lo stato di {inv.doc_id} a 'Pagata' "
                        f"(es. tramite comando apply-match o modifica diretta in :3016)."
                    ),
                    details={
                        "doc_id": inv.doc_id,
                        "payment_id": last_pay.payment_id,
                        "value_date": last_pay.value_date.isoformat() if last_pay.value_date else None,
                        "paid_amount": dec_to_float(paid_amt),
                        "suggested_status": "Pagata",
                    },
                )
            )
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt,
                    residual_amount=ZERO,
                    matched_payments=matched_pays,
                    computed_status="PAGATA_IN_BANCA_DA_AGGIORNARE",
                    days_overdue=max(0, days_over),
                    escalation_action="BLOCCA_SOLLECITO_AGGIORNA_STATO",
                    mora_amount=ZERO,
                    total_due=ZERO,
                    reason="Incasso già presente in estratto conto bancario: sollecito bloccato.",
                    triggers=inv_triggers,
                )
            )
            continue

        # Caso C: Coperta da proposta bonifico cumulativo (TRIG-REC-04)
        if inv.doc_id in cumulative_invoice_ids:
            inv_triggers.append("TRIG-REC-04")
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt,
                    residual_amount=residual,
                    matched_payments=matched_pays,
                    computed_status="MATCH_CUMULATIVO_PROPOSTO",
                    days_overdue=max(0, days_over),
                    escalation_action="CONFERMA_MATCH_CUMULATIVO",
                    mora_amount=ZERO,
                    total_due=ZERO,
                    reason="Inclusa in proposta di riconciliazione da bonifico cumulativo.",
                    triggers=inv_triggers,
                )
            )
            continue

        # Caso D: Non ancora scaduta
        if days_over <= 0:
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt,
                    residual_amount=residual,
                    matched_payments=matched_pays,
                    computed_status="IN_SCADENZA",
                    days_overdue=0,
                    escalation_action="NESSUNA",
                    mora_amount=ZERO,
                    total_due=residual,
                    reason=f"In scadenza tra {abs(days_over)} giorni.",
                )
            )
            continue

        # Caso E: Scaduta con residuo aperto — verifica Promesse & Cooldown (TRIG-REC-05)
        rel_comms = [
            c
            for c in dataset.comm_logs
            if (c.doc_ref and c.doc_ref.upper() == inv.doc_id.upper())
            or _names_match(c.counterparty_name, inv.counterparty_name)
        ]
        active_promise: Optional[CommLog] = None
        recent_outbound: Optional[CommLog] = None
        for c in rel_comms:
            if c.promise_date and c.promise_date >= (ref_date - datetime.timedelta(days=1)):
                if active_promise is None or c.promise_date > active_promise.promise_date:  # type: ignore
                    active_promise = c
            if c.direction == "outbound" and c.sent_at and (ref_date - c.sent_at).days < cooldown_days:
                if recent_outbound is None or c.sent_at > recent_outbound.sent_at:  # type: ignore
                    recent_outbound = c

        if active_promise is not None:
            inv_triggers.append("TRIG-REC-05")
            followup_date = active_promise.promise_date + datetime.timedelta(days=1)  # type: ignore
            triggers.append(
                TriggerItem(
                    trigger_id="TRIG-REC-05",
                    severity="INFO",
                    title="Sollecito Sospeso — Promessa di Pagamento Attiva",
                    counterparty=inv.counterparty_name,
                    doc_ref=inv.doc_id,
                    amount=residual,
                    summary=(
                        f"Fattura {inv.doc_id} ({fmt_eur(residual)}, scaduta da {days_over}gg): "
                        f"il cliente ha confermato pagamento entro il {active_promise.promise_date.isoformat()}."
                    ),
                    action_required=(
                        f"Sollecito sospeso per preservare la relazione. "
                        f"Impostato promemoria Google Keep di verifica accredito per il {followup_date.isoformat()}."
                    ),
                    details={
                        "doc_id": inv.doc_id,
                        "promise_date": active_promise.promise_date.isoformat(),
                        "followup_date": followup_date.isoformat(),
                        "comm_source": active_promise.source_ref,
                    },
                )
            )
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt,
                    residual_amount=residual,
                    matched_payments=matched_pays,
                    computed_status="SOSPESA_PROMESSA_PAGAMENTO",
                    days_overdue=days_over,
                    escalation_action="PROMEMORIA_KEEP_VERIFICA",
                    mora_amount=ZERO,
                    total_due=residual,
                    reason=f"Promessa di pagamento attiva fino al {active_promise.promise_date.isoformat()}.",
                    triggers=inv_triggers,
                )
            )
            continue

        if recent_outbound is not None:
            inv_triggers.append("TRIG-REC-05")
            days_since = (ref_date - recent_outbound.sent_at).days  # type: ignore
            triggers.append(
                TriggerItem(
                    trigger_id="TRIG-REC-05",
                    severity="INFO",
                    title="Sollecito Sospeso — Cooldown Attivo",
                    counterparty=inv.counterparty_name,
                    doc_ref=inv.doc_id,
                    amount=residual,
                    summary=(
                        f"Fattura {inv.doc_id} ({fmt_eur(residual)}): ultimo sollecito inviato "
                        f"{days_since} giorni fa (< soglia cooldown {cooldown_days}gg)."
                    ),
                    action_required="Attendere la scadenza del periodo di cooldown prima di un nuovo sollecito.",
                    details={"doc_id": inv.doc_id, "days_since_last": days_since},
                )
            )
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt,
                    residual_amount=residual,
                    matched_payments=matched_pays,
                    computed_status="SOSPESA_COOLDOWN",
                    days_overdue=days_over,
                    escalation_action="ATTENDI_COOLDOWN",
                    mora_amount=ZERO,
                    total_due=residual,
                    reason=f"Già sollecitata {days_since}gg fa.",
                    triggers=inv_triggers,
                )
            )
            continue

        # Caso F: Pagamento Parziale / Acconto (TRIG-REC-03)
        if paid_amt > ZERO:
            inv_triggers.append("TRIG-REC-03")
            triggers.append(
                TriggerItem(
                    trigger_id="TRIG-REC-03",
                    severity="MEDIO",
                    title="Pagamento Parziale / Acconto — Sollecito sul Solo Residuo",
                    counterparty=inv.counterparty_name,
                    doc_ref=inv.doc_id,
                    amount=residual,
                    summary=(
                        f"Su {inv.doc_id} (totale {fmt_eur(inv.amount_gross)}) risulta incassato "
                        f"un acconto di {fmt_eur(paid_amt)}. Residuo scaduto da {days_over}gg: {fmt_eur(residual)}."
                    ),
                    action_required=(
                        f"Inviare la bozza email pronta ringraziando per l'acconto e richiedendo "
                        f"esclusivamente il saldo residuo di {fmt_eur(residual)}."
                    ),
                    details={
                        "doc_id": inv.doc_id,
                        "invoice_total": dec_to_float(inv.amount_gross),
                        "paid_amount": dec_to_float(paid_amt),
                        "residual_amount": dec_to_float(residual),
                        "days_overdue": days_over,
                    },
                )
            )
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=paid_amt,
                    residual_amount=residual,
                    matched_payments=matched_pays,
                    computed_status="PARZIALE_SCADUTA",
                    days_overdue=days_over,
                    escalation_action="SOLLECITO_RESIDUO_ACCONTO",
                    mora_amount=ZERO,
                    total_due=residual,
                    reason=f"Acconto {fmt_eur(paid_amt)} incassato; residuo {fmt_eur(residual)} scaduto da {days_over}gg.",
                    triggers=inv_triggers,
                )
            )
            continue

        # Caso G: Insoluto Standard / VIP / Grave
        tier = cp.class_tier if cp else "STANDARD"
        if days_over > grave_days:
            mora = ZERO
            rec_item = InvoiceReconciliation(
                invoice=inv,
                paid_amount=ZERO,
                residual_amount=residual,
                matched_payments=[],
                computed_status="INSOLUTO_GRAVE",
                days_overdue=days_over,
                escalation_action="PEC_DIFFIDA",
                mora_amount=mora,
                total_due=residual,
                reason=f"Insoluto grave ({days_over}gg > {grave_days}gg): diffida PEC e blocco nuovi ordini.",
                triggers=inv_triggers,
            )
            active_results.append(rec_item)
            grave_overdue_clients.setdefault(normalize_name(inv.counterparty_name), []).append(rec_item)
        elif tier == "VIP" and days_over <= vip_grace:
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=ZERO,
                    residual_amount=residual,
                    matched_payments=[],
                    computed_status="SCADUTA_VIP_FRANCHIGIA",
                    days_overdue=days_over,
                    escalation_action="WHATSAPP_CORTESE",
                    mora_amount=ZERO,
                    total_due=residual,
                    reason=f"Cliente VIP in franchigia ({days_over}gg <= {vip_grace}gg): promemoria cortese WhatsApp.",
                    triggers=inv_triggers,
                )
            )
        else:
            mora = q2(residual * mora_pct / Decimal("100")) if days_over > mora_after else ZERO
            active_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=ZERO,
                    residual_amount=residual,
                    matched_payments=[],
                    computed_status="SCADUTA_STANDARD",
                    days_overdue=days_over,
                    escalation_action="EMAIL_FORMALE",
                    mora_amount=mora,
                    total_due=q2(residual + mora),
                    reason=(
                        f"Scaduta da {days_over}gg"
                        + (f" (+mora {mora_pct}% D.Lgs 231/02 = {fmt_eur(mora)})" if mora > ZERO else "")
                    ),
                    triggers=inv_triggers,
                )
            )

    # ------------------------------------------------------------------
    # 4. INCROCIO ORDINI ATTIVI (TRIG-REC-02 & TRIG-REC-06)
    # ------------------------------------------------------------------
    unbilled_orders: List[Dict[str, Any]] = []
    blocked_new_orders: List[Dict[str, Any]] = []

    for order in dataset.orders:
        if order.direction != "attivo" or order.status == "annullato":
            continue

        # TRIG-REC-02: Ordine completato/consegnato mai fatturato
        if order.status == "completato" and not order.invoice_ref and order.order_id.upper() not in invoiced_order_ids:
            base_dt = order.delivery_date or order.order_date
            days_unbilled = (ref_date - base_dt).days if base_dt else 0
            if days_unbilled > unbilled_days:
                item = {
                    "order": order.to_dict(),
                    "days_since_delivery": days_unbilled,
                }
                unbilled_orders.append(item)
                triggers.append(
                    TriggerItem(
                        trigger_id="TRIG-REC-02",
                        severity="CRITICO",
                        title="Ordine Consegnato MAI Fatturato (Fatturazione Dimenticata)",
                        counterparty=order.counterparty_name,
                        doc_ref=order.order_id,
                        amount=order.amount_gross,
                        summary=(
                            f"L'ordine {order.order_id} ({order.counterparty_name}, {fmt_eur(order.amount_gross)}) "
                            f"risulta consegnato/completato da {days_unbilled} giorni ma non ha alcuna fattura collegata."
                        ),
                        action_required=(
                            f"Emettere subito fattura per {fmt_eur(order.amount_gross)} "
                            f"(promemoria urgente predisposto per Google Keep)."
                        ),
                        details=item,
                    )
                )

        # TRIG-REC-06: Nuovo ordine aperto da cliente con insoluti gravi (>60gg)
        if order.status in ("aperto", "in_lavorazione"):
            norm_cp = normalize_name(order.counterparty_name)
            grave_list = grave_overdue_clients.get(norm_cp) or []
            if grave_list:
                overdue_total = q2(sum((g.residual_amount for g in grave_list), ZERO))
                max_days = max(g.days_overdue for g in grave_list)
                overdue_docs = [g.invoice.doc_id for g in grave_list]
                blk = {
                    "order": order.to_dict(),
                    "overdue_docs": overdue_docs,
                    "overdue_total": dec_to_float(overdue_total),
                    "max_days_overdue": max_days,
                }
                blocked_new_orders.append(blk)
                triggers.append(
                    TriggerItem(
                        trigger_id="TRIG-REC-06",
                        severity="CRITICO",
                        title="Nuovo Ordine da Cliente Moroso — BLOCCO EVASIONE",
                        counterparty=order.counterparty_name,
                        doc_ref=f"{order.order_id} (insoluto {', '.join(overdue_docs)})",
                        amount=order.amount_gross,
                        summary=(
                            f"Nuovo ordine {order.order_id} ({fmt_eur(order.amount_gross)}) inserito da "
                            f"{order.counterparty_name}, che ha però un insoluto grave di {fmt_eur(overdue_total)} "
                            f"scaduto da {max_days} giorni ({', '.join(overdue_docs)})."
                        ),
                        action_required=(
                            "Sospendere spedizione/avvio lavori. Inviare la bozza PEC di diffida "
                            "e richiedere rientro insoluto + 100% anticipato sul nuovo ordine."
                        ),
                        details=blk,
                    )
                )

    # ------------------------------------------------------------------
    # 5. CICLO PASSIVO FORNITORI, CONTROLLO ORDINI & SEPA (TRIG-REC-07)
    # ------------------------------------------------------------------
    passive_results: List[InvoiceReconciliation] = []
    sepa_approved: List[Dict[str, Any]] = []
    sepa_blocked: List[Dict[str, Any]] = []

    for inv in passive_invs:
        if inv.declared_status == "pagata":
            passive_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=inv.amount_gross,
                    residual_amount=ZERO,
                    computed_status="PAGATA",
                    days_overdue=0,
                    escalation_action="NESSUNA",
                    reason="Fattura fornitore già liquidata.",
                )
            )
            continue

        cp = _find_counterparty(inv.counterparty_name, dataset.counterparties)
        iban = inv.iban or (cp.iban if cp else "")
        bic = inv.bic or (cp.bic if cp else "UNCRITM1XXX")
        linked_order = orders_by_id.get(inv.order_ref.upper()) if inv.order_ref else None
        discrepancy = ZERO
        blocked_reason = ""

        if linked_order is not None:
            diff = q2(inv.amount_gross - linked_order.amount_gross)
            if diff > supp_tol:
                discrepancy = diff
                blocked_reason = (
                    f"Importo fatturato ({fmt_eur(inv.amount_gross)}) superiore all'ordine "
                    f"{linked_order.order_id} ({fmt_eur(linked_order.amount_gross)}) di +{fmt_eur(diff)}."
                )
        elif inv.declared_status == "contestata":
            blocked_reason = "Fattura marcata come contestata sul registro."

        if blocked_reason:
            sepa_blocked.append(
                {
                    "doc_id": inv.doc_id,
                    "supplier": inv.counterparty_name,
                    "order_ref": inv.order_ref,
                    "invoiced_amount": dec_to_float(inv.amount_gross),
                    "ordered_amount": dec_to_float(linked_order.amount_gross) if linked_order else None,
                    "discrepancy": dec_to_float(discrepancy),
                    "reason": blocked_reason,
                    "source_ref": inv.source_ref,
                }
            )
            triggers.append(
                TriggerItem(
                    trigger_id="TRIG-REC-07",
                    severity="CRITICO",
                    title="Fattura Fornitore Anomala — ESCLUSA da Distinta SEPA",
                    counterparty=inv.counterparty_name,
                    doc_ref=inv.doc_id,
                    amount=inv.amount_gross,
                    summary=blocked_reason,
                    action_required=(
                        "Esclusa automaticamente dalla distinta SEPA pain.001. "
                        "Inviare la bozza PEC di contestazione con richiesta Nota di Credito."
                    ),
                    details={
                        "doc_id": inv.doc_id,
                        "order_ref": inv.order_ref,
                        "invoiced_amount": dec_to_float(inv.amount_gross),
                        "ordered_amount": dec_to_float(linked_order.amount_gross) if linked_order else None,
                        "discrepancy": dec_to_float(discrepancy),
                        "source_ref": inv.source_ref,
                    },
                )
            )
            passive_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=ZERO,
                    residual_amount=inv.amount_gross,
                    computed_status="BLOCCATA_CONTESTAZIONE",
                    days_overdue=max(0, (ref_date - inv.due_date).days) if inv.due_date else 0,
                    escalation_action="PEC_CONTESTAZIONE_FORNITORE",
                    total_due=inv.amount_gross,
                    reason=blocked_reason,
                    triggers=["TRIG-REC-07"],
                )
            )
        else:
            iban_check = sepa_validators.validate_iban(iban) if iban else {"valid": False, "error": "IBAN mancante"}
            sepa_approved.append(
                {
                    "doc_id": inv.doc_id,
                    "supplier": inv.counterparty_name,
                    "due_date": inv.due_date.isoformat() if inv.due_date else None,
                    "amount": dec_to_float(inv.amount_gross),
                    "iban": iban_check.get("iban_normalized") or iban,
                    "bic": bic,
                    "iban_valid": bool(iban_check.get("valid")),
                    "iban_error": iban_check.get("error"),
                }
            )
            passive_results.append(
                InvoiceReconciliation(
                    invoice=inv,
                    paid_amount=ZERO,
                    residual_amount=inv.amount_gross,
                    computed_status="APPROVATA_SEPA",
                    days_overdue=max(0, (ref_date - inv.due_date).days) if inv.due_date else 0,
                    escalation_action="INCLUDI_IN_SEPA",
                    total_due=inv.amount_gross,
                    reason="Conforme all'ordine e pronta per distinta SEPA.",
                )
            )

    # ------------------------------------------------------------------
    # 6. PREVISIONE CASHFLOW (7 / 15 / 30 GIORNI)
    # ------------------------------------------------------------------
    cashflow: Dict[str, CashflowSummary] = {}
    for h_days in horizons:
        cutoff = ref_date + datetime.timedelta(days=h_days)

        inflow_items: List[Dict[str, Any]] = []
        inflow_total = ZERO
        for rec in active_results:
            if rec.computed_status in ("IN_SCADENZA", "SOSPESA_PROMESSA_PAGAMENTO", "PARZIALE_SCADUTA", "SCADUTA_VIP_FRANCHIGIA", "SCADUTA_STANDARD"):
                due = rec.invoice.due_date
                if due and due <= cutoff and rec.residual_amount > ZERO:
                    inflow_total = q2(inflow_total + rec.residual_amount)
                    inflow_items.append(
                        {
                            "doc_id": rec.invoice.doc_id,
                            "counterparty": rec.invoice.counterparty_name,
                            "due_date": due.isoformat(),
                            "amount": dec_to_float(rec.residual_amount),
                            "status": rec.computed_status,
                        }
                    )

        supp_items: List[Dict[str, Any]] = []
        supp_total = ZERO
        for sa in sepa_approved:
            due = datetime.date.fromisoformat(sa["due_date"]) if sa.get("due_date") else ref_date
            if due <= cutoff:
                amt = parse_decimal(sa["amount"])
                supp_total = q2(supp_total + amt)
                supp_items.append(sa)

        fixed_items: List[Dict[str, Any]] = []
        fixed_total = ZERO
        for due_obj in dataset.recurring_dues:
            if due_obj.status == "pagata":
                continue
            if due_obj.due_date and due_obj.due_date <= cutoff:
                fixed_total = q2(fixed_total + due_obj.amount)
                fixed_items.append(due_obj.to_dict())

        net_cf = q2(inflow_total - supp_total - fixed_total)
        cf_status = "POSITIVO" if net_cf >= ZERO else ("ATTENZIONE" if net_cf > Decimal("-1500.00") else "CRITICO")
        cashflow[f"{h_days}gg"] = CashflowSummary(
            horizon_days=h_days,
            expected_inflows=inflow_total,
            expected_outflows_suppliers=supp_total,
            expected_outflows_fixed=fixed_total,
            net_cashflow=net_cf,
            status=cf_status,
            items={
                "inflows": inflow_items,
                "suppliers": supp_items,
                "fixed_dues": fixed_items,
            },
        )

    # Ordina i trigger per trigger_id per determinismo e leggibilità
    triggers.sort(key=lambda t: (t.trigger_id, t.doc_ref))

    sepa_total = q2(sum((parse_decimal(s["amount"]) for s in sepa_approved), ZERO))
    sepa_blocked_total = q2(sum((parse_decimal(s["invoiced_amount"]) for s in sepa_blocked), ZERO))
    unbilled_total = q2(sum((parse_decimal(u["order"]["amount_gross"]) for u in unbilled_orders), ZERO))

    stats = {
        "total_triggers": len(triggers),
        "trigger_ids": sorted({t.trigger_id for t in triggers}),
        "active_invoices_count": len(active_invs),
        "passive_invoices_count": len(passive_invs),
        "payments_count": len(dataset.payments),
        "unbilled_orders_count": len(unbilled_orders),
        "unbilled_orders_total": dec_to_float(unbilled_total),
        "blocked_new_orders_count": len(blocked_new_orders),
        "cumulative_proposals_count": len(cumulative_proposals),
        "orphan_payments_count": len(orphan_payments),
        "sepa_approved_count": len(sepa_approved),
        "sepa_approved_total": dec_to_float(sepa_total),
        "sepa_blocked_count": len(sepa_blocked),
        "sepa_blocked_total": dec_to_float(sepa_blocked_total),
    }

    return ReconciliationReport(
        profile_name=dataset.profile_name,
        company=dataset.company,
        reference_date=ref_date,
        triggers=triggers,
        active_invoices=active_results,
        passive_invoices=passive_results,
        unbilled_orders=unbilled_orders,
        blocked_new_orders=blocked_new_orders,
        cumulative_proposals=cumulative_proposals,
        orphan_payments=orphan_payments,
        sepa_approved=sepa_approved,
        sepa_blocked=sepa_blocked,
        cashflow=cashflow,
        stats=stats,
        source_metadata=dataset.source_metadata,
    )
