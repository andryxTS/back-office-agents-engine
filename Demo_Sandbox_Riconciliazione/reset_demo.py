#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Demo_Sandbox_Riconciliazione/reset_demo.py
------------------------------------------
Reset 1-clic della Demo Multi-Sorgente "Opzione A" (Nordica Servizi & Forniture S.r.l.).
- Ricalcola tutte le date rispetto a 'oggi' (o --date YYYY-MM-DD)
- Genera Profilo 1 (Excel formattato + CSV Banca + EML storico)
- Genera Profilo 2 (Google Sheet LIVE su Drive + vere FatturePA .xml e .xml.p7m + CSV Banca + EML storico)
- Genera sources_excel.json e sources_cloud.json e pulisce vecchie cartelle Output_*
"""

from __future__ import annotations

import argparse
import csv
import datetime
import email.utils
import json
import shutil
import sys
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

DEMO_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = DEMO_DIR.parent
TOOLS_DIR = ENGINE_ROOT / "tools"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import fatturapa_engine  # noqa: E402
import sepa_validators  # noqa: E402
from tools.reconciliation.adapters.base import run_gsheets_cmd  # noqa: E402
from tools.reconciliation.adapters.google_sheets import notify_sidecar_3016_gsheet_change  # noqa: E402
from tools.reconciliation.models import parse_date  # noqa: E402


# ---------------------------------------------------------------------------
# 1. GENERATORI DETERMINISTICI IBAN (CIN ABI + MOD 97), FATTURAPA XML E .P7M
# ---------------------------------------------------------------------------

def build_valid_it_iban(abi: str, cab: str, account: str) -> str:
    """Costruisce un IBAN italiano matematicamente valido (CIN ABI + ISO 7064 Mod-97)."""
    abi_s = abi.zfill(5)[:5]
    cab_s = cab.zfill(5)[:5]
    acc_s = account.zfill(12)[:12].upper()
    bban = f"{abi_s}{cab_s}{acc_s}"
    total_cin = 0
    for i, ch in enumerate(bban):
        if i % 2 == 0:
            total_cin += sepa_validators.ABI_CIN_ODD[ch]
        else:
            total_cin += sepa_validators.ABI_CIN_EVEN[ch]
    cin = chr(ord("A") + (total_cin % 26))
    full_bban = f"{cin}{bban}"
    rearranged = f"{full_bban}IT00"
    numeric = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    check_digits = 98 - (int(numeric) % 97)
    iban = f"IT{check_digits:02d}{full_bban}"
    val = sepa_validators.validate_iban(iban)
    if not val.get("valid"):
        raise RuntimeError(f"IBAN generato non valido ({iban}): {val}")
    return iban


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def build_fatturapa_xml(
    *,
    prog_invio: str,
    cedente: Dict[str, str],
    cessionario: Dict[str, str],
    numero: str,
    data_doc: datetime.date,
    scadenza: datetime.date,
    amount_gross: Decimal,
    descrizione: str,
    order_ref: str = "",
    iban: str = "",
    aliquota_iva: Decimal = Decimal("22.00"),
) -> bytes:
    """Genera un XML FatturaPA v1.2.2 conforme e quadrato al centesimo."""
    gross = _q2(amount_gross)
    net = _q2(gross / (Decimal("1.00") + aliquota_iva / Decimal("100.00")))
    vat = _q2(gross - net)

    ord_block = ""
    if order_ref:
        ord_block = (
            "      <DatiOrdineAcquisto>\n"
            "        <RiferimentoNumeroLinea>1</RiferimentoNumeroLinea>\n"
            f"        <IdDocumento>{escape(order_ref)}</IdDocumento>\n"
            "      </DatiOrdineAcquisto>\n"
        )

    iban_block = f"        <IBAN>{escape(iban)}</IBAN>\n" if iban else ""
    causale = f"Rif. Ordine {order_ref} - {descrizione}" if order_ref else descrizione

    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<p:FatturaElettronica versione="FPR12" xmlns:ds="http://www.w3.org/2000/09/xmldsig#" xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2">
  <FatturaElettronicaHeader>
    <DatiTrasmissione>
      <IdTrasmittente>
        <IdPaese>IT</IdPaese>
        <IdCodice>{escape(cedente['piva'].replace('IT', ''))}</IdCodice>
      </IdTrasmittente>
      <ProgressivoInvio>{escape(prog_invio)}</ProgressivoInvio>
      <FormatoTrasmissione>FPR12</FormatoTrasmissione>
      <CodiceDestinatario>0000000</CodiceDestinatario>
    </DatiTrasmissione>
    <CedentePrestatore>
      <DatiAnagrafici>
        <IdFiscaleIVA>
          <IdPaese>IT</IdPaese>
          <IdCodice>{escape(cedente['piva'].replace('IT', ''))}</IdCodice>
        </IdFiscaleIVA>
        <Anagrafica>
          <Denominazione>{escape(cedente['name'])}</Denominazione>
        </Anagrafica>
        <RegimeFiscale>RF01</RegimeFiscale>
      </DatiAnagrafici>
      <Sede>
        <Indirizzo>{escape(cedente.get('address', 'Via Industria 10'))}</Indirizzo>
        <CAP>33100</CAP>
        <Comune>Udine</Comune>
        <Provincia>UD</Provincia>
        <Nazione>IT</Nazione>
      </Sede>
    </CedentePrestatore>
    <CessionarioCommittente>
      <DatiAnagrafici>
        <IdFiscaleIVA>
          <IdPaese>IT</IdPaese>
          <IdCodice>{escape(cessionario['piva'].replace('IT', ''))}</IdCodice>
        </IdFiscaleIVA>
        <Anagrafica>
          <Denominazione>{escape(cessionario['name'])}</Denominazione>
        </Anagrafica>
      </DatiAnagrafici>
      <Sede>
        <Indirizzo>{escape(cessionario.get('address', 'Via Roma 1'))}</Indirizzo>
        <CAP>33100</CAP>
        <Comune>Udine</Comune>
        <Provincia>UD</Provincia>
        <Nazione>IT</Nazione>
      </Sede>
    </CessionarioCommittente>
  </FatturaElettronicaHeader>
  <FatturaElettronicaBody>
    <DatiGenerali>
      <DatiGeneraliDocumento>
        <TipoDocumento>TD01</TipoDocumento>
        <Divisa>EUR</Divisa>
        <Data>{data_doc.isoformat()}</Data>
        <Numero>{escape(numero)}</Numero>
        <ImportoTotaleDocumento>{gross:.2f}</ImportoTotaleDocumento>
        <Causale>{escape(causale)}</Causale>
      </DatiGeneraliDocumento>
{ord_block}    </DatiGenerali>
    <DatiBeniServizi>
      <DettaglioLinee>
        <NumeroLinea>1</NumeroLinea>
        <Descrizione>{escape(descrizione)}</Descrizione>
        <Quantita>1.00</Quantita>
        <PrezzoUnitario>{net:.2f}</PrezzoUnitario>
        <PrezzoTotale>{net:.2f}</PrezzoTotale>
        <AliquotaIVA>{aliquota_iva:.2f}</AliquotaIVA>
      </DettaglioLinee>
      <DatiRiepilogo>
        <AliquotaIVA>{aliquota_iva:.2f}</AliquotaIVA>
        <ImponibileImporto>{net:.2f}</ImponibileImporto>
        <Imposta>{vat:.2f}</Imposta>
        <EsigibilitaIVA>I</EsigibilitaIVA>
      </DatiRiepilogo>
    </DatiBeniServizi>
    <DatiPagamento>
      <CondizioniPagamento>TP02</CondizioniPagamento>
      <DettaglioPagamento>
        <ModalitaPagamento>MP05</ModalitaPagamento>
        <DataScadenzaPagamento>{scadenza.isoformat()}</DataScadenzaPagamento>
        <ImportoPagamento>{gross:.2f}</ImportoPagamento>
{iban_block}      </DettaglioPagamento>
    </DatiPagamento>
  </FatturaElettronicaBody>
</p:FatturaElettronica>
"""
    return xml_str.encode("utf-8")


