#!/usr/bin/env python3
r"""
tools/pec_engine.py - Motore di Parsing, Ispezione, Riconciliazione e Creazione Bozze PEC (AgID DPR 68/2005)

Caratteristiche:
1. Ispezione ed estrazione trasparente buste PEC RFC 822 / S/MIME:
   - Parsing completo di daticert.xml (tipo ricevuta, identificativo, msgid originale, gestore emittente, ecc.).
   - Estrazione ed ispezione trasparente di postacert.eml (messaggio originale, corpo testo/HTML, allegati di business effettivi).
   - Isolamento e bypass delle firme digitali della busta di trasporto (smime.p7s).
2. Riconciliazione cartella locale .eml o casella IMAP:
   - Accoppiamento automatico tra PEC inviate e relative ricevute di Accettazione e Avvenuta Consegna.
   - Matching deterministico tramite Message-ID / daticert.xml <msgid> / X-Riferimento-Message-ID.
   - Individuazione automatica anomalie: PEC senza ricevuta di consegna (dopo N ore), errori o mancate accettazioni.
3. Creazione Bozze Sicure PEC (Safe Drafts by Default):
   - Creazione file .eml conforme in cartella locale (Drafts_PEC/) o via IMAP APPEND con flag \Draft.
   - Nessun invio SMTP automatico senza conferma esplicita.
4. Funzioni ausiliarie per generazione sintetici PEC per testing e sandbox.
"""

import os
import sys
import json
import re
import base64
import shlex
import html
import argparse
import datetime
import time
import email
from email import policy
from email.message import EmailMessage
import email.utils
import xml.etree.ElementTree as ET
import mimetypes
import uuid
from html.parser import HTMLParser
from typing import Dict, Any, List, Optional, Tuple, Union

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Percorsi di riferimento
DIR_PATH = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(DIR_PATH)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# Tipi PEC AgID (DPR 68/2005)
PEC_TYPES_DESC = {
    "posta-certificata": {
        "desc": "Busta di Trasporto (Messaggio PEC)",
        "is_receipt": False,
        "is_transport": True
    },
    "accettazione": {
        "desc": "Ricevuta di Accettazione",
        "is_receipt": True,
        "is_transport": False
    },
    "avvenuta-consegna": {
        "desc": "Ricevuta di Avvenuta Consegna",
        "is_receipt": True,
        "is_transport": False
    },
    "presa-in-carico": {
        "desc": "Ricevuta di Presa in Carico",
        "is_receipt": True,
        "is_transport": False
    },
    "non-accettazione": {
        "desc": "Ricevuta di Non Accettazione (Anomalia/Rifiuto)",
        "is_receipt": True,
        "is_transport": False,
        "is_error": True
    },
    "errore-consegna": {
        "desc": "Ricevuta di Errore di Consegna (Mancata Consegna)",
        "is_receipt": True,
        "is_transport": False,
        "is_error": True
    },
    "preavviso-errore-consegna": {
        "desc": "Preavviso di Errore di Consegna (Temporaneo)",
        "is_receipt": True,
        "is_transport": False,
        "is_warning": True
    },
    "rilevazione-virus": {
        "desc": "Ricevuta di Rilevazione Virus",
        "is_receipt": True,
        "is_transport": False,
        "is_error": True
    }
}


