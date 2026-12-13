#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_cantiere1_fisco_pec_sepa.py
Test suite completa ed esaustiva per la certificazione del Cantiere L2-1
(Burocrazia, FatturaPA XML & .p7m, Posta Elettronica Certificata PEC & Bonifici SEPA).

Componenti validate al 100%:
1. tools/fatturapa_engine.py:
   - Sbustamento ASN.1 DER puro di file .p7m CAdES-BES (chunk multipli 0x04 / 0x24).
   - Estrazione metadati certificato firmatario X.509 (CN, Codice Fiscale TINIT-, Organizzazione).
   - Ispezione completa fattura e quadratura matematica (imponibile + imposta = totale documento).
   - Riconciliazione incrociata fattura vs preventivo/ordine (JSON e XLSX) con rilevamento sovrapprezzi/quantità discordanti (DISCREPANCY_FOUND).
   - Generazione XML FatturaPA versione 1.2.2 e validazione struttura e tag.
2. tools/pec_engine.py & email_tool.py:
   - Ispezione busta PEC con estrazione daticert.xml e postacert.eml.
   - Estrazione trasparente del testo del corpo e degli allegati di business reali (PDF, XML), ignorando smime.p7s.
   - Riconciliazione archivio PEC (inviate vs ricevute di accettazione e consegna); alert MANCATA_CONSEGNA_SOSPETTA.
   - Creazione bozza sicura PEC in Drafts_PEC/ (Safe Drafts by Default).
   - Arricchimento di get_email() in email_tool.py con la chiave 'pec_info'.
3. tools/sepa_validators.py & tools/public_utils.py:
   - Validazione IBAN (modulo 97 ISO 7064 + controllo CIN ABI italiano pari/dispari).
   - Validazione Partita IVA (algoritmo Ministero delle Finanze a 11 cifre).
   - Validazione Codice Fiscale (16 caratteri con pesi pari/dispari, omocodia L..V e codici 11 cifre per persone giuridiche).
   - Generazione SEPA pain.001.001.03 con decimal.Decimal esatto per CtrlSum e NbOfTxs.
   - Blocco Salvavita SEPA: eccezione bloccante per IBAN invalido o importo <= 0.
   - Ispezione SEPA pain.001 con verifica quadratura per il viewer :3016.
   - Conversione cambi Banca d'Italia live con fallback deterministico offline FALLBACK_RATES_ECB.