def _der_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    b = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _der_tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(content)) + content


def wrap_minimal_cades_p7m(xml_bytes: bytes) -> bytes:
    """Avvolge un XML FatturaPA in una busta DER ASN.1 PKCS#7 CAdES-BES leggibile da fatturapa_engine."""
    oid_data = _der_tlv(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x01")
    octet_xml = _der_tlv(0x04, xml_bytes)
    explicit_0 = _der_tlv(0xA0, octet_xml)
    encap_content_info = _der_tlv(0x30, oid_data + explicit_0)

    # SignedData minimale: version=1, digestAlgorithms=SET{}, encapContentInfo
    version = _der_tlv(0x02, b"\x01")
    digest_algs = _der_tlv(0x31, b"")
    signed_data = _der_tlv(0x30, version + digest_algs + encap_content_info)

    oid_signed_data = _der_tlv(0x06, b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02")
    content_info = _der_tlv(0x30, oid_signed_data + _der_tlv(0xA0, signed_data))
    return content_info


# ---------------------------------------------------------------------------
# 2. COSTRUZIONE DATASET DEMO (7 TRAPPOLE REALI + 2 CASI PULITI)
# ---------------------------------------------------------------------------

def build_demo_scenario(ref_date: datetime.date) -> Dict[str, Any]:
    d = lambda offset: ref_date + datetime.timedelta(days=offset)

    company = {
        "name": "Nordica Servizi & Forniture S.r.l.",
        "vat": "IT02468135790",
        "piva": "IT02468135790",
        "iban": build_valid_it_iban("02008", "12310", "000104567890"),
        "bic": "UNCRITM1XXX",
        "email": "amministrazione@nordicaservizi.it",
        "pec": "amministrazione@pec.nordicaservizi.it",
        "address": "Viale dell'Industria 28, Udine",
        "phone": "0432 901122",
    }

    counterparties = [
        {
            "id": "CLI-001",
            "name": "Studio Arch. Veronesi",
            "vat": "IT01122334455",
            "class_tier": "VIP",
            "email": "amministrazione@studioveronesi.it",
            "pec": "studioveronesi@pec.it",
            "whatsapp": "+393331112233",
            "contact_name": "Arch. Giulia Veronesi",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-002",
            "name": "Albergo Dolomiti S.r.l.",
            "vat": "IT02233445566",
            "class_tier": "STANDARD",
            "email": "contabilita@albergodolomiti.it",
            "pec": "albergodolomiti@pec.it",
            "whatsapp": "+393334445566",
            "contact_name": "Sig. Matteo De Luca",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-003",
            "name": "Officine Meccaniche Friuli S.r.l.",
            "vat": "IT03344556677",
            "class_tier": "STANDARD",
            "email": "ufficio.acquisti@officinefriuli.it",
            "pec": "officinefriuli@pec.it",
            "whatsapp": "",
            "contact_name": "Dott. Paolo Ferri",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-004",
            "name": "Gruppo Beta Impianti S.r.l.",
            "vat": "IT04455667799",
            "class_tier": "STANDARD",
            "email": "amministrazione@gruppobetaimpianti.it",
            "pec": "gruppobetaimpianti@pec.it",
            "whatsapp": "",
            "contact_name": "Rag. Elena Conti",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-005",
            "name": "Consorzio Verde Nord",
            "vat": "IT05566778800",
            "class_tier": "STANDARD",
            "email": "pagamenti@consorzioverdenord.it",
            "pec": "consorzioverdenord@pec.it",
            "whatsapp": "",
            "contact_name": "Ing. Roberto Serra",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-006",
            "name": "Cantieri Nord-Est S.n.c.",
            "vat": "IT06677889911",
            "class_tier": "RISCHIO",
            "email": "info@cantierinordest.it",
            "pec": "cantierinordest@pec.it",
            "whatsapp": "",
            "contact_name": "Sig. Franco Riva",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-007",
            "name": "Tecnoservice S.r.l.",
            "vat": "IT07788990022",
            "class_tier": "STANDARD",
            "email": "contabilita@tecnoservice.it",
            "pec": "tecnoservice@pec.it",
            "whatsapp": "",
            "contact_name": "Ufficio Contabilità",
            "iban": "",
            "bic": "",
        },
        {
            "id": "CLI-008",
            "name": "Studio Gamma Ingegneria",
            "vat": "IT08899001133",
            "class_tier": "STANDARD",
            "email": "amministrazione@studiogamma.it",
            "pec": "studiogamma@pec.it",
            "whatsapp": "",
            "contact_name": "Ing. Sara Moretti",
            "iban": "",
            "bic": "",
        },
        {
            "id": "FOR-001",
            "name": "ElettroNord S.r.l.",
            "vat": "IT01928374650",
            "class_tier": "STANDARD",
            "email": "vendite@elettronord.it",
            "pec": "elettronord@pec.it",
            "whatsapp": "",
            "contact_name": "Ufficio Commerciale",
            "iban": build_valid_it_iban("03069", "12301", "100000012345"),
            "bic": "BCITITMMXXX",
        },
        {
            "id": "FOR-002",
            "name": "Logistica Alpe S.r.l.",
            "vat": "IT02837465190",
            "class_tier": "STANDARD",
            "email": "amministrazione@logisticaalpe.it",
            "pec": "logisticaalpe@pec.it",
            "whatsapp": "",
            "contact_name": "Amministrazione",
            "iban": build_valid_it_iban("05034", "12300", "000000098765"),
            "bic": "BAPPIT21XXX",
        },
        {
            "id": "FOR-003",
            "name": "Forniture Delta S.p.A.",
            "vat": "IT04455667788",
            "class_tier": "STANDARD",
            "email": "ufficio.fatture@fornituredelta.it",
            "pec": "fornituredelta@pec.it",
            "whatsapp": "",
            "contact_name": "Contabilità Fornitori",
            "iban": build_valid_it_iban("02008", "12310", "000109988776"),
            "bic": "UNCRITM1XXX",
        },
    ]
    cp_by_name = {c["name"]: c for c in counterparties}

    orders = [
        # Attivi
        {
            "order_id": "ORD-2026-038",
            "direction": "attivo",
            "counterparty_name": "Studio Arch. Veronesi",
            "order_date": d(-45).isoformat(),
            "delivery_date": d(-39).isoformat(),
            "amount_net": "1200.00",
            "amount_gross": "1464.00",
            "status": "Completato",
            "invoice_ref": "FT-2026/108",
            "notes": "Fornitura moduli illuminazione LED",
        },
        {
            "order_id": "ORD-2026-041",
            "direction": "attivo",
            "counterparty_name": "Albergo Dolomiti S.r.l.",
            "order_date": d(-35).isoformat(),
            "delivery_date": d(-22).isoformat(),
            "amount_net": "3200.00",
            "amount_gross": "3904.00",
            "status": "Consegnato",
            "invoice_ref": "",
            "notes": "Impianto climatizzazione sala colazioni — CONSEGNATO MA MAI FATTURATO",
        },
        {
            "order_id": "ORD-2026-036",
            "direction": "attivo",
            "counterparty_name": "Officine Meccaniche Friuli S.r.l.",
            "order_date": d(-55).isoformat(),
            "delivery_date": d(-44).isoformat(),
            "amount_net": "3278.69",
            "amount_gross": "4000.00",
            "status": "Completato",
            "invoice_ref": "FT-2026/099",
            "notes": "Acconto 30% all'ordine, saldo a 30gg",
        },
        {
            "order_id": "ORD-2026-049",
            "direction": "attivo",
            "counterparty_name": "Cantieri Nord-Est S.n.c.",
            "order_date": d(-1).isoformat(),
            "delivery_date": "",
            "amount_net": "2377.05",
            "amount_gross": "2900.00",
            "status": "Aperto",
            "invoice_ref": "",
            "notes": "Nuova richiesta fornitura quadro cantiere",
        },
        # Passivi (ordini a fornitori per verifica prezzi fatture passive)
        {
            "order_id": "ORDP-2026-10",
            "direction": "passivo",
            "counterparty_name": "ElettroNord S.r.l.",
            "order_date": d(-25).isoformat(),
            "delivery_date": d(-18).isoformat(),
            "amount_net": "803.28",
            "amount_gross": "980.00",
            "status": "Completato",
            "invoice_ref": "FP-2026/301",
            "notes": "Materiale cablaggio conforme",
        },
        {
            "order_id": "ORDP-2026-11",
            "direction": "passivo",
            "counterparty_name": "Logistica Alpe S.r.l.",
            "order_date": d(-22).isoformat(),
            "delivery_date": d(-15).isoformat(),
            "amount_net": "1000.00",
            "amount_gross": "1220.00",
            "status": "Completato",
            "invoice_ref": "FP-2026/302",
            "notes": "Trasporti mensili conformi",
        },
        {
            "order_id": "ORDP-2026-12",
            "direction": "passivo",
            "counterparty_name": "Forniture Delta S.p.A.",
            "order_date": d(-20).isoformat(),
            "delivery_date": d(-12).isoformat(),
            "amount_net": "1147.54",
            "amount_gross": "1400.00",
            "status": "Completato",
            "invoice_ref": "FP-2026/303",
            "notes": "Prezzo pattuito su offerta 1.400,00 EUR ivato",
        },
    ]

    active_invoices = [
        {
            "doc_id": "FT-2026/108",
            "counterparty_name": "Studio Arch. Veronesi",
            "issue_date": d(-39).isoformat(),
            "due_date": d(-9).isoformat(),
            "amount_gross": "1464.00",
            "order_ref": "ORD-2026-038",
            "declared_status": "Non pagata",
            "descrizione": "Fornitura e posa moduli illuminazione LED",
        },
        {
            "doc_id": "FT-2026/099",
            "counterparty_name": "Officine Meccaniche Friuli S.r.l.",
            "issue_date": d(-44).isoformat(),
            "due_date": d(-14).isoformat(),
            "amount_gross": "4000.00",
            "order_ref": "ORD-2026-036",
            "declared_status": "Parziale",
            "descrizione": "Manutenzione straordinaria quadro automazione",
        },
        {
            "doc_id": "FT-2026/104",
            "counterparty_name": "Gruppo Beta Impianti S.r.l.",
            "issue_date": d(-36).isoformat(),
            "due_date": d(-6).isoformat(),
            "amount_gross": "1100.00",
            "order_ref": "",
            "declared_status": "Non pagata",
            "descrizione": "Fornitura sensori industriali lotto A",
        },
        {
            "doc_id": "FT-2026/111",
            "counterparty_name": "Gruppo Beta Impianti S.r.l.",
            "issue_date": d(-33).isoformat(),
            "due_date": d(-3).isoformat(),
            "amount_gross": "750.00",
            "order_ref": "",
            "declared_status": "Non pagata",
            "descrizione": "Assistenza taratura sensori lotto B",
        },
        {
            "doc_id": "FT-2026/095",
            "counterparty_name": "Consorzio Verde Nord",
            "issue_date": d(-49).isoformat(),
            "due_date": d(-19).isoformat(),
            "amount_gross": "2100.00",
            "order_ref": "",
            "declared_status": "Non pagata",
            "descrizione": "Impianto irrigazione automatizzato sede nord",
        },
        {
            "doc_id": "FT-2026/052",
            "counterparty_name": "Cantieri Nord-Est S.n.c.",
            "issue_date": d(-104).isoformat(),
            "due_date": d(-74).isoformat(),
            "amount_gross": "5400.00",
            "order_ref": "",
            "declared_status": "Non pagata",
            "descrizione": "Fornitura materiale elettrico cantiere lotto 3",
        },
        {
            "doc_id": "FT-2026/101",
            "counterparty_name": "Tecnoservice S.r.l.",
            "issue_date": d(-45).isoformat(),
            "due_date": d(-15).isoformat(),
            "amount_gross": "850.00",
            "order_ref": "",
            "declared_status": "Pagata",
            "descrizione": "Canone manutenzione trimestrale",
        },
        {
            "doc_id": "FT-2026/115",
            "counterparty_name": "Studio Gamma Ingegneria",
            "issue_date": d(-23).isoformat(),
            "due_date": d(+7).isoformat(),
            "amount_gross": "1950.00",
            "order_ref": "",
            "declared_status": "Non pagata",
            "descrizione": "Consulenza tecnica e collaudo strumentale",
        },
    ]

    passive_invoices = [
        {
            "doc_id": "FP-2026/301",
            "counterparty_name": "ElettroNord S.r.l.",
            "issue_date": d(-18).isoformat(),
            "due_date": d(+5).isoformat(),
            "amount_gross": "980.00",
            "order_ref": "ORDP-2026-10",
            "declared_status": "Non pagata",
            "iban": cp_by_name["ElettroNord S.r.l."]["iban"],
            "bic": cp_by_name["ElettroNord S.r.l."]["bic"],
            "descrizione": "Cavi e morsetteria certificata",
            "as_p7m": False,
        },
        {
            "doc_id": "FP-2026/302",
            "counterparty_name": "Logistica Alpe S.r.l.",
            "issue_date": d(-15).isoformat(),
            "due_date": d(+8).isoformat(),
            "amount_gross": "1220.00",
            "order_ref": "ORDP-2026-11",
            "declared_status": "Non pagata",
            "iban": cp_by_name["Logistica Alpe S.r.l."]["iban"],
            "bic": cp_by_name["Logistica Alpe S.r.l."]["bic"],
            "descrizione": "Servizi trasporto e consegne regionali",
            "as_p7m": False,
        },
        {
            "doc_id": "FP-2026/303",
            "counterparty_name": "Forniture Delta S.p.A.",
            "issue_date": d(-12).isoformat(),
            "due_date": d(+9).isoformat(),
            "amount_gross": "1650.00",
            "order_ref": "ORDP-2026-12",
            "declared_status": "Non pagata",
            "iban": cp_by_name["Forniture Delta S.p.A."]["iban"],
            "bic": cp_by_name["Forniture Delta S.p.A."]["bic"],
            "descrizione": "Componenti quadri industriali (sovrapprezzo +250 EUR)",
            "as_p7m": True,
        },
    ]

    recurring_dues = [
        {
            "due_id": "SCAD-001",
            "title": "F24 IVA e Contributi Mensili",
            "due_date": d(+6).isoformat(),
            "amount": "2400.00",
            "category": "fiscale",
            "status": "Da pagare",
        },
        {
            "due_id": "SCAD-002",
            "title": "Affitto Sede Operativa",
            "due_date": d(+10).isoformat(),
            "amount": "1100.00",
            "category": "affitto",
            "status": "Da pagare",
        },
    ]

    bank_movements = [
        {
            "payment_id": "BNK-001",
            "value_date": d(-30).isoformat(),
            "counterparty_hint": "Officine Meccaniche Friuli S.r.l.",
            "amount": "1200.00",
            "description": "Bonifico SEPA - Acconto 30% ordine ORD-2026-036 FT-2026/099",
        },
        {
            "payment_id": "BNK-002",
            "value_date": d(-16).isoformat(),
            "counterparty_hint": "Tecnoservice S.r.l.",
            "amount": "850.00",
            "description": "Saldo fattura FT-2026/101 Tecnoservice",
        },
        {
            "payment_id": "BNK-003",
            "value_date": d(-2).isoformat(),
            "counterparty_hint": "Gruppo Beta Impianti S.r.l.",
            "amount": "1850.00",
            "description": "Bonifico Gruppo Beta Impianti - Saldo ns dare",
        },
        {
            "payment_id": "BNK-004",
            "value_date": d(-1).isoformat(),
            "counterparty_hint": "Studio Arch. Veronesi",
            "amount": "1464.00",
            "description": "Bonifico SEPA Studio Arch. Veronesi saldo FT-2026/108",
        },
    ]

    promise_dt = d(+2)
    comm_emails = [
        {
            "filename": "01_Risposta_Promessa_Consorzio_Verde.eml",
            "from": "pagamenti@consorzioverdenord.it",
            "to": company["email"],
            "date": d(-3),
            "subject": "Re: Promemoria Fattura FT-2026/095 - Consorzio Verde Nord",
            "direction": "inbound",
            "doc_ref": "FT-2026/095",
            "counterparty": "Consorzio Verde Nord",
            "promise_date": promise_dt.isoformat(),
            "body": (
                f"Buongiorno,\n\nconfermiamo la ricezione della fattura FT-2026/095. "
                f"Il bonifico di 2.100,00 EUR è già in distinta e sarà accreditato entro il {promise_dt.strftime('%d/%m/%Y')}.\n\n"
                f"Cordiali saluti,\nIng. Roberto Serra - Consorzio Verde Nord\n"
            ),
        },
        {
            "filename": "02_Sollecito_Precedente_Cantieri_NordEst.eml",
            "from": company["email"],
            "to": "info@cantierinordest.it",
            "date": d(-25),
            "subject": "Sollecito pagamento Fattura FT-2026/052",
            "direction": "outbound",
            "doc_ref": "FT-2026/052",
            "counterparty": "Cantieri Nord-Est S.n.c.",
            "promise_date": "",
            "body": "Spett.le Cantieri Nord-Est, sollecitiamo cortesemente il saldo della fattura FT-2026/052.\n",
        },
    ]

    return {
        "ref_date": ref_date.isoformat(),
        "company": company,
        "counterparties": counterparties,
        "orders": orders,
        "active_invoices": active_invoices,
        "passive_invoices": passive_invoices,
        "recurring_dues": recurring_dues,
        "bank_movements": bank_movements,
        "comm_emails": comm_emails,
    }


def build_phase_scenarios(
    base_data: Dict[str, Any], ref_date: datetime.date
) -> Dict[int, Dict[str, Any]]:
    """Costruisce i 3 dataset progressivi (_fase1, _fase2, _fase3) a partire dallo scenario base."""
    d = lambda offset: ref_date + datetime.timedelta(days=offset)

    ord_by_id = {o["order_id"]: o for o in base_data["orders"]}
    act_by_id = {f["doc_id"]: f for f in base_data["active_invoices"]}
    pas_by_id = {f["doc_id"]: f for f in base_data["passive_invoices"]}
    bnk_by_id = {m["payment_id"]: m for m in base_data["bank_movements"]}
    eml_by_name = {e["filename"]: e for e in base_data["comm_emails"]}

    def _clone(item: Dict[str, Any], **overrides: Any) -> Dict[str, Any]:
        out = dict(item)
        out.update(overrides)
        return out

    # Movimenti bancari aggiuntivi per la chiusura dei casi di Fase 1 nelle Fasi 2 e 3
    bnk_005 = {
        "payment_id": "BNK-005",
        "value_date": d(-1).isoformat(),
        "counterparty_hint": "Cantieri Nord-Est S.n.c.",
        "amount": "5400.00",
        "description": "Bonifico SEPA Cantieri Nord-Est saldo FT-2026/052",
    }
    bnk_006 = {
        "payment_id": "BNK-006",
        "value_date": d(-1).isoformat(),
        "counterparty_hint": "Officine Meccaniche Friuli S.r.l.",
        "amount": "2800.00",
        "description": "Bonifico SEPA Officine Meccaniche Friuli saldo residuo FT-2026/099",
    }

    # Fattura emessa a chiusura di ORD-2026-041 (Albergo Dolomiti) in Fase 3
    ft_120 = {
        "doc_id": "FT-2026/120",
        "counterparty_name": "Albergo Dolomiti S.r.l.",
        "issue_date": d(0).isoformat(),
        "due_date": d(+30).isoformat(),
        "amount_gross": "3904.00",
        "order_ref": "ORD-2026-041",
        "declared_status": "Non pagata",
        "descrizione": "Impianto climatizzazione sala colazioni",
    }

    def _pack(
        orders: List[Dict[str, Any]],
        active_invoices: List[Dict[str, Any]],
        passive_invoices: List[Dict[str, Any]],
        bank_movements: List[Dict[str, Any]],
        comm_emails: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return {
            "ref_date": base_data["ref_date"],
            "company": base_data["company"],
            "counterparties": base_data["counterparties"],
            "orders": orders,
            "active_invoices": active_invoices,
            "passive_invoices": passive_invoices,
            "recurring_dues": [dict(x) for x in base_data["recurring_dues"]],
            "bank_movements": bank_movements,
            "comm_emails": comm_emails,
        }

    # FASE 1: 2 trigger (TRIG-REC-06 Cantieri Nord-Est + TRIG-REC-03 Officine Friuli) + record di controllo
    fase1 = _pack(
        orders=[
            _clone(ord_by_id["ORD-2026-036"]),
            _clone(ord_by_id["ORD-2026-049"]),
            _clone(ord_by_id["ORDP-2026-10"]),
            _clone(ord_by_id["ORDP-2026-11"]),
        ],
        active_invoices=[
            _clone(act_by_id["FT-2026/099"]),
            _clone(act_by_id["FT-2026/052"]),
            _clone(act_by_id["FT-2026/101"]),
            _clone(act_by_id["FT-2026/115"]),
        ],
        passive_invoices=[
            _clone(pas_by_id["FP-2026/301"]),
            _clone(pas_by_id["FP-2026/302"]),
        ],
        bank_movements=[
            _clone(bnk_by_id["BNK-001"]),
            _clone(bnk_by_id["BNK-002"]),
        ],
        comm_emails=[
            _clone(eml_by_name["02_Sollecito_Precedente_Cantieri_NordEst.eml"]),
        ],
    )

    # FASE 2: casi Fase 1 chiusi + 2 trigger (TRIG-REC-01 Veronesi + TRIG-REC-02 Albergo Dolomiti) + record di controllo
    fase2 = _pack(
        orders=[
            _clone(ord_by_id["ORD-2026-038"]),
            _clone(ord_by_id["ORD-2026-041"]),
            _clone(ord_by_id["ORD-2026-036"]),
            _clone(ord_by_id["ORD-2026-049"], status="In lavorazione"),
            _clone(ord_by_id["ORDP-2026-10"]),
            _clone(ord_by_id["ORDP-2026-11"]),
        ],
        active_invoices=[
            _clone(act_by_id["FT-2026/108"]),
            _clone(act_by_id["FT-2026/099"], declared_status="Pagata"),
            _clone(act_by_id["FT-2026/052"], declared_status="Pagata"),
            _clone(act_by_id["FT-2026/101"]),
            _clone(act_by_id["FT-2026/115"]),
        ],
        passive_invoices=[
            _clone(pas_by_id["FP-2026/301"]),
            _clone(pas_by_id["FP-2026/302"]),
        ],
        bank_movements=[
            _clone(bnk_by_id["BNK-001"]),
            _clone(bnk_by_id["BNK-002"]),
            _clone(bnk_by_id["BNK-004"]),
            dict(bnk_005),
            dict(bnk_006),
        ],
        comm_emails=[],
    )

    # FASE 3: casi Fase 1+2 chiusi + 3 trigger (TRIG-REC-07 Delta + TRIG-REC-04 Beta + TRIG-REC-05 Consorzio) + record di controllo
    fase3 = _pack(
        orders=[
            _clone(ord_by_id["ORD-2026-038"]),
            _clone(
                ord_by_id["ORD-2026-041"],
                status="Completato",
                invoice_ref="FT-2026/120",
                notes="Impianto climatizzazione sala colazioni — fatturato FT-2026/120",
            ),
            _clone(ord_by_id["ORD-2026-036"]),
            _clone(ord_by_id["ORD-2026-049"], status="In lavorazione"),
            _clone(ord_by_id["ORDP-2026-10"]),
            _clone(ord_by_id["ORDP-2026-11"]),
            _clone(ord_by_id["ORDP-2026-12"]),
        ],
        active_invoices=[
            _clone(act_by_id["FT-2026/108"], declared_status="Pagata"),
            _clone(act_by_id["FT-2026/099"], declared_status="Pagata"),
            _clone(act_by_id["FT-2026/104"]),
            _clone(act_by_id["FT-2026/111"]),
            _clone(act_by_id["FT-2026/095"]),
            _clone(act_by_id["FT-2026/052"], declared_status="Pagata"),
            _clone(act_by_id["FT-2026/101"]),
            _clone(act_by_id["FT-2026/115"]),
            dict(ft_120),
        ],
        passive_invoices=[
            _clone(pas_by_id["FP-2026/301"]),
            _clone(pas_by_id["FP-2026/302"]),
            _clone(pas_by_id["FP-2026/303"]),
        ],
        bank_movements=[
            _clone(bnk_by_id["BNK-001"]),
            _clone(bnk_by_id["BNK-002"]),
            _clone(bnk_by_id["BNK-003"]),
            _clone(bnk_by_id["BNK-004"]),
            dict(bnk_005),
            dict(bnk_006),
        ],
        comm_emails=[
            _clone(eml_by_name["01_Risposta_Promessa_Consorzio_Verde.eml"]),
        ],
    )

    return {1: fase1, 2: fase2, 3: fase3}


# ---------------------------------------------------------------------------
# 3. SCRITTURA PROFILO 1 (EXCEL + CSV + EML) E PROFILO 2 (XML/.P7M + GSHEETS)
# ---------------------------------------------------------------------------

def _style_worksheet(ws: Any, headers: List[str], rows: List[List[Any]]) -> None:
    ws.append(headers)
    header_fill = PatternFill(start_color="1A73E8", end_color="1A73E8", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    for col in ws.columns:
        max_len = max(len(str(c.value or "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 12), 42)


def write_shared_files(
    base_dir: Path,
    data: Dict[str, Any],
    suffix: str = "",
    write_anagrafiche: bool = True,
) -> None:
    shared_dir = base_dir / "Condivisi"
    comm_dir = shared_dir / f"Storico_Comunicazioni{suffix}"
    if comm_dir.exists():
        shutil.rmtree(comm_dir)
    comm_dir.mkdir(parents=True, exist_ok=True)

    # Anagrafiche JSON (condivise tra legacy e fasi)
    if write_anagrafiche:
        (shared_dir / "anagrafiche.json").write_text(
            json.dumps({"counterparties": data["counterparties"]}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    # Estratto Conto Banca CSV
    csv_path = shared_dir / f"Estratto_Conto_Banca{suffix}.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(["ID Movimento", "Data Valuta", "Controparte", "Importo", "Causale"])
        for m in data["bank_movements"]:
            writer.writerow([m["payment_id"], m["value_date"], m["counterparty_hint"], m["amount"], m["description"]])

    # Storico Comunicazioni EML
    for em in data["comm_emails"]:
        msg = EmailMessage()
        msg["From"] = em["from"]
        msg["To"] = em["to"]
        msg["Subject"] = em["subject"]
        dt = datetime.datetime.combine(em["date"], datetime.time(10, 30))
        msg["Date"] = email.utils.format_datetime(dt)
        msg["X-BackOffice-Direction"] = em["direction"]
        msg["X-BackOffice-Doc-Ref"] = em["doc_ref"]
        msg["X-BackOffice-Counterparty"] = em["counterparty"]
        if em.get("promise_date"):
            msg["X-BackOffice-Promise-Date"] = em["promise_date"]
        msg.set_content(em["body"], subtype="plain", charset="utf-8")
        (comm_dir / em["filename"]).write_bytes(msg.as_bytes())


def write_profile_1_excel(base_dir: Path, data: Dict[str, Any], suffix: str = "") -> Path:
    p1_dir = base_dir / "Profilo_1_Excel"
    p1_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = p1_dir / f"Registro_Ordini_Fatture_2026{suffix}.xlsx"

    wb = openpyxl.Workbook()
    ws_ord = wb.active
    ws_ord.title = "Ordini"
    _style_worksheet(
        ws_ord,
        ["Codice Ordine", "Tipo", "Cliente/Fornitore", "Data Ordine", "Data Consegna", "Imponibile", "Totale Ivato", "Stato Lavoro", "Rif. Fattura", "Note"],
        [
            [
                o["order_id"],
                o["direction"],
                o["counterparty_name"],
                o["order_date"],
                o["delivery_date"],
                float(o["amount_net"]),
                float(o["amount_gross"]),
                o["status"],
                o["invoice_ref"],
                o["notes"],
            ]
            for o in data["orders"]
        ],
    )

    ws_att = wb.create_sheet("Fatture_Attive")
    _style_worksheet(
        ws_att,
        ["Numero Fattura", "Cliente", "Data Emissione", "Scadenza", "Totale Ivato", "Rif. Ordine", "Stato", "Descrizione"],
        [
            [
                f["doc_id"],
                f["counterparty_name"],
                f["issue_date"],
                f["due_date"],
                float(f["amount_gross"]),
                f["order_ref"],
                f["declared_status"],
                f["descrizione"],
            ]
            for f in data["active_invoices"]
        ],
    )

    ws_pas = wb.create_sheet("Fatture_Passive")
    _style_worksheet(
        ws_pas,
        ["Numero Fattura", "Fornitore", "Data Emissione", "Scadenza", "Totale Ivato", "Rif. Ordine", "Stato", "IBAN", "BIC"],
        [
            [
                f["doc_id"],
                f["counterparty_name"],
                f["issue_date"],
                f["due_date"],
                float(f["amount_gross"]),
                f["order_ref"],
                f["declared_status"],
                f["iban"],
                f["bic"],
            ]
            for f in data["passive_invoices"]
        ],
    )

    ws_due = wb.create_sheet("Scadenze_Fisse")
    _style_worksheet(
        ws_due,
        ["Codice", "Descrizione", "Scadenza", "Importo", "Categoria", "Stato"],
        [
            [d["due_id"], d["title"], d["due_date"], float(d["amount"]), d["category"], d["status"]]
            for d in data["recurring_dues"]
        ],
    )

    wb.save(xlsx_path)
    return xlsx_path


def write_profile_2_fatturapa(base_dir: Path, data: Dict[str, Any], suffix: str = "") -> Path:
    p2_dir = base_dir / "Profilo_2_Cloud_XML"
    xml_dir = p2_dir / f"Fatture_XML{suffix}"
    if xml_dir.exists():
        shutil.rmtree(xml_dir)
    xml_dir.mkdir(parents=True, exist_ok=True)

    comp = data["company"]
    cp_map = {c["name"]: c for c in data["counterparties"]}

    # Fatture Attive XML
    for idx, inv in enumerate(data["active_invoices"], start=1):
        cp = cp_map[inv["counterparty_name"]]
        xml_bytes = build_fatturapa_xml(
            prog_invio=f"A{idx:04d}",
            cedente={"name": comp["name"], "piva": comp["vat"], "address": comp["address"]},
            cessionario={"name": cp["name"], "piva": cp["vat"]},
            numero=inv["doc_id"],
            data_doc=datetime.date.fromisoformat(inv["issue_date"]),
            scadenza=datetime.date.fromisoformat(inv["due_date"]),
            amount_gross=Decimal(inv["amount_gross"]),
            descrizione=inv["descrizione"],
            order_ref=inv["order_ref"],
            iban=comp["iban"],
        )
        safe_num = inv["doc_id"].replace("/", "_")
        (xml_dir / f"IT{comp['vat'].replace('IT', '')}_{safe_num}.xml").write_bytes(xml_bytes)

    # Fatture Passive XML (+ .xml.p7m per Forniture Delta)
    for idx, inv in enumerate(data["passive_invoices"], start=1):
        cp = cp_map[inv["counterparty_name"]]
        xml_bytes = build_fatturapa_xml(
            prog_invio=f"P{idx:04d}",
            cedente={"name": cp["name"], "piva": cp["vat"]},
            cessionario={"name": comp["name"], "piva": comp["vat"], "address": comp["address"]},
            numero=inv["doc_id"],
            data_doc=datetime.date.fromisoformat(inv["issue_date"]),
            scadenza=datetime.date.fromisoformat(inv["due_date"]),
            amount_gross=Decimal(inv["amount_gross"]),
            descrizione=inv["descrizione"],
            order_ref=inv["order_ref"],
            iban=inv["iban"],
        )
        safe_num = inv["doc_id"].replace("/", "_")
        piva_clean = cp["vat"].replace("IT", "")
        if inv.get("as_p7m"):
            p7m_bytes = wrap_minimal_cades_p7m(xml_bytes)
            out_p7m = xml_dir / f"IT{piva_clean}_{safe_num}.xml.p7m"
            out_p7m.write_bytes(p7m_bytes)
            # Verifica immediata sbustamento ASN.1
            check = fatturapa_engine.inspect_invoice(str(out_p7m))
            if not check.get("success") or not check.get("is_p7m"):
                raise RuntimeError(f"Verifica .p7m fallita su {out_p7m}: {check}")
        else:
            (xml_dir / f"IT{piva_clean}_{safe_num}.xml").write_bytes(xml_bytes)

    # Fallback locale per test offline (--skip-gsheet)
    status_map = {f["doc_id"]: f["declared_status"] for f in data["active_invoices"] + data["passive_invoices"]}
    (p2_dir / f"Stato_Fatture_Fallback{suffix}.json").write_text(
        json.dumps(status_map, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return xml_dir


def _build_gsheet_ord_rows(ds: Dict[str, Any]) -> List[List[Any]]:
    return [
        ["Codice Ordine", "Tipo", "Cliente/Fornitore", "Data Ordine", "Data Consegna", "Imponibile", "Totale Ivato", "Stato Lavoro", "Rif. Fattura", "Note"]
    ] + [
        [
            o["order_id"],
            o["direction"],
            o["counterparty_name"],
            o["order_date"],
            o["delivery_date"],
            float(o["amount_net"]),
            float(o["amount_gross"]),
            o["status"],
            o["invoice_ref"],
            o["notes"],
        ]
        for o in ds["orders"]
    ]


def _build_gsheet_stato_rows(ds: Dict[str, Any]) -> List[List[Any]]:
    return [["Numero Fattura", "Controparte", "Tipo", "Scadenza", "Stato"]] + [
        [f["doc_id"], f["counterparty_name"], "Attiva", f["due_date"], f["declared_status"]]
        for f in ds["active_invoices"]
    ] + [
        [f["doc_id"], f["counterparty_name"], "Passiva", f["due_date"], f["declared_status"]]
        for f in ds["passive_invoices"]
    ]


def sync_live_google_sheet(
    base_dir: Path,
    data: Dict[str, Any],
    phase_scenarios: Optional[Dict[int, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Crea (se assente) o aggiorna il Google Sheet LIVE su Drive con i tab legacy e progressivi (_fase1..3)."""
    cfg_path = base_dir / "gsheet_config.json"
    sheet_id = ""
    if cfg_path.is_file():
        try:
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            cand = str(saved.get("spreadsheet_id") or "").strip()
            if cand:
                run_gsheets_cmd(["readonly", "info", cand, "--json"])
                sheet_id = cand
        except Exception:
            sheet_id = ""

    if not sheet_id:
        created = run_gsheets_cmd(
            ["mutate", "create", "--title", "Nordica Servizi - Demo Riconciliazione Back-Office", "--json"]
        )
        if isinstance(created, dict):
            sheet_id = str(
                created.get("spreadsheetId")
                or created.get("spreadsheet_id")
                or created.get("id")
                or ""
            ).strip()
            if not sheet_id and created.get("raw_output"):
                import re as _re
                raw_txt = str(created["raw_output"])
                m = _re.search(r"spreadsheets/d/([A-Za-z0-9_-]{20,})", raw_txt) or _re.search(
                    r"(?:ID|id)[:\s]+([A-Za-z0-9_-]{20,})", raw_txt
                )
                if m:
                    sheet_id = m.group(1)
        if not sheet_id:
            raise RuntimeError(f"Impossibile estrarre spreadsheet_id da gsheets mutate create: {created}")
        # Salva subito per idempotenza in caso di retry
        cfg_path.write_text(
            json.dumps({"spreadsheet_id": sheet_id}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    # Verifica tab esistenti
    sheets_info = run_gsheets_cmd(["readonly", "list-sheets", sheet_id, "--json"])
    sheets_list = sheets_info if isinstance(sheets_info, list) else (sheets_info.get("sheets") or [])
    existing_titles: Dict[str, int] = {}
    first_sheet_title = ""
    first_sheet_id = 0
    for idx, sh in enumerate(sheets_list):
        props = sh.get("properties") if isinstance(sh, dict) and isinstance(sh.get("properties"), dict) else sh
        title = str(props.get("title") or props.get("name") or "")
        gid = int(props.get("sheetId") if props.get("sheetId") is not None else props.get("id", 0))
        if idx == 0:
            first_sheet_title = title
            first_sheet_id = gid
        if title:
            existing_titles[title] = gid

    if "Ordini" not in existing_titles:
        if first_sheet_title:
            run_gsheets_cmd(["mutate", "rename-sheet", sheet_id, "--sheet-id", str(first_sheet_id), "--title", "Ordini"])
            existing_titles["Ordini"] = first_sheet_id
        else:
            run_gsheets_cmd(["mutate", "add-sheet", sheet_id, "--title", "Ordini"])

    needed_tabs = ["Stato_Fatture", "Scadenze_Fisse"]
    if phase_scenarios:
        for phase_num in sorted(phase_scenarios.keys()):
            needed_tabs.append(f"Ordini_fase{phase_num}")
            needed_tabs.append(f"Stato_Fatture_fase{phase_num}")

    for needed in needed_tabs:
        if needed not in existing_titles:
            run_gsheets_cmd(["mutate", "add-sheet", sheet_id, "--title", needed])

    # Rileggi GID aggiornati per formattazione
    sheets_info2 = run_gsheets_cmd(["readonly", "list-sheets", sheet_id, "--json"])
    sheets_list2 = sheets_info2 if isinstance(sheets_info2, list) else (sheets_info2.get("sheets") or [])
    gids: Dict[str, int] = {}
    for sh in sheets_list2:
        props = sh.get("properties") if isinstance(sh, dict) and isinstance(sh.get("properties"), dict) else sh
        title = str(props.get("title") or props.get("name") or "")
        gid = int(props.get("sheetId") if props.get("sheetId") is not None else props.get("id", 0))
        if title:
            gids[title] = gid

    ord_rows = _build_gsheet_ord_rows(data)
    stato_rows = _build_gsheet_stato_rows(data)

    due_rows = [["Codice", "Descrizione", "Scadenza", "Importo", "Categoria", "Stato"]] + [
        [d["due_id"], d["title"], d["due_date"], float(d["amount"]), d["category"], d["status"]]
        for d in data["recurring_dues"]
    ]

    batch_ops: List[Dict[str, Any]] = [
        {"op": "clear", "range": "Ordini!A1:K50"},
        {"op": "write", "range": "Ordini!A1", "data": ord_rows},
        {"op": "clear", "range": "Stato_Fatture!A1:F50"},
        {"op": "write", "range": "Stato_Fatture!A1", "data": stato_rows},
        {"op": "clear", "range": "Scadenze_Fisse!A1:G50"},
        {"op": "write", "range": "Scadenze_Fisse!A1", "data": due_rows},
    ]

    col_counts: Dict[str, int] = {"Ordini": 10, "Stato_Fatture": 5, "Scadenze_Fisse": 6}
    if phase_scenarios:
        for phase_num in sorted(phase_scenarios.keys()):
            p_data = phase_scenarios[phase_num]
            ord_tab = f"Ordini_fase{phase_num}"
            stato_tab = f"Stato_Fatture_fase{phase_num}"
            batch_ops.extend(
                [
                    {"op": "clear", "range": f"{ord_tab}!A1:K50"},
                    {"op": "write", "range": f"{ord_tab}!A1", "data": _build_gsheet_ord_rows(p_data)},
                    {"op": "clear", "range": f"{stato_tab}!A1:F50"},
                    {"op": "write", "range": f"{stato_tab}!A1", "data": _build_gsheet_stato_rows(p_data)},
                ]
            )
            col_counts[ord_tab] = 10
            col_counts[stato_tab] = 5

    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tf:
        json.dump(batch_ops, tf, ensure_ascii=False)
        batch_file = Path(tf.name)
    try:
        run_gsheets_cmd(["mutate", "batch", sheet_id, "--file", str(batch_file)])
    finally:
        try:
            batch_file.unlink()
        except OSError:
            pass

    # Formattazione rapida intestazioni + formato numerico pulito (evita residui formato ora/durata IT)
    num_fmt_requests: List[Dict[str, Any]] = []
    for tab_name, ncol in col_counts.items():
        if tab_name in gids:
            gid_int = gids[tab_name]
            gid_str = str(gid_int)
            try:
                run_gsheets_cmd(
                    [
                        "mutate", "format", sheet_id,
                        "--sheet-id", gid_str,
                        "--start-row", "0", "--end-row", "1",
                        "--start-col", "0", "--end-col", str(ncol),
                        "--bold", "--align", "CENTER",
                        "--bg-color", "#1a73e8", "--fg-color", "#ffffff",
                    ]
                )
                run_gsheets_cmd(["mutate", "freeze", sheet_id, "--sheet-id", gid_str, "--rows", "1", "--cols", "0"])
            except Exception:
                pass
            if tab_name == "Ordini" or tab_name.startswith("Ordini_fase"):
                num_fmt_requests.append(
                    {
                        "repeatCell": {
                            "range": {"sheetId": gid_int, "startRowIndex": 1, "endRowIndex": 50, "startColumnIndex": 5, "endColumnIndex": 7},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"}}},
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    }
                )
            elif tab_name == "Scadenze_Fisse":
                num_fmt_requests.append(
                    {
                        "repeatCell": {
                            "range": {"sheetId": gid_int, "startRowIndex": 1, "endRowIndex": 50, "startColumnIndex": 3, "endColumnIndex": 4},
                            "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"}}},
                            "fields": "userEnteredFormat.numberFormat",
                        }
                    }
                )

    if num_fmt_requests:
        with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tf_fmt:
            json.dump({"requests": num_fmt_requests}, tf_fmt, ensure_ascii=False)
            fmt_file = Path(tf_fmt.name)
        try:
            run_gsheets_cmd(["mutate", "raw-batch", sheet_id, "--file", str(fmt_file)])
        except Exception:
            pass
        finally:
            try:
                fmt_file.unlink()
            except OSError:
                pass

    notify_sidecar_3016_gsheet_change(sheet_id)
    gs_meta = {
        "spreadsheet_id": sheet_id,
        "url_google": f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
        "url_3016": f"http://127.0.0.1:3016/?gsheet={sheet_id}",
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    cfg_path.write_text(json.dumps(gs_meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return gs_meta


def write_sources_configs(
    base_dir: Path,
    data: Dict[str, Any],
    gsheet_id: Optional[str],
    suffix: str = "",
) -> None:
    comp = data["company"]
    common_company = {
        "name": comp["name"],
        "vat": comp["vat"],
        "iban": comp["iban"],
        "bic": comp["bic"],
        "email": comp["email"],
        "pec": comp["pec"],
        "address": comp["address"],
        "phone": comp["phone"],
    }

    order_cols = {
        "order_id": "Codice Ordine",
        "direction": "Tipo",
        "counterparty_name": "Cliente/Fornitore",
        "order_date": "Data Ordine",
        "delivery_date": "Data Consegna",
        "amount_net": "Imponibile",
        "amount_gross": "Totale Ivato",
        "status": "Stato Lavoro",
        "invoice_ref": "Rif. Fattura",
        "notes": "Note",
    }
    due_cols = {
        "due_id": "Codice",
        "title": "Descrizione",
        "due_date": "Scadenza",
        "amount": "Importo",
        "category": "Categoria",
        "status": "Stato",
    }
    excel_rel_path = f"Profilo_1_Excel/Registro_Ordini_Fatture_2026{suffix}.xlsx"
    bank_rel_path = f"Condivisi/Estratto_Conto_Banca{suffix}.csv"
    comm_rel_path = f"Condivisi/Storico_Comunicazioni{suffix}"
    xml_rel_path = f"Profilo_2_Cloud_XML/Fatture_XML{suffix}"
    fallback_rel_path = f"Profilo_2_Cloud_XML/Stato_Fatture_Fallback{suffix}.json"

    bank_cfg = {
        "type": "bank_csv",
        "path": bank_rel_path,
        "delimiter": ";",
        "columns": {
            "payment_id": "ID Movimento",
            "value_date": "Data Valuta",
            "counterparty_hint": "Controparte",
            "amount": "Importo",
            "description": "Causale",
        },
    }

    # Profilo 1: Excel Locale + Banca CSV
    sources_excel = {
        "profile_name": f"locale_excel{suffix}",
        "company": common_company,
        "writeback": {
            "type": "excel",
            "path": excel_rel_path,
            "sheet": "Fatture_Attive",
            "match_col": "Numero Fattura",
            "target_col": "Stato",
        },
        "sources": {
            "counterparties": {"type": "json", "path": "Condivisi/anagrafiche.json"},
            "orders": {
                "type": "excel",
                "path": excel_rel_path,
                "sheet": "Ordini",
                "columns": order_cols,
            },
            "invoices": [
                {
                    "type": "excel",
                    "path": excel_rel_path,
                    "sheet": "Fatture_Attive",
                    "default_direction": "attiva",
                    "columns": {
                        "doc_id": "Numero Fattura",
                        "counterparty_name": "Cliente",
                        "issue_date": "Data Emissione",
                        "due_date": "Scadenza",
                        "amount_gross": "Totale Ivato",
                        "order_ref": "Rif. Ordine",
                        "declared_status": "Stato",
                    },
                },
                {
                    "type": "excel",
                    "path": excel_rel_path,
                    "sheet": "Fatture_Passive",
                    "default_direction": "passiva",
                    "columns": {
                        "doc_id": "Numero Fattura",
                        "counterparty_name": "Fornitore",
                        "issue_date": "Data Emissione",
                        "due_date": "Scadenza",
                        "amount_gross": "Totale Ivato",
                        "order_ref": "Rif. Ordine",
                        "declared_status": "Stato",
                        "iban": "IBAN",
                        "bic": "BIC",
                    },
                },
            ],
            "payments": bank_cfg,
            "recurring_dues": {
                "type": "excel",
                "path": excel_rel_path,
                "sheet": "Scadenze_Fisse",
                "columns": due_cols,
            },
            "comm_history": {"type": "eml_folder", "path": comm_rel_path},
        },
    }
    (base_dir / f"sources_excel{suffix}.json").write_text(
        json.dumps(sources_excel, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # Profilo 2: Google Sheets LIVE + Cartella FatturaPA (.xml / .p7m) + Banca CSV
    ord_sheet = f"Ordini{suffix}"
    stato_sheet = f"Stato_Fatture{suffix}"
    if gsheet_id:
        orders_p2: Dict[str, Any] = {
            "type": "google_sheets",
            "spreadsheet_id": gsheet_id,
            "range": f"{ord_sheet}!A1:J50",
            "columns": order_cols,
        }
        dues_p2: Dict[str, Any] = {
            "type": "google_sheets",
            "spreadsheet_id": gsheet_id,
            "range": "Scadenze_Fisse!A1:F30",
            "columns": due_cols,
        }
        overlay_p2: Dict[str, Any] = {
            "type": "google_sheets",
            "spreadsheet_id": gsheet_id,
            "range": f"{stato_sheet}!A1:E50",
            "doc_col": "Numero Fattura",
            "status_col": "Stato",
        }
        writeback_p2: Dict[str, Any] = {
            "type": "google_sheets",
            "spreadsheet_id": gsheet_id,
            "sheet": stato_sheet,
            "match_col": "Numero Fattura",
            "target_col": "Stato",
        }
    else:
        orders_p2 = {
            "type": "excel",
            "path": excel_rel_path,
            "sheet": "Ordini",
            "columns": order_cols,
        }
        dues_p2 = {
            "type": "excel",
            "path": excel_rel_path,
            "sheet": "Scadenze_Fisse",
            "columns": due_cols,
        }
        overlay_p2 = {
            "type": "json",
            "path": fallback_rel_path,
        }
        writeback_p2 = {}

    sources_cloud = {
        "profile_name": f"cloud_gsheets_xml{suffix}",
        "company": common_company,
        "writeback": writeback_p2,
        "sources": {
            "counterparties": {"type": "json", "path": "Condivisi/anagrafiche.json"},
            "orders": orders_p2,
            "invoices": {
                "type": "fatturapa_folder",
                "path": xml_rel_path,
                "direction_rules": {"my_vat": comp["vat"]},
                "status_overlay": overlay_p2,
            },
            "payments": bank_cfg,
            "recurring_dues": dues_p2,
            "comm_history": {"type": "eml_folder", "path": comm_rel_path},
        },
    }
    (base_dir / f"sources_cloud{suffix}.json").write_text(
        json.dumps(sources_cloud, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def reset_demo(
    base_dir: Path = DEMO_DIR,
    ref_date: Optional[datetime.date] = None,
    skip_gsheet: bool = False,
) -> Dict[str, Any]:
    base_dir = Path(base_dir).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    target_date = ref_date or datetime.date.today()

    # Pulizia vecchie cartelle Output_*
    for old_out in base_dir.glob("Output_*"):
        if old_out.is_dir():
            shutil.rmtree(old_out, ignore_errors=True)

    # Assicura rules.json
    rules_file = base_dir / "rules.json"
    if not rules_file.is_file():
        rules_file.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "company": "Nordica Servizi & Forniture S.r.l.",
                    "rules": {
                        "tolerance_eur": 2.00,
                        "unbilled_order_days": 10,
                        "vip_grace_days": 15,
                        "mora_after_days": 30,
                        "mora_pct": 2.0,
                        "grave_overdue_days": 60,
                        "cooldown_days": 7,
                        "supplier_price_tolerance_eur": 5.00,
                        "cashflow_horizons_days": [7, 15, 30],
                    },
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    # Dataset legacy completo (7/7 trigger)
    data = build_demo_scenario(target_date)
    write_shared_files(base_dir, data)
    xlsx_path = write_profile_1_excel(base_dir, data)
    xml_dir = write_profile_2_fatturapa(base_dir, data)

    # 3 dataset progressivi (_fase1, _fase2, _fase3)
    phase_scenarios = build_phase_scenarios(data, target_date)
    phases_meta: Dict[str, Dict[str, str]] = {}
    for phase_num, phase_data in phase_scenarios.items():
        suffix = f"_fase{phase_num}"
        write_shared_files(base_dir, phase_data, suffix=suffix, write_anagrafiche=False)
        p_xlsx = write_profile_1_excel(base_dir, phase_data, suffix=suffix)
        p_xml = write_profile_2_fatturapa(base_dir, phase_data, suffix=suffix)
        phases_meta[f"fase{phase_num}"] = {
            "excel_file": str(p_xlsx),
            "fatturapa_dir": str(p_xml),
            "sources_excel": str(base_dir / f"sources_excel{suffix}.json"),
            "sources_cloud": str(base_dir / f"sources_cloud{suffix}.json"),
        }

    gs_meta: Optional[Dict[str, Any]] = None
    if not skip_gsheet:
        gs_meta = sync_live_google_sheet(base_dir, data, phase_scenarios=phase_scenarios)

    gsheet_id = gs_meta["spreadsheet_id"] if gs_meta else None
    write_sources_configs(base_dir, data, gsheet_id=gsheet_id)
    for phase_num, phase_data in phase_scenarios.items():
        write_sources_configs(base_dir, phase_data, gsheet_id=gsheet_id, suffix=f"_fase{phase_num}")

    return {
        "ok": True,
        "base_dir": str(base_dir),
        "reference_date": target_date.isoformat(),
        "excel_file": str(xlsx_path),
        "fatturapa_dir": str(xml_dir),
        "gsheet": gs_meta,
        "sources_excel": str(base_dir / "sources_excel.json"),
        "sources_cloud": str(base_dir / "sources_cloud.json"),
        "phases": phases_meta,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Reset 1-clic Demo Riconciliazione Multi-Sorgente")
    parser.add_argument("--base-dir", default=str(DEMO_DIR), help="Directory sandbox demo")
    parser.add_argument("--date", default=None, help="Data riferimento YYYY-MM-DD (default: oggi)")
    parser.add_argument("--skip-gsheet", action="store_true", help="Salta creazione/aggiornamento Google Sheet LIVE")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args(argv)

    ref_dt = parse_date(args.date) if args.date else None
    res = reset_demo(base_dir=Path(args.base_dir), ref_date=ref_dt, skip_gsheet=bool(args.skip_gsheet))
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"✅ Demo resettata alla data {res['reference_date']}")
        print(f"   📁 Profilo 1 (Excel): {res['excel_file']}")
        print(f"   📄 Profilo 2 (FatturaPA XML/.p7m): {res['fatturapa_dir']}")
        if res["gsheet"]:
            print(f"   ☁️ Google Sheet LIVE: {res['gsheet']['url_3016']} (ID: {res['gsheet']['spreadsheet_id']})")
        else:
            print("   ℹ️ Google Sheet LIVE saltato (--skip-gsheet)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