class HTMLTextExtractor(HTMLParser):
    """Estrae testo formattato da HTML usando la libreria standard."""
    def __init__(self):
        super().__init__()
        self.result = []
        self.ignore = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ('script', 'style', 'head', 'title', 'meta'):
            self.ignore = True
        elif t in ('p', 'div', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.result.append('\n')
        elif t == 'br':
            self.result.append('\n')
        elif t == 'li':
            self.result.append('\n• ')

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ('script', 'style', 'head', 'title', 'meta'):
            self.ignore = False
        elif t in ('p', 'div', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self.result.append('\n')

    def handle_data(self, data):
        if not self.ignore:
            text = data
            if text:
                self.result.append(text)

    def get_text(self):
        raw = "".join(self.result)
        lines = [line.strip() for line in raw.split('\n')]
        cleaned = []
        last_empty = False
        for l in lines:
            if not l:
                if not last_empty:
                    cleaned.append("")
                    last_empty = True
            else:
                cleaned.append(l)
                last_empty = False
        return "\n".join(cleaned).strip()


def html_to_plain_text(html_content: str) -> str:
    """Converte frammenti o pagine HTML in testo leggibile pulito."""
    if not html_content:
        return ""
    try:
        parser = HTMLTextExtractor()
        parser.feed(html_content)
        parsed = parser.get_text()
        return html.unescape(parsed)
    except Exception:
        no_tags = re.sub(r'<[^>]+>', ' ', html_content)
        return html.unescape(re.sub(r'\s+', ' ', no_tags)).strip()


def normalize_msg_id(msg_id: Optional[str]) -> str:
    """Normalizza un Message-ID rimuovendo spazi, parentesi angolari ed apici."""
    if not msg_id:
        return ""
    clean = str(msg_id).strip()
    clean = re.sub(r'^[<\s]+|[>\s]+$', '', clean)
    return clean.strip()


def _strip_ns(tag: str) -> str:
    """Rimuove prefisso di namespace XML: {http://...}elem -> elem."""
    if not tag:
        return ""
    return re.sub(r'\{.*?\}', '', tag)


# ==============================================================================
# 1. PARSING daticert.xml
# ==============================================================================

def parse_daticert_xml(xml_content: Union[str, bytes]) -> Dict[str, Any]:
    """
    Effettua il parsing semantico completo del file daticert.xml certificato dal gestore PEC.
    Restituisce un dizionario con tutti i metadati legali estratti.
    """
    if isinstance(xml_content, str):
        xml_bytes = xml_content.encode('utf-8', errors='replace')
    else:
        xml_bytes = xml_content

    try:
        root = ET.fromstring(xml_bytes)
    except Exception as e:
        return {
            "error": f"Errore parsing XML daticert: {e}",
            "raw_preview": xml_bytes[:300].decode('utf-8', errors='replace')
        }

    # Verifica tag root
    root_tag = _strip_ns(root.tag).lower()
    if root_tag != "postacert":
        # Tentativo di individuare postacert tra i figli
        found = None
        for child in root.iter():
            if _strip_ns(child.tag).lower() == "postacert":
                found = child
                break
        if found is not None:
            root = found
        else:
            return {
                "error": f"Tag root non conforme ({root.tag} invece di postacert)",
                "raw_preview": xml_bytes[:300].decode('utf-8', errors='replace')
            }

    tipo = (root.attrib.get('tipo') or '').strip().lower()
    errore = (root.attrib.get('errore') or '').strip()

    mittente = ""
    destinatari = []
    risposte = ""
    oggetto = ""
    gestore_emittente = ""
    data_str = ""
    data_zona = ""
    tipo_ricevuta = ""
    identificativo = ""
    msgid_originale = ""
    estensioni = []
    errori_dati = []

    for child in root:
        ctag = _strip_ns(child.tag).lower()
        if ctag == "intestazione":
            for el in child:
                etag = _strip_ns(el.tag).lower()
                text = (el.text or "").strip()
                if etag == "mittente":
                    mittente = text
                elif etag == "destinatari":
                    destinatari.append({
                        "tipo": el.attrib.get('tipo', 'a'),
                        "indirizzo": text
                    })
                elif etag == "risposte":
                    risposte = text
                elif etag == "oggetto":
                    oggetto = text

        elif ctag == "dati":
            for el in child:
                etag = _strip_ns(el.tag).lower()
                text = (el.text or "").strip()
                if etag == "gestore-emittente":
                    gestore_emittente = text
                elif etag == "data":
                    if text:
                        data_str = text
                    else:
                        giorno = ""
                        ora = ""
                        for sub in el:
                            stag = _strip_ns(sub.tag).lower()
                            if stag == "giorno":
                                giorno = (sub.text or "").strip()
                            elif stag == "ora":
                                ora = (sub.text or "").strip()
                        data_str = f"{giorno} {ora}".strip()
                    data_zona = el.attrib.get('zona', '')
                elif etag == "ricevuta":
                    tipo_ricevuta = el.attrib.get('tipo', '')
                elif etag == "identificativo":
                    identificativo = text
                elif etag == "msgid":
                    msgid_originale = normalize_msg_id(text)
                elif etag == "errore":
                    errori_dati.append(text)
                elif etag == "estensione":
                    estensioni.append(text)

        elif ctag == "errore":
            errori_dati.append((child.text or "").strip())

    desc_info = PEC_TYPES_DESC.get(tipo, {
        "desc": f"Tipo PEC non standard ({tipo})",
        "is_receipt": "ricevuta" in tipo or "consegna" in tipo or "accettazione" in tipo,
        "is_transport": tipo == "posta-certificata"
    })

    return {
        "tipo": tipo,
        "tipo_desc": desc_info.get("desc"),
        "is_receipt": desc_info.get("is_receipt", False),
        "is_transport": desc_info.get("is_transport", False),
        "is_error": desc_info.get("is_error", False) or bool(errore),
        "errore": errore,
        "errori_dettaglio": errori_dati,
        "mittente": mittente,
        "destinatari": destinatari,
        "risposte": risposte,
        "oggetto": oggetto,
        "gestore_emittente": gestore_emittente,
        "data": data_str,
        "data_zona": data_zona,
        "tipo_ricevuta": tipo_ricevuta,
        "identificativo": identificativo,
        "msgid": msgid_originale,
        "estensioni": estensioni
    }


# ==============================================================================
# 2. ISPEZIONE BUSTA PEC & postacert.eml
# ==============================================================================

def extract_part_bytes(part: Any) -> bytes:
    """Estrae i byte effettivi di una parte MIME gestendo sia payload grezzi, EmailMessage che codifiche Base64."""
    import base64
    cte = str(part.get('Content-Transfer-Encoding') or '').lower().strip()

    # Tentativo 1: get_payload(decode=True) se non è multipart
    try:
        if not part.is_multipart():
            dec = part.get_payload(decode=True)
            if dec:
                return dec
    except Exception:
        pass

    # Tentativo 2: get_payload()
    pl = part.get_payload()
    if isinstance(pl, list) and len(pl) > 0:
        inner = pl[0]
        if isinstance(inner, (email.message.Message, EmailMessage)):
            if len(inner.keys()) > 0:
                return inner.as_bytes()
            inner_pl = inner.get_payload()
            if isinstance(inner_pl, str):
                try:
                    return base64.b64decode(inner_pl)
                except Exception:
                    return inner_pl.encode('utf-8')
        elif isinstance(inner, bytes):
            return inner
        elif isinstance(inner, str):
            try:
                return base64.b64decode(inner)
            except Exception:
                return inner.encode('utf-8')

    elif isinstance(pl, (email.message.Message, EmailMessage)):
        if len(pl.keys()) > 0:
            return pl.as_bytes()
        inner_pl = pl.get_payload()
        if isinstance(inner_pl, str):
            try:
                return base64.b64decode(inner_pl)
            except Exception:
                return inner_pl.encode('utf-8')

    elif isinstance(pl, bytes):
        if cte == 'base64':
            try:
                return base64.b64decode(pl)
            except Exception:
                pass
        return pl

    elif isinstance(pl, str):
        if cte == 'base64' or (re.match(r'^[A-Za-z0-9+/=\s]+$', pl) and not pl.strip().startswith(('From:', 'Received:', 'MIME:'))):
            try:
                return base64.b64decode(pl)
            except Exception:
                pass
        return pl.encode('utf-8')

    try:
        return part.as_bytes()
    except Exception:
        return b""


def inspect_eml(eml_input: Union[str, bytes, EmailMessage], extract_dir: Optional[str] = None) -> Dict[str, Any]:
    """
    Ispeziona una busta PEC RFC 822 / S/MIME da file .eml, byte grezzi o EmailMessage.
    
    Estrae:
    1. Metadati dell'involucro esterno (trasporto).
    2. daticert.xml decodificato e validato.
    3. postacert.eml originale incapsulato con estrazione trasparente di:
       - Mittente/Destinatario originali
       - Data e Oggetto originale
       - Testo corpo originale (plain ed HTML)
       - Allegati di business reali (filtrando smime.p7s)
    4. Se extract_dir è fornito, salva daticert.xml, postacert.eml e tutti gli allegati di business.
    """
    raw_bytes = None
    msg = None
    source_filename = None

    if isinstance(eml_input, str):
        if os.path.exists(eml_input):
            source_filename = os.path.basename(eml_input)
            with open(eml_input, 'rb') as f:
                raw_bytes = f.read()
            msg = email.message_from_bytes(raw_bytes, policy=policy.default)
        else:
            raise FileNotFoundError(f"File EML non trovato: {eml_input}")
    elif isinstance(eml_input, bytes):
        raw_bytes = eml_input
        msg = email.message_from_bytes(raw_bytes, policy=policy.default)
    elif isinstance(eml_input, (EmailMessage, email.message.Message)):
        msg = eml_input
        raw_bytes = msg.as_bytes()
    else:
        raise ValueError("eml_input deve essere un percorso stringa, bytes o EmailMessage")

    # Headers involucro esterno
    envelope_headers = {
        "from": str(msg.get("From", "")),
        "to": str(msg.get("To", "")),
        "cc": str(msg.get("Cc", "")),
        "date": str(msg.get("Date", "")),
        "subject": str(msg.get("Subject", "")),
        "message_id": normalize_msg_id(msg.get("Message-ID", "")),
        "x_riferimento_msgid": normalize_msg_id(msg.get("X-Riferimento-Message-ID", "")),
        "x_ricevuta": str(msg.get("X-Ricevuta", "")).strip().lower(),
        "x_tipo_ricevuta": str(msg.get("X-TipoRicevuta", "")).strip().lower(),
        "x_trasporto": str(msg.get("X-Trasporto", "")).strip().lower(),
        "x_unsent": str(msg.get("X-Unsent", "")).strip()
    }

    daticert_xml_bytes = None
    postacert_eml_bytes = None
    envelope_attachments = []
    saved_files = []

    if extract_dir:
        os.makedirs(extract_dir, exist_ok=True)

    att_idx = 1
    for part in msg.walk():
        fn = part.get_filename() or ""
        ct = str(part.get_content_type() or "").lower()
        cd = str(part.get_content_disposition() or "").lower()

        is_postacert = fn.lower() == "postacert.eml" or ct == "message/rfc822"
        if part.is_multipart() and not is_postacert:
            continue

        # Rilevamento daticert.xml
        if fn.lower() == "daticert.xml" or (ct in ("text/xml", "application/xml") and "daticert" in fn.lower()):
            payload = part.get_payload(decode=True)
            if payload is None:
                c = part.get_content()
                payload = c.encode('utf-8') if isinstance(c, str) else bytes(c)
            daticert_xml_bytes = payload
            if extract_dir:
                dc_path = os.path.join(extract_dir, "daticert.xml")
                with open(dc_path, "wb") as f_out:
                    f_out.write(daticert_xml_bytes)
                saved_files.append({"type": "daticert_xml", "path": dc_path, "size": len(daticert_xml_bytes)})

        # Rilevamento postacert.eml
        elif is_postacert or fn.lower().endswith(".eml"):
            postacert_eml_bytes = extract_part_bytes(part)
            if extract_dir and postacert_eml_bytes:
                pc_path = os.path.join(extract_dir, "postacert.eml")
                with open(pc_path, "wb") as f_out:
                    f_out.write(postacert_eml_bytes)
                saved_files.append({"type": "postacert_eml", "path": pc_path, "size": len(postacert_eml_bytes)})

        # Altri allegati dell'involucro esterno
        elif fn:
            payload = part.get_payload(decode=True)
            size = len(payload) if payload else 0
            is_sig = fn.lower().endswith(('.p7s', '.p7m')) and 'smime' in fn.lower()
            envelope_attachments.append({
                "index": att_idx,
                "filename": fn,
                "mimeType": ct,
                "size": size,
                "is_signature": is_sig
            })
            att_idx += 1

    # Analisi daticert.xml
    daticert_info = None
    if daticert_xml_bytes:
        daticert_info = parse_daticert_xml(daticert_xml_bytes)

    # Determinazione tipo PEC
    pec_type = "non-pec"
    pec_type_desc = "Email Ordinaria (Non PEC)"
    is_pec = False

    if daticert_info and not daticert_info.get("error"):
        is_pec = True
        pec_type = daticert_info.get("tipo") or "posta-certificata"
        pec_type_desc = daticert_info.get("tipo_desc") or pec_type
    elif envelope_headers["x_ricevuta"]:
        is_pec = True
        pec_type = envelope_headers["x_ricevuta"]
        pec_type_desc = PEC_TYPES_DESC.get(pec_type, {}).get("desc", f"Ricevuta ({pec_type})")
    elif envelope_headers["x_trasporto"] == "posta-certificata" or postacert_eml_bytes is not None:
        is_pec = True
        pec_type = "posta-certificata"
        pec_type_desc = PEC_TYPES_DESC["posta-certificata"]["desc"]
    elif envelope_headers["x_riferimento_msgid"]:
        is_pec = True
        pec_type = "ricevuta"
        pec_type_desc = "Ricevuta PEC Generica"

    # Analisi del messaggio originale (postacert.eml se presente, altrimenti corpo esterno)
    original_message = {
        "present": False,
        "message_id": "",
        "from": "",
        "to": "",
        "cc": "",
        "date": "",
        "subject": "",
        "body_text": "",
        "body_plain": "",
        "body_html": "",
        "attachments": []
    }
    business_attachments = []

    def _extract_part_payload_b64(part_obj, max_bytes: int = 10 * 1024 * 1024) -> Tuple[bytes, int, str]:
        payload = part_obj.get_payload(decode=True)
        if payload is None:
            try:
                c = part_obj.get_content()
                payload = c.encode('utf-8') if isinstance(c, str) else bytes(c)
            except Exception:
                payload = b""
        size = len(payload) if payload else 0
        b64 = base64.b64encode(payload).decode('ascii') if (payload and size <= max_bytes) else ""
        return payload or b"", size, b64

    if postacert_eml_bytes:
        try:
            inner_msg = email.message_from_bytes(postacert_eml_bytes, policy=policy.default)
            original_message["present"] = True
            original_message["message_id"] = normalize_msg_id(inner_msg.get("Message-ID", ""))
            original_message["from"] = str(inner_msg.get("From", ""))
            original_message["to"] = str(inner_msg.get("To", ""))
            original_message["cc"] = str(inner_msg.get("Cc", ""))
            original_message["date"] = str(inner_msg.get("Date", ""))
            original_message["subject"] = str(inner_msg.get("Subject", ""))

            inner_plain = []
            inner_html = []
            inner_att_idx = 1

            for part in inner_msg.walk():
                if part.is_multipart():
                    continue

                fn = part.get_filename()
                ct = str(part.get_content_type() or "").lower()
                cd = str(part.get_content_disposition() or "").lower()
                cid = str(part.get("Content-ID", "")).strip("<>").strip()

                if cd == "attachment" or (fn and cd != "inline"):
                    payload, size, b64 = _extract_part_payload_b64(part)
                    clean_fn = fn if fn else f"business_attachment_{inner_att_idx}"

                    att_item = {
                        "index": inner_att_idx,
                        "filename": clean_fn,
                        "mimeType": ct,
                        "size": size,
                        "disposition": cd or "attachment",
                        "content_id": cid,
                        "content_b64": b64
                    }
                    original_message["attachments"].append(att_item)
                    business_attachments.append(att_item)

                    if extract_dir and payload:
                        out_path = os.path.join(extract_dir, clean_fn)
                        with open(out_path, "wb") as f_att:
                            f_att.write(payload)
                        saved_files.append({"type": "business_attachment", "path": out_path, "size": size})

                    inner_att_idx += 1

                elif fn or cid:  # Inline attachment con nome file o Content-ID
                    payload, size, b64 = _extract_part_payload_b64(part)
                    ext_guess = mimetypes.guess_extension(ct) or ""
                    clean_fn = fn if fn else f"inline_{inner_att_idx}{ext_guess}"
                    att_item = {
                        "index": inner_att_idx,
                        "filename": clean_fn,
                        "mimeType": ct,
                        "size": size,
                        "disposition": "inline",
                        "content_id": cid,
                        "content_b64": b64
                    }
                    original_message["attachments"].append(att_item)
                    business_attachments.append(att_item)
                    inner_att_idx += 1

                elif ct == "text/plain":
                    try:
                        text = part.get_content()
                    except Exception:
                        payload = part.get_payload(decode=True)
                        cs = part.get_content_charset() or 'utf-8'
                        text = payload.decode(cs, errors='replace') if payload else ""
                    if text:
                        inner_plain.append(text)

                elif ct == "text/html":
                    try:
                        text = part.get_content()
                    except Exception:
                        payload = part.get_payload(decode=True)
                        cs = part.get_content_charset() or 'utf-8'
                        text = payload.decode(cs, errors='replace') if payload else ""
                    if text:
                        inner_html.append(text)

            bp = "\n\n".join(inner_plain).strip()
            bh = "\n\n".join(inner_html).strip()
            original_message["body_plain"] = bp
            original_message["body_html"] = bh
            if bp:
                original_message["body_text"] = bp
            elif bh:
                original_message["body_text"] = html_to_plain_text(bh)

        except Exception as e:
            original_message["error"] = f"Errore parsing postacert.eml: {e}"

    else:
        # Se non c'è postacert.eml (es. PEC inviata grezza o ricevuta breve)
        # estraiamo corpo e allegati dall'involucro esterno ignorando solo firme S/MIME
        outer_plain = []
        outer_html = []
        for part in msg.walk():
            if part.is_multipart():
                continue
            fn = part.get_filename() or ""
            fn_low = fn.lower()
            ct = str(part.get_content_type() or "").lower()
            cd = str(part.get_content_disposition() or "").lower()
            cid = str(part.get("Content-ID", "")).strip("<>").strip()

            if fn_low in ("smime.p7s", "smime.p7m"):
                continue

            if cd == "attachment" or (fn and cd != "inline"):
                payload, size, b64 = _extract_part_payload_b64(part)
                clean_fn = fn if fn else f"attachment_{len(business_attachments) + 1}"
                b_item = {
                    "index": len(business_attachments) + 1,
                    "filename": clean_fn,
                    "mimeType": ct,
                    "size": size,
                    "disposition": cd or "attachment",
                    "content_id": cid,
                    "content_b64": b64
                }
                business_attachments.append(b_item)
            elif fn or cid:
                payload, size, b64 = _extract_part_payload_b64(part)
                ext_guess = mimetypes.guess_extension(ct) or ""
                clean_fn = fn if fn else f"inline_{len(business_attachments) + 1}{ext_guess}"
                b_item = {
                    "index": len(business_attachments) + 1,
                    "filename": clean_fn,
                    "mimeType": ct,
                    "size": size,
                    "disposition": "inline",
                    "content_id": cid,
                    "content_b64": b64
                }
                business_attachments.append(b_item)
            elif ct == "text/plain":
                try:
                    t = part.get_content()
                except Exception:
                    p = part.get_payload(decode=True)
                    cs = part.get_content_charset() or 'utf-8'
                    t = p.decode(cs, errors='replace') if p else ""
                if t:
                    outer_plain.append(t)
            elif ct == "text/html":
                try:
                    t = part.get_content()
                except Exception:
                    p = part.get_payload(decode=True)
                    cs = part.get_content_charset() or 'utf-8'
                    t = p.decode(cs, errors='replace') if p else ""
                if t:
                    outer_html.append(t)

        bp = "\n\n".join(outer_plain).strip()
        bh = "\n\n".join(outer_html).strip()
        original_message["present"] = True if bp or bh or business_attachments else False
        original_message["message_id"] = envelope_headers["message_id"]
        original_message["from"] = envelope_headers["from"]
        original_message["to"] = envelope_headers["to"]
        original_message["subject"] = envelope_headers["subject"]
        original_message["date"] = envelope_headers["date"]
        original_message["body_plain"] = bp
        original_message["body_html"] = bh
        original_message["body_text"] = bp if bp else html_to_plain_text(bh)
        original_message["attachments"] = business_attachments

    # Risultato consolidato
    raw_headers = [{"name": str(k), "value": str(v)} for k, v in msg.items()]
    is_draft_flag = envelope_headers.get("x_unsent") in ("1", "yes", "true") or "draft" in envelope_headers.get("x_unsent", "").lower()

    return {
        "success": True,
        "is_pec": is_pec,
        "is_draft": is_draft_flag,
        "pec_type": pec_type,
        "pec_type_desc": pec_type_desc,
        "is_receipt": PEC_TYPES_DESC.get(pec_type, {}).get("is_receipt", False),
        "is_transport_envelope": PEC_TYPES_DESC.get(pec_type, {}).get("is_transport", False),
        "source_filename": source_filename,
        "envelope_headers": envelope_headers,
        "raw_headers": raw_headers,
        "daticert": daticert_info,
        "has_postacert_eml": postacert_eml_bytes is not None,
        "original_message": original_message,
        "business_attachments": business_attachments,
        "envelope_attachments": envelope_attachments,
        "extracted_files": saved_files
    }


def inspect_imap_message(
    account_name: str,
    msg_id: str,
    folder: str = "INBOX",
    extract_dir: Optional[str] = None,
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Scarica un messaggio PEC grezzo tramite il transport unificato di `email_tool`
    (IMAP diretto locale oppure Cloudflare Worker remoto) e lo ispeziona con `inspect_eml`.
    """
    import email_tool

    actual_folder, raw_bytes, _meta = email_tool.fetch_raw_email(
        account_name=account_name,
        msg_id=str(msg_id),
        folder=folder,
        mark_seen=False,
        transport_mode=transport_mode,
    )
    res = inspect_eml(raw_bytes, extract_dir=extract_dir)
    res["imap_id"] = str(msg_id)
    res["imap_folder"] = actual_folder
    return res


# ==============================================================================
# 3. RICONCILIAZIONE RICEVUTE PEC (ACCOPPIAMENTO & MISSING DETECTION)
# ==============================================================================

def parse_date_loose(date_str: str) -> Optional[datetime.datetime]:
    """Tenta il parsing di una stringa data RFC 2822 o ISO/italiana."""
    if not date_str:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        pass

    # Formati italiani es: "11/11/2026 09:15:22"
    patterns = [
        ("%d/%m/%Y %H:%M:%S", False),
        ("%d/%m/%Y %H:%M", False),
        ("%Y-%m-%d %H:%M:%S", False),
        ("%Y-%m-%dT%H:%M:%S", False)
    ]
    for p, _ in patterns:
        try:
            naive = datetime.datetime.strptime(date_str.strip(), p)
            return naive.replace(tzinfo=datetime.timezone.utc)
        except Exception:
            continue
    return None


def reconcile_eml_folder(folder_path: str, max_age_hours: float = 24.0) -> Dict[str, Any]:
    """
    Riconcilia un archivio PEC (cartella di file .eml):
    1. Scansiona tutti i file .eml presenti.
    2. Identifica PEC inviate e ricevute (Accettazione, Consegna, Errori).
    3. Accoppia automaticamente ogni PEC inviata con la ricevuta di Accettazione e di Consegna
       tramite matching di Message-ID / daticert.xml <msgid> / X-Riferimento-Message-ID.
    4. Rileva e segnala PEC prive di ricevuta di consegna dopo max_age_hours (default 24h).
    """
    if not os.path.exists(folder_path):
        raise FileNotFoundError(f"Cartella non trovata: {folder_path}")

    files = [f for f in os.listdir(folder_path) if f.lower().endswith('.eml')]
    files.sort()

    scanned = []
    sent_pecs = []
    accettazioni_by_ref = {}
    consegne_by_ref = {}
    errori_by_ref = {}
    altre_ricevute = []

    for fn in files:
        fpath = os.path.join(folder_path, fn)
        try:
            info = inspect_eml(fpath)
            info["file_name"] = fn
            info["file_path"] = fpath
            scanned.append(info)

            ptype = info.get("pec_type")
            is_rcpt = info.get("is_receipt", False)
            dcert = info.get("daticert") or {}

            # Riferimento message-id citato nella ricevuta
            ref_id = normalize_msg_id(
                dcert.get("msgid") or
                info["envelope_headers"].get("x_riferimento_msgid") or
                ""
            )

            # Classificazione
            if ptype == "accettazione" or (is_rcpt and "accettazione" in ptype):
                if ref_id:
                    accettazioni_by_ref.setdefault(ref_id.lower(), []).append(info)
                else:
                    altre_ricevute.append(info)

            elif ptype == "avvenuta-consegna" or (is_rcpt and "consegna" in ptype and "errore" not in ptype):
                if ref_id:
                    consegne_by_ref.setdefault(ref_id.lower(), []).append(info)
                else:
                    altre_ricevute.append(info)

            elif (info.get("daticert") or {}).get("is_error") or ptype in ("errore-consegna", "non-accettazione", "rilevazione-virus"):
                if ref_id:
                    errori_by_ref.setdefault(ref_id.lower(), []).append(info)
                else:
                    altre_ricevute.append(info)

            else:
                # È un messaggio PEC inviato (o ricevuto da terzi)
                # Un messaggio inviato ha un proprio message-id
                sent_msg_id = normalize_msg_id(
                    (info.get("original_message") or {}).get("message_id") or
                    (info.get("envelope_headers") or {}).get("message_id") or
                    ""
                )
                info["extracted_msg_id"] = sent_msg_id
                sent_pecs.append(info)

        except Exception as e:
            scanned.append({
                "file_name": fn,
                "file_path": fpath,
                "error": f"Errore lettura EML: {e}"
            })

    # Riconciliazione Sent vs Ricevute
    reconciled_items = []
    matched_ref_ids = set()
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    for sent in sent_pecs:
        msg_id = sent.get("extracted_msg_id", "")
        lookup_key = msg_id.lower() if msg_id else ""

        acc_list = accettazioni_by_ref.get(lookup_key, [])
        del_list = consegne_by_ref.get(lookup_key, [])
        err_list = errori_by_ref.get(lookup_key, [])

        if acc_list or del_list or err_list:
            matched_ref_ids.add(lookup_key)

        # Calcolo stato legale
        sent_date_str = sent.get("original_message", {}).get("date") or sent.get("envelope_headers", {}).get("date") or ""
        sent_dt = parse_date_loose(sent_date_str)
        hours_elapsed = None
        if sent_dt:
            hours_elapsed = round((now_utc - sent_dt).total_seconds() / 3600.0, 1)

        has_acc = len(acc_list) > 0
        has_del = len(del_list) > 0
        has_err = len(err_list) > 0

        status = "UNKNOWN"
        legal_validity = "INCOMPLETA"
        warning = None

        if has_err:
            status = "ERRORE_CONSEGNA"
            legal_validity = "FALLITA"
            err_type = err_list[0].get("pec_type")
            warning = f"Ricevuto errore formale dal gestore PEC: {err_type}"

        elif has_acc and has_del:
            status = "CONSEGNATA"
            legal_validity = "PIENA_VALIDITA_LEGALE"

        elif has_acc and not has_del:
            if hours_elapsed is not None and hours_elapsed > max_age_hours:
                status = "MANCATA_CONSEGNA_SOSPETTA"
                legal_validity = "INCOMPLETA"
                warning = (
                    f"ATTENZIONE: Ricevuta di Accettazione presente, ma ricevuta di Consegna NON pervenuta "
                    f"dopo {hours_elapsed} ore dall'invio (soglia limite: {max_age_hours}h)!"
                )
            else:
                status = "IN_ATTESA_CONSEGNA"
                legal_validity = "IN_CORSO"
                warning = f"In attesa della ricevuta di consegna (inviata da {hours_elapsed or 'N/D'} ore)."

        else:
            # Nessuna accettazione e nessuna consegna
            if hours_elapsed is not None and hours_elapsed > max_age_hours:
                status = "NESSUNA_RICEVUTA_SCADUTA"
                legal_validity = "NON_ACCERTATA"
                warning = f"CRITICO: Nessuna ricevuta PEC riscontrata dopo {hours_elapsed} ore!"
            else:
                status = "NESSUNA_RICEVUTA"
                legal_validity = "NON_ACCERTATA"
                warning = "Nessuna ricevuta riscontrata nell'archivio."

        reconciled_items.append({
            "file_name": sent.get("file_name"),
            "file_path": sent.get("file_path"),
            "message_id": msg_id,
            "subject": sent.get("original_message", {}).get("subject") or sent.get("envelope_headers", {}).get("subject"),
            "from": sent.get("original_message", {}).get("from") or sent.get("envelope_headers", {}).get("from"),
            "to": sent.get("original_message", {}).get("to") or sent.get("envelope_headers", {}).get("to"),
            "date": sent_date_str,
            "hours_elapsed": hours_elapsed,
            "status": status,
            "legal_validity": legal_validity,
            "has_accettazione": has_acc,
            "accettazione_files": [a.get("file_name") for a in acc_list],
            "has_consegna": has_del,
            "consegna_files": [c.get("file_name") for c in del_list],
            "has_errori": has_err,
            "errori_files": [e.get("file_name") for e in err_list],
            "warning": warning
        })

    # Ricevute orfane (ricevute che citano un message-id di cui non abbiamo trovato il messaggio inviato)
    orphan_receipts = []
    all_ref_dict = {
        "accettazione": accettazioni_by_ref,
        "consegna": consegne_by_ref,
        "errore": errori_by_ref
    }
    for category, r_dict in all_ref_dict.items():
        for r_id, r_list in r_dict.items():
            if r_id not in matched_ref_ids:
                for r_item in r_list:
                    orphan_receipts.append({
                        "category": category,
                        "file_name": r_item.get("file_name"),
                        "referenced_msg_id": r_id,
                        "subject": r_item.get("envelope_headers", {}).get("subject"),
                        "date": r_item.get("envelope_headers", {}).get("date")
                    })

    # Conteggi di sintesi
    count_delivered = sum(1 for x in reconciled_items if x["status"] == "CONSEGNATA")
    count_pending = sum(1 for x in reconciled_items if x["status"] == "IN_ATTESA_CONSEGNA")
    count_missing_or_delayed = sum(1 for x in reconciled_items if x["status"] in ("MANCATA_CONSEGNA_SOSPETTA", "NESSUNA_RICEVUTA_SCADUTA"))
    count_errors = sum(1 for x in reconciled_items if x["status"] == "ERRORE_CONSEGNA")

    alerts = [x for x in reconciled_items if x["warning"] and x["status"] in ("MANCATA_CONSEGNA_SOSPETTA", "NESSUNA_RICEVUTA_SCADUTA", "ERRORE_CONSEGNA")]

    return {
        "success": True,
        "folder_path": folder_path,
        "total_files_scanned": len(files),
        "total_sent_pec": len(sent_pecs),
        "summary": {
            "delivered_legally_valid": count_delivered,
            "pending_delivery": count_pending,
            "missing_or_delayed_receipts": count_missing_or_delayed,
            "delivery_errors": count_errors,
            "orphan_receipts_count": len(orphan_receipts)
        },
        "items": reconciled_items,
        "alerts": alerts,
        "orphan_receipts": orphan_receipts
    }


def reconcile_imap(
    account_name: str,
    limit: int = 50,
    max_age_hours: float = 24.0,
    folder: Optional[str] = None,
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    r"""
    Riconcilia una casella PEC remota tramite il transport unificato (`email_tool.get_transport`),
    supportando sia IMAP diretto locale (UID) sia Cloudflare Worker remoto senza sessioni duplicate
    e senza alterare i flag \Seen dei messaggi.
    """
    import email_tool

    resolved_name, cfg, transport = email_tool.get_transport(
        account_name=account_name,
        transport_override=transport_mode,
    )

    if folder:
        actual_folder, messages = transport.search(folder=folder, query="ALL", limit=limit * 3)
        sent_folder = actual_folder
        inbox_folder = actual_folder
        all_details = []
        for s in messages:
            mid = str(s["id"])
            try:
                _f, raw_bytes, _meta = transport.fetch_raw(mid, folder=actual_folder, mark_seen=False)
                ins = inspect_eml(raw_bytes)
                ins["imap_id"] = mid
                ins["imap_folder"] = actual_folder
                all_details.append(ins)
            except Exception:
                continue
        sent_details = [x for x in all_details if not x.get("is_receipt")]
        inbox_details = [x for x in all_details if x.get("is_receipt")]
    else:
        sent_folder = transport.find_sent_folder(cfg.get("sent_folder"))
        inbox_folder = "INBOX"

        # 1. Recupera messaggi da Sent (via UID transport unificato)
        actual_sent, sent_messages = transport.search(folder=sent_folder, query="ALL", limit=limit)
        sent_folder = actual_sent
        sent_details = []
        for s in sent_messages:
            mid = str(s["id"])
            try:
                _f, raw_bytes, _meta = transport.fetch_raw(mid, folder=actual_sent, mark_seen=False)
                ins = inspect_eml(raw_bytes)
                ins["imap_id"] = mid
                ins["imap_folder"] = actual_sent
                sent_details.append(ins)
            except Exception:
                continue

        # 2. Recupera ricevute da INBOX (via UID transport unificato)
        actual_inbox, inbox_messages = transport.search(folder=inbox_folder, query="ALL", limit=limit * 2)
        inbox_folder = actual_inbox
        inbox_details = []
        for ib in inbox_messages:
            mid = str(ib["id"])
            try:
                _f, raw_bytes, _meta = transport.fetch_raw(mid, folder=actual_inbox, mark_seen=False)
                ins = inspect_eml(raw_bytes)
                ins["imap_id"] = mid
                ins["imap_folder"] = actual_inbox
                inbox_details.append(ins)
            except Exception:
                continue

    # Esegui riconciliazione su memoria
    accettazioni_by_ref = {}
    consegne_by_ref = {}
    errori_by_ref = {}
    altre_ricevute = []

    for info in inbox_details:
        ptype = info.get("pec_type")
        is_rcpt = info.get("is_receipt", False)
        dcert = info.get("daticert") or {}
        ref_id = normalize_msg_id(
            dcert.get("msgid") or
            info["envelope_headers"].get("x_riferimento_msgid") or
            ""
        )

        if ptype == "accettazione" or (is_rcpt and "accettazione" in ptype):
            if ref_id:
                accettazioni_by_ref.setdefault(ref_id.lower(), []).append(info)
            else:
                altre_ricevute.append(info)
        elif ptype == "avvenuta-consegna" or (is_rcpt and "consegna" in ptype and "errore" not in ptype):
            if ref_id:
                consegne_by_ref.setdefault(ref_id.lower(), []).append(info)
            else:
                altre_ricevute.append(info)
        elif (info.get("daticert") or {}).get("is_error") or ptype in ("errore-consegna", "non-accettazione", "rilevazione-virus"):
            if ref_id:
                errori_by_ref.setdefault(ref_id.lower(), []).append(info)
            else:
                altre_ricevute.append(info)

    reconciled_items = []
    now_utc = datetime.datetime.now(datetime.timezone.utc)

    for sent in sent_details:
        msg_id = normalize_msg_id(
            sent.get("original_message", {}).get("message_id") or
            sent.get("envelope_headers", {}).get("message_id") or
            ""
        )
        lookup_key = msg_id.lower() if msg_id else ""

        acc_list = accettazioni_by_ref.get(lookup_key, [])
        del_list = consegne_by_ref.get(lookup_key, [])
        err_list = errori_by_ref.get(lookup_key, [])

        sent_date_str = sent.get("original_message", {}).get("date") or sent.get("envelope_headers", {}).get("date") or ""
        sent_dt = parse_date_loose(sent_date_str)
        hours_elapsed = round((now_utc - sent_dt).total_seconds() / 3600.0, 1) if sent_dt else None

        has_acc = len(acc_list) > 0
        has_del = len(del_list) > 0
        has_err = len(err_list) > 0

        if has_err:
            status = "ERRORE_CONSEGNA"
            legal_validity = "FALLITA"
            warning = f"Ricevuto errore dal gestore PEC: {err_list[0].get('pec_type')}"
        elif has_acc and has_del:
            status = "CONSEGNATA"
            legal_validity = "PIENA_VALIDITA_LEGALE"
            warning = None
        elif has_acc and not has_del:
            if hours_elapsed is not None and hours_elapsed > max_age_hours:
                status = "MANCATA_CONSEGNA_SOSPETTA"
                legal_validity = "INCOMPLETA"
                warning = f"Accettata ma consegna non pervenuta dopo {hours_elapsed}h (limite {max_age_hours}h)!"
            else:
                status = "IN_ATTESA_CONSEGNA"
                legal_validity = "IN_CORSO"
                warning = f"In attesa ricevuta di consegna (inviata da {hours_elapsed or 'N/D'}h)."
        else:
            status = "NESSUNA_RICEVUTA"
            legal_validity = "NON_ACCERTATA"
            warning = "Nessuna ricevuta trovata in INBOX."

        reconciled_items.append({
            "imap_id": sent.get("imap_id"),
            "imap_folder": sent.get("imap_folder"),
            "message_id": msg_id,
            "subject": sent.get("original_message", {}).get("subject") or sent.get("envelope_headers", {}).get("subject"),
            "from": sent.get("original_message", {}).get("from") or sent.get("envelope_headers", {}).get("from"),
            "to": sent.get("original_message", {}).get("to") or sent.get("envelope_headers", {}).get("to"),
            "date": sent_date_str,
            "hours_elapsed": hours_elapsed,
            "status": status,
            "legal_validity": legal_validity,
            "has_accettazione": has_acc,
            "has_consegna": has_del,
            "has_errori": has_err,
            "warning": warning
        })

    count_delivered = sum(1 for x in reconciled_items if x["status"] == "CONSEGNATA")
    count_pending = sum(1 for x in reconciled_items if x["status"] == "IN_ATTESA_CONSEGNA")
    count_missing = sum(1 for x in reconciled_items if x["status"] in ("MANCATA_CONSEGNA_SOSPETTA", "NESSUNA_RICEVUTA"))
    count_errors = sum(1 for x in reconciled_items if x["status"] == "ERRORE_CONSEGNA")
    alerts = [
        x for x in reconciled_items
        if x["warning"] and x["status"] in ("MANCATA_CONSEGNA_SOSPETTA", "ERRORE_CONSEGNA")
    ]

    return {
        "success": True,
        "account": resolved_name,
        "transport": transport.mode,
        "sent_folder": sent_folder,
        "inbox_folder": inbox_folder,
        "total_sent_inspected": len(sent_details),
        "total_inbox_inspected": len(inbox_details),
        "summary": {
            "delivered_legally_valid": count_delivered,
            "pending_delivery": count_pending,
            "missing_or_delayed": count_missing,
            "delivery_errors": count_errors,
        },
        "items": reconciled_items,
        "alerts": alerts,
    }


# ==============================================================================
# 4. CREAZIONE BOZZE SICURE PEC (Safe Drafts by Default)
# ==============================================================================

def _resolve_profile_pec_account() -> Tuple[Optional[str], Optional[str]]:
    """
    Risolve `(alias, indirizzo_pec)` da `<USER_ROOT>/config/profilo_azienda.json`:
    1. Account attivo `tipo == 'pec'` con `is_default_pec == True`
    2. Primo account attivo `tipo == 'pec'`
    3. Fallback `canali_comunicazione.pec.indirizzo` / `account_key` (se non placeholder)
    """
    try:
        from tools import workspace_paths
        profile_path = workspace_paths.get_profilo_azienda_json()
        if not profile_path.is_file():
            return None, None
        data = json.loads(profile_path.read_text(encoding="utf-8"))
        canali = data.get("canali_comunicazione") if isinstance(data, dict) else None
        if not isinstance(canali, dict):
            return None, None

        accounts = canali.get("email_accounts")
        pec_candidates: List[Dict[str, Any]] = []
        if isinstance(accounts, list):
            for acc in accounts:
                if not isinstance(acc, dict):
                    continue
                if str(acc.get("stato", "")).strip().upper() == "DISABILITATO":
                    continue
                if str(acc.get("tipo", "")).strip().lower() == "pec" and acc.get("email"):
                    pec_candidates.append(acc)

        if pec_candidates:
            chosen = next((a for a in pec_candidates if bool(a.get("is_default_pec"))), None)
            if chosen is None:
                chosen = next((a for a in pec_candidates if bool(a.get("is_default"))), None)
            if chosen is None:
                chosen = pec_candidates[0]
            alias = str(chosen.get("alias") or "").strip() or None
            addr = str(chosen.get("email") or "").strip() or None
            return alias, addr

        pec_sec = canali.get("pec")
        if isinstance(pec_sec, dict):
            addr = str(pec_sec.get("indirizzo") or "").strip()
            acc_key = str(pec_sec.get("account_key") or "").strip()
            if addr and "@" in addr and not addr.startswith("["):
                return (acc_key if acc_key and not acc_key.startswith("[") else None), addr
    except Exception:
        pass
    return None, None


def _resolve_profile_pec_from() -> Optional[str]:
    """Risolve l'eventuale indirizzo PEC predefinito configurato in `<USER_ROOT>/config/profilo_azienda.json`."""
    _alias, addr = _resolve_profile_pec_account()
    return addr


def create_pec_draft(
    to: str,
    subject: str,
    body_text: str,
    body_html: Optional[str] = None,
    attachments: Optional[List[str]] = None,
    account_name: Optional[str] = None,
    out_eml_path: Optional[str] = None,
    drafts_dir: str = "Drafts_PEC",
    transport_mode: Optional[str] = None,
) -> Dict[str, Any]:
    r"""
    Crea una Bozza Sicura PEC (Safe Drafts by Default).
    
    Regole ferree:
    - NESSUN invio diretto senza conferma esplicita dell'utente.
    - Se out_eml_path è fornito, salva il messaggio RFC 822 in tale percorso.
    - Se account_name è fornito, tenta di salvare la bozza anche nella cartella Bozze
      tramite il transport unificato di `email_tool` (IMAP diretto o Cloudflare Worker).
    - Se out_eml_path non è fornito, salva in drafts_dir con nome timestamped.
    """
    if not to or not to.strip():
        raise ValueError("Parametro 'to' (destinatario PEC) obbligatorio.")
    if not subject or not subject.strip():
        raise ValueError("Parametro 'subject' (oggetto PEC) obbligatorio.")
    if body_text is None:
        body_text = ""

    from_addr = None
    resolved_alias = None
    if account_name:
        try:
            import email_tool
            acc_cfg = email_tool.get_account_config(account_name)
            resolved_alias = str(acc_cfg.get("alias") or acc_cfg.get("name") or account_name).strip() or None
            from_addr = acc_cfg.get("email") or None
        except Exception:
            resolved_alias = str(account_name).strip() or None
    if not from_addr:
        prof_alias, prof_addr = _resolve_profile_pec_account()
        if not resolved_alias:
            resolved_alias = prof_alias
        from_addr = prof_addr
    if not from_addr:
        from_addr = "mittente@pec.azienda.it"

    # Genera Message-ID unico
    domain = from_addr.split('@')[-1] if '@' in from_addr else "pec.local"
    unique_token = f"{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}.{uuid.uuid4().hex[:8]}"
    msg_id = f"<{unique_token}@{domain}>"

    # Costruisci EmailMessage
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = msg_id
    msg["X-Mailer"] = "Antigravity-PEC-Engine/2.0 (Safe-Draft-Protocol)"
    msg["X-Safe-Draft"] = "true"
    msg["X-Unsent"] = "1"
    if resolved_alias:
        msg["X-BackOffice-Account"] = resolved_alias
    msg["X-BackOffice-Account-Type"] = "pec"

    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype='html')

    # Aggiungi allegati
    attached_items = []
    if attachments:
        for att_path in attachments:
            if not os.path.exists(att_path):
                raise FileNotFoundError(f"File allegato non trovato: {att_path}")
            fn = os.path.basename(att_path)
            mime_type, _ = mimetypes.guess_type(att_path)
            if not mime_type:
                mime_type = "application/octet-stream"
            maintype, subtype = mime_type.split('/', 1)

            with open(att_path, 'rb') as f_att:
                data = f_att.read()
            msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=fn)
            attached_items.append({
                "filename": fn,
                "size": len(data),
                "mimeType": mime_type,
                "path": os.path.abspath(att_path)
            })

    # Determina destinazione salvataggio file .eml
    if out_eml_path:
        final_eml_path = os.path.abspath(out_eml_path)
        out_dir = os.path.dirname(final_eml_path)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
    else:
        os.makedirs(drafts_dir, exist_ok=True)
        slug_subj = re.sub(r'[^a-zA-Z0-9_\-]+', '_', subject)[:30].strip('_')
        ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        final_eml_path = os.path.abspath(os.path.join(drafts_dir, f"Bozza_PEC_{ts}_{slug_subj}.eml"))

    raw_bytes = msg.as_bytes()
    with open(final_eml_path, "wb") as f_eml:
        f_eml.write(raw_bytes)

    # Salvataggio opzionale via transport unificato (IMAP diretto o Cloudflare Worker) con flag \Draft \Seen
    imap_saved = False
    imap_folder = None
    imap_error = None
    used_transport = None

    if account_name:
        try:
            import email_tool
            _resolved, acc_cfg, transport = email_tool.get_transport(
                account_name=account_name,
                transport_override=transport_mode,
            )
            used_transport = transport.mode
            chosen_draft_folder = email_tool.find_drafts_folder(
                transport,
                configured_folder=acc_cfg.get("drafts_folder"),
            )
            transport.append_raw(raw_bytes, folder=chosen_draft_folder, flags=r"(\Draft \Seen)")
            imap_saved = True
            imap_folder = chosen_draft_folder
        except Exception as e:
            imap_error = str(e)

    return {
        "success": True,
        "status": "DRAFT_CREATED",
        "safe_mode": True,
        "message": "Bozza PEC creata con successo in modalità sicura (Nessun invio effettuato).",
        "eml_path": final_eml_path,
        "message_id": msg_id,
        "account": resolved_alias,
        "to": to,
        "from": from_addr,
        "subject": subject,
        "date": msg["Date"],
        "attachments_count": len(attached_items),
        "attachments": attached_items,
        "imap_saved": imap_saved,
        "imap_folder": imap_folder,
        "imap_error": imap_error,
        "transport": used_transport,
    }


# ==============================================================================
# 5. GENERATORE SINTETICI PEC PER TEST & DEMO SANDBOX
# ==============================================================================

def create_synthetic_pec_bundle(
    out_dir: str,
    sender: str = "amm@pec.termoidraulicarossi.it",
    recipient: str = "gare@pec.comune.milano.it",
    subject: str = "Offerta Gara Comune Milano 2026",
    body: str = "In allegato trasmettiamo la nostra migliore offerta tecnica ed economica.",
    attachments: Optional[List[Tuple[str, bytes]]] = None,
    msg_id: str = "<gara01@pec.termoidraulicarossi.it>",
    provider: str = "Aruba PEC S.p.A.",
    include_acceptance: bool = True,
    include_delivery: bool = True
) -> Dict[str, str]:
    """
    Genera un set completo di file .eml PEC reali (Inviata + Accettazione + Consegna)
    utilizzabile per unit test e per la Demo Sandbox A/B.
    """
    os.makedirs(out_dir, exist_ok=True)
    generated = {}
    clean_msgid = normalize_msg_id(msg_id)

    # 1. PEC Inviata (Messaggio Originale)
    sent_msg = EmailMessage()
    sent_msg["From"] = sender
    sent_msg["To"] = recipient
    sent_msg["Subject"] = subject
    sent_msg["Date"] = "Wed, 11 Nov 2026 09:15:00 +0100"
    sent_msg["Message-ID"] = f"<{clean_msgid}>"
    sent_msg["X-Mailer"] = "Antigravity-PEC-Engine/2.0"
    sent_msg.set_content(body)

    if attachments:
        for fn, bdata in attachments:
            mime_type, _ = mimetypes.guess_type(fn)
            if not mime_type:
                mime_type = "application/octet-stream"
            mtype, stype = mime_type.split('/', 1)
            sent_msg.add_attachment(bdata, maintype=mtype, subtype=stype, filename=fn)

    sent_eml_path = os.path.join(out_dir, f"PEC_Inviata_{re.sub(r'[^a-zA-Z0-9]+', '_', subject)[:25]}.eml")
    with open(sent_eml_path, "wb") as f:
        f.write(sent_msg.as_bytes())
    generated["sent_eml"] = sent_eml_path

    # 2. Ricevuta di Accettazione
    if include_acceptance:
        acc_msg = EmailMessage()
        acc_msg["From"] = f"posta-certificata@{sender.split('@')[-1]}"
        acc_msg["To"] = sender
        acc_msg["Subject"] = f"ACCETTAZIONE: {subject}"
        acc_msg["Date"] = "Wed, 11 Nov 2026 09:15:22 +0100"
        acc_msg["Message-ID"] = f"<acc_{clean_msgid}@{provider.split()[0].lower()}.it>"
        acc_msg["X-Ricevuta"] = "accettazione"
        acc_msg["X-Riferimento-Message-ID"] = f"<{clean_msgid}>"
        acc_msg["X-Trasporto"] = "posta-certificata"

        acc_msg.set_content(
            f"Il giorno 11/11/2026 alle ore 09:15:22 (+0100) il messaggio \"{subject}\" "
            f"inviato da <{sender}> indirizzato a <{recipient}> è stato accettato dal gestore di posta certificata."
        )

        # daticert.xml per accettazione
        daticert_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="accettazione" errore="nessuno">
  <intestazione>
    <mittente>{sender}</mittente>
    <destinatari tipo="a">{recipient}</destinatari>
    <risposte>{sender}</risposte>
    <oggetto>{subject}</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>{provider}</gestore-emittente>
    <data zona="+0100">11/11/2026 09:15:22</data>
    <ricevuta tipo="completa"/>
    <identificativo>opec_acc_{clean_msgid}</identificativo>
    <msgid>&lt;{clean_msgid}&gt;</msgid>
  </dati>
</postacert>""".strip()

        acc_msg.add_attachment(daticert_xml.encode('utf-8'), maintype='text', subtype='xml', filename='daticert.xml')
        acc_msg.add_attachment(b"MOCK_SMIME_SIGNATURE_BYTES", maintype='application', subtype='pkcs7-signature', filename='smime.p7s')

        acc_eml_path = os.path.join(out_dir, f"PEC_Accettazione_{re.sub(r'[^a-zA-Z0-9]+', '_', subject)[:25]}.eml")
        with open(acc_eml_path, "wb") as f:
            f.write(acc_msg.as_bytes())
        generated["accettazione_eml"] = acc_eml_path

    # 3. Ricevuta di Consegna
    if include_delivery:
        del_msg = EmailMessage()
        del_msg["From"] = f"posta-certificata@{recipient.split('@')[-1]}"
        del_msg["To"] = sender
        del_msg["Subject"] = f"AVVENUTA CONSEGNA: {subject}"
        del_msg["Date"] = "Wed, 11 Nov 2026 09:16:05 +0100"
        del_msg["Message-ID"] = f"<del_{clean_msgid}@{provider.split()[0].lower()}.it>"
        del_msg["X-Ricevuta"] = "avvenuta-consegna"
        del_msg["X-TipoRicevuta"] = "completa"
        del_msg["X-Riferimento-Message-ID"] = f"<{clean_msgid}>"
        del_msg["X-Trasporto"] = "posta-certificata"

        del_msg.set_content(
            f"Il giorno 11/11/2026 alle ore 09:16:05 (+0100) il messaggio \"{subject}\" "
            f"inviato da <{sender}> indirizzato a <{recipient}> è stato consegnato nella casella di destinazione."
        )

        # daticert.xml per avvenuta consegna
        daticert_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<postacert tipo="avvenuta-consegna" errore="nessuno">
  <intestazione>
    <mittente>{sender}</mittente>
    <destinatari tipo="a">{recipient}</destinatari>
    <risposte>{sender}</risposte>
    <oggetto>{subject}</oggetto>
  </intestazione>
  <dati>
    <gestore-emittente>{provider}</gestore-emittente>
    <data zona="+0100">11/11/2026 09:16:05</data>
    <ricevuta tipo="completa"/>
    <identificativo>opec_del_{clean_msgid}</identificativo>
    <msgid>&lt;{clean_msgid}&gt;</msgid>
  </dati>
</postacert>""".strip()

        del_msg.add_attachment(daticert_xml.encode('utf-8'), maintype='text', subtype='xml', filename='daticert.xml')
        del_msg.add_attachment(sent_msg.as_bytes(), maintype='message', subtype='rfc822', filename='postacert.eml')
        del_msg.add_attachment(b"MOCK_SMIME_SIGNATURE_BYTES", maintype='application', subtype='pkcs7-signature', filename='smime.p7s')

        del_eml_path = os.path.join(out_dir, f"PEC_Consegna_{re.sub(r'[^a-zA-Z0-9]+', '_', subject)[:25]}.eml")
        with open(del_eml_path, "wb") as f:
            f.write(del_msg.as_bytes())
        generated["consegna_eml"] = del_eml_path

    return generated


# ==============================================================================
# 6. CLI INTERFACE
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="tools/pec_engine.py - Motore di Parsing, Ispezione, Riconciliazione e Bozze PEC (AgID DPR 68/2005)"
    )
    subparsers = parser.add_subparsers(dest="command", help="Comando operativo PEC")

    # inspect-eml / inspect
    for p_name in ("inspect-eml", "inspect"):
        sub_inspect = subparsers.add_parser(p_name, help="Ispeziona un file .eml o messaggio IMAP/Worker estraendo daticert.xml e postacert.eml")
        sub_inspect.add_argument("eml_path", help="Percorso del file .eml oppure UID se --account è specificato")
        sub_inspect.add_argument("--account", help="Account PEC configurato (se target è un UID IMAP/Worker)")
        sub_inspect.add_argument("--folder", default="INBOX", help="Cartella IMAP (default: INBOX)")
        sub_inspect.add_argument("--transport", choices=["auto", "direct", "worker"], default="auto", help="Modalità trasporto")
        sub_inspect.add_argument("--extract-dir", help="Cartella in cui salvare gli allegati di business e daticert.xml")
        sub_inspect.add_argument("--json", action="store_true", help="Output in formato JSON")
        sub_inspect.add_argument("--pretty", action="store_true", help="JSON formattato")

    # reconcile-dir / reconcile
    for p_name in ("reconcile-dir", "reconcile"):
        sub_rec = subparsers.add_parser(p_name, help="Riconcilia una cartella di file .eml accoppiando PEC e ricevute")
        sub_rec.add_argument("dir_path", help="Cartella contenente i file .eml da analizzare")
        sub_rec.add_argument("--max-age-hours", type=float, default=24.0, help="Soglia ore per alert consegna mancata (default: 24)")
        sub_rec.add_argument("--json", action="store_true", help="Output in formato JSON")
        sub_rec.add_argument("--pretty", action="store_true", help="JSON formattato")

    # reconcile-imap
    sub_imap = subparsers.add_parser("reconcile-imap", help="Riconcilia una casella PEC remota via IMAP/Worker")
    sub_imap.add_argument("--account", required=True, help="Nome account PEC configurato")
    sub_imap.add_argument("--folder", help="Cartella IMAP specifica da analizzare (es. INBOX.PEC_Test)")
    sub_imap.add_argument("--limit", type=int, default=50, help="Numero max messaggi da ispezionare (default: 50)")
    sub_imap.add_argument("--max-age-hours", type=float, default=24.0, help="Soglia ore alert consegna (default: 24)")
    sub_imap.add_argument("--transport", choices=["auto", "direct", "worker"], default="auto", help="Modalità trasporto")
    sub_imap.add_argument("--json", action="store_true", help="Output in formato JSON")
    sub_imap.add_argument("--pretty", action="store_true", help="JSON formattato")

    # create-draft / draft
    for p_name in ("create-draft", "draft"):
        sub_draft = subparsers.add_parser(p_name, help="Crea una Bozza Sicura PEC locale o su casella IMAP/Worker")
        sub_draft.add_argument("--to", required=True, help="Destinatario PEC")
        sub_draft.add_argument("--subject", required=True, help="Oggetto della PEC")
        sub_draft.add_argument("--body", required=True, help="Corpo della PEC in testo semplice")
        sub_draft.add_argument("--html", help="Corpo alternativo in HTML")
        sub_draft.add_argument("--attach", nargs="*", help="Elenco percorsi file da allegare")
        sub_draft.add_argument("--account", help="Account PEC su cui salvare bozza (opzionale)")
        sub_draft.add_argument("--transport", choices=["auto", "direct", "worker"], default="auto", help="Modalità trasporto")
        sub_draft.add_argument("--out-eml", help="Percorso del file .eml da creare (default: Drafts_PEC/...)")
        sub_draft.add_argument("--drafts-dir", default="Drafts_PEC", help="Cartella predefinita per le bozze locali (default: Drafts_PEC)")
        sub_draft.add_argument("--json", action="store_true", help="Output in formato JSON")
        sub_draft.add_argument("--pretty", action="store_true", help="JSON formattato")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    try:
        if args.command in ("inspect-eml", "inspect"):
            if getattr(args, "account", None):
                res = inspect_imap_message(
                    account_name=args.account,
                    msg_id=args.eml_path,
                    folder=args.folder,
                    extract_dir=args.extract_dir,
                    transport_mode=args.transport,
                )
            else:
                res = inspect_eml(args.eml_path, extract_dir=args.extract_dir)
            if args.json or args.pretty:
                indent = 2 if (args.pretty or getattr(args, 'pretty', False)) else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(f" ISPEZIONE BUSTA PEC: {os.path.basename(args.eml_path)}")
                print("=" * 70)
                print(f"Tipo Rilevato:      {res['pec_type_desc']} ({res['pec_type']})")
                print(f"È Ricevuta Legale:  {'✓ SÌ' if res['is_receipt'] else '✗ NO (Busta di Trasporto / Email)'}")
                print(f"Involucro Da:       {res['envelope_headers']['from']}")
                print(f"Involucro A:        {res['envelope_headers']['to']}")
                print(f"Oggetto Busta:      {res['envelope_headers']['subject']}")
                print(f"Message-ID:         <{res['envelope_headers']['message_id']}>")
                if res['envelope_headers']['x_riferimento_msgid']:
                    print(f"Rif. Msg Originale: <{res['envelope_headers']['x_riferimento_msgid']}>")

                if res.get('daticert'):
                    dc = res['daticert']
                    print("\n--- DATI CERTIFICATI (daticert.xml) ---")
                    print(f"Gestore Emittente:  {dc.get('gestore_emittente')}")
                    print(f"Identificativo:     {dc.get('identificativo')}")
                    print(f"Data Certificata:   {dc.get('data')} (zona: {dc.get('data_zona')})")
                    print(f"Tipo Ricevuta:      {dc.get('tipo_ricevuta')}")
                    if dc.get('msgid'):
                        print(f"MsgID Originale:    <{dc.get('msgid')}>")
                    if dc.get('errore'):
                        print(f"ERRORE GESTORE:     {dc.get('errore')}")

                if res.get('has_postacert_eml'):
                    om = res['original_message']
                    print("\n--- CONTENUTO ORIGINALE TRASPARENTE (postacert.eml) ---")
                    print(f"Mittente Reale:     {om['from']}")
                    print(f"Destinatario Reale: {om['to']}")
                    print(f"Oggetto Reale:      {om['subject']}")
                    print(f"Data Invio:         {om['date']}")
                    print(f"Message-ID Reale:   <{om['message_id']}>")
                    print("\nCORPO DEL MESSAGGIO:")
                    print(om['body_text'] if om['body_text'] else "(Nessun testo)")

                print("\n--- ALLEGATI EFFETTIVI DI BUSINESS ---")
                if res['business_attachments']:
                    for b_att in res['business_attachments']:
                        size_kb = round(b_att['size'] / 1024, 1)
                        print(f"  [#{b_att['index']}] {b_att['filename']} ({b_att['mimeType']}, {size_kb} KB)")
                else:
                    print("  (Nessun allegato di business presente)")

                if res['extracted_files']:
                    print(f"\n✓ File estratti in '{args.extract_dir}':")
                    for sf in res['extracted_files']:
                        print(f"  • {sf['type']}: {sf['path']} ({sf['size']} byte)")
                print("=" * 70 + "\n")

        elif args.command in ("reconcile-dir", "reconcile"):
            res = reconcile_eml_folder(args.dir_path, max_age_hours=args.max_age_hours)
            if args.json or args.pretty:
                indent = 2 if (args.pretty or getattr(args, 'pretty', False)) else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(f" RICONCILIAZIONE ARCHIVIO PEC: {args.dir_path}")
                print("=" * 70)
                s = res['summary']
                print(f"File EML Esaminati:            {res['total_files_scanned']}")
                print(f"PEC Inviate Tracciate:         {res['total_sent_pec']}")
                print(f"✓ Consegnate con Pieno Valore: {s['delivered_legally_valid']}")
                print(f"⏳ In Attesa di Consegna:       {s['pending_delivery']}")
                print(f"⚠️ Consegne Mancanti / Alert:  {s['missing_or_delayed_receipts']}")
                print(f"❌ Errori di Consegna:         {s['delivery_errors']}")
                print(f"ℹ️ Ricevute Orfane:            {s['orphan_receipts_count']}")
                print("-" * 70)

                if res['items']:
                    print("\nDETTAGLIO MESSAGGI INVIATI:")
                    for itm in res['items']:
                        ico = "✓" if itm["status"] == "CONSEGNATA" else "⚠️" if "SOSPETTA" in itm["status"] or "NESSUNA" in itm["status"] else "⏳"
                        print(f"{ico} [{itm['status']}] {itm['file_name']}")
                        print(f"   A:       {itm['to']}")
                        print(f"   Oggetto: {itm['subject']}")
                        print(f"   MsgID:   <{itm['message_id']}>")
                        print(f"   Ricevute: Accettazione: {'SÌ' if itm['has_accettazione'] else 'NO'} | Consegna: {'SÌ' if itm['has_consegna'] else 'NO'}")
                        if itm['warning']:
                            print(f"   ALERT:   {itm['warning']}")
                        print("-" * 60)

                if res['alerts']:
                    print("\n🚨 ALERT CRITICI RICEVUTE PEC MANCANTI:")
                    for alt in res['alerts']:
                        print(f"  • {alt['file_name']} -> {alt['warning']}")

                print("=" * 70 + "\n")

        elif args.command == "reconcile-imap":
            res = reconcile_imap(
                account_name=args.account,
                limit=args.limit,
                max_age_hours=args.max_age_hours,
                folder=getattr(args, 'folder', None),
                transport_mode=getattr(args, 'transport', None),
            )
            if args.json or args.pretty:
                indent = 2 if (args.pretty or getattr(args, 'pretty', False)) else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(f" RICONCILIAZIONE IMAP PEC: {args.account}")
                print("=" * 70)
                s = res['summary']
                print(f"PEC Inviate Ispezionate:       {res['total_sent_inspected']}")
                print(f"Messaggi INBOX Ispezionati:    {res['total_inbox_inspected']}")
                print(f"✓ Consegnate con Pieno Valore: {s['delivered_legally_valid']}")
                print(f"⏳ In Attesa di Consegna:       {s['pending_delivery']}")
                print(f"⚠️ Mancanti o con Ritardo:     {s['missing_or_delayed']}")
                if res.get('items'):
                    print("\nDETTAGLIO MESSAGGI INVIATI:")
                    for itm in res['items']:
                        ico = "✓" if itm["status"] == "CONSEGNATA" else "⚠️" if "SOSPETTA" in itm["status"] or "NESSUNA" in itm["status"] else "⏳"
                        print(f"{ico} [{itm['status']}] {itm['subject']}")
                        print(f"   A:       {itm['to']}")
                        print(f"   MsgID:   <{itm['message_id']}>")
                        print(f"   Ricevute: Accettazione: {'SÌ' if itm['has_accettazione'] else 'NO'} | Consegna: {'SÌ' if itm['has_consegna'] else 'NO'}")
                        if itm['warning']:
                            print(f"   ALERT:   {itm['warning']}")
                        print("-" * 60)
                print("=" * 70 + "\n")

        elif args.command in ("create-draft", "draft"):
            res = create_pec_draft(
                to=args.to,
                subject=args.subject,
                body_text=args.body,
                body_html=args.html,
                attachments=args.attach,
                account_name=args.account,
                out_eml_path=args.out_eml,
                drafts_dir=args.drafts_dir,
                transport_mode=getattr(args, 'transport', None),
            )
            if args.json or args.pretty:
                indent = 2 if (args.pretty or getattr(args, 'pretty', False)) else None
                print(json.dumps(res, indent=indent, ensure_ascii=False))
            else:
                print("\n" + "=" * 70)
                print(" BOZZA SICURA PEC CREATA CON SUCCESSO")
                print("=" * 70)
                print(f"Destinatario:   {res['to']}")
                print(f"Mittente:       {res['from']}")
                print(f"Oggetto:        {res['subject']}")
                print(f"Message-ID:     {res['message_id']}")
                print(f"File EML:       {res['eml_path']}")
                print(f"Allegati ({res['attachments_count']}):")
                for att in res['attachments']:
                    print(f"  • {att['filename']} ({round(att['size']/1024, 1)} KB)")
                if res['imap_saved']:
                    print(f"✓ Salvata anche su IMAP nella cartella: {res['imap_folder']}")
                elif res.get('imap_error'):
                    print(f"⚠️ Avviso IMAP: {res['imap_error']}")
                print("\n🔒 SAFE DRAFT: Nessun invio reale effettuato. In attesa di autorizzazione.")
                print("=" * 70 + "\n")

    except Exception as e:
        if getattr(args, 'json', False) or getattr(args, 'pretty', False):
            print(json.dumps({"error": f"{e.__class__.__name__}: {str(e)}"}, indent=2, ensure_ascii=False))
        else:
            print(f"\n❌ ERRORE: {e.__class__.__name__}: {str(e)}\n", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