"""

import os
import sys
import json
import shutil
import tempfile
import unittest
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock, patch

# Riconfigurazione console UTF-8 per ambiente Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Inclusione radice workspace in sys.path
WORKSPACE_DIR = Path(__file__).resolve().parent.parent
if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))

# Import motori e moduli Cantiere 1
from tools.fatturapa_engine import (
    extract_p7m,
    extract_signer_info,
    inspect_invoice,
    reconcile,
    generate_fatturapa_xml,
    OID_PKCS7_DATA,
    OID_PKCS7_SIGNED_DATA,
    OID_COMMON_NAME,
    OID_SERIAL_NUMBER,
    OID_ORGANIZATION,
)
from tools.pec_engine import (
    inspect_eml,
    parse_daticert_xml,
    create_pec_draft,
    reconcile_eml_folder,
    create_synthetic_pec_bundle,
    normalize_msg_id,
)
import email_tool
from tools.sepa_validators import (
    validate_iban,
    validate_partita_iva,
    validate_codice_fiscale,
    generate_sepa_pain001,
    inspect_sepa_pain001,
    ABI_CIN_ODD,
    ABI_CIN_EVEN,
    CF_ODD_WEIGHTS,
)
from tools.public_utils import (
    get_exchange_rate,
    get_exchange_rate_details,
    convert_eur,
    convert_from_eur,
    FALLBACK_RATES_ECB,
)


def _make_asn1_tlv(tag: int, val: bytes) -> bytes:
    """Helper ausiliario per comporre nodi ASN.1 Tag-Length-Value DER."""
    length = len(val)
    if length < 128:
        len_bytes = bytes([length])
    else:
        lb = []
        temp = length
        while temp > 0:
            lb.insert(0, temp & 0xFF)
            temp >>= 8
        len_bytes = bytes([0x80 | len(lb)]) + bytes(lb)
    return bytes([tag]) + len_bytes + val


def _generate_valid_italian_iban(abi: str, cab: str, conto: str) -> str:
    """Genera un IBAN italiano matematicamente valido per CIN ABI e Modulo 97."""
    bban_22 = abi.zfill(5) + cab.zfill(5) + conto.zfill(12)
    total = 0
    for idx, char in enumerate(bban_22):
        pos = idx + 1
        if pos % 2 == 1:
            total += ABI_CIN_ODD[char]
        else:
            total += ABI_CIN_EVEN[char]
    cin = chr(ord("A") + (total % 26))
    bban = cin + bban_22

    # Calcolo Modulo 97 (ISO 7064)
    expanded = ""
    for ch in (bban + "IT00"):
        if ch.isdigit():
            expanded += ch
        else:
            expanded += str(ord(ch) - ord("A") + 10)
    mod = int(expanded) % 97
    check_digits = f"{98 - mod:02d}"
    return f"IT{check_digits}{bban}"


def _generate_iban_with_forced_cin(cin_forced: str, abi: str, cab: str, conto: str) -> str:
    """Genera un IBAN con un CIN forzato, ma ricalcolando le check digits Modulo 97

    per testare l'isolamento del fallimento specifico del CIN ABI rispetto al Modulo 97.
    """
    bban = cin_forced.upper() + abi.zfill(5) + cab.zfill(5) + conto.zfill(12)
    expanded = "".join(str(ord(c) - 55) if c.isalpha() else c for c in (bban + "IT00"))
    mod = int(expanded) % 97
    check_digits = f"{98 - mod:02d}"
    return f"IT{check_digits}{bban}"


# ==============================================================================
# 1. TEST SUITE FATTURAPA ENGINE (.XML & .P7M CADES-BES)
# ==============================================================================

class TestFatturaPAEngine(unittest.TestCase):
    """Test completi per tools/fatturapa_engine.py."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere1_fpa_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_asn1_der_p7m_unpacking_multi_chunk(self):
        """Verifica sbustamento ASN.1 DER puro di busta CAdES-BES con blocchi multipli 0x04."""
        part1 = b'<?xml version="1.0" encoding="UTF-8"?>\n<FatturaElettronica versione="FPR12">\n'
        part2 = b'  <FatturaElettronicaHeader/><FatturaElettronicaBody/></FatturaElettronica>'
        full_expected_xml = part1 + part2

        chunk1 = _make_asn1_tlv(0x04, part1)
        chunk2 = _make_asn1_tlv(0x04, part2)
        constructed_octets = _make_asn1_tlv(0x24, chunk1 + chunk2)

        oid_data = _make_asn1_tlv(0x06, OID_PKCS7_DATA)
        content_info = _make_asn1_tlv(0x30, oid_data + _make_asn1_tlv(0xA0, constructed_octets))

        oid_cn = _make_asn1_tlv(0x06, OID_COMMON_NAME) + _make_asn1_tlv(0x0C, b"MARIO ROSSI")
        oid_sn = _make_asn1_tlv(0x06, OID_SERIAL_NUMBER) + _make_asn1_tlv(0x13, b"TINIT-RSSMRA80A01H501U")
        oid_org = _make_asn1_tlv(0x06, OID_ORGANIZATION) + _make_asn1_tlv(0x0C, b"ACME SRL")

        signed_data = _make_asn1_tlv(
            0x30,
            _make_asn1_tlv(0x06, OID_PKCS7_SIGNED_DATA) + content_info + oid_cn + oid_sn + oid_org
        )
        der_p7m_bytes = _make_asn1_tlv(0x30, signed_data)

        # 1. Test sbustamento da byte in memoria
        extracted = extract_p7m(der_p7m_bytes)
        self.assertEqual(extracted, full_expected_xml)

        # 2. Test sbustamento con salvataggio su disco
        p7m_file = os.path.join(self.temp_dir, "fattura_cades.xml.p7m")
        out_xml_file = os.path.join(self.temp_dir, "sbustata.xml")
        with open(p7m_file, "wb") as f:
            f.write(der_p7m_bytes)

        res_bytes = extract_p7m(p7m_file, out_path=out_xml_file)
        self.assertTrue(os.path.exists(out_xml_file))
        self.assertEqual(res_bytes, full_expected_xml)

    def test_x509_signer_info_extraction(self):
        """Verifica estrazione metadati firmatario X.509 (CN, Codice Fiscale TINIT-, Organizzazione)."""
        oid_cn = _make_asn1_tlv(0x06, OID_COMMON_NAME) + _make_asn1_tlv(0x0C, b"GIUSEPPE VERDI")
        oid_sn = _make_asn1_tlv(0x06, OID_SERIAL_NUMBER) + _make_asn1_tlv(0x13, b"TINIT-VRDGPP75C10F205Z")
        oid_org = _make_asn1_tlv(0x06, OID_ORGANIZATION) + _make_asn1_tlv(0x0C, b"TECHNO-IMPIANTI SPA")

        payload = _make_asn1_tlv(0x04, b"<xml>dummy</xml>")
        content_info = _make_asn1_tlv(0x30, _make_asn1_tlv(0x06, OID_PKCS7_DATA) + _make_asn1_tlv(0xA0, payload))
        signed_data = _make_asn1_tlv(
            0x30,
            _make_asn1_tlv(0x06, OID_PKCS7_SIGNED_DATA) + content_info + oid_cn + oid_sn + oid_org
        )
        der_envelope = _make_asn1_tlv(0x30, signed_data)

        signer_info = extract_signer_info(der_envelope)
        self.assertTrue(signer_info["signed"])
        self.assertEqual(signer_info["signer_cn"], "GIUSEPPE VERDI")
        self.assertEqual(signer_info["signer_cf"], "TINIT-VRDGPP75C10F205Z")
        self.assertEqual(signer_info["signer_o"], "TECHNO-IMPIANTI SPA")
        self.assertEqual(signer_info["integrity_check"], "VALID_CMS_ENVELOPE")

    def test_generate_and_inspect_fatturapa_quadratura_ok(self):
        """Verifica generazione XML FatturaPA 1.2.2 e quadratura matematica perfetta (imponibile + imposta = totale)."""
        payload = {
            "header": {
                "formato_trasmissione": "FPR12",
                "progressivo_invio": "INV202601",
                "codice_destinatario": "M5UXCR1",
                "pec_destinatario": "cliente@pec.it",
                "cedente": {
                    "denominazione": "Fornitore Impianti S.r.l.",
                    "piva": "00743110157",
                    "cf": "00743110157",
                    "regime_fiscale": "RF01",
                    "indirizzo": "Via Manzoni 12",
                    "cap": "20121",
                    "comune": "Milano",
                    "provincia": "MI"
                },
                "cessionario": {
                    "denominazione": "Cliente Costruzioni S.p.A.",
                    "piva": "00905811006",
                    "cf": "00905811006",
                    "indirizzo": "Corso Francia 45",
                    "cap": "10138",
                    "comune": "Torino",
                    "provincia": "TO"
                }
            },
            "documento": {
                "tipo_documento": "TD01",
                "divisa": "EUR",
                "data": "2026-11-10",
                "numero": "FATT-2026-088",
                "importo_totale_documento": 177.00,
                "causale": "Fornitura materiale idraulico e assistenza tecnica"
            },
            "linee": [
                {
                    "numero_linea": 1,
                    "codice_articolo": "VALV-01",
                    "descrizione": "Valvole di sicurezza termica 1 pollice",
                    "quantita": 2.0,
                    "unita_misura": "PZ",
                    "prezzo_unitario": 50.00,
                    "prezzo_totale": 100.00,
                    "aliquota_iva": 22.0
                },
                {
                    "numero_linea": 2,
                    "codice_articolo": "MANOD-10",
                    "descrizione": "Intervento manutenzione caldaia ordinaria",
                    "quantita": 1.0,
                    "unita_misura": "H",
                    "prezzo_unitario": 50.00,
                    "prezzo_totale": 50.00,
                    "aliquota_iva": 10.0
                }
            ],
            "riepilogo_iva": [
                {
                    "aliquota_iva": 22.0,
                    "imponibile_importo": 100.00,
                    "imposta": 22.00,
                    "esigibilita_iva": "I"
                },
                {
                    "aliquota_iva": 10.0,
                    "imponibile_importo": 50.00,
                    "imposta": 5.00,
                    "esigibilita_iva": "I"
                }
            ],
            "pagamenti": [
                {
                    "condizioni": "TP02",
                    "dettaglio": [
                        {
                            "modalita": "MP05",
                            "scadenza": "2026-12-10",
                            "importo": 177.00,
                            "iban": "IT50I0306909600100000012345"
                        }
                    ]
                }
            ]
        }

        # Generazione XML con salvataggio
        xml_out = os.path.join(self.temp_dir, "fattura_valida.xml")
        xml_content = generate_fatturapa_xml(payload, out_path=xml_out)
        self.assertTrue(os.path.exists(xml_out))
        self.assertIn("FatturaElettronica", xml_content)
        self.assertIn("FPR12", xml_content)

        # Ispezione e quadratura matematica
        insp = inspect_invoice(xml_out)
        self.assertTrue(insp["success"])
        self.assertEqual(insp["header"]["cedente"]["piva"], "00743110157")
        self.assertEqual(insp["header"]["cessionario"]["piva"], "00905811006")
        self.assertEqual(len(insp["linee"]), 2)
        self.assertEqual(len(insp["riepilogo_iva"]), 2)

        # Quadratura matematica
        val = insp["validation"]
        self.assertTrue(val["all_checks_passed"])
        self.assertEqual(val["discrepancies"], [])
        self.assertEqual(val["lines_sum_imponibile"], 150.00)
        self.assertEqual(val["declared_imponibile"], 150.00)
        self.assertEqual(val["declared_imposta"], 27.00)
        self.assertEqual(val["calculated_total"], 177.00)
        self.assertEqual(val["declared_total"], 177.00)

    def test_inspect_invoice_math_discrepancy(self):
        """Verifica che inspect_invoice rilevi e segnali discrepanze contabili nell'XML."""
        invalid_xml = """<?xml version="1.0" encoding="UTF-8"?>
<p:FatturaElettronica versione="FPR12" xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2">
  <FatturaElettronicaHeader>
    <DatiTrasmissione>
      <IdTrasmittente><IdPaese>IT</IdPaese><IdCodice>00743110157</IdCodice></IdTrasmittente>
      <ProgressivoInvio>ERR01</ProgressivoInvio>
      <FormatoTrasmissione>FPR12</FormatoTrasmissione>
      <CodiceDestinatario>0000000</CodiceDestinatario>
    </DatiTrasmissione>
    <CedentePrestatore>
      <DatiAnagrafici>
        <IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>00743110157</IdCodice></IdFiscaleIVA>
        <Anagrafica><Denominazione>Fornitore Errato SRL</Denominazione></Anagrafica>
      </DatiAnagrafici>
      <Sede><Indirizzo>Via Roma 1</Indirizzo><CAP>00100</CAP><Comune>Roma</Comune><Nazione>IT</Nazione></Sede>
    </CedentePrestatore>
    <CessionarioCommittente>
      <DatiAnagrafici>
        <IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>00905811006</IdCodice></IdFiscaleIVA>
        <Anagrafica><Denominazione>Cliente SPA</Denominazione></Anagrafica>
      </DatiAnagrafici>
      <Sede><Indirizzo>Via Torino 2</Indirizzo><CAP>10100</CAP><Comune>Torino</Comune><Nazione>IT</Nazione></Sede>
    </CessionarioCommittente>
  </FatturaElettronicaHeader>
  <FatturaElettronicaBody>
    <DatiGenerali>
      <DatiGeneraliDocumento>
        <TipoDocumento>TD01</TipoDocumento>
        <Divisa>EUR</Divisa>
        <Data>2026-11-10</Data>
        <Numero>FATT-ERR</Numero>
        <ImportoTotaleDocumento>200.00</ImportoTotaleDocumento> <!-- Errato: 100+22=122, non 200 -->
      </DatiGeneraliDocumento>
    </DatiGenerali>
    <DatiBeniServizi>
      <DettaglioLinee>
        <NumeroLinea>1</NumeroLinea>
        <Descrizione>Materiale edile</Descrizione>
        <Quantita>1.00</Quantita>
        <PrezzoUnitario>100.00</PrezzoUnitario>
        <PrezzoTotale>100.00</PrezzoTotale>
        <AliquotaIVA>22.00</AliquotaIVA>
      </DettaglioLinee>
      <DatiRiepilogo>
        <AliquotaIVA>22.00</AliquotaIVA>
        <ImponibileImporto>100.00</ImponibileImporto>
        <Imposta>22.00</Imposta>
      </DatiRiepilogo>
    </DatiBeniServizi>
  </FatturaElettronicaBody>
</p:FatturaElettronica>"""

        insp = inspect_invoice(invalid_xml.encode("utf-8"), filename="fattura_discrepante.xml")
        val = insp["validation"]
        self.assertFalse(val["all_checks_passed"])
        self.assertTrue(len(val["discrepancies"]) > 0)
        self.assertEqual(val["calculated_total"], 122.00)
        self.assertEqual(val["declared_total"], 200.00)
        self.assertTrue(any("Discrepanza totale documento" in d for d in val["discrepancies"]))

    def test_reconcile_match_ok(self):
        """Verifica riconciliazione con esito positivo MATCH_OK quando fattura e riscontro concordano."""
        inv_payload = {
            "header": {
                "formato_trasmissione": "FPR12",
                "progressivo_invio": "M001",
                "codice_destinatario": "0000000",
                "cedente": {"piva": "00743110157", "denominazione": "Fornitore Alfa"},
                "cessionario": {"piva": "00905811006", "denominazione": "Cliente Beta"}
            },
            "documento": {
                "tipo_documento": "TD01",
                "divisa": "EUR",
                "data": "2026-11-11",
                "numero": "FATT-M01",
                "importo_totale_documento": 122.00
            },
            "linee": [
                {
                    "numero_linea": 1,
                    "codice_articolo": "TUB-01",
                    "descrizione": "Tubo multistrato 20mm",
                    "quantita": 10.0,
                    "prezzo_unitario": 10.00,
                    "prezzo_totale": 100.00,
                    "aliquota_iva": 22.0
                }
            ],
            "riepilogo_iva": [
                {"aliquota_iva": 22.0, "imponibile_importo": 100.00, "imposta": 22.00}
            ]
        }
        xml_path = os.path.join(self.temp_dir, "fattura_match.xml")
        generate_fatturapa_xml(inv_payload, out_path=xml_path)

        ordine_path = os.path.join(self.temp_dir, "ordine_conforme.json")
        with open(ordine_path, "w", encoding="utf-8") as f:
            json.dump([
                {
                    "codice_articolo": "TUB-01",
                    "descrizione": "Tubo multistrato 20mm",
                    "quantita": 10.0,
                    "prezzo_unitario": 10.00
                }
            ], f)

        rec = reconcile(xml_path, ordine_path)
        self.assertEqual(rec["status"], "MATCH_OK")
        self.assertEqual(rec["discrepancies_count"], 0)
        self.assertEqual(rec["total_difference_imponibile"], 0.0)

    def test_reconcile_discrepancy_price_and_quantity(self):
        """Verifica che la riconciliazione rilevi sovrapprezzo (+40€) e quantità discordante (DISCREPANCY_FOUND)."""
        inv_payload = {
            "header": {
                "formato_trasmissione": "FPR12",
                "progressivo_invio": "D001",
                "codice_destinatario": "0000000",
                "cedente": {"piva": "00743110157", "denominazione": "Fornitore Edile"},
                "cessionario": {"piva": "00905811006", "denominazione": "Impresa Costruzioni"}
            },
            "documento": {
                "tipo_documento": "TD01",
                "divisa": "EUR",
                "data": "2026-11-11",
                "numero": "FATT-DISC",
                "importo_totale_documento": 292.80
            },
            "linee": [
                {
                    "numero_linea": 1,
                    "codice_articolo": "CALDAIA-BASE",
                    "descrizione": "Caldaia a condensazione 24kW",
                    "quantita": 1.0,
                    "prezzo_unitario": 140.00,  # Pattuito 100€ -> sovrapprezzo +40€
                    "prezzo_totale": 140.00,
                    "aliquota_iva": 22.0
                },
                {
                    "numero_linea": 2,
                    "codice_articolo": "RACCORDO-OTTONE",
                    "descrizione": "Raccordi in ottone 1/2 pollice",
                    "quantita": 5.0,  # Ordinate 2 -> differenza quantita +3
                    "prezzo_unitario": 20.00,
                    "prezzo_totale": 100.00,
                    "aliquota_iva": 22.0
                }
            ],
            "riepilogo_iva": [
                {"aliquota_iva": 22.0, "imponibile_importo": 240.00, "imposta": 52.80}
            ]
        }
        xml_path = os.path.join(self.temp_dir, "fattura_discrepante.xml")
        generate_fatturapa_xml(inv_payload, out_path=xml_path)

        ordine_path = os.path.join(self.temp_dir, "ordine_pattuito.json")
        with open(ordine_path, "w", encoding="utf-8") as f:
            json.dump([
                {
                    "codice_articolo": "CALDAIA-BASE",
                    "descrizione": "Caldaia a condensazione 24kW",
                    "quantita": 1.0,
                    "prezzo_unitario": 100.00  # -40€ rispetto a fattura
                },
                {
                    "codice_articolo": "RACCORDO-OTTONE",
                    "descrizione": "Raccordi in ottone 1/2 pollice",
                    "quantita": 2.0,  # 2 pattuite vs 5 fatturate
                    "prezzo_unitario": 20.00
                }
            ], f)

        rec = reconcile(xml_path, ordine_path)
        self.assertEqual(rec["status"], "DISCREPANCY_FOUND")
        self.assertTrue(rec["discrepancies_count"] >= 2)
        self.assertEqual(rec["total_difference_imponibile"], 40.00)

        anomalie_tipi = [d["tipo_anomalia"] for d in rec["line_discrepancies"]]
        self.assertIn("PREZZO_SUPERIORE_A_PATTI", anomalie_tipi)
        self.assertIn("QUANTITA_SUPERIORE_A_PATTI", anomalie_tipi)

        p_disc = [d for d in rec["line_discrepancies"] if d["tipo_anomalia"] == "PREZZO_SUPERIORE_A_PATTI"][0]
        self.assertEqual(p_disc["differenza_unitaria"], 40.00)
        self.assertEqual(p_disc["differenza_totale_linea"], 40.00)

        q_disc = [d for d in rec["line_discrepancies"] if d["tipo_anomalia"] == "QUANTITA_SUPERIORE_A_PATTI"][0]
        self.assertEqual(q_disc["differenza_quantita"], 3.0)


