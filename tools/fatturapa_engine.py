#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/fatturapa_engine.py - Motore FatturaPA XML & Sbustamento .p7m CAdES-BES.

Implementa:
1. Parser ASN.1 DER puro (Python stdlib) per sbustamento .xml.p7m e .pdf.p7m CAdES-BES
   con gestione di CONSTRUCTED OCTET STRING (0x24) e OID 1.2.840.113549.1.7.1.
2. Fallback OpenSSL (openssl cms / smime) e Fallback Regex Sanitizer XML.
3. Estrazione metadati certificato firmatario X.509 (CN, Codice Fiscale, Organizzazione).
4. Ispezione completa fatture elettroniche XML con quadratura matematica IVA e totali.
5. Riconciliazione incrociata FatturaPA vs Preventivo/DDT/Ordine (JSON, XLSX, PDF).
6. Generazione XML FatturaPA versione 1.2.2 conforme con blocco salvavita anti-svuotamento.
"""

import sys
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import os
import re
import json
import base64
import shutil
import argparse
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple, Union

# Costanti OID ASN.1
OID_PKCS7_DATA = b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x01"  # 1.2.840.113549.1.7.1
OID_PKCS7_SIGNED_DATA = b"\x2a\x86\x48\x86\xf7\x0d\x01\x07\x02"  # 1.2.840.113549.1.7.2
OID_COMMON_NAME = b"\x55\x04\x03"      # 2.5.4.3
OID_SERIAL_NUMBER = b"\x55\x04\x05"    # 2.5.4.5
OID_ORGANIZATION = b"\x55\x04\x0a"     # 2.5.4.10
OID_COUNTRY = b"\x55\x04\x06"          # 2.5.4.6

# Dizionari di decodifica standard FatturaPA
TIPI_DOCUMENTO_DESC: Dict[str, str] = {
    "TD01": "Fattura",
    "TD02": "Acconto/Anticipo su fattura",
    "TD03": "Acconto/Anticipo su parcella",
    "TD04": "Nota di credito",
    "TD05": "Nota di debito",
    "TD06": "Parcella",
    "TD16": "Integrazione fattura reverse charge interno",
    "TD17": "Integrazione/autofattura per acquisto servizi dall'estero",
    "TD18": "Integrazione per acquisto beni intracomunitari",
    "TD19": "Integrazione/autofattura per acquisto beni ex art.17 c.2 DPR 633/72",
    "TD20": "Autofattura per regolarizzazione e integrazione delle fatture",
    "TD21": "Autofattura per splafonamento",
    "TD22": "Estrazione beni da Deposito IVA",
    "TD23": "Estrazione beni da Deposito IVA con versamento dell'IVA",
    "TD24": "Fattura differita (art.21, c.4, lett. a)",
    "TD25": "Fattura differita (art.21, c.4, terzo periodo lett. b)",
    "TD26": "Cessione di beni ammortizzabili e per passaggi interni",
    "TD27": "Fattura per autoconsumo o per cessioni gratuite senza rivalsa",
    "TD28": "Acquisti da San Marino con IVA (fattura cartacea)",
}

MODALITA_PAGAMENTO_DESC: Dict[str, str] = {
    "MP01": "Contanti",
    "MP02": "Assegno",
    "MP03": "Assegno circolare",
    "MP04": "Contanti presso Tesoreria",
    "MP05": "Bonifico",
    "MP06": "Vaglia cambiario",
    "MP07": "Bollettino bancario",
    "MP08": "Carta di pagamento",
    "MP09": "RID",
    "MP10": "RID utenze",
    "MP11": "RID veloci",
    "MP12": "RIBA",
    "MP13": "MAV",
    "MP14": "Quietanza erario",
    "MP15": "Giroconto su conti di contabilità speciale",
    "MP16": "Domiciliazione bancaria",
    "MP17": "Domiciliazione postale",
    "MP18": "Bollettino di c/c postale",
    "MP19": "SEPA Direct Debit",
    "MP20": "SEPA Direct Debit CORE",
    "MP21": "SEPA Direct Debit B2B",
    "MP22": "Trattenuta su somme già riscosse",
    "MP23": "PagoPA",
}


# =====================================================================
# 1. PARSER ASN.1 DER PURO & SBUSTAMENTO .P7M CAdES-BES
# =====================================================================

def parse_asn1_tag_len(data: bytes, offset: int = 0) -> Tuple[Optional[int], bool, int, int, int]:
    """Decodifica Tag e Lunghezza ASN.1 DER/BER.

    Restituisce: (tag_raw, is_constructed, length, value_offset, next_offset)
    Se length == -1 indica indefinite length (termina con 0x00 0x00).
    """
    if offset >= len(data):
        return None, False, 0, offset, offset

    b0 = data[offset]
    is_constructed = bool(b0 & 0x20)
    tag_class = (b0 >> 6) & 0x03
    tag_num = b0 & 0x1F
    offset += 1

    if tag_num == 0x1F:
        # Multi-byte tag
        tag_num = 0
        while offset < len(data):
            tb = data[offset]
            offset += 1
            tag_num = (tag_num << 7) | (tb & 0x7F)
            if not (tb & 0x80):
                break

    if offset >= len(data):
        return None, False, 0, offset, offset

    len_byte = data[offset]
    offset += 1

    if len_byte == 0x80:
        # Indefinite length
        return b0, is_constructed, -1, offset, offset
    elif len_byte & 0x80:
        num_len_bytes = len_byte & 0x7F
        if offset + num_len_bytes > len(data):
            return None, False, 0, offset, offset
        length = int.from_bytes(data[offset:offset + num_len_bytes], "big")
        offset += num_len_bytes
    else:
        length = len_byte

    return b0, is_constructed, length, offset, offset + length


def _extract_octet_string_chunks(data: bytes, start_offset: int, max_len: int = -1) -> bytes:
    """Estrae e concatena tutti i blocchi primitivi OCTET STRING (0x04)

    all'interno di un container ASN.1 (es. 0x24 constructed o 0xA0).
    """
    chunks: List[bytes] = []
    curr = start_offset
    end_bound = (start_offset + max_len) if max_len > 0 else len(data)

    while curr < end_bound and curr < len(data):
        # Controllo terminatore indefinite length (0x00 0x00)
        if curr + 1 < len(data) and data[curr] == 0x00 and data[curr + 1] == 0x00:
            break

        tag, is_constructed, length, val_off, next_off = parse_asn1_tag_len(data, curr)
        if tag is None:
            break

        tag_type = tag & 0x1F

        if tag_type == 0x04 and not is_constructed:
            # Blocco primitivo OCTET STRING
            if length >= 0 and val_off + length <= len(data):
                chunks.append(data[val_off:val_off + length])
            curr = next_off
        elif tag_type == 0x04 and is_constructed:
            # Constructed OCTET STRING annidato (0x24)
            sub_chunks = _extract_octet_string_chunks(data, val_off, length)
            chunks.append(sub_chunks)
            curr = next_off
        elif is_constructed:
            # Altro container (es. Context-Specific)
            sub_chunks = _extract_octet_string_chunks(data, val_off, length)
            if sub_chunks:
                chunks.append(sub_chunks)
            curr = next_off
        else:
            curr = next_off

    return b"".join(chunks)


def parse_asn1_der(data: bytes) -> Optional[bytes]:
    """Parser ASN.1 DER ricorsivo in pure Python stdlib per estrarre l'encapsulated content

    (XML o PDF) da una busta PKCS#7 / CMS CAdES-BES.
    Cerca l'OID id-data (1.2.840.113549.1.7.1) e ricompone i blocchi OCTET STRING.
    """
    # 1. Trova l'OID pkcs7-data: 1.2.840.113549.1.7.1
    # Codifica DER: 06 09 2A 86 48 86 F7 0D 01 07 01
    oid_pattern = b"\x06\x09" + OID_PKCS7_DATA
    pos = data.find(oid_pattern)
    if pos == -1:
        # Tentativo senza tag OID esplicito
        pos = data.find(OID_PKCS7_DATA)
        if pos != -1:
            pos = max(0, pos - 2)

    if pos == -1:
        return None

    # Avanza oltre l'OID
    oid_len = len(oid_pattern) if data[pos:pos+2] == b"\x06\x09" else len(OID_PKCS7_DATA)
    curr = pos + oid_len

    # Il nodo successivo in EncapsulatedContentInfo è tipicamente [0] EXPLICIT
    tag, is_constructed, length, val_off, next_off = parse_asn1_tag_len(data, curr)
    if tag is None:
        return None

    # Se tag è [0] (0xA0) o [0] primitivo
    if (tag & 0xC0) == 0x80 and (tag & 0x1F) == 0:
        # All'interno di [0], cerca il payload
        sub_tag, sub_const, sub_len, sub_val, sub_next = parse_asn1_tag_len(data, val_off)
        if sub_tag is not None:
            sub_type = sub_tag & 0x1F
            if sub_type == 0x04 and not sub_const:
                # OCTET STRING primitivo semplice
                return data[sub_val:sub_val + sub_len]
            elif sub_type == 0x04 and sub_const:
                # CONSTRUCTED OCTET STRING (0x24)
                extracted = _extract_octet_string_chunks(data, sub_val, sub_len)
                if extracted:
                    return extracted
            else:
                # Estrae ricorsivamente qualsiasi blocco 0x04 dentro [0]
                extracted = _extract_octet_string_chunks(data, val_off, length)
                if extracted:
                    return extracted

    # Se dopo l'OID troviamo direttamente un OCTET STRING (0x04 o 0x24)
    if (tag & 0x1F) == 0x04:
        if not is_constructed:
            return data[val_off:val_off + length]
        else:
            return _extract_octet_string_chunks(data, val_off, length)

    return None


def extract_signer_info(der_bytes: bytes) -> Dict[str, Any]:
    """Estrae le informazioni del firmatario X.509 dal file DER / busta PKCS#7.

    Restituisce Common Name (CN), Codice Fiscale (CF, es. TINIT-...), Organizzazione e stato.
    """
    info = {
        "signed": False,
        "signer_cn": None,
        "signer_cf": None,
        "signer_o": None,
        "integrity_check": "UNSIGNED"
    }

    if not der_bytes or len(der_bytes) < 32:
        return info

    # Controllo presenza OID SignedData o PKCS#7
    if OID_PKCS7_SIGNED_DATA in der_bytes or OID_PKCS7_DATA in der_bytes:
        info["signed"] = True
        info["integrity_check"] = "VALID_CMS_ENVELOPE"

    # Helper per estrarre stringhe ASN.1 dopo un OID
    def find_string_after_oid(oid_bytes: bytes) -> Optional[str]:
        idx = 0
        while True:
            idx = der_bytes.find(oid_bytes, idx)
            if idx == -1:
                break
            curr = idx + len(oid_bytes)
            tag, is_const, length, val_off, next_off = parse_asn1_tag_len(der_bytes, curr)
            # Tag stringa ASN.1 tipici: UTF8String (0x0C), PrintableString (0x13), TeletexString (0x14), IA5String (0x16)
            if tag in (0x0C, 0x13, 0x14, 0x16, 0x1E) and length > 0 and val_off + length <= len(der_bytes):
                try:
                    raw_str = der_bytes[val_off:val_off + length]
                    if tag == 0x1E:
                        val = raw_str.decode("utf-16-be", errors="ignore").strip()
                    else:
                        val = raw_str.decode("utf-8", errors="ignore").strip()
                    if val and len(val) >= 2:
                        return val
                except Exception:
                    pass
            idx += 1
        return None

    # Estrazione CN (Common Name)
    cn = find_string_after_oid(OID_COMMON_NAME)
    if cn:
        info["signer_cn"] = cn

    # Estrazione Organizzazione (O)
    org = find_string_after_oid(OID_ORGANIZATION)
    if org:
        info["signer_o"] = org

    # Estrazione Codice Fiscale / Serial Number
    # Spesso con OID 2.5.4.5 (id-at-serialNumber) con prefisso TINIT-
    sn = find_string_after_oid(OID_SERIAL_NUMBER)
    if sn:
        info["signer_cf"] = sn

    # Se non trovato tramite ASN.1 diretto, cerca pattern TINIT- tramite regex sui byte
    if not info["signer_cf"]:
        m_tinit = re.search(rb"TINIT-([A-Z0-9]{16})", der_bytes)
        if m_tinit:
            info["signer_cf"] = m_tinit.group(0).decode("ascii", errors="ignore")
        else:
            # Pattern codice fiscale italiano classico 16 caratteri alfanumerici
            m_cf = re.search(rb"\b([A-Z]{6}[0-9]{2}[A-Z][0-9]{2}[A-Z][0-9]{3}[A-Z])\b", der_bytes)
            if m_cf:
                info["signer_cf"] = m_cf.group(1).decode("ascii", errors="ignore")

    return info


def extract_p7m(p7m_path_or_bytes: Union[str, bytes], out_path: Optional[str] = None) -> bytes:
    """Sbustamento multi-strategia di un file .p7m (CAdES-BES):

    1. Pre-decodifica PEM/Base64 se necessario.
    2. Strategia 1: Parser ASN.1 DER puro (Python stdlib) con ricomposizione CONSTRUCTED OCTET STRING.
    3. Strategia 2: Fallback OpenSSL (openssl cms / smime) se disponibile.
    4. Strategia 3: Fallback Regex & XML Sanitizer.
    """
    raw_data: bytes
    src_filename = "documento"

    if isinstance(p7m_path_or_bytes, bytes):
        raw_data = p7m_path_or_bytes
    else:
        src_filename = os.path.basename(p7m_path_or_bytes)
        with open(p7m_path_or_bytes, "rb") as f:
            raw_data = f.read()

    if not raw_data:
        raise ValueError("File o buffer .p7m vuoto (0 byte).")

    # Passo 1: Pre-decodifica Base64 / PEM se presente
    data = raw_data
    stripped = raw_data.strip()
    if stripped.startswith(b"-----BEGIN") or (not stripped.startswith(b"\x30") and b"\x00" not in stripped[:200]):
        # Possibile PEM o Base64 pulito
        try:
            # Rimuove header e footer PEM se presenti
            pem_cleaned = re.sub(rb"-----BEGIN[^-]+-----", b"", stripped)
            pem_cleaned = re.sub(rb"-----END[^-]+-----", b"", pem_cleaned)
            pem_cleaned = re.sub(rb"\s+", b"", pem_cleaned)
            decoded = base64.b64decode(pem_cleaned, validate=True)
            if decoded.startswith(b"\x30"):
                data = decoded
        except Exception:
            pass

    extracted_content: Optional[bytes] = None

    # Passo 2: Strategia 1 - Parser ASN.1 DER puro stdlib
    try:
        candidate = parse_asn1_der(data)
        if candidate and len(candidate) > 20:
            # Verifica che sia un file plausibile (XML o PDF)
            cand_strip = candidate.strip()
            if cand_strip.startswith(b"<?xml") or b"<" in cand_strip[:100] or cand_strip.startswith(b"%PDF"):
                extracted_content = candidate
    except Exception:
        extracted_content = None

    # Passo 3: Strategia 2 - Fallback OpenSSL
    if extracted_content is None and not isinstance(p7m_path_or_bytes, bytes):
        try:
            cmd = ["openssl", "cms", "-verify", "-noverify", "-inform", "DER", "-in", str(p7m_path_or_bytes)]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            res = subprocess.run(cmd, capture_output=True, timeout=5, creationflags=creationflags)
            if res.returncode == 0 and res.stdout and len(res.stdout) > 20:
                extracted_content = res.stdout
        except Exception:
            pass

    # Passo 4: Strategia 3 - Fallback Regex & XML Sanitizer
    if extracted_content is None:
        try:
            # Cerca il tag radice FatturaElettronica
            pattern = re.compile(
                rb"(?:<\?xml[^>]*\?>\s*)?<(?:\w+:)?FatturaElettronica[\s\S]*?<\/(?:\w+:)?FatturaElettronica>",
                re.DOTALL
            )
            m = pattern.search(data)
            if m:
                matched_xml = m.group(0)
                # Rimuove eventuali byte binari di controllo o framing ASN.1 residui (es. 0x04 0x82...)
                cleaned = re.sub(rb"\x04[\x81\x82][\x00-\xFF]{1,2}", b"", matched_xml)
                try:
                    # Validazione sintattica con ElementTree
                    ET.fromstring(cleaned)
                    extracted_content = cleaned
                except Exception:
                    # Se fallisce con pulizia parziale, tenta il match originale
                    try:
                        ET.fromstring(matched_xml)
                        extracted_content = matched_xml
                    except Exception:
                        pass
        except Exception:
            pass

    # Se ancora None ma i dati non sono P7M bensì già XML/PDF in chiaro
    if extracted_content is None:
        cand = data.strip()
        if cand.startswith(b"<?xml") or b"<FatturaElettronica" in cand or cand.startswith(b"%PDF"):
            extracted_content = data

    if extracted_content is None:
        raise ValueError(
            f"Impossibile sbustare il file '{src_filename}': struttura ASN.1 CAdES non riconosciuta "
            "o payload XML/PDF non individuabile."
        )

    # Salvataggio su disco se out_path specificato (con blocco anti-svuotamento)
    if out_path:
        if len(extracted_content.strip()) < 10:
            raise ValueError(f"Salvataggio bloccato: il contenuto estratto è troppo piccolo ({len(extracted_content)} bytes).")
        out_dir = os.path.dirname(os.path.abspath(out_path))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        if os.path.exists(out_path):
            shutil.copy2(out_path, out_path + ".bak")
        with open(out_path, "wb") as f_out:
            f_out.write(extracted_content)

    return extracted_content


# =====================================================================
# 2. ISPEZIONE E VALIDAZIONE FATTURAPA XML
# =====================================================================

def _strip_ns(tag: str) -> str:
    """Rimuove il namespace URI da un tag XML ({uri}tag -> tag)."""
    return tag.split("}")[-1] if "}" in tag else tag


def _find_elem(root: ET.Element, path: str) -> Optional[ET.Element]:
    """Cerca un elemento navigando i tag case-sensitive ignorando i namespace."""
    parts = path.strip("/").split("/")
    current = [root]
    for part in parts:
        next_gen = []
        for elem in current:
            for child in elem:
                if _strip_ns(child.tag) == part:
                    next_gen.append(child)
        if not next_gen:
            return None
        current = next_gen
    return current[0] if current else None


def _find_all_elems(root: ET.Element, path: str) -> List[ET.Element]:
    """Trova tutti gli elementi corrispondenti a un percorso ignorando i namespace."""
    parts = path.strip("/").split("/")
    current = [root]
    for idx, part in enumerate(parts):
        next_gen = []
        for elem in current:
            for child in elem:
                if _strip_ns(child.tag) == part:
                    next_gen.append(child)
        current = next_gen
        if not current:
            return []
    return current


def _get_text(root: ET.Element, path: str, default: str = "") -> str:
    """Restituisce il testo di un elemento dato il percorso, oppure default."""
    el = _find_elem(root, path)
    if el is not None and el.text:
        return el.text.strip()
    return default


def _get_float(root: ET.Element, path: str, default: float = 0.0) -> float:
    """Restituisce il valore float di un elemento numerico o 0.0."""
    t = _get_text(root, path, "")
    if not t:
        return default
    try:
        return float(t.replace(",", "."))
    except ValueError:
        return default


def inspect_invoice(file_path_or_content: Union[str, bytes], filename: Optional[str] = None) -> Dict[str, Any]:
    """Ispezione completa di una FatturaPA (.xml o .xml.p7m).

    Estrae dati anagrafici, documento, linee di dettaglio, riepilogo IVA, pagamenti
    ed esegue la quadratura matematica completa dei totali.
    """
    is_p7m = False
    orig_filename = filename or "fattura.xml"
    raw_bytes: bytes

    if isinstance(file_path_or_content, str):
        orig_filename = os.path.basename(file_path_or_content)
        if not os.path.exists(file_path_or_content):
            raise FileNotFoundError(f"File non trovato: {file_path_or_content}")
        with open(file_path_or_content, "rb") as f:
            raw_bytes = f.read()
    else:
        raw_bytes = file_path_or_content

    # Controllo estensione o firma
    if orig_filename.lower().endswith(".p7m") or raw_bytes.startswith(b"\x30") or b"pkcs7" in raw_bytes[:100]:
        is_p7m = True

    # Informazioni firmatario
    sig_info = extract_signer_info(raw_bytes) if is_p7m else {
        "signed": False,
        "signer_cn": None,
        "signer_cf": None,
        "signer_o": None,
        "integrity_check": "UNSIGNED"
    }

    # Sbustamento se p7m
    if is_p7m:
        xml_bytes = extract_p7m(raw_bytes)
    else:
        xml_bytes = raw_bytes

    # Parsing XML
    try:
        root = ET.fromstring(xml_bytes)
    except Exception as e:
        raise ValueError(f"XML non valido o malformato: {e}")

    # 1. Header & Dati Trasmissione
    header_el = _find_elem(root, "FatturaElettronicaHeader")
    if header_el is None:
        raise ValueError("Elemento FatturaElettronicaHeader mancante nell'XML.")

    progressivo_invio = _get_text(header_el, "DatiTrasmissione/ProgressivoInvio")
    formato_trasmissione = _get_text(header_el, "DatiTrasmissione/FormatoTrasmissione", "FPR12")
    codice_destinatario = _get_text(header_el, "DatiTrasmissione/CodiceDestinatario")
    pec_destinatario = _get_text(header_el, "DatiTrasmissione/PECDestinatario")

    # Helper estrazione Anagrafica (Cedente / Cessionario)
    def parse_soggetto(parent_path: str) -> Dict[str, Any]:
        s_el = _find_elem(header_el, parent_path)
        if s_el is None:
            return {}
        denominazione = _get_text(s_el, "DatiAnagrafici/Anagrafica/Denominazione")
        if not denominazione:
            nome = _get_text(s_el, "DatiAnagrafici/Anagrafica/Nome")
            cognome = _get_text(s_el, "DatiAnagrafici/Anagrafica/Cognome")
            denominazione = f"{nome} {cognome}".strip()

        piva = _get_text(s_el, "DatiAnagrafici/IdFiscaleIVA/IdCodice")
        cf = _get_text(s_el, "DatiAnagrafici/CodiceFiscale") or piva
        regime = _get_text(s_el, "DatiAnagrafici/RegimeFiscale")

        return {
            "denominazione": denominazione,
            "piva": piva,
            "cf": cf,
            "indirizzo": _get_text(s_el, "Sede/Indirizzo"),
            "cap": _get_text(s_el, "Sede/CAP"),
            "comune": _get_text(s_el, "Sede/Comune"),
            "provincia": _get_text(s_el, "Sede/Provincia"),
            "regime_fiscale": regime or None
        }

    cedente = parse_soggetto("CedentePrestatore")
    cessionario = parse_soggetto("CessionarioCommittente")

    # 2. Dati Generali Documento
    body_el = _find_elem(root, "FatturaElettronicaBody")
    if body_el is None:
        raise ValueError("Elemento FatturaElettronicaBody mancante nell'XML.")

    dati_generali = _find_elem(body_el, "DatiGenerali")
    dati_doc = _find_elem(dati_generali, "DatiGeneraliDocumento") if dati_generali is not None else None

    tipo_doc = _get_text(dati_doc, "TipoDocumento", "TD01")
    tipo_doc_desc = TIPI_DOCUMENTO_DESC.get(tipo_doc, "Fattura")
    divisa = _get_text(dati_doc, "Divisa", "EUR")
    data_doc = _get_text(dati_doc, "Data")
    numero_doc = _get_text(dati_doc, "Numero")
    importo_totale_doc = _get_float(dati_doc, "ImportoTotaleDocumento")

    # Causale (può essere multipla)
    causali = []
    if dati_doc is not None:
        for c in _find_all_elems(dati_doc, "Causale"):
            if c.text:
                causali.append(c.text.strip())
    causale_str = " | ".join(causali) if causali else ""

    bollo_virt = _get_float(dati_doc, "DatiBollo/ImportoBollo", 0.0)
    ritenuta_imp = _get_float(dati_doc, "DatiRitenuta/ImportoRitenuta", 0.0)

    # Dati Cassa Previdenziale
    cassa_list: List[Dict[str, Any]] = []
    cassa_sum = 0.0
    if dati_doc is not None:
        for cp_el in _find_all_elems(dati_doc, "DatiCassaPrevidenziale"):
            imp_cassa = _get_float(cp_el, "ImportoContributoCassa", 0.0)
            cassa_sum += imp_cassa
            cassa_list.append({
                "tipo_cassa": _get_text(cp_el, "TipoCassa"),
                "aliquota_cassa": _get_float(cp_el, "AlCassa", 0.0),
                "importo_contributo": imp_cassa,
                "imponibile_cassa": _get_float(cp_el, "ImponibileCassa", 0.0),
                "aliquota_iva": _get_float(cp_el, "AliquotaIVA", 0.0),
                "ritenuta": _get_text(cp_el, "Ritenuta") or None,
                "natura": _get_text(cp_el, "Natura") or None,
            })
    cassa_sum = round(cassa_sum, 2)

    # Sconto / Maggiorazione globale su DatiGeneraliDocumento
    sconti_doc_list: List[Dict[str, Any]] = []
    doc_discount_delta = 0.0
    if dati_doc is not None:
        for sm_el in _find_all_elems(dati_doc, "ScontoMaggiorazione"):
            tipo_sm = _get_text(sm_el, "Tipo", "SC").upper()
            perc_sm = _get_float(sm_el, "Percentuale", 0.0)
            imp_sm = _get_float(sm_el, "Importo", 0.0)
            if tipo_sm == "SC":
                doc_discount_delta -= imp_sm
            elif tipo_sm == "MG":
                doc_discount_delta += imp_sm
            sconti_doc_list.append({
                "tipo": tipo_sm,
                "percentuale": perc_sm,
                "importo": imp_sm,
            })
    doc_discount_delta = round(doc_discount_delta, 2)

    # Dati Ordine Acquisto
    ordini_acquisto_list: List[Dict[str, Any]] = []
    if dati_generali is not None:
        for ord_el in _find_all_elems(dati_generali, "DatiOrdineAcquisto"):
            rif_linee_ord = []
            for rf in _find_all_elems(ord_el, "RiferimentoNumeroLinea"):
                if rf.text and rf.text.strip().isdigit():
                    rif_linee_ord.append(int(rf.text.strip()))
            ordini_acquisto_list.append({
                "riferimento_linee": rif_linee_ord,
                "id_documento": _get_text(ord_el, "IdDocumento"),
                "data": _get_text(ord_el, "Data") or None,
                "num_item": _get_text(ord_el, "NumItem") or None,
                "codice_commessa": _get_text(ord_el, "CodiceCommessaConvenzione") or None,
                "codice_cup": _get_text(ord_el, "CodiceCUP") or None,
                "codice_cig": _get_text(ord_el, "CodiceCIG") or None,
            })

    # Riferimento DDT
    ddt_list = []
    if dati_generali is not None:
        for ddt_el in _find_all_elems(dati_generali, "DatiDDT"):
            num_ddt = _get_text(ddt_el, "NumeroDDT")
            data_ddt = _get_text(ddt_el, "DataDDT")
            rif_linee = []
            for rf in _find_all_elems(ddt_el, "RiferimentoNumeroLinea"):
                if rf.text and rf.text.isdigit():
                    rif_linee.append(int(rf.text))
            ddt_list.append({
                "numero": num_ddt,
                "data": data_ddt,
                "linee": rif_linee
            })

    # 3. Linee di Dettaglio Beni/Servizi
    beni_servizi = _find_elem(body_el, "DatiBeniServizi")
    linee_list = []
    lines_sum_imponibile = 0.0

    if beni_servizi is not None:
        for lin_el in _find_all_elems(beni_servizi, "DettaglioLinee"):
            n_lin = int(_get_text(lin_el, "NumeroLinea", "1") or "1")
            cod_art = _get_text(lin_el, "CodiceArticolo/CodiceValore", "")
            descr = _get_text(lin_el, "Descrizione", "")
            qta = _get_float(lin_el, "Quantita", 1.0)
            um = _get_text(lin_el, "UnitaMisura", "PZ")
            pu = _get_float(lin_el, "PrezzoUnitario", 0.0)
            pt = _get_float(lin_el, "PrezzoTotale", 0.0)
            aliquota = _get_float(lin_el, "AliquotaIVA", 22.0)

            # Sconto / Maggiorazione
            sconto_perc = 0.0
            sm_el = _find_elem(lin_el, "ScontoMaggiorazione")
            if sm_el is not None:
                sconto_perc = _get_float(sm_el, "Percentuale", 0.0)

            # Verifica quadratura linea: qta * pu * (1 - sconto/100) ≈ pt
            expected_tot = qta * pu
            if sconto_perc != 0.0:
                expected_tot -= expected_tot * (sconto_perc / 100.0)
            expected_tot = round(expected_tot, 2)
            math_ok = abs(expected_tot - pt) <= 0.02

            lines_sum_imponibile += pt

            linee_list.append({
                "numero_linea": n_lin,
                "codice_articolo": cod_art,
                "descrizione": descr,
                "quantita": qta,
                "unita_misura": um,
                "prezzo_unitario": pu,
                "sconto_percentuale": sconto_perc,
                "prezzo_totale": pt,
                "aliquota_iva": aliquota,
                "math_ok": math_ok
            })

    lines_sum_imponibile = round(lines_sum_imponibile, 2)

    # 4. Riepilogo IVA
    riepilogo_list = []
    declared_imponibile = 0.0
    declared_imposta = 0.0

    if beni_servizi is not None:
        for r_el in _find_all_elems(beni_servizi, "DatiRiepilogo"):
            aliquota_r = _get_float(r_el, "AliquotaIVA", 0.0)
            imp_r = _get_float(r_el, "ImponibileImporto", 0.0)
            imposta_r = _get_float(r_el, "Imposta", 0.0)
            esigibilita = _get_text(r_el, "EsigibilitaIVA", "I")
            natura = _get_text(r_el, "Natura", "")

            declared_imponibile += imp_r
            declared_imposta += imposta_r

            item = {
                "aliquota_iva": aliquota_r,
                "imponibile_importo": imp_r,
                "imposta": imposta_r,
                "esigibilita_iva": esigibilita
            }
            if natura:
                item["natura"] = natura
            riepilogo_list.append(item)

    declared_imponibile = round(declared_imponibile, 2)
    declared_imposta = round(declared_imposta, 2)

    # 5. Dati Pagamento
    pagamenti_list = []
    for dp in _find_all_elems(body_el, "DatiPagamento"):
        cond = _get_text(dp, "CondizioniPagamento", "TP02")
        for dett in _find_all_elems(dp, "DettaglioPagamento"):
            mod = _get_text(dett, "ModalitaPagamento", "MP05")
            scad = _get_text(dett, "DataScadenzaPagamento", "")
            imp_pag = _get_float(dett, "ImportoPagamento", 0.0)
            iban = _get_text(dett, "IBAN", "")
            ist = _get_text(dett, "IstitutoFinanziario", "")

            pagamenti_list.append({
                "condizioni": cond,
                "modalita": mod,
                "modalita_desc": MODALITA_PAGAMENTO_DESC.get(mod, "Altro"),
                "scadenza": scad,
                "importo": imp_pag,
                "iban": iban,
                "istituto": ist
            })

    # 6. Allegati inline (Base64)
    allegati_list: List[Dict[str, Any]] = []
    for att_el in _find_all_elems(body_el, "Allegati"):
        nome_att = _get_text(att_el, "NomeAttachment")
        fmt_att = _get_text(att_el, "FormatoAttachment")
        alg_att = _get_text(att_el, "AlgoritmoCompressione")
        desc_att = _get_text(att_el, "DescrizioneAttachment")
        raw_b64 = _get_text(att_el, "Attachment")
        if nome_att or raw_b64:
            allegati_list.append({
                "nome": nome_att or "allegato.bin",
                "formato": fmt_att or None,
                "algoritmo_compressione": alg_att or None,
                "descrizione": desc_att or None,
                "contenuto_base64": raw_b64,
            })

    # 7. Quadratura Matematica Globale e Validazione
    expected_imponibile = round(lines_sum_imponibile + cassa_sum, 2)
    calculated_total = round(declared_imponibile + declared_imposta + bollo_virt - ritenuta_imp + doc_discount_delta, 2)
    declared_total = round(importo_totale_doc if importo_totale_doc > 0 else calculated_total, 2)

    discrepancies = []
    # Discrepanza somma linee (+ cassa previdenziale) vs imponibile dichiarato
    if lines_sum_imponibile > 0 and abs(expected_imponibile - declared_imponibile) > 0.02:
        discrepancies.append(
            f"Discrepanza imponibile: somma linee + cassa ({expected_imponibile:.2f} EUR) != "
            f"imponibile riepilogo IVA ({declared_imponibile:.2f} EUR)"
        )

    # Discrepanza totale calcolato vs totale dichiarato
    if abs(calculated_total - declared_total) > 0.02:
        discrepancies.append(
            f"Discrepanza totale documento: calcolato ({calculated_total:.2f} EUR) != "
            f"dichiarato ({declared_total:.2f} EUR)"
        )

    all_checks_passed = (len(discrepancies) == 0)

    # Composizione JSON finale
    output: Dict[str, Any] = {
        "success": True,
        "filename": orig_filename,
        "is_p7m": is_p7m,
        "signature_info": sig_info,
        "header": {
            "progressivo_invio": progressivo_invio,
            "formato_trasmissione": formato_trasmissione,
            "codice_destinatario": codice_destinatario,
            "pec_destinatario": pec_destinatario or None,
            "cedente": cedente,
            "cessionario": cessionario
        },
        "documento": {
            "tipo_documento": tipo_doc,
            "tipo_documento_desc": tipo_doc_desc,
            "divisa": divisa,
            "data": data_doc,
            "numero": numero_doc,
            "importo_totale_documento": declared_total,
            "causale": causale_str or None,
            "bollo_virtuale": bollo_virt,
            "ritenuta_importo": ritenuta_imp,
            "cassa_previdenziale": cassa_list,
            "sconti_maggiorazioni": sconti_doc_list,
            "ordini_acquisto": ordini_acquisto_list,
            "ddt_riferimento": ddt_list
        },
        "linee": linee_list,
        "riepilogo_iva": riepilogo_list,
        "pagamenti": pagamenti_list,
        "allegati": allegati_list,
        "validation": {
            "all_checks_passed": all_checks_passed,
            "lines_sum_imponibile": lines_sum_imponibile,
            "cassa_previdenziale_sum": cassa_sum,
            "doc_discount_delta": doc_discount_delta,
            "declared_imponibile": declared_imponibile,
            "declared_imposta": declared_imposta,
            "calculated_total": calculated_total,
            "declared_total": declared_total,
            "discrepancies": discrepancies
        }
    }

    return output


# =====================================================================
# 3. RICONCILIAZIONE INCROCIATA (FATTURA VS PREVENTIVO / DDT / ORDINE)
# =====================================================================

def _normalize_code(code: str) -> str:
    """Normalizza un codice articolo rimuovendo spazi e caratteri speciali."""
    if not code:
        return ""
    return re.sub(r"[^A-Za-z0-9]", "", str(code).upper())


def _extract_items_from_xlsx(file_path: str) -> List[Dict[str, Any]]:
    """Estrae gli articoli da un foglio Excel (.xlsx) tramite openpyxl."""
    import openpyxl
    wb = openpyxl.load_workbook(file_path, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []

    # Individuazione indici colonne
    header_idx = -1
    col_map = {"code": -1, "desc": -1, "qty": -1, "price": -1, "total": -1}

    for r_idx, row in enumerate(rows[:10]):
        row_str = [str(c).lower().strip() if c is not None else "" for c in row]
        for c_idx, cell in enumerate(row_str):
            if any(k in cell for k in ["cod", "art", "item"]):
                col_map["code"] = c_idx
            elif any(k in cell for k in ["desc", "articolo", "voce"]):
                col_map["desc"] = c_idx
            elif any(k in cell for k in ["qta", "quant", "qty"]):
                col_map["qty"] = c_idx
            elif any(k in cell for k in ["prezzo", "unit", "price"]):
                col_map["price"] = c_idx
            elif any(k in cell for k in ["tot", "importo"]):
                col_map["total"] = c_idx
        if col_map["desc"] != -1 or col_map["code"] != -1:
            header_idx = r_idx
            break

    items = []
    start_row = header_idx + 1 if header_idx != -1 else 0
    for row in rows[start_row:]:
        if not any(row):
            continue
        c_code = str(row[col_map["code"]]).strip() if col_map["code"] != -1 and row[col_map["code"]] else ""
        c_desc = str(row[col_map["desc"]]).strip() if col_map["desc"] != -1 and row[col_map["desc"]] else ""
        try:
            c_qty = float(row[col_map["qty"]]) if col_map["qty"] != -1 and row[col_map["qty"]] is not None else 1.0
        except (ValueError, TypeError):
            c_qty = 1.0
        try:
            c_price = float(row[col_map["price"]]) if col_map["price"] != -1 and row[col_map["price"]] is not None else 0.0
        except (ValueError, TypeError):
            c_price = 0.0

        if c_code or c_desc:
            items.append({
                "codice_articolo": c_code,
                "descrizione": c_desc,
                "quantita": c_qty,
                "prezzo_unitario": c_price
            })

    return items


def _extract_items_from_pdf(file_path: str) -> List[Dict[str, Any]]:
    """Estrae articoli e cifre da un PDF usando PyMuPDF (fitz)."""
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz

    doc = fitz.open(file_path)
    full_text = ""
    for page in doc:
        full_text += page.get_text() + "\n"

    items = []
    # Pattern euristico per linee fattura/DDT: [CODICE] Descrizione Quantita Prezzo Totale
    line_pattern = re.compile(
        r"(?:([A-Z0-9\-_]{3,20})\s+)?([A-Za-z0-9\s,\.\-/'\"%]+?)\s+(\d+(?:[,\.]\d+)?)\s*(?:PZ|NR|KG|M|H)?\s+([0-9]+[,\.][0-9]{2})\s+([0-9]+[,\.][0-9]{2})",
        re.MULTILINE
    )

    for m in line_pattern.finditer(full_text):
        code = m.group(1) or ""
        desc = m.group(2).strip()
        try:
            qty = float(m.group(3).replace(",", "."))
            price = float(m.group(4).replace(",", "."))
            items.append({
                "codice_articolo": code,
                "descrizione": desc,
                "quantita": qty,
                "prezzo_unitario": price
            })
        except ValueError:
            continue

    return items


def reconcile(fattura_path: str, against_path: str) -> Dict[str, Any]:
    """Riconciliazione incrociata tra una FatturaPA e un documento di riscontro (JSON, XLSX o PDF).

    Verifica codici articolo, quantità e prezzi unitari segnalando sovraprezzi o anomalie.
    """
    # 1. Ispezione della fattura
    fattura_data = inspect_invoice(fattura_path)
    fact_lines = fattura_data.get("linee", [])

    # 2. Caricamento del documento di riscontro
    ext = os.path.splitext(against_path)[1].lower()
    against_items: List[Dict[str, Any]] = []

    if ext == ".json":
        with open(against_path, "r", encoding="utf-8") as f:
            jdata = json.load(f)
        if isinstance(jdata, list):
            against_items = jdata
        elif isinstance(jdata, dict):
            for k in ["linee", "items", "articoli", "rows", "dettaglio"]:
                if k in jdata and isinstance(jdata[k], list):
                    against_items = jdata[k]
                    break
            if not against_items and "linee" not in jdata:
                against_items = [jdata]
    elif ext in [".xlsx", ".xlsm"]:
        against_items = _extract_items_from_xlsx(against_path)
    elif ext == ".pdf":
        against_items = _extract_items_from_pdf(against_path)
    else:
        raise ValueError(f"Formato documento di riscontro non supportato: {ext} (ammessi .json, .xlsx, .pdf)")

    # 3. Matching e confronto
    line_discrepancies: List[Dict[str, Any]] = []
    total_diff_imponibile = 0.0

    for f_line in fact_lines:
        f_code = _normalize_code(f_line.get("codice_articolo", ""))
        f_desc = f_line.get("descrizione", "").lower()
        f_pu = f_line.get("prezzo_unitario", 0.0)
        f_qty = f_line.get("quantita", 1.0)

        # Cerca match in against_items
        best_match = None
        best_score = 0

        for a_item in against_items:
            a_code = _normalize_code(a_item.get("codice_articolo") or a_item.get("code") or a_item.get("codice") or "")
            a_desc = str(a_item.get("descrizione") or a_item.get("desc") or "").lower()

            # Match esatto per codice
            if f_code and a_code and f_code == a_code:
                best_match = a_item
                best_score = 100
                break

            # Match per parole chiave della descrizione
            f_words = set(w for w in re.findall(r"\w+", f_desc) if len(w) > 2)
            a_words = set(w for w in re.findall(r"\w+", a_desc) if len(w) > 2)
            if f_words and a_words:
                overlap = len(f_words.intersection(a_words))
                score = overlap / len(f_words.union(a_words))
                if score > 0.4 and score > best_score:
                    best_score = score
                    best_match = a_item

        if best_match is not None:
            a_pu = float(best_match.get("prezzo_unitario") or best_match.get("price") or best_match.get("prezzo") or 0.0)
            a_qty = float(best_match.get("quantita") or best_match.get("qty") or best_match.get("qta") or 1.0)

            # Controllo prezzo superiore al pattuito
            if f_pu > (a_pu + 0.01):
                diff_pu = round(f_pu - a_pu, 2)
                diff_tot = round(diff_pu * f_qty, 2)
                total_diff_imponibile += diff_tot
                line_discrepancies.append({
                    "numero_linea": f_line.get("numero_linea"),
                    "codice_articolo": f_line.get("codice_articolo"),
                    "descrizione": f_line.get("descrizione"),
                    "tipo_anomalia": "PREZZO_SUPERIORE_A_PATTI",
                    "prezzo_fattura": f_pu,
                    "prezzo_pattuito": a_pu,
                    "differenza_unitaria": diff_pu,
                    "differenza_totale_linea": diff_tot
                })

            # Controllo quantita superiore
            if f_qty > (a_qty + 0.001):
                diff_q = round(f_qty - a_qty, 2)
                line_discrepancies.append({
                    "numero_linea": f_line.get("numero_linea"),
                    "codice_articolo": f_line.get("codice_articolo"),
                    "descrizione": f_line.get("descrizione"),
                    "tipo_anomalia": "QUANTITA_SUPERIORE_A_PATTI",
                    "quantita_fattura": f_qty,
                    "quantita_pattuita": a_qty,
                    "differenza_quantita": diff_q
                })
        else:
            # Articolo non trovato nel preventivo/ordine
            line_discrepancies.append({
                "numero_linea": f_line.get("numero_linea"),
                "codice_articolo": f_line.get("codice_articolo"),
                "descrizione": f_line.get("descrizione"),
                "tipo_anomalia": "ARTICOLO_NON_PRESENTE_IN_RISCONTRO"
            })

    total_diff_imponibile = round(total_diff_imponibile, 2)
    # Stima lorda con IVA 22% standard
    total_diff_gross = round(total_diff_imponibile * 1.22, 2)

    status = "DISCREPANCY_FOUND" if line_discrepancies else "MATCH_OK"

    return {
        "status": status,
        "fattura": fattura_data.get("filename"),
        "documento_riscontro": os.path.basename(against_path),
        "total_difference_imponibile": total_diff_imponibile,
        "total_difference_gross": total_diff_gross,
        "discrepancies_count": len(line_discrepancies),
        "line_discrepancies": line_discrepancies
    }


# =====================================================================
# 4. GENERAZIONE FATTURAPA XML v1.2.2 DA PAYLOAD JSON
# =====================================================================

def generate_fatturapa_xml(payload: Union[str, Dict[str, Any]], out_path: Optional[str] = None) -> str:
    """Genera un file XML FatturaPA versione 1.2.2 valido a partire da un payload JSON strutturato.

    Integra il blocco salvavita anti-svuotamento e backup transazionale su out_path.
    """
    if isinstance(payload, str):
        if os.path.exists(payload):
            with open(payload, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = json.loads(payload)
    else:
        data = payload

    # Costruzione ElementTree
    # Namespace ufficiali SDI
    ns_p = "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2"
    ns_ds = "http://www.w3.org/2000/09/xmldsig#"
    ns_xsi = "http://www.w3.org/2001/XMLSchema-instance"

    ET.register_namespace("p", ns_p)
    ET.register_namespace("ds", ns_ds)
    ET.register_namespace("xsi", ns_xsi)

    formato = data.get("header", {}).get("formato_trasmissione", "FPR12")
    root = ET.Element(
        f"{{{ns_p}}}FatturaElettronica",
        {
            "versione": formato,
            f"{{{ns_xsi}}}schemaLocation": (
                f"{ns_p} http://www.fatturapa.gov.it/export/fatturapa/sdi/fatturapa/v1.2/"
                "Schema_del_file_xml_FatturaPA_versione_1.2.xsd"
            )
        }
    )

    # --- HEADER ---
    hdr = ET.SubElement(root, "FatturaElettronicaHeader")

    # Dati Trasmissione
    d_trasm = ET.SubElement(hdr, "DatiTrasmissione")
    id_trasm = ET.SubElement(d_trasm, "IdTrasmittente")
    cedente_piva = data.get("header", {}).get("cedente", {}).get("piva", "00000000000")
    ET.SubElement(id_trasm, "IdPaese").text = "IT"
    ET.SubElement(id_trasm, "IdCodice").text = cedente_piva

    prog = data.get("header", {}).get("progressivo_invio") or data.get("documento", {}).get("numero", "0001")
    # Sanitizzazione progressivo invio (max 10 caratteri alfanumerici)
    prog_clean = re.sub(r"[^A-Za-z0-9]", "", str(prog))[:10] or "FPR01"
    ET.SubElement(d_trasm, "ProgressivoInvio").text = prog_clean
    ET.SubElement(d_trasm, "FormatoTrasmissione").text = formato

    cod_dest = data.get("header", {}).get("codice_destinatario") or "0000000"
    ET.SubElement(d_trasm, "CodiceDestinatario").text = cod_dest
    pec_dest = data.get("header", {}).get("pec_destinatario")
    if pec_dest:
        ET.SubElement(d_trasm, "PECDestinatario").text = pec_dest

    # Cedente Prestatore
    ced = data.get("header", {}).get("cedente", {})
    ced_el = ET.SubElement(hdr, "CedentePrestatore")
    ced_anag = ET.SubElement(ced_el, "DatiAnagrafici")
    ced_iva = ET.SubElement(ced_anag, "IdFiscaleIVA")
    ET.SubElement(ced_iva, "IdPaese").text = "IT"
    ET.SubElement(ced_iva, "IdCodice").text = ced.get("piva", "00000000000")
    if ced.get("cf"):
        ET.SubElement(ced_anag, "CodiceFiscale").text = ced.get("cf")
    anag_c = ET.SubElement(ced_anag, "Anagrafica")
    ET.SubElement(anag_c, "Denominazione").text = ced.get("denominazione", "Cedente S.r.l.")
    ET.SubElement(ced_anag, "RegimeFiscale").text = ced.get("regime_fiscale", "RF01")

    ced_sede = ET.SubElement(ced_el, "Sede")
    ET.SubElement(ced_sede, "Indirizzo").text = ced.get("indirizzo", "Via Roma 1")
    ET.SubElement(ced_sede, "CAP").text = ced.get("cap", "00100")
    ET.SubElement(ced_sede, "Comune").text = ced.get("comune", "Roma")
    ET.SubElement(ced_sede, "Provincia").text = ced.get("provincia", "RM")
    ET.SubElement(ced_sede, "Nazione").text = "IT"

    # Cessionario Committente
    cess = data.get("header", {}).get("cessionario", {})
    cess_el = ET.SubElement(hdr, "CessionarioCommittente")
    cess_anag = ET.SubElement(cess_el, "DatiAnagrafici")
    if cess.get("piva"):
        cess_iva = ET.SubElement(cess_anag, "IdFiscaleIVA")
        ET.SubElement(cess_iva, "IdPaese").text = "IT"
        ET.SubElement(cess_iva, "IdCodice").text = cess.get("piva")
    if cess.get("cf"):
        ET.SubElement(cess_anag, "CodiceFiscale").text = cess.get("cf")
    anag_cess = ET.SubElement(cess_anag, "Anagrafica")
    ET.SubElement(anag_cess, "Denominazione").text = cess.get("denominazione", "Cessionario S.r.l.")

    cess_sede = ET.SubElement(cess_el, "Sede")
    ET.SubElement(cess_sede, "Indirizzo").text = cess.get("indirizzo", "Via Milano 1")
    ET.SubElement(cess_sede, "CAP").text = cess.get("cap", "20100")
    ET.SubElement(cess_sede, "Comune").text = cess.get("comune", "Milano")
    ET.SubElement(cess_sede, "Provincia").text = cess.get("provincia", "MI")
    ET.SubElement(cess_sede, "Nazione").text = "IT"

    # --- BODY ---
    body = ET.SubElement(root, "FatturaElettronicaBody")
    d_gen = ET.SubElement(body, "DatiGenerali")
    d_doc = ET.SubElement(d_gen, "DatiGeneraliDocumento")

    doc_info = data.get("documento", {})
    tipo_d = doc_info.get("tipo_documento", "TD01")
    ET.SubElement(d_doc, "TipoDocumento").text = tipo_d
    ET.SubElement(d_doc, "Divisa").text = doc_info.get("divisa", "EUR")
    data_doc_val = doc_info.get("data") or datetime.now().strftime("%Y-%m-%d")
    ET.SubElement(d_doc, "Data").text = data_doc_val
    ET.SubElement(d_doc, "Numero").text = str(doc_info.get("numero", "1"))

    imp_tot = doc_info.get("importo_totale_documento", 0.0)
    if imp_tot > 0:
        ET.SubElement(d_doc, "ImportoTotaleDocumento").text = f"{imp_tot:.2f}"

    if doc_info.get("causale"):
        ET.SubElement(d_doc, "Causale").text = str(doc_info.get("causale"))

    # DDT Riferimento
    for ddt in doc_info.get("ddt_riferimento", []):
        ddt_el = ET.SubElement(d_gen, "DatiDDT")
        ET.SubElement(ddt_el, "NumeroDDT").text = str(ddt.get("numero", ""))
        ET.SubElement(ddt_el, "DataDDT").text = str(ddt.get("data", ""))
        for l_num in ddt.get("linee", []):
            ET.SubElement(ddt_el, "RiferimentoNumeroLinea").text = str(l_num)

    # Beni e Servizi
    b_serv = ET.SubElement(body, "DatiBeniServizi")
    linee = data.get("linee", [])
    if not linee:
        # Linea minima di fallback se non specificata
        linee = [{
            "numero_linea": 1,
            "descrizione": "Servizio professionale",
            "quantita": 1.0,
            "prezzo_unitario": imp_tot or 100.0,
            "prezzo_totale": imp_tot or 100.0,
            "aliquota_iva": 22.0
        }]

    for idx, lin in enumerate(linee, start=1):
        det_l = ET.SubElement(b_serv, "DettaglioLinee")
        ET.SubElement(det_l, "NumeroLinea").text = str(lin.get("numero_linea", idx))

        if lin.get("codice_articolo"):
            c_art = ET.SubElement(det_l, "CodiceArticolo")
            ET.SubElement(c_art, "CodiceTipo").text = "INTERNAL"
            ET.SubElement(c_art, "CodiceValore").text = str(lin.get("codice_articolo"))

        ET.SubElement(det_l, "Descrizione").text = str(lin.get("descrizione", f"Articolo {idx}"))
        q = float(lin.get("quantita", 1.0))
        ET.SubElement(det_l, "Quantita").text = f"{q:.2f}"
        if lin.get("unita_misura"):
            ET.SubElement(det_l, "UnitaMisura").text = str(lin.get("unita_misura"))
        pu = float(lin.get("prezzo_unitario", 0.0))
        ET.SubElement(det_l, "PrezzoUnitario").text = f"{pu:.2f}"

        pt = float(lin.get("prezzo_totale", pu * q))
        ET.SubElement(det_l, "PrezzoTotale").text = f"{pt:.2f}"
        aliq = float(lin.get("aliquota_iva", 22.0))
        ET.SubElement(det_l, "AliquotaIVA").text = f"{aliq:.2f}"

    # Dati Riepilogo IVA
    riepiloghi = data.get("riepilogo_iva", [])
    if not riepiloghi:
        # Calcolo automatico dai totali delle linee
        tot_imp = sum(float(l.get("prezzo_totale", 0.0)) for l in linee)
        imposta_calc = round(tot_imp * 0.22, 2)
        riepiloghi = [{
            "aliquota_iva": 22.0,
            "imponibile_importo": tot_imp,
            "imposta": imposta_calc,
            "esigibilita_iva": "I"
        }]

    for r in riepiloghi:
        d_riep = ET.SubElement(b_serv, "DatiRiepilogo")
        ET.SubElement(d_riep, "AliquotaIVA").text = f"{float(r.get('aliquota_iva', 22.0)):.2f}"
        if r.get("natura"):
            ET.SubElement(d_riep, "Natura").text = str(r.get("natura"))
        ET.SubElement(d_riep, "ImponibileImporto").text = f"{float(r.get('imponibile_importo', 0.0)):.2f}"
        ET.SubElement(d_riep, "Imposta").text = f"{float(r.get('imposta', 0.0)):.2f}"
        ET.SubElement(d_riep, "EsigibilitaIVA").text = str(r.get("esigibilita_iva", "I"))

    # Dati Pagamento
    pagamenti = data.get("pagamenti", [])
    if pagamenti:
        d_pag = ET.SubElement(body, "DatiPagamento")
        ET.SubElement(d_pag, "CondizioniPagamento").text = pagamenti[0].get("condizioni", "TP02")
        for p in pagamenti:
            det_p = ET.SubElement(d_pag, "DettaglioPagamento")
            ET.SubElement(det_p, "ModalitaPagamento").text = p.get("modalita", "MP05")
            if p.get("scadenza"):
                ET.SubElement(det_p, "DataScadenzaPagamento").text = str(p.get("scadenza"))
            imp_p = float(p.get("importo", imp_tot))
            ET.SubElement(det_p, "ImportoPagamento").text = f"{imp_p:.2f}"
            if p.get("istituto"):
                ET.SubElement(det_p, "IstitutoFinanziario").text = str(p.get("istituto"))
            if p.get("iban"):
                ET.SubElement(det_p, "IBAN").text = str(p.get("iban"))

    # Generazione stringa XML formattata con indentazione
    ET.indent(root, space="  ", level=0)
    xml_header = '<?xml version="1.0" encoding="UTF-8"?>\n'
    xml_body = ET.tostring(root, encoding="utf-8").decode("utf-8")
    full_xml = xml_header + xml_body

    # Blocco salvavita anti-svuotamento e scrittura su disco
    if out_path:
        if len(full_xml.strip()) < 50:
            raise ValueError("Blocco salvavita: la fattura generata contiene meno di 50 caratteri!")
        out_dir = os.path.dirname(os.path.abspath(out_path))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        if os.path.exists(out_path):
            shutil.copy2(out_path, out_path + ".bak")
        with open(out_path, "w", encoding="utf-8") as f_out:
            f_out.write(full_xml)

    return full_xml


# =====================================================================
# 5. INTERFACCIA A RIGA DI COMANDO (CLI)
# =====================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="FatturaPA Engine - Ispezione, Sbustamento P7M CAdES, Riconciliazione e Generazione XML."
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando da eseguire")

    # 1. inspect
    p_inspect = subparsers.add_parser("inspect", help="Ispezione e quadratura matematica di un file .xml o .xml.p7m")
    p_inspect.add_argument("file", help="Percorso del file FatturaPA (.xml o .xml.p7m)")
    p_inspect.add_argument("--pretty", action="store_true", help="Formatta l'output JSON con indentazione a 2 spazi")

    # 2. extract-p7m
    p_extract = subparsers.add_parser("extract-p7m", help="Sbusta un file CAdES-BES .p7m estraendo il contenuto (XML/PDF)")
    p_extract.add_argument("file", help="Percorso del file firmato .p7m")
    p_extract.add_argument("-o", "--out", dest="out", help="Percorso output per il file estratto")

    # 3. reconcile
    p_reconcile = subparsers.add_parser("reconcile", help="Confronta una FatturaPA con un Preventivo/DDT (JSON, XLSX o PDF)")
    p_reconcile.add_argument("fattura", help="Percorso del file FatturaPA (.xml o .xml.p7m)")
    p_reconcile.add_argument("target", nargs="?", help="Percorso del file target di riscontro (JSON, XLSX, PDF)")
    p_reconcile.add_argument("--against", dest="against", help="Percorso del file target di riscontro (alternativo)")
    p_reconcile.add_argument("--pretty", action="store_true", help="Formatta l'output JSON con indentazione")

    # 4. generate
    p_generate = subparsers.add_parser("generate", help="Genera un file XML FatturaPA 1.2.2 valido da payload JSON")
    p_generate.add_argument("payload", help="Percorso del file JSON contenente il payload o stringa JSON")
    p_generate.add_argument("-o", "--out", dest="out", help="Percorso del file XML di output da salvare")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    try:
        if args.command == "inspect":
            result = inspect_invoice(args.file)
            indent = 2 if args.pretty else None
            print(json.dumps(result, ensure_ascii=False, indent=indent))

        elif args.command == "extract-p7m":
            out_file = args.out
            if not out_file:
                # Deduce il nome togliendo .p7m
                if args.file.lower().endswith(".p7m"):
                    out_file = args.file[:-4]
                else:
                    out_file = args.file + ".extracted"
            extracted_bytes = extract_p7m(args.file, out_path=out_file)
            print(f"[OK] Contenuto sbustato con successo ({len(extracted_bytes)} bytes) in: {out_file}")

        elif args.command == "reconcile":
            target_file = args.against or args.target
            if not target_file:
                sys.stderr.write("Errore: specificare il file target di riscontro con --against o secondo argomento posizionale.\n")
                sys.exit(1)
            result = reconcile(args.fattura, target_file)
            indent = 2 if args.pretty else None
            print(json.dumps(result, ensure_ascii=False, indent=indent))

        elif args.command == "generate":
            xml_res = generate_fatturapa_xml(args.payload, out_path=args.out)
            if args.out:
                print(f"[OK] FatturaPA XML 1.2.2 generata con successo in: {args.out}")
            else:
                print(xml_res)

    except Exception as e:
        sys.stderr.write(f"Errore fatturapa_engine: {e}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