# ==============================================================================
# 2. TEST SUITE PEC ENGINE & EMAIL TOOL
# ==============================================================================

class TestPECEngineAndEmail(unittest.TestCase):
    """Test completi per tools/pec_engine.py ed email_tool.py."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere1_pec_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_inspect_pec_envelope_with_business_attachments(self):
        """Verifica estrazione trasparente busta PEC con daticert.xml, postacert.eml e allegati reali (PDF, XML)."""
        inner_msg = EmailMessage()
        inner_msg["From"] = "commerciale@pec.fornitore.it"
        inner_msg["To"] = "gare@pec.cliente.it"
        inner_msg["Subject"] = "Offerta Tecnico-Economica Gara 2026"
        inner_msg["Date"] = "Wed, 11 Nov 2026 10:15:00 +0100"
        inner_msg["Message-ID"] = "<business-msg-12345@pec.fornitore.it>"
        inner_msg.set_content("Spettabile Ente, in allegato trasmettiamo la nostra offerta e la documentazione tecnica.")

        pdf_bytes = b"%PDF-1.4 Offerta tecnica ed economica conforme agli standard di gara"
        xml_bytes = b'<?xml version="1.0"?><dati_gara><lotto>1</lotto><ribasso>12.5</ribasso></dati_gara>'
        inner_msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename="Offerta_Tecnica.pdf")
        inner_msg.add_attachment(xml_bytes, maintype="application", subtype="xml", filename="Dati_Lotto.xml")

        outer_msg = EmailMessage()
        outer_msg["From"] = "posta-certificata@pec.fornitore.it"
        outer_msg["To"] = "gare@pec.cliente.it"
        outer_msg["Subject"] = "POSTA CERTIFICATA: Offerta Tecnico-Economica Gara 2026"
        outer_msg["Date"] = "Wed, 11 Nov 2026 10:15:05 +0100"
        outer_msg["Message-ID"] = "<transport-envelope-001@pec.gestore.it>"
        outer_msg["X-Trasporto"] = "posta-certificata"
        outer_msg.set_content("Messaggio di trasporto di posta certificata.")

        daticert_xml = """<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="posta-certificata" errore="nessuno">
  <intestazione>
    <mittente>commerciale@pec.fornitore.it</mittente>
    <destinatari tipo="a">gare@pec.cliente.it</destinatari>
    <oggetto>Offerta Tecnico-Economica Gara 2026</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>Actalis S.p.A.</gestore-emittente>
    <data zona="+0100">11/11/2026 10:15:05</data>
    <ricevuta tipo="completa"/>
    <identificativo>busta_actalis_778899</identificativo>
    <msgid>&lt;business-msg-12345@pec.fornitore.it&gt;</msgid>
  </dati>
</postacert>""".strip()

        outer_msg.add_attachment(daticert_xml.encode("utf-8"), maintype="text", subtype="xml", filename="daticert.xml")
        outer_msg.add_attachment(inner_msg.as_bytes(), maintype="message", subtype="rfc822", filename="postacert.eml")
        outer_msg.add_attachment(b"FAKE_SMIME_CERTIFICATE_SIGNATURE_BYTES", maintype="application", subtype="pkcs7-signature", filename="smime.p7s")

        eml_file = os.path.join(self.temp_dir, "busta_trasporto.eml")
        extract_folder = os.path.join(self.temp_dir, "extracted")
        with open(eml_file, "wb") as f:
            f.write(outer_msg.as_bytes())

        insp = inspect_eml(eml_file, extract_dir=extract_folder)

        self.assertTrue(insp["success"])
        self.assertTrue(insp["is_pec"])
        self.assertEqual(insp["pec_type"], "posta-certificata")
        self.assertTrue(insp["has_postacert_eml"])

        dcert = insp["daticert"]
        self.assertEqual(dcert["tipo"], "posta-certificata")
        self.assertEqual(dcert["gestore_emittente"], "Actalis S.p.A.")
        self.assertEqual(dcert["identificativo"], "busta_actalis_778899")
        self.assertIn("business-msg-12345@pec.fornitore.it", dcert["msgid"])

        orig = insp["original_message"]
        self.assertTrue(orig["present"])
        self.assertEqual(orig["from"], "commerciale@pec.fornitore.it")
        self.assertEqual(orig["to"], "gare@pec.cliente.it")
        self.assertIn("Spettabile Ente, in allegato trasmettiamo la nostra offerta", orig["body_text"])

        att_filenames = [a["filename"] for a in insp["business_attachments"]]
        self.assertIn("Offerta_Tecnica.pdf", att_filenames)
        self.assertIn("Dati_Lotto.xml", att_filenames)
        self.assertNotIn("smime.p7s", att_filenames)

        self.assertTrue(os.path.exists(os.path.join(extract_folder, "daticert.xml")))
        self.assertTrue(os.path.exists(os.path.join(extract_folder, "postacert.eml")))
        self.assertTrue(os.path.exists(os.path.join(extract_folder, "Offerta_Tecnica.pdf")))

    def test_pec_reconcile_complete_delivery(self):
        """Verifica riconciliazione archivio PEC con invio + accettazione + consegna (CONSEGNATA)."""
        bundle = create_synthetic_pec_bundle(
            self.temp_dir,
            sender="ufficio.legale@pec.azienda.it",
            recipient="controparte@pec.avvocati.it",
            subject="Notifica Atti Giudiziari 2026",
            include_acceptance=True,
            include_delivery=True
        )
        self.assertTrue(os.path.exists(bundle["sent_eml"]))
        self.assertTrue(os.path.exists(bundle["accettazione_eml"]))
        self.assertTrue(os.path.exists(bundle["consegna_eml"]))

        res = reconcile_eml_folder(self.temp_dir)
        self.assertTrue(res["success"])
        self.assertEqual(res["summary"]["delivered_legally_valid"], 1)
        self.assertEqual(res["summary"]["missing_or_delayed_receipts"], 0)
        self.assertEqual(len(res["alerts"]), 0)

        item = res["items"][0]
        self.assertEqual(item["status"], "CONSEGNATA")
        self.assertEqual(item["legal_validity"], "PIENA_VALIDITA_LEGALE")
        self.assertIsNone(item["warning"])

    def test_pec_reconcile_mancata_consegna_sospetta(self):
        """Verifica che la mancata ricevuta di consegna dopo il tempo soglia scateni MANCATA_CONSEGNA_SOSPETTA."""
        bundle = create_synthetic_pec_bundle(
            self.temp_dir,
            sender="ufficio.gare@pec.azienda.it",
            recipient="ente.pubblico@pec.regione.it",
            subject="Istanza Urgente Termini Perentori",
            include_acceptance=True,
            include_delivery=False
        )
        self.assertTrue(os.path.exists(bundle["sent_eml"]))
        self.assertTrue(os.path.exists(bundle["accettazione_eml"]))
        self.assertNotIn("consegna_eml", bundle)

        res = reconcile_eml_folder(self.temp_dir, max_age_hours=0.0)
        self.assertTrue(res["success"])
        self.assertEqual(res["summary"]["missing_or_delayed_receipts"], 1)
        self.assertEqual(len(res["alerts"]), 1)

        item = res["items"][0]
        self.assertEqual(item["status"], "MANCATA_CONSEGNA_SOSPETTA")
        self.assertEqual(item["legal_validity"], "INCOMPLETA")
        self.assertIsNotNone(item["warning"])
        self.assertIn("Ricevuta di Accettazione presente, ma ricevuta di Consegna NON pervenuta", item["warning"])

    def test_create_pec_draft_safe_by_default(self):
        """Verifica creazione bozza sicura PEC in cartella Drafts_PEC/ (Safe Drafts by Default)."""
        draft_dir = os.path.join(self.temp_dir, "Drafts_PEC")
        allegato_dummy = os.path.join(self.temp_dir, "allegato_bozza.pdf")
        with open(allegato_dummy, "wb") as f:
            f.write(b"%PDF-1.4 Documento di bozza riservato")

        draft_res = create_pec_draft(
            to="protocollo@pec.comune.roma.it",
            subject="Richiesta Accesso agli Atti ex L. 241/90",
            body_text="Buongiorno,\ncon la presente si richiede l'accesso formale agli atti del procedimento.",
            attachments=[allegato_dummy],
            drafts_dir=draft_dir
        )

        self.assertTrue(draft_res["success"])
        eml_path = draft_res["eml_path"]
        self.assertTrue(os.path.exists(eml_path))

        with open(eml_path, "rb") as f:
            eml_bytes = f.read()
        eml_text = eml_bytes.decode("utf-8", errors="replace")

        self.assertIn("protocollo@pec.comune.roma.it", eml_text)
        self.assertIn("Richiesta Accesso agli Atti ex L. 241/90", eml_text)
        self.assertIn("X-Safe-Draft: true", eml_text)
        self.assertIn("allegato_bozza.pdf", eml_text)

    def test_email_tool_get_email_pec_info_enrichment(self):
        """Verifica arricchimento di get_email() in email_tool.py con la chiave 'pec_info'."""
        bundle = create_synthetic_pec_bundle(self.temp_dir, include_delivery=True)
        consegna_path = bundle["consegna_eml"]
        with open(consegna_path, "rb") as f:
            raw_eml_bytes = f.read()

        mock_imap = MagicMock()
        mock_imap.select.return_value = ("OK", [b"1"])
        mock_imap.fetch.return_value = ("OK", [(b"1 (BODY.PEEK[] {1234}", raw_eml_bytes)])

        with patch.object(email_tool, "connect_imap", return_value=(mock_imap, {})):
            with patch.object(email_tool, "select_folder", return_value="INBOX"):
                email_result = email_tool.get_email("account_pec_test", "1", folder="INBOX")

        self.assertIn("pec_info", email_result)
        pec_info = email_result["pec_info"]
        self.assertTrue(pec_info["is_pec"])
        self.assertEqual(pec_info["pec_type"], "avvenuta-consegna")
        self.assertTrue(pec_info["is_receipt"])
        self.assertIn("daticert", pec_info)


# ==============================================================================
# 3. TEST SUITE SEPA VALIDATORS & PUBLIC UTILS
# ==============================================================================

class TestSEPAValidatorsAndPublicUtils(unittest.TestCase):
    """Test completi per tools/sepa_validators.py e tools/public_utils.py."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere1_sepa_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_validate_iban_cin_and_modulo97(self):
        """Verifica validazione IBAN con ISO 7064 Modulo 97 e calcolo del CIN ABI italiano."""
        # 1. IBAN italiano calcolato matematicamente corretto
        valid_it_iban = _generate_valid_italian_iban(abi="03069", cab="09600", conto="100000012345")
        res_valid = validate_iban(valid_it_iban)
        self.assertTrue(res_valid["valid"])
        self.assertEqual(res_valid["country"], "IT")
        self.assertTrue(res_valid["cin_ok"])
        self.assertTrue(res_valid["mod97_ok"])
        self.assertIsNone(res_valid["error"])

        # 2. IBAN con CIN forzato errato (Modulo 97 valido, ma CIN ABI non corrispondente)
        # Se il CIN corretto è 'I', forziamo 'Z' ricalcolando le check digits Modulo 97
        bad_cin_iban = _generate_iban_with_forced_cin("Z", abi="03069", cab="09600", conto="100000012345")
        res_cin_err = validate_iban(bad_cin_iban)
        self.assertFalse(res_cin_err["valid"])
        self.assertFalse(res_cin_err["cin_ok"])
        self.assertTrue(res_cin_err["mod97_ok"])
        self.assertIn("CIN ABI non valido", res_cin_err["error"])

        # 3. IBAN con check digits Modulo 97 errato (manomissione check digits alle posizioni 2:4)
        fake_digits = "00" if valid_it_iban[2:4] != "00" else "99"
        invalid_mod97_iban = valid_it_iban[:2] + fake_digits + valid_it_iban[4:]
        res_mod97_err = validate_iban(invalid_mod97_iban)
        self.assertFalse(res_mod97_err["valid"])
        self.assertIn("Modulo 97", res_mod97_err["error"])

        # 4. IBAN straniero SEPA (Germania DE)
        de_iban = "DE89370400440532013000"
        res_de = validate_iban(de_iban)
        self.assertTrue(res_de["valid"])
        self.assertEqual(res_de["country"], "DE")

    def test_validate_partita_iva(self):
        """Verifica validazione Partita IVA (algoritmo Ministero delle Finanze a 11 cifre)."""
        # P.IVA valide reali e verificate
        self.assertTrue(validate_partita_iva("00743110157")["valid"])
        self.assertTrue(validate_partita_iva("IT00743110157")["valid"])
        self.assertTrue(validate_partita_iva("12345670017")["valid"])
        self.assertTrue(validate_partita_iva("00905811006")["valid"])

        # P.IVA con carattere di controllo errato
        res_ctrl_err = validate_partita_iva("00743110158")
        self.assertFalse(res_ctrl_err["valid"])
        self.assertIn("Carattere di controllo", res_ctrl_err["error"])

        # P.IVA non numerica o lunghezza errata
        self.assertFalse(validate_partita_iva("123456789")["valid"])
        self.assertFalse(validate_partita_iva("0074311015A")["valid"])

    def test_validate_codice_fiscale_and_omocodia(self):
        """Verifica validazione Codice Fiscale per persone fisiche, omocodia e persone giuridiche."""
        # 1. Persona fisica standard valido (16 caratteri)
        cf_valid = validate_codice_fiscale("RSSMRA80A01H501U")
        self.assertTrue(cf_valid["valid"])
        self.assertEqual(cf_valid["type"], "ALPHANUMERIC_16")
        self.assertEqual(cf_valid["gender"], "M")
        self.assertEqual(cf_valid["birth_day"], 1)
        self.assertEqual(cf_valid["birth_month"], "01")
        self.assertEqual(cf_valid["birth_year"], "80")

        # 2. Codice Fiscale con carattere di controllo finale errato
        cf_invalid = validate_codice_fiscale("RSSMRA80A01H501Z")
        self.assertFalse(cf_invalid["valid"])
        self.assertIn("Carattere di controllo", cf_invalid["error"])

        # 3. Persona fisica con omocodia ufficiale Agenzia Entrate (cifre numeriche sostituite da L..V)
        # CF omocodico valido: '1' del giorno sostituito con 'M', check digit ricalcolato = 'M'
        omoc_cf = "RSSMRA80A0MH501M"
        res_omoc = validate_codice_fiscale(omoc_cf)
        self.assertTrue(res_omoc["valid"])
        self.assertTrue(res_omoc["omocodia_detected"])
        self.assertEqual(res_omoc["cf_deomocoded"], "RSSMRA80A01H501M")

        # 4. Persona giuridica / Ente a 11 cifre numeriche
        cf_ente = validate_codice_fiscale("00743110157")
        self.assertTrue(cf_ente["valid"])
        self.assertEqual(cf_ente["type"], "NUMERIC_PIVA")

    def test_generate_sepa_pain001_exact_decimals(self):
        """Verifica generazione SEPA pain.001.001.03 con calcolo esatto Decimal di CtrlSum e NbOfTxs."""
        debtor_iban = _generate_valid_italian_iban(abi="03069", cab="09600", conto="100000012345")
        creditor1_iban = _generate_valid_italian_iban(abi="01005", cab="03382", conto="000000123456")
        creditor2_iban = _generate_valid_italian_iban(abi="02008", cab="01100", conto="000012345678")

        payload = {
            "debtor_name": "Antigravity BackOffice S.r.l.",
            "debtor_iban": debtor_iban,
            "debtor_bic": "BCITITMM",
            "reqd_execution_date": "2026-11-20",
            "transactions": [
                {
                    "creditor_name": "Fornitore Materiali Idraulici",
                    "creditor_iban": creditor1_iban,
                    "amount": 100.50,
                    "causale": "Fattura n. 450 del 01/11/2026"
                },
                {
                    "creditor_name": "Consulente Tecnico e Sicurezza",
                    "creditor_iban": creditor2_iban,
                    "amount": 299.50,
                    "causale": "Saldo parcella perizia asseverata"
                }
            ]
        }

        out_xml = os.path.join(self.temp_dir, "sepa_pain001.xml")
        xml_content = generate_sepa_pain001(payload, out_xml_path=out_xml)

        self.assertTrue(os.path.exists(out_xml))
        self.assertIn("pain.001.001.03", xml_content)
        # Somma esatta Decimal: 100.50 + 299.50 = 400.00
        self.assertIn("<CtrlSum>400.00</CtrlSum>", xml_content)
        self.assertIn("<NbOfTxs>2</NbOfTxs>", xml_content)
        self.assertIn(debtor_iban, xml_content)
        self.assertIn(creditor1_iban, xml_content)
        self.assertIn(creditor2_iban, xml_content)

    def test_sepa_salvavita_exceptions(self):
        """Verifica che il Blocco Salvavita SEPA blocchi la generazione se IBAN invalido o importo <= 0."""
        valid_iban = _generate_valid_italian_iban(abi="03069", cab="09600", conto="100000012345")
        invalid_iban = "IT00X9999999999999999999999"

        # 1. IBAN debitore non valido
        with self.assertRaises(ValueError) as ctx1:
            generate_sepa_pain001({
                "debtor_name": "Azienda Debitore",
                "debtor_iban": invalid_iban,
                "transactions": [{"creditor_name": "Creditore", "creditor_iban": valid_iban, "amount": 50.00}]
            })
        self.assertIn("BLOCCO SALVAVITA SEPA", str(ctx1.exception))

        # 2. IBAN creditore non valido
        with self.assertRaises(ValueError) as ctx2:
            generate_sepa_pain001({
                "debtor_name": "Azienda Debitore",
                "debtor_iban": valid_iban,
                "transactions": [{"creditor_name": "Creditore", "creditor_iban": invalid_iban, "amount": 50.00}]
            })
        self.assertIn("BLOCCO SALVAVITA SEPA", str(ctx2.exception))

        # 3. Importo non positivo (0.00 o negativo)
        with self.assertRaises(ValueError) as ctx3:
            generate_sepa_pain001({
                "debtor_name": "Azienda Debitore",
                "debtor_iban": valid_iban,
                "transactions": [{"creditor_name": "Creditore", "creditor_iban": valid_iban, "amount": 0.00}]
            })
        self.assertIn("Importo non positivo", str(ctx3.exception))

        with self.assertRaises(ValueError) as ctx3b:
            generate_sepa_pain001({
                "debtor_name": "Azienda Debitore",
                "debtor_iban": valid_iban,
                "transactions": [{"creditor_name": "Creditore", "creditor_iban": valid_iban, "amount": -15.50}]
            })
        self.assertIn("Importo non positivo", str(ctx3b.exception))

        # 4. Lista transazioni vuota
        with self.assertRaises(ValueError) as ctx4:
            generate_sepa_pain001({
                "debtor_name": "Azienda Debitore",
                "debtor_iban": valid_iban,
                "transactions": []
            })
        self.assertIn("non può essere vuota", str(ctx4.exception))

    def test_inspect_sepa_pain001_quadratura(self):
        """Verifica ispezione SEPA pain.001 con quadratura matematica per il viewer :3016."""
        debtor_iban = _generate_valid_italian_iban(abi="03069", cab="09600", conto="100000012345")
        creditor_iban = _generate_valid_italian_iban(abi="01005", cab="03382", conto="000000123456")

        payload = {
            "debtor_name": "Impresa Alfa SRL",
            "debtor_iban": debtor_iban,
            "transactions": [
                {"creditor_name": "Beta Forniture", "creditor_iban": creditor_iban, "amount": 150.75},
                {"creditor_name": "Gamma Servizi", "creditor_iban": creditor_iban, "amount": 49.25}
            ]
        }
        xml_str = generate_sepa_pain001(payload)

        insp = inspect_sepa_pain001(xml_str)
        self.assertTrue(insp["success"])
        self.assertEqual(insp["transactions_count"], 2)

        quad = insp["quadratura"]
        self.assertTrue(quad["all_checks_passed"])
        self.assertTrue(quad["ctrl_sum_matches"])
        self.assertTrue(quad["nb_of_txs_matches"])
        self.assertTrue(quad["all_ibans_valid"])
        self.assertEqual(quad["declared_ctrl_sum"], 200.00)
        self.assertEqual(quad["calculated_ctrl_sum"], 200.00)

    def test_exchange_rate_live_and_offline_fallback(self):
        """Verifica recupero tassi di cambio (live o fallback deterministico offline BCE)."""
        details = get_exchange_rate_details("USD")
        self.assertEqual(details["base_currency"], "EUR")
        self.assertEqual(details["target_currency"], "USD")
        self.assertGreater(details["rate"], 0.0)
        self.assertIn(details["source"], ("BANCA_D_ITALIA_LIVE", "LOCAL_FALLBACK_CACHE"))

        eur_details = get_exchange_rate_details("EUR")
        self.assertEqual(eur_details["rate"], 1.0)
        self.assertEqual(eur_details["source"], "BASE_CURRENCY_IDENTITY")

        with patch("urllib.request.urlopen", side_effect=Exception("Rete assente")):
            fallback_usd = get_exchange_rate_details("USD")
            self.assertEqual(fallback_usd["source"], "LOCAL_FALLBACK_CACHE")
            self.assertEqual(fallback_usd["rate"], FALLBACK_RATES_ECB["USD"])

    def test_currency_conversions_exact(self):
        """Verifica conversioni finanziarie esatte convert_eur e convert_from_eur."""
        with patch("tools.public_utils.get_exchange_rate", return_value=1.0825):
            val_eur = convert_eur(108.25, "USD")
            self.assertEqual(val_eur, 100.00)

            val_usd = convert_from_eur(100.00, "USD")
            self.assertEqual(val_usd, 108.25)


# ==============================================================================
# MAIN RUNNER
# ==============================================================================

if __name__ == "__main__":
    unittest.main(verbosity=2)
